"""Destino do vídeo direto: álbum conhecido ou pasta do artista.

Decisão do Eduardo (2026-12-24): vídeo direto não fica largado na
raiz de vídeos; vai p/ a mesma pasta do álbum quando conhecido,
senão p/ a pasta do artista principal. Vale direto/fila/retry/
delegado (todos caem em ``download_video``) e o organize retroativo
move os antigos soltos conhecidos.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from fakes import b64, jresp, make_ts
from mutagen.mp4 import MP4
from test_video import make
from tidal_dl.models import Album, Artist, Video

from tidal_dl.biblioteca.library_organizer import cmd_organize, organize_directory, undo_run
from tidal_dl.downloads.ts_mp4 import remux_ts_mp4
from tidal_dl.tags.metadata import tag_video_file

pytestmark = pytest.mark.unit


def run(c):
    return asyncio.run(c)


def _handler(video_payload, album_payload=None, album_status=200):
    def handler(method, url, params, data, headers):
        if "playbackinfopostpaywall" in url:
            return jresp(
                {
                    "assetPresentation": "FULL",
                    "manifestMimeType": "application/vnd.tidal.emu",
                    "manifest": b64('{"urls": ["https://cdn/media.m3u8"]}'),
                }
            )
        if "albums/" in url:
            return jresp(album_payload or {}, album_status)
        if "videos/99" in url:
            return jresp(video_payload)
        return jresp({}, 404)

    return handler


VIDEO_BASE = {
    "id": 99,
    "title": "Music Video",
    "artist": {"name": "Artist"},
    "artists": [
        {"name": "Artist", "type": "MAIN"},
        {"name": "Guest", "type": "FEATURED"},
    ],
    "releaseDate": "2023-05-01",
}


def test_video_from_dict_album_aninhado_e_plano():
    aninhado = Video.from_dict(
        {
            **VIDEO_BASE,
            "album": {
                "id": 55,
                "title": "Disco",
                "artist": {"name": "Artist"},
                "artists": [{"name": "Artist", "type": "MAIN"}],
                "releaseDate": "2022-01-01",
            },
        }
    )
    assert aninhado.album_id == 55
    assert aninhado.album_conhecido().full_title == "Disco"
    assert aninhado.artista_principal_pasta == "Artist"

    plano = Video.from_dict({**VIDEO_BASE, "albumId": 56})
    assert plano.album_id == 56
    assert plano.album_conhecido() is None  # só ID: buscar, não inventar

    sem_album = Video.from_dict(VIDEO_BASE)
    assert sem_album.album_id == 0 and sem_album.album_conhecido() is None


def test_video_direto_sem_album_vai_para_pasta_do_artista(tmp_path, capsys):
    dl, _ = make(tmp_path, handler=_handler(VIDEO_BASE))
    res = run(dl.download_video(99))
    esperado = tmp_path / "Videos" / "Artists" / "Artist"
    assert res.ok
    assert os.path.dirname(res.tracks[0].path) == str(esperado)
    assert res.folder == str(esperado)
    assert not list((tmp_path / "Videos").glob("*.mp4"))  # nada solto na raiz
    out = capsys.readouterr().out
    assert "DESTINO" in out and "Artists" in out


def test_video_direto_com_album_id_vai_para_pasta_do_album(tmp_path, capsys):
    album = {
        "id": 55,
        "title": "Disco",
        "artist": {"name": "Artist"},
        "artists": [
            {"name": "Artist", "type": "MAIN"},
            {"name": "Guest", "type": "MAIN"},
        ],
        "releaseDate": "2022-03-04",
        "copyright": "Selo",
    }
    dl, _ = make(tmp_path, handler=_handler({**VIDEO_BASE, "albumId": 55}, album))
    res = run(dl.download_video(99))
    esperado = tmp_path / "Videos" / "Albums" / "Artist - Disco (2022)"
    assert res.ok
    assert os.path.dirname(res.tracks[0].path) == str(esperado)
    assert res.folder == str(esperado)
    tags = MP4(res.tracks[0].path).tags
    assert tags["\xa9alb"] == ["Disco"]
    assert tags["aART"] == ["Artist, Guest"]
    out = capsys.readouterr().out
    assert "ÁLBUM" in out and "Disco" in out


def test_video_direto_album_aninhado_sem_busca_extra(tmp_path):
    payload = {
        **VIDEO_BASE,
        "album": {
            "id": 55,
            "title": "Disco",
            "artist": {"name": "Artist"},
            "artists": [{"name": "Artist", "type": "MAIN"}],
            "releaseDate": "2022-03-04",
        },
    }
    # albums/ responderia 404: título aninhado basta, sem get_album.
    dl, _ = make(tmp_path, handler=_handler(payload, {}, 404))
    res = run(dl.download_video(99))
    esperado = tmp_path / "Videos" / "Albums" / "Artist - Disco (2022)"
    assert res.ok and os.path.dirname(res.tracks[0].path) == str(esperado)


def test_video_direto_falha_ao_confirmar_album_degrada_para_artista(tmp_path, capsys):
    dl, _ = make(
        tmp_path,
        handler=_handler({**VIDEO_BASE, "albumId": 55}, {"userMessage": "sumiu"}, 404),
    )
    res = run(dl.download_video(99))
    esperado = tmp_path / "Videos" / "Artists" / "Artist"
    assert res.ok and os.path.dirname(res.tracks[0].path) == str(esperado)
    assert "Não consegui confirmar o álbum" in capsys.readouterr().out


def test_video_direto_ja_baixado_solto_aponta_pasta_efetiva(tmp_path):
    dl, _ = make(tmp_path, handler=_handler(VIDEO_BASE))
    res1 = run(dl.download_video(99))
    solto = tmp_path / "Videos" / os.path.basename(res1.tracks[0].path)
    os.replace(res1.tracks[0].path, solto)
    from tidal_dl import db

    db.mark_downloaded(str(tmp_path / "t.db"), 99, "video", quality=0, saved_path=str(solto))
    dl2, _ = make(tmp_path, handler=_handler(VIDEO_BASE))
    dl2.db_path = dl.db_path
    res2 = run(dl2.download_video(99))
    assert res2.skipped and res2.tracks[0].path == str(solto)
    assert res2.folder == str(tmp_path / "Videos")


# --- organize retroativo -----------------------------------------------------
def _video_tagged(path, *, album=None, video_id=99, artist="Artist, Guest"):
    path.parent.mkdir(parents=True, exist_ok=True)
    ts = path.with_suffix(".ts")
    ts.write_bytes(make_ts())
    remux_ts_mp4(str(ts), str(path))
    ts.unlink()
    video = Video(
        video_id,
        "Music Video",
        artist=Artist(name="Artist"),
        artists=[Artist(name="Artist", type="MAIN"), Artist(name="Guest", type="FEATURED")],
        release_date="2023-05-01",
    )
    # Tag de artista unida, como o download grava.
    video.artist = Artist(name=artist)
    video.artists = []
    tag_video_file(str(path), video, album=album)
    return path


def _organize(root, tmp_path, **kw):
    return organize_directory(
        str(root),
        folder_format="{album_artist} - {album_title} ({year})",
        track_format="{track_title}",
        journal_base=str(tmp_path / "config"),
        **kw,
    )


def test_organize_move_video_solto_sem_album_para_artista(tmp_path):
    root = tmp_path / "Videos"
    solto = _video_tagged(root / "Artist - Music Video (2023) [TIDAL ID 99].mp4")
    (root / (solto.name + ".json")).write_text("{}", encoding="utf-8")
    resultado = _organize(root, tmp_path)
    destino = root / "Artists" / "Artist" / solto.name
    assert resultado["videos"] == 1 and resultado["errors"] == 0
    assert destino.is_file() and not solto.exists()
    assert (root / "Artists" / "Artist" / (solto.name + ".json")).is_file()
    # Undo devolve o solto.
    assert undo_run(str(tmp_path / "config"), resultado["run_id"])["restored"] == 2
    assert solto.is_file()


def test_organize_move_video_solto_com_album_para_albums(tmp_path):
    root = tmp_path / "Videos"
    album = Album(
        id=55,
        title="Disco",
        artist=Artist(name="Artist"),
        artists=[Artist(name="Artist", type="MAIN"), Artist(name="Guest", type="MAIN")],
        release_date="2022-03-04",
    )
    solto = _video_tagged(root / "Artist - Music Video (2023) [TIDAL ID 99].mp4", album=album)
    resultado = _organize(root, tmp_path, dry_run=True)
    assert resultado["videos"] == 1 and solto.exists()  # simulação não move
    resultado = _organize(root, tmp_path)
    destino = root / "Albums" / "Artist - Disco (2022)" / solto.name
    assert resultado["videos"] == 1 and destino.is_file() and not solto.exists()


def test_organize_nao_move_desconhecido_canvas_nem_playlist(tmp_path):
    root = tmp_path / "Videos"
    conhecido = _video_tagged(root / "Artist - Music Video (2023) [TIDAL ID 99].mp4")
    desconhecido = root / "qualquer.mp4"
    desconhecido.write_bytes(conhecido.read_bytes())
    # Tira a identidade Tidal do desconhecido.
    tags = MP4(str(desconhecido)).tags
    del tags["----:com.apple.iTunes:TIDALVIDEOID"]
    tags.save(str(desconhecido))
    canvas = root / "canvas.mp4"
    canvas.write_bytes(conhecido.read_bytes())
    playlist = _video_tagged(
        root / "Playlists" / "Minha" / "Artist - Music Video (2023) [TIDAL ID 100].mp4",
        video_id=100,
    )
    resultado = _organize(root, tmp_path)
    assert resultado["videos"] == 1
    assert desconhecido.exists() and canvas.exists() and playlist.exists()


def test_organize_conflito_de_video_nao_sobrescreve(tmp_path):
    root = tmp_path / "Videos"
    solto = _video_tagged(root / "Artist - Music Video (2023) [TIDAL ID 99].mp4")
    destino = root / "Artists" / "Artist" / solto.name
    destino.parent.mkdir(parents=True)
    destino.write_bytes(b"ocupado")
    resultado = _organize(root, tmp_path)
    assert resultado["videos"] == 0 and resultado["errors"] == 1
    assert solto.exists() and destino.read_bytes() == b"ocupado"


def test_cmd_organize_padrao_arruma_raiz_de_videos(tmp_path):
    audio = tmp_path / "Musicas"
    audio.mkdir()
    videos = tmp_path / "Videos"
    solto = _video_tagged(videos / "Artist - Music Video (2023) [TIDAL ID 99].mp4")
    args = SimpleNamespace(
        DIR=None,
        dry_run=False,
        no_undo=False,
        include_playlists=False,
        show_files=False,
        undo=None,
        undo_list=False,
    )
    codigo = run(
        cmd_organize(
            args,
            directory=str(audio),
            journal_base=str(tmp_path / "config"),
            folder_format="{album_artist} - {album_title} ({year})",
            track_format="{track_title}",
            video_directory=str(videos),
        )
    )
    assert codigo == 0
    assert (videos / "Artists" / "Artist" / solto.name).is_file()
    assert not solto.exists()


def test_organize_atualiza_banco_e_undo_restaura(tmp_path):
    from tidal_dl import db

    root = tmp_path / "Videos"
    solto = _video_tagged(root / "Artist - Music Video (2023) [TIDAL ID 99].mp4")
    db_path = str(tmp_path / "t.db")
    db.mark_downloaded(db_path, 99, "video", quality=0, saved_path=str(solto))
    resultado = _organize(root, tmp_path, db_path=db_path)
    destino = root / "Artists" / "Artist" / solto.name
    assert destino.is_file()
    assert db.is_downloaded(db_path, 99, "video") == str(destino)
    undo_run(str(tmp_path / "config"), resultado["run_id"])
    assert solto.is_file()
    assert db.is_downloaded(db_path, 99, "video") == str(solto)


def test_cmd_organize_so_videos_sem_pasta_de_musicas(tmp_path):
    videos = tmp_path / "Videos"
    solto = _video_tagged(videos / "Artist - Music Video (2023) [TIDAL ID 99].mp4")
    args = SimpleNamespace(
        DIR=None,
        dry_run=False,
        no_undo=False,
        include_playlists=False,
        show_files=False,
        undo=None,
        undo_list=False,
    )
    codigo = run(
        cmd_organize(
            args,
            directory=str(tmp_path / "Musicas"),  # ainda não existe
            journal_base=str(tmp_path / "config"),
            folder_format="{album_artist} - {album_title} ({year})",
            track_format="{track_title}",
            video_directory=str(videos),
        )
    )
    assert codigo == 0
    assert (videos / "Artists" / "Artist" / solto.name).is_file()


def test_organize_nao_reclassifica_video_ja_em_artists(tmp_path):
    root = tmp_path / "Videos"
    # Tag unida com convidado primeiro; pasta certa é a do principal.
    certo = _video_tagged(
        root / "Artists" / "Artist" / "Artist - Music Video (2023) [TIDAL ID 99].mp4",
        artist="Guest, Artist",
    )
    resultado = _organize(root, tmp_path)
    assert resultado["videos"] == 0 and resultado["errors"] == 0
    assert certo.is_file()
    assert not (root / "Artists" / "Guest").exists()


@pytest.mark.skipif(os.name == "nt", reason="symlink sem privilégio no Windows")
def test_organize_nao_quebra_link_para_video(tmp_path):
    root = tmp_path / "Videos"
    solto = _video_tagged(root / "Artist - Music Video (2023) [TIDAL ID 99].mp4")
    link = root / "Favorito.mp4"
    link.symlink_to(solto.name)
    resultado = _organize(root, tmp_path)
    assert resultado["videos"] == 0 and resultado["errors"] >= 1
    assert any("link simbólico" in e["reason"] for e in resultado["error_details"])
    assert solto.is_file() and link.resolve() == solto.resolve()


def test_video_direto_reaproveita_arquivo_no_destino_sem_sobrescrever(tmp_path):
    dl, _ = make(tmp_path, handler=_handler(VIDEO_BASE))
    res1 = run(dl.download_video(99))
    destino = res1.tracks[0].path
    conteudo = Path(destino).read_bytes()
    # Banco passa a apontar p/ caminho antigo inexistente (organize
    # antigo): o arquivo no destino não pode ser sobrescrito.
    from tidal_dl import db

    db.mark_downloaded(
        str(tmp_path / "t.db"),
        99,
        "video",
        quality=0,
        saved_path=str(tmp_path / "Videos" / os.path.basename(destino)),
    )
    dl2, _ = make(tmp_path, handler=_handler(VIDEO_BASE))
    dl2.db_path = dl.db_path
    res2 = run(dl2.download_video(99))
    assert res2.skipped and res2.tracks[0].path == destino
    assert Path(destino).read_bytes() == conteudo
    assert db.is_downloaded(str(tmp_path / "t.db"), 99, "video") == destino


def test_undo_antigo_nao_invalida_registro_reorganizado(tmp_path):
    from tidal_dl import db

    root = tmp_path / "Videos"
    solto = _video_tagged(root / "Artist - Music Video (2023) [TIDAL ID 99].mp4")
    db_path = str(tmp_path / "t.db")
    db.mark_downloaded(db_path, 99, "video", quality=0, saved_path=str(solto))
    primeira = _organize(root, tmp_path, db_path=db_path)
    destino = root / "Artists" / "Artist" / solto.name
    undo_run(str(tmp_path / "config"), primeira["run_id"])
    assert solto.is_file()
    _organize(root, tmp_path, db_path=db_path)
    assert destino.is_file()
    # Repetir o undo da primeira execução não move nada nem invalida.
    undo_run(str(tmp_path / "config"), primeira["run_id"])
    assert destino.is_file()
    assert db.is_downloaded(db_path, 99, "video") == str(destino)


def test_organize_interrompido_no_banco_reverte_arquivos_e_registro(tmp_path, monkeypatch):
    from tidal_dl import db
    from tidal_dl.biblioteca import db as db_mod

    root = tmp_path / "Videos"
    um = _video_tagged(root / "Artist - Music Video (2023) [TIDAL ID 99].mp4", video_id=99)
    dois = _video_tagged(root / "Artist - Outro (2023) [TIDAL ID 100].mp4", video_id=100)
    db_path = str(tmp_path / "t.db")
    db.mark_downloaded(db_path, 99, "video", quality=0, saved_path=str(um))
    db.mark_downloaded(db_path, 100, "video", quality=0, saved_path=str(dois))
    original = db_mod.atualizar_caminho
    chamadas = {"n": 0}

    def interrompe(*args):
        chamadas["n"] += 1
        if chamadas["n"] == 2:
            raise KeyboardInterrupt
        return original(*args)

    monkeypatch.setattr(db_mod, "atualizar_caminho", interrompe)
    with pytest.raises(KeyboardInterrupt):
        _organize(root, tmp_path, db_path=db_path)
    assert um.is_file() and dois.is_file()
    assert db.is_downloaded(db_path, 99, "video") == str(um)
    assert db.is_downloaded(db_path, 100, "video") == str(dois)
