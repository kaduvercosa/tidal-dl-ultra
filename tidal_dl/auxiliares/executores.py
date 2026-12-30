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

Thread de fundo é o contrário: ``iniciar_isolada``/``isolada`` rodam
com contexto vazio explícito. No build free-threaded (3.15t) uma
``threading.Thread`` nova herda cópia do contexto de quem a criou
(``thread_inherit_context`` ligado por padrão), enquanto no build com
GIL ela nasce vazia — sem o isolamento explícito, orçamento HTTP,
settings da operação e afins vazariam para a thread nova só num dos
builds (achado do canário 3.15t do qobuz). Quem precisa do contexto
usa ``rodar``/``asyncio.to_thread``, que propagam de propósito.
"""

from __future__ import annotations

import asyncio
import contextvars
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import partial, wraps
from typing import Any, Callable

_TETOS = {"escrita": 8, "pos": 8, "scan": 4}
_pools: dict[str, ThreadPoolExecutor] = {}
_trava = threading.Lock()
_TRAVA_PROMPT = threading.Lock()


def _ler_prompt(prompt: str) -> str:
    with _TRAVA_PROMPT:
        return input(prompt)


async def perguntar_async(prompt: str = "") -> str:
    """Executa input fora do event loop, sem ocupar os pools de trabalho."""
    laco = asyncio.get_running_loop()
    futuro = laco.create_future()

    def entregar(valor: Any = None, erro: BaseException | None = None) -> None:
        if futuro.done():
            return
        if erro is not None:
            futuro.set_exception(erro)
        else:
            futuro.set_result(valor)

    def ler_e_entregar() -> None:
        try:
            valor = _ler_prompt(prompt)
        except BaseException as erro:
            laco.call_soon_threadsafe(entregar, None, erro)
        else:
            laco.call_soon_threadsafe(entregar, valor)

    threading.Thread(
        target=isolada(ler_e_entregar),
        name="tidal-prompt",
        daemon=True,
    ).start()
    return await futuro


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


def isolada(funcao: Callable[..., Any]) -> Callable[..., Any]:
    """``funcao`` rodando com ``contextvars`` vazio, em qualquer build.

    Cada chamada cria um ``Context`` novo (um mesmo contexto não pode
    ser entrado ao mesmo tempo por threads de um pool). Serve para
    alvo de ``Thread``/``Timer`` e para item de ``ThreadPoolExecutor``
    avulso; os pools daqui propagam via ``rodar``.
    """

    @wraps(funcao)
    def chamada(*args: Any, **kwargs: Any) -> Any:
        return contextvars.Context().run(funcao, *args, **kwargs)

    return chamada


def thread_isolada(funcao: Callable[[], Any], *, nome: str | None = None) -> threading.Thread:
    """Thread daemon de fundo (não iniciada), sem herdar ``contextvars``."""
    return threading.Thread(target=isolada(funcao), name=nome, daemon=True)


def iniciar_isolada(funcao: Callable[[], Any], *, nome: str | None = None) -> threading.Thread:
    """Thread daemon de fundo já iniciada, sem herdar ``contextvars``."""
    fio = thread_isolada(funcao, nome=nome)
    fio.start()
    return fio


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
    # Trabalho bloqueante no executor existente é vigiado pela tarefa
    # do laço principal (sem thread nova): scan/organize/inspect/tags
    # lentos no aparelho avisam em vez de ficar mudos.
    from tidal_dl.auxiliares.demora import vigiar_async

    async with vigiar_async("processando no aparelho", motivo="processando"):
        return await loop.run_in_executor(executor(nome), chamada)


async def rodar_concluindo(nome: str, funcao: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
    """Não abandona mutação em thread quando o chamador é cancelado."""
    tarefa = asyncio.create_task(rodar(nome, funcao, *args, **kwargs))
    try:
        return await asyncio.shield(tarefa)
    except asyncio.CancelledError:
        while not tarefa.done():
            try:
                await asyncio.shield(tarefa)
            except asyncio.CancelledError:
                continue
            except BaseException:
                break
        raise


async def mapear_scan(funcao: Callable[[Any], Any], itens: list, *, limite: int = 4) -> list:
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
