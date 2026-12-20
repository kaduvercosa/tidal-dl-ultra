"""Multi-tags do retroativo ``tags`` igual ao qobuz.

A flag ``--multi-tags``/``--no-multi-tags`` existe no download desde a
paridade, mas faltava no retroativo: a normalização offline dividia
``"A, B"`` sempre, mesmo com ``multi_value_tags`` desligado, e os
``*SORT`` continuavam texto único com a opção ligada. Sem rede: FLAC
mínimo real, como nos demais testes de tags.
"""

import asyncio
import struct
from types import SimpleNamespace

import pytest
from tidal_dl.commands import build_parser
from tidal_dl.models import Album, Artist, Track
from tidal_dl.settings import TidalDLSettings
from tidal_dl.tags_cmd import cmd_tags, processar_arquivo
from ultra_core.tags import OpcoesTags, gravar_tags, ler_tags

from tidal_dl import metadata

SEM_QUEBRA = OpcoesTags(multi_value_fields=frozenset())


def flac_minimo(caminho):
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    return str(caminho)


def _semear(path):
    gravar_tags(
        path,
        {"TITLE": "Faixa", "ARTIST": "A, B", "ALBUMARTIST": "A, B", "ARTISTSORT": "B, A"},
        opcoes=SEM_QUEBRA,
    )
    return path


def _args(**kwargs):
    base = dict(
        DIR=None,
        dry_run=False,
        limit=None,
        max_workers=1,
        resume=False,
        incremental=False,
        no_undo=True,
        undo=None,
        undo_list=False,
        undo_force=False,
        offline=True,
        force=False,
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


# --------------------------------------------------------------------- parser


def test_parser_tags_multi_tags():
    ns = build_parser().parse_args(["tags", "--multi-tags"])
    assert ns.multi_value_tags is True and ns.no_multi_tags is False
    ns = build_parser().parse_args(["tags", "--no-multi-tags"])
    assert ns.multi_value_tags is False and ns.no_multi_tags is True
    ns = build_parser().parse_args(["tags"])
    assert ns.multi_value_tags is False and ns.no_multi_tags is False
    # Grupo mutuamente exclusivo, igual ao qobuz.
    with pytest.raises(SystemExit):
        build_parser().parse_args(["tags", "--multi-tags", "--no-multi-tags"])


def test_flag_vence_config_nos_dois_sentidos():
    parser = build_parser()
    ligado_no_config = TidalDLSettings(multi_value_tags=True)
    args = parser.parse_args(["tags", "--no-multi-tags"])
    assert ligado_no_config.apply_args(args).multi_value_tags is False
    desligado_no_config = TidalDLSettings(multi_value_tags=False)
    args = parser.parse_args(["tags", "--multi-tags"])
    assert desligado_no_config.apply_args(args).multi_value_tags is True
    # Sem flag, o config manda.
    args = parser.parse_args(["tags"])
    assert TidalDLSettings(multi_value_tags=True).apply_args(args).multi_value_tags is True


# -------------------------------------------------------------------- offline


def test_offline_desligado_nao_divide(tmp_path):
    path = _semear(flac_minimo(tmp_path / "a.flac"))
    resultado = processar_arquivo(path, settings=TidalDLSettings(multi_value_tags=False))
    lidas = ler_tags(path)
    assert lidas["ARTIST"] == ["A, B"]  # texto único, como no download
    assert lidas["ALBUMARTIST"] == ["A, B"]
    assert not any(m.startswith("ARTIST:") for m in resultado.mudancas)


def test_offline_sem_settings_nao_divide(tmp_path):
    # Padrão do config é desligado; sem settings vale o mesmo.
    path = _semear(flac_minimo(tmp_path / "a.flac"))
    processar_arquivo(path)
    assert ler_tags(path)["ARTIST"] == ["A, B"]


def test_offline_ligado_divide(tmp_path):
    path = _semear(flac_minimo(tmp_path / "a.flac"))
    processar_arquivo(path, settings=TidalDLSettings(multi_value_tags=True))
    lidas = ler_tags(path)
    assert lidas["ARTIST"] == ["A", "B"]
    assert lidas["ALBUMARTIST"] == ["A", "B"]


def test_cmd_tags_offline_cabecalho_e_modo(tmp_path, capsys):
    path = _semear(flac_minimo(tmp_path / "a.flac"))
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path)),
            directory=str(tmp_path),
            settings=TidalDLSettings(multi_value_tags=False),
        )
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "Multi-tags" in out and "DESATIVADO" in out
    assert ler_tags(path)["ARTIST"] == ["A, B"]

    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path)),
            directory=str(tmp_path),
            settings=TidalDLSettings(multi_value_tags=True),
        )
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "Multi-tags" in out and "ATIVADO" in out
    assert ler_tags(path)["ARTIST"] == ["A", "B"]


# ----------------------------------------------------------------------- SORT


def test_build_tags_sort_em_lista_quando_ligado():
    album = Album(
        id=999,
        title="Álbum",
        artist=Artist(7, "The Art"),
        artists=[Artist(7, "The Art", type="MAIN"), Artist(8, "Outro", type="MAIN")],
        release_date="2024-05-01",
        number_of_tracks=10,
    )
    track = Track(
        id=123,
        title="Faixa",
        artist=Artist(7, "The Art"),
        artists=[Artist(7, "The Art"), Artist(9, "Convidado")],
        album_id=999,
        track_number=3,
    )
    tags = metadata.build_tags(track, album, None, settings=TidalDLSettings(multi_value_tags=True))
    assert tags["ARTIST"] == ["The Art", "Convidado"]
    assert tags["ARTISTSORT"] == ["Art, The", "Convidado"]
    assert tags["ALBUMARTIST"] == ["The Art", "Outro"]
    assert tags["ALBUMARTISTSORT"] == ["Art, The", "Outro"]

    # Desligado: tudo texto único, como sempre foi.
    tags = metadata.build_tags(track, album, None, settings=TidalDLSettings(multi_value_tags=False))
    assert tags["ARTIST"] == "The Art, Convidado"
    assert tags["ARTISTSORT"] == "Art, The, Convidado"
    assert tags["ALBUMARTISTSORT"] == "Art, The, Outro"
