"""Help: todo comando/alias aparece, com explicação e -h próprio."""

from tidal_dl.cli.commands import build_parser


def _subparsers():
    parser = build_parser()
    for acao in parser._actions:
        if isinstance(getattr(acao, "choices", None), dict):
            return parser, acao.choices
    raise AssertionError("sem subparsers")


def test_todo_comando_tem_descricao_e_help():
    _parser, comandos = _subparsers()
    assert len(comandos) >= 50
    for nome, sub in comandos.items():
        assert (sub.description or "").strip(), nome
        texto = sub.format_help()
        assert "usage:" in texto.lower() or "uso:" in texto.lower(), nome


def test_aliases_presentes():
    _parser, comandos = _subparsers()
    for alias in (
        "i",
        "fun",
        "ip",
        "sp",
        "me",
        "auth",
        "sf",
        "lib",
        "rename",
        "check",
        "cfg",
        "dups",
        "clean",
        "add",
        "upgrade",
        "ajuda",
        "library-scan",
        "artist-review",
    ):
        assert alias in comandos, alias
