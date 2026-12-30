"""Fatia de desempenho 2: executores, janela, capa, lote, prefetch."""

from __future__ import annotations

import asyncio
import contextvars
import json
import os
import sqlite3
import threading
from contextlib import closing

import pytest

from tidal_dl.apple.cover import baixar_capa_apple_cascata
from tidal_dl.auxiliares import executores
from tidal_dl.biblioteca import historico
from tidal_dl.downloads.janela import baixar_janela
from tidal_dl.tags.retro_journal import ProgressoRetro


def rodar(coro):
    return asyncio.run(coro)


# --- executores dedicados -------------------------------------------------


def test_executores_pools_distintos_e_contexto():
    var = contextvars.ContextVar("vista", default="")

    async def main():
        var.set("arvore")
        nomes = {}
        for nome in ("escrita", "pos", "scan"):
            nomes[nome] = await executores.rodar(nome, lambda: (threading.current_thread().name, var.get()))
        return nomes

    nomes = rodar(main())
    assert nomes["escrita"][0].startswith("tidal-escrita")
    assert nomes["pos"][0].startswith("tidal-pos")
    assert nomes["scan"][0].startswith("tidal-scan")
    assert all(v == "arvore" for _t, v in nomes.values())
    assert executores.tetos() == {"escrita": 8, "pos": 8, "scan": 4}
    with pytest.raises(ValueError):
        executores.executor("rede")


def test_perguntar_async_nao_bloqueia_o_event_loop(monkeypatch):
    iniciou = threading.Event()
    liberar = threading.Event()

    def entrada(prompt):
        iniciou.set()
        liberar.wait(timeout=2)
        return prompt

    monkeypatch.setattr("builtins.input", entrada)

    async def main():
        tarefa = asyncio.create_task(executores.perguntar_async("prompt"))
        await asyncio.sleep(0.02)
        assert iniciou.is_set()
        assert not tarefa.done()
        liberar.set()
        return await tarefa

    assert rodar(main()) == "prompt"


def test_rodar_concluindo_espera_mutacao_antes_de_sair_cancelado():
    iniciou = threading.Event()
    liberar = threading.Event()
    terminou = threading.Event()

    def mutacao():
        iniciou.set()
        liberar.wait(timeout=2)
        terminou.set()

    async def main():
        tarefa = asyncio.create_task(executores.rodar_concluindo("escrita", mutacao))
        await asyncio.sleep(0.02)
        assert iniciou.is_set()
        tarefa.cancel()
        await asyncio.sleep(0.02)
        assert not tarefa.done()
        liberar.set()
        with pytest.raises(asyncio.CancelledError):
            await tarefa
        assert terminou.is_set()

    rodar(main())


def test_mapear_scan_ordem_e_janela():
    em_voo = 0
    pico = 0
    trava = threading.Lock()

    def trabalho(i):
        nonlocal em_voo, pico
        with trava:
            em_voo += 1
            pico = max(pico, em_voo)
        import time

        time.sleep(0.01 * (5 - i % 5))
        with trava:
            em_voo -= 1
        return i * 2

    resultado = rodar(executores.mapear_scan(trabalho, list(range(20)), limite=4))
    assert resultado == [i * 2 for i in range(20)]
    assert pico <= 4


# --- janela DASH/HLS -------------------------------------------------------


def test_janela_ordem_com_latencias_diferentes():
    gravados = []

    async def buscar(i):
        await asyncio.sleep(0.02 * (10 - i))
        return bytes([i]) * 10

    async def gravar(i, dados):
        gravados.append((i, dados))

    rodar(baixar_janela(buscar, gravar, total=10, trabalhadores=4))
    assert [i for i, _d in gravados] == list(range(10))


def test_janela_orcamento_pausa_buscas():
    lancadas = []
    liberar = asyncio.Event()

    async def main():
        gravados = []

        async def buscar(i):
            lancadas.append(i)
            return b"x" * 100

        async def gravar(i, dados):
            if i == 0:
                await liberar.wait()
            gravados.append(i)

        tarefa = asyncio.ensure_future(
            baixar_janela(buscar, gravar, total=10, trabalhadores=8, orcamento_bytes=250)
        )
        await asyncio.sleep(0.1)
        # Orçamento de 250 com segmentos de 100: no máximo ~3 prontos +
        # o próximo a gravar; nunca os 10 de uma vez.
        assert len(lancadas) <= 8  # teto de segmentos; orçamento segura o resto
        liberar.set()
        await tarefa
        assert gravados == list(range(10))

    rodar(main())


def test_janela_erro_grava_prefixo_e_propaga():
    gravados = []

    async def buscar(i):
        if i == 5:
            raise RuntimeError("segmento 5 falhou")
        return b"y" * 10

    async def gravar(i, dados):
        gravados.append(i)

    with pytest.raises(RuntimeError):
        rodar(baixar_janela(buscar, gravar, total=10, trabalhadores=3))
    assert gravados == [0, 1, 2, 3, 4]


def test_janela_retomada_inicio():
    gravados = []

    async def buscar(i):
        return bytes([i])

    async def gravar(i, dados):
        gravados.append(i)

    rodar(baixar_janela(buscar, gravar, total=8, inicio=5, trabalhadores=2))
    assert gravados == [5, 6, 7]


# --- capa Apple em cascata -------------------------------------------------


class _RespHead:
    def __init__(self, status, tamanho=None):
        self.status_code = status
        self.headers = {"content-length": str(tamanho)} if tamanho is not None else {}


class _RespStream:
    def __init__(self, dados, anunciado=None):
        self.status = 200
        self.headers = {"content-length": str(anunciado)} if anunciado is not None else {}
        self._dados = dados
        self.lidos = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def iter_chunks(self, _n):
        for i in range(0, len(self._dados), 100):
            pedaco = self._dados[i : i + 100]
            self.lidos += len(pedaco)
            yield pedaco


class _HttpCapa:
    def __init__(self, tamanhos):
        self.tamanhos = tamanhos  # sufixo -> (status, tamanho, dados)
        self.heads = []
        self.streams = []
        self.resps = {}

    async def head(self, url, timeout=None):
        self.heads.append(url)
        for sufixo, (status, tamanho, _dados) in self.tamanhos.items():
            if sufixo in url:
                return _RespHead(status, tamanho)
        return _RespHead(404)

    def stream(self, url, headers=None, timeout=None):
        self.streams.append(url)
        for sufixo, (_status, tamanho, dados) in self.tamanhos.items():
            if sufixo in url:
                resp = _RespStream(dados, anunciado=tamanho)
                self.resps[url] = resp
                return resp
        raise AssertionError(url)


URL = "https://cdn.example/100x100bb.jpg"


def test_capa_escolhe_maior_que_cabe_e_baixa_um_so():
    http = _HttpCapa(
        {
            "3000x3000bb": (200, 20 * 1024 * 1024, b"g" * 10),
            "2000x2000bb": (200, 500, b"m" * 500),
            "1000x1000bb": (200, 200, b"p" * 200),
        }
    )
    dados = rodar(
        baixar_capa_apple_cascata(http, URL, ["3000x3000bb", "2000x2000bb", "1000x1000bb"], 16 * 1024 * 1024)
    )
    assert dados == b"m" * 500
    assert len(http.heads) == 3
    assert len(http.streams) == 1 and "2000x2000bb" in http.streams[0]


def test_capa_sem_content_length_aborta_no_teto():
    http = _HttpCapa(
        {
            "3000x3000bb": (200, None, b"g" * 5000),
            "1000x1000bb": (200, None, b"p" * 300),
        }
    )
    dados = rodar(baixar_capa_apple_cascata(http, URL, ["3000x3000bb", "1000x1000bb"], 1000))
    assert dados == b"p" * 300
    grande = [r for u, r in http.resps.items() if "3000" in u][0]
    assert grande.lidos <= 1100  # abortou logo acima do teto, sem o corpo inteiro


# --- SQLite em lote --------------------------------------------------------


def test_historico_registrar_lote(tmp_path):
    db = str(tmp_path / "h.db")
    registros = [(i, f"ISRC{i}", f"Faixa {i}", "Artista", "FLAC", "24", "96", "/tmp") for i in range(200)]
    assert historico.registrar_lote(db, registros) == 200
    with closing(sqlite3.connect(db)) as conn, conn:
        total = conn.execute("SELECT COUNT(*) FROM track_history").fetchone()[0]
    assert total == 200
    assert historico.registrar_lote(db, []) == 0
    assert historico.registrar_lote(None, registros) == 0


# --- progresso retroativo coalescido ---------------------------------------


def test_progresso_retro_nao_grava_a_cada_arquivo(tmp_path):
    progresso = ProgressoRetro.open(str(tmp_path), "tags", str(tmp_path))
    progresso.start(keep_done=False)
    caminho = progresso.state_path
    with open(caminho, encoding="utf-8") as fh:
        inicial = fh.read()
    for i in range(10):
        caminho_f = os.path.join(str(tmp_path), f"f{i}.flac")
        with open(caminho_f, "wb") as fh:
            fh.write(b"x")
        progresso.record(caminho_f, "ok")
    with open(caminho, encoding="utf-8") as fh:
        assert fh.read() == inicial  # ainda não persistiu os 10
    progresso.finish()
    with open(caminho, encoding="utf-8") as fh:
        estado = json.load(fh)
    arquivos = estado["roots"][progresso.root]["files"]
    assert len(arquivos) == 10


# --- prefetch do próximo álbum ---------------------------------------------


def test_prefetch_proximo_album_lote():
    from tidal_dl.nucleo.core import TidalDL

    ordem = []

    class ApiFake:
        async def get_album_with_items(self, album_id):
            ordem.append(f"meta:{album_id}")
            return (album_id, [], [])

    class DlFake:
        async def download_album(self, album_id, prefetched_items=None):
            if prefetched_items is not None:
                await prefetched_items
            ordem.append(f"dl-inicio:{album_id}")
            await asyncio.sleep(0.01)
            ordem.append(f"dl-fim:{album_id}")

            class R:
                ok = True

            return R()

    async def main():
        app = TidalDL.__new__(TidalDL)
        app.api = ApiFake()
        app.downloader = DlFake()

        class S:
            dry_run = False
            tag_only = False
            delay = 0
            max_workers = 2
            directory = "/tmp"

        app.settings = S()
        return await app.download_urls(["https://tidal.com/album/1", "https://tidal.com/album/2"])

    resultado = rodar(main())
    assert resultado == {"ok": 2, "failed": 0}
    # Metadados do álbum 2 começaram antes do download do 1 terminar.
    assert ordem.index("meta:2") < ordem.index("dl-fim:1")
