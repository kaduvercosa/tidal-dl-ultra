"""Comando ``tags`` retroativo completo: retagueia pela API do Tidal.

Equivalente ao ``tags`` do qobuz-dl-ultra: varre FLAC/MP3/M4A, identifica
cada faixa pelos IDs já gravados (``TIDALTRACKID`` ou a link tag/COMMENT
``Faixa Tidal: https://tidal.com/track/<id>``; só com ``TIDALALBUMID``,
casa número/disco ou título dentro do álbum), consulta o cliente
existente (``TidalAPI.get_track``/``get_album`` -- nenhum endpoint novo)
e remonta o dicionário inteiro com ``metadata.build_tags``, gravando pelo
núcleo compartilhado. Salvaguardas iguais às do qobuz: ``--dry-run``
(diff por campo), ``--max-workers`` (máximo efetivo 3), ``--resume``/
``--incremental`` (progresso por pasta) e undo (``--undo``/``--undo-list``/
``--no-undo``/``--undo-force``, diário ao lado do config; ver
``retro_journal``).

Três modos, como no qobuz (``tags``, ``tags --tags-only``,
``tags --covers-only``; ``--both`` é o padrão explícito): o padrão
regrava as tags e troca a capa embutida quando a Apple/iTunes valida
uma de resolução maior (mesma busca/prova de identidade do download,
via ultra-core; ``--force-covers`` troca sempre que houver candidata
validada, sem comparar). ``--tags-only`` pode consultar metadados Apple
para o gênero, mas não baixa nem altera a capa; ``--covers-only`` não
regrava tag de metadado nenhuma
(só a imagem, o ``COVER_SOURCE`` e as linhas de capa/links Apple do
COMMENT). Sem login, com ``--offline`` ou sem ID identificável, a capa
não é pesquisada (sem o álbum da API não há prova de identidade; o
qobuz exige login no ``tags`` inteiro -- aqui a degradação local de
sempre continua valendo para as tags). Vocabulário alheio (Qobuz/
desconhecidas) é preservado pelo núcleo; letras existentes ficam
(quem mexe em letra é o ``lyrics``). A exibição é em streaming
(desenho aprovado em vídeo, igual nos três programas): uma
pré-varredura leve lê os IDs gravados e ordena os índices por álbum
(ordem de primeira aparição; dentro, disco/faixa), mas cada bloco sai
com flush assim que o arquivo conclui -- também com API, sem esperar
o álbum fechar -- com flush na ordem certa por álbum/faixa (paralelo bufferiza),
com a emissão serializada e o índice ``[03/16]`` da posição no lote.
O painel ÁLBUM sai uma vez, junto do primeiro item concluído do grupo
(Título/Artista/Tipo/Faixas N de M/Gênero com a fonte/Capa
reaproveitada com aviso único; tela estreita, painel curto), e quem
não tem ID ganha o painel ``SEM ID DO TIDAL`` no primeiro item dele.
Sem bloco há 5 s, uma linha viva transitória no stderr mostra
etapa/provedor/tempo (e o teto, quando há, ex.: capa Apple 30 s) e
some no bloco seguinte, sem linha permanente de demora; ``--quiet``,
Atalho e JSON não recebem a apresentação nem a viva. Sem ID e capa
não achada são atenção amarela. ``--offline``/sem login não mostra
painel nem busca nada, só converte o existente. O gênero é
posto de verdade nos modos padrão e ``--tags-only``: fonte faixa Tidal
-> álbum Tidal -> Apple (vários, sem repetir, ordem da fonte),
substituindo o existente; ``multi_tags`` ligado grava valores separados
(FLAC ``GENRE`` repetido, MP3 ``TCON`` multivalorado ID3 v2.4, M4A
``©gen`` multivalorado) e desligado o texto único ``"Rock, Pop"``. Se
nenhuma fonte traz gênero, o válido existente fica (vazio nunca apaga;
offline/sem ID ele só é convertido conforme o ``multi_tags``) e
sentinelas como ``None`` são removidas, salvo ``no_genre_tag`` (remove)
e ``--covers-only`` (não toca no gênero, painel aparece mesmo assim).
ReplayGain de álbum
existente fica (só o manifesto de playback o traz, e retaguear não baixa
áudio). ReplayGain/peak zero da API v1 contam como ausência no retag.
Campo factual que a API devolve vazio/ausente (BPM, ISRC,
BARCODE, COPYRIGHT, LABEL, DATE, totais, RELEASETYPE, MEDIATYPE, sorts,
IDs, ReplayGain de faixa) NÃO apaga o valor existente: ausência
preserva, só valor novo substitui -- igual ao qobuz. Exceção de
ordenação: ``TITLESORT``/``ALBUMSORT`` são cópia exata do
``TITLE``/``ALBUM`` que fica no arquivo (API, ou local quando a API
não traz título/álbum; na normalização local, o do arquivo) -- código
antigo errado/duplicado ou só em representação velha
(``TXXX:<campo>``/freeform) é corrigido/migrado, senão o player
ordena pela letra errada (ex.: "Die" como artigo alemão) p/ sempre.
Toggle de título ligado remove título e sort juntos; vazio nunca
apaga o sort existente. ``--covers-only`` não toca em metadado, sort
inclusive. Remoção automática
só nos booleanos explícito/coletânea (ausência é o valor) e no ``YEAR``
quando há ``DATE``. Sem mudança real de valor (e sem troca de capa) o
arquivo não é regravado: o diff parte do que já está no arquivo e
modela a preservação do núcleo, então campo preservado (ex.:
``COVER_SOURCE`` com a capa mantida) não vira diff fantasma nem
regravação à toa. Os toggles ``no_*_tag``/``no_link_tags``/``no_album_url_tag`` do
config.ini valem aqui como no download: campo desligado não é regravado
e o valor velho sai do arquivo (ver ``_campos_desligados``). O
``multi_value_tags`` também vale (flag ``--multi-tags``/
``--no-multi-tags`` por execução, por cima do config, igual ao qobuz):
ligado, artista e gêneros viram valores múltiplos no próprio campo;
desligado, texto único ``"A, B"`` -- inclusive na normalização local,
que antes dividia sempre. O COMMENT tem
endereço fixo por categoria/slot (``tidal_dl.tags.comentario``:
cabeçalho só no painel, slot vazio colapsa, notas na categoria 08): o
existente é preservado por slot (ele registra a qualidade ENTREGUE no
download, que o retroativo não conhece), só ganhando nos slots 04 os
links do serviço que faltarem e trocando 05/06 quando capa/links Apple
novos entram; sem COMMENT, um é montado sem alegar qualidade entregue
(fragmento parcial antigo ganha a espinha que faltar, no lugar certo).
Decisão do Eduardo (2026-12-23): este modo retroativo ``tags`` FORÇA a
ordem canônica mesmo quando a única mudança é reordenar -- COMMENT
fora de ordem, sem nenhum valor novo, regrava canônico (nota vai para
08, duplicata de slot fica a primeira, slot vazio colapsa, texto
legado preservado); a segunda execução, já canônica, não muda nada.
Vale no caminho pela API e na normalização local/offline/sem ID. O
``--covers-only`` continua sem regravar metadado: só troca 05/06 no
lugar quando há capa/links Apple novos, sem regravar só p/ reordenar.

Sem login, com ``--offline`` ou sem ID identificável, o arquivo cai na
normalização local da fatia mínima anterior (sem rede: multivalorado,
número/total, link tags do COMMENT) -- nada é inventado e o relatório
separa quem foi retagueado pela API de quem só normalizou.

``--continuous-track-numbers`` (ou ``continuous_track_numbers = true``
no config.ini) numera 1..N em álbum multi-disco, como no download e no
qobuz: só com a lista completa de faixas do álbum vinda da API
(``len == number_of_tracks``); lista parcial, disco único ou
normalização local mantêm a numeração por disco -- número não se
inventa. ``DISCNUMBER``/``DISCTOTAL`` continuam gravados. Sem a
contínua, o ``TRACKTOTAL`` é por disco em todos os caminhos (download
de álbum/faixa avulsa/playlist/``--playlist-as-albums``, ``--tag-only``
e este retroativo): multi-disco busca a lista completa do álbum e
conta as faixas do disco; sem a lista completa o total é
omitido/preservado, nunca o total do álbum disfarçado de total do
disco. Com a contínua valendo, ``TRACKTOTAL`` é o total do álbum.

``--suggest-names`` e ``--report [ARQUIVO]`` são só leitura (sem login,
sem rede), como no qobuz: ver ``name_suggest`` e ``library_report``.

``.mp4`` fica fora: aqui é contêiner de vídeo (ver ``tag_video_file``),
não faixa de áudio para retaguear.
"""

from __future__ import annotations

import asyncio
import copy
import inspect
import logging
import math
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from tidal_dl import ui
from tidal_dl.api.genre_lookup import GenreLookup, generos_validos
from tidal_dl.auxiliares import executores
from tidal_dl.auxiliares.marcador_explicito import (
    evidencia_explicita,
    gravar_atomico,
    preparar_temporario,
    renomear_so_marcador,
    titulo_com_marcador,
    titulo_exibicao_de,
)
from tidal_dl.tags.metadata import (
    CAMPOS_BOOLEANOS,
    CAMPOS_ORDENACAO,
    campos_desligados,
    completar_sort_fonte_local,
    estado_ordenacao,
    gravar_tags_com_ordenacao,
    snapshot_ordenacao,
    vocabulario_tidal,
)

# Nome histórico interno; o mapa de toggles mora em metadata (download e
# retroativo removem os mesmos campos de arquivo existente).
_campos_desligados = campos_desligados
logger = logging.getLogger(__name__)

EXTENSOES = {".flac", ".mp3", ".m4a"}

# Campos que a normalização local regrava: os que o núcleo sabe traduzir
# para cada contêiner mais o vocabulário do Tidal. Fora da lista = não
# mencionado = preservado intacto pelo núcleo.
CAMPOS_NORMALIZADOS = frozenset(
    {
        "TITLE",
        "ARTIST",
        "ALBUMARTIST",
        "ALBUM",
        "GENRE",
        "TRACKNUMBER",
        "TRACKTOTAL",
        "DISCNUMBER",
        "DISCTOTAL",
        "DATE",
        "YEAR",
        "ISRC",
        "BARCODE",
        "COPYRIGHT",
        "BPM",
        "LYRICS",
        "UNSYNCEDLYRICS",
        "LYRICS_TTML",
        "COMMENT",
        "COMPOSER",
        "LABEL",
        "CONDUCTOR",
        "LYRICIST",
        "PERFORMER",
        "WORK",
        "MEDIATYPE",
        "ENCODER",
        "LANGUAGE",
        "ARTISTSORT",
        "ALBUMARTISTSORT",
        "ALBUMSORT",
        "TITLESORT",
        "COMPILATION",
        "ITUNESADVISORY",
        "EXPLICIT",
        "RATING",
        "RELEASETYPE",
        "COVER_SOURCE",
        "LYRICS_SOURCE",
        "LYRICS_LANG",
        "LYRICS_BILINGUAL",
        "REPLAYGAIN_TRACK_GAIN",
        "REPLAYGAIN_TRACK_PEAK",
        "REPLAYGAIN_ALBUM_GAIN",
        "REPLAYGAIN_ALBUM_PEAK",
        "TIDALTRACKID",
        "TIDALALBUMID",
        "MUSICBRAINZ_TRACKID",
        "MUSICBRAINZ_ALBUMID",
        "MUSICBRAINZ_ARTISTID",
    }
)

# Campos que a remontagem pela API pode substituir quando traz valor
# novo. Ausência/vazio na API NÃO apaga o valor existente (campo factual
# preserva, igual ao qobuz); remoção automática só nos booleanos de
# CAMPOS_BOOLEANOS (explícito/coletânea: ausência é o valor) e no YEAR
# quando há DATE. Fora daqui, o arquivo também preserva o que tem
# (letra, gênero, ReplayGain de álbum, vocabulário alheio).
CAMPOS_DA_API = frozenset(
    {
        "TITLE",
        "ARTIST",
        "ALBUMARTIST",
        "ALBUM",
        "TRACKNUMBER",
        "TRACKTOTAL",
        "DISCNUMBER",
        "DISCTOTAL",
        "DATE",
        "ISRC",
        "BARCODE",
        "COPYRIGHT",
        "LABEL",
        "BPM",
        "ITUNESADVISORY",
        "EXPLICIT",
        "RATING",
        "RELEASETYPE",
        "MEDIATYPE",
        "COMPILATION",
        "ARTISTSORT",
        "ALBUMARTISTSORT",
        "TITLESORT",
        "ALBUMSORT",
        "GENRE",
        "TIDALTRACKID",
        "TIDALALBUMID",
        "REPLAYGAIN_TRACK_GAIN",
        "REPLAYGAIN_TRACK_PEAK",
    }
)

_RE_TRACK_URL = re.compile(r"tidal\.com/(?:browse/)?track/(\d+)")
_RE_ALBUM_URL = re.compile(r"tidal\.com/(?:browse/)?album/(\d+)")


def _opcoes(settings: Any, remover: frozenset = frozenset(), *, preservar_desligados: bool = False):
    """``OpcoesTags`` do retroativo: remoção + link tags + multi-tags.

    Multi-tags desligado (padrão) passa ``multi_value_fields`` vazio,
    como o download (``metadata._opcoes_download``): o núcleo não quebra
    ``"A, B"`` por conta própria, nem na normalização local nem na
    remontagem pela API. Ligado, vale o padrão do núcleo (divide os
    campos multivalorados), igual ao qobuz.
    """
    from ultra_core.tags import (  # noqa: PLC0415
        CAMPOS_MULTI_VALOR_PADRAO,
        NOMES_COM_VIRGULA_PADRAO,
        OpcoesTags,
    )

    from tidal_dl.configuracao.settings import nomes_com_virgula  # noqa: PLC0415

    multi = bool(getattr(settings, "multi_value_tags", False))
    if preservar_desligados:
        # --covers-only preserva metadado (toggle de título não apaga
        # TITLE/ALBUM/sort); a derivação de link segue ligada só p/ a
        # tag Apple acompanhar o COMMENT na representação do formato
        # (WXXX no MP3), com vocabulário reduzido na gravação -- link
        # Tidal ativo gravado só em tag (sem COMMENT) não some, e link
        # desativado por toggle sai (remover_chaves abaixo).
        from tidal_dl.tags.metadata import vocabulario_tidal  # noqa: PLC0415

        links_desligados = _campos_desligados(settings) & set(vocabulario_tidal().campos_link)
        remover_chaves = frozenset(remover) | links_desligados
    else:
        remover_chaves = frozenset(remover) | _campos_desligados(settings)
    from tidal_dl.tags.metadata import kwargs_letra_opcoes  # noqa: PLC0415

    return OpcoesTags(
        multi_value_fields=CAMPOS_MULTI_VALOR_PADRAO if multi else frozenset(),
        nomes_com_virgula=frozenset(NOMES_COM_VIRGULA_PADRAO) | frozenset(nomes_com_virgula(settings)),
        remover_chaves=remover_chaves,
        aplicar_link_tags=not getattr(settings, "no_link_tags", False),
        **kwargs_letra_opcoes(OpcoesTags, settings),
    )


def _snapshot(diario: Any, path: str, antes: dict) -> Any:
    """Snapshot de undo com canônica mandando (ver snapshot_ordenacao)."""
    return diario.snapshot(path, snapshot_ordenacao(path, antes))


def resolve_mode(covers_only: bool = False, tags_only: bool = False) -> str:
    """'both' (padrão), 'tags' (só tags) ou 'covers' (só capas), como o qobuz."""
    if covers_only and tags_only:
        raise ValueError("covers_only e tags_only são excludentes")
    return "covers" if covers_only else "tags" if tags_only else "both"


def _force_covers_requested(args: Any) -> bool:
    """Somente a opção explícita autoriza trocar capa sem comparação."""
    return bool(getattr(args, "force_covers", False))


def _retomada_tags(args: Any) -> tuple[bool, bool]:
    """`--force` invalida checkpoint para reaplicar tags ao lote inteiro."""
    force_tags = bool(getattr(args, "force_tags", False))
    return (
        bool(getattr(args, "resume", False)) and not force_tags,
        bool(getattr(args, "incremental", False)) and not force_tags,
    )


@dataclass
class ResultadoArquivo:
    path: str
    rotulo: str = ""
    mudancas: list[str] = field(default_factory=list)
    diffs: list = field(default_factory=list)  # DiffCampo do desenho único
    fonte: str = "local"  # "api" | "local" (normalização sem rede)
    status: str = "ok"  # ok | sem_id | falha (p/ progresso/resume)
    # Desfecho da capa (modos both/covers): replaced | kept | kept_shape |
    # no_compare | not_found | download_failed | embed_failed | error |
    # not_searched -- mesmos códigos do retro_tags do qobuz.
    capa_outcome: str = "not_searched"
    capa_detalhe: str = ""
    capa_trocada: bool = False
    replaygain_detalhe: str = ""
    gravado: bool = True  # False = sem mudança real: arquivo intacto
    # Painel ÁLBUM do agrupamento por álbum (desenho aprovado): dados do
    # álbum resolvido (API) ou das tags locais, posição [01/12]/[CD1
    # 01/10] e o gênero com a fonte dele (Tidal/Apple/arquivo).
    album_id: Optional[int] = None
    album_titulo: str = ""
    album_artista: str = ""
    album_tipo: str = ""
    album_total_faixas: int = 0
    posicao: str = ""
    generos: list[str] = field(default_factory=list)
    genero_fonte: str = ""  # Tidal | Apple | arquivo | removido | ""
    genero_posto: bool = False  # gênero da fonte entrou (diff de GENRE)
    genero_sem_fonte: bool = False  # nenhuma fonte: existente mantido
    erro: str = ""  # falha do arquivo (bloco vermelho dentro do álbum)
    # Renomeação só de marcador 🅴: destino (dry-run: o que faria),
    # motivo de recusa e relacionados/playlists p/ o diário de undo.
    renomeado_para: str = ""
    renomeio_motivo: str = ""
    renomeio_relacionados: list = field(default_factory=list)
    renomeio_playlists: list = field(default_factory=list)


def iter_tag_files(root: str):
    """FLAC/MP3/M4A sob ``root``, em ordem estável (pasta e nome)."""
    for folder, dirs, names in os.walk(os.path.expanduser(root)):
        dirs.sort()
        for name in sorted(names):
            if os.path.splitext(name)[1].lower() in EXTENSOES:
                yield os.path.join(folder, name)


def _varrer_arquivos(root: str, progresso: Any, limit: int) -> tuple[list[str], int]:
    """Scan da pasta + filtro de progresso + ``--limit`` (fora do loop).

    Roda no pool de scan: ``os.walk`` e o ``stat`` de cada arquivo do
    filtro não travam o laço principal (nem a linha viva) numa
    biblioteca grande no a-Shell.
    """
    files = list(iter_tag_files(root))
    pulados = 0
    if progresso is not None:
        files, pulados = progresso.filter_pending(files)
    if limit > 0:
        files = files[:limit]
    return files, pulados


def _resumo(valores: list[str] | None) -> str:
    if not valores:
        return "(ausente)"
    texto = " | ".join(valores)
    if len(texto) > 80:
        texto = texto[:77] + "..."
    return repr(texto)


def extrair_ids(tags: dict[str, list[str]]) -> tuple[Optional[int], Optional[int]]:
    """(track_id, album_id) das tags gravadas: ID direto ou link/COMMENT."""

    def _id(chave: str, padrao: re.Pattern) -> Optional[int]:
        for valor in tags.get(chave, []):
            texto = str(valor).strip()
            if texto.isdecimal():
                return int(texto)
        for fonte in ("TIDAL_TRACK_URL", "TIDAL_ALBUM_URL", "COMMENT"):
            for valor in tags.get(fonte, []):
                achado = padrao.search(str(valor))
                if achado:
                    return int(achado.group(1))
        return None

    return _id("TIDALTRACKID", _RE_TRACK_URL), _id("TIDALALBUMID", _RE_ALBUM_URL)


async def _aguardar_sem_perder(coro: Any) -> Any:
    """Espera a operação terminar mesmo sob cancelamento do worker.

    A gravação roda numa thread que o cancelamento não interrompe:
    sem isto, um BrokenPipe/Ctrl+C cancelando o worker entre gravar e
    registrar no diário deixava o arquivo alterado fora do ``--undo``.
    A operação já iniciada (snapshot + gravação + registro) termina e
    só então o cancelamento é relançado; itens ainda na fila seguem
    cancelados pelo pool.
    """
    tarefa = asyncio.ensure_future(coro)
    cancelado = False
    while not tarefa.done():
        try:
            await asyncio.shield(tarefa)
        except asyncio.CancelledError:
            cancelado = True
    if cancelado:
        # Consome o resultado/erro da operação concluída e relança o
        # cancelamento: quem chamou não segue como se nada tivesse sido.
        if not tarefa.cancelled():
            tarefa.exception()  # marca como recuperada, sem mascarar o cancelamento
        raise asyncio.CancelledError
    return tarefa.result()


def _genero_para_gravar(generos: list[str], settings: Any = None) -> Any:
    """Valor do ``GENRE`` conforme o ``multi_tags``.

    Ligado e vários gêneros: lista de valores separados (FLAC repete a
    chave, MP3 ``TCON`` multivalorado ID3 v2.4, M4A ``©gen``
    multivalorado -- quem traduz é o núcleo). Desligado, ou gênero
    único: texto único ``"Rock, Pop"``.
    """
    if getattr(settings, "multi_value_tags", False) and len(generos) > 1:
        return list(generos)
    return ", ".join(generos)


def _int_tag(antes: dict[str, list[str]], chave: str) -> Optional[int]:
    """Inteiro de uma tag numérica (``"3/10"`` -> 3); ``None`` sem número."""
    valores = antes.get(chave) or []
    if valores:
        numero = str(valores[0]).split("/")[0].strip()
        if numero.isdecimal():
            return int(numero)
    return None


def _posicao_rotulo(
    numero: Optional[int],
    total: Optional[int] = None,
    disco: Optional[int] = None,
    total_discos: Optional[int] = None,
    total_disco: Optional[int] = None,
) -> str:
    """Posição da faixa no bloco: ``[01/12]`` ou ``[CD1 01/10]`` no multi.

    Total desconhecido não é inventado: sai só ``[01]``/``[CD1 01]``.
    """
    if not numero:
        return ""
    if (total_discos or 1) > 1 or (disco or 1) > 1:
        base = f"CD{disco or 1} {numero:02d}"
        return f"[{base}/{total_disco:02d}]" if total_disco else f"[{base}]"
    return f"[{numero:02d}/{total:02d}]" if total else f"[{numero:02d}]"


_TIPOS_ROTULO = {
    "album": "álbum",
    "single": "single",
    "ep": "EP",
    "compilation": "compilação",
    "live": "ao vivo",
    "soundtrack": "trilha sonora",
}


def _tipo_rotulo(valor: Any) -> str:
    """Tipo do álbum em pt-BR p/ o painel (``album`` -> ``álbum``)."""
    texto = str(valor or "").strip()
    return _TIPOS_ROTULO.get(texto.casefold(), texto)


def _preencher_info_local(resultado: ResultadoArquivo, antes: dict[str, list[str]]) -> None:
    """Painel/posição/gênero a partir das tags do arquivo (sem API)."""
    _, album_id = extrair_ids(antes)
    resultado.album_id = album_id
    resultado.album_titulo = (antes.get("ALBUM") or [""])[0]
    resultado.album_artista = (antes.get("ALBUMARTIST") or antes.get("ARTIST") or [""])[0]
    resultado.album_tipo = _tipo_rotulo((antes.get("RELEASETYPE") or [""])[0])
    resultado.album_total_faixas = _int_tag(antes, "TRACKTOTAL") or 0
    resultado.posicao = _posicao_rotulo(
        _int_tag(antes, "TRACKNUMBER"),
        _int_tag(antes, "TRACKTOTAL"),
        _int_tag(antes, "DISCNUMBER"),
        _int_tag(antes, "DISCTOTAL"),
        _int_tag(antes, "TRACKTOTAL"),
    )
    resultado.generos = generos_validos(antes.get("GENRE"))
    resultado.genero_fonte = "arquivo" if resultado.generos else ""


def _dicionario_normalizacao(
    antes: dict[str, list[str]], settings: Any = None, fontes: Any = None, representacoes: Any = None
) -> dict[str, Any]:
    """Dicionário a regravar: só campos conhecidos, prontos p/ normalizar.

    Campo multivalorado com UM valor vai como texto (``"A, B"``), não como
    lista: o núcleo grava sequência como está, e é o texto que ele quebra em
    valores múltiplos protegendo nomes com vírgula. Com vários valores, a
    lista vai como está (já é multivalorado de verdade).

    ``TITLESORT``/``ALBUMSORT`` viram cópia exata do ``TITLE``/``ALBUM``
    local (``fontes`` de ``estado_ordenacao``: canônica manda, sem ela
    a última tag livre; sem ``fontes``, o dicionário ``antes``) --
    código antigo errado sai; sem título/álbum local, o sort existente
    fica como está (vazio nunca apaga) e só migra de representação.

    O ``GENRE`` é convertido de verdade conforme o ``multi_tags`` (é o
    desenho aprovado p/ offline/sem ID: nenhum gênero inventado, o
    existente muda de forma): ligado, ``["Rock, Pop"]`` e
    ``["Rock, Pop", "Jazz"]`` viram valores separados; desligado,
    valores separados juntam no texto único ``"Rock, Pop"``. Antes a
    lista atravessava como estava nos dois sentidos (o bug do
    ``GENRE=["Rock, Pop"]`` com multi ligado). Sentinela sai; vazio
    nunca apaga gênero válido.
    """
    from ultra_core.tags import CAMPOS_MULTI_VALOR_PADRAO  # noqa: PLC0415

    try:
        from ultra_core.letras.ttml import eh_campo_traducao
    except Exception:  # núcleo antigo
        eh_campo_traducao = lambda chave: False  # noqa: E731
    dicionario: dict[str, Any] = {}
    for chave, valores in antes.items():
        if chave not in CAMPOS_NORMALIZADOS and not eh_campo_traducao(chave):
            continue
        if chave == "COMMENT":
            # Offline/sem ID também é o ``tags`` retroativo: força a
            # ordem canônica dos endereços fixos mesmo só reordenando
            # (decisão 2026-12-23); já canônico, o diff é vazio e a
            # segunda execução não regrava.
            from tidal_dl.tags.comentario import forcar_ordem_canonica_comentario

            canonico = forcar_ordem_canonica_comentario(valores)
            if canonico:
                dicionario[chave] = canonico
            continue
        if chave == "GENRE":
            generos = generos_validos(valores)
            if not generos:
                continue
            dicionario[chave] = _genero_para_gravar(generos, settings)
            continue
        if chave in CAMPOS_MULTI_VALOR_PADRAO and len(valores) == 1:
            dicionario[chave] = valores[0]
        else:
            dicionario[chave] = list(valores)
    for campo_sort, campo_fonte in (("TITLESORT", "TITLE"), ("ALBUMSORT", "ALBUM")):
        if fontes is not None:
            fonte = str(fontes.get(campo_sort) or "")
        else:
            fonte = next((str(v).strip() for v in antes.get(campo_fonte, []) if str(v).strip()), "")
        if fonte:
            dicionario[campo_sort] = fonte
            # Leitura comum funde canônica+legado: se o TITLE do
            # ``antes`` veio da tag livre divergente, o final é o da
            # canônica (o que o player vê) e o sort copia ele.
            atual = next((str(v).strip() for v in antes.get(campo_fonte, []) if str(v).strip()), "")
            if atual != fonte:
                dicionario[campo_fonte] = fonte
    # ARTISTSORT/ALBUMARTISTSORT: valor como está, mas da representação
    # canônica quando ela existe -- a leitura comum funde canônica+
    # legado e o legado divergente posterior sobrescrevia o nativo
    # na migração (TSOP="Bowie, David" virando "David Bowie").
    for campo, campo_artista in (("ARTISTSORT", "ARTIST"), ("ALBUMARTISTSORT", "ALBUMARTIST")):
        canonicas, _velhas = (representacoes or {}).get(campo, ([], []))
        if canonicas:
            valores = [str(v) for grupo in canonicas for v in grupo]
            # Um valor só vai como texto (igual ao laço principal) só
            # quando o artista correspondente também vem unido com
            # vírgula ("Ana, Bruno" separa com --multi-tags); chave de
            # um artista só ("Beatles, The", artista "The Beatles")
            # fica lista, senão o separador parte a chave em duas.
            artista_unido = any("," in str(v) for v in antes.get(campo_artista, []))
            dicionario[campo] = valores[0] if len(valores) == 1 and artista_unido else valores
    # Marcador único offline, só do que já está no arquivo: evidência
    # explícita (advisory/RATING ou 🅴/[E] no TITLE) reconcilia
    # TITLE/TITLESORT com exatamente um 🅴 e completa o trio
    # EXPLICIT/ITUNESADVISORY/RATING; limpa com evidência perde o
    # marcador do TITLE; sem evidência nada é inventado (só colapsa
    # repetição) e sinal limpo nunca rebaixa um marcador presente
    # (evidencia_explicita: explícito vence). ALBUM perde marcador
    # final (é da faixa). Toggle desligado tira o campo depois, em
    # processar_arquivo -- aqui o dicionário nasce completo.
    evidencia = evidencia_explicita(antes)

    def _canonizar(chave: str, explicito: Any) -> None:
        valor = dicionario.get(chave)
        if isinstance(valor, (list, tuple)):
            valores = [str(item) for item in valor]
            if valores and valores[0].strip():
                valores[0] = titulo_com_marcador(valores[0], explicito)
                dicionario[chave] = valores
        elif valor is not None and str(valor).strip():
            dicionario[chave] = titulo_com_marcador(valor, explicito)

    _canonizar("TITLE", evidencia)
    _canonizar("ALBUM", False)
    if evidencia is True:
        dicionario["EXPLICIT"] = "1"
        dicionario["ITUNESADVISORY"] = "1"
        dicionario["RATING"] = "Explicit"
    # Sort continua cópia exata do título/álbum já canonicalizado.
    for campo_sort, campo_fonte in (("TITLESORT", "TITLE"), ("ALBUMSORT", "ALBUM")):
        fonte_bruta = dicionario.get(campo_fonte)
        if isinstance(fonte_bruta, (list, tuple)):
            fonte_texto = next((str(v) for v in fonte_bruta if str(v).strip()), "")
        else:
            fonte_texto = str(fonte_bruta or "")
        if fonte_texto.strip():
            dicionario[campo_sort] = fonte_texto
    return dicionario


def _fontes_e_representacoes(path: str, antes: dict, ext: str, conhecida: Any = None) -> tuple:
    """(fontes, representações) de ordenação sem reler à toa.

    Da pré-varredura quando ``conhecida`` (assinatura conferida por
    quem chama); FLAC sai do ``antes`` (a chave Vorbis é a canônica,
    sem representação velha); MP3/M4A leem as representações físicas
    uma vez (a leitura comum funde canônica+legado).
    """
    if conhecida is not None:
        return conhecida
    if ext == ".flac":
        fontes = {
            campo: next((str(v).strip() for v in antes.get(fonte, []) if str(v).strip()), "")
            for campo, fonte in (("TITLESORT", "TITLE"), ("ALBUMSORT", "ALBUM"))
        }
        representacoes: dict[str, tuple[list[list[str]], list[list[str]]]] = {
            campo: ([list(antes[campo])] if antes.get(campo) else [], [])
            for campo in (*CAMPOS_ORDENACAO, "TITLE", "ALBUM")
        }
        return fontes, representacoes
    return estado_ordenacao(path)


def _acrescentar_legado_ordenacao(
    mudancas: list[str],
    diffs: list,
    representacoes: Any,
    dicionario: dict[str, Any],
    remover: frozenset = frozenset(),
    settings: Any = None,
) -> None:
    """Diff da migração de legado que a leitura comum esconde.

    Canônica já certa + ``TXXX:<campo>``/freeform velho (ou legado
    sozinho com o texto certo) não aparece no antes x esperado --
    sem esta linha o arquivo não regravava e o player continuava
    lendo as duas representações. Só campo gravado/removido nesta
    execução; valor já divergente tem a linha dele e não duplica.
    """
    from ultra_core.ui import DiffCampo  # noqa: PLC0415

    desligados = _campos_desligados(settings)
    for campo in CAMPOS_ORDENACAO:
        _canonicas, velhas = (representacoes or {}).get(campo, ([], []))
        if not velhas:
            continue
        if campo not in dicionario and campo not in remover and campo not in desligados:
            continue
        if any(mudanca.startswith(f"{campo}:") for mudanca in mudancas):
            continue
        valores_velhos = [str(v) for representacao in velhas for v in representacao]
        bruto = dicionario.get(campo)
        esperado = ""
        if campo not in remover and campo not in desligados:
            valores = bruto if isinstance(bruto, (list, tuple)) else [bruto]
            esperado = next((str(v).strip() for v in valores if v and str(v).strip()), "")
        mudancas.append(
            f"{campo}: {_resumo(valores_velhos)} (legado) -> {_resumo([esperado] if esperado else None)}"
        )
        diffs.append(
            DiffCampo(
                campo,
                antigos=[_resumo([valor]) for valor in valores_velhos],
                novos=[_resumo([esperado])] if esperado else [],
            )
        )


def _zero_tag(valor: Any) -> bool:
    """Reconhece ReplayGain zero gravado por respostas vazias do Tidal."""
    texto = str(valor or "").strip().lower().replace("db", "").strip()
    try:
        return bool(texto) and float(texto) == 0.0
    except (TypeError, ValueError):
        return False


def _ganho_retroativo(valor: Any) -> Optional[float]:
    """Zero da API v1 significa ausência no retag, não sobrescrever o arquivo."""
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        return None
    return None if numero == 0.0 else numero


def _replaygain_valido(chave: str, valores: Any) -> bool:
    """Distingue uma medição útil dos zeros-placeholder da API v1."""
    if isinstance(valores, (str, bytes)):
        valores = [valores]
    for valor in valores or []:
        texto = str(valor or "").strip().lower().replace("db", "").strip()
        try:
            numero = float(texto)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(numero):
            continue
        if chave == "REPLAYGAIN_TRACK_GAIN" and numero != 0.0:
            return True
        if chave == "REPLAYGAIN_TRACK_PEAK" and numero > 0.0:
            return True
    return False


def _completar_replaygain_local(
    path: str,
    antes: dict[str, list[str]],
    dicionario: dict[str, Any],
    remover: frozenset = frozenset(),
    settings: Any = None,
    *,
    habilitado: bool = False,
    recuperar_erros: bool = False,
) -> tuple[frozenset, str]:
    """Preenche apenas ReplayGain de faixa ausente/zero, sem trocar valores válidos."""
    if not habilitado:
        return frozenset(remover), ""
    chaves = ("REPLAYGAIN_TRACK_GAIN", "REPLAYGAIN_TRACK_PEAK")
    desligados = _campos_desligados(settings)
    pendentes = [
        chave
        for chave in chaves
        if chave not in desligados
        and not _replaygain_valido(chave, antes.get(chave))
        and not _replaygain_valido(chave, dicionario.get(chave))
    ]
    if not pendentes:
        return frozenset(remover), ""

    from ultra_core.replaygain import analisar_replaygain  # noqa: PLC0415

    from tidal_dl.auxiliares.ffmpeg import descobrir_ffmpeg, sondar_ffmpeg  # noqa: PLC0415

    info = descobrir_ffmpeg(getattr(settings, "ffmpeg_location", "") or "")
    motivo_sonda = (
        sondar_ffmpeg(info).motivo_faltantes("o ReplayGain", muxers=["null"], filtros=["ebur128"])
        if info.caminho
        else None
    )
    ffmpeg = info.caminho if info.caminho and not motivo_sonda else None
    if ffmpeg:
        motivos: list[str] = []
        parametros: Mapping[str, Any]
        try:
            parametros = inspect.signature(analisar_replaygain).parameters
        except (TypeError, ValueError):
            parametros = {}
        opcoes: dict[str, Any] = {"ffmpeg": ffmpeg}
        if "on_error" in parametros:
            opcoes["on_error"] = motivos.append
        if recuperar_erros and "recuperar_erros" in parametros:
            opcoes["recuperar_erros"] = True
        analise = analisar_replaygain(path, **opcoes)
        if recuperar_erros and "recuperar_erros" not in parametros:
            motivos.append("atualize o ultra-core para habilitar a recuperação tolerante")
        elif "on_error" not in parametros:
            # Compatibilidade com ultra-core 0.8.2, que ainda não expõe motivos.
            motivos.append("ultra-core 0.8.2 não fornece diagnóstico detalhado")
        motivo_indisponivel = (
            motivos[-1] if motivos else ("FFmpeg encontrado, mas a medição falhou ou não trouxe medidas")
        )
    else:
        analise = None
        motivo = motivo_sonda or info.motivo_indisponivel()
        motivo_indisponivel = "FFmpeg" + motivo[6:] if motivo.lower().startswith("ffmpeg") else motivo
    if analise is None:
        # A opção é aditiva: se a análise falha, nem zeros-placeholder
        # recebidos da API são apagados nesta execução.
        for chave in pendentes:
            dicionario.pop(chave, None)
        remover = frozenset(chave for chave in remover if chave not in pendentes)
        return remover, f"não calculado: {motivo_indisponivel}; tags preservadas"
    novos = {
        "REPLAYGAIN_TRACK_GAIN": f"{analise.ganho_db:.2f} dB",
        "REPLAYGAIN_TRACK_PEAK": f"{analise.pico:.8f}",
    }
    for chave in pendentes:
        dicionario[chave] = novos[chave]
    remover = frozenset(chave for chave in remover if chave not in pendentes)
    nomes = " e ".join(chave.removeprefix("REPLAYGAIN_TRACK_") for chave in pendentes)
    if getattr(analise, "medicao_tolerante", False):
        return remover, (
            f"{nomes} recuperado(s) em modo tolerante "
            "(medição aproximada; FFmpeg pode ter ignorado frames danificados)"
        )
    return remover, f"{nomes} calculado(s) localmente (EBU R128, -18 LUFS)"


def _esperado(
    antes: dict[str, list[str]],
    dicionario: dict[str, Any],
    ext: str,
    remover: frozenset = frozenset(),
    settings: Any = None,
) -> dict[str, list[str]]:
    """Como os campos ficam depois da regravação (prévia exata do diff).

    Espelha o que ``gravar_tags`` faz com o dicionário entregue, partindo
    do que já está no arquivo (``antes``): campo fora do dicionário é
    PRESERVADO pelo núcleo (``COVER_SOURCE`` com a capa mantida, campo
    factual que a API devolveu vazio, letra, vocabulário alheio), então
    ele entra no esperado com o valor atual e não vira diff fantasma.
    Sobre essa base aplica o dicionário normalizado (multivalorado,
    espaços), a remoção explícita (incl. os campos desligados pelos
    toggles do config), ``YEAR``/``DATE`` no MP3/M4A quando um dos dois
    é regravado (data completa vence; ano sozinho vira a data) e as
    link tags do Tidal sincronizadas com o COMMENT entregue (ou o
    existente), salvo se ``no_link_tags``/``no_album_url_tag``
    desligarem a derivação.
    """
    from ultra_core.tags import normalizar_tags, urls_do_comentario  # noqa: PLC0415

    vocabulario = vocabulario_tidal()
    remover = frozenset(remover) | _campos_desligados(settings)
    novas = {chave: list(valores) for chave, valores in antes.items()}
    novas.update(normalizar_tags(dicionario, _opcoes(settings)))
    for chave in remover:
        novas.pop(chave, None)
    if ext != ".flac" and ("DATE" in dicionario or "YEAR" in dicionario):
        if novas.get("DATE"):
            novas.pop("YEAR", None)
        elif novas.get("YEAR"):
            novas["DATE"] = novas.pop("YEAR")
    if ext == ".m4a":
        # tmpo/rtng são inteiros no contêiner: "120.0" volta como "120".
        for chave in ("BPM", "ITUNESADVISORY"):
            if chave in dicionario and novas.get(chave):
                try:
                    # rtng 0 (nenhum) e 2 (limpo) ficam como estão:
                    # "0" nunca vira 1 (explícito) na prévia nem no disco.
                    novas[chave] = [str(int(float(novas[chave][0])))]
                except ValueError:
                    pass
    comentario = dicionario.get("COMMENT")
    if comentario is None:
        comentario = "\n".join(antes.get("COMMENT", []))
    elif isinstance(comentario, (list, tuple)):
        comentario = "\n".join(comentario)
    urls = urls_do_comentario(str(comentario), vocabulario)
    for campo in vocabulario.campos_link:
        if campo in remover:
            novas.pop(campo, None)  # toggle desligou: nem deriva do COMMENT
        elif getattr(settings, "no_link_tags", False):
            pass  # sem derivação; o que já estava fica (remover já tirou)
        elif campo in urls:
            novas[campo] = [urls[campo]]
        elif campo not in dicionario:
            novas.pop(campo, None)
    return novas


def _mudancas(
    antes: dict[str, list[str]],
    dicionario: dict[str, Any],
    ext: str,
    remover: frozenset = frozenset(),
    settings: Any = None,
) -> list[str]:
    esperado = _esperado(antes, dicionario, ext, remover, settings)
    # Antes x esperado, sem conjunto forçado: campo preservado tem o
    # mesmo valor dos dois lados e não aparece (nada de diff fantasma).
    chaves = sorted(set(antes) | set(esperado))
    return [
        f"{chave}: {_resumo(antes.get(chave))} -> {_resumo(esperado.get(chave))}"
        for chave in chaves
        if antes.get(chave) != esperado.get(chave)
    ]


def _diff_comentario(antes: list, depois: list) -> tuple[list, list]:
    """(antigos, novos) do COMMENT: só os slots alterados, como o qobuz.

    Agrupado por categoria (cabeçalho só de exibição) e coluna de
    rótulo fixa; reordenação pura vira uma linha explicativa, sem
    mostrar linhas iguais dos dois lados. Valor vai INTEIRO, sem o
    corte de 100 do qobuz: link truncado não é clicável nem copiável
    -- o renderizador do núcleo quebra a URL com OSC 8 p/ o endereço
    inteiro, dentro do painel, em tela estreita ou larga.

    Identidade é slot+serviço (devin #171): link Qobuz preservado não
    vira remoção/adição quando o link Tidal entra no mesmo slot, e o
    rótulo é o da linha de cada lado. Ocorrência duplicada removida
    aparece no lado antigo (o comparador do núcleo a ignorava e a
    prévia anunciava só reordenação escondendo a perda).
    """
    from collections import Counter  # noqa: PLC0415

    from tidal_dl.tags.comentario import (  # noqa: PLC0415
        analisar_comentario,
        largura_rotulo_comentario,
    )

    def por_identidade(valores: list) -> dict[tuple, list]:
        texto = "\n".join(str(v) for v in valores or [])
        grupos: dict[tuple, list] = {}
        for linha in analisar_comentario(texto):
            if linha.slot == "notas":
                chave = ("notas", "")
            else:
                chave = (linha.slot, str(getattr(linha, "servico_detectado", "") or ""))
            grupos.setdefault(chave, []).append(linha)
        return grupos

    grupos_antes = por_identidade(antes)
    grupos_depois = por_identidade(depois)
    largura = largura_rotulo_comentario("Tidal")
    antigos: list[str] = []
    novos: list[str] = []

    def endereco(chave: tuple) -> str:
        for grupos in (grupos_antes, grupos_depois):
            if grupos.get(chave):
                return str(grupos[chave][0].endereco)
        return "99"

    for chave in sorted(set(grupos_antes) | set(grupos_depois), key=endereco):
        linhas_antes = grupos_antes.get(chave, [])
        linhas_depois = grupos_depois.get(chave, [])
        # Nota compara pelo texto inteiro (devin #171): `texto` e
        # `Nota: texto` têm o mesmo valor, mas são notas distintas.
        chave_linha = (lambda linha: linha.texto) if chave[0] == "notas" else (lambda linha: linha.valor)
        valores_depois = Counter(chave_linha(linha) for linha in linhas_depois)
        for linha in linhas_antes:
            if valores_depois[chave_linha(linha)] > 0:
                valores_depois[chave_linha(linha)] -= 1
            elif chave[0] == "notas":
                antigos.append(linha.texto)
            else:
                antigos.append(f"{linha.rotulo:<{largura}}: {linha.valor}")
        valores_antes = Counter(chave_linha(linha) for linha in linhas_antes)
        for linha in linhas_depois:
            if valores_antes[chave_linha(linha)] > 0:
                valores_antes[chave_linha(linha)] -= 1
            elif chave[0] == "notas":
                novos.append(linha.texto)
            else:
                novos.append(f"{linha.rotulo:<{largura}}: {linha.valor}")
    if not antigos and not novos:
        return (
            ["fora da ordem canônica (endereço fixo)"],
            ["ordem canônica aplicada (categorias 01–08)"],
        )
    return antigos, novos


def _diffs(
    antes: dict[str, list[str]],
    dicionario: dict[str, Any],
    ext: str,
    remover: frozenset = frozenset(),
    settings: Any = None,
) -> list:
    """As mesmas mudanças de ``_mudancas``, estruturadas p/ o diff visual."""
    from ultra_core.ui import DiffCampo  # noqa: PLC0415

    esperado = _esperado(antes, dicionario, ext, remover, settings)
    # Antes x esperado, sem conjunto forçado: campo preservado tem o
    # mesmo valor dos dois lados e não aparece (nada de diff fantasma).
    diffs = []
    for chave in sorted(set(antes) | set(esperado)):
        if antes.get(chave) == esperado.get(chave):
            continue
        if chave == "COMMENT":
            # Igual ao qobuz: só slots alterados agrupados por
            # categoria, reordenação explicativa e link inteiro
            # clicável (nunca o COMMENT inteiro dos dois lados).
            antigos, novos = _diff_comentario(list(antes.get(chave) or []), list(esperado.get(chave) or []))
        else:
            antigos = [_resumo([v]) for v in antes.get(chave) or []]
            novos = [_resumo([v]) for v in esperado.get(chave) or []]
        diffs.append(DiffCampo(chave, antigos=antigos, novos=novos))
    return diffs


def _rotulo(antes: dict[str, list[str]], path: str) -> str:
    artista = (antes.get("ARTIST") or [""])[0]
    titulo = (antes.get("TITLE") or [""])[0]
    return f"{artista} - {titulo}".strip(" -") or os.path.basename(path)


def _destinos_tags(settings: Any):
    if settings is None:
        return None
    from tidal_dl.letras.lyrics import destinos_de_settings

    return destinos_de_settings(settings)


def _prever_derivados_letra(path: str, antes: dict, dicionario: dict, settings: Any):
    """(tags novas, sidecars novos) dos derivados, sem gravar (dry-run exato).

    Espelha ``aplicar_derivados_letra`` do núcleo a partir de ``antes``:
    só acrescenta destino da matriz que falta, nunca substitui/apaga.
    Settings None (chamada direta antiga) não aplica derivados; o
    comando real sempre passa settings efetivo.
    """
    destinos = _destinos_tags(settings)
    if destinos is None:
        return {}, []
    principal = next((v for v in antes.get("LYRICS", []) if str(v).strip()), "")
    ttml_existente = next((v for v in antes.get("LYRICS_TTML", []) if str(v).strip()), "")
    if not principal and not ttml_existente:
        return {}, []
    try:
        from ultra_core.letras import comentario as letra_comentario
        from ultra_core.letras.ttml import (
            eh_campo_traducao,
            idioma_do_campo,
            letra_de_ttml,
            renderizar_ttml,
            texto_principal_lrc,
        )
    except Exception:
        return {}, []
    idioma = next((v for v in antes.get("LYRICS_LANG", []) if str(v).strip()), "")
    comentario = antes.get("COMMENT", [])
    tipo = letra_comentario.tipo_traducao_da_linha(comentario)
    campos = {
        chave: next((v for v in valores if str(v).strip()), "")
        for chave, valores in antes.items()
        if eh_campo_traducao(chave) and any(str(v).strip() for v in valores)
    }
    campo_existente = next(iter(campos), None)
    if principal:
        # Idioma gravado errado (PT rotulado EN) não se propaga p/
        # COMMENT/campo/TTML derivados: vale o do texto entregue.
        from tidal_dl.letras.lyrics import idioma_real

        idioma = idioma_real(principal, idioma, bilingue=bool(campos))
    estruturada = None
    sidecar_lrc = ""
    try:
        with open(os.path.splitext(path)[0] + ".lrc", encoding="utf-8", errors="replace") as handle:
            sidecar_lrc = handle.read(262144)
    except OSError:
        sidecar_lrc = ""
    if principal or sidecar_lrc:
        from tidal_dl.letras.lyrics import estruturada_de_existentes

        estruturada = estruturada_de_existentes(
            principal,
            campo=campos.get(campo_existente or "") or "",
            campo_nome=campo_existente or "",
            ttml=ttml_existente,
            sidecar_lrc=sidecar_lrc,
            idioma=idioma,
            tipo_traducao=tipo,
        )
    if estruturada is None and ttml_existente:
        destino_idioma = idioma.split("+")[-1] if "+" in idioma else idioma_do_campo(campo_existente or "")
        try:
            estruturada = letra_de_ttml(ttml_existente, idioma_traducao=destino_idioma, tipo_traducao=tipo)
        except Exception:
            estruturada = None
    if estruturada is None:
        return {}, []
    from tidal_dl.letras.lyrics import idioma_para_ttml, so_sincronizada

    # TTML derivado diz o idioma entregue: PT sai pt-BR, nunca en.
    try:
        original = idioma_para_ttml(getattr(estruturada, "idioma_original", "") or idioma.split("+")[0])
        traducao = idioma_para_ttml(getattr(estruturada, "idioma_traducao", ""))
        if original:
            object.__setattr__(estruturada, "idioma_original", original)
        if traducao:
            object.__setattr__(estruturada, "idioma_traducao", traducao)
    except (AttributeError, TypeError):
        pass
    if so_sincronizada(settings) and not estruturada.sincronizada:
        # Padrão só sincronizada: plana existente fica como está, mas
        # não vira TTML/campo/sidecar novo sem tempos.
        return {}, []
    from tidal_dl.letras.layout import resolver_layout

    layout = resolver_layout(settings)
    novas: dict[str, Any] = {}
    idioma_antes = next((v for v in antes.get("LYRICS_LANG", []) if str(v).strip()), "")
    if idioma and idioma != "unknown" and idioma != idioma_antes:
        # Grava o idioma corrigido: a geração de sidecars do núcleo
        # relê LYRICS_LANG do arquivo p/ [la:] do .lrc e xml:lang.
        novas["LYRICS_LANG"] = idioma
    campo = campo_existente
    texto_juntas = principal
    if destinos.lrc_embutida and estruturada.sincronizada:
        from tidal_dl.letras.lyrics import (
            principal_bilingue_intercalada,
            remover_sincronia_palavra,
            tem_sincronia_palavra,
        )

        texto_principal = texto_principal_lrc(estruturada)
        if not getattr(settings, "lyrics_word_sync", False):
            texto_principal = remover_sincronia_palavra(texto_principal)
        texto_juntas = texto_principal
        if layout == "separadas" and estruturada.bilingue:
            from tidal_dl.letras.layout import separar_principal

            separado = separar_principal(texto_principal, estruturada.texto_traducao() or "")
            if separado:
                texto_principal = separado[0]
        if texto_principal and (
            not principal
            or (
                layout == "juntas"
                and estruturada.bilingue
                and principal_bilingue_intercalada(texto_juntas)
                and not principal_bilingue_intercalada(principal)
            )
            or (
                layout == "separadas"
                and estruturada.bilingue
                and campo is None
                and principal_bilingue_intercalada(principal)
            )
            or (
                not getattr(settings, "lyrics_word_sync", False)
                and tem_sincronia_palavra(principal)
                and not tem_sincronia_palavra(texto_principal)
            )
        ):
            novas["LYRICS"] = texto_principal
            if estruturada.bilingue:
                novas["LYRICS_BILINGUAL"] = "1"
                original = str(getattr(estruturada, "idioma_original", "") or "").split("-")[0]
                traducao = str(getattr(estruturada, "idioma_traducao", "") or "").split("-")[0]
                if original and traducao and original != traducao:
                    novas["LYRICS_LANG"] = f"{original}+{traducao}"
                    idioma = novas["LYRICS_LANG"]
    ttml_embutido = bool(ttml_existente)
    if destinos.ttml_embutida and not ttml_embutido:
        novas["LYRICS_TTML"] = renderizar_ttml(estruturada)
        ttml_embutido = True
    if layout == "separadas" and destinos.lrc_embutida and campo is None:
        texto_traducao = estruturada.texto_traducao()
        campo_novo = estruturada.campo_traducao
        if campo_novo and texto_traducao:
            novas[campo_novo] = texto_traducao
            campo = campo_novo
    base = os.path.splitext(path)[0]
    sidecars: list[str] = []
    ttml_presente = os.path.isfile(base + ".ttml")
    if destinos.ttml_arquivo and not ttml_presente and estruturada.sincronizada:
        sidecars.append(".ttml")
        ttml_presente = True
    if destinos.lrc_arquivo and estruturada.sincronizada:
        if not os.path.isfile(base + ".lrc"):
            sidecars.append(".lrc")
        else:
            from tidal_dl.letras.lyrics import (
                principal_bilingue_intercalada,
                tem_sincronia,
                tem_sincronia_palavra,
            )

            principal_final = texto_juntas if layout == "separadas" else (novas.get("LYRICS") or principal)
            if (
                tipo != "automatica"
                and sidecar_lrc.lstrip().startswith("[by:")
                and (
                    not tem_sincronia(sidecar_lrc)
                    or (
                        estruturada.bilingue
                        and principal_bilingue_intercalada(principal_final)
                        and not principal_bilingue_intercalada(sidecar_lrc)
                    )
                    or (
                        not getattr(settings, "lyrics_word_sync", False)
                        and tem_sincronia_palavra(sidecar_lrc)
                    )
                )
            ):
                sidecars.append(".lrc: completado")
    principais_multi = [v for v in antes.get("LYRICS", []) if str(v).strip()]
    if (
        getattr(settings, "force_tags_layout", False)
        and destinos.lrc_embutida
        and principal
        and len(principais_multi) == 1
    ):
        # --force migra o layout existente com prova exata (duplicata
        # sai nas juntas; tradução sai da principal nas separadas),
        # preservando alternativa/outro idioma/multivalor. Lista
        # vazia = remoção (quem chama põe no conjunto remover).
        from tidal_dl.letras.layout import _campo_novo_de_idioma, _plano_migracao, tem_sincronia

        campos_multi = {
            chave: [str(v) for v in valores if str(v).strip()]
            for chave, valores in antes.items()
            if eh_campo_traducao(chave) and any(str(v).strip() for v in valores)
        }
        bilingue_antes = next((v for v in antes.get("LYRICS_BILINGUAL", []) if str(v).strip()), "") in (
            "1",
            "true",
            "True",
        )
        nova_principal, finais = _plano_migracao(
            principal,
            campos_multi,
            layout,
            word_sync=bool(getattr(settings, "lyrics_word_sync", False)),
            campo_novo=_campo_novo_de_idioma(idioma, bilingue_antes),
        )
        if nova_principal and nova_principal != principal:
            novas["LYRICS"] = nova_principal
        for nome_campo, valores_finais in finais.items():
            if valores_finais != campos_multi.get(nome_campo, []):
                novas[nome_campo] = valores_finais
                if valores_finais:
                    campo = nome_campo
                elif campo == nome_campo:
                    campo = None
        from tidal_dl.letras.layout import _unsynced_sai

        unsynced_antes = [str(v) for v in antes.get("UNSYNCEDLYRICS", []) if str(v).strip()]
        if unsynced_antes:
            ficam_unsynced = _unsynced_sai(novas.get("LYRICS") or principal, unsynced_antes)
            if ficam_unsynced != unsynced_antes:
                novas["UNSYNCEDLYRICS"] = ficam_unsynced
    fonte = letra_comentario.source_from_comment(comentario) or next(
        (v for v in antes.get("LYRICS_SOURCE", []) if str(v).strip()), ""
    )
    if fonte and (campo or ttml_presente or ttml_embutido):
        from tidal_dl.letras.lyrics import linha_comentario_letra
        from tidal_dl.tags.comentario import atualizar_comentario

        bilingue = bool(
            estruturada.bilingue
            or next((v for v in antes.get("LYRICS_BILINGUAL", []) if str(v).strip()), "") == "1"
            or "+" in idioma
        )
        linha = linha_comentario_letra(
            fonte,
            synced=True,
            language=idioma,
            bilingual=bilingue,
            traducao_automatica=tipo == "automatica",
            campo_traducao=(campo or "") if layout == "separadas" or campo_existente else "",
            ttml_embutido=ttml_embutido,
            ttml_arquivo=ttml_presente,
        )
        base_comentario = dicionario.get("COMMENT", comentario)
        mesclado = atualizar_comentario(base_comentario, servico="Tidal", letra=linha)
        atual = "\n".join(
            str(v)
            for v in (base_comentario if isinstance(base_comentario, (list, tuple)) else [base_comentario])
        )
        if mesclado != atual:
            novas["COMMENT"] = mesclado
    return novas, sidecars


async def _prever_derivados_letra_async(path: str, antes: dict, dicionario: dict, settings: Any):
    """Prevê derivados sem bloquear o event loop com leitura de sidecar."""
    return await executores.rodar("scan", _prever_derivados_letra, path, antes, dicionario, settings)


def _aplicar_derivados(path: str, settings: Any) -> None:
    destinos = _destinos_tags(settings)
    if destinos is None:
        return
    from ultra_core.letras.ttml import aplicar_derivados_letra

    sidecar = os.path.splitext(path)[0] + ".ttml"
    existia = os.path.isfile(sidecar)
    from tidal_dl.letras.layout import aplicar_layout_arquivo, resolver_layout

    layout = resolver_layout(settings)
    antes_principal = ""
    antes_campos: set[str] = set()
    try:
        from ultra_core.tags import ler_tags as _ler_antes

        _antes = _ler_antes(path)
        antes_principal = next((v for v in _antes.get("LYRICS", []) if str(v).strip()), "")
        antes_campos = {
            str(k).upper()
            for k, valores in _antes.items()
            if str(k).upper().startswith("LYRICS-")
            and str(k).upper() != "LYRICS-TTML"
            and any(str(v).strip() for v in valores)
        }
    except Exception:
        pass
    import inspect

    # Núcleo sem layout não recebe o argumento que não declara (a
    # limpeza abaixo aplica); filtrar pela assinatura, sem TypeError
    # mascarando erro de verdade dentro da chamada.
    extras: dict[str, Any] = {}
    if "lyrics_translation_layout" in inspect.signature(aplicar_derivados_letra).parameters:
        extras["lyrics_translation_layout"] = layout
    aplicar_derivados_letra(path, formato=destinos.formato, local=destinos.local, **extras)
    # Núcleo antigo grava campo acompanhando (juntas) ou intercala a
    # principal (separadas): só desfaz/migra o que esta operação criou
    # ou completou, sem reescrever estado antigo sem --force.
    try:
        from ultra_core.tags import ler_tags as _ler_depois

        _depois = _ler_depois(path)
        depois_principal = next((v for v in _depois.get("LYRICS", []) if str(v).strip()), "")
        depois_campos = {
            str(k).upper()
            for k, valores in _depois.items()
            if str(k).upper().startswith("LYRICS-")
            and str(k).upper() != "LYRICS-TTML"
            and any(str(v).strip() for v in valores)
        }
        if depois_campos - antes_campos or depois_principal != antes_principal:
            aplicar_layout_arquivo(
                path,
                layout,
                forcar=True,
                word_sync=bool(getattr(settings, "lyrics_word_sync", False)),
            )
    except Exception:
        pass
    if destinos.lrc_arquivo:
        # Sidecar .lrc existente monolíngue/com word-sync sobe p/ a
        # principal intercalada linha por linha (o núcleo só acrescenta
        # ausente); destino fora da escolha nunca é apagado.
        try:
            from ultra_core.tags import ler_tags

            from tidal_dl.letras.lyrics import (
                conteudo_arquivo_lrc,
                principal_bilingue_intercalada,
                remover_sincronia_palavra,
                tem_sincronia,
                tem_sincronia_palavra,
            )

            tags = ler_tags(path)
            principal = next((v for v in tags.get("LYRICS", []) if str(v).strip()), "")
            # Sidecar .lrc é arquivo único: juntas nos dois layouts.
            if layout == "separadas" and principal:
                from tidal_dl.letras.layout import juntar_principal

                for _chave, _valores in tags.items():
                    if str(_chave).upper().startswith("LYRICS-") and _valores:
                        juntas = juntar_principal(principal, str(_valores[0]))
                        if juntas:
                            principal = juntas
                        break
            caminho_lrc = os.path.splitext(path)[0] + ".lrc"
            atual = ""
            if os.path.isfile(caminho_lrc):
                with open(caminho_lrc, encoding="utf-8", errors="replace") as handle:
                    atual = handle.read(262144)
            if (
                principal
                and tem_sincronia(principal)
                and (not atual or atual.lstrip().startswith("[by:"))
                and (
                    not atual
                    or not tem_sincronia(atual)
                    or (
                        principal_bilingue_intercalada(principal)
                        and not principal_bilingue_intercalada(atual)
                    )
                    or (not getattr(settings, "lyrics_word_sync", False) and tem_sincronia_palavra(atual))
                )
            ):
                fonte = next((v for v in tags.get("LYRICS_SOURCE", []) if str(v).strip()), "")
                idioma = next((v for v in tags.get("LYRICS_LANG", []) if str(v).strip()), "unknown")
                texto = principal
                if not getattr(settings, "lyrics_word_sync", False):
                    texto = remover_sincronia_palavra(texto)
                with open(caminho_lrc, "w", encoding="utf-8") as handle:
                    handle.write(conteudo_arquivo_lrc(texto, fonte, idioma) + "\n")
        except Exception:
            pass
    # O sidecar do núcleo herda o LYRICS_LANG gravado (pt vira
    # xml:lang="pt"): corrige a raiz do TTML CRIADO nesta operação
    # p/ o idioma entregue, PT como pt-BR. TTML pré-existente do
    # usuário fica byte a byte, mesmo completando só o .lrc.
    if existia or not os.path.isfile(sidecar):
        return
    try:
        from ultra_core.tags import ler_tags

        from tidal_dl.letras.lyrics import idioma_para_ttml, idioma_real

        tags = ler_tags(path)
        principal = next((v for v in tags.get("LYRICS", []) if str(v).strip()), "")
        if not principal:
            return
        declarado = next((v for v in tags.get("LYRICS_LANG", []) if str(v).strip()), "")
        raiz = idioma_para_ttml(idioma_real(principal, declarado).split("+")[0])
        if not raiz:
            return
        from ultra_core.letras.ttml import idioma_para_xml

        with open(sidecar, encoding="utf-8") as arquivo:
            conteudo = arquivo.read()
        corrigido = re.sub(r'xml:lang="[^"]*"', f'xml:lang="{idioma_para_xml(raiz)}"', conteudo, count=1)
        if corrigido != conteudo:
            with open(sidecar, "w", encoding="utf-8") as arquivo:
                arquivo.write(corrigido)
    except Exception:
        pass  # sidecar já gravado pelo núcleo; correção é cosmética de idioma


def _sidecar_mudancas(sidecars: list[str]) -> list[str]:
    return [
        f"{nome}: monolíngue/word-sync -> bilíngue linha por linha"
        if nome.endswith(": completado")
        else f"{nome}: ausente -> acrescentado"
        for nome in sidecars
    ]


def _sidecar_diffs(sidecars: list[str]) -> list:
    from ultra_core.ui import DiffCampo

    return [
        DiffCampo(
            nome.split(":")[0],
            antigos=["monolíngue/word-sync" if nome.endswith(": completado") else "ausente"],
            novos=["bilíngue linha por linha" if nome.endswith(": completado") else "acrescentado"],
        )
        for nome in sidecars
    ]


# Renomear+reapontar é serializado: no lote paralelo, duas faixas da
# mesma playlist lendo a mesma versão fariam a última gravação apagar
# o reapontamento da outra. Só a renomeação espera; tags seguem em
# paralelo.
_TRAVA_RENOMEIO = threading.Lock()


def _referencia_resolve(referencia: str, pasta_playlist: str, alvo: str) -> bool:
    """A linha da playlist aponta exatamente p/ ``alvo``?"""
    referencia = referencia.strip().replace("\\", "/")
    if not referencia or referencia.startswith("#"):
        return False
    if os.path.isabs(referencia):
        resolvido = os.path.abspath(referencia)
    else:
        resolvido = os.path.abspath(os.path.join(pasta_playlist, referencia))
    return resolvido == alvo


def _candidatas_playlist(pasta: str) -> list[str]:
    """Playlists que podem apontar p/ um áudio em ``pasta``.

    A irmã na mesma pasta e, p/ ``--playlist-as-albums`` (playlist em
    ``Playlist/<nome>/`` apontando com ``../`` p/ a pasta do álbum),
    as dos ancestrais até 3 níveis e subpastas deles até 2 níveis.
    Busca limitada (teto de arquivos lidos) e só roda quando há
    renomeação de verdade.
    """
    achadas: list[str] = []
    vistos: set[str] = set()

    def coletar(diretorio: str, profundidade: int) -> None:
        if len(achadas) >= 300:
            return
        try:
            nomes = sorted(os.listdir(diretorio))
        except OSError:
            return
        for nome in nomes:
            caminho = os.path.join(diretorio, nome)
            if os.path.splitext(nome)[1].lower() in (".m3u", ".m3u8"):
                if caminho not in vistos and not os.path.islink(caminho) and os.path.isfile(caminho):
                    vistos.add(caminho)
                    achadas.append(caminho)
            elif profundidade > 0 and not os.path.islink(caminho) and os.path.isdir(caminho):
                coletar(caminho, profundidade - 1)

    coletar(pasta, 0)
    ancestral = pasta
    for _ in range(3):
        pai = os.path.dirname(ancestral)
        if pai == ancestral:
            break
        ancestral = pai
        coletar(ancestral, 2)
    return achadas


def _playlists_que_apontam(path: str) -> list[tuple[str, bytes]]:
    """Playlists (.m3u/.m3u8) que referenciam ``path`` de verdade.

    Devolve ``[(playlist, bytes_de_antes)]`` p/ reapontar após a
    renomeação e p/ o undo restaurar sem apagar edição posterior.
    """
    pasta = os.path.dirname(os.path.abspath(path))
    alvo = os.path.abspath(path)
    achadas: list[tuple[str, bytes]] = []
    for caminho in _candidatas_playlist(pasta):
        try:
            with open(caminho, "rb") as handle:
                conteudo = handle.read()
        except OSError:
            continue
        texto = conteudo.decode("utf-8", "surrogateescape")
        pasta_playlist = os.path.dirname(caminho)
        if any(_referencia_resolve(linha, pasta_playlist, alvo) for linha in texto.splitlines()):
            achadas.append((caminho, conteudo))
    return achadas


class _FalhaReapontar(OSError):
    """Reapontar falhou; ``reapontadas`` = publicadas sem reversão."""

    def __init__(self, mensagem: str, reapontadas: list) -> None:
        super().__init__(mensagem)
        self.reapontadas = reapontadas


def _reapontar_playlists(
    playlists: list[tuple[str, bytes]], path: str, destino: str
) -> list[tuple[str, bytes, bytes]]:
    """Troca o nome antigo pelo novo nas linhas que apontam p/ ele.

    Duas fases: prepara os temporários de TODAS (modo preservado) e
    só então publica. Falha no meio reverte as já publicadas com os
    bytes originais; o que não der p/ reverter vai em
    ``_FalhaReapontar.reapontadas`` p/ o diário. Devolve
    ``[(playlist, antes, depois)]``.
    """
    nome_novo = os.path.basename(destino)
    alvo = os.path.abspath(path)
    preparadas: list[tuple[str, bytes, bytes, str]] = []
    try:
        for caminho, conteudo in playlists:
            if os.path.islink(caminho):
                continue
            texto = conteudo.decode("utf-8", "surrogateescape")
            pasta_playlist = os.path.dirname(caminho)
            linhas: list[str] = []
            for linha in texto.splitlines(keepends=True):
                corpo = linha.rstrip("\r\n")
                fim = linha[len(corpo) :]
                referencia = corpo.strip()
                if _referencia_resolve(referencia, pasta_playlist, alvo):
                    normalizada = referencia.replace("\\", "/")
                    pai = os.path.dirname(normalizada)
                    prefixo = corpo[: len(corpo) - len(corpo.lstrip())]
                    novo_ref = f"{pai}/{nome_novo}" if pai else nome_novo
                    linha = f"{prefixo}{novo_ref}{fim}"
                linhas.append(linha)
            depois = "".join(linhas).encode("utf-8", "surrogateescape")
            preparadas.append((caminho, conteudo, depois, preparar_temporario(caminho, depois)))
    except OSError as exc:
        for _caminho, _antes, _depois, tmp in preparadas:
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise _FalhaReapontar(f"sem reapontar playlist(s): {exc}", []) from exc
    publicadas: list[tuple[str, bytes, bytes]] = []
    try:
        for caminho, conteudo, depois, tmp in preparadas:
            os.replace(tmp, caminho)
            publicadas.append((caminho, conteudo, depois))
    except OSError as exc:
        for _caminho, _antes, _depois, tmp in preparadas[len(publicadas) :]:
            try:
                os.remove(tmp)
            except OSError:
                pass
        sem_reverter: list[tuple[str, bytes, bytes]] = []
        for caminho, conteudo, depois in publicadas:
            try:
                gravar_atomico(caminho, conteudo)
            except OSError:
                sem_reverter.append((caminho, conteudo, depois))
        raise _FalhaReapontar(f"sem reapontar playlist(s): {exc}", sem_reverter) from exc
    return publicadas


def _registrar_diario(diario: Any, snap: Any, resultado: ResultadoArquivo) -> None:
    """Registra no diário de undo, com a renomeação se houve."""
    if diario is None:
        return
    from tidal_dl.tags.retro_journal import empacotar_playlists

    diario.record(
        snap,
        renomeado_para=resultado.renomeado_para or None,
        relacionados=resultado.renomeio_relacionados,
        playlists=empacotar_playlists(resultado.renomeio_playlists),
    )


def _renomear_marcador_tags(path: str, explicito: Any, *, dry_run: bool) -> tuple[str, str, list, list]:
    """Renomeia só o marcador, com proteções e playlists reapontadas.

    Devolve ``(destino, motivo, relacionados, playlists_antes)``:
    destino vazio = nada a renomear (motivo vazio) ou recusa
    (motivo explica, arquivo fica). Dry-run só confere.
    """
    with _TRAVA_RENOMEIO:
        destino, relacionados, motivo = renomear_so_marcador(path, explicito, dry_run=True)
        if not destino:
            return "", motivo, [], []
        playlists = _playlists_que_apontam(path)
        if dry_run:
            return destino, "", relacionados, playlists
        destino, relacionados, motivo = renomear_so_marcador(path, explicito)
        if not destino:
            return "", motivo, [], []
        try:
            reapontadas = _reapontar_playlists(playlists, path, destino)
        except _FalhaReapontar as exc:
            if exc.reapontadas:
                # Alguma playlist publicada não reverteu: o nome novo
                # fica (referência válida) e o diário guarda as
                # reapontadas; motivo avisa a parcial.
                return destino, f"playlist(s) sem reapontar ({exc})", relacionados, exc.reapontadas
            # Nada publicado: devolve o nome original pelos pares
            # EXATOS da renomeação (sem redescobrir relacionados) e
            # confere o resultado antes de declarar desfeito.
            revertido = True
            for origem, alvo in reversed(relacionados):
                try:
                    os.rename(alvo, origem)
                except OSError:
                    revertido = False
            try:
                os.rename(destino, path)
            except OSError:
                revertido = False
            if revertido and os.path.isfile(path):
                return "", f"renomeação desfeita ({exc})", [], []
            return destino, f"sem desfazer renomeação ({exc})", relacionados, []
        return destino, "", relacionados, reapontadas


def processar_arquivo(
    path: str,
    *,
    dry_run: bool = False,
    settings: Any = None,
    calcular_replaygain: bool = False,
    replaygain_tolerante: bool = False,
    antes_conhecido: dict | None = None,
    ordenacao_conhecida: Any = None,
) -> ResultadoArquivo:
    """Normalização local (sem rede) de um arquivo: lê, diffa e regrava.

    Sem mudança real de valor não regrava (``gravado=False``): arquivo
    já normalizado fica intacto, sem tocar mtime nem diário de undo.
    Capa e vocabulário alheio são preservados pelo núcleo (``capa=None``
    + padrão de preservação). Campo desligado por toggle ``no_*_tag``
    do config sai do arquivo (e conta como mudança).
    """
    from ultra_core.tags import ler_tags  # noqa: PLC0415

    vocabulario = vocabulario_tidal()
    # Pré-varredura já leu (assinatura conferida por quem chama):
    # não reler o arquivo só p/ normalizar.
    antes = antes_conhecido if antes_conhecido is not None else ler_tags(path, vocabulario)
    ext = os.path.splitext(path)[1].lower()
    fontes, representacoes = _fontes_e_representacoes(path, antes, ext, ordenacao_conhecida)
    dicionario = _dicionario_normalizacao(antes, settings, fontes, representacoes)
    for chave in _campos_desligados(settings):
        dicionario.pop(chave, None)
    # Sentinela de gênero (None/Unknown/...) sai também offline; gênero
    # válido existente só é convertido conforme o multi_tags, nunca
    # apagado por vazio.
    remover = (
        frozenset({"GENRE"})
        if antes.get("GENRE") and not generos_validos(antes.get("GENRE"))
        else frozenset()
    )
    _, replaygain_detalhe = _completar_replaygain_local(
        path,
        antes,
        dicionario,
        settings=settings,
        habilitado=calcular_replaygain,
        recuperar_erros=replaygain_tolerante,
    )
    derivados, sidecars = _prever_derivados_letra(path, antes, dicionario, settings)
    for chave_derivada, valor_derivado in derivados.items():
        if valor_derivado == []:
            remover = remover | {chave_derivada}
            dicionario.pop(chave_derivada, None)
        else:
            dicionario[chave_derivada] = valor_derivado
    mudancas = _mudancas(antes, dicionario, ext, remover, settings=settings)
    diffs = _diffs(antes, dicionario, ext, remover, settings=settings)
    _acrescentar_legado_ordenacao(mudancas, diffs, representacoes, dicionario, remover, settings)
    mudancas += _sidecar_mudancas(sidecars)
    mudancas_tags = list(mudancas)
    # Renomeia só o marcador pela evidência do arquivo: explícita
    # ganha um 🅴; sem evidência/limpa nunca rebaixa (só colapsa
    # repetição/[E] do nome). --force não muda isto: sem prova nova,
    # marcador presente não sai.
    evidencia = evidencia_explicita(antes)
    destino_nome, motivo_nome, relacionados, playlists = _renomear_marcador_tags(
        path, True if evidencia is True else None, dry_run=True
    )
    if destino_nome:
        mudancas.append(
            f"Arquivo: {os.path.basename(path)} -> {os.path.basename(destino_nome)} (só marcador)"
        )
    resultado = ResultadoArquivo(
        path=path,
        rotulo=_rotulo(antes, path),
        mudancas=mudancas,
        diffs=diffs + _sidecar_diffs(sidecars),
        fonte="local",
        replaygain_detalhe=replaygain_detalhe,
        gravado=bool(mudancas),
        renomeado_para=destino_nome,
        renomeio_motivo=motivo_nome,
        renomeio_relacionados=relacionados,
        renomeio_playlists=playlists,
    )
    _preencher_info_local(resultado, antes)
    if getattr(settings, "no_genre_tag", False):
        resultado.generos, resultado.genero_fonte = [], "removido"
    if not dry_run and mudancas_tags:
        gravar_tags_com_ordenacao(
            path, dicionario, capa=None, opcoes=_opcoes(settings, remover), vocabulario=vocabulario
        )
        from tidal_dl.tags.comentario import restaurar_excedentes

        restaurar_excedentes(path, dicionario.get("COMMENT"), remover_link_tags=_campos_desligados(settings))
        if sidecars:
            _aplicar_derivados(path, settings)
    if not dry_run and destino_nome:
        destino_real, motivo_real, relacionados, playlists = _renomear_marcador_tags(
            path, True if evidencia is True else None, dry_run=False
        )
        if destino_real:
            resultado.path = destino_real
            resultado.renomeado_para = destino_real
            resultado.renomeio_relacionados = relacionados
            resultado.renomeio_playlists = playlists
        else:
            resultado.renomeado_para = ""
            resultado.renomeio_motivo = motivo_real
            resultado.mudancas = mudancas_tags
            resultado.gravado = bool(mudancas_tags)
    return resultado


def _slots_apple(linhas_apple: Any) -> dict[str, str]:
    """Slots 05 (``faixa_apple``/``album_apple``) das linhas Apple novas."""
    from tidal_dl.tags.comentario import valor_do_slot_comentario

    slots: dict[str, str] = {}
    for slot in ("faixa_apple", "album_apple"):
        valor = valor_do_slot_comentario(list(linhas_apple or ()), slot)
        if valor:
            slots[slot] = valor
    return slots


def _comentario_com_capa(
    comentario: str,
    capa_fonte: str,
    capa_bytes: bytes,
    linhas_apple: Any = (),
    slots_apple: Any = None,
) -> str:
    """COMMENT com capa/links Apple trocados nos slots 05/06, no lugar.

    Endereço fixo: links Apple novos trocam 05.1/05.2 e a capa nova
    troca 06.1/06.2 (``Capa embutida: <tamanho>``/``Capa: <fonte>``),
    sem descer para o fim nem arrastar o resto; sem linhas Apple novas,
    as antigas ficam; nota continua na categoria 08. Fragmento antigo
    (só capa/letra) continua fragmento aqui -- quem preenche a espinha
    é o caminho completo.
    """
    from tidal_dl.tags.comentario import atualizar_comentario
    from tidal_dl.tags.metadata import _tamanho_legivel

    return atualizar_comentario(
        comentario,
        servico="Tidal",
        capa_embutida=_tamanho_legivel(len(capa_bytes)),
        capa=capa_fonte,
        **(slots_apple if slots_apple is not None else _slots_apple(linhas_apple)),
    )


def _dicionario_da_api(
    antes: dict[str, list[str]],
    track: Any,
    album: Any,
    ext: str,
    settings: Any = None,
    numeracao: Any = None,
    capa: Any = None,
    capa_fonte: Any = None,
    linhas_apple: Any = (),
    generos: Any = None,
) -> tuple[dict[str, Any], frozenset]:
    """Dicionário remontado da API + chaves velhas a remover.

    Ver o topo do módulo: COMMENT existente preservado (+ links que
    faltam, salvo se os toggles de link estiverem desligados),
    letra/ReplayGain de álbum fora do dicionário (ficam, salvo toggle
    ``no_*_tag`` ligado). ``settings`` vai ao ``build_tags``, como no
    download: toggle desligado omite o campo e a remoção tira o valor
    velho.

    Gênero posto de verdade: ``generos`` é o resultado da cadeia faixa
    Tidal -> álbum Tidal -> Apple (``GenreLookup.resolver``); sem ele,
    vale a cadeia dos modelos (faixa, senão álbum). Gênero da fonte
    substitui o existente, na forma do ``multi_tags``; sem gênero em
    nenhuma fonte, o existente válido fica, convertido conforme o
    ``multi_tags`` (vazio nunca apaga); sentinela sai e
    ``no_genre_tag`` remove.
    """
    from tidal_dl.api.models import Stream  # noqa: PLC0415
    from tidal_dl.tags.metadata import build_tags  # noqa: PLC0415

    # Sem manifesto de playback não há qualidade entregue p/ alegar: o
    # Stream sintético só carrega o formato do contêiner e o ReplayGain
    # da faixa que a API expõe no modelo.
    track_tags = copy.copy(track)
    replay_gain = _ganho_retroativo(getattr(track, "replay_gain", None))
    peak = _ganho_retroativo(getattr(track, "peak", None))
    track_tags.replay_gain = replay_gain
    track_tags.peak = peak
    stream = Stream(
        track_id=track.id,
        quality="",
        codec="flac" if ext == ".flac" else "aac",
        urls=[],
        replay_gain=replay_gain,
        peak=peak,
    )
    tags = build_tags(
        track_tags,
        album,
        stream,
        settings=settings,
        track_number=numeracao[0] if numeracao else None,
        total_tracks=numeracao[1] if numeracao else None,
        cover=capa,
        cover_source=capa_fonte,
    )
    generos_anteriores = generos_validos(antes.get("GENRE"))
    if generos is None:
        generos_fonte = generos_validos(getattr(track, "genres", [])) or generos_validos(
            getattr(album, "genres", [])
        )
    else:
        generos_fonte = generos_validos(generos)
    limpar_genero_vazio = bool(antes.get("GENRE")) and not generos_anteriores and not generos_fonte
    if generos_fonte:
        # O gênero da fonte substitui o existente (é o "pôr o gênero"
        # do desenho aprovado), vários sem repetir, na forma do
        # multi_tags -- inclusive quebrando "Rock, Pop" em valores.
        tags["GENRE"] = _genero_para_gravar(generos_fonte, settings)
    elif generos_anteriores:
        # Nenhuma fonte trouxe gênero: o válido existente fica, só
        # convertido conforme o multi_tags (vazio nunca apaga).
        tags["GENRE"] = _genero_para_gravar(generos_anteriores, settings)
    else:
        tags.pop("GENRE", None)
    for chave in _campos_desligados(settings):
        tags.pop(chave, None)
    # COMMENT por endereço fixo: o existente fica slot a slot (a
    # qualidade ENTREGUE, capa/letra/Apple/nota inclusive), o caminho
    # completo preenche o que falta no lugar certo e capa/links Apple
    # novos trocam 05/06. Qualidade/máx./hi-res do montado sintético
    # NÃO entram: sem manifesto de playback não há qualidade entregue
    # p/ alegar nem p/ preencher fragmento. E o resultado sai sempre na
    # ordem canônica: o ``tags`` retroativo força a ordem mesmo quando
    # nenhum valor novo entrou e só reordenou (decisão 2026-12-23) --
    # o diff textual abaixo é quem decide regravar, e a segunda
    # execução, já canônica, não muda nada.
    from tidal_dl.tags.comentario import atualizar_comentario, valor_do_slot_comentario

    comentario_antigo = antes.get("COMMENT") or []
    montado = tags.get("COMMENT", "")
    if any(str(valor).strip() for valor in comentario_antigo):
        novos: dict[str, str] = {}
        for slot in ("fonte", "duracao", "tipo", "lancamento", "trk_id"):
            if valor_do_slot_comentario(comentario_antigo, slot) is None:
                valor = valor_do_slot_comentario(montado, slot)
                if valor and valor != "?":
                    novos[slot] = valor
        if not getattr(settings, "no_link_tags", False):
            from tidal_dl.tags.comentario import analisar_comentario, servico_da_linha

            servicos_antigos: dict[str, set[str]] = {}
            for linha in analisar_comentario(comentario_antigo):
                if linha.tecnica and linha.valor:
                    servicos_antigos.setdefault(linha.slot, set()).add(servico_da_linha(linha).casefold())
            for slot in ("faixa_servico", "album_servico", "artista_servico"):
                if slot == "album_servico" and getattr(settings, "no_album_url_tag", False):
                    continue
                # Link do Tidal já presente (em qualquer posição, mesmo
                # com excedente de outro serviço depois) não é trocado:
                # só link que falta entra. Slot só com outro serviço
                # (biblioteca mista) ganha o do Tidal e o outro fica
                # preservado como excedente (08).
                presentes = servicos_antigos.get(slot, set())
                if "tidal" in presentes or "" in presentes:
                    continue
                valor = valor_do_slot_comentario(montado, slot)
                if valor:
                    novos[slot] = valor
        if capa:
            from tidal_dl.tags.metadata import _tamanho_legivel

            novos["capa_embutida"] = _tamanho_legivel(len(capa))
            novos["capa"] = capa_fonte or "Apple/iTunes"
        novos.update(_slots_apple(linhas_apple))
        tags["COMMENT"] = atualizar_comentario(comentario_antigo, servico="Tidal", **novos)
    elif linhas_apple:
        # Sem COMMENT antigo: o montado já traz capa (se houve); links
        # Apple entram nos slots 05, antes da capa -- não no fim.
        tags["COMMENT"] = atualizar_comentario(montado, servico="Tidal", **_slots_apple(linhas_apple))
    # Campo factual ausente/vazio na API preserva o valor do arquivo
    # (BPM, ISRC, LABEL, DATE, totais, sorts, IDs...): só valor novo
    # substitui. Remoção automática só nos booleanos explícito/coletânea
    # (ausência é o valor), no YEAR quando há DATE e nos toggles.
    remover = frozenset(chave for chave in CAMPOS_BOOLEANOS if chave not in tags) | (
        frozenset({"YEAR"}) if tags.get("DATE") else frozenset()
    )
    remover |= _campos_desligados(settings)
    if limpar_genero_vazio:
        remover |= frozenset({"GENRE"})
    if getattr(track, "replay_gain", None) == 0.0 and any(
        _zero_tag(valor) for valor in antes.get("REPLAYGAIN_TRACK_GAIN", [])
    ):
        remover |= frozenset({"REPLAYGAIN_TRACK_GAIN"})
    if getattr(track, "peak", None) == 0.0 and any(
        _zero_tag(valor) for valor in antes.get("REPLAYGAIN_TRACK_PEAK", [])
    ):
        remover |= frozenset({"REPLAYGAIN_TRACK_PEAK"})
    return tags, remover


class _CacheAlbuns:
    """Álbum/faixas/faixa por ID, compartilhado entre workers.

    Trava por chave: o mesmo ID consulta uma vez só (dedup em voo),
    IDs diferentes seguem em paralelo no pool -- a trava única antiga
    serializava álbuns distintos. Falha não entra no cache: quem
    processa o arquivo tenta de novo e o erro vira bloco da faixa.
    A faixa cacheada é a que a pré-varredura resolveu p/ agrupar por
    álbum, reaproveitada no processamento sem segunda consulta.
    """

    def __init__(self, api: Any):
        self.api = api
        self._albuns: dict[int, Any] = {}
        self._faixas: dict[int, list] = {}
        self._tracks: dict[int, Any] = {}
        self._indices_faixas: dict[int, tuple[dict, dict]] = {}
        self._locks: dict[tuple[str, int], asyncio.Lock] = {}

    async def _obter(self, tipo: str, ident: int, cache: dict, buscar: Any) -> Any:
        if ident in cache:
            return cache[ident]
        async with self._locks.setdefault((tipo, ident), asyncio.Lock()):
            if ident not in cache:
                cache[ident] = await buscar(ident)
            return cache[ident]

    async def album(self, album_id: int) -> Any:
        return await self._obter("album", album_id, self._albuns, self.api.get_album)

    async def faixas(self, album_id: int) -> list:
        return await self._obter("faixas", album_id, self._faixas, self.api.get_album_tracks)

    async def track(self, track_id: int) -> Any:
        return await self._obter("track", track_id, self._tracks, self.api.get_track)

    def indice_faixas(self, album_id: int, faixas: list) -> tuple[dict, dict]:
        """Índice (disco,número)/título das faixas, montado uma vez por álbum.

        ``_casar_faixa`` varria a lista inteira por arquivo sem ID.
        Primeira ocorrência vence, como na varredura linear.
        """
        guardado = self._indices_faixas.get(album_id)
        if guardado is not None:
            return guardado
        por_posicao: dict[tuple[int, int], Any] = {}
        por_titulo: dict[str, Any] = {}
        for faixa in faixas:
            if faixa.track_number:
                por_posicao.setdefault((faixa.volume_number or 1, faixa.track_number), faixa)
            titulo = faixa.full_title.strip().casefold()
            if titulo:
                por_titulo.setdefault(titulo, faixa)
        indice = (por_posicao, por_titulo)
        self._indices_faixas[album_id] = indice
        return indice


def _casar_faixa(
    faixas: list, antes: dict[str, list[str]], indice: tuple[dict, dict] | None = None
) -> Optional[Any]:
    """Faixa do álbum que casa com as tags locais (número/disco ou título)."""
    numero, disco = _int_tag(antes, "TRACKNUMBER"), _int_tag(antes, "DISCNUMBER") or 1
    titulo = ((antes.get("TITLE") or [""])[0]).strip().casefold()
    if indice is not None:
        por_posicao, por_titulo = indice
        if numero and (disco, numero) in por_posicao:
            return por_posicao[(disco, numero)]
        return por_titulo.get(titulo) if titulo else None
    if numero:
        for faixa in faixas:
            if faixa.track_number == numero and (faixa.volume_number or 1) == disco:
                return faixa
    if titulo:
        for faixa in faixas:
            if faixa.full_title.strip().casefold() == titulo:
                return faixa
    return None


# --------------------------------------------------------------------------
# Capa Apple do retroativo (modos both/covers), como o retro_tags do qobuz
# --------------------------------------------------------------------------
# Textos da linha de capa por desfecho: os mesmos do _cover_line do qobuz.
_CAPA_LINHAS = {
    "kept": "mantida -- a capa atual já tem resolução igual ou maior que a da Apple",
    "kept_shape": "mantida -- a capa da Apple não é quadrada (a atual é)",
    "no_compare": "mantida -- não deu para comparar as resoluções (imagem ilegível)",
    "not_found": "não encontrada na Apple -- a capa atual foi mantida",
    "download_failed": "encontrada na Apple, mas o download falhou -- a capa atual foi mantida",
    "embed_failed": "baixada da Apple, mas não deu para embutir -- a capa atual foi mantida",
    "error": "erro na etapa da Apple -- a capa atual foi mantida",
    "not_searched": "não pesquisada",
}

# Desfechos de capa que são atenção amarela no bloco, como o
# ``_COVER_ATTENTION`` do qobuz (capa não achada inclusive).
_CAPA_ATENCAO = frozenset({"not_found", "download_failed", "embed_failed", "error", "no_compare"})


def _linha_capa(resultado: ResultadoArquivo) -> str:
    if resultado.capa_outcome == "replaced":
        return "substituída pela capa da Apple/iTunes"
    return _CAPA_LINHAS.get(resultado.capa_outcome, "não pesquisada")


def _sinal_letra_fora_alvo(tags: Any, settings: Any) -> str:
    """Sinaliza (sem mexer) tradução bilíngue fora do idioma alvo.

    Quem mexe em letra é o ``lyrics``; o ``tags`` só avisa no bloco
    (es+en com alvo pt-BR) e orienta o comando de upgrade.
    """
    from tidal_dl.letras import lyrics as _lyr  # noqa: PLC0415

    tags = tags or {}
    idioma = next((str(v) for v in tags.get("LYRICS_LANG", []) if str(v).strip()), "")
    bilingue = next((str(v) for v in tags.get("LYRICS_BILINGUAL", []) if str(v).strip()), "") in (
        "1",
        "true",
        "True",
    ) or any(
        str(chave).upper().startswith("LYRICS-") and str(chave).upper() != "LYRICS-TTML" for chave in tags
    )
    alvo = _lyr.alvo_traducao(settings)
    if not _lyr.traducao_fora_do_alvo(idioma, bilingue=bilingue, alvo=alvo):
        return ""
    _original, traducao = _lyr.idiomas_original_traducao(idioma)
    return f"tradução {traducao} fora do alvo {alvo}; rode tidal-dl lyrics p/ atualizar"


def _decidir_capa(
    path: str, candidata: bytes, force: bool, dimensoes_existentes: list | None = None
) -> tuple:
    """(trocar, outcome, detalhe): política conservadora do qobuz.

    Sem capa atual, a candidata entra. Com capa atual, só troca se tiver
    mais pixels que TODAS as embutidas; candidata não quadrada não troca
    atual quadrada; dimensão ilegível (de qualquer lado) preserva a
    atual. ``force`` troca sempre que a candidata é uma imagem legível.
    """
    from ultra_core.tags import dimensoes_imagem, imagem_quadrada  # noqa: PLC0415

    from tidal_dl.tags.metadata import capas_embutidas  # noqa: PLC0415

    dimensoes = dimensoes_imagem(candidata)
    if not dimensoes:
        return (
            False,
            "no_compare",
            (
                "Não foi possível ler as dimensões da capa da Apple -- por "
                "segurança a capa atual foi preservada"
            ),
        )
    if force:
        return True, "replaced", "troca forçada (sem comparar com a atual)"
    if dimensoes_existentes is not None:
        # Dimensões da pré-varredura (bytes descartados): não reler o
        # arquivo só p/ comparar a capa. [] = sem capa embutida.
        if not dimensoes_existentes:
            return True, "replaced", ""
        existentes_dims = dimensoes_existentes
    else:
        existentes = capas_embutidas(path)
        if not existentes:
            return True, "replaced", ""
        existentes_dims = [dimensoes_imagem(dados) for dados in existentes]
    areas = []
    existente_quadrada = False
    for dims in existentes_dims:
        if not dims:
            return (
                False,
                "no_compare",
                ("Não foi possível ler as dimensões da capa atual -- por segurança ela foi preservada"),
            )
        areas.append(dims[0] * dims[1])
        existente_quadrada = existente_quadrada or imagem_quadrada(dims, 0.03)
    if existente_quadrada and not imagem_quadrada(dimensoes, 0.03):
        return False, "kept_shape", ("A capa da Apple não é quadrada e a atual é -- a atual foi preservada")
    if dimensoes[0] * dimensoes[1] > max(areas):
        return True, "replaced", ""
    return False, "kept", "Capa existente preservada (candidata não é superior)"


async def _buscar_capa_apple(
    api: Any, album: Any, track: Any, faixas: list, *, forcar: bool = False
) -> tuple:
    """Busca/baixa a capa Apple validada: (bytes|None, fonte, motivo, falha).

    Mesma busca/prova de identidade do download (``Downloader._capa_apple``):
    UPC do álbum, ISRC/duração/posição da faixa, lista de faixas, capa
    1280 do Tidal como referência e cascata de tamanhos do CDN da Apple.
    Mesmo teto total de 30 s (busca + transferência) e mesmo diário de
    erros que aprende; ``forcar`` (``--force-covers``) nunca é pulado
    pelo diário e a capa atual é o fallback preservado.
    ``falha`` é o outcome quando não há bytes (not_found/download_failed).
    """
    import time as _time  # noqa: PLC0415

    from tidal_dl.apple import links as apple_links  # noqa: PLC0415
    from tidal_dl.apple.cover import (  # noqa: PLC0415
        PRAZO_BUSCA_CAPA_APPLE_S,
        ClienteHttpTidal,
        baixar_capa_apple_cascata_detalhada,
        get_apple_hq_cover,
        preparar_album_apple,
    )
    from tidal_dl.auxiliares.utils import cover_url  # noqa: PLC0415
    from tidal_dl.downloads.downloader import _APPLE_COVER_SIZES, MAX_COVER_BYTES  # noqa: PLC0415
    from tidal_dl.tags.metadata import COVER_SOURCE_APPLE  # noqa: PLC0415

    http = ClienteHttpTidal(getattr(api, "http", None))
    captura = apple_links.iniciar_captura()
    limite = _time.monotonic() + PRAZO_BUSCA_CAPA_APPLE_S
    try:
        titulo_apple, faixas_apple, total_faixas_apple, videos_apple = preparar_album_apple(
            album.full_title, faixas, album.number_of_tracks
        )
        url, fonte, motivo = await get_apple_hq_cover(
            session=http,
            upc=album.upc or None,
            isrc=track.isrc if track else None,
            artist=album.album_artist,
            album=titulo_apple,
            track_title=track.full_title if track else None,
            release_kind="single" if album.release_type == "Single" else "full",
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
            prazo_s=max(0.0, limite - _time.monotonic()),
            fallback_capa="capa-atual",
            forcar=forcar,
        )
    finally:
        apple_links.finalizar_captura(captura, album.id, track.id if track else None)
    if not url:
        return None, None, motivo or "nenhum candidato passou pelos filtros", "not_found"
    identidade = {
        "upc": album.upc or None,
        "isrc": track.isrc if track else None,
        "artist": album.album_artist,
        "album": titulo_apple,
        "track_title": track.full_title if track else None,
        "fallback_capa": "capa-atual",
    }
    restante_total = limite - _time.monotonic()
    restante = restante_total
    if not forcar:
        from tidal_dl.apple.cover import prazo_transferencia_capa
        from tidal_dl.nucleo.diario import diario_tidal

        restante = await prazo_transferencia_capa(diario_tidal(), identidade, restante)
    dados = None
    falha_tipo = ""
    falha_motivo = ""
    if restante <= 0 and restante_total > 0:
        pass  # pulada pelo diário: capa atual fica, sem falha nova
    elif restante <= 0:
        falha_tipo = "prazo"
        falha_motivo = f"transferência da capa Apple excedeu o prazo de {PRAZO_BUSCA_CAPA_APPLE_S:g}s"
    else:
        try:
            dados, falha_tipo, falha_motivo = await asyncio.wait_for(
                baixar_capa_apple_cascata_detalhada(http, url, _APPLE_COVER_SIZES, MAX_COVER_BYTES),
                timeout=restante,
            )
        except (asyncio.TimeoutError, TimeoutError):
            dados = None
            falha_tipo = "prazo"
            falha_motivo = f"transferência da capa Apple excedeu o prazo de {PRAZO_BUSCA_CAPA_APPLE_S:g}s"
    if not dados and falha_tipo and not forcar:
        # Bytes não chegaram dentro do teto: aprende com fallback
        # capa-atual (URL válida sozinha não é sucesso da capa).
        from tidal_dl.apple.cover import registrar_diario_capa
        from tidal_dl.nucleo.diario import diario_tidal

        await registrar_diario_capa(
            diario_tidal(),
            identidade,
            sucesso=False,
            motivo=falha_motivo,
            tipo=falha_tipo,
            transferencia=True,
        )
    if dados:
        from tidal_dl.apple.cover import registrar_diario_capa
        from tidal_dl.nucleo.diario import diario_tidal

        await registrar_diario_capa(
            diario_tidal(),
            identidade,
            sucesso=True,
            transferencia=True,
        )
        return dados, fonte or COVER_SOURCE_APPLE, None, None
    return None, None, "a imagem encontrada na Apple não pôde ser baixada", "download_failed"


async def _buscar_genero_apple(api: Any, album: Any, track: Any, faixas: list) -> str:
    """Consulta primeiro TIDAL v2 e usa Apple se nenhum gênero existir."""
    nomes = await GenreLookup(api).enrich(track, album, faixas)
    return ", ".join(nomes)


class _CacheCapas:
    """Capa Apple decidida uma vez por álbum, inclusive quando falha.

    Uma ausência, timeout ou erro também é resultado do álbum e é
    reaproveitado nas outras faixas. Sem capa Apple validada, cada
    arquivo mantém a própria capa atual; não repetimos a espera de
    rede por faixa. A comparação de uma capa encontrada continua
    individual por arquivo.
    """

    def __init__(self, buscador: Any):
        self._buscador = buscador
        self._album: dict[Any, Any] = {}
        self._faixa: dict[Any, Any] = {}
        self._locks: dict[Any, asyncio.Lock] = {}

    async def obter(self, album: Any, track: Any, faixas: list) -> tuple:
        async with self._locks.setdefault(album.id, asyncio.Lock()):
            if track.id in self._faixa:
                return self._faixa[track.id]

            if album.id in self._album:
                resultado_album = self._album[album.id]
                if resultado_album[0]:
                    resultado = resultado_album
                else:
                    resultado = (
                        None,
                        None,
                        "busca única do álbum sem capa Apple válida; "
                        "capa atual mantida (sem nova busca por faixa)",
                        resultado_album[3] or "not_found",
                    )
                self._faixa[track.id] = resultado
                return resultado

            try:
                resultado = await self._buscador(album, track, faixas)
            except Exception as exc:
                logger.debug("Busca de capa Apple falhou para o álbum %s", album.id, exc_info=True)
                resultado = (None, None, f"{type(exc).__name__}: {exc}", "error")
            self._faixa[track.id] = resultado
            self._album[album.id] = resultado
            return resultado


def _numeracao_continua(album: Any, track: Any, faixas: list) -> Any:
    """(numero 1..N, total) ou None: multi-disco + lista completa + faixa nela.

    Mesma regra do ``_numeracao_continua`` do qobuz (lá, ``media_count``
    e ``tracks_count``; aqui, ``number_of_volumes``/``number_of_tracks``).
    """
    total = int(getattr(album, "number_of_tracks", 0) or 0)
    if int(getattr(album, "number_of_volumes", 1) or 1) <= 1 or not total:
        return None
    if len(faixas) != total:
        return None
    ordenadas = sorted(faixas, key=lambda f: (f.volume_number or 1, f.track_number or 0))
    for indice, faixa in enumerate(ordenadas, start=1):
        if faixa.id == track.id:
            return indice, total
    for indice, faixa in enumerate(ordenadas, start=1):
        if (faixa.volume_number or 1, faixa.track_number or 0) == (
            track.volume_number or 1,
            track.track_number or 0,
        ):
            return indice, total
    return None


async def _processar_com_api(
    path: str,
    api: Any,
    cache: _CacheAlbuns,
    *,
    dry_run: bool,
    diario: Any = None,
    settings: Any = None,
    modo: str = "both",
    force_covers: bool = False,
    cache_capas: Any = None,
    cache_generos: Any = None,
    calcular_replaygain: bool = False,
    replaygain_tolerante: bool = False,
    antes_conhecido: dict | None = None,
    dimensoes_capas: list | None = None,
    ordenacao_conhecida: Any = None,
    etapa: Any = None,
) -> ResultadoArquivo:
    """Retagueia um arquivo pela API; sem ID identificável, normaliza local.

    ``etapa(etapa, provedor, teto=None)`` alimenta a linha viva do
    streaming (só após 5 s sem bloco); sem ela, nada muda.
    """

    def _etapa(nome: str, provedor: str, teto: float | None = None) -> None:
        if etapa is not None:
            etapa(nome, provedor, teto)

    _etapa("Tags", "Tidal")
    from ultra_core.tags import ler_tags  # noqa: PLC0415

    vocabulario = vocabulario_tidal()
    # Tags da pré-varredura (assinatura conferida por quem chama):
    # o processamento não relê o que a varredura acabou de ler.
    antes = (
        antes_conhecido
        if antes_conhecido is not None
        else await executores.rodar("pos", ler_tags, path, vocabulario)
    )
    track_id, album_id = extrair_ids(antes)
    track = None
    if track_id:
        track = await cache.track(track_id)
        album_id = track.album_id or album_id
    elif album_id:
        faixas_album = await cache.faixas(album_id)
        track = _casar_faixa(faixas_album, antes, cache.indice_faixas(album_id, faixas_album))
    if track is None or not album_id:
        if modo == "covers":
            # Só capas sem ID: nada a validar na Apple e nenhuma tag é
            # regravada (o qobuz pula o arquivo sem ID inteiro).
            resultado_sem_id = ResultadoArquivo(
                path=path,
                rotulo=_rotulo(antes, path),
                fonte="local",
                status="sem_id",
                capa_outcome="not_searched",
                capa_detalhe="sem ID do Tidal nas tags: capa não pesquisada",
                gravado=False,
            )
            _preencher_info_local(resultado_sem_id, antes)
            return resultado_sem_id

        _etapa("Gravação", "local")

        async def _gravar_local() -> ResultadoArquivo:
            snap = (
                await executores.rodar("pos", _snapshot, diario, path, antes)
                if diario is not None and not dry_run
                else None
            )
            resultado_local = await executores.rodar(
                "pos",
                processar_arquivo,
                path,
                dry_run=dry_run,
                settings=settings,
                calcular_replaygain=calcular_replaygain,
                replaygain_tolerante=replaygain_tolerante,
                antes_conhecido=antes,
                ordenacao_conhecida=ordenacao_conhecida,
            )
            if diario is not None and not dry_run:
                await executores.rodar("pos", _registrar_diario, diario, snap, resultado_local)
            return resultado_local

        resultado = await _aguardar_sem_perder(_gravar_local())
        resultado.status = "sem_id"
        if modo == "both":
            resultado.capa_detalhe = "sem ID do Tidal nas tags: capa não pesquisada"
        return resultado
    album = await cache.album(album_id)
    ext = os.path.splitext(path)[1].lower()
    # --covers-only não regrava metadado: nem lê representações.
    fontes, representacoes = (
        ({}, {}) if modo == "covers" else _fontes_e_representacoes(path, antes, ext, ordenacao_conhecida)
    )

    # Lista de faixas do álbum: p/ a numeração contínua, p/ o
    # TRACKTOTAL por disco no multi (também sem contínua -- antes o
    # retroativo gravava o total do álbum) e p/ a prova de identidade
    # da capa. Falha nela não derruba o retag (sem lista completa, o
    # total por disco é omitido/preservado, nunca inventado, e a busca
    # de capa segue sem ela).
    faixas: list = []
    multi_disco = int(getattr(album, "number_of_volumes", 1) or 1) > 1
    precisa_faixas = (
        modo != "tags" or (modo != "covers" and multi_disco) or (modo == "tags" and cache_generos is not None)
    )
    if precisa_faixas:
        try:
            faixas = await cache.faixas(album_id)
        except Exception:
            faixas = []
    numeracao = None
    if modo != "covers" and getattr(settings, "continuous_track_numbers", False):
        numeracao = _numeracao_continua(album, track, faixas)
    if numeracao is None and modo != "covers" and multi_disco:
        from tidal_dl.tags.metadata import total_do_disco  # noqa: PLC0415

        numeracao = (None, total_do_disco(track, album, faixas))

    # Capa Apple (modos both/covers): busca validada + comparação
    # conservadora; qualquer falha mantém a capa atual e o retag segue.
    capa_bytes: Any = None
    capa_fonte: Any = None
    linhas_apple: list = []
    outcome, detalhe, trocar = "not_searched", "", False
    generos_anteriores = generos_validos(antes.get("GENRE"))
    # Gênero posto de verdade (padrão e --tags-only): a cadeia faixa
    # Tidal -> álbum Tidal -> Apple roda mesmo com gênero já gravado --
    # o da fonte substitui o existente. --covers-only não consulta nem
    # toca no gênero; no_genre_tag remove sem consultar.
    generos_fonte: list[str] = []
    fonte_genero = ""
    quer_genero = (
        modo in ("both", "tags")
        and cache_generos is not None
        and not getattr(settings, "no_genre_tag", False)
    )
    if modo == "both" and quer_genero:
        _etapa("Gênero", "Tidal")
        try:
            # Cadeia Tidal antes da capa; a Apple de gênero só entra
            # depois dela, se nenhuma fonte Tidal trouxer gênero.
            generos_fonte, fonte_genero = await cache_generos.resolver(track, album, faixas, apple=False)
        except Exception:
            logger.debug("Gênero TIDAL indisponível no retag", exc_info=True)
    if modo == "tags":
        detalhe = "capa não pesquisada nem alterada"
        if quer_genero:
            _etapa("Gênero", "Tidal/Apple")
            try:
                generos_fonte, fonte_genero = await cache_generos.resolver(track, album, faixas)
                detalhe = (
                    f"capa intacta; gênero posto da fonte {fonte_genero}"
                    if generos_fonte
                    else "capa intacta; nenhuma fonte trouxe gênero, existente mantido"
                )
            except Exception:
                logger.debug("Gênero indisponível no retag", exc_info=True)
                detalhe = "capa intacta; consulta de gênero falhou, existente mantido"
    elif cache_capas is None:
        detalhe = "não pesquisada (sem login/API)"
    else:
        from tidal_dl.apple.cover import PRAZO_BUSCA_CAPA_APPLE_S  # noqa: PLC0415

        _etapa("Capa", "Apple", PRAZO_BUSCA_CAPA_APPLE_S)
        try:
            dados, fonte, motivo, falha = await cache_capas.obter(album, track, faixas)
        except Exception as exc:  # noqa: BLE001 -- capa é bônus, não derruba
            dados, fonte, motivo, falha = None, None, f"{type(exc).__name__}: {exc}", "error"
        if dados:
            trocar, outcome, detalhe = await executores.rodar(
                "pos", _decidir_capa, path, dados, force_covers, dimensoes_capas
            )
            if trocar:
                capa_bytes, capa_fonte = dados, fonte or "Apple/iTunes"
        else:
            outcome, detalhe = falha or "not_found", motivo or ""
        try:
            from tidal_dl.apple import links as apple_links  # noqa: PLC0415
            from tidal_dl.tags.metadata import _item_apple  # noqa: PLC0415

            linhas_apple = apple_links.linhas_para(
                album.id, _item_apple(track), "\n".join(antes.get("COMMENT", []))
            )
        except Exception:
            linhas_apple = []

    if modo == "both" and quer_genero and not generos_fonte:
        _etapa("Gênero", "Apple")
        try:
            # Se nenhuma fonte Tidal trouxe gênero, usa a Apple sem
            # baixar outra imagem; o fallback é cacheado por álbum.
            generos_fonte, fonte_genero = await cache_generos.resolver(track, album, faixas)
        except Exception:
            logger.debug("Fallback Apple de gênero indisponível no retag", exc_info=True)

    if modo != "covers" and not quer_genero and not getattr(settings, "no_genre_tag", False):
        # Sem cache de gêneros (chamada direta sem GenreLookup): vale a
        # cadeia dos modelos v1, faixa senão álbum.
        generos_fonte = generos_validos(getattr(track, "genres", [])) or generos_validos(
            getattr(album, "genres", [])
        )
        fonte_genero = "Tidal" if generos_fonte else ""

    if modo == "covers":
        # Nenhuma tag de metadado é regravada: só a imagem, o
        # COVER_SOURCE e os slots 05/06 do COMMENT, trocados no lugar.
        # Sem capa/links Apple novos não regrava nem só p/ reordenar
        # (forçar a ordem canônica é do ``tags`` completo/offline).
        dicionario: dict[str, Any] = {}
        comentario = antes.get("COMMENT") or []
        from tidal_dl.tags.comentario import valor_do_slot_comentario

        slots_apple = _slots_apple(linhas_apple)
        # Edição Apple mudou e a faixa não foi confirmada na nova: o
        # link de faixa antigo sai (slot + tag) p/ não apontar p/ a
        # edição velha com o álbum já na nova.
        edicao_sem_faixa = bool(
            slots_apple.get("album_apple")
            and valor_do_slot_comentario(comentario, "album_apple")
            and slots_apple["album_apple"] != valor_do_slot_comentario(comentario, "album_apple")
            and "faixa_apple" not in slots_apple
            and valor_do_slot_comentario(comentario, "faixa_apple")
        )
        if edicao_sem_faixa:
            slots_apple = {**slots_apple, "faixa_apple": ""}
        if trocar:
            dicionario["COVER_SOURCE"] = capa_fonte
            dicionario["COMMENT"] = _comentario_com_capa(
                "\n".join(comentario), capa_fonte, capa_bytes, linhas_apple, slots_apple
            )
        elif linhas_apple:
            from tidal_dl.tags.comentario import atualizar_comentario

            # linhas_apple já vem mesclada com o que o arquivo tinha:
            # só é mudança se algum valor de slot 05 é novo de verdade.
            if any(
                valor_do_slot_comentario(comentario, slot) != valor for slot, valor in slots_apple.items()
            ):
                dicionario["COMMENT"] = atualizar_comentario(comentario, servico="Tidal", **slots_apple)
        remover = frozenset({"APPLE_MUSIC_TRACK_URL"}) if edicao_sem_faixa and dicionario else frozenset()
        gravado = bool(dicionario or trocar)
        replaygain_detalhe = ""
    else:
        dicionario, remover = _dicionario_da_api(
            antes,
            track,
            album,
            ext,
            settings=settings,
            numeracao=numeracao,
            capa=capa_bytes,
            capa_fonte=capa_fonte,
            linhas_apple=linhas_apple if modo == "both" else (),
            generos=generos_fonte,
        )
        # Sort exato do TITLE/ALBUM final: API manda; API sem
        # título/álbum não apaga o local e o sort copia o local.
        dicionario = completar_sort_fonte_local(
            dicionario, fontes, frozenset(remover) | _campos_desligados(settings)
        )
        remover, replaygain_detalhe = _completar_replaygain_local(
            path,
            antes,
            dicionario,
            remover,
            settings,
            habilitado=calcular_replaygain,
            recuperar_erros=replaygain_tolerante,
        )
        gravado = None  # decide pelo diff abaixo
    sidecars: list[str] = []
    if modo != "covers":
        derivados, sidecars = await _prever_derivados_letra_async(path, antes, dicionario, settings)
        # Derivado só acrescenta o que falta; não sobrescreve a API.
        for chave, valor in derivados.items():
            if valor == []:
                remover = frozenset(remover) | {chave}
                dicionario.pop(chave, None)
            elif (
                chave in ("COMMENT", "LYRICS_LANG", "LYRICS")
                or chave not in dicionario
                or (getattr(settings, "force_tags_layout", False) and chave.startswith("LYRICS-"))
            ):
                dicionario[chave] = valor
    mudancas = _mudancas(antes, dicionario, ext, remover, settings=settings)
    diffs = _diffs(antes, dicionario, ext, remover, settings=settings)
    if modo != "covers":
        _acrescentar_legado_ordenacao(mudancas, diffs, representacoes, dicionario, remover, settings)
    mudancas += _sidecar_mudancas(sidecars)
    diffs += _sidecar_diffs(sidecars)
    mudancas_tags = list(mudancas)
    # Renomeia só o marcador pelo explicit da API (explícita: um 🅴;
    # limpa: nenhum), com proteções/playlists. Só-capas não toca
    # tags nem nome. Dry-run só mostra o que faria.
    destino_nome, motivo_nome = "", ""
    relacionados_nome: list = []
    playlists_nome: list = []
    if modo != "covers":
        destino_nome, motivo_nome, relacionados_nome, playlists_nome = _renomear_marcador_tags(
            path, bool(getattr(track, "explicit", False)), dry_run=True
        )
        if destino_nome:
            mudancas.append(
                f"Arquivo: {os.path.basename(path)} -> {os.path.basename(destino_nome)} (só marcador)"
            )
    if gravado is None:
        # Sem mudança real de valor e sem troca de capa, não regrava:
        # arquivo já correto fica intacto (nada de "regravado" à toa).
        gravado = bool(mudancas or trocar)
    elif not gravado:
        # Covers-only sem troca nem linhas novas: nada é gravado, então
        # nada pode aparecer como mudança (ex.: link tag órfã que a
        # sincronização do COMMENT removeria se houvesse gravação).
        mudancas, diffs = [], []
    resultado = ResultadoArquivo(
        path=path,
        rotulo=_rotulo(antes, path),
        mudancas=mudancas,
        diffs=diffs,
        fonte="api",
        capa_outcome=outcome,
        capa_detalhe=detalhe,
        capa_trocada=trocar,
        replaygain_detalhe=replaygain_detalhe,
        gravado=gravado,
        renomeado_para=destino_nome,
        renomeio_motivo=motivo_nome,
        renomeio_relacionados=relacionados_nome,
        renomeio_playlists=playlists_nome,
    )
    # Painel ÁLBUM + posição + gênero/fonte do agrupamento.
    from tidal_dl.tags.metadata import classificar_release_type  # noqa: PLC0415

    tipo = classificar_release_type(
        title=album.title,
        version=album.version,
        track_count=album.number_of_tracks,
        duration_seconds=album.duration,
        api_release_type=album.type,
    )
    resultado.album_id = album_id
    resultado.album_titulo = titulo_exibicao_de(album)
    resultado.album_artista = album.album_artist
    resultado.album_tipo = (
        "compilação"
        if str(album.type or "").strip().upper() == "COMPILATION"
        else _tipo_rotulo(tipo if tipo != "unknown" else album.type)
    )
    resultado.album_total_faixas = int(album.number_of_tracks or 0)
    total_disco = (
        sum(1 for faixa in faixas if (faixa.volume_number or 1) == (track.volume_number or 1))
        if faixas
        else _int_tag(antes, "TRACKTOTAL")
    )
    resultado.posicao = _posicao_rotulo(
        track.track_number or _int_tag(antes, "TRACKNUMBER"),
        album.number_of_tracks or None,
        track.volume_number or _int_tag(antes, "DISCNUMBER"),
        album.number_of_volumes,
        total_disco or None,
    )
    if modo == "covers":
        # Só capas: gênero intocado, painel mostra o do arquivo.
        resultado.generos = generos_anteriores
        resultado.genero_fonte = "arquivo" if generos_anteriores else ""
    elif getattr(settings, "no_genre_tag", False):
        resultado.generos, resultado.genero_fonte = [], "removido"
    elif generos_fonte:
        resultado.generos = list(generos_fonte)
        resultado.genero_fonte = fonte_genero
        resultado.genero_posto = any(diff.campo == "GENRE" for diff in diffs)
    else:
        resultado.generos = generos_anteriores
        resultado.genero_fonte = "arquivo" if generos_anteriores else ""
        resultado.genero_sem_fonte = quer_genero
    if not dry_run and gravado:
        _etapa("Gravação", "local")

        async def _gravar_api() -> None:
            snap = (
                await executores.rodar("pos", _snapshot, diario, path, antes) if diario is not None else None
            )
            vocabulario_gravar = vocabulario
            if modo == "covers":
                # Derivação restrita aos links Apple: com o vocabulário
                # completo o núcleo apaga tag de link Tidal que não está
                # no COMMENT (podia ser o único identificador do arquivo).
                from dataclasses import replace as _replace  # noqa: PLC0415

                # Apple sempre (deriva/sincroniza) + link desativado
                # (p/ o núcleo achar o WXXX e remover); link Tidal ativo
                # fora do vocabulário = desconhecido preservado.
                links_desligados = _campos_desligados(settings) & set(vocabulario.campos_link)
                vocabulario_gravar = _replace(
                    vocabulario,
                    links=tuple(
                        link
                        for link in vocabulario.links
                        if link[1].startswith("APPLE_MUSIC_") or link[1] in links_desligados
                    ),
                )
            if mudancas_tags or trocar:
                await executores.rodar(
                    "pos",
                    gravar_tags_com_ordenacao,
                    path,
                    dicionario,
                    capa=capa_bytes,
                    opcoes=_opcoes(settings, remover, preservar_desligados=modo == "covers"),
                    vocabulario=vocabulario_gravar,
                )
                from tidal_dl.tags.comentario import restaurar_excedentes

                await executores.rodar(
                    "pos",
                    restaurar_excedentes,
                    path,
                    dicionario.get("COMMENT"),
                    remover_link_tags=(
                        frozenset(remover) | (_campos_desligados(settings) & set(vocabulario.campos_link))
                        if modo == "covers"
                        else frozenset(remover) | _campos_desligados(settings)
                    ),
                    aplicar_link_tags=not getattr(settings, "no_link_tags", False),
                )
                if sidecars:
                    await executores.rodar("pos", _aplicar_derivados, path, settings)
            if destino_nome:
                destino_real, motivo_real, relacionados, playlists = await executores.rodar(
                    "pos",
                    _renomear_marcador_tags,
                    path,
                    bool(getattr(track, "explicit", False)),
                    dry_run=False,
                )
                if destino_real:
                    resultado.path = destino_real
                    resultado.renomeado_para = destino_real
                    resultado.renomeio_relacionados = relacionados
                    resultado.renomeio_playlists = playlists
                else:
                    resultado.renomeado_para = ""
                    resultado.renomeio_motivo = motivo_real
                    resultado.mudancas = mudancas_tags
                    resultado.gravado = bool(mudancas_tags or trocar)
            if diario is not None:
                await executores.rodar("pos", _registrar_diario, diario, snap, resultado)

        await _aguardar_sem_perder(_gravar_api())
    return resultado


def _settings_efetivo(args: Any, settings: Any) -> Any:
    """Settings do comando: config + flags de execução (CLI > config).

    ``--multi-tags``/``--no-multi-tags`` e ``--continuous-track-numbers``
    valem por execução, como no qobuz. O caminho offline da CLI não chama
    ``apply_args``, então a precedência é aplicada aqui (sem mutar o
    settings de quem chamou).
    """
    import copy  # noqa: PLC0415

    efetivo = copy.copy(settings) if settings is not None else None
    if efetivo is None:
        from tidal_dl.configuracao.settings import TidalDLSettings  # noqa: PLC0415

        efetivo = TidalDLSettings()
    if getattr(args, "multi_value_tags", False):
        efetivo.multi_value_tags = True
    if getattr(args, "no_multi_tags", False):
        efetivo.multi_value_tags = False
    if getattr(args, "continuous_track_numbers", False):
        efetivo.continuous_track_numbers = True
    if getattr(args, "lyrics_ttml", False):
        efetivo.lyrics_ttml = True
        efetivo.lyrics_format = "ambos"
        efetivo.lyrics_location = "ambos"
    if getattr(args, "lyrics_format", None) is not None:
        efetivo.lyrics_format = str(args.lyrics_format)
    if getattr(args, "lyrics_location", None) is not None:
        efetivo.lyrics_location = str(args.lyrics_location)
    if getattr(args, "lyrics_translation_layout", None) is not None:
        efetivo.lyrics_translation_layout = str(args.lyrics_translation_layout)
    elif getattr(args, "no_lyrics_separate_translation", False):
        efetivo.lyrics_translation_layout = "juntas"
    elif getattr(args, "lyrics_separate_translation", False):
        efetivo.lyrics_translation_layout = "separadas"
    object.__setattr__(efetivo, "force_tags_layout", bool(getattr(args, "force_tags", False)))
    resolver = getattr(efetivo, "_resolver_layout_traducao", None)
    if callable(resolver):
        resolver()
    if hasattr(efetivo, "_letra_sem_destino"):
        efetivo._letra_sem_destino = False
    sincronizar = getattr(efetivo, "sincronizar_destinos_letra", None)
    if callable(sincronizar):
        sincronizar()
    return efetivo


async def _escolher_modo(args: Any, *, capas_disponiveis: bool = True) -> None:
    """Pergunta o que o ``tags`` deve atualizar quando não foi dito (só TTY).

    Só pergunta em terminal interativo e sem flag de modo
    (--tags-only/--covers-only/--both): script, cron e pipe seguem no
    padrão (tags e capas) sem travar esperando digitação. Superfícies
    que não podem responder também não perguntam: --quiet, --dry-run,
    --offline, --report/--suggest-names, --undo/--undo-list, JSON
    (--json/--progress-json/--atalho-json) e Atalho (flag ou ambiente).
    Sem API/buscador de capa (offline ou sem login) a capa não é
    pesquisada, então oferecer "só capas" seria promessa vazia: não
    pergunta e o padrão local continua valendo.

    Enter é a única resposta vazia que escolhe o padrão; opção
    inválida pergunta de novo, nunca cai no padrão sozinha. Ctrl+C e
    EOF cancelam de verdade (propagam p/ quem chama encerrar sem
    gravar nada), em vez de virarem o padrão como antes. Durante a
    pergunta o vigia de demora fica desligado e a linha viva limpa --
    quem espera é o usuário, não o programa (no a-Shell a linha viva
    por cima do prompt escondia a pergunta); o estado anterior volta
    ao fim e o vigia/linha viva do trabalho só começam depois.
    """
    import sys  # noqa: PLC0415

    if (
        getattr(args, "tags_only", False)
        or getattr(args, "covers_only", False)
        or getattr(args, "both", False)
        or getattr(args, "quiet", False)
        or ui.is_quiet()
        or getattr(args, "dry_run", False)
        or getattr(args, "offline", False)
        or getattr(args, "report", None)
        or getattr(args, "suggest_names", False)
        or getattr(args, "undo", None)
        or getattr(args, "undo_list", False)
        or getattr(args, "json", False)
        or getattr(args, "progress_json", False)
        or getattr(args, "atalho_json", False)
        or getattr(args, "atalho", False)
        or ui.atalho_ativo()
        or not capas_disponiveis
    ):
        return
    try:
        interativo = sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        interativo = False
    if not interativo:
        return
    from tidal_dl.auxiliares.demora import vigia_padrao  # noqa: PLC0415

    vigia = vigia_padrao()
    anterior = vigia.config.ativo
    vigia.config.ativo = False
    vigia.limpar_linha_viva()
    try:
        ui.emit_always("")
        ui.emit_always("O que atualizar?")
        ui.emit_always("  1) tags e capas   (padrão)")
        ui.emit_always("  2) só tags        (capa intacta; gênero Apple pode ser consultado)")
        ui.emit_always("  3) só capas       (tags intactas; COMMENT da capa atualiza)")
        while True:
            # A pergunta precisa estar na tela antes de esperar a
            # resposta (a-Shell não mostra o prompt bufferizado).
            sys.stdout.flush()
            entrada = await executores.perguntar_async("Escolha [1-3, Enter = 1]: ")
            resposta = entrada.strip()
            # Só o Enter vazio vale o padrão: espaços + Enter é
            # digitação, não confirmação -- pergunta de novo.
            if entrada == "" or resposta in ("1", "2", "3"):
                break
            ui.warn(f"Opção '{resposta}' não reconhecida: escolha 1, 2 ou 3 (Enter = 1).")
    finally:
        vigia.config.ativo = anterior
    if resposta == "2":
        args.tags_only = True
    elif resposta == "3":
        args.covers_only = True


def _handle_suggest_names(root: str, settings: Any) -> int:
    """``tags --suggest-names``: só lê as tags; não consulta o Tidal nem grava."""
    from ultra_core.tags import NOMES_COM_VIRGULA_PADRAO  # noqa: PLC0415

    from tidal_dl.auxiliares import name_suggest  # noqa: PLC0415
    from tidal_dl.configuracao.settings import nomes_com_virgula  # noqa: PLC0415

    if not os.path.isdir(root):
        ui.error(f"A pasta não existe no dispositivo: '{root}'")
        return 1
    ap = ui.apresentacao()
    ap.emitir(
        ap.painel(
            "TAGS --SUGGEST-NAMES",
            pares=[
                ("Pasta raiz", root),
                ("Modo", "só leitura (não consulta o Tidal nem grava)"),
            ],
        )
    )

    def progress(done: int, total: int) -> None:
        ui.emit(f"  {done}/{total} arquivos lidos")

    scanned = name_suggest.scan_directory(root, progress=progress)
    existentes = nomes_com_virgula(settings)
    suggestions = name_suggest.suggest_from_lists(
        scanned,
        protected=tuple(NOMES_COM_VIRGULA_PADRAO) + existentes,
    )
    if not suggestions:
        ui.ok("Nenhum artista com vírgula faltando: nada para adicionar ao config.ini.")
        return 0
    ap.emitir(
        ap.titulo_secao("Possíveis artistas com vírgula no nome (revise antes de usar)"),
        ap.lista(f"{item['name']}  ({item['files']} faixas)" for item in suggestions),
        ap.texto(
            "Eles aparecem sempre lado a lado, como se fossem um nome só. "
            "Se for o caso, adicione na seção [tidal] do config.ini:"
        ),
        ap.comando_sugerido(
            name_suggest.config_line(existentes, suggestions),
            rotulo="Linha do config.ini",
        ),
    )
    return 0


def _handle_report(root: str, destination: str) -> int:
    """``tags --report [ARQUIVO]``: só leitura; grava um HTML/CSV com os problemas."""
    from tidal_dl.biblioteca import library_report  # noqa: PLC0415

    if not os.path.isdir(root):
        ui.error(f"A pasta não existe no dispositivo: '{root}'")
        return 1
    ap = ui.apresentacao()
    ap.emitir(
        ap.painel(
            "TAGS --REPORT",
            pares=[
                ("Pasta raiz", root),
                ("Modo", "só leitura (relatório HTML/CSV dos problemas)"),
            ],
        )
    )

    def progress(done: int, total: int) -> None:
        ui.emit(f"  {done}/{total} arquivos lidos")

    records = library_report.scan_directory(root, progress=progress)
    if not records:
        ui.warn("Nenhum arquivo .flac/.mp3/.m4a encontrado na pasta.")
        return 1
    try:
        written = library_report.write_report(records, destination, root)
    except OSError as exc:
        ui.error(f"Relatório não gravado em '{destination}': {exc}. Ex.: --report ~/relatorio.html")
        return 1
    summary = library_report.summarize(records)
    ap.emitir(
        ap.resumo(
            "Resumo",
            [
                ui.LinhaResumo("Faixas analisadas", summary["total"]),
                ui.LinhaResumo(
                    "Com problemas",
                    summary["with_issues"],
                    tom="amarelo" if summary["with_issues"] else "cinza",
                ),
                *(
                    ui.LinhaResumo(library_report.ISSUES[code][0], count)
                    for code, count in summary["per_issue"].most_common(5)
                ),
            ],
            conclusao=f"Relatório salvo em: {written}",
        )
    )
    return 0


def _sem_marcador_no_indice(linhas: list[str]) -> list[str]:
    """Remove `[+]`/`[-]`/`[!]` antes de `[1/N]` no modo tags, mantendo a cor do status."""
    if not linhas:
        return linhas
    primeira = re.sub(
        r"^(\s*)((?:\x1b\[[0-9;]*m)*)\[[+\-!]\](\x1b\[0m)?\s+(\[\d+/\d+\])",
        lambda m: f"{m.group(1)}{m.group(2)}{m.group(4)}{m.group(3) or ''}",
        linhas[0],
    )
    return [primeira, *linhas[1:]]


_LIMIAR_VIVA_TAGS_S = 5.0


class _VivaTags:
    """Linha viva do ``tags`` em streaming: só após 5 s sem bloco.

    Mostra etapa/provedor/tempo da etapa ativa há mais tempo (e o teto
    dela, quando há -- capa Apple, 30 s), em uma linha física no
    stderr sem ocupar a última coluna (guia de 40 colunas no
    iPhone/a-Shell; largura consultada a cada desenho, girar o
    iPad não quebra nem duplica), com accent só no rótulo. Um
    branco antes e o bloco seguinte ocupa o lugar dela -- um
    branco entre blocos, nunca três. Some no bloco seguinte
    (:meth:`registrar_bloco` limpa e reinicia a contagem) e nunca vira
    linha permanente: o vigia de demora geral fica desligado durante
    o comando (ver ``cmd_tags``). ``--quiet``/Atalho/JSON e pipe/log
    (sem TTY) não recebem linha nenhuma. Sem thread nova: uma tarefa
    do laço principal, como o vigia de demora.
    """

    def __init__(
        self,
        *,
        limiar: float = _LIMIAR_VIVA_TAGS_S,
        escrever: Any = None,
        tty: bool | None = None,
        largura: Any = 80,
        cor: bool = False,
        accent: str = "",
        unicode_: bool = True,
        relogio: Any = time.monotonic,
        ativa: bool = True,
    ) -> None:
        if tty is None:
            tty = bool(getattr(sys.stderr, "isatty", lambda: False)())
        self._ativa = bool(ativa and tty)
        self._limiar = max(0.0, float(limiar))
        self._escrever = escrever
        self._largura = largura
        self._cor = bool(cor)
        self._accent = accent or ""
        self._unicode = bool(unicode_)
        self._relogio = relogio
        self._ultimo_bloco = float(relogio())
        self._etapas: dict[Any, tuple[str, str, float | None, float]] = {}
        self._linha = False
        self._parada = False
        self._tarefa: asyncio.Task | None = None

    def iniciar(self) -> None:
        """Arma a tarefa do laço principal (no-op fora da superfície)."""
        if not self._ativa or self._parada or self._tarefa is not None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._tarefa = loop.create_task(self._vigiar())

    async def _vigiar(self) -> None:
        intervalo = max(0.01, min(1.0, self._limiar / 5 if self._limiar else 1.0))
        try:
            while not self._parada:
                self.tick()
                await asyncio.sleep(intervalo)
        except asyncio.CancelledError:
            return

    def etapa(self, chave: Any, etapa: str, provedor: str, teto: float | None = None) -> None:
        """Registra a etapa corrente de um item (tempo zera ao trocar)."""
        atual = self._etapas.get(chave)
        if atual is not None and atual[:3] == (etapa, provedor, teto):
            return
        self._etapas[chave] = (etapa, provedor, teto, float(self._relogio()))

    def concluir_etapa(self, chave: Any) -> None:
        self._etapas.pop(chave, None)

    def registrar_bloco(self) -> bool:
        """Bloco permanente saiu: a viva some e a contagem recomeça.

        True se a viva estava na tela: o branco dela já separa e o
        bloco ocupa o lugar dela, sem ``blank`` somando outro.
        """
        estava = self._limpar()
        self._ultimo_bloco = float(self._relogio())
        return estava

    def parar(self) -> None:
        """Encerra sem resíduo (fim, Ctrl+C, pipe fechado)."""
        self._parada = True
        self._limpar()
        tarefa, self._tarefa = self._tarefa, None
        if tarefa is not None and not tarefa.done():
            tarefa.cancel()

    def _limpar(self) -> bool:
        if not self._linha:
            return False
        # Sem avançar: cursor no lugar da viva, branco dela acima;
        # o bloco/aviso seguinte escreve aí (um branco, não três).
        self._emitir("\r\033[K")
        self._linha = False
        return True

    def _emitir(self, texto: str) -> None:
        if self._escrever is not None:
            self._escrever(texto)
            return
        sys.stderr.write(texto)
        sys.stderr.flush()

    def tick(self, agora: float | None = None) -> None:
        """Redesenha a viva se venceu o limiar sem bloco; senão, limpa."""
        if not self._ativa or self._parada:
            return
        instante = float(self._relogio()) if agora is None else float(agora)
        if not self._etapas or instante - self._ultimo_bloco < self._limiar:
            self._limpar()
            return
        from tidal_dl.auxiliares.demora import _duracao, _montar_curta, _sem_acento

        etapa, provedor, teto, inicio = min(self._etapas.values(), key=lambda item: item[3])
        tempo = _duracao(instante - inicio)
        if teto:
            tempo = f"{tempo}/{teto:g}s"
        # Nunca a última coluna: o prefixo ``[*] `` conta na largura.
        # A viva mora no stderr: mede pelo fd dele (o stdout/COLUMNS
        # pode estar velho ao girar/dividir no a-Shell) e sem piso
        # de 20 -- tela mais estreita que isso quebrava e cada
        # redesenho virava uma linha nova.
        largura = self._largura() if callable(self._largura) else self._largura
        try:
            if sys.stderr.isatty():
                largura = min(int(largura or 80), os.get_terminal_size(sys.stderr.fileno()).columns)
        except Exception:
            pass
        texto = _montar_curta(
            etapa,
            provedor,
            [],
            tempo,
            max(1, max(8, int(largura or 80)) - 1 - 4),
            unicode=self._unicode,
        )
        if not self._unicode:
            texto = _sem_acento(texto)
        cabeca, _, resto = texto.partition(": ")
        rotulo = f"[*] {cabeca}: "
        linha = f"{self._accent}{rotulo}\033[0m{resto}" if self._cor and self._accent else f"{rotulo}{resto}"
        prefixo = "" if self._linha else "\n"
        self._emitir(prefixo + "\r\033[K" + linha)
        self._linha = True


@dataclass
class _ItemRetro:
    """Arquivo na ordem de exibição agrupada por álbum."""

    path: str
    ordem: int  # posição na varredura original (desempate estável)
    tags: dict = field(default_factory=dict)  # tags da pré-varredura
    assinatura: tuple | None = None  # (mtime_ns, tamanho) da pré-varredura
    dimensoes_capas: list | None = None  # dimensões das capas (bytes fora)
    ordenacao: Any = None  # (fontes, representações) da pré-varredura
    track_id: Optional[int] = None
    album_id: Optional[int] = None
    disco: int = 999
    numero: int = 9999
    indice: int = 0  # [i/N] na ordem de exibição
    resultado: Any = None
    bloco: list = field(default_factory=list)


@dataclass
class _GrupoRetro:
    """Álbum (chave = ID do álbum) ou o grupo final sem ID."""

    album_id: Optional[int]
    itens: list = field(default_factory=list)
    emitido: bool = False  # painel já saiu, com o primeiro item do grupo


@dataclass
class _PainelGrupoPendente:
    """Sentinela do painel do grupo p/ o ``EmissorOrdenado`` (#137).

    O painel depende do primeiro resultado do grupo (gênero/capa),
    que só existe quando o primeiro item conclui -- o emissor guarda
    o sentinela e o ``emitir`` monta o painel na hora da emissão,
    uma vez, junto do primeiro bloco do grupo.
    """

    grupo: _GrupoRetro


async def _pre_varredura(files: list[str], cache: Any, workers: int, run_limited: Any) -> list[_GrupoRetro]:
    """Agrupa a exibição por álbum a partir dos IDs gravados.

    Pré-varredura leve: lê as tags de cada arquivo (pool de scan) e,
    com API, resolve a faixa pelo ``TIDALTRACKID`` (cache reaproveitado
    no processamento, sem segunda consulta) para a chave ser sempre o
    ID do álbum resolvido -- homônimos/edições não se misturam e o
    mesmo álbum em pastas diferentes é um grupo só. Sem ID do álbum
    (ou resolução falhando sem ID gravado), o arquivo vai ao grupo
    final sem ID; erro de leitura também, e o processamento repete a
    leitura e mostra o erro no bloco da faixa. Grupos na ordem de
    primeira aparição; dentro do álbum, disco/faixa (da API quando
    resolvida, senão das tags) e a ordem original como desempate.
    ``--limit``/resume já cortaram ``files`` antes daqui, então o
    painel diz quantas faixas entraram de verdade.
    """
    vocabulario = vocabulario_tidal()

    def _sondar_sync(path: str) -> tuple[dict, tuple | None, list, Any]:
        # Um parse: tags + dimensões das capas (bytes descartados p/
        # não reter a capa de todos os arquivos em memória) + estado
        # de ordenação (fontes/representações do mesmo objeto).
        from ultra_core.tags import dimensoes_imagem  # noqa: PLC0415

        from tidal_dl.tags.sessao import abrir_audio  # noqa: PLC0415

        info = os.stat(path)
        aberto = abrir_audio(path, vocabulario=vocabulario)
        dimensoes = [dimensoes_imagem(capa) for capa in aberto.capas]
        ordenacao = estado_ordenacao(path, aberto.audio)
        return aberto.tags, (info.st_mtime_ns, info.st_size), dimensoes, ordenacao

    async def sondar(ordem: int, path: str) -> _ItemRetro:
        item = _ItemRetro(path=path, ordem=ordem)
        try:
            item.tags, item.assinatura, item.dimensoes_capas, item.ordenacao = await executores.rodar(
                "scan", _sondar_sync, path
            )
        except Exception:
            item.tags = {}
            return item
        item.track_id, item.album_id = extrair_ids(item.tags)
        item.disco = _int_tag(item.tags, "DISCNUMBER") or 1  # sem tag = disco 1
        item.numero = _int_tag(item.tags, "TRACKNUMBER") or 9999
        if cache is not None and item.track_id:
            try:
                track = await cache.track(item.track_id)
            except Exception:
                track = None  # o processamento tenta de novo e reporta
            if track is not None:
                item.album_id = track.album_id or item.album_id
                item.disco = track.volume_number or item.disco
                item.numero = track.track_number or item.numero
        return item

    itens = await run_limited(files, sondar, workers)
    grupos: list[_GrupoRetro] = []
    por_album: dict[int, _GrupoRetro] = {}
    sem_id = _GrupoRetro(album_id=None)
    for item in itens:
        if item.album_id:
            grupo = por_album.get(item.album_id)
            if grupo is None:
                grupo = _GrupoRetro(album_id=item.album_id)
                por_album[item.album_id] = grupo
                grupos.append(grupo)
            grupo.itens.append(item)
        else:
            sem_id.itens.append(item)
    if sem_id.itens:
        grupos.append(sem_id)
    indice = 0
    for grupo in grupos:
        grupo.itens.sort(key=lambda item: (item.disco, item.numero, item.ordem))
        for item in grupo.itens:
            indice += 1
            item.indice = indice
    return grupos


def _genero_painel(resultados: list, modo: str) -> str:
    """Linha Gênero do painel: gêneros uma vez, com a fonte."""
    if modo == "covers":
        generos: list[str] = []
        for resultado in resultados:
            for genero in resultado.generos:
                if genero.casefold() not in {g.casefold() for g in generos}:
                    generos.append(genero)
        if generos:
            return " · ".join(generos) + " (arquivo; --covers-only não toca)"
        return "não consultado (--covers-only não toca)"
    if any(resultado.genero_fonte == "removido" for resultado in resultados):
        return "removido (no_genre_tag)"
    generos = []
    fontes: list[str] = []
    conjuntos = set()
    for resultado in resultados:
        if resultado.generos:
            conjuntos.add(tuple(g.casefold() for g in resultado.generos))
        for genero in resultado.generos:
            if genero.casefold() not in {g.casefold() for g in generos}:
                generos.append(genero)
        if resultado.genero_fonte and resultado.genero_fonte not in fontes:
            fontes.append(resultado.genero_fonte)
    if not generos:
        return "sem gênero em nenhuma fonte (existente mantido)"
    texto = " · ".join(generos)
    rotulos = {"Tidal": "Tidal", "Apple": "Apple", "arquivo": "arquivo"}
    sufixo = " + ".join(rotulos.get(fonte, fonte) for fonte in fontes)
    if len(conjuntos) > 1:
        sufixo = f"{sufixo}; varia por faixa" if sufixo else "varia por faixa"
    return f"{texto} ({sufixo})" if sufixo else texto


def _capa_painel(resultados: list, modo: str, total_grupo: int | None = None) -> str:
    """Linha Capa do painel: busca única reaproveitada, aviso uma vez.

    No streaming o painel sai com o primeiro item do grupo: o total
    reaproveitado é o do grupo inteiro, não o dos já concluídos.
    """
    total = total_grupo or len(resultados)
    if modo == "tags":
        return "não pesquisada nem alterada (--tags-only)"
    trocadas = sum(1 for resultado in resultados if resultado.capa_trocada)
    if trocadas:
        if total > 1:
            texto = f"Apple única, reaproveitada nas {total} faixas"
            if len(resultados) >= total and trocadas < total:
                texto += f" ({trocadas} trocada(s), decisão por faixa)"
            return texto
        return "Apple (faixa única do álbum)"
    pesquisadas = [r for r in resultados if r.capa_outcome != "not_searched"]
    if pesquisadas:
        linha = _linha_capa(pesquisadas[0])
        if total > 1:
            return f"busca única reaproveitada nas {total} faixas; {linha}"
        return linha
    return "não pesquisada"


def _painel_grupo(ap: Any, grupo: _GrupoRetro, modo: str, primeiro: Any = None) -> list:
    """Painel ÁLBUM (ou SEM ID DO TIDAL) do grupo, uma vez só.

    Sai junto do primeiro item concluído do grupo (streaming, sem
    esperar o álbum fechar): gênero/capa são os desse item, com o
    total de faixas do grupo. Tela estreita (iPhone/a-Shell): painel
    curto -- título, artista · N de M faixas, gênero e capa, sem
    espremer. Larga: Título, Artista, Tipo, Faixas N de M, Gênero com
    a fonte e Capa reaproveitada.
    """
    resultados = (
        [primeiro]
        if primeiro is not None
        else [item.resultado for item in grupo.itens if item.resultado is not None]
    )
    total = len(grupo.itens)
    estreito = ap.largura < 60
    if grupo.album_id is None:
        if modo == "covers":
            linhas = [
                f"{total} arquivo(s): só capas, sem ID p/ validar na Apple",
                "gênero intocado, nenhuma tag regravada",
            ]
            pares = [
                ("Faixas", f"{total} sem ID do Tidal"),
                ("Modo", "só capas; sem ID, nada é regravado"),
                ("Gênero", "intocado (--covers-only)"),
                ("Capa", "não pesquisada (sem ID do Tidal)"),
            ]
        else:
            linhas = [
                f"{total} arquivo(s): só normalização local",
                "gênero existente convertido, nenhum inventado",
            ]
            pares = [
                ("Faixas", f"{total} sem ID do Tidal"),
                ("Modo", "só normalização local"),
                ("Gênero", "existente convertido conforme o multi-tags; nenhum inventado"),
                ("Capa", "não pesquisada (sem ID do Tidal)"),
            ]
        if estreito:
            return ap.painel("SEM ID DO TIDAL", linhas=linhas)
        return ap.painel("SEM ID DO TIDAL", pares=pares)
    referencia = next(
        (r for r in resultados if r.album_titulo),
        resultados[0] if resultados else None,
    )
    titulo = (referencia.album_titulo if referencia else "") or f"Álbum {grupo.album_id}"
    artista = referencia.album_artista if referencia else ""
    tipo = referencia.album_tipo if referencia else ""
    total_album = max((r.album_total_faixas for r in resultados), default=0)
    if total_album >= total and total_album:
        faixas_texto = f"{total} de {total_album} encontradas"
        faixas_curto = f"{total} de {total_album} faixas"
    elif total_album:
        faixas_texto = f"{total} encontradas (álbum com {total_album})"
        faixas_curto = f"{total} faixas (álbum com {total_album})"
    else:
        faixas_texto = f"{total} encontrada(s)"
        faixas_curto = f"{total} faixa(s)"
    genero = _genero_painel(resultados, modo)
    capa = _capa_painel(resultados, modo, total)
    if estreito:
        linhas = [titulo]
        linhas.append(f"{artista} · {faixas_curto}" if artista else faixas_curto)
        linhas.append(f"Gênero: {genero}")
        linhas.append(f"Capa: {capa}")
        return ap.painel("ÁLBUM", linhas=linhas)
    pares = [("Título", titulo)]
    if artista:
        pares.append(("Artista", artista))
    if tipo:
        pares.append(("Tipo", tipo))
    pares.append(("Faixas", faixas_texto))
    pares.append(("Gênero", genero))
    pares.append(("Capa", capa))
    return ap.painel("ÁLBUM", pares=pares)


async def cmd_tags(
    args: Any,
    *,
    directory: str,
    settings: Any = None,
    api: Any = None,
    journal_base: Optional[str] = None,
    buscador_capa: Any = None,
) -> int:
    """``tags`` em streaming (ver docstring do módulo).

    O vigia de demora geral fica desligado durante o comando: a
    espera aqui é a linha viva própria (5 s sem bloco, some no bloco)
    e nenhuma linha permanente de demora sai no meio dos blocos. O
    estado anterior volta no fim, inclusive em Ctrl+C/pipe fechado.
    """
    from tidal_dl.auxiliares.demora import vigia_padrao  # noqa: PLC0415

    vigia = vigia_padrao()
    anterior = vigia.config.ativo
    vigia.config.ativo = False
    try:
        return await _cmd_tags_impl(
            args,
            directory=directory,
            settings=settings,
            api=api,
            journal_base=journal_base,
            buscador_capa=buscador_capa,
        )
    finally:
        vigia.config.ativo = anterior
        vigia.limpar_linha_viva()


async def _cmd_tags_impl(
    args: Any,
    *,
    directory: str,
    settings: Any = None,
    api: Any = None,
    journal_base: Optional[str] = None,
    buscador_capa: Any = None,
) -> int:
    from tidal_dl.tags.retro_journal import DiarioRetro, abrir_progresso, cmd_undo  # noqa: PLC0415

    # Superfície limpa: Atalho e JSON explícito não recebem
    # apresentação nem linha viva (o resultado é o resumo dele / o
    # canal estruturado); --quiet cala a apresentação pelo terminal e
    # a viva aqui. `progress_json` persistente do perfil e
    # TIDAL_DL_DEMORA=json são do progresso de download/dos avisos de
    # espera — não pedem JSON do tags e não calam a prévia/resumo
    # (senão o --dry-run terminaria sem mostrar o que mudaria).
    json_modo = bool(
        getattr(args, "json", False)
        or getattr(args, "progress_json", False)
        or getattr(args, "atalho_json", False)
    )
    suprimir = json_modo or ui.atalho_ativo() or bool(getattr(args, "atalho", False))
    # A viva é aviso de espera: o modo do ambiente (off/quiet/json)
    # desliga a linha em texto sem calar a apresentação em stdout.
    modo_env = (os.environ.get("TIDAL_DL_DEMORA") or os.environ.get("ULTRA_CORE_DEMORA", "")).strip().lower()
    viva_env_off = modo_env in {"off", "0", "nao", "não", "false", "quiet", "json"}

    def avisar(mensagem: str) -> None:
        if not json_modo:
            ui.warn(mensagem)

    def errar(mensagem: str) -> None:
        if not json_modo:
            ui.error(mensagem)

    root = os.path.expanduser(getattr(args, "DIR", None) or directory)
    desfazer = cmd_undo(journal_base, "tags", args, ui)
    if desfazer is not None:
        return desfazer
    try:
        settings = _settings_efetivo(args, settings)
    except Exception as exc:
        errar(str(exc))
        return 1
    # Só leitura das tags locais: também não precisa de login (como no qobuz,
    # suggest-names tem precedência sobre report).
    if getattr(args, "suggest_names", False):
        return _handle_suggest_names(root, settings)
    if getattr(args, "report", None):
        return _handle_report(root, args.report)
    if not os.path.isdir(root):
        errar(f"A pasta não existe no dispositivo: '{root}'")
        return 1
    try:
        # Capa só é pesquisada com API/buscador e fora do --offline:
        # sem isso a pergunta não oferece "só capas" (ver _escolher_modo).
        await _escolher_modo(
            args,
            capas_disponiveis=(api is not None or buscador_capa is not None)
            and not getattr(args, "offline", False),
        )
    except (EOFError, KeyboardInterrupt):
        # Cancelou na pergunta, antes de varrer/gravar qualquer coisa:
        # nada foi alterado e o padrão NÃO entra no lugar da resposta.
        ui.emit_always("")
        avisar("Cancelado na escolha do modo: nada foi alterado.")
        return 130
    modo = resolve_mode(
        bool(getattr(args, "covers_only", False)),
        bool(getattr(args, "tags_only", False)),
    )
    force_covers = _force_covers_requested(args)
    resume, incremental = _retomada_tags(args)
    calcular_replaygain = bool(getattr(args, "calcular_replaygain", False))
    replaygain_tolerante = bool(getattr(args, "replaygain_tolerante", False))
    if replaygain_tolerante and not calcular_replaygain:
        avisar("--replaygain-tolerante exige --calcular-replaygain; opção ignorada.")
        replaygain_tolerante = False
    if modo == "covers" and calcular_replaygain:
        avisar("--calcular-replaygain não vale com --covers-only.")
        calcular_replaygain = False
        replaygain_tolerante = False
    if force_covers:
        if modo == "tags":
            avisar("--force-covers não troca capa em --tags-only (Apple só gênero).")
        else:
            avisar("Capas forçadas: Apple substitui mesmo se pior (--undo).")
    dry = bool(getattr(args, "dry_run", False))
    offline = bool(getattr(args, "offline", False))
    limit = int(getattr(args, "limit", None) or 0)
    workers = int(getattr(args, "max_workers", None) or getattr(settings, "max_workers", None) or 1)
    workers = max(1, min(workers, 3))  # máximo efetivo, igual ao qobuz
    usar_api = api is not None and not offline

    # Progresso por modo (como o qobuz): o padrão mantém o arquivo
    # histórico; só-tags/só-capas não marcam o outro modo como feito.
    progresso = abrir_progresso(
        journal_base,
        "tags" if modo == "both" else f"tags_{modo}",
        root,
        resume=resume,
        incremental=incremental,
        dry_run=dry,
        ui=ui,
        # Checkpoint anterior ao TITLESORT/ALBUMSORT exato não prova
        # arquivo feito: sem a geração, o --incremental pulava o já
        # processado e o código de ordenação errado nunca corrigia.
        # --covers-only não mexe em metadado: geração nenhuma.
        geracao=None if modo == "covers" else "sort-exato",
    )
    ap = ui.apresentacao()
    viva = _VivaTags(
        limiar=_LIMIAR_VIVA_TAGS_S,
        ativa=not suprimir and not ui.is_quiet() and not viva_env_off,
        largura=ui.raw_width,
        cor=ui.color_enabled(),
        accent=ui.padrao.accent.escape,
        unicode_=ui.unicode_enabled(),
    )

    def emitir(*blocos: Any) -> None:
        """Bloco permanente do streaming: respiro 1, flush, viva some.

        Com o renderer (#137), o respiro é do tipo do bloco (painel
        1 antes/depois, seção 1 entre) e nenhum ``blank`` local entra;
        a viva rica local continua nomeando etapa/provedor/teto e some
        no bloco, que ocupa o lugar dela (o branco dela já separa --
        o primeiro bloco vira linha colada p/ não somar o segundo).
        Sem renderer, ponte antiga: um respiro antes de cada bloco.
        Flush mesmo em pipe p/ o bloco concluído aparecer na hora.
        Atalho/JSON não recebem nada; --quiet cala pelo terminal.
        """
        if suprimir:
            return
        try:
            resolvidos: list[Any] = []
            for bloco in blocos:
                if isinstance(bloco, _PainelGrupoPendente):
                    grupo = bloco.grupo
                    primeiro = grupo.itens[0].resultado if grupo.itens else None
                    resolvidos.append(ui.bloco_painel(_painel_grupo(ap, grupo, modo, primeiro=primeiro)))
                else:
                    resolvidos.append(bloco)
            if ui.TEM_RENDERER:
                if viva.registrar_bloco() and resolvidos:
                    primeiro_bloco = resolvidos[0]
                    if ui.Bloco is not None and isinstance(primeiro_bloco, ui.Bloco):
                        resolvidos[0] = ui.Bloco.linha(primeiro_bloco.linhas)
                ui.emitir_blocos(*resolvidos)
            else:
                if not viva.registrar_bloco():
                    ui.blank()
                ap.emitir(*resolvidos)
            if not ui.is_quiet():
                sys.stdout.flush()
        except BaseException:
            viva.parar()  # pipe fechado/Ctrl+C: sem viva órfã no stderr
            raise

    # Scan fora do loop (pool de scan): biblioteca grande não trava a
    # tela nem a linha viva antes do cabeçalho.
    viva.etapa("scan", "Varredura", "local")
    viva.iniciar()
    try:
        files, pulados = await executores.rodar("scan", _varrer_arquivos, root, progresso, limit)
    except KeyboardInterrupt:
        viva.parar()
        avisar("Interrompido. Rode de novo com --resume para continuar.")
        return 130
    except BaseException:
        viva.parar()
        raise
    finally:
        viva.concluir_etapa("scan")

    diario = None
    if journal_base and not dry and not getattr(args, "no_undo", False):
        try:
            diario = DiarioRetro.create(journal_base, "tags", root, incluir_lrc=True)
        except OSError as exc:
            viva.parar()
            errar(f"Sem registro p/ desfazer ({exc}). Nada alterado; --no-undo roda sem backup.")
            return 1

    stats = {
        "regravados": 0,
        "com_mudancas": 0,
        "sem_mudancas": 0,
        "sem_id": 0,
        "falhas": 0,
        "renomeados": 0,
    }
    if dry:
        rotulo_modo = "simulação (--dry-run)"
    elif modo == "covers":
        rotulo_modo = "SOMENTE CAPAS (metadados preservados; links Apple no COMMENT podem ser atualizados)"
    elif modo == "tags":
        rotulo_modo = "SOMENTE TAGS (capa intacta; gênero Apple pode ser consultado)"
    elif usar_api:
        rotulo_modo = "tags e capas pela API do Tidal (IDs gravados/link tags)"
    elif offline:
        rotulo_modo = "normalizar local (--offline, sem rede; capa não pesquisada)"
    else:
        rotulo_modo = "normalizar local (sem login; rode `tidal-dl login` p/ a API e as capas)"
    pares_cabecalho: list = [
        ("Pasta raiz", root),
        ("Arquivos", f"{len(files)}" + (f" (+{pulados} pulados)" if pulados else "")),
    ]
    if dry:
        pares_cabecalho.append(
            ui.Par(
                "SIMULAÇÃO",
                "nenhum arquivo será alterado (--dry-run)",
                tom_rotulo="amarelo",
            )
        )
    pares_cabecalho.append(("Modo", rotulo_modo))
    if modo != "covers":
        pares_cabecalho.append(
            (
                "Multi-tags",
                "ATIVADO" if getattr(settings, "multi_value_tags", False) else "DESATIVADO",
            )
        )
        if getattr(settings, "continuous_track_numbers", False):
            pares_cabecalho.append(("Numeração", "contínua 1..N em multi-disco"))
    if modo != "tags":
        pares_cabecalho.append(
            (
                "Capas Apple",
                "procurando e substituindo quando validada"
                if usar_api or buscador_capa is not None
                else "não pesquisadas (sem login/API)",
            )
        )
    pares_cabecalho.append(("Paralelismo", f"{workers} arquivo(s) por vez"))
    if calcular_replaygain:
        descricao_replaygain = "preenche GAIN/PEAK ausentes com FFmpeg (-18 LUFS)"
        if replaygain_tolerante:
            descricao_replaygain += "; recuperação tolerante ativada (pode medir áudio parcial)"
        pares_cabecalho.append(("ReplayGain local", descricao_replaygain))
    emitir(
        ui.bloco_painel(ap.painel("TAGS RETROATIVAS", pares=pares_cabecalho)),
        ui.bloco_secao(
            ap.legenda_cores(
                [
                    ("verde", "tags e/ou capa seriam atualizadas" if dry else "tags e/ou capa atualizadas"),
                    ("amarelo", "atenção: algo ficou pendente"),
                    ("cinza", "já normalizado, nada a alterar"),
                    ("vermelho", "erro ao ler ou gravar"),
                ]
            )
        ),
    )
    if not files:
        emitir(
            ui.bloco_secao(
                ap.conclusao(
                    "Nenhum arquivo de áudio encontrado nesta pasta.",
                    status="atencao",
                )
            )
        )
        viva.parar()
        if diario is not None:
            diario.fechar()
        if progresso is not None:
            progresso.finish()
        return 0

    cache = _CacheAlbuns(api) if usar_api else None
    cache_capas = None
    cache_generos = None
    if modo != "tags" and (usar_api or buscador_capa is not None):
        if buscador_capa is not None:

            async def _buscador(album: Any, track: Any, faixas: list) -> tuple:
                resultado = await buscador_capa(album, track)
                if len(resultado) == 3:
                    dados, fonte, motivo = resultado
                    return dados, fonte, motivo, None if dados else "not_found"
                return resultado
        else:

            async def _buscador(album: Any, track: Any, faixas: list) -> tuple:
                return await _buscar_capa_apple(api, album, track, faixas, forcar=force_covers)

        cache_capas = _CacheCapas(_buscador)
    if modo in ("tags", "both") and usar_api:
        cache_generos = GenreLookup(api)

    # Streaming: pré-varredura dos IDs só p/ índice e grupo; o pool
    # processa em paralelo (--max-workers), mas os blocos saem com
    # flush na ordem certa (álbuns na ordem da varredura, faixas na
    # ordem dentro do álbum): concluído posterior bufferiza até os
    # predecessores saírem. O painel
    # ÁLBUM (ou SEM ID DO TIDAL) sai uma vez, junto do primeiro item
    # concluído do grupo. Sem API (--offline/sem login) não há painel
    # nem busca. Um pipe fechado (BrokenPipe) é detectado no primeiro
    # bloco e para o lote, em vez de regravar a pasta toda sem leitor.
    from tidal_dl.downloads.downloader import run_limited  # noqa: PLC0415

    viva.etapa("pre", "Pré-varredura", "Tidal" if usar_api else "local")
    try:
        grupos = await _pre_varredura(files, cache, workers, run_limited)
    except KeyboardInterrupt:
        viva.parar()
        avisar("Interrompido. Rode de novo com --resume para continuar.")
        return 130
    except BaseException:
        viva.parar()
        raise
    finally:
        viva.concluir_etapa("pre")
    itens_exibicao = [item for grupo in grupos for item in grupo.itens]
    grupo_do_item = {id(item): grupo for grupo in grupos for item in grupo.itens}
    # Ordenação é só do tags (#137): EmissorOrdenado do núcleo
    # bufferiza quem conclui fora de ordem e emite com flush na ordem
    # álbum/faixa, painel do grupo uma vez. A viva rica local
    # (etapa/provedor/teto) continua sendo a linha de espera; o
    # emissor não ganha vigia própria p/ não haver duas vivas.
    # Sem renderer, buffer local equivalente como ponte.
    emissor = ui.emissor_ordenado(
        [
            (
                id(grupo),
                _PainelGrupoPendente(grupo) if usar_api else None,
                [id(item) for item in grupo.itens],
            )
            for grupo in grupos
        ],
        emitir=emitir,
    )
    trava_emissao = asyncio.Lock()
    ordem_emissao = {id(item): pos for pos, item in enumerate(itens_exibicao)}
    prontos: dict[int, _ItemRetro] = {}
    proxima_posicao = [0]

    async def emitir_item(item: _ItemRetro) -> None:
        """Bufferiza e emite com flush na ordem álbum/faixa.

        Paralelo continua; bloco posterior só sai depois dos
        predecessores. Ctrl+C mantém os já emitidos e não emite
        fantasma dos bufferizados. Painel do álbum uma vez, no
        início do grupo.
        """
        if emissor is not None:
            emissor.concluir(id(item), ui.bloco_secao(item.bloco))
            return
        async with trava_emissao:
            prontos[ordem_emissao[id(item)]] = item
            while proxima_posicao[0] in prontos:
                atual = prontos.pop(proxima_posicao[0])
                proxima_posicao[0] += 1
                grupo = grupo_do_item.get(id(atual))
                if usar_api and grupo is not None and not grupo.emitido:
                    grupo.emitido = True
                    emitir(
                        ui.bloco_painel(_painel_grupo(ap, grupo, modo, primeiro=atual.resultado)),
                        ui.bloco_secao(atual.bloco),
                    )
                else:
                    emitir(ui.bloco_secao(atual.bloco))

    async def processar(item: _ItemRetro) -> None:
        path = item.path
        index = item.indice
        chave_viva = f"item-{index}"

        def etapa_item(nome: str, provedor: str, teto: float | None = None) -> None:
            viva.etapa(chave_viva, nome, provedor, teto)

        etapa_item("Tags", "Tidal" if usar_api else "local")
        # Tags/dimensões da pré-varredura só valem se o arquivo não
        # mudou desde lá (mtime+tamanho); mudou, o processamento relê.
        antes_conhecido: dict | None = None
        dimensoes_capas: list | None = None
        ordenacao_conhecida: Any = None
        if item.assinatura is not None:
            try:
                info = os.stat(path)
                if (info.st_mtime_ns, info.st_size) == item.assinatura:
                    antes_conhecido = item.tags
                    dimensoes_capas = item.dimensoes_capas
                    ordenacao_conhecida = item.ordenacao
            except OSError:
                pass
        try:
            if usar_api and cache is not None:
                resultado = await _processar_com_api(
                    path,
                    api,
                    cache,
                    dry_run=dry,
                    diario=diario,
                    settings=settings,
                    modo=modo,
                    force_covers=force_covers,
                    cache_capas=cache_capas,
                    cache_generos=cache_generos,
                    calcular_replaygain=calcular_replaygain,
                    replaygain_tolerante=replaygain_tolerante,
                    antes_conhecido=antes_conhecido,
                    dimensoes_capas=dimensoes_capas,
                    ordenacao_conhecida=ordenacao_conhecida,
                    etapa=etapa_item,
                )
            elif modo == "covers":
                # Só capas sem API: nenhuma tag é regravada e a capa
                # não é pesquisada (sem prova de identidade).
                from ultra_core.tags import ler_tags  # noqa: PLC0415

                antes = (
                    antes_conhecido
                    if antes_conhecido is not None
                    else await executores.rodar("pos", ler_tags, path, vocabulario_tidal())
                )
                resultado = ResultadoArquivo(
                    path=path,
                    rotulo=_rotulo(antes, path),
                    fonte="local",
                    capa_outcome="not_searched",
                    capa_detalhe="sem login/API: capa não pesquisada",
                    gravado=False,
                )
                _preencher_info_local(resultado, antes)
            else:
                etapa_item("Gravação", "local")

                async def _gravar_offline() -> ResultadoArquivo:
                    snap = (
                        await executores.rodar("pos", _snapshot, diario, path, antes_conhecido)
                        if diario is not None and not dry
                        else None
                    )
                    resultado_local = await executores.rodar(
                        "pos",
                        processar_arquivo,
                        path,
                        dry_run=dry,
                        settings=settings,
                        calcular_replaygain=calcular_replaygain,
                        replaygain_tolerante=replaygain_tolerante,
                        antes_conhecido=antes_conhecido,
                        ordenacao_conhecida=ordenacao_conhecida,
                    )
                    if diario is not None and not dry:
                        await executores.rodar("pos", _registrar_diario, diario, snap, resultado_local)
                    return resultado_local

                resultado = await _aguardar_sem_perder(_gravar_offline())
                if modo == "both":
                    resultado.capa_detalhe = "sem login/API: capa não pesquisada"
        except Exception as exc:
            # Erro numa faixa: bloco vermelho dentro do álbum dela, o
            # resto do álbum (e da biblioteca) continua.
            stats["falhas"] += 1
            resultado = ResultadoArquivo(
                path=path,
                rotulo=os.path.basename(path),
                status="falha",
                erro=str(exc),
                gravado=False,
            )
            _preencher_info_local(resultado, item.tags)
            item.resultado = resultado
            item.bloco = _sem_marcador_no_indice(
                ap.bloco_item(
                    ui.BlocoItem(
                        os.path.basename(path),
                        status="erro",
                        indice=f"[{ui.format_index(index, len(files))}]",
                        detalhes=[("Erro", str(exc))],
                    )
                )
            )
            if progresso is not None:
                progresso.record(path, "falha")
            try:
                await emitir_item(item)
            finally:
                viva.concluir_etapa(chave_viva)
            return
        if resultado.status == "sem_id":
            stats["sem_id"] += 1
        alterado = bool(resultado.mudancas or resultado.capa_trocada)
        if alterado:
            stats["com_mudancas"] += 1
        else:
            stats["sem_mudancas"] += 1
        detalhes: list = []
        if alterado:
            detalhes.append(
                (
                    "Resultado",
                    f"{'regravaria' if dry else 'regravado'} com "
                    f"{len(resultado.mudancas)} mudança(s)"
                    + (" (pela API)" if resultado.fonte == "api" else " (normalização local)"),
                )
            )
        elif resultado.status == "sem_id":
            detalhes.append(
                (
                    "Resultado",
                    "sem ID do Tidal gravado: só normalização local, já normalizado",
                )
            )
        else:
            detalhes.append(("Resultado", "já normalizado"))
        if resultado.renomeado_para:
            stats["renomeados"] += 1
            detalhes.append(
                (
                    "Arquivo",
                    ("renomearia só o marcador: " if dry else "renomeado só o marcador: ")
                    + f"{os.path.basename(path)} -> {os.path.basename(resultado.renomeado_para)}",
                )
            )
        elif resultado.renomeio_motivo:
            detalhes.append(("Arquivo", f"não renomeado ({resultado.renomeio_motivo})"))
        if modo != "tags":
            detalhes.append(("Capa", _linha_capa(resultado)))
            if resultado.capa_detalhe and resultado.capa_outcome != "replaced":
                detalhes.append(("Detalhe da capa", resultado.capa_detalhe))
        if resultado.replaygain_detalhe:
            detalhes.append(("ReplayGain", resultado.replaygain_detalhe))
        sinal_letra = _sinal_letra_fora_alvo(item.tags, settings) if modo != "covers" else ""
        if sinal_letra:
            detalhes.append(("Letra", sinal_letra))
        # Sem posição [01/12] no título: o índice do lote [03/16] já
        # diz onde o arquivo está; sem ID e capa não achada são
        # atenção amarela, mesmo quando algo foi alterado.
        atencao = (
            resultado.status == "sem_id"
            or resultado.capa_outcome in _CAPA_ATENCAO
            or bool(sinal_letra)
            or bool(resultado.renomeio_motivo)
        )
        item.resultado = resultado
        item.bloco = _sem_marcador_no_indice(
            ap.bloco_item(
                ui.BlocoItem(
                    resultado.rotulo or os.path.basename(path),
                    status="atencao" if atencao else "alterado" if alterado else "inalterado",
                    indice=f"[{ui.format_index(index, len(files))}]",
                    detalhes=detalhes,
                    diffs=resultado.diffs,
                )
            )
        )
        if not dry and resultado.gravado:
            stats["regravados"] += 1
        if progresso is not None:
            # Renomeado marca pelo nome novo (incremental não repete).
            progresso.record(resultado.path if not dry else path, resultado.status)
        try:
            await emitir_item(item)
        finally:
            viva.concluir_etapa(chave_viva)

    async def executar(indice: int, item: _ItemRetro) -> None:
        await processar(item)

    try:
        # Pool com backpressure via run_limited (workers fixos + fila
        # limitada, sem tarefa/coroutine por arquivo). Falha de
        # arquivo já vira stats/bloco dentro de processar; exceção que
        # escapa dele (ex.: BrokenPipeError ao imprimir o bloco, com o
        # leitor do pipe fechado) é fatal via is_fatal do pool do
        # ultra-core 0.9.1: cancela os arquivos ainda
        # na fila em vez de continuar gravando sem conseguir imprimir,
        # e sobe aqui. Ctrl+C idem, como KeyboardInterrupt (130), com
        # os blocos já concluídos na tela e sem resumo.
        await run_limited(itens_exibicao, executar, workers)
    except KeyboardInterrupt:
        if emissor is not None:
            emissor.cancelar()  # buffer não emitido não vira fantasma
        viva.parar()
        avisar("Interrompido. Rode de novo com --resume para continuar.")
        return 130
    except BaseException:
        if emissor is not None:
            emissor.cancelar()
        viva.parar()
        raise
    if emissor is not None:
        emissor.finalizar()
    if diario is not None:
        diario.fechar()
    if progresso is not None:
        progresso.finish()
    # Resumo igual ao do qobuz, sem os extras que ele não tem aqui:
    # nada de Álbuns/API/local/Gênero/Campos/Capas -- o painel de cada
    # álbum e o bloco de cada arquivo já disseram isso em streaming.
    linhas_resumo: list = [
        ui.LinhaResumo("Arquivos analisados", len(files), "faixas encontradas na pasta"),
        ui.LinhaResumo(
            "Seriam atualizados" if dry else "Atualizados",
            stats["com_mudancas"],
            "tags e/ou capa",
            tom="verde" if stats["com_mudancas"] else "cinza",
        ),
        ui.LinhaResumo("Já corretos", stats["sem_mudancas"], "nada a alterar", tom="cinza"),
    ]
    if stats["renomeados"]:
        linhas_resumo.append(
            ui.LinhaResumo(
                "Seriam renomeados (só marcador)" if dry else "Renomeados (só marcador)",
                stats["renomeados"],
                "nome ajustado p/ exatamente um 🅴 (ou nenhum, se limpa)",
                tom="verde",
            )
        )
    if pulados:
        linhas_resumo.append(
            ui.LinhaResumo(
                "Pulados (já feitos)",
                pulados,
                "processados antes e sem alteração (--incremental/--resume)",
                tom="cinza",
            )
        )
    linhas_resumo += [
        ui.LinhaResumo(
            "Sem ID do Tidal",
            stats["sem_id"],
            "sem TIDALTRACKID/link gravado",
            tom="amarelo" if stats["sem_id"] else "cinza",
        ),
        ui.LinhaResumo(
            "Erros",
            stats["falhas"],
            "falhas ao ler ou gravar",
            tom="vermelho" if stats["falhas"] else "cinza",
        ),
    ]
    if not dry:
        linhas_resumo.insert(
            1, ui.LinhaResumo("Regravados", stats["regravados"], "arquivos gravados de fato")
        )
    blocos_resumo: list = [
        ui.bloco_secao(
            ap.resumo(
                "Resumo da simulação" if dry else "Resumo",
                linhas_resumo,
                conclusao=(
                    "Simulação concluída -- nenhum arquivo foi alterado."
                    if dry
                    else "Tags retroativas concluídas."
                ),
                status_conclusao="erro" if stats["falhas"] else "alterado",
                comando=("tidal-dl tags" + (" --offline" if offline else "") + (f" {root}" if root else ""))
                if dry
                else "",
                rotulo_comando="Para aplicar de verdade",
            )
        )
    ]
    if diario is not None and diario.recorded:
        blocos_resumo.append(
            ui.bloco_secao(
                ap.comando_sugerido(
                    "tidal-dl tags --undo",
                    rotulo="Para desfazer",
                    sufixo=f"({diario.recorded} arquivo(s) guardados)",
                )
            )
        )
    try:
        emitir(*blocos_resumo)
    finally:
        viva.parar()
    return 1 if stats["falhas"] else 0
