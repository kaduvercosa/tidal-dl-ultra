"""Testa os aliases de import legados (`tidal_dl/compatibilidade/imports_legados.py`).

O caminho antigo de um módulo movido para subpacote (ex.: `tidal_dl.atalho`,
hoje em `tidal_dl.auxiliares.atalho`) precisa funcionar de duas formas:
`import tidal_dl.atalho` e `python -m tidal_dl.atalho`. A segunda passa pelo
`runpy`, que exige do loader `get_code()`, `get_source()` e `is_package()`.
"""

import importlib
import importlib.util
import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit

ALIAS = "tidal_dl.atalho"
CANONICO = "tidal_dl.auxiliares.atalho"


def test_import_pelo_alias_devolve_o_mesmo_objeto():
    assert importlib.import_module(ALIAS) is importlib.import_module(CANONICO)


def test_spec_do_alias_aponta_para_o_arquivo_real():
    spec = importlib.util.find_spec(ALIAS)
    assert spec is not None
    real = importlib.util.find_spec(CANONICO)
    assert real is not None
    assert spec.origin == real.origin
    assert spec.origin and spec.origin.endswith("atalho.py")
    assert spec.submodule_search_locations is None


def test_loader_do_alias_cumpre_a_interface_do_runpy():
    spec = importlib.util.find_spec(ALIAS)
    assert spec is not None and spec.loader is not None
    loader = spec.loader
    # Mesmo objeto do canônico: o spec restaurado é o canônico, e o
    # loader dele cumpre a interface do runpy pelo nome canônico.
    assert loader.is_package(spec.name) is False
    assert loader.get_code(spec.name) is not None
    assert "def main" in (loader.get_source(spec.name) or "")


def test_python_dash_m_pelo_alias_legado(tmp_path):
    # cwd fora do projeto: vale tanto para instalação editável quanto normal.
    res = subprocess.run(
        [sys.executable, "-m", ALIAS, "--help"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert res.returncode == 0, res.stderr
    assert "--pausa" in res.stdout
    assert "get_code" not in res.stderr


def test_python_dash_m_pelo_caminho_canonico(tmp_path):
    res = subprocess.run(
        [sys.executable, "-m", CANONICO, "--help"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert res.returncode == 0, res.stderr
    assert "--pausa" in res.stdout
