"""``--so-videos`` e remux TS -> MP4 em Python puro (sem ffmpeg)."""

import asyncio
import os

import pytest
from fakes import make_ts
from scenario import Scenario
from test_ashell_eperm import _album_com_videos
from tidal_dl.exceptions import DownloadError

from tidal_dl.downloads.ts_mp4 import remux_ts_mp4


def run(c):
    return asyncio.run(c)


def test_remux_ts_mp4_python_puro(tmp_path):
    src = tmp_path / "video.ts"
    dst = tmp_path / "video.mp4"
    src.write_bytes(make_ts())
    remux_ts_mp4(str(src), str(dst))
    dados = dst.read_bytes()
    assert dados[4:8] == b"ftyp"
    assert b"avc1" in dados and b"mp4a" in dados and b"moov" in dados


def test_remux_ts_invalido_falha_sem_deixar_mp4(tmp_path):
    src = tmp_path / "video.ts"
    dst = tmp_path / "video.mp4"
    src.write_bytes(b"nao e ts")
    with pytest.raises(DownloadError):
        remux_ts_mp4(str(src), str(dst))
    assert not dst.exists()


def test_album_so_videos_ignora_musicas(tmp_path, capsys):
    sc = _album_com_videos(Scenario(tmp_path, tracks=3), videos=2)
    sc.settings.so_videos = True
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert res.ok and len(res.tracks) == 2
    assert all(t.item_kind == "vídeo" and t.success for t in res.tracks)
    assert all(t.path.endswith(".mp4") and os.path.isfile(t.path) for t in res.tracks)
    assert "0 · ignoradas" in out and "(--so-videos)" in out
    # Nenhuma música baixada na pasta do álbum.
    musicas = [
        nome
        for _raiz, _pastas, arquivos in os.walk(res.folder)
        for nome in arquivos
        if nome.endswith((".flac", ".m4a"))
    ]
    assert musicas == []


def test_album_so_videos_sem_videos_avisa(tmp_path, capsys):
    sc = _album_com_videos(Scenario(tmp_path, tracks=2), videos=0)
    sc.settings.so_videos = True
    res = run(sc.downloader().download_album(10))
    assert not res.ok and res.tracks == []
    assert "sem vídeos disponíveis (--so-videos)" in capsys.readouterr().out


def test_flag_so_videos_parseia_e_aplica(tmp_path):
    from tidal_dl.settings import TidalDLSettings

    from tidal_dl.cli.commands import build_parser

    args = build_parser().parse_args(
        ["dl", "https://tidal.com/browse/album/10", "--so-videos"]
    )
    assert args.so_videos is True
    settings = TidalDLSettings(
        directory=str(tmp_path / "musicas"), video_directory=str(tmp_path / "videos")
    )
    settings.apply_args(args)
    assert settings.so_videos is True
