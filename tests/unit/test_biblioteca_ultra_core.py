"""Fase 3: biblioteca pelo ultra-core (shims, nomes únicos e comandos novos).

Critérios de contrato da fase: sentinela gravada pelo qobuz é lida aqui;
biblioteca mista (pastas dos dois serviços) entra no mesmo catálogo pelo
scan/reconcile; ``library.db`` v1 e ``tidal_dl.db`` antigos migram sem
perda. Comandos novos (duplicates/cleanup/organize/inspect) com as mesmas
flags do qobuz. Sem rede: arquivos reais mínimos, como nos testes de tags.
"""

import asyncio
import json
import os
import sqlite3
import struct
import time
from types import SimpleNamespace

import pytest
from tidal_dl.commands import build_parser
from tidal_dl.constants import DEFAULT_FOLDER, DEFAULT_TRACK
from tidal_dl.downloader import Downloader
from tidal_dl.duplicates_cmd import cmd_duplicates, escolher_copia
from tidal_dl.inspect_cmd import cmd_inspect, inspect_audio
from tidal_dl.library_cleanup import cmd_cleanup, pastas_vazias
from tidal_dl.library_db import SCHEMA_VERSION, LibraryDB
from tidal_dl.library_organizer import cmd_organize, list_runs, organize_directory, undo_run
from tidal_dl.library_scan import reconcile_sentinels, run_scan
from tidal_dl.models import Album, Artist, Track
from tidal_dl.settings import TidalDLSettings
from ultra_core.tags import gravar_tags

from tidal_dl import db, historico, sentinel


def run(coro):
    return asyncio.run(coro)


def flac_minimo(caminho, tags=None):
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    if tags:
        gravar_tags(str(caminho), tags)
    return str(caminho)


def _downloader(tmp_path, **settings):
    st = TidalDLSettings(directory=str(tmp_path), **settings)
    st.validate()
    return Downloader(SimpleNamespace(http=None), st)


# --------------------------------------------------------------- shims/migração
def test_library_db_v1_migra_para_v6_sem_perda(tmp_path):
    caminho = tmp_path / "library.db"
    conn = sqlite3.connect(caminho)
    conn.executescript(
        """
        CREATE TABLE albums (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL, source_album_id TEXT NOT NULL,
            title TEXT NOT NULL, artist TEXT NOT NULL,
            track_count INTEGER, bit_depth INTEGER, sample_rate REAL,
            release_date TEXT, label TEXT, genre TEXT, upc TEXT,
            duration_seconds INTEGER, cover_url TEXT,
            download_status TEXT NOT NULL DEFAULT 'not_downloaded',
            downloaded_at TEXT, local_folder_path TEXT,
            removed_from_service INTEGER NOT NULL DEFAULT 0,
            added_to_library_at TEXT,
            first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
            UNIQUE (source, source_album_id)
        );
        CREATE TABLE sync_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL, started_at TEXT NOT NULL, completed_at TEXT,
            status TEXT NOT NULL DEFAULT 'running',
            albums_found INTEGER NOT NULL DEFAULT 0,
            albums_new INTEGER NOT NULL DEFAULT 0,
            albums_removed INTEGER NOT NULL DEFAULT 0,
            albums_downloaded INTEGER NOT NULL DEFAULT 0
        );
        INSERT INTO albums (source, source_album_id, title, artist, track_count,
            download_status, first_seen_at, last_seen_at)
            VALUES ('tidal', '42', 'Alb', 'Art', 10, 'complete', '2026-01-01', '2026-01-02');
        PRAGMA user_version = 1;
        """
    )
    conn.commit()
    conn.close()

    lib = LibraryDB(caminho)
    assert SCHEMA_VERSION == 6
    album = lib.get_album_by_source_id("tidal", "42")
    assert album["title"] == "Alb" and album["download_status"] == "complete"
    conn = sqlite3.connect(caminho)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 6
    tabelas = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"albums", "sync_runs", "followed_artists", "artist_releases"} <= tabelas
    conn.close()
    # Vocabulário do Tidal fixado pelo shim.
    assert lib.vocabulario.source == "tidal"
    assert lib.vocabulario.chaves_id_album == ("TIDALALBUMID",)


def test_dedup_antigo_migra_sem_perda(tmp_path):
    caminho = str(tmp_path / "tidal_dl.db")
    conn = sqlite3.connect(caminho)
    conn.executescript(
        """
        CREATE TABLE downloads (
            id TEXT NOT NULL, media_type TEXT NOT NULL,
            quality INTEGER NOT NULL DEFAULT 0, file_format TEXT,
            bit_depth INTEGER, sampling_rate REAL, saved_path TEXT,
            artist TEXT, album TEXT, title TEXT, release_date TEXT,
            downloaded_at TEXT NOT NULL,
            PRIMARY KEY (id, media_type)
        );
        """
    )
    pasta = tmp_path / "Alb"
    pasta.mkdir()
    conn.execute(
        "INSERT INTO downloads VALUES ('10','album',4,'FLAC',24,96.0,?,'Art','Alb','','2020-01-01','2026-01-01')",
        (str(pasta),),
    )
    conn.commit()
    conn.close()

    db.init_db(caminho)  # primeira abertura p/ escrita migra o schema
    assert db.is_downloaded(caminho, 10, "album", 4) == str(pasta)
    rec = db.get_record(caminho, 10, "album")
    assert rec["quality"] == 4 and rec["artist"] == "Art"
    assert os.path.isfile(caminho + ".bak")  # cópia pré-migração
    # Qualidade maior que a salva não conta; menor conta (semântica mantida).
    assert db.is_downloaded(caminho, 10, "album", 5) is None
    db.mark_downloaded(caminho, 10, "album", quality=2, saved_path=str(pasta))
    assert db.get_record(caminho, 10, "album")["quality"] == 4  # maior vence


def test_sentinela_qobuz_antiga_e_lida(tmp_path):
    pasta = tmp_path / "Album" / "Art - Alb (2020) [FLAC 24]"
    pasta.mkdir(parents=True)
    # Payload como o qobuz antigo gravava: success sempre true, sem path,
    # quality {format, bit_depth, sampling_rate}.
    payload_qobuz = {
        "source": "qobuz",
        "album_id": 999,
        "title": "Alb",
        "artist": "Art",
        "tracks_count": 2,
        "tracks_downloaded": 2,
        "downloaded_at": "2026-01-01T00:00:00+00:00",
        "quality": {"format": "FLAC", "bit_depth": 24, "sampling_rate": 96.0},
        "tracks": [
            {"id": 1, "title": "Um", "success": True},
            {"id": 2, "title": "Dois", "success": True},
        ],
    }
    (pasta / ".streamrip.json").write_text(json.dumps(payload_qobuz), encoding="utf-8")
    for nome in ("01. Um.flac", "02. Dois.flac"):
        (pasta / nome).write_bytes(b"x")

    lido = sentinel.read_sentinel(pasta)
    assert sentinel.sentinel_identity(lido) == ("qobuz", "999")
    assert sentinel.extrair_qualidade(lido)["bit_depth"] == 24
    assert sentinel.validate_folder(pasta, lido) == []

    # E entra no mesmo catálogo pelo reconcile.
    lib = LibraryDB(tmp_path / "library.db")
    relatorio = reconcile_sentinels(lib, tmp_path)
    assert len(relatorio["reconciled"]) == 1
    album = lib.get_album_by_source_id("qobuz", "999")
    assert album["download_status"] == "complete"


def test_scan_biblioteca_mista_mesmo_catalogo(tmp_path):
    # Pasta do tidal (tag TIDALALBUMID) + pasta do qobuz (sentinela qobuz):
    # o scan adota a do tidal e o reconcile traz a do qobuz p/ o mesmo banco.
    pasta_tidal = tmp_path / "Album" / "Art - Alb (2020) [FLAC 24]"
    flac_minimo(
        pasta_tidal / "01. Um.flac",
        {
            "TITLE": "Um",
            "ARTIST": "Art",
            "ALBUMARTIST": "Art",
            "ALBUM": "Alb",
            "TIDALALBUMID": "10",
            "TRACKNUMBER": "1",
            "TRACKTOTAL": "1",
        },
    )
    pasta_qobuz = tmp_path / "Album" / "Outra - Disco (2021) [FLAC 16]"
    pasta_qobuz.mkdir(parents=True)
    (pasta_qobuz / "01. Faixa.flac").write_bytes(b"x")
    sentinel.write_sentinel(
        pasta_qobuz,
        sentinel.build_payload(
            "qobuz",
            "999",
            "Disco",
            "Outra",
            1,
            [{"id": "1", "title": "Faixa", "success": True, "path": "01. Faixa.flac"}],
            quality={"format": "FLAC", "bit_depth": 16, "sampling_rate": 44.1},
        ),
    )

    lib = LibraryDB(tmp_path / "library.db")
    relatorio = run(run_scan(lib, tmp_path))
    assert len(relatorio["adopted"]) == 1
    assert lib.get_album_by_source_id("tidal", "10")["download_status"] == "complete"
    # Sentinela gravada pelo scan já é o payload único.
    payload = sentinel.read_sentinel(pasta_tidal)
    assert payload["source"] == "tidal"

    reconcile_sentinels(lib, tmp_path)
    fontes = {(a["source"], a["source_album_id"]) for a in lib.get_albums()}
    assert fontes == {("tidal", "10"), ("qobuz", "999")}


# --------------------------------------------------------------- nomes únicos
def test_templates_padrao_sao_os_unicos():
    assert DEFAULT_FOLDER == "{release_type}/{album_artist} - {album_title} ({year}) [{quality_tag}]"
    assert DEFAULT_TRACK == "{track_number}. {track_title_base} ({version}) {explicit}"
    assert TidalDLSettings().playlist_folder == "Playlist/{playlist_title}"


def test_nome_faixa_titulo_base_e_explicito(tmp_path):
    dl = _downloader(tmp_path)
    album = Album(10, "Alb", artist=Artist(name="Art"), number_of_tracks=10)
    track = Track(
        2, "Song2", version="Remastered", track_number=2, explicit=True, artists=[Artist(name="Art")]
    )
    # Versão após o título em todo filename (diferencia), 🅴 final.
    assert dl.track_basename(track, album, multi_disc=False) == "02. Song2 (Remastered) 🅴"


def test_nome_do_arquivo_usa_artista_principal_sem_alterar_creditos(tmp_path):
    dl = _downloader(tmp_path, track_format="{track_artist} - {artist} - {track_title_base}")
    album = Album(10, "Alb", artist=Artist(name="Lead"), number_of_tracks=10)
    track = Track(
        3,
        "Song",
        artist=Artist(name="Lead", type="MAIN"),
        artists=[
            Artist(name="Lead", type="MAIN"),
            Artist(name="Guest", type="FEATURED"),
        ],
    )

    assert dl.track_basename(track, album, multi_disc=False) == "Lead - Lead - Song"
    assert track.artist_names == "Lead, Guest"


def test_nome_do_arquivo_sem_tipo_usa_artista_singular_da_faixa(tmp_path):
    dl = _downloader(tmp_path, track_format="{track_artist} - {track_title_base}")
    album = Album(10, "Alb", artist=Artist(name="Lead"), number_of_tracks=10)
    track = Track(
        4,
        "Song",
        artist=Artist(name="Lead"),
        artists=[
            Artist(name="Lead"),
            Artist(name="Guest", type="FEATURED"),
        ],
    )

    assert dl.track_basename(track, album, multi_disc=False) == "Lead - Song"
    assert track.artist_names == "Lead, Guest"


def test_nome_pasta_fullwidth_e_sufixo(tmp_path):
    dl = _downloader(tmp_path)
    album = Album(
        10, "Back: In Black", artist=Artist(name="AC/DC"), release_date="1980-07-25", number_of_tracks=10
    )
    pasta = dl.album_folder(album)
    # Provisória (antes de baixar): só o formato, sem bits/taxa estimados.
    assert pasta.endswith(os.path.join("Album", "AC／DC - Back： In Black (1980) [FLAC]"))
    atmos = Album(
        11,
        "Alb",
        artist=Artist(name="Art"),
        number_of_tracks=10,
        audio_quality="DOLBY_ATMOS",
        release_date="2020-01-01",
    )
    assert "ATMOS" not in dl.album_folder(atmos)  # [ATMOS] só sondado no arquivo
    aac = Album(
        12,
        "Alb",
        artist=Artist(name="Art"),
        number_of_tracks=10,
        audio_quality="HIGH",
        release_date="2020-01-01",
    )
    assert dl.album_folder(aac).endswith("[AAC]")  # sem profundidade inventada


def test_config_antigo_mantem_formato(tmp_path):
    # Quem já tem os templates no config.ini continua com o formato dele.
    cfg = tmp_path / "config.ini"
    cfg.write_text(
        "[tidal]\n"
        "directory = /tmp/musica\n"
        "folder_format = {release_type}/{album_artist} - {album_title} ({year}) [{format} {bit_depth}]\n"
        "track_format = {track_number}. {track_title} {explicit}\n"
        "playlist_folder = Playlists/{playlist_title}\n",
        encoding="utf-8",
    )
    st = TidalDLSettings.from_config(str(cfg))
    st.validate()
    assert st.playlist_folder == "Playlists/{playlist_title}"
    dl = Downloader(SimpleNamespace(http=None), st)
    atmos = Album(
        10,
        "Alb",
        artist=Artist(name="Art"),
        number_of_tracks=10,
        audio_quality="DOLBY_ATMOS",
        release_date="2020-01-01",
    )
    assert "ATMOS" not in dl.album_folder(atmos)  # provisória sem prometer Atmos
    track = Track(2, "Song2", version="Live", track_number=2, explicit=True, artists=[Artist(name="Art")])
    # {track_title} continua com versão; {explicit} agora é o marcador único.
    assert dl.track_basename(track, atmos, multi_disc=False) == "02. Song2 (Live) 🅴"


def test_release_type_heuristica(tmp_path):
    assert Album(1, "X", number_of_tracks=2, type="ALBUM").release_type == "Single"
    assert Album(1, "X", number_of_tracks=5, type="SINGLE").release_type == "EP"
    assert Album(1, "X", number_of_tracks=12, type="EP").release_type == "Album"
    assert Album(1, "X", version="Live", number_of_tracks=12).release_type == "Live"
    assert Album(1, "Greatest Hits", number_of_tracks=12).release_type == "Compilation"
    assert Album(1, "X", type="EP").release_type == "EP"  # sem contagem: API


# --------------------------------------------------------------- duplicates
def _args(**kw):
    base = dict(
        DIR=None, mover=False, desfazer=False, historico=False, versoes=False, por_isrc=False, json=False
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _biblioteca_duplicada(tmp_path):
    tags = {
        "TITLE": "Um",
        "ARTIST": "Art",
        "ALBUM": "Alb",
        "TIDALTRACKID": "1",
        "ISRC": "USUM71703861",
        "TRACKNUMBER": "1",
    }
    flac_minimo(tmp_path / "Album" / "Art - Alb" / "01. Um.flac", tags)
    flac_minimo(tmp_path / "Single" / "Art - Um" / "01. Um.flac", tags)
    flac_minimo(
        tmp_path / "Album" / "Art - Alb" / "02. Dois.flac",
        {**tags, "TITLE": "Dois", "TIDALTRACKID": "2", "ISRC": "USUM71703862", "TRACKNUMBER": "2"},
    )
    return tmp_path


def test_duplicates_lista_move_e_desfaz(tmp_path, capsys):
    raiz = _biblioteca_duplicada(tmp_path)
    assert run(cmd_duplicates(_args(), directory=str(raiz))) == 0
    out = capsys.readouterr().out
    assert "Grupos" in out and "Fica" in out and "Sobra" in out
    assert not (raiz / "_duplicatas").exists()  # só listou

    assert run(cmd_duplicates(_args(mover=True), directory=str(raiz))) == 0
    movidos = list((raiz / "_duplicatas").glob("*.flac"))
    assert len(movidos) == 1
    assert (raiz / "_duplicatas" / ".movidos.json").is_file()

    assert run(cmd_duplicates(_args(desfazer=True), directory=str(raiz))) == 0
    assert not list((raiz / "_duplicatas").glob("*.flac"))
    restantes = sorted(p.name for p in raiz.rglob("*.flac"))
    assert restantes == ["01. Um.flac", "01. Um.flac", "02. Dois.flac"]


def test_duplicates_json_e_pasta_inexistente(tmp_path, capsys):
    raiz = _biblioteca_duplicada(tmp_path)
    assert run(cmd_duplicates(_args(json=True), directory=str(raiz))) == 0
    plano = json.loads(capsys.readouterr().out)
    assert len(plano) == 1 and len(plano[0]["sobras"]) == 1
    assert run(cmd_duplicates(_args(), directory=str(tmp_path / "nada"))) == 1


def test_duplicates_por_isrc_e_versoes(tmp_path, capsys):
    # Mesma gravação (ISRC) com IDs diferentes + uma versão ao vivo.
    base = {"ARTIST": "Art", "ALBUM": "Alb", "TRACKNUMBER": "1"}
    flac_minimo(
        tmp_path / "a" / "01. Um.flac", {**base, "TITLE": "Um", "TIDALTRACKID": "1", "ISRC": "USUM71703861"}
    )
    flac_minimo(
        tmp_path / "b" / "01. Um.flac", {**base, "TITLE": "Um", "TIDALTRACKID": "9", "ISRC": "USUM71703861"}
    )
    flac_minimo(
        tmp_path / "c" / "01. Um (Live).flac",
        {**base, "TITLE": "Um (Live)", "TIDALTRACKID": "3", "ISRC": "USUM71703899"},
    )

    assert run(cmd_duplicates(_args(por_isrc=True, json=True), directory=str(tmp_path))) == 0
    plano = json.loads(capsys.readouterr().out)
    assert len(plano) == 1 and len(plano[0]["sobras"]) == 1

    assert run(cmd_duplicates(_args(versoes=True, json=True), directory=str(tmp_path))) == 0
    grupos = json.loads(capsys.readouterr().out)
    assert len(grupos) == 1 and len(grupos[0]["versoes"]) == 2


def test_duplicates_historico(tmp_path, capsys):
    db_path = str(tmp_path / "tidal_dl.db")
    assert run(cmd_duplicates(_args(historico=True), directory=str(tmp_path), db_path=db_path)) == 0
    assert "Ainda não há histórico" in capsys.readouterr().out
    for _ in range(2):
        historico.registrar(db_path, 1, "USUM71703861", "Um", "Art", "FLAC", 24, "96", "/x")
    historico.registrar(db_path, 9, "USUM71703861", "Um", "Art", "FLAC", 16, "44.1", "/y")
    assert (
        run(cmd_duplicates(_args(historico=True, json=True), directory=str(tmp_path), db_path=db_path)) == 0
    )
    dados = json.loads(capsys.readouterr().out)
    assert dados["total_repetidas"] == 1
    assert dados["repetidas"][0]["vezes"] == 2
    assert dados["isrc_com_ids_diferentes"] == 1


def test_escolher_copia_prefere_flac_e_maior(tmp_path):
    pequeno = tmp_path / "a.flac"
    pequeno.write_bytes(b"x" * 10)
    grande = tmp_path / "b.flac"
    grande.write_bytes(b"x" * 100)
    m4a = tmp_path / "c.m4a"
    m4a.write_bytes(b"x" * 1000)
    fica, sobras = escolher_copia([str(pequeno), str(m4a), str(grande)])
    assert fica == str(grande) and len(sobras) == 2


# --------------------------------------------------------------- cleanup
def test_cleanup_simula_e_apaga(tmp_path, capsys):
    velho = tmp_path / "Album" / "Art - Alb" / "~tmp_1.part"
    velho.parent.mkdir(parents=True)
    velho.write_bytes(b"x")
    antigo = time.time() - 48 * 3600
    os.utime(velho, (antigo, antigo))
    novo = tmp_path / "Album" / "Art - Alb" / "~tmp_2.part"
    novo.write_bytes(b"x")  # recente: download em andamento, não toca
    vazia = tmp_path / "Vazia" / "Dentro"
    vazia.mkdir(parents=True)
    (tmp_path / "Album" / "Art - Alb" / "01. Um.flac").write_bytes(b"x")

    args = SimpleNamespace(DIR=None, apagar=False, idade=None)
    assert run(cmd_cleanup(args, directory=str(tmp_path))) == 0
    assert velho.exists() and vazia.exists()  # simulação não apaga
    assert "simulação" in capsys.readouterr().out

    args.apagar = True
    assert run(cmd_cleanup(args, directory=str(tmp_path))) == 0
    assert not velho.exists() and novo.exists()
    assert not vazia.exists() and not (tmp_path / "Vazia").exists()
    assert (tmp_path / "Album" / "Art - Alb" / "01. Um.flac").exists()


def test_cleanup_idade_e_pasta_inexistente(tmp_path):
    temp = tmp_path / "x.part"
    temp.write_bytes(b"x")
    uma_hora = time.time() - 3600
    os.utime(temp, (uma_hora, uma_hora))
    args = SimpleNamespace(DIR=None, apagar=True, idade=24)
    assert run(cmd_cleanup(args, directory=str(tmp_path))) == 0
    assert temp.exists()  # 1h < 24h
    args.idade = 0.5
    assert run(cmd_cleanup(args, directory=str(tmp_path))) == 0
    assert not temp.exists()
    assert run(cmd_cleanup(args, directory=str(tmp_path / "nada"))) == 1
    assert pastas_vazias(str(tmp_path)) == []


# --------------------------------------------------------------- organize
def _biblioteca_desorganizada(tmp_path):
    tags1 = {
        "TITLE": "Um",
        "ARTIST": "Art",
        "ALBUMARTIST": "Art",
        "ALBUM": "Alb",
        "TRACKNUMBER": "1",
        "TRACKTOTAL": "10",
        "DATE": "2020-01-01",
        "TIDALTRACKID": "1",
        "TIDALALBUMID": "10",
        "ISRC": "USUM71703861",
    }
    tags2 = {
        **tags1,
        "TITLE": "Dois (Live)",
        "TRACKNUMBER": "2",
        "TIDALTRACKID": "2",
        "ISRC": "USUM71703862",
        "ITUNESADVISORY": "1",
    }
    pasta = tmp_path / "musica" / "pasta-velha"
    flac_minimo(pasta / "faixa1.flac", tags1)
    flac_minimo(pasta / "faixa2.flac", tags2)
    (pasta / "faixa1.lrc").write_text("[00:01.00]oi", encoding="utf-8")
    (pasta / "cover.jpg").write_bytes(b"\xff\xd8\xff")
    sentinel.write_sentinel(pasta, sentinel.build_payload("tidal", "10", "Alb", "Art", 10))
    return tmp_path / "musica"


def test_organize_dry_run_move_e_undo(tmp_path, capsys):
    raiz = _biblioteca_desorganizada(tmp_path)
    journal = tmp_path / "config"
    resultado = organize_directory(
        str(raiz),
        folder_format=DEFAULT_FOLDER,
        track_format=DEFAULT_TRACK,
        journal_base=str(journal),
        dry_run=True,
        show_files=True,
    )
    assert resultado["tracks"] == 2 and resultado["moved"] == 0
    assert (raiz / "pasta-velha" / "faixa1.flac").exists()  # dry-run não move
    assert not (journal / "organize_undo").exists()

    resultado = organize_directory(
        str(raiz),
        folder_format=DEFAULT_FOLDER,
        track_format=DEFAULT_TRACK,
        journal_base=str(journal),
    )
    destino = raiz / "Album" / "Art - Alb (2020) [FLAC 16／44.1]"
    assert resultado["moved"] >= 4 and resultado["errors"] == 0
    assert (destino / "01. Um.flac").is_file()
    assert (destino / "02. Dois (Live) 🅴.flac").is_file()
    assert (destino / "01. Um.lrc").is_file()  # sidecar acompanha
    assert (destino / "cover.jpg").is_file()  # acompanhantes da pasta
    assert (destino / ".streamrip.json").is_file()
    assert list_runs(str(journal))[0]["id"] == resultado["run_id"]

    desfeito = undo_run(str(journal), "last")
    assert desfeito["restored"] == resultado["moved"]
    assert (raiz / "pasta-velha" / "faixa1.flac").is_file()
    assert not (destino / "01. Um.flac").exists()


def test_organize_album_misto_uma_pasta_so(tmp_path):
    """Misto não divide: álbum/ordem/capa/booklet juntos, etiqueta real.

    Dividir por qualidade quebraria o álbum em pastas parciais; a
    etiqueta lista as distintas sondadas sem prometer teto.
    """
    raiz = tmp_path / "musica"
    pasta = raiz / "pasta-velha"
    pasta.mkdir(parents=True)

    def flac_qualidade(nome, titulo, numero, bits, taxa):
        info = (
            struct.pack(">HH", 4096, 4096)
            + (0).to_bytes(3, "big")
            + (0).to_bytes(3, "big")
            + ((taxa << 44) | (1 << 41) | ((bits - 1) << 36)).to_bytes(8, "big")
            + bytes(16)
        )
        caminho = pasta / nome
        caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
        gravar_tags(
            str(caminho),
            {
                "TITLE": titulo,
                "ARTIST": "Art",
                "ALBUMARTIST": "Art",
                "ALBUM": "Alb",
                "TRACKNUMBER": str(numero),
                "TRACKTOTAL": "10",
                "DATE": "2020-01-01",
                "TIDALALBUMID": "10",
            },
        )

    flac_qualidade("faixa1.flac", "Um", 1, 24, 96000)
    flac_qualidade("faixa2.flac", "Dois", 2, 16, 44100)
    (pasta / "cover.jpg").write_bytes(b"\xff\xd8\xff")
    (pasta / "Alb - Tracklist.txt").write_text("booklet", encoding="utf-8")
    resultado = organize_directory(
        str(raiz),
        folder_format=DEFAULT_FOLDER,
        track_format=DEFAULT_TRACK,
        journal_base=str(tmp_path / "config"),
    )
    assert resultado["errors"] == 0
    pastas_album = [p for p in (raiz / "Album").iterdir() if p.is_dir()]
    assert len(pastas_album) == 1  # uma pasta só, sem pastas parciais
    destino = pastas_album[0]
    assert "FLAC 24" in destino.name and "16" in destino.name  # distintas reais
    assert (destino / "01. Um.flac").is_file()
    assert (destino / "02. Dois.flac").is_file()
    assert (destino / "cover.jpg").is_file()
    assert (destino / "Alb - Tracklist.txt").is_file()


def test_organize_conflito_bloqueia_album(tmp_path):
    raiz = _biblioteca_desorganizada(tmp_path)
    destino = raiz / "Album" / "Art - Alb (2020) [FLAC 16／44.1]"
    destino.mkdir(parents=True)
    (destino / "01. Um.flac").write_bytes(b"outro arquivo")
    resultado = organize_directory(
        str(raiz),
        folder_format=DEFAULT_FOLDER,
        track_format=DEFAULT_TRACK,
        journal_base=str(tmp_path / "config"),
    )
    assert resultado["errors"] >= 1 and resultado["moved"] == 0
    assert (raiz / "pasta-velha" / "faixa1.flac").exists()  # nada parcial
    assert (destino / "01. Um.flac").read_bytes() == b"outro arquivo"


def test_organize_preserva_playlist_e_cmd(tmp_path, capsys):
    raiz = _biblioteca_desorganizada(tmp_path)
    tags = {
        "TITLE": "Um",
        "ARTIST": "Art",
        "ALBUMARTIST": "Art",
        "ALBUM": "Alb",
        "TRACKNUMBER": "1",
        "TRACKTOTAL": "10",
        "DATE": "2020-01-01",
    }
    flac_minimo(raiz / "Playlist" / "Lista" / "Art - Um.flac", tags)
    args = SimpleNamespace(
        DIR=str(raiz),
        dry_run=True,
        show_files=False,
        include_playlists=False,
        no_undo=False,
        undo=None,
        undo_list=False,
    )
    rc = run(
        cmd_organize(
            args,
            directory=str(raiz),
            journal_base=str(tmp_path / "config"),
            folder_format=DEFAULT_FOLDER,
            track_format=DEFAULT_TRACK,
        )
    )
    assert rc == 0
    assert "ORGANIZE" in capsys.readouterr().out
    assert (raiz / "Playlist" / "Lista" / "Art - Um.flac").exists()

    args.undo_list = True
    assert (
        run(
            cmd_organize(
                args,
                directory=str(raiz),
                journal_base=str(tmp_path / "config"),
                folder_format=DEFAULT_FOLDER,
                track_format=DEFAULT_TRACK,
            )
        )
        == 0
    )


# --------------------------------------------------------------- inspect
def test_inspect_arquivo_e_pasta(tmp_path, capsys):
    pasta = tmp_path / "Album" / "Art - Alb (2020) [FLAC 16]"
    arquivo = flac_minimo(
        pasta / "01. Um.flac",
        {
            "TITLE": "Um",
            "ARTIST": "Art",
            "ALBUMARTIST": "Art",
            "ALBUM": "Alb",
            "TRACKNUMBER": "1",
            "DATE": "2020-01-01",
            "ISRC": "USUM71703861",
            "TIDALTRACKID": "1",
            "TIDALALBUMID": "10",
            "COMMENT": "Fonte: Tidal\nQualidade: FLAC 16-bit / 44.1 kHz",
            "LYRICS": "[00:01.00]oi",
        },
    )
    sentinel.write_sentinel(
        pasta,
        sentinel.build_payload(
            "tidal",
            "10",
            "Alb",
            "Art",
            1,
            [{"id": "1", "title": "Um", "success": True, "path": "01. Um.flac"}],
            quality={"tier": "LOSSLESS", "format": "FLAC", "bit_depth": 16},
        ),
    )
    row = inspect_audio(arquivo)
    assert row["bit_depth"] == 16 and row["has_lyrics"]
    assert row["tags"]["TIDALTRACKID"] == ["1"]
    assert row["problemas"] == ["sem capa embutida"]

    args = SimpleNamespace(caminho=arquivo, resumo=False, auditar=False, json=False, limit=None)
    assert run(cmd_inspect(args, directory=str(tmp_path))) == 0
    out = capsys.readouterr().out
    assert "INSPETOR DE ÁUDIO" in out and "SENTINELA DA PASTA" in out and "DIAGNÓSTICO" in out

    args = SimpleNamespace(caminho=str(tmp_path), resumo=True, auditar=True, json=True, limit=None)
    assert run(cmd_inspect(args, directory=str(tmp_path))) == 0
    dados = json.loads(capsys.readouterr().out)
    assert len(dados["arquivos"]) == 1
    assert dados["auditoria"][0]["problemas"] == []


def test_inspect_auditar_detecta_divergencia(tmp_path, capsys):
    pasta = tmp_path / "Album" / "Art - Alb (2020) [FLAC 24]"  # pasta mente: é 16
    flac_minimo(
        pasta / "01. Um.flac",
        {
            "TITLE": "Um",
            "ARTIST": "Art",
            "ALBUM": "Alb",
            "TRACKNUMBER": "1",
            "COMMENT": "Fonte: Tidal\nQualidade: FLAC 24-bit / 96 kHz",
        },
    )
    args = SimpleNamespace(caminho=str(tmp_path), resumo=False, auditar=True, json=False, limit=None)
    assert run(cmd_inspect(args, directory=str(tmp_path))) == 1
    out = capsys.readouterr().out
    assert "AUDITORIA DA PASTA" in out and "sentinela" in out


# --------------------------------------------------------------- CLI
def test_comandos_novos_no_parser():
    parser = build_parser()
    ns = parser.parse_args(["duplicates", "/musica", "--por-isrc", "--mover", "--json"])
    assert ns.command == "duplicates" and ns.por_isrc and ns.mover and ns.json
    ns = parser.parse_args(["dups", "--versoes"])
    assert ns.versoes
    ns = parser.parse_args(["cleanup", "--apagar", "--idade", "12"])
    assert ns.apagar and ns.idade == 12.0
    ns = parser.parse_args(["clean"])
    assert ns.command == "clean"
    ns = parser.parse_args(["organize", "--dry-run", "--show-files", "-ff", "{album_title}"])
    assert ns.dry_run and ns.show_files and ns.folder_format == "{album_title}"
    ns = parser.parse_args(["rename", "--undo"])
    assert ns.undo == "last"
    ns = parser.parse_args(["inspect", "/musica/faixa.flac", "--auditar"])
    assert ns.caminho == "/musica/faixa.flac" and ns.auditar
    with pytest.raises(SystemExit):
        parser.parse_args(["duplicates", "--mover", "--desfazer"])
