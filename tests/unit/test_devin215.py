"""Devin #215: letras alternativas, word-sync, pasta Atmos e ©cmt."""

import os
import struct
from types import SimpleNamespace

import pytest
from fakes import make_m4a
from tidal_dl.downloader import Downloader
from tidal_dl.models import Album, Artist
from tidal_dl.settings import TidalDLSettings
from ultra_core.tags import ler_tags

from tidal_dl.tags import qualidade as qualidade_mod
from tidal_dl.tags.metadata import gravar_tags_com_ordenacao, tag_flac, vocabulario_tidal
from tidal_dl.tags.qualidade import QualidadeReal, agregar_qualidades, qualidade_de_arquivo
from tidal_dl.tags.retro_journal import _restaurar_verbatim

pytestmark = pytest.mark.unit

ORIGINAL = "[00:01.000]hello\n[00:02.000]world"
TRADUCAO_PLANA = "olá\nmundo"


def _flac_minimo(caminho):
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    return str(caminho)


def _semear_cru_flac(path, tags):
    from mutagen.flac import FLAC

    audio = FLAC(path)
    for chave, valor in tags.items():
        audio[chave] = [valor]
    audio.save()


def test_gravar_principal_nao_apaga_traducao_plana_nao_coberta(tmp_path):
    # FLAC com tradução humana plana embutida: gravar o original
    # sincronizado (tags/download) não apaga a única cópia da tradução
    # (a principal nova não cobre o conteúdo dela). Plano coberto pela
    # principal sai, como sempre.
    for nome, plano, fica in (
        ("a.flac", TRADUCAO_PLANA, True),
        ("b.flac", "hello\nworld", False),
    ):
        path = _flac_minimo(tmp_path / nome)
        _semear_cru_flac(
            path,
            {
                "TITLE": "Faixa",
                "ARTIST": "Artista",
                "ALBUM": "Álbum",
                "GENRE": "Rock",
                "UNSYNCEDLYRICS": plano,
            },
        )
        gravar_tags_com_ordenacao(
            path,
            {"TITLE": "Faixa", "LYRICS": ORIGINAL},
            vocabulario=vocabulario_tidal(),
        )
        lidas = ler_tags(path, vocabulario_tidal())
        assert lidas["LYRICS"] == [ORIGINAL]
        assert (lidas.get("UNSYNCEDLYRICS") == [plano]) is fica


def test_undo_mp3_restaura_unsynced_como_uslt(tmp_path):
    import mutagen.id3 as id3

    path = tmp_path / "a.mp3"
    path.write_bytes(b"\xff\xfb" + bytes(200))
    tags = id3.ID3()
    tags.add(id3.TIT2(encoding=3, text=["Faixa"]))
    tags.save(str(path))
    _restaurar_verbatim(
        str(path),
        {"TITLE": ["Faixa"], "LYRICS": [ORIGINAL], "UNSYNCEDLYRICS": [TRADUCAO_PLANA]},
    )
    quadros = id3.ID3(str(path))
    uslt = {(q.desc, str(q.text)) for q in quadros.getall("USLT")}
    assert ("", ORIGINAL) in uslt
    assert ("UNSYNCEDLYRICS", TRADUCAO_PLANA) in uslt
    assert not [q for q in quadros.getall("TXXX") if str(q.desc).upper() == "UNSYNCEDLYRICS"]


def test_download_word_sync_explicito_preserva_palavra_embutida(tmp_path):
    palavra = "[00:01.00]<00:01.00>he<00:01.30>llo\n[00:02.00]world"
    for ligado in (True, False):
        path = _flac_minimo(tmp_path / f"{ligado}.flac")
        tag_flac(
            path,
            {"TITLE": "Faixa", "ARTIST": "Artista", "LYRICS": palavra},
            settings=TidalDLSettings(lyrics_word_sync=ligado),
        )
        lida = ler_tags(path, vocabulario_tidal())["LYRICS"][0]
        assert ("<00:01.30>" in lida) is ligado


def _downloader(tmp_path, **settings):
    st = TidalDLSettings(directory=str(tmp_path), **settings)
    st.validate()
    return Downloader(SimpleNamespace(http=None), st)


def _album():
    return Album(
        10,
        "Disco",
        artist=Artist(1, "Artista", "MAIN"),
        artists=[Artist(1, "Artista", "MAIN")],
        release_date="2026-01-01",
        number_of_tracks=10,
        audio_quality="DOLBY_ATMOS",
    )


def test_pasta_atmos_format_no_destino_final(tmp_path):
    dl = _downloader(tmp_path, folder_format="{format}/{album_title}")
    pasta = dl.album_folder(_album(), agregado=agregar_qualidades([QualidadeReal(atmos=True)]))
    assert pasta.endswith(os.path.join("ATMOS", "Disco"))


def test_segunda_faixa_avulsa_acha_pasta_atmos_sob_quality(tmp_path):
    dl = _downloader(tmp_path, folder_format="{release_type}/{quality}/{album_title}")
    album = _album()
    final = dl.album_folder(album, agregado=agregar_qualidades([QualidadeReal(atmos=True)]))
    assert "DOLBY_ATMOS" in final
    os.makedirs(final)
    with open(os.path.join(final, "01. Um.m4a"), "wb") as fh:
        fh.write(make_m4a())
    achada = dl._pasta_album_existente(album, dl.album_folder(album))
    assert achada == final


def test_m4a_atmos_reutilizado_le_cmt_real(tmp_path, monkeypatch):
    from mutagen.mp4 import MP4

    path = tmp_path / "a.m4a"
    path.write_bytes(make_m4a())
    audio = MP4(str(path))
    audio.add_tags()
    audio["©cmt"] = ["Fonte: Tidal\nQualidade: Dolby Atmos"]
    audio.save()
    monkeypatch.setattr(
        qualidade_mod,
        "sondar_qualidade",
        lambda caminho: QualidadeReal(formato="EAC3", bitrate_kbps=768),
    )
    assert qualidade_de_arquivo(str(path)).atmos
