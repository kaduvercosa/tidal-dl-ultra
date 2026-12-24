"""Ponte de utilidades: limitador, trava de arquivo e largura de texto.

As três utilidades (``aiolimiter``, ``filelock`` e ``wcwidth``) são
Python puro e estão a caminho do núcleo compartilhado (``ultra-core``),
mas o núcleo publicado (0.9.2, dentro do pin ``>=0.9.1,<0.10``) ainda
não as traz -- e apertar o pin para uma versão que não existe no PyPI
quebraria a instalação. Enquanto isso, esta ponte usa, nesta ordem:

1. a primitiva do núcleo, quando ele a tiver
   (``ultra_core.utilidades``);
2. o pacote avulso, quando instalado (extra ``enhanced`` ou vindo como
   dependência do núcleo);
3. uma reserva local equivalente, só com a biblioteca padrão.

Assim o programa funciona igual com o núcleo publicado, sem exigir
pacote nenhum a mais, e a reserva sai sem mudar chamador quando o
núcleo publicar a fatia -- o mesmo desenho da ponte de plataforma
(``auxiliares/plataforma.py``) e da ponte de links.

Nada pesado é importado na importação deste módulo: as sondagens são
preguiçosas e cacheadas, para a fila do Atalho continuar rápida.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import os
import re
import time
import unicodedata
from collections.abc import Iterator
from types import TracebackType
from typing import Any

__all__ = [
    "LimitadorAssincrono",
    "TravaArquivo",
    "criar_limitador",
    "criar_trava",
    "largura_texto",
    "origem_limitador",
    "origem_trava",
    "origem_largura",
    "trava_de_arquivo",
]

# Sondagem cacheada: None = ainda não sondou; False = sondou e não há.
_sondado: dict[str, Any] = {}

_ESCAPES_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")


def _do_nucleo(*nomes: str) -> Any:
    """Atributo de ``ultra_core.utilidades`` quando o núcleo o traz."""
    if "nucleo" not in _sondado:
        try:
            _sondado["nucleo"] = importlib.import_module("ultra_core.utilidades")
        except Exception:
            _sondado["nucleo"] = False
    modulo = _sondado["nucleo"]
    if not modulo:
        return None
    for nome in nomes:
        atributo = getattr(modulo, nome, None)
        if atributo is not None:
            return atributo
    return None


def _pacote(nome: str) -> Any:
    """Módulo avulso instalado (aiolimiter/filelock/wcwidth), ou None."""
    if nome not in _sondado:
        try:
            _sondado[nome] = importlib.import_module(nome)
        except Exception:
            _sondado[nome] = False
    return _sondado[nome] or None


# ---------------------------------------------------------------------------
# Limitador assíncrono (aiolimiter)
# ---------------------------------------------------------------------------


class LimitadorAssincrono:
    """Reserva local do ``AsyncLimiter`` do aiolimiter (balde de fichas).

    Mesma assinatura e mesmo uso: ``LimitadorAssincrono(taxa, periodo)``
    como gerenciador de contexto assíncrono -- entrar espera uma ficha,
    as fichas voltam na taxa ``taxa/periodo`` por segundo e a rajada
    inicial é de ``taxa`` fichas, como no aiolimiter.
    """

    def __init__(self, taxa: float, periodo: float = 1.0) -> None:
        self.taxa = max(1.0, float(taxa))
        self.periodo = max(0.1, float(periodo))
        self._fichas = self.taxa
        self._ultimo = time.monotonic()
        self._trava: asyncio.Lock | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _trava_do_loop(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._trava is None or self._loop is not loop:
            self._trava = asyncio.Lock()
            self._loop = loop
        return self._trava

    async def acquire(self) -> None:
        """Espera uma ficha (equivalente a entrar no contexto)."""
        async with self._trava_do_loop():
            agora = time.monotonic()
            reposicao = (agora - self._ultimo) * (self.taxa / self.periodo)
            self._fichas = min(self.taxa, self._fichas + reposicao)
            self._ultimo = agora
            if self._fichas >= 1.0:
                self._fichas -= 1.0
                espera = 0.0
            else:
                espera = (1.0 - self._fichas) * (self.periodo / self.taxa)
                # A ficha já fica reservada: quem chega depois espera a
                # vez atrás desta, sem furar a fila.
                self._fichas = 0.0
                self._ultimo = agora + espera
        if espera > 0:
            if espera >= 4.0:
                from tidal_dl.auxiliares import events as _events

                _events.espera_demora(motivo="aguardando_vaga", espera_s=espera)
            from tidal_dl.auxiliares.demora import vigia_padrao, vigiar_async

            async with vigiar_async(
                "aguardando vaga", motivo="aguardando_vaga", espera_conhecida=espera
            ) as espera_demora:
                await vigia_padrao().dormir_async(espera, espera_demora)

    async def __aenter__(self) -> LimitadorAssincrono:
        await self.acquire()
        return self

    async def __aexit__(
        self,
        _tipo: type[BaseException] | None,
        _valor: BaseException | None,
        _rastro: TracebackType | None,
    ) -> None:
        return None


def origem_limitador() -> str:
    """De onde vem o limitador: ``nucleo``, ``aiolimiter`` ou ``local``."""
    if _do_nucleo("AsyncLimiter", "LimitadorAssincrono") is not None:
        return "nucleo"
    pacote = _pacote("aiolimiter")
    if pacote is not None and getattr(pacote, "AsyncLimiter", None) is not None:
        return "aiolimiter"
    return "local"


def criar_limitador(taxa: float, periodo: float = 1.0) -> Any:
    """Limitador assíncrono da ponte (núcleo > aiolimiter > reserva)."""
    do_nucleo = _do_nucleo("AsyncLimiter", "LimitadorAssincrono")
    if do_nucleo is not None:
        return do_nucleo(max(1.0, taxa), max(0.1, periodo))
    pacote = _pacote("aiolimiter")
    if pacote is not None and getattr(pacote, "AsyncLimiter", None) is not None:
        return pacote.AsyncLimiter(max(1.0, taxa), max(0.1, periodo))
    return LimitadorAssincrono(taxa, periodo)


# ---------------------------------------------------------------------------
# Trava de arquivo (filelock)
# ---------------------------------------------------------------------------


class TravaArquivo:
    """Reserva local do ``FileLock`` do filelock (trava entre processos).

    Uso: ``with TravaArquivo(caminho): ...``. No POSIX usa
    ``fcntl.flock`` e no Windows ``msvcrt.locking``, sempre sobre um
    arquivo ``.lock`` ao lado do alvo (o arquivo da trava fica no disco,
    como no filelock). ``timeout`` em segundos; negativo espera para
    sempre e o estouro levanta ``TimeoutError``.
    """

    def __init__(self, caminho: str, timeout: float = -1.0) -> None:
        self.caminho = caminho if caminho.endswith(".lock") else caminho + ".lock"
        self.timeout = timeout
        self._arquivo: Any = None

    def acquire(self) -> TravaArquivo:
        pasta = os.path.dirname(os.path.abspath(self.caminho))
        os.makedirs(pasta, exist_ok=True)
        arquivo = open(self.caminho, "a+b")  # noqa: SIM115 - fecha no release
        limite = None if self.timeout < 0 else time.monotonic() + self.timeout
        from tidal_dl.auxiliares.demora import vigiar

        # Sem thread nova: quem espera a trava dorme em fatias e ticka.
        with vigiar("aguardando trava", motivo="trava"):
            return self._acquire_vigiado(arquivo, limite)

    def _acquire_vigiado(self, arquivo: Any, limite: float | None) -> TravaArquivo:
        from tidal_dl.auxiliares.demora import vigia_padrao

        try:
            while True:
                try:
                    self._travar(arquivo)
                    break
                except OSError:
                    if limite is not None and time.monotonic() >= limite:
                        raise TimeoutError(f"trava de arquivo ocupada: {self.caminho}") from None
                    vigia_padrao().dormir_sync(0.05)
        except BaseException:
            arquivo.close()
            raise
        self._arquivo = arquivo
        return self

    @staticmethod
    def _travar(arquivo: Any) -> None:
        if os.name == "nt":
            msvcrt: Any = importlib.import_module("msvcrt")

            arquivo.seek(0)
            msvcrt.locking(arquivo.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(arquivo.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def release(self) -> None:
        arquivo, self._arquivo = self._arquivo, None
        if arquivo is None:
            return
        try:
            if os.name == "nt":
                msvcrt: Any = importlib.import_module("msvcrt")

                arquivo.seek(0)
                with contextlib.suppress(OSError):
                    msvcrt.locking(arquivo.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                with contextlib.suppress(OSError):
                    fcntl.flock(arquivo.fileno(), fcntl.LOCK_UN)
        finally:
            arquivo.close()

    def __enter__(self) -> TravaArquivo:
        return self.acquire()

    def __exit__(
        self,
        _tipo: type[BaseException] | None,
        _valor: BaseException | None,
        _rastro: TracebackType | None,
    ) -> None:
        self.release()


def origem_trava() -> str:
    """De onde vem a trava: ``nucleo``, ``filelock`` ou ``local``."""
    if _do_nucleo("FileLock", "TravaArquivo") is not None:
        return "nucleo"
    pacote = _pacote("filelock")
    if pacote is not None and getattr(pacote, "FileLock", None) is not None:
        return "filelock"
    return "local"


def criar_trava(caminho: str, timeout: float = -1.0) -> Any:
    """Trava de arquivo da ponte (núcleo > filelock > reserva local).

    O arquivo travado é sempre ``<caminho>.lock``, em qualquer origem:
    o ``FileLock`` do filelock abre o caminho literal que recebe (em
    versões antigas, truncando), então passar o arquivo de dados
    apagaria o conteúdo dele -- a trava mora ao lado, nunca nele.
    """
    caminho_trava = caminho if caminho.endswith(".lock") else caminho + ".lock"
    do_nucleo = _do_nucleo("FileLock", "TravaArquivo")
    if do_nucleo is not None:
        return do_nucleo(caminho_trava, timeout=timeout)
    pacote = _pacote("filelock")
    if pacote is not None and getattr(pacote, "FileLock", None) is not None:
        return pacote.FileLock(caminho_trava, timeout=timeout)
    return TravaArquivo(caminho_trava, timeout=timeout)


@contextlib.contextmanager
def trava_de_arquivo(caminho: str, timeout: float = -1.0) -> Iterator[None]:
    """``with trava_de_arquivo(caminho):`` -- forma curta de ``criar_trava``.

    Estouro de espera vira ``TimeoutError`` em qualquer origem (o
    filelock levanta a exceção própria dele, que não é ``OSError``).
    """
    try:
        with criar_trava(caminho, timeout=timeout):
            yield
    except TimeoutError:
        raise
    except Exception as exc:
        if exc.__class__.__name__ == "Timeout":
            raise TimeoutError(f"trava de arquivo ocupada: {caminho}") from exc
        raise


# ---------------------------------------------------------------------------
# Largura de texto no terminal (wcwidth)
# ---------------------------------------------------------------------------


def _largura_local(texto: str) -> int:
    """Largura em células só com a stdlib (reserva do wcwidth)."""
    total = 0
    for caractere in _ESCAPES_ANSI.sub("", texto):
        if unicodedata.combining(caractere):
            continue
        if unicodedata.category(caractere) in ("Cc", "Cf"):
            continue
        total += 2 if unicodedata.east_asian_width(caractere) in ("W", "F") else 1
    return total


def origem_largura() -> str:
    """De onde vem a largura: ``nucleo``, ``wcwidth`` ou ``local``."""
    if _do_nucleo("largura_celulas", "largura_texto", "wcswidth") is not None:
        return "nucleo"
    # O núcleo publicado já mede largura em ultra_core.ui.texto; é a
    # medida que a tela usa hoje, então ela manda antes do wcwidth
    # avulso para o desenho aprovado não mudar debaixo dos pés.
    if "texto_nucleo" not in _sondado:
        try:
            modulo = importlib.import_module("ultra_core.ui.texto")
            _sondado["texto_nucleo"] = getattr(modulo, "largura_celulas", False)
        except Exception:
            _sondado["texto_nucleo"] = False
    if _sondado["texto_nucleo"]:
        return "nucleo"
    pacote = _pacote("wcwidth")
    if pacote is not None and getattr(pacote, "wcswidth", None) is not None:
        return "wcwidth"
    return "local"


def largura_texto(texto: str) -> int:
    """Largura do texto em células do terminal (sem contar escapes ANSI)."""
    do_nucleo = _do_nucleo("largura_celulas", "largura_texto", "wcswidth")
    if do_nucleo is not None:
        return int(do_nucleo(_ESCAPES_ANSI.sub("", texto)))
    origem = origem_largura()
    if origem == "nucleo":
        return int(_sondado["texto_nucleo"](texto))
    limpo = _ESCAPES_ANSI.sub("", texto)
    if origem == "wcwidth":
        largura = int(_pacote("wcwidth").wcswidth(limpo))
        if largura >= 0:
            return largura
    return _largura_local(limpo)
