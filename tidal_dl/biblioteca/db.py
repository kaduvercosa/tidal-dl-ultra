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
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from typing import Any, Optional

from ultra_core.biblioteca import dedup as _dedup
from ultra_core.biblioteca.dedup import (
    DEDUP_SCHEMA_VERSION,
    get_stats,
    handle_download_id,
)

from tidal_dl.biblioteca.vocabulario import VOCABULARIO_BIBLIOTECA


def init_db(path: str | os.PathLike) -> str:
    """Cria/migra o banco de dedup com o vocabulário do Tidal."""
    from tidal_dl.auxiliares.demora import vigiar

    with vigiar("acessando biblioteca", motivo="banco"):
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


def get_record(
    path: str, item_id: Any, media_type: Optional[str] = None, quality: Optional[int] = None
) -> Optional[dict]:
    _garantir_schema(path)
    return _dedup.get_record(path, item_id, media_type, quality)


def is_downloaded(path: str, item_id: Any, media_type: str = "album", quality: int = 0) -> Optional[str]:
    _garantir_schema(path)
    return _dedup.is_downloaded(path, item_id, media_type, quality)


def remove_record(
    path: str, item_id: Any, media_type: Optional[str] = None, quality: Optional[int] = None
) -> int:
    _garantir_schema(path)
    return _dedup.remove_record(path, item_id, media_type, quality)


def atualizar_caminho(
    path: str, item_id: Any, media_type: str, caminho_antigo: str, caminho_novo: str
) -> int:
    """Atualiza ``saved_path`` só do registro que apontava p/ o antigo.

    Usado pelo organize ao mover vídeo conhecido (e no undo, ao
    restaurar): registro de outra cópia do mesmo ID não é tocado.
    Devolve quantos registros mudaram.
    """
    if not os.path.isfile(path):
        return 0
    _garantir_schema(path)
    with closing(sqlite3.connect(path)) as conn, conn:
        cursor = conn.execute(
            "UPDATE downloads SET saved_path=? WHERE id=? AND media_type=? AND saved_path=?",
            (caminho_novo, str(item_id), media_type, caminho_antigo),
        )
        return int(cursor.rowcount or 0)


def purge(path: str) -> int:
    _garantir_schema(path)
    return _dedup.purge(path)


async def a_is_downloaded(
    path: str, item_id: Any, media_type: str = "album", quality: int = 0
) -> Optional[str]:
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
    from tidal_dl.auxiliares.demora import vigiar_async

    async with vigiar_async("acessando biblioteca", motivo="banco"):
        await _dedup.a_mark_downloaded(path, item_id, media_type, **kw)


# -- lote (ultra-core >=0.10 expõe a API; reserva p/ núcleo anterior) ------
# A API do núcleo é usada quando presente; a reserva local mantém
# EXATAMENTE a mesma semântica: upsert estreito (None nunca apaga),
# downloaded_at omitido vira agora, registro com caminho sumido é
# descartado, maior qualidade gravada vence na leitura.

_CAMPOS_MARCA = (
    "file_format",
    "quality_met",
    "bit_depth",
    "sampling_rate",
    "saved_path",
    "status",
    "url",
    "artist",
    "album",
    "title",
    "release_date",
    "downloaded_at",
)


def caminhos_baixados(path: str, item_ids: Any, media_type: str = "track") -> dict[str, str]:
    """``{id: saved_path}`` de vários itens numa consulta só.

    Equivale a ``is_downloaded(path, id, media_type)`` por item
    (qualidade 0): maior qualidade gravada, caminho sumido descarta o
    registro e fica de fora.
    """
    ids = [str(i) for i in dict.fromkeys(item_ids)]
    if not ids or not os.path.isfile(path):
        return {}
    funcao_nucleo = getattr(_dedup, "is_downloaded_lote", None)
    if funcao_nucleo is not None:
        _garantir_schema(path)
        # ultra-core 0.10: pedidos (item_id/media_type/quality) e a
        # resposta é uma lista na ordem dos pedidos, não um dict.
        pedidos = [{"item_id": item_id, "media_type": media_type, "quality": 0} for item_id in ids]
        return {
            item_id: salvo for item_id, salvo in zip(ids, funcao_nucleo(path, pedidos), strict=False) if salvo
        }
    _garantir_schema(path)
    achados: dict[str, tuple[int, str]] = {}
    with closing(sqlite3.connect(path)) as conn, conn:
        for inicio in range(0, len(ids), 500):
            bloco = ids[inicio : inicio + 500]
            marcas = ", ".join("?" for _ in bloco)
            linhas = conn.execute(
                f"SELECT id, quality, saved_path FROM downloads "
                f"WHERE media_type=? AND id IN ({marcas}) ORDER BY quality DESC",
                [media_type, *bloco],
            ).fetchall()
            for item_id, qualidade, salvo in linhas:
                achados.setdefault(str(item_id), (int(qualidade or 0), salvo or ""))
        sumidos = [
            (item_id, media_type, qualidade)
            for item_id, (qualidade, salvo) in achados.items()
            if salvo and not os.path.exists(salvo)
        ]
        if sumidos:
            conn.executemany("DELETE FROM downloads WHERE id=? AND media_type=? AND quality=?", sumidos)
            for item_id, _tipo, _qualidade in sumidos:
                achados.pop(item_id, None)
    return {item_id: salvo for item_id, (_q, salvo) in achados.items()}


def mark_downloaded_lote(path: str, registros: list[dict[str, Any]]) -> None:
    """Grava vários registros numa conexão/transação (``executemany``).

    Cada registro: ``item_id`` (ou ``id``), ``media_type``, ``quality``
    e os campos opcionais de :func:`mark_downloaded`. Agrupa por
    conjunto de colunas presentes p/ o upsert estreito continuar
    exato: campo ``None``/ausente nunca apaga o gravado.
    """
    if not registros:
        return
    funcao_nucleo = getattr(_dedup, "mark_downloaded_lote", None)
    if funcao_nucleo is not None:
        funcao_nucleo(path, registros, vocabulario=VOCABULARIO_BIBLIOTECA)
        return
    agora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    # Só sequências CONSECUTIVAS com o mesmo conjunto de colunas:
    # agrupar o lote inteiro reordenava gravações da mesma faixa e a
    # cópia errada vencia no caminho gravado.
    grupos: list[tuple[tuple[str, ...], list[list[Any]]]] = []
    for registro in registros:
        valores: dict[str, Any] = {}
        for campo in _CAMPOS_MARCA:
            valor = registro.get(campo)
            if campo == "downloaded_at" and valor is None:
                valor = agora
            if valor is not None:
                valores[campo] = valor
        colunas = tuple(valores)
        parametros = [
            str(registro.get("item_id", registro.get("id"))),
            str(registro.get("media_type") or "album"),
            int(registro.get("quality") or 0),
            *valores.values(),
        ]
        if grupos and grupos[-1][0] == colunas:
            grupos[-1][1].append(parametros)
        else:
            grupos.append((colunas, [parametros]))

    def gravar() -> None:
        with closing(sqlite3.connect(path)) as conn, conn:
            for colunas, parametros in grupos:
                todas = ["id", "media_type", "quality", *colunas]
                marcas = ", ".join("?" for _ in todas)
                atualizacoes = ", ".join(f"{c}=excluded.{c}" for c in colunas)
                conn.executemany(
                    f"INSERT INTO downloads ({', '.join(todas)}) VALUES ({marcas}) "
                    f"ON CONFLICT(id, media_type, quality) DO UPDATE SET {atualizacoes}",
                    parametros,
                )

    init_db(path)
    try:
        gravar()
    except sqlite3.Error:
        # Mesmo contrato do núcleo: inicializa de verdade e tenta uma
        # vez mais; erro persistente propaga.
        init_db(path)
        gravar()


__all__ = [
    "DEDUP_SCHEMA_VERSION",
    "a_is_downloaded",
    "a_mark_downloaded",
    "caminhos_baixados",
    "mark_downloaded_lote",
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
