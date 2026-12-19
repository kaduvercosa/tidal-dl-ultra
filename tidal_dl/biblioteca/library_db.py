"""Catálogo local da biblioteca (``library.db``) — shim do ultra-core.

A implementação vive em ``ultra_core.biblioteca.catalogo`` (schema único
v6, o mesmo do qobuz-dl-ultra; um ``library.db`` v1 do tidal antigo migra
de forma aditiva, sem perda, e o programa antigo continua abrindo o banco
migrado). Este módulo só fixa o vocabulário do Tidal: quem chama
``LibraryDB(caminho)`` continua chamando do mesmo jeito.
"""

from __future__ import annotations

import os
from typing import Optional

from ultra_core.biblioteca.catalogo import (
    IN_FLIGHT_STATUSES,
    SCHEMA_VERSION,
    STATUS_COMPLETE,
    STATUS_DOWNLOADING,
    STATUS_FAILED,
    STATUS_INCOMPLETE,
    STATUS_NOT_DOWNLOADED,
    STATUS_QUEUED,
    AlbumNotFoundError,
)
from ultra_core.biblioteca.catalogo import LibraryDB as _LibraryDBNucleo
from ultra_core.biblioteca.modelo import VocabularioBiblioteca

from tidal_dl.biblioteca.vocabulario import VOCABULARIO_BIBLIOTECA


class LibraryDB(_LibraryDBNucleo):
    """``LibraryDB`` do núcleo já com o vocabulário do Tidal."""

    def __init__(
        self,
        path: str | os.PathLike,
        vocabulario: Optional[VocabularioBiblioteca] = None,
        *,
        usar_wal: Optional[bool] = None,
    ):
        super().__init__(
            path,
            vocabulario if vocabulario is not None else VOCABULARIO_BIBLIOTECA,
            usar_wal=usar_wal,
        )


__all__ = [
    "IN_FLIGHT_STATUSES",
    "SCHEMA_VERSION",
    "STATUS_COMPLETE",
    "STATUS_DOWNLOADING",
    "STATUS_FAILED",
    "STATUS_INCOMPLETE",
    "STATUS_NOT_DOWNLOADED",
    "STATUS_QUEUED",
    "AlbumNotFoundError",
    "LibraryDB",
]
