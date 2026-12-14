"""Shim: links Apple Music (implementação em ``ultra_core.apple.links``).

Mesmo registro/formato do qobuz-dl-ultra (lote 5); consultas injetam o
vocabulário do Tidal. Atribuições propagam p/ o núcleo (mocks).
"""

from __future__ import annotations

import sys as _sys
import types as _types
from typing import Any

from ultra_core.apple import links as _nucleo

from tidal_dl.apple_vocabulario import VOCABULARIO_TIDAL

# Reexports explícitos (mypy enxerga; o globals() abaixo cobre o resto).
from ultra_core.apple.links import (
    contextvars as contextvars,
    threading as threading,
    OrderedDict as OrderedDict,
    Iterable as Iterable,
    Optional as Optional,
    parse_qsl as parse_qsl,
    urlencode as urlencode,
    urlsplit as urlsplit,
    urlunsplit as urlunsplit,
    VocabularioApple as VocabularioApple,
    vocabulario_de as vocabulario_de,
    PREFIXO_FAIXA as PREFIXO_FAIXA,
    PREFIXO_ALBUM as PREFIXO_ALBUM,
    PREFIXOS as PREFIXOS,
    _HOSTS as _HOSTS,
    _HOST_FINAL as _HOST_FINAL,
    _MAX_ALBUNS as _MAX_ALBUNS,
    limpar_url as limpar_url,
    sem_faixa as sem_faixa,
    pais_da_url as pais_da_url,
    de_resultado as de_resultado,
    faixas_de_lookup as faixas_de_lookup,
    _DESTINO as _DESTINO,
    _LOCK as _LOCK,
    _ALBUNS as _ALBUNS,
    destino_atual as destino_atual,
    iniciar_captura as iniciar_captura,
    finalizar_captura as finalizar_captura,
    guardar as guardar,
    limpar_registro as limpar_registro,
    montar_linhas as montar_linhas,
    extrair_linhas as extrair_linhas,
    mesclar as mesclar,
)

globals().update(
    {nome: valor for nome, valor in vars(_nucleo).items() if not nome.startswith("__")}
)


def achar_faixa(faixas: Any, item: Any) -> Any:
    return _nucleo.achar_faixa(faixas, item, VOCABULARIO_TIDAL)


def obter(album_id: Any, item: Any) -> Any:
    return _nucleo.obter(album_id, item, VOCABULARIO_TIDAL)


def linhas_para(album_id: Any, item: Any, comentario_atual: Any = None) -> Any:
    return _nucleo.linhas_para(album_id, item, comentario_atual, VOCABULARIO_TIDAL)


# Wrappers deste shim: atribuição neles NÃO propaga p/ o núcleo
# (senão o núcleo passaria a chamar o wrapper: recursão).
_WRAPPERS = {'linhas_para', 'achar_faixa', 'obter'}


class _ModuloShim(_types.ModuleType):
    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in _WRAPPERS and hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim
