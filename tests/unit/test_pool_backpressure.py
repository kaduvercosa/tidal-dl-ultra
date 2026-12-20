"""Pool com backpressure (``run_limited`` sobre o ``run_pool`` do ultra-core).

O lote entra como itens + ``worker(indice, item)``: workers fixos e fila
limitada (``limit * 2``), sem tarefa/coroutine por faixa. A semântica de
falha é a de sempre -- falha de faixa volta como resultado de erro do
job; exceção que escapa do worker é fatal via ``is_fatal`` do
ultra-core 0.9.1 (cancela o resto e sobe a original, sem supervisor/
barreira/tradução locais no tidal); cancelamento/Ctrl+C propagam sem
deixar tarefa órfã. Os casos fatais/cancelamento rodam nos dois
caminhos do núcleo: TaskGroup (3.11+) e manual forçado (3.10).
"""

import asyncio

import pytest
import ultra_core.pool
from tidal_dl.downloader import TrackResult, run_limited
from tidal_dl.exceptions import AuthenticationError


def run(c):
    return asyncio.run(c)


# Os dois caminhos de orquestração do núcleo: TaskGroup (3.11+) e
# manual (3.10, forçado trocando ``_TaskGroup`` por None). O contrato
# fatal/cancelamento tem de ser o mesmo nos dois.
ambos_caminhos = pytest.mark.parametrize(
    "manual", [False, True], ids=["taskgroup", "manual-3.10"]
)


def forcar_caminho(manual, monkeypatch):
    if manual:
        monkeypatch.setattr(ultra_core.pool, "_TaskGroup", None)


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


@ambos_caminhos
def test_excecao_fatal_cancela_restantes_e_sobe_a_original(manual, monkeypatch):
    forcar_caminho(manual, monkeypatch)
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
    # Nada além do item fatal concluiu: quem já estava em voo foi
    # cancelado e quem ainda não tinha começado nem começa (o pool do
    # núcleo fecha a porta no primeiro fatal), com a limpeza
    # terminada antes de subir.
    assert feitos == []
    assert set(cancelados) <= {1, 2}


@ambos_caminhos
def test_cancelamento_externo_propaga_sem_orfas(manual, monkeypatch):
    forcar_caminho(manual, monkeypatch)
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


@ambos_caminhos
def test_keyboard_interrupt_do_worker_propaga_e_cancela_restantes(manual, monkeypatch):
    forcar_caminho(manual, monkeypatch)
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


@ambos_caminhos
def test_keyboard_interrupt_chega_como_keyboard_interrupt_no_await(manual, monkeypatch):
    # Regressão (review do PR #96, agora pelo núcleo 0.9.1 sem tradução
    # local): KeyboardInterrupt do worker chega ao chamador como ele
    # mesmo nos dois caminhos -- no manual (Python 3.10) o await não
    # pode receber CancelledError (o except KeyboardInterrupt do
    # álbum/playlist, saída 130, não rodaria) e no TaskGroup (3.11+)
    # não pode derrubar a tarefa principal por fora da cadeia de
    # await. O tipo tem de ser observado DENTRO da corrotina
    # principal, não fora do asyncio.run.
    forcar_caminho(manual, monkeypatch)
    feitos = []

    async def principal():
        async def job(indice, item):
            if item == 0:
                raise KeyboardInterrupt
            await asyncio.sleep(0.05)
            feitos.append(item)
            return item

        with pytest.raises(KeyboardInterrupt):
            await run_limited(range(6), job, 3)

    run(principal())
    assert feitos == []


@ambos_caminhos
def test_erro_de_saida_fatal_nao_processa_arquivos_na_fila(manual, monkeypatch):
    forcar_caminho(manual, monkeypatch)
    # Regressão (review do PR #96): nos retroativos tags/lyrics, uma
    # exceção que escapa do processar (ex.: BrokenPipeError ao
    # imprimir o bloco, leitor do pipe fechado) não pode virar item
    # coletado pelo pool enquanto o resto da fila continua sendo
    # gravado -- é fatal, cancela a fila e sobe na hora. É a
    # semântica do run_limited que os dois comandos consomem.
    gravados = []

    async def executar(indice, path):
        gravados.append(path)
        if indice == 0:
            raise BrokenPipeError("leitor do pipe fechou")

    with pytest.raises(BrokenPipeError):
        run(run_limited([f"arq{i}.flac" for i in range(6)], executar, 1))
    assert gravados == ["arq0.flac"]


@ambos_caminhos
def test_cancelled_error_espontaneo_do_worker_continua_cancelamento(manual, monkeypatch):
    forcar_caminho(manual, monkeypatch)
    # CancelledError levantado pelo próprio worker é fatal do núcleo
    # e não vira outro tipo: chega ao await como cancelamento e os
    # itens em voo são encerrados, sem órfãs.
    async def principal():
        encerrados = []

        async def job(indice, item):
            if item == 0:
                raise asyncio.CancelledError
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                encerrados.append(item)
                raise
            return item

        with pytest.raises(asyncio.CancelledError):
            await run_limited(range(6), job, 3)
        # Quem já tinha começado foi encerrado pelo cancelamento; no
        # caminho manual (3.10) os demais consumidores podem nem ter
        # começado o job quando o cancelamento chega.
        assert set(encerrados) <= {1, 2}
        pendentes = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        assert pendentes == []

    run(principal())


@ambos_caminhos
def test_excecao_generica_que_escapa_eh_fatal_com_fila_cheia(manual, monkeypatch):
    # O predicado is_fatal do tidal marca qualquer exceção que escapa
    # do worker (falha comum já virou TrackResult/stats dentro do
    # job): disco cheio no meio do lote cancela o resto, item na fila
    # nem começa e a fila cheia não trava o encerramento.
    forcar_caminho(manual, monkeypatch)
    iniciados = []

    async def job(indice, item):
        iniciados.append(item)
        if item == 0:
            raise OSError(28, "No space left on device")
        await asyncio.sleep(0.05)
        return item

    with pytest.raises(OSError, match="No space left"):
        run(run_limited(range(20), job, 2))
    assert set(iniciados) <= {0, 1}


@ambos_caminhos
def test_system_exit_do_worker_propaga_como_ele_mesmo(manual, monkeypatch):
    forcar_caminho(manual, monkeypatch)
    feitos = []

    async def job(indice, item):
        if item == 0:
            raise SystemExit(3)
        await asyncio.sleep(0.05)
        feitos.append(item)
        return item

    with pytest.raises(SystemExit) as excinfo:
        run(run_limited(range(6), job, 3))
    assert excinfo.value.code == 3
    assert feitos == []


@ambos_caminhos
def test_erro_do_iteravel_eh_fatal_e_cancela_em_voo(manual, monkeypatch):
    # Erro ao produzir item (ex.: lista preguiçosa de faixas quebrando
    # no meio) é fatal do núcleo: sobe como ele mesmo, sem virar
    # resultado parcial, e quem estava em voo é encerrado.
    forcar_caminho(manual, monkeypatch)
    encerrados = []

    def itens():
        yield 0
        yield 1
        raise RuntimeError("catálogo quebrou no meio")

    async def job(indice, item):
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            encerrados.append(item)
            raise
        return item

    with pytest.raises(RuntimeError, match="catálogo quebrou"):
        run(run_limited(itens(), job, 2))
    assert set(encerrados) <= {0, 1}


@ambos_caminhos
def test_fatal_no_adaptativo_nao_comeca_quem_esperava_vaga(manual, monkeypatch):
    # Com --adaptive-workers o gate começa com no máximo 2 executando;
    # quem espera vaga no gate não pode começar depois do fatal (o
    # pool cancela os consumidores, inclusive os em espera).
    forcar_caminho(manual, monkeypatch)
    iniciados = []

    async def job(indice, item):
        iniciados.append(item)
        if item == 0:
            await asyncio.sleep(0.01)
            raise AuthenticationError("sessão morta")
        await asyncio.sleep(0.05)
        return TrackResult(item, str(item), success=True)

    with pytest.raises(AuthenticationError, match="sessão morta"):
        run(run_limited(range(10), job, 6, adaptive=True))
    assert set(iniciados) <= {0, 1}


def test_predicado_is_fatal_marca_toda_excecao_que_escapa():
    from tidal_dl.downloads.downloader import _excecao_do_worker_eh_fatal

    assert _excecao_do_worker_eh_fatal(AuthenticationError("x")) is True
    assert _excecao_do_worker_eh_fatal(BrokenPipeError("x")) is True
    assert _excecao_do_worker_eh_fatal(OSError(28, "disco cheio")) is True
