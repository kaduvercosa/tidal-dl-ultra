"""IDs do MusicBrainz (implementação em ``ultra_core.musicbrainz``).

Lote 4 da paridade com o qobuz-dl-ultra: mesma correspondência estrita
(título, versão, álbum e artista conferindo), opt-in por
``--musicbrainz``/``musicbrainz = true``. Aqui entram o User-Agent e --
quando o downloader passa a sessão -- o cliente HTTP do programa
(proxy/rate-limit de sempre). Cache/semáforo são os do núcleo.
"""

from __future__ import annotations

import sys as _sys
import types as _types
from typing import Any

from ultra_core import musicbrainz as _nucleo
from ultra_core.musicbrainz import (
    _MB_BASE as _MB_BASE,
)
from ultra_core.musicbrainz import (
    _MB_CACHE as _MB_CACHE,
)
from ultra_core.musicbrainz import (
    _MB_MATCH_CACHE as _MB_MATCH_CACHE,
)
from ultra_core.musicbrainz import (
    _MB_SEM as _MB_SEM,
)
from ultra_core.musicbrainz import (
    _SEPARADOR_ARTISTAS as _SEPARADOR_ARTISTAS,
)
from ultra_core.musicbrainz import (
    _artista_confere as _artista_confere,
)
from ultra_core.musicbrainz import (
    _barcode as _barcode,
)
from ultra_core.musicbrainz import (
    _com_versao as _com_versao,
)
from ultra_core.musicbrainz import (
    _conjunto_artistas as _conjunto_artistas,
)
from ultra_core.musicbrainz import (
    _creditos_mb as _creditos_mb,
)
from ultra_core.musicbrainz import (
    _duracao_confere as _duracao_confere,
)
from ultra_core.musicbrainz import (
    _get_sem as _get_sem,
)
from ultra_core.musicbrainz import (
    _headers as _headers,
)
from ultra_core.musicbrainz import (
    _norm as _norm,
)
from ultra_core.musicbrainz import (
    _titulo_confere as _titulo_confere,
)
from ultra_core.musicbrainz import (
    _versao_nucleo as _versao_nucleo,
)

# Reexports explícitos (mypy enxerga; o globals() abaixo cobre o resto).
from ultra_core.musicbrainz import (
    asyncio as asyncio,
)
from ultra_core.musicbrainz import (
    escolher_correspondencia as escolher_correspondencia,
)
from ultra_core.musicbrainz import (
    httpx as httpx,
)
from ultra_core.musicbrainz import (
    logger as logger,
)
from ultra_core.musicbrainz import (
    logging as logging,
)
from ultra_core.musicbrainz import (
    make_client as make_client,
)
from ultra_core.musicbrainz import (
    re as re,
)
from ultra_core.musicbrainz import (
    request_async as request_async,
)
from ultra_core.musicbrainz import (
    unicodedata as unicodedata,
)

from tidal_dl import __version__

globals().update({nome: valor for nome, valor in vars(_nucleo).items() if not nome.startswith("__")})

_USER_AGENT = f"tidal-dl-ultra/{__version__} (https://github.com/kaduvercosa/tidal-dl-ultra)"
_MB_HEADERS = _nucleo._headers(_USER_AGENT)


async def lookup_by_isrc(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("user_agent", _USER_AGENT)
    return await _nucleo.lookup_by_isrc(*args, **kwargs)


async def lookup_matching(*args: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("user_agent", _USER_AGENT)
    return await _nucleo.lookup_matching(*args, **kwargs)


# Wrappers deste shim: atribuição neles NÃO propaga p/ o núcleo
# (senão o núcleo passaria a chamar o wrapper: recursão).
_WRAPPERS = {"lookup_matching", "lookup_by_isrc"}


class _ModuloShim(_types.ModuleType):
    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in _WRAPPERS and hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim
