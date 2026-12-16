"""Comando ``watch``: polling stdlib + debounce, sem rede e sem watchdog.

Espelha test_watcher.py do qobuz no comportamento (agrupa por pasta,
falha isolada, pasta inexistente), trocando os eventos do watchdog por
fotos ``(mtime, tamanho)`` -- o mecanismo do a-Shell.
"""

import asyncio
import os
from types import SimpleNamespace

import pytest

from tidal_dl import watcher
from tidal_dl.commands import build_parser


def run(coro):
    return asyncio.run(coro)


def test_parser_watch_flag_e_lyrics_watch():
    assert build_parser().parse_args(["watch", "/musica"]).DIR == "/musica"
    assert build_parser().parse_args(["--watch"]).watch == "DEFAULT"
    ns = build_parser().parse_args(["lyrics", "--watch", "/musica"])
    assert ns.lyrics_watch is True and ns.DIR == "/musica"


def test_snapshot_so_audio_e_alteradas(tmp_path):
    (tmp_path / "a.flac").write_bytes(b"x")
    (tmp_path / "b.m4a").write_bytes(b"x")
    (tmp_path / "c.txt").write_bytes(b"x")
    sub = tmp_path / "album"
    sub.mkdir()
    (sub / "d.mp3").write_bytes(b"x")
    foto = watcher._snapshot(str(tmp_path))
    assert {os.path.basename(p) for p in foto} == {"a.flac", "b.m4a", "d.mp3"}
    assert watcher._pastas_alteradas(foto, foto) == set()
    (sub / "e.flac").write_bytes(b"y")
    nova = watcher._snapshot(str(tmp_path))
    assert watcher._pastas_alteradas(foto, nova) == {str(sub)}


def test_pasta_inexistente_levanta(tmp_path):
    with pytest.raises(NotADirectoryError):
        run(watcher.watch_directory(str(tmp_path / "sumiu"), max_ciclos=1))


def _relogio_falso():
    estado = {"agora": 0.0}
    return estado, lambda: estado["agora"]


def test_arquivo_novo_processa_pasta_uma_vez_apos_debounce(tmp_path):
    (tmp_path / "velha.flac").write_bytes(b"x")  # já estava: não processa
    estado, relogio = _relogio_falso()
    processadas = []
    ciclos = {"n": 0}

    async def sleep(_s):
        ciclos["n"] += 1
        estado["agora"] += 10
        if ciclos["n"] == 1:
            album = tmp_path / "album"
            album.mkdir()
            (album / "01.flac").write_bytes(b"a")
            (album / "02.flac").write_bytes(b"b")

    async def processar(pasta):
        processadas.append(pasta)

    run(
        watcher.watch_directory(
            str(tmp_path),
            processar=processar,
            debounce_seconds=15,
            poll_seconds=0,
            sleep=sleep,
            relogio=relogio,
            max_ciclos=6,
        )
    )
    assert processadas == [str(tmp_path / "album")]


def test_arquivo_crescendo_segura_o_debounce(tmp_path):
    estado, relogio = _relogio_falso()
    processadas = []
    ciclos = {"n": 0}
    alvo = tmp_path / "faixa.flac"

    async def sleep(_s):
        ciclos["n"] += 1
        estado["agora"] += 10
        if ciclos["n"] <= 3:  # cópia em andamento: tamanho muda toda hora
            with open(alvo, "ab") as handle:
                handle.write(b"x" * ciclos["n"])

    async def processar(pasta):
        processadas.append((pasta, ciclos["n"]))

    run(
        watcher.watch_directory(
            str(tmp_path),
            processar=processar,
            debounce_seconds=15,
            poll_seconds=0,
            sleep=sleep,
            relogio=relogio,
            max_ciclos=8,
        )
    )
    # Só processa depois de 15s sem mudança (ciclo 5), uma única vez.
    assert processadas == [(str(tmp_path), 5)]


def test_falha_numa_pasta_nao_impede_as_outras(tmp_path):
    estado, relogio = _relogio_falso()
    processadas = []
    ciclos = {"n": 0}

    async def sleep(_s):
        ciclos["n"] += 1
        estado["agora"] += 20
        if ciclos["n"] == 1:
            for nome in ("a", "b"):
                pasta = tmp_path / nome
                pasta.mkdir()
                (pasta / "faixa.flac").write_bytes(b"x")

    async def processar(pasta):
        processadas.append(pasta)
        if pasta.endswith("/a"):
            raise RuntimeError("letra falhou")

    run(
        watcher.watch_directory(
            str(tmp_path),
            processar=processar,
            debounce_seconds=15,
            poll_seconds=0,
            sleep=sleep,
            relogio=relogio,
            max_ciclos=4,
        )
    )
    assert processadas == [str(tmp_path / "a"), str(tmp_path / "b")]


def test_arquivo_que_chega_durante_processamento_entra_na_proxima(tmp_path):
    estado, relogio = _relogio_falso()
    processadas = []
    ciclos = {"n": 0}

    async def sleep(_s):
        ciclos["n"] += 1
        estado["agora"] += 20
        if ciclos["n"] == 1:
            (tmp_path / "01.flac").write_bytes(b"x")

    async def processar(pasta):
        processadas.append(pasta)
        if len(processadas) == 1:
            (tmp_path / "02.flac").write_bytes(b"y")  # chegou no meio

    run(
        watcher.watch_directory(
            str(tmp_path),
            processar=processar,
            debounce_seconds=15,
            poll_seconds=0,
            sleep=sleep,
            relogio=relogio,
            max_ciclos=6,
        )
    )
    assert processadas == [str(tmp_path), str(tmp_path)]


def test_cmd_watch_pasta_inexistente_e_ctrl_c(tmp_path, monkeypatch, capsys):
    rc = run(watcher.cmd_watch(SimpleNamespace(DIR=str(tmp_path / "sumiu")), directory=str(tmp_path)))
    assert rc == 1

    async def interrompe(*_a, **_kw):
        raise KeyboardInterrupt

    monkeypatch.setattr(watcher, "watch_directory", interrompe)
    rc = run(watcher.cmd_watch(SimpleNamespace(DIR=None), directory=str(tmp_path)))
    assert rc == 130  # Ctrl+C = 130 (lote 2)
    assert "interrompido" in capsys.readouterr().out
