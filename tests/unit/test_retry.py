"""Modo retry da fila única vista do tidal-dl-ultra.

Desenho aprovado (2026-12-23): `tidal-dl retry`, `tidal-dl fila retry`
e `python3 -m tidal_dl.fila retry` baixam de novo só o que
faltou/falhou (`.falhou`, ordem original, um por vez, dono/perfil do
item), pendentes intocados, prontas puladas, completou sai, faltou
continua falho com falta/motivo real e tentativas+1, JSON parcial
lido mesmo com código 1 (13/13 completo não vira falha), banner
`Retry i/N · nome` ≤ 32, resumo texto puro nome/novas/já estavam.
Sem rede nem programa irmão real (falsos por evento/script)."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from tidal_dl.utils import get_config_paths

from tidal_dl import cli, events, fila, ui
from tidal_dl.auxiliares import atalho as atalho_mod
from tidal_dl.nucleo.exceptions import AuthenticationError

pytestmark = pytest.mark.unit

T1 = "https://tidal.com/album/111"
T2 = "https://tidal.com/album/222"
Q_OK = "https://play.qobuz.com/album/ok13"
Q_PARCIAL = "https://play.qobuz.com/album/parcial1"


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch, tmp_path):
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("ULTRA_DL_FILA_DIR", str(tmp_path / "fila-unica"))
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "0")
    monkeypatch.setenv("NO_COLOR", "1")
    for variavel in (
        "TIDAL_DL_IOS_HOME",
        "TIDAL_DL_PROFILE",
        "TIDAL_DL_ATALHO",
        "ULTRA_DL_FILA_SESSAO",
        "ULTRA_DL_FILA_POSICAO",
        "ULTRA_DL_FILA_MODO",
        "TIDAL_DL_FILA_DIR",
        "QOBUZ_DL_FILA_DIR",
        "ULTRA_DL_QOBUZ_CMD",
        "ULTRA_DL_TIDAL_CMD",
        "FORCE_COLOR",
    ):
        monkeypatch.delenv(variavel, raising=False)
    fila._ultimo_erro.clear()
    yield
    events.reiniciar()
    ui.configure(quiet=False, verbose=False, color=None)
    ui.padrao.espelho = None


def _config(tmp_path) -> None:
    paths = get_config_paths()
    os.makedirs(paths["config_path"], exist_ok=True)
    Path(paths["config_file"]).write_text(
        f"[tidal]\ndirectory = {tmp_path / 'downloads'}\nvideo_directory = {tmp_path / 'videos'}\n",
        encoding="utf-8",
    )


class _TidalFalso:
    """Emite eventos de álbum com novas/puladas/falhas por URL."""

    cenarios: dict = {}
    baixados: list = []
    deslogado = False

    def __init__(self, settings, paths=None):
        self.settings = settings
        self.paths = paths
        self.api = None

    async def initialize(self):
        if _TidalFalso.deslogado:
            raise AuthenticationError("Você não está logado")
        self.api = object()
        return self

    async def download_urls(self, urls, include_eps=False):
        falhas_total = 0
        for url in urls:
            _TidalFalso.baixados.append(url)
            novas, puladas, falhas = _TidalFalso.cenarios.get(url, (1, 0, []))
            total = novas + puladas + len(falhas)
            pasta = f"/m/{url.rsplit('/', 1)[-1]}"
            events.lancamento_iniciado(pasta, "album", "WILD", "KATSEYE", "1", total)
            numero = 0
            for _ in range(puladas):
                numero += 1
                events.faixa(pasta, numero, f"t{numero}", f"Faixa {numero}", "KATSEYE", "pulada")
            for _ in range(novas):
                numero += 1
                events.faixa(pasta, numero, f"t{numero}", f"Faixa {numero}", "KATSEYE", "concluido")
            for titulo_faixa, motivo in falhas:
                numero += 1
                falhas_total += 1
                events.faixa(pasta, numero, f"t{numero}", titulo_faixa, "KATSEYE", "falha", motivo)
            events.lancamento_concluido(
                pasta,
                not falhas,
                tipo="album",
                titulo="WILD",
                artista="KATSEYE",
                resumo={
                    "total": total,
                    "concluidas": novas,
                    "puladas": puladas,
                    "falhas": len(falhas),
                    "pendentes": 0,
                },
                faixas_novas=novas,
            )
        return {"ok": len(urls), "failed": falhas_total}

    async def aclose(self):
        pass


@pytest.fixture
def tidal_falso(monkeypatch, tmp_path):
    _TidalFalso.cenarios = {}
    _TidalFalso.baixados = []
    _TidalFalso.deslogado = False
    monkeypatch.setattr(cli, "TidalDL", _TidalFalso)
    _config(tmp_path)
    return _TidalFalso


def _qobuz_falso(tmp_path, monkeypatch) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    registro = tmp_path / "chamadas-qdl.jsonl"
    corpo = (
        "import json, os, sys\n"
        "with open(os.environ['QDL_REGISTRO'], 'a', encoding='utf-8') as f:\n"
        "    f.write(json.dumps([*sys.argv[1:], os.environ.get('ULTRA_DL_FILA_SESSAO',''),"
        " os.environ.get('ULTRA_DL_FILA_POSICAO',''), os.environ.get('ULTRA_DL_FILA_MODO','')]) + '\\n')\n"
        "link = sys.argv[-1]\n"
        "if 'ok13' in link:\n"
        "    dados = {'ok': False, 'programa': 'qobuz', 'novas': 1, 'puladas': 12,"
        " 'prontas': 13, 'total': 13, 'falhas': 0, 'itens': [{'programa': 'qobuz',"
        " 'tipo': 'Álbum', 'nome': 'KATSEYE — WILD', 'novas': 1, 'puladas': 12,"
        " 'prontas': 13, 'total': 13, 'falhas': 0, 'faltaram': [], 'ok': False}]}\n"
        "    codigo = 1\n"
        "elif 'parcial' in link:\n"
        "    dados = {'ok': False, 'programa': 'qobuz', 'novas': 0, 'puladas': 12,"
        " 'prontas': 12, 'total': 13, 'falhas': 1, 'motivo': 'tempo esgotado (rede)',"
        " 'itens': [{'programa': 'qobuz', 'tipo': 'Álbum', 'nome': 'KATSEYE — WILD',"
        " 'novas': 0, 'puladas': 12, 'prontas': 12, 'total': 13, 'falhas': 1,"
        " 'faltaram': [{'numero': '07', 'titulo': 'Hootie Frutti',"
        " 'motivo': 'tempo esgotado (rede)'}], 'parcial': True, 'ok': False}]}\n"
        "    codigo = 1\n"
        "else:\n"
        "    dados = {'ok': True, 'programa': 'qobuz', 'novas': 2, 'puladas': 0,"
        " 'prontas': 2, 'total': 2, 'falhas': 0, 'itens': [{'programa': 'qobuz',"
        " 'tipo': 'Álbum', 'nome': 'Artista — Disco', 'novas': 2, 'puladas': 0,"
        " 'prontas': 2, 'total': 2, 'falhas': 0, 'faltaram': [], 'ok': True}]}\n"
        "    codigo = 0\n"
        "if '--atalho-json' in sys.argv:\n"
        "    print(json.dumps(dados))\n"
        "sys.exit(codigo)\n"
    )
    if sys.platform == "win32":
        (bin_dir / "qdl.py").write_text(corpo, encoding="utf-8")
        script = bin_dir / "qdl.bat"
        script.write_text(
            f'@echo off\r\n"{sys.executable}" "%~dp0qdl.py" %*\r\nexit /b %ERRORLEVEL%\r\n',
            encoding="utf-8",
            newline="",
        )
    else:
        script = bin_dir / "qdl"
        script.write_text("#!/usr/bin/env python3\n" + corpo, encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.delenv("ULTRA_DL_QOBUZ_CMD", raising=False)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("QDL_REGISTRO", str(registro))
    return registro


def _falho(f: fila.Fila, link: str, motivo: str = "parcial", perfil: str = "") -> fila.Item:
    f.adicionar(link, perfil=perfil)
    item = f.reivindicar()
    assert item is not None
    f.falhar(item, motivo)
    return f.falhos()[-1]


# -- títulos ≤ 32 -------------------------------------------------------------


def test_titulos_retry_cabem_em_32_sem_1_de_1():
    assert fila.titulo_retry(1, 3, "KATSEYE — WILD") == "Retry 1/3 · KATSEYE — WILD"
    assert fila.titulo_retry(1, 1, "KATSEYE — WILD") == "Retry · KATSEYE — WILD"
    assert "1/1" not in fila.titulo_retry(1, 1, "X")
    assert fila.titulo_falta(1) == "Retry · falta 1 faixa"
    assert fila.titulo_falta(2) == "Retry · faltam 2 faixas"
    for nome in ("Artista Muito Longo Mesmo — Título Também Bem Longo 🎵🎵🎵", "A" * 80):
        titulo = fila.titulo_retry(12, 34, nome)
        assert len(titulo) <= 32, titulo


def test_banner_retry_telas_ate_32_e_sessao_externa(monkeypatch):
    monkeypatch.setenv("ULTRA_DL_FILA_SESSAO", "1")
    monkeypatch.setenv("ULTRA_DL_FILA_POSICAO", "1/3")
    monkeypatch.setenv("ULTRA_DL_FILA_MODO", "retry")
    assert atalho_mod.modo_sessao_externa() == "retry"
    relogio = [0.0]
    a = atalho_mod.Atalho(executar=lambda c: 0, relogio=lambda: relogio[0], modo_retry=True)
    a.fila_ativa = True
    a.definir_link(1, 3, 2, retry=True, nome="KATSEYE — WILD", falta=1)
    assert a.titulo() == "Retry 1/3 · KATSEYE — WILD"
    relogio[0] = 2.6
    assert a.titulo() == "Retry · falta 1 faixa"
    for passo in range(20):
        relogio[0] = passo * 2.5
        assert len(a.titulo()) <= 32


# -- consumidor de falhos -----------------------------------------------------


def test_consumir_falhos_so_falhos_ordem_pendente_intocado(tmp_path):
    f = fila.Fila(str(tmp_path / "fila"))
    _falho(f, T1)
    _falho(f, T2)
    f.adicionar("https://tidal.com/album/333")
    tentados = []

    async def baixar(item, posicao, total):
        tentados.append((posicao, total, item.link))
        if item.link == T2:
            raise RuntimeError("parcial: 12/13 faixas prontas; falta 1 faixa: tempo esgotado (rede)")

    resultado = asyncio.run(fila.consumir_falhos(baixar, f))
    assert tentados == [(1, 2, T1), (2, 2, T2)]
    assert [i.link for i in resultado.concluidos] == [T1]
    assert [i.link for i in f.pendentes()] == ["https://tidal.com/album/333"]
    falhos = f.falhos()
    assert len(falhos) == 1 and falhos[0].link == T2
    assert falhos[0].tentativas == 2  # 1 do baixar + 1 do retry
    assert "tempo esgotado" in falhos[0].motivo
    assert resultado.codigo == 1


def test_consumir_falhos_n_ocupada_e_ctrlc(tmp_path):
    f = fila.Fila(str(tmp_path / "fila"))
    _falho(f, T1)
    _falho(f, T2)
    tentados = []

    async def baixar(item, posicao, total):
        tentados.append(item.link)

    asyncio.run(fila.consumir_falhos(baixar, f, somente=2))
    assert tentados == [T2] and [i.link for i in f.falhos()] == [T1]
    with pytest.raises(ValueError, match="retry 9 não existe"):
        asyncio.run(fila.consumir_falhos(baixar, f, somente=9))
    f.marcar_ativo()
    try:
        with pytest.raises(fila.FilaOcupada):
            asyncio.run(fila.consumir_falhos(baixar, f))
    finally:
        f.limpar_ativo()
    assert [i.link for i in f.falhos()] == [T1]  # ocupada não mexeu

    async def interrompe(item, posicao, total):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        asyncio.run(fila.consumir_falhos(interrompe, f))
    falhos = f.falhos()
    assert [i.link for i in falhos] == [T1]
    assert falhos[0].tentativas == 1  # Ctrl+C não soma tentativa


def test_orfao_de_retry_volta_a_falho_e_simular_lista(tmp_path, capsys):
    f = fila.Fila(str(tmp_path / "fila"))
    item = _falho(f, T1)
    item.parcial = {"prontas": 12, "total": 13, "faltaram": [{"numero": "07", "titulo": "Hootie Frutti"}]}
    f._gravar(item.caminho, item)
    reivindicado = f.reivindicar_falho(f.falhos()[0])
    assert reivindicado is not None and reivindicado.estado == "andamento"
    # Simular conta o órfão sem mover nada.
    assert fila.executar("retry", ["--simular"], f) == 0
    saida = capsys.readouterr().out
    assert "Retry · falta 1 faixa" in saida and "baixaria aqui" in saida
    assert f.em_andamento() and not f.falhos()
    # Consumidor recupera p/ falho (não pendente) e tenta.
    tentados = []

    async def baixar(item, posicao, total):
        tentados.append(item.link)

    asyncio.run(fila.consumir_falhos(baixar, f))
    assert tentados == [T1] and not f.falhos() and not f.pendentes()


def test_item_json_do_ultra_core_preservado(tmp_path):
    f = fila.Fila(str(tmp_path / "fila"))
    os.makedirs(f.dir, exist_ok=True)
    caminho = os.path.join(f.dir, "00000000000000000001-abc.falhou")
    Path(caminho).write_text(
        json.dumps(
            {
                "id": "abc",
                "link": T1,
                "programa": "tidal",
                "perfil": "casa",
                "flags": ["--quality", "high"],
                "tentativas": 2,
                "erro": "parcial",
                "nome": "KATSEYE — WILD",
                "parcial": {"prontas": 12, "total": 13, "faltaram": [{"numero": "07"}]},
                "origem_andamento": "retry",
                "criado_em": 123,
            }
        ),
        encoding="utf-8",
    )
    item = f.falhos()[0]
    assert (item.perfil, item.tentativas, item.nome_aprendido) == ("casa", 2, "KATSEYE — WILD")
    assert fila.falta_conhecida(item) == 1
    f.falhar(item, "parcial de novo")
    dados = json.loads(Path(item.caminho).read_text(encoding="utf-8"))
    assert dados["tentativas"] == 3 and dados["criado_em"] == 123
    assert dados["parcial"]["prontas"] == 12 and "origem_andamento" not in dados


def test_detalhe_completo_13_de_13_vence_codigo_1():
    dados = {
        "ok": False,
        "prontas": 13,
        "total": 13,
        "falhas": 0,
        "itens": [
            {
                "nome": "KATSEYE — WILD",
                "novas": 1,
                "puladas": 12,
                "prontas": 13,
                "total": 13,
                "falhas": 0,
                "faltaram": [],
                "ok": False,
            }
        ],
    }
    detalhe = fila.detalhe_do_json(dados)
    assert detalhe["completo"] is True
    assert (detalhe["novas"], detalhe["ja_estavam"]) == (1, 12)
    resultado = fila._resultado_delegacao("tidal", 1, dados)
    assert resultado["ok"] is True and resultado["motivo"] == ""
    parcial = fila.detalhe_do_json(
        {
            "itens": [
                {
                    "nome": "KATSEYE — WILD",
                    "novas": 0,
                    "puladas": 12,
                    "prontas": 12,
                    "total": 13,
                    "falhas": 1,
                    "faltaram": [
                        {"numero": "07", "titulo": "Hootie Frutti", "motivo": "tempo esgotado (rede)"}
                    ],
                }
            ]
        }
    )
    motivo = fila.motivo_do_detalhe(parcial, "tidal")
    assert "12/13" in motivo and "07 Hootie Frutti" in motivo
    assert "código 1" not in motivo and "111" not in motivo


# -- simular / porta leve -----------------------------------------------------


def test_simular_sem_falha_e_n_invalido(tmp_path, capsys):
    f = fila.Fila(str(tmp_path / "fila"))
    assert fila.executar("retry", ["--simular"], f) == 0
    assert capsys.readouterr().out.strip() == "Nenhuma falha para repetir."
    _falho(f, Q_PARCIAL)
    assert fila.executar("retry", ["9", "--simular"], f) == 2
    assert "retry 9 não existe" in capsys.readouterr().err
    f.marcar_ativo()
    try:  # simular lista mesmo com consumidor ativo, sem mexer
        assert fila.executar("retry", ["--simular"], f) == 0
        saida_sim = capsys.readouterr().out
        assert "qobuz-dl-ultra" in saida_sim and "Retry" in saida_sim
    finally:
        f.limpar_ativo()
    assert len(f.falhos()) == 1


def test_porta_leve_retry_simular_subprocesso(tmp_path):
    env = dict(os.environ, ULTRA_DL_FILA_DIR=str(tmp_path / "fila"))
    f = fila.Fila(str(tmp_path / "fila"))
    _falho(f, T1)
    proc = subprocess.run(
        [sys.executable, "-m", "tidal_dl.fila", "retry", "--simular"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "Retry" in proc.stdout and "baixaria aqui" in proc.stdout
    assert "\x1b" not in proc.stdout


# -- CLI: tidal-dl retry / fila retry -----------------------------------------


def test_cli_retry_atalho_sem_falha_texto_codigo_zero(tidal_falso, capsys):
    for argv in (["retry", "--atalho"], ["fila", "retry", "--atalho"], ["retry", "--simular"]):
        assert asyncio.run(cli.async_main(argv)) == 0, argv
        saida = capsys.readouterr()
        assert saida.out.strip() == "Nenhuma falha para repetir.", argv
        assert "\x1b" not in saida.out and "{" not in saida.out


def test_cli_retry_atalho_parcial_completa_13_de_13(tidal_falso, capsys):
    f = fila.Fila()
    _falho(f, T1, "parcial: 12/13 faixas prontas")
    f.guardar_nome("tidal:album:111", "KATSEYE — WILD")
    tidal_falso.cenarios[T1] = (1, 12, [])  # 1 nova, 12 já estavam
    assert asyncio.run(cli.async_main(["retry", "--atalho"])) == 0
    saida = capsys.readouterr().out
    assert "✓ Retry · 13/13 faixas" in saida
    assert "[ TIDAL · ÁLBUM ]" in saida and "KATSEYE — WILD" in saida
    assert "1 nova · 12 já estavam" in saida
    assert "{" not in saida and "\x1b" not in saida
    assert not f.falhos()


def test_cli_retry_falta_de_novo_continua_falho_com_motivo(tidal_falso, capsys):
    f = fila.Fila()
    _falho(f, T1)
    tidal_falso.cenarios[T1] = (0, 12, [("Hootie Frutti", "tempo esgotado (rede)")])
    assert asyncio.run(cli.async_main(["fila", "retry", "--atalho"])) == 0  # Atalho sai 0
    saida = capsys.readouterr().out
    assert "Retry parcial · 12/13 faixas" in saida
    assert "falhou:" in saida and "Hootie Frutti" in saida
    assert "tempo esgotado (rede)" in saida
    assert "rode `tidal-dl retry` de novo depois" in saida
    falhos = f.falhos()
    assert len(falhos) == 1 and falhos[0].tentativas == 2
    assert "Hootie Frutti" in falhos[0].motivo or "falta 1 faixa" in falhos[0].motivo
    assert falhos[0].parcial.get("prontas") == 12


def test_cli_retry_delega_qobuz_completo_codigo_1_e_perfil(tidal_falso, tmp_path, monkeypatch, capsys):
    registro = _qobuz_falso(tmp_path, monkeypatch)
    f = fila.Fila()
    _falho(f, Q_OK, perfil="casa")
    assert asyncio.run(cli.async_main(["retry", "--atalho"])) == 0
    saida = capsys.readouterr().out
    assert "✓ Retry · 13/13 faixas" in saida
    assert "[ QOBUZ · ÁLBUM ]" in saida and "KATSEYE — WILD" in saida
    assert "1 nova · 12 já estavam" in saida
    assert not f.falhos()  # completo sai mesmo com código 1 do dono
    chamada = json.loads(registro.read_text(encoding="utf-8").splitlines()[0])
    assert "--perfil" in chamada and "casa" in chamada
    assert "--atalho" in chamada and "--atalho-json" in chamada
    assert chamada[-3:] == ["1", "1/1", "retry"]  # sessão, posição, modo


def test_cli_retry_login_ausente_fica_falho_e_segue(tidal_falso, tmp_path, monkeypatch, capsys):
    _qobuz_falso(tmp_path, monkeypatch)
    f = fila.Fila()
    _falho(f, T1)
    _falho(f, Q_OK)
    tidal_falso.deslogado = True
    assert asyncio.run(cli.async_main(["retry", "--atalho"])) == 0
    saida = capsys.readouterr().out
    assert "login" in saida.lower()
    falhos = f.falhos()
    assert [i.link for i in falhos] == [T1]  # Qobuz completou e saiu
    assert "tidal-dl login" in falhos[0].motivo


def test_cli_retry_dono_ausente_fica_falho_com_instrucao(tidal_falso, monkeypatch, capsys):
    monkeypatch.setattr(fila, "comando_do_programa", lambda programa: None)
    f = fila.Fila()
    _falho(f, Q_PARCIAL)
    assert asyncio.run(cli.async_main(["retry"])) == 1
    saida = capsys.readouterr().out
    assert "Retry" in saida and "não instalado" in saida
    falhos = f.falhos()
    assert len(falhos) == 1 and "pip install qobuz-dl-ultra" in falhos[0].motivo
    assert "tidal-dl retry" in falhos[0].motivo


def test_cli_retry_n_so_o_segundo_e_ocupada(tidal_falso, capsys):
    f = fila.Fila()
    _falho(f, T1)
    _falho(f, T2)
    assert asyncio.run(cli.async_main(["retry", "2"])) == 0
    capsys.readouterr()
    assert tidal_falso.baixados == [T2]
    assert [i.link for i in f.falhos()] == [T1]
    f.marcar_ativo()
    try:
        assert asyncio.run(cli.async_main(["retry", "--atalho"])) == 1
        saida = capsys.readouterr().out
        assert "Outro download da fila já está rodando" in saida
    finally:
        f.limpar_ativo()
    assert [i.link for i in f.falhos()] == [T1]


def test_cli_retry_pasta_continua_sentinela(tidal_falso, monkeypatch, tmp_path, capsys):
    chamadas = []

    async def run_retry_falso(tidal, root):
        chamadas.append(root)
        return 0

    import tidal_dl.biblioteca.retry_missing as retry_missing

    monkeypatch.setattr(retry_missing, "run_retry", run_retry_falso)
    f = fila.Fila()
    _falho(f, T1)  # mesmo com falho, PASTA é sentinela
    assert asyncio.run(cli.async_main(["retry", str(tmp_path / "musicas")])) == 0
    assert chamadas == [str(tmp_path / "musicas")]
    assert len(f.falhos()) == 1


def test_cli_retry_flag_do_item_nao_conclui_sem_baixar(tidal_falso, capsys):
    f = fila.Fila()
    item = _falho(f, T1)
    item.flags = ["--dry-run"]
    f._gravar(item.caminho, item)
    assert asyncio.run(cli.async_main(["retry"])) == 1
    saida = capsys.readouterr().out
    assert "--dry-run" in saida
    assert tidal_falso.baixados == []
    assert len(f.falhos()) == 1


def test_home_linha_retry():
    from tidal_dl.ui import welcome

    assert welcome.COMMAND_DESCRIPTIONS_PT["retry"].startswith("baixa de novo só o que faltou/falhou na fila")
    assert "retry" in welcome.COMMAND_DESCRIPTIONS_PT["fila"]


def test_cli_retry_terminal_resumo_nome_novas_ja_estavam(tidal_falso, capsys):
    f = fila.Fila()
    _falho(f, T1)
    tidal_falso.cenarios[T1] = (1, 12, [])
    assert asyncio.run(cli.async_main(["retry"])) == 0
    saida = capsys.readouterr().out
    assert "✓ Retry · 13/13 faixas" in saida
    assert "KATSEYE — WILD" in saida
    assert "1 nova · 12 já estavam" in saida


def test_devin_delegado_completo_nao_remove_nativo_deslogado(tidal_falso, tmp_path, monkeypatch, capsys):
    """Qobuz 13/13 delegado, depois Tidal deslogado: Tidal fica falho."""
    _qobuz_falso(tmp_path, monkeypatch)
    f = fila.Fila()
    _falho(f, Q_OK)
    _falho(f, T1)
    tidal_falso.deslogado = True
    codigo = asyncio.run(cli.async_main(["retry", "--atalho"]))
    saida = capsys.readouterr().out
    assert codigo == 0  # Atalho: processou, resumo diz a falha (iOS)
    restantes = fila.Fila().falhos()
    assert [i.link for i in restantes] == [T1]
    assert "login" in restantes[0].motivo
    assert "13/13" in saida


def test_devin_discografia_excecao_vence_detalhe_completo(tmp_path):
    """Álbum que falhou sem anunciar: exceção mantém o item falho."""
    f = fila.Fila(str(tmp_path / "fila"))
    _falho(f, T1)

    async def baixar(item, posicao, total):
        raise RuntimeError("um álbum da discografia falhou")

    resultado = asyncio.run(
        fila.consumir_falhos(
            baixar, f, detalhe_de=lambda item: {"completo": True, "total": 13, "prontas": 13}
        )
    )
    assert not resultado.concluidos
    assert len(f.falhos()) == 1


def test_devin_simular_nao_importa_fila_antiga(tmp_path, capsys):
    """Simulação é só leitura: item antigo não entra na compartilhada."""
    antiga = tmp_path / "antiga"
    antiga.mkdir()
    (antiga / "item.falhou").write_text(f"{T1}\n", encoding="utf-8")
    compartilhada = tmp_path / "compartilhada"
    f = fila.Fila(str(compartilhada), antigas=[(str(antiga), "")])
    assert fila.executar("retry", ["--simular"], f) == 0
    saida = capsys.readouterr().out
    assert "baixaria aqui" in saida  # projeta o falho antigo sem gravar
    assert not list(compartilhada.glob("*.falhou"))
    assert (antiga / "item.falhou").exists()


def test_devin_retry_aplica_so_videos_gravado_no_item(tidal_falso, tmp_path, monkeypatch, capsys):
    """Item falho com --so-videos: retry nativo baixa só vídeos."""
    f = fila.Fila()
    item = _falho(f, T1)
    item.flags = ["--so-videos"]
    f._gravar(item.caminho, item)
    visto = {}
    original = _TidalFalso.download_urls

    async def baixar(self, urls, include_eps=False):
        visto["so_videos"] = self.settings.so_videos
        return await original(self, urls, include_eps)

    monkeypatch.setattr(_TidalFalso, "download_urls", baixar)
    codigo = asyncio.run(cli.async_main(["retry", "--atalho"]))
    capsys.readouterr()
    assert codigo == 0
    assert visto["so_videos"] is True


def test_devin_simular_posicao_igual_ao_real_com_fila_antiga(tmp_path, capsys):
    """Falho antigo anterior numera igual na simulação e no retry real."""
    antiga = tmp_path / "antiga"
    antiga.mkdir()
    (antiga / "00000000000000000001-a.falhou").write_text(f"{T1}\n", encoding="utf-8")
    compartilhada = tmp_path / "compartilhada"
    _falho(fila.Fila(str(compartilhada), antigas=[]), T2)
    f = fila.Fila(str(compartilhada), antigas=[(str(antiga), "")])
    assert fila.executar("retry", ["1", "--simular"], f) == 0
    assert "Retry 1/2" in capsys.readouterr().out
    # Nada gravado: o item antigo não foi importado (nome exato — glob
    # "*a.falhou" casaria o hex aleatório do item T2 terminando em "a").
    assert not (compartilhada / "00000000000000000001-a.falhou").exists()


def test_devin_discografia_problema_vence_completo(tmp_path):
    """Problema subiu (álbum sem anunciar): completo não conclui."""
    f = fila.Fila(str(tmp_path / "fila"))
    _falho(f, T1)
    problemas = [0]

    async def baixar(item, posicao, total):
        problemas[0] = 1

    resultado = asyncio.run(
        fila.consumir_falhos(
            baixar,
            f,
            problemas=lambda: problemas[0],
            detalhe_de=lambda item: {"completo": True, "total": 10, "prontas": 10},
        )
    )
    assert not resultado.concluidos and len(f.falhos()) == 1


def test_devin_coletor_terminal_nao_duplica_pasta_trabalho_final(tidal_falso, tmp_path, monkeypatch, capsys):
    """Faixa na pasta de trabalho + conclusão na final: conta uma vez."""
    f = fila.Fila()
    _falho(f, T1)

    async def baixar(self, urls, include_eps=False):
        events.lancamento_iniciado("/m/trabalho", "album", "WILD", "KATSEYE", "1", 3)
        events.faixa("/m/trabalho", 1, "t1", "Faixa 1", "KATSEYE", "concluido")
        events.faixa("/m/trabalho/CD1", 2, "t2", "Faixa 2", "KATSEYE", "concluido")
        events.faixa("/m/trabalho", 3, "t3", "Faixa 3", "KATSEYE", "falha", "rede")
        events.lancamento_concluido(
            "/m/final",
            False,
            tipo="album",
            titulo="WILD",
            artista="KATSEYE",
            resumo={"total": 3, "concluidas": 2, "puladas": 0, "falhas": 1, "pendentes": 0},
            faixas_novas=2,
        )
        return {"ok": 0, "failed": 1}

    monkeypatch.setattr(_TidalFalso, "download_urls", baixar)
    codigo = asyncio.run(cli.async_main(["retry"]))
    saida = capsys.readouterr().out
    assert codigo == 1
    assert "2/3" in saida and "4/" not in saida
    assert len(fila.Fila().falhos()) == 1


def test_devin_retry_real_importa_falho_so_da_fila_antiga(tmp_path):
    """Consulta simulada não desliga a migração do retry real seguinte."""
    antiga = tmp_path / "antiga"
    antiga.mkdir()
    (antiga / "00000000000000000001-a.falhou").write_text(f"{T1}\n", encoding="utf-8")
    f = fila.Fila(str(tmp_path / "compartilhada"), antigas=[(str(antiga), "")])
    _sel, total = fila.selecionar_falhos(f, simular=True)
    assert total == 1
    tentados = []

    async def baixar(item, posicao, total):
        tentados.append(item.link)

    resultado = asyncio.run(fila.consumir_falhos(baixar, f))
    assert tentados == [T1] and len(resultado.concluidos) == 1
