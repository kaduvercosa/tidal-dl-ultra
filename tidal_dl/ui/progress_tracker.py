"""Barras de progresso e cancelamento para o tidal-dl-ultra."""

from __future__ import annotations

import os
import signal
import sys
import threading
import time
from contextlib import contextmanager
from typing import Iterator

from tidal_dl import ui

abort_event = threading.Event()


def _ncols_barra(fluxo: object = None) -> int:
    """Colunas seguras da barra, medidas no fluxo em que ela desenha.

    O tqdm escreve no stderr e a SimpleBar no stdout: medir pelo
    outro fluxo (ou pelo ``COLUMNS`` velho do shell, com stdout
    redirecionado) estoura a tela e a barra quebra/duplica a cada
    redesenho. Fd do fluxo primeiro, largura-1 com o teto do
    terminal; sem TTY no fluxo, o cálculo geral da UI.
    """
    alvo = fluxo if fluxo is not None else sys.stderr
    try:
        if alvo.isatty():  # type: ignore[attr-defined]
            colunas = os.get_terminal_size(alvo.fileno()).columns  # type: ignore[attr-defined]
            return max(min(colunas - 1, 100), 20)
    except Exception:
        pass
    return ui.progress_ncols()


BAR_FORMAT_SEQ = "{desc}: {percentage:3.0f}%|{bar}| {n_fmt}/{total_fmt} [{elapsed}<{remaining}] {postfix}"
BAR_FORMAT_UNKNOWN = "{desc}: {n_fmt}{unit} [{elapsed}] {postfix}"


def _fmt_bytes(n: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB"):
        if n < 1024 or unit == "GiB":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}GiB"


def _fmt_time(seconds: float) -> str:
    seconds = int(max(seconds, 0))
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


class SimpleBar:
    def __init__(self, total: int, desc: str, unit: str = "B", stream=None, clock=time.monotonic):
        self.total, self.desc, self.unit = int(total or 0), desc, unit
        self.n = 0
        self._stream = stream or sys.stdout
        self._clock = clock
        self._start = clock()
        self._last = 0.0
        self._postfix = ""
        self._drawn = False

    def _count(self, n: float) -> str:
        return _fmt_bytes(n) if self.unit == "B" else f"{int(n)}"

    def _line(self) -> str:
        elapsed = self._clock() - self._start
        # Nunca a última coluna nem piso acima da tela: no a-Shell
        # (iPhone estreito) linha que ocupa a largura toda quebra e
        # cada redesenho vira uma linha repetida da barra.
        columns = _ncols_barra(self._stream)
        if self.total:
            percentage = min(self.n / self.total, 1.0)
            tail = f" {self._count(self.n)}/{self._count(self.total)}"
            rate = self.n / elapsed if elapsed > 0 else 0
            eta = (self.total - self.n) / rate if rate > 0 else 0
            tail += f" [{_fmt_time(elapsed)}<{_fmt_time(eta)}]"
            if self._postfix:
                tail += f" {self._postfix}"
            head = f"{self.desc}: {percentage * 100:3.0f}%|"
            room = max(columns - len(head) - len(tail) - 1, 4)
            filled = int(room * percentage)
            body = ui.block_char() * filled + " " * (room - filled)
            line = f"{head}{body}|{tail}"
        else:
            line = f"{self.desc}: {self._count(self.n)} [{_fmt_time(elapsed)}]"
            if self._postfix:
                line += f" {self._postfix}"
        return line[:columns]

    def _draw(self) -> None:
        now = self._clock()
        if now - self._last < 0.25:
            return
        self._last = now
        self._stream.write("\r" + self._line().ljust(_ncols_barra(self._stream)))
        self._stream.flush()
        self._drawn = True

    def update(self, n: int = 1) -> None:
        self.n += n
        self._draw()

    def set_postfix_str(self, text: str) -> None:
        self._postfix = text
        self._draw()

    def close(self) -> None:
        if self._drawn:
            self._stream.write("\r" + " " * _ncols_barra(self._stream) + "\r")
            self._stream.flush()
            self._drawn = False


class NullBar:
    n = 0

    def update(self, n: int = 1) -> None:
        self.n += n

    def set_postfix_str(self, text: str) -> None:
        pass

    def close(self) -> None:
        pass


def _load_tqdm():
    try:
        from tqdm import tqdm

        return tqdm
    except Exception:
        return None


class _BarraTqdm:
    """tqdm sem ocupar a última coluna, mesmo girando o aparelho.

    ``dynamic_ncols=True`` usa a largura cheia: no a-Shell a barra
    encosta na última coluna, o terminal avança e cada redesenho
    vira uma linha nova (duplicada/saltos). Aqui ``ncols`` é o
    seguro do terminal (largura-1, fd ao vivo) recalculado antes
    de cada desenho -- rotação/split no iPad acompanha sem quebrar.
    """

    def __init__(self, barra: object) -> None:
        self._barra = barra

    @property
    def n(self) -> int:
        return int(getattr(self._barra, "n", 0) or 0)

    def _ajustar(self) -> None:
        try:
            self._barra.ncols = _ncols_barra()  # type: ignore[attr-defined]
        except Exception:
            pass

    def update(self, n: int = 1) -> None:
        self._ajustar()
        self._barra.update(n)  # type: ignore[attr-defined]

    def set_postfix_str(self, text: str, **kwargs: object) -> None:
        self._ajustar()
        self._barra.set_postfix_str(text, **kwargs)  # type: ignore[attr-defined]

    def close(self) -> None:
        self._barra.close()  # type: ignore[attr-defined]


@contextmanager
def track_bar(
    total: int, desc: str, *, unit: str = "B", enabled: bool = True, initial: int = 0, tqdm_cls=None
) -> Iterator[object]:
    # No Atalho a barra nunca escreve (nem tqdm no stderr, nem SimpleBar
    # no stdout): o progresso ao vivo é o banner `progress` e o resultado
    # devolvido é só o resumo total. Vale mesmo se `quiet` tiver sido
    # desligado por outra via (delegado no processo, estado temporário).
    if not enabled or ui.is_quiet() or ui.atalho_ativo():
        bar = NullBar()
        try:
            yield bar
        finally:
            bar.close()
        return

    tqdm_type = tqdm_cls if tqdm_cls is not None else _load_tqdm()
    if tqdm_type is not None:
        bytes_mode = unit == "B"
        kwargs = {
            "total": total or None,
            "desc": desc,
            "initial": initial,
            "leave": False,
            "ncols": _ncols_barra(),
            "dynamic_ncols": False,
            "bar_format": BAR_FORMAT_SEQ if total else BAR_FORMAT_UNKNOWN,
        }
        if bytes_mode:
            kwargs.update(unit="iB", unit_scale=True, unit_divisor=1024)
        else:
            kwargs.update(unit=f" {unit}")
        bar = _BarraTqdm(tqdm_type(**kwargs))
    else:
        bar = SimpleBar(total, desc, unit)
        if initial:
            bar.n = initial
    # Barra dona da linha: a linha viva da demora não desenha por
    # cima dela (alternavam no mesmo stderr); quem avisa a pausa
    # durante a barra é o postfix "sem dados" dela.
    from tidal_dl.auxiliares.demora import definir_barra_ativa

    definir_barra_ativa(True)
    try:
        yield bar
    finally:
        try:
            bar.close()
        finally:
            definir_barra_ativa(False)


async def cancelar_e_recolher(tarefa: object) -> None:
    """Cancela a tarefa da barra e espera ela terminar de verdade.

    Só ``cancel()`` deixava a tarefa viva após a falha (o postfix
    continuava redesenhando sobre a barra fechada; devin-ai #158).
    Com o cancelamento do chamador em curso, o ``shield`` deixa a
    recolha terminar em segundo plano sem segurar a propagação.
    """
    import asyncio

    if tarefa is None:
        return
    tarefa.cancel()  # type: ignore[attr-defined]
    await asyncio.shield(asyncio.gather(tarefa, return_exceptions=True))  # type: ignore[arg-type]


async def vigiar_sem_dados(bar: object, ultimo_byte: object) -> None:
    """Redesenha o postfix ``sem dados · Xs`` 1x/s durante a pausa.

    ``ultimo_byte`` é um callable que devolve o ``time.monotonic()``
    do último byte/segmento (desde a criação da barra: barra que
    nunca recebe byte também avisa). Sem isto o aviso só era
    calculado quando chegavam mais bytes -- nunca durante a pausa
    que ele deveria anunciar. Cancelar a tarefa encerra.
    """
    import asyncio

    from tidal_dl.auxiliares.demora import postfix_sem_dados

    atual = ""
    while True:
        await asyncio.sleep(1.0)
        postfix = postfix_sem_dados(ultimo_byte())  # type: ignore[operator]
        if postfix != atual:
            atual = postfix
            setter = getattr(bar, "set_postfix_str", None)
            if setter is not None:
                try:
                    setter(postfix, refresh=True)
                except TypeError:
                    setter(postfix)


@contextmanager
def sigint_guard() -> Iterator[None]:
    """Instala e restaura o handler de SIGINT, sinalizando o cancelamento.

    Alguns runtimes iOS/a-Shell não entregam ``signal.raise_signal`` ao
    handler Python da mesma forma que CPython desktop. O handler é instalado
    normalmente; o polling de ``abort_event`` continua sendo o mecanismo
    principal usado pelos downloads. Ao sair, o handler anterior volta
    como estava (callable, ``SIG_DFL`` ou ``SIG_IGN``) -- só se o atual
    ainda for o deste guard: troca feita dentro do bloco não é
    atropelada.
    """
    abort_event.clear()

    def handler(_signum, _frame):
        abort_event.set()
        raise KeyboardInterrupt

    original = None
    installed = False
    try:
        # O retorno do signal() é o anterior de verdade; getsignal com
        # fallback SIG_DFL apagaria um SIG_IGN anterior na restauração.
        original = signal.signal(signal.SIGINT, handler)
        installed = True
    except (ValueError, OSError, AttributeError):
        pass

    try:
        yield
    finally:
        if installed:
            from tidal_dl.compatibilidade.plataforma import restaurar_handler_sinal

            restaurar_handler_sinal(signal.SIGINT, handler, original)
