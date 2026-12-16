"""Numeração de disco/faixa igual ao qobuz: um índice só em tudo.

Árvore, barra paralela e resumo mostram o mesmo índice pronto por
item (``format_index`` do ultra-core): álbum 1 disco ``[01/03]``,
multi-disco ``[01.01]``, faixa avulsa ``[03/12]``/``[03]`` sem total,
playlist ``[01/20]``. Junto: ``TRACKTOTAL`` por disco consistente em
todos os caminhos (álbum, avulsa, playlist, ``--playlist-as-albums``,
``--tag-only``, retroativo) e disco no ``.report.json``/sentinela.
Nome de arquivo, pastas ``CD 01`` e tracklist não mudam.
"""

import asyncio
import json
import os
import struct
from types import SimpleNamespace

import pytest
from ultra_core.tags import gravar_tags, ler_tags

from scenario import Scenario
from tidal_dl import metadata, sentinel
from tidal_dl.auth import CredentialStore, Credentials
from tidal_dl.core import TidalDL
from tidal_dl.downloader import indice_da_faixa, numero_do_report
from tidal_dl.metadata import total_do_disco, vocabulario_tidal
from tidal_dl.models import Album, Artist, Track
from tidal_dl.retry_missing import read_pending
from tidal_dl.settings import TidalDLSettings
from tidal_dl.tags_cmd import cmd_tags

pytestmark = pytest.mark.unit


def run(coro):
    return asyncio.run(coro)


def _album(**extra):
    base = dict(
        id=999,
        title="Alb",
        artist=Artist(7, "Art"),
        artists=[Artist(7, "Art")],
        release_date="2024-05-01",
        number_of_tracks=11,
        number_of_volumes=2,
        url="https://tidal.com/album/999",
    )
    base.update(extra)
    return Album(**base)


def _track(track_id=201, **extra):
    base = dict(
        id=track_id,
        title="Song",
        artist=Artist(7, "Art"),
        artists=[Artist(7, "Art")],
        album_id=999,
        track_number=1,
        volume_number=2,
        duration=200,
        url=f"https://tidal.com/track/{track_id}",
    )
    base.update(extra)
    return Track(**base)


def _faixas_dois_discos():
    return [_track(100 + n, track_number=n, volume_number=1) for n in range(1, 6)] + [
        _track(200 + n, track_number=n, volume_number=2) for n in range(1, 7)
    ]


# ---------------------------------------------------------------- unidade
def test_indice_da_faixa_um_disco_multi_e_sem_total():
    um = _album(number_of_tracks=3, number_of_volumes=1)
    assert indice_da_faixa(_track(track_number=1, volume_number=1), um) == "01/03"
    multi = _album()
    assert indice_da_faixa(_track(track_number=1, volume_number=2), multi) == "02.01"
    sem_total = _album(number_of_tracks=0, number_of_volumes=1)
    assert indice_da_faixa(_track(track_number=3, volume_number=1), sem_total) == "03"
    # Zero à esquerda também acima de 9.
    assert (
        indice_da_faixa(
            _track(track_number=3, volume_number=1), _album(number_of_tracks=12, number_of_volumes=1)
        )
        == "03/12"
    )


def test_numero_do_report_embute_o_disco_no_multi():
    assert numero_do_report(_track(), _album()) == "02.01"
    assert numero_do_report(_track(track_number=3, volume_number=1), _album(number_of_volumes=1)) == "03"


def test_total_do_disco_exige_lista_completa_no_multi():
    album, faixas = _album(), _faixas_dois_discos()
    assert total_do_disco(_track(volume_number=1), album, faixas) == 5
    assert total_do_disco(_track(volume_number=2), album, faixas) == 6
    # Lista parcial ou ausente: não inventa (None = omite/preserva).
    assert total_do_disco(_track(), album, faixas[:-1]) is None
    assert total_do_disco(_track(), album) is None
    # Disco único: total do álbum é o total do disco.
    um = _album(number_of_tracks=12, number_of_volumes=1)
    assert total_do_disco(_track(volume_number=1), um) == 12
    assert total_do_disco(_track(volume_number=1), _album(number_of_tracks=0, number_of_volumes=1)) is None


def test_build_tags_tracktotal_por_disco_sem_inventar():
    album, faixas = _album(), _faixas_dois_discos()
    track = _track()
    # Sem total explícito no multi: omite (antes gravava 11, o do álbum).
    assert "TRACKTOTAL" not in metadata.build_tags(track, album, None)
    tags = metadata.build_tags(track, album, None, total_tracks=total_do_disco(track, album, faixas))
    assert tags["TRACKTOTAL"] == "6" and tags["DISCNUMBER"] == "2"
    # Contínua: total explícito do álbum continua valendo.
    continua = metadata.build_tags(track, album, None, total_tracks=11, track_number=6)
    assert continua["TRACKNUMBER"] == "6" and continua["TRACKTOTAL"] == "11"
    # Disco único sem total explícito: total do álbum.
    um = metadata.build_tags(_track(volume_number=1), _album(number_of_tracks=12, number_of_volumes=1), None)
    assert um["TRACKTOTAL"] == "12"


# ------------------------------------------------------------- snapshots
def _report_numeros(pasta):
    with open(os.path.join(pasta, ".report.json"), encoding="utf-8") as fh:
        dados = json.load(fh)
    return [faixa["numero"] for faixa in dados["faixas"]]


def _tracktotals(pasta):
    totais = {}
    for raiz, _dirs, arquivos in os.walk(pasta):
        for nome in arquivos:
            if nome.endswith(".flac"):
                tags = ler_tags(os.path.join(raiz, nome))
                totais[nome] = tags.get("TRACKTOTAL")
    return totais


def test_album_um_disco_arvore_e_resumo_01_de_03(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=3, max_workers=1)
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert res.ok
    assert "[01/03] Baixando: Song1" in out
    assert "[03/03] └─ Concluído: Song3" in out
    assert "[01/03] Song1" in out and "[03/03] Song3" in out  # resumo
    assert [t.indice for t in res.tracks] == ["01/03", "02/03", "03/03"]
    assert _report_numeros(res.folder) == ["01", "02", "03"]
    payload = sentinel.read_sentinel(res.folder)
    assert [(f["number"], f["disc"], f["disc_total"]) for f in payload["tracks"]] == [
        ("01", 1, 1),
        ("02", 1, 1),
        ("03", 1, 1),
    ]
    assert {tuple(v) if v else None for v in _tracktotals(res.folder).values()} == {("3",)}


def test_album_multi_disco_indice_disco_faixa_em_tudo(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=4, volumes=2, max_workers=1)
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert res.ok
    for indice, titulo in (("01.01", "Song1"), ("01.02", "Song2"), ("02.01", "Song3"), ("02.02", "Song4")):
        assert f"[{indice}] Baixando: {titulo}" in out
        assert f"[{indice}] {titulo}" in out  # resumo, não [01/04]
    assert "[01/04]" not in out
    assert [t.indice for t in res.tracks] == ["01.01", "01.02", "02.01", "02.02"]
    # Report com disco embutido, já ordenado (não 01, 01, 02, 02).
    assert _report_numeros(res.folder) == ["01.01", "01.02", "02.01", "02.02"]
    payload = sentinel.read_sentinel(res.folder)
    assert [(f["number"], f["disc"], f["disc_total"]) for f in payload["tracks"]] == [
        ("01", 1, 2),
        ("02", 1, 2),
        ("01", 2, 2),
        ("02", 2, 2),
    ]
    # TRACKTOTAL por disco (2), nome/pasta CD 01 inalterados.
    assert {tuple(v) if v else None for v in _tracktotals(res.folder).values()} == {("2",)}
    nomes = [
        os.path.relpath(os.path.join(raiz, nome), res.folder)
        for raiz, _d, arquivos in os.walk(res.folder)
        for nome in arquivos
    ]
    assert any(n.endswith(os.path.join("CD 01", "01. Song1.flac")) for n in nomes)
    assert any(
        n.endswith(os.path.join("CD 02", "02. Song4 🅴.flac"))
        or n.endswith(os.path.join("CD 02", "02. Song4.flac"))
        for n in nomes
    )


def test_album_multi_paralelo_mesmo_indice(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=4, volumes=2, max_workers=2)
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert res.ok and "Paralelo (2 workers)" in out
    assert "[01.01] Baixando: Song1" in out
    assert "[02.02] └─ Concluído: Song4" in out
    assert "[02.02] Song4" in out  # resumo


def test_playlist_posicao_total_arvore_e_resumo(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=3, max_workers=1)
    res = run(sc.downloader().download_playlist("pl-1"))
    out = capsys.readouterr().out
    assert res.ok
    assert "[01/03] Baixando: Art - Song1" in out
    assert "[03/03] Song3" in out  # resumo
    assert _report_numeros(res.folder) == ["01", "02", "03"]
    # TRACKTOTAL é do álbum da faixa (3), não da playlist por acaso igual.
    assert {tuple(v) if v else None for v in _tracktotals(res.folder).values()} == {("3",)}


def test_playlist_as_albums_tracktotal_por_disco(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=4, volumes=2, max_workers=1, playlist_as_albums=True)
    res = run(sc.downloader().download_playlist("pl-1"))
    out = capsys.readouterr().out
    assert res.ok
    # Índice exibido é o da playlist; a tag é a do álbum (por disco).
    assert "[01/04] Baixando: Art - Song1" in out
    assert "[04/04] Song4" in out
    assert {tuple(v) if v else None for v in _tracktotals(sc.dir).values()} == {("2",)}


def test_faixa_avulsa_com_total_e_multi(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=12, max_workers=1)
    res = run(sc.downloader().download_track(3))
    out = capsys.readouterr().out
    assert res.ok
    assert "[03/12] Baixando: Song3" in out
    assert "[03/12] Song3" in out  # resumo (antes [01/01])
    assert "[01/01]" not in out
    assert _report_numeros(res.folder) == ["03"]
    assert {tuple(v) if v else None for v in _tracktotals(res.folder).values()} == {("12",)}

    sc2 = Scenario(tmp_path / "multi", tracks=4, volumes=2, max_workers=1)
    res2 = run(sc2.downloader().download_track(3))
    out2 = capsys.readouterr().out
    assert res2.ok
    assert "[02.01] Baixando: Song3" in out2
    assert "[02.01] Song3" in out2
    assert _report_numeros(res2.folder) == ["02.01"]
    # Avulsa multi busca a lista do álbum: TRACKTOTAL do disco (2),
    # não o do álbum (4).
    assert {tuple(v) if v else None for v in _tracktotals(res2.folder).values()} == {("2",)}


def test_faixa_avulsa_sem_total_nao_inventa(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=12, max_workers=1)
    original = sc.api.get_album

    async def sem_total(album_id):
        album = await original(album_id)
        album.number_of_tracks = 0
        return album

    sc.api.get_album = sem_total
    res = run(sc.downloader().download_track(3))
    out = capsys.readouterr().out
    assert res.ok
    assert "[03] Baixando: Song3" in out
    assert "[03] Song3" in out
    assert {tuple(v) if v else None for v in _tracktotals(res.folder).values()} == {None}


# ------------------------------------------------------- tag-only e retry
def _make_core(tmp_path, **kw):
    sc = Scenario(tmp_path, **kw)
    base = tmp_path / "cfg"
    paths = {
        "credentials_file": str(base / "credentials.json"),
        "tidal_db": str(tmp_path / "t.db"),
        "config_file": str(base / "config.ini"),
        "library_db": str(tmp_path / "library.db"),
    }
    CredentialStore(paths["credentials_file"]).save(Credentials("tok", "ref", 9e12, "7", "BR"))
    app = TidalDL(sc.settings, paths=paths, http=sc.client)
    run(app.initialize())
    return sc, app


def test_tag_only_album_e_faixa_tracktotal_por_disco(tmp_path):
    sc, app = _make_core(tmp_path, tracks=4, volumes=2)
    assert run(app.handle_url("https://tidal.com/album/10")) is True
    assert {tuple(v) if v else None for v in _tracktotals(sc.dir).values()} == {("2",)}
    # Estraga o TRACKTOTAL e reaplica só as tags (álbum, depois faixa).
    for raiz, _d, arquivos in os.walk(sc.dir):
        for nome in arquivos:
            if nome.endswith(".flac"):
                gravar_tags(os.path.join(raiz, nome), {"TRACKTOTAL": "4"})
    assert {tuple(v) if v else None for v in _tracktotals(sc.dir).values()} == {("4",)}
    app.settings.tag_only = True
    assert run(app.handle_url("https://tidal.com/album/10")) is True
    assert {tuple(v) if v else None for v in _tracktotals(sc.dir).values()} == {("2",)}
    for raiz, _d, arquivos in os.walk(sc.dir):
        for nome in arquivos:
            if nome.endswith(".flac"):
                gravar_tags(os.path.join(raiz, nome), {"TRACKTOTAL": "4"})
    assert run(app.handle_url("https://tidal.com/track/3")) is True
    totais = _tracktotals(sc.dir)
    assert totais["01. Song3.flac"] == ["2"]


def test_retry_rotulo_com_disco_da_sentinela(tmp_path):
    pasta = tmp_path / "Alb"
    pasta.mkdir()
    payload = sentinel.build_payload(
        "tidal",
        10,
        "Alb",
        "Art",
        4,
        [
            {
                "id": "3",
                "title": "Song3",
                "success": False,
                "kind": "track",
                "number": "01",
                "disc": 2,
                "disc_total": 2,
                "error": "falhou",
            },
            {
                "id": "1",
                "title": "Song1",
                "success": False,
                "kind": "track",
                "number": "01",
                "error": "falhou",
            },
        ],
    )
    sentinel.write_sentinel(str(pasta), payload)
    pendente = read_pending(str(pasta))
    assert pendente is not None
    rotulos = {t.id: t.rotulo_numero for t in pendente.tracks}
    assert rotulos == {"3": "02.01", "1": "01"}  # antiga sem disco: igual


# ------------------------------------------------------------- retroativo
def _flac_minimo(caminho):
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    return str(caminho)


class _ApiFalsa:
    def __init__(self, album, faixas):
        self.album, self.faixas = album, faixas

    async def get_track(self, track_id):
        for faixa in self.faixas:
            if faixa.id == int(track_id):
                return faixa
        return _track(int(track_id))

    async def get_album(self, album_id):
        return self.album

    async def get_album_tracks(self, album_id):
        return list(self.faixas)


def _args_tags(**kwargs):
    base = dict(
        DIR=None,
        dry_run=False,
        limit=None,
        max_workers=1,
        resume=False,
        incremental=False,
        no_undo=True,
        undo=None,
        undo_list=False,
        undo_force=False,
        offline=False,
        force=False,
        lyrics_providers=None,
        tags_only=True,
        covers_only=False,
        both=False,
        force_covers=False,
        suggest_names=False,
        report=None,
        continuous_track_numbers=False,
        refazer_pausas=False,
        multi_value_tags=False,
        no_multi_tags=False,
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


def test_retroativo_tracktotal_por_disco_sem_continua(tmp_path):
    album, faixas = _album(), _faixas_dois_discos()
    caminho = _flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        caminho,
        {
            "TITLE": "Song",
            "TIDALTRACKID": "201",
            "TIDALALBUMID": "999",
            "TRACKNUMBER": "1",
            "TRACKTOTAL": "11",
            "DISCNUMBER": "2",
        },
        vocabulario=vocabulario_tidal(),
    )
    rc = run(
        cmd_tags(
            _args_tags(DIR=str(tmp_path)),
            directory=str(tmp_path),
            api=_ApiFalsa(album, faixas),
            settings=TidalDLSettings(),
        )
    )
    assert rc == 0
    lidas = ler_tags(caminho)
    # Disco 2 tem 6 faixas: TRACKTOTAL 6 (antes o retroativo gravava 11).
    assert lidas["TRACKNUMBER"] == ["1"] and lidas["TRACKTOTAL"] == ["6"]


def test_retroativo_lista_parcial_preserva_tracktotal(tmp_path):
    album, faixas = _album(), _faixas_dois_discos()
    caminho = _flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        caminho,
        {
            "TITLE": "Song",
            "TIDALTRACKID": "201",
            "TIDALALBUMID": "999",
            "TRACKNUMBER": "1",
            "TRACKTOTAL": "6",
            "DISCNUMBER": "2",
        },
        vocabulario=vocabulario_tidal(),
    )
    rc = run(
        cmd_tags(
            _args_tags(DIR=str(tmp_path)),
            directory=str(tmp_path),
            api=_ApiFalsa(album, faixas[:-1]),
            settings=TidalDLSettings(),
        )
    )
    assert rc == 0
    # Sem lista completa não inventa nem apaga: o 6 existente fica.
    assert ler_tags(caminho)["TRACKTOTAL"] == ["6"]
