"""Executores dedicados por tipo de trabalho bloqueante.

Antes tudo caía no executor padrão do event loop (``asyncio.to_thread``):
escrita de segmento, remux, tags, probe, scan e SQLite disputavam as
mesmas threads, e um lote de scan/tags podia deixar a escrita do download
esperando atrás de trabalho de CPU — no a-Shell, com poucas threads
úteis, isso vira soluço na rede. Aqui cada classe tem o seu pool com
teto próprio:

* ``escrita``: gravar bytes do download (BTS/DASH/HLS) — nunca espera
  atrás de remux/tags/scan;
* ``pos``: remux, probe de qualidade, tags, sentinela e SQLite do
  pós-processamento;
* ``scan``: leitura de biblioteca/duplicatas/retroativos.

Os pools são preguiçosos (nascem no primeiro uso), compartilhados pelo
processo e com teto total pequeno (8+8+4), pensado para o a-Shell.
``rodar`` preserva o ``contextvars`` de quem chama, como o
``asyncio.to_thread`` fazia (vista da árvore, settings da operação).
"""

from __future__ import annotations

import asyncio
import contextvars
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any, Callable

_TETOS = {"escrita": 8, "pos": 8, "scan": 4}
_pools: dict[str, ThreadPoolExecutor] = {}
_trava = threading.Lock()


def executor(nome: str) -> ThreadPoolExecutor:
    """Pool dedicado ``nome`` (``escrita``/``pos``/``scan``), criado sob demanda."""
    if nome not in _TETOS:
        raise ValueError(f"executor desconhecido: {nome!r} (vale escrita, pos ou scan)")
    with _trava:
        pool = _pools.get(nome)
        if pool is None:
            pool = ThreadPoolExecutor(max_workers=_TETOS[nome], thread_name_prefix=f"tidal-{nome}")
            _pools[nome] = pool
        return pool


def tetos() -> dict[str, int]:
    """Tetos de threads por pool (documentação/testes)."""
    return dict(_TETOS)


async def rodar(nome: str, funcao: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
    """``funcao(*args, **kwargs)`` no pool dedicado, com o contexto atual.

    Cancelar quem espera não mata a thread (igual ao ``to_thread``): o
    trabalho já entregue ao pool termina; quem chama trata o estado
    (retomada só conta o confirmado, staging é descartado etc.).
    """
    contexto = contextvars.copy_context()
    chamada = partial(contexto.run, partial(funcao, *args, **kwargs))
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(executor(nome), chamada)


async def mapear_scan(
    funcao: Callable[[Any], Any], itens: list, *, limite: int = 4
) -> list:
    """Aplica ``funcao`` (bloqueante) aos itens no pool de scan, em ordem.

    No máximo ``limite`` leituras ao mesmo tempo (o teto do pool) e sem
    criar uma tarefa por item além da janela: lote grande não materializa
    o lote inteiro em tarefas. Exceção de um item propaga (quem chama
    decide se é falha do item ou do lote, como antes na série).
    """
    itens = list(itens)
    resultados: list = [None] * len(itens)
    if not itens:
        return resultados
    janela = max(1, min(int(limite or 1), _TETOS["scan"], len(itens)))
    proximo = 0
    pendentes: dict[int, asyncio.Task] = {}
    try:
        while proximo < len(itens) or pendentes:
            while proximo < len(itens) and len(pendentes) < janela:
                pendentes[proximo] = asyncio.ensure_future(rodar("scan", funcao, itens[proximo]))
                proximo += 1
            indice = min(pendentes)
            resultados[indice] = await pendentes.pop(indice)
    except BaseException:
        for tarefa in pendentes.values():
            tarefa.cancel()
        if pendentes:
            await asyncio.gather(*pendentes.values(), return_exceptions=True)
        raise
    return resultados
