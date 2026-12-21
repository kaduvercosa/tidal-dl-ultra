"""Benchmark offline reproduzível dos downloads paralelos (sem rede real).

Uso: ``python tools/benchmark_desempenho.py [--rodadas 3]``

Mede, com latência fixa simulada e mediana das rodadas:

1. HLS de vídeo pelo código real (``hls.download_hls``): 60 segmentos de
   50 ms em série (janela 1) contra a janela paralela (6), escrita em
   ordem conferida byte a byte. Em código sem a janela, só a série roda.
2. Prefetch de letra (modelo do desenho): 12 faixas, download de 0,30 s
   e letra de 0,20 s com 3 workers — letra na vaga de pós (sequencial
   depois do download) contra letra buscada junto com o download.
3. Capa Apple pelo código real: tamanhos acima do teto de 16 MiB não
   podem custar o corpo inteiro em série (bytes transferidos contam).
4. Histórico SQLite (200 faixas), progresso retroativo (300 arquivos) e
   leitura de scan (80 arquivos × 5 ms) pelo código real.
5. Prefetch do próximo álbum (modelo): metadados de 0,10 s buscados
   durante o download de 0,20 s do álbum atual, em lote de 6.

São tetos do desenho com latência simulada, não promessa em rede real:
no CDN quem manda é banda/latência e o limitador da API; no a-Shell,
disco e CPU do aparelho.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import inspect
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tidal_dl.downloads import hls  # noqa: E402


class _RespostaFalsa:
    status = 200
    headers: dict = {}

    def __init__(self, dados: bytes, latencia: float):
        self._dados = dados
        self._latencia = latencia

    async def iter_chunks(self, tamanho: int):
        await asyncio.sleep(self._latencia)
        yield self._dados


class _HttpFalso:
    """Stream com latência fixa por segmento; registra o pico em voo."""

    def __init__(self, latencia: float):
        self.latencia = latencia
        self.em_voo = 0
        self.pico = 0

    @contextlib.asynccontextmanager
    async def stream(self, url, headers=None, timeout=None):
        self.em_voo += 1
        self.pico = max(self.pico, self.em_voo)
        try:
            yield _RespostaFalsa(url.encode(), self.latencia)
        finally:
            self.em_voo -= 1


async def _medir_hls(janela: int, segmentos: int = 60, latencia: float = 0.05) -> tuple[float, int]:
    playlist = hls.MediaPlaylist(
        segments=[hls.Segment(f"https://cdn/seg{indice:03d}.ts", indice) for indice in range(segmentos)]
    )
    esperado = b"".join(segmento.url.encode() for segmento in playlist.segments)
    http = _HttpFalso(latencia)
    kwargs: dict = {"playlist": playlist}
    if "segment_workers" in inspect.signature(hls.download_hls).parameters:
        kwargs["segment_workers"] = janela
    with tempfile.TemporaryDirectory() as pasta:
        destino = str(Path(pasta) / "video.ts")
        inicio = time.perf_counter()
        await hls.download_hls(http, "https://cdn/media.m3u8", destino, **kwargs)
        decorrido = time.perf_counter() - inicio
        gravado = Path(destino).read_bytes()
    if gravado != esperado:
        raise AssertionError("HLS gravou fora de ordem")
    return decorrido, http.pico


async def _medir_prefetch(prefetch: bool, faixas: int = 12, workers: int = 3) -> float:
    semaforo = asyncio.Semaphore(workers)

    async def uma_faixa() -> None:
        async with semaforo:
            if prefetch:
                await asyncio.gather(asyncio.sleep(0.30), asyncio.sleep(0.20))
            else:
                await asyncio.sleep(0.30)
                await asyncio.sleep(0.20)

    inicio = time.perf_counter()
    await asyncio.gather(*(uma_faixa() for _ in range(faixas)))
    return time.perf_counter() - inicio


class _HttpCapa:
    """CDN Apple falso: latência por requisição e corpo por tamanho."""

    TAMANHOS = {
        "10000x10000bb": 20 * 1024 * 1024,
        "6000x6000bb": 17 * 1024 * 1024,
        "3000x3000bb": 2 * 1024 * 1024,
        "1200x1200bb": 512 * 1024,
        "600x600bb": 128 * 1024,
    }

    def __init__(self, latencia=0.05):
        self.latencia = latencia
        self.bytes_transferidos = 0
        self.requisicoes = []

    def _tamanho(self, url):
        for nome, tamanho in self.TAMANHOS.items():
            if nome in url:
                return tamanho
        return 1024

    async def request(self, method, url, params=None, data=None, headers=None, timeout=None):
        from tidal_dl.rede.net import Response

        self.requisicoes.append((method, url))
        await asyncio.sleep(self.latencia)
        tamanho = self._tamanho(url)
        if method == "HEAD":
            return Response(200, {"content-length": str(tamanho)}, b"")
        self.bytes_transferidos += tamanho
        return Response(200, {"content-length": str(tamanho)}, b"x" * tamanho)

    @contextlib.asynccontextmanager
    async def stream(self, url, headers=None, timeout=None):
        self.requisicoes.append(("STREAM", url))
        tamanho = self._tamanho(url)
        http = self

        class Resp:
            status = 200
            headers = {"content-length": str(tamanho)}

            async def iter_chunks(self, bloco):
                await asyncio.sleep(http.latencia)
                http.bytes_transferidos += tamanho
                yield b"x" * tamanho

        yield Resp()


async def _medir_capa_apple() -> tuple[float, int, int]:
    from tidal_dl.apple.cover import ClienteHttpTidal
    from tidal_dl.downloads.downloader import Downloader

    http = _HttpCapa()
    stub = object.__new__(Downloader)
    stub._http_apple = ClienteHttpTidal(http)
    inicio = time.perf_counter()
    dados = await stub._baixar_capa_apple("https://cdn/100x100bb.jpg")
    decorrido = time.perf_counter() - inicio
    if not dados or len(dados) != 2 * 1024 * 1024:
        raise AssertionError("capa Apple escolheu tamanho errado")
    return decorrido, http.bytes_transferidos, len(http.requisicoes)


def _medir_historico(faixas=200) -> float:
    from tidal_dl.biblioteca import historico

    with tempfile.TemporaryDirectory() as pasta:
        banco = str(Path(pasta) / "tidal_dl.db")
        registros = [
            (indice, f"ISRC{indice}", f"Faixa {indice}", "Artista", "FLAC", 24, "96", pasta)
            for indice in range(faixas)
        ]
        inicio = time.perf_counter()
        lote = getattr(historico, "registrar_lote", None)
        if lote is not None:
            lote(banco, registros)
        else:
            for registro in registros:
                historico.registrar(banco, *registro)
        return time.perf_counter() - inicio


def _medir_progresso_retro(arquivos=300) -> float:
    from tidal_dl.tags.retro_journal import ProgressoRetro

    with tempfile.TemporaryDirectory() as pasta:
        raiz = Path(pasta) / "musica"
        raiz.mkdir()
        caminhos = []
        for indice in range(arquivos):
            caminho = raiz / f"{indice:03d}.flac"
            caminho.write_bytes(b"x")
            caminhos.append(str(caminho))
        progresso = ProgressoRetro.open(pasta, "tags", str(raiz))
        progresso.start(keep_done=False)
        inicio = time.perf_counter()
        for caminho in caminhos:
            progresso.record(caminho, "ok")
        progresso.finish()
        return time.perf_counter() - inicio


async def _medir_scan(arquivos=80) -> float:
    from tidal_dl.biblioteca import identidade

    with tempfile.TemporaryDirectory() as pasta:
        for indice in range(arquivos):
            Path(pasta, f"{indice:03d}.flac").write_bytes(b"x")

        def leitor(caminho):
            time.sleep(0.005)
            return identidade.LeituraFaixa(caminho)

        inicio = time.perf_counter()
        leituras = await identidade.ler_pasta(pasta, leitor)
        decorrido = time.perf_counter() - inicio
    if len(leituras) != arquivos:
        raise AssertionError("scan perdeu arquivos")
    return decorrido


async def _medir_proximo_album(prefetch: bool, albuns=6) -> float:
    inicio = time.perf_counter()
    proximo = None
    for _ in range(albuns):
        if prefetch:
            if proximo is None:
                await asyncio.sleep(0.10)
            else:
                await proximo
            proximo = asyncio.ensure_future(asyncio.sleep(0.10))
            await asyncio.sleep(0.20)
        else:
            await asyncio.sleep(0.10)
            await asyncio.sleep(0.20)
    if proximo is not None:
        proximo.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await proximo
    return time.perf_counter() - inicio


async def _principal(rodadas: int) -> None:
    tem_janela = "segment_workers" in inspect.signature(hls.download_hls).parameters
    serie = [await _medir_hls(1) for _ in range(rodadas)]
    tempo_serie = statistics.median(tempo for tempo, _pico in serie)
    print(f"HLS série (janela 1): {tempo_serie:.3f} s (pico em voo {serie[0][1]})")
    if tem_janela:
        janela = [await _medir_hls(6) for _ in range(rodadas)]
        tempo_janela = statistics.median(tempo for tempo, _pico in janela)
        print(
            f"HLS janela 6: {tempo_janela:.3f} s (pico em voo {janela[0][1]}), "
            f"razão {tempo_serie / tempo_janela:.1f}x"
        )
    else:
        print("HLS janela paralela: ausente neste código (só a série foi medida)")
    sem = statistics.median([await _medir_prefetch(False) for _ in range(rodadas)])
    com = statistics.median([await _medir_prefetch(True) for _ in range(rodadas)])
    print(f"Letra na vaga de pós (modelo): {sem:.3f} s; com prefetch: {com:.3f} s, razão {sem / com:.1f}x")
    capas = [await _medir_capa_apple() for _ in range(rodadas)]
    capa_tempo = statistics.median(c[0] for c in capas)
    print(
        f"Capa Apple (teto 16 MiB): {capa_tempo:.3f} s, "
        f"{capas[0][1] / (1024 * 1024):.1f} MiB transferidos, {capas[0][2]} requisições"
    )
    historico = statistics.median([_medir_historico() for _ in range(rodadas)])
    print(f"Histórico SQLite 200 faixas: {historico:.3f} s")
    progresso = statistics.median([_medir_progresso_retro() for _ in range(rodadas)])
    print(f"Progresso retroativo 300 arquivos: {progresso:.3f} s")
    scan = statistics.median([await _medir_scan() for _ in range(rodadas)])
    print(f"Scan leitura 80 arquivos x 5 ms: {scan:.3f} s")
    sem_prefetch = statistics.median([await _medir_proximo_album(False) for _ in range(rodadas)])
    com_prefetch = statistics.median([await _medir_proximo_album(True) for _ in range(rodadas)])
    print(
        f"Próximo álbum (modelo): sem prefetch {sem_prefetch:.3f} s; "
        f"com prefetch {com_prefetch:.3f} s, razão {sem_prefetch / com_prefetch:.1f}x"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rodadas", type=int, default=3, help="rodadas por cenário (mediana)")
    args = parser.parse_args()
    asyncio.run(_principal(max(1, args.rodadas)))
