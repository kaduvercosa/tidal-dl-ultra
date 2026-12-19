"""Base visual do seletor interativo (TUI prompt_toolkit), sobre o núcleo.

Fase 4: tema (tons do ``accent_color``, qualidade em 4 degraus do accent
-- nada de dourado fixo), layout tabela/cartão/compacto, linha compacta,
painel de detalhes, ordenação e histórico de busca são os do ultra-core
(``ultra_core.ui.seletor``), os mesmos do qobuz-dl-ultra. A tela em si
(key bindings/navegação prompt_toolkit) continua local, em ``core.py``,
montando ``Style.from_dict(tema_seletor(accent))``.
"""

from __future__ import annotations

from typing import Any

from prompt_toolkit.styles import Style
from ultra_core.ui.seletor import (
    HistoricoBusca,
    degrau_qualidade,
    duracao_curta,
    fragmentos_compactos,
    layout_tabela,
    linhas_detalhe_compacto,
    ordenar_itens,
    qualidade_curta,
    render_caixa_busca,
    resolver_layout,
    tema_prompt,
    tema_seletor,
    textos_linha_compacta,
)
from ultra_core.ui.texto import alinhar

from tidal_dl import ui
from tidal_dl.ui.color import ACCENT


def tema_atual() -> Style:
    """Tema do seletor com o accent vigente (config + configure da CLI)."""
    return Style.from_dict(tema_seletor(ui.padrao.accent))


def tema_prompt_atual() -> Style:
    tema = tema_prompt(ui.padrao.accent)
    cor = "#" + "".join(f"{canal:02x}" for canal in ui.padrao.accent.rgb)
    tema.update(
        {
            "frame.border": f"fg:{cor}",
            "frame.label": f"fg:{cor} bold",
            "search_box_title": f"fg:{cor} bold",
            "search_box_info": f"fg:{cor}",
        }
    )
    return Style.from_dict(tema)


# Nomes históricos (tema montado no import com o accent do config.ini).
pt_style = Style.from_dict(tema_seletor(ACCENT))
prompt_style = Style.from_dict(tema_prompt(ACCENT))

_align_text = alinhar
_get_table_layout = layout_tabela


def qualidade_classe(qualidade: Any) -> str:
    """Classe ``quality_N`` (tom do accent) para o rótulo de qualidade.

    O degrau do núcleo lê ``24b/96kHz`` (formato do qobuz); o rótulo do
    Tidal é ``FLAC 24bit``/``AAC 320k``, então o mapeamento local só
    traduz o rótulo para o mesmo degrau -- a cor continua sendo o tom do
    accent da tabela do núcleo.
    """
    texto = str(qualidade or "")
    degrau = degrau_qualidade(texto)
    if degrau:
        return f"class:quality_{degrau}"
    if "24" in texto or "ATMOS" in texto.upper():
        return "class:quality_3"
    if "16" in texto:
        return "class:quality_2"
    if "320" in texto:
        return "class:quality_1"
    return "class:quality_0"


__all__ = [
    "HistoricoBusca",
    "_align_text",
    "_get_table_layout",
    "degrau_qualidade",
    "duracao_curta",
    "fragmentos_compactos",
    "layout_tabela",
    "linhas_detalhe_compacto",
    "ordenar_itens",
    "prompt_style",
    "pt_style",
    "qualidade_classe",
    "qualidade_curta",
    "render_caixa_busca",
    "resolver_layout",
    "tema_atual",
    "tema_prompt",
    "tema_prompt_atual",
    "tema_seletor",
    "textos_linha_compacta",
]
