"""Orquestração: login -> cliente -> URLs/busca -> downloader.

Espelha o papel do core.py do qobuz-dl-ultra (classe principal que a CLI
instancia), mas bem menor: o Tidal não exige raspar segredos de bundle.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import sys
from typing import Any, Optional

try:
    from prompt_toolkit import PromptSession
    from prompt_toolkit.application import Application
    from prompt_toolkit.application.current import get_app
    from prompt_toolkit.formatted_text import FormattedText
    from prompt_toolkit.history import History
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout.containers import HSplit, ScrollOffsets, Window
    from prompt_toolkit.layout.controls import FormattedTextControl
    from prompt_toolkit.layout.layout import Layout
except ImportError:  # pragma: no cover - mensagem só aparece sem a dependência instalada
    sys.exit("Erro: por favor instale o prompt_toolkit executando: pip install prompt_toolkit")

from tidal_dl import ui
from tidal_dl.api import TidalAPI
from tidal_dl.api.auth import Credentials, CredentialStore
from tidal_dl.api.models import Album, Artist, Playlist, Track
from tidal_dl.auxiliares import executores
from tidal_dl.auxiliares.marcador_explicito import sem_marcadores, titulo_exibicao_de
from tidal_dl.auxiliares.utils import get_config_paths, human_duration, parse_url
from tidal_dl.configuracao.constants import QUALITY_BY_NAME, QUALITY_LABELS, QUALITY_MAP
from tidal_dl.configuracao.settings import TidalDLSettings
from tidal_dl.downloads.downloader import Downloader
from tidal_dl.nucleo.exceptions import (
    AuthenticationError,
    NonStreamable,
    ResourceNotFoundError,
    TidalDLException,
)
from tidal_dl.rede.net import HttpClient, create_client, proxy_efetivo
from tidal_dl.ui import selecao

logger = logging.getLogger(__name__)

SEARCH_KINDS = {"album": "albums", "track": "tracks", "artist": "artists", "playlist": "playlists"}

# Busca/favoritos: a API v1 pagina de 100 em 100 (``limit``/``offset``);
# o cliente junta as páginas até o limite pedido, com teto de 500
# resultados (o ``default_limit`` padrão) para a TUI não virar uma
# lista sem fim. O ``lucky`` baixa sem seleção, então o teto dele é
# menor: 100 resultados por invocação.
PAGINA_BUSCA = 100
TETO_BUSCA = 500
TETO_LUCKY = 100

# Rótulo curto pra coluna QUALIDADE da TUI. A classe de cor (tons do
# accent, sem dourado fixo) vem de interactive_ui.qualidade_classe.
QUALITY_SHORT = {
    "LOW": "AAC ~96k",
    "HIGH": "AAC 320k",
    "LOSSLESS": "FLAC 16b",
    "HI_RES_LOSSLESS": "FLAC 24b",
    "HI_RES": "Hi-Res",
}


def _quality_label(audio_quality: str, media_metadata_tags: list[str]) -> str:
    """Mostra o melhor formato que a API anuncia para este item."""
    qualities = [audio_quality, *media_metadata_tags]
    ranks = []
    for quality in qualities:
        normalized = str(quality or "").upper()
        if normalized == "HIRES_LOSSLESS":
            normalized = "HI_RES_LOSSLESS"
        rank = QUALITY_BY_NAME.get(normalized)
        if rank is not None:
            ranks.append(rank)
    if ranks:
        quality = QUALITY_MAP[max(ranks)]
        return QUALITY_SHORT.get(quality, quality)
    return QUALITY_SHORT.get(str(audio_quality or "").upper(), str(audio_quality or "?"))


# Sentinelas de navegação da TUI (mesmas teclas do qobuz: n/m/b). O
# _tui_select devolve (sentinela, -1) e quem chamou decide o fluxo.
NAV_NEW_SEARCH = "__tidal_nav_new_search__"
NAV_HOME = "__tidal_nav_home__"
NAV_ARTIST = "__tidal_nav_artist__"
# Critérios do ciclo [o] e das teclas diretas a/y/Y (iguais nos dois).
CRITERIOS_ORDENACAO = ("relevancia", "data_desc", "titulo", "artista", "qualidade")
TECLAS_ORDENACAO = {"a": "titulo", "y": "data_desc", "Y": "data_asc"}


def proximo_criterio(atual: str) -> str:
    """Próximo critério do ciclo [o] (data_asc entra no ciclo como data_desc)."""
    if atual not in CRITERIOS_ORDENACAO:
        return CRITERIOS_ORDENACAO[0]
    return CRITERIOS_ORDENACAO[(CRITERIOS_ORDENACAO.index(atual) + 1) % len(CRITERIOS_ORDENACAO)]


# ==============================================================================
# TUI de seleção em tela cheia (prompt_toolkit) sobre a base do ultra-core:
# layout/compacto/ordenação/tema são os do núcleo (o mesmo seletor do
# qobuz-dl-ultra); a tela em si é local, como o desenho da Fase 4 prevê.
# ==============================================================================
async def _tui_select(
    title,
    options_dicts,
    is_multi=False,
    item_category="album",
    layout_preferencia="auto",
    ordenar="relevancia",
):
    """Tela de seleção em tela cheia (prompt_toolkit) sobre a base do núcleo.

    Layout tabela/cartão/compacto (``resolver_layout`` +
    ``interactive_layout``), linha compacta de 1 linha com painel de
    detalhes do item focado, ordenação (``ordenar_itens``) e qualidade em
    tons do accent são os do ultra-core -- o mesmo seletor do qobuz. A
    tela (key bindings/navegação) é local, como o núcleo prevê.

    Atalhos (os mesmos do qobuz): ↑/↓ ou j/k move; PageUp/PageDown pula
    10; g/G primeiro/último; 1-9 pula direto; ``o`` ordena em ciclo
    (relevância/data/título/artista/qualidade); ``a`` título, ``y`` data
    novo→antigo, ``Y`` data antigo→novo; ``n`` nova pesquisa e ``m`` menu
    inicial (listas de resultados); ``b`` volta ao artista (álbum/faixa);
    ``c`` alterna compacto; espaço/t (multi) marca um/todos; Enter
    confirma; Ctrl+C/Esc cancela.

    Retorna lista de ``(item, índice_original)`` (multi), a tupla única ou
    ``(NAV_*, -1)`` nas teclas de navegação; Ctrl+C/Esc propaga
    KeyboardInterrupt.
    """
    from ultra_core.ui.seletor import (
        fragmentos_compactos,
        layout_tabela,
        linhas_detalhe_compacto,
        ordenar_itens,
        resolver_layout,
        textos_linha_compacta,
    )
    from ultra_core.ui.texto import alinhar, centralizar, largura_celulas

    from tidal_dl.ui.interactive_ui import qualidade_classe, tema_atual

    # Itens ordenáveis sem perder o índice original (o retorno é por ele).
    entradas = []
    for idx, opt in enumerate(options_dicts):
        meta = dict(opt.get("meta", {})) if isinstance(opt, dict) else {}
        entradas.append({**meta, "_opt": opt, "_idx": idx})
    criterio = ordenar if ordenar in CRITERIOS_ORDENACAO else "relevancia"

    def _ordenar(crit):
        if crit == "qualidade":
            # O degrau do núcleo lê o rótulo do qobuz (24/96); o do Tidal
            # (FLAC 24bit/AAC 320k) ordena pelo mesmo degrau traduzido.
            from tidal_dl.ui.interactive_ui import qualidade_classe

            return sorted(
                entradas,
                key=lambda e: int(qualidade_classe(e.get("quality"))[-1]),
                reverse=True,
            )
        if crit == "data_asc":

            def _ano(e):
                try:
                    return int(str(e.get("year", "") or "")[:4])
                except ValueError:
                    return 0

            # Sem ano sempre no fim, como no qobuz.
            return sorted(entradas, key=lambda e: (_ano(e) == 0, _ano(e)))
        return ordenar_itens(entradas, crit)

    ordem = _ordenar(criterio)
    preferencia = layout_preferencia or "auto"
    bindings = KeyBindings()
    selected_indices: set[int] = set()  # índices ORIGINAIS marcados
    cursor_pos = 0

    def _mover(delta):
        nonlocal cursor_pos
        if ordem:
            cursor_pos = max(0, min(len(ordem) - 1, cursor_pos + delta))

    bindings.add("up")(lambda event: _mover(-1))
    bindings.add("k")(lambda event: _mover(-1))
    bindings.add("down")(lambda event: _mover(1))
    bindings.add("j")(lambda event: _mover(1))
    bindings.add("pageup")(lambda event: _mover(-10))
    bindings.add("pagedown")(lambda event: _mover(10))

    @bindings.add("g")
    def _(event):
        nonlocal cursor_pos
        cursor_pos = 0

    @bindings.add("G")
    def _(event):
        nonlocal cursor_pos
        if ordem:
            cursor_pos = len(ordem) - 1

    def _salto(n):
        def _jump(event):
            nonlocal cursor_pos
            if ordem and n - 1 < len(ordem):
                cursor_pos = n - 1

        return _jump

    for _digit in range(1, 10):
        bindings.add(str(_digit))(_salto(_digit))

    def _aplicar_criterio(novo):
        nonlocal criterio, ordem, cursor_pos
        criterio = novo
        atual = ordem[cursor_pos]["_idx"] if ordem else None
        ordem = _ordenar(criterio)
        cursor_pos = next((i for i, e in enumerate(ordem) if e["_idx"] == atual), 0)

    def _tecla_ordenacao(crit):
        def _handler(event):
            _aplicar_criterio(crit)

        return _handler

    if item_category != "filter":

        @bindings.add("o")
        def _(event):
            _aplicar_criterio(proximo_criterio(criterio))

        for _tecla, _crit in TECLAS_ORDENACAO.items():
            bindings.add(_tecla)(_tecla_ordenacao(_crit))

        @bindings.add("n")
        def _(event):
            event.app.exit(result=(NAV_NEW_SEARCH, -1))

        @bindings.add("m")
        def _(event):
            event.app.exit(result=(NAV_HOME, -1))

        @bindings.add("c")
        def _(event):
            nonlocal preferencia
            preferencia = "cartao" if preferencia == "compacto" else "compacto"

    def _ir_para_artista(event):
        # b: volta ao artista do item sob o cursor (id vai junto).
        artista_id = ordem[cursor_pos].get("artist_id") if ordem else None
        event.app.exit(result=(NAV_ARTIST, artista_id))

    if item_category in {"album", "track"}:
        bindings.add("b")(_ir_para_artista)

    if is_multi:

        @bindings.add("space")
        def _(event):
            if not ordem:
                return
            idx = ordem[cursor_pos]["_idx"]
            if idx in selected_indices:
                selected_indices.remove(idx)
            else:
                selected_indices.add(idx)
            _mover(1)

        @bindings.add("t")
        def _(event):
            if len(selected_indices) == len(entradas):
                selected_indices.clear()
            else:
                selected_indices.update(e["_idx"] for e in entradas)

    @bindings.add("enter")
    def _(event):
        if not ordem:
            return
        if is_multi:
            if not selected_indices:
                selected_indices.add(ordem[cursor_pos]["_idx"])
            event.app.exit(result=[(options_dicts[i], i) for i in sorted(selected_indices)])
        else:
            entrada = ordem[cursor_pos]
            event.app.exit(result=(entrada["_opt"], entrada["_idx"]))

    @bindings.add("c-c")
    def _(event):
        event.app.exit(exception=KeyboardInterrupt)

    @bindings.add("escape")
    def _(event):
        event.app.exit(exception=KeyboardInterrupt)

    def _colunas():
        try:
            return get_app().output.get_size().columns
        except Exception:
            return shutil.get_terminal_size((80, 24)).columns

    def _layout(columns):
        is_table, widths, headers, borders = layout_tabela(columns, is_multi, item_category)
        modo = resolver_layout(preferencia, is_table, item_category, columns)
        return modo, widths, headers, borders

    # Campos da tabela por categoria (larguras/cabeçalhos vêm do núcleo).
    _CAMPOS = {
        "album": ["title", "artist", "type", "year", "tracks_count", "quality"],
        "track": ["title", "artist", "album", "role", "year", "quality"],
        "playlist": ["name", "owner", "count", "duration"],
        "artist": ["name", "count"],
    }

    def _prefixo(hovered, checked):
        ptr = "➤" if hovered else " "
        if is_multi:
            return f" {ptr} {'*' if checked else '◇'} "
        return f" {ptr} "

    def get_header_text():
        columns = _colunas()
        modo, widths, headers, borders = _layout(columns)
        res = [("class:title", f"\n === {title} ===\n\n")]
        if modo == "tabela":
            pref = " " * (5 if is_multi else 3)
            res.append(("class:meta", pref + borders["top"] + "\n"))
            res.append(("class:meta", pref + "│ "))
            for idx, (h, w) in enumerate(zip(headers, widths, strict=False)):
                # Faixas: FUNÇÃO, ANO e QUALIDADE (3 últimas) centralizadas, igual ao qobuz.
                centro = item_category == "track" and idx >= 3
                res.append(
                    (
                        "class:table_header",
                        (centralizar if centro else alinhar)(h, w),
                    )
                )
                res.append(("class:meta", " │ " if idx < len(headers) - 1 else " │\n"))
            res.append(("class:meta", pref + borders["mid"]))
        return res

    def _linha(res, fragments, columns, fill_bg=False):
        """Uma linha truncada por células e preenchida até a largura."""
        atual = 0
        for estilo, texto in fragments:
            largura = largura_celulas(texto)
            if atual + largura > columns:
                permitido = max(0, columns - atual)
                corte, usado = "", 0
                for char in texto:
                    cw = largura_celulas(char)
                    if usado + cw > permitido:
                        break
                    corte += char
                    usado += cw
                res.append(("class:hovered" if fill_bg else estilo, corte))
                atual += usado
                break
            res.append(("class:hovered" if fill_bg else estilo, texto))
            atual += largura
        if atual < columns:
            res.append(("class:hovered" if fill_bg else "", " " * (columns - atual)))
        res.append(("", "\n"))

    view = {"top": 0, "avail": 0, "rechecks": 0}
    list_window = None

    def _linhas_terminal() -> int:
        try:
            return get_app().output.get_size().rows
        except Exception:
            return ui.raw_height()

    def _schedule_height_recheck() -> None:
        def _recheck() -> None:
            try:
                info = list_window.render_info if list_window is not None else None
                h = info.window_height if info is not None else 0
                if h > 0 and h != view["avail"]:
                    if view["rechecks"] < 3:
                        view["rechecks"] += 1
                        get_app().invalidate()
                else:
                    view["rechecks"] = 0
            except Exception:
                pass

        try:
            asyncio.get_running_loop().call_soon(_recheck)
        except RuntimeError:
            pass

    def get_list_text():
        columns = _colunas()
        modo, widths, _headers, borders = _layout(columns)
        res: list = []
        inner_w = max(10, columns - 6)

        def card_line(fragments, hovered, checked, border_st):
            vt = "┃" if checked else "│"
            linha = [(border_st, f" {vt} ")]
            for estilo, texto in fragments:
                uso = "class:hovered" if hovered else ("class:highlight" if checked else estilo)
                linha.append((uso, texto))
            # Preenche até a borda direita do cartão.
            usado = sum(largura_celulas(t) for _e, t in linha)
            if usado < inner_w + 4:
                pad_st = "class:hovered" if hovered else ("class:highlight" if checked else "")
                linha.append((pad_st, " " * (inner_w + 4 - usado)))
            linha.append((border_st, f" {vt}"))
            _linha(res, linha, columns)

        # MODO TABELA / COMPACTO: fatia os itens visíveis pela altura da
        # janela (igual ao qobuz-dl-ultra). Sem isso, o Window rola no meio
        # de uma divisória ├─┼─┤ (criando linha vazia sob o cabeçalho) e
        # empurra a borda inferior └─┴─┘ para fora da tela.
        if modo in ("tabela", "compacto") and ordem:
            info = list_window.render_info if list_window is not None else None
            fixed_rows = (6 + (4 if is_multi else 2)) if modo == "tabela" else 10
            avail = (
                info.window_height
                if info is not None and info.window_height > 0
                else max(4, _linhas_terminal() - fixed_rows)
            )
            view["avail"] = avail
            _schedule_height_recheck()
            k = max(1, avail // (1 if modo == "compacto" else 2))
            margin = 1 if k >= 3 else 0
            top = view["top"]
            if cursor_pos < top + margin:
                top = cursor_pos - margin
            elif cursor_pos > top + k - 1 - margin:
                top = cursor_pos - k + 1 + margin
            top = max(0, min(top, max(0, len(ordem) - k)))
            view["top"] = top
            visible = range(top, min(len(ordem), top + k))
            if list_window is not None:
                list_window.vertical_scroll = 0
        else:
            visible = range(len(ordem))

        ultima_visivel = visible[-1] if visible else -1
        for pos in visible:
            entrada = ordem[pos]
            opt = entrada["_opt"]
            hovered = pos == cursor_pos
            checked = entrada["_idx"] in selected_indices
            if hovered:
                res.append(("[SetCursorPosition]", ""))
            prefix = _prefixo(hovered, checked)
            row_st = "class:hovered" if hovered else ("class:highlight" if checked else "")
            tit_st = "class:hovered" if hovered else ("class:highlight" if checked else "class:item_title")
            border_st = "class:hovered" if hovered else ("class:highlight" if checked else "class:meta")
            if isinstance(opt, str) or item_category == "filter":
                texto = opt if isinstance(opt, str) else str(entrada.get("title", ""))
                if modo == "cartao":
                    canto = "┏" if checked else "╭"
                    hz = "━" if checked else "─"
                    res.append((border_st, f" {canto}{hz * (inner_w + 2)}{'┓' if checked else '╮'}\n"))
                    card_line([(tit_st, f"{prefix}{texto}")], hovered, checked, border_st)
                    res.append(
                        (
                            border_st,
                            f" {'┗' if checked else '╰'}{hz * (inner_w + 2)}{'┛' if checked else '╯'}\n",
                        )
                    )
                else:
                    _linha(res, [(row_st, f"{prefix}{texto}")], columns, fill_bg=hovered)
                continue

            meta = {k: v for k, v in entrada.items() if not k.startswith("_")}
            ql = str(meta.get("quality", ""))
            ql_st = "class:hovered" if hovered else ("class:highlight" if checked else qualidade_classe(ql))
            if modo == "compacto":
                principal, secundario, ano, qualidade = textos_linha_compacta(meta, item_category, columns)
                frags = []
                for tipo, texto in fragmentos_compactos(
                    prefix, principal, secundario, ano, qualidade, columns
                ):
                    estilo = {
                        "prefix": row_st,
                        "title": tit_st,
                        "sub": "class:meta",
                        "fill": "",
                        "year": "class:meta",
                        "quality": ql_st,
                    }[tipo]
                    frags.append((estilo, texto))
                _linha(res, frags, columns, fill_bg=hovered)
            elif modo == "tabela":
                campos = _CAMPOS.get(item_category, [])
                celulas = []
                for idx, (campo, largura) in enumerate(zip(campos, widths, strict=False)):
                    valor = meta.get(campo, "")
                    if campo == "role" and not valor:
                        valor = meta.get("type", "—")
                    if campo == "count" and item_category == "artist" and valor != "":
                        valor = f"{valor} lançamentos"
                    centro = item_category == "track" and idx >= 3
                    celulas.append(
                        (
                            campo,
                            (centralizar if centro else alinhar)(valor, largura),
                        )
                    )
                linha = [(row_st, prefix), (row_st, "│ ")]
                for idx, (campo, texto) in enumerate(celulas):
                    estilo = ql_st if campo == "quality" else (tit_st if idx == 0 else row_st)
                    linha.append((estilo, texto))
                    linha.append((row_st, " │ " if idx < len(celulas) - 1 else " │"))
                _linha(res, linha, columns, fill_bg=False)
                if pos < ultima_visivel:
                    _linha(
                        res,
                        [("class:meta", " " * len(prefix) + borders["mid"])],
                        columns,
                    )
            else:  # cartão
                canto = "┏" if checked else "╭"
                hz = "━" if checked else "─"
                res.append((border_st, f" {canto}{hz * (inner_w + 2)}{'┓' if checked else '╮'}\n"))
                principal, secundario, ano, _qual = textos_linha_compacta(meta, item_category, columns)
                titulo_linha = [(tit_st, f"{prefix}{principal}")]
                if ql:
                    ql_str = f"[{ql}]"
                    pad = inner_w - largura_celulas(titulo_linha[0][1]) - largura_celulas(ql_str)
                    if pad > 0:
                        titulo_linha.append(("", " " * pad))
                        titulo_linha.append((ql_st, ql_str))
                card_line(titulo_linha, hovered, checked, border_st)
                if hovered:
                    for _estilo, texto in linhas_detalhe_compacto(meta, item_category, columns)[1:]:
                        # Uma linha por detalhe, como o cartão do qobuz:
                        # a linha juntada com " · " se separa de volta.
                        for parte in texto.strip().split(" · "):
                            if parte.strip():
                                card_line([(row_st, f"   {parte.strip()}")], hovered, checked, border_st)
                elif secundario or ano:
                    detalhe = " · ".join(p for p in (secundario, ano) if p)
                    card_line([(row_st, f"   {detalhe}")], hovered, checked, border_st)
                res.append(
                    (border_st, f" {'┗' if checked else '╰'}{hz * (inner_w + 2)}{'┛' if checked else '╯'}\n")
                )

        if res and res[-1][1].endswith("\n"):
            res[-1] = (res[-1][0], res[-1][1][:-1])
        if modo == "tabela" and ordem:
            pref = " " * (5 if is_multi else 3)
            res.append(("class:meta", "\n" + pref + borders["bot"]))
        return res

    def get_detail_text():
        """Painel de detalhes do item focado (só no compacto)."""
        columns = _colunas()
        modo, _w, _h, _b = _layout(columns)
        if modo != "compacto" or not ordem:
            return []
        entrada = ordem[cursor_pos]
        meta = {k: v for k, v in entrada.items() if not k.startswith("_")}
        res = [("class:meta", " " + "─" * max(8, columns - 2) + "\n")]
        for estilo, texto in linhas_detalhe_compacto(meta, item_category, columns):
            res.append((estilo, texto + "\n"))
        return res

    def get_footer_text():
        columns = _colunas()
        from ultra_core.ui.texto import truncar

        res = []
        if ordem:
            res.append(
                (
                    "class:meta",
                    f" Item {cursor_pos + 1} de {len(ordem)}\n",
                )
            )
        if is_multi:
            res.append(("class:checkbox", f" * Selecionados: {len(selected_indices)}\n"))
            res.append(
                (
                    "class:footer",
                    truncar(
                        " ↑↓/j/k mover | PgUp/PgDn saltar | Enter confirmar | Esc cancelar",
                        max(8, columns - 1),
                    )
                    + "\n",
                )
            )
            atalhos = [
                " Espaço marcar",
                " t todos",
                " 1-9 pular",
                " g/G início/fim",
                " o ordenar",
                " a título",
                " y/Y data",
                " c layout",
            ]
            if item_category != "filter":
                atalhos.extend([" n nova busca", " m menu"])
            if item_category in {"album", "track"}:
                atalhos.append(" b artista")
            msg = " |".join(atalhos)
        elif item_category == "filter":
            res.append(
                (
                    "class:footer",
                    truncar(
                        " ↑↓/j/k mover | Enter selecionar | Esc voltar",
                        max(8, columns - 1),
                    )
                    + "\n",
                )
            )
            msg = " 1-9 pular | g/G início/fim"
        else:
            msg = " ↑↓/j/k mover | Enter escolher | n nova busca | m menu | Esc cancelar"

        res.append(("class:footer", truncar(msg, max(8, columns - 1)) + "\n"))
        return res

    list_window = Window(
        content=FormattedTextControl(text=get_list_text, focusable=True),
        scroll_offsets=ScrollOffsets(top=2, bottom=8),
        wrap_lines=False,
    )
    layout = Layout(
        HSplit(
            [
                Window(content=FormattedTextControl(text=get_header_text), dont_extend_height=True),
                list_window,
                Window(content=FormattedTextControl(text=get_detail_text), dont_extend_height=True),
                Window(content=FormattedTextControl(text=get_footer_text), dont_extend_height=True),
            ]
        )
    )
    app: Application[Any] = Application(
        layout=layout,
        key_bindings=bindings,
        full_screen=True,
        style=tema_atual(),
        mouse_support=True,
    )
    res = await app.run_async()
    if isinstance(res, Exception):
        raise res
    return res


class TidalDL:
    def __init__(
        self,
        settings: TidalDLSettings,
        *,
        paths: Optional[dict] = None,
        http: Optional[HttpClient] = None,
    ):
        self.settings = settings
        self.paths = paths or get_config_paths()
        self.store = CredentialStore(self.paths["credentials_file"], use_keyring=not settings.disable_keyring)
        self._http = http
        self.api: Optional[TidalAPI] = None
        self.downloader: Optional[Downloader] = None
        # Fila sem nada a fazer: o finally da CLI não limpa temporários
        # de outro download (a CLI liga; nasce desligado aqui).
        self._fila_sem_mexer = False

    @property
    def downloads_db(self) -> Optional[str]:
        return None if self.settings.no_database else self.paths["tidal_db"]

    # -- ciclo de vida -----------------------------------------------------

    def _persist(self, creds: Credentials) -> None:
        try:
            self.store.save(creds)
        except OSError as exc:
            ui.warn(f"não foi possível salvar o token renovado: {exc}")

    async def initialize(self) -> "TidalDL":
        creds = self.store.load()
        if creds is None:
            raise AuthenticationError("Você não está logado. Rode: tidal-dl login")
        if self._http is None:
            self._http = create_client(
                requests_per_minute=self.settings.requests_per_minute,
                retries=self.settings.retries,
                proxy=proxy_efetivo(self.settings),
                max_workers=self.settings.max_workers,
            )
        self.api = TidalAPI(self._http, creds, on_refresh=self._persist)
        await self.api.ensure_token()
        self.downloader = Downloader(self.api, self.settings, db_path=self.downloads_db)
        return self

    async def aclose(self) -> None:
        # Motor de letras fecha antes do HTTP que ele usa.
        if self.downloader is not None:
            self.downloader.fechar()
        if self._http is not None:
            await self._http.aclose()

    # -- downloads ---------------------------------------------------------

    def _need(self) -> tuple[TidalAPI, Downloader]:
        if self.api is None or self.downloader is None:
            raise TidalDLException("TidalDL não inicializado (chame initialize()).")
        return self.api, self.downloader

    async def download_from_id(
        self, item_id: Any, kind: str = "album", *, include_eps: bool = False, prefetched_items: Any = None
    ) -> bool:
        """Baixa um item. Devolve True se tudo deu certo (ou já existia)."""
        api, dl = self._need()
        kind = kind.lower()
        if self.settings.dry_run:
            if self.settings.tag_only and not getattr(self, "_avisou_dry_tag_only", False):
                # Combinação ambígua: o --dry-run vence (nada é gravado,
                # nem tags) e o aviso deixa isso explícito, uma vez só.
                self._avisou_dry_tag_only = True
                ui.warn("--dry-run + --tag-only: nada é gravado; rode só --tag-only p/ reaplicar.")
            return await self._dry_run(item_id, kind, include_eps=include_eps)
        if self.settings.tag_only:
            return await self._tag_only(item_id, kind, include_eps=include_eps)
        try:
            if kind == "album":
                return (await dl.download_album(item_id, prefetched_items=prefetched_items)).ok
            if kind == "track":
                return (await dl.download_track(item_id)).ok
            if kind == "playlist":
                return (await dl.download_playlist(str(item_id))).ok
            if kind == "mix":
                return (await dl.download_mix(str(item_id))).ok
            if kind == "artist":
                return await self._download_artist(item_id, include_eps)
            if kind == "video":
                return (await dl.download_video(item_id)).ok
        except ResourceNotFoundError:
            ui.error(f"{kind} {item_id} não encontrado.")
            return False
        except NonStreamable as exc:
            ui.error(f"Indisponível: {exc}")
            return False
        raise TidalDLException(f"tipo de item desconhecido: {kind}")

    async def retry_album(self, album_id: Any, album_dir: str, track_ids: Any) -> bool:
        """Repete as faixas `track_ids` de um álbum já baixado (comando `retry`).

        Mesmo contrato do `retry_album` do qobuz-dl-ultra: reusa o download
        normal de álbum, mas grava na pasta `album_dir` (a que já existe, não
        a recalculada pelo folder_format), mexe só nas faixas pedidas e deixa
        cabeçalho/resumo para quem chamou. Não consulta o banco de "já
        baixado": o álbum consta lá justamente por ter sido baixado antes.
        Erros viram log e `False`, como em `download_from_id`.
        """
        _api, dl = self._need()
        try:
            result = await dl.download_album(
                album_id,
                only_track_ids={str(t) for t in track_ids},
                force_album_dir=album_dir,
                suppress_header=True,
                suppress_summary=True,
            )
            return result.ok
        except AuthenticationError:
            raise
        except TidalDLException as exc:
            logger.error(f"Erro ao repetir o álbum {album_id}: {exc}")
        except Exception as exc:  # noqa: BLE001 -- um álbum ruim não derruba o retry dos outros
            logger.error(f"Erro inesperado repetindo o álbum {album_id}: {exc}")
            logger.debug("Detalhes do erro inesperado", exc_info=True)
        return False

    def _filtrar_albuns(self, albums: list[Album], artista: str = "") -> list[Album]:
        """Filtros de seleção sobre a discografia (--smart-discography,
        --albums-only, --since/--before, --filter-label, blacklist).

        --albums-only vence o --eps: quem pede só álbuns não recebe
        single/EP mesmo com os dois ligados. Gravadora ausente na
        listagem não descarta aqui (o download_album confere com o
        álbum completo); data ausente também não descarta.
        """
        st = self.settings
        total = len(albums)
        if st.smart_discography:
            albums = selecao.smart_discography(albums, artista)
        blacklist = selecao.carregar_blacklist(st.blacklist)
        mantidos = []
        for album in albums:
            if st.albums_only and selecao.albums_only_descarta(album):
                continue
            if not selecao.album_no_intervalo(album, st):
                continue
            if album.label and st.filter_label and not selecao.gravadora_casa(album.label, st.filter_label):
                continue
            if selecao.na_blacklist(album.title, album.version, blacklist):
                continue
            mantidos.append(album)
        if len(mantidos) < total:
            ui.info(
                f"Filtros de seleção: {total - len(mantidos)} lançamento(s) "
                f"fora, {len(mantidos)} para baixar."
            )
        return mantidos

    async def _download_artist(self, artist_id: Any, include_eps: bool) -> bool:
        api, dl = self._need()
        info = await api.get_artist(artist_id)
        albums = await api.get_artist_albums(artist_id)
        if include_eps and not self.settings.albums_only:
            extra = await api.get_artist_albums(artist_id, eps_and_singles=True)
            seen = {a.id for a in albums}
            albums += [a for a in extra if a.id not in seen]
        albums = self._filtrar_albuns(albums, str(info.get("name") or ""))
        albums.sort(key=lambda a: (a.release_date or "9999", a.title))
        ui.info(f"{info.get('name', artist_id)}: {len(albums)} álbum(ns).")
        ok = True
        # Prefetch do próximo álbum: metadados dele buscam durante o
        # download atual; tela/ordem/resumos iguais. Erro do prefetch
        # vira erro daquele álbum na vez dele.
        proximo: Any = None
        try:
            for indice, a in enumerate(albums):
                atual, proximo = proximo, None
                if indice + 1 < len(albums):
                    proximo = asyncio.ensure_future(api.get_album_with_items(albums[indice + 1].id))
                    # Erro fica guardado na tarefa p/ a vez do álbum;
                    # o callback só evita "exception never retrieved"
                    # se o lote abortar antes.
                    proximo.add_done_callback(lambda t: None if t.cancelled() else t.exception())
                try:
                    ok = (await dl.download_album(a.id, prefetched_items=atual)).ok and ok
                except AuthenticationError:
                    raise
                except Exception as exc:
                    logger.debug("Erro inesperado no álbum %s", a.id, exc_info=True)
                    ui.error(f"{titulo_exibicao_de(a)}: erro inesperado: {exc}")
                    # Falhou antes de emitir evento (metadados): sem
                    # registro, o resumo/JSON do Atalho fechava a
                    # discografia completa só com os álbuns que
                    # anunciaram e a fila removia o link (devin #158).
                    from tidal_dl.auxiliares import atalho as _atalho

                    _atalho.registrar_falha_sem_evento(
                        f"{a.album_artist} — {titulo_exibicao_de(a)}"
                        if a.album_artist
                        else titulo_exibicao_de(a),
                        f"erro inesperado: {exc}",
                    )
                    ok = False
        finally:
            if proximo is not None and not proximo.done():
                proximo.cancel()
        return ok

    # -- --dry-run / --tag-only -------------------------------------------
    async def _dry_run(self, item_id: Any, kind: str, *, include_eps: bool = False) -> bool:
        """``--dry-run``: resolve e lista o que baixaria, sem gravar nada.

        Nenhuma escrita: sem arquivo, sem banco, sem sentinela, sem
        pasta. Os filtros de seleção aparecem como "pularia".
        """
        api, dl = self._need()
        ap = ui.apresentacao()

        def linha(rotulo: str, valor: object) -> None:
            ap.emitir(ap.pares([(f"[dry-run] {rotulo}", valor)]))

        try:
            if kind == "album":
                album, tracks, videos = await api.get_album_with_items(item_id)
                motivo = dl._motivo_pular_album(album)
                linha("Álbum", f"{album.album_artist} - {titulo_exibicao_de(album)}")
                if motivo:
                    linha("pularia", motivo)
                    return True
                linha("pasta", dl.album_folder(album))
                for indice, track in enumerate(tracks, start=1):
                    ui.progress(
                        f"[{ui.format_index(indice, len(tracks))}] Simulando: {titulo_exibicao_de(track)}"
                    )
                for indice, video in enumerate(videos, start=1):
                    ui.progress(
                        f"[{ui.format_index(indice, len(videos))}] Simulando: {titulo_exibicao_de(video)}"
                    )
                return True
            if kind == "track":
                track = await api.get_track(item_id)
                album = await dl._album_for(track)
                linha(
                    "Faixa",
                    f"{track.artist_names} - {titulo_exibicao_de(track)} (álbum: {titulo_exibicao_de(album)})",
                )
                linha("pasta", dl.album_folder(album))
                return True
            if kind == "artist":
                info = await api.get_artist(item_id)
                albums = await api.get_artist_albums(item_id)
                if include_eps and not self.settings.albums_only:
                    extra = await api.get_artist_albums(item_id, eps_and_singles=True)
                    seen = {a.id for a in albums}
                    albums += [a for a in extra if a.id not in seen]
                albums = self._filtrar_albuns(albums, str(info.get("name") or ""))
                linha("Artista", info.get("name", item_id))
                for album in albums:
                    linha(
                        "álbum",
                        f"{titulo_exibicao_de(album)} ({album.release_date or 'sem data'})",
                    )
                return True
            if kind == "playlist":
                playlist = await api.get_playlist(str(item_id))
                tracks = await api.get_playlist_tracks(str(item_id))
                linha("Playlist", f"{playlist.title} ({len(tracks)} faixas)")
                for indice, track in enumerate(tracks, start=1):
                    ui.progress(
                        f"[{ui.format_index(indice, len(tracks))}] Simulando: "
                        f"{track.artist_names} - {titulo_exibicao_de(track)}"
                    )
                return True
            if kind == "mix":
                mix = await api.get_mix(str(item_id))
                linha(
                    "Mix",
                    f"{mix.title} ({len(mix.tracks)} faixas, {len(mix.videos)} vídeos)",
                )
                for indice, item in enumerate(mix.items, start=1):
                    ui.progress(
                        f"[{ui.format_index(indice, len(mix.items))}] Simulando: "
                        f"{item.artist_names} - {titulo_exibicao_de(item)}"
                    )
                return True
            if kind == "video":
                # Resolve o ID como os outros tipos: vídeo inexistente
                # é falha, não sucesso silencioso.
                video = await api.get_video(item_id)
                linha("Vídeo", f"{video.artist_names} - {titulo_exibicao_de(video)}")
                linha("pasta", dl._video_root())
                if not video.available:
                    ui.warn("[dry-run] indisponível na sua região/conta; o download falharia")
                    return False
                return True
        except ResourceNotFoundError:
            ui.error(f"{kind} {item_id} não encontrado.")
            return False
        raise TidalDLException(f"tipo de item desconhecido: {kind}")

    def _contexto_tag_only(self, tracks: Any) -> dict:
        """Contexto compartilhado do ``--tag-only`` em lote.

        Dedup de todas as faixas numa consulta e índice
        ``track_id -> (caminho, tags)`` por álbum construído uma vez:
        antes cada faixa consultava o banco, resolvia a pasta do
        álbum e varria a pasta inteira lendo tags até achar o ID --
        O(N²) em álbum/playlist/artista.
        """
        caminhos_db: dict[str, str] = {}
        if self.downloads_db:
            from tidal_dl.biblioteca import db as dbm

            try:
                caminhos_db = dbm.caminhos_baixados(
                    self.downloads_db, [track.id for track in tracks], "track"
                )
            except Exception:
                caminhos_db = {}
        return {"caminhos_db": caminhos_db, "indices": {}}

    def _indice_pasta_album(self, album: Album, contexto: dict) -> dict[str, tuple[str, dict]]:
        _api, dl = self._need()
        provisoria = dl.album_folder(album)
        pasta = dl._pasta_album_existente(album, provisoria) or provisoria
        return self._indice_pasta(pasta, album.id, contexto)

    def _indice_pasta(self, pasta: str, chave: Any, contexto: dict) -> dict[str, tuple[str, dict]]:
        """Índice ``TIDALTRACKID -> (arquivo, tags)`` de uma pasta."""
        indices = contexto.setdefault("indices", {})
        if chave in indices:
            return indices[chave]
        indice: dict[str, tuple[str, dict]] = {}
        if os.path.isdir(pasta):
            from tidal_dl.tags import metadata
            from tidal_dl.tags.sessao import abrir_audio

            for root, _dirs, files in os.walk(pasta):
                for nome in sorted(files):
                    if not nome.lower().endswith((".flac", ".m4a")):
                        continue
                    caminho = os.path.join(root, nome)
                    try:
                        tags = abrir_audio(caminho, vocabulario=metadata.vocabulario_tidal()).tags
                    except Exception:
                        continue
                    valores = tags.get("TIDALTRACKID") or []
                    if valores:
                        indice.setdefault(str(valores[0]), (caminho, tags))
        indices[chave] = indice
        return indice

    def _arquivo_e_tags_da_faixa(
        self, track: Track, album: Album, contexto: dict | None = None
    ) -> tuple[Optional[str], dict | None]:
        """(arquivo, tags já lidas ou None) p/ o ``--tag-only``.

        Primeiro o banco de dedup (caminho salvo do download), depois
        o índice da pasta do álbum conferindo o TIDALTRACKID. Sem
        varrer a biblioteca inteira: quem baixou fora do layout atual
        recebe "não encontrado".
        """
        if contexto is not None:
            caminho = contexto.get("caminhos_db", {}).get(str(track.id))
            if caminho and os.path.isfile(caminho):
                return caminho, None
        elif self.downloads_db:
            from tidal_dl.biblioteca import db as dbm

            caminho = dbm.is_downloaded(self.downloads_db, track.id, "track")
            if caminho and os.path.isfile(caminho):
                return caminho, None
        contexto = contexto if contexto is not None else {"caminhos_db": {}, "indices": {}}
        # Pasta da coleção (mix/playlist) primeiro: é onde o download
        # dela gravou; cópia do álbum em outro lugar não recebe o retag
        # no lugar da faixa da coleção.
        pasta_colecao = contexto.get("pasta_colecao")
        if pasta_colecao:
            achado = self._indice_pasta(pasta_colecao, ("colecao", pasta_colecao), contexto).get(
                str(track.id)
            )
            if achado is not None:
                return achado
        achado = self._indice_pasta_album(album, contexto).get(str(track.id))
        if achado is not None:
            return achado
        return None, None

    def _arquivo_da_faixa(self, track: Track, album: Album) -> Optional[str]:
        return self._arquivo_e_tags_da_faixa(track, album)[0]

    async def _retag(
        self, track: Track, album: Album, faixas: Any = None, contexto: dict | None = None
    ) -> bool:
        """Reaplica as tags numa faixa existente (--tag-only).

        ``faixas`` é a lista do álbum quando quem chama já a tem
        (``--tag-only`` de álbum/artista); sem ela, o multi-disco busca
        a lista p/ o ``TRACKTOTAL`` por disco -- antes todo caminho do
        ``--tag-only`` gravava o total do álbum.
        """
        caminho, tags_conhecidas = self._arquivo_e_tags_da_faixa(track, album, contexto)
        if not caminho:
            ui.warn(f"Não encontrado no disco: {titulo_exibicao_de(track)} (pulando)")
            return False
        from ultra_core.tags import ler_tags

        from tidal_dl.api.genre_lookup import generos_validos
        from tidal_dl.tags import metadata

        if tags_conhecidas is not None:
            # A busca no índice já leu as tags: não reler o arquivo.
            tags_anteriores = tags_conhecidas
        else:
            try:
                tags_anteriores = await asyncio.to_thread(ler_tags, caminho, metadata.vocabulario_tidal())
            except Exception:
                tags_anteriores = {}
        genero_existente = generos_validos(tags_anteriores.get("GENRE"))
        if not genero_existente and not getattr(self.settings, "no_genre_tag", False):
            _api, dl = self._need()
            await dl._genre_lookup.enrich(track, album, faixas)
        mb_ids = None
        if self.settings.musicbrainz and track.isrc:
            from tidal_dl.api import musicbrainz as _mb

            mb_ids = await _mb.lookup_matching(
                isrc=track.isrc,
                title=track.title,
                version=track.version,
                album=album.title,
                album_version=album.version,
                artists=[a.name for a in track.artists if a.name],
                artist_text=track.artist_names,
                upc=album.upc,
                duration=track.duration or None,
                proxy=proxy_efetivo(self.settings),
            )
        _api, dl = self._need()
        numero_continuo, total_tag = await dl._numeracao_tag(track, album, faixas)
        tags = metadata.build_tags(
            track,
            album,
            None,
            total_tracks=total_tag,
            total_discs=album.number_of_volumes,
            settings=self.settings,
            track_number=numero_continuo,
            musicbrainz_ids=mb_ids,
            incluir_comentario=False,
        )
        if not getattr(self.settings, "no_genre_tag", False):
            if genero_existente:
                tags["GENRE"] = (
                    genero_existente
                    if getattr(self.settings, "multi_value_tags", False)
                    else ", ".join(genero_existente)
                )
            elif tags_anteriores.get("GENRE") and not generos_validos(tags_anteriores.get("GENRE")):
                # Lista vazia é remoção explícita no núcleo de tags; impede
                # que sentinelas antigas como "None" sobrevivam ao retag.
                tags["GENRE"] = []
        # Sem capa/letra novas: a preservação do núcleo mantém a capa
        # embutida, a letra e o COMMENT que já estão no arquivo.
        metadata.tag_file(caminho, tags, None, settings=self.settings)
        ui.ok(f"Tags reaplicadas: {caminho}")
        return True

    async def _tag_only(self, item_id: Any, kind: str, *, include_eps: bool = False) -> bool:
        """``--tag-only``: só reaplica tags no que já está no disco.

        Não baixa áudio, capa nem letra; faixa ausente é pulada com
        aviso e o resultado é False se alguma faltou.
        """
        api, _dl = self._need()
        try:
            if kind == "album":
                album, tracks, _videos = await api.get_album_with_items(item_id)
                contexto = self._contexto_tag_only(tracks)
                ok = True
                for track in tracks:
                    ok = await self._retag(track, album, tracks, contexto) and ok
                return ok
            if kind == "track":
                track = await api.get_track(item_id)
                album = await _dl._album_for(track)
                return await self._retag(track, album)
            if kind == "artist":
                info = await api.get_artist(item_id)
                albums = await api.get_artist_albums(item_id)
                if include_eps and not self.settings.albums_only:
                    extra = await api.get_artist_albums(item_id, eps_and_singles=True)
                    seen = {a.id for a in albums}
                    albums += [a for a in extra if a.id not in seen]
                albums = self._filtrar_albuns(albums, str(info.get("name") or ""))
                ok = True
                for album in albums:
                    ok = await self._tag_only(album.id, "album") and ok
                return ok
            if kind == "playlist":
                playlist = await api.get_playlist(str(item_id))
                tracks = await api.get_playlist_tracks(str(item_id))
                contexto = self._contexto_tag_only(tracks)
                if not getattr(self.settings, "playlist_as_albums", False):
                    # Com --playlist-as-albums o download gravou nas
                    # pastas dos álbuns: a cópia da coleção não recebe
                    # o retag no lugar da do álbum.
                    contexto["pasta_colecao"] = _dl.playlist_folder(
                        playlist.title, str(item_id), playlist.creator
                    )
                ok = True
                for track in tracks:
                    album = await _dl._album_for(track)
                    ok = await self._retag(track, album, contexto=contexto) and ok
                return ok
            if kind == "mix":
                mix = await api.get_mix(str(item_id))
                if not mix.tracks:
                    ui.warn("--tag-only não se aplica a mix só de vídeos.")
                    return False
                contexto = self._contexto_tag_only(mix.tracks)
                if not getattr(self.settings, "playlist_as_albums", False):
                    contexto["pasta_colecao"] = _dl.mix_folder(mix.title, str(item_id))
                ok = True
                for track in mix.tracks:
                    album = await _dl._album_for(track)
                    ok = await self._retag(track, album, contexto=contexto) and ok
                return ok
            if kind == "video":
                ui.warn("--tag-only não se aplica a vídeo (tags de vídeo vão no download).")
                return False
        except ResourceNotFoundError:
            ui.error(f"{kind} {item_id} não encontrado.")
            return False
        raise TidalDLException(f"tipo de item desconhecido: {kind}")

    async def _baixar_sem_abortar(self, ident: Any, kind: str) -> bool:
        """``download_from_id`` de um item do lote: erro inesperado vira
        falha do item (com aviso), sem abortar os próximos. Auth sobe."""
        try:
            return await self.download_from_id(ident, kind)
        except AuthenticationError:
            raise
        except Exception as exc:
            logger.debug("Erro inesperado em %s %s", kind, ident, exc_info=True)
            ui.error(f"{kind} {ident}: erro inesperado: {exc}")
            return False

    async def handle_url(self, url: str, *, include_eps: bool = False, prefetched_items: Any = None) -> bool:
        parsed = parse_url(url)
        if not parsed:
            ui.error(f"URL não reconhecida: {url}")
            return False
        kind, ident = parsed
        return await self.download_from_id(
            ident, kind, include_eps=include_eps, prefetched_items=prefetched_items
        )

    def _seletor_kwargs(self) -> dict:
        """Layout/ordenação do seletor vindos do config (iguais ao qobuz)."""
        return {
            "layout_preferencia": self.settings.interactive_layout,
            "ordenar": "data_desc" if self.settings.interactive_sort_date else "relevancia",
        }

    async def download_urls(self, urls: list[str], *, include_eps: bool = False) -> dict:
        import time

        lote = len(urls) > 1
        comeco = time.monotonic()
        if lote:
            # Cabeçalho do lote como o do qobuz (total/modo/destino); a
            # duração total não existe aqui -- as URLs ainda não foram
            # resolvidas, e duração não se inventa.
            from tidal_dl.downloads.downloader import cabecalho_download, rotulo_destino

            if self.settings.delay > 0:
                modo = "Sequencial (Safety Delay ativo)"
            elif int(self.settings.max_workers) > 1:
                modo = f"Paralelo ({int(self.settings.max_workers)} workers)"
            else:
                modo = "Sequencial"
            cabecalho_download(
                "LOTE",
                [
                    ("URLs", str(len(urls))),
                    ("Modo", modo),
                    ("Destino", rotulo_destino(self.settings.directory)),
                ],
            )
        ok = failed = 0
        # Prefetch do próximo álbum do lote durante o item atual (sem
        # dry-run/tag-only, que não baixam).
        proximo: Any = None
        try:
            for indice, u in enumerate(urls):
                atual, proximo = proximo, None
                api = getattr(self, "api", None)
                if (
                    indice + 1 < len(urls)
                    and not getattr(self.settings, "dry_run", False)
                    and not getattr(self.settings, "tag_only", False)
                    and api is not None
                ):
                    try:
                        parsed_next = parse_url(urls[indice + 1])
                    except Exception:
                        parsed_next = None  # malformada: erro dela, na vez dela
                    if parsed_next and parsed_next[0] == "album":
                        proximo = asyncio.ensure_future(api.get_album_with_items(parsed_next[1]))
                        proximo.add_done_callback(lambda t: None if t.cancelled() else t.exception())
                try:
                    if atual is None:
                        good = await self.handle_url(u, include_eps=include_eps)
                    else:
                        good = await self.handle_url(u, include_eps=include_eps, prefetched_items=atual)
                except AuthenticationError:
                    raise
                except TidalDLException as exc:
                    ui.error(f"{u}: {exc}")
                    good = False
                except Exception as exc:
                    # Um item que quebra de forma inesperada conta como falha
                    # dele, não do lote inteiro: os próximos ainda baixam.
                    logger.debug("Erro inesperado em %s", u, exc_info=True)
                    ui.error(f"{u}: erro inesperado: {exc}")
                    good = False
                ok, failed = (ok + 1, failed) if good else (ok, failed + 1)
        finally:
            if proximo is not None and not proximo.done():
                proximo.cancel()
        if lote:
            ui.summary_downloads(
                "DO LOTE",
                f"{len(urls)} URLs",
                ok,
                len(urls),
                failed=failed,
                elapsed=time.monotonic() - comeco,
            )
        return {"ok": ok, "failed": failed}

    # -- import-playlist ---------------------------------------------------
    # Mesmo fluxo do qobuz-dl-ultra (core.import_playlist_from_url_or_file
    # + download_from_playlist_file), com uma divergência imposta pela
    # plataforma: lá o menu oferece (1) baixar, (2) criar a playlist na
    # conta Qobuz, (3) as duas. O cliente da API v1 do Tidal usado aqui
    # só LÊ playlists/favoritos (GET playlists/{uuid}/items,
    # users/{id}/favorites/*) -- não há endpoint de criar/editar
    # playlist nem de favoritar conhecido/verificado neste cliente, e
    # endpoint não se inventa. Então o destino é local: baixar as
    # faixas casadas para a pasta da playlist (com .m3u8), igual à
    # opção 1 do qobuz. Link de playlist do próprio Tidal é lido pela
    # API (sem matching); no qobuz, o link da casa também não entra no
    # import (lá quem cuida é dl/sync-playlist).

    async def import_playlist_from_url_or_file(
        self,
        source: str,
        name: Optional[str] = None,
        auto: bool = False,
        dry_run: bool = False,
        *,
        perguntar=input,
    ) -> bool:
        """Comando ``import-playlist``/``ip``: importa playlist de outra
        plataforma (link público ListenBrainz/Deezer ou arquivo
        TXT/CSV/JSON exportado) ou link de playlist do Tidal, casa as
        faixas no catálogo e baixa para a pasta da playlist. Com
        ``dry_run=True``, só mostra o resultado do matching."""
        api, _dl = self._need()
        is_url = source.startswith(("http://", "https://"))
        platform_label = "arquivo"
        tracks_list: list[dict] = []
        playlist_name = name or "Playlist"
        preloaded_tracks: Optional[list[Track]] = None

        parsed = parse_url(source) if is_url else None
        if parsed and parsed[0] == "playlist":
            ui.step(f"Buscando playlist do Tidal: {source}")
            try:
                playlist = await api.get_playlist(parsed[1])
                preloaded_tracks = await api.get_playlist_tracks(parsed[1])
            except TidalDLException as exc:
                ui.error(f"Não deu para ler a playlist: {exc}")
                return False
            platform_label = "Tidal"
            playlist_name = name or playlist.title
            tracks_list = [{"artist": t.artist_names, "title": t.full_title} for t in preloaded_tracks]
            ui.ok(f"Playlist encontrada (Tidal): '{playlist_name}' -- {len(tracks_list)} faixas")
        elif is_url:
            from tidal_dl.playlists.platform_fetcher import fetch_playlist_from_url

            ui.step(f"Buscando playlist de: {source}")
            try:
                playlist_data = await fetch_playlist_from_url(source, proxy=proxy_efetivo(self.settings))
            except ValueError as exc:
                ui.error(str(exc))
                return False
            platform_label = playlist_data["platform"].replace("_", " ").title()
            tracks_list = playlist_data["tracks"]
            playlist_name = name or playlist_data["name"]
            ui.ok(f"Playlist encontrada ({platform_label}): '{playlist_name}' -- {len(tracks_list)} faixas")
        else:
            from tidal_dl.playlists.playlist_import import parse_playlist_file

            ui.step(f"Lendo arquivo: {source}")
            try:
                tracks_list = parse_playlist_file(source)
            except (FileNotFoundError, ValueError) as exc:
                ui.error(str(exc))
                return False
            playlist_name = name or os.path.splitext(os.path.basename(source))[0]
            ui.ok(f"{len(tracks_list)} faixas encontradas.")

        if not tracks_list:
            ui.warn("Nenhuma faixa encontrada.")
            return False

        if dry_run:
            ui.step(f"Fazendo matching de {len(tracks_list)} faixas no Tidal...")
            if preloaded_tracks is not None:
                track_ids = [track.id for track in preloaded_tracks]
            else:
                track_ids = await api.get_track_ids_from_list(
                    tracks_list,
                    auto=auto,
                    perguntar=perguntar,
                )
            sem_correspondencia = max(0, len(tracks_list) - len(track_ids))
            ap = ui.apresentacao()
            ap.emitir(
                ap.painel(
                    "PRÉVIA DA IMPORTAÇÃO",
                    pares=[
                        ui.Par("Playlist", playlist_name),
                        ui.Par("Origem", platform_label),
                        ui.Par("Faixas de origem", len(tracks_list)),
                        ui.Par("Encontradas no Tidal", len(track_ids)),
                        ui.Par("Sem correspondência", sem_correspondencia),
                    ],
                    linhas=[
                        "Prévia somente leitura: nenhum áudio foi baixado.",
                        "Nenhum arquivo de áudio ou .m3u8 foi criado.",
                    ],
                )
            )
            return True

        ap = ui.apresentacao()
        ap.emitir(
            ap.titulo_secao("O que deseja fazer?"),
            ap.lista(
                [
                    "[1] Baixar faixas   (matching no Tidal → download p/ a pasta da playlist)",
                    "[0] Cancelar",
                ]
            ),
        )
        ui.warn("Sem copiar p/ conta Tidal (API só lê): destino local (.m3u8).")
        while True:
            try:
                choice = perguntar("  Escolha (0-1): ").strip()
            except (EOFError, KeyboardInterrupt):
                choice = "0"
            if choice in ("0", "1"):
                break
            ui.warn("Por favor, escolha entre 0 e 1.")
        if choice == "0":
            ui.warn("Cancelado.")
            return False

        if preloaded_tracks is not None:
            track_ids = [t.id for t in preloaded_tracks]
        else:
            ui.step(f"Fazendo matching de {len(tracks_list)} faixas no Tidal...")
            track_ids = await api.get_track_ids_from_list(tracks_list, auto=auto, perguntar=perguntar)
            if not track_ids:
                ui.error("Nenhuma faixa encontrada no Tidal. Encerrando.")
                return False

        return await self.download_from_playlist_file(
            name=playlist_name,
            auto=auto,
            _preloaded_track_ids=track_ids,
            _preloaded_tracks=preloaded_tracks,
            _platform_label=platform_label,
            perguntar=perguntar,
        )

    async def download_from_playlist_file(
        self,
        file_path: Optional[str] = None,
        name: Optional[str] = None,
        auto: bool = False,
        _preloaded_track_ids: Optional[list[int]] = None,
        _preloaded_tracks: Optional[list[Track]] = None,
        _platform_label: str = "arquivo",
        *,
        perguntar=input,
    ) -> bool:
        """Baixa as faixas casadas numa pasta própria da playlist.

        Com ``_preloaded_track_ids`` (vindo do menu do import) não
        repete o matching; com ``file_path`` faz parsing+matching aqui.
        Paralelismo/árvore/resumo são os do downloader de playlist
        (``max_workers``/``--delay`` das settings), igual ao qobuz.
        """
        api, dl = self._need()
        if _preloaded_track_ids is not None:
            track_ids = _preloaded_track_ids
            source_count = len(track_ids)
            playlist_name = name or "Playlist"
        else:
            if file_path is None:
                ui.error("Caminho do arquivo da playlist não informado.")
                return False
            from tidal_dl.playlists.playlist_import import parse_playlist_file

            ui.step(f"Importando playlist: {file_path}")
            try:
                tracks_list = parse_playlist_file(file_path)
            except (FileNotFoundError, ValueError) as exc:
                ui.error(f"Erro ao ler o arquivo: {exc}")
                return False
            if not tracks_list:
                ui.warn("Nenhuma faixa encontrada no arquivo.")
                return False
            ui.step(f"{len(tracks_list)} entradas encontradas. Iniciando matching no Tidal...")
            playlist_name = name or os.path.splitext(os.path.basename(file_path))[0]
            track_ids = await api.get_track_ids_from_list(tracks_list, auto=auto, perguntar=perguntar)
            source_count = len(tracks_list)

        if not track_ids:
            ui.error("Nenhuma faixa encontrada no Tidal. Encerrando.")
            return False
        ui.ok(f"{len(track_ids)} de {source_count} faixas encontradas no Tidal.")

        tracks: list[Track] = list(_preloaded_tracks or [])
        if not tracks:
            for track_id in track_ids:
                try:
                    tracks.append(await api.get_track(track_id))
                except TidalDLException as exc:
                    ui.warn(f"Faixa {track_id} indisponível: {exc}")
            if not tracks:
                ui.error("Nenhuma faixa pôde ser lida no Tidal. Encerrando.")
                return False

        from ultra_core.biblioteca.nomes import caminho_playlist

        rel = caminho_playlist(
            playlist_name,
            self.settings.playlist_folder,
            creator=_platform_label if _platform_label != "arquivo" else "",
        )
        from tidal_dl.compatibilidade.plataforma import caminho_final

        folder = caminho_final(self.settings.directory, rel, reutilizar_sufixo=True)
        result = await dl.download_playlist_tracks(
            playlist_name,
            tracks,
            folder,
            header_kind="PLAYLIST IMPORTADA",
            header_rows=[
                ("Origem", _platform_label),
                ("Faixas", str(len(tracks))),
                ("Destino", folder),
            ],
            como_albuns=False,
        )
        return result.failed == 0 and len(tracks) == len(track_ids)

    # -- busca -------------------------------------------------------------

    def _limite_busca(self, limit: Optional[int] = None) -> int:
        """``-l/--limit`` ou o ``default_limit`` do config, teto de 500.

        A busca da API v1 pagina de 100 em 100; ``search``/favoritos
        juntam as páginas com ``offset`` até este limite, então o
        ``default_limit=500`` padrão entrega até 500 resultados.
        Pedir acima do teto avisa e vale 500, em vez de fingir que
        veio tudo.
        """
        bruto = limit if limit is not None else getattr(self.settings, "default_limit", 500)
        pedido = int(bruto or 20)
        if pedido > TETO_BUSCA:
            ui.warn(f"Limite de busca {pedido} acima do teto de {TETO_BUSCA}; usando {TETO_BUSCA}.")
        return max(1, min(pedido, TETO_BUSCA))

    async def search(
        self, kind: str, query: str, limit: int = 15, *, report_truncation: bool = False
    ) -> list[dict]:
        api, _ = self._need()
        limite = max(1, int(limit or 15))
        items: list[dict] = []
        vistos: set = set()
        offset = 0
        truncada = False
        while len(items) < limite:
            page = await api.search(
                SEARCH_KINDS[kind],
                query,
                limit=min(PAGINA_BUSCA, limite - len(items)),
                offset=offset,
            )
            if not page.items:
                break
            for item in page.items:
                chave = item.get("id") or item.get("uuid") if isinstance(item, dict) else None
                if chave is not None:
                    if chave in vistos:
                        continue
                    vistos.add(chave)
                items.append(item)
            offset += len(page.items)
            if page.has_more and len(items) >= limite:
                truncada = True
                break
            if not page.has_more:
                break
        items = items[:limite]
        if report_truncation and truncada:
            ui.warn(f"Mais resultados: exibindo os primeiros {limite}. Limite configurado: {TETO_BUSCA}.")
        if self.settings.filter_label and kind in ("album", "track"):
            # --filter-label na busca: só descarta gravadora conhecida e
            # diferente; resultado sem label na listagem continua (o
            # download confere com o álbum completo).
            mantidos = []
            for item in items:
                if kind == "album":
                    label = Album.from_dict(item).label
                else:
                    label = str((item.get("album") or {}).get("label") or "")
                if label and not selecao.gravadora_casa(label, self.settings.filter_label):
                    continue
                mantidos.append(item)
            if len(mantidos) < len(items):
                ui.info(f"--filter-label: {len(items) - len(mantidos)} resultado(s) de outra gravadora fora.")
            items = mantidos
        return items

    async def _perguntar_qualidade(self) -> bool:
        """Pergunta a qualidade após a seleção (paridade com o qobuz).

        ``-sq/--skip-quality`` (ou ``interactive_skip_quality`` no
        config) pula e vale a qualidade configurada. Cancelar aqui
        cancela o download. Devolve False só no cancelamento.
        """
        if self.settings.interactive_skip_quality:
            return True
        opcoes = [f"{k} - {v}" for k, v in QUALITY_LABELS.items()]
        try:
            escolha = await _tui_select("QUALIDADE", opcoes, is_multi=False, item_category="filter")
        except KeyboardInterrupt:
            ui.info("Cancelado.")
            return False
        # O seletor devolve (opção, índice) no modo simples; mocks e
        # versões antigas devolvem lista de pares -- aceitar as duas.
        if isinstance(escolha, list):
            if not escolha:
                ui.info("Cancelado.")
                return False
            escolha = escolha[0]
        texto = str(escolha[0]) if isinstance(escolha, tuple) else str(escolha)
        if texto[:1].isdigit() and int(texto[0]) in QUALITY_LABELS:
            self.settings.quality = int(texto[0])
        return True

    @staticmethod
    def describe(kind: str, item: dict) -> tuple[str, str]:
        """``(id, texto)`` de um resultado de busca."""
        if kind == "album":
            a = Album.from_dict(item)
            return str(
                a.id
            ), f"{a.album_artist} - {titulo_exibicao_de(a)} ({a.year}) [{a.audio_quality or '?'}]"
        if kind == "track":
            art = (item.get("artist") or {}).get("name", "?")
            alb = sem_marcadores((item.get("album") or {}).get("title", ""))
            faixa = Track.from_dict(item)
            return str(
                item.get("id")
            ), f"{art} - {faixa.titulo_exibicao} · {alb} ({human_duration(item.get('duration'))})"
        if kind == "artist":
            return str(item.get("id")), str(item.get("name", "?"))
        return str(item.get("uuid")), f"{item.get('title')} ({item.get('numberOfTracks', '?')} faixas)"

    async def lucky(self, query: str, kind: str = "album", number: int = 1) -> bool:
        # Validado: -n 0/negativo é erro (antes saía 0 sem baixar nada)
        # e acima do teto limita com aviso (antes -n 500 não tinha teto
        # e, com a busca paginada, baixaria 500 sem seleção nenhuma).
        if int(number) < 1:
            ui.error(f"lucky: -n precisa ser pelo menos 1 (recebido: {number}).")
            return False
        if int(number) > TETO_LUCKY:
            ui.warn(f"lucky: -n {number} acima do teto de {TETO_LUCKY}; baixando os {TETO_LUCKY} primeiros.")
            number = TETO_LUCKY
        items = await self.search(kind, query, limit=number)
        if not items:
            ui.warn(f"Nada encontrado para: {query}")
            return False
        ok = True
        for it in items[:number]:
            ident, text = self.describe(kind, it)
            ui.info(f"Sorte: {text}")
            ok = await self._baixar_sem_abortar(ident, kind) and ok
        return ok

    async def interactive(self, query: str, kind: str = "album", ask=None, limit: int | None = None) -> bool:
        """Busca e abre a TUI de seleção em tela cheia (prompt_toolkit) --
        tabela alinhada em telas largas, cartões em telas estreitas, seleção
        múltipla com [espaço]/[t], atalhos 1-9/g/G, Ctrl+C/Esc cancela
        (mesmo estilo/atalhos do qobuz-dl-ultra).

        ANTES: menu por número + input() de texto, sem pré-visualização
        de metadados além de uma linha corrida por resultado.

        ``ask`` é aceito só por compatibilidade com chamadores antigos e é
        ignorado (a seleção agora é sempre pela TUI); testes devem mockar
        o ``_tui_select`` deste módulo.
        """
        items = await self.search(kind, query, limit=self._limite_busca(limit), report_truncation=True)
        if not items:
            ui.warn(f"Nada encontrado para: {query}")
            return False
        rotulo_tipo = {
            "album": "ÁLBUNS",
            "track": "FAIXAS",
            "artist": "ARTISTAS",
            "playlist": "PLAYLISTS",
        }.get(kind, "RESULTADOS")
        ok = await self._select_and_download(f'{rotulo_tipo} · RESULTADOS PARA "{query}"', kind, items)
        if ok == NAV_NEW_SEARCH:
            ok = await self._interactive_search_loop(kind)
        if ok == NAV_HOME:
            ok = await self.interactive_menu()
        return bool(ok)

    @staticmethod
    def _search_option(kind: str, item: dict) -> dict:
        """``{"id": ..., "meta": {...}}`` pro _tui_select, a partir de UM
        resultado de busca cru da API. O formato de ``meta`` depende do
        ``item_category`` (ver interactive_ui._get_table_layout / o loop
        de desenho em ``_tui_select``)."""
        if kind == "album":
            a = Album.from_dict(item)
            ql = _quality_label(a.audio_quality, a.media_metadata_tags)
            return {
                "id": str(a.id),
                "meta": {
                    "title": titulo_exibicao_de(a),
                    "artist": a.album_artist,
                    "type": a.release_type,
                    "year": a.year,
                    "date": a.release_date,
                    "tracks_count": a.number_of_tracks,
                    "quality": ql,
                    "artist_id": a.artist.id or (a.artists[0].id if a.artists else None),
                },
            }
        if kind == "track":
            t = Track.from_dict(item)
            ql = _quality_label(t.audio_quality, t.media_metadata_tags)
            bruto_album = item.get("album")
            album = bruto_album if isinstance(bruto_album, dict) else {}
            release_date = str(
                item.get("releaseDate")
                or album.get("releaseDate")
                or item.get("streamStartDate")
                or album.get("streamStartDate")
                or ""
            )[:10]
            year = release_date[:4] if len(release_date) >= 4 and release_date[:4].isdigit() else ""
            if not year:
                import re as _re

                m = _re.search(r"\b(19|20)\d{2}\b", str(item.get("copyright") or ""))
                year = m.group(0) if m else "?"
            bruto_artistas = item.get("artists")
            artistas_raw = bruto_artistas if isinstance(bruto_artistas, list) else []
            tipos_artista = {str(a.get("type") or "").upper() for a in artistas_raw if isinstance(a, dict)}
            if "MAIN" in tipos_artista:
                role = "Principal"
            elif "FEATURED" in tipos_artista:
                role = "Feat."
            else:
                role = "Principal" if t.artist_names else "—"
            return {
                "id": str(t.id),
                "meta": {
                    "title": titulo_exibicao_de(t),
                    "artist": t.artist_names,
                    "album": sem_marcadores(t.album_title),
                    "type": "Faixa",
                    "role": role,
                    "duration": human_duration(t.duration),
                    "year": year,
                    "date": release_date,
                    "quality": ql,
                    "artist_id": t.artist.id or (t.artists[0].id if t.artists else None),
                },
            }
        if kind == "playlist":
            p = Playlist.from_dict(item)
            return {
                "id": p.uuid,
                "meta": {
                    "name": p.title,
                    "owner": p.creator or "Tidal",
                    "count": p.number_of_tracks,
                    "duration": human_duration(p.duration),
                },
            }
        ar = Artist.from_dict(item)
        return {"id": str(ar.id), "meta": {"name": ar.name, "count": ""}}

    # ==========================================================================
    # Modo interativo completo (estilo qobuz-dl-ultra): tela de TIPO -> tela de
    # TERMO (ou Favoritos) -> tabela de RESULTADOS, cada etapa separada, com
    # fluxo de uma busca por invocação. `interactive()` acima
    # continua existindo pra uso direto/scriptável (`search -t album termo`);
    # isso aqui é só pro comando explícito `interactive`/`i`.
    # ==========================================================================
    _TYPE_MENU = {"Álbuns": "album", "Faixas": "track", "Artistas": "artist", "Playlists": "playlist"}
    _FAVORITE_PAGE_METHOD = {
        "album": "favorite_albums_page",
        "track": "favorite_tracks_page",
        "artist": "favorite_artists_page",
        "playlist": "favorite_playlists_page",
    }

    async def interactive_menu(self) -> bool:
        """Tela de tipo (Álbuns/Faixas/Artistas/Playlists/Favoritos) -> tela de
        termo (ou lista de favoritos) -> tabela de resultados. Ctrl+C/Esc em
        qualquer tela volta pra anterior; na tela de tipo, sai do modo.
        """
        any_ok = False
        while True:
            try:
                choice, _ = await _tui_select(
                    "MODO INTERATIVO -- O que você quer baixar?",
                    ["Álbuns", "Faixas", "Artistas", "Playlists", "Favoritos"],
                    is_multi=False,
                    item_category="filter",
                )
            except KeyboardInterrupt:
                return any_ok

            if choice == "Favoritos":
                ok = await self._interactive_favorites_menu()
            else:
                ok = await self._interactive_search_loop(self._TYPE_MENU[choice])
            if ok in (NAV_HOME, NAV_NEW_SEARCH):
                continue  # [m]/[n] nos resultados: volta ao menu inicial
            any_ok = any_ok or bool(ok)
            # Uma invocação interativa executa uma seleção/download. Não
            # reabra automaticamente o menu depois que a operação terminou.
            return any_ok

    async def _interactive_favorites_menu(self) -> bool | str:
        """Sub-tela: escolhe QUAL favorito (álbum/faixa/artista/playlist),
        busca a lista de uma vez (sem termo) e mostra a mesma tabela de
        resultados. Ctrl+C/Esc volta pro menu de tipo.
        """
        try:
            choice, _ = await _tui_select(
                "FAVORITOS -- Quais você quer explorar?",
                ["Álbuns", "Faixas", "Artistas", "Playlists"],
                is_multi=False,
                item_category="filter",
            )
        except KeyboardInterrupt:
            return False
        kind = self._TYPE_MENU[choice]
        method = getattr(self.api, self._FAVORITE_PAGE_METHOD[kind])
        limite = self._limite_busca()
        raw_items: list = []
        offset = 0
        try:
            # Pagina de 100 em 100 respeitando ``page.has_more``, até o
            # limite da busca -- antes era uma chamada só e a lista
            # parava na primeira página.
            while len(raw_items) < limite:
                page = await method(
                    limit=min(PAGINA_BUSCA, limite - len(raw_items)),
                    offset=offset,
                )
                if not page.items:
                    break
                raw_items.extend(e.get("item") if isinstance(e.get("item"), dict) else e for e in page.items)
                offset += len(page.items)
                if not page.has_more:
                    break
        except TidalDLException as exc:
            ui.error(f"Não deu pra buscar seus favoritos: {exc}")
            return False
        raw_items = raw_items[:limite]
        ok = await self._select_and_download(f"MEUS FAVORITOS: {choice}", kind, raw_items)
        return ok if ok in (NAV_HOME, NAV_NEW_SEARCH) else bool(ok)

    async def _interactive_search_loop(self, kind: str) -> bool | str:
        """Pede o termo (caixa de busca do núcleo, com histórico ↑/↓) e
        executa uma seleção nesta invocação.

        Ctrl+C/Esc cancela a tela atual; depois de uma seleção/download o
        controle volta ao chamador, em vez de reabrir o menu interativo.
        """
        from ultra_core.ui import HistoricoBusca

        from tidal_dl.ui.interactive_ui import tema_prompt_atual

        rotulo = {"album": "álbuns", "track": "faixas", "artist": "artistas", "playlist": "playlists"}[kind]
        # Modelo ↑/↓ do núcleo (dedup/limite) + persistência local simples
        # ao lado do config.ini (o núcleo não grava arquivo).
        historico = HistoricoBusca()
        arquivo_hist = os.path.join(get_config_paths()["config_path"], "search-history.txt")

        def _ler_termos() -> list[str]:
            try:
                with open(arquivo_hist, encoding="utf-8") as arquivo:
                    return [linha.strip() for linha in arquivo if linha.strip()]
            except OSError:
                return []

        termos = await executores.rodar("scan", _ler_termos)
        for termo in termos:
            historico.registrar(termo)

        class _HistoricoPT(History):
            """Adaptador prompt_toolkit sobre o HistoricoBusca do núcleo."""

            def load_history_strings(self):
                yield from reversed(termos)

            def store_string(self, string):
                historico.registrar(string)
                if string.strip() and (not termos or termos[-1] != string.strip()):
                    termos.append(string.strip())
                    del termos[:-50]
                    try:
                        os.makedirs(os.path.dirname(arquivo_hist), exist_ok=True)
                        with open(arquivo_hist, "w", encoding="utf-8") as arquivo:
                            arquivo.write("\n".join(termos) + "\n")
                    except OSError:
                        pass  # histórico é conforto, nunca bloqueia a busca

        from tidal_dl.ui import search_prompt

        hist_pt = _HistoricoPT()
        session: Optional[PromptSession[str]] = None
        prompt = FormattedText(
            [
                ("class:search_box_title", " 🔎 NOVA PESQUISA\n"),
                ("class:search_box_info", f"Buscando em: {rotulo}\n"),
                ("class:prompt_cursor", " ❯ "),
            ]
        )

        async def _prompt_simples() -> str:
            nonlocal session
            if session is None:
                session = PromptSession(history=hist_pt)
            return await session.prompt_async(
                prompt,
                style=tema_prompt_atual(),
                placeholder=FormattedText([("class:prompt_hint", "O que você está procurando?")]),
                show_frame=True,
            )

        any_ok = False
        while True:
            try:
                query = await search_prompt.ask_query(rotulo, _prompt_simples, history=hist_pt)
            except (EOFError, KeyboardInterrupt):
                return any_ok
            query = query.strip()
            if not query:
                continue
            items = await self.search(kind, query, limit=self._limite_busca(), report_truncation=True)
            if not items:
                ui.warn(f"Nada encontrado para: {query}")
                continue
            rotulo_tipo = {
                "album": "ÁLBUNS",
                "track": "FAIXAS",
                "artist": "ARTISTAS",
                "playlist": "PLAYLISTS",
            }.get(kind, "RESULTADOS")
            ok = await self._select_and_download(f'{rotulo_tipo} · RESULTADOS PARA "{query}"', kind, items)
            if ok == NAV_NEW_SEARCH:
                continue  # [n]: nova pesquisa do mesmo tipo
            if ok == NAV_HOME:
                return NAV_HOME  # [m]: menu inicial (interactive_menu reabre)
            any_ok = any_ok or bool(ok)
            return any_ok

    async def _select_and_download(self, title: str, kind: str, raw_items: list[dict]) -> bool | str:
        """Tabela de seleção (múltipla) a partir de uma lista já buscada
        (busca normal OU favoritos) + download do que for escolhido.

        Devolve True/False, ou a sentinela NAV_* quando a pessoa aperta
        n/m (quem chamou decide o fluxo); b baixa a discografia do artista
        do item focado, como o "voltar ao artista" do qobuz.
        """
        options = [self._search_option(kind, it) for it in raw_items]
        try:
            picks = await _tui_select(
                title, options, is_multi=True, item_category=kind, **self._seletor_kwargs()
            )
        except KeyboardInterrupt:
            ui.info("Cancelado.")
            return False
        if (
            isinstance(picks, tuple)
            and picks
            and isinstance(picks[0], str)
            and picks[0].startswith("__tidal_nav_")
        ):
            if picks[0] == NAV_ARTIST:
                if picks[1]:
                    return await self.download_from_id(picks[1], "artist")
                ui.warn("Este item não informa o artista.")
                return False
            return picks[0]
        if not picks:
            ui.info("Nada selecionado.")
            return False
        if not await self._perguntar_qualidade():
            return False
        ok = True
        for opt, _idx in picks:
            ok = await self._baixar_sem_abortar(opt["id"], kind) and ok
        return ok


def read_url_file(path: str) -> list[str]:
    """Lê URLs de um .txt (uma por linha; ``#`` comenta).

    ``utf-8-sig`` aceita o BOM do Bloco de Notas e ``errors="replace"``
    impede que um comentário em ANSI/cp1252 (arquivo salvo na locale
    do Windows) derrube a leitura com UnicodeDecodeError -- as URLs
    são ASCII e saem intactas.
    """
    urls = []
    with open(os.path.expanduser(path), encoding="utf-8-sig", errors="replace") as fh:
        for line in fh:
            line = line.split("#", 1)[0].strip()
            if line:
                urls.append(line)
    return urls
