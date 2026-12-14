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
existente fica quando nenhuma nova é entregue. ``multi_value_fields``
continua vazio (o download sempre gravou ``ARTIST`` etc. como texto único
``"A, B"``; quebrar em valores múltiplos é normalização do comando
retroativo ``tags``, não uma mudança silenciosa do download). O COMMENT
técnico segue o mesmo formato do qobuz (``Fonte:``/``Qualidade:``/...),
com o vocabulário do Tidal; as link tags ``TIDAL_*_URL`` derivam dele no
núcleo.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

from ultra_core.biblioteca.nomes import classificar_release_type

from tidal_dl.constants import (
    DEFAULT_VARIOUS_ARTISTS_ALIASES,
    DOLBY_ATMOS_TIER,
    DOLBY_CODECS,
    QUALITY_BY_NAME,
    QUALITY_LABELS,
)
from tidal_dl.models import Album, Stream, Track, Video

logger = logging.getLogger(__name__)

# Origem da capa embutida (tag COVER_SOURCE + linha "Capa: ..." do
# COMMENT), mesmo desenho do qobuz-dl-ultra: lá "Apple/iTunes"/"Qobuz",
# aqui a fonte real é sempre a CDN do Tidal (a capa Apple HQ é outro lote;
# quando ela existir, quem busca a capa passa a origem dela).
COVER_SOURCE_TAG = "COVER_SOURCE"
COVER_SOURCE_TIDAL = "Tidal"
COVER_SOURCE_UNKNOWN = "Desconhecida"

# Artigos iniciais movidos para o fim no nome de ordenação, a mesma lista
# do _make_sort_name do qobuz-dl-ultra.
_ARTIGOS_SORT = (
    "The ", "A ", "An ", "Os ", "As ", "O ", "Los ", "Las ", "El ", "La ",
    "Les ", "Le ", "L'", "Die ", "Das ", "Der ", "Gli ", "I ", "Il ",
)


def make_sort_name(name: str) -> str:
    """Nome de ordenação: "The Beatles" -> "Beatles, The" (igual ao qobuz)."""
    texto = str(name or "")
    for artigo in _ARTIGOS_SORT:
        if texto.startswith(artigo):
            return texto[len(artigo):].strip() + ", " + artigo.strip()
    return texto


def _nomes_unicos(nomes: list[str]) -> list[str]:
    return list(dict.fromkeys(n.strip() for n in nomes if n and n.strip()))


def _nomes_faixa(track: Track) -> list[str]:
    nomes = _nomes_unicos([a.name for a in track.artists])
    return nomes or _nomes_unicos([track.artist.name])


def _nomes_album(album: Album) -> list[str]:
    principais = [a.name for a in album.artists if (a.type or "").upper() == "MAIN"]
    nomes = _nomes_unicos(principais) or _nomes_unicos([a.name for a in album.artists])
    return nomes or _nomes_unicos([album.artist.name])


def _eh_coletanea(album: Album, release_type: str) -> bool:
    """COMPILATION=1: classificação compilation ou álbum-artista Various.

    Mesma regra do qobuz (classificação corrigida, não o type cru da API,
    para a tag não discordar da pasta; aliases padrão de Various Artists).
    """
    if release_type == "compilation":
        return True
    aliases = {a.casefold() for a in DEFAULT_VARIOUS_ARTISTS_ALIASES}
    return any(nome.casefold() in aliases for nome in _nomes_album(album))


def _idioma_letra(language: str) -> str:
    """Idioma da letra p/ tag/COMMENT; "unknown" do núcleo vira ausência."""
    texto = str(language or "").strip()
    return "" if texto.lower() == "unknown" else texto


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
    lyrics_language: str = "",
    lyrics_bilingual: bool = False,
    cover_source: str = "",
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
        linhas.append(f"Capa: {cover_source or COVER_SOURCE_TIDAL}")
    if lyrics_source and (lyrics_synced or lyrics):
        from tidal_dl.lyrics import linha_comentario_letra  # noqa: PLC0415

        linhas.append(linha_comentario_letra(
            lyrics_source, synced=bool(lyrics_synced),
            language=lyrics_language, bilingual=lyrics_bilingual,
        ))
    return "\n".join(linhas)


def build_tags(
    track: Track,
    album: Album,
    stream: Stream,
    *,
    total_tracks: Optional[int] = None,
    total_discs: Optional[int] = None,
    lyrics: str = "",
    lyrics_synced: str = "",
    lyrics_source: str = "",
    lyrics_language: str = "",
    lyrics_bilingual: bool = False,
    cover: Optional[bytes] = None,
    cover_source: str = "",
    cover_size: Any = None,
    bit_depth: Optional[int] = None,
    sample_rate: Optional[int] = None,
) -> dict[str, str]:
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
    tg = stream.replay_gain if stream.replay_gain is not None else track.replay_gain
    tp = stream.peak if stream.peak is not None else track.peak
    # Sem GENRE: o modelo/API v1 usado aqui não captura gênero do álbum
    # (Album não tem o campo); o código antigo lia um atributo inexistente
    # e nunca gravava nada. Não inventar campo de API não verificado.
    copyright_ = (track.copyright or album.copyright or "").strip()
    if copyright_.lower() == "n/a":
        copyright_ = ""  # sem copyright é ausência, nunca o literal "n/a"
    # RELEASETYPE minúsculo (album/single/ep/compilation/live), como o
    # MusicBrainz e o qobuz: mesma classificação da pasta (contagem real
    # de faixas e palavras-chave valem mais que o type da API). Sem tipo
    # reconhecido, não grava nada.
    release_type = classificar_release_type(
        title=album.title, version=album.version,
        track_count=album.number_of_tracks,
        duration_seconds=album.duration,
        api_release_type=album.type,
    )
    if release_type == "unknown":
        release_type = ""
    idioma = _idioma_letra(lyrics_language)
    tem_letra = bool(lyrics_synced or lyrics)

    tags: dict[str, Any] = {
        "TITLE": track.full_title,
        "ARTIST": track.artist_names,
        "ARTISTSORT": ", ".join(make_sort_name(n) for n in _nomes_faixa(track)),
        "ALBUMARTIST": album.album_artist,
        "ALBUMARTISTSORT": ", ".join(make_sort_name(n) for n in _nomes_album(album)),
        "ALBUM": album.full_title,
        "TRACKNUMBER": track.track_number or None,
        "TRACKTOTAL": total_tracks or album.number_of_tracks or None,
        "DISCNUMBER": track.volume_number or None,
        "DISCTOTAL": total_discs or album.number_of_volumes or None,
        # Só DATE, igual ao qobuz (YEAR junto duplicava o ano).
        "DATE": album.release_date or None,
        "ISRC": track.isrc or None,
        "BARCODE": album.upc or None,
        "COPYRIGHT": copyright_ or None,
        "LABEL": album.label or None,
        "BPM": track.bpm,
        "LYRICS": lyrics_synced or lyrics or None,
        "UNSYNCEDLYRICS": lyrics or None,
        # Origem/idioma/bilinguismo da letra, como o núcleo grava no qobuz
        # (LYRICS_SOURCE/LANG/BILINGUAL; bilíngue sempre 1/0 quando há
        # letra com fonte conhecida, idioma só quando conhecido).
        "LYRICS_SOURCE": lyrics_source if tem_letra else None,
        # Sincronizada sem idioma conhecido grava "unknown", como o
        # núcleo faz com Musixmatch/LRCLIB no qobuz; plana só com idioma.
        "LYRICS_LANG": (
            (idioma or "unknown") if lyrics_synced and lyrics_source
            else (idioma if tem_letra else None)
        ),
        "LYRICS_BILINGUAL": (
            ("1" if lyrics_bilingual else "0")
            if tem_letra and lyrics_source else None
        ),
        "REPLAYGAIN_TRACK_GAIN": _db(tg),
        "REPLAYGAIN_TRACK_PEAK": _peak(tp),
        "REPLAYGAIN_ALBUM_GAIN": _db(stream.album_replay_gain),
        "REPLAYGAIN_ALBUM_PEAK": _peak(stream.album_peak),
        "TIDALTRACKID": track.id or None,
        "TIDALALBUMID": album.id or None,
        "ITUNESADVISORY": "1" if track.explicit else None,
        # EXPLICIT/RATING: ícone nativo 🅴 em players FLAC, igual ao qobuz.
        "EXPLICIT": "1" if track.explicit else None,
        "RATING": "Explicit" if track.explicit else None,
        "RELEASETYPE": release_type or None,
        # MEDIATYPE é o product_type cru em maiúsculas no qobuz; aqui o
        # equivalente que o modelo captura é o type da API (ALBUM/EP/...).
        "MEDIATYPE": (album.type or "").strip().upper() or None,
        "COMPILATION": "1" if _eh_coletanea(album, release_type) else None,
        # Só com capa embutida nesta gravação: sem capa nova, a origem da
        # capa existente (preservada) não é alegada nem apagada.
        COVER_SOURCE_TAG: (cover_source or COVER_SOURCE_TIDAL) if cover else None,
        "COMMENT": comentario_tecnico(
            track, album, stream, bit_depth=bit_depth, sample_rate=sample_rate,
            cover=cover, cover_size=cover_size, lyrics=lyrics,
            lyrics_synced=lyrics_synced, lyrics_source=lyrics_source,
            lyrics_language=lyrics_language,
            lyrics_bilingual=lyrics_bilingual, cover_source=cover_source,
        ),
    }
    return {k: str(v) for k, v in tags.items() if v not in (None, "", 0)}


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


def _opcoes_download(tags: dict[str, str]):
    """Opções de gravação do download (ver topo): preservação igual ao qobuz.

    Com DATE no dicionário, um YEAR antigo do arquivo sai (o download não
    grava mais YEAR junto de DATE); sem DATE, o YEAR existente é preservado
    como qualquer outra tag desconhecida -- apagar seria perder o ano.
    """
    from ultra_core.tags import OpcoesTags  # noqa: PLC0415

    remover = frozenset({"YEAR"}) if tags.get("DATE") else frozenset()
    # Explícito/coletânea que a API diz que NÃO é: a tag velha sai (o qobuz
    # grava "" nesses campos; aqui ausência no dicionário + remoção é o
    # mesmo recado, sem deixar EXPLICIT=1 de uma gravação anterior).
    remover |= frozenset(
        chave for chave in ("ITUNESADVISORY", "EXPLICIT", "RATING", "COMPILATION")
        if chave not in tags
    )
    return OpcoesTags(
        preservar_desconhecidas=True,
        multi_value_fields=frozenset(),
        remover_chaves=remover,
    )


def tag_flac(path: str, tags: dict[str, str], cover: Optional[bytes] = None) -> None:
    from ultra_core.tags import gravar_tags  # noqa: PLC0415

    # Preservação (igual ao qobuz): sem capa nova, a embutida existente fica.
    gravar_tags(path, tags, capa=cover, opcoes=_opcoes_download(tags),
                vocabulario=vocabulario_tidal())


def tag_m4a(path: str, tags: dict[str, str], cover: Optional[bytes] = None) -> None:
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
    gravar_tags(path, completas, capa=cover, opcoes=_opcoes_download(completas),
                vocabulario=vocabulario_tidal())


def tag_file(path: str, tags: dict[str, str], cover: Optional[bytes] = None) -> None:
    """Grava tags conforme a extensão. Levanta em erro (quem chama decide).

    Só FLAC/M4A (e ``.mp4`` de áudio), como sempre: MP3 não é formato de
    download do Tidal aqui -- quem retagueia MP3 é o comando ``tags``,
    direto pelo núcleo.
    """
    ext = os.path.splitext(path)[1].lower()
    if ext == ".flac":
        tag_flac(path, tags, cover)
    elif ext in (".m4a", ".mp4"):
        tag_m4a(path, tags, cover)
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
