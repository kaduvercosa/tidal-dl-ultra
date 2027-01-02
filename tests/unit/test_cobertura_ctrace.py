"""Contrato do instrumento de cobertura: ctrace + piso explícito.

Sem ``core = "ctrace"``, o Python 3.14+ mede com sysmon (padrão
novo), que diverge do ctrace da perna Linux 3.12 que sobe pro
Codecov e calibrou o piso (linha após ``async for`` que levanta
conta como executada -- coveragepy #2303; com branch, parcial
falso na saída por raise). Sem piso de versão do coverage, um
release dele muda o número sem mudança de código. A meta
(fail_under/Codecov) não baixa p/ acomodar queda: sobe com
testes reais.
"""

import pathlib
import re

RAIZ = pathlib.Path(__file__).resolve().parents[2]
PISO_311 = "coverage>=7.18.1; python_version >= '3.11' and sys_platform != 'ios'"
PISO_310 = "coverage>=7.16.2,<7.17; python_version < '3.11' and sys_platform != 'ios'"


def _pyproject() -> str:
    return (RAIZ / "pyproject.toml").read_text(encoding="utf-8")


def test_core_ctrace_fixo() -> None:
    secao = _pyproject().split("[tool.coverage.run]", 1)[1].split("[", 1)[0]
    assert 'core = "ctrace"' in secao


def test_piso_explicito_do_coverage_no_extra_dev() -> None:
    texto = _pyproject()
    assert f'"{PISO_311}"' in texto
    assert f'"{PISO_310}"' in texto


def test_meta_intacta() -> None:
    texto = _pyproject()
    assert re.search(r"^fail_under = 80$", texto, flags=re.MULTILINE)
    codecov = (RAIZ / "codecov.yml").read_text(encoding="utf-8")
    assert "target: 80%" in codecov
