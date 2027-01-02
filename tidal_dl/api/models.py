"""Modelos tipados das respostas da API v1 do Tidal.

Tolerantes de propósito: campo ausente/None vira valor neutro, nunca
``KeyError`` -- a API do Tidal muda sem aviso e uma faixa com metadado faltando
não pode derrubar o álbum inteiro.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from ultra_core.biblioteca.nomes import rotulo_release_type

from tidal_dl.auxiliares.marcador_explicito import titulo_versao_canonico
from tidal_dl.configuracao.constants import QUALITY_BY_NAME


def _int(v: Any, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _optional_positive_int(v: Any) -> Optional[int]:
    try:
        numero = int(v)
        return numero if numero > 0 else None
    except (TypeError, ValueError):
        return None


def _float(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _text_values(value: Any) -> list[str]:
    """Lê campos de texto/listas tolerando objetos e sentinelas vazios da API."""
    if isinstance(value, dict):
        value = value.get("name") or value.get("title") or value.get("value")
    values = value if isinstance(value, (list, tuple, set)) else [value]
    result: list[str] = []
    for item in values:
        if isinstance(item, dict):
            item = item.get("name") or item.get("title") or item.get("value")
        texto = str(item or "").strip()
        if texto and texto.casefold() not in {"none", "null", "undefined", "n/a"}:
            if texto not in result:
                result.append(texto)
    return result


def with_version(title: str, version: Optional[str]) -> str:
    """``"Song"`` + ``"Remastered"`` -> ``"Song (Remastered)"`` (sem duplicar)."""
    title = (title or "").strip()
    version = (version or "").strip()
    if version and version.lower() not in title.lower():
        return f"{title} ({version})"
    return title


@dataclass
class Artist:
    id: int = 0
    name: str = "Unknown"
    type: Optional[str] = None

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> "Artist":
        if not isinstance(d, dict) or not d:
            return cls()
        return cls(_int(d.get("id")), str(d.get("name") or "Unknown"), d.get("type"))


def join_artists(artists: list[Artist], fallback: str = "Unknown") -> str:
    names = [a.name for a in artists if a.name]
    return ", ".join(dict.fromkeys(names)) or fallback


def artista_principal(artists: list[Artist], fallback: str = "Unknown") -> str:
    """Só o 1º artista principal (``MAIN``), p/ o nome da pasta.

    A escolha é pela lista estruturada da API, nunca cortando texto na
    vírgula: nome com vírgula (Tyler, The Creator) fica intacto e
    compilação continua ``Various Artists``. Tags, créditos, relatório
    e nome do arquivo seguem com todos (``join_artists``).
    """
    validos = [a for a in artists if a.name and a.name.strip().casefold() not in {"unknown", "none", "null"}]
    principais = [a for a in validos if (a.type or "").strip().upper() == "MAIN"]
    escolhidos = principais or validos
    if escolhidos:
        return escolhidos[0].name.strip()
    return (fallback or "").strip() or "Unknown"


@dataclass
class Album:
    id: int
    title: str
    version: str = ""
    artist: Artist = field(default_factory=Artist)
    artists: list[Artist] = field(default_factory=list)
    cover: Optional[str] = None
    video_cover: Optional[str] = None  # canvas do álbum (videoCover), quando a API traz
    release_date: str = ""
    duration: int = 0
    number_of_tracks: int = 0
    number_of_volumes: int = 1
    explicit: bool = False
    audio_quality: str = ""
    audio_modes: list[str] = field(default_factory=list)
    # Tags de "mediaMetadata" (ex.: LOSSLESS, HIRES_LOSSLESS, DOLBY_ATMOS) --
    # sinal DIFERENTE de audio_quality/audio_modes. audio_quality/audio_modes
    # dizem qual e' o mix "principal"/default retornado pela API; tags dizem
    # quais formatos de entrega EXISTEM pra esse conteudo. Um album pode ter
    # audio_quality="HI_RES_LOSSLESS" (mix estereo e' o principal) e AINDA
    # ASSIM ter um mix Dolby Atmos disponivel só' visivel aqui -- sem checar
    # tags, esse album nunca tentava o tier Atmos (ver is_dolby_atmos() em
    # downloader.py). Mesmo campo que o tiddl usa (Track.MediaMetadata.tags).
    media_metadata_tags: list[str] = field(default_factory=list)
    type: str = "ALBUM"
    upc: str = ""
    copyright: str = ""
    label: str = ""
    url: str = ""
    genres: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict) -> "Album":
        d = d or {}
        bruto = d.get("mediaMetadata")
        media_metadata = bruto if isinstance(bruto, dict) else {}
        return cls(
            id=_int(d.get("id")),
            title=str(d.get("title") or "Unknown"),
            version=str(d.get("version") or ""),
            artist=Artist.from_dict(d.get("artist")),
            artists=[Artist.from_dict(a) for a in (d.get("artists") or [])],
            cover=d.get("cover"),
            video_cover=d.get("videoCover") if isinstance(d.get("videoCover"), str) else None,
            release_date=str(d.get("releaseDate") or d.get("streamStartDate") or "")[:10],
            duration=_int(d.get("duration")),
            number_of_tracks=_int(d.get("numberOfTracks")),
            number_of_volumes=max(1, _int(d.get("numberOfVolumes"), 1)),
            explicit=bool(d.get("explicit")),
            audio_quality=str(d.get("audioQuality") or "").upper(),
            audio_modes=[str(m).upper() for m in (d.get("audioModes") or [])],
            media_metadata_tags=[str(t).upper() for t in (media_metadata.get("tags") or [])],
            type=str(d.get("type") or "ALBUM").upper(),
            upc=str(d.get("upc") or ""),
            copyright=str(d.get("copyright") or ""),
            label=str(d.get("label") or ""),
            url=str(d.get("url") or ""),
            genres=_text_values(d.get("genres") or d.get("genre")),
        )

    @property
    def full_title(self) -> str:
        return with_version(self.title, self.version)

    @property
    def titulo_exibicao(self) -> str:
        """Título p/ exibição: 🅴 último token se explícito, nenhum se limpo.

        Busca, painéis/árvore/resumo do terminal e nome do Atalho
        mostram este; ``full_title`` continua cru p/ pasta, busca de
        capa/gênero e identidade. ``[E]`` da API nunca sai: legado é
        deduplicado/movido p/ ``🅴`` no fim ou removido se limpo.
        """
        return titulo_versao_canonico(self.title, self.version, bool(self.explicit))

    @property
    def album_artist(self) -> str:
        main = [a for a in self.artists if (a.type or "").upper() == "MAIN"]
        return join_artists(main or self.artists, self.artist.name)

    @property
    def artista_principal_pasta(self) -> str:
        """Artista da pasta: só o 1º principal (tags/arquivo com todos)."""
        return artista_principal(self.artists, self.artist.name)

    @property
    def year(self) -> str:
        return self.release_date[:4] or "0000"

    @property
    def release_type(self) -> str:
        """Rótulo único de release type (heurística do qobuz, via ultra-core).

        Palavras-chave no título/versão (live, greatest hits, "... EP") e a
        contagem real de faixas (<=3 Single, 4-7 EP, >7 Album) valem mais
        que o ``type`` da API -- o mesmo álbum cai na mesma pasta nos dois
        programas. Sem contagem, cai para duração e depois para o ``type``.
        """
        return rotulo_release_type(
            self.type,
            track_count=self.number_of_tracks,
            title=self.title,
            version=self.version,
            duration_seconds=self.duration,
        )

    @property
    def max_quality_rank(self) -> Optional[int]:
        return QUALITY_BY_NAME.get(self.audio_quality)


@dataclass
class Track:
    id: int
    title: str
    version: str = ""
    artist: Artist = field(default_factory=Artist)
    artists: list[Artist] = field(default_factory=list)
    album_id: int = 0
    album_title: str = ""
    album_cover: Optional[str] = None
    album_video_cover: Optional[str] = None
    track_number: int = 0
    volume_number: int = 1
    duration: int = 0
    explicit: bool = False
    isrc: str = ""
    audio_quality: str = ""
    audio_modes: list[str] = field(default_factory=list)
    # Ver comentário equivalente em Album.media_metadata_tags.
    media_metadata_tags: list[str] = field(default_factory=list)
    copyright: str = ""
    replay_gain: Optional[float] = None
    peak: Optional[float] = None
    stream_ready: bool = True
    allow_streaming: bool = True
    bpm: Optional[int] = None
    url: str = ""
    genres: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict) -> "Track":
        d = d or {}
        bruto_album = d.get("album")
        album = bruto_album if isinstance(bruto_album, dict) else {}
        bruto_meta = d.get("mediaMetadata")
        media_metadata = bruto_meta if isinstance(bruto_meta, dict) else {}
        return cls(
            id=_int(d.get("id")),
            title=str(d.get("title") or "Unknown"),
            version=str(d.get("version") or ""),
            artist=Artist.from_dict(d.get("artist")),
            artists=[Artist.from_dict(a) for a in (d.get("artists") or [])],
            album_id=_int(album.get("id")),
            album_title=str(album.get("title") or ""),
            album_cover=album.get("cover"),
            album_video_cover=album.get("videoCover") if isinstance(album.get("videoCover"), str) else None,
            track_number=_int(d.get("trackNumber")),
            volume_number=max(1, _int(d.get("volumeNumber"), 1)),
            duration=_int(d.get("duration")),
            explicit=bool(d.get("explicit")),
            isrc=str(d.get("isrc") or ""),
            audio_quality=str(d.get("audioQuality") or "").upper(),
            audio_modes=[str(m).upper() for m in (d.get("audioModes") or [])],
            media_metadata_tags=[str(t).upper() for t in (media_metadata.get("tags") or [])],
            copyright=str(d.get("copyright") or ""),
            replay_gain=_float(d.get("replayGain")),
            peak=_float(d.get("peak")),
            stream_ready=d.get("streamReady", True) is not False,
            allow_streaming=d.get("allowStreaming", True) is not False,
            bpm=_int(d.get("bpm")) or None,
            url=str(d.get("url") or ""),
            genres=_text_values(d.get("genres") or d.get("genre")),
        )

    @property
    def full_title(self) -> str:
        return with_version(self.title, self.version)

    @property
    def titulo_exibicao(self) -> str:
        """Título p/ exibição: 🅴 último token se explícito, nenhum se limpo.

        Busca, painéis/árvore/resumo do terminal e nome do Atalho
        mostram este; ``full_title`` continua cru p/ pasta, busca de
        capa/gênero e identidade. ``[E]`` da API nunca sai: legado é
        deduplicado/movido p/ ``🅴`` no fim ou removido se limpo.
        """
        return titulo_versao_canonico(self.title, self.version, bool(self.explicit))

    @property
    def artist_names(self) -> str:
        return join_artists(self.artists, self.artist.name)

    @property
    def available(self) -> bool:
        return self.stream_ready and self.allow_streaming


@dataclass
class Video:
    """Vídeo musical do Tidal (endpoint ``videos/{id}``)."""

    id: int
    title: str
    version: str = ""
    artist: Artist = field(default_factory=Artist)
    artists: list[Artist] = field(default_factory=list)
    duration: int = 0
    explicit: bool = False
    release_date: str = ""
    quality: str = ""  # "HIGH" | "MEDIUM" | "LOW" (o que a API devolveu como audioQuality/max)
    volume_number: Optional[int] = None
    track_number: Optional[int] = None
    stream_ready: bool = True
    allow_streaming: bool = True
    # Álbum do vídeo, quando a API o traz (aninhado ou plano). Sem
    # inventar: ausente fica 0/"" e o destino cai p/ a pasta do artista.
    album_id: int = 0
    album_title: str = ""
    album_version: str = ""
    album_artist: Artist = field(default_factory=Artist)
    album_artists: list[Artist] = field(default_factory=list)
    album_release_date: str = ""
    album_cover: Optional[str] = None
    album_copyright: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> "Video":
        d = d or {}
        bruto_album = d.get("album")
        album = bruto_album if isinstance(bruto_album, dict) else {}
        return cls(
            id=_int(d.get("id")),
            title=str(d.get("title") or "Unknown Video"),
            version=str(d.get("version") or ""),
            artist=Artist.from_dict(d.get("artist")),
            artists=[Artist.from_dict(a) for a in (d.get("artists") or [])],
            duration=_int(d.get("duration")),
            explicit=bool(d.get("explicit")),
            release_date=str(d.get("releaseDate") or d.get("streamStartDate") or "")[:10],
            quality=str(d.get("quality") or "").upper(),
            volume_number=_optional_positive_int(d.get("volumeNumber")),
            track_number=_optional_positive_int(d.get("trackNumber")),
            stream_ready=d.get("streamReady", True) is not False,
            allow_streaming=d.get("allowStreaming", True) is not False,
            album_id=_int(album.get("id") or d.get("albumId") or d.get("album_id")),
            album_title=str(album.get("title") or d.get("albumTitle") or d.get("album_title") or ""),
            album_version=str(album.get("version") or ""),
            album_artist=Artist.from_dict(album.get("artist")),
            album_artists=[Artist.from_dict(a) for a in (album.get("artists") or [])],
            album_release_date=str(album.get("releaseDate") or album.get("streamStartDate") or "")[:10],
            album_cover=album.get("cover") if isinstance(album.get("cover"), str) else None,
            album_copyright=str(album.get("copyright") or ""),
        )

    @property
    def full_title(self) -> str:
        return with_version(self.title, self.version)

    @property
    def titulo_exibicao(self) -> str:
        """Título p/ exibição: 🅴 último token se explícito, nenhum se limpo.

        Busca, painéis/árvore/resumo do terminal e nome do Atalho
        mostram este; ``full_title`` continua cru p/ pasta, busca de
        capa/gênero e identidade. ``[E]`` da API nunca sai: legado é
        deduplicado/movido p/ ``🅴`` no fim ou removido se limpo.
        """
        return titulo_versao_canonico(self.title, self.version, bool(self.explicit))

    @property
    def artist_names(self) -> str:
        return join_artists(self.artists, self.artist.name)

    @property
    def artista_principal_pasta(self) -> str:
        """Artista da pasta: só o 1º principal (tags/arquivo com todos)."""
        return artista_principal(self.artists, self.artist.name)

    def album_conhecido(self) -> Optional[Album]:
        """Álbum montado do que a resposta do vídeo já trouxe, se basta.

        Com título conhecido não precisa de outra chamada; só o ID
        pede ``get_album`` (quem chama decide buscar). Sem título,
        devolve ``None`` em vez de inventar pasta de álbum.
        """
        if not self.album_title.strip():
            return None
        return Album(
            id=self.album_id,
            title=self.album_title,
            version=self.album_version,
            artist=self.album_artist,
            artists=list(self.album_artists),
            cover=self.album_cover,
            release_date=self.album_release_date,
            copyright=self.album_copyright,
        )

    @property
    def year(self) -> str:
        return self.release_date[:4] or "0000"

    @property
    def available(self) -> bool:
        return self.stream_ready and self.allow_streaming


@dataclass
class Playlist:
    uuid: str
    title: str
    description: str = ""
    number_of_tracks: int = 0
    duration: int = 0
    creator: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> "Playlist":
        d = d or {}
        creator = d.get("creator") or {}
        return cls(
            uuid=str(d.get("uuid") or ""),
            title=str(d.get("title") or "Playlist"),
            description=str(d.get("description") or ""),
            number_of_tracks=_int(d.get("numberOfTracks")),
            duration=_int(d.get("duration")),
            creator=str(creator.get("name") or "") if isinstance(creator, dict) else "",
        )


@dataclass
class Mix:
    """Coleção ``pages/mix``: cabeçalho + itens na ordem da página.

    A resposta v1 é uma página (``rows`` → ``modules``): o módulo do
    cabeçalho traz ``mix`` (``id``/``title``/``subTitle``) e a lista vem
    em ``pagedList.items`` de módulo ``TRACK_LIST``/``VIDEO_LIST`` (item
    cru, como os clientes v1 leem) ou embrulhada ``{type, item}`` (o
    mesmo embrulho dos itens de playlist/álbum). Módulo de outro tipo
    sem item tipado não entra: prateleira de recomendação da página
    não é conteúdo do mix, e campo que a API não mandou não se inventa.
    """

    id: str
    title: str
    subtitle: str = ""
    items: list[Track | Video] = field(default_factory=list)

    @property
    def tracks(self) -> list[Track]:
        return [item for item in self.items if isinstance(item, Track)]

    @property
    def videos(self) -> list[Video]:
        return [item for item in self.items if isinstance(item, Video)]

    @property
    def duration(self) -> int:
        return sum(item.duration or 0 for item in self.items)

    @classmethod
    def from_page(cls, d: dict, mix_id: str = "") -> "Mix":
        pagina = d if isinstance(d, dict) else {}
        modulos: list[dict] = []
        for linha in pagina.get("rows") or []:
            if isinstance(linha, dict):
                modulos.extend(m for m in linha.get("modules") or [] if isinstance(m, dict))
        cabecalho: dict = {}
        for modulo in modulos:
            bruto = modulo.get("mix")
            if isinstance(bruto, dict) and bruto:
                cabecalho = bruto
                break
        itens: list[Track | Video] = []
        for modulo in modulos:
            paginada = modulo.get("pagedList")
            brutos = paginada.get("items") if isinstance(paginada, dict) else None
            if not isinstance(brutos, list):
                continue
            tipo_modulo = str(modulo.get("type") or "").strip().upper()
            padrao = ""
            if tipo_modulo == "TRACK_LIST":
                padrao = "track"
            elif tipo_modulo in ("VIDEO_LIST", "VIDEO_PLAYLIST", "VIDEO_ROW"):
                padrao = "video"
            for entrada in brutos:
                if not isinstance(entrada, dict):
                    continue
                tipo = padrao
                cru = entrada
                embrulhado = entrada.get("item")
                tipo_entrada = str(entrada.get("type") or "").strip().lower()
                if isinstance(embrulhado, dict) and tipo_entrada in ("track", "video"):
                    tipo, cru = tipo_entrada, embrulhado
                if tipo == "track":
                    faixa = Track.from_dict(cru)
                    if faixa.id:
                        itens.append(faixa)
                elif tipo == "video":
                    video = Video.from_dict(cru)
                    if video.id:
                        itens.append(video)
        titulo = str(cabecalho.get("title") or pagina.get("title") or "Mix").strip() or "Mix"
        subtitulo = str(cabecalho.get("subTitle") or pagina.get("subTitle") or "").strip()
        return cls(
            id=str(cabecalho.get("id") or pagina.get("id") or mix_id or ""),
            title=titulo,
            subtitle=subtitulo,
            items=itens,
        )


@dataclass
class Page:
    """Uma página de resultado paginado (``items``/``totalNumberOfItems``)."""

    items: list[dict]
    total: int
    limit: int
    offset: int

    @property
    def has_more(self) -> bool:
        return self.offset + len(self.items) < self.total

    @classmethod
    def from_dict(cls, d: dict) -> "Page":
        d = d or {}
        return cls(
            items=list(d.get("items") or []),
            total=_int(d.get("totalNumberOfItems")),
            limit=_int(d.get("limit")),
            offset=_int(d.get("offset")),
        )


@dataclass
class Stream:
    """Manifesto decodificado, pronto para baixar."""

    track_id: int
    quality: str  # tier de fato entregue (ex.: "LOSSLESS") -- vem de audioQuality
    codec: str  # "flac", "aac", "mp4a.40.2"...
    urls: list[str]  # BTS: 1 URL. DASH: [init, seg1, seg2, ...]
    is_dash: bool = False
    bit_depth: Optional[int] = None
    sample_rate: Optional[int] = None
    replay_gain: Optional[float] = None
    peak: Optional[float] = None
    album_replay_gain: Optional[float] = None
    album_peak: Optional[float] = None
    # "STEREO" ou "DOLBY_ATMOS" -- vem de audioMode, campo SEPARADO de
    # audioQuality na resposta da Tidal (ver playbackinfopostpaywall). Os
    # dois nunca se misturam: audioQuality nunca vale "DOLBY_ATMOS" (não é
    # um valor válido do enum), então checar `quality == "DOLBY_ATMOS"``
    # nunca detecta nada -- é audio_mode que tem que ser checado.
    audio_mode: str = ""
    # Atmos CONFIRMADO pelo playback: audioMode=DOLBY_ATMOS, ou o tier
    # Atmos pedido pelo catálogo da faixa e confirmado pelo stream
    # Dolby devolvido (manifest.resolve_stream). Codec ec-3 sozinho
    # não liga isto -- é EAC3 até prova em contrário.
    atmos: bool = False
    # Bitrate real quando alguma fonte o informa (probe do arquivo ou
    # ``bandwidth`` do MPD p/ codec com perda); sem fonte, fica None,
    # sem default.
    bitrate_kbps: Optional[int] = None
    # DASH SegmentBase: um MP4 único no CDN (init+segmentos são faixas
    # de bytes do mesmo arquivo). Baixa em streaming com Range/retomada
    # como o BTS -- nunca o arquivo inteiro residente como um segmento
    # -- mas o remux fMP4->FLAC continua valendo (``is_dash``).
    arquivo_unico: bool = False
    # Faixa de bytes (início, fim inclusivo) por URL de ``urls``, quando
    # o manifesto a declara (SegmentList ``mediaRange``/init ``range``);
    # lista vazia ou item ``None`` = arquivo/segmento inteiro.
    faixas_bytes: list[Optional[tuple[int, int]]] = field(default_factory=list)

    @property
    def is_flac(self) -> bool:
        return "flac" in self.codec.lower()

    @property
    def extension(self) -> str:
        return "flac" if self.is_flac else "m4a"
