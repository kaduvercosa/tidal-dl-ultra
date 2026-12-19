"""Prioridade e fallback do enriquecimento de gêneros."""

import asyncio
from types import SimpleNamespace

from tidal_dl.genre_lookup import GenreLookup

from tidal_dl import genre_lookup


def run(coro):
    return asyncio.run(coro)


def _models(track_genres=None, album_genres=None):
    track = SimpleNamespace(id="17", genres=list(track_genres or []))
    album = SimpleNamespace(id="42", genres=list(album_genres or []))
    return track, album


def test_v2_da_faixa_tem_prioridade_sobre_apple(monkeypatch):
    track, album = _models()
    lookup = GenreLookup(object())
    chamadas = []

    async def track_genres(track_id):
        chamadas.append(("track", track_id))
        return ["Hip-Hop"]

    async def album_genres(album_id):
        chamadas.append(("album", album_id))
        return ["Rap"]

    async def apple(*args):
        chamadas.append(("apple",))
        return ["Pop"]

    monkeypatch.setattr(lookup.v2, "get_track_genres", track_genres)
    monkeypatch.setattr(lookup.v2, "get_album_genres", album_genres)
    monkeypatch.setattr(genre_lookup, "_genero_apple", apple)

    assert run(lookup.enrich(track, album)) == ["Hip-Hop"]
    assert track.genres == ["Hip-Hop"]
    assert album.genres == []
    assert chamadas == [("track", "17")]


def test_apple_e_fallback_quando_v2_nao_tem_genero(monkeypatch):
    track, album = _models()
    lookup = GenreLookup(object())
    chamadas = []

    async def sem_genero(_identifier):
        chamadas.append("v2")
        return []

    async def apple(*args):
        chamadas.append("apple")
        return ["Jazz"]

    monkeypatch.setattr(lookup.v2, "get_track_genres", sem_genero)
    monkeypatch.setattr(lookup.v2, "get_album_genres", sem_genero)
    monkeypatch.setattr(genre_lookup, "_genero_apple", apple)

    assert run(lookup.enrich(track, album)) == ["Jazz"]
    assert track.genres == ["Jazz"]
    assert album.genres == []
    assert chamadas == ["v2", "v2", "apple"]


def test_genero_valido_existente_e_preservado_sem_novas_consultas(monkeypatch):
    track, album = _models(track_genres=["Existing"])
    lookup = GenreLookup(object())

    async def nao_deveria_consultar(*args):
        raise AssertionError("gênero existente deve impedir consultas")

    monkeypatch.setattr(lookup.v2, "get_track_genres", nao_deveria_consultar)
    monkeypatch.setattr(lookup.v2, "get_album_genres", nao_deveria_consultar)
    monkeypatch.setattr(genre_lookup, "_genero_apple", nao_deveria_consultar)

    assert run(lookup.enrich(track, album)) == ["Existing"]
    assert track.genres == ["Existing"]
    assert album.genres == []


def test_fill_tidal_nao_dispara_fallback_apple(monkeypatch):
    track, album = _models()
    lookup = GenreLookup(object())

    async def sem_genero(_identifier):
        return []

    async def nao_deveria_consultar(*args):
        raise AssertionError("fill_tidal não pode chamar Apple")

    monkeypatch.setattr(lookup.v2, "get_track_genres", sem_genero)
    monkeypatch.setattr(lookup.v2, "get_album_genres", sem_genero)
    monkeypatch.setattr(genre_lookup, "_genero_apple", nao_deveria_consultar)

    assert run(lookup.fill_tidal(track, album)) == []


def test_apple_fallback_cacheia_album_sem_promover_genero_da_primeira_faixa(monkeypatch):
    track_a, album = _models()
    track_b = SimpleNamespace(id="18", genres=[])
    lookup = GenreLookup(object())
    chamadas_apple = []

    async def sem_genero(_identifier):
        return []

    async def apple(*args):
        chamadas_apple.append(args)
        return ["Jazz"]

    monkeypatch.setattr(lookup.v2, "get_track_genres", sem_genero)
    monkeypatch.setattr(lookup.v2, "get_album_genres", sem_genero)
    monkeypatch.setattr(genre_lookup, "_genero_apple", apple)

    async def consultar_duas_faixas():
        return await lookup.enrich(track_a, album), await lookup.enrich(track_b, album)

    assert run(consultar_duas_faixas()) == (["Jazz"], ["Jazz"])
    assert track_a.genres == ["Jazz"]
    assert track_b.genres == ["Jazz"]
    assert album.genres == []
    assert len(chamadas_apple) == 1
