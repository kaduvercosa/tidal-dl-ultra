"""Shim: prova de identidade (implementação em ``ultra_core.apple.certeza``).

Variável ``TIDAL_DL_APPLE_COVER_MATCH`` (``normal`` volta ao comportamento
só por texto), mesmo padrão do qobuz. Atribuições propagam p/ o núcleo.
"""

from __future__ import annotations

import sys as _sys
import types as _types
from typing import Any, Optional

from ultra_core.apple import certeza as _nucleo

from tidal_dl.apple_vocabulario import VOCABULARIO_TIDAL

# Reexports explícitos (mypy enxerga; o globals() abaixo cobre o resto).
from ultra_core.apple.certeza import (
    asyncio as asyncio,
    difflib as difflib,
    io as io,
    logging as logging,
    os as os,
    re as re,
    _ac as _ac,
    VocabularioApple as VocabularioApple,
    vocabulario_de as vocabulario_de,
    logger as logger,
    MODO_ESTRITO as MODO_ESTRITO,
    MODO_NORMAL as MODO_NORMAL,
    REGRA_VERSAO as REGRA_VERSAO,
    DURACAO_TOLERANCIA_S as DURACAO_TOLERANCIA_S,
    IMAGEM_DISTANCIA_HASH_MAX as IMAGEM_DISTANCIA_HASH_MAX,
    IMAGEM_DIFERENCA_COR_MAX as IMAGEM_DIFERENCA_COR_MAX,
    _IMAGEM_BYTES_MAX as _IMAGEM_BYTES_MAX,
    _IMAGEM_LADO as _IMAGEM_LADO,
    _TITULO_RESIDUO_IGNORADO as _TITULO_RESIDUO_IGNORADO,
    _CANONICOS as _CANONICOS,
    _FINAL_COM_TRACO as _FINAL_COM_TRACO,
    _TRACO_QUE_NAO_E_VERSAO as _TRACO_QUE_NAO_E_VERSAO,
    _traco_final_vira_parenteses as _traco_final_vira_parenteses,
    numeros_do_titulo as numeros_do_titulo,
    residuo_do_titulo as residuo_do_titulo,
    veto_titulo as veto_titulo,
    _ARTISTA_SIMILARIDADE_MIN as _ARTISTA_SIMILARIDADE_MIN,
    artistas_do_texto as artistas_do_texto,
    _mesmo_artista as _mesmo_artista,
    _numero as _numero,
    duracao_confere as duracao_confere,
    contagem_confere as contagem_confere,
    posicao_confere as posicao_confere,
    _cache_assinaturas as _cache_assinaturas,
    _CACHE_MAX as _CACHE_MAX,
    _pillow as _pillow,
    _pixels as _pixels,
    assinatura_imagem as assinatura_imagem,
    mesma_arte as mesma_arte,
    url_pequena_referencia as url_pequena_referencia,
    url_pequena_qobuz as url_pequena_qobuz,
    url_pequena_apple as url_pequena_apple,
    _baixar as _baixar,
    _assinatura_de as _assinatura_de,
    comparar_imagens as comparar_imagens,
)

globals().update(
    {nome: valor for nome, valor in vars(_nucleo).items() if not nome.startswith("__")}
)

ENV_MODO = VOCABULARIO_TIDAL.env_modo


def modo() -> str:
    return _nucleo.modo(VOCABULARIO_TIDAL)


def estrito_ativo(prova_identidade: Optional[bool] = None) -> bool:
    return _nucleo.estrito_ativo(prova_identidade, VOCABULARIO_TIDAL)


def veto_artista(pedido: str, candidato: str) -> Optional[str]:
    return _nucleo.veto_artista(pedido, candidato, VOCABULARIO_TIDAL)


# Wrappers deste shim: atribuição neles NÃO propaga p/ o núcleo
# (senão o núcleo passaria a chamar o wrapper: recursão).
_WRAPPERS = {'veto_artista', 'modo', 'estrito_ativo'}


class _ModuloShim(_types.ModuleType):
    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in _WRAPPERS and hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim
