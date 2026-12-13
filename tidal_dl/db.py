"""Banco de dedup dos downloads (``tidal_dl.db``) — shim do ultra-core.

A implementação vive em ``ultra_core.biblioteca.dedup`` (schema único com
PK ``(id, media_type, quality)``, o mesmo do qobuz-dl-ultra; o banco antigo
do tidal, PK ``(id, media_type)``, migra sem perda na primeira abertura,
com cópia ``.bak`` ao lado). Só ``sqlite3`` da biblioteca padrão (sem
aiosqlite: uma dependência a menos no a-Shell).

Semântica mantida: um álbum baixado em qualidade menor não é rebaixado nem
re-baixado, mas pedir qualidade MAIOR ignora o registro
(``is_downloaded(..., quality=N)`` só conta quando a qualidade salva >= N);
registro cujo caminho sumiu do disco é descartado sozinho.
"""

from __future__ import annotations

import os
from typing import Any, Optional

from ultra_core.biblioteca import dedup as _dedup
from ultra_core.biblioteca.dedup import (
    DEDUP_SCHEMA_VERSION,
    get_stats,
    handle_download_id,
)

from tidal_dl.vocabulario import VOCABULARIO_BIBLIOTECA


def init_db(path: str | os.PathLike) -> str:
    """Cria/migra o banco de dedup com o vocabulário do Tidal."""
    return _dedup.init_db(path, VOCABULARIO_BIBLIOTECA)


# Nome que o qobuz-dl-ultra usa para a mesma operação.
create_db = init_db


def _garantir_schema(path: str) -> None:
    """Migra/cria a tabela ``downloads`` se o arquivo já existe.

    O histórico (``track_history``) mora no mesmo arquivo e pode criá-lo
    antes de qualquer registro de dedup; sem isto, ler o banco recém-criado
    pelo histórico quebraria com "no such table: downloads".
    """
    if os.path.isfile(path):
        init_db(path)


def get_record(path: str, item_id: Any, media_type: Optional[str] = None,
               quality: Optional[int] = None) -> Optional[dict]:
    _garantir_schema(path)
    return _dedup.get_record(path, item_id, media_type, quality)


def is_downloaded(path: str, item_id: Any, media_type: str = "album",
                  quality: int = 0) -> Optional[str]:
    _garantir_schema(path)
    return _dedup.is_downloaded(path, item_id, media_type, quality)


def remove_record(path: str, item_id: Any, media_type: Optional[str] = None,
                  quality: Optional[int] = None) -> int:
    _garantir_schema(path)
    return _dedup.remove_record(path, item_id, media_type, quality)


def purge(path: str) -> int:
    _garantir_schema(path)
    return _dedup.purge(path)


async def a_is_downloaded(path: str, item_id: Any, media_type: str = "album",
                          quality: int = 0) -> Optional[str]:
    import asyncio

    return await asyncio.to_thread(is_downloaded, path, item_id, media_type, quality)


def mark_downloaded(
    path: str,
    item_id: Any,
    media_type: str = "album",
    *,
    quality: int = 0,
    saved_path: Optional[str] = None,
    file_format: Optional[str] = None,
    bit_depth: Optional[Any] = None,
    sampling_rate: Optional[Any] = None,
    artist: Optional[str] = None,
    album: Optional[str] = None,
    title: Optional[str] = None,
    release_date: Optional[str] = None,
    **extras: Any,
) -> None:
    """Grava/atualiza o registro ``(id, media_type, quality)`` (upsert estreito)."""
    _dedup.mark_downloaded(
        path,
        item_id,
        media_type,
        quality=quality,
        saved_path=saved_path,
        file_format=file_format,
        bit_depth=bit_depth,
        sampling_rate=sampling_rate,
        artist=artist,
        album=album,
        title=title,
        release_date=release_date,
        vocabulario=VOCABULARIO_BIBLIOTECA,
        **extras,
    )


async def a_mark_downloaded(path: str, item_id: Any, media_type: str, **kw: Any) -> None:
    """Versão assíncrona de :func:`mark_downloaded` (roda em thread)."""
    kw.setdefault("vocabulario", VOCABULARIO_BIBLIOTECA)
    await _dedup.a_mark_downloaded(path, item_id, media_type, **kw)


__all__ = [
    "DEDUP_SCHEMA_VERSION",
    "a_is_downloaded",
    "a_mark_downloaded",
    "create_db",
    "get_record",
    "get_stats",
    "handle_download_id",
    "init_db",
    "is_downloaded",
    "mark_downloaded",
    "purge",
    "remove_record",
]
