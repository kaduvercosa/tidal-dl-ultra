"""Comando ``sync-db``: restaura IDs do dedup a partir das tags (sem rede).

Arquivos reais mínimos tagueados pelo núcleo; a busca por ISRC usa API
falsa. Espelha test_sync_database.py do qobuz no que coube, mais o M4A
(AAC do Tidal) e a qualidade inferida do arquivo.
"""

import asyncio
import struct
from types import SimpleNamespace

import mutagen.id3 as id3
import pytest
from ultra_core.tags import gravar_tags

from tidal_dl import db as dbm
from tidal_dl import sync_db
from tidal_dl.commands import build_parser
from tidal_dl.metadata import vocabulario_tidal
from tidal_dl.models import Page


def run(coro):
    return asyncio.run(coro)


def flac_minimo(caminho, bits=16):
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | ((bits - 1) << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    return str(caminho)


def _box(tipo, payload):
    return struct.pack(">I", 8 + len(payload)) + tipo + payload


def arquivo_tagueado(caminho, tags, bits=16):
    if caminho.suffix == ".flac":
        flac_minimo(caminho, bits=bits)
    elif caminho.suffix == ".mp3":
        id3.ID3().save(str(caminho))
    else:
        caminho.write_bytes(_box(b"ftyp", b"M4A \x00\x00\x00\x00M4A mp42") + _box(b"moov", b""))
    gravar_tags(str(caminho), tags, vocabulario=vocabulario_tidal())
    return str(caminho)


TAGS = {
    "TITLE": "Faixa",
    "ARTIST": "Alfa",
    "ALBUMARTIST": "Alfa",
    "ALBUM": "Disco",
    "DATE": "2020-05-01",
    "ISRC": "US1234567890",
    "TIDALTRACKID": "999",
    "TIDALALBUMID": "888",
}


class ApiFalsa:
    def __init__(self, itens):
        self.itens = itens
        self.buscas = []

    async def search(self, kind, query, *, limit=25, offset=0):
        self.buscas.append((kind, query))
        return Page(items=self.itens, total=len(self.itens), limit=limit, offset=offset)


def test_parser_sync_db_e_flag_legada():
    ns = build_parser().parse_args(["sync-db", "/musica"])
    assert ns.command == "sync-db" and ns.DIR == "/musica"
    assert build_parser().parse_args(["--sync-db"]).sync_db == "DEFAULT"
    assert build_parser().parse_args(["--sync-db", "/musica"]).sync_db == "/musica"


def test_diretorio_sem_audio_nao_grava(tmp_path, capsys):
    resumo = run(sync_db.sync_database(str(tmp_path), str(tmp_path / "d.db")))
    assert resumo["arquivos"] == 0 and resumo["faixas"] == 0
    assert "Nenhum arquivo" in capsys.readouterr().out


@pytest.mark.parametrize("ext,qualidade", [("flac", 2), ("mp3", 1), ("m4a", 1)])
def test_restaura_faixa_e_album_das_tags(tmp_path, ext, qualidade):
    pasta = tmp_path / "musica"
    pasta.mkdir()
    arquivo_tagueado(pasta / f"01. Faixa.{ext}", TAGS)
    db = str(tmp_path / "d.db")
    resumo = run(sync_db.sync_database(str(pasta), db))
    assert resumo["faixas"] == 1 and resumo["albuns"] == 1
    faixa = dbm.get_record(db, "999", "track")
    album = dbm.get_record(db, "888", "album")
    assert faixa["quality"] == qualidade and faixa["artist"] == "Alfa"
    assert faixa["title"] == "Faixa" and album["album"] == "Disco"
    assert dbm.is_downloaded(db, "999", "track", qualidade)


def test_flac_24bit_restaura_qualidade_4(tmp_path):
    pasta = tmp_path / "musica"
    pasta.mkdir()
    arquivo_tagueado(pasta / "faixa.flac", TAGS, bits=24)
    db = str(tmp_path / "d.db")
    run(sync_db.sync_database(str(pasta), db))
    assert dbm.get_record(db, "999", "track")["quality"] == 4


def test_album_repetido_gravado_uma_vez(tmp_path):
    pasta = tmp_path / "musica"
    pasta.mkdir()
    arquivo_tagueado(pasta / "01.flac", TAGS)
    arquivo_tagueado(pasta / "02.flac", {**TAGS, "TIDALTRACKID": "1000"})
    resumo = run(sync_db.sync_database(str(pasta), str(tmp_path / "d.db")))
    assert resumo["faixas"] == 2 and resumo["albuns"] == 1


def test_sem_id_busca_isrc_e_confere(tmp_path):
    pasta = tmp_path / "musica"
    pasta.mkdir()
    tags = {k: v for k, v in TAGS.items() if not k.startswith("TIDAL")}
    arquivo_tagueado(pasta / "faixa.flac", tags)
    api = ApiFalsa(
        [
            # Primeiro resultado é outra gravação: ISRC diferente, não grava.
            {
                "id": 111,
                "title": "Outra",
                "isrc": "US0000000000",
                "artist": {"id": 1, "name": "Alfa"},
                "album": {"id": 222, "title": "X"},
            },
            {
                "id": 999,
                "title": "Faixa",
                "isrc": "us1234567890",
                "artist": {"id": 1, "name": "Alfa"},
                "album": {"id": 888, "title": "Disco"},
            },
        ]
    )
    db = str(tmp_path / "d.db")
    resumo = run(sync_db.sync_database(str(pasta), db, api, sleep=lambda _s: asyncio.sleep(0)))
    assert api.buscas == [("tracks", "US1234567890")]
    assert resumo["faixas"] == 1 and resumo["albuns"] == 1
    assert dbm.get_record(db, "999", "track") is not None
    assert dbm.get_record(db, "111", "track") is None


def test_isrc_sem_login_continua_pelas_tags(tmp_path, capsys):
    pasta = tmp_path / "musica"
    pasta.mkdir()
    tags = {k: v for k, v in TAGS.items() if not k.startswith("TIDAL")}
    arquivo_tagueado(pasta / "01.flac", tags)
    arquivo_tagueado(pasta / "02.flac", TAGS)

    async def obter_api():
        raise RuntimeError("Você não está logado")

    resumo = run(sync_db.sync_database(str(pasta), str(tmp_path / "d.db"), obter_api=obter_api))
    assert resumo["faixas"] == 1 and resumo["sem_id"] == 1
    assert "Sem login" in capsys.readouterr().out


def test_arquivo_ilegivel_nao_interrompe(tmp_path):
    pasta = tmp_path / "musica"
    pasta.mkdir()
    (pasta / "quebrado.flac").write_bytes(b"nao e flac")
    arquivo_tagueado(pasta / "boa.flac", TAGS)
    resumo = run(sync_db.sync_database(str(pasta), str(tmp_path / "d.db")))
    assert resumo["faixas"] == 1 and resumo["falhas"] == 1


def test_cmd_sync_db_pasta_inexistente(tmp_path):
    rc = run(
        sync_db.cmd_sync_db(
            SimpleNamespace(DIR=str(tmp_path / "sumiu")),
            directory=str(tmp_path),
            db_path=str(tmp_path / "d.db"),
        )
    )
    assert rc == 1
