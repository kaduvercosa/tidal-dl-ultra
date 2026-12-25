# ==============================================================================
# MÓDULO: events.py (TIDAL-DL-ULTRA)
# DESCRIÇÃO: Eventos de progresso da sessão de download, no mesmo formato do
#            qobuz-dl-ultra (``events.py`` de lá). Alimentam os hooks
#            (``hooks.py``: webhook, ntfy e reescaneamento Plex/Jellyfin).
#
# Este módulo só usa a biblioteca padrão e NUNCA levanta erro: um assinante
# com defeito vira aviso no log e o download segue. Quem emite é o
# ``downloader.py`` (álbum, faixa avulsa, playlist e vídeo passam por ele).
#
# Contrato (também em docs/EVENTOS_E_HOOKS.md): cada evento é um objeto com
# `v` (versão do formato), `ts` (ISO 8601 em UTC) e `evento`. Eventos:
#   sessao_iniciada     comando, versao
#   lancamento_iniciado pasta, tipo, titulo, artista, id, faixas
#   faixa               pasta, numero, id, titulo, artista, situacao, motivo, nova,
#                       posicao_geral, tipo_item
#   faixa_fase          pasta, numero, id, titulo, fase, detalhe, posicao_geral,
#                       tipo_item
#                       (interno, só assinantes: alimenta o banner do Atalho
#                       com a faixa em voo e a fase dela; não vai ao NDJSON
#                       nem aos hooks)
#   espera_demora       servico, tentativa, tentativas, espera_s, motivo
#                       (interno, só assinantes: espera conhecida/retry
#                       sem identidade de faixa; o banner do Atalho mostra
#                       a contagem em <= 32 caracteres, sem faixa fantasma)
#   lancamento_concluido pasta, pastas (destinos efetivos: a principal e,
#                        no álbum misto, a dos vídeos), tipo,
#                        tipo_lancamento, titulo, artista, id, url,
#                        completo, resumo, faixas_novas, qualidade
#   sessao_concluida    ok, interrompida, duracao_s, lancamentos,
#                        lancamentos_incompletos, faixas_novas, faixas_falhas,
#                        faixas_puladas
# ==============================================================================

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, TextIO

from tidal_dl.auxiliares import vigia

logger = logging.getLogger(__name__)

# Sobe quando um campo existente muda de significado (campo novo não conta).
VERSAO_ESQUEMA = 1

# Mesmo texto que o downloader grava como `motivo` quando a faixa já estava
# no disco. É o que separa "baixou agora" de "já tinha": só a primeira conta
# como arquivo novo (reescanear a biblioteca do servidor de música sem ter
# arquivo novo seria barulho à toa).
MOTIVO_EXISTENTE = "Arquivo já existente"

EVENTOS_CONHECIDOS = (
    "sessao_iniciada",
    "lancamento_iniciado",
    "faixa",
    "lancamento_concluido",
    "sessao_concluida",
)

_SITUACAO_CONCLUIDA = {"ok", "complete", "completo", "concluido"}


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


# O downloader renomeia a pasta do álbum durante o trabalho
# ("[IN PROGRESS] X" -> "X", ou "[INCOMPLETE] X" se falhou). Para anunciar o
# lançamento uma vez só, a chave ignora esses prefixos.
_PREFIXOS_DE_PASTA = (
    "[IN PROGRESS] ",
    "[IN PROGRESS]",
    "[INCOMPLETE] ",
    "[INCOMPLETE]",
)


def _chave_pasta(pasta: str) -> str:
    caminho = os.path.abspath(str(pasta))
    topo, nome = os.path.split(caminho)
    for prefixo in _PREFIXOS_DE_PASTA:
        if nome.startswith(prefixo):
            nome = nome[len(prefixo) :]
            break
    return os.path.join(topo, nome)


def _situacao(valor: Any) -> str:
    texto = str(valor or "").strip().lower()
    return "concluido" if texto in _SITUACAO_CONCLUIDA else (texto or "pendente")


class _Estado:
    """Tudo que muda durante a sessão. Um objeto só, para os testes poderem
    zerar (``reiniciar``) sem mexer em vários globais."""

    def __init__(self) -> None:
        self.trava = threading.RLock()
        self.arquivo: TextIO | None = None
        self.fecha_arquivo = False
        self.destino = ""
        self.assinantes: list[Callable[[dict[str, Any]], None]] = []
        self.anunciados: set[str] = set()
        self.ultimo_fim: dict[str, tuple] = {}
        # (pasta, id da faixa) -> (situacao, nova): o estado FINAL de cada faixa.
        self.faixas: dict[tuple[str, str], tuple[str, bool]] = {}
        self.lancamentos: list[dict[str, Any]] = []
        self.inicio = time.monotonic()


_estado = _Estado()


def reiniciar() -> None:
    """Fecha o destino e zera contadores/assinantes (início de sessão e testes)."""
    fechar()
    with _estado.trava:
        _estado.assinantes = []
        _estado.anunciados = set()
        _estado.ultimo_fim = {}
        _estado.faixas = {}
        _estado.lancamentos = []
        _estado.inicio = time.monotonic()
        _estado.destino = ""


def configurar(destino: str | None) -> bool:
    """Liga a gravação NDJSON em ``destino`` (``--events``): arquivo
    (append, linha a linha) ou ``-`` para o stderr. ``None``/vazio
    desliga. Devolve True se ficou gravando. Igual ao qobuz: stderr,
    não stdout, porque o stdout é da tela do programa."""
    fechar()
    destino = (destino or "").strip()
    if not destino or destino.lower() in {"off", "no", "false", "0"}:
        return False
    with _estado.trava:
        _estado.destino = destino
        if destino == "-":
            _estado.arquivo = sys.stderr
            _estado.fecha_arquivo = False
            return True
        try:
            caminho = os.path.abspath(os.path.expanduser(destino))
            pasta = os.path.dirname(caminho)
            if pasta:
                os.makedirs(pasta, exist_ok=True)
            _estado.arquivo = open(caminho, "a", encoding="utf-8", buffering=1)
            _estado.fecha_arquivo = True
            return True
        except OSError as exc:
            logger.warning("Eventos desligados: não consegui abrir %s (%s)", destino, exc)
            _estado.arquivo = None
            return False


def fechar() -> None:
    """Fecha o arquivo de eventos (se for nosso). Pode chamar à vontade."""
    with _estado.trava:
        arquivo, fechar_ao_fim = _estado.arquivo, _estado.fecha_arquivo
        _estado.arquivo = None
        _estado.fecha_arquivo = False
    if arquivo is not None and fechar_ao_fim:
        try:
            arquivo.close()
        except OSError as exc:
            logger.debug("Falha ao fechar o arquivo de eventos: %s", exc)


def gravando() -> bool:
    return _estado.arquivo is not None


def assinar(funcao: Callable[[dict[str, Any]], None]) -> None:
    """Registra uma função chamada (de forma síncrona) a cada evento. Os hooks usam isto."""
    with _estado.trava:
        if funcao not in _estado.assinantes:
            _estado.assinantes.append(funcao)


def desassinar(funcao: Callable[[dict[str, Any]], None]) -> None:
    with _estado.trava:
        if funcao in _estado.assinantes:
            _estado.assinantes.remove(funcao)


def emitir(evento: str, gravar: bool = True, **campos: Any) -> dict[str, Any]:
    """Monta o evento, grava uma linha (se ``--events``) e avisa os
    assinantes. Nunca levanta erro."""
    vigia.pulso()  # todo evento é sinal de vida para o vigia do modo Atalho
    carga: dict[str, Any] = {"v": VERSAO_ESQUEMA, "ts": _agora(), "evento": evento}
    carga.update(campos)
    try:
        with _estado.trava:
            arquivo = _estado.arquivo
            assinantes = list(_estado.assinantes)
            if arquivo is not None and gravar:
                linha = json.dumps(carga, ensure_ascii=False, separators=(",", ":"), default=str)
                try:
                    arquivo.write(linha + "\n")
                    arquivo.flush()
                except (OSError, ValueError) as exc:
                    logger.warning("Eventos desligados: falha ao gravar (%s)", exc)
                    _estado.arquivo = None
        for funcao in assinantes:
            try:
                funcao(carga)
            except Exception as exc:
                # Um assinante com defeito não pode derrubar o download.
                logger.debug("Assinante de eventos falhou: %s", exc, exc_info=True)
    except Exception as exc:
        logger.debug("Falha ao emitir evento %s: %s", evento, exc, exc_info=True)
    return carga


# ----------------------------------------------------------------------------
# Eventos prontos (é o que o resto do programa chama)
# ----------------------------------------------------------------------------
def sessao_iniciada(comando: str | None, versao: str = "") -> None:
    with _estado.trava:
        _estado.inicio = time.monotonic()
    emitir("sessao_iniciada", comando=comando or "interactive", versao=versao)


def lancamento_iniciado(
    pasta: str,
    tipo: str = "",
    titulo: str = "",
    artista: str = "",
    item_id: Any = "",
    faixas: int | None = None,
) -> None:
    """Anuncia o lançamento UMA vez por pasta e por execução (retomar um álbum
    interrompido, ou chamar de novo por faixa de playlist, não repete)."""
    chave = _chave_pasta(pasta)
    with _estado.trava:
        if chave in _estado.anunciados:
            return
        _estado.anunciados.add(chave)
    emitir(
        "lancamento_iniciado",
        pasta=pasta,
        tipo=tipo,
        titulo=titulo,
        artista=artista,
        id=item_id,
        faixas=faixas,
    )


def faixa(
    pasta: str,
    numero: Any,
    item_id: Any,
    titulo: str,
    artista: Any = "",
    situacao: str = "",
    motivo: str = "",
    lancamento_tipo: str = "",
    lancamento_id: Any = "",
    posicao_geral: str = "",
    tipo_item: str = "",
) -> None:
    """Faixa terminal; ``lancamento_*`` diz de qual lançamento ela é.

    A pasta sozinha não identifica: vídeo do álbum grava na raiz de
    vídeo, faixa de playlist-como-álbuns na pasta do álbum e vídeo
    direto anuncia o arquivo sem extensão e conclui com ``.mp4``.
    Sem a identidade, o Atalho criava lançamento fantasma/duplicado
    (nome e contagem duas vezes no resumo).

    ``numero`` é o índice do terminal (faixa ``22/22``, vídeo do álbum
    ``04/05``: fora da numeração das faixas). ``posicao_geral``
    (``26/27``) é a posição do item entre TODOS os itens da rodada do
    lançamento (áudio + vídeo, ou só os selecionados no retry): é ela
    que o banner do Atalho mostra, com o mesmo denominador do anel.
    ``tipo_item`` (``faixa``/``video``) separa faixa e vídeo de mesmo
    ID e permite marcar o vídeo na tela quando couber."""
    estado = _situacao(situacao)
    ja_existia = MOTIVO_EXISTENTE.lower() in (motivo or "").lower()
    nova = estado == "concluido" and not ja_existia
    with _estado.trava:
        # Tipo+posição na chave: faixa e vídeo de mesmo ID (e o mesmo
        # item repetido em duas posições) contam cada um, sem um
        # apagar o terminal do outro no resumo da sessão.
        chave_item = f"{tipo_item}:{item_id}:{posicao_geral}"
        _estado.faixas[(_chave_pasta(pasta), chave_item)] = (estado, nova)
    emitir(
        "faixa",
        pasta=pasta,
        numero=numero,
        id=item_id,
        titulo=titulo,
        artista=artista if isinstance(artista, str) else str(artista or ""),
        situacao=estado,
        motivo=motivo or "",
        nova=nova,
        lancamento_tipo=lancamento_tipo,
        lancamento_id=lancamento_id,
        posicao_geral=str(posicao_geral or ""),
        tipo_item=str(tipo_item or ""),
    )


def faixa_fase(
    pasta: str,
    numero: Any,
    item_id: Any,
    titulo: str,
    fase: str,
    detalhe: str = "",
    lancamento_tipo: str = "",
    lancamento_id: Any = "",
    posicao_geral: str = "",
    tipo_item: str = "",
) -> None:
    """Fase de uma faixa em voo (baixando/letra/capa/tags/esperando).

    Interno: só os assinantes recebem (o banner do Atalho conta em voo
    por fase e mostra a faixa atual no sequencial). Não grava no NDJSON
    de ``--events`` nem dispara hooks. ``posicao_geral``/``tipo_item``
    têm o mesmo sentido do evento terminal ``faixa``."""
    emitir(
        "faixa_fase",
        gravar=False,
        pasta=pasta,
        numero=numero,
        id=item_id,
        titulo=titulo,
        fase=fase,
        detalhe=detalhe,
        lancamento_tipo=lancamento_tipo,
        lancamento_id=lancamento_id,
        posicao_geral=str(posicao_geral or ""),
        tipo_item=str(tipo_item or ""),
    )


def registrar_itens(
    pasta: str,
    lancamento_tipo: str,
    lancamento_id: Any,
    itens: list[dict[str, Any]],
) -> None:
    """Ordem dos itens selecionados, ANTES do pool (interno, Atalho).

    O buffer ordenado do banner só esperava item que já tinha emitido
    etapa: num mix, o vídeo (Download direto) aparecia antes da faixa
    anterior ainda buscando capa/preparando. Registrar a ordem antes
    de iniciar o pool faz o banner esperar a posição anterior mesmo
    sem nenhuma etapa dela ainda. Cada item: ``numero``, ``id``,
    ``titulo``, ``posicao_geral``, ``tipo_item``. Não grava no NDJSON
    nem dispara hooks.
    """
    emitir(
        "registrar_itens",
        gravar=False,
        pasta=pasta,
        lancamento_tipo=lancamento_tipo,
        lancamento_id=lancamento_id,
        itens=itens,
    )


def espera_demora(
    *,
    servico: str = "",
    tentativa: int = 0,
    tentativas: int = 0,
    espera_s: float = 0.0,
    motivo: str = "",
) -> None:
    """Espera conhecida (retry/429/cooldown/pausa) p/ o banner do Atalho.

    Interno: só os assinantes recebem; não grava no NDJSON de
    ``--events`` nem dispara hooks. Nunca leva URL/token/query.
    ``TIDAL_DL_DEMORA=off`` desliga também este evento: sem ele o
    banner do Atalho anunciava a espera mesmo com o aviso desligado
    (devin-ai #158). O gate fica aqui, na origem única, p/ todo
    chamador (retry de rede/download, pausa, banda, vaga) obedecer.
    """
    try:
        from tidal_dl.auxiliares.demora import vigia_padrao

        if not vigia_padrao().config.ativo:
            return
    except Exception:
        pass  # sem vigia legível, o evento segue (nunca levanta)
    emitir(
        "espera_demora",
        gravar=False,
        servico=str(servico or ""),
        tentativa=int(tentativa or 0),
        tentativas=int(tentativas or 0),
        espera_s=float(espera_s or 0.0),
        motivo=str(motivo or ""),
    )


def lancamento_concluido(
    pasta: str,
    completo: bool,
    *,
    pastas: list[str] | None = None,
    tipo: str = "",
    tipo_lancamento: str = "",
    titulo: str = "",
    artista: str = "",
    item_id: Any = "",
    url: str = "",
    resumo: dict[str, Any] | None = None,
    faixas_novas: int = 0,
    qualidade: dict[str, Any] | None = None,
) -> None:
    """Fim de um álbum, faixa avulsa, playlist ou vídeo.

    ``resumo`` traz as contagens (``total``, ``concluidas``, ``puladas``,
    ``falhas``, ``pendentes``) e ``qualidade`` o agregado REAL
    entregue: ``formato``/``bit_depth``/``sampling_rate`` (kHz) só
    quando uniforme (campos do qobuz-dl-ultra), mais
    ``quality_tag``/``misto``/``grupos``/``texto``/``desconhecidas``
    explícitos -- nunca a 1ª faixa como se fosse o álbum.
    """
    resumo = dict(resumo or {})
    qualidade = dict(qualidade or {})
    destinos = [str(p) for p in (pastas or []) if str(p or "").strip()]
    if not destinos and pasta:
        destinos = [pasta]
    chave = _chave_pasta(pasta)
    assinatura = (
        bool(completo),
        tuple(sorted(resumo.items())),
        str(item_id),
        tuple(destinos),
    )
    with _estado.trava:
        # Chamar de novo para a mesma pasta, com o mesmo resultado, não
        # repete o evento (faixa avulsa dentro de lote, retomada...).
        if _estado.ultimo_fim.get(chave) == assinatura:
            return
        _estado.ultimo_fim[chave] = assinatura
        _estado.lancamentos.append(
            {
                "pasta": pasta,
                "pastas": list(destinos),
                "titulo": titulo,
                "artista": artista,
                "completo": bool(completo),
                "faixas_novas": int(faixas_novas or 0),
            }
        )
    emitir(
        "lancamento_concluido",
        pasta=pasta,
        pastas=destinos,
        tipo=tipo,
        tipo_lancamento=tipo_lancamento,
        titulo=titulo,
        artista=artista,
        id=item_id,
        url=url,
        completo=bool(completo),
        resumo=resumo,
        faixas_novas=int(faixas_novas or 0),
        qualidade={
            "formato": qualidade.get("formato", ""),
            "bit_depth": qualidade.get("bit_depth"),
            "sampling_rate": qualidade.get("sampling_rate"),
            **{
                chave: qualidade[chave]
                for chave in (
                    "quality_tag",
                    "misto",
                    "grupos",
                    "texto",
                    "desconhecidas",
                    "tier",
                )
                if chave in qualidade
            },
        },
    )


def resumo_sessao() -> dict[str, Any]:
    """Totais da sessão até agora (para o evento final e para os hooks)."""
    with _estado.trava:
        estados = list(_estado.faixas.values())
        lancamentos = list(_estado.lancamentos)
        duracao = time.monotonic() - _estado.inicio
    return {
        "duracao_s": round(duracao, 1),
        "lancamentos": len(lancamentos),
        "lancamentos_incompletos": sum(1 for x in lancamentos if not x["completo"]),
        "faixas_novas": sum(1 for _s, nova in estados if nova),
        "faixas_falhas": sum(1 for s, _n in estados if s == "falha"),
        "faixas_puladas": sum(1 for s, _n in estados if s == "pulada"),
    }


def sessao_concluida(ok: bool, interrompida: bool = False) -> dict[str, Any]:
    resumo = resumo_sessao()
    emitir("sessao_concluida", ok=bool(ok), interrompida=bool(interrompida), **resumo)
    return resumo
