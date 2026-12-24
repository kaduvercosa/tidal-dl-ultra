# ==============================================================================
# MÓDULO: rede.py (TIDAL-DL-ULTRA)
# DESCRIÇÃO: Limite de banda global (`--limit-rate 2M`, `limit_rate` no
#            config.ini, variável TIDAL_DL_LIMIT_RATE): um balde único para
#            TODOS os downloads em paralelo (o limite é do programa, não de
#            cada faixa). Os laços de download chamam
#            `await consumir(len(chunk))` depois de cada pedaço.
#            Mesmo desenho do `rede.py` do qobuz-dl-ultra (lá ele também
#            cuida do proxy; aqui o proxy já mora em `net.proxy_efetivo`).
#
# DECISÕES:
#   - Só biblioteca padrão (vale no a-Shell). Sem estado fora deste módulo.
#   - `limit_rate` segue o `curl --limit-rate`: número sozinho = bytes por
#     segundo; sufixos k/m/g = 1024 (aceita "KB", "MiB" e "/s"). 0 ou vazio
#     desliga. Mínimo 1 KiB/s (abaixo disso o download pareceria travado).
#   - Precedência: flag > TIDAL_DL_LIMIT_RATE > config.ini. Valor inválido
#     é erro claro na validação das settings, nunca silêncio.
# ==============================================================================
from __future__ import annotations

import asyncio
import os
import re
import threading
import time
from typing import Any, Optional

ENV_LIMITE = "TIDAL_DL_LIMIT_RATE"
TAXA_MINIMA = 1024  # bytes por segundo

_UNIDADES = {
    "": 1,
    "b": 1,
    "k": 1024,
    "kb": 1024,
    "kib": 1024,
    "m": 1024**2,
    "mb": 1024**2,
    "mib": 1024**2,
    "g": 1024**3,
    "gb": 1024**3,
    "gib": 1024**3,
}
_TAXA = re.compile(r"^\s*(?P<n>\d+(?:[.,]\d+)?)\s*(?P<u>[a-z]*)\s*(?:/\s*s)?\s*$", re.IGNORECASE)


class RedeErro(ValueError):
    """Valor inválido em --limit-rate (a mensagem já é para a pessoa)."""


def interpretar_taxa(texto: Any) -> Optional[int]:
    """Texto como ``2M``, ``500k``, ``1.5 MiB/s`` -> bytes por segundo.

    ``None``, vazio, ``0``, ``off``, ``no`` e ``sem`` desligam o limite
    (None). Levanta ``RedeErro`` para formato desconhecido ou taxa
    abaixo de 1 KiB/s.
    """
    if texto is None:
        return None
    bruto = str(texto).strip()
    if bruto.lower() in ("", "0", "off", "no", "none", "sem", "false"):
        return None
    achou = _TAXA.match(bruto)
    unidade = achou.group("u").lower() if achou else None
    if achou is None or unidade not in _UNIDADES:
        raise RedeErro(
            f"limite de banda inválido: {bruto!r}. Exemplos: 500k, 2M, 1.5MiB/s "
            "(número sozinho = bytes por segundo; 0 desliga)."
        )
    valor = float(achou.group("n").replace(",", ".")) * _UNIDADES[unidade]
    taxa = int(valor)
    if taxa <= 0:
        return None
    if taxa < TAXA_MINIMA:
        raise RedeErro(f"limite de banda muito baixo: {bruto!r} (mínimo 1k, ou 1 KiB/s).")
    return taxa


class LimitadorBanda:
    """Balde simples: cada pedaço reserva o seu tempo na fila de bytes.

    Cada chamada de :meth:`reservar` empurra "o próximo instante livre"
    para frente em ``n / taxa`` segundos e devolve quanto tempo falta
    até lá. Várias tarefas simultâneas ficam em fila e a soma nunca
    passa da taxa. Não deixa acumular crédito (uma pausa longa não vira
    rajada), exceto o primeiro pedaço, que sai sem espera.
    """

    def __init__(self, bytes_por_s: int, relogio: Any = time.monotonic) -> None:
        if bytes_por_s <= 0:
            raise ValueError("a taxa precisa ser positiva")
        self.taxa = int(bytes_por_s)
        self._relogio = relogio
        self._livre_em = 0.0
        self._trava = threading.Lock()

    def reservar(self, n: int) -> float:
        """Reserva ``n`` bytes e devolve os segundos a esperar."""
        if n <= 0:
            return 0.0
        with self._trava:
            agora = self._relogio()
            inicio = max(self._livre_em, agora)
            self._livre_em = inicio + n / self.taxa
            return max(0.0, inicio - agora)


_limitador: Optional[LimitadorBanda] = None


def definir_limite(bytes_por_s: Optional[int]) -> None:
    """Liga (ou, com None, desliga) o limite global de banda."""
    global _limitador
    _limitador = LimitadorBanda(bytes_por_s) if bytes_por_s else None


def limite_atual() -> Optional[int]:
    """Bytes por segundo em vigor, ou None."""
    return _limitador.taxa if _limitador else None


async def consumir(n: int) -> None:
    """Espera o necessário para respeitar o limite; sem limite, volta já."""
    limitador = _limitador
    if limitador is None:
        return
    espera = limitador.reservar(n)
    if espera >= 4.0:
        # Pausa conhecida longa do limite de banda: avisa de imediato
        # (terminal e banner do Atalho; DEMORA=off cala os dois).
        from tidal_dl.auxiliares import events as _events
        from tidal_dl.auxiliares.demora import vigia_padrao, vigiar_async

        _events.espera_demora(motivo="banda", espera_s=espera)

        async with vigiar_async(
            "aguardando o limite de banda", motivo="pausa", espera_conhecida=espera
        ) as espera_demora:
            await vigia_padrao().dormir_async(espera, espera_demora)
    elif espera > 0.002:
        await asyncio.sleep(espera)


def configurar_limite(valor: Any = None, ambiente: Optional[dict] = None) -> Optional[int]:
    """Aplica o limite: flag/config (``valor``) > TIDAL_DL_LIMIT_RATE.

    Quem chama já resolveu flag > config nas settings; aqui o ambiente
    só entra quando nenhum dos dois trouxe valor. Levanta ``RedeErro``
    com mensagem pronta se o valor for inválido.
    """
    env = os.environ if ambiente is None else ambiente
    bruto = valor if valor not in (None, "") else env.get(ENV_LIMITE)
    taxa = interpretar_taxa(bruto)
    definir_limite(taxa)
    return taxa
