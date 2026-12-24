"""Contrato dos workflows coláveis em docs/ci-colavel.

O app não grava em `.github/workflows/`: modelo nesta pasta não
roda sozinho. O teste guarda o desenho prometido no README —
Python novo só semanal/manual (nenhum minuto de PR), instalação
mínima sem [all], sem máscara UTF-8 forçada no Windows.
"""

from __future__ import annotations

import os

import pytest

pytestmark = pytest.mark.unit

RAIZ = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)


def _ler(*partes: str) -> str:
    with open(os.path.join(RAIZ, *partes), encoding="utf-8") as arquivo:
        return arquivo.read()


def test_python_novo_so_semanal_e_manual():
    modelo = _ler("docs", "ci-colavel", "tests-python-novo.yml")
    gatilhos = "\n".join(
        linha
        for linha in modelo.splitlines()
        if not linha.lstrip().startswith("#")
    )
    assert "schedule:" in gatilhos
    assert "workflow_dispatch:" in gatilhos
    assert "pull_request" not in gatilhos
    assert "\n  push:" not in gatilhos
    # 3.15t normal, 3.16-dev experimental que não reprova o run.
    assert '"3.15t"' in modelo
    assert '"3.16-dev"' in modelo
    assert "continue-on-error: ${{ matrix.experimental }}" in modelo
    assert "experimental: true" in modelo
    # Instalação mínima sem [all]; wheel-only no 3.15t.
    assert "-e .[all]" not in modelo and '"[all]"' not in modelo
    assert "--only-binary=:all:" in modelo
    # DeprecationWarning só do pacote vira erro.
    assert "error::DeprecationWarning:tidal_dl.*" in modelo
    # Ativo, e modelo idêntico byte a byte ao workflow que roda.
    assert "ATIVO" in modelo
    assert "NÃO ativo" not in modelo


def test_modelos_sem_mascara_utf8_forcada():
    # PYTHONUTF8 no CI esconderia defeito cp1252 do Windows: a
    # correção é no código (encoding explícito), não na máscara.
    for nome in ("tests-crossplatform.yml", "tests-python-novo.yml"):
        modelo = _ler("docs", "ci-colavel", nome)
        assert "PYTHONUTF8" not in modelo.replace(
            "Sem PYTHONUTF8 forçado", ""
        )


def test_filtro_deprecation_reprova_pacote_e_nao_dependencia(tmp_path):
    # filterwarnings (ini) do pytest trata o módulo como regex;
    # PYTHONWARNINGS/-W tratam como literal e tidal_dl.* não
    # casaria tidal_dl.cli. Prova em subprocesso com pacote falso:
    # aviso de tidal_dl.cli reprova, o de dependência não.
    import subprocess
    import sys

    pacote = tmp_path / "tidal_dl"
    pacote.mkdir()
    (pacote / "__init__.py").write_text("", encoding="utf-8")
    (pacote / "cli.py").write_text(
        "import warnings\nwarnings.warn('x', DeprecationWarning)\n",
        encoding="utf-8",
    )
    dep = tmp_path / "httpx"
    dep.mkdir()
    (dep / "__init__.py").write_text(
        "import warnings\nwarnings.warn('y', DeprecationWarning)\n",
        encoding="utf-8",
    )
    (tmp_path / "test_aviso.py").write_text(
        "def test_pacote():\n    import tidal_dl.cli\n"
        "def test_dep():\n    import httpx\n",
        encoding="utf-8",
    )
    resultado = subprocess.run(
        [
            sys.executable, "-m", "pytest", "-q", "-p", "no:randomly",
            "-o", "filterwarnings=error::DeprecationWarning:tidal_dl.*",
            "test_aviso.py",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert resultado.returncode != 0
    assert "1 failed, 1 passed" in resultado.stdout


def test_todos_os_workflows_ativos_tem_modelo_byte_a_byte():
    """Os 13 workflows ativos têm modelo em docs/ci-colavel idêntico."""
    import os as _os

    ativos = sorted(_os.listdir(_os.path.join(RAIZ, ".github", "workflows")))
    assert len(ativos) == 13, ativos
    for nome in ativos:
        with open(_os.path.join(RAIZ, ".github", "workflows", nome), "rb") as f:
            ativo = f.read()
        with open(_os.path.join(RAIZ, "docs", "ci-colavel", nome), "rb") as f:
            modelo = f.read()
        assert modelo == ativo, nome
