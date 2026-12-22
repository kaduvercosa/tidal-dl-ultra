"""Sentinela por álbum (``.streamrip.json``) — shim do ultra-core.

A implementação vive em ``ultra_core.biblioteca.sentinela`` (payload único
dos dois programas: ``success`` real + ``path`` por faixa e ``quality``
unificada; a leitura aceita os payloads antigos do qobuz e do tidal). O
nome do arquivo é herdado do libsync de propósito — NÃO renomeie. Escrita
atômica (tmp + ``os.replace``) e *best-effort*: um NAS somente-leitura
nunca derruba um download.

``sentinel_identity`` mantém o padrão histórico: sentinela antiga sem
``source`` é tratada como Qobuz (compatível com libsync/streamrip), e as
fontes aceitas são ``{"qobuz", "tidal"}`` — é o que permite uma biblioteca
mista funcionar nos dois programas.
"""

import os

from ultra_core.biblioteca.sentinela import (
    AUDIO_EXTENSIONS,
    CAMPOS_QUALIDADE,
    SENTINEL_FILENAME,
    SUPPORTED_SOURCES,
    SentinelRecord,
    SentinelValidationError,
    build_payload,
    count_audio_files,
    discover_sentinels,
    extrair_qualidade,
    has_sentinel,
    montar_qualidade,
    normalizar_payload,
    read_sentinel,
    remove_sentinel,
    sentinel_downloaded_at,
    sentinel_identity,
    utc_now_iso,
    validate_folder,
)
from ultra_core.biblioteca.sentinela import write_sentinel as _write_sentinel_nucleo

__all__ = [
    "AUDIO_EXTENSIONS",
    "CAMPOS_QUALIDADE",
    "SENTINEL_FILENAME",
    "SUPPORTED_SOURCES",
    "SentinelRecord",
    "SentinelValidationError",
    "build_payload",
    "count_audio_files",
    "discover_sentinels",
    "extrair_qualidade",
    "has_sentinel",
    "montar_qualidade",
    "normalizar_payload",
    "read_sentinel",
    "remove_sentinel",
    "sentinel_downloaded_at",
    "sentinel_identity",
    "utc_now_iso",
    "validate_folder",
    "write_sentinel",
]


def write_sentinel(folder: str | os.PathLike, payload: dict) -> bool:
    """Grava a sentinela só em pasta existente (best-effort).

    O ``atomic_write_json`` do ultra-core 0.9.3 cria as pastas pai; sem
    esta guarda, gravar numa pasta inexistente criaria uma pasta vazia só
    com a sentinela, marcando um álbum como baixado sem nenhuma música.
    """
    if not os.path.isdir(folder):
        return False
    return _write_sentinel_nucleo(folder, payload)
