"""Testes de download de vídeo (HLS) via ``Downloader.download_video``."""

import asyncio
import os
from pathlib import Path

import pytest
from fakes import b64, jresp, make_client, make_ts
from tidal_dl.downloader import Downloader
from tidal_dl.exceptions import ResourceNotFoundError
from tidal_dl.models import Artist, Video
from tidal_dl.settings import TidalDLSettings

from tidal_dl import auth, db, sentinel
from tidal_dl.api import TidalAPI
from tidal_dl.auxiliares.ffmpeg import InfoFFmpeg

MEDIA = "#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:0\nseg0.ts\n#EXT-X-ENDLIST\n"


def run(c):
    return asyncio.run(c)


def make(tmp_path, *, video_id=99, handler=None, **kw):
    def default_handler(method, url, params, data, headers):
        if f"videos/{video_id}/playbackinfopostpaywall" in url:
            return jresp(
                {
                    "assetPresentation": "FULL",
                    "manifestMimeType": "application/vnd.tidal.emu",
                    "manifest": b64('{"urls": ["https://cdn/media.m3u8"]}'),
                }
            )
        if f"videos/{video_id}" in url:
            return jresp(
                {
                    "id": video_id,
                    "title": "Music Video",
                    "artist": {"name": "Artist"},
                    "releaseDate": "2023-05-01",
                }
            )
        return jresp({}, 404)

    client, backend = make_client(handler or default_handler)
    backend.files["https://cdn/media.m3u8"] = MEDIA.encode()
    backend.files["https://cdn/seg0.ts"] = make_ts()
    api = TidalAPI(client, auth.Credentials("t", "r", 9e12, "7", "BR"))
    settings = TidalDLSettings(video_directory=str(tmp_path / "Videos"), **kw)
    settings.validate()
    return Downloader(api, settings, db_path=str(tmp_path / "t.db")), backend


def test_download_video_completo(tmp_path, capsys):
    dl, backend = make(tmp_path)
    res = run(dl.download_video(99))
    assert res.ok and res.tracks[0].success
    path = res.tracks[0].path
    assert path.endswith(".mp4") and Path(path).read_bytes()[4:8] == b"ftyp"
    out = capsys.readouterr().out
    assert "VÍDEO" in out and "Baixando: [VIDEO] Music Video" in out
    assert "└─ Concluído: [VIDEO] Music Video" in out and "RESUMO DO VÍDEO" in out
    assert "[01/01] Music Video" in out
    assert not os.path.isfile(path + ".json")  # MP4 recebe tags nativas
    assert db.is_downloaded(str(tmp_path / "t.db"), 99, "video") == path
    # sentinela é só para álbuns; vídeo não deve criar uma
    assert not sentinel.has_sentinel(os.path.dirname(path))


def test_download_video_pula_se_ja_baixado(tmp_path):
    dl, backend = make(tmp_path)
    res1 = run(dl.download_video(99))
    dl2, _ = make(tmp_path)
    dl2.db_path = dl.db_path
    res2 = run(dl2.download_video(99))
    assert res2.skipped and res2.tracks[0].path == res1.tracks[0].path


def test_download_video_nome_de_arquivo_usa_artista_titulo_ano(tmp_path):
    dl, _ = make(tmp_path)
    res = run(dl.download_video(99))
    assert os.path.basename(res.tracks[0].path) == "Artist - Music Video (2023) [TIDAL ID 99].mp4"


def test_video_filename_diferencia_ids_com_titulo_igual(tmp_path):
    dl, _ = make(tmp_path)
    artist = Artist(name="Artist")
    video_a = Video(1001, "Dead Man", artist=artist, release_date="2025-02-14")
    video_b = Video(1002, "Dead Man", artist=video_a.artist, release_date="2025-02-14")

    nome_a = dl.video_filename(video_a)
    nome_b = dl.video_filename(video_b)

    assert nome_a != nome_b
    assert nome_a.endswith("[TIDAL ID 1001]")
    assert nome_b.endswith("[TIDAL ID 1002]")


def test_download_video_inexistente(tmp_path):
    def handler(method, url, params, data, headers):
        return jresp({"userMessage": "nao existe"}, 404)

    dl, _ = make(tmp_path, handler=handler)
    with pytest.raises(ResourceNotFoundError):
        run(dl.download_video(99))


def test_download_video_com_ffmpeg_ausente_vira_mp4_python(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        "tidal_dl.downloader.descobrir_ffmpeg",
        lambda loc="": InfoFFmpeg(motivo="ffmpeg não encontrado"),
    )
    dl, _ = make(tmp_path)
    res = run(dl.download_video(99))
    assert res.tracks[0].path.endswith(".mp4") and res.tracks[0].file_format == "MP4"
    out = capsys.readouterr().out
    assert "mantido em TS" not in out


def test_download_video_remux_none_ainda_vira_mp4(tmp_path, capsys):
    # --remux é do FLAC; vídeo TS sempre vira MP4.
    dl, _ = make(tmp_path, remux="none")
    res = run(dl.download_video(99))
    assert res.tracks[0].path.endswith(".mp4")


def test_download_video_falha_de_stream_registra_erro(tmp_path):
    def handler(method, url, params, data, headers):
        if "playbackinfopostpaywall" in url:
            return jresp({"userMessage": "sem manifest"})
        if "videos/99" in url:
            return jresp({"id": 99, "title": "X", "artist": {"name": "A"}})
        return jresp({}, 404)

    dl, _ = make(tmp_path, handler=handler)
    res = run(dl.download_video(99))
    assert not res.ok and "manifest" in res.tracks[0].error.lower()
    assert not any(f.startswith("~tmp_") for f in os.listdir(dl.settings.video_directory))


def test_download_video_com_master_playlist_e_qualidade(tmp_path):
    master = (
        "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=500000\nlow.m3u8\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=5000000\nhigh.m3u8\n"
    )

    def handler(method, url, params, data, headers):
        if "playbackinfopostpaywall" in url:
            assert params["videoquality"] == "LOW"
            return jresp(
                {
                    "assetPresentation": "FULL",
                    "manifestMimeType": "application/vnd.tidal.emu",
                    "manifest": b64('{"urls": ["https://cdn/master.m3u8"]}'),
                }
            )
        if "videos/99" in url:
            return jresp({"id": 99, "title": "X", "artist": {"name": "A"}})
        return jresp({}, 404)

    dl, backend = make(tmp_path, handler=handler, video_quality="low")
    backend.files["https://cdn/master.m3u8"] = master.encode()
    backend.files["https://cdn/low.m3u8"] = MEDIA.encode()
    res = run(dl.download_video(99))
    assert res.ok


def test_download_video_segmentos_criptografados(tmp_path):
    import os as _os

    from fakes import exigir_cryptography

    exigir_cryptography()
    from cryptography.hazmat.primitives import padding as _padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    key = _os.urandom(16)

    def enc(pt, seq):
        iv = seq.to_bytes(16, "big")
        padder = _padding.PKCS7(128).padder()
        padded = padder.update(pt) + padder.finalize()
        return Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor().update(padded)

    def handler(method, url, params, data, headers):
        if "playbackinfopostpaywall" in url:
            return jresp(
                {
                    "assetPresentation": "FULL",
                    "manifestMimeType": "application/vnd.tidal.emu",
                    "manifest": b64('{"urls": ["https://cdn/media.m3u8"]}'),
                }
            )
        if "videos/99" in url:
            return jresp({"id": 99, "title": "X", "artist": {"name": "A"}})
        return jresp({}, 404)

    dl, backend = make(tmp_path, handler=handler)
    media = '#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:0\n#EXT-X-KEY:METHOD=AES-128,URI="https://cdn/key"\nseg0.ts\n'
    backend.files["https://cdn/media.m3u8"] = media.encode()
    backend.files["https://cdn/key"] = key
    backend.files["https://cdn/seg0.ts"] = enc(make_ts(), 0)
    res = run(dl.download_video(99))
    assert res.ok and res.tracks[0].path.endswith(".mp4")


def test_download_video_high_fallback_medium_e_qualidade_real(tmp_path, capsys):
    """HIGH indisponível p/ a conta: desce p/ MEDIUM (teto respeitado,
    nunca acima do config) e a qualidade exibida é a da variante."""
    master = (
        "#EXTM3U\n"
        '#EXT-X-STREAM-INF:BANDWIDTH=1000000,RESOLUTION=640x360,CODECS="avc1.4d401f,mp4a.40.2"\n'
        "low.m3u8\n"
        '#EXT-X-STREAM-INF:BANDWIDTH=5000000,RESOLUTION=1280x720,CODECS="avc1.640028,mp4a.40.2"\n'
        "mid.m3u8\n"
    )
    pedidos = []

    def handler(method, url, params, data, headers):
        if "playbackinfopostpaywall" in url:
            pedidos.append(params["videoquality"])
            if params["videoquality"] == "HIGH":
                return jresp({"userMessage": "sem manifest"})
            return jresp(
                {
                    "assetPresentation": "FULL",
                    "manifestMimeType": "application/vnd.tidal.emu",
                    "manifest": b64('{"urls": ["https://cdn/master.m3u8"]}'),
                }
            )
        if "videos/99" in url:
            return jresp({"id": 99, "title": "X", "artist": {"name": "A"}})
        return jresp({}, 404)

    dl, backend = make(tmp_path, handler=handler)  # padrão HIGH
    backend.files["https://cdn/master.m3u8"] = master.encode()
    backend.files["https://cdn/mid.m3u8"] = MEDIA.encode()
    res = run(dl.download_video(99))
    assert res.ok and pedidos == ["HIGH", "MEDIUM"]
    assert res.tracks[0].quality.startswith("1280x720 · 5,0 Mbps")
    out = capsys.readouterr().out
    assert "indisponível em HIGH" in out and "1280x720" in out


def test_download_video_sem_fallback_nao_desce(tmp_path):
    pedidos = []

    def handler(method, url, params, data, headers):
        if "playbackinfopostpaywall" in url:
            pedidos.append(params["videoquality"])
            return jresp({"userMessage": "sem manifest"})
        if "videos/99" in url:
            return jresp({"id": 99, "title": "X", "artist": {"name": "A"}})
        return jresp({}, 404)

    dl, _ = make(tmp_path, handler=handler, allow_quality_fallback=False)
    res = run(dl.download_video(99))
    assert not res.ok and pedidos == ["HIGH"]


def test_download_video_manifest_vazio_desce_qualidade(tmp_path):
    pedidos = []

    def handler(method, url, params, data, headers):
        if "playbackinfopostpaywall" in url:
            pedidos.append(params["videoquality"])
            if params["videoquality"] == "HIGH":
                return jresp({"assetPresentation": "FULL", "manifest": None})
            return jresp(
                {
                    "assetPresentation": "FULL",
                    "manifestMimeType": "application/vnd.tidal.emu",
                    "manifest": b64('{"urls": ["https://cdn/media.m3u8"]}'),
                }
            )
        if "videos/99" in url:
            return jresp({"id": 99, "title": "X", "artist": {"name": "A"}})
        return jresp({}, 404)

    dl, _ = make(tmp_path, handler=handler)
    res = run(dl.download_video(99))
    assert res.ok and pedidos == ["HIGH", "MEDIUM"]


def test_download_video_high_so_audio_separado_desce_medium(tmp_path):
    master_separado = (
        "#EXTM3U\n"
        '#EXT-X-STREAM-INF:BANDWIDTH=6000000,RESOLUTION=1920x1080,AUDIO="audio"\n'
        "1080p-sem-audio.m3u8\n"
    )
    pedidos = []

    def handler(method, url, params, data, headers):
        if "playbackinfopostpaywall" in url:
            pedidos.append(params["videoquality"])
            master = "master-separado" if params["videoquality"] == "HIGH" else "media"
            return jresp(
                {
                    "assetPresentation": "FULL",
                    "manifestMimeType": "application/vnd.tidal.emu",
                    "manifest": b64(f'{{"urls": ["https://cdn/{master}.m3u8"]}}'),
                }
            )
        if "videos/99" in url:
            return jresp({"id": 99, "title": "X", "artist": {"name": "A"}})
        return jresp({}, 404)

    dl, backend = make(tmp_path, handler=handler)
    backend.files["https://cdn/master-separado.m3u8"] = master_separado.encode()
    res = run(dl.download_video(99))
    assert res.ok and pedidos == ["HIGH", "MEDIUM"]


def test_download_video_403_high_desce_medium_e_manifest_ilegivel_nao(tmp_path):
    pedidos = []

    def handler_403(method, url, params, data, headers):
        if "playbackinfopostpaywall" in url:
            pedidos.append(params["videoquality"])
            if params["videoquality"] == "HIGH":
                return jresp({"userMessage": "sem permissão"}, 403)
            return jresp(
                {
                    "assetPresentation": "FULL",
                    "manifestMimeType": "application/vnd.tidal.emu",
                    "manifest": b64('{"urls": ["https://cdn/media.m3u8"]}'),
                }
            )
        if "videos/99" in url:
            return jresp({"id": 99, "title": "X", "artist": {"name": "A"}})
        return jresp({}, 404)

    dl, _ = make(tmp_path, handler=handler_403)
    res = run(dl.download_video(99))
    assert res.ok and pedidos == ["HIGH", "MEDIUM"]

    pedidos.clear()

    def handler_ilegivel(method, url, params, data, headers):
        if "playbackinfopostpaywall" in url:
            pedidos.append(params["videoquality"])
            return jresp(
                {
                    "assetPresentation": "FULL",
                    "manifestMimeType": "application/vnd.tidal.emu",
                    "manifest": b64("isto não é json"),
                }
            )
        if "videos/99" in url:
            return jresp({"id": 99, "title": "X", "artist": {"name": "A"}})
        return jresp({}, 404)

    dl2, _ = make(tmp_path, handler=handler_ilegivel)
    dl2.db_path = str(tmp_path / "outro.db")
    res2 = run(dl2.download_video(99))
    assert not res2.ok and pedidos == ["HIGH"]
    assert "ilegível" in res2.tracks[0].error
