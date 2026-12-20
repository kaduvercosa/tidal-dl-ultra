"""Pool com backpressure (``run_limited`` sobre o ``run_pool`` do ultra-core).

O lote entra como itens + ``worker(indice, item)``: workers fixos e fila
limitada (``limit * 2``), sem tarefa/coroutine por faixa. A semântica de
falha é a de sempre -- falha de faixa volta como resultado de erro do
job; exceção que escapa do worker é fatal (cancela o resto e sobe);
cancelamento/Ctrl+C propagam sem deixar tarefa órfã.
"""

import asyncio

import pytest
from tidal_dl.downloader import TrackResult, run_limited
from tidal_dl.exceptions import AuthenticationError


def run(c):
    return asyncio.run(c)


def test_backpressure_produtor_bloqueia_com_fila_cheia():
    async def cenario():
        produzidos = 0
        iniciados = 0
        liberar = asyncio.Event()

        def itens():
            nonlocal produzidos
            for item in range(50):
                produzidos += 1
                yield item

        async def job(indice, item):
            nonlocal iniciados
            iniciados += 1
            await liberar.wait()
            return item

        tarefa = asyncio.create_task(run_limited(itens(), job, 2))
        await asyncio.sleep(0.1)
        # Em voo: 2 executando + 4 na fila (limit*2) + 1 na mão do
        # produtor -- o gerador não foi drenado p/ 50 coroutines.
        assert iniciados == 2
        assert produzidos <= 2 + 4 + 1
        assert produzidos < 50
        antes = produzidos
        await asyncio.sleep(0.05)
        assert produzidos == antes
        assert not tarefa.done()

        liberar.set()
        assert await tarefa == list(range(50))
        assert produzidos == 50

    run(cenario())


def test_ordem_preservada_com_tempos_variados():
    async def job(indice, item):
        # Quem entra primeiro demora mais: o término inverte, o
        # resultado não.
        await asyncio.sleep((10 - item) * 0.005)
        return (indice, item * 10)

    out = run(run_limited(range(10), job, 4))
    assert out == [(item, item * 10) for item in range(10)]


def test_falha_de_item_como_resultado_nao_cancela_o_lote():
    async def job(indice, item):
        await asyncio.sleep(0.001)
        if item % 2:
            return TrackResult(item, str(item), error="HTTP 404: faixa indisponível")
        return TrackResult(item, str(item), success=True)

    out = run(run_limited(range(6), job, 2))
    assert [r.track_id for r in out] == list(range(6))
    assert [r.success for r in out] == [True, False, True, False, True, False]


def test_excecao_fatal_cancela_restantes_e_sobe_a_original():
    feitos = []
    cancelados = []

    async def job(indice, item):
        if item == 0:
            raise AuthenticationError("sessão morta")
        try:
            await asyncio.sleep(0.05)
        except asyncio.CancelledError:
            cancelados.append(item)
            raise
        feitos.append(item)
        return item

    with pytest.raises(AuthenticationError, match="sessão morta"):
        run(run_limited(range(10), job, 3))
    # Nada além da primeira onda chegou a concluir; quem estava em voo
    # foi cancelado (e a limpeza terminou antes de a exceção subir).
    assert feitos == []
    assert cancelados


def test_cancelamento_externo_propaga_sem_orfas():
    async def cenario():
        iniciados = []
        encerrados = []

        async def job(indice, item):
            iniciados.append(item)
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                await asyncio.sleep(0.01)  # limpeza assíncrona termina
                encerrados.append(item)
                raise
            return item

        tarefa = asyncio.create_task(run_limited(range(50), job, 2))
        await asyncio.sleep(0.05)
        tarefa.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tarefa
        assert len(iniciados) == 2
        assert sorted(encerrados) == sorted(iniciados)
        pendentes = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        assert pendentes == []

    run(cenario())


def test_keyboard_interrupt_do_worker_propaga_e_cancela_restantes():
    # Ctrl+C durante o download: o job levanta KeyboardInterrupt (via
    # abort_event) e ele tem de subir -- é o caminho da saída 130 --
    # cancelando os demais, sem virar resultado nem CancelledError.
    feitos = []

    async def job(indice, item):
        if item == 0:
            raise KeyboardInterrupt
        await asyncio.sleep(0.05)
        feitos.append(item)
        return item

    with pytest.raises(KeyboardInterrupt):
        run(run_limited(range(6), job, 3))
    assert feitos == []


def test_workers_um_processa_em_ordem():
    ordem = []

    async def job(indice, item):
        ordem.append(item)
        await asyncio.sleep(0.001)
        return item + 100

    out = run(run_limited(range(5), job, 1))
    assert out == [100, 101, 102, 103, 104]
    assert ordem == [0, 1, 2, 3, 4]


def test_lote_vazio_e_mais_workers_que_itens():
    async def job(indice, item):
        return item

    assert run(run_limited([], job, 3)) == []
    assert run(run_limited(iter([]), job, 1)) == []
    assert run(run_limited(["x"], job, 8)) == ["x"]
