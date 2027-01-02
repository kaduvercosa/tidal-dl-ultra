"""Decodifica o manifesto de playback do Tidal e escolhe a qualidade.

Dois formatos chegam de ``playbackinfopostpaywall``:

  * ``application/vnd.tidal.bts``  -> JSON em base64, com UMA URL (arquivo inteiro);
  * ``application/dash+xml``       -> MPD em base64, com init + N segmentos
    (``SegmentTemplate``/``SegmentList``) ou um MP4 único no CDN
    (``SegmentBase``: init e segmentos são faixas de bytes do mesmo
    arquivo, buscadas com ``Range`` como no app).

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
import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any, Optional, TypedDict
from urllib.parse import urljoin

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

_OPEN = {"", "NONE", "OFFLINEONLY"}
# Teto de segmentos expandidos de um MPD: faixa longa a ~5 s/segmento
# fica em centenas; acima disto o manifesto está errado/hostil e
# expandir viraria alocação sem fim (o app também limita).
_MAX_SEGMENTOS = 20_000
# UUIDs de sistemas DRM conhecidos (Widevine/PlayReady/FairPlay): se o
# MPD os declara, o stream é protegido mesmo sem ``encryptionType``.
_DRM_UUIDS = (
    "edef8ba9-79d6-4ace-a3c8-27dcd51d21ed",
    "9a04f079-9840-4286-ab92-e65be0885f95",
    "94ce86fb-07ff-4f43-adb8-93d2fa968ca2",
)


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


@dataclass(frozen=True)
class DashInfo:
    """MPD decodificado: codec, URLs em ordem e qualidade do manifesto."""

    codec: str
    urls: list[str]
    sample_rate: Optional[int] = None  # audioSamplingRate do MPD (Hz)
    bitrate_kbps: Optional[int] = None  # bandwidth do MPD (codec c/ perda)
    arquivo_unico: bool = False  # SegmentBase: MP4 único, Range/streaming
    faixas_bytes: list[Optional[tuple[int, int]]] = field(default_factory=list)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _filhos(el: ET.Element, nome: str) -> list[ET.Element]:
    return [filho for filho in el if _local(filho.tag) == nome]


def _filho(el: Optional[ET.Element], nome: str) -> Optional[ET.Element]:
    if el is None:
        return None
    filhos = _filhos(el, nome)
    return filhos[0] if filhos else None


def _inteiro_attr(el: ET.Element, nome: str, padrao: Optional[int] = None) -> Optional[int]:
    bruto = el.get(nome)
    if bruto is None or not str(bruto).strip():
        return padrao
    try:
        return int(str(bruto).strip())
    except ValueError as exc:
        raise ManifestError(f"MPD com {nome} inválido: {bruto!r}") from exc


def _duracao_iso8601(bruto: Optional[str]) -> Optional[float]:
    """``PT1H2M3.5S`` -> segundos; ``None`` se ausente/ilegível."""
    if not bruto:
        return None
    casamento = re.fullmatch(
        r"P(?:(\d+(?:\.\d+)?)D)?(?:T(?:(\d+(?:\.\d+)?)H)?(?:(\d+(?:\.\d+)?)M)?"
        r"(?:(\d+(?:\.\d+)?)S)?)?",
        str(bruto).strip(),
    )
    if not casamento or not any(casamento.groups()):
        return None
    dias, horas, minutos, segundos = (float(g or 0) for g in casamento.groups())
    return dias * 86400 + horas * 3600 + minutos * 60 + segundos


def _faixa_bytes(bruto: Optional[str]) -> Optional[tuple[int, int]]:
    """``"0-499"`` -> ``(0, 499)`` (fim inclusivo, como no Range)."""
    if not bruto:
        return None
    inicio, _, fim = str(bruto).strip().partition("-")
    try:
        faixa = (int(inicio), int(fim))
    except ValueError as exc:
        raise ManifestError(f"MPD com faixa de bytes inválida: {bruto!r}") from exc
    if faixa[0] < 0 or faixa[1] < faixa[0]:
        raise ManifestError(f"MPD com faixa de bytes inválida: {bruto!r}")
    return faixa


def _expandir_template(template: str, *, numero: int, tempo: int, rep_id: str, bandwidth: int) -> str:
    """Identificadores DASH do template, como o app os expande.

    ``$Number$``/``$Time$``/``$Bandwidth$`` (com formato opcional
    ``%0Nd``), ``$RepresentationID$`` e ``$$`` literal. Identificador
    desconhecido é manifesto ilegível -- nunca URL com ``$...$`` crua
    indo para o CDN.
    """
    valores = {
        "Number": numero,
        "Time": tempo,
        "Bandwidth": bandwidth,
        "RepresentationID": rep_id,
    }

    def trocar(casamento: re.Match) -> str:
        nome, formato = casamento.group(1), casamento.group(2)
        if nome not in valores:
            raise ManifestError(f"MPD com identificador desconhecido: ${nome}$")
        valor = valores[nome]
        if formato and isinstance(valor, int):
            return f"{valor:0{int(formato[2:-1])}d}"
        return str(valor)

    expandido = re.sub(r"\$([A-Za-z]+)(%0\d+d)?\$", trocar, template)
    return expandido.replace("$$", "$")


def _checar_protecao_mpd(root: ET.Element) -> None:
    """DRM declarado no MPD é protegido, mesmo sem ``encryptionType``.

    ``ContentProtection`` só de ``mp4protection``/``cenc`` sem PSSH é o
    que o Tidal já devolveu em stream aberto: passa. UUID de sistema
    DRM conhecido ou PSSH não vazio, não -- e nada aqui descriptografa.
    """
    for el in root.iter():
        if _local(el.tag) != "ContentProtection":
            continue
        esquema = str(el.get("schemeIdUri") or "").lower()
        if any(uuid in esquema for uuid in _DRM_UUIDS):
            raise UnsupportedProtection("stream DASH protegido (ContentProtection no MPD)")
        for filho in el.iter():
            if _local(filho.tag) == "pssh" and str(filho.text or "").strip():
                raise UnsupportedProtection("stream DASH protegido (PSSH no MPD)")


def _base_url(cadeia: list[ET.Element]) -> str:
    """``BaseURL`` da hierarquia MPD>Period>AdaptationSet>Representation."""
    base = ""
    for el in cadeia:
        elemento = _filho(el, "BaseURL")
        texto = str(elemento.text or "").strip() if elemento is not None else ""
        if texto:
            base = urljoin(base, texto) if base else texto
    return base


def _resolver(base: str, url: str) -> str:
    return urljoin(base, url) if base else url


def _segmentos_template(
    templates: list[ET.Element],
    *,
    base: str,
    rep_id: str,
    bandwidth: int,
    duracao_total: Optional[float],
) -> tuple[list[str], list[Optional[tuple[int, int]]]]:
    # Sobrescrita parcial é válida no DASH: a Representation pode trocar
    # só startNumber e herdar initialization/media/timeline do pai.
    # Funde do mais geral ao mais específico (devin #182).
    atributos: dict[str, str] = {}
    timeline = None
    for tmpl in templates:
        atributos.update(tmpl.attrib)
        filha = _filho(tmpl, "SegmentTimeline")
        if filha is not None:
            timeline = filha
    init, media = atributos.get("initialization"), atributos.get("media")
    if not init or not media:
        raise ManifestError("SegmentTemplate sem initialization/media")

    def inteiro(nome: str, padrao: Optional[int] = None) -> Optional[int]:
        bruto = atributos.get(nome)
        if bruto is None:
            return padrao
        try:
            return int(str(bruto).strip())
        except ValueError as exc:
            # Atributo presente mas ilegível não vira padrão silencioso:
            # timescale errada encolhe a lista de segmentos (devin #182).
            raise ManifestError(f"MPD com {nome} inválido: {bruto!r}") from exc

    start = inteiro("startNumber", 1)
    if start is None or start < 0:
        raise ManifestError("MPD com startNumber inválido")
    timescale = inteiro("timescale", 1)
    if timescale is None or timescale <= 0:
        raise ManifestError("MPD com timescale inválido")
    # t/$Time$ vivem na linha do tempo da mídia: o período começa em
    # presentationTimeOffset, não em zero (devin #182).
    pto = inteiro("presentationTimeOffset", 0) or 0
    tempos: list[int] = []
    if timeline is not None:
        entradas = _filhos(timeline, "S")
        if not entradas:
            raise ManifestError("SegmentTimeline sem segmentos")
        cursor: Optional[int] = None
        for indice, entrada in enumerate(entradas):
            duracao = _inteiro_attr(entrada, "d")
            if duracao is None or duracao <= 0:
                raise ManifestError("SegmentTimeline com duração inválida")
            inicio = _inteiro_attr(entrada, "t", cursor if cursor is not None else 0)
            assert inicio is not None
            repeticoes = _inteiro_attr(entrada, "r", 0)
            assert repeticoes is not None
            if repeticoes < 0:
                # r="-1": repete até o próximo S ou o fim da apresentação.
                proximo = _inteiro_attr(entradas[indice + 1], "t") if indice + 1 < len(entradas) else None
                fim = proximo
                if fim is None and duracao_total:
                    fim = pto + int(round(duracao_total * timescale))
                if fim is None or fim <= inicio:
                    raise ManifestError("SegmentTimeline com r=-1 sem fim conhecido")
                repeticoes = math.ceil((fim - inicio) / duracao) - 1
            if len(tempos) + repeticoes + 1 > _MAX_SEGMENTOS:
                raise ManifestError("MPD com segmentos demais")
            tempos.extend(inicio + i * duracao for i in range(repeticoes + 1))
            cursor = inicio + (repeticoes + 1) * duracao
    else:
        duracao = inteiro("duration")
        if not duracao or duracao <= 0 or not duracao_total:
            raise ManifestError("MPD sem SegmentTimeline nem duração utilizável")
        total = math.ceil(duracao_total * timescale / duracao)
        if total <= 0 or total > _MAX_SEGMENTOS:
            raise ManifestError("MPD com segmentos demais")
        tempos = [pto + i * duracao for i in range(total)]
    if not tempos:
        raise ManifestError("SegmentTimeline sem segmentos")
    urls = [
        _resolver(
            base,
            _expandir_template(init, numero=start, tempo=tempos[0], rep_id=rep_id, bandwidth=bandwidth),
        )
    ]
    urls.extend(
        _resolver(
            base,
            _expandir_template(media, numero=start + i, tempo=tempo, rep_id=rep_id, bandwidth=bandwidth),
        )
        for i, tempo in enumerate(tempos)
    )
    return urls, [None] * len(urls)


def _segmentos_lista(lista: ET.Element, *, base: str) -> tuple[list[str], list[Optional[tuple[int, int]]]]:
    urls: list[str] = []
    faixas: list[Optional[tuple[int, int]]] = []
    inicializacao = _filho(lista, "Initialization")
    if inicializacao is not None:
        fonte = inicializacao.get("sourceURL")
        faixa_init = _faixa_bytes(inicializacao.get("range"))
        # Sem sourceURL, a inicialização é a faixa declarada do próprio
        # recurso da BaseURL (devin #182).
        if fonte:
            urls.append(_resolver(base, str(fonte)))
            faixas.append(faixa_init)
        elif faixa_init is not None and base:
            urls.append(base)
            faixas.append(faixa_init)
    segmentos = 0
    for segmento in _filhos(lista, "SegmentURL"):
        media = segmento.get("media")
        faixa = _faixa_bytes(segmento.get("mediaRange"))
        if media:
            urls.append(_resolver(base, str(media)))
        elif faixa is not None and base:
            # Sem media, o segmento é a faixa do recurso da BaseURL.
            urls.append(base)
        else:
            raise ManifestError("SegmentList com SegmentURL sem media")
        faixas.append(faixa)
        segmentos += 1
    if not segmentos:
        raise ManifestError("SegmentList sem segmentos")
    if len(urls) > _MAX_SEGMENTOS:
        raise ManifestError("MPD com segmentos demais")
    return urls, faixas


def parse_dash_detalhe(xml_text: str) -> DashInfo:
    """MPD do Tidal -> :class:`DashInfo`, como o app lê o manifesto.

    Namespace opcional; Representation de áudio de maior ``bandwidth``
    (não simplesmente a primeira); ``codecs``/``audioSamplingRate`` e
    ``SegmentTemplate``/``SegmentList``/``SegmentBase`` herdados do
    AdaptationSet/Period; ``BaseURL`` resolvida na hierarquia (URL
    relativa de segmento não vai crua para o CDN); identificadores de
    template expandidos; qualidade real do manifesto
    (``audioSamplingRate`` e, p/ codec com perda, ``bandwidth``).
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ManifestError(f"MPD ilegível: {exc}") from exc
    _checar_protecao_mpd(root)
    pais = {filho: pai for pai in root.iter() for filho in pai}

    def cadeia(el: ET.Element) -> list[ET.Element]:
        caminho = [el]
        while caminho[-1] in pais:
            caminho.append(pais[caminho[-1]])
        return list(reversed(caminho))

    def ancestral(el: ET.Element, nome: str) -> Optional[ET.Element]:
        for item in reversed(cadeia(el)[:-1]):
            if _local(item.tag) == nome:
                return item
        return None

    representacoes = [el for el in root.iter() if _local(el.tag) == "Representation"]
    if not representacoes:
        raise ManifestError("MPD sem Representation")

    def nota(rep: ET.Element) -> tuple[int, int]:
        adaptacao = ancestral(rep, "AdaptationSet")
        mime = str(
            rep.get("mimeType") or (adaptacao.get("mimeType") if adaptacao is not None else "") or ""
        ).lower()
        tipo = str((adaptacao.get("contentType") if adaptacao is not None else "") or "").lower()
        codecs = str(
            rep.get("codecs") or (adaptacao.get("codecs") if adaptacao is not None else "") or ""
        ).lower()
        audio = (
            mime.startswith("audio")
            or tipo == "audio"
            or any(token in codecs for token in ("flac", "mp4a", "ec-3", "ac-4", "aac"))
        )
        banda = _inteiro_attr(rep, "bandwidth", 0) or 0
        return (1 if audio else 0, banda)

    rep = max(representacoes, key=nota)
    adaptacao = ancestral(rep, "AdaptationSet")
    periodo = ancestral(rep, "Period")
    codec = str(rep.get("codecs") or (adaptacao.get("codecs") if adaptacao is not None else "") or "").lower()
    bandwidth = _inteiro_attr(rep, "bandwidth", 0) or 0
    taxa_bruta = rep.get("audioSamplingRate") or (
        adaptacao.get("audioSamplingRate") if adaptacao is not None else None
    )
    sample_rate = None
    if taxa_bruta:
        primeira = str(taxa_bruta).strip().split()[0] if str(taxa_bruta).strip() else ""
        valor = _inteiro_positivo(primeira)
        if valor is not None and 8000 <= valor <= 768000:
            sample_rate = valor
    # bandwidth do MPD é teto nominal do segmento: p/ FLAC não vira
    # bitrate "real" do arquivo; p/ AAC/EAC3 é a qualidade do tier.
    bitrate = None
    if bandwidth > 0 and "flac" not in codec and "alac" not in codec:
        bitrate = max(1, round(bandwidth / 1000))
    base = _base_url(cadeia(rep))
    duracao_total = _duracao_iso8601(root.get("mediaPresentationDuration")) or (
        _duracao_iso8601(periodo.get("duration")) if periodo is not None else None
    )

    def herdado(nome: str) -> Optional[ET.Element]:
        for dono in (rep, adaptacao, periodo):
            elemento = _filho(dono, nome)
            if elemento is not None:
                return elemento
        return None

    templates = [
        elemento
        for dono in (periodo, adaptacao, rep)
        if (elemento := _filho(dono, "SegmentTemplate")) is not None
    ]
    if templates:
        urls, faixas = _segmentos_template(
            templates,
            base=base,
            rep_id=str(rep.get("id") or ""),
            bandwidth=bandwidth,
            duracao_total=duracao_total,
        )
        return DashInfo(codec, urls, sample_rate, bitrate, False, faixas)
    lista = herdado("SegmentList")
    if lista is not None:
        urls, faixas = _segmentos_lista(lista, base=base)
        return DashInfo(codec, urls, sample_rate, bitrate, False, faixas)
    base_segmento = herdado("SegmentBase")
    if base_segmento is not None:
        if not base:
            raise ManifestError("SegmentBase sem BaseURL do arquivo MP4")
        inicializacao = _filho(base_segmento, "Initialization")
        fonte = str(inicializacao.get("sourceURL") or "").strip() if inicializacao is not None else ""
        if fonte and _resolver(base, fonte) != base:
            # Init em outro arquivo: concatenar init+arquivo inteiro
            # duplicaria o moov; sem suporte, erro claro em vez de
            # arquivo corrompido como sucesso.
            raise ManifestError("SegmentBase com inicialização em arquivo separado")
        return DashInfo(codec, [base], sample_rate, bitrate, True, [None])
    raise ManifestError("MPD sem SegmentTemplate/SegmentList/SegmentBase")


def parse_dash(xml_text: str) -> tuple[str, list[str]]:
    """MPD do Tidal -> ``(codec, [init, seg1, ...])`` (compatibilidade)."""
    detalhe = parse_dash_detalhe(xml_text)
    return detalhe.codec, detalhe.urls


def _decode_b64(text: str) -> bytes:
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ManifestError(f"manifest base64 inválido: {exc}") from exc


class _ComumStream(TypedDict):
    """Campos do ``Stream`` que vêm da resposta, iguais nos dois formatos."""

    track_id: int
    quality: str
    audio_mode: str
    atmos: bool
    bit_depth: Optional[int]
    sample_rate: Optional[int]
    replay_gain: Optional[float]
    peak: Optional[float]
    album_replay_gain: Optional[float]
    album_peak: Optional[float]


def stream_from_playback(info: dict, track_id: int) -> Stream:
    """Converte a resposta de playbackinfo em ``Stream`` (ou levanta erro claro)."""
    if str(info.get("assetPresentation") or "FULL").upper() != "FULL":
        raise PreviewOnly("Apenas prévia (PREVIEW) disponível: verifique a assinatura.")
    mime = str(info.get("manifestMimeType") or "")
    raw = _decode_b64(info.get("manifest") or "")
    tier = str(info.get("audioQuality") or "").upper()
    audio_mode = str(info.get("audioMode") or "").upper()
    # Qualidade real: bitDepth/sampleRate só quando a resposta os traz
    # em unidade plausível (bits 8-32; taxa em Hz, 8000-768000 -- um
    # ``96`` solto não vira "96 Hz" no rótulo, fica desconhecido e o
    # MPD/probe preenche). Ausentes, ficam None -- NUNCA o default do
    # tier (24/96, 16/44,1) disfarçado de real em tags/resumo/pasta;
    # quem refina é o STREAMINFO do remux e o probe do arquivo.
    bits = _inteiro_positivo(info.get("bitDepth"))
    taxa = _inteiro_positivo(info.get("sampleRate"))
    common: _ComumStream = dict(
        track_id=track_id,
        quality=tier,
        audio_mode=audio_mode,
        atmos=audio_mode == DOLBY_ATMOS_TIER or tier == DOLBY_ATMOS_TIER,
        bit_depth=bits if bits is not None and 8 <= bits <= 32 else None,
        sample_rate=taxa if taxa is not None and 8000 <= taxa <= 768000 else None,
        replay_gain=_f(info.get("trackReplayGain")),
        peak=_f(info.get("trackPeakAmplitude")),
        album_replay_gain=_f(info.get("albumReplayGain")),
        album_peak=_f(info.get("albumPeakAmplitude")),
    )

    if "dash" in mime:
        if _is_protected(info.get("encryptionType")):
            raise UnsupportedProtection(f"stream DASH protegido ({info.get('encryptionType')})")
        detalhe = parse_dash_detalhe(raw.decode("utf-8", errors="replace"))
        if common["sample_rate"] is None:
            common["sample_rate"] = detalhe.sample_rate
        return Stream(
            codec=detalhe.codec,
            urls=detalhe.urls,
            is_dash=True,
            bitrate_kbps=detalhe.bitrate_kbps,
            arquivo_unico=detalhe.arquivo_unico,
            faixas_bytes=detalhe.faixas_bytes,
            **common,
        )

    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ManifestError(f"manifest BTS ilegível: {exc}") from exc
    urls = manifest.get("urls") or []
    urls = [str(url) for url in urls if isinstance(url, str) and url.strip()]
    if not urls:
        restrictions = manifest.get("restrictions") or []
        code = restrictions[0].get("code") if restrictions and isinstance(restrictions[0], dict) else None
        raise QualityUnavailable(f"sem URL no manifesto ({code or 'restrito'})")
    if _is_protected(manifest.get("encryptionType")):
        raise UnsupportedProtection(f"stream protegido ({manifest.get('encryptionType')})")
    return Stream(codec=str(manifest.get("codecs") or "").lower(), urls=urls, is_dash=False, **common)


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
                "faixa %s: Atmos pedido, stream não-Atmos; fallback PCM",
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
            # Qualidade real é a do codec entregue, não só o nome do
            # tier: AAC/MP3 respondendo como LOSSLESS/HI_RES é queda
            # silenciosa (nomeia HIGH/LOW pelo bitrate do manifesto);
            # FLAC respondendo como LOW/HIGH é lossless de verdade.
            codec = (stream.codec or "").lower()
            if not is_dolby and returned_rank is not None:
                if returned_rank >= 2 and any(token in codec for token in ("mp4a", "aac", "mp3")):
                    stream.quality = (
                        "LOW" if stream.bitrate_kbps is not None and stream.bitrate_kbps <= 96 else "HIGH"
                    )
                    returned_rank = QUALITY_BY_NAME[stream.quality]
                elif returned_rank <= 1 and "flac" in codec:
                    stream.quality = "LOSSLESS"
                    returned_rank = QUALITY_BY_NAME["LOSSLESS"]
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
            raise ManifestError(f"manifesto de vídeo ilegível: {exc}") from exc
        urls = manifest.get("urls") or []
        if not urls:
            ultimo = NonStreamable("sem URL no manifesto de vídeo")
            continue
        return urls[0], candidata
    assert ultimo is not None
    raise ultimo
