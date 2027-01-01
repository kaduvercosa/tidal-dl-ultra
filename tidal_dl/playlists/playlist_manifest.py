"""Exporta playlists TIDAL para o formato portátil Ultra Playlist."""

from __future__ import annotations

import json
import os
import tempfile
from typing import Any

from tidal_dl.auxiliares import executores
from tidal_dl.auxiliares.marcador_explicito import sem_marcadores, titulo_exibicao_de
from tidal_dl.auxiliares.utils import parse_url

FORMAT = "ultra-playlist"
VERSION = 1


def _track_entry(track: Any) -> dict[str, str]:
    title = titulo_exibicao_de(track).strip()
    if not title:
        return {}
    entry = {
        "title": title,
        "artist": str(getattr(track, "artist_names", "") or "").strip(),
    }
    isrc = str(getattr(track, "isrc", "") or "").strip().upper()
    if isrc:
        entry["isrc"] = isrc
    album = sem_marcadores(getattr(track, "album_title", ""))
    if album:
        entry["album"] = album
    return entry


def _write_manifest(path: str, payload: dict[str, Any], *, force: bool) -> None:
    path = os.path.abspath(os.path.expanduser(path))
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    encoded = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    if not force:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as output:
                output.write(encoded)
                output.flush()
                os.fsync(output.fileno())
        except BaseException:
            try:
                os.unlink(path)
            except OSError:
                pass
            raise
        return

    descriptor, temporary = tempfile.mkstemp(prefix=".ultra-playlist-", dir=parent)
    try:
        if os.name == "posix":
            os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as output:
            output.write(encoded)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


async def export_tidal_playlist(
    api: Any,
    source: str,
    output_path: str,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Lê uma playlist TIDAL e salva somente metadados, sem baixar áudio."""
    if not output_path or not str(output_path).strip():
        raise ValueError("Informe o caminho do manifesto de saída.")

    parsed = parse_url(source)
    if not parsed:
        raise ValueError("URL TIDAL inválida; informe um link de playlist.")
    if parsed[0] != "playlist":
        raise ValueError("A URL informada não é uma playlist TIDAL.")

    playlist = await api.get_playlist(parsed[1])
    tracks = await api.get_playlist_tracks(parsed[1])
    entries = [entry for track in tracks if (entry := _track_entry(track))]
    if not entries:
        raise ValueError("A playlist TIDAL está vazia ou não expôs metadados.")

    payload = {
        "format": FORMAT,
        "version": VERSION,
        "service": "tidal",
        "name": str(getattr(playlist, "title", "") or "Playlist do TIDAL"),
        "tracks": entries,
    }
    try:
        await executores.rodar_concluindo("escrita", _write_manifest, output_path, payload, force=force)
    except FileExistsError:
        raise ValueError(f"O arquivo já existe: {output_path}. Use --force para substituí-lo.") from None
    return payload
