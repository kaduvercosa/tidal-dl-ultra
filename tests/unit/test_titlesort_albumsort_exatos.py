"""TITLESORT/ALBUMSORT exatos: cópia de TITLE/ALBUM, sem código.

Regressão do relato: player trata "Die" como artigo alemão e ordena
"Die On This Hill" na letra O quando o código de ordenação sai
errado/ausente. Download, existente completado e ``tags`` retroativo
(local e API) gravam o título/álbum exatos em FLAC/MP3/M4A/MP4,
sobrescrevendo código antigo/duplicado/legado, idempotente, vazio
nunca apaga e ARTISTSORT/ALBUMARTISTSORT como sempre.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import pathlib
from types import SimpleNamespace

from fakes import make_flac, make_m4a
from scenario import Scenario
from ultra_core.tags import OpcoesTags, gravar_tags, ler_tags

from tidal_dl.api.models import Album, Artist, Stream, Track, Video
from tidal_dl.configuracao.settings import TidalDLSettings
from tidal_dl.downloads.downloader import FALTA_ORDENACAO, Downloader
from tidal_dl.tags import metadata as md
from tidal_dl.tags.retro_journal import ProgressoRetro
from tidal_dl.tags.tags_cmd import cmd_tags, processar_arquivo

TITULO = "Die On This Hill"
ALBUM = "The Hill Album"
MP3_BYTES = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 8


def _album(**kw):
    dados = {
        "id": 999,
        "title": ALBUM,
        "artist": Artist(7, "The Beatles"),
        "artists": [Artist(7, "The Beatles")],
        "release_date": "2024-05-01",
        "number_of_tracks": 10,
        "number_of_volumes": 1,
        "url": "https://tidal.com/album/999",
    }
    dados.update(kw)
    return Album(**dados)


def _track(**kw):
    dados = {
        "id": 123,
        "title": TITULO,
        "artist": Artist(7, "The Beatles"),
        "artists": [Artist(7, "The Beatles")],
        "album_id": 999,
        "track_number": 3,
        "volume_number": 1,
        "duration": 200,
        "url": "https://tidal.com/track/123",
    }
    dados.update(kw)
    return Track(**dados)


def _flac(caminho):
    caminho.write_bytes(make_flac())
    return str(caminho)


def _m4a(caminho):
    caminho.write_bytes(make_m4a())
    return str(caminho)


def _mp3(caminho):
    caminho.write_bytes(MP3_BYTES)
    return str(caminho)


def _args(**kwargs):
    base = dict(
        DIR=None,
        dry_run=False,
        limit=None,
        max_workers=1,
        both=True,
        resume=False,
        incremental=False,
        no_undo=False,
        undo=None,
        undo_list=False,
        undo_force=False,
        offline=False,
        force=False,
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


class _ApiFalsa:
    async def get_track(self, track_id):
        return _track(id=int(track_id))

    async def get_album(self, album_id):
        return _album()

    async def get_album_tracks(self, album_id):
        return [_track()]


def test_build_tags_sort_exato_toggles_e_vazio():
    tags = md.build_tags(_track(explicit=True), _album(), Stream(123, "LOSSLESS", "flac", ["u"]))
    assert tags["TITLE"] == f"{TITULO} 🅴" and tags["TITLESORT"] == tags["TITLE"]
    assert tags["ALBUM"] == ALBUM and tags["ALBUMSORT"] == ALBUM
    # ARTISTSORT/ALBUMARTISTSORT como sempre: artigo vai p/ o fim.
    assert tags["ARTISTSORT"] == "Beatles, The" and tags["ALBUMARTISTSORT"] == "Beatles, The"

    sem_titulo = md.build_tags(
        _track(),
        _album(),
        None,
        settings=SimpleNamespace(no_track_title_tag=True, no_album_title_tag=True),
    )
    assert "TITLE" not in sem_titulo and "TITLESORT" not in sem_titulo
    assert "ALBUM" not in sem_titulo and "ALBUMSORT" not in sem_titulo
    assert md.campos_desligados(SimpleNamespace(no_track_title_tag=True)) >= {"TITLE", "TITLESORT"}
    assert md.campos_desligados(SimpleNamespace(no_album_title_tag=True)) >= {"ALBUM", "ALBUMSORT"}

    vazio = md.build_tags(_track(title=""), _album(title=""), None)
    assert "TITLESORT" not in vazio and "ALBUMSORT" not in vazio


def test_completar_sort_fonte_local():
    # Catálogo sem título: sort copia o TITLE local que fica.
    tags = md.completar_sort_fonte_local({}, {"TITLESORT": TITULO, "ALBUMSORT": ALBUM})
    assert tags == {"TITLESORT": TITULO, "ALBUMSORT": ALBUM}
    # Título no dicionário manda, mesmo com código velho ao lado.
    tags = md.completar_sort_fonte_local({"TITLE": TITULO, "TITLESORT": "On This Hill"}, {})
    assert tags["TITLESORT"] == TITULO
    # Remoção explícita do título leva o sort; toggle não deixa nascer.
    assert md.completar_sort_fonte_local({"TITLE": []}, {"TITLESORT": TITULO})["TITLESORT"] == []
    assert "TITLESORT" not in md.completar_sort_fonte_local({}, {"TITLESORT": TITULO}, {"TITLESORT"})


def test_tag_file_flac_sobrescreve_codigo_errado_e_idempotente(tmp_path):
    caminho = _flac(tmp_path / "a.flac")
    gravar_tags(caminho, {"TITLE": TITULO, "TITLESORT": "On This Hill", "ALBUMSORT": "Hill Album, The"})
    tags = md.build_tags(_track(), _album(), Stream(123, "LOSSLESS", "flac", ["u"]))
    md.tag_file(caminho, tags)
    lidas = ler_tags(caminho)
    assert lidas["TITLESORT"] == [TITULO] and lidas["ALBUMSORT"] == [ALBUM]
    assert md.plano_ordenacao_existente(caminho) == ({}, frozenset())


def test_tag_file_m4a_sonm_soal_e_freeform_velho_sai(tmp_path):
    from mutagen.mp4 import MP4, MP4FreeForm

    for nome in ("a.m4a", "b.mp4"):
        caminho = _m4a(tmp_path / nome)
        audio = MP4(caminho)
        audio.add_tags()
        audio.tags["sonm"] = ["On This Hill"]
        audio.tags["soal"] = ["Hill Album, The"]
        audio.tags["----:com.apple.iTunes:titlesort"] = [MP4FreeForm(b"On This Hill (velho)")]
        audio.tags["----:com.apple.iTunes:ALBUMSORT"] = [MP4FreeForm(b"Hill (velho)")]
        audio.save()
        md.tag_file(caminho, md.build_tags(_track(), _album(), None))
        relido = MP4(caminho)
        assert list(relido.tags["sonm"]) == [TITULO], nome
        assert list(relido.tags["soal"]) == [ALBUM], nome
        assert not [c for c in relido.tags if str(c).startswith("----:") and "SORT" in str(c).upper()], nome
        assert md.plano_ordenacao_existente(caminho) == ({}, frozenset()), nome


def test_toggle_remove_sort_canonico_e_legado_no_m4a(tmp_path):
    from mutagen.mp4 import MP4, MP4FreeForm

    caminho = _m4a(tmp_path / "a.m4a")
    audio = MP4(caminho)
    audio.add_tags()
    audio.tags["\xa9nam"] = [TITULO]
    audio.tags["sonm"] = [TITULO]
    audio.tags["----:com.apple.iTunes:TITLESORT"] = [MP4FreeForm(TITULO.encode())]
    audio.save()
    settings = SimpleNamespace(no_track_title_tag=True)
    md.tag_file(caminho, md.build_tags(_track(), _album(), None, settings=settings), settings=settings)
    relido = MP4(caminho)
    assert "\xa9nam" not in relido.tags and "sonm" not in relido.tags
    assert not [c for c in relido.tags if "TITLESORT" in str(c).upper()]
    assert list(relido.tags["soal"]) == [ALBUM]  # álbum intacto


def test_gravar_mp3_tsot_tsoa_e_txxx_velho_sai(tmp_path):
    from mutagen.id3 import TALB, TIT2, TSOA, TSOT, TXXX
    from mutagen.mp3 import MP3

    caminho = _mp3(tmp_path / "a.mp3")
    audio = MP3(caminho)
    audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text=TITULO))
    audio.tags.add(TALB(encoding=3, text=ALBUM))
    audio.tags.add(TSOT(encoding=3, text="On This Hill"))
    audio.tags.add(TSOA(encoding=3, text="Hill Album, The"))
    audio.tags.add(TXXX(encoding=3, desc="titlesort", text="On This Hill (velho)"))
    audio.tags.add(TXXX(encoding=3, desc="ARTISTSORT", text="Beatles, The"))
    audio.save()

    md.gravar_tags_com_ordenacao(
        caminho,
        {
            "TITLE": TITULO,
            "TITLESORT": TITULO,
            "ALBUM": ALBUM,
            "ALBUMSORT": ALBUM,
            "ARTISTSORT": "Beatles, The",
        },
        opcoes=OpcoesTags(multi_value_fields=frozenset()),
    )
    tags = MP3(caminho).tags
    assert [str(v) for v in tags["TSOT"].text] == [TITULO]
    assert [str(v) for v in tags["TSOA"].text] == [ALBUM]
    assert [str(v) for v in tags["TSOP"].text] == ["Beatles, The"]  # valor como sempre
    assert not [q for q in tags.getall("TXXX") if str(q.desc).upper().endswith("SORT")]
    assert md.plano_ordenacao_existente(caminho) == ({}, frozenset())


def test_local_flac_mp3_m4a_corrige_e_segunda_vez_nada(tmp_path):
    from mutagen.id3 import TALB, TIT2, TXXX
    from mutagen.mp3 import MP3
    from mutagen.mp4 import MP4, MP4FreeForm

    flac = _flac(tmp_path / "a.flac")
    gravar_tags(flac, {"TITLE": TITULO, "ALBUM": ALBUM, "TITLESORT": "On This Hill"})

    mp3 = _mp3(tmp_path / "b.mp3")
    audio = MP3(mp3)
    audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text=TITULO))
    audio.tags.add(TALB(encoding=3, text=ALBUM))
    # Legado sozinho com o texto certo: migra p/ TSOT/TSOA.
    audio.tags.add(TXXX(encoding=3, desc="TITLESORT", text=TITULO))
    audio.tags.add(TXXX(encoding=3, desc="albumsort", text=ALBUM))
    audio.save()

    m4a = _m4a(tmp_path / "c.m4a")
    audio_mp4 = MP4(m4a)
    audio_mp4.add_tags()
    audio_mp4.tags["\xa9nam"] = [TITULO]
    audio_mp4.tags["\xa9alb"] = [ALBUM]
    audio_mp4.tags["sonm"] = [TITULO]
    audio_mp4.tags["----:com.apple.iTunes:TITLESORT"] = [MP4FreeForm(b"On This Hill (velho)")]
    audio_mp4.save()

    for caminho in (flac, mp3, m4a):
        antes = hashlib.sha256(pathlib.Path(caminho).read_bytes()).hexdigest()
        seco = processar_arquivo(caminho, dry_run=True)
        assert any(m.startswith(("TITLESORT:", "ALBUMSORT:")) for m in seco.mudancas), caminho
        assert hashlib.sha256(pathlib.Path(caminho).read_bytes()).hexdigest() == antes, caminho
        resultado = processar_arquivo(caminho)
        assert resultado.mudancas, caminho
        lidas = ler_tags(caminho)
        assert lidas["TITLESORT"] == [TITULO] and lidas["ALBUMSORT"] == [ALBUM], caminho
        assert processar_arquivo(caminho).mudancas == [], caminho
    assert not [q for q in MP3(mp3).tags.getall("TXXX") if str(q.desc).upper().endswith("SORT")]
    assert not [c for c in MP4(m4a).tags if str(c).startswith("----:")]


def test_local_titulo_so_em_txxx_e_vazio_nunca_apaga(tmp_path):
    from mutagen.id3 import TSOT, TXXX
    from mutagen.mp3 import MP3

    caminho = _mp3(tmp_path / "a.mp3")
    audio = MP3(caminho)
    audio.add_tags()
    audio.tags.add(TXXX(encoding=3, desc="TITLE", text=TITULO))
    audio.tags.add(TXXX(encoding=3, desc="ALBUM", text=ALBUM))
    audio.tags.add(TSOT(encoding=3, text="On This Hill"))
    audio.save()
    processar_arquivo(caminho)
    assert [str(v) for v in MP3(caminho).tags["TSOT"].text] == [TITULO]
    assert [str(v) for v in MP3(caminho).tags["TSOA"].text] == [ALBUM]

    sem_titulo = _flac(tmp_path / "b.flac")
    gravar_tags(sem_titulo, {"TITLESORT": "Código Guardado", "ALBUMSORT": "Outro Guardado"})
    processar_arquivo(sem_titulo)
    lidas = ler_tags(sem_titulo)
    assert lidas["TITLESORT"] == ["Código Guardado"]  # vazio nunca apaga
    assert lidas["ALBUMSORT"] == ["Outro Guardado"]


def test_local_toggle_remove_titulo_e_sort(tmp_path):
    caminho = _flac(tmp_path / "a.flac")
    gravar_tags(caminho, {"TITLE": TITULO, "TITLESORT": TITULO, "ALBUM": ALBUM, "ALBUMSORT": ALBUM})
    settings = TidalDLSettings(no_track_title_tag=True)
    resultado = processar_arquivo(caminho, settings=settings)
    assert any(m.startswith("TITLESORT:") for m in resultado.mudancas)
    lidas = ler_tags(caminho)
    assert "TITLE" not in lidas and "TITLESORT" not in lidas
    assert lidas["ALBUMSORT"] == [ALBUM]


def test_tags_api_sort_exato_dry_run_undo_e_incremental(tmp_path, capsys):
    caminho = _flac(tmp_path / "a.flac")
    gravar_tags(
        caminho,
        {
            "TITLE": "Título Velho",
            "ALBUM": "Álbum Velho",
            "TITLESORT": "Velho, Título",
            "ALBUMSORT": "Velho, Álbum",
            "TIDALTRACKID": "123",
        },
        vocabulario=md.vocabulario_tidal(),
    )
    cfg = str(tmp_path / "cfg")
    seco = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), dry_run=True),
            directory=str(tmp_path),
            api=_ApiFalsa(),
            journal_base=cfg,
        )
    )
    assert seco == 0
    assert "TITLESORT" in capsys.readouterr().out
    assert ler_tags(caminho)["TITLESORT"] == ["Velho, Título"]  # dry-run não grava

    assert (
        asyncio.run(
            cmd_tags(_args(DIR=str(tmp_path)), directory=str(tmp_path), api=_ApiFalsa(), journal_base=cfg)
        )
        == 0
    )
    lidas = ler_tags(caminho)
    assert lidas["TITLE"] == [TITULO] and lidas["TITLESORT"] == [TITULO]
    assert lidas["ALBUM"] == [ALBUM] and lidas["ALBUMSORT"] == [ALBUM]

    # Checkpoint de geração anterior não pula o arquivo no incremental:
    # apaga a geração do progresso e corrompe o sort sem mudar o tamanho.
    progresso = tmp_path / "cfg" / "tags_progress.json"
    dados = json.loads(progresso.read_text(encoding="utf-8"))
    for entrada in dados["roots"].values():
        entrada.pop("geracao", None)
    progresso.write_text(json.dumps(dados), encoding="utf-8")
    gravar_tags(caminho, {"TITLESORT": "On This Hill"})
    assert (
        asyncio.run(
            cmd_tags(
                _args(DIR=str(tmp_path), incremental=True),
                directory=str(tmp_path),
                api=_ApiFalsa(),
                journal_base=cfg,
            )
        )
        == 0
    )
    assert ler_tags(caminho)["TITLESORT"] == [TITULO]

    # Undo restaura o estado de antes da última execução (sort errado).
    assert (
        asyncio.run(
            cmd_tags(_args(DIR=str(tmp_path), undo="last"), directory=str(tmp_path), journal_base=cfg)
        )
        == 0
    )
    assert ler_tags(caminho)["TITLESORT"] == ["On This Hill"]


def test_progresso_geracao_invalida_checkpoint_antigo(tmp_path):
    arquivo = tmp_path / "a.flac"
    arquivo.write_bytes(b"x")
    base = str(tmp_path / "cfg")
    antigo = ProgressoRetro.open(base, "tags", str(tmp_path))
    antigo.start(keep_done=False)
    antigo.record(str(arquivo), "ok")
    antigo.finish()

    mesmo = ProgressoRetro.open(base, "tags", str(tmp_path))
    mesmo.enable_skip()
    assert mesmo.should_skip(str(arquivo))

    novo = ProgressoRetro.open(base, "tags", str(tmp_path), geracao="sort-exato")
    novo.enable_skip()
    assert not novo.should_skip(str(arquivo))  # feito antes do sort exato: refaz
    novo.start(keep_done=True)
    novo.record(str(arquivo), "ok")
    novo.finish()
    depois = ProgressoRetro.open(base, "tags", str(tmp_path), geracao="sort-exato")
    depois.enable_skip()
    assert depois.should_skip(str(arquivo))


def test_existente_completado_corrige_ordenacao_sem_buscar_letra(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=1, lyrics=False, embed_art=False, og_cover=False)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    caminho = sorted(
        os.path.join(res.folder, nome) for nome in os.listdir(res.folder) if nome.endswith(".flac")
    )[0]
    titulo = ler_tags(caminho)["TITLE"][0]
    assert ler_tags(caminho)["TITLESORT"] == [titulo]  # download já grava exato
    gravar_tags(caminho, {"TITLESORT": "Código Errado", "ALBUMSORT": "Errado"})
    dl = Downloader(sc.api, sc.settings, db_path=None)
    assert dl._faltas_existente(caminho) == [FALTA_ORDENACAO]
    res2 = asyncio.run(dl.download_album(10))
    assert res2.ok
    lidas = ler_tags(caminho)
    assert lidas["TITLESORT"] == [titulo] and lidas["ALBUMSORT"] == lidas["ALBUM"]
    assert dl._faltas_existente(caminho) == []
    out = " ".join(capsys.readouterr().out.split())
    assert "completado: ordenação" in out


def test_video_mp4_sonm_soal_exatos(tmp_path):
    from mutagen.mp4 import MP4, MP4FreeForm

    caminho = _m4a(tmp_path / "video.mp4")
    audio = MP4(caminho)
    audio.add_tags()
    audio.tags["----:com.apple.iTunes:TITLESORT"] = [MP4FreeForm(b"On This Hill (velho)")]
    audio.save()
    video = Video(id=55, title=TITULO, artist=Artist(7, "Artista"), artists=[Artist(7, "Artista")])
    md.tag_video_file(caminho, video, album=_album())
    relido = MP4(caminho)
    assert list(relido.tags["\xa9nam"]) == [TITULO] and list(relido.tags["sonm"]) == [TITULO]
    assert list(relido.tags["\xa9alb"]) == [ALBUM] and list(relido.tags["soal"]) == [ALBUM]
    assert not [c for c in relido.tags if "TITLESORT" in str(c).upper()]


def test_plano_artista_legado_migra_valor_e_toggle_legado_sai(tmp_path):
    from mutagen.mp4 import MP4, MP4FreeForm

    caminho = _m4a(tmp_path / "a.m4a")
    audio = MP4(caminho)
    audio.add_tags()
    audio.tags["----:com.apple.iTunes:ARTISTSORT"] = [MP4FreeForm(b"Beatles, The")]
    audio.save()
    plano, remover = md.plano_ordenacao_existente(caminho)
    assert plano == {"ARTISTSORT": ["Beatles, The"]} and remover == frozenset()
    plano, remover = md.plano_ordenacao_existente(caminho, settings=SimpleNamespace(no_track_artist_tag=True))
    assert plano == {} and remover == frozenset({"ARTISTSORT"})


def test_local_canonica_manda_sobre_txxx_title_divergente(tmp_path):
    from mutagen.id3 import TIT2, TXXX
    from mutagen.mp3 import MP3

    caminho = _mp3(tmp_path / "a.mp3")
    audio = MP3(caminho)
    audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text=TITULO))
    audio.tags.add(TXXX(encoding=3, desc="TITLE", text="On This Hill (velho)"))
    audio.save()
    processar_arquivo(caminho)
    tags = MP3(caminho).tags
    assert [str(v) for v in tags["TIT2"].text] == [TITULO]
    assert [str(v) for v in tags["TSOT"].text] == [TITULO]
    assert processar_arquivo(caminho).mudancas == []


def test_undo_offline_mp3_canonica_nao_perde_titulo_original(tmp_path):
    """Devin #192: TIT2 canônico + TXXX:TITLE divergente depois dele;
    o snapshot fundido guardava o legado e o undo perdia o original."""
    from mutagen.id3 import TIT2, TSOT, TXXX
    from mutagen.mp3 import MP3

    caminho = _mp3(tmp_path / "a.mp3")
    audio = MP3(caminho)
    audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text=TITULO))
    audio.tags.add(TSOT(encoding=3, text="On This Hill"))
    audio.tags.add(TXXX(encoding=3, desc="TITLE", text="On This Hill (legado)"))
    audio.save()
    cfg = str(tmp_path / "cfg")
    assert (
        asyncio.run(
            cmd_tags(
                _args(DIR=str(tmp_path), offline=True),
                directory=str(tmp_path),
                journal_base=cfg,
            )
        )
        == 0
    )
    tags = MP3(caminho).tags
    assert [str(v) for v in tags["TIT2"].text] == [TITULO]
    assert [str(v) for v in tags["TSOT"].text] == [TITULO]
    assert (
        asyncio.run(
            cmd_tags(_args(DIR=str(tmp_path), undo="last"), directory=str(tmp_path), journal_base=cfg)
        )
        == 0
    )
    tags = MP3(caminho).tags
    assert [str(v) for v in tags["TIT2"].text] == [TITULO]  # original, não o legado
    assert [str(v) for v in tags["TSOT"].text] == ["On This Hill"]  # sort de antes volta


def test_covers_only_com_toggle_preserva_titulo_e_sort(tmp_path):
    """Devin #192: troca só de capa com no_album_title_tag não apaga
    ALBUM/ALBUMSORT (nem TITLE/TITLESORT) do arquivo."""
    import struct
    import zlib

    def png(largura, altura):
        def chunk(tipo, dados):
            corpo = struct.pack(">I", len(dados)) + tipo + dados
            return corpo + struct.pack(">I", zlib.crc32(tipo + dados) & 0xFFFFFFFF)

        ihdr = struct.pack(">IIBBBBB", largura, altura, 8, 2, 0, 0, 0)
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b"")

    caminho = _m4a(tmp_path / "a.m4a")
    gravar_tags(
        caminho,
        {
            "TITLE": TITULO,
            "TITLESORT": TITULO,
            "ALBUM": ALBUM,
            "ALBUMSORT": ALBUM,
            "TIDALTRACKID": "123",
        },
        vocabulario=md.vocabulario_tidal(),
    )

    async def buscador(album, track):
        return png(1500, 1500), "Apple/iTunes", None

    settings = TidalDLSettings()
    settings.no_album_title_tag = True
    settings.no_track_title_tag = True
    assert (
        asyncio.run(
            cmd_tags(
                _args(DIR=str(tmp_path), covers_only=True, force_covers=True),
                directory=str(tmp_path),
                settings=settings,
                api=_ApiFalsa(),
                buscador_capa=buscador,
                journal_base=str(tmp_path / "cfg"),
            )
        )
        == 0
    )
    lidas = ler_tags(caminho)
    assert lidas["TITLE"] == [TITULO] and lidas["TITLESORT"] == [TITULO]
    assert lidas["ALBUM"] == [ALBUM] and lidas["ALBUMSORT"] == [ALBUM]
    assert lidas["COVER_SOURCE"] == ["Apple/iTunes"]  # capa trocou de verdade


def test_offline_artistsort_canonico_manda_sobre_legado(tmp_path):
    """Devin #192: TSOP canônico + TXXX:ARTISTSORT divergente depois;
    a migração não troca o nativo pelo legado."""
    from mutagen.id3 import TIT2, TSOP, TXXX
    from mutagen.mp3 import MP3

    caminho = _mp3(tmp_path / "a.mp3")
    audio = MP3(caminho)
    audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text=TITULO))
    audio.tags.add(TSOP(encoding=3, text="Bowie, David"))
    audio.tags.add(TXXX(encoding=3, desc="ARTISTSORT", text="David Bowie"))
    audio.save()
    processar_arquivo(caminho)
    tags = MP3(caminho).tags
    assert [str(v) for v in tags["TSOP"].text] == ["Bowie, David"]
    assert not [q for q in tags.getall("TXXX") if q.desc.upper() == "ARTISTSORT"]
    assert processar_arquivo(caminho).mudancas == []


def test_undo_flac_titulo_multivalorado_nao_perde_valores(tmp_path):
    """Devin #192: snapshot não reduz TITLE multivalorado ao primeiro."""
    caminho = _flac(tmp_path / "a.flac")
    gravar_tags(
        caminho,
        {"TITLE": [TITULO, "Título em português"], "TITLESORT": "On This Hill"},
        vocabulario=md.vocabulario_tidal(),
    )
    cfg = str(tmp_path / "cfg")
    assert (
        asyncio.run(
            cmd_tags(_args(DIR=str(tmp_path), offline=True), directory=str(tmp_path), journal_base=cfg)
        )
        == 0
    )
    assert ler_tags(caminho)["TITLESORT"] == [TITULO]
    assert (
        asyncio.run(
            cmd_tags(_args(DIR=str(tmp_path), undo="last"), directory=str(tmp_path), journal_base=cfg)
        )
        == 0
    )
    lidas = ler_tags(caminho)
    assert lidas["TITLE"] == [TITULO, "Título em português"]
    assert lidas["TITLESORT"] == ["On This Hill"]


def test_covers_only_nao_recria_link_tag_desativada(tmp_path):
    """Devin #192: no_album_url_tag + covers-only não deriva
    TIDAL_ALBUM_URL do COMMENT."""
    import struct
    import zlib

    def png(largura, altura):
        def chunk(tipo, dados):
            corpo = struct.pack(">I", len(dados)) + tipo + dados
            return corpo + struct.pack(">I", zlib.crc32(tipo + dados) & 0xFFFFFFFF)

        ihdr = struct.pack(">IIBBBBB", largura, altura, 8, 2, 0, 0, 0)
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b"")

    caminho = _m4a(tmp_path / "a.m4a")
    gravar_tags(
        caminho,
        {
            "TITLE": TITULO,
            "TITLESORT": TITULO,
            "ALBUM": ALBUM,
            "ALBUMSORT": ALBUM,
            "TIDALTRACKID": "123",
            "COMMENT": "Álbum Tidal: https://tidal.com/browse/album/10",
        },
        opcoes=OpcoesTags(aplicar_link_tags=False),
        vocabulario=md.vocabulario_tidal(),
    )
    assert "TIDAL_ALBUM_URL" not in ler_tags(caminho)

    async def buscador(album, track):
        return png(1500, 1500), "Apple/iTunes", None

    settings = TidalDLSettings()
    settings.no_album_url_tag = True
    assert (
        asyncio.run(
            cmd_tags(
                _args(DIR=str(tmp_path), covers_only=True, force_covers=True),
                directory=str(tmp_path),
                settings=settings,
                api=_ApiFalsa(),
                buscador_capa=buscador,
                journal_base=str(tmp_path / "cfg"),
            )
        )
        == 0
    )
    lidas = ler_tags(caminho)
    assert "TIDAL_ALBUM_URL" not in lidas
    assert lidas["COVER_SOURCE"] == ["Apple/iTunes"]


def test_existente_sort_nao_recria_link_tag_desativada(tmp_path):
    """Devin #192: corrigir só ordenação não deriva TIDAL_TRACK_URL
    do COMMENT com no_link_tags."""
    sc = Scenario(tmp_path, tracks=1, lyrics=False, embed_art=False, og_cover=False)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    caminho = sorted(
        os.path.join(res.folder, nome) for nome in os.listdir(res.folder) if nome.endswith(".flac")
    )[0]
    comentario = ler_tags(caminho).get("COMMENT", [""])[0]
    assert "tidal.com" in comentario
    gravar_tags(
        caminho,
        {"TITLESORT": "Código Errado"},
        opcoes=OpcoesTags(remover_chaves=frozenset({"TIDAL_TRACK_URL", "TIDAL_ALBUM_URL"})),
        vocabulario=md.vocabulario_tidal(),
    )
    assert "TIDAL_TRACK_URL" not in ler_tags(caminho)
    sc.settings.no_link_tags = True
    dl = Downloader(sc.api, sc.settings, db_path=None)
    assert asyncio.run(dl.download_album(10)).ok
    lidas = ler_tags(caminho)
    assert lidas["TITLESORT"] == lidas["TITLE"]
    assert "TIDAL_TRACK_URL" not in lidas


def test_offline_multi_tags_separa_artistsort_texto_unico(tmp_path):
    """Devin #192: ARTISTSORT 'Ana, Bruno' separa com --multi-tags."""
    caminho = _flac(tmp_path / "a.flac")
    gravar_tags(
        caminho,
        {"TITLE": TITULO, "ARTIST": "Ana, Bruno", "ARTISTSORT": "Ana, Bruno"},
        vocabulario=md.vocabulario_tidal(),
    )
    settings = TidalDLSettings()
    settings.multi_value_tags = True
    processar_arquivo(caminho, settings=settings)
    assert ler_tags(caminho)["ARTISTSORT"] == ["Ana", "Bruno"]


def test_covers_only_sincroniza_link_tag_apple_nova(tmp_path, monkeypatch):
    """Devin #192: COMMENT Apple novo no covers-only atualiza também
    APPLE_MUSIC_ALBUM_URL (derivação geral segue desligada)."""
    import struct
    import zlib

    def png(largura, altura):
        def chunk(tipo, dados):
            corpo = struct.pack(">I", len(dados)) + tipo + dados
            return corpo + struct.pack(">I", zlib.crc32(tipo + dados) & 0xFFFFFFFF)

        ihdr = struct.pack(">IIBBBBB", largura, altura, 8, 2, 0, 0, 0)
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b"")

    caminho = _m4a(tmp_path / "a.m4a")
    gravar_tags(
        caminho,
        {
            "TITLE": TITULO,
            "TITLESORT": TITULO,
            "ALBUM": ALBUM,
            "ALBUMSORT": ALBUM,
            "TIDALTRACKID": "123",
            "APPLE_MUSIC_ALBUM_URL": "https://music.apple.com/album/8",
            "COMMENT": "Álbum Apple Music: https://music.apple.com/album/8",
        },
        opcoes=OpcoesTags(aplicar_link_tags=False),
        vocabulario=md.vocabulario_tidal(),
    )
    from tidal_dl.apple import links as apple_links

    monkeypatch.setattr(
        apple_links,
        "linhas_para",
        lambda album_id, item, comentario=None: ["Álbum Apple Music: https://music.apple.com/album/9"],
    )

    async def buscador(album, track):
        return png(1500, 1500), "Apple/iTunes", None

    assert (
        asyncio.run(
            cmd_tags(
                _args(DIR=str(tmp_path), covers_only=True, force_covers=True),
                directory=str(tmp_path),
                settings=TidalDLSettings(),
                api=_ApiFalsa(),
                buscador_capa=buscador,
                journal_base=str(tmp_path / "cfg"),
            )
        )
        == 0
    )
    lidas = ler_tags(caminho)
    assert lidas["APPLE_MUSIC_ALBUM_URL"] == ["https://music.apple.com/album/9"]
    assert "album/9" in lidas["COMMENT"][0]


def test_offline_multi_tags_nao_parte_chave_de_um_artista(tmp_path):
    """Devin #192: ARTISTSORT 'Beatles, The' (artista único) não vira
    ['Beatles', 'The'] com --multi-tags; idem ALBUMARTISTSORT."""
    caminho = _flac(tmp_path / "a.flac")
    gravar_tags(
        caminho,
        {
            "TITLE": TITULO,
            "ARTIST": "The Beatles",
            "ARTISTSORT": "Beatles, The",
            "ALBUMARTIST": "The Beatles",
            "ALBUMARTISTSORT": "Beatles, The",
        },
        opcoes=OpcoesTags(multi_value_fields=frozenset()),
        vocabulario=md.vocabulario_tidal(),
    )
    settings = TidalDLSettings()
    settings.multi_value_tags = True
    processar_arquivo(caminho, settings=settings)
    lidas = ler_tags(caminho)
    assert lidas["ARTISTSORT"] == ["Beatles, The"]
    assert lidas["ALBUMARTISTSORT"] == ["Beatles, The"]


def _png_capa():
    import struct
    import zlib

    def chunk(tipo, dados):
        corpo = struct.pack(">I", len(dados)) + tipo + dados
        return corpo + struct.pack(">I", zlib.crc32(tipo + dados) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", 1500, 1500, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b"")


def test_covers_only_mp3_link_apple_continua_wxxx(tmp_path, monkeypatch):
    """Devin #192: link Apple novo em MP3 fica em WXXX, não TXXX; URL
    Tidal desativada não volta."""
    from mutagen.mp3 import MP3

    caminho = _mp3(tmp_path / "a.mp3")
    gravar_tags(
        caminho,
        {
            "TITLE": TITULO,
            "TITLESORT": TITULO,
            "TIDALTRACKID": "123",
            "COMMENT": "Álbum Tidal: https://tidal.com/browse/album/10\n"
            "Álbum Apple Music: https://music.apple.com/album/8",
        },
        opcoes=OpcoesTags(aplicar_link_tags=False),
        vocabulario=md.vocabulario_tidal(),
    )
    from tidal_dl.apple import links as apple_links

    monkeypatch.setattr(
        apple_links,
        "linhas_para",
        lambda album_id, item, comentario=None: ["Álbum Apple Music: https://music.apple.com/album/9"],
    )

    async def buscador(album, track):
        return _png_capa(), "Apple/iTunes", None

    settings = TidalDLSettings()
    settings.no_album_url_tag = True
    assert (
        asyncio.run(
            cmd_tags(
                _args(DIR=str(tmp_path), covers_only=True, force_covers=True),
                directory=str(tmp_path),
                settings=settings,
                api=_ApiFalsa(),
                buscador_capa=buscador,
                journal_base=str(tmp_path / "cfg"),
            )
        )
        == 0
    )
    tags = MP3(caminho).tags
    wxxx = [q for q in tags.getall("WXXX") if q.desc == "Apple Music (álbum)"]
    assert [q.url for q in wxxx] == ["https://music.apple.com/album/9"]
    assert not [q for q in tags.getall("TXXX") if q.desc.upper() == "APPLE_MUSIC_ALBUM_URL"]
    assert not [q for q in tags.getall("WXXX") if "Tidal" in q.desc]


def test_covers_only_edicao_apple_sem_faixa_remove_link_faixa(tmp_path, monkeypatch):
    """Devin #192: álbum Apple mudou de edição sem confirmar a faixa:
    link de faixa antigo sai do COMMENT e da tag."""
    caminho = _m4a(tmp_path / "a.m4a")
    gravar_tags(
        caminho,
        {
            "TITLE": TITULO,
            "TITLESORT": TITULO,
            "TIDALTRACKID": "123",
            "APPLE_MUSIC_TRACK_URL": "https://music.apple.com/song/8",
            "APPLE_MUSIC_ALBUM_URL": "https://music.apple.com/album/8",
            "COMMENT": "Faixa Apple Music: https://music.apple.com/song/8\n"
            "Álbum Apple Music: https://music.apple.com/album/8",
        },
        opcoes=OpcoesTags(aplicar_link_tags=False),
        vocabulario=md.vocabulario_tidal(),
    )
    from tidal_dl.apple import links as apple_links

    monkeypatch.setattr(
        apple_links,
        "linhas_para",
        lambda album_id, item, comentario=None: ["Álbum Apple Music: https://music.apple.com/album/9"],
    )

    async def buscador(album, track):
        return _png_capa(), "Apple/iTunes", None

    assert (
        asyncio.run(
            cmd_tags(
                _args(DIR=str(tmp_path), covers_only=True, force_covers=True),
                directory=str(tmp_path),
                settings=TidalDLSettings(),
                api=_ApiFalsa(),
                buscador_capa=buscador,
                journal_base=str(tmp_path / "cfg"),
            )
        )
        == 0
    )
    lidas = ler_tags(caminho)
    assert lidas["APPLE_MUSIC_ALBUM_URL"] == ["https://music.apple.com/album/9"]
    assert "APPLE_MUSIC_TRACK_URL" not in lidas
    assert "song/8" not in lidas["COMMENT"][0] and "album/9" in lidas["COMMENT"][0]


def test_covers_only_preserva_link_tidal_so_em_tag(tmp_path, monkeypatch):
    """Devin #192: TIDAL_TRACK_URL sem COMMENT (único ID) não some na
    troca de capa."""
    caminho = _flac(tmp_path / "a.flac")
    gravar_tags(
        caminho,
        {
            "TITLE": TITULO,
            "TITLESORT": TITULO,
            "TIDAL_TRACK_URL": "https://tidal.com/track/123",
        },
        opcoes=OpcoesTags(aplicar_link_tags=False),
        vocabulario=md.vocabulario_tidal(),
    )
    from tidal_dl.apple import links as apple_links

    monkeypatch.setattr(apple_links, "linhas_para", lambda album_id, item, comentario=None: [])

    async def buscador(album, track):
        return _png_capa(), "Apple/iTunes", None

    assert (
        asyncio.run(
            cmd_tags(
                _args(DIR=str(tmp_path), covers_only=True, force_covers=True),
                directory=str(tmp_path),
                settings=TidalDLSettings(),
                api=_ApiFalsa(),
                buscador_capa=buscador,
                journal_base=str(tmp_path / "cfg"),
            )
        )
        == 0
    )
    lidas = ler_tags(caminho)
    assert lidas["TIDAL_TRACK_URL"] == ["https://tidal.com/track/123"]
    assert lidas["COVER_SOURCE"] == ["Apple/iTunes"]


def test_covers_only_remove_link_desativado_e_preserva_ativo(tmp_path, monkeypatch):
    """Devin #192: no_album_url_tag remove TIDAL_ALBUM_URL já gravada
    (FLAC e WXXX MP3) sem apagar TIDAL_TRACK_URL ativa."""
    from tidal_dl.apple import links as apple_links

    monkeypatch.setattr(apple_links, "linhas_para", lambda album_id, item, comentario=None: [])

    async def buscador(album, track):
        return _png_capa(), "Apple/iTunes", None

    settings = TidalDLSettings()
    settings.no_album_url_tag = True
    for nome, fabrica in (("a.flac", _flac), ("b.mp3", _mp3)):
        pasta = tmp_path / nome.split(".")[0]
        pasta.mkdir()
        caminho = fabrica(pasta / nome)
        gravar_tags(
            caminho,
            {
                "TITLE": TITULO,
                "TITLESORT": TITULO,
                "TIDALTRACKID": "123",
                "TIDAL_TRACK_URL": "https://tidal.com/track/123",
                "TIDAL_ALBUM_URL": "https://tidal.com/browse/album/10",
            },
            opcoes=OpcoesTags(aplicar_link_tags=False),
            vocabulario=md.vocabulario_tidal(),
        )
        assert (
            asyncio.run(
                cmd_tags(
                    _args(DIR=str(pasta), covers_only=True, force_covers=True),
                    directory=str(pasta),
                    settings=settings,
                    api=_ApiFalsa(),
                    buscador_capa=buscador,
                    journal_base=str(pasta / "cfg"),
                )
            )
            == 0
        )
        lidas = ler_tags(caminho)
        assert "TIDAL_ALBUM_URL" not in lidas, nome
        assert not [v for k, v in lidas.items() if "ÁLBUM" in k], nome
        assert any("tidal.com/track/123" in v[0] for v in lidas.values() if v), nome


def test_undo_preserva_link_so_em_tag_mp3_m4a(tmp_path, monkeypatch):
    """Devin #192: undo não apaga TIDAL_TRACK_URL gravada só em tag
    (TXXX/freeform) em MP3/M4A."""
    from tidal_dl.apple import links as apple_links

    monkeypatch.setattr(apple_links, "linhas_para", lambda album_id, item, comentario=None: [])

    async def buscador(album, track):
        return _png_capa(), "Apple/iTunes", None

    for nome, fabrica in (("a.mp3", _mp3), ("b.m4a", _m4a)):
        pasta = tmp_path / nome.split(".")[0]
        pasta.mkdir()
        caminho = fabrica(pasta / nome)
        gravar_tags(
            caminho,
            {
                "TITLE": TITULO,
                "TITLESORT": TITULO,
                "TIDALTRACKID": "123",
                "TIDAL_TRACK_URL": "https://tidal.com/track/123",
            },
            opcoes=OpcoesTags(aplicar_link_tags=False),
            vocabulario=md.vocabulario_tidal(),
        )
        cfg = str(pasta / "cfg")
        assert (
            asyncio.run(
                cmd_tags(
                    _args(DIR=str(pasta), covers_only=True, force_covers=True),
                    directory=str(pasta),
                    settings=TidalDLSettings(),
                    api=_ApiFalsa(),
                    buscador_capa=buscador,
                    journal_base=cfg,
                )
            )
            == 0
        )
        assert (
            asyncio.run(cmd_tags(_args(DIR=str(pasta), undo="last"), directory=str(pasta), journal_base=cfg))
            == 0
        )
        lidas = ler_tags(caminho)
        assert any("tidal.com/track/123" in v[0] for v in lidas.values() if v), nome
