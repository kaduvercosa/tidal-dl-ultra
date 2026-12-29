"""Contrato do lote 1 de unificação qobuz×tidal (parte Tidal).

Álbum fictício montado como no download gera as chaves/formato esperados
(COMMENT técnico no formato do qobuz, vocabulário Tidal, link tags
derivadas pelo núcleo) e retaguear preserva o vocabulário do outro
serviço (``QOBUZTRACKID``), igual ao qobuz-dl-ultra.
"""

import asyncio
import struct
from types import SimpleNamespace

import pytest
from tidal_dl.commands import build_parser
from tidal_dl.downloader import Downloader
from tidal_dl.models import Album, Artist, Stream, Track
from tidal_dl.settings import TidalDLSettings
from ultra_core.tags import gravar_tags, ler_tags

from tidal_dl import cli
from tidal_dl import metadata as md


def _album(**kw):
    d = {
        "id": 888,
        "title": "Álbum Fictício",
        "artist": {"id": 77, "name": "Artista"},
        "artists": [{"id": 77, "name": "Artista", "type": "MAIN"}],
        "releaseDate": "2020-05-01",
        "numberOfTracks": 10,
        "numberOfVolumes": 2,
        "upc": "1234567890123",
        "label": "Selo X",
        "copyright": "(P) 2020 Selo X",
        "audioQuality": "HI_RES_LOSSLESS",
        "type": "ALBUM",
        # Campo de teste: agora é capturado quando a API ou Apple devolve.
        "genre": "Rock",
    }
    d.update(kw)
    return Album.from_dict(d)


def _track(**kw):
    d = {
        "id": 999,
        "title": "Faixa",
        "artist": {"id": 77, "name": "Artista"},
        "artists": [{"id": 77, "name": "Artista", "type": "MAIN"}],
        "trackNumber": 3,
        "volumeNumber": 2,
        "duration": 225,
        "explicit": True,
        "isrc": "US1234567890",
        "replayGain": -6.123456,
        "peak": 0.987654,
        "bpm": 120,
        "audioQuality": "HI_RES_LOSSLESS",
    }
    d.update(kw)
    return Track.from_dict(d)


def _stream(**kw):
    base = dict(
        track_id=999,
        quality="HI_RES_LOSSLESS",
        codec="flac",
        urls=["u"],
        bit_depth=24,
        sample_rate=96000,
        album_replay_gain=-7.0,
        album_peak=0.99,
    )
    base.update(kw)
    return Stream(**base)


def _tags(**kw):
    return md.build_tags(
        _track(),
        _album(),
        _stream(),
        total_tracks=10,
        total_discs=2,
        lyrics="la",
        lyrics_synced="[00:01.00] la",
        lyrics_source="Tidal",
        cover=b"\xff\xd8\xff" + b"x" * 200_000,
        cover_size=1280,
        **kw,
    )


def test_contrato_chaves_e_formato_do_album_ficticio():
    tags = _tags()
    assert set(tags) == {
        "TITLE",
        "TITLESORT",
        "ARTIST",
        "ARTISTSORT",
        "ALBUMARTIST",
        "ALBUMARTISTSORT",
        "ALBUM",
        "ALBUMSORT",
        "TRACKNUMBER",
        "TRACKTOTAL",
        "DISCNUMBER",
        "DISCTOTAL",
        "DATE",
        "ISRC",
        "BARCODE",
        "GENRE",
        "COPYRIGHT",
        "LABEL",
        "BPM",
        "LYRICS",
        "UNSYNCEDLYRICS",
        "LYRICS_SOURCE",
        "LYRICS_LANG",
        "LYRICS_BILINGUAL",
        "REPLAYGAIN_TRACK_GAIN",
        "REPLAYGAIN_TRACK_PEAK",
        "REPLAYGAIN_ALBUM_GAIN",
        "REPLAYGAIN_ALBUM_PEAK",
        "TIDALTRACKID",
        "TIDALALBUMID",
        "ITUNESADVISORY",
        "EXPLICIT",
        "RATING",
        "RELEASETYPE",
        "MEDIATYPE",
        "COMMENT",
        "COVER_SOURCE",  # origem da capa (lotes 1/5, igual ao qobuz)
    }
    # Tags deriváveis do lote 1 de paridade (valores do qobuz-dl-ultra).
    assert tags["RELEASETYPE"] == "album" and tags["MEDIATYPE"] == "ALBUM"
    assert tags["EXPLICIT"] == "1" and tags["RATING"] == "Explicit"
    assert tags["COVER_SOURCE"] == "Tidal"
    assert tags["LYRICS_SOURCE"] == "Tidal"
    assert tags["LYRICS_LANG"] == "unknown" and tags["LYRICS_BILINGUAL"] == "0"
    assert "COMPILATION" not in tags
    assert "YEAR" not in tags and tags["GENRE"] == "Rock"  # só DATE; gênero vem do modelo
    assert tags["LABEL"] == "Selo X" and tags["DATE"] == "2020-05-01"
    # ReplayGain cru, igual ao qobuz (sem arredondar).
    assert tags["REPLAYGAIN_TRACK_GAIN"] == "-6.123456 dB"
    assert tags["REPLAYGAIN_TRACK_PEAK"] == "0.987654"
    assert tags["REPLAYGAIN_ALBUM_GAIN"] == "-7.0 dB"
    assert tags["COMMENT"].splitlines() == [
        "Fonte: Tidal",
        "Qualidade: FLAC 24-bit / 96 kHz / Estéreo",
        "Hi-res: Sim",
        "Duração: 3:45",
        "Tipo: Album",
        "Lançamento: 01/05/2020",
        "Trk ID: 999",
        "Faixa Tidal: https://tidal.com/track/999",
        "Álbum Tidal: https://tidal.com/album/888",
        "Artista Tidal: https://tidal.com/artist/77",
        "Capa embutida: 195.3 KiB | Solicitada: 1280x1280",
        "Capa: Tidal",
        "Letra: Tidal (sincronizada)",
    ]


def test_comment_sem_rotulo_de_teto_do_catalogo():
    entregue_menor = md.build_tags(
        _track(),
        _album(),
        _stream(quality="LOSSLESS", bit_depth=16, sample_rate=44100),
    )
    linhas = entregue_menor["COMMENT"].splitlines()
    assert "Qualidade: FLAC 16-bit / 44,1 kHz / Estéreo" in linhas
    # Só a qualidade real entregue, sem rótulo de teto do catálogo.
    assert not any("Máx." in linha or "catálogo" in linha for linha in linhas)
    assert "Hi-res: Não" in linhas
    # Sem capa/letra novas, sem as linhas equivalentes (nada inventado).
    assert not any(linha.startswith(("Capa", "Letra:")) for linha in linhas)


def test_comment_atmos_e_aac_e_url_do_modelo():
    atmos = md.comentario_tecnico(
        _track(url="https://tidal.com/browse/track/999"),
        _album(),
        _stream(
            quality="DOLBY_ATMOS", codec="ec-3", bit_depth=None, sample_rate=None, audio_mode="DOLBY_ATMOS"
        ),
    )
    assert "Qualidade: Dolby Atmos" in atmos.splitlines()
    assert "Faixa Tidal: https://tidal.com/browse/track/999" in atmos.splitlines()
    aac = md.comentario_tecnico(
        _track(),
        _album(),
        _stream(quality="HIGH", codec="mp4a.40.2", bit_depth=None, sample_rate=None),
    )
    # AAC sai por bitrate do tier, nunca bits/taxa do contêiner.
    assert "Qualidade: AAC 320 kbps / Estéreo" in aac.splitlines()


def test_copyright_na_omitido():
    tags = md.build_tags(_track(copyright="n/a"), _album(copyright="n/a"), _stream())
    assert "COPYRIGHT" not in tags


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


def _box(tipo, payload):
    return struct.pack(">I", 8 + len(payload)) + tipo + payload


def _m4a_minimo(caminho):
    caminho.write_bytes(_box(b"ftyp", b"M4A \x00\x00\x00\x00M4A mp42") + _box(b"moov", b""))
    return str(caminho)


@pytest.mark.parametrize("ext,criar", [("flac", _flac_minimo), ("m4a", _m4a_minimo)])
def test_contrato_gravacao_link_tags_e_preservacao_qobuz(tmp_path, ext, criar):
    path = criar(tmp_path / f"faixa.{ext}")
    # Arquivo que já passou pelo qobuz: retaguear com o tidal não apaga nada dele.
    gravar_tags(path, {"QOBUZTRACKID": "555", "QOBUZALBUMID": "444", "YEAR": "1999"})
    md.tag_file(path, _tags(), cover=b"\xff\xd8\xff" + b"x" * 100)
    lidas = ler_tags(path, md.vocabulario_tidal())
    assert lidas["QOBUZTRACKID"] == ["555"] and lidas["QOBUZALBUMID"] == ["444"]
    assert "YEAR" not in lidas and lidas["GENRE"] == ["Rock"]
    assert lidas["LABEL"] == ["Selo X"] and lidas["DATE"] == ["2020-05-01"]
    assert lidas["TIDAL_TRACK_URL"] == ["https://tidal.com/track/999"]
    assert lidas["TIDAL_ALBUM_URL"] == ["https://tidal.com/album/888"]
    assert lidas["TIDAL_ARTIST_URL"] == ["https://tidal.com/artist/77"]
    assert lidas["COMMENT"][0].startswith("Fonte: Tidal\nQualidade: FLAC 24-bit")


def test_parser_aliases_interactive_search_e_globais_apos_comando():
    ns = build_parser().parse_args(["search", "termo"])
    assert ns.command == "search" and ns.QUERY == ["termo"]
    ns_vazio = build_parser().parse_args(["search"])
    assert ns_vazio.command == "search" and ns_vazio.QUERY == []
    for comando in ("interactive", "i", "fun"):
        assert build_parser().parse_args([comando]).command == comando
    # Globais antes e depois do subcomando; ausência depois não apaga o antes.
    ns = build_parser().parse_args(["--quiet", "dl", "u"])
    assert ns.quiet is True and ns.verbose is False
    ns = build_parser().parse_args(["dl", "u", "--quiet", "--verbose", "--no-color"])
    assert ns.quiet is True and ns.verbose is True and ns.no_color is True
    ns = build_parser().parse_args(["config", "--quiet"])
    assert ns.quiet is True
    assert {"interactive", "i", "fun", "search"} <= cli.DOWNLOAD_CMDS


def test_delay_float():
    ns = build_parser().parse_args(["dl", "u", "--delay", "0.5"])
    assert ns.delay == 0.5 and isinstance(ns.delay, float)


def test_multi_disco_nome_normal_e_atmos_sem_espaco(tmp_path):
    settings = TidalDLSettings(directory=str(tmp_path))
    dl = Downloader(SimpleNamespace(http=None), settings)
    album = _album()
    track = _track()
    assert dl.track_basename(track, album, multi_disc=True) == "03. Faixa 🅴"  # marcador único (Fase 3)
    atmos = Album(10, "Alb", artist=Artist(name="Art"), audio_quality="DOLBY_ATMOS")
    pasta = dl.album_folder(atmos)
    assert pasta.endswith("[ATMOS]") and "[ATMOS ]" not in pasta


def test_seletor_accent_color_presets_e_personalizada(monkeypatch):
    respostas = iter(["2", ""])  # Roxo Lavanda + confirmar
    monkeypatch.setattr("builtins.input", lambda prompt="": next(respostas))
    assert cli._pick_accent_color("") == "180;140;255"
    # Enter mantém o preset atual.
    respostas = iter(["", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(respostas))
    assert cli._pick_accent_color("64;196;192") == "64;196;192"
    # Personalizada (último item) com RGB digitado.
    respostas = iter(["9", "10, 20, 30", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(respostas))
    assert cli._pick_accent_color("") == "10;20;30"


def test_wizard_grava_accent_color(tmp_path, monkeypatch):
    cfg = tmp_path / "config.ini"
    respostas = iter(
        [
            "",  # boas-vindas
            "3",  # accent: Verde Menta (etapa 1, primeiro)
            "",  # confirmar cor
            "3",  # login: pular por enquanto
            str(tmp_path / "musica"),  # pasta
            str(tmp_path / "videos"),  # pasta de vídeo
            "4",  # qualidade de áudio
            "high",  # qualidade de vídeo
            "",  # formato da pasta
            "",  # formato da faixa
            "s",  # letras
            "",  # só sincronizada: Sim (padrão)
            "",  # tradução automática: Não (padrão)
            "",  # formato da letra: lrc (padrão)
            "",  # local da letra: embutida (padrão)
            "",  # capa animada: Não (padrão)
            "",  # lixeira do iOS: Sim (padrão)
            "1",  # workers
            "",  # layout do seletor (auto)
            "",  # resumo: salvar
        ]
    )
    monkeypatch.setattr("builtins.input", lambda prompt="": next(respostas))
    args = SimpleNamespace(show=False, acao="reset", yes=True)  # assistente explícito (lote 2)
    paths = {
        "config_file": str(cfg),
        "credentials_file": str(tmp_path / "credentials.json"),
    }
    assert asyncio.run(cli.cmd_config(args, paths)) == 0
    assert "accent_color = 100;220;160" in cfg.read_text(encoding="utf-8")
