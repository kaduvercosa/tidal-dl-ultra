"""Regressões da fatia 1 (graves): qualidade pedida, proxy no JSON e busca paginada."""

import asyncio
import json
import os

import pytest
from scenario import Scenario

from tidal_dl import cli, core, db
from tidal_dl.commands import build_parser
from tidal_dl.core import TidalDL
from tidal_dl.downloader import effective_quality
from tidal_dl.models import Album, Artist, Page
from tidal_dl.settings import TidalDLSettings


def run(c):
    return asyncio.run(c)


# -- 1) qualidade pedida ---------------------------------------------------


@pytest.mark.parametrize("configurada", [0, 1, 2, 3, 4])
def test_effective_quality_respeita_a_configurada(configurada):
    album = Album(10, "Alb", artist=Artist(), audio_quality="LOSSLESS")
    assert effective_quality(album, configurada) == configurada


def test_album_q2_sem_fallback_em_album_so_lossless(tmp_path):
    # -q 2 / quality=2 num álbum só-LOSSLESS, com --no-fallback, tem que
    # funcionar: pede LOSSLESS direto, sem sondar HI_RES_LOSSLESS/HI_RES.
    sc = Scenario(tmp_path, quality="LOSSLESS", allow_quality_fallback=False)
    sc.settings.quality = 2
    res = run(sc.downloader().download_album(10))
    assert res.ok
    assert sc.asked and {tier for _tid, tier in sc.asked} == {"LOSSLESS"}
    assert db.get_record(sc.db, 10, "album")["quality"] == 2


def test_album_q2_fallback_comeca_na_qualidade_pedida(tmp_path):
    # Faixa só-HIGH com pedido 2: fallback 2 -> 1, nunca a partir de 4.
    sc = Scenario(tmp_path, quality="HIGH")
    sc.settings.quality = 2
    res = run(sc.downloader().download_album(10))
    assert res.ok
    assert [tier for tid, tier in sc.asked if tid == 1] == ["LOSSLESS", "HIGH"]


def test_dedup_consulta_o_banco_na_qualidade_pedida(tmp_path):
    # Álbum já baixado em 2: pedir 2 pula pelo banco (antes consultava 4
    # e baixava de novo); pedir 4 continua rebaixando (upgrade).
    sc = Scenario(tmp_path, quality="LOSSLESS")
    pasta = tmp_path / "ja-baixado"
    pasta.mkdir()
    db.mark_downloaded(sc.db, 10, "album", quality=2, saved_path=str(pasta))
    sc.settings.quality = 2
    res = run(sc.downloader().download_album(10))
    assert res.skipped and sc.asked == []


def test_faixa_e_playlist_respeitam_a_qualidade_pedida(tmp_path):
    sc = Scenario(tmp_path, quality="LOSSLESS", allow_quality_fallback=False)
    sc.settings.quality = 2
    assert run(sc.downloader().download_track(1)).ok
    assert {tier for _tid, tier in sc.asked} == {"LOSSLESS"}

    sc2 = Scenario(tmp_path / "outro", quality="LOSSLESS", allow_quality_fallback=False)
    sc2.settings.quality = 1
    assert run(sc2.downloader().download_playlist("pl-1")).ok
    assert {tier for _tid, tier in sc2.asked} == {"HIGH"}


# -- 2) config show --json não vaza a senha do proxy -----------------------


def test_config_show_json_redige_senha_do_proxy(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    from tidal_dl.utils import get_config_paths

    cfg = get_config_paths()["config_file"]
    os.makedirs(os.path.dirname(cfg), exist_ok=True)
    with open(cfg, "w", encoding="utf-8") as arquivo:
        arquivo.write("[tidal]\nproxy = http://usuario:senha-secreta@proxy.exemplo:8080\n")
    assert run(cli.async_main(["config", "show", "--json"])) == 0
    saida = capsys.readouterr().out
    assert "senha-secreta" not in saida
    dados = json.loads(saida)
    assert "<redacted>" in dados["opcoes"]["tidal"]["proxy"]
    assert (
        "<redacted>" in dados["opcoes"]["tidal"]["proxy_cli"] or dados["opcoes"]["tidal"]["proxy_cli"] == ""
    )


# -- 3) busca paginada, favoritos e lucky validado -------------------------


class _ApiBuscaFalsa:
    """Busca/favoritos paginados: ``total`` itens, página do tamanho pedido."""

    def __init__(self, total):
        self.total = total
        self.chamadas = []

    def _pagina(self, limit, offset):
        self.chamadas.append((limit, offset))
        itens = [{"id": i, "title": f"Item {i}"} for i in range(offset, min(offset + limit, self.total))]
        return Page(items=itens, total=self.total, limit=limit, offset=offset)

    async def search(self, kind, query, *, limit=25, offset=0):
        return self._pagina(limit, offset)

    async def favorite_albums_page(self, *, limit=100, offset=0):
        pagina = self._pagina(limit, offset)
        pagina.items = [{"item": item} for item in pagina.items]
        return pagina


def _core_com_api(api, **settings):
    t = TidalDL.__new__(TidalDL)
    t.settings = TidalDLSettings(**settings)
    t.api = api
    t.downloader = object()
    return t


def test_limite_busca_entrega_o_default_limit_e_avisa_no_teto(capsys):
    t = _core_com_api(_ApiBuscaFalsa(0))
    assert t.settings.default_limit == 500
    assert t._limite_busca() == 500
    assert t._limite_busca(150) == 150
    assert t._limite_busca(1000) == 500
    assert "500" in capsys.readouterr().out


def test_busca_pagina_com_offset_ate_o_limite():
    api = _ApiBuscaFalsa(250)
    t = _core_com_api(api)
    itens = run(t.search("album", "termo", limit=500))
    assert [item["id"] for item in itens] == list(range(250))
    assert api.chamadas == [(100, 0), (100, 100), (100, 200)]

    api2 = _ApiBuscaFalsa(250)
    t2 = _core_com_api(api2)
    itens2 = run(t2.search("album", "termo", limit=150))
    assert len(itens2) == 150
    assert api2.chamadas == [(100, 0), (50, 100)]


def test_busca_interativa_avisa_quando_api_tem_mais_que_o_limite(capsys):
    api = _ApiBuscaFalsa(600)
    t = _core_com_api(api)
    itens = run(t.search("track", "termo", limit=500, report_truncation=True))
    assert len(itens) == 500
    assert api.chamadas == [(100, 0), (100, 100), (100, 200), (100, 300), (100, 400)]
    assert "mais resultados" in capsys.readouterr().out


def test_favoritos_do_menu_paginam_respeitando_has_more(monkeypatch):
    api = _ApiBuscaFalsa(250)
    t = _core_com_api(api)
    vistos = {}

    async def seletor(title, options, is_multi=False, item_category="album", **kw):
        return ("Álbuns", 0)

    async def selecionar_e_baixar(title, kind, items):
        vistos["kind"] = kind
        vistos["items"] = items
        return True

    monkeypatch.setattr(core, "_tui_select", seletor)
    t._select_and_download = selecionar_e_baixar
    assert run(t._interactive_favorites_menu()) is True
    assert vistos["kind"] == "album"
    assert [item["id"] for item in vistos["items"]] == list(range(250))
    assert api.chamadas == [(100, 0), (100, 100), (100, 200)]


def test_lucky_valida_numero():
    t = _core_com_api(_ApiBuscaFalsa(0))
    buscou = []

    async def busca(kind, query, limit=15):
        buscou.append(limit)
        return [
            {
                "id": i,
                "title": f"Item {i}",
                "artist": {"name": "A"},
                "releaseDate": "2020-01-01",
                "audioQuality": "LOSSLESS",
            }
            for i in range(limit)
        ]

    baixou = []

    async def baixar(ident, kind):
        baixou.append(ident)
        return True

    t.search = busca
    t.download_from_id = baixar
    # -n 0 / negativo: erro, sem buscar nem baixar (antes saía 0).
    assert run(t.lucky("termo", "album", 0)) is False
    assert run(t.lucky("termo", "album", -3)) is False
    assert buscou == [] and baixou == []
    # -n acima do teto: limita a 100 com aviso, não baixa 500.
    assert run(t.lucky("termo", "album", 500)) is True
    assert buscou == [100] and len(baixou) == 100


def test_parser_lucky_rejeita_n_zero():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["lucky", "-n", "0", "termo"])
