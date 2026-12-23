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
(quem mexe em letra é o ``lyrics``); gênero vem da API v1/v2 quando
disponível, ou da Apple Music como fallback validado; se
nenhuma fonte o confirma, o gênero válido existente fica e sentinelas
como ``None`` são removidas, salvo ``no_genre_tag``; ReplayGain de álbum
existente fica (só o manifesto de playback o traz, e retaguear não baixa
áudio). ReplayGain/peak zero da API v1 contam como ausência no retag.
Campo factual que a API devolve vazio/ausente (BPM, ISRC,
BARCODE, COPYRIGHT, LABEL, DATE, totais, RELEASETYPE, MEDIATYPE, sorts,
IDs, ReplayGain de faixa) NÃO apaga o valor existente: ausência
preserva, só valor novo substitui -- igual ao qobuz. Remoção automática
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
que antes dividia sempre. O COMMENT técnico
existente é preservado (ele registra a qualidade ENTREGUE no download,
que o retroativo não conhece), só ganhando as linhas de link que
faltarem; sem COMMENT, um é montado sem alegar qualidade entregue.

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
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from tidal_dl import ui
from tidal_dl.api.genre_lookup import GenreLookup, generos_validos
from tidal_dl.auxiliares import executores
from tidal_dl.tags.metadata import CAMPOS_BOOLEANOS, campos_desligados, vocabulario_tidal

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
        "GENRE",
        "TIDALTRACKID",
        "TIDALALBUMID",
        "REPLAYGAIN_TRACK_GAIN",
        "REPLAYGAIN_TRACK_PEAK",
    }
)

_RE_TRACK_URL = re.compile(r"tidal\.com/(?:browse/)?track/(\d+)")
_RE_ALBUM_URL = re.compile(r"tidal\.com/(?:browse/)?album/(\d+)")


def _opcoes(settings: Any, remover: frozenset = frozenset()):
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
    return OpcoesTags(
        multi_value_fields=CAMPOS_MULTI_VALOR_PADRAO if multi else frozenset(),
        nomes_com_virgula=frozenset(NOMES_COM_VIRGULA_PADRAO) | frozenset(nomes_com_virgula(settings)),
        remover_chaves=frozenset(remover) | _campos_desligados(settings),
        aplicar_link_tags=not getattr(settings, "no_link_tags", False),
    )


def resolve_mode(covers_only: bool = False, tags_only: bool = False) -> str:
    """'both' (padrão), 'tags' (só tags) ou 'covers' (só capas), como o qobuz."""
    if covers_only and tags_only:
        raise ValueError("covers_only e tags_only são excludentes")
    return "covers" if covers_only else "tags" if tags_only else "both"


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


def iter_tag_files(root: str):
    """FLAC/MP3/M4A sob ``root``, em ordem estável (pasta e nome)."""
    for folder, dirs, names in os.walk(os.path.expanduser(root)):
        dirs.sort()
        for name in sorted(names):
            if os.path.splitext(name)[1].lower() in EXTENSOES:
                yield os.path.join(folder, name)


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
            if str(valor).strip().isdigit():
                return int(str(valor).strip())
        for fonte in ("TIDAL_TRACK_URL", "TIDAL_ALBUM_URL", "COMMENT"):
            for valor in tags.get(fonte, []):
                achado = padrao.search(str(valor))
                if achado:
                    return int(achado.group(1))
        return None

    return _id("TIDALTRACKID", _RE_TRACK_URL), _id("TIDALALBUMID", _RE_ALBUM_URL)


def _dicionario_normalizacao(antes: dict[str, list[str]]) -> dict[str, Any]:
    """Dicionário a regravar: só campos conhecidos, prontos p/ normalizar.

    Campo multivalorado com UM valor vai como texto (``"A, B"``), não como
    lista: o núcleo grava sequência como está, e é o texto que ele quebra em
    valores múltiplos protegendo nomes com vírgula. Com vários valores, a
    lista vai como está (já é multivalorado de verdade).
    """
    from ultra_core.tags import CAMPOS_MULTI_VALOR_PADRAO  # noqa: PLC0415

    dicionario: dict[str, Any] = {}
    for chave, valores in antes.items():
        if chave not in CAMPOS_NORMALIZADOS:
            continue
        if chave == "GENRE":
            valores = [
                valor
                for valor in valores
                if str(valor or "").strip().casefold() not in {"", "none", "null", "undefined", "n/a"}
            ]
            if not valores:
                continue
        if chave in CAMPOS_MULTI_VALOR_PADRAO and len(valores) == 1:
            dicionario[chave] = valores[0]
        else:
            dicionario[chave] = list(valores)
    return dicionario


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

    from tidal_dl.auxiliares.utils import encontrar_binario  # noqa: PLC0415

    ffmpeg = encontrar_binario("ffmpeg")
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
        motivo_indisponivel = "FFmpeg não encontrado"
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
                    novas[chave] = [
                        str(int(float(novas[chave][0])) or 1)
                        if chave == "ITUNESADVISORY"
                        else str(int(float(novas[chave][0])))
                    ]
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
    chaves = sorted(set(antes) | set(esperado))
    return [
        DiffCampo(
            chave,
            antigos=[_resumo([v]) for v in antes.get(chave) or []],
            novos=[_resumo([v]) for v in esperado.get(chave) or []],
        )
        for chave in chaves
        if antes.get(chave) != esperado.get(chave)
    ]


def _rotulo(antes: dict[str, list[str]], path: str) -> str:
    artista = (antes.get("ARTIST") or [""])[0]
    titulo = (antes.get("TITLE") or [""])[0]
    return f"{artista} - {titulo}".strip(" -") or os.path.basename(path)


def processar_arquivo(
    path: str,
    *,
    dry_run: bool = False,
    settings: Any = None,
    calcular_replaygain: bool = False,
    replaygain_tolerante: bool = False,
) -> ResultadoArquivo:
    """Normalização local (sem rede) de um arquivo: lê, diffa e regrava.

    Sem mudança real de valor não regrava (``gravado=False``): arquivo
    já normalizado fica intacto, sem tocar mtime nem diário de undo.
    Capa e vocabulário alheio são preservados pelo núcleo (``capa=None``
    + padrão de preservação). Campo desligado por toggle ``no_*_tag``
    do config sai do arquivo (e conta como mudança).
    """
    from ultra_core.tags import gravar_tags, ler_tags  # noqa: PLC0415

    vocabulario = vocabulario_tidal()
    antes = ler_tags(path, vocabulario)
    ext = os.path.splitext(path)[1].lower()
    dicionario = _dicionario_normalizacao(antes)
    for chave in _campos_desligados(settings):
        dicionario.pop(chave, None)
    _, replaygain_detalhe = _completar_replaygain_local(
        path,
        antes,
        dicionario,
        settings=settings,
        habilitado=calcular_replaygain,
        recuperar_erros=replaygain_tolerante,
    )
    mudancas = _mudancas(antes, dicionario, ext, settings=settings)
    resultado = ResultadoArquivo(
        path=path,
        rotulo=_rotulo(antes, path),
        mudancas=mudancas,
        diffs=_diffs(antes, dicionario, ext, settings=settings),
        fonte="local",
        replaygain_detalhe=replaygain_detalhe,
        gravado=bool(mudancas),
    )
    if not dry_run and mudancas:
        gravar_tags(path, dicionario, capa=None, opcoes=_opcoes(settings), vocabulario=vocabulario)
    return resultado


def _comentario_com_capa(
    comentario: str,
    capa_fonte: str,
    capa_bytes: bytes,
    linhas_apple: Any = (),
) -> str:
    """COMMENT com as linhas de capa/links Apple atualizadas (resto intacto).

    Espelha o ``replace_cover_only`` do qobuz: saem as linhas de capa
    antigas, entram ``Capa embutida: <tamanho>`` e ``Capa: <fonte>``;
    linhas Apple novas substituem as antigas (sem novas, as antigas
    ficam).
    """
    from tidal_dl.apple import links as apple_links  # noqa: PLC0415
    from tidal_dl.tags.metadata import _tamanho_legivel  # noqa: PLC0415

    linhas = [
        linha
        for linha in comentario.splitlines()
        if not linha.strip().startswith(("Capa:", "Capa embutida:"))
        and not (linhas_apple and linha.strip().startswith(apple_links.PREFIXOS))
    ]
    linhas.extend(linhas_apple)
    linhas.append(f"Capa embutida: {_tamanho_legivel(len(capa_bytes))}")
    linhas.append(f"Capa: {capa_fonte}")
    return "\n".join(linhas)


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
) -> tuple[dict[str, Any], frozenset]:
    """Dicionário remontado da API + chaves velhas a remover.

    Ver o topo do módulo: COMMENT existente preservado (+ links que
    faltam, salvo se os toggles de link estiverem desligados),
    letra/gênero/ReplayGain de álbum fora do dicionário (ficam, salvo
    toggle ``no_*_tag`` ligado). ``settings`` vai ao ``build_tags``,
    como no download: toggle desligado omite o campo e a remoção tira
    o valor velho.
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
    generos_anteriores = [
        str(valor).strip()
        for valor in antes.get("GENRE", [])
        if str(valor or "").strip().casefold() not in {"", "none", "null", "undefined", "n/a"}
    ]
    limpar_genero_vazio = bool(antes.get("GENRE")) and not generos_anteriores
    if generos_anteriores:
        # Um gênero já preenchido no arquivo não é substituído por outra
        # fonte no retag; a consulta v2/Apple só completa campos vazios.
        unicos = list(dict.fromkeys(generos_anteriores))
        tags["GENRE"] = unicos if getattr(settings, "multi_value_tags", False) else ", ".join(unicos)
    for chave in _campos_desligados(settings):
        tags.pop(chave, None)
    comentario_antigo = "\n".join(antes.get("COMMENT", [])).strip()
    if comentario_antigo:
        linhas = comentario_antigo.splitlines()
        for linha in tags.get("COMMENT", "").splitlines():
            rotulo = linha.split(":", 1)[0] + ":"
            if getattr(settings, "no_link_tags", False):
                continue  # não acrescenta linha de link nova
            if rotulo == "Álbum Tidal:" and getattr(settings, "no_album_url_tag", False):
                continue
            if rotulo in ("Faixa Tidal:", "Álbum Tidal:", "Artista Tidal:") and not any(
                existente.startswith(rotulo) for existente in linhas
            ):
                linhas.append(linha)
        comentario = "\n".join(linhas)
        if capa:
            comentario = _comentario_com_capa(comentario, capa_fonte or "Apple/iTunes", capa, linhas_apple)
        elif linhas_apple:
            from tidal_dl.apple import links as apple_links  # noqa: PLC0415

            base = [
                linha
                for linha in comentario.splitlines()
                if not linha.strip().startswith(apple_links.PREFIXOS)
            ]
            comentario = "\n".join(base + list(linhas_apple))
        tags["COMMENT"] = comentario
    elif capa or linhas_apple:
        # Sem COMMENT antigo: o montado já traz capa; links Apple entram
        # se a busca os achou e o build_tags não os registrou.
        comentario = tags.get("COMMENT", "")
        for linha in linhas_apple:
            if linha not in comentario:
                comentario = f"{comentario}\n{linha}" if comentario else linha
        tags["COMMENT"] = comentario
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
    """Álbum/faixas por ID, compartilhado entre workers (uma consulta só)."""

    def __init__(self, api: Any):
        self.api = api
        self._albuns: dict[int, Any] = {}
        self._faixas: dict[int, list] = {}
        self._lock = asyncio.Lock()

    async def album(self, album_id: int) -> Any:
        async with self._lock:
            if album_id not in self._albuns:
                self._albuns[album_id] = await self.api.get_album(album_id)
            return self._albuns[album_id]

    async def faixas(self, album_id: int) -> list:
        async with self._lock:
            if album_id not in self._faixas:
                self._faixas[album_id] = await self.api.get_album_tracks(album_id)
            return self._faixas[album_id]


def _casar_faixa(faixas: list, antes: dict[str, list[str]]) -> Optional[Any]:
    """Faixa do álbum que casa com as tags locais (número/disco ou título)."""

    def _int(chave: str) -> Optional[int]:
        valores = antes.get(chave) or []
        if valores:
            numero = str(valores[0]).split("/")[0].strip()
            if numero.isdigit():
                return int(numero)
        return None

    numero, disco = _int("TRACKNUMBER"), _int("DISCNUMBER") or 1
    if numero:
        for faixa in faixas:
            if faixa.track_number == numero and (faixa.volume_number or 1) == disco:
                return faixa
    titulo = ((antes.get("TITLE") or [""])[0]).strip().casefold()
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

_CAPA_RESUMO = (
    ("replaced", "capa trocada"),
    ("kept", "mantida (a atual já era igual ou maior)"),
    ("kept_shape", "mantida (a da Apple não é quadrada)"),
    ("no_compare", "mantida (não deu para comparar resoluções)"),
    ("not_found", "não encontrada na Apple"),
    ("download_failed", "achada, mas o download falhou"),
    ("embed_failed", "baixada, mas não deu para embutir"),
    ("error", "erro na etapa da Apple"),
)


def _linha_capa(resultado: ResultadoArquivo) -> str:
    if resultado.capa_outcome == "replaced":
        return "substituída pela capa da Apple/iTunes"
    return _CAPA_LINHAS.get(resultado.capa_outcome, "não pesquisada")


def _decidir_capa(path: str, candidata: bytes, force: bool) -> tuple:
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
    existentes = capas_embutidas(path)
    if not existentes:
        return True, "replaced", ""
    areas = []
    existente_quadrada = False
    for dados in existentes:
        dims = dimensoes_imagem(dados)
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


async def _buscar_capa_apple(api: Any, album: Any, track: Any, faixas: list) -> tuple:
    """Busca/baixa a capa Apple validada: (bytes|None, fonte, motivo, falha).

    Mesma busca/prova de identidade do download (``Downloader._capa_apple``):
    UPC do álbum, ISRC/duração/posição da faixa, lista de faixas, capa
    1280 do Tidal como referência e cascata de tamanhos do CDN da Apple.
    ``falha`` é o outcome quando não há bytes (not_found/download_failed).
    """
    from tidal_dl.apple import links as apple_links  # noqa: PLC0415
    from tidal_dl.apple.cover import (  # noqa: PLC0415
        ClienteHttpTidal,
        baixar_capa_apple_cascata,
        get_apple_hq_cover,
        preparar_album_apple,
    )
    from tidal_dl.auxiliares.utils import cover_url  # noqa: PLC0415
    from tidal_dl.downloads.downloader import _APPLE_COVER_SIZES, MAX_COVER_BYTES  # noqa: PLC0415
    from tidal_dl.tags.metadata import COVER_SOURCE_APPLE  # noqa: PLC0415

    http = ClienteHttpTidal(getattr(api, "http", None))
    captura = apple_links.iniciar_captura()
    try:
        titulo_apple, faixas_apple, total_faixas_apple = preparar_album_apple(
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
            reference_cover_url=cover_url(album.cover, 1280) or None,
        )
    finally:
        apple_links.finalizar_captura(captura, album.id, track.id if track else None)
    if not url:
        return None, None, motivo or "nenhum candidato passou pelos filtros", "not_found"
    dados = await baixar_capa_apple_cascata(http, url, _APPLE_COVER_SIZES, MAX_COVER_BYTES)
    if dados:
        return dados, fonte or COVER_SOURCE_APPLE, None, None
    return None, None, "a imagem encontrada na Apple não pôde ser baixada", "download_failed"


async def _buscar_genero_apple(api: Any, album: Any, track: Any, faixas: list) -> str:
    """Consulta primeiro TIDAL v2 e usa Apple se nenhum gênero existir."""
    nomes = await GenreLookup(api).enrich(track, album, faixas)
    return ", ".join(nomes)


class _CacheCapas:
    """Capa Apple decidida uma vez por álbum, com reserva por faixa.

    Como o ``_decide_album_cover`` do qobuz: a primeira busca do álbum
    vale para todas as faixas dele; sem capa do álbum, cada faixa é
    avaliada sozinha (com a prova de identidade dela). O consenso por
    maioria do qobuz não é feito aqui -- no modo estrito (padrão) ele
    também não roda lá.
    """

    def __init__(self, buscador: Any):
        self._buscador = buscador
        self._album: dict[Any, Any] = {}
        self._faixa: dict[Any, Any] = {}
        self._locks: dict[Any, asyncio.Lock] = {}

    async def obter(self, album: Any, track: Any, faixas: list) -> tuple:
        async with self._locks.setdefault(album.id, asyncio.Lock()):
            achada = self._album.get(album.id)
            if achada:
                return achada
            if track.id in self._faixa:
                return self._faixa[track.id]
            resultado = await self._buscador(album, track, faixas)
            self._faixa[track.id] = resultado
            if album.id not in self._album:
                # Primeira busca do álbum: o resultado (hit ou miss) é o
                # do álbum; miss libera a avaliação por faixa nas demais.
                self._album[album.id] = resultado if resultado[0] else None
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
) -> ResultadoArquivo:
    """Retagueia um arquivo pela API; sem ID identificável, normaliza local."""
    from ultra_core.tags import gravar_tags, ler_tags  # noqa: PLC0415

    vocabulario = vocabulario_tidal()
    antes = await executores.rodar("pos", ler_tags, path, vocabulario)
    track_id, album_id = extrair_ids(antes)
    track = None
    if track_id:
        track = await api.get_track(track_id)
        album_id = track.album_id or album_id
    elif album_id:
        track = _casar_faixa(await cache.faixas(album_id), antes)
    if track is None or not album_id:
        if modo == "covers":
            # Só capas sem ID: nada a validar na Apple e nenhuma tag é
            # regravada (o qobuz pula o arquivo sem ID inteiro).
            return ResultadoArquivo(
                path=path,
                rotulo=_rotulo(antes, path),
                fonte="local",
                status="sem_id",
                capa_outcome="not_searched",
                capa_detalhe="sem ID do Tidal nas tags: capa não pesquisada",
                gravado=False,
            )
        snap = (
            await executores.rodar("pos", diario.snapshot, path)
            if diario is not None and not dry_run
            else None
        )
        resultado = await executores.rodar(
            "pos",
            processar_arquivo,
            path,
            dry_run=dry_run,
            settings=settings,
            calcular_replaygain=calcular_replaygain,
            replaygain_tolerante=replaygain_tolerante,
        )
        if diario is not None and not dry_run:
            await executores.rodar("pos", diario.record, snap)
        resultado.status = "sem_id"
        if modo == "both":
            resultado.capa_detalhe = "sem ID do Tidal nas tags: capa não pesquisada"
        return resultado
    album = await cache.album(album_id)
    ext = os.path.splitext(path)[1].lower()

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
    if (
        modo == "both"
        and cache_generos is not None
        and not generos_anteriores
        and not getattr(settings, "no_genre_tag", False)
    ):
        try:
            # A relação TIDAL v2 tem prioridade; a busca de capa Apple abaixo
            # continua sendo o fallback sem alterar uma tag já preenchida.
            await cache_generos.fill_tidal(track, album, faixas)
        except Exception:
            logger.debug("Gênero TIDAL v2 indisponível no retag", exc_info=True)
    if modo == "tags":
        detalhe = "capa não pesquisada nem alterada"
        if generos_anteriores:
            detalhe = "capa intacta; gênero válido existente preservado"
        elif cache_generos is not None and not getattr(settings, "no_genre_tag", False):
            try:
                genero = await cache_generos.enrich(track, album, faixas)
                detalhe = (
                    "capa intacta; gênero TIDAL v2/Apple validado"
                    if genero
                    else "capa intacta; nenhuma fonte validou o gênero"
                )
            except Exception:
                logger.debug("Gênero Apple indisponível no retag", exc_info=True)
                detalhe = "capa intacta; consulta de gênero falhou"
    elif cache_capas is None:
        detalhe = "não pesquisada (sem login/API)"
    else:
        try:
            dados, fonte, motivo, falha = await cache_capas.obter(album, track, faixas)
        except Exception as exc:  # noqa: BLE001 -- capa é bônus, não derruba
            dados, fonte, motivo, falha = None, None, f"{type(exc).__name__}: {exc}", "error"
        if dados:
            trocar, outcome, detalhe = await executores.rodar("pos", _decidir_capa, path, dados, force_covers)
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

    if (
        modo == "both"
        and cache_generos is not None
        and not generos_anteriores
        and not generos_validos(getattr(album, "genres", []))
        and not generos_validos(getattr(track, "genres", []))
        and not getattr(settings, "no_genre_tag", False)
    ):
        try:
            # Se nenhuma fonte TIDAL trouxe gênero, usa Apple sem baixar
            # outra imagem; o fallback fica associado à faixa consultada.
            await cache_generos.enrich(track, album, faixas)
        except Exception:
            logger.debug("Fallback Apple de gênero indisponível no retag", exc_info=True)

    if modo == "covers":
        # Nenhuma tag de metadado é regravada: só a imagem, o
        # COVER_SOURCE e as linhas de capa/links Apple do COMMENT.
        dicionario: dict[str, Any] = {}
        comentario = "\n".join(antes.get("COMMENT", [])).strip()
        if trocar:
            dicionario["COVER_SOURCE"] = capa_fonte
            dicionario["COMMENT"] = _comentario_com_capa(comentario, capa_fonte, capa_bytes, linhas_apple)
        elif linhas_apple:
            from tidal_dl.apple import links as apple_links  # noqa: PLC0415

            base = [
                linha
                for linha in comentario.splitlines()
                if not linha.strip().startswith(apple_links.PREFIXOS)
            ]
            novo = "\n".join(base + linhas_apple)
            if novo != comentario:
                dicionario["COMMENT"] = novo
        remover: frozenset = frozenset()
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
    mudancas = _mudancas(antes, dicionario, ext, remover, settings=settings)
    diffs = _diffs(antes, dicionario, ext, remover, settings=settings)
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
    )
    if not dry_run and gravado:
        snap = await executores.rodar("pos", diario.snapshot, path) if diario is not None else None
        await executores.rodar(
            "pos",
            gravar_tags,
            path,
            dicionario,
            capa=capa_bytes,
            opcoes=_opcoes(settings, remover),
            vocabulario=vocabulario,
        )
        if diario is not None:
            await executores.rodar("pos", diario.record, snap)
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
    return efetivo


def _escolher_modo(args: Any) -> None:
    """Pergunta o que o ``tags`` deve atualizar quando não foi dito (só TTY).

    Espelho do ``_choose_tags_mode`` do qobuz: sem terminal interativo
    (script, cron, pipe) ou com --tags-only/--covers-only/--both, não
    pergunta nada e o padrão (tags e capas) continua valendo.
    """
    import sys  # noqa: PLC0415

    if (
        getattr(args, "tags_only", False)
        or getattr(args, "covers_only", False)
        or getattr(args, "both", False)
    ):
        return
    try:
        interativo = sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        interativo = False
    if not interativo:
        return
    ui.emit_always("")
    ui.emit_always("O que atualizar?")
    ui.emit_always("  1) tags e capas   (padrão)")
    ui.emit_always("  2) só tags        (capa intacta; gênero Apple pode ser consultado)")
    ui.emit_always("  3) só capas       (nenhuma tag é regravada)")
    try:
        resposta = input("Escolha [1-3, Enter = 1]: ").strip()
    except (EOFError, KeyboardInterrupt):
        resposta = ""
        ui.emit_always("")
    if resposta == "2":
        args.tags_only = True
    elif resposta == "3":
        args.covers_only = True
    elif resposta not in ("", "1"):
        ui.warn(f"Opção '{resposta}' não reconhecida: usando tags e capas.")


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
        ui.error(
            f"Não foi possível gravar o relatório em '{destination}': {exc}. "
            "Escolha outro local, por exemplo: --report ~/relatorio.html"
        )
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


async def cmd_tags(
    args: Any,
    *,
    directory: str,
    settings: Any = None,
    api: Any = None,
    journal_base: Optional[str] = None,
    buscador_capa: Any = None,
) -> int:
    from tidal_dl.tags.retro_journal import DiarioRetro, abrir_progresso, cmd_undo  # noqa: PLC0415

    root = os.path.expanduser(getattr(args, "DIR", None) or directory)
    desfazer = cmd_undo(journal_base, "tags", args, ui)
    if desfazer is not None:
        return desfazer
    settings = _settings_efetivo(args, settings)
    # Só leitura das tags locais: também não precisa de login (como no qobuz,
    # suggest-names tem precedência sobre report).
    if getattr(args, "suggest_names", False):
        return _handle_suggest_names(root, settings)
    if getattr(args, "report", None):
        return _handle_report(root, args.report)
    if not os.path.isdir(root):
        ui.error(f"A pasta não existe no dispositivo: '{root}'")
        return 1
    _escolher_modo(args)
    modo = resolve_mode(
        bool(getattr(args, "covers_only", False)),
        bool(getattr(args, "tags_only", False)),
    )
    force_covers = bool(getattr(args, "force_covers", False))
    calcular_replaygain = bool(getattr(args, "calcular_replaygain", False))
    replaygain_tolerante = bool(getattr(args, "replaygain_tolerante", False))
    if replaygain_tolerante and not calcular_replaygain:
        ui.warn("--replaygain-tolerante exige --calcular-replaygain; opção ignorada.")
        replaygain_tolerante = False
    if modo == "covers" and calcular_replaygain:
        ui.warn("--calcular-replaygain não se aplica a --covers-only; as tags ficarão intactas.")
        calcular_replaygain = False
        replaygain_tolerante = False
    if force_covers:
        if modo == "tags":
            ui.warn(
                "--force-covers não troca a capa em --tags-only; Apple pode ser consultada só para gênero."
            )
        else:
            ui.warn(
                "Troca forçada de capas: a capa atual será substituída sempre que a "
                "Apple devolver uma capa, mesmo se for pior. Use --undo para desfazer."
            )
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
        resume=bool(getattr(args, "resume", False)),
        incremental=bool(getattr(args, "incremental", False)),
        dry_run=dry,
        ui=ui,
    )
    files = list(iter_tag_files(root))
    pulados = 0
    if progresso is not None:
        files, pulados = progresso.filter_pending(files)
    if limit > 0:
        files = files[:limit]

    diario = None
    if journal_base and not dry and not getattr(args, "no_undo", False):
        try:
            diario = DiarioRetro.create(journal_base, "tags", root)
        except OSError as exc:
            ui.error(
                f"Não foi possível criar o registro para desfazer ({exc}). "
                "Nada foi alterado. Use --no-undo para rodar sem backup."
            )
            return 1

    stats = {
        "regravados": 0,
        "api": 0,
        "local": 0,
        "com_mudancas": 0,
        "sem_mudancas": 0,
        "sem_id": 0,
        "falhas": 0,
    }
    capas: dict[str, int] = {}
    campos_alterados: dict[str, int] = {}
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
    ap = ui.apresentacao()
    ap.emitir(
        ap.painel("TAGS RETROATIVAS", pares=pares_cabecalho),
        ap.legenda_cores(
            [
                ("verde", "tags e/ou capa seriam atualizadas" if dry else "tags e/ou capa atualizadas"),
                ("amarelo", "atenção: algo ficou pendente"),
                ("cinza", "já normalizado, nada a alterar"),
                ("vermelho", "erro ao ler ou gravar"),
            ]
        ),
    )
    if not files:
        ap.emitir(
            ap.conclusao(
                "Nenhum arquivo de áudio encontrado nesta pasta.",
                status="atencao",
            )
        )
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
                return await _buscar_capa_apple(api, album, track, faixas)

        cache_capas = _CacheCapas(_buscador)
    if modo in ("tags", "both") and usar_api:
        cache_generos = GenreLookup(api)

    async def processar(index: int, path: str) -> None:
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
                )
            elif modo == "covers":
                # Só capas sem API: nenhuma tag é regravada e a capa
                # não é pesquisada (sem prova de identidade).
                from ultra_core.tags import ler_tags  # noqa: PLC0415

                antes = await executores.rodar("pos", ler_tags, path, vocabulario_tidal())
                resultado = ResultadoArquivo(
                    path=path,
                    rotulo=_rotulo(antes, path),
                    fonte="local",
                    capa_outcome="not_searched",
                    capa_detalhe="sem login/API: capa não pesquisada",
                    gravado=False,
                )
            else:
                snap = (
                    await executores.rodar("pos", diario.snapshot, path)
                    if diario is not None and not dry
                    else None
                )
                resultado = await executores.rodar(
                    "pos",
                    processar_arquivo,
                    path,
                    dry_run=dry,
                    settings=settings,
                    calcular_replaygain=calcular_replaygain,
                    replaygain_tolerante=replaygain_tolerante,
                )
                if diario is not None and not dry:
                    await executores.rodar("pos", diario.record, snap)
                if modo == "both":
                    resultado.capa_detalhe = "sem login/API: capa não pesquisada"
        except Exception as exc:
            stats["falhas"] += 1
            ui.blank()
            ap.emitir(
                _sem_marcador_no_indice(
                    ap.bloco_item(
                        ui.BlocoItem(
                            os.path.basename(path),
                            status="erro",
                            indice=(index, len(files)),
                            detalhes=[("Erro", str(exc)), ("Arquivo", path)],
                        )
                    )
                )
            )
            if progresso is not None:
                progresso.record(path, "falha")
            return
        stats[resultado.fonte] += 1
        if resultado.status == "sem_id":
            stats["sem_id"] += 1
        if modo != "tags":
            capas[resultado.capa_outcome] = capas.get(resultado.capa_outcome, 0) + 1
        for diff in resultado.diffs:
            campos_alterados[diff.campo] = campos_alterados.get(diff.campo, 0) + 1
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
        if modo != "tags":
            detalhes.append(("Capa", _linha_capa(resultado)))
            if resultado.capa_detalhe and resultado.capa_outcome != "replaced":
                detalhes.append(("Detalhe da capa", resultado.capa_detalhe))
        if resultado.replaygain_detalhe:
            detalhes.append(("ReplayGain", resultado.replaygain_detalhe))
        ui.blank()
        ap.emitir(
            _sem_marcador_no_indice(
                ap.bloco_item(
                    ui.BlocoItem(
                        resultado.rotulo or os.path.basename(path),
                        status="alterado" if alterado else "inalterado",
                        indice=(index, len(files)),
                        detalhes=detalhes,
                        diffs=resultado.diffs,
                    )
                )
            )
        )
        if not dry and resultado.gravado:
            stats["regravados"] += 1
        if progresso is not None:
            progresso.record(path, resultado.status)

    async def executar(indice: int, path: str) -> None:
        await processar(indice + 1, path)

    try:
        # Pool com backpressure via run_limited (workers fixos + fila
        # limitada, sem tarefa/coroutine por arquivo). Falha de
        # arquivo já vira stats/bloco dentro de processar; exceção que
        # escapa dele (ex.: BrokenPipeError ao imprimir o bloco, com o
        # leitor do pipe fechado) é fatal via is_fatal do pool do
        # ultra-core 0.9.1: cancela os arquivos ainda
        # na fila em vez de continuar gravando sem conseguir imprimir,
        # e sobe aqui. Ctrl+C idem, como KeyboardInterrupt (130).
        # Import tardio: o downloader é pesado e o CLI já importa os
        # retroativos sob demanda.
        from tidal_dl.downloads.downloader import run_limited  # noqa: PLC0415

        await run_limited(files, executar, workers)
    except KeyboardInterrupt:
        ui.warn("Interrompido. Rode de novo com --resume para continuar.")
        return 130
    if diario is not None:
        diario.fechar()
    if progresso is not None:
        progresso.finish()
    linhas_resumo: list = [
        ui.LinhaResumo("Arquivos analisados", len(files), "faixas encontradas na pasta"),
        ui.LinhaResumo(
            "Seriam atualizados" if dry else "Atualizados",
            stats["com_mudancas"],
            "tags e/ou capa",
            tom="verde" if stats["com_mudancas"] else "cinza",
        ),
        ui.LinhaResumo("Já corretos", stats["sem_mudancas"], "nada a alterar", tom="cinza"),
        ui.LinhaResumo("Pela API", stats["api"], "retagueados com os dados do Tidal"),
        ui.LinhaResumo("Só normalização local", stats["local"], "sem login, --offline ou sem ID"),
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
            2, ui.LinhaResumo("Regravados", stats["regravados"], "arquivos gravados de fato")
        )
    if campos_alterados:
        mais = sorted(campos_alterados.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
        linhas_resumo.append(
            ui.LinhaResumo(
                "Campos mais alterados",
                ", ".join(f"{campo} ({n})" for campo, n in mais),
            )
        )
    blocos_resumo: list = [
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
    ]
    if modo != "tags" and capas:
        linhas_capas = [
            ui.LinhaResumo(label, capas[outcome]) for outcome, label in _CAPA_RESUMO if capas.get(outcome)
        ]
        if capas.get("not_searched"):
            linhas_capas.append(ui.LinhaResumo("não pesquisada", capas["not_searched"]))
        blocos_resumo.append(ap.resumo("Capas", linhas_capas))
    if diario is not None and diario.recorded:
        blocos_resumo.append(
            ap.comando_sugerido(
                "tidal-dl tags --undo",
                rotulo="Para desfazer",
                sufixo=f"({diario.recorded} arquivo(s) guardados)",
            )
        )
    ui.blank()
    ap.emitir(*blocos_resumo)
    return 1 if stats["falhas"] else 0
