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
  teste (evita vazamento de largura/cor/modo com `pytest-randomly`).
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
os.environ.pop("TIDAL_DL_IOS_HOME", None)
os.environ.pop("APPDIR", None)
# No a-Shell (iOS), tempfile.mkdtemp() fica dentro de Containers/Data/Application:
# desliga a auto-detecção de iOS para que os testes não-iOS não remapeiem tmp_path
# para dentro de Documents. Testes de iOS apagam a variável ou definem TIDAL_DL_IOS_HOME.
os.environ["TIDAL_DL_NO_IOS_AUTODETECT"] = "1"
os.environ["NO_COLOR"] = "1"
os.environ["TIDAL_DL_NO_UPDATE_CHECK"] = "1"
os.environ["TIDAL_DL_DISABLE_KEYRING"] = "1"

# Modo Atalho nos testes: sem vigia (nunca mata o processo de teste), anel
# contando só faixas e sem batida -- igual ao conftest do qobuz-dl-ultra.
os.environ["TIDAL_DL_ATALHO_LIMITE_S"] = "0"
os.environ["TIDAL_DL_ATALHO_ESCALA"] = "1"
os.environ["TIDAL_DL_ATALHO_BATIDA_S"] = "0"

# config.ini mínimo para os testes não caírem no assistente de 1ª execução.
_CONFIG = _TMP / "tidal-dl" / "config.ini"
_CONFIG.parent.mkdir(parents=True, exist_ok=True)
_CONFIG.write_text(
    "[tidal]\n"
    f"directory = {_TMP / 'downloads'}\n"
    f"video_directory = {_TMP / 'videos'}\n",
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

    _pt.PromptSession = _prompt_session_guardado  # type: ignore[assignment]
except ImportError:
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
        {k: getattr(ui.padrao, k) for k in _CAMPOS_UI if hasattr(ui.padrao, k)}
        if ui is not None
        else None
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
    if report.failed and os.environ.get("GITHUB_ACTIONS") == "true":
        detalhe = str(report.longrepr)[-1500:].replace("%", "%25")
        detalhe = detalhe.replace("\r", "%0D").replace("\n", "%0A")
        # Mensagens nativas podem conter surrogates isolados (a-Shell/iOS).
        # A anotação do GitHub é auxiliar e não deve derrubar o próprio pytest.
        anotacao = f"\n::error title={report.nodeid}::{detalhe}\n"
        os.write(2, anotacao.encode("utf-8", errors="backslashreplace"))
