"""Observa uma pasta e injeta letras em arquivos novos (``watch``).

Espelha o ``watcher.py`` do qobuz-dl-ultra no comportamento: fica rodando
(Ctrl+C para sair), agrupa a chegada de um álbum inteiro numa única
passada (debounce de 15 s sem evento novo) e roda o retro-tagging de
letras só nas subpastas onde apareceu arquivo novo.

A diferença é o mecanismo, que a plataforma impõe: o qobuz usa o extra
``watchdog`` (observer nativo do SO, com polling de reserva no iOS).
Aqui é **polling com a biblioteca padrão** -- nenhuma dependência nova,
compilada ou não, para o a-Shell: a cada ``poll_seconds`` compara
``(mtime, tamanho)`` dos áudios com a foto anterior. Arquivo ainda sendo
copiado muda a cada olhada e segura o debounce sozinho; a escrita da
letra embutida não se confunde com arquivo novo (só caminho novo durante
o processamento entra na rodada seguinte). Arquivos que já estavam na
pasta ao ligar não são processados.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, Callable, Optional

from tidal_dl import ui

logger = logging.getLogger(__name__)

AUDIO_EXTENSIONS = (".flac", ".mp3", ".m4a")
DEBOUNCE_PADRAO = 15
POLL_PADRAO = 2.0


def _snapshot(directory: str) -> dict[str, tuple[int, int]]:
    """Foto ``{caminho: (mtime_ns, tamanho)}`` dos áudios sob a pasta."""
    foto: dict[str, tuple[int, int]] = {}
    for root, _dirs, files in os.walk(directory):
        for name in files:
            if not name.lower().endswith(AUDIO_EXTENSIONS):
                continue
            path = os.path.join(root, name)
            try:
                stat = os.stat(path)
            except OSError:
                continue  # sumiu no meio da varredura; a próxima foto decide
            foto[path] = (stat.st_mtime_ns, stat.st_size)
    return foto


def _pastas_alteradas(antes: dict[str, tuple[int, int]], depois: dict[str, tuple[int, int]]) -> set[str]:
    """Pastas com arquivo novo ou alterado entre duas fotos."""
    return {os.path.dirname(path) for path, assinatura in depois.items() if antes.get(path) != assinatura}


async def _processar_letras(
    target_dir: str,
    settings: Any = None,
    lyrics_auto_translation: bool = False,
    api: Any = None,
    http: Any = None,
) -> None:
    """Retro-tagging de letras da pasta (o comando ``lyrics``, sem login).

    As settings do config e o opt-in da flag valem também no
    monitoramento: sem passá-los, ``lyrics --watch
    --lyrics-auto-translation`` aceitava a flag e buscava desligado.
    """
    import argparse

    from tidal_dl.letras.lyrics_cmd import cmd_lyrics

    await cmd_lyrics(
        argparse.Namespace(
            DIR=None,
            force=False,
            dry_run=False,
            limit=None,
            lyrics_providers=None,
            lyrics_auto_translation=bool(lyrics_auto_translation),
        ),
        directory=target_dir,
        settings=settings,
        api=api,
        http=http,
    )


async def watch_directory(
    directory: str,
    *,
    processar: Optional[Callable[[str], Any]] = None,
    debounce_seconds: float = DEBOUNCE_PADRAO,
    poll_seconds: float = POLL_PADRAO,
    sleep: Callable[..., Any] = asyncio.sleep,
    relogio: Callable[[], float] = time.monotonic,
    max_ciclos: Optional[int] = None,
) -> None:
    """Observa ``directory`` recursivamente até Ctrl+C (ou ``max_ciclos``).

    ``processar(pasta)`` é o retro-tagging de cada pasta afetada (padrão:
    letras via ``cmd_lyrics``); falha numa pasta não impede as outras.
    """
    if not os.path.isdir(directory):
        raise NotADirectoryError(f"Pasta não encontrada: {directory}")
    processar = processar or _processar_letras

    foto = await asyncio.to_thread(_snapshot, directory)
    ui.ok(f"Observando '{directory}' -- retro-tagging automático ativado. Ctrl+C para parar.")
    pendentes: set[str] = set()
    ultima_mudanca = relogio()
    ciclos = 0
    while max_ciclos is None or ciclos < max_ciclos:
        ciclos += 1
        await sleep(poll_seconds)
        nova_foto = await asyncio.to_thread(_snapshot, directory)
        alteradas = _pastas_alteradas(foto, nova_foto)
        foto = nova_foto
        if alteradas:
            pendentes |= alteradas
            ultima_mudanca = relogio()
            continue
        if pendentes and relogio() - ultima_mudanca >= debounce_seconds:
            ui.info(f"Atividade detectada em {len(pendentes)} pasta(s) -- rodando retro-tagging...")
            for target_dir in sorted(pendentes):
                try:
                    await processar(target_dir)
                except Exception as exc:
                    ui.warn(f"Falha no retro-tagging automático de '{target_dir}': {exc}")
            pendentes.clear()
            # A escrita das letras muda o mtime dos arquivos processados:
            # isso não é arquivo novo. Mas um arquivo que CHEGOU durante o
            # processamento (caminho que não estava na foto) entra na
            # próxima rodada, como o evento enfileirado do watchdog.
            foto_pos = await asyncio.to_thread(_snapshot, directory)
            pendentes = {os.path.dirname(path) for path in foto_pos if path not in foto}
            if pendentes:
                ultima_mudanca = relogio()
            foto = foto_pos


async def cmd_watch(
    args: Any,
    *,
    directory: str,
    processar: Optional[Callable[[str], Any]] = None,
    settings: Any = None,
    api: Any = None,
    http: Any = None,
) -> int:
    """``watch [PASTA]`` (e as flags legadas ``--watch``/``lyrics --watch``)."""
    root = os.path.expanduser(getattr(args, "DIR", None) or directory)
    if not os.path.isdir(root):
        ui.error(f"Pasta não encontrada: {root}")
        return 1
    if processar is None:
        automatica = bool(getattr(args, "lyrics_auto_translation", False))

        if api is None and settings is not None and not getattr(settings, "lyrics_fallback", True):
            ui.warn(
                "lyrics_fallback = false e sem login: nenhuma fonte de letra "
                "disponível no monitoramento (rode `tidal-dl login` ou ligue "
                "o lyrics_fallback)."
            )

        async def processar(pasta: str) -> None:
            await _processar_letras(
                pasta,
                settings=settings,
                lyrics_auto_translation=automatica,
                api=api,
                http=http,
            )

    try:
        await watch_directory(root, processar=processar)
    except KeyboardInterrupt:
        ui.error("Monitoramento interrompido pelo usuário (CTRL+C).")
        return 130  # Ctrl+C = 130 nos dois programas
    return 0
