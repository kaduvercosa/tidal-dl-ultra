"""Painel de links clicáveis (OSC 8) — ponte local até o ultra-core publicar.

PONTE TEMPORÁRIA: o ultra-core publicado (0.9.1) ainda não tem a primitiva
de painel de links do desenho aprovado (retângulo ``LINKS``, rótulo legível
e URL clicável via OSC 8). Quando o núcleo publicar a primitiva, apague
este módulo e troque ``ui.painel_links``/``ui.linhas_painel_links``/
``ui.link_clicavel`` pela chamada do núcleo — os chamadores (inspect,
login, ``inspect --abrir``) não mudam de desenho, só de origem.

Por que não ``Painel.kv``/``caixa`` direto: a caixa do núcleo parte token
longo por células e inseriria borda/espaço no meio da URL. Aqui a URL é
partida ANTES, em trechos que cabem na largura interna; cada trecho sai
envolvido no seu próprio OSC 8 apontando para a URL inteira. O link é um
só (linha lógica única): quebra só visualmente, sem quebra nem espaço
dentro da URL, e qualquer trecho clicado abre o endereço completo.
Concatenar os trechos visíveis devolve a URL exata.

Sem cor/TTY (``--no-color``, ``NO_COLOR``, pipe, script) ou com o
espelho do modo Atalho ligado, não há clique para compensar a quebra
-- mesmo fallback do qobuz-dl-ultra (PR #74): nada de retângulo com a
URL segmentada dentro (copiar pegaria só um pedaço, com bordas no
meio); cada URL sai INTEIRA numa linha só, fora do painel, com o
rótulo na linha anterior, pronta para copiar. Com OSC 8, o painel
segmentado clicável continua como acima.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from ultra_core.ui import terminal as _term
from ultra_core.ui.cor import RESET
from ultra_core.ui.texto import largura_celulas, quebrar_linhas

# Mesmo teto do Painel/apresentação do núcleo (72 colunas).
_COLS_PADRAO = 72
_RECUO_URL = 2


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


def link_clicavel(texto: Any, url: Any, *, ativo: bool = True) -> str:
    """``texto`` clicável via OSC 8 para ``url`` (ou texto puro, sem ``ativo``).

    Destino fora de http/https nunca vira clique (arquivo inspecionado
    pode trazer ``file:``/esquema de app sob um rótulo de confiança).
    """
    destino = _url_limpa(url)
    if not ativo or not destino or not _eh_web(destino):
        return str(texto)
    return f"\x1b]8;;{destino}\x07{texto}\x1b]8;;\x07"


def _trechos(url: str, largura: int) -> list[str]:
    """Parte a URL em trechos de até ``largura`` células, sem inserir nada."""
    largura = max(8, int(largura))
    trechos: list[str] = []
    atual = ""
    for char in url:
        if atual and largura_celulas(atual + char) > largura:
            trechos.append(atual)
            atual = char
        else:
            atual += char
    if atual:
        trechos.append(atual)
    return trechos or [""]


def _pode_clicar(term: Any) -> bool:
    """OSC 8 só com cor/TTY e fora do espelho do Atalho (texto puro)."""
    return bool(term.cor_ligada) and getattr(term, "espelho", None) is None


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
    ``("Faixa na Apple Music", ...)``. Rótulo em ``accent_color`` com ``:``,
    URL recuada na cor padrão, clicável trecho a trecho. Sem link válido,
    devolve ``[]`` (caixa vazia não existe neste desenho). Sem OSC 8
    (sem cor/TTY ou espelho do Atalho), devolve as URLs inteiras em
    texto puro, fora do retângulo: sem o clique, segmentar dentro da
    caixa só dificultaria copiar o endereço (igual ao qobuz).
    """
    term = terminal if terminal is not None else _term.padrao
    pares = [(str(rotulo).strip(), _url_limpa(url)) for rotulo, url in links]
    pares = [(rotulo, url) for rotulo, url in pares if url]
    if not pares:
        return []
    if not _pode_clicar(term):
        return _linhas_simples(pares)
    largura_cols = _COLS_PADRAO if cols is None else cols
    interno = term.largura_caixa(largura_cols) - 4
    reset = term.c(RESET)
    internas: list[str] = []
    for indice, (rotulo, url) in enumerate(pares):
        if indice:
            internas.append("")
        nome = rotulo.rstrip(":") or "Link"
        for parte in quebrar_linhas(f"{nome}:", interno):
            internas.append(f"{term.accent.escape}{parte}{reset}" if reset else parte)
        for trecho in _trechos(url, interno - _RECUO_URL):
            internas.append(" " * _RECUO_URL + link_clicavel(trecho, url, ativo=_pode_clicar(term)))
    return term.caixa(str(titulo), internas, cols=largura_cols)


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
    põe um respiro antes, como o ``Painel.emit``. Sem OSC 8 (sem
    cor/TTY ou espelho do Atalho) não há retângulo: cada URL sai
    inteira numa linha só, pronta para copiar, em qualquer chamador
    (inspect, login, ``--abrir``) -- sem precisar pedir à parte.
    """
    pares = [(str(rotulo), _url_limpa(url)) for rotulo, url in links]
    linhas = linhas_painel_links(pares, titulo=titulo, cols=cols)
    if not linhas:
        return
    escrever = _term.padrao.emit_always if sempre else _term.padrao.emit
    escrever(("\n" if lead else "") + "\n".join(linhas) + "\n")


__all__ = ["link_clicavel", "linhas_painel_links", "painel_links"]
