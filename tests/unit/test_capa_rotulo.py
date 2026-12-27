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


def test_faixa_avulsa_nao_espera_capa_nem_avisa_reuso(tmp_path, capsys):
    # A largada não espera a capa (pipeline): sem prometer origem no
    # anúncio se ela ainda não chegou. A capa entra nas tags/COMMENT
    # e a avulsa nunca avisa "reutilizada".
    sc = Scenario(tmp_path, tracks=1, og_cover=False)
    res = run(sc.downloader().download_track(1))
    out = capsys.readouterr().out
    assert res.ok
    assert "reutilizada" not in out
    arquivos = list((tmp_path / "music").rglob("*.flac"))
    assert len(arquivos) == 1
    from mutagen.flac import FLAC

    audio = FLAC(arquivos[0])
    assert audio.pictures  # capa embutida chegou pelo pós
    comentario = " ".join(audio.get("COMMENT") or [])
    assert "Capa" in comentario and "Tidal" in comentario
