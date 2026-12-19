"""Parser de playlists exportadas de qualquer plataforma.

Mesmo módulo do qobuz-dl-ultra (``playlist_import.py``), adaptado só nos
nomes: converte arquivos de playlist exportados (TXT, CSV, JSON) numa
lista normalizada de ``{"artist": str, "title": str}`` para o matching
no Tidal (``TidalAPI.get_track_ids_from_list``).

Formatos suportados:
  TXT  -- uma entrada por linha: "Artista - Título" ou "Artista: Título"
         Linhas começando com # são comentários e ignoradas.
  CSV  -- qualquer export com colunas "artist"+"title" (Exportify,
         Soundiiz, TuneMyMusic, etc). Detecta o separador (,  ;  \\t).
  JSON -- Spotify export, exportify.net, ou qualquer JSON com os campos
         [{artist, title}] ou [{trackName, artistName}] ou
         [{track: {name, artists: [{name}]}}], além de ListenBrainz
         (playlist JSPF e histórico de escutas) e Last.fm.

Uso:
    from tidal_dl.playlist_import import parse_playlist_file
    tracks = parse_playlist_file("/path/to/playlist.csv")
    # → [{"artist": "Radiohead", "title": "Creep"}, ...]
"""

from __future__ import annotations

import csv
import json
import os
import re
from typing import Any, Optional


def parse_playlist_file(path: str) -> list[dict[str, str]]:
    """Detecta o formato do arquivo e retorna dicts normalizados.

    Entradas sem título válido são descartadas silenciosamente.

    Raises:
        FileNotFoundError: se o arquivo não existir.
        ValueError: se o formato não for reconhecido ou estiver vazio.
    """
    path = os.path.expanduser(path)
    if not os.path.exists(path):
        raise FileNotFoundError(f"Arquivo não encontrado: {path}")

    ext = os.path.splitext(path)[1].lower()
    if ext == ".json":
        return _parse_json(path)
    if ext == ".csv":
        return _parse_csv(path)
    if ext in (".txt", ".text", ""):
        return _parse_txt(path)
    # Extensão desconhecida: tenta detectar pelo conteúdo.
    with open(path, encoding="utf-8", errors="ignore") as f:
        head = f.read(512)
    if head.lstrip().startswith(("{", "[")):
        return _parse_json(path)
    if "," in head or "\t" in head or ";" in head:
        return _parse_csv(path)
    return _parse_txt(path)


# ─── Parsers por formato ─────────────────────────────────────────────────────


def _parse_txt(path: str) -> list[dict[str, str]]:
    """TXT: "Artista - Título" (ou ":", "|", "–") por linha; ``#`` comenta.

    Linha sem separador vira título sem artista (matching só por título).
    """
    results = []
    with open(path, encoding="utf-8", errors="ignore") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            artist, title = _split_artist_title(line)
            if title:
                results.append({"artist": artist, "title": title})
    if not results:
        raise ValueError(f"Nenhuma entrada válida encontrada em {path}")
    return results


def _parse_csv(path: str) -> list[dict[str, str]]:
    """CSV: detecta separador (, ; \\t) e mapeia as colunas.

    Colunas reconhecidas (case-insensitive): artist/artists/artist name/
    performer/track artist e title/track/track name/song/name.
    Compatível com Exportify, Soundiiz, TuneMyMusic, Last.fm e Apple
    Music/iTunes.
    """
    with open(path, encoding="utf-8", errors="ignore") as f:
        sample = f.read(4096)
    sep = ","
    for candidate in ["\t", ";", ","]:
        if sample.count(candidate) > sample.count(sep):
            sep = candidate

    results = []
    with open(path, encoding="utf-8", errors="ignore", newline="") as f:
        reader = csv.DictReader(f, delimiter=sep)
        if not reader.fieldnames:
            raise ValueError(f"CSV sem cabeçalho: {path}")
        headers_lower = {h.lower().strip(): h for h in reader.fieldnames if h}
        artist_col = _find_col(
            headers_lower,
            [
                "artist",
                "artists",
                "artist name",
                "artist name(s)",
                "artist_name",
                "performer",
                "track artist",
                "trackartist",
            ],
        )
        title_col = _find_col(
            headers_lower,
            ["title", "track", "track name", "track_name", "song", "song name", "song_name", "name"],
        )
        if not title_col:
            raise ValueError(
                f"CSV sem coluna de título reconhecida. Colunas encontradas: {list(headers_lower.keys())}"
            )
        for row in reader:
            title = (row.get(title_col) or "").strip()
            artist = (row.get(artist_col) or "").strip() if artist_col else ""
            if "," in artist:  # Exportify junta artistas com vírgula: fica o 1º
                artist = artist.split(",")[0].strip()
            if title:
                results.append({"artist": artist, "title": title})
    if not results:
        raise ValueError(f"Nenhuma entrada válida encontrada em {path}")
    return results


def _parse_json(path: str) -> list[dict[str, str]]:
    """JSON: reconhece os formatos de export mais comuns.

    1. Exportify: [{"Track Name": "...", "Artist Name(s)": "..."}]
    2. Spotify API: {"items": [{"track": {"name": ..., "artists": [...]}}]}
    3. Genérico: [{"title": "...", "artist": "..."}] (e variantes)
    4. Last.fm: {"track": [{"name": "...", "artist": {"name": "..."}}]}
    5. ListenBrainz JSPF: {"playlist": {"track": [{"title", "creator"}]}}
    6. ListenBrainz listens: [{"track_metadata": {...}}] ou
       {"payload": {"listens": [...]}} -- repetições somem, a ordem da
       primeira escuta fica.
    """
    with open(path, encoding="utf-8", errors="ignore") as f:
        try:
            data = json.load(f)
        except ValueError as exc:
            raise ValueError(f"JSON inválido em {path}: {exc}") from None

    results: list[dict[str, str]] = []
    vistos_listens: set[tuple[str, str]] = set()
    for item in _json_para_lista(data):
        if not isinstance(item, dict):
            continue
        artist, title, eh_listen = _artista_titulo_do_item(item)
        if eh_listen and _listen_repetida(artist, title, vistos_listens):
            continue
        title, artist = str(title).strip(), str(artist).strip()
        if title:
            track = {"artist": artist, "title": title}
            isrc = _isrc_do_item(item)
            if isrc:
                track["isrc"] = isrc
            results.append(track)
    if not results:
        raise ValueError(f"Nenhuma entrada válida encontrada em {path}")
    return results


def _json_para_lista(data: Any) -> list:
    """Reduz qualquer um dos formatos de JSON à lista de itens (faixas)."""
    if isinstance(data, dict):
        if data.get("format") == "ultra-playlist":
            if data.get("version") != 1:
                raise ValueError("Versão do manifesto Ultra Playlist não suportada")
            data = data.get("tracks") or []
        elif isinstance(data.get("playlist"), dict):  # ListenBrainz JSPF
            data = data["playlist"].get("track") or []
        elif isinstance(data.get("payload"), dict) and "listens" in data["payload"]:
            data = data["payload"]["listens"] or []
        elif "items" in data:  # Spotify API
            data = data["items"]
        elif "track" in data:  # Last.fm
            data = data["track"]
        else:
            data = [data]
    if not isinstance(data, list):
        raise ValueError("JSON não contém uma lista de faixas reconhecível")
    return data


def _isrc_do_item(item: dict) -> str:
    """Lê ISRC de manifestos Ultra e de exports que já o incluem."""
    raw = item.get("isrc") or item.get("ISRC")
    track = item.get("track")
    if not raw and isinstance(track, dict):
        external_ids = track.get("external_ids")
        if isinstance(external_ids, dict):
            raw = external_ids.get("isrc")
    return str(raw or "").strip().upper()


def _artista_titulo_do_item(item: dict) -> tuple[Any, Any, bool]:
    """``(artista, título, é_listen)`` conforme o formato do item.

    A ordem dos testes importa: um item do Spotify também tem "name", e
    um do Last.fm também cairia no formato genérico.
    """
    if isinstance(item.get("track"), dict):
        return (*_item_spotify(item), False)
    if isinstance(item.get("track_metadata"), dict):
        return (*_item_listenbrainz(item), True)
    if "Track Name" in item or "Artist Name(s)" in item:
        return (*_item_exportify(item), False)
    if "name" in item and "artist" in item:
        return (*_item_lastfm(item), False)
    return (*_item_generico(item), False)


def _item_spotify(item: dict) -> tuple[Any, Any]:
    t = item["track"]
    arts = t.get("artists", [])
    artist = arts[0].get("name", "") if arts and isinstance(arts[0], dict) else ""
    return artist, t.get("name", "")


def _item_listenbrainz(item: dict) -> tuple[str, str]:
    meta = item["track_metadata"]
    return str(meta.get("artist_name") or ""), str(meta.get("track_name") or "")


def _item_exportify(item: dict) -> tuple[Any, Any]:
    artist = item.get("Artist Name(s)", "")
    if isinstance(artist, str) and "," in artist:
        artist = artist.split(",")[0].strip()
    return artist, item.get("Track Name", "")


def _item_lastfm(item: dict) -> tuple[Any, Any]:
    art = item.get("artist", {})
    artist = art.get("name", "") if isinstance(art, dict) else str(art)
    return artist, item.get("name", "")


def _item_generico(item: dict) -> tuple[str, str]:
    """{"title"/"name", "artist"/"artists"/"creator"} (creator = JSPF)."""
    title = str(item.get("title") or item.get("name") or "")
    raw_artist = item.get("artist") or item.get("artists") or item.get("creator") or ""
    if isinstance(raw_artist, list):
        artist = str(raw_artist[0]) if raw_artist else ""
    else:
        artist = str(raw_artist)
    return artist, title


def _listen_repetida(artist: Any, title: Any, vistos: set[tuple[str, str]]) -> bool:
    chave = (str(artist).strip().lower(), str(title).strip().lower())
    if chave in vistos:
        return True
    vistos.add(chave)
    return False


# ─── Helpers ─────────────────────────────────────────────────────────────────

_SEP_RE = re.compile(r"\s*(?:\s–\s|\s-\s|:\s|\s\|\s)\s*", re.UNICODE)


def _split_artist_title(line: str) -> tuple[str, str]:
    """Divide "Artista - Título"; sem separador, ("", linha)."""
    parts = _SEP_RE.split(line, maxsplit=1)
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip()
    return "", line.strip()


def _find_col(headers_lower: dict, candidates: list) -> Optional[str]:
    for c in candidates:
        if c in headers_lower:
            return headers_lower[c]
    return None
