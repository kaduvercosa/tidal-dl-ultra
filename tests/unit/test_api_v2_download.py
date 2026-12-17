"""Testes offline do caminho experimental de download de uma faixa via v2."""

import asyncio
import base64

import pytest
from fakes import dash_mpd, jresp, make_client

from tidal_dl import auth
from tidal_dl.api import TidalAPI
from tidal_dl.cli import _api_v2_download_source_error
from tidal_dl.commands import build_parser
from tidal_dl.constants import API_V2_URL
from tidal_dl.exceptions import TidalDLException, UnsupportedProtection
from tidal_dl.manifest import stream_from_playback


def run(coro):
    return asyncio.run(coro)


def make_api(handler):
    client, backend = make_client(handler)
    creds = auth.Credentials("token", "refresh", 9e12, "7", "BR")
    api = TidalAPI(client, creds)
    api.use_api_v2_track_downloads = True
    return api, backend


def manifest_document(*, attrs=None):
    mpd = dash_mpd("https://cdn.example.test/track", 2).encode()
    defaults = {
        "trackPresentation": "FULL",
        "formats": ["FLAC_HIRES"],
        "uri": "data:application/dash+xml;base64," + base64.b64encode(mpd).decode("ascii"),
        "trackAudioNormalizationData": {"replayGain": -6.2, "peakAmplitude": 0.95},
        "albumAudioNormalizationData": {"replayGain": -7.1, "peakAmplitude": 0.99},
    }
    defaults.update(attrs or {})
    return {"data": {"id": "121210884", "type": "trackManifests", "attributes": defaults}, "links": {"self": "/trackManifests/121210884"}}


def test_download_v2_usa_track_manifest_e_entrega_stream_dash_ao_pipeline_atual():
    api, backend = make_api(lambda *args: jresp(manifest_document()))

    info = run(api.playback_info(121210884, "HI_RES_LOSSLESS"))
    stream = stream_from_playback(info, 121210884)

    method, url, params, data, headers = backend.calls[0]
    assert method == "GET" and data is None
    assert url == f"{API_V2_URL}/trackManifests/121210884"
    assert params == {
        "countryCode": "BR",
        "adaptive": True,
        "formats": ["FLAC_HIRES"],
        "manifestType": "MPEG_DASH",
        "uriScheme": "DATA",
        "usage": "DOWNLOAD",
    }
    assert headers["Accept"] == "application/vnd.api+json"
    assert headers["Authorization"] == "Bearer token"
    assert stream.track_id == 121210884
    assert stream.is_dash and stream.is_flac
    assert stream.quality == "HI_RES_LOSSLESS"
    assert stream.urls == [
        "https://cdn.example.test/track/init.mp4",
        "https://cdn.example.test/track/seg1.m4s",
        "https://cdn.example.test/track/seg2.m4s",
    ]
    assert (stream.replay_gain, stream.peak, stream.album_replay_gain, stream.album_peak) == (
        -6.2,
        0.95,
        -7.1,
        0.99,
    )


def test_download_v2_recusa_manifesto_com_drm():
    api, _backend = make_api(lambda *args: jresp(manifest_document(attrs={"drmData": {}})))

    with pytest.raises(UnsupportedProtection, match="DRM"):
        run(api.playback_info(121210884, "HI_RES_LOSSLESS"))


def test_download_v2_mostra_bloqueio_de_tier_sem_tentar_fallback_de_qualidade():
    api, backend = make_api(lambda *args: jresp({"errors": [{"status": "403"}]}, 403))

    with pytest.raises(TidalDLException, match="THIRD_PARTY"):
        run(api.playback_info(121210884, "HI_RES_LOSSLESS"))
    assert len(backend.calls) == 1


def test_cli_expõe_opt_in_de_download_v2():
    args = build_parser().parse_args(
        ["dl", "--api-v2-download", "https://tidal.com/browse/track/121210884"]
    )

    assert args.api_v2_download is True
    assert args.SOURCE == ["https://tidal.com/browse/track/121210884"]


def test_cli_v2_download_restringe_a_uma_faixa_direta():
    assert (
        _api_v2_download_source_error(
            ["https://tidal.com/browse/track/121210884"], queue_token="@fila"
        )
        is None
    )
    assert "faixa" in _api_v2_download_source_error(
        ["https://tidal.com/browse/album/1"], queue_token="@fila"
    )
    assert "uma faixa" in _api_v2_download_source_error(
        ["https://tidal.com/browse/track/1", "https://tidal.com/browse/track/2"],
        queue_token="@fila",
    )
    assert "--tag-only" in _api_v2_download_source_error(
        ["https://tidal.com/browse/track/1"], queue_token="@fila", tag_only=True
    )
