"""Terminal do tidal-dl-ultra: fachada sobre ``ultra_core.ui.terminal``.

Fase 4 do núcleo compartilhado: mensagens ``[+]/[!]/[*]/[-]``, caixas
coloridas com ``accent_color`` (``box``/``emit_box``/``header``/
``Painel``/``summary``/``summary_downloads``), árvore de downloads
(``renderer.bloco_faixa``/``begin_track_view``, índice ``01/15``),
fallback ASCII sem Unicode e quebra por células são TODOS o desenho
único do ultra-core -- o mesmo do qobuz-dl-ultra. Com o núcleo do
PR #137, o espaçamento é o contrato do renderer: um branco entre a
seção do Booklet e o primeiro ``Baixando``, nenhum branco interno ou
entre blocos de faixa, painel com um branco antes/depois, paralelo
sem ordenação de exibição e linha viva única após 5 s. Este módulo só
traduz o que é do programa:

- o accent inicial vem do ``config.ini`` (``tidal_dl.color`` lê 1x no
  import; a CLI reconfigura com o settings carregado);
- estilo/teto de caixa vêm das envs do tidal (``TIDAL_DL_BOX`` /
  ``TIDAL_DL_BOX_WIDTH``, espelho das ``QOBUZ_DL_BOX*`` do qobuz);
- a apresentação de uma operação (tags/lyrics retroativos, manutenção,
  sync, config...) é o desenho único de ``ultra_core.ui.apresentacao``
  (painel com conteúdo, pares ``rótulo: valor`` com o rótulo em accent,
  legenda de cores, bloco por item, resumo explicado): ``ui.apresentacao()``
  devolve as primitivas ligadas a este terminal e os comandos montam os
  blocos com elas -- nada de caixa-título vazia + pares soltos;
- o painel ``LINKS`` clicável é ponte local (``tidal_dl/ui/links.py``)
  até o ultra-core publicar a primitiva: URL quebrando visualmente
  dentro do retângulo (bordas intactas, nada vaza, painel não cresce),
  um link só com cada segmento OSC 8 para a URI inteira e mesmo ``id``,
  na mesma largura dos painéis vizinhos; a mesma montagem serve ao
  painel ``COMMENT`` destrinchado do inspect.

Uso continua o de sempre::

    from tidal_dl import ui
    ui.ok("Álbum baixado")          # [+] verde
    ui.header("ÁLBUM", [("Título", titulo), ("Modo", modo)])
    ui.configure(quiet=..., verbose=..., color=..., accent=settings.accent_color)
"""

from __future__ import annotations

import contextlib
import inspect
import logging
import os
import sys
from collections.abc import Iterator
from typing import Any

from ultra_core.ui import terminal as _term
from ultra_core.ui.apresentacao import (
    Apresentacao,
    BlocoItem,
    DiffCampo,
    ItemResumo,
    LinhaResumo,
    Par,
    colorir_rotulo,
    juntar_blocos,
)
from ultra_core.ui.cor import RESET
from ultra_core.ui.terminal import Painel, TerminalUI
from ultra_core.ui.texto import (
    largura_celulas,
    preencher,
    quebrar_linhas,
    truncar,
)

try:  # ultra-core #137: renderer único (clone desencontrado cai na ponte)
    from ultra_core.ui.emissor import EmissorOrdenado
    from ultra_core.ui.renderer import Bloco, Renderer, TipoBloco
except Exception:  # núcleo publicado anterior ao renderer
    Bloco = None
    EmissorOrdenado = None
    Renderer = None
    TipoBloco = None

from tidal_dl.ui.color import ACCENT
from tidal_dl.ui.links import (
    UrlInteira,
    emitir_caixa_com_links,
    largura_interna_caixa,
    linhas_caixa_com_links,
    linhas_painel_links,
    link_clicavel,
    painel_links,
)

# A instância padrão do núcleo é o terminal do programa inteiro: um lock,
# um estado (quiet/verbose/cor/unicode/largura), uma árvore por tarefa.
padrao = _term.padrao
print_lock = _term.print_lock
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


def _tem_renderer() -> bool:
    """Núcleo #137 de verdade: renderer + vista com título + blocos."""
    if Renderer is None or Bloco is None or TipoBloco is None:
        return False
    if not hasattr(padrao, "emitir_blocos") or not hasattr(padrao, "limpar_linha_viva"):
        return False
    try:
        return "titulo" in inspect.signature(padrao.begin_track_view).parameters
    except (TypeError, ValueError):
        return False


TEM_RENDERER = _tem_renderer()
# O renderer adota o terminal padrão já configurado: um lock, um
# estado e um slot vivo só. ``None`` em núcleo publicado antigo --
# quem chama usa ``bloco_faixa``/``emitir_blocos`` da fachada, que
# caem nas pontes equivalentes sem quebrar o clone desencontrado.
renderer: Any = Renderer(padrao) if TEM_RENDERER else None


def _limpar_viva_demora() -> None:
    """Apaga a linha viva da demora antes de uma linha permanente.

    A viva mora no stderr sem ``\n`` (vigia local do tidal); sem
    limpar, o print permanente cola no fim dela e as duas viram uma
    linha física só. A espera continua registrada e redesenha no
    tick seguinte, abaixo da permanente: uma linha transitória só,
    com flush, sem spam. Ponte local: o terminal do núcleo publicado
    ainda não limpa o vigia do programa (só o do próprio núcleo,
    silenciado aqui).
    """
    mod = sys.modules.get("tidal_dl.auxiliares.demora")
    if mod is not None:
        mod.limpar_linha_viva()
    _limpar_viva_etapa_stderr()


# Viva de etapa no stderr: só quando o stdout não é TTY mas o
# stderr é (a-Shell/redirecionamento parcial). O núcleo, sem stdout
# TTY, degradava a viva p/ linha permanente a cada atualização --
# ela aparecia pulando de linha. Aqui ela atualiza/some na mesma
# linha física do stderr e a permanente seguinte ocupa o lugar
# dela (a limpeza acima roda antes de todo emit/step_inline).
_viva_etapa_stderr = {"ativa": False}


def _limpar_viva_etapa_stderr() -> None:
    if not _viva_etapa_stderr["ativa"]:
        return
    _viva_etapa_stderr["ativa"] = False
    try:
        sys.stderr.write("\r\033[K")
        sys.stderr.flush()
    except Exception:
        pass


def _barra_ativa() -> bool:
    mod = sys.modules.get("tidal_dl.auxiliares.demora")
    barra = getattr(mod, "barra_ativa", None) if mod is not None else None
    try:
        return bool(barra()) if barra is not None else False
    except Exception:
        return False


# Toda linha permanente do terminal (emit/emit_always/step_inline e
# quem monta sobre eles: caixas, árvore, apresentação, painel) passa
# por estes três métodos da instância padrão -- envolver só eles
# cobre a fachada inteira sem tocar chamador nenhum.
_ultima_linha_download = {"texto": ""}

for _nome_metodo in ("emit", "emit_always", "step_inline"):
    _metodo_original = getattr(padrao, _nome_metodo)

    def _envolver(original: Any, nome: str = "") -> Any:
        def _com_limpeza(*args: Any, **kwargs: Any) -> Any:
            # Barra de progresso dona da linha física: a viva de
            # etapa (inclusive a vigia de faixa do renderer, que
            # chama step_inline direto no terminal) não desenha por
            # cima dela -- alternavam na mesma linha e a tela
            # pulava a cada redesenho. Quem avisa a pausa durante a
            # barra é o postfix ``sem dados`` dela, como na demora.
            if nome == "step_inline" and _barra_ativa():
                return None
            _limpar_viva_demora()
            texto = str(args[0]) if args else ""
            # Ponte só p/ núcleo anterior ao #137: lá o branco após
            # Tracklist/Capa era suprimido localmente. No renderer o
            # respiro é do núcleo (1 branco Booklet -> 1º Baixando,
            # nenhum entre blocos) e suprimir aqui quebraria o
            # contrato aprovado.
            if (
                not TEM_RENDERER
                and not texto.strip()
                and (
                    "Tracklist" in _ultima_linha_download["texto"]
                    or "Capa salva" in _ultima_linha_download["texto"]
                )
            ):
                return None
            if texto.strip():
                _ultima_linha_download["texto"] = texto.strip().splitlines()[-1]
            return original(*args, **kwargs)

        return _com_limpeza

    setattr(padrao, _nome_metodo, _envolver(_metodo_original, _nome_metodo))
del _nome_metodo, _metodo_original

# Painel com exatamente um respiro antes e um depois, nos dois núcleos:
# o publicado (0.10.6) já põe a linha em branco depois da caixa; o novo
# tirou esse respiro do ``emit_box`` (quem emite o bloco seguinte poria
# o dele), e a linha seguinte do download (``Capa salva``) colava na
# borda. ``separator()`` só emite se a última linha não foi em branco,
# então no núcleo antigo é no-op e no novo devolve o respiro único --
# sem branco duplo em nenhum dos dois. Vale p/ header, painel do
# inspect (``lead=False`` em sequência) e caixa solta, pois todos
# passam pelo ``emit_box`` da instância padrão.
_emit_box_original = padrao.emit_box


_separator_original = padrao.separator


def _emit_box_com_respiro(*args: Any, **kwargs: Any) -> Any:
    resultado = _emit_box_original(*args, **kwargs)
    if kwargs.get("always"):
        if not getattr(padrao, "_ultima_linha_vazia", False):
            padrao.emit_always("")
    else:
        _separator_original()
    return resultado


if not TEM_RENDERER:
    object.__setattr__(padrao, "emit_box", _emit_box_com_respiro)


# Ponte p/ núcleo anterior ao #135: o prefixo de separação da
# primeira saída da faixa (branco entre blocos) não entra; no núcleo
# #135+ o método já devolve vazio e isto é equivalente.
def _sem_prefixo_inicial_faixa(texto: Any) -> str:
    vista = padrao._vista.get() if hasattr(padrao, "_vista") else None
    if vista is not None and str(texto):
        object.__setattr__(vista, "saida_iniciada", True)
        object.__setattr__(vista, "separada_do_anterior", True)
    return ""


if not TEM_RENDERER and hasattr(padrao, "_prefixo_inicial_faixa"):
    object.__setattr__(padrao, "_prefixo_inicial_faixa", _sem_prefixo_inicial_faixa)

# Espaçamento central é do ultra-core (#137: renderer único). As
# pontes acima só cobrem clone com núcleo anterior; no núcleo novo
# quem decide branco/respiro é o renderer/terminal, sem monkeypatch
# local de espaçamento.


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
    if isinstance(kwargs.get("accent"), str):
        # Nome de cor básico vale (e é aplicado); inválido cai na cor
        # padrão com aviso -- o núcleo só entende R;G;B.
        from tidal_dl.configuracao.accent import resolver_accent

        kwargs["accent"] = resolver_accent(kwargs["accent"])
    if color is not None:
        kwargs.setdefault("cor", color)
    if quiet is not None:
        kwargs["quiet"] = quiet
    if verbose is not None:
        kwargs["verbose"] = verbose
    if unicode is not None:
        kwargs["unicode"] = unicode
    _term.configure(**kwargs)
    if "accent" in kwargs:
        # Rótulo do aviso de demora na mesma accent_color do resto.
        from tidal_dl.auxiliares.demora import configurar_demora

        # Sem avisos de espera no meio da saída: no terminal, só a linha
        # viva transitória quando a demora já parece travamento. Em
        # pipe/log (sem linha viva) resta um aviso aos 60 s.
        terminal = bool(getattr(sys.stderr, "isatty", lambda: False)())
        configurar_demora(
            accent=padrao.accent,
            limiar_viva=30.0,
            limiar_conhecida=30.0,
            limiar_permanente=float("inf") if terminal else 60.0,
        )


def is_quiet() -> bool:
    """True quando --quiet está ativo (barras de progresso também calam)."""
    return bool(padrao.quiet)


def is_verbose() -> bool:
    return bool(padrao.verbose)


def _atalho_mod() -> Any:
    """Módulo do modo Atalho se já carregado (sem importar: sem ciclo)."""
    return sys.modules.get("tidal_dl.auxiliares.atalho")


def _suprimir_atalho(texto: Any = "", *, registrar: bool = False) -> bool:
    """True se a escrita intermediária deve calar no modo Atalho.

    Determinação (2026-12-24): o resultado devolvido ao Atalho é só o
    resumo total da fila -- progresso/barras/caixas/JSON/logs e
    avisos/erros do caminho não atravessam, mesmo com ``quiet`` desligado
    por outra via (delegado no processo, estado temporário, -v). O texto
    ainda espelha p/ o banner (etapa) e, quando é aviso/erro, é recolhido
    p/ dobrar no resumo com o motivo real. Fora do Atalho, nada muda.
    """
    mod = _atalho_mod()
    if mod is None or not mod.coletando() or mod.emitindo_final():
        return False
    ativo = mod.ativo()
    if ativo is not None:
        ativo.espelhar(texto)
    if registrar:
        mod.registrar_pendente(texto)
    return True


def atalho_ativo() -> bool:
    """True durante comando de download em modo Atalho (coleta/ativo)."""
    mod = _atalho_mod()
    return bool(mod is not None and mod.coletando())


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


def emit(texto: Any = "", end: str = "\n") -> None:
    if not _suprimir_atalho(texto):
        _term.emit(texto, end=end)


def emit_always(texto: Any = "", end: str = "\n") -> None:
    # No Atalho, emit_always intermediário (letra, destino fallback,
    # progress-json) cala e o relevante é recolhido p/ o resumo. O resumo
    # final sai marcado como emissão final, então não é suprimido.
    if not _suprimir_atalho(texto, registrar=True):
        _term.emit_always(texto, end=end)


def emit_json(dados: Any) -> None:
    if not _suprimir_atalho(""):
        _term.emit_json(dados)


def emit_wrapped(linha: Any, cols: int | None = None) -> None:
    if not _suprimir_atalho(linha):
        _term.emit_wrapped(linha, cols=cols)


def separator() -> None:
    if not _suprimir_atalho(""):
        _term.separator()


def blank() -> None:
    if not _suprimir_atalho(""):
        _term.blank()


def step_inline(mensagem: Any) -> None:
    """Etapa viva no slot único: atualiza/some na mesma linha.

    Com stdout TTY é o renderer do núcleo. Sem stdout TTY mas com
    stderr TTY, desenha no stderr sem avançar (o núcleo degradava
    p/ permanente a cada tick e a viva pulava de linha); a
    permanente seguinte limpa e ocupa o lugar dela. Sem nenhum
    TTY (pipe/log), nada de transitória: só permanente, como a
    demora. Com barra ativa, a barra é a viva (postfix avisa).
    """
    if _suprimir_atalho(mensagem) or padrao.quiet or _barra_ativa():
        return
    try:
        stdout_tty = bool(sys.stdout.isatty())
    except Exception:
        stdout_tty = False
    if stdout_tty:
        _term.step_inline(mensagem)
        return
    try:
        stderr_tty = bool(sys.stderr.isatty())
    except Exception:
        stderr_tty = False
    if not stderr_tty:
        return
    _limpar_viva_demora()
    try:
        import os as _os

        largura = _os.get_terminal_size(sys.stderr.fileno()).columns
    except Exception:
        largura = padrao.raw_width()
    texto = f"[*] {mensagem}"
    limite = max(8, largura - 1)
    if largura_celulas(texto) > limite:
        texto = truncar(texto, limite)
    try:
        sys.stderr.write("\r\033[K" + texto)
        sys.stderr.flush()
        _viva_etapa_stderr["ativa"] = True
    except Exception:
        _viva_etapa_stderr["ativa"] = False


format_index = _term.format_index
index_from_meta = _term.index_from_meta
set_track_index = _term.set_track_index
reset_track_index = _term.reset_track_index
end_track_view = _term.end_track_view


def begin_track_view(parallel: bool = False, titulo: Any = None) -> Any:
    """Abre a vista da faixa; ``titulo`` nomeia a viva de espera (#137).

    Clone com núcleo antigo não conhece ``titulo=``: o título é só
    descartado lá, sem quebrar o download (a largada continua saindo
    pelo ``progress`` de sempre).
    """
    if TEM_RENDERER:
        return padrao.begin_track_view(parallel=parallel, titulo=titulo)
    return padrao.begin_track_view(parallel=parallel)


class _FaixaFachada:
    """Superfície da faixa com o gate do Atalho, nos dois núcleos.

    O renderer abre a vista (espaçamento/viva/coerência do núcleo),
    mas ``concluir``/ramos passam pela fachada p/ o intermediário
    calar no Atalho -- o ``FaixaRenderer`` cru chamaria o terminal
    direto e vazaria o bloco p/ o resultado do Atalho.
    """

    def baixando(self, mensagem: Any) -> None:
        progress(mensagem)

    def etapa(self, mensagem: Any) -> None:
        step_inline(mensagem)

    def anotar_ramo(self, rotulo: str, *itens: Any) -> None:
        anotar_ramo(rotulo, *itens)

    def letras(self, mensagem: Any) -> None:
        lyrics(mensagem)

    def audio_transferido(self, mensagem: Any) -> None:
        done(mensagem)

    def existente(self, mensagem: Any) -> None:
        skip(mensagem)

    def concluir(self, titulo: Any, sucesso: bool = True) -> None:
        finish_track_view(titulo, sucesso)


@contextlib.contextmanager
def bloco_faixa(indice: str | None = None, *, paralelo: bool = False, titulo: Any = None) -> Iterator[Any]:
    """Bloco de uma faixa pelo renderer único (#137), sem ordenar.

    No paralelo, ``Baixando``/``Concluído`` saem à medida que
    acontecem, com flush; só a coerência da mesma faixa é garantida
    pelo núcleo. ``titulo`` alimenta a linha viva de espera após 5 s.
    Sem renderer (núcleo publicado antigo), a ponte abre a vista
    antiga com o mesmo índice e devolve a mesma superfície.
    """
    if renderer is not None:
        with renderer.bloco_faixa(indice, paralelo=paralelo, titulo=titulo):
            yield _FaixaFachada()
        return
    token_indice = set_track_index(indice)
    token_vista = begin_track_view(parallel=paralelo, titulo=titulo)
    try:
        yield _FaixaFachada()
    finally:
        end_track_view(token_vista)
        reset_track_index(token_indice)


def bloco_painel(conteudo: Any) -> Any:
    """Bloco de painel do renderer (1 branco antes/depois); ponte: lista."""
    return Bloco.painel(conteudo) if TEM_RENDERER else conteudo


def bloco_secao(conteudo: Any) -> Any:
    """Bloco de seção do renderer (1 branco entre seções); ponte: lista."""
    return Bloco.secao(conteudo) if TEM_RENDERER else conteudo


def emitir_blocos(*blocos: Any, sempre: bool = False) -> None:
    """Emite blocos com o respiro do renderer e o gate do Atalho.

    Painel/seção/faixa decidem o branco pelo tipo; quem chama não
    põe ``blank``/``separator`` próprio. Sem renderer, cai na
    apresentação antiga (um respiro entre blocos, como sempre foi).
    """
    if _suprimir_atalho(""):
        return
    _limpar_viva_demora()
    if renderer is not None:
        renderer.emitir(*blocos, sempre=sempre)
        return
    apresentacao().emitir(*blocos, sempre=sempre)


def emissor_ordenado(
    grupos: Any,
    *,
    emitir: Any = None,
    linha_viva: Any = None,
    limpar_viva: Any = None,
    **kwargs: Any,
) -> Any:
    """``EmissorOrdenado`` do núcleo (ordenação é só do ``tags``).

    Sem ``emitir`` próprio, usa o renderer (blocos + viva do slot
    único). Com ``emitir`` do programa (gate do Atalho, viva rica do
    ``tags``, flush/BrokenPipe), o emissor só ordena/bufferiza e quem
    escreve é o programa -- painel do grupo pode ser um sentinela que
    o ``emitir`` resolve na hora da emissão (gênero/capa do primeiro
    item). ``None`` sem renderer: quem chama mantém o buffer ordenado
    local como ponte p/ núcleo antigo, com o mesmo desenho final.
    """
    if renderer is None or EmissorOrdenado is None:
        return None
    if emitir is None and linha_viva is None and limpar_viva is None:
        return renderer.emissor_ordenado(grupos, **kwargs)
    return EmissorOrdenado(
        grupos,
        emitir=emitir if emitir is not None else (lambda bloco: emitir_blocos(bloco)),
        linha_viva=linha_viva,
        limpar_viva=limpar_viva,
        **kwargs,
    )


def finish_track_view(title: Any, success: bool) -> None:
    # Bloco atômico do paralelo (e o └─ do sequencial) é progresso
    # intermediário: no Atalho só o banner/resumo falam, mesmo quando o
    # bloco sairia em --quiet por erro de letra.
    if not _suprimir_atalho(title):
        _term.finish_track_view(title, success)


def anotar_ramo(rotulo: str, *itens: Any) -> None:
    if not _suprimir_atalho(rotulo):
        _term.anotar_ramo(rotulo, *itens)


tagged_lines = _term.tagged_lines


def _colorir_comandos(mensagem: Any) -> Any:
    """Comando entre crases em accent (`` `tidal-dl login` ``), resto padrão.

    É a regra do Eduardo nas mensagens soltas: o comando sugerido nunca
    sai sem cor e a explicação nunca sai colorida. Sem cor ligada (ou
    texto que já tem ANSI), a mensagem volta intacta.
    """
    texto = str(mensagem)
    if "\x1b[" in texto or not padrao.cor_ligada or "`" not in texto:
        return mensagem
    import re

    def _trocar(m: Any) -> str:
        conteudo = m.group(1)
        if conteudo.startswith(("tidal-dl", "tdl ", "--", "pip ", "python3 ")):
            return f"{padrao.accent.escape}{conteudo}{c(RESET)}"
        return m.group(0)

    return re.sub(r"`([^`]+)`", _trocar, texto)


def ok(mensagem: Any) -> None:
    if not _suprimir_atalho(mensagem):
        _term.ok(_colorir_comandos(mensagem))


def warn(mensagem: Any) -> None:
    # Aviso intermediário não atravessa p/ o resultado do Atalho: é
    # recolhido e dobrado no resumo (motivo relevante preservado).
    if not _suprimir_atalho(mensagem, registrar=True):
        _term.warn(_colorir_comandos(mensagem))


def error(mensagem: Any) -> None:
    if not _suprimir_atalho(mensagem, registrar=True):
        _term.error(_colorir_comandos(mensagem))


def info(mensagem: Any) -> None:
    if not _suprimir_atalho(mensagem):
        _term.info(_colorir_comandos(mensagem))


def skip(mensagem: Any) -> None:
    # "Já existe" sairia mesmo em --quiet no núcleo; no Atalho a pulada
    # já entra nas contas do resumo.
    if not _suprimir_atalho(mensagem):
        _term.skip(_colorir_comandos(mensagem))


def detail(mensagem: Any, indent: int = 4) -> None:
    if not _suprimir_atalho(mensagem):
        _term.detail(_colorir_comandos(mensagem), indent=indent)


def debug(mensagem: Any) -> None:
    if not _suprimir_atalho(mensagem):
        _term.debug(mensagem)


def rule(char: str | None = None, cols: int | None = None) -> None:
    if not _suprimir_atalho(""):
        _term.rule(char, cols)


def progress(mensagem: Any) -> None:
    if not _suprimir_atalho(mensagem):
        _term.progress(mensagem)


def search(mensagem: Any) -> None:
    if not _suprimir_atalho(mensagem):
        _term.search(mensagem)


def done(mensagem: Any) -> None:
    if not _suprimir_atalho(mensagem):
        _term.done(mensagem)


def lyrics(mensagem: Any) -> None:
    if not _suprimir_atalho(mensagem):
        _term.lyrics(mensagem)


faint = _term.faint
dim = _term.dim
tail = _term.tail
join_meta = _term.join_meta
box_style_name = _term.box_style_name
box_width = _term.box_width
box = _term.box


def emit_box(*args: Any, **kwargs: Any) -> None:
    if not _suprimir_atalho(args[0] if args else ""):
        _term.emit_box(*args, **kwargs)


def header(
    kind: Any,
    rows: Any,
    cols: int | None = None,
    fit: bool = False,
    lead: bool = True,
) -> None:
    """Cabeçalho do núcleo, sem truncar rótulo em tela estreita.

    Em 40 colunas (iPhone/a-Shell) a coluna de rótulos do núcleo tem
    teto de metade da caixa e ``QUALIDADE DO PLAYBACK`` saía
    ``QUALIDADE DO P...``. Rótulo acima do teto empilha: nome inteiro
    numa linha (accent, maiúsculas como os outros) e o valor recuado
    na seguinte; os demais pares mantêm o alinhamento de sempre. Sem
    rótulo longo, é o ``header`` do núcleo intacto.
    """
    if _suprimir_atalho(kind):
        return
    lista = [(str(rotulo), valor) for rotulo, valor in rows]
    if fit or not lista:
        _term.header(kind, lista, cols=cols, fit=fit, lead=lead)
        return
    interno = padrao.largura_caixa(cols) - 4
    teto = max(4, interno // 2)
    if all(largura_celulas(rotulo) <= teto for rotulo, _v in lista):
        _term.header(kind, lista, cols=cols, fit=fit, lead=lead)
        return
    coluna = max(
        (largura_celulas(r) for r, _v in lista if largura_celulas(r) <= teto),
        default=teto,
    )
    linhas: list[str] = []
    for rotulo, valor in lista:
        nome = rotulo.upper()
        if largura_celulas(nome) > teto:
            linhas.append(f"{padrao.accent.escape}{nome}{c(RESET)}")
            linhas += ["  " + parte for parte in quebrar_linhas(valor, max(12, interno - 2))]
            continue
        partes = quebrar_linhas(valor, max(12, interno - coluna - 2))
        tag = preencher(nome, coluna)
        linhas.append(f"{padrao.accent.escape}{tag}{c(RESET)}  {partes[0]}")
        linhas += [" " * (coluna + 2) + parte for parte in partes[1:]]
    padrao.emit_box(str(kind), linhas, cols=cols, lead=lead)


def _qualidade_escalonada(qualidade: Any) -> list[str] | None:
    """Grupos de qualidade mista p/ árvore escalonada, ou None.

    Desenho do Eduardo (igual ao qobuz): rótulo em accent na própria
    linha e cada grupo real descendo indentado (``├─``/``└─``), sem
    linha gigante nem corte em tela menor. Grupo único continua na
    frase inline de sempre.
    """
    if isinstance(qualidade, (list, tuple)):
        grupos = [str(g).strip() for g in qualidade if str(g).strip()]
    elif isinstance(qualidade, str) and "\n" in qualidade:
        grupos = [linha.strip() for linha in qualidade.splitlines() if linha.strip()]
    else:
        return None
    if len(grupos) < 2:
        return None
    return grupos


def _resumo_com_qualidade_escalonada(grupos: list[str], montar: Any, *, lead: bool = True) -> None:
    """Monta o resumo do núcleo com a qualidade em árvore indentada."""
    apresentacao = padrao.apresentacao()
    original = apresentacao._linhas_rotulo_texto

    def linhas_rotulo_texto(rotulo: str, texto: str, interno: int) -> list[str]:
        if str(texto).strip() != "\n".join(grupos):
            return original(rotulo, texto, interno)
        linhas = [apresentacao._accent(f"{str(rotulo).rstrip(':')}:")]
        for indice, grupo in enumerate(grupos):
            ramo = "└─" if indice == len(grupos) - 1 else "├─"
            prefixo = f"   {ramo} "
            partes = quebrar_linhas(grupo, max(8, interno - len(prefixo)))
            linhas.append(prefixo + partes[0])
            linhas += ["      " + parte for parte in partes[1:]]
        return linhas

    apresentacao._linhas_rotulo_texto = linhas_rotulo_texto
    linhas = montar(apresentacao)
    if linhas:
        padrao.emit(("\n" if lead else "") + "\n".join(linhas) + "\n")


def summary(*args: Any, **kwargs: Any) -> None:
    if _suprimir_atalho(args[0] if args else ""):
        return
    grupos = _qualidade_escalonada(kwargs.get("qualidade", ""))
    if grupos is None:
        qualidade = kwargs.get("qualidade", "")
        if isinstance(qualidade, (list, tuple)):
            # Grupo único: frase inline, nunca repr de tupla.
            kwargs = {**kwargs, "qualidade": str(qualidade[0]) if qualidade else ""}
        _term.summary(*args, **kwargs)
        return
    # Mesmo caminho do núcleo, só a seção de qualidade escalonada.
    titulo = args[0] if args else kwargs.get("title", "")
    rows = args[1] if len(args) > 1 else kwargs.get("rows", ())
    notes = list(kwargs.get("notes", ()))
    todas = list(rows) + [tuple(n) for n in notes if isinstance(n, (tuple, list)) and len(n) == 3]
    if kwargs.get("elapsed") is not None:
        todas.append(padrao.elapsed_row(kwargs["elapsed"]))
    tom_map = {"ok": "verde", "warn": "amarelo", "err": "vermelho", "info": ""}
    pares = [
        (str(rotulo), valor, "", tom_map.get(str(tom), str(tom) if str(tom) in tom_map.values() else ""))
        for rotulo, valor, tom in todas
    ]

    def montar(apresentacao: Any) -> list[str]:
        return apresentacao.resumo_download(
            str(titulo),
            subtitulo=str(kwargs.get("subtitle", "") or ""),
            pares=pares,
            itens=kwargs.get("itens", ()),
            rotulo_itens=kwargs.get("rotulo_itens", "Itens"),
            unidade_itens=kwargs.get("unidade_itens", "faixas"),
            max_itens=kwargs.get("max_itens", 5),
            qualidade="\n".join(grupos),
            rotulo_qualidade=kwargs.get("rotulo_qualidade", "Qualidade entregue"),
            diagnostico=kwargs.get("diagnostico", ""),
            rotulo_diagnostico=kwargs.get("rotulo_diagnostico", "Diagnóstico"),
            notas=[n for n in notes if n and isinstance(n, str)],
        )

    _resumo_com_qualidade_escalonada(grupos, montar, lead=kwargs.get("lead", True))


def summary_downloads(*args: Any, **kwargs: Any) -> None:
    # Resumo de terminal por lançamento é intermediário no Atalho: só o
    # resumo total da fila sai no fim.
    if _suprimir_atalho(""):
        return
    grupos = _qualidade_escalonada(kwargs.get("qualidade", ""))
    if grupos is None:
        qualidade = kwargs.get("qualidade", "")
        if isinstance(qualidade, (list, tuple)):
            kwargs = {**kwargs, "qualidade": str(qualidade[0]) if qualidade else ""}
        _term.summary_downloads(*args, **kwargs)
        return
    kind, name, success, total = args[:4]
    skipped = kwargs.get("skipped", 0)
    failed = kwargs.get("failed", 0)
    existing = kwargs.get("existing", 0)
    total_bytes = kwargs.get("total_bytes")
    elapsed = kwargs.get("elapsed")
    rows: list[tuple[Any, Any, str]] = [
        ("Baixadas", f"{success}/{total}", "ok" if success else ("err" if failed else "info"))
    ]
    if existing:
        rows.append(("Já existentes", str(existing), "warn"))
    if skipped:
        rows.append(("Puladas / indisponíveis", str(skipped), "warn"))
    if failed:
        rows.append(("Falhas", str(failed), "err"))
    if total_bytes:
        rows.append(("Tamanho baixado", padrao.format_bytes(total_bytes), "info"))
        if elapsed:
            rows.append(("Velocidade média", padrao.format_speed(total_bytes, elapsed), "info"))
    notes = list(kwargs.get("notes", ()))
    for par in kwargs.get("pares", ()):
        if hasattr(par, "rotulo") and hasattr(par, "valor"):
            rows.append((par.rotulo, par.valor, getattr(par, "tom", "") or "info"))
        elif isinstance(par, (tuple, list)) and len(par) == 3:
            rows.append((par[0], par[1], par[2]))
        elif isinstance(par, (tuple, list)) and len(par) >= 2:
            rows.append((par[0], par[1], "info"))
        else:
            notes.append(par)
    summary(
        f"RESUMO {kind}",
        rows,
        notes=notes,
        cols=kwargs.get("cols"),
        subtitle=name,
        elapsed=elapsed,
        lead=kwargs.get("lead", True),
        itens=kwargs.get("itens", ()),
        rotulo_itens=kwargs.get("rotulo_itens", "Itens"),
        unidade_itens=kwargs.get("unidade_itens", "faixas"),
        max_itens=kwargs.get("max_itens", 5),
        qualidade=grupos,
        rotulo_qualidade=kwargs.get("rotulo_qualidade", "Qualidade entregue"),
        diagnostico=kwargs.get("diagnostico", ""),
        rotulo_diagnostico=kwargs.get("rotulo_diagnostico", "Diagnóstico"),
    )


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


def install_logging(level: int | None = None, *, atalho: bool = False) -> logging.Handler:
    """Logging do terminal; no Atalho, silêncio total no resultado.

    Nem WARNING/ERROR nem nível explícito (-v/--log-level DEBUG) podem
    vazar p/ stdout/stderr devolvidos ao Atalho: o motivo relevante já
    entra pelo resumo (eventos/avisos recolhidos). NullHandler na raiz
    também impede o `lastResort` do logging de escrever no stderr.
    """
    if atalho or atalho_ativo():
        raiz = logging.getLogger()
        for handler in list(raiz.handlers):
            raiz.removeHandler(handler)
        handler = logging.NullHandler()
        raiz.addHandler(handler)
        raiz.setLevel(logging.CRITICAL)
        return handler
    return _term.install_logging(level=level)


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


def apresentacao(largura: int | None = None) -> Apresentacao:
    """A apresentação unificada ligada ao terminal do programa.

    É o desenho único de todos os modos (ultra-core 0.6): painel com
    conteúdo, pares ``rótulo: valor``, legenda, bloco por item e resumo
    explicado, com respiro único entre blocos.
    """
    return Apresentacao(padrao, largura=largura)


def step(message: Any, plain: bool = False) -> None:
    """Etapa ``[*]`` no accent; ``plain`` mantém a linha sem destaque."""
    if _suprimir_atalho(message):
        return
    if plain:
        info(message)
    else:
        _term.step(_colorir_comandos(message))


def truncate(text: Any, limit: int) -> str:
    """Encurta por células (emoji/CJK não desalinham), com reticências."""
    texto = str(text)
    if largura_celulas(texto) <= limit:
        return texto
    return truncar(texto, limit)


__all__ = [
    "renderer",
    "emitir_blocos",
    "emissor_ordenado",
    "bloco_secao",
    "bloco_painel",
    "bloco_faixa",
    "TipoBloco",
    "TEM_RENDERER",
    "Renderer",
    "Bloco",
    "Apresentacao",
    "BOX_RULE",
    "BlocoItem",
    "DiffCampo",
    "ItemResumo",
    "LinhaResumo",
    "Par",
    "RESET",
    "LAYOUT_MEDIUM",
    "LAYOUT_NARROW",
    "LAYOUT_WIDE",
    "MAX_WIDTH",
    "MEDIUM",
    "MIN_WIDTH",
    "NARROW",
    "Painel",
    "TerminalUI",
    "UrlInteira",
    "TqdmLoggingHandler",
    "anotar_ramo",
    "atalho_ativo",
    "apresentacao",
    "bar_gauge",
    "begin_track_view",
    "blank",
    "block_char",
    "box",
    "box_style_name",
    "box_width",
    "c",
    "color_enabled",
    "colorir_rotulo",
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
    "emitir_caixa_com_links",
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
    "juntar_blocos",
    "labeled_lines",
    "largura_interna_caixa",
    "link_clicavel",
    "linhas_caixa_com_links",
    "linhas_painel_links",
    "layout",
    "light_bar_char",
    "lyrics",
    "ok",
    "padrao",
    "painel",
    "painel_links",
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
