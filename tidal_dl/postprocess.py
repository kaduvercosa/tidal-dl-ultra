"""Relatório de downloads (implementação em ``ultra_core.auxiliares.relatorio``).

Lote 4 da paridade com o qobuz-dl-ultra: o mesmo ``.report.json`` oculto
+ ``report.html`` + ``collection_index.jsonl``, com o vocabulário do
Tidal nos dados. Eventos NÃO saem daqui: quem emite continua sendo o
downloader (campos mais ricos p/ os hooks), p/ não duplicar -- é a
divergência que a organização atual impõe. A retomada cruza o relatório
com as tags ``TIDALTRACKID`` dos arquivos.
"""

from __future__ import annotations

import os
import sys as _sys
import types as _types
from typing import Any

from ultra_core.auxiliares import relatorio as _nucleo

# Reexports explícitos (mypy enxerga; o globals() abaixo cobre o resto).
from ultra_core.auxiliares.relatorio import (
    asyncio as asyncio,
    errno as errno,
    json as json,
    logging as logging,
    ContextVar as ContextVar,
    datetime as datetime,
    Callable as Callable,
    atomic_write_json as atomic_write_json,
    logger as logger,
    _render_html_context as _render_html_context,
    _renderizar_report_html as _renderizar_report_html,
    REPORT_FILENAME as REPORT_FILENAME,
    _NO_PROCESS_LOCK as _NO_PROCESS_LOCK,
    _ReportLock as _ReportLock,
    _locks as _locks,
    _locks_guard as _locks_guard,
    _get_lock as _get_lock,
    _try_acquire_process_lock as _try_acquire_process_lock,
    _release_process_lock as _release_process_lock,
    _acquire_process_lock as _acquire_process_lock,
    _release_process_lock_async as _release_process_lock_async,
    _now_iso as _now_iso,
    _load_report as _load_report,
    _atomic_write_json as _atomic_write_json,
    _norm_id as _norm_id,
    _formatar_artistas as _formatar_artistas,
    _lista_artistas as _lista_artistas,
    _normalizar_status as _normalizar_status,
    _track_sort_key as _track_sort_key,
    _REPORT_FIELD_ORDER as _REPORT_FIELD_ORDER,
    _IDENTIFICACAO_ITEM_ORDER as _IDENTIFICACAO_ITEM_ORDER,
    _QUALIDADE_ITEM_ORDER as _QUALIDADE_ITEM_ORDER,
    _PROGRESSO_ITEM_ORDER as _PROGRESSO_ITEM_ORDER,
    _ESTADO_ITEM_ORDER as _ESTADO_ITEM_ORDER,
    _RESUMO_ORDER as _RESUMO_ORDER,
    _FAIXA_FIELD_ORDER as _FAIXA_FIELD_ORDER,
    _IDENTIFICACAO_FAIXA_ORDER as _IDENTIFICACAO_FAIXA_ORDER,
    _DOWNLOAD_FAIXA_ORDER as _DOWNLOAD_FAIXA_ORDER,
    _LETRAS_FAIXA_ORDER as _LETRAS_FAIXA_ORDER,
    _TIPO_PRIORIDADE as _TIPO_PRIORIDADE,
    _ordenar as _ordenar,
    _skeleton as _skeleton,
    _criar_faixa_pendente as _criar_faixa_pendente,
    _garantir_estrutura_item as _garantir_estrutura_item,
    _garantir_estrutura_faixa as _garantir_estrutura_faixa,
    init_report as init_report,
    update_track_status as update_track_status,
    _resumable_track_ids_sync as _resumable_track_ids_sync,
    finalize_report as finalize_report,
    _atualizar_progresso_item as _atualizar_progresso_item,
    _recalc_resumo as _recalc_resumo,
    _recalc_cabecalho_dinamico as _recalc_cabecalho_dinamico,
    _aplicar_compatibilidade_legada as _aplicar_compatibilidade_legada,
    _organizar_report as _organizar_report,
    _save_report as _save_report,
    update_collection_report as update_collection_report,
)

globals().update({nome: valor for nome, valor in vars(_nucleo).items() if not nome.startswith("__")})

_EXTS_AUDIO = (".flac", ".m4a", ".mp4", ".mp3")


def _scan_track_ids(directory: str) -> set:
    """IDs das faixas no disco, lidos da tag TIDALTRACKID (retomada)."""
    from ultra_core.tags import ler_tags

    from tidal_dl.metadata import vocabulario_tidal

    vocabulario = vocabulario_tidal()
    ids: set = set()
    for root, _dirs, files in os.walk(directory):
        for nome in files:
            if not nome.lower().endswith(_EXTS_AUDIO):
                continue
            try:
                tags = ler_tags(os.path.join(root, nome), vocabulario)
            except Exception:
                continue
            valor: Any = tags.get("TIDALTRACKID")
            if isinstance(valor, (list, tuple)):
                valor = valor[0] if valor else None
            if valor:
                ids.add(str(valor))
    return ids


async def resumable_track_ids(directory: str) -> Any:
    return await _nucleo.resumable_track_ids(directory, scan_ids=_scan_track_ids)


# Wrappers deste shim: atribuição neles NÃO propaga p/ o núcleo
# (senão o núcleo passaria a chamar o wrapper: recursão).
_WRAPPERS = {"_scan_track_ids", "resumable_track_ids", "atualizar_qualidade_report", "generate_index_entry"}


class _ModuloShim(_types.ModuleType):
    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in _WRAPPERS and hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim


def atualizar_qualidade_report(
    pasta: str,
    agregado: dict | None,
    por_faixa: dict | None = None,
) -> bool:
    """Grava a qualidade REAL (agregado + por faixa) no ``.report.json``.

    O report nasce sem qualidade (nada de estimativa pré-download
    guardada como se fosse do conteúdo); no fim do download esta
    função preenche ``qualidade`` com o agregado explícito
    (``formato``/``bit_depth``/``sampling_rate`` só quando uniforme,
    ``grupos``/``quality_tag``/``misto`` sempre) e
    ``faixas[].qualidade`` com a real de cada faixa. Leitura antiga
    ignora as chaves novas; o ``report.html`` é regenerado pelo
    ``_save_report`` do núcleo. Best-effort: nunca derruba o download.
    """
    caminho = os.path.join(pasta, REPORT_FILENAME)
    if not os.path.isfile(caminho):
        return False
    try:
        report = _load_report(caminho)
        if not report:
            return False
        agregado = dict(agregado or {})
        qualidade = report.setdefault("qualidade", {})
        if not isinstance(qualidade, dict):
            qualidade = {}
            report["qualidade"] = qualidade
        qualidade["formato"] = agregado.get("formato", "")
        qualidade["bit_depth"] = agregado.get("bit_depth")
        qualidade["sampling_rate"] = agregado.get("sampling_rate")
        for chave in (
            "quality_tag",
            "misto",
            "grupos",
            "desconhecidas",
            "texto",
            "tier",
        ):
            if chave in agregado:
                qualidade[chave] = agregado[chave]
        por_faixa = por_faixa or {}
        for faixa in report.get("faixas") or []:
            if isinstance(faixa, dict) and str(faixa.get("id")) in por_faixa:
                faixa["qualidade"] = por_faixa[str(faixa["id"])]
        _save_report(caminho, report)
        return True
    except Exception:
        logger.debug("Falha ao atualizar qualidade do report", exc_info=True)
        return False


def generate_index_entry(  # noqa: F811 -- sobrescreve o reexport do núcleo
    db_path: str,
    album_id: str,
    album_title: str,
    artist_name: str,
    dirn: str,
    file_format: str,
    bit_depth: Any,
    sampling_rate: Any,
    release_date: str,
    url: str,
    *,
    qualidade_agregada: dict | None = None,
) -> None:
    """Linha do ``collection_index.jsonl`` com o agregado real.

    ``formato``/``bit_depth``/``sampling_rate`` são os uniformes (ou
    vazios no misto -- nunca a 1ª faixa); ``qualidade_agregada``
    traz grupos/contagem/quality_tag explícitos. Sem o agregado,
    delega ao núcleo (compatibilidade).
    """
    if qualidade_agregada is None:
        _nucleo.generate_index_entry(
            db_path,
            album_id,
            album_title,
            artist_name,
            dirn,
            file_format,
            bit_depth,
            sampling_rate,
            release_date,
            url,
        )
        return
    import json as _json

    entry = {
        "album_id": album_id,
        "album_titulo": album_title,
        "artista": artist_name,
        "caminho": os.path.abspath(dirn),
        "formato": file_format,
        "bit_depth": bit_depth,
        "sampling_rate": sampling_rate,
        "qualidade_agregada": qualidade_agregada,
        "data_lancamento": release_date,
        "url": url,
        "gerado_em": _now_iso(),
    }
    index_path = os.path.join(os.path.dirname(db_path), "collection_index.jsonl")
    with open(index_path, "a", encoding="utf-8") as file:
        file.write(_json.dumps(entry, ensure_ascii=False) + "\n")
