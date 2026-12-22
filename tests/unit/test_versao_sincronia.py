"""Sincronia de versão entre código, changelog, SKILL.md e README.

A versão mora em ``tidal_dl.__version__`` (o ``pyproject.toml`` a lê via
``version = {attr = "tidal_dl.__version__"}``). Este teste impede a
divergência silenciosa que já aconteceu: ``[Unreleased]`` misturando
itens já publicados, seções de releases publicadas faltando no
CHANGELOG e o SKILL.md anunciando versão antiga. Ao subir a versão,
mova o ``[Unreleased]`` para a seção datada da nova versão e atualize
o SKILL.md no mesmo PR.
"""

import re
from pathlib import Path

import tidal_dl

RAIZ = Path(__file__).resolve().parents[2]
_VERSAO = r"\d+\.\d+\.\d+(?:\.\d+)?"


def _ler(nome: str) -> str:
    return (RAIZ / nome).read_text(encoding="utf-8")


def test_pyproject_le_versao_do_pacote():
    pyproject = _ler("pyproject.toml")
    assert 'version = { attr = "tidal_dl.__version__" }' in pyproject


def test_skill_md_anuncia_a_versao_atual():
    achado = re.search(rf"Versão do pacote: `({_VERSAO})`", _ler("SKILL.md"))
    assert achado, "SKILL.md sem a linha 'Versão do pacote: `X.Y.Z`'"
    assert achado.group(1) == tidal_dl.__version__


def test_changelog_tem_unreleased_e_ultima_secao_eh_a_versao_atual():
    secoes = re.findall(r"^## \[([^\]]+)\]", _ler("CHANGELOG.md"), flags=re.MULTILINE)
    assert secoes, "CHANGELOG.md sem seções '## [versão]'"
    assert secoes[0] == "Unreleased", "a primeira seção do CHANGELOG.md deve ser [Unreleased]"
    lancadas = [secao for secao in secoes if secao != "Unreleased"]
    assert lancadas[0] == tidal_dl.__version__, (
        f"seção lançada mais recente do CHANGELOG.md é {lancadas[0]}, "
        f"mas __version__ é {tidal_dl.__version__}: falta a seção da "
        "versão atual ou o [Unreleased] ainda guarda item já publicado"
    )


def test_changelog_secoes_lancadas_em_ordem_decrescente():
    secoes = re.findall(r"^## \[([^\]]+)\]", _ler("CHANGELOG.md"), flags=re.MULTILINE)
    lancadas = [tuple(int(parte) for parte in secao.split(".")) for secao in secoes if secao != "Unreleased"]
    assert lancadas == sorted(lancadas, reverse=True)
    assert len(lancadas) == len(set(lancadas)), "seção de versão duplicada no CHANGELOG.md"


def test_readme_sem_versao_fixa_divergente():
    readme = _ler("README.md")
    # A versão exibida vem do badge dinâmico do PyPI, não de texto fixo.
    assert "img.shields.io/pypi/v/tidal-dl-ultra" in readme
    fixas = re.findall(rf"tidal-dl-ultra[ =@v]+({_VERSAO})", readme)
    assert all(versao == tidal_dl.__version__ for versao in fixas), fixas


def test_requirements_espelha_dependencias_do_pyproject():
    # O requirements.txt já divergiu uma vez (faltavam segno, packaging e os
    # extras httpx[http2,socks]); ele é a rota de instalação manual/a-Shell,
    # então precisa espelhar as dependências obrigatórias do pyproject.
    pyproject = _ler("pyproject.toml")
    bloco = re.search(r"^dependencies = \[(.*?)^\]", pyproject, flags=re.MULTILINE | re.DOTALL)
    assert bloco, "pyproject.toml sem o bloco dependencies"
    do_pyproject = re.findall(r'"([^"]+)"', bloco.group(1))
    do_requirements = [
        linha.strip()
        for linha in _ler("requirements.txt").splitlines()
        if linha.strip() and not linha.strip().startswith("#")
    ]
    assert do_requirements == do_pyproject
