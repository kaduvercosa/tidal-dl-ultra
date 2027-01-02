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


def test_plana_do_tidal_nunca_e_reserva():
    buscador = ly.BuscadorLetras(engine=_EngineFalsa(None))
    resultado = _run(
        buscador.buscar(
            resposta_tidal={"lyrics": "só plana"},
            artist="A",
            title="T",
        )
    )
    assert (resultado.plain, resultado.lrc, resultado.source) == ("", None, "")


def test_plana_lrclib_nunca_entra():
    def handler(method, url, params, data, headers):
        if url == ly.MXM_TOKEN_URL:
            return jresp({"message": {"header": {"status_code": 401}}}, 401)
        assert url == ly.LRCLIB_URL
        return jresp({"plainLyrics": "letra de reforco", "syncedLyrics": ""})

    client, _ = make_client(handler)
    buscador = ly.BuscadorLetras(http=client, engine=_EngineFalsa(None))
    resultado = _run(buscador.buscar(resposta_tidal={}, artist="A", title="T"))
    assert (resultado.plain, resultado.source) == ("", "")


def test_cascata_quebrada_nao_derruba_nem_aceita_plana():
    buscador = ly.BuscadorLetras(engine=_EngineFalsa(erro=RuntimeError("boom")))
    resultado = _run(
        buscador.buscar(
            resposta_tidal={"lyrics": "plana"},
            artist="A",
            title="T",
        )
    )
    assert resultado.plain == "" and resultado.source == ""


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


def test_overrides_da_engine_aceitam_assinatura_do_nucleo():
    """Override divergente quebra a cascata (mesma classe do qobuz).

    O núcleo chama os métodos pelo nome/posição da assinatura dele
    (``_provedor_pode_melhorar(provider, teto, tipo, forcar, classe)``,
    ``_deliver(..., lyrics_separate_translation=, forcar=)``): todo
    override da subclasse tem de aceitar todos os parâmetros da base
    instalada (ou ``**kwargs``). ``__init__`` é a exceção declarada:
    só ``_criar_engine`` o chama, com as opções do tidal.
    """
    import inspect

    from ultra_core.letras.engine import LyricsEngine

    engine = ly._criar_engine(TidalDLSettings(), session=object())
    try:
        for nome, metodo in vars(type(engine)).items():
            if nome == "__init__" or nome not in vars(LyricsEngine):
                continue
            if not callable(metodo):
                continue
            parametros = inspect.signature(metodo).parameters
            if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parametros.values()):
                continue
            da_base = set(inspect.signature(getattr(LyricsEngine, nome)).parameters)
            assert da_base <= set(parametros), f"{nome}: faltam {da_base - set(parametros)}"
        # _provedor_pode_melhorar não é override: herdado, assinatura nova.
        assert "_provedor_pode_melhorar" not in vars(type(engine))
        # Núcleo publicado antigo ainda sem ``classe``: chama só com
        # os parâmetros que a base instalada declara.
        args = ("_provider_tidal", 5, "", False, None)
        n = len(inspect.signature(LyricsEngine._provedor_pode_melhorar).parameters) - 1
        assert engine._provedor_pode_melhorar(*args[:n])
    finally:
        engine.close()


def test_deliver_aceita_kwargs_do_nucleo_novo():
    """Entrega do núcleo novo passa layout/force por nome: sem TypeError."""
    engine = ly._criar_engine(TidalDLSettings(), session=object())
    try:
        candidata = _candidata()
        resultado = {}
        ok = engine._deliver(
            "",
            candidata,
            resultado,
            True,
            False,
            False,
            save_ttml=False,
            destinos=None,
            lyrics_separate_translation=True,
            forcar=True,
        )
        assert ok and resultado["success"] and resultado["source"] == "LRCLIB"
        assert resultado["lyrics_separate_translation"] is True
        assert engine.candidata is candidata
    finally:
        engine.close()


def test_deliver_clone_novo_e_velho_layout_booleano_e_chave():
    """Foto: núcleo novo x tidal velho quebrava em lyrics_separate_translation."""
    engine = ly._criar_engine(TidalDLSettings(), session=object())
    try:
        # Núcleo novo: compat booleana + kwarg futuro desconhecido.
        resultado = {}
        assert engine._deliver(
            "",
            _candidata(),
            resultado,
            lyrics_separate_translation=True,
            forcar=True,
            kwarg_do_futuro=123,
        )
        assert resultado["lyrics_translation_layout"] == "separadas"
        assert resultado["lyrics_separate_translation"] is True
        # Chave de layout explícita vence a compat booleana.
        resultado = {}
        assert engine._deliver(
            "",
            _candidata(),
            resultado,
            lyrics_separate_translation=True,
            lyrics_translation_layout="juntas",
        )
        assert resultado["lyrics_translation_layout"] == "juntas"
        assert resultado["lyrics_separate_translation"] is False
        # Núcleo velho: só o básico, sem nenhum dos nomes novos.
        resultado = {}
        assert engine._deliver("", _candidata(), resultado, True, False)
        assert resultado["success"] and resultado["lyrics_separate_translation"] is False
    finally:
        engine.close()


def test_buscar_filtra_kwargs_pela_assinatura_do_nucleo():
    """Clone velho não recebe nome novo; clone novo recebe os dois layouts."""
    engine = ly._criar_engine(TidalDLSettings(lyrics_translation_layout="separadas"), session=object())
    try:
        recebidos = {}

        def fetch_velho(file_path, artist, track, album, isrc=None, duration=None, quiet=False):
            recebidos.update(isrc=isrc, duration=duration, quiet=quiet)

        engine.fetch_and_inject = fetch_velho
        engine.buscar({"subtitles": "[00:01.00] la"}, "A", "T", "Alb", isrc="I1", duration=10)
        assert recebidos == {"isrc": "I1", "duration": 10, "quiet": True}

        def fetch_novo(
            file_path,
            artist,
            track,
            album,
            lyrics_separate_translation=None,
            lyrics_translation_layout=None,
            forcar=False,
            network_budget=None,
            **_kw,
        ):
            recebidos.update(
                separate=lyrics_separate_translation,
                layout=lyrics_translation_layout,
                forcar=forcar,
                budget=network_budget,
            )

        engine.fetch_and_inject = fetch_novo
        engine.buscar({}, "A", "T", "Alb", forcar=True)
        assert recebidos["separate"] is True
        assert recebidos["layout"] == "separadas"
        assert recebidos["forcar"] is True and recebidos["budget"] == ly.LYRICS_NETWORK_BUDGET
    finally:
        engine.close()


def test_opcoes_filtra_kwargs_clone_velho(monkeypatch):
    """OpcoesLetra antigo sem layout/compat: atributo à parte, sem TypeError."""
    import ultra_core.letras.provedores as provedores

    class OpcoesVelhas:
        def __init__(self, lyrics_providers=(), lyrics_word_sync=False, lyrics_translation_lang="pt"):
            self.lyrics_providers = lyrics_providers
            self.lyrics_word_sync = lyrics_word_sync
            self.lyrics_translation_lang = lyrics_translation_lang

    monkeypatch.setattr(provedores, "OpcoesLetra", OpcoesVelhas)
    opcoes = ly.opcoes_de_settings(
        TidalDLSettings(lyrics_separate_translation=True, lyrics_translation_layout=None)
    )
    assert opcoes.lyrics_translation_layout == "separadas"
    assert opcoes.lyrics_separate_translation is True
    assert opcoes.only_synced_lyrics is True
