"""Segmento MP4 no CDN igual ao app: manifesto/segmentos/Range/headers.

Cobre as divergências corrigidas na fatia MP4/CloudFront: MPD com
BaseURL relativa, template herdado/formatado, várias Representations,
SegmentList com mediaRange, SegmentBase (MP4 único), proteção
declarada no MPD, qualidade real do manifesto, Range validado nas
partes BTS e nos segmentos DASH/HLS (EXT-X-BYTERANGE) e headers de
mídia sem compressão de transporte e sem Authorization p/ o CDN.
"""

import asyncio
import json

import pytest
from fakes import b64, make_client
from tidal_dl.exceptions import DownloadError, ManifestError, UnsupportedProtection

from tidal_dl import hls
from tidal_dl import manifest as m


def run(c):
    return asyncio.run(c)


def _mpd(corpo: str, attrs: str = "") -> str:
    return f'<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" {attrs}><Period>{corpo}</Period></MPD>'


def test_mpd_baseurl_relativa_e_template_herdado():
    xml = _mpd(
        "<BaseURL>https://cdn.example/faixa/</BaseURL>"
        '<AdaptationSet mimeType="audio/mp4" codecs="flac">'
        '<SegmentTemplate initialization="init.mp4" media="seg$Number%03d$.m4s" '
        'startNumber="1"><SegmentTimeline><S d="10" r="1"/></SegmentTimeline>'
        "</SegmentTemplate>"
        '<Representation id="a1" bandwidth="3000000" audioSamplingRate="96000"/>'
        "</AdaptationSet>"
    )
    detalhe = m.parse_dash_detalhe(xml)
    assert detalhe.codec == "flac"
    assert detalhe.urls == [
        "https://cdn.example/faixa/init.mp4",
        "https://cdn.example/faixa/seg001.m4s",
        "https://cdn.example/faixa/seg002.m4s",
    ]
    assert detalhe.sample_rate == 96000
    assert detalhe.bitrate_kbps is None  # bandwidth de FLAC não vira bitrate


def test_mpd_escolhe_representation_audio_maior_banda():
    xml = _mpd(
        '<AdaptationSet mimeType="video/mp4"><Representation id="v" codecs="avc1" '
        'bandwidth="9000000"><SegmentTemplate initialization="v/init.mp4" '
        'media="v/$Number$.m4s"><SegmentTimeline><S d="10"/></SegmentTimeline>'
        "</SegmentTemplate></Representation></AdaptationSet>"
        '<AdaptationSet mimeType="audio/mp4">'
        '<Representation id="lo" codecs="mp4a.40.2" bandwidth="128000">'
        '<SegmentTemplate initialization="lo/init.mp4" media="lo/$Number$.m4s">'
        '<SegmentTimeline><S d="10"/></SegmentTimeline></SegmentTemplate>'
        "</Representation>"
        '<Representation id="hi" codecs="mp4a.40.2" bandwidth="320000" '
        'audioSamplingRate="48000">'
        '<SegmentTemplate initialization="hi/init.mp4" media="hi/$RepresentationID$-$Bandwidth$-$Time$.m4s">'
        '<SegmentTimeline><S t="100" d="10" r="1"/></SegmentTimeline></SegmentTemplate>'
        "</Representation></AdaptationSet>"
    )
    detalhe = m.parse_dash_detalhe(xml)
    assert detalhe.urls[0] == "hi/init.mp4"
    assert detalhe.urls[1:] == ["hi/hi-320000-100.m4s", "hi/hi-320000-110.m4s"]
    assert (detalhe.sample_rate, detalhe.bitrate_kbps) == (48000, 320)


def test_mpd_timeline_r_menos_um_e_sem_namespace():
    xml = (
        '<MPD mediaPresentationDuration="PT30S"><Period><AdaptationSet>'
        '<Representation codecs="flac" bandwidth="1">'
        '<SegmentTemplate timescale="10" initialization="i.mp4" media="s$Number$.m4s">'
        '<SegmentTimeline><S d="100" r="-1"/></SegmentTimeline></SegmentTemplate>'
        "</Representation></AdaptationSet></Period></MPD>"
    )
    codec, urls = m.parse_dash(xml)
    assert codec == "flac" and len(urls) == 4  # init + 3 segmentos de 10 s


def test_mpd_template_duration_sem_timeline():
    xml = _mpd(
        '<AdaptationSet><Representation codecs="flac" bandwidth="1">'
        '<SegmentTemplate timescale="1" duration="5" initialization="i.mp4" '
        'media="s$Number$.m4s"/></Representation></AdaptationSet>',
        'mediaPresentationDuration="PT12S"',
    )
    assert len(m.parse_dash(xml)[1]) == 4  # init + ceil(12/5)


@pytest.mark.parametrize(
    "xml",
    [
        _mpd(
            '<AdaptationSet><Representation codecs="flac">'
            '<SegmentTemplate initialization="i" media="s$Foo$.m4s">'
            '<SegmentTimeline><S d="1"/></SegmentTimeline></SegmentTemplate>'
            "</Representation></AdaptationSet>"
        ),
        _mpd(
            '<AdaptationSet><Representation codecs="flac">'
            '<SegmentTemplate startNumber="x" initialization="i" media="s$Number$.m4s">'
            '<SegmentTimeline><S d="1"/></SegmentTimeline></SegmentTemplate>'
            "</Representation></AdaptationSet>"
        ),
        _mpd(
            '<AdaptationSet><Representation codecs="flac">'
            '<SegmentTemplate initialization="i" media="s$Number$.m4s">'
            '<SegmentTimeline><S d="1" r="999999"/></SegmentTimeline></SegmentTemplate>'
            "</Representation></AdaptationSet>"
        ),
    ],
)
def test_mpd_invalido_e_erro_de_manifesto(xml):
    with pytest.raises(ManifestError):
        m.parse_dash(xml)


def test_mpd_segment_list_com_media_range():
    xml = _mpd(
        "<BaseURL>https://cdn.example/um.mp4</BaseURL>"
        '<AdaptationSet mimeType="audio/mp4"><Representation codecs="flac" bandwidth="1">'
        "<SegmentList>"
        '<Initialization sourceURL="https://cdn.example/um.mp4" range="0-99"/>'
        '<SegmentURL media="https://cdn.example/um.mp4" mediaRange="100-199"/>'
        '<SegmentURL media="https://cdn.example/um.mp4" mediaRange="200-299"/>'
        "</SegmentList></Representation></AdaptationSet>"
    )
    detalhe = m.parse_dash_detalhe(xml)
    assert detalhe.faixas_bytes == [(0, 99), (100, 199), (200, 299)]
    assert not detalhe.arquivo_unico


def test_mpd_segment_base_mp4_unico():
    xml = _mpd(
        '<AdaptationSet mimeType="audio/mp4">'
        '<Representation codecs="flac" bandwidth="3000000" audioSamplingRate="192000">'
        "<BaseURL>https://cdn.example/faixa.mp4</BaseURL>"
        '<SegmentBase indexRange="100-199"><Initialization range="0-99"/></SegmentBase>'
        "</Representation></AdaptationSet>"
    )
    detalhe = m.parse_dash_detalhe(xml)
    assert detalhe.arquivo_unico and detalhe.urls == ["https://cdn.example/faixa.mp4"]
    assert detalhe.sample_rate == 192000


def test_mpd_protecao_declarada_sem_encryption_type():
    protegido = _mpd(
        "<AdaptationSet><ContentProtection "
        'schemeIdUri="urn:uuid:edef8ba9-79d6-4ace-a3c8-27dcd51d21ed"/>'
        '<Representation codecs="flac"><SegmentTemplate initialization="i" '
        'media="s$Number$.m4s"><SegmentTimeline><S d="1"/></SegmentTimeline>'
        "</SegmentTemplate></Representation></AdaptationSet>"
    )
    with pytest.raises(UnsupportedProtection):
        m.parse_dash(protegido)
    aberto = _mpd(
        "<AdaptationSet><ContentProtection "
        'schemeIdUri="urn:mpeg:dash:mp4protection:2011" value="cenc"/>'
        '<Representation codecs="flac"><SegmentTemplate initialization="i" '
        'media="s$Number$.m4s"><SegmentTimeline><S d="1"/></SegmentTimeline>'
        "</SegmentTemplate></Representation></AdaptationSet>"
    )
    assert m.parse_dash(aberto)[0] == "flac"


def _playback_dash(xml: str, **extra) -> dict:
    info = {
        "manifestMimeType": "application/dash+xml",
        "audioQuality": "HI_RES_LOSSLESS",
        "assetPresentation": "FULL",
        "encryptionType": "NONE",
        "manifest": b64(xml),
    }
    info.update(extra)
    return info


def test_qualidade_real_do_mpd_e_taxa_implausivel():
    xml = _mpd(
        '<AdaptationSet mimeType="audio/mp4"><Representation codecs="flac" '
        'bandwidth="3000000" audioSamplingRate="96000">'
        '<SegmentTemplate initialization="https://cdn/i.mp4" '
        'media="https://cdn/s$Number$.m4s"><SegmentTimeline><S d="1"/></SegmentTimeline>'
        "</SegmentTemplate></Representation></AdaptationSet>"
    )
    # sampleRate=96 (kHz solto) não vira 96 Hz: vale o audioSamplingRate.
    stream = m.stream_from_playback(_playback_dash(xml, bitDepth=24, sampleRate=96), 1)
    assert (stream.bit_depth, stream.sample_rate) == (24, 96000)
    stream = m.stream_from_playback(_playback_dash(xml, bitDepth=99), 1)
    assert stream.bit_depth is None


def test_codec_com_perda_nao_responde_como_lossless():
    info = {
        "manifestMimeType": "application/vnd.tidal.bts",
        "audioQuality": "HI_RES_LOSSLESS",
        "assetPresentation": "FULL",
        "manifest": b64(
            json.dumps({"urls": ["https://cdn/a.m4a"], "codecs": "mp4a.40.2", "encryptionType": "NONE"})
        ),
    }

    class API:
        async def playback_info(self, track_id, quality):
            return info

    quedas = []
    stream = run(m.resolve_stream(API(), 1, 4, on_fallback=lambda a, b, e: quedas.append((a, b))))
    assert stream.quality == "HIGH"
    assert quedas == [("HI_RES_LOSSLESS", "HIGH")]


def test_hls_byterange_segmento_e_map():
    texto = (
        "#EXTM3U\n"
        '#EXT-X-MAP:URI="filme.mp4",BYTERANGE="100@0"\n'
        "#EXT-X-BYTERANGE:200@100\nfilme.mp4\n"
        "#EXT-X-BYTERANGE:200\nfilme.mp4\n"
        "#EXT-X-ENDLIST\n"
    )
    playlist = hls.parse_media_playlist(texto, "https://cdn/")
    assert playlist.init_byte_range == (0, 99)
    assert [s.byte_range for s in playlist.segments] == [(100, 299), (300, 499)]


def test_hls_byterange_baixa_faixa_com_range(tmp_path):
    dados = bytes(range(256)) * 4
    texto = (
        "#EXTM3U\n"
        '#EXT-X-MAP:URI="filme.mp4",BYTERANGE="10@0"\n'
        "#EXT-X-BYTERANGE:20@10\nfilme.mp4\n"
        "#EXT-X-BYTERANGE:20\nfilme.mp4\n"
        "#EXT-X-ENDLIST\n"
    )
    client, backend = make_client()
    backend.files["https://cdn/filme.mp4"] = dados
    backend.files["https://cdn/lista.m3u8"] = texto.encode()
    destino = tmp_path / "video.mp4"
    resultado = run(hls.download_hls(client, "https://cdn/lista.m3u8", str(destino), sleep=_sem_espera))
    assert destino.read_bytes() == dados[:50]
    assert resultado["bytes"] == 40
    ranges = [(c[4] or {}).get("Range") for c in backend.calls if c[0] == "STREAM"]
    assert ranges == ["bytes=0-9", "bytes=10-29", "bytes=30-49"]
    # Headers de mídia: identity, sem Authorization p/ o CDN.
    for chamada in backend.calls:
        if chamada[0] == "STREAM":
            assert chamada[4]["Accept-Encoding"] == "identity"
            assert "Authorization" not in chamada[4]


async def _sem_espera(_segundos):
    return None


def test_hls_map_que_troca_no_meio_e_erro():
    texto = '#EXTM3U\n#EXT-X-MAP:URI="init1.mp4"\nseg0.m4s\n#EXT-X-MAP:URI="init2.mp4"\nseg1.m4s\n'
    with pytest.raises(DownloadError):
        hls.parse_media_playlist(texto, "https://cdn/")


def _downloader(client):
    from types import SimpleNamespace

    from tidal_dl.downloads.downloader import Downloader

    dl = object.__new__(Downloader)
    dl.api = SimpleNamespace(http=client)
    dl.settings = SimpleNamespace(download_parts=3, segment_workers=2, retries=1, progress_bar=False)
    dl._workers = 1
    dl._parallel = False
    dl._sleep = _sem_espera
    return dl


def test_segmento_dash_com_faixa_e_headers():
    dados = bytes(range(256))
    client, backend = make_client()
    backend.files["https://cdn/um.mp4"] = dados
    dl = _downloader(client)
    assert run(dl._fetch_segment("https://cdn/um.mp4", (10, 19))) == dados[10:20]
    chamada = backend.calls[-1]
    assert chamada[4] == {"Accept-Encoding": "identity", "Range": "bytes=10-19"}


def test_segmento_dash_pagina_de_erro_e_truncado():
    client, backend = make_client()
    backend.files["https://cdn/seg.m4s"] = b"<html>erro</html>"
    dl = _downloader(client)
    # Sem content-type HTML no fake, o corpo passa; com ele, é erro.
    backend.handler = None
    import contextlib

    from fakes import FakeStream

    @contextlib.asynccontextmanager
    async def stream_html(url, *, headers=None, timeout=None):
        yield FakeStream(200, b"<html>erro</html>", {"content-type": "text/html"})

    @contextlib.asynccontextmanager
    async def stream_truncado(url, *, headers=None, timeout=None):
        yield FakeStream(200, b"12345", {"content-length": "10"})

    client.backend.stream = stream_html
    with pytest.raises(DownloadError):
        run(dl._fetch_segment("https://cdn/seg.m4s"))
    client.backend.stream = stream_truncado
    with pytest.raises(DownloadError):
        run(dl._fetch_segment("https://cdn/seg.m4s"))


def test_partes_bts_cdn_que_ignora_range_na_parte_volta_pra_unica(tmp_path):
    dados = bytes(range(256)) * 8
    client, backend = make_client()
    backend.files["https://cdn/a.flac"] = dados
    original = backend.stream
    chamadas = {"n": 0}

    def stream(url, *, headers=None, timeout=None):
        chamadas["n"] += 1
        if chamadas["n"] > 1:
            backend.honor_range = False  # sonda 206, partes 200
        return original(url, headers=headers, timeout=timeout)

    backend.stream = stream
    dl = _downloader(client)
    destino = tmp_path / "a.flac.tmp"
    state = {"bytes": 0, "seg": 0, "capa": "", "announced": True}
    run(dl._bts_attempt("https://cdn/a.flac", str(destino), state, "a", False))
    assert destino.read_bytes() == dados


def test_partes_bts_range_exato_grava_arquivo_certo(tmp_path):
    dados = bytes(range(256)) * 8
    client, backend = make_client()
    backend.files["https://cdn/a.flac"] = dados
    dl = _downloader(client)
    destino = tmp_path / "a.flac.tmp"
    state = {"bytes": 0, "seg": 0, "capa": "", "announced": True}
    assert run(dl._bts_em_partes("https://cdn/a.flac", str(destino), state, "a", False, 3))
    assert destino.read_bytes() == dados
    ranges = [(c[4] or {}).get("Range") for c in backend.calls if c[0] == "STREAM"]
    assert ranges[0] == "bytes=0-0" and len(ranges) == 4


def test_mpd_segment_list_faixas_na_url_base():
    # devin #182: sem sourceURL/media, init e segmentos são faixas do
    # recurso da BaseURL.
    xml = _mpd(
        "<BaseURL>https://cdn.example/faixa.mp4</BaseURL>"
        '<AdaptationSet mimeType="audio/mp4" codecs="flac">'
        "<SegmentList>"
        '<Initialization range="0-99"/>'
        '<SegmentURL mediaRange="100-199"/>'
        '<SegmentURL mediaRange="200-299"/>'
        "</SegmentList>"
        '<Representation id="a1" bandwidth="3000000"/>'
        "</AdaptationSet>"
    )
    detalhe = m.parse_dash_detalhe(xml)
    assert detalhe.urls == ["https://cdn.example/faixa.mp4"] * 3
    assert detalhe.faixas_bytes == [(0, 99), (100, 199), (200, 299)]


def test_mpd_template_sobrescrita_parcial_herda_pai():
    # devin #182: Representation troca só startNumber; initialization,
    # media e timeline vêm do AdaptationSet.
    xml = _mpd(
        '<AdaptationSet mimeType="audio/mp4" codecs="flac">'
        '<SegmentTemplate initialization="init.mp4" media="seg$Number$.m4s" startNumber="1">'
        '<SegmentTimeline><S d="10" r="1"/></SegmentTimeline></SegmentTemplate>'
        '<Representation id="a1" bandwidth="3000000">'
        '<SegmentTemplate startNumber="7"/></Representation>'
        "</AdaptationSet>"
    )
    detalhe = m.parse_dash_detalhe(xml)
    assert detalhe.urls == ["init.mp4", "seg7.m4s", "seg8.m4s"]


def test_mpd_r_menos_um_com_presentation_time_offset():
    # devin #182: fim do r=-1 no referencial de t (PTO + duração).
    xml = _mpd(
        '<AdaptationSet mimeType="audio/mp4" codecs="flac">'
        '<SegmentTemplate initialization="init.mp4" media="seg$Time$.m4s" '
        'presentationTimeOffset="10">'
        '<SegmentTimeline><S t="10" d="10" r="-1"/></SegmentTimeline></SegmentTemplate>'
        '<Representation id="a1" bandwidth="3000000"/>'
        "</AdaptationSet>",
        attrs='mediaPresentationDuration="PT30S"',
    )
    detalhe = m.parse_dash_detalhe(xml)
    assert detalhe.urls == ["init.mp4", "seg10.m4s", "seg20.m4s", "seg30.m4s"]


def test_segmento_206_curto_sem_content_length_e_erro():
    # devin #182: Content-Range anuncia 100-199, corpo traz 90 bytes e
    # nenhum Content-Length: DASH e HLS rejeitam, não concatenam.
    import contextlib

    from fakes import FakeStream

    @contextlib.asynccontextmanager
    async def stream_curto(url, *, headers=None, timeout=None):
        yield FakeStream(206, b"x" * 90, {"content-range": "bytes 100-199/500"})

    client, _backend = make_client()
    dl = _downloader(client)
    client.backend.stream = stream_curto
    with pytest.raises(DownloadError):
        run(dl._fetch_segment("https://cdn/um.mp4", (100, 199)))
    with pytest.raises(DownloadError):
        run(hls._get_bytes(client, "https://cdn/um.mp4", byte_range=(100, 199)))


def test_mpd_timescale_invalida_e_erro_de_manifesto():
    # devin #182: timescale presente mas ilegível não assume 1 (a lista
    # de segmentos encolheria em silêncio).
    xml = _mpd(
        '<AdaptationSet mimeType="audio/mp4" codecs="flac">'
        '<SegmentTemplate initialization="init.mp4" media="seg$Number$.m4s" '
        'duration="5000" timescale="abc"/>'
        '<Representation id="a1" bandwidth="3000000"/>'
        "</AdaptationSet>",
        attrs='mediaPresentationDuration="PT12S"',
    )
    with pytest.raises(ManifestError):
        m.parse_dash_detalhe(xml)
