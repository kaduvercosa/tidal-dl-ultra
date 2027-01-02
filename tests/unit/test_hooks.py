"""Hooks pós-download: webhook, ntfy e rescan (Plex/Jellyfin).

O QUE ESTE ARQUIVO TRAVA
------------------------
- Precedência flag > ambiente (``TIDAL_DL_<CHAVE>``) > config.ini, mesmas
  chaves do qobuz-dl-ultra; servidor/evento inválido avisa e é ignorado.
- Payloads e eventos iguais aos do qobuz (``lancamento_concluido``,
  ``sessao_concluida``...), adaptando o nome do serviço (cabeçalhos
  ``X-Tidal-DL-*``, título ``Tidal-DL:``).
- Hook com defeito ou servidor fora do ar nunca derruba o download.
- Rescan só no fim e só se houve arquivo novo; Ctrl+C não usa rede.
- Segredos fora da tabela de padrões: não aparecem em ``config show`` e
  ``config get`` os devolve como ``<redacted>``; mensagem de falha nunca
  leva a URL com token.

Nenhum teste usa rede: o cliente HTTP é um falso injetado.
"""

import argparse
import asyncio
import configparser
import hashlib
import hmac
import json
import types
from pathlib import Path

import pytest
from tidal_dl.commands import build_parser
from tidal_dl.settings import CHAVES_EXTRAS, TidalDLSettings

from tidal_dl import cli, events, hooks

pytestmark = pytest.mark.unit


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _limpo(monkeypatch):
    events.reiniciar()
    avisos = []
    monkeypatch.setattr(hooks, "_avisar", avisos.append)
    monkeypatch.setattr(hooks, "_informar", lambda _m: None)
    yield avisos
    events.reiniciar()


class Resp:
    def __init__(self, status=200, corpo=None):
        self.status_code = status
        self._corpo = corpo

    def json(self):
        if self._corpo is None:
            raise ValueError("sem corpo")
        return self._corpo


class ClienteFalso:
    def __init__(self, status=200, corpo=None, erro=None):
        self.chamadas = []
        self.status, self.corpo, self.erro = status, corpo, erro
        self.fechado = False

    async def _responder(self, metodo, url, kw):
        self.chamadas.append((metodo, url, kw))
        if self.erro:
            raise self.erro
        return Resp(self.status, self.corpo)

    async def get(self, url, **kw):
        return await self._responder("get", url, kw)

    async def post(self, url, **kw):
        return await self._responder("post", url, kw)

    async def aclose(self):
        self.fechado = True


def _args(**kw):
    base = {"command": "dl"}
    base.update(kw)
    return types.SimpleNamespace(**base)


def _config(**chaves):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.add_section("tidal")
    for k, v in chaves.items():
        cfg.set("tidal", k, v)
    return cfg


# ----------------------------------------------------------------------------
# Configuração
# ----------------------------------------------------------------------------
def test_precedencia_flag_ambiente_config():
    cfg = _config(webhook_url="http://config", ntfy="do-config")
    amb = {"TIDAL_DL_WEBHOOK_URL": "http://amb", "TIDAL_DL_NTFY": "do-ambiente"}
    c = hooks.carregar(_args(ntfy="da-flag"), cfg, "tidal", amb)
    assert c.ntfy == "da-flag"
    assert c.webhook_url == "http://amb"  # ambiente vence o config.ini
    c = hooks.carregar(_args(), cfg, "tidal", {})
    assert (c.webhook_url, c.ntfy) == ("http://config", "do-config")


def test_nada_configurado_fica_desligado():
    c = hooks.carregar(_args(), _config(), "tidal", {})
    assert not c.algo_ligado()
    assert hooks.preparar(_args(), _config(), "tidal", ambiente={}) is None


def test_comando_que_nao_baixa_nao_liga():
    ns = _args(command="stats", webhook="http://x")
    assert hooks.preparar(ns, None, "tidal", ambiente={}) is None
    for comando in ("dl", "lucky", "search", "interactive", "i", "fun", "sync-favorites", "sf"):
        assert comando in hooks.COMANDOS_DE_DOWNLOAD


def test_rescan_desconhecido_avisa_e_dedup(_limpo):
    # navidrome é apelido de subsonic (lote 3); desconhecido avisa.
    c = hooks.carregar(_args(rescan="Plex, jellyfin,plex,navidrome,desconhecido"), None, "tidal", {})
    assert c.rescan == ("plex", "jellyfin", "subsonic")
    assert any("desconhecido" in a for a in _limpo)


def test_eventos_desconhecidos_avisam_e_caem_no_padrao(_limpo):
    c = hooks.carregar(_args(), _config(ntfy_events="inventado"), "tidal", {})
    assert c.ntfy_eventos == ("sessao_concluida",)
    assert any("inventado" in a for a in _limpo)
    c = hooks.carregar(_args(), _config(webhook_events="faixa,sessao_concluida"), "tidal", {})
    assert c.webhook_eventos == ("faixa", "sessao_concluida")


def test_prazo_fora_da_faixa_e_limitado():
    assert hooks._numero("9999", 10.0) == 600.0
    assert hooks._numero("0", 10.0) == 1.0
    assert hooks._numero("abc", 10.0) == 10.0
    c = hooks.carregar(_args(), _config(hook_http_timeout="5"), "tidal", {})
    assert c.timeout_http == 5.0


def test_flags_existem_nos_comandos_que_baixam():
    p = argparse.ArgumentParser()
    hooks.adicionar_args(p)
    ns = p.parse_args(["--webhook", "http://x", "--ntfy", "t", "--rescan", "plex"])
    assert (ns.webhook, ns.ntfy, ns.rescan) == ("http://x", "t", "plex")
    assert p.parse_args([]).webhook is None

    parser = build_parser()
    for argv in (
        ["dl", "https://tidal.com/browse/album/1", "--webhook", "http://x"],
        ["search", "daft", "--ntfy", "topico"],
        ["lucky", "daft", "--rescan", "plex,jellyfin"],
        ["sync-favorites", "--webhook", "http://x"],
    ):
        ns = parser.parse_args(argv)
        assert ns.webhook or ns.ntfy or ns.rescan
    with pytest.raises(SystemExit):
        parser.parse_args(["stats", "--webhook", "http://x"])


def test_ajuda_do_dl_mostra_grupo_de_hooks(capsys):
    with pytest.raises(SystemExit):
        build_parser().parse_args(["dl", "--help"])
    out = capsys.readouterr().out
    assert "Eventos e hooks" in out
    assert "--webhook URL" in out and "--ntfy TOPICO_OU_URL" in out
    assert "--rescan SERVIDORES" in out


# ----------------------------------------------------------------------------
# Segredos fora da tabela de padrões
# ----------------------------------------------------------------------------
SEGREDOS = (
    "webhook_url",
    "webhook_secret",
    "ntfy",
    "ntfy_token",
    "plex_token",
    "jellyfin_api_key",
)
VISIVEIS = (
    "hook_http_timeout",
    "webhook_events",
    "ntfy_events",
    "rescan",
    "plex_url",
    "plex_section",
    "jellyfin_url",
)


def test_segredos_fora_da_tabela_e_visiveis_dentro():
    nomes = {c.nome for c in CHAVES_EXTRAS}
    assert not (nomes & set(SEGREDOS))
    assert set(VISIVEIS) <= nomes
    campos = set(vars(TidalDLSettings()))
    assert not (campos & set(SEGREDOS))  # config show itera os campos


def test_config_get_set_completar_e_show_sem_segredos(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    from tidal_dl.utils import get_config_paths

    cfg_file = get_config_paths()["config_file"]
    import os

    os.makedirs(os.path.dirname(cfg_file), exist_ok=True)
    with open(cfg_file, "w", encoding="utf-8") as fh:
        fh.write(
            "[tidal]\nwebhook_url = http://h/token-secreto\n"
            "plex_token = tk-secreto\nrescan = plex\nplex_url = http://plex:32400\n"
        )
    paths = {"config_file": cfg_file}

    def acao(**kw):
        base = dict(acao=None, chave=None, valor=None, show=False, reset=False, nova=False)
        base.update(kw)
        return cli._cmd_config_acao(argparse.Namespace(**base), paths)

    assert acao(acao="get", chave="webhook_url") == 0
    saida = capsys.readouterr().out
    assert "<redacted>" in saida and "token-secreto" not in saida
    assert acao(acao="set", chave="plex_token", valor="novo") == 2
    assert "credencial" in capsys.readouterr().out
    assert acao(acao="get", chave="rescan") == 0
    assert "plex" in capsys.readouterr().out
    assert acao(acao="completar") == 0
    texto = Path(cfg_file).read_text(encoding="utf-8")
    for chave in VISIVEIS:
        assert f"{chave} =" in texto
    for chave in ("webhook_secret", "ntfy", "ntfy_token", "jellyfin_api_key"):
        assert f"{chave} =" not in texto  # completar não cria segredo
    assert acao(acao="show") == 0
    saida = capsys.readouterr().out
    assert "token-secreto" not in saida and "tk-secreto" not in saida
    assert "webhook_url" not in saida.lower() and "plex_token" not in saida.lower()
    assert "rescan" in saida.lower() and "plex_url" in saida.lower()


# ----------------------------------------------------------------------------
# Textos
# ----------------------------------------------------------------------------
def test_texto_de_notificacao():
    t, m, problema = hooks.texto_evento(
        {
            "evento": "sessao_concluida",
            "ok": True,
            "lancamentos": 2,
            "faixas_novas": 9,
            "faixas_falhas": 1,
            "lancamentos_incompletos": 1,
            "duracao_s": 125,
        }
    )
    assert problema and t == "Tidal-DL: sessão concluída com falhas"
    assert "9 faixa(s) nova(s)" in m and "2 min 05 s" in m
    t, m, problema = hooks.texto_evento(
        {
            "evento": "lancamento_concluido",
            "titulo": "X",
            "artista": "Y",
            "completo": True,
            "resumo": {"total": 3, "concluidas": 3},
            "qualidade": {"formato": "FLAC", "bit_depth": 24, "sampling_rate": 96},
        }
    )
    assert not problema and t == "Concluído: X"
    assert m == "Y · 3/3 faixas · FLAC 24/96"


# ----------------------------------------------------------------------------
# Webhook e ntfy
# ----------------------------------------------------------------------------
def test_webhook_assina_o_corpo():
    cliente = ClienteFalso()
    ev = {"evento": "lancamento_concluido", "titulo": "açaí"}
    assert run(hooks.enviar_webhook(cliente, "http://h/x", ev, "segredo")) is True
    _m, _url, kw = cliente.chamadas[0]
    esperado = hmac.new(b"segredo", kw["content"], hashlib.sha256).hexdigest()
    assert kw["headers"]["X-Tidal-DL-Signature"] == f"sha256={esperado}"
    assert json.loads(kw["content"].decode("utf-8"))["titulo"] == "açaí"
    assert kw["headers"]["X-Tidal-DL-Event"] == "lancamento_concluido"
    assert kw["headers"]["Content-Type"] == "application/json"


def test_webhook_sem_segredo_nao_assina():
    cliente = ClienteFalso()
    run(hooks.enviar_webhook(cliente, "http://h/x", {"evento": "faixa"}))
    assert "X-Tidal-DL-Signature" not in cliente.chamadas[0][2]["headers"]


def test_webhook_falha_avisa_sem_vazar_a_url(_limpo):
    cliente = ClienteFalso(status=500)
    assert run(hooks.enviar_webhook(cliente, "http://h/token-secreto", {"evento": "x"})) is False
    assert any("HTTP 500" in a for a in _limpo)
    assert not any("token-secreto" in a for a in _limpo)
    cliente = ClienteFalso(erro=ConnectionError("boom http://h/token-secreto"))
    assert run(hooks.enviar_webhook(cliente, "http://h/token-secreto", {"evento": "x"})) is False
    assert not any("token-secreto" in a for a in _limpo)


def test_separar_ntfy():
    assert hooks.separar_ntfy("meu-topico") == ("https://ntfy.sh", "meu-topico")
    assert hooks.separar_ntfy("https://n.exemplo.com/meu") == ("https://n.exemplo.com", "meu")
    assert hooks.separar_ntfy("https://x.com/ntfy/meu/") == ("https://x.com/ntfy", "meu")
    assert hooks.separar_ntfy("https://n.exemplo.com") == ("https://n.exemplo.com", "")


def test_ntfy_payload_e_token():
    cliente = ClienteFalso()
    ev = {"evento": "sessao_concluida", "ok": True, "lancamentos": 1, "faixas_novas": 2}
    assert run(hooks.enviar_ntfy(cliente, "topico", ev, token="tk")) is True
    _m, url, kw = cliente.chamadas[0]
    assert url == "https://ntfy.sh"
    assert kw["json"]["topic"] == "topico" and kw["json"]["priority"] == 3
    assert kw["json"]["title"] == "Tidal-DL: sessão concluída"
    assert kw["headers"] == {"Authorization": "Bearer tk"}
    ev["faixas_falhas"] = 2
    run(hooks.enviar_ntfy(cliente, "topico", ev))
    assert cliente.chamadas[1][2]["json"]["priority"] == 4
    assert cliente.chamadas[1][2]["json"]["tags"] == ["warning"]


def test_ntfy_sem_topico_avisa(_limpo):
    assert run(hooks.enviar_ntfy(ClienteFalso(), "https://n.com", {"evento": "x"})) is False
    assert any("tópico" in a for a in _limpo)


# ----------------------------------------------------------------------------
# Rescan
# ----------------------------------------------------------------------------
def test_rescan_plex_varias_secoes():
    cfg = hooks.ConfigHooks(
        rescan=("plex",),
        plex_url="http://plex:32400/",
        plex_token="tk",
        plex_section="3, 5",
    )
    cliente = ClienteFalso()
    ok, detalhe = run(hooks.reescanear(cliente, cfg))["plex"]
    assert ok and "2 seção" in detalhe
    urls = [c[1] for c in cliente.chamadas]
    assert urls == [
        "http://plex:32400/library/sections/3/refresh",
        "http://plex:32400/library/sections/5/refresh",
    ]
    assert all(c[2]["headers"] == {"X-Plex-Token": "tk"} for c in cliente.chamadas)


def test_rescan_jellyfin():
    cfg = hooks.ConfigHooks(
        rescan=("jellyfin",),
        jellyfin_url="http://jf:8096",
        jellyfin_api_key="chave",
    )
    cliente = ClienteFalso(status=204)
    ok, _ = run(hooks.reescanear(cliente, cfg))["jellyfin"]
    m, url, kw = cliente.chamadas[0]
    assert ok and m == "post" and url == "http://jf:8096/Library/Refresh"
    assert kw["headers"]["Authorization"] == 'MediaBrowser Token="chave"'
    assert kw["headers"]["X-Emby-Token"] == "chave"


def test_rescan_com_config_faltando_explica():
    cfg = hooks.ConfigHooks(rescan=("plex", "jellyfin"))
    res = run(hooks.reescanear(ClienteFalso(), cfg))
    assert all(not ok for ok, _ in res.values())
    assert "plex_section" in res["plex"][1]
    assert "jellyfin_api_key" in res["jellyfin"][1]


def test_rescan_um_servidor_caindo_nao_derruba_os_outros():
    cfg = hooks.ConfigHooks(
        rescan=("plex", "jellyfin"),
        plex_url="http://p",
        plex_token="tk",
        plex_section="1",
        jellyfin_url="http://j",
        jellyfin_api_key="k",
    )

    class Metade(ClienteFalso):
        async def get(self, url, **kw):
            raise ConnectionError("fora do ar")

    res = run(hooks.reescanear(Metade(status=204), cfg))
    assert res["plex"][0] is False and res["jellyfin"][0] is True


# ----------------------------------------------------------------------------
# Eventos (payloads iguais aos do qobuz)
# ----------------------------------------------------------------------------
def test_eventos_payload_e_totais_da_sessao(tmp_path):
    vistos = []
    events.assinar(vistos.append)
    events.sessao_iniciada("dl", "0.3.1")
    pasta = str(tmp_path / "Album")
    events.lancamento_iniciado(pasta, "album", "Album", "Art", 10, 2)
    events.lancamento_iniciado(pasta, "album", "Album", "Art", 10, 2)  # dedup
    events.faixa(pasta, "01/02", 1, "f1", "Art", "concluido")
    events.faixa(pasta, "02/02", 2, "f2", "Art", "concluido", events.MOTIVO_EXISTENTE)
    events.lancamento_concluido(
        pasta,
        True,
        tipo="album",
        tipo_lancamento="Single",
        titulo="Album",
        artista="Art",
        item_id=10,
        url="https://tidal.com/album/10",
        resumo={"total": 2, "concluidas": 2, "puladas": 1, "falhas": 0, "pendentes": 0},
        faixas_novas=1,
        qualidade={"formato": "FLAC", "bit_depth": 24, "sampling_rate": 96},
    )
    resumo = events.sessao_concluida(True)
    nomes = [e["evento"] for e in vistos]
    assert nomes == [
        "sessao_iniciada",
        "lancamento_iniciado",
        "faixa",
        "faixa",
        "lancamento_concluido",
        "sessao_concluida",
    ]
    assert all(e["v"] == 1 and e["ts"] for e in vistos)
    assert vistos[2]["nova"] is True and vistos[3]["nova"] is False
    fim = vistos[4]
    assert fim["tipo_lancamento"] == "Single" and fim["completo"] is True
    assert fim["resumo"]["total"] == 2 and fim["faixas_novas"] == 1
    assert fim["qualidade"] == {"formato": "FLAC", "bit_depth": 24, "sampling_rate": 96}
    assert resumo["lancamentos"] == 1 and resumo["faixas_novas"] == 1
    assert vistos[-1]["ok"] is True and vistos[-1]["interrompida"] is False


def test_assinante_quebrado_nao_derruba():
    def explode(_ev):
        raise RuntimeError("defeito")

    events.assinar(explode)
    events.emitir("faixa", titulo="x")  # não levanta


# ----------------------------------------------------------------------------
# Sessão completa (Automacao)
# ----------------------------------------------------------------------------
def _montar(**flags):
    cliente = ClienteFalso(status=204)
    cfg = hooks.ConfigHooks(
        webhook_url="http://h/x",
        ntfy="topico",
        rescan=("plex", "jellyfin"),
        plex_url="http://p",
        plex_token="tk",
        plex_section="1",
        jellyfin_url="http://j",
        jellyfin_api_key="k",
        **flags,
    )
    auto = hooks.Automacao(cfg, cliente_factory=lambda _t: cliente)
    auto.iniciar()
    return auto, cliente


def _baixar(tmp_path, nome="Album", novas=1, completo=True):
    trabalho = str(tmp_path / f"[IN PROGRESS] {nome}")
    for i in range(novas):
        events.faixa(trabalho, f"{i:02d}", i, f"f{i}", "Art", "concluido")
    if novas == 0:
        events.faixa(trabalho, "01", 1, "f", "Art", "concluido", events.MOTIVO_EXISTENTE)
    events.lancamento_concluido(
        str(tmp_path / nome),
        completo,
        tipo="album",
        titulo=nome,
        artista="Art",
        item_id=10,
        resumo={
            "total": max(novas, 1),
            "concluidas": max(novas, 1),
            "puladas": 0 if novas else 1,
            "falhas": 0,
            "pendentes": 0,
        },
        faixas_novas=novas,
    )


def test_sessao_com_arquivo_novo_faz_rescan_webhook_e_ntfy(tmp_path):
    async def cenario():
        auto, cliente = _montar()
        _baixar(tmp_path)
        await auto.finalizar(ok=True)
        return cliente

    cliente = run(cenario())
    chamadas = [(m, u) for m, u, _ in cliente.chamadas]
    assert ("get", "http://p/library/sections/1/refresh") in chamadas
    assert ("post", "http://j/Library/Refresh") in chamadas
    assert chamadas.count(("post", "http://h/x")) == 2  # lançamento + sessão
    assert ("post", "https://ntfy.sh") in chamadas
    assert cliente.fechado is True


def test_sessao_sem_arquivo_novo_nao_faz_rescan(tmp_path):
    async def cenario():
        auto, cliente = _montar()
        _baixar(tmp_path, novas=0)
        await auto.finalizar(ok=True)
        return cliente

    cliente = run(cenario())
    assert not any("refresh" in u.lower() for _m, u, _k in cliente.chamadas)
    assert any(u == "https://ntfy.sh" for _m, u, _k in cliente.chamadas)


def test_sessao_vazia_nao_dispara_nada():
    async def cenario():
        auto, cliente = _montar()
        await auto.finalizar(ok=True)
        return cliente

    assert run(cenario()).chamadas == []


def test_ctrl_c_nao_usa_rede(tmp_path):
    async def cenario():
        auto, cliente = _montar()
        _baixar(tmp_path)
        vistos = []
        events.assinar(vistos.append)
        await auto.finalizar(ok=False, interrompida=True)
        return cliente, vistos

    cliente, vistos = run(cenario())
    assert [c for c in cliente.chamadas if "refresh" in c[1].lower() or c[1] == "https://ntfy.sh"] == []
    assert vistos[-1]["evento"] == "sessao_concluida"
    assert vistos[-1]["interrompida"] is True


def test_hook_quebrado_nao_derruba(tmp_path, monkeypatch):
    async def explode(*a, **k):
        raise RuntimeError("defeito no hook")

    monkeypatch.setattr(hooks, "enviar_webhook", explode)

    async def cenario():
        auto, cliente = _montar()
        _baixar(tmp_path)
        await auto.finalizar(ok=True)  # não levanta
        return cliente

    cliente = run(cenario())
    # O ntfy (passo seguinte) ainda saiu.
    assert any(u == "https://ntfy.sh" for _m, u, _k in cliente.chamadas)


def test_encerrar_none_e_inofensivo():
    run(hooks.encerrar(None, ok=True))


def test_preparar_e_encerrar_sessao_completa(tmp_path, monkeypatch):
    cliente = ClienteFalso(status=204)
    monkeypatch.setattr(hooks, "criar_cliente_http", lambda _t: cliente)

    async def cenario():
        auto = hooks.preparar(
            _args(webhook="http://h/x", ntfy="topico", rescan="plex"),
            _config(plex_url="http://p", plex_token="tk", plex_section="2"),
            "tidal",
            "0.3.1",
            {},
        )
        assert auto is not None
        _baixar(tmp_path)
        await hooks.encerrar(auto, ok=True)

    run(cenario())
    chamadas = [(m, u) for m, u, _ in cliente.chamadas]
    assert ("get", "http://p/library/sections/2/refresh") in chamadas
    assert chamadas.count(("post", "http://h/x")) == 2
    assert ("post", "https://ntfy.sh") in chamadas


# ----------------------------------------------------------------------------
# Integração com o downloader (Tidal falso do scenario.py)
# ----------------------------------------------------------------------------
def test_downloader_emite_eventos_do_album(tmp_path):
    from scenario import Scenario

    vistos = []
    events.assinar(vistos.append)
    sc = Scenario(tmp_path)
    res = run(sc.downloader().download_album(10))
    assert res.ok
    nomes = [e["evento"] for e in vistos]
    assert nomes[0] == "lancamento_iniciado"
    assert nomes[-1] == "lancamento_concluido"
    assert nomes.count("faixa") == 2
    assert all(e["nova"] for e in vistos if e["evento"] == "faixa")
    fim = vistos[-1]
    assert fim["tipo"] == "album" and fim["tipo_lancamento"] == "Single"
    assert fim["titulo"] == "Alb" and fim["artista"] == "Art"
    assert fim["id"] == 10 and fim["url"] == "https://tidal.com/album/10"
    assert fim["completo"] is True and fim["faixas_novas"] == 2
    assert fim["resumo"] == {
        "total": 2,
        "concluidas": 2,
        "puladas": 0,
        "falhas": 0,
        "pendentes": 0,
        "completadas": 0,
        "ja_completas": 0,
        "incompletudes": [],
    }
    # Agregado explícito + campos legados (uniforme).
    assert fim["qualidade"]["formato"] == "FLAC"
    assert fim["qualidade"]["bit_depth"] == 24
    assert fim["qualidade"]["sampling_rate"] == 96
    assert fim["qualidade"]["quality_tag"] == "FLAC 24/96"
    assert fim["qualidade"]["misto"] is False
    assert fim["qualidade"]["grupos"] == [
        {"rotulo": "24bit/96kHz", "formato": "FLAC", "bit_depth": 24, "sampling_rate": 96, "faixas": 2}
    ]
    assert fim["pasta"] == res.folder

    # Segunda execução (já no banco): concluído completo, nada novo.
    events.reiniciar()
    vistos2 = []
    events.assinar(vistos2.append)
    res2 = run(sc.downloader().download_album(10))
    assert res2.skipped
    assert [e["evento"] for e in vistos2] == ["lancamento_concluido"]
    assert vistos2[0]["completo"] is True and vistos2[0]["faixas_novas"] == 0
    assert vistos2[0]["resumo"]["puladas"] == 2
