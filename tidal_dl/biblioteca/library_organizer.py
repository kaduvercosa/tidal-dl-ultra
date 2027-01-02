"""Reaplica os formatos de pasta/faixa à biblioteca local, com dry-run e undo.

Mesmo comando `organize` (alias `rename`) do qobuz-dl-ultra, adaptado aos
formatos do tidal (FLAC/MP3/M4A) e aos nomes únicos do ultra-core: os
destinos são calculados por ``ultra_core.biblioteca.nomes`` a partir das
tags locais (lidas por ``ultra_core.tags.ler_tags``), sem rede e sem
alterar áudio ou tags. A qualidade da pasta é a real sondada dos
arquivos (cálculo central do ultra-core #137: uniforme
``[FLAC 24/48]``; misto fica numa pasta só, com a etiqueta listando
as qualidades reais distintas sondadas, sem prometer teto -- uma
pasta só preserva álbum, ordem das faixas, capa e booklet juntos, e
dividir por qualidade quebraria o álbum em pastas parciais, cada
uma parecendo um álbum incompleto; pasta de álbum sem marcador 🅴
da faixa). Destinos já existentes nunca são sobrescritos;
conflito ou erro numa pasta bloqueia o álbum inteiro (nada de
movimentação parcial). Relacionados da faixa (mesmo stem: ``.lrc``/``.ttml``,
``.txt``, ``.missing.txt``, ``.cue``, ``.log``, ``.nfo`` e capa da faixa,
caixa-insensível) acompanham e são renomeados junto; relacionados do
álbum conhecidos (capa, ``canvas.mp4``, sentinela, report, booklet,
tracklist, playlist) só acompanham quando a pasta inteira do álbum muda,
preservando subpastas. Desconhecido e lixo de SO (``.DS_Store``,
``Thumbs.db``, ``.part``...) ficam no lugar, com aviso, mantendo a pasta.
Faixa que é link simbólico nunca é movida (fica, com aviso, e os
relacionados do álbum ficam com ela); link apontando para faixa que
seria movida bloqueia o álbum para não quebrar o link, salvo
renomeação só de caixa em volume que ignora caixa. ``Scans``/
``Artwork`` com faixas próprias é álbum aninhado, não arte do externo,
e ativo guardado na subpasta do disco segue as faixas para a pasta de
disco canônica. Entre volumes a cópia vai para temporário no destino
e só publica o nome final integral, sem truncado nem sobrescrever.
Pasta esvaziada por esta execução (e pais vazios até, sem incluir, a
raiz) é removida com ``os.rmdir`` revalidado na hora; raiz, symlink e
pasta vazia pré-existente alheia nunca são apagados. A pasta
``Playlist``/``Playlists`` é preservada por padrão; ``--include-playlists``
a inclui. O journal (``organize_undo/`` ao lado do config) registra
movimentos e pastas removidas/criadas e permite ``--undo`` (recria a
origem e limpa o destino vazio) e ``--undo-list``, mas não é backup:
faça uma cópia independente antes da execução real.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import re
import shutil
import tempfile
import time
import unicodedata
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

from ultra_core.biblioteca.nomes import (
    nome_faixa,
    nome_pasta_album,
    pasta_disco,
    rotulo_release_type,
    titulo_sem_versao,
)
from ultra_core.biblioteca.scan import is_disc_folder
from ultra_core.tags import NOMES_COM_VIRGULA_PADRAO, dividir_multi

from tidal_dl import ui
from tidal_dl.auxiliares import executores
from tidal_dl.auxiliares.marcador_explicito import (
    evidencia_explicita,
    renderizar_stem_com_versao,
    sem_marcadores,
    titulo_com_marcador,
    titulo_versao_canonico,
)
from tidal_dl.auxiliares.utils import sanitize_component
from tidal_dl.tags.qualidade import (
    QualidadeReal,
    agregar_qualidades_de_arquivos,
    qualidade_de_arquivo,
    template_sem_vazios,
    valores_template_agregado,
    valores_template_faixa,
)

logger = logging.getLogger(__name__)
AUDIO_EXTENSIONS = (".flac", ".mp3", ".m4a")
JOURNAL_DIRNAME = "organize_undo"
# Relacionados da faixa: mesmo stem, renomeados junto (caixa-insensível).
# ``.missing.txt`` vem antes de ``.txt`` para casar o sufixo mais longo.
SIDECAR_SUFFIXES = (".missing.txt", ".lrc", ".ttml", ".txt", ".cue", ".log", ".nfo")
# Capa da faixa: mesmo stem + imagem (``01. Um.jpg`` ao lado do áudio).
_CAPA_FAIXA_EXTENSOES = (".jpg", ".jpeg", ".png", ".webp")
_KEEP_RUNS = 5
_PASTAS_PLAYLIST = {"playlist", "playlists"}

# Relacionados do álbum conhecidos pelo nome (caixa-insensível): só estes
# acompanham a pasta quando ela muda inteira. O resto é desconhecido e
# fica (decisão do Eduardo, 2026-12-23), com aviso mantendo a pasta.
# Capas compartilhadas do álbum: nunca viram capa de faixa, mesmo se uma
# faixa se chamar ``Cover.flac`` (devin PR #137).
_CAPAS_ALBUM_RESERVADAS = {
    f"{nome}{ext}"
    for nome in ("cover", "folder", "front", "back")
    for ext in (".jpg", ".jpeg", ".png", ".webp")
}
_ALBUM_NOMES = _CAPAS_ALBUM_RESERVADAS | {
    "canvas.mp4",
    ".streamrip.json",
    ".tidal-faixas.json",
    ".report.json",
    "report.html",
    "booklet.pdf",
    "tracklist.txt",
}
# Por extensão: arte do álbum, booklet, playlist e artefatos de rip que
# não casaram com o stem de uma faixa (cue/log/nfo do álbum inteiro).
_ALBUM_EXTENSOES = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".gif",
    ".bmp",
    ".pdf",
    ".m3u",
    ".m3u8",
    ".cue",
    ".log",
    ".nfo",
}
# Subpastas de arte do álbum: o conteúdo conhecido preserva o caminho.
_ALBUM_SUBPASTAS = {"scans", "scan", "artwork", "covers", "capa", "capas", "booklet"}
# Lixo de SO/temporário: nunca acompanha; fica e mantém a pasta, com aviso.
_LIXO_SO_NOMES = {
    ".ds_store",
    "thumbs.db",
    "ehthumbs.db",
    "ehthumbs_vista.db",
    "desktop.ini",
    ".directory",
    ".spotlight-v100",
    ".trashes",
    ".fseventsd",
    ".appledouble",
    ".lsoverride",
    "system volume information",
    "$recycle.bin",
    ".streamrip.json.tmp",
}
_LIXO_SO_SUFIXOS = (".part", ".tmp", ".crdownload", ".download")
_LIXO_SO_PREFIXOS = ("~tmp_", ".~tidal-organize-", ".~tidal-undo-", "._", ".trash-")


def _eh_lixo_so(nome: str) -> bool:
    minusculo = nome.casefold()
    return (
        minusculo in _LIXO_SO_NOMES
        or minusculo.endswith(_LIXO_SO_SUFIXOS)
        or minusculo.startswith(_LIXO_SO_PREFIXOS)
    )


def _eh_relacionado_album(nome: str, relativo: str) -> bool:
    """Arquivo conhecido do álbum (não da faixa) pelo nome/caminho relativo."""
    minusculo = nome.casefold()
    if (
        minusculo in _ALBUM_NOMES
        or minusculo.endswith(" - tracklist.txt")
        # Faixa indisponível do álbum (sem áudio p/ casar o stem).
        or minusculo.endswith(".missing.txt")
    ):
        return True
    partes = [parte.casefold() for parte in relativo.split(os.sep)[:-1]]
    if any(parte in _ALBUM_SUBPASTAS for parte in partes):
        return os.path.splitext(minusculo)[1] in _ALBUM_EXTENSOES
    # Na raiz do álbum ou numa subpasta de disco, a extensão conhecida basta;
    # em subpasta qualquer, só nome conhecido (acima) acompanha.
    if not partes or all(is_disc_folder(parte) for parte in partes):
        return os.path.splitext(minusculo)[1] in _ALBUM_EXTENSOES
    return False


def _first(tags: dict, *keys: str, default: str = "") -> str:
    for key in keys:
        value = tags.get(key)
        if isinstance(value, (list, tuple)):
            value = value[0] if value else None
        if value is not None and str(value).strip():
            return str(value).strip()
    return default


def _split_total(value: str) -> tuple[str, str]:
    parts = str(value or "").split("/", 1)
    return parts[0].strip(), parts[1].strip() if len(parts) > 1 else ""


def _number(value: Any, fallback: int = 0) -> int:
    try:
        return int(str(value).strip().split("/", 1)[0])
    except (TypeError, ValueError):
        return fallback


def _artista_principal_da_tag(tags: dict, protegidos: Any = ()) -> str:
    """1º artista principal p/ a pasta, da tag estruturada ou unida.

    Tag multivalorada: o 1º valor. Tag unida (``"A, B"``): divide com
    ``dividir_multi`` protegendo nome com vírgula (lista do núcleo +
    ``artists_with_comma`` do config) -- nunca corte cego na vírgula.
    Compilação (``Various Artists``) fica como está.
    """
    protegidos_todos = frozenset(NOMES_COM_VIRGULA_PADRAO) | frozenset(
        str(nome).strip() for nome in (protegidos or ()) if str(nome).strip()
    )
    for keys in (("ALBUMARTIST", "ALBUM ARTIST"), ("ARTIST",)):
        for key in keys:
            value = tags.get(key)
            valores = value if isinstance(value, (list, tuple)) else [value]
            for item in valores:
                texto = str(item or "").strip()
                if not texto:
                    continue
                if len(valores) > 1:
                    return texto
                partes = dividir_multi(texto, protegidos_todos)
                return partes[0] if partes else texto
    return ""


def metadata_for_file(path: str, protegidos: Any = ()) -> dict[str, Any]:
    """Reconstrói, tanto quanto possível, os placeholders a partir das tags."""
    from ultra_core.tags import ler_tags

    tags = ler_tags(path)
    # Evidência completa do arquivo: só RATING=Explicit ou só o
    # 🅴/[E] do TITLE também é explícita (antes o organize perdia o
    # marcador nesses casos e renomeava p/ sem); sinal limpo sem
    # marcador é limpa; sem sinal, marcador presente fica um só.
    evidencia = evidencia_explicita(tags)
    if evidencia is None:
        # Sem sinal nas tags, o marcador já no nome do arquivo é a
        # evidência que resta: preservar (um só), nunca apagar à toa.
        stem_atual = os.path.splitext(os.path.basename(path))[0]
        if sem_marcadores(stem_atual) != stem_atual.strip():
            evidencia = True
    title = titulo_com_marcador(_first(tags, "TITLE"), evidencia)
    album = sem_marcadores(_first(tags, "ALBUM"))
    track_artist = _first(tags, "ARTIST")
    album_artist = _first(tags, "ALBUMARTIST", "ALBUM ARTIST", default=track_artist)
    track_raw, track_total = _split_total(_first(tags, "TRACKNUMBER", "TRACK"))
    disc_raw, disc_total = _split_total(_first(tags, "DISCNUMBER", "DISC"))
    date = _first(tags, "DATE", "YEAR")
    year = date[:4] if date else ""
    extension = os.path.splitext(path)[1].lower()

    duration = 0.0
    try:
        from mutagen import File

        audio = File(path)
        info = getattr(audio, "info", None)
        duration = float(getattr(info, "length", 0) or 0)
    except Exception:
        pass
    # Qualidade REAL do arquivo (probe do núcleo): AAC sai por
    # bitrate (nunca 16bit/44,1 do contêiner), ec-3 é EAC3 (nunca
    # Atmos deduzido), desconhecida não inventa número. Tags
    # BIT_DEPTH/SAMPLING_RATE só preenchem FLAC sem probe.
    qualidade = qualidade_de_arquivo(path, tags)
    if not qualidade.conhecida and extension == ".flac":
        bits_tag = _first(tags, "BIT_DEPTH", "BITDEPTH")
        taxa_tag = _first(tags, "SAMPLING_RATE", "SAMPLINGRATE")
        try:
            qualidade = QualidadeReal(
                formato="FLAC",
                bits=int(bits_tag) if bits_tag.isdigit() else None,
                taxa_hz=(int(round(float(taxa_tag.replace(",", ".")) * 1000)) if taxa_tag else None),
            )
        except ValueError:
            qualidade = QualidadeReal(formato="FLAC")
    # Placeholders da faixa pelo cálculo central do núcleo (#137).
    valores_qualidade = valores_template_faixa(qualidade)

    version = sem_marcadores(_first(tags, "VERSION", "ALBUM_VERSION"))
    # Versão DA FAIXA p/ o filename: só a tag VERSION própria; a do
    # álbum não vira sufixo de toda faixa (a dela já mora no TITLE).
    versao_faixa = sem_marcadores(_first(tags, "VERSION"))
    # O download grava a versão dentro do TITLE (sem tag VERSION):
    # sufixo ``(Live)`` final é a versão da faixa p/ o filename
    # diferenciar mesmo com template sem título.
    titulo_cheio = sem_marcadores(_first(tags, "TITLE"))
    if not versao_faixa:
        # Travessão fora de parênteses (``Song — Live (2024)``): a
        # versão é o trecho inteiro após ele. Dentro (``Song
        # (Live — 2024)``) quem manda é o sufixo entre parênteses/
        # colchetes. Hífen espaçado NÃO: ``Love - Hate`` é título,
        # e extrair colidia com ``Love (Hate)`` no organize.
        m_paren = re.search(r"^(.+?)\s*(?:\(([^()]+)\)|\[([^\[\]]+)\])$", titulo_cheio)
        m_dash = re.search(r"^(.+?)\s*[–—]\s*(.+)$", titulo_cheio)
        # Fora = delimitadores antes do travessão já fechados
        # (``Song (Intro) — Live (2024)``); dentro = abertura sem
        # fechar (``Song (Live — 2024)``).
        antes = m_dash.group(1) if m_dash else ""
        # Parêntese final não-ano é a versão (``... — Part II
        # (Live)``: versão Live, subtítulo fica no título); ano
        # (``— Live (2024)``) faz parte do trecho da versão.
        paren_final = ""
        if m_paren:
            paren_final = next((g.strip() for g in m_paren.groups()[1:] if g), "")
        dash_fora = bool(
            m_dash
            and antes.strip()
            and antes.count("(") <= antes.count(")")
            and antes.count("[") <= antes.count("]")
            and (
                not paren_final
                or paren_final.isdigit()
                # ``— Live in Paris (Acoustic)``: trecho do
                # travessão já é versão (palavra-chave), parêntese
                # qualifica; ``— Part II (Live)`` é subtítulo.
                or (
                    m_dash.group(2).strip().split()[0].casefold().strip("([")
                    in {
                        "live",
                        "remix",
                        "acoustic",
                        "acústico",
                        "demo",
                        "instrumental",
                        "extended",
                        "radio",
                        "club",
                        "edit",
                        "mix",
                        "version",
                        "versão",
                        "remaster",
                        "remastered",
                        "ao",
                        "unplugged",
                        "stripped",
                    }
                )
            )
        )
        if dash_fora and m_dash is not None:
            versao_faixa = m_dash.group(2).strip()
        elif m_paren and m_paren.group(1).strip():
            versao_faixa = next((g.strip() for g in m_paren.groups()[1:] if g and g.strip()), "")
        elif m_dash and m_dash.group(1).strip():
            versao_faixa = m_dash.group(2).strip()
    media_type = _first(tags, "MEDIATYPE", "RELEASETYPE")
    if not media_type:
        # O COMMENT técnico dos dois programas registra "Tipo: Album/EP/...".
        m = re.search(r"^Tipo:\s*(.+)$", _first(tags, "COMMENT"), flags=re.MULTILINE)
        media_type = m.group(1).strip() if m else ""
    release_type = rotulo_release_type(
        media_type or None,
        track_count=_number(track_total or _first(tags, "TRACKTOTAL", "TOTALTRACKS")),
        title=album,
        version=version,
        duration_seconds=int(duration),
    )
    is_explicit = evidencia is True
    album_id = _first(tags, "TIDALALBUMID", "QOBUZALBUMID", "ALBUM_ID")
    track_id = _first(tags, "TIDALTRACKID", "QOBUZTRACKID", "TRACK_ID")
    barcode = _first(tags, "BARCODE", "UPC")
    return {
        "artist": track_artist or album_artist,
        "album": album,
        "albumartist": album_artist,
        "track_title": title,
        "track_title_base": sem_marcadores(titulo_sem_versao(sem_marcadores(title), versao_faixa or version)),
        "album_title": album,
        "album_title_base": sem_marcadores(titulo_sem_versao(album, version)),
        "album_artist": album_artist,
        "track_artist": track_artist or album_artist,
        "track_composer": _first(tags, "COMPOSER"),
        "album_composer": _first(tags, "ALBUMCOMPOSER", "COMPOSER"),
        "track_number": _number(track_raw) if track_raw else "",
        "track_count": track_total or _first(tags, "TRACKTOTAL", "TOTALTRACKS"),
        "disc_number": _number(disc_raw) if disc_raw else "",
        "disc_count": disc_total or _first(tags, "DISCTOTAL", "TOTALDISCS"),
        "track_id": track_id,
        "isrc": _first(tags, "ISRC"),
        "year": year,
        "release_date": date,
        "version": version,
        "album_version": version,
        "version_tag": f"({version})" if version else "",
        "album_genre": _first(tags, "GENRE"),
        "genre": _first(tags, "GENRE"),
        "label": _first(tags, "LABEL", "ORGANIZATION", "PUBLISHER"),
        "copyright": _first(tags, "COPYRIGHT"),
        "upc": barcode,
        "barcode": barcode,
        "album_id": album_id,
        "album_url": _first(tags, "TIDAL_ALBUM_URL", "QOBUZ_ALBUM_URL", "ALBUM_URL"),
        **valores_qualidade,
        # Pasta só com o 1º artista principal; arquivo/tags com todos.
        "_artista_pasta": _artista_principal_da_tag(tags, protegidos) or album_artist or track_artist,
        "_qualidade": qualidade,
        "media_type": release_type,
        "release_type": release_type,
        "explicit": is_explicit,
        "ExplicitFlag": is_explicit,
        "_evidencia_explicita": evidencia,
        "_versao_faixa": versao_faixa,
    }


def _audio_files(root: str, include_playlists: bool) -> list[str]:
    found = []
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(
            d for d in dirs if not d.startswith(".") and d not in (JOURNAL_DIRNAME, "_duplicatas")
        )
        relative = os.path.relpath(current, root)
        first = relative.split(os.sep, 1)[0] if relative != "." else ""
        if not include_playlists and first.casefold() in _PASTAS_PLAYLIST:
            dirs[:] = []
            continue
        for name in files:
            if name.lower().endswith(AUDIO_EXTENSIONS):
                found.append(os.path.abspath(os.path.join(current, name)))
    return sorted(found)


def _album_root(source: str) -> str:
    """Pasta do álbum: o pai, se a faixa mora numa subpasta ``CD 01``."""
    folder = os.path.dirname(source)
    if is_disc_folder(os.path.basename(folder)):
        return os.path.dirname(folder)
    return folder


def _attrs_pasta_sem_marcador(attrs: dict[str, Any]) -> dict[str, Any]:
    """Valores da pasta do álbum sem marcador da faixa.

    Pasta de álbum não leva 🅴 (marcador é da faixa; ALBUM/ALBUMSORT
    idem). O ``nome_pasta_album`` do núcleo novo infere marcador de
    qualquer campo string -- ``track_title`` explícito de uma faixa
    punha 🅴 só na pasta dela e o álbum bloqueava por destinos
    diferentes. Aqui todo texto sai sem marcador e o estado explícito
    da pasta é limpo; o nome da faixa continua com o dele.
    """
    pasta: dict[str, Any] = {}
    for chave, valor in attrs.items():
        if chave in ("explicit", "ExplicitFlag"):
            pasta[chave] = False
        elif isinstance(valor, str) and not chave.startswith("_"):
            pasta[chave] = sem_marcadores(valor)
        else:
            pasta[chave] = valor
    pasta["_evidencia_explicita"] = False
    return pasta


def _destination(
    root: str,
    source: str,
    attrs: dict[str, Any],
    folder_format: str,
    track_format: str,
    attrs_pasta: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """(destino da faixa, pasta do álbum) pelos templates únicos do núcleo.

    A pasta usa ``attrs_pasta`` (agregado real do álbum: misto não
    separa as faixas em pastas diferentes nem rotula pela 1ª); o nome
    da faixa usa a qualidade real dela.
    """
    pasta = _attrs_pasta_sem_marcador(attrs_pasta or attrs)
    album_dir = os.path.join(
        root,
        nome_pasta_album(pasta, template_sem_vazios(folder_format, pasta)),
    )
    stem = ""  # renderizado abaixo, com a versão diferenciando
    # Versão após o título em TODO filename (template padrão usa
    # {track_title_base}) e marcador único/idempotente: explícita
    # ganha exatamente um 🅴 final mesmo com template salvo sem
    # {explicit}/{version}; limpa com evidência perde o final; sem
    # evidência só colapsa repetição. Sem tag VERSION, a versão sai
    # do próprio TITLE canônico (``Song (Live)`` -> ``Live``).
    evidencia = attrs.get("_evidencia_explicita", "ausente")
    if evidencia not in (True, False, None):
        evidencia = True if attrs.get("explicit") else None
    titulo_base = str(attrs.get("track_title_base") or "")
    versao_faixa = str(attrs.get("_versao_faixa") or "")
    if not versao_faixa:
        titulo_cheio = sem_marcadores(attrs.get("track_title"))
        if titulo_base and titulo_cheio.casefold().startswith(titulo_base.casefold()):
            resto = titulo_cheio[len(titulo_base) :].strip()
            if resto.startswith("(") and resto.endswith(")") and len(resto) > 2:
                versao_faixa = resto[1:-1].strip()
    valores = dict(attrs)
    # {version} do filename é a da FAIXA: sem versão própria fica
    # vazio (o padrão ``({version})`` colapsa), nunca a do álbum
    # (``Song (Deluxe)`` numa faixa comum).
    valores["version"] = versao_faixa
    if versao_faixa:
        # {track_title} do organize é só a tag TITLE: com a versão
        # só em VERSION ela sumia; compõe o título completo.
        # Template já com {version} renderiza a versão pelo campo:
        # título completo duplicaria (``Song (Live) (Live)``).
        if "{version" not in str(track_format or ""):
            valores["track_title"] = titulo_versao_canonico(titulo_base, versao_faixa, evidencia)
    stem = renderizar_stem_com_versao(
        track_format,
        valores,
        lambda v: nome_faixa(v, template_sem_vazios(track_format, v), extensao=Path(source).suffix),
        titulo_base,
        versao_faixa,
        evidencia,
    )
    if not stem or stem == "_":
        raise ValueError("o formato da faixa produziu um nome vazio")
    disc_count = _number(attrs.get("disc_count"), 1)
    disc_number = _number(attrs.get("disc_number"), 1)
    if disc_count > 1:
        stem = os.path.join(pasta_disco(disc_number), stem)
    destination = os.path.abspath(os.path.join(album_dir, stem + Path(source).suffix))
    root_real = os.path.realpath(root)
    try:
        within = os.path.normcase(
            os.path.commonpath((root_real, os.path.realpath(destination)))
        ) == os.path.normcase(root_real)
    except ValueError:
        within = False
    if not within:
        raise ValueError("o formato produziria um caminho fora da pasta da biblioteca")
    return destination, os.path.abspath(album_dir)


def _relacionados_da_faixa(
    source: str, destination: str, listagens: dict[str, list[str]]
) -> tuple[list[tuple[str, str]], list[str]]:
    """Sidecars do mesmo stem (caixa-insensível) e os que ficam (symlink).

    Devolve ``([(origem, destino)], [origens que ficam])``. O sufixo
    original (com a caixa dele) é preservado no destino.
    """
    pasta = os.path.dirname(source)
    stem = os.path.splitext(os.path.basename(source))[0]
    dest_stem = os.path.splitext(destination)[0]
    sufixos = SIDECAR_SUFFIXES + _CAPA_FAIXA_EXTENSOES
    if pasta not in listagens:
        try:
            listagens[pasta] = sorted(os.listdir(pasta))
        except OSError:
            listagens[pasta] = []
    encontrados: list[tuple[str, str]] = []
    ficam: list[str] = []
    for nome in listagens[pasta]:
        if nome.casefold() in _CAPAS_ALBUM_RESERVADAS:
            continue  # capa do álbum, não da faixa (ex.: ``Cover.flac``)
        # Sufixo pelo final: casefold pode mudar o comprimento (ß/ﬀ),
        # então cortar pelo tamanho do stem erraria o resto.
        resto = next(
            (
                nome[len(nome) - len(sufixo) :]
                for sufixo in sufixos
                if len(nome) > len(sufixo)
                and nome.casefold().endswith(sufixo)
                and nome[: len(nome) - len(sufixo)].casefold() == stem.casefold()
            ),
            None,
        )
        if resto is None:
            continue
        origem = os.path.join(pasta, nome)
        if os.path.islink(origem) or not os.path.isfile(origem):
            ficam.append(origem)
            continue
        destino = dest_stem + resto
        if os.path.normcase(os.path.abspath(origem)) != os.path.normcase(os.path.abspath(destino)):
            encontrados.append((origem, destino))
    return encontrados, ficam


def _pastas_vazias_previstas(
    root: str, moves: list[dict[str, str]], avisos: list[dict[str, str]]
) -> tuple[list[str], list[dict[str, Any]]]:
    """Pastas que esta execução esvaziaria e as mantidas com sobra.

    Candidatas: pastas de origem dos movimentos e os pais até, sem
    incluir, a raiz. Simula o que sobra em cada uma (saídas, chegadas e
    subpastas removíveis de baixo para cima): vazia de verdade entra em
    ``seriam_removidas``; sobrando só o que não acompanhou (desconhecido,
    lixo de SO, álbum parcial, pasta vazia pré-existente), entra em
    ``mantidas`` com o motivo. Pasta que continua com outro álbum ou
    recebe destino novo não é nem removida nem "mantida com sobra".
    Raiz e symlink nunca são removidos.
    """
    root_abs = os.path.abspath(root)

    def dentro(pasta: str) -> bool:
        try:
            return os.path.commonpath((root_abs, pasta)) == root_abs and pasta != root_abs
        except ValueError:
            return False

    candidatas: set[str] = set()
    for item in moves:
        origem_dir = os.path.dirname(item["source"])
        if os.path.normcase(origem_dir) == os.path.normcase(os.path.dirname(item["destination"])):
            continue  # renomeação na mesma pasta não esvazia nada
        pasta = origem_dir
        while dentro(pasta):
            candidatas.add(pasta)
            pasta = os.path.dirname(pasta)
    if not candidatas:
        return [], []

    fontes_aviso = {os.path.normcase(os.path.abspath(a["source"])) for a in avisos}
    # Pastas de álbum que mudam parcialmente: o que ficar nelas é sobra.
    raizes_album = {
        os.path.normcase(_album_root(item["source"])) for item in moves if item.get("tipo") == "faixa"
    }

    def eh_sobra(caminho: str, mantidas: set[str], profundidade: int = 0) -> bool:
        chave = os.path.normcase(os.path.abspath(caminho))
        if chave in fontes_aviso or chave in mantidas:
            return True
        if os.path.islink(caminho) or _eh_lixo_so(os.path.basename(caminho)):
            return True
        if os.path.isdir(caminho):
            try:
                entradas = os.listdir(caminho)
            except OSError:
                return True
            if not entradas:
                return True  # vazia pré-existente alheia
            # Subpasta que só tem sobra (ex.: Extras/desconhecido) é sobra.
            return profundidade < 8 and all(
                eh_sobra(os.path.join(caminho, nome), mantidas, profundidade + 1) for nome in entradas
            )
        # Arquivo que ficou numa pasta de álbum que mudou (parcial/avisado).
        pasta = os.path.dirname(caminho)
        while True:
            if os.path.normcase(pasta) in raizes_album:
                return True
            pai = os.path.dirname(pasta)
            if pai == pasta or not dentro(pai) and os.path.normcase(pai) not in raizes_album:
                return os.path.normcase(pasta) in raizes_album
            pasta = pai

    # Saídas/chegadas indexadas por pasta numa passagem só: sem isso a
    # previsão é quadrática em bibliotecas grandes (devin PR #137).
    saidas: dict[str, set[str]] = {}
    chegadas_por_pasta: dict[str, set[str]] = {}
    for item in moves:
        saidas.setdefault(os.path.dirname(item["source"]), set()).add(os.path.basename(item["source"]))
        filho = item["destination"]
        pai = os.path.dirname(filho)
        while dentro(pai):
            chegadas_por_pasta.setdefault(pai, set()).add(os.path.basename(filho))
            filho, pai = pai, os.path.dirname(pai)

    seriam: list[str] = []
    mantidas: list[dict[str, Any]] = []
    removiveis: set[str] = set()
    mantidas_chaves: set[str] = set()
    for pasta in sorted(candidatas, key=lambda p: p.count(os.sep), reverse=True):
        if os.path.islink(pasta):
            mantidas.append({"pasta": pasta, "motivo": "link simbólico nunca é apagado", "sobrou": []})
            mantidas_chaves.add(os.path.normcase(pasta))
            continue
        try:
            atuais = {nome: os.path.join(pasta, nome) for nome in os.listdir(pasta)}
        except OSError:
            continue
        sobra = dict(atuais)
        for nome in saidas.get(pasta, ()):
            sobra.pop(nome, None)
        for nome, caminho in list(sobra.items()):
            if os.path.normcase(caminho) in removiveis:
                del sobra[nome]
        chegadas = chegadas_por_pasta.get(pasta, set())
        for nome in chegadas:
            sobra.setdefault(nome, os.path.join(pasta, nome))
        if not sobra:
            seriam.append(pasta)
            removiveis.add(os.path.normcase(pasta))
        elif not chegadas and all(eh_sobra(caminho, mantidas_chaves) for caminho in sobra.values()):
            nomes = sorted(sobra)
            mantidas.append(
                {
                    "pasta": pasta,
                    "motivo": "sobrou o que não acompanhou: "
                    + ", ".join(nomes[:4])
                    + ("…" if len(nomes) > 4 else ""),
                    "sobrou": nomes,
                }
            )
            mantidas_chaves.add(os.path.normcase(pasta))
    return seriam, mantidas


def _remover_pastas_vazias(root: str, previstas: list[str]) -> tuple[list[str], list[dict[str, Any]]]:
    """``os.rmdir`` revalidando na hora; sobrou algo, a pasta fica e é dita."""
    root_abs = os.path.abspath(root)
    removidas: list[str] = []
    mantidas: list[dict[str, Any]] = []
    for pasta in previstas:  # já vem de baixo para cima
        if os.path.abspath(pasta) == root_abs or os.path.islink(pasta):
            mantidas.append({"pasta": pasta, "motivo": "raiz/link simbólico nunca é apagado", "sobrou": []})
            continue
        try:
            sobrou = sorted(os.listdir(pasta))
        except FileNotFoundError:
            continue  # já sumiu: nada a fazer
        except OSError as exc:
            mantidas.append({"pasta": pasta, "motivo": f"não foi possível conferir: {exc}", "sobrou": []})
            continue
        if sobrou:
            mantidas.append(
                {
                    "pasta": pasta,
                    "motivo": "sobrou o que não acompanhou: "
                    + ", ".join(sobrou[:4])
                    + ("…" if len(sobrou) > 4 else ""),
                    "sobrou": sobrou,
                }
            )
            continue
        try:
            os.rmdir(pasta)
            removidas.append(pasta)
        except OSError as exc:
            mantidas.append({"pasta": pasta, "motivo": f"não foi possível apagar: {exc}", "sobrou": []})
    return removidas, mantidas


def _pastas_criadas_previstas(root: str, moves: list[dict[str, str]]) -> list[str]:
    """Pastas de destino que ainda não existem (p/ journal e undo)."""
    root_abs = os.path.abspath(root)
    criadas: set[str] = set()
    for item in moves:
        pasta = os.path.dirname(item["destination"])
        while pasta != root_abs:
            try:
                if os.path.commonpath((root_abs, pasta)) != root_abs:
                    break
            except ValueError:
                break
            if os.path.isdir(pasta):
                break
            criadas.add(pasta)
            pasta = os.path.dirname(pasta)
    return sorted(criadas, key=lambda p: p.count(os.sep), reverse=True)


def _so_muda_caixa(origem: str, destino: str) -> bool:
    """Renomeação só de capitalização na mesma pasta, em volume que
    ignora caixa (APFS/NTFS): o destino já resolve para a própria
    origem, então atalho para ela continua válido (devin qobuz PR #95).
    Em volume sensível à caixa o destino não existe e devolve False;
    entrada distinta com a grafia do destino (hardlink) também."""
    if os.path.dirname(os.path.abspath(origem)) != os.path.dirname(os.path.abspath(destino)):
        return False
    nome_origem = os.path.basename(origem)
    nome_destino = os.path.basename(destino)
    if nome_origem == nome_destino or nome_origem.casefold() != nome_destino.casefold():
        return False
    try:
        if nome_destino in os.listdir(os.path.dirname(origem)):
            return False
        return os.path.samefile(origem, destino)
    except OSError:
        return False


def _mp4s_do_indice(pasta: str) -> set[str]:
    """MP4 brutos (áudio) registrados no ``.tidal-faixas.json`` da pasta."""
    try:
        with open(os.path.join(pasta, ".tidal-faixas.json"), encoding="utf-8") as fh:
            indice = json.load(fh)
    except (OSError, ValueError):
        return set()
    if not isinstance(indice, dict):
        return set()
    return {
        os.path.abspath(os.path.join(pasta, nome))
        for nome in indice.values()
        if isinstance(nome, str) and os.path.basename(nome) == nome and nome.casefold().endswith(".mp4")
    }


def _tags_video_mp4(path: str) -> dict[str, str] | None:
    """Tags de um vídeo Tidal conhecido (``TIDALVIDEOID``), ou ``None``.

    ``None`` = não é vídeo nosso (desconhecido, canvas, MP4 de áudio):
    o organize nunca move o que não reconhece. Lê só o átomo de tags
    via mutagen; arquivo ilegível também devolve ``None``.
    """
    try:
        from mutagen.mp4 import MP4

        tags = MP4(path).tags
    except Exception:
        return None
    if not tags:
        return None

    def texto(*chaves: str) -> str:
        for chave in chaves:
            valor = tags.get(chave)
            if isinstance(valor, (list, tuple)):
                valor = valor[0] if valor else None
            if isinstance(valor, bytes):
                valor = valor.decode("utf-8", "replace")
            if valor is not None and str(valor).strip():
                return str(valor).strip()
        return ""

    video_id = texto("----:com.apple.iTunes:TIDALVIDEOID")
    if not video_id:
        return None
    return {
        "TIDALVIDEOID": video_id,
        "TITLE": texto("\xa9nam"),
        "ARTIST": texto("\xa9ART"),
        "ALBUMARTIST": texto("aART"),
        "ALBUM": texto("\xa9alb"),
        "DATE": texto("\xa9day"),
    }


def _mp4_candidatos(root: str) -> list[str]:
    """MP4s que podem ser vídeo (fora canvas e MP4-índice de áudio)."""
    encontrados: list[str] = []
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(
            d for d in dirs if not d.startswith(".") and d not in (JOURNAL_DIRNAME, "_duplicatas")
        )
        indexados = {os.path.normcase(p) for p in _mp4s_do_indice(current)} if files else set()
        for name in files:
            if not name.casefold().endswith(".mp4") or name.casefold() == "canvas.mp4":
                continue
            caminho = os.path.abspath(os.path.join(current, name))
            if os.path.normcase(caminho) in indexados:
                continue
            encontrados.append(caminho)
    return sorted(encontrados)


def _destino_video_organize(root: str, source: str, tags: dict[str, str], protegidos: Any = ()) -> str:
    """Destino retroativo do vídeo: álbum conhecido ou pasta do artista.

    Mesmo desenho do download direto: ``Albums/<principal> - <álbum>
    (<ano>)`` com álbum na tag, senão ``Artists/<principal>``. Nome do
    arquivo preservado. Artista/ano caem p/ o nome do arquivo
    (``Artista - Título (ano) [TIDAL ID n].mp4``) quando a tag falta.
    """
    nome = os.path.basename(source)
    artista_arquivo = nome.split(" - ", 1)[0].strip() if " - " in nome else ""
    ano_arquivo = re.search(r"\((\d{4})\)\s*\[TIDAL ID", nome)
    principal = _artista_principal_da_tag(tags, protegidos) or artista_arquivo or "Unknown"
    album = (tags.get("ALBUM") or "").strip()
    if album:
        data = (tags.get("DATE") or "").strip()
        ano = data[:4] if data[:4].isdigit() else (ano_arquivo.group(1) if ano_arquivo else "0000")
        pasta = sanitize_component(f"{principal} - {album} ({ano})")
        return os.path.join(root, "Albums", pasta, nome)
    return os.path.join(root, "Artists", sanitize_component(principal), nome)


def _plan_moves(
    root: str,
    folder_format: str,
    track_format: str,
    *,
    include_playlists: bool,
    artists_with_comma: Any = (),
    organizar_videos: bool | None = None,
) -> dict[str, Any]:
    """Plano seguro: conflito/erro numa pasta bloqueia o álbum inteiro.

    Cada movimento sai classificado em ``tipo``: ``faixa``, ``video``,
    ``relacionado_faixa``, ``relacionado_video`` ou
    ``relacionado_album``. Desconhecido/lixo de SO não entra no plano:
    vira ``avisos`` e mantém a pasta. Vídeo Tidal conhecido
    (``TIDALVIDEOID``) solto vai p/ ``Albums/`` (álbum na tag) ou
    ``Artists/``; ``organizar_videos=None`` autodetecta raiz de vídeos
    (vídeo conhecido na raiz ou em ``Albums``/``Artists``/``Playlists``)
    p/ a biblioteca de áudio não arrastar vídeo embutido em álbum.
    """
    audio = _audio_files(root, include_playlists)
    planned: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []
    avisos: list[dict[str, str]] = []
    audit: dict[str, dict[str, Any]] = {}
    blocked_roots: set[str] = set()
    album_dirs: dict[str, set[str]] = {}
    listagens: dict[str, list[str]] = {}
    # Origens indexadas pela chave do álbum (devin qobuz PR #95: sem
    # revarrer a biblioteca inteira para cada álbum ao decidir se ele
    # sai inteiro) e destino de cada subpasta de disco, p/ os ativos
    # dela seguirem as faixas mesmo trocando o nome (``Disc 1`` ->
    # ``CD 01`` canônico do núcleo).
    fontes_por_raiz: dict[str, list[str]] = {}
    destino_por_disco: dict[str, dict[str, set[str]]] = {}

    def key(path: str) -> str:
        return os.path.normcase(os.path.abspath(path))

    # Faixa que é link simbólico nunca é movida (devin qobuz PR #95:
    # entre volumes a cópia seguiria o link e o undo devolveria arquivo
    # comum, não o link). Fica no lugar, com aviso, antes de ler tags;
    # as demais faixas do álbum seguem e os relacionados do álbum
    # ficam (álbum parcial), mantendo a pasta.
    audio_original = audio
    links_audio: list[str] = []
    audio_real: list[str] = []
    for _fonte in audio:
        fontes_por_raiz.setdefault(key(_album_root(_fonte)), []).append(_fonte)
        if os.path.islink(_fonte):
            links_audio.append(_fonte)
            motivo = "faixa é link simbólico; ficou no lugar (nunca é movida nem apagada)"
            avisos.append({"source": _fonte, "reason": motivo, "_root": key(_album_root(_fonte))})
            audit[key(_fonte)] = {
                "source": _fonte,
                "destination": None,
                "source_dir": os.path.dirname(_fonte),
                "status": "skipped",
                "reason": motivo,
                # Pulada por política, não por erro: aviso basta, o
                # comando não sai com código de falha (devin qobuz PR #95).
                "sem_erro": True,
            }
        else:
            audio_real.append(_fonte)
    audio = audio_real

    # 1ª passada: metadados + agregado real por pasta de álbum.
    metadados: dict[str, dict[str, Any]] = {}
    agregados: dict[str, Any] = {}
    for source in audio:
        try:
            metadados[source] = metadata_for_file(source, artists_with_comma)
        except Exception:
            metadados[source] = {}
    arquivos_por_raiz: dict[str, list[str]] = {}
    for source in audio:
        arquivos_por_raiz.setdefault(key(_album_root(source)), []).append(source)
    # Agregado sondando os arquivos do disco (cálculo central #137),
    # com o probe já feito na metadata (um parse por faixa; inclui o
    # fallback de tags BIT_DEPTH/SAMPLING_RATE do FLAC sem probe).
    agregados = {
        root_key: agregar_qualidades_de_arquivos(
            arquivos,
            sondar=lambda caminho: metadados[caminho].get("_qualidade") or QualidadeReal(),
        )
        for root_key, arquivos in arquivos_por_raiz.items()
    }

    for source in audio:
        root_key = key(_album_root(source))
        try:
            attrs = metadados[source]
            if not attrs.get("track_title") or not attrs.get("album_title"):
                raise ValueError("tags TITLE/ALBUM ausentes; não é seguro calcular o destino")
            agregado = agregados[root_key]
            attrs_pasta = {
                **attrs,
                # Qualidade da pasta pelo agregado real sondado
                # (cálculo central #137; misto sem prometer a maior).
                **valores_template_agregado(agregado),
                # Pasta: {artist}/{album_artist} só o 1º principal.
                "artist": attrs.get("_artista_pasta") or attrs.get("artist", ""),
                "album_artist": attrs.get("_artista_pasta") or attrs.get("album_artist", ""),
                "albumartist": attrs.get("_artista_pasta") or attrs.get("albumartist", ""),
            }
            destination, album_dir = _destination(
                root,
                source,
                attrs,
                folder_format,
                track_format,
                attrs_pasta=attrs_pasta,
            )
            album_dirs.setdefault(root_key, set()).add(key(album_dir))
            if is_disc_folder(os.path.basename(os.path.dirname(source))):
                relativo_destino = os.path.relpath(os.path.dirname(destination), album_dir)
                if relativo_destino != ".":
                    destino_por_disco.setdefault(root_key, {}).setdefault(
                        key(os.path.dirname(source)), set()
                    ).add(relativo_destino)
            changed = key(source) != key(destination)
            audit[key(source)] = {
                "source": source,
                "destination": destination,
                "source_dir": os.path.dirname(source),
                "status": "changed" if changed else "unchanged",
            }
            if changed:
                planned.append(
                    {
                        "source": source,
                        "destination": destination,
                        "tipo": "faixa",
                        "_root": root_key,
                        "_album_dir": album_dir,
                    }
                )
                sidecars, ficam = _relacionados_da_faixa(source, destination, listagens)
                for sidecar, sidecar_destino in sidecars:
                    planned.append(
                        {
                            "source": sidecar,
                            "destination": sidecar_destino,
                            "tipo": "relacionado_faixa",
                            "_root": root_key,
                            "_album_dir": album_dir,
                        }
                    )
                for sidecar in ficam:
                    avisos.append(
                        {
                            "source": sidecar,
                            "reason": "relacionado da faixa é link simbólico/pasta; ficou no lugar",
                            "_root": root_key,
                        }
                    )
        except Exception as exc:
            logger.debug("Não foi possível planejar %s: %s", source, exc, exc_info=True)
            blocked_roots.add(root_key)
            audit[key(source)] = {
                "source": source,
                "destination": None,
                "source_dir": os.path.dirname(source),
                "status": "skipped",
                "reason": str(exc),
            }
            errors.append({"source": source, "reason": str(exc)})

    # Vídeos Tidal conhecidos: retroativo do destino direto (álbum
    # conhecido -> Albums/, senão Artists/). Antes dos relacionados do
    # álbum p/ o vídeo planejado não virar "desconhecido" da pasta de
    # áudio. Conflito bloqueia só o próprio vídeo (raiz = ele mesmo).
    if organizar_videos is not False:
        candidatos = _mp4_candidatos(root)
        tags_video: dict[str, dict[str, str]] = {}
        if organizar_videos:
            sondar = candidatos
        else:
            sondar = []
            for caminho in candidatos:
                relativo = os.path.relpath(caminho, root)
                partes = relativo.split(os.sep)
                if len(partes) == 1 or partes[0].casefold() in ("albums", "artists", "playlists"):
                    sondar.append(caminho)
        for caminho in sondar:
            if os.path.islink(caminho):
                continue
            tags = _tags_video_mp4(caminho)
            if tags is not None:
                tags_video[caminho] = tags
        if organizar_videos or tags_video:
            for caminho in candidatos:
                if caminho not in tags_video and not os.path.islink(caminho):
                    tags = _tags_video_mp4(caminho)
                    if tags is not None:
                        tags_video[caminho] = tags
            for source in sorted(tags_video):
                relativo = os.path.relpath(source, root)
                primeira = relativo.split(os.sep, 1)[0].casefold()
                if primeira in _PASTAS_PLAYLIST:
                    continue  # vídeo de playlist fica onde a playlist pôs
                if primeira in ("artists", "albums"):
                    # Já organizado: a tag unida não guarda o papel MAIN,
                    # então recalcular pelo 1º nome tiraria o clipe da
                    # pasta certa quando um convidado vem primeiro
                    # (devin PR #163). Migração é só p/ solto/fora.
                    audit[key(source)] = {
                        "source": source,
                        "destination": source,
                        "source_dir": os.path.dirname(source),
                        "status": "unchanged",
                        "tipo_item": "video",
                        "_root": key(source),
                    }
                    continue
                video_root_key = key(source)
                destination = os.path.abspath(
                    _destino_video_organize(root, source, tags_video[source], artists_with_comma)
                )
                changed = key(source) != key(destination)
                audit[key(source)] = {
                    "source": source,
                    "destination": destination,
                    "source_dir": os.path.dirname(source),
                    "status": "changed" if changed else "unchanged",
                    "tipo_item": "video",
                    "_root": video_root_key,
                }
                if not changed:
                    continue
                planned.append(
                    {
                        "source": source,
                        "destination": destination,
                        "tipo": "video",
                        "video_id": tags_video[source].get("TIDALVIDEOID", ""),
                        "_root": video_root_key,
                        "_album_dir": os.path.dirname(destination),
                    }
                )
                sidecars, ficam = _relacionados_da_faixa(source, destination, listagens)
                sidecar_json = source + ".json"
                if os.path.isfile(sidecar_json) and not os.path.islink(sidecar_json):
                    sidecars.append((sidecar_json, destination + ".json"))
                elif os.path.lexists(sidecar_json):
                    ficam.append(sidecar_json)
                for sidecar, sidecar_destino in sidecars:
                    planned.append(
                        {
                            "source": sidecar,
                            "destination": sidecar_destino,
                            "tipo": "relacionado_video",
                            "_root": video_root_key,
                            "_album_dir": os.path.dirname(destination),
                        }
                    )
                for sidecar in ficam:
                    avisos.append(
                        {
                            "source": sidecar,
                            "reason": "relacionado do vídeo é link simbólico/pasta; ficou no lugar",
                            "_root": video_root_key,
                        }
                    )
            # Vídeo conhecido que é link simbólico: nunca move, avisa.
            for caminho in candidatos:
                if os.path.islink(caminho) and key(caminho) not in audit:
                    destino_link = os.path.realpath(caminho)
                    if destino_link.casefold().endswith(".mp4") and _tags_video_mp4(destino_link):
                        motivo = "vídeo é link simbólico; ficou no lugar (nunca é movido nem apagado)"
                        avisos.append({"source": caminho, "reason": motivo, "_root": key(caminho)})
                        audit[key(caminho)] = {
                            "source": caminho,
                            "destination": None,
                            "source_dir": os.path.dirname(caminho),
                            "status": "skipped",
                            "reason": motivo,
                            "sem_erro": True,
                            "tipo_item": "video",
                            "_root": key(caminho),
                        }

    # Relacionados do álbum: só acompanham se a pasta inteira muda para um
    # destino único. Desconhecido/lixo de SO/symlink/álbum aninhado ficam,
    # com aviso, mantendo a pasta (nunca são movidos nem apagados).
    planned_sources = {key(item["source"]) for item in planned}
    faixas_planejadas = {key(item["source"]) for item in planned if item["tipo"] == "faixa"}
    # Pastas (e ancestrais) que contêm áudio: detecta álbum aninhado.
    # MP4 bruto indexado conta como áudio (álbum só-MP4 aninhado fica).
    pastas_com_audio: set[str] = set()

    def _marcar_com_audio(pasta: str) -> None:
        while True:
            pastas_com_audio.add(key(pasta))
            pai = os.path.dirname(pasta)
            if pai == pasta:
                break
            pasta = pai

    for source in audio_original:
        _marcar_com_audio(os.path.dirname(source))
    for atual, _dirs, arquivos in os.walk(root):
        if ".tidal-faixas.json" in arquivos and any(os.path.isfile(mp4) for mp4 in _mp4s_do_indice(atual)):
            _marcar_com_audio(atual)
    roots = {item["_root"]: item["_album_dir"] for item in planned if item["tipo"] == "faixa"}
    for root_key, album_dir in roots.items():
        if root_key in blocked_roots:
            continue
        if len(album_dirs.get(root_key, set())) != 1:
            errors.append(
                {
                    "source": root_key,
                    "reason": "a pasta contém faixas de álbuns com destinos diferentes; "
                    "relacionados do álbum não foram movidos",
                }
            )
            blocked_roots.add(root_key)
            continue
        sample = next(i["source"] for i in planned if i["_root"] == root_key and i["tipo"] == "faixa")
        album_root = _album_root(sample)
        if key(album_root) == key(album_dir):
            continue  # só renomeia faixa: relacionados do álbum já estão lá
        if key(album_root) == key(root):
            extras = [
                e.path
                for e in os.scandir(album_root)
                if key(e.path) not in planned_sources and not e.name.lower().endswith(AUDIO_EXTENSIONS)
            ]
            if extras:
                avisos.append(
                    {
                        "source": album_root,
                        "reason": "arquivos na raiz da biblioteca não acompanham o álbum "
                        "(não dá para saber de qual álbum são); ficaram no lugar",
                        "_root": root_key,
                    }
                )
            continue
        # Álbum parcial: faixa deste álbum que fica (já certa/bloqueada)
        # mantém os relacionados do álbum na pasta antiga.
        ficam = [
            source for source in fontes_por_raiz.get(root_key, []) if key(source) not in faixas_planejadas
        ]
        if ficam:
            avisos.append(
                {
                    "source": album_root,
                    "reason": f"a pasta não muda inteira ({len(ficam)} faixa(s) ficam); "
                    "relacionados do álbum ficaram no lugar",
                    "_root": root_key,
                }
            )
            continue
        # MP4 bruto é áudio do álbum (índice .tidal-faixas.json ID->arquivo),
        # não vídeo desconhecido: acompanha com nome/caminho preservados.
        mp4s_do_indice: set[str] = set()
        stems_mp4: set[tuple[str, str]] = set()
        for atual_indice, _dirs_indice, arquivos_indice in os.walk(album_root):
            if ".tidal-faixas.json" not in arquivos_indice:
                continue
            for mp4 in _mp4s_do_indice(atual_indice):
                mp4s_do_indice.add(key(mp4))
                stems_mp4.add(
                    (key(os.path.dirname(mp4)), os.path.splitext(os.path.basename(mp4))[0].casefold())
                )
        for current, dirs, files in os.walk(album_root):
            mantidas_dirs = []
            for nome_dir in sorted(dirs):
                caminho_dir = os.path.join(current, nome_dir)
                if os.path.islink(caminho_dir):
                    avisos.append(
                        {
                            "source": caminho_dir,
                            "reason": "link simbólico ficou no lugar (nunca é movido nem apagado)",
                            "_root": root_key,
                        }
                    )
                elif nome_dir.startswith(".") or _eh_lixo_so(nome_dir):
                    avisos.append(
                        {
                            "source": caminho_dir,
                            "reason": "pasta oculta/de sistema ficou no lugar, mantendo a pasta do álbum",
                            "_root": root_key,
                        }
                    )
                elif key(caminho_dir) in pastas_com_audio and not is_disc_folder(nome_dir):
                    # Fronteira de álbum vence o nome: ``Scans``/``Artwork``
                    # com faixas próprias (inclusive só link ou MP4
                    # indexado) é outro álbum, não arte deste
                    # (devin qobuz PR #95).
                    avisos.append(
                        {
                            "source": caminho_dir,
                            "reason": "álbum aninhado ficou no lugar (não é relacionado deste álbum)",
                            "_root": root_key,
                        }
                    )
                else:
                    mantidas_dirs.append(nome_dir)
            dirs[:] = mantidas_dirs
            for name in sorted(files):
                asset = os.path.abspath(os.path.join(current, name))
                if key(asset) in planned_sources or name.lower().endswith(AUDIO_EXTENSIONS):
                    continue
                if os.path.islink(asset):
                    avisos.append(
                        {
                            "source": asset,
                            "reason": "link simbólico ficou no lugar (nunca é movido nem apagado)",
                            "_root": root_key,
                        }
                    )
                    continue
                if _eh_lixo_so(name):
                    avisos.append(
                        {
                            "source": asset,
                            "reason": "lixo de sistema/temporário ficou no lugar, mantendo a pasta",
                            "_root": root_key,
                        }
                    )
                    continue
                relative = os.path.relpath(asset, album_root)
                # Acompanhante do MP4 indexado (letra .lrc etc., mesmo stem):
                # acompanha com o nome preservado, como o da faixa comum.
                acompanhante_mp4 = any(
                    len(name) > len(sufixo)
                    and name.casefold().endswith(sufixo)
                    and (key(current), name[: len(name) - len(sufixo)].casefold()) in stems_mp4
                    for sufixo in SIDECAR_SUFFIXES
                )
                if (
                    not _eh_relacionado_album(name, relative)
                    and key(asset) not in mp4s_do_indice
                    and not acompanhante_mp4
                ):
                    avisos.append(
                        {
                            "source": asset,
                            "reason": "arquivo desconhecido ficou no lugar, mantendo a pasta",
                            "_root": root_key,
                        }
                    )
                    continue
                destino_relativo = relative
                partes_rel = relative.split(os.sep)
                if len(partes_rel) > 1 and is_disc_folder(partes_rel[0]):
                    discos_destino = destino_por_disco.get(root_key, {}).get(
                        key(os.path.join(album_root, partes_rel[0])), set()
                    )
                    if len(discos_destino) > 1:
                        # Subpasta reúne faixas de vários discos: a ordem
                        # dos nomes não diz de quem é o ativo; fica, com
                        # aviso, em vez de ir para o CD errado (devin
                        # PR #139).
                        avisos.append(
                            {
                                "source": asset,
                                "reason": "subpasta de disco reúne faixas de vários discos; "
                                "relacionado ficou no lugar (não dá para saber o disco dele)",
                                "_root": root_key,
                            }
                        )
                        continue
                    if discos_destino:
                        destino_relativo = os.path.join(next(iter(discos_destino)), *partes_rel[1:])
                destination = os.path.abspath(os.path.join(album_dir, destino_relativo))
                if key(asset) == key(destination):
                    continue
                planned.append(
                    {
                        "source": asset,
                        "destination": destination,
                        "tipo": "relacionado_faixa" if acompanhante_mp4 else "relacionado_album",
                        "_root": root_key,
                        "_album_dir": album_dir,
                    }
                )
                planned_sources.add(key(asset))

    # Link preservado apontando para faixa que seria movida quebraria
    # com a mudança: bloqueia o álbum da faixa referenciada, sem tocar
    # no link (devin qobuz PR #95). Relativo, absoluto e biblioteca
    # acessada por link caem no realpath dos dois lados.
    faixas_por_origem = {
        key(os.path.realpath(item["source"])): item for item in planned if item["tipo"] == "faixa"
    }

    # Índice por grafia dobrada: só candidatos com o mesmo caminho a
    # menos da caixa são conferidos, sem varrer todas as faixas por
    # atalho (devin PR #139).
    def grafia(caminho: str) -> str:
        # NFC + casefold: no APFS, acento composto e decomposto são a
        # mesma entrada (devin PR #139).
        return unicodedata.normalize("NFC", key(caminho)).casefold()

    faixas_por_grafia: dict[str, list[dict[str, str]]] = {}
    for item in planned:
        if item["tipo"] == "faixa":
            faixas_por_grafia.setdefault(grafia(os.path.realpath(item["source"])), []).append(item)
    for link in links_audio:
        alvo = os.path.realpath(link)
        referenciada = faixas_por_origem.get(key(alvo))
        if referenciada is None:
            # APFS que ignora caixa: o alvo pode ter grafia diferente da
            # faixa e o realpath mantém a grafia do link. Só a mesma
            # entrada (mesma pasta, nome a menos da caixa) confirmada
            # pela identidade bloqueia — hardlink em outra pasta/nome é
            # outra entrada e continua válido se esta mover (devin
            # PR #139).
            for item in faixas_por_grafia.get(grafia(alvo), []):
                origem = os.path.realpath(item["source"])
                if grafia(os.path.dirname(origem)) != grafia(os.path.dirname(alvo)):
                    continue
                if grafia(os.path.basename(origem)) != grafia(os.path.basename(alvo)):
                    continue
                try:
                    # Mesma entrada, não só mesmo arquivo: pai tem que
                    # ser o mesmo diretório e, em volume sensível à
                    # caixa, o nome do alvo não pode existir como
                    # entrada distinta da origem (hardlinks que só
                    # diferem na caixa/acento — devin qobuz PR #96).
                    # No APFS a listagem só traz a grafia guardada.
                    if not os.path.samefile(os.path.dirname(alvo), os.path.dirname(origem)):
                        continue
                    nome_alvo = os.path.basename(alvo)
                    if nome_alvo != os.path.basename(origem) and nome_alvo in os.listdir(
                        os.path.dirname(origem)
                    ):
                        continue
                    if os.path.samefile(link, item["source"]):
                        referenciada = item
                        break
                except OSError:
                    continue
        if referenciada is None or _so_muda_caixa(referenciada["source"], referenciada["destination"]):
            continue
        blocked_roots.add(referenciada["_root"])
        errors.append(
            {
                "source": link,
                "reason": "link simbólico aponta para faixa que seria "
                f"movida ({os.path.basename(referenciada['source'])}); "
                "álbum bloqueado para não quebrar o link",
            }
        )

    # Link simbólico apontando p/ vídeo que seria movido quebraria
    # (mesma proteção das faixas, devin PR #163): bloqueia só o vídeo.
    videos_planejados = {
        key(os.path.realpath(item["source"])): item for item in planned if item["tipo"] == "video"
    }
    if videos_planejados:
        for atual, dirs, arquivos in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d != JOURNAL_DIRNAME]
            for nome in arquivos:
                caminho_link = os.path.join(atual, nome)
                if not os.path.islink(caminho_link):
                    continue
                alvo_video = videos_planejados.get(key(os.path.realpath(caminho_link)))
                if alvo_video is None or alvo_video["_root"] in blocked_roots:
                    continue
                if _so_muda_caixa(alvo_video["source"], alvo_video["destination"]):
                    continue
                blocked_roots.add(alvo_video["_root"])
                errors.append(
                    {
                        "source": caminho_link,
                        "reason": "link simbólico aponta para vídeo que seria "
                        f"movido ({os.path.basename(alvo_video['source'])}); "
                        "vídeo bloqueado para não quebrar o link",
                    }
                )

    # Conflitos: dois arquivos para o mesmo destino (caixa-insensível, p/
    # Windows/APFS), destino ocupado por quem não está no plano, ou a
    # mesma origem planejada duas vezes. Bloqueia o álbum inteiro.
    by_destination: dict[str, list[dict[str, str]]] = {}
    for item in planned:
        by_destination.setdefault(key(item["destination"]).casefold(), []).append(item)
    by_source: dict[str, list[dict[str, str]]] = {}
    for item in planned:
        by_source.setdefault(key(item["source"]).casefold(), []).append(item)
    for items in by_source.values():
        if len(items) > 1:
            for item in items:
                blocked_roots.add(item["_root"])
                errors.append(
                    {
                        "source": item["source"],
                        "reason": "o mesmo arquivo acompanharia mais de uma faixa; álbum bloqueado",
                    }
                )

    # Índices de origens uma vez só (devin PR #142: reconstruir por
    # destino ocupado era quadrático em renomeação em lote), guardando
    # o álbum de cada origem para descartar as de álbuns bloqueados.
    origens_exatas: dict[str, list[str]] = {}
    origens_dobradas: dict[str, list[dict[str, str]]] = {}
    for item in planned:
        origens_exatas.setdefault(os.path.abspath(item["source"]), []).append(item["_root"])
        origens_dobradas.setdefault(key(item["source"]).casefold(), []).append(item)

    def destino_liberado(destino: str) -> bool:
        """Destino ocupado só é livre se quem ocupa sai no plano.

        A grafia dobrada não basta: em volume sensível à caixa, uma
        entrada distinta que só difere na caixa da origem planejada
        (ex.: duas letras ``01. um.lrc``/``01. Um.lrc``) ocupa o
        destino de verdade e não sai do lugar — confundir as duas
        fazia a execução abortar e reverter todos os álbuns (devin
        PR #142). Só libera se a entrada exata do destino é origem
        planejada de álbum não bloqueado, se é a mesma entrada com a
        pasta-pai em outra grafia (``alb``/``Alb`` no APFS, mesmo
        nome de arquivo), ou se a grafia do destino nem aparece na
        listagem do pai (volume que ignora caixa/acento: o destino
        resolve para a própria origem planejada, renomeação só de
        caixa).
        """
        if any(root not in blocked_roots for root in origens_exatas.get(os.path.abspath(destino), [])):
            return True
        candidatas = [
            item
            for item in origens_dobradas.get(key(destino).casefold(), [])
            if item["_root"] not in blocked_roots
        ]
        if not candidatas:
            return False
        for item in candidatas:
            if os.path.basename(item["source"]) != os.path.basename(destino):
                continue
            try:
                if os.path.samefile(os.path.dirname(item["source"]), os.path.dirname(destino)):
                    return True
            except OSError:
                continue
        try:
            nomes = os.listdir(os.path.dirname(destino))
        except OSError:
            return False
        return os.path.basename(destino) not in nomes

    # Em cascata: álbum bloqueado por conflito não libera o destino
    # que ocupa, o que pode bloquear o próximo álbum.
    while True:
        novos_bloqueios = False
        for items in by_destination.values():
            conflict = len(items) > 1 or (
                os.path.lexists(items[0]["destination"]) and not destino_liberado(items[0]["destination"])
            )
            if not conflict:
                continue
            for item in items:
                if item["_root"] in blocked_roots:
                    continue
                blocked_roots.add(item["_root"])
                novos_bloqueios = True
                reason = (
                    f"mais de um arquivo teria o destino '{item['destination']}'"
                    if len(items) > 1
                    else f"destino já existe: '{item['destination']}'"
                )
                errors.append({"source": item["source"], "reason": reason})
        if not novos_bloqueios:
            break

    safe = [
        {k: v for k, v in item.items() if not k.startswith("_")}
        for item in planned
        if item["_root"] not in blocked_roots
    ]
    avisos_limpos = [
        {k: v for k, v in aviso.items() if not k.startswith("_")}
        for aviso in avisos
        if aviso["_root"] not in blocked_roots
    ]
    for record in audit.values():
        raiz_registro = record.get("_root") or key(_album_root(record["source"]))
        if raiz_registro in blocked_roots and record["status"] != "skipped":
            record["status"] = "skipped"
            record.setdefault("reason", "a pasta do álbum foi bloqueada para evitar movimentação parcial")
    known = {key(e["source"]) for e in errors}
    for record in audit.values():
        if (
            record["status"] == "skipped"
            and not record.get("sem_erro")
            and key(record["source"]) not in known
        ):
            errors.append(
                {
                    "source": record["source"],
                    "reason": record.get("reason", "a faixa não pôde ser movida com segurança"),
                }
            )
    seriam_removidas, pastas_mantidas = _pastas_vazias_previstas(root, safe, avisos_limpos)
    return {
        "moves": safe,
        "errors": errors,
        "audit": [{k: v for k, v in record.items() if not k.startswith("_")} for record in audit.values()],
        "avisos": avisos_limpos,
        "pastas_seriam_removidas": seriam_removidas,
        "pastas_mantidas": pastas_mantidas,
    }


# ---------------------------------------------------------------- journal
def _atomic_json(path: str, data: dict[str, Any]) -> None:
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".~tmp_", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temp_path, path)
    except BaseException:
        try:
            os.remove(temp_path)
        except OSError:
            pass
        raise


def _new_run_dir(base_dir: str) -> tuple[str, str]:
    base = os.path.join(base_dir, JOURNAL_DIRNAME)
    os.makedirs(base, exist_ok=True)
    stem = time.strftime("%Y%m%d_%H%M%S")
    run_id, suffix = stem, 1
    while os.path.exists(os.path.join(base, run_id)):
        suffix += 1
        run_id = f"{stem}_{suffix}"
    run_dir = os.path.join(base, run_id)
    os.makedirs(run_dir)
    return run_id, run_dir


def _journal_file(run_dir: str) -> str:
    return os.path.join(run_dir, "journal.json")


def _save_journal(run_dir: str | None, journal: dict[str, Any]) -> None:
    if run_dir is not None:
        _atomic_json(_journal_file(run_dir), journal)


def list_runs(base_dir: str) -> list[dict[str, Any]]:
    base = os.path.join(base_dir, JOURNAL_DIRNAME)
    if not os.path.isdir(base):
        return []
    result = []
    for run_id in sorted(os.listdir(base), reverse=True):
        run_dir = os.path.join(base, run_id)
        if not os.path.isdir(run_dir):
            continue
        try:
            with open(_journal_file(run_dir), encoding="utf-8") as handle:
                data = json.load(handle)
            result.append(
                {
                    "id": run_id,
                    "root": data.get("root", "?"),
                    "moves": len(data.get("moves", [])),
                    "status": data.get("status", "?"),
                }
            )
        except (OSError, ValueError):
            logger.debug("Journal ilegível em %s", run_dir)
    return result


def _move_no_replace(source: str, destination: str) -> None:
    # lexists: symlink quebrado no destino está ocupado, nunca é trocado.
    if os.path.lexists(destination):
        raise FileExistsError(destination)
    pasta_destino = os.path.dirname(destination)
    os.makedirs(pasta_destino, exist_ok=True)
    try:
        os.rename(source, destination)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    if os.path.islink(source):
        # Link entre volumes (diário legado no undo/reversão): recria o
        # link com o mesmo alvo, válido ou quebrado, sem seguir para
        # cópia do alvo (devin PR #139). Só apaga a origem já publicado.
        os.symlink(os.readlink(source), destination)
        try:
            os.remove(source)
        except OSError:
            try:
                os.remove(destination)
            except OSError:
                logger.warning(
                    "Link publicado em %s e origem %s não removida",
                    destination,
                    source,
                )
            raise
        return
    # Outro volume (NAS/USB): copia para temporário exclusivo no volume
    # de destino e só publica o nome final com a cópia integral — falha
    # no meio (sem espaço) não deixa faixa truncada bloqueando o destino
    # (devin qobuz PR #95). Publicar é link+unlink (nunca sobrescreve);
    # onde link não existe (FAT/a-Shell), rename após reconferir o
    # destino livre.
    temporario = os.path.join(pasta_destino, f".~tidal-organize-dest-{uuid.uuid4().hex}")
    try:
        shutil.copy2(source, temporario)
        if os.path.lexists(destination):
            raise FileExistsError(destination)
        try:
            os.link(temporario, destination)
        except OSError:
            if os.path.lexists(destination):
                raise FileExistsError(destination) from None
            os.rename(temporario, destination)
            temporario = ""
    finally:
        if temporario:
            try:
                os.remove(temporario)
            except OSError:
                logger.debug(
                    "Não foi possível remover o temporário %s",
                    temporario,
                    exc_info=True,
                )
    try:
        os.remove(source)
    except OSError:
        # Publicado mas origem não saiu: desfaz a publicação para a
        # reversão não deixar cópia sem registro no destino.
        try:
            os.remove(destination)
        except OSError:
            logger.warning(
                "Cópia publicada em %s e origem %s não removida",
                destination,
                source,
            )
        raise


def _current_location(entry: dict[str, Any]) -> str | None:
    candidates = [entry.get("undo_temp")]
    if entry.get("state") == "done":
        candidates += [entry.get("destination"), entry.get("temp"), entry.get("source")]
    else:
        candidates += [entry.get("temp"), entry.get("source"), entry.get("destination")]
    for candidate in candidates:
        if candidate and os.path.lexists(candidate):
            return candidate
    return None


def _rollback_moves(run_dir: str | None, journal: dict[str, Any], *, dry_run: bool = False) -> dict[str, int]:
    moves = journal.get("moves", [])
    counts: Counter[str] = Counter()
    active: list[tuple[dict[str, Any], str]] = []
    for entry in moves:
        if entry.get("undo_state") == "undone":
            continue
        current = _current_location(entry)
        if current is None:
            counts["missing"] += 1
            continue
        if os.path.abspath(current) == os.path.abspath(entry["source"]):
            if not dry_run:
                entry["undo_state"] = "undone"
                _save_journal(run_dir, journal)
            counts["already_original"] += 1
        else:
            active.append((entry, current))

    # Origem ocupada só é conflito se quem ocupa não sai na primeira
    # fase. A comparação literal não basta: com a pasta só mudando de
    # caixa (alb/Alb no APFS), quem ocupa a origem é a outra faixa da
    # troca, grafada pelo destino — mesma entrada é mesmo nome com
    # pais equivalentes (samefile), sem confundir entradas distintas
    # que só diferem na caixa (devin PR #142). Em cascata: entrada
    # barrada por conflito não libera a origem que ocupa.
    atuais_dobrados: dict[str, list[int]] = {}
    for indice, (_entry, current) in enumerate(active):
        chave = os.path.normcase(os.path.abspath(current)).casefold()
        atuais_dobrados.setdefault(chave, []).append(indice)

    def origem_liberada(source: str, seguros: set[int]) -> bool:
        chave = os.path.normcase(os.path.abspath(source)).casefold()
        for indice in atuais_dobrados.get(chave, []):
            if indice not in seguros:
                continue
            current = active[indice][1]
            if os.path.abspath(current) == os.path.abspath(source):
                return True
            if os.path.basename(current) == os.path.basename(source):
                try:
                    if os.path.samefile(os.path.dirname(current), os.path.dirname(source)):
                        return True
                except OSError:
                    continue
                continue
            # Nome em outra caixa no mesmo pai (NTFS/APFS): mesma
            # entrada só se a grafia da origem não existe como entrada
            # distinta na listagem e os caminhos resolvem para o mesmo
            # arquivo — hardlinks distintos de caixa diferente têm as
            # duas grafias na listagem e não liberam (devin PR #142).
            try:
                if os.path.basename(source) in os.listdir(os.path.dirname(source)):
                    continue
                if os.path.samefile(current, source):
                    return True
            except OSError:
                continue
        return False

    seguros = set(range(len(active)))
    while True:
        barrados = {
            indice
            for indice, (entry, _current) in enumerate(active)
            if indice in seguros
            and os.path.lexists(entry["source"])
            and not origem_liberada(entry["source"], seguros)
        }
        if not barrados:
            break
        seguros -= barrados
        counts["conflict"] += len(barrados)
    safe = [active[indice] for indice in sorted(seguros)]
    if dry_run:
        counts["would_restore"] = len(safe)
        counts["pastas_recriadas_seriam"] = len(journal.get("pastas_removidas") or [])
        counts["pastas_destino_removidas_seriam"] = len(journal.get("pastas_criadas") or [])
        return dict(counts)

    # Primeira fase: liberar todos os caminhos originais (inclusive ciclos).
    for entry, current in safe:
        if entry.get("undo_state") != "undo_staged":
            folder = os.path.dirname(entry["source"])
            os.makedirs(folder, exist_ok=True)
            undo_temp = os.path.join(folder, f".~tidal-undo-{uuid.uuid4().hex}")
            _move_no_replace(current, undo_temp)
            entry["undo_temp"] = undo_temp
            entry["undo_state"] = "undo_staged"
            _save_journal(run_dir, journal)
    # Segunda fase: restaurar cada item à localização original.
    for entry, _current in safe:
        if entry.get("undo_state") != "undo_staged":
            continue
        staged = entry.get("undo_temp")
        source = str(entry["source"])
        if not isinstance(staged, str) or not os.path.lexists(staged):
            counts["missing"] += 1
            continue
        try:
            _move_no_replace(staged, source)
            entry["undo_state"] = "undone"
            _save_journal(run_dir, journal)
            counts["restored"] += 1
        except OSError as exc:
            logger.warning("Não foi possível restaurar %s: %s", source, exc)
            counts["errors"] += 1
    # Pastas: recria as de origem removidas e limpa as de destino criadas
    # que ficaram vazias (revalidando; raiz/symlink/com sobra ficam).
    # Journal antigo, sem os campos, não apaga pasta nenhuma.
    recriadas = 0
    for pasta in journal.get("pastas_removidas") or []:
        if not isinstance(pasta, str) or os.path.islink(pasta):
            continue
        try:
            os.makedirs(pasta, exist_ok=True)
        except OSError:
            continue
        if os.path.isdir(pasta):
            recriadas += 1
    counts["pastas_recriadas"] = recriadas
    raiz = journal.get("root")
    criadas = [p for p in (journal.get("pastas_criadas") or []) if isinstance(p, str)]
    removidas_destino, _mantidas = _remover_pastas_vazias(
        str(raiz) if isinstance(raiz, str) and raiz else os.sep,
        sorted(criadas, key=lambda p: p.count(os.sep), reverse=True),
    )
    counts["pastas_destino_removidas"] = len(removidas_destino)
    journal["status"] = "desfeita" if all(m.get("undo_state") == "undone" for m in moves) else "undo_parcial"
    _save_journal(run_dir, journal)
    return dict(counts)


def undo_run(base_dir: str, run_id: str | None = None, *, dry_run: bool = False) -> dict[str, Any] | None:
    runs = list_runs(base_dir)
    if not runs:
        return None
    selected = run_id or runs[0]["id"]
    if selected == "last":
        selected = runs[0]["id"]
    if os.path.basename(selected) != selected:
        return None
    run_dir = os.path.join(base_dir, JOURNAL_DIRNAME, selected)
    try:
        with open(_journal_file(run_dir), encoding="utf-8") as handle:
            journal = json.load(handle)
    except (OSError, ValueError):
        return None
    estados_antes = {id(entry): entry.get("undo_state") for entry in (journal.get("moves") or [])}
    counts = _rollback_moves(run_dir, journal, dry_run=dry_run)
    db_path = journal.get("db_path")
    if not dry_run and isinstance(db_path, str) and db_path:
        # Vídeo restaurado: o registro volta a apontar p/ a origem
        # (só o que apontava p/ o destino do organize, devin PR #163).
        from tidal_dl.biblioteca import db as _db

        for entry in journal.get("moves") or []:
            if entry.get("tipo") != "video" or not entry.get("video_id"):
                continue
            if entry.get("undo_state") != "undone" or estados_antes.get(id(entry)) == "undone":
                # Já desfeito numa chamada anterior: repetir o undo
                # antigo não pode invalidar registro de reorganização
                # posterior (devin PR #163).
                continue
            try:
                _db.atualizar_caminho(
                    db_path,
                    entry["video_id"],
                    "video",
                    str(entry["destination"]),
                    str(entry["source"]),
                )
            except Exception:
                logger.debug("undo: banco não atualizado p/ %s", entry.get("source"), exc_info=True)
    return {"run": selected, **counts}


# ---------------------------------------------------------------- execução
def _relative_label(root: str, path: str) -> str:
    relative = os.path.relpath(path, root)
    return "raiz da biblioteca" if relative == "." else relative


def _print_moves(
    root: str,
    moves: list[dict[str, str]],
    show_files: bool,
    *,
    avisos: list[dict[str, str]] | None = None,
    pastas_seriam_removidas: list[str] | None = None,
    pastas_mantidas: list[dict[str, Any]] | None = None,
) -> None:
    tracks = [m for m in moves if m.get("tipo") in ("faixa", "video")]
    da_faixa = [m for m in moves if m.get("tipo") == "relacionado_faixa"]
    do_video = [m for m in moves if m.get("tipo") == "relacionado_video"]
    do_album = [m for m in moves if m.get("tipo") == "relacionado_album"]
    ap = ui.apresentacao()
    blocos: list = [
        ap.resumo(
            "Prévia",
            [
                ui.LinhaResumo("Faixas envolvidas", sum(m.get("tipo") == "faixa" for m in moves)),
                ui.LinhaResumo("Vídeos envolvidos", sum(m.get("tipo") == "video" for m in moves)),
                ui.LinhaResumo("Relacionados da faixa", len(da_faixa)),
                ui.LinhaResumo("Relacionados do vídeo", len(do_video)),
                ui.LinhaResumo("Relacionados do álbum", len(do_album)),
                ui.LinhaResumo(
                    "Pastas vazias que seriam removidas",
                    len(pastas_seriam_removidas or []),
                ),
                ui.LinhaResumo("Pastas mantidas com sobra", len(pastas_mantidas or [])),
                ui.LinhaResumo("Avisos (ficam no lugar)", len(avisos or [])),
            ],
        )
    ]
    groups: dict[tuple[str, str], int] = Counter()
    for item in tracks:
        groups[
            (
                _relative_label(root, os.path.dirname(item["source"])),
                _relative_label(root, os.path.dirname(item["destination"])),
            )
        ] += 1
    itens = []
    for (source_dir, destination_dir), n in sorted(groups.items()):
        if source_dir == destination_dir:
            itens.append(
                ui.BlocoItem(
                    source_dir,
                    status="inalterado",
                    detalhes=[("Resultado", f"pasta mantida ({n} item(ns))")],
                )
            )
        else:
            itens.append(
                ui.BlocoItem(
                    source_dir,
                    status="alterado",
                    detalhes=[
                        ("Destino", destination_dir),
                        ("Itens", n),
                    ],
                )
            )
    if itens:
        blocos.append(ap.blocos_itens(itens))
    if pastas_seriam_removidas:
        blocos.append(ap.titulo_secao("Pastas vazias que seriam removidas"))
        blocos.append(ap.lista(_relative_label(root, pasta) for pasta in pastas_seriam_removidas))
    if pastas_mantidas:
        blocos.append(ap.titulo_secao("Pastas mantidas com sobra"))
        blocos.append(
            ap.blocos_itens(
                ui.BlocoItem(
                    _relative_label(root, str(item["pasta"])),
                    status="atencao",
                    detalhes=[("Motivo", str(item["motivo"]))],
                )
                for item in pastas_mantidas[:8]
            )
        )
    if avisos:
        blocos.append(ap.titulo_secao("Ficam no lugar (avisos)"))
        blocos.append(
            ap.blocos_itens(
                ui.BlocoItem(
                    os.path.relpath(aviso["source"], root),
                    status="atencao",
                    detalhes=[("Motivo", aviso["reason"])],
                )
                for aviso in avisos[:8]
            )
        )
        if len(avisos) > 8:
            blocos.append(ap.texto(f"… e mais {len(avisos) - 8} aviso(s)", recuo=3))
    if show_files:
        blocos.append(ap.titulo_secao("Detalhes por arquivo"))
        blocos.append(
            ap.lista(
                f"{os.path.relpath(item['source'], root)}  →  {os.path.relpath(item['destination'], root)}"
                for item in moves
            )
        )
    ap.emitir(*blocos)


def organize_directory(
    root: str,
    *,
    folder_format: str,
    track_format: str,
    journal_base: str,
    dry_run: bool = False,
    no_undo: bool = False,
    include_playlists: bool = False,
    show_files: bool = False,
    artists_with_comma: Any = (),
    organizar_videos: bool | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    root = os.path.abspath(os.path.expanduser(root))
    if not os.path.isdir(root):
        raise NotADirectoryError(root)
    plano = _plan_moves(
        root,
        folder_format,
        track_format,
        include_playlists=include_playlists,
        artists_with_comma=artists_with_comma,
        organizar_videos=organizar_videos,
    )
    moves: list[dict[str, str]] = plano["moves"]
    errors: list[dict[str, str]] = plano["errors"]
    audit: list[dict[str, Any]] = plano["audit"]
    track_count = sum(m.get("tipo") == "faixa" for m in moves)
    video_count = sum(m.get("tipo") == "video" for m in moves)
    sidecars_faixa = sum(m.get("tipo") == "relacionado_faixa" for m in moves)
    sidecars_video = sum(m.get("tipo") == "relacionado_video" for m in moves)
    sidecars_album = sum(m.get("tipo") == "relacionado_album" for m in moves)
    audit_faixas = [a for a in audit if a.get("tipo_item") != "video"]
    audit_videos = [a for a in audit if a.get("tipo_item") == "video"]
    unchanged = [a for a in audit if a["status"] == "unchanged"]
    skipped = [a for a in audit if a["status"] == "skipped"]
    report: dict[str, Any] = {
        "planned": len(moves),
        "tracks": track_count,
        "videos": video_count,
        "sidecars": sidecars_faixa + sidecars_video + sidecars_album,
        "sidecars_faixa": sidecars_faixa,
        "sidecars_video": sidecars_video,
        "sidecars_album": sidecars_album,
        "total_tracks": len(audit_faixas),
        "total_videos": len(audit_videos),
        "unchanged_tracks": sum(a["status"] == "unchanged" for a in audit_faixas),
        "skipped_tracks": sum(a["status"] == "skipped" for a in audit_faixas),
        "unchanged_videos": sum(a["status"] == "unchanged" for a in audit_videos),
        "skipped_videos": sum(a["status"] == "skipped" for a in audit_videos),
        "unchanged": unchanged,
        "skipped": skipped,
        "changes": moves,
        "error_details": errors,
        "errors": len(errors),
        "avisos": plano["avisos"],
        "pastas_vazias_seriam_removidas": plano["pastas_seriam_removidas"],
        "pastas_vazias_removidas": [],
        "pastas_mantidas": plano["pastas_mantidas"],
        "moved": 0,
        "run_id": None,
    }
    if dry_run:
        _print_moves(
            root,
            moves,
            show_files,
            avisos=plano["avisos"],
            pastas_seriam_removidas=plano["pastas_seriam_removidas"],
            pastas_mantidas=plano["pastas_mantidas"],
        )
        return report
    if not moves:
        return report

    ui.step(
        f"Aplicando {track_count} faixa(s), {video_count} vídeo(s) e "
        f"{report['sidecars']} arquivo(s) acompanhante(s)..."
    )
    run_id: str | None = None
    run_dir: str | None = None
    if not no_undo:
        run_id, run_dir = _new_run_dir(journal_base)
    entries = [
        {
            **item,
            "temp": os.path.join(
                os.path.dirname(item["source"]),
                f".~tidal-organize-{uuid.uuid4().hex}",
            ),
            "state": "planned",
            "undo_state": None,
            "undo_temp": None,
        }
        for item in moves
    ]
    journal = {
        "root": root,
        "db_path": db_path or "",
        "started": time.time(),
        "status": "em_andamento",
        "moves": entries,
        # Pastas criadas pelos destinos e as vazias previstas/removidas:
        # o undo recria a origem e limpa o destino vazio a partir daqui.
        "pastas_criadas": _pastas_criadas_previstas(root, moves),
        "pastas_seriam_removidas": plano["pastas_seriam_removidas"],
        "pastas_removidas": [],
        "pastas_mantidas": plano["pastas_mantidas"],
    }
    _save_journal(run_dir, journal)
    moved = 0
    banco_atualizado: list[dict[str, Any]] = []
    try:
        # Encena todas as origens em temporários antes de ocupar os destinos:
        # ciclos de renomeação ficam seguros, sem sobrescrever nada.
        for entry in entries:
            _move_no_replace(str(entry["source"]), str(entry["temp"]))
            entry["state"] = "staged"
            _save_journal(run_dir, journal)
        for entry in entries:
            _move_no_replace(str(entry["temp"]), str(entry["destination"]))
            entry["state"] = "done"
            moved += 1
            _save_journal(run_dir, journal)
        # Só as esvaziadas por esta execução, revalidando na hora: sobrou
        # qualquer coisa (desconhecido/lixo de SO incluído), fica e é dito.
        removidas, mantidas_agora = _remover_pastas_vazias(root, plano["pastas_seriam_removidas"])
        mantidas = {str(item["pasta"]): item for item in plano["pastas_mantidas"]}
        for item in mantidas_agora:
            mantidas[str(item["pasta"])] = item
        report["pastas_vazias_removidas"] = removidas
        report["pastas_mantidas"] = list(mantidas.values())
        journal["pastas_removidas"] = removidas
        journal["pastas_mantidas"] = report["pastas_mantidas"]
        journal["status"] = "concluida"
        _save_journal(run_dir, journal)
        if db_path:
            # Registro do vídeo acompanha o arquivo movido; sem isto o
            # próximo download procurava o caminho antigo e sobrescrevia
            # o MP4 já organizado (devin PR #163).
            from tidal_dl.biblioteca import db as _db

            for entry in entries:
                if entry.get("tipo") != "video" or not entry.get("video_id"):
                    continue
                try:
                    if _db.atualizar_caminho(
                        db_path,
                        entry["video_id"],
                        "video",
                        str(entry["source"]),
                        str(entry["destination"]),
                    ):
                        banco_atualizado.append(entry)
                except Exception:
                    logger.debug("organize: banco não atualizado p/ %s", entry.get("source"), exc_info=True)
    except BaseException:
        temp_journal = journal if run_dir else {**journal, "status": "interrompida"}
        for entry in entries:
            entry["undo_state"] = None
        _rollback_moves(run_dir, temp_journal)
        if db_path and banco_atualizado:
            # Arquivos restaurados: caminhos já gravados no banco
            # voltam p/ a origem (devin PR #163).
            from tidal_dl.biblioteca import db as _db

            for entry in banco_atualizado:
                try:
                    _db.atualizar_caminho(
                        db_path,
                        entry["video_id"],
                        "video",
                        str(entry["destination"]),
                        str(entry["source"]),
                    )
                except Exception:
                    logger.debug(
                        "organize interrompido: banco não revertido p/ %s",
                        entry.get("source"),
                        exc_info=True,
                    )
        raise

    if run_dir:
        base = os.path.join(journal_base, JOURNAL_DIRNAME)
        old_runs = sorted(name for name in os.listdir(base) if os.path.isdir(os.path.join(base, name)))
        for old in old_runs[: max(0, len(old_runs) - _KEEP_RUNS)]:
            shutil.rmtree(os.path.join(base, old), ignore_errors=True)
    report["moved"] = moved
    report["run_id"] = run_id
    return report


def _emit_summary(root: str, result: dict[str, Any], *, dry_run: bool) -> None:
    if dry_run:
        conclusao = "Simulação concluída; nenhum arquivo foi alterado."
        verb, companion_verb = "seriam movidas", "seriam movidos"
        pastas_rotulo = "Pastas vazias que seriam removidas"
        pastas_n = len(result.get("pastas_vazias_seriam_removidas") or [])
    else:
        conclusao = "Organização concluída."
        verb, companion_verb = "movidas", "movidos"
        pastas_rotulo = "Pastas vazias removidas"
        pastas_n = len(result.get("pastas_vazias_removidas") or [])
    avisos = result.get("avisos") or []
    mantidas = result.get("pastas_mantidas") or []
    ap = ui.apresentacao()
    linhas_resumo = [
        ui.LinhaResumo("Faixas analisadas", result["total_tracks"]),
        ui.LinhaResumo(f"Faixas {verb}", result["tracks"], tom="verde" if result["tracks"] else "cinza"),
    ]
    if result.get("total_videos") or result.get("videos"):
        verb_video = "seriam movidos" if dry_run else "movidos"
        linhas_resumo += [
            ui.LinhaResumo("Vídeos analisados", result.get("total_videos", 0)),
            ui.LinhaResumo(
                f"Vídeos {verb_video}",
                result.get("videos", 0),
                tom="verde" if result.get("videos") else "cinza",
            ),
            ui.LinhaResumo(f"Relacionados do vídeo {companion_verb}", result.get("sidecars_video", 0)),
        ]
    linhas_resumo += [
        ui.LinhaResumo(f"Relacionados da faixa {companion_verb}", result.get("sidecars_faixa", 0)),
        ui.LinhaResumo(f"Relacionados do álbum {companion_verb}", result.get("sidecars_album", 0)),
        ui.LinhaResumo(pastas_rotulo, pastas_n, tom="verde" if pastas_n else "cinza"),
        ui.LinhaResumo(
            "Pastas mantidas com sobra",
            len(mantidas),
            tom="amarelo" if mantidas else "cinza",
        ),
        ui.LinhaResumo("Avisos (ficam no lugar)", len(avisos), tom="amarelo" if avisos else "cinza"),
        ui.LinhaResumo("Faixas sem alterações", result["unchanged_tracks"], tom="cinza"),
        ui.LinhaResumo(
            "Faixas puladas",
            result["skipped_tracks"],
            tom="amarelo" if result["skipped_tracks"] else "cinza",
        ),
    ]
    if result.get("total_videos") or result.get("videos"):
        linhas_resumo += [
            ui.LinhaResumo("Vídeos sem alterações", result.get("unchanged_videos", 0), tom="cinza"),
            ui.LinhaResumo(
                "Vídeos pulados",
                result.get("skipped_videos", 0),
                tom="amarelo" if result.get("skipped_videos") else "cinza",
            ),
        ]
    linhas_resumo.append(
        ui.LinhaResumo(
            "Ocorrências de erro/conflito",
            result["errors"],
            tom="vermelho" if result["errors"] else "cinza",
        )
    )
    blocos: list = [
        ap.resumo(
            "Resumo da organização",
            linhas_resumo,
            conclusao=conclusao,
            status_conclusao="erro" if result["errors"] else "alterado",
        )
    ]
    if mantidas:
        blocos.append(ap.titulo_secao("Pastas mantidas com sobra"))
        blocos.append(
            ap.blocos_itens(
                ui.BlocoItem(
                    _relative_label(root, str(item["pasta"])),
                    status="atencao",
                    detalhes=[("Motivo", str(item["motivo"]))],
                )
                for item in mantidas[:8]
            )
        )
        if len(mantidas) > 8:
            blocos.append(ap.texto(f"… e mais {len(mantidas) - 8} pasta(s) mantida(s)", recuo=3))
    if avisos:
        blocos.append(ap.titulo_secao("Ficam no lugar (avisos)"))
        blocos.append(
            ap.blocos_itens(
                ui.BlocoItem(
                    os.path.relpath(aviso["source"], root),
                    status="atencao",
                    detalhes=[("Motivo", aviso["reason"])],
                )
                for aviso in avisos[:8]
            )
        )
        if len(avisos) > 8:
            blocos.append(ap.texto(f"… e mais {len(avisos) - 8} aviso(s)", recuo=3))
    if result["error_details"]:
        blocos.append(ap.titulo_secao("Pulados / conflitos"))
        blocos.append(
            ap.blocos_itens(
                ui.BlocoItem(
                    os.path.basename(error["source"]),
                    status="atencao",
                    detalhes=[("Motivo", error["reason"])],
                )
                for error in result["error_details"][:8]
            )
        )
        if len(result["error_details"]) > 8:
            blocos.append(
                ap.texto(
                    f"… e mais {len(result['error_details']) - 8} ocorrência(s)",
                    recuo=3,
                )
            )
    ap.emitir(*blocos)


async def cmd_organize(
    arguments: Any,
    *,
    directory: str,
    journal_base: str,
    folder_format: str,
    track_format: str,
    artists_with_comma: Any = (),
    video_directory: str | None = None,
    db_path: str | None = None,
) -> int:
    if getattr(arguments, "undo_list", False):
        runs = await executores.rodar("scan", list_runs, journal_base)
        ap = ui.apresentacao()
        if not runs:
            ap.emitir(
                ap.conclusao(
                    "Nenhuma execução do organize guardada para desfazer.",
                    status="atencao",
                )
            )
            return 0
        ap.emitir(
            ap.painel(
                "ORGANIZE --UNDO-LIST",
                pares=[("Execuções guardadas", len(runs))],
                linhas=[
                    f"{run['id']}  {run['moves']} movimentação(ões)  status={run['status']}" for run in runs
                ],
            ),
            ap.comando_sugerido("tidal-dl organize --undo <id>", rotulo="Para desfazer uma"),
        )
        return 0

    if getattr(arguments, "undo", None):
        dry_run = bool(getattr(arguments, "dry_run", False))
        result = await executores.rodar_concluindo(
            "escrita", undo_run, journal_base, arguments.undo, dry_run=dry_run
        )
        if result is None:
            ui.error("Nada p/ desfazer no organize. Veja --undo-list.")
            return 1
        ap = ui.apresentacao()
        ap.emitir(
            ap.resumo(
                "Resumo",
                [
                    ui.LinhaResumo("Execução", result["run"]),
                    ui.LinhaResumo("Restaurados", result.get("restored", 0), tom="verde"),
                    ui.LinhaResumo("Seriam restaurados", result.get("would_restore", 0)),
                    ui.LinhaResumo(
                        "Pastas de origem recriadas",
                        result.get("pastas_recriadas", result.get("pastas_recriadas_seriam", 0)),
                    ),
                    ui.LinhaResumo(
                        "Pastas de destino vazias removidas",
                        result.get(
                            "pastas_destino_removidas",
                            result.get("pastas_destino_removidas_seriam", 0),
                        ),
                    ),
                    ui.LinhaResumo(
                        "Conflitos",
                        result.get("conflict", 0),
                        tom="amarelo" if result.get("conflict") else "cinza",
                    ),
                    ui.LinhaResumo(
                        "Ausentes",
                        result.get("missing", 0),
                        tom="amarelo" if result.get("missing") else "cinza",
                    ),
                    ui.LinhaResumo(
                        "Erros", result.get("errors", 0), tom="vermelho" if result.get("errors") else "cinza"
                    ),
                ],
                conclusao="Desfazer concluído.",
                status_conclusao=("erro" if result.get("conflict") or result.get("errors") else "alterado"),
            )
        )
        return 1 if result.get("conflict", 0) or result.get("errors", 0) else 0

    target = getattr(arguments, "DIR", None) or directory
    target_abs = os.path.abspath(os.path.expanduser(target))
    # Sem pasta explícita, o organize também arruma a raiz de vídeos
    # do config (vídeo direto antigo solto -> Albums/Artists), numa
    # segunda passada com journal próprio. Pasta explícita manda só
    # nela; se ela é a própria raiz de vídeos, vídeos entram na mesma
    # passada. video_directory == directory vira <directory>/Videos,
    # igual ao download.
    video_root: str | None = None
    if video_directory:
        video_root = os.path.abspath(os.path.expanduser(video_directory))
        directory_abs = os.path.abspath(os.path.expanduser(directory))
        if os.path.normcase(video_root) == os.path.normcase(directory_abs):
            video_root = os.path.join(directory_abs, "Videos")
    target_e_video = bool(video_root and os.path.normcase(target_abs) == os.path.normcase(video_root))
    video_root_existe = await executores.rodar("scan", os.path.isdir, video_root) if video_root else False
    segunda_raiz = (
        video_root
        if (video_root and not getattr(arguments, "DIR", None) and not target_e_video and video_root_existe)
        else None
    )
    ap = ui.apresentacao()
    pares_cabecalho: list = [
        ("Pasta", target_abs),
    ]
    if segunda_raiz:
        pares_cabecalho.append(("Pasta de vídeos", segunda_raiz))
    if getattr(arguments, "dry_run", False):
        pares_cabecalho.append(
            ui.Par(
                "SIMULAÇÃO",
                "nenhum arquivo será alterado (--dry-run)",
                tom_rotulo="amarelo",
            )
        )
    pares_cabecalho += [
        ("Formato de pasta", folder_format),
        ("Formato de faixa", track_format),
    ]
    ap.emitir(ap.painel("ORGANIZE", pares=pares_cabecalho))
    dry_run = bool(getattr(arguments, "dry_run", False))
    raizes: list[tuple[str, bool | None]] = [(target, True if target_e_video else None)]
    if segunda_raiz:
        raizes.append((segunda_raiz, True))
    if segunda_raiz and not await executores.rodar("scan", os.path.isdir, target_abs):
        # Biblioteca só de vídeos: raiz de áudio ainda não criada não
        # impede arrumar a de vídeos (devin PR #163). Pasta explícita
        # inválida continua erro (segunda_raiz só existe sem DIR).
        ui.warn(f"Pasta de músicas ainda não existe ({target_abs}); organizando só os vídeos.")
        raizes = [(segunda_raiz, True)]
    erros_total = 0
    for raiz, organizar_videos in raizes:
        try:
            result = await executores.rodar_concluindo(
                "escrita",
                organize_directory,
                raiz,
                folder_format=folder_format,
                track_format=track_format,
                journal_base=journal_base,
                dry_run=dry_run,
                no_undo=bool(getattr(arguments, "no_undo", False)),
                include_playlists=bool(getattr(arguments, "include_playlists", False)),
                show_files=bool(getattr(arguments, "show_files", False)),
                artists_with_comma=artists_with_comma,
                organizar_videos=organizar_videos,
                db_path=db_path,
            )
        except (OSError, ValueError) as exc:
            if isinstance(exc, (FileNotFoundError, NotADirectoryError)):
                ui.error("Pasta da biblioteca inacessível: confira 'directory' ou informe uma.")
            else:
                ui.error(f"Não foi possível organizar a biblioteca: {exc}")
            return 1
        _emit_summary(os.path.abspath(os.path.expanduser(raiz)), result, dry_run=dry_run)
        if not dry_run and result.get("run_id"):
            ap.emitir(
                ap.comando_sugerido(
                    f"tidal-dl organize --undo {result['run_id']}",
                    rotulo="Para desfazer",
                )
            )
        erros_total += int(result["errors"] or 0)
    return 1 if erros_total else 0
