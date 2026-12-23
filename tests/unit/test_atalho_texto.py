"""Contrato do Atalho iOS: tudo que volta como resultado é texto puro.

Pedido do Eduardo (2026-12-23): "Tudo o que for devolvido como
resultado pro atalho tem que vir em texto" e "Eu só não quero mudar
antes de testar, então gere testes para o atalho". Esta suíte é
caracterização ANTES de qualquer correção (mesma fatia do ultra-core
PR #51, vista do tidal-dl-ultra): prova o contrato nas superfícies
que o Atalho roda -- porta leve ``python3 -m tidal_dl.fila ...``,
``tidal-dl fila ...``, ``tidal-dl dl --atalho @fila``,
``tidal-dl dl LINK @fila`` e ``dl --atalho LINK`` -- e no contrato
interno entre programas (sessão externa ``ULTRA_DL_FILA_SESSAO``/
``POSICAO`` e a linha ``--atalho-json`` do delegado, que só o
programa pai captura).

Texto puro aqui quer dizer, no resultado que o Atalho recebe
(stdout, e o stderr que o Long Command também devolve): pt-BR
legível, sem JSON cru, sem ANSI/cor, sem caixa de terminal, sem
traceback e sem token/query de URL. Erro de uso vai para o stderr
(também em texto, sem traceback) com código de saída próprio; o JSON
interno só aparece quando o pai pede ``--atalho --atalho-json`` para
capturar -- nunca no ``--atalho`` sozinho, que é o comando do
Atalho (Long Command).

Onde o código atual ainda vaza, o teste do contrato desejado fica
como ``xfail(strict=True)`` nomeando o vazamento: é a evidência para
o Eduardo decidir a correção depois, sem mergear vermelho e sem
mudar produção nesta fatia. Quando a correção entrar, o strict
avisa para tirar o xfail.

Nenhum teste toca rede nem baixa nada: o Tidal é um falso que emite
os eventos do downloader e o Qobuz delegado é um script falso
(argv/ambiente gravados, banner, resumo do link e linha JSON como
os de verdade).
"""

from __future__ import annotations

import asyncio
import configparser
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from tidal_dl.utils import get_config_paths

from tidal_dl import cli, events, fila, ui
from tidal_dl.auxiliares import atalho as atalho_mod
from tidal_dl.auxiliares import hooks as hooks_mod
from tidal_dl.nucleo.exceptions import AuthenticationError

pytestmark = pytest.mark.unit

T1 = "https://tidal.com/album/111"
T_QUERY = "https://tidal.com/album/111?code=SEGREDO123"
Q1 = "https://play.qobuz.com/album/abc123"
Q_QUERY = "https://play.qobuz.com/album/abc123?token=SEGREDO123"
INVALIDO = "https://exemplo.com/x"
INVALIDO_QUERY = "https://exemplo.com/x?code=SEGREDO123"
SEGREDO = "SEGREDO123"
MARCADOR_FILHO = "marcador-interno-do-filho"
_CAIXA = "╭╮╰╯│├┤┬┴┼─━═║┌┐└┘"


def assert_texto_puro(saida: str, *, sem_url: bool = False, caixa: bool = False) -> None:
    """O resultado do Atalho: texto legível, nada de máquina vazando.

    ``caixa=True`` só para home/ajuda do terminal, cujo desenho com
    caixa é aprovado e não é comando do Atalho: ali o contrato
    cobrado é sem cor/JSON/traceback em pipe.
    """
    assert "\x1b" not in saida, f"ANSI/cor no resultado: {saida!r}"
    assert "Traceback" not in saida, f"traceback no resultado: {saida!r}"
    assert SEGREDO not in saida, f"token/query no resultado: {saida!r}"
    assert MARCADOR_FILHO not in saida, f"JSON do filho vazou: {saida!r}"
    if not caixa:
        achada = [c for c in _CAIXA if c in saida]
        assert not achada, f"caixa de terminal no resultado: {achada} em {saida!r}"
    if sem_url:
        assert "http://" not in saida and "https://" not in saida, f"URL crua: {saida!r}"
    for linha in saida.splitlines():
        texto = linha.strip().strip("│").strip()
        if texto.startswith(("{", "[")) and texto.endswith(("}", "]")) and ":" in texto:
            try:
                dados = json.loads(texto)
            except ValueError:
                continue
            raise AssertionError(f"linha JSON crua no resultado: {linha!r} -> {dados!r}")


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch, tmp_path):
    """Config/fila isoladas, sem rede de nome, sem sessão herdada."""
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("ULTRA_DL_FILA_DIR", str(tmp_path / "fila-unica"))
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "0")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    for variavel in (
        "TIDAL_DL_IOS_HOME",
        "TIDAL_DL_PROFILE",
        "TIDAL_DL_ATALHO",
        "ULTRA_DL_FILA_SESSAO",
        "ULTRA_DL_FILA_POSICAO",
        "TIDAL_DL_FILA_DIR",
        "QOBUZ_DL_FILA_DIR",
        "ULTRA_DL_QOBUZ_CMD",
        "ULTRA_DL_TIDAL_CMD",
    ):
        monkeypatch.delenv(variavel, raising=False)
    fila._ultimo_erro.clear()
    yield
    events.reiniciar()
    ui.configure(quiet=False, verbose=False, color=None)
    ui.padrao.espelho = None


def _config(tmp_path, extra: str = "") -> None:
    """config.ini mínimo (sem assistente de 1ª execução nos testes de CLI)."""
    paths = get_config_paths()
    os.makedirs(paths["config_path"], exist_ok=True)
    Path(paths["config_file"]).write_text(
        "[tidal]\n"
        f"directory = {tmp_path / 'downloads'}\n"
        f"video_directory = {tmp_path / 'videos'}\n"
        f"{extra}",
        encoding="utf-8",
    )


class _TidalFalso:
    """TidalDL falso: emite os eventos do downloader, sem rede nem login."""

    falhar: set = set()
    baixados: list = []
    deslogado = False

    def __init__(self, settings, paths=None):
        self.settings = settings
        self.paths = paths
        self.api = None

    async def initialize(self):
        if _TidalFalso.deslogado:
            raise AuthenticationError("Você não está logado. Rode: tidal-dl login")
        self.api = object()
        return self

    async def download_urls(self, urls, include_eps=False):
        falhas = 0
        for url in urls:
            _TidalFalso.baixados.append(url)
            pasta = f"/m/{url.rsplit('/', 1)[-1].split('?')[0]}"
            events.lancamento_iniciado(pasta, "album", "Disco", "Art", "1", 1)
            if getattr(self.settings, "progress_json", False):
                # O downloader de verdade emite isto por faixa/resumo
                # (downloads/downloader.emitir_progresso, ui.emit_always).
                from tidal_dl.downloads.downloader import emitir_progresso

                emitir_progresso("faixa_iniciada", track_id=1, titulo="Um", artista="Art")
            if url in _TidalFalso.falhar:
                falhas += 1
                events.faixa(pasta, 1, "t1", "Um", "Art", "falha", "erro")
                completo, novas, n_falhas = False, 0, 1
            else:
                events.faixa(pasta, 1, "t1", "Um", "Art", "concluido")
                completo, novas, n_falhas = True, 1, 0
            events.lancamento_concluido(
                pasta,
                completo,
                tipo="album",
                titulo="Disco",
                artista="Art",
                resumo={
                    "total": 1,
                    "concluidas": novas,
                    "puladas": 0,
                    "falhas": n_falhas,
                    "pendentes": 0,
                },
                faixas_novas=novas,
            )
        return {"ok": len(urls) - falhas, "failed": falhas}

    async def aclose(self):
        pass


@pytest.fixture
def tidal_falso(monkeypatch, tmp_path):
    _TidalFalso.falhar = set()
    _TidalFalso.baixados = []
    _TidalFalso.deslogado = False
    monkeypatch.setattr(cli, "TidalDL", _TidalFalso)
    _config(tmp_path)
    return _TidalFalso


def _qobuz_falso(tmp_path, monkeypatch) -> Path:
    """qobuz-dl falso no desenho do contrato real do delegado.

    Imprime banner e resumo do link no stdout, aviso/barulho no
    stderr com ``--aviso``/``--barulhento`` e a linha JSON só com
    ``--atalho-json`` (com marcador interno para provar que ela não
    vaza). Grava argv + sessão/posição em ``QDL_REGISTRO``.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    registro = tmp_path / "chamadas-qdl.jsonl"
    corpo = (
        "import json, os, sys\n"
        "with open(os.environ['QDL_REGISTRO'], 'a', encoding='utf-8') as f:\n"
        "    f.write(json.dumps([*sys.argv[1:], "
        "os.environ.get('ULTRA_DL_FILA_SESSAO', ''), "
        "os.environ.get('ULTRA_DL_FILA_POSICAO', '')]) + '\\n')\n"
        "if '--barulhento' in sys.argv:\n"
        "    print('\\x1b[31mbanner colorido do dono\\x1b[0m')\n"
        "    print('Traceback (most recent call last):')\n"
        f"    print(json.dumps({{'marcador': '{MARCADOR_FILHO}'}}))\n"
        "    print('\\x1b[31mTraceback cru do dono\\x1b[0m', file=sys.stderr)\n"
        "else:\n"
        "    print('banner do dono')\n"
        "    print('resumo do link (deve ser suprimido no atalho)')\n"
        "if '--aviso' in sys.argv:\n"
        "    print('aviso do dono: rede lenta', file=sys.stderr)\n"
        "if '--atalho-json' in sys.argv:\n"
        "    print(json.dumps({'ok': '--falhar' not in sys.argv, 'programa': 'qobuz', "
        "'albuns': 1, 'novas': 2, 'falhas': 1 if '--falhar' in sys.argv else 0, "
        f"'marcador': '{MARCADOR_FILHO}', "
        "'itens': [{'programa': 'qobuz', 'tipo': 'Álbum', 'nome': 'Artista — Disco', "
        "'novas': 2, 'falhas': 0, 'ok': True}]}))\n"
        "sys.exit(3 if '--falhar' in sys.argv else 0)\n"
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
    # Pelo PATH (como no ultra-core): ULTRA_DL_QOBUZ_CMD com caminho
    # do Windows quebra no shlex.split do comando manual (as barras).
    monkeypatch.delenv("ULTRA_DL_QOBUZ_CMD", raising=False)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("QDL_REGISTRO", str(registro))
    return registro


def _chamadas(registro: Path) -> list[list[str]]:
    if not registro.exists():
        return []
    return [json.loads(linha) for linha in registro.read_text(encoding="utf-8").splitlines()]


# --- porta leve: python3 -m tidal_dl.fila AÇÃO ---------------------------------


def test_leve_adicionar_valido_texto_puro_sem_url_crua(tmp_path, capsys):
    f = fila.Fila(str(tmp_path / "fila"))
    assert fila.executar("adicionar", [T_QUERY, Q_QUERY], f) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert saida.err == ""
    assert "Na fila: posição 1" in saida.out
    assert "[ TIDAL · ÁLBUM ] 111" in saida.out
    assert "[ QOBUZ · ÁLBUM ] abc123" in saida.out
    assert "Nenhum download rodando: inicie o Long Command." in saida.out


def test_leve_adicionar_repetido_e_andamento_texto(tmp_path, capsys):
    f = fila.Fila(str(tmp_path / "fila"))
    assert fila.executar("adicionar", [T1], f) == 0
    capsys.readouterr()
    assert fila.executar("adicionar", [T1], f) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "Já está na fila (posição 1)" in saida.out
    assert f.reivindicar() is not None
    assert fila.executar("adicionar", [T1], f) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "Já está sendo baixado agora" in saida.out


def test_leve_adicionar_invalido_texto_no_stdout_codigo_2(tmp_path, capsys):
    # Caracterização: na porta leve o link inválido é resultado do
    # Atalho (stdout, texto pt-BR) com código 2 -- não é stderr.
    f = fila.Fila(str(tmp_path / "fila"))
    assert fila.executar("adicionar", [INVALIDO], f) == 2
    saida = capsys.readouterr()
    assert_texto_puro(saida.out)
    assert saida.err == ""
    assert "Link não reconhecido: só álbum, faixa, playlist, artista" in saida.out
    assert f.pendentes() == []


@pytest.mark.xfail(
    strict=True,
    reason="vazamento: link_curto não corta a query; adicionar inválido "
    "devolve ?code=SEGREDO123 no stdout do Atalho",
)
def test_leve_adicionar_invalido_nao_vaza_query(tmp_path, capsys):
    f = fila.Fila(str(tmp_path / "fila"))
    assert fila.executar("adicionar", [INVALIDO_QUERY], f) == 2
    assert_texto_puro(capsys.readouterr().out)


def test_leve_nome_valido_e_invalido_texto(tmp_path, capsys):
    f = fila.Fila(str(tmp_path / "fila"))
    assert fila.executar("nome", [T_QUERY, Q_QUERY], f) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "[ TIDAL · ÁLBUM ] 111" in saida.out
    assert "[ QOBUZ · ÁLBUM ] abc123" in saida.out
    # Caracterização: nome inválido sai 0 com o aviso em texto (o
    # adicionar inválido sai 2); o Atalho mostra o texto na notificação.
    assert fila.executar("nome", [INVALIDO], f) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out)
    assert "Link não reconhecido:" in saida.out


@pytest.mark.xfail(
    strict=True,
    reason="vazamento: nome inválido usa link_curto e devolve a query "
    "(?code=SEGREDO123) no stdout do Atalho",
)
def test_leve_nome_invalido_nao_vaza_query(tmp_path, capsys):
    f = fila.Fila(str(tmp_path / "fila"))
    fila.executar("nome", [INVALIDO_QUERY], f)
    assert_texto_puro(capsys.readouterr().out)


def test_leve_listar_vazia_e_com_itens_texto(tmp_path, capsys):
    f = fila.Fila(str(tmp_path / "fila"))
    assert fila.executar("listar", (), f) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "Fila: 0 esperando" in saida.out
    assert "Nenhum download rodando." in saida.out
    f.adicionar(T_QUERY, perfil="casa")
    f.adicionar(Q_QUERY)
    item = f.reivindicar()
    assert item is not None
    f.falhar(item, "rede caiu")
    assert fila.executar("listar", (), f) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "1 esperando" in saida.out and "1 falhou" in saida.out
    assert "Esperando" in saida.out and "Falharam" in saida.out
    assert "(perfil casa)" in saida.out and "(rede caiu)" in saida.out


def test_leve_listar_banner_andamento_texto(tmp_path, capsys):
    # andamento.json é JSON interno do banner; o listar devolve texto.
    f = fila.Fila(str(tmp_path / "fila"))
    f.adicionar(T1)
    fila.publicar_andamento("Fila 1/1 · [ TIDAL · ÁLBUM ] 111", "Artista — Disco", fila=f)
    assert fila.executar("listar", (), f) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "Download em andamento." in saida.out
    assert "Agora: Artista — Disco" in saida.out


def test_leve_repetir_limpar_remover_texto(tmp_path, capsys):
    f = fila.Fila(str(tmp_path / "fila"))
    f.adicionar(T_QUERY)
    f.adicionar(Q_QUERY)
    item = f.reivindicar()
    assert item is not None
    f.falhar(item, "rede caiu")
    assert fila.executar("repetir", (), f) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "1 link(s) voltaram para a fila." in saida.out
    assert fila.executar("remover", ["1"], f) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "Removido da fila:" in saida.out
    assert "[ TIDAL · ÁLBUM ] 111" in saida.out
    assert fila.executar("limpar", ["tudo"], f) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "1 link(s) apagados da fila." in saida.out
    assert fila.executar("limpar", (), f) == 0
    assert "0 link(s) apagados da fila." in capsys.readouterr().out


def test_leve_uso_errado_stderr_texto_stdout_vazio_codigo_2(tmp_path, capsys):
    f = fila.Fila(str(tmp_path / "fila"))
    for acao, argumentos in (
        ("adicionar", ()),
        ("nome", ()),
        ("listar", ("extra",)),
        ("repetir", ("extra",)),
        ("limpar", ("inventado",)),
        ("limpar", ("tudo", "extra")),
        ("remover", ()),
        ("remover", ("abc",)),
        ("baixar", ()),
        ("inventada", ()),
    ):
        assert fila.executar(acao, argumentos, f) == 2, acao
        saida = capsys.readouterr()
        assert saida.out == "", acao
        assert_texto_puro(saida.err)
        assert saida.err.strip(), acao
    # Remover posição inexistente: texto no stdout, código 1.
    assert fila.executar("remover", ["99"], f) == 1
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "Nada removido:" in saida.out


@pytest.mark.xfail(
    strict=True,
    reason="vazamento: FORCE_COLOR herdado colore o rótulo da porta leve "
    "mesmo sem TTY; o resultado do Atalho sai com ANSI",
)
def test_leve_adicionar_force_color_nao_colore_resultado(tmp_path):
    # Processo de verdade: a decisão de cor do accent é na importação.
    raiz = Path(__file__).resolve().parents[2]
    ambiente_real = {
        **os.environ,
        "PYTHONPATH": str(raiz),
        "CONFIG_DIR": str(tmp_path),
        "HOME": str(tmp_path),
        "USERPROFILE": str(tmp_path),
        "XDG_CONFIG_HOME": str(tmp_path / ".config"),
        "APPDATA": str(tmp_path / "AppData" / "Roaming"),
        "ULTRA_DL_FILA_DIR": str(tmp_path / "fila-unica"),
        "TIDAL_DL_FILA_REDE": "0",
        "FORCE_COLOR": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    ambiente_real.pop("NO_COLOR", None)
    feito = subprocess.run(
        [sys.executable, "-m", "tidal_dl.fila", "adicionar", T1],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=ambiente_real,
        check=False,
    )
    assert feito.returncode == 0
    assert_texto_puro(feito.stdout, sem_url=True)


def test_leve_main_help_e_erro_argparse_sem_traceback(capsys):
    with pytest.raises(SystemExit) as ajuda:
        fila.main(["--help"])
    assert ajuda.value.code == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out)
    assert "Fila única compartilhada" in saida.out
    with pytest.raises(SystemExit) as erro:
        fila.main(["adicionar"])  # sem LINK: argparse, stderr, código 2
    assert erro.value.code == 2
    saida = capsys.readouterr()
    assert saida.out == ""
    assert_texto_puro(saida.err)


def test_leve_modulo_real_stdout_stderr_e_codigo(tmp_path):
    # Processo de verdade, como o Atalho roda: stdout é o resultado.
    raiz = Path(__file__).resolve().parents[2]
    ambiente_real = {
        **os.environ,
        "PYTHONPATH": str(raiz),
        "CONFIG_DIR": str(tmp_path),
        "HOME": str(tmp_path),
        "USERPROFILE": str(tmp_path),
        "XDG_CONFIG_HOME": str(tmp_path / ".config"),
        "APPDATA": str(tmp_path / "AppData" / "Roaming"),
        "ULTRA_DL_FILA_DIR": str(tmp_path / "fila-unica"),
        "TIDAL_DL_FILA_REDE": "0",
        "NO_COLOR": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    ambiente_real.pop("FORCE_COLOR", None)
    comando = [sys.executable, "-m", "tidal_dl.fila"]

    def rodar(*argumentos):
        return subprocess.run(
            [*comando, *argumentos],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=ambiente_real,
            check=False,
        )

    feito = rodar("adicionar", T_QUERY, Q_QUERY)
    assert feito.returncode == 0
    assert_texto_puro(feito.stdout, sem_url=True)
    assert feito.stderr == ""
    assert "Na fila: posição 1" in feito.stdout
    feito = rodar("adicionar", INVALIDO)
    assert feito.returncode == 2
    assert_texto_puro(feito.stdout)
    assert "Link não reconhecido" in feito.stdout
    feito = rodar("listar")
    assert feito.returncode == 0
    assert_texto_puro(feito.stdout, sem_url=True)
    assert "2 esperando" in feito.stdout
    feito = rodar("nome", T_QUERY)
    assert feito.returncode == 0
    assert_texto_puro(feito.stdout, sem_url=True)
    assert "[ TIDAL · ÁLBUM ] 111" in feito.stdout


# --- tidal-dl fila ... -----------------------------------------------------------


def test_cli_fila_adicionar_listar_nome_texto_sem_cor(capsys, monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)  # pipe (sem TTY) também não colore
    assert asyncio.run(cli.async_main(["fila", "adicionar", T_QUERY, Q_QUERY])) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert saida.err == ""
    assert "[ TIDAL · ÁLBUM ] 111" in saida.out
    assert asyncio.run(cli.async_main(["fila", "listar"])) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "Fila: 2 esperando" in saida.out
    assert asyncio.run(cli.async_main(["fila", "nome", T_QUERY])) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "[ TIDAL · ÁLBUM ] 111" in saida.out


def test_cli_fila_repetir_limpar_remover_texto(capsys):
    f = fila.Fila()
    f.adicionar(T_QUERY)
    f.adicionar(Q_QUERY)
    item = f.reivindicar()
    assert item is not None
    f.falhar(item, "rede caiu")
    assert asyncio.run(cli.async_main(["fila", "repetir"])) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "1 link(s) voltaram para a fila." in saida.out
    assert asyncio.run(cli.async_main(["fila", "remover", "1"])) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "Removido da fila:" in saida.out
    assert asyncio.run(cli.async_main(["fila", "limpar", "tudo"])) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "1 link(s) apagados da fila." in saida.out


def test_cli_fila_erros_texto_e_codigos(capsys):
    # Link inválido: resultado em texto no stdout, código 2.
    assert asyncio.run(cli.async_main(["fila", "adicionar", INVALIDO])) == 2
    saida = capsys.readouterr()
    assert_texto_puro(saida.out)
    assert "Link não reconhecido" in saida.out
    # Uso errado: stderr em texto, stdout vazio, código 2.
    for argumentos in (
        ["fila", "adicionar"],
        ["fila", "nome"],
        ["fila", "listar", "extra"],
        ["fila", "limpar", "inventado"],
        ["fila", "remover", "abc"],
    ):
        assert asyncio.run(cli.async_main(argumentos)) == 2, argumentos
        saida = capsys.readouterr()
        assert saida.out == "", argumentos
        assert_texto_puro(saida.err)
        assert saida.err.strip(), argumentos
    # Ação desconhecida e --atalho no fila: argparse, stderr, código 2
    # (o banner do Atalho é só do dl --atalho @fila, como documentado).
    for argumentos in (["fila", "inventada"], ["fila", "baixar", "--atalho"]):
        with pytest.raises(SystemExit) as erro:
            asyncio.run(cli.async_main(argumentos))
        assert erro.value.code == 2, argumentos
        saida = capsys.readouterr()
        assert saida.out == "", argumentos
        assert_texto_puro(saida.err)


def test_cli_fila_baixar_vazia_e_ocupada_texto(tidal_falso, capsys):
    assert asyncio.run(cli.async_main(["fila", "baixar"])) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert saida.out == "" and saida.err == ""  # terminal: nada a dizer
    f = fila.Fila()
    f.adicionar(T1)
    f.marcar_ativo()
    try:
        assert asyncio.run(cli.async_main(["fila", "baixar"])) == 1
        saida = capsys.readouterr()
        assert_texto_puro(saida.out, sem_url=True)
        assert "Outro download da fila já está rodando" in saida.out
    finally:
        f.limpar_ativo()


# --- dl --atalho @fila / LINK @fila (o Long Command) -----------------------------


def test_cli_dl_atalho_fila_vazia_resumo_texto(tidal_falso, capsys):
    assert asyncio.run(cli.async_main(["dl", "--atalho", "@fila"])) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert saida.out.strip() == "Nenhum álbum foi processado."
    assert saida.err == ""


def test_cli_dl_atalho_fila_nativo_e_delegado_so_resumo_texto(
    tidal_falso, tmp_path, monkeypatch, capsys
):
    registro = _qobuz_falso(tmp_path, monkeypatch)
    f = fila.Fila()
    f.adicionar(Q_QUERY)
    f.adicionar(T_QUERY)
    assert asyncio.run(cli.async_main(["dl", "--atalho", "@fila"])) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert saida.err == ""
    assert "resumo do link" not in saida.out  # resumo do dono suprimido
    assert "banner do dono" not in saida.out  # stdout do filho capturado
    assert "Fila: 2 links" in saida.out
    assert "[ QOBUZ · ÁLBUM ]" in saida.out
    assert "Artista — Disco" in saida.out
    assert "[ TIDAL · ÁLBUM ]" in saida.out
    assert _TidalFalso.baixados == [T_QUERY]
    feita = _chamadas(registro)[0]
    # --atalho sozinho pede o JSON ao dono só para agregar: sessão
    # externa com posição, e o JSON dele nunca ecoa no resultado.
    assert feita[:3] == ["dl", "--atalho", "--atalho-json"]
    assert feita[-2:] == ["1", "1/2"]


def test_cli_dl_link_mais_fila_atalho_texto(tidal_falso, tmp_path, monkeypatch, capsys):
    _qobuz_falso(tmp_path, monkeypatch)
    f = fila.Fila()
    f.adicionar(Q_QUERY)
    assert asyncio.run(cli.async_main(["dl", "--atalho", T_QUERY, "@fila"])) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "Fila: 2 links" in saida.out
    assert _TidalFalso.baixados == [T_QUERY]
    # Outra ordem das flags, mesmo contrato.
    f.adicionar(Q1)
    assert asyncio.run(cli.async_main(["dl", T1, "@fila", "--atalho"])) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "Fila: 2 links" in saida.out


def test_cli_dl_atalho_fila_falha_resumo_texto_codigo_zero(tidal_falso, capsys):
    # Como no qobuz: rodou e terminou (com falha) sai 0; o resumo em
    # texto diz o que falhou (código != 0 faria o iOS mostrar erro).
    _TidalFalso.falhar = {T1}
    f = fila.Fila()
    f.adicionar(T1)
    assert asyncio.run(cli.async_main(["dl", "--atalho", "@fila"])) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "Concluído com 1 falha" in saida.out
    assert "[ LINKS QUE FALHARAM ]" in saida.out
    assert 'volta à fila com "repetir"' in saida.out
    assert [i.link for i in f.falhos()] == [T1]


@pytest.mark.xfail(
    strict=True,
    reason="vazamento: [ LINKS QUE FALHARAM ] usa link_curto e devolve "
    "a query ?code=SEGREDO123 no resumo do Atalho",
)
def test_cli_dl_atalho_fila_falha_nao_vaza_query(tidal_falso, capsys):
    _TidalFalso.falhar = {T_QUERY}
    fila.Fila().adicionar(T_QUERY)
    assert asyncio.run(cli.async_main(["dl", "--atalho", "@fila"])) == 0
    assert_texto_puro(capsys.readouterr().out, sem_url=True)


def test_cli_dl_fila_sem_atalho_resumo_terminal_sem_json(tidal_falso, monkeypatch, capsys):
    delegados = []

    def delegar_falso(link, programa, **kwargs):
        delegados.append((link, programa, kwargs.get("atalho")))
        return {"ok": True, "codigo": 0, "dados": None, "motivo": ""}

    monkeypatch.setattr(fila, "delegar", delegar_falso)
    f = fila.Fila()
    f.adicionar(Q_QUERY)
    f.adicionar(T_QUERY)
    assert asyncio.run(cli.async_main(["dl", "@fila"])) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "Fila: 2 link(s) processado(s)" in saida.out
    assert "[QOBUZ] [ QOBUZ · ÁLBUM ] abc123" in saida.out
    assert "[TIDAL] [ TIDAL · ÁLBUM ] 111" in saida.out
    # No terminal não há sessão externa nem pedido de JSON ao dono.
    assert delegados == [(Q_QUERY, "qobuz", False)]


def test_cli_dl_atalho_fila_ocupada_aviso_e_resumo_texto(tidal_falso, capsys):
    f = fila.Fila()
    f.adicionar(T1)
    f.marcar_ativo()
    try:
        assert asyncio.run(cli.async_main(["dl", "--atalho", "@fila"])) == 1
        saida = capsys.readouterr()
        assert_texto_puro(saida.out, sem_url=True)
        assert "Outro download da fila já está rodando" in saida.out
        assert "Nenhum álbum foi processado." in saida.out
        assert _TidalFalso.baixados == []
    finally:
        f.limpar_ativo()


def test_cli_dl_atalho_programa_ausente_resumo_texto(tidal_falso, monkeypatch, capsys):
    monkeypatch.setattr(fila, "comando_do_programa", lambda programa: None)
    f = fila.Fila()
    f.adicionar(Q1)
    f.adicionar(T1)
    assert asyncio.run(cli.async_main(["dl", "--atalho", "@fila"])) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "[ LINKS QUE FALHARAM ]" in saida.out
    assert "[QOBUZ]" in saida.out
    falhos = f.falhos()
    assert len(falhos) == 1
    assert "pip install qobuz-dl-ultra" in falhos[0].motivo


# --- dl --atalho LINK direto ------------------------------------------------------


def test_cli_dl_atalho_direto_resumo_texto_sem_json(tidal_falso, capsys):
    assert asyncio.run(cli.async_main(["dl", "--atalho", T_QUERY])) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert saida.err == ""
    assert saida.out.splitlines()[0].startswith("Concluído · 1 faixa")
    assert "[ ÁLBUM ]" in saida.out
    assert "✓ Art — Disco" in saida.out


def test_cli_dl_atalho_direto_deslogado_erro_texto_codigo_1(tidal_falso, capsys):
    _TidalFalso.deslogado = True
    assert asyncio.run(cli.async_main(["dl", "--atalho", T_QUERY])) == 1
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "Você não está logado. Rode: tidal-dl login" in saida.out
    assert "Nenhum álbum foi processado." in saida.out


def test_cli_dl_atalho_json_sozinho_nao_liga_nem_devolve_json(tidal_falso, capsys):
    # --atalho-json sem --atalho não é comando do Atalho nem do pai:
    # não liga o modo, não suprime o terminal e nenhum JSON sai.
    args = SimpleNamespace(command="dl", atalho=False, atalho_json=True, SOURCE=[T1])
    assert atalho_mod.preparar(args, "0.0", {}) is None
    assert asyncio.run(cli.async_main(["dl", "--atalho-json", T1])) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "Concluído" not in saida.out  # sem resumo do Atalho


def test_cli_dl_atalho_mais_json_interno_do_pai(tidal_falso, capsys):
    # Contrato interno: pai pede --atalho --atalho-json para capturar;
    # resumo em texto primeiro e UMA linha JSON no fim, nada mais.
    assert asyncio.run(cli.async_main(["dl", "--atalho", "--atalho-json", T1])) == 0
    saida = capsys.readouterr()
    assert "\x1b" not in saida.out and "Traceback" not in saida.out
    assert SEGREDO not in saida.out
    linhas = [linha for linha in saida.out.splitlines() if linha.strip()]
    assert linhas[0].startswith("Concluído · 1 faixa")
    dados = json.loads(linhas[-1])
    assert dados["ok"] is True and dados["programa"] == "tidal"
    assert dados["albuns"] == 1 and dados["novas"] == 1 and dados["falhas"] == 0
    assert len(dados["itens"]) == 1
    assert sum(1 for linha in linhas if linha.strip().startswith("{")) == 1


def test_sessao_externa_finalizar_so_json_ou_silencio(capsys):
    # Delegado da fila única: resumo do link suprimido; com
    # --atalho-json sai só a linha JSON, sem ele não sai nada.
    externo = atalho_mod.Atalho(
        executar=lambda comando: 0, com_json=True, sessao_externa_fila=True, posicao_fila="1/2"
    )
    externo.finalizar(True)
    saida = capsys.readouterr()
    dados = json.loads(saida.out.strip())
    assert dados["programa"] == "tidal"
    assert saida.err == ""
    externo = atalho_mod.Atalho(
        executar=lambda comando: 0, com_json=False, sessao_externa_fila=True, posicao_fila="1/2"
    )
    externo.finalizar(True)
    saida = capsys.readouterr()
    assert saida.out == "" and saida.err == ""


def test_resumo_atalho_sozinho_texto_puro_sem_json(capsys):
    a = asyncio.run(atalho_mod.simular(pausa=0.001, executar=lambda comando: 0))
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert "[ ÁLBUM ]" in saida.out and "[ PLAYLIST ]" in saida.out
    assert a.resumo(ok=False)[1]["programa"] == "tidal"


@pytest.mark.xfail(
    strict=True,
    reason="vazamento: registrar_delegado sem nome no item usa link_curto "
    "e o resumo devolve a query ?code=SEGREDO123",
)
def test_resumo_delegado_sem_nome_nao_vaza_query():
    a = atalho_mod.Atalho(executar=lambda comando: 0)
    a.definir_link(1, 1, 0)
    a.registrar_delegado(
        "tidal",
        T_QUERY,
        {"itens": [{"programa": "tidal", "tipo": "Álbum", "nome": "", "novas": 1, "falhas": 0}]},
        True,
    )
    texto, _dados = a.resumo(ok=True)
    assert_texto_puro(texto, sem_url=True)


def test_banner_titulo_texto_puro_mesmo_com_espelho_sujo():
    # O espelho do terminal pode vir com cor/caixa; o título do
    # banner (e o andamento do listar) sai limpo, uma linha só.
    a = atalho_mod.Atalho(executar=lambda comando: 0)
    a.espelhar("\x1b[31m╭─ Baixando: Disco ─╮\x1b[0m")
    titulo = a.titulo()
    assert_texto_puro(titulo)
    assert "\n" not in titulo


# --- delegação ao programa dono ---------------------------------------------------


def test_delegar_atalho_captura_stdout_e_stderr_do_filho(tmp_path, monkeypatch, capsys):
    registro = _qobuz_falso(tmp_path, monkeypatch)
    resultado = fila.delegar(
        Q_QUERY, "qobuz", perfil="casa", posicao="2/3", atalho=True, extra=["--barulhento"]
    )
    saida = capsys.readouterr()
    # Filho despejando ANSI/traceback/JSON: nada atravessa; o JSON
    # dele é lido para agregar, nunca ecoado.
    assert saida.out == "" and saida.err == ""
    assert resultado["ok"] is True
    assert resultado["dados"]["marcador"] == MARCADOR_FILHO
    feita = _chamadas(registro)[0]
    assert feita[:5] == ["dl", "--atalho", "--atalho-json", "--perfil", "casa"]
    assert feita[-2:] == ["1", "2/3"]


def test_delegar_terminal_herda_saida_texto_sem_sessao(tmp_path, monkeypatch, capfd):
    registro = _qobuz_falso(tmp_path, monkeypatch)
    resultado = fila.delegar(Q1, "qobuz", atalho=False)
    saida = capfd.readouterr()  # o filho herda o descritor, não o sys.stdout
    assert resultado["ok"] is True and resultado["dados"] is None
    assert "banner do dono" in saida.out  # terminal: a tela é do dono
    assert_texto_puro(saida.out)
    feita = _chamadas(registro)[0]
    assert "--atalho" not in feita and "--atalho-json" not in feita
    assert feita[-2:] == ["", ""]  # sem sessão externa no terminal


def _qobuz_no_processo(monkeypatch):
    """qobuz_dl falso importável, para a delegação sem subprocesso (iOS)."""
    import types

    modulo = types.ModuleType("qobuz_dl")
    cli_modulo = types.ModuleType("qobuz_dl.cli")

    async def async_main(argv):
        print("banner do dono")
        print("\x1b[31mTraceback cru do dono\x1b[0m", file=sys.stderr)
        print(
            json.dumps(
                {
                    "ok": True,
                    "programa": "qobuz",
                    "novas": 2,
                    "falhas": 0,
                    "marcador": MARCADOR_FILHO,
                    "itens": [],
                }
            )
        )
        return 0

    cli_modulo.async_main = async_main
    modulo.cli = cli_modulo
    monkeypatch.setitem(sys.modules, "qobuz_dl", modulo)
    monkeypatch.setitem(sys.modules, "qobuz_dl.cli", cli_modulo)
    monkeypatch.setattr(fila.importlib.util, "find_spec", lambda nome: object())


def test_delegar_no_processo_atalho_captura_stdout(monkeypatch, capsys):
    _qobuz_no_processo(monkeypatch)
    resultado = asyncio.run(
        fila.delegar_no_processo(Q1, "qobuz", posicao="1/2", atalho=True)
    )
    saida = capsys.readouterr()
    assert saida.out == ""  # banner e JSON do dono capturados
    assert resultado["ok"] is True
    assert resultado["dados"]["marcador"] == MARCADOR_FILHO
    assert "ULTRA_DL_FILA_SESSAO" not in os.environ  # ambiente restaurado


@pytest.mark.xfail(
    strict=True,
    reason="vazamento: delegar_no_processo (rota do a-Shell) só captura o "
    "stdout; o stderr do dono atravessa cru (ANSI/traceback) pro resultado",
)
def test_delegar_no_processo_atalho_stderr_tambem_texto_puro(monkeypatch, capsys):
    _qobuz_no_processo(monkeypatch)
    asyncio.run(fila.delegar_no_processo(Q1, "qobuz", posicao="1/2", atalho=True))
    assert_texto_puro(capsys.readouterr().err)


# --- vazamentos por flag/config ligados junto do Atalho ---------------------------


@pytest.mark.xfail(
    strict=True,
    reason="vazamento: --progress-json junto do --atalho imprime uma linha "
    "JSON por evento no stdout do resultado (sem guarda no modo Atalho)",
)
def test_dl_atalho_progress_json_nao_devolve_json(tidal_falso, capsys):
    assert asyncio.run(cli.async_main(["dl", "--atalho", "--progress-json", T1])) == 0
    assert_texto_puro(capsys.readouterr().out, sem_url=True)


@pytest.mark.xfail(
    strict=True,
    reason="vazamento: progress_json=true no config.ini continua ligado no "
    "dl --atalho e imprime JSON por evento no resultado",
)
def test_dl_atalho_progress_json_do_config_nao_devolve_json(tidal_falso, tmp_path, capsys):
    _config(tmp_path, extra="progress_json = true\n")
    assert asyncio.run(cli.async_main(["dl", "--atalho", T1])) == 0
    assert_texto_puro(capsys.readouterr().out, sem_url=True)


@pytest.mark.xfail(
    strict=True,
    reason="vazamento: --events - junto do --atalho grava NDJSON no stderr, "
    "que o Long Command devolve junto do resultado",
)
def test_dl_atalho_events_stderr_nao_devolve_ndjson(tidal_falso, capsys):
    assert asyncio.run(cli.async_main(["dl", "--atalho", "--events", "-", T1])) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert_texto_puro(saida.err)


@pytest.mark.xfail(
    strict=True,
    reason="vazamento: events_file=- no config.ini continua ligado no "
    "dl --atalho e grava NDJSON no stderr do resultado",
)
def test_dl_atalho_events_do_config_nao_devolve_ndjson(tidal_falso, tmp_path, capsys):
    _config(tmp_path, extra="events_file = -\n")
    assert asyncio.run(cli.async_main(["dl", "--atalho", T1])) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert_texto_puro(saida.err)


def test_dl_atalho_events_arquivo_nao_polui_resultado(tidal_falso, tmp_path, capsys):
    # --events ARQUIVO é o canal certo: NDJSON no arquivo, resultado limpo.
    destino = tmp_path / "eventos.ndjson"
    assert asyncio.run(cli.async_main(["dl", "--atalho", "--events", str(destino), T1])) == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert saida.err == ""
    linhas = destino.read_text(encoding="utf-8").splitlines()
    assert linhas and all(json.loads(linha)["evento"] for linha in linhas)


def test_hooks_preparar_sem_atalho_events_stderr_e_o_canal_pedido(capsys):
    # Caracterização fora do Atalho: --events - é opt-in de script e
    # o NDJSON no stderr é o comportamento documentado da flag.
    args = SimpleNamespace(command="dl", dry_run=False, events_file="-")
    automacao = hooks_mod.preparar(args, configparser.ConfigParser(), "tidal", "0.0")
    try:
        assert automacao is not None
        saida = capsys.readouterr()
        assert saida.out == ""
        assert json.loads(saida.err.strip().splitlines()[-1])["evento"] == "sessao_iniciada"
    finally:
        asyncio.run(hooks_mod.encerrar(automacao, True))


# --- home, versão, erros e códigos de saída ---------------------------------------


def test_versao_texto_puro_codigo_zero(capsys):
    with pytest.raises(SystemExit) as saida_versao:
        asyncio.run(cli.async_main(["--version"]))
    assert saida_versao.value.code == 0
    saida = capsys.readouterr()
    assert_texto_puro(saida.out, sem_url=True)
    assert saida.out.startswith("tidal-dl-ultra ")
    assert saida.err == ""


def test_home_sem_cor_json_nem_traceback_em_pipe(tidal_falso, capsys, monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    assert asyncio.run(cli.async_main([])) == 0
    saida = capsys.readouterr()
    # Home é desenho do terminal (caixa aprovada), não comando do
    # Atalho; em pipe o contrato é sem cor, sem JSON e sem traceback.
    assert_texto_puro(saida.out, caixa=True)
    assert "Início rápido" in saida.out
    assert saida.err == ""


def test_erros_argparse_stderr_texto_codigo_2(capsys):
    for argumentos in (
        ["inventado"],
        ["dl"],
        ["dl", "--atalho"],
        ["dl", "--atalho", "--inventada", T1],
    ):
        with pytest.raises(SystemExit) as erro:
            asyncio.run(cli.async_main(argumentos))
        assert erro.value.code == 2, argumentos
        saida = capsys.readouterr()
        assert saida.out == "", argumentos
        assert_texto_puro(saida.err, caixa=True)
        assert saida.err.strip(), argumentos


def test_main_interrompido_no_atalho_texto_codigo_1(monkeypatch, capsys):
    async def interrompe(argv=None):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "async_main", interrompe)
    monkeypatch.setattr(sys, "argv", ["tidal-dl", "dl", "--atalho", "@fila"])
    with pytest.raises(SystemExit) as saida_main:
        cli.main()
    assert saida_main.value.code == 1  # no Atalho, interromper sai 1 (não 130)
    saida = capsys.readouterr()
    assert_texto_puro(saida.out + saida.err, sem_url=True)
    assert "Interrompido" in saida.out + saida.err
