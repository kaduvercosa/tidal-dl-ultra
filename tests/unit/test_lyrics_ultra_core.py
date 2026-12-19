"""Composição Tidal + cascata do ultra-core (Fase 1 do núcleo compartilhado).

Sem rede real: a engine de verdade roda com os provedores externos
substituídos por dublês; o BuscadorLetras é testado com engine falsa.
"""

import asyncio
from types import SimpleNamespace

from fakes import jresp, make_client
from tidal_dl.settings import TidalDLSettings

from tidal_dl import lyrics as ly


def _run(c):
    return asyncio.run(c)


class _EngineFalsa:
    def __init__(self, candidata=None, erro=None):
        self.candidata = candidata
        self.erro = erro
        self.chamadas = []

    def buscar(self, resposta, artist, title, album, isrc, duration):
        self.chamadas.append((resposta, artist, title, album, isrc, duration))
        if self.erro:
            raise self.erro
        return self.candidata

    def close(self):
        pass


def _candidata(texto="[00:01.00] la", fonte="LRCLIB"):
    return SimpleNamespace(text=texto, source=fonte, synchronized=True, bilingual=False, language="unknown")


def test_sem_fallback_so_tidal():
    buscador = ly.BuscadorLetras(engine=_EngineFalsa(_candidata()))
    resultado = _run(
        buscador.buscar(
            resposta_tidal={"lyrics": "plana", "subtitles": "[00:01.00] la"},
            artist="A",
            title="T",
            fallback=False,
        )
    )
    assert (resultado.plain, resultado.lrc, resultado.source) == (
        "plana",
        "[00:01.00] la",
        "Tidal",
    )


def test_cascata_entrega_sincronizada_e_plana_derivada():
    engine = _EngineFalsa(_candidata("[00:01.00] oi\n[00:02.00] tchau", "BiniLyrics"))
    buscador = ly.BuscadorLetras(engine=engine)
    resultado = _run(
        buscador.buscar(
            resposta_tidal={},
            artist="A",
            title="T",
            album="Alb",
            isrc="BR123",
            duration=200,
        )
    )
    assert resultado.source == "BiniLyrics"
    assert resultado.lrc.startswith("[00:01.00]")
    assert resultado.plain == "oi\ntchau"
    assert engine.chamadas[0][4:] == ("BR123", 200)


def test_plana_do_tidal_e_reserva_quando_cascata_nao_acha():
    buscador = ly.BuscadorLetras(engine=_EngineFalsa(None))
    resultado = _run(
        buscador.buscar(
            resposta_tidal={"lyrics": "só plana"},
            artist="A",
            title="T",
        )
    )
    assert (resultado.plain, resultado.lrc, resultado.source) == (
        "só plana",
        None,
        "Tidal",
    )


def test_reserva_plana_lrclib_quando_nada_mais_acha():
    def handler(method, url, params, data, headers):
        if url == ly.MXM_TOKEN_URL:
            return jresp({"message": {"header": {"status_code": 401}}}, 401)
        assert url == ly.LRCLIB_URL
        return jresp({"plainLyrics": "letra de reforco", "syncedLyrics": ""})

    client, _ = make_client(handler)
    buscador = ly.BuscadorLetras(http=client, engine=_EngineFalsa(None))
    resultado = _run(buscador.buscar(resposta_tidal={}, artist="A", title="T"))
    assert (resultado.plain, resultado.source) == ("letra de reforco", "LRCLIB")


def test_cascata_quebrada_nao_derruba_e_cai_para_reserva():
    buscador = ly.BuscadorLetras(engine=_EngineFalsa(erro=RuntimeError("boom")))
    resultado = _run(
        buscador.buscar(
            resposta_tidal={"lyrics": "plana"},
            artist="A",
            title="T",
        )
    )
    assert resultado.plain == "plana" and resultado.source == "Tidal"


def test_opcoes_de_settings():
    st = TidalDLSettings(
        lyrics_providers="musixmatch, lrclib", lyrics_word_sync=True, lyrics_translation_lang=""
    )
    opcoes = ly.opcoes_de_settings(st)
    assert opcoes.lyrics_providers == ("musixmatch", "lrclib")
    assert opcoes.lyrics_word_sync is True
    assert opcoes.lyrics_translation_lang == ""
    # Nome inválido no config não derruba: volta para "todos".
    st.lyrics_providers = "inexistente"
    assert ly.opcoes_de_settings(st).lyrics_providers == ()


def _engine_real(monkeypatch, **settings):
    engine = ly._criar_engine(TidalDLSettings(**settings), session=object())
    chamadas = []
    for nome in engine.PROVIDERS:
        if nome == "_provider_tidal":
            continue
        monkeypatch.setattr(
            engine,
            nome,
            lambda query, nome=nome: chamadas.append(nome) or None,
        )
    return engine, chamadas


def test_engine_tidal_e_primeiro_provedor(monkeypatch):
    engine, chamadas = _engine_real(monkeypatch, lyrics_translation_lang="")
    assert engine.PROVIDERS[0] == "_provider_tidal"
    assert "_provider_qobuz" not in engine.PROVIDERS
    candidata = engine.buscar(
        {"lyrics": "la", "subtitles": "[00:01.00] la"},
        "A",
        "T",
        "Alb",
    )
    assert candidata.source == "Tidal"
    assert chamadas == []  # achou no Tidal: cascata nem foi consultada
    engine.close()


def test_engine_sem_letra_do_tidal_percorre_cascata(monkeypatch):
    engine, chamadas = _engine_real(monkeypatch, lyrics_translation_lang="")
    assert engine.buscar({}, "A", "T", "Alb") is None
    assert chamadas == [n for n in engine.PROVIDERS if n != "_provider_tidal"]
    engine.close()


def test_engine_traducao_bilingue_vence_reserva_do_tidal(monkeypatch):
    engine, _ = _engine_real(monkeypatch)  # tradução pt por padrão
    bilingue = _candidata("[00:01.00] la\n[00:01.00] (tradução)", "Musixmatch")
    bilingue.bilingual = True
    monkeypatch.setattr(engine, "_provider_musixmatch", lambda query: bilingue)
    candidata = engine.buscar(
        {"subtitles": "[00:01.00] la"},
        "A",
        "T",
        "Alb",
    )
    assert candidata.source == "Musixmatch" and candidata.bilingual
    engine.close()


def test_engine_sem_bilingue_entrega_reserva_do_tidal(monkeypatch):
    engine, _ = _engine_real(monkeypatch)
    candidata = engine.buscar(
        {"subtitles": "[00:01.00] la"},
        "A",
        "T",
        "Alb",
    )
    assert candidata.source == "Tidal"
    engine.close()
