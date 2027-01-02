"""Lote 3, parte B: hooks de comando, rescan Subsonic, --events e engine.

Espelha o qobuz-dl-ultra adaptado ao DASH/BTS do Tidal: comandos com
TIDAL_DL_* + JSON no stdin, NDJSON em arquivo/stderr, verify/check-
storage/limit-rate/segment-workers/download-parts/pipeline/adaptive.
"""

import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from scenario import Scenario
from tidal_dl.downloader import TrackResult, run_limited
from tidal_dl.exceptions import ConfigError
from tidal_dl.settings import TidalDLSettings

from tidal_dl import armazenamento, commands, events, hooks, rede
from tidal_dl.auxiliares.ffmpeg import InfoFFmpeg


def run(c):
    return asyncio.run(c)


@pytest.fixture(autouse=True)
def _limpo():
    events.reiniciar()
    rede.definir_limite(None)
    yield
    events.reiniciar()
    rede.definir_limite(None)


# ------------------------------------------------------------------- parse
def test_parse_hooks_e_engine():
    parser = commands.build_parser()
    args = parser.parse_args(
        [
            "dl",
            "x",
            "--events",
            "ev.json",
            "--on-complete",
            "echo ok",
            "--on-error",
            "echo erro",
            "--on-finish",
            "echo fim",
            "--rescan",
            "navidrome,plex",
            "--verify-download",
            "--no-check-storage",
            "--limit-rate",
            "2M",
            "--segment-workers",
            "4",
            "--download-parts",
            "2",
            "--no-pipeline",
            "--adaptive-workers",
        ]
    )
    assert args.events_file == "ev.json"
    assert args.on_complete == "echo ok" and args.on_finish == "echo fim"
    assert args.rescan == "navidrome,plex"
    assert args.verify_after_download and args.check_storage is False
    assert args.limit_rate == "2M" and args.segment_workers == 4
    assert args.download_parts == 2 and args.no_pipeline
    assert args.adaptive_workers
    args = parser.parse_args(["fila", "baixar", "--limit-rate", "500k"])
    assert args.limit_rate == "500k"


def test_comandos_de_download_disparam_hooks():
    for comando in (
        "dl",
        "sync-playlist",
        "sp",
        "import-playlist",
        "ip",
        "retry",
        "fila",
        "search",
        "lucky",
        "sync-favorites",
    ):
        assert comando in hooks.COMANDOS_DE_DOWNLOAD
    assert None in hooks.COMANDOS_DE_DOWNLOAD


def test_settings_engine_e_limit_rate_invalido(tmp_path):
    st = TidalDLSettings(directory=str(tmp_path))
    st.apply_args(
        SimpleNamespace(
            verify_after_download=True,
            check_storage=False,
            limit_rate="2M",
            segment_workers=99,
            download_parts=9,
            adaptive_workers=True,
            no_pipeline=True,
        )
    )
    assert st.verify_after_download and not st.check_storage
    assert st.limit_rate == "2M"
    assert st.segment_workers == 16 and st.download_parts == 4
    assert st.adaptive_workers and st.no_pipeline
    with pytest.raises(ConfigError):
        TidalDLSettings(directory=str(tmp_path), limit_rate="rapido").validate()


# ------------------------------------------------------------------ events
def test_events_arquivo_ndjson(tmp_path):
    destino = tmp_path / "ev.json"
    assert events.configurar(str(destino))
    events.emitir("faixa", titulo="Song")
    events.emitir("sessao_concluida", ok=True)
    events.fechar()
    linhas = [json.loads(linha) for linha in destino.read_text(encoding="utf-8").splitlines()]
    assert [linha["evento"] for linha in linhas] == ["faixa", "sessao_concluida"]
    assert linhas[0]["v"] == 1 and linhas[0]["titulo"] == "Song"


def test_events_desligado_e_stderr(capsys):
    assert not events.configurar("")
    assert not events.configurar("off")
    assert events.configurar("-")
    events.emitir("faixa", titulo="Song")
    events.fechar()
    assert '"evento":"faixa"' in capsys.readouterr().err


# ------------------------------------------------------------------- hooks
def test_variaveis_de_ambiente_tidal():
    ev = {
        "evento": "lancamento_concluido",
        "titulo": "Alb",
        "artista": "Art",
        "pasta": "/musica/Alb",
        "id": 10,
        "tipo_lancamento": "Album",
        "url": "https://tidal.com/album/10",
        "completo": True,
        "resumo": {"total": 10, "concluidas": 10, "falhas": 0, "puladas": 0},
    }
    variaveis = hooks.variaveis_de_ambiente(ev)
    assert variaveis["TIDAL_DL_TITULO"] == "Alb"
    assert variaveis["TIDAL_DL_COMPLETO"] == "1"
    assert variaveis["TIDAL_DL_FAIXAS_OK"] == "10"
    assert json.loads(variaveis["TIDAL_DL_JSON"])["id"] == 10


@pytest.mark.skipif(sys.platform == "ios", reason="a-Shell não suporta subprocesso /bin/sh")
def test_executar_comando_env_e_stdin(tmp_path):
    destino = tmp_path / "saida.txt"
    # Comando de hook é do shell do sistema (cmd.exe no Windows não tem
    # cat/printf/$VAR): o dublê é um script Python, que roda igual nos
    # dois shells e prova env TIDAL_DL_* + JSON no stdin do mesmo jeito.
    script = tmp_path / "hook.py"
    script.write_text(
        "import os, pathlib, sys\n"
        "pasta = pathlib.Path(os.environ['TIDAL_DL_PASTA'])\n"
        "(pasta / 'stdin.json').write_bytes(sys.stdin.buffer.read())\n"
        "(pasta / 'saida.txt').write_text(os.environ['TIDAL_DL_TITULO'], encoding='utf-8')\n",
        encoding="utf-8",
    )
    comando = f'"{sys.executable}" "{script}"'
    ev = {"evento": "lancamento_concluido", "titulo": "Alb", "pasta": str(tmp_path)}
    assert run(hooks.executar_comando(comando, ev, timeout=10))
    assert destino.read_text(encoding="utf-8") == "Alb"
    assert json.loads((tmp_path / "stdin.json").read_text(encoding="utf-8"))["titulo"] == "Alb"
    assert not run(hooks.executar_comando("exit 3", ev, timeout=10))


def test_rescan_subsonic_token_md5():
    chamadas = []

    class Cliente:
        async def get(self, url, params=None):
            chamadas.append((url, params))
            return SimpleNamespace(
                status_code=200,
                json=lambda: {"subsonic-response": {"status": "ok"}},
            )

    cfg = hooks.ConfigHooks(
        rescan=("subsonic",),
        subsonic_url="http://navi:4533/",
        subsonic_user="edu",
        subsonic_password="segredo",
    )
    resultados = run(hooks.reescanear(Cliente(), cfg))
    assert resultados["subsonic"][0] is True
    url, params = chamadas[0]
    assert url == "http://navi:4533/rest/startScan"
    assert params["u"] == "edu" and params["c"] == "tidal-dl-ultra"
    import hashlib

    esperado = hashlib.md5(("segredo" + params["s"]).encode(), usedforsecurity=False).hexdigest()
    assert params["t"] == esperado


def test_carregar_hooks_completo():
    args = SimpleNamespace(
        command="dl",
        events_file="ev.json",
        on_complete="a",
        on_error="b",
        on_finish="c",
        rescan="navidrome,gonic,plex",
        webhook=None,
        ntfy=None,
    )
    cfg = hooks.carregar(args, None, "tidal", {"TIDAL_DL_SUBSONIC_URL": "http://n"})
    assert cfg.eventos_arquivo == "ev.json"
    assert cfg.on_complete == "a" and cfg.on_finish == "c"
    assert cfg.rescan == ("subsonic", "plex")  # apelidos deduplicados
    assert cfg.subsonic_url == "http://n"
    assert cfg.algo_ligado()


# -------------------------------------------------------------------- rede
def test_interpretar_taxa():
    assert rede.interpretar_taxa("500k") == 500 * 1024
    assert rede.interpretar_taxa("2M") == 2 * 1024**2
    assert rede.interpretar_taxa("1.5MiB/s") == int(1.5 * 1024**2)
    assert rede.interpretar_taxa("0") is None
    assert rede.interpretar_taxa("") is None
    with pytest.raises(rede.RedeErro):
        rede.interpretar_taxa("rapido")
    with pytest.raises(rede.RedeErro):
        rede.interpretar_taxa("10")  # abaixo do mínimo


def test_limitador_reserva_em_fila():
    relogio = [100.0]
    limitador = rede.LimitadorBanda(1024, relogio=lambda: relogio[0])
    assert limitador.reservar(1024) == 0.0  # primeiro pedaço sai já
    assert limitador.reservar(1024) == pytest.approx(1.0)
    relogio[0] += 5  # pausa longa não vira crédito acumulado
    assert limitador.reservar(1024) == 0.0


def test_configurar_limite_env():
    assert rede.configurar_limite("", {"TIDAL_DL_LIMIT_RATE": "1M"}) == 1024**2
    assert rede.limite_atual() == 1024**2
    assert rede.configurar_limite("500k", {"TIDAL_DL_LIMIT_RATE": "1M"}) == 500 * 1024


# ------------------------------------------------------------ armazenamento
def test_estimativa_e_espaco(tmp_path):
    assert armazenamento.estimate_audio_bytes(0, 4) == 0
    assert armazenamento.estimate_audio_bytes(180, 1) > 180 * 320_000 // 8
    check = armazenamento.check_free_space(str(tmp_path / "novo" / "album"), 1)
    assert check.enough
    with pytest.raises(armazenamento.InsufficientStorageError):
        armazenamento.ensure_free_space(str(tmp_path), 10**18)


def test_check_storage_pula_album_sem_espaco(tmp_path, monkeypatch):
    # O Scenario desliga a checagem por padrão (não depender do disco real);
    # aqui ela é o objeto do teste, então liga explicitamente.
    sc = Scenario(tmp_path, tracks=2, check_storage=True)
    monkeypatch.setattr(
        "shutil.disk_usage",
        lambda path: SimpleNamespace(free=0, total=0, used=0),
    )
    # Duração nas faixas do cenário: sem ela a estimativa é 0 e não pula.
    original = sc.handler

    def handler(method, url, params, data, headers):
        resposta = original(method, url, params, data, headers)
        if url.endswith("/items"):
            corpo = json.loads(resposta.content)
            for item in corpo["items"]:
                item["item"]["duration"] = 300
            from tidal_dl.net import Response

            return Response(200, {}, json.dumps(corpo).encode())
        return resposta

    sc.backend.handler = handler
    res = run(sc.downloader().download_album(10))
    assert not res.ok and not res.skipped
    assert not os.path.exists(sc.dir) or os.listdir(sc.dir) == []


# ------------------------------------------------------------------ engine
def test_segment_workers_paralelo_e_resume(tmp_path):
    sc = Scenario(tmp_path, tracks=2, segment_workers=4)
    dl = sc.downloader()
    assert dl._segmentos_efetivos() == 4
    res = run(dl.download_album(10))
    assert res.ok and res.successful == 2


def test_download_parts_bts(tmp_path):
    # Qualidade LOSSLESS cai no BTS (arquivo inteiro) no cenário.
    sc = Scenario(tmp_path, tracks=1, quality="LOSSLESS", download_parts=3)
    dl = sc.downloader()
    assert dl._partes_efetivas() == 3
    res = run(dl.download_album(10))
    assert res.ok and res.successful == 1
    flacs = []
    for root, _dirs, files in os.walk(sc.dir):
        flacs += [os.path.join(root, f) for f in files if f.endswith(".flac")]
    assert len(flacs) == 1
    assert Path(flacs[0]).read_bytes()[:4] == b"fLaC"


def test_adaptive_workers_corta_e_sobe():
    async def job(indice, resultado):
        return resultado

    resultados = [
        TrackResult(1, "A", success=False, error="HTTP 503 de rede"),
        TrackResult(2, "B", success=True),
        TrackResult(3, "C", success=True),
    ]
    feitos = run(run_limited(resultados, job, 2, adaptive=True))
    assert [r.track_id for r in feitos] == [1, 2, 3]


def test_pipeline_paralelo_completa(tmp_path):
    sc = Scenario(tmp_path, tracks=4, max_workers=2)
    res = run(sc.downloader().download_album(10))
    assert res.ok and res.successful == 4
    sc2 = Scenario(tmp_path / "b", tracks=4, max_workers=2, no_pipeline=True)
    res2 = run(sc2.downloader().download_album(10))
    assert res2.ok and res2.successful == 4, (
        [(t.track_id, t.success, t.error) for t in res2.tracks],
        res2.incompletudes,
        res2.folder,
    )


def test_verify_download_sem_ffmpeg_mantem(tmp_path, monkeypatch):
    sc = Scenario(tmp_path, tracks=1, verify_after_download=True)
    monkeypatch.setattr(
        "tidal_dl.downloader.descobrir_ffmpeg",
        lambda loc="": InfoFFmpeg(motivo="ffmpeg não encontrado"),
    )
    res = run(sc.downloader().download_album(10))
    assert res.ok and res.successful == 1


def test_verify_download_corrompido_vira_corrupt(tmp_path, monkeypatch):
    sc = Scenario(tmp_path, tracks=1, verify_after_download=True)
    dl = sc.downloader()

    async def falso(caminho, label):
        return False

    monkeypatch.setattr(dl, "_verificar_audio", falso)
    res = run(dl.download_album(10))
    assert not res.ok
    achados = []
    for root, _dirs, files in os.walk(sc.dir):
        achados.extend(os.path.relpath(os.path.join(root, nome), sc.dir) for nome in files)
    assert not any(nome.endswith(".corrupt") for nome in achados)
    assert not any(nome.endswith(".flac") for nome in achados)
    assert not any(".tidal-stage-" in nome for nome in achados)
