"""Regressão Python 3.14+: argparse valida o help no ``add_argument``.

Um ``%`` literal sem escapar (``>=60% de similaridade``) vira
``ValueError: badly formed help string`` ao montar o parser no
3.14/3.15 — 120 testes quebravam de uma vez. O escape é ``%%`` e a
ajuda exibida continua com um ``%`` só, em qualquer Python.
"""

import pytest

from tidal_dl.cli.commands import build_parser


def test_parser_monta_e_help_mostra_percentual_simples(capsys):
    parser = build_parser()
    with pytest.raises(SystemExit) as saida:
        parser.parse_args(["import-playlist", "--help"])
    assert saida.value.code == 0
    texto = capsys.readouterr().out
    # A caixa quebra a linha no meio: normaliza bordas/espaços.
    limpo = " ".join(texto.replace("│", " ").split())
    assert ">=60% de similaridade" in limpo
    assert "%%" not in texto
