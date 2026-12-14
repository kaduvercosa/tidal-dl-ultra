"""Terminal do tidal-dl-ultra: fachada sobre ``ultra_core.ui.terminal``.

Fase 4 do núcleo compartilhado: mensagens ``[+]/[!]/[*]/[-]``, caixas
coloridas com ``accent_color`` (``box``/``emit_box``/``header``/
``Painel``/``summary``/``summary_downloads``), árvore de downloads com
bloco atômico no paralelo (``begin_track_view``/``finish_track_view``,
índice ``01/15``), fallback ASCII sem Unicode e quebra por células são
TODOS o desenho único do ultra-core -- o mesmo do qobuz-dl-ultra. Este
módulo só traduz o que é do programa:

- o accent inicial vem do ``config.ini`` (``tidal_dl.color`` lê 1x no
  import; a CLI reconfigura com o settings carregado);
- estilo/teto de caixa vêm das envs do tidal (``TIDAL_DL_BOX`` /
  ``TIDAL_DL_BOX_WIDTH``, espelho das ``QOBUZ_DL_BOX*`` do qobuz);
- ``banner``/``section``/``kv`` (vocabulário histórico dos comandos de
  biblioteca) desenham com as caixas/rótulos accent do núcleo, para
  nenhum comando ficar com o desenho aberto antigo.

Uso continua o de sempre::

    from tidal_dl import ui
    ui.ok("Álbum baixado")          # [+] verde
    ui.header("ÁLBUM", [("Título", titulo), ("Modo", modo)])
    ui.configure(quiet=..., verbose=..., color=..., accent=settings.accent_color)
"""

from __future__ import annotations

import os
from typing import Any

from ultra_core.ui import terminal as _term
from ultra_core.ui.cor import NEGRITO, RESET
from ultra_core.ui.texto import largura_celulas, preencher, quebrar_linhas, truncar

from tidal_dl.color import ACCENT

# A instância padrão do núcleo é o terminal do programa inteiro: um lock,
# um estado (quiet/verbose/cor/unicode/largura), uma árvore por tarefa.
padrao = _term.padrao
print_lock = _term.print_lock
Painel = _term.Painel
TerminalUI = _term.TerminalUI
TqdmLoggingHandler = _term.TqdmLoggingHandler
BOX_RULE = _term.BOX_RULE
MIN_WIDTH = _term.MIN_WIDTH
MAX_WIDTH = _term.MAX_WIDTH
NARROW = _term.NARROW
MEDIUM = _term.MEDIUM
LAYOUT_NARROW = _term.LAYOUT_NARROW
LAYOUT_MEDIUM = _term.LAYOUT_MEDIUM
LAYOUT_WIDE = _term.LAYOUT_WIDE

# Accent do config.ini já no import (a CLI refina com o settings depois);
# envs de caixa do programa traduzidas para os parâmetros do núcleo.
_teto_env = os.environ.get("TIDAL_DL_BOX_WIDTH", "").strip()
_term.configure(
    accent=ACCENT,
    estilo_caixa=os.environ.get("TIDAL_DL_BOX") or None,
    teto_caixa=int(_teto_env) if _teto_env.isdigit() and int(_teto_env) > 0 else None,
)


def configure(
    quiet: bool | None = None,
    verbose: bool | None = None,
    color: bool | None = None,
    unicode: bool | None = None,
    **kwargs: Any,
) -> None:
    """Ajuste único no boot da CLI (``color`` é o nome histórico do tidal).

    Aceita também os parâmetros do núcleo: ``accent``, ``cor``,
    ``largura``, ``estilo_caixa``, ``teto_caixa``, ``saida``, ``espelho``,
    ``ui_mode``, ``layout_interativo``.
    """
    if color is not None:
        kwargs.setdefault("cor", color)
    if quiet is not None:
        kwargs["quiet"] = quiet
    if verbose is not None:
        kwargs["verbose"] = verbose
    if unicode is not None:
        kwargs["unicode"] = unicode
    _term.configure(**kwargs)


def is_quiet() -> bool:
    """True quando --quiet está ativo (barras de progresso também calam)."""
    return bool(padrao.quiet)


def is_verbose() -> bool:
    return bool(padrao.verbose)


# -- fachada do núcleo (mesmos nomes/chamadas do qobuz) ----------------------
raw_width = _term.raw_width
raw_height = _term.raw_height
width = _term.width
report_width = _term.report_width
layout = _term.layout
is_narrow = _term.is_narrow
compact_mode = _term.compact_mode
progress_ncols = _term.progress_ncols
color_enabled = _term.color_enabled
unicode_enabled = _term.unicode_enabled
c = _term.c
heavy_bar_char = _term.heavy_bar_char
light_bar_char = _term.light_bar_char
block_char = _term.block_char
tree_last = _term.tree_last
tree_mid = _term.tree_mid
emit = _term.emit
emit_always = _term.emit_always
emit_json = _term.emit_json
emit_wrapped = _term.emit_wrapped
separator = _term.separator
blank = _term.blank
step_inline = _term.step_inline
format_index = _term.format_index
index_from_meta = _term.index_from_meta
set_track_index = _term.set_track_index
reset_track_index = _term.reset_track_index
begin_track_view = _term.begin_track_view
end_track_view = _term.end_track_view
finish_track_view = _term.finish_track_view
anotar_ramo = _term.anotar_ramo
tagged_lines = _term.tagged_lines
ok = _term.ok
warn = _term.warn
error = _term.error
info = _term.info
skip = _term.skip
detail = _term.detail
debug = _term.debug
rule = _term.rule
progress = _term.progress
search = _term.search
done = _term.done
lyrics = _term.lyrics
faint = _term.faint
dim = _term.dim
tail = _term.tail
join_meta = _term.join_meta
box_style_name = _term.box_style_name
box_width = _term.box_width
box = _term.box
emit_box = _term.emit_box
header = _term.header
summary = _term.summary
summary_downloads = _term.summary_downloads
stats_text = _term.stats_text
format_elapsed = _term.format_elapsed
format_bytes = _term.format_bytes
format_speed = _term.format_speed
format_clock = _term.format_clock
elapsed_row = _term.elapsed_row
bar_gauge = _term.bar_gauge
wrapped = _term.wrapped
wrap_indented = _term.wrap_indented
labeled_lines = _term.labeled_lines
resumo_linhas = _term.resumo_linhas
install_logging = _term.install_logging


def estado_temporario(**kwargs: Any):
    """`estado_temporario` do núcleo + `espelho` (modo Atalho).

    O do ultra-core ainda não conhece `espelho`; a fachada guarda e
    restaura `padrao.espelho` em volta, como o `ui.py` do qobuz faz.
    (Fatia futura: o núcleo aprender `espelho` e isto some.)
    """
    import contextlib

    espelho = kwargs.pop("espelho", _SEM_ESPELHO)

    @contextlib.contextmanager
    def _ctx():
        anterior = padrao.espelho
        if espelho is not _SEM_ESPELHO:
            padrao.espelho = espelho
        try:
            with _term.estado_temporario(**kwargs):
                yield
        finally:
            padrao.espelho = anterior

    return _ctx()


_SEM_ESPELHO = object()


def painel(titulo: Any, cols: int | None = None) -> Painel:
    """Painel accent do núcleo (teto 72) para montar e emitir de uma vez."""
    return padrao.painel(titulo, cols=cols)


def step(message: Any, plain: bool = False) -> None:
    """Etapa ``[*]`` no accent; ``plain`` mantém a linha sem destaque."""
    if plain:
        info(message)
    else:
        _term.step(message)


def truncate(text: Any, limit: int) -> str:
    """Encurta por células (emoji/CJK não desalinham), com reticências."""
    texto = str(text)
    if largura_celulas(texto) <= limit:
        return texto
    return truncar(texto, limit)


# -- vocabulário histórico, no desenho novo ----------------------------------
def banner(title: Any, cols: int | None = None) -> None:
    """Título de comando como caixa accent fechada (antes: réguas abertas).

    O prefixo ``TIDAL-DL-ULTRA · `` sai do título da caixa -- o nome do
    programa já está no comando que a pessoa digitou; sobra o assunto.
    """
    texto = str(title)
    for prefixo in ("TIDAL-DL-ULTRA  ·  ", "TIDAL-DL-ULTRA · "):
        if texto.startswith(prefixo):
            texto = texto[len(prefixo):]
            break
    emit_box(texto, [], cols=cols)


def section(title: Any) -> None:
    """Subtítulo de bloco: accent + negrito, com régua fina embaixo."""
    texto = str(title)
    emit(f"\n  {padrao.accent.escape}{c(NEGRITO)}{texto}{c(RESET)}")
    emit(f"  {padrao.accent.escape}{light_bar_char() * max(8, largura_celulas(texto))}{c(RESET)}")


def kv(label: Any, value: Any, label_width: int = 30, narrow_stack: bool = False) -> None:
    """Par rótulo/valor com rótulo accent, medido por células.

    Tela estreita empilha (rótulo, valor quebrado embaixo); nas outras o
    valor alinha numa coluna só, como nos cabeçalhos em caixa do núcleo.
    """
    rotulo, valor = str(label), str(value)
    total = width()
    accent, reset = padrao.accent.escape, c(RESET)
    if is_narrow():
        if narrow_stack or largura_celulas(valor) > total - 4 - largura_celulas(rotulo):
            emit(f"  {accent}{rotulo}:{reset}")
            wrapped(valor, indent=4)
        else:
            emit(f"  {accent}{rotulo}:{reset} {valor}")
        return
    largura_rotulo = min(label_width, max(8, total // 2))
    espaco = total - 2 - largura_rotulo - 2
    if largura_celulas(valor) <= espaco:
        emit(f"  {accent}{preencher(rotulo, largura_rotulo)}{reset}  {valor}")
    else:
        emit(f"  {accent}{rotulo}{reset}")
        for linha in quebrar_linhas(valor, total - 4):
            emit(f"    {linha}")


__all__ = [
    "BOX_RULE",
    "LAYOUT_MEDIUM",
    "LAYOUT_NARROW",
    "LAYOUT_WIDE",
    "MAX_WIDTH",
    "MEDIUM",
    "MIN_WIDTH",
    "NARROW",
    "Painel",
    "TerminalUI",
    "TqdmLoggingHandler",
    "anotar_ramo",
    "banner",
    "bar_gauge",
    "begin_track_view",
    "blank",
    "block_char",
    "box",
    "box_style_name",
    "box_width",
    "c",
    "color_enabled",
    "compact_mode",
    "configure",
    "debug",
    "detail",
    "dim",
    "done",
    "elapsed_row",
    "emit",
    "emit_always",
    "emit_box",
    "emit_json",
    "emit_wrapped",
    "end_track_view",
    "error",
    "estado_temporario",
    "faint",
    "finish_track_view",
    "format_bytes",
    "format_clock",
    "format_elapsed",
    "format_index",
    "format_speed",
    "header",
    "heavy_bar_char",
    "index_from_meta",
    "info",
    "install_logging",
    "is_narrow",
    "is_quiet",
    "is_verbose",
    "join_meta",
    "kv",
    "labeled_lines",
    "layout",
    "light_bar_char",
    "lyrics",
    "ok",
    "padrao",
    "painel",
    "print_lock",
    "progress",
    "progress_ncols",
    "raw_height",
    "raw_width",
    "report_width",
    "reset_track_index",
    "resumo_linhas",
    "rule",
    "search",
    "section",
    "separator",
    "set_track_index",
    "skip",
    "stats_text",
    "step",
    "step_inline",
    "summary",
    "summary_downloads",
    "tagged_lines",
    "tail",
    "tree_last",
    "tree_mid",
    "truncate",
    "unicode_enabled",
    "warn",
    "width",
    "wrap_indented",
    "wrapped",
]
