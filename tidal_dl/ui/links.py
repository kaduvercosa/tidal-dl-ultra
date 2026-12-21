"""Painel de links clicáveis — ponte local até o ultra-core publicar.

PONTE TEMPORÁRIA: o ultra-core já mergeou o OSC 8 completo
(``hiperlink`` com terminador BEL/ST, ``esquema_link_seguro``,
``link_arquivo``, ``extrair_links``/``remover_osc8``), mas a versão
publicada no PyPI ainda não o traz. ``link_clicavel`` já delega ao
``hiperlink`` do núcleo quando ele existe; o retângulo ``LINKS``
continua local até o núcleo publicar a primitiva de painel — os
chamadores (inspect, login, ``inspect --abrir``) não mudam de
desenho, só de origem.

Desenho corrigido pelo dono (foto do qobuz PR #76, 2026-12-21): a URL
NUNCA vaza para fora do retângulo nem aumenta o painel. Ela quebra
visualmente dentro da caixa — cortada para a linha de baixo por causa
do retângulo, bordas intactas em todas as linhas — e continua sendo UM
link só: cada segmento visual sai envolvido no seu próprio OSC 8
apontando para a URI inteira, todos com o mesmo ``id`` (o parâmetro que
a especificação do OSC 8 define para ligar células do mesmo link), de
modo que clicar qualquer pedaço abre o endereço completo. Concatenar os
segmentos visíveis devolve a URL exata, sem quebra nem espaço inserido.

Topo, base, rótulos e segmentos têm exatamente a largura dos demais
painéis (teto 72, como o ``Painel`` do núcleo; no login, os 48 das
caixas do assistente) — nenhuma linha passa da caixa.

Sem cor/TTY (``--no-color``, ``NO_COLOR``, pipe, script) ou com o
espelho do modo Atalho ligado, não há clique para compensar — mesmo
fallback do qobuz-dl-ultra (PR #74): nada de retângulo; cada URL sai
INTEIRA numa linha só, fora do painel, com o rótulo na linha anterior,
pronta para copiar.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ultra_core.ui import terminal as _term
from ultra_core.ui.cor import NEGRITO, RESET
from ultra_core.ui.terminal import ESTILOS_CAIXA
from ultra_core.ui.texto import largura_celulas, quebrar_linhas, truncar

# Mesmo teto do Painel do núcleo (72 colunas): o LINKS tem a mesma
# largura dos painéis vizinhos do inspect.
_COLS_PADRAO = 72
_RECUO_URL = 2


@dataclass(frozen=True)
class UrlInteira:
    """URL interna de caixa: quebra visual dentro do retângulo, um link só.

    Usada por ``linhas_caixa_com_links``: a URL sai recuada e partida em
    segmentos visuais que cabem na caixa (bordas intactas, nada vaza),
    cada segmento clicável via OSC 8 para a URI inteira, todos com o
    mesmo ``id`` (ver topo do módulo).
    """

    url: str


def _url_limpa(url: Any) -> str:
    """URL pronta p/ OSC 8 e exibição: sem controle, sem espaço.

    Caractere de controle (ESC, BEL...) numa tag maliciosa quebraria a
    sequência OSC 8 e injetaria escape no terminal; espaço viraria quebra
    visual dentro do endereço. Controle sai, espaço vira ``%20``.
    """
    texto = str(url).strip()
    texto = "".join(c for c in texto if ord(c) >= 32 and ord(c) != 127)
    return texto.replace(" ", "%20")


def _eh_web(url: str) -> bool:
    """Só http/https vira clique: esquema não-web de tag alheia é texto."""
    return url.lower().startswith(("http://", "https://"))


def link_clicavel(
    texto: Any, url: Any, *, ativo: bool = True, id_link: str | None = None
) -> str:
    """``texto`` clicável via OSC 8 para ``url`` (ou texto puro, sem ``ativo``).

    ``id_link`` vira o parâmetro ``id=`` do OSC 8: segmentos visuais do
    mesmo link (a URL quebrada dentro do retângulo) carregam o mesmo id
    e a mesma URI inteira, então o terminal os trata como um link só e
    clicar qualquer pedaço abre o endereço completo. Destino fora de
    http/https nunca vira clique (arquivo inspecionado pode trazer
    ``file:``/esquema de app sob um rótulo de confiança). O terminador é
    BEL, como na especificação do OSC 8 (iTerm2/VTE); terminal sem
    OSC 8 consome a sequência e mostra só o texto.
    """
    destino = _url_limpa(url)
    if not ativo or not destino or not _eh_web(destino):
        return str(texto)
    # Núcleo com OSC 8 completo: a sequência sai de lá (terminador BEL,
    # como este painel sempre usou). A restrição a http/https continua
    # daqui: file:/mailto: do núcleo não viram clique a partir de tag
    # alheia. Sem a API nova, vale a montagem local idêntica.
    try:
        from ultra_core.ui import hiperlink as _hiperlink_nucleo

        hiperlink: Any = _hiperlink_nucleo
        # ``ativo`` já é a decisão de quem chama (painel com cor/TTY e
        # fora do espelho): o terminal-shim só impede o hiperlink de
        # desfazer a decisão relendo o estado global.
        class _TerminalAtivo:
            cor_ligada = True
            espelho = None

        return str(
            hiperlink(
                destino,
                str(texto),
                _TerminalAtivo(),
                identificador=id_link,
                terminador="bel",
            )
        )
    except TypeError:
        pass  # núcleo publicado sem terminador/esquema: fallback abaixo
    params = f"id={id_link}" if id_link else ""
    return f"\x1b]8;{params};{destino}\x07{texto}\x1b]8;;\x07"


def _segmentos(url: str, largura: int) -> list[str]:
    """Parte a URL em segmentos visuais de até ``largura`` células.

    Sem inserir nada: concatenar os segmentos devolve a URL exata.
    """
    largura = max(8, int(largura))
    segmentos: list[str] = []
    atual = ""
    for char in url:
        if atual and largura_celulas(atual + char) > largura:
            segmentos.append(atual)
            atual = char
        else:
            atual += char
    if atual:
        segmentos.append(atual)
    return segmentos or [""]


def _pode_clicar(term: Any) -> bool:
    """OSC 8 só com cor/TTY e fora do espelho do Atalho (texto puro)."""
    return bool(term.cor_ligada) and getattr(term, "espelho", None) is None


def largura_caixa_links(cols: int | None = None, *, terminal: Any = None) -> int:
    """Largura total do retângulo: a mesma dos painéis vizinhos.

    Sem ``cols``, o teto do ``Painel`` do núcleo (72); com ``cols``, o
    teto pedido (48 no login, igual às caixas do assistente). Nunca
    passa do terminal (``largura_caixa`` do núcleo: teto e terminal-1).
    """
    term = terminal if terminal is not None else _term.padrao
    return term.largura_caixa(_COLS_PADRAO if cols is None else cols)


def largura_interna_caixa(cols: int | None = None, *, terminal: Any = None) -> int:
    """Colunas úteis dentro do retângulo (total menos bordas e respiros)."""
    return largura_caixa_links(cols, terminal=terminal) - 4


def linhas_caixa_com_links(
    titulo: str,
    internas: Iterable[Any],
    *,
    cols: int | None = None,
    terminal: Any = None,
) -> list[str]:
    """Retângulo no estilo da caixa do núcleo, com URLs quebradas dentro.

    ``internas`` mistura linhas comuns (``str``: quebradas e alinhadas
    como na ``caixa`` do núcleo) e ``UrlInteira`` (URL recuada, partida
    em segmentos visuais dentro do retângulo, cada um OSC 8 para a URI
    inteira com o mesmo ``id`` — ver topo do módulo). Nenhuma linha
    passa da caixa: bordas intactas e largura igual à dos painéis
    vizinhos. É a montagem do painel ``LINKS`` e do painel ``COMMENT``
    do inspect.
    """
    term = terminal if terminal is not None else _term.padrao
    total = largura_caixa_links(cols, terminal=term)
    interno = total - 4
    estilo = ESTILOS_CAIXA.get(term.nome_estilo_caixa(), ESTILOS_CAIXA["round"])
    tl, tr, bl, br, h, v = estilo[0], estilo[1], estilo[2], estilo[3], estilo[4], estilo[5]
    borda = term.accent.escape
    reset = term.c(RESET)
    titulo_txt = f" {truncar(titulo, max(1, total - 6))} "
    falta = max(0, total - 3 - largura_celulas(titulo_txt))
    topo = (
        f"{borda}{tl}{h}{reset}{borda}{term.c(NEGRITO)}"
        f"{titulo_txt}{reset}{borda}{h * falta}{tr}{reset}"
    )
    saida = [topo]
    numero_link = 0
    for item in internas:
        if isinstance(item, UrlInteira):
            numero_link += 1
            url = _url_limpa(item.url)
            # Um link só, quebrado visualmente dentro do retângulo:
            # cada segmento leva OSC 8 para a URI inteira com o mesmo
            # id; bordas intactas e nenhuma linha além da caixa.
            for segmento in _segmentos(url, interno - _RECUO_URL):
                conteudo = " " * _RECUO_URL + link_clicavel(
                    segmento,
                    url,
                    ativo=_pode_clicar(term),
                    id_link=f"tdl-link-{numero_link}",
                )
                pad = " " * max(0, interno - largura_celulas(conteudo))
                saida.append(f"{borda}{v}{reset} {conteudo}{reset}{pad} {borda}{v}{reset}")
            continue
        texto = str(item)
        partes = quebrar_linhas(texto, interno) if largura_celulas(texto) > interno else [texto]
        for parte in partes:
            pad = " " * max(0, interno - largura_celulas(parte))
            saida.append(f"{borda}{v}{reset} {parte}{reset}{pad} {borda}{v}{reset}")
    saida.append(f"{borda}{bl}{h * (total - 2)}{br}{reset}")
    return saida


def emitir_caixa_com_links(
    titulo: str,
    internas: Iterable[Any],
    *,
    cols: int | None = None,
    lead: bool = False,
    sempre: bool = False,
) -> None:
    """Emite ``linhas_caixa_com_links`` numa escrita só (respeita ``--quiet``)."""
    linhas = linhas_caixa_com_links(titulo, internas, cols=cols)
    escrever = _term.padrao.emit_always if sempre else _term.padrao.emit
    escrever(("\n" if lead else "") + "\n".join(linhas) + "\n")


def _linhas_simples(pares: list[tuple[str, str]]) -> list[str]:
    """Sem OSC 8: rótulo e URL inteira numa linha só, copiável."""
    linhas: list[str] = []
    for indice, (rotulo, url) in enumerate(pares):
        if indice:
            linhas.append("")
        linhas.append(f"{rotulo.rstrip(':') or 'Link'}:")
        linhas.append(url)
    return linhas


def linhas_painel_links(
    links: Iterable[tuple[Any, Any]],
    *,
    titulo: str = "LINKS",
    cols: int | None = None,
    terminal: Any = None,
) -> list[str]:
    """O retângulo ``LINKS`` pronto (linhas com borda), sem escrever.

    ``links``: ``(rótulo legível, url)`` — ex.: ``("Faixa no Tidal", ...)``,
    ``("Faixa na Apple Music", ...)``. Rótulo em ``accent_color`` com ``:``
    na linha anterior, URL recuada na cor padrão quebrando visualmente
    dentro do retângulo (bordas intactas, nada vaza, painel não cresce)
    e um link só: cada segmento OSC 8 para a URI inteira, mesmo ``id``.
    Mesma largura dos painéis vizinhos. Sem link válido, devolve ``[]``
    (caixa vazia não existe neste desenho). Sem cor/TTY ou no espelho do
    Atalho, devolve as URLs inteiras em texto puro, fora do retângulo,
    prontas para copiar (igual ao qobuz).
    """
    term = terminal if terminal is not None else _term.padrao
    pares = [(str(rotulo).strip(), _url_limpa(url)) for rotulo, url in links]
    pares = [(rotulo, url) for rotulo, url in pares if url]
    if not pares:
        return []
    if not _pode_clicar(term):
        return _linhas_simples(pares)
    interno = largura_interna_caixa(cols, terminal=term)
    reset = term.c(RESET)
    internas: list[Any] = []
    for indice, (rotulo, url) in enumerate(pares):
        if indice:
            internas.append("")
        nome = rotulo.rstrip(":") or "Link"
        for parte in quebrar_linhas(f"{nome}:", interno):
            internas.append(f"{term.accent.escape}{parte}{reset}" if reset else parte)
        internas.append(UrlInteira(url))
    return linhas_caixa_com_links(titulo, internas, cols=cols, terminal=term)


def painel_links(
    links: Iterable[tuple[Any, Any]],
    *,
    titulo: str = "LINKS",
    cols: int | None = None,
    lead: bool = False,
    sempre: bool = False,
) -> None:
    """Emite o painel ``LINKS`` numa escrita só (respeita ``--quiet``).

    ``sempre=True`` ignora o ``--quiet`` (login e erro de abertura: o
    link é o passo obrigatório, como os menus do assistente). ``lead``
    põe um respiro antes, como o ``Painel.emit``. Sem cor/TTY ou no
    espelho do Atalho não há retângulo: cada URL sai inteira numa linha
    só, pronta para copiar, em qualquer chamador (inspect, login,
    ``--abrir``) — sem precisar pedir à parte.
    """
    pares = [(str(rotulo), _url_limpa(url)) for rotulo, url in links]
    linhas = linhas_painel_links(pares, titulo=titulo, cols=cols)
    if not linhas:
        return
    escrever = _term.padrao.emit_always if sempre else _term.padrao.emit
    escrever(("\n" if lead else "") + "\n".join(linhas) + "\n")


__all__ = [
    "UrlInteira",
    "emitir_caixa_com_links",
    "largura_caixa_links",
    "largura_interna_caixa",
    "linhas_caixa_com_links",
    "linhas_painel_links",
    "link_clicavel",
    "painel_links",
]
