"""Cálculo ReplayGain opcional no retag, com preservação e simulação."""

from __future__ import annotations

import argparse
import asyncio
import struct
from types import SimpleNamespace

import pytest
from tidal_dl.commands import tags_args
from tidal_dl.metadata import vocabulario_tidal
from tidal_dl.models import Album, Artist, Track
from tidal_dl.settings import TidalDLSettings
from tidal_dl.tags_cmd import cmd_tags, processar_arquivo
from ultra_core.replaygain import AnaliseReplayGain
from ultra_core.tags import gravar_tags, ler_tags

pytestmark = pytest.mark.unit


def _ffmpeg_falso(monkeypatch, caminho="/appdir/bin/ffmpeg"):
    from tidal_dl.auxiliares import ffmpeg as ffmpeg_helper

    info = ffmpeg_helper.InfoFFmpeg(
        caminho=caminho,
        origem="APPDIR" if caminho else "",
        motivo="" if caminho else "ffmpeg não encontrado",
    )
    sonda = ffmpeg_helper.SondaFFmpeg(
        caminho=caminho or "",
        versao="7.0",
        completa=True,
        muxers=frozenset({"null"}),
        filtros=frozenset({"ebur128"}),
    )
    monkeypatch.setattr(ffmpeg_helper, "descobrir_ffmpeg", lambda loc="": info)
    monkeypatch.setattr(ffmpeg_helper, "sondar_ffmpeg", lambda info_: sonda)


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


def _faixa(**kwargs):
    base = dict(
        id=123,
        title="Faixa",
        artist=Artist(7, "Artista"),
        artists=[Artist(7, "Artista")],
        album_id=999,
        track_number=1,
        volume_number=1,
        duration=200,
        isrc="BRXXX2400001",
        url="https://tidal.com/track/123",
        replay_gain=0.0,
        peak=0.0,
    )
    base.update(kwargs)
    return Track(**base)


def _album():
    artista = Artist(7, "Artista")
    return Album(
        id=999,
        title="Álbum",
        artist=artista,
        artists=[artista],
        release_date="2024-05-01",
        number_of_tracks=1,
        number_of_volumes=1,
        upc="123456789012",
        copyright="© 2024 Selo",
        label="Selo",
        url="https://tidal.com/album/999",
    )


class _ApiFalsa:
    async def get_track(self, _track_id):
        return _faixa()

    async def get_album(self, _album_id):
        return _album()

    async def get_album_tracks(self, _album_id):
        return [_faixa()]


def _args(**kwargs):
    valores = dict(
        DIR=None,
        dry_run=False,
        offline=False,
        limit=None,
        max_workers=1,
        resume=False,
        incremental=False,
        undo=None,
        undo_list=False,
        undo_force=False,
        no_undo=True,
        suggest_names=False,
        report=None,
        covers_only=False,
        tags_only=True,
        both=False,
        force_covers=False,
        calcular_replaygain=True,
        replaygain_tolerante=False,
    )
    valores.update(kwargs)
    return SimpleNamespace(**valores)


def _tags(path, *, ganho="0.0 dB", pico="0.0"):
    gravar_tags(
        path,
        {
            "TITLE": "Faixa",
            "TITLESORT": "Faixa",
            "ARTIST": "Artista",
            "ALBUM": "Álbum",
            "ALBUMSORT": "Álbum",
            "TRACKNUMBER": "1",
            "TIDALTRACKID": "123",
            "TIDALALBUMID": "999",
            "COMMENT": "Fonte: Tidal\nFaixa Tidal: https://tidal.com/track/123",
            "REPLAYGAIN_TRACK_GAIN": ganho,
            "REPLAYGAIN_TRACK_PEAK": pico,
        },
        vocabulario=vocabulario_tidal(),
    )


def _medicao_falsa(*_args, **_kwargs):
    return AnaliseReplayGain(
        ganho_db=-4.25,
        pico=0.8912509381,
        loudness_lufs=-13.75,
        pico_dbfs=-1.0,
        referencia_lufs=-18.0,
    )


def test_api_preenche_apenas_zeros_com_analise_local(tmp_path, monkeypatch):
    from ultra_core import replaygain

    path = _flac_minimo(tmp_path / "faixa.flac")
    _tags(path)
    _ffmpeg_falso(monkeypatch)

    def analisar_com_ffmpeg_resolvido(caminho, *, ffmpeg):
        assert caminho == path
        assert ffmpeg == "/appdir/bin/ffmpeg"
        return _medicao_falsa()

    monkeypatch.setattr(replaygain, "analisar_replaygain", analisar_com_ffmpeg_resolvido)
    settings = TidalDLSettings()
    settings.no_genre_tag = True

    codigo = asyncio.run(
        cmd_tags(
            _args(),
            directory=str(tmp_path),
            settings=settings,
            api=_ApiFalsa(),
        )
    )

    assert codigo == 0
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas["REPLAYGAIN_TRACK_GAIN"] == ["-4.25 dB"]
    assert lidas["REPLAYGAIN_TRACK_PEAK"] == ["0.89125094"]


def test_dry_run_mostra_mas_nao_grava_replaygain(tmp_path, monkeypatch):
    from ultra_core import replaygain

    path = _flac_minimo(tmp_path / "faixa.flac")
    _tags(path)
    _ffmpeg_falso(monkeypatch)
    monkeypatch.setattr(replaygain, "analisar_replaygain", _medicao_falsa)
    settings = TidalDLSettings()
    settings.no_genre_tag = True

    codigo = asyncio.run(
        cmd_tags(
            _args(dry_run=True),
            directory=str(tmp_path),
            settings=settings,
            api=_ApiFalsa(),
        )
    )

    assert codigo == 0
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas["REPLAYGAIN_TRACK_GAIN"] == ["0.0 dB"]
    assert lidas["REPLAYGAIN_TRACK_PEAK"] == ["0.0"]


def test_api_preserva_zeros_se_analise_local_falhar(tmp_path, monkeypatch):
    from ultra_core import replaygain

    path = _flac_minimo(tmp_path / "faixa.flac")
    _tags(path)
    _ffmpeg_falso(monkeypatch)
    monkeypatch.setattr(replaygain, "analisar_replaygain", lambda *_a, **_k: None)
    settings = TidalDLSettings()
    settings.no_genre_tag = True

    codigo = asyncio.run(
        cmd_tags(
            _args(),
            directory=str(tmp_path),
            settings=settings,
            api=_ApiFalsa(),
        )
    )

    assert codigo == 0
    resultado = ler_tags(path, vocabulario_tidal())
    assert resultado["REPLAYGAIN_TRACK_GAIN"] == ["0.0 dB"]
    assert resultado["REPLAYGAIN_TRACK_PEAK"] == ["0.0"]


def test_falha_replaygain_exibe_diagnostico_do_ultra_core(tmp_path, monkeypatch):
    from tidal_dl.tags_cmd import _completar_replaygain_local
    from ultra_core import replaygain

    path = _flac_minimo(tmp_path / "faixa.flac")
    _ffmpeg_falso(monkeypatch)
    chamadas = []

    def analisar(_caminho, *, ffmpeg, on_error):
        chamadas.append(ffmpeg)
        on_error("FFmpeg excedeu o limite de 300 s")
        return None

    monkeypatch.setattr(replaygain, "analisar_replaygain", analisar)
    settings = TidalDLSettings()
    settings.no_genre_tag = True
    _remover, detalhe = _completar_replaygain_local(
        path,
        antes={},
        dicionario={},
        settings=settings,
        habilitado=True,
    )

    assert chamadas == ["/appdir/bin/ffmpeg"]
    assert detalhe == "não calculado: FFmpeg excedeu o limite de 300 s; tags preservadas"


def test_recuperacao_tolerante_e_opt_in_e_identificada(tmp_path, monkeypatch):
    from tidal_dl.tags_cmd import _completar_replaygain_local
    from ultra_core import replaygain

    path = _flac_minimo(tmp_path / "faixa.flac")
    _ffmpeg_falso(monkeypatch)
    chamadas = []

    def analisar(_caminho, *, ffmpeg, on_error, recuperar_erros=False):
        chamadas.append((ffmpeg, recuperar_erros))
        assert on_error
        return SimpleNamespace(
            ganho_db=-7.25,
            pico=1.03,
            loudness_lufs=-10.75,
            pico_dbfs=0.26,
            referencia_lufs=-18,
            medicao_tolerante=True,
        )

    monkeypatch.setattr(replaygain, "analisar_replaygain", analisar)
    dicionario = {}
    _remover, detalhe = _completar_replaygain_local(
        path,
        antes={},
        dicionario=dicionario,
        settings=TidalDLSettings(),
        habilitado=True,
        recuperar_erros=True,
    )

    assert chamadas == [("/appdir/bin/ffmpeg", True)]
    assert "modo tolerante" in detalhe
    assert "medição aproximada" in detalhe
    assert dicionario == {
        "REPLAYGAIN_TRACK_GAIN": "-7.25 dB",
        "REPLAYGAIN_TRACK_PEAK": "1.03000000",
    }


def test_api_preserva_ganho_real_sem_analisar_novamente(tmp_path, monkeypatch):
    from ultra_core import replaygain

    path = _flac_minimo(tmp_path / "faixa.flac")
    _tags(path, ganho="-6.50 dB", pico="0.95")

    def nao_deveria_analisar(*_args, **_kwargs):
        raise AssertionError("não deve analisar quando GAIN e PEAK já são válidos")

    monkeypatch.setattr(replaygain, "analisar_replaygain", nao_deveria_analisar)
    settings = TidalDLSettings()
    settings.no_genre_tag = True
    codigo = asyncio.run(
        cmd_tags(
            _args(),
            directory=str(tmp_path),
            settings=settings,
            api=_ApiFalsa(),
        )
    )

    assert codigo == 0
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas["REPLAYGAIN_TRACK_GAIN"] == ["-6.50 dB"]
    assert lidas["REPLAYGAIN_TRACK_PEAK"] == ["0.95"]


def test_valores_validos_sao_preservados_sem_rodar_analise(tmp_path, monkeypatch):
    from ultra_core import replaygain

    path = _flac_minimo(tmp_path / "faixa.flac")
    _tags(path, ganho="-6.50 dB", pico="0.95")

    def nao_deveria_analisar(*_args, **_kwargs):
        raise AssertionError("não deve analisar quando GAIN e PEAK já são válidos")

    monkeypatch.setattr(replaygain, "analisar_replaygain", nao_deveria_analisar)
    resultado = processar_arquivo(path, calcular_replaygain=True, settings=TidalDLSettings())

    assert not resultado.mudancas
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas["REPLAYGAIN_TRACK_GAIN"] == ["-6.50 dB"]
    assert lidas["REPLAYGAIN_TRACK_PEAK"] == ["0.95"]


def test_ffmpeg_indisponivel_deixa_tags_intactas(tmp_path, monkeypatch):
    from ultra_core import replaygain

    path = _flac_minimo(tmp_path / "faixa.flac")
    _tags(path)

    def nao_deveria_analisar(*_args, **_kwargs):
        raise AssertionError("não deve analisar quando o doctor não encontra FFmpeg")

    _ffmpeg_falso(monkeypatch, caminho=None)
    monkeypatch.setattr(replaygain, "analisar_replaygain", nao_deveria_analisar)
    resultado = processar_arquivo(path, calcular_replaygain=True, settings=TidalDLSettings())

    assert "FFmpeg não encontrado" in resultado.replaygain_detalhe
    assert not resultado.mudancas
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas["REPLAYGAIN_TRACK_GAIN"] == ["0.0 dB"]
    assert lidas["REPLAYGAIN_TRACK_PEAK"] == ["0.0"]


def test_flag_cli_e_disponivel():
    parser = argparse.ArgumentParser()
    subcomandos = parser.add_subparsers(dest="comando")
    tags_args(subcomandos)

    args = parser.parse_args(["tags", "--calcular-replaygain"])

    assert args.calcular_replaygain is True
    assert args.replaygain_tolerante is False
    args = parser.parse_args(["tags", "--calcular-replaygain", "--replaygain-tolerante"])
    assert args.replaygain_tolerante is True
