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
    # Multivalor: lista original em TXXX, sem mesclar versões num USLT.
    versoes = ["olá\nmundo", "bonjour\nle monde"]
    _restaurar_verbatim(str(path), {"UNSYNCEDLYRICS": versoes})
    quadros = id3.ID3(str(path))
    txxx = [q for q in quadros.getall("TXXX") if str(q.desc).upper() == "UNSYNCEDLYRICS"]
    assert len(txxx) == 1 and [str(v) for v in txxx[0].text] == versoes
    assert not [q for q in quadros.getall("USLT") if q.desc == "UNSYNCEDLYRICS"]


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
    from mutagen.mp4 import MP4, MP4FreeForm

    dl = _downloader(tmp_path, folder_format="{release_type}/{quality}/{album_title}")
    album = _album()
    final = dl.album_folder(album, agregado=agregar_qualidades([QualidadeReal(atmos=True)]))
    assert "DOLBY_ATMOS" in final
    os.makedirs(final)
    faixa = os.path.join(final, "01. Um.m4a")
    with open(faixa, "wb") as fh:
        fh.write(make_m4a())
    # Sem sentinela: identidade pelo TIDALALBUMID gravado na faixa.
    audio = MP4(faixa)
    audio.add_tags()
    audio["----:com.apple.iTunes:TIDALALBUMID"] = [MP4FreeForm(b"10")]
    audio.save()
    achada = dl._pasta_album_existente(album, dl.album_folder(album))
    assert achada == final


def test_busca_qualidade_nao_mistura_homonimo_sem_identidade(tmp_path):
    dl = _downloader(tmp_path, folder_format="{format}/{album_title}", quality=1)
    album = _album()
    homonima = tmp_path / "FLAC" / "Disco"
    homonima.mkdir(parents=True)
    (homonima / "01. Outra.m4a").write_bytes(make_m4a())
    assert dl._pasta_album_existente(album, dl.album_folder(album)) is None


def test_pasta_template_outra_qualidade_recalcula_pai_misto(tmp_path):
    dl = _downloader(tmp_path, folder_format="{quality}/{album_title}")
    album = _album()
    atual = dl.album_folder(
        album,
        agregado=agregar_qualidades([QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100)]),
    )
    assert os.path.join("LOSSLESS", "Disco") in atual
    os.makedirs(atual)
    with open(os.path.join(atual, "01. Um.flac"), "wb") as fh:
        fh.write(b"fLaC")
    misto = agregar_qualidades(
        [
            QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100),
            QualidadeReal(formato="FLAC", bits=24, taxa_hz=96000),
        ]
    )
    final = dl._corrigir_pasta(album, atual, misto, [])
    assert final.endswith(os.path.join("MIXED", "Disco"))
    assert os.path.isfile(os.path.join(final, "01. Um.flac"))


def test_renomear_pai_atualiza_m3u8(tmp_path):
    dl = _downloader(tmp_path, folder_format="{quality}/{album_title}")
    origem = tmp_path / "LOSSLESS" / "Disco"
    origem.mkdir(parents=True)
    (origem / "01. Um.flac").write_bytes(b"fLaC")
    playlists = tmp_path / "Playlists"
    playlists.mkdir()
    m3u8 = playlists / "lista.m3u8"
    m3u8.write_text("#EXTM3U\n../LOSSLESS/Disco/01. Um.flac\n", encoding="utf-8")
    destino = tmp_path / "MIXED" / "Disco"
    assert dl._renomear_pasta(str(origem), str(destino))
    assert "../MIXED/Disco/01. Um.flac" in m3u8.read_text(encoding="utf-8")


def test_mp4_bruto_indice_com_album_id_prova_pasta(tmp_path):
    import asyncio
    import json

    dl = _downloader(tmp_path, folder_format="{quality}/{album_title}")
    album = _album()
    final = dl.album_folder(
        album,
        agregado=agregar_qualidades([QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100)]),
    )
    os.makedirs(final)
    faixa = os.path.join(final, "01. Um.mp4")
    with open(faixa, "wb") as fh:
        fh.write(make_m4a())
    asyncio.run(dl._registrar_faixa_pasta(final, 1, faixa, album.id))
    asyncio.run(dl._descarregar_indice(final))
    with open(os.path.join(final, ".tidal-faixas.json"), encoding="utf-8") as fh:
        indice = json.load(fh)
    assert indice["__album_id__"] == "10"
    assert indice["__modalidade__"] == "album"
    assert dl._pasta_album_existente(album, dl.album_folder(album)) == final


def test_playlist_homonima_mp4_nao_prova_pasta_album(tmp_path):
    import asyncio
    import json

    # Playlist comum "Disco" em LOSSLESS/ (caminho alternativo do
    # álbum): MP4 bruto dela registra só a faixa, nunca a identidade
    # do álbum -- download avulso não cai na pasta da playlist.
    dl = _downloader(tmp_path, folder_format="{quality}/{album_title}")
    album = _album()
    playlist = tmp_path / "LOSSLESS" / "Disco"
    playlist.mkdir(parents=True)
    faixa = playlist / "Ana - Um.mp4"
    faixa.write_bytes(make_m4a())
    asyncio.run(dl._registrar_faixa_pasta(str(playlist), 1, str(faixa), album.id, pasta_album=False))
    asyncio.run(dl._descarregar_indice(str(playlist)))
    indice = json.loads((playlist / ".tidal-faixas.json").read_text(encoding="utf-8"))
    assert indice["1"] == "Ana - Um.mp4"
    assert "__album_id__" not in indice
    assert indice["__modalidade__"] == "playlist"
    assert dl._pasta_album_existente(album, dl.album_folder(album)) != str(playlist)
    # Índice poluído/sem modalidade também não prova álbum.
    (playlist / ".tidal-faixas.json").write_text(
        json.dumps({"1": "Ana - Um.mp4", "__album_id__": "10"}), encoding="utf-8"
    )
    assert not dl._identidade_album_pasta(str(playlist), album)


def test_pasta_legada_colaborativa_nao_migra(tmp_path):
    dl = _downloader(tmp_path)
    album = Album(
        10,
        "Disco",
        artist=Artist(1, "Ana", "MAIN"),
        artists=[Artist(1, "Ana", "MAIN"), Artist(2, "Bia", "MAIN")],
        release_date="2026-01-01",
        number_of_tracks=10,
        audio_quality="LOSSLESS",
    )
    legada = dl.album_folder(
        album,
        agregado=agregar_qualidades([QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100)]),
        artista=album.album_artist,
    )
    assert "Ana, Bia" in legada
    os.makedirs(legada)
    with open(os.path.join(legada, "01. Um.flac"), "wb") as fh:
        fh.write(b"fLaC")
    agregado = agregar_qualidades([QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100)])
    assert dl._corrigir_pasta(album, legada, agregado, []) == legada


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
