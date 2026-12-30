import argparse
import asyncio
import os
import threading

from tidal_dl.commands import build_parser

from tidal_dl import cli


def _args(**kwargs):
    base = {
        "acao": "preferencias",
        "chave": None,
        "valor": None,
        "show": False,
        "reset": False,
        "nova": False,
        "json": False,
    }
    base.update(kwargs)
    return argparse.Namespace(**base)


def test_parser_aceita_config_preferencias():
    args = build_parser().parse_args(["config", "preferencias"])
    assert args.acao == "preferencias"


def test_preferencias_cancela_sem_alterar_config(tmp_path, monkeypatch, capsys):
    cfg = tmp_path / "config.ini"
    original = "[tidal]\nquality = 2\n# comentário preservado\n"
    cfg.write_text(original, encoding="utf-8")
    respostas = iter(["1", "5", "0", "n"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(respostas))

    assert cli._cmd_config_acao(_args(), {"config_file": str(cfg)}) == 0
    assert cfg.read_text(encoding="utf-8") == original
    assert "Preferências não gravadas." in capsys.readouterr().out


def test_preferencias_grava_em_lote_preservando_comentarios(tmp_path, monkeypatch, capsys):
    cfg = tmp_path / "subpasta" / "config.ini"
    cfg.parent.mkdir()
    cfg.write_text("[tidal]\n# comentário importante\nquality = 2\n", encoding="utf-8")
    respostas = iter(["1", "5", "0", "s"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(respostas))

    assert cli._cmd_config_acao(_args(), {"config_file": str(cfg)}) == 0
    conteudo = cfg.read_text(encoding="utf-8")
    assert "quality = 4" in conteudo
    assert "# comentário importante" in conteudo
    if os.name == "posix":  # chmod 600 não existe no Windows (ACL)
        assert os.stat(cfg).st_mode & 0o777 == 0o600
    assert "PREFERÊNCIAS SALVAS" in capsys.readouterr().out  # painel, igual ao qobuz


def test_preferencias_pode_criar_config_apos_confirmacao(tmp_path, monkeypatch):
    cfg = tmp_path / "novo" / "config.ini"
    respostas = iter(["1", "3", "0", "s"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(respostas))

    assert cli._cmd_config_acao(_args(), {"config_file": str(cfg)}) == 0
    assert "[tidal]" in cfg.read_text(encoding="utf-8")
    assert "quality = 2" in cfg.read_text(encoding="utf-8")


def test_preferencias_rejeita_json_sem_escrever(tmp_path, capsys):
    cfg = tmp_path / "config.ini"
    args = _args(json=True)

    assert cli._cmd_config_acao(args, {"config_file": str(cfg)}) == 1
    assert not cfg.exists()
    assert "não aceita --json" in capsys.readouterr().out


def test_cmd_config_roda_prompt_no_thread_principal(tmp_path, monkeypatch):
    cfg = tmp_path / "config.ini"
    original = "[tidal]\nquality = 2\n"
    cfg.write_text(original, encoding="utf-8")
    thread_principal = threading.get_ident()

    def interromper(_prompt):
        assert threading.get_ident() == thread_principal
        raise KeyboardInterrupt

    monkeypatch.setattr("builtins.input", interromper)
    assert asyncio.run(cli.cmd_config(_args(), {"config_file": str(cfg)})) == 0
    assert cfg.read_text(encoding="utf-8") == original
