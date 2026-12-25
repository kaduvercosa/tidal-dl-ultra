"""Lote 3 da paridade: bloco comum de download (flags/config/saída).

Cobre as frentes do PR: letras, capa, multi-disco, seleção, tags,
busca e dl (blacklist/dry-run/since/before/tag-only), espelhando o
qobuz-dl-ultra. Hooks/engine são o PR seguinte da pilha.
"""

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from scenario import Scenario
from tidal_dl.auth import Credentials, CredentialStore
from tidal_dl.core import TidalDL
from tidal_dl.exceptions import ConfigError
from tidal_dl.models import Album, Artist, Track
from tidal_dl.settings import TidalDLSettings

from tidal_dl import commands, core, lyrics, metadata, selecao


def run(c):
    return asyncio.run(c)


def arquivos(raiz):
    achados = []
    for root, _dirs, files in os.walk(raiz):
        for nome in files:
            achados.append(os.path.relpath(os.path.join(root, nome), raiz))
    return sorted(achados)


def make_core(tmp_path, **kw):
    sc = Scenario(tmp_path, **kw)
    base = tmp_path / "cfg"
    paths = {
        "credentials_file": str(base / "credentials.json"),
        "tidal_db": str(tmp_path / "t.db"),
        "config_file": str(base / "config.ini"),
        "library_db": str(tmp_path / "library.db"),
    }
    CredentialStore(paths["credentials_file"]).save(Credentials("tok", "ref", 9e12, "7", "BR"))
    t = TidalDL(sc.settings, paths=paths, http=sc.client)
    run(t.initialize())
    return sc, t


# ------------------------------------------------------------------ parse
def test_parse_dl_bloco_comum():
    parser = commands.build_parser()
    args = parser.parse_args(
        [
            "dl",
            "https://tidal.com/album/10",
            "--albums-only",
            "--no-m3u",
            "--smart-discography",
            "--playlist-as-albums",
            "--no-lrc-files",
            "--no-embed-lyrics",
            "--provedor",
            "tidal,lrclib",
            "--lyrics-word-sync",
            "-e",
            "--og-cover",
            "--embedded-art-size",
            "640",
            "--saved-art-size",
            "org",
            "--multiple-disc-prefix",
            "Disco",
            "--multiple-disc-one-dir",
            "--continuous-track-numbers",
            "--multi-tags",
            "--musicbrainz",
            "--filter-label",
            "Gravadora X",
            "-b",
            "lista.txt",
            "--dry-run",
            "--since",
            "2020",
            "--before",
            "2021-06-30",
            "--no-genre-tag",
            "--no-link-tags",
        ]
    )
    assert args.albums_only and args.no_m3u and args.smart_discography
    assert args.playlist_as_albums and args.no_lrc_files
    assert args.no_embed_lyrics and args.lyrics_word_sync
    assert args.embed_art and args.og_cover
    assert args.embedded_art_size == "640" and args.saved_art_size == "org"
    assert args.multiple_disc_prefix == "Disco" and args.multiple_disc_one_dir
    assert args.continuous_track_numbers and args.multi_value_tags
    assert args.musicbrainz and args.filter_label == "Gravadora X"
    assert args.blacklist == "lista.txt" and args.dry_run
    assert args.since == "2020" and args.before == "2021-06-30"
    assert args.no_genre_tag and args.no_link_tags
    assert args.lyrics_providers == ["tidal", "lrclib"]


def test_parse_busca_e_tag_only():
    parser = commands.build_parser()
    args = parser.parse_args(["search", "-l", "5", "-sd", "-sq", "termo"])
    assert args.limit == 5 and args.sort_date and args.skip_quality
    args = parser.parse_args(["dl", "https://tidal.com/track/1", "--tag-only"])
    assert args.tag_only


def test_parse_data_invalida_e_provedor_invalido():
    parser = commands.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["dl", "x", "--since", "ontem"])
    with pytest.raises(SystemExit):
        parser.parse_args(["dl", "x", "--provedor", "inexistente"])


def test_todos_os_toggles_de_tag_existem():
    parser = commands.build_parser()
    flags = [flag for flag, _ajuda in commands._TOGGLES_TAG_AJUDA]
    args = parser.parse_args(["dl", "x", *flags])
    for flag in flags:
        assert getattr(args, flag[2:].replace("-", "_")) is True
    assert len(commands._TOGGLES_TAG_AJUDA) == 25  # 24 tags + link


# --------------------------------------------------------------- settings
def test_apply_args_bloco_comum(tmp_path):
    st = TidalDLSettings(directory=str(tmp_path))
    args = SimpleNamespace(
        no_lrc_files=True,
        no_embed_lyrics=True,
        embed_art=True,
        og_cover=True,
        embedded_art_size="640",
        saved_art_size="320",
        multiple_disc_prefix="Disco",
        multiple_disc_one_dir=True,
        continuous_track_numbers=True,
        multiple_disc_track_format="{disc_number}-{track_number}",
        albums_only=True,
        no_m3u=True,
        smart_discography=True,
        playlist_as_albums=True,
        fallback_folder_format="{album_title}",
        multi_value_tags=True,
        musicbrainz=True,
        filter_label="Gravadora X",
        blacklist="lista.txt",
        dry_run=True,
        since="2020",
        before="2021",
        sort_date=True,
        skip_quality=True,
        no_genre_tag=True,
        lyrics_providers=[["lrclib", "tidal"]],
        lyrics_word_sync=True,
    )
    st.apply_args(args)
    assert not st.save_lrc and not st.embed_lyrics and st.embed_art
    assert st.og_cover and st.embedded_art_size == "640"
    assert st.saved_art_size == "320" and st.multiple_disc_prefix == "Disco"
    assert st.multiple_disc_one_dir and st.continuous_track_numbers
    assert st.albums_only and st.no_m3u and st.smart_discography
    assert st.playlist_as_albums and st.multi_value_tags and st.musicbrainz
    assert st.filter_label == "Gravadora X" and st.blacklist == "lista.txt"
    assert st.dry_run and st.since_date == "2020-01-01"
    assert st.before_date == "2021-12-31"
    assert st.interactive_sort_date and st.interactive_skip_quality
    assert st.no_genre_tag and st.lyrics_word_sync
    # Ordem canônica da cascata, não a ordem digitada.
    assert st.lyrics_providers.startswith("tidal")


def test_validate_datas_e_tamanhos(tmp_path):
    st = TidalDLSettings(directory=str(tmp_path), since_date="2022", before_date="2020")
    with pytest.raises(ConfigError):
        st.validate()
    st = TidalDLSettings(directory=str(tmp_path), embedded_art_size="abc")
    with pytest.raises(ConfigError):
        st.validate()
    st = TidalDLSettings(directory=str(tmp_path), since_date="2020")
    st.validate()
    assert st.since_date == "2020-01-01"


def test_config_roundtrip_chaves_novas(tmp_path):
    cfg = tmp_path / "config.ini"
    st = TidalDLSettings(
        directory=str(tmp_path), albums_only=True, og_cover=True, no_genre_tag=True, since_date="2020-01-01"
    )
    st.save(str(cfg))
    lido = TidalDLSettings.from_config(str(cfg))
    assert lido.albums_only and lido.og_cover and lido.no_genre_tag
    assert lido.since_date == "2020-01-01"
    # dry_run/tag_only são de sessão: não vão para o config.
    assert "dry_run" not in cfg.read_text(encoding="utf-8")


# ---------------------------------------------------------------- seleção
def test_datas_intervalo():
    assert selecao.normalizar_data("2020") == "2020-01-01"
    assert selecao.normalizar_data("2020", fim=True) == "2020-12-31"
    assert selecao.data_no_intervalo("2020-06-01", "2020-01-01", "2020-12-31")
    assert not selecao.data_no_intervalo("2019-06-01", "2020-01-01", "")
    # Sem data conhecida não descarta.
    assert selecao.data_no_intervalo("", "2020-01-01", "")
    with pytest.raises(ValueError):
        selecao.normalizar_data("2020-13-40")


def test_blacklist_palavra_inteira(tmp_path):
    lista = tmp_path / "blacklist.txt"
    lista.write_text("# comentário\nlive\nremix\n", encoding="utf-8")
    padroes = selecao.carregar_blacklist(str(lista))
    assert selecao.na_blacklist("Song", "Live", padroes)
    assert not selecao.na_blacklist("Alive", "", padroes)
    assert selecao.carregar_blacklist(str(tmp_path / "nada.txt")) == []


def test_gravadora_e_albums_only():
    assert selecao.gravadora_casa("Gravadora X", "gravadora x")
    assert not selecao.gravadora_casa("", "Gravadora X")
    single = Album(1, "S", artist=Artist(name="Art"), number_of_tracks=2, type="SINGLE")
    album = Album(2, "A", artist=Artist(name="Art"), number_of_tracks=10, type="ALBUM")
    assert selecao.albums_only_descarta(single)
    assert not selecao.albums_only_descarta(album)


def test_smart_discography_prefere_original():
    def alb(i, titulo, artista="Art", ano="2020-01-01"):
        return Album(
            i, titulo, artist=Artist(name=artista), release_date=ano, number_of_tracks=10, type="ALBUM"
        )

    lista = [
        alb(1, "Disco"),
        alb(2, "Disco (Deluxe Edition)"),
        alb(3, "Disco", artista="Tributo Band"),
        alb(4, "Outro"),
    ]
    escolhidos = [a.id for a in selecao.smart_discography(lista, "Art")]
    assert escolhidos == [1, 4]


# ------------------------------------------------------------------ letras
def test_provedores_tidal_sem_qobuz():
    assert list(lyrics.normalizar_provedores_tidal(["qobuz"])) == ["tidal"]
    assert list(lyrics.normalizar_provedores_tidal(["lrclib", "tidal"])) == [
        "tidal",
        "lrclib",
    ]
    with pytest.raises(ValueError):
        lyrics.normalizar_provedores_tidal(["inexistente"])
    assert "qobuz" not in lyrics.PROVEDORES_TIDAL
    assert lyrics.PROVEDORES_TIDAL[0] == "tidal"


# -------------------------------------------------------------------- tags
def _album_faixa():
    album = Album(
        10,
        "Alb",
        artist=Artist(name="Art"),
        artists=[Artist(name="Art", type="MAIN"), Artist(name="Outro", type="MAIN")],
        release_date="2020-01-02",
        number_of_tracks=10,
        number_of_volumes=1,
        upc="999",
        label="Gravadora X",
        type="ALBUM",
    )
    track = Track(
        1,
        "Song",
        artist=Artist(name="Art"),
        artists=[Artist(name="Art"), Artist(name="Convidado")],
        album_id=10,
        track_number=1,
        volume_number=1,
        isrc="I1",
        explicit=True,
    )
    return album, track


def test_build_tags_toggles_e_derivadas():
    album, track = _album_faixa()
    tags = metadata.build_tags(track, album, None, total_tracks=10)
    assert tags["RELEASETYPE"] == "album"
    assert tags["MEDIATYPE"] == "ALBUM"
    assert tags["LABEL"] == "Gravadora X"
    assert "COMMENT" not in tags  # tag-only preserva o existente

    st = TidalDLSettings(no_label_tag=True, no_isrc_tag=True, no_explicit_tag=True, no_release_type_tag=True)
    tags = metadata.build_tags(track, album, None, settings=st)
    assert "LABEL" not in tags and "ISRC" not in tags
    assert "ITUNESADVISORY" not in tags and "RELEASETYPE" not in tags


def test_build_tags_multi_e_musicbrainz():
    album, track = _album_faixa()
    st = TidalDLSettings(multi_value_tags=True)
    tags = metadata.build_tags(
        track,
        album,
        None,
        settings=st,
        musicbrainz_ids={"track": "t1", "album": "a1", "artists": ["x1", "x2"]},
    )
    assert tags["ARTIST"] == ["Art", "Convidado"]
    assert tags["ALBUMARTIST"] == ["Art", "Outro"]
    assert tags["ARTISTSORT"] == ["Art", "Convidado"]
    assert tags["ALBUMARTISTSORT"] == ["Art", "Outro"]
    assert tags["MUSICBRAINZ_TRACKID"] == "t1"
    assert tags["MUSICBRAINZ_ARTISTID"] == ["x1", "x2"]


def test_musicbrainz_correspondencia_estrita():
    from tidal_dl import musicbrainz as mb

    gravacao = {
        "id": "rec1",
        "title": "Song",
        "artist-credit": [{"artist": {"id": "art1", "name": "Art"}}],
        "releases": [
            {
                "id": "rel1",
                "title": "Alb",
                "barcode": "999",
                "media": [{"track": [{"title": "Song"}]}],
            }
        ],
    }
    ids = mb.escolher_correspondencia(
        [gravacao],
        title="Song",
        version="",
        album="Alb",
        album_version="",
        artists=["Art"],
        artist_text="Art",
        upc="999",
    )
    assert ids == {"track": "rec1", "album": "rel1", "artists": ["art1"]}
    # Título diferente não casa: nenhum ID inventado.
    assert (
        mb.escolher_correspondencia(
            [gravacao],
            title="Outra",
            version="",
            album="Alb",
            album_version="",
            artists=["Art"],
            artist_text="Art",
            upc="999",
        )
        is None
    )


# --------------------------------------------------------------- downloader
def test_albums_only_pula_single(tmp_path):
    sc = Scenario(tmp_path, tracks=2, albums_only=True)
    res = run(sc.downloader().download_album(10))
    assert res.skipped and res.ok
    assert arquivos(sc.dir) == []


def test_since_pula_fora_do_intervalo(tmp_path):
    sc = Scenario(tmp_path, tracks=2, since_date="2021-01-01")
    res = run(sc.downloader().download_album(10))
    assert res.skipped
    sc2 = Scenario(tmp_path / "b", tracks=2, before_date="2019-12-31")
    assert run(sc2.downloader().download_album(10)).skipped


def test_blacklist_pula_faixa(tmp_path):
    lista = tmp_path / "blacklist.txt"
    lista.write_text("song2\n", encoding="utf-8")
    sc = Scenario(tmp_path, tracks=2, blacklist=str(lista))
    res = run(sc.downloader().download_album(10))
    assert res.ok and res.successful == 1
    nomes = arquivos(sc.dir)
    assert any("Song1" in n for n in nomes)
    assert not any("Song2" in n for n in nomes)


def test_no_embed_lyrics_mas_lrc_fica(tmp_path):
    sc = Scenario(tmp_path, tracks=1, embed_lyrics=False)
    res = run(sc.downloader().download_album(10))
    assert res.ok
    from ultra_core.tags import ler_tags

    flac = [n for n in arquivos(sc.dir) if n.endswith(".flac")][0]
    tags = ler_tags(os.path.join(sc.dir, flac))
    assert not tags.get("LYRICS")
    assert any(n.endswith(".lrc") for n in arquivos(sc.dir))


def test_no_lrc_files(tmp_path):
    sc = Scenario(tmp_path, tracks=1, save_lrc=False)
    assert run(sc.downloader().download_album(10)).ok
    assert not any(n.endswith(".lrc") for n in arquivos(sc.dir))


def test_multi_disco_prefixo_e_continuo(tmp_path):
    sc = Scenario(tmp_path, tracks=4, volumes=2, multiple_disc_prefix="Disco", continuous_track_numbers=True)
    res = run(sc.downloader().download_album(10))
    assert res.ok
    nomes = arquivos(sc.dir)
    assert any("Disco 01" in n for n in nomes)
    assert any("Disco 02" in n for n in nomes)
    from ultra_core.tags import ler_tags

    numeros = sorted(
        int(ler_tags(os.path.join(sc.dir, n))["TRACKNUMBER"][0]) for n in nomes if n.endswith(".flac")
    )
    assert numeros == [1, 2, 3, 4]


def test_multi_disco_one_dir(tmp_path):
    sc = Scenario(tmp_path, tracks=4, volumes=2, multiple_disc_one_dir=True)
    res = run(sc.downloader().download_album(10))
    assert res.ok
    nomes = [n for n in arquivos(sc.dir) if n.endswith(".flac")]
    assert nomes and not any("CD 0" in n for n in nomes)
    # Nome pelo multiple_disc_track_format (disco prefixado).
    assert any(os.path.basename(n).startswith("02.") for n in nomes)


def test_fallback_folder_format(tmp_path):
    sc = Scenario(tmp_path, tracks=1, fallback_folder_format="Reserva/{album_title}")
    # Placeholder desconhecido é barrado no validate; aqui simula um
    # config editado à mão que chegou ao download mesmo assim.
    sc.settings.folder_format = "{inexistente}"
    dl = sc.downloader()
    album = Album(10, "Alb", artist=Artist(name="Art"), release_date="2020-01-02", number_of_tracks=1)
    assert dl.album_folder(album).endswith(os.path.join("Reserva", "Alb"))


def test_playlist_no_m3u_e_as_albums(tmp_path):
    sc = Scenario(tmp_path, tracks=2, no_m3u=True)
    res = run(sc.downloader().download_playlist("pl-1"))
    assert res.ok
    assert not any(n.endswith(".m3u8") for n in arquivos(sc.dir))

    sc2 = Scenario(tmp_path / "b", tracks=2, playlist_as_albums=True)
    res2 = run(sc2.downloader().download_playlist("pl-1"))
    assert res2.ok
    nomes = arquivos(sc2.dir)
    # Faixas na pasta do álbum; .m3u8 na pasta da playlist apontando ../
    assert any("Alb" in n and n.endswith(".flac") for n in nomes)
    m3u = [n for n in nomes if n.endswith(".m3u8")]
    assert m3u
    conteudo = Path(os.path.join(sc2.dir, m3u[0])).read_text(encoding="utf-8")
    assert "../" in conteudo


def test_og_cover_respeita_tamanho_no_tidal(tmp_path):
    # og_cover liga a Apple HQ; a capa do Tidal sai no tamanho pedido
    # (embedded/saved_art_size), sem forçar "org" (1280).
    sc = Scenario(tmp_path, tracks=1, og_cover=True, embedded_art_size="640", saved_art_size="320")
    dl = sc.downloader()
    album = Album(10, "Alb", artist=Artist(name="Art"), cover="aa-bb-cc")
    capa = run(dl._cover(album, "640"))
    assert capa
    assert list(dl._cover_cache) == ["aa-bb-cc:640"]


# --------------------------------------------------------------------- core
def test_dry_run_nao_grava_nada(tmp_path):
    sc, t = make_core(tmp_path, dry_run=True)
    assert run(t.handle_url("https://tidal.com/album/10")) is True
    assert arquivos(sc.dir) == []
    assert not os.path.exists(sc.db) or os.path.getsize(sc.db) == 0


def test_tag_only_reaplica_e_ausente_falha(tmp_path):
    sc, t = make_core(tmp_path)
    assert run(t.handle_url("https://tidal.com/album/10")) is True
    flac = [n for n in arquivos(sc.dir) if n.endswith(".flac")][0]
    caminho = os.path.join(sc.dir, flac)
    from ultra_core.tags import gravar_tags, ler_tags

    gravar_tags(caminho, {"TITLE": "Errado"})
    assert ler_tags(caminho)["TITLE"] == ["Errado"]

    t.settings.tag_only = True
    assert run(t.handle_url("https://tidal.com/album/10")) is True
    assert ler_tags(caminho)["TITLE"] != ["Errado"]

    # Sem arquivo no disco: pula com aviso e devolve False.
    sc2, t2 = make_core(tmp_path / "b", tag_only=True)
    assert run(t2.handle_url("https://tidal.com/album/10")) is False


def test_busca_limite_e_skip_quality(tmp_path, monkeypatch):
    sc, t = make_core(tmp_path, interactive_skip_quality=True)
    limites = []
    original = t.search

    async def search_espiao(kind, query, limit=15, **kwargs):
        limites.append(limit)
        return await original(kind, query, limit=limit, **kwargs)

    monkeypatch.setattr(t, "search", search_espiao)

    async def escolhe_primeiro(title, options, is_multi=False, item_category="album", **kw):
        assert item_category == "album"  # sem pergunta de qualidade
        return [(options[0], 0)]

    monkeypatch.setattr(core, "_tui_select", escolhe_primeiro)
    assert run(t.interactive("art", "album", limit=5)) is True
    assert limites == [5]
    # Pagina de 100 em 100 até o limite; teto de 500 (default_limit).
    assert t._limite_busca(500) == 500
    assert t._limite_busca(1000) == 500


def test_busca_pergunta_qualidade(tmp_path, monkeypatch):
    sc, t = make_core(tmp_path)
    telas = []

    async def seletor(title, options, is_multi=False, item_category="album", **kw):
        telas.append(item_category)
        if item_category == "filter":
            return ("2 - FLAC 16bit/44.1kHz (LOSSLESS)", 2)
        return [(options[0], 0)]

    monkeypatch.setattr(core, "_tui_select", seletor)
    assert run(t.interactive("art", "album")) is True
    assert telas == ["album", "filter"]
    assert t.settings.quality == 2
