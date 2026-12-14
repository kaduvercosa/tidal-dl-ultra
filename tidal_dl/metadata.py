"""Tags de áudio (FLAC/M4A) e capa.

A montagem dos tags (``build_tags``) é PURA e testável e continua aqui: é o
vocabulário do Tidal (ISRC, BARCODE, ReplayGain, ``TIDALTRACKID``/
``TIDALALBUMID`` para o ``scan`` casar por tag). A GRAVAÇÃO é delegada ao
núcleo compartilhado (``ultra_core.tags.gravar_tags``, Fase 2), com o
vocabulário do Tidal descrito em ``vocabulario_tidal()``; os imports são
tardios, como os do ``mutagen`` eram, para o programa abrir mesmo sem as
dependências de tags (quem chama avisa e mantém o arquivo).

Comportamento do caminho de download (unificação com o qobuz-dl-ultra,
lote 1): ``preservar_desconhecidas=True``, igual ao qobuz -- tag que já
estava no arquivo e não está no dicionário (desconhecida ou de outro
vocabulário, ex.: ``QOBUZTRACKID`` ao retaguear) sobrevive, e a capa
existente fica quando nenhuma nova é entregue. Sem ``--multi-tags``,
``ARTIST`` etc. continuam texto único ``"A, B"``; com a opção, os
artistas estruturados do modelo viram valores múltiplos de verdade no
mesmo campo (igual ao qobuz; não há campos plurais ARTISTS/...). Os
toggles ``--no-*-tag`` omitem a tag correspondente; gênero, compositor,
regente, conjunto, obra e créditos não têm dado no modelo da API v1
(ver ``build_tags``), então esses toggles hoje só garantem a omissão.
O COMMENT
técnico segue o mesmo formato do qobuz (``Fonte:``/``Qualidade:``/...),
com o vocabulário do Tidal; as link tags ``TIDAL_*_URL`` derivam dele no
núcleo.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

from tidal_dl.constants import DOLBY_ATMOS_TIER, DOLBY_CODECS, QUALITY_BY_NAME, QUALITY_LABELS
from tidal_dl.models import Album, Stream, Track, Video

logger = logging.getLogger(__name__)


def image_mime(data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return "image/jpeg"


def _db(v: Optional[float]) -> Optional[str]:
    # Formato cru, igual ao qobuz-dl-ultra: o valor como veio da API, sem
    # arredondar para 2 casas (``-7.123456 dB``, não ``-7.12 dB``).
    return f"{v} dB" if v is not None else None


def _peak(v: Optional[float]) -> Optional[str]:
    return f"{v}" if v is not None else None


def _khz_label(rate_hz: float) -> str:
    khz = rate_hz / 1000
    return str(int(khz)) if float(khz).is_integer() else f"{khz:g}"


def _tamanho_legivel(n: int) -> str:
    # Mesmo espírito do humanize.naturalsize(binary=True) do qobuz.
    valor = float(n)
    for unidade in ("B", "KiB", "MiB", "GiB"):
        if valor < 1024 or unidade == "GiB":
            return f"{valor:.0f} {unidade}" if unidade == "B" else f"{valor:.1f} {unidade}"
        valor /= 1024
    return f"{valor:.1f} GiB"  # pragma: no cover


def _url_tidal(url: str, tipo: str, ident: int) -> str:
    """URL do modelo quando a API a deu; senão a canônica tidal.com/<tipo>/<id>."""
    if url:
        return url
    return f"https://tidal.com/{tipo}/{ident}" if ident else ""


def comentario_tecnico(
    track: Track,
    album: Album,
    stream: Stream,
    *,
    bit_depth: Optional[int] = None,
    sample_rate: Optional[int] = None,
    cover: Optional[bytes] = None,
    cover_size: Any = None,
    lyrics: str = "",
    lyrics_synced: str = "",
    lyrics_source: str = "",
) -> str:
    """COMMENT técnico no mesmo formato do qobuz-dl-ultra, vocabulário Tidal.

    Uma linha por item: fonte, qualidade entregue, máximo no serviço (só
    quando o catálogo oferece tier acima do entregue), hi-res, duração,
    tipo, lançamento, ID e URLs da faixa/álbum/artista (das quais o núcleo
    deriva as link tags), capa embutida e letra. O que o modelo não tem
    não é inventado: sem capa nova não há linha de capa, sem letra não há
    linha de letra.
    """
    codec = (stream.codec or "").lower()
    atmos = stream.audio_mode.upper() == DOLBY_ATMOS_TIER or any(
        dc in codec for dc in DOLBY_CODECS
    )
    bit = bit_depth if bit_depth is not None else stream.bit_depth
    rate = sample_rate if sample_rate is not None else stream.sample_rate
    qualidade = (stream.quality or "").upper()
    if atmos:
        linha_qualidade = "Dolby Atmos"
        hires = False
    else:
        if stream.is_flac:
            formato = "FLAC"
            if bit is None and qualidade == "LOSSLESS":
                bit, rate = 16, rate or 44100
            elif bit is None and qualidade in ("HI_RES", "HI_RES_LOSSLESS"):
                bit = 24 if qualidade == "HI_RES_LOSSLESS" else 16
        else:
            formato = "AAC"
            if bit is None:
                bit, rate = 16, rate or 44100
        # Mesmo desenho do qobuz: "FLAC 24-bit / 96 kHz / Estéreo".
        cabeca = f"{formato} {bit}-bit" if bit else formato
        partes = [cabeca]
        if rate:
            partes.append(f"{_khz_label(rate)} kHz")
        linha_qualidade = " / ".join(partes) + " / Estéreo"
        hires = bool((bit and bit > 16) or (rate and rate > 44100)) or (
            bit is None and qualidade in ("HI_RES", "HI_RES_LOSSLESS")
        )

    linhas = ["Fonte: Tidal", f"Qualidade: {linha_qualidade}"]
    rank_entregue = QUALITY_BY_NAME.get(qualidade)
    ranks_max = [
        r for r in (album.max_quality_rank, QUALITY_BY_NAME.get((track.audio_quality or "").upper()))
        if r is not None
    ]
    if not atmos and rank_entregue is not None and ranks_max and max(ranks_max) > rank_entregue:
        linhas.append(f"Máx. no Tidal: {QUALITY_LABELS[max(ranks_max)]}")
    dur = int(track.duration or 0)
    rel = album.release_date or ""
    if len(rel) >= 10 and rel[4] == "-" and rel[7] == "-":
        rel = f"{rel[8:10]}/{rel[5:7]}/{rel[:4]}"
    linhas.extend([
        f"Hi-res: {'Sim' if hires else 'Não'}",
        f"Duração: {dur // 60}:{dur % 60:02d}" if dur else "Duração: ?",
        f"Tipo: {album.release_type}",
        f"Lançamento: {rel or '?'}",
        f"Trk ID: {track.id or '?'}",
    ])
    artista_id = album.artist.id or track.artist.id
    for rotulo, url in (
        ("Faixa Tidal", _url_tidal(track.url, "track", track.id)),
        ("Álbum Tidal", _url_tidal(album.url, "album", album.id)),
        ("Artista Tidal", _url_tidal("", "artist", artista_id)),
    ):
        if url:
            linhas.append(f"{rotulo}: {url}")
    if cover:
        capa = f"Capa embutida: {_tamanho_legivel(len(cover))}"
        if cover_size:
            # "org" (default unificado) sai como no qobuz; número vira NxN.
            solicitada = (
                f"{cover_size}x{cover_size}"
                if str(cover_size).isdigit() else str(cover_size)
            )
            capa += f" | Solicitada: {solicitada}"
        linhas.append(capa)
        linhas.append("Capa: Tidal")
    if lyrics_source and (lyrics_synced or lyrics):
        linhas.append(
            f"Letra: {lyrics_source} ({'sincronizada' if lyrics_synced else 'sem sincronia'})"
        )
    return "\n".join(linhas)


def build_tags(
    track: Track,
    album: Album,
    stream: Optional[Stream] = None,
    *,
    total_tracks: Optional[int] = None,
    total_discs: Optional[int] = None,
    lyrics: str = "",
    lyrics_synced: str = "",
    lyrics_source: str = "",
    cover: Optional[bytes] = None,
    cover_size: Any = None,
    bit_depth: Optional[int] = None,
    sample_rate: Optional[int] = None,
    settings: Any = None,
    track_number: Optional[int] = None,
    musicbrainz_ids: Optional[dict] = None,
    incluir_comentario: bool = True,
) -> dict[str, Any]:
    """Dicionário ``CHAVE -> valor`` (estilo Vorbis). Valores vazios são omitidos.

    ``LYRICS`` prefere a versão SINCRONIZADA (LRC, ``[mm:ss.xx] ...``) quando
    ela existe -- a maioria dos players que leem essa tag mostra o texto
    igual mesmo sem suportar sincronia, e os poucos que suportam ganham a
    sincronia de graça. ANTES só a versão plana ia pra tag, mesmo quando uma
    versão sincronizada estava disponível (o ``.lrc`` avulso continua sendo
    a fonte "oficial" de sincronia pra quem prefere isso a um tag).
    ``UNSYNCEDLYRICS`` guarda sempre a versão plana à parte, pros players/
    taggers que procuram especificamente por ela.
    """
    # stream=None é o --tag-only: sem baixar o áudio não há manifesto;
    # replay gain vem da faixa e o COMMENT existente é preservado
    # (incluir_comentario=False), sem inventar qualidade entregue.
    tg = stream.replay_gain if stream and stream.replay_gain is not None else track.replay_gain
    tp = stream.peak if stream and stream.peak is not None else track.peak
    # Sem GENRE/COMPOSER/CONDUCTOR/ENSEMBLE/WORK/créditos: o modelo/API
    # v1 usado aqui não captura gênero nem créditos do álbum/faixa
    # (Album/Track não têm os campos); o código antigo lia um atributo
    # inexistente e nunca gravava nada. Não inventar campo de API não
    # verificado -- os toggles --no-genre-tag etc. existem por paridade
    # e passam a valer se o dado um dia for capturado.
    copyright_ = (track.copyright or album.copyright or "").strip()
    if copyright_.lower() == "n/a":
        copyright_ = ""  # sem copyright é ausência, nunca o literal "n/a"

    def ligado(nome: str) -> bool:
        """True se o toggle --no-<nome>-tag NÃO foi pedido."""
        return not getattr(settings, f"no_{nome}_tag", False)

    # RELEASETYPE/MEDIATYPE deriváveis do que o modelo já tem (mesma
    # classificação da pasta; tipo cru da API), como no qobuz.
    release_type = album.release_type
    mediatype = (album.type or "").strip().upper()

    tags: dict[str, Any] = {
        "TITLE": track.full_title if ligado("track_title") else None,
        "ARTIST": track.artist_names if ligado("track_artist") else None,
        "ALBUMARTIST": album.album_artist if ligado("album_artist") else None,
        "ALBUM": album.full_title if ligado("album_title") else None,
        "TRACKNUMBER": (
            (track_number if track_number is not None else track.track_number) or None
        ) if ligado("track_number") else None,
        "TRACKTOTAL": (total_tracks or album.number_of_tracks or None)
        if ligado("track_total") else None,
        "DISCNUMBER": (track.volume_number or None) if ligado("disc_number") else None,
        "DISCTOTAL": (total_discs or album.number_of_volumes or None)
        if ligado("disc_total") else None,
        # Só DATE, igual ao qobuz (YEAR junto duplicava o ano).
        "DATE": (album.release_date or None) if ligado("release_date") else None,
        "ISRC": (track.isrc or None) if ligado("isrc") else None,
        "BARCODE": (album.upc or None) if ligado("upc") else None,
        "COPYRIGHT": (copyright_ or None) if ligado("copyright") else None,
        "LABEL": (album.label or None) if ligado("label") else None,
        "MEDIATYPE": (mediatype or None) if ligado("media_type") else None,
        "RELEASETYPE": (
            release_type.lower()
            if release_type and release_type != "Desconhecido"
            else None
        ) if ligado("release_type") else None,
        "BPM": track.bpm,
        "LYRICS": lyrics_synced or lyrics or None,
        "UNSYNCEDLYRICS": lyrics or None,
        "REPLAYGAIN_TRACK_GAIN": _db(tg) if ligado("replaygain") else None,
        "REPLAYGAIN_TRACK_PEAK": _peak(tp) if ligado("replaygain") else None,
        "REPLAYGAIN_ALBUM_GAIN": _db(stream.album_replay_gain if stream else None) if ligado("replaygain") else None,
        "REPLAYGAIN_ALBUM_PEAK": _peak(stream.album_peak if stream else None) if ligado("replaygain") else None,
        "TIDALTRACKID": track.id or None,
        "TIDALALBUMID": album.id or None,
        "ITUNESADVISORY": ("1" if track.explicit else None) if ligado("explicit") else None,
        "COMMENT": comentario_tecnico(
            track, album, stream, bit_depth=bit_depth, sample_rate=sample_rate,
            cover=cover, cover_size=cover_size, lyrics=lyrics,
            lyrics_synced=lyrics_synced, lyrics_source=lyrics_source,
        ) if incluir_comentario and stream is not None else None,
    }
    # IDs do MusicBrainz (modo --musicbrainz): só chegam aqui se a busca
    # estrita confirmou título, versão, álbum e artista (musicbrainz.py).
    if musicbrainz_ids:
        if musicbrainz_ids.get("track"):
            tags["MUSICBRAINZ_TRACKID"] = str(musicbrainz_ids["track"])
        if musicbrainz_ids.get("album"):
            tags["MUSICBRAINZ_ALBUMID"] = str(musicbrainz_ids["album"])
        artistas = [str(a) for a in musicbrainz_ids.get("artists") or [] if a]
        if artistas:
            tags["MUSICBRAINZ_ARTISTID"] = artistas if len(artistas) > 1 else artistas[0]
    resultado: dict[str, Any] = {}
    for chave, valor in tags.items():
        if valor in (None, "", 0):
            continue
        resultado[chave] = (
            [str(v) for v in valor] if isinstance(valor, (list, tuple)) else str(valor)
        )
    # --multi-tags: artistas estruturados viram valores múltiplos no
    # próprio campo (lista exata do modelo, sem quebrar nome com
    # vírgula); campo com um artista só continua texto único.
    if getattr(settings, "multi_value_tags", False):
        nomes_faixa = list(dict.fromkeys(a.name for a in track.artists if a.name))
        if len(nomes_faixa) > 1 and "ARTIST" in resultado:
            resultado["ARTIST"] = nomes_faixa
        principais = [a for a in album.artists if (a.type or "").upper() == "MAIN"]
        nomes_album = list(
            dict.fromkeys(a.name for a in (principais or album.artists) if a.name)
        )
        if len(nomes_album) > 1 and "ALBUMARTIST" in resultado:
            resultado["ALBUMARTIST"] = nomes_album
    return resultado


def vocabulario_tidal():
    """Vocabulário do Tidal para o núcleo de tags (IDs e links do COMMENT).

    As linhas de link (``Faixa Tidal: https://...``) são montadas pelo
    download no COMMENT técnico (``comentario_tecnico``) e o núcleo deriva
    delas as link tags (``TIDAL_TRACK_URL`` etc.) já na gravação; o comando
    retroativo ``tags`` faz o mesmo a partir de um COMMENT existente, sem
    tocar nas tags de link de outro serviço (ex.: ``QOBUZ_APP_TRACK_URL``),
    que o núcleo preserva como vocabulário alheio.
    """
    from ultra_core.tags import VocabularioServico  # noqa: PLC0415

    return VocabularioServico(
        nome_fonte="Tidal",
        chave_id_faixa="TIDALTRACKID",
        chave_id_album="TIDALALBUMID",
        links=(
            ("Faixa Tidal:", "TIDAL_TRACK_URL", "Tidal (faixa)"),
            ("Álbum Tidal:", "TIDAL_ALBUM_URL", "Tidal (álbum)"),
            ("Artista Tidal:", "TIDAL_ARTIST_URL", "Tidal (artista)"),
        ),
    )


def _opcoes_download(tags: dict[str, Any], settings: Any = None):
    """Opções de gravação do download (ver topo): preservação igual ao qobuz.

    Com DATE no dicionário, um YEAR antigo do arquivo sai (o download não
    grava mais YEAR junto de DATE); sem DATE, o YEAR existente é preservado
    como qualquer outra tag desconhecida -- apagar seria perder o ano.
    ``--no-link-tags`` desliga a derivação das TIDAL_*_URL do COMMENT;
    ``--no-album-url-tag`` remove só a do álbum (``remover_chaves``
    também bloqueia a derivação dela no núcleo).
    """
    from ultra_core.tags import OpcoesTags  # noqa: PLC0415

    remover = {"YEAR"} if tags.get("DATE") else set()
    if getattr(settings, "no_album_url_tag", False):
        remover.add("TIDAL_ALBUM_URL")
    return OpcoesTags(
        preservar_desconhecidas=True,
        multi_value_fields=frozenset(),
        remover_chaves=frozenset(remover),
        aplicar_link_tags=not getattr(settings, "no_link_tags", False),
    )


def tag_flac(path: str, tags: dict[str, Any], cover: Optional[bytes] = None,
             settings: Any = None) -> None:
    from ultra_core.tags import gravar_tags  # noqa: PLC0415

    # Preservação (igual ao qobuz): sem capa nova, a embutida existente fica.
    gravar_tags(path, tags, capa=cover, opcoes=_opcoes_download(tags, settings),
                vocabulario=vocabulario_tidal())


def tag_m4a(path: str, tags: dict[str, Any], cover: Optional[bytes] = None,
            settings: Any = None) -> None:
    from ultra_core.tags import gravar_tags  # noqa: PLC0415

    # Disco ausente vira (1, 1), como sempre. Com a preservação igual ao
    # qobuz, tag/capa existentes fora do dicionário sobrevivem (o `delete()`
    # antigo apagava tudo). Átomo de texto vazio e `trkn (0, 0)` não são
    # gravados (ausência = mesmo recado) e chave fora da lista antiga vira
    # freeform em vez de ser ignorada.
    completas = dict(tags)
    if completas.get("DISCNUMBER") in (None, "", "0"):
        completas["DISCNUMBER"] = "1"
    if completas.get("DISCTOTAL") in (None, "", "0"):
        completas["DISCTOTAL"] = "1"
    gravar_tags(path, completas, capa=cover,
                opcoes=_opcoes_download(completas, settings),
                vocabulario=vocabulario_tidal())


def tag_file(path: str, tags: dict[str, Any], cover: Optional[bytes] = None,
             settings: Any = None) -> None:
    """Grava tags conforme a extensão. Levanta em erro (quem chama decide).

    Só FLAC/M4A (e ``.mp4`` de áudio), como sempre: MP3 não é formato de
    download do Tidal aqui -- quem retagueia MP3 é o comando ``tags``,
    direto pelo núcleo.
    """
    ext = os.path.splitext(path)[1].lower()
    if ext == ".flac":
        tag_flac(path, tags, cover, settings=settings)
    elif ext in (".m4a", ".mp4"):
        tag_m4a(path, tags, cover, settings=settings)
    else:
        raise ValueError(f"extensão sem suporte a tags: {ext}")


def tag_video_file(path: str, video: Video, *, album: Optional[Album] = None,
                   cover: Optional[bytes] = None) -> None:
    """Preenche metadados básicos do vídeo no contêiner MP4.

    MPEG-TS não possui um padrão de tags equivalente; nesse caso o downloader
    mantém o arquivo e grava um sidecar JSON. MP4 recebe tags nativas que
    players de iOS, macOS e bibliotecas de mídia reconhecem.

    Fica LOCAL de propósito (não delega ao ``ultra_core.tags``): é contêiner
    de VÍDEO, não faixa de áudio -- só preenche título/artista/álbum/capa e
    o ``TIDALVIDEOID``, sem apagar átomo nenhum do contêiner e sem a
    semântica de faixa (número/total, link tags) do núcleo. Se um dia o
    núcleo ganhar um modo vídeo, esta função é o ponto de troca.
    """
    from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm  # noqa: PLC0415

    audio = MP4(path)
    audio["\xa9nam"] = [video.full_title]
    audio["\xa9ART"] = [video.artist_names]
    if album:
        audio["\xa9alb"] = [album.full_title]
        audio["aART"] = [album.album_artist]
        if album.release_date:
            audio["\xa9day"] = [album.release_date]
        if album.copyright:
            audio["cprt"] = [album.copyright]
        
        # Sem ©gen: o modelo não captura gênero (ver build_tags).
    audio["----:com.apple.iTunes:TIDALVIDEOID"] = [MP4FreeForm(str(video.id).encode("utf-8"))]
    if video.explicit:
        audio["rtng"] = [1]
    if cover:
        fmt = MP4Cover.FORMAT_PNG if image_mime(cover) == "image/png" else MP4Cover.FORMAT_JPEG
        audio["covr"] = [MP4Cover(cover, imageformat=fmt)]
    audio.save()
