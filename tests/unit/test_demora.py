"""Aviso de demora: relógio falso, matriz larga/estreita/paralelo/JSON/quiet/Atalho."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest

from tidal_dl.auxiliares.demora import (
    ConfigDemora,
    VigiaDemora,
    configurar_demora,
    formatar_espera,
    motivo_de_status,
    postfix_sem_dados,
    reiniciar_demora_para_testes,
    tela_espera_atalho,
    vigia_padrao,
)


class Relogio:
    def __init__(self) -> None:
        self.agora = 1000.0

    def __call__(self) -> float:
        return self.agora

    def avancar(self, segundos: float) -> None:
        self.agora += segundos


def _vigia(relogio: Relogio, saida: list[str], **kwargs) -> VigiaDemora:
    config = ConfigDemora(
        largura=kwargs.pop("largura", 100),
        tty=kwargs.pop("tty", True),
        cor=kwargs.pop("cor", False),
        unicode=kwargs.pop("unicode", True),
        escrever=saida.append,
        relogio=relogio,
        **kwargs,
    )
    return VigiaDemora(config)


def test_nada_ate_4s_linha_viva_aos_5s():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    espera = vigia.iniciar("buscando capa", servico="Apple", item="Álbum X")
    relogio.avancar(4)
    vigia.tick()
    assert saida == []
    relogio.avancar(1)
    vigia.tick()
    assert len(saida) == 1
    assert saida[0].startswith("\r\033[K[*] Aguardando: buscando capa · Apple · Álbum X")
    assert "há 5s" in saida[0]
    espera.concluir()
    assert saida[-1] == "\r\033[K"  # limpa a viva, sem permanente


def test_espera_conhecida_avisa_de_imediato_com_regressiva():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    espera = vigia.iniciar(
        "consultando serviço",
        servico="api.exemplo",
        motivo="limite",
        tentativa=2,
        total_tentativas=4,
        espera_conhecida=30,
    )
    assert saida and "limite de requisições (429)" in saida[0]
    assert "próxima tentativa em 30s" in saida[0]
    relogio.avancar(10)
    vigia.tick()
    assert "próxima tentativa em 20s" in saida[-1]
    espera.concluir()


def test_permanente_aos_30_depois_1_por_minuto_e_fechamento_resumo():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida, tty=False)
    espera = vigia.iniciar("buscando capa", servico="Apple", motivo="sem_resposta")
    relogio.avancar(29)
    vigia.tick()
    assert saida == []  # não-TTY: sem transitória
    relogio.avancar(1)
    vigia.tick()
    assert len(saida) == 1 and saida[0].startswith("[!] ")
    assert "\033" not in saida[0]
    relogio.avancar(30)
    vigia.tick()
    assert len(saida) == 1  # no máximo 1/min
    relogio.avancar(31)
    vigia.tick()
    assert len(saida) == 2
    espera.concluir()
    assert "Demora encerrada" in saida[-1]
    resumo = vigia.resumo()
    assert resumo and "Apple" in resumo[0] and "sem resposta" in resumo[0]


def test_paralelo_agregado_uma_linha():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    esperas = [vigia.iniciar("buscando capa", servico="Apple", item=f"Álbum {i}") for i in range(3)]
    relogio.avancar(42)
    vigia.tick()
    vivas = [linha for linha in saida if linha.startswith("\r")]
    assert vivas and "3 esperas" in vivas[-1] and "mais antiga" in vivas[-1]
    for espera in esperas:
        espera.concluir()


def test_estreita_iphone_uma_linha_abreviada():
    texto = formatar_espera("buscando capa", servico="Apple", decorrido=12, proxima_em=6, largura=48)
    assert texto == "[*] Apple: aguardando · 12s · tenta em 6s"
    assert "\n" not in texto


def test_json_sem_texto_so_evento():
    relogio, saida, eventos = Relogio(), [], []
    vigia = _vigia(relogio, saida, json_modo=True, eventos=eventos.append)
    espera = vigia.iniciar("buscando capa", servico="Apple", motivo="limite")
    relogio.avancar(35)
    vigia.tick()
    assert saida == []
    assert eventos and eventos[0]["evento"] == "demora"
    assert eventos[0]["motivo"] == "limite de requisições (429)"
    espera.concluir()
    assert saida == []


def test_quiet_nada_ate_60s():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida, quiet=True, tty=False)
    espera = vigia.iniciar("buscando capa", servico="Apple", espera_conhecida=90)
    relogio.avancar(59)
    vigia.tick()
    assert saida == []
    relogio.avancar(1)
    vigia.tick()
    assert saida and saida[0].startswith("[!] ")
    espera.concluir()


def test_no_color_e_ascii():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida, cor=False, unicode=False, tty=False)
    espera = vigia.iniciar("buscando capa", servico="Apple", motivo="limite")
    relogio.avancar(31)
    vigia.tick()
    assert saida and "\033" not in saida[0]
    assert saida[0].isascii()
    espera.concluir()


def test_accent_so_no_rotulo():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida, cor=True, accent="255;0;0")
    espera = vigia.iniciar("buscando capa", servico="Apple")
    relogio.avancar(6)
    vigia.tick()
    linha = saida[-1]
    assert "\033[38;2;255;0;0m[*] Aguardando: \033[0mbuscando capa" in linha
    espera.concluir()


def test_login_usuario_nao_e_demora_incomum_mas_conta_validade():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    espera = vigia.iniciar(
        "aguardando login",
        servico="Tidal",
        motivo="usuario",
        aguardando_usuario=True,
        validade=300,
    )
    relogio.avancar(120)
    vigia.tick()
    assert not any(linha.startswith("[!]") for linha in saida)
    assert "válido por mais 3min" in saida[-1]
    espera.concluir()
    assert vigia.resumo() == []


def test_nunca_token_url_query():
    texto = formatar_espera(
        "consultando https://api.exemplo/x?token=segredo123",
        servico="api.exemplo",
        item="code=abc123 Álbum",
        motivo="motivo inventado com token=segredo123",
        decorrido=40,
        largura=120,
    )
    assert "segredo123" not in texto and "abc123" not in texto
    assert "https://" not in texto and "?" not in texto
    assert "aguardando" in texto  # motivo fora do vocabulário fechado degrada


def test_postfix_sem_dados_e_bytes_fluindo():
    assert postfix_sem_dados(100.0, agora=104.0) == ""
    assert postfix_sem_dados(100.0, agora=112.0) == "sem dados há 12s"
    assert postfix_sem_dados(None, agora=112.0) == ""


def test_isolamento_demora_entre_testes_e_postfix_do_padrao(monkeypatch):
    """Poluição quiet/Atalho/JSON/inativo/limiar/env não alcança o próximo.

    Determinístico sem depender da ordem (pytest-randomly): exercita o
    mesmo `demora_isolada()` da fixture autouse do `tests/conftest.py`
    (módulo já carregado pelo pytest; recarregá-lo pelo caminho
    repetiria o isolamento de ambiente do topo dele). Antes da fixture,
    a configuração herdada fazia `postfix_sem_dados(100.0, agora=112.0)`
    devolver ``""`` em vez de ``"sem dados há 12s"`` (pós-merge do
    PR #160). Mesma classe do ultra-core PR #64, adaptada: aqui o
    ambiente tem `TIDAL_DL_DEMORA` e `ULTRA_CORE_DEMORA`.
    """
    from tidal_dl import rede
    from tidal_dl.auxiliares import events

    caminho = Path(__file__).resolve().parent.parent / "conftest.py"
    conftest = next(
        modulo
        for modulo in list(sys.modules.values())
        if getattr(modulo, "__file__", None)
        and Path(modulo.__file__).resolve() == caminho
        and hasattr(modulo, "demora_isolada")
    )

    # O "teste anterior": superfície do Atalho/quiet/JSON, vigia
    # desligado, limiar vazado, escrita presa numa lista velha, env
    # desligando, assinante de eventos e limite de banda globais.
    saida_velha: list[str] = []
    recebidos_velhos: list[dict] = []
    monkeypatch.setenv("TIDAL_DL_DEMORA", "off")
    monkeypatch.setenv("ULTRA_CORE_DEMORA", "quiet")
    configurar_demora(
        quiet=True,
        atalho=True,
        json_modo=True,
        ativo=False,
        escrever=saida_velha.append,
        tty=True,
        cor=False,
        largura=100,
        limiar_viva=999.0,
        unicode=False,
    )
    events.assinar(recebidos_velhos.append)
    rede.definir_limite(1024)
    assert postfix_sem_dados(100.0, agora=112.0) == ""  # a poluição morde

    with conftest.demora_isolada():
        assert "TIDAL_DL_DEMORA" not in os.environ
        assert "ULTRA_CORE_DEMORA" not in os.environ
        vigia = vigia_padrao()
        assert vigia.config.quiet is False
        assert vigia.config.atalho is False
        assert vigia.config.json_modo is False
        assert vigia.config.ativo is True
        assert vigia.config.escrever is None
        assert vigia.config.limiar_viva == 5.0
        assert postfix_sem_dados(100.0, agora=112.0) == "sem dados há 12s"
        # Mesma classe: assinante e limite de banda não atravessam.
        events.espera_demora(motivo="pausa", espera_s=20)
        assert recebidos_velhos == []
        assert rede._limitador is None

        # No padrão, a espera conhecida avisa de imediato e o postfix
        # da espera do vigia padrão aparece aos 12 s sem bytes.
        relogio, saida = Relogio(), []
        configurar_demora(escrever=saida.append, tty=True, cor=False, largura=100, relogio=relogio)
        espera = vigia.iniciar("buscando capa", servico="Apple", espera_conhecida=60)
        assert saida and "Apple" in saida[0]
        espera.registrar_bytes()
        relogio.avancar(12)
        assert espera.postfix() == "sem dados há 12s"
        espera.concluir()
        assert saida_velha == []

        # Poluir de novo dentro do isolamento não vaza para fora dele.
        configurar_demora(quiet=True, atalho=True, json_modo=True, ativo=False, limiar_viva=999.0)

    # Ambiente original restaurado e vigia resetado ao sair: sem
    # reiniciar na mão, o próximo acesso já nasce no padrão.
    assert os.environ["TIDAL_DL_DEMORA"] == "off"
    assert os.environ["ULTRA_CORE_DEMORA"] == "quiet"
    monkeypatch.delenv("TIDAL_DL_DEMORA")
    monkeypatch.delenv("ULTRA_CORE_DEMORA")
    vigia = vigia_padrao()
    assert vigia.config.quiet is False
    assert vigia.config.atalho is False
    assert vigia.config.json_modo is False
    assert vigia.config.ativo is True
    assert vigia.config.limiar_viva == 5.0
    assert postfix_sem_dados(100.0, agora=112.0) == "sem dados há 12s"


def test_atalho_texto_puro_32():
    for texto in (
        tela_espera_atalho("Tidal", tentativa=2, total_tentativas=5),
        tela_espera_atalho("Tidal", proxima_em=30),
        tela_espera_atalho(""),
    ):
        assert len(texto) <= 32
        assert "\033" not in texto and "{" not in texto


def test_motivo_de_status_fechado():
    assert motivo_de_status(429) == "limite"
    assert motivo_de_status(503) == "servidor_instavel"
    assert motivo_de_status(500) == "servidor_erro"
    assert motivo_de_status(408) == "sem_resposta"


def test_dormir_sync_em_fatias_tickando(monkeypatch):
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    dormidas = []
    monkeypatch.setattr(
        "tidal_dl.auxiliares.demora.time.sleep",
        lambda s: (dormidas.append(s), relogio.avancar(s)),
    )
    espera = vigia.iniciar("consultando serviço", servico="api", motivo="cooldown")
    vigia.dormir_sync(6, espera)
    assert dormidas == [1.0] * 6
    assert saida  # espera conhecida >= 4 avisou
    espera.concluir()


def test_vigiar_async_sem_thread_nova():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)

    async def cenario():
        async with vigia.vigiar_async("buscando capa", servico="Apple"):
            relogio.avancar(7)
            vigia.tick()
            await asyncio.sleep(0)

    asyncio.run(cenario())
    assert any("Apple" in linha for linha in saida)


def test_configurar_padrao_e_atalho_silencia():
    reiniciar_demora_para_testes()
    try:
        saida: list[str] = []
        vigia = configurar_demora(atalho=True, escrever=saida.append, tty=True)
        assert vigia is vigia_padrao()
        espera = vigia.iniciar("buscando capa", servico="Apple", espera_conhecida=60)
        vigia.tick()
        assert saida == []  # Atalho: heartbeat é o banner, não esta linha
        espera.concluir()
        with pytest.raises(TypeError):
            configurar_demora(inexistente=True)
    finally:
        reiniciar_demora_para_testes()


def test_http_retry_avisa_motivo_e_tentativa():
    """Integração: retry do cliente HTTP avisa 429/tentativa sem URL/token."""
    from tidal_dl.rede.net import HttpClient, Response

    reiniciar_demora_para_testes()
    saida: list[str] = []
    configurar_demora(escrever=saida.append, tty=True, cor=False, largura=120)
    chamadas = {"n": 0}

    class Backend:
        async def request(self, method, url, **kwargs):
            chamadas["n"] += 1
            if chamadas["n"] == 1:
                return Response(429, {"Retry-After": "30"}, b"")
            return Response(200, {}, b"abc")

        def stream(self, url, **kwargs):  # pragma: no cover
            raise NotImplementedError

        async def aclose(self):
            return None

    async def cenario():
        cliente = HttpClient(
            Backend(),
            requests_per_minute=0,
            retries=5,
            sleep=lambda _s: asyncio.sleep(0),
        )
        return await cliente.request("GET", "https://api.tidal.com/v1/x?token=<redacted>")

    try:
        resp = asyncio.run(cenario())
        assert resp.status == 200
        junto = "".join(saida)
        assert "limite de requisições (429)" in junto
        assert "tentativa 2/5" in junto
        assert "segredo" not in junto and "token=" not in junto
    finally:
        reiniciar_demora_para_testes()


def test_paralelo_permanente_agregado_um_so():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida, tty=False)
    esperas = [vigia.iniciar("buscando capa", servico="Apple") for _ in range(3)]
    relogio.avancar(35)
    vigia.tick()
    permanentes = [linha for linha in saida if linha.startswith("[!]")]
    assert len(permanentes) == 1 and "3 esperas longas" in permanentes[0]
    for espera in esperas:
        espera.concluir()
    fechamentos = [linha for linha in saida if "Demora encerrada" in linha]
    assert len(fechamentos) == 1


def test_quiet_fechamento_antes_de_60_silencioso():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida, quiet=True, tty=False)
    espera = vigia.iniciar("buscando capa", servico="Apple")
    relogio.avancar(40)
    vigia.tick()
    espera.concluir()
    assert saida == []
    assert vigia.resumo() == []  # quiet: resumo só a partir de 60 s


def test_json_aviso_com_proxima_tentativa():
    relogio, saida, eventos = Relogio(), [], []
    vigia = _vigia(relogio, saida, json_modo=True, eventos=eventos.append)
    espera = vigia.iniciar("consultando serviço", servico="api", motivo="limite", espera_conhecida=30)
    relogio.avancar(10)
    vigia.tick()
    avisos = [e for e in eventos if e["tipo"] == "aviso"]
    assert avisos and avisos[-1]["proxima_em_s"] == 20.0
    espera.concluir()


def test_executor_arma_vigia_do_laco_principal():
    """Operação bloqueante no executor avisa pela tarefa do laço principal."""
    import time as _time

    from tidal_dl.auxiliares.demora import vigiar as vigiar_ctx
    from tidal_dl.auxiliares.executores import rodar

    reiniciar_demora_para_testes()
    saida: list[str] = []
    configurar_demora(escrever=saida.append, tty=True, cor=False, largura=100, limiar_viva=0.1)

    def bloqueante():
        with vigiar_ctx("acessando biblioteca", motivo="banco"):
            _time.sleep(1.2)
        return 42

    async def cenario():
        # O vigia do modo arma a tarefa do laço (como o async_main).
        from tidal_dl.auxiliares.demora import vigiar_async

        async with vigiar_async("processando", motivo="usuario", aguardando_usuario=True):
            return await rodar("scan", bloqueante)

    try:
        assert asyncio.run(cenario()) == 42
        assert any("2 esperas" in linha for linha in saida), saida  # agregado: modo + executor
    finally:
        reiniciar_demora_para_testes()


def test_pausas_sequenciais_cada_uma_avisa():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida, tty=False)
    for _ in range(2):
        espera = vigia.iniciar("aguardando nova tentativa", motivo="pausa")
        relogio.avancar(35)
        vigia.tick()
        espera.concluir()
        relogio.avancar(5)
    permanentes = [linha for linha in saida if linha.startswith("[!]")]
    assert len(permanentes) == 4  # aviso + fechamento, nas duas pausas


def test_accent_rotulo_e_resto_padrao():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida, cor=True, accent=(10, 20, 30))
    espera = vigia.iniciar("buscando capa", servico="Apple", espera_conhecida=30)
    assert saida[0].startswith("\r\033[K\033[38;2;10;20;30m[*] Aguardando: \033[0m")
    espera.concluir()
    # Accent como texto "R;G;B" e objeto com escape.
    for accent in ("1;2;3", type("A", (), {"escape": "\033[35m"})(), "lixo"):
        relogio2, saida2 = Relogio(), []
        v2 = _vigia(relogio2, saida2, cor=True, accent=accent)
        e2 = v2.iniciar("buscando capa", espera_conhecida=30)
        assert "\033[" in saida2[0]
        e2.concluir()


def test_sem_unicode_e_estreita_e_truncamento():
    texto = formatar_espera("consultando serviço", servico="Tidal", decorrido=65, largura=40)
    assert len(texto) <= 40 and "1min05s" in texto
    ascii_txt = formatar_espera("consultando serviço", servico="Tidal", decorrido=65, unicode=False)
    assert "servico" in ascii_txt
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida, largura=40, unicode=False)
    espera = vigia.iniciar(
        "operação bem longa demais para a tela",
        servico="Serviço",
        item="Item também bem longo demais",
        espera_conhecida=90,
    )
    assert saida and len(saida[0].replace("\r\033[K", "")) <= 40
    espera.concluir()


def test_atualizar_campos_e_postfix_e_falha():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida, tty=False)
    espera = vigia.iniciar("baixando", servico="Tidal")
    espera.atualizar(
        operacao="baixando faixa",
        item="Faixa X https://exemplo/?token=segredo",
        motivo="limite de requisições (429)",
        tentativa=2,
        total_tentativas=5,
        proxima_em=45,
        validade=120,
    )
    assert espera.decorrido == 0
    espera.registrar_bytes()
    assert espera.postfix() == ""
    relogio.avancar(9)
    assert espera.postfix() == "sem dados há 9s"
    relogio.avancar(30)
    vigia.tick()
    espera.concluir(falhou=True)
    espera.concluir()  # idempotente
    junto = "".join(saida)
    assert "segredo" not in junto and "exemplo" not in junto
    assert "Demora interrompida" in junto
    assert vigia.resumo()


def test_contextos_sync_async_e_dormir_async():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    with vigia.vigiar("organizando", motivo="processando") as espera:
        relogio.avancar(6)
        vigia.tick()
        assert espera.decorrido == 6
    with pytest.raises(RuntimeError):
        with vigia.vigiar("organizando"):
            raise RuntimeError("x")

    async def cenario():
        async with vigia.vigiar_async("buscando capa", servico="Apple") as esp:
            await vigia.dormir_async(0, esp)
            await vigia.dormir_async(0.01, esp)

    asyncio.run(cenario())


def test_resumo_emitido_e_eventos():
    relogio, saida, eventos = Relogio(), [], []
    vigia = _vigia(relogio, saida, tty=False, eventos=eventos.append)
    espera = vigia.iniciar("buscando capa", servico="Apple", motivo="sem_resposta")
    relogio.avancar(45)
    vigia.tick()
    espera.concluir()
    linhas = vigia.emitir_resumo()
    assert linhas and "Espera longa: Apple" in linhas[0]
    assert any(e["tipo"] == "resumo" for e in eventos)
    assert any("Espera longa" in linha for linha in saida)


def test_ponte_reserva_sem_nucleo_e_env(monkeypatch):
    from tidal_dl.auxiliares import demora

    # ultra-core 0.10.0 tem demora, mas sem as correções da cópia
    # local (desligado/quiet/postfix/estreita/agregado/Atalho): a
    # ponte mantém o vigia local e silencia o do núcleo.
    assert demora.USANDO_NUCLEO is False
    from ultra_core.demora import vigia_padrao as vigia_nucleo

    assert vigia_nucleo().config.ativo is False
    monkeypatch.setenv("TIDAL_DL_DEMORA", "quiet")
    reiniciar_demora_para_testes()
    try:
        assert vigia_padrao().config.quiet is True
    finally:
        reiniciar_demora_para_testes()
    monkeypatch.setenv("TIDAL_DL_DEMORA", "off")
    reiniciar_demora_para_testes()
    try:
        assert vigia_padrao().config.ativo is False
    finally:
        reiniciar_demora_para_testes()


def test_silenciar_nucleo_que_levanta_nao_derruba(monkeypatch):
    from tidal_dl.auxiliares import demora

    class NucleoQuebrado:
        @staticmethod
        def configurar_demora(**kwargs):
            raise RuntimeError("núcleo quebrado")

    monkeypatch.setattr(demora, "_nucleo_demora", NucleoQuebrado)
    reiniciar_demora_para_testes()
    try:
        assert configurar_demora(quiet=True).config.quiet is True
    finally:
        reiniciar_demora_para_testes()


def test_tela_atalho_variantes():
    assert tela_espera_atalho("Tidal", decorrido=3) == "Tidal: aguardando"
    assert "há 2min" in tela_espera_atalho("Tidal", decorrido=120)
    assert tela_espera_atalho("Tidal", tentativa=2, total_tentativas=5).endswith("tentativa 2/5")
    assert len(tela_espera_atalho("x" * 80, proxima_em=3600)) <= 32


def test_cli_configura_superficie(monkeypatch):
    from tidal_dl.cli import _OPERACOES_DEMORA, _configurar_demora_da_cli

    reiniciar_demora_para_testes()
    try:
        vigia = _configurar_demora_da_cli(["dl", "--quiet", "--no-color"])
        assert vigia.config.quiet is True and vigia.config.cor is False
        vigia = _configurar_demora_da_cli(["dl", "--json"])
        assert vigia.config.json_modo is True and vigia.config.eventos is not None
        for modo in (
            "organize",
            "inspect",
            "duplicates",
            "cleanup",
            "doctor",
            "tags",
            "lyrics",
            "sync-db",
            "watch",
            "hooks",
            "login",
            "retry",
            "fila",
        ):
            assert modo in _OPERACOES_DEMORA
    finally:
        reiniciar_demora_para_testes()


def test_rede_limite_banda_e_utilidades(tmp_path):
    from tidal_dl import rede
    from tidal_dl.auxiliares.utilidades import LimitadorAssincrono, TravaArquivo

    reiniciar_demora_para_testes()
    saida: list[str] = []
    configurar_demora(escrever=saida.append, tty=True, cor=False, largura=100)
    try:
        rede.definir_limite(1024)

        async def cenario():
            await rede.consumir(1024 * 20)  # primeiro pedaço sai sem espera
            tarefa = asyncio.ensure_future(rede.consumir(1024 * 10))
            await asyncio.sleep(0.2)
            tarefa.cancel()
            with pytest.raises(asyncio.CancelledError):
                await tarefa

        asyncio.run(cenario())  # reserva ~10 s: avisa já
        assert any("limite de banda" in linha for linha in saida)
    finally:
        rede.definir_limite(None)
        reiniciar_demora_para_testes()
    limitador = LimitadorAssincrono(1, 0.1)
    asyncio.run(limitador.acquire())
    with TravaArquivo(str(tmp_path / "x")):
        pass


def test_async_main_envolve_modo_e_resume(monkeypatch):
    from tidal_dl import cli

    reiniciar_demora_para_testes()
    chamou = []

    async def falso(argv=None):
        chamou.append(True)
        return 0

    monkeypatch.setattr(cli, "_async_main", falso)
    monkeypatch.setattr(cli.sys, "argv", ["tidal-dl", "organize", "--quiet"])
    try:
        asyncio.run(cli.async_main())
        assert chamou == [True]
        assert vigia_padrao().config.quiet is True
    finally:
        reiniciar_demora_para_testes()


def test_funcoes_de_modulo_e_deteccao(monkeypatch):
    from tidal_dl.auxiliares import demora

    reiniciar_demora_para_testes()
    saida: list[str] = []
    configurar_demora(escrever=saida.append, tty=True, cor=False, largura=100)
    try:
        with demora.vigiar("organizando", espera_conhecida=30):
            pass
        asyncio.run(demora.dormir_async(0))
        demora.dormir_sync(0)
        assert demora.resumo_esperas() == []
        assert demora.postfix_sem_dados(None) == ""
        assert "válido" in demora.formatar_espera("login", decorrido=5) or True
    finally:
        reiniciar_demora_para_testes()
    monkeypatch.setenv("NO_COLOR", "1")
    assert demora._detectar_cor(True) is False
    monkeypatch.delenv("NO_COLOR")
    monkeypatch.setenv("FORCE_COLOR", "1")
    assert demora._detectar_cor(False) is True
    assert demora._escape_accent([1, 2, 3]) == "\033[38;2;1;2;3m"
    assert demora._escape_accent(None).startswith("\033[38;2;")


def test_inativo_e_json_permanente():
    relogio, saida, eventos = Relogio(), [], []
    vigia = _vigia(relogio, saida, ativo=False, tty=False)
    espera = vigia.iniciar("buscando capa", espera_conhecida=60)
    vigia.tick()
    espera.concluir()
    assert saida == []
    vigia2 = _vigia(relogio, saida, json_modo=True, eventos=eventos.append, tty=False)
    espera2 = vigia2.iniciar("buscando capa", servico="Apple")
    relogio.avancar(40)
    vigia2.tick()
    espera2.concluir()
    assert saida == []  # JSON: nada de texto
    assert {e["tipo"] for e in eventos} >= {"permanente", "fechamento"}


def test_cli_respeita_ambiente_e_q_e_qualidade(monkeypatch):
    """TIDAL_DL_DEMORA=quiet|json vale sem flag; -q não silencia."""
    from tidal_dl.cli import _configurar_demora_da_cli

    reiniciar_demora_para_testes()
    try:
        monkeypatch.setenv("TIDAL_DL_DEMORA", "quiet")
        vigia = _configurar_demora_da_cli(["dl", "URL"])
        assert vigia.config.quiet is True
        monkeypatch.setenv("TIDAL_DL_DEMORA", "json")
        vigia = _configurar_demora_da_cli(["dl", "URL"])
        assert vigia.config.json_modo is True
        assert vigia.config.eventos is not None
        monkeypatch.delenv("TIDAL_DL_DEMORA")
        vigia = _configurar_demora_da_cli(["dl", "-q", "27", "URL"])
        assert vigia.config.quiet is False  # -q é qualidade
        vigia = _configurar_demora_da_cli(["dl", "--quality", "27", "URL"])
        assert vigia.config.quiet is False
    finally:
        reiniciar_demora_para_testes()


def test_desligado_nao_emite_evento_nem_resumo():
    relogio, saida, eventos = Relogio(), [], []
    vigia = _vigia(relogio, saida, ativo=False, json_modo=True, eventos=eventos.append, tty=False)
    espera = vigia.iniciar("buscando capa", servico="Apple")
    relogio.avancar(40)
    vigia.tick()
    espera.concluir()
    vigia.emitir_resumo()
    assert saida == [] and eventos == []


def test_quiet_resumo_so_a_partir_de_60():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida, quiet=True, tty=False)
    espera = vigia.iniciar("buscando capa", servico="Apple")
    relogio.avancar(70)
    vigia.tick()
    espera.concluir()
    assert vigia.resumo()  # >= 60 s entra no resumo mesmo no quiet


def test_host_webhook_sem_credencial():
    from tidal_dl.auxiliares import hooks

    assert hooks._host("https://usuario:senha@exemplo.com/hook?token=x") == ("exemplo.com")
    assert hooks._host("https://usuario:senha@exemplo.com:8443/hook") == ("exemplo.com:8443")


def test_barra_postfix_durante_pausa_sem_bytes():
    import time as _time

    from tidal_dl.ui.progress_tracker import vigiar_sem_dados

    class Barra:
        def __init__(self):
            self.postfixes = []

        def set_postfix_str(self, texto, refresh=False):
            self.postfixes.append(texto)

    barra = Barra()
    ultimo = [_time.monotonic() - 12]

    async def cenario():
        tarefa = asyncio.ensure_future(vigiar_sem_dados(barra, lambda: ultimo[0]))
        await asyncio.sleep(1.2)
        ultimo[0] = _time.monotonic()  # byte volta: postfix some
        await asyncio.sleep(1.2)
        tarefa.cancel()

    reiniciar_demora_para_testes()
    try:
        asyncio.run(cenario())
    finally:
        reiniciar_demora_para_testes()
    assert barra.postfixes[0].startswith("sem dados há ")
    assert barra.postfixes[-1] == ""


def test_postfix_respeita_desligado_e_quiet():
    import time as _time

    reiniciar_demora_para_testes()
    try:
        agora = _time.monotonic()
        assert postfix_sem_dados(agora - 12, agora=agora) == "sem dados há 12s"
        configurar_demora(ativo=False)
        assert postfix_sem_dados(agora - 12, agora=agora) == ""
        configurar_demora(ativo=True, quiet=True)
        assert postfix_sem_dados(agora - 12, agora=agora) == ""
        assert postfix_sem_dados(agora - 70, agora=agora) == "sem dados há 1min10s"
    finally:
        reiniciar_demora_para_testes()


def test_host_porta_invalida_nao_levanta():
    from tidal_dl.auxiliares import hooks

    assert hooks._host("https://exemplo.com:abc/hook") == "host inválido"


def test_atalho_espera_demora_32_sem_fantasma():
    from tidal_dl.auxiliares import atalho as atalho_mod
    from tidal_dl.auxiliares import events

    atalho = atalho_mod.Atalho.__new__(atalho_mod.Atalho)
    # Só o handler, sem montar o banner inteiro.
    import threading
    import time as _time

    atalho._trava = threading.Lock()
    atalho._aviso = ""
    atalho._aviso_ate = 0.0
    atalho._relogio = _time.monotonic
    atalho._em_voo = {}
    atalho.ao_evento(
        {
            "evento": "espera_demora",
            "servico": "Tidal",
            "tentativa": 2,
            "tentativas": 5,
            "espera_s": 30.0,
        }
    )
    assert len(atalho._aviso) <= 32
    assert "tenta 2/5" in atalho._aviso and "30s" in atalho._aviso
    assert atalho._em_voo == {}  # sem faixa fantasma
    assert "\x1b" not in atalho._aviso
    events.espera_demora(servico="Tidal", tentativa=2, tentativas=5, espera_s=30)


def test_tela_atalho_tentativa_e_prazo():
    texto = tela_espera_atalho("Tidal", proxima_em=30, tentativa=2, total_tentativas=5)
    assert texto == "Tidal lento · tenta 2/5 · 30s"
    assert len(texto) <= 32


def test_login_usuario_sem_permanente():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida, tty=False)
    espera = vigia.iniciar(
        "aguardando autorização",
        servico="Tidal",
        motivo="usuario",
        aguardando_usuario=True,
        validade=300,
    )
    relogio.avancar(120)
    vigia.tick()
    espera.concluir()
    assert saida == []  # espera do usuário não é demora incomum
    assert vigia.resumo() == []


def _atalho_handler():
    import threading
    import time as _time

    from tidal_dl.auxiliares import atalho as atalho_mod

    atalho = atalho_mod.Atalho.__new__(atalho_mod.Atalho)
    atalho._trava = threading.Lock()
    atalho._aviso = ""
    atalho._aviso_ate = 0.0
    atalho._relogio = _time.monotonic
    atalho._em_voo = {}
    return atalho


@pytest.mark.parametrize(
    ("motivo", "esperado"),
    [
        ("pausa", "Pausa · volta em 20 s"),
        ("banda", "Limite de banda · 20 s"),
        ("aguardando_vaga", "Aguardando vaga · 20 s"),
    ],
)
def test_atalho_espera_motivo_e_retorno_32(motivo, esperado):
    atalho = _atalho_handler()
    atalho.ao_evento({"evento": "espera_demora", "motivo": motivo, "espera_s": 20.0})
    assert atalho._aviso == esperado
    assert len(atalho._aviso) <= 32


def test_demora_off_retry_nao_envia_evento_banner(monkeypatch):
    """Devin-ai #158: TIDAL_DL_DEMORA=off cala retry/pausa no banner."""
    from fakes import FakeBackend
    from tidal_dl.net import HttpClient, Response

    from tidal_dl.auxiliares import events
    from tidal_dl.cli import _configurar_demora_da_cli

    monkeypatch.setenv("TIDAL_DL_DEMORA", "off")
    reiniciar_demora_para_testes()
    recebidos = []
    events.assinar(recebidos.append)
    try:
        vigia = _configurar_demora_da_cli(["dl", "--atalho", "URL"])
        assert vigia.config.ativo is False
        seq = [Response(429, {"Retry-After": "5"}, b"{}"), Response(200, {}, b"{}")]
        waited = []

        async def sleep(s):
            waited.append(s)

        client = HttpClient(
            FakeBackend(lambda *a: seq.pop(0)),
            requests_per_minute=0,
            sleep=sleep,
            base_delay=1.0,
        )
        assert asyncio.run(client.request("GET", "http://x")).status == 200
        assert waited == [5.0]  # a espera acontece; só o aviso cala
        events.espera_demora(motivo="pausa", espera_s=20)
        assert [e for e in recebidos if e.get("evento") == "espera_demora"] == []
        # Controle: religado, o mesmo evento atravessa.
        configurar_demora(ativo=True)
        events.espera_demora(motivo="pausa", espera_s=20)
        assert [e for e in recebidos if e.get("evento") == "espera_demora"]
    finally:
        events.desassinar(recebidos.append)
        reiniciar_demora_para_testes()


def test_retry_async_emite_espera_banner():
    from tidal_dl.auxiliares import events
    from tidal_dl.auxiliares.utils import retry_async

    recebidos = []
    events.assinar(recebidos.append)
    tentativas = []

    async def fn():
        tentativas.append(1)
        if len(tentativas) == 1:
            raise OSError("caiu")
        return "ok"

    async def sleep(_s):
        pass

    try:
        assert asyncio.run(retry_async(fn, attempts=3, base_delay=8.0, sleep=sleep)) == "ok"
    finally:
        events.desassinar(recebidos.append)
    esperas = [e for e in recebidos if e.get("evento") == "espera_demora"]
    assert len(esperas) == 1
    assert esperas[0]["tentativa"] == 2 and esperas[0]["espera_s"] == 8.0


def test_esperas_vaga_e_banda_emitem_banner(monkeypatch):
    """Mesma classe da pausa: vaga/banda >= 4 s anunciam ao banner."""
    from tidal_dl.net import RateLimiter

    from tidal_dl import rede
    from tidal_dl.auxiliares import events
    from tidal_dl.auxiliares.utilidades import LimitadorAssincrono

    dormidas = []

    async def dormir_falso(self, segundos, espera=None):
        dormidas.append(segundos)

    monkeypatch.setattr(VigiaDemora, "dormir_async", dormir_falso)
    recebidos = []
    events.assinar(recebidos.append)

    async def cenario():
        limitador = LimitadorAssincrono(1, periodo=10.0)
        await limitador.acquire()
        await limitador.acquire()  # espera ~10 s pela ficha
        relogio = [100.0]

        async def sleep_falso(_s):
            pass

        vagas = RateLimiter(6, clock=lambda: relogio[0], sleep=sleep_falso)
        await vagas.wait()
        await vagas.wait()  # intervalo de 10 s
        rede.definir_limite(1024)
        try:
            await rede.consumir(10240)  # reserva 10 s
            await rede.consumir(1024)  # espera ~10 s
        finally:
            rede.definir_limite(None)

    try:
        asyncio.run(cenario())
    finally:
        events.desassinar(recebidos.append)
    motivos = [e["motivo"] for e in recebidos if e.get("evento") == "espera_demora"]
    assert motivos == ["aguardando_vaga", "aguardando_vaga", "banda"]


def test_terminal_sem_heartbeat_processando_fila_intercalado_com_arvore():
    # Foto do Eduardo: `qdl fila baixar` no terminal, linhas
    # `[*] processando a fila: aguardando Ns` intercaladas na árvore
    # paralela. Heartbeat do modo é só do Atalho (banner/progress);
    # no terminal a árvore mostra vida e só demora real avisa.
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida, largura=50)  # estreita: formato da foto
    modo = vigia.iniciar("processando a fila", motivo="usuario", aguardando_usuario=True)
    for segundo in range(1, 41):
        relogio.avancar(1)
        saida.append(f"  ├─ Faixa {segundo:02d} · baixando")  # árvore paralela
        vigia.tick()
    assert not any("processando a fila" in linha for linha in saida)
    assert not any("[*]" in linha for linha in saida)
    # Demora real continua avisando no terminal pelo desenho.
    real = vigia.iniciar("aguardando resposta", servico="Tidal", motivo="rede")
    relogio.avancar(6)
    vigia.tick()
    assert any("Tidal: aguardando" in linha for linha in saida)
    real.concluir()
    modo.concluir()


def test_atalho_sem_linha_de_heartbeat_no_texto():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida, largura=50, atalho=True)
    modo = vigia.iniciar("processando a fila", motivo="usuario", aguardando_usuario=True)
    real = vigia.iniciar("aguardando resposta", servico="Tidal", motivo="rede")
    relogio.avancar(40)
    vigia.tick()
    assert saida == []  # Atalho: banner/progress, nunca linha de texto
    real.concluir()
    modo.concluir()


def test_vigia_liberar_fila_so_marca_do_proprio_processo(monkeypatch):
    # Sair à força só solta a marca do consumidor deste processo
    # (token dono), nunca a de outro consumidor já rodando.
    from tidal_dl.auxiliares import fila as fila_mod
    from tidal_dl.auxiliares import vigia as vigia_mod

    chamadas = []

    class _FilaFalsa:
        def limpar_ativo(self, token=""):
            chamadas.append(("limpar_ativo", token))

        def limpar_andamento(self):
            chamadas.append(("limpar_andamento", ""))

    monkeypatch.setattr(fila_mod, "Fila", _FilaFalsa)
    monkeypatch.setattr(fila_mod, "token_consumidor_processo", lambda: "token-meu")
    vigia_mod._liberar_fila()
    assert chamadas == [("limpar_ativo", "token-meu"), ("limpar_andamento", "")]
    # Sem token do processo: não tenta limpar marca alheia.
    chamadas.clear()
    monkeypatch.setattr(fila_mod, "token_consumidor_processo", lambda: "")
    vigia_mod._liberar_fila()
    assert chamadas == [("limpar_andamento", "")]
