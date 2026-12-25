"""Warnings próprios zerados (2026-12-25): causa corrigida, não filtro.

- Prefetch letra/gênero cancelado antes de rodar não deixa coroutine
  sem await (`buscar_letra`/`_genero_vigiado` never awaited).
- SQLite fecha de verdade (`with connect` só faz commit/rollback).
- Pipe do ffmpeg fecha; alias legado (hooks/auth) sem
  DeprecationWarning e com spec consistente.
O `filterwarnings` do pyproject transforma warning próprio em erro;
exceção só externa provada (httpx/tqdm/ultra-core.pool).
"""

from __future__ import annotations

import asyncio
import gc
import sqlite3
import subprocess
import sys
import warnings
from contextlib import closing

import pytest

pytestmark = pytest.mark.unit


def test_prefetch_cancelado_antes_de_rodar_sem_coroutine_orfa():
    # Fábrica só cria a coroutine depois da vaga: cancelar a tarefa
    # antes do primeiro passo não cria coroutine nenhuma.
    from types import SimpleNamespace

    from tidal_dl.downloads.downloader import Downloader

    criadas = []

    async def busca():
        criadas.append(True)
        return "letra"

    async def cenario():
        dl = Downloader.__new__(Downloader)
        dl._sem_aux = asyncio.Semaphore(0)  # sem vaga: espera
        tarefa = asyncio.ensure_future(dl._com_aux(busca))
        await asyncio.sleep(0)
        tarefa.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tarefa
        # Sem semáforo e cancelado antes de começar: idem.
        dl._sem_aux = None
        tarefa2 = asyncio.ensure_future(dl._com_aux(busca))
        tarefa2.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tarefa2
        return SimpleNamespace()

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        asyncio.run(cenario())
        gc.collect()
    assert criadas == []  # nenhuma coroutine nasceu p/ ficar órfã


def test_sqlite_fecha_conexao(tmp_path):
    from tidal_dl.biblioteca import db

    caminho = str(tmp_path / "t.db")
    db.init_db(caminho)
    db.mark_downloaded(caminho, 10, "album", quality=4, saved_path=str(tmp_path))
    # atualizar_caminho/caminhos_baixados usam closing: sem
    # ResourceWarning de conexão aberta ao coletar.
    with warnings.catch_warnings():
        warnings.simplefilter("error", ResourceWarning)
        assert db.atualizar_caminho(caminho, 10, "album", str(tmp_path), str(tmp_path)) == 1
        assert db.caminhos_baixados(caminho, [10], "album") == {"10": str(tmp_path)}
        with closing(sqlite3.connect(caminho)) as conn, conn:
            conn.execute("SELECT 1")
        gc.collect()


def test_ffmpeg_fecha_pipes():
    from tidal_dl.auxiliares.ffmpeg import executar_sync

    with warnings.catch_warnings():
        warnings.simplefilter("error", ResourceWarning)
        resultado = executar_sync(
            [sys.executable, "-c", "import sys; sys.stdout.write('oi'); sys.stderr.write('erro')"],
            timeout=30,
            capturar_stdout=True,
        )
        gc.collect()
    assert resultado.ok and resultado.stdout == b"oi" and "erro" in resultado.stderr


def test_alias_legado_hooks_auth_sem_deprecation():
    # Subprocesso limpo: importar os nomes legados com Deprecation
    # como erro (3.15) e conferir identidade e spec consistente.
    codigo = (
        "import tidal_dl.hooks as h, tidal_dl.auth as a\n"
        "import tidal_dl.auxiliares.hooks as hc, tidal_dl.api.auth as ac\n"
        "assert h is hc and a is ac\n"
        "assert hc.__spec__.name == 'tidal_dl.auxiliares.hooks'\n"
        "assert ac.__spec__.name == 'tidal_dl.api.auth'\n"
        "assert hc.__loader__ is hc.__spec__.loader\n"
        "print('ok')\n"
    )
    resultado = subprocess.run(
        [sys.executable, "-W", "error::DeprecationWarning", "-c", codigo],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert resultado.returncode == 0, resultado.stderr
    assert resultado.stdout.strip() == "ok"
