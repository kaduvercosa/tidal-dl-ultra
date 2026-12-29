"""Configuração compartilhada da suíte de testes (alinhada ao qobuz-dl-ultra).

Isola o ambiente ANTES de importar `tidal_dl`:
- `CONFIG_DIR` e `HOME` apontam para um diretório temporário (evita tocar
  config/credenciais reais e evita que `is_ios()` dispare fora dos testes de
  iOS quando a suíte roda no a-Shell);
- `NO_COLOR=1`, keyring/update-check/vigia do Atalho desligados, `APPDIR`
  removido;
- `PromptSession()` sem `input=`/`output=` explícitos falha em vez de abrir
  o terminal real (no a-Shell abrir o terminal real em teste causa segfault);
- `os.system` vira no-op por padrão (`_sem_os_system`): no a-Shell (iOS),
  `os.system("progress ... >/dev/null 2>&1")` roda dentro do processo do
  pytest e fecha os descritores da captura, causando milhares de
  `OSError: [Errno 9] Bad file descriptor`;
- `ui.padrao` e logging do root logger são fotografados e restaurados a cada
  teste (evita vazamento de largura/cor/modo com `pytest-randomly`);
- o vigia de demora global (e a mesma classe de superfície: Atalho ativo,
  assinantes de eventos e limite de banda) é reiniciado antes/depois de
  cada teste, com `TIDAL_DL_DEMORA`/`ULTRA_CORE_DEMORA` fora do ambiente
  durante o teste (ver `demora_isolada`).
"""

from __future__ import annotations

import gc
import logging
import os
import sys
import tempfile
from pathlib import Path

# ---------------------------------------------------------------------------
# Isolamento ANTES de qualquer import do pacote
# ---------------------------------------------------------------------------
_TMP = Path(tempfile.mkdtemp(prefix="tdl-testes-"))
os.environ["CONFIG_DIR"] = str(_TMP)
os.environ["HOME"] = str(_TMP)
# A fila única mora em <config ultra-dl>/fila (XDG no Linux): sem isolar,
# o CI (XDG_CONFIG_HOME do runner) vazava a fila p/ fora do tmp.
os.environ["XDG_CONFIG_HOME"] = str(_TMP / ".config")
os.environ["APPDATA"] = str(_TMP / "AppData" / "Roaming")
os.environ.pop("TIDAL_DL_IOS_HOME", None)
os.environ.pop("APPDIR", None)
# No a-Shell (iOS), tempfile.mkdtemp() fica dentro de Containers/Data/Application:
# desliga a auto-detecção de iOS para que os testes não-iOS não remapeiem tmp_path
# para dentro de Documents. Testes de iOS apagam a variável ou definem TIDAL_DL_IOS_HOME.
os.environ["TIDAL_DL_NO_IOS_AUTODETECT"] = "1"
os.environ["NO_COLOR"] = "1"
os.environ["TIDAL_DL_NO_UPDATE_CHECK"] = "1"
os.environ["TIDAL_DL_DISABLE_KEYRING"] = "1"
# Diário de erros que aprende desligado na suíte: falha de um teste não
# pode pular a busca de outro (instância compartilhada). Quem testa o
# diário aponta a variável para um arquivo temporário próprio.
os.environ["TIDAL_DL_DIARIO_ERROS"] = "off"
os.environ["ULTRA_DIARIO_ERROS"] = "off"
# Nunca o cofre real do sistema, mesmo se um teste religar o keyring.
os.environ["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"

# Modo Atalho nos testes: sem vigia (nunca mata o processo de teste), anel
# contando só faixas e sem batida -- igual ao conftest do qobuz-dl-ultra.
os.environ["TIDAL_DL_ATALHO_LIMITE_S"] = "0"
os.environ["TIDAL_DL_ATALHO_ESCALA"] = "1"
os.environ["TIDAL_DL_ATALHO_BATIDA_S"] = "0"

# config.ini mínimo para os testes não caírem no assistente de 1ª execução.
_CONFIG = _TMP / "tidal-dl" / "config.ini"
_CONFIG.parent.mkdir(parents=True, exist_ok=True)
_CONFIG.write_text(
    f"[tidal]\ndirectory = {_TMP / 'downloads'}\nvideo_directory = {_TMP / 'videos'}\n",
    encoding="utf-8",
)

# Guarda contra o prompt de verdade (evita segfault no a-Shell / trava no CI).
try:
    import prompt_toolkit as _pt

    _PromptSessionReal = _pt.PromptSession

    def _prompt_session_guardado(*args, **kwargs):
        if kwargs.get("input") is None and kwargs.get("output") is None:
            raise AssertionError(
                "PromptSession() abriria o terminal real dentro de um teste "
                "(segfault no a-Shell). Troque-o por um falso com "
                "monkeypatch.setattr(modulo, 'PromptSession', ...) ou passe "
                "input=/output= de pipe."
            )
        return _PromptSessionReal(*args, **kwargs)

    _pt.PromptSession = _prompt_session_guardado
except ImportError:
    pass

# Mesma guarda para o `Application` (TUIs em tela cheia: navegador do `inspect`,
# seletor da busca). No a-Shell stdin/stdout são TTY de verdade e
# `Application.run_async` com o input real segfaulta (ctypes/sigint do prompt_toolkit).
try:
    from prompt_toolkit.application import Application as _AppPT

    # O input do terminal real muda por sistema: no Windows é o
    # Win32Input e o módulo vt100 nem importa lá (``assert
    # sys.platform != "win32"`` no topo dele -- AssertionError, não
    # ImportError, derrubava a coleta da suíte inteira no CI Windows).
    # No iOS/a-Shell (``sys.platform == "ios"``) e nos demais POSIX o
    # input real continua sendo o Vt100Input, como antes.
    if sys.platform == "win32":
        from prompt_toolkit.input.win32 import Win32Input as _InputReal
    else:
        from prompt_toolkit.input.vt100 import Vt100Input as _InputReal

    _run_async_real = _AppPT.run_async

    async def _run_async_guardado(self, *args, **kwargs):
        if type(self.input) is _InputReal:  # pipe/dummy de teste são outras classes
            raise AssertionError(
                "Application.run_async() abriria o terminal real dentro de um teste "
                "(segfault no a-Shell). Use um falso com monkeypatch ou passe "
                "input=/output= de pipe."
            )
        return await _run_async_real(self, *args, **kwargs)

    _AppPT.run_async = _run_async_guardado  # type: ignore[method-assign]
except (ImportError, AssertionError):
    pass

# Garante que o pacote do repositório vence qualquer cópia instalada.
RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

# Mobile (a-Shell/iOS) e alguns runners têm ulimit de file descriptors baixo.
try:
    import resource

    _soft, _hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if _hard != resource.RLIM_INFINITY and _soft < _hard:
        resource.setrlimit(resource.RLIMIT_NOFILE, (_hard, _hard))
    elif _hard == resource.RLIM_INFINITY and _soft < 4096:
        resource.setrlimit(resource.RLIMIT_NOFILE, (4096, _hard))
except (ImportError, ValueError, OSError):
    pass

import contextlib  # noqa: E402
import io  # noqa: E402
from collections.abc import Iterator  # noqa: E402

import pytest  # noqa: E402

_CAMPOS_UI = (
    "_cor_forcada",
    "_unicode_forcado",
    "_accent_base",
    "quiet",
    "verbose",
    "_largura",
    "_altura",
    "estilo_caixa",
    "teto_caixa",
    "_saida",
    "espelho",
    "ui_mode",
    "layout_interativo",
    "_pending_status",
    "_ultima_linha_vazia",
)


def _devolver_terminal_ao_normal() -> None:
    """Escreve ESC[0m no terminal real se for TTY (evita negrito preso)."""
    for fluxo in (sys.__stdout__, sys.__stderr__):
        try:
            if fluxo is not None and fluxo.isatty():
                fluxo.write("\033[0m")
                fluxo.flush()
        except Exception:
            pass


# Variáveis que a reserva local e a CLI leem para a superfície da demora
# (`tidal_dl/auxiliares/demora.py` e `_configurar_demora_da_cli`).
_VARIAVEIS_DEMORA = ("TIDAL_DL_DEMORA", "ULTRA_CORE_DEMORA")


def _reiniciar_superficie_global() -> None:
    """Zera o vigia de demora e a mesma classe de globais de superfície.

    Além do vigia padrão, um teste pode deixar para o próximo: Atalho
    ativo/coleta/resumo emitido (`auxiliares/atalho.py`), assinantes e
    destino de eventos (`auxiliares/events.py`, o canal do banner), os
    bytes em voo (`ui/progresso_bytes.py`, o `%` da tela do Atalho) e o
    limite de banda global (`rede.definir_limite`). Todos são estado do
    processo que a CLI reconfigura a cada boot; nos testes, cada um
    nasce no padrão de fábrica.
    """
    from tidal_dl import rede
    from tidal_dl.auxiliares import atalho, events
    from tidal_dl.auxiliares.demora import reiniciar_demora_para_testes
    from tidal_dl.ui import progresso_bytes

    reiniciar_demora_para_testes()
    # Bytes em voo também são superfície global: sem zerar, a fração
    # de um teste anterior (ex.: 99 %) colava no `Download %` da tela
    # escalonada do próximo (falha pós-merge do #184, Python 3.11,
    # dependente da ordem sob pytest-randomly).
    progresso_bytes.reiniciar()
    if atalho._ATIVO is not None:
        atalho._ATIVO.parar()
    atalho._COLETA_PROFUNDIDADE = 0
    atalho._PENDENTES.clear()
    atalho._RESUMO_EMITIDO = False
    atalho._EMITINDO_FINAL = 0
    atalho.limpar_destinos_externos()
    events.reiniciar()
    rede.definir_limite(None)


@contextlib.contextmanager
def demora_isolada() -> Iterator[None]:
    """Vigia padrão limpo ao entrar e ao sair; ambiente restaurado.

    O vigia padrão de `tidal_dl.auxiliares.demora` é estado global do
    processo: `configurar_demora(...)` (inclusive via CLI, que traduz
    `--quiet`/`--json`/`--atalho` e `TIDAL_DL_DEMORA`/`ULTRA_CORE_DEMORA`
    para `quiet`/`json_modo`/`atalho`/`ativo`) muda a superfície de quem
    vier depois no mesmo processo. Sem reset, um teste que ligou
    quiet/Atalho/JSON ou desligou o vigia fazia a linha de espera -- e o
    postfix `sem dados há Xs` da barra -- sumirem no teste seguinte que
    pressupõe o padrão (falha do pós-merge do PR #160 em
    `test_postfix_sem_dados_e_bytes_fluindo`, dependente da ordem sob
    `pytest-randomly`; mesma classe corrigida no ultra-core, PR #64).

    É o mecanismo da fixture autouse, exposto como contextmanager para o
    teste determinístico de isolamento exercitá-lo sem depender da
    ordem de execução dos testes.
    """
    modo_env = {nome: os.environ.pop(nome, None) for nome in _VARIAVEIS_DEMORA}
    _reiniciar_superficie_global()
    try:
        yield
    finally:
        _reiniciar_superficie_global()
        for nome, valor in modo_env.items():
            if valor is None:
                os.environ.pop(nome, None)
            else:
                os.environ[nome] = valor


@pytest.fixture(autouse=True)
def _demora_isolada() -> Iterator[None]:
    """Nenhum teste herda nem deixa superfície de demora para o próximo.

    Definida antes das outras fixtures autouse para montar primeiro e
    desmontar por último: o reset final vale mesmo se a restauração de
    `ui.padrao`/logging devolver algum campo da superfície antiga.
    """
    with demora_isolada():
        yield


@pytest.fixture(autouse=True)
def _sem_os_system():
    """Troca `os.system` por no-op em todos os testes (proteção do a-Shell)."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(os, "system", lambda comando: 0)
        yield


@pytest.fixture(autouse=True)
def _sem_saida_forcada():
    """Impede o vigia do modo Atalho de chamar `os._exit()` durante a suíte."""
    from tidal_dl import vigia

    original = vigia.armar_saida

    def armar_saida_segura(codigo=0, graca=vigia.GRACA_SAIDA_S, forcar=None):
        if forcar is None:

            def forcar(_codigo):
                return None

        return original(codigo, graca, forcar)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(vigia, "armar_saida", armar_saida_segura)
        mp.setattr(vigia, "forcar_saida", lambda *a, **k: None)
        yield


@pytest.fixture(autouse=True)
def _restaura_logging_do_ui():
    """Remove `TqdmLoggingHandler` instalado por um teste no logger raiz."""
    root = logging.getLogger()
    nivel = root.level
    ruidosos = ("httpx", "httpcore", "urllib3", "asyncio")
    niveis = {nome: logging.getLogger(nome).level for nome in ruidosos}
    yield
    ui = sys.modules.get("tidal_dl.ui")
    if ui is None:
        return
    for handler in list(root.handlers):
        if isinstance(handler, ui.TqdmLoggingHandler):
            root.removeHandler(handler)
    root.setLevel(nivel)
    for nome, valor in niveis.items():
        logging.getLogger(nome).setLevel(valor)


@pytest.fixture(autouse=True)
def _restaura_estado_do_ui():
    """Fotografa e restaura `ui.padrao` antes/depois de cada teste.

    Sem isso, um teste que altera `largura`, `ui_mode`, `quiet` ou `cor`
    vaza para os testes seguintes (o que quebra sob `pytest-randomly`).
    """
    ui = sys.modules.get("tidal_dl.ui")
    antes = (
        {k: getattr(ui.padrao, k) for k in _CAMPOS_UI if hasattr(ui.padrao, k)} if ui is not None else None
    )
    yield
    ui = sys.modules.get("tidal_dl.ui")
    if ui is None:
        return
    if antes is None:
        # Primeiro teste a importar ui: devolve ao padrão limpo.
        ui.configure(
            quiet=False,
            verbose=False,
            color=None,
            unicode=None,
            largura=None,
            ui_mode=None,
            layout_interativo="auto",
        )
        ui.padrao.espelho = None
        return
    for k, valor in antes.items():
        setattr(ui.padrao, k, valor)


@pytest.fixture(autouse=True)
def _abort_event_limpo():
    """`abort_event` global não vaza entre testes (pytest-randomly).

    Um teste de Ctrl+C deixa o evento ligado; sem limpar, o próximo
    download (ex.: vídeo avulso) aborta com KeyboardInterrupt e o
    pytest encerra a sessão inteira no meio.
    """
    from tidal_dl.ui import progress_tracker as _progress

    _progress.abort_event.clear()
    yield
    _progress.abort_event.clear()


@pytest.fixture(autouse=True)
def _stdin_sem_tty(monkeypatch):
    """`sys.stdin` de todo teste é um fluxo vazio e sem TTY.

    Com `pytest -s` (ou no a-Shell) o stdin real é o terminal do usuário: todo
    código que decide "sou interativo?" por `isatty()` abria prompts de verdade
    (ex.: "O que atualizar?" do `tags`) e o teste ficava esperando digitação.
    Testes que precisam de entrada fazem `monkeypatch.setattr(sys, "stdin", ...)`
    por cima desta fixture; `input()` sem resposta cai em EOFError (padrão).
    """
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    yield


@pytest.fixture(autouse=True)
def _tamanho_de_terminal_estavel(monkeypatch):
    """Largura/altura dos testes não dependem do terminal real de quem roda.

    Num TTY ao vivo (a-Shell, `pytest -s`) o núcleo usa o tamanho real da tela
    e ignora COLUMNS; o resultado muda a quebra de linha e a barra de progresso
    (`test_simplebar_*`). Aqui vale COLUMNS/LINES ou o padrão 80x24 do CI.
    """
    try:
        from ultra_core.ui import terminal as _term
    except ImportError:
        yield
        return

    def _dimensao(nome, indice):
        def _medida(fallback=_term.FALLBACK):
            try:
                valor = int(os.environ.get(nome, ""))
            except ValueError:
                valor = 0
            return valor if valor > 0 else fallback[indice]

        return _medida

    monkeypatch.setattr(_term, "largura_bruta", _dimensao("COLUMNS", 0))
    monkeypatch.setattr(_term, "altura_bruta", _dimensao("LINES", 1))
    yield


@pytest.fixture(autouse=True)
def _sem_terminal_interativo(monkeypatch):
    """Por padrão os testes não têm terminal interativo.

    No a-Shell (iOS) stdin/stdout são TTY de verdade, então `inspect <pasta>`
    abria o navegador em tela cheia dentro do teste (segfault). Os testes que
    precisam do caminho interativo fazem monkeypatch por cima desta fixture.
    """
    from tidal_dl import inspect_cmd

    monkeypatch.setattr(inspect_cmd, "_terminal_interativo", lambda: False)
    yield


@pytest.fixture(autouse=True)
def _terminal_sem_negrito_preso():
    yield
    _devolver_terminal_ao_normal()
    # No a-Shell (iOS) o limite de descritores de arquivo é baixo (~256):
    # liberar objetos fecháveis entre testes evita Errno 24 (Too many open files).
    if sys.platform == "ios":
        gc.collect()


def pytest_unconfigure(config):
    _devolver_terminal_ao_normal()


def pytest_runtest_logreport(report):
    # Diagnóstico de CI: falha vira anotação do GitHub Actions.
    if report.failed:
        detalhe = str(report.longrepr)[-1500:].replace("%", "%25")
        detalhe = detalhe.replace("\r", "%0D").replace("\n", "%0A")
        # "replace": a saída de uma falha pode conter surrogates (ex.: nomes de
        # arquivo no a-Shell); sem isso o hook vira INTERNALERROR e esconde a falha real.
        os.write(2, f"\n::error title={report.nodeid}::{detalhe}\n".encode("utf-8", "replace"))
