"""Regressões da fatia 3 (restantes): códigos de saída, limites, lote,
capa com og_cover, ALL_PROXY e código morto removido."""

import asyncio
import os
from types import SimpleNamespace

import pytest
from scenario import Scenario
from tidal_dl.commands import build_parser
from tidal_dl.core import TidalDL
from tidal_dl.exceptions import TidalDLException
from tidal_dl.favorites_sync import pick_download_targets
from tidal_dl.library_db import LibraryDB
from tidal_dl.models import Album, Artist, Page, Playlist, Track
from tidal_dl.net import proxy_efetivo
from tidal_dl.settings import TidalDLSettings

from tidal_dl import artist_review as ar
from tidal_dl import cli
from tidal_dl import library_cmd as lc
from tidal_dl import sync_playlist as sp


def run(coro):
    return asyncio.run(coro)


# -- user / scan / artists: falha sai != 0 ---------------------------------


def _tidal_user_que_falha():
    class Api:
        creds = SimpleNamespace(user_id=7, country_code="BR", auth_method="pkce")

        async def user_info(self):
            raise TidalDLException("API fora do ar")

        async def subscription(self):  # pragma: no cover - não chega aqui
            return {}

    return SimpleNamespace(api=Api())


def test_user_com_falha_sai_1_nos_dois_formatos(capsys):
    assert run(cli.cmd_user(_tidal_user_que_falha())) == 1
    assert run(cli.cmd_user(_tidal_user_que_falha(), como_json=True)) == 1
    assert "API fora do ar" in capsys.readouterr().out


def _args_scan(**kw):
    base = dict(
        DIR=None,
        dry_run=True,
        no_sentinel=False,
        no_adopt=False,
        no_review=True,
        rescan=False,
        max_depth=4,
        fuzzy_threshold=0.85,
        json=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _relatorio_scan(**kw):
    base = dict(
        status="ok",
        scanned=1,
        sentinel_skipped=0,
        auto_matched=[],
        adopted=[],
        incomplete=[],
        review=[],
        unmatched=[],
        failed=[],
    )
    base.update(kw)
    return base


def test_scan_com_falhas_sai_1_e_respeita_max_depth_zero(tmp_path, monkeypatch):
    recebido = {}

    async def run_scan_falso(lib, root, **kw):
        recebido.update(kw)
        return _relatorio_scan(failed=[{"folder": str(tmp_path), "error": "ilegível"}])

    monkeypatch.setattr(lc, "run_scan", run_scan_falso)
    lib = LibraryDB(tmp_path / "l.db")
    rc = run(
        lc.cmd_scan(_args_scan(DIR=str(tmp_path), max_depth=0, fuzzy_threshold=0.0), directory="x", lib=lib)
    )
    assert rc == 1
    # 0 é valor válido (só a raiz / limiar zero), não "usa o padrão".
    assert recebido["max_depth"] == 0
    assert recebido["fuzzy_threshold"] == 0.0


class _ApiArtistas:
    def __init__(self, falhar=()):
        self.falhar = set(falhar)

    async def favorite_artists_page(self, *, limit=100, offset=0):
        itens = [{"item": {"id": 1, "name": "Art"}, "created": "2026-01-01"}]
        return Page(items=itens[offset : offset + limit], total=1, limit=limit, offset=offset)

    async def get_artist_albums(self, artist_id, *, eps_and_singles=False):
        if str(artist_id) in self.falhar:
            raise RuntimeError("API fora do ar")
        return []


class _Sessao:
    def __init__(self, respostas):
        self.respostas = list(respostas)

    async def prompt_async(self, _prompt):
        if not self.respostas:
            raise EOFError
        return self.respostas.pop(0)


def _args_artists(**kw):
    base = dict(
        modo="alfabetica",
        sem_sincronizar=False,
        json=False,
        sincronizar_checklist=False,
        espelhar=False,
        atualizar_seguidos=False,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_artists_com_discografia_que_falha_sai_1(tmp_path):
    lib = LibraryDB(tmp_path / "library.db")
    rc = run(
        ar.cmd_artist_review(_args_artists(), _ApiArtistas(falhar={"1"}), lib=lib, session=_Sessao(["q"]))
    )
    assert rc == 1


def test_artists_com_confirmacao_que_falha_sai_1(tmp_path, monkeypatch):
    lib = LibraryDB(tmp_path / "library.db")
    lib.sync_followed_artists("tidal", [{"source_artist_id": "1", "name": "Art"}])

    async def confirm_falso(artists, lib_, source="tidal"):
        return {"confirmed": [], "failed": [{"artist": artists[0], "error": "sumiu"}]}

    monkeypatch.setattr(ar, "confirm_artists", confirm_falso)
    rc = run(
        ar.cmd_artist_review(_args_artists(sem_sincronizar=True), lib=lib, session=_Sessao(["m 1", "q"]))
    )
    assert rc == 1


# -- playlist vazia / cancelamentos coerentes -------------------------------


def _tidal_playlist(tmp_path, faixas):
    class Api:
        async def get_playlist(self, uuid):
            return Playlist(uuid=uuid, title="Lista", creator="Eu", number_of_tracks=len(faixas))

        async def get_playlist_tracks(self, uuid):
            return list(faixas)

    def effective_root(root, _kind, *, write_path=None):
        os.makedirs(write_path or root, exist_ok=True)
        return root

    def preflight(path):
        os.makedirs(path, exist_ok=True)

    return SimpleNamespace(
        api=Api(),
        downloader=SimpleNamespace(
            _effective_download_root=effective_root,
            _preflight_download_root=preflight,
        ),
        settings=TidalDLSettings(directory=str(tmp_path)),
    )


def test_sync_playlist_vazia_e_cancelamento_saem_como_falha(tmp_path, monkeypatch):
    # Mesma regra do dl/import de playlist vazia e dos cancelamentos da
    # busca/import: nada foi sincronizado/baixado, então não é sucesso.
    vazia = _tidal_playlist(tmp_path, [])
    assert (
        run(
            sp.sync_playlist(
                vazia,
                "https://tidal.com/browse/playlist/abc",
                pasta_destino=str(tmp_path / "pl"),
                auto_confirm=True,
            )
        )
        is False
    )

    faixa = Track(
        id=1,
        title="Song1",
        artist=Artist(1, "Art"),
        artists=[Artist(1, "Art", "MAIN")],
        album_id=10,
        album_title="Alb",
        duration=180,
    )
    monkeypatch.setattr(sp, "_scan_local_tracks", lambda target: ({}, []))
    com_faixa = _tidal_playlist(tmp_path, [faixa])
    assert (
        run(
            sp.sync_playlist(
                com_faixa,
                "https://tidal.com/browse/playlist/abc",
                pasta_destino=str(tmp_path / "pl2"),
                perguntar=lambda _p: "n",
            )
        )
        is False
    )


def test_sync_favorites_cancelado_na_confirmacao_sai_1(tmp_path, monkeypatch):
    lib = LibraryDB(tmp_path / "l.db")
    entries = [{"created": "x", "item": {"id": 1, "title": "T", "artist": {"name": "A"}}}]

    class Api:
        async def favorite_albums_page(self, *, limit=100, offset=0):
            return Page(entries[offset : offset + limit], len(entries), limit, offset)

    tidal = SimpleNamespace(api=Api(), downloads_db=None, settings=SimpleNamespace(write_sentinel=True))

    async def nao_baixa(album_id, kind="album", **kw):  # pragma: no cover
        raise AssertionError("cancelado não baixa")

    tidal.download_from_id = nao_baixa
    monkeypatch.setattr(lc, "_interactive", lambda: True)

    async def responde_nao(_prompt):
        return "n"

    monkeypatch.setattr(lc, "_ask", responde_nao)
    args = SimpleNamespace(
        download_new=True, download_missing=False, dry_run=False, yes=False, every=None, limit=None
    )
    assert run(lc.cmd_sync_favorites(args, tidal, lib=lib)) == 1


# -- limites validados -------------------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        ["sync-favorites", "--limit", "0"],
        ["sync-favorites", "--limit", "-2"],
        ["sync-favorites", "--every", "0"],
        ["sync-favorites", "--every", "-5"],
        ["scan", "--max-depth", "-1"],
        ["scan", "--fuzzy-threshold", "1.5"],
        ["scan", "--fuzzy-threshold", "-0.1"],
    ],
)
def test_limites_invalidos_sao_erro_do_parser(argv):
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(argv)
    assert exc.value.code == 2


def test_limites_validos_continuam_aceitos():
    args = build_parser().parse_args(["scan", "--max-depth", "0"])
    assert args.max_depth == 0
    args = build_parser().parse_args(["sync-favorites", "--limit", "1"])
    assert args.limit == 1


def test_sync_favorites_limit_invalido_fora_do_parser(tmp_path):
    lib = LibraryDB(tmp_path / "l.db")
    tidal = SimpleNamespace(api=None, downloads_db=None, settings=SimpleNamespace(write_sentinel=True))
    for limite in (0, -3):
        args = SimpleNamespace(
            download_new=True, download_missing=False, dry_run=False, yes=True, every=None, limit=limite
        )
        assert run(lc.cmd_sync_favorites(args, tidal, lib=lib)) == 2
    with pytest.raises(ValueError):
        pick_download_targets(lib, missing=True, limit=0)
    with pytest.raises(ValueError):
        pick_download_targets(lib, missing=True, limit=-1)


# -- main sem traceback / lote sem abortar -----------------------------------


def test_main_excecao_inesperada_sem_traceback(monkeypatch, capsys):
    async def explode(argv=None):
        raise RuntimeError("boom interno")

    monkeypatch.setattr(cli, "async_main", explode)
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1
    saida = capsys.readouterr()
    assert "boom interno" in saida.out + saida.err
    assert "Traceback" not in saida.out + saida.err


def test_download_urls_um_item_quebra_o_lote_continua(tmp_path):
    sc = Scenario(tmp_path)
    tidal = TidalDL(sc.settings)
    feitos = []

    async def handle_falso(url, *, include_eps=False):
        feitos.append(url)
        if "quebra" in url:
            raise RuntimeError("boom")
        return True

    tidal.handle_url = handle_falso
    resumo = run(
        tidal.download_urls(
            ["https://tidal.com/browse/album/1", "quebra", "https://tidal.com/browse/album/2"]
        )
    )
    assert resumo == {"ok": 2, "failed": 1}
    assert len(feitos) == 3


def test_lucky_um_item_quebra_os_outros_continuam(tmp_path):
    sc = Scenario(tmp_path)
    tidal = TidalDL(sc.settings)
    feitos = []

    async def busca_falsa(kind, query, limit=15):
        return [
            {
                "id": 1,
                "title": "A",
                "artist": {"name": "Art"},
                "releaseDate": "2020-01-01",
                "audioQuality": "LOSSLESS",
            },
            {
                "id": 2,
                "title": "B",
                "artist": {"name": "Art"},
                "releaseDate": "2020-01-01",
                "audioQuality": "LOSSLESS",
            },
        ]

    async def baixa_falso(ident, kind):
        feitos.append(ident)
        if ident == "1":
            raise RuntimeError("boom")
        return True

    tidal.search = busca_falsa
    tidal.download_from_id = baixa_falso
    assert run(tidal.lucky("art", "album", 2)) is False
    assert feitos == ["1", "2"]


# -- capa: tamanhos respeitados com og_cover ---------------------------------


def test_og_cover_respeita_tamanhos_no_tidal(tmp_path):
    sc = Scenario(tmp_path, tracks=1, og_cover=True, embedded_art_size="640", saved_art_size="320")
    dl = sc.downloader()
    album = Album(10, "Alb", artist=Artist(name="Art"), cover="aa-bb-cc")
    assert run(dl._cover(album, "640"))
    assert run(dl._cover(album, "320"))
    assert sorted(dl._cover_cache) == ["aa-bb-cc:320", "aa-bb-cc:640"]


def test_og_cover_sem_apple_usa_tamanho_pedido(tmp_path, monkeypatch):
    sc = Scenario(tmp_path, tracks=1, og_cover=True, embedded_art_size="640", saved_art_size="320")
    dl = sc.downloader()
    album = Album(10, "Alb", artist=Artist(name="Art"), cover="aa-bb-cc")

    async def sem_apple(album_, track=None, faixas=None):
        return None

    monkeypatch.setattr(dl, "_capa_apple", sem_apple)
    capa, _origem = run(dl._capa_com_origem(album, "640"))
    assert capa
    assert list(dl._cover_cache) == ["aa-bb-cc:640"]


# -- ALL_PROXY ---------------------------------------------------------------


def test_all_proxy_eh_lido_com_precedencia_do_https(monkeypatch):
    for nome in ("TIDAL_DL_PROXY", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(nome, raising=False)
    monkeypatch.setenv("ALL_PROXY", "http://all:3128")
    assert proxy_efetivo(TidalDLSettings()) == "http://all:3128"
    monkeypatch.setenv("HTTPS_PROXY", "http://https:3128")
    assert proxy_efetivo(TidalDLSettings()) == "http://https:3128"


# -- código morto removido ---------------------------------------------------


def test_codigo_morto_removido():
    from tidal_dl.downloader import Downloader

    from tidal_dl import color, core, fuzzy, rede

    assert not hasattr(ar, "undo_artists")
    assert not hasattr(color, "accent_preview")
    assert not hasattr(fuzzy, "nome_do_motor")
    assert not hasattr(fuzzy, "melhor_match")
    assert not hasattr(rede, "formatar_taxa")
    assert not hasattr(Downloader, "_probe_playback_quality")
    assert not hasattr(core, "parse_selection")
