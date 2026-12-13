"""Inspeção local de qualidade, tags, capa, letras e sentinela.

Versão sobre a biblioteca compartilhada do `inspect` do qobuz-dl-ultra:
tags e capa lidas pelo ``ultra_core.tags`` (``ler_tags``/``ler_capa``),
sentinela e nomes pelo ``ultra_core.biblioteca``. O inspetor completo do
qobuz (navegador de arquivos, análise espectral de autenticidade,
``--comparar`` com a API, ``--abrir``) é grande e fica para uma fatia
seguinte; aqui entram as flags que fazem sentido offline:

  inspect [ARQUIVO]        detalhe de uma faixa (técnico, tags, capa, letra)
  inspect [PASTA]          resumo das faixas da pasta (recursivo)
  inspect [PASTA] --resumo idem, explícito (igual ao qobuz)
  inspect [PASTA] --auditar confere pasta/sentinela/COMMENT contra o áudio
  inspect ... --json       relatório em JSON (para scripts)
  inspect [PASTA] --limit N limita a N arquivos (compatibilidade)

Sem argumento, usa a pasta de downloads do config.ini. Só leitura.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

from tidal_dl import sentinel, ui
from tidal_dl.library_scan import is_disc_folder
from tidal_dl.lyrics_cmd import iter_audio_files, read_audio_info
from tidal_dl.utils import human_size

# Tags que o diagnóstico espera numa faixa baixada pelos dois programas.
_TAGS_ESPERADAS = ("TITLE", "ARTIST", "ALBUM", "TRACKNUMBER", "DATE", "ISRC")


def _primeiro(tags: dict, chave: str) -> str:
    valores = tags.get(chave) or []
    return str(valores[0]) if valores else ""


def inspect_audio(path: str) -> dict:
    """Dados técnicos + tags (núcleo) + capa + letra de UM arquivo."""
    from mutagen import File

    from ultra_core.tags import ler_capa, ler_tags

    info = read_audio_info(path)
    audio = File(path, easy=False)
    result: dict[str, Any] = {
        "path": path,
        "artist": info.artist,
        "title": info.title,
        "album": info.album,
        "has_lyrics": info.has_lyrics,
        "format": os.path.splitext(path)[1].lower().lstrip("."),
        "size": os.path.getsize(path) if os.path.isfile(path) else 0,
    }
    if audio is None:
        result["error"] = "formato não reconhecido"
        return result
    codec = getattr(audio.info, "codec", None)
    result.update({
        "codec": str(codec or ""),
        "sample_rate": getattr(audio.info, "sample_rate", None),
        "bit_depth": getattr(audio.info, "bits_per_sample", None),
        "bitrate": getattr(audio.info, "bitrate", None),
        "duration": getattr(audio.info, "length", None),
    })
    try:
        tags = ler_tags(path)
    except Exception as exc:
        tags = {}
        result["error"] = f"tags ilegíveis: {exc}"
    result["tags"] = {k: list(v) for k, v in sorted(tags.items())}
    result["has_lyrics"] = bool(
        info.has_lyrics or _primeiro(tags, "LYRICS") or _primeiro(tags, "UNSYNCEDLYRICS")
    )
    try:
        capa = ler_capa(path)
    except Exception:
        capa = None
    result["cover_bytes"] = len(capa) if capa else 0
    result["problemas"] = _diagnostico(result, tags)
    return result


def _diagnostico(row: dict, tags: dict) -> list[str]:
    """O que falta/corrigir na faixa (sem rede, só o que o arquivo mostra)."""
    problemas = []
    for chave in _TAGS_ESPERADAS:
        if not _primeiro(tags, chave):
            problemas.append(f"sem tag {chave}")
    if not (_primeiro(tags, "TIDALTRACKID") or _primeiro(tags, "QOBUZTRACKID")):
        problemas.append("sem ID do serviço (TIDALTRACKID/QOBUZTRACKID)")
    if not row.get("cover_bytes"):
        problemas.append("sem capa embutida")
    if not row.get("has_lyrics"):
        problemas.append("sem letra")
    if row.get("format") == "flac" and not row.get("bit_depth"):
        problemas.append("FLAC sem profundidade de bits legível")
    return problemas


def _qualidade(row: dict) -> str:
    if row.get("bit_depth") and row.get("sample_rate"):
        return f"{row['bit_depth']}bit/{row['sample_rate'] / 1000:g}kHz"
    if row.get("bit_depth"):
        return f"{row['bit_depth']}bit"
    if row.get("bitrate"):
        return f"{int(row['bitrate']) // 1000}kbps"
    return "?"


def _duracao(segundos: Any) -> str:
    total = int(round(float(segundos or 0)))
    return f"{total // 60}:{total % 60:02d}" if total else "--:--"


def _mostrar_arquivo(row: dict) -> None:
    ui.banner("TIDAL-DL-ULTRA  ·  INSPEÇÃO LOCAL")
    ui.kv("Arquivo", row["path"])
    if row.get("error"):
        ui.error(row["error"])
        return
    ui.section("TÉCNICO")
    ui.kv("Formato", (row.get("codec") or row["format"]).upper())
    ui.kv("Qualidade", _qualidade(row))
    ui.kv("Duração", _duracao(row.get("duration")))
    ui.kv("Tamanho", human_size(row.get("size") or 0))
    ui.kv("Capa embutida", human_size(row["cover_bytes"]) if row.get("cover_bytes") else "não")
    ui.kv("Letra", "sim" if row.get("has_lyrics") else "não")
    tags = row.get("tags") or {}
    if tags:
        ui.section("TAGS")
        for chave, valores in tags.items():
            if chave in ("LYRICS", "UNSYNCEDLYRICS", "COMMENT"):
                ui.kv(chave, f"({len(str(valores[0]))} caracteres)" if valores else "")
            else:
                ui.kv(chave, "; ".join(str(v) for v in valores))
    comentario = _primeiro(tags, "COMMENT")
    if comentario:
        ui.section("COMMENT TÉCNICO")
        for linha in comentario.splitlines():
            ui.emit_always(f"  {linha}")
    pasta = os.path.dirname(os.path.abspath(row["path"]))
    payload = sentinel.read_sentinel(pasta)
    if payload is None and is_disc_folder(os.path.basename(pasta)):
        payload = sentinel.read_sentinel(os.path.dirname(pasta))
    if payload:
        ui.section("SENTINELA DA PASTA")
        ui.kv("Fonte", payload.get("source", "?"))
        ui.kv("Álbum (ID)", payload.get("album_id", "?"))
        ui.kv("Faixas", payload.get("tracks_count", "?"))
        qualidade = sentinel.extrair_qualidade(payload)
        if qualidade:
            ui.kv("Qualidade registrada", qualidade)
    if row.get("problemas"):
        ui.section("DIAGNÓSTICO")
        for problema in row["problemas"]:
            ui.warn(problema)
    else:
        ui.ok("Nenhum problema encontrado.")


def _auditar_pasta(root: str, rows: list[dict]) -> list[dict]:
    """Confere nome da pasta, sentinela e COMMENT contra o áudio real."""
    achados: list[dict] = []
    por_pasta: dict[str, list[dict]] = {}
    for row in rows:
        por_pasta.setdefault(os.path.dirname(os.path.abspath(row["path"])), []).append(row)
    for pasta, faixas in sorted(por_pasta.items()):
        problemas: list[str] = []
        payload = sentinel.read_sentinel(pasta)
        if payload is None:
            problemas.append("sem sentinela (.streamrip.json)")
        else:
            problemas += sentinel.validate_folder(pasta, payload)
            qualidade = sentinel.extrair_qualidade(payload)
            profundidade = qualidade.get("bit_depth")
            reais = {int(r["bit_depth"]) for r in faixas if r.get("bit_depth")}
            if profundidade and reais and int(profundidade) not in reais:
                problemas.append(
                    f"sentinela diz {profundidade}bit, áudio tem {sorted(reais)}bit"
                )
        nome = os.path.basename(pasta)
        m = re.search(r"\[(FLAC|MP3|AAC|ATMOS)(?: (\d+))?\]$", nome)
        if m and m.group(2):
            reais = {int(r["bit_depth"]) for r in faixas if r.get("bit_depth")}
            if reais and int(m.group(2)) not in reais:
                problemas.append(
                    f"pasta diz [{m.group(1)} {m.group(2)}], áudio tem {sorted(reais)}bit"
                )
        for row in faixas:
            comentario = _primeiro(row.get("tags") or {}, "COMMENT")
            m = re.search(r"Qualidade: .*?(\d+)-bit", comentario)
            if m and row.get("bit_depth") and int(m.group(1)) != row["bit_depth"]:
                problemas.append(
                    f"{os.path.basename(row['path'])}: COMMENT diz {m.group(1)}-bit, "
                    f"áudio tem {row['bit_depth']}bit"
                )
        achados.append({"folder": pasta, "problemas": problemas})
    return achados


async def cmd_inspect(args: Any, *, directory: str) -> int:
    alvo = os.path.expanduser(
        getattr(args, "caminho", None) or getattr(args, "DIR", None) or directory
    )
    como_json = bool(getattr(args, "json", False))

    if os.path.isfile(alvo):
        try:
            row = inspect_audio(alvo)
        except Exception as exc:
            row = {"path": alvo, "error": str(exc)}
        if como_json:
            print(json.dumps(row, ensure_ascii=False, indent=2, default=str))
        else:
            _mostrar_arquivo(row)
        return 1 if row.get("error") else 0

    if not os.path.isdir(alvo):
        ui.error(f"Pasta não encontrada: {alvo}")
        return 1
    files = list(iter_audio_files(alvo))
    limit = int(getattr(args, "limit", None) or 0)
    if limit > 0:
        files = files[:limit]
    rows = []
    for path in files:
        try:
            rows.append(inspect_audio(path))
        except Exception as exc:
            rows.append({"path": path, "error": str(exc)})

    auditar = bool(getattr(args, "auditar", False))
    auditoria = _auditar_pasta(alvo, rows) if auditar else None
    if como_json:
        dados: Any = {"arquivos": rows, "auditoria": auditoria} if auditar else rows
        print(json.dumps(dados, ensure_ascii=False, indent=2, default=str))
        erros = any(row.get("error") for row in rows)
        if auditoria and any(a["problemas"] for a in auditoria):
            erros = True
        return 1 if erros else 0

    ui.banner("TIDAL-DL-ULTRA  ·  INSPEÇÃO LOCAL")
    ui.kv("Pasta", alvo)
    ui.kv("Arquivos", len(rows))
    for row in rows:
        name = f"{row.get('artist') or '?'} - {row.get('title') or os.path.basename(row['path'])}"
        if row.get("error"):
            ui.error(f"{name}: {row['error']}")
            continue
        lyric = "letra" if row.get("has_lyrics") else "sem letra"
        capa = "capa" if row.get("cover_bytes") else "sem capa"
        ui.emit_always(
            f"{_qualidade(row):<18} {(row.get('codec') or row['format']):<10} "
            f"{lyric:<10} {capa:<9} {name}"
        )
        for problema in row.get("problemas") or []:
            ui.warn(f"  {os.path.basename(row['path'])}: {problema}")
    if auditoria is not None:
        ui.section("AUDITORIA DA PASTA")
        for item in auditoria:
            if item["problemas"]:
                for problema in item["problemas"]:
                    ui.warn(f"{item['folder']}: {problema}")
            else:
                ui.ok(f"{item['folder']}: consistente")
    ui.info(f"\n{len(rows)} arquivo(s) inspecionado(s).")
    erros = any(row.get("error") for row in rows)
    if auditoria and any(a["problemas"] for a in auditoria):
        erros = True
    return 1 if erros else 0
