"""Avisos com flush: no iPhone/a-Shell nada fica preso no buffer."""

import ast
import pathlib


def test_prints_diretos_tem_flush():
    raiz = pathlib.Path(__file__).resolve().parents[2] / "tidal_dl"
    sem_flush = []
    for caminho in raiz.rglob("*.py"):
        arvore = ast.parse(caminho.read_text(encoding="utf-8"))
        for no in ast.walk(arvore):
            if (
                isinstance(no, ast.Call)
                and isinstance(no.func, ast.Name)
                and no.func.id == "print"
                and not any(k.arg == "flush" for k in no.keywords)
            ):
                sem_flush.append(f"{caminho.name}:{no.lineno}")
    assert sem_flush == []
