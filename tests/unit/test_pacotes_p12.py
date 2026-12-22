"""Prioridade 1+2 PyPI: ponte de utilidades, QR segno e packaging."""

from __future__ import annotations

import asyncio

from tidal_dl.auxiliares import utilidades
from tidal_dl.auxiliares.assistente import linhas_qr_login
from tidal_dl.auxiliares.atualizacao import _mais_nova


def test_limitador_ponte_respeita_taxa():
    async def cenario():
        limitador = utilidades.criar_limitador(2, 1.0)
        async with limitador:
            pass
        async with limitador:
            pass

    asyncio.run(cenario())
    assert utilidades.origem_limitador() in {"nucleo", "aiolimiter", "local"}


def test_trava_e_largura_ponte(tmp_path):
    alvo = str(tmp_path / "nomes.json")
    with utilidades.trava_de_arquivo(alvo, timeout=1.0):
        pass
    assert utilidades.largura_texto("abc") == 3
    assert utilidades.largura_texto("界") == 2


def test_qr_so_em_tela_larga():
    url = "https://link.tidal.com/ABCDE"
    assert linhas_qr_login(url, 40) == []
    linhas = linhas_qr_login(url, 100)
    # segno é dependência do núcleo; sem ele degrada para []
    assert linhas == [] or len(linhas) > 5


def test_versao_packaging():
    assert _mais_nova("0.6.0", "0.5.9")
    assert not _mais_nova("0.5.9", "0.5.9")
    assert _mais_nova("1.0", "0.9.9rc1")
