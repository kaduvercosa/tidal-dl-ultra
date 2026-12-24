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
    # Nem a raiz de áudio é criada: o destino é só a pasta de vídeos.
    assert not os.path.exists(sc.dir)
    assert res.folder.startswith(sc.settings.video_directory)
    # save_cover_file ligado: cover.jpg solto vai p/ a pasta de vídeos.
    assert os.path.isfile(os.path.join(res.folder, "cover.jpg"))


def test_album_so_videos_nao_calcula_pasta_de_audio(tmp_path):
    """Caminho de áudio inválido/longo não bloqueia os clipes."""
    sc = _album_com_videos(Scenario(tmp_path, tracks=2), videos=1)
    sc.settings.so_videos = True
    dl = sc.downloader()

    def pasta_audio_proibida(*_args, **_kwargs):
        raise AssertionError("album_folder não pode ser chamado no --so-videos")

    dl.album_folder = pasta_audio_proibida
    res = run(dl.download_album(10))
    assert res.ok and len(res.tracks) == 1 and res.tracks[0].success


def test_album_so_videos_sem_videos_avisa(tmp_path, capsys):
    sc = _album_com_videos(Scenario(tmp_path, tracks=2), videos=0)
    sc.settings.so_videos = True
    res = run(sc.downloader().download_album(10))
    assert not res.ok and res.tracks == []
    assert "sem vídeos disponíveis (--so-videos)" in capsys.readouterr().out


def test_album_so_videos_nao_toca_pasta_nem_sentinela_de_audio(tmp_path):
    """Álbum parcial + ``--so-videos``: pendências de áudio sobrevivem.

    Regressão devin-ai PR #116: o modo só vídeos renomeava a pasta de
    áudio e regravava a sentinela vazia, apagando o rastro do `retry`.
    """
    from tidal_dl import retry_missing, sentinel

    sc = _album_com_videos(Scenario(tmp_path, tracks=3, retries=1), videos=1)
    sc.forbidden = {(2, q) for q in ("HI_RES_LOSSLESS", "HI_RES", "LOSSLESS", "HIGH", "LOW")}
    parcial = run(sc.downloader().download_album(10))
    assert not parcial.ok and parcial.failed == 1
    pasta_audio = parcial.folder
    sentinela_antes = sentinel.read_sentinel(pasta_audio)
    assert [t["success"] for t in sentinela_antes["tracks"]] == [True, False, True]
    arquivos_antes = sorted(os.listdir(pasta_audio))

    sc.settings.so_videos = True
    res = run(sc.downloader().download_album(10))

    assert res.ok and len(res.tracks) == 1 and res.tracks[0].item_kind == "vídeo"
    # Pasta de áudio intacta: mesmo nome, mesmos arquivos, mesma sentinela.
    assert os.path.isdir(pasta_audio)
    assert sorted(os.listdir(pasta_audio)) == arquivos_antes
    assert sentinel.read_sentinel(pasta_audio) == sentinela_antes
    pendente = retry_missing.read_pending(pasta_audio)
    assert pendente is not None
    assert [(t.id, t.situacao) for t in pendente.tracks] == [("2", "falha")]
    # O destino do modo só vídeos é a pasta de vídeos, não a de áudio.
    assert res.folder != pasta_audio
    assert res.folder.startswith(sc.settings.video_directory)


def test_sync_favorites_nao_expoe_so_videos():
    """``sync-favorites --so-videos`` marcaria o álbum completo sem músicas."""
    from tidal_dl.cli.commands import build_parser

    with pytest.raises(SystemExit):
        build_parser().parse_args(["sync-favorites", "--download-missing", "--so-videos"])
    # Nos comandos de download a flag continua existindo.
    args = build_parser().parse_args(["dl", "https://tidal.com/browse/album/10", "--so-videos"])
    assert args.so_videos is True


@pytest.mark.parametrize("tipo_audio", [0x11, 0x81, 0x06, 0x03])
def test_remux_ts_audio_nao_suportado_falha_sem_mp4_mudo(tmp_path, tipo_audio):
    """AAC-LATM (0x11) e afins: falhar p/ o fallback, nunca MP4 mudo."""
    dados = bytearray(make_ts())
    pos = dados.find(b"\x0f\xe1\x01")
    assert pos > 0
    dados[pos] = tipo_audio
    src = tmp_path / "video.ts"
    dst = tmp_path / "video.mp4"
    src.write_bytes(bytes(dados))
    with pytest.raises(DownloadError):
        remux_ts_mp4(str(src), str(dst))
    assert not dst.exists()


def test_playlist_so_videos_clipe_repetido_um_job_so(tmp_path):
    """Clipe repetido na playlist: um download, resultado reaproveitado."""
    import fakes

    sc = _album_com_videos(Scenario(tmp_path, tracks=1), videos=1)
    original = sc.backend.handler
    pedidos_video = []

    def handler(method, url, params, data, headers):
        if "/videos/" in url and "playbackinfopostpaywall" in url:
            pedidos_video.append(url)
        if "/playlists/" in url and url.endswith("/items"):
            clipe = {
                "type": "video",
                "item": {
                    "id": 901,
                    "title": "Clipe1",
                    "artist": {"id": 1, "name": "Art"},
                    "artists": [{"id": 1, "name": "Art", "type": "MAIN"}],
                    "releaseDate": "2020-01-02",
                    "duration": 180,
                },
            }
            return fakes.jresp(
                {
                    "items": [
                        {"type": "track", "item": sc.track_json(1)},
                        clipe,
                        dict(clipe),
                    ],
                    "totalNumberOfItems": 3,
                }
            )
        return original(method, url, params, data, headers)

    sc.backend.handler = handler
    sc.settings.so_videos = True
    res = run(sc.downloader().download_playlist("pl-1"))

    assert res.ok and len(res.tracks) == 2
    assert len(pedidos_video) == 1
    assert res.tracks[0].path == res.tracks[1].path
    assert os.path.isfile(res.tracks[0].path)
    assert not res.tracks[0].skipped and res.tracks[1].skipped
    assert [t.item_index for t in res.tracks] == [1, 2]


def test_flag_so_videos_parseia_e_aplica(tmp_path):
    from tidal_dl.settings import TidalDLSettings

    from tidal_dl.cli.commands import build_parser

    args = build_parser().parse_args(["dl", "https://tidal.com/browse/album/10", "--so-videos"])
    assert args.so_videos is True
    settings = TidalDLSettings(directory=str(tmp_path / "musicas"), video_directory=str(tmp_path / "videos"))
    settings.apply_args(args)
    assert settings.so_videos is True


def test_pastas_destino_album_misto_e_video_direto(tmp_path):
    """Destino efetivo do ``--abrir-pasta`` (devin-ai #158).

    Álbum misto: pasta de músicas + pasta dos vídeos prontos. Vídeo
    direto: a raiz de vídeo (``folder``), mesmo sem ``--so-videos``.
    Vídeo que falhou não cria destino.
    """
    from tidal_dl.downloads.downloader import AlbumResult, TrackResult

    musicas = tmp_path / "downloads" / "Art - Disco"
    videos = tmp_path / "videos" / "Albums" / "Art - Disco"
    misto = AlbumResult(10, "Disco", "Art", folder=str(musicas))
    misto.tracks = [
        TrackResult(1, "Um", success=True, path=str(musicas / "01.flac")),
        TrackResult(
            901, "Clipe", success=True, path=str(videos / "clipe.mp4"),
            item_kind="vídeo",
        ),
        TrackResult(
            902, "Outro", success=False, path=str(videos / "outro.mp4"),
            item_kind="vídeo",
        ),
    ]
    assert misto.pastas_destino == [str(musicas), str(videos)]

    direto = AlbumResult(901, "Clipe", "Art", folder=str(tmp_path / "videos"))
    direto.tracks = [
        TrackResult(
            901, "Clipe", success=True,
            path=str(tmp_path / "videos" / "clipe.mp4"), item_kind="vídeo",
        )
    ]
    assert direto.pastas_destino == [str(tmp_path / "videos")]


def test_pastas_destino_playlist_as_albums(tmp_path):
    """``--playlist-as-albums``: abre playlist E pastas dos álbuns.

    O áudio mora nas pastas dos álbuns (com subpasta de disco), fora
    da pasta da playlist (m3u8/report): abrir só a playlist escondia
    onde as faixas ficaram (devin-ai #158). Faixa que falhou fora
    dela não cria destino.
    """
    from tidal_dl.downloads.downloader import AlbumResult, TrackResult

    playlist = tmp_path / "downloads" / "Minha Lista"
    album = tmp_path / "downloads" / "Art - Disco"
    outro = tmp_path / "downloads" / "Outra - Álbum"
    resultado = AlbumResult("pl-1", "Minha Lista", "Eu", folder=str(playlist))
    resultado.pastas_extras = [str(album)]
    resultado.tracks = [
        TrackResult(
            1, "Um", success=True, path=str(album / "CD 1" / "01.flac")
        ),
        TrackResult(2, "Dois", success=True, path=str(album / "CD 2" / "01.flac")),
        TrackResult(
            3, "Três", success=False, path=str(outro / "01.flac")
        ),
    ]
    assert resultado.pastas_destino == [str(playlist), str(album)]


def test_playlist_as_albums_emite_concluido_com_pastas_dos_albuns(tmp_path):
    """Integração: concluído da playlist leva playlist + álbum final."""
    from tidal_dl import events

    sc = Scenario(tmp_path, tracks=2, playlist_as_albums=True)
    concluidos = []
    events.assinar(
        lambda ev: concluidos.append(ev)
        if ev.get("evento") == "lancamento_concluido"
        else None
    )
    try:
        res = asyncio.run(sc.downloader().download_playlist("pl-1"))
    finally:
        events.reiniciar()
    assert res.ok
    albuns = {
        os.path.dirname(t.path) for t in res.tracks if t.success and t.path
    }
    assert albuns and res.folder not in albuns
    assert res.pastas_destino[0] == res.folder
    assert set(res.pastas_destino[1:]) == albuns
    assert concluidos[-1]["pastas"] == res.pastas_destino


def test_playlist_so_videos_emite_concluido_com_pastas(tmp_path):
    """Playlist só-vídeos anuncia iniciado/concluído com o destino."""
    import fakes

    from tidal_dl import events

    sc = _album_com_videos(Scenario(tmp_path, tracks=1), videos=1)
    original = sc.backend.handler

    def handler(method, url, params, data, headers):
        if "/playlists/" in url and url.endswith("/items"):
            return fakes.jresp(
                {
                    "items": [
                        {
                            "type": "video",
                            "item": {
                                "id": 901,
                                "title": "Clipe1",
                                "artist": {"id": 1, "name": "Art"},
                                "artists": [
                                    {"id": 1, "name": "Art", "type": "MAIN"}
                                ],
                                "releaseDate": "2020-01-02",
                                "duration": 180,
                            },
                        }
                    ],
                    "totalNumberOfItems": 1,
                }
            )
        return original(method, url, params, data, headers)

    sc.backend.handler = handler
    sc.settings.so_videos = True
    vistos = []
    events.assinar(vistos.append)
    try:
        res = run(sc.downloader().download_playlist("pl-1"))
    finally:
        events.desassinar(vistos.append)
    assert res.ok
    concluidos = [e for e in vistos if e["evento"] == "lancamento_concluido"]
    assert len(concluidos) == 1
    assert concluidos[0]["tipo"] == "playlist"
    assert concluidos[0]["pastas"] == [res.folder]
    assert res.folder.startswith(sc.settings.video_directory)
