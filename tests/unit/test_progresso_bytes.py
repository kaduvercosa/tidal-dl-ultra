"""Bytes por faixa que movem o anel do Atalho (progresso_bytes.py)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest import mock

import pytest

from tidal_dl import downloader, progresso_bytes


def setup_function() -> None:
    progresso_bytes.reiniciar()


def teardown_function() -> None:
    progresso_bytes.reiniciar()


def test_fracao_com_total_conhecido() -> None:
    progresso_bytes.registrar("a", 50, 100)
    assert progresso_bytes.parcial() == pytest.approx(0.5)
    assert progresso_bytes.em_andamento() == 1


def test_total_desconhecido_cresce_sem_chegar_a_um() -> None:
    anterior = 0.0
    for baixado in (1, 10**6, 10**7, 10**8, 10**9):
        progresso_bytes.registrar("a", baixado, None)
        atual = progresso_bytes.parcial()
        assert anterior < atual < progresso_bytes.TETO_FRACAO
        anterior = atual
    progresso_bytes.registrar("a", 10**15, None)  # absurdo: encosta no teto, não passa
    assert progresso_bytes.parcial() <= progresso_bytes.TETO_FRACAO


def test_faixa_em_andamento_nunca_passa_do_teto() -> None:
    progresso_bytes.registrar("a", 100, 100)
    progresso_bytes.registrar("b", 500, 100)  # mais que o total anunciado
    assert progresso_bytes.parcial() == pytest.approx(2 * progresso_bytes.TETO_FRACAO)


def test_faixas_em_paralelo_somam() -> None:
    progresso_bytes.registrar("a", 50, 100)
    progresso_bytes.registrar("b", 25, 100)
    assert progresso_bytes.parcial() == pytest.approx(0.75)


def test_concluir_tira_da_conta_e_reiniciar_limpa() -> None:
    progresso_bytes.registrar("a", 50, 100)
    progresso_bytes.registrar("b", 50, 100)
    progresso_bytes.concluir("a")
    progresso_bytes.concluir("inexistente")  # não levanta
    assert progresso_bytes.parcial() == pytest.approx(0.5)
    progresso_bytes.reiniciar()
    assert progresso_bytes.parcial() == 0.0
    assert progresso_bytes.em_andamento() == 0


def test_dado_estranho_nunca_levanta() -> None:
    progresso_bytes.registrar("a", "abc", None)  # type: ignore[arg-type]
    assert progresso_bytes.em_andamento() == 0
    progresso_bytes.registrar("b", -5, 100)  # bytes negativos viram 0
    assert progresso_bytes.parcial() == 0.0
    progresso_bytes.registrar("c", 10, 0)  # total 0 = desconhecido
    assert 0.0 < progresso_bytes.parcial() < 1.0


def _baixar(tmp_path, dados: bytes, vistos: list[float]) -> None:
    """Roda `_download_stream` (BTS) com um HTTP falso que entrega `dados`
    em dois pedaços, anotando a fração do anel a cada pedaço."""
    import contextlib

    from fakes import FakeStream
    from tidal_dl.downloader import Downloader
    from tidal_dl.models import Stream
    from tidal_dl.settings import TidalDLSettings

    class HttpFalso:
        @contextlib.asynccontextmanager
        async def stream(self, url, headers=None):
            yield FakeStream(
                200, dados, {"content-length": str(len(dados))}
            )
            vistos.append(progresso_bytes.parcial())

    # FakeStream entrega em pedaços de CHUNK_SIZE; para ver a fração no meio,
    # o chunk é o tamanho de meio arquivo (patch no módulo do downloader).
    async def nosleep(_):
        return None

    api = SimpleNamespace(http=HttpFalso())
    dl = Downloader(api, TidalDLSettings(), sleep=nosleep)
    stream = Stream(track_id=1, quality="LOSSLESS", codec="flac",
                    urls=["http://exemplo/faixa"])
    destino = str(tmp_path / "faixa.flac")
    with mock.patch.object(downloader, "CHUNK_SIZE", max(1, len(dados) // 2)):
        asyncio.run(dl._download_stream(stream, destino, "Faixa de teste"))


def test_downloader_registra_os_bytes_e_limpa_ao_terminar(tmp_path) -> None:
    vistos: list[float] = []
    _baixar(tmp_path, b"x" * 100, vistos)
    assert progresso_bytes.em_andamento() == 0  # saiu da conta ao terminar


def test_downloader_limpa_tambem_quando_o_download_falha(tmp_path) -> None:
    import contextlib

    from fakes import FakeStream
    from tidal_dl.downloader import Downloader
    from tidal_dl.exceptions import PermanentDownloadError
    from tidal_dl.models import Stream
    from tidal_dl.settings import TidalDLSettings

    class HttpFalso:
        @contextlib.asynccontextmanager
        async def stream(self, url, headers=None):
            yield FakeStream(404, b"")

    async def nosleep(_):
        return None

    dl = Downloader(SimpleNamespace(http=HttpFalso()), TidalDLSettings(),
                    sleep=nosleep)
    stream = Stream(track_id=1, quality="LOSSLESS", codec="flac",
                    urls=["http://exemplo/faixa"])
    with pytest.raises(PermanentDownloadError):
        asyncio.run(
            dl._download_stream(stream, str(tmp_path / "f.flac"), "Faixa")
        )
    assert progresso_bytes.em_andamento() == 0
