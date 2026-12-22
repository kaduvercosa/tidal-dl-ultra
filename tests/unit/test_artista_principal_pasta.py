"""Pasta só com o artista principal (desenho aprovado, paridade qobuz).

``{album_artist}``/``{artist}`` do ``folder_format`` mostram só o 1º
artista principal (álbum, faixa avulsa, playlist como álbuns, vídeo do
álbum e ``organize`` retroativo). Tags, créditos, relatório e nome do
arquivo continuam com todos; nome com vírgula fica intacto e
compilação continua ``Various Artists``.
"""

import os
import struct
from types import SimpleNamespace

from tidal_dl.constants import DEFAULT_FOLDER, DEFAULT_TRACK
from tidal_dl.downloader import Downloader
from tidal_dl.library_organizer import organize_directory
from tidal_dl.models import Album, Artist, Track
from tidal_dl.settings import TidalDLSettings
from ultra_core.tags import gravar_tags


def _downloader(tmp_path, **settings):
    st = TidalDLSettings(directory=str(tmp_path), **settings)
    st.validate()
    return Downloader(SimpleNamespace(http=None), st)


def _album(artists, title="Disco"):
    return Album(
        10,
        title,
        artist=artists[0],
        artists=artists,
        release_date="2026-01-01",
        number_of_tracks=10,
        audio_quality="LOSSLESS",
    )


def test_pasta_album_so_primeiro_principal(tmp_path):
    dl = _downloader(tmp_path)
    album = _album(
        [
            Artist(1, "Artista A", "MAIN"),
            Artist(2, "Artista B", "MAIN"),
            Artist(3, "Convidado", "FEATURED"),
        ]
    )
    pasta = dl.album_folder(album)
    assert os.path.basename(pasta).startswith("Artista A - Disco (2026)")
    assert "Artista B" not in pasta
    # Tags/relatório continuam com todos os principais.
    assert album.album_artist == "Artista A, Artista B"
    # Pasta de vídeo do álbum segue a mesma regra.
    assert "Artista A - Disco" in dl.album_video_folder(album)
    assert "Artista B" not in dl.album_video_folder(album)


def test_pasta_nome_com_virgula_e_compilacao_intactos(tmp_path):
    dl = _downloader(tmp_path)
    tyler = _album([Artist(1, "Tyler, The Creator", "MAIN"), Artist(2, "Outro", "MAIN")])
    assert "Tyler, The Creator - Disco" in dl.album_folder(tyler)
    compilacao = _album([Artist(1, "Various Artists", "MAIN")])
    assert "Various Artists - Disco" in dl.album_folder(compilacao)


def test_arquivo_continua_com_todos(tmp_path):
    dl = _downloader(tmp_path, track_format="{album_artist} - {track_title}")
    album = _album([Artist(1, "Artista A", "MAIN"), Artist(2, "Artista B", "MAIN")])
    track = Track(
        1,
        "Faixa",
        artist=Artist(1, "Artista A", "MAIN"),
        artists=[Artist(1, "Artista A", "MAIN"), Artist(2, "Artista B", "MAIN")],
        track_number=1,
    )
    assert dl.track_basename(track, album, multi_disc=False) == "Artista A, Artista B - Faixa"


def _flac_minimo(caminho, tags):
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    gravar_tags(str(caminho), tags)
    return caminho


def _organize(tmp_path, tags, **kwargs):
    raiz = tmp_path / "musica"
    _flac_minimo(raiz / "pasta-velha" / "faixa.flac", tags)
    resultado = organize_directory(
        str(raiz),
        folder_format=DEFAULT_FOLDER,
        track_format=DEFAULT_TRACK,
        journal_base=str(tmp_path / "config"),
        dry_run=True,
        **kwargs,
    )
    assert resultado["errors"] == 0
    return resultado["changes"][0]["destination"]


_TAGS = {
    "TITLE": "Um",
    "ALBUM": "Disco",
    "TRACKNUMBER": "1",
    "TRACKTOTAL": "10",
    "DATE": "2026-01-01",
}


def test_organize_tag_unida_so_primeiro(tmp_path):
    destino = _organize(
        tmp_path,
        {**_TAGS, "ARTIST": "Artista A, Artista B", "ALBUMARTIST": "Artista A, Artista B"},
    )
    assert os.path.join("Album", "Artista A - Disco (2026)") in destino
    assert "Artista B" not in destino


def test_organize_tag_multivalorada_so_primeiro(tmp_path):
    destino = _organize(
        tmp_path,
        {**_TAGS, "ARTIST": ["Artista A", "Artista B"], "ALBUMARTIST": ["Artista A", "Artista B"]},
    )
    assert "Artista A - Disco" in destino
    assert "Artista B" not in destino


def test_organize_nome_com_virgula_protegido(tmp_path):
    destino = _organize(
        tmp_path,
        {
            **_TAGS,
            "ARTIST": "Tyler, The Creator, Outro",
            "ALBUMARTIST": "Tyler, The Creator, Outro",
        },
    )
    assert "Tyler, The Creator - Disco" in destino
    # Nome protegido só pelo config (artists_with_comma): a tag unida
    # gravada por outro programa só divide certo com a proteção.
    destino = _organize(
        tmp_path / "b",
        {
            **_TAGS,
            "ARTIST": ["Fulano, O Tal, Outro"],
            "ALBUMARTIST": ["Fulano, O Tal, Outro"],
        },
        artists_with_comma=("Fulano, O Tal",),
    )
    assert "Fulano, O Tal - Disco" in destino
