"""Reconstrução do banco de downloads a partir da pasta (``sync-db``).

Espelha o ``sync.py``/``sync_database`` do qobuz-dl-ultra: varre a pasta,
lê ``TIDALTRACKID``/``TIDALALBUMID`` das tags e restaura os registros no
``tidal_dl.db`` para o downloader não baixar de novo o que já está no
disco. Sem tag de ID, cai para a busca por ISRC na API (endpoint de busca
existente do cliente), conferindo o ISRC do resultado antes de gravar --
busca é fuzzy, registro errado no dedup esconderia a faixa certa.

Divergências que a plataforma impõe:

- Formatos: FLAC/MP3/M4A (o Tidal entrega AAC em M4A; o qobuz só varre
  FLAC/MP3). As tags são lidas pelo núcleo (``ultra_core.tags.ler_tags``),
  que traduz Vorbis/TXXX/freeform para o mesmo dicionário.
- Qualidade gravada é a inferida do arquivo (FLAC 24-bit = 4, FLAC
  16-bit = 2, MP3/M4A = 1), não o teto: um FLAC 16-bit restaurado não
  bloqueia um upgrade futuro para 24-bit (honestidade de qualidade).
- Login só se precisar: arquivo com tag de ID restaura offline; a API é
  pedida sob demanda (``obter_api``) na primeira busca por ISRC e, se não
  houver login, o restante da varredura continua sem o fallback.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Callable, Optional

from tidal_dl import ui
from tidal_dl.auxiliares import executores
from tidal_dl.biblioteca import db as dbm

logger = logging.getLogger(__name__)

AUDIO_EXTENSIONS = (".flac", ".mp3", ".m4a")


def _list_audio_files(directory: str) -> list[str]:
    """Todos os FLAC/MP3/M4A sob ``directory``, em ordem estável."""
    found: list[str] = []
    for root, dirs, files in os.walk(directory):
        dirs.sort()
        for name in sorted(files):
            if name.lower().endswith(AUDIO_EXTENSIONS):
                found.append(os.path.join(root, name))
    return found


def _primeiro(tags: dict, *chaves: str) -> str:
    for chave in chaves:
        valores = tags.get(chave) or []
        if valores and str(valores[0]).strip():
            return str(valores[0]).strip()
    return ""


def _info_audio(file_path: str) -> tuple[Optional[int], Optional[float]]:
    """``(bit_depth, sampling_rate_khz)`` reais do arquivo, quando legíveis.

    Probe do núcleo: AAC/MP3 não ganham bits/taxa do contêiner
    (``None``/``None``); FLAC devolve os do STREAMINFO.
    """
    from tidal_dl.tags.qualidade import sondar_qualidade

    qualidade = sondar_qualidade(file_path)
    if qualidade is None:
        return None, None
    return (
        qualidade.bits,
        (qualidade.taxa_hz / 1000.0) if qualidade.taxa_hz else None,
    )


def _read_local_tags(file_path: str) -> dict:
    """IDs e metadados do arquivo usados na reconstrução (roda em thread).

    Um parse só (sessão local): tags + qualidade/bitrate juntos --
    antes eram ler_tags + sondar_qualidade e, p/ não-FLAC, um segundo
    probe em série no laço principal (_qualidade_inferida).
    """
    from tidal_dl.tags.metadata import vocabulario_tidal
    from tidal_dl.tags.sessao import abrir_audio

    aberto = abrir_audio(file_path, vocabulario=vocabulario_tidal())
    tags = aberto.tags
    qualidade = aberto.qualidade
    return {
        "track_id": _primeiro(tags, "TIDALTRACKID") or None,
        "album_id": _primeiro(tags, "TIDALALBUMID") or None,
        "isrc": _primeiro(tags, "ISRC") or None,
        "artist": _primeiro(tags, "ALBUMARTIST", "ARTIST"),
        "album": _primeiro(tags, "ALBUM"),
        "title": _primeiro(tags, "TITLE"),
        "release_date": _primeiro(tags, "DATE", "YEAR"),
        "bit_depth": qualidade.bits if qualidade else None,
        "sampling_rate": (qualidade.taxa_hz / 1000.0) if qualidade and qualidade.taxa_hz else None,
        "bitrate_kbps": qualidade.bitrate_kbps if qualidade else None,
    }


def _qualidade_inferida(
    file_path: str, bit_depth: Optional[int], bitrate_kbps: Optional[int] = None
) -> int:
    """Tier do dedup (0-4) a partir do arquivo: o que ele é, não o teto."""
    if file_path.lower().endswith(".flac"):
        return 4 if (bit_depth or 0) > 16 else 2
    if bitrate_kbps is None:
        from tidal_dl.tags.qualidade import sondar_qualidade

        qualidade = sondar_qualidade(file_path)
        bitrate_kbps = qualidade.bitrate_kbps if qualidade is not None else None
    if bitrate_kbps is not None and bitrate_kbps <= 96:
        return 0
    return 1  # AAC/MP3 acima de 96 kbps: tier HIGH do dedup


async def _buscar_por_isrc(api: Any, isrc: str) -> Optional[dict]:
    """Faixa do Tidal com esse ISRC exato, ou None (busca é fuzzy)."""
    page = await api.search("tracks", isrc, limit=5)
    from tidal_dl.api.models import Track

    for item in page.items:
        dados = item.get("item") if isinstance(item, dict) else None
        track = Track.from_dict(dados if isinstance(dados, dict) else item)
        if track.id and track.isrc.casefold() == isrc.casefold():
            return {
                "track_id": str(track.id),
                "album_id": str(track.album_id) if track.album_id else None,
                "artist": track.artist_names,
                "album": track.album_title,
                "title": track.full_title,
            }
    return None


def _gravar_marcas(db_path: str, marcas: list) -> None:
    """Grava os registros do dedup em lote: uma conexão/transação.

    Antes cada marca abria conexão/transação própria no núcleo.
    """
    dbm.mark_downloaded_lote(
        db_path,
        [
            {"item_id": item_id, "media_type": media_type, **kwargs}
            for item_id, media_type, kwargs in marcas
        ],
    )


def _ler_tags_seguro(file_path: str) -> tuple:
    try:
        return _read_local_tags(file_path), None
    except Exception as exc:  # falha do arquivo, tratada no laço principal
        return None, exc


async def sync_database(
    directory: str,
    db_path: str,
    api: Any = None,
    *,
    obter_api: Optional[Callable[[], Any]] = None,
    sleep: Callable[..., Any] = asyncio.sleep,
) -> dict:
    """Restaura no ``tidal_dl.db`` os IDs das faixas que já estão na pasta.

    Devolve o resumo ``{arquivos, faixas, albuns, sem_id, falhas}``.
    """
    ui.step("Iniciando Sincronização do Banco de Dados Local...")
    ui.step(f"Escaneando diretório: {directory}")

    all_files = await executores.rodar("scan", _list_audio_files, directory)
    resumo = {"arquivos": len(all_files), "faixas": 0, "albuns": 0, "sem_id": 0, "falhas": 0}
    if not all_files:
        ui.warn(f"Nenhum arquivo de áudio encontrado em {directory}.")
        return resumo

    ui.step(f"{len(all_files)} arquivos de áudio encontrados. Processando tags e metadados...")
    dbm.init_db(db_path)
    # Tags de todos os arquivos em janela paralela de scan (ordem igual);
    # a busca por ISRC na API continua em série, com o intervalo de sempre.
    leituras = await executores.mapear_scan(_ler_tags_seguro, all_files)
    marcas: list = []

    async def descarregar_marcas() -> None:
        if marcas:
            lote = list(marcas)
            marcas.clear()
            await executores.rodar("pos", _gravar_marcas, db_path, lote)

    added_albums: set[str] = set()
    api_indisponivel = False
    # ISRC repetido (mesma faixa em pastas/qualidades) não busca de
    # novo nem dorme de novo; resultado negativo também fica.
    cache_isrc: dict[str, Optional[dict]] = {}

    try:
        for file_path, (dados, erro_leitura) in zip(all_files, leituras, strict=False):
            try:
                if erro_leitura is not None:
                    raise erro_leitura
                track_id = dados["track_id"]
                album_id = dados["album_id"]

                if not track_id and dados["isrc"]:
                    if api is None and obter_api is not None and not api_indisponivel:
                        try:
                            api = await obter_api()
                        except Exception as exc:
                            api_indisponivel = True
                            ui.warn(
                                f"Sem login no Tidal para buscar por ISRC ({exc}); restaurando só pelas tags."
                            )
                    if api is not None:
                        chave_isrc = dados["isrc"].casefold()
                        if chave_isrc in cache_isrc:
                            achado = cache_isrc[chave_isrc]
                        else:
                            ui.info(
                                f"ID local ausente. Buscando via API (ISRC: {dados['isrc']})..."
                            )
                            achado = await _buscar_por_isrc(api, dados["isrc"])
                            cache_isrc[chave_isrc] = achado
                            # Intervalo entre chamadas reais, igual ao qobuz.
                            await sleep(0.2)
                        if achado:
                            track_id = achado["track_id"]
                            album_id = album_id or achado["album_id"]
                            dados["artist"] = dados["artist"] or achado["artist"]
                            dados["album"] = dados["album"] or achado["album"]
                            dados["title"] = dados["title"] or achado["title"]

                if not track_id and not album_id:
                    resumo["sem_id"] += 1
                    continue

                quality = _qualidade_inferida(file_path, dados["bit_depth"], dados.get("bitrate_kbps"))
                file_format = os.path.splitext(file_path)[1].lstrip(".").upper()
                if track_id:
                    marcas.append(
                        (
                            track_id,
                            "track",
                            dict(
                                quality=quality,
                                saved_path=file_path,
                                file_format=file_format,
                                quality_met=1,
                                bit_depth=dados["bit_depth"],
                                sampling_rate=dados["sampling_rate"],
                                release_date=dados["release_date"] or None,
                                artist=dados["artist"] or None,
                                album=dados["album"] or None,
                                title=dados["title"] or None,
                            ),
                        )
                    )
                    resumo["faixas"] += 1
                if album_id and album_id not in added_albums:
                    marcas.append(
                        (
                            album_id,
                            "album",
                            dict(
                                quality=quality,
                                saved_path=os.path.dirname(file_path),
                                file_format=file_format,
                                quality_met=1,
                                bit_depth=dados["bit_depth"],
                                sampling_rate=dados["sampling_rate"],
                                release_date=dados["release_date"] or None,
                                artist=dados["artist"] or None,
                                album=dados["album"] or None,
                            ),
                        )
                    )
                    added_albums.add(album_id)
                if len(marcas) >= 100:
                    await descarregar_marcas()
            except Exception as exc:
                resumo["falhas"] += 1
                ui.error(f"Erro ao processar {file_path}: {exc}")
    except (KeyboardInterrupt, asyncio.CancelledError):
        # Ctrl+C no asyncio.run (3.11+) chega como cancelamento:
        # grava o lote acumulado (shield) antes de propagar.
        await asyncio.shield(descarregar_marcas())
        ui.warn("Sincronização interrompida forçadamente pelo usuário!")
        ui.warn("Não se preocupe, todo o progresso até aqui foi salvo com segurança.")
        resumo["albuns"] = len(added_albums)
        raise

    await descarregar_marcas()
    resumo["albuns"] = len(added_albums)
    ui.ok(
        f"Sincronização concluída! Restauradas {resumo['faixas']} faixas e "
        f"{resumo['albuns']} álbuns no banco de dados local com metadados completos."
    )
    if resumo["sem_id"]:
        ui.warn(
            f"{resumo['sem_id']} arquivo(s) sem tag de ID nem ISRC localizado; nada foi gravado para eles."
        )
    return resumo


async def cmd_sync_db(
    args: Any,
    *,
    directory: str,
    db_path: str,
    api: Any = None,
    obter_api: Optional[Callable[[], Any]] = None,
) -> int:
    """``sync-db [PASTA]`` (e a flag legada ``--sync-db [PASTA]``)."""
    root = os.path.expanduser(getattr(args, "DIR", None) or directory)
    if not os.path.isdir(root):
        ui.error(f"Pasta não encontrada: {root}")
        return 1
    resumo = await sync_database(root, db_path, api, obter_api=obter_api)
    return 1 if resumo["falhas"] else 0
