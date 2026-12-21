"""Desempenho/paralelismo: janela HLS, prefetch, caches sem corrida.

Medição reproduzível em ``tools/benchmark_desempenho.py``; aqui ficam as
garantias de comportamento (ordem de escrita, pico em voo, uma busca só
por chave de cache, gate adaptativo proporcional e teto da capa).
"""

import asyncio
import contextlib

import pytest
from scenario import Scenario
from tidal_dl.downloader import TrackResult, run_limited
from tidal_dl.net import limites_conexoes

from tidal_dl import hls
from tidal_dl.downloads import downloader as dl_mod


def run(c):
    return asyncio.run(c)


class _HttpLatencia:
    """Stream falso com latência fixa; registra o pico em voo."""

    def __init__(self, latencia=0.02, dados=None):
        self.latencia = latencia
        self.dados = dados or {}
        self.em_voo = 0
        self.pico = 0
        self.buscas: list[str] = []

    @contextlib.asynccontextmanager
    async def stream(self, url, headers=None, timeout=None):
        self.buscas.append(url)
        self.em_voo += 1
        self.pico = max(self.pico, self.em_voo)
        http = self

        class Resp:
            status = 200
            headers: dict = {}

            async def iter_chunks(self, tamanho):
                await asyncio.sleep(http.latencia)
                yield http.dados.get(url, url.encode())

        try:
            yield Resp()
        finally:
            self.em_voo -= 1


def _playlist(n=12):
    return hls.MediaPlaylist(
        segments=[hls.Segment(f"https://cdn/seg{i:02d}.ts", i) for i in range(n)]
    )


def test_hls_janela_paralela_grava_em_ordem(tmp_path):
    http = _HttpLatencia()
    dest = str(tmp_path / "v.ts")
    stats = run(
        hls.download_hls(http, "https://cdn/m.m3u8", dest, playlist=_playlist(), segment_workers=6)
    )
    esperado = b"".join(f"https://cdn/seg{i:02d}.ts".encode() for i in range(12))
    assert open(dest, "rb").read() == esperado
    assert stats["segments"] == 12
    assert http.pico > 1  # janela de verdade, não série disfarçada


def test_hls_janela_um_e_serie(tmp_path):
    http = _HttpLatencia()
    dest = str(tmp_path / "v.ts")
    run(hls.download_hls(http, "https://cdn/m.m3u8", dest, playlist=_playlist(4), segment_workers=1))
    assert http.pico == 1


def test_hls_aborto_cancela_em_voo(tmp_path):
    http = _HttpLatencia(latencia=0.05)
    dest = str(tmp_path / "v.ts")
    with pytest.raises(KeyboardInterrupt):
        run(
            hls.download_hls(
                http,
                "https://cdn/m.m3u8",
                dest,
                playlist=_playlist(),
                segment_workers=6,
                abort_check=lambda: len(http.buscas) >= 6,
            )
        )


def test_limites_conexoes_escalam_com_workers():
    assert limites_conexoes(1) == (20, 10)
    assert limites_conexoes(3) == (22, 11)
    assert limites_conexoes(8) == (32, 16)
    assert limites_conexoes(100) == (32, 16)


def test_gate_adaptativo_inicio_proporcional():
    async def cenario(inicio, esperado):
        pico = 0
        rodando = 0
        liberar = asyncio.Event()

        async def job(indice, item):
            nonlocal pico, rodando
            rodando += 1
            pico = max(pico, rodando)
            await liberar.wait()  # segura a vaga: sem sucesso/ramp-up
            rodando -= 1
            return TrackResult(item, str(item), success=True)

        tarefa = asyncio.ensure_future(
            run_limited(range(12), job, 6, adaptive=True, inicio_adaptativo=inicio)
        )
        # Espera determinística (sem sleep fixo, que falha sob carga no
        # CI): até o gate encher, com prazo generoso.
        for _ in range(2000):
            if rodando >= esperado:
                break
            await asyncio.sleep(0.001)
        pico_inicial = pico
        liberar.set()
        await tarefa
        return pico_inicial

    assert run(cenario(None, 2)) == 2  # padrão conservador de sempre
    assert run(cenario(3, 3)) == 3  # pipeline: metade do teto 2×workers


def test_caches_sem_corrida_buscam_uma_vez(tmp_path):
    sc = Scenario(tmp_path, tracks=2)
    downloader = sc.downloader()
    album = run(sc.api.get_album(10))
    track = run(sc.api.get_track(1))
    sc.backend.calls.clear()

    async def cenario():
        albuns = await asyncio.gather(*(downloader._album_for(track) for _ in range(5)))
        capas = await asyncio.gather(*(downloader._cover(album) for _ in range(5)))
        faixas = await asyncio.gather(*(downloader._faixas_do_album(album) for _ in range(5)))
        return albuns, capas, faixas

    albuns, capas, faixas = run(cenario())
    assert all(a is albuns[0] for a in albuns)
    assert all(c == capas[0] and c for c in capas)
    assert all(f == faixas[0] and f for f in faixas)
    buscas_album = [c for c in sc.backend.calls if "/albums/10" in c[1] and "items" not in c[1]]
    buscas_capa = [c for c in sc.backend.calls if c[0] == "STREAM" and "resources.tidal.com" in c[1]]
    assert len(buscas_album) == 1
    assert len(buscas_capa) == 1


def test_capa_acima_do_teto_nao_entra_na_memoria(tmp_path, monkeypatch):
    sc = Scenario(tmp_path, tracks=1)
    downloader = sc.downloader()
    monkeypatch.setattr(dl_mod, "MAX_COVER_BYTES", 10)
    sc.backend.files["https://cdn/capa-grande.jpg"] = b"x" * 100
    assert run(downloader._fetch_bytes("https://cdn/capa-grande.jpg")) is None
    sc.backend.files["https://cdn/capa-ok.jpg"] = b"12345"
    assert run(downloader._fetch_bytes("https://cdn/capa-ok.jpg")) == b"12345"


def test_prefetch_letra_roda_junto_com_download(tmp_path, monkeypatch):
    sc = Scenario(tmp_path, tracks=1)
    downloader = sc.downloader()
    ordem: list[str] = []
    buscar_original = downloader._letras.buscar
    download_original = downloader._download_stream

    letra_pronta = asyncio.Event()

    async def buscar(**kwargs):
        ordem.append("letra-inicio")
        ordem.append("letra-fim")
        letra_pronta.set()
        return await buscar_original(**kwargs)

    async def download_stream(*args, **kwargs):
        ordem.append("download-inicio")
        # Sem prefetch, a letra só começaria depois do download e este
        # wait estouraria o prazo: determinístico, sem sleep fixo.
        await asyncio.wait_for(letra_pronta.wait(), timeout=10)
        ordem.append("download-fim")
        return await download_original(*args, **kwargs)

    monkeypatch.setattr(downloader._letras, "buscar", buscar)
    monkeypatch.setattr(downloader, "_download_stream", download_stream)
    res = run(downloader.download_album(10))
    assert res.ok
    # Letra começou (e terminou) durante o download, não depois dele.
    assert ordem.index("letra-inicio") < ordem.index("download-fim")
    assert ordem.index("letra-fim") < ordem.index("download-fim")


def test_gravar_pedacos_falha_parcial_trunca_ao_confirmado(tmp_path):
    # Review devin-ai #109: disco aceita parte do lote e falha; sem
    # truncar ao confirmado, a retomada duplicava o prefixo.
    destino = tmp_path / "audio.part"
    destino.write_bytes(b"AB")
    with open(destino, "r+b") as out:
        out.seek(2)

        class DiscoQueFalha:
            def __init__(self, real):
                self.real = real
                self.escritas = 0

            def write(self, dados):
                self.escritas += 1
                if self.escritas == 2:
                    raise OSError(28, "disco cheio")
                return self.real.write(dados)

            def truncate(self, tamanho):
                return self.real.truncate(tamanho)

            def seek(self, posicao):
                return self.real.seek(posicao)

        with pytest.raises(OSError, match="disco cheio"):
            dl_mod._gravar_pedacos(DiscoQueFalha(out), [b"C", b"D"], confirmado=2)
    assert destino.read_bytes() == b"AB"  # sem o "C" duplicado na retomada


def test_hls_on_activity_por_chunk_recebido(tmp_path):
    # Review devin-ai #109: vigia precisa de sinal por chunk, não só
    # por segmento gravado (limite de banda + janela paralela).
    http = _HttpLatencia(latencia=0.01)
    pulsos: list[int] = []
    progressos: list[int] = []
    dest = str(tmp_path / "v.ts")
    run(
        hls.download_hls(
            http,
            "https://cdn/m.m3u8",
            dest,
            playlist=_playlist(6),
            segment_workers=3,
            on_activity=lambda: pulsos.append(1),
            on_progress=lambda _b, prontos, _t: progressos.append(prontos),
        )
    )
    assert len(pulsos) == 6  # um por segmento/chunk recebido
    assert progressos == [1, 2, 3, 4, 5, 6]


def test_dash_retomada_confirmado_sem_contar_base_duas_vezes(tmp_path, monkeypatch):
    # Review devin-ai #109: na retomada DASH, o confirmado é só
    # state["bytes"] (já inclui tentativas anteriores); somar o
    # tamanho do arquivo truncaria além do fim, inserindo zeros.
    sc = Scenario(tmp_path, tracks=1, retries=3)
    sc.backend.cut["https://cdn/1/seg2.m4s"] = 3
    confirmados: list[int] = []
    gravar_original = dl_mod._gravar_pedacos

    def gravar(out, pedacos, confirmado=None):
        if confirmado is not None:
            confirmados.append(confirmado)
        return gravar_original(out, pedacos, confirmado)

    monkeypatch.setattr(dl_mod, "_gravar_pedacos", gravar)
    res = run(sc.downloader().download_album(10))
    assert res.ok
    init = sc.backend.files["https://cdn/1/init.mp4"]
    seg1 = sc.backend.files["https://cdn/1/seg1.m4s"]
    # Escrita do seg2 na retomada confirma init+seg1, não o dobro.
    assert len(init) + len(seg1) in confirmados
    assert 2 * (len(init) + len(seg1)) not in confirmados
