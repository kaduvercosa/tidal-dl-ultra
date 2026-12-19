from __future__ import annotations

import asyncio
import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from tidal_dl import cli
from tidal_dl.commands import build_parser
from tidal_dl.models import Artist, Playlist, Track
from tidal_dl.playlist_import import parse_playlist_file
from tidal_dl.playlist_manifest import export_tidal_playlist
from tidal_dl.settings import TidalDLSettings


def run(coro):
    return asyncio.run(coro)


class ApiFalsa:
    def __init__(self, tracks):
        self.tracks = tracks
        self.playlist_calls = []
        self.track_calls = []

    async def get_playlist(self, uuid):
        self.playlist_calls.append(uuid)
        return Playlist(uuid=uuid, title="Mix do TIDAL")

    async def get_playlist_tracks(self, uuid):
        self.track_calls.append(uuid)
        return self.tracks


def faixa(tid=1, *, title="Creep", isrc="GBAYE0000267", album="Pablo Honey"):
    return Track(
        id=tid,
        title=title,
        artist=Artist(1, "Radiohead"),
        artists=[Artist(1, "Radiohead", "MAIN")],
        album_title=album,
        isrc=isrc,
    )


def test_exporta_manifesto_compativel_com_o_importador(tmp_path):
    api = ApiFalsa([faixa(), faixa(2, title="Anyone Can Play Guitar", isrc="")])
    output = tmp_path / "transfer" / "mix.ultra.json"

    payload = run(
        export_tidal_playlist(
            api,
            "https://tidal.com/browse/playlist/abc-123",
            str(output),
        )
    )

    assert api.playlist_calls == ["abc-123"]
    assert api.track_calls == ["abc-123"]
    assert payload == {
        "format": "ultra-playlist",
        "version": 1,
        "service": "tidal",
        "name": "Mix do TIDAL",
        "tracks": [
            {
                "title": "Creep",
                "artist": "Radiohead",
                "isrc": "GBAYE0000267",
                "album": "Pablo Honey",
            },
            {
                "title": "Anyone Can Play Guitar",
                "artist": "Radiohead",
                "album": "Pablo Honey",
            },
        ],
    }
    assert json.loads(output.read_text(encoding="utf-8")) == payload
    assert parse_playlist_file(str(output)) == [
        {
            "artist": "Radiohead",
            "title": "Creep",
            "isrc": "GBAYE0000267",
        },
        {
            "artist": "Radiohead",
            "title": "Anyone Can Play Guitar",
        },
    ]
    if os.name == "posix":
        assert output.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    ("source", "output", "message"),
    [
        ("https://tidal.com/browse/album/123", "mix.json", "não é uma playlist"),
        ("https://example.com/playlist/abc", "mix.json", "URL TIDAL inválida"),
        ("https://tidal.com/browse/playlist/abc", " ", "caminho do manifesto"),
    ],
)
def test_export_rejeita_entrada_invalida(source, output, message):
    api = ApiFalsa([])

    with pytest.raises(ValueError, match=message):
        run(export_tidal_playlist(api, source, output))

    assert api.playlist_calls == []
    assert api.track_calls == []


def test_export_rejeita_playlist_sem_faixas_com_metadados(tmp_path):
    api = ApiFalsa([SimpleNamespace(full_title="", title="", artist_names="", isrc="", album_title="")])

    with pytest.raises(ValueError, match="vazia ou não expôs metadados"):
        run(
            export_tidal_playlist(
                api,
                "https://tidal.com/browse/playlist/abc-123",
                str(tmp_path / "mix.json"),
            )
        )

    assert not (tmp_path / "mix.json").exists()


def test_export_nao_substitui_arquivo_sem_force_e_force_substitui(tmp_path):
    api = ApiFalsa([faixa()])
    output = tmp_path / "mix.json"
    output.write_text("preservar", encoding="utf-8")

    with pytest.raises(ValueError, match="Use --force"):
        run(
            export_tidal_playlist(
                api,
                "https://tidal.com/browse/playlist/abc-123",
                str(output),
            )
        )
    assert output.read_text(encoding="utf-8") == "preservar"

    payload = run(
        export_tidal_playlist(
            api,
            "https://tidal.com/browse/playlist/abc-123",
            str(output),
            force=True,
        )
    )
    assert json.loads(output.read_text(encoding="utf-8")) == payload
    assert not list(tmp_path.glob(".ultra-playlist-*"))


def test_parser_registra_export_playlist():
    args = build_parser().parse_args(
        [
            "export-playlist",
            "https://tidal.com/browse/playlist/abc-123",
            "--output",
            "mix.json",
            "--force",
        ]
    )

    assert args.command == "export-playlist"
    assert args.URL.endswith("abc-123")
    assert args.output == "mix.json"
    assert args.force is True


def test_cli_export_playlist_encaminha_api_e_opcoes(monkeypatch, tmp_path):
    output = str(tmp_path / "mix.json")
    payload = {"name": "Mix", "tracks": [{"title": "Creep"}]}
    exportar = AsyncMock(return_value=payload)
    api = object()

    class TidalFalso:
        def __init__(self, settings, paths=None):
            self.api = api

        async def initialize(self):
            return self

        async def aclose(self):
            return None

    monkeypatch.setattr(cli, "TidalDL", TidalFalso)
    monkeypatch.setattr(cli, "clean_leftovers", lambda *_args: None)
    monkeypatch.setattr("tidal_dl._partida.fase", lambda *_args: None)
    monkeypatch.setattr("tidal_dl.playlist_manifest.export_tidal_playlist", exportar)

    code = run(
        cli.run_online(
            "export-playlist",
            SimpleNamespace(
                URL="https://tidal.com/browse/playlist/abc-123",
                output=output,
                force=True,
            ),
            TidalDLSettings(),
            {},
        )
    )

    assert code == 0
    exportar.assert_awaited_once_with(
        api,
        "https://tidal.com/browse/playlist/abc-123",
        output,
        force=True,
    )
