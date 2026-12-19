"""Shim: prova de identidade (implementação em ``ultra_core.apple.certeza``).

Variável ``TIDAL_DL_APPLE_COVER_MATCH`` (``normal`` volta ao comportamento
só por texto), mesmo padrão do qobuz. Atribuições propagam p/ o núcleo.
"""

from __future__ import annotations

import sys as _sys
import types as _types
from typing import Any, Optional

from ultra_core.apple import certeza as _nucleo
from ultra_core.apple.certeza import (
    _ARTISTA_SIMILARIDADE_MIN as _ARTISTA_SIMILARIDADE_MIN,
)
from ultra_core.apple.certeza import (
    _CACHE_MAX as _CACHE_MAX,
)
from ultra_core.apple.certeza import (
    _CANONICOS as _CANONICOS,
)
from ultra_core.apple.certeza import (
    _FINAL_COM_TRACO as _FINAL_COM_TRACO,
)
from ultra_core.apple.certeza import (
    _IMAGEM_BYTES_MAX as _IMAGEM_BYTES_MAX,
)
from ultra_core.apple.certeza import (
    _IMAGEM_LADO as _IMAGEM_LADO,
)
from ultra_core.apple.certeza import (
    _TITULO_RESIDUO_IGNORADO as _TITULO_RESIDUO_IGNORADO,
)
from ultra_core.apple.certeza import (
    _TRACO_QUE_NAO_E_VERSAO as _TRACO_QUE_NAO_E_VERSAO,
)
from ultra_core.apple.certeza import (
    DURACAO_TOLERANCIA_S as DURACAO_TOLERANCIA_S,
)
from ultra_core.apple.certeza import (
    IMAGEM_DIFERENCA_COR_MAX as IMAGEM_DIFERENCA_COR_MAX,
)
from ultra_core.apple.certeza import (
    IMAGEM_DISTANCIA_HASH_MAX as IMAGEM_DISTANCIA_HASH_MAX,
)
from ultra_core.apple.certeza import (
    MODO_ESTRITO as MODO_ESTRITO,
)
from ultra_core.apple.certeza import (
    MODO_NORMAL as MODO_NORMAL,
)
from ultra_core.apple.certeza import (
    REGRA_VERSAO as REGRA_VERSAO,
)
from ultra_core.apple.certeza import (
    VocabularioApple as VocabularioApple,
)
from ultra_core.apple.certeza import (
    _ac as _ac,
)
from ultra_core.apple.certeza import (
    _assinatura_de as _assinatura_de,
)
from ultra_core.apple.certeza import (
    _baixar as _baixar,
)
from ultra_core.apple.certeza import (
    _cache_assinaturas as _cache_assinaturas,
)
from ultra_core.apple.certeza import (
    _mesmo_artista as _mesmo_artista,
)
from ultra_core.apple.certeza import (
    _numero as _numero,
)
from ultra_core.apple.certeza import (
    _pillow as _pillow,
)
from ultra_core.apple.certeza import (
    _pixels as _pixels,
)
from ultra_core.apple.certeza import (
    _traco_final_vira_parenteses as _traco_final_vira_parenteses,
)
from ultra_core.apple.certeza import (
    artistas_do_texto as artistas_do_texto,
)
from ultra_core.apple.certeza import (
    assinatura_imagem as assinatura_imagem,
)

# Reexports explícitos (mypy enxerga; o globals() abaixo cobre o resto).
from ultra_core.apple.certeza import (
    asyncio as asyncio,
)
from ultra_core.apple.certeza import (
    comparar_imagens as comparar_imagens,
)
from ultra_core.apple.certeza import (
    contagem_confere as contagem_confere,
)
from ultra_core.apple.certeza import (
    difflib as difflib,
)
from ultra_core.apple.certeza import (
    duracao_confere as duracao_confere,
)
from ultra_core.apple.certeza import (
    io as io,
)
from ultra_core.apple.certeza import (
    logger as logger,
)
from ultra_core.apple.certeza import (
    logging as logging,
)
from ultra_core.apple.certeza import (
    mesma_arte as mesma_arte,
)
from ultra_core.apple.certeza import (
    numeros_do_titulo as numeros_do_titulo,
)
from ultra_core.apple.certeza import (
    os as os,
)
from ultra_core.apple.certeza import (
    posicao_confere as posicao_confere,
)
from ultra_core.apple.certeza import (
    re as re,
)
from ultra_core.apple.certeza import (
    residuo_do_titulo as residuo_do_titulo,
)
from ultra_core.apple.certeza import (
    url_pequena_apple as url_pequena_apple,
)
from ultra_core.apple.certeza import (
    url_pequena_qobuz as url_pequena_qobuz,
)
from ultra_core.apple.certeza import (
    url_pequena_referencia as url_pequena_referencia,
)
from ultra_core.apple.certeza import (
    veto_titulo as veto_titulo,
)
from ultra_core.apple.certeza import (
    vocabulario_de as vocabulario_de,
)

from tidal_dl.apple.vocabulario import VOCABULARIO_TIDAL

globals().update({nome: valor for nome, valor in vars(_nucleo).items() if not nome.startswith("__")})

ENV_MODO = VOCABULARIO_TIDAL.env_modo


def modo() -> str:
    return _nucleo.modo(VOCABULARIO_TIDAL)


def estrito_ativo(prova_identidade: Optional[bool] = None) -> bool:
    return _nucleo.estrito_ativo(prova_identidade, VOCABULARIO_TIDAL)


def veto_artista(pedido: str, candidato: str) -> Optional[str]:
    return _nucleo.veto_artista(pedido, candidato, VOCABULARIO_TIDAL)


# Wrappers deste shim: atribuição neles NÃO propaga p/ o núcleo
# (senão o núcleo passaria a chamar o wrapper: recursão).
_WRAPPERS = {"veto_artista", "modo", "estrito_ativo"}


class _ModuloShim(_types.ModuleType):
    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in _WRAPPERS and hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim
