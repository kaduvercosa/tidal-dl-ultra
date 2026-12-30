"""Inventário: toda chave do config.ini explicada em docs/CONFIGURACAO.md."""

from pathlib import Path

from ultra_core.configuracao import CHAVES_COMUNS

from tidal_dl.configuracao.settings import CHAVES_EXTRAS


def test_toda_chave_explicada_na_documentacao():
    doc = Path("docs/CONFIGURACAO.md").read_text(encoding="utf-8")
    nomes = {c.nome for c in CHAVES_COMUNS} | {c.nome for c in CHAVES_EXTRAS}
    faltando = sorted(nome for nome in nomes if f"`{nome}`" not in doc)
    assert not faltando, faltando
    # Nenhuma linha da tabela sem explicação.
    for linha in doc.splitlines():
        if linha.startswith("| `"):
            celulas = [c.strip() for c in linha.strip("|").split("|")]
            assert len(celulas) == 4 and celulas[2], linha
