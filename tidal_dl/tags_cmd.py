"""Comando ``tags`` retroativo completo: retagueia pela API do Tidal.

Equivalente ao ``tags`` do qobuz-dl-ultra: varre FLAC/MP3/M4A, identifica
cada faixa pelos IDs já gravados (``TIDALTRACKID`` ou a link tag/COMMENT
``Faixa Tidal: https://tidal.com/track/<id>``; só com ``TIDALALBUMID``,
casa número/disco ou título dentro do álbum), consulta o cliente
existente (``TidalAPI.get_track``/``get_album`` -- nenhum endpoint novo)
e remonta o dicionário inteiro com ``metadata.build_tags``, gravando pelo
núcleo compartilhado. Salvaguardas iguais às do qobuz: ``--dry-run``
(diff por campo), ``--max-workers`` (máximo efetivo 3), ``--resume``/
``--incremental`` (progresso por pasta) e undo (``--undo``/``--undo-list``/
``--no-undo``/``--undo-force``, diário ao lado do config; ver
``retro_journal``).

O que NÃO muda: capa embutida e vocabulário alheio (Qobuz/Apple/
desconhecidas) são preservados pelo núcleo; letras existentes ficam
(quem mexe em letra é o ``lyrics``); ``GENRE`` existente fica (o modelo
da API v1 não captura gênero -- campo não verificado não se inventa nem
se apaga), salvo se ``no_genre_tag`` estiver ligado; ReplayGain de álbum
existente fica (só o manifesto de playback o traz, e retaguear não baixa
áudio). Os toggles ``no_*_tag``/``no_link_tags``/``no_album_url_tag`` do
config.ini valem aqui como no download: campo desligado não é regravado
e o valor velho sai do arquivo (ver ``_campos_desligados``). O
``multi_value_tags`` também vale (flag ``--multi-tags``/
``--no-multi-tags`` por execução, por cima do config, igual ao qobuz):
ligado, artista vira valores múltiplos no próprio campo; desligado,
texto único ``"A, B"`` -- inclusive na normalização local, que antes
dividia sempre. O COMMENT técnico
existente é preservado (ele registra a qualidade ENTREGUE no download,
que o retroativo não conhece), só ganhando as linhas de link que
faltarem; sem COMMENT, um é montado sem alegar qualidade entregue.

Sem login, com ``--offline`` ou sem ID identificável, o arquivo cai na
normalização local da fatia mínima anterior (sem rede: multivalorado,
número/total, link tags do COMMENT) -- nada é inventado e o relatório
separa quem foi retagueado pela API de quem só normalizou.

``.mp4`` fica fora: aqui é contêiner de vídeo (ver ``tag_video_file``),
não faixa de áudio para retaguear.
"""

from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from tidal_dl import ui
from tidal_dl.metadata import vocabulario_tidal

EXTENSOES = {".flac", ".mp3", ".m4a"}

# Campos que a normalização local regrava: os que o núcleo sabe traduzir
# para cada contêiner mais o vocabulário do Tidal. Fora da lista = não
# mencionado = preservado intacto pelo núcleo.
CAMPOS_NORMALIZADOS = frozenset(
    {
        "TITLE", "ARTIST", "ALBUMARTIST", "ALBUM", "GENRE",
        "TRACKNUMBER", "TRACKTOTAL", "DISCNUMBER", "DISCTOTAL",
        "DATE", "YEAR", "ISRC", "BARCODE", "COPYRIGHT", "BPM",
        "LYRICS", "UNSYNCEDLYRICS", "COMMENT",
        "COMPOSER", "LABEL", "CONDUCTOR", "LYRICIST", "PERFORMER",
        "WORK", "MEDIATYPE", "ENCODER", "LANGUAGE",
        "ARTISTSORT", "ALBUMARTISTSORT", "ALBUMSORT", "TITLESORT",
        "COMPILATION", "ITUNESADVISORY", "EXPLICIT", "RATING",
        "RELEASETYPE", "COVER_SOURCE",
        "LYRICS_SOURCE", "LYRICS_LANG", "LYRICS_BILINGUAL",
        "REPLAYGAIN_TRACK_GAIN", "REPLAYGAIN_TRACK_PEAK",
        "REPLAYGAIN_ALBUM_GAIN", "REPLAYGAIN_ALBUM_PEAK",
        "TIDALTRACKID", "TIDALALBUMID",
        "MUSICBRAINZ_TRACKID", "MUSICBRAINZ_ALBUMID", "MUSICBRAINZ_ARTISTID",
    }
)

# Campos que a remontagem pela API manda: se a API não os traz, o valor
# velho sai (é o "remonta o dicionário inteiro" do qobuz). Fora daqui,
# ausência na API preserva o que está no arquivo (letra, gênero,
# ReplayGain de álbum, vocabulário alheio).
CAMPOS_DA_API = frozenset(
    {
        "TITLE", "ARTIST", "ALBUMARTIST", "ALBUM",
        "TRACKNUMBER", "TRACKTOTAL", "DISCNUMBER", "DISCTOTAL",
        "DATE", "ISRC", "BARCODE", "COPYRIGHT", "LABEL", "BPM",
        "ITUNESADVISORY", "EXPLICIT", "RATING", "RELEASETYPE", "MEDIATYPE",
        "COMPILATION", "ARTISTSORT", "ALBUMARTISTSORT",
        "TIDALTRACKID", "TIDALALBUMID",
        "REPLAYGAIN_TRACK_GAIN", "REPLAYGAIN_TRACK_PEAK",
    }
)

_RE_TRACK_URL = re.compile(r"tidal\.com/(?:browse/)?track/(\d+)")
_RE_ALBUM_URL = re.compile(r"tidal\.com/(?:browse/)?album/(\d+)")

# Toggle ``no_<nome>_tag`` do config.ini -> campos que ele desliga.
# Espelha o que ``metadata.build_tags`` omite no download e cobre também
# os campos que a API não traz (GENRE/COMPOSER/...): no retroativo eles
# podem existir no arquivo, e o toggle manda removê-los. Créditos são os
# campos de crédito sem toggle próprio (compositor/regente têm o deles).
_CAMPOS_POR_TOGGLE = {
    "album_artist": ("ALBUMARTIST", "ALBUMARTISTSORT"),
    "album_title": ("ALBUM",),
    "track_artist": ("ARTIST", "ARTISTSORT"),
    "track_title": ("TITLE",),
    "release_date": ("DATE", "YEAR"),
    "media_type": ("MEDIATYPE",),
    "release_type": ("RELEASETYPE",),
    "genre": ("GENRE",),
    "track_number": ("TRACKNUMBER",),
    "track_total": ("TRACKTOTAL",),
    "disc_number": ("DISCNUMBER",),
    "disc_total": ("DISCTOTAL",),
    "composer": ("COMPOSER",),
    "conductor": ("CONDUCTOR",),
    "ensemble": ("ENSEMBLE",),
    "work": ("WORK",),
    "credits": ("PERFORMER", "LYRICIST", "PRODUCER", "ENGINEER",
                "MIXER", "ARRANGER"),
    "replaygain": ("REPLAYGAIN_TRACK_GAIN", "REPLAYGAIN_TRACK_PEAK",
                   "REPLAYGAIN_ALBUM_GAIN", "REPLAYGAIN_ALBUM_PEAK"),
    "explicit": ("ITUNESADVISORY", "EXPLICIT", "RATING"),
    "copyright": ("COPYRIGHT",),
    "label": ("LABEL",),
    "upc": ("BARCODE",),
    "isrc": ("ISRC",),
}


def _campos_desligados(settings: Any) -> frozenset:
    """Campos que os toggles ``no_*_tag``/link do config mandam tirar."""
    desligados: set[str] = set()
    for nome, campos in _CAMPOS_POR_TOGGLE.items():
        if getattr(settings, f"no_{nome}_tag", False):
            desligados.update(campos)
    if getattr(settings, "no_link_tags", False):
        desligados.update(vocabulario_tidal().campos_link)
    elif getattr(settings, "no_album_url_tag", False):
        desligados.add("TIDAL_ALBUM_URL")
    return frozenset(desligados)


def _opcoes(settings: Any, remover: frozenset = frozenset()):
    """``OpcoesTags`` do retroativo: remoção + link tags + multi-tags.

    Multi-tags desligado (padrão) passa ``multi_value_fields`` vazio,
    como o download (``metadata._opcoes_download``): o núcleo não quebra
    ``"A, B"`` por conta própria, nem na normalização local nem na
    remontagem pela API. Ligado, vale o padrão do núcleo (divide os
    campos multivalorados), igual ao qobuz.
    """
    from ultra_core.tags import CAMPOS_MULTI_VALOR_PADRAO, OpcoesTags  # noqa: PLC0415

    multi = bool(getattr(settings, "multi_value_tags", False))
    return OpcoesTags(
        multi_value_fields=CAMPOS_MULTI_VALOR_PADRAO if multi else frozenset(),
        remover_chaves=frozenset(remover) | _campos_desligados(settings),
        aplicar_link_tags=not getattr(settings, "no_link_tags", False),
    )


@dataclass
class ResultadoArquivo:
    path: str
    rotulo: str = ""
    mudancas: list[str] = field(default_factory=list)
    fonte: str = "local"  # "api" | "local" (normalização sem rede)
    status: str = "ok"  # ok | sem_id | falha (p/ progresso/resume)


def iter_tag_files(root: str):
    """FLAC/MP3/M4A sob ``root``, em ordem estável (pasta e nome)."""
    for folder, dirs, names in os.walk(os.path.expanduser(root)):
        dirs.sort()
        for name in sorted(names):
            if os.path.splitext(name)[1].lower() in EXTENSOES:
                yield os.path.join(folder, name)


def _resumo(valores: list[str] | None) -> str:
    if not valores:
        return "(ausente)"
    texto = " | ".join(valores)
    if len(texto) > 80:
        texto = texto[:77] + "..."
    return repr(texto)


def extrair_ids(tags: dict[str, list[str]]) -> tuple[Optional[int], Optional[int]]:
    """(track_id, album_id) das tags gravadas: ID direto ou link/COMMENT."""

    def _id(chave: str, padrao: re.Pattern) -> Optional[int]:
        for valor in tags.get(chave, []):
            if str(valor).strip().isdigit():
                return int(str(valor).strip())
        for fonte in ("TIDAL_TRACK_URL", "TIDAL_ALBUM_URL", "COMMENT"):
            for valor in tags.get(fonte, []):
                achado = padrao.search(str(valor))
                if achado:
                    return int(achado.group(1))
        return None

    return _id("TIDALTRACKID", _RE_TRACK_URL), _id("TIDALALBUMID", _RE_ALBUM_URL)


def _dicionario_normalizacao(antes: dict[str, list[str]]) -> dict[str, Any]:
    """Dicionário a regravar: só campos conhecidos, prontos p/ normalizar.

    Campo multivalorado com UM valor vai como texto (``"A, B"``), não como
    lista: o núcleo grava sequência como está, e é o texto que ele quebra em
    valores múltiplos protegendo nomes com vírgula. Com vários valores, a
    lista vai como está (já é multivalorado de verdade).
    """
    from ultra_core.tags import CAMPOS_MULTI_VALOR_PADRAO  # noqa: PLC0415

    dicionario: dict[str, Any] = {}
    for chave, valores in antes.items():
        if chave not in CAMPOS_NORMALIZADOS:
            continue
        if chave in CAMPOS_MULTI_VALOR_PADRAO and len(valores) == 1:
            dicionario[chave] = valores[0]
        else:
            dicionario[chave] = list(valores)
    return dicionario


def _esperado(
    antes: dict[str, list[str]], dicionario: dict[str, Any], ext: str,
    remover: frozenset = frozenset(), settings: Any = None,
) -> dict[str, list[str]]:
    """Como os campos ficam depois da regravação (prévia exata do diff).

    Espelha o que ``gravar_tags`` faz com o dicionário entregue: normalização
    de valores (multivalorado, espaços), ``YEAR``/``DATE`` no MP3/M4A (data
    completa vence; ano sozinho vira a data), remoção explícita (incl. os
    campos desligados pelos toggles do config) e link tags do Tidal
    sincronizadas com o COMMENT entregue (ou o existente), salvo se
    ``no_link_tags``/``no_album_url_tag`` desligarem a derivação.
    """
    from ultra_core.tags import normalizar_tags, urls_do_comentario  # noqa: PLC0415

    vocabulario = vocabulario_tidal()
    remover = frozenset(remover) | _campos_desligados(settings)
    novas = normalizar_tags(dicionario, _opcoes(settings))
    for chave in remover:
        novas.pop(chave, None)
    if ext != ".flac":
        if novas.get("DATE"):
            novas.pop("YEAR", None)
        elif novas.get("YEAR"):
            novas["DATE"] = novas.pop("YEAR")
    if ext == ".m4a":
        # tmpo/rtng são inteiros no contêiner: "120.0" volta como "120".
        for chave in ("BPM", "ITUNESADVISORY"):
            if novas.get(chave):
                try:
                    novas[chave] = [str(int(float(novas[chave][0])) or 1)
                                    if chave == "ITUNESADVISORY"
                                    else str(int(float(novas[chave][0])))]
                except ValueError:
                    pass
    comentario = dicionario.get("COMMENT")
    if comentario is None:
        comentario = "\n".join(antes.get("COMMENT", []))
    elif isinstance(comentario, (list, tuple)):
        comentario = "\n".join(comentario)
    urls = urls_do_comentario(str(comentario), vocabulario)
    for campo in vocabulario.campos_link:
        if campo in remover:
            novas.pop(campo, None)  # toggle desligou: nem deriva do COMMENT
        elif getattr(settings, "no_link_tags", False):
            pass  # sem derivação; o que já estava fica (remover já tirou)
        elif campo in urls:
            novas[campo] = [urls[campo]]
        elif campo not in dicionario:
            novas.pop(campo, None)
    return novas


def _mudancas(
    antes: dict[str, list[str]], dicionario: dict[str, Any], ext: str,
    remover: frozenset = frozenset(), settings: Any = None,
) -> list[str]:
    esperado = _esperado(antes, dicionario, ext, remover, settings)
    chaves = sorted(
        set(esperado) | set(remover) | _campos_desligados(settings)
        | set(vocabulario_tidal().campos_link)
    )
    return [
        f"{chave}: {_resumo(antes.get(chave))} -> {_resumo(esperado.get(chave))}"
        for chave in chaves
        if antes.get(chave) != esperado.get(chave)
    ]


def _rotulo(antes: dict[str, list[str]], path: str) -> str:
    artista = (antes.get("ARTIST") or [""])[0]
    titulo = (antes.get("TITLE") or [""])[0]
    return f"{artista} - {titulo}".strip(" -") or os.path.basename(path)


def processar_arquivo(path: str, *, dry_run: bool = False,
                      settings: Any = None) -> ResultadoArquivo:
    """Normalização local (sem rede) de um arquivo: lê, diffa e regrava.

    Regrava mesmo sem mudança de valor: a normalização também é do
    contêiner (frame/átomo no lugar certo), e o relatório separa quem só
    foi regravado de quem mudou de valor. Capa e vocabulário alheio são
    preservados pelo núcleo (``capa=None`` + padrão de preservação).
    Campo desligado por toggle ``no_*_tag`` do config sai do arquivo.
    """
    from ultra_core.tags import gravar_tags, ler_tags  # noqa: PLC0415

    vocabulario = vocabulario_tidal()
    antes = ler_tags(path, vocabulario)
    ext = os.path.splitext(path)[1].lower()
    dicionario = _dicionario_normalizacao(antes)
    for chave in _campos_desligados(settings):
        dicionario.pop(chave, None)
    resultado = ResultadoArquivo(
        path=path, rotulo=_rotulo(antes, path),
        mudancas=_mudancas(antes, dicionario, ext, settings=settings),
        fonte="local",
    )
    if not dry_run:
        gravar_tags(path, dicionario, capa=None,
                    opcoes=_opcoes(settings), vocabulario=vocabulario)
    return resultado


def _dicionario_da_api(
    antes: dict[str, list[str]], track: Any, album: Any, ext: str,
    settings: Any = None,
) -> tuple[dict[str, Any], frozenset]:
    """Dicionário remontado da API + chaves velhas a remover.

    Ver o topo do módulo: COMMENT existente preservado (+ links que
    faltam, salvo se os toggles de link estiverem desligados),
    letra/gênero/ReplayGain de álbum fora do dicionário (ficam, salvo
    toggle ``no_*_tag`` ligado). ``settings`` vai ao ``build_tags``,
    como no download: toggle desligado omite o campo e a remoção tira
    o valor velho.
    """
    from tidal_dl.metadata import build_tags  # noqa: PLC0415
    from tidal_dl.models import Stream  # noqa: PLC0415

    # Sem manifesto de playback não há qualidade entregue p/ alegar: o
    # Stream sintético só carrega o formato do contêiner e o ReplayGain
    # da faixa que a API expõe no modelo.
    stream = Stream(
        track_id=track.id, quality="", codec="flac" if ext == ".flac" else "aac",
        urls=[], replay_gain=track.replay_gain, peak=track.peak,
    )
    tags = build_tags(track, album, stream, settings=settings)
    for chave in _campos_desligados(settings):
        tags.pop(chave, None)
    comentario_antigo = "\n".join(antes.get("COMMENT", [])).strip()
    if comentario_antigo:
        linhas = comentario_antigo.splitlines()
        for linha in tags.get("COMMENT", "").splitlines():
            rotulo = linha.split(":", 1)[0] + ":"
            if getattr(settings, "no_link_tags", False):
                continue  # não acrescenta linha de link nova
            if (rotulo == "Álbum Tidal:"
                    and getattr(settings, "no_album_url_tag", False)):
                continue
            if rotulo in ("Faixa Tidal:", "Álbum Tidal:", "Artista Tidal:") and not any(
                existente.startswith(rotulo) for existente in linhas
            ):
                linhas.append(linha)
        tags["COMMENT"] = "\n".join(linhas)
    remover = frozenset(
        chave for chave in CAMPOS_DA_API if chave not in tags
    ) | (frozenset({"YEAR"}) if tags.get("DATE") else frozenset())
    remover |= _campos_desligados(settings)
    return tags, remover


class _CacheAlbuns:
    """Álbum/faixas por ID, compartilhado entre workers (uma consulta só)."""

    def __init__(self, api: Any):
        self.api = api
        self._albuns: dict[int, Any] = {}
        self._faixas: dict[int, list] = {}
        self._lock = asyncio.Lock()

    async def album(self, album_id: int) -> Any:
        async with self._lock:
            if album_id not in self._albuns:
                self._albuns[album_id] = await self.api.get_album(album_id)
            return self._albuns[album_id]

    async def faixas(self, album_id: int) -> list:
        async with self._lock:
            if album_id not in self._faixas:
                self._faixas[album_id] = await self.api.get_album_tracks(album_id)
            return self._faixas[album_id]


def _casar_faixa(faixas: list, antes: dict[str, list[str]]) -> Optional[Any]:
    """Faixa do álbum que casa com as tags locais (número/disco ou título)."""

    def _int(chave: str) -> Optional[int]:
        valores = antes.get(chave) or []
        if valores:
            numero = str(valores[0]).split("/")[0].strip()
            if numero.isdigit():
                return int(numero)
        return None

    numero, disco = _int("TRACKNUMBER"), _int("DISCNUMBER") or 1
    if numero:
        for faixa in faixas:
            if faixa.track_number == numero and (faixa.volume_number or 1) == disco:
                return faixa
    titulo = ((antes.get("TITLE") or [""])[0]).strip().casefold()
    if titulo:
        for faixa in faixas:
            if faixa.full_title.strip().casefold() == titulo:
                return faixa
    return None


async def _processar_com_api(
    path: str, api: Any, cache: _CacheAlbuns, *, dry_run: bool,
    diario: Any = None, settings: Any = None,
) -> ResultadoArquivo:
    """Retagueia um arquivo pela API; sem ID identificável, normaliza local."""
    from ultra_core.tags import gravar_tags, ler_tags  # noqa: PLC0415

    vocabulario = vocabulario_tidal()
    antes = await asyncio.to_thread(ler_tags, path, vocabulario)
    track_id, album_id = extrair_ids(antes)
    track = None
    if track_id:
        track = await api.get_track(track_id)
        album_id = track.album_id or album_id
    elif album_id:
        track = _casar_faixa(await cache.faixas(album_id), antes)
    if track is None or not album_id:
        snap = (
            await asyncio.to_thread(diario.snapshot, path)
            if diario is not None and not dry_run else None
        )
        resultado = await asyncio.to_thread(
            processar_arquivo, path, dry_run=dry_run, settings=settings
        )
        if diario is not None and not dry_run:
            await asyncio.to_thread(diario.record, snap)
        resultado.status = "sem_id"
        return resultado
    album = await cache.album(album_id)
    ext = os.path.splitext(path)[1].lower()
    dicionario, remover = _dicionario_da_api(
        antes, track, album, ext, settings=settings)
    resultado = ResultadoArquivo(
        path=path, rotulo=_rotulo(antes, path),
        mudancas=_mudancas(antes, dicionario, ext, remover,
                           settings=settings),
        fonte="api",
    )
    if not dry_run:
        snap = (
            await asyncio.to_thread(diario.snapshot, path)
            if diario is not None else None
        )
        await asyncio.to_thread(
            gravar_tags, path, dicionario, capa=None,
            opcoes=_opcoes(settings, remover), vocabulario=vocabulario,
        )
        if diario is not None:
            await asyncio.to_thread(diario.record, snap)
    return resultado


async def cmd_tags(
    args: Any,
    *,
    directory: str,
    settings: Any = None,
    api: Any = None,
    journal_base: Optional[str] = None,
) -> int:
    from tidal_dl.retro_journal import DiarioRetro, abrir_progresso, cmd_undo  # noqa: PLC0415

    root = os.path.expanduser(getattr(args, "DIR", None) or directory)
    desfazer = cmd_undo(journal_base, "tags", args, ui)
    if desfazer is not None:
        return desfazer
    if not os.path.isdir(root):
        ui.error(f"Pasta não encontrada: {root}")
        return 1
    dry = bool(getattr(args, "dry_run", False))
    offline = bool(getattr(args, "offline", False))
    limit = int(getattr(args, "limit", None) or 0)
    workers = int(
        getattr(args, "max_workers", None)
        or getattr(settings, "max_workers", None)
        or 1
    )
    workers = max(1, min(workers, 3))  # máximo efetivo, igual ao qobuz
    usar_api = api is not None and not offline

    progresso = abrir_progresso(
        journal_base, "tags", root,
        resume=bool(getattr(args, "resume", False)),
        incremental=bool(getattr(args, "incremental", False)),
        dry_run=dry, ui=ui,
    )
    files = list(iter_tag_files(root))
    pulados = 0
    if progresso is not None:
        files, pulados = progresso.filter_pending(files)
    if limit > 0:
        files = files[:limit]

    diario = None
    if journal_base and not dry and not getattr(args, "no_undo", False):
        try:
            diario = DiarioRetro.create(journal_base, "tags", root)
        except OSError as exc:
            ui.error(
                f"Não foi possível criar o registro para desfazer ({exc}). "
                "Nada foi alterado. Use --no-undo para rodar sem backup."
            )
            return 1

    stats = {"regravados": 0, "api": 0, "local": 0, "com_mudancas": 0,
             "sem_mudancas": 0, "sem_id": 0, "falhas": 0}
    ui.banner("TIDAL-DL-ULTRA  ·  TAGS RETROATIVAS")
    ui.kv("Pasta", root)
    ui.kv("Arquivos", f"{len(files)}" + (f" (+{pulados} pulados)" if pulados else ""))
    if dry:
        modo = "simulação (--dry-run)"
    elif usar_api:
        modo = "retaguear pela API do Tidal (IDs gravados/link tags)"
    elif offline:
        modo = "normalizar local (--offline, sem rede)"
    else:
        modo = "normalizar local (sem login; rode `tidal-dl login` p/ a API)"
    ui.kv("Modo", modo)
    ui.kv("Multi-tags",
          "ATIVADO" if getattr(settings, "multi_value_tags", False)
          else "DESATIVADO")
    if workers > 1:
        ui.kv("Workers", workers)

    cache = _CacheAlbuns(api) if usar_api else None
    semaforo = asyncio.Semaphore(workers)

    async def processar(index: int, path: str) -> None:
        async with semaforo:
            try:
                if usar_api and cache is not None:
                    resultado = await _processar_com_api(
                        path, api, cache, dry_run=dry, diario=diario,
                        settings=settings,
                    )
                else:
                    snap = (
                        await asyncio.to_thread(diario.snapshot, path)
                        if diario is not None and not dry else None
                    )
                    resultado = await asyncio.to_thread(
                        processar_arquivo, path, dry_run=dry,
                        settings=settings,
                    )
                    if diario is not None and not dry:
                        await asyncio.to_thread(diario.record, snap)
            except Exception as exc:
                stats["falhas"] += 1
                ui.error(f"[{index}/{len(files)}] {path}: {exc}")
                if progresso is not None:
                    progresso.record(path, "falha")
                return
        rotulo = f"[{index}/{len(files)}] {resultado.rotulo}"
        stats[resultado.fonte] += 1
        if resultado.status == "sem_id":
            stats["sem_id"] += 1
        if resultado.mudancas:
            stats["com_mudancas"] += 1
            ui.info(f"{rotulo}: {'regravaria' if dry else 'regravado'} com "
                    f"{len(resultado.mudancas)} mudança(s)"
                    + (" (API)" if resultado.fonte == "api" else " (local)"))
            for mudanca in resultado.mudancas:
                ui.detail(mudanca, indent=6)
        else:
            stats["sem_mudancas"] += 1
            ui.skip(f"{rotulo}: já normalizado"
                    + ("" if dry else " (regravado sem mudança de valor)"))
        if not dry:
            stats["regravados"] += 1
        if progresso is not None:
            progresso.record(path, resultado.status)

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
        ("regravados", "Regravados"), ("api", "Pela API"),
        ("local", "Só normalização local"), ("sem_id", "Sem ID do Tidal"),
        ("com_mudancas", "Com mudanças"), ("sem_mudancas", "Já normalizados"),
        ("falhas", "Falhas"),
    ):
        ui.kv(label, stats[key])
    if diario is not None and diario.recorded:
        ui.kv("Undo", f"{diario.recorded} arquivo(s) -- `tidal-dl tags --undo` desfaz")
    return 1 if stats["falhas"] else 0
