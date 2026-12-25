"""Testes de sync-playlist/import-playlist (fatias equivalentes ao qobuz).

Tudo offline: API falsa, ``_obter_json`` trocado e downloader falso que
só cria os arquivos. Cobrem parser (TXT/CSV/JSON), link público
(ListenBrainz/Deezer), matching fuzzy com limiares, menu do import,
sync com adições/remoções/sem-tag/link e as flags do parser.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from tidal_dl.commands import build_parser
from tidal_dl.core import TidalDL
from tidal_dl.downloader import AlbumResult, Downloader, TrackResult
from tidal_dl.models import Artist, Page, Playlist, Track
from tidal_dl.playlist_import import parse_playlist_file
from tidal_dl.settings import TidalDLSettings

from tidal_dl import platform_fetcher as pf
from tidal_dl import sync_playlist as sp


def run(coro):
    return asyncio.run(coro)


def faixa(tid, titulo=None, artista="Art", isrc=""):
    return Track(
        id=tid,
        title=titulo or f"Song{tid}",
        artist=Artist(1, artista),
        artists=[Artist(1, artista, "MAIN")],
        album_id=10,
        album_title="Alb",
        duration=180,
        isrc=isrc,
    )


class DownloaderFalso:
    """Registra o pedido e cria um .flac por faixa baixada."""

    escrever_m3u8 = staticmethod(Downloader.escrever_m3u8)

    def __init__(self, falhar_ids=()):
        self.chamadas = []
        self.falhar_ids = set(falhar_ids)

    @staticmethod
    def _effective_download_root(root, _kind, *, write_path=None):
        os.makedirs(write_path or root, exist_ok=True)
        return root

    @staticmethod
    def _preflight_download_root(path):
        os.makedirs(path, exist_ok=True)

    async def download_playlist_tracks(self, title, tracks, folder, **kw):
        self.chamadas.append((title, list(tracks), folder, kw))
        os.makedirs(folder, exist_ok=True)
        result = AlbumResult(title, title, kw.get("creator", ""))
        result.folder = folder
        for item in tracks:
            if item.id in self.falhar_ids:
                result.tracks.append(TrackResult(item.id, item.full_title, success=False, error="boom"))
                continue
            path = os.path.join(folder, f"{item.artist_names} - {item.full_title}.flac")
            with open(path, "wb") as fh:
                fh.write(b"fLaC")
            result.tracks.append(TrackResult(item.id, item.full_title, success=True, path=path))
        if kw.get("write_m3u", True):
            baixados = {
                item.id: res.path
                for item, res in zip(tracks, result.tracks, strict=False)
                if res.success and res.path
            }
            existentes = kw.get("caminhos_existentes") or {}
            entradas = [
                (item, baixados.get(item.id) or existentes[item.id])
                for item in (kw.get("ordem_m3u") or tracks)
                if baixados.get(item.id) or existentes.get(item.id)
            ]
            if entradas:
                self.escrever_m3u8(folder, title, entradas)
        return result


class ApiFalsa:
    def __init__(self, tracks=(), titulo="Minha Lista"):
        self.tracks = list(tracks)
        self.titulo = titulo
        self.buscas = []

    async def get_playlist(self, uuid):
        return Playlist(uuid=uuid, title=self.titulo, creator="Eu", number_of_tracks=len(self.tracks))

    async def get_playlist_tracks(self, uuid):
        return list(self.tracks)

    async def get_track(self, track_id):
        return next(t for t in self.tracks if t.id == int(track_id))

    async def get_track_ids_from_list(self, tracks_list, *, auto=False, perguntar=input):
        from tidal_dl.api import TidalAPI

        return await TidalAPI.get_track_ids_from_list(self, tracks_list, auto=auto, perguntar=perguntar)

    async def search(self, kind, query, *, limit=25, offset=0):
        self.buscas.append((kind, query, limit))
        items = [
            {
                "id": t.id,
                "title": t.title,
                "artist": {"id": 1, "name": t.artist_names},
                "artists": [{"id": 1, "name": t.artist_names, "type": "MAIN"}],
                "album": {"id": 10, "title": "Alb"},
            }
            for t in self.tracks
            if t.title.lower() in query.lower() or t.artist_names.lower() in query.lower()
        ]
        return Page(items=items, total=len(items), limit=limit, offset=offset)


def tidal_falso(tmp_path, tracks=(), downloader=None, titulo="Minha Lista"):
    settings = TidalDLSettings(directory=str(tmp_path / "music"))
    tidal = TidalDL(settings)
    tidal.api = ApiFalsa(tracks, titulo=titulo)
    tidal.downloader = downloader or DownloaderFalso()
    return tidal


# --------------------------------------------------------------------- parser
def test_parser_txt_comentarios_e_separadores(tmp_path):
    arq = tmp_path / "lista.txt"
    arq.write_text(
        "# comentário\nRadiohead - Creep\nBjörk: Hyperballad\nSó Título\n\n",
        encoding="utf-8",
    )
    assert parse_playlist_file(str(arq)) == [
        {"artist": "Radiohead", "title": "Creep"},
        {"artist": "Björk", "title": "Hyperballad"},
        {"artist": "", "title": "Só Título"},
    ]


def test_parser_csv_exportify_e_ponto_e_virgula(tmp_path):
    arq = tmp_path / "export.csv"
    arq.write_text(
        "Track Name;Artist Name(s);Album\nCreep;Radiohead, Outro;Pablo Honey\n",
        encoding="utf-8",
    )
    # Colunas Exportify com ; -- título/artista reconhecidos pelo nome.
    assert parse_playlist_file(str(arq)) == [{"artist": "Radiohead", "title": "Creep"}]
    arq2 = tmp_path / "export2.csv"
    arq2.write_text("artist,title\nRadiohead,Creep\n", encoding="utf-8")
    assert parse_playlist_file(str(arq2)) == [{"artist": "Radiohead", "title": "Creep"}]
    sem_titulo = tmp_path / "sem-titulo.csv"
    sem_titulo.write_text("artist,album\nRadiohead,Pablo Honey\n", encoding="utf-8")
    with pytest.raises(ValueError, match="coluna de título"):
        parse_playlist_file(str(sem_titulo))


@pytest.mark.parametrize(
    "conteudo,esperado",
    [
        (
            '[{"Track Name": "Creep", "Artist Name(s)": "Radiohead, X"}]',
            [{"artist": "Radiohead", "title": "Creep"}],
        ),
        (
            '{"items": [{"track": {"name": "Creep", "artists": [{"name": "Radiohead"}]}}]}',
            [{"artist": "Radiohead", "title": "Creep"}],
        ),
        ('[{"title": "Creep", "artist": "Radiohead"}]', [{"artist": "Radiohead", "title": "Creep"}]),
        (
            '{"track": [{"name": "Creep", "artist": {"name": "Radiohead"}}]}',
            [{"artist": "Radiohead", "title": "Creep"}],
        ),
        (
            '{"playlist": {"title": "Mix", "track": [{"title": "Creep", "creator": "Radiohead"}]}}',
            [{"artist": "Radiohead", "title": "Creep"}],
        ),
        (
            '{"payload": {"listens": ['
            '{"track_metadata": {"artist_name": "Radiohead", "track_name": "Creep"}},'
            '{"track_metadata": {"artist_name": "Radiohead", "track_name": "Creep"}}]}}',
            [{"artist": "Radiohead", "title": "Creep"}],
        ),  # listen repetida some
        (
            '{"format":"ultra-playlist","version":1,"service":"qobuz",'
            '"name":"Mix","tracks":[{"title":"Creep","artist":"Radiohead",'
            '"isrc":"GBAYE0000267"}]}',
            [{"artist": "Radiohead", "title": "Creep", "isrc": "GBAYE0000267"}],
        ),
    ],
)
def test_parser_json_formatos(tmp_path, conteudo, esperado):
    arq = tmp_path / "lista.json"
    arq.write_text(conteudo, encoding="utf-8")
    assert parse_playlist_file(str(arq)) == esperado


def test_parser_erros(tmp_path):
    with pytest.raises(FileNotFoundError):
        parse_playlist_file(str(tmp_path / "nada.csv"))
    vazio = tmp_path / "vazio.txt"
    vazio.write_text("# só comentário\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Nenhuma entrada"):
        parse_playlist_file(str(vazio))
    quebrado = tmp_path / "quebrado.json"
    quebrado.write_text("{não é json", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON inválido"):
        parse_playlist_file(str(quebrado))


# --------------------------------------------------------------- link público
def test_identificar_links():
    uuid = "123e4567-e89b-12d3-a456-426614174000"
    assert pf.identificar(f"https://listenbrainz.org/playlist/{uuid}") == ("listenbrainz", uuid)
    assert pf.identificar("https://www.deezer.com/br/playlist/12345") == ("deezer", "12345")
    assert pf.identificar("https://link.deezer.com/s/abc")[0] == "deezer_curto"
    for url, nome in [
        ("https://open.spotify.com/playlist/abc", "Spotify"),
        ("https://music.apple.com/br/playlist/x/pl.1", "Apple Music"),
        ("https://music.youtube.com/playlist?list=PL1", "YouTube Music"),
        ("https://play.qobuz.com/playlist/123", "Qobuz"),
    ]:
        with pytest.raises(ValueError, match=nome):
            pf.identificar(url)
    with pytest.raises(ValueError, match="não reconhecido"):
        pf.identificar("https://exemplo.com/playlist/1")


def test_fetch_listenbrainz_e_deezer_paginado(monkeypatch):
    async def falso_json(url, params=None, *, proxy=""):
        if "listenbrainz" in url:
            return {"playlist": {"title": "Mix LB", "track": [{"title": "Creep", "creator": "Radiohead"}]}}
        if url.endswith("/tracks"):
            if params["index"] == 0:
                return {
                    "data": [{"title": "A", "artist": {"name": "X"}}],
                    "next": "https://api.deezer.com/next",
                }
            return {"data": [{"title": "B", "artist": {"name": "Y"}}]}
        return {"title": "Mix DZ", "tracks": {"data": []}}

    monkeypatch.setattr(pf, "_obter_json", falso_json)
    lb = run(
        pf.fetch_playlist_from_url("https://listenbrainz.org/playlist/123e4567-e89b-12d3-a456-426614174000")
    )
    assert lb == {
        "platform": "listenbrainz",
        "name": "Mix LB",
        "tracks": [{"artist": "Radiohead", "title": "Creep"}],
    }
    dz = run(pf.fetch_playlist_from_url("https://www.deezer.com/playlist/42"))
    assert dz["name"] == "Mix DZ"
    assert dz["tracks"] == [{"artist": "X", "title": "A"}, {"artist": "Y", "title": "B"}]


def test_fetch_deezer_privada(monkeypatch):
    async def falso_json(url, params=None, *, proxy=""):
        return {"error": {"message": "no data"}}

    monkeypatch.setattr(pf, "_obter_json", falso_json)
    with pytest.raises(ValueError, match="privada ou removida"):
        run(pf.fetch_playlist_from_url("https://www.deezer.com/playlist/42"))


# ------------------------------------------------------------------- matching
class ApiBusca:
    """search() devolve candidatos fixos por consulta."""

    def __init__(self, candidatos):
        self.candidatos = candidatos

    async def search(self, kind, query, *, limit=25, offset=0):
        items = self.candidatos.get(query, [])
        return Page(items=items, total=len(items), limit=limit, offset=offset)


def _candidato(tid, artista, titulo):
    return {
        "id": tid,
        "title": titulo,
        "artist": {"id": 1, "name": artista},
        "artists": [{"id": 1, "name": artista, "type": "MAIN"}],
        "album": {"id": 10, "title": "Alb"},
    }


def test_matching_limiares_e_auto():
    from tidal_dl.api import TidalAPI

    api = TidalAPI.__new__(TidalAPI)
    api.search = ApiBusca(
        {
            "Radiohead Creep": [_candidato(1, "Radiohead", "Creep")],
            "Radiohead Creep acústica versão": [_candidato(2, "Radiohead", "Creep")],
            "Ninguém Nada": [_candidato(3, "Outro", "Diferente")],
        }
    ).search
    lista = [
        {"artist": "Radiohead", "title": "Creep"},
        {"artist": "Radiohead", "title": "Creep acústica versão"},
        {"artist": "Ninguém", "title": "Nada"},
    ]
    # Sem --auto: a duvidosa pergunta; respondendo não, só a exata entra.
    ids = run(api.get_track_ids_from_list(lista, perguntar=lambda _p: "n"))
    assert ids == [1]
    # Com --auto: a duvidosa (>=60%) entra sem perguntar.
    ids = run(
        api.get_track_ids_from_list(lista, auto=True, perguntar=lambda _p: pytest.fail("não devia perguntar"))
    )
    assert ids == [1, 2]


def test_matching_prefere_isrc_exato_antes_do_fuzzy():
    from tidal_dl.api import TidalAPI

    chamadas = []
    candidato = _candidato(9, "Artista diferente", "Título diferente")
    candidato["isrc"] = "GBAYE0000267"

    async def buscar(kind, query, *, limit=25, offset=0):
        chamadas.append(query)
        itens = [candidato] if query == "GBAYE0000267" else []
        return Page(items=itens, total=len(itens), limit=limit, offset=offset)

    api = TidalAPI.__new__(TidalAPI)
    api.search = buscar
    ids = run(
        api.get_track_ids_from_list(
            [{"artist": "Radiohead", "title": "Creep", "isrc": "GBAYE0000267"}],
            auto=True,
        )
    )

    assert ids == [9]
    assert chamadas == ["GBAYE0000267"]


# ---------------------------------------------------------------------- import
def test_import_arquivo_baixa_para_pasta_da_playlist(tmp_path):
    tracks = [faixa(1, "Creep", "Radiohead"), faixa(2, "Hyperballad", "Björk")]
    tidal = tidal_falso(tmp_path, tracks)
    arq = tmp_path / "mix.csv"
    arq.write_text("artist,title\nRadiohead,Creep\nBjörk,Hyperballad\n", encoding="utf-8")
    respostas = iter(["1"])
    ok = run(tidal.import_playlist_from_url_or_file(str(arq), perguntar=lambda _p: next(respostas)))
    assert ok is True
    titulo, baixadas, pasta, kw = tidal.downloader.chamadas[0]
    assert titulo == "mix"
    assert [t.id for t in baixadas] == [1, 2]
    assert pasta.endswith(os.path.join("Playlist", "mix"))
    assert kw["header_kind"] == "PLAYLIST IMPORTADA"
    assert os.path.isfile(os.path.join(pasta, "mix.m3u8"))


def test_import_name_e_cancelar(tmp_path):
    tidal = tidal_falso(tmp_path, [faixa(1, "Creep", "Radiohead")])
    arq = tmp_path / "mix.txt"
    arq.write_text("Radiohead - Creep\n", encoding="utf-8")
    assert run(tidal.import_playlist_from_url_or_file(str(arq), perguntar=lambda _p: "0")) is False
    assert tidal.downloader.chamadas == []
    # Entrada inválida repete o menu; --name manda no nome da pasta.
    respostas = iter(["x", "1"])
    assert (
        run(
            tidal.import_playlist_from_url_or_file(
                str(arq), name="Favoritas", perguntar=lambda _p: next(respostas)
            )
        )
        is True
    )
    assert tidal.downloader.chamadas[0][2].endswith(os.path.join("Playlist", "Favoritas"))


def test_import_entradas_invalidas(tmp_path):
    tidal = tidal_falso(tmp_path, [faixa(1)])
    assert (
        run(tidal.import_playlist_from_url_or_file(str(tmp_path / "sumiu.csv"), perguntar=lambda _p: "1"))
        is False
    )
    assert (
        run(
            tidal.import_playlist_from_url_or_file(
                "https://open.spotify.com/playlist/abc", perguntar=lambda _p: "1"
            )
        )
        is False
    )
    # Arquivo válido, mas nada casa no Tidal.
    arq = tmp_path / "mix.txt"
    arq.write_text("Desconhecido - Nada A Ver\n", encoding="utf-8")
    assert run(tidal.import_playlist_from_url_or_file(str(arq), perguntar=lambda _p: "1")) is False
    assert tidal.downloader.chamadas == []


def test_import_link_do_tidal_sem_matching(tmp_path):
    tracks = [faixa(1), faixa(2)]
    tidal = tidal_falso(tmp_path, tracks)
    ok = run(
        tidal.import_playlist_from_url_or_file(
            "https://tidal.com/browse/playlist/abc-123", perguntar=lambda _p: "1"
        )
    )
    assert ok is True
    assert tidal.api.buscas == []  # ids já vêm da API, sem fuzzy
    assert [t.id for t in tidal.downloader.chamadas[0][1]] == [1, 2]


def test_import_dry_run_mostra_matching_sem_menu_ou_download(tmp_path, capsys):
    tidal = tidal_falso(tmp_path, [faixa(1, "Creep", "Radiohead")])
    arq = tmp_path / "mix.txt"
    arq.write_text(
        "Radiohead - Creep\nArtista desconhecido - Faixa ausente\n",
        encoding="utf-8",
    )
    resultado = run(
        tidal.import_playlist_from_url_or_file(
            str(arq),
            dry_run=True,
            perguntar=lambda _p: pytest.fail("dry-run não deve abrir menu"),
        )
    )

    assert resultado is True
    assert tidal.downloader.chamadas == []
    assert not (tmp_path / "music" / "Playlist" / "mix").exists()
    texto = capsys.readouterr().out
    assert "PRÉVIA DA IMPORTAÇÃO" in texto
    assert "Encontradas no Tidal" in texto
    assert "Sem correspondência" in texto
    assert "Nenhum arquivo de áudio ou .m3u8 foi criado" in texto


def test_import_dry_run_zero_matches_ainda_e_previa_valida(tmp_path):
    tidal = tidal_falso(tmp_path, [])
    arq = tmp_path / "mix.txt"
    arq.write_text("Artista desconhecido - Faixa ausente\n", encoding="utf-8")

    resultado = run(
        tidal.import_playlist_from_url_or_file(
            str(arq),
            dry_run=True,
            perguntar=lambda _p: pytest.fail("dry-run não deve abrir menu"),
        )
    )

    assert resultado is True
    assert tidal.api.buscas
    assert tidal.downloader.chamadas == []


def test_import_dry_run_playlist_tidal_usa_ids_sem_matching(tmp_path):
    tidal = tidal_falso(tmp_path, [faixa(1), faixa(2)])

    resultado = run(
        tidal.import_playlist_from_url_or_file(
            "https://tidal.com/browse/playlist/abc-123",
            dry_run=True,
            perguntar=lambda _p: pytest.fail("dry-run não deve abrir menu"),
        )
    )

    assert resultado is True
    assert tidal.api.buscas == []
    assert tidal.downloader.chamadas == []


def test_import_link_listenbrainz(tmp_path, monkeypatch):
    tidal = tidal_falso(tmp_path, [faixa(1, "Creep", "Radiohead")])

    async def falso_fetch(url, *, proxy=""):
        return {
            "platform": "listenbrainz",
            "name": "Mix LB",
            "tracks": [{"artist": "Radiohead", "title": "Creep"}],
        }

    monkeypatch.setattr(pf, "fetch_playlist_from_url", falso_fetch)
    ok = run(
        tidal.import_playlist_from_url_or_file(
            "https://listenbrainz.org/playlist/123e4567-e89b-12d3-a456-426614174000", perguntar=lambda _p: "1"
        )
    )
    assert ok is True
    assert tidal.downloader.chamadas[0][0] == "Mix LB"


# ------------------------------------------------------------------------ sync
def _arquivo(pasta, nome):
    os.makedirs(pasta, exist_ok=True)
    caminho = os.path.join(pasta, nome)
    with open(caminho, "wb") as fh:
        fh.write(b"fLaC")
    return caminho


def _tags_por_nome(monkeypatch, mapa):
    def ler(path):
        base = {"id": "", "isrc": "", "title": "", "artist": ""}
        base.update(mapa.get(os.path.basename(path), {}))
        return base

    monkeypatch.setattr(sp, "_ler_tags", ler)


def test_sync_baixa_faltantes_remove_orfas_e_atualiza_m3u8(tmp_path, monkeypatch):
    pasta = str(tmp_path / "Playlist" / "Minha Lista")
    _arquivo(pasta, "Art - Song1.flac")
    _arquivo(pasta, "Art - Song9.flac")
    _arquivo(pasta, "Art - Song9.lrc")
    _tags_por_nome(
        monkeypatch,
        {
            "Art - Song1.flac": {"id": "1"},
            "Art - Song9.flac": {"id": "9"},
        },
    )
    tidal = tidal_falso(tmp_path, [faixa(1), faixa(2)])
    ok = run(
        sp.sync_playlist(
            tidal, "https://tidal.com/browse/playlist/abc", pasta_destino=pasta, auto_confirm=True
        )
    )
    assert ok is True
    # Só a que faltava foi baixada, na posição 2 de 2.
    _titulo, baixadas, _pasta, kw = tidal.downloader.chamadas[0]
    assert [t.id for t in baixadas] == [2]
    assert kw["indices"] == [2] and kw["total_indice"] == 2
    # Órfã (e o .lrc) foram para _removidas/, nada apagado.
    assert not os.path.exists(os.path.join(pasta, "Art - Song9.flac"))
    assert os.path.isfile(os.path.join(pasta, "_removidas", "Art - Song9.flac"))
    assert os.path.isfile(os.path.join(pasta, "_removidas", "Art - Song9.lrc"))
    m3u = Path(os.path.join(pasta, "Minha Lista.m3u8")).read_text(encoding="utf-8")
    assert "Song1" in m3u and "Song2" in m3u and "Song9" not in m3u


def test_sync_ja_sincronizada_e_cancelamento(tmp_path, monkeypatch):
    pasta = str(tmp_path / "pl")
    _arquivo(pasta, "Art - Song1.flac")
    _tags_por_nome(monkeypatch, {"Art - Song1.flac": {"id": "1"}})
    tidal = tidal_falso(tmp_path, [faixa(1)])
    assert (
        run(
            sp.sync_playlist(
                tidal,
                "https://tidal.com/browse/playlist/abc",
                pasta_destino=pasta,
                perguntar=lambda _p: pytest.fail("sem pergunta"),
            )
        )
        is True
    )
    assert tidal.downloader.chamadas == []
    assert os.path.isfile(os.path.join(pasta, "Minha Lista.m3u8"))

    # Com download pendente e resposta "n", nada acontece.
    tidal2 = tidal_falso(tmp_path, [faixa(1), faixa(2)])
    assert (
        run(
            sp.sync_playlist(
                tidal2, "https://tidal.com/browse/playlist/abc", pasta_destino=pasta, perguntar=lambda _p: "n"
            )
        )
        is False
    )
    assert tidal2.downloader.chamadas == []


def test_sync_sem_tag_reconhecido_e_nunca_removido(tmp_path, monkeypatch):
    pasta = str(tmp_path / "pl")
    _arquivo(pasta, "sem-tag.flac")
    _arquivo(pasta, "outra.flac")
    _tags_por_nome(
        monkeypatch,
        {
            "sem-tag.flac": {"isrc": "USRC10000001", "title": "Qualquer", "artist": "X"},
            "outra.flac": {"title": "Song2", "artist": "Art feat. Alguém"},
        },
    )
    tidal = tidal_falso(tmp_path, [faixa(1, isrc="USRC10000001"), faixa(2)])
    ok = run(
        sp.sync_playlist(
            tidal, "https://tidal.com/browse/playlist/abc", pasta_destino=pasta, auto_confirm=True
        )
    )
    assert ok is True
    assert tidal.downloader.chamadas == []  # reconhecidas, sem rebaixar
    assert os.path.isfile(os.path.join(pasta, "sem-tag.flac"))
    assert os.path.isfile(os.path.join(pasta, "outra.flac"))


def test_sync_falha_no_download_preserva_orfas(tmp_path, monkeypatch):
    pasta = str(tmp_path / "pl")
    _arquivo(pasta, "Art - Song9.flac")
    _tags_por_nome(monkeypatch, {"Art - Song9.flac": {"id": "9"}})
    tidal = tidal_falso(tmp_path, [faixa(1)], downloader=DownloaderFalso(falhar_ids={1}))
    ok = run(
        sp.sync_playlist(
            tidal, "https://tidal.com/browse/playlist/abc", pasta_destino=pasta, auto_confirm=True
        )
    )
    assert ok is False
    assert os.path.isfile(os.path.join(pasta, "Art - Song9.flac"))


def test_sync_link_conta_e_orfao_so_perde_o_link(tmp_path, monkeypatch):
    pasta = str(tmp_path / "pl")
    album = str(tmp_path / "Album")
    alvo = _arquivo(album, "Art - Song1.flac")
    alvo2 = _arquivo(album, "Art - Song9.flac")
    os.makedirs(pasta, exist_ok=True)
    with open(os.path.join(pasta, ".playlist_links.json"), "w", encoding="utf-8") as fh:
        json.dump(
            {
                "links": {
                    "1": os.path.relpath(alvo, pasta),
                    "9": os.path.relpath(alvo2, pasta),
                }
            },
            fh,
        )
    _tags_por_nome(monkeypatch, {})
    tidal = tidal_falso(tmp_path, [faixa(1)])
    ok = run(
        sp.sync_playlist(
            tidal, "https://tidal.com/browse/playlist/abc", pasta_destino=pasta, auto_confirm=True
        )
    )
    assert ok is True
    assert tidal.downloader.chamadas == []
    assert os.path.isfile(alvo) and os.path.isfile(alvo2)  # álbum intacto
    links = json.loads(Path(os.path.join(pasta, ".playlist_links.json")).read_text(encoding="utf-8"))["links"]
    assert list(links) == ["1"]
    m3u = Path(os.path.join(pasta, "Minha Lista.m3u8")).read_text(encoding="utf-8")
    # .m3u8 sempre com "/" (formato portátil), mesmo no Windows.
    assert os.path.relpath(alvo, pasta).replace(os.sep, "/") in m3u


def test_sync_url_invalida_e_playlist_vazia(tmp_path, monkeypatch):
    tidal = tidal_falso(tmp_path, [])
    assert run(sp.sync_playlist(tidal, "https://tidal.com/browse/album/123")) is False
    assert run(sp.sync_playlist(tidal, "não é url")) is False
    pasta = str(tmp_path / "pl")
    _arquivo(pasta, "Art - Song9.flac")
    _tags_por_nome(monkeypatch, {"Art - Song9.flac": {"id": "9"}})
    # Playlist remota vazia: não remove nada local.
    assert (
        run(
            sp.sync_playlist(
                tidal, "https://tidal.com/browse/playlist/abc", pasta_destino=pasta, auto_confirm=True
            )
        )
        is False
    )
    assert os.path.isfile(os.path.join(pasta, "Art - Song9.flac"))


def test_sync_pasta_padrao_e_a_do_dl(tmp_path, monkeypatch):
    _tags_por_nome(monkeypatch, {})
    tidal = tidal_falso(tmp_path, [faixa(1)])
    ok = run(sp.sync_playlist(tidal, "https://tidal.com/browse/playlist/abc", auto_confirm=True))
    assert ok is True
    pasta = tidal.downloader.chamadas[0][2]
    assert pasta.endswith(os.path.join("Playlist", "Minha Lista"))


def test_sync_fallback_preflighta_antes_do_scan_e_rebaseia_so_paths_internos(tmp_path, monkeypatch):
    old_root = str(tmp_path / "offline")
    fallback = str(tmp_path / "local" / "TidalDownloads")
    target_original = os.path.join(old_root, "Playlist", "Minha Lista")
    external = str(tmp_path / "externo" / "Art - Song2.flac")
    tidal = tidal_falso(tmp_path, [faixa(1), faixa(2), faixa(3)])
    tidal.settings.directory = old_root
    tidal.downloader._effective_download_root = lambda root, kind, *, write_path=None: fallback
    scans = []

    def scan(path):
        scans.append(path)
        return (
            {"1": [os.path.join(target_original, "Art - Song1.flac")], "2": [external]},
            [],
        )

    monkeypatch.setattr(sp, "_scan_local_tracks", scan)
    ok = run(sp.sync_playlist(tidal, "https://tidal.com/browse/playlist/abc", auto_confirm=True))

    assert ok is True
    expected_target = os.path.join(fallback, "Playlist", "Minha Lista")
    assert scans == [expected_target]
    _title, _tracks, folder, kw = tidal.downloader.chamadas[0]
    assert folder == expected_target
    assert kw["effective_root"] == fallback
    assert kw["header_rows"][-1] == ("Destino", expected_target)
    assert kw["caminhos_existentes"] == {
        1: os.path.join(fallback, "Playlist", "Minha Lista", "Art - Song1.flac"),
        2: external,
    }
    assert sp._rebase_if_under_root(external, old_root, fallback) == external
    assert sp._rebase_target(external, old_root, fallback) == os.path.join(fallback, "Art - Song2.flac")


def test_sync_default_indisponivel_nao_escaneia_nem_remove(tmp_path, monkeypatch):
    from tidal_dl.exceptions import DownloadError

    path = str(tmp_path / "music" / "Playlist" / "Minha Lista")
    orphan = _arquivo(path, "Art - Song9.flac")
    _tags_por_nome(monkeypatch, {"Art - Song9.flac": {"id": "9"}})
    tidal = tidal_falso(tmp_path, [faixa(1)])

    def no_root(_root, _kind, *, write_path=None):
        raise DownloadError("destino e default indisponíveis")

    tidal.downloader._effective_download_root = no_root
    monkeypatch.setattr(sp, "_scan_local_tracks", lambda _path: pytest.fail("não deve escanear"))
    assert (
        run(
            sp.sync_playlist(
                tidal, "https://tidal.com/browse/playlist/abc", pasta_destino=path, auto_confirm=True
            )
        )
        is False
    )
    assert os.path.isfile(orphan)
    assert tidal.downloader.chamadas == []


def test_integracao_import_e_sync_com_tidal_falso(tmp_path):
    """Import baixa de verdade (backend falso) e o sync reconhece as tags."""
    from scenario import Scenario

    sc = Scenario(tmp_path, tracks=2)
    tidal = TidalDL(sc.settings)
    tidal.api = sc.api
    tidal.downloader = sc.downloader()

    async def busca_faixas(kind, query, *, limit=25, offset=0):
        items = [sc.track_json(t) for t in (1, 2) if f"song{t}" in query.lower()]
        return Page(items=items, total=len(items), limit=limit, offset=offset)

    sc.api.search = busca_faixas
    arq = tmp_path / "mix.txt"
    arq.write_text("Art - Song1\nArt - Song2\n", encoding="utf-8")
    assert run(tidal.import_playlist_from_url_or_file(str(arq), perguntar=lambda _p: "1")) is True
    pasta = os.path.join(sc.dir, "Playlist", "mix")
    assert sorted(os.listdir(pasta)) == [
        ".report.json",
        ".report.json.lock",  # auxiliares do lote 4 (lock igual ao qobuz)
        "Art - Song1.flac",
        "Art - Song1.lrc",
        "Art - Song2.flac",
        "Art - Song2.lrc",
        "mix.m3u8",
        "report.html",
    ]
    # Sync na mesma pasta: tags TIDALTRACKID gravadas no download são
    # reconhecidas, nada rebaixa e o .m3u8 ganha o nome da playlist.
    assert (
        run(
            sp.sync_playlist(
                tidal, "https://tidal.com/browse/playlist/pl-1", pasta_destino=pasta, auto_confirm=True
            )
        )
        is True
    )
    assert os.path.isfile(os.path.join(pasta, "Minha Lista.m3u8"))


# ----------------------------------------------------------------------- flags
def test_flags_iguais_as_do_qobuz():
    parser = build_parser()
    args = parser.parse_args(["sp", "https://tidal.com/browse/playlist/abc", "-y"])
    assert args.command == "sp" and args.yes is True
    # sync-playlist recebe as comuns de download (como no qobuz).
    args = parser.parse_args(
        [
            "sync-playlist",
            "https://tidal.com/browse/playlist/abc",
            "-d",
            "/tmp/x",
            "-q",
            "2",
            "--max-workers",
            "1",
        ]
    )
    assert (args.directory, args.quality, args.max_workers) == ("/tmp/x", 2, 1)
    args = parser.parse_args(["ip", "mix.csv", "-n", "Nome", "--auto"])
    assert args.command == "ip" and args.name == "Nome" and args.auto is True
    args = parser.parse_args(["import-playlist", "mix.csv", "--dry-run"])
    assert args.dry_run is True
    # import-playlist NÃO recebe as comuns (como no qobuz).
    with pytest.raises(SystemExit):
        parser.parse_args(["import-playlist", "mix.csv", "-d", "/tmp/x"])


def test_home_e_completion_listam_os_comandos():
    from tidal_dl.completion import gerar_completion
    from tidal_dl.welcome import comandos_info

    nomes = {info.nome for info in comandos_info(build_parser())}
    assert {"sync-playlist", "import-playlist", "export-playlist"} <= nomes
    script = gerar_completion(build_parser(), "bash")
    assert "sync-playlist" in script and "import-playlist" in script and "export-playlist" in script
    assert "--auto" in script and "--yes" in script


def test_cli_despacha_sync_e_import(monkeypatch):
    from tidal_dl import cli

    chamadas = []

    class TidalFake:
        def __init__(self, settings, paths=None):
            self.settings = settings

        async def initialize(self):
            return self

        async def aclose(self):
            pass

        async def import_playlist_from_url_or_file(self, source, name=None, auto=False, dry_run=False):
            chamadas.append(("import", source, name, auto, dry_run))
            return True

    async def sync_fake(tidal, url, auto_confirm=False):
        chamadas.append(("sync", url, auto_confirm))
        return True

    monkeypatch.setattr(cli, "TidalDL", TidalFake)
    monkeypatch.setattr(sp, "sync_playlist", sync_fake)
    settings = TidalDLSettings()
    args = SimpleNamespace(URL="https://tidal.com/browse/playlist/abc", yes=True)
    assert run(cli.run_online("sp", args, settings, {})) == 0
    args = SimpleNamespace(SOURCE="mix.csv", name=None, auto=True, dry_run=True)
    assert run(cli.run_online("ip", args, settings, {})) == 0
    assert chamadas == [
        ("sync", "https://tidal.com/browse/playlist/abc", True),
        ("import", "mix.csv", None, True, True),
    ]
