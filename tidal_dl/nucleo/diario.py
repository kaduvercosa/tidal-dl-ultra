"""Diário de erros que aprende, do tidal-dl-ultra.

A implementação é a do núcleo (``ultra_core.diario_erros``, ultra-core
pós-0.10.6): capa Apple, letras e downloads aprendem fonte que falhou
ou demorou, motivo sanitizado, prazo e fallback que funcionou, sem
esconder erro novo e sem rebaixar qualidade, letra ou capa boa. O
arquivo é ``diario_erros.json`` na pasta de config do programa, ao lado
do ``apple_cover_erros.json`` (que continua intacto).

Aqui fica só o que é deste programa: a pasta de config, a variável
``TIDAL_DL_DIARIO_ERROS`` (``=off`` desliga, ``=/caminho.json`` troca o
local; ``ULTRA_DIARIO_ERROS`` do núcleo também vale quando a do tidal
não está posta) e o shim para o núcleo publicado antigo (0.10.6), que
ainda não tem o módulo: sem ele, uma implementação local com o mesmo
contrato e o mesmo arquivo mantém o aprendizado funcionando até o
núcleo novo ser publicado -- nada quebra e nenhum formato muda.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable, Iterable, Optional, cast

logger = logging.getLogger(__name__)

ENV_DIARIO = "TIDAL_DL_DIARIO_ERROS"
ENV_DIARIO_NUCLEO = "ULTRA_DIARIO_ERROS"
ARQUIVO = "diario_erros.json"

if TYPE_CHECKING:
    from ultra_core.diario_erros import DecisaoDiario as _DecisaoDiarioTipo
    from ultra_core.diario_erros import DiarioErros as _DiarioErrosTipo

_DecisaoDiarioNucleo: Optional[type[_DecisaoDiarioTipo]] = None
_DiarioErrosNucleo: Optional[type[_DiarioErrosTipo]] = None
try:  # núcleo novo: a implementação compartilhada manda
    from ultra_core.diario_erros import DecisaoDiario as _DecisaoImportada
    from ultra_core.diario_erros import DiarioErros as _DiarioImportado

    _DecisaoDiarioNucleo = _DecisaoImportada
    _DiarioErrosNucleo = _DiarioImportado
    from ultra_core.diario_erros import (  # noqa: F401
        chave_segura,
        diario_compartilhado,
        sanitizar_motivo,
    )

    _NUCLEO_TEM_DIARIO = True
except ImportError:  # ultra-core 0.10.6 publicado: shim local (abaixo)
    _NUCLEO_TEM_DIARIO = False


def pasta_config_tidal() -> Optional[str]:
    """Pasta de config do tidal (onde mora o ``diario_erros.json``)."""
    from tidal_dl.auxiliares.utils import get_config_paths

    return get_config_paths()["config_path"]


_diarios_symlink: dict = {}


def _diario_symlink(destino_real: str) -> Any:
    """Instância única por destino real (trava compartilhada)."""
    diario = _diarios_symlink.get(destino_real)
    if diario is None:
        diario = DiarioErros(caminho=destino_real, env="TIDAL_DL_DIARIO_ERROS_PEDIDO_EXPRESSO")
        _diarios_symlink[destino_real] = diario
        while len(_diarios_symlink) > 8:
            _diarios_symlink.pop(next(iter(_diarios_symlink)))
    return diario


def diario_tidal() -> Any:
    """Diário compartilhado do programa (capa, letras e downloads).

    A variável do programa manda; sem ela, ``ULTRA_DIARIO_ERROS`` do
    núcleo vale igual (desligar/trocar o local p/ todos os programas
    de uma vez). Mesma pasta e mesmo arquivo em qualquer caso.
    """
    env = ENV_DIARIO if ENV_DIARIO in os.environ or ENV_DIARIO_NUCLEO not in os.environ else ENV_DIARIO_NUCLEO
    valor = os.environ.get(env, "").strip()
    if valor and os.path.isdir(valor):
        # Variável apontando p/ pasta existente (devin #191): nunca
        # deixar o diário tratar a pasta como arquivo corrompido.
        logger.warning("Diário de erros ignorado: %s aponta p/ uma pasta", env)
        return diario_sem_pulo()
    if valor and os.path.islink(valor):
        # Symlink do dono preservado nos dois núcleos, instância
        # compartilhada p/ a trava serializar gravações paralelas.
        return _diario_symlink(os.path.realpath(valor))
    if valor and os.path.isfile(valor) and not os.access(valor, os.R_OK):
        # Arquivo ilegível: mutação não apaga histórico não lido.
        logger.warning("Diário de erros ignorado: %s sem leitura", env)
        return diario_sem_pulo()
    if not valor:
        pasta = pasta_config_tidal()
        padrao = os.path.join(pasta, ARQUIVO) if pasta else ""
        if padrao and os.path.islink(padrao):
            return _diario_symlink(os.path.realpath(padrao))
        if padrao and os.path.isfile(padrao) and not os.access(padrao, os.R_OK):
            logger.warning("Diário de erros ignorado: arquivo sem leitura")
            return diario_sem_pulo()
    return diario_compartilhado(pasta_config_tidal, env=env)


def diario_sem_pulo() -> Any:
    """Diário descartável p/ pedido expresso (``--force``): nunca pula.

    Instância nova, só de memória e com variável inexistente: a decisão
    é sempre tentar e nada é gravado -- quem chamou registra o sucesso
    no diário de verdade depois, para limpar a penalidade.
    """
    return DiarioErros(env="TIDAL_DL_DIARIO_ERROS_PEDIDO_EXPRESSO")


# ---------------------------------------------------------------------------
# Shim do núcleo antigo (0.10.6): mesmo contrato, mesmo arquivo.
# Some quando o piso do ultra-core passar da versão com o diário.
# ---------------------------------------------------------------------------

if not _NUCLEO_TEM_DIARIO:
    _DESLIGADO = ("off", "0", "none", "nao", "não", "desligado")
    _BACKOFF_S = (60.0, 300.0, 900.0, 3600.0, 6 * 3600.0)
    _VALIDADE_S = 7 * 86400.0
    _MAX_ENTRADAS = 2000
    _URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
    _SEGREDO_RE = re.compile(
        r"\b(authorization|cookie|token|arl|jwt|password|senha|secret|api[_-]?key|"
        r"access[_-]?token|refresh[_-]?token|bearer)\b\s*[:=]?\s*\S+",
        re.IGNORECASE,
    )
    _JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]{4,}){2}\b")
    _LONGO_RE = re.compile(r"\b[A-Za-z0-9_+/=-]{40,}\b")
    _SLUG_RE = re.compile(r"[^a-z0-9_-]+")

    def sanitizar_motivo(motivo: Any) -> str:
        """Motivo curto e seguro: sem URL nem segredo (igual ao núcleo)."""
        texto = " ".join(str(motivo or "").split())
        texto = _URL_RE.sub("[url]", texto)
        texto = _JWT_RE.sub("[redigido]", texto)
        texto = _SEGREDO_RE.sub(lambda m: f"{m.group(1)}=[redigido]", texto)
        texto = _LONGO_RE.sub("[redigido]", texto)
        return texto[:160].strip()

    def chave_segura(*partes: Any) -> str:
        """Hash estável da identidade; identidade crua nunca vai ao disco."""
        limpas = [str(p).strip().casefold() for p in partes if str(p or "").strip()]
        if not limpas:
            return ""
        return hashlib.sha256("|".join(limpas).encode("utf-8")).hexdigest()[:32]

    def _slug(valor: Any) -> str:
        return _SLUG_RE.sub("-", str(valor or "").strip().lower()).strip("-")[:40]

    def _iso(epoch: float) -> str:
        return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    def _epoch(texto: Any) -> Optional[float]:
        try:
            return datetime.strptime(str(texto), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
        except (TypeError, ValueError):
            return None

    @dataclass(frozen=True)
    class _DecisaoDiarioLocal:
        """Tentativa normal, prazo reduzido ou pulo dentro do backoff."""

        acao: str = "tentar"
        motivo: str = ""
        tipo: str = ""
        vezes: int = 0
        prazo_sugerido_s: Optional[float] = None
        proxima_tentativa_em: Optional[float] = None
        fallback_que_funcionou: str = ""
        entrada: dict = field(default_factory=dict)

        @property
        def pular(self) -> bool:
            return self.acao == "pular"

    class _DiarioErrosLocal:
        """Aprendizado persistente (ou só de sessão) de falhas por fonte.

        Mesmo contrato do núcleo: primeira falha temporária só reduz o
        prazo sugerido; pular exige falha repetida dentro do backoff;
        sucesso limpa; ausência legítima não é registrada; nenhum
        método levanta.
        """

        def __init__(
            self,
            caminho: Optional[str] = None,
            pasta_config: Any = None,
            *,
            env: str = ENV_DIARIO_NUCLEO,
            max_entradas: int = _MAX_ENTRADAS,
            agora: Optional[Callable[[], float]] = None,
        ) -> None:
            self._caminho_param = caminho
            self._pasta_config = pasta_config
            self._env = env
            self._max = max(1, int(max_entradas))
            self._agora = agora or time.time
            self._trava = threading.Lock()
            self._memoria: dict = {"formato": 1, "entradas": {}}

        def _valor_env(self) -> Optional[str]:
            valor = os.environ.get(self._env)
            if valor is None and self._env == ENV_DIARIO:
                # Só a variável do programa cai p/ a do núcleo; env
                # descartável (pedido expresso) fica só de memória.
                valor = os.environ.get(ENV_DIARIO_NUCLEO)
            return valor

        @property
        def desligado(self) -> bool:
            valor = self._valor_env()
            return valor is not None and valor.strip().lower() in _DESLIGADO

        def caminho(self) -> Optional[str]:
            valor = self._valor_env()
            if valor is not None:
                valor = valor.strip()
                if valor.lower() in _DESLIGADO:
                    return None
                if valor:
                    return valor
            if self._caminho_param:
                return self._caminho_param
            try:
                pasta = self._pasta_config() if callable(self._pasta_config) else self._pasta_config
            except Exception as exc:
                logger.debug("Diário de erros sem pasta de config: %s", exc)
                return None
            return os.path.join(pasta, ARQUIVO) if pasta else None

        def _ler(self, arquivo: Optional[str], *, mutacao: bool = False) -> dict:
            if arquivo is None:
                return self._memoria
            # Destino que não é arquivo regular (pasta posta por
            # engano na variável, devin #191) nunca é movido nem
            # apagado: diário é ajuda, não dono do caminho.
            if not os.path.isfile(arquivo):
                return {"formato": 1, "entradas": {}}
            try:
                with open(arquivo, encoding="utf-8") as fh:
                    dados = json.load(fh)
                if isinstance(dados, dict) and isinstance(dados.get("entradas"), dict):
                    return dados
            except FileNotFoundError:
                return {"formato": 1, "entradas": {}}
            except OSError as exc:
                # Erro de E/S não é corrupção: nada é renomeado. Em
                # mutação, propaga p/ desistir sem substituir o
                # histórico que não foi lido (devin #191).
                logger.debug("Diário de erros ilegível (%s): %s", arquivo, exc)
                if mutacao:
                    raise
                return {"formato": 1, "entradas": {}}
            except ValueError as exc:
                logger.debug("Diário de erros corrompido (%s): %s", arquivo, exc)
            if not os.path.islink(arquivo):
                try:
                    os.replace(arquivo, arquivo + ".corrompido")
                except OSError:
                    pass
            return {"formato": 1, "entradas": {}}

        def _gravar(self, arquivo: Optional[str], dados: dict) -> None:
            entradas = dados.get("entradas") or {}
            limite = self._agora() - _VALIDADE_S
            for chave in list(entradas):
                entrada = entradas.get(chave)
                ultima = _epoch(entrada.get("ultima_vez")) if isinstance(entrada, dict) else None
                if ultima is None or ultima < limite:
                    entradas.pop(chave, None)
            excesso = len(entradas) - self._max
            if excesso > 0:
                antigas = sorted(entradas, key=lambda c: str(entradas[c].get("ultima_vez", "")))
                for chave in antigas[:excesso]:
                    entradas.pop(chave, None)
            dados["entradas"] = entradas
            dados["formato"] = 1
            if arquivo is None:
                self._memoria = dados
                return
            if os.path.isdir(arquivo) and not os.path.islink(arquivo):
                raise IsADirectoryError(arquivo)
            # Symlink do dono preservado: grava no destino real.
            destino = os.path.realpath(arquivo) if os.path.islink(arquivo) else arquivo
            pasta = os.path.dirname(destino) or "."
            os.makedirs(pasta, exist_ok=True)
            temporario = destino + f".tmp-{os.getpid()}-{threading.get_ident()}"
            try:
                with open(temporario, "w", encoding="utf-8") as fh:
                    json.dump(dados, fh, ensure_ascii=False, sort_keys=True)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(temporario, destino)
            except BaseException:
                try:
                    os.remove(temporario)
                except OSError:
                    pass
                raise

        @staticmethod
        def _identidade(operacao: Any, fonte: Any, chave: Any) -> Optional[tuple]:
            op, fo = _slug(operacao), _slug(fonte)
            texto = str(chave or "").strip()
            if not op or not fo or not texto:
                return None
            if not re.fullmatch(r"[0-9a-f]{16,64}", texto):
                texto = chave_segura(texto)
            return op, fo, texto

        def decisao(
            self, operacao: str, fonte: str, chave: str, *, min_vezes_pular: int = 2
        ) -> _DecisaoDiarioLocal:
            if self.desligado:
                return _DecisaoDiarioLocal()
            identidade = self._identidade(operacao, fonte, chave)
            if identidade is None:
                return _DecisaoDiarioLocal()
            try:
                with self._trava:
                    dados = self._ler(self.caminho())
                    entrada = (dados.get("entradas") or {}).get("|".join(identidade))
                if not isinstance(entrada, dict):
                    return _DecisaoDiarioLocal()
                agora = self._agora()
                ultima = _epoch(entrada.get("ultima_vez"))
                if ultima is None or agora - ultima > _VALIDADE_S:
                    return _DecisaoDiarioLocal()
                proxima = _epoch(entrada.get("proxima_tentativa"))
                vezes = int(entrada.get("vezes") or 0)

                def montar(acao: str, sugerido: Optional[float] = None) -> _DecisaoDiarioLocal:
                    return _DecisaoDiarioLocal(
                        acao=acao,
                        motivo=str(entrada.get("motivo") or ""),
                        tipo=str(entrada.get("tipo") or ""),
                        vezes=vezes,
                        prazo_sugerido_s=sugerido,
                        proxima_tentativa_em=proxima,
                        fallback_que_funcionou=str(entrada.get("fallback") or ""),
                        entrada=dict(entrada),
                    )

                if proxima is None or agora >= proxima:
                    return montar("tentar")
                if vezes >= max(2, int(min_vezes_pular)):
                    return montar("pular")
                prazo = entrada.get("prazo_s")
                sugerido = max(2.0, float(prazo) / 2) if isinstance(prazo, (int, float)) and prazo else 5.0
                return montar("reduzir_prazo", sugerido)
            except Exception as exc:
                logger.debug("Falha ao consultar o diário de erros: %s", exc)
                return _DecisaoDiarioLocal()

        def ordenar_fontes(self, operacao: str, fontes: Iterable[str], chave: str) -> list:
            lista = list(fontes)
            penalizadas = [f for f in lista if self.decisao(operacao, f, chave).acao != "tentar"]
            return [f for f in lista if f not in penalizadas] + penalizadas

        def registrar_falha(
            self,
            operacao: str,
            fonte: str,
            chave: str,
            *,
            tipo: str = "erro",
            motivo: Any = "",
            prazo_s: Optional[float] = None,
            duracao_s: Optional[float] = None,
            fallback: str = "",
        ) -> bool:
            if self.desligado or _slug(tipo) == "ausencia":
                return False
            identidade = self._identidade(operacao, fonte, chave)
            if identidade is None:
                return False
            try:
                agora = self._agora()
                arquivo = self.caminho()
                with self._trava:
                    dados = copy.deepcopy(self._ler(arquivo, mutacao=True))
                    entradas = dados.setdefault("entradas", {})
                    composta = "|".join(identidade)
                    atual = entradas.get(composta)
                    if not isinstance(atual, dict) or (
                        (_epoch(atual.get("ultima_vez")) or 0) < agora - _VALIDADE_S
                    ):
                        atual = {"primeira_vez": _iso(agora), "vezes": 0}
                    vezes = int(atual.get("vezes") or 0) + 1
                    backoff = _BACKOFF_S[min(vezes, len(_BACKOFF_S)) - 1]
                    atual.update(
                        {
                            "operacao": identidade[0],
                            "fonte": identidade[1],
                            "chave": identidade[2],
                            "vezes": vezes,
                            "tipo": _slug(tipo) or "erro",
                            "motivo": sanitizar_motivo(motivo),
                            "prazo_s": float(prazo_s) if prazo_s else None,
                            "duracao_s": round(float(duracao_s), 3) if duracao_s is not None else None,
                            "ultima_vez": _iso(agora),
                            "proxima_tentativa": _iso(agora + backoff),
                            "validade_ate": _iso(agora + _VALIDADE_S),
                        }
                    )
                    if fallback:
                        atual["fallback"] = _slug(fallback)
                    elif "fallback" not in atual:
                        atual["fallback"] = ""
                    entradas[composta] = atual
                    self._gravar(arquivo, dados)
                return True
            except Exception as exc:
                logger.debug("Falha ao anotar no diário de erros: %s", exc)
                return False

        def registrar_fallback(self, operacao: str, fonte: str, chave: str, fallback: str) -> bool:
            if self.desligado or not _slug(fallback):
                return False
            identidade = self._identidade(operacao, fonte, chave)
            if identidade is None:
                return False
            try:
                arquivo = self.caminho()
                with self._trava:
                    dados = copy.deepcopy(self._ler(arquivo, mutacao=True))
                    entrada = (dados.get("entradas") or {}).get("|".join(identidade))
                    if not isinstance(entrada, dict):
                        return False
                    entrada["fallback"] = _slug(fallback)
                    self._gravar(arquivo, dados)
                return True
            except Exception as exc:
                logger.debug("Falha ao anotar fallback no diário: %s", exc)
                return False

        def registrar_sucesso(self, operacao: str, fonte: str, chave: str) -> bool:
            if self.desligado:
                return False
            identidade = self._identidade(operacao, fonte, chave)
            if identidade is None:
                return False
            try:
                arquivo = self.caminho()
                with self._trava:
                    dados = copy.deepcopy(self._ler(arquivo, mutacao=True))
                    entradas = dados.get("entradas") or {}
                    if entradas.pop("|".join(identidade), None) is None:
                        return False
                    self._gravar(arquivo, dados)
                return True
            except Exception as exc:
                logger.debug("Falha ao limpar o diário de erros: %s", exc)
                return False

        def listar(self) -> list:
            if self.desligado:
                return []
            try:
                with self._trava:
                    dados = self._ler(self.caminho())
                linhas = [
                    dict(entrada)
                    for entrada in (dados.get("entradas") or {}).values()
                    if isinstance(entrada, dict)
                ]
                return sorted(linhas, key=lambda e: str(e.get("ultima_vez", "")), reverse=True)
            except Exception as exc:
                logger.debug("Falha ao listar o diário de erros: %s", exc)
                return []

    _compartilhados: dict = {}
    _trava_compartilhados = threading.Lock()

    # Assinatura idêntica à do núcleo: variantes condicionais com
    # assinatura diferente reprovam no mypy (misc).
    def diario_compartilhado(
        pasta_config: Callable[[], str | None] | str | None = None,
        *,
        env: str = ENV_DIARIO_NUCLEO,
    ) -> _DiarioErrosTipo:
        """Diário do programa (cacheado pela pasta de config/env)."""
        try:
            pasta = pasta_config() if callable(pasta_config) else pasta_config
        except Exception:
            pasta = None
        chave_cache = (env, pasta or "")
        with _trava_compartilhados:
            diario = _compartilhados.get(chave_cache)
            if diario is None:
                diario = _DiarioErrosLocal(pasta_config=pasta, env=env)
                _compartilhados[chave_cache] = diario
                while len(_compartilhados) > 8:
                    _compartilhados.pop(next(iter(_compartilhados)))
            return cast("_DiarioErrosTipo", diario)


# Nome público único: a classe do núcleo, ou a local de mesmo contrato
# quando o núcleo publicado ainda não traz o diário.
if _DecisaoDiarioNucleo is not None and _DiarioErrosNucleo is not None:
    DecisaoDiario: type[_DecisaoDiarioTipo] = _DecisaoDiarioNucleo
    DiarioErros: type[_DiarioErrosTipo] = _DiarioErrosNucleo
else:
    DecisaoDiario = cast("type[_DecisaoDiarioTipo]", _DecisaoDiarioLocal)
    DiarioErros = cast("type[_DiarioErrosTipo]", _DiarioErrosLocal)

__all__ = [
    "ARQUIVO",
    "ENV_DIARIO",
    "ENV_DIARIO_NUCLEO",
    "DecisaoDiario",
    "DiarioErros",
    "chave_segura",
    "diario_compartilhado",
    "diario_sem_pulo",
    "diario_tidal",
    "pasta_config_tidal",
    "sanitizar_motivo",
]
