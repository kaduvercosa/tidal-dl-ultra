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
import sys
from typing import Any, Optional

from tidal_dl import ui
from tidal_dl.favorites_sync import SOURCE, FavoritesFetchError, run_sync
from tidal_dl.library_db import LibraryDB
from tidal_dl.library_scan import (
    apply_review_choice,
    reconcile_sentinels,
    run_scan,
    unmark_album_downloaded,
)


def library_db_path(config_path: Optional[str] = None) -> str:
    """``library.db`` mora ao lado do config.ini (``$CONFIG_DIR/tidal-dl``)."""
    if config_path is None:
        from tidal_dl.utils import get_config_paths

        return get_config_paths()["library_db"]
    return os.path.join(config_path, "library.db")


def _label(a: dict) -> str:
    return f"{a['artist']} - {a['title']}"


def _fmt_quality(a: dict) -> str:
    bd, sr = a.get("bit_depth"), a.get("sample_rate")
    if not bd:
        return ""
    return f"{bd}bit/{float(sr):g}kHz" if sr else f"{bd}bit"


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
        from tidal_dl import db as dbm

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
        with open(json_path, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2, default=str)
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


async def cmd_library(args: Any, *, directory: str, lib: Optional[LibraryDB] = None) -> int:
    lib = lib or LibraryDB(library_db_path())
    action = getattr(args, "action", "status") or "status"
    como_json = bool(getattr(args, "json", False))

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
        return bool(await tidal.download_from_id(album_id, "album"))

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
        await sleep(minutes * 60)
