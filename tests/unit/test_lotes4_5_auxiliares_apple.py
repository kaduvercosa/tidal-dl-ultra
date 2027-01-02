"""Lotes 4/5 da paridade: capa Apple, auxiliares e MusicBrainz no Tidal.

Tudo offline: o backend falso do Scenario também responde pela Apple
(itunes/mzstatic) e pelo MusicBrainz, como responderia a rede real.
"""

import asyncio
import json
import os
from pathlib import Path

import fakes
import pytest
from scenario import Scenario
from tidal_dl.models import Video
from tidal_dl.settings import TidalDLSettings
from tidal_dl.tags_cmd import _buscar_capa_apple, _buscar_genero_apple

from tidal_dl import apple_links

CAPA_APPLE = b"\xff\xd8\xff" + b"A" * 60


def run(c):
    return asyncio.run(c)


@pytest.fixture(autouse=True)
def _registro_apple_limpo():
    # O registro de links é global do processo (como no qobuz): sem limpar,
    # um teste vazaria links Apple p/ os seguintes.
    apple_links.limpar_registro()
    yield
    apple_links.limpar_registro()


def _faixa_apple(numero):
    return {
        "wrapperType": "track",
        "kind": "song",
        "artistName": "Art",
        "collectionName": "Alb",
        "trackName": f"Song{numero}",
        "artworkUrl100": "https://is1.mzstatic.com/image/thumb/a/100x100bb.jpg",
        "collectionId": 111,
        "trackId": 220 + numero,
        "trackViewUrl": f"https://music.apple.com/br/album/alb/111?i={220 + numero}&uo=4",
        "collectionViewUrl": "https://music.apple.com/br/album/alb/111?uo=4",
        "trackNumber": numero,
        "discNumber": 1,
        "trackCount": 2,
        "primaryGenreName": "Rock",
    }


def _com_apple(sc, faixas_apple=None):
    """Backend do Scenario + Apple falsa (lookup/busca e CDN da capa)."""
    original = sc.handler
    faixas = faixas_apple if faixas_apple is not None else [_faixa_apple(1), _faixa_apple(2)]

    def handler(method, url, params, data, headers):
        if "mzstatic.com" in url:
            return fakes.Response(200, {}, CAPA_APPLE)
        if "itunes.apple.com" in url or "music.apple.com" in url:
            return fakes.jresp({"resultCount": len(faixas), "results": faixas})
        return original(method, url, params, data, headers)

    sc.backend.handler = handler
    return sc


def _capturar_tags(monkeypatch):
    from tidal_dl import metadata

    capturadas = []
    original = metadata.tag_file

    def fake_tag_file(path, tags, cover=None, settings=None, **_kw):
        capturadas.append((path, dict(tags), cover))
        # Grava de verdade: a auditoria final relê tags/capa do arquivo.
        return original(path, tags, cover=cover, settings=settings, **_kw)

    monkeypatch.setattr("tidal_dl.metadata.tag_file", fake_tag_file)
    return capturadas


def test_album_capa_apple_links_e_auxiliares(tmp_path, monkeypatch):
    apple_links.limpar_registro()
    sc = _com_apple(Scenario(tmp_path, lyrics=False))
    tags = _capturar_tags(monkeypatch)
    downloader = sc.downloader()
    res = run(downloader.download_album(10))
    assert res.ok
    assert len(downloader._apple_cache) == 1  # a busca é compartilhada pelo álbum
    pasta = res.folder
    # Capa solta é a da Apple; tags dizem a origem e trazem os links.
    assert Path(os.path.join(pasta, "cover.jpg")).read_bytes() == CAPA_APPLE
    assert tags and all(t[1]["COVER_SOURCE"] == "Apple/iTunes" for t in tags)
    assert all(t[1]["GENRE"] == "Rock" for t in tags)
    assert all(t[2] == CAPA_APPLE for t in tags)
    # Ordem de conclusão varia no paralelo/pipeline: cada faixa traz o
    # link dela (221 p/ Song1, 222 p/ Song2), não o da vizinha.
    por_titulo = {t[1]["TITLE"].replace(" 🅴", ""): t[1]["COMMENT"] for t in tags}
    assert set(por_titulo) == {"Song1", "Song2"}
    for numero in (1, 2):
        comentario = por_titulo[f"Song{numero}"]
        assert "Capa: Apple/iTunes" in comentario
        assert f"Faixa Apple Music: https://music.apple.com/br/album/alb/111?i={220 + numero}" in comentario
        assert "Álbum Apple Music: https://music.apple.com/br/album/alb/111" in comentario
    # Auxiliares iguais aos do qobuz.
    tracklist = Path(os.path.join(pasta, "Alb - Tracklist.txt")).read_text(encoding="utf-8")
    assert "ÁLBUM : Alb" in tracklist and "[01] Song1" in tracklist
    report = json.loads(Path(os.path.join(pasta, ".report.json")).read_text(encoding="utf-8"))
    assert report["tipo"] == "album" and report["identificacao"]["id"] == "10"
    assert report["progresso"]["resumo"]["concluidas"] == 2
    assert "Alb" in Path(os.path.join(pasta, "report.html")).read_text(encoding="utf-8")
    indice = [
        json.loads(linha)
        for linha in Path(tmp_path / "collection_index.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert indice[-1]["album_id"] == "10"
    assert indice[-1]["url"] == "https://tidal.com/album/10"
    assert indice[-1]["caminho"] == os.path.abspath(pasta)


def test_genero_apple_sem_baixar_imagem_no_modo_tags(tmp_path):
    sc = _com_apple(Scenario(tmp_path, lyrics=False))
    downloader = sc.downloader()
    album = run(downloader.api.get_album(10))
    faixas = run(downloader.api.get_album_tracks(10))
    genero = run(_buscar_genero_apple(downloader.api, album, faixas[0], faixas))
    assert genero == "Rock"
    assert faixas[0].genres == ["Rock"]
    assert album.genres == []
    assert not any(chamada[0] == "GET" and "mzstatic.com" in chamada[1] for chamada in sc.backend.calls)


def test_og_cover_desligado_mantem_capa_tidal_e_permite_genero_apple(tmp_path, monkeypatch):
    sc = _com_apple(Scenario(tmp_path, lyrics=False, og_cover=False))
    tags = _capturar_tags(monkeypatch)
    res = run(sc.downloader().download_album(10))
    assert res.ok
    # O catálogo Apple pode fornecer gênero, mas o fluxo não baixa sua arte.
    assert any("itunes.apple.com" in c[1] for c in sc.backend.calls)
    assert not any(c[0] == "GET" and "mzstatic.com" in c[1] for c in sc.backend.calls)
    assert tags and all(t[1]["COVER_SOURCE"] == "Tidal" for t in tags)
    assert all(t[1]["GENRE"] == "Rock" for t in tags)
    assert "Apple Music" not in tags[0][1]["COMMENT"]
    assert Path(os.path.join(res.folder, "cover.jpg")).read_bytes() != CAPA_APPLE


def test_apple_recusada_cai_para_capa_do_tidal(tmp_path, monkeypatch):
    # Mesmo nome/artista, mas a lista de faixas da Apple é outra edição:
    # a prova de identidade (lista de faixas) recusa.
    outra = [dict(_faixa_apple(1), trackName="Outra1"), dict(_faixa_apple(2), trackName="Outra2")]
    sc = _com_apple(Scenario(tmp_path, lyrics=False), faixas_apple=outra)
    tags = _capturar_tags(monkeypatch)
    res = run(sc.downloader().download_album(10))
    assert res.ok
    assert tags and all(t[1]["COVER_SOURCE"] == "Tidal" for t in tags)
    assert Path(os.path.join(res.folder, "cover.jpg")).read_bytes() != CAPA_APPLE


def test_busca_apple_remove_video_album_e_ignora_videos(tmp_path, monkeypatch):
    sc = Scenario(tmp_path, lyrics=False)
    album = run(sc.api.get_album(10))
    album.title = "Hurry Up Tomorrow (Video Album)"
    album.number_of_tracks = 4
    faixas = run(sc.api.get_album_tracks(10))
    video = Video.from_dict({"id": 901, "title": "Clipe", "volumeNumber": 2, "trackNumber": 3})
    capturado = {}

    async def capturar(**kwargs):
        capturado.update(kwargs)
        return None, None, "não encontrada"

    monkeypatch.setattr("tidal_dl.downloader.get_apple_hq_cover", capturar)
    downloader = sc.downloader()
    assert run(downloader._capa_apple_buscar(album, None, [*faixas, video])) is None
    esperadas = [faixa.full_title for faixa in faixas]
    assert capturado["album"] == "Hurry Up Tomorrow"
    assert capturado["album_tracks"] == esperadas
    assert capturado["album_track_count"] == len(faixas) + 1
    assert capturado["album_video_count"] == 1
    assert album.title == "Hurry Up Tomorrow (Video Album)"

    capturado.clear()
    assert run(downloader._capa_apple_buscar(album, None, [video])) is None
    assert capturado["album_tracks"] is None
    assert capturado["album_track_count"] is None
    assert not capturado["deep_album_search"]

    capturado.clear()
    monkeypatch.setattr("tidal_dl.apple_cover.get_apple_hq_cover", capturar)
    assert run(_buscar_capa_apple(sc.api, album, None, [*faixas, video]))[0] is None
    assert capturado["album"] == "Hurry Up Tomorrow"
    assert capturado["album_tracks"] == esperadas
    assert capturado["album_track_count"] == len(faixas) + 1
    assert capturado["album_video_count"] == 1

    capturado.clear()
    assert run(_buscar_genero_apple(sc.api, album, None, [*faixas, video])) == ""
    assert capturado["album"] == "Hurry Up Tomorrow"
    assert capturado["album_tracks"] == esperadas
    assert capturado["album_track_count"] == len(faixas) + 1
    assert capturado["album_video_count"] == 1


def test_no_credits_desliga_tracklist_mas_report_fica(tmp_path):
    sc = Scenario(tmp_path, lyrics=False, no_credits=True, og_cover=False)
    res = run(sc.downloader().download_album(10))
    assert res.ok
    assert not os.path.exists(os.path.join(res.folder, "Alb - Tracklist.txt"))
    assert os.path.isfile(os.path.join(res.folder, ".report.json"))
    assert os.path.isfile(os.path.join(res.folder, "report.html"))


def test_playlist_tem_report(tmp_path):
    sc = Scenario(tmp_path, lyrics=False, og_cover=False)
    res = run(sc.downloader().download_playlist("pl-1"))
    assert res.ok
    report = json.loads(Path(os.path.join(res.folder, ".report.json")).read_text(encoding="utf-8"))
    assert report["tipo"] == "playlist"
    assert report["progresso"]["resumo"]["concluidas"] == 2
    assert os.path.isfile(os.path.join(res.folder, "report.html"))


def test_musicbrainz_opt_in_grava_ids(tmp_path, monkeypatch):
    sc = Scenario(tmp_path, lyrics=False, og_cover=False, musicbrainz=True)
    original = sc.handler
    chamadas = []

    def handler(method, url, params, data, headers):
        if "musicbrainz.org" in url:
            chamadas.append((url, headers))
            isrc = (params.get("query") or "").removeprefix("isrc:")
            numero = isrc[-1]
            return fakes.jresp(
                {
                    "count": 1,
                    "recordings": [
                        {
                            "id": f"rec-{numero}",
                            "title": f"Song{numero}",
                            "artist-credit": [{"name": "Art", "artist": {"id": "art-1", "name": "Art"}}],
                            "releases": [{"id": "rel-1", "title": "Alb", "barcode": "999"}],
                        }
                    ],
                }
            )
        return original(method, url, params, data, headers)

    sc.backend.handler = handler
    tags = _capturar_tags(monkeypatch)
    res = run(sc.downloader().download_album(10))
    assert res.ok and len(chamadas) == 2
    assert all(t[1]["MUSICBRAINZ_ALBUMID"] == "rel-1" for t in tags)
    assert all(t[1]["MUSICBRAINZ_ARTISTID"] == "art-1" for t in tags)
    assert {t[1]["MUSICBRAINZ_TRACKID"] for t in tags} == {"rec-1", "rec-2"}


def test_musicbrainz_desligado_nao_consulta(tmp_path, monkeypatch):
    sc = Scenario(tmp_path, lyrics=False, og_cover=False)
    tags = _capturar_tags(monkeypatch)
    res = run(sc.downloader().download_album(10))
    assert res.ok
    assert not any("musicbrainz.org" in c[1] for c in sc.backend.calls)
    assert all("MUSICBRAINZ_TRACKID" not in t[1] for t in tags)


def test_config_e_flags_das_chaves_novas(tmp_path):
    # Defaults iguais aos do qobuz e round-trip pelo config.ini.
    settings = TidalDLSettings(directory=str(tmp_path))
    assert (settings.og_cover, settings.no_credits, settings.musicbrainz) == (True, False, False)
    caminho = str(tmp_path / "config.ini")
    settings.og_cover = False
    settings.musicbrainz = True
    settings.save(caminho)
    texto = Path(caminho).read_text(encoding="utf-8")
    assert "og_cover = false" in texto and "musicbrainz = true" in texto
    assert "no_credits = false" in texto
    # Flags nos comandos de download.
    from tidal_dl import commands

    parser = commands.build_parser()
    args = parser.parse_args(
        ["dl", "https://tidal.com/album/10", "--og-cover", "--no-credits", "--musicbrainz"]
    )
    aplicadas = TidalDLSettings(directory=str(tmp_path))
    aplicadas.apply_args(args)
    assert aplicadas.og_cover and aplicadas.no_credits and aplicadas.musicbrainz
    args = parser.parse_args(["dl", "https://tidal.com/album/10", "--with-credits"])
    aplicadas.apply_args(args)
    assert aplicadas.no_credits is False


def test_stream_apple_repete_apos_429(tmp_path):
    # ultra-core 0.9.2 busca o JSON da Apple em streaming: a política de
    # limite/retry do HttpClient precisa valer também nesse caminho.
    sc = Scenario(tmp_path, lyrics=False)
    chamadas = []

    def handler(method, url, params, data, headers):
        chamadas.append(url)
        if len(chamadas) == 1:
            return fakes.Response(429, {"Retry-After": "0"}, b"")
        return fakes.jresp({"resultCount": 0, "results": []})

    sc.backend.handler = handler
    cliente = sc.downloader()._http_apple

    async def buscar():
        async with cliente.stream(
            "GET", "https://itunes.apple.com/search", params={"term": "x"}, timeout=5
        ) as resp:
            corpo = b""
            async for pedaco in resp.aiter_bytes():
                corpo += pedaco
            return resp.status_code, corpo

    status, corpo = run(buscar())
    assert status == 200
    assert b"resultCount" in corpo
    assert len(chamadas) == 2


def test_shim_nucleo_antigo_sem_album_video_count(monkeypatch):
    """Núcleo publicado antigo recusa a kwarg nova mesmo com None:
    o shim tira o parâmetro e volta ao total só de áudio."""
    import asyncio

    from tidal_dl.apple import cover

    recebidos: list[dict] = []

    async def nucleo_antigo(*args, **kwargs):
        recebidos.append(kwargs)
        return "url", "Apple/iTunes", None

    monkeypatch.setattr(cover._nucleo, "get_apple_hq_cover", nucleo_antigo)
    asyncio.run(cover.get_apple_hq_cover(album_track_count=12, album_video_count=None))
    asyncio.run(cover.get_apple_hq_cover(album_track_count=14, album_video_count=2))
    assert "album_video_count" not in recebidos[0]
    assert recebidos[0]["album_track_count"] == 12
    assert "album_video_count" not in recebidos[1]
    assert recebidos[1]["album_track_count"] == 12
