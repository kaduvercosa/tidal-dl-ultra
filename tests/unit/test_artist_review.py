"""Comando ``artists``: revisão de seguidos com API falsa (sem rede).

Espelha os testes do qobuz-dl-ultra no que coube: sincronização de
favoritos/discografias no catálogo do ultra-core, ``--json``, checklist do
Apple Notas (``TIDAL_ID``) e os prompts alfabético/sorteio. Playlist de
controle e tela com checkbox ficaram fora (ver artist_review.py).
"""

import asyncio
import json
from types import SimpleNamespace

import pytest
from tidal_dl.commands import build_parser
from tidal_dl.library_db import LibraryDB
from tidal_dl.models import Album, Page

from tidal_dl import artist_review as ar


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def lib(tmp_path):
    return LibraryDB(tmp_path / "library.db")


def _args(**kw):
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


class ApiFalsa:
    """Favoritos paginados + discografias; registra as chamadas."""

    def __init__(self, artistas, albuns=None, eps=None, total=None, falhar=()):
        self.artistas = artistas  # [(id, nome)]
        self.albuns = albuns or {}
        self.eps = eps or {}
        self.total = len(artistas) if total is None else total
        self.falhar = set(falhar)
        self.chamadas = []

    async def favorite_artists_page(self, *, limit=100, offset=0):
        self.chamadas.append(("favoritos", limit, offset))
        itens = [
            {"item": {"id": aid, "name": nome}, "created": "2026-01-01"}
            for aid, nome in self.artistas[offset : offset + limit]
        ]
        return Page(items=itens, total=self.total, limit=limit, offset=offset)

    async def get_artist_albums(self, artist_id, *, eps_and_singles=False):
        self.chamadas.append(("albuns", str(artist_id), eps_and_singles))
        if str(artist_id) in self.falhar:
            raise RuntimeError("API fora do ar")
        fonte = self.eps if eps_and_singles else self.albuns
        return [
            Album(id=aid, title=titulo, release_date=data, number_of_tracks=10)
            for aid, titulo, data in fonte.get(str(artist_id), [])
        ]


class SessaoFalsa:
    def __init__(self, respostas):
        self.respostas = list(respostas)

    async def prompt_async(self, _prompt):
        if not self.respostas:
            raise EOFError
        return self.respostas.pop(0)


# ---------------------------------------------------------------------------
# parser / sincronização
# ---------------------------------------------------------------------------


def test_parser_artists_e_alias():
    ns = build_parser().parse_args(["artists", "--modo", "sorteio"])
    assert ns.command == "artists" and ns.modo == "sorteio"
    ns = build_parser().parse_args(["artist-review", "--sincronizar-checklist"])
    assert ns.sincronizar_checklist is True


def test_fetch_seguidos_pagina_e_deduplica():
    artistas = [(i, f"Artista {i}") for i in range(150)] + [(0, "Artista 0")]
    api = ApiFalsa(artistas)
    achados = run(ar.fetch_followed_artists(api))
    assert len(achados) == 150
    assert [c for c in api.chamadas if c[0] == "favoritos"] == [
        ("favoritos", 100, 0),
        ("favoritos", 100, 100),
    ]


def test_fetch_seguidos_incompleto_nao_sincroniza(lib):
    api = ApiFalsa([(1, "A")], total=5)
    with pytest.raises(RuntimeError, match="incompleta"):
        run(ar.refresh_artist_catalog(api, lib))
    assert lib.get_followed_artists("tidal") == []


def test_refresh_grava_seguidos_e_lancamentos(lib):
    api = ApiFalsa(
        [(2, "Beta"), (1, "Alfa")],
        albuns={"1": [(10, "Disco", "2026-01-02")]},
        eps={"1": [(11, "Single", "2026-02-01"), (10, "Disco", "2026-01-02")]},
    )
    resumo = run(ar.refresh_artist_catalog(api, lib))
    # Primeira sincronização é a linha de base: nada nasce pendente.
    assert resumo == {"artists": 2, "releases_new": 0, "failures": []}
    seguidos = lib.get_followed_artists("tidal")
    assert [a["name"] for a in seguidos] == ["Alfa", "Beta"]  # alfabética
    assert seguidos[0]["pending_count"] == 0
    assert len(lib.get_artist_releases("tidal", "1")) == 2  # álbum+single, sem duplicar
    # Lançamento posterior à linha de base entra pendente.
    api.eps["1"].append((12, "Novíssimo", "2999-01-01"))
    resumo = run(ar.refresh_artist_catalog(api, lib))
    assert resumo["releases_new"] == 1
    assert lib.get_followed_artists("tidal")[0]["pending_count"] == 1


def test_refresh_falha_de_discografia_isolada(lib):
    api = ApiFalsa([(1, "Alfa"), (2, "Beta")], albuns={"2": [(20, "Disco", "2026-01-01")]}, falhar={"1"})
    resumo = run(ar.refresh_artist_catalog(api, lib))
    assert resumo["artists"] == 2 and len(resumo["failures"]) == 1
    assert resumo["failures"][0]["name"] == "Alfa"
    # Beta sincronizou apesar da falha de Alfa.
    assert len(lib.get_artist_releases("tidal", "2")) == 1


# ---------------------------------------------------------------------------
# --json e prompts
# ---------------------------------------------------------------------------


def test_json_sincroniza_e_emite(lib, capsys):
    api = ApiFalsa([(1, "Alfa")])
    rc = run(ar.cmd_artist_review(_args(json=True), api, lib=lib))
    assert rc == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload == {"artists": [{"id": "1", "name": "Alfa", "url": "https://tidal.com/browse/artist/1"}]}


def test_json_sem_sincronizar_nao_pede_api(lib, capsys):
    lib.sync_followed_artists("tidal", [{"source_artist_id": "7", "name": "Sete"}])

    async def obter_api():
        raise AssertionError("não devia pedir API")

    rc = run(ar.cmd_artist_review(_args(json=True, sem_sincronizar=True), obter_api=obter_api, lib=lib))
    assert rc == 0
    assert json.loads(capsys.readouterr().out.strip())["artists"][0]["id"] == "7"


def test_alfabetica_marca_e_abre_perfil(lib, capsys):
    lib.sync_followed_artists(
        "tidal",
        [
            {"source_artist_id": "1", "name": "Alfa"},
            {"source_artist_id": "2", "name": "Beta"},
        ],
    )
    abertos = []
    sessao = SessaoFalsa(["o 2", "m 1,2", "q"])
    rc = run(
        ar.cmd_artist_review(
            _args(sem_sincronizar=True),
            lib=lib,
            session=sessao,
            url_opener=lambda url: abertos.append(url) or True,
        )
    )
    assert rc == 0
    assert abertos == ["https://tidal.com/browse/artist/2"]
    seguidos = lib.get_followed_artists("tidal")
    assert all(a["last_reviewed_at"] for a in seguidos)
    assert "ARTISTAS SEGUIDOS" in capsys.readouterr().out


def test_sorteio_prefere_pendentes_e_confirma(lib):
    api = ApiFalsa([(1, "Alfa"), (2, "Beta")], albuns={"2": [(20, "Novo", "2026-03-01")]})
    run(ar.refresh_artist_catalog(api, lib))
    # tracking_since é de agora; lançamento antigo não fica pendente, então
    # força o pendente marcando a revisão e registrando um lançamento novo.
    lib.mark_artist_reviewed("tidal", "2")
    lib.record_artist_releases(
        "tidal",
        "2",
        [
            {
                "source_release_id": "21",
                "title": "Novíssimo",
                "release_date": "2999-01-01",
                "release_type": "Single",
            }
        ],
    )
    escolhidos = []
    sessao = SessaoFalsa(["m"])
    rc = run(
        ar.cmd_artist_review(
            _args(modo="sorteio", sem_sincronizar=True),
            lib=lib,
            session=sessao,
            chooser=lambda candidatos: escolhidos.extend(candidatos) or candidatos[0],
        )
    )
    assert rc == 0
    assert [a["name"] for a in escolhidos] == ["Beta"]
    beta = [a for a in lib.get_followed_artists("tidal") if a["name"] == "Beta"][0]
    assert beta["pending_count"] == 0


def test_sem_artistas_avisa(lib, capsys):
    rc = run(ar.cmd_artist_review(_args(sem_sincronizar=True), lib=lib, session=SessaoFalsa([])))
    assert rc == 0
    assert "Nenhum artista" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# checklist do Apple Notas
# ---------------------------------------------------------------------------


def test_parse_checklist_e_conflito():
    itens = ar.parse_notes_checklist(
        "- [x] Alfa - [TIDAL_ID:1] - https://tidal.com/browse/artist/1\n"
        "linha qualquer\n"
        "- [ ] Beta - [TIDAL_ID:2]\n"
    )
    assert [(i["source_artist_id"], i["verified"]) for i in itens] == [("1", True), ("2", False)]
    with pytest.raises(ValueError, match="marcado e desmarcado"):
        ar.parse_notes_checklist("- [x] Alfa - [TIDAL_ID:1]\n- [ ] Alfa - [TIDAL_ID:1]\n")
    with pytest.raises(ValueError, match="nenhum item"):
        ar.parse_notes_checklist("nada aqui")


def test_sync_checklist_marca_espelha_e_lista_faltantes(lib):
    lib.sync_followed_artists(
        "tidal",
        [
            {"source_artist_id": "1", "name": "Alfa"},
            {"source_artist_id": "2", "name": "Beta"},
            {"source_artist_id": "3", "name": "Gama"},
        ],
    )
    texto = "- [x] Alfa - [TIDAL_ID:1]\n- [ ] Beta - [TIDAL_ID:2]\n- [x] Fora - [TIDAL_ID:9]\n"
    resultado = run(ar.sync_notes_checklist(texto, lib))
    assert [i["name"] for i in resultado["marked"]] == ["Alfa"]
    assert [i["name"] for i in resultado["unknown"]] == ["Fora"]
    assert resultado["missing"][0]["line"] == (
        "- [ ] Gama - [TIDAL_ID:3] - https://tidal.com/browse/artist/3"
    )
    # Sem --espelhar, desmarcar na Nota não reabre; com, reabre.
    texto2 = "- [ ] Alfa - [TIDAL_ID:1]\n"
    resultado = run(ar.sync_notes_checklist(texto2, lib))
    assert [i["name"] for i in resultado["kept_verified"]] == ["Alfa"]
    resultado = run(ar.sync_notes_checklist(texto2, lib, mirror=True))
    assert [i["name"] for i in resultado["unmarked"]] == ["Alfa"]


def test_cmd_checklist_sem_login_e_com_atualizar(lib, tmp_path, capsys):
    lib.sync_followed_artists("tidal", [{"source_artist_id": "1", "name": "Alfa"}])
    nota = tmp_path / "tracklist-artists.txt"
    nota.write_text("- [x] Alfa - [TIDAL_ID:1]\n", encoding="utf-8")
    rc = run(ar.cmd_artist_review(_args(sincronizar_checklist=str(nota)), lib=lib))
    assert rc == 0
    payload = json.loads(capsys.readouterr().out.strip())
    assert payload["ok"] and len(payload["marked"]) == 1
    assert payload["playlists_created"] == 0

    # --atualizar-seguidos com Nota ausente: inicializa e lista faltantes.
    api = ApiFalsa([(1, "Alfa"), (2, "Beta")])
    rc = run(
        ar.cmd_artist_review(
            _args(sincronizar_checklist=str(tmp_path / "sumiu.txt"), atualizar_seguidos=True), api, lib=lib
        )
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert [i["name"] for i in payload["new_followed_missing"]] == ["Alfa", "Beta"]


def test_cmd_checklist_ausente_sem_atualizar_erra_em_json(lib, tmp_path, capsys):
    rc = run(ar.cmd_artist_review(_args(sincronizar_checklist=str(tmp_path / "sumiu.txt")), lib=lib))
    assert rc == 1
    payload = json.loads(capsys.readouterr().out.strip())
    assert payload["ok"] is False and "checklist não encontrada" in payload["error"]
