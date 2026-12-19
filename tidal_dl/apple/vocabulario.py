"""Vocabulário do Tidal p/ a capa Apple compartilhada (ultra-core).

A busca/prova de identidade/links vivem em ``ultra_core.apple`` (lote 5
da paridade com o qobuz-dl-ultra); aqui fica só o que é deste programa:
nome nas mensagens de recusa, variáveis de ambiente no mesmo padrão do
qobuz (``TIDAL_DL_APPLE_COVER_*``) e a pasta de config onde o diário de
erros mora.
"""

from __future__ import annotations

from typing import Optional

from ultra_core.apple import VocabularioApple


def _pasta_config() -> Optional[str]:
    from tidal_dl.auxiliares.utils import get_config_paths

    return get_config_paths()["config_path"]


VOCABULARIO_TIDAL = VocabularioApple(
    nome_servico="Tidal",
    artigo="do",
    artigo_definido="o",
    preposicao="no",
    env_modo="TIDAL_DL_APPLE_COVER_MATCH",
    env_erros="TIDAL_DL_APPLE_COVER_ERROS",
    pasta_config=_pasta_config,
)
