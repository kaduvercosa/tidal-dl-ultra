"""Shim: diário de erros da capa Apple (``ultra_core.apple.memoria``).

``apple_cover_erros.json`` na pasta de config; ``TIDAL_DL_APPLE_COVER_ERROS``
``=off`` desliga ou aponta outro arquivo. Atribuições propagam p/ o núcleo.
"""

from __future__ import annotations

import sys as _sys
import types as _types
from typing import Any, Optional

from ultra_core.apple import memoria as _nucleo

from tidal_dl.apple_vocabulario import VOCABULARIO_TIDAL

# Reexports explícitos (mypy enxerga; o globals() abaixo cobre o resto).
from ultra_core.apple.memoria import (
    hashlib as hashlib,
    json as json,
    logging as logging,
    os as os,
    threading as threading,
    datetime as datetime,
    timedelta as timedelta,
    timezone as timezone,
    _ac as _ac,
    VocabularioApple as VocabularioApple,
    vocabulario_de as vocabulario_de,
    atomic_write_json as atomic_write_json,
    logger as logger,
    ARQUIVO as ARQUIVO,
    VALIDADE_DIAS as VALIDADE_DIAS,
    MAX_ENTRADAS as MAX_ENTRADAS,
    FORMATO as FORMATO,
    _trava as _trava,
    chave as chave,
    id_candidato as id_candidato,
    _agora as _agora,
    _ler as _ler,
    _vale as _vale,
    _aparar as _aparar,
)

globals().update(
    {nome: valor for nome, valor in vars(_nucleo).items() if not nome.startswith("__")}
)

ENV_ARQUIVO = VOCABULARIO_TIDAL.env_erros


def caminho() -> Optional[str]:
    return _nucleo.caminho(VOCABULARIO_TIDAL)


def erros_do_pedido(chave_pedido: str) -> dict:
    return _nucleo.erros_do_pedido(chave_pedido, VOCABULARIO_TIDAL)


def anotar(entradas: list) -> int:
    return _nucleo.anotar(entradas, VOCABULARIO_TIDAL)


def listar() -> list:
    return _nucleo.listar(VOCABULARIO_TIDAL)


# Wrappers deste shim: atribuição neles NÃO propaga p/ o núcleo
# (senão o núcleo passaria a chamar o wrapper: recursão).
_WRAPPERS = {'caminho', 'erros_do_pedido', 'anotar', 'listar'}


class _ModuloShim(_types.ModuleType):
    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in _WRAPPERS and hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim
