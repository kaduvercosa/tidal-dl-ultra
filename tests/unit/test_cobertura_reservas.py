"""Cobertura real dos módulos de reserva/apoio (auditoria 2026-12-24).

Testes de comportamento (não de linha): sugestão de nomes com vírgula,
gênero, relatório da biblioteca, favoritos, playlist de outra
plataforma e shim de certeza da Apple.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit


def test_name_suggest_par_sempre_junto_e_protegido(tmp_path):
    from tidal_dl.auxiliares.name_suggest import (
        config_line,
        read_artist_lists,
        suggest_from_lists,
    )

    arquivos = [[["Tyler", "The Creator"]]] * 5 + [[["Solo"]]] * 3
    sugestoes = suggest_from_lists(arquivos)
    assert sugestoes == [{"name": "Tyler, The Creator", "files": 5}]
    assert suggest_from_lists(arquivos, protected=["tyler, the creator"]) == []
    # Par que também aparece separado não é nome com vírgula.
    mistos = [[["A", "B"]]] * 4 + [[["A"]]] * 4
    assert suggest_from_lists(mistos) == []
    linha = config_line(["Earth, Wind & Fire"], sugestoes)
    assert linha == "artists_with_comma = Earth, Wind & Fire; Tyler, The Creator"
    assert read_artist_lists(str(tmp_path / "nada.flac")) == []


def test_generos_validos_e_modelos():
    from tidal_dl.api.genre_lookup import _generos_modelos, generos_validos

    assert generos_validos("Rock, Pop, rock, Unknown, None, ") == ["Rock", "Pop"]
    assert generos_validos(["Jazz", "jazz", ""]) == ["Jazz"]
    assert generos_validos(None) == []
    faixa = SimpleNamespace(genres=["Rock"])
    album = SimpleNamespace(genres=["rock", "Pop"])
    assert _generos_modelos(faixa, album) == ["Rock", "Pop"]


def test_library_report_diagnose_resumo_csv_html(tmp_path):
    from tidal_dl.biblioteca.library_report import (
        diagnose,
        summarize,
        to_csv,
        to_html,
        write_report,
    )

    campos = {
        "artist": "A",
        "albumartist": "A",
        "album": "Álbum",
        "title": "Faixa",
        "date": "2024",
        "tracknumber": "1",
        "isrc": "BRXXX2400001",
    }
    assert diagnose(campos, "123", "456", True, (1000, 1000), True) == []
    problemas = diagnose({}, "", "abc", False, None, False)
    assert "no_cover" in problemas and "no_track_id" in problemas
    assert "bad_album_id" in problemas and "no_lyrics" in problemas
    assert "small_cover" in diagnose(campos, "1", "2", True, (100, 100))
    assert "bad_shape_cover" in diagnose(campos, "1", "2", True, (1000, 500))

    registro = {
        "path": str(tmp_path / "a.flac"),
        "folder": str(tmp_path),
        "file": "a.flac",
        "artist": "A <b>",
        "album": "Álbum",
        "title": "Faixa",
        "cover": (1000, 1000),
        "track_id": "123",
        "album_id": "456",
        "issues": ["no_lyrics"],
    }
    resumo = summarize([registro])
    assert resumo["total"] == 1 and resumo["with_issues"] == 1
    assert "a.flac" in to_csv([registro], root=str(tmp_path))
    html = to_html([registro], root=str(tmp_path))
    assert "A &lt;b&gt;" in html and "Relatório da biblioteca" in html
    destino = write_report([registro], str(tmp_path / "rel.html"), root=str(tmp_path))
    assert __import__("os").path.isfile(destino)
    destino_csv = write_report([registro], str(tmp_path / "rel.csv"), root=str(tmp_path))
    assert destino_csv.endswith(".csv")


def test_favorites_extract_e_pick():
    from tidal_dl.biblioteca.favorites_sync import extract_album_data, pick_download_targets

    entrada = {
        "item": {
            "id": 42,
            "title": "Álbum",
            "artist": {"name": "Artista"},
            "numberOfTracks": 10,
        }
    }
    dados = extract_album_data(entrada)
    assert dados and dados["source_album_id"] == "42"
    assert extract_album_data({}) is None
    assert extract_album_data({"item": {"title": "sem id"}}) is None
    with pytest.raises(ValueError):
        pick_download_targets([], limit=0)


def test_platform_fetcher_identificar_e_parse(monkeypatch):
    from tidal_dl.playlists import platform_fetcher as pf

    assert pf.identificar("https://www.deezer.com/br/playlist/12345") == ("deezer", "12345")
    plataforma, _id = pf.identificar(
        "https://listenbrainz.org/playlist/123e4567-e89b-12d3-a456-426614174000/"
    )
    assert plataforma == "listenbrainz"
    with pytest.raises(ValueError, match="Spotify"):
        pf.identificar("https://open.spotify.com/playlist/abc")
    with pytest.raises(ValueError, match="não reconhecido"):
        pf.identificar("https://exemplo.com/x")

    async def falso_json(url, params=None, *, proxy=""):
        if "listenbrainz" in url:
            return {
                "playlist": {
                    "title": "Minha",
                    "track": [{"title": "Faixa", "creator": "Artista"}, {"title": ""}],
                }
            }
        return {
            "title": "Deezer",
            "tracks": {"data": [{"title": "Outra", "artist": {"name": "Alguém"}}]},
        }

    monkeypatch.setattr(pf, "_obter_json", falso_json)
    lb = asyncio.run(pf._listenbrainz("x"))
    assert lb["tracks"] == [{"artist": "Artista", "title": "Faixa"}]
    dz = asyncio.run(pf._deezer("123"))
    assert dz["tracks"][0]["title"] == "Outra"


def test_apple_certeza_shim():
    from tidal_dl.apple import certeza

    assert certeza.modo() in {"estrito", "permissivo", "desligado"}
    assert isinstance(certeza.estrito_ativo(), bool)
    assert certeza.veto_artista("Artista", "Artista") is None
