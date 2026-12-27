"""Capa: uma busca por álbum, playlist agrupada, avulsa só a dela.

Contagem pelas chamadas do backend falso; capa lenta não serializa o
início do áudio (pipeline) e o fallback Apple->Tidal é único.
"""

import asyncio

import fakes
from scenario import Scenario


def run(coro):
    return asyncio.run(coro)


def _buscas_capa(sc, trecho="resources.tidal.com/images"):
    return [c for c in sc.backend.calls if trecho in str(c[1])]


def test_album_busca_capa_uma_vez_para_todas_as_faixas(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=4, og_cover=False, lyrics=False)
    res = run(sc.downloader().download_album(10))
    assert res.ok
    assert len(_buscas_capa(sc)) == 1
    out = capsys.readouterr().out
    assert out.count("Capa do álbum reutilizada em todas as faixas") == 1
    assert "Capa\n" not in out  # sem ramo Capa na árvore (igual ao qobuz)


def test_faixa_avulsa_busca_so_a_dela(tmp_path):
    sc = Scenario(tmp_path, tracks=3, og_cover=False, lyrics=False)
    res = run(sc.downloader().download_track(2))
    assert res.ok
    assert len(_buscas_capa(sc)) == 1


class _PlaylistDoisAlbuns(Scenario):
    """Playlist com 2 álbuns intercalados (capas diferentes)."""

    def track_json(self, t, album=None):
        dados = super().track_json(t, album=album)
        album_id = album or (10 if t % 2 else 20)
        dados["album"] = {
            "id": album_id,
            "title": f"Alb{album_id}",
            "cover": "aa-bb-cc" if album_id == 10 else "dd-ee-ff",
            "videoCover": "dd-ee-ff",
        }
        return dados

    def handler(self, method, url, params, data, headers):
        if "/playlists/" in url and url.endswith("/items"):
            return fakes.jresp(
                {
                    "items": [{"type": "track", "item": self.track_json(t)} for t in range(1, self.n + 1)],
                    "totalNumberOfItems": self.n,
                }
            )
        if "/albums/20" in url:
            return fakes.jresp(
                {
                    "id": 20,
                    "title": "Alb20",
                    "artist": {"id": 1, "name": "Art"},
                    "artists": [{"id": 1, "name": "Art", "type": "MAIN"}],
                    "releaseDate": "2020-01-02",
                    "numberOfTracks": 2,
                    "numberOfVolumes": 1,
                    "cover": "dd-ee-ff",
                    "videoCover": "dd-ee-ff",
                    "audioQuality": self.quality,
                    "upc": "888",
                    "type": "ALBUM",
                }
            )
        return super().handler(method, url, params, data, headers)


def test_playlist_dois_albuns_intercalados_duas_buscas(tmp_path, capsys):
    sc = _PlaylistDoisAlbuns(tmp_path, tracks=4, og_cover=False, lyrics=False)
    for lado in (80, 160, 320, 640, 750, 1080, 1280):
        sc.backend.files[f"https://resources.tidal.com/images/dd/ee/ff/{lado}x{lado}.jpg"] = (
            b"\xff\xd8\xff" + b"d" * 40
        )
    res = run(sc.downloader().download_playlist("pl-1"))
    assert res.ok
    assert len(_buscas_capa(sc)) == 2  # uma por álbum, mesmo intercalado
    out = capsys.readouterr().out
    assert out.count("Capa reutilizada do álbum") == 2


def test_fallback_apple_para_tidal_uma_vez(tmp_path, monkeypatch):
    sc = Scenario(tmp_path, tracks=3, og_cover=True, lyrics=False)
    chamadas = []

    async def sem_apple(*args, **kwargs):
        chamadas.append(1)
        return None

    monkeypatch.setattr("tidal_dl.downloader.get_apple_hq_cover", sem_apple)
    res = run(sc.downloader().download_album(10))
    assert res.ok
    assert len(chamadas) == 1  # busca Apple única por álbum
    assert len(_buscas_capa(sc)) == 1  # fallback Tidal único


def test_capa_lenta_nao_serializa_inicio_do_audio(tmp_path):
    sc = Scenario(tmp_path, tracks=2, og_cover=False, lyrics=False)
    downloader = sc.downloader()
    liberar = asyncio.Event()
    capa_original = downloader._capa_com_origem

    async def capa_lenta(*args, **kwargs):
        await liberar.wait()
        return await capa_original(*args, **kwargs)

    downloader._capa_com_origem = capa_lenta

    async def cenario():
        tarefa = asyncio.ensure_future(downloader.download_album(10))
        # O áudio começa (playback/segmentos pedidos) com a capa presa.
        for _ in range(200):
            if any("cdn/" in str(c[1]) for c in sc.backend.calls):
                break
            await asyncio.sleep(0.01)
        assert any("cdn/" in str(c[1]) for c in sc.backend.calls)
        assert not tarefa.done()
        liberar.set()
        return await tarefa

    res = run(cenario())
    assert res.ok
    assert len(_buscas_capa(sc)) == 1
