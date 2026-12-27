"""Inventário parser x ajuda: todo comando/alias/flag documentado.

Home/help/--help cobrem todos os comandos e aliases; descrição de flag
concisa; accent só em comando/rótulo; tela estreita (iPhone) sem estourar.
"""

import argparse
import asyncio
import re

from tidal_dl.commands import build_parser

from tidal_dl.ui import welcome

ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _subs(parser):
    return next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))


def test_todo_comando_tem_descricao_uso_e_ajuda():
    parser = build_parser()
    subs = _subs(parser)
    primarios = [escolha.dest for escolha in subs._choices_actions]
    assert "help" in primarios
    for nome in primarios:
        sub = subs.choices[nome]
        assert sub.description, f"{nome} sem description"
        assert len(sub.description) <= 100, f"{nome} description longa"
    for escolha in subs._choices_actions:
        assert len(escolha.help or "") <= 72, f"{escolha.dest} help longo"
        assert nome in welcome.COMMAND_DESCRIPTIONS_PT, f"{nome} fora da home"
        assert nome in welcome.COMMAND_USAGE, f"{nome} sem uso na home"
        assert len(welcome.COMMAND_DESCRIPTIONS_PT[nome]) <= 72, f"{nome} descrição longa"
    # Sem extras nas tabelas da home.
    assert set(welcome.COMMAND_DESCRIPTIONS_PT) == set(primarios)
    assert set(welcome.COMMAND_USAGE) == set(primarios)


def test_toda_flag_tem_descricao_concisa():
    parser = build_parser()
    subs = _subs(parser)
    vistos = {}
    for escolha in subs._choices_actions:
        for acao in subs.choices[escolha.dest]._actions:
            if acao.help is argparse.SUPPRESS:
                continue
            assert acao.help and str(acao.help).strip(), (
                f"{escolha.dest} {acao.option_strings or acao.dest} sem help"
            )
            vistos[str(acao.help)] = (escolha.dest, acao.option_strings or [acao.dest])
    for ajuda, (comando, opcoes) in vistos.items():
        # Conciso em todos os modos/telas (2026-12-27): teto de 72
        # p/ qualquer descrição, listas de valores inclusive.
        assert len(ajuda) <= 72, f"{comando} {opcoes}: {len(ajuda)} caracteres"
    for acao in parser._actions:
        if isinstance(acao, (argparse._HelpAction, argparse._SubParsersAction)):
            continue
        assert acao.help and len(str(acao.help)) <= 72
        assert acao.dest in welcome.FLAG_DESCRIPTIONS_PT, f"global {acao.dest} fora da home"
        assert len(welcome.FLAG_DESCRIPTIONS_PT[acao.dest]) <= 72


def test_help_ajuda_e_aliases_resolvem(capsys, monkeypatch):
    from tidal_dl.cli import _async_main

    monkeypatch.setenv("TIDAL_DL_NO_UPDATE_CHECK", "1")
    for argv in (["help", "lyrics"], ["ajuda", "lyrics"], ["help", "i"]):
        assert asyncio.run(_async_main(argv)) == 0, argv
        out = ANSI.sub("", capsys.readouterr().out)
        assert "uso tidal-dl" in out
    import pytest

    with pytest.raises(SystemExit) as saida:
        asyncio.run(_async_main(["lyrics", "--help"]))
    assert saida.value.code == 0
    assert "uso tidal-dl lyrics" in ANSI.sub("", capsys.readouterr().out)
    assert asyncio.run(_async_main(["ajuda", "inexistente"])) == 2
    erro = ANSI.sub("", capsys.readouterr().out + capsys.readouterr().err)
    assert "comando inválido" in erro


def test_home_lista_todos_comandos_e_aliases(capsys, monkeypatch, tmp_path):
    from tidal_dl.configuracao.settings import TidalDLSettings

    monkeypatch.setenv("TIDAL_DL_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv("COLUMNS", "100")
    parser = build_parser()
    paths = {
        "credentials_file": str(tmp_path / "credentials.json"),
        "tidal_db": str(tmp_path / "t.db"),
        "config_file": str(tmp_path / "config.ini"),
    }
    welcome.print_welcome(parser, paths, TidalDLSettings(directory=str(tmp_path)), nova_versao="")
    out = ANSI.sub("", capsys.readouterr().out)
    subs = _subs(parser)
    for escolha in subs._choices_actions:
        assert escolha.dest in out, f"{escolha.dest} fora da home"
    for nome in subs.choices:
        if nome not in [e.dest for e in subs._choices_actions]:
            assert nome in out, f"alias {nome} fora da home"


def test_ajuda_tela_estreita_sem_estourar(capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "40")
    parser = build_parser()
    subs = _subs(parser)
    subs.choices["lyrics"].print_help()
    out = capsys.readouterr().out
    for linha in ANSI.sub("", out).splitlines():
        assert len(linha) <= 42, linha
