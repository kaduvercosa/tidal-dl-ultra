"""Revisão manual de artistas seguidos (comando ``artists``).

Espelha o ``artist_review.py`` do qobuz-dl-ultra: sincroniza os artistas
favoritados e as discografias no ``library.db`` (schema v6 do ultra-core,
tabelas ``followed_artists``/``artist_releases`` já compartilhadas) e deixa
marcar o que já foi conferido no Tidal, em ordem alfabética ou por sorteio.
A checklist do Apple Notas (``- [x] Nome - [TIDAL_ID:123] - URL``) espelha
os estados no banco local, igual ao irmão (lá o marcador é ``QOBUZ_ID``).

Divergências que a plataforma impõe (registradas no SKILL.md):

- **Sem playlist de controle.** No qobuz, confirmar um artista garante uma
  playlist vazia em MAIÚSCULAS na conta (e existe
  ``--criar-playlist-vazia``). O cliente/API do Tidal usado aqui não tem
  endpoint de criar playlist e endpoint não se inventa: confirmar grava só
  a conferência no banco local.
- **Sem a tela com checkbox** (``artist_checklist.py`` do qobuz, ~1250
  linhas de prompt_toolkit sem equivalente no ultra-core): vale o prompt de
  texto, que no qobuz é o caminho de reserva (``m 1,3`` confirma, ``o N``
  abre o perfil, ``q`` sai).
- Discografia = ``artists/{id}/albums`` + o filtro ``EPSANDSINGLES`` (duas
  consultas por artista; no qobuz uma só traz tudo).

Sem login quando nada precisa da API: ``--sem-sincronizar`` e
``--sincronizar-checklist`` sem ``--atualizar-seguidos`` rodam só com o
banco local (a API é pedida sob demanda via ``obter_api``).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
import shlex
import sys
import webbrowser
from typing import Any, Callable, Optional

from tidal_dl import ui
from tidal_dl.library_db import LibraryDB

SOURCE = "tidal"
PAGE_SIZE = 100  # máximo por página da API v1 (ver api.PAGE)

logger = logging.getLogger(__name__)


def profile_url(artist_id: Any) -> str:
    return f"https://tidal.com/browse/artist/{artist_id}"


def _read_checklist(path: str) -> str:
    with open(path, encoding="utf-8-sig") as handle:
        return handle.read()


def parse_notes_checklist(text: str, *, allow_empty: bool = False) -> list[dict]:
    """Parseia itens do Apple Notas: ``- [x] Nome - [TIDAL_ID:123] - URL``.

    Linhas sem checkbox/TIDAL_ID são ignoradas; IDs duplicados com estados
    conflitantes são rejeitados para evitar uma sincronização ambígua.
    """
    parsed: dict[str, dict] = {}
    pattern = re.compile(
        r"^\s*-\s*\[([ xX])\]\s*(.*?)\s*-\s*"
        r"\[TIDAL_ID:(\d+)\](?:\s*-\s*(https?://\S+))?\s*$"
    )
    for line_number, line in enumerate(text.splitlines(), start=1):
        match = pattern.match(line)
        if not match:
            continue
        marker, name, artist_id, url = match.groups()
        artist_id = str(int(artist_id))
        item = {
            "source_artist_id": artist_id,
            "name": name.strip(),
            "verified": marker.lower() == "x",
            "url": url or profile_url(artist_id),
            "line": line_number,
        }
        previous = parsed.get(artist_id)
        if previous and previous["verified"] != item["verified"]:
            raise ValueError(
                f"TIDAL_ID {artist_id} aparece marcado e desmarcado "
                f"nas linhas {previous['line']} e {line_number}"
            )
        parsed[artist_id] = item
    if not parsed and not allow_empty:
        raise ValueError(
            "nenhum item válido com [TIDAL_ID:...] foi encontrado na checklist"
        )
    return list(parsed.values())


def _note_line(artist: dict, verified: bool) -> str:
    """Linha da Nota para um artista: ``- [x] Nome - [TIDAL_ID:1] - URL``."""
    artist_id = str(artist["source_artist_id"])
    name = str(artist.get("name") or "Unknown")
    return f"- [{'x' if verified else ' '}] {name} - [TIDAL_ID:{artist_id}] - {profile_url(artist_id)}"


def _normalize_name(name: Any) -> str:
    """Nome sem diferença de caixa/espaços, para comparar com a Nota."""
    return " ".join(str(name or "").split()).casefold()


def compute_new_followed_missing(
    tidal_artists: list[dict], note_items: list[dict]
) -> list[dict]:
    """Artistas que estão no Tidal mas não constam na Nota.

    Compara por ``TIDAL_ID`` e, como reforço, pelo nome normalizado. Cada
    item traz a ``line`` pronta para colar na Nota, em ordem alfabética.
    """
    note_ids = {str(item["source_artist_id"]) for item in note_items}
    note_names = {_normalize_name(item.get("name")) for item in note_items}
    found: list[dict] = []
    seen: set[str] = set()
    for artist in tidal_artists:
        artist_id = str(artist["source_artist_id"])
        name = str(artist.get("name") or "Unknown")
        if artist_id in seen or artist_id in note_ids:
            continue
        if _normalize_name(name) in note_names:
            continue
        seen.add(artist_id)
        found.append(
            {
                "source_artist_id": artist_id,
                "name": name,
                "verified": False,
                "line": _note_line(
                    {"source_artist_id": artist_id, "name": name}, False
                ),
            }
        )
    found.sort(key=lambda row: row["name"].casefold())
    return found


async def sync_notes_checklist(
    text: str,
    lib: LibraryDB,
    *,
    source: str = SOURCE,
    mirror: bool = False,
    allow_empty: bool = False,
) -> dict:
    """Traz para o banco local o que foi marcado na checklist do Apple Notas.

    Mesma regra do qobuz: conferido = tem data de conferência E nenhum
    lançamento novo pendente. Por padrão só MARCA; com ``mirror=True`` a
    Nota manda e quem está desmarcado nela é reaberto. ``[x]`` de quem
    ganhou lançamento novo não é remarcado (vai em ``needs_review``).
    ``missing`` traz as linhas, prontas para colar na Nota, dos seguidos
    que ainda não estão nela. Não acessa a API do Tidal; IDs fora da lista
    local de seguidos vão em ``unknown`` e são ignorados.
    """
    items = parse_notes_checklist(text, allow_empty=allow_empty)
    followed = await asyncio.to_thread(lib.get_followed_artists, source)
    by_id = {str(row["source_artist_id"]): row for row in followed}
    marked: list[dict] = []
    unmarked: list[dict] = []
    unchanged: list[dict] = []
    unknown: list[dict] = []
    verified: list[dict] = []
    pending: list[dict] = []
    kept_verified: list[dict] = []
    needs_review: list[dict] = []
    for item in items:
        artist_id = item["source_artist_id"]
        artist = by_id.get(artist_id)
        if artist is None:
            unknown.append(item)
            continue
        new_count = int(artist.get("pending_count") or 0)
        item = {**item, "pending_count": new_count}
        reviewed = bool(artist.get("last_reviewed_at"))
        if item["verified"]:
            if not reviewed:
                ok = await asyncio.to_thread(
                    lib.mark_artist_reviewed, source, artist_id
                )
                if not ok:
                    unknown.append(item)
                    continue
                marked.append(item)
                verified.append(item)
            elif new_count:
                needs_review.append(item)
                unchanged.append(item)
                pending.append(item)
            else:
                unchanged.append(item)
                verified.append(item)
        elif reviewed and not new_count:
            if mirror:
                ok = await asyncio.to_thread(
                    lib.unmark_artist_reviewed, source, artist_id
                )
                if not ok:
                    unknown.append(item)
                    continue
                unmarked.append(item)
                pending.append(item)
            else:
                kept_verified.append(item)
                unchanged.append(item)
                verified.append(item)
        else:
            unchanged.append(item)
            pending.append(item)
    in_note = {item["source_artist_id"] for item in items}
    missing: list[dict[str, Any]] = []
    for artist_id, row in by_id.items():
        if artist_id in in_note:
            continue
        is_done = bool(row.get("last_reviewed_at")) and not int(
            row.get("pending_count") or 0
        )
        missing.append(
            {
                "source_artist_id": artist_id,
                "name": str(row.get("name") or "Unknown"),
                "verified": is_done,
                "line": _note_line(row, is_done),
            }
        )
    missing.sort(key=lambda row: row["name"].casefold())
    return {
        "ok": True,
        "mirror": mirror,
        "parsed": len(items),
        "verified": verified,
        "pending": pending,
        "marked": marked,
        "unmarked": unmarked,
        "unchanged": unchanged,
        "unknown": unknown,
        "kept_verified": kept_verified,
        "needs_review": needs_review,
        "missing": missing,
        # Sem playlist de controle no Tidal (ver docstring do módulo); a
        # chave fica para o JSON ter a mesma forma do qobuz.
        "playlists_created": 0,
    }


def _artist_data(item: Any) -> Optional[dict]:
    """Normaliza um artista do endpoint de favoritos (``{item: {...}}``)."""
    if not isinstance(item, dict):
        return None
    inner = item.get("item")
    artist: dict = inner if isinstance(inner, dict) else item
    nested = artist.get("artist")
    if isinstance(nested, dict):
        artist = nested
    artist_id = artist.get("id")
    if artist_id in (None, ""):
        return None
    return {
        "source_artist_id": str(artist_id),
        "name": str(artist.get("name") or "Unknown"),
    }


def _release_data(album: Any) -> Optional[dict]:
    """Lançamento a partir do ``Album`` do modelo (ou dict cru da API)."""
    if isinstance(album, dict):
        if album.get("id") in (None, ""):
            return None
        return {
            "source_release_id": str(album["id"]),
            "title": str(album.get("title") or "Unknown"),
            "release_date": str(album.get("releaseDate") or "")[:10] or None,
            "release_type": str(album.get("type") or "") or None,
        }
    if not getattr(album, "id", None):
        return None
    return {
        "source_release_id": str(album.id),
        "title": str(getattr(album, "full_title", "") or "Unknown"),
        "release_date": str(getattr(album, "release_date", "") or "")[:10] or None,
        "release_type": str(getattr(album, "release_type", "") or "") or None,
    }


async def fetch_followed_artists(api: Any) -> list[dict]:
    """Busca e normaliza os artistas seguidos, sem consultar discografias.

    Paginação estrita: se a API anuncia um total e entrega menos, levanta
    erro em vez de sincronizar uma lista parcial (que marcaria o resto
    como "deixou de seguir" no catálogo).
    """
    items: list[dict] = []
    total: Optional[int] = None
    offset = 0
    while True:
        page = await api.favorite_artists_page(limit=PAGE_SIZE, offset=offset)
        if total is None and page.total:
            total = page.total
        items.extend(page.items)
        if not page.items:
            break
        if total is not None and len(items) >= total:
            break
        if len(page.items) < PAGE_SIZE and total is None:
            break
        offset += len(page.items)
    if total is not None and len(items) < total:
        raise RuntimeError(
            f"lista de artistas incompleta: {len(items)} de {total} recebidos"
        )
    artists: list[dict] = []
    invalid = 0
    seen: set[str] = set()
    for item in items:
        artist = _artist_data(item)
        if artist is None:
            invalid += 1
            continue
        if artist["source_artist_id"] not in seen:
            seen.add(artist["source_artist_id"])
            artists.append(artist)
    if invalid:
        raise RuntimeError(
            f"resposta de favoritos contém {invalid} artista(s) sem ID; "
            "o catálogo não foi alterado"
        )
    return artists


async def refresh_artist_catalog(
    api: Any,
    lib: LibraryDB,
    *,
    progress: Optional[Callable[[str], None]] = None,
) -> dict:
    """Sincroniza favoritos de artistas e as discografias consultadas.

    Uma discografia que falhar não apaga lançamentos existentes nem
    atualiza a data de sincronização daquele artista (vai em ``failures``).
    """
    if progress:
        progress(
            "Consultando artistas seguidos no Tidal; a primeira resposta pode demorar..."
        )
    artists = await fetch_followed_artists(api)

    await asyncio.to_thread(lib.sync_followed_artists, SOURCE, artists)
    if progress:
        progress(
            f"{len(artists)} artista(s) encontrado(s); sincronizando discografias..."
        )
    releases_new = 0
    failures: list[dict] = []
    for index, artist in enumerate(artists, start=1):
        if progress:
            progress(
                f"Discografia {index}/{len(artists)}: {artist['name']} "
                "(a consulta pode levar alguns segundos)..."
            )
        try:
            albums = await api.get_artist_albums(artist["source_artist_id"])
            extras = await api.get_artist_albums(
                artist["source_artist_id"], eps_and_singles=True
            )
            releases: list[dict] = []
            seen: set[str] = set()
            for album in [*albums, *extras]:
                parsed = _release_data(album)
                if parsed is None or parsed["source_release_id"] in seen:
                    continue
                seen.add(parsed["source_release_id"])
                releases.append(parsed)
            new_count = await asyncio.to_thread(
                lib.record_artist_releases,
                SOURCE,
                artist["source_artist_id"],
                releases,
            )
            releases_new += new_count
        except Exception as exc:
            logger.warning(
                "Não foi possível atualizar a discografia de %s (%s): %s",
                artist["name"],
                artist["source_artist_id"],
                exc,
            )
            failures.append(
                {
                    "artist_id": artist["source_artist_id"],
                    "name": artist["name"],
                    "error": str(exc),
                }
            )
    return {
        "artists": len(artists),
        "releases_new": releases_new,
        "failures": failures,
    }


def _status(artist: dict) -> str:
    cutoff = artist.get("last_reviewed_at") or artist.get("tracking_since_at")
    cutoff_date = str(cutoff or "")[:10]
    if int(artist.get("pending_count") or 0):
        since = f" desde {cutoff_date}" if cutoff_date else ""
        return f"[ ] NOVOS: {artist['pending_count']}{since}"
    if artist.get("last_reviewed_at"):
        reviewed_date = str(artist["last_reviewed_at"])[:10]
        return f"[x] CONFERIDO em {reviewed_date}"
    if cutoff_date:
        return f"[ ] NÃO VERIFICADO desde {cutoff_date}"
    return "[ ] NÃO VERIFICADO"


def _open_profile_url(url: str) -> bool:
    """Abre um perfil; no a-Shell, delega ao comando nativo ``open``."""
    try:
        if sys.platform == "ios":
            return os.system(f"open {shlex.quote(url)}") == 0
        return bool(webbrowser.open(url))
    except Exception:
        logger.exception("Não foi possível abrir o perfil Tidal: %s", url)
        return False


def _tabela(cabecalhos: list, linhas: list, larguras: list) -> list:
    """Tabela do desenho único (mesma do artists do qobuz), cabeçalho accent."""
    from ultra_core.ui.texto import alinhar, largura_celulas, truncar

    ap = ui.apresentacao()
    accent = ui.padrao.accent.escape
    reset = ui.c(ui.RESET)

    def borda(esq: str, meio: str, dir_: str) -> str:
        return esq + meio.join("─" * (w + 2) for w in larguras) + dir_

    def linha(celulas: list, estilos: list | None = None) -> str:
        partes = []
        for i, (celula, largura) in enumerate(zip(celulas, larguras)):
            texto = alinhar(truncar(str(celula), largura), largura)
            estilo = (estilos or [""] * len(celulas))[i]
            if estilo == "accent" and accent:
                texto = f"{accent}{texto}{reset}"
            elif estilo and ui.padrao.cor_ligada:
                texto = f"{ui.c(estilo)}{texto}{reset}"
            partes.append(f" {texto} ")
        return "│" + "│".join(partes) + "│"

    saida = [borda("┌", "┬", "┐"), linha(cabecalhos, ["accent"] * len(cabecalhos)),
             borda("├", "┼", "┤")]
    for celulas, estilos in linhas:
        saida.append(linha(celulas, estilos))
    saida.append(borda("└", "┴", "┘"))
    # A tabela inteira cabe na largura única; se não couber, o chamador
    # já dimensionou as colunas -- aqui só garante o teto visual.
    _ = (ap, largura_celulas)
    return saida


def _show_roster(artists: list[dict]) -> None:
    if not artists:
        ui.info("Nenhum artista seguido foi encontrado na conta Tidal.")
        return
    done = sum(
        1
        for artist in artists
        if artist.get("last_reviewed_at")
        and not int(artist.get("pending_count") or 0)
    )
    ap = ui.apresentacao()
    largura_nome = min(
        34, max(7, max(len(str(a["name"])) for a in artists))
    )
    linhas = []
    for artist in artists:
        pendentes = int(artist.get("pending_count") or 0)
        conferido = str(artist.get("last_reviewed_at") or "")[:10]
        if pendentes:
            status, estilo = "COM NOVOS", "33"
        elif conferido:
            status, estilo = "CONFERIDO", "32"
        else:
            status, estilo = "NÃO VERIFICADO", "90"
        linhas.append((
            [
                str(artist["name"]),
                str(pendentes) if pendentes else "-",
                status,
                conferido or "-",
            ],
            ["", "33" if pendentes else "", estilo, ""],
        ))
    tabela = _tabela(
        ["ARTISTA", "NOVOS", "STATUS", "CONFERIDO EM"],
        linhas,
        [largura_nome, 6, 14, 12],
    )
    numeradas = [
        tabela[0], tabela[1], tabela[2],
        *(
            f"{i:>2} {linha}" if i < 100 else linha
            for i, linha in enumerate(tabela[3:-1], start=1)
        ),
        "   " + tabela[-1],
    ]
    # Cabeçalho/bordas alinhados com a coluna do número.
    numeradas[0] = "   " + numeradas[0]
    numeradas[1] = "   " + numeradas[1]
    numeradas[2] = "   " + numeradas[2]
    ap.emitir(
        ap.titulo_secao(
            f"ARTISTAS SEGUIDOS · {done}/{len(artists)} conferidos"),
        numeradas,
        ap.texto("o N abre o perfil · m 1,3 confirma · q sai", recuo=0),
    )


def _show_artist(artist: dict, releases: list[dict]) -> None:
    ap = ui.apresentacao()
    blocos: list = [
        ap.titulo_secao("ARTISTA SORTEADO"),
        ap.pares([
            ("Artista", artist["name"]),
            ("Status", _status(artist)),
            ("Perfil", profile_url(artist["source_artist_id"])),
        ]),
    ]
    if releases:
        largura_titulo = min(
            49, max(10, max(len(str(r.get("title") or "")) for r in releases))
        )
        tabela = _tabela(
            ["LANÇAMENTO", "TIPO", "DATA"],
            [
                ([
                    str(r.get("title") or "Unknown"),
                    str(r.get("release_type") or "-"),
                    str(r.get("release_date") or "-")[:10],
                ], ["", "", ""])
                for r in releases
            ],
            [largura_titulo, 10, 10],
        )
        blocos.append(ap.titulo_secao("Lançamentos novos pendentes"))
        blocos.append(tabela)
    else:
        blocos.append(ap.conclusao(
            "Nenhum lançamento novo pendente.", status="info"))
    blocos.append(ap.texto("o abre o perfil · m confirma · v volta", recuo=0))
    ap.emitir(*blocos)


async def confirm_artists(
    artists: list[dict], lib: LibraryDB, *, source: str = SOURCE
) -> dict:
    """Confirma artistas: grava a conferência no banco local.

    No qobuz isto também garante a playlist de controle na conta; aqui não
    há endpoint de criar playlist no cliente, então só o estado local muda
    (ver docstring do módulo).
    """
    confirmed: list[dict] = []
    failed: list[dict] = []
    for artist in artists:
        ok = await asyncio.to_thread(
            lib.mark_artist_reviewed, source, artist["source_artist_id"]
        )
        if ok:
            confirmed.append(artist)
        else:
            failed.append(
                {"artist": artist, "error": "o artista não consta mais como seguido"}
            )
    return {"confirmed": confirmed, "failed": failed}


def _report(result: dict) -> None:
    if result["confirmed"]:
        ui.ok(f"Conferidos: {len(result['confirmed'])}.")
    for item in result["failed"]:
        ui.warn(f"{item['artist']['name']}: {item['error']}.")


async def _review_one(
    artist: dict,
    lib: LibraryDB,
    session: Any,
    *,
    source: str = SOURCE,
    url_opener: Callable[[str], bool] = _open_profile_url,
) -> bool | None:
    """True = conferido; False = voltou/cancelou; None = falhou ao confirmar."""
    releases = await asyncio.to_thread(
        lib.get_artist_releases,
        source,
        artist["source_artist_id"],
        pending_only=True,
    )
    _show_artist(artist, releases)
    url = profile_url(artist["source_artist_id"])
    while True:
        try:
            answer = (await session.prompt_async("Sua escolha: ")).strip().casefold()
        except (EOFError, KeyboardInterrupt):
            return False
        if answer in {"o", "abrir"}:
            opened = await asyncio.to_thread(url_opener, url)
            if opened:
                ui.ok(f"Perfil aberto: {artist['name']}.")
            else:
                ui.warn(f"Não foi possível abrir o perfil: {url}")
            continue
        if answer in {"m", "marcar", "s", "sim", "r", "revisado"}:
            result = await confirm_artists([artist], lib, source=source)
            if result["confirmed"]:
                ui.ok(f"Conferido: {artist['name']}.")
                return True
            ui.warn(f"Não foi possível confirmar: {result['failed'][0]['error']}.")
            return None
        if answer in {"v", "voltar", "q", "sair"}:
            return False
        ui.warn("Escolha o, m ou v.")


async def cmd_artist_review(
    arguments: Any,
    api: Any = None,
    *,
    obter_api: Optional[Callable[[], Any]] = None,
    lib: Optional[LibraryDB] = None,
    library_db: Optional[str] = None,
    config_dir: Optional[str] = None,
    session: Any = None,
    chooser: Callable[[list[dict]], dict] = random.choice,
    url_opener: Optional[Callable[[str], bool]] = None,
) -> int:
    """Executa os modos alfabético/sorteio, o ``--json`` e a checklist.

    A API só é pedida (``api`` direto ou ``obter_api()``) quando o modo
    precisa dela; ``--sem-sincronizar`` e a checklist sem
    ``--atualizar-seguidos`` rodam só com o banco local, sem login.
    """
    if lib is None:
        if not library_db:
            raise ValueError("informe lib ou library_db")
        lib = LibraryDB(library_db)

    async def _api() -> Any:
        nonlocal api
        if api is None:
            if obter_api is None:
                raise RuntimeError(
                    "este modo precisa de login no Tidal (rode `tidal-dl login`)"
                )
            api = await obter_api()
        return api

    checklist_option = getattr(arguments, "sincronizar_checklist", False)
    if checklist_option:
        try:
            if isinstance(checklist_option, (str, os.PathLike)):
                checklist_path = os.path.expanduser(os.fspath(checklist_option))
            else:
                if not config_dir:
                    raise RuntimeError(
                        "não foi possível determinar a pasta do config.ini"
                    )
                checklist_path = os.path.join(
                    os.path.abspath(os.path.expanduser(config_dir)),
                    "tracklist-artists.txt",
                )
            checklist_missing = not os.path.isfile(checklist_path)
            if checklist_missing:
                if not getattr(arguments, "atualizar_seguidos", False):
                    raise FileNotFoundError(
                        f"checklist não encontrada: {checklist_path}. "
                        "Use --atualizar-seguidos para inicializar a consulta."
                    )
                checklist_text = ""
            else:
                checklist_text = await asyncio.to_thread(
                    _read_checklist, checklist_path
                )

            followed_now: list[dict] = []
            if getattr(arguments, "atualizar_seguidos", False):
                followed_now = await fetch_followed_artists(await _api())
                await asyncio.to_thread(lib.sync_followed_artists, SOURCE, followed_now)

            allow_empty_note = checklist_missing or bool(
                getattr(arguments, "atualizar_seguidos", False)
            )
            result = await sync_notes_checklist(
                checklist_text,
                lib,
                mirror=bool(getattr(arguments, "espelhar", False)),
                allow_empty=allow_empty_note,
            )
            note_items = parse_notes_checklist(
                checklist_text, allow_empty=allow_empty_note
            )
            tidal_artists = followed_now or [
                {"source_artist_id": row["source_artist_id"], "name": row["name"]}
                for row in result["missing"]
            ]
            result["new_followed_missing"] = compute_new_followed_missing(
                tidal_artists, note_items
            )
            ui.emit_always(json.dumps(result, ensure_ascii=False))
            return 0 if result["ok"] else 1
        except Exception as exc:
            ui.emit_always(
                json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)
            )
            return 1

    if getattr(arguments, "json", False):
        try:
            if getattr(arguments, "sem_sincronizar", False):
                artists = await asyncio.to_thread(lib.get_followed_artists, SOURCE)
            else:
                fetched = await fetch_followed_artists(await _api())
                await asyncio.to_thread(lib.sync_followed_artists, SOURCE, fetched)
                artists = await asyncio.to_thread(lib.get_followed_artists, SOURCE)
        except Exception as exc:
            ui.error(f"Falha ao obter artistas seguidos: {exc}")
            return 1
        payload = {
            "artists": [
                {
                    "id": artist["source_artist_id"],
                    "name": artist["name"],
                    "url": profile_url(artist["source_artist_id"]),
                }
                for artist in artists
            ]
        }
        ui.emit_always(json.dumps(payload, ensure_ascii=False))
        return 0

    if session is None:
        from prompt_toolkit import PromptSession

        session = PromptSession()
    profile_opener = url_opener or _open_profile_url

    # Falha parcial (discografia que não atualizou, confirmação que não
    # gravou) não some no código de saída: a revisão continua, mas o
    # comando sai 1 no fim.
    falhou = False
    if not getattr(arguments, "sem_sincronizar", False):
        try:
            summary = await refresh_artist_catalog(
                await _api(), lib, progress=ui.step_inline
            )
        except Exception as exc:
            ui.error(f"Falha ao sincronizar os artistas seguidos: {exc}")
            return 1
        ui.ok(
            f"Artistas seguidos: {summary['artists']}; "
            f"lançamentos novos detectados: {summary['releases_new']}."
        )
        if summary["failures"]:
            falhou = True
            ui.warn(
                f"{len(summary['failures'])} discografia(s) não puderam ser atualizadas; "
                "a última revisão dessas não foi alterada."
            )

    artists = await asyncio.to_thread(lib.get_followed_artists, SOURCE)
    if not artists:
        ui.info(
            "Nenhum artista disponível. Sincronize os artistas seguidos no Tidal primeiro."
        )
        return 1 if falhou else 0

    mode = getattr(arguments, "modo", "alfabetica")
    if mode == "sorteio":
        pending = [a for a in artists if int(a.get("pending_count") or 0) > 0]
        candidates = pending or artists
        chosen = chooser(candidates)
        revisao = await _review_one(
            chosen, lib, session, url_opener=profile_opener)
        return 1 if falhou or revisao is None else 0

    _show_roster(artists)
    while True:
        try:
            answer = (await session.prompt_async("Marcar: ")).strip().casefold()
        except (EOFError, KeyboardInterrupt):
            return 1 if falhou else 0
        if answer in {"q", "sair", ""}:
            return 1 if falhou else 0
        if answer in {"o", "abrir"}:
            ui.warn("Informe o número do artista, por exemplo: o 4.")
            continue
        if answer.startswith("o ") or answer.startswith("abrir "):
            try:
                _action, index_text = answer.split(maxsplit=1)
                if not index_text.isdigit():
                    raise ValueError
                index = int(index_text) - 1
                if index < 0 or index >= len(artists):
                    ui.warn("Esse número não corresponde a um artista da lista.")
                    continue
            except ValueError:
                ui.warn("Use o seguido de um número, por exemplo: o 4.")
                continue
            artist = artists[index]
            url = profile_url(artist["source_artist_id"])
            opened = await asyncio.to_thread(profile_opener, url)
            if opened:
                ui.ok(f"Perfil aberto: {artist['name']}.")
            else:
                ui.warn(f"Não foi possível abrir o perfil: {url}")
            continue
        if answer.startswith("m ") or answer.startswith("marcar "):
            answer = answer.split(maxsplit=1)[1]
        indices_text = answer.replace(",", " ").split()
        if not indices_text or any(not item.isdigit() for item in indices_text):
            ui.warn("Use m 1,3 para marcar os artistas conferidos, ou q para sair.")
            continue
        selected = sorted({int(item) - 1 for item in indices_text})
        if any(index < 0 or index >= len(artists) for index in selected):
            ui.warn("Um dos números informados não corresponde a um artista da lista.")
            continue
        result = await confirm_artists([artists[index] for index in selected], lib)
        if result["failed"]:
            falhou = True
        _report(result)
        artists = await asyncio.to_thread(lib.get_followed_artists, SOURCE)
        _show_roster(artists)
