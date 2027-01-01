"""Paridade qobuz × tidal, lote 1: busca, tags, letra, cabeçalhos e miudezas.

Sem rede real: modelos puros, o Tidal falso de ``scenario.py`` e bancos
temporários. Cada frente do lote tem pelo menos um teste aqui.
"""

import asyncio
import json
import os
import struct
from pathlib import Path
from types import SimpleNamespace

from scenario import Scenario
from tidal_dl.commands import build_parser
from tidal_dl.core import TidalDL
from tidal_dl.downloader import (
    criar_missing_placeholder,
    remover_missing_placeholder,
    rotulo_destino,
    rotulo_tipo_lancamento,
)
from tidal_dl.library_db import LibraryDB
from tidal_dl.lyrics_cmd import _gravar_lrc, write_lyrics
from tidal_dl.models import Album, Stream, Track
from tidal_dl.settings import TidalDLSettings
from tidal_dl.tags_cmd import CAMPOS_DA_API, CAMPOS_NORMALIZADOS

from tidal_dl import cli, db, library_cmd, sentinel
from tidal_dl import core as core_mod
from tidal_dl import lyrics as ly
from tidal_dl import metadata as md


def run(coro):
    return asyncio.run(coro)


def _album(**kw):
    dados = {
        "id": 10,
        "title": "Alb",
        "artist": {"id": 1, "name": "The Beatles"},
        "artists": [{"id": 1, "name": "The Beatles", "type": "MAIN"}],
        "releaseDate": "2020-01-02",
        "numberOfTracks": 10,
        "numberOfVolumes": 1,
        "type": "ALBUM",
        "label": "Selo",
        "duration": 3661,
        "upc": "999",
        "url": "https://tidal.com/album/10",
    }
    dados.update(kw)
    return Album.from_dict(dados)


def _track(**kw):
    dados = {
        "id": 1,
        "title": "Song",
        "artist": {"id": 1, "name": "The Beatles"},
        "artists": [
            {"id": 1, "name": "The Beatles", "type": "MAIN"},
            {"id": 2, "name": "Tyler, The Creator", "type": "FEATURED"},
        ],
        "album": {"id": 10, "title": "Alb"},
        "trackNumber": 1,
        "volumeNumber": 1,
        "duration": 225,
        "explicit": False,
        "isrc": "BRXXX2000001",
        "url": "https://tidal.com/track/1",
    }
    dados.update(kw)
    return Track.from_dict(dados)


def _stream():
    return Stream(1, "LOSSLESS", "flac", ["u"])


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


# ---------------------------------------------------------------------------
# Prompt de busca: o TypeError reproduzido em runtime
# ---------------------------------------------------------------------------


def test_prompt_de_busca_fica_dentro_do_quadro_colorido(tmp_path, monkeypatch):
    monkeypatch.setattr(core_mod, "get_config_paths", lambda: {"config_path": str(tmp_path)})
    chamada = {}

    class SessaoFalsa:
        def __init__(self, history=None):
            self.history = history

        async def prompt_async(self, message, **kwargs):
            chamada["message"] = "".join(text for _style, text in message)
            chamada["kwargs"] = kwargs
            return "beatles"

    monkeypatch.setattr(core_mod, "PromptSession", SessaoFalsa)
    tidal = TidalDL.__new__(TidalDL)
    tidal.settings = SimpleNamespace(interactive_layout="auto", interactive_sort_date=False)

    async def busca(kind, query, limit=20, **kwargs):
        assert (kind, query) == ("album", "beatles")
        return [{"id": 10}]

    async def selecionar(title, kind, items):
        assert items == [{"id": 10}]
        return True

    tidal.search = busca
    tidal._select_and_download = selecionar
    assert run(tidal._interactive_search_loop("album")) is True
    assert "NOVA PESQUISA" in chamada["message"]
    assert "Buscando em: álbuns" in chamada["message"]
    assert chamada["kwargs"]["show_frame"] is True
    placeholder = "".join(text for _style, text in chamada["kwargs"]["placeholder"])
    assert placeholder == "O que você está procurando?"


# ---------------------------------------------------------------------------
# Tags deriváveis
# ---------------------------------------------------------------------------


def test_sort_names_com_artigo_e_nome_com_virgula():
    assert md.make_sort_name("The Beatles") == "Beatles, The"
    assert md.make_sort_name("Os Mutantes") == "Mutantes, Os"
    assert md.make_sort_name("L'Arc") == "Arc, L'"
    assert md.make_sort_name("ABBA") == "ABBA"
    tags = md.build_tags(_track(), _album(), _stream())
    # Nome estruturado: "Tyler, The Creator" não é quebrado na vírgula.
    assert tags["ARTISTSORT"] == "Beatles, The, Tyler, The Creator"
    assert tags["ALBUMARTISTSORT"] == "Beatles, The"


def test_releasetype_mediatype_e_compilation():
    tags = md.build_tags(_track(), _album(), _stream())
    assert tags["RELEASETYPE"] == "album" and tags["MEDIATYPE"] == "ALBUM"
    assert "COMPILATION" not in tags

    single = md.build_tags(_track(), _album(type="SINGLE", numberOfTracks=2), _stream())
    assert single["RELEASETYPE"] == "single" and single["MEDIATYPE"] == "SINGLE"

    # Palavra-chave vence o type cru, como na classificação da pasta.
    coletanea = md.build_tags(_track(), _album(title="Greatest Hits"), _stream())
    assert coletanea["RELEASETYPE"] == "compilation"
    assert coletanea["COMPILATION"] == "1"

    varios = _album(
        artist={"id": 9, "name": "Various Artists"},
        artists=[{"id": 9, "name": "Various Artists", "type": "MAIN"}],
    )
    assert md.build_tags(_track(), varios, _stream())["COMPILATION"] == "1"

    # Sem tipo reconhecido: RELEASETYPE some, nada é inventado.
    desconhecido = md.build_tags(_track(), _album(type="UNKNOWN", numberOfTracks=0, duration=0), _stream())
    assert "RELEASETYPE" not in desconhecido
    assert desconhecido["MEDIATYPE"] == "UNKNOWN"


def test_explicit_rating_e_cover_source():
    explicita = md.build_tags(_track(explicit=True), _album(), _stream(), cover=b"\xff\xd8\xffx")
    assert explicita["ITUNESADVISORY"] == "1"
    assert explicita["EXPLICIT"] == "1" and explicita["RATING"] == "Explicit"
    assert explicita["COVER_SOURCE"] == "Tidal"
    assert "Capa: Tidal" in explicita["COMMENT"]

    limpa = md.build_tags(_track(explicit=False), _album(), _stream())
    for chave in ("ITUNESADVISORY", "EXPLICIT", "RATING", "COVER_SOURCE"):
        assert chave not in limpa

    # Origem informada por quem buscou a capa (futura capa Apple, lote 4/5).
    outra = md.build_tags(
        _track(),
        _album(),
        _stream(),
        cover=b"\xff\xd8\xffx",
        cover_source="Apple/iTunes",
    )
    assert outra["COVER_SOURCE"] == "Apple/iTunes"
    assert "Capa: Apple/iTunes" in outra["COMMENT"]


def test_tags_cmd_conhece_os_campos_novos():
    da_api = {
        "ARTISTSORT",
        "ALBUMARTISTSORT",
        "RELEASETYPE",
        "COMPILATION",
        "EXPLICIT",
        "RATING",
        "MEDIATYPE",
    }
    assert da_api <= CAMPOS_DA_API
    # Capa/letra são preservadas no retroativo de tags: fora de CAMPOS_DA_API,
    # mas dentro da normalização local para não se perderem.
    preservados = {"COVER_SOURCE", "LYRICS_SOURCE", "LYRICS_LANG", "LYRICS_BILINGUAL"}
    assert not (preservados & CAMPOS_DA_API)
    assert preservados <= CAMPOS_NORMALIZADOS


# ---------------------------------------------------------------------------
# Letra completa
# ---------------------------------------------------------------------------


def test_tags_de_letra_sincronizada_bilingue_e_comment():
    tags = md.build_tags(
        _track(),
        _album(),
        _stream(),
        lyrics="la la",
        lyrics_synced="[00:01.00] la la",
        lyrics_source="Musixmatch",
        lyrics_language="en+pt",
        lyrics_bilingual=True,
    )
    assert tags["LYRICS_SOURCE"] == "Musixmatch"
    assert tags["LYRICS_LANG"] == "en+pt"
    assert tags["LYRICS_BILINGUAL"] == "1"
    assert "Letra: Musixmatch (sincronizada, bilíngue EN+PT)" in tags["COMMENT"]


def test_tags_de_letra_sem_idioma_conhecido_e_plana():
    sincronizada = md.build_tags(
        _track(),
        _album(),
        _stream(),
        lyrics="la",
        lyrics_synced="[00:01.00] la",
        lyrics_source="Tidal",
    )
    # Como Musixmatch/LRCLIB no qobuz: unknown na tag, fora do COMMENT.
    assert sincronizada["LYRICS_LANG"] == "unknown"
    assert sincronizada["LYRICS_BILINGUAL"] == "0"
    assert "Letra: Tidal (sincronizada)" in sincronizada["COMMENT"]

    plana = md.build_tags(
        _track(),
        _album(),
        _stream(),
        lyrics="la",
        lyrics_source="LRCLIB",
        lyrics_language="pt",
    )
    assert plana["LYRICS_LANG"] == "pt" and plana["LYRICS_BILINGUAL"] == "0"
    assert "Letra: LRCLIB (sem sincronia, PT)" in plana["COMMENT"]

    sem_fonte = md.build_tags(_track(), _album(), _stream(), lyrics="la")
    assert "LYRICS_SOURCE" not in sem_fonte
    assert "LYRICS_LANG" not in sem_fonte
    assert "LYRICS_BILINGUAL" not in sem_fonte


def test_normalizar_lrc_e_cabecalho_do_arquivo():
    bruto = "[00:01.5]  oi\n[01:02.05][01:03.250] tchau  \nlinha solta "
    assert ly.normalizar_lrc(bruto) == ("[00:01.500]oi\n[01:02.050][01:03.250]tchau\nlinha solta")
    assert ly.conteudo_arquivo_lrc(bruto, "Tidal", "unknown") == (
        "[by:Tidal]\n[la:unknown]\n[00:01.500]oi\n[01:02.050][01:03.250]tchau\nlinha solta"
    )
    assert ly.conteudo_arquivo_lrc("[00:01.00] oi", "Musixmatch", "en+pt").startswith(
        "[by:Musixmatch]\n[la:en+pt]\n[00:01.000]oi"
    )
    assert ly.linha_comentario_letra("X", synced=False, language="pt") == ("Letra: X (sem sincronia, PT)")


def test_lyrics_retroativo_grava_fonte_idioma_bilingue_e_lrc(tmp_path):
    from mutagen.flac import FLAC

    caminho = _flac_minimo(tmp_path / "a.flac")
    audio = FLAC(caminho)
    audio["COMMENT"] = ["Fonte: Tidal\nLetra: Velha (sincronizada)"]
    audio.save()
    write_lyrics(caminho, "la la", "[00:01.5] la la", "Musixmatch", "en+pt", True)
    lidas = FLAC(caminho)
    assert lidas["LYRICS_SOURCE"] == ["Musixmatch"]
    assert lidas["LYRICS_LANG"] == ["en+pt"]
    assert lidas["LYRICS_BILINGUAL"] == ["1"]
    comentario = lidas["COMMENT"][0]
    assert "Fonte: Tidal" in comentario
    assert "Letra: Musixmatch (sincronizada, bilíngue EN+PT)" in comentario
    assert "Velha" not in comentario

    lrc = tmp_path / "a.lrc"
    _gravar_lrc(str(lrc), "[00:01.5] la la", "Musixmatch", "en+pt")
    assert lrc.read_text(encoding="utf-8") == ("[by:Musixmatch]\n[la:en+pt]\n[00:01.500]la la\n")


def test_lyrics_retroativo_mp3_uslt_e_txxx(tmp_path):
    from mutagen.id3 import ID3

    caminho = str(tmp_path / "a.mp3")
    (tmp_path / "a.mp3").write_bytes(b"")
    write_lyrics(caminho, "la", "[00:01.00] la", "Tidal", "unknown", False)
    tags = ID3(caminho)
    uslt = tags.getall("USLT")[0]
    assert uslt.desc == "Tidal" and uslt.text == "[00:01.00] la"
    assert tags.getall("TXXX:LYRICS_LANG")[0].text == ["unknown"]
    assert tags.getall("TXXX:LYRICS_BILINGUAL")[0].text == ["0"]
    assert "Letra: Tidal (sincronizada)" in tags.getall("COMM")[0].text[0]


# ---------------------------------------------------------------------------
# Download: .lrc, sentinela, placeholders, capa avulsa, .missing.txt
# ---------------------------------------------------------------------------


def test_download_grava_lrc_com_cabecalho_e_sentinela_com_sampling_rate(tmp_path):
    sc = Scenario(tmp_path, tracks=2, lyrics_location="ambos")
    res = run(sc.downloader().download_album(10))
    assert res.ok
    lrcs = [os.path.join(res.folder, nome) for nome in os.listdir(res.folder) if nome.endswith(".lrc")]
    assert lrcs
    assert Path(lrcs[0]).read_text(encoding="utf-8") == ("[by:Tidal]\n[la:unknown]\n[00:01.000]la la")
    payload = sentinel.read_sentinel(res.folder)
    assert payload["quality"]["sampling_rate"] == 96
    assert not [n for n in os.listdir(res.folder) if n.endswith(".missing.txt")]


def test_placeholders_album_url_bit_depth_e_sampling_rate(tmp_path, monkeypatch):
    sc = Scenario(
        tmp_path,
        quality="LOSSLESS",
        folder_format="{album_title} [{bit_depth}/{sampling_rate}]",
        track_format="{bit_depth}bit {sampling_rate}kHz {track_title_base}",
    )
    sc.settings.quality = 2
    dl = sc.downloader()
    album = _album(audioQuality="LOSSLESS")
    # Antes de baixar, bits/taxa são desconhecidos: placeholders
    # vazios saem sem órfão (nada de 16/44,1 assumido).
    pasta = dl.album_folder(album)
    assert pasta.endswith("Alb")
    assert dl.track_basename(_track(), album, multi_disc=False) == "Song"
    # Com a qualidade real (agregado/faixa), os valores aparecem.
    from tidal_dl.qualidade import QualidadeReal, agregar_qualidades

    real = QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100)
    pasta_real = dl.album_folder(album, agregado=agregar_qualidades([real]))
    # A "/" do template é separador de pasta nos dois sistemas; no
    # Windows o caminho volta com "\".
    assert pasta_real.replace(os.sep, "/").endswith("Alb [16/44.1]")
    assert dl.track_basename(_track(), album, multi_disc=False, qualidade=real) == "16bit 44.1kHz Song"

    # {album_url}: valor entregue ao template é a URL do álbum (a do
    # modelo; sem ela, a canônica pelo ID).
    capturado = {}

    def nome_falso(values, template):
        capturado.update(values)
        return "pasta"

    monkeypatch.setattr("tidal_dl.downloader.nome_pasta_album", nome_falso)
    dl.album_folder(album)
    assert capturado["album_url"] == "https://tidal.com/album/10"
    dl.album_folder(_album(url=""))
    assert capturado["album_url"] == "https://tidal.com/album/10"


def test_cover_jpg_em_faixa_avulsa(tmp_path):
    (tmp_path / "a").mkdir()
    sc = Scenario(tmp_path / "a", save_cover_file=True)
    res = run(sc.downloader().download_track(1))
    assert res.ok
    assert os.path.isfile(os.path.join(res.folder, "cover.jpg"))

    (tmp_path / "b").mkdir()
    sc2 = Scenario(tmp_path / "b", save_cover_file=False)
    res2 = run(sc2.downloader().download_track(1))
    assert res2.ok
    assert not os.path.exists(os.path.join(res2.folder, "cover.jpg"))


def test_missing_txt_no_album_e_remocao_no_retry(tmp_path):
    sc = Scenario(tmp_path, retries=1)
    sc.forbidden = {(2, q) for q in ("HI_RES_LOSSLESS", "HI_RES", "LOSSLESS", "HIGH", "LOW")}
    res = run(sc.downloader().download_album(10))
    assert not res.ok
    marcadores = [n for n in os.listdir(res.folder) if n.endswith(".missing.txt")]
    assert marcadores == ["02. Song2 [INDISPONÍVEL] 🅴.missing.txt"]
    conteudo = Path(os.path.join(res.folder, marcadores[0])).read_text(encoding="utf-8")
    assert "Faixa: 02. Song2" in conteudo
    assert "Artista: Art" in conteudo
    assert "Motivo:" in conteudo
    assert "Status: Faixa indisponível" in conteudo

    sc.forbidden.clear()
    res2 = run(sc.downloader().download_album(10))
    assert res2.ok
    assert not [n for n in os.listdir(res2.folder) if n.endswith(".missing.txt")]


def test_missing_txt_multi_disco_e_faixa_avulsa(tmp_path):
    pasta = tmp_path / "album"
    faixa = _track(title="A/B", trackNumber=3, volumeNumber=2)
    criar_missing_placeholder(faixa, str(pasta), "sem permissão", volumes=2)
    nomes = os.listdir(pasta)
    assert nomes == ["02.03. A-B [INDISPONÍVEL].missing.txt"]
    assert remover_missing_placeholder(str(pasta), faixa)
    assert os.listdir(pasta) == []

    sc = Scenario(tmp_path / "solo", retries=1)
    (tmp_path / "solo").mkdir(exist_ok=True)
    sc.forbidden = {(1, q) for q in ("HI_RES_LOSSLESS", "HI_RES", "LOSSLESS", "HIGH", "LOW")}
    res = run(sc.downloader().download_track(1))
    assert not res.ok
    assert [n for n in os.listdir(res.folder) if n.endswith(".missing.txt")] == [
        "01. Song1 [INDISPONÍVEL].missing.txt"
    ]


# ---------------------------------------------------------------------------
# Cabeçalhos completos
# ---------------------------------------------------------------------------


def test_rotulos_de_cabecalho():
    assert rotulo_tipo_lancamento("Album") == "Álbum"
    assert rotulo_tipo_lancamento("Live") == "Ao vivo"
    assert rotulo_tipo_lancamento("Compilation") == "Coletânea"
    assert rotulo_tipo_lancamento("EP") == "EP"
    assert rotulo_tipo_lancamento("Desconhecido") == ""
    assert rotulo_destino("/musica/Album/X", "/musica") == os.path.join("Album", "X")
    assert rotulo_destino("/outra/X", "/musica") == "/outra/X"
    assert rotulo_destino("") == ""


def test_cabecalho_do_album_completo(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=2, volumes=2, max_workers=1)
    original = sc.api.get_album_with_items

    async def com_metadados(album_id):
        album, tracks, videos = await original(album_id)
        album.label = "Selo X"
        album.duration = 3661
        for track in tracks:
            track.duration = 180
        return album, tracks, videos

    sc.api.get_album_with_items = com_metadados
    res = run(sc.downloader().download_album(10))
    assert res.ok
    out = capsys.readouterr().out
    assert "TIPO" in out and "Single" in out
    assert "GRAVADORA" in out and "Selo X" in out
    assert "FAIXAS" in out and "2 · 2 discos" in out
    assert "DURAÇÃO" in out and "01:01:01" in out
    assert "DESTINO" in out and "Single" in out


def test_cabecalho_da_faixa_completo(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=2, max_workers=1)
    get_track = sc.api.get_track
    get_album = sc.api.get_album

    async def faixa(track_id):
        track = await get_track(track_id)
        track.duration = 225
        return track

    async def album(album_id):
        alb = await get_album(album_id)
        alb.label = "Selo X"
        return alb

    sc.api.get_track = faixa
    sc.api.get_album = album
    res = run(sc.downloader().download_track(1))
    assert res.ok
    out = capsys.readouterr().out
    assert "FAIXA" in out and "1 de 2" in out
    assert "DURAÇÃO" in out and "03:45" in out
    assert "GRAVADORA" in out and "Selo X" in out
    assert "ISRC" in out and "I1" in out
    assert "DESTINO" in out


def test_cabecalho_de_playlist_e_lote(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=2, max_workers=1)
    original = sc.api.get_playlist_tracks

    async def faixas(uuid):
        tracks = await original(uuid)
        for track in tracks:
            track.duration = 90
        return tracks

    sc.api.get_playlist_tracks = faixas
    res = run(sc.downloader().download_playlist("pl-1"))
    assert res.ok
    out = capsys.readouterr().out
    assert "DURAÇÃO" in out and "03:00" in out
    assert "DESTINO" in out and os.path.join("Playlist", "Minha Lista") in out

    tidal = TidalDL.__new__(TidalDL)
    tidal.settings = SimpleNamespace(delay=0, max_workers=1, directory="/musica")

    async def handle(url, include_eps=False):
        return True

    tidal.handle_url = handle
    resultado = run(tidal.download_urls(["https://tidal.com/album/1", "https://tidal.com/album/2"]))
    assert resultado == {"ok": 2, "failed": 0}
    out = capsys.readouterr().out
    assert "LOTE" in out and "URLS" in out and "2" in out
    assert "MODO" in out and "Sequencial" in out
    assert "DESTINO" in out and "/musica" in out


# ---------------------------------------------------------------------------
# Miudezas de CLI
# ---------------------------------------------------------------------------


def test_parser_aliases_e_flags_novas():
    parser = build_parser()
    assert parser.parse_args(["cfg", "show"]).command == "cfg"
    assert parser.parse_args(["upgrade"]).command == "upgrade"
    assert parser.parse_args(["-sc"]).show_config is True
    assert parser.parse_args(["--show-config"]).show_config is True
    stats = parser.parse_args(["stats", "--artistas", "--json"])
    assert stats.artistas is True and stats.json is True
    assert parser.parse_args(["library", "missing", "--json"]).json is True
    assert parser.parse_args(["user", "--json"]).json is True
    assert cli.OFFLINE["cfg"] == "config"
    assert cli.OFFLINE["upgrade"] == "update"


def test_stats_artistas_e_json(tmp_path, capsys):
    caminho = str(tmp_path / "t.db")
    db.mark_downloaded(
        caminho,
        1,
        "album",
        quality=4,
        artist="The Beatles",
        album="Alb",
        release_date="2021-01-01",
        file_format="FLAC",
    )
    db.mark_downloaded(
        caminho,
        2,
        "track",
        quality=4,
        artist="ABBA",
        title="Song",
        file_format="FLAC",
    )
    paths = {"tidal_db": caminho}

    assert cli.cmd_stats(paths, como_json=True) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["total"] == 2 and dados["unique_artists"] == 2
    assert "artist_list" not in dados

    assert cli.cmd_stats(paths, artistas=True, como_json=True) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["artist_list"] == ["ABBA", "The Beatles"]

    assert cli.cmd_stats(paths, artistas=True) == 0
    out = capsys.readouterr().out
    assert "TOP ARTISTAS" in out and "TODOS OS ARTISTAS (2)" in out
    assert "The Beatles" in out and "ABBA" in out

    assert cli.cmd_stats(paths) == 0
    assert "stats --artistas" in capsys.readouterr().out


def _library_args(**kw):
    base = dict(action="status", TARGET=None, limit=None, fix=False, dry_run=False, json=True)
    base.update(kw)
    return SimpleNamespace(**base)


def test_library_json(tmp_path, capsys):
    lib = LibraryDB(tmp_path / "library.db")
    a = lib.upsert_album("tidal", "1", "Alb", "Art", bit_depth=24, sample_rate=96)
    b = lib.upsert_album("tidal", "2", "Outro", "Art")
    lib.update_status(a, "downloading")
    lib.set_download_state(b, downloaded=True)
    run_id = lib.create_sync_run("tidal")
    lib.complete_sync_run(run_id, albums_found=2, albums_new=1)

    assert run(library_cmd.cmd_library(_library_args(action="status"), directory=str(tmp_path), lib=lib)) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["presos"] == 1
    assert status["completos_sem_pasta"] == 1
    assert {c["estado"] for c in status["contagens"]} == {"downloading", "complete"}

    assert (
        run(library_cmd.cmd_library(_library_args(action="missing"), directory=str(tmp_path), lib=lib)) == 0
    )
    faltando = json.loads(capsys.readouterr().out)
    assert faltando == [
        {
            "id": "1",
            "artista": "Art",
            "titulo": "Alb",
            "estado": "downloading",
            "bit_depth": 24,
            "sample_rate": 96.0,
            "removido_da_conta": False,
        }
    ]

    assert run(library_cmd.cmd_library(_library_args(action="list"), directory=str(tmp_path), lib=lib)) == 0
    assert len(json.loads(capsys.readouterr().out)) == 2

    assert (
        run(library_cmd.cmd_library(_library_args(action="history"), directory=str(tmp_path), lib=lib)) == 0
    )
    historico = json.loads(capsys.readouterr().out)
    assert historico[0]["achados"] == 2 and historico[0]["novos"] == 1
    assert historico[0]["estado"] == "complete"

    assert (
        run(
            library_cmd.cmd_library(
                _library_args(action="reconcile", TARGET=str(tmp_path)),
                directory=str(tmp_path),
                lib=lib,
            )
        )
        == 0
    )
    reconciliacao = json.loads(capsys.readouterr().out)
    assert reconciliacao["sentinelas_vistas"] == 0
    assert reconciliacao["invalidas"] == []

    for action in ("reset-stuck", "unmark"):
        assert (
            run(
                library_cmd.cmd_library(
                    _library_args(action=action, TARGET="1"),
                    directory=str(tmp_path),
                    lib=lib,
                )
            )
            == 2
        )
        capsys.readouterr()


def test_user_json_sem_segredo(capsys):
    class ApiFalsa:
        creds = SimpleNamespace(
            user_id="7",
            country_code="BR",
            auth_method="pkce",
            access_token="segredo-que-nao-sai",
        )

        async def user_info(self):
            return {"username": "eduardo", "email": "e@example.com"}

        async def subscription(self):
            return {
                "status": "ACTIVE",
                "subscription": {"type": "HIFI_PLUS"},
                "highestSoundQuality": "HI_RES_LOSSLESS",
            }

    tidal = SimpleNamespace(api=ApiFalsa())
    assert run(cli.cmd_user(tidal, como_json=True)) == 0
    out = capsys.readouterr().out
    dados = json.loads(out)
    assert dados["id"] == "7" and dados["pais"] == "BR"
    assert dados["conta"]["username"] == "eduardo"
    assert dados["assinatura"]["highestSoundQuality"] == "HI_RES_LOSSLESS"
    assert "segredo-que-nao-sai" not in out


def test_show_config_sem_assistente(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    # Sem config.ini: -sc mostra os padrões, sem disparar o assistente.
    assert run(cli.async_main(["-sc"])) == 0
    out = capsys.readouterr().out
    assert "config" in out.lower()
    assert not list(tmp_path.rglob("config.ini"))


def test_cfg_e_upgrade_despacham_sem_login(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    from tidal_dl.utils import get_config_paths

    TidalDLSettings().save(get_config_paths()["config_file"])
    assert run(cli.async_main(["cfg", "path"])) == 0
    assert "config.ini" in capsys.readouterr().out

    chamados = []
    monkeypatch.setattr(
        "tidal_dl.atualizacao.cmd_update",
        lambda args=None: chamados.append(True) or 0,
    )
    assert run(cli.async_main(["upgrade"])) == 0
    assert chamados == [True]
