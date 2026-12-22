"""Reaplica os formatos de pasta/faixa à biblioteca local, com dry-run e undo.

Mesmo comando `organize` (alias `rename`) do qobuz-dl-ultra, adaptado aos
formatos do tidal (FLAC/MP3/M4A) e aos nomes únicos do ultra-core: os
destinos são calculados por ``ultra_core.biblioteca.nomes`` a partir das
tags locais (lidas por ``ultra_core.tags.ler_tags``), sem rede e sem
alterar áudio ou tags. Destinos já existentes nunca são sobrescritos;
conflito ou erro numa pasta bloqueia o álbum inteiro (nada de
movimentação parcial). Ao mudar a pasta de um álbum, os demais arquivos
dela (capa, sentinela, .lrc...) acompanham as faixas. A pasta
``Playlist``/``Playlists`` é preservada por padrão; ``--include-playlists``
a inclui. O journal (``organize_undo/`` ao lado do config) permite
``--undo``/``--undo-list``, mas não é backup: faça uma cópia independente
antes da execução real.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import tempfile
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

from ultra_core.biblioteca.nomes import (
    nome_faixa,
    nome_pasta_album,
    pasta_disco,
    rotulo_release_type,
    titulo_sem_versao,
)
from ultra_core.biblioteca.scan import is_disc_folder
from ultra_core.tags import NOMES_COM_VIRGULA_PADRAO, dividir_multi

from tidal_dl import ui
from tidal_dl.tags.qualidade import (
    QualidadeReal,
    agregar_qualidades,
    sondar_qualidade,
    template_sem_vazios,
    tier_da_qualidade,
)

logger = logging.getLogger(__name__)
AUDIO_EXTENSIONS = (".flac", ".mp3", ".m4a")
JOURNAL_DIRNAME = "organize_undo"
SIDECAR_SUFFIXES = (".lrc", ".txt", ".missing.txt")
_KEEP_RUNS = 5
_PASTAS_PLAYLIST = {"playlist", "playlists"}


def _first(tags: dict, *keys: str, default: str = "") -> str:
    for key in keys:
        value = tags.get(key)
        if isinstance(value, (list, tuple)):
            value = value[0] if value else None
        if value is not None and str(value).strip():
            return str(value).strip()
    return default


def _split_total(value: str) -> tuple[str, str]:
    parts = str(value or "").split("/", 1)
    return parts[0].strip(), parts[1].strip() if len(parts) > 1 else ""


def _number(value: Any, fallback: int = 0) -> int:
    try:
        return int(str(value).strip().split("/", 1)[0])
    except (TypeError, ValueError):
        return fallback


def _artista_principal_da_tag(tags: dict, protegidos: Any = ()) -> str:
    """1º artista principal p/ a pasta, da tag estruturada ou unida.

    Tag multivalorada: o 1º valor. Tag unida (``"A, B"``): divide com
    ``dividir_multi`` protegendo nome com vírgula (lista do núcleo +
    ``artists_with_comma`` do config) -- nunca corte cego na vírgula.
    Compilação (``Various Artists``) fica como está.
    """
    protegidos_todos = frozenset(NOMES_COM_VIRGULA_PADRAO) | frozenset(
        str(nome).strip() for nome in (protegidos or ()) if str(nome).strip()
    )
    for keys in (("ALBUMARTIST", "ALBUM ARTIST"), ("ARTIST",)):
        for key in keys:
            value = tags.get(key)
            valores = value if isinstance(value, (list, tuple)) else [value]
            for item in valores:
                texto = str(item or "").strip()
                if not texto:
                    continue
                if len(valores) > 1:
                    return texto
                partes = dividir_multi(texto, protegidos_todos)
                return partes[0] if partes else texto
    return ""


def metadata_for_file(path: str, protegidos: Any = ()) -> dict[str, Any]:
    """Reconstrói, tanto quanto possível, os placeholders a partir das tags."""
    from ultra_core.tags import ler_tags

    tags = ler_tags(path)
    title = _first(tags, "TITLE").removesuffix("🅴").strip()
    album = _first(tags, "ALBUM")
    track_artist = _first(tags, "ARTIST")
    album_artist = _first(tags, "ALBUMARTIST", "ALBUM ARTIST", default=track_artist)
    track_raw, track_total = _split_total(_first(tags, "TRACKNUMBER", "TRACK"))
    disc_raw, disc_total = _split_total(_first(tags, "DISCNUMBER", "DISC"))
    date = _first(tags, "DATE", "YEAR")
    year = date[:4] if date else ""
    extension = os.path.splitext(path)[1].lower()

    duration = 0.0
    try:
        from mutagen import File

        audio = File(path)
        info = getattr(audio, "info", None)
        duration = float(getattr(info, "length", 0) or 0)
    except Exception:
        pass
    # Qualidade REAL do arquivo (probe do núcleo): AAC sai por
    # bitrate (nunca 16bit/44,1 do contêiner), ec-3 é EAC3 (nunca
    # Atmos deduzido), desconhecida não inventa número. Tags
    # BIT_DEPTH/SAMPLING_RATE só preenchem FLAC sem probe.
    qualidade = sondar_qualidade(path) or QualidadeReal()
    if not qualidade.conhecida and extension == ".flac":
        bits_tag = _first(tags, "BIT_DEPTH", "BITDEPTH")
        taxa_tag = _first(tags, "SAMPLING_RATE", "SAMPLINGRATE")
        try:
            qualidade = QualidadeReal(
                formato="FLAC",
                bits=int(bits_tag) if bits_tag.isdigit() else None,
                taxa_hz=(int(round(float(taxa_tag.replace(",", ".")) * 1000)) if taxa_tag else None),
            )
        except ValueError:
            qualidade = QualidadeReal(formato="FLAC")
    file_format = qualidade.formato or ""
    bit_depth_text = str(qualidade.bits) if qualidade.bits else ""
    sampling_rate = f"{qualidade.taxa_hz / 1000:g}" if qualidade.taxa_hz else ""

    version = _first(tags, "VERSION", "ALBUM_VERSION")
    media_type = _first(tags, "MEDIATYPE", "RELEASETYPE")
    if not media_type:
        # O COMMENT técnico dos dois programas registra "Tipo: Album/EP/...".
        m = re.search(r"^Tipo:\s*(.+)$", _first(tags, "COMMENT"), flags=re.MULTILINE)
        media_type = m.group(1).strip() if m else ""
    release_type = rotulo_release_type(
        media_type or None,
        track_count=_number(track_total or _first(tags, "TRACKTOTAL", "TOTALTRACKS")),
        title=album,
        version=version,
        duration_seconds=int(duration),
    )
    is_explicit = _first(tags, "EXPLICIT", "ITUNESADVISORY").lower() in {
        "1",
        "true",
        "yes",
        "explicit",
    }
    album_id = _first(tags, "TIDALALBUMID", "QOBUZALBUMID", "ALBUM_ID")
    track_id = _first(tags, "TIDALTRACKID", "QOBUZTRACKID", "TRACK_ID")
    barcode = _first(tags, "BARCODE", "UPC")
    return {
        "artist": track_artist or album_artist,
        "album": album,
        "albumartist": album_artist,
        "track_title": title,
        "track_title_base": titulo_sem_versao(title, version),
        "album_title": album,
        "album_title_base": titulo_sem_versao(album, version),
        "album_artist": album_artist,
        "track_artist": track_artist or album_artist,
        "track_composer": _first(tags, "COMPOSER"),
        "album_composer": _first(tags, "ALBUMCOMPOSER", "COMPOSER"),
        "track_number": _number(track_raw) if track_raw else "",
        "track_count": track_total or _first(tags, "TRACKTOTAL", "TOTALTRACKS"),
        "disc_number": _number(disc_raw) if disc_raw else "",
        "disc_count": disc_total or _first(tags, "DISCTOTAL", "TOTALDISCS"),
        "track_id": track_id,
        "isrc": _first(tags, "ISRC"),
        "year": year,
        "release_date": date,
        "version": version,
        "album_version": version,
        "version_tag": f"({version})" if version else "",
        "album_genre": _first(tags, "GENRE"),
        "genre": _first(tags, "GENRE"),
        "label": _first(tags, "LABEL", "ORGANIZATION", "PUBLISHER"),
        "copyright": _first(tags, "COPYRIGHT"),
        "upc": barcode,
        "barcode": barcode,
        "album_id": album_id,
        "album_url": _first(tags, "TIDAL_ALBUM_URL", "QOBUZ_ALBUM_URL", "ALBUM_URL"),
        "format": file_format,
        "bit_depth": bit_depth_text,
        "sampling_rate": sampling_rate,
        "quality_tag": qualidade.rotulo_pasta,
        "quality": tier_da_qualidade(qualidade),
        # Pasta só com o 1º artista principal; arquivo/tags com todos.
        "_artista_pasta": _artista_principal_da_tag(tags, protegidos)
        or album_artist
        or track_artist,
        "_qualidade": qualidade,
        "media_type": release_type,
        "release_type": release_type,
        "explicit": is_explicit,
        "ExplicitFlag": is_explicit,
    }


def _audio_files(root: str, include_playlists: bool) -> list[str]:
    found = []
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(
            d for d in dirs if not d.startswith(".") and d not in (JOURNAL_DIRNAME, "_duplicatas")
        )
        relative = os.path.relpath(current, root)
        first = relative.split(os.sep, 1)[0] if relative != "." else ""
        if not include_playlists and first.casefold() in _PASTAS_PLAYLIST:
            dirs[:] = []
            continue
        for name in files:
            if name.lower().endswith(AUDIO_EXTENSIONS):
                found.append(os.path.abspath(os.path.join(current, name)))
    return sorted(found)


def _album_root(source: str) -> str:
    """Pasta do álbum: o pai, se a faixa mora numa subpasta ``CD 01``."""
    folder = os.path.dirname(source)
    if is_disc_folder(os.path.basename(folder)):
        return os.path.dirname(folder)
    return folder


def _destination(
    root: str,
    source: str,
    attrs: dict[str, Any],
    folder_format: str,
    track_format: str,
    attrs_pasta: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """(destino da faixa, pasta do álbum) pelos templates únicos do núcleo.

    A pasta usa ``attrs_pasta`` (agregado real do álbum: misto não
    separa as faixas em pastas diferentes nem rotula pela 1ª); o nome
    da faixa usa a qualidade real dela.
    """
    pasta = attrs_pasta or attrs
    album_dir = os.path.join(
        root,
        nome_pasta_album(pasta, template_sem_vazios(folder_format, pasta)),
    )
    stem = nome_faixa(
        attrs,
        template_sem_vazios(track_format, attrs),
        extensao=Path(source).suffix,
    )
    if not stem or stem == "_":
        raise ValueError("o formato da faixa produziu um nome vazio")
    disc_count = _number(attrs.get("disc_count"), 1)
    disc_number = _number(attrs.get("disc_number"), 1)
    if disc_count > 1:
        stem = os.path.join(pasta_disco(disc_number), stem)
    destination = os.path.abspath(os.path.join(album_dir, stem + Path(source).suffix))
    root_real = os.path.realpath(root)
    try:
        within = os.path.normcase(
            os.path.commonpath((root_real, os.path.realpath(destination)))
        ) == os.path.normcase(root_real)
    except ValueError:
        within = False
    if not within:
        raise ValueError("o formato produziria um caminho fora da pasta da biblioteca")
    return destination, os.path.abspath(album_dir)


def _plan_moves(
    root: str,
    folder_format: str,
    track_format: str,
    *,
    include_playlists: bool,
    artists_with_comma: Any = (),
) -> tuple[list[dict[str, str]], list[dict[str, str]], list[dict[str, Any]]]:
    """Plano seguro: conflito/erro numa pasta bloqueia o álbum inteiro."""
    audio = _audio_files(root, include_playlists)
    planned: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []
    audit: dict[str, dict[str, Any]] = {}
    blocked_roots: set[str] = set()
    album_dirs: dict[str, set[str]] = {}

    def key(path: str) -> str:
        return os.path.normcase(os.path.abspath(path))

    # 1ª passada: metadados + agregado real por pasta de álbum.
    metadados: dict[str, dict[str, Any]] = {}
    agregados: dict[str, Any] = {}
    for source in audio:
        try:
            metadados[source] = metadata_for_file(source, artists_with_comma)
        except Exception:
            metadados[source] = {}
    for source in audio:
        root_key = key(_album_root(source))
        agregados.setdefault(root_key, []).append(metadados[source].get("_qualidade") or QualidadeReal())
    agregados = {root_key: agregar_qualidades(qualidades) for root_key, qualidades in agregados.items()}

    for source in audio:
        root_key = key(_album_root(source))
        try:
            attrs = metadados[source]
            if not attrs.get("track_title") or not attrs.get("album_title"):
                raise ValueError("tags TITLE/ALBUM ausentes; não é seguro calcular o destino")
            agregado = agregados[root_key]
            taxa = agregado.sampling_rate_khz
            attrs_pasta = {
                **attrs,
                # Pasta: {artist}/{album_artist} só o 1º principal.
                "artist": attrs.get("_artista_pasta") or attrs.get("artist", ""),
                "album_artist": attrs.get("_artista_pasta") or attrs.get("album_artist", ""),
                "albumartist": attrs.get("_artista_pasta") or attrs.get("albumartist", ""),
                "format": agregado.formato or ("ATMOS" if agregado.atmos else ""),
                "bit_depth": agregado.bit_depth or "",
                "sampling_rate": (
                    int(taxa)
                    if taxa is not None and float(taxa).is_integer()
                    else (taxa if taxa is not None else "")
                ),
                "quality_tag": agregado.quality_tag,
                "quality": (
                    tier_da_qualidade(agregado.distintas[0])
                    if agregado.uniforme
                    else ("MIXED" if agregado.misto else "")
                ),
            }
            destination, album_dir = _destination(
                root,
                source,
                attrs,
                folder_format,
                track_format,
                attrs_pasta=attrs_pasta,
            )
            album_dirs.setdefault(root_key, set()).add(key(album_dir))
            changed = key(source) != key(destination)
            audit[key(source)] = {
                "source": source,
                "destination": destination,
                "source_dir": os.path.dirname(source),
                "status": "changed" if changed else "unchanged",
            }
            if changed:
                planned.append(
                    {
                        "source": source,
                        "destination": destination,
                        "_root": root_key,
                        "_album_dir": album_dir,
                    }
                )
                source_stem = os.path.splitext(source)[0]
                dest_stem = os.path.splitext(destination)[0]
                for suffix in SIDECAR_SUFFIXES:
                    sidecar = source_stem + suffix
                    if os.path.isfile(sidecar) and key(sidecar) != key(dest_stem + suffix):
                        planned.append(
                            {
                                "source": sidecar,
                                "destination": dest_stem + suffix,
                                "_root": root_key,
                                "_album_dir": album_dir,
                            }
                        )
        except Exception as exc:
            logger.debug("Não foi possível planejar %s: %s", source, exc, exc_info=True)
            blocked_roots.add(root_key)
            audit[key(source)] = {
                "source": source,
                "destination": None,
                "source_dir": os.path.dirname(source),
                "status": "skipped",
                "reason": str(exc),
            }
            errors.append({"source": source, "reason": str(exc)})

    # Arquivos acompanhantes da pasta do álbum (capa, sentinela, m3u8...):
    # acompanham as faixas quando a pasta muda, preservando o caminho
    # relativo à raiz do álbum (subpastas de disco incluídas).
    planned_sources = {key(item["source"]) for item in planned}
    roots = {item["_root"]: item["_album_dir"] for item in planned}
    for root_key, album_dir in roots.items():
        if root_key in blocked_roots:
            continue
        if len(album_dirs.get(root_key, set())) != 1:
            errors.append(
                {
                    "source": root_key,
                    "reason": "a pasta contém faixas de álbuns com destinos diferentes; "
                    "arquivos acompanhantes não foram movidos",
                }
            )
            blocked_roots.add(root_key)
            continue
        # Recupera a raiz real a partir de uma faixa planejada dela.
        sample = next(i["source"] for i in planned if i["_root"] == root_key)
        album_root = _album_root(sample)
        if key(album_root) == key(album_dir):
            continue
        if key(album_root) == key(root):
            extras = [
                e.path
                for e in os.scandir(album_root)
                if e.is_file()
                and key(e.path) not in planned_sources
                and not e.name.lower().endswith(AUDIO_EXTENSIONS)
            ]
            if extras:
                errors.append(
                    {
                        "source": album_root,
                        "reason": "arquivos extras na raiz da biblioteca não foram movidos por segurança",
                    }
                )
                blocked_roots.add(root_key)
                continue
        for current, dirs, files in os.walk(album_root):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in files:
                asset = os.path.abspath(os.path.join(current, name))
                if key(asset) in planned_sources or name.lower().endswith(AUDIO_EXTENSIONS):
                    continue
                # Áudio de outro álbum aninhado não é acompanhante deste.
                relative = os.path.relpath(asset, album_root)
                destination = os.path.abspath(os.path.join(album_dir, relative))
                if key(asset) == key(destination):
                    continue
                planned.append(
                    {
                        "source": asset,
                        "destination": destination,
                        "_root": root_key,
                        "_album_dir": album_dir,
                    }
                )
                planned_sources.add(key(asset))

    # Conflitos: dois arquivos para o mesmo destino, ou destino ocupado por
    # arquivo que não faz parte do plano. Bloqueia o álbum inteiro.
    source_keys = {key(item["source"]) for item in planned}
    by_destination: dict[str, list[dict[str, str]]] = {}
    for item in planned:
        by_destination.setdefault(key(item["destination"]), []).append(item)
    for dest_key, items in by_destination.items():
        conflict = len(items) > 1 or (os.path.exists(items[0]["destination"]) and dest_key not in source_keys)
        if not conflict:
            continue
        for item in items:
            blocked_roots.add(item["_root"])
            reason = (
                f"mais de um arquivo teria o destino '{item['destination']}'"
                if len(items) > 1
                else f"destino já existe: '{item['destination']}'"
            )
            errors.append({"source": item["source"], "reason": reason})

    safe = [
        {k: v for k, v in item.items() if not k.startswith("_")}
        for item in planned
        if item["_root"] not in blocked_roots
    ]
    for record in audit.values():
        if key(_album_root(record["source"])) in blocked_roots and record["status"] != "skipped":
            record["status"] = "skipped"
            record.setdefault("reason", "a pasta do álbum foi bloqueada para evitar movimentação parcial")
    known = {key(e["source"]) for e in errors}
    for record in audit.values():
        if record["status"] == "skipped" and key(record["source"]) not in known:
            errors.append(
                {
                    "source": record["source"],
                    "reason": record.get("reason", "a faixa não pôde ser movida com segurança"),
                }
            )
    return safe, errors, list(audit.values())


# ---------------------------------------------------------------- journal
def _atomic_json(path: str, data: dict[str, Any]) -> None:
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".~tmp_", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temp_path, path)
    except BaseException:
        try:
            os.remove(temp_path)
        except OSError:
            pass
        raise


def _new_run_dir(base_dir: str) -> tuple[str, str]:
    base = os.path.join(base_dir, JOURNAL_DIRNAME)
    os.makedirs(base, exist_ok=True)
    stem = time.strftime("%Y%m%d_%H%M%S")
    run_id, suffix = stem, 1
    while os.path.exists(os.path.join(base, run_id)):
        suffix += 1
        run_id = f"{stem}_{suffix}"
    run_dir = os.path.join(base, run_id)
    os.makedirs(run_dir)
    return run_id, run_dir


def _journal_file(run_dir: str) -> str:
    return os.path.join(run_dir, "journal.json")


def _save_journal(run_dir: str | None, journal: dict[str, Any]) -> None:
    if run_dir is not None:
        _atomic_json(_journal_file(run_dir), journal)


def list_runs(base_dir: str) -> list[dict[str, Any]]:
    base = os.path.join(base_dir, JOURNAL_DIRNAME)
    if not os.path.isdir(base):
        return []
    result = []
    for run_id in sorted(os.listdir(base), reverse=True):
        run_dir = os.path.join(base, run_id)
        if not os.path.isdir(run_dir):
            continue
        try:
            with open(_journal_file(run_dir), encoding="utf-8") as handle:
                data = json.load(handle)
            result.append(
                {
                    "id": run_id,
                    "root": data.get("root", "?"),
                    "moves": len(data.get("moves", [])),
                    "status": data.get("status", "?"),
                }
            )
        except (OSError, ValueError):
            logger.debug("Journal ilegível em %s", run_dir)
    return result


def _move_no_replace(source: str, destination: str) -> None:
    if os.path.exists(destination):
        raise FileExistsError(destination)
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    try:
        os.rename(source, destination)
    except OSError:
        # Outro filesystem (NAS/USB): move sem sobrescrever.
        if os.path.exists(destination):
            raise FileExistsError(destination) from None
        shutil.move(source, destination)


def _current_location(entry: dict[str, Any]) -> str | None:
    candidates = [entry.get("undo_temp")]
    if entry.get("state") == "done":
        candidates += [entry.get("destination"), entry.get("temp"), entry.get("source")]
    else:
        candidates += [entry.get("temp"), entry.get("source"), entry.get("destination")]
    for candidate in candidates:
        if candidate and os.path.exists(candidate):
            return candidate
    return None


def _rollback_moves(run_dir: str | None, journal: dict[str, Any], *, dry_run: bool = False) -> dict[str, int]:
    moves = journal.get("moves", [])
    counts: Counter[str] = Counter()
    active: list[tuple[dict[str, Any], str]] = []
    for entry in moves:
        if entry.get("undo_state") == "undone":
            continue
        current = _current_location(entry)
        if current is None:
            counts["missing"] += 1
            continue
        if os.path.abspath(current) == os.path.abspath(entry["source"]):
            if not dry_run:
                entry["undo_state"] = "undone"
                _save_journal(run_dir, journal)
            counts["already_original"] += 1
        else:
            active.append((entry, current))

    current_paths = {os.path.normcase(os.path.abspath(current)) for _, current in active}
    safe: list[tuple[dict[str, Any], str]] = []
    for entry, current in active:
        source_key = os.path.normcase(os.path.abspath(entry["source"]))
        if os.path.exists(entry["source"]) and source_key not in current_paths:
            counts["conflict"] += 1
            continue
        safe.append((entry, current))
    if dry_run:
        counts["would_restore"] = len(safe)
        return dict(counts)

    # Primeira fase: liberar todos os caminhos originais (inclusive ciclos).
    for entry, current in safe:
        if entry.get("undo_state") != "undo_staged":
            folder = os.path.dirname(entry["source"])
            os.makedirs(folder, exist_ok=True)
            undo_temp = os.path.join(folder, f".~tidal-undo-{uuid.uuid4().hex}")
            _move_no_replace(current, undo_temp)
            entry["undo_temp"] = undo_temp
            entry["undo_state"] = "undo_staged"
            _save_journal(run_dir, journal)
    # Segunda fase: restaurar cada item à localização original.
    for entry, _current in safe:
        if entry.get("undo_state") != "undo_staged":
            continue
        staged = entry.get("undo_temp")
        source = str(entry["source"])
        if not isinstance(staged, str) or not os.path.exists(staged):
            counts["missing"] += 1
            continue
        try:
            _move_no_replace(staged, source)
            entry["undo_state"] = "undone"
            _save_journal(run_dir, journal)
            counts["restored"] += 1
        except OSError as exc:
            logger.warning("Não foi possível restaurar %s: %s", source, exc)
            counts["errors"] += 1
    journal["status"] = "desfeita" if all(m.get("undo_state") == "undone" for m in moves) else "undo_parcial"
    _save_journal(run_dir, journal)
    return dict(counts)


def undo_run(base_dir: str, run_id: str | None = None, *, dry_run: bool = False) -> dict[str, Any] | None:
    runs = list_runs(base_dir)
    if not runs:
        return None
    selected = run_id or runs[0]["id"]
    if selected == "last":
        selected = runs[0]["id"]
    if os.path.basename(selected) != selected:
        return None
    run_dir = os.path.join(base_dir, JOURNAL_DIRNAME, selected)
    try:
        with open(_journal_file(run_dir), encoding="utf-8") as handle:
            journal = json.load(handle)
    except (OSError, ValueError):
        return None
    counts = _rollback_moves(run_dir, journal, dry_run=dry_run)
    return {"run": selected, **counts}


# ---------------------------------------------------------------- execução
def _relative_label(root: str, path: str) -> str:
    relative = os.path.relpath(path, root)
    return "raiz da biblioteca" if relative == "." else relative


def _print_moves(root: str, moves: list[dict[str, str]], show_files: bool) -> None:
    tracks = [m for m in moves if m["source"].lower().endswith(AUDIO_EXTENSIONS)]
    sidecars = [m for m in moves if m not in tracks]
    ap = ui.apresentacao()
    blocos: list = [
        ap.resumo(
            "Prévia",
            [
                ui.LinhaResumo("Faixas envolvidas", len(tracks)),
                ui.LinhaResumo("Arquivos acompanhantes", len(sidecars)),
            ],
        )
    ]
    groups: dict[tuple[str, str], int] = Counter()
    for item in tracks:
        groups[
            (
                _relative_label(root, os.path.dirname(item["source"])),
                _relative_label(root, os.path.dirname(item["destination"])),
            )
        ] += 1
    itens = []
    for (source_dir, destination_dir), n in sorted(groups.items()):
        if source_dir == destination_dir:
            itens.append(
                ui.BlocoItem(
                    source_dir,
                    status="inalterado",
                    detalhes=[("Resultado", f"pasta mantida ({n} faixa(s))")],
                )
            )
        else:
            itens.append(
                ui.BlocoItem(
                    source_dir,
                    status="alterado",
                    detalhes=[
                        ("Destino", destination_dir),
                        ("Faixas", n),
                    ],
                )
            )
    if itens:
        blocos.append(ap.blocos_itens(itens))
    if show_files:
        blocos.append(ap.titulo_secao("Detalhes por arquivo"))
        blocos.append(
            ap.lista(
                f"{os.path.relpath(item['source'], root)}  →  {os.path.relpath(item['destination'], root)}"
                for item in moves
            )
        )
    ap.emitir(*blocos)


def organize_directory(
    root: str,
    *,
    folder_format: str,
    track_format: str,
    journal_base: str,
    dry_run: bool = False,
    no_undo: bool = False,
    include_playlists: bool = False,
    show_files: bool = False,
    artists_with_comma: Any = (),
) -> dict[str, Any]:
    root = os.path.abspath(os.path.expanduser(root))
    if not os.path.isdir(root):
        raise NotADirectoryError(root)
    moves, errors, audit = _plan_moves(
        root,
        folder_format,
        track_format,
        include_playlists=include_playlists,
        artists_with_comma=artists_with_comma,
    )
    track_count = sum(m["source"].lower().endswith(AUDIO_EXTENSIONS) for m in moves)
    unchanged = [a for a in audit if a["status"] == "unchanged"]
    skipped = [a for a in audit if a["status"] == "skipped"]
    report: dict[str, Any] = {
        "planned": len(moves),
        "tracks": track_count,
        "sidecars": len(moves) - track_count,
        "total_tracks": len(audit),
        "unchanged_tracks": len(unchanged),
        "skipped_tracks": len(skipped),
        "unchanged": unchanged,
        "skipped": skipped,
        "changes": moves,
        "error_details": errors,
        "errors": len(errors),
        "moved": 0,
        "run_id": None,
    }
    if dry_run:
        _print_moves(root, moves, show_files)
        return report
    if not moves:
        return report

    ui.step(f"Aplicando {track_count} faixa(s) e {report['sidecars']} arquivo(s) acompanhante(s)...")
    run_id: str | None = None
    run_dir: str | None = None
    if not no_undo:
        run_id, run_dir = _new_run_dir(journal_base)
    entries = [
        {
            **item,
            "temp": os.path.join(
                os.path.dirname(item["source"]),
                f".~tidal-organize-{uuid.uuid4().hex}",
            ),
            "state": "planned",
            "undo_state": None,
            "undo_temp": None,
        }
        for item in moves
    ]
    journal = {"root": root, "started": time.time(), "status": "em_andamento", "moves": entries}
    _save_journal(run_dir, journal)
    moved = 0
    try:
        # Encena todas as origens em temporários antes de ocupar os destinos:
        # ciclos de renomeação ficam seguros, sem sobrescrever nada.
        for entry in entries:
            _move_no_replace(str(entry["source"]), str(entry["temp"]))
            entry["state"] = "staged"
            _save_journal(run_dir, journal)
        for entry in entries:
            _move_no_replace(str(entry["temp"]), str(entry["destination"]))
            entry["state"] = "done"
            moved += 1
            _save_journal(run_dir, journal)
        journal["status"] = "concluida"
        _save_journal(run_dir, journal)
    except BaseException:
        temp_journal = journal if run_dir else {"moves": entries, "status": "interrompida"}
        for entry in entries:
            entry["undo_state"] = None
        _rollback_moves(run_dir, temp_journal)
        raise

    if run_dir:
        base = os.path.join(journal_base, JOURNAL_DIRNAME)
        old_runs = sorted(name for name in os.listdir(base) if os.path.isdir(os.path.join(base, name)))
        for old in old_runs[: max(0, len(old_runs) - _KEEP_RUNS)]:
            shutil.rmtree(os.path.join(base, old), ignore_errors=True)
    report["moved"] = moved
    report["run_id"] = run_id
    return report


def _emit_summary(root: str, result: dict[str, Any], *, dry_run: bool) -> None:
    if dry_run:
        conclusao = "Simulação concluída; nenhum arquivo foi alterado."
        verb, companion_verb = "seriam movidas", "seriam movidos"
    else:
        conclusao = "Organização concluída."
        verb, companion_verb = "movidas", "movidos"
    ap = ui.apresentacao()
    blocos: list = [
        ap.resumo(
            "Resumo da organização",
            [
                ui.LinhaResumo("Faixas analisadas", result["total_tracks"]),
                ui.LinhaResumo(
                    f"Faixas {verb}", result["tracks"], tom="verde" if result["tracks"] else "cinza"
                ),
                ui.LinhaResumo(f"Arquivos acompanhantes {companion_verb}", result["sidecars"]),
                ui.LinhaResumo("Faixas sem alterações", result["unchanged_tracks"], tom="cinza"),
                ui.LinhaResumo(
                    "Faixas puladas",
                    result["skipped_tracks"],
                    tom="amarelo" if result["skipped_tracks"] else "cinza",
                ),
                ui.LinhaResumo(
                    "Ocorrências de erro/conflito",
                    result["errors"],
                    tom="vermelho" if result["errors"] else "cinza",
                ),
            ],
            conclusao=conclusao,
            status_conclusao="erro" if result["errors"] else "alterado",
        )
    ]
    if result["error_details"]:
        blocos.append(ap.titulo_secao("Pulados / conflitos"))
        blocos.append(
            ap.blocos_itens(
                ui.BlocoItem(
                    os.path.basename(error["source"]),
                    status="atencao",
                    detalhes=[("Motivo", error["reason"])],
                )
                for error in result["error_details"][:8]
            )
        )
        if len(result["error_details"]) > 8:
            blocos.append(
                ap.texto(
                    f"… e mais {len(result['error_details']) - 8} ocorrência(s)",
                    recuo=3,
                )
            )
    ap.emitir(*blocos)


async def cmd_organize(
    arguments: Any,
    *,
    directory: str,
    journal_base: str,
    folder_format: str,
    track_format: str,
    artists_with_comma: Any = (),
) -> int:
    if getattr(arguments, "undo_list", False):
        runs = list_runs(journal_base)
        ap = ui.apresentacao()
        if not runs:
            ap.emitir(
                ap.conclusao(
                    "Nenhuma execução do organize guardada para desfazer.",
                    status="atencao",
                )
            )
            return 0
        ap.emitir(
            ap.painel(
                "ORGANIZE --UNDO-LIST",
                pares=[("Execuções guardadas", len(runs))],
                linhas=[
                    f"{run['id']}  {run['moves']} movimentação(ões)  status={run['status']}" for run in runs
                ],
            ),
            ap.comando_sugerido("tidal-dl organize --undo <id>", rotulo="Para desfazer uma"),
        )
        return 0

    if getattr(arguments, "undo", None):
        dry_run = bool(getattr(arguments, "dry_run", False))
        result = undo_run(journal_base, arguments.undo, dry_run=dry_run)
        if result is None:
            ui.error("Nenhuma execução do organize encontrada para desfazer. Use --undo-list para consultar.")
            return 1
        ap = ui.apresentacao()
        ap.emitir(
            ap.resumo(
                "Resumo",
                [
                    ui.LinhaResumo("Execução", result["run"]),
                    ui.LinhaResumo("Restaurados", result.get("restored", 0), tom="verde"),
                    ui.LinhaResumo("Seriam restaurados", result.get("would_restore", 0)),
                    ui.LinhaResumo(
                        "Conflitos",
                        result.get("conflict", 0),
                        tom="amarelo" if result.get("conflict") else "cinza",
                    ),
                    ui.LinhaResumo(
                        "Ausentes",
                        result.get("missing", 0),
                        tom="amarelo" if result.get("missing") else "cinza",
                    ),
                    ui.LinhaResumo(
                        "Erros", result.get("errors", 0), tom="vermelho" if result.get("errors") else "cinza"
                    ),
                ],
                conclusao="Desfazer concluído.",
                status_conclusao=("erro" if result.get("conflict") or result.get("errors") else "alterado"),
            )
        )
        return 1 if result.get("conflict", 0) or result.get("errors", 0) else 0

    target = getattr(arguments, "DIR", None) or directory
    ap = ui.apresentacao()
    pares_cabecalho: list = [
        ("Pasta", os.path.abspath(os.path.expanduser(target))),
    ]
    if getattr(arguments, "dry_run", False):
        pares_cabecalho.append(
            ui.Par(
                "SIMULAÇÃO",
                "nenhum arquivo será alterado (--dry-run)",
                tom_rotulo="amarelo",
            )
        )
    pares_cabecalho += [
        ("Formato de pasta", folder_format),
        ("Formato de faixa", track_format),
    ]
    ap.emitir(ap.painel("ORGANIZE", pares=pares_cabecalho))
    try:
        result = organize_directory(
            target,
            folder_format=folder_format,
            track_format=track_format,
            journal_base=journal_base,
            dry_run=bool(getattr(arguments, "dry_run", False)),
            no_undo=bool(getattr(arguments, "no_undo", False)),
            include_playlists=bool(getattr(arguments, "include_playlists", False)),
            show_files=bool(getattr(arguments, "show_files", False)),
            artists_with_comma=artists_with_comma,
        )
    except (OSError, ValueError) as exc:
        if isinstance(exc, (FileNotFoundError, NotADirectoryError)):
            ui.error(
                "A pasta da biblioteca não existe ou não está acessível. "
                "Confira 'directory' no config.ini ou informe uma pasta no comando."
            )
        else:
            ui.error(f"Não foi possível organizar a biblioteca: {exc}")
        return 1
    dry_run = bool(getattr(arguments, "dry_run", False))
    _emit_summary(os.path.abspath(os.path.expanduser(target)), result, dry_run=dry_run)
    if not dry_run and result.get("run_id"):
        ap.emitir(
            ap.comando_sugerido(
                f"tidal-dl organize --undo {result['run_id']}",
                rotulo="Para desfazer",
            )
        )
    return 1 if result["errors"] else 0
