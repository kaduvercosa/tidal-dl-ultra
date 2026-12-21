"""Janela de segmentos DASH/HLS: busca paralela, escrita em ordem.

Desenho (fatia de desempenho): quem busca não espera quem grava e quem
grava não espera a janela encher.

* **Escritora separada**: uma tarefa só consome o prefixo contíguo já
  buscado e grava em ordem — a retomada (DASH por contagem de
  segmentos, HLS do zero) continua valendo, porque só o prefixo
  gravado conta como confirmado.
* **Orçamento de bytes**: além do teto de segmentos em voo
  (``trabalhadores``), os segmentos prontos esperando escrita não
  passam de ``orcamento_bytes`` (o próximo a gravar sempre pode ser
  buscado, senão um segmento gigante travaria a janela). Antes o teto
  era só contagem: 16 segmentos de vídeo grandes residentes por faixa,
  vezes as faixas em paralelo, sem limite de memória declarado.
* Falha/aborto cancela buscas em voo e propaga a exceção original;
  segmento já gravado não é regravado na retomada.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Awaitable, Callable

ORCAMENTO_PADRAO = 32 * 1024 * 1024


async def baixar_janela(
    buscar: Callable[[int], Awaitable[bytes]],
    gravar: Callable[[int, bytes], Awaitable[None]],
    *,
    total: int,
    inicio: int = 0,
    trabalhadores: int = 6,
    orcamento_bytes: int = ORCAMENTO_PADRAO,
    abort_check: Callable[[], bool] | None = None,
) -> None:
    """Busca ``inicio..total-1`` em janela e grava em ordem via ``gravar``.

    ``buscar(indice)`` devolve os bytes do segmento; ``gravar(indice,
    dados)`` grava e atualiza o estado confirmado de quem chama (só é
    chamado na ordem, um por vez, pela escritora).
    """
    if total <= inicio:
        return
    janela = max(1, int(trabalhadores or 1))
    orcamento = max(1, int(orcamento_bytes or ORCAMENTO_PADRAO))
    cond = asyncio.Condition()
    prontos: dict[int, bytes] = {}
    bytes_prontos = 0
    # Estimativa p/ os em voo (tamanho só se sabe ao chegar): média dos
    # já buscados; sem média ainda, vale só o teto de segmentos.
    buscados = 0
    bytes_buscados = 0
    proximo_buscar = inicio
    proximo_gravar = inicio
    erro: BaseException | None = None
    tarefas: dict[int, asyncio.Task] = {}

    async def buscar_e_guardar(indice: int) -> None:
        nonlocal bytes_prontos, erro, buscados, bytes_buscados
        try:
            dados = await buscar(indice)
        except BaseException as exc:  # noqa: BLE001 - propagado pela escritora/laço
            async with cond:
                if erro is None:
                    erro = exc
                cond.notify_all()
            return
        async with cond:
            prontos[indice] = dados
            bytes_prontos += len(dados)
            buscados += 1
            bytes_buscados += len(dados)
            cond.notify_all()

    async def escritora() -> None:
        nonlocal bytes_prontos, proximo_gravar, erro
        while proximo_gravar < total:
            async with cond:
                while proximo_gravar not in prontos and erro is None:
                    await cond.wait()
                if erro is not None and proximo_gravar not in prontos:
                    return
                dados = prontos.pop(proximo_gravar)
                bytes_prontos -= len(dados)
                cond.notify_all()
            try:
                await gravar(proximo_gravar, dados)
            except BaseException as exc:  # noqa: BLE001 - idem
                async with cond:
                    if erro is None:
                        erro = exc
                    cond.notify_all()
                return
            proximo_gravar += 1
            async with cond:
                cond.notify_all()

    tarefa_escritora = asyncio.ensure_future(escritora())
    try:
        while proximo_gravar < total:
            if erro is not None:
                raise erro
            if abort_check is not None and abort_check():
                raise KeyboardInterrupt
            # Lança buscas até o teto de segmentos ou o orçamento de
            # bytes prontos; o próximo a gravar sempre entra.
            lancou = False
            media = bytes_buscados // buscados if buscados else 0
            while (
                proximo_buscar < total
                and len(tarefas) < janela
                and (
                    bytes_prontos + len(tarefas) * media < orcamento
                    or proximo_buscar == proximo_gravar
                )
            ):
                tarefas[proximo_buscar] = asyncio.ensure_future(buscar_e_guardar(proximo_buscar))
                proximo_buscar += 1
                lancou = True
            # Limpa tarefas terminadas da conta da janela.
            for indice in [i for i, t in tarefas.items() if t.done()]:
                tarefas.pop(indice)
            if proximo_gravar >= total:
                break
            if not lancou and not tarefas and proximo_buscar < total and bytes_prontos >= orcamento:
                # Escritora drena o orçamento; espera ela avisar.
                pass
            async with cond:
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(cond.wait(), timeout=0.25)
        await tarefa_escritora
        if erro is not None:
            raise erro
    except BaseException as exc:
        # Escritora termina a gravação em curso (nunca cancela no meio:
        # bytes gravados sem o estado confirmado duplicariam na
        # retomada); buscas em voo são canceladas.
        async with cond:
            if erro is None:
                erro = exc
            cond.notify_all()
        for tarefa in tarefas.values():
            tarefa.cancel()
        await asyncio.gather(
            asyncio.shield(tarefa_escritora), *tarefas.values(), return_exceptions=True
        )
        raise
