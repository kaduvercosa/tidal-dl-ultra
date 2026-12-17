"""Shim: links Apple Music (implementação em ``ultra_core.apple.links``).

Mesmo registro/formato do qobuz-dl-ultra (lote 5); consultas injetam o
vocabulário do Tidal. Atribuições propagam p/ o núcleo (mocks).
"""

from __future__ import annotations

import sys as _sys
import types as _types
from typing import Any

from ultra_core.apple import links as _nucleo
from ultra_core.apple.links import (
    _ALBUNS as _ALBUNS,
)
from ultra_core.apple.links import (
    _DESTINO as _DESTINO,
)
from ultra_core.apple.links import (
    _HOST_FINAL as _HOST_FINAL,
)
from ultra_core.apple.links import (
    _HOSTS as _HOSTS,
)
from ultra_core.apple.links import (
    _LOCK as _LOCK,
)
from ultra_core.apple.links import (
    _MAX_ALBUNS as _MAX_ALBUNS,
)
from ultra_core.apple.links import (
    PREFIXO_ALBUM as PREFIXO_ALBUM,
)
from ultra_core.apple.links import (
    PREFIXO_FAIXA as PREFIXO_FAIXA,
)
from ultra_core.apple.links import (
    PREFIXOS as PREFIXOS,
)
from ultra_core.apple.links import (
    Iterable as Iterable,
)
from ultra_core.apple.links import (
    Optional as Optional,
)
from ultra_core.apple.links import (
    OrderedDict as OrderedDict,
)
from ultra_core.apple.links import (
    VocabularioApple as VocabularioApple,
)

# Reexports explícitos (mypy enxerga; o globals() abaixo cobre o resto).
from ultra_core.apple.links import (
    contextvars as contextvars,
)
from ultra_core.apple.links import (
    de_resultado as de_resultado,
)
from ultra_core.apple.links import (
    destino_atual as destino_atual,
)
from ultra_core.apple.links import (
    extrair_linhas as extrair_linhas,
)
from ultra_core.apple.links import (
    faixas_de_lookup as faixas_de_lookup,
)
from ultra_core.apple.links import (
    finalizar_captura as finalizar_captura,
)
from ultra_core.apple.links import (
    guardar as guardar,
)
from ultra_core.apple.links import (
    iniciar_captura as iniciar_captura,
)
from ultra_core.apple.links import (
    limpar_registro as limpar_registro,
)
from ultra_core.apple.links import (
    limpar_url as limpar_url,
)
from ultra_core.apple.links import (
    mesclar as mesclar,
)
from ultra_core.apple.links import (
    montar_linhas as montar_linhas,
)
from ultra_core.apple.links import (
    pais_da_url as pais_da_url,
)
from ultra_core.apple.links import (
    parse_qsl as parse_qsl,
)
from ultra_core.apple.links import (
    sem_faixa as sem_faixa,
)
from ultra_core.apple.links import (
    threading as threading,
)
from ultra_core.apple.links import (
    urlencode as urlencode,
)
from ultra_core.apple.links import (
    urlsplit as urlsplit,
)
from ultra_core.apple.links import (
    urlunsplit as urlunsplit,
)
from ultra_core.apple.links import (
    vocabulario_de as vocabulario_de,
)

from tidal_dl.apple_vocabulario import VOCABULARIO_TIDAL

globals().update({nome: valor for nome, valor in vars(_nucleo).items() if not nome.startswith("__")})


def achar_faixa(faixas: Any, item: Any) -> Any:
    return _nucleo.achar_faixa(faixas, item, VOCABULARIO_TIDAL)


def obter(album_id: Any, item: Any) -> Any:
    return _nucleo.obter(album_id, item, VOCABULARIO_TIDAL)


def linhas_para(album_id: Any, item: Any, comentario_atual: Any = None) -> Any:
    return _nucleo.linhas_para(album_id, item, comentario_atual, VOCABULARIO_TIDAL)


# Wrappers deste shim: atribuição neles NÃO propaga p/ o núcleo
# (senão o núcleo passaria a chamar o wrapper: recursão).
_WRAPPERS = {"linhas_para", "achar_faixa", "obter"}


class _ModuloShim(_types.ModuleType):
    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in _WRAPPERS and hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim
