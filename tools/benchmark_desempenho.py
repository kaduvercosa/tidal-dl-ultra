"""Benchmark offline reproduzível dos downloads paralelos (sem rede real).

Uso: ``python tools/benchmark_desempenho.py [--rodadas 3]``

Mede, com latência fixa simulada e mediana das rodadas:

1. HLS de vídeo pelo código real (``hls.download_hls``): 60 segmentos de
   50 ms em série (janela 1) contra a janela paralela (6), escrita em
   ordem conferida byte a byte. Em código sem a janela, só a série roda.
2. Prefetch de letra (modelo do desenho): 12 faixas, download de 0,30 s
   e letra de 0,20 s com 3 workers — letra na vaga de pós (sequencial
   depois do download) contra letra buscada junto com o download.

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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rodadas", type=int, default=3, help="rodadas por cenário (mediana)")
    args = parser.parse_args()
    asyncio.run(_principal(max(1, args.rodadas)))
