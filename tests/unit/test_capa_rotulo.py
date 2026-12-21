"""Rótulo da capa: aviso único de reuso, sem repetir por faixa."""

import asyncio

from scenario import Scenario


def run(coro):
    return asyncio.run(coro)


def test_album_avisa_capa_reutilizada_uma_vez(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=3, og_cover=False)
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert res.ok
    assert out.count("Capa do álbum reutilizada em todas as faixas") == 1
    assert "capa Tidal" not in out
    assert "capa Apple" not in out


def test_playlist_avisa_capa_reutilizada_uma_vez_por_album(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=3, og_cover=False)
    res = run(sc.downloader().download_playlist("pl-1"))
    out = capsys.readouterr().out
    assert res.ok
    assert out.count("Capa reutilizada do álbum Alb") == 1
    assert "capa Tidal" not in out
    assert "capa Apple" not in out


def test_faixa_avulsa_mantem_rotulo_da_capa(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=1, og_cover=False)
    res = run(sc.downloader().download_track(1))
    out = capsys.readouterr().out
    assert res.ok
    assert "capa Tidal" in out
    assert "reutilizada" not in out
