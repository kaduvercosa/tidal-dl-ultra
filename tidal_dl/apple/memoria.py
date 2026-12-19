"""Shim: diário de erros da capa Apple (``ultra_core.apple.memoria``).

``apple_cover_erros.json`` na pasta de config; ``TIDAL_DL_APPLE_COVER_ERROS``
``=off`` desliga ou aponta outro arquivo. Atribuições propagam p/ o núcleo.
"""

from __future__ import annotations

import sys as _sys
import types as _types
from typing import Any, Optional

from ultra_core.apple import memoria as _nucleo
from ultra_core.apple.memoria import (
    ARQUIVO as ARQUIVO,
)
from ultra_core.apple.memoria import (
    FORMATO as FORMATO,
)
from ultra_core.apple.memoria import (
    MAX_ENTRADAS as MAX_ENTRADAS,
)
from ultra_core.apple.memoria import (
    VALIDADE_DIAS as VALIDADE_DIAS,
)
from ultra_core.apple.memoria import (
    VocabularioApple as VocabularioApple,
)
from ultra_core.apple.memoria import (
    _ac as _ac,
)
from ultra_core.apple.memoria import (
    _agora as _agora,
)
from ultra_core.apple.memoria import (
    _aparar as _aparar,
)
from ultra_core.apple.memoria import (
    _ler as _ler,
)
from ultra_core.apple.memoria import (
    _trava as _trava,
)
from ultra_core.apple.memoria import (
    _vale as _vale,
)
from ultra_core.apple.memoria import (
    atomic_write_json as atomic_write_json,
)
from ultra_core.apple.memoria import (
    chave as chave,
)
from ultra_core.apple.memoria import (
    datetime as datetime,
)

# Reexports explícitos (mypy enxerga; o globals() abaixo cobre o resto).
from ultra_core.apple.memoria import (
    hashlib as hashlib,
)
from ultra_core.apple.memoria import (
    id_candidato as id_candidato,
)
from ultra_core.apple.memoria import (
    json as json,
)
from ultra_core.apple.memoria import (
    logger as logger,
)
from ultra_core.apple.memoria import (
    logging as logging,
)
from ultra_core.apple.memoria import (
    os as os,
)
from ultra_core.apple.memoria import (
    threading as threading,
)
from ultra_core.apple.memoria import (
    timedelta as timedelta,
)
from ultra_core.apple.memoria import (
    timezone as timezone,
)
from ultra_core.apple.memoria import (
    vocabulario_de as vocabulario_de,
)

from tidal_dl.apple.vocabulario import VOCABULARIO_TIDAL

globals().update({nome: valor for nome, valor in vars(_nucleo).items() if not nome.startswith("__")})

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
_WRAPPERS = {"caminho", "erros_do_pedido", "anotar", "listar"}


class _ModuloShim(_types.ModuleType):
    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in _WRAPPERS and hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim
