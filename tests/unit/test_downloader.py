"""Testes do downloader com um Tidal falso (sem rede, sem mutagen)."""

import asyncio
import os
from pathlib import Path

import pytest
from scenario import Scenario
from tidal_dl.downloader import (
    TrackResult,
    _download_error_text,
    _falha_de_rede,
    _resumo_conteudo_por_disco,
    dolby_file_format,
    effective_quality,
    quality_fields,
    run_limited,
)
from tidal_dl.exceptions import ApiError, AuthenticationError, RateLimitError
from tidal_dl.models import Album, Artist, Track, Video

from tidal_dl import db, sentinel
from tidal_dl.downloads.downloader import Downloader


def run(c):
    return asyncio.run(c)


def files(root):
    out = []
    for cur, _d, fs in os.walk(root):
        out += [os.path.relpath(os.path.join(cur, f), root) for f in fs]
    return sorted(out)


def test_quality_fields():
    # Só estimativa provisória de formato: bits/taxa nunca estimados
    # (a pasta é corrigida no fim pela qualidade real entregue).
    assert quality_fields("HI_RES_LOSSLESS", 4) == ("FLAC", None, "")
    assert quality_fields("HI_RES_LOSSLESS", 2) == ("FLAC", None, "")
    assert quality_fields("HI_RES_LOSSLESS", 1) == ("AAC", None, "")
    assert quality_fields("LOSSLESS", 4) == ("FLAC", None, "")
    assert quality_fields("DOLBY_ATMOS", 4) == ("", None, "")  # [ATMOS] só sondado no arquivo
    assert quality_fields("HIGH", 4, ["DOLBY_ATMOS"]) == ("", None, "")
    assert quality_fields("", 3)[0] == "FLAC"
    assert dolby_file_format("ec-3") == "EAC3"
    assert dolby_file_format("ac-4") == "AC4"


def test_resumo_album_separa_faixas_de_videos_por_cd():
    faixas = [Track(100 + n, f"CD1-{n}", track_number=n, volume_number=1) for n in range(1, 12)] + [
        Track(200 + n, f"CD2-{n}", track_number=n, volume_number=2) for n in range(1, 11)
    ]
    videos = [Video(900 + n, f"Clipe {n}", volume_number=2, track_number=n) for n in range(11, 15)]
    assert _resumo_conteudo_por_disco(faixas, videos, 2) == (
        "CD 01: faixas 01–11 · CD 02: faixas 01–10, vídeos 11–14"
    )
    sem_numero = [Video(999, "Clipe sem número", volume_number=2)]
    assert _resumo_conteudo_por_disco(faixas, sem_numero, 2) == (
        "CD 01: faixas 01–11 · CD 02: faixas 01–10, 1 vídeo(s) sem numeração"
    )


def test_album_usa_o_maximo_publicado_sem_fallback_artificial(tmp_path):
    sc = Scenario(tmp_path, quality="LOSSLESS")
    res = run(sc.downloader().download_album(10))
    assert res.ok
    assert effective_quality(Album(10, "Alb", artist=Artist(), audio_quality="LOSSLESS"), 4) == 4
    assert all(
        [tier for _tid, tier in sc.asked][index : index + 3] == ["HI_RES_LOSSLESS", "HI_RES", "LOSSLESS"]
        for index in range(0, len(sc.asked), 3)
    )
    assert res.folder.endswith("[FLAC 16／44.1]")  # real, com taxa


def test_album_atmos_nao_usa_nome_de_qualidade_pcm(tmp_path):
    sc = Scenario(tmp_path, tracks=1, quality="DOLBY_ATMOS")
    dl = sc.downloader()
    res = run(sc.downloader().download_album(10))
    assert res.ok
    # Catálogo Atmos, entrega estéreo sondada: etiqueta é a real
    # dos arquivos, nunca [ATMOS] prometido pelo catálogo.
    assert res.folder.endswith("[FLAC 24／96]") and "ATMOS" not in res.folder
    pasta = dl.album_folder(Album(10, "Alb", artist=Artist(name="Art"), audio_quality="DOLBY_ATMOS"))
    # Provisória do catálogo não promete Atmos: sem etiqueta até sondar.
    assert "ATMOS" not in pasta
    assert (1, "DOLBY_ATMOS") in sc.asked


def test_resumo_explicita_limite_do_catalogo_e_indice(tmp_path, capsys):
    sc = Scenario(tmp_path, quality="LOSSLESS", max_workers=1)
    run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert "RESUMO DO ÁLBUM" in out
    assert "[01/02] Song1" in out
    assert "Diagnóstico:" in out
    assert "Qualidade entregue:" in out and "16bit/44,1kHz" in out


def test_tags_sao_gravadas_no_arquivo_final_e_nao_no_temporario(tmp_path, monkeypatch):
    sc = Scenario(tmp_path, tracks=1, quality="LOSSLESS", lyrics=False)
    tagged = []

    from tidal_dl import metadata

    original = metadata.tag_file

    def fake_tag_file(path, tags, cover=None, settings=None, **_kw):
        tagged.append(path)
        return original(path, tags, cover=cover, settings=settings, **_kw)

    monkeypatch.setattr("tidal_dl.metadata.tag_file", fake_tag_file)
    res = run(sc.downloader().download_album(10))
    assert res.ok and tagged
    assert tagged[0].endswith(".flac") and not tagged[0].endswith(".part")


def test_video_de_album_tem_raiz_separada_mesmo_com_configuracao_antiga(tmp_path):
    sc = Scenario(tmp_path)
    sc.settings.video_directory = sc.settings.directory
    dl = sc.downloader()
    album = Album(10, "Alb", artist=Artist(name="Art"), release_date="2020-01-02")
    video_folder = dl.album_video_folder(album)
    assert video_folder.startswith(os.path.join(sc.settings.directory, "Videos"))
    assert os.path.commonpath((video_folder, sc.settings.directory)) == sc.settings.directory
    assert os.path.commonpath((video_folder, sc.settings.directory)) != video_folder


def test_album_completo(tmp_path):
    sc = Scenario(tmp_path)
    res = run(sc.downloader().download_album(10))
    # 2 faixas = Single (heurística única de release type, igual ao qobuz)
    assert (
        res.ok
        and res.successful == 2
        and res.folder.endswith("Single/Art - Alb (2020) [FLAC 24／96]".replace("/", os.sep))
    )
    fs = files(sc.dir)
    base = "Single/Art - Alb (2020) [FLAC 24／96]/"
    for name in (
        "01. Song1.flac",
        "02. Song2 🅴.flac",
        "cover.jpg",
        ".streamrip.json",
    ):  # padrão lrc+embutida, sem .lrc
        assert (base + name).replace("/", os.sep) in fs
    assert not any(f.startswith("~tmp_") or "~tmp_" in f for f in fs)
    audio = Path(os.path.join(res.folder, "01. Song1.flac")).read_bytes()
    assert audio[:4] == b"fLaC"  # remux Python entregou FLAC nativo
    assert res.tracks[0].bit_depth == 24 and res.tracks[0].sample_rate == 96000
    payload = sentinel.read_sentinel(res.folder)
    assert payload["source"] == "tidal" and payload["album_id"] == "10" and payload["tracks_downloaded"] == 2
    assert sentinel.validate_folder(res.folder, payload) == []
    assert db.is_downloaded(sc.db, 10, "album", 4) == res.folder


def test_segunda_execucao_pula_pelo_banco(tmp_path):
    sc = Scenario(tmp_path)
    run(sc.downloader().download_album(10))
    n = len(sc.asked)
    res2 = run(sc.downloader().download_album(10))
    assert res2.skipped and res2.ok and len(sc.asked) == n


def test_sem_banco_pula_faixas_existentes(tmp_path):
    sc = Scenario(tmp_path, no_database=True)
    run(sc.downloader().download_album(10))
    n = len(sc.asked)
    res = run(sc.downloader().download_album(10))
    assert res.ok and all(t.skipped for t in res.tracks) and len(sc.asked) == n


def test_falha_marca_incomplete_e_retoma(tmp_path):
    sc = Scenario(tmp_path, retries=1)
    sc.forbidden = {(2, q) for q in ("HI_RES_LOSSLESS", "HI_RES", "LOSSLESS", "HIGH", "LOW")}
    res = run(sc.downloader().download_album(10))
    assert not res.ok and res.successful == 1 and res.failed == 1
    assert os.path.basename(res.folder).startswith("[INCOMPLETE] ")
    # Álbum parcial GRAVA a sentinela (é o rastro do `retry`, como o
    # .report.json do qobuz), mas não entra no banco de dedup.
    assert sentinel.has_sentinel(res.folder) and db.is_downloaded(sc.db, 10, "album") is None
    payload = sentinel.read_sentinel(res.folder)
    assert payload["tracks_downloaded"] == 1
    assert [t["success"] for t in payload["tracks"]] == [True, False]
    assert "sem permissão" in payload["tracks"][1]["error"]
    assert sentinel.validate_folder(res.folder, payload)  # parcial é detectado
    assert "sem permissão" in res.tracks[1].error
    # o problema some: retoma, reaproveitando a faixa 1
    sc.forbidden.clear()
    before = [a for a in sc.asked if a[0] == 1]
    res2 = run(sc.downloader().download_album(10))
    assert res2.ok and res2.tracks[0].skipped and not res2.tracks[1].skipped
    assert not os.path.basename(res2.folder).startswith("[")
    assert [a for a in sc.asked if a[0] == 1] == before
    assert sentinel.has_sentinel(res2.folder)
    assert not [f for f in files(sc.dir) if "[INCOMPLETE]" in f or "[IN PROGRESS]" in f]


def test_cancelamento_na_prechecagem_deixa_album_visivel_para_retry(tmp_path, monkeypatch):
    from tidal_dl import progress

    sc = Scenario(tmp_path, tracks=1)
    dl = sc.downloader()
    import threading

    aguardando = threading.Event()
    liberar = threading.Event()
    existente_original = dl._existing

    def interromper_prechecagem(*args, **kwargs):
        aguardando.set()
        assert liberar.wait(timeout=5)
        return existente_original(*args, **kwargs)

    monkeypatch.setattr(dl, "_existing", interromper_prechecagem)

    async def cenario():
        task = asyncio.create_task(dl.download_album(10))
        assert await asyncio.to_thread(aguardando.wait, 5)
        task.cancel()
        liberar.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    try:
        run(cenario())
        pastas = [raiz for raiz, _dirs, nomes in os.walk(sc.dir) if ".streamrip.json" in nomes]
        assert pastas
        pasta = pastas[0]
        assert os.path.basename(pasta).startswith("[INCOMPLETE] ")
        assert sentinel.has_sentinel(pasta)
    finally:
        progress.abort_event.clear()


def test_cancelamento_durante_fechamento_deixa_album_recuperavel(tmp_path, monkeypatch):
    from tidal_dl import progress
    from tidal_dl.downloads import downloader as downloader_mod

    sc = Scenario(tmp_path, tracks=1)
    dl = sc.downloader()
    aguardando = asyncio.Event()
    rodar_concluindo_original = downloader_mod.executores.rodar_concluindo

    async def interromper_no_marcador(nome, funcao, *args, **kwargs):
        if funcao is downloader_mod.remover_missing_placeholder:
            aguardando.set()
            await asyncio.Event().wait()
        return await rodar_concluindo_original(nome, funcao, *args, **kwargs)

    monkeypatch.setattr(downloader_mod.executores, "rodar_concluindo", interromper_no_marcador)

    async def cenario():
        task = asyncio.create_task(dl.download_album(10))
        await aguardando.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    try:
        run(cenario())
        pastas = [raiz for raiz, _dirs, nomes in os.walk(sc.dir) if ".streamrip.json" in nomes]
        assert pastas
        assert os.path.basename(pastas[0]).startswith("[INCOMPLETE] ")
        assert sentinel.has_sentinel(pastas[0])
    finally:
        progress.abort_event.clear()


def test_cancelamento_durante_primeira_sentinela_espera_escrita_antes_do_rename(tmp_path, monkeypatch):
    import threading

    from tidal_dl import progress

    sc = Scenario(tmp_path, tracks=1)
    dl = sc.downloader()
    iniciou = threading.Event()
    liberar = threading.Event()
    escrever_original = sentinel.write_sentinel
    primeira = True

    def atrasar_primeira_escrita(folder, payload):
        nonlocal primeira
        if primeira:
            primeira = False
            iniciou.set()
            assert liberar.wait(timeout=5)
        escrever_original(folder, payload)

    monkeypatch.setattr(sentinel, "write_sentinel", atrasar_primeira_escrita)

    async def cenario():
        task = asyncio.create_task(dl.download_album(10))
        assert await asyncio.to_thread(iniciou.wait, 5)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        liberar.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    try:
        run(cenario())
        pastas = [raiz for raiz, _dirs, nomes in os.walk(sc.dir) if ".streamrip.json" in nomes]
        assert pastas
        assert os.path.basename(pastas[0]).startswith("[INCOMPLETE] ")
        assert sentinel.has_sentinel(pastas[0])
    finally:
        liberar.set()
        progress.abort_event.clear()


def test_sentinela_parcial_multidisco_nao_confunde_numeros_iguais(tmp_path, monkeypatch):
    from tidal_dl.downloads import downloader as downloader_mod

    sc = Scenario(tmp_path)
    dl = sc.downloader()
    pasta = tmp_path / "album"
    (pasta / "CD 01").mkdir(parents=True)
    (pasta / "CD 02").mkdir()
    primeiro = pasta / "CD 01" / "01. Primeiro.flac"
    primeiro.write_bytes(b"audio")
    (pasta / "CD 02" / "01. Segundo.flac").write_bytes(b"audio")
    payload = {
        "source": "tidal",
        "tracks": [
            {"id": "101", "number": "01", "disc": 1, "disc_total": 2, "success": False},
            {"id": "202", "number": "01", "disc": 2, "disc_total": 2, "success": False},
        ],
    }
    gravado = {}
    monkeypatch.setattr(downloader_mod.sentinel, "read_sentinel", lambda _folder: payload)
    monkeypatch.setattr(
        downloader_mod.sentinel, "write_sentinel", lambda _folder, dados: gravado.update(dados)
    )
    monkeypatch.setattr(dl, "_identidade", lambda caminho: "101" if caminho == str(primeiro) else "")
    monkeypatch.setattr(downloader_mod, "sondar_qualidade", lambda _caminho: None)

    dl._sentinela_parcial(str(pasta), downloader_mod.AgregadoQualidade())

    assert [faixa["success"] for faixa in gravado["tracks"]] == [True, False]
    assert gravado["tracks_downloaded"] == 1


def test_fallback_de_qualidade_quando_protegido(tmp_path):
    sc = Scenario(tmp_path)
    sc.protected = {(1, "HI_RES_LOSSLESS"), (1, "HI_RES")}
    res = run(sc.downloader().download_album(10))
    assert res.ok and res.tracks[0].quality == "LOSSLESS" and res.tracks[1].quality == "HI_RES_LOSSLESS"
    assert Path(res.tracks[0].path).read_bytes()[:4] == b"fLaC"
    rec = db.get_record(sc.db, 10, "album")
    assert rec["quality"] == 2  # menor tier entregue


def test_no_fallback_falha_a_faixa(tmp_path):
    sc = Scenario(tmp_path, allow_quality_fallback=False, retries=1)
    sc.protected = {(1, "HI_RES_LOSSLESS")}
    res = run(sc.downloader().download_album(10))
    assert not res.ok and not res.tracks[0].success and res.tracks[1].success
    assert [a for a in sc.asked if a[0] == 1] == [(1, "HI_RES_LOSSLESS")]


def test_retry_de_rede_recupera_segmento(tmp_path):
    sc = Scenario(tmp_path, tracks=1, retries=3)
    sc.fail_once = {"https://cdn/1/seg1.m4s"}
    res = run(sc.downloader().download_album(10))
    assert res.ok


def test_erro_fatal_aborta_e_deixa_incomplete(tmp_path):
    sc = Scenario(tmp_path, tracks=3, max_workers=1)
    sc.status401_tracks = {2}
    sc.creds.refresh_token = ""  # não há como renovar
    sc.api.creds.refresh_token = ""
    with pytest.raises(AuthenticationError):
        run(sc.downloader().download_album(10))
    folders = [d for d in os.listdir(os.path.join(sc.dir, "Single"))]
    # Parcial corrigida pela qualidade real das concluídas.
    assert folders == ["[INCOMPLETE] Art - Alb (2020) [FLAC 24／96]"]
    assert not any("~tmp_" in f for f in files(sc.dir))


def test_multi_disco_usa_subpastas_cd(tmp_path):
    sc = Scenario(tmp_path, tracks=2, volumes=2)
    res = run(sc.downloader().download_album(10))
    assert res.ok
    fs = files(res.folder)
    assert any(f.startswith("CD 01") for f in fs) and any(f.startswith("CD 02") for f in fs)
    # Subpasta diz o disco; o nome é o normal, sem duplicar (igual ao qobuz).
    normalizados = [f.replace(os.sep, "/") for f in fs]
    assert any(f.endswith("CD 01/01. Song1.flac") for f in normalizados)
    assert not any("1.01" in f or "01.01" in f for f in normalizados)


def test_faixa_avulsa_vai_para_pasta_do_album_e_dedup(tmp_path):
    sc = Scenario(tmp_path)
    dl = sc.downloader()
    res = run(dl.download_track(2))
    assert res.ok and os.path.basename(res.tracks[0].path) == "02. Song2 🅴.flac"
    assert not sentinel.has_sentinel(res.folder)  # faixa avulsa não vira álbum "completo"
    res2 = run(sc.downloader().download_track(2))
    assert res2.skipped


def test_playlist_sem_indice_e_gera_m3u8(tmp_path):
    sc = Scenario(tmp_path)
    res = run(sc.downloader().download_playlist("pl-1"))
    assert res.ok
    # Igual ao qobuz: pasta "Playlist/" singular e faixa sem índice.
    assert res.folder.endswith(os.path.join("Playlist", "Minha Lista"))
    fs = files(res.folder)
    assert "Art - Song1.flac" in fs and "Art - Song2 🅴.flac" in fs  # playlist não perde o 🅴
    assert "Minha Lista.m3u" not in fs  # só .m3u8, igual ao qobuz
    m3u = Path(os.path.join(res.folder, "Minha Lista.m3u8")).read_text(encoding="utf-8").splitlines()
    assert m3u[0] == "#EXTM3U" and len(m3u) == 5
    assert m3u[1].startswith("#EXTINF:") and m3u[2] == "Art - Song1.flac"


def test_remux_none_mantem_mp4(tmp_path):
    sc = Scenario(tmp_path, tracks=1, remux="none")
    res = run(sc.downloader().download_album(10))
    assert res.ok and res.tracks[0].path.endswith(".mp4")


def test_remux_python_falho_sem_ffmpeg_falha_a_faixa(tmp_path, monkeypatch):
    sc = Scenario(tmp_path, tracks=1, remux="python", retries=1)
    sc.backend.files["https://cdn/1/init.mp4"] = b"lixo sem moov"
    res = run(sc.downloader().download_album(10))
    assert not res.ok and "áudio" in res.tracks[0].error
    assert os.path.basename(res.folder).startswith("[INCOMPLETE]")


def test_run_limited_respeita_limite_e_ordem():
    active, peak = [0], [0]

    async def job(indice, i):
        active[0] += 1
        peak[0] = max(peak[0], active[0])
        await asyncio.sleep(0)
        active[0] -= 1
        return i

    out = run(run_limited(range(6), job, 2))
    assert out == list(range(6)) and peak[0] <= 2


def test_run_limited_adaptativo_comeca_com_no_maximo_dois_workers():
    active, peak = [0], [0]
    first_wave = asyncio.Event()
    release = asyncio.Event()

    async def job(indice, i):
        active[0] += 1
        peak[0] = max(peak[0], active[0])
        if active[0] == 2:
            first_wave.set()
        await release.wait()
        await asyncio.sleep(0.01)
        active[0] -= 1
        return TrackResult(i, str(i), success=True)

    async def scenario():
        task = asyncio.create_task(run_limited(range(8), job, 6, adaptive=True))
        await asyncio.wait_for(first_wave.wait(), timeout=1)
        await asyncio.sleep(0)
        assert active[0] == 2
        release.set()
        return await task

    out = run(scenario())
    assert [result.track_id for result in out] == list(range(8))
    assert 2 < peak[0] <= 6


@pytest.mark.parametrize(
    ("exc", "esperado"),
    [
        (RateLimitError("limite informado pelo servidor", retry_after=12), True),
        (ApiError(503, "temporariamente indisponível"), True),
        (ApiError(404, "faixa não encontrada"), False),
    ],
)
def test_adaptativo_reconhece_status_http_sem_depender_do_texto(exc, esperado):
    resultado = TrackResult(
        track_id=1,
        title="Faixa",
        error=_download_error_text(exc),
    )
    assert _falha_de_rede(resultado) is esperado


def test_run_limited_cancela_restantes_no_erro():
    done = []

    async def job(indice, i):
        if i == 0:
            raise AuthenticationError("x")
        await asyncio.sleep(0.05)
        done.append(i)

    with pytest.raises(AuthenticationError):
        run(run_limited(range(3), job, 3))
    assert done == []


# ---------------------------------------------------------------------------
# Modos (sequencial/paralelo), barras de progresso, retomada e resumo
# ---------------------------------------------------------------------------

from fakes import make_flac  # noqa: E402

from tidal_dl import progress  # noqa: E402

# FLAC mínimo válido do cenário (aceita tags, como o áudio real).
PLAIN = make_flac()


class Spy:
    """tqdm falso: registra como cada barra foi criada."""

    instances: list["Spy"] = []

    def __init__(self, **kw):
        self.kw, self.n = kw, kw.get("initial", 0)
        Spy.instances.append(self)

    def update(self, n=1):
        self.n += n

    def set_postfix_str(self, s):
        pass

    def close(self):
        pass


def spy(monkeypatch):
    Spy.instances = []
    monkeypatch.setattr(progress, "_load_tqdm", lambda: Spy)


def test_sequencial_dash_mostra_modo_barra_e_montagem(tmp_path, monkeypatch, capsys):
    spy(monkeypatch)
    sc = Scenario(tmp_path, max_workers=1)  # sequencial (padrão novo: 3)
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert res.ok
    assert "Sequencial" in out and "Paralelo" not in out
    assert "[01/02] Baixando: Song1" in out and "[01/02] └─ Concluído: Song1" in out
    assert "Montando o arquivo FLAC final" in out
    assert len(Spy.instances) == 2 and all(
        b.kw["unit"] == " seg" and b.kw["total"] == 3 for b in Spy.instances
    )
    assert "RESUMO DO ÁLBUM" in out and "2/2" in out


def test_sequencial_bts_barra_em_bytes(tmp_path, monkeypatch, capsys):
    spy(monkeypatch)
    sc = Scenario(tmp_path, quality="LOSSLESS", max_workers=1)
    sc.settings.quality = 2
    res = run(sc.downloader().download_album(10))
    assert res.ok and Path(res.tracks[0].path).read_bytes()[:4] == b"fLaC"
    kws = [b.kw for b in Spy.instances]
    assert len(kws) == 2 and all(k["unit"] == "iB" and k["total"] == len(PLAIN) for k in kws)


def test_paralelo_sem_barras_mas_com_linhas_de_progresso(tmp_path, monkeypatch, capsys):
    spy(monkeypatch)
    sc = Scenario(tmp_path, max_workers=2)
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert res.ok and "Paralelo (2 workers)" in out
    assert Spy.instances == []
    assert "[01/02] Baixando: Song1" in out and "segmentos" not in out
    assert "[02/02] └─ Concluído: Song2" in out and "├─ Arquivo" in out
    assert "Montando o arquivo FLAC final" not in out


def test_paralelo_bts_mostra_tamanho(tmp_path, capsys):
    sc = Scenario(tmp_path, quality="LOSSLESS", max_workers=2)
    sc.settings.quality = 2
    run(sc.downloader().download_album(10))
    assert "[01/02] Baixando: Song1" in capsys.readouterr().out


def test_delay_forca_sequencial_e_espera_entre_faixas(tmp_path, capsys):
    waited = []

    async def sleep(s):
        waited.append(s)

    sc = Scenario(tmp_path, max_workers=4, delay=0.5)
    res = run(sc.downloader(sleep=sleep).download_album(10))
    assert res.ok and "Sequencial (Safety Delay" in capsys.readouterr().out
    assert waited == [0.5, 0.5]


def test_delay_20_emite_pausa_p_banner_atalho(tmp_path):
    """Devin-ai #158: --delay 20 anuncia motivo/retorno ao banner."""
    from tidal_dl.auxiliares import events

    recebidos = []
    events.assinar(recebidos.append)
    waited = []

    async def sleep(s):
        waited.append(s)

    try:
        sc = Scenario(tmp_path, max_workers=1, delay=20)
        res = run(sc.downloader(sleep=sleep).download_album(10))
    finally:
        events.desassinar(recebidos.append)
    assert res.ok and waited == [20, 20]
    pausas = [e for e in recebidos if e.get("evento") == "espera_demora"]
    assert pausas and all(e["motivo"] == "pausa" and e["espera_s"] == 20.0 for e in pausas)


def test_no_progress_desliga_a_barra(tmp_path, monkeypatch):
    spy(monkeypatch)
    sc = Scenario(tmp_path, progress_bar=False)
    assert run(sc.downloader().download_album(10)).ok and Spy.instances == []


def test_faixa_avulsa_mostra_cabecalho_e_modo(tmp_path, capsys):
    sc = Scenario(tmp_path, max_workers=1)
    run(sc.downloader().download_track(1))
    out = capsys.readouterr().out
    assert "FAIXA" in out and "Sequencial" in out and "Song1" in out


def test_retomada_bts_com_range_apos_queda(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=1, quality="LOSSLESS", retries=3)
    sc.settings.quality = 2
    sc.backend.cut["https://cdn/1/plain.flac"] = 100
    res = run(sc.downloader().download_album(10))
    assert res.ok and Path(res.tracks[0].path).read_bytes()[:4] == b"fLaC"  # sem bytes duplicados
    ranges = [
        (c[4] or {}).get("Range")
        for c in sc.backend.calls
        if c[0] == "STREAM" and c[1].endswith("plain.flac")
    ]
    assert ranges == [None, "bytes=100-"]
    assert "Falha de rede. Tentativa 2/3" in capsys.readouterr().out


def test_servidor_que_ignora_range_recomeca_do_zero(tmp_path):
    sc = Scenario(tmp_path, tracks=1, quality="LOSSLESS", retries=3)
    sc.settings.quality = 2
    sc.backend.honor_range = False
    sc.backend.cut["https://cdn/1/plain.flac"] = 100
    res = run(sc.downloader().download_album(10))
    assert res.ok and Path(res.tracks[0].path).read_bytes()[:4] == b"fLaC"


def test_retomada_dash_continua_no_segmento_que_faltava(tmp_path):
    sc = Scenario(tmp_path, tracks=1, retries=3)
    sc.backend.cut["https://cdn/1/seg2.m4s"] = 3
    res = run(sc.downloader().download_album(10))
    assert res.ok and Path(res.tracks[0].path).read_bytes()[:4] == b"fLaC"

    def hits(name):
        return sum(1 for c in sc.backend.calls if c[0] == "STREAM" and c[1].endswith(name))

    assert hits("init.mp4") == 1 and hits("seg1.m4s") == 1 and hits("seg2.m4s") == 2


def test_erro_permanente_nao_repete(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=1, quality="LOSSLESS", retries=5)
    sc.settings.quality = 2
    del sc.backend.files["https://cdn/1/plain.flac"]
    res = run(sc.downloader().download_album(10))
    assert not res.ok and "HTTP 404" in res.tracks[0].error
    # Áudio tentado uma vez só (a capa também vai por STREAM agora).
    assert sum(1 for c in sc.backend.calls if c[0] == "STREAM" and c[1].endswith("plain.flac")) == 1
    assert "Falha de rede" not in capsys.readouterr().out


def test_resumo_mostra_puladas_falhas_e_fallback(tmp_path, capsys):
    sc = Scenario(tmp_path, retries=1)
    run(sc.downloader().download_album(10))  # 1ª vez: tudo baixado
    capsys.readouterr()
    sc.protected = set()
    (tmp_path / "x").mkdir()
    import shutil

    shutil.rmtree(os.path.join(sc.dir, "Single"))  # apaga tudo e refaz com fallback + falha
    sc.protected = {(1, "HI_RES_LOSSLESS")}
    sc.forbidden = {(2, q) for q in ("HI_RES_LOSSLESS", "HI_RES", "LOSSLESS", "HIGH", "LOW")}
    import tidal_dl.db as dbm

    dbm.purge(sc.db)
    run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert "RESUMO DO ÁLBUM" in out and "1/2" in out
    assert "ajuste automático de qualidade" in out
    assert "alvo" in out and "entregue" in out and "Falhas" in out


def test_abort_por_ctrl_c_limpa_temporarios(tmp_path):
    from tidal_dl.downloader import Downloader

    class Aborta(Downloader):
        async def _fetch_segment(self, url):
            data = await super()._fetch_segment(url)
            if url.endswith("seg1.m4s"):
                progress.abort_event.set()
            return data

    sc = Scenario(tmp_path, tracks=1)
    with pytest.raises(KeyboardInterrupt):
        run(Aborta(sc.api, sc.settings, db_path=sc.db).download_album(10))
    assert not any("~tmp_" in f for f in files(sc.dir))
    assert db.is_downloaded(sc.db, 10, "album") is None


def test_fallback_lrclib_quando_tidal_nao_tem_letra(tmp_path, monkeypatch):
    # A cascata do ultra-core (sessão própria) não acha nada aqui; a reserva
    # plana LRCLIB continua valendo pelo HTTP do tidal.
    from tidal_dl import lyrics as lyr

    class _SemCascata:
        def buscar(self, *args):
            return None

        def close(self):
            pass

    monkeypatch.setattr(lyr, "_criar_engine", lambda settings=None: _SemCascata())
    from fakes import jresp

    sc = Scenario(tmp_path, tracks=1)
    orig = sc.backend.handler

    def handler(method, url, params, data, headers):
        if url.endswith("/lyrics"):
            return jresp({}, 404)  # Tidal sem letra
        if url == "https://lrclib.net/api/get":
            return jresp({"plainLyrics": "letra de reforco", "syncedLyrics": ""})
        return orig(method, url, params, data, headers)

    sc.backend.handler = handler
    res = run(sc.downloader().download_album(10))
    # Plana de reforço é descartada (só-sincronizada): álbum parcial.
    assert not res.ok and res.tracks[0].restantes == ["sem letra"]
    # confere que a letra de fallback foi de fato usada nas tags do FLAC (mutagen ausente:
    # o efeito observável aqui é indireto -- então validamos via chamada registrada)
    assert any(c[1] == "https://lrclib.net/api/get" for c in sc.backend.calls)


def test_sem_fallback_lrclib_quando_desligado(tmp_path):
    from fakes import jresp

    sc = Scenario(tmp_path, tracks=1, lyrics_fallback=False)
    orig = sc.backend.handler

    def handler(method, url, params, data, headers):
        if url.endswith("/lyrics"):
            return jresp({}, 404)
        return orig(method, url, params, data, headers)

    sc.backend.handler = handler
    res = run(sc.downloader().download_album(10))
    assert not res.ok and res.tracks[0].restantes == ["sem letra"]
    assert not any(c[1] == "https://lrclib.net/api/get" for c in sc.backend.calls)


# Fallback de armazenamento por operação: monkeypatch apenas simula um
# volume externo/iCloud sem acesso; o resto do download usa os fakes existentes.
def test_destino_novo_criavel_e_usado_sem_fallback(tmp_path):
    sc = Scenario(tmp_path, tracks=1)
    novo = tmp_path / "pasta-ainda-ausente" / "musica"
    sc.settings.directory = str(novo)
    dl = sc.downloader()
    root = dl._effective_download_root(str(novo), "áudio")
    assert root == str(novo)
    assert novo.is_dir()
    assert not list(novo.glob("~tmp_destination_check_*"))


def test_api_destinos_faz_fallback_sem_alterar_raiz_configurada(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace

    from tidal_dl.downloads import downloader as downloader_module

    sc = Scenario(tmp_path, tracks=1)
    preferred = tmp_path / "icloud-offline"
    fallback = tmp_path / "local-default"
    sc.settings.directory = str(preferred)
    monkeypatch.setattr(downloader_module, "default_download_folder", lambda: str(fallback))

    def prepare(path, fallback_path, *, preferred_error=None):
        if os.path.abspath(path) == os.path.abspath(preferred):
            preferred_error = PermissionError("volume não montado")
        else:
            preferred_error = preferred_error or PermissionError("volume não montado")
        os.makedirs(fallback_path, exist_ok=True)
        return SimpleNamespace(
            path=str(fallback_path),
            fallback_used=True,
            reason=str(preferred_error),
        )

    monkeypatch.setattr(downloader_module, "prepare_download_directory", prepare)
    dl = sc.downloader()

    assert dl._effective_download_root(str(preferred), "áudio") == str(fallback)
    assert fallback.is_dir()
    assert dl.settings.directory == str(preferred)
    assert "Destino áudio: fallback" in capsys.readouterr().out


def test_audio_indisponivel_usa_default_so_na_operacao_e_guarda_artefatos(tmp_path, monkeypatch, capsys):
    from tidal_dl.downloads import downloader as downloader_module

    sc = Scenario(tmp_path, tracks=1)
    destino = tmp_path / "icloud-offline"
    fallback = tmp_path / "default-local" / "TidalDownloads"
    sc.settings.directory = str(destino)
    sc.settings.video_directory = str(tmp_path / "video-configurado")
    config_original = sc.settings.directory
    original_preflight = Downloader._preflight_download_root
    monkeypatch.setattr(downloader_module, "prepare_download_directory", None)

    def preflight(path):
        if os.path.abspath(path) == os.path.abspath(destino):
            raise PermissionError("volume externo indisponível")
        return original_preflight(path)

    monkeypatch.setattr(Downloader, "_preflight_download_root", staticmethod(preflight))
    monkeypatch.setattr(downloader_module, "default_download_folder", lambda: str(fallback))
    monkeypatch.setattr(downloader_module, "default_video_folder", lambda: str(tmp_path / "video-default"))
    dl = sc.downloader()
    result = run(dl.download_album(10))
    output = capsys.readouterr().out

    assert result.ok
    assert os.path.commonpath((result.folder, str(fallback))) == str(fallback)
    assert os.path.isfile(os.path.join(result.folder, "cover.jpg"))
    assert os.path.isfile(os.path.join(result.folder, ".streamrip.json"))
    assert os.path.isfile(os.path.join(result.folder, ".report.json"))
    assert dl.settings.directory == config_original
    assert "volume externo indisponível" in output
    assert str(fallback) in output


def test_video_indisponivel_usa_default_video_e_salva_sidecar_no_fallback(tmp_path, monkeypatch, capsys):
    from fakes import b64, jresp, make_client, make_ts
    from tidal_dl.downloader import Downloader as CompatDownloader

    from tidal_dl.api import TidalAPI
    from tidal_dl.configuracao.settings import TidalDLSettings
    from tidal_dl.downloads import downloader as downloader_module

    def handler(method, url, params, data, headers):
        if "playbackinfopostpaywall" in url:
            return jresp(
                {
                    "assetPresentation": "FULL",
                    "manifestMimeType": "application/vnd.tidal.emu",
                    "manifest": b64('{"urls": ["https://cdn/media.m3u8"]}'),
                }
            )
        if "/videos/99" in url:
            return jresp({"id": 99, "title": "Music Video", "artist": {"name": "Artist"}})
        return jresp({}, 404)

    client, backend = make_client(handler)
    from tidal_dl.api.auth import Credentials

    api = TidalAPI(client, Credentials("t", "r", 9e12, "7", "BR"))
    backend.files["https://cdn/media.m3u8"] = b"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:0\nseg0.ts\n#EXT-X-ENDLIST\n"
    backend.files["https://cdn/seg0.ts"] = make_ts()
    target = tmp_path / "icloud-video"
    fallback = tmp_path / "local-video" / "TIDAL Videos"
    settings = TidalDLSettings(video_directory=str(target))
    settings.validate()
    original_preflight = Downloader._preflight_download_root
    monkeypatch.setattr(downloader_module, "prepare_download_directory", None)

    def preflight(path):
        if os.path.abspath(path) == os.path.abspath(target):
            raise PermissionError("iCloud indisponível")
        return original_preflight(path)

    monkeypatch.setattr(Downloader, "_preflight_download_root", staticmethod(preflight))
    monkeypatch.setattr(downloader_module, "default_video_folder", lambda: str(fallback))
    dl = CompatDownloader(api, settings, db_path=str(tmp_path / "videos.db"))
    result = run(dl.download_video(99))
    output = capsys.readouterr().out
    assert result.ok
    assert os.path.commonpath((result.tracks[0].path, str(fallback))) == str(fallback)
    assert result.tracks[0].path.endswith(".mp4")
    assert settings.video_directory == str(target)
    assert "iCloud indisponível" in output and str(fallback) in output


def test_default_tambem_indisponivel_gera_erro_explicito(tmp_path, monkeypatch):
    from tidal_dl.exceptions import DownloadError

    from tidal_dl.downloads import downloader as downloader_module

    sc = Scenario(tmp_path)
    target = tmp_path / "externo"
    fallback = tmp_path / "default"
    sc.settings.directory = str(target)
    dl = sc.downloader()
    monkeypatch.setattr(downloader_module, "prepare_download_directory", None)

    def no_write(path):
        raise PermissionError(f"sem escrita: {path}")

    monkeypatch.setattr(Downloader, "_preflight_download_root", staticmethod(no_write))
    monkeypatch.setattr(downloader_module, "default_download_folder", lambda: str(fallback))
    with pytest.raises(DownloadError, match="default"):
        run(dl.download_track(1))
    assert dl.settings.directory == str(target)


def test_wrappers_de_download_isolam_settings_em_chamadas_concorrentes(tmp_path, monkeypatch):
    sc = Scenario(tmp_path, tracks=1)
    dl = sc.downloader()
    original_root = sc.settings.directory
    track_root = str(tmp_path / "fallback-track")
    playlist_root = str(tmp_path / "fallback-playlist")
    monkeypatch.setattr(dl, "_effective_download_root", lambda _root, _kind, **_kw: track_root)
    chegou = 0
    ambos = asyncio.Event()
    vistos = {}

    async def aguarda(nome):
        nonlocal chegou
        vistos[nome] = dl.settings.directory
        chegou += 1
        if chegou == 2:
            ambos.set()
        await ambos.wait()
        vistos[f"{nome}_depois"] = dl.settings.directory
        return nome

    async def fake_track(_track_id):
        return await aguarda("track")

    async def fake_playlist(*_args, **_kwargs):
        return await aguarda("playlist")

    monkeypatch.setattr(dl, "_download_track", fake_track)
    monkeypatch.setattr(dl, "_download_playlist_tracks", fake_playlist)

    async def concurrent():
        return await asyncio.gather(
            dl.download_track(1),
            dl.download_playlist_tracks("List", [], str(tmp_path / "target"), effective_root=playlist_root),
        )

    assert run(concurrent()) == ["track", "playlist"]
    assert vistos == {
        "track": track_root,
        "playlist": playlist_root,
        "track_depois": track_root,
        "playlist_depois": playlist_root,
    }
    assert dl.settings.directory == original_root


def test_duas_chamadas_concorrentes_do_mesmo_downloader_isolam_raizes(tmp_path, monkeypatch):
    sc = Scenario(tmp_path, tracks=1)
    dl = sc.downloader()
    original_root = sc.settings.directory
    roots = iter((str(tmp_path / "raiz-a"), str(tmp_path / "raiz-b")))
    monkeypatch.setattr(dl, "_effective_download_root", lambda *_a, **_kw: next(roots))
    chegou = 0
    ambas = asyncio.Event()
    vistos = []

    async def fake_download_track(_track_id):
        nonlocal chegou
        vistos.append(dl.settings.directory)
        chegou += 1
        if chegou == 2:
            ambas.set()
        await ambas.wait()
        vistos.append(dl.settings.directory)
        return dl.settings.directory

    monkeypatch.setattr(dl, "_download_track", fake_download_track)

    async def concurrent():
        return await asyncio.gather(dl.download_track(1), dl.download_track(1))

    assert run(concurrent()) == [str(tmp_path / "raiz-a"), str(tmp_path / "raiz-b")]
    assert sorted(vistos) == sorted(
        [
            str(tmp_path / "raiz-a"),
            str(tmp_path / "raiz-a"),
            str(tmp_path / "raiz-b"),
            str(tmp_path / "raiz-b"),
        ]
    )
    assert dl.settings.directory == original_root
