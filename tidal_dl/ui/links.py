"""Painel de links clicáveis — ponte local até o ultra-core publicar.

PONTE TEMPORÁRIA: o ultra-core publicado (0.9.1) ainda não tem a primitiva
de painel de links do desenho aprovado (retângulo ``LINKS``, rótulo legível
e URL clicável). Quando o núcleo publicar a primitiva, apague este módulo e
troque ``ui.painel_links``/``ui.linhas_painel_links``/``ui.link_clicavel``
pela chamada do núcleo — os chamadores (inspect, login, ``inspect
--abrir``) não mudam de desenho, só de origem.

Por que a URL sai numa LINHA LÓGICA ÚNICA dentro do retângulo, sem
segmentar: o clique tem dois mecanismos e os dois exigem a URL inteira
sem quebra no meio.

- Terminal com OSC 8 (iTerm2, kitty, WezTerm...): o span clicável é o
  texto entre ``ESC ] 8 ;; URL BEL`` e ``ESC ] 8 ;; BEL``; aqui a URL
  inteira é um span só, então qualquer ponto dela — mesmo depois da
  quebra visual do terminal — abre o endereço completo.
- a-Shell (iPhone/iPad): não há suporte a OSC 8 documentado (não consta
  na lista de adoção do OSC 8); o que ele faz é detectar a URL no texto
  da saída e abrir com um toque ("direct opening of URLs in terminal
  output"). Segmentar a URL em linhas da caixa, com borda e quebra entre
  os trechos, fazia o detector enxergar só o primeiro trecho — o clique
  abria o endereço cortado/indisponível (foto do dono, 2026-12-21). Com
  a URL numa linha lógica só, o detector vê o endereço inteiro mesmo
  quando o terminal a quebra visualmente na tela estreita.

O preço é visual e assumido no desenho aprovado: a linha da URL pode
passar da largura da caixa (o terminal a envolve) e, nesse caso, ela não
leva a borda direita — a borda apareceria solta depois da quebra. Topo,
base, rótulos e linhas em branco têm exatamente a largura dos demais
painéis (teto 72, como o ``Painel`` do núcleo; no login, os 48 das
caixas do assistente). URL que cabe sai com borda direita alinhada.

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
    """Linha interna de caixa que é uma URL em linha lógica única.

    Usada por ``linhas_caixa_com_links``: a URL sai recuada, sem
    segmentar, clicável via OSC 8 quando o terminal permite e inteira
    no texto para o detector de URL do a-Shell (ver topo do módulo).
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


def link_clicavel(texto: Any, url: Any, *, ativo: bool = True) -> str:
    """``texto`` clicável via OSC 8 para ``url`` (ou texto puro, sem ``ativo``).

    Destino fora de http/https nunca vira clique (arquivo inspecionado
    pode trazer ``file:``/esquema de app sob um rótulo de confiança).
    O terminador é BEL, como na especificação do OSC 8 (iTerm2/VTE);
    terminal sem OSC 8 consome a sequência e mostra só o texto — e no
    a-Shell quem clica é o detector de URL sobre o texto visível.
    """
    destino = _url_limpa(url)
    if not ativo or not destino or not _eh_web(destino):
        return str(texto)
    return f"\x1b]8;;{destino}\x07{texto}\x1b]8;;\x07"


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
    """Retângulo no estilo da caixa do núcleo, com URLs em linha única.

    ``internas`` mistura linhas comuns (``str``: quebradas e alinhadas
    como na ``caixa`` do núcleo) e ``UrlInteira`` (URL recuada numa
    linha lógica só, sem segmentar — ver topo do módulo). É a montagem
    do painel ``LINKS`` e do painel ``COMMENT`` do inspect, que têm a
    mesma largura dos demais painéis.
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
    for item in internas:
        if isinstance(item, UrlInteira):
            url = _url_limpa(item.url)
            conteudo = " " * _RECUO_URL + link_clicavel(url, url, ativo=_pode_clicar(term))
            if largura_celulas(conteudo) <= interno:
                pad = " " * (interno - largura_celulas(conteudo))
                saida.append(f"{borda}{v}{reset} {conteudo}{reset}{pad} {borda}{v}{reset}")
            else:
                # Linha lógica única mais larga que a caixa: o terminal
                # envolve visualmente e o clique (OSC 8 ou detector do
                # a-Shell) continua vendo a URL inteira. Sem borda
                # direita aqui: ela cairia solta depois da quebra.
                saida.append(f"{borda}{v}{reset} {conteudo}{reset}")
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
    na linha anterior, URL recuada na cor padrão em linha lógica única
    (clicável inteira via OSC 8 e pelo detector do a-Shell, mesmo
    quebrando visualmente). Mesma largura dos painéis vizinhos. Sem link
    válido, devolve ``[]`` (caixa vazia não existe neste desenho). Sem
    cor/TTY ou no espelho do Atalho, devolve as URLs inteiras em texto
    puro, fora do retângulo, prontas para copiar (igual ao qobuz).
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
