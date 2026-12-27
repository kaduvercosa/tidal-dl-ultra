"""Barras de progresso e cancelamento para o tidal-dl-ultra.

Sequencial: barra tqdm em linha própria com a linha viva da
etapa logo abaixo (desenho aprovado em vídeo, referência deezer
PR #46) -- nunca o postfix que o tqdm cortava em 40 colunas.
Paralelo não tem barra: a viva agregada do vigia fica no fim,
abaixo das prontas. Invariante do cursor com a barra ativa: ele
mora na linha da barra; desenhar a viva desce, escreve as
linhas físicas (guia vertical em tela estreita) e sobe de
volta; apagar a viva desce apagando cada uma e sobe. Linha
permanente suspende (apaga viva+barra) e retoma embaixo.
"""

from __future__ import annotations

import signal
import sys
import threading
import time
from contextlib import contextmanager
from typing import Iterator

from tidal_dl import ui

abort_event = threading.Event()
BAR_FORMAT_SEQ = "{desc}: {percentage:3.0f}%|{bar}| {n_fmt}/{total_fmt} [{elapsed}<{remaining}]"
BAR_FORMAT_UNKNOWN = "{desc}: {n_fmt}{unit} [{elapsed}]"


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
        columns = max(ui.progress_ncols(), 30)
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
        self._stream.write("\r" + self._line().ljust(min(ui.progress_ncols(), 120)))
        self._stream.flush()
        self._drawn = True

    def update(self, n: int = 1) -> None:
        self.n += n
        self._draw()

    def set_postfix_str(self, text: str) -> None:
        self._postfix = text
        self._draw()

    def clear(self) -> None:
        if self._drawn:
            self._stream.write("\r" + " " * min(ui.progress_ncols(), 120) + "\r")
            self._stream.flush()
            self._drawn = False

    def refresh(self) -> None:
        self._last = 0.0
        self._draw()

    def close(self) -> None:
        self.clear()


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


class BarraSequencial:
    """Barra tqdm do sequencial em linha própria, viva embaixo.

    Nasce antes do primeiro byte (``track_bar`` a cria na largada
    do áudio) e fecha sem deixar linha (``leave=False``) antes
    da árvore. A etapa (capa/letra/áudio, provedor, tempo,
    stall) vai na viva logo abaixo, desenhada pelo vigia de
    demora via :meth:`definir_etapa` -- não no postfix cortável.
    Redesenho da barra no máximo 10x/s; o fechamento descarrega
    o total. Falha da barra nunca derruba o download.
    """

    def __init__(self, barra: object, *, stream=None, clock=time.monotonic) -> None:
        self._barra = barra
        self._stream = stream or sys.stderr
        self._clock = clock
        self._pendente = 0
        self._ultimo_desenho = 0.0
        self._viva_texto = ""
        self._viva_linhas = 0
        self._suspensa = False
        self._fechada = False
        self._postfix = ""

    @property
    def n(self) -> int:
        return int(getattr(self._barra, "n", 0) or 0) + self._pendente

    @property
    def total(self):
        return getattr(self._barra, "total", None)

    @total.setter
    def total(self, valor) -> None:
        try:
            self._barra.total = valor  # type: ignore[attr-defined]
        except Exception:
            pass

    def _escrever(self, texto: str) -> None:
        try:
            self._stream.write(texto)
            self._stream.flush()
        except Exception:
            pass

    def _apagar_viva(self) -> None:
        if self._viva_linhas <= 0:
            return
        quantidade, self._viva_linhas = self._viva_linhas, 0
        partes = []
        for _ in range(quantidade):
            partes.append("\r\n\r\033[K")
        partes.append(f"\033[{quantidade}A\r")
        self._escrever("".join(partes))

    def _desenhar_viva(self) -> None:
        if self._suspensa or self._fechada or not self._viva_texto:
            return
        from tidal_dl.auxiliares.demora import _quebrar_viva

        linhas = _quebrar_viva(self._viva_texto, ui.progress_ncols() or 80)
        if not linhas:
            return
        self._escrever("\r\n" + "\r\n".join(linhas) + f"\033[{len(linhas)}A\r")
        self._viva_linhas = len(linhas)

    def definir_etapa(self, texto: str) -> None:
        """Texto da viva abaixo da barra (etapa/provedor/tempo)."""
        if texto == self._viva_texto:
            return
        self._viva_texto = texto
        if not self._suspensa and not self._fechada:
            self._apagar_viva()
            self._desenhar_viva()

    def _descarregar(self) -> None:
        if self._pendente:
            self._apagar_viva()
            try:
                self._barra.update(self._pendente)  # type: ignore[attr-defined]
            except Exception:
                pass
            self._pendente = 0
            self._desenhar_viva()
        self._ultimo_desenho = self._clock()

    def update(self, n: int = 1) -> None:
        if self._fechada:
            return
        self._pendente += int(n or 0)
        # Bytes fluindo: a viva do áudio não inventa stall.
        try:
            from tidal_dl.auxiliares.demora import registrar_bytes_etapa

            registrar_bytes_etapa()
        except Exception:
            pass
        agora = self._clock()
        total = self.total
        if agora - self._ultimo_desenho >= 0.1 or (total and self.n >= total):
            self._descarregar()

    def set_postfix_str(self, text: str, refresh: bool = True) -> None:
        # Postfix curto de compatibilidade (tamanho no DASH); a
        # etapa/stall mora na viva abaixo, nunca aqui.
        self._postfix = text
        setter = getattr(self._barra, "set_postfix_str", None)
        if setter is not None and not self._suspensa:
            self._apagar_viva()
            try:
                setter(text, refresh=refresh)
            except TypeError:
                setter(text)
            except Exception:
                pass
            self._desenhar_viva()

    def suspender(self) -> None:
        """Apaga viva+barra p/ linha permanente sair limpa."""
        self._apagar_viva()
        self._suspensa = True
        clear = getattr(self._barra, "clear", None)
        if clear is not None:
            try:
                clear()
            except Exception:
                pass

    def retomar(self) -> None:
        """Redesenha barra+viva abaixo da linha permanente."""
        self._suspensa = False
        if self._fechada:
            return
        refresh = getattr(self._barra, "refresh", None)
        if refresh is not None:
            try:
                refresh()
            except Exception:
                pass
        self._desenhar_viva()

    def close(self) -> None:
        if self._fechada:
            return
        self._fechada = True
        self._apagar_viva()
        try:
            if self._pendente:
                self._barra.update(self._pendente)  # type: ignore[attr-defined]
                self._pendente = 0
            self._barra.close()  # type: ignore[attr-defined]
        except Exception:
            pass
        _definir_barra_ativa(None)


_BARRA_ATIVA: BarraSequencial | None = None
_TRAVA_BARRA = threading.Lock()


def _definir_barra_ativa(barra: BarraSequencial | None) -> None:
    global _BARRA_ATIVA
    with _TRAVA_BARRA:
        _BARRA_ATIVA = barra
    # O vigia desenha a viva abaixo da barra enquanto ela vive;
    # ao fechar, a etapa ainda ativa redesenha no bloco solto.
    try:
        from tidal_dl.auxiliares.demora import definir_barra_sequencial

        definir_barra_sequencial(barra)
    except Exception:
        pass


def barra_ativa() -> BarraSequencial | None:
    with _TRAVA_BARRA:
        return _BARRA_ATIVA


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
            "dynamic_ncols": True,
            # Sem postfix na barra: etapa/stall vai na viva abaixo.
            "bar_format": BAR_FORMAT_SEQ if total else BAR_FORMAT_UNKNOWN,
        }
        if bytes_mode:
            kwargs.update(unit="iB", unit_scale=True, unit_divisor=1024)
        else:
            kwargs.update(unit=f" {unit}")
        interna = tqdm_type(**kwargs)
    else:
        interna = SimpleBar(total, desc, unit, stream=sys.stderr)
        if initial:
            interna.n = initial
    barra = BarraSequencial(interna)
    _definir_barra_ativa(barra)
    # Barra desenhada já na largada, antes do primeiro byte, com
    # a viva da etapa embaixo (tick imediato do vigia).
    refresh = getattr(interna, "refresh", None)
    if refresh is not None:
        try:
            refresh()
        except Exception:
            pass
    try:
        from tidal_dl.auxiliares.demora import repor_linha_viva

        repor_linha_viva()
    except Exception:
        pass
    try:
        yield barra
    finally:
        barra.close()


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
