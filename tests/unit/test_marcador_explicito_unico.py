"""Marcador 🅴 único, último token em toda saída (nunca [E] novo).

Explícita leva exatamente um 🅴 final em filename/TITLE/TITLESORT
(álbum, faixa, playlist, multi-disco e vídeo); limpa não mantém
🅴/[E] da API. Organize idempotente sem perder com só RATING/só
TITLE; tags online renomeia só o marcador com proteções, dry-run e
undo; offline reconcilia sem inventar nem rebaixar. Existente sem
marcador só é adotado com prova forte de ID/ISRC.
"""

import asyncio
import os
import pathlib
import struct
from types import SimpleNamespace

import pytest
from ultra_core.tags import gravar_tags, ler_tags

from tidal_dl.api.models import Album, Artist, Track, Video
from tidal_dl.auxiliares.marcador_explicito import (
    evidencia_explicita,
    mesmo_stem_sem_marcador,
    renomear_so_marcador,
    stem_com_marcador,
    titulo_com_marcador,
    titulo_versao_canonico,
)
from tidal_dl.biblioteca.identidade import agrupar_versoes, chave_texto, separar_titulo
from tidal_dl.biblioteca.library_organizer import _destination, metadata_for_file
from tidal_dl.configuracao.settings import TidalDLSettings
from tidal_dl.downloads.downloader import Downloader
from tidal_dl.tags.metadata import build_tags, gravar_tags_com_ordenacao, tag_video_file, vocabulario_tidal
from tidal_dl.tags.retro_journal import undo
from tidal_dl.tags.tags_cmd import _dicionario_da_api, _dicionario_normalizacao, cmd_tags, processar_arquivo


def _album(**kw):
    return Album(id=10, title=kw.pop("title", "Alb"), artist=Artist(name="Ana"), number_of_tracks=2, **kw)


def _track(**kw):
    return Track(
        id=kw.pop("id", 99),
        title=kw.pop("title", "Song"),
        artist=Artist(name="Ana"),
        artists=[Artist(name="Ana", type="MAIN")],
        album_id=10,
        track_number=2,
        volume_number=kw.pop("volume_number", 1),
        **kw,
    )


def _dl(tmp_path, **settings):
    dl = Downloader.__new__(Downloader)
    dl.settings = TidalDLSettings(directory=str(tmp_path), **settings)
    return dl


def _flac(caminho, tags=None):
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    if tags:
        gravar_tags(str(caminho), tags, vocabulario=vocabulario_tidal())
        # Existente como veio de outro programa: o gravar_tags do
        # núcleo novo canonicaliza (TITLE Song + RATING=Explicit
        # nascia Song 🅴 e o undo não tinha o que restaurar).
        from mutagen.flac import FLAC

        audio = FLAC(str(caminho))
        for chave, valor in tags.items():
            audio[chave] = valor if isinstance(valor, list) else [str(valor)]
        audio.save()
    return str(caminho)


def _m4a(caminho, tags=None):
    def box(tipo, payload):
        return struct.pack(">I", 8 + len(payload)) + tipo + payload

    caminho.write_bytes(box(b"ftyp", b"M4A \x00\x00\x00\x00M4A mp42") + box(b"moov", b""))
    if tags:
        gravar_tags(str(caminho), tags, vocabulario=vocabulario_tidal())
    return str(caminho)


# ---------------------------------------------------------------- helper
@pytest.mark.parametrize(
    "titulo,explicito,esperado",
    [
        ("Song", True, "Song 🅴"),
        ("Song 🅴", True, "Song 🅴"),
        ("Song 🅴 🅴", True, "Song 🅴"),
        ("Song [E]", True, "Song 🅴"),
        ("Song [E] 🅴", False, "Song"),
        ("Song 🅴", False, "Song"),
        ("Song", False, "Song"),
        ("Song [E] [E]", None, "Song 🅴"),
        ("Song", None, "Song"),
        ("", True, ""),
        ("Song🅴Y", True, "Song Y 🅴"),  # núcleo remove em qualquer posição
    ],
)
def test_titulo_com_marcador(titulo, explicito, esperado):
    assert titulo_com_marcador(titulo, explicito) == esperado


def test_titulo_versao_canonico():
    assert titulo_versao_canonico("Song 🅴", "Live", True) == "Song (Live) 🅴"
    assert titulo_versao_canonico("Song 🅴 (Live)", "Live", True) == "Song (Live) 🅴"
    assert titulo_versao_canonico("Song [E]", "Live 🅴", False) == "Song (Live)"


def test_stem_e_evidencia():
    assert stem_com_marcador("Ana - Song 🅴 (Alb) [99]", True) == "Ana - Song (Alb) [99] 🅴"
    assert stem_com_marcador("01. Song 🅴", False) == "01. Song"
    assert stem_com_marcador("01. Song", None) == "01. Song"
    assert mesmo_stem_sem_marcador("01. Song", "01. Song 🅴")
    assert evidencia_explicita({"RATING": ["Explicit"]}) is True
    assert evidencia_explicita({"TITLE": ["Song 🅴"]}) is True
    assert evidencia_explicita({"TITLE": ["Song 🅴"], "EXPLICIT": ["0"]}) is True  # nunca rebaixa
    assert evidencia_explicita({"ITUNESADVISORY": ["2"]}) is False
    assert evidencia_explicita({"RATING": ["5"]}) is None  # nota alheia não inventa
    assert evidencia_explicita({}) is None


def test_renomear_protecoes(tmp_path):
    origem = tmp_path / "01. Song.flac"
    origem.write_bytes(b"x")
    (tmp_path / "01. Song.lrc").write_text("letra", encoding="utf-8")
    destino, relacionados, motivo = renomear_so_marcador(str(origem), True, dry_run=True)
    assert destino.endswith("01. Song 🅴.flac") and origem.exists() and not motivo
    destino, relacionados, motivo = renomear_so_marcador(str(origem), True)
    assert os.path.isfile(destino) and (tmp_path / "01. Song 🅴.lrc").is_file()
    # Destino ocupado recusa sem mover nada.
    outra = tmp_path / "02. Song.flac"
    outra.write_bytes(b"y")
    (tmp_path / "02. Song 🅴.flac").write_bytes(b"z")
    destino, _rel, motivo = renomear_so_marcador(str(outra), True)
    assert destino is None and "já existe" in motivo and outra.exists()


# ---------------------------------------------------------------- filename
def test_track_basename_album_e_template_antigo(tmp_path):
    dl = _dl(tmp_path)
    assert dl.track_basename(_track(explicit=True), _album(), multi_disc=False) == "02. Song 🅴"
    assert (
        dl.track_basename(_track(title="Song [E]", explicit=True), _album(), multi_disc=False) == "02. Song 🅴"
    )
    assert dl.track_basename(_track(title="Song 🅴", explicit=False), _album(), multi_disc=False) == "02. Song"
    # Template salvo antigo sem {explicit} não perde o marcador.
    dl_antigo = _dl(tmp_path, track_format="{track_number}. {track_title_base}")
    assert dl_antigo.track_basename(_track(explicit=True), _album(), multi_disc=False) == "02. Song 🅴"
    # Template com {track_title} + {explicit} não soma dois.
    dl_dois = _dl(tmp_path, track_format="{track_number}. {track_title} {explicit}")
    assert dl_dois.track_basename(_track(explicit=True), _album(), multi_disc=False) == "02. Song 🅴"


def test_multi_disco_padrao_e_one_dir(tmp_path):
    assert "{explicit}" in TidalDLSettings().multiple_disc_track_format
    dl = _dl(tmp_path, multiple_disc_one_dir=True)
    track = _track(explicit=True, volume_number=2)
    assert dl.track_basename(track, _album(number_of_volumes=2), multi_disc=True) == "02.02 - Song 🅴"
    # Subpasta CD: nome normal pelo track_format, marcador idem.
    dl_cd = _dl(tmp_path)
    assert dl_cd.track_basename(track, _album(number_of_volumes=2), multi_disc=True) == "02. Song 🅴"


def test_playlist_e_m3u_e_video(tmp_path):
    # Playlist: stem garantido (o template do núcleo não tem {explicit}).
    from ultra_core.biblioteca.nomes import nome_faixa_playlist

    base = stem_com_marcador(
        nome_faixa_playlist({"artist": "Ana", "track_title": "Song 🅴", "explicit": True}), True
    )
    assert base == "Ana - Song 🅴"
    # .m3u8 EXTINF com um marcador só; limpa sem.
    dl = _dl(tmp_path)
    caminho = Downloader.escrever_m3u8(
        str(tmp_path),
        "Mix",
        [(_track(title="Song [E]", explicit=True), str(tmp_path / "a.flac"))],
    )
    assert "Ana - Song 🅴" in pathlib.Path(caminho).read_text(encoding="utf-8")
    video = Video(
        id=7, title="Clipe [E]", artist=Artist(name="Ana"), explicit=True, release_date="2020-01-01"
    )
    assert dl.video_filename(video) == "Ana - Clipe (2020) [TIDAL ID 7] 🅴"
    video_limpo = Video(id=7, title="Clipe 🅴", artist=Artist(name="Ana"), explicit=False)
    assert "🅴" not in dl.video_filename(video_limpo)


# ---------------------------------------------------------------- TITLE/advisory
def test_build_tags_title_album_advisory():
    tags = build_tags(_track(title="Song [E] 🅴", explicit=True), _album(title="Alb 🅴"))
    assert tags["TITLE"] == tags["TITLESORT"] == "Song 🅴"
    assert tags["ALBUM"] == tags["ALBUMSORT"] == "Alb"
    assert tags["ITUNESADVISORY"] == tags["EXPLICIT"] == "1" and tags["RATING"] == "Explicit"
    limpa = build_tags(_track(title="Song 🅴", explicit=False), _album())
    assert limpa["TITLE"] == limpa["TITLESORT"] == "Song"
    assert "ITUNESADVISORY" not in limpa and "EXPLICIT" not in limpa and "RATING" not in limpa
    # no_explicit_tag tira só o advisory, nunca o marcador do TITLE.
    sem_adv = build_tags(_track(explicit=True), _album(), settings=TidalDLSettings(no_explicit_tag=True))
    assert sem_adv["TITLE"] == "Song 🅴" and "EXPLICIT" not in sem_adv


def test_video_tags_rtng_limpo(tmp_path):
    caminho = _m4a(tmp_path / "v.mp4")
    video = Video(id=7, title="Clipe [E]", artist=Artist(name="Ana"), explicit=False)
    tag_video_file(caminho, video, album=_album(title="Alb 🅴"))
    from mutagen.mp4 import MP4

    audio = MP4(caminho)
    assert audio["\xa9nam"] == ["Clipe"] and audio["sonm"] == ["Clipe"]
    assert audio["\xa9alb"] == ["Alb"] and audio["soal"] == ["Alb"]
    assert list(audio["rtng"]) == [0]


def test_m4a_advisory_zero_nao_vira_um(tmp_path):
    caminho = _m4a(tmp_path / "a.m4a", {"TITLE": "Song", "ITUNESADVISORY": "1"})
    gravar_tags_com_ordenacao(
        caminho, {"TITLE": "Song", "ITUNESADVISORY": "0"}, vocabulario=vocabulario_tidal()
    )
    assert ler_tags(caminho, vocabulario_tidal())["ITUNESADVISORY"] == ["0"]
    gravar_tags_com_ordenacao(
        caminho, {"TITLE": "Song", "ITUNESADVISORY": "2"}, vocabulario=vocabulario_tidal()
    )
    assert ler_tags(caminho, vocabulario_tidal())["ITUNESADVISORY"] == ["2"]


# ---------------------------------------------------------------- organize
@pytest.mark.parametrize(
    "tags,nome",
    [
        ({"TITLE": "Song", "RATING": "Explicit"}, "01. Song.flac"),
        ({"TITLE": "Song 🅴"}, "01. Song.flac"),
        ({"TITLE": "Song", "EXPLICIT": "1"}, "01. Song.flac"),
        ({"TITLE": "Song [E] 🅴"}, "01. Song [E] 🅴.flac"),
    ],
)
def test_organize_nao_perde_marcador(tmp_path, tags, nome):
    caminho = _flac(tmp_path / nome, {"ARTIST": "Ana", "ALBUM": "Alb", "TRACKNUMBER": "1", **tags})
    attrs = metadata_for_file(caminho)
    destino, _pasta = _destination(
        str(tmp_path),
        caminho,
        attrs,
        "{album_artist} - {album_title}",
        "{track_number}. {track_title_base} {explicit}",
    )
    assert os.path.basename(destino) == "01. Song 🅴.flac"
    # Idempotente: destino já canônico não muda de novo.
    caminho2 = _flac(
        tmp_path / "01. Song 🅴.flac", {"ARTIST": "Ana", "ALBUM": "Alb", "TRACKNUMBER": "1", **tags}
    )
    attrs2 = metadata_for_file(caminho2)
    destino2, _ = _destination(
        str(tmp_path),
        caminho2,
        attrs2,
        "{album_artist} - {album_title}",
        "{track_number}. {track_title_base}",
    )
    assert os.path.basename(destino2) == "01. Song 🅴.flac"


def test_organize_limpa_com_evidencia(tmp_path):
    caminho = _flac(
        tmp_path / "01. Song 🅴.flac",
        {"TITLE": "Song", "ARTIST": "Ana", "ALBUM": "Alb", "TRACKNUMBER": "1", "ITUNESADVISORY": "2"},
    )
    attrs = metadata_for_file(caminho)
    destino, _ = _destination(
        str(tmp_path),
        caminho,
        attrs,
        "{album_artist} - {album_title}",
        "{track_number}. {track_title_base} {explicit}",
    )
    assert os.path.basename(destino) == "01. Song.flac"


# ---------------------------------------------------------------- tags offline
def test_offline_reconcilia_sem_inventar():
    dic = _dicionario_normalizacao({"TITLE": ["Song"], "RATING": ["Explicit"], "ALBUM": ["Alb 🅴"]})
    assert dic["TITLE"] == ["Song 🅴"] and dic["TITLESORT"] == "Song 🅴"
    assert dic["ALBUM"] == ["Alb"] and dic["ALBUMSORT"] == "Alb"
    assert dic["EXPLICIT"] == dic["ITUNESADVISORY"] == "1" and dic["RATING"] == "Explicit"
    # Sem evidência: nada inventado.
    dic2 = _dicionario_normalizacao({"TITLE": ["Song"]})
    assert dic2["TITLE"] == ["Song"] and "EXPLICIT" not in dic2
    # Limpa com evidência perde o marcador; explícito vence limpo.
    dic3 = _dicionario_normalizacao({"TITLE": ["Song 🅴"], "ITUNESADVISORY": ["2"]})
    assert dic3["TITLE"] == ["Song 🅴"]  # marcador presente nunca rebaixa offline


def test_tags_offline_renomeia_e_idempotente(tmp_path):
    caminho = _flac(
        tmp_path / "01. Song.flac",
        {"TITLE": "Song", "ARTIST": "Ana", "ALBUM": "Alb", "RATING": "Explicit"},
    )
    (tmp_path / "lista.m3u8").write_text("#EXTM3U\n01. Song.flac\n", encoding="utf-8")
    seco = processar_arquivo(caminho, dry_run=True, settings=TidalDLSettings())
    assert seco.renomeado_para.endswith("01. Song 🅴.flac") and os.path.isfile(caminho)
    resultado = processar_arquivo(caminho, settings=TidalDLSettings())
    assert resultado.path.endswith("01. Song 🅴.flac") and os.path.isfile(resultado.path)
    assert "01. Song 🅴.flac" in (tmp_path / "lista.m3u8").read_text(encoding="utf-8")
    tags = ler_tags(resultado.path, vocabulario_tidal())
    assert tags["TITLE"] == ["Song 🅴"] and tags["EXPLICIT"] == ["1"]
    de_novo = processar_arquivo(resultado.path, dry_run=True, settings=TidalDLSettings())
    assert de_novo.mudancas == [] and not de_novo.renomeado_para


def test_tags_online_dicionario_limpa_remove_advisory():
    antes = {"TITLE": ["Song 🅴"], "EXPLICIT": ["1"], "ITUNESADVISORY": ["1"], "RATING": ["Explicit"]}
    dic, remover = _dicionario_da_api(antes, _track(title="Song 🅴", explicit=False), _album(), ".flac")
    assert dic["TITLE"] == "Song"
    assert {"EXPLICIT", "ITUNESADVISORY", "RATING"} <= set(remover)


def test_cmd_tags_offline_undo_restaura_nome_e_playlist(tmp_path):
    raiz = tmp_path / "musica"
    raiz.mkdir()
    caminho = _flac(
        raiz / "01. Song.flac",
        {"TITLE": "Song", "ARTIST": "Ana", "ALBUM": "Alb", "RATING": "Explicit"},
    )
    (raiz / "lista.m3u8").write_text("#EXTM3U\n01. Song.flac\n", encoding="utf-8")
    args = SimpleNamespace(
        DIR=str(raiz),
        offline=True,
        dry_run=False,
        json=True,
        atalho=False,
        covers_only=False,
        tags_only=True,
        force_tags=True,
    )
    codigo = asyncio.run(
        cmd_tags(args, directory=str(raiz), settings=TidalDLSettings(), journal_base=str(tmp_path / "cfg"))
    )
    assert codigo == 0
    assert (raiz / "01. Song 🅴.flac").is_file()
    assert "01. Song 🅴.flac" in (raiz / "lista.m3u8").read_text(encoding="utf-8")
    resultado = undo(str(tmp_path / "cfg"), "tags")
    assert resultado and resultado["restored"] == 1
    assert os.path.isfile(caminho) and not (raiz / "01. Song 🅴.flac").exists()
    assert (raiz / "lista.m3u8").read_text(encoding="utf-8") == "#EXTM3U\n01. Song.flac\n"
    assert ler_tags(caminho, vocabulario_tidal())["TITLE"] == ["Song"]


# ---------------------------------------------------------------- existente/dedup
def test_existente_variante_so_com_prova(tmp_path):
    dl = _dl(tmp_path)
    caminho = _flac(
        tmp_path / "02. Song.flac",
        {"TITLE": "Song 🅴", "TIDALTRACKID": "99", "ISRC": "USRC12345678"},
    )
    # Sem marcador no nome, com prova de ID: adota, não duplica.
    assert dl._existing(str(tmp_path), "02. Song 🅴", 99) == caminho
    # ID gravado divergente barra o ISRC: outra edição da mesma
    # gravação não é adotada nem substituída pelo --force (Devin).
    assert dl._existing(str(tmp_path), "02. Song 🅴", 111, "USRC12345678") is None
    assert dl._existing(str(tmp_path), "02. Song 🅴", 111, "USRC99999999") is None
    # Sem ID gravado, ISRC válido igual prova.
    sem_id = _flac(tmp_path / "03. Outra.flac", {"TITLE": "Outra 🅴", "ISRC": "USRC12345678"})
    assert dl._existing(str(tmp_path), "03. Outra 🅴", 111, "USRC12345678") == sem_id
    assert dl._existing(str(tmp_path), "02. Song 🅴") is None  # sem prova não adota variante


def test_dedup_ignora_marcador():
    assert chave_texto("Song 🅴") == chave_texto("Song [E]") == chave_texto("Song")
    base, marcas = separar_titulo("Song 🅴")
    assert base == "Song" and "explícita" in marcas
    from tidal_dl.biblioteca.identidade import LeituraFaixa

    grupos = agrupar_versoes(
        [
            LeituraFaixa("a.flac", "USRC12345678", "Song 🅴", "Ana"),
            LeituraFaixa("b.flac", "USRC87654321", "Song", "Ana"),
        ]
    )
    assert len(grupos) == 1 and len(grupos[0]["versoes"]) == 2


def test_cmd_tags_online_renomeia_limpa_e_explicita(tmp_path):
    class ApiFalsa:
        def __init__(self, track, album):
            self._track, self._album = track, album

        async def get_track(self, track_id):
            return self._track

        async def get_album(self, album_id):
            return self._album

        async def get_album_tracks(self, album_id):
            return [self._track]

    for explicit, nome_antes, nome_depois in [
        (True, "01. Song.flac", "01. Song 🅴.flac"),
        (False, "01. Song 🅴.flac", "01. Song.flac"),
    ]:
        raiz = tmp_path / ("exp" if explicit else "limpa")
        raiz.mkdir()
        _flac(
            raiz / nome_antes,
            {
                "TITLE": "Song 🅴" if not explicit else "Song",
                "ARTIST": "Ana",
                "ALBUM": "Alb",
                "TIDALTRACKID": "99",
                "TIDALALBUMID": "10",
                **({"EXPLICIT": "1", "RATING": "Explicit"} if not explicit else {}),
            },
        )
        args = SimpleNamespace(
            DIR=str(raiz),
            offline=False,
            dry_run=False,
            json=True,
            atalho=False,
            covers_only=False,
            tags_only=True,
            force_tags=True,
        )
        api = ApiFalsa(_track(title="Song 🅴", explicit=explicit), _album())
        codigo = asyncio.run(
            cmd_tags(
                args,
                directory=str(raiz),
                settings=TidalDLSettings(),
                api=api,
                journal_base=str(tmp_path / f"cfg-{explicit}"),
            )
        )
        assert codigo == 0
        assert (raiz / nome_depois).is_file() and not (raiz / nome_antes).exists()
        tags = ler_tags(str(raiz / nome_depois), vocabulario_tidal())
        assert tags["TITLE"] == ["Song 🅴" if explicit else "Song"]
        if explicit:
            assert tags["EXPLICIT"] == ["1"]
        else:
            assert "EXPLICIT" not in tags and "RATING" not in tags


def _args_tags_offline(raiz):
    return SimpleNamespace(
        DIR=str(raiz),
        offline=True,
        dry_run=False,
        json=True,
        atalho=False,
        covers_only=False,
        tags_only=True,
        force_tags=True,
    )


def test_undo_preserva_edicao_posterior_da_playlist(tmp_path):
    raiz = tmp_path / "musica"
    raiz.mkdir()
    _flac(raiz / "01. Song.flac", {"TITLE": "Song", "ARTIST": "Ana", "ALBUM": "Alb", "RATING": "Explicit"})
    (raiz / "lista.m3u8").write_text("#EXTM3U\n01. Song.flac\n", encoding="utf-8")
    asyncio.run(
        cmd_tags(
            _args_tags_offline(raiz),
            directory=str(raiz),
            settings=TidalDLSettings(),
            journal_base=str(tmp_path / "cfg"),
        )
    )
    # Usuário edita a playlist depois do tags: undo não apaga a edição.
    (raiz / "lista.m3u8").write_text("#EXTM3U\n01. Song 🅴.flac\noutra.flac\n", encoding="utf-8")
    resultado = undo(str(tmp_path / "cfg"), "tags")
    assert resultado and resultado["restored"] == 1
    assert (raiz / "lista.m3u8").read_text(encoding="utf-8") == "#EXTM3U\n01. Song.flac\noutra.flac\n"


def test_undo_destino_ocupado_nao_altera_tags(tmp_path):
    raiz = tmp_path / "musica"
    raiz.mkdir()
    _flac(raiz / "01. Song.flac", {"TITLE": "Song", "ARTIST": "Ana", "ALBUM": "Alb", "RATING": "Explicit"})
    asyncio.run(
        cmd_tags(
            _args_tags_offline(raiz),
            directory=str(raiz),
            settings=TidalDLSettings(),
            journal_base=str(tmp_path / "cfg"),
        )
    )
    renomeado = raiz / "01. Song 🅴.flac"
    assert renomeado.is_file()
    (raiz / "01. Song.flac").write_bytes(b"ocupado")
    resultado = undo(str(tmp_path / "cfg"), "tags")
    assert resultado and resultado["errors"] == 1 and resultado["restored"] == 0
    # Preflight recusou antes de tocar nas tags: nada meio restaurado.
    assert ler_tags(str(renomeado), vocabulario_tidal())["TITLE"] == ["Song 🅴"]


def test_tags_reaponta_playlist_as_albums(tmp_path):
    album = tmp_path / "Ana" / "Alb"
    album.mkdir(parents=True)
    lista = tmp_path / "Playlist" / "Minha"
    lista.mkdir(parents=True)
    _flac(album / "01. Song.flac", {"TITLE": "Song", "ARTIST": "Ana", "ALBUM": "Alb", "RATING": "Explicit"})
    (lista / "Minha.m3u8").write_text("#EXTM3U\n../../Ana/Alb/01. Song.flac\n", encoding="utf-8")
    resultado = processar_arquivo(str(album / "01. Song.flac"), settings=TidalDLSettings())
    assert resultado.path.endswith("01. Song 🅴.flac")
    assert "../../Ana/Alb/01. Song 🅴.flac" in (lista / "Minha.m3u8").read_text(encoding="utf-8")


def test_renomeios_paralelos_mesma_playlist(tmp_path):
    import threading

    from tidal_dl.tags.tags_cmd import _renomear_marcador_tags

    for numero in (1, 2):
        _flac(
            tmp_path / f"0{numero}. Song{numero}.flac",
            {"TITLE": f"Song{numero}", "ARTIST": "Ana", "ALBUM": "Alb", "RATING": "Explicit"},
        )
    (tmp_path / "lista.m3u8").write_text("#EXTM3U\n01. Song1.flac\n02. Song2.flac\n", encoding="utf-8")
    fios = [
        threading.Thread(
            target=_renomear_marcador_tags,
            args=(str(tmp_path / f"0{numero}. Song{numero}.flac"), True),
            kwargs={"dry_run": False},
        )
        for numero in (1, 2)
    ]
    for fio in fios:
        fio.start()
    for fio in fios:
        fio.join()
    texto = (tmp_path / "lista.m3u8").read_text(encoding="utf-8")
    assert "01. Song1 🅴.flac" in texto and "02. Song2 🅴.flac" in texto


def test_falha_reapontar_preserva_playlist_e_nome(tmp_path, monkeypatch):
    from tidal_dl.tags import tags_cmd as tags_mod

    _flac(
        tmp_path / "01. Song.flac",
        {"TITLE": "Song", "ARTIST": "Ana", "ALBUM": "Alb", "RATING": "Explicit"},
    )
    original = "#EXTM3U\n01. Song.flac\n"
    (tmp_path / "lista.m3u8").write_text(original, encoding="utf-8")
    real_replace = os.replace

    def replace_falha(origem, destino):
        if str(destino).endswith(".m3u8"):
            raise OSError("sem espaço")
        return real_replace(origem, destino)

    monkeypatch.setattr(tags_mod.os, "replace", replace_falha)
    destino, motivo, _rel, _playlists = tags_mod._renomear_marcador_tags(
        str(tmp_path / "01. Song.flac"), True, dry_run=False
    )
    assert not destino and "desfeita" in motivo
    assert (tmp_path / "01. Song.flac").is_file()
    assert not (tmp_path / "01. Song 🅴.flac").exists()
    assert (tmp_path / "lista.m3u8").read_text(encoding="utf-8") == original


def test_duas_playlists_falha_numa_reverte_outra(tmp_path, monkeypatch):
    from tidal_dl.tags import tags_cmd as tags_mod

    _flac(
        tmp_path / "01. Song.flac",
        {"TITLE": "Song", "ARTIST": "Ana", "ALBUM": "Alb", "RATING": "Explicit"},
    )
    original = "#EXTM3U\n01. Song.flac\n"
    (tmp_path / "a.m3u8").write_text(original, encoding="utf-8")
    (tmp_path / "b.m3u8").write_text(original, encoding="utf-8")
    real_replace = os.replace

    def replace_falha(origem, destino):
        if str(destino).endswith("b.m3u8"):
            raise OSError("sem espaço")
        return real_replace(origem, destino)

    monkeypatch.setattr(tags_mod.os, "replace", replace_falha)
    destino, motivo, _rel, _playlists = tags_mod._renomear_marcador_tags(
        str(tmp_path / "01. Song.flac"), True, dry_run=False
    )
    assert not destino and "desfeita" in motivo
    assert (tmp_path / "01. Song.flac").is_file()
    # A já publicada voltou ao original: nenhuma referência quebrada.
    assert (tmp_path / "a.m3u8").read_text(encoding="utf-8") == original
    assert (tmp_path / "b.m3u8").read_text(encoding="utf-8") == original


@pytest.mark.skipif(os.name != "posix", reason="modo POSIX")
def test_playlist_preserva_modo_no_reapontar_e_undo(tmp_path):
    import stat as stat_mod

    raiz = tmp_path / "musica"
    raiz.mkdir()
    _flac(raiz / "01. Song.flac", {"TITLE": "Song", "ARTIST": "Ana", "ALBUM": "Alb", "RATING": "Explicit"})
    lista = raiz / "lista.m3u8"
    lista.write_text("#EXTM3U\n01. Song.flac\n", encoding="utf-8")
    os.chmod(lista, 0o664)
    asyncio.run(
        cmd_tags(
            _args_tags_offline(raiz),
            directory=str(raiz),
            settings=TidalDLSettings(),
            journal_base=str(tmp_path / "cfg"),
        )
    )
    assert stat_mod.S_IMODE(os.stat(lista).st_mode) == 0o664
    resultado = undo(str(tmp_path / "cfg"), "tags")
    assert resultado and resultado["restored"] == 1
    assert stat_mod.S_IMODE(os.stat(lista).st_mode) == 0o664


def test_undo_sem_preparar_playlist_nao_toca_nada(tmp_path, monkeypatch):
    from tidal_dl.auxiliares import marcador_explicito as marcador_mod

    raiz = tmp_path / "musica"
    raiz.mkdir()
    _flac(raiz / "01. Song.flac", {"TITLE": "Song", "ARTIST": "Ana", "ALBUM": "Alb", "RATING": "Explicit"})
    (raiz / "lista.m3u8").write_text("#EXTM3U\n01. Song.flac\n", encoding="utf-8")
    asyncio.run(
        cmd_tags(
            _args_tags_offline(raiz),
            directory=str(raiz),
            settings=TidalDLSettings(),
            journal_base=str(tmp_path / "cfg"),
        )
    )
    renomeado = raiz / "01. Song 🅴.flac"
    assert renomeado.is_file()

    def preparar_falha(caminho, conteudo):
        raise OSError("pasta sem escrita")

    monkeypatch.setattr(marcador_mod, "preparar_temporario", preparar_falha)
    resultado = undo(str(tmp_path / "cfg"), "tags")
    assert resultado and resultado["errors"] == 1 and resultado["restored"] == 0
    # Nada tocado: nome e tags seguem os do tags, retry continua válido.
    assert renomeado.is_file() and not (raiz / "01. Song.flac").exists()
    assert ler_tags(str(renomeado), vocabulario_tidal())["TITLE"] == ["Song 🅴"]
    assert "01. Song 🅴.flac" in (raiz / "lista.m3u8").read_text(encoding="utf-8")


def test_helper_ramos_sem_evidencia_e_vazios(tmp_path):
    from tidal_dl.auxiliares.marcador_explicito import (
        caminho_com_marcador,
        gravar_atomico,
        normalizar_isrc,
        preparar_temporario,
        renomear_para_destino,
        sem_marcadores,
        tem_marcador_final,
    )

    assert sem_marcadores("Ana - Song 🅴 (Alb) [99]") == "Ana - Song (Alb) [99]"
    assert tem_marcador_final("Song [E]") and not tem_marcador_final("Song")
    assert stem_com_marcador("", True) == ""
    assert stem_com_marcador("Song", None) == "Song"
    assert stem_com_marcador("🅴", True) == "🅴"
    assert titulo_com_marcador("", True) == ""
    assert titulo_com_marcador("🅴", None) == "🅴"
    assert titulo_versao_canonico("", "Live", True) == "(Live) 🅴"
    assert caminho_com_marcador("Song.flac", True) == "Song 🅴.flac"
    assert normalizar_isrc("us-rc1-23-45678") == "USRC12345678"
    assert evidencia_explicita({"RATING": "5"}) is None
    assert evidencia_explicita({"ITUNESADVISORY": "2"}) is False
    assert evidencia_explicita({"EXPLICIT": ["0"], "TITLE": ["Song 🅴"]}) is True
    assert evidencia_explicita({}) is None

    # Recusas da renomeação: destino fora, extensão outra, ausente,
    # stem vazio e nome longo demais -- arquivo fica como está.
    caminho = _flac(tmp_path / "01. Song.flac", {"TITLE": "Song"})
    assert renomear_para_destino(caminho, str(tmp_path / "outra" / "01. Song.flac"))[0] is None
    assert renomear_para_destino(caminho, str(tmp_path / "01. Song.mp3"))[0] is None
    assert renomear_para_destino(str(tmp_path / "nada.flac"), str(tmp_path / "nada 🅴.flac"))[0] is None
    assert renomear_para_destino(caminho, str(tmp_path / ".flac"))[0] is None
    longo = str(tmp_path / ("x" * 260 + ".flac"))
    assert renomear_para_destino(caminho, longo)[0] is None
    assert os.path.isfile(caminho)

    # Escrita atômica preserva conteúdo/modo e limpa o temporário.
    alvo = tmp_path / "lista.m3u8"
    alvo.write_text("antes\n", encoding="utf-8")
    gravar_atomico(str(alvo), b"depois\n")
    assert alvo.read_text(encoding="utf-8") == "depois\n"
    tmp = preparar_temporario(str(alvo), b"x\n")
    os.remove(tmp)
    assert not [n for n in os.listdir(tmp_path) if n.startswith(".~ultra_")]


def test_journal_empacotar_e_devolver_referencia(tmp_path):
    from tidal_dl.tags.retro_journal import _devolver_referencia_playlist, empacotar_playlists

    empacotadas = empacotar_playlists(
        [(str(tmp_path / "a.m3u8"), b"antes"), (str(tmp_path / "b.m3u8"), b"a", b"d")]
    )
    assert empacotadas[0]["depois"] is None and empacotadas[1]["depois"]
    assert (
        _devolver_referencia_playlist(
            b"#EXTM3U\noutra.flac\n",
            str(tmp_path / "a.m3u8"),
            str(tmp_path / "Song 🅴.flac"),
            str(tmp_path / "Song.flac"),
        )
        is None
    )
    assert (
        _devolver_referencia_playlist(b"x\n", str(tmp_path / "a.m3u8"), str(tmp_path / "Song.flac"), None)
        is None
    )


# ------------------------------------------------- último token/todas superfícies
def test_marcador_move_para_o_fim_e_colado_a_separador():
    assert titulo_com_marcador("Song [E] (Remix)", True) == "Song (Remix) 🅴"
    assert titulo_com_marcador("Song 🅴 (Remix)", None) == "Song (Remix) 🅴"
    assert titulo_com_marcador("Song [E] (Remix)", False) == "Song (Remix)"
    assert stem_com_marcador("02. Song 🅴-[US123]", True) == "02. Song-[US123] 🅴"
    assert stem_com_marcador("02. Song🅴_US123", True) == "02. Song_US123 🅴"
    assert stem_com_marcador("02. Song [E] [FLAC]", False) == "02. Song [FLAC]"
    # Evidência em qualquer posição do TITLE prova explícita.
    assert evidencia_explicita({"TITLE": "Song [E] (Remix)"}) is True


def test_template_customizado_sufixo_depois_do_explicit(tmp_path):
    faixa = _track(title="Song [E]", explicit=True, isrc="US123")
    for formato, esperado in [
        ("{track_number}. {track_title_base} {explicit} [{isrc}]", "02. Song [US123] 🅴"),
        ("{track_number}. {track_title}-[{isrc}]", "02. Song-[US123] 🅴"),
        ("{track_number}. {track_title}_{isrc}", "02. Song_US123 🅴"),
        ("{explicit} {track_number}. {track_title_base}", "02. Song 🅴"),
    ]:
        dl = _dl(tmp_path, track_format=formato)
        nome = dl.track_basename(faixa, _album(), multi_disc=False)
        assert nome == esperado, formato
        assert "[E]" not in nome and nome.count("🅴") == 1
    dl = _dl(tmp_path, track_format="{track_number}. {track_title_base} {explicit} [{isrc}]")
    limpa = dl.track_basename(
        _track(title="Song [E]", explicit=False, isrc="US123"), _album(), multi_disc=False
    )
    assert limpa == "02. Song [US123]"


def test_busca_e_exibicao_sem_e_legado():
    from tidal_dl.nucleo.core import TidalDL

    album_item = {
        "id": 10,
        "title": "Alb [E]",
        "explicit": True,
        "releaseDate": "2020-01-01",
        "artist": {"name": "Ana"},
        "audioQuality": "LOSSLESS",
    }
    _id, texto = TidalDL.describe("album", album_item)
    assert "Alb 🅴 (2020)" in texto and "[E]" not in texto
    opcao = TidalDL._search_option("album", album_item)
    assert opcao["meta"]["title"] == "Alb 🅴"
    faixa_item = {
        "id": 99,
        "title": "Song [E]",
        "version": "Live",
        "explicit": True,
        "artist": {"name": "Ana"},
        "album": {"title": "Alb [E]"},
        "duration": 61,
    }
    _id, texto = TidalDL.describe("track", faixa_item)
    assert "Song (Live) 🅴 · Alb" in texto and "[E]" not in texto
    opcao = TidalDL._search_option("track", faixa_item)
    assert opcao["meta"]["title"] == "Song (Live) 🅴" and opcao["meta"]["album"] == "Alb"
    limpa = dict(faixa_item, explicit=False)
    assert TidalDL._search_option("track", limpa)["meta"]["title"] == "Song (Live)"


def test_booklet_tracklist_sem_e_legado(tmp_path):
    dl = _dl(tmp_path)
    album = _album(title="Alb", explicit=True)
    faixas = [_track(title="Song [E]", explicit=True), _track(id=100, title="Clean 🅴", explicit=False)]
    assert dl._gerar_tracklist(album, faixas, str(tmp_path)) is True
    texto = (tmp_path / "Alb - Tracklist.txt").read_text(encoding="utf-8")
    assert "[E]" not in texto
    assert "ÁLBUM : Alb 🅴" in texto
    assert "Song 🅴" in texto and "Clean" in texto and "Clean 🅴" not in texto
    # Nome do booklet estável: sem marcador novo; legado vira 🅴 final.
    assert Downloader._nome_booklet(album) == "Alb"
    assert Downloader._nome_booklet(_album(title="Alb [E]", explicit=True)) == "Alb 🅴"
    assert Downloader._nome_booklet(_album(title="Alb [E]", explicit=False)) == "Alb"


def test_fila_atalho_e_letras_nome_exibicao():
    from tidal_dl.auxiliares.fila import _nome_da_resposta
    from tidal_dl.letras.lyrics_cmd import _nome_exibicao

    dados = {"title": "Song [E]", "version": "Live", "explicit": True, "artist": {"name": "Ana"}}
    assert _nome_da_resposta("track", dados) == "Ana — Song (Live) 🅴"
    assert _nome_da_resposta("track", dict(dados, explicit=False)) == "Ana — Song (Live)"
    info = SimpleNamespace(title="Song [E] (Remix)", artist="Ana", explicit=True)
    assert _nome_exibicao(info, "x.flac") == "Ana - Song (Remix) 🅴"
    info_limpa = SimpleNamespace(title="Song [E]", artist="Ana", explicit=False)
    assert _nome_exibicao(info_limpa, "x.flac") == "Ana - Song 🅴"


def test_inspect_exibicao_canonica():
    from tidal_dl.auxiliares.inspect_data import _campos, agrupar_tags

    tags = {"TITLE": "Song [E] (Remix)", "ALBUM": "Alb [E]", "TITLESORT": "Song [E] (Remix)", "EXPLICIT": "1"}
    campos = _campos(tags)
    assert campos["titulo"] == "Song (Remix) 🅴" and campos["album"] == "Alb"
    grupos = dict(agrupar_tags(campos, tags))
    outras = dict(grupos[[k for k in grupos if k.startswith("📝")][0]])
    assert outras["TITLESORT"] == "Song (Remix) 🅴"
    # Contradição (marcador no TITLE x advisory limpo): explícita
    # vence, nunca rebaixa; limpa sem marcador fica sem.
    assert _campos({"TITLE": "Song [E]", "ITUNESADVISORY": "2"})["titulo"] == "Song 🅴"
    assert _campos({"TITLE": "Song", "ITUNESADVISORY": "2"})["titulo"] == "Song"


def test_missing_placeholder_marcador_final_e_legado(tmp_path):
    from tidal_dl.downloads.downloader import criar_missing_placeholder, remover_missing_placeholder

    faixa = _track(title="Song [E]", explicit=True)
    criar_missing_placeholder(faixa, str(tmp_path), "indisponível")
    nomes = os.listdir(tmp_path)
    assert nomes == ["02. Song [INDISPONÍVEL] 🅴.missing.txt"]
    assert "[E]" not in pathlib.Path(tmp_path, nomes[0]).read_text(encoding="utf-8")
    assert remover_missing_placeholder(str(tmp_path), faixa) is True
    # Legado [E] no meio também é removido no retry.
    (tmp_path / "02. Song [E] [INDISPONÍVEL].missing.txt").write_text("x", encoding="utf-8")
    assert remover_missing_placeholder(str(tmp_path), faixa) is True
    assert os.listdir(tmp_path) == []


def test_organize_template_sufixo_e_titulo_legado(tmp_path):
    caminho = _flac(
        tmp_path / "02. Song [E] (Remix).flac",
        {
            "TITLE": "Song [E] (Remix)",
            "ALBUM": "Alb [E]",
            "ARTIST": "Ana",
            "ALBUMARTIST": "Ana",
            "TRACKNUMBER": "2",
            "ISRC": "US123",
            "RATING": "Explicit",
        },
    )
    attrs = metadata_for_file(caminho)
    assert attrs["track_title"] == "Song (Remix) 🅴" and attrs["album"] == "Alb"
    destino, _pasta = _destination(
        str(tmp_path),
        caminho,
        attrs,
        "{album_artist}/{album_title}",
        "{track_number}. {track_title_base} {explicit} [{isrc}]",
    )
    assert os.path.basename(destino) == "02. Song (Remix) [US123] 🅴.flac"


def test_sync_sem_tag_isrc_divergente_nao_casa_pelo_titulo(tmp_path):
    from tidal_dl.playlists.sync_playlist import _casar_sem_tag

    faixa = _track(title="Song [E]", version="Live", explicit=True, isrc="USAAA0100001")
    limpa = str(tmp_path / "Song (Live).flac")
    infos = {limpa: {"title": "Song (Live)", "artist": "Ana", "isrc": "USAAA0100002"}}
    assert _casar_sem_tag([limpa], {"99": faixa}, infos) == {}
    # Sem ISRC de um lado, o fallback título+artista continua valendo.
    infos[limpa]["isrc"] = ""
    assert _casar_sem_tag([limpa], {"99": faixa}, infos) == {"99": limpa}


def test_titulo_exibicao_de_duck_type_e_inspect_rtng():
    from tidal_dl.auxiliares.inspect_data import _campos
    from tidal_dl.auxiliares.marcador_explicito import titulo_exibicao_de

    assert titulo_exibicao_de(SimpleNamespace(full_title="Song [E] (Live)")) == "Song (Live) 🅴"
    assert titulo_exibicao_de(SimpleNamespace(title="Song", version="", explicit=True)) == "Song 🅴"
    assert titulo_exibicao_de(SimpleNamespace()) == ""
    campos = _campos({"TIT2": "Song", "rtng": "1", "TSOT": "Song"})
    assert campos["titulo"] == "Song 🅴"
