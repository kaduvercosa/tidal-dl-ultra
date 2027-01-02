"""Downloader do tidal-dl-ultra: álbuns, faixas, playlists e vídeos.

Terminal (renderer único do ultra-core #137): a árvore de cada faixa
é a do núcleo, igual à do qobuz-dl-ultra -- sequencial com ramos ao
vivo (``├─ Áudio transferido``, ``├─ Procurando letras``, ``├─
Letras``) e um único ``└─ Concluído``; paralelo SEM ordenação de
exibição: ``Baixando:``/``Concluído`` saem com flush à medida que
acontecem (faixa travada não segura as outras), só a coerência da
mesma faixa é garantida. Um branco entre o ``Concluído`` do Booklet
e o primeiro ``Baixando``, nenhum branco interno/entre blocos, painel
com um branco antes/depois e linha viva única após 5 s nomeando a
espera -- tudo do renderer, sem espaçamento local. Sem emoji na árvore. Um índice só em toda exibição (árvore, barra paralela
e resumo, pelo ``format_index`` do ultra-core, igual ao qobuz): álbum
de 1 disco ``[01/03]`` (faixa/total do álbum), multi-disco ``[01.01]``
(disco.faixa), faixa avulsa ``[03/12]`` com o total conhecido e
``[03]`` sem ele (não inventar), playlist ``[01/20]`` (posição/total).
O resumo carrega o índice pronto por item (``TrackResult.indice``),
nunca recalcula posição/total -- era assim que o multi-disco saía
``[01/06]`` no resumo e ``[01.01]`` na árvore.
Cabeçalhos ÁLBUM/FAIXA/PLAYLIST/VÍDEO e o resumo final são caixas accent
do núcleo; o dado de qualidade/capa é o do Tidal (Atmos parametrizado).
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import copy
import json
import logging
import os
import re
import tempfile
import threading
import time
from collections.abc import Awaitable, Iterable, Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any, Callable, Optional

from ultra_core.biblioteca.nomes import (
    caminho_playlist,
    nome_faixa,
    nome_faixa_playlist,
    nome_pasta_album,
    pasta_disco,
)
from ultra_core.pool import run_pool

from tidal_dl import rede, ui
from tidal_dl.api import musicbrainz
from tidal_dl.api.genre_lookup import GenreLookup
from tidal_dl.api.models import Album, Stream, Track, Video, artista_principal, join_artists
from tidal_dl.apple import links as apple_links
from tidal_dl.apple.cover import (
    PRAZO_BUSCA_CAPA_APPLE_S,
    ClienteHttpTidal,
    baixar_capa_apple_cascata_detalhada,
    get_apple_hq_cover,
    preparar_album_apple,
)
from tidal_dl.auxiliares import events, executores, postprocess, vigia
from tidal_dl.auxiliares.demora import vigia_padrao, vigiar_async
from tidal_dl.auxiliares.ffmpeg import (
    DECODER_POR_EXTENSAO,
    InfoFFmpeg,
    descobrir_ffmpeg,
    executar_async,
    motivo_feature_ausente,
    sondar_ffmpeg,
)
from tidal_dl.auxiliares.marcador_explicito import (
    mesmo_stem_sem_marcador,
    normalizar_isrc,
    renderizar_stem_com_versao,
    sem_marcadores,
    stem_com_marcador,
    stem_com_versao_e_marcador,
    tem_marcador,
    titulo_com_marcador,
    titulo_exibicao_de,
    titulo_versao_canonico,
)
from tidal_dl.auxiliares.utils import (
    animated_cover_url,
    cover_url,
    deduplicar_pastas,
    default_download_folder,
    default_video_folder,
    human_size,
    normalizar_pasta_download,
    remove_quiet,
    retry_async,
    sanitize_component,
    truncate_name,
)
from tidal_dl.biblioteca import db as dbm
from tidal_dl.biblioteca import historico, sentinel
from tidal_dl.compatibilidade.plataforma import caminho_final
from tidal_dl.configuracao.constants import (
    CHUNK_SIZE,
    DOLBY_ATMOS_TIER,
    MARK_IN_PROGRESS,
    MARK_INCOMPLETE,
    OK_MAX_CHARACTER_LENGTH,
    QUALITY_BY_NAME,
    QUALITY_MAP,
    TMP_PREFIX,
)
from tidal_dl.configuracao.settings import TidalDLSettings, tamanho_capa
from tidal_dl.downloads import fmp4, hls, ts_mp4
from tidal_dl.downloads.janela import baixar_janela
from tidal_dl.downloads.manifest import resolve_stream, resolve_video_playback
from tidal_dl.letras import lyrics as lyr
from tidal_dl.letras.layout import resolver_layout as lyr_layout
from tidal_dl.nucleo.exceptions import (
    AuthenticationError,
    DownloadError,
    ForbiddenError,
    ManifestError,
    NonStreamable,
    PermanentDownloadError,
    PreviewOnly,
    RateLimitError,
)
from tidal_dl.rede.net import NetworkError
from tidal_dl.tags import metadata
from tidal_dl.tags.metadata import COVER_SOURCE_APPLE, COVER_SOURCE_TIDAL
from tidal_dl.tags.qualidade import (
    AgregadoQualidade,
    QualidadeReal,
    agregar_qualidades,
    codec_dolby,
    combinar_qualidades,
    dict_agregado,
    dict_qualidade,
    qualidade_de_arquivo,
    qualidade_de_dict,
    qualidade_do_playback,
    rotulo_pedido,
    sondar_qualidade,
    valores_template_agregado,
    valores_template_faixa,
)
from tidal_dl.tags.qualidade import (
    template_sem_vazios as _template_sem_vazios,
)
from tidal_dl.ui import progress_tracker as progress
from tidal_dl.ui import progresso_bytes, selecao

if TYPE_CHECKING:
    from ultra_core.auxiliares.destinos import DownloadDirectory
    from ultra_core.auxiliares.destinos import (
        DownloadDirectoryUnavailableError as _ErroDestinoTipo,
    )

# API de destinos do núcleo (ausente no ultra-core anterior ao 0.8.3):
# sem ela o destino segue o caminho local de sempre.
DownloadDirectoryUnavailableError: Optional[type[_ErroDestinoTipo]]
prepare_download_directory: Optional[Callable[..., DownloadDirectory]]
try:
    from ultra_core.auxiliares.destinos import (
        DownloadDirectoryUnavailableError as _ErroDestinoImportado,
    )
    from ultra_core.auxiliares.destinos import (
        prepare_download_directory as _prepare_importado,
    )

    DownloadDirectoryUnavailableError = _ErroDestinoImportado
    prepare_download_directory = _prepare_importado
except ImportError:
    DownloadDirectoryUnavailableError = None
    prepare_download_directory = None

logger = logging.getLogger(__name__)
# Capa primeiro: o áudio só larga depois de a capa resolver (e a
# informação dela sair), mas capa demorada não trava o lote. O prazo é
# o do núcleo, igual nos três programas (30 s; 15 s cortava busca lenta
# que entregaria) e vale para a Apple inteira (busca + transferência):
# vencido, entra a capa do Tidal, avisada pela origem. A espera antes
# do áudio usa o mesmo teto (aviso igual ao qobuz) e a capa tardia
# segue para as tags sem rebaixar.
PRAZO_CAPA_APPLE_S = PRAZO_BUSCA_CAPA_APPLE_S

AUDIO_EXTENSIONS = (".flac", ".m4a", ".mp3")
# Falta do existente completado: TITLESORT/ALBUMSORT ausente/errado/
# legado (cópia exata de TITLE/ALBUM é o certo; ver metadata).
FALTA_ORDENACAO = "ordenação desatualizada"
# Tag essencial ausente/vazia (TITLE/ARTIST/ALBUM/...): existente não
# prova completude; completa do modelo, sem rebaixar o áudio.
FALTA_TAGS = "sem tags"
# COMMENT técnico ausente/vazio: completa do modelo + probe do
# arquivo (qualidade real), preservando nota/slots existentes.
FALTA_COMMENT = "sem COMMENT"
# Qualquer falta que permanece após a tentativa de completar mantém
# faixa/álbum incompletos: letras, tags, capa, COMMENT, ordenação ou
# arquivo. O marcador [INCOMPLETE] só sai com auditoria completa
# provada; resumo/eventos dizem parcial, nunca "já existente" como
# sucesso completo, e o retry refaz só a complementação.


def _capa_preservada(capas_existentes: Sequence[bytes], candidata: Optional[bytes]) -> Optional[bytes]:
    """Capa existente que deve ficar, ou None p/ usar a candidata.

    Mesma política conservadora do retroativo ``tags``: candidata só
    troca a embutida válida se tiver mais pixels que todas; não
    quadrada não troca quadrada; dimensão ilegível de qualquer lado
    preserva a atual. Vale também no ``--force``/upgrade: capa Apple
    HQ já embutida não rebaixa p/ a menor do Tidal quando a busca
    nova falha ou volta menor.
    """
    existentes = [capa for capa in capas_existentes if capa]
    if not existentes:
        return None
    if not candidata:
        return max(existentes, key=len)
    try:
        from ultra_core.tags import dimensoes_imagem, imagem_quadrada
    except Exception:
        return max(existentes, key=len)
    dims_candidata = dimensoes_imagem(candidata)
    if not dims_candidata:
        return max(existentes, key=len)
    areas: list[tuple[int, bytes]] = []
    quadradas: list[tuple[int, bytes]] = []
    for capa in existentes:
        dims = dimensoes_imagem(capa)
        if not dims:
            return max(existentes, key=len)
        areas.append((dims[0] * dims[1], capa))
        if imagem_quadrada(dims, 0.03):
            quadradas.append((dims[0] * dims[1], capa))
    if quadradas and not imagem_quadrada(dims_candidata, 0.03):
        return max(quadradas)[1]
    if dims_candidata[0] * dims_candidata[1] > max(area for area, _capa in areas):
        return None
    return max(areas)[1]


def _aplicar_desfecho_existente(
    result: TrackResult, completadas: Sequence[str], restantes: Sequence[str]
) -> None:
    """Grava o desfecho da complementação no resultado da faixa.

    Qualquer restante vira falha parcial: resumo, sentinela, eventos
    e [INCOMPLETE] dizem a verdade e o retry refaz só a
    complementação, sem rebaixar o áudio.
    """
    result.completadas = list(completadas)
    result.restantes = list(restantes)
    if restantes:
        result.success = False
        result.skipped = False
        result.error = f"existente incompleto: {', '.join(restantes)}"


# (chave, toggle --no-<nome>-tag) das tags essenciais do existente.
_TAGS_ESSENCIAIS = (
    ("TITLE", "track_title"),
    ("ARTIST", "track_artist"),
    ("ALBUM", "album_title"),
    ("ALBUMARTIST", "album_artist"),
    ("TRACKNUMBER", "track_number"),
    ("TRACKTOTAL", "track_total"),
    ("DISCNUMBER", "disc_number"),
    ("DATE", "release_date"),
    ("ISRC", "isrc"),
    ("BARCODE", "upc"),
    ("GENRE", "genre"),
)
FFMPEG_TIMEOUT = 120

# Capa Apple HQ (lote 5, igual ao qobuz): cascata de tamanhos do CDN da
# Apple, do maior p/ o menor, com teto de tamanho -- acima disso tenta o
# próximo; nenhum servindo, cai p/ a capa do Tidal.
MAX_COVER_BYTES = 16 * 1024 * 1024
# Escrita do download: chunks de rede (128 KiB) acumulam até este tamanho
# e gravam fora do event loop (executor dedicado de escrita). No a-Shell,
# escrever por chunk no loop bloqueava as outras faixas; o estado de
# retomada (bytes/seg) só avança com o que já gravou.
_BUFFER_ESCRITA = 1024 * 1024
# Segmento/arquivo de mídia no CDN (CloudFront) vai sem compressão de
# transporte, como no app: ``Range`` sobre representação gzip/br
# devolveria bytes de outra representação e o Content-Length deixaria
# de fechar com o áudio. Sem Authorization p/ o CDN: a URL assinada do
# manifesto já carrega a autorização dela, token não vaza p/ terceiro.
_HEADERS_MIDIA = {"Accept-Encoding": "identity"}


class _RangeIgnorado(Exception):
    """CDN respondeu 200 (arquivo inteiro) a um Range de parte: voltar
    para a conexão única em vez de gravar o início do arquivo no
    deslocamento da parte e corromper o áudio."""


_APPLE_COVER_SIZES = ("10000x10000bb", "6000x6000bb", "3000x3000bb", "1200x1200bb", "600x600bb")
FATAL = (AuthenticationError, PreviewOnly)


def _gravar_pedacos(out: Any, pedacos: list[bytes], confirmado: Optional[int] = None) -> int:
    """Grava os pedaços acumulados (executor dedicado de escrita).

    Com ``confirmado`` (deslocamento já confirmado no arquivo), falha
    parcial de escrita trunca de volta a ele: sem isso a retomada por
    Range/segmento anexaria depois do prefixo duplicado e publicaria
    áudio corrompido (review devin-ai do PR #109). Sem ``confirmado``
    (partes BTS, deslocamentos próprios), quem chama trunca o arquivo
    inteiro na nova tentativa.
    """
    total = 0
    try:
        for pedaco in pedacos:
            out.write(pedaco)
            total += len(pedaco)
    except BaseException:
        if confirmado is not None:
            with contextlib.suppress(OSError):
                out.truncate(confirmado)
                out.seek(confirmado)
        raise
    return total


async def _rodar_escrita_concluindo(funcao: Callable[..., Any], *args: Any) -> Any:
    """Aguarda a escrita já iniciada antes de propagar cancelamento."""
    return await executores.rodar_concluindo("escrita", funcao, *args)


def _prealocar_arquivo(path: str, tamanho: int) -> None:
    with open(path, "wb") as arquivo:
        arquivo.truncate(tamanho)


@contextlib.asynccontextmanager
async def _abrir_arquivo_async(path: str, mode: str):
    """Abre e fecha arquivos de mídia no pool dedicado de escrita."""
    arquivo = await _rodar_escrita_concluindo(open, path, mode)
    try:
        yield arquivo
    finally:
        await _rodar_escrita_concluindo(arquivo.close)


def _arquivo_ja_existe(pasta: str, destino: str, nome: str) -> bool:
    """Destino (ou variante de caixa) já existe; roda fora do laço.

    ``lexists``: symlink (mesmo quebrado) também é escolha do dono.
    Variante de caixa (``Cover.JPG``): no filesystem do iOS (a-Shell)
    e do Windows, gravar por cima dela sobrescreveria o mesmo arquivo.
    """
    if os.path.lexists(destino):
        return True
    try:
        return any(item.lower() == nome for item in os.listdir(pasta))
    except OSError:
        return False


def _gravar_bytes_atomico(
    pasta: str, destino: str, dados: bytes, nome: str, substituir: bool = False
) -> bool:
    """Grava ``dados`` em ``destino`` sem sobrescrever existente.

    Roda no pool de escrita: temporário na mesma pasta e só publica o
    arquivo fechado -- cancelamento/disco cheio no meio não deixa
    arquivo truncado fingindo completo (devin #184). False = já
    existia (inclusive variante de caixa) e nada foi tocado.
    """
    os.makedirs(pasta, exist_ok=True)
    if not substituir and _arquivo_ja_existe(pasta, destino, nome):
        return False
    temporario = destino + f".tmp-{os.getpid()}-{threading.get_ident()}"
    try:
        with open(temporario, "wb") as fh:
            fh.write(dados)
        if substituir:
            # --force: substituto válido já gravado no temporário;
            # troca atômica, existente só sai agora.
            os.replace(temporario, destino)
            return True
        if _arquivo_ja_existe(pasta, destino, nome):
            remove_quiet(temporario)
            return False
        try:
            # Publica sem sobrescrever nem em corrida com outro
            # escritor; filesystem sem hardlink cai p/ o replace
            # conferido acima.
            os.link(temporario, destino)
        except FileExistsError:
            remove_quiet(temporario)
            return False
        except OSError:
            # Volume sem hardlink (devin #191): criação exclusiva e
            # cópia -- replace sobrescreveria capa/canvas personalizado
            # que aparecesse na corrida. Falha no meio apaga só o que
            # esta chamada criou.
            try:
                with open(destino, "xb") as fh:
                    fh.write(dados)
            except FileExistsError:
                remove_quiet(temporario)
                return False
            except BaseException:
                remove_quiet(destino)
                raise
            remove_quiet(temporario)
        else:
            remove_quiet(temporario)
    except BaseException:
        remove_quiet(temporario)
        raise
    return True


def _limpar_temporarios(raizes: Iterable[str], prefixo: str) -> None:
    """Apaga temporários ``prefixo*`` das raízes; roda fora do laço."""
    for raiz in raizes:
        if not raiz or not os.path.isdir(raiz):
            continue
        for pasta, _dirs, arquivos in os.walk(raiz):
            for nome in arquivos:
                if nome.startswith(prefixo):
                    remove_quiet(os.path.join(pasta, nome))


def _gravar_json_atomico(caminho: str, dados: Any) -> None:
    """JSON atômico (temporário + replace); roda fora do laço.

    Symlink do dono é preservado: grava no destino real dele.
    """
    destino = os.path.realpath(caminho) if os.path.islink(caminho) else caminho
    temporario = destino + f".tmp-{os.getpid()}-{threading.get_ident()}"
    try:
        with open(temporario, "w", encoding="utf-8") as fh:
            json.dump(dados, fh, ensure_ascii=False, indent=2)
        os.replace(temporario, destino)
    except BaseException:
        remove_quiet(temporario)
        raise


def _tipo_falha_download(erro: str) -> Optional[str]:
    """Tipo da falha p/ o diário; None = ausência legítima, não aprende.

    Indisponível na conta/região e preview são resposta definitiva da
    fonte, não falha temporária: registrar penalizaria a faixa à toa.
    """
    texto = str(erro or "").casefold()
    if any(
        marca in texto
        for marca in ("indisponível", "indisponivel", "não disponível", "preview", "região/conta")
    ):
        return None
    if "429" in texto or "limite" in texto or "rate" in texto:
        return "limite"
    if "timeout" in texto or "prazo" in texto or "demorou" in texto:
        return "prazo"
    return "rede"


@dataclass
class TrackResult:
    track_id: int
    title: str
    success: bool = False
    skipped: bool = False
    path: str = ""
    error: str = ""
    quality: str = ""
    file_format: str = ""
    bit_depth: Optional[int] = None
    sample_rate: Optional[int] = None
    # Qualidade REAL da faixa (probe > STREAMINFO do remux > playback;
    # tidal_dl.qualidade). bit_depth/sample_rate/file_format acima são
    # espelhos dela p/ compatibilidade -- AAC/Atmos não têm bits/taxa.
    qualidade_real: Optional[QualidadeReal] = None
    requested_quality: Optional[int] = None
    fallback_steps: list[tuple[str, str, str]] = field(default_factory=list)
    quality_reason: str = ""
    item_kind: str = "faixa"
    item_index: int = 0
    item_total: int = 0
    # Índice de exibição PRONTO (``01/03`` 1 disco, ``01.01`` multi,
    # ``01/20`` playlist, ``03/12``/``03`` avulsa): árvore, barra
    # paralela e resumo mostram este mesmo texto, sem recalcular.
    indice: str = ""
    disc: int = 0  # disco da faixa (sentinela; 0 = sem disco, ex.: vídeo)
    number: str = ""  # número da faixa no disco (sentinela/retry)
    size_bytes: int = 0
    elapsed: float = 0.0
    # Existente incompleto completado nesta rodada (capa/letra/tags/
    # COMMENT/ordenação) e o que ainda falta depois da tentativa:
    # resumo/eventos/JSON distinguem completada, já completa e falha
    # em vez de chamar tudo de "já existente".
    completadas: list[str] = field(default_factory=list)
    restantes: list[str] = field(default_factory=list)


_TIER_CURTO = {
    "LOW": "AAC 96k",
    "HIGH": "AAC 320k",
    "LOSSLESS": "FLAC 16b",
    "HI_RES": "Hi-Res",
    "HI_RES_LOSSLESS": "FLAC 24b",
    "DOLBY_ATMOS": "Dolby Atmos",
}


def _aviso_fallback(prefixo: str, frm: str, to: str) -> str:
    """Aviso enxuto de 1 linha (cabe no celular) para troca de qualidade."""
    de = _TIER_CURTO.get(frm.upper(), frm)
    para = _TIER_CURTO.get(to.upper(), to)
    return f"{prefixo}: {de} → {para}"


@dataclass
class AlbumResult:
    album_id: Any
    title: str = ""
    artist: str = ""
    folder: str = ""
    skipped: bool = False
    tracks: list[TrackResult] = field(default_factory=list)
    # Destinos efetivos além da principal, já na pasta FINAL (ex.:
    # pastas dos álbuns no ``--playlist-as-albums``, depois da
    # correção de qualidade do nome): ``pastas_destino`` os inclui e
    # a subpasta de disco de cada faixa colapsa neles.
    pastas_extras: list[str] = field(default_factory=list)
    # Incompletudes do álbum inteiro (booklet/cover.jpg) provadas na
    # auditoria final: sem elas provadas, o marcador não sai e o
    # resultado é parcial mesmo com todas as faixas presentes.
    incompletudes: list[str] = field(default_factory=list)

    @property
    def successful(self) -> int:
        return sum(1 for t in self.tracks if t.success)

    @property
    def failed(self) -> int:
        return sum(1 for t in self.tracks if not t.success)

    @property
    def ok(self) -> bool:
        return not self.incompletudes and (self.skipped or (bool(self.tracks) and self.failed == 0))

    @property
    def pastas_destino(self) -> list[str]:
        """Pastas efetivas onde o conteúdo ficou (``--abrir-pasta``).

        A principal é ``folder`` (álbum/faixa/playlist na raiz de áudio;
        vídeo direto e ``--so-videos`` na raiz de vídeo já efetiva, com
        remap/fallback aplicados). Conteúdo pronto fora dela entra
        também: clipes do álbum misto (raiz de vídeo) e, no
        ``--playlist-as-albums``, as pastas dos álbuns onde o áudio
        ficou (``pastas_extras``, já finais; a subpasta de disco de
        cada faixa colapsa na pasta do álbum) -- abrir só a principal
        (ou só a raiz configurada) escondia metade do que baixou.
        Faixa/vídeo que falhou não cria destino.
        """
        # Resolve cada pasta distinta uma vez (deduplicar_pastas):
        # playlist como álbuns com centenas de pastas não pode gastar
        # segundos resolvendo as anteriores de novo a cada inclusão,
        # mesmo sem --abrir-pasta (devin-ai #158).
        return deduplicar_pastas(
            [
                self.folder,
                *self.pastas_extras,
                *(os.path.dirname(str(track.path)) for track in self.tracks if track.success and track.path),
            ]
        )


# ----------------------------------------------------------------------------
# Eventos p/ os hooks (events.py/hooks.py): mesmos campos do qobuz-dl-ultra.
# Emitir é barato e nunca levanta erro; sem hook configurado, ninguém escuta.
# ----------------------------------------------------------------------------
def _resumo_evento(result: AlbumResult) -> dict:
    return {
        "total": len(result.tracks),
        "concluidas": result.successful,
        "puladas": sum(1 for t in result.tracks if t.skipped),
        # Existentes: completadas nesta rodada x já completas (sem
        # completar nada e sem restante). Qualquer restante já entra
        # em "falhas" (success=False); booklet/cover.jpg do álbum
        # entram como pendência do lançamento, nunca sucesso completo.
        "completadas": sum(1 for t in result.tracks if t.completadas),
        "ja_completas": sum(1 for t in result.tracks if t.skipped and not t.completadas and not t.restantes),
        "falhas": result.failed + len(result.incompletudes),
        "pendentes": len(result.incompletudes),
        "incompletudes": list(result.incompletudes),
    }


def garantir_qualidade(track: TrackResult) -> QualidadeReal:
    """Qualidade real da faixa, preenchendo o resultado quando falta.

    Ordem: a já registrada (probe/remux/playback do download); probe
    do arquivo no disco (existente/pulada, retomada); campos legados
    do resultado (sentinela antiga/teste) sem inventar número. Sem
    fonte confiável, ``QualidadeReal()`` (desconhecida).
    """
    if track.qualidade_real is not None and track.qualidade_real.conhecida:
        return track.qualidade_real
    if track.path and os.path.isfile(track.path):
        sondada = qualidade_de_arquivo(track.path)
        if sondada is not None and sondada.conhecida:
            # Atmos confirmado antes não se perde no probe (ec-3).
            if track.qualidade_real is not None and track.qualidade_real.atmos:
                sondada = track.qualidade_real
            track.qualidade_real = sondada
            _espelhar_qualidade(track, sondada)
            return sondada
    if track.qualidade_real is not None:
        return track.qualidade_real
    formato = track.file_format or None
    if formato in ("EAC3", "AC4", "AC3"):
        # Codec Dolby sem sinal de Atmos é EAC3/AC4, nunca Atmos.
        qualidade = QualidadeReal(formato=formato)
    elif formato == "AAC":
        bitrate = {"LOW": 96, "HIGH": 320}.get((track.quality or "").upper())
        qualidade = QualidadeReal(formato="AAC", bitrate_kbps=bitrate)
    else:
        qualidade = QualidadeReal(formato=formato, bits=track.bit_depth, taxa_hz=track.sample_rate)
    track.qualidade_real = qualidade
    return qualidade


def _espelhar_qualidade(track: TrackResult, qualidade: QualidadeReal) -> None:
    """Espelha a qualidade real nos campos legados do resultado."""
    track.qualidade_real = qualidade
    track.bit_depth = qualidade.bits
    track.sample_rate = qualidade.taxa_hz
    if qualidade.formato:
        track.file_format = qualidade.formato


def agregado_resultado(result: AlbumResult) -> AgregadoQualidade:
    """Agregado das faixas de áudio concluídas (novas + existentes).

    Existente cuja complementação essencial falhou continua sendo
    áudio entregue na pasta: a qualidade real dela entra no agregado
    (senão a tag da pasta sumia/mentia por uma falha de tags).
    """
    return agregar_qualidades(
        garantir_qualidade(track)
        for track in result.tracks
        if track.item_kind == "faixa" and (track.success or (track.path and track.restantes))
    )


def _qualidade_evento(result: AlbumResult) -> dict:
    """Agregado real entregue p/ hooks/eventos (nunca a 1ª faixa).

    ``formato``/``bit_depth``/``sampling_rate`` (kHz) só quando
    uniforme, como no qobuz; misto sai em ``grupos``/``texto``/
    ``quality_tag`` explícitos.
    """
    agregado = agregado_resultado(result)
    if not agregado.total:
        return {"formato": "", "bit_depth": None, "sampling_rate": None}
    dados = dict_agregado(agregado)
    dados.setdefault("formato", "")
    dados.setdefault("bit_depth", None)
    dados.setdefault("sampling_rate", None)
    return dados


def _emitir_concluido(
    result: AlbumResult,
    *,
    pasta: str,
    tipo: str,
    tipo_lancamento: str,
    titulo: str,
    artista: str,
    item_id: Any,
    url: str,
    completo: bool,
    resumo: dict | None = None,
) -> None:
    # Destino(s) efetivo(s) do resultado (``AlbumResult.folder`` + pasta
    # dos vídeos no álbum misto): é o que o ``--abrir-pasta`` abre, nunca
    # a raiz configurada escolhida pela flag ``--so-videos`` -- vídeo
    # direto sem a flag também mora na raiz de vídeo (devin-ai #158).
    pastas = result.pastas_destino
    if not pastas and pasta:
        pastas = [os.path.dirname(pasta) if os.path.isfile(pasta) else pasta]
    events.lancamento_concluido(
        pasta,
        completo,
        pastas=pastas,
        tipo=tipo,
        tipo_lancamento=tipo_lancamento,
        titulo=titulo,
        artista=artista,
        item_id=item_id,
        url=url,
        resumo=resumo if resumo is not None else _resumo_evento(result),
        faixas_novas=sum(1 for t in result.tracks if t.success and not t.skipped),
        qualidade=_qualidade_evento(result),
    )


def emitir_progresso(evento: str, **campos: Any) -> None:
    """Uma linha JSON por evento do ``--progress-json`` (formato único).

    Mesmo formato nos dois programas: ``evento`` (faixa_iniciada/
    faixa_concluida/faixa_falhou/faixa_pulada/resumo), ``ts`` epoch e os
    mesmos nomes de campo (track_id/indice/titulo/artista/qualidade/
    formato/bytes/erro/caminho). Campo None sai do objeto.
    """
    registro = {"evento": evento, "ts": round(time.time(), 3)}
    registro.update({k: v for k, v in campos.items() if v is not None})
    ui.emit_always(json.dumps(registro, ensure_ascii=False, default=str))


def _url_tidal(tipo: str, item_id: Any, url: str = "") -> str:
    return url or (f"https://tidal.com/{tipo}/{item_id}" if item_id else "")


# Rótulo do tipo de lançamento no cabeçalho (classificação interna em
# inglês), o mesmo mapa do qobuz-dl-ultra.
_TIPO_LANCAMENTO_ROTULO = {
    "Album": "Álbum",
    "Live": "Ao vivo",
    "Compilation": "Coletânea",
}


def rotulo_tipo_lancamento(tipo: Any) -> str:
    """Tipo p/ o cabeçalho ("Álbum", "EP", "Single"...); vazio se desconhecido."""
    texto = str(tipo or "").strip()
    if not texto or texto == "Desconhecido":
        return ""
    return _TIPO_LANCAMENTO_ROTULO.get(texto, texto)


def rotulo_destino(path: Any, base: Any = None) -> str:
    """Pasta de destino p/ o cabeçalho: relativa a ``base`` quando couber.

    Mesmo ``destination_label`` do qobuz-dl-ultra.
    """
    if not path:
        return ""
    texto = str(path)
    if base:
        try:
            rel = os.path.relpath(texto, str(base))
        except ValueError:  # outro drive no Windows
            return texto
        if rel != "." and not rel.startswith(".."):
            return rel
    return texto


def cabecalho_download(kind: str, rows: list) -> None:
    """Cabeçalho de download sem linhas vazias (``print_download_header``).

    Campo que o modelo/API não traz (gravadora, ISRC, duração...) some da
    caixa em vez de sair em branco -- nada é inventado.
    """
    ui.header(kind, [(r, v) for r, v in rows if v not in (None, "")])


def _rotulo_faixa_missing(track: Track, volumes: int) -> str:
    """Número da faixa no ``.missing.txt``: "03" ou "02.03" multi-disco."""
    numero = f"{track.track_number or 0:02d}"
    if volumes and volumes > 1:
        return f"{track.volume_number or 1:02d}.{numero}"
    return numero


def _faixas_em_intervalos(numeros: list[int]) -> str:
    """Compacta números ordenados em intervalos, por exemplo ``01–10, 12``."""
    valores = sorted(set(numero for numero in numeros if numero > 0))
    if not valores:
        return ""
    trechos: list[str] = []
    inicio = anterior = valores[0]
    for numero in valores[1:]:
        if numero == anterior + 1:
            anterior = numero
            continue
        trechos.append(f"{inicio:02d}–{anterior:02d}" if inicio != anterior else f"{inicio:02d}")
        inicio = anterior = numero
    trechos.append(f"{inicio:02d}–{anterior:02d}" if inicio != anterior else f"{inicio:02d}")
    return ", ".join(trechos)


def _resumo_conteudo_por_disco(faixas: list[Track], videos: list[Video], discos: int) -> str:
    """Mostra as faixas/vídeos por disco sem inventar posição ausente da API."""
    if discos <= 1:
        return ""
    grupos: dict[int, dict[str, list[int]]] = {
        numero: {"faixas": [], "vídeos": []} for numero in range(1, discos + 1)
    }
    videos_sem_numero = {numero: 0 for numero in range(1, discos + 1)}
    videos_sem_disco = 0
    for track in faixas:
        disco = int(track.volume_number or 1)
        if disco in grupos and track.track_number:
            grupos[disco]["faixas"].append(int(track.track_number))
    for video in videos:
        disco_video = video.volume_number
        numero = video.track_number
        if disco_video is not None and disco_video in grupos:
            if numero:
                grupos[disco_video]["vídeos"].append(int(numero))
            else:
                videos_sem_numero[disco_video] += 1
        else:
            videos_sem_disco += 1

    partes: list[str] = []
    for disco, conteudo in grupos.items():
        faixa_txt = _faixas_em_intervalos(conteudo["faixas"])
        video_txt = _faixas_em_intervalos(conteudo["vídeos"])
        if faixa_txt or video_txt or videos_sem_numero[disco]:
            itens = []
            if faixa_txt:
                itens.append(f"faixas {faixa_txt}")
            if video_txt:
                itens.append(f"vídeos {video_txt}")
            if videos_sem_numero[disco]:
                itens.append(f"{videos_sem_numero[disco]} vídeo(s) sem numeração")
            partes.append(f"CD {disco:02d}: " + ", ".join(itens))
    if videos_sem_disco:
        partes.append(f"{videos_sem_disco} vídeo(s) sem posição de disco informada")
    if not partes:
        return "numeração por disco indisponível"
    return " · ".join(partes)


def indice_da_faixa(track: Track, album: Album, total_album: Any = None, *, fallback: Any = None) -> str:
    """Índice de exibição da faixa do álbum, pelo ``format_index`` do núcleo.

    1 disco: ``01/03`` (faixa/total do álbum); multi-disco: ``01.01``
    (disco.faixa, o total não entra); total desconhecido: ``03`` --
    nunca inventar o denominador. ``fallback`` é o número usado quando
    a API não traz ``track_number`` (posição na lista do álbum).
    """
    numero = track.track_number or fallback
    total = total_album if total_album else (album.number_of_tracks or None)
    return ui.format_index(numero, total, track.volume_number, album.number_of_volumes)


def numero_do_report(track: Track, album: Album, *, fallback: Any = None) -> str:
    """``numero`` da faixa no ``.report.json``: "03" ou "02.03" multi.

    O report do núcleo só guarda ``numero`` (não há campo de disco):
    no multi-disco o disco vai embutido nele (``01.01``, ``01.02``,
    ``02.01``...), que também é a ordem de ordenação do report --
    antes era só o número da faixa e o multi saía intercalado
    (01, 01, 02, 02). Na sentinela o disco vai em campo próprio
    (``disc``), ao lado do ``number`` da faixa.
    """
    return ui.format_index(
        track.track_number or fallback,
        None,
        track.volume_number,
        album.number_of_volumes,
    )


def criar_missing_placeholder(track: Track, folder: str, reason: str, volumes: int = 1) -> None:
    """Marcador ``<nº>. <título> [INDISPONÍVEL] 🅴.missing.txt`` na pasta.

    Mesmo arquivo/conteúdo do qobuz-dl-ultra (``create_missing_placeholder``):
    quem abre a pasta vê o que falta e por quê, sem abrir a sentinela.
    Best-effort: nunca derruba o download.
    """
    try:
        numero = _rotulo_faixa_missing(track, volumes)
        titulo = titulo_versao_canonico(track.title, track.version, False)
        titulo = titulo.replace("/", "-").replace("\\", "-")
        stem = stem_com_marcador(f"{numero}. {titulo} [INDISPONÍVEL]", bool(track.explicit))
        caminho = os.path.join(folder, f"{stem}.missing.txt")
        os.makedirs(folder, exist_ok=True)
        with open(caminho, "w", encoding="utf-8") as fh:
            fh.write(f"Faixa: {numero}. {titulo_exibicao_de(track)}\n")
            fh.write(f"Artista: {track.artist_names}\n")
            fh.write(f"Duração: {track.duration or 0}s\n")
            fh.write(f"Motivo: {reason}\n")
            fh.write("Status: Faixa indisponível para streaming na conta/região.\n")
    except Exception as exc:  # marcador é bônus, não requisito
        logger.debug("Falha ao criar .missing.txt em %s: %s", folder, exc)


def remover_missing_placeholder(folder: str, track: Track) -> bool:
    """Apaga o ``.missing.txt`` da faixa que acabou de baixar (retry).

    Mesmo critério do qobuz: sufixo ". <título> [INDISPONÍVEL].missing.txt"
    (🅴 último token; legado sem marcador/[E]/🅴 no meio também sai).
    """
    titulo = titulo_versao_canonico(track.title, track.version, False)
    seguro = titulo.replace("/", "-").replace("\\", "-")
    sufixos = {
        f". {seguro} [INDISPONÍVEL] 🅴.missing.txt",
        f". {seguro} [INDISPONÍVEL].missing.txt",
        f". {seguro} 🅴 [INDISPONÍVEL].missing.txt",
        f". {seguro} [E] [INDISPONÍVEL].missing.txt",
    }
    removido = False
    try:
        nomes = os.listdir(folder)
    except OSError:
        return False
    for nome in nomes:
        if any(nome.endswith(sufixo) for sufixo in sufixos):
            try:
                os.remove(os.path.join(folder, nome))
                removido = True
            except OSError:
                continue
    return removido


def is_dolby_codec(codec: str) -> bool:
    return codec_dolby(codec)


def dolby_file_format(codec: str) -> str:
    codec_l = (codec or "").lower()
    if "ac-4" in codec_l or "ac4" in codec_l:
        return "AC4"
    return "EAC3"


def is_dolby_atmos(
    value: str,
    modes: Optional[list[str]] = None,
    media_metadata_tags: Optional[list[str]] = None,
) -> bool:
    value_l = (value or "").upper()
    if value_l == DOLBY_ATMOS_TIER:
        return True
    if DOLBY_ATMOS_TIER in {(m or "").upper() for m in (modes or [])}:
        return True
    if DOLBY_ATMOS_TIER in {(t or "").upper() for t in (media_metadata_tags or [])}:
        return True
    return False


def format_real_quality(
    codec: str,
    bit_depth: Optional[int],
    sample_rate: Optional[int],
    *,
    bitrate_kbps: Optional[int] = None,
    atmos: bool = False,
) -> str:
    """Rótulo curto da qualidade real (``24bit/96kHz``, ``AAC 320 kbps``).

    Codec Dolby sem sinal de Atmos é EAC3/AC4 -- ``atmos=True`` só com
    sinal real do playback/catálogo. Sem dado, ``""``.
    """
    from tidal_dl.tags.qualidade import formato_do_codec

    qualidade = QualidadeReal(
        formato=formato_do_codec(codec),
        bits=bit_depth,
        taxa_hz=sample_rate,
        bitrate_kbps=bitrate_kbps,
        atmos=atmos,
    )
    return qualidade.rotulo_curto if qualidade.conhecida else ""


def rotulo_qualidade_faixa(track: TrackResult) -> str:
    """``FLAC 24bit/96kHz``/``AAC 320 kbps``/``Dolby Atmos`` da faixa."""
    qualidade = garantir_qualidade(track)
    if not qualidade.conhecida:
        return "qualidade desconhecida"
    rotulo = qualidade.rotulo_curto
    if qualidade.formato and rotulo != qualidade.formato and not rotulo.startswith(qualidade.formato):
        return f"{qualidade.formato} {rotulo}"
    return rotulo


def quality_fields(
    album_quality: str,
    cfg_quality: int,
    audio_modes=None,
    media_metadata_tags=None,
):
    """Estimativa PROVISÓRIA só de formato p/ a pasta antes de baixar.

    ``(formato, None, "")``: bits/taxa NUNCA são estimados (era o
    16/44,1 assumido e o ``[FLAC 24]`` sem taxa que viravam "real").
    A pasta nasce com ``[FLAC]``/``[AAC]`` e é corrigida no fim pelo
    agregado real -- sempre que houver ≥1 faixa com qualidade
    conhecida, completo ou parcial. ``[ATMOS]`` nunca nasce do sinal
    do catálogo: só entra no fim, se as músicas forem realmente
    Atmos sondadas nos arquivos/entrega; senão a etiqueta é a
    qualidade real dos arquivos (ex.: ``[FLAC 24/48]``). Catálogo
    Atmos nasce sem etiqueta de qualidade.
    """
    if is_dolby_atmos(album_quality, audio_modes, media_metadata_tags):
        return "", None, ""
    configured = max(0, min(int(cfg_quality), 4))
    album_rank = QUALITY_BY_NAME.get((album_quality or "").upper())
    if album_rank is not None:
        configured = min(configured, album_rank)
    name = QUALITY_MAP[configured]
    return ("AAC" if name in ("LOW", "HIGH") else "FLAC"), None, ""


def effective_quality(album: Album, configured: int) -> int:
    """Qualidade a pedir ao playback: a configurada, sem subir nem descer.

    Vale para ``-q/--quality``, ``quality`` do config.ini, a etapa do
    assistente e a pergunta da busca -- todos deságuam em
    ``settings.quality``. O máximo que o catálogo anuncia
    (``album.audio_quality``) não é teto nem piso do pedido: com 4 o
    playback é sondado no tier máximo mesmo num álbum só-LOSSLESS (o
    catálogo pode subestimar a faixa) e com menos que 4 o pedido sai
    exatamente no tier escolhido -- o fallback, quando permitido,
    desce a partir dele, e o dedup consulta o banco nessa qualidade.
    """
    return max(0, min(int(configured), 4))


def quality_request_reason(album: Album, configured: int, requested: int) -> str:
    """Motivo pré-download: nenhum.

    Diagnóstico só nasce de divergência REAL no playback (fallback,
    tier abaixo do pedido, Atmos indisponível) -- a antiga
    "sondagem do tier máximo" vazava no resumo até em sucesso, e o
    limite do catálogo era afirmado antes de o playback responder.
    Mantida por compatibilidade de chamada; devolve sempre ``""``.
    """
    return ""


def _falha_de_rede(resultado: Any) -> bool:
    """Resultado de faixa que falhou por rede (p/ o --adaptive-workers)."""
    erro = str(getattr(resultado, "error", "") or "").lower()
    if getattr(resultado, "success", True) or not erro:
        return False
    if re.search(r"\b(?:408|425|429|5\d{2})\b", erro):
        return True
    return any(
        marca in erro
        for marca in (
            "rede",
            "network",
            "http",
            "timeout",
            "timed out",
            "conex",
            "connection",
            "rate limit",
            "limite de requisi",
            "too many requests",
            "download",
            "segmento",
        )
    )


def _download_error_text(exc: BaseException) -> str:
    """Preserva o status HTTP transitório no resultado da faixa.

    A mensagem do corpo de um 429/5xx varia por resposta e não serve como
    sinal confiável para o limitador adaptativo. O prefixo estável mantém o
    status visível no resumo e permite que o limitador recue corretamente.
    """
    status = 429 if isinstance(exc, RateLimitError) else getattr(exc, "status", None)
    message = getattr(exc, "message", None) or str(exc) or type(exc).__name__
    if isinstance(status, int) and (status in {408, 425, 429} or status >= 500):
        return f"HTTP {status}: {message}"
    return message


def _excecao_do_worker_eh_fatal(exc: BaseException) -> bool:
    """Predicado ``is_fatal`` do pool: exceção que escapa é fatal.

    Falha comum de item nunca chega aqui como exceção: o job de
    download a converte em ``TrackResult`` de erro e os retroativos
    ``tags``/``lyrics`` a convertem em stats/bloco dentro do
    ``processar``. O que escapa do worker é o que não dá para seguir
    tentando no resto do lote -- ``AuthenticationError``/
    ``PreviewOnly`` (sessão morta, relançados pelo job), erro de
    saída (``BrokenPipeError`` ao imprimir, sem leitor do pipe),
    disco cheio e afins. É o comportamento aprovado de sempre do
    ``run_limited``; quem executa o fail-fast agora é o pool do
    ultra-core 0.9.1 (para de puxar/começar item, cancela os em voo
    uma vez, aguarda a limpeza e propaga a exceção original), sem
    supervisor/barreira/tradução locais.
    """
    return True


async def run_limited(
    items: Iterable[Any],
    worker: Callable[[int, Any], Awaitable[Any]],
    limit: int,
    *,
    adaptive: bool = False,
    inicio_adaptativo: Optional[int] = None,
) -> list:
    """Roda ``worker(indice, item)`` com no máximo ``limit`` ao mesmo tempo.

    Pool de workers fixos do ultra-core 0.9.1 (``run_pool``): ``limit``
    consumidores e fila limitada (``limit * 2``) com backpressure -- o
    produtor bloqueia com a fila cheia e nunca se cria uma
    tarefa/coroutine por faixa, nem com lote de 10 mil itens. O
    resultado volta na ordem original dos itens.

    Semântica de falha igual à de sempre, agora pelo contrato do
    núcleo: falha de faixa volta como ``TrackResult`` de erro (quem
    converte é o job); exceção que escapa do ``worker`` é fatal via
    ``is_fatal=_excecao_do_worker_eh_fatal`` -- o pool cancela os
    itens em voo, item ainda na fila nem começa e a exceção original
    sobe, sem tentar o resto do lote com a sessão morta ou sem
    saída. ``KeyboardInterrupt`` do worker (Ctrl+C detectado pelo
    polling de ``abort_event``, saída 130), ``SystemExit`` e
    ``CancelledError`` espontâneo também são fatais do núcleo e
    chegam ao chamador como eles mesmos, nos caminhos TaskGroup
    (3.11+) e manual (3.10) -- não capturar o ``CancelledError`` do
    pool como falha comum: cancelamento externo propaga como
    ``CancelledError`` após a limpeza, p/ o ``asyncio.run`` traduzir
    o Ctrl+C do terminal.

    Com ``adaptive`` (--adaptive-workers): falha de rede corta o limite
    pela metade (mínimo 1) e 4 downloads bons seguidos sobem 1, nunca
    acima do teto inicial — mesma regra do qobuz. O gate adaptativo
    mora dentro do worker do pool: os consumidores são ``limit``, mas
    só ``estado["atual"]`` executam por vez (começa em no máximo 2;
    com pipeline, ``inicio_adaptativo`` é proporcional ao teto
    ``2×workers`` p/ o ramp-up não estrangular rede+pós juntos).
    Quem espera vaga no gate é cancelado pelo pool se um fatal ou o
    cancelamento externo encerrar o lote: item novo não começa.
    """
    teto = max(1, limit)
    if not adaptive:
        return await run_pool(items, worker, workers=teto, is_fatal=_excecao_do_worker_eh_fatal)

    inicio = min(2, teto) if inicio_adaptativo is None else max(1, min(int(inicio_adaptativo), teto))
    estado = {"atual": inicio, "rodando": 0, "bons": 0}
    cond = asyncio.Condition()

    async def executar(indice: int, item: Any) -> Any:
        async with cond:
            while estado["rodando"] >= estado["atual"]:
                await cond.wait()
            estado["rodando"] += 1
        try:
            resultado = await worker(indice, item)
        finally:
            async with cond:
                estado["rodando"] -= 1
                cond.notify_all()
        async with cond:
            if _falha_de_rede(resultado):
                estado["atual"] = max(1, estado["atual"] // 2)
                estado["bons"] = 0
            elif getattr(resultado, "success", False):
                estado["bons"] += 1
                if estado["bons"] >= 4 and estado["atual"] < teto:
                    estado["atual"] += 1
                    estado["bons"] = 0
            cond.notify_all()
        return resultado

    return await run_pool(items, executar, workers=teto, is_fatal=_excecao_do_worker_eh_fatal)


async def _executar_job(indice: int, job: Callable[[], Awaitable[Any]]) -> Any:
    """Worker do pool p/ jobs do álbum: só cria a coroutine na vez do item.

    Os jobs entram como ``partial`` (descritor chamável), nunca como
    coroutine pronta -- é o que permite ao pool segurar o lote inteiro
    sem materializar uma tarefa/coroutine por faixa.
    """
    return await job()


# Marcador da pasta em qualquer caixa/espaçamento ("[incomplete]  X",
# "[IN PROGRESS]X"): retomada reconhece a mesma pasta em vez de criar
# outra ao lado e rebaixar o que já estava entregue (caso qobuz).
_MARCADOR_PASTA_RE = re.compile(r"^\[\s*(IN\s+PROGRESS|INCOMPLETE)\s*\]\s*", re.IGNORECASE)


def _marcador_pasta(nome: str) -> str:
    """``incomplete``/``in_progress`` do marcador da pasta, ou ``""``."""
    achado = _MARCADOR_PASTA_RE.match(nome)
    if not achado:
        return ""
    return "in_progress" if "PROGRESS" in achado.group(1).upper() else "incomplete"


def _sem_marcador_pasta(nome: str) -> str:
    return _MARCADOR_PASTA_RE.sub("", nome, count=1)


def _staging_path(destination: str) -> str:
    """Reserva um staging exclusivo no mesmo diretório do destino final."""
    directory = os.path.dirname(destination) or "."
    extension = os.path.splitext(destination)[1]
    fd, path = tempfile.mkstemp(prefix=".tidal-stage-", suffix=extension, dir=directory)
    os.close(fd)
    return path


def _publish_no_replace(staged: str, destination: str) -> None:
    """Publica sem substituir arquivo de outra tarefa.

    Hard-link atômico quando o sistema de arquivos suporta; onde não
    suporta (storage compartilhado emulado do Android/Termux, alguns
    volumes externos), cópia exclusiva (``xb``: falha se o destino
    nasceu no meio) + fsync, e o staging sai. Destino existente é
    ``FileExistsError`` nos dois caminhos -- nunca sobrescreve.
    """
    try:
        os.link(staged, destination)
    except FileExistsError:
        raise
    except OSError:
        # Sem hard link neste destino: publica copiando com exclusão.
        import shutil

        criado = False
        try:
            with open(staged, "rb") as origem, open(destination, "xb") as saida:
                criado = True
                shutil.copyfileobj(origem, saida, length=1024 * 1024)
                saida.flush()
                os.fsync(saida.fileno())
        except BaseException:
            # Cópia interrompida (disco cheio etc.): o parcial que ESTA
            # cópia criou sai do destino final, senão a retomada pula
            # a faixa como completa. Destino que já existia (xb recusou)
            # nunca é apagado. O staging fica p/ o chamador limpar.
            if criado:
                with contextlib.suppress(OSError):
                    os.unlink(destination)
            raise
        os.unlink(staged)
        return
    try:
        os.unlink(staged)
    except OSError:
        # Não retorne erro deixando mídia publicada que o chamador contará
        # como falha; reverta o link que acabamos de criar e propague.
        with contextlib.suppress(OSError):
            os.unlink(destination)
        raise


def _publish_track_files(
    staged_audio: str,
    final: str,
    staged_lrc: str | None,
    staged_ttml: str | None,
    *,
    substituir: bool = False,
) -> None:
    """Publica áudio e sidecars atomicamente, restaurando em falha."""
    audio_publicado = False
    backups: list[tuple[str, str]] = []
    publicados: list[str] = []
    try:
        if substituir and os.path.isfile(final):
            backup = final + ".~backup"
            os.replace(final, backup)
            backups.append((final, backup))
        _publish_no_replace(staged_audio, final)
        audio_publicado = True
        for staged, extensao in ((staged_lrc, ".lrc"), (staged_ttml, ".ttml")):
            if not staged:
                continue
            destino = os.path.splitext(final)[0] + extensao
            if os.path.isfile(destino):
                backup = destino + ".~backup"
                os.replace(destino, backup)
                backups.append((destino, backup))
            os.replace(staged, destino)
            publicados.append(destino)
    except OSError:
        for destino in publicados:
            remove_quiet(destino)
        if audio_publicado:
            remove_quiet(final)
        for destino, backup in backups:
            try:
                os.replace(backup, destino)
            except OSError:
                pass
        raise
    for _destino, backup in backups:
        remove_quiet(backup)


def _qualidade_sentinela(agregado: AgregadoQualidade) -> dict:
    """Agregado nas chaves da sentinela (``format`` + extras explícitos)."""
    dados = dict_agregado(agregado)
    formato = dados.pop("formato", "")
    qualidade: dict[str, Any] = {}
    if formato:
        qualidade["format"] = formato
    qualidade.update(dados)
    return qualidade


def _arquivo_e_da_faixa(caminho: str, track_id: Any) -> bool:
    """O arquivo é desta faixa? Prova: tag ``TIDALTRACKID`` igual.

    Sem tag legível não há prova (nome encurtado pode ser de outra
    faixa): devolve False e o download segue, publicando com sufixo
    em vez de pular a faixa errada.
    """
    try:
        from tidal_dl.tags.sessao import abrir_audio

        valores = abrir_audio(caminho).tags.get("TIDALTRACKID") or []
    except Exception:
        return False
    return any(str(valor) == str(track_id) for valor in valores)


def _rank_qualidade_existente(caminho: str) -> Optional[int]:
    """Tier aproximado do arquivo existente (probe), p/ upgrade.

    AAC 320=1, AAC menor=0, FLAC 16=2, FLAC 24=4. Atmos/desconhecida
    devolve None: sem prova, nunca rebaixa à toa.
    """
    try:
        qualidade = qualidade_de_arquivo(caminho)
    except Exception:
        return None
    if qualidade is None or not qualidade.conhecida or qualidade.atmos:
        return None
    if qualidade.formato == "AAC":
        return 1 if (qualidade.bitrate_kbps or 0) >= 256 else 0
    if qualidade.formato == "FLAC" or qualidade.bits:
        return 4 if (qualidade.bits or 0) > 16 else 2
    return None


def _precisa_upgrade_qualidade(track: Any, album: Any, caminho: str, pedido: int) -> bool:
    """Existente abaixo do pedido E do catálogo anunciado: upgrade.

    Sem catálogo maior que o existente, rebaixar só entregaria o
    mesmo tier de novo (à toa, em loop a cada rodada): fica como
    está e ``--force`` continua sendo a sondagem expressa.
    """
    catalogo: list[int] = [
        rank
        for fonte in (track, album)
        if (rank := QUALITY_BY_NAME.get(str(getattr(fonte, "audio_quality", "") or "").upper())) is not None
    ]
    if not catalogo:
        return False
    alvo = min(int(pedido), max(catalogo))
    atual = _rank_qualidade_existente(caminho)
    return atual is not None and atual < alvo


class Downloader:
    def __init__(
        self, api: Any, settings: TidalDLSettings, *, db_path: Optional[str] = None, sleep=asyncio.sleep
    ):
        self.api = api
        # Partida do download: directory/video_directory normalizadas
        # mesmo com settings montadas à mão (sem validate) -- "~/..." no
        # a-Shell cai em ~/Documents, não na raiz do container (EPERM).
        # Best-effort: vazio/raiz fica como veio e a criação da pasta de
        # trabalho devolve o erro nomeando o caminho.
        settings._normalizar_pastas(estrito=False)
        self.settings = settings
        self._settings_context: contextvars.ContextVar[Optional[TidalDLSettings]] = contextvars.ContextVar(
            f"tidal_settings_{id(self)}", default=None
        )
        self.db_path = None if settings.no_database else db_path
        self._sleep = sleep
        self._album_cache: dict[int, Album] = {}
        self._cover_cache: dict[str, Optional[bytes]] = {}
        self._album_tracks_cache: dict[int, list[Track]] = {}
        # Locks por chave dos caches acima: playlist paralela com faixas
        # do mesmo álbum não busca álbum/capa/faixas duplicado (corrida
        # check-then-await), como a capa Apple já fazia.
        self._album_locks: dict[int, asyncio.Lock] = {}
        # Um download por (pasta, vídeo) de cada vez: clipe repetido
        # fora dos fluxos que já deduplicam (álbum normal) não disputa
        # os mesmos temporários/final em paralelo.
        self._video_locks: dict[tuple[str, str], asyncio.Lock] = {}
        # Complementação de existente serializada por caminho real:
        # faixa repetida em playlist paralela encontra o mesmo arquivo
        # incompleto nas duas ocorrências e gravaria capa/letra no
        # lugar ao mesmo tempo (devin #181).
        self._completar_locks: dict[str, asyncio.Lock] = {}
        self._cover_locks: dict[str, asyncio.Lock] = {}
        # cover.jpg solto: uma gravação por destino de cada vez
        # (playlist paralela, faixas do mesmo álbum) e falha de escrita
        # lembrada p/ avisar uma vez só, sem repetir a tentativa por faixa.
        self._cover_file_locks: dict[str, asyncio.Lock] = {}
        self._cover_file_falhas: set[str] = set()
        # Canvas: download em andamento por álbum (sem reter bytes de
        # álbuns já gravados) + trava/falha por destino.
        self._canvas_tasks: dict[Any, asyncio.Task] = {}
        self._canvas_file_locks: dict[str, asyncio.Lock] = {}
        self._canvas_falhas: set[str] = set()
        self._album_tracks_locks: dict[int, asyncio.Lock] = {}
        # Capa Apple por álbum: (bytes, origem) -- buscada uma vez por
        # álbum; None = tentou e a Apple não serviu (cai p/ o Tidal).
        self._apple_cache: dict[Any, Optional[tuple]] = {}
        self._apple_locks: dict[Any, asyncio.Lock] = {}
        self._indice_locks: dict[str, asyncio.Lock] = {}
        # Caches de pasta/índice (desempenho): listdir por pasta com
        # assinatura (mtime da pasta), candidatas de álbum por
        # album_id, sentinela e identidade TIDALTRACKID por arquivo
        # (mtime+tamanho) e o .tidal-faixas.json em memória com flush
        # em lote/fim. Invalidação: assinatura mudou -> relê; escrita
        # nossa invalida a pasta afetada. Trava curta só p/ os dicts
        # (nunca durante I/O), p/ workers não serializarem nela.
        self._cache_lock = threading.Lock()
        self._listdir_cache: dict[str, tuple[int, tuple[str, ...]]] = {}
        self._pasta_album_cache: dict[tuple, tuple[tuple, tuple[str, ...]]] = {}
        self._sentinela_cache: dict[str, tuple[tuple[int, int] | None, Any]] = {}
        self._identidade_cache: dict[str, tuple[tuple[int, int], str]] = {}
        self._identidades_pasta_cache: dict[str, tuple[tuple[str, ...], dict[str, str]]] = {}
        self._indice_cache: dict[str, dict[str, str]] = {}
        self._indice_assinatura: dict[str, tuple[int, int] | None] = {}
        self._indice_sujo: dict[str, int] = {}
        self._indice_versao: dict[str, int] = {}
        self._http_apple = ClienteHttpTidal(getattr(api, "http", None))
        self._genre_lookup = GenreLookup(api)
        self._warned_tags = False
        self._warned_remux = False
        self._parallel = False
        self._workers = 1
        self._letras = lyr.BuscadorLetras(settings, http=self.api.http)
        # Blacklist (-b): arquivo ausente = sem filtro (padrão do qobuz).
        self._blacklist = selecao.carregar_blacklist(settings.blacklist)
        # Limite de banda global (--limit-rate > TIDAL_DL_LIMIT_RATE >
        # config; a precedência flag>config já veio das settings).
        rede.configurar_limite(settings.limit_rate)
        self._warned_verify = False
        self._warned_ffmpeg_wasm = False
        # Pipeline: semáforos de rede/pós-processamento da rodada atual.
        self._sem_rede: Optional[asyncio.Semaphore] = None
        self._sem_pos: Optional[asyncio.Semaphore] = None
        # Auxiliar (letra/gênero/MusicBrainz/capa de playlist): prefetch
        # conta no orçamento — no máximo ``workers`` buscas auxiliares
        # ao mesmo tempo, além dos streams (sem_rede) e do pós (sem_pos).
        self._sem_aux: Optional[asyncio.Semaphore] = None
        # Histórico SQLite em lote: acumula e grava de uma vez
        # (executemany) no fim da rodada / a cada 50 faixas.
        self._historico_pendente: list[tuple] = []
        # .report.json/report.html: atualizar por faixa regrava os dois
        # arquivos inteiros (O(N²) no álbum/playlist grande); acumula e
        # descarrega a cada 10 faixas ou 2 s, e sempre antes de fechar.
        self._report_pendente: list[tuple] = []
        self._report_ultimo_flush = time.monotonic()
        # Diário de erros que aprende (preguiçoso: só resolve a pasta
        # de config no primeiro download).
        self._diario: Any = None
        self._diario_tarefas: set = set()

    def _diario_erros(self) -> Any:
        if self._diario is None:
            from tidal_dl.nucleo.diario import diario_tidal

            self._diario = diario_tidal()
        return self._diario

    async def _diario_decisao_download(self, chave: str) -> None:
        """Consulta o diário antes de baixar; nunca pula nem rebaixa.

        Download é pedido expresso do usuário: falha repetida aprendida
        vira só registro no log (motivo nomeado, sem segredo) e a
        tentativa acontece igual, na qualidade pedida -- pular
        esconderia erro novo e rebaixar trocaria qualidade sem ordem.
        A consulta roda em segundo plano: esperar o executor aqui
        reordenava as linhas ``Baixando:`` do paralelo (devin/CI).
        """
        if not chave:
            return
        diario = self._diario_erros()
        if getattr(diario, "desligado", False):
            return

        async def consultar() -> None:
            decisao = await executores.rodar("pos", diario.decisao, "download", "tidal", chave)
            if decisao.acao != "tentar":
                logger.debug(
                    "Diário de erros: download já falhou %sx (%s: %s); tentando mesmo assim",
                    decisao.vezes,
                    decisao.tipo or "falha",
                    decisao.motivo or "sem resposta",
                )

        tarefa = asyncio.ensure_future(consultar())
        self._diario_tarefas.add(tarefa)
        tarefa.add_done_callback(self._diario_tarefas.discard)

    async def _diario_registrar_download(self, chave: str, resultado: TrackResult) -> None:
        """Aprende com o desfecho: sucesso limpa, falha temporária anota.

        Fallback de tier que entregou fica registrado com o tier que
        funcionou; ausência legítima (indisponível/preview) e arquivo
        já existente não viram penalidade. Motivo sanitizado pelo
        diário (sem URL/token) e gravação fora do laço.
        """
        if not chave or resultado.skipped:
            return
        diario = self._diario_erros()
        if getattr(diario, "desligado", False):
            return

        def anotar() -> None:
            if resultado.success:
                for origem, destino, motivo in resultado.fallback_steps:
                    diario.registrar_falha(
                        "download",
                        f"tidal-{origem}",
                        chave,
                        tipo="qualidade",
                        motivo=motivo,
                        fallback=destino,
                    )
                diario.registrar_sucesso("download", "tidal", chave)
                return
            tipo = _tipo_falha_download(resultado.error)
            if tipo is None:
                return
            fallback = resultado.fallback_steps[-1][1] if resultado.fallback_steps else ""
            diario.registrar_falha(
                "download",
                "tidal",
                chave,
                tipo=tipo,
                motivo=resultado.error,
                fallback=fallback,
            )

        await executores.rodar("pos", anotar)

    @property
    def settings(self) -> TidalDLSettings:
        """Settings desta operação, isoladas por contexto asyncio quando há fallback."""
        context = getattr(self, "_settings_context", None)
        local = context.get() if context is not None else None
        return local or self._base_settings

    @settings.setter
    def settings(self, value: TidalDLSettings) -> None:
        self._base_settings = value

    def _settings_operation(self) -> tuple[TidalDLSettings, contextvars.Token]:
        """Cria override local sem alterar settings compartilhadas pelo Downloader."""
        local = copy.copy(self.settings)
        return local, self._settings_context.set(local)

    @staticmethod
    def _preflight_download_root(path: str) -> None:
        """Cria o root ausente e prova uma escrita real antes do download."""
        os.makedirs(path, exist_ok=True)
        fd, probe = tempfile.mkstemp(prefix="~tmp_destination_check_", dir=path)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(b"ok")
                handle.flush()
                os.fsync(handle.fileno())
        finally:
            remove_quiet(probe)

    def _effective_download_root(self, root: str, kind: str, *, write_path: Optional[str] = None) -> str:
        """Prepara o destino resolvido pelo Tidal, com API comum ou preflight legado."""
        label = "directory" if kind == "áudio" else "video_directory"
        fallback_value = default_download_folder() if kind == "áudio" else default_video_folder()
        target_error: Optional[Exception] = None
        try:
            target = normalizar_pasta_download(root, label)
        except (OSError, ValueError) as exc:
            target, target_error = str(root), exc
        try:
            fallback = normalizar_pasta_download(fallback_value, label)
        except (OSError, ValueError) as fallback_error:
            raise DownloadError(
                f"Destino {kind} não gravável: {target!r} "
                f"({target_error or 'destino não preparado'}); o default do dispositivo/runtime "
                f"{fallback_value!r} também falhou ({fallback_error}). Nenhum arquivo foi salvo "
                "fora desses destinos."
            ) from fallback_error

        def destino_video(path: str) -> str:
            if kind != "vídeo":
                return path
            music = os.path.abspath(os.path.expanduser(self.settings.directory))
            return os.path.join(path, "Videos") if os.path.abspath(path) == music else path

        preferred_dir = destino_video(target) if target_error is None else None
        fallback_dir = destino_video(fallback)
        preferred_check = (write_path or preferred_dir) if target_error is None else None
        fallback_check = (
            self._rebase_destination(write_path, preferred_dir, fallback_dir)
            if write_path and preferred_dir
            else fallback_dir
        )

        if prepare_download_directory is not None and DownloadDirectoryUnavailableError is not None:
            try:
                prepared = prepare_download_directory(
                    preferred_check,
                    fallback_check,
                    preferred_error=target_error,
                )
            except DownloadDirectoryUnavailableError as exc:
                raise DownloadError(
                    f"Destino {kind} não gravável: {target!r} "
                    f"({exc.preferred_error}); default {fallback_value!r} "
                    f"também falhou ({exc.fallback_error}). Nada salvo fora deles."
                ) from exc
            effective = fallback if prepared.fallback_used else target
            if prepared.fallback_used:
                ui.warn(f"Destino {kind}: fallback nesta operação:")
                ui.emit_always(
                    f"  Configurado: {target}\n"
                    f"  Efetivo: {effective}\n"
                    f"  Motivo: {prepared.reason or target_error}\n"
                    "  config.ini preservado."
                )
            return effective

        # Compatibilidade com ultra-core 0.8.3 e instalações sem a API nova.
        try:
            if target_error is not None:
                raise target_error
            self._preflight_download_root(preferred_check or target)
            return target
        except (OSError, ValueError) as exc:
            target_error = exc
            try:
                if os.path.normcase(os.path.abspath(fallback_check)) == os.path.normcase(
                    os.path.abspath(preferred_check or target)
                ):
                    raise OSError("destino = default, também indisponível")
                self._preflight_download_root(fallback_check)
            except (OSError, ValueError) as fallback_error:
                raise DownloadError(
                    f"Destino {kind} não gravável: {target!r} "
                    f"({target_error}); default {fallback_value!r} "
                    f"também falhou ({fallback_error}). Nada salvo fora deles."
                ) from fallback_error
            ui.warn(f"Destino {kind}: fallback nesta operação:")
            ui.emit_always(
                f"  Configurado: {target}\n  Efetivo: {fallback}\n  Motivo: {target_error}\n"
                "  config.ini preservado."
            )
            return fallback

    @staticmethod
    def _rebase_destination(path: str, old_root: str, new_root: str) -> str:
        """Mantém a posição relativa do artefato ao trocar o root por fallback."""
        old_abs = os.path.abspath(old_root)
        path_abs = os.path.abspath(path)
        try:
            relative = os.path.relpath(path_abs, old_abs)
            if relative == os.pardir or relative.startswith(os.pardir + os.sep):
                relative = os.path.basename(path.rstrip(os.sep))
        except ValueError:
            relative = os.path.basename(path.rstrip(os.sep))
        return os.path.join(new_root, relative)

    async def download_album(
        self,
        album_id: Any,
        *,
        only_track_ids: Optional[set[str]] = None,
        force_album_dir: Optional[str] = None,
        suppress_header: bool = False,
        suppress_summary: bool = False,
        prefetched_items: Any = None,
    ) -> AlbumResult:
        """Executa um download com roots efetivos temporários, sem salvar config.

        ``prefetched_items``: tupla ou tarefa de ``get_album_with_items``
        lançada durante o álbum anterior (prefetch do próximo); erro da
        tarefa vira erro DESTE álbum, na vez dele.
        """
        local_settings, token = self._settings_operation()
        try:
            old_audio, old_video = local_settings.directory, local_settings.video_directory
            video_preflight_error = ""
            if prefetched_items is None:
                prefetched = await self.api.get_album_with_items(album_id)
            elif asyncio.isfuture(prefetched_items):
                prefetched = await prefetched_items
            else:
                prefetched = prefetched_items
            _album, _tracks, videos = prefetched
            # --so-videos não toca a raiz de áudio (nem cria/prova a
            # pasta): destino indisponível de música não pode travar
            # um download que é só de clipes.
            so_videos = bool(getattr(local_settings, "so_videos", False)) and only_track_ids is None
            audio_root = old_audio if so_videos else self._effective_download_root(old_audio, "áudio")
            local_settings.directory = audio_root
            video_root = old_video
            if videos:
                video_target = old_video
                if os.path.abspath(old_video) == os.path.abspath(old_audio):
                    video_target = os.path.join(old_video, "Videos")
                try:
                    video_root = self._effective_download_root(video_target, "vídeo")
                except DownloadError as exc:
                    # Vídeo é opcional por item: a indisponibilidade do destino não
                    # pode impedir o álbum de áudio, nem tentar outro caminho.
                    video_root = video_target
                    video_preflight_error = str(exc)
            local_settings.video_directory = video_root
            if force_album_dir and audio_root != old_audio:
                force_album_dir = self._rebase_destination(force_album_dir, old_audio, audio_root)
            return await self._download_album(
                album_id,
                only_track_ids=only_track_ids,
                force_album_dir=force_album_dir,
                suppress_header=suppress_header,
                suppress_summary=suppress_summary,
                prefetched_items=prefetched,
                video_preflight_error=video_preflight_error,
            )
        finally:
            self._settings_context.reset(token)

    async def download_track(self, track_id: Any) -> AlbumResult:
        local_settings, token = self._settings_operation()
        try:
            old_root = local_settings.directory
            effective = self._effective_download_root(old_root, "áudio")
            local_settings.directory = effective
            return await self._download_track(track_id)
        finally:
            self._settings_context.reset(token)

    async def download_playlist_tracks(
        self,
        title: str,
        tracks: list[Track],
        folder: str,
        *,
        creator: str = "",
        header_kind: str = "PLAYLIST",
        header_rows: Optional[list[tuple[str, str]]] = None,
        indices: Optional[list[int]] = None,
        total_indice: Optional[int] = None,
        ordem_m3u: Optional[list[Track]] = None,
        caminhos_existentes: Optional[dict[int, str]] = None,
        write_m3u: bool = True,
        aplicar_filtros: bool = False,
        como_albuns: Optional[bool] = None,
        effective_root: Optional[str] = None,
        playlist_id: str = "",
        videos: Optional[list[Video]] = None,
        ordem_itens: Optional[list[Track | Video]] = None,
        tipo: str = "playlist",
        tipo_lancamento: str = "Playlist",
        url_colecao: str = "",
        pasta_videos: str = "",
        videos_ignorados: int = 0,
    ) -> AlbumResult:
        local_settings, token = self._settings_operation()
        try:
            old_root = local_settings.directory
            effective = effective_root or self._effective_download_root(old_root, "áudio", write_path=folder)
            if effective_root is None and effective != old_root:
                folder = self._rebase_destination(folder, old_root, effective)
            local_settings.directory = effective
            return await self._download_playlist_tracks(
                title,
                tracks,
                folder,
                creator=creator,
                header_kind=header_kind,
                header_rows=header_rows,
                indices=indices,
                total_indice=total_indice,
                ordem_m3u=ordem_m3u,
                caminhos_existentes=caminhos_existentes,
                write_m3u=write_m3u,
                aplicar_filtros=aplicar_filtros,
                como_albuns=como_albuns,
                playlist_id=playlist_id,
                videos=videos,
                ordem_itens=ordem_itens,
                tipo=tipo,
                tipo_lancamento=tipo_lancamento,
                url_colecao=url_colecao,
                pasta_videos=pasta_videos,
                videos_ignorados=videos_ignorados,
            )
        finally:
            self._settings_context.reset(token)

    async def download_video(self, video_id: Any) -> AlbumResult:
        local_settings, token = self._settings_operation()
        try:
            old_root = local_settings.video_directory
            effective = self._effective_download_root(old_root, "vídeo")
            local_settings.video_directory = effective
            return await self._download_video(video_id)
        finally:
            self._settings_context.reset(token)

    def _video_root(self) -> str:
        # Settings já normalizadas na partida (~/... do a-Shell em
        # ~/Documents); normalizar de novo cobre troca manual posterior.
        try:
            root = normalizar_pasta_download(self.settings.video_directory, "video_directory")
        except ValueError:
            root = os.path.expanduser(self.settings.video_directory)
        music = os.path.abspath(os.path.expanduser(self.settings.directory))
        return os.path.join(root, "Videos") if os.path.abspath(root) == music else root

    def album_video_folder(self, album: Album) -> str:
        titulo_pasta = titulo_versao_canonico(album.title, album.version, False)
        name = sanitize_component(f"{album.artista_principal_pasta} - {titulo_pasta} ({album.year})")
        return os.path.join(self._video_root(), "Albums", name)

    def artist_video_folder(self, video: Video) -> str:
        """Destino do vídeo direto sem álbum conhecido: pasta do artista.

        Mesmo desenho de ``Albums/``/``Playlists/``: nada solto na raiz
        de vídeos; a pasta é só o 1º artista principal (arquivo/tags
        continuam com todos).
        """
        return os.path.join(self._video_root(), "Artists", sanitize_component(video.artista_principal_pasta))

    async def _album_do_video(self, video: Video) -> Optional[Album]:
        """Álbum do vídeo direto: o que a resposta trouxe ou ``get_album``.

        Só busca quando há ID sem título; falha de rede/catálogo degrada
        p/ a pasta do artista com aviso (não derruba o download), mas
        login expirado e cancelamento sobem — mascarar os dois viraria
        pasta errada silenciosa.
        """
        conhecido = video.album_conhecido()
        if conhecido is not None or not video.album_id:
            return conhecido
        try:
            return await self.api.get_album(video.album_id)
        except (AuthenticationError, asyncio.CancelledError):
            raise
        except Exception as exc:
            ui.warn(f"Álbum do vídeo não confirmado ({exc}); vai p/ pasta do artista.")
            logger.debug("get_album do vídeo %s falhou", video.id, exc_info=True)
            return None

    async def _fetch_bytes(self, url: str) -> Optional[bytes]:
        """Capa do Tidal em streaming, com o mesmo teto da capa Apple.

        Corpo inteiro via ``request`` não tinha teto: capa gigante (ou
        resposta errada) entrava inteira na memória. Acima de
        ``MAX_COVER_BYTES`` devolve None (sem capa), como a Apple.
        """
        try:
            async with self.api.http.stream(url) as resp:
                if resp.status >= 400:
                    return None
                anunciado = self._hdr(resp.headers, "content-length")
                if anunciado.isdigit() and not (0 < int(anunciado) <= MAX_COVER_BYTES):
                    return None  # teto conhecido pelo cabeçalho: nem lê o corpo
                pedacos: list[bytes] = []
                total = 0
                async for chunk in resp.iter_chunks(CHUNK_SIZE):
                    total += len(chunk)
                    if total > MAX_COVER_BYTES:
                        return None
                    pedacos.append(chunk)
        except NetworkError:
            return None
        dados = pedacos[0] if len(pedacos) == 1 else b"".join(pedacos)
        return dados or None

    def _configure_mode(self, track_count: int) -> str:
        workers = int(self.settings.max_workers)
        self._parallel = False
        label = "Sequencial"
        if self.settings.delay > 0:
            workers = 1
            label = "Sequencial (Safety Delay ativo)"
        elif workers > 1 and track_count > 1:
            self._parallel = True
            label = f"Paralelo ({workers} workers)"
        else:
            workers = 1
        self._workers = workers
        if self._sem_aux is None:
            self._sem_aux = asyncio.Semaphore(max(1, workers))
        return label

    async def _rodar_jobs(self, items: list, worker: Callable[[int, Any], Awaitable[Any]]) -> list:
        """Roda os itens da rodada com pipeline/adaptive conforme settings.

        ``items`` + ``worker(indice, item)`` vão para o pool com
        backpressure (``run_limited``/``run_pool``): nenhuma
        tarefa/coroutine por faixa é criada antes da vez dela.

        Pipeline (padrão com workers > 1; ``--no-pipeline`` desliga): a
        vaga de rede é liberada assim que o áudio baixa e o
        pós-processamento (remux/letras/tags/verificação) roda num
        semáforo próprio — até ``workers`` baixando + ``workers``
        pós-processando, com ``workers * 2`` consumidores no pool.
        Sem pipeline, a vaga é da faixa inteira, como sempre foi. Os
        semáforos de rede/pós são da rodada (instância), compartilhados
        por todos os itens dela; não há semáforo global entre lotes.
        """
        pipeline = self._parallel and self._workers > 1 and not self.settings.no_pipeline and len(items) > 1
        if pipeline:
            self._sem_rede = asyncio.Semaphore(self._workers)
            self._sem_pos = asyncio.Semaphore(self._workers)
            self._sem_aux = asyncio.Semaphore(self._workers)
            limite = self._workers * 2
        else:
            self._sem_rede = None
            self._sem_pos = None
            # Sequencial: 1 auxiliar por vez (letra/gênero da faixa atual).
            self._sem_aux = asyncio.Semaphore(1)
            limite = self._workers
        try:
            return await run_limited(
                items,
                worker,
                limite,
                adaptive=self.settings.adaptive_workers,
                # Pipeline: teto 2×workers (rede+pós); começar em 2
                # estrangulava os dois juntos até o ramp-up. Começa em
                # workers (metade do teto), recuo/ramp-up iguais.
                inicio_adaptativo=self._workers if pipeline else None,
            )
        finally:
            self._sem_rede = None
            self._sem_pos = None
            self._sem_aux = None
            await self._descarregar_historico()
            await self._descarregar_report()
            await self._descarregar_indice()

    async def _com_aux(self, fabrica: Callable[[], Any]) -> Any:
        """Roda busca auxiliar (letra/gênero/MB/capa) dentro do orçamento.

        Recebe a FÁBRICA da coroutine, não a coroutine pronta: ela só
        nasce depois da vaga. Tarefa cancelada antes de começar (ou
        esperando vaga) não deixa coroutine criada sem await --
        era o RuntimeWarning "coroutine was never awaited" de
        `buscar_letra`/`_genero_vigiado` quando o download falhava
        antes de o prefetch rodar.
        """
        sem = self._sem_aux
        if sem is None:
            return await fabrica()
        async with vigiar_async("aguardando vaga", motivo="aguardando_vaga"):
            await sem.acquire()
        try:
            return await fabrica()
        finally:
            sem.release()

    def _orcamento_janela(self) -> int:
        """Bytes prontos esperando escrita, por faixa (DASH/HLS).

        Orçamento total de ~32 MiB dividido pelas faixas em paralelo
        (mínimo 8 MiB por faixa): memória da janela declarada, não só
        contagem de segmentos.
        """
        return max(8 * 1024 * 1024, (32 * 1024 * 1024) // max(1, self._workers))

    async def _descarregar_historico(self) -> None:
        if self.db_path and self._historico_pendente:
            lote = list(self._historico_pendente)
            self._historico_pendente.clear()
            await executores.rodar("pos", historico.registrar_lote, self.db_path, lote)

    @staticmethod
    def _hdr(headers: dict, name: str) -> str:
        lname = name.lower()
        for key, value in (headers or {}).items():
            if key.lower() == lname:
                return str(value)
        return ""

    @classmethod
    def _content_range(cls, headers: dict) -> Optional[tuple[int, int, Optional[int]]]:
        """``Content-Range: bytes inicio-fim/total`` -> tupla ou ``None``."""
        bruto = cls._hdr(headers, "content-range").strip().lower()
        casamento = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+|\*)", bruto)
        if not casamento:
            return None
        inicio, fim = int(casamento.group(1)), int(casamento.group(2))
        total = None if casamento.group(3) == "*" else int(casamento.group(3))
        if fim < inicio or (total is not None and fim >= total):
            return None
        return inicio, fim, total

    def _partes_efetivas(self) -> int:
        """Conexões por arquivo BTS, no orçamento total de ~16 conexões."""
        pedido = max(1, min(int(self.settings.download_parts or 1), 4))
        teto = max(1, 16 // max(1, self._workers))
        return max(1, min(pedido, teto))

    def _segmentos_efetivos(self) -> int:
        """Segmentos DASH em paralelo por faixa (0 = automático).

        Automático divide o orçamento de ~16 conexões entre as faixas
        em paralelo (mínimo 2), como o segment_workers do qobuz.
        """
        pedido = int(self.settings.segment_workers or 0)
        if pedido > 0:
            return max(1, min(pedido, 16))
        base = min(8, max(2, (os.cpu_count() or 4) * 2))
        return max(2, min(base, 16 // max(1, self._workers)))

    async def _bts_em_partes(
        self, url: str, tmp: str, state: dict, name: str, bar_on: bool, partes: int
    ) -> bool:
        """Download BTS em faixas de bytes paralelas (--download-parts).

        Sonda com ``Range: bytes=0-0``; sem 206/total, devolve False e
        quem chama volta para a conexão única. Cada parte exige 206
        com ``Content-Range`` exatamente da faixa pedida: 200 (CDN
        ignorou o Range) gravaria o início do arquivo no deslocamento
        da parte -- corrompe, então volta p/ conexão única. Parte que
        passa do fim pedido é cortada na faixa.
        """
        async with self.api.http.stream(url, headers={**_HEADERS_MIDIA, "Range": "bytes=0-0"}) as response:
            if response.status in (401, 403, 404, 451):
                raise PermanentDownloadError(
                    f"HTTP {response.status}: áudio indisponível (região, direitos ou sessão)"
                )
            if response.status != 206:
                return False
            faixa = self._content_range(response.headers)
            if faixa is None or faixa[0] != 0 or faixa[1] != 0 or not faixa[2]:
                return False
            total = faixa[2]
        state["total"] = total
        if not state.get("announced"):
            self._preencher_meta_capa(state)
            meta = ui.join_meta(f"{total / (1024 * 1024):.1f} MB", state.get("capa", ""))
            ui.progress(ui.tail(f"Baixando: {name}", meta))
            state["announced"] = True
        faixas = []
        tamanho = (total + partes - 1) // partes
        for inicio in range(0, total, tamanho):
            faixas.append((inicio, min(total, inicio + tamanho) - 1))
        await _rodar_escrita_concluindo(_prealocar_arquivo, tmp, total)

        with progress.track_bar(total, " ⬇️", enabled=bar_on) as bar:
            ultimo_byte = [time.monotonic()]
            tarefa_barra = (
                asyncio.ensure_future(progress.vigiar_sem_dados(bar, lambda: ultimo_byte[0]))
                if bar_on
                else None
            )

            async def uma_parte(inicio: int, fim: int) -> None:
                esperado = fim - inicio + 1
                async with self.api.http.stream(
                    url, headers={**_HEADERS_MIDIA, "Range": f"bytes={inicio}-{fim}"}
                ) as response:
                    if response.status == 200:
                        raise _RangeIgnorado
                    if response.status != 206:
                        raise DownloadError(f"HTTP {response.status} ao baixar o áudio")
                    faixa = self._content_range(response.headers)
                    if faixa is None or faixa[0] != inicio or faixa[1] != fim:
                        raise _RangeIgnorado
                    if faixa[2] is not None and faixa[2] != total:
                        raise DownloadError("arquivo mudou de tamanho durante o download")
                    recebidos = 0
                    escritos = 0
                    buffer: list[bytes] = []
                    buffer_bytes = 0
                    async with _abrir_arquivo_async(tmp, "r+b") as out:
                        await _rodar_escrita_concluindo(out.seek, inicio)

                        async def descarregar() -> None:
                            nonlocal escritos, buffer, buffer_bytes
                            if not buffer:
                                return
                            gravados = await _rodar_escrita_concluindo(_gravar_pedacos, out, buffer)
                            buffer = []
                            buffer_bytes = 0
                            escritos += gravados
                            # Barra por bytes gravados, sem polling.
                            ultimo_byte[0] = time.monotonic()
                            bar.update(gravados)

                        async for chunk in response.iter_chunks(CHUNK_SIZE):
                            if progress.abort_event.is_set():
                                raise KeyboardInterrupt
                            if recebidos >= esperado:
                                break
                            pedaco = chunk[: esperado - recebidos]
                            recebidos += len(pedaco)
                            buffer.append(pedaco)
                            buffer_bytes += len(pedaco)
                            await rede.consumir(len(pedaco))
                            if buffer_bytes >= _BUFFER_ESCRITA:
                                await descarregar()
                        await descarregar()
                    if escritos < esperado:
                        raise DownloadError("download incompleto (parte)")

            tarefas = [asyncio.ensure_future(uma_parte(inicio, fim)) for inicio, fim in faixas]
            try:
                await asyncio.gather(*tarefas)
            except _RangeIgnorado:
                for tarefa in tarefas:
                    tarefa.cancel()
                await asyncio.gather(*tarefas, return_exceptions=True)
                state["bytes"] = 0
                return False
            except BaseException:
                for tarefa in tarefas:
                    tarefa.cancel()
                await asyncio.gather(*tarefas, return_exceptions=True)
                state["bytes"] = 0
                raise
            finally:
                if tarefa_barra is not None:
                    await progress.cancelar_e_recolher(tarefa_barra)
        state["bytes"] = total
        return True

    async def _bts_attempt(self, url: str, tmp: str, state: dict, name: str, bar_on: bool) -> None:
        partes = self._partes_efetivas()
        if partes > 1 and not state["bytes"]:
            if await self._bts_em_partes(url, tmp, state, name, bar_on, partes):
                return
        headers = dict(_HEADERS_MIDIA)
        if state["bytes"]:
            headers["Range"] = f"bytes={state['bytes']}-"
        async with self.api.http.stream(url, headers=headers) as response:
            if response.status in (401, 403, 404, 451):
                raise PermanentDownloadError(
                    f"HTTP {response.status}: áudio indisponível (região, direitos ou sessão)"
                )
            if response.status == 416:
                total = state.get("total", 0)
                if state["bytes"] and state["bytes"] == total:
                    return
                state["bytes"] = 0
                raise DownloadError("HTTP 416 antes de o arquivo local estar completo")
            if response.status not in (200, 206):
                raise DownloadError(f"HTTP {response.status} ao baixar o áudio")

            mode = "wb"
            faixa = self._content_range(response.headers)
            if state["bytes"] and response.status == 206 and faixa is not None:
                # Retomada só anexa se o CDN confirma o mesmo arquivo:
                # início exato e total igual ao já conhecido (URL nova
                # de outro encode não cola no prefixo antigo).
                total_conhecido = int(state.get("total") or 0)
                if faixa[0] == state["bytes"] and (
                    not total_conhecido or faixa[2] in (None, total_conhecido)
                ):
                    mode = "ab"
                else:
                    state["bytes"] = 0
            else:
                state["bytes"] = 0

            if response.status == 206 and mode == "wb" and (faixa is None or faixa[0] != 0):
                # Corpo parcial que não começa do zero não vira arquivo
                # inteiro: descarta e a nova tentativa pede sem Range.
                state["bytes"] = 0
                raise DownloadError("CDN devolveu faixa parcial inesperada")
            length_bruto = self._hdr(response.headers, "content-length")
            length = int(length_bruto) if length_bruto.isdigit() else 0
            total = state["bytes"] + length if length else 0
            if response.status == 206 and faixa is not None and faixa[2]:
                total = faixa[2]
            state["total"] = total
            if not state.get("announced"):
                self._preencher_meta_capa(state)
                # Largada da árvore: no paralelo sai com o tamanho quando o
                # servidor o informa; no sequencial já saiu antes (a barra
                # acompanha o resto). Capa entra como métrica, igual ao qobuz.
                meta = ui.join_meta(
                    f"{total / (1024 * 1024):.1f} MB" if total else "",
                    state.get("capa", ""),
                )
                ui.progress(ui.tail(f"Baixando: {name}", meta))
                state["announced"] = True

            with progress.track_bar(total, " ⬇️", enabled=bar_on, initial=state["bytes"]) as bar:
                ultimo_byte = [time.monotonic()]
                tarefa_barra = (
                    asyncio.ensure_future(progress.vigiar_sem_dados(bar, lambda: ultimo_byte[0]))
                    if bar_on
                    else None
                )
                try:
                    await self._bts_corpo(response, tmp, mode, state, total, bar, ultimo_byte)
                finally:
                    if tarefa_barra is not None:
                        await progress.cancelar_e_recolher(tarefa_barra)
        if total and state["bytes"] < total:
            raise DownloadError("download incompleto")

    async def _bts_corpo(
        self, response: Any, tmp: str, mode: str, state: dict, total: int, bar: Any, ultimo_byte: list
    ) -> None:
        async with _abrir_arquivo_async(tmp, mode) as out:
            buffer: list[bytes] = []
            buffer_bytes = 0

            async def descarregar() -> None:
                nonlocal buffer, buffer_bytes
                if not buffer:
                    return
                gravados = await _rodar_escrita_concluindo(_gravar_pedacos, out, buffer, state["bytes"])
                buffer = []
                buffer_bytes = 0
                # Retomada só conta o já gravado: buffer perdido
                # numa queda é rebaixado pelo Range, sem buraco.
                state["bytes"] += gravados
                ultimo_byte[0] = time.monotonic()
                bar.update(gravados)
                # Anel do Atalho por flush (1 MiB), não por chunk.
                progresso_bytes.registrar(tmp, state["bytes"], total or None)

            try:
                async for chunk in response.iter_chunks(CHUNK_SIZE):
                    if progress.abort_event.is_set():
                        raise KeyboardInterrupt
                    buffer.append(chunk)
                    buffer_bytes += len(chunk)
                    vigia.pulso()  # bytes chegando = não está travado (vigia do Atalho)
                    await rede.consumir(len(chunk))
                    if buffer_bytes >= _BUFFER_ESCRITA:
                        await descarregar()
            except asyncio.CancelledError:
                raise
            except BaseException:
                # Queda/aborto: grava o prefixo já recebido p/
                # a retomada por Range continuar dele, como
                # quando a escrita era por chunk.
                with contextlib.suppress(Exception):
                    await descarregar()
                raise
            await descarregar()

    async def _fetch_segment(self, url: str, faixa_bytes: Optional[tuple[int, int]] = None) -> bytes:
        """Segmento DASH do CDN, íntegro ou erro (nunca pedaço silencioso).

        Com faixa declarada no manifesto (SegmentList ``mediaRange``),
        pede ``Range`` como o app e exige 206 exato -- 200 só vale
        fatiando o arquivo inteiro localmente. Sem faixa, 206 só vale
        cobrindo o segmento inteiro. ``Content-Length`` divergente,
        corpo vazio e página de erro do CDN (HTML/JSON com 200) são
        falha repetível, não segmento concatenado.
        """
        headers = dict(_HEADERS_MIDIA)
        if faixa_bytes is not None:
            headers["Range"] = f"bytes={faixa_bytes[0]}-{faixa_bytes[1]}"
        pedacos: list[bytes] = []
        recebidos = 0
        async with self.api.http.stream(url, headers=headers) as response:
            if response.status in (401, 403, 404, 451):
                raise PermanentDownloadError(f"HTTP {response.status} em segmento DASH")
            if response.status >= 400:
                raise DownloadError(f"HTTP {response.status} em segmento DASH")
            tipo = self._hdr(response.headers, "content-type").lower()
            if tipo.startswith(("text/html", "application/json")):
                raise DownloadError("CDN devolveu página de erro em vez do segmento DASH")
            faixa = self._content_range(response.headers)
            if faixa_bytes is not None:
                if response.status == 206 and (faixa is None or (faixa[0], faixa[1]) != faixa_bytes):
                    raise DownloadError("CDN devolveu faixa de bytes diferente da pedida")
            elif response.status == 206 and (
                faixa is None or faixa[0] != 0 or (faixa[2] is not None and faixa[1] != faixa[2] - 1)
            ):
                raise DownloadError("CDN devolveu segmento DASH parcial")
            comprimento = self._hdr(response.headers, "content-length")
            esperado = int(comprimento) if comprimento.isdigit() else None
            async for chunk in response.iter_chunks(CHUNK_SIZE):
                if chunk:
                    pedacos.append(chunk)
                    recebidos += len(chunk)
                await rede.consumir(len(chunk))
        if esperado is not None and recebidos != esperado:
            raise DownloadError("segmento DASH truncado")
        if (
            faixa_bytes is not None
            and response.status == 206
            and recebidos != faixa_bytes[1] - faixa_bytes[0] + 1
        ):
            # Content-Range anuncia a faixa, mas o corpo pode vir curto
            # sem Content-Length: 206 incompleto não vira segmento
            # (devin #182).
            raise DownloadError("segmento DASH truncado")
        if faixa_bytes is None and response.status == 206 and faixa is not None and recebidos != faixa[1] + 1:
            raise DownloadError("segmento DASH truncado")
        dados = pedacos[0] if len(pedacos) == 1 else b"".join(pedacos)
        if faixa_bytes is not None and response.status == 200:
            # CDN ignorou o Range: fatia localmente, nunca concatena
            # o arquivo inteiro como se fosse o segmento.
            dados = dados[faixa_bytes[0] : faixa_bytes[1] + 1]
            if len(dados) != faixa_bytes[1] - faixa_bytes[0] + 1:
                raise DownloadError("segmento DASH truncado")
        if not dados:
            raise DownloadError("segmento DASH vazio")
        return dados

    async def _dash_attempt(
        self,
        urls: list,
        tmp: str,
        state: dict,
        name: str,
        bar_on: bool,
        faixas_bytes: Optional[list] = None,
    ) -> None:
        done = state["seg"]
        if not state.get("announced"):
            self._preencher_meta_capa(state)
            meta = state.get("capa", "")
            ui.progress(ui.tail(f"Baixando: {name}", meta))
            state["announced"] = True
        trabalhadores = self._segmentos_efetivos()
        # state["bytes"] já acumula tudo que gravou nas tentativas
        # anteriores (= tamanho do temporário): é o deslocamento
        # confirmado p/ truncar em falha parcial, sem somar a base
        # de novo (devin-ai #109: somar inseria zeros na retomada).
        with progress.track_bar(len(urls), " ↪️", unit="seg", enabled=bar_on, initial=done) as bar:
            ultimo_byte = [time.monotonic()]
            tarefa_barra = (
                asyncio.ensure_future(progress.vigiar_sem_dados(bar, lambda: ultimo_byte[0]))
                if bar_on
                else None
            )
            try:
                await self._dash_corpo(urls, tmp, state, bar, ultimo_byte, done, trabalhadores, faixas_bytes)
            finally:
                if tarefa_barra is not None:
                    await progress.cancelar_e_recolher(tarefa_barra)

    async def _dash_corpo(
        self,
        urls: list,
        tmp: str,
        state: dict,
        bar: Any,
        ultimo_byte: list,
        done: int,
        trabalhadores: int,
        faixas_bytes: Optional[list] = None,
    ) -> None:
        async with _abrir_arquivo_async(tmp, "ab" if done else "wb") as out:

            async def gravar(index: int, data: bytes) -> None:
                # Escritora separada da janela: state["seg"]/bytes só
                # avançam no prefixo contíguo já gravado, então a
                # retomada continua por contagem, como no sequencial.
                await _rodar_escrita_concluindo(_gravar_pedacos, out, [data], state["bytes"])
                state["seg"] = index + 1
                state["bytes"] += len(data)
                ultimo_byte[0] = time.monotonic()
                bar.update(1)
                bar.set_postfix_str(human_size(state["bytes"]))
                vigia.pulso()  # segmento gravado = sinal de vida (vigia)
                # Fração por segmentos: o total em bytes só se sabe no fim.
                progresso_bytes.registrar(tmp, state["seg"], len(urls))

            faixas = faixas_bytes or []

            def buscar(index: int):
                faixa = faixas[index] if index < len(faixas) else None
                if faixa is None:
                    return self._fetch_segment(urls[index])
                return self._fetch_segment(urls[index], faixa)

            await baixar_janela(
                buscar,
                gravar,
                total=len(urls),
                inicio=done,
                trabalhadores=trabalhadores,
                orcamento_bytes=self._orcamento_janela(),
                abort_check=progress.abort_event.is_set,
            )

    def _preencher_meta_capa(self, state: dict) -> None:
        """Métrica da capa no anúncio do stream, se ela já chegou.

        A busca corre em paralelo com o áudio: no anúncio (depois da
        primeira resposta da rede) ela normalmente já terminou; se
        ainda não, a métrica sai vazia em vez de segurar a largada ou
        prometer uma origem que não chegou.
        """
        if state.get("capa"):
            return
        pronta = self._capa_pronta(state.get("capa_tarefa"))
        if pronta is not None:
            state["capa"] = self._capa_meta(pronta[0], pronta[1])

    async def _download_stream(
        self,
        stream: Stream,
        tmp: str,
        name: str,
        capa: str = "",
        capa_tarefa: Optional[asyncio.Task] = None,
    ) -> int:
        attempts = self.settings.retries
        bar_on = self.settings.progress_bar and not self._parallel
        state: dict = {"bytes": 0, "seg": 0, "capa": capa, "capa_tarefa": capa_tarefa}

        def warn_retry(number: int, exc: BaseException) -> None:
            ui.warn(f"Falha de rede. Tentativa {number + 1}/{attempts} para {name} ({exc})")

        async def once() -> None:
            if progress.abort_event.is_set():
                raise KeyboardInterrupt
            if stream.is_dash and not stream.arquivo_unico:
                await self._dash_attempt(stream.urls, tmp, state, name, bar_on, stream.faixas_bytes)
            else:
                # BTS e DASH SegmentBase (MP4 único no CDN): streaming
                # com Range/retomada/partes, sem o arquivo residente.
                await self._bts_attempt(stream.urls[0], tmp, state, name, bar_on)

        try:
            await retry_async(
                once,
                attempts=attempts,
                base_delay=2.0,
                max_delay=32.0,
                retry_on=(NetworkError, DownloadError, OSError),
                give_up_on=(asyncio.CancelledError, KeyboardInterrupt, PermanentDownloadError),
                sleep=self._sleep,
                on_retry=warn_retry,
            )
        finally:
            progresso_bytes.concluir(tmp)  # sai da conta do anel do Atalho
        if state["bytes"] == 0:
            raise DownloadError("download vazio")
        return state["bytes"]

    def _info_ffmpeg(self) -> InfoFFmpeg:
        """Descoberta do ffmpeg da sessão + aviso wasm×nativo (1×).

        O aviso só sai quando o ffmpeg é de fato acionado (remux/
        verify), não em todo download que nem precisou dele.
        """
        info = descobrir_ffmpeg(getattr(self.settings, "ffmpeg_location", "") or "")
        if info.aviso_wasm and info.caminho and not self._warned_ffmpeg_wasm:
            ui.warn(info.aviso_wasm)
            self._warned_ffmpeg_wasm = True
        return info

    async def _sonda_ffmpeg(self, info: InfoFFmpeg):
        # Sonda é subprocesso síncrono cacheado: fora do laço p/ a
        # vigia de demora e a rede não travarem na primeira chamada.
        return await executores.rodar("pos", sondar_ffmpeg, info)

    async def _ffmpeg_remux(self, src: str, dst: str) -> tuple[bool, str]:
        """Remux DASH->FLAC via ffmpeg; (ok, motivo quando não)."""
        info = self._info_ffmpeg()
        if not info.caminho:
            return False, info.motivo_indisponivel()
        sonda = await self._sonda_ffmpeg(info)
        motivo = sonda.motivo_faltantes("o remux para FLAC", muxers=["flac"], demuxers=["mov"])
        if motivo:
            logger.debug("%s", motivo)
            return False, motivo
        async with vigiar_async("convertendo áudio", motivo="processando"):
            resultado = await executar_async(
                [
                    info.caminho,
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    src,
                    "-c:a",
                    "copy",
                    "-vn",
                    "-f",
                    "flac",
                    dst,
                ],
                timeout=FFMPEG_TIMEOUT,
                nostdin=True,
            )
        if resultado.timeout:
            logger.debug("ffmpeg travou por mais de %ss; abortado", FFMPEG_TIMEOUT)
            remove_quiet(dst)
            return False, f"ffmpeg passou do prazo de {FFMPEG_TIMEOUT}s no remux e foi encerrado"
        arquivo_valido = await executores.rodar(
            "scan", lambda: os.path.exists(dst) and os.path.getsize(dst) > 0
        )
        if not resultado.ok or not arquivo_valido:
            motivo = (
                motivo_feature_ausente(resultado, "o remux para FLAC")
                or f"ffmpeg falhou no remux de áudio: {resultado.motivo_curto()}"
            )
            logger.debug("%s (código %s)", motivo, resultado.returncode)
            await executores.rodar_concluindo("escrita", remove_quiet, dst)
            return False, motivo
        return True, ""

    async def _remux_flac(self, src: str, dst: str) -> dict:
        mode = self.settings.remux
        erro_python = ""
        if mode in ("auto", "python"):
            try:
                return await executores.rodar("pos", fmp4.remux_fmp4_flac, src, dst)
            except DownloadError as exc:
                if mode == "python":
                    raise
                erro_python = str(exc)
                logger.debug("remux Python falhou (%s); tentando ffmpeg", exc)
        if mode in ("auto", "ffmpeg"):
            ok, motivo_ffmpeg = await self._ffmpeg_remux(src, dst)
            if ok:
                return {}
            detalhe = f"ffmpeg: {motivo_ffmpeg}"
            if erro_python:
                detalhe = f"remux Python: {erro_python}; {detalhe}"
            raise DownloadError(f"não foi possível converter o stream para FLAC ({detalhe})")
        raise DownloadError("não foi possível converter o stream para FLAC (remux Python e ffmpeg falharam)")

    async def _capa_apple(
        self, album: Album, track: Optional[Track] = None, faixas: Optional[list] = None
    ) -> Optional[tuple]:
        """Capa Apple HQ do álbum: (bytes, COVER_SOURCE_APPLE) ou None.

        Mesma busca/prova de identidade do qobuz (ultra-core): UPC do
        álbum, ISRC/duração/posição da faixa quando há uma em mãos, nº de
        faixas, lista de faixas (separa Deluxe de padrão) e a capa 1280 do
        Tidal como imagem de referência. Os links Apple Music achados
        ficam registrados p/ as tags/COMMENT. Busca uma vez por álbum;
        qualquer falha devolve None (capa do Tidal).
        """
        if album.id in self._apple_cache:
            return self._apple_cache[album.id]
        # Playlist paralela: várias faixas do mesmo álbum pedem a capa ao
        # mesmo tempo -- uma busca só, as outras esperam o cache.
        async with self._apple_locks.setdefault(album.id, asyncio.Lock()):
            if album.id in self._apple_cache:
                return self._apple_cache[album.id]
            try:
                # Folga sobre o teto interno (busca+transferência já
                # limitados e registrados no diário em _capa_apple_buscar):
                # o corte externo é só rede de segurança, não a regra.
                return await asyncio.wait_for(
                    self._capa_apple_buscar(album, track, faixas),
                    timeout=PRAZO_CAPA_APPLE_S + 10,
                )
            except asyncio.TimeoutError:
                # Desiste de vez neste álbum: as faixas não repetem a busca.
                self._apple_cache[album.id] = None
                logger.debug("Capa Apple passou de %gs; usando a do Tidal", PRAZO_CAPA_APPLE_S)
                return None

    async def _capa_apple_buscar(
        self, album: Album, track: Optional[Track] = None, faixas: Optional[list] = None
    ) -> Optional[tuple]:
        resultado: Optional[tuple] = None
        limite = time.monotonic() + PRAZO_CAPA_APPLE_S
        captura = apple_links.iniciar_captura()
        try:
            titulo_apple, faixas_apple, total_faixas_apple, videos_apple = preparar_album_apple(
                album.full_title, faixas, album.number_of_tracks
            )
            async with vigiar_async(
                "buscando capa",
                servico="Apple",
                item=str(titulo_exibicao_de(album) or ""),
                validade=PRAZO_CAPA_APPLE_S,
            ):
                url, _fonte, _motivo = await get_apple_hq_cover(
                    session=self._http_apple,
                    upc=album.upc or None,
                    isrc=track.isrc if track else None,
                    artist=album.album_artist,
                    # Título + versão: "Rare (Deluxe)" não busca a edição padrão.
                    album=titulo_apple,
                    track_title=track.full_title if track else None,
                    release_kind=("single" if album.release_type == "Single" else "full"),
                    strict_edition=True,
                    album_tracks=faixas_apple,
                    deep_album_search=bool(faixas_apple),
                    fallback_countries=bool(faixas_apple),
                    duration=(track.duration or None) if track else None,
                    track_number=(track.track_number or None) if track else None,
                    disc_number=(track.volume_number or None) if track else None,
                    album_track_count=total_faixas_apple,
                    album_video_count=videos_apple,
                    reference_cover_url=cover_url(album.cover, 1280) or None,
                    prazo_s=max(0.0, limite - time.monotonic()),
                    fallback_capa="tidal",
                )
            if url:
                # Sucesso só com os bytes (devin #191): URL válida sem
                # transferência dentro do teto é falha aprendida, com
                # fallback Tidal nomeado -- não limpa penalidade à toa.
                from tidal_dl.apple.cover import prazo_transferencia_capa, registrar_diario_capa
                from tidal_dl.nucleo.diario import diario_tidal

                identidade = {
                    "upc": album.upc or None,
                    "isrc": track.isrc if track else None,
                    "artist": album.album_artist,
                    "album": titulo_apple,
                    "track_title": track.full_title if track else None,
                    "fallback_capa": "tidal",
                }
                restante_total = limite - time.monotonic()
                restante = await prazo_transferencia_capa(diario_tidal(), identidade, restante_total)
                dados = None
                falha_tipo = ""
                falha_motivo = ""
                if restante <= 0 and restante_total > 0:
                    # Pulada pelo diário no backoff: fallback entra sem
                    # registrar falha nova (não estende a penalidade).
                    logger.debug("Capa Apple pulada pelo diário p/ %s; usando a do Tidal", album.id)
                elif restante <= 0:
                    falha_tipo = "prazo"
                    falha_motivo = f"transferência da capa Apple excedeu o prazo de {PRAZO_CAPA_APPLE_S:g}s"
                else:
                    try:
                        dados, falha_tipo, falha_motivo = await asyncio.wait_for(
                            self._baixar_capa_apple(url), timeout=restante
                        )
                    except (asyncio.TimeoutError, TimeoutError):
                        dados = None
                        falha_tipo = "prazo"
                        falha_motivo = (
                            f"transferência da capa Apple excedeu o prazo de {PRAZO_CAPA_APPLE_S:g}s"
                        )
                if dados:
                    resultado = (dados, COVER_SOURCE_APPLE)
                    await registrar_diario_capa(diario_tidal(), identidade, sucesso=True, transferencia=True)
                elif falha_tipo:
                    # 404/tamanho incompatível não penaliza; 429/5xx/
                    # rede/prazo aprendem com o tipo real (devin #191).
                    await registrar_diario_capa(
                        diario_tidal(),
                        identidade,
                        sucesso=False,
                        motivo=falha_motivo,
                        tipo=falha_tipo,
                        transferencia=True,
                    )
                    logger.debug("Capa Apple sem bytes p/ %s; usando a do Tidal", album.id)
            elif _motivo:
                # Fallback nomeado no log; na tela, a origem real sai
                # uma vez ("Capa salva · Tidal"), igual ao qobuz.
                logger.debug("Capa Apple não serviu p/ %s: %s", album.id, _motivo)
        except Exception:
            logger.debug("Capa Apple indisponível p/ %s", album.id, exc_info=True)
            resultado = None
        finally:
            apple_links.finalizar_captura(captura, album.id, track.id if track else None)
        self._apple_cache[album.id] = resultado
        return resultado

    async def _baixar_capa_apple(self, url: str) -> tuple:
        """Baixa a capa Apple na maior resolução que couber no teto.

        HEADs em paralelo escolhem o maior tamanho <= 16 MiB e só ele é
        baixado, em streaming com aborto no teto — sem baixar o corpo
        inteiro dos tamanhos grandes para descartar em série.
        """
        return await baixar_capa_apple_cascata_detalhada(
            self._http_apple, url, _APPLE_COVER_SIZES, MAX_COVER_BYTES
        )

    async def _capa_com_origem(
        self, album: Album, tamanho: Any = None, track: Optional[Track] = None, faixas: Optional[list] = None
    ) -> tuple:
        """(bytes|None, origem): Apple HQ quando og_cover, senão Tidal."""
        if not (self.settings.embed_art or self.settings.save_cover_file):
            return None, COVER_SOURCE_TIDAL
        if getattr(self.settings, "og_cover", True):
            apple = await self._capa_apple(album, track, faixas)
            if apple:
                return apple
        try:
            return await self._cover(album, tamanho), COVER_SOURCE_TIDAL
        except FATAL:
            raise
        except asyncio.CancelledError:
            raise
        except Exception:
            # Capa é auxiliar: falha da CDN degrada p/ sem capa (como a
            # Apple já fazia), nunca derruba o álbum/playlist/faixa.
            logger.debug("Capa do Tidal indisponível p/ %s", album.id, exc_info=True)
            return None, COVER_SOURCE_TIDAL

    @staticmethod
    def _capa_pronta(tarefa: Optional[asyncio.Task]) -> Optional[tuple]:
        """(bytes, origem) se a tarefa compartilhada já terminou bem."""
        if tarefa is None or not tarefa.done() or tarefa.cancelled():
            return None
        if tarefa.exception() is not None:
            return None
        return tarefa.result()

    async def _aguardar_capa(self, tarefa: Optional[asyncio.Task]) -> tuple:
        """Espera a capa compartilhada sem poder cancelá-la p/ os outros.

        ``shield``: cancelar esta faixa não cancela a busca única do
        álbum que as outras faixas/vídeos ainda vão reaproveitar.
        """
        if tarefa is None:
            return None, COVER_SOURCE_TIDAL
        try:
            return await asyncio.shield(tarefa)
        except FATAL:
            raise
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("Busca de capa compartilhada falhou", exc_info=True)
            return None, COVER_SOURCE_TIDAL

    async def _aguardar_capa_antes_audio(self, finalizador: Optional[asyncio.Task], album: Album) -> None:
        """Capa primeiro: espera o finalizador antes do áudio, com prazo.

        A informação da capa (``Capa salva``/reuso, uma vez) sai antes
        da largada; falha não derruba e demora além de
        ``PRAZO_CAPA_APPLE_S`` avisa uma vez e libera o áudio -- a
        tarefa segue e cada faixa a aguarda nas tags (capa tardia sem
        rebaixar), igual ao qobuz.
        """
        if finalizador is None or finalizador.done():
            return
        try:
            await asyncio.wait_for(asyncio.shield(finalizador), timeout=PRAZO_CAPA_APPLE_S)
        except asyncio.TimeoutError:
            ui.skip(f"Capa: demorou mais de {PRAZO_CAPA_APPLE_S:g}s; seguindo sem esperar")
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("Capa antes do áudio falhou", exc_info=True)

    @staticmethod
    def _rotulo_origem_capa(cover_source: Optional[str]) -> str:
        """Origem da capa na tela, igual ao qobuz (tag guarda Apple/iTunes)."""
        if cover_source == COVER_SOURCE_APPLE:
            return "Apple (HQ)"
        return str(cover_source or COVER_SOURCE_TIDAL)

    def _anunciar_cover_existente(self) -> None:
        """Linha única do ``cover.jpg`` que já estava na pasta (qobuz)."""
        if self.settings.save_cover_file:
            ui.skip("Pulando cover art: cover.jpg (Já baixado)")

    async def _completar_cover_sol_existente(
        self, pasta: str, album: Album, track: Optional[Track] = None
    ) -> None:
        """``cover.jpg`` do álbum já existente: completa ou nomeia, 1 vez.

        Álbum/faixa que o banco pula não passava pelo finalizador da
        capa: faltando o solto, ele nunca entrava; existindo, nenhuma
        linha dizia isso (foto do single pela fila). Existente nunca
        é sobrescrito (pode ser personalizado) nem ganha origem
        inventada; faltando, busca única e ``Capa salva`` com a
        origem real (fallback Tidal nomeado). Só o destino solto:
        capa embutida faltante é completada e nomeada pelo fluxo de
        existente, sem anunciar como nova uma que já estava lá.
        """
        if not self.settings.save_cover_file:
            return
        if await executores.rodar("scan", os.path.exists, os.path.join(pasta, "cover.jpg")):
            self._anunciar_cover_existente()
            return
        cover, cover_source = await self._capa_com_origem(album, self.settings.embedded_art_size, track=track)
        tarefa = asyncio.ensure_future(asyncio.sleep(0, result=(cover, cover_source)))
        await self._finalizar_capa(tarefa, album, pasta_cover=pasta)

    async def _finalizar_capa(
        self,
        tarefa: asyncio.Task,
        album: Album,
        *,
        pasta_cover: Optional[str] = None,
        aviso_reuso: str = "",
        anunciar: bool = True,
    ) -> None:
        """Fecha a capa do álbum e anuncia o desfecho uma vez só.

        Espera a busca única, grava o ``cover.jpg`` solto (regra única:
        existente/personalizado fica) e diz o que houve antes do
        áudio e acima do booklet, em todo caminho (álbum, faixa
        avulsa, playlist, fila, retry, delegado, sequencial e
        paralelo -- todos caem aqui): ``Capa salva   cover.jpg ·
        Apple (HQ)``/``· Tidal`` quando gravou agora, ``Pulando
        cover art: cover.jpg (Já baixado)`` quando já existia (sem
        origem inventada p/ arquivo de outra rodada), ``Capa
        embutida · <origem>`` quando só embute (``save_cover_file``
        desligado ou playlist comum, sem pasta do álbum p/ o solto)
        e ``Pulando capa: nenhuma fonte disponível`` sem capa.
        ``aviso_reuso`` (playlist comum/vídeos) substitui a linha do
        solto, nunca soma com ela: uma linha por álbum. Quem chama
        aguarda esta tarefa antes da largada do áudio (capa
        primeiro, com prazo) e de novo antes de renomear a
        pasta/resumir, p/ o ``cover.jpg`` acompanhar. No Atalho a
        fachada ``ui`` suprime a linha (só o resumo total atravessa).
        """
        cover, cover_source = await self._aguardar_capa(tarefa)
        if not (self.settings.save_cover_file or self.settings.embed_art):
            return

        def _ok(mensagem: str) -> None:
            if anunciar:
                ui.ok(mensagem)

        def _skip(mensagem: str) -> None:
            if anunciar:
                ui.skip(mensagem)

        origem = self._rotulo_origem_capa(cover_source)
        if pasta_cover is not None and self.settings.save_cover_file:
            destino = os.path.join(pasta_cover, "cover.jpg")
            if await self._salvar_cover_sol(pasta_cover, album, cover, cover_source):
                _ok(f"Capa salva   cover.jpg · {origem}")
            elif await executores.rodar("scan", os.path.exists, destino):
                _skip("Pulando cover art: cover.jpg (Já baixado)")
            elif cover and self.settings.embed_art:
                # Solto não gravou (falha já avisada uma vez por
                # destino em _salvar_cover_sol): a embutida é o
                # desfecho real, nomeado sem repetir o erro.
                _ok(f"Capa embutida · {origem}")
            elif not cover:
                _skip("Pulando capa: nenhuma fonte disponível")
            return
        if aviso_reuso:
            if cover:
                _ok(aviso_reuso.replace("{origem}", origem))
            else:
                _skip("Pulando capa: nenhuma fonte disponível")
        elif cover and self.settings.embed_art:
            _ok(f"Capa embutida · {origem}")
        elif not cover:
            _skip("Pulando capa: nenhuma fonte disponível")

    async def _cover(self, album: Album, tamanho: Any = None) -> Optional[bytes]:
        """Capa no tamanho pedido (``embedded_art_size``/``saved_art_size``).

        ``org`` = o maior que a CDN do Tidal entrega (1280). Cache por
        (capa, tamanho): embutida e solta podem ser tamanhos diferentes,
        como no qobuz.
        """
        if not album.cover or not (self.settings.embed_art or self.settings.save_cover_file):
            return None
        # og_cover liga a busca Apple HQ (maior que couber); quando a capa
        # vem do Tidal, o tamanho pedido vale (embedded/saved_art_size),
        # sem forçar "org" por cima da configuração.
        lado = tamanho_capa(self.settings.embedded_art_size if tamanho is None else tamanho)
        chave = f"{album.cover}:{lado}"
        if chave in self._cover_cache:
            return self._cover_cache[chave]
        async with self._cover_locks.setdefault(chave, asyncio.Lock()):
            if chave not in self._cover_cache:
                url = cover_url(album.cover, lado)
                try:
                    self._cover_cache[chave] = await self._fetch_bytes(url) if url else None
                except Exception:
                    # Falha também é resultado da busca única: cacheia
                    # None (como a capa Apple) p/ nenhuma faixa do
                    # álbum repetir a mesma busca que já falhou.
                    # Cancelamento não cacheia: a próxima rodada pode
                    # buscar de novo.
                    self._cover_cache[chave] = None
                    raise
            return self._cover_cache[chave]

    async def _salvar_cover_sol(
        self, pasta: str, album: Album, cover: Optional[bytes], cover_source: Optional[str]
    ) -> bool:
        """Grava o ``cover.jpg`` solto em ``pasta``; True se gravou agora.

        Regra única de todos os fluxos (álbum normal, ``--so-videos``,
        faixa avulsa e playlist como álbuns): ``cover.jpg`` que já
        existe nunca é sobrescrito -- pode ser capa personalizada do
        dono -- e a capa solta é bônus: ``OSError`` ao criar a pasta ou
        gravar (EPERM do a-Shell, disco cheio) vira aviso uma vez por
        destino, nunca derruba álbum/vídeos/playlist/faixa. Apple serve
        embutida e solta (maior que couber, como no qobuz); Tidal
        respeita ``saved_art_size``. Trava por destino: faixas do mesmo
        álbum em paralelo não disputam o mesmo arquivo.
        """
        if not self.settings.save_cover_file:
            return False
        destino = os.path.join(pasta, "cover.jpg")
        chave = os.path.abspath(destino)
        locks = getattr(self, "_cover_file_locks", None)
        if locks is None:
            locks = self._cover_file_locks = {}
        falhas = getattr(self, "_cover_file_falhas", None)
        if falhas is None:
            falhas = self._cover_file_falhas = set()
        async with locks.setdefault(chave, asyncio.Lock()):
            # Conferência e gravação fora do laço: bytes da capa Apple
            # (até 16 MiB) gravados no event loop travavam as outras
            # faixas no a-Shell. Publicação atômica sem sobrescrever
            # existente (``_gravar_bytes_atomico``).
            if chave in falhas or (
                not getattr(self.settings, "force_download", False)
                and await executores.rodar("pos", _arquivo_ja_existe, pasta, destino, "cover.jpg")
            ):
                return False
            cover_sol = (
                cover
                if cover_source == COVER_SOURCE_APPLE
                else await self._cover(album, self.settings.saved_art_size)
            )
            if not cover_sol:
                return False
            if getattr(self.settings, "force_download", False) and os.path.isfile(destino):
                # --force não rebaixa cover.jpg válido: só candidata
                # superior troca a solta existente/personalizada.
                def _ler_existente() -> bytes:
                    try:
                        with open(destino, "rb") as handle:
                            return handle.read(MAX_COVER_BYTES + 1)
                    except OSError:
                        return b""

                existente = await executores.rodar("scan", _ler_existente)
                if existente and _capa_preservada([existente], cover_sol) is not None:
                    return False
            try:
                return await executores.rodar(
                    "escrita",
                    lambda: _gravar_bytes_atomico(
                        pasta,
                        destino,
                        cover_sol,
                        "cover.jpg",
                        bool(getattr(self.settings, "force_download", False)),
                    ),
                )
            except OSError as exc:
                falhas.add(chave)
                ui.warn(f"Não consegui salvar a capa em {pasta}: {exc}")
                return False

    async def _canvas_bytes(self, album: Album) -> Optional[bytes]:
        """Bytes do canvas do álbum, deduplicados só enquanto baixam.

        Faixas/destinos do mesmo álbum em paralelo compartilham a
        tarefa em andamento; concluída, ela sai do mapa e os bytes
        não ficam retidos na sessão (discografia não acumula canvas
        de álbum já gravado na memória). Destino que já tem o arquivo
        nem chama aqui (``_salvar_canvas`` confere antes).
        """

        async def baixar() -> Optional[bytes]:
            url = animated_cover_url(getattr(album, "video_cover", None), 1280)
            dados = await self._fetch_bytes(url) if url else None
            # Só MP4 de verdade (caixa ftyp): resposta errada/HTML da
            # CDN não vira canvas.mp4 preservado nas próximas rodadas.
            if dados is not None and dados[4:8] != b"ftyp":
                return None
            return dados

        tarefa = self._canvas_tasks.get(album.id)
        if tarefa is None:
            tarefa = asyncio.ensure_future(baixar())
            self._canvas_tasks[album.id] = tarefa
        try:
            return await tarefa
        finally:
            if tarefa.done() and self._canvas_tasks.get(album.id) is tarefa:
                del self._canvas_tasks[album.id]

    def _raiz_album_do_arquivo(self, caminho: str, album: Album) -> Optional[str]:
        """Raiz real do álbum a partir do arquivo que o banco registrou.

        Vale mesmo com ``--directory`` diferente na repetição: sobe da
        subpasta de disco (``CD 01``) p/ a raiz e só aceita pasta que
        prova ser deste álbum — sentinela do Tidal com o ID, ou a
        estrutura relativa completa da pasta do álbum.
        Pasta de playlist comum não passa e não recebe canvas.
        """
        if not caminho or not os.path.isfile(caminho):
            return None
        pasta = os.path.dirname(os.path.abspath(caminho))
        prefixo = getattr(self.settings, "multiple_disc_prefix", "CD") or "CD"
        if re.fullmatch(rf"{re.escape(prefixo)} \d+", os.path.basename(pasta)):
            pasta = os.path.dirname(pasta)
        if not os.path.isdir(pasta):
            return None
        payload = sentinel.read_sentinel(pasta)
        if payload:
            if payload.get("source") == "tidal" and str(payload.get("album_id") or "") in (
                "",
                str(album.id),
            ):
                return pasta
            return None

        # Sem sentinela, só a estrutura relativa completa distingue
        # álbum de playlist comum de mesmo nome (``Playlist/Art - Alb``
        # x ``Album/Art - Alb``); a raiz pode ser outro --directory.
        # Renderiza a pasta com duas qualidades bem diferentes: o
        # trecho que muda entre elas é o rótulo de qualidade (vale
        # qualquer valor real, misto incluso); o resto tem de bater
        # exato -- ``Playlist`` não vira ``Playlist FLAC``.
        # Formato de um componente só não distingue: não usar.
        def partes_relativas(agregado) -> list[str]:
            esperada = os.path.relpath(
                self.album_folder(album, agregado=agregado),
                self.settings.directory,
            )
            return [parte for parte in esperada.split(os.sep) if parte not in ("", ".", "..")]

        referencia = partes_relativas(
            agregar_qualidades([QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100)])
        )
        contraste = partes_relativas(agregar_qualidades([QualidadeReal(formato="AAC", bitrate_kbps=320)]))
        sem_rotulo = partes_relativas(agregar_qualidades([]))
        atuais = pasta.split(os.sep)
        if len(referencia) < 2 or len(atuais) < len(referencia):
            return None
        candidatas = atuais[-len(referencia) :]
        candidatas[-1] = _sem_marcador_pasta(candidatas[-1])
        if candidatas == sem_rotulo:
            return pasta
        if len(contraste) != len(referencia):
            return pasta if candidatas == referencia else None
        for atual, esperado, outro in zip(candidatas, referencia, contraste, strict=True):
            if esperado == outro:
                if atual != esperado:
                    return None
                continue
            prefixo = 0
            while prefixo < min(len(esperado), len(outro)) and esperado[prefixo] == outro[prefixo]:
                prefixo += 1
            sufixo = 0
            while (
                sufixo < min(len(esperado), len(outro)) - prefixo
                and esperado[-1 - sufixo] == outro[-1 - sufixo]
            ):
                sufixo += 1
            # Não cortar valor de campo no meio: FLAC x AAC compartilham
            # o sufixo AC, mas o token inteiro é o campo {format}.
            while prefixo > 0 and esperado[prefixo - 1].isalnum() and esperado[prefixo].isalnum():
                prefixo -= 1
            while sufixo > 0 and esperado[-sufixo].isalnum() and esperado[-sufixo - 1].isalnum():
                sufixo -= 1
            fim = len(esperado) - sufixo if sufixo else len(esperado)
            # Só tokens que o renderizador emite p/ qualidade, com os
            # separadores fixos entre campos ({quality_tag}] {quality}).
            token = (
                r"(?:FLAC|AAC|MP3|ATMOS|HI_RES_LOSSLESS|LOSSLESS|HIGH|LOW"
                r"|MIXED|misto|\d+(?:\.\d+)?(?:kHz|kbps)?)"
            )
            padrao = (
                re.escape(esperado[:prefixo])
                + token
                + r"(?:[ ·／\[\]()_-]+"
                + token
                + r")*"
                + re.escape(esperado[fim:])
            )
            if not re.fullmatch(padrao, atual):
                return None
        return pasta

    async def _salvar_canvas(self, pasta: str, album: Album) -> bool:
        """Grava ``canvas.mp4`` em ``pasta``; True se gravou agora.

        Opt-in (``animated_cover``, padrão desligado) e só quando o
        álbum traz ``videoCover``: sem canvas, nada extra e sem erro.
        Uma vez por álbum (download deduplicado; playlist agrupa pelo álbum,
        faixa avulsa usa a pasta dela), arquivo existente nunca é
        sobrescrito (inclusive variante de caixa) e qualquer falha —
        rede, resposta que não é MP4 ou escrita — vira aviso uma vez
        por destino, sem derrubar as músicas. ``cover.jpg`` e a capa
        embutida não são tocados; player sem suporte ignora o arquivo.
        """
        if not getattr(self.settings, "animated_cover", False):
            return False
        if not getattr(album, "video_cover", None):
            return False
        destino = os.path.join(pasta, "canvas.mp4")
        chave = os.path.abspath(destino)
        async with self._canvas_file_locks.setdefault(chave, asyncio.Lock()):
            # Conferência e gravação fora do laço (pool de escrita),
            # publicação atômica sem sobrescrever: cancelamento no
            # meio não deixa canvas truncado preservado.
            if chave in self._canvas_falhas or (
                not getattr(self.settings, "force_download", False)
                and await executores.rodar("pos", _arquivo_ja_existe, pasta, destino, "canvas.mp4")
            ):
                return False
            dados = await self._canvas_bytes(album)
            if not dados:
                self._canvas_falhas.add(chave)
                ui.warn(f"Não consegui baixar a capa animada do álbum {titulo_exibicao_de(album)}")
                return False
            try:
                gravou = await executores.rodar(
                    "escrita",
                    lambda: _gravar_bytes_atomico(
                        pasta,
                        destino,
                        dados,
                        "canvas.mp4",
                        bool(getattr(self.settings, "force_download", False)),
                    ),
                )
            except OSError as exc:
                self._canvas_falhas.add(chave)
                ui.warn(f"Não consegui salvar a capa animada em {pasta}: {exc}")
                return False
            if not gravou:
                return False
            ui.ok("CAPA ANIMADA: canvas.mp4 (uma vez no álbum)")
            return True

    def _capa_meta(self, cover: Optional[bytes], cover_source: Optional[str] = None) -> str:
        """Métrica de capa da largada (``capa Tidal (1280)``), forma do qobuz."""
        if not cover or not self.settings.embed_art:
            return ""
        if cover_source == COVER_SOURCE_APPLE:
            return "capa Apple (HQ)"
        rotulo = str(self.settings.embedded_art_size or "org")
        return f"capa Tidal ({rotulo})"

    async def _genero_vigiado(self, coro: Any, item: str = "") -> Any:
        async with vigiar_async("buscando gênero", servico="Apple", item=item):
            return await coro

    async def _musicbrainz_ids(self, track: Track, album: Album) -> Any:
        """IDs do MusicBrainz (opt-in), correspondência estrita do núcleo.

        Nunca derruba o download: sem correspondência ou com falha, None
        e as tags saem sem os IDs, como no qobuz.
        """
        try:
            async with vigiar_async(
                "consultando MusicBrainz",
                servico="MusicBrainz",
                item=str(track.title or ""),
                motivo="aguardando_vaga",
            ):
                return await musicbrainz.lookup_matching(
                    isrc=track.isrc or "",
                    title=track.title,
                    version=track.version,
                    album=album.title,
                    album_version=album.version,
                    artists=[a.name for a in track.artists if a.name],
                    artist_text=track.artist_names,
                    upc=album.upc or "",
                    duration=track.duration or None,
                    session=self._http_apple,
                )
        except Exception:
            logger.debug("MusicBrainz: falha ao buscar IDs", exc_info=True)
            return None

    # -- arquivos auxiliares (lote 4, iguais aos do qobuz) ----------------
    def _gerar_tracklist(self, album: Album, tracks: list, pasta: str) -> bool:
        """``<Álbum> - Tracklist.txt`` na pasta (desliga com no_credits).

        Mesmo formato do qobuz (geração no ultra-core); o Tidal não expõe
        gênero/compositor/descrição, então valem os textos de ausência de
        lá ("Unknown Genre" etc.) -- divergência que a plataforma impõe.
        O arquivo nasce cedo (morte no meio não perde o booklet), mas o
        anúncio sai depois da informação da capa e antes do áudio
        (`_anunciar_booklet`): capa primeira, acima do booklet, igual
        ao qobuz. Devolve True só quando gerou agora (anunciável).
        """
        if getattr(self.settings, "no_credits", False):
            return False
        from ultra_core.auxiliares import tracklist as _tracklist

        caminho_booklet = _tracklist.caminho_tracklist(pasta, self._nome_booklet(album), sanitize_component)
        if os.path.isfile(caminho_booklet) and not getattr(self.settings, "force_download", False):
            return False
        # Nasce com a qualidade PEDIDA, rotulada como pedida (nunca a
        # estimativa como se fosse do conteúdo); no fim do download a
        # linha é corrigida p/ o agregado real
        # (_atualizar_qualidade_tracklist). Se o processo morrer no
        # meio, o booklet não mente.
        qualidade = f"pedida {rotulo_pedido(self.settings.quality)}"
        # Saída nova é sempre 🅴 como último token, nunca [E].
        # Núcleo novo canonicaliza a partir do bool (título sem
        # marcador + explicito real -> conteúdo com 🅴 final; título
        # já com 🅴 e bool desligado teria o marcador removido).
        # Núcleo publicado formata [E] a partir do bool: nele o
        # marcador vai canonicalizado no título e o bool desligado.
        try:
            from ultra_core.explicito import titulo_com_marcador_explicito as _canon_core  # noqa: F401

            _nucleo_canoniza = True
        except Exception:
            _nucleo_canoniza = False
        if _nucleo_canoniza:
            titulo_dados = sem_marcadores(album.full_title)
            explicito_dados = bool(album.explicit)
        else:
            titulo_dados = titulo_exibicao_de(album)
            explicito_dados = False
        dados = {
            "titulo": titulo_dados,
            "artista": album.album_artist or "Unknown Artist",
            "compositor": "N/A",
            "rotulo": album.label or "Independent",
            "genero": "Unknown Genre",
            "data_lancamento": album.release_date or "Unknown Date",
            "qualidade": qualidade,
            "explicito": explicito_dados,
            "total_discos": album.number_of_volumes,
            "descricao": "",
            "faixas": [
                {
                    "numero": track.track_number or indice,
                    "disco": track.volume_number,
                    "titulo": (
                        sem_marcadores(track.full_title) if _nucleo_canoniza else titulo_exibicao_de(track)
                    ),
                    "explicito": bool(track.explicit) if _nucleo_canoniza else False,
                    "duracao": track.duration,
                    "artista": track.artist_names,
                    "creditos": [],
                }
                for indice, track in enumerate(tracks, start=1)
            ],
        }
        backup_booklet = ""
        try:
            if os.path.isfile(caminho_booklet):
                backup_booklet = caminho_booklet + ".~backup"
                os.replace(caminho_booklet, backup_booklet)
            gerou = bool(_tracklist.gerar_tracklist(pasta, dados, sanitizar=sanitize_component))
            if gerou:
                # O gerador nomeia pelo título canônico (com 🅴); o
                # nome estável do booklet é o de _nome_booklet.
                gerado = _tracklist.caminho_tracklist(pasta, titulo_dados, sanitize_component)
                if gerado != caminho_booklet and os.path.isfile(gerado):
                    if os.path.lexists(caminho_booklet):
                        remove_quiet(gerado)
                    else:
                        os.replace(gerado, caminho_booklet)
            if gerou and backup_booklet:
                remove_quiet(backup_booklet)
            elif backup_booklet:
                os.replace(backup_booklet, caminho_booklet)
            return gerou
        except Exception:
            if backup_booklet and os.path.isfile(backup_booklet):
                try:
                    os.replace(backup_booklet, caminho_booklet)
                except OSError:
                    pass
            logger.debug("Falha ao gerar o Tracklist.txt", exc_info=True)
            return False

    @staticmethod
    def _nome_booklet(album: Album) -> str:
        """Nome do booklet estável (sem ganhar marcador novo no meio).

        ``[E]`` legado vira ``🅴`` final se já havia marcador e o
        álbum é explícito; limpo (ou sem marcador no título) sai sem
        marcador. O conteúdo leva ``🅴`` final sempre que explícito.
        """
        if album.explicit and tem_marcador(album.full_title):
            return titulo_com_marcador(album.full_title, True)
        return sem_marcadores(album.full_title)

    def _anunciar_booklet(self, album: Album, pasta: str) -> None:
        """Anúncio do booklet: depois da capa, antes do áudio.

        Mesmo desenho do qobuz (`Gerando...` + `└─ Concluído: <arquivo>`),
        com o nome real do arquivo no tidal (`<Álbum> - Tracklist.txt`,
        não `Digital Booklet.txt`)."""
        from ultra_core.auxiliares import tracklist as _tracklist

        nome = os.path.basename(
            _tracklist.caminho_tracklist(pasta, self._nome_booklet(album), sanitize_component)
        )
        ui.step("Gerando booklet...")
        ui.ok(f"└─ Concluído: {nome}")

    def _atualizar_qualidade_tracklist(self, album: Album, pasta: str, agregado: AgregadoQualidade) -> None:
        """Corrige a linha QUALIDADE do Tracklist p/ o agregado real."""
        if getattr(self.settings, "no_credits", False):
            return
        from ultra_core.auxiliares import tracklist as _tracklist

        caminho = _tracklist.caminho_tracklist(pasta, self._nome_booklet(album), sanitize_component)
        if not os.path.isfile(caminho):
            return
        texto = agregado.texto_resumo() or "qualidade desconhecida"
        try:
            with open(caminho, encoding="utf-8") as fh:
                linhas = fh.read().splitlines(keepends=True)
            novas = [
                f"QUALIDADE : {texto}\n" if linha.startswith("QUALIDADE :") else linha for linha in linhas
            ]
            if novas != linhas:
                with open(caminho, "w", encoding="utf-8") as fh:
                    fh.writelines(novas)
        except OSError:
            logger.debug("Falha ao atualizar qualidade do Tracklist", exc_info=True)

    def _anexar_letras_tracklist(self, album: Album, pasta: str) -> Optional[str]:
        """Anexa as letras ao Tracklist.txt; devolve o nome se anexou.

        Varre a pasta e lê as letras: quem chama roda fora do laço e
        imprime o aviso (UI não sai de thread de executor).
        """
        if getattr(self.settings, "no_credits", False):
            return None
        from ultra_core.auxiliares import tracklist as _tracklist

        caminho = _tracklist.caminho_tracklist(pasta, self._nome_booklet(album), sanitize_component)
        try:
            with open(caminho, encoding="utf-8", errors="replace") as handle:
                if "ALBUM LYRICS" in handle.read():
                    return None
        except OSError:
            return None
        try:
            if _tracklist.anexar_letras(
                pasta,
                self._nome_booklet(album),
                sanitizar=sanitize_component,
                extensoes=(".flac", ".m4a", ".mp4", ".mp3"),
            ):
                return os.path.basename(
                    _tracklist.caminho_tracklist(pasta, self._nome_booklet(album), sanitize_component)
                )
        except Exception:
            logger.debug("Falha ao anexar letras ao Digital Booklet", exc_info=True)
        return None

    def _fechar_tracklist(self, album: Album, pasta: str, agregado: AgregadoQualidade) -> Optional[str]:
        """Qualidade real + letras no booklet, numa ida ao executor."""
        self._atualizar_qualidade_tracklist(album, pasta, agregado)
        return self._anexar_letras_tracklist(album, pasta)

    def _caminho_booklet(self, album: Album, pasta: str) -> str:
        from ultra_core.auxiliares import tracklist as _tracklist

        return _tracklist.caminho_tracklist(pasta, self._nome_booklet(album), sanitize_component)

    def _incompletudes_album(self, album: Album, pasta: str) -> list[str]:
        """Auditoria dos itens do álbum inteiro (capa solta/booklet).

        Só o que a configuração pede: ``cover.jpg`` com
        ``save_cover_file`` e booklet sem ``no_credits``. Existência
        vazia não prova nada; booklet com letra sidecar na pasta
        precisa trazer a seção de letras anexada. Sem prova, o
        marcador [INCOMPLETE] fica/volta e o resumo é parcial.
        """
        incompletudes: list[str] = []

        def _arquivo_com_conteudo(caminho: str) -> bool:
            try:
                return os.path.isfile(caminho) and os.path.getsize(caminho) > 0
            except OSError:
                return False

        if self.settings.save_cover_file and not _arquivo_com_conteudo(os.path.join(pasta, "cover.jpg")):
            incompletudes.append("sem cover.jpg")
        if not getattr(self.settings, "no_credits", False):
            booklet = self._caminho_booklet(album, pasta)
            if not _arquivo_com_conteudo(booklet):
                incompletudes.append("sem booklet")
            else:
                tem_sidecar = False
                for _raiz, _dirs, arquivos in os.walk(pasta):
                    if any(nome.lower().endswith((".lrc", ".ttml")) for nome in arquivos):
                        tem_sidecar = True
                        break
                if tem_sidecar:
                    try:
                        with open(booklet, encoding="utf-8", errors="replace") as handle:
                            conteudo = handle.read()
                    except OSError:
                        conteudo = ""
                    if "ALBUM LYRICS" not in conteudo:
                        incompletudes.append("booklet sem letras")
        return incompletudes

    def _completar_booklet_existente(
        self, album: Album, tracks: list, pasta: str, agregado: AgregadoQualidade
    ) -> Optional[str]:
        """Gera/fecha o booklet que falta antes de auditar o marcador."""
        if getattr(self.settings, "no_credits", False):
            return None
        booklet = self._caminho_booklet(album, pasta)
        try:
            if os.path.isfile(booklet) and os.path.getsize(booklet) == 0:
                os.remove(booklet)
        except OSError:
            pass
        if not os.path.isfile(booklet):
            self._gerar_tracklist(album, tracks, pasta)
        return self._fechar_tracklist(album, pasta, agregado)

    async def _report_faixa(
        self,
        pasta: str,
        track: Track,
        album: Album,
        numero: Any,
        resultado: TrackResult,
        *,
        tipo_default: str = "album",
        titulo_default: Optional[str] = None,
        id_default: str = "",
    ) -> None:
        """Acumula a faixa p/ o .report.json (descarrega em lote).

        Atualizar o report por faixa regrava ``.report.json`` +
        ``report.html`` inteiros a cada faixa (O(N²) em playlist
        grande). Coalescência: descarrega a cada 10 faixas ou 2 s, e
        sempre em ``_descarregar_report`` antes de fechar o report —
        o conteúdo final é o mesmo, na mesma ordem.
        """
        if resultado.success and resultado.skipped:
            status, motivo = "ok", "Arquivo já existente"
        elif resultado.success:
            status, motivo = "ok", ""
        else:
            status, motivo = "falha", resultado.error or ""
        self._report_pendente.append(
            (
                pasta,
                dict(
                    numero=str(numero).zfill(2),
                    item_id=track.id,
                    titulo=titulo_exibicao_de(track),
                    status=status,
                    artista=track.artist_names,
                    artista_album=album.album_artist,
                    tipo_lancamento=album.release_type,
                    motivo=motivo,
                    isrc=track.isrc or "",
                    tipo_default=tipo_default,
                    titulo_default=titulo_default,
                    id_default=id_default,
                ),
            )
        )
        if len(self._report_pendente) >= 10 or (time.monotonic() - self._report_ultimo_flush) >= 2.0:
            await self._descarregar_report()

    async def _descarregar_report(self) -> None:
        """Grava as atualizações de report acumuladas, em ordem."""
        if not self._report_pendente:
            return
        pendentes = list(self._report_pendente)
        self._report_pendente.clear()
        self._report_ultimo_flush = time.monotonic()
        # Coalescência REAL: lotes de no máximo 10 atualizações vão
        # concorrentes e o núcleo agrupa as da mesma pasta numa leitura/
        # gravação só (com fsync). A janela explícita também protege
        # contra um flush maior causado por vários chamadores próximos.
        limite = asyncio.Semaphore(10)

        async def atualizar(pasta: str, kwargs: dict) -> Any:
            async with limite:
                return await postprocess.update_track_status(pasta, **kwargs)

        for inicio in range(0, len(pendentes), 10):
            lote = pendentes[inicio : inicio + 10]
            resultados = await asyncio.gather(
                *(atualizar(pasta, kwargs) for pasta, kwargs in lote),
                return_exceptions=True,
            )
            for resultado in resultados:
                if isinstance(resultado, Exception):
                    logger.debug("Falha ao atualizar o relatório", exc_info=resultado)

    async def _album_for(self, track: Track) -> Album:
        if track.album_id in self._album_cache:
            return self._album_cache[track.album_id]
        async with self._album_locks.setdefault(track.album_id, asyncio.Lock()):
            if track.album_id not in self._album_cache:
                self._album_cache[track.album_id] = await self.api.get_album(track.album_id)
            return self._album_cache[track.album_id]

    def album_folder(
        self,
        album: Album,
        *,
        agregado: Optional[AgregadoQualidade] = None,
        quality_override: Optional[tuple[str, Optional[int], Any]] = None,
        artista: Optional[str] = None,
    ) -> str:
        """Pasta do álbum: provisória sem ``agregado``, real com ele.

        Sem agregado (antes de baixar) só o formato estimado entra
        (``[FLAC]``/``[AAC]``; catálogo Atmos nasce sem etiqueta --
        ``[ATMOS]`` só com Atmos realmente sondado nos arquivos);
        ``{bit_depth}``/``{sampling_rate}`` ficam vazios e ``{quality}``
        é o tier que seria pedido. Com o agregado real (fim do
        download, sempre que houver ≥1 faixa conhecida -- completo,
        parcial, faixa avulsa, retry, playlist-as-albums):
        ``{quality_tag}`` é ``agregado.quality_tag`` (``FLAC 24/96``,
        misto ``FLAC 24/96 · 16/44.1``, >3 ``FLAC misto``/``misto``;
        a ``/`` vira fullwidth ``／`` na sanitização do núcleo, senão
        viraria subpasta), ``{bit_depth}``/``{sampling_rate}``/
        ``{format}`` só quando uniforme (misto/desconhecida: vazios,
        sem órfão) e ``{quality}`` é o tier real entregue, ``MIXED``
        no misto -- nunca o configurado. Agregado só com
        desconhecidas (ou vazio: nada baixou): sem tag de qualidade
        falsa -- a provisória ``[FLAC]`` sai, como no qobuz, em vez de
        ficar órfã prometendo um formato que ninguém entregou. Com
        conhecidas + desconhecidas, a tag descreve as conhecidas (o
        resumo e a sentinela contam as desconhecidas).
        """
        if quality_override is not None and agregado is None:
            fmt_o, depth_o, rate_o = quality_override
            taxa_o = None
            if rate_o not in (None, ""):
                try:
                    taxa_o = int(round(float(str(rate_o).replace(",", ".")) * 1000))
                except ValueError:
                    taxa_o = None
            agregado = agregar_qualidades(
                [
                    QualidadeReal(
                        formato=None if fmt_o == "ATMOS" else fmt_o,
                        bits=depth_o,
                        taxa_hz=taxa_o,
                        atmos=fmt_o == "ATMOS",
                    )
                ]
            )
        if agregado is not None:
            # Cálculo central do núcleo (#137): uniforme [FLAC 24/48],
            # misto lista as distintas reais sem prometer a maior;
            # agregado_qualidade vence quality_tag velho/teto no
            # nome_pasta_album.
            values_qualidade = valores_template_agregado(agregado)
        else:
            fmt, _depth, _rate = quality_fields(
                album.audio_quality,
                self.settings.quality,
                album.audio_modes,
                album.media_metadata_tags,
            )
            pedido = max(0, min(int(self.settings.quality), 4))
            catalogo = album.max_quality_rank
            if catalogo is not None:
                pedido = min(pedido, catalogo)
            values_qualidade = {
                "format": fmt,
                "bit_depth": "",
                "sampling_rate": "",
                "quality_tag": fmt,
                "quality": QUALITY_MAP[pedido],
            }
        values = {
            "release_type": album.release_type,
            "album_artist": artista or album.artista_principal_pasta,
            "artist": artista or album.artista_principal_pasta,
            "album_title": titulo_versao_canonico(album.title, album.version, False),
            "album_title_base": sem_marcadores(album.title),
            "album": titulo_versao_canonico(album.title, album.version, False),
            "album_version": sem_marcadores(album.version),
            "version_tag": f"({sem_marcadores(album.version)})" if sem_marcadores(album.version) else "",
            "year": album.year,
            "release_date": album.release_date,
            **values_qualidade,
            "album_id": album.id,
            "album_url": _url_tidal("album", album.id, album.url),
            "label": album.label,
            "copyright": album.copyright,
            "upc": album.upc,
            "barcode": album.upc,
            "track_count": album.number_of_tracks,
            "disc_count": album.number_of_volumes,
            "explicit": album.explicit,
            "media_type": album.release_type,
        }

        def renderizar(template: str) -> str:
            return nome_pasta_album(values, _template_sem_vazios(template, values))

        # --fallback-folder-format: se o formato principal falhar (erro
        # de template ou resultado vazio/com placeholder cru), tenta o
        # alternativo e, por fim, o padrão do núcleo -- mesma escada do
        # qobuz, sem derrubar o download por nome de pasta.
        rel = ""
        for template in (
            self.settings.folder_format,
            self.settings.fallback_folder_format,
        ):
            nomes = {
                trecho.split("}")[0].split(":")[0].split("!")[0]
                for trecho in template.split("{")[1:]
                if "}" in trecho
            }
            if any(nome and nome not in values for nome in nomes):
                rel = ""
                continue
            try:
                rel = renderizar(template)
            except Exception:
                rel = ""
            if rel and rel != "." and "{" not in rel:
                break
            rel = ""
        if not rel:
            from tidal_dl.configuracao.constants import DEFAULT_FOLDER

            rel = renderizar(DEFAULT_FOLDER)
        # Orçamento de caminho (Windows 260/componente 255 bytes) e
        # colisão caixa/NFC-NFD: pasta existente com o mesmo nome é a
        # retomada e volta como veio; nome que só difere por caixa/
        # acento ganha sufixo em vez de misturar dois álbuns.
        return caminho_final(self.settings.directory, rel, reutilizar_sufixo=True)

    def track_basename(
        self,
        track: Track,
        album: Album,
        *,
        multi_disc: bool,
        qualidade: Optional[QualidadeReal] = None,
    ) -> str:
        """Nome da faixa; placeholders de qualidade só com a real dela.

        Sem ``qualidade`` (antes de baixar) ``{bit_depth}``/
        ``{sampling_rate}``/``{format}``/``{quality_tag}``/``{quality}``
        ficam vazios (sem órfão); depois do probe o arquivo é
        renomeado com a qualidade real da faixa
        (``_renomear_faixa_qualidade``). Antes era a estimativa do
        álbum p/ todas as faixas.
        """
        artista_arquivo = self._artista_principal_para_arquivo(track)
        values = {
            "track_number": track.track_number,
            "disc_number": track.volume_number,
            # Marcador único: {track_title} já canônico (um 🅴 se
            # explícita, nenhum se limpa) e a base sem marcador p/
            # "{track_title_base} ({version}) {explicit}" somar exatamente um.
            "track_title": titulo_versao_canonico(track.title, track.version, bool(track.explicit)),
            "track_title_base": sem_marcadores(track.title),
            "version": sem_marcadores(track.version),
            "track_artist": artista_arquivo,
            "artist": artista_arquivo,
            "album_artist": album.album_artist,
            "albumartist": album.album_artist,
            "album_title": titulo_versao_canonico(album.title, album.version, False),
            "album_title_base": sem_marcadores(album.title),
            "explicit": track.explicit,
            "track_id": track.id,
            "isrc": track.isrc,
            "year": album.year,
            # Placeholders pela qualidade real da faixa, cálculo
            # central do núcleo (#137); sem qualidade, tudo vazio.
            **valores_template_faixa(qualidade),
            "release_date": album.release_date,
        }
        template = (
            self.settings.multiple_disc_track_format
            if multi_disc and self.settings.multiple_disc_one_dir
            else self.settings.track_format
        )
        # Versão após o título em TODO filename (o template padrão
        # usa {track_title_base} e ela sumia: Live/Remix colidiam) e
        # exatamente um 🅴 final (nenhum se limpa), mesmo com
        # template salvo antigo sem {explicit}/{version}.
        return renderizar_stem_com_versao(
            template,
            values,
            lambda v: nome_faixa(v, _template_sem_vazios(template, v)),
            track.title,
            track.version,
            bool(track.explicit),
        )

    @staticmethod
    def _artista_principal_para_arquivo(track: Track) -> str:
        """Artista principal para nomes de arquivo, sem remover créditos das tags."""
        principais = [
            artist
            for artist in track.artists
            if (artist.type or "").strip().upper() == "MAIN"
            and artist.name
            and artist.name.casefold() not in {"unknown", "none", "null"}
        ]
        if principais:
            return join_artists(principais, track.artist.name)
        artista = str(track.artist.name or "").strip()
        if artista and artista.casefold() not in {"unknown", "none", "null"}:
            return artista
        for artist in track.artists:
            nome = str(artist.name or "").strip()
            if nome and nome.casefold() not in {"unknown", "none", "null"}:
                return nome
        return track.artist_names

    # -- caches de pasta/arquivo (assinatura antes de confiar) --------------
    def _garantir_caches(self) -> None:
        """Caches preguiçosos: instância montada sem __init__ não quebra."""
        if not hasattr(self, "_cache_lock"):
            self._cache_lock = threading.Lock()
            self._listdir_cache = {}
            self._pasta_album_cache = {}
            self._sentinela_cache = {}
            self._identidade_cache = {}
            self._identidades_pasta_cache = {}
            self._indice_cache = {}
            self._indice_assinatura = {}
            self._indice_sujo = {}
            self._indice_versao = {}
            self._indice_locks = {}

    def _nomes_pasta(self, pasta: str) -> tuple[str, ...]:
        """``listdir`` cacheado pela assinatura (mtime) da pasta.

        Entrada criada/removida/renomeada muda o mtime da pasta; a
        nossa própria escrita invalida explicitamente
        (``_invalidar_pasta``). Pasta inexistente devolve ``()`` sem
        cachear (ela pode nascer na próxima chamada).
        """
        self._garantir_caches()
        chave = os.path.abspath(pasta)
        try:
            assinatura = os.stat(pasta).st_mtime_ns
        except OSError:
            return ()
        with self._cache_lock:
            guardado = self._listdir_cache.get(chave)
        if guardado is not None and guardado[0] == assinatura:
            return guardado[1]
        try:
            nomes = tuple(os.listdir(pasta))
        except OSError:
            return ()
        with self._cache_lock:
            self._listdir_cache[chave] = (assinatura, nomes)
        return nomes

    def _invalidar_pasta(self, pasta: str) -> None:
        """Esquece listdir/candidatas sob ``pasta`` (escrita nossa)."""
        self._garantir_caches()
        chave = os.path.abspath(pasta)
        with self._cache_lock:
            self._listdir_cache.pop(chave, None)
            self._identidades_pasta_cache.pop(chave, None)
            pai = os.path.dirname(chave)
            self._listdir_cache.pop(pai, None)
            for chave_cache in list(self._pasta_album_cache):
                if os.path.dirname(os.path.abspath(str(chave_cache[1]))) == pai:
                    del self._pasta_album_cache[chave_cache]

    def _sentinela(self, pasta: str) -> Any:
        """Sentinela da pasta, cacheada por (mtime, tamanho) do arquivo."""
        self._garantir_caches()
        caminho = os.path.join(pasta, sentinel.SENTINEL_FILENAME)
        try:
            info = os.stat(caminho)
            assinatura: tuple[int, int] | None = (info.st_mtime_ns, info.st_size)
        except OSError:
            assinatura = None
        chave = os.path.abspath(pasta)
        with self._cache_lock:
            guardado = self._sentinela_cache.get(chave)
        if guardado is not None and guardado[0] == assinatura:
            return guardado[1]
        payload = sentinel.read_sentinel(pasta) if assinatura is not None else None
        with self._cache_lock:
            self._sentinela_cache[chave] = (assinatura, payload)
        return payload

    def _identidade(self, caminho: str) -> str:
        """TIDALTRACKID gravado, cacheado por (mtime, tamanho); '' sem prova."""
        self._garantir_caches()
        try:
            info = os.stat(caminho)
            assinatura = (info.st_mtime_ns, info.st_size)
        except OSError:
            return ""
        chave = os.path.abspath(caminho)
        with self._cache_lock:
            guardado = self._identidade_cache.get(chave)
        if guardado is not None and guardado[0] == assinatura:
            return guardado[1]
        try:
            from tidal_dl.tags.sessao import abrir_audio

            valores = abrir_audio(caminho).tags.get("TIDALTRACKID") or []
            identidade = str(valores[0]) if valores else ""
        except Exception:
            identidade = ""
        with self._cache_lock:
            self._identidade_cache[chave] = (assinatura, identidade)
        return identidade

    def _caminhos_template_qualidade(self, album: Album, *, incluir_legado: bool = True) -> list[str]:
        """Caminhos do template atual p/ cada qualidade real possível.

        Só p/ BUSCA de pasta existente e p/ reconhecer pasta achada
        pelo template atual (recalcular o caminho inteiro no fim):
        nunca criados por sinal de catálogo.
        """
        caminhos: list[str] = []
        for qualidades in (
            [QualidadeReal(atmos=True)],
            [QualidadeReal(formato="FLAC", bits=24, taxa_hz=96000)],
            [QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100)],
            [QualidadeReal(formato="AAC", bitrate_kbps=320)],
            # Agregado misto não tem formato comum: com
            # {album_title}/{format} o destino real é a pasta pai
            # sem formato (Disco), que a busca da próxima faixa
            # avulsa precisa reconhecer -- só com prova de ID do
            # álbum, como os demais caminhos de busca (Devin #217).
            [
                QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100),
                QualidadeReal(formato="AAC", bitrate_kbps=320),
            ],
        ):
            agregado = agregar_qualidades(qualidades)
            for artista in (None, album.album_artist):
                if artista is not None and (not incluir_legado or artista == album.artista_principal_pasta):
                    continue
                caminho = self.album_folder(album, agregado=agregado, artista=artista)
                if caminho not in caminhos:
                    caminhos.append(caminho)
        return caminhos

    def _eh_pasta_template_atual(self, album: Album, pasta: str) -> bool:
        """Pasta é do template atual (provisória/qualidade), não legada."""
        pai, folha = os.path.split(pasta.rstrip("/\\"))
        limpa = os.path.join(pai, _sem_marcador_pasta(folha))
        # Só o nome atual (1º principal): pasta legada com todos os
        # artistas é retomada no lugar, nunca migrada pelo download
        # (migração é do organize -- Devin #215).
        conhecidos = [
            self.album_folder(album),
            *self._caminhos_template_qualidade(album, incluir_legado=False),
        ]
        return os.path.abspath(limpa) in {os.path.abspath(c) for c in conhecidos}

    def _identidade_album_pasta(self, pasta: str, album: Album, *, excluir: tuple[str, ...] = ()) -> bool:
        """Áudio/índice da pasta prova o álbum (ID exato).

        MP4 bruto (--remux none) não tem tag: o índice da pasta
        guarda o ID do álbum junto ao da faixa (Devin #215).
        ``excluir`` poda subpastas que já são candidatas do mesmo
        álbum: com ``{album_title}/{format}``, a tag dentro de
        ``Disco/FLAC`` prova ``Disco/FLAC``, não torna o pai
        ``Disco`` (destino misto) candidato p/ faixa uniforme --
        senão a próxima FLAC caía no pai, separada (Devin #217).
        """
        indice = self._indice_faixas(pasta)
        # Só índice de pasta de ÁLBUM prova: playlist comum grava a
        # modalidade dela e nunca o ID do álbum da última faixa, e
        # índice sem modalidade (anterior a ela) não prova nada --
        # playlist homônima não vira pasta do álbum (Devin #215).
        if (
            indice.get("__modalidade__") == "album"
            and str(indice.get("__album_id__") or "") == str(album.id)
            and any(
                os.path.isfile(os.path.join(pasta, nome))
                for chave, nome in indice.items()
                if not chave.startswith("__") and isinstance(nome, str)
            )
        ):
            return True
        excluir_abs = tuple(os.path.abspath(p) for p in excluir)
        for raiz, dirs, arquivos in os.walk(pasta):
            dirs[:] = [
                nome_dir
                for nome_dir in dirs
                if os.path.abspath(os.path.join(raiz, nome_dir)) not in excluir_abs
            ]
            for nome in arquivos:
                if not nome.lower().endswith(AUDIO_EXTENSIONS):
                    continue
                try:
                    from tidal_dl.tags.sessao import abrir_audio

                    valores = abrir_audio(os.path.join(raiz, nome)).tags.get("TIDALALBUMID") or []
                except Exception:
                    continue
                if any(str(v) == str(album.id) for v in valores):
                    return True
        return False

    def _pasta_album_existente(
        self, album: Album, pasta_provisoria: str, base_faixa: str = ""
    ) -> Optional[str]:
        """Pasta do álbum que já existe no disco, em qualquer nome válido.

        A pasta final é corrigida p/ a qualidade real, então a
        provisória (``[FLAC]``) não encontra sozinha o álbum já
        baixado/parcial (``[FLAC 24／96]``, ``[INCOMPLETE] ...``).
        Procura irmãs com o mesmo nome-base (sem o colchete de
        qualidade) e confere a sentinela quando há uma (álbum de outro
        serviço/id não entra). Com ``base_faixa``, prefere a pasta que
        já tem o arquivo da faixa.
        """
        # Candidatos: nome novo (só artista principal) e nome legado
        # (todos os principais, de antes desta fatia) -- retomar a
        # pasta antiga em vez de duplicar o álbum; a migração do nome
        # é do `organize`, não do download. A sentinela valida o ID.
        provisorias = [pasta_provisoria]
        if album.album_artist != album.artista_principal_pasta:
            legada = self.album_folder(album, artista=album.album_artist)
            if legada != pasta_provisoria:
                provisorias.append(legada)
        # Busca também sob os pais das qualidades reais possíveis:
        # com {quality}/{format} no diretório pai, a 1ª faixa avulsa
        # Atmos foi p/ Album/DOLBY_ATMOS/... e a provisória estéreo
        # procurava só em Album/HI_RES_LOSSLESS -- a 2ª ficava fora
        # do álbum (Devin #215). São caminhos só de BUSCA (nunca
        # criados por sinal de catálogo): pasta vazia/sem sentinela e
        # sem áudio não é adotada, sentinela valida o ID.
        somente_busca: set[str] = set()
        for caminho_busca in self._caminhos_template_qualidade(album):
            if caminho_busca not in provisorias:
                provisorias.append(caminho_busca)
                somente_busca.add(caminho_busca)
        # Candidatas por album_id: playlist-as-albums/favoritos chamam
        # isto por faixa/álbum do mesmo artista -- sem cache era
        # listdir do pai + sentinela de cada irmã, toda vez. A
        # assinatura é o mtime de cada pai (pasta criada/renomeada
        # muda o pai); a prioridade por faixa é calculada fora.
        assinatura_pais = tuple(
            (pai, os.stat(pai).st_mtime_ns if os.path.isdir(pai) else None)
            for pai in {os.path.split(p.rstrip("/\\"))[0] for p in provisorias}
        )
        self._garantir_caches()
        chave_cache = (album.id, pasta_provisoria, tuple(provisorias))
        with self._cache_lock:
            guardado = self._pasta_album_cache.get(chave_cache)
        if guardado is not None and guardado[0] == assinatura_pais:
            candidatas = list(guardado[1])
        else:
            candidatas = self._candidatas_album(album, provisorias, somente_busca)
            with self._cache_lock:
                self._pasta_album_cache[chave_cache] = (assinatura_pais, tuple(candidatas))

        def prioridade(caminho: str) -> tuple:
            nome = os.path.basename(caminho)
            tem_faixa = bool(
                base_faixa
                and (
                    self._existing(caminho, base_faixa)
                    or any(
                        self._existing(os.path.join(caminho, sub), base_faixa)
                        for sub in self._nomes_pasta(caminho)
                        if os.path.isdir(os.path.join(caminho, sub))
                    )
                )
            )
            marcador = {"incomplete": 0, "in_progress": 1}.get(_marcador_pasta(nome), 2)
            return (0 if tem_faixa else 1, marcador, nome)

        candidatas.sort(key=prioridade)
        return candidatas[0] if candidatas else None

    def _candidatas_album(
        self, album: Album, provisorias: list[str], somente_busca: Optional[set[str]] = None
    ) -> list[str]:
        candidatas: list[str] = []
        for provisoria in provisorias:
            pai, folha = os.path.split(provisoria.rstrip("/\\"))
            folha_limpa = _sem_marcador_pasta(folha)
            base_nome = re.sub(r" \[[^\]]*\]$", "", folha_limpa)
            if not os.path.isdir(pai):
                continue
            for nome in sorted(self._nomes_pasta(pai)):
                caminho = os.path.join(pai, nome)
                if not os.path.isdir(caminho) or caminho in candidatas:
                    continue
                limpo = _sem_marcador_pasta(nome)
                if limpo not in (folha_limpa, base_nome) and not limpo.startswith(base_nome + " ["):
                    continue
                payload = self._sentinela(caminho)
                if payload:
                    if payload.get("source") != "tidal":
                        continue
                    if str(payload.get("album_id") or "") not in ("", str(album.id)):
                        continue
                # Subpasta que já é candidata do mesmo álbum
                # (Disco/FLAC) não prova o pai misto (Disco): a
                # prova tem de vir da própria pasta, de faixa nela
                # ou de subpasta de disco (Devin #217).
                caminho_abs = os.path.abspath(caminho)
                excluir = tuple(p for p in provisorias if os.path.abspath(p).startswith(caminho_abs + os.sep))
                if provisoria in (somente_busca or set()) and not (
                    payload
                    and payload.get("source") == "tidal"
                    and str(payload.get("album_id") or "") == str(album.id)
                    or self._identidade_album_pasta(caminho, album, excluir=excluir)
                ):
                    # Caminho aberto só pela busca de qualidade: áudio
                    # qualquer não prova o álbum -- homônimo de outro
                    # artista em outro formato não mistura (Devin
                    # #215). Sentinela com ID exato ou TIDALALBUMID.
                    continue
                if (
                    not payload
                    and (caminho != provisoria or provisoria in (somente_busca or set()))
                    and not any(
                        # .mp4 bruto (--remux none) também é áudio da
                        # pasta, com identidade pelo índice.
                        nome_arquivo.lower().endswith((*AUDIO_EXTENSIONS, ".mp4"))
                        for _raiz, _dirs, arquivos in os.walk(caminho)
                        for nome_arquivo in arquivos
                    )
                ):
                    # Pasta com o nome corrigido mas sem sentinela/áudio
                    # não é deste álbum: não adotar (nem sobrescrever).
                    continue
                candidatas.append(caminho)
        return candidatas

    def _renomear_pasta(self, origem: str, destino: str) -> bool:
        """``True`` só se a pasta terminou exatamente no destino."""
        efetivo = self._renomear_pasta_efetivo(origem, destino)
        return os.path.abspath(efetivo) == os.path.abspath(destino)

    def _renomear_pasta_efetivo(self, origem: str, destino: str) -> str:
        """Renomeia a pasta sem sobrescrever; devolve onde ela ficou.

        Destino existente não-vazio (outro álbum/faixas) nunca é
        apagado nem mesclado: devolve a origem e quem chama mantém a
        pasta atual e avisa. Destino vazio sai do caminho. Se a troca
        aninhada falhar no meio e a restauração também, o núcleo
        preserva o conteúdo numa temporária nomeada e é ESSE caminho
        que volta -- reduzir a booleano fazia a finalização apontar
        p/ a pasta antiga, sem o áudio (Devin #217).

        Contrato único do núcleo (``renomear_pasta_seguro``, classe
        do qobuz #176): destino ancestral (``Álbum/FLAC`` -> ``Álbum``
        misto) ou descendente (``Álbum`` -> ``Álbum/24``) troca via
        temporária irmã só com a cadeia limpa, e a raiz da biblioteca
        nunca renomeia -- antes o aninhado sempre recusava (pasta
        provisória com aviso falso) e a raiz renomeava inteira.
        Núcleo antigo sem a função mantém o caminho local abaixo, já
        com a guarda de raiz.
        """
        if os.path.abspath(origem) == os.path.abspath(destino):
            return destino
        raiz = str(getattr(self.settings, "directory", "") or "")
        try:
            from ultra_core.biblioteca import nomes as _nomes_nucleo

            _renomear_nucleo = getattr(_nomes_nucleo, "renomear_pasta_seguro", None)
        except Exception:
            _renomear_nucleo = None
        if callable(_renomear_nucleo):

            def _avisar(mensagem: str) -> None:
                # Destino ocupado quem avisa é quem chama (contexto
                # dele); raiz e conteúdo preservado na temporária
                # avisam aqui, senão somem no False genérico.
                if "raiz da biblioteca" in mensagem or "preservado em" in mensagem:
                    ui.warn(mensagem)

            final = str(_renomear_nucleo(origem, destino, raiz=raiz or None, avisar=_avisar) or origem)
            if os.path.abspath(final) == os.path.abspath(destino):
                self._atualizar_m3u8_renomeacao(origem, destino)
            elif os.path.abspath(final) != os.path.abspath(origem):
                # Conteúdo preservado na temporária: playlist que
                # apontava p/ a origem acompanha o caminho real.
                self._atualizar_m3u8_renomeacao(origem, final)
            return final
        if raiz and os.path.abspath(raiz) in (
            os.path.abspath(origem),
            os.path.abspath(destino),
        ):
            ui.warn(
                "Pasta é a raiz da biblioteca e não foi renomeada: "
                f"{os.path.basename(origem) or origem} (mantida)"
            )
            return origem
        if os.path.isdir(destino):
            try:
                if os.listdir(destino):
                    return origem
                os.rmdir(destino)
            except OSError:
                return origem
        elif os.path.exists(destino):
            return origem
        try:
            os.makedirs(os.path.dirname(destino) or ".", exist_ok=True)
            os.replace(origem, destino)
        except OSError:
            logger.debug("Não renomeei %s -> %s", origem, destino, exc_info=True)
            return origem
        self._atualizar_m3u8_renomeacao(origem, destino)
        return destino

    def _atualizar_m3u8_renomeacao(self, origem: str, destino: str) -> None:
        """Playlist .m3u8 que apontava p/ a pasta antiga acompanha.

        Retomar/completar álbum renomeia [INCOMPLETE] -> nome limpo e
        qualidade muda o pai ({quality}: LOSSLESS -> MIXED); sem isto
        os links salvos na playlist quebram. Varre só a vizinhança
        (raiz da biblioteca, profundidade curta) e recompõe o caminho
        inteiro da entrada, não só a folha (Devin #215).
        """
        origem_abs = os.path.abspath(origem)
        destino_abs = os.path.abspath(destino)
        if origem_abs == destino_abs:
            return
        raiz = str(getattr(self.settings, "directory", "") or "")
        if not raiz or not os.path.isdir(raiz):
            raiz = os.path.dirname(os.path.dirname(origem_abs))
        for atual, dirs, arquivos in os.walk(raiz):
            profundidade = os.path.relpath(atual, raiz).count(os.sep)
            if profundidade >= 3:
                dirs[:] = []
            for nome in arquivos:
                if not nome.lower().endswith(".m3u8"):
                    continue
                caminho = os.path.join(atual, nome)
                try:
                    with open(caminho, encoding="utf-8", errors="replace") as fh:
                        texto = fh.read()
                    # Linha a linha, resolvendo o caminho relativo
                    # contra a pasta do .m3u8: só troca quem aponta
                    # p/ ESTA pasta (mesmo nome sob outro artista e
                    # álbum na raiz, sem pai no link, ficam certos).
                    linhas = []
                    for linha in texto.splitlines(keepends=True):
                        conteudo = linha.strip()
                        if conteudo and not conteudo.startswith("#"):
                            alvo = conteudo.replace("\\", "/")
                            resolvido = os.path.abspath(os.path.join(atual, alvo))
                            if resolvido == origem_abs or resolvido.startswith(origem_abs + os.sep):
                                novo_abs = destino_abs + resolvido[len(origem_abs) :]
                                if os.path.isabs(alvo):
                                    novo_alvo = novo_abs
                                else:
                                    novo_alvo = os.path.relpath(novo_abs, atual)
                                if "/" in conteudo:
                                    novo_alvo = novo_alvo.replace(os.sep, "/")
                                fim = (
                                    "\r\n" if linha.endswith("\r\n") else "\n" if linha.endswith("\n") else ""
                                )
                                linha = novo_alvo + fim
                        linhas.append(linha)
                    novo = "".join(linhas)
                    if novo != texto:
                        with open(caminho, "w", encoding="utf-8") as fh:
                            fh.write(novo)
                except OSError:
                    continue

    def _agregado_pasta(self, pasta: str, resultados: list[TrackResult]) -> AgregadoQualidade:
        """Agregado das faixas baixadas + áudio que já morava na pasta.

        Faixa avulsa/playlist-as-albums numa pasta que já tinha outras
        faixas: a tag da pasta descreve a pasta inteira, não só a
        faixa nova (senão 1 faixa rotularia o álbum todo).
        """
        qualidades = [garantir_qualidade(r) for r in resultados if r.success]
        conhecidos = {os.path.abspath(r.path) for r in resultados if r.path}
        for raiz, _dirs, arquivos in os.walk(pasta):
            for nome in sorted(arquivos):
                if not nome.lower().endswith((".flac", ".m4a", ".mp4", ".mp3")):
                    continue
                caminho = os.path.join(raiz, nome)
                if os.path.abspath(caminho) in conhecidos:
                    continue
                # Atmos já na pasta só com prova no arquivo (©cmt),
                # senão o agregado rebaixava p/ EAC3 (Devin #215).
                qualidades.append(qualidade_de_arquivo(caminho))
        return agregar_qualidades(qualidades)

    @staticmethod
    def _destino_preservando_pasta(pasta_atual: str, agregado: AgregadoQualidade) -> str:
        """Destino corrigindo só a qualidade, sem migrar o nome da pasta.

        Pasta legada/existente (ex.: todos os artistas, ou formato de
        pasta antigo) mantém pai e nome-base; só o colchete de
        qualidade da folha é trocado pelo agregado real (ou sai, sem
        qualidade conhecida). Renomear p/ o formato novo é do
        `organize` retroativo, não do download/retry.
        """
        pai, folha = os.path.split(pasta_atual.rstrip("/\\"))
        folha = _sem_marcador_pasta(folha)
        m = re.match(r"^(.*) \[([^\]]*)\]$", folha)
        # Só colchete de QUALIDADE é trocado/removido: [Deluxe] e
        # afins são parte do título/formato e ficam intactos.
        if m and re.match(
            r"(?i)(FLAC|AAC|ATMOS|MP3|M4A|EAC3|AC-?3|DTS|MIXED|HI_?RES)([ /／·].*)?$",
            m.group(2).strip(),
        ):
            base = m.group(1)
            folha = f"{base} [{agregado.quality_tag.replace('/', '／')}]" if agregado.quality_tag else base
        return os.path.join(pai, folha)

    def _corrigir_pasta(
        self,
        album: Album,
        pasta_atual: str,
        agregado: AgregadoQualidade,
        resultados: list[TrackResult],
    ) -> str:
        """Corrige o nome da pasta p/ o agregado real; devolve a pasta final.

        Com ≥1 qualidade conhecida, a tag vira a real; sem nenhuma
        (desconhecida), a tag provisória ``[FLAC]``/``[AAC]`` sai --
        pasta sem qualidade no nome, como no qobuz, em vez de órfã
        prometendo formato não entregue. Destino existente: mantém a
        atual e avisa, sem sobrescrever. Atualiza caminhos dos
        resultados e a qualidade da sentinela, quando há uma na pasta.
        """
        # Pasta existente/legada não migra de nome no download: só a
        # qualidade é corrigida (migração é do `organize`). Pasta do
        # template atual achada sob outra qualidade ({quality}/
        # {format} no pai) recalcula o caminho inteiro pelo agregado
        # real -- senão álbum misto ficava no pai da 1ª faixa em vez
        # de MIXED (Devin #215).
        if self._eh_pasta_template_atual(album, pasta_atual):
            destino = self.album_folder(album, agregado=agregado)
        else:
            destino = self._destino_preservando_pasta(pasta_atual, agregado)
        # Pasta [INCOMPLETE] continua incompleta, só troca a qualidade.
        nome_atual = os.path.basename(pasta_atual.rstrip("/\\"))
        if _marcador_pasta(nome_atual) == "incomplete":
            pai, folha = os.path.split(destino)
            destino = os.path.join(pai, MARK_INCOMPLETE + folha)
        if os.path.abspath(destino) == os.path.abspath(pasta_atual):
            self._atualizar_sentinela_qualidade(pasta_atual, agregado, resultados)
            return pasta_atual
        efetivo = self._renomear_pasta_efetivo(pasta_atual, destino)
        if os.path.abspath(efetivo) != os.path.abspath(destino):
            # Recusa mantém a atual; falha no meio preserva numa
            # temporária nomeada -- nos dois casos é o caminho
            # efetivo que guarda o áudio e recebe sentinela/paths.
            ui.warn(
                f"Pasta mantida em {os.path.basename(efetivo)}: "
                f"o destino {os.path.basename(destino)} já existe."
            )
        for resultado in resultados:
            if resultado.path.startswith(pasta_atual):
                resultado.path = efetivo + resultado.path[len(pasta_atual) :]
        self._atualizar_sentinela_qualidade(efetivo, agregado, resultados)
        return efetivo

    def _atualizar_sentinela_qualidade(
        self,
        pasta: str,
        agregado: AgregadoQualidade,
        resultados: list[TrackResult],
    ) -> None:
        """Atualiza qualidade (agregado + por faixa) da sentinela existente."""
        if not getattr(self.settings, "write_sentinel", True):
            return
        payload = sentinel.read_sentinel(pasta)
        if not payload or payload.get("source") != "tidal":
            return
        payload["quality"] = _qualidade_sentinela(agregado)
        por_id = {str(r.track_id): r for r in resultados}
        for faixa in payload.get("tracks") or []:
            if isinstance(faixa, dict) and str(faixa.get("id")) in por_id:
                resultado = por_id[str(faixa["id"])]
                if resultado.success:
                    faixa["quality"] = dict_qualidade(garantir_qualidade(resultado), tier=resultado.quality)
        sentinel.write_sentinel(pasta, payload)

    def _sentinela_parcial(self, pasta: str, agregado: AgregadoQualidade) -> None:
        """Erro fatal no meio: sentinela marca as faixas já no disco.

        Sem os TrackResult (a exceção os levou), identifica faixas pela
        tag TIDALTRACKID. O nome/número é fallback apenas em álbum de
        disco único: em multi-disco, números repetem e nomes podem
        incluir o disco no prefixo, então um arquivo não prova sucesso
        de outra faixa. A qualidade vem do probe do áudio identificado.
        """
        if not getattr(self.settings, "write_sentinel", True):
            return
        payload = sentinel.read_sentinel(pasta)
        if not payload or payload.get("source") != "tidal":
            return
        arquivos_por_id: dict[str, str] = {}
        arquivos_por_numero: dict[str, str] = {}
        for raiz, _dirs, nomes in os.walk(pasta):
            for nome in nomes:
                if nome.lower().endswith(AUDIO_EXTENSIONS):
                    caminho = os.path.join(raiz, nome)
                    identidade = self._identidade(caminho)
                    if identidade:
                        arquivos_por_id.setdefault(identidade, caminho)
                    arquivos_por_numero.setdefault(nome.split(".", 1)[0], caminho)
        faixas = [faixa for faixa in payload.get("tracks") or [] if isinstance(faixa, dict)]
        multidisco = any(int(faixa.get("disc_total") or 1) > 1 for faixa in faixas)
        contagem_numero: dict[str, int] = {}
        for faixa in faixas:
            numero = str(faixa.get("number") or "")
            if numero:
                contagem_numero[numero] = contagem_numero.get(numero, 0) + 1
        concluidas = 0
        for faixa in faixas:
            caminho = ""
            caminho_salvo = faixa.get("path")
            if isinstance(caminho_salvo, str) and caminho_salvo:
                candidato = os.path.join(pasta, caminho_salvo)
                if os.path.isfile(candidato) and candidato.lower().endswith(AUDIO_EXTENSIONS):
                    caminho = candidato
            if not caminho:
                caminho = arquivos_por_id.get(str(faixa.get("id") or ""), "")
            numero = str(faixa.get("number") or "")
            if not caminho and not multidisco and numero and contagem_numero.get(numero) == 1:
                caminho = arquivos_por_numero.get(numero, "")
            if caminho:
                faixa["success"] = True
                qualidade = qualidade_de_arquivo(caminho)
                if qualidade is not None and qualidade.conhecida:
                    faixa["quality"] = dict_qualidade(qualidade)
                concluidas += 1
        payload["tracks_downloaded"] = concluidas
        if agregado.distintas:
            payload["quality"] = _qualidade_sentinela(agregado)
        sentinel.write_sentinel(pasta, payload)

    def _agregado_e_sentinela_parcial(self, pasta: str) -> AgregadoQualidade:
        """Agregado da pasta + sentinela parcial (executor, fora do laço)."""
        agregado = self._agregado_pasta(pasta, [])
        self._sentinela_parcial(pasta, agregado)
        return agregado

    def _pasta_faixa(self, base_dir: str, track: Track, multi_disc: bool) -> str:
        """Pasta da faixa: subpasta de disco (prefixo configurável), ou a
        base direto com multiple_disc_one_dir / disco único."""
        if not multi_disc or getattr(self.settings, "multiple_disc_one_dir", False):
            return base_dir
        prefixo = getattr(self.settings, "multiple_disc_prefix", "CD") or "CD"
        return os.path.join(base_dir, pasta_disco(track.volume_number, prefixo))

    def _existing(self, folder: str, base: str, track_id: Any = None, isrc: Any = None) -> Optional[str]:
        # Um listdir indexado por pasta (cacheado pela assinatura):
        # candidato fora do índice nem stat recebe. Antes cada
        # extensão fazia caminho_final (listdir) + stat por candidato
        # + parse de identidade, e _existing roda 2x por faixa
        # (pré-checagem e dentro do download).
        nomes = self._nomes_pasta(folder)
        # Variantes de caixa coexistem em volume sensível: guarda
        # todas por chave e devolve a grafia REAL do disco (devolver
        # a pedida apontava playlist/retomada p/ arquivo inexistente).
        presentes: dict[str, list[str]] = {}
        for nome in nomes:
            presentes.setdefault(nome.casefold(), []).append(nome)
        indice_mp4: dict[str, str] | None = None
        isrc_alvo = normalizar_isrc(isrc)

        def prova_forte(caminho_real: str) -> bool:
            # ID gravado igual ou ISRC válido igual: prova forte.
            # Nome parecido/marcador sozinho nunca prova nada. ID
            # gravado DIVERGENTE barra o ISRC: mesma gravação em outra
            # edição não é adotada nem substituída pelo --force.
            identidade = self._identidade(caminho_real) if track_id is not None else ""
            if track_id is not None and identidade:
                return identidade == str(track_id)
            if len(isrc_alvo) == 12:
                try:
                    from tidal_dl.tags.sessao import abrir_audio

                    valores = abrir_audio(caminho_real).tags.get("ISRC") or []
                except Exception:
                    valores = []
                return any(normalizar_isrc(valor) == isrc_alvo for valor in valores)
            return False

        for ext in ("flac", "m4a", "mp4"):
            # O nome gravado pode ter sido encurtado pelo orçamento de
            # caminho/colisão: procura também o nome final resolvido e
            # os sufixos, senão a repetição baixa de novo e falha no
            # destino existente (devin-ai #117). Nome encurtado pode
            # ser de OUTRA faixa que encurtou igual: com track_id, a
            # identidade sai da tag TIDALTRACKID; sem prova, não pula.
            candidatos = [os.path.join(folder, f"{base}.{ext}")]
            # Homônima publicada com sufixo (outro ID ocupava o nome
            # exato): a retomada procura os sufixos e exige prova de ID.
            candidatos.extend(os.path.join(folder, f"{base} ({numero}).{ext}") for numero in range(2, 6))
            ajustado = ""
            try:
                from tidal_dl.compatibilidade.plataforma import (
                    ajustar_caminho_total,
                    resolver_colisao,
                )

                ajustado = ajustar_caminho_total(folder, f"{base}.{ext}", ultimo_e_arquivo=True)
                if ajustado not in candidatos:
                    candidatos.append(ajustado)
                resolvido = caminho_final(folder, f"{base}.{ext}", nomes_existentes=nomes)
            except ValueError:
                resolvido = ""  # esta extensão não cabe; a próxima pode caber
            if resolvido and resolvido not in candidatos:
                candidatos.append(resolvido)
            if ajustado:
                # Sufixos a partir do nome AJUSTADO (não do próximo
                # livre), pelo mesmo resolvedor que gravou: a faixa
                # salva como (2) é achada na retomada, com o sufixo
                # dentro do limite de bytes.
                base_ajustada = ajustado
                ocupados = [base_ajustada]
                for _ in range(4):
                    candidato = resolver_colisao(base_ajustada, ocupados)
                    ocupados.append(candidato)
                    if candidato not in candidatos:
                        candidatos.append(candidato)
            for path in candidatos:
                pedido = os.path.basename(path)
                variantes = presentes.get(pedido.casefold(), [])
                # Grafia exata primeiro; depois as variantes em ordem.
                for nome_real in sorted(variantes, key=lambda nome: (nome != pedido, nome)):
                    caminho_real = os.path.join(folder, nome_real)
                    try:
                        if os.path.getsize(caminho_real) <= 0:
                            continue
                    except OSError:
                        continue
                    if track_id is None:
                        return caminho_real
                    # Nome exato também exige prova de identidade: dois
                    # lançamentos homônimos do mesmo artista principal
                    # (parceiros diferentes) compartilham a pasta nova, e
                    # aceitar o arquivo do outro pulava a faixa pedida.
                    if prova_forte(caminho_real):
                        return caminho_real
                    if ext == "mp4":
                        if indice_mp4 is None:
                            indice_mp4 = self._indice_memoria(folder)
                        if path == candidatos[0] and str(track_id) not in indice_mp4:
                            # MP4 bruto anterior ao índice (sem registro):
                            # não dá p/ provar que é desta faixa; avisa e
                            # baixa com sufixo em vez de reutilizar áudio
                            # possivelmente de outra faixa homônima.
                            ui.warn(f"MP4 sem identidade: {os.path.basename(path)} · baixando com sufixo")
                        if indice_mp4.get(str(track_id)) == nome_real:
                            # MP4 bruto (--remux none) não carrega
                            # TIDALTRACKID: a identidade vem do índice da
                            # pasta (ID->arquivo gravado na publicação).
                            # Sem registro p/ este ID, o MP4 pode ser de
                            # outra faixa homônima: não pula.
                            return caminho_real
        # Existente só variante do marcador (sem 🅴, com 🅴 a mais ou
        # [E]) na mesma pasta não baixa duplicado -- mas só é adotado
        # com prova forte de ID/ISRC; sem prova, nome parecido não
        # pula a faixa pedida.
        if track_id is not None or len(isrc_alvo) == 12:
            for nome in sorted(nomes):
                stem, ext_nome = os.path.splitext(nome)
                if ext_nome.lower() not in (".flac", ".m4a", ".mp4"):
                    continue
                if not mesmo_stem_sem_marcador(stem, base):
                    continue
                caminho_real = os.path.join(folder, nome)
                try:
                    if os.path.getsize(caminho_real) <= 0:
                        continue
                except OSError:
                    continue
                if prova_forte(caminho_real):
                    return caminho_real
                if ext_nome.lower() == ".mp4" and track_id is not None:
                    indice_mp4 = indice_mp4 if indice_mp4 is not None else self._indice_memoria(folder)
                    if indice_mp4.get(str(track_id)) == nome:
                        return caminho_real
        # Nome gravado pode não casar com o calculado de hoje
        # ({quality_tag} só existe depois do probe, track_format
        # mudou, renomeação manual): a identidade gravada
        # (TIDALTRACKID, ou o índice do MP4 bruto) localiza o
        # existente na pasta -- sem prova de ID, nada é reutilizado
        # e nada duplica ao lado. Índice por pasta cacheado pela
        # listagem: playlist grande não relê/stat cada arquivo por
        # faixa (identidade individual também é cacheada).
        if track_id is not None:
            achado = self._existente_por_id(folder, nomes, str(track_id))
            if achado:
                return achado
            indice_mp4 = indice_mp4 if indice_mp4 is not None else self._indice_memoria(folder)
            nome_mp4 = indice_mp4.get(str(track_id))
            if nome_mp4 and nome_mp4 in nomes:
                caminho_mp4 = os.path.join(folder, nome_mp4)
                try:
                    if os.path.getsize(caminho_mp4) > 0:
                        return caminho_mp4
                except OSError:
                    pass
        return None

    def _existente_por_id(self, folder: str, nomes: tuple[str, ...], track_id: str) -> Optional[str]:
        """Arquivo da pasta cujo TIDALTRACKID gravado é ``track_id``."""
        self._garantir_caches()
        if not hasattr(self, "_identidades_pasta_cache"):
            self._identidades_pasta_cache = {}
        chave = os.path.abspath(folder)
        with self._cache_lock:
            guardado = self._identidades_pasta_cache.get(chave)
        if guardado is not None and guardado[0] == nomes:
            return guardado[1].get(track_id)
        indice: dict[str, str] = {}
        for nome in sorted(nomes):
            if not nome.lower().endswith((".flac", ".m4a", ".mp4")):
                continue
            caminho_real = os.path.join(folder, nome)
            try:
                if os.path.getsize(caminho_real) <= 0:
                    continue
            except OSError:
                continue
            identidade = self._identidade(caminho_real)
            if identidade:
                indice.setdefault(identidade, caminho_real)
        with self._cache_lock:
            self._identidades_pasta_cache[chave] = (nomes, indice)
        return indice.get(track_id)

    @staticmethod
    def _indice_faixas(folder: str) -> dict[str, str]:
        try:
            with open(os.path.join(folder, ".tidal-faixas.json"), encoding="utf-8") as fh:
                dados = json.load(fh)
            return dados if isinstance(dados, dict) else {}
        except (OSError, ValueError):
            return {}

    def _indice_memoria(self, folder: str) -> dict[str, str]:
        """Índice MP4 em memória; relê do disco só se o arquivo mudou.

        Registro ainda não descarregado (flush em lote/fim) já vale
        aqui dentro -- a retomada na MESMA execução enxerga a faixa
        recém-publicada sem esperar o disco.
        """
        self._garantir_caches()
        chave = os.path.abspath(folder)
        destino = os.path.join(folder, ".tidal-faixas.json")
        try:
            info = os.stat(destino)
            assinatura: tuple[int, int] | None = (info.st_mtime_ns, info.st_size)
        except OSError:
            assinatura = None
        with self._cache_lock:
            versao = self._indice_versao.get(chave, 0)
            if chave in self._indice_cache and (
                self._indice_sujo.get(chave) or self._indice_assinatura.get(chave) == assinatura
            ):
                return dict(self._indice_cache[chave])
        indice = self._indice_faixas(folder)
        with self._cache_lock:
            # A leitura pode ter esperado enquanto outra thread registrou uma
            # faixa. Nunca reinstale no cache o JSON antigo que acabou de ler.
            if self._indice_versao.get(chave, 0) != versao or self._indice_sujo.get(chave):
                return dict(self._indice_cache.get(chave, indice))
            self._indice_cache[chave] = dict(indice)
            self._indice_assinatura[chave] = assinatura
        return indice

    async def _registrar_faixa_pasta(
        self,
        folder: str,
        track_id: Any,
        caminho: str,
        album_id: Any = None,
        *,
        pasta_album: bool = True,
    ) -> None:
        """Associa ID->arquivo no índice da pasta (retomada do MP4 bruto).

        Memória + flush em lote (a cada 8 registros da pasta) e no fim
        da rodada (``_descarregar_indice``): antes era load+save do
        JSON inteiro por faixa, sob trava serializando os workers.
        Crash antes do flush perde só os registros recentes: o MP4
        fica sem prova e a retomada avisa/baixa com sufixo -- nunca
        reutiliza áudio sem identidade.
        """
        chave = os.path.abspath(folder)
        self._indice_memoria(folder)
        with self._cache_lock:
            self._indice_cache.setdefault(chave, {})[str(track_id)] = os.path.basename(caminho)
            if pasta_album and album_id is not None:
                # Identidade da pasta só quando o destino é pasta de
                # álbum (álbum/faixa avulsa/playlist-como-álbuns).
                self._indice_cache[chave]["__album_id__"] = str(album_id)
                self._indice_cache[chave]["__modalidade__"] = "album"
            elif not pasta_album:
                # Playlist/mix comum: índice é só retomada por faixa;
                # modalidade explícita e nenhum ID de álbum, p/ a
                # pasta nunca provar álbum homônimo (Devin #215).
                self._indice_cache[chave].pop("__album_id__", None)
                self._indice_cache[chave]["__modalidade__"] = "playlist"
            sujo = self._indice_sujo.get(chave, 0) + 1
            self._indice_sujo[chave] = sujo
            self._indice_versao[chave] = self._indice_versao.get(chave, 0) + 1
        self._invalidar_pasta(folder)
        if sujo >= 8:
            await self._descarregar_indice(folder)

    async def _descarregar_indice(self, folder: str | None = None) -> None:
        """Grava o(s) índice(s) sujo(s) uma vez (tmp + replace, como antes)."""
        with self._cache_lock:
            pastas = [
                chave
                for chave, sujo in self._indice_sujo.items()
                if sujo and (folder is None or chave == os.path.abspath(folder))
            ]
        for chave in pastas:
            trava = self._indice_locks.setdefault(chave, asyncio.Lock())
            async with trava:
                # Só snapshot depois da trava por pasta. Se duas bateladas
                # capturarem antes dela, a segunda zera o dirty-count enquanto
                # espera e a primeira pode reinstalar um mapa velho em memória.
                with self._cache_lock:
                    if not self._indice_sujo.get(chave):
                        continue
                    indice = dict(self._indice_cache.get(chave, {}))
                    versao = self._indice_versao.get(chave, 0)
                    self._indice_sujo[chave] = 0

                def gravar(chave=chave, indice=indice) -> tuple[int, int] | None:
                    destino = os.path.join(chave, ".tidal-faixas.json")
                    temporario = destino + ".tmp"
                    try:
                        with open(temporario, "w", encoding="utf-8") as fh:
                            json.dump(indice, fh, ensure_ascii=False, sort_keys=True)
                        os.replace(temporario, destino)
                        info = os.stat(destino)
                        return (info.st_mtime_ns, info.st_size)
                    except OSError:
                        with contextlib.suppress(OSError):
                            os.unlink(temporario)
                        return None

                assinatura = await executores.rodar("pos", gravar)
                with self._cache_lock:
                    if assinatura is not None:
                        self._indice_assinatura[chave] = assinatura
                        if self._indice_versao.get(chave, 0) == versao and not self._indice_sujo.get(chave):
                            # Uma leitura concorrente pode ter reinstalado o
                            # JSON anterior enquanto o replace estava em voo.
                            self._indice_cache[chave] = dict(indice)
                        self._indice_versao[chave] = self._indice_versao.get(chave, 0) + 1
                    elif not self._indice_sujo.get(chave):
                        # Gravação falhou: volta a ficar sujo p/ tentar
                        # no próximo flush, sem perder o registro.
                        self._indice_sujo[chave] = 1

    def _renomear_faixa_qualidade(
        self,
        track: Track,
        album: Album,
        caminho: str,
        qualidade: QualidadeReal,
    ) -> str:
        """Renomeia a faixa com a qualidade real dela, se o template pede.

        Só quando ``track_format``/``multiple_disc_track_format`` usa
        placeholder de qualidade; destino existente nunca é
        sobrescrito (mantém o nome atual e avisa). O ``.lrc`` acompanha.
        """
        templates = (
            self.settings.track_format,
            self.settings.multiple_disc_track_format,
        )
        if not any(
            "{" + chave + "}" in template
            for template in templates
            for chave in ("bit_depth", "sampling_rate", "format", "quality_tag", "quality")
        ):
            return caminho
        base = self.track_basename(
            track,
            album,
            multi_disc=album.number_of_volumes > 1,
            qualidade=qualidade,
        )
        pasta, nome = os.path.split(caminho)
        _raiz, ext = os.path.splitext(nome)
        destino = caminho_final(pasta, truncate_name(base, OK_MAX_CHARACTER_LENGTH, ext) + ext)
        if os.path.abspath(destino) == os.path.abspath(caminho):
            return caminho
        if os.path.exists(destino):
            ui.warn(f"Nome mantido em {nome}: {os.path.basename(destino)} já existe.")
            return caminho
        try:
            os.replace(caminho, destino)
        except OSError:
            logger.debug("Não renomeei faixa %s", caminho, exc_info=True)
            return caminho
        for ext_sidecar in (".lrc", ".ttml"):
            antigo = os.path.splitext(caminho)[0] + ext_sidecar
            novo = os.path.splitext(destino)[0] + ext_sidecar
            if os.path.isfile(antigo) and not os.path.exists(novo):
                with contextlib.suppress(OSError):
                    os.replace(antigo, novo)
        return destino

    async def _download_one_com_report(
        self,
        track: Track,
        album: Album,
        *args: Any,
        report_pasta: str,
        numero: Any,
        tipo_default: str = "album",
        titulo_default: Optional[str] = None,
        id_default: str = "",
        **kwargs: Any,
    ) -> TrackResult:
        """Baixa a faixa e registra o desfecho no .report.json da pasta."""
        # Identidade do lançamento nos eventos: a pasta sozinha não
        # identifica (playlist-como-álbuns grava na pasta do álbum,
        # pasta provisória é renomeada pela qualidade real).
        kwargs.setdefault(
            "lancamento",
            {
                "faixa": ("track", track.id),
                "playlist": ("playlist", id_default or titulo_default or ""),
                "mix": ("mix", id_default or titulo_default or ""),
            }.get(tipo_default, ("album", id_default or album.id)),
        )
        resultado = await self._download_one(track, album, *args, **kwargs)
        await self._report_faixa(
            report_pasta,
            track,
            album,
            numero,
            resultado,
            tipo_default=tipo_default,
            titulo_default=titulo_default,
            id_default=id_default,
        )
        return resultado

    async def _download_one(
        self,
        track: Track,
        album: Album,
        folder: str,
        base: str,
        *,
        cover: Optional[bytes],
        total_tracks: int,
        label: str,
        requested_quality: Optional[int] = None,
        indice: str = "",
        titulo: str = "",
        cover_source: Optional[str] = None,
        numero_tag: Optional[int] = None,
        total_tag: Optional[int] = None,
        numero_continuo: Optional[int] = None,
        stream_pronto: Optional[Stream] = None,
        fallback_pronto: Optional[list] = None,
        erro_stream: Optional[BaseException] = None,
        renomear_qualidade: bool = True,
        pasta_album: bool = True,
        mostrar_capa: bool = True,
        lancamento: tuple[str, Any] = ("", ""),
        posicao_geral: str = "",
        capa_tarefa: Optional[asyncio.Task] = None,
        tarefas_pre_tags: Sequence[asyncio.Task] = (),
        numeracao_tarefa: Optional[asyncio.Task] = None,
    ) -> TrackResult:
        """Uma faixa dentro da árvore do núcleo (índice + vista por tarefa).

        O estado da vista é ``contextvars``: no paralelo cada tarefa tem a
        sua, e o bloco atômico do fechamento não mistura linhas de faixas
        diferentes. Já-existe não fecha árvore; falha fecha com
        ``Não concluída`` quando houve ramo aberto.
        """
        titulo = titulo or titulo_exibicao_de(track)
        # Sem índice do chamador: o da faixa no álbum (total_tracks é o
        # total do ÁLBUM; multi-disco o format_index ignora o total e
        # mostra disco.faixa). Quem chama com outro contexto (playlist)
        # passa o índice pronto.
        indice = indice or indice_da_faixa(track, album, total_tracks)
        # Renderer único (#137): vista com título p/ a viva de espera,
        # paralelo sem ordenação/fila de exibição.
        with ui.bloco_faixa(indice, paralelo=self._parallel, titulo=titulo) as faixa:
            events.faixa_fase(
                folder,
                indice,
                track.id,
                titulo_exibicao_de(track),
                "baixando",
                lancamento_tipo=lancamento[0],
                lancamento_id=lancamento[1],
                posicao_geral=posicao_geral,
                tipo_item="faixa",
            )
            if self.settings.progress_json:
                emitir_progresso(
                    "faixa_iniciada",
                    track_id=track.id,
                    indice=indice,
                    titulo=titulo,
                    artista=track.artist_names,
                )
            from tidal_dl.nucleo.diario import chave_segura

            chave_diario = chave_segura(track.id, getattr(track, "isrc", ""), album.id)
            await self._diario_decisao_download(chave_diario)
            result = await self._download_one_inner(
                track,
                album,
                folder,
                base,
                cover=cover,
                total_tracks=total_tracks,
                label=titulo,
                requested_quality=requested_quality,
                cover_source=cover_source,
                numero_tag=numero_tag,
                total_tag=total_tag,
                numero_continuo=numero_continuo,
                stream_pronto=stream_pronto,
                fallback_pronto=fallback_pronto,
                erro_stream=erro_stream,
                renomear_qualidade=renomear_qualidade,
                pasta_album=pasta_album,
                mostrar_capa=mostrar_capa,
                lancamento=lancamento,
                indice=indice,
                posicao_geral=posicao_geral,
                capa_tarefa=capa_tarefa,
                tarefas_pre_tags=tarefas_pre_tags,
                numeracao_tarefa=numeracao_tarefa,
            )
            # Linha de conclusão da árvore ganha a qualidade REAL da
            # faixa (sequencial e bloco paralelo), como métrica ao lado
            # do título -- nunca a configurada.
            # O resumo mostra este mesmo índice (pronto, por item) e a
            # sentinela guarda o disco ao lado do número da faixa.
            await self._diario_registrar_download(chave_diario, result)
            result.indice = indice
            result.disc = track.volume_number or 1
            if not result.number and track.track_number:
                result.number = str(track.track_number).zfill(2)
            titulo_fim = titulo
            if result.success and not result.skipped:
                titulo_fim = ui.tail(titulo, rotulo_qualidade_faixa(result))
                # Ramo Qualidade da árvore (desenho do qobuz, provado
                # na fatia deezer): no paralelo entra no bloco atômico
                # depois de Arquivo/Origem/Letras; no sequencial sai ao
                # vivo antes do fechamento. É a real entregue, nunca a
                # pedida. NÃO há ramo Capa (o qobuz não tem): a fonte da
                # capa fica no COMMENT e o reuso é avisado uma vez só,
                # fora da árvore.
                faixa.anotar_ramo("Qualidade", rotulo_qualidade_faixa(result))
            faixa.concluir(titulo_fim, sucesso=result.success)
            events.faixa(
                folder,
                indice,
                track.id,
                titulo_exibicao_de(track),
                track.artist_names,
                "concluido" if result.success else "falha",
                events.MOTIVO_EXISTENTE if result.skipped else result.error,
                lancamento_tipo=lancamento[0],
                lancamento_id=lancamento[1],
                posicao_geral=posicao_geral,
                tipo_item="faixa",
            )
            if self.settings.progress_json:
                emitir_progresso(
                    "faixa_pulada"
                    if result.skipped
                    else ("faixa_concluida" if result.success else "faixa_falhou"),
                    track_id=track.id,
                    indice=indice,
                    titulo=titulo,
                    artista=track.artist_names,
                    qualidade=result.quality or None,
                    qualidade_real=(rotulo_qualidade_faixa(result) if result.success else None),
                    formato=result.file_format or None,
                    bytes=result.size_bytes,
                    erro=result.error or None,
                    caminho=result.path or None,
                    completadas=result.completadas or None,
                    restantes=result.restantes or None,
                )
            return result

    async def _verificar_audio(self, caminho: str, label: str) -> bool:
        """``--verify-download``: decodifica o arquivo inteiro com ffmpeg.

        Sem ffmpeg (ou build sem o decoder/muxer necessário): avisa uma
        vez com o motivo e mantém o arquivo -- verificação é opcional
        e feature ausente nunca vira "áudio corrompido". Com ffmpeg e
        erro de decode (``-xerror``: o primeiro erro já derruba):
        False — quem chama trata como falha. Timeout/cancelamento
        mata o filho (terminate -> kill, no helper).
        """
        info = self._info_ffmpeg()
        if not info.caminho:
            if not self._warned_verify:
                ui.warn(
                    "--verify-download indisponível: "
                    f"{info.motivo_indisponivel()}; arquivos mantidos sem verificação."
                )
                self._warned_verify = True
            return True
        sonda = await self._sonda_ffmpeg(info)
        decoder = DECODER_POR_EXTENSAO.get(os.path.splitext(caminho)[1].lower())
        motivo = sonda.motivo_faltantes(
            "a verificação",
            muxers=["null"],
            decodificadores=[decoder] if decoder else [],
        )
        if motivo:
            if not self._warned_verify:
                ui.warn(f"--verify-download: {motivo}; arquivos mantidos sem verificação.")
                self._warned_verify = True
            return True
        async with vigiar_async("verificando áudio", motivo="processando"):
            resultado = await executar_async(
                [
                    info.caminho,
                    "-v",
                    "error",
                    "-xerror",
                    "-i",
                    caminho,
                    "-f",
                    "null",
                    "-",
                ],
                timeout=FFMPEG_TIMEOUT,
                nostdin=True,
            )
        if resultado.timeout:
            ui.warn(f"{label}: verificação passou do prazo; arquivo mantido")
            return True
        if resultado.returncode != 0:
            motivo = motivo_feature_ausente(resultado, "a verificação")
            if motivo:
                if not self._warned_verify:
                    ui.warn(f"--verify-download: {motivo}; arquivos mantidos sem verificação.")
                    self._warned_verify = True
                return True
            ui.error(f"{label}: áudio corrompido na verificação ({resultado.motivo_curto(120)})")
            return False
        return True

    def fechar(self) -> None:
        """Fecha o motor de letras (sessão/engine) ao fim da rodada."""
        with contextlib.suppress(Exception):
            self._letras.fechar()

    def _faltas_existente(self, caminho: str, track: Any = None, album: Any = None) -> list[str]:
        """O que falta num existente p/ estar completo (capa/letra/ordenação).

        Só o que a configuração pede, por destino: capa embutida com
        ``embed_art`` e letra nos destinos formato/local pedidos
        (embutida e/ou sidecar .lrc/.ttml). Letra plana com
        ``only_synced_lyrics`` não prova completude. Ordenação
        desatualizada (TITLESORT/ALBUMSORT ausente, código errado ou
        representação legada) também é falta: existente baixado antes
        da cópia exata se corrige no próximo download, sem ``--force``.
        Leitura que falha não inventa falta (devolve o que provou).
        """
        faltas: list[str] = []

        def _add(falta: str) -> None:
            if falta not in faltas:
                faltas.append(falta)

        try:
            from tidal_dl.tags.sessao import abrir_audio

            aberto = abrir_audio(caminho)
        except Exception:
            return faltas
        plano_sort, remover_sort = metadata.plano_ordenacao_existente(caminho, self.settings, aberto.audio)
        if plano_sort or remover_sort:
            _add(FALTA_ORDENACAO)
        # Tags essenciais ausentes/vazias: só é falta o que a fonte
        # (faixa/álbum) tem p/ completar e o toggle não desligou --
        # sem fonte conhecida, só o núcleo (título/artista/álbum/nº).
        fontes_tags = None
        if track is not None and album is not None:
            try:
                fontes_tags = metadata.build_tags(
                    track, album, None, settings=self.settings, incluir_comentario=False
                )
            except Exception:
                fontes_tags = None
        for chave, toggle in _TAGS_ESSENCIAIS:
            if getattr(self.settings, f"no_{toggle}_tag", False):
                continue
            if fontes_tags is not None and chave not in fontes_tags:
                continue
            if fontes_tags is None and chave not in ("TITLE", "ARTIST", "ALBUM", "TRACKNUMBER"):
                continue
            valor = str(aberto.primeiro(chave) or "").strip()
            if not valor or valor == "0":
                _add(FALTA_TAGS)
                break
        # COMMENT técnico ausente também é incompletude (erro de
        # letras/tags na rodada anterior deixava o arquivo sem ele
        # -- ou só com a nota do dono -- e a retomada pulava como
        # completo). Sem toggle p/ desligar o COMMENT no download:
        # ele sempre nasce, com o slot de fonte.
        comentario_existente = str(aberto.primeiro("COMMENT") or "")
        try:
            from tidal_dl.tags.comentario import valor_do_slot_comentario

            tem_tecnico = bool(valor_do_slot_comentario(comentario_existente, "fonte"))
        except Exception:
            tem_tecnico = bool(comentario_existente.strip())
        if not tem_tecnico:
            _add(FALTA_COMMENT)
        if self.settings.embed_art and not aberto.capas:
            _add("sem capa embutida")
        if self.settings.lyrics:
            try:
                destinos = lyr.destinos_de_settings(self.settings)
            except Exception:
                destinos = None
            if destinos is not None:
                letra = str(aberto.primeiro("LYRICS", "UNSYNCEDLYRICS", "SYNCEDLYRICS") or "")
                ttml_tag = str(aberto.primeiro("LYRICS_TTML") or "")
                raiz = os.path.splitext(caminho)[0]
                so_sync = lyr.so_sincronizada(self.settings)
                # Por formato pedido: LRC embutido presente não mascara
                # TTML embutido ausente (e vice-versa).
                if destinos.lrc_embutida:
                    if not letra:
                        _add("sem letra")
                    elif so_sync and not lyr.tem_sincronia(letra):
                        _add("letra sem sincronia")
                    elif lyr.tem_sincronia(letra):
                        # Existente não prova completude: tradução só
                        # em campo/TTML/sidecar não é a principal
                        # intercalada do Neutron, monolíngue sobe p/
                        # bilíngue e word-sync sai no padrão por linha.
                        bilingue = str(aberto.primeiro("LYRICS_BILINGUAL") or "") in (
                            "1",
                            "true",
                            "True",
                        )
                        campo = any(
                            str(chave).upper().startswith("LYRICS-") and str(chave).upper() != "LYRICS-TTML"
                            for chave in aberto.tags
                        )
                        idioma = str(aberto.primeiro("LYRICS_LANG") or "")
                        alvo = (
                            str(getattr(self.settings, "lyrics_translation_lang", "pt-BR") or "")
                            .strip()
                            .lower()
                            .split("-")[0]
                        )
                        base = idioma.strip().lower().split("+")[0].split("-")[0]
                        from tidal_dl.letras.layout import resolver_layout as _layout

                        separadas = _layout(self.settings) == "separadas"
                        intercalada = lyr.principal_bilingue_intercalada(letra)
                        # Bilíngue nas separadas = original + campo.
                        bilingue_efetivo = bilingue or campo or intercalada
                        if separadas and bilingue and not campo:
                            _add("tradução fora da principal")
                        elif not separadas and (bilingue or campo) and not intercalada:
                            _add("tradução fora da principal")
                        elif alvo and base != alvo and not bilingue_efetivo:
                            _add("letra monolíngue")
                        elif lyr.traducao_fora_do_alvo(idioma, bilingue=bilingue_efetivo, alvo=alvo):
                            # es+en com alvo pt: não prova completude.
                            # PT automática opt-in no alvo é completa;
                            # virar humana é upgrade oportunista, não
                            # falta que segure [INCOMPLETE] p/ sempre.
                            _add("tradução fora do idioma alvo")
                        if not getattr(
                            self.settings, "lyrics_word_sync", False
                        ) and lyr.tem_sincronia_palavra(letra):
                            _add("sincronização por palavra")
                if destinos.ttml_embutida:
                    if not ttml_tag:
                        _add("sem letra")
                    elif so_sync and not lyr.ttml_tem_tempos(ttml_tag):
                        _add("letra sem sincronia")
                for arquivo, rotulo in (
                    (destinos.lrc_arquivo, ".lrc"),
                    (destinos.ttml_arquivo, ".ttml"),
                ):
                    if not arquivo:
                        continue
                    sidecar = raiz + rotulo
                    if not os.path.isfile(sidecar):
                        _add(f"sem {rotulo}")
                    elif so_sync:
                        try:
                            with open(sidecar, encoding="utf-8", errors="replace") as handle:
                                conteudo = handle.read(65536)
                        except OSError:
                            conteudo = ""
                        sincronizado = (
                            lyr.ttml_tem_tempos(conteudo)
                            if rotulo == ".ttml"
                            else lyr.tem_sincronia(conteudo)
                        )
                        if not sincronizado:
                            _add("letra sem sincronia")
                        elif (
                            rotulo == ".lrc"
                            and not getattr(self.settings, "lyrics_word_sync", False)
                            and lyr.tem_sincronia_palavra(conteudo)
                        ):
                            _add("sincronização por palavra")
                        if rotulo == ".lrc" and sincronizado:
                            la = re.search(r"^\[la:([^\]]+)\]", conteudo, re.IGNORECASE | re.MULTILINE)
                            if la:
                                idioma_lrc = la.group(1).strip()
                                alvo_lrc = lyr.alvo_traducao(self.settings)
                                base_lrc = idioma_lrc.lower().split("+")[0].split("-")[0]
                                if (
                                    alvo_lrc
                                    and getattr(self.settings, "lyrics_fallback", True)
                                    and (
                                        lyr.traducao_fora_do_alvo(
                                            idioma_lrc, bilingue="+" in idioma_lrc, alvo=alvo_lrc
                                        )
                                        or ("+" not in idioma_lrc and base_lrc != alvo_lrc)
                                    )
                                ):
                                    _add("tradução fora do idioma alvo")
        return faltas

    async def _completar_existente(
        self,
        track: Track,
        album: Album,
        caminho: str,
        faltas: list[str],
        *,
        capa_tarefa: Optional[asyncio.Task] = None,
        cover: Optional[bytes] = None,
        cover_source: Optional[str] = None,
    ) -> tuple[list[str], list[str]]:
        """Serializa por caminho real e relê as faltas sob a trava.

        Faixa repetida em playlist paralela: a segunda ocorrência
        espera a primeira, relê o arquivo já completado e não grava
        de novo no lugar (nem busca capa/letra à toa).
        """
        trava = self._completar_locks.setdefault(os.path.realpath(caminho), asyncio.Lock())
        async with trava:
            faltas_agora = self._faltas_existente(caminho, track, album)
            if not faltas_agora:
                return [], []
            return await self._completar_existente_travado(
                track,
                album,
                caminho,
                faltas_agora,
                capa_tarefa=capa_tarefa,
                cover=cover,
                cover_source=cover_source,
            )

    async def _completar_existente_travado(
        self,
        track: Track,
        album: Album,
        caminho: str,
        faltas: list[str],
        *,
        capa_tarefa: Optional[asyncio.Task] = None,
        cover: Optional[bytes] = None,
        cover_source: Optional[str] = None,
    ) -> tuple[list[str], list[str]]:
        """Completa capa/letra que faltam num existente, sem rebaixar.

        Capa (busca única do álbum, cache) e letra (mesma cascata do
        download, UPC/ISRC, tradução do provedor primeiro e Google
        opt-in por último) correm em paralelo; a gravação é uma só,
        preservando tags/COMMENT e letra boa. Devolve
        ``(completadas, restantes)``; falha auxiliar nunca derruba o
        download (o existente continua válido, a falta é nomeada).
        """
        quer_capa = "sem capa embutida" in faltas
        quer_ordenacao = FALTA_ORDENACAO in faltas
        quer_tags = FALTA_TAGS in faltas
        quer_comment = FALTA_COMMENT in faltas
        quer_letra = any(
            f not in ("sem capa embutida", FALTA_ORDENACAO, FALTA_TAGS, FALTA_COMMENT) for f in faltas
        )
        if not quer_capa and not quer_letra and not quer_ordenacao and not quer_tags and not quer_comment:
            return [], list(faltas)

        async def _buscar_capa() -> tuple:
            if cover:
                return cover, cover_source or COVER_SOURCE_TIDAL
            if capa_tarefa is not None:
                return await self._aguardar_capa(capa_tarefa)
            return await self._capa_com_origem(album, self.settings.embedded_art_size, track=track)

        async def _buscar_letra() -> Any:
            async with vigiar_async("buscando letra", item=str(track.title or "")) as espera:
                data = await self.api.get_lyrics(track.id)
                return await self._letras.buscar(
                    resposta_tidal=data,
                    artist=track.artist_names,
                    title=track.title,
                    album=album.full_title,
                    isrc=track.isrc,
                    duration=track.duration,
                    fallback=self.settings.lyrics_fallback,
                    on_provider=lambda fonte: espera.atualizar(servico=str(fonte or "")),
                    upc=getattr(album, "upc", "") or "",
                )

        # Conversão local dispensa rede: campo/TTML/sidecar bilíngue
        # vira principal intercalada e word-sync sai por linha.
        resultado_local = None
        if quer_letra:
            try:
                from tidal_dl.letras.lyrics_cmd import _resultado_local_existente, read_audio_info

                resultado_local = _resultado_local_existente(read_audio_info(caminho), caminho, self.settings)
            except Exception:
                resultado_local = None
            if (
                resultado_local is not None
                and not (resultado_local.bilingual and resultado_local.lrc)
                and not (
                    resultado_local.lrc
                    and "sincronização por palavra" in faltas
                    and not lyr.tem_sincronia_palavra(resultado_local.lrc)
                )
            ):
                resultado_local = None
        local_fora_alvo = bool(
            resultado_local is not None
            and lyr.precisa_upgrade_idioma(
                resultado_local.language,
                bilingue=resultado_local.bilingual,
                automatica=resultado_local.traducao_automatica,
                settings=self.settings,
            )
        )
        tarefas: dict[str, asyncio.Task] = {}
        if quer_capa:
            tarefas["capa"] = asyncio.ensure_future(self._com_aux(_buscar_capa))
        if quer_letra and (resultado_local is None or local_fora_alvo):
            tarefas["letra"] = asyncio.ensure_future(self._com_aux(_buscar_letra))
        capa_bytes, capa_origem, resultado = None, COVER_SOURCE_TIDAL, resultado_local
        for nome, tarefa in tarefas.items():
            try:
                achado = await tarefa
            except FATAL:
                raise
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("completar existente: %s indisponível", nome, exc_info=True)
                continue
            if nome == "capa" and achado:
                capa_bytes, capa_origem = achado
            elif nome == "letra":
                # Reserva local fora do alvo só sai por nível maior.
                if achado is not None and (
                    resultado_local is None
                    or lyr.nivel_resultado(achado, self.settings)
                    > lyr.nivel_resultado(resultado_local, self.settings)
                ):
                    resultado = achado

        def _gravar() -> tuple[list[str], list[str]]:
            from tidal_dl.letras.lyrics_cmd import (
                _estado_lrc,
                _estado_ttml,
                _idioma_ttml,
                _lrc_cobre_original,
                _lrc_cobre_texto_existente,
                _nivel_existente,
                _preserva_traducao,
                _ttml_automatico,
                _ttml_bilingue,
                write_lyrics,
            )
            from tidal_dl.tags.comentario import atualizar_comentario
            from tidal_dl.tags.sessao import abrir_audio

            completadas: list[str] = []
            aberto = abrir_audio(caminho)
            # Ordenação exata do existente (plano relido sob a trava):
            # entra na mesma gravação da capa quando há capa nova.
            plano_sort, remover_sort = metadata.plano_ordenacao_existente(
                caminho, self.settings, aberto.audio
            )
            sort_gravado = False
            # Tags essenciais que faltam, do modelo (sem stream: nada
            # de COMMENT/qualidade inventada). Só preenche ausente/
            # vazio: valor presente (inclusive personalizado) fica.
            novas_tags: dict[str, Any] = {}
            if quer_tags:
                try:
                    do_modelo = metadata.build_tags(
                        track, album, None, settings=self.settings, incluir_comentario=False
                    )
                except Exception:
                    do_modelo = {}
                for chave, _toggle in _TAGS_ESSENCIAIS:
                    if chave in do_modelo and not str(aberto.primeiro(chave) or "").strip():
                        novas_tags[chave] = do_modelo[chave]
            tags_gravadas = False
            letra_atual = str(aberto.primeiro("LYRICS", "UNSYNCEDLYRICS", "SYNCEDLYRICS") or "")
            ttml_atual = str(aberto.primeiro("LYRICS_TTML") or "")
            bilingue_atual = str(aberto.primeiro("LYRICS_BILINGUAL") or "") in ("1", "true", "True")
            comentario_atual = list(aberto.tags.get("COMMENT") or [])
            marca_auto = lyr.tem_marca_traducao_automatica(" ".join(comentario_atual))
            # COMMENT técnico que falta: mesmo montador do download,
            # qualidade REAL do probe do arquivo (nunca o tier pedido),
            # capa/letra que já estão no arquivo nomeadas como estão e
            # mescla por slot sobre o existente (nota do dono fica).
            comentario_novo = ""
            if quer_comment:
                try:
                    from tidal_dl.tags.comentario import mesclar_comentario

                    capa_existente = aberto.capas[0] if aberto.capas else None
                    comentario_novo = mesclar_comentario(
                        comentario_atual,
                        metadata.comentario_tecnico(
                            track,
                            album,
                            None,
                            cover=capa_bytes or capa_existente,
                            cover_size=self.settings.embedded_art_size if capa_bytes else None,
                            cover_source=(
                                capa_origem
                                if capa_bytes
                                else str(aberto.primeiro(metadata.COVER_SOURCE_TAG) or "")
                                or COVER_SOURCE_TIDAL
                            ),
                            lyrics_synced=letra_atual if lyr.tem_sincronia(letra_atual) else "",
                            lyrics_source=str(aberto.primeiro("LYRICS_SOURCE") or ""),
                            lyrics_language=str(aberto.primeiro("LYRICS_LANG") or ""),
                            lyrics_bilingual=bilingue_atual,
                            lyrics_auto_translation=marca_auto,
                            lyrics_ttml_embutido=bool(ttml_atual),
                            qualidade_real=aberto.qualidade,
                        ),
                        servico="Tidal",
                    )
                except Exception:
                    logger.debug("completar existente: COMMENT não montou", exc_info=True)
                    comentario_novo = ""
            comment_gravado = False
            if quer_capa:
                if capa_bytes:
                    try:
                        from ultra_core.tags import OpcoesTags

                        tamanho = metadata._tamanho_legivel(len(capa_bytes))
                        solicitada = self.settings.embedded_art_size
                        if solicitada:
                            rotulo = (
                                f"{solicitada}x{solicitada}" if str(solicitada).isdigit() else str(solicitada)
                            )
                            tamanho += f" | Solicitada: {rotulo}"
                        metadata.gravar_tags_com_ordenacao(
                            caminho,
                            {
                                metadata.COVER_SOURCE_TAG: capa_origem or COVER_SOURCE_TIDAL,
                                "COMMENT": comentario_novo
                                or atualizar_comentario(
                                    comentario_atual,
                                    servico="Tidal",
                                    capa=capa_origem or COVER_SOURCE_TIDAL,
                                    capa_embutida=tamanho,
                                ),
                                **novas_tags,
                                **plano_sort,
                            },
                            capa=capa_bytes,
                            # Completar existente não deriva link tag do COMMENT:
                            # URL desativada (no_link_tags) não volta ao corrigir sort/capa.
                            opcoes=OpcoesTags(remover_chaves=remover_sort, aplicar_link_tags=False),
                            vocabulario=metadata.vocabulario_tidal(),
                        )
                        completadas.append("capa")
                        sort_gravado = bool(plano_sort or remover_sort)
                        tags_gravadas = bool(novas_tags)
                        comment_gravado = bool(comentario_novo)
                    except Exception:
                        logger.debug("completar existente: capa não gravou", exc_info=True)
            if (plano_sort or remover_sort or novas_tags or comentario_novo) and not (
                sort_gravado and tags_gravadas and (comment_gravado or not comentario_novo)
            ):
                try:
                    from ultra_core.tags import OpcoesTags

                    metadata.gravar_tags_com_ordenacao(
                        caminho,
                        {
                            **novas_tags,
                            **plano_sort,
                            **({"COMMENT": comentario_novo} if comentario_novo else {}),
                        },
                        capa=None,
                        opcoes=OpcoesTags(remover_chaves=remover_sort, aplicar_link_tags=False),
                        vocabulario=metadata.vocabulario_tidal(),
                    )
                    sort_gravado = True
                    tags_gravadas = bool(novas_tags)
                    comment_gravado = bool(comentario_novo)
                except Exception:
                    logger.debug("completar existente: ordenação não gravou", exc_info=True)
            if tags_gravadas:
                completadas.append("tags")
            if comment_gravado:
                completadas.append("COMMENT")
            if sort_gravado and (plano_sort or remover_sort):
                completadas.append("ordenação")
            if quer_letra:
                destinos = lyr.destinos_de_settings(self.settings)
                plain = str(getattr(resultado, "plain", "") or "")
                synced = str(getattr(resultado, "lrc", "") or "")
                ttml = str(getattr(resultado, "ttml", "") or "")
                campo = str(getattr(resultado, "campo_traducao", "") or "")
                texto_campo = str(getattr(resultado, "texto_traducao", "") or "")
                fonte = str(getattr(resultado, "source", "") or "")
                idioma = str(getattr(resultado, "language", "") or "unknown")
                bilingue = bool(getattr(resultado, "bilingual", False))
                automatica = bool(getattr(resultado, "traducao_automatica", False))
                if lyr.so_sincronizada(self.settings) and not synced:
                    plain = ""
                    if not lyr.ttml_tem_tempos(ttml):
                        ttml = ""
                    campo = texto_campo = ""
                elif lyr.so_sincronizada(self.settings) and not lyr.ttml_tem_tempos(ttml):
                    ttml = ""
                # Bilíngue humana existente não sai por automática nem
                # por monolíngue; automática só sai por bilíngue -- por
                # destino (embutida, TTML embutido, .lrc, .ttml), igual
                # ao retroativo `lyrics` (devin #181).
                humana = bool(bilingue and not automatica and (plain or synced or ttml))
                idioma_atual = str(aberto.primeiro("LYRICS_LANG") or "")
                preserva = _preserva_traducao(
                    bilingue_atual,
                    marca_auto,
                    resultado,
                    humana,
                    idioma_atual=idioma_atual,
                    settings=self.settings,
                )
                preserva_ttml_embed = (
                    _preserva_traducao(
                        _ttml_bilingue(ttml_atual),
                        _ttml_automatico(ttml_atual),
                        resultado,
                        humana,
                        idioma_atual=_idioma_ttml(ttml_atual),
                        settings=self.settings,
                    )
                    if ttml_atual
                    else True
                )
                raiz = os.path.splitext(caminho)[0]

                def _ler_sidecar(ext: str) -> str:
                    try:
                        with open(raiz + ext, encoding="utf-8", errors="replace") as handle:
                            return handle.read(262144)
                    except OSError:
                        return ""

                _lrc_existe, marca_lrc, lrc_bilingue = _estado_lrc(caminho)
                _la_lrc = re.search(r"^\[la:([^\]]+)\]", _ler_sidecar(".lrc"), re.IGNORECASE | re.MULTILINE)
                idioma_lrc_atual = _la_lrc.group(1).strip() if _la_lrc else idioma_atual
                preserva_lrc = _preserva_traducao(
                    lrc_bilingue,
                    marca_lrc,
                    resultado,
                    humana,
                    idioma_atual=idioma_lrc_atual,
                    settings=self.settings,
                )
                _ttml_existe, marca_ttml, ttml_bilingue = _estado_ttml(caminho)
                ttml_sidecar_atual = _ler_sidecar(".ttml")
                preserva_ttml = _preserva_traducao(
                    ttml_bilingue,
                    marca_ttml,
                    resultado,
                    humana,
                    idioma_atual=_idioma_ttml(ttml_sidecar_atual),
                    settings=self.settings,
                )
                # MP3 com vários USLT: completar não substitui a
                # principal (outros idiomas ficam; devin #180).
                multi_uslt = False
                if caminho.lower().endswith(".mp3"):
                    try:
                        multi_uslt = (
                            sum(
                                1
                                for q in aberto.audio.tags.getall("USLT")
                                if str(q.desc or "") != "UNSYNCEDLYRICS"
                            )
                            > 1
                        )
                    except Exception:
                        multi_uslt = False
                upgrade_bilingue = bool(
                    synced
                    and bilingue
                    and lyr.principal_bilingue_intercalada(synced)
                    and not lyr.principal_bilingue_intercalada(letra_atual)
                    and (humana or getattr(resultado, "local_existente", False))
                )
                # Upgrade de idioma: es+en sai por nível maior (PT
                # humana ou PT automática opt-in); preserva já barra
                # nível menor/igual sem ganho.
                from tidal_dl.letras.lyrics_cmd import _fonte_ttml_sidecar

                nivel_candidata = lyr.nivel_resultado(resultado, self.settings)
                nivel_audio = _nivel_existente(
                    idioma_atual,
                    bilingue=bilingue_atual,
                    automatica=marca_auto,
                    settings=self.settings,
                )
                upgrade_idioma = bool(
                    synced
                    and bilingue
                    and lyr.principal_bilingue_intercalada(synced)
                    and nivel_candidata > nivel_audio
                )
                upgrade_idioma_ttml = bool(
                    ttml
                    and bilingue
                    and nivel_candidata
                    > _nivel_existente(
                        _idioma_ttml(ttml_atual),
                        bilingue=_ttml_bilingue(ttml_atual),
                        automatica=_ttml_automatico(ttml_atual),
                        settings=self.settings,
                    )
                )
                upgrade_idioma_lrc = bool(
                    synced
                    and bilingue
                    and nivel_candidata
                    > _nivel_existente(
                        idioma_lrc_atual,
                        bilingue=lrc_bilingue,
                        automatica=marca_lrc,
                        settings=self.settings,
                    )
                )
                upgrade_idioma_ttml_sidecar = bool(
                    ttml
                    and bilingue
                    and nivel_candidata
                    > _nivel_existente(
                        _idioma_ttml(ttml_sidecar_atual),
                        bilingue=ttml_bilingue,
                        automatica=marca_ttml,
                        settings=self.settings,
                    )
                    and _fonte_ttml_sidecar(ttml_sidecar_atual)
                )
                conversao_palavra = bool(
                    synced
                    and not getattr(self.settings, "lyrics_word_sync", False)
                    and lyr.tem_sincronia_palavra(letra_atual)
                    and not lyr.tem_sincronia_palavra(synced)
                    and preserva
                )
                escreve_embed = bool(
                    destinos
                    and destinos.lrc_embutida
                    and (plain or synced)
                    and not multi_uslt
                    and (
                        not letra_atual
                        or (marca_auto and humana and nivel_candidata >= nivel_audio)
                        or (not lyr.tem_sincronia(letra_atual) and synced and preserva)
                        or upgrade_bilingue
                        or upgrade_idioma
                        or conversao_palavra
                    )
                )
                escreve_ttml_embed = bool(
                    destinos
                    and destinos.ttml_embutida
                    and ttml
                    and (
                        upgrade_idioma_ttml
                        or not ttml_atual
                        or (
                            not lyr.ttml_tem_tempos(ttml_atual)
                            and lyr.ttml_tem_tempos(ttml)
                            and preserva_ttml_embed
                        )
                    )
                )
                sidecar_atual = _ler_texto(raiz + ".lrc")
                escreve_lrc = bool(
                    destinos
                    and destinos.lrc_arquivo
                    and synced
                    and preserva_lrc
                    and (
                        not (lrc_bilingue and not marca_lrc and os.path.isfile(raiz + ".lrc"))
                        or (
                            _lrc_cobre_original(synced, sidecar_atual)
                            if upgrade_idioma_lrc
                            else _lrc_cobre_texto_existente(synced, sidecar_atual)
                        )
                    )
                    and (
                        not os.path.isfile(raiz + ".lrc")
                        or not lyr.tem_sincronia(sidecar_atual)
                        or (
                            sidecar_atual.lstrip().startswith("[by:")
                            and bilingue
                            and lyr.principal_bilingue_intercalada(synced)
                            and not lyr.principal_bilingue_intercalada(sidecar_atual)
                            and (humana or getattr(resultado, "local_existente", False))
                        )
                        or (sidecar_atual.lstrip().startswith("[by:") and upgrade_idioma_lrc)
                        or (
                            sidecar_atual.lstrip().startswith("[by:")
                            and not getattr(self.settings, "lyrics_word_sync", False)
                            and lyr.tem_sincronia_palavra(sidecar_atual)
                            and not lyr.tem_sincronia_palavra(synced)
                        )
                    )
                )
                escreve_ttml = bool(
                    destinos
                    and destinos.ttml_arquivo
                    and ttml
                    and preserva_ttml
                    and (
                        not os.path.isfile(raiz + ".ttml")
                        or upgrade_idioma_ttml_sidecar
                        or not lyr.ttml_tem_tempos(_ler_texto(raiz + ".ttml"))
                    )
                )
                gravou = False
                try:
                    if escreve_embed or escreve_ttml_embed:
                        # Só TTML novo com principal preservada: fonte,
                        # idioma e marcas continuam os da principal
                        # existente, não os do resultado novo (devin #181).
                        preserva_meta = not escreve_embed and bool(letra_atual)
                        write_lyrics(
                            caminho,
                            plain if escreve_embed else "",
                            synced if escreve_embed else "",
                            str(aberto.primeiro("LYRICS_SOURCE") or "") if preserva_meta else fonte,
                            str(aberto.primeiro("LYRICS_LANG") or "unknown") if preserva_meta else idioma,
                            bilingue_atual if preserva_meta else bilingue,
                            marca_auto if preserva_meta else automatica,
                            ttml=ttml if escreve_ttml_embed else ttml_atual,
                            campo_traducao=campo if escreve_embed else "",
                            texto_traducao=texto_campo if escreve_embed else "",
                            ttml_arquivo=bool(escreve_ttml or os.path.isfile(raiz + ".ttml")),
                            gravar_principal=escreve_embed,
                            layout=lyr_layout(self.settings),
                            word_sync=bool(getattr(self.settings, "lyrics_word_sync", False)),
                        )
                        gravou = True
                    if escreve_lrc:
                        with open(raiz + ".lrc", "w", encoding="utf-8") as handle:
                            handle.write(lyr.conteudo_arquivo_lrc(synced, fonte, idioma, automatica))
                        gravou = True
                    if escreve_ttml:
                        with open(raiz + ".ttml", "w", encoding="utf-8") as handle:
                            handle.write(ttml if ttml.endswith("\n") else ttml + "\n")
                        gravou = True
                except Exception:
                    logger.debug("completar existente: letra não gravou", exc_info=True)
                    gravou = False
                if gravou:
                    completadas.append("letra")
            # Restantes relidos do disco (capa/letra/ordenação):
            # gravar um destino não apaga a falta do outro (devin #181).
            return completadas, self._faltas_existente(caminho, track, album)

        def _ler_texto(caminho_texto: str) -> str:
            try:
                with open(caminho_texto, encoding="utf-8", errors="replace") as handle:
                    return handle.read(65536)
            except OSError:
                return ""

        try:
            return await asyncio.to_thread(_gravar)
        except FATAL:
            raise
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("completar existente falhou", exc_info=True)
            return [], list(faltas)

    def _album_tem_upgrade(self, album: Album, tracks: list, pasta: str, pedido: int) -> bool:
        """Alguma faixa existente abaixo do pedido/catálogo (upgrade)?"""
        multi = album.number_of_volumes > 1
        for track in tracks:
            base = self.track_basename(track, album, multi_disc=multi)
            caminho = self._existing(
                self._pasta_faixa(pasta, track, multi), base, track.id, getattr(track, "isrc", None)
            )
            if caminho and _precisa_upgrade_qualidade(track, album, caminho, pedido):
                return True
        return False

    async def _completar_existentes_album(
        self, album: Album, tracks: list, pasta: str
    ) -> list[tuple[Track, str, list[str], list[str]]]:
        """Completa capa/letra/tags/COMMENT das existentes do álbum.

        Devolve ``(faixa, caminho, completadas, restantes)`` só das
        que estavam incompletas, na ordem do álbum (o paralelo
        completa em qualquer ordem, o desfecho sai ordenado e com o
        índice de cada faixa). Arquivo que o banco/sentinela dizia
        pronto mas sumiu do disco entra como restante essencial
        ``sem arquivo`` -- nunca como já completa.
        """
        multi = album.number_of_volumes > 1
        alvos = []
        for track in tracks:
            base = self.track_basename(track, album, multi_disc=multi)
            caminho = self._existing(
                self._pasta_faixa(pasta, track, multi), base, track.id, getattr(track, "isrc", None)
            )
            if caminho:
                faltas = self._faltas_existente(caminho, track, album)
                if faltas:
                    alvos.append((track, caminho, faltas))
            else:
                alvos.append((track, "", ["sem arquivo"]))
        if not alvos:
            return []
        # O álbum pode ter milhares de faixas; crie no máximo um lote
        # do tamanho do orçamento de workers para não acumular tasks e
        # requests auxiliares no event loop.
        limite_lote = max(1, int(self._workers))
        sem_completar = asyncio.Semaphore(limite_lote)

        async def completar(track: Track, caminho: str, faltas: list[str]) -> Any:
            async with sem_completar:
                return await self._completar_existente(track, album, caminho, faltas)

        desfechos: list[tuple[Track, str, list[str], list[str]]] = []
        for inicio in range(0, len(alvos), limite_lote):
            lote = alvos[inicio : inicio + limite_lote]
            resultados: list[Any] = await asyncio.gather(
                *(
                    completar(track, caminho, faltas)
                    if caminho
                    else asyncio.sleep(0, result=([], list(faltas)))
                    for track, caminho, faltas in lote
                ),
                return_exceptions=True,
            )
            erro = next((resultado for resultado in resultados if isinstance(resultado, BaseException)), None)
            if erro is not None:
                raise erro
            for (track, caminho, _faltas), (completadas, restantes) in zip(lote, resultados, strict=True):
                desfechos.append((track, caminho, list(completadas), list(restantes)))
        return desfechos

    @staticmethod
    def _linhas_completude(
        album: Album,
        total_faixas: int,
        desfechos: Sequence[tuple[Track, str, list[str], list[str]]],
    ) -> list[str]:
        """Linhas concisas do desfecho, índice + ordem do álbum."""
        linhas = []
        for track, _caminho, completadas, restantes in desfechos:
            indice = indice_da_faixa(track, album, total_faixas)
            nome = f"[{indice}] {titulo_exibicao_de(track)}" if indice else titulo_exibicao_de(track)
            if completadas and not restantes:
                linhas.append(f"{nome}: completado {' + '.join(completadas)}")
            elif completadas:
                linhas.append(
                    f"{nome}: completado {' + '.join(completadas)} · ainda falta {', '.join(restantes)}"
                )
            elif not restantes:
                linhas.append(f"{nome}: completado")
            else:
                linhas.append(f"{nome}: incompleto {', '.join(restantes)}")
        return linhas

    async def _download_one_inner(
        self,
        track: Track,
        album: Album,
        folder: str,
        base: str,
        *,
        cover: Optional[bytes],
        total_tracks: int,
        label: str,
        requested_quality: Optional[int] = None,
        cover_source: Optional[str] = None,
        numero_tag: Optional[int] = None,
        total_tag: Optional[int] = None,
        numero_continuo: Optional[int] = None,
        stream_pronto: Optional[Stream] = None,
        fallback_pronto: Optional[list] = None,
        erro_stream: Optional[BaseException] = None,
        renomear_qualidade: bool = True,
        pasta_album: bool = True,
        mostrar_capa: bool = True,
        lancamento: tuple[str, Any] = ("", ""),
        indice: str = "",
        posicao_geral: str = "",
        capa_tarefa: Optional[asyncio.Task] = None,
        tarefas_pre_tags: Sequence[asyncio.Task] = (),
        numeracao_tarefa: Optional[asyncio.Task] = None,
    ) -> TrackResult:
        # Índice de exibição do chamador (playlist/misto): as etapas do
        # Atalho escalonado mostram a posição na coleção, não a do álbum.
        # No álbum misto/retry, `posicao_geral` (áudio+vídeo da rodada)
        # é o número do banner; o índice do terminal não muda.
        indice_etapa = indice or indice_da_faixa(track, album, total_tracks)

        def _fase(fase: str, detalhe: str = "") -> None:
            events.faixa_fase(
                folder,
                indice_etapa,
                track.id,
                titulo_exibicao_de(track),
                fase,
                detalhe,
                lancamento_tipo=lancamento[0],
                lancamento_id=lancamento[1],
                posicao_geral=posicao_geral,
                tipo_item="faixa",
            )

        requested_quality = (
            effective_quality(album, self.settings.quality)
            if requested_quality is None
            else requested_quality
        )
        # Diagnóstico nasce vazio: só divergência real do playback o
        # preenche (quality_request_reason não inventa motivo prévio).
        result = TrackResult(
            track.id,
            titulo_exibicao_de(track),
            requested_quality=requested_quality,
        )
        if fallback_pronto:
            result.fallback_steps.extend(fallback_pronto)
        # Isolamento por item (igual ao qobuz): criar a pasta e o dedup
        # moram DENTRO do try da faixa -- um EPERM aqui é falha desta
        # faixa (resumo + [INCOMPLETE]), não a morte do álbum inteiro.
        try:
            await executores.rodar_concluindo("escrita", os.makedirs, folder, exist_ok=True)
            found = await executores.rodar(
                "scan", self._existing, folder, base, getattr(track, "id", None), getattr(track, "isrc", None)
            )
            existente_forcado = found if getattr(self.settings, "force_download", False) else None
            existente_upgrade = None
            rank_original = _rank_qualidade_existente(found) if found else None
            if (
                found
                and not existente_forcado
                and _precisa_upgrade_qualidade(track, album, found, requested_quality)
            ):
                # Existente abaixo do pedido e do catálogo: completa
                # com upgrade (substitui no lugar, sem duplicar e
                # preservando a letra, como o --force).
                existente_forcado = existente_upgrade = found
                ui.detail(f"└─ Estado  qualidade menor que a pedida: upgrade de {label}")
            if found and not existente_forcado:
                if self.settings.verify_after_download and not await self._verificar_audio(found, label):
                    # Existente corrompido: guarda como .corrupt e baixa de novo.
                    with contextlib.suppress(OSError):
                        await executores.rodar_concluindo("escrita", os.replace, found, found + ".corrupt")
                    ui.warn(f"{label}: arquivo existente corrompido; baixando de novo")
                else:
                    result.success = result.skipped = True
                    result.path = found
                    # Existente entra no agregado/resumo pela qualidade do
                    # arquivo (probe), não pela configurada.
                    qualidade_existente = garantir_qualidade(result)
                    # Desenho do qobuz: ``Pulando: arquivo (Já existe ·
                    # qualidade real)``; existente incompleto não prova
                    # completude: capa/letra que faltam são completadas
                    # agora (sem rebaixar) e o ramo Estado diz o desfecho
                    # em linha concisa.
                    ui.skip(f"Pulando: {label} (Já existe · {rotulo_qualidade_faixa(result)})")
                    faltas = self._faltas_existente(found, track, album)
                    if faltas:
                        completadas, restantes = await self._completar_existente(
                            track,
                            album,
                            found,
                            faltas,
                            capa_tarefa=capa_tarefa,
                            cover=cover,
                            cover_source=cover_source,
                        )
                        if completadas and not restantes:
                            ui.detail(f"└─ Estado  completado: {' + '.join(completadas)}")
                        elif completadas:
                            ui.detail(
                                f"└─ Estado  completado: {' + '.join(completadas)}"
                                f" · ainda falta: {', '.join(restantes)}"
                            )
                        elif not restantes:
                            ui.detail("└─ Estado  completado")
                        else:
                            ui.detail(f"└─ Estado  existente incompleto: {', '.join(restantes or faltas)}")
                        _aplicar_desfecho_existente(result, completadas, restantes)
                    if renomear_qualidade:
                        result.path = self._renomear_faixa_qualidade(track, album, found, qualidade_existente)
                    return result
        except FATAL:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            result.error = _download_error_text(exc)
            ui.error(f"{label}: {result.error}")
            logger.debug("falha ao preparar faixa %s", track.id, exc_info=True)
            return result

        # MusicBrainz (opt-in) em paralelo com o download, como no qobuz:
        # a consulta de ~1 s/faixa não soma ao tempo da faixa.
        mb_task = None
        if getattr(self.settings, "musicbrainz", False) and track.isrc:
            mb_task = asyncio.ensure_future(self._com_aux(lambda: self._musicbrainz_ids(track, album)))
        # Prefetch de letra/gênero junto com o download (lançado após
        # resolver o stream, consumido no pós): a rede sequencial da
        # letra/gênero não ocupa mais a vaga de pós-processamento.
        # Falha do download cancela as tarefas no finally; falha da
        # letra/gênero sobe no pós, como antes.
        letra_task = None
        genero_task = None
        tmp = os.path.join(folder, f"{TMP_PREFIX}{track.id}.part")
        remux_tmp = os.path.join(folder, f"{TMP_PREFIX}{track.id}.flac")
        staged_audio: Optional[str] = None
        staged_lrc: Optional[str] = None
        staged_ttml: Optional[str] = None
        sem_rede, sem_pos = self._sem_rede, self._sem_pos
        rede_presa = pos_presa = False
        try:
            if sem_rede is not None:
                await sem_rede.acquire()
                rede_presa = True
            if not track.available:
                raise NonStreamable("faixa indisponível na sua região/conta")

            def on_fallback(frm: str, to: str, why: Exception) -> None:
                result.fallback_steps.append((frm, to, str(why)))
                logger.debug("%s: %s -> %s (%s)", label, frm, to, why)
                ui.warn(_aviso_fallback(label, frm, to))

            atmos_catalogo = is_dolby_atmos(
                track.audio_quality, track.audio_modes, track.media_metadata_tags
            ) or is_dolby_atmos(album.audio_quality, album.audio_modes, album.media_metadata_tags)
            if erro_stream is not None:
                # Sondagem prévia da faixa avulsa já falhou: o erro é o
                # desfecho, sem segunda chamada ao playback.
                raise erro_stream
            if stream_pronto is not None:
                # Faixa avulsa: playback sondado 1x p/ o cabeçalho e
                # reaproveitado aqui, sem baixar/sondar 2x.
                stream = stream_pronto
            else:
                stream = await resolve_stream(
                    self.api,
                    track.id,
                    requested_quality,
                    allow_fallback=self.settings.allow_quality_fallback,
                    on_fallback=on_fallback,
                    preferred_tier=DOLBY_ATMOS_TIER if atmos_catalogo else None,
                )
            if existente_upgrade:
                rank_stream = QUALITY_BY_NAME.get((stream.quality or "").upper())
                if rank_stream is not None and rank_original is not None and rank_stream <= rank_original:
                    # Catálogo anunciou mais, a conta entregou igual/
                    # pior: original fica (nunca substitui por pior),
                    # completa capa/letra/tags e não transfere à toa.
                    ui.detail("└─ Estado  upgrade sem melhora na conta: original mantido")
                    result.success = result.skipped = True
                    result.path = existente_upgrade
                    qualidade_existente = garantir_qualidade(result)
                    faltas = self._faltas_existente(existente_upgrade, track, album)
                    if faltas:
                        completadas, restantes = await self._completar_existente(
                            track,
                            album,
                            existente_upgrade,
                            faltas,
                            capa_tarefa=capa_tarefa,
                            cover=cover,
                            cover_source=cover_source,
                        )
                        _aplicar_desfecho_existente(result, completadas, restantes)
                    if renomear_qualidade:
                        result.path = self._renomear_faixa_qualidade(
                            track, album, existente_upgrade, qualidade_existente
                        )
                    return result
            if self.settings.lyrics:

                async def buscar_letra() -> Any:
                    # Pré-busca junto do áudio: a linha viva (só em
                    # demora real) mostra a fonte corrente da cascata
                    # via on_provider, sem linha permanente repetida.
                    async with vigiar_async("buscando letra", item=str(track.title or "")) as espera_letra:
                        data = await self.api.get_lyrics(track.id)
                        return await self._letras.buscar(
                            resposta_tidal=data,
                            artist=track.artist_names,
                            title=track.title,
                            album=album.full_title,
                            isrc=track.isrc,
                            duration=track.duration,
                            fallback=self.settings.lyrics_fallback,
                            on_provider=lambda fonte: espera_letra.atualizar(servico=str(fonte or "")),
                            upc=getattr(album, "upc", "") or "",
                        )

                letra_task = asyncio.ensure_future(self._com_aux(buscar_letra))
            # Gênero só entra nas tags de FLAC/M4A (DASH FLAC com
            # remux=none sai MP4 sem tags): prefetch só nesses casos.
            if not getattr(self.settings, "no_genre_tag", False) and not (
                stream.is_dash and stream.is_flac and self.settings.remux == "none"
            ):
                genero_task = asyncio.ensure_future(
                    self._com_aux(
                        lambda: self._genero_vigiado(self._genre_lookup.enrich(track, album), track.title)
                    )
                )
            # Métrica da capa na largada só com a capa já em mãos: a
            # busca única do álbum corre em paralelo com o áudio e a
            # largada nunca espera por ela (nem promete origem que
            # ainda não chegou).
            pronta = self._capa_pronta(capa_tarefa)
            if pronta is not None:
                cover, cover_source = pronta
            inicio = time.monotonic()
            size = await self._download_stream(
                stream,
                tmp,
                label,
                capa=self._capa_meta(cover, cover_source) if mostrar_capa else "",
                capa_tarefa=capa_tarefa if mostrar_capa else None,
            )
            result.size_bytes = size
            result.elapsed = time.monotonic() - inicio
            # Pipeline: áudio no disco, vaga de rede liberada; o resto
            # (remux/letras/tags/verificação) é pós-processamento.
            if rede_presa and sem_rede is not None:
                sem_rede.release()
                rede_presa = False
            if sem_pos is not None:
                await sem_pos.acquire()
                pos_presa = True
            # Ramo "Áudio transferido" no sequencial; no paralelo as
            # métricas são anotadas p/ o bloco atômico (Arquivo/Origem).
            ui.done(
                ui.tail(
                    f"Concluído: {label}",
                    ui.stats_text(size, result.elapsed, size),
                )
            )
            bit_depth, rate = stream.bit_depth, stream.sample_rate
            audio_path, ext = tmp, stream.extension
            if stream.is_dash and stream.is_flac:
                if self.settings.remux == "none":
                    ext = "mp4"
                else:
                    _fase("convertendo")
                    if not self._parallel:
                        ui.step(f"{ui.tree_mid()} Montando o arquivo FLAC final")
                    info = await self._remux_flac(tmp, remux_tmp)
                    remove_quiet(tmp)
                    audio_path = remux_tmp
                    bit_depth = info.get("bit_depth") or bit_depth
                    rate = info.get("sample_rate") or rate
            elif stream.is_dash:
                ext = "m4a"

            # Capa só é necessária nas tags: a busca única do álbum
            # (lançada antes dos jobs, reaproveitada por todas as
            # faixas/vídeos) é aguardada aqui, já com o áudio no disco
            # e a letra ainda em prefetch paralelo.
            if capa_tarefa is not None:
                cover, cover_source = await self._aguardar_capa(capa_tarefa)
            if cover and self.settings.embed_art:
                _fase("capa")
            lyrics_plain, lrc, lyrics_source = "", None, ""
            lyrics_language, lyrics_bilingual = "unknown", False
            lyrics_auto_translation = False
            lyrics_ttml, lyrics_campo, lyrics_texto_traducao = "", "", ""
            destinos_letra = lyr.destinos_de_settings(self.settings)
            if self.settings.lyrics:
                _fase("letra")
                ui.search(f"Procurando letras: {label}")
                # Resultado do prefetch lançado junto com o download;
                # as linhas da árvore saem aqui, na mesma ordem de antes.
                # Erro da cascata de letras (ex.: contrato de clone
                # desencontrado) não derruba o áudio já baixado nem
                # vira concluído: publica sem letra, a auditoria
                # final marca ``sem letra``/parcial e [INCOMPLETE] fica.
                try:
                    resultado = await letra_task if letra_task is not None else None
                    if resultado is None:  # pragma: no cover - prefetch sempre lançado
                        data = await self.api.get_lyrics(track.id)
                        resultado = await self._letras.buscar(
                            resposta_tidal=data,
                            artist=track.artist_names,
                            title=track.title,
                            album=album.full_title,
                            isrc=track.isrc,
                            duration=track.duration,
                            fallback=self.settings.lyrics_fallback,
                            upc=getattr(album, "upc", "") or "",
                        )
                except FATAL:
                    raise
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.debug("letra indisponível no download", exc_info=True)
                    resultado = lyr.ResultadoLetra()
                lyrics_plain, lrc, lyrics_source = (
                    resultado.plain,
                    resultado.lrc,
                    resultado.source,
                )
                lyrics_ttml = str(getattr(resultado, "ttml", "") or "")
                lyrics_campo = str(getattr(resultado, "campo_traducao", "") or "")
                lyrics_texto_traducao = str(getattr(resultado, "texto_traducao", "") or "")
                if lyr.so_sincronizada(self.settings) and not lrc:
                    # only_synced_lyrics (padrão ligado): plana do Tidal/
                    # cascata, TTML sem tempos e campo de tradução sem
                    # principal sincronizada não são gravados; a tela
                    # vira `Sem letra`, sem provedor falso. Plana só com
                    # only_synced_lyrics = false explícito.
                    lyrics_plain = ""
                    if not lyr.ttml_tem_tempos(lyrics_ttml):
                        lyrics_ttml = ""
                    lyrics_campo = ""
                    lyrics_texto_traducao = ""
                elif lyr.so_sincronizada(self.settings) and not lyr.ttml_tem_tempos(lyrics_ttml):
                    # TTML sem tempos não entra nem acompanhando LRC.
                    lyrics_ttml = ""
                if destinos_letra is not None and not (
                    destinos_letra.lrc_embutida or destinos_letra.lrc_arquivo
                ):
                    # Formato só TTML: plana/LRC não é destino; sem TTML
                    # derivável, nada é gravado (vazio nunca apaga).
                    lyrics_plain = ""
                    if not lyrics_ttml:
                        lrc = None
                lyrics_language = resultado.language
                lyrics_bilingual = resultado.bilingual
                lyrics_auto_translation = bool(getattr(resultado, "traducao_automatica", False))
                # Tela escalonada da letra: UMA só, provedor real
                # vencedor + sincronia (`LrcRed - sincronizada`,
                # `Musixmatch - não sincronizada`), só quando o
                # resultado chega (nunca inventar antes nem separar
                # provedor e sincronia em telas distintas). Sem letra
                # gravada (inclusive plana descartada por
                # only_synced_lyrics), `Sem letra` sem provedor falso.
                # A tradução (automática) vem depois, sem apagar a
                # tela do provedor/sincronia da fila.
                ttml_gravavel = bool(
                    lyrics_ttml
                    and destinos_letra is not None
                    and (destinos_letra.ttml_embutida or destinos_letra.ttml_arquivo)
                )
                if lrc or lyrics_plain or ttml_gravavel:
                    sincronizada = bool(lrc or lyr.ttml_tem_tempos(lyrics_ttml))
                    _fase(
                        ("letra_sync" if sincronizada else "letra_sem_sync")
                        + ("_bilingue" if lyrics_bilingual else ""),
                        lyrics_source,
                    )
                    if lyrics_auto_translation:
                        _fase("traducao")
                else:
                    _fase("sem_letra")
                # Meta igual ao qobuz/núcleo: ``sincronizadas · só no
                # metadata · via PROVEDOR`` (destino parcial nomeado;
                # ambos não se repete) e BILINGUAL quando bilíngue.
                destino_letra = ""
                if destinos_letra is not None:
                    embutida = destinos_letra.lrc_embutida or destinos_letra.ttml_embutida
                    arquivo = destinos_letra.lrc_arquivo or destinos_letra.ttml_arquivo
                    if embutida and not arquivo:
                        destino_letra = "só no metadata"
                    elif arquivo and not embutida:
                        destino_letra = "só em .ttml" if destinos_letra.ttml_arquivo else "só em .lrc"
                if lrc or (ttml_gravavel and lyr.ttml_tem_tempos(lyrics_ttml)):
                    ui.lyrics(
                        ui.tail(
                            f"Letras: {label}",
                            ui.join_meta(
                                "BILINGUAL" if lyrics_bilingual else "",
                                "sincronizadas",
                                destino_letra,
                                f"via {lyrics_source}",
                            ),
                        )
                    )
                elif lyrics_plain or ttml_gravavel:
                    ui.lyrics(
                        ui.tail(
                            f"Letras: {label}",
                            ui.join_meta(
                                "BILINGUAL" if lyrics_bilingual else "",
                                "sem sincronia",
                                destino_letra,
                                f"via {lyrics_source}",
                            ),
                        )
                    )
                else:
                    # Aviso amarelo imediato no sequencial; no paralelo é
                    # anotado p/ o ramo Letras do bloco (tagged_lines).
                    for linha in ui.tagged_lines(
                        "warn",
                        ui.tail(
                            f"Nenhuma letra encontrada: {label}",
                            "via Tidal e cascata do ultra-core",
                        ),
                    ):
                        ui.emit_always(linha)

            # Pós-processamento num job só do executor de pós (save
            # único): probe da qualidade real -> build_tags -> UMA
            # gravação de tags/capa -> .lrc -> probe final de
            # confirmação, tudo na mesma thread, sem hops de executor
            # entre cada etapa e sem o .lrc gravado no event loop.
            # Qualidade real: probe do arquivo (mutagen) > STREAMINFO
            # do remux > campos reais do playback; o probe roda ANTES
            # das tags p/ o COMMENT sair com a real.
            qualidade_playback = qualidade_do_playback(stream, bit_depth=bit_depth, sample_rate=rate)
            final = caminho_final(folder, truncate_name(base, OK_MAX_CHARACTER_LENGTH, f".{ext}") + f".{ext}")
            if existente_forcado and existente_forcado.lower().endswith(f".{ext}"):
                final = existente_forcado
            if await executores.rodar("scan", os.path.exists, final) and final != existente_forcado:
                # Nome ocupado por outra faixa/lançamento (homônima):
                # reserva sufixo em vez de falhar na publicação sem
                # sobrescrita. O sufixo também precisa estar livre p/
                # a letra (.lrc) e p/ áudio de outra extensão com o
                # mesmo nome-base, senão a letra sobrescrevia a do
                # outro arquivo. A retomada acha o sufixo pelo ID.
                from tidal_dl.compatibilidade.plataforma import resolver_colisao

                ocupados = [final]
                while True:
                    candidato = resolver_colisao(final, ocupados)
                    raiz_candidato = os.path.splitext(candidato)[0]
                    if not await executores.rodar(
                        "scan",
                        lambda raiz=raiz_candidato: any(
                            os.path.exists(raiz + ext_outra)
                            for ext_outra in (
                                ".lrc",
                                ".ttml",
                                ".flac",
                                ".m4a",
                                ".mp4",
                                ".mp3",
                            )
                        ),
                    ):
                        final = candidato
                        break
                    ocupados.append(candidato)
            staged_audio = await executores.rodar_concluindo("escrita", _staging_path, final)
            audio_staging: str = staged_audio
            await executores.rodar_concluindo("escrita", os.replace, audio_path, audio_staging)
            if lrc and destinos_letra is not None and destinos_letra.lrc_arquivo:
                staged_lrc = await executores.rodar_concluindo(
                    "escrita", _staging_path, os.path.splitext(final)[0] + ".lrc"
                )
            if lyrics_ttml and destinos_letra is not None and destinos_letra.ttml_arquivo:
                staged_ttml = await executores.rodar_concluindo(
                    "escrita", _staging_path, os.path.splitext(final)[0] + ".ttml"
                )
            musicbrainz_ids = None
            if mb_task is not None:
                with contextlib.suppress(Exception):
                    musicbrainz_ids = await mb_task
            if ext in ("flac", "m4a") and not getattr(self.settings, "no_genre_tag", False):
                if genero_task is not None:
                    await genero_task
                else:  # pragma: no cover - prefetch sempre lançado
                    await self._genero_vigiado(self._genre_lookup.enrich(track, album), track.title)
            # Preparação compartilhada lançada antes dos jobs (gênero
            # do álbum/faixa avulsa): só as tags precisam dela, então
            # a espera é aqui, com shield p/ não cancelar p/ os outros.
            for tarefa_pre in tarefas_pre_tags:
                with contextlib.suppress(Exception):
                    await asyncio.shield(tarefa_pre)
            if numeracao_tarefa is not None:
                numero_continuo, total_tag = await asyncio.shield(numeracao_tarefa)
            tags_originais: dict[str, Any] = {}
            if existente_forcado and self.settings.embed_art:
                # Capa embutida válida não rebaixa no --force/upgrade:
                # candidata menor/ilegível preserva a existente (com a
                # origem dela); só candidata superior troca.
                try:
                    capas = await executores.rodar("scan", metadata.capas_embutidas, existente_forcado)
                    preservada = _capa_preservada(capas, cover)
                    if preservada is not None:
                        from ultra_core.tags import ler_tags as _ler_tags_capa

                        tags_capa = await executores.rodar("scan", _ler_tags_capa, existente_forcado)
                        cover = preservada
                        cover_source = next(
                            (str(v) for v in tags_capa.get(metadata.COVER_SOURCE_TAG, []) if str(v).strip()),
                            cover_source or COVER_SOURCE_TIDAL,
                        )
                except Exception:
                    logger.debug("Falha ao preservar capa existente", exc_info=True)
            if existente_upgrade:
                # Upgrade não é --force: tags do original acompanham o
                # substituto (personalizado fica).
                try:
                    from ultra_core.tags import ler_tags as _ler_tags_originais

                    tags_originais = await executores.rodar("scan", _ler_tags_originais, existente_upgrade)
                except Exception:
                    logger.debug("Falha ao ler tags do original p/ upgrade", exc_info=True)
            if existente_forcado:
                # --force/upgrade nunca rebaixa a hierarquia: PT
                # humana/automática opt-in existente não sai por EN
                # humana nem monolíngue; sem letra nova válida, a
                # embutida acompanha (vazio nunca apaga).
                try:
                    from ultra_core.tags import ler_tags as _ler_tags_existentes

                    _tags_existentes = await executores.rodar("scan", _ler_tags_existentes, existente_forcado)
                    _principal = next((v for v in _tags_existentes.get("LYRICS", []) if str(v).strip()), "")
                    if _principal:
                        _idioma_existente = next(
                            (v for v in _tags_existentes.get("LYRICS_LANG", []) if str(v).strip()),
                            "",
                        )
                        _bilingue_existente = next(
                            iter(_tags_existentes.get("LYRICS_BILINGUAL", [])), ""
                        ) in ("1", "true", "True") or any(
                            str(chave).upper().startswith("LYRICS-") and str(chave).upper() != "LYRICS-TTML"
                            for chave in _tags_existentes
                        )
                        _auto_existente = lyr.tem_marca_traducao_automatica(
                            " ".join(str(v) for v in _tags_existentes.get("COMMENT", []))
                        )
                        _alvo = lyr.alvo_traducao(self.settings)
                        _opt_in = bool(getattr(self.settings, "lyrics_auto_translation", False))
                        _nivel_existente = lyr.nivel_traducao(
                            _idioma_existente,
                            bilingue=_bilingue_existente,
                            automatica=_auto_existente,
                            alvo=_alvo,
                            automatica_opt_in=_opt_in,
                        )
                        _nivel_nova = lyr.nivel_traducao(
                            lyrics_language,
                            bilingue=lyrics_bilingual,
                            automatica=lyrics_auto_translation,
                            alvo=_alvo,
                            automatica_opt_in=_opt_in,
                        )
                        if not (lrc or lyrics_plain or lyrics_ttml) or _nivel_existente > _nivel_nova:
                            lrc = _principal if lyr.tem_sincronia(_principal) else None
                            lyrics_plain = "" if lrc else _principal
                            lyrics_source = next(
                                (v for v in _tags_existentes.get("LYRICS_SOURCE", []) if str(v).strip()),
                                lyrics_source,
                            )
                            lyrics_language = _idioma_existente or lyrics_language
                            lyrics_bilingual = _bilingue_existente
                            lyrics_auto_translation = _auto_existente
                            lyrics_ttml = next(
                                (v for v in _tags_existentes.get("LYRICS_TTML", []) if str(v).strip()),
                                "",
                            )
                            lyrics_campo = ""
                            lyrics_texto_traducao = ""
                            for _chave, _valores in _tags_existentes.items():
                                if str(_chave).upper().startswith("LYRICS-") and _valores:
                                    lyrics_campo = str(_chave).upper()
                                    lyrics_texto_traducao = str(_valores[0])
                                    break
                except Exception:
                    logger.debug("Falha ao preservar letra existente no --force", exc_info=True)
            embutir_lrc = bool(destinos_letra and destinos_letra.lrc_embutida)
            embutir_ttml = bool(destinos_letra and destinos_letra.ttml_embutida and lyrics_ttml)
            embutir = embutir_lrc or embutir_ttml
            settings_pos = self.settings

            def _pos_unico() -> tuple:
                # Uma abertura só: qualidade real + COMMENT existente
                # do staging saem do mesmo parse (antes: probe, leitura
                # do COMMENT dentro do tag_file e probe final -- 3
                # aberturas; tag não muda codec/bits/taxa/bitrate do
                # stream, então o probe final era redundante).
                comentario_existente: list | None = None
                try:
                    from tidal_dl.tags.sessao import abrir_audio

                    aberto = abrir_audio(audio_staging)
                    sondada = aberto.qualidade
                    comentario_existente = list(aberto.tags.get("COMMENT") or [])
                except Exception:
                    sondada = sondar_qualidade(audio_staging)
                qualidade = combinar_qualidades(sondada, qualidade_playback)
                falhas: list[str] = []
                sem_mutagen = False
                if ext in ("flac", "m4a"):
                    tags = metadata.build_tags(
                        track,
                        album,
                        stream,
                        # TRACKTOTAL por disco (total_tag de quem chama;
                        # na numeração contínua, o do álbum). None = não
                        # conhecido: build_tags só cai no total do álbum
                        # em disco único, nunca o disfarça de total do disco.
                        total_tracks=total_tag,
                        total_discs=album.number_of_volumes,
                        lyrics=lyrics_plain if embutir_lrc else "",
                        lyrics_synced=(lrc or "") if embutir_lrc else "",
                        lyrics_source=lyrics_source if embutir else "",
                        lyrics_language=lyrics_language if embutir else "",
                        lyrics_bilingual=lyrics_bilingual if embutir else False,
                        lyrics_auto_translation=lyrics_auto_translation if embutir else False,
                        lyrics_ttml=lyrics_ttml if embutir_ttml else "",
                        lyrics_campo_traducao=lyrics_campo if embutir_lrc else "",
                        lyrics_texto_traducao=lyrics_texto_traducao if embutir_lrc else "",
                        lyrics_ttml_arquivo=bool(staged_ttml),
                        cover=cover if settings_pos.embed_art else None,
                        cover_size=settings_pos.embedded_art_size,
                        cover_source=cover_source,
                        musicbrainz_ids=musicbrainz_ids,
                        bit_depth=qualidade.bits,
                        sample_rate=qualidade.taxa_hz,
                        qualidade_real=qualidade,
                        settings=settings_pos,
                        track_number=numero_tag if numero_tag is not None else numero_continuo,
                    )
                    try:
                        metadata.tag_file(
                            audio_staging,
                            tags,
                            cover if settings_pos.embed_art else None,
                            settings=settings_pos,
                            comentario_existente=comentario_existente,
                        )
                        if tags_originais:
                            # Personalizado/presente do original vence
                            # o modelo; técnico do áudio novo fica.
                            _tecnicas = {
                                "COMMENT",
                                "COVER_SOURCE",
                                "TIDALTRACKID",
                                "TIDALALBUMID",
                                "REPLAYGAIN_TRACK_GAIN",
                                "REPLAYGAIN_TRACK_PEAK",
                                "REPLAYGAIN_ALBUM_GAIN",
                                "REPLAYGAIN_ALBUM_PEAK",
                                "EXPLICIT",
                                "RATING",
                                "ITUNESADVISORY",
                            }
                            _desligados = metadata.campos_desligados(settings_pos)
                            preservadas = {
                                str(chave).upper(): valores
                                for chave, valores in tags_originais.items()
                                if valores
                                and str(chave).upper() not in _tecnicas
                                and str(chave).upper() not in _desligados
                                and not str(chave).upper().startswith("LYRICS")
                                and not str(chave).upper().endswith("_URL")
                            }
                            # Sort exato acompanha o título/álbum
                            # preservado, nunca o modelo: senão a
                            # auditoria final acusa ordenação velha.
                            for visivel, sort in (
                                ("TITLE", "TITLESORT"),
                                ("ALBUM", "ALBUMSORT"),
                            ):
                                if preservadas.get(visivel):
                                    preservadas[sort] = preservadas[visivel]
                            if preservadas:
                                metadata.gravar_tags_com_ordenacao(
                                    audio_staging,
                                    preservadas,
                                    vocabulario=metadata.vocabulario_tidal(),
                                )
                    except ImportError:
                        sem_mutagen = True
                        falhas.append("falha ao gravar tags (mutagen não instalado; pip install mutagen)")
                    except Exception as exc:
                        falhas.append(f"falha ao gravar tags ({exc})")
                if staged_lrc and lrc:
                    try:
                        # .lrc do qobuz/núcleo: cabeçalho [by:]/[la:] e
                        # marcas normalizadas (a tag guarda o texto da fonte).
                        from tidal_dl.letras.layout import juntar_principal

                        lrc_arquivo = lrc
                        if lyrics_texto_traducao and not lyr.principal_bilingue_intercalada(lrc):
                            lrc_arquivo = juntar_principal(lrc, lyrics_texto_traducao) or lrc
                        with open(staged_lrc, "w", encoding="utf-8") as fh:
                            fh.write(
                                lyr.conteudo_arquivo_lrc(
                                    lrc_arquivo,
                                    lyrics_source,
                                    lyrics_language,
                                    lyrics_auto_translation,
                                )
                            )
                    except OSError as exc:
                        falhas.append(f"falha ao gravar .lrc ({exc})")
                if staged_ttml and lyrics_ttml.strip():
                    try:
                        with open(staged_ttml, "w", encoding="utf-8") as fh:
                            fh.write(lyrics_ttml if lyrics_ttml.endswith("\n") else lyrics_ttml + "\n")
                    except OSError as exc:
                        falhas.append(f"falha ao gravar .ttml ({exc})")
                return qualidade, falhas, sem_mutagen

            _fase("tags")
            qualidade_real, falhas_pos, sem_mutagen = await executores.rodar("pos", _pos_unico)
            if sem_mutagen and not self._warned_tags:
                ui.warn("mutagen não instalado: arquivos ficarão SEM tags (pip install mutagen)")
                self._warned_tags = True
            bit_depth, rate = qualidade_real.bits, qualidade_real.taxa_hz

            if self.settings.verify_after_download:
                _fase("verificando")
            if self.settings.verify_after_download and not await self._verificar_audio(staged_audio, label):
                raise DownloadError("verificação de áudio falhou")
            if falhas_pos:
                raise DownloadError(
                    "; ".join(falhas_pos) + " (staging descartado; rode de novo para retomar)"
                )
            if existente_upgrade and rank_original is not None:
                rank_novo = _rank_qualidade_existente(staged_audio)
                if rank_novo is not None and rank_novo <= rank_original:
                    # Sondagem do staging não provou melhora: original
                    # fica, staging sai, nada é substituído por pior.
                    ui.detail("└─ Estado  upgrade sem melhora no arquivo: original mantido")
                    remove_quiet(staged_audio)
                    staged_audio = None
                    result.success = result.skipped = True
                    result.path = existente_upgrade
                    garantir_qualidade(result)
                    faltas = self._faltas_existente(existente_upgrade, track, album)
                    if faltas:
                        completadas, restantes = await self._completar_existente(
                            track,
                            album,
                            existente_upgrade,
                            faltas,
                            capa_tarefa=capa_tarefa,
                            cover=cover,
                            cover_source=cover_source,
                        )
                        _aplicar_desfecho_existente(result, completadas, restantes)
                    return result

            # Sidecar reservado p/ letra nova que a preservação
            # trocou por vazia não publica: o .lrc/.ttml existente
            # (bilíngue) fica, nunca sai arquivo vazio por cima.
            if staged_lrc and not lrc:
                remove_quiet(staged_lrc)
                staged_lrc = None
            if staged_ttml and not lyrics_ttml.strip():
                remove_quiet(staged_ttml)
                staged_ttml = None
            await executores.rodar_concluindo(
                "escrita",
                lambda: _publish_track_files(
                    audio_staging,
                    final,
                    staged_lrc,
                    staged_ttml,
                    substituir=bool(existente_forcado and final == existente_forcado),
                ),
            )
            if existente_forcado and os.path.realpath(existente_forcado) != os.path.realpath(final):
                # Config atual mudou a extensão: antigo da mesma faixa
                # só sai depois do substituto publicado com sucesso.
                await executores.rodar_concluindo("escrita", remove_quiet, existente_forcado)
            staged_audio = None
            staged_lrc = None
            staged_ttml = None
            result.success = True
            result.path = final
            result.quality = stream.quality
            _espelhar_qualidade(result, qualidade_real)
            if not result.file_format:
                result.file_format = (
                    dolby_file_format(stream.codec)
                    if is_dolby_codec(stream.codec)
                    else ("FLAC" if ext == "flac" else "AAC")
                )
            if renomear_qualidade:
                result.path = self._renomear_faixa_qualidade(track, album, final, qualidade_real)
                final = result.path
            if final.lower().endswith(".mp4"):
                await self._registrar_faixa_pasta(folder, track.id, final, album.id, pasta_album=pasta_album)
            actual_rank = QUALITY_BY_NAME.get((stream.quality or "").upper())
            fallback_detail = next((why for _frm, _to, why in result.fallback_steps if why), "")
            detail = f"; resposta da API: {fallback_detail}" if fallback_detail else ""
            chain = " → ".join([step[0] for step in result.fallback_steps] + [stream.quality])
            # Diagnóstico SÓ com divergência real e motivo certo: queda
            # por plano/stream protegido não vira "limite do catálogo".
            if actual_rank is not None and actual_rank < requested_quality:
                catalog_rank = album.max_quality_rank
                motivo = fallback_detail.lower()
                if "protegid" in motivo:
                    result.quality_reason = (
                        f"stream protegido no tier pedido; caminho efetivo: {chain}{detail}"
                    )
                elif any(
                    marca in motivo
                    for marca in ("permiss", "forbidden", "403", "plano", "assinatura", "sem permissão")
                ):
                    result.quality_reason = (
                        f"tier pedido indisponível para a conta/plano; caminho efetivo: {chain}{detail}"
                    )
                elif (
                    catalog_rank is not None
                    and actual_rank <= catalog_rank
                    and any(
                        marca in motivo
                        for marca in ("abaixo do solicitado", "sem url", "restrito", "indisponível")
                    )
                ):
                    result.quality_reason = (
                        f"playback confirmou o limite do catálogo "
                        f"({QUALITY_MAP[catalog_rank]}); caminho efetivo: {chain}{detail}"
                    )
                else:
                    result.quality_reason = (
                        f"playback não entregou o tier solicitado; caminho efetivo: {chain}{detail}"
                    )
            elif atmos_catalogo and not qualidade_real.atmos:
                result.quality_reason = (
                    f"Dolby Atmos indisponível; entregue estéreo "
                    f"({rotulo_qualidade_faixa(result)}); caminho efetivo: {chain}{detail}"
                )
            elif requested_quality >= 4 and bit_depth is not None and bit_depth < 24:
                result.quality_reason = (
                    f"o manifesto respondeu HI_RES_LOSSLESS, mas a qualidade "
                    f"real é {bit_depth} bits" + (f" e {rate / 1000:g} kHz".replace(".", ",") if rate else "")
                    # Diagnóstico é texto p/ gente: decimal com vírgula
                    # (44,1 kHz), como no resto do resumo -- o ponto fica
                    # só nos nomes de pasta/tags (decisão anterior).
                )
            if self.db_path:
                # Linha do tempo p/ `duplicates --historico` (melhor
                # esforço): acumula e grava em lote no fim da rodada
                # (uma conexão/transação), não uma por faixa.
                self._historico_pendente.append(
                    (
                        track.id,
                        track.isrc,
                        titulo_exibicao_de(track),
                        track.artist_names,
                        result.file_format,
                        bit_depth or "",
                        f"{rate / 1000:g}" if rate else "",
                        os.path.dirname(final),
                    )
                )
                if len(self._historico_pendente) >= 50:
                    await self._descarregar_historico()
        except FATAL:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            result.error = _download_error_text(exc)
            ui.error(f"{label}: {result.error}")
            logger.debug("falha em %s", track.id, exc_info=True)
        finally:
            # Prefetch não consumido (download falhou/cancelou) é
            # cancelado E aguardado: tarefa pendente esquecida vazava
            # "coroutine was never awaited"/"Task was destroyed".
            # Shield p/ o cancelamento de fora não interromper a
            # limpeza; exceção do prefetch não muda o desfecho.
            pendentes = [
                tarefa
                for tarefa in (mb_task, letra_task, genero_task)
                if tarefa is not None and not tarefa.done()
            ]
            for tarefa in pendentes:
                tarefa.cancel()
            if pendentes:
                await asyncio.shield(asyncio.gather(*pendentes, return_exceptions=True))
            for tarefa_prefetch in (mb_task, letra_task, genero_task):
                if tarefa_prefetch is not None and tarefa_prefetch.done() and not tarefa_prefetch.cancelled():
                    # Download falhou antes do consumo: recupera a
                    # exceção p/ não vazar "never retrieved" no log;
                    # o desfecho da faixa é o erro do download.
                    tarefa_prefetch.exception()
            if rede_presa and sem_rede is not None:
                sem_rede.release()
            if pos_presa and sem_pos is not None:
                sem_pos.release()
            remove_quiet(tmp)
            remove_quiet(remux_tmp)
            if staged_audio:
                remove_quiet(staged_audio)
            if staged_lrc:
                remove_quiet(staged_lrc)
            if staged_ttml:
                remove_quiet(staged_ttml)
            if self.settings.delay:
                # Banner do Atalho: motivo + retorno em <= 32
                # caracteres (a pausa --delay ficava muda lá;
                # devin-ai #158). DEMORA=off cala na origem.
                events.espera_demora(motivo="pausa", espera_s=float(self.settings.delay))
                async with vigiar_async(
                    "pausa entre faixas",
                    motivo="pausa",
                    espera_conhecida=float(self.settings.delay),
                ) as espera_demora:
                    if self._sleep is asyncio.sleep:
                        await vigia_padrao().dormir_async(float(self.settings.delay), espera_demora)
                    else:
                        await self._sleep(self.settings.delay)
        return result

    @staticmethod
    def _variants(final_dir: str) -> tuple[str, str]:
        parent, leaf = os.path.split(final_dir.rstrip("/\\"))
        return os.path.join(parent, MARK_IN_PROGRESS + leaf), os.path.join(parent, MARK_INCOMPLETE + leaf)

    def _pastas_variantes(self, final_dir: str) -> list[str]:
        """Pastas irmãs do álbum: final e marcadores em qualquer caixa.

        ``[incomplete]  X`` é a mesma retomada que ``[INCOMPLETE] X``:
        sem reconhecer a variante, a rodada criava pasta nova ao lado
        e rebaixava o que já estava entregue. Ordem: incompleta,
        em progresso, final (a incompleta é a retomada; a limpa ao
        lado não é mesclada nem apagada).
        """
        pai, folha = os.path.split(final_dir.rstrip("/\\"))
        folha_limpa = _sem_marcador_pasta(folha)
        achadas: list[tuple[int, str]] = []
        for nome in self._nomes_pasta(pai):
            if _sem_marcador_pasta(nome) != folha_limpa:
                continue
            caminho = os.path.join(pai, nome)
            if not os.path.isdir(caminho):
                continue
            prioridade = {"incomplete": 0, "in_progress": 1}.get(_marcador_pasta(nome), 2)
            achadas.append((prioridade, caminho))
        return [caminho for _prioridade, caminho in sorted(achadas)]

    def _prepare_workdir(self, final_dir: str, album_id: Any = None) -> str:
        progress_dir, _incomplete = self._variants(final_dir)
        for old in self._pastas_variantes(final_dir):
            # Variante cuja sentinela prova outro álbum/serviço não é
            # retomada deste: não move nem sobrescreve a sentinela
            # alheia (biblioteca mista, mesmo nome de pasta).
            payload = sentinel.read_sentinel(old)
            if payload and (
                payload.get("source") != "tidal"
                or (album_id is not None and str(payload.get("album_id") or "") not in ("", str(album_id)))
            ):
                continue
            if os.path.abspath(old) != os.path.abspath(progress_dir):
                if os.path.isdir(progress_dir):
                    # Progresso exato já existe (outra retomada): não
                    # sobrescrever nem mesclar pastas distintas.
                    continue
                # Renomeio seguro único (núcleo): destino arquivo ou
                # ocupado não é sobrescrito; falhando, o trabalho
                # continua onde o áudio ficou (antiga ou temporária
                # preservada), não numa pasta inexistente.
                return self._renomear_pasta_efetivo(old, progress_dir)
            return progress_dir
        os.makedirs(progress_dir, exist_ok=True)
        return progress_dir

    def _finish_workdir(
        self,
        work: str,
        final_dir: str,
        ok: bool,
        fallback_dir: Optional[str] = None,
    ) -> str:
        """Fecha a pasta de trabalho sem sobrescrever destino existente.

        Destino (corrigido p/ a qualidade real) já existente e
        não-vazio nunca é apagado: a pasta cai no ``fallback_dir``
        (nome provisório/original) e o aviso fica p/ quem chama.
        """
        _, incomplete = self._variants(final_dir)
        target = final_dir if ok else incomplete
        efetivo = self._renomear_pasta_efetivo(work, target)
        if os.path.abspath(efetivo) == os.path.abspath(target):
            return target
        if os.path.abspath(efetivo) != os.path.abspath(work):
            # Falha no meio: áudio preservado na temporária nomeada;
            # não tentar fallback a partir da origem que não existe
            # mais nem registrar a pasta antiga como final.
            return efetivo
        fallback = fallback_dir or final_dir
        if not ok:
            _, fallback = self._variants(fallback)
        if os.path.abspath(fallback) != os.path.abspath(target):
            efetivo = self._renomear_pasta_efetivo(work, fallback)
            if os.path.abspath(efetivo) == os.path.abspath(fallback):
                ui.warn(
                    f"Pasta mantida em {os.path.basename(fallback)}: "
                    f"o destino {os.path.basename(target)} já existe."
                )
            return efetivo
        return work

    async def _finalizar_interrupcao_album(
        self,
        work: str,
        album: Album,
        final_dir: str,
        video_preflight_error: str,
        tarefas: tuple[Optional[asyncio.Task], ...] = (),
    ) -> None:
        """Deixa uma pasta interrompida em estado recuperável pelo retry."""
        if not work:
            return
        progress.abort_event.set()
        pendentes = [tarefa for tarefa in tarefas if tarefa is not None and not tarefa.done()]
        for tarefa in pendentes:
            tarefa.cancel()
        if pendentes:
            await asyncio.gather(*pendentes, return_exceptions=True)
        agregado = await executores.rodar("pos", self._agregado_e_sentinela_parcial, work)
        destino_parcial = self.album_folder(album, agregado=agregado)
        await executores.rodar("pos", self._finish_workdir, work, destino_parcial, False, final_dir)
        raizes_tmp = [os.path.dirname(work)]
        if not video_preflight_error:
            raizes_tmp.append(self._video_root())
        await executores.rodar("pos", _limpar_temporarios, raizes_tmp, TMP_PREFIX)

    def _print_summary(
        self,
        kind: str,
        title: str,
        result: AlbumResult,
        elapsed: float | None = None,
        artista: str = "",
    ) -> None:
        """Resumo final estruturado (``RESUMO DO ÁLBUM`` etc.).

        Desenho único do ultra-core 0.7 (``summary_downloads`` com
        seções estruturadas sobre ``Apresentacao``): caixa de até 72
        colunas, rótulos em accent, itens resumidos com falhas e
        puladas todas, qualidade/diagnóstico em frase única e decimais
        com vírgula -- nada de nota em texto livre cinza. A qualidade
        entregue é o agregado real do núcleo (``linhas_arvore``, com
        codec e desconhecida explícita; existentes entram pelo probe
        do arquivo), o alvo só aparece com divergência real e o
        diagnóstico só com motivo de playback -- sem "até 192" e sem
        "sondagem do tier máximo" em sucesso.
        """
        total = len(result.tracks)
        skipped = sum(1 for track in result.tracks if track.skipped)
        failed = result.failed
        downloaded = sum(1 for track in result.tracks if track.success and not track.skipped)
        # Agregado real (ultra-core): novas + existentes/puladas pela
        # qualidade do arquivo/banco confiável, com codec (AAC/Atmos
        # não saem "16bit/44,1kHz") e desconhecida explícita.
        agregado = agregado_resultado(result)
        lowered_tracks = [
            track
            for track in result.tracks
            if track.item_kind == "faixa"
            and track.success
            and not track.skipped
            and QUALITY_BY_NAME.get(track.quality, 9)
            < (track.requested_quality if track.requested_quality is not None else self.settings.quality)
        ]
        quality_diagnostics: dict[str, tuple[int, str]] = {}
        for track in result.tracks:
            if track.item_kind == "faixa" and track.success and not track.skipped and track.quality_reason:
                group = self._quality_reason_group(track.quality_reason)
                count, example = quality_diagnostics.get(group, (0, track.quality_reason))
                quality_diagnostics[group] = (count + 1, example)
        compact_audio_items = agregado.uniforme and not failed and not skipped and agregado.total > 0
        videos_album = [track for track in result.tracks if track.item_kind == "vídeo"]
        marcar_videos = bool(videos_album) and kind in ("ÁLBUM", "MIX")

        # Motivo repetido agrega uma vez no diagnóstico; item fica
        # só título/índice, sem repetir a mesma frase por faixa.
        from collections import Counter

        motivos_falha = Counter(
            track.error or "falhou" for track in result.tracks if not track.success and not track.skipped
        )
        motivos_restantes = Counter(
            ", ".join(track.restantes) for track in result.tracks if track.skipped and track.restantes
        )
        itens: list[ui.ItemResumo] = []
        for track in result.tracks:
            # Índice pronto por item (o mesmo da árvore/barra): 1 disco
            # 01/03, multi 01.01, playlist 01/20, avulsa 03/12 ou 03.
            # O fallback posição/total só cobre resultado montado sem
            # índice (compatibilidade), nunca recalcula o multi-disco.
            indice = track.indice or (
                f"{track.item_index:02d}/{track.item_total:02d}"
                if track.item_index and track.item_total
                else ""
            )
            if track.skipped:
                if track.completadas and not track.restantes:
                    detalhe = f"completado {' + '.join(track.completadas)}"
                elif track.completadas:
                    detalhe = (
                        f"completado {' + '.join(track.completadas)}"
                        f" · ainda falta {', '.join(track.restantes)}"
                    )
                elif track.restantes:
                    detalhe = (
                        "já existente · incompleto"
                        if motivos_restantes[", ".join(track.restantes)] > 1
                        else f"já existente · incompleto: {', '.join(track.restantes)}"
                    )
                else:
                    detalhe = "já existente"
                if track.item_kind == "faixa":
                    detalhe += f" · {rotulo_qualidade_faixa(track)}"
                itens.append(
                    ui.ItemResumo(
                        (
                            f"[VIDEO] {track.title}"
                            if marcar_videos and track.item_kind == "vídeo"
                            else track.title
                        ),
                        status="pulada",
                        indice=indice,
                        detalhe=detalhe,
                    )
                )
            elif track.success:
                if track.item_kind == "vídeo":
                    delivered = f"{track.quality or '?'} / {track.file_format or '?'}"
                    itens.append(
                        ui.ItemResumo(
                            f"[VIDEO] {track.title}" if marcar_videos else track.title,
                            indice=indice,
                            detalhe=delivered,
                        )
                    )
                elif compact_audio_items:
                    # Qualidade uniforme vai na seção própria; item limpo.
                    itens.append(ui.ItemResumo(track.title, indice=indice))
                else:
                    entregue = rotulo_qualidade_faixa(track)
                    requested = (
                        track.requested_quality
                        if track.requested_quality is not None
                        else self.settings.quality
                    )
                    actual_rank = QUALITY_BY_NAME.get((track.quality or "").upper())
                    divergencia = (
                        (actual_rank is not None and actual_rank < requested)
                        or (requested >= 4 and track.bit_depth is not None and track.bit_depth < 24)
                        or bool(track.quality_reason)
                    )
                    # Alvo só com divergência real, e sem "até 192":
                    # é a qualidade pedida, nomeada como pedida.
                    detalhe = (
                        f"alvo {rotulo_pedido(requested)} → entregue {entregue}"
                        if divergencia
                        else f"entregue {entregue}"
                    )
                    itens.append(
                        ui.ItemResumo(
                            track.title,
                            indice=indice,
                            detalhe=detalhe,
                        )
                    )
            else:
                itens.append(
                    ui.ItemResumo(
                        (
                            f"[VIDEO] {track.title}"
                            if marcar_videos and track.item_kind == "vídeo"
                            else track.title
                        ),
                        status="falha",
                        indice=indice,
                        detalhe=(
                            "" if motivos_falha[track.error or "falhou"] > 1 else track.error or "falhou"
                        ),
                    )
                )

        # Árvore indentada do núcleo (#137): misto desce por
        # qualidade com contagem; uniforme é a linha única.
        qualidade = (
            agregado.linhas_arvore() if hasattr(agregado, "linhas_arvore") else agregado.linhas_resumo()
        )
        # Diagnóstico em frase única, sem repetir grupo + exemplo igual;
        # o ajuste automático entra na mesma frase.
        frases = []
        if lowered_tracks:
            frases.append(f"ajuste automático de qualidade em {len(lowered_tracks)} faixa(s)")
        for group, (count, example) in quality_diagnostics.items():
            frase = f"{count} {'faixa' if count == 1 else 'faixas'}: {group}"
            if example != group:
                frase += f" -- {example}"
            frases.append(frase)
        for motivo, count in motivos_falha.items():
            if count > 1:
                frases.append(f"{count} faixas: {motivo}")
        for motivo, count in motivos_restantes.items():
            if count > 1:
                frases.append(f"{count} existentes incompletas: {motivo}")
        diagnostico = "; ".join(frases)

        rotulo = {
            "ÁLBUM": "DO ÁLBUM",
            "PLAYLIST": "DA PLAYLIST",
            "MIX": "DO MIX",
            "PLAYLIST IMPORTADA": "DA PLAYLIST IMPORTADA",
            "VÍDEO": "DO VÍDEO",
            "FAIXA": "DA FAIXA",
            "LOTE": "DO LOTE",
        }.get(kind, f"DO {kind}")
        total_bytes = sum(track.size_bytes for track in result.tracks) or None
        so_videos = bool(result.tracks) and all(track.item_kind == "vídeo" for track in result.tracks)
        # Um resumo só por lançamento, mesmo álbum com vídeos
        # (desenho do qobuz): itens de faixa e vídeo juntos, com
        # [VIDEO] no título, qualidade real das faixas e contagem
        # total -- nunca dois RESUMO para o mesmo álbum.
        completadas_n = sum(1 for track in result.tracks if track.completadas)
        ja_completas_n = sum(
            1 for track in result.tracks if track.skipped and not track.completadas and not track.restantes
        )
        pares_resumo = (
            [("Completadas", str(completadas_n)), ("Já completas", str(ja_completas_n))]
            if completadas_n or any(track.restantes for track in result.tracks)
            else []
        )
        if result.incompletudes:
            pares_resumo.append(("Incompleto", ", ".join(result.incompletudes)))
        # Destino FINAL (pasta já corrigida pelo agregado real:
        # [FLAC 24/48], [ATMOS] só com Atmos sondado, misto lista as
        # distintas) -- o do cabeçalho era o provisório [FLAC].
        if result.folder:
            pares_resumo.append(("Destino", rotulo_destino(result.folder, self.settings.directory)))
        # Artista principal ao lado do nome do álbum/faixa/vídeo no
        # subtítulo do resumo (só o principal, como na pasta).
        artista_limpo = str(artista or "").strip()
        subtitulo = (
            f"{artista_limpo} — {title}"
            if artista_limpo and not title.casefold().startswith(artista_limpo.casefold())
            else title
        )
        ui.summary_downloads(
            rotulo,
            subtitulo,
            downloaded,
            total,
            existing=skipped,
            failed=failed + len(result.incompletudes),
            elapsed=elapsed,
            total_bytes=total_bytes,
            itens=itens,
            unidade_itens="vídeos" if so_videos else "itens" if videos_album else "faixas",
            qualidade=qualidade,
            diagnostico=diagnostico,
            pares=pares_resumo,
        )
        if self.settings.progress_json:
            emitir_progresso(
                "resumo",
                tipo=kind.lower(),
                titulo=title,
                baixadas=downloaded,
                total=total,
                ja_existentes=skipped,
                completadas=completadas_n,
                ja_completas=ja_completas_n,
                falhas=failed + len(result.incompletudes),
                incompletudes=list(result.incompletudes),
                bytes=total_bytes,
                tempo_s=round(elapsed, 3) if elapsed else None,
            )

    @staticmethod
    def _quality_reason_group(reason: str) -> str:
        lower = reason.lower()
        if lower.startswith("playback confirmou o limite do catálogo"):
            return "limite informado pelo catálogo confirmado pelo playback"
        if lower.startswith("stream protegido"):
            return "stream protegido no tier pedido; foi usado fallback"
        if lower.startswith("tier pedido indisponível para a conta"):
            return "tier pedido indisponível para a conta/plano; foi usado fallback"
        if lower.startswith("playback não entregou o tier solicitado"):
            return "playback devolveu qualidade abaixo da solicitada"
        if lower.startswith("dolby atmos indisponível"):
            return "Dolby Atmos indisponível; foi entregue estéreo"
        if lower.startswith("o manifesto respondeu"):
            return "qualidade real abaixo dos 24 bits do tier pedido"
        return reason

    def _motivo_pular_album(self, album: Album) -> str:
        """Motivo p/ pular o álbum pelos filtros de seleção, ou "".

        ``--albums-only``, ``--since``/``--before`` e ``--filter-label``
        conferidos no álbum inteiro (a listagem do artista já filtra
        antes, mas URL direta de álbum também respeita). Blacklist é
        por título de lançamento/faixa e mora em quem lista os itens.
        """
        st = self.settings
        if st.albums_only and selecao.albums_only_descarta(album):
            return "single/EP/VA (--albums-only)"
        if not selecao.album_no_intervalo(album, st):
            return (
                f"lançamento de {album.release_date} fora do intervalo "
                f"({st.since_date or '...'} a {st.before_date or '...'})"
            )
        if st.filter_label and not selecao.gravadora_casa(album.label, st.filter_label):
            return f"gravadora {album.label or '?'} fora do filtro ({st.filter_label})"
        return ""

    async def _faixas_do_album(self, album: Album) -> list:
        """Lista de faixas do álbum (cache por id); [] se a API falhar.

        É o dado que permite o ``TRACKTOTAL`` por disco e a numeração
        contínua fora do download de álbum (faixa avulsa, playlist,
        ``--playlist-as-albums``, ``--tag-only``): sem a lista completa
        o total por disco não se inventa.
        """
        faixas = self._album_tracks_cache.get(album.id)
        if faixas is not None:
            return faixas
        async with self._album_tracks_locks.setdefault(album.id, asyncio.Lock()):
            faixas = self._album_tracks_cache.get(album.id)
            if faixas is None:
                try:
                    faixas = await self.api.get_album_tracks(album.id)
                except Exception:
                    return []
                self._album_tracks_cache[album.id] = faixas
            return faixas

    async def _numero_continuo(self, track: Track, album: Album) -> Optional[int]:
        """Posição 1..N da faixa no álbum (``--continuous-track-numbers``).

        Só em multi-disco; sem a lista de faixas do álbum não dá para
        saber o deslocamento dos discos anteriores, então busca (com
        cache) em vez de inventar número. A posição é na ordem
        disco/faixa (a mesma do download de álbum e do retroativo),
        não na ordem crua que a API devolver.
        """
        if not self.settings.continuous_track_numbers:
            return None
        if album.number_of_volumes <= 1:
            return None
        faixas = await self._faixas_do_album(album)
        ordenadas = sorted(faixas, key=lambda t: (t.volume_number or 1, t.track_number or 0))
        for indice, item in enumerate(ordenadas, start=1):
            if item.id == track.id:
                return indice
        return None

    async def _numeracao_tag(
        self, track: Track, album: Album, faixas: Any = None
    ) -> tuple[Optional[int], Optional[int]]:
        """(número contínuo|None, ``TRACKTOTAL``) coerentes p/ as tags.

        Numeração contínua valendo de verdade (multi-disco + lista com
        a faixa): número 1..N e total do álbum. Senão: número por disco
        (None aqui = o ``track_number`` da faixa) e total POR DISCO
        (``metadata.total_do_disco``; busca a lista do álbum quando
        multi-disco e ela não veio de quem chama). Total desconhecido
        sai None: o ``build_tags`` omite/preserva em vez de gravar o
        total do álbum como se fosse o do disco.
        """
        numero = await self._numero_continuo(track, album)
        if numero is not None:
            total = album.number_of_tracks or len(faixas or self._album_tracks_cache.get(album.id) or [])
            return numero, total or None
        if faixas is None and album.number_of_volumes > 1:
            faixas = await self._faixas_do_album(album)
        return None, metadata.total_do_disco(track, album, faixas)

    @staticmethod
    def _videos_unicos(videos: list[Video]) -> tuple[list[Video], dict[str, int]]:
        """Vídeos sem repetição de ID + posição de cada ID na lista única.

        Um job por ID: clipe repetido (playlist/álbum) disputaria os
        mesmos temporários e o mesmo arquivo final em paralelo.
        """
        unicos: list[Video] = []
        posicao: dict[str, int] = {}
        for video in videos:
            if str(video.id) not in posicao:
                posicao[str(video.id)] = len(unicos)
                unicos.append(video)
        return unicos, posicao

    @staticmethod
    def _replicar_resultados_videos(
        videos: list[Video], feitos: list[TrackResult], posicao: dict[str, int]
    ) -> list[TrackResult]:
        """Resultado por posição original, reaproveitando o job único.

        A repetição é cópia própria (índice da posição) e, em sucesso,
        conta como já existente: baixado foi uma vez só.
        """
        resultados: list[TrackResult] = []
        vistos: set[str] = set()
        for video in videos:
            feito = feitos[posicao[str(video.id)]]
            if str(video.id) in vistos:
                feito = copy.copy(feito)
                if feito.success:
                    feito.skipped = True
                    feito.size_bytes = 0
                    feito.elapsed = 0.0
            vistos.add(str(video.id))
            resultados.append(feito)
        for index, item in enumerate(resultados, start=1):
            item.item_kind, item.item_index, item.item_total = "vídeo", index, len(videos)
            item.indice = ui.format_index(index, len(videos))
        return resultados

    async def _download_album_so_videos(
        self,
        album: Album,
        videos: list[Video],
        result: AlbumResult,
        *,
        faixas: list[Track],
        suppress_header: bool = False,
        suppress_summary: bool = False,
        video_preflight_error: str = "",
    ) -> AlbumResult:
        """``--so-videos`` de álbum: só os clipes, na raiz de vídeo.

        Fluxo próprio de propósito: a pasta de áudio não é preparada,
        renomeada nem regravada (sem sentinela/tracklist/report/cover
        nela) e o álbum não entra no banco de completos -- um álbum
        parcial continua parcial, com as pendências p/ o `retry`, e um
        download normal depois baixa as músicas normalmente.
        """
        video_dir = self.album_video_folder(album)
        result.folder = video_dir
        unicos, posicao = self._videos_unicos(videos)
        mode = self._configure_mode(len(unicos))
        events.lancamento_iniciado(
            video_dir,
            "album",
            titulo_exibicao_de(album),
            album.album_artist,
            album.id,
            len(videos),
        )
        if not suppress_header:
            base_videos = os.path.dirname(os.path.abspath(os.path.expanduser(self.settings.directory)))
            header_rows = [
                ("Título", titulo_exibicao_de(album)),
                ("Artista", album.album_artist),
                ("Tipo", rotulo_tipo_lancamento(album.release_type)),
                ("Ano", str(album.year) if album.release_date else ""),
                ("Gravadora", album.label),
                ("Faixas", "0 · ignoradas (--so-videos)"),
            ]
            if videos:
                header_rows.append(("Vídeos", f"{len(videos)} · fora da numeração das faixas"))
            header_rows += [
                ("Duração", ui.format_clock(album.duration or sum(v.duration or 0 for v in videos))),
                ("Qualidade de vídeo", self.settings.video_quality),
                ("Modo", mode),
                ("Destino", rotulo_destino(video_dir, base_videos)),
            ]
            cabecalho_download("ÁLBUM", header_rows)
        if not videos:
            ui.warn("Álbum sem vídeos disponíveis (--so-videos).")
            _emitir_concluido(
                result,
                pasta=video_dir,
                tipo="album",
                tipo_lancamento=album.release_type,
                titulo=titulo_exibicao_de(album),
                artista=album.album_artist,
                item_id=album.id,
                url=_url_tidal("album", album.id, album.url),
                completo=False,
            )
            return result
        # Capa do álbum buscada 1x e reutilizada nos vídeos (tags);
        # a largada espera o finalizador com prazo (capa primeiro,
        # linha única antes dos vídeos). cover.jpg solto, quando
        # pedido, vai p/ a pasta de vídeos -- nunca p/ a de áudio
        # (existente/personalizado fica, regra única).
        cover = None
        capa_tarefa: Optional[asyncio.Task] = None
        capa_finalizador: Optional[asyncio.Task] = None
        if not video_preflight_error:
            capa_tarefa = asyncio.ensure_future(
                self._capa_com_origem(album, self.settings.embedded_art_size, faixas=faixas)
            )
            capa_finalizador = asyncio.ensure_future(
                self._finalizar_capa(
                    capa_tarefa,
                    album,
                    pasta_cover=video_dir,
                )
            )
        jobs = []
        itens_registro = []
        for video in unicos:
            indice_video = ui.format_index(posicao[str(video.id)] + 1, len(videos))
            itens_registro.append(
                {
                    "numero": indice_video,
                    "id": video.id,
                    "titulo": titulo_exibicao_de(video),
                    "posicao_geral": indice_video,
                    "tipo_item": "video",
                }
            )
            if video_preflight_error:
                erro = (
                    f"Destino de vídeo indisponível para {titulo_exibicao_de(video)}: {video_preflight_error}"
                )
                ui.error(f"{erro} O vídeo não foi gravado.")
                jobs.append(
                    partial(
                        self._video_sem_destino,
                        video,
                        video_dir,
                        erro,
                        indice=indice_video,
                        posicao_geral=indice_video,
                        lancamento=("album", album.id),
                    )
                )
            else:
                jobs.append(
                    partial(
                        self._download_video_one,
                        video,
                        video_dir,
                        album=album,
                        cover=cover,
                        label=titulo_exibicao_de(video),
                        indice=indice_video,
                        posicao_geral=indice_video,
                        capa_tarefa=capa_tarefa,
                    )
                )
        events.registrar_itens(video_dir, "album", album.id, itens_registro)
        inicio = time.monotonic()
        try:
            with progress.sigint_guard():
                await self._aguardar_capa_antes_audio(capa_finalizador, album)
                feitos = await self._rodar_jobs(jobs, _executar_job)
        except BaseException:
            progress.abort_event.set()
            pendentes = [
                tarefa
                for tarefa in (capa_finalizador, capa_tarefa)
                if tarefa is not None and not tarefa.done()
            ]
            for tarefa in pendentes:
                tarefa.cancel()
            if pendentes:
                await asyncio.gather(*pendentes, return_exceptions=True)
            if not video_preflight_error:
                # Varredura da pasta de vídeos fora do laço.
                await executores.rodar("pos", _limpar_temporarios, [self._video_root()], TMP_PREFIX)
            raise
        if capa_finalizador is not None:
            with contextlib.suppress(Exception):
                await capa_finalizador
        result.tracks = self._replicar_resultados_videos(videos, feitos, posicao)
        ok = bool(result.tracks) and result.failed == 0
        if not suppress_summary:
            self._print_summary(
                "ÁLBUM",
                titulo_exibicao_de(album),
                result,
                elapsed=time.monotonic() - inicio,
                artista=album.artista_principal_pasta,
            )
        if not ok and not suppress_summary:
            ui.warn(
                f"{result.failed} vídeo(s) falharam. Rode o mesmo comando de novo para retomar só os vídeos."
            )
        _emitir_concluido(
            result,
            pasta=video_dir,
            tipo="album",
            tipo_lancamento=album.release_type,
            titulo=titulo_exibicao_de(album),
            artista=album.album_artist,
            item_id=album.id,
            url=_url_tidal("album", album.id, album.url),
            completo=ok,
        )
        return result

    async def _download_album(
        self,
        album_id: Any,
        *,
        only_track_ids: Optional[set[str]] = None,
        force_album_dir: Optional[str] = None,
        suppress_header: bool = False,
        suppress_summary: bool = False,
        prefetched_items: Optional[tuple] = None,
        video_preflight_error: str = "",
    ) -> AlbumResult:
        """Baixa um álbum inteiro -- ou, no `retry`, só as faixas pedidas.

        Os parâmetros do `retry` espelham os atributos homônimos do
        downloader do qobuz-dl-ultra (`force_album_dir`, `only_track_ids`,
        `suppress_album_summary` + o `suppress_header` da chamada): grava na
        pasta que já existe (não na recalculada pelo folder_format), mexe só
        nas faixas de `only_track_ids`, não consulta o banco de "já baixado"
        (o álbum consta lá justamente por ter sido baixado antes) e deixa
        cabeçalho/resumo para quem chamou (`retry_missing`).

        Persistência das falhas: a sentinela (`.streamrip.json`) é gravada
        também quando o álbum fica parcial -- com o `success` REAL de cada
        faixa e o `error` de quem falhou -- e já antes de baixar (tudo
        pendente), para um Ctrl+C/morte do processo não apagar o rastro.
        É dela que o comando `retry` descobre o que falta, como o qobuz
        descobre pelo `.report.json`. O banco de dedup continua só para
        álbum completo: parcial não entra, senão o `dl` pularia o resto.
        """
        album, tracks, videos = prefetched_items or await self.api.get_album_with_items(album_id)
        self._album_cache[album.id] = album
        result = AlbumResult(album.id, titulo_exibicao_de(album), album.album_artist)
        album_quality = effective_quality(album, self.settings.quality)
        album_atmos = is_dolby_atmos(
            album.audio_quality, album.audio_modes, album.media_metadata_tags
        ) or any(
            is_dolby_atmos(track.audio_quality, track.audio_modes, track.media_metadata_tags)
            for track in tracks
        )
        retry_mode = only_track_ids is not None
        so_videos = bool(getattr(self.settings, "so_videos", False)) and not retry_mode
        if so_videos:
            # Nem calcular a pasta de áudio: caminho de música longo
            # demais (limite do Windows) não pode bloquear os clipes
            # com a pasta de vídeo válida. Filtro/blacklist abaixo já
            # reportam o destino de vídeo.
            final_dir = self.album_video_folder(album)
        else:
            # Pasta provisória só com formato estimado; se o álbum já
            # existe corrigido/parcial no disco, é lá que ele mora
            # (retomada não duplica pasta). No retry, force_album_dir é a
            # pasta existente -- mas a correção final vale também p/ ele.
            pasta_provisoria = self.album_folder(album)
            final_dir = force_album_dir or (
                self._pasta_album_existente(album, pasta_provisoria) or pasta_provisoria
            )
            # Sem marcador [INCOMPLETE]/[IN PROGRESS]: _prepare_workdir
            # recoloca o marcador de trabalho a partir do nome limpo.
            pai_final, folha_final = os.path.split(final_dir.rstrip("/\\"))
            final_dir = os.path.join(pai_final, _sem_marcador_pasta(folha_final))
        result.folder = final_dir
        # Posição 1..N de cada faixa (numeração contínua), calculada
        # antes de qualquer filtro p/ faixa pulada não renumerar o álbum.
        posicoes = {
            track.id: indice
            for indice, track in enumerate(
                sorted(tracks, key=lambda t: (t.volume_number, t.track_number)),
                start=1,
            )
        }
        # Lista completa do álbum e total anunciado, ANTES da blacklist:
        # índice [01/03], TRACKTOTAL por disco e numeração contínua são
        # do álbum, não da lista filtrada (faixa filtrada não renumera
        # nem encolhe o total das outras).
        faixas_album = list(tracks)
        total_album = album.number_of_tracks or len(faixas_album)
        if not retry_mode:
            # Filtros de seleção (--albums-only/--since/--before/
            # --filter-label/blacklist do título): pular sem baixar e
            # sem contar como falha, igual ao qobuz. O retry ignora:
            # quem pede a faixa pelo id já decidiu.
            motivo = self._motivo_pular_album(album)
            if not motivo and selecao.na_blacklist(album.title, album.version, self._blacklist):
                motivo = "título na blacklist"
            if motivo:
                ui.skip(f"Pulando: {album.album_artist} - {titulo_exibicao_de(album)} ({motivo})")
                result.skipped = True
                total = len(tracks) + len(videos) or album.number_of_tracks
                _emitir_concluido(
                    result,
                    pasta=final_dir,
                    tipo="album",
                    tipo_lancamento=album.release_type,
                    titulo=titulo_exibicao_de(album),
                    artista=album.album_artist,
                    item_id=album.id,
                    url=_url_tidal("album", album.id, album.url),
                    completo=True,
                    resumo={
                        "total": total,
                        "concluidas": total,
                        "puladas": total,
                        # Descarte por filtro não é arquivo pronto: quem
                        # classifica parcial (fila/Atalho) desconta daqui.
                        "descartadas": total,
                        "falhas": 0,
                        "pendentes": 0,
                    },
                )
                return result
            if self._blacklist:
                # Faixa/vídeo na blacklist sai da lista (e da sentinela):
                # não é falha nem pendência. A posição original fica
                # guardada p/ a numeração contínua não renumerar o álbum.
                mantidas = []
                for track in tracks:
                    if selecao.na_blacklist(track.title, track.version, self._blacklist):
                        ui.skip(f"Blacklist: pulando {titulo_exibicao_de(track)}")
                    else:
                        mantidas.append(track)
                tracks = mantidas
                videos = [v for v in videos if not selecao.na_blacklist(v.title, v.version, self._blacklist)]
        if so_videos:
            # --so-videos tem fluxo próprio, só na raiz de vídeo: nada
            # aqui pode preparar/renomear/gravar na pasta de áudio --
            # num álbum parcial isso apagava a sentinela com as
            # pendências e o `retry` não achava mais as faixas.
            return await self._download_album_so_videos(
                album,
                videos,
                result,
                faixas=tracks,
                suppress_header=suppress_header,
                suppress_summary=suppress_summary,
                video_preflight_error=video_preflight_error,
            )
        sem_videos = bool(getattr(self.settings, "sem_videos", False)) and not retry_mode
        videos_ignorados = len(videos) if (sem_videos or retry_mode) else 0
        if sem_videos:
            # --sem-videos: os vídeos são ignorados de verdade (nem
            # sentinela/report os contam); o álbum de músicas entra no
            # banco normalmente, como num download sem vídeos.
            videos = []
        if (
            self.db_path
            and not retry_mode
            and not so_videos
            and not getattr(self.settings, "force_download", False)
        ):
            prev = await dbm.a_is_downloaded(self.db_path, album.id, "album", album_quality)
            if prev is not None and not os.path.isdir(prev):
                # Pasta do banco sumiu: fluxo normal baixa de novo.
                prev = None
            if (
                prev is not None
                and os.path.isdir(prev)
                and self._album_tem_upgrade(album, tracks, prev, album_quality)
            ):
                # Banco diz pronto na qualidade pedida, mas o arquivo
                # real está abaixo dela e do catálogo (entrega menor
                # numa rodada antiga): segue p/ o upgrade por faixa.
                prev = None
            if prev is not None:
                # Álbum já no disco: só o canvas que falta entra (opt-in
                # ligado depois, ou falha da rodada anterior), sem
                # baixar nem retaguear o áudio.
                pasta_prev = prev if prev and os.path.isdir(prev) else final_dir
                desfechos: list[tuple[Track, str, list[str], list[str]]] = []
                prova_album = False
                if os.path.isdir(pasta_prev):
                    payload_prev = sentinel.read_sentinel(pasta_prev)
                    prova_album = bool(
                        payload_prev
                        and payload_prev.get("source") == "tidal"
                        and str(payload_prev.get("album_id") or "") in ("", str(album.id))
                    ) or _sem_marcador_pasta(os.path.basename(pasta_prev)) == os.path.basename(
                        self.album_folder(album)
                    )
                    result.folder = pasta_prev
                    await self._completar_cover_sol_existente(pasta_prev, album)
                    await self._salvar_canvas(pasta_prev, album)
                    # Existente no banco não prova completude: capa/
                    # letra/tags/COMMENT que faltam entram agora, sem
                    # rebaixar; arquivo sumido não conta como pronto.
                    desfechos = await self._completar_existentes_album(album, tracks, pasta_prev)
                    # Arquivo sumido só é falha quando a pasta prova
                    # ser a do álbum (sentinela com o ID ou nome
                    # esperado): registro apontando p/ pasta qualquer
                    # é o dedup deliberado do banco (baixado e movido/
                    # apagado pelo dono), que continua pulando.
                    if any(rest == ["sem arquivo"] for _t, _c, _comp, rest in desfechos):
                        if not prova_album:
                            desfechos = [
                                (t, c, comp, rest)
                                for t, c, comp, rest in desfechos
                                if rest != ["sem arquivo"]
                            ]
                ui.skip(
                    f"Pulando: {album.album_artist} - {titulo_exibicao_de(album)} (já existe: {prev or 'sem caminho'})"
                )
                for linha in self._linhas_completude(album, len(tracks), desfechos):
                    ui.detail(f"└─ Estado  {linha}")
                # Resultado por faixa honesto: já completa, completada
                # nesta rodada ou incompleta (qualquer restante).
                por_id = {str(track.id): (caminho, comp, rest) for track, caminho, comp, rest in desfechos}
                multi_prev = album.number_of_volumes > 1
                result.tracks = []
                for track in tracks:
                    caminho, comp, rest = por_id.get(str(track.id), ("", [], []))
                    if not caminho and str(track.id) not in por_id:
                        base_prev = self.track_basename(track, album, multi_disc=multi_prev)
                        caminho = (
                            self._existing(
                                self._pasta_faixa(pasta_prev, track, multi_prev),
                                base_prev,
                                track.id,
                                getattr(track, "isrc", None),
                            )
                            or ""
                        )
                    faixa_resultado = TrackResult(
                        track.id,
                        titulo_exibicao_de(track),
                        success=True,
                        skipped=True,
                        path=caminho,
                        indice=indice_da_faixa(track, album, len(tracks)),
                        disc=track.volume_number or 1,
                        number=str(track.track_number or "").zfill(2) if track.track_number else "",
                    )
                    if caminho:
                        garantir_qualidade(faixa_resultado)
                    _aplicar_desfecho_existente(faixa_resultado, comp, rest)
                    result.tracks.append(faixa_resultado)
                if prova_album and os.path.isdir(pasta_prev):
                    # Booklet/cover.jpg também entram na auditoria:
                    # completa o que dá e só então prova o álbum.
                    await executores.rodar(
                        "pos",
                        self._completar_booklet_existente,
                        album,
                        tracks,
                        pasta_prev,
                        agregado_resultado(result),
                    )
                    result.incompletudes = await executores.rodar(
                        "scan", self._incompletudes_album, album, pasta_prev
                    )
                    if result.incompletudes:
                        ui.detail(f"└─ Estado  álbum incompleto: {', '.join(result.incompletudes)}")
                falhas = result.failed + len(result.incompletudes)
                if falhas and os.path.isdir(pasta_prev):
                    # Qualquer item não completou: a pasta volta a
                    # dizer [INCOMPLETE] e a sentinela marca a falha,
                    # p/ o retry refazer só a complementação/arquivo.
                    pai_prev, folha_prev = os.path.split(pasta_prev.rstrip("/\\"))
                    destino_incompleto = os.path.join(
                        pai_prev, MARK_INCOMPLETE + _sem_marcador_pasta(folha_prev)
                    )
                    efetivo = self._renomear_pasta_efetivo(pasta_prev, destino_incompleto)
                    if os.path.abspath(efetivo) != os.path.abspath(pasta_prev):
                        for faixa_resultado in result.tracks:
                            if faixa_resultado.path.startswith(pasta_prev):
                                faixa_resultado.path = efetivo + faixa_resultado.path[len(pasta_prev) :]
                        pasta_prev = efetivo
                        result.folder = pasta_prev
                    await self._write_album_sentinel(album, result.tracks, pasta_prev, result.incompletudes)
                    ui.warn(
                        f"{falhas} item(ns) incompleto(s): pasta marcada como [INCOMPLETE]. "
                        "Rode o mesmo comando de novo para retomar, ou `tidal-dl retry` "
                        "para repetir só as pendentes."
                    )
                if not falhas and prova_album and os.path.isdir(pasta_prev):
                    pai_prev, folha_prev = os.path.split(pasta_prev.rstrip("/\\"))
                    if _marcador_pasta(folha_prev):
                        destino_limpo = os.path.join(pai_prev, _sem_marcador_pasta(folha_prev))
                        efetivo = self._renomear_pasta_efetivo(pasta_prev, destino_limpo)
                        if os.path.abspath(efetivo) != os.path.abspath(pasta_prev):
                            for faixa_resultado in result.tracks:
                                if faixa_resultado.path.startswith(pasta_prev):
                                    faixa_resultado.path = efetivo + faixa_resultado.path[len(pasta_prev) :]
                            pasta_prev = efetivo
                            result.folder = pasta_prev
                    await self._write_album_sentinel(album, result.tracks, pasta_prev)
                result.skipped = not falhas
                total = len(tracks) + len(videos) or album.number_of_tracks
                completadas_n = sum(1 for t in result.tracks if t.completadas)
                ja_completas_n = sum(
                    1 for t in result.tracks if t.skipped and not t.completadas and not t.restantes
                ) + len(videos)
                _emitir_concluido(
                    result,
                    pasta=result.folder,
                    tipo="album",
                    tipo_lancamento=album.release_type,
                    titulo=titulo_exibicao_de(album),
                    artista=album.album_artist,
                    item_id=album.id,
                    url=_url_tidal("album", album.id, album.url),
                    completo=not falhas,
                    resumo={
                        "total": total,
                        "concluidas": total - falhas,
                        "puladas": ja_completas_n + completadas_n,
                        "completadas": completadas_n,
                        "ja_completas": ja_completas_n,
                        "falhas": falhas,
                        "pendentes": len(result.incompletudes),
                        "incompletudes": list(result.incompletudes),
                    },
                )
                return result

        # Itens do álbum na ordem da sentinela (faixas, depois vídeos) e o
        # que a sentinela anterior já sabia deles (retomada/retry), cada
        # um com número da faixa, índice de exibição pronto e disco --
        # é o que alimenta resumo (índice), sentinela (number+disc) e o
        # rótulo do `retry` ("01.01. Giorgio (baixada)" no multi).
        itens: list[tuple[str, Any, str, str, int]] = [
            (
                "faixa",
                track,
                str(track.track_number or posicoes.get(track.id) or index).zfill(2),
                indice_da_faixa(
                    track,
                    album,
                    total_album,
                    fallback=posicoes.get(track.id),
                ),
                track.volume_number or 1,
            )
            for index, track in enumerate(tracks, start=1)
        ] + [
            (
                "vídeo",
                video,
                str(index).zfill(2),
                ui.format_index(index, len(videos)),
                0,
            )
            for index, video in enumerate(videos, start=1)
        ]
        anteriores = await executores.rodar("pos", self._sentinel_tracks, final_dir, album.id)

        def selecionado(kind: str, item: Any) -> bool:
            return only_track_ids is None or str(item.id) in only_track_ids

        multi = album.number_of_volumes > 1
        total_items = sum(1 for kind, item, *_resto in itens if selecionado(kind, item))
        mode = self._configure_mode(total_items)

        events.lancamento_iniciado(
            final_dir,
            "album",
            titulo_exibicao_de(album),
            album.album_artist,
            album.id,
            total_items,
        )
        # Pasta de trabalho ANTES do cabeçalho: no a-Shell o álbum
        # mostrava o cabeçalho e morria num "[Errno 1] Operation not
        # permitted" pelado ao criar a pasta (directory ~/... na raiz do
        # container). Agora a pré-verificação de espaço (best-effort:
        # disk_usage que falha vira aviso, não morte) e a criação da
        # pasta acontecem primeiro -- e, se a pasta não der, o erro
        # nomeia o caminho e a chave, sem cabeçalho órfão na tela.
        work = ""
        if tracks or videos:
            if self.settings.check_storage and not retry_mode:
                # --check-storage: estimativa conservadora antes de
                # começar; não caber pula o álbum com erro (não é falha
                # de faixa); não conseguir medir só avisa e segue.
                from tidal_dl.downloads import armazenamento

                estimativa = armazenamento.estimativa_album(tracks, album_quality)
                if estimativa:
                    try:
                        medicao = armazenamento.ensure_free_space(self.settings.directory, estimativa)
                    except armazenamento.InsufficientStorageError as exc:
                        ui.error(str(exc))
                        _emitir_concluido(
                            result,
                            pasta=final_dir,
                            tipo="album",
                            tipo_lancamento=album.release_type,
                            titulo=titulo_exibicao_de(album),
                            artista=album.album_artist,
                            item_id=album.id,
                            url=_url_tidal("album", album.id, album.url),
                            completo=False,
                        )
                        return result
                    if medicao.erro:
                        ui.warn(
                            f"Espaço livre não verificado: {self.settings.directory} ({medicao.erro}) · seguindo (--no-check-storage cala)"
                        )
            try:
                work = await executores.rodar("pos", self._prepare_workdir, final_dir, album.id)
            except OSError as exc:
                ui.error(
                    f"Pasta do álbum não criada: {final_dir} ({exc}) · directory {self.settings.directory} · a-Shell: ~/Documents"
                )
                _emitir_concluido(
                    result,
                    pasta=final_dir,
                    tipo="album",
                    tipo_lancamento=album.release_type,
                    titulo=titulo_exibicao_de(album),
                    artista=album.album_artist,
                    item_id=album.id,
                    url=_url_tidal("album", album.id, album.url),
                    completo=False,
                )
                return result

        # Cabeçalho pré-download: qualidade PEDIDA nomeada como pedida
        # (sem 192); a real entregue sai na árvore/resumo/tags, sem
        # rótulo de teto do catálogo. Álbum não sonda o playback de
        # todas as faixas; Atmos do
        # catálogo é disponibilidade por faixa, não rótulo do álbum
        # inteiro (1 faixa Atmos não rotula as outras).
        video_dir = self.album_video_folder(album)
        if not suppress_header:
            # Cabeçalho completo do qobuz: tipo/gravadora/duração/destino
            # e discos na linha de faixas. Sem gênero: o modelo não o
            # captura (não inventar campo de API).
            faixas_label = (
                "0 · ignoradas (--so-videos)" if so_videos else str(len(tracks) or album.number_of_tracks)
            )
            if album.number_of_volumes > 1:
                faixas_label += f" · {album.number_of_volumes} discos"
            duracao_album = album.duration or sum(t.duration or 0 for t in tracks)
            header_rows = [
                ("Título", titulo_exibicao_de(album)),
                ("Artista", album.album_artist),
                ("Tipo", rotulo_tipo_lancamento(album.release_type)),
                ("Ano", str(album.year) if album.release_date else ""),
                ("Gravadora", album.label),
                ("Faixas", faixas_label),
            ]
            divisao = _resumo_conteudo_por_disco(tracks, videos, album.number_of_volumes)
            if divisao:
                header_rows.append(("Conteúdo por CD", divisao))
            if videos:
                base_videos = os.path.dirname(os.path.abspath(os.path.expanduser(self.settings.directory)))
                destino_videos = rotulo_destino(video_dir, base_videos)
                header_rows.append(("Vídeos", f"{len(videos)} · fora da numeração das faixas"))
                header_rows.append(("Pasta dos vídeos", destino_videos))
            elif videos_ignorados:
                header_rows.append(("Vídeos", f"{videos_ignorados} · ignorados (--sem-videos)"))
            header_rows.append(("Duração", ui.format_clock(duracao_album)))
            header_rows.append(("Qualidade pedida", rotulo_pedido(album_quality)))
            if album_atmos:
                header_rows.append(("Atmos", "disponível no catálogo (por faixa)"))
            header_rows += [
                ("Modo", mode),
                ("Destino", rotulo_destino(final_dir, self.settings.directory)),
            ]
            cabecalho_download("ÁLBUM", header_rows)

        if not tracks and not videos:
            ui.warn(
                "Álbum sem vídeos disponíveis (--so-videos)."
                if so_videos
                else "Álbum sem faixas disponíveis."
            )
            _emitir_concluido(
                result,
                pasta=final_dir,
                tipo="album",
                tipo_lancamento=album.release_type,
                titulo=titulo_exibicao_de(album),
                artista=album.album_artist,
                item_id=album.id,
                url=_url_tidal("album", album.id, album.url),
                completo=False,
            )
            return result
        # Sentinela "tudo pendente" antes de baixar: se o processo morrer no
        # meio, a pasta [INCOMPLETE] continua dizendo o que falta (o `retry`
        # acha); no fim ela é regravada com o resultado real de cada faixa.
        desfechos_retry: list[tuple[Track, str, list[str], list[str]]] = []
        try:
            await self._write_album_sentinel(
                album,
                self._merged_results(itens, {}, anteriores, selecionado, work),
                work,
            )
            if retry_mode and work:
                # Retry completa também quem já estava incompleto
                # (capa/letra/tags), sem rebaixar: só a pendente baixa
                # áudio. Dentro do trecho protegido: Ctrl+C aqui
                # restaura [INCOMPLETE] e o retry acha de novo.
                nao_selecionadas = [t for t in tracks if not selecionado("faixa", t)]
                if nao_selecionadas:
                    desfechos_retry = await self._completar_existentes_album(album, nao_selecionadas, work)
                    for linha in self._linhas_completude(album, len(tracks), desfechos_retry):
                        ui.detail(f"└─ Estado  {linha}")
            # Arquivos auxiliares iguais aos do qobuz (lote 4): Tracklist.txt
            # e .report.json nascem na pasta de trabalho e acompanham o rename
            # p/ a pasta final/[INCOMPLETE]; o report.html sai a cada atualização.
            # O booklet nasce aqui, mas só é ANUNCIADO depois da informação
            # da capa e antes do áudio (capa acima do booklet).
            booklet_gerado = self._gerar_tracklist(album, tracks, work)
            try:
                await postprocess.init_report(
                    work,
                    tipo="album",
                    titulo=titulo_exibicao_de(album),
                    artista=album.album_artist,
                    tipo_lancamento=album.release_type,
                    item_id=str(album.id),
                    extra={
                        "rotulo": album.label or "",
                        "genero": "",
                        "upc": album.upc or "",
                        "url": _url_tidal("album", album.id, album.url),
                    },
                    # Sem estimativa pré-download: a qualidade do report
                    # nasce vazia e é preenchida no fim com o agregado
                    # real (postprocess.atualizar_qualidade_report).
                    qualidade={},
                    faixas_previstas=[
                        {
                            # Disco embutido no multi ("01.01"): report sem
                            # intercalar 01, 01, 02, 02 (numero_do_report).
                            "numero": numero_do_report(track, album, fallback=indice),
                            "id": track.id,
                            "titulo": titulo_exibicao_de(track),
                            "artista": track.artist_names,
                            "artista_album": album.album_artist,
                            "tipo_lancamento": album.release_type,
                            "isrc": track.isrc or "",
                            "compositor": "",
                        }
                        for indice, track in enumerate(tracks, start=1)
                    ],
                )
            except Exception:
                logger.debug("Falha ao iniciar o relatório", exc_info=True)
            # Pré-checagem já-existe ANTES de buscar capa/gênero: álbum
            # inteiro no disco (sem vídeo novo e sem cover.jpg faltando)
            # não paga busca Apple/v2 à toa. Com --verify-download o
            # existente pode ser rebaixado, então a capa continua buscada.
            selecionadas = [t for t in tracks if selecionado("faixa", t)]
            videos_selecionados = [v for v in videos if selecionado("vídeo", v)]
            tudo_existe = await executores.rodar(
                "scan",
                lambda: (
                    bool(selecionadas)
                    and all(
                        self._existing(
                            self._pasta_faixa(work, t, multi),
                            self.track_basename(t, album, multi_disc=multi),
                            t.id,
                            getattr(t, "isrc", None),
                        )
                        for t in selecionadas
                    )
                ),
            )
            cover_existe = (
                await executores.rodar("scan", os.path.exists, os.path.join(work, "cover.jpg"))
                if self.settings.save_cover_file
                else True
            )
        except BaseException:
            await self._finalizar_interrupcao_album(work, album, final_dir, video_preflight_error)
            raise
        precisa_capa = (
            not tudo_existe
            or bool(videos_selecionados)
            or self.settings.verify_after_download
            or (self.settings.save_cover_file and not cover_existe)
        )

        # Capa e gênero do álbum são buscados 1x, em tarefas lançadas
        # antes dos jobs e reaproveitadas por todas as faixas/vídeos.
        # Capa primeiro: a largada do áudio espera o finalizador da
        # capa (com prazo nomeado; gênero/letra seguem em paralelo),
        # p/ a informação da capa sair antes do primeiro byte.
        async def genero_album() -> None:
            if tracks and not getattr(self.settings, "no_genre_tag", False):
                # V1 do modelo tem prioridade; a relação v2 completa o que falta.
                with contextlib.suppress(Exception):
                    await self._genero_vigiado(
                        self._genre_lookup.fill_tidal(None, album, faixas=tracks), album.title
                    )

        cover, cover_source = None, COVER_SOURCE_TIDAL
        capa_tarefa: Optional[asyncio.Task] = None
        genero_tarefa: Optional[asyncio.Task] = None
        capa_finalizador: Optional[asyncio.Task] = None
        if precisa_capa:
            capa_tarefa = asyncio.ensure_future(
                self._capa_com_origem(album, self.settings.embedded_art_size, faixas=tracks)
            )
            genero_tarefa = asyncio.ensure_future(genero_album())
            capa_finalizador = asyncio.ensure_future(
                self._finalizar_capa(
                    capa_tarefa,
                    album,
                    pasta_cover=work,
                )
            )
        # Jobs como partial (descritor), não coroutine: o pool só
        # chama na vez do item, com backpressure (ver _executar_job).
        jobs = []
        job_keys: list[tuple[str, str]] = []
        itens_registro: list[dict[str, Any]] = []
        # TRACKTOTAL é por disco (igual ao qobuz), contado na lista
        # completa do álbum (antes da blacklist); com
        # continuous_track_numbers o TRACKNUMBER segue 1..N no álbum
        # todo (posição original, faixa filtrada não renumera) e o
        # total vira o do álbum. DISCNUMBER/DISCTOTAL não mudam.
        continua = bool(getattr(self.settings, "continuous_track_numbers", False))
        # Numeração geral do banner (Atalho): álbum misto e retry
        # contam áudio+vídeo selecionados numa sequência só
        # (`[26/27]`), com o denominador do anel. O índice do
        # terminal/resumo não muda (faixa `[22/22]`, vídeo `[04/05]`
        # fora da numeração das faixas). Álbum só-áudio/só-vídeo fora
        # do retry mantém a numeração de sempre no banner.
        audio_selecionadas = sum(1 for track in tracks if selecionado("faixa", track))
        total_videos_selecionados = sum(1 for video in videos if selecionado("vídeo", video))
        numeracao_geral = retry_mode or bool(audio_selecionadas and total_videos_selecionados)
        posicao_atual = 0

        def _posicao_geral() -> str:
            nonlocal posicao_atual
            posicao_atual += 1
            return f"{posicao_atual}/{total_items}" if numeracao_geral else ""

        for _index, track in enumerate(tracks, start=1):
            if not selecionado("faixa", track):
                continue
            posicao_geral = _posicao_geral()
            indice_faixa = indice_da_faixa(
                track,
                album,
                total_album,
                fallback=posicoes.get(track.id),
            )
            itens_registro.append(
                {
                    "numero": indice_faixa,
                    "id": track.id,
                    "titulo": titulo_exibicao_de(track),
                    "posicao_geral": posicao_geral,
                    "tipo_item": "faixa",
                }
            )
            base = self.track_basename(track, album, multi_disc=multi)
            sub = self._pasta_faixa(work, track, multi)
            jobs.append(
                partial(
                    self._download_one_com_report,
                    track,
                    album,
                    sub,
                    base,
                    cover=cover,
                    total_tracks=total_album,
                    numero_tag=posicoes.get(track.id) if continua else None,
                    total_tag=(
                        total_album if continua else metadata.total_do_disco(track, album, faixas_album)
                    ),
                    label=titulo_exibicao_de(track),
                    requested_quality=album_quality,
                    # Um índice só, igual ao qobuz: [01/03] 1 disco,
                    # [01.01] multi-disco (árvore, barra e resumo).
                    indice=indice_faixa,
                    titulo=titulo_exibicao_de(track),
                    cover_source=cover_source,
                    mostrar_capa=False,
                    numero_continuo=(
                        posicoes.get(track.id) if multi and self.settings.continuous_track_numbers else None
                    ),
                    report_pasta=work,
                    numero=numero_do_report(track, album, fallback=posicoes.get(track.id)),
                    posicao_geral=posicao_geral,
                    capa_tarefa=capa_tarefa,
                    tarefas_pre_tags=(genero_tarefa,) if genero_tarefa is not None else (),
                )
            )
            job_keys.append(("faixa", str(track.id)))
        for index, video in enumerate(videos, start=1):
            if not selecionado("vídeo", video):
                continue
            posicao_geral = _posicao_geral()
            indice_video = ui.format_index(index, len(videos))
            itens_registro.append(
                {
                    "numero": indice_video,
                    "id": video.id,
                    "titulo": titulo_exibicao_de(video),
                    "posicao_geral": posicao_geral,
                    "tipo_item": "video",
                }
            )
            if video_preflight_error:
                erro = (
                    f"Destino de vídeo indisponível para {titulo_exibicao_de(video)}: {video_preflight_error}"
                )
                ui.error(f"{erro} O vídeo não foi gravado; o áudio do álbum continua normalmente.")
                jobs.append(
                    partial(
                        self._video_sem_destino,
                        video,
                        video_dir,
                        erro,
                        indice=indice_video,
                        posicao_geral=posicao_geral,
                        lancamento=("album", album.id),
                    )
                )
            else:
                jobs.append(
                    partial(
                        self._download_video_one,
                        video,
                        video_dir,
                        album=album,
                        cover=cover,
                        label=titulo_exibicao_de(video),
                        indice=indice_video,
                        posicao_geral=posicao_geral,
                        capa_tarefa=capa_tarefa,
                    )
                )
            job_keys.append(("vídeo", str(video.id)))
        # Ordem total registrada antes do pool: banner espera a
        # posição anterior mesmo sem etapa dela ainda.
        events.registrar_itens(work, "album", album.id, itens_registro)
        inicio_album = time.monotonic()
        try:
            with progress.sigint_guard():
                if jobs or booklet_gerado:
                    # Dentro do mesmo try/guard dos jobs: Ctrl+C na
                    # espera da capa deixa [INCOMPLETE] p/ o retry,
                    # nunca [IN PROGRESS] invisível (devin PR #184).
                    await self._aguardar_capa_antes_audio(capa_finalizador, album)
                    if capa_finalizador is None and cover_existe:
                        self._anunciar_cover_existente()
                if booklet_gerado:
                    # Capa primeira, acima do booklet, antes dos áudios.
                    self._anunciar_booklet(album, work)
                # Sem branco entre preparação e faixas nem entre
                # blocos do download: respiro só no painel (1 antes/
                # depois), ordem streaming contínua.
                feitos = await self._rodar_jobs(jobs, _executar_job)
            # A proteção cobre também o fechamento do resultado. Cancelar
            # durante os marcadores de pendência precisa deixar o álbum
            # recuperável pelo retry, sem [IN PROGRESS] órfão.
            for tarefa in (capa_finalizador, genero_tarefa):
                if tarefa is not None:
                    with contextlib.suppress(Exception):
                        await tarefa
            for feito in feitos:
                if feito.path.startswith(work):
                    feito.path = final_dir + feito.path[len(work) :]
            result.tracks = self._merged_results(
                itens, dict(zip(job_keys, feitos, strict=False)), anteriores, selecionado, work
            )
            # Retry: desfecho da complementação das não selecionadas
            # manda no resultado mesclado (a sentinela anterior dizia
            # sucesso sem provar completude).
            if desfechos_retry:
                por_id_retry = {
                    str(track.id): (caminho, comp, rest) for track, caminho, comp, rest in desfechos_retry
                }
                for feito in result.tracks[: len(tracks)]:
                    desfecho = por_id_retry.get(str(feito.track_id))
                    if desfecho is None:
                        continue
                    caminho_retry, comp_retry, rest_retry = desfecho
                    if caminho_retry:
                        feito.path = caminho_retry
                        feito.success = feito.skipped = True
                    _aplicar_desfecho_existente(feito, comp_retry, rest_retry)
            for track, feito in zip(tracks, result.tracks[: len(tracks)], strict=False):
                if feito.success or feito.restantes:
                    # Existente incompleto não ganha .missing.txt: o
                    # arquivo está lá, falta completar (sentinela diz).
                    await executores.rodar_concluindo("escrita", remover_missing_placeholder, work, track)
                else:
                    await executores.rodar_concluindo(
                        "escrita",
                        criar_missing_placeholder,
                        track,
                        work,
                        feito.error or "Faixa indisponível para streaming na conta/região.",
                        album.number_of_volumes,
                    )
        except BaseException:
            await self._finalizar_interrupcao_album(
                work,
                album,
                final_dir,
                video_preflight_error,
                (capa_finalizador, capa_tarefa, genero_tarefa),
            )
            raise

        # Auditoria final ANTES de tirar o marcador: letras/tags/
        # capa/COMMENT de cada faixa relidos do arquivo + booklet e
        # cover.jpg do álbum. Qualquer item incompleto/falha mantém
        # [INCOMPLETE] e o resumo sai parcial -- existente nunca é
        # sucesso completo sem prova.
        def _auditar_faixas() -> None:
            for track, feito in zip(tracks, result.tracks[: len(tracks)], strict=False):
                if not feito.success:
                    continue
                caminho = feito.path
                for prefixo in (final_dir, force_album_dir or ""):
                    if prefixo and caminho.startswith(prefixo):
                        candidato = work + caminho[len(prefixo) :]
                        if os.path.isfile(candidato):
                            caminho = candidato
                        break
                if not caminho or not os.path.isfile(caminho):
                    # Sentinela parcial antiga pode marcar success sem
                    # path: prova é o arquivo achado pelo ID na pasta.
                    caminho = (
                        self._existing(
                            self._pasta_faixa(work, track, album.number_of_volumes > 1),
                            self.track_basename(track, album, multi_disc=album.number_of_volumes > 1),
                            track.id,
                            getattr(track, "isrc", None),
                        )
                        or ""
                    )
                    if caminho:
                        feito.path = caminho
                if not caminho or not os.path.isfile(caminho):
                    _aplicar_desfecho_existente(feito, feito.completadas, ["sem arquivo"])
                    continue
                if caminho.lower().endswith(".mp4") and self.settings.remux == "none":
                    continue
                faltas = self._faltas_existente(caminho, track, album)
                if faltas:
                    _aplicar_desfecho_existente(feito, feito.completadas, faltas)

        await executores.rodar("scan", _auditar_faixas)
        agregado = agregado_resultado(result)
        nome_booklet = await executores.rodar(
            "pos", self._completar_booklet_existente, album, tracks, work, agregado
        )
        result.incompletudes = await executores.rodar("scan", self._incompletudes_album, album, work)
        ok = bool(result.tracks) and result.failed == 0 and not result.incompletudes
        # Pasta corrigida SEMPRE pelo agregado real: completo, parcial,
        # retry (force_album_dir incluído) -- agregado de TODAS as
        # faixas concluídas (novas + existentes), nunca pela 1ª faixa
        # nem forçando FLAC (AAC continua AAC, Atmos misto sai misto).
        # Sem nenhuma qualidade conhecida (nada baixou, só vídeo ou
        # probe mudo), a tag provisória [FLAC]/[AAC] sai em vez de
        # ficar órfã, como no qobuz.
        # Pasta existente/legada (incl. retry com force_album_dir) não
        # migra de nome: só qualidade/marcador são corrigidos, e o
        # retry continua achando a sentinela onde ela estava.
        if force_album_dir or not self._eh_pasta_template_atual(album, final_dir):
            target_dir = self._destino_preservando_pasta(final_dir, agregado)
        else:
            target_dir = self.album_folder(album, agregado=agregado)
        final = await executores.rodar("pos", self._finish_workdir, work, target_dir, ok, final_dir)
        result.folder = final
        if final != final_dir:
            for track in result.tracks:
                if track.path.startswith(final_dir):
                    track.path = final + track.path[len(final_dir) :]
        for track in result.tracks:
            if track.path.startswith(work):
                track.path = final + track.path[len(work) :]
        for index, track in enumerate(result.tracks[: len(tracks)], start=1):
            track.item_kind, track.item_index, track.item_total = "faixa", index, len(tracks)
        for index, video_result in enumerate(result.tracks[len(tracks) :], start=1):
            video_result.item_kind, video_result.item_index, video_result.item_total = (
                "vídeo",
                index,
                len(videos),
            )
        # Canvas opt-in só depois do áudio publicado na pasta final:
        # arquivo auxiliar não ocupa o espaço das músicas.
        if any(t.success for t in result.tracks[: len(tracks)]):
            await self._salvar_canvas(final, album)
        # Fecha os auxiliares na pasta final (lote 4): o booklet já
        # foi fechado/auditado antes do marcador sair; aqui ficam
        # .report.json/report.html e a linha no collection_index.jsonl.
        if nome_booklet:
            ui.ok(f"Letras no booklet: {nome_booklet}")
        try:
            await self._descarregar_report()
            await self._descarregar_indice()
            await postprocess.finalize_report(final, completo=ok)
            postprocess.atualizar_qualidade_report(
                final,
                dict_agregado(agregado),
                {
                    str(t.track_id): dict_qualidade(garantir_qualidade(t), tier=t.quality)
                    for t in result.tracks
                    if t.success and t.item_kind == "faixa"
                },
            )
            if self.db_path:
                postprocess.generate_index_entry(
                    self.db_path,
                    str(album.id),
                    titulo_exibicao_de(album),
                    album.album_artist,
                    final,
                    agregado.formato or ("ATMOS" if agregado.atmos else ""),
                    agregado.bit_depth,
                    agregado.sampling_rate_khz,
                    album.release_date,
                    _url_tidal("album", album.id, album.url),
                    qualidade_agregada=dict_agregado(agregado),
                )
        except Exception:
            logger.debug("Falha ao fechar os arquivos auxiliares", exc_info=True)
        if not suppress_summary:
            self._print_summary(
                "ÁLBUM",
                titulo_exibicao_de(album),
                result,
                elapsed=time.monotonic() - inicio_album,
                artista=album.artista_principal_pasta,
            )
        # Seleção parcial (--so-videos/--sem-videos com itens ignorados)
        # nunca marca o álbum completo no banco: um download completo
        # depois não pode ser pulado com itens faltando (devin-ai #117).
        await self._record_album(album, result, final, complete=ok and not so_videos and not videos_ignorados)
        if not ok and not suppress_summary:
            detalhe_incompleto = f"{result.failed} faixa(s) incompleta(s)" + (
                f" + {', '.join(result.incompletudes)}" if result.incompletudes else ""
            )
            ui.warn(
                f"{detalhe_incompleto}: pasta marcada como [INCOMPLETE]. "
                "Rode o mesmo comando de novo para retomar, ou `tidal-dl retry` "
                "para repetir só as pendentes."
            )
        _emitir_concluido(
            result,
            pasta=final,
            tipo="album",
            tipo_lancamento=album.release_type,
            titulo=titulo_exibicao_de(album),
            artista=album.album_artist,
            item_id=album.id,
            url=_url_tidal("album", album.id, album.url),
            completo=ok,
        )
        return result

    def _sentinel_tracks(self, final_dir: str, album_id: Any = None) -> dict[tuple[str, str], dict]:
        """Faixas da sentinela que já existe (pasta final/[INCOMPLETE]/[IN PROGRESS]).

        Chave ``(kind, id)`` com kind ``faixa``/``vídeo`` (sentinela antiga,
        sem kind, é faixa). Só vale sentinela do próprio Tidal: numa
        biblioteca mista, a do qobuz não diz nada sobre este álbum.
        """
        for pasta in self._pastas_variantes(final_dir):
            payload = sentinel.read_sentinel(pasta)
            if not payload or payload.get("source") != "tidal":
                continue
            if album_id is not None and str(payload.get("album_id") or "") not in (
                "",
                str(album_id),
            ):
                continue
            faixas: dict[tuple[str, str], dict] = {}
            for faixa in payload.get("tracks") or []:
                if not isinstance(faixa, dict) or faixa.get("id") is None:
                    continue
                kind = "vídeo" if faixa.get("kind") == "video" else "faixa"
                faixas[(kind, str(faixa["id"]))] = faixa
            return faixas
        return {}

    @staticmethod
    def _merged_results(
        itens: list[tuple[str, Any, str, str, int]],
        feitos: dict[tuple[str, str], TrackResult],
        anteriores: dict[tuple[str, str], dict],
        selecionado: Callable[[str, Any], bool],
        pasta_base: str = "",
    ) -> list[TrackResult]:
        """Resultado de TODOS os itens: o que baixou agora + o que já estava.

        Quem não foi tentado nesta rodada (retry) mantém o estado da
        sentinela anterior -- sucesso continua sucesso (pulada), pendência
        continua pendência com o erro anterior. Quem foi tentado e ainda
        não tem resultado (sentinela pré-download) entra pendente.
        """
        resultados: list[TrackResult] = []
        totais = {
            "faixa": sum(1 for kind, *_r in itens if kind == "faixa"),
            "vídeo": sum(1 for kind, *_r in itens if kind == "vídeo"),
        }
        indices = {"faixa": 0, "vídeo": 0}
        for kind, item, numero, indice, disco in itens:
            indices[kind] += 1
            feito = feitos.get((kind, str(item.id)))
            if feito is None:
                anterior = anteriores.get((kind, str(item.id)), {})
                sucesso = (bool(anterior.get("success")) or kind == "vídeo") and not selecionado(kind, item)
                caminho_anterior = str(anterior.get("path") or "")
                if sucesso and caminho_anterior and pasta_base and not os.path.isabs(caminho_anterior):
                    caminho_anterior = os.path.join(pasta_base, caminho_anterior)
                feito = TrackResult(
                    item.id,
                    titulo_exibicao_de(item),
                    success=sucesso,
                    skipped=sucesso,
                    path=caminho_anterior if sucesso else "",
                    error="" if sucesso else str(anterior.get("error") or ""),
                )
                if sucesso and kind == "faixa":
                    # Qualidade real gravada por faixa na sentinela
                    # nova; sentinela antiga não tem -- aí o probe do
                    # arquivo decide (garantir_qualidade), nunca a
                    # qualidade da 1ª faixa do álbum.
                    qualidade_anterior = qualidade_de_dict(anterior.get("quality"))
                    if qualidade_anterior is not None:
                        _espelhar_qualidade(feito, qualidade_anterior)
                    tier_anterior = (
                        (anterior.get("quality") or {}).get("tier")
                        if isinstance(anterior.get("quality"), dict)
                        else None
                    )
                    if tier_anterior:
                        feito.quality = str(tier_anterior)
            feito.item_kind = kind
            feito.item_index = indices[kind]
            feito.item_total = totais[kind]
            feito.number = numero
            # Índice pronto e disco também p/ quem não baixou nesta
            # rodada (retry/existente): resumo e sentinela não
            # recalculam nem perdem o disco.
            feito.indice = indice
            feito.disc = disco
            resultados.append(feito)
        return resultados

    async def _write_album_sentinel(
        self,
        album: Album,
        results: list[TrackResult],
        folder: str,
        incompletudes: Sequence[str] = (),
    ) -> None:
        """Grava a sentinela do álbum (completa ou parcial) em ``folder``.

        Só faixas: vídeo mora em outra pasta (``Videos/``) e o
        ``validate_folder`` conta arquivos de áudio NESTA pasta -- vídeo na
        sentinela marcaria todo álbum com vídeo como parcial para sempre.
        Vídeo que falhou se retoma rodando o `dl` de novo, como antes (o
        `retry` do qobuz também é só de faixas).
        """
        if not self.settings.write_sentinel:
            return
        faixas = [track for track in results if track.item_kind == "faixa"]
        agregado = agregar_qualidades(garantir_qualidade(track) for track in faixas if track.success)
        payload = sentinel.build_payload(
            "tidal",
            album.id,
            titulo_exibicao_de(album),
            album.album_artist,
            album.number_of_tracks or len(faixas),
            [
                {
                    "id": str(track.track_id),
                    "title": track.title,
                    "success": track.success,
                    # Caminho relativo à pasta do álbum (com a subpasta
                    # de disco), igual ao qobuz -- basename perdia o CD 01/.
                    "path": (os.path.relpath(track.path, folder) if track.path else None),
                    "kind": "track",
                    "number": track.number,
                    # Disco da faixa ao lado do número (antes só o
                    # número: multi-disco era 01, 01, 02, 02 sem dizer
                    # de que disco), com o total de discos p/ quem lê
                    # saber se o disco entra no rótulo. Leitura antiga
                    # ignora as chaves.
                    **(
                        {
                            "disc": track.disc,
                            "disc_total": album.number_of_volumes or 1,
                        }
                        if track.disc
                        else {}
                    ),
                    **({"error": track.error} if track.error else {}),
                    # Qualidade real POR FAIXA (nova); leitura antiga
                    # ignora a chave extra, leitura nova a usa.
                    **(
                        {"quality": dict_qualidade(garantir_qualidade(track), tier=track.quality)}
                        if track.success
                        else {}
                    ),
                }
                for track in faixas
            ],
            release_date=album.release_date,
            # Agregado explícito: uniforme traz format/bit_depth/
            # sampling_rate/tier (compatível); misto traz grupos com
            # contagem e tier MIXED -- nunca 1ª faixa/mínimo disfarçado.
            quality=_qualidade_sentinela(agregado) if agregado.total else None,
        )
        if incompletudes:
            # Booklet/cover.jpg pendentes: o retry acha o álbum mesmo
            # com todas as faixas success (leitura antiga ignora).
            payload["incompletudes"] = list(incompletudes)
        # A escrita síncrona continua na thread mesmo se a coroutine for
        # cancelada. Esperar sua conclusão evita renomear `work` enquanto
        # o worker ainda grava a sentinela no caminho antigo (retry sem
        # .streamrip.json).
        await executores.rodar_concluindo("pos", sentinel.write_sentinel, folder, payload)

    async def _record_album(
        self, album: Album, result: AlbumResult, final: str, *, complete: bool = True
    ) -> None:
        """Sentinela sempre (é o rastro do `retry`); banco só se completo."""
        await self._write_album_sentinel(album, result.tracks, final, result.incompletudes)
        if complete and self.db_path:
            # ``quality`` do banco é o tier de DEDUP: o menor tier
            # entregue, p/ pedir qualidade maior não ser bloqueado por
            # álbum misto -- não é exibição (resumo/pasta/sentinela
            # mostram o agregado). formato/bits/taxa só quando
            # uniforme; misto grava vazio/None, nunca a 1ª faixa.
            ranks = [
                QUALITY_BY_NAME.get(track.quality, self.settings.quality)
                for track in result.tracks
                if track.quality
            ]
            quality = min(ranks) if ranks else self.settings.quality
            agregado = agregado_resultado(result)
            await dbm.a_mark_downloaded(
                self.db_path,
                album.id,
                "album",
                quality=quality,
                saved_path=final,
                file_format=agregado.formato or ("ATMOS" if agregado.atmos else ""),
                bit_depth=agregado.bit_depth,
                sampling_rate=agregado.sampling_rate_khz,
                artist=album.album_artist,
                album=album.full_title,
                release_date=album.release_date,
            )

    async def _download_track(self, track_id: Any) -> AlbumResult:
        track = await self.api.get_track(track_id)
        album = await self._album_for(track)
        result = AlbumResult(track.album_id, titulo_exibicao_de(album), album.album_artist)
        # Filtros de seleção valem p/ a faixa avulsa também (data,
        # gravadora, blacklist) -- menos --albums-only, que é sobre a
        # lista de lançamentos: quem pede a faixa pelo link já decidiu.
        motivo = ""
        if not selecao.album_no_intervalo(album, self.settings):
            motivo = f"lançamento de {album.release_date} fora do intervalo"
        elif self.settings.filter_label and not selecao.gravadora_casa(
            album.label, self.settings.filter_label
        ):
            motivo = f"gravadora fora do filtro ({self.settings.filter_label})"
        elif selecao.na_blacklist(track.title, track.version, self._blacklist) or (
            selecao.na_blacklist(album.title, album.version, self._blacklist)
        ):
            motivo = "título na blacklist"
        if motivo:
            ui.skip(f"Pulando: {track.artist_names} - {titulo_exibicao_de(track)} ({motivo})")
            result.skipped = True
            result.folder = self.album_folder(album)
            _emitir_concluido(
                result,
                pasta=result.folder,
                tipo="track",
                tipo_lancamento=album.release_type,
                titulo=titulo_exibicao_de(track),
                artista=track.artist_names,
                item_id=track.id,
                url=_url_tidal("track", track.id, track.url),
                completo=True,
                resumo={"total": 1, "concluidas": 1, "puladas": 1, "falhas": 0, "pendentes": 0},
            )
            return result
        track_quality = effective_quality(album, self.settings.quality)
        if self.db_path and not getattr(self.settings, "force_download", False):
            previous = await dbm.a_is_downloaded(self.db_path, track.id, "track", track_quality)
            if (
                previous
                and os.path.isfile(previous)
                and _precisa_upgrade_qualidade(track, album, previous, track_quality)
            ):
                previous = None
            if previous and not os.path.isfile(previous):
                # Banco aponta p/ arquivo que sumiu: baixa de novo pelo
                # fluxo normal, sem pular como pronta nem travar em
                # falha repetida a cada rodada.
                previous = None
            if previous:
                previous_is_file = await executores.rodar("scan", os.path.isfile, previous)
                # Faixa já no disco: só o canvas que falta entra, na
                # raiz real do álbum (nunca na subpasta de disco).
                pasta_album = self._raiz_album_do_arquivo(previous, album) or (
                    self._pasta_album_existente(
                        album,
                        self.album_folder(album),
                        self.track_basename(track, album, multi_disc=album.number_of_volumes > 1),
                    )
                )
                if pasta_album and await executores.rodar("scan", os.path.isdir, pasta_album):
                    await self._completar_cover_sol_existente(pasta_album, album, track)
                    await self._salvar_canvas(pasta_album, album)
                ui.skip(
                    f"Pulando: {track.artist_names} - {titulo_exibicao_de(track)} (já existe: {previous})"
                )
                faixa_resultado = TrackResult(
                    track.id,
                    titulo_exibicao_de(track),
                    success=True,
                    skipped=True,
                    path=previous if previous_is_file else "",
                    indice=indice_da_faixa(track, album),
                    disc=track.volume_number or 1,
                    number=str(track.track_number or "").zfill(2) if track.track_number else "",
                )
                if previous_is_file:
                    garantir_qualidade(faixa_resultado)
                    faltas = await executores.rodar("scan", self._faltas_existente, previous, track, album)
                    if faltas:
                        completadas, restantes = await self._completar_existente(
                            track, album, previous, faltas
                        )
                        if completadas and not restantes:
                            ui.detail(f"└─ Estado  completado: {' + '.join(completadas)}")
                        elif completadas:
                            ui.detail(
                                f"└─ Estado  completado: {' + '.join(completadas)}"
                                f" · ainda falta: {', '.join(restantes)}"
                            )
                        elif not restantes:
                            ui.detail("└─ Estado  completado")
                        else:
                            ui.detail(f"└─ Estado  existente incompleto: {', '.join(restantes or faltas)}")
                        _aplicar_desfecho_existente(faixa_resultado, completadas, restantes)
                else:
                    _aplicar_desfecho_existente(faixa_resultado, [], ["sem arquivo"])
                result.tracks = [faixa_resultado]
                result.skipped = faixa_resultado.skipped
                pasta = os.path.dirname(previous) if previous_is_file else self.album_folder(album)
                result.folder = pasta
                _emitir_concluido(
                    result,
                    pasta=pasta,
                    tipo="track",
                    tipo_lancamento=album.release_type,
                    titulo=titulo_exibicao_de(track),
                    artista=track.artist_names,
                    item_id=track.id,
                    url=_url_tidal("track", track.id, track.url),
                    completo=faixa_resultado.success,
                    resumo=_resumo_evento(result),
                )
                return result
        track_atmos = is_dolby_atmos(
            track.audio_quality, track.audio_modes, track.media_metadata_tags
        ) or is_dolby_atmos(album.audio_quality, album.audio_modes, album.media_metadata_tags)
        multi = album.number_of_volumes > 1
        base = self.track_basename(track, album, multi_disc=multi)
        pasta_provisoria = self.album_folder(album)
        folder = self._pasta_album_existente(album, pasta_provisoria, base) or pasta_provisoria
        pai_folder, folha_folder = os.path.split(folder.rstrip("/\\"))
        folder = os.path.join(pai_folder, _sem_marcador_pasta(folha_folder))
        result.folder = folder
        mode = self._configure_mode(1)
        sub = self._pasta_faixa(folder, track, multi)
        existente = await executores.rodar(
            "scan", self._existing, sub, base, track.id, getattr(track, "isrc", None)
        )
        # Pré-checagem já-existe antes de capa/gênero/numeração: faixa
        # no disco não paga busca nenhuma (só a dela, quando baixa).
        # Com --verify-download pode rebaixar: busca continua. As
        # tarefas nascem já aqui, em paralelo com a sondagem do
        # playback/cabeçalho/download; só as tags aguardam por elas.
        cover_existe = (
            await executores.rodar("scan", os.path.exists, os.path.join(folder, "cover.jpg"))
            if self.settings.save_cover_file
            else True
        )
        precisa_capa = (
            not existente
            or self.settings.verify_after_download
            or (self.settings.save_cover_file and not cover_existe)
        )

        async def genero_faixa() -> None:
            if not getattr(self.settings, "no_genre_tag", False):
                with contextlib.suppress(Exception):
                    await self._genero_vigiado(self._genre_lookup.fill_tidal(track, album), track.title)

        cover, cover_source = None, COVER_SOURCE_TIDAL
        numero_continuo, total_tag = None, None
        capa_tarefa: Optional[asyncio.Task] = None
        genero_tarefa: Optional[asyncio.Task] = None
        numeracao_tarefa: Optional[asyncio.Task] = None
        capa_finalizador: Optional[asyncio.Task] = None
        if precisa_capa:
            capa_tarefa = asyncio.ensure_future(
                self._capa_com_origem(album, self.settings.embedded_art_size, track=track)
            )
            genero_tarefa = asyncio.ensure_future(genero_faixa())
            # Numeração das tags: contínua (1..N + total do álbum) ou
            # por disco (TRACKTOTAL do disco, buscando a lista do álbum
            # no multi) -- antes a avulsa gravava o total do álbum sempre.
            numeracao_tarefa = asyncio.ensure_future(self._numeracao_tag(track, album))
            # cover.jpg solta também na faixa avulsa (save_cover_file),
            # na raiz da pasta do álbum, pela regra única (existente
            # fica; EPERM vira aviso, não derruba a faixa). O
            # finalizador nasce depois do painel, p/ a linha da capa
            # sair entre o painel e o áudio, nunca antes dele.
        # Faixa única: sonda o playback ANTES do cabeçalho (1 chamada,
        # reaproveitada no download -- sem baixar/sondar 2x) e mostra a
        # qualidade real quando conhecida. Já-existe não sonda: vale o
        # probe do arquivo. Falha da sondagem vira o desfecho da faixa,
        # sem segunda chamada.
        stream_pronto: Optional[Stream] = None
        fallback_pronto: list = []
        erro_stream: Optional[BaseException] = None
        qualidade_cabecalho = ""
        if existente:
            sondada = qualidade_de_arquivo(existente)
            if sondada is not None and sondada.conhecida:
                qualidade_cabecalho = sondada.rotulo_longo
        elif track.available:

            def _fallback_sondagem(frm: str, to: str, why: Exception) -> None:
                fallback_pronto.append((frm, to, str(why)))

            try:
                stream_pronto = await resolve_stream(
                    self.api,
                    track.id,
                    track_quality,
                    allow_fallback=self.settings.allow_quality_fallback,
                    on_fallback=_fallback_sondagem,
                    preferred_tier=DOLBY_ATMOS_TIER if track_atmos else None,
                )
                qualidade_sondada = qualidade_do_playback(stream_pronto)
                if qualidade_sondada.conhecida:
                    qualidade_cabecalho = qualidade_sondada.rotulo_longo
            except FATAL:
                raise
            except Exception as exc:  # desfecho da faixa, sem re-sondar
                erro_stream = exc
        if track.track_number and album.number_of_tracks:
            faixa_label = f"{track.track_number} de {album.number_of_tracks}"
        else:
            faixa_label = str(track.track_number) if track.track_number else ""
        header_rows = [
            ("Título", titulo_exibicao_de(track)),
            ("Artista", track.artist_names),
            ("Álbum", titulo_exibicao_de(album)),
            ("Faixa", faixa_label),
            ("Ano", str(album.year) if album.release_date else ""),
            ("Duração", ui.format_clock(track.duration)),
            ("Gravadora", album.label),
            ("ISRC", track.isrc),
            ("Qualidade pedida", rotulo_pedido(track_quality)),
        ]
        if qualidade_cabecalho:
            header_rows.append(
                (
                    "Qualidade do arquivo" if existente else "Qualidade do playback",
                    qualidade_cabecalho,
                )
            )
        if track_atmos and not (stream_pronto is not None and stream_pronto.atmos):
            header_rows.append(("Atmos", "disponível no catálogo"))
        header_rows += [
            ("Modo", mode),
            ("Destino", rotulo_destino(folder, self.settings.directory)),
        ]
        cabecalho_download("FAIXA", header_rows)
        for frm, to, why in fallback_pronto:
            logger.debug("%s: %s -> %s (%s)", titulo_exibicao_de(track), frm, to, why)
            ui.warn(_aviso_fallback(titulo_exibicao_de(track), frm, to))
        events.lancamento_iniciado(
            folder, "track", titulo_exibicao_de(track), track.artist_names, track.id, 1
        )

        if capa_tarefa is not None:
            capa_finalizador = asyncio.ensure_future(
                self._finalizar_capa(capa_tarefa, album, pasta_cover=folder)
            )
            # Existente com cover.jpg faltando também espera: a linha
            # da capa sai antes do "Pulando" da faixa, uma vez só.
            await self._aguardar_capa_antes_audio(capa_finalizador, album)
        elif cover_existe:
            self._anunciar_cover_existente()
        inicio = time.monotonic()
        with progress.sigint_guard():
            single = await self._download_one_com_report(
                track,
                album,
                sub,
                base,
                cover=cover,
                total_tracks=album.number_of_tracks,
                label=titulo_exibicao_de(track),
                requested_quality=track_quality,
                # [03/12] com o total conhecido, [02.03] multi, [03]
                # sem total (não inventar) -- árvore e resumo iguais.
                indice=indice_da_faixa(track, album),
                titulo=titulo_exibicao_de(track),
                cover_source=cover_source,
                numero_continuo=numero_continuo,
                total_tag=total_tag,
                report_pasta=folder,
                numero=numero_do_report(track, album, fallback=1),
                tipo_default="faixa",
                titulo_default=titulo_exibicao_de(album),
                stream_pronto=stream_pronto,
                fallback_pronto=fallback_pronto,
                erro_stream=erro_stream,
                mostrar_capa=False,
                capa_tarefa=capa_tarefa,
                tarefas_pre_tags=(genero_tarefa,) if genero_tarefa is not None else (),
                numeracao_tarefa=numeracao_tarefa,
            )
        # Finalizador da capa fecha antes da correção da pasta: o
        # cover.jpg acompanha a renomeação p/ a qualidade real.
        for tarefa in (capa_finalizador, genero_tarefa):
            if tarefa is not None:
                with contextlib.suppress(Exception):
                    await tarefa
        result.tracks = [single]
        single.item_kind, single.item_index, single.item_total = "faixa", 1, 1
        if single.success or single.restantes:
            await executores.rodar_concluindo("escrita", remover_missing_placeholder, folder, track)
        else:
            await executores.rodar_concluindo(
                "escrita",
                criar_missing_placeholder,
                track,
                folder,
                single.error or "Faixa indisponível para streaming na conta/região.",
                album.number_of_volumes,
            )
        # Pasta corrigida p/ a qualidade real (agregado da pasta
        # inteira: faixa nova + o que já morava nela), antes do
        # resumo/banco/evento apontarem p/ ela.
        agregado = await executores.rodar("pos", self._agregado_pasta, folder, [single])
        # Report pendente grava ANTES da renomeação, p/ acompanhar a
        # pasta (flush depois recriaria a pasta antiga).
        await self._descarregar_report()
        await self._descarregar_indice()
        if single.success:
            # Sem qualidade conhecida, _corrigir_pasta tira a tag
            # provisória [FLAC] em vez de deixá-la órfã.
            folder = self._corrigir_pasta(album, folder, agregado, [single])
            result.folder = folder
        try:
            await self._descarregar_report()
            await self._descarregar_historico()
            await postprocess.finalize_report(folder, completo=single.success)
            postprocess.atualizar_qualidade_report(
                folder,
                dict_agregado(agregado),
                {str(single.track_id): dict_qualidade(garantir_qualidade(single), tier=single.quality)}
                if single.success
                else {},
            )
        except Exception:
            logger.debug("Falha ao finalizar o relatório", exc_info=True)
        # Canvas só depois do áudio publicado (não ocupa o espaço dele).
        if single.success:
            await self._salvar_canvas(folder, album)
        self._print_summary(
            "FAIXA",
            titulo_exibicao_de(track),
            result,
            elapsed=time.monotonic() - inicio,
            artista=artista_principal(track.artists, track.artist.name),
        )
        if single.success and not single.skipped and self.db_path:
            qualidade_single = garantir_qualidade(single)
            await dbm.a_mark_downloaded(
                self.db_path,
                track.id,
                "track",
                quality=QUALITY_BY_NAME.get(single.quality, self.settings.quality),
                saved_path=single.path,
                file_format=single.file_format,
                bit_depth=qualidade_single.bits,
                sampling_rate=(qualidade_single.taxa_hz / 1000 if qualidade_single.taxa_hz else None),
                artist=track.artist_names,
                album=album.full_title,
                title=titulo_exibicao_de(track),
                release_date=album.release_date,
            )
        _emitir_concluido(
            result,
            pasta=folder,
            tipo="track",
            tipo_lancamento=album.release_type,
            titulo=titulo_exibicao_de(track),
            artista=track.artist_names,
            item_id=track.id,
            url=_url_tidal("track", track.id, track.url),
            completo=single.success,
        )
        return result

    @staticmethod
    def escrever_m3u8(folder: str, title: str, entradas: list[tuple[Track, str]]) -> str:
        """Grava ``<pasta>/<nome>.m3u8`` na ordem dada; devolve o caminho.

        Igual ao qobuz: só ".m3u8", com "#EXTINF" por faixa e caminho
        relativo à pasta da playlist (link p/ arquivo de álbum vira
        ``../...``, como no ``make_m3u`` de lá).
        """
        os.makedirs(folder, exist_ok=True)
        caminho = os.path.join(folder, sanitize_component(title) + ".m3u8")
        linhas = ["#EXTM3U"]
        for item, path in entradas:
            duracao = int(item.duration or 0)
            # Formato único: "#EXTINF:{dur}, {artista} - {titulo}" com o
            # 🅴 do TITLE quando explícita, e newline no fim do arquivo.
            titulo = titulo_versao_canonico(item.title, item.version, bool(item.explicit))
            linhas.append(f"#EXTINF:{duracao}, {item.artist_names} - {titulo}")
            # .m3u8 é formato portátil: separador sempre "/", mesmo no
            # Windows (relpath devolve "..\..\Single\..."; players
            # Windows aceitam "/" e o arquivo continua válido fora dele).
            linhas.append(os.path.relpath(path, folder).replace(os.sep, "/"))
        with open(caminho, "w", encoding="utf-8") as fh:
            fh.write("\n".join(linhas) + "\n")
        return caminho

    async def _download_playlist_tracks(
        self,
        title: str,
        tracks: list[Track],
        folder: str,
        *,
        creator: str = "",
        header_kind: str = "PLAYLIST",
        header_rows: Optional[list[tuple[str, str]]] = None,
        indices: Optional[list[int]] = None,
        total_indice: Optional[int] = None,
        ordem_m3u: Optional[list[Track]] = None,
        caminhos_existentes: Optional[dict[int, str]] = None,
        write_m3u: bool = True,
        aplicar_filtros: bool = False,
        como_albuns: Optional[bool] = None,
        playlist_id: str = "",
        videos: Optional[list[Video]] = None,
        ordem_itens: Optional[list[Track | Video]] = None,
        tipo: str = "playlist",
        tipo_lancamento: str = "Playlist",
        url_colecao: str = "",
        pasta_videos: str = "",
        videos_ignorados: int = 0,
    ) -> AlbumResult:
        """Baixa ``tracks`` para a pasta da playlist (núcleo comum).

        Usado por ``dl`` de playlist/mix, ``import-playlist`` e
        ``sync-playlist`` -- mesma árvore sequencial/paralela, mesmo nome
        "artista - título" sem índice e mesmo resumo em caixa. Mix é a
        mesma coleção com ``tipo="mix"``: ``ordem_itens`` preserva a
        ordem da página (faixas e vídeos intercalados, um índice só) e
        os vídeos vão p/ ``pasta_videos`` sem virar lançamento à parte.
        No sync,
        ``tracks`` é só o que falta: ``indices``/``total_indice`` mantêm
        a posição na playlist remota e ``ordem_m3u`` +
        ``caminhos_existentes`` fazem o .m3u8 sair completo, na ordem
        remota, incluindo o que já estava no disco (tag, sem tag
        reconhecido ou link).
        """
        if aplicar_filtros:
            # dl de playlist: blacklist/data/gravadora/albums-only
            # filtram a lista (sync/import não: a lista deles já é a
            # decisão -- quem sincroniza quer a playlist inteira).
            mantidas: list[Track] = []
            for item in tracks:
                if selecao.na_blacklist(item.title, item.version, self._blacklist):
                    ui.skip(f"Blacklist: pulando {titulo_exibicao_de(item)}")
                    continue
                album_item = await self._album_for(item)
                motivo = self._motivo_pular_album(album_item)
                if motivo:
                    ui.skip(f"Pulando: {titulo_exibicao_de(item)} ({motivo})")
                    continue
                mantidas.append(item)
            tracks = mantidas
            if videos:
                videos = [v for v in videos if not selecao.na_blacklist(v.title, v.version, self._blacklist)]
        videos = list(videos or [])
        # Ordem da coleção: a da página (mix) ou faixas e depois vídeos.
        # Filtro aplicado acima tira o item da ordem junto (identidade,
        # p/ duplicata da mesma faixa continuar contando duas vezes).
        ordem: list[Track | Video] = list(ordem_itens) if ordem_itens is not None else [*tracks, *videos]
        if aplicar_filtros:
            mantidos_ids = {id(item) for item in [*tracks, *videos]}
            ordem = [item for item in ordem if id(item) in mantidos_ids]
        if como_albuns is None:
            como_albuns = self.settings.playlist_as_albums
        result = AlbumResult(title, title, creator)
        result.folder = folder
        mode = self._configure_mode(len(ordem))
        # ``header_rows`` são as linhas do meio (sync/import); Título,
        # Qualidade e Modo são sempre do núcleo comum.
        meio = (
            list(header_rows)
            if header_rows is not None
            else [
                ("Criador", creator or "?"),
                ("Faixas", str(len(tracks))),
            ]
        )
        # Duração (soma das faixas que vão baixar) e destino, como no
        # cabeçalho de playlist do qobuz; sync/import já trazem Destino.
        rotulos = {rotulo for rotulo, _v in meio}
        if "Duração" not in rotulos:
            meio.append(
                (
                    "Duração",
                    ui.format_clock(sum(t.duration or 0 for t in ordem)),
                )
            )
        # Playlist não sonda todas as faixas: cabeçalho é a qualidade
        # pedida (sem 192); a real de cada uma vai na árvore/resumo,
        # sem rótulo de teto do catálogo. Pasta de playlist normal
        # continua sem qualidade no nome.
        linhas_qualidade = (
            [("Qualidade pedida", rotulo_pedido(self.settings.quality))]
            if tracks
            else [("Qualidade de vídeo pedida", self.settings.video_quality)]
            if videos
            else []
        )
        if any(is_dolby_atmos(t.audio_quality, t.audio_modes, t.media_metadata_tags) for t in tracks):
            linhas_qualidade.append(("Atmos", "disponível no catálogo (por faixa)"))
        if videos and pasta_videos:
            linhas_qualidade.append(("Pasta dos vídeos", pasta_videos))
        elif videos_ignorados:
            linhas_qualidade.append(("Vídeos", f"{videos_ignorados} · ignorados (--sem-videos)"))
        # Pasta antes do cabeçalho, como no álbum: erro nomeando o
        # caminho em vez de cabeçalho + "[Errno 1]" pelado (a-Shell).
        try:
            await executores.rodar_concluindo("escrita", os.makedirs, folder, exist_ok=True)
        except OSError as exc:
            ui.error(
                f"Pasta da playlist não criada: {folder} ({exc}) · directory {self.settings.directory} · a-Shell: ~/Documents"
            )
            _emitir_concluido(
                result,
                pasta=folder,
                tipo=tipo,
                tipo_lancamento=tipo_lancamento,
                titulo=title,
                artista=creator,
                item_id=playlist_id or title,
                url=url_colecao,
                completo=False,
            )
            return result
        cabecalho_download(
            header_kind,
            [
                ("Título", title),
                *meio,
                *linhas_qualidade,
                ("Modo", mode),
                *(
                    []
                    if "Destino" in rotulos
                    else [
                        ("Destino", rotulo_destino(folder, self.settings.directory)),
                    ]
                ),
            ],
        )
        # Identidade da playlist é o UUID (homônimas não fundem no
        # resumo); coleção local sem UUID usa título+pasta.
        identidade_playlist = playlist_id or f"{title}@{folder}"
        events.lancamento_iniciado(folder, tipo, title, creator, identidade_playlist, len(ordem))
        if indices:
            posicoes = indices
        elif ordem_itens is not None:
            posicao_na_ordem = {id(item): n for n, item in enumerate(ordem, start=1)}
            posicoes = [posicao_na_ordem[id(item)] for item in tracks]
        else:
            posicoes = list(range(1, len(tracks) + 1))
        total = total_indice or len(ordem)
        # --playlist-as-albums: álbum/pasta de cada faixa p/ corrigir
        # a pasta do álbum no fim pelo agregado das faixas baixadas
        # daquela playlist (+ o que já morava na pasta).
        albuns_das_faixas: dict[int, Album] = {}
        pastas_das_faixas: dict[int, str] = {}
        # Playlist agrupa por álbum: capa buscada 1x por álbum (com a
        # lista das faixas dele na playlist como prova), compartilhada
        # por tarefa — faixas do mesmo álbum não esperam um lock em
        # série nem repetem a busca.
        grupos_album: dict[Any, list[Track]] = {}
        for faixa_grupo in tracks:
            grupos_album.setdefault(faixa_grupo.album_id, []).append(faixa_grupo)
        capas_album: dict[Any, asyncio.Task] = {}
        capas_finalizadores: dict[Any, asyncio.Task] = {}
        # Liberação do áudio por álbum: prazo e aviso uma vez só,
        # mesmo com faixas chegando à espera em momentos diferentes.
        capas_liberacao: dict[Any, asyncio.Task] = {}
        # Linha da capa reivindicada 1x por álbum: faixa existente
        # (cover.jpg já lá) e finalizador de faixa faltante não
        # anunciam duas vezes, em qualquer ordem no paralelo.
        capas_anunciadas: set[Any] = set()

        async def _one(index: int, item: Track) -> TrackResult:
            album = await self._album_for(item)
            titulo = f"{item.artist_names} - {titulo_exibicao_de(item)}"
            if como_albuns:
                # --playlist-as-albums: a faixa mora na pasta do álbum
                # (com subpasta de disco), nomeada pelo track_format; o
                # .m3u8 da playlist aponta p/ lá (../), igual ao qobuz.
                multi = album.number_of_volumes > 1
                base = self.track_basename(item, album, multi_disc=multi)
                pasta_provisoria = self.album_folder(album)
                # Pasta parcial [INCOMPLETE] é a retomada: marcador
                # fica até a auditoria do grupo provar completo
                # (tirar aqui rebaixava o áudio na pasta limpa).
                pasta_album = self._pasta_album_existente(album, pasta_provisoria, base) or pasta_provisoria
                albuns_das_faixas[item.id] = album
                pastas_das_faixas[item.id] = pasta_album
                destino = self._pasta_faixa(pasta_album, item, multi)
            else:
                # Igual ao qobuz: "artista - título", SEM índice numérico.
                destino = folder
                artista_arquivo = self._artista_principal_para_arquivo(item)
                # Playlist não perde o marcador: o template do núcleo
                # ("artista - título") não tem {explicit}, então o
                # stem é garantido com exatamente um 🅴 (limpa: nenhum).
                base = renderizar_stem_com_versao(
                    "{artist} - {track_title}",
                    {
                        "artist": artista_arquivo,
                        "track_artist": artista_arquivo,
                        "track_title": titulo_versao_canonico(item.title, item.version, bool(item.explicit)),
                        "track_title_base": sem_marcadores(item.title),
                        "version": sem_marcadores(item.version),
                        "album_title": titulo_versao_canonico(album.title, album.version, False),
                        "album_artist": album.album_artist,
                        "explicit": item.explicit,
                        "track_id": item.id,
                    },
                    nome_faixa_playlist,
                    item.title,
                    item.version,
                    bool(item.explicit),
                )
            # Pré-checagem já-existe antes de capa/numeração.
            existente = await executores.rodar(
                "scan", self._existing, destino, base, item.id, getattr(item, "isrc", None)
            )
            cover_existe = (
                await executores.rodar("scan", os.path.exists, os.path.join(pasta_album, "cover.jpg"))
                if como_albuns and self.settings.save_cover_file
                else True
            )
            precisa_capa = (
                not existente
                or getattr(self.settings, "force_download", False)
                or self.settings.verify_after_download
                or (como_albuns and self.settings.save_cover_file and not cover_existe)
            )
            cover, cover_source = None, COVER_SOURCE_TIDAL
            numero_continuo, total_tag = None, None
            if precisa_capa:
                grupo = grupos_album.get(item.album_id) or [item]
                tarefa_capa = capas_album.get(album.id)
                if tarefa_capa is None:

                    async def _fabrica_capa(
                        album: Album = album, item: Track = item, grupo: list[Track] = grupo
                    ) -> Any:
                        return await self._capa_com_origem(
                            album,
                            self.settings.embedded_art_size,
                            track=item,
                            # Lista parcial NÃO é prova da edição:
                            # a validação Apple compararia a
                            # contagem da playlist com o trackCount
                            # e rejeitaria a capa certa. Só lista
                            # completa (sem duplicatas) entra.
                            faixas=(
                                grupo
                                if len({t.id for t in grupo}) == len(grupo)
                                and album.number_of_tracks
                                and len(grupo) == album.number_of_tracks
                                else None
                            ),
                        )

                    tarefa_capa = asyncio.ensure_future(self._com_aux(_fabrica_capa))
                    capas_album[album.id] = tarefa_capa
                if album.id not in capas_finalizadores:
                    # Finalizador único do álbum: cover.jpg (só
                    # --playlist-as-albums; existente/personalizado
                    # fica) e linha da capa uma vez, antes do áudio.
                    anunciar_capa = album.id not in capas_anunciadas
                    capas_anunciadas.add(album.id)
                    capas_finalizadores[album.id] = asyncio.ensure_future(
                        self._finalizar_capa(
                            tarefa_capa,
                            album,
                            anunciar=anunciar_capa,
                            pasta_cover=pasta_album if como_albuns else None,
                            aviso_reuso=(
                                ""
                                if como_albuns
                                else f"Capa reutilizada do álbum {titulo_exibicao_de(album)} · {{origem}}"
                                if len(grupo) > 1
                                else f"Capa do álbum {titulo_exibicao_de(album)} · {{origem}}"
                            ),
                        )
                    )
                # A faixa espera a capa do álbum antes do áudio
                # (prazo nomeado); a numeração segue p/ o pós. Tags da faixa são do álbum dela
                # (também no --playlist-as-albums): TRACKTOTAL por
                # disco, não o total do álbum nem o da playlist.
                numeracao_tarefa = asyncio.ensure_future(self._numeracao_tag(item, album))
            else:
                tarefa_capa = None
                numeracao_tarefa = None
                cover, cover_source = None, COVER_SOURCE_TIDAL
                numero_continuo, total_tag = None, None
                if (
                    como_albuns
                    and self.settings.save_cover_file
                    and cover_existe
                    and album.id not in capas_anunciadas
                ):
                    capas_anunciadas.add(album.id)
                    self._anunciar_cover_existente()
            if precisa_capa:
                # Capa do álbum primeiro: liberação compartilhada
                # por álbum (prazo/aviso únicos; faixa seguinte não
                # ganha prazo novo pela mesma capa, devin PR #184).
                liberacao = capas_liberacao.get(album.id)
                if liberacao is None:
                    liberacao = asyncio.ensure_future(
                        self._aguardar_capa_antes_audio(capas_finalizadores.get(album.id), album)
                    )
                    capas_liberacao[album.id] = liberacao
                await asyncio.shield(liberacao)
            return await self._download_one_com_report(
                item,
                album,
                destino,
                base,
                cover=cover,
                total_tracks=album.number_of_tracks,
                label=titulo,
                # Playlist: posição/total [01/20] na árvore, na barra
                # paralela e no resumo (o mesmo índice pronto).
                indice=ui.format_index(index, total),
                titulo=titulo,
                cover_source=cover_source,
                mostrar_capa=False,
                numero_continuo=numero_continuo,
                total_tag=total_tag,
                report_pasta=folder,
                numero=index,
                tipo_default=tipo,
                titulo_default=title,
                id_default=identidade_playlist,
                renomear_qualidade=bool(como_albuns),
                pasta_album=bool(como_albuns),
                posicao_geral=ui.format_index(index, total),
                capa_tarefa=tarefa_capa,
                numeracao_tarefa=numeracao_tarefa,
            )

        async def one(index: int, item: Track) -> TrackResult:
            # Isolamento por item: preparar a faixa (álbum, capa,
            # makedirs da pasta do álbum) falhando é falha dela, não
            # da playlist inteira -- igual ao álbum/qobuz.
            try:
                return await _one(index, item)
            except FATAL:
                raise
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                titulo = f"{item.artist_names} - {titulo_exibicao_de(item)}"
                erro = str(exc) or type(exc).__name__
                ui.error(f"{titulo}: {erro}")
                # Terminal libera a posição no buffer ordenado do
                # banner (preparação sem download não trava a fila).
                events.faixa(
                    folder,
                    ui.format_index(index, total),
                    item.id,
                    titulo_exibicao_de(item),
                    item.artist_names,
                    "falha",
                    erro,
                    lancamento_tipo=tipo,
                    lancamento_id=identidade_playlist,
                    posicao_geral=ui.format_index(index, total),
                    tipo_item="faixa",
                )
                logger.debug(
                    "falha ao preparar faixa %s da playlist",
                    item.id,
                    exc_info=True,
                )
                return TrackResult(item.id, titulo_exibicao_de(item), error=erro)

        # Jobs na ordem da coleção: faixa pelo núcleo de playlist,
        # vídeo pelo de vídeo. Vídeo repetido entra uma vez só no pool
        # (disputaria o mesmo arquivo em paralelo); a posição repetida
        # reaproveita o resultado como já existente, igual à playlist
        # só-vídeos. Sem vídeos, é exatamente o lote de antes.
        posicao_faixa = {id(item): posicoes[n] for n, item in enumerate(tracks)}
        posicao_na_ordem = {id(item): n for n, item in enumerate(ordem, start=1)}

        async def executar(_indice: int, item: Track | Video) -> TrackResult:
            # A coroutine do item só nasce quando um worker pega o job.
            if isinstance(item, Track):
                return await one(posicao_faixa[id(item)], item)
            return await self._download_video_one(
                item,
                pasta_videos or folder,
                label=titulo_exibicao_de(item),
                indice=ui.format_index(posicao_na_ordem[id(item)], total),
                lancamento=(tipo, identidade_playlist),
                posicao_geral=ui.format_index(posicao_na_ordem[id(item)], total),
            )

        jobs: list[Track | Video] = []
        vistos_video: set[str] = set()
        for item_ordem in ordem:
            if isinstance(item_ordem, Video):
                if str(item_ordem.id) in vistos_video:
                    continue
                vistos_video.add(str(item_ordem.id))
            jobs.append(item_ordem)
        # Ordem da coleção registrada antes do pool (mix/playlist):
        # vídeo não aparece antes da faixa anterior ainda preparando.
        events.registrar_itens(
            folder,
            tipo,
            identidade_playlist,
            [
                {
                    "numero": ui.format_index(
                        posicao_faixa[id(item)] if isinstance(item, Track) else posicao_na_ordem[id(item)],
                        total,
                    ),
                    "id": item.id,
                    "titulo": titulo_exibicao_de(item),
                    "posicao_geral": ui.format_index(
                        posicao_faixa[id(item)] if isinstance(item, Track) else posicao_na_ordem[id(item)],
                        total,
                    ),
                    "tipo_item": "faixa" if isinstance(item, Track) else "video",
                }
                for item in jobs
            ],
        )
        inicio = time.monotonic()
        try:
            with progress.sigint_guard():
                feitos = await self._rodar_jobs(jobs, executar)
        except BaseException:
            pendentes = [
                tarefa
                for tarefa in (*capas_finalizadores.values(), *capas_album.values())
                if not tarefa.done()
            ]
            for tarefa in pendentes:
                tarefa.cancel()
            if pendentes:
                await asyncio.gather(*pendentes, return_exceptions=True)
            raise
        # Finalizadores de capa (cover.jpg/aviso único por álbum)
        # fecham antes da correção de pastas e do resumo.
        for tarefa in capas_finalizadores.values():
            with contextlib.suppress(Exception):
                await tarefa
        feito_faixa = {
            id(item): feito for item, feito in zip(jobs, feitos, strict=False) if isinstance(item, Track)
        }
        feito_video = {
            str(item.id): feito for item, feito in zip(jobs, feitos, strict=False) if isinstance(item, Video)
        }
        result.tracks = []
        vistos_video = set()
        for posicao, item_ordem in enumerate(ordem, start=1):
            if isinstance(item_ordem, Track):
                feito = feito_faixa[id(item_ordem)]
            else:
                feito = feito_video[str(item_ordem.id)]
                if str(item_ordem.id) in vistos_video:
                    feito = copy.copy(feito)
                    if feito.success:
                        feito.skipped = True
                        feito.size_bytes = 0
                        feito.elapsed = 0.0
                vistos_video.add(str(item_ordem.id))
            # Faixa mantém a posição dela (sync: posição remota; mix:
            # posição na página); vídeo, a posição na coleção.
            posicao_item = posicao_faixa[id(item_ordem)] if isinstance(item_ordem, Track) else posicao
            feito.item_kind = "faixa" if isinstance(item_ordem, Track) else "vídeo"
            feito.item_index, feito.item_total = posicao_item, total
            feito.indice = ui.format_index(posicao_item, total)
            result.tracks.append(feito)
        resultados_faixas = [
            feito for item, feito in zip(ordem, result.tracks, strict=False) if isinstance(item, Track)
        ]
        if como_albuns:
            grupos: dict[str, tuple[Album, str, list[Track], list[TrackResult]]] = {}
            for item, track_result in zip(tracks, resultados_faixas, strict=False):
                album_registrado = albuns_das_faixas.get(item.id)
                pasta_item = pastas_das_faixas.get(item.id)
                if album_registrado is None or not pasta_item:
                    continue
                chave = os.path.abspath(pasta_item)
                if chave not in grupos:
                    grupos[chave] = (album_registrado, pasta_item, [], [])
                grupos[chave][2].append(item)
                grupos[chave][3].append(track_result)
            await self._descarregar_report()
            await self._descarregar_indice()
            for album_item, pasta_item, itens_album, resultados in grupos.values():
                # Auditoria antes de mexer no marcador: letras/tags/
                # capa de cada faixa + cover.jpg do álbum (booklet é
                # do fluxo de álbum; playlist pode trazer subconjunto).
                def _auditar_grupo(
                    itens_album: list[Track] = itens_album,
                    resultados: list[TrackResult] = resultados,
                    album_item: Album = album_item,
                ) -> None:
                    for item_album, resultado in zip(itens_album, resultados, strict=False):
                        if not resultado.success:
                            continue
                        if not resultado.path or not os.path.isfile(resultado.path):
                            _aplicar_desfecho_existente(resultado, resultado.completadas, ["sem arquivo"])
                            continue
                        if resultado.path.lower().endswith(".mp4") and self.settings.remux == "none":
                            continue
                        faltas = self._faltas_existente(resultado.path, item_album, album_item)
                        if faltas:
                            _aplicar_desfecho_existente(resultado, resultado.completadas, faltas)

                await executores.rodar("scan", _auditar_grupo)
                album_inteiro = len(itens_album) >= (album_item.number_of_tracks or len(itens_album))
                if album_inteiro:
                    agregado_booklet = await executores.rodar(
                        "pos", self._agregado_pasta, pasta_item, resultados
                    )
                    await executores.rodar(
                        "pos",
                        self._completar_booklet_existente,
                        album_item,
                        itens_album,
                        pasta_item,
                        agregado_booklet,
                    )
                incompletudes_grupo = [
                    item
                    for item in await executores.rodar(
                        "scan", self._incompletudes_album, album_item, pasta_item
                    )
                    if album_inteiro or "booklet" not in item
                ]
                # Subconjunto da playlist não prova o álbum inteiro:
                # marcador existente fica (completo_grupo exige
                # álbum inteiro), sem virar incompletude da playlist.
                for item in incompletudes_grupo:
                    if item not in result.incompletudes:
                        result.incompletudes.append(item)
                agregado_album = await executores.rodar("pos", self._agregado_pasta, pasta_item, resultados)
                pasta_final = pasta_item
                if any(r.success or r.restantes for r in resultados):
                    pasta_final = self._corrigir_pasta(album_item, pasta_item, agregado_album, resultados)
                    completo_grupo = (
                        album_inteiro and all(r.success for r in resultados) and not incompletudes_grupo
                    )
                    incompleto_provado = bool(incompletudes_grupo) or any(not r.success for r in resultados)
                    pai_final, folha_final = os.path.split(pasta_final.rstrip("/\\"))
                    if completo_grupo and _marcador_pasta(folha_final):
                        destino = os.path.join(pai_final, _sem_marcador_pasta(folha_final))
                    elif incompleto_provado and not _marcador_pasta(folha_final):
                        destino = os.path.join(pai_final, MARK_INCOMPLETE + folha_final)
                    else:
                        destino = pasta_final
                    if destino != pasta_final:
                        efetivo = self._renomear_pasta_efetivo(pasta_final, destino)
                        if os.path.abspath(efetivo) != os.path.abspath(pasta_final):
                            for resultado in resultados:
                                if resultado.path.startswith(pasta_final):
                                    resultado.path = efetivo + resultado.path[len(pasta_final) :]
                            pasta_final = efetivo
                    # Destino efetivo do áudio p/ o ``--abrir-pasta``:
                    # além da pasta da playlist, a pasta FINAL de cada
                    # álbum com faixa pronta (devin-ai #158).
                    if pasta_final not in result.pastas_extras:
                        result.pastas_extras.append(pasta_final)
                    # Canvas uma vez por álbum, só depois das faixas do
                    # lote publicadas (não ocupa o espaço das seguintes).
                    # Playlist comum não grava: nome colidiria entre álbuns.
                    await self._salvar_canvas(pasta_final, album_item)
        try:
            await self._descarregar_report()
            await self._descarregar_indice()
            await postprocess.finalize_report(folder, completo=result.ok)
            agregado_playlist = agregado_resultado(result)
            postprocess.atualizar_qualidade_report(
                folder,
                dict_agregado(agregado_playlist),
                {
                    str(t.track_id): dict_qualidade(garantir_qualidade(t), tier=t.quality)
                    for t in result.tracks
                    if t.success and t.item_kind == "faixa"
                },
            )
        except Exception:
            logger.debug("Falha ao finalizar o relatório", exc_info=True)
        self._print_summary(
            header_kind,
            title,
            result,
            elapsed=time.monotonic() - inicio,
        )
        if write_m3u and not self.settings.no_m3u:
            baixados = {
                item.id: res.path
                for item, res in zip(tracks, resultados_faixas, strict=False)
                if res.path and os.path.isfile(res.path)
            }
            existentes = caminhos_existentes or {}
            entradas = []
            for item in ordem_m3u if ordem_m3u is not None else tracks:
                path = baixados.get(item.id) or existentes.get(item.id)
                if path:
                    entradas.append((item, path))
            if entradas:
                await executores.rodar_concluindo("escrita", self.escrever_m3u8, folder, title, entradas)
        _emitir_concluido(
            result,
            pasta=folder,
            tipo=tipo,
            tipo_lancamento=tipo_lancamento,
            titulo=title,
            artista=creator,
            item_id=identidade_playlist,
            url=url_colecao,
            completo=result.ok,
        )
        return result

    async def download_playlist(self, uuid: str) -> AlbumResult:
        playlist = await self.api.get_playlist(uuid)
        if getattr(self.settings, "so_videos", False):
            return await self._download_playlist_videos(uuid, playlist)
        tracks = await self.api.get_playlist_tracks(uuid)
        folder = self.playlist_folder(playlist.title, uuid, playlist.creator)
        result = await self.download_playlist_tracks(
            playlist.title,
            tracks,
            folder,
            creator=playlist.creator,
            aplicar_filtros=True,
            playlist_id=uuid,
        )
        result.album_id = uuid
        return result

    def playlist_folder(self, title: str, playlist_id: str, creator: str = "") -> str:
        """Pasta de áudio da playlist (mesmo resolvedor do download)."""
        rel = caminho_playlist(
            title,
            self.settings.playlist_folder,
            playlist_id=playlist_id,
            creator=creator,
        )
        return caminho_final(self.settings.directory, rel, reutilizar_sufixo=True)

    def mix_folder(self, title: str, mix_id: str) -> str:
        """Pasta de áudio do mix: regra da playlist, raiz própria.

        O template ``playlist_folder`` é o mesmo (título/id/criador),
        mas a raiz ``Playlist`` vira ``Mix`` (template sem essa raiz
        ganha ``Mix`` na frente): mix homônimo de uma playlist nunca
        mistura as faixas nem sobrescreve o ``.m3u8`` dela, e repetir
        o mesmo mix reutiliza a pasta dele.
        """
        rel = caminho_playlist(
            title,
            self.settings.playlist_folder,
            playlist_id=mix_id,
            creator="",
        )
        partes = [parte for parte in rel.replace("\\", "/").split("/") if parte]
        if partes and partes[0].lower() == "playlist":
            partes[0] = "Mix"
        else:
            partes.insert(0, "Mix")
        return caminho_final(self.settings.directory, os.path.join(*partes), reutilizar_sufixo=True)

    async def download_mix(self, mix_id: str) -> AlbumResult:
        """Mix como coleção equivalente à playlist (``pages/mix``).

        Mesma pasta (``playlist_folder``), mesmo núcleo, mesmo resumo:
        faixas e vídeos na ordem da página, vídeos em
        ``<raiz de vídeo>/Mixes/<título>``. ``--so-videos`` ignora as
        faixas, ``--sem-videos`` ignora os vídeos (contados no
        cabeçalho, nunca sumindo em silêncio) e mix só de vídeos vai
        direto p/ a pasta de vídeos, sem pasta de áudio vazia.
        """
        mix = await self.api.get_mix(mix_id)
        pasta_videos = os.path.join(self._video_root(), "Mixes", sanitize_component(mix.title))
        sem_videos = bool(getattr(self.settings, "sem_videos", False))
        if sem_videos and not mix.tracks and not getattr(self.settings, "so_videos", False):
            # --sem-videos num mix só de vídeos: nada a baixar, e os
            # clipes NÃO são gravados contra o pedido do usuário.
            result = AlbumResult(mix_id, mix.title, "")
            result.folder = pasta_videos
            events.lancamento_iniciado(pasta_videos, "mix", mix.title, "", mix_id, 0)
            ui.warn("Mix só de vídeos: nada a baixar com --sem-videos.")
            _emitir_concluido(
                result,
                pasta=pasta_videos,
                tipo="mix",
                tipo_lancamento="Mix",
                titulo=mix.title,
                artista="",
                item_id=mix_id,
                url=_url_tidal("mix", mix_id),
                completo=False,
            )
            return result
        if getattr(self.settings, "so_videos", False) or not mix.tracks:
            return await self._download_colecao_videos(
                mix_id,
                mix.title,
                "",
                mix.videos,
                tipo="mix",
                tipo_lancamento="Mix",
                header_kind="MIX",
                folder=pasta_videos,
                faixas_ignoradas=len(mix.tracks),
            )
        videos = [] if sem_videos else mix.videos
        ordem = [item for item in mix.items if isinstance(item, Track) or not sem_videos]
        folder = self.mix_folder(mix.title, mix_id)
        header_rows: list[tuple[str, str]] = []
        if mix.subtitle:
            header_rows.append(("Subtítulo", mix.subtitle))
        header_rows.append(("Faixas", str(len(mix.tracks))))
        if videos:
            header_rows.append(("Vídeos", str(len(videos))))
        result = await self.download_playlist_tracks(
            mix.title,
            mix.tracks,
            folder,
            header_kind="MIX",
            header_rows=header_rows,
            aplicar_filtros=True,
            playlist_id=mix_id,
            videos=videos,
            ordem_itens=ordem,
            tipo="mix",
            tipo_lancamento="Mix",
            url_colecao=_url_tidal("mix", mix_id),
            pasta_videos=pasta_videos,
            videos_ignorados=len(mix.videos) if sem_videos else 0,
        )
        result.album_id = mix_id
        return result

    async def _download_playlist_videos(self, uuid: str, playlist: Any) -> AlbumResult:
        """``--so-videos`` em playlist: só os vídeos, músicas ignoradas."""
        tracks, videos = await self.api.get_playlist_items(uuid)
        return await self._download_colecao_videos(
            uuid,
            playlist.title,
            playlist.creator,
            videos,
            tipo="playlist",
            tipo_lancamento="Playlist",
            header_kind="PLAYLIST",
            folder=os.path.join(self._video_root(), "Playlists", sanitize_component(playlist.title)),
            faixas_ignoradas=len(tracks),
        )

    async def _download_colecao_videos(
        self,
        colecao_id: str,
        title: str,
        creator: str,
        videos: list[Video],
        *,
        tipo: str,
        tipo_lancamento: str,
        header_kind: str,
        folder: str,
        faixas_ignoradas: int = 0,
    ) -> AlbumResult:
        """Só os vídeos de uma coleção (playlist/mix), na pasta dela."""
        result = AlbumResult(colecao_id, title, creator)
        result.folder = folder
        # Mesmo anúncio dos outros tipos: sem iniciado/concluído o
        # Atalho/hooks não sabiam tipo/nome/destino efetivo da coleção
        # só-vídeos (o lançamento nascia da 1ª faixa, sem metadados).
        events.lancamento_iniciado(folder, tipo, title, creator, colecao_id, len(videos))
        if not videos:
            ui.warn(f"{tipo_lancamento} sem vídeos disponíveis (--so-videos).")
            _emitir_concluido(
                result,
                pasta=folder,
                tipo=tipo,
                tipo_lancamento=tipo_lancamento,
                titulo=title,
                artista=creator,
                item_id=colecao_id,
                url=_url_tidal(tipo, colecao_id),
                completo=False,
            )
            return result
        mode = self._configure_mode(len(videos))
        cabecalho_download(
            header_kind,
            [
                ("Título", title),
                ("Faixas", "0 · ignoradas (--so-videos)" if faixas_ignoradas else "0"),
                ("Vídeos", str(len(videos))),
                ("Modo", mode),
                ("Destino", folder),
            ],
        )
        inicio = time.monotonic()
        # Um job por ID de vídeo: clipe repetido na playlist disputaria
        # os mesmos temporários/final em paralelo (corrompe ou perde o
        # arquivo). As posições repetidas reaproveitam o resultado.
        unicos, posicao = self._videos_unicos(videos)
        jobs = [
            partial(
                self._download_video_one,
                video,
                folder,
                label=titulo_exibicao_de(video),
                indice=ui.format_index(posicao[str(video.id)] + 1, len(videos)),
                lancamento=(tipo, colecao_id),
                posicao_geral=ui.format_index(posicao[str(video.id)] + 1, len(videos)),
            )
            for video in unicos
        ]
        events.registrar_itens(
            folder,
            tipo,
            colecao_id,
            [
                {
                    "numero": ui.format_index(posicao[str(video.id)] + 1, len(videos)),
                    "id": video.id,
                    "titulo": titulo_exibicao_de(video),
                    "posicao_geral": ui.format_index(posicao[str(video.id)] + 1, len(videos)),
                    "tipo_item": "video",
                }
                for video in unicos
            ],
        )
        with progress.sigint_guard():
            feitos = await self._rodar_jobs(jobs, _executar_job)
        result.tracks = self._replicar_resultados_videos(videos, feitos, posicao)
        self._print_summary(header_kind, title, result, elapsed=time.monotonic() - inicio)
        _emitir_concluido(
            result,
            pasta=folder,
            tipo=tipo,
            tipo_lancamento=tipo_lancamento,
            titulo=title,
            artista=creator,
            item_id=colecao_id,
            url=_url_tidal(tipo, colecao_id),
            completo=result.ok,
        )
        return result

    async def _ffmpeg_remux_generic(
        self, src: str, dst: str, *, extra: Sequence[str] = ()
    ) -> tuple[bool, str]:
        """Remux genérico (TS->MP4) via ffmpeg; (ok, motivo quando não)."""
        info = self._info_ffmpeg()
        if not info.caminho:
            return False, info.motivo_indisponivel()
        sonda = await self._sonda_ffmpeg(info)
        motivo = sonda.motivo_faltantes("o remux de vídeo", muxers=["mp4"], demuxers=["mpegts"])
        if motivo:
            logger.debug("%s", motivo)
            return False, motivo
        async with vigiar_async("convertendo vídeo", motivo="processando"):
            resultado = await executar_async(
                [
                    info.caminho,
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    src,
                    "-c",
                    "copy",
                    *extra,
                    dst,
                ],
                timeout=FFMPEG_TIMEOUT,
                nostdin=True,
            )
        if resultado.timeout:
            logger.debug("ffmpeg (vídeo) travou por mais de %ss no remux; abortado", FFMPEG_TIMEOUT)
            await executores.rodar_concluindo("escrita", remove_quiet, dst)
            return False, f"ffmpeg passou do prazo de {FFMPEG_TIMEOUT}s no remux e foi encerrado"
        arquivo_valido = await executores.rodar(
            "scan", lambda: os.path.exists(dst) and os.path.getsize(dst) > 0
        )
        if not resultado.ok or not arquivo_valido:
            motivo = (
                motivo_feature_ausente(resultado, "o remux de vídeo")
                or f"ffmpeg falhou no remux de vídeo: {resultado.motivo_curto()}"
            )
            logger.debug("%s (código %s)", motivo, resultado.returncode)
            await executores.rodar_concluindo("escrita", remove_quiet, dst)
            return False, motivo
        return True, ""

    def video_filename(self, video: Video) -> str:
        # 🅴 é o último token do nome, depois de ano e [TIDAL ID]
        # (limpo: nenhum; [E] legado da API nunca sai).
        year = f" ({video.year})" if video.release_date else ""
        titulo_video = titulo_versao_canonico(video.title, video.version, False)
        nome = f"{video.artist_names} - {titulo_video}{year} [TIDAL ID {video.id}]"
        # Versão logo após o título (antes de ano/ID), 🅴 final.
        return stem_com_versao_e_marcador(
            sanitize_component(nome), video.title, video.version, bool(video.explicit)
        )

    async def _video_sem_destino(
        self,
        video: Video,
        dest_dir: str,
        erro: str,
        *,
        indice: str = "",
        posicao_geral: str = "",
        lancamento: tuple[str, Any] = ("", ""),
    ) -> TrackResult:
        """Vídeo que nem começa (destino indisponível): falha com evento.

        Sem o terminal, o banner/Atalho não mostrava a Falha nem
        contava a unidade -- o anel só fechava no fim do lançamento,
        parado na penúltima unidade enquanto o resto terminava."""
        events.faixa(
            dest_dir,
            indice,
            video.id,
            titulo_exibicao_de(video),
            video.artist_names,
            "falha",
            erro,
            lancamento_tipo=lancamento[0],
            lancamento_id=lancamento[1],
            posicao_geral=posicao_geral,
            tipo_item="video",
        )
        return TrackResult(video.id, titulo_exibicao_de(video), error=erro)

    async def _download_video_one(
        self,
        video: Video,
        dest_dir: str,
        *,
        album: Optional[Album] = None,
        cover: Optional[bytes] = None,
        label: Optional[str] = None,
        indice: str = "",
        lancamento: tuple[str, Any] = ("", ""),
        posicao_geral: str = "",
        capa_tarefa: Optional[asyncio.Task] = None,
    ) -> TrackResult:
        # Sem identidade explícita: vídeo do álbum é do álbum; avulso
        # é dele mesmo. Playlist só-vídeos passa ("playlist", uuid).
        if not lancamento[0]:
            lancamento = ("album", album.id) if album is not None else ("video", video.id)
        label = label or titulo_exibicao_de(video)
        if not label.startswith("[VIDEO] "):
            label = f"[VIDEO] {label}"
        with ui.bloco_faixa(indice, paralelo=self._parallel, titulo=label) as faixa:
            events.faixa_fase(
                dest_dir,
                indice,
                video.id,
                titulo_exibicao_de(video),
                "baixando",
                lancamento_tipo=lancamento[0],
                lancamento_id=lancamento[1],
                posicao_geral=posicao_geral,
                tipo_item="video",
            )
            from tidal_dl.nucleo.diario import chave_segura

            chave_diario = chave_segura("video", video.id, album.id if album else "")
            await self._diario_decisao_download(chave_diario)
            trava = self._video_locks.setdefault((os.path.abspath(dest_dir), str(video.id)), asyncio.Lock())
            async with trava:
                result = await self._download_video_inner(
                    video,
                    dest_dir,
                    album=album,
                    cover=cover,
                    label=label,
                    indice=indice,
                    lancamento=lancamento,
                    posicao_geral=posicao_geral,
                    capa_tarefa=capa_tarefa,
                )
            await self._diario_registrar_download(chave_diario, result)
            result.indice = indice
            faixa.concluir(label, sucesso=result.success)
            events.faixa(
                dest_dir,
                indice,
                video.id,
                titulo_exibicao_de(video),
                video.artist_names,
                "concluido" if result.success else "falha",
                events.MOTIVO_EXISTENTE if result.skipped else result.error,
                lancamento_tipo=lancamento[0],
                lancamento_id=lancamento[1],
                posicao_geral=posicao_geral,
                tipo_item="video",
            )
            return result

    async def _download_video_inner(
        self,
        video: Video,
        dest_dir: str,
        *,
        album: Optional[Album] = None,
        cover: Optional[bytes] = None,
        label: str = "",
        indice: str = "",
        lancamento: tuple[str, Any] = ("", ""),
        posicao_geral: str = "",
        capa_tarefa: Optional[asyncio.Task] = None,
    ) -> TrackResult:
        result = TrackResult(video.id, titulo_exibicao_de(video))
        tmp = os.path.join(dest_dir, f"{TMP_PREFIX}{video.id}.video")
        # Vídeo conta no mesmo orçamento das faixas: vaga de rede p/
        # resolver/baixar HLS e vaga de pós p/ remux/tags. Antes o
        # vídeo do álbum rodava fora dos semáforos, somando conexões
        # além do orçamento declarado.
        sem_rede, sem_pos = self._sem_rede, self._sem_pos
        rede_presa = pos_presa = False
        try:
            # Isolamento por item (igual ao qobuz): criar a pasta e o
            # dedup dentro do try -- EPERM aqui é falha deste vídeo
            # (resumo + [INCOMPLETE] no álbum), não a morte do álbum.
            await executores.rodar_concluindo("escrita", os.makedirs, dest_dir, exist_ok=True)
            base = self.video_filename(video)
            registro_sem_arquivo = False
            if self.db_path and not getattr(self.settings, "force_download", False):
                # Registro cru antes do is_downloaded (que descarta
                # caminho sumido): ele prova que o vídeo já foi baixado
                # e o arquivo pode ter sido movido pelo organize.
                registro = await executores.rodar("pos", dbm.get_record, self.db_path, video.id, "video")
                registro_sem_arquivo = bool(registro and registro.get("saved_path"))
                saved = await dbm.a_is_downloaded(self.db_path, video.id, "video")
                if saved and await executores.rodar("scan", os.path.isfile, saved):
                    ui.skip(f"Pulando: {label} (já existe)")
                    return TrackResult(
                        video.id,
                        titulo_exibicao_de(video),
                        success=True,
                        skipped=True,
                        path=saved,
                    )
            # Defesa (devin PR #163): arquivo já no destino com o mesmo
            # TIDALVIDEOID (ex.: organize moveu e o banco apontava p/ o
            # caminho antigo) é reaproveitado, nunca sobrescrito.
            esperado = os.path.join(dest_dir, f"{base}.mp4")
            if (
                registro_sem_arquivo
                and not getattr(self.settings, "force_download", False)
                and os.path.isfile(esperado)
                and not os.path.islink(esperado)
            ):
                try:
                    from mutagen.mp4 import MP4 as _MP4

                    _tags: Any = _MP4(esperado).tags or {}
                    _valor = _tags.get("----:com.apple.iTunes:TIDALVIDEOID")
                    if isinstance(_valor, (list, tuple)):
                        _valor = _valor[0] if _valor else None
                    if isinstance(_valor, bytes):
                        _valor = _valor.decode("utf-8", "replace")
                except Exception:
                    _valor = None
                if str(_valor or "").strip() == str(video.id):
                    if self.db_path:
                        await dbm.a_mark_downloaded(
                            self.db_path, video.id, "video", quality=0, saved_path=esperado
                        )
                    ui.skip(f"Pulando: {label} (já existe)")
                    return TrackResult(
                        video.id,
                        titulo_exibicao_de(video),
                        success=True,
                        skipped=True,
                        path=esperado,
                    )
            if not video.available:
                raise NonStreamable("vídeo indisponível na sua região/conta")
            if sem_rede is not None:
                await sem_rede.acquire()
                rede_presa = True
            # Teto configurado (padrão HIGH); fallback só p/ baixo,
            # com allow_quality_fallback, nunca acima do config. A
            # seleção da variante entra no laço: master do teto só com
            # áudio separado desce p/ a qualidade com áudio embutido.
            teto = self.settings.video_quality
            candidatas = ["HIGH", "MEDIUM", "LOW"]
            candidatas = candidatas[candidatas.index(teto) :]
            if not self.settings.allow_quality_fallback:
                candidatas = candidatas[:1]
            top_url = ""
            qualidade_pedida = teto
            playlist = None
            for indice_q, candidata in enumerate(candidatas):
                try:
                    top_url, qualidade_pedida = await resolve_video_playback(
                        self.api, video.id, candidata, allow_fallback=False
                    )
                    playlist = await hls.resolve_media_playlist(self.api.http, top_url, qualidade_pedida)
                    break
                except ManifestError:
                    raise  # manifesto ilegível não é qualidade indisponível
                except (hls.SemAudioMuxado, ForbiddenError, NonStreamable, PreviewOnly):
                    # Indisponível nesta qualidade (sem manifest, só
                    # prévia ou só áudio separado): desce, se houver.
                    if indice_q == len(candidatas) - 1:
                        raise
                    continue
            assert playlist is not None
            if qualidade_pedida != teto:
                ui.warn(
                    f"Vídeo indisponível em {teto}; "
                    f"baixando em {qualidade_pedida} (melhor disponível no teto)."
                )

            def warn_retry(number: int, exc: BaseException) -> None:
                ui.warn(f"Falha de rede. Tentativa {number + 1}/{self.settings.retries} para {label} ({exc})")

            ui.progress(ui.tail(f"Baixando: {label}", f"{len(playlist.segments)} segmentos"))
            inicio = time.monotonic()
            bar_on = self.settings.progress_bar and not self._parallel

            def ao_progresso(_bytes: int, prontos: int, total_seg: int) -> None:
                vigia.pulso()  # segmento de vídeo = sinal de vida (vigia do Atalho)
                progresso_bytes.registrar(tmp, prontos, total_seg)

            with progress.track_bar(len(playlist.segments), " ↪️", unit="seg", enabled=bar_on) as bar:
                try:
                    stats = await hls.download_hls(
                        self.api.http,
                        top_url,
                        tmp,
                        quality=qualidade_pedida,
                        retries=self.settings.retries,
                        sleep=self._sleep,
                        bar=bar,
                        on_retry=warn_retry,
                        abort_check=progress.abort_event.is_set,
                        playlist=playlist,
                        on_progress=ao_progresso,
                        # Mesma janela/orçamento dos segmentos DASH.
                        segment_workers=self._segmentos_efetivos(),
                        orcamento_bytes=self._orcamento_janela(),
                        # Pulso por chunk recebido (limite de banda +
                        # janela: segmento gravado demora, vigia não).
                        on_activity=vigia.pulso,
                    )
                finally:
                    progresso_bytes.concluir(tmp)  # sai da conta do anel do Atalho
            if rede_presa and sem_rede is not None:
                sem_rede.release()
                rede_presa = False
            if sem_pos is not None:
                await sem_pos.acquire()
                pos_presa = True

            final = caminho_final(dest_dir, f"{base}.mp4")
            backup_video = ""
            if getattr(self.settings, "force_download", False) and os.path.isfile(final):
                # --force: original guardado até tags/sidecar passarem.
                backup_video = final + ".~backup"
                await executores.rodar_concluindo("escrita", os.replace, final, backup_video)
            if stats["fragmented"]:
                await executores.rodar_concluindo("escrita", os.replace, tmp, final)
            else:
                events.faixa_fase(
                    dest_dir,
                    indice,
                    video.id,
                    titulo_exibicao_de(video),
                    "convertendo",
                    lancamento_tipo=lancamento[0],
                    lancamento_id=lancamento[1],
                    posicao_geral=posicao_geral,
                    tipo_item="video",
                )
                # TS sempre vira MP4, independente de ffmpeg e do
                # --remux (que é do FLAC): remux em Python puro
                # primeiro, ffmpeg como plano B; sem os dois, o item
                # falha em vez de entregar .ts como final.
                remuxed = os.path.join(dest_dir, f"{TMP_PREFIX}remux_{video.id}.mp4")
                erro_python = ""
                try:
                    await executores.rodar("pos", ts_mp4.remux_ts_mp4, tmp, remuxed)
                except Exception as exc:
                    erro_python = str(exc)
                    await executores.rodar_concluindo("escrita", remove_quiet, remuxed)
                    ok_ffmpeg, motivo_ffmpeg = await self._ffmpeg_remux_generic(tmp, remuxed)
                    if not ok_ffmpeg:
                        raise DownloadError(
                            "não foi possível converter o vídeo TS para MP4 "
                            f"(Python puro: {erro_python}; ffmpeg: {motivo_ffmpeg})"
                        ) from exc
                await executores.rodar_concluindo("escrita", os.replace, remuxed, final)
                await executores.rodar_concluindo("escrita", remove_quiet, tmp)

            # Mesma regra do áudio: falha ao gravar tags/sidecar não
            # conta sucesso nem entra no banco; o vídeo sai do nome
            # final (.incompleto) p/ a retomada baixar de novo.
            falhas_pos: list[str] = []
            if final.endswith(".mp4"):
                events.faixa_fase(
                    dest_dir,
                    indice,
                    video.id,
                    titulo_exibicao_de(video),
                    "tags",
                    lancamento_tipo=lancamento[0],
                    lancamento_id=lancamento[1],
                    posicao_geral=posicao_geral,
                    tipo_item="video",
                )
                # Capa única do álbum aguardada só nas tags, com o
                # vídeo já baixado/remuxado (largada não espera capa).
                if capa_tarefa is not None:
                    cover, _origem_capa = await self._aguardar_capa(capa_tarefa)
                try:
                    await executores.rodar(
                        "pos",
                        metadata.tag_video_file,
                        final,
                        video,
                        album=album,
                        # --no-embed-art vale p/ vídeo também: a capa
                        # buscada p/ o cover.jpg não entra no MP4.
                        cover=cover if self.settings.embed_art else None,
                    )
                except Exception as exc:
                    falhas_pos.append(f"falha ao gravar tags do vídeo ({exc})")
            else:
                sidecar = {
                    "title": titulo_exibicao_de(video),
                    "artist": video.artist_names,
                    "album": titulo_exibicao_de(album) if album else "",
                    "album_artist": album.album_artist if album else "",
                    "release_date": album.release_date if album else video.release_date,
                    "tidal_video_id": video.id,
                }
                try:
                    # Fora do laço e atômico: cancelamento não deixa
                    # sidecar truncado fingindo completo.
                    await executores.rodar_concluindo(
                        "escrita", _gravar_json_atomico, final + ".json", sidecar
                    )
                except OSError as exc:
                    await executores.rodar_concluindo("escrita", remove_quiet, final + ".json")
                    falhas_pos.append(f"falha ao gravar o sidecar do vídeo ({exc})")
            if falhas_pos and backup_video and os.path.isfile(backup_video):
                # Pós falhou: original volta, novo vira .incompleto.
                guardado = final + ".incompleto"
                try:
                    await executores.rodar_concluindo("escrita", os.replace, final, guardado)
                    await executores.rodar_concluindo("escrita", os.replace, backup_video, final)
                    detalhe = "vídeo original restaurado; novo guardado como .incompleto"
                except OSError as exc:
                    detalhe = f"não foi possível restaurar o vídeo ({exc})"
                raise DownloadError("; ".join(falhas_pos) + f" ({detalhe}; rode de novo para retomar)")
            if backup_video:
                await executores.rodar_concluindo("escrita", remove_quiet, backup_video)
            if falhas_pos:
                guardado = final + ".incompleto"
                try:
                    await executores.rodar_concluindo("escrita", os.replace, final, guardado)
                    detalhe = f"vídeo guardado como {os.path.basename(guardado)}"
                except OSError as exc:
                    detalhe = f"não foi possível renomear o vídeo ({exc})"
                raise DownloadError("; ".join(falhas_pos) + f" ({detalhe}; rode de novo para retomar)")
            result.success = True
            result.path = final
            # Qualidade REAL da variante baixada (resolução/banda do
            # master), nunca o teto configurado como se fosse dela.
            variante = playlist.variant
            result.quality = (
                variante.rotulo_qualidade if variante and variante.rotulo_qualidade else qualidade_pedida
            )
            result.file_format = "MP4"
            result.size_bytes = int(stats["bytes"])
            result.elapsed = time.monotonic() - inicio
            ui.done(
                ui.tail(
                    f"Concluído: {label}",
                    ui.join_meta(
                        ui.stats_text(result.size_bytes, result.elapsed, result.size_bytes),
                        result.file_format,
                        result.quality,
                    ),
                )
            )
            if self.db_path:
                await dbm.a_mark_downloaded(
                    self.db_path,
                    video.id,
                    "video",
                    quality=0,
                    saved_path=final,
                    file_format=result.file_format,
                    artist=video.artist_names,
                    title=titulo_exibicao_de(video),
                    release_date=video.release_date,
                )
        except PreviewOnly as exc:
            # Vídeo só-prévia NÃO derruba o álbum (antes era FATAL e
            # levava as faixas junto): vira falha do item, com aviso --
            # o álbum fecha [INCOMPLETE] e o resumo conta o vídeo.
            result.error = str(exc) or type(exc).__name__
            ui.warn(f"{label}: {result.error} O vídeo fica pendente; o resto do álbum continua.")
            logger.debug("vídeo %s só prévia", video.id, exc_info=True)
            remove_quiet(tmp)
        except AuthenticationError:
            remove_quiet(tmp)
            raise
        except asyncio.CancelledError:
            remove_quiet(tmp)
            raise
        except Exception as exc:
            result.error = str(exc) or type(exc).__name__
            ui.error(f"{label}: {result.error}")
            logger.debug("falha ao baixar vídeo %s", video.id, exc_info=True)
            remove_quiet(tmp)
        finally:
            if rede_presa and sem_rede is not None:
                sem_rede.release()
            if pos_presa and sem_pos is not None:
                sem_pos.release()
        return result

    async def _download_video(self, video_id: Any) -> AlbumResult:
        video = await self.api.get_video(video_id)
        if getattr(self.settings, "sem_videos", False):
            ui.warn(f"Vídeo ignorado (--sem-videos): {titulo_exibicao_de(video)}")
            return AlbumResult(video.id, titulo_exibicao_de(video), video.artist_names)
        result = AlbumResult(video.id, titulo_exibicao_de(video), video.artist_names)
        # Destino igual ao do álbum quando conhecido; sem álbum, pasta
        # do artista principal. Nunca solto na raiz de vídeos (decisão
        # do Eduardo, 2026-12-24) — vale direto, fila, retry e delegado,
        # pois todos caem aqui.
        album = await self._album_do_video(video)
        video_dir = self.album_video_folder(album) if album else self.artist_video_folder(video)
        result.folder = video_dir
        try:
            # Pasta antes do cabeçalho; erro nomeando o caminho (EPERM
            # do a-Shell não sai pelado depois da caixa).
            await executores.rodar_concluindo("escrita", os.makedirs, video_dir, exist_ok=True)
        except OSError as exc:
            erro = (
                f"Não consegui criar a pasta de vídeo em {video_dir}: "
                f"{exc}. Confira `video_directory` no config.ini "
                f"({self.settings.video_directory}) -- no a-Shell ela "
                "tem que ficar dentro de ~/Documents."
            )
            ui.error(erro)
            falha = TrackResult(video.id, titulo_exibicao_de(video), error=erro)
            falha.item_kind, falha.item_index, falha.item_total = (
                "vídeo",
                1,
                1,
            )
            result.tracks = [falha]
            _emitir_concluido(
                result,
                pasta=video_dir,
                tipo="video",
                tipo_lancamento="Video",
                titulo=titulo_exibicao_de(video),
                artista=video.artist_names,
                item_id=video.id,
                url=_url_tidal("video", video.id),
                completo=False,
            )
            return result
        # Busca da capa em fundo já; o finalizador (linha única)
        # nasce depois do painel e a largada o espera com prazo.
        cover = None
        capa_tarefa: Optional[asyncio.Task] = None
        capa_finalizador: Optional[asyncio.Task] = None
        if album is not None:
            capa_tarefa = asyncio.ensure_future(self._capa_com_origem(album, self.settings.embedded_art_size))
        mode = self._configure_mode(1)
        linhas_cabecalho = [
            ("Título", titulo_exibicao_de(video)),
            ("Artista", video.artist_names),
        ]
        if album is not None:
            linhas_cabecalho.append(("Álbum", titulo_exibicao_de(album)))
        linhas_cabecalho += [
            ("Ano", str(video.year or "?")),
            ("Qualidade", self.settings.video_quality),
            ("Modo", mode),
            ("Destino", video_dir),
        ]
        ui.header("VÍDEO", linhas_cabecalho)
        events.lancamento_iniciado(
            os.path.join(video_dir, self.video_filename(video)),
            "video",
            titulo_exibicao_de(video),
            video.artist_names,
            video.id,
            1,
        )
        inicio = time.monotonic()
        # Vídeo avulso também sob o guard: limpa abort_event de uma
        # operação anterior no mesmo processo (fila) e instala o
        # handler de Ctrl+C, como álbum/faixa/playlist já faziam.
        if album is not None and capa_tarefa is not None:
            capa_finalizador = asyncio.ensure_future(
                self._finalizar_capa(capa_tarefa, album, pasta_cover=video_dir)
            )
            await self._aguardar_capa_antes_audio(capa_finalizador, album)
        with progress.sigint_guard():
            track_result = await self._download_video_one(
                video,
                video_dir,
                album=album,
                cover=cover,
                indice=ui.format_index(1, 1),
                lancamento=("video", video.id),
                capa_tarefa=capa_tarefa,
            )
        if capa_finalizador is not None:
            with contextlib.suppress(Exception):
                await capa_finalizador
        result.tracks = [track_result]
        result.skipped = track_result.skipped
        if track_result.path:
            # Já existia (ex.: solto de antes desta organização): a
            # pasta efetiva é a do arquivo, p/ resumo/abrir-pasta não
            # apontarem p/ um destino onde nada foi gravado. Mover o
            # antigo é do organize retroativo.
            result.folder = os.path.dirname(track_result.path)
        track_result.item_kind, track_result.item_index, track_result.item_total = "vídeo", 1, 1
        self._print_summary(
            "VÍDEO",
            titulo_exibicao_de(video),
            result,
            elapsed=time.monotonic() - inicio,
            artista=video.artista_principal_pasta,
        )
        _emitir_concluido(
            result,
            pasta=track_result.path or video_dir,
            tipo="video",
            tipo_lancamento="Video",
            titulo=titulo_exibicao_de(video),
            artista=video.artist_names,
            item_id=video.id,
            url=_url_tidal("video", video.id),
            completo=result.ok,
        )
        return result
