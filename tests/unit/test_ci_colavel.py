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
    # Destino exato nomeado, sem afirmar que já está ativo.
    assert ".github/workflows/tests-python-novo.yml" in modelo
    assert "NÃO ativo" in modelo


def test_modelos_sem_mascara_utf8_forcada():
    # PYTHONUTF8 no CI esconderia defeito cp1252 do Windows: a
    # correção é no código (encoding explícito), não na máscara.
    for nome in ("tests-crossplatform.yml", "tests-python-novo.yml"):
        modelo = _ler("docs", "ci-colavel", nome)
        assert "PYTHONUTF8" not in modelo.replace(
            "Sem PYTHONUTF8 forçado", ""
        )
