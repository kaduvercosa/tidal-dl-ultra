"""Ponte/reserva do aviso de demora: nenhuma espera possível fica muda.

Desenho aprovado (2026-12-23): vigia no núcleo
(``ultra_core.demora``), adaptador fino nos programas. O ultra-core
publicado (pin ``ultra-core>=0.10.6,<0.11``) ainda não traz as
linhas concisas do PR #91 do núcleo nem as correções que esta cópia
local tem e os testes cobram: desligado não emite nem evento,
resumo no quiet só a partir de 60 s, postfix respeita
desligado/quiet/Atalho/JSON, espera do usuário não polui o agregado
e o heartbeat do Atalho mostra ``tenta N/M`` em 32 caracteres.
Então a ponte mantém o vigia local (já no formato curto do núcleo:
``[*] 2 esperas: MusicBrainz · 17s``) como superfície do programa e
silencia o vigia do núcleo (``ativo=False``) p/ a instrumentação
interna dele não duplicar nem regredir o aviso -- mas o slot físico
da linha viva é o do núcleo (#137): a viva local assume o slot como
``demora`` (a vigia de faixa do renderer cede) e libera ao limpar,
p/ nunca haver duas linhas vivas disputando a mesma linha. Quando o núcleo
publicar o formato novo com essas correções, a delegação volta sem
mudar chamador nenhum. Sem thread nova (a-Shell): no caminho assíncrono uma única
tarefa do laço principal acorda 1x/s e redesenha; no síncrono quem
espera de propósito (cooldown/retry/pausa) dorme em fatias de até 1 s
e chama :meth:`VigiaDemora.tick` entre elas, e uma operação síncrona
bloqueante rodando no executor existente é vigiada pela tarefa do
laço principal (o registro é seguro entre threads). Operação síncrona
bloqueante sem laço principal nem fatias só ganha o fechamento ao
terminar se passar de 30 s -- nunca inventamos thread para isso.

Regras de exibição:

- 0--4 s sem progresso: nada. Aos 5 s, linha viva sobrescritível em
  TTY, atualizada 1x/s, curta e sem repetir o que a tela já mostra
  (título/item da largada nunca volta): ``Capa: Apple · 5s``,
  ``Aguardando: MusicBrainz · 17s``, ``Letra: Musixmatch · 6s``.
  Etapa e provedor aparecem uma vez só; motivo/tentativa só quando
  informam algo novo (``limite (429)``, ``2/4``).
- Espera conhecida >= 4 s (Retry-After/cooldown/pausa configurada):
  avisa de imediato, com contagem regressiva curta
  (``tenta em 20s``), sem somar decorrido na mesma linha.
- Aos 30 s, uma linha permanente ``[!]`` no mesmo formato curto;
  depois no máximo 1/min. Fim após aviso permanente (ou espera
  >= 30 s): fechamento curto com o total. :meth:`VigiaDemora.resumo`
  lista as esperas >= 30 s por serviço/motivo/total, também curto.
- Paralelo: um aviso agregado (``2 esperas: MusicBrainz · 17s``,
  a mais antiga), nunca uma linha por faixa. Barra com bytes
  fluindo não avisa; barra sem bytes há 5 s ganha o postfix
  ``sem dados · Xs`` (:func:`postfix_sem_dados`).
- Qualquer largura (inclusive iPhone estreito): uma linha física
  só, sem ocupar a última coluna; o truncamento conta células e o
  prefixo, derruba motivo/tentativa primeiro e preserva etapa,
  provedor e tempo. Não-TTY/pipe/log: sem linha transitória nem
  ANSI, só permanentes. JSON: stdout intocado -- nada de texto, só
  evento estruturado (com item/motivo completos) no canal de
  eventos configurado. ``quiet``: nada até 60 s.
  ``NO_COLOR``/sem Unicode: ASCII.
- Login/QR/servidor (``aguardando_usuario=True``): espera do usuário
  não é demora incomum (sem permanente); a linha viva mostra a
  contagem de validade quando quem chama informa ``validade``.
  Heartbeat do modo (processando a fila/baixando) sem validade é só
  do Atalho (banner/`progress`): no terminal não imprime, p/ não
  intercalar com a árvore de downloads paralelos; aviso de demora
  real (espera de trabalho) continua no terminal pelo desenho.
  Linha permanente limpa a viva antes (:func:`limpar_linha_viva`,
  chamada pela fachada ``ui``) e a espera redesenha abaixo dela;
  toda escrita sai com flush imediato e a viva some ao terminar,
  sem resíduo nem linha repetida. Sem branco próprio: dentro do
  bloco (``Baixando``/ramos/``Concluído``) a viva cola na linha
  seguinte e a permanente seguinte (``Capa salva``, ramo,
  ``Concluído``) ocupa o lugar dela, sem ``\n`` extra nem salto;
  respiro é só entre blocos/painel, pelos mecanismos deles. A
  largura vem do fd do TTY a cada redesenho
  (``COLUMNS`` velho de rotação/split no a-Shell/iPad fazia a viva
  quebrar e duplicar a cada tick); com a barra de progresso dona
  da linha, a viva não desenha (o postfix da barra avisa).
- Motivo é vocabulário fechado pt-BR (:data:`MOTIVOS`); operação,
  serviço e item são limpos de URL/query/token/ANSI antes de exibir.
  Nunca token, URL com código/query ou segredo na linha.
- Rótulo em ``accent_color``, resto na cor padrão do terminal.

Uso pelos programas (adaptador fino)::

    from tidal_dl.auxiliares.demora import configurar_demora, vigiar, vigiar_async

    configurar_demora(accent=settings.accent_color, quiet=quiet,
                      json_modo=json_modo, eventos=emitir_evento)
    async with vigiar_async("buscando capa", servico="Apple", item=album):
        ...
    with vigiar("organizando", item=pasta) as espera:
        espera.atualizar(motivo="processando", tentativa=2, total_tentativas=5)
        ...

O vigia padrão já nasce ativo escrevendo em stderr (stdout/JSON
intocados), respeitando ``NO_COLOR`` e ``TIDAL_DL_DEMORA=off|quiet|json`` (ou ``ULTRA_CORE_DEMORA``);
quem tem superfície própria (Atalho, quiet, JSON, barra do tqdm)
configura uma vez no boot. Compatível com Python 3.10--3.15 e
a-Shell: só stdlib, nenhuma thread nova.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import shutil
import sys
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from types import TracebackType
from typing import Any

# Sem importar ultra_core.ui aqui: a UI importa utilidades, que importa
# este módulo (trava/limitador vigiados) -- importar a UI fecharia um
# ciclo. Accent entra como objeto com ``escape`` (o Accent da UI), texto
# "R;G;B" ou tupla RGB; detecção de cor/Unicode é a regra curta abaixo.
_RESET = "\033[0m"
_ACCENT_PADRAO_RGB = (95, 168, 211)


def _escape_accent(accent: Any) -> str:
    escape = getattr(accent, "escape", None)
    if isinstance(escape, str):
        return escape
    rgb: tuple[int, int, int] | None = None
    if isinstance(accent, (tuple, list)) and len(accent) == 3:
        try:
            rgb = (int(accent[0]), int(accent[1]), int(accent[2]))
        except (TypeError, ValueError):
            rgb = None
    elif isinstance(accent, str) and accent.strip():
        partes = accent.replace(",", ";").replace(" ", ";").split(";")
        try:
            valores = [int(parte) for parte in partes if parte]
        except ValueError:
            valores = []
        if len(valores) == 3 and all(0 <= v <= 255 for v in valores):
            rgb = (valores[0], valores[1], valores[2])
    if rgb is None:
        rgb = _ACCENT_PADRAO_RGB
    return f"\033[38;2;{rgb[0]};{rgb[1]};{rgb[2]}m"


def _detectar_cor(tty: bool) -> bool:
    if "NO_COLOR" in os.environ or "--no-color" in sys.argv:
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    if os.environ.get("TERM", "").lower() in ("dumb", "") and os.name != "nt":
        return False
    return tty


def _detectar_unicode() -> bool:
    return "utf" in (getattr(sys.stderr, "encoding", None) or "").lower()


__all__ = [
    "LIMIAR_ESPERA_CONHECIDA_S",
    "LIMIAR_LINHA_VIVA_S",
    "LIMIAR_PERMANENTE_S",
    "LIMIAR_QUIET_S",
    "MOTIVOS",
    "ConfigDemora",
    "EsperaDemora",
    "EventoDemora",
    "VigiaDemora",
    "configurar_demora",
    "barra_ativa",
    "definir_barra_ativa",
    "dormir_async",
    "dormir_sync",
    "formatar_espera",
    "limpar_linha_viva",
    "motivo_de_status",
    "postfix_sem_dados",
    "reiniciar_demora_para_testes",
    "resumo_esperas",
    "tela_espera_atalho",
    "vigia_padrao",
    "vigiar",
    "vigiar_async",
]

LIMIAR_LINHA_VIVA_S = 5.0
LIMIAR_ESPERA_CONHECIDA_S = 4.0
LIMIAR_PERMANENTE_S = 30.0
LIMIAR_QUIET_S = 60.0
_INTERVALO_PERMANENTE_S = 60.0

# Vocabulário fechado de motivos (código -> texto pt-BR exibido).
MOTIVOS: dict[str, str] = {
    "aguardando": "aguardando",
    "limite": "limite de requisições (429)",
    "servidor_instavel": "servidor instável (503)",
    "servidor_erro": "erro do servidor",
    "sem_resposta": "sem resposta",
    "reconectando": "reconectando",
    "aguardando_vaga": "aguardando vaga",
    "processando": "processando no aparelho",
    "pausa": "pausa configurada",
    "cooldown": "pausa pedida pelo serviço",
    "trava": "aguardando trava de arquivo",
    "banco": "aguardando banco de dados",
    "fila": "aguardando na fila",
    "usuario": "aguardando você",
    "sonda": "verificando o programa",
    "atualizacao": "verificando atualização",
    "hook": "executando comando configurado",
    "rede": "aguardando a rede",
}
_MOTIVOS_POR_TEXTO = {texto: codigo for codigo, texto in MOTIVOS.items()}

# Motivo curto da linha (o texto completo de MOTIVOS fica no evento
# estruturado). ``None`` = motivo redundante com o rótulo/detalhe
# ("aguardando vaga" depois de "Aguardando: MusicBrainz" só repete),
# então some da linha; os demais só entram quando informam algo novo.
_MOTIVOS_CURTOS: dict[str, str | None] = {
    "aguardando": None,
    "limite": "limite (429)",
    "servidor_instavel": "instável (503)",
    "servidor_erro": "erro do servidor",
    "sem_resposta": "sem resposta",
    "reconectando": "reconectando",
    "aguardando_vaga": None,
    "processando": "processando",
    "pausa": None,
    "cooldown": "pausa do serviço",
    "trava": "trava de arquivo",
    "banco": "banco de dados",
    "fila": None,
    "usuario": None,
    "sonda": None,
    "atualizacao": None,
    "hook": "comando configurado",
    "rede": None,
}

_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://\S+", re.IGNORECASE)
_SEGREDO = re.compile(
    r"\b(token|access_token|refresh_token|code|codigo|senha|password|secret|"
    r"authorization|cookie|session|api[_-]?key)\s*[:=]\s*\S+",
    re.IGNORECASE,
)
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))")
_CONTROLE = re.compile(r"[\x00-\x1f\x7f]+")


def _limpo(texto: object, limite: int = 60) -> str:
    """Texto exibível: sem URL/query/token/ANSI/controle, uma linha só."""
    bruto = _ANSI.sub("", str(texto or ""))
    bruto = _URL.sub("", bruto)
    bruto = _SEGREDO.sub("", bruto)
    bruto = _CONTROLE.sub(" ", bruto)
    bruto = " ".join(bruto.split()).strip(" ·|-,;:")
    if len(bruto) > limite:
        bruto = bruto[: max(1, limite - 1)].rstrip() + "…"
    return bruto


def _sem_acento(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c)).replace(
        "…", "..."
    )


def _motivo_codigo(motivo: object) -> str:
    bruto = str(motivo or "").strip().lower()
    if bruto in MOTIVOS:
        return bruto
    if bruto in _MOTIVOS_POR_TEXTO:
        return _MOTIVOS_POR_TEXTO[bruto]
    return "aguardando"


def motivo_de_status(status: int) -> str:
    """Código de motivo fechado para um status HTTP de retry."""
    if status == 429:
        return "limite"
    if status == 503:
        return "servidor_instavel"
    if status in (408, 425):
        return "sem_resposta"
    return "servidor_erro"


def _largura_celulas(texto: str) -> int:
    """Largura visível aproximada (CJK=2, combinante=0), sem ANSI."""
    total = 0
    for caractere in _ANSI.sub("", texto):
        if unicodedata.combining(caractere):
            continue
        total += 2 if unicodedata.east_asian_width(caractere) in {"W", "F"} else 1
    return total


def _truncar_celulas(texto: str, limite: int, *, unicode: bool = True) -> str:
    """Trunca p/ caber em ``limite`` células, sem fatiar número.

    Derruba segmentos inteiros do meio (``·``); o fim carrega
    tempo no fim ("tenta em 30s") e fica
    intacto -- corte pelo meio transformava 646 em …6.
    """
    if limite <= 0:
        return ""
    if _largura_celulas(texto) <= limite:
        return texto
    reticencias = "…" if unicode else "."
    sep = " · " if unicode else " | "
    segmentos = texto.split(sep)
    # Segmentos do meio cedem primeiro; o tempo do fim fica.
    cortou = False
    while len(segmentos) > 3 and _largura_celulas(sep.join(segmentos)) > limite:
        segmentos.pop(0)
        cortou = True
    if cortou:
        segmentos.insert(0, reticencias)
    texto = sep.join(segmentos)
    if _largura_celulas(texto) > limite:
        # Último recurso: cauda (contagem/motivo) intacta, cabeça corta.
        cauda = segmentos[-1] if segmentos else texto
        if _largura_celulas(cauda) > limite - 2:
            corte = []
            largura = 0
            for caractere in cauda:
                celulas = (
                    0
                    if unicodedata.combining(caractere)
                    else (2 if unicodedata.east_asian_width(caractere) in {"W", "F"} else 1)
                )
                if largura + celulas > limite - 1:
                    break
                corte.append(caractere)
                largura += celulas
            return "".join(corte).rstrip() + reticencias
        cabeca = sep.join(segmentos[:-1])
        if _largura_celulas(cauda) + 4 > limite:
            return reticencias + cauda
        cabe = limite - _largura_celulas(cauda) - 4
        corte = []
        largura = 0
        for caractere in cabeca:
            celulas = (
                0
                if unicodedata.combining(caractere)
                else (2 if unicodedata.east_asian_width(caractere) in {"W", "F"} else 1)
            )
            if largura + celulas > cabe:
                break
            corte.append(caractere)
            largura += celulas
        texto = "".join(corte).rstrip() + reticencias + sep + cauda
    return texto


def _duracao(segundos: float) -> str:
    total = max(0, round(segundos))
    if total < 60:
        return f"{total}s"
    minutos, resto = divmod(total, 60)
    return f"{minutos}min{resto:02d}s" if resto else f"{minutos}min"


def _etapa_curta(operacao: str, servico: str, motivo: str) -> tuple[str, str]:
    """(rótulo, detalhe) curtos, sem repetir etapa/provedor/título.

    A operação livre dos programas ("buscando capa", "consultando
    MusicBrainz") vira etapa de uma palavra + provedor uma vez só;
    sem provedor, o detalhe é o motivo curto ou a própria operação
    (que aí é a única informação). O item/título nunca entra: já
    está na largada da faixa (``[02/12] Baixando: ...``).
    """
    op = _sem_acento(operacao).lower()
    if "capa" in op:
        return "Capa", servico or "aguardando"
    if "letra" in op:
        return "Letra", servico or "aguardando"
    if "genero" in op:
        return "Gênero", servico or "aguardando"
    if "convertendo" in op:
        return "Conversão", "vídeo" if "video" in op else "áudio" if "audio" in op else "aguardando"
    if "verificando audio" in op or "verificando integridade" in op:
        return "Verificação", "áudio"
    if "lixeira" in op:
        return "Lixeira", "limpando"
    if "limite de banda" in op:
        return "Aguardando", "limite de banda"
    if "pausa entre faixas" in op or "proxima sincronizacao" in op:
        return "Aguardando", "pausa"
    if "monitorando" in op:
        return "Monitorando", servico or "pasta"
    if "login" in op or motivo == "usuario":
        return "Login", servico or "aguardando você"
    if "baixando" in op or "download" in op:
        return "Download", servico or "aguardando"
    if "atualiza" in op:
        return "Atualização", servico or "aguardando"
    if "biblioteca" in op:
        return "Biblioteca", servico or "aguardando"
    if "relatorio" in op:
        return "Relatório", servico or "aguardando"
    if "trava" in op:
        return "Trava", servico or "aguardando"
    if "hook" in op or motivo == "hook":
        return "Hook", servico or "executando"
    if "verificando programa" in op or motivo == "sonda":
        return "Programa", servico or "verificando"
    if "organizando" in op or "organizar" in op:
        return "Organizando", servico or "aguardando"
    if servico:
        # "consultando MusicBrainz" + servico MusicBrainz: o provedor
        # já diz tudo; repetir a operação era a linha longa da foto.
        return "Aguardando", servico
    if "nova tentativa" in op:
        return "Aguardando", "nova tentativa"
    if "vaga" in op:
        return "Aguardando", "vaga"
    curto = _MOTIVOS_CURTOS.get(motivo)
    if curto:
        return "Aguardando", curto
    return "Aguardando", operacao


def _cortar_celulas(texto: str, limite: int, *, unicode: bool = True) -> str:
    """Corta ``texto`` p/ ``limite`` células com reticências no fim."""
    if _largura_celulas(texto) <= limite:
        return texto
    reticencias = "…" if unicode else "..."
    if limite <= len(reticencias):
        return reticencias[: max(0, limite)]
    corte: list[str] = []
    largura = 0
    for caractere in texto:
        celulas = (
            0
            if unicodedata.combining(caractere)
            else (2 if unicodedata.east_asian_width(caractere) in {"W", "F"} else 1)
        )
        if largura + celulas > limite - len(reticencias):
            break
        corte.append(caractere)
        largura += celulas
    return "".join(corte).rstrip() + reticencias


def _montar_curta(
    rotulo: str,
    detalhe: str,
    extras: list[str],
    tempo: str,
    limite: int,
    *,
    unicode: bool = True,
    rotulo_curto: str = "",
    tempo_curto: str = "",
) -> str:
    """``Rótulo: detalhe · extra · tempo`` cabendo em ``limite`` células.

    Extras (motivo/tentativa) caem primeiro, na ordem dada; depois o
    detalhe encurta com reticências (ou some, se não sobra espaço
    legível) e só então o rótulo. Etapa/provedor/tempo sobrevivem
    sempre que fisicamente cabem -- nunca fatiar o número do tempo.
    """
    sep = " · " if unicode else " | "

    def montar(rot: str, det: str, ext: list[str]) -> str:
        partes = [det, *ext, tempo] if det else [*ext, tempo]
        return f"{rot}: {sep.join(partes)}"

    extras = list(extras)
    texto = montar(rotulo, detalhe, extras)
    while extras and _largura_celulas(texto) > limite:
        extras.pop(0)
        texto = montar(rotulo, detalhe, extras)
    if _largura_celulas(texto) <= limite:
        return texto
    # Rótulo/tempo abreviam antes de o provedor (detalhe) cortar.
    if rotulo_curto and rotulo_curto != rotulo:
        rotulo = rotulo_curto
        texto = montar(rotulo, detalhe, extras)
        if _largura_celulas(texto) <= limite:
            return texto
    if tempo_curto and tempo_curto != tempo:
        tempo = tempo_curto
        texto = montar(rotulo, detalhe, extras)
        if _largura_celulas(texto) <= limite:
            return texto
    # Sobra p/ o detalhe: limite - "Rótulo: " - sep - tempo.
    sobra = limite - _largura_celulas(rotulo) - 2 - _largura_celulas(sep) - _largura_celulas(tempo)
    if sobra >= 4:
        return montar(rotulo, _cortar_celulas(detalhe, sobra, unicode=unicode), extras)
    texto = montar(rotulo, "", extras)
    if _largura_celulas(texto) <= limite:
        return texto
    sobra_rotulo = limite - 2 - _largura_celulas(tempo)
    if sobra_rotulo >= 1:
        return montar(_cortar_celulas(rotulo, sobra_rotulo, unicode=unicode), "", [])
    return _cortar_celulas(tempo, limite, unicode=unicode)


@dataclass
class ConfigDemora:
    """Superfície do vigia; quem chama traduz a própria CLI para isto."""

    accent: Any = None  # Accent da UI, "R;G;B" ou tupla RGB
    largura: int | None = None  # None = terminal (COLUMNS/shutil)
    tty: bool | None = None  # None = stderr.isatty()
    cor: bool | None = None  # None = detectar_cor() (NO_COLOR etc.)
    unicode: bool | None = None  # None = detectar_unicode()
    quiet: bool = False
    json_modo: bool = False
    atalho: bool = False  # texto puro do Atalho: nada de linha aqui
    ativo: bool = True
    escrever: Callable[[str], None] | None = None  # None = stderr
    eventos: Callable[[dict[str, Any]], None] | None = None
    relogio: Callable[[], float] = time.monotonic
    limiar_viva: float = LIMIAR_LINHA_VIVA_S
    limiar_permanente: float = LIMIAR_PERMANENTE_S
    limiar_quiet: float = LIMIAR_QUIET_S
    limiar_conhecida: float = LIMIAR_ESPERA_CONHECIDA_S


@dataclass(frozen=True)
class EventoDemora:
    """Evento estruturado (canal JSON/eventos; nunca vai ao stdout)."""

    tipo: str  # "aviso" | "permanente" | "fechamento" | "resumo"
    operacao: str
    servico: str
    item: str
    motivo: str
    decorrido_s: float
    tentativa: int | None = None
    total_tentativas: int | None = None
    proxima_em_s: float | None = None
    esperas: int = 1

    def como_dict(self) -> dict[str, Any]:
        return {
            "evento": "demora",
            "tipo": self.tipo,
            "operacao": self.operacao,
            "servico": self.servico,
            "item": self.item,
            "motivo": MOTIVOS.get(self.motivo, self.motivo),
            "decorrido_s": round(self.decorrido_s, 1),
            "tentativa": self.tentativa,
            "total_tentativas": self.total_tentativas,
            "proxima_em_s": (round(self.proxima_em_s, 1) if self.proxima_em_s is not None else None),
            "esperas": self.esperas,
        }


@dataclass
class _Registro:
    operacao: str
    servico: str
    item: str
    motivo: str
    inicio: float
    tentativa: int | None = None
    total_tentativas: int | None = None
    espera_ate: float | None = None  # relógio em que a próxima tentativa sai
    espera_total: float = 0.0
    aguardando_usuario: bool = False
    validade_ate: float | None = None
    ultimo_byte: float | None = None
    permanente_em: float | None = None  # última linha permanente
    avisou: bool = False
    teve_stall: bool = False  # demora real observada (sem bytes)
    agregado: bool = False  # permanente saiu no aviso agregado do grupo


class EsperaDemora:
    """Handle de uma operação vigiada; atualizar/concluir são baratos."""

    def __init__(self, vigia: VigiaDemora, registro: _Registro) -> None:
        self._vigia = vigia
        self._registro = registro
        self._fechada = False

    @property
    def decorrido(self) -> float:
        return max(0.0, self._vigia._agora() - self._registro.inicio)

    def atualizar(
        self,
        *,
        operacao: str | None = None,
        servico: str | None = None,
        item: str | None = None,
        motivo: str | None = None,
        tentativa: int | None = None,
        total_tentativas: int | None = None,
        proxima_em: float | None = None,
        validade: float | None = None,
    ) -> None:
        """Atualiza o que a linha mostra (motivo é código fechado)."""
        with self._vigia._trava:
            reg = self._registro
            if operacao is not None:
                reg.operacao = _limpo(operacao) or reg.operacao
            if servico is not None:
                reg.servico = _limpo(servico, 40)
            if item is not None:
                reg.item = _limpo(item)
            if motivo is not None:
                reg.motivo = _motivo_codigo(motivo)
            if tentativa is not None:
                reg.tentativa = max(1, int(tentativa))
            if total_tentativas is not None:
                reg.total_tentativas = max(1, int(total_tentativas))
            if proxima_em is not None:
                reg.espera_total = max(0.0, float(proxima_em))
                reg.espera_ate = self._vigia._agora() + reg.espera_total
            if validade is not None:
                reg.validade_ate = self._vigia._agora() + max(0.0, float(validade))
        self._vigia.tick()

    def registrar_bytes(self) -> None:
        """Bytes fluindo: a barra anda e o postfix some."""
        with self._vigia._trava:
            self._registro.ultimo_byte = self._vigia._agora()

    def postfix(self) -> str:
        return self._vigia._postfix(self._registro)

    def concluir(self, *, falhou: bool = False) -> float:
        """Fecha a espera; devolve o decorrido. Idempotente."""
        if self._fechada:
            return self.decorrido
        self._fechada = True
        return self._vigia._fechar(self._registro, falhou=falhou)

    def __enter__(self) -> EsperaDemora:
        return self

    def __exit__(
        self,
        tipo: type[BaseException] | None,
        valor: BaseException | None,
        _rastro: TracebackType | None,
    ) -> None:
        self.concluir(falhou=tipo is not None)

    async def __aenter__(self) -> EsperaDemora:
        self._vigia._garantir_tarefa()
        return self

    async def __aexit__(
        self,
        tipo: type[BaseException] | None,
        valor: BaseException | None,
        _rastro: TracebackType | None,
    ) -> None:
        self.concluir(falhou=tipo is not None)


class VigiaDemora:
    """Registro de esperas + desenho das linhas (ver docstring do módulo)."""

    def __init__(self, config: ConfigDemora | None = None) -> None:
        self.config = config or ConfigDemora()
        self._trava = threading.Lock()
        self._ativos: dict[int, _Registro] = {}
        self._proximo_id = 0
        self._historico: list[_Registro] = []  # esperas >= permanente
        self._duracoes: list[float] = []
        self._linha_viva = False
        self._barra_ativa = 0
        self._ultima_viva_em = 0.0
        self._ultimo_permanente_em: float | None = None
        self._tarefa: asyncio.Task[None] | None = None
        self._tarefa_loop: asyncio.AbstractEventLoop | None = None
        self._armado_ate = 0.0

    # -- superfície resolvida -------------------------------------------
    def _agora(self) -> float:
        return float(self.config.relogio())

    def _largura(self) -> int:
        if self.config.largura:
            return max(8, int(self.config.largura))
        # Fd do TTY primeiro, a cada redesenho: ``shutil`` lê
        # ``COLUMNS`` antes do fd, e no a-Shell/iPad o COLUMNS do
        # shell fica velho ao girar/dividir a janela -- viva maior
        # que a tela quebra e cada redesenho vira linha repetida.
        for fluxo in (sys.stderr, sys.stdout):
            try:
                if fluxo.isatty():
                    return max(8, os.get_terminal_size(fluxo.fileno()).columns)
            except Exception:
                continue
        try:
            return max(8, shutil.get_terminal_size().columns)
        except Exception:
            return 80

    def _tty(self) -> bool:
        if self.config.tty is not None:
            return bool(self.config.tty)
        try:
            return bool(sys.stderr.isatty())
        except Exception:
            return False

    def _cor(self) -> bool:
        if self.config.cor is not None:
            return bool(self.config.cor)
        return _detectar_cor(self._tty())

    def _unicode(self) -> bool:
        if self.config.unicode is not None:
            return bool(self.config.unicode)
        return _detectar_unicode()

    def _escrever(self, texto: str) -> None:
        if self.config.escrever is not None:
            self.config.escrever(texto)
            return
        with contextlib.suppress(Exception):
            sys.stderr.write(texto)
            sys.stderr.flush()

    def _emitir_evento(self, evento: EventoDemora) -> None:
        # Desligado (TIDAL_DL_DEMORA=off) não emite nem evento: o canal
        # estruturado é a mesma superfície do texto, só muda o formato.
        if self.config.ativo and self.config.eventos is not None:
            with contextlib.suppress(Exception):
                self.config.eventos(evento.como_dict())

    # -- registro ---------------------------------------------------------
    def iniciar(
        self,
        operacao: str,
        *,
        servico: str = "",
        item: str = "",
        motivo: str = "aguardando",
        tentativa: int | None = None,
        total_tentativas: int | None = None,
        espera_conhecida: float | None = None,
        aguardando_usuario: bool = False,
        validade: float | None = None,
    ) -> EsperaDemora:
        agora = self._agora()
        registro = _Registro(
            operacao=_limpo(operacao) or "aguardando",
            servico=_limpo(servico, 40),
            item=_limpo(item),
            motivo=_motivo_codigo(motivo),
            inicio=agora,
            tentativa=tentativa,
            total_tentativas=total_tentativas,
            aguardando_usuario=bool(aguardando_usuario),
        )
        if espera_conhecida is not None:
            registro.espera_total = max(0.0, float(espera_conhecida))
            registro.espera_ate = agora + registro.espera_total
        if validade is not None:
            registro.validade_ate = agora + max(0.0, float(validade))
        with self._trava:
            self._proximo_id += 1
            self._ativos[self._proximo_id] = registro
        self.tick()
        return EsperaDemora(self, registro)

    def _fechar(self, registro: _Registro, *, falhou: bool) -> float:
        agora = self._agora()
        decorrido = max(0.0, agora - registro.inicio)
        with self._trava:
            for chave, valor in list(self._ativos.items()):
                if valor is registro:
                    del self._ativos[chave]
            # Download longo com bytes fluindo o tempo todo não é
            # espera longa: sem stall observado, nada de histórico/
            # resumo/fechamento só pela duração total.
            fluxo_sem_stall = registro.ultimo_byte is not None and not registro.teve_stall
            # Resumo segue o limiar da superfície: no quiet, espera de
            # 40 s ficou silenciosa e não aparece no resumo ao sair.
            limiar_resumo = self.config.limiar_quiet if self.config.quiet else self.config.limiar_permanente
            if decorrido >= limiar_resumo and not registro.aguardando_usuario and not fluxo_sem_stall:
                self._historico.append(registro)
                self._duracoes.append(decorrido)
            restantes = bool(self._ativos)
            if not restantes:
                # Limite de repetição é do grupo em andamento: grupo
                # novo (pausa sequencial seguinte) avisa de novo.
                self._ultimo_permanente_em = None
        limiar_emissao = self.config.limiar_quiet if self.config.quiet else self.config.limiar_permanente
        with self._trava:
            grupo_restante = any(r.agregado for r in self._ativos.values())
        if registro.agregado and grupo_restante:
            pass  # fechamento do grupo sai uma vez, no último que terminar
        elif registro.permanente_em is not None or (
            decorrido >= limiar_emissao
            and not registro.aguardando_usuario
            and not (registro.ultimo_byte is not None and not registro.teve_stall)
        ):
            rotulo = "Encerrada" if not falhou else "Interrompida"
            self._linha_permanente(registro, agora, rotulo=rotulo, tipo="fechamento")
        elif self._linha_viva and not restantes:
            self._limpar_viva()
        if restantes:
            self.tick()
        return decorrido

    # -- desenho ----------------------------------------------------------
    def _texto(
        self,
        registro: _Registro,
        agora: float,
        *,
        rotulo: str = "",
        esperas: int = 1,
        fechamento: bool = False,
    ) -> str:
        """Linha curta ``Rótulo: provedor · tempo`` (sem título/item).

        ``rotulo`` troca a etapa (fechamento), ``esperas`` > 1 agrega
        o paralelo na mais antiga e ``fechamento`` mostra o total
        decorrido em vez de contagem regressiva/validade. O limite já
        desconta prefixo (``[*] ``/``[!] ``) e a última coluna.
        """
        decorrido = max(0.0, agora - registro.inicio)
        etapa, detalhe = _etapa_curta(registro.operacao, registro.servico, registro.motivo)
        if esperas > 1:
            rotulo = f"{esperas} esperas"
            if etapa != "Aguardando" and detalhe != "aguardando":
                detalhe = f"{etapa} {detalhe}"
            elif detalhe == "aguardando":
                detalhe = etapa
        elif rotulo:
            # Fechamento: etapa+provedor viram o detalhe, uma vez só.
            if etapa != "Aguardando" and detalhe != "aguardando":
                detalhe = f"{etapa} {detalhe}"
            elif detalhe == "aguardando":
                detalhe = etapa
        else:
            rotulo = etapa
        extras: list[str] = []
        if not fechamento:
            curto = _MOTIVOS_CURTOS.get(registro.motivo)
            if registro.motivo in {"banco", "trava"} and etapa in {"Biblioteca", "Trava", "Relatório"}:
                curto = None  # a etapa já diz onde travou
            if registro.motivo == "hook" and etapa == "Hook":
                curto = None
            if registro.motivo == "processando" and etapa != "Aguardando":
                curto = None  # Conversão/Lixeira/Verificação já dizem
            if curto and curto != detalhe and curto not in detalhe:
                extras.append(curto)
            if registro.tentativa:
                if registro.total_tentativas:
                    extras.append(f"{registro.tentativa}/{registro.total_tentativas}")
                else:
                    extras.append(f"tentativa {registro.tentativa}")
        if fechamento:
            tempo = _duracao(decorrido)
        elif registro.validade_ate is not None:
            tempo = f"válido {_duracao(max(0.0, registro.validade_ate - agora))}"
        elif registro.espera_ate is not None and registro.espera_ate > agora:
            tempo = f"tenta em {_duracao(registro.espera_ate - agora)}"
        else:
            tempo = _duracao(decorrido)
        limite = max(1, self._largura() - 1 - 4)
        return _montar_curta(rotulo, detalhe, extras, tempo, limite, unicode=self._unicode())

    def _decorar(self, texto: str, *, permanente: bool) -> str:
        if not self._unicode():
            texto = _sem_acento(texto)
        prefixo = "[!] " if permanente else "[*] "
        texto = texto.removeprefix("[*] ").removeprefix("[!] ")
        # Rótulo antes de ':' em accent, resto na cor padrão (regra
        # das telas), na viva e na permanente igual.
        if ": " in texto:
            cabeca, resto = texto.split(": ", 1)
            rotulo = f"{prefixo}{cabeca}: "
        else:
            rotulo, resto = prefixo, texto
        # A linha NUNCA pode ocupar a última coluna: terminal que
        # avança ao escrever nela (a-Shell) quebra a linha, o próximo
        # "\r" cai na linha seguinte e cada redesenho vira uma linha
        # permanente repetida de "Aguardando" (foto 2026-12-26). O
        # prefixo conta na largura -- era ele que estourava. O _texto
        # já monta curto cabendo; aqui é só a rede de segurança p/
        # resumo/rótulo longo, preservando o tempo no fim do resto.
        limite = max(1, self._largura() - 1)
        if _largura_celulas(rotulo) > limite - 8:
            rotulo = _cortar_celulas(rotulo, max(4, limite - 8), unicode=self._unicode())
        resto = _truncar_celulas(resto, max(1, limite - _largura_celulas(rotulo)), unicode=self._unicode())
        if self._cor() and self._tty():
            escape = _escape_accent(self.config.accent)
            if escape:
                return f"{escape}{rotulo}{_RESET}{resto}"
        return f"{rotulo}{resto}"

    def _assumir_slot_nucleo(self) -> None:
        """Assume o slot vivo único do núcleo como ``demora`` (#137).

        O desenho continua local (stderr, sem branco próprio: a viva
        nasce na linha do cursor e a permanente ocupa o lugar dela),
        mas o estado do slot é compartilhado: a vigia de faixa do
        renderer vê dono ``demora`` e cede, em vez de alternar duas
        vivas na mesma linha física. O prefixo do núcleo é ignorado
        de propósito -- quem manda no respiro é a permanente
        seguinte, não a viva (branco aqui viraria branco entre
        blocos de faixa). Núcleo antigo sem slot: no-op.
        """
        nucleo = globals().get("_nucleo_demora")
        if nucleo is not None and hasattr(nucleo, "assumir_linha_viva"):
            with contextlib.suppress(Exception):
                nucleo.assumir_linha_viva("demora")

    def _liberar_slot_nucleo(self) -> None:
        """Libera o slot se ele é da demora (etapa dona fica intacta)."""
        nucleo = globals().get("_nucleo_demora")
        if nucleo is None or not hasattr(nucleo, "limpar_slot_vivo"):
            return
        with contextlib.suppress(Exception):
            if nucleo.dono_linha_viva() == "demora":
                nucleo.limpar_slot_vivo()

    def _registrar_permanente_nucleo(self) -> None:
        """Permanente local na tela: slot livre, última linha conteúdo."""
        if not self._tty():
            return
        nucleo = globals().get("_nucleo_demora")
        if nucleo is not None and hasattr(nucleo, "registrar_saida_permanente"):
            with contextlib.suppress(Exception):
                nucleo.registrar_saida_permanente(ultima_vazia=False)

    def _limpar_viva(self) -> None:
        if self._linha_viva and self._tty() and not self.config.json_modo:
            # Sem avançar: o cursor fica no lugar da viva e a
            # permanente seguinte escreve aí, na mesma linha --
            # sem \n extra, sem salto, sem branco dentro do bloco.
            self._escrever("\r\033[K")
        self._linha_viva = False
        self._liberar_slot_nucleo()
        # Redesenho imediato no próximo tick: quem limpa p/ imprimir
        # linha permanente não pode deixar a espera muda por ~1 s.
        self._ultima_viva_em = 0.0

    def limpar_linha_viva(self) -> None:
        """Limpa a linha transitória antes de uma linha permanente.

        Sem isto, o print permanente (stdout) cola no fim da linha
        viva (stderr, sem "\n") e confirma as duas na mesma linha
        física -- o "[10/20] Baixando" grudado no "Aguardando" da
        foto. A espera continua registrada e redesenha no tick
        seguinte, abaixo da linha permanente: uma linha só, sempre.
        """
        self._limpar_viva()

    def barra_ativa(self) -> bool:
        """Barra de progresso dona da linha física agora?"""
        return self._barra_ativa > 0

    def definir_barra_ativa(self, ativa: bool) -> None:
        """Barra de progresso dona da linha: a viva não desenha.

        Barra e viva no mesmo stderr se sobrescreviam alternando
        (salto/duplicada); durante a barra quem avisa a pausa é o
        postfix ``sem dados`` dela. Ao fechar, a barra apaga a
        própria linha e a permanente seguinte ocupa o lugar dela.
        """
        if ativa:
            if self._barra_ativa == 0:
                self._limpar_viva()  # barra ocupa o lugar da viva
            self._barra_ativa += 1
        elif self._barra_ativa:
            self._barra_ativa -= 1

    def _linha_permanente(
        self,
        registro: _Registro,
        agora: float,
        *,
        rotulo: str = "",
        tipo: str = "permanente",
        esperas: int = 1,
    ) -> None:
        registro.avisou = True
        evento = EventoDemora(
            tipo=tipo,
            operacao=registro.operacao,
            servico=registro.servico,
            item=registro.item,
            motivo=registro.motivo,
            decorrido_s=max(0.0, agora - registro.inicio),
            tentativa=registro.tentativa,
            total_tentativas=registro.total_tentativas,
            proxima_em_s=(max(0.0, registro.espera_ate - agora) if registro.espera_ate else None),
            esperas=esperas,
        )
        self._emitir_evento(evento)
        if self.config.json_modo or self.config.atalho or not self.config.ativo:
            return
        self._limpar_viva()
        texto = self._texto(registro, agora, rotulo=rotulo, esperas=esperas, fechamento=tipo == "fechamento")
        self._escrever(self._decorar(texto, permanente=True) + "\n")
        self._registrar_permanente_nucleo()

    def _postfix(self, registro: _Registro) -> str:
        if registro.ultimo_byte is None:
            return ""
        sem = self._agora() - registro.ultimo_byte
        if sem < self.config.limiar_viva:
            return ""
        sep = " · " if self._unicode() else " | "
        texto = f"sem dados{sep}{_duracao(sem)}"
        return texto if self._unicode() else _sem_acento(texto)

    # -- vigia ------------------------------------------------------------
    def tick(self, agora: float | None = None) -> None:
        """Redesenha o que venceu; barato e seguro de chamar sempre."""
        if not self.config.ativo or self.config.atalho:
            return
        instante = self._agora() if agora is None else float(agora)
        with self._trava:
            ativos = list(self._ativos.values())
        if not ativos:
            self._limpar_viva()
            return
        limiar = self.config.limiar_quiet if self.config.quiet else self.config.limiar_viva
        permanente = self.config.limiar_quiet if self.config.quiet else self.config.limiar_permanente
        devidos: list[_Registro] = []
        for registro in ativos:
            # Bytes fluindo não é demora: a árvore/barra já é o
            # progresso (desenho aprovado). Só stall/retry -- sem
            # byte novo há >= limiar -- ganha linha "Aguardando".
            if registro.ultimo_byte is not None and instante - registro.ultimo_byte < self.config.limiar_viva:
                continue
            decorrido = instante - registro.inicio
            conhecida = (
                registro.espera_total >= self.config.limiar_conhecida
                and registro.espera_ate is not None
                and instante < registro.espera_ate
            )
            if (conhecida and not self.config.quiet) or decorrido >= limiar:
                devidos.append(registro)
        # Permanente: aos 30 s (60 no quiet), depois <= 1/min -- um
        # aviso só para o grupo paralelo, com limite compartilhado.
        atrasados = [
            r
            for r in ativos
            if not r.aguardando_usuario
            and instante - r.inicio >= permanente
            and not (r.ultimo_byte is not None and instante - r.ultimo_byte < self.config.limiar_viva)
        ]
        if atrasados and (
            self._ultimo_permanente_em is None
            or instante - self._ultimo_permanente_em >= _INTERVALO_PERMANENTE_S
        ):
            self._ultimo_permanente_em = instante
            for registro in atrasados:
                registro.permanente_em = instante
                registro.agregado = len(atrasados) > 1
            mais_antiga = min(atrasados, key=lambda r: r.inicio)
            self._linha_permanente(mais_antiga, instante, esperas=len(atrasados))
        # Heartbeat do modo (processando a fila/baixando/repetindo:
        # `aguardando_usuario` sem validade) é só do Atalho — lá o
        # canal é o banner/`progress`. No terminal a árvore/barras
        # já mostram vida, e a linha viva intercalava com a árvore
        # paralela (foto do Eduardo 2026-12-24). Espera real de
        # trabalho e validade de login continuam no terminal.
        devidos = [r for r in devidos if not r.aguardando_usuario or r.validade_ate is not None]
        # Stall observado marca já aqui: em JSON/não-TTY o tick sai
        # antes da linha viva, e sem a marca o fechamento/resumo
        # tratava a espera travada como fluxo saudável e sumia.
        for registro in devidos:
            if (
                registro.ultimo_byte is not None
                and instante - registro.ultimo_byte >= self.config.limiar_viva
            ):
                registro.teve_stall = True
        if not devidos:
            # Nada devido (ex.: bytes voltaram a fluir): a linha viva
            # anterior some em vez de ficar velha na tela.
            self._limpar_viva()
            return
        if self.config.json_modo:
            # Evento só no canal de eventos, no máximo 1x/s no agregado.
            if instante - self._ultima_viva_em >= 1.0:
                self._ultima_viva_em = instante
                mais_antiga = min(devidos, key=lambda r: r.inicio)
                self._emitir_evento(
                    EventoDemora(
                        tipo="aviso",
                        operacao=mais_antiga.operacao,
                        servico=mais_antiga.servico,
                        item=mais_antiga.item,
                        motivo=mais_antiga.motivo,
                        decorrido_s=max(0.0, instante - mais_antiga.inicio),
                        tentativa=mais_antiga.tentativa,
                        total_tentativas=mais_antiga.total_tentativas,
                        proxima_em_s=(
                            max(0.0, mais_antiga.espera_ate - instante)
                            if mais_antiga.espera_ate is not None
                            else None
                        ),
                        esperas=len(devidos),
                    )
                )
            return
        if not self._tty():
            return  # pipe/log: só permanentes, sem transitória nem ANSI
        if self._barra_ativa:
            return  # barra dona da linha; postfix dela avisa a pausa
        if instante - self._ultima_viva_em < 0.9 and self._linha_viva:
            return
        self._ultima_viva_em = instante
        mais_antiga = min(devidos, key=lambda r: r.inicio)
        texto = self._texto(mais_antiga, instante, esperas=len(devidos))
        for registro in devidos:
            registro.avisou = True
            if registro.ultimo_byte is not None:
                registro.teve_stall = True
        linha = self._decorar(texto, permanente=False)
        # Slot único do núcleo: assumir antes de desenhar p/ a vigia
        # de faixa do renderer ceder (uma viva só). Sem branco
        # próprio e sempre no mesmo lugar: dentro do bloco a viva é
        # a próxima linha dele, não uma separação.
        self._assumir_slot_nucleo()
        self._escrever("\r\033[K" + linha)
        self._linha_viva = True

    def _garantir_tarefa(self) -> None:
        """Uma tarefa do laço principal (sem thread nova) enquanto há espera."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        # Carência: quem arma (executor) registra a espera no worker
        # um instante depois; sem ela a tarefa via zero ativos e morria.
        self._armado_ate = time.monotonic() + 5.0
        if self._tarefa is not None and not self._tarefa.done() and self._tarefa_loop is loop:
            return
        self._tarefa_loop = loop
        self._tarefa = loop.create_task(self._vigiar_loop())

    async def _vigiar_loop(self) -> None:
        try:
            while True:
                with self._trava:
                    tem = bool(self._ativos)
                if not tem and time.monotonic() >= self._armado_ate:
                    return
                self.tick()
                await asyncio.sleep(min(1.0, max(0.05, self.config.limiar_viva)))
        except asyncio.CancelledError:
            return
        finally:
            if self._tarefa is asyncio.current_task():
                self._tarefa = None

    # -- esperas conhecidas -------------------------------------------------
    def dormir_sync(self, segundos: float, espera: EsperaDemora | None = None) -> None:
        """Dorme em fatias <= 1 s tickando (cooldown/retry/pausa síncronos)."""
        restante = max(0.0, float(segundos))
        if espera is not None:
            espera.atualizar(proxima_em=restante)
        while restante > 0:
            fatia = min(1.0, restante)
            time.sleep(fatia)
            restante -= fatia
            self.tick()

    async def dormir_async(self, segundos: float, espera: EsperaDemora | None = None) -> None:
        restante = max(0.0, float(segundos))
        if espera is not None:
            espera.atualizar(proxima_em=restante)
        self._garantir_tarefa()
        while restante > 0:
            fatia = min(1.0, restante)
            await asyncio.sleep(fatia)
            restante -= fatia
            self.tick()

    # -- resumo -------------------------------------------------------------
    def resumo(self) -> list[str]:
        """Esperas >= 30 s agrupadas por serviço/motivo/total (resumo final)."""
        grupos: dict[tuple[str, str], list[float]] = {}
        for registro, duracao in zip(self._historico, self._duracoes, strict=False):
            etapa, detalhe = _etapa_curta(registro.operacao, registro.servico, registro.motivo)
            nome = detalhe if etapa == "Aguardando" or detalhe == "aguardando" else f"{etapa} {detalhe}"
            if detalhe == "aguardando":
                nome = etapa
            chave = (nome, registro.motivo)
            grupos.setdefault(chave, []).append(duracao)
        linhas = []
        for (nome, motivo), duracoes in sorted(grupos.items()):
            curto = _MOTIVOS_CURTOS.get(motivo)
            extras = [curto] if curto and curto not in nome else []
            tempo = _duracao(sum(duracoes))
            if len(duracoes) > 1:
                tempo = f"total {tempo} · {len(duracoes)}x"
            limite = max(1, self._largura() - 1 - 4)
            linhas.append(
                _montar_curta(
                    "Espera longa",
                    nome,
                    extras,
                    tempo,
                    limite,
                    unicode=self._unicode(),
                    rotulo_curto="Espera",
                    tempo_curto=_duracao(sum(duracoes)),
                )
            )
        return linhas

    def emitir_resumo(self) -> list[str]:
        linhas = self.resumo()
        for linha in linhas:
            self._emitir_evento(EventoDemora("resumo", linha, "", "", "aguardando", 0.0))
            if not self.config.json_modo and not self.config.atalho and self.config.ativo:
                self._limpar_viva()
                self._escrever(self._decorar(linha, permanente=True) + "\n")
        return linhas

    @contextlib.contextmanager
    def vigiar(self, operacao: str, **kwargs: Any) -> Iterator[EsperaDemora]:
        espera = self.iniciar(operacao, **kwargs)
        try:
            yield espera
        except BaseException:
            espera.concluir(falhou=True)
            raise
        else:
            espera.concluir()

    @contextlib.asynccontextmanager
    async def vigiar_async(self, operacao: str, **kwargs: Any):
        espera = self.iniciar(operacao, **kwargs)
        self._garantir_tarefa()
        try:
            yield espera
        except BaseException:
            espera.concluir(falhou=True)
            raise
        else:
            espera.concluir()


# ---------------------------------------------------------------------------
# Vigia padrão do processo (o que o núcleo instrumenta por dentro)
# ---------------------------------------------------------------------------

_PADRAO: VigiaDemora | None = None
_TRAVA_PADRAO = threading.Lock()


def _config_do_ambiente() -> ConfigDemora:
    modo = (os.environ.get("TIDAL_DL_DEMORA") or os.environ.get("ULTRA_CORE_DEMORA", "")).strip().lower()
    return ConfigDemora(
        ativo=modo not in {"off", "0", "nao", "não", "false"},
        quiet=modo == "quiet",
        json_modo=modo == "json",
    )


def vigia_padrao() -> VigiaDemora:
    global _PADRAO
    with _TRAVA_PADRAO:
        if _PADRAO is None:
            _PADRAO = VigiaDemora(_config_do_ambiente())
        return _PADRAO


def _configurar_local(**kwargs: Any) -> VigiaDemora:
    """Configura a superfície do vigia padrão (uma vez, no boot).

    Aceita os campos de :class:`ConfigDemora`: ``accent``, ``largura``,
    ``tty``, ``cor``, ``unicode``, ``quiet``, ``json_modo``, ``atalho``,
    ``ativo``, ``escrever``, ``eventos``. Devolve o vigia.
    """
    vigia = vigia_padrao()
    for chave, valor in kwargs.items():
        if not hasattr(vigia.config, chave):
            raise TypeError(f"configuração de demora desconhecida: {chave}")
        setattr(vigia.config, chave, valor)
    return vigia


def _reiniciar_local() -> None:
    global _PADRAO
    with _TRAVA_PADRAO:
        _PADRAO = None


def vigiar(operacao: str, **kwargs: Any):
    """Contexto síncrono no vigia padrão: ``with vigiar(...) as espera:``."""
    return vigia_padrao().vigiar(operacao, **kwargs)


def vigiar_async(operacao: str, **kwargs: Any):
    """Contexto assíncrono no vigia padrão (tarefa no laço principal)."""
    return vigia_padrao().vigiar_async(operacao, **kwargs)


def dormir_sync(segundos: float, espera: EsperaDemora | None = None) -> None:
    vigia_padrao().dormir_sync(segundos, espera)


async def dormir_async(segundos: float, espera: EsperaDemora | None = None) -> None:
    await vigia_padrao().dormir_async(segundos, espera)


def postfix_sem_dados(ultimo_byte_em: float | None, *, agora: float | None = None) -> str:
    """Postfix da barra sem bytes há >= 5 s (``sem dados · Xs``) ou ``""``."""
    if ultimo_byte_em is None:
        return ""
    config = vigia_padrao().config
    if not config.ativo or config.atalho or config.json_modo:
        return ""  # desligado/Atalho/JSON: barra sem aviso de demora
    instante = time.monotonic() if agora is None else float(agora)
    sem = instante - float(ultimo_byte_em)
    limiar = config.limiar_quiet if config.quiet else LIMIAR_LINHA_VIVA_S
    if sem < limiar:
        return ""
    return f"sem dados · {_duracao(sem)}"


def formatar_espera(
    operacao: str,
    *,
    servico: str = "",
    item: str = "",
    motivo: str = "aguardando",
    decorrido: float = 0.0,
    tentativa: int | None = None,
    total_tentativas: int | None = None,
    proxima_em: float | None = None,
    largura: int = 80,
    unicode: bool = True,
) -> str:
    """Linha de espera curta e pura (sem ANSI), p/ adaptadores/testes.

    Mesmo formato da linha viva (``[*] Capa: Apple · 5s``), sem o
    ``item`` (título já visível na largada) e sem ocupar a última
    coluna: truncamento por células contando o prefixo.
    """
    vigia = VigiaDemora(ConfigDemora(largura=largura, tty=False, cor=False, unicode=unicode))
    registro = _Registro(
        operacao=_limpo(operacao) or "aguardando",
        servico=_limpo(servico, 40),
        item=_limpo(item),
        motivo=_motivo_codigo(motivo),
        inicio=0.0,
        tentativa=tentativa,
        total_tentativas=total_tentativas,
    )
    if proxima_em is not None:
        registro.espera_ate = float(decorrido) + float(proxima_em)
    texto = f"[*] {vigia._texto(registro, float(decorrido))}"
    if not unicode:
        texto = _sem_acento(texto)
    return _truncar_celulas(texto, max(1, largura - 1), unicode=unicode)


def tela_espera_atalho(
    servico: str = "",
    *,
    decorrido: float = 0.0,
    proxima_em: float | None = None,
    tentativa: int = 0,
    total_tentativas: int = 0,
) -> str:
    """Heartbeat do Atalho: texto puro, <= 32 caracteres, sem ANSI/JSON."""
    # Texto puro de no máximo 32 caracteres, como as telas do Atalho
    # (o ultra_core.atalho publicado não mostra ``tenta N/M``).
    if proxima_em is not None and proxima_em > 0:
        if tentativa:
            total = f"/{total_tentativas}" if total_tentativas else ""
            nome = _limpo(servico, 12) or "Tidal"
            texto = f"{nome} lento · tenta {tentativa}{total} · {_duracao(proxima_em)}"
        else:
            texto = f"Aguardando {_duracao(proxima_em)}"
    elif tentativa:
        total = f"/{total_tentativas}" if total_tentativas else ""
        nome = _limpo(servico, 18) or "Tidal"
        texto = f"{nome}: tentativa {tentativa}{total}"
    else:
        nome = _limpo(servico, 24) or "Tidal"
        texto = f"{nome}: aguardando"
        if decorrido >= LIMIAR_LINHA_VIVA_S:
            texto = f"{nome}: há {_duracao(decorrido)}"
    return texto[:32]


def limpar_linha_viva() -> None:
    """Limpa a linha viva do vigia padrão (antes de linha permanente)."""
    vigia_padrao().limpar_linha_viva()


def definir_barra_ativa(ativa: bool) -> None:
    """Barra de progresso dona da linha: viva do vigia não desenha."""
    vigia_padrao().definir_barra_ativa(ativa)


def barra_ativa() -> bool:
    """Barra dona da linha: nenhuma viva (demora/etapa) desenha por cima."""
    return vigia_padrao().barra_ativa()


def resumo_esperas() -> list[str]:
    """Linhas do resumo final do vigia padrão (esperas >= 30 s)."""
    return vigia_padrao().resumo()


# ---------------------------------------------------------------------------
# Ponte: vigia local é a superfície; o do núcleo fica silenciado
# ---------------------------------------------------------------------------
# Ver o docstring do módulo: o ultra_core.demora publicado ainda não
# tem as linhas concisas nem as correções da cópia local.
# ``USANDO_NUCLEO`` continua dizendo se a API delegada está em uso
# (hoje não); o núcleo presente é só silenciado, p/ a instrumentação
# interna dele não emitir em paralelo.

try:
    import importlib as _importlib

    _nucleo_demora: Any = _importlib.import_module("ultra_core.demora")
    if not hasattr(_nucleo_demora, "configurar_demora"):
        _nucleo_demora = None
except ImportError:  # núcleo anterior ao 0.10, sem demora
    _nucleo_demora = None

USANDO_NUCLEO = False


def _silenciar_nucleo() -> None:
    if _nucleo_demora is not None:
        with contextlib.suppress(Exception):
            _nucleo_demora.configurar_demora(ativo=False)


def configurar_demora(**kwargs: Any) -> VigiaDemora:
    """Configura o vigia local e silencia o do núcleo (ver acima)."""
    vigia = _configurar_local(**kwargs)
    _silenciar_nucleo()
    return vigia


def reiniciar_demora_para_testes() -> None:
    """Zera o vigia local e o do núcleo (isolamento entre testes)."""
    _reiniciar_local()
    if _nucleo_demora is not None:
        with contextlib.suppress(Exception):
            _nucleo_demora.reiniciar_demora_para_testes()
    _silenciar_nucleo()


_silenciar_nucleo()
