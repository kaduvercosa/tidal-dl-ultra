"""Testes da camada de terminal (scan / library / sync-favorites)."""

import asyncio
import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
from tidal_dl.library_db import LibraryDB
from tidal_dl.models import Page

from tidal_dl import library_cmd as lc
from tidal_dl import library_scan as ls
from tidal_dl import sentinel as sn


@pytest.fixture(autouse=True)
def sem_mutagen(monkeypatch):
    monkeypatch.setattr("ultra_core.biblioteca.scan._read_tags", lambda p, chaves=(): {})


@pytest.fixture
def lib(tmp_path):
    return LibraryDB(tmp_path / "l.db")


def _args(**kw):
    base = dict(
        DIR=None,
        dry_run=False,
        no_sentinel=False,
        no_adopt=False,
        no_review=True,
        rescan=False,
        max_depth=4,
        fuzzy_threshold=0.85,
        json=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _pasta(root, rel, n=1):
    p = root / rel
    p.mkdir(parents=True)
    for i in range(n):
        (p / f"{i}.flac").write_bytes(b"x")
    return p


def test_scan_marca_e_escreve_json(tmp_path, lib):
    lib.upsert_album("tidal", "1", "B", "A")
    _pasta(tmp_path / "m", "A - B")
    _pasta(tmp_path / "m", "Sem - Match")
    out = tmp_path / "r.json"
    rc = asyncio.run(lc.cmd_scan(_args(DIR=str(tmp_path / "m"), json=str(out)), directory="x", lib=lib))
    assert rc == 0 and out.exists()
    assert lib.get_album_by_source_id("tidal", "1")["download_status"] == "complete"


def test_scan_registra_no_banco_de_dedup(tmp_path, lib):
    from tidal_dl import db

    lib.upsert_album("tidal", "1", "B", "A")
    pasta = _pasta(tmp_path / "m", "A - B")
    dbp = str(tmp_path / "t.db")
    asyncio.run(
        lc.cmd_scan(_args(DIR=str(tmp_path / "m")), directory="x", quality=3, downloads_db=dbp, lib=lib)
    )
    rec = db.get_record(dbp, 1, "album")
    assert rec["saved_path"] == str(pasta) and rec["quality"] == 3


def test_scan_pasta_inexistente(tmp_path, lib):
    assert asyncio.run(lc.cmd_scan(_args(DIR=str(tmp_path / "nada")), directory="x", lib=lib)) == 1


def test_library_acoes(tmp_path, lib, capsys):
    a = lib.upsert_album("tidal", "1", "B", "A")
    lib.update_status(a, "downloading")

    def ns(**kw):
        return SimpleNamespace(TARGET=None, limit=None, fix=False, dry_run=False, **kw)

    for action in ("status", "missing", "history", "reset-stuck"):
        assert asyncio.run(lc.cmd_library(ns(action=action), directory=str(tmp_path), lib=lib)) == 0
    assert lib.get_album(a)["download_status"] == "not_downloaded"


def test_library_unmark_e_reconcile(tmp_path, lib):
    a = lib.upsert_album("tidal", "1", "B", "A")
    pasta = _pasta(tmp_path, "A - B")
    ls.mark_album_downloaded(lib, a, folder=pasta)

    def ns(**kw):
        return SimpleNamespace(limit=None, fix=False, dry_run=False, **kw)

    assert asyncio.run(lc.cmd_library(ns(action="unmark", TARGET="1"), directory="x", lib=lib)) == 0
    assert not sn.has_sentinel(pasta)
    assert asyncio.run(lc.cmd_library(ns(action="unmark", TARGET="999"), directory="x", lib=lib)) == 1
    assert (
        asyncio.run(lc.cmd_library(ns(action="reconcile", TARGET=str(tmp_path)), directory="x", lib=lib)) == 0
    )


def test_library_review_json_e_somente_leitura(tmp_path, monkeypatch, capsys):
    from tidal_dl import library_cleanup, library_report

    music = tmp_path / "01.flac"
    original = b"audio must stay untouched"
    music.write_bytes(original)
    monkeypatch.setattr(
        library_report,
        "scan_directory",
        lambda root, *_a, **_k: [
            {
                "path": str(music),
                "folder": str(tmp_path),
                "file": music.name,
                "artist": "Artista",
                "album": "Álbum",
                "title": "Faixa",
                "cover": None,
                "track_id": "",
                "album_id": "",
                "issues": ["no_lyrics"],
            }
        ],
    )
    monkeypatch.setattr(library_cleanup, "temporarios_abandonados", lambda *a, **k: [])
    monkeypatch.setattr(library_cleanup, "pastas_vazias", lambda *a, **k: [])
    monkeypatch.setattr(lc, "library_db_path", lambda: str(tmp_path / "library.db"))
    report = tmp_path / "review.html"
    args = SimpleNamespace(
        action="review",
        TARGET=str(tmp_path),
        json=True,
        report=str(report),
        duplicates=False,
        catalog=True,
    )

    assert asyncio.run(lc.cmd_library(args, directory=str(tmp_path))) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["problemas"] == {"no_lyrics": 1}
    assert result["pastas_vazias"] == []
    assert result["relatorio"] == str(report)
    assert result["catalogo"] == {"status": "catalogo_local_ausente"}
    assert "Temporários antigos" in report.read_text(encoding="utf-8")
    assert music.read_bytes() == original
    assert not (tmp_path / "library.db").exists()


def test_catalogo_de_review_abre_sqlite_em_modo_so_leitura(tmp_path):
    database = tmp_path / "biblioteca local.db"
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("CREATE TABLE albums (source TEXT, artist TEXT, title TEXT)")
        connection.execute("INSERT INTO albums VALUES ('tidal', 'Artista', 'Álbum')")
    original = database.read_bytes()

    rows = lc._ReadOnlyLibraryIndex(str(database)).get_all_albums_for_index()

    assert rows == [{"source": "tidal", "artist": "Artista", "title": "Álbum"}]
    assert database.read_bytes() == original
    assert not (tmp_path / "biblioteca local.db-wal").exists()
    assert not (tmp_path / "biblioteca local.db-shm").exists()


def test_library_review_compara_catalogo_sem_aplicar(tmp_path, monkeypatch, capsys):
    from tidal_dl import library_cleanup, library_report

    audio = tmp_path / "01.flac"
    audio.write_bytes(b"fixture")
    database = tmp_path / "library.db"
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("CREATE TABLE albums (source TEXT, artist TEXT, title TEXT)")
    original = database.read_bytes()
    monkeypatch.setattr(
        library_report,
        "scan_directory",
        lambda *_a, **_k: [
            {
                "path": str(audio),
                "folder": str(tmp_path),
                "file": audio.name,
                "artist": "Artista",
                "album": "Álbum",
                "title": "Faixa",
                "cover": None,
                "track_id": "",
                "album_id": "",
                "issues": [],
            }
        ],
    )
    monkeypatch.setattr(library_cleanup, "temporarios_abandonados", lambda *a, **k: [])
    monkeypatch.setattr(library_cleanup, "pastas_vazias", lambda *a, **k: [])
    monkeypatch.setattr(lc, "library_db_path", lambda: str(database))
    captured = {}

    async def fake_scan(catalog, root, **kwargs):
        captured["catalog"] = catalog
        captured["kwargs"] = kwargs
        return {
            "scanned": 1,
            "auto_matched": [],
            "adopted": [],
            "review": [],
            "unmatched": [],
            "incomplete": [],
        }

    monkeypatch.setattr(lc, "run_scan", fake_scan)
    args = SimpleNamespace(
        action="review",
        TARGET=str(tmp_path),
        json=True,
        report=None,
        duplicates=False,
        catalog=True,
    )

    assert asyncio.run(lc.cmd_library(args, directory=str(tmp_path))) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["catalogo"]["pastas_analisadas"] == 1
    assert isinstance(captured["catalog"], lc._ReadOnlyLibraryIndex)
    assert captured["kwargs"]["apply"] is False
    assert captured["kwargs"]["sentinel_enabled"] is False
    assert captured["kwargs"]["adopt_unknown"] is False
    assert database.read_bytes() == original


def test_parser_library_review():
    from tidal_dl.commands import build_parser

    args = build_parser().parse_args(["library", "review", "Musicas", "--json", "--duplicates", "--catalog"])
    assert args.action == "review"
    assert args.TARGET == "Musicas"
    assert args.json and args.duplicates and args.catalog


class FakeTidal:
    def __init__(self, ok=True):
        self.downloads_db = None
        self.settings = SimpleNamespace(write_sentinel=True)
        self.baixados, self.ok = [], ok
        entries = [{"created": "x", "item": {"id": 1, "title": "T", "artist": {"name": "A"}}}]

        class API:
            async def favorite_albums_page(self, *, limit=100, offset=0):
                return Page(entries[offset : offset + limit], len(entries), limit, offset)

        self.api = API()

    async def download_from_id(self, album_id, kind="album", **kw):
        assert kind == "album"
        self.baixados.append(album_id)
        return self.ok


def _sf(**kw):
    base = dict(download_new=False, download_missing=False, dry_run=False, yes=True, every=None, limit=None)
    base.update(kw)
    return SimpleNamespace(**base)


def test_sync_favorites_download(lib):
    t = FakeTidal()
    assert asyncio.run(lc.cmd_sync_favorites(_sf(download_new=True), t, lib=lib)) == 0 and t.baixados == ["1"]


def test_sync_favorites_falha_retorna_1_e_dry_run(lib):
    assert asyncio.run(lc.cmd_sync_favorites(_sf(download_new=True), FakeTidal(ok=False), lib=lib)) == 1
    lib2 = LibraryDB(lib.path + ".2")
    t = FakeTidal()
    assert asyncio.run(lc.cmd_sync_favorites(_sf(dry_run=True, download_new=True), t, lib=lib2)) == 0
    assert t.baixados == [] and lib2.get_albums() == []


def test_sync_favorites_every(lib):
    esperas = []

    async def sleep(s):
        esperas.append(s)
        if len(esperas) == 2:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        asyncio.run(lc.cmd_sync_favorites(_sf(every=5), FakeTidal(), lib=lib, sleep=sleep))
    assert esperas == [300, 300] and len(lib.get_sync_history("tidal")) == 2
