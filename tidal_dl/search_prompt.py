"""Tela de busca do modo interativo ("NOVA PESQUISA"), idêntica ao qobuz-dl-ultra.

O campo de texto fica dentro de um retângulo arredondado:

  ╭─ 🔎 NOVA PESQUISA ───────────────────────────────╮
  │ O que você deseja ouvir?  [Ctrl + C para cancelar]│
  │ Buscando em: faixas                                │
  │  ❯ _                                               │
  ╰────────────────────────────────────────────────────╯

Se qualquer erro impedir o desenho (terminal exótico, etc.), `ask_query()`
volta sozinho ao `fallback()` (prompt simples).
"""

from __future__ import annotations

import logging
import os
import sys
from typing import Any

from tidal_dl import ui

logger = logging.getLogger(__name__)

# Defina TIDAL_DL_SIMPLE_PROMPT=1 para voltar ao prompt simples (sem caixa).
SIMPLE_PROMPT_ENV = "TIDAL_DL_SIMPLE_PROMPT"

MIN_BOX_WIDTH = 30
HORIZONTAL_MARGIN = 2

_warned = False


def _warn_once(message: str) -> None:
    global _warned
    if not _warned:
        _warned = True
        logger.warning(message)


def box_enabled(environ=None) -> bool:
    """Caixa ligada em uso real; desliga com TIDAL_DL_SIMPLE_PROMPT=1 ou em pytest."""
    env = os.environ if environ is None else environ
    if str(env.get(SIMPLE_PROMPT_ENV, "")).strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }:
        return False
    return "PYTEST_CURRENT_TEST" not in env


def box_width(columns: int) -> int:
    """Largura da caixa usando todo o espaço útil do terminal (igual ao qobuz-dl-ultra)."""
    columns = max(1, int(columns))
    usable = columns - (HORIZONTAL_MARGIN * 2)
    return max(MIN_BOX_WIDTH, usable)


def _hex_accent() -> str:
    return "#" + "".join(f"{canal:02x}" for canal in ui.padrao.accent.rgb)


def _build_application(kind_label: str, history: Any = None):
    """Monta a Application com a caixa arredondada (igual ao qobuz-dl-ultra)."""
    from prompt_toolkit.application import Application
    from prompt_toolkit.formatted_text import FormattedText
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import Layout
    from prompt_toolkit.layout.containers import HSplit, Window
    from prompt_toolkit.layout.controls import FormattedTextControl
    from prompt_toolkit.layout.dimension import Dimension
    from prompt_toolkit.styles import Style, merge_styles
    from prompt_toolkit.widgets import Frame, TextArea
    from prompt_toolkit.widgets.base import Border

    from tidal_dl.interactive_ui import tema_prompt_atual

    width = box_width(ui.raw_width())
    cor = _hex_accent()
    app_holder: dict[str, Any] = {}

    def _accept(buffer):
        app_holder["app"].exit(result=buffer.text)
        return True

    field = TextArea(
        multiline=False,
        wrap_lines=False,
        height=1,
        history=history,
        accept_handler=_accept,
        prompt=FormattedText([("class:prompt_cursor", " ❯ ")]),
        style="class:search.input",
    )

    title_line = Window(
        FormattedTextControl(
            FormattedText(
                [
                    ("class:prompt_text", " O que você deseja ouvir? "),
                    ("class:prompt_hint", "[Ctrl + C para cancelar]"),
                ]
            )
        ),
        height=1,
    )
    kind_line = Window(
        FormattedTextControl(
            FormattedText([("class:prompt_hint", f" Buscando em: {kind_label}")])
        ),
        height=1,
    )

    corners = {
        "TOP_LEFT": "╭",
        "TOP_RIGHT": "╮",
        "BOTTOM_LEFT": "╰",
        "BOTTOM_RIGHT": "╯",
    }
    original = {name: getattr(Border, name, None) for name in corners}
    try:
        for name, char in corners.items():
            if original[name] is not None:
                setattr(Border, name, char)
        frame = Frame(
            HSplit([title_line, kind_line, field]),
            title=" 🔎 NOVA PESQUISA ",
            style="class:search.frame",
        )
    finally:
        for name, saved_char in original.items():
            if saved_char is not None:
                setattr(Border, name, saved_char)

    box = HSplit(
        [frame],
        width=Dimension(preferred=width, max=width),
    )
    root = HSplit(
        [
            Window(height=Dimension.exact(0)),
            box,
        ]
    )

    bindings = KeyBindings()

    @bindings.add("c-c")
    def _cancel(event):
        event.app.exit(exception=KeyboardInterrupt)

    @bindings.add("c-d")
    def _eof(event):
        if not field.text:
            event.app.exit(exception=EOFError)

    box_style = Style.from_dict(
        {
            "search.frame": "bg:default fg:default",
            "search.input": "bg:default fg:default",
            "prompt_text": "bg:default fg:default",
            "prompt_hint": "bg:default fg:#808080",
            "prompt_cursor": f"bg:default fg:{cor} bold",
            "frame.border": f"bg:default fg:{cor} bold",
            "frame.label": f"bg:default fg:{cor} bold",
        }
    )
    app: Application[Any] = Application(
        layout=Layout(root, focused_element=field),
        key_bindings=bindings,
        style=merge_styles([tema_prompt_atual(), box_style]),
        full_screen=False,
        mouse_support=False,
        erase_when_done=False,
    )
    app_holder["app"] = app
    return app


async def ask_query(kind_label: str, fallback, history: Any = None, build_app=None):
    """Pergunta o termo de busca na caixa arredondada."""
    if build_app is None and not box_enabled():
        return await fallback()
    try:
        app = (
            build_app(kind_label)
            if build_app is not None
            else _build_application(kind_label, history=history)
        )
        sys.stdout.write("\n")
        sys.stdout.flush()
        return await app.run_async()
    except (KeyboardInterrupt, EOFError):
        raise
    except Exception as exc:
        _warn_once(
            "Caixa de busca indisponível "
            f"({type(exc).__name__}: {exc}); usando o prompt simples."
        )
        return await fallback()
