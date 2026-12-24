"""Decodifica o manifesto de playback do Tidal e escolhe a qualidade.

Dois formatos chegam de ``playbackinfopostpaywall``:

  * ``application/vnd.tidal.bts``  -> JSON em base64, com UMA URL (arquivo inteiro);
  * ``application/dash+xml``       -> MPD em base64, com init + N segmentos.

POLÍTICA DE PROTEÇÃO E FALLBACK
--------------------------------
Este projeto só baixa streams SEM criptografia. Se o Tidal devolver um stream
protegido (``encryptionType`` diferente de NONE), levantamos
``UnsupportedProtection`` e ``resolve_stream`` tenta a qualidade abaixo -- o
fluxo PKCE normal entrega LOSSLESS/HI_RES_LOSSLESS sem proteção. Não há
descriptografia aqui, de propósito.

Fallback só é considerado para uma indisponibilidade explícita do tier
(``403``, ausência de URL ou proteção não suportada). Erro de rede,
autenticação, rate limit e manifesto inválido propagam sem tentar mascarar o
problema com uma qualidade menor.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import xml.etree.ElementTree as ET
from typing import Any, Optional

from tidal_dl.api.models import Stream
from tidal_dl.configuracao.constants import DOLBY_ATMOS_TIER, DOLBY_CODECS, QUALITY_BY_NAME, QUALITY_MAP
from tidal_dl.nucleo.exceptions import (
    ForbiddenError,
    InvalidQuality,
    ManifestError,
    NonStreamable,
    PreviewOnly,
    QualityUnavailable,
    ResourceNotFoundError,
    UnsupportedProtection,
)

logger = logging.getLogger(__name__)

_NS = {"mpd": "urn:mpeg:dash:schema:mpd:2011"}
_OPEN = {"", "NONE", "OFFLINEONLY"}


def _is_dolby_stream(stream: Stream) -> bool:
    # audioMode é o campo certo (ver comentário em Stream.audio_mode). Mantém
    # o cheque de codec como reforço/fallback pra resposta antiga sem o campo.
    codec = (stream.codec or "").lower()
    return stream.audio_mode.upper() == DOLBY_ATMOS_TIER or any(token in codec for token in DOLBY_CODECS)


def _inteiro_positivo(valor: Any) -> Optional[int]:
    """``int`` positivo de verdade, ou ``None`` (lixo não vira qualidade)."""
    if isinstance(valor, bool):
        return None
    if isinstance(valor, int):
        return valor if valor > 0 else None
    if isinstance(valor, float) and valor > 0 and valor.is_integer():
        return int(valor)
    if isinstance(valor, str) and valor.strip().isdigit():
        return int(valor.strip()) or None
    return None


def _is_protected(enc: Any) -> bool:
    norm = str(enc or "").replace("_", "").replace("-", "").upper()
    return norm not in _OPEN


def parse_dash(xml_text: str) -> tuple[str, list[str]]:
    """MPD do Tidal -> ``(codec, [init, seg1, ...])``.

    MPDs do Tidal são mínimos: 1 Representation com ``SegmentTemplate`` +
    ``SegmentTimeline`` (``r`` = repetições extras).
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ManifestError(f"MPD ilegível: {exc}") from exc
    rep = root.find(".//mpd:Representation", _NS)
    if rep is None:
        raise ManifestError("MPD sem Representation")
    codec = (rep.get("codecs") or "").lower()
    tmpl = rep.find("mpd:SegmentTemplate", _NS)
    if tmpl is None:
        tmpl = root.find(".//mpd:SegmentTemplate", _NS)
    if tmpl is None:
        raise ManifestError("MPD sem SegmentTemplate")
    init, media = tmpl.get("initialization"), tmpl.get("media")
    if not init or not media:
        raise ManifestError("SegmentTemplate sem initialization/media")
    start = int(tmpl.get("startNumber", "1"))
    timeline = tmpl.find("mpd:SegmentTimeline", _NS)
    if timeline is None:
        raise ManifestError("MPD sem SegmentTimeline")
    count = sum(1 + int(s.get("r", "0")) for s in timeline.findall("mpd:S", _NS))
    if count <= 0:
        raise ManifestError("SegmentTimeline sem segmentos")
    return codec, [init] + [media.replace("$Number$", str(start + i)) for i in range(count)]


def _decode_b64(text: str) -> bytes:
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ManifestError(f"manifest base64 inválido: {exc}") from exc


def stream_from_playback(info: dict, track_id: int) -> Stream:
    """Converte a resposta de playbackinfo em ``Stream`` (ou levanta erro claro)."""
    if str(info.get("assetPresentation") or "FULL").upper() != "FULL":
        raise PreviewOnly("Apenas prévia (PREVIEW) disponível: verifique a assinatura.")
    mime = str(info.get("manifestMimeType") or "")
    raw = _decode_b64(info.get("manifest") or "")
    tier = str(info.get("audioQuality") or "").upper()
    audio_mode = str(info.get("audioMode") or "").upper()
    # Qualidade real: bitDepth/sampleRate só quando a resposta os traz
    # (presença/unidade não verificadas contra conta real). Ausentes,
    # ficam None -- NUNCA o default do tier (24/96, 16/44,1) disfarçado
    # de real em tags/resumo/pasta; quem refina é o STREAMINFO do remux
    # e o probe do arquivo (tidal_dl.qualidade).
    common = dict(
        track_id=track_id,
        quality=tier,
        audio_mode=audio_mode,
        atmos=audio_mode == DOLBY_ATMOS_TIER or tier == DOLBY_ATMOS_TIER,
        bit_depth=_inteiro_positivo(info.get("bitDepth")),
        sample_rate=_inteiro_positivo(info.get("sampleRate")),
        replay_gain=_f(info.get("trackReplayGain")),
        peak=_f(info.get("trackPeakAmplitude")),
        album_replay_gain=_f(info.get("albumReplayGain")),
        album_peak=_f(info.get("albumPeakAmplitude")),
    )

    if "dash" in mime:
        if _is_protected(info.get("encryptionType")):
            raise UnsupportedProtection(f"stream DASH protegido ({info.get('encryptionType')})")
        codec, urls = parse_dash(raw.decode("utf-8", errors="replace"))
        return Stream(codec=codec, urls=urls, is_dash=True, **common)

    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ManifestError(f"manifest BTS ilegível: {exc}") from exc
    urls = manifest.get("urls") or []
    if not urls:
        restrictions = manifest.get("restrictions") or []
        code = restrictions[0].get("code") if restrictions and isinstance(restrictions[0], dict) else None
        raise QualityUnavailable(f"sem URL no manifesto ({code or 'restrito'})")
    if _is_protected(manifest.get("encryptionType")):
        raise UnsupportedProtection(f"stream protegido ({manifest.get('encryptionType')})")
    return Stream(codec=str(manifest.get("codecs") or ""), urls=list(urls), is_dash=False, **common)


def _f(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


async def resolve_stream(
    api: Any,
    track_id: int,
    quality: int,
    *,
    allow_fallback: bool = True,
    on_fallback: Any = None,
    preferred_tier: Optional[str] = None,
) -> Stream:
    """Resolve o stream, priorizando Atmos quando solicitado pelo catálogo.

    A tentativa Atmos é isolada da escada PCM. Só é aceita se a resposta
    confirmar Atmos pelo audioMode ou codec; resposta estéreo nunca é rotulada
    como Atmos. Se Atmos não estiver disponível, segue a política PCM normal.
    """
    if quality not in QUALITY_MAP:
        raise InvalidQuality(f"qualidade inválida: {quality} (use 0-4)")

    atmos_expected = str(preferred_tier or "").upper() == DOLBY_ATMOS_TIER
    last: Optional[Exception] = None

    if atmos_expected:
        try:
            info = await api.playback_info(track_id, DOLBY_ATMOS_TIER)
            stream = stream_from_playback(info, track_id)
            if _is_dolby_stream(stream):
                # Sinal real de Atmos: o tier Atmos foi pedido pelo
                # catálogo da faixa e o playback confirmou stream Dolby
                # (codec ec-3 sozinho, sem esse pedido, é só EAC3).
                stream.atmos = True
                return stream
            logger.debug(
                "faixa %s: solicitação Atmos retornou stream não-Atmos; usando fallback PCM",
                track_id,
            )
            last = QualityUnavailable("a solicitação Atmos retornou stream não-Atmos")
        except PreviewOnly:
            raise
        except (ForbiddenError, NonStreamable, QualityUnavailable, ResourceNotFoundError) as exc:
            # Alguns endpoints/sessões retornam 404 quando DOLBY_ATMOS não é
            # aceito como audioquality. Trate-o como tentativa Atmos indisponível
            # e permita o fallback PCM, sem mascarar 404s de tentativas PCM.
            last = exc
            logger.debug("faixa %s Atmos indisponível: %s", track_id, exc)

        if not allow_fallback:
            if last:
                raise last
            raise QualityUnavailable(f"Dolby Atmos indisponível para a faixa {track_id}")

    for rank in range(quality, -1, -1):
        name = QUALITY_MAP[rank]
        try:
            info = await api.playback_info(track_id, name)
            stream = stream_from_playback(info, track_id)
            is_dolby = _is_dolby_stream(stream)
            returned_rank = QUALITY_BY_NAME.get((stream.quality or "").upper())
            if not is_dolby and returned_rank is not None and returned_rank < rank:
                motivo = QualityUnavailable(f"tier {name} devolveu {stream.quality}, abaixo do solicitado")
                if not allow_fallback:
                    raise motivo
                # A API já entregou um stream válido num tier inferior:
                # reaproveita direto sem refazer chamadas nos degraus
                # intermediários (ex.: HI_RES_LOSSLESS -> LOSSLESS pula HI_RES).
                logger.debug("faixa %s: %s", track_id, motivo)
                if on_fallback:
                    on_fallback(name, QUALITY_MAP[returned_rank], motivo)
                return stream
            if atmos_expected and not is_dolby:
                logger.debug(
                    "faixa %s: catálogo indicava Atmos, mas playback PCM entregou %s",
                    track_id,
                    name,
                )
            return stream
        except PreviewOnly:
            raise
        except (ForbiddenError, NonStreamable, QualityUnavailable) as exc:
            if isinstance(exc, ManifestError):
                raise
            last = exc
            logger.debug("faixa %s indisponível em %s: %s", track_id, name, exc)
            if not allow_fallback or rank == 0:
                break
            if on_fallback:
                on_fallback(name, QUALITY_MAP[rank - 1], exc)

    if last is None:
        raise QualityUnavailable(f"nenhum stream disponível para a faixa {track_id}")
    if isinstance(last, ForbiddenError):
        raise NonStreamable(f"sem permissão para baixar a faixa {track_id}: {last}") from last
    raise last


_VIDEO_QUALITIES = ("LOW", "MEDIUM", "HIGH")


async def resolve_video_playback(
    api: Any,
    video_id: int,
    quality: str = "HIGH",
    *,
    allow_fallback: bool = True,
) -> tuple[str, str]:
    """URL do manifesto HLS + qualidade efetivamente pedida à API.

    ``quality`` é o teto configurado (padrão HIGH = melhor que a API
    oferecer p/ a conta): nunca pede acima dele. Se o teto não está
    disponível p/ este vídeo/conta (sem manifest, só prévia, sem
    permissão) e ``allow_fallback`` (``allow_quality_fallback``),
    desce MEDIUM -> LOW até achar FULL -- melhor disponível dentro
    do teto, em vez de falhar tendo qualidade menor. Sem fallback,
    o erro do teto sobe como veio.

    O manifesto (``manifestMimeType`` ``application/vnd.tidal.emu``) é, como no
    áudio BTS, um JSON em base64 com ``{"urls": [...]}`` -- só que a URL aqui é
    de um ``.m3u8`` (master ou media playlist), não de um arquivo de áudio.
    """
    teto = (quality or "HIGH").upper()
    if teto not in _VIDEO_QUALITIES:
        teto = "HIGH"
    candidatas = list(reversed(_VIDEO_QUALITIES[: _VIDEO_QUALITIES.index(teto) + 1]))
    if not allow_fallback:
        candidatas = candidatas[:1]
    ultimo: BaseException | None = None
    for candidata in candidatas:
        try:
            info = await api.video_playback_info(video_id, candidata)
        except (ForbiddenError, NonStreamable, QualityUnavailable) as exc:
            ultimo = exc
            continue
        if str(info.get("assetPresentation") or "FULL").upper() != "FULL":
            ultimo = PreviewOnly("Apenas prévia (PREVIEW) disponível para este vídeo.")
            continue
        if not str(info.get("manifest") or "").strip():
            ultimo = NonStreamable("resposta de vídeo sem manifest")
            continue
        raw = _decode_b64(info.get("manifest") or "")
        try:
            manifest = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise NonStreamable(f"manifesto de vídeo ilegível: {exc}") from exc
        urls = manifest.get("urls") or []
        if not urls:
            ultimo = NonStreamable("sem URL no manifesto de vídeo")
            continue
        return urls[0], candidata
    assert ultimo is not None
    raise ultimo
