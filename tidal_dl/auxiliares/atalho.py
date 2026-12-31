# ==============================================================================
# MÓDULO: atalho.py (TIDAL-DL-ULTRA)
# DESCRIÇÃO: Modo "Atalho do iOS": faz o download rodar dentro da ação
#            "Execute Long Command" do a-Shell e avisa cada etapa no banner do
#            iOS (barra de progresso e Dynamic Island).
#
# Como funciona
#   O "Execute Long Command" só devolve o texto da saída no FIM. Durante a
#   execução, o único canal ao vivo é o comando nativo `progress` do a-Shell
#   (`progress 4/36`, `progress --title "..."`, `progress --done`). Este módulo
#   assina os eventos de `events.py` (faixa, álbum, sessão), junta tudo num
#   título e numa fração e chama `progress`.
#
#   O banner tem UMA linha de título e o desenho aprovado (2026-12-25,
#   progresso escalonado) cabe em 32 caracteres: cada transição real de
#   etapa vira uma tela `[01/10] Nome - Etapa` (Download, Capa, Letra,
#   provedor + sincronia numa tela só -- ex.: `LrcRed - sincronizada`,
#   `Musixmatch - não sincronizada`, `Sem letra` sem provedor inventado --,
#   Tradução sem apagar provedor/sincronia, Tags, Pronta). Ordem passo
#   a passo por item (desenho do Eduardo, 2026-12-25): no paralelo os
#   eventos NÃO intercalam no banner -- cada faixa/vídeo tem um buffer
#   na ordem do álbum/fila e as etapas completas de um item aparecem
#   antes das do próximo, Pronta/Falha inclusive, sem travar o
#   download (que segue em paralelo; o anel/heartbeat anda pelo
#   progresso real, mesmo com o banner ainda num item anterior).
#   Item posterior só entra no banner depois que o anterior termina
#   e suas telas drenam; lançamento concluído/troca de link libera o
#   buffer de item sem terminal (falha fatal não trava a fila).
#   O nome da música corta no meio (com …) p/ a etapa caber
#   INTEIRA em 32; etapa longa sacrifica nome/cabeça/prefixo, nunca a
#   etapa. Álbum misto (faixas +
#   vídeos) e retry mostram a posição GERAL da rodada no banner
#   (`[26/27] Timeless - Vídeo Pronto` num álbum de 22 faixas + 5
#   vídeos), com o mesmo denominador do anel -- o `[04/05]` do vídeo
#   (fora da numeração das faixas) continua só no terminal/resumo.
#   Vídeo ganha o tipo explícito na etapa quando nome inteiro + etapa
#   cabem em 32; senão vale a etapa comum (Pronto, nunca Pronta).
#   Prefixo que não informa
#   sai (`Fila 1/1`). Espera/retry e travamento preemptam (estado ao
#   vivo, não etapa de item) e depois a sequência retoma de onde
#   parou; Falha é etapa terminal do item e entra na ordem dele.
#   Etapa vem de mapa curto conhecido, nunca da linha crua do
#   terminal truncada.
#
#   Ligado por `--atalho` (ou TIDAL_DL_ATALHO=1). Desligado por padrão.
#
# Anel de progresso (downloads grandes)
#   O iOS pode cancelar o Long Command que fica muito tempo sem reportar
#   progresso (no Atalho aparece como erro ou `timeout`, e o download segue vivo
#   no a-Shell). Por isso cada faixa vale ESCALA_PADRAO (1000) unidades:
#     * os bytes baixados andam de 0 a 85 % da faixa (`progresso_bytes.py`);
#     * os 15 % finais são RESERVA para o pós-processamento (conversão, tags,
#       capa, letras), que não baixa nada mas pode demorar;
#     * se nada mexer por BATIDA_PADRAO_S (8 s), o anel avança 1 unidade, SEMPRE
#       (mesmo com o progresso real parado ou atrás do anel); se a reserva
#       acabar, o total cresce (o `progress` permite) para o anel nunca parar;
#     * o anel nunca volta atrás e só fecha quando todas as faixas ficam prontas;
#     * o anel é CUMULATIVO na rodada inteira (fila/retry/links diretos e
#       delegado): o a-Shell guarda o maior `done` já enviado e rejeita
#       menor, então zerar entre links (20000/20000 e depois um álbum de
#       17000) fazia o anel nunca mais andar e o iOS dava timeout. O
#       delegado recebe a base da rodada no ambiente da sessão externa
#       (`ULTRA_DL_FILA_ANEL=feito/total`) e devolve o total final do anel
#       no JSON interno p/ o consumidor continuar acima dele.
#   TIDAL_DL_ATALHO_ESCALA=1 volta a contar só faixas; TIDAL_DL_ATALHO_BATIDA_S=0
#   desliga o avanço de 8 s.
#
# Regras de segurança do download
#   * Só o iOS chama `progress` (critério `eh_ios` da partida: `ios` ou
#     a-Shell `darwin` com HOME no container; macOS comum não); fora dele o
#     modo só muda o texto final, o que ajuda a testar fora do iPhone.
#   * `progress` só é chamado pela thread do laço de eventos (nunca por thread
#     de download): o ios_system guarda diretório e pid do processo inteiro.
#   * No máximo uma atualização a cada 0,5 s e só quando algo mudou.
#   * Se `progress` não existir, o aviso some sozinho e o download segue.
#   * Nada aqui levanta erro para o download: toda falha vira log de depuração.
#
# Saída: no modo atalho o terminal fica silencioso (como --quiet, sem cores)
# e NADA intermediário atravessa para o resultado devolvido ao Atalho:
# barras tqdm/SimpleBar, progresso, caixas, JSON de progresso/eventos, logs
# (mesmo com -v/--log-level) e avisos/erros do caminho são suprimidos na
# fachada `ui`/`progress_tracker`/logging; o que é motivo relevante é
# recolhido (`registrar_aviso`, limpo de ANSI/caixa/URL com query) e dobrado
# no resumo. Durante a execução só o banner anda (comando `progress`, nunca
# stdout). No fim sai UM resumo total da fila em texto puro: status e totais
# na primeira linha (é o que a notificação mostra), depois blocos por tipo
# entre colchetes ([ ÁLBUM ], [ PLAYLIST ], [ FAIXAS AVULSAS ]), nome
# `Artista — Título` sempre (faixa/álbum/playlist/vídeo, sucesso, parcial,
# falha e já existia; nome longo divide o orçamento entre artista e título
# com corte no meio das duas partes, nunca só o artista), parcial/falha com
# motivo real e instrução de retry. A linha JSON só sai com `--atalho-json`
# (canal interno capturado pelo programa pai).
#
# Equivalente ao `atalho.py` do qobuz-dl-ultra (mesma organização, mesmos
# textos e formato JSON); diverge só o que a plataforma impõe: os tipos de
# lançamento do Tidal (album/track/playlist/video, com o bloco [ VÍDEO ]),
# o espelho do terminal (`ui.padrao.espelho`, a fachada fina do tidal) e o
# aborto dos downloads (`progress.abort_event`).
#
# Teste sem baixar nada:  python3 -m tidal_dl.atalho
# ==============================================================================

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import math
import os
import re
import shlex
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping

from tidal_dl import ui
from tidal_dl.auxiliares import _partida, events, vigia
from tidal_dl.auxiliares.fila import (
    ENV_ANEL,
    ENV_MODO,
    ENV_POSICAO,
    ENV_SESSAO,
    MODO_RETRY,
    chave_geral,
    encerrar_andamento,
    programa_do_link,
    publicar_andamento,
    rotulo_com_nome,
)
from tidal_dl.ui import progresso_bytes

logger = logging.getLogger(__name__)

# Comandos que baixam (mesma lista dos hooks).
# `search` pesquisa por termo; `interactive`/`i` abre o menu completo.
# Sem comando, o Tidal mostra a home, então None fica fora. `fila` fica fora de propósito,
# como no qobuz: o banner antecipado ligaria nas ações locais (listar,
# adicionar) e ninguém o desligaria; o Long Command usa `dl --atalho @fila`.
COMANDOS_DE_DOWNLOAD = frozenset(
    {
        "dl",
        "lucky",
        "search",
        "interactive",
        "i",
        "fun",
        "sync-playlist",
        "sp",
        "import-playlist",
        "ip",
        "sync-favorites",
        "sf",
        "retry",
    }
)

_VERDADEIRO = frozenset({"1", "true", "yes", "on", "sim", "s"})

INTERVALO_S = 0.5  # no máximo 2 atualizações do banner por segundo
ROTACAO_S = 2.5  # tempo de cada tela fora do escalonado (partida/fila)
TELA_ETAPA_S = 1.0  # tempo mínimo de cada tela de etapa escalonada
DRENAR_TERMINAIS_MAX = 12  # teto de envios síncronos no encerramento
AVISO_S = 8.0  # quanto tempo uma falha fica parada no banner
TITULO_MAX = 32  # o banner do iOS corta em ~30 caracteres
ETAPA_MAX = 32
NOME_MAX = 40  # nomes no resumo final
FALHAS_POR_ALBUM = 5  # quantas faixas com falha listar no resumo de cada bloco
ENV_ESCALA = "TIDAL_DL_ATALHO_ESCALA"
ESCALA_PADRAO = 1000  # unidades do anel por faixa (1 = só conta faixas prontas)
FRACAO_BYTES_ANEL = 0.85  # parte da faixa que os bytes ocupam; o resto é reserva
ESCALA_MAX = 1000
ENV_BATIDA = "TIDAL_DL_ATALHO_BATIDA_S"
BATIDA_PADRAO_S = 8.0  # anel parado por tanto tempo anda 1 unidade (0 desliga)
# Reserva de denominador por link ainda não descoberto (faixas): o total
# da rodada nasce contando os links que faltam, p/ o denominador ficar
# estável e a fração não recuar quando o próximo álbum aparece.
RESERVA_LINK_FAIXAS = 20

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_CONTROLE = re.compile(r"[\x00-\x1f\x7f]")
_PREFIXO_VISUAL = re.compile(r"^[\s│├└┌┐┘┤┬┴┼─━═║╭╮╯╰▸▶►•|`+\-]+")
_PREFIXO_TAG = re.compile(r"^\[[^\]]{1,3}\]\s*")
_LINK_CONHECIDO = re.compile(r"/(album|track|playlist|mix|video)/", re.IGNORECASE)

_SITUACOES_FINAIS = frozenset({"concluido", "pulada", "falha"})
# Tipos que o downloader emite nos eventos (inglês, como a API do Tidal).
_ROTULOS = {
    "album": "Álbum",
    "track": "Faixa",
    "faixa": "Faixa",
    "playlist": "Playlist",
    "mix": "Mix",
    "video": "Vídeo",
}

# Marcas do resumo final (texto puro; o banner já usa o mesmo ⚠).
MARCA_OK = "✓"
MARCA_ATENCAO = "⚠"
RECUO = "  "  # detalhes ficam alinhados sob o nome, depois da marca
_LINK_FAIXA = re.compile(r"/track/", re.IGNORECASE)


# ----------------------------------------------------------------------------
# Ligar / desligar
# ----------------------------------------------------------------------------
def _verdadeiro(valor: Any) -> bool:
    return str(valor or "").strip().lower() in _VERDADEIRO


def pastas_do_json(valor: Any) -> list[str]:
    """Destinos efetivos vindos do JSON interno do delegado, saneados.

    Caminho é dado, não texto de tela: só tira controle/ANSI e vazios,
    sem encurtar (encurtar abriria a pasta errada)."""
    if not isinstance(valor, (list, tuple)):
        return []
    pastas: list[str] = []
    for item in valor:
        texto = _CONTROLE.sub("", _ANSI.sub("", str(item or ""))).strip()
        if texto and texto not in pastas:
            pastas.append(texto)
    return pastas


def sessao_externa(
    ambiente: Mapping[str, str] | None = None,
) -> tuple[bool, str]:
    """(é sessão externa da fila?, posição "i/N") a partir do ambiente.

    Quem consome a fila única e delega um link ao programa dono chama o
    dono com `ULTRA_DL_FILA_SESSAO=1` e `ULTRA_DL_FILA_POSICAO=i/N`: o
    delegado mostra o banner com prefixo `Fila i/N`, suprime o resumo do
    link e devolve só o JSON (`--atalho-json`) para o consumidor agregar
    no resumo final único.
    """
    amb = os.environ if ambiente is None else ambiente
    if not _verdadeiro(amb.get(ENV_SESSAO, "")):
        return False, ""
    posicao = str(amb.get(ENV_POSICAO, "")).strip()
    if not re.fullmatch(r"\d+/\d+", posicao):
        posicao = ""
    return True, posicao


def modo_sessao_externa(ambiente: Mapping[str, str] | None = None) -> str:
    """``"retry"`` quando o consumidor delegou um falho do retry."""
    amb = os.environ if ambiente is None else ambiente
    if not sessao_externa(amb)[0]:
        return ""
    return MODO_RETRY if str(amb.get(ENV_MODO, "")).strip() == MODO_RETRY else ""


def base_anel_do_ambiente(
    ambiente: Mapping[str, str] | None = None,
) -> tuple[int, int]:
    """Base cumulativa do anel da sessão externa: ``(feito, total)``.

    Quem consome a fila passa `ULTRA_DL_FILA_ANEL=feito/total` ao
    delegado: o anel dele continua de onde a rodada parou, nunca
    zera (o a-Shell rejeita `done` menor que o maior já visto).
    Valor estranho/ausente vale ``(0, 0)``."""
    amb = os.environ if ambiente is None else ambiente
    bruto = str(amb.get(ENV_ANEL, "")).strip()
    feito, _, total = bruto.partition("/")
    if feito.isdigit() and total.isdigit():
        n, m = int(feito), int(total)
        if m > 0:
            return min(n, m), m
    return 0, 0


def ligado(arguments: Any, ambiente: Mapping[str, str] | None = None) -> bool:
    """True se o modo atalho foi pedido: `--atalho`, TIDAL_DL_ATALHO ou
    sessão externa da fila única (delegado pelo consumidor)."""
    if bool(getattr(arguments, "atalho", False)):
        return True
    amb = os.environ if ambiente is None else ambiente
    return _verdadeiro(amb.get("TIDAL_DL_ATALHO", "")) or sessao_externa(amb)[0]


def aplicavel(arguments: Any, ambiente: Mapping[str, str] | None = None) -> bool:
    """Ligado E num comando que baixa (um `stats` nunca fica mudo por causa do
    ambiente)."""
    if getattr(arguments, "simular", False):
        return False  # simulação é só leitura: sem banner/andamento
    comando = getattr(arguments, "command", None)
    if comando == "fila":
        # Só baixar/retry baixam; listar/adicionar nunca ficam mudos.
        return getattr(arguments, "action", "") in ("baixar", "retry") and ligado(arguments, ambiente)
    return comando in COMANDOS_DE_DOWNLOAD and ligado(arguments, ambiente)


def escala_do_ambiente(ambiente: Mapping[str, str] | None = None) -> int:
    """Unidades do anel por faixa: `TIDAL_DL_ATALHO_ESCALA` (1 = só faixas prontas)."""
    env = os.environ if ambiente is None else ambiente
    bruto = str(env.get(ENV_ESCALA, "")).strip()
    if not bruto:
        return ESCALA_PADRAO
    try:
        valor = int(float(bruto.replace(",", ".")))
    except (ValueError, OverflowError):
        return ESCALA_PADRAO
    return min(max(valor, 1), ESCALA_MAX)


def batida_do_ambiente(ambiente: Mapping[str, str] | None = None) -> float:
    """Segundos de anel parado até ele andar 1 unidade: `TIDAL_DL_ATALHO_BATIDA_S`
    (0 desliga)."""
    env = os.environ if ambiente is None else ambiente
    bruto = str(env.get(ENV_BATIDA, "")).strip()
    if not bruto:
        return BATIDA_PADRAO_S
    try:
        valor = float(bruto.replace(",", "."))
    except ValueError:
        return BATIDA_PADRAO_S
    if not math.isfinite(valor):
        return BATIDA_PADRAO_S
    return max(valor, 0.0)


def adicionar_args(parser: Any) -> None:
    """Acrescenta `--atalho` a um subcomando de download."""
    grupo = parser.add_argument_group("atalho do iOS")
    grupo.add_argument(
        "--atalho",
        dest="atalho",
        action="store_true",
        default=False,
        help=("Atalho iOS: banner por etapa, resumo em texto puro"),
    )
    grupo.add_argument(
        "--atalho-json",
        dest="atalho_json",
        action="store_true",
        default=False,
        help=("com --atalho: linha JSON no resumo final p/ o Atalho ler"),
    )


def esperados_de_fontes(fontes: Iterable[Any] | None) -> int:
    """Quantos lançamentos os links prometem, ou 0 se não dá para saber.

    Só conta quando TODOS os itens são links de álbum, faixa, playlist ou mix: uma
    página de artista, gravadora ou um arquivo de lista rende um número que o
    programa só descobre durante o download.
    """
    if not fontes:
        return 0
    itens = [str(f).strip() for f in fontes if str(f).strip()]
    if not itens or not all(_LINK_CONHECIDO.search(i) for i in itens):
        return 0
    return len(itens)


def faixas_esperadas_de_fontes(fontes: Iterable[Any] | None) -> int:
    """Quantas faixas os links prometem, se TODOS forem links de faixa.

    Com 4 links de faixa o total é 4 desde o início; com álbuns ou playlists
    misturados o programa só descobre o total durante o download.
    """
    if not fontes:
        return 0
    itens = [str(f).strip() for f in fontes if str(f).strip()]
    if not itens or not all(_LINK_FAIXA.search(i) for i in itens):
        return 0
    return len(itens)


# ----------------------------------------------------------------------------
# Texto
# ----------------------------------------------------------------------------
def limpar_linha(texto: Any, limite: int = ETAPA_MAX) -> str:
    """Última linha com conteúdo de ``texto``, sem cores, sem moldura e curta.

    É o que o terminal mostraria (``  ├─ Baixando: Faixa``) reduzido ao que o
    banner do iOS consegue exibir.
    """
    for linha in reversed(_ANSI.sub("", str(texto or "")).splitlines()):
        linha = _PREFIXO_VISUAL.sub("", linha.strip())
        linha = _PREFIXO_TAG.sub("", linha)
        linha = _CONTROLE.sub(" ", linha)
        linha = re.sub(r"\s+", " ", linha).strip()
        if sum(1 for c in linha if c.isalnum()) >= 3:
            if len(linha) > limite:
                linha = linha[: limite - 1].rstrip() + "…"
            return linha
    return ""


def _curto(texto: str, limite: int) -> str:
    texto = " ".join(str(texto).split())
    return texto if len(texto) <= limite else texto[: limite - 1].rstrip() + "…"


def _corte_meio(texto: str, limite: int) -> str:
    """Corta no MEIO com reticências: começo e fim sobrevivem.

    Nome longo cortado só no fim perdia o título inteiro atrás do artista;
    aqui as duas pontas ficam (``Tyler, The C…a``) e o resultado nunca
    passa de ``limite`` caracteres (contagem Unicode, code points).
    """
    texto = " ".join(str(texto).split())
    if len(texto) <= limite:
        return texto
    if limite < 5:
        return _curto(texto, limite)
    resto = limite - 1  # 1 para as reticências
    esquerda = (resto + 1) // 2
    direita = resto - esquerda
    return texto[:esquerda].rstrip() + "…" + texto[-direita:].lstrip()


def nome_curto(artista: str, titulo: str, limite: int = TITULO_MAX) -> str:
    """``Artista — Título`` dentro de ``limite``, orçamento dividido.

    Cada parte corta no meio quando precisa; a sobra de uma parte curta
    vai para a outra. Nunca sobra só o artista (nem só o ID: quem chama
    só passa nome de verdade)."""
    artista = " ".join(str(artista or "").split())
    titulo = " ".join(str(titulo or "").split())
    if artista and titulo:
        separador = " — "
        orcamento = max(limite - len(separador), 2)
        if len(artista) + len(titulo) <= orcamento:
            return artista + separador + titulo
        lim_artista = min(len(artista), max(orcamento // 2, orcamento - len(titulo)))
        lim_titulo = orcamento - lim_artista
        if lim_titulo > len(titulo):
            lim_artista = orcamento - len(titulo)
            lim_titulo = len(titulo)
        return _corte_meio(artista, lim_artista) + separador + _corte_meio(titulo, lim_titulo)
    return _corte_meio(artista or titulo, limite)


def nome_resumo(artista: str, titulo: str = "", limite: int = NOME_MAX) -> str:
    """Nome de um bloco do resumo final: ``Artista — Título`` legível.

    Com artista e título separados (evento do lançamento), o orçamento
    de ``limite`` é dividido entre as duas partes (``nome_curto``): o
    corte só no fim fazia artista longo apagar o título inteiro do
    resumo, em faixa/álbum/playlist/vídeo e em qualquer desfecho. Com
    o nome já juntado (delegado, falha sem evento, link que falhou),
    separa no ``—`` (ou ``-``) e divide igual; sem separador, corta
    no meio, preservando começo e fim. Parte única conhecida (playlist
    sem criador na API) sai só ela: artista nunca é inventado."""
    artista = " ".join(str(artista or "").split())
    titulo = " ".join(str(titulo or "").split())
    if titulo:
        return nome_curto(artista, titulo, limite)
    for separador in (" — ", " - "):
        esquerda, achado, direita = artista.partition(separador)
        if achado and esquerda and direita:
            return nome_curto(esquerda, direita, limite)
    return _corte_meio(artista, limite)


# Motivo curto em pt-BR por faixa que falhou: o erro cru (HTTP, exceção,
# caminho, query) nunca vai para o banner nem para o resumo do Atalho.
_MOTIVOS: tuple[tuple[str, str], ...] = (
    (r"\b429\b|rate.?limit|too many requests|limite de pedidos", "limite de pedidos (429)"),
    (r"time.?out|tempo esgotado|deadline", "tempo esgotado (rede)"),
    (r"regi[aã]o|region|not available in|indispon[ií]vel (?:na|nesta|nessa)", "indisponível na região"),
    (r"\b401\b|unauthorized|login|token expir|autentica|sess[aã]o expir", "login expirado"),
    (r"\b404\b|not found|n[aã]o encontr", "não encontrado"),
    (r"\b403\b|forbidden|sem permiss", "sem permissão"),
    (r"no space|disco cheio|sem espa[cç]o", "sem espaço no disco"),
    (r"\b5\d{2}\b|server error|erro do servidor|bad gateway|service unavailable", "erro do servidor"),
    (r"cancel", "cancelado"),
    (r"qualidade|quality|hi-?res indispon", "qualidade indisponível"),
    (r"connection|network|rede|dns|ssl|eof|reset by peer|name resolution", "falha de rede"),
    (r"indispon[ií]vel|unavailable", "indisponível"),
)


def motivo_curto(texto: Any) -> str:
    """Motivo curto e seguro de uma falha (``tempo esgotado (rede)``).

    Desconhecido vira o genérico: melhor um motivo honesto e curto do que
    a mensagem crua cortada no meio (que ainda pode carregar URL/query)."""
    bruto = " ".join(str(texto or "").split()).lower()
    if not bruto:
        return "falha no download"
    for padrao, rotulo in _MOTIVOS:
        if re.search(padrao, bruto):
            return rotulo
    return "falha no download"


# Fases canônicas (chave interna -> tela do banner, contagem em voo).
FASES: dict[str, tuple[str, str]] = {
    "preparando": ("Preparando", "preparando"),
    "baixando": ("Baixando", "baixando"),
    "letra": ("Buscando letra", "na letra"),
    "capa": ("Buscando capa", "na capa"),
    "tags": ("Gravando tags", "nas tags"),
    "convertendo": ("Convertendo", "convertendo"),
    "verificando": ("Verificando áudio", "verificando"),
    "genero": ("Buscando gênero", "no gênero"),
    "traducao": ("Traduzindo letra", "traduzindo"),
    "canvas": ("Buscando canvas", "no canvas"),
    "esperando": ("Esperando", "esperando"),
    "letra_fonte": ("Letra", "na letra"),
    "letra_sync": ("Sincronizada", "na letra"),
    "letra_sync_bilingue": ("BILINGUAL sincronizada", "na letra"),
    "sem_letra": ("Sem letra", "sem letra"),
    "letra_sem_sync": ("Não sincronizada", "na letra"),
    "letra_sem_sync_bilingue": ("BILINGUAL sem sincronia", "na letra"),
}
# Rótulo da tela escalonada por fase: etapa INTEIRA, nome corta.
ETAPAS_ESCALONADAS: dict[str, str] = {
    "preparando": "Preparando",
    "baixando": "Download",
    "capa": "Capa",
    "letra": "Letra",
    "letra_sync": "Sincronizada",
    "letra_sync_bilingue": "BILINGUAL sincronizada",
    "sem_letra": "Sem letra",
    "letra_sem_sync": "Não sincronizada",
    "letra_sem_sync_bilingue": "BILINGUAL sem sincronia",
    "tags": "Tags",
    "convertendo": "Convertendo",
    "verificando": "Verificando",
    "genero": "Gênero",
    "traducao": "Tradução",
    "canvas": "Canvas",
    "esperando": "Espera",
}
_ORDEM_FASES = tuple(FASES)

# Marca que a fonte pode trazer colada (ex.: "Musixmatch (tradução
# automática)"): o provedor é o vencedor; a tradução tem tela própria
# e não apaga provedor/sincronia da tela anterior.
_MARCA_TRADUCAO_FONTE = re.compile(r"\s*\(?tradu[cç][aã]o autom[aá]tica\)?\s*$", re.IGNORECASE)
# Detalhe legado que descreve a sincronia, não um provedor.
_DETALHE_SEM_PROVEDOR = frozenset(
    {"sem sincronia", "sincronizada", "não sincronizada", "nao sincronizada", "sync", "sem sync"}
)


def provedor_letra(detalhe: Any) -> str:
    """Provedor vencedor saneado p/ a etapa, ou ``""`` se desconhecido.

    Preserva a grafia real da fonte (``LrcRed``, ``Musixmatch``,
    ``LRCLIB``...), tira ANSI/controle e a marca de tradução automática
    colada. Detalhe que só descreve sincronia não vira provedor falso.
    Provedor desconhecido longo demais p/ a etapa inteira em 32 cai no
    primeiro token (nunca inventa nem corta a palavra de sincronia)."""
    texto = _CONTROLE.sub(" ", _ANSI.sub("", str(detalhe or "")))
    texto = " ".join(texto.split()).strip(" -·|,;")
    texto = _MARCA_TRADUCAO_FONTE.sub("", texto).strip(" -·|,;()")
    if not texto or texto.casefold() in _DETALHE_SEM_PROVEDOR:
        return ""
    # " - não sincronizada" é o maior sufixo (19): provedor de até 13
    # mantém a etapa inteira <= 32 mesmo sozinha (BetterLyrics = 12).
    if len(texto) > 13:
        texto = texto.split()[0]
    return texto[:13].rstrip(" -·|,;()")


def etapa_letra(provedor: Any, sincronizada: bool, bilingue: bool = False) -> str:
    """Etapa única do resultado da letra: provedor + sincronia.

    ``LrcRed - sincronizada`` / ``Musixmatch - não sincronizada``; sem
    provedor conhecido, só ``Sincronizada``/``Não sincronizada`` --
    nunca um provedor inventado. Bilíngue leva o mesmo ``BILINGUAL``
    do terminal (``BILINGUAL · sincronizadas · via X``), conciso p/
    caber em 32 com provedor e sincronia: ``Musixmatch BILINGUAL
    sync`` / ``Musixmatch BILINGUAL sem sync``; sem provedor,
    ``BILINGUAL sincronizada`` / ``BILINGUAL sem sincronia``."""
    nome = provedor_letra(provedor)
    if bilingue:
        if not nome:
            return "BILINGUAL sincronizada" if sincronizada else "BILINGUAL sem sincronia"
        return f"{nome} BILINGUAL sync" if sincronizada else f"{nome} BILINGUAL sem sync"
    estado = "sincronizada" if sincronizada else "não sincronizada"
    return f"{nome} - {estado}" if nome else estado.capitalize()


def classificar_etapa(texto: Any) -> tuple[str, str, bool]:
    """(fase, tela curta, é espera?) de uma mensagem do terminal.

    Mapa curto conhecido: a linha crua nunca é truncada para o banner.
    Mensagem desconhecida devolve fase vazia (a tela cai na genérica)."""
    bruto = limpar_linha(texto, 200).lower()
    if not bruto:
        return "", "", False
    achado = re.search(r"nova tentativa em (\d+)\s*s", bruto)
    if achado:
        return "esperando", f"Nova tentativa em {achado.group(1)} s", True
    achado = re.search(r"tenta(?:tiva)?\s+(\d+)\s*/\s*(\d+)", bruto)
    if achado:
        return "esperando", f"⚠ Tidal lento · tenta {achado.group(1)}/{achado.group(2)}", True
    if re.search(r"\blento\b|\b429\b|limite de pedidos|aguardando.*tent", bruto):
        return "esperando", "⚠ Tidal lento", True
    if "apple" in bruto and "capa" in bruto:
        return "capa", "Consultando Apple · capa", False
    regras: tuple[tuple[str, str], ...] = (
        (r"letra|lyric", "letra"),
        (r"tags|metadados", "tags"),
        (r"capa|cover", "capa"),
        (r"convert|remux|montando o arquivo|ffmpeg", "convertendo"),
        (r"verific", "verificando"),
        (r"g[eê]nero|genre", "genero"),
        (r"traduz|tradu[cç][aã]o", "traducao"),
        (r"canvas", "canvas"),
        (r"baixando|download|transferindo", "baixando"),
        (r"entrando na conta|login", "preparando"),
        (r"lendo o link|consultando|carregando|buscando (?:o )?(?:[aá]lbum|playlist|faixa)", "preparando"),
        (r"preparando", "preparando"),
    )
    for padrao, fase in regras:
        if re.search(padrao, bruto):
            return fase, FASES[fase][0], False
    return "", "", False


def _duracao_texto(segundos: float | None) -> str:
    if segundos is None or segundos < 0:
        return ""
    total = int(segundos)
    minutos, resto = divmod(total, 60)
    horas, minutos = divmod(minutos, 60)
    if horas:
        return f"{horas} h {minutos:02d} min"
    if minutos:
        return f"{minutos} min {resto:02d} s"
    return f"{resto} s"


def _plural(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


def etiqueta(tipo: str) -> str:
    """O tipo entre colchetes, em maiúsculas: ``[ ÁLBUM ]``, ``[ PLAYLIST ]``."""
    return f"[ {' '.join(str(tipo).split()).upper()} ]"


# ----------------------------------------------------------------------------
# Avisos recolhidos (nada intermediário no resultado do Atalho)
# ----------------------------------------------------------------------------
_URL_AVISO = re.compile(r"https?://[^\s]+")
_SEGREDO_AVISO = re.compile(
    r"(?i)[\"']?\b(user_auth_token|auth_token|access_token|token|app_id|"
    r"api_key|password|senha|code)\b[\"']?\s*[:=]\s*[\"']?[^\s,;}\]\"']+"
)
# Linha de barra tqdm/SimpleBar: `⬇️: 42%|████ | 12.3MiB/29.1MiB [00:03<00:04]`.
_BARRA_AVISO = re.compile(r"\d{1,3}\s*%\s*\|.*\||\|\s*[\d.,]+\s*[KMGT]?i?B\s*/")
# Aviso passageiro de tentativa: o banner mostra a espera; o resumo final
# não repete o que a tentativa seguinte resolveu (se falhar de vez, o
# motivo real entra pelo evento da faixa/link).
_TRANSIENTE_AVISO = re.compile(
    r"(?i)\b(tentativa\s+\d+\s*/\s*\d+|reconectando|nova tentativa em|"
    r"sem dados(?: há| ·)|aguardando (?:autorização|tentativa)|esperando \d+\s*s)\b"
)
# Duplicata do que o resumo já diz (instrução de retry da fila).
_DUPLICADO_AVISO = re.compile(r"(?i)link\(s\) não baixaram|veja com:\s*`?tidal-dl fila listar")
AVISOS_MAX = 8  # recolhidos; o resumo mostra os primeiros e conta o resto
AVISOS_NO_RESUMO = 3


def limpar_aviso(texto: Any) -> list[str]:
    """Linhas de um aviso/erro prontas p/ dobrar no resumo (ou lista vazia).

    Tira ANSI/controle/moldura/tag `[!]`, URL (query pode carregar token),
    segredo `chave=valor`, linha JSON e linha de barra tqdm; aviso
    passageiro de tentativa e duplicata da instrução de retry não entram.
    """
    linhas: list[str] = []
    for bruta in _ANSI.sub("", str(texto or "")).splitlines():
        linha = _CONTROLE.sub(" ", bruta).strip()
        linha = _PREFIXO_VISUAL.sub("", linha).strip()
        linha = _PREFIXO_TAG.sub("", linha).strip()
        linha = linha.strip(" │├└╭╮╰╯─━═║")
        if not linha or _BARRA_AVISO.search(linha):
            continue
        if linha.startswith(("{", "[")) and linha.endswith(("}", "]")) and ":" in linha:
            continue  # JSON/NDJSON intermediário nunca vira aviso
        linha = _URL_AVISO.sub("link", linha)
        linha = _SEGREDO_AVISO.sub(r"\1=…", linha)
        linha = " ".join(linha.split())
        if len(linha) < 3 or _TRANSIENTE_AVISO.search(linha):
            continue
        if _DUPLICADO_AVISO.search(linha):
            continue
        linhas.append(_corte_meio(linha, 160))  # fim do aviso (motivo) sobrevive
    return linhas


def canal_progresso() -> str:
    """Arquivo de progresso do consumidor, se o protocolo novo vale.

    O canal (`ULTRA_DL_FILA_PROGRESSO`) é a outra ponta do PR
    coordenado do ultra-core (ainda não publicado): só com ele o
    pai reemite as telas e fecha o banner. Sessão externa sem canal
    é consumidor antigo -- quem fecha é este dono, como antes.
    """
    return os.environ.get("ULTRA_DL_FILA_PROGRESSO", "").strip()


def _consumidor_fecha_banner() -> bool:
    """O consumidor fecha o banner só no fim da rodada?

    Canal de progresso (`ULTRA_DL_FILA_PROGRESSO`) ou
    `ULTRA_DL_FILA_SEM_DONE=1`: o pai é dono do banner e fecha no
    fim -- o `--done` daqui encerraria no meio da rodada.
    `ULTRA_DL_FILA_EXECUTADOS=i/N` (consumidor novo) diz a posição
    na rodada EXECUTADA: `i < N` ainda tem item depois, não fecha.
    Sem canal/sem-done/sinal é consumidor antigo: a posição
    `ULTRA_DL_FILA_POSICAO=i/N` dele é ambígua -- `retry 1` com 2
    falhas manda `1/2` executando um só, igual ao primeiro de uma
    fila de 2 -- e confiar nela deixava o banner pendurado no
    retry único (pai antigo também não fecha). Menor dano: fecha
    aqui; no multi-item antigo o banner fecha entre itens e o
    próximo reabre com as telas dele (validar no aparelho).
    """
    if os.environ.get("ULTRA_DL_FILA_PROGRESSO", "").strip():
        return True
    if os.environ.get("ULTRA_DL_FILA_SEM_DONE", "").strip().lower() in {
        "1",
        "true",
        "sim",
    }:
        return True
    if os.environ.get("ULTRA_DL_FILA_SESSAO", "").strip().lower() in {
        "1",
        "true",
        "sim",
    }:
        indice, _, total = os.environ.get("ULTRA_DL_FILA_EXECUTADOS", "").strip().partition("/")
        return indice.isdigit() and total.isdigit() and int(indice) < int(total)
    return False


def _executar_progress(comando: str) -> int:
    """Roda um comando nativo do a-Shell (o iOS não abre processos).

    Delegado pelo udl/irmão, anexa no arquivo de progresso do
    consumidor (``ULTRA_DL_FILA_PROGRESSO``), que reemite na thread
    principal -- a única registrada pelo ios_system; da thread deste
    filho o comando nativo não chega ao banner (0% com timeout).
    """
    caminho = canal_progresso()
    if caminho:
        try:
            with open(caminho, "a", encoding="utf-8") as arquivo:
                arquivo.write(comando + "\n")
                arquivo.flush()
        except OSError:
            return 1
        return 0
    return int(os.system(f"{comando} >/dev/null 2>&1") or 0)


# ----------------------------------------------------------------------------
# Estado
# ----------------------------------------------------------------------------
@dataclass
class _Lancamento:
    chave: str
    pasta: str
    indice: int
    # Destinos efetivos do concluído (principal + vídeos do misto);
    # atravessam no JSON interno p/ o pai abrir a pasta certa.
    pastas: list[str] = field(default_factory=list)
    tipo: str = ""
    item_id: str = ""
    titulo: str = ""
    artista: str = ""
    faixas: int = 0
    inicio: float = 0.0
    fim: float | None = None
    completo: bool | None = None
    novas: int = 0
    resumo: dict[str, Any] = field(default_factory=dict)
    terminais: dict[str, str] = field(default_factory=dict)  # id da faixa -> situação
    falhas: dict[str, str] = field(default_factory=dict)  # id da faixa -> "03 Título"
    motivos: dict[str, str] = field(default_factory=dict)  # id da faixa -> motivo curto

    @property
    def prontas(self) -> int:
        return sum(1 for situacao in self.terminais.values() if situacao != "falha")

    @property
    def rotulo(self) -> str:
        return _ROTULOS.get(self.tipo.strip().lower(), "Álbum")

    @property
    def nome(self) -> str:
        partes = [p for p in (self.artista, self.titulo) if p]
        return " — ".join(partes) if partes else os.path.basename(self.pasta)

    @property
    def nome_exibicao(self) -> str:
        """``Artista — Título`` do bloco do resumo (orçamento dividido)."""
        return nome_resumo(self.artista, self.titulo) or nome_resumo(self.nome)


@dataclass
class _TelaEtapa:
    """Uma tela escalonada: nome da música + etapa, no buffer do item."""

    chave: tuple[str, str]  # (lançamento, item) p/ buffer/ordem
    numero: str  # índice de exibição ("01/10", "01.01", "7")
    total: int
    nome: str
    etapa: str  # inteira, nunca cortada
    terminal: bool = False  # Pronta/Falha/Já existia: fecha o item
    criada: float = 0.0
    prefixo: str = ""  # contexto `Fila i/N` do link que gerou a tela
    tipo_item: str = ""  # "faixa"/"video": vídeo explícito se couber
    explicitar_tipo: bool = False  # vídeo fora de lançamento só-vídeo
    # Ordem do item na rodada: (lançamento, posição, 1ª aparição).
    # É ela que ordena o buffer -- etapas completas de um item antes
    # das do próximo, mesmo com eventos paralelos intercalados.
    ordem: tuple[int, int, int] = (0, 0, 0)
    seq: int = 0  # ordem do evento dentro do item


class Atalho:
    """Assina os eventos e mantém o banner do iOS e o resumo final."""

    def __init__(
        self,
        executar: Callable[[str], int] | None = None,
        esperados: int = 0,
        intervalo: float = INTERVALO_S,
        relogio: Callable[[], float] = time.monotonic,
        faixas_esperadas: int = 0,
        com_json: bool = False,
        rotacao: float = ROTACAO_S,
        inicio_processo: float | None = None,
        escala: int | None = None,
        batida: float | None = None,
        sessao_externa_fila: bool = False,
        posicao_fila: str = "",
        sem_download: bool = False,
        modo_retry: bool = False,
        anel_base: tuple[int, int] | None = None,
        banner: bool = True,
    ) -> None:
        # Dry-run/simulação: resumo preservado, sem banner, telas,
        # andamento nem --done (igual qobuz).
        self.banner = banner
        self._finalizado = False  # finalizar() idempotente (resumo/--done 1x)
        self.esperados = max(0, int(esperados))  # lançamentos prometidos pelos links
        self.faixas_esperadas = max(0, int(faixas_esperadas))
        self.com_json = com_json
        self.intervalo = intervalo
        self.rotacao = rotacao
        self._relogio = relogio
        self._inicio = relogio()
        # Os segundos da partida contam desde o início do processo (não deste
        # objeto): o banner continua de onde `_partida.py` parou.
        self._t0 = self._inicio if inicio_processo is None else inicio_processo
        self.fase = "lendo o link"  # etapa mostrada até o 1º lançamento
        # Fora do iOS não há `progress`: o modo só muda o texto.
        # Mesmo critério da partida (`eh_ios`): a-Shell `darwin` com
        # HOME no container também emite, senão o banner congelava
        # depois da partida (devin); macOS comum não emite.
        if executar is None and (_partida.eh_ios() or os.environ.get("ULTRA_DL_FILA_PROGRESSO", "").strip()):
            executar = _executar_progress
        self._executar = executar
        self._trava = threading.Lock()
        self._lancs: dict[str, _Lancamento] = {}
        self._atual: str = ""
        self._etapa: str = ""
        self._etapa_fase: str = ""
        # Faixas em voo por fase (evento interno faixa_fase): é o que separa
        # sequencial (existe "a faixa atual") de paralelo (agregado).
        self._em_voo: dict[tuple[str, str], dict[str, str]] = {}
        self._ultima_pronta: tuple[str, str] | None = None  # (número, título)
        # Buffer de telas escalonadas ordenado por item: etapas
        # completas de uma faixa/vídeo antes das do próximo, na ordem
        # do álbum/fila, mesmo com eventos paralelos intercalados.
        self._telas_etapa: list[_TelaEtapa] = []
        self._tela_atual: _TelaEtapa | None = None
        self._tela_desde: float = 0.0
        self._ultima_etapa_faixa: dict[tuple[str, str], str] = {}
        self._seq_tela = 0  # ordem do evento (dentro do item)
        self._seq_lanc = 0  # ordem de aparição do lançamento (fila)
        self._ordem_lancs: dict[str, int] = {}
        self._ordem_itens: dict[tuple[str, str], tuple[int, int, int]] = {}
        # Itens que começaram e ainda não têm terminal: o banner não
        # passa p/ item posterior enquanto o mais antigo deles não
        # terminar e drenar (buffer, sem travar o download).
        self._itens_incompletos: dict[tuple[str, str], tuple[int, int, int]] = {}
        # Provedor aguardando a sincronia (evento legado `letra_fonte`):
        # guarda p/ combinar numa tela só, sem tela separada do provedor.
        self._provedor_letra_pendente: dict[tuple[str, str], str] = {}
        self.concorrencia = 1  # max_workers configurado (o cli informa)
        self._aviso: str = ""
        self._aviso_ate: float = 0.0
        self._feitas_max = 0
        self._total_max = 0
        self._ultimo_titulo: str | None = None
        self._ultima_fracao: tuple[int, int] | None = None
        # Anel do iOS em unidades finas (ver `_anel_locked`).
        self.escala = escala_do_ambiente() if escala is None else max(1, min(int(escala), ESCALA_MAX))
        self.batida = batida_do_ambiente() if batida is None else max(0.0, batida)
        # Base cumulativa da rodada (delegado da fila): o anel nasce
        # onde o consumidor parou, nunca em zero.
        base_n, base_m = anel_base or (0, 0)
        self._anel_base_n = max(0, int(base_n))
        self._anel_base_m = max(self._anel_base_n, int(base_m))
        # Piso da partida: o numerador que ela já mandou (ex.: 3/6) é o
        # mínimo do modo completo — com vários links a reserva dá
        # denominador antes do 1º álbum e recomeçar em zero fazia o
        # a-Shell rejeitar as batidas até passar do numerador (devin
        # PR #168). Separado da base de faixas da rodada.
        self._piso_partida, self._piso_partida_m = _partida.ultimo_anel()
        self._anel_n = max(self._anel_base_n, self._piso_partida)  # nunca volta
        self._anel_m = self._anel_base_m
        # Par CALCULADO (contas da rodada) separado do EXIBIDO
        # (`_anel_enviado`, já com a correção do `_enviar`): realimentar
        # o cálculo com o par corrigido reaplicava o deslocamento a
        # cada tique e o anel andava sozinho (devin PR #171).
        self._anel_calculado: tuple[int, int] = (self._anel_n, self._anel_m)
        self._anel_parado_desde = self._inicio
        self._batidas = 0  # unidades que a batida já somou à parada atual
        self._anel_enviado: tuple[int, int] = (self._anel_base_n, self._anel_base_m)
        # Piso do que já foi ENVIADO ao `progress` (defesa do `_enviar`):
        # nenhum caminho pode mandar `done` menor que este, nem fração
        # menor que a maior já enviada.
        self._piso_enviado = max(self._anel_base_n, self._piso_partida)
        self._fracao_enviada = self._anel_base_n / self._anel_base_m if self._anel_base_m else 0.0
        self._correcao_envio = 0  # deslocamento da auto-cura do `_enviar`
        self._fracao_max = self._fracao_enviada  # maior fração do anel
        # Mapa afim real->exibido (a + s*real): reescala quando o total
        # real cresce além da reserva, p/ a fração não recuar sem
        # inflar o denominador além do total real da rodada.
        self._mapa_a = 0.0
        self._mapa_s = 1.0
        self._real_m_max = self._anel_base_m  # maior total real já visto
        self._progress_ok = False  # algum `progress` já funcionou
        self.travamento = ""  # preenchido pelo vigia se o download parou
        self.vigia: vigia.Vigia | None = None
        self._sessao: dict[str, Any] = {}
        self._tarefa: asyncio.Task[None] | None = None
        # Fila única (`dl --atalho @fila`): só preenchido nesse modo.
        self.fila_ativa = False
        self.modo_retry = modo_retry  # retry da fila: banner/resumo próprios
        self.sem_resumo = False  # sem falha/ocupada: só o texto do cli
        self._retry_nome = ""
        self._retry_falta = 0
        self._fila_indice = 0
        self._fila_total = 0
        self._fila_espera = 0
        # (link, programa, nome conhecido, motivo curto)
        self._fila_falharam: list[tuple[str, str, str, str]] = []
        self._fila_parciais = 0  # links parciais (X/Y prontas) da rodada
        self._fila_falhas_completas = 0  # links 0 prontas já representados no bloco
        self._fila_link_inicio = 0  # lançamentos antes do link atual (anel)
        self._fila_delegados_inicio = 0  # delegados antes do link atual
        # (nome, motivo) de lançamento que falhou ANTES de emitir
        # evento (discografia: metadados do álbum indisponíveis): sem
        # registro ele ficava fora da contagem e o link parecia
        # completo (devin-ai #158).
        self._falhas_sem_evento: list[tuple[str, str]] = []
        self._fila_falhas_sem_evento_inicio = 0
        self._delegados: list[dict[str, Any]] = []  # itens do outro programa
        self.delegando = False  # delegado cuidando do banner agora
        # Sessão externa: este processo é o delegado de um link da fila.
        self.sessao_externa = sessao_externa_fila
        # ``--abrir-pasta`` efetivo desta rodada (flag ou config do
        # perfil; o cli informa): atravessa no JSON interno p/ o pai
        # abrir as pastas deste item quando o delegado não abre.
        self.pedido_abrir_pasta = False
        # Destino sem lançamento (``--tag-only`` delegado: raiz do
        # perfil do dono), p/ o JSON levar a pasta certa ao pai.
        self.pastas_sem_lancamento: list[str] = []
        # --dry-run/--tag-only: sucesso sem eventos de download não é falha.
        self.sem_download = sem_download
        if sessao_externa_fila:
            self.fila_ativa = True
            if "/" in posicao_fila:
                indice, _, total = posicao_fila.partition("/")
                self._fila_indice = int(indice) if indice.isdigit() else 0
                self._fila_total = int(total) if total.isdigit() else 0
        self.emite_sessao = False  # True quando nenhum hook abriu a sessão de eventos
        # Avisos/erros intermediários recolhidos (nunca impressos no caminho):
        # o resumo dobra os relevantes; motivo de falha sem lançamento
        # (login, fila ocupada, link não reconhecido) sai daqui.
        self.avisos: list[str] = []
        self._avisos_vistos: set[str] = set()
        self._avisos_extra = 0
        # Texto final único quando não há resumo de download (retry sem
        # falha/ocupada): sai só ele, no lugar do resumo.
        self.texto_final = ""
        # Erro fatal do comando (auth/rede/API ao buscar o link): o
        # motivo dobra no resumo/JSON e o ok vira False mesmo se um
        # lançamento anterior concluiu (devin-ai #158).
        self.erro_fatal = ""

    def registrar_aviso(self, texto: Any) -> None:
        """Recolhe um aviso/erro intermediário p/ o resumo (thread-safe)."""
        linhas = limpar_aviso(texto)
        if not linhas:
            return
        with self._trava:
            for linha in linhas:
                if linha in self._avisos_vistos:
                    continue
                self._avisos_vistos.add(linha)
                if len(self.avisos) < AVISOS_MAX:
                    self.avisos.append(linha)
                else:
                    self._avisos_extra += 1

    def registrar_erro_fatal(self, texto: Any) -> None:
        """Erro que encerra o comando: motivo no resumo e no JSON.

        Registrado ANTES de fechar a sessão -- depois do resumo o
        motivo não tem onde entrar (e nada pode sair após ele).
        """
        linhas = limpar_aviso(texto)
        if linhas and not self.erro_fatal:
            self.erro_fatal = linhas[0]
        self.registrar_aviso(texto)

    def registrar_falha_sem_evento(self, nome: Any, motivo: Any = "") -> None:
        """Lançamento que falhou antes de qualquer evento dele.

        Entra na contagem do resumo/JSON como item falho com nome e
        motivo: a discografia delegada não fecha completa só com os
        álbuns que anunciaram, e a fila guarda o link p/ o retry.
        """
        registro = (
            " ".join(str(nome or "").split()),
            " ".join(str(motivo or "").split()),
        )
        with self._trava:
            if registro not in self._falhas_sem_evento:
                self._falhas_sem_evento.append(registro)
        if registro[1]:
            self.registrar_aviso(f"{registro[0]}: {registro[1]}" if registro[0] else registro[1])

    def definir_texto_final(self, texto: Any) -> None:
        """Texto final único (retry sem falha/ocupada), sem resumo depois."""
        linhas = limpar_aviso(texto) or [" ".join(_ANSI.sub("", str(texto or "")).split())]
        self.texto_final = "\n".join(linha for linha in linhas if linha)
        self.sem_resumo = True

    # -- eventos -----------------------------------------------------------
    def ao_evento(self, ev: Mapping[str, Any]) -> None:
        """Assinante de `events.assinar`. Roda na thread de quem emitiu."""
        try:
            nome = ev.get("evento")
            with self._trava:
                if nome == "lancamento_iniciado":
                    self._lancamento_iniciado(ev)
                elif nome == "faixa":
                    self._faixa(ev)
                elif nome == "faixa_fase":
                    self._faixa_fase(ev)
                elif nome == "registrar_itens":
                    self._registrar_itens(ev)
                elif nome == "espera_demora":
                    self._espera_demora(ev)
                elif nome == "lancamento_concluido":
                    self._lancamento_concluido(ev)
                elif nome == "sessao_concluida":
                    self._sessao = dict(ev)
        except Exception as exc:
            logger.debug("atalho: evento ignorado (%s)", exc, exc_info=True)

    def _obter(
        self, pasta: str, tipo: str = "", item_id: Any = "", *, novo_pedido: bool = False
    ) -> _Lancamento:
        """Lançamento do evento: identidade (tipo, id) manda na pasta.

        A pasta muda no caminho (provisória ``[FLAC]`` renomeada p/ a
        qualidade real, vídeo direto anunciado sem extensão e
        concluído com ``.mp4``, vídeo do álbum na raiz de vídeo):
        correlacionar só por ela duplicava nome/contagem no resumo.
        E normalizar a pasta fundia lançamentos distintos que só
        diferem pelo colchete (playlists ``Favoritas`` e
        ``Favoritas [FLAC]``). Com identidade, cada um é um só;
        faixa e vídeo de mesmo ID não se misturam (o tipo difere).
        Sem identidade, vale a pasta exata/subpasta de sempre."""
        tipo = str(tipo or "").strip().lower()
        ident = str(item_id or "").strip()
        if tipo and ident:
            # Mesmo lançamento pedido de novo na rodada (álbum áudio e
            # depois --so-videos na fila): registro já concluído não é
            # reusado, senão o 2º pedido sobrescreve o 1º no resumo.
            candidatos_id = [
                existente
                for existente in self._lancs.values()
                if existente.tipo.strip().lower() == tipo and existente.item_id == ident
            ]
            abertos = [c for c in candidatos_id if c.fim is None]
            if abertos:
                self._atual = abertos[-1].chave
                return abertos[-1]
            if candidatos_id and not novo_pedido:
                self._atual = candidatos_id[-1].chave
                return candidatos_id[-1]
        chave = events._chave_pasta(pasta)
        if (
            novo_pedido
            and tipo
            and ident
            and any(
                existente.tipo.strip().lower() == tipo
                and existente.item_id == ident
                and existente.fim is not None
                for existente in self._lancs.values()
            )
        ):
            chave = f"{chave}#{tipo}:{ident}#{len(self._lancs) + 1}"
        lanc: _Lancamento | None = self._lancs.get(chave)
        if (
            lanc is not None
            and tipo
            and ident
            and lanc.item_id
            and (lanc.tipo.strip().lower() != tipo or lanc.item_id != ident)
        ):
            lanc = None  # mesma pasta, outro lançamento: não funde
            chave = f"{chave}#{tipo}:{ident}"
        if lanc is None and self._lancs:
            # Faixa/vídeo grava em subpasta (disco, pasta de vídeos) ou o
            # anúncio é o arquivo dentro da pasta: é o MESMO lançamento,
            # não um fantasma sem metadados roubando o banner.
            candidatos = [
                item
                for item in self._lancs.values()
                if (chave.startswith(item.chave + os.sep) or item.chave.startswith(chave + os.sep))
                and not (
                    tipo
                    and ident
                    and item.item_id
                    and (item.tipo.strip().lower() != tipo or item.item_id != ident)
                )
            ]
            if candidatos:
                lanc = max(candidatos, key=lambda item: len(item.chave))
                if tipo and ident and not lanc.item_id:
                    lanc.tipo = tipo
                    lanc.item_id = ident
                self._atual = lanc.chave
                return lanc
        if lanc is None:
            lanc = _Lancamento(
                chave=chave,
                pasta=events._chave_pasta(pasta),
                indice=len(self._lancs) + 1,
                inicio=self._relogio(),
                tipo=tipo,
                item_id=ident,
            )
            self._lancs[chave] = lanc
        elif tipo and ident and not lanc.item_id:
            lanc.tipo = tipo
            lanc.item_id = ident
        self._atual = lanc.chave
        return lanc

    def _lancamento_iniciado(self, ev: Mapping[str, Any]) -> None:
        lanc = self._obter(
            str(ev.get("pasta") or ""),
            str(ev.get("tipo") or ""),
            ev.get("id"),
            novo_pedido=True,
        )
        lanc.tipo = str(ev.get("tipo") or lanc.tipo)
        lanc.titulo = str(ev.get("titulo") or lanc.titulo)
        lanc.artista = str(ev.get("artista") or lanc.artista)
        lanc.faixas = max(lanc.faixas, int(ev.get("faixas") or 0))
        self._ordem_lanc(lanc.chave)  # ordem do álbum/link na fila
        self._etapa = ""
        self._etapa_fase = ""

    def _avisar(self, texto: str) -> None:
        self._aviso = texto
        self._aviso_ate = self._relogio() + AVISO_S

    def _ordem_lanc(self, lanc_chave: str) -> int:
        """Ordem de aparição do lançamento (álbum/link da fila)."""
        if lanc_chave not in self._ordem_lancs:
            self._seq_lanc += 1
            self._ordem_lancs[lanc_chave] = self._seq_lanc
        return self._ordem_lancs[lanc_chave]

    @staticmethod
    def _posicao_numero(numero: str) -> int:
        """Posição numérica do item: ``26/27``→26, ``01.01``→1001, ``7``→7."""
        texto = str(numero or "").strip()
        atual, _, _total = texto.partition("/")
        if atual.isdigit():
            return int(atual)
        disco, ponto, faixa = atual.partition(".")
        if ponto and disco.isdigit() and faixa.isdigit():
            return int(disco) * 1000 + int(faixa)
        return 0

    def _ordem_item(self, lanc: _Lancamento, chave: tuple[str, str], numero: str) -> tuple[int, int, int]:
        """Ordem do item no buffer: lançamento, posição, 1ª aparição.

        A posição é a geral quando ela existe (álbum misto/retry:
        faixa 22 e vídeo 4 são 22 e 26 de 27), senão o número da
        coleção (playlist/mix/álbum). Item sem posição conhecida entra
        depois dos conhecidos, na ordem em que apareceu."""
        ordem = self._ordem_itens.get(chave)
        if ordem is None:
            self._seq_tela += 1
            posicao = self._posicao_numero(numero)
            ordem = (self._ordem_lanc(lanc.chave), posicao or 10**9, self._seq_tela)
            self._ordem_itens[chave] = ordem
        return ordem

    def _enfileirar_etapa(
        self,
        lanc: _Lancamento,
        faixa_id: str,
        numero: str,
        nome: str,
        etapa: str,
        *,
        terminal: bool = False,
        tipo_item: str = "",
        posicao_geral: str = "",
    ) -> None:
        """Entra uma tela no buffer ordenado do item.

        Repetição consecutiva da mesma etapa no mesmo item não duplica
        (ex.: `baixando` reemitido). Fora isso nenhuma etapa é
        descartada/coalescida: o buffer guarda as etapas completas de
        cada faixa/vídeo e o banner as mostra em bloco, na ordem do
        álbum/fila, mesmo com eventos paralelos intercalados -- o
        download não espera o banner. A chave separa tipo e posição
        geral: faixa e vídeo de mesmo ID (e o mesmo item em duas
        posições) não apagam um ao outro.
        """
        chave = self._chave_item(lanc.chave, faixa_id, tipo_item, posicao_geral)
        if not terminal and self._ultima_etapa_faixa.get(chave) == etapa:
            return
        self._ultima_etapa_faixa[chave] = etapa
        ordem = self._ordem_item(lanc, chave, numero)
        if terminal:
            self._itens_incompletos.pop(chave, None)
        else:
            self._itens_incompletos.setdefault(chave, ordem)
        self._seq_tela += 1
        self._telas_etapa.append(
            _TelaEtapa(
                chave=chave,
                numero=numero,
                total=lanc.faixas,
                nome=" ".join(str(nome or "").split()),
                etapa=etapa,
                terminal=terminal,
                criada=self._relogio(),
                prefixo=self._prefixo_fila(),
                tipo_item=tipo_item,
                explicitar_tipo=tipo_item == "video" and lanc.tipo.strip().lower() != "video",
                ordem=ordem,
                seq=self._seq_tela,
            )
        )
        # Buffer ordenado: item anterior (e, dentro dele, evento
        # anterior) sempre na frente, tenha chegado quando for.
        self._telas_etapa.sort(key=lambda tela: (tela.ordem, tela.seq))

    @staticmethod
    def _chave_item(
        lanc_chave: str, faixa_id: str, tipo_item: str = "", posicao_geral: str = ""
    ) -> tuple[str, str]:
        """Identidade do item dentro do lançamento p/ tela/voo/contagem."""
        return (lanc_chave, f"{tipo_item}:{faixa_id}:{posicao_geral}")

    def _liberar_buffer(self, lanc_chave: str = "") -> None:
        """Item sem terminal não trava o buffer p/ sempre.

        Lançamento concluído (ou troca de link) encerra os itens
        incompletos dele: as telas que já estão no buffer drenam na
        ordem e o item seguinte entra, mesmo se um terminal nunca
        chegou (falha fatal/cancelamento)."""
        if lanc_chave:
            self._itens_incompletos = {
                chave: ordem for chave, ordem in self._itens_incompletos.items() if chave[0] != lanc_chave
            }
        else:
            self._itens_incompletos = {}

    def _registrar_itens(self, ev: Mapping[str, Any]) -> None:
        """Ordem dos selecionados antes do pool: posição anterior sem
        etapa ainda (buscando capa/preparando) já segura o banner --
        vídeo seguinte não aparece antes da faixa anterior (devin)."""
        lanc = self._obter(
            str(ev.get("pasta") or ""),
            str(ev.get("lancamento_tipo") or ""),
            ev.get("lancamento_id"),
        )
        self._ordem_lanc(lanc.chave)
        for item in ev.get("itens") or []:
            if not isinstance(item, Mapping):
                continue
            posicao_geral = str(item.get("posicao_geral") or "").strip()
            numero = posicao_geral or str(item.get("numero") or "").strip()
            tipo_item = str(item.get("tipo_item") or "").strip().lower()
            chave = self._chave_item(lanc.chave, str(item.get("id") or ""), tipo_item, posicao_geral)
            ordem = self._ordem_item(lanc, chave, numero)
            # Já terminal (registro tardio/repetido) não volta a segurar.
            terminal = f"{tipo_item}:{item.get('id') or ''}:{posicao_geral}"
            if terminal not in lanc.terminais:
                self._itens_incompletos.setdefault(chave, ordem)

    def _faixa_fase(self, ev: Mapping[str, Any]) -> None:
        """Fase de uma faixa em voo (baixando/letra/capa/tags/esperando).

        Evento interno: alimenta a tela sequencial (faixa atual) e a
        contagem em voo por fase do paralelo. Espera/retry preempta."""
        lanc = self._obter(
            str(ev.get("pasta") or ""),
            str(ev.get("lancamento_tipo") or ""),
            ev.get("lancamento_id"),
        )
        fase = str(ev.get("fase") or "").strip().lower()
        if fase not in FASES:
            return
        faixa_id = str(ev.get("id") or ev.get("numero") or "")
        # Banner usa a posição geral da rodada quando ela existe
        # (álbum misto/retry: `[26/27]`, mesmo denominador do anel);
        # o número do terminal (`04/05` do vídeo) fica no terminal.
        posicao_geral = str(ev.get("posicao_geral") or "").strip()
        numero = posicao_geral or str(ev.get("numero") or "").strip()
        tipo_item = str(ev.get("tipo_item") or "").strip().lower()
        titulo_faixa = str(ev.get("titulo") or "").strip()
        chave_faixa = self._chave_item(lanc.chave, faixa_id, tipo_item, posicao_geral)
        self._etapa_fase = fase
        if fase == "letra_fonte":
            # Compatibilidade: provedor sozinho NÃO vira tela separada.
            # Fica pendente e combina com a sincronia na tela seguinte
            # (`<Provedor> - sincronizada/não sincronizada`).
            provedor = provedor_letra(ev.get("detalhe"))
            if provedor:
                self._provedor_letra_pendente[chave_faixa] = provedor
            etapa = ""
            self._etapa = "Letra"
        elif fase in (
            "letra_sync",
            "letra_sem_sync",
            "letra_sync_bilingue",
            "letra_sem_sync_bilingue",
        ):
            # Uma tela só: provedor real vencedor (detalhe do evento ou
            # o pendente legado) + sincronia (+ BILINGUAL), inteira.
            provedor = provedor_letra(ev.get("detalhe")) or self._provedor_letra_pendente.pop(chave_faixa, "")
            self._provedor_letra_pendente.pop(chave_faixa, None)
            etapa = etapa_letra(
                provedor,
                fase in ("letra_sync", "letra_sync_bilingue"),
                bilingue=fase.endswith("_bilingue"),
            )
            self._etapa = etapa
        elif fase == "sem_letra":
            # Sem letra: nenhum provedor, nem o pendente de uma busca
            # anterior da mesma faixa.
            self._provedor_letra_pendente.pop(chave_faixa, None)
            etapa = ETAPAS_ESCALONADAS[fase]
            self._etapa = etapa
        else:
            etapa = ETAPAS_ESCALONADAS.get(fase, "")
            self._etapa = FASES[fase][0]
        self._em_voo[chave_faixa] = {
            "numero": numero,
            "titulo": titulo_faixa,
            "fase": fase,
            "etapa": etapa or self._etapa,
        }
        if etapa and fase != "esperando":
            self._enfileirar_etapa(
                lanc,
                faixa_id,
                numero,
                titulo_faixa,
                etapa,
                tipo_item=tipo_item,
                posicao_geral=posicao_geral,
            )
        if fase == "esperando":
            detalhe = str(ev.get("detalhe") or "").strip()
            _fase, tela, _espera = classificar_etapa(detalhe) if detalhe else ("", "", False)
            self._avisar(tela or "⚠ Tidal lento")

    def _espera_demora(self, ev: Mapping[str, Any]) -> None:
        """Retry/429 sem faixa: contagem regressiva em <= 32 caracteres.

        Texto puro, sem ANSI/JSON; não cria faixa em voo fantasma.
        """
        from tidal_dl.auxiliares.demora import tela_espera_atalho

        espera = float(ev.get("espera_s") or 0.0)
        if espera < 4.0:
            return  # espera curta conhecida não preempta o banner
        motivo = str(ev.get("motivo") or "")
        rotulos = {
            "pausa": f"Pausa · volta em {_duracao_texto(espera)}",
            "banda": f"Limite de banda · {_duracao_texto(espera)}",
            "aguardando_vaga": f"Aguardando vaga · {_duracao_texto(espera)}",
        }
        if motivo in rotulos:
            # Motivo + retorno em <= 32 caracteres (pausa --delay 20
            # ficava muda no banner; devin-ai #158).
            self._aviso = rotulos[motivo][:32]
            self._aviso_ate = self._relogio() + max(AVISO_S, espera)
            return
        texto = tela_espera_atalho(
            str(ev.get("servico") or "Tidal"),
            proxima_em=espera,
            tentativa=int(ev.get("tentativa") or 0),
            total_tentativas=int(ev.get("tentativas") or 0),
        )
        self._aviso = texto[:32]
        self._aviso_ate = self._relogio() + max(AVISO_S, espera)

    def _faixa(self, ev: Mapping[str, Any]) -> None:
        lanc = self._obter(
            str(ev.get("pasta") or ""),
            str(ev.get("lancamento_tipo") or ""),
            ev.get("lancamento_id"),
        )
        situacao = str(ev.get("situacao") or "")
        if situacao not in _SITUACOES_FINAIS:
            return
        faixa_id = str(ev.get("id") or ev.get("numero") or "")
        posicao_geral = str(ev.get("posicao_geral") or "").strip()
        numero = posicao_geral or str(ev.get("numero") or "").strip()
        tipo_item = str(ev.get("tipo_item") or "").strip().lower()
        # Contagem por tipo+posição: faixa e vídeo de mesmo ID contam
        # os dois (o anel fecha em 27/27, não para em 26/27), e o
        # mesmo item em duas posições conta nas duas.
        chave_terminal = f"{tipo_item}:{faixa_id}:{posicao_geral}"
        lanc.terminais[chave_terminal] = situacao
        chave_faixa = self._chave_item(lanc.chave, faixa_id, tipo_item, posicao_geral)
        self._em_voo.pop(chave_faixa, None)
        self._provedor_letra_pendente.pop(chave_faixa, None)
        titulo_terminal = str(ev.get("titulo") or "").strip()
        ja_existia = situacao == "pulada" or (
            situacao == "concluido"
            and (ev.get("nova") is False or "já existente" in str(ev.get("motivo") or "").lower())
        )
        if situacao == "falha":
            self._enfileirar_etapa(
                lanc,
                faixa_id,
                numero,
                titulo_terminal,
                "Falha",
                terminal=True,
                tipo_item=tipo_item,
                posicao_geral=posicao_geral,
            )
        elif ja_existia:
            self._enfileirar_etapa(
                lanc,
                faixa_id,
                numero,
                titulo_terminal,
                "Já existia ✓",
                terminal=True,
                tipo_item=tipo_item,
                posicao_geral=posicao_geral,
            )
        elif situacao == "concluido":
            # Vídeo é Pronto mesmo dentro do álbum/playlist (antes
            # saía Pronta, igual à faixa, e confundia no misto).
            pronta = "Pronto ✓" if tipo_item == "video" or lanc.rotulo == "Vídeo" else "Pronta ✓"
            self._enfileirar_etapa(
                lanc,
                faixa_id,
                numero,
                titulo_terminal,
                pronta,
                terminal=True,
                tipo_item=tipo_item,
                posicao_geral=posicao_geral,
            )
        if situacao == "falha":
            # Falha é terminal do item e entra na ordem dele no buffer
            # (sem aviso preemptando fora de ordem); motivo vai ao resumo.
            titulo = str(ev.get("titulo") or "").strip()
            lanc.falhas[chave_terminal] = f"{numero.zfill(2)} {titulo}".strip()
            lanc.motivos[chave_terminal] = motivo_curto(ev.get("motivo"))
        else:
            lanc.falhas.pop(chave_terminal, None)
            lanc.motivos.pop(chave_terminal, None)
            titulo = str(ev.get("titulo") or "").strip()
            if titulo or numero:
                self._ultima_pronta = (numero, titulo)
            self._etapa_fase = ""
            self._etapa = f"Faixa {numero} pulada" if situacao == "pulada" and numero else ""

    def _lancamento_concluido(self, ev: Mapping[str, Any]) -> None:
        lanc = self._obter(str(ev.get("pasta") or ""), str(ev.get("tipo") or ""), ev.get("id"))
        destinos = ev.get("pastas")
        if isinstance(destinos, (list, tuple)):
            lanc.pastas = [str(p) for p in destinos if str(p or "").strip()]
        elif ev.get("pasta"):
            lanc.pastas = [str(ev["pasta"])]
        lanc.titulo = str(ev.get("titulo") or lanc.titulo)
        lanc.artista = str(ev.get("artista") or lanc.artista)
        lanc.tipo = str(ev.get("tipo") or lanc.tipo)
        lanc.completo = bool(ev.get("completo"))
        lanc.novas = int(ev.get("faixas_novas") or 0)
        lanc.resumo = dict(ev.get("resumo") or {})
        lanc.fim = self._relogio()
        for chave_voo in [c for c in self._em_voo if c[0] == lanc.chave]:
            del self._em_voo[chave_voo]
        # Item sem terminal (falha fatal) não trava o buffer: as telas
        # dele drenam na ordem e o próximo item entra.
        self._liberar_buffer(lanc.chave)
        if lanc.completo:
            self._etapa = "Concluído"
            self._etapa_fase = ""
        elif self._telas_etapa:
            # Telas pendentes no buffer mostram Pronta/Falha na ordem;
            # aviso de parcial preemptando quebraria a sequência (o
            # resumo final traz o parcial X/Y com motivo).
            pass
        elif lanc.prontas and lanc.faixas:
            # Parcial é estado próprio: X/Y prontas, nunca "incompleto" seco.
            self._avisar(f"⚠ Parcial · {lanc.prontas}/{lanc.faixas} prontas")
        else:
            incompleto = "incompleta" if lanc.rotulo in ("Playlist", "Faixa") else "incompleto"
            self._avisar(f"⚠ {lanc.rotulo} {incompleto}")

    # -- fila de links -----------------------------------------------------
    def definir_link(
        self,
        indice: int,
        total: int,
        espera: int,
        *,
        retry: bool = False,
        nome: str = "",
        falta: int = 0,
    ) -> None:
        """O consumidor da fila vai começar o link `indice` de `total`.

        O anel é CUMULATIVO na rodada: trocar de link NÃO zera nada —
        o a-Shell guarda o maior `done` enviado e rejeita menor, então
        o álbum seguinte continua acima do anterior (offset dos links
        já feitos). Só o título/resumo por link usa o recorte novo
        (prefixo `Fila i/N`); bytes parciais do link anterior saem da
        conta p/ não contar duas vezes.
        """
        with self._trava:
            self.fila_ativa = True
            if indice != self._fila_indice:
                self._fila_link_inicio = len(self._lancs)
                self._fila_delegados_inicio = len(self._delegados)
                self._fila_falhas_sem_evento_inicio = len(self._falhas_sem_evento)
                progresso_bytes.reiniciar()
                self._anel_parado_desde = self._relogio()
            self._fila_indice = indice
            self._fila_total = total
            self._fila_espera = espera
            if retry:
                self.modo_retry = True
            self._retry_nome = " ".join(str(nome or "").split())
            self._retry_falta = max(0, int(falta or 0))
            self._etapa = ""
            self._etapa_fase = ""
            self._em_voo = {}
            self._ultima_pronta = None
            self._aviso = ""
            # Troca de link: o buffer do link anterior drena na ordem
            # da fila antes das telas do link novo (etapas completas,
            # com o prefixo do link delas), sem travar o download do
            # link novo. Item anterior sem terminal é liberado p/ não
            # segurar a fila p/ sempre.
            self._liberar_buffer()
            self._ultima_etapa_faixa = {}
            self._provedor_letra_pendente = {}

    def registrar_link_falho(self, link: str, programa: str = "", nome: str = "", motivo: str = "") -> None:
        """Link da rodada que não baixou inteiro.

        Parcial (delegado com itens, ou nativo com faixas prontas/falhas)
        já aparece no bloco do lançamento com nome, X/Y e motivo: não
        duplica como "link que falhou" com ID. Só o link inteiro falho
        (sem lançamento) entra no bloco, com nome conhecido e motivo
        curto -- nunca "saiu com código 1"."""
        with self._trava:
            self.fila_ativa = True
            registro_programa = programa or programa_do_link(link) or "tidal"
            # Classifica o LINK inteiro (discografia = vários álbuns):
            # parcial se algo ficou pronto e algo faltou, venha de onde vier.
            delegados_do_link = [d for d in self._delegados if d.get("_link") == link]
            if any(d["falhas"] or not d["ok"] for d in delegados_do_link):
                if sum(int(d.get("prontas") or 0) for d in delegados_do_link):
                    self._fila_parciais += 1
                else:
                    self._fila_falhas_completas += 1
                return
            todos = list(self._lancs.values())
            do_link = todos[self._fila_link_inicio :] if self.fila_ativa else todos
            sem_evento = self._falhas_sem_evento[self._fila_falhas_sem_evento_inicio :]
            if sem_evento or any(lanc.falhas or lanc.completo is False for lanc in do_link):
                prontas_link = sum(
                    max(
                        lanc.prontas,
                        self._estatisticas(lanc)["novas"] + self._estatisticas(lanc)["puladas"],
                    )
                    for lanc in do_link
                )
                if prontas_link:
                    self._fila_parciais += 1
                else:
                    self._fila_falhas_completas += 1
                return
            registro = (
                link,
                registro_programa,
                " ".join(str(nome or "").split()),
                motivo_curto(motivo) if motivo else "",
            )
            if registro not in self._fila_falharam:
                self._fila_falharam.append(registro)

    @staticmethod
    def _total_delegado(fonte: Mapping[str, Any]) -> int:
        """Total de faixas do delegado, sem inventar faixa da falha.

        Zero explícito é preservado: álbum que falhou antes dos
        metadados vem com ``total=0`` e ``falhas=1`` (a falha é do
        álbum, não uma faixa) e somá-la inflava o resumo de 4/4 p/
        4/5 (devin-ai #158). Só campo omitido/``None`` (JSON antigo
        sem o campo) infere prontas + falhas.
        """
        if fonte.get("total") is not None:
            return int(fonte.get("total") or 0)
        prontas = int(fonte.get("prontas") or 0) or (
            int(fonte.get("novas") or 0) + int(fonte.get("puladas") or 0)
        )
        return prontas + int(fonte.get("falhas") or 0)

    def registrar_delegado(
        self,
        programa: str,
        link: str,
        dados: Mapping[str, Any] | None,
        ok: bool,
        nome_conhecido: str = "",
    ) -> None:
        """Item baixado pelo outro programa, para o resumo final único.

        O JSON interno do delegado é lido e agregado MESMO com código de
        saída 1: código 1 com itens e X/Y prontas é parcial, não descarte.
        Nome: o do JSON; sem ele (ou só ID), o nome conhecido da fila
        (cache/item); só então o rótulo com ID. Faltaram/motivo do JSON
        atravessam para o resumo."""
        itens = []
        if dados and isinstance(dados.get("itens"), list):
            itens = [i for i in dados["itens"] if isinstance(i, Mapping)]
        conhecido = " ".join(_ANSI.sub("", str(nome_conhecido or "")).split())
        with self._trava:
            self.fila_ativa = True
            if itens:
                for item in itens:
                    nome = " ".join(_ANSI.sub("", str(item.get("nome") or "")).split())
                    # Nome que é só o ID do link perde para o nome
                    # conhecido; nome numérico de verdade (playlist
                    # `2026`) vale.
                    chave_link = chave_geral(link)
                    if conhecido and (not nome or nome == (chave_link[2] if chave_link else "")):
                        nome = conhecido
                    faltaram = []
                    if isinstance(item.get("faltaram"), list):
                        for falta in item["faltaram"]:
                            if isinstance(falta, Mapping):
                                faltaram.append(
                                    {
                                        "numero": str(falta.get("numero") or ""),
                                        "titulo": str(falta.get("titulo") or ""),
                                        "motivo": motivo_curto(falta.get("motivo")),
                                    }
                                )
                    self._delegados.append(
                        {
                            "programa": str(item.get("programa") or programa),
                            "tipo": str(item.get("tipo") or "Álbum"),
                            "nome": nome or conhecido or rotulo_com_nome(link),
                            "novas": int(item.get("novas") or 0),
                            "puladas": int(item.get("puladas") or 0),
                            "prontas": int(
                                item.get("prontas")
                                or (int(item.get("novas") or 0) + int(item.get("puladas") or 0))
                            ),
                            "total": self._total_delegado(item),
                            "falhas": int(item.get("falhas") or 0),
                            "faltaram": faltaram,
                            "motivo": motivo_curto(item.get("motivo"))
                            if item.get("motivo")
                            else (faltaram[0]["motivo"] if faltaram else ""),
                            "parcial": bool(item.get("parcial")),
                            "pastas": pastas_do_json(item.get("pastas")),
                            "abrir_pasta": bool(item.get("abrir_pasta") or (dados or {}).get("abrir_pasta")),
                            "ok": bool(item.get("ok", ok))
                            or bool(
                                not int(item.get("falhas") or 0)
                                and not faltaram
                                and int(item.get("total") or 0)
                                and int(item.get("prontas") or 0) >= int(item.get("total") or 0)
                            ),
                            "_link": link,
                        }
                    )
            else:
                self._delegados.append(
                    {
                        "programa": programa,
                        "tipo": "Álbum",
                        "nome": conhecido or rotulo_com_nome(link),
                        "novas": int((dados or {}).get("novas") or 0),
                        "puladas": int((dados or {}).get("puladas") or 0),
                        "prontas": int((dados or {}).get("prontas") or 0),
                        "total": self._total_delegado(dados or {}),
                        "falhas": int((dados or {}).get("falhas") or 0),
                        "faltaram": [],
                        "motivo": motivo_curto((dados or {}).get("motivo"))
                        if (dados or {}).get("motivo")
                        else "",
                        "parcial": bool((dados or {}).get("parcial")),
                        "pastas": pastas_do_json((dados or {}).get("pastas")),
                        "abrir_pasta": bool((dados or {}).get("abrir_pasta")),
                        "ok": ok
                        or bool(
                            not int((dados or {}).get("falhas") or 0)
                            and int((dados or {}).get("total") or 0)
                            and int((dados or {}).get("prontas") or 0) >= int((dados or {}).get("total") or 0)
                        ),
                        "_link": link,
                    }
                )
            # Total final do anel do delegado (JSON interno): o
            # consumidor adota como piso — o a-Shell já viu esse
            # `done`, e o próximo link continua acima dele mesmo se
            # a batida/reescala do delegado inflou o anel além das
            # faixas reais. Delegado antigo sem o campo: o offset
            # das faixas dele entra pelas contas cumulativas.
            anel_final = (dados or {}).get("anel")
            if isinstance(anel_final, Mapping):
                try:
                    final_n = int(anel_final.get("feito") or 0)
                    final_m = int(anel_final.get("total") or 0)
                except (TypeError, ValueError):
                    final_n = final_m = 0
                if final_m > 0 and final_n >= 0:
                    final_n = min(final_n, final_m)
                    # O final do delegado é par EXIBIDO: entra nas
                    # contas sem a correção de envio, senão ela soma
                    # de novo por cima dele no próximo `_enviar`.
                    self._anel_n = max(self._anel_n, final_n - self._correcao_envio)
                    self._anel_m = max(self._anel_m, final_m - self._correcao_envio, self._anel_n)
                    self._piso_enviado = max(self._piso_enviado, final_n)
                    fracao_final = final_n / final_m
                    self._fracao_max = max(self._fracao_max, fracao_final)
                    self._fracao_enviada = max(self._fracao_enviada, fracao_final)
                    self._anel_parado_desde = self._relogio()

    def ultimo_nome(self) -> str:
        """Nome aprendido DESTE link (p/ gravar no item/cache).

        Só quando o link rendeu exatamente um lançamento: link que
        falhou antes de anunciar não herda o nome do item anterior, e
        link de artista (vários álbuns) não ganha o nome de um deles."""
        with self._trava:
            do_link = self._lancs_do_link()
            if len(do_link) != 1:
                return ""
            lanc = do_link[0]
            if not (lanc.artista or lanc.titulo):
                return ""
            return lanc.nome

    def detalhe_link(self) -> dict[str, Any]:
        """Detalhe do link atual (nativo/delegado) p/ fila e resumo.

        Mesmo formato do JSON interno: nome, novas, já estavam
        (puladas), prontas/total, faltaram com motivo e completo real
        (13/13 sem falha é completo, mesmo com código de saída 1)."""
        with self._trava:
            lancs = self._lancs_do_link()
            # Só os delegados DESTE link: conclusão anterior não vaza
            # p/ item nativo que falhou antes de anunciar faixas.
            delegados = list(self._delegados[self._fila_delegados_inicio :])
            sem_evento = list(self._falhas_sem_evento[self._fila_falhas_sem_evento_inicio :])
        detalhe: dict[str, Any] = {
            "nome": "",
            "tipo": "",
            "novas": 0,
            "ja_estavam": 0,
            "prontas": 0,
            "total": 0,
            "falhas": 0,
            "faltaram": [],
            "motivo": "",
            "completo": False,
            "login_expirado": False,
        }
        for lanc in lancs:
            est = self._estatisticas(lanc)
            detalhe["novas"] += est["novas"]
            detalhe["ja_estavam"] += est["puladas"]
            detalhe["prontas"] += est["novas"] + est["puladas"]
            detalhe["total"] += est["total"]
            detalhe["falhas"] += est["falhas"]
            if not detalhe["nome"] and len(lancs) == 1:
                detalhe["nome"] = lanc.nome
                detalhe["tipo"] = lanc.rotulo
            for faixa_id, nome_faixa in lanc.falhas.items():
                numero, _, titulo_faixa = nome_faixa.partition(" ")
                detalhe["faltaram"].append(
                    {
                        "numero": numero,
                        "titulo": titulo_faixa or nome_faixa,
                        "motivo": lanc.motivos.get(faixa_id, "falha no download"),
                    }
                )
            if not detalhe["motivo"] and lanc.motivos:
                detalhe["motivo"] = next(iter(lanc.motivos.values()))
        for delegado in delegados:
            detalhe["novas"] += int(delegado.get("novas") or 0)
            detalhe["ja_estavam"] += int(delegado.get("puladas") or 0)
            detalhe["prontas"] += int(delegado.get("prontas") or 0)
            detalhe["total"] += int(delegado.get("total") or 0)
            detalhe["falhas"] += int(delegado.get("falhas") or 0)
            detalhe["faltaram"].extend(delegado.get("faltaram") or [])
            if not detalhe["nome"]:
                detalhe["nome"] = str(delegado.get("nome") or "")
                detalhe["tipo"] = str(delegado.get("tipo") or "")
            if not detalhe["motivo"]:
                detalhe["motivo"] = str(delegado.get("motivo") or "")
        for nome, motivo in sem_evento:
            detalhe["falhas"] += 1
            detalhe["faltaram"].append(
                {"numero": "", "titulo": nome, "motivo": motivo or "falha no download"}
            )
            if not detalhe["motivo"]:
                detalhe["motivo"] = motivo
        detalhe["completo"] = bool(
            # Vários lançamentos nativos (discografia): álbum que falhou
            # sem anunciar não entra na conta, então não declara completo.
            (len(lancs) == 1 or delegados)
            and not detalhe["falhas"]
            and not detalhe["faltaram"]
            and detalhe["total"]
            and detalhe["prontas"] >= detalhe["total"]
        )
        return detalhe

    def processou(self) -> bool:
        """True se algum lançamento (ou a fila) chegou a rodar.

        O cli usa isto para o código de saída do modo atalho: download que
        rodou e terminou (mesmo com falhas) sai 0, como no qobuz -- é o
        resumo/JSON que diz o que falhou, e um código != 0 faria o iOS
        mostrar erro em vez do resumo. Erro antes de baixar (login, config)
        mantém o código de erro do programa.
        """
        with self._trava:
            return bool(self._lancs or self._falhas_sem_evento) or self.fila_ativa

    def problemas(self) -> int:
        """Contador que só sobe: faixas com falha e álbuns incompletos."""
        with self._trava:
            total = len(self._falhas_sem_evento)
            for lanc in self._lancs.values():
                total += len(lanc.falhas)
                if lanc.completo is False and not lanc.falhas:
                    total += 1
            return total

    def _prefixo_fila(self) -> str:
        """`Fila i/N · ` só quando informa (mais de 1 link na rodada).

        `Fila 1/1 · ` gastava 11 dos 32 caracteres sem dizer nada. No
        retry o prefixo é `Retry i/N · ` (sem `Retry 1/1`; com 1 falho,
        `Retry · ` informa o modo e libera o nome)."""
        if self.modo_retry and self.fila_ativa:
            if self._fila_total > 1:
                return f"Retry {self._fila_indice}/{self._fila_total} · "
            return "Retry · "
        if self.fila_ativa and self._fila_total > 1:
            return f"Fila {self._fila_indice}/{self._fila_total} · "
        return ""

    def _tela_fila(self) -> str:
        if self._fila_espera:
            return f"{self._fila_espera} esperando"
        return "lendo o link"

    def espelhar(self, texto: Any) -> None:
        """Recebe cada mensagem que o terminal mostraria (de qualquer thread).

        A etapa do banner vem do mapa curto (`classificar_etapa`), nunca
        da linha crua truncada; espera/retry preempta a rotação na hora.
        Mensagem desconhecida não apaga a etapa conhecida."""
        vigia.pulso()  # qualquer mensagem do programa é sinal de vida
        fase, tela, espera = classificar_etapa(texto)
        if tela:
            with self._trava:
                self._etapa = tela
                self._etapa_fase = fase
                if espera:
                    self._avisar(tela)

    # -- banner ------------------------------------------------------------
    @staticmethod
    def _feitas_lanc(lanc: _Lancamento) -> int:
        # Álbum encerrado conta inteiro: a barra fecha mesmo se alguma faixa
        # nunca gerou evento (por exemplo, já existia).
        if lanc.completo is None:
            return len(lanc.terminais)
        return max(len(lanc.terminais), lanc.faixas)

    def _totais(self) -> tuple[int, int]:
        # Anel cumulativo da rodada: TODOS os links já feitos contam
        # (nativos e delegados), nunca só o link atual — zerar entre
        # links fazia o a-Shell rejeitar o `done` menor do próximo.
        lancs = list(self._lancs.values())
        feitas = sum(self._feitas_lanc(lanc) for lanc in lancs)
        total = sum(max(lanc.faixas, len(lanc.terminais)) for lanc in lancs)
        for delegado in self._delegados:
            total_delegado = int(delegado.get("total") or 0)
            # Link delegado encerrado conta inteiro no anel (parcial
            # incluso, como o álbum nativo encerrado): o próximo
            # continua acima do total dele.
            feitas += max(total_delegado, int(delegado.get("prontas") or 0))
            total += total_delegado
        total = max(total, self.faixas_esperadas)
        # O total pode crescer, o feito nunca volta (é a regra do `progress`).
        self._feitas_max = max(self._feitas_max, feitas)
        self._total_max = max(self._total_max, total, self._feitas_max)
        return self._feitas_max, self._total_max

    def _total_links(self) -> int:
        if self.fila_ativa and self._fila_total > 1:
            return self._fila_total
        return self.esperados if self.esperados > 1 else 0

    def _links_nao_concluidos(self) -> int:
        """Links da rodada ainda não concluídos (atual incluso)."""
        if self.fila_ativa and self._fila_total > 1:
            return max(self._fila_total - max(self._fila_indice, 1) + 1, 0)
        if self.esperados > 1:
            concluidos = sum(1 for lanc in self._lancs.values() if lanc.fim is not None)
            concluidos += len(self._delegados)
            return max(self.esperados - concluidos, 0)
        return 0

    def _atual_conhecido(self) -> bool:
        """O link atual já foi descoberto (total real na conta)?"""
        if self.fila_ativa:
            return bool(self._lancs_do_link()) or bool(self._delegados[self._fila_delegados_inicio :])
        return any(lanc.fim is None for lanc in self._lancs.values())

    def _reserva_links(self) -> int:
        """Faixas de reserva no denominador p/ links não descobertos.

        Com mais de um link na rodada, o denominador nasce contando
        uma reserva por link ainda não descoberto: denominador
        estável, fração sem recuar quando o próximo álbum aparece.
        Link único não tem reserva."""
        if not self._total_links():
            return 0
        links = self._links_nao_concluidos() - (1 if self._atual_conhecido() else 0)
        return max(links, 0) * RESERVA_LINK_FAIXAS

    def base_para_delegado(self) -> tuple[int, int]:
        """Base cumulativa `(feito, total)` p/ o delegado continuar o anel.

        É o par EXIBIDO (correção aplicada uma vez): o delegado
        continua acima do que o a-Shell já viu.
        """
        with self._trava:
            return self._fracao_exibida(self._anel_locked())

    def _fracao_exibida(self, calculada: tuple[int, int]) -> tuple[int, int]:
        """Par exibido a partir do calculado, com a auto-cura do envio.

        Piso do já enviado + deslocamento p/ reset esquecido: nunca
        mandar `done` (nem fração) menor que o maior já visto pelo
        a-Shell — ele rejeitaria e o anel travaria. Só o par exibido
        (`_anel_enviado`) guarda a correção; o calculado não a recebe
        de volta, senão cada tique somava o deslocamento de novo.
        Chamar com a trava.
        """
        if calculada[1] <= 0:
            return calculada
        n, m = calculada[0] + self._correcao_envio, calculada[1] + self._correcao_envio
        if n < self._piso_enviado:
            self._correcao_envio += self._piso_enviado - n
            n, m = calculada[0] + self._correcao_envio, calculada[1] + self._correcao_envio
        if 0 < self._fracao_enviada < 1 and m > 0 and n < self._fracao_enviada * m - 2:
            falta = self._fracao_enviada * m - n
            self._correcao_envio += int(falta / (1.0 - self._fracao_enviada)) + 1
            n, m = calculada[0] + self._correcao_envio, calculada[1] + self._correcao_envio
        exibida = (n, m)
        self._anel_enviado = exibida
        return exibida

    def _anel_locked(self) -> tuple[int, int]:
        """(feito, total) do ANEL do iOS, em unidades finas. Chamar com a trava.

        O iOS pode cancelar o Long Command cujo anel não anda. Cada faixa vale
        `escala` unidades: os bytes baixados ocupam os primeiros 85 % dela e o
        resto é reserva para o pós-processamento. Se nada mudar por `batida`
        segundos (conversão, letras, rede parada, leitura de uma playlist
        enorme), o anel avança 1 unidade, mesmo que o progresso real esteja
        parado ou atrás do anel; se a reserva acabar, o total cresce. O anel só
        fecha com todas as faixas prontas e o que já foi enviado nunca volta.
        Com `escala` 1 é o modo antigo: uma unidade por faixa pronta.

        Cumulativo na rodada: `feitas`/`total` somam todos os links
        (nativos e delegados) acima da base da sessão externa, com
        reserva de denominador por link não descoberto — o `done`
        nunca zera entre links (o a-Shell rejeita menor) e a fração
        nunca recua: total real além da reserva reescala o mapa
        real->exibido mantendo a fração e o denominador real.
        """
        feitas, total = self._totais()
        esc = self.escala
        if esc <= 1:
            # Modo antigo, mas cumulativo: base do delegado + faixas.
            # A partida é base dos DOIS lados (devin PR #171): piso só
            # no numerador mandava 5/5 (fecha antes) p/ faixa avulsa
            # depois de a partida emitir 5/6.
            if self._piso_partida > self._anel_base_n:
                # Partida manda: faixas somam a partir dela (5/6 +
                # 1 faixa = 5/7, fecha em 7/7 só no fim).
                n = self._piso_partida + feitas
                m = max(self._piso_partida_m + total, n + (1 if feitas < total else 0))
            else:
                n = self._anel_base_n + feitas
                m = max(
                    self._anel_base_m,
                    self._anel_base_n + total,
                    n + (1 if feitas < total else 0),
                )
            if total > 0 and feitas >= total and not self._links_nao_concluidos():
                n = m = max(n, m)  # tudo pronto: anel cheio
            self._anel_n, self._anel_m = max(self._anel_n, n), max(self._anel_m, m)
            self._anel_calculado = (self._anel_n, self._anel_m)
            return self._anel_calculado
        agora = self._relogio()
        parado = self._anel_parado_desde
        reserva = self._reserva_links() * esc
        pendente = (
            feitas < total
            or self._links_nao_concluidos() > 1
            or (self._links_nao_concluidos() == 1 and not self._atual_conhecido())
        )
        if total <= 0 and self._anel_base_m <= 0 and reserva <= 0:
            # Antes do 1º lançamento: só a batida, continuando de onde a partida parou.
            if self.batida > 0 and agora - parado >= self.batida:
                self._batidas += 1
                parado = agora
            self._anel_parado_desde = parado
            if self._batidas:
                n = len(_partida.ETAPAS) + 1 + self._batidas
                m = n + esc
                n = max(n, self._anel_calculado[0])
                m = max(m, self._anel_calculado[1], n)
                self._anel_n, self._anel_m = n, m
                self._anel_calculado = (n, m)
            return self._anel_calculado
        parcial = int(progresso_bytes.parcial() * esc * FRACAO_BYTES_ANEL)
        real_n = self._anel_base_n + min(feitas * esc + parcial, total * esc)
        real_m = max(
            self._anel_base_m,
            self._anel_base_n + total * esc + reserva,
            real_n + (1 if pendente else 0),
        )
        # Fração nunca recua: se o total real cresceu além da reserva
        # e a fração cairia, reescala o mapa (denominador continua o
        # total real da rodada; o movimento seguinte é proporcional).
        rodada_conhecida = (
            (self.fila_ativa and self._fila_total > 1) or self.esperados > 1 or self._anel_base_m > 0
        )
        if pendente and rodada_conhecida and self._fracao_max > 0 and real_m > max(real_n, self._real_m_max):
            exibido_n = self._mapa_a + self._mapa_s * real_n
            exibido_m = max(self._mapa_a + self._mapa_s * real_m, self._anel_m)
            if exibido_m > 0 and exibido_n / exibido_m < self._fracao_max:
                alvo_m = max(real_m, self._anel_m)
                fracao = min(self._fracao_max, 1.0 - 1.0 / alvo_m)
                self._mapa_s = (alvo_m * (1.0 - fracao)) / (real_m - real_n)
                self._mapa_a = fracao * alvo_m - self._mapa_s * real_n
        self._real_m_max = max(self._real_m_max, real_m)
        mapa_n = math.ceil(self._mapa_a + self._mapa_s * real_n - 1e-9)
        mapa_m = math.ceil(self._mapa_a + self._mapa_s * real_m - 1e-9)
        n, m = max(self._anel_n, self._anel_calculado[0]), self._anel_m
        if mapa_n > n:  # o progresso real manda
            n = mapa_n
            parado = agora
        elif pendente and self.batida > 0 and agora - parado >= self.batida:
            n += 1  # a batida: o anel SEMPRE anda
            parado = agora
        m = max(m, mapa_m, self._anel_calculado[1], n + (1 if pendente else 0))
        if not pendente:  # tudo pronto: anel cheio
            n = m = max(n, m, mapa_m)
        self._anel_n, self._anel_m = n, m
        self._anel_parado_desde = parado
        self._anel_calculado = (n, m)
        if m > 0:
            self._fracao_max = max(self._fracao_max, n / m)
        return n, m

    def titulo(self) -> str:
        """Título atual do banner (uma linha só: o `progress` não tem subtítulo)."""
        with self._trava:
            return self._titulo_locked()

    def _lancs_do_link(self) -> list[_Lancamento]:
        todos = list(self._lancs.values())
        return todos[self._fila_link_inicio :] if self.fila_ativa else todos

    def _agregado(self, lanc: _Lancamento | None = None) -> tuple[int, int, int]:
        """(prontas, total, falhas) do link atual.

        No sequencial é o lançamento atual (os próximos podem já estar
        anunciados); no paralelo, a soma dos ativos do link."""
        if lanc is not None and not self._paralelo():
            total = max(lanc.faixas, len(lanc.terminais), self.faixas_esperadas)
            return lanc.prontas, total, len(lanc.falhas)
        lancs = self._lancs_do_link()
        prontas = sum(lanc.prontas for lanc in lancs)
        total = sum(max(lanc.faixas, len(lanc.terminais)) for lanc in lancs)
        total = max(total, self.faixas_esperadas)
        falhas = sum(len(lanc.falhas) for lanc in lancs)
        return prontas, total, falhas

    def _paralelo(self) -> bool:
        """Paralelo de verdade: mais de 1 faixa em voo agora.

        Com 1 em voo vale o desenho sequencial mesmo se a configuração
        permitir mais (a faixa atual existe e é mostrada)."""
        return len(self._em_voo) > 1 or progresso_bytes.em_andamento() > 1

    def _tela_progresso(self, lanc: _Lancamento, orcamento: int) -> str:
        prontas, total, falhas = self._agregado(lanc)
        ativos = [item for item in self._lancs_do_link() if item.completo is None]
        if len(ativos) > 1 and total and self._paralelo():
            rotulos = {item.rotulo for item in ativos}
            plural = {"Álbum": "álbuns", "Playlist": "playlists", "Mix": "mixes"}.get(
                next(iter(rotulos)) if len(rotulos) == 1 else "", "itens"
            )
            base = f"{len(ativos)} {plural} · {prontas}/{total} faixas"
        elif self._prefixo_fila():
            base = f"{prontas}/{total} prontas" if total else lanc.rotulo
        elif lanc.rotulo in ("Faixa", "Vídeo") and total <= 1:
            base = lanc.rotulo  # sem "Faixa 1/1": não informa
        elif self.esperados > 1 and not self.fila_ativa:
            base = f"{lanc.rotulo} {lanc.indice}/{self.esperados} · {prontas}/{total}"
            if len(base) > orcamento:
                base = f"{lanc.rotulo} {prontas}/{total}"
        else:
            base = f"{lanc.rotulo} {prontas}/{total}" if total else lanc.rotulo
        # Prioridade: falha > nome. O que não couber degrada, sem truncar.
        if falhas:
            candidato = base + f" · ⚠ {_plural(falhas, 'falha', 'falhas')}"
            if len(candidato) <= orcamento:
                return candidato
            curto = f"{prontas}/{total} prontas · ⚠ {falhas}"
            return curto if len(curto) <= orcamento else _corte_meio(base, orcamento)
        if lanc.artista and len(base) + 3 < orcamento:
            resto = orcamento - len(base) - 3
            if resto >= 4:
                return base + " · " + _corte_meio(lanc.artista, resto)
        return _corte_meio(base, orcamento)

    def _tela_nome(self, orcamento: int, agora: float) -> str:
        ativos = [item for item in self._lancs_do_link() if item.completo is None]
        if not ativos:
            ativos = self._lancs_do_link()
        if not ativos:
            return ""
        # Vários ativos: cicla em ordem estável (não salta p/ o último evento).
        passo = self.rotacao if self.rotacao > 0 else 1.0
        ciclo = int((agora - self._inicio) // (passo * 4))
        lanc = ativos[ciclo % len(ativos)]
        if lanc.artista or lanc.titulo:
            return nome_curto(lanc.artista, lanc.titulo, orcamento)
        return _corte_meio(lanc.nome, orcamento)

    def _tela_detalhe_sequencial(self, lanc: _Lancamento, orcamento: int) -> str:
        """Faixa atual + % (só sequencial) ou etapa curta da faixa atual."""
        voo = next(iter(self._em_voo.values()), None)
        if voo is not None:
            numero, titulo, fase = voo["numero"], voo["titulo"], voo["fase"]
            if fase == "baixando":
                fracao = progresso_bytes.fracao_maior()
                pct = f" · {int(fracao * 100)}%" if fracao > 0 else ""
                cabeca = f"{numero.zfill(2)}/{lanc.faixas}" if numero and lanc.faixas else ""
                resto = orcamento - len(cabeca) - len(pct) - (3 if cabeca and titulo else 0)
                if titulo and resto >= 4:
                    meio = _corte_meio(titulo, resto)
                    return " · ".join(p for p in (cabeca, meio) if p) + pct
                return (cabeca or "Baixando") + pct
            tela = voo.get("etapa") or FASES.get(fase, ("Trabalhando", ""))[0]
            if numero:
                candidato = f"{tela} · faixa {numero.zfill(2)}"
                if len(candidato) <= orcamento:
                    return candidato
            # Etapa inteira se couber; só corta no último recurso.
            return tela if len(tela) <= orcamento else _corte_meio(tela, orcamento)
        if self._etapa:
            return _corte_meio(self._etapa, orcamento)
        return self._tela_ultima_pronta(orcamento)

    def _tela_em_voo(self, orcamento: int) -> str:
        """Contagem em voo por fase: `4 baixando · 1 na letra`."""
        contagem: dict[str, int] = {}
        for voo in self._em_voo.values():
            contagem[voo["fase"]] = contagem.get(voo["fase"], 0) + 1
        if not contagem:
            baixando = progresso_bytes.em_andamento()
            if baixando:
                contagem = {"baixando": baixando}
        partes = [f"{contagem[fase]} {FASES[fase][1]}" for fase in _ORDEM_FASES if contagem.get(fase)]
        tela = ""
        for parte in partes:
            candidato = f"{tela} · {parte}" if tela else parte
            if len(candidato) > orcamento:
                break
            tela = candidato
        if not tela and partes:
            tela = f"{sum(contagem.values())} em andamento"
        return _corte_meio(tela, orcamento) if tela else ""

    def _tela_ultima_pronta(self, orcamento: int) -> str:
        """Última pronta, rotulada como pronta: `✓ 07 Nome · falta 1`."""
        if self._ultima_pronta is None:
            return ""
        numero, titulo = self._ultima_pronta
        prontas, total, _falhas = self._agregado(self._lancs.get(self._atual))
        falta = total - prontas if total else 0
        rabo = f" · falta {falta}" if falta > 0 else ""
        cabeca = f"✓ {numero.zfill(2)}" if numero else "✓"
        resto = orcamento - len(cabeca) - len(rabo) - (1 if titulo else 0)
        if titulo and resto >= 4:
            return f"{cabeca} {_corte_meio(titulo, resto)}{rabo}"
        return _corte_meio(cabeca + rabo, orcamento)

    def _telas(
        self, lanc: _Lancamento, prefixo: str, agora: float, *, sem_detalhe: bool = False
    ) -> list[str]:
        """Rotação fixa 2,5 s: progresso (casa, metade) → nome → detalhe.

        `sem_detalhe`: buffer ordenado bloqueado pela posição
        anterior -- detalhe/última pronta mostraria item posterior
        antes do bloco dele (devin #173); só progresso/nome."""
        orcamento = TITULO_MAX - len(prefixo)
        progresso = self._tela_progresso(lanc, orcamento)
        nome = self._tela_nome(orcamento, agora)
        if sem_detalhe:
            telas = [progresso, nome, progresso]
        elif self._paralelo():
            detalhe = self._tela_em_voo(orcamento)
            ultima = self._tela_ultima_pronta(orcamento)
            telas = [progresso, nome, detalhe, progresso]
            if ultima:
                telas.append(ultima)
        else:
            detalhe = self._tela_detalhe_sequencial(lanc, orcamento)
            telas = [progresso, nome, detalhe, progresso]
        if prefixo and self._fila_espera:
            telas.append(self._tela_fila())
        if self.modo_retry and self._retry_falta:
            from tidal_dl.auxiliares.fila import titulo_falta

            # Sem o prefixo duplicado: a tela já é `Retry · falta N`.
            telas.append(titulo_falta(self._retry_falta).removeprefix("Retry · "))
        return [tela for tela in telas if tela] or [progresso]

    @staticmethod
    def _cabeca_etapa(tela: _TelaEtapa) -> str:
        """`[01/10]` da tela; índice pronto (`01/10`, `01.01`) não duplica."""
        numero = tela.numero.strip()
        if not numero:
            return ""
        if "/" in numero:
            atual, _, total = numero.partition("/")
            atual = atual.zfill(2) if atual.isdigit() else atual
            total = total.zfill(2) if total.isdigit() else total
            return f"[{atual}/{total}]"
        if numero.isdigit():
            numero = numero.zfill(2)
        if tela.total > 0:
            return f"[{numero}/{str(tela.total).zfill(2)}]"
        return f"[{numero}]"

    def _formatar_tela_etapa(self, tela: _TelaEtapa, prefixo: str) -> str:
        """`[01/10] Nome - Etapa` em ≤32: nome corta, etapa inteira."""
        prefixo = tela.prefixo or prefixo  # contexto do link da tela
        cabeca = self._cabeca_etapa(tela)
        etapa = tela.etapa
        # Sequencial baixando: % acompanha a tela de Download (anel e
        # % concordam); no paralelo % de uma faixa enganaria.
        if etapa == "Download" and not self._paralelo():
            fracao = progresso_bytes.fracao_maior()
            if fracao > 0:
                etapa = f"Download {int(fracao * 100)}%"
        if tela.explicitar_tipo and tela.nome:
            # Tipo explícito só se couber com o nome INTEIRO (sem
            # cortar o nome p/ dizer "Vídeo"): `[26/27] Timeless -
            # Vídeo Pronto` cabe; nome longo/prefixo de fila volta à
            # etapa comum, já com a numeração geral. O ✓ sai na forma
            # explícita p/ caber sem sacrificar o nome.
            base = etapa.removesuffix(" ✓")
            explicita = f"Vídeo {base}"
            inteiro = len(prefixo) + len(cabeca) + len(tela.nome) + len(explicita) + 4
            if inteiro <= TITULO_MAX:
                etapa = explicita
        fixo = len(prefixo) + len(cabeca) + len(etapa) + 4  # espaço + " - "
        orcamento_nome = TITULO_MAX - fixo
        if tela.nome and orcamento_nome >= 4:
            nome = _corte_meio(tela.nome, orcamento_nome)
            return f"{prefixo}{cabeca} {nome} - {etapa}" if cabeca else f"{prefixo}{nome} - {etapa}"
        # Etapa longa (ex.: `Musixmatch - não sincronizada`): sacrifica
        # nesta ordem nome -> cabeça -> prefixo; a etapa NUNCA corta.
        # Prefixo de fila/retry vale mais que a cabeça nesta tela
        # (`Fila 2/5 · LrcRed - sincronizada` cabe exato em 32).
        candidatos = [
            f"{prefixo}{cabeca} {etapa}" if cabeca else f"{prefixo}{etapa}",
            f"{prefixo}{etapa}" if prefixo else "",
            f"Retry · {etapa}" if prefixo.startswith("Retry ") else "",
            f"{cabeca} {etapa}" if cabeca else "",
            etapa,
        ]
        for texto in candidatos:
            if texto and len(texto) <= TITULO_MAX:
                return texto
        # Último recurso (etapa desconhecida > 32): corta no meio.
        return _corte_meio(etapa, TITULO_MAX)

    def _tela_escalonada(self, prefixo: str, agora: float) -> str:
        """Tela atual do buffer ordenado, avançando no tempo mínimo.

        Passo a passo por item: a próxima tela só sai se for do item
        incompleto mais antigo (ou de item anterior já encerrado,
        drenando). Tela de item posterior fica no buffer enquanto o
        anterior não termina -- mesmo que ele já tenha baixado em
        paralelo -- e o banner fica na última etapa do item atual
        (o anel/heartbeat segue pelo progresso real). Sem tela
        liberada, "" (quem chama cai no desenho de espera).
        """
        if self._tela_atual is not None and agora - self._tela_desde < TELA_ETAPA_S:
            return self._formatar_tela_etapa(self._tela_atual, prefixo)
        if self._telas_etapa and self._itens_incompletos:
            mais_antigo = min(self._itens_incompletos.values())
            if self._telas_etapa[0].ordem > mais_antigo:
                # Posterior esperando o anterior terminar/drenar:
                # banner parado na etapa atual dele, sem intercalar.
                if self._tela_atual is not None and self._tela_atual.ordem <= mais_antigo:
                    return self._formatar_tela_etapa(self._tela_atual, prefixo)
                return ""
        if self._telas_etapa:
            self._tela_atual = self._telas_etapa.pop(0)
            self._tela_desde = agora
            return self._formatar_tela_etapa(self._tela_atual, prefixo)
        if self._tela_atual is not None:
            # Resultado do link anterior já apareceu e a fila de telas
            # esvaziou: o título volta a ser do link atual.
            if self._tela_atual.terminal and self._tela_atual.prefixo != prefixo:
                self._tela_atual = None
                return ""
            return self._formatar_tela_etapa(self._tela_atual, prefixo)
        return ""

    def _titulo_locked(self) -> str:
        prefixo = self._prefixo_fila()
        agora = self._relogio()
        if self.travamento:
            return _corte_meio(f"⚠ {self.travamento}", TITULO_MAX)
        if self._aviso and agora < self._aviso_ate:
            # Preempta; com prefixo da fila o aviso inteiro vale mais
            # que o prefixo (cortar no meio mangelava "Tidal lento").
            if len(prefixo + self._aviso) <= TITULO_MAX:
                return prefixo + self._aviso
            return _corte_meio(self._aviso, TITULO_MAX)
        lanc = self._lancs.get(self._atual)
        if lanc is None:
            decorridos = max(int(agora - self._t0), 0)
            lendo = f"Tidal · {self.fase} · {decorridos - decorridos % 2} s"
            if prefixo:
                passo = self.rotacao if self.rotacao > 0 else 0
                vez = int((agora - self._inicio) // passo) % 2 if passo else 0
                curta = f"lendo o link · {decorridos - decorridos % 2} s"
                if self.modo_retry and self._retry_nome:
                    from tidal_dl.auxiliares.fila import encurtar_nome, titulo_falta

                    if self._retry_falta and vez == 1:
                        return titulo_falta(self._retry_falta)
                    return _corte_meio(
                        prefixo + encurtar_nome(self._retry_nome, TITULO_MAX - len(prefixo)),
                        TITULO_MAX,
                    )
                tela = self._tela_fila() if vez == 0 and self._fila_espera else curta
                return _corte_meio(prefixo + tela, TITULO_MAX)
            return _corte_meio(lendo, TITULO_MAX)
        escalonada = self._tela_escalonada(prefixo, agora)
        if escalonada:
            return escalonada
        # Buffer bloqueado (item anterior preparando, telas do
        # posterior esperando) ou item registrado sem etapa: a
        # rotação não pode anunciar posterior em voo/pronto.
        bloqueado = bool(self._itens_incompletos) and (
            bool(self._telas_etapa) or any(chave[0] == lanc.chave for chave in self._itens_incompletos)
        )
        telas = self._telas(lanc, prefixo, agora, sem_detalhe=bloqueado)
        passo = self.rotacao if self.rotacao > 0 else 0
        indice = int((agora - self._inicio) // passo) % len(telas) if passo else 0
        return _corte_meio(prefixo + telas[indice], TITULO_MAX)

    def _enviar(self, forcar: bool = False, publicar: bool = True) -> None:
        """Manda ao `progress` só o que mudou. Chamar só da thread do laço.

        Enquanto um link está delegado, quem cuida do banner é o programa
        dono (sessão externa, prefixo `Fila i/N`): o consumidor não
        sobrescreve título, anel nem andamento ao vivo.
        """
        if self.delegando or not self.banner:
            return
        with self._trava:
            titulo = self._titulo_locked()
            fracao = self._fracao_exibida(self._anel_locked())
            atual = self._lancs.get(self._atual)
            nome = atual.nome if atual is not None else ""
        # No iPad o banner só mostra o anel: o texto vai também para o `listar`.
        # Na drenagem do encerramento só o estado final é publicado
        # (devin #171: regravar o andamento a cada título atrasava).
        if publicar:
            publicar_andamento(_CONTROLE.sub(" ", titulo), nome)
        if self._executar is None:
            return
        comandos: list[str] = []
        if forcar or titulo != self._ultimo_titulo:
            seguro = shlex.quote(_CONTROLE.sub(" ", titulo))
            comandos.append(f"progress --title {seguro}")
        if fracao[1] <= 0:
            if self._ultima_fracao is None:
                comandos.append("progress --indeterminate")
        elif fracao != self._ultima_fracao:
            comandos.append(f"progress {fracao[0]}/{fracao[1]}")
        passageira = False  # falha de um `progress` que já funcionou antes
        for comando in comandos:
            if self._executar is None:
                break
            try:
                if self._executar(comando) != 0:
                    if self._progress_ok:
                        logger.debug("atalho: `progress` falhou; tenta de novo")
                        passageira = True
                        break
                    logger.debug("atalho: `progress` indisponível; banner desligado")
                    self._executar = None
                else:
                    self._progress_ok = True
            except Exception as exc:
                logger.debug("atalho: falha ao chamar progress: %s", exc)
                if self._progress_ok:
                    passageira = True
                else:
                    self._executar = None
                break
        if passageira:
            return  # não marca como enviado: o próximo tique repete
        self._ultimo_titulo = titulo
        self._ultima_fracao = fracao
        if fracao[1] > 0:
            self._piso_enviado = max(self._piso_enviado, fracao[0])
            # Piso percentual só com total real (devin PR #171): a
            # fração provisória da partida (3/6 = metade) não é
            # progresso do download — gravá-la fazia o álbum de 20
            # faixas em escala 1 nascer em 24/47 sem faixa pronta.
            # O numerador (piso do a-Shell) continua valendo.
            if self._total_max > 0 or self._anel_base_m > 0:
                self._fracao_enviada = max(self._fracao_enviada, fracao[0] / fracao[1])

    async def _laco(self) -> None:
        while True:
            await asyncio.sleep(self.intervalo)
            # Vigia pediu saída forçada e o laço está vivo (tarefa
            # travada, laço não): fecha o banner daqui, thread do
            # laço/principal -- da thread do vigia o --done se
            # perderia no ios_system. Laço bloqueado é o sinal.
            vigia.executar_saida_forcada_na_principal()
            try:
                self._enviar()
            except Exception as exc:
                logger.debug("atalho: tique ignorado (%s)", exc, exc_info=True)

    # -- ciclo de vida -----------------------------------------------------
    def iniciar(self) -> None:
        global _ATIVO, _RESUMO_EMITIDO
        _ATIVO = self
        if not self.sessao_externa:
            _RESUMO_EMITIDO = False
        ui.padrao.espelho = _espelhar
        try:
            self._tarefa = asyncio.get_running_loop().create_task(self._laco())
        except RuntimeError:
            self._tarefa = None  # sem laço: só o envio final
        self._enviar(forcar=True)

    def parar(self) -> None:
        global _ATIVO
        if self._tarefa is not None:
            self._tarefa.cancel()
            self._tarefa = None
        if ui.padrao.espelho is _espelhar:
            ui.padrao.espelho = None
        if _ATIVO is self:
            _ATIVO = None

    def _drenar_terminais(self) -> None:
        """Encerramento: resultado pendente aparece antes de fechar.

        Intermediária ainda no buffer sai; Pronta/Já existia/Falha
        pendente é enviada ao `progress` na ordem do item (devin #171: o último envio
        único podia ser tomado por uma etapa anterior). Trabalho
        síncrono limitado (devin #171, 2ª rodada): playlist já baixada
        com centenas de resultados não faz centenas de chamadas nem
        regrava o andamento a cada título -- até
        `DRENAR_TERMINAIS_MAX` telas, Falha sempre representada e a
        última também; o restante já está agregado no resumo final.
        """
        if self.delegando or self.travamento:
            return
        with self._trava:
            self._liberar_buffer()  # encerrando: nada segura o buffer
            terminais = [tela for tela in self._telas_etapa if tela.terminal]
            if len(terminais) > DRENAR_TERMINAIS_MAX:
                falhas = [tela for tela in terminais if tela.etapa == "Falha"]
                escolhidas = falhas[: DRENAR_TERMINAIS_MAX - 1]
                if terminais[-1] not in escolhidas:
                    escolhidas.append(terminais[-1])
                restantes = [tela for tela in terminais if tela not in escolhidas and tela.etapa != "Falha"]
                escolhidas.extend(restantes[: DRENAR_TERMINAIS_MAX - len(escolhidas)])
                terminais = [tela for tela in terminais if tela in escolhidas]
            self._telas_etapa = terminais
            if self._tela_atual is not None and not self._tela_atual.terminal:
                self._tela_atual = None
            self._aviso = ""  # a tela Falha da fila é o aviso final
            pendentes = len(self._telas_etapa)
        for _ in range(pendentes):
            with self._trava:
                if not self._telas_etapa:
                    break
                self._tela_desde = self._relogio() - TELA_ETAPA_S - 1
            self._enviar(forcar=True, publicar=False)

    def _fechar_banner(self) -> None:
        """Manda o --done (se dono) e confirma a posse p/ a partida.

        Banner desligado (dry-run/simulação) NÃO confirma: se a
        partida abriu antes da detecção, quem fecha é o fechamento
        final (`main`/`atexit`), exatamente uma vez. Consumidor
        dono (canal/SEM_DONE) confirma sem mandar --done.
        """
        if _consumidor_fecha_banner():
            _partida.confirmar_fechado()
            return
        if self.banner and self._executar is not None:
            try:
                self._executar("progress --done")
            except Exception as exc:
                logger.debug("atalho: progress --done falhou: %s", exc)
            _partida.confirmar_fechado()

    def finalizar(self, ok: bool, interrompida: bool = False) -> None:
        """Último envio ao banner, resumo em texto e `progress --done`.

        Em sessão externa (delegado da fila única) o resumo do link é
        suprimido -- sai só a linha JSON, quando `--atalho-json`. O
        `--done` é do consumidor com o canal de progresso presente
        (`ULTRA_DL_FILA_PROGRESSO`), com `ULTRA_DL_FILA_SEM_DONE=1`
        (consumidor em modo Atalho sem canal: fecha só no fim da
        rodada) ou antes do último item (`i/N`, `i < N`): sessão
        sem nada disso é consumidor antigo, que não fecha o banner
        -- aí quem fecha é este dono.
        """
        if self._finalizado:
            return
        self._finalizado = True
        self.parar()
        try:
            self._drenar_terminais()
            self._enviar()
        except Exception as exc:
            logger.debug("atalho: último envio falhou (%s)", exc, exc_info=True)
        if self.sessao_externa:
            _texto, dados = self.resumo(ok and not interrompida, interrompida)
            if self.com_json:
                with emissao_final():
                    ui.emit_always(json.dumps(dados, separators=(",", ":")))
            self._fechar_banner()
            return
        encerrar_andamento()
        global _RESUMO_EMITIDO
        _RESUMO_EMITIDO = True
        if self.texto_final and not interrompida:
            with emissao_final():
                ui.emit_always(self.texto_final)
            self._fechar_banner()
            return
        if self.sem_resumo and not interrompida:
            self._fechar_banner()
            return
        texto, _ = self.resumo(ok and not interrompida, interrompida)
        with emissao_final():
            ui.emit_always(texto)
        self._fechar_banner()

    # -- resumo final ------------------------------------------------------
    @staticmethod
    def _estatisticas(lanc: _Lancamento) -> dict[str, Any]:
        """Contagens de um lançamento (do relatório, ou das faixas vistas)."""
        terminais = list(lanc.terminais.values())
        resumo = lanc.resumo
        falhas = max(len(lanc.falhas), int(resumo.get("falhas") or 0))
        puladas = int(resumo.get("puladas") or 0) or terminais.count("pulada")
        # Álbum descartado por filtro não tem arquivo pronto: as puladas
        # dele não contam como prontas (parcial da fila/resumo).
        puladas = max(puladas - int(resumo.get("descartadas") or 0), 0)
        if lanc.completo is None:
            novas = terminais.count("concluido")
        else:
            novas = lanc.novas
        total = int(resumo.get("total") or 0) or max(lanc.faixas, len(lanc.terminais))
        # Descartadas pelo filtro também saem do total do parcial: só as
        # faixas selecionadas contam no X/Y.
        total = max(total - int(resumo.get("descartadas") or 0), 0)
        avulsa_ok = lanc.rotulo in ("Faixa", "Vídeo") and lanc.completo is None and bool(terminais)
        bom = falhas == 0 and (lanc.completo is True or avulsa_ok)
        return {
            "total": total,
            "novas": novas,
            "puladas": puladas,
            "falhas": falhas,
            "bom": bom,
        }

    def _detalhe(self, lanc: _Lancamento, est: Mapping[str, Any]) -> str:
        partes: list[str]
        if lanc.completo is None and lanc.rotulo not in ("Faixa", "Vídeo"):
            partes = ["não terminou"]
            if est["falhas"]:
                partes.append(_plural(est["falhas"], "falha", "falhas"))
        elif est["falhas"] or est["puladas"]:
            # Vídeo conta como vídeo (novo/pulado), nunca "faixa nova".
            video = lanc.rotulo == "Vídeo"
            partes = [
                _plural(est["novas"], "novo", "novos") if video else _plural(est["novas"], "nova", "novas")
            ]
            if est["puladas"]:
                if self.modo_retry:
                    partes.append(
                        f"{est['puladas']} já estava"
                        if est["puladas"] == 1
                        else f"{est['puladas']} já estavam"
                    )
                elif video:
                    partes.append(_plural(est["puladas"], "pulado", "pulados"))
                else:
                    partes.append(_plural(est["puladas"], "pulada", "puladas"))
            if est["falhas"]:
                partes.append(_plural(est["falhas"], "falha", "falhas"))
        elif lanc.rotulo == "Vídeo":
            partes = [_plural(est["total"], "vídeo", "vídeos")]
        else:
            partes = [_plural(est["total"], "faixa", "faixas")]
        if lanc.fim is not None:
            partes.append(_duracao_texto(lanc.fim - lanc.inicio))
        return " · ".join(p for p in partes if p)

    @staticmethod
    def _linhas_falhas(falhas: list[str], motivos: list[str] | None = None) -> list[str]:
        """``falhou: 07 Título`` + ``motivo: tempo esgotado (rede)`` por faixa."""
        recuo = RECUO * 2
        linhas: list[str] = []
        for indice, nome in enumerate(falhas[:FALHAS_POR_ALBUM]):
            linhas.append(f"{recuo}falhou: {_corte_meio(nome, NOME_MAX)}")
            motivo = (motivos or [])[indice] if motivos and indice < len(motivos) else ""
            if motivo:
                linhas.append(f"{recuo}motivo: {motivo}")
        if len(falhas) > FALHAS_POR_ALBUM:
            linhas.append(f"{recuo}… e mais {len(falhas) - FALHAS_POR_ALBUM}")
        return linhas

    def resumo(self, ok: bool, interrompida: bool = False) -> tuple[str, dict[str, Any]]:
        """(texto puro, dados) do fim da sessão.

        Primeira linha: status e tempo (é o que a notificação mostra). Depois,
        os totais e um bloco por tipo: álbuns, playlists e faixas avulsas.
        Na fila única o resumo é um só, com o programa em cada bloco
        (`[ TIDAL · ÁLBUM ]`, `[ QOBUZ · PLAYLIST ]`, `[ LINKS QUE
        FALHARAM ]`), somando nativos e delegados.
        """
        interrompida = interrompida or bool(self.travamento)
        with self._trava:
            lancs = list(self._lancs.values())
            sessao = dict(self._sessao)
            delegados = list(self._delegados)
            falharam = list(self._fila_falharam)
            sem_evento = list(self._falhas_sem_evento)
            avisos = list(self.avisos)
            avisos_extra = self._avisos_extra
        grupos: dict[str, list[_Lancamento]] = {
            "Álbum": [],
            "Playlist": [],
            "Mix": [],
            "Faixa": [],
            "Vídeo": [],
        }
        for lanc in lancs:
            grupos.setdefault(lanc.rotulo, []).append(lanc)
        estat = {id(lanc): self._estatisticas(lanc) for lanc in lancs}

        faixas = sum(e["total"] for e in estat.values()) + sum(int(d.get("total") or 0) for d in delegados)
        novas = sum(e["novas"] for e in estat.values()) + sum(d["novas"] for d in delegados)
        puladas = sum(e["puladas"] for e in estat.values()) + sum(
            int(d.get("puladas") or 0) for d in delegados
        )
        falhas = (
            sum(e["falhas"] for e in estat.values()) + sum(d["falhas"] for d in delegados) + len(sem_evento)
        )
        # Resultado real ``ok=False`` sem falha contada (lançamento que
        # falhou fora dos eventos e sem registro próprio): conta uma,
        # nunca vira sucesso só porque os que anunciaram terminaram --
        # o código de saída especial do Atalho (0 p/ o iOS mostrar o
        # resumo) é separado do resultado (devin-ai #158).
        falha_nao_contada = bool(
            not ok
            and not falhas
            and not falharam
            and not self.erro_fatal
            and (lancs or delegados or sem_evento)
        )
        if falha_nao_contada:
            falhas = 1
        todos_ok = (
            ok
            and all(e["bom"] for e in estat.values())
            and all(d["ok"] for d in delegados)
            and not falharam
            and not sem_evento
            and not self.erro_fatal
        )
        com_programa = self.fila_ativa or bool(delegados)

        def etiqueta_bloco(rotulo: str, programa: str = "tidal") -> str:
            if com_programa:
                return etiqueta(f"{programa.upper()} · {rotulo}")
            return etiqueta(rotulo)

        blocos: list[str] = []
        for rotulo, plural in (
            ("Álbum", "Álbuns"),
            ("Playlist", "Playlists"),
            ("Mix", "Mixes"),
            ("Faixa", "Faixas avulsas"),
            ("Vídeo", "Vídeos"),
        ):
            itens = grupos.get(rotulo) or []
            if not itens:
                continue
            linhas = [etiqueta_bloco(plural if len(itens) > 1 else rotulo)]
            if rotulo == "Faixa":
                est_g = [estat[id(i)] for i in itens]
                nomes = [n for i in itens for n in i.falhas.values()]
                total_g = sum(e["total"] for e in est_g)
                novas_g = sum(e["novas"] for e in est_g)
                puladas_g = sum(e["puladas"] for e in est_g)
                falhas_g = sum(e["falhas"] for e in est_g)
                partes = [_plural(total_g, "faixa", "faixas")]
                if falhas_g or puladas_g:
                    partes = [_plural(novas_g, "nova", "novas")]
                    if puladas_g:
                        partes.append(_plural(puladas_g, "pulada", "puladas"))
                    if falhas_g:
                        partes.append(_plural(falhas_g, "falha", "falhas"))
                marca = MARCA_OK if all(e["bom"] for e in est_g) else MARCA_ATENCAO
                linhas.append(f"{marca} " + " · ".join(partes))
                # Nome de cada faixa avulsa sob o agregado: o resumo é
                # só ele, então o nome não pode ficar só no banner.
                for lanc in itens:
                    if lanc.nome:
                        linhas.append(RECUO + lanc.nome_exibicao)
                motivos_g = [m for i in itens for m in i.motivos.values()]
                linhas.extend(self._linhas_falhas(nomes, motivos_g))
            else:
                for lanc in itens:
                    est = estat[id(lanc)]
                    marca = MARCA_OK if est["bom"] else MARCA_ATENCAO
                    linhas.append(f"{marca} {lanc.nome_exibicao}")
                    linhas.append(RECUO + self._detalhe(lanc, est))
                    linhas.extend(
                        self._linhas_falhas(list(lanc.falhas.values()), list(lanc.motivos.values()))
                    )
            blocos.append("\n".join(linhas))

        # Itens delegados ao outro programa, agrupados por programa+tipo.
        plurais = {
            "Álbum": "Álbuns",
            "Playlist": "Playlists",
            "Mix": "Mixes",
            "Faixa": "Faixas avulsas",
            "Vídeo": "Vídeos",
        }
        grupos_delegados: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for delegado in delegados:
            chave = (delegado["programa"], delegado["tipo"])
            grupos_delegados.setdefault(chave, []).append(delegado)
        for (programa, tipo), itens_d in grupos_delegados.items():
            rotulo = plurais.get(tipo, tipo) if len(itens_d) > 1 else tipo
            linhas = [etiqueta_bloco(rotulo, programa)]
            for delegado in itens_d:
                marca = MARCA_OK if delegado["ok"] else MARCA_ATENCAO
                linhas.append(f"{marca} {nome_resumo(delegado['nome'])}")
                partes_d: list[str] = []
                video_d = tipo == "Vídeo"
                if delegado.get("total"):
                    prontas_d = "prontos" if video_d else "prontas"
                    partes_d.append(f"{delegado.get('prontas', 0)}/{delegado['total']} {prontas_d}")
                partes_d.append(
                    _plural(delegado["novas"], "novo", "novos")
                    if video_d
                    else _plural(delegado["novas"], "nova", "novas")
                )
                if delegado.get("puladas"):
                    if self.modo_retry:
                        partes_d.append(
                            f"{delegado['puladas']} já estava"
                            if delegado["puladas"] == 1
                            else f"{delegado['puladas']} já estavam"
                        )
                    elif video_d:
                        partes_d.append(_plural(delegado["puladas"], "pulado", "pulados"))
                    else:
                        partes_d.append(_plural(delegado["puladas"], "pulada", "puladas"))
                if delegado["falhas"]:
                    partes_d.append(_plural(delegado["falhas"], "falha", "falhas"))
                linhas.append(RECUO + " · ".join(partes_d))
                faltaram = delegado.get("faltaram") or []
                nomes_f = [
                    f"{str(f.get('numero') or '').zfill(2)} {f.get('titulo') or ''}".strip() for f in faltaram
                ]
                motivos_f = [str(f.get("motivo") or "") for f in faltaram]
                linhas.extend(self._linhas_falhas(nomes_f, motivos_f))
                if delegado["falhas"] and not faltaram and delegado.get("motivo"):
                    linhas.append(f"{RECUO * 2}motivo: {delegado['motivo']}")
            blocos.append("\n".join(linhas))

        if sem_evento:
            linhas = [etiqueta_bloco("Álbuns" if len(sem_evento) > 1 else "Álbum")]
            for nome, motivo in sem_evento:
                linhas.append(f"{MARCA_ATENCAO} {nome_resumo(nome)}")
                linhas.append(RECUO + "não baixou")
                if motivo:
                    linhas.append(f"{RECUO * 2}motivo: {motivo}")
            blocos.append("\n".join(linhas))

        duracao = sessao.get("duracao_s")
        if not isinstance(duracao, (int, float)):
            duracao = self._relogio() - self._inicio
        tempo = _duracao_texto(float(duracao))

        def _faltaram(lanc: _Lancamento) -> list[dict[str, str]]:
            return [
                {
                    "numero": nome.split(" ", 1)[0] if nome else "",
                    "titulo": nome.split(" ", 1)[1] if " " in nome else nome,
                    "motivo": lanc.motivos.get(faixa_id, "falha no download"),
                }
                for faixa_id, nome in lanc.falhas.items()
            ]

        itens_json = (
            [
                {
                    "programa": "tidal",
                    "tipo": lanc.rotulo,
                    "nome": lanc.nome,
                    "novas": estat[id(lanc)]["novas"],
                    "puladas": estat[id(lanc)]["puladas"],
                    "prontas": estat[id(lanc)]["novas"] + estat[id(lanc)]["puladas"],
                    "total": estat[id(lanc)]["total"],
                    "falhas": estat[id(lanc)]["falhas"],
                    "faltaram": _faltaram(lanc),
                    "motivo": next(iter(lanc.motivos.values()), ""),
                    "parcial": bool(
                        estat[id(lanc)]["falhas"] and estat[id(lanc)]["novas"] + estat[id(lanc)]["puladas"]
                    ),
                    # Destinos efetivos p/ o pai abrir a pasta certa
                    # (``--abrir-pasta`` da rodada; o delegado não abre).
                    "pastas": list(lanc.pastas),
                    "ok": bool(estat[id(lanc)]["bom"]),
                }
                for lanc in lancs
            ]
            + [
                {chave: valor for chave, valor in delegado.items() if not chave.startswith("_")}
                for delegado in delegados
            ]
            + [
                {
                    "programa": "tidal",
                    "tipo": "Álbum",
                    "nome": nome,
                    "novas": 0,
                    "puladas": 0,
                    "prontas": 0,
                    "total": 0,
                    "falhas": 1,
                    "faltaram": [{"numero": "", "titulo": nome, "motivo": motivo or "falha no download"}],
                    "motivo": motivo,
                    "parcial": False,
                    "pastas": [],
                    "ok": False,
                }
                for nome, motivo in sem_evento
            ]
        )
        prontas_geral = sum(int(item.get("prontas") or 0) for item in itens_json)
        total_geral = sum(int(item.get("total") or 0) for item in itens_json)
        parcial_geral = bool(
            falhas
            and prontas_geral
            and (
                total_geral > prontas_geral
                or sem_evento
                or falha_nao_contada
                or any(i.get("parcial") for i in itens_json)
                # Item falho sem faixa contada (álbum delegado sem
                # metadados, total=0 explícito): parcial sem somar
                # a falha ao total -- 4/4 prontas, não 4/5
                # (devin-ai #158).
                or any(not i.get("ok") for i in itens_json)
            )
        )
        dados: dict[str, Any] = {
            "ok": bool(
                (lancs or delegados or sem_evento or self.sem_download)
                and todos_ok
                and not interrompida
                and ok
            ),
            "programa": "tidal",
            "albuns": len(lancs) + len(delegados) + len(sem_evento),
            "novas": novas,
            "puladas": puladas,
            "prontas": prontas_geral,
            "total": total_geral,
            "falhas": falhas,
            "parcial": parcial_geral,
            # Sem item/motivo (login, link não reconhecido, fila ocupada):
            # o motivo real recolhido atravessa no JSON interno p/ o
            # consumidor não cair no genérico "não concluiu".
            "motivo": next(
                (str(item.get("motivo")) for item in itens_json if item.get("motivo")),
                self.erro_fatal
                or (avisos[0] if avisos and (falhas or (not lancs and not delegados)) else ""),
            ),
            "itens": itens_json,
            # Destinos efetivos + pedido de abrir desta rodada: o pai
            # (fila única/udl) abre só as pastas deste item quando o
            # pedido veio da flag guardada/config do perfil do dono.
            # Sem lançamento (``--tag-only``), a raiz do perfil entra.
            "pastas": pastas_do_json(
                [p for item in itens_json for p in item.get("pastas") or []]
                + (self.pastas_sem_lancamento if not itens_json else [])
            ),
            "abrir_pasta": bool(self.pedido_abrir_pasta),
            # Total final do anel cumulativo: o consumidor adota
            # como piso e o próximo link continua acima dele.
            "anel": {"feito": self._anel_enviado[0], "total": self._anel_enviado[1]},
        }
        if self.fila_ativa:
            dados["fila"] = {
                "links": self._fila_indice,
                "falharam": len(falharam) + self._fila_falhas_completas,
                "parciais": self._fila_parciais,
            }

        if not lancs and not delegados and not sem_evento:
            if self.modo_retry and falharam:
                cabeca = [f"{MARCA_ATENCAO} Retry · 0 de {len(falharam)} link(s) completos"]
            elif self.modo_retry and interrompida:
                cabeca = [f"{MARCA_ATENCAO} Retry interrompido"]
            else:
                cabeca = ["Interrompido antes de terminar."] if interrompida else []
                cabeca.append("Nenhum álbum foi processado.")
        else:
            # Rodada só de vídeos conta vídeo (1 vídeo, 1 novo), nunca
            # "2 faixas · 2 novas" p/ um clipe só (foto do Eduardo).
            so_videos = (
                bool(lancs or delegados)
                and not sem_evento
                and all(lanc.rotulo == "Vídeo" for lanc in lancs)
                and all(d["tipo"] == "Vídeo" for d in delegados)
            )
            unidade = "vídeos" if so_videos else "faixas"
            if interrompida:
                status = "⚠ Retry interrompido" if self.modo_retry else "Interrompido"
            elif self.modo_retry and not falhas and todos_ok and total_geral:
                status = f"{MARCA_OK} Retry · {total_geral}/{total_geral} {unidade}"
            elif self.modo_retry and parcial_geral:
                status = f"{MARCA_ATENCAO} Retry parcial · {prontas_geral}/{total_geral} {unidade}"
            elif self.modo_retry and falhas:
                status = (
                    f"{MARCA_ATENCAO} Retry · {prontas_geral}/{total_geral} {unidade}"
                    if total_geral
                    else f"{MARCA_ATENCAO} Retry com falhas"
                )
            elif parcial_geral:
                # Parcial é estado próprio, curto na 1ª linha (notificação).
                status = f"{MARCA_ATENCAO} Parcial · {prontas_geral}/{total_geral} {unidade}"
            elif falhas and total_geral and not prontas_geral:
                status = f"{MARCA_ATENCAO} Falhou · 0/{total_geral} {unidade}"
            elif falhas:
                status = f"Concluído com {_plural(falhas, 'falha', 'falhas')}"
            elif not todos_ok:
                status = "Concluído com pendências"
            elif so_videos:
                status = f"Concluído · {_plural(faixas, 'vídeo', 'vídeos')}"
            else:
                status = f"Concluído · {_plural(faixas, 'faixa', 'faixas')}"
            totais = [_plural(novas, "novo", "novos") if so_videos else _plural(novas, "nova", "novas")]
            if puladas:
                totais.append(
                    (f"{puladas} já estava" if puladas == 1 else f"{puladas} já estavam")
                    if self.modo_retry
                    else _plural(puladas, "pulado", "pulados")
                    if so_videos
                    else _plural(puladas, "pulada", "puladas")
                )
            if falhas:
                totais.append(_plural(falhas, "falha", "falhas"))
            if parcial_geral or (falhas and total_geral and not prontas_geral):
                cabeca = [status, " · ".join([*totais, tempo] if tempo else totais)]
            else:
                cabeca = [" · ".join(p for p in (status, tempo) if p), " · ".join(totais)]
        if self.travamento:
            cabeca.append(f"{MARCA_ATENCAO} {self.travamento}")
        if self.fila_ativa:
            texto_fila = _plural(self._fila_indice, "link", "links")
            if self._fila_parciais:
                texto_fila += " · " + _plural(self._fila_parciais, "parcial", "parciais")
            nao_baixaram = len(falharam) + self._fila_falhas_completas
            if nao_baixaram:
                verbo = "não baixou" if nao_baixaram == 1 else "não baixaram"
                texto_fila += f" · {nao_baixaram} {verbo}"
            cabeca.insert(
                2 if (lancs or delegados) else len(cabeca),
                f"{'Retry' if self.modo_retry else 'Fila'}: {texto_fila}",
            )
        if avisos:
            # Aviso que só repete a faixa/motivo já no bloco do item (ou o
            # nome/motivo do link falho) não duplica no resumo.
            titulos_falha = (
                [nome.partition(" ")[2] or nome for lanc in lancs for nome in lanc.falhas.values()]
                + [nome for _link, _prog, nome, _motivo in falharam if nome]
                + [nome for nome, _motivo in sem_evento if nome]
            )
            motivos_falha = (
                [
                    motivo.partition("(")[0].strip().lower()
                    for lanc in lancs
                    for motivo in lanc.motivos.values()
                ]
                + [motivo.lower() for _l, _p, _n, motivo in falharam if motivo]
                + [motivo.lower() for _nome, motivo in sem_evento if motivo]
            )
            mostrar = [
                aviso
                for aviso in avisos
                if not any(titulo and titulo in aviso for titulo in titulos_falha)
                and not any(motivo and motivo in aviso.lower() for motivo in motivos_falha)
            ]
            if mostrar:
                bloco_avisos = [etiqueta("Avisos")]
                bloco_avisos.extend(f"{MARCA_ATENCAO} {aviso}" for aviso in mostrar[:AVISOS_NO_RESUMO])
                restantes = len(mostrar) - AVISOS_NO_RESUMO + avisos_extra
                if restantes > 0:
                    bloco_avisos.append(f"{RECUO}… e mais {restantes}")
                blocos.append("\n".join(bloco_avisos))
        if falharam:
            bloco = [etiqueta("Links que falharam")]
            for link, programa, nome, motivo in falharam[:FALHAS_POR_ALBUM]:
                # Nome conhecido vence o ID; ID só sem nome nenhum, com motivo.
                rotulo = nome or rotulo_com_nome(link)
                bloco.append(f"{MARCA_ATENCAO} [{programa.upper()}] {nome_resumo(rotulo)}")
                if motivo:
                    bloco.append(f"{RECUO}motivo: {motivo}")
            if len(falharam) > FALHAS_POR_ALBUM:
                bloco.append(f"{RECUO}… e mais {len(falharam) - FALHAS_POR_ALBUM}")
            bloco.append(f"{RECUO}rode `tidal-dl retry` para baixar o que faltou")
            blocos.append("\n".join(bloco))
        if self.fila_ativa and parcial_geral:
            if self.modo_retry:
                blocos.append("rode `tidal-dl retry` de novo depois para tentar o que faltou.")
            else:
                blocos.append(
                    f"rode `tidal-dl retry`: baixa só a que faltou; as {prontas_geral} prontas são puladas."
                )
        elif self.fila_ativa and falhas and not falharam:
            blocos.append(
                "rode `tidal-dl retry` de novo depois para tentar o que faltou."
                if self.modo_retry
                else "rode `tidal-dl retry` para baixar o que faltou."
            )
        if interrompida and self.modo_retry:
            blocos.append("O item interrompido continua falho: rode `tidal-dl retry` para tentar de novo.")
        partes_texto = ["\n".join(cabeca), *blocos]
        if self.com_json:
            partes_texto.append(json.dumps(dados, separators=(",", ":")))
        return "\n\n".join(partes_texto), dados


# O `ui` guarda só uma função simples (o estado é copiado em testes com
# `dataclasses.asdict`, que não pode copiar um objeto com thread e trava).
_ATIVO: Atalho | None = None

# Coleta de avisos desde a partida do comando (antes de `preparar` criar o
# Atalho: config/login/blacklist já podem avisar). Profundidade porque o
# delegado no mesmo processo chama o `async_main` do dono aninhado.
_COLETA_PROFUNDIDADE = 0
_PENDENTES: list[str] = []
_RESUMO_EMITIDO = False
_EMITINDO_FINAL = 0
# Destinos efetivos de itens delegados da rodada (subprocesso ou no
# processo: os eventos deles não chegam ao coletor do cli), com o
# escopo do pedido de abrir POR ITEM: ``_DESTINOS_EXTERNOS`` guarda
# as pastas de todos os delegados (pedido da rodada abre todas) e
# ``_DESTINOS_EXTERNOS_ABRIR`` só as dos itens que pediram por si
# (flag guardada no item ou config do perfil do dono) -- um item com
# ``--abrir-pasta`` guardada não abre as pastas dos outros itens da
# fila/retry. O cli limpa no início da rodada externa e lê no fim,
# antes do resumo; o delegado em sessão externa não limpa nem abre
# (quem abre é o pai, uma vez, deduplicado).
_DESTINOS_EXTERNOS: list[str] = []
_DESTINOS_EXTERNOS_ABRIR: list[str] = []
_DELEGADO_SEM_PASTA = False
_DELEGADO_SEM_PASTA_ABRIR = False


def limpar_destinos_externos() -> None:
    global _DELEGADO_SEM_PASTA, _DELEGADO_SEM_PASTA_ABRIR
    _DESTINOS_EXTERNOS.clear()
    _DESTINOS_EXTERNOS_ABRIR.clear()
    _DELEGADO_SEM_PASTA = False
    _DELEGADO_SEM_PASTA_ABRIR = False


def registrar_destinos_externos(pastas: Any, *, abrir: bool = False, esperado: bool = True) -> None:
    """Registra as pastas de UM item delegado, com o escopo dele.

    ``abrir``: o pedido veio do próprio item (flag guardada/config
    do dono), então só as pastas dele abrem sem pedido da rodada.
    ``esperado``: o item baixou algo (ok ou parcial com prontas) e
    devia informar ``pastas``; sem pasta nesse caso o pai avisa em
    vez de inventar a raiz dele como destino do delegado. Item que
    falhou sem baixar nada não gera aviso de pasta.
    """
    global _DELEGADO_SEM_PASTA, _DELEGADO_SEM_PASTA_ABRIR
    destinos = pastas_do_json(pastas)
    if not destinos and esperado:
        _DELEGADO_SEM_PASTA = True
        if abrir:
            _DELEGADO_SEM_PASTA_ABRIR = True
    for pasta in destinos:
        if pasta not in _DESTINOS_EXTERNOS:
            _DESTINOS_EXTERNOS.append(pasta)
        if abrir and pasta not in _DESTINOS_EXTERNOS_ABRIR:
            _DESTINOS_EXTERNOS_ABRIR.append(pasta)


def destinos_externos() -> tuple[list[str], list[str], bool, bool]:
    """Destinos dos delegados, com escopo por item.

    ``(pastas de todos, pastas só dos que pediram abrir, algum
    delegado sem pasta, delegado que pediu abrir sem pasta)``.
    """
    return (
        list(_DESTINOS_EXTERNOS),
        list(_DESTINOS_EXTERNOS_ABRIR),
        _DELEGADO_SEM_PASTA,
        _DELEGADO_SEM_PASTA_ABRIR,
    )


def ativo() -> Atalho | None:
    """O modo atalho em andamento (ou None). Usado pela cola com a fila."""
    return _ATIVO


def registrar_falha_sem_evento(nome: Any, motivo: Any = "") -> None:
    """Falha de lançamento antes de evento, no Atalho ativo (se houver).

    Fora do Atalho é no-op: o terminal já viu o erro e o código de
    saída diz a falha. Dentro, o registro impede o resumo/JSON de
    fechar completo só com os lançamentos que anunciaram.
    """
    if _ATIVO is not None:
        _ATIVO.registrar_falha_sem_evento(nome, motivo)


def coletando() -> bool:
    """True durante um comando de download em modo Atalho (coleta ligada)."""
    return _COLETA_PROFUNDIDADE > 0 or _ATIVO is not None


def esquecer_resumo_emitido() -> None:
    """Nova execução no mesmo processo: o resumo anterior não cala o erro."""
    global _RESUMO_EMITIDO
    _RESUMO_EMITIDO = False


def resumo_emitido() -> bool:
    """True se o resumo/texto final já saiu nesta rodada do Atalho."""
    return _RESUMO_EMITIDO


def emitindo_final() -> bool:
    """True só enquanto o resumo/JSON/texto final está sendo emitido."""
    return _EMITINDO_FINAL > 0


@contextlib.contextmanager
def emissao_final():
    """Marca a emissão do resultado final (a fachada `ui` não suprime)."""
    global _EMITINDO_FINAL
    _EMITINDO_FINAL += 1
    try:
        yield
    finally:
        _EMITINDO_FINAL -= 1


def iniciar_coleta() -> None:
    """Liga a coleta de avisos da rodada (cli, ao reconhecer o Atalho)."""
    global _COLETA_PROFUNDIDADE, _RESUMO_EMITIDO
    if _COLETA_PROFUNDIDADE == 0:
        _PENDENTES.clear()
        _RESUMO_EMITIDO = False
    _COLETA_PROFUNDIDADE += 1


def encerrar_coleta() -> None:
    """Desliga a coleta; sem resumo (erro antes de baixar), os avisos
    recolhidos são o texto final único -- nunca linhas intermediárias
    antes de um resumo que não veio."""
    global _COLETA_PROFUNDIDADE
    if _COLETA_PROFUNDIDADE > 0:
        _COLETA_PROFUNDIDADE -= 1
    if _COLETA_PROFUNDIDADE or _ATIVO is not None:
        return
    pendentes = list(_PENDENTES)
    _PENDENTES.clear()
    if pendentes and not _RESUMO_EMITIDO:
        ui.emit_always("\n".join(pendentes))


def registrar_pendente(texto: Any) -> None:
    """Aviso/erro intermediário: vai p/ o Atalho ativo ou p/ a coleta."""
    if _ATIVO is not None:
        _ATIVO.registrar_aviso(texto)
        return
    for linha in limpar_aviso(texto):
        if linha not in _PENDENTES and len(_PENDENTES) < AVISOS_MAX:
            _PENDENTES.append(linha)


def _espelhar(texto: Any) -> None:
    ativo = _ATIVO
    if ativo is not None:
        ativo.espelhar(texto)


# ----------------------------------------------------------------------------
# Cola com o programa (cli.py)
# ----------------------------------------------------------------------------
def preparar(
    arguments: Any,
    versao: str = "",
    ambiente: Mapping[str, str] | None = None,
    automacao_ativa: bool = False,
) -> Atalho | None:
    """Liga o modo atalho. Devolve None (e não custa nada) quando desligado.

    ``automacao_ativa``: os hooks já abriram a sessão de eventos; senão este
    módulo abre (e fecha) a sessão sozinho.
    """
    if not aplicavel(arguments, ambiente):
        return None
    fontes = getattr(arguments, "SOURCE", None)
    if isinstance(fontes, str):  # import-playlist: uma fonte só
        fontes = [fontes]
    externa, posicao = sessao_externa(ambiente)
    atalho = Atalho(
        inicio_processo=_partida.T0,
        esperados=esperados_de_fontes(fontes),
        faixas_esperadas=faixas_esperadas_de_fontes(fontes),
        com_json=bool(getattr(arguments, "atalho_json", False)),
        sessao_externa_fila=externa,
        posicao_fila=posicao,
        modo_retry=bool(
            modo_sessao_externa(ambiente)
            or getattr(arguments, "command", None) == "retry"
            or (
                getattr(arguments, "command", None) == "fila"
                and getattr(arguments, "action", None) == "retry"
            )
        ),
        sem_download=bool(getattr(arguments, "dry_run", False) or getattr(arguments, "tag_only", False)),
        anel_base=base_anel_do_ambiente(ambiente) if externa else None,
        banner=not getattr(arguments, "dry_run", False) and not getattr(arguments, "simular", False),
    )
    for linha in list(_PENDENTES):
        atalho.registrar_aviso(linha)
    _PENDENTES.clear()
    if not automacao_ativa:
        events.reiniciar()
    progresso_bytes.reiniciar()
    events.assinar(atalho.ao_evento)
    atalho.emite_sessao = not automacao_ativa
    if atalho.emite_sessao:
        events.sessao_iniciada(getattr(arguments, "command", None), versao)
    atalho.iniciar()
    if not externa:
        # O vigia é do consumidor: o delegado (sobretudo no mesmo
        # processo, no a-Shell) não pode cancelar a rodada nem armar a
        # saída forçada do processo inteiro.
        _ligar_vigia(atalho, ambiente)
    return atalho


def _ligar_vigia(atalho: Atalho, ambiente: Mapping[str, str] | None = None) -> None:
    """Liga o vigia: download sem sinal de vida é cancelado e, se preciso, morto.

    Sem isto, um download travado deixava o Long Command rodando para sempre
    em segundo plano (e a fila marcada como "em andamento").
    """
    limite = vigia.limite_do_ambiente(ambiente)
    if limite <= 0:
        return
    try:
        laco = asyncio.get_running_loop()
        tarefa = asyncio.current_task()
    except RuntimeError:
        return  # sem laço asyncio não há tarefa para cancelar

    def ao_travar(parado: float) -> None:
        atalho.travamento = f"Travou: sem sinal de vida há {_duracao_texto(parado)}; cancelado"
        progresso = sys.modules.get("tidal_dl.progress")
        aborto = getattr(progresso, "abort_event", None)
        if aborto is not None:
            aborto.set()  # pede às threads de download que parem
        if tarefa is not None:
            laco.call_soon_threadsafe(tarefa.cancel)

    def ao_forcar(parado: float) -> None:
        vigia.forcar_saida(
            1,
            f"{MARCA_ATENCAO} Travou: sem sinal de vida há {_duracao_texto(parado)}. "
            "Encerrado à força; o que estava baixando volta à fila.",
        )

    vigia.instalar_fechamento_principal()
    vigia.pulso()  # o relógio do vigia começa agora
    atalho.vigia = vigia.Vigia(ao_travar, ao_forcar, limite=limite)
    atalho.vigia.iniciar()


async def encerrar(atalho: Atalho | None, ok: bool, interrompida: bool = False) -> None:
    """Fecha o modo atalho: evento final (se for nosso), resumo e `--done`."""
    if atalho is None:
        return
    try:
        if atalho.emite_sessao:
            events.sessao_concluida(ok, interrompida)
        atalho.finalizar(ok, interrompida)
    except Exception as exc:
        logger.warning("Falha ao encerrar o modo atalho: %s", exc, exc_info=True)
    finally:
        events.desassinar(atalho.ao_evento)
        if atalho.vigia is not None:
            atalho.vigia.parar()
        if not atalho.sessao_externa:
            # Rede de segurança: acabou a sessão; se o Python não sair sozinho
            # (thread presa), sai à força em vez de ficar rodando no a-Shell.
            # Na sessão externa quem manda no processo é o consumidor.
            vigia.armar_saida(0 if ok and not interrompida else 1)


# ----------------------------------------------------------------------------
# Teste sem baixar nada:  python3 -m tidal_dl.atalho
# ----------------------------------------------------------------------------
# (tipo, título, artista, faixas, número da faixa que falha ou None)
_ROTEIRO = (
    ("album", "Primeiro álbum", "Artista A", 5, None),
    ("playlist", "Minha playlist", "", 6, 4),
    ("track", "Faixa solta 1", "Artista C", 1, None),
    ("track", "Faixa solta 2", "Artista D", 1, None),
)


async def simular(
    pausa: float = 1.0,
    executar: Callable[[str], int] | None = None,
    emitir_resumo: bool = True,
    com_json: bool = False,
) -> Atalho:
    """Percorre álbum, playlist e 2 faixas de mentira pelos MESMOS eventos de
    um download real (todo lançamento é anunciado antes, como faz o
    `downloader.py`)."""
    events.reiniciar()
    progresso_bytes.reiniciar()
    atalho = Atalho(
        executar=executar,
        intervalo=min(0.5, max(pausa / 2, 0.01)),
        com_json=com_json,
    )
    events.assinar(atalho.ao_evento)
    atalho.iniciar()
    ok = True
    try:
        for n, (tipo, titulo, artista, faixas, falha) in enumerate(_ROTEIRO, start=1):
            pasta = f"/teste/[IN PROGRESS] {titulo}"
            events.lancamento_iniciado(pasta, tipo, titulo, artista, f"teste{n}", faixas)
            await asyncio.sleep(pausa)
            for numero in range(1, faixas + 1):
                events.faixa_fase(pasta, numero, f"teste{n}-{numero}", f"{titulo} {numero}", "baixando")
                chave_bytes = f"{pasta}/{numero}"
                for passo in range(1, 5):  # bytes chegando: o anel anda na faixa
                    progresso_bytes.registrar(chave_bytes, passo * 25, 100)
                    await asyncio.sleep(pausa / 4)
                progresso_bytes.concluir(chave_bytes)
                for fase, detalhe in (
                    ("capa", ""),
                    ("letra", ""),
                    ("letra_sync", "Musixmatch"),
                    ("tags", ""),
                ):
                    events.faixa_fase(
                        pasta, numero, f"teste{n}-{numero}", f"{titulo} {numero}", fase, detalhe
                    )
                    await asyncio.sleep(pausa / 2)
                situacao = "falha" if numero == falha else "concluido"
                ok = ok and situacao != "falha"
                events.faixa(
                    pasta,
                    numero,
                    f"teste{n}-{numero}",
                    f"{titulo} {numero}",
                    artista,
                    situacao,
                    "tempo esgotado (rede)" if situacao == "falha" else "",
                )
                await asyncio.sleep(pausa)
            events.lancamento_concluido(
                f"/teste/{titulo}",
                falha is None,
                tipo=tipo,
                titulo=titulo,
                artista=artista,
                item_id=f"teste{n}",
                resumo={
                    "total": faixas,
                    "concluidas": faixas - (1 if falha else 0),
                    "puladas": 0,
                    "falhas": 1 if falha else 0,
                    "pendentes": 0,
                },
                faixas_novas=faixas - (1 if falha else 0),
            )
            await asyncio.sleep(pausa)
        events.sessao_concluida(ok)
    finally:
        events.desassinar(atalho.ao_evento)
        if emitir_resumo:
            atalho.finalizar(ok)
        else:
            atalho.parar()
    return atalho


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m tidal_dl.atalho",
        description=(
            "Simula um download (álbum, playlist e 2 faixas, com 1 falha) para você "
            "conferir o banner do iOS no Atalho, sem baixar nada. Rode dentro de "
            "'Execute Long Command'."
        ),
    )
    parser.add_argument(
        "--pausa",
        type=float,
        default=1.0,
        metavar="SEG",
        help="segundos entre as etapas simuladas (padrão: 1)",
    )
    argumentos = parser.parse_args(argv)
    if not _partida.eh_ios():
        print(
            "Fora do iOS não há banner (`progress`): só o texto final aparece.", file=sys.stderr, flush=True
        )
    asyncio.run(simular(pausa=max(0.0, argumentos.pausa)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
