"""Camada de terminal dos comandos ``sync-favorites``, ``scan`` e ``library``.

A lógica vive em ``favorites_sync`` / ``library_scan`` / ``library_db`` (puras e
testáveis); aqui só há argumentos, impressão pela camada ``ui`` e prompts.
Cada ``cmd_*`` devolve o código de saída (0 = ok) em vez de chamar
``sys.exit``, para ser testável.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any, Optional, cast

from tidal_dl import ui
from tidal_dl.biblioteca.favorites_sync import SOURCE, FavoritesFetchError, run_sync
from tidal_dl.biblioteca.library_db import LibraryDB
from tidal_dl.biblioteca.library_scan import (
    apply_review_choice,
    reconcile_sentinels,
    run_scan,
    unmark_album_downloaded,
)


def library_db_path(config_path: Optional[str] = None) -> str:
    """``library.db`` mora ao lado do config.ini (``$CONFIG_DIR/tidal-dl``)."""
    if config_path is None:
        from tidal_dl.auxiliares.utils import get_config_paths

        return get_config_paths()["library_db"]
    return os.path.join(config_path, "library.db")


def _label(a: dict) -> str:
    return f"{a['artist']} - {a['title']}"


def _fmt_quality(a: dict) -> str:
    bd, sr = a.get("bit_depth"), a.get("sample_rate")
    if not bd:
        return ""
    return f"{bd}bit/{float(sr):g}kHz" if sr else f"{bd}bit"


def _gravar_relatorio_json(caminho: str, report: dict) -> None:
    """Grava o relatório do scan de forma atômica; roda fora do laço.

    Temporário na mesma pasta + replace: cancelamento/disco cheio no
    meio não deixa JSON truncado fingindo relatório completo. Symlink
    do dono é preservado: grava no destino real dele (devin #191).
    """
    import threading

    destino = os.path.realpath(caminho) if os.path.islink(caminho) else caminho
    temporario = destino + f".tmp-{os.getpid()}-{threading.get_ident()}"
    try:
        with open(temporario, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2, default=str)
        os.replace(temporario, destino)
    except BaseException:
        try:
            os.remove(temporario)
        except OSError:
            pass
        raise


def _interactive() -> bool:
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False


async def _ask(prompt: str) -> str:
    try:
        return (await asyncio.to_thread(input, prompt)).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return "q"


# ---------------------------------------------------------------------------
# scan
# ---------------------------------------------------------------------------


def _make_dedup_writer(downloads_db: Optional[str], quality: int):
    """Registra o álbum no ``tidal_dl.db`` para o downloader não baixar de novo."""
    if not downloads_db:
        return None

    async def writer(album: dict, folder, meta) -> None:
        from tidal_dl.biblioteca import db as dbm

        aid = str(album["source_album_id"])
        if await dbm.a_is_downloaded(downloads_db, aid, "album", 0) is not None:
            return
        await dbm.a_mark_downloaded(
            downloads_db,
            aid,
            "album",
            quality=quality,
            saved_path=str(folder),
            file_format="FLAC" if meta.bit_depth else "",
            bit_depth=meta.bit_depth,
            sampling_rate=meta.sample_rate,
            artist=album["artist"],
            album=album["title"],
            release_date=str(album.get("release_date") or ""),
        )

    return writer


async def cmd_scan(
    args: Any,
    *,
    directory: str,
    quality: int = 4,
    downloads_db: Optional[str] = None,
    lib: Optional[LibraryDB] = None,
) -> int:
    root = os.path.expanduser(getattr(args, "DIR", None) or directory)
    lib = lib or LibraryDB(library_db_path())
    dry = bool(getattr(args, "dry_run", False))

    ap = ui.apresentacao()
    pares_cabecalho: list = [("Pasta", root)]
    if dry:
        pares_cabecalho.append(ui.Par("SIMULAÇÃO", "nada será gravado (--dry-run)", tom_rotulo="amarelo"))
    else:
        pares_cabecalho.append(("Modo", "aplicar"))
    catalogo_vazio = not lib.get_albums(SOURCE)
    if catalogo_vazio:
        pares_cabecalho.append(
            (
                "Catálogo",
                "vazio: rode `tidal-dl sync-favorites` antes para o scan poder "
                "casar pastas com seus favoritos (pastas com tag TIDALALBUMID "
                "ainda serão adotadas; sentinelas do qobuz entram pelo "
                "`tidal-dl library reconcile`)",
            )
        )
    ap.emitir(ap.painel("SCAN DA BIBLIOTECA", pares=pares_cabecalho))

    def progress(i, total, folder):
        if i % 25 == 0 or i == total:
            ui.step(f"{i}/{total} pastas analisadas")

    report = await run_scan(
        lib,
        root,
        apply=not dry,
        sentinel_enabled=not getattr(args, "no_sentinel", False),
        adopt_unknown=not getattr(args, "no_adopt", False),
        rescan=bool(getattr(args, "rescan", False)),
        # Sem ``or``: --max-depth 0 (só a raiz) e --fuzzy-threshold 0 são
        # valores válidos, não "usa o padrão" (o parser valida a faixa).
        max_depth=int(getattr(args, "max_depth", 4)),
        fuzzy_threshold=float(getattr(args, "fuzzy_threshold", 0.85)),
        dedup_writer=None if dry else _make_dedup_writer(downloads_db, quality),
        progress=progress,
    )
    if report["status"] == "root_not_found":
        ui.error(f"Pasta não encontrada: {root}")
        return 1

    blocos: list = [
        ap.resumo(
            "Resumo da simulação" if dry else "Resumo",
            [
                ui.LinhaResumo("Pastas analisadas", report["scanned"]),
                ui.LinhaResumo("Já tinham sentinela", report["sentinel_skipped"], tom="cinza"),
                ui.LinhaResumo(
                    "Marcadas (match certo)",
                    len(report["auto_matched"]),
                    tom="verde" if report["auto_matched"] else "cinza",
                ),
                ui.LinhaResumo(
                    "Adotadas (tag de ID)",
                    len(report["adopted"]),
                    tom="verde" if report["adopted"] else "cinza",
                ),
                ui.LinhaResumo(
                    "Incompletas",
                    len(report["incomplete"]),
                    tom="amarelo" if report["incomplete"] else "cinza",
                ),
                ui.LinhaResumo(
                    "Para revisar", len(report["review"]), tom="amarelo" if report["review"] else "cinza"
                ),
                ui.LinhaResumo(
                    "Sem match", len(report["unmatched"]), tom="amarelo" if report["unmatched"] else "cinza"
                ),
                ui.LinhaResumo(
                    "Erros", len(report["failed"]), tom="vermelho" if report["failed"] else "cinza"
                ),
            ],
            conclusao=("Simulação concluída -- nada foi gravado." if dry else "Scan concluído."),
            status_conclusao="erro" if report["failed"] else "alterado",
            comando="tidal-dl scan" if dry else "",
            rotulo_comando="Para aplicar de verdade",
        )
    ]
    for item in report["incomplete"]:
        blocos.append(
            ap.bloco_item(
                ui.BlocoItem(
                    f"{item['artist']} - {item['title']}",
                    status="atencao",
                    detalhes=[("Resultado", "incompleto"), ("Pasta", item["folder"])],
                )
            )
        )
    for f in report["failed"]:
        blocos.append(
            ap.bloco_item(
                ui.BlocoItem(
                    f["folder"],
                    status="erro",
                    detalhes=[("Erro", f["error"])],
                )
            )
        )
    ap.emitir(*blocos)

    if report["review"] and not dry and _interactive() and not getattr(args, "no_review", False):
        await _review_loop(lib, report, sentinel=not getattr(args, "no_sentinel", False))

    json_path = getattr(args, "json", None)
    if json_path:
        # Serializar/gravar relatório grande fora do laço (pool scan).
        from tidal_dl.auxiliares import executores

        await executores.rodar("scan", _gravar_relatorio_json, json_path, report)
        ui.ok(f"Relatório salvo em {json_path}")
    elif report["review"] and not _interactive():
        ui.info("Dica: use --json ARQUIVO para salvar os itens de revisão.")
    # Pasta que falhou na varredura não é sucesso: script/cron que roda o
    # scan precisa enxergar a falha no código de saída.
    return 1 if report["failed"] else 0


async def _review_loop(lib: LibraryDB, report: dict, *, sentinel: bool) -> None:
    ap = ui.apresentacao()
    ap.emitir(
        ap.painel(
            "REVISÃO MANUAL",
            pares=[
                ("Pastas para revisar", len(report["review"])),
                ("Como responder", "número = confirmar candidato · s = pular · q = sair da revisão"),
            ],
        )
    )
    for n, item in enumerate(report["review"], start=1):
        ap.emitir(
            ap.bloco_item(
                ui.BlocoItem(
                    item["folder"],
                    status="atencao",
                    indice=(n, len(report["review"])),
                    detalhes=[
                        (
                            "Local",
                            f"{item['local_artist'] or '?'} - "
                            f"{item['local_album']} "
                            f"({item['local_track_count']} faixas)",
                        ),
                        *(
                            (f"Candidato {i}", f"{c['artist']} - {c['title']}  [{c['reason']}]")
                            for i, c in enumerate(item["candidates"], start=1)
                        ),
                    ],
                )
            )
        )
        while True:
            ans = await _ask("  > ")
            if ans in ("q", "quit", "sair"):
                return
            if ans in ("", "s", "skip", "pular"):
                break
            if ans.isdigit() and 1 <= int(ans) <= len(item["candidates"]):
                cand = item["candidates"][int(ans) - 1]
                await asyncio.to_thread(
                    apply_review_choice, lib, item, cand["album_id"], sentinel_enabled=sentinel
                )
                ui.ok(f"Marcado: {cand['artist']} - {cand['title']}")
                break
            ui.warn("Opção inválida.")


# ---------------------------------------------------------------------------
# library
# ---------------------------------------------------------------------------


class _ReadOnlyLibraryIndex:
    """Adapter de catálogo SQLite que nunca inicializa nem migra o banco."""

    def __init__(self, path: str) -> None:
        self.path = os.path.abspath(path)

    def get_all_albums_for_index(self, source: Optional[str] = None) -> list[dict[str, Any]]:
        uri = Path(self.path).as_uri() + "?mode=ro"
        connection = sqlite3.connect(uri, uri=True)
        connection.row_factory = sqlite3.Row
        try:
            query = "SELECT * FROM albums"
            params: tuple[str, ...] = ()
            if source:
                query += " WHERE source=?"
                params = (source,)
            query += " ORDER BY artist COLLATE NOCASE, title COLLATE NOCASE"
            return [dict(row) for row in connection.execute(query, params).fetchall()]
        finally:
            connection.close()


async def _library_review(
    args: Any,
    *,
    directory: str,
    lib: Optional[LibraryDB] = None,
) -> int:
    """Auditoria local somente leitura; a única saída escrita é o relatório pedido."""
    root = os.path.abspath(os.path.expanduser(getattr(args, "TARGET", None) or directory))
    if not os.path.isdir(root):
        ui.error(f"Pasta não encontrada: {root}")
        return 1

    from tidal_dl.biblioteca import library_cleanup, library_report

    # Inventário único: relatório, temporários, pastas vazias e
    # duplicatas saem do mesmo walk (antes até 4 walks locais; o
    # catálogo do núcleo mantém o dele, sem API p/ injetar).
    from tidal_dl.biblioteca.inventario import levantar

    inventario = await asyncio.to_thread(levantar, root)
    records = await asyncio.to_thread(library_report.scan_directory, root, None, inventario.audios)
    if not records:
        ui.warn("Nenhum arquivo .flac/.mp3/.m4a encontrado na pasta.")
        return 1

    stale = library_cleanup.temporarios_abandonados(root, dry_run=True, inventario=inventario)
    empty = library_cleanup.pastas_vazias(root, frozenset(stale), inventario=inventario)
    extras: dict[str, Any] = {
        "temporarios_abandonados": [os.path.relpath(p, root) for p in stale],
        "pastas_vazias": [os.path.relpath(p, root) for p in empty],
    }

    if getattr(args, "duplicates", False):
        from tidal_dl.biblioteca.duplicates_cmd import find_duplicate_tracks

        groups = await find_duplicate_tracks(root, arquivos=inventario.audios_sem())
        extras["duplicatas"] = [[os.path.relpath(path, root) for path in paths] for paths in groups.values()]

    if getattr(args, "catalog", False):
        path = lib.path if lib is not None else library_db_path()
        catalog = _ReadOnlyLibraryIndex(path) if os.path.isfile(path) else None
        if catalog is None:
            extras["catalogo"] = {"status": "catalogo_local_ausente"}
        else:
            try:
                result = await run_scan(
                    cast(LibraryDB, catalog),
                    root,
                    apply=False,
                    sentinel_enabled=False,
                    adopt_unknown=False,
                    rescan=True,
                    max_depth=4,
                    fuzzy_threshold=0.85,
                )
            except sqlite3.Error as exc:
                extras["catalogo"] = {"status": f"erro_de_leitura: {exc}"}
            else:
                extras["catalogo"] = {
                    "pastas_analisadas": result.get("scanned", 0),
                    "correspondencias": len(result.get("auto_matched", [])),
                    "adotadas": len(result.get("adopted", [])),
                    "para_revisar": len(result.get("review", [])),
                    "sem_correspondencia": len(result.get("unmatched", [])),
                    "incompletas": len(result.get("incomplete", [])),
                }

    summary = library_report.summarize(records)
    destination = getattr(args, "report", None)
    if destination:
        try:
            written = await asyncio.to_thread(
                library_report.write_report,
                records,
                destination,
                root,
                extras,
                overwrite=False,
            )
        except FileExistsError:
            ui.error(f"Relatório já existe; nada foi sobrescrito: {destination}")
            return 1
        except OSError as exc:
            ui.error(f"Não foi possível gravar o relatório: {exc}")
            return 1
        extras["relatorio"] = written

    payload = {
        "pasta": root,
        "arquivos_analisados": summary["total"],
        "arquivos_com_problemas": summary["with_issues"],
        "problemas": dict(summary["per_issue"]),
        "faixas": [
            {
                "arquivo": os.path.relpath(record["path"], root),
                "artista": record["artist"],
                "album": record["album"],
                "titulo": record["title"],
                "problemas": record["issues"],
            }
            for record in records
            if record["issues"]
        ],
        **extras,
    }
    if getattr(args, "json", False):
        ui.emit_json(payload)
        return 0

    painel = ui.Painel("REVISÃO DA BIBLIOTECA (SÓ LEITURA)")
    painel.kv("Pasta", root)
    painel.kv("Arquivos analisados", summary["total"])
    painel.kv("Com problemas", summary["with_issues"])
    for code, count in summary["per_issue"].most_common():
        painel.kv(library_report.ISSUES[code][0], count)
    painel.kv("Temporários antigos (mantidos)", len(stale))
    painel.kv("Pastas vazias (mantidas)", len(empty))
    if "duplicatas" in extras:
        painel.kv("Grupos de duplicatas", len(extras["duplicatas"]))
    if "catalogo" in extras:
        painel.kv(
            "Catálogo local",
            extras["catalogo"].get("status", "comparado sem gravar"),
        )
    if destination:
        painel.kv("Relatório", extras["relatorio"])
    painel.info("Nenhum áudio, tag, capa ou pasta foi alterado.")
    painel.emit()
    return 0


async def cmd_library(args: Any, *, directory: str, lib: Optional[LibraryDB] = None) -> int:
    action = getattr(args, "action", "status") or "status"
    como_json = bool(getattr(args, "json", False))

    if action == "review":
        return await _library_review(args, directory=directory, lib=lib)

    lib = lib or LibraryDB(library_db_path())
    if como_json and action in ("reset-stuck", "unmark"):
        ui.error(f"--json não se aplica a '{action}' (ele altera o catálogo).")
        return 2

    if action == "status":
        if como_json:
            ui.emit_json(
                {
                    "contagens": [
                        {"origem": r["source"], "estado": r["download_status"], "total": r["cnt"]}
                        for r in lib.status_counts()
                    ],
                    "presos": len(lib.stuck_albums()),
                    "completos_sem_pasta": len(lib.complete_without_folder()),
                }
            )
            return 0
        ap = ui.apresentacao()
        rows = lib.status_counts()
        if not rows:
            ap.emitir(
                ap.painel("BIBLIOTECA", pares=[("Catálogo", "vazio")]),
                ap.comando_sugerido(
                    "tidal-dl sync-favorites",
                    rotulo="Para povoar o catálogo",
                ),
            )
            return 0
        stuck = lib.stuck_albums()
        nofolder = lib.complete_without_folder()
        pares_status: list = [(f"{r['source']} / {r['download_status']}", r["cnt"]) for r in rows]
        if stuck:
            pares_status.append(
                (
                    "Presos",
                    f"{len(stuck)} álbum(ns) em queued/downloading (resto de uma execução interrompida)",
                )
            )
        if nofolder:
            pares_status.append(
                (
                    "Sem pasta",
                    f"{len(nofolder)} álbum(ns) 'complete' sem pasta registrada",
                )
            )
        blocos_status: list = [ap.painel("BIBLIOTECA", pares=pares_status)]
        if stuck:
            blocos_status.append(
                ap.comando_sugerido(
                    "tidal-dl library reset-stuck",
                    rotulo="Para devolver os presos a not_downloaded",
                )
            )
        ap.emitir(*blocos_status)
        return 0

    if action in ("missing", "list"):
        albums = lib.get_albums(include_removed=(action == "list"))
        if action == "missing":
            albums = [a for a in albums if a["download_status"] != "complete"]
        limit = getattr(args, "limit", None)
        if limit:
            albums = albums[: int(limit)]
        if como_json:
            ui.emit_json(
                [
                    {
                        "id": a["source_album_id"],
                        "artista": a["artist"],
                        "titulo": a["title"],
                        "estado": a["download_status"],
                        "bit_depth": a.get("bit_depth"),
                        "sample_rate": a.get("sample_rate"),
                        "removido_da_conta": bool(a["removed_from_service"]),
                    }
                    for a in albums
                ]
            )
            return 0
        if not albums:
            ui.ok("Nada para listar.")
            return 0
        for a in albums:
            extra = " (removido da conta)" if a["removed_from_service"] else ""
            ui.emit_always(
                f"{a['download_status']:<14} {a['source_album_id']:<16} {_label(a)} {_fmt_quality(a)}{extra}"
            )
        ui.info(f"\n{len(albums)} álbum(ns).")
        return 0

    if action == "history":
        hist = lib.get_sync_history(SOURCE, limit=int(getattr(args, "limit", None) or 10))
        if como_json:
            ui.emit_json(
                [
                    {
                        "id": h["id"],
                        "inicio": h["started_at"],
                        "estado": h["status"],
                        "achados": h["albums_found"],
                        "novos": h["albums_new"],
                        "removidos": h["albums_removed"],
                        "baixados": h["albums_downloaded"],
                    }
                    for h in hist
                ]
            )
            return 0
        if not hist:
            ui.info("Nenhuma sincronização registrada.")
        for h in hist:
            ui.emit_always(
                f"#{h['id']:<4} {h['started_at']}  {h['status']:<11} "
                f"achados={h['albums_found']} novos={h['albums_new']} "
                f"removidos={h['albums_removed']} baixados={h['albums_downloaded']}"
            )
        return 0

    if action == "reset-stuck":
        n = lib.reset_stuck()
        ui.ok(f"{n} álbum(ns) devolvidos a not_downloaded.")
        return 0

    if action == "reconcile":
        root = os.path.expanduser(getattr(args, "TARGET", None) or directory)
        rep = await asyncio.to_thread(
            reconcile_sentinels,
            lib,
            root,
            apply=not getattr(args, "dry_run", False),
            fix_missing=bool(getattr(args, "fix", False)),
        )
        if como_json:
            ui.emit_json(
                {
                    "sentinelas_vistas": rep["scanned"],
                    "reconciliadas": len(rep["reconciled"]),
                    "invalidas": rep["invalid"],
                    "sem_pasta": rep["missing_on_disk"],
                }
            )
            return 1 if rep["invalid"] else 0
        ap = ui.apresentacao()
        blocos: list = [
            ap.painel(
                "RECONCILIAÇÃO",
                pares=[
                    ("Sentinelas vistas", rep["scanned"]),
                    ("Reconciliadas", len(rep["reconciled"])),
                    ("Inválidas", len(rep["invalid"])),
                    ("No catálogo, mas sem pasta", len(rep["missing_on_disk"])),
                ],
            )
        ]
        for i in rep["invalid"]:
            blocos.append(
                ap.bloco_item(
                    ui.BlocoItem(
                        i["folder"],
                        status="erro",
                        detalhes=[("Erro", i["error"])],
                    )
                )
            )
        for m in rep["missing_on_disk"]:
            blocos.append(
                ap.bloco_item(
                    ui.BlocoItem(
                        f"{m['artist']} - {m['title']}",
                        status="atencao",
                        detalhes=[("Resultado", "sumiu do disco"), ("Pasta", m["folder"] or "sem pasta")],
                    )
                )
            )
        if rep["missing_on_disk"] and not getattr(args, "fix", False):
            blocos.append(
                ap.comando_sugerido(
                    "tidal-dl library reconcile --fix",
                    rotulo="Para devolvê-los a not_downloaded",
                )
            )
        ap.emitir(*blocos)
        return 1 if rep["invalid"] else 0
    if action == "unmark":
        ident = getattr(args, "TARGET", None)
        album = lib.get_album_by_source_id(SOURCE, ident) if ident else None
        if album is None:
            ui.error("Informe o ID do álbum Tidal: tidal-dl library unmark <ID>")
            return 1
        unmark_album_downloaded(lib, album["id"])
        ui.ok(f"Desmarcado: {_label(album)}")
        return 0

    ui.error(f"Ação desconhecida: {action}")
    return 2


# ---------------------------------------------------------------------------
# sync-favorites
# ---------------------------------------------------------------------------


async def cmd_sync_favorites(
    args: Any,
    tidal: Any,
    *,
    lib: Optional[LibraryDB] = None,
    sleep=asyncio.sleep,
) -> int:
    # O parser já recusa --limit/--every inválidos (código 2); esta
    # conferência cobre quem chama cmd_sync_favorites direto (testes,
    # biblioteca) -- 0/negativo nunca vira "sem limite" em silêncio.
    limite = getattr(args, "limit", None)
    if limite is not None and int(limite) < 1:
        ui.error(f"--limit precisa ser pelo menos 1 (recebido: {limite}).")
        return 2
    every = getattr(args, "every", None)
    if every is not None and int(every) < 1:
        ui.error(f"--every precisa ser pelo menos 1 (recebido: {every}).")
        return 2
    lib = lib or LibraryDB(library_db_path())
    download_new = bool(getattr(args, "download_new", False))
    download_missing = bool(getattr(args, "download_missing", False))
    dry = bool(getattr(args, "dry_run", False))
    auto_yes = bool(getattr(args, "yes", False))
    watch = getattr(args, "every", None)

    async def download_fn(album_id: str) -> bool:
        # Defesa além do parser (que não expõe --so-videos aqui): quem
        # chama direto com a flag ligada nas settings baixaria só os
        # clipes e o álbum entraria como completo no catálogo, sem as
        # músicas. A sincronização sempre baixa o álbum de áudio.
        settings = getattr(tidal, "settings", None)
        so_videos = bool(getattr(settings, "so_videos", False))
        if so_videos and settings is not None:
            settings.so_videos = False
        try:
            return bool(await tidal.download_from_id(album_id, "album"))
        finally:
            if so_videos and settings is not None:
                settings.so_videos = True

    async def confirm(targets: list[dict]) -> bool:
        ui.warn(f"{len(targets)} álbum(ns) serão baixados.")
        if auto_yes or watch or not _interactive():
            return True
        return (await _ask("  Continuar? [s/N] ")) in ("s", "sim", "y", "yes")

    def progress(i, total, album):
        ui.step(f"[{i}/{total}] {_label(album)}")

    downloads_db = getattr(tidal, "downloads_db", None)
    sentinel_enabled = getattr(getattr(tidal, "settings", None), "write_sentinel", True)

    async def once() -> int:
        try:
            res = await run_sync(
                lib,
                tidal.api,
                download_new=download_new,
                download_missing=download_missing,
                download_fn=download_fn,
                downloads_db=downloads_db,
                sentinel_enabled=sentinel_enabled,
                limit=getattr(args, "limit", None),
                dry_run=dry,
                progress=progress,
                confirm=confirm,
            )
        except FavoritesFetchError as exc:
            ui.error(str(exc))
            return 1
        r = res["refresh"]
        ap = ui.apresentacao()
        blocos: list = [
            ap.painel(
                "SINCRONIZAÇÃO DE FAVORITOS",
                pares=[
                    ("Total de favoritos na conta", r["total"]),
                    ("Novos adicionados nesta sync", r["new"]),
                    (
                        "Removidos da conta Tidal",
                        r["removed"] if r["complete"] else "n/d (paginação incompleta)",
                    ),
                ],
            )
        ]
        if r["new_albums"]:
            blocos.append(
                ap.painel(
                    f"ÁLBUNS NOVOS ADICIONADOS ({len(r['new_albums'])})",
                    linhas=[f"✔ {_label(a)}" for a in r["new_albums"][:20]],
                )
            )
        if r["removed_albums"]:
            blocos.append(
                ap.painel(
                    f"ÁLBUNS REMOVIDOS ({len(r['removed_albums'])})",
                    linhas=[f"✕ {_label(a)}" for a in r["removed_albums"][:20]],
                )
            )
        if res["targets"]:
            blocos.append(
                ap.painel(
                    "RESUMO DO DOWNLOAD",
                    pares=[
                        ("Baixados com sucesso", res["download"]["downloaded"]),
                        ("Falhas", res["download"]["failed"]),
                    ],
                )
            )
        if dry:
            blocos.append(ap.conclusao("Simulação: nada foi gravado.", status="info"))
        ap.emitir(*blocos)
        if res.get("cancelled"):
            # Cancelar na confirmação não é sucesso (mesma regra do
            # sync-playlist/import/busca): nada do pedido foi baixado.
            ui.warn("Sincronização cancelada pelo usuário.")
            return 1
        return 1 if res["download"]["failed"] else 0

    if not watch:
        return await once()

    minutes = max(1, int(watch))
    ui.info(f"Modo contínuo (--every): sincronizando a cada {minutes} min. CTRL+C para sair.")
    while True:
        await once()
        # Espera conhecida do modo contínuo: avisa com contagem, sem
        # permanente (esperar é o desenho do --every).
        from tidal_dl.auxiliares.demora import vigia_padrao, vigiar_async

        async with vigiar_async(
            "aguardando a próxima sincronização",
            motivo="pausa",
            espera_conhecida=float(minutes * 60),
            aguardando_usuario=True,
        ) as espera_demora:
            if sleep is asyncio.sleep:
                await vigia_padrao().dormir_async(float(minutes * 60), espera_demora)
            else:
                await sleep(minutes * 60)
