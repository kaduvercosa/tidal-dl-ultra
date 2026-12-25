"""Testes do orquestrador (TidalDL): URLs, busca, login e erros."""

import asyncio
from types import SimpleNamespace

import pytest
from scenario import Scenario
from tidal_dl.auth import Credentials, CredentialStore
from tidal_dl.core import TidalDL, read_url_file
from tidal_dl.exceptions import AuthenticationError, TidalDLException

from tidal_dl import core


def run(c):
    return asyncio.run(c)


def paths_for(tmp_path):
    base = tmp_path / "cfg"
    return {
        "credentials_file": str(base / "credentials.json"),
        "tidal_db": str(tmp_path / "t.db"),
        "config_file": str(base / "config.ini"),
        "library_db": str(base / "library.db"),
    }


def make(tmp_path, **kw):
    sc = Scenario(tmp_path, **kw)
    paths = paths_for(tmp_path)
    CredentialStore(paths["credentials_file"]).save(Credentials("tok", "ref", 9e12, "7", "BR"))
    t = TidalDL(sc.settings, paths=paths, http=sc.client)
    run(t.initialize())
    return sc, t


def test_sem_login_levanta(tmp_path):
    sc = Scenario(tmp_path)
    t = TidalDL(sc.settings, paths=paths_for(tmp_path), http=sc.client)
    with pytest.raises(AuthenticationError):
        run(t.initialize())


def test_usar_sem_initialize(tmp_path):
    sc = Scenario(tmp_path)
    t = TidalDL(sc.settings, paths=paths_for(tmp_path), http=sc.client)
    with pytest.raises(TidalDLException):
        run(t.download_from_id(1, "album"))


def test_handle_url_album_e_invalida(tmp_path):
    sc, t = make(tmp_path)
    assert run(t.handle_url("https://tidal.com/browse/album/10")) is True
    assert run(t.handle_url("https://exemplo.com/x")) is False


def test_download_urls_conta_ok_e_falha(tmp_path):
    sc, t = make(tmp_path)
    r = run(t.download_urls(["https://tidal.com/browse/album/10", "lixo", "https://exemplo.com/album/1"]))
    assert r == {"ok": 1, "failed": 2}


def test_album_inexistente_devolve_false(tmp_path):
    sc, t = make(tmp_path)
    sc.handler_orig = sc.handler
    orig = sc.backend.handler

    def h(method, url, params, data, headers):
        if url.endswith("/albums/404"):
            from fakes import jresp

            return jresp({"userMessage": "nao"}, 404)
        return orig(method, url, params, data, headers)

    sc.backend.handler = h
    assert run(t.download_from_id(404, "album")) is False


def test_tipo_desconhecido(tmp_path):
    sc, t = make(tmp_path)
    with pytest.raises(TidalDLException):
        run(t.download_from_id(1, "genero"))


def test_video_via_url_chama_download_video(tmp_path, monkeypatch):
    sc, t = make(tmp_path)
    vistos = []

    async def fake_download_video(video_id):
        vistos.append(video_id)
        from tidal_dl.downloader import AlbumResult, TrackResult

        r = AlbumResult(video_id, "V", "A")
        r.tracks = [TrackResult(video_id, "V", success=True)]
        return r

    monkeypatch.setattr(t.downloader, "download_video", fake_download_video)
    assert run(t.handle_url("https://tidal.com/browse/video/555")) is True
    assert vistos == ["555"]


def test_faixa_e_playlist_e_artista(tmp_path):
    sc, t = make(tmp_path)
    assert run(t.handle_url("https://tidal.com/browse/track/1")) is True
    assert run(t.handle_url("https://tidal.com/browse/playlist/pl-1")) is True
    assert run(t.handle_url("https://tidal.com/browse/artist/5")) is True


def test_lucky_e_busca_vazia(tmp_path):
    sc, t = make(tmp_path)
    assert run(t.lucky("art", "album")) is True
    assert core.TidalDL.describe(
        "album",
        {
            "id": 1,
            "title": "X",
            "artist": {"name": "A"},
            "releaseDate": "2020-01-01",
            "audioQuality": "LOSSLESS",
        },
    )[1].startswith("A - X")


def test_interactive_com_selecao(tmp_path, monkeypatch):
    sc, t = make(tmp_path)

    # interactive() agora abre a TUI em tela cheia (prompt_toolkit) em vez
    # de pedir um número por input() de texto -- mocka core._tui_select
    # (mesma técnica usada nos testes do qobuz-dl-ultra) pra não precisar
    # de um terminal de verdade rodando em CI.
    async def escolhe_primeiro(title, options, is_multi=False, item_category="album", **kw):
        return [(options[0], 0)]

    monkeypatch.setattr(core, "_tui_select", escolhe_primeiro)
    assert run(t.interactive("art", "album")) is True

    async def cancela(title, options, is_multi=False, item_category="album", **kw):
        raise KeyboardInterrupt

    monkeypatch.setattr(core, "_tui_select", cancela)
    assert run(t.interactive("art", "album")) is False


def test_interactive_search_navega_para_nova_busca_e_menu(tmp_path, monkeypatch):
    _sc, t = make(tmp_path)
    chamadas = []

    async def busca_falsa(kind, query, limit=15, **kwargs):
        return [{"id": 10, "title": "Alb", "artist": {"id": 1, "name": "Art"}}]

    async def loop_falso(kind):
        chamadas.append(("loop", kind))
        return True

    async def menu_falso():
        chamadas.append(("menu", None))
        return True

    monkeypatch.setattr(t, "search", busca_falsa)
    monkeypatch.setattr(t, "_interactive_search_loop", loop_falso)
    monkeypatch.setattr(t, "interactive_menu", menu_falso)

    async def sel_n(*a, **k):
        return core.NAV_NEW_SEARCH

    monkeypatch.setattr(t, "_select_and_download", sel_n)
    assert run(t.interactive("art", "album")) is True
    assert chamadas == [("loop", "album")]

    chamadas.clear()

    async def sel_m(*a, **k):
        return core.NAV_HOME

    monkeypatch.setattr(t, "_select_and_download", sel_m)
    assert run(t.interactive("art", "album")) is True
    assert chamadas == [("menu", None)]


def test_search_option_usa_qualidade_por_item_e_tags_do_catalogo():
    album = core.TidalDL._search_option(
        "album",
        {
            "id": 1,
            "title": "Álbum",
            "audioQuality": "LOSSLESS",
            "mediaMetadata": {"tags": ["HIRES_LOSSLESS"]},
        },
    )
    track = core.TidalDL._search_option(
        "track",
        {
            "id": 2,
            "title": "Faixa",
            "audioQuality": "HIGH",
            "artist": {"name": "Artista"},
            "album": {"title": "Álbum", "releaseDate": "2020-05-01"},
        },
    )
    assert album["meta"]["quality"] == "FLAC 24b"
    assert track["meta"]["quality"] == "AAC 320k"
    assert track["meta"]["year"] == "2020"
    assert track["meta"]["date"] == "2020-05-01"
    assert len(album["meta"]["quality"]) <= 9

    without_date = core.TidalDL._search_option(
        "track",
        {
            "id": 3,
            "title": "Sem data",
            "audioQuality": "LOSSLESS",
            "album": {"title": "Álbum sem data"},
        },
    )
    assert without_date["meta"]["year"] == "?"
    assert without_date["meta"]["date"] == ""


def test_tabela_interativa_fecha_borda_e_explica_atalhos(monkeypatch):
    renderizado = {}

    class CapturingApplication:
        def __init__(self, layout, **kwargs):
            self.layout = layout

        async def run_async(self):
            children = self.layout.container.children
            linhas = children[1].content.text()
            rodape = children[3].content.text()
            renderizado["tabela"] = "".join(text for _style, text in linhas)
            renderizado["rodape"] = "".join(text for _style, text in rodape)
            return None

    tamanho = SimpleNamespace(columns=180, rows=24)
    monkeypatch.setattr(
        core,
        "get_app",
        lambda: SimpleNamespace(output=SimpleNamespace(get_size=lambda: tamanho)),
    )
    monkeypatch.setattr(core, "Application", CapturingApplication)
    run(
        core._tui_select(
            "TESTE",
            [{"id": "1", "meta": {"title": "Faixa", "quality": "FLAC 24b"}}],
            is_multi=True,
            item_category="track",
        )
    )
    assert renderizado["tabela"].rstrip().endswith("┘")
    assert "Espaço marcar" in renderizado["rodape"]
    assert "n nova busca" in renderizado["rodape"]
    assert "b artista" in renderizado["rodape"]

    renderizado.clear()
    run(
        core._tui_select(
            "TIPO",
            ["Álbuns", "Faixas", "Artistas"],
            is_multi=False,
            item_category="filter",
        )
    )
    assert "Enter selecionar" in renderizado["rodape"]
    assert "Esc voltar" in renderizado["rodape"]
    assert "ordenar" not in renderizado["rodape"]


def test_tabela_interativa_fatia_itens_visiveis_e_fecha_borda_inferior(monkeypatch):
    renderizado = {}

    class CapturingApplication:
        def __init__(self, layout, **kwargs):
            self.layout = layout

        async def run_async(self):
            linhas = self.layout.container.children[1].content.text()
            renderizado["tabela"] = "".join(text for _style, text in linhas)
            return None

    tamanho = SimpleNamespace(columns=140, rows=24)
    monkeypatch.setattr(
        core,
        "get_app",
        lambda: SimpleNamespace(output=SimpleNamespace(get_size=lambda: tamanho)),
    )
    monkeypatch.setattr(core, "Application", CapturingApplication)
    opcoes = [{"id": str(i), "meta": {"title": f"Faixa {i}", "quality": "FLAC 24b"}} for i in range(1, 100)]
    run(core._tui_select("TESTE", opcoes, is_multi=True, item_category="track"))
    texto = renderizado["tabela"]
    assert "Faixa 1" in texto
    assert "Faixa 99" not in texto  # fatiou só o que cabe na janela
    assert texto.rstrip().endswith("┘")  # borda inferior sempre fechada


def test_search_option_track_usa_stream_start_date_e_copyright():
    t1 = core.TidalDL._search_option(
        "track",
        {
            "id": 10,
            "title": "Faixa",
            "audioQuality": "LOSSLESS",
            "streamStartDate": "2018-11-23T00:00:00.000+0000",
            "album": {"title": "Bluesman"},
        },
    )
    assert t1["meta"]["year"] == "2018"
    assert t1["meta"]["date"] == "2018-11-23"

    t2 = core.TidalDL._search_option(
        "track",
        {
            "id": 11,
            "title": "Faixa 2",
            "audioQuality": "LOSSLESS",
            "copyright": "(P) 2022 Selo",
            "album": {"title": "QVVJFA?"},
        },
    )
    assert t2["meta"]["year"] == "2022"


def test_search_prompt_compacto_e_fallback():
    from tidal_dl import search_prompt

    assert search_prompt.box_width(140) == 136
    assert search_prompt.box_width(60) == 56
    assert search_prompt.box_enabled({}) is True
    assert search_prompt.box_enabled({"TIDAL_DL_SIMPLE_PROMPT": "1"}) is False
    assert search_prompt.box_enabled({"PYTEST_CURRENT_TEST": "x"}) is False

    class AppFalso:
        async def run_async(self):
            return "baco exu"

    async def fallback():
        return "fallback"

    assert run(search_prompt.ask_query("faixas", fallback, build_app=lambda _: AppFalso())) == "baco exu"
    assert run(search_prompt.ask_query("faixas", fallback)) == "fallback"


def test_search_option_track_role_igual_qobuz():
    t_main = core.TidalDL._search_option(
        "track",
        {
            "id": 1,
            "title": "En Tu Mira",
            "audioQuality": "LOSSLESS",
            "artists": [{"id": 1, "name": "Baco", "type": "MAIN"}],
        },
    )
    assert t_main["meta"]["role"] == "Principal"

    t_feat = core.TidalDL._search_option(
        "track",
        {
            "id": 2,
            "title": "Feat",
            "audioQuality": "LOSSLESS",
            "artists": [{"id": 2, "name": "Convidado", "type": "FEATURED"}],
        },
    )
    assert t_feat["meta"]["role"] == "Feat."


def test_tags_sem_marcador_no_indice():
    from tidal_dl.tags_cmd import _sem_marcador_no_indice

    assert _sem_marcador_no_indice(["[+] [1/12] Faixa.flac", "   detalhe"]) == [
        "[1/12] Faixa.flac",
        "   detalhe",
    ]
    assert _sem_marcador_no_indice(["\x1b[32m[+]\x1b[0m [2/12] Faixa.flac"]) == [
        "\x1b[32m[2/12]\x1b[0m Faixa.flac",
    ]


def test_refresh_renovado_e_persistido(tmp_path):
    sc = Scenario(tmp_path)
    paths = paths_for(tmp_path)
    store = CredentialStore(paths["credentials_file"])
    import time

    store.save(Credentials("velho", "ref", time.time() + 10, "7", "BR"))
    t = TidalDL(sc.settings, paths=paths, http=sc.client)
    run(t.initialize())  # token perto de expirar: renova e grava
    assert store.load().access_token == "novo"


def test_read_url_file(tmp_path):
    f = tmp_path / "u.txt"
    f.write_text(
        "# comentário\nhttps://tidal.com/browse/album/1  # inline\n\n  https://tidal.com/browse/track/2 \n",
        encoding="utf-8",
    )
    assert read_url_file(str(f)) == ["https://tidal.com/browse/album/1", "https://tidal.com/browse/track/2"]
    # Arquivo salvo na locale do Windows (ANSI/cp1252, sem encoding no
    # write_text) ou com BOM do Bloco de Notas: comentário acentuado
    # não derruba a leitura e as URLs saem intactas.
    f.write_bytes("# comentário\nhttps://tidal.com/browse/album/1\n".encode("cp1252"))
    assert read_url_file(str(f)) == ["https://tidal.com/browse/album/1"]
    f.write_bytes(b"\xef\xbb\xbfhttps://tidal.com/browse/track/2\n")
    assert read_url_file(str(f)) == ["https://tidal.com/browse/track/2"]
