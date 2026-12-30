"""Scan da biblioteca — shim do ultra-core com o vocabulário do Tidal.

A implementação vive em ``ultra_core.biblioteca.scan`` (o mesmo scan do
qobuz-dl-ultra: match por tag de ID, UPC, nome e fuzzy para revisão;
multi-disco como um álbum; adoção; reconciliação de sentinelas). Aqui só
fixamos o vocabulário: o scan lê a tag ``TIDALALBUMID`` (ID de outro
serviço não casa com o catálogo do Tidal) e o ``source`` padrão é
``"tidal"``, como antes. A reconciliação de sentinelas continua aceitando
as duas fontes, então uma biblioteca mista entra no mesmo catálogo.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Awaitable, Callable, Optional

from ultra_core.biblioteca import scan as _scan
from ultra_core.biblioteca.scan import (
    Candidate,
    FolderMeta,
    LibraryIndex,
    MatchResult,
    apply_review_choice,
    audio_files,
    build_library_index,
    classify,
    find_album_folders,
    folder_state,
    is_disc_folder,
    mark_album_downloaded,
    normalize,
    reconcile_sentinels,
    unmark_album_downloaded,
)

from tidal_dl.auxiliares import executores
from tidal_dl.biblioteca.library_db import LibraryDB
from tidal_dl.biblioteca.vocabulario import VOCABULARIO_BIBLIOTECA

DedupWriter = Callable[[dict, Path, FolderMeta], Awaitable[None]]
ProgressCb = Callable[[int, int, Path], None]


def read_folder_metadata(folder: Path) -> Optional[FolderMeta]:
    """Metadados da pasta lendo só a chave de ID do Tidal (``TIDALALBUMID``)."""
    return _scan.read_folder_metadata(folder, VOCABULARIO_BIBLIOTECA)


async def run_scan(
    lib: LibraryDB,
    root: str | os.PathLike,
    *,
    source: str = "tidal",
    apply: bool = True,
    sentinel_enabled: bool = True,
    adopt_unknown: bool = True,
    rescan: bool = False,
    max_depth: int = 4,
    fuzzy_threshold: float = 0.85,
    dedup_writer: Optional[DedupWriter] = None,
    progress: Optional[ProgressCb] = None,
    stop_event: Optional[asyncio.Event] = None,
) -> dict:
    """Varre ``root`` e casa as pastas com o catálogo (ver núcleo).

    ``apply=False`` é o *dry-run*: classifica e reporta, não grava nada.
    """
    relatorio = await _scan.run_scan(
        lib,
        root,
        source=source,
        vocabulario=VOCABULARIO_BIBLIOTECA,
        apply=apply,
        sentinel_enabled=sentinel_enabled,
        adopt_unknown=adopt_unknown,
        rescan=rescan,
        max_depth=max_depth,
        fuzzy_threshold=fuzzy_threshold,
        dedup_writer=dedup_writer,
        progress=progress,
        stop_event=stop_event,
    )
    # ultra-core 0.10: stop já ligado na partida esvazia a janela de
    # leitura e o relatório volta "complete" com scanned=0, sem ter
    # varrido nada -- interrompido antes de começar não é concluído.
    if (
        stop_event is not None
        and stop_event.is_set()
        and relatorio.get("status") == "complete"
        and not relatorio.get("scanned")
        and await executores.rodar("scan", Path(root).is_dir)
    ):
        relatorio["status"] = "interrupted"
    return relatorio


__all__ = [
    "Candidate",
    "DedupWriter",
    "FolderMeta",
    "LibraryIndex",
    "MatchResult",
    "ProgressCb",
    "apply_review_choice",
    "audio_files",
    "build_library_index",
    "classify",
    "find_album_folders",
    "folder_state",
    "is_disc_folder",
    "mark_album_downloaded",
    "normalize",
    "read_folder_metadata",
    "reconcile_sentinels",
    "run_scan",
    "unmark_album_downloaded",
]
