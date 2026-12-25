"""Ponte/reserva do aviso de demora: nenhuma espera possível fica muda.

Desenho aprovado (2026-12-23): vigia no núcleo
(``ultra_core.demora``, ultra-core PR #59), adaptador fino nos
programas. O ultra-core 0.10.0 (pin ``ultra-core>=0.10.0,<0.11``) já
traz o módulo, mas ainda sem as correções que esta cópia local tem e
os testes cobram: desligado não emite nem evento, resumo no quiet só
a partir de 60 s, postfix respeita desligado/quiet/Atalho/JSON, tela
estreita sem Unicode cabe na largura, espera do usuário não polui o
agregado e o heartbeat do Atalho mostra ``tenta N/M`` em 32
caracteres. Delegar a API inteira ao 0.10.0 regredia essas regras
(10 testes), então a ponte mantém o vigia local como superfície do
programa e silencia o vigia do núcleo (``ativo=False``) p/ a
instrumentação interna dele não duplicar nem regredir o aviso.
Quando o núcleo incorporar as correções, a delegação volta sem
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
  TTY, atualizada 1x/s: operação, serviço, item, decorrido,
  tentativa, motivo e contagem para a próxima tentativa.
- Espera conhecida >= 4 s (Retry-After/cooldown/pausa configurada):
  avisa de imediato, com contagem regressiva.
- Aos 30 s, uma linha permanente ``[!]``; depois no máximo 1/min.
  Fim após aviso permanente (ou espera >= 30 s): fechamento curto.
  :meth:`VigiaDemora.resumo` lista as esperas >= 30 s por
  serviço/motivo/total para o resumo final.
- Paralelo: um aviso agregado (``3 esperas · mais antiga: ...``),
  nunca uma linha por faixa. Barra com bytes fluindo não avisa;
  barra sem bytes há 5 s ganha o postfix ``sem dados há Xs``
  (:func:`postfix_sem_dados`).
- Tela estreita (< 60 colunas, iPhone): uma linha física abreviada,
  sem quebra. Não-TTY/pipe/log: sem linha transitória nem ANSI, só
  permanentes. JSON: stdout intocado -- nada de texto, só evento
  estruturado no canal de eventos configurado. ``quiet``: nada até
  60 s. ``NO_COLOR``/sem Unicode: ASCII.
- Login/QR/servidor (``aguardando_usuario=True``): espera do usuário
  não é demora incomum (sem permanente); a linha viva mostra a
  contagem de validade quando quem chama informa ``validade``.
  Heartbeat do modo (processando a fila/baixando) sem validade é só
  do Atalho (banner/`progress`): no terminal não imprime, p/ não
  intercalar com a árvore de downloads paralelos; aviso de demora
  real (espera de trabalho) continua no terminal pelo desenho.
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
    "dormir_async",
    "dormir_sync",
    "formatar_espera",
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
_LARGURA_ESTREITA = 60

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


def _duracao(segundos: float) -> str:
    total = max(0, round(segundos))
    if total < 60:
        return f"{total}s"
    minutos, resto = divmod(total, 60)
    return f"{minutos}min{resto:02d}s" if resto else f"{minutos}min"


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
            return max(20, int(self.config.largura))
        try:
            return max(20, shutil.get_terminal_size().columns)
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
            # Resumo segue o limiar da superfície: no quiet, espera de
            # 40 s ficou silenciosa e não aparece no resumo ao sair.
            limiar_resumo = self.config.limiar_quiet if self.config.quiet else self.config.limiar_permanente
            if decorrido >= limiar_resumo and not registro.aguardando_usuario:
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
            decorrido >= limiar_emissao and not registro.aguardando_usuario
        ):
            rotulo = "Demora encerrada" if not falhou else "Demora interrompida"
            self._linha_permanente(registro, agora, rotulo=rotulo, tipo="fechamento")
        elif self._linha_viva and not restantes:
            self._limpar_viva()
        if restantes:
            self.tick()
        return decorrido

    # -- desenho ----------------------------------------------------------
    def _texto(self, registro: _Registro, agora: float, *, estreita: bool) -> str:
        decorrido = max(0.0, agora - registro.inicio)
        sep = " · " if self._unicode() else " | "
        motivo = MOTIVOS.get(registro.motivo, "aguardando")
        proxima = None
        if registro.espera_ate is not None:
            proxima = max(0.0, registro.espera_ate - agora)
        validade = None
        if registro.validade_ate is not None:
            validade = max(0.0, registro.validade_ate - agora)
        if estreita:
            nome = registro.servico or registro.operacao
            partes = [f"[*] {nome}: aguardando", _duracao(decorrido)]
            if validade is not None:
                partes.append(f"válido {_duracao(validade)}")
            elif proxima is not None and proxima > 0:
                partes.append(f"tenta em {_duracao(proxima)}")
            elif registro.tentativa:
                partes.append(f"tentativa {registro.tentativa}")
            return sep.join(partes)
        partes = [registro.operacao]
        if registro.servico:
            partes.append(registro.servico)
        if registro.item:
            partes.append(registro.item)
        partes.append(motivo)
        if registro.tentativa:
            total = f"/{registro.total_tentativas}" if registro.total_tentativas else ""
            partes.append(f"tentativa {registro.tentativa}{total}")
        if validade is not None:
            partes.append(f"válido por mais {_duracao(validade)}")
        elif proxima is not None and proxima > 0:
            partes.append(f"próxima tentativa em {_duracao(proxima)}")
        partes.append(f"há {_duracao(decorrido)}")
        texto = sep.join(partes)
        # Não truncar justamente a contagem: item/operação cedem primeiro.
        largura = self._largura()
        if len(texto) + 14 > largura and registro.item:
            texto = sep.join([parte for parte in partes if parte != registro.item])
        if len(texto) + 14 > largura and registro.servico:
            texto = sep.join([parte for parte in partes if parte != registro.operacao])
        return texto

    def _decorar(self, texto: str, *, permanente: bool) -> str:
        if not self._unicode():
            texto = _sem_acento(texto)
        largura = self._largura()
        if len(texto) > largura:
            corte = texto[: max(1, largura - 1)].rstrip()
            texto = corte + ("…" if self._unicode() else ".")
        if permanente:
            rotulo, resto = "[!] ", texto
        elif texto.startswith("[*] "):
            rotulo, resto = "[*] ", texto[4:]
            # Rótulo antes de ':' em accent, resto padrão (regra da home).
            if ": " in resto:
                cabeca, resto = resto.split(": ", 1)
                rotulo = f"[*] {cabeca}: "
        elif ": " in texto:
            cabeca, resto = texto.split(": ", 1)
            rotulo = f"[*] {cabeca}: "
        else:
            rotulo, resto = "[*] ", texto
        if self._cor() and self._tty():
            escape = _escape_accent(self.config.accent)
            if escape:
                return f"{escape}{rotulo}{_RESET}{resto}"
        return f"{rotulo}{resto}"

    def _limpar_viva(self) -> None:
        if self._linha_viva and self._tty() and not self.config.json_modo:
            self._escrever("\r\033[K")
        self._linha_viva = False

    def _linha_permanente(
        self,
        registro: _Registro,
        agora: float,
        *,
        rotulo: str = "",
        tipo: str = "permanente",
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
        )
        self._emitir_evento(evento)
        if self.config.json_modo or self.config.atalho or not self.config.ativo:
            return
        self._limpar_viva()
        texto = self._texto(registro, agora, estreita=self._largura() < _LARGURA_ESTREITA)
        if rotulo:
            texto = f"{rotulo}: {texto}"
        self._escrever(self._decorar(texto, permanente=True) + "\n")

    def _postfix(self, registro: _Registro) -> str:
        if registro.ultimo_byte is None:
            return ""
        sem = self._agora() - registro.ultimo_byte
        if sem < self.config.limiar_viva:
            return ""
        texto = f"sem dados há {_duracao(sem)}"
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
        atrasados = [r for r in ativos if not r.aguardando_usuario and instante - r.inicio >= permanente]
        if atrasados and (
            self._ultimo_permanente_em is None
            or instante - self._ultimo_permanente_em >= _INTERVALO_PERMANENTE_S
        ):
            self._ultimo_permanente_em = instante
            for registro in atrasados:
                registro.permanente_em = instante
                registro.agregado = len(atrasados) > 1
            mais_antiga = min(atrasados, key=lambda r: r.inicio)
            if len(atrasados) == 1:
                self._linha_permanente(mais_antiga, instante)
            else:
                self._linha_permanente(
                    mais_antiga,
                    instante,
                    rotulo=f"{len(atrasados)} esperas longas, mais antiga",
                )
        # Heartbeat do modo (processando a fila/baixando/repetindo:
        # `aguardando_usuario` sem validade) é só do Atalho — lá o
        # canal é o banner/`progress`. No terminal a árvore/barras
        # já mostram vida, e a linha viva intercalava com a árvore
        # paralela (`[*] processando a fila: aguardando Ns` entre as
        # faixas, foto do Eduardo 2026-12-24). Espera real de
        # trabalho e validade de login continuam no terminal.
        de_trabalho = [r for r in devidos if not r.aguardando_usuario or r.validade_ate is not None]
        if not de_trabalho:
            return
        devidos = de_trabalho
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
        if instante - self._ultima_viva_em < 0.9 and self._linha_viva:
            return
        self._ultima_viva_em = instante
        estreita = self._largura() < _LARGURA_ESTREITA
        if len(devidos) == 1:
            texto = self._texto(devidos[0], instante, estreita=estreita)
            if not estreita:
                texto = f"Aguardando: {texto}"
        else:
            mais_antiga = min(devidos, key=lambda r: r.inicio)
            nome = mais_antiga.servico or mais_antiga.operacao
            decorrido_txt = _duracao(instante - mais_antiga.inicio)
            if estreita:
                texto = f"[*] {len(devidos)} esperas · {nome} há {decorrido_txt}"
            else:
                detalhe = self._texto(mais_antiga, instante, estreita=False)
                texto = f"Aguardando: {len(devidos)} esperas · mais antiga: {detalhe}"
        for registro in devidos:
            registro.avisou = True
        linha = self._decorar(texto, permanente=False)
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
            chave = (registro.servico or registro.operacao, MOTIVOS[registro.motivo])
            grupos.setdefault(chave, []).append(duracao)
        linhas = []
        for (servico, motivo), duracoes in sorted(grupos.items()):
            vezes = f" · {len(duracoes)}x" if len(duracoes) > 1 else ""
            linhas.append(f"Espera longa: {servico} · {motivo} · total {_duracao(sum(duracoes))}{vezes}")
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
    """Postfix da barra sem bytes há >= 5 s (``sem dados há Xs``) ou ``""``."""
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
    return f"sem dados há {_duracao(sem)}"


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
    """Linha de espera pura (sem ANSI), para adaptadores e testes."""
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
    texto = vigia._texto(registro, float(decorrido), estreita=largura < _LARGURA_ESTREITA)
    if largura >= _LARGURA_ESTREITA:
        texto = f"[*] Aguardando: {texto}"
    if not unicode:
        texto = _sem_acento(texto)
    return texto[:largura]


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
    # (o ultra_core.atalho do 0.10.0 não mostra ``tenta N/M``).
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


def resumo_esperas() -> list[str]:
    """Linhas do resumo final do vigia padrão (esperas >= 30 s)."""
    return vigia_padrao().resumo()


# ---------------------------------------------------------------------------
# Ponte: vigia local é a superfície; o do núcleo fica silenciado
# ---------------------------------------------------------------------------
# Ver o docstring do módulo: o ultra_core.demora do 0.10.0 ainda não
# tem as correções da cópia local. ``USANDO_NUCLEO`` continua dizendo
# se a API delegada está em uso (hoje não); o núcleo presente é só
# silenciado, p/ a instrumentação interna dele não emitir em paralelo.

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
