"""Comando de letras retroativas para uma biblioteca já baixada.

Equivalente ao ``lyrics`` do qobuz-dl-ultra, com o vocabulário do Tidal:
varre FLAC/M4A/MP3, lê artista/álbum/faixa/ISRC e o ``TIDALTRACKID`` dos
metadados locais e busca a letra na mesma cascata do download -- a letra
do próprio Tidal primeiro (quando há ID gravado e login), depois a
cascata do ultra-core respeitando ``lyrics_providers``/tradução do
config.ini (ou ``--provedor``) e o ``--proxy``. As demais chaves de
letra do config valem como no download: ``lyrics_fallback = false``
limita a busca à letra do próprio Tidal, ``only_synced_lyrics``
descarta a letra plana e ``embed_lyrics = false`` grava só o ``.lrc``
(quando há sincronizada e ``save_lrc``). Arquivos que já possuem
letra são preservados por padrão; ``--force`` é a única opção que os
substitui. Salvaguardas iguais às do qobuz: ``--dry-run``,
``--max-workers`` (máximo efetivo 3), ``--resume``/``--incremental`` e
undo (``--undo``/``--undo-list``/``--no-undo``/``--undo-force``, cobrindo
letra embutida e ``.lrc``; ver ``retro_journal``). Sem login, a cascata
roda sem o provedor Tidal, como antes.
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from typing import Any, Optional

from tidal_dl import lyrics, ui

AUDIO_EXTENSIONS = {".flac", ".m4a", ".mp3", ".mp4"}


@dataclass
class AudioInfo:
    path: str
    artist: str = ""
    title: str = ""
    album: str = ""
    has_lyrics: bool = False
    track_id: Optional[int] = None
    isrc: str = ""


def _value(tags: Any, *keys: str) -> str:
    for key in keys:
        try:
            value = tags.get(key)
        except AttributeError:
            value = None
        if isinstance(value, (list, tuple)):
            value = value[0] if value else ""
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def read_audio_info(path: str) -> AudioInfo:
    """Lê tags sem alterar o arquivo. Importa mutagen somente quando usado."""
    from mutagen import File  # noqa: PLC0415

    from tidal_dl.tags_cmd import extrair_ids  # noqa: PLC0415

    audio = File(path, easy=False)
    if audio is None:
        return AudioInfo(path)
    tags = audio.tags or {}
    suffix = os.path.splitext(path)[1].lower()
    if suffix == ".flac":
        artist = _value(tags, "ARTIST", "artist")
        title = _value(tags, "TITLE", "title")
        album = _value(tags, "ALBUM", "album")
        existing = _value(tags, "LYRICS", "UNSYNCEDLYRICS", "lyrics")
        isrc = _value(tags, "ISRC", "isrc")
        brutas = {
            str(k).upper(): [str(v) for v in (v if isinstance(v, list) else [v])]
            for k, v in dict(tags).items()
        }
    elif suffix in (".m4a", ".mp4"):
        artist = _value(tags, "\xa9ART", "artist", "ARTIST")
        title = _value(tags, "\xa9nam", "title", "TITLE")
        album = _value(tags, "\xa9alb", "album", "ALBUM")
        existing = _value(tags, "\xa9lyr", "UNSYNCEDLYRICS", "lyrics")
        isrc = _value(tags, "----:com.apple.iTunes:ISRC")
        brutas = {}
        for chave, valores in dict(tags).items():
            nome = str(chave).rsplit(":", 1)[-1].upper()
            brutas[nome] = [
                v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v)
                for v in (valores if isinstance(valores, list) else [valores])
            ]
    else:
        artist = _value(tags, "TPE1", "artist")
        title = _value(tags, "TIT2", "title")
        album = _value(tags, "TALB", "album")
        existing = bool(tags.getall("USLT") if hasattr(tags, "getall") else False)
        isrc = _value(tags, "TSRC")
        brutas = {}
        if hasattr(tags, "getall"):
            for frame in tags.getall("TXXX"):
                brutas[str(frame.desc).upper()] = [str(v) for v in frame.text]
            for frame in tags.getall("WXXX"):
                brutas[str(frame.desc).upper()] = [str(frame.url)]
            comm = tags.getall("COMM")
            if comm:
                brutas["COMMENT"] = [str(comm[0].text[0])] if comm[0].text else []
    track_id, _album_id = extrair_ids(brutas)
    return AudioInfo(path, artist, title, album, bool(existing), track_id, isrc)


def write_lyrics(path: str, plain: str, synced: str, source: str = "",
                 language: str = "unknown", bilingual: bool = False) -> None:
    """Atualiza os campos de letra e preserva os demais metadados.

    Além do texto: ``LYRICS_SOURCE``/``LYRICS_LANG``/``LYRICS_BILINGUAL``
    e a linha "Letra: ..." do COMMENT (com idioma), como o núcleo grava
    no qobuz-dl-ultra. Sincronizada sem idioma conhecido grava
    ``LYRICS_LANG=unknown`` (candidatas Musixmatch/LRCLIB de lá); plana
    só grava idioma quando conhecido. No MP3, a fonte é a descrição do
    frame USLT e o idioma dele é o ISO 639-2 do núcleo (``uslt_lang``).
    """
    from ultra_core.letras.comentario import merge_flac, merge_mp3  # noqa: PLC0415

    idioma = str(language or "").strip()
    idioma_conhecido = idioma if idioma.lower() != "unknown" else ""
    lang_tag = (idioma or "unknown") if synced and source else idioma_conhecido
    linha = (
        lyrics.linha_comentario_letra(
            source, synced=bool(synced), language=language, bilingual=bilingual,
        )
        if source and (synced or plain) else ""
    )
    suffix = os.path.splitext(path)[1].lower()
    if suffix == ".flac":
        from mutagen.flac import FLAC  # noqa: PLC0415

        audio = FLAC(path)
        if synced:
            audio["LYRICS"] = [synced]
        if plain:
            audio["UNSYNCEDLYRICS"] = [plain]
        if source:
            audio["LYRICS_SOURCE"] = [source]
            audio["LYRICS_BILINGUAL"] = ["1" if bilingual else "0"]
            if lang_tag:
                audio["LYRICS_LANG"] = [lang_tag]
            if linha:
                audio["COMMENT"] = [merge_flac(audio.get("COMMENT"), linha)]
        audio.save()
        return
    if suffix in (".m4a", ".mp4"):
        from mutagen.mp4 import MP4, MP4FreeForm  # noqa: PLC0415

        audio = MP4(path)
        audio["\xa9lyr"] = [synced or plain]
        if plain:
            audio["----:com.apple.iTunes:UNSYNCEDLYRICS"] = [
                MP4FreeForm(plain.encode("utf-8"))
            ]
        if source:
            audio["----:com.apple.iTunes:LYRICS_SOURCE"] = [
                MP4FreeForm(source.encode("utf-8"))
            ]
            audio["----:com.apple.iTunes:LYRICS_BILINGUAL"] = [
                MP4FreeForm(b"1" if bilingual else b"0")
            ]
            if lang_tag:
                audio["----:com.apple.iTunes:LYRICS_LANG"] = [
                    MP4FreeForm(lang_tag.encode("utf-8"))
                ]
            if linha:
                atual = audio.get("\xa9cmt") or []
                audio["\xa9cmt"] = [merge_flac(list(atual), linha)]
        audio.save()
        return
    if suffix == ".mp3":
        from mutagen.id3 import COMM, ID3, ID3NoHeaderError, TXXX, USLT  # noqa: PLC0415
        from ultra_core.letras.idiomas import uslt_lang  # noqa: PLC0415

        try:
            tags = ID3(path)
        except ID3NoHeaderError:
            tags = ID3()
        tags.delall("USLT")
        tags.add(USLT(
            encoding=3, lang=uslt_lang(language, bilingual),
            desc=source or "", text=synced or plain,
        ))
        if source:
            if lang_tag:
                tags.delall("TXXX:LYRICS_LANG")
                tags.add(TXXX(encoding=3, desc="LYRICS_LANG", text=lang_tag))
            tags.delall("TXXX:LYRICS_BILINGUAL")
            tags.add(TXXX(
                encoding=3, desc="LYRICS_BILINGUAL",
                text="1" if bilingual else "0",
            ))
            if linha:
                comm = next(
                    (f for f in tags.getall("COMM")
                     if any(str(t).strip() for t in (f.text or []))),
                    None,
                )
                if comm is not None:
                    atual = next((str(t) for t in comm.text if str(t).strip()), "")
                    comm.text = [merge_mp3(atual, linha)]
                else:
                    tags.add(COMM(encoding=3, lang="eng", desc="", text=[linha]))
        tags.save(path)
        return
    raise ValueError(f"extensão sem suporte a letras: {suffix}")


def iter_audio_files(root: str):
    for folder, _dirs, names in os.walk(os.path.expanduser(root)):
        for name in sorted(names):
            if os.path.splitext(name)[1].lower() in AUDIO_EXTENSIONS:
                yield os.path.join(folder, name)


def _settings_efetivo(args: Any, settings: Any) -> Any:
    """Settings do comando: config + ``--provedor`` (vence o config.ini)."""
    provedores = getattr(args, "lyrics_providers", None)
    if not provedores:
        return settings
    import copy  # noqa: PLC0415

    efetivo = copy.copy(settings) if settings is not None else None
    if efetivo is None:
        from tidal_dl.settings import TidalDLSettings  # noqa: PLC0415

        efetivo = TidalDLSettings()
    from tidal_dl.lyrics import normalizar_provedores_tidal  # noqa: PLC0415

    efetivo.lyrics_providers = ",".join(normalizar_provedores_tidal(provedores))
    return efetivo


async def cmd_lyrics(
    args: Any,
    *,
    directory: str,
    settings: Any = None,
    api: Any = None,
    journal_base: Optional[str] = None,
    http: Any = None,
    sleep=asyncio.sleep,
) -> int:
    from tidal_dl.retro_journal import DiarioRetro, abrir_progresso, cmd_undo  # noqa: PLC0415

    root = os.path.expanduser(getattr(args, "DIR", None) or directory)
    desfazer = cmd_undo(journal_base, "lyrics", args, ui)
    if desfazer is not None:
        return desfazer
    if not os.path.isdir(root):
        ui.error(f"Pasta não encontrada: {root}")
        return 1
    settings = _settings_efetivo(args, settings)
    own_http = http is None
    if own_http:
        from tidal_dl.net import create_client, proxy_efetivo  # noqa: PLC0415

        http = create_client(
            requests_per_minute=60, retries=2, base_delay=1.0, sleep=sleep,
            proxy=proxy_efetivo(settings) if settings is not None else "",
        )
    buscador = lyrics.BuscadorLetras(settings=settings, http=http)
    force = bool(getattr(args, "force", False))
    dry = bool(getattr(args, "dry_run", False))
    limit = int(getattr(args, "limit", None) or 0)
    workers = int(
        getattr(args, "max_workers", None)
        or getattr(settings, "max_workers", None)
        or 1
    )
    workers = max(1, min(workers, 3))  # máximo efetivo, igual ao qobuz
    save_lrc = bool(getattr(settings, "save_lrc", True))
    # Mesmas chaves do download: sem fallback a cascata não roda,
    # only_synced descarta a plana e embed_lyrics=false só grava .lrc.
    fallback = bool(getattr(settings, "lyrics_fallback", True))
    only_synced = bool(getattr(settings, "only_synced_lyrics", False))
    embed = bool(getattr(settings, "embed_lyrics", True))
    stats = {"found": 0, "updated": 0, "skipped": 0, "missing": 0, "failed": 0}
    progresso = abrir_progresso(
        journal_base, "lyrics", root,
        resume=bool(getattr(args, "resume", False)),
        incremental=bool(getattr(args, "incremental", False)),
        dry_run=dry, ui=ui,
    )
    diario = None
    if journal_base and not dry and not getattr(args, "no_undo", False):
        try:
            diario = DiarioRetro.create(
                journal_base, "lyrics", root, incluir_lrc=True
            )
        except OSError as exc:
            buscador.fechar()
            if own_http and http is not None:
                await http.aclose()
            ui.error(
                f"Não foi possível criar o registro para desfazer ({exc}). "
                "Nada foi alterado. Use --no-undo para rodar sem backup."
            )
            return 1
    try:
        files = list(iter_audio_files(root))
        pulados = 0
        if progresso is not None:
            files, pulados = progresso.filter_pending(files)
        if limit > 0:
            files = files[:limit]
        ui.banner("TIDAL-DL-ULTRA  ·  LETRAS RETROATIVAS")
        ui.kv("Pasta", root)
        ui.kv("Arquivos", f"{len(files)}" + (f" (+{pulados} pulados)" if pulados else ""))
        ui.kv("Modo", "simulação" if dry else ("substituir existentes" if force else "preencher ausentes"))
        if workers > 1:
            ui.kv("Workers", workers)
        semaforo = asyncio.Semaphore(workers)

        async def processar(index: int, path: str) -> None:
            async with semaforo:
                status = "ok"
                try:
                    info = await asyncio.to_thread(read_audio_info, path)
                    label = f"[{index}/{len(files)}] {info.artist} - {info.title}".strip(" -")
                    if not info.artist or not info.title:
                        stats["missing"] += 1
                        status = "sem_tags"
                        ui.warn(f"{label}: tags ARTIST/TITLE ausentes")
                    elif info.has_lyrics and not force and embed:
                        # Com embed_lyrics=false o alvo é o .lrc: letra
                        # embutida existente não pula a geração dele.
                        stats["skipped"] += 1
                        status = "ja_tinha"
                    else:
                        resposta = None
                        if api is not None and info.track_id:
                            resposta = await api.get_lyrics(info.track_id)
                        resultado = await buscador.buscar(
                            resposta_tidal=resposta,
                            artist=info.artist, title=info.title,
                            album=info.album, isrc=info.isrc,
                            fallback=fallback,
                        )
                        plain, synced = resultado.plain, resultado.lrc or ""
                        if only_synced and not synced:
                            plain = ""  # só sincronizada, como no download
                        if not plain and not synced:
                            stats["missing"] += 1
                            status = "sem_letra"
                            if only_synced and resultado.plain:
                                ui.warn(
                                    f"{label}: só letra plana encontrada e "
                                    "only_synced_lyrics (só sincronizada) "
                                    "está ligado; nada gravado"
                                )
                            else:
                                ui.warn(f"{label}: nenhum provedor encontrou letra")
                        elif not embed and not (synced and save_lrc):
                            # embed_lyrics=false e sem .lrc para gravar:
                            # achou, mas o config manda não gravar nada.
                            stats["found"] += 1
                            stats["skipped"] += 1
                            status = "sem_gravar"
                            ui.warn(
                                f"{label}: letra encontrada "
                                f"({resultado.source}), mas embed_lyrics "
                                "está desligado e não há .lrc para gravar; "
                                "nada gravado"
                            )
                        else:
                            stats["found"] += 1
                            if dry:
                                destino = (
                                    "letra embutida" if embed else "só o .lrc"
                                )
                                ui.info(
                                    f"{label}: encontraria letra "
                                    f"({resultado.source}; gravaria {destino})"
                                )
                            else:
                                snap = (
                                    await asyncio.to_thread(diario.snapshot, path)
                                    if diario is not None else None
                                )
                                if embed:
                                    await asyncio.to_thread(
                                        write_lyrics, path, plain, synced,
                                        resultado.source, resultado.language,
                                        resultado.bilingual,
                                    )
                                if synced and save_lrc:
                                    lrc_path = os.path.splitext(path)[0] + ".lrc"
                                    await asyncio.to_thread(
                                        _gravar_lrc, lrc_path, synced,
                                        resultado.source, resultado.language,
                                    )
                                if diario is not None:
                                    await asyncio.to_thread(diario.record, snap)
                                stats["updated"] += 1
                                ui.ok(f"{label}: letra atualizada ({resultado.source})")
                except Exception as exc:
                    stats["failed"] += 1
                    status = "falha"
                    ui.error(f"{path}: {exc}")
                if progresso is not None:
                    progresso.record(path, status)

        try:
            await asyncio.gather(
                *(processar(i, p) for i, p in enumerate(files, start=1))
            )
        except KeyboardInterrupt:
            ui.warn("Interrompido. Rode de novo com --resume para continuar.")
            return 130
        if diario is not None:
            diario.fechar()
        if progresso is not None:
            progresso.finish()
        ui.section("RESULTADO")
        for key, label in (
            ("found", "Com letra encontrada"), ("updated", "Atualizados"),
            ("skipped", "Já tinham letra"), ("missing", "Sem letra"),
            ("failed", "Falhas"),
        ):
            ui.kv(label, stats[key])
        if diario is not None and diario.recorded:
            ui.kv("Undo", f"{diario.recorded} arquivo(s) -- `tidal-dl lyrics --undo` desfaz")
        return 1 if stats["failed"] else 0
    finally:
        buscador.fechar()
        if own_http and http is not None:
            await http.aclose()


def _gravar_lrc(path: str, synced: str, source: str = "",
                language: str = "") -> None:
    """``.lrc`` com cabeçalho [by:]/[la:] e marcas normalizadas (núcleo)."""
    conteudo = lyrics.conteudo_arquivo_lrc(synced, source, language)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(conteudo if conteudo.endswith("\n") else conteudo + "\n")
