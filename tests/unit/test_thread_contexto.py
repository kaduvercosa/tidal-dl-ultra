"""Thread nova não herda ``contextvars`` de quem a criou.

No build free-threaded (3.15t) ``threading.Thread`` herda cópia do
contexto de quem a criou (``thread_inherit_context`` ligado por
padrão); no build com GIL nasce vazia. Sem isolamento explícito,
orçamento HTTP/settings da operação vazariam para a thread de fundo
só num dos builds (achado do canário 3.15t do qobuz-dl-ultra). Aqui o
contrato vale nos dois: fundo isolado, ``rodar``/``to_thread``
propagando de propósito.
"""

from __future__ import annotations

import asyncio
import contextvars
import os
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from tidal_dl.auxiliares import executores

pytestmark = pytest.mark.unit

_VAR: contextvars.ContextVar[str] = contextvars.ContextVar("teste_thread_contexto", default="")


def test_iniciar_isolada_nao_herda_contexto():
    vistos: list[str] = []
    token = _VAR.set("orcamento")
    try:
        fio = executores.iniciar_isolada(lambda: vistos.append(_VAR.get()), nome="teste-isolada")
        fio.join(timeout=5)
    finally:
        _VAR.reset(token)
    assert vistos == [""]
    assert fio.daemon and fio.name == "teste-isolada"


def test_thread_isolada_nao_inicia_sozinha_nem_herda():
    vistos: list[str] = []
    token = _VAR.set("orcamento")
    try:
        fio = executores.thread_isolada(lambda: vistos.append(_VAR.get()))
        assert not fio.is_alive()
        fio.start()
        fio.join(timeout=5)
    finally:
        _VAR.reset(token)
    assert vistos == [""]


def test_isolada_em_pool_avulso_e_concorrente():
    # Um mesmo embrulho em várias threads ao mesmo tempo: cada chamada
    # cria o próprio Context (contexto compartilhado levantaria).
    barreira = threading.Barrier(4)

    def trabalho(_i: int) -> str:
        barreira.wait(timeout=5)
        return _VAR.get()

    token = _VAR.set("orcamento")
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            vistos = list(pool.map(executores.isolada(trabalho), range(4)))
    finally:
        _VAR.reset(token)
    assert vistos == ["", "", "", ""]


def test_rodar_continua_propagando_contexto():
    async def main() -> str:
        _VAR.set("arvore")
        return await executores.rodar("scan", _VAR.get)

    assert asyncio.run(main()) == "arvore"


def test_sem_thread_crua_fora_de_executores():
    # Regressão: thread de fundo nova tem que nascer isolada (ou
    # propagar de propósito via rodar/to_thread), nunca crua — crua
    # herda contexto só no build free-threaded.
    raiz = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    achados = []
    for pasta, _sub, arquivos in os.walk(os.path.join(raiz, "tidal_dl")):
        for nome in arquivos:
            if not nome.endswith(".py") or nome == "executores.py":
                continue
            caminho = os.path.join(pasta, nome)
            with open(caminho, encoding="utf-8") as arquivo:
                for numero, linha in enumerate(arquivo, 1):
                    if "threading.Thread(" in linha:
                        achados.append((os.path.relpath(caminho, raiz), numero))
    assert achados == []
