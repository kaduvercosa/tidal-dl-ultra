"""Mix (``/mix/`` e ``/browse/mix/``) como coleção e restauração de sinal.

Mix: URL, API ``pages/mix?mixId=`` (faixas/vídeos na ordem da página),
nome na fila/Atalho, download equivalente à playlist (pasta, resumo,
``--so-videos``/``--sem-videos``) e retry pelo link falho. Sinal: o
handler anterior volta como estava (callable, ``SIG_DFL`` ou
``SIG_IGN``) sem atropelar troca feita dentro do bloco.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import signal
from pathlib import Path

import fakes
import pytest
from scenario import Scenario
from test_ashell_eperm import _album_com_videos

from tidal_dl import fila
from tidal_dl.api.models import Mix, Video
from tidal_dl.auxiliares import atalho, events
from tidal_dl.auxiliares.utils import parse_url
from tidal_dl.compatibilidade import plataforma as ponte
from tidal_dl.nucleo.exceptions import ResourceNotFoundError
from tidal_dl.ui import progress_tracker as progress

pytestmark = pytest.mark.unit

MIX = "https://tidal.com/browse/mix/abc-123_X"
PAGINA_MIX = {
    "rows": [
        {
            "modules": [
                {"type": "MIX_HEADER", "mix": {"id": "abc-123_X", "title": "Meu Mix", "subTitle": "Pra você"}}
            ]
        },
        {
            "modules": [
                {
                    "type": "TRACK_LIST",
                    "pagedList": {
                        "items": [
                            {"id": 1, "title": "Song1", "artist": {"id": 1, "name": "Art"}},
                            {
                                "type": "video",
                                "item": {"id": 901, "title": "Clipe1", "artist": {"id": 1, "name": "Art"}},
                            },
                            {"id": 2, "title": "Song2", "artist": {"id": 1, "name": "Art"}},
                        ],
                        "totalNumberOfItems": 3,
                    },
                },
                # Prateleira de recomendação não é conteúdo do mix.
                {"type": "ALBUM_LIST", "pagedList": {"items": [{"id": 99, "title": "Outro"}]}},
            ]
        },
    ]
}


def run(c):
    return asyncio.run(c)


# -- URL / fila / Atalho ------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        MIX,
        "https://tidal.com/mix/abc-123_X",
        "https://listen.tidal.com/browse/mix/abc-123_X?x=1",
        "tidal://mix/abc-123_X",
        "tidal.com/mix/abc-123_X",
    ],
)
def test_parse_url_mix_com_e_sem_browse(url):
    assert parse_url(url) == ("mix", "abc-123_X")


def test_fila_aceita_mix_com_nome_e_rotulo(tmp_path, monkeypatch):
    assert fila.chave_do_link(MIX) == ("mix", "abc-123_X")
    assert fila.chave_do_link("https://tidal.com/mix/abc-123_X") == ("mix", "abc-123_X")
    assert fila.rotulo_do_link(MIX) == "Mix abc-123_X"
    assert fila.rotulo_com_nome(MIX, "Meu Mix") == "[ TIDAL · MIX ] Meu Mix"
    assert atalho.esperados_de_fontes([MIX]) == 1
    assert atalho._Lancamento("k", "/tmp/x", 1, tipo="mix", titulo="Meu Mix").rotulo == "Mix"

    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "1")
    monkeypatch.setattr(fila, "_ler_credenciais", lambda perfil=None: ("tok", "BR"))
    pedidos = []

    class Resposta(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def abrir(pedido, timeout=None):
        pedidos.append(pedido.full_url)
        return Resposta(json.dumps(PAGINA_MIX).encode("utf-8"))

    assert fila.buscar_nome(MIX, abrir=abrir) == "Meu Mix"
    assert "/v1/pages/mix?" in pedidos[0]
    assert "mixId=abc-123_X" in pedidos[0] and "deviceType=BROWSER" in pedidos[0]

    f = fila.Fila(str(tmp_path / "fila"))
    adicao = f.adicionar(MIX)
    assert adicao.resultado != "invalido"
    # Pendente com a mesma seleção não ganha `.falhou` gêmeo (anel/
    # dedup do PR #168): o pedido já está na fila p/ baixar.
    f.registrar_falho(MIX, "parcial: falta 1 faixa")
    assert f.falhos() == []
    assert [item.link for item in f.pendentes()] == [MIX]
    # Sem o pendente, a falha do mix entra p/ o retry normalmente.
    assert f.remover(f.pendentes()[0])
    f.registrar_falho(MIX, "parcial: falta 1 faixa")
    falhos = f.falhos()
    assert [item.link for item in falhos] == [MIX]
    assert fila.titulo_retry(1, 1, "Meu Mix") == "Retry · Meu Mix"


# -- API / modelo -------------------------------------------------------------


def test_mix_from_page_ordem_tipos_e_prateleira_fora():
    mix = Mix.from_page(PAGINA_MIX, "abc-123_X")
    assert (mix.id, mix.title, mix.subtitle) == ("abc-123_X", "Meu Mix", "Pra você")
    assert [type(item).__name__ for item in mix.items] == ["Track", "Video", "Track"]
    assert [item.id for item in mix.tracks] == [1, 2]
    assert [item.id for item in mix.videos] == [901]

    so_videos = Mix.from_page(
        {
            "title": "Vídeos",
            "rows": [
                {"modules": [{"type": "VIDEO_LIST", "pagedList": {"items": [{"id": 7, "title": "V"}]}}]}
            ],
        },
        "v1",
    )
    assert isinstance(so_videos.items[0], Video) and so_videos.title == "Vídeos"
    assert Mix.from_page({}, "x").items == []


def test_get_mix_chama_pages_mix_e_vazio_e_nao_encontrado(tmp_path):
    sc = Scenario(tmp_path, tracks=1)
    pedidos = []
    original = sc.backend.handler

    def handler(method, url, params, data, headers):
        if url.endswith("/pages/mix"):
            pedidos.append((url, dict(params)))
            if params.get("mixId") == "vazio":
                return fakes.jresp({"rows": []})
            return fakes.jresp(PAGINA_MIX)
        return original(method, url, params, data, headers)

    sc.backend.handler = handler
    mix = run(sc.api.get_mix("abc-123_X"))
    assert mix.title == "Meu Mix" and len(mix.items) == 3
    assert pedidos[0][1]["mixId"] == "abc-123_X"
    assert pedidos[0][1]["deviceType"] == "BROWSER"
    assert pedidos[0][1]["countryCode"] == "BR"
    with pytest.raises(ResourceNotFoundError):
        run(sc.api.get_mix("vazio"))


# -- download equivalente à playlist ------------------------------------------


def _cenario_mix(tmp_path, *, tracks=2):
    sc = _album_com_videos(Scenario(tmp_path, tracks=tracks), videos=1)
    original = sc.backend.handler

    def handler(method, url, params, data, headers):
        if url.endswith("/pages/mix"):
            faixa1 = sc.track_json(1)
            faixa2 = sc.track_json(2) if tracks >= 2 else None
            clipe = {
                "id": 901,
                "title": "Clipe1",
                "artist": {"id": 1, "name": "Art"},
                "artists": [{"id": 1, "name": "Art", "type": "MAIN"}],
                "releaseDate": "2020-01-02",
                "duration": 180,
            }
            itens = [faixa1, {"type": "video", "item": clipe}]
            if faixa2 is not None:
                itens.append(faixa2)
            itens.append({"type": "video", "item": dict(clipe)})  # repetido: um job só
            return fakes.jresp(
                {
                    "rows": [
                        {
                            "modules": [
                                {
                                    "type": "MIX_HEADER",
                                    "mix": {"id": "abc-123_X", "title": "Meu Mix", "subTitle": "Pra você"},
                                }
                            ]
                        },
                        {"modules": [{"type": "TRACK_LIST", "pagedList": {"items": itens}}]},
                    ]
                }
            )
        return original(method, url, params, data, headers)

    sc.backend.handler = handler
    return sc


def test_download_mix_faixas_e_videos_na_ordem(tmp_path, capsys):
    sc = _cenario_mix(tmp_path)
    eventos = []
    events.assinar(eventos.append)
    try:
        res = run(sc.downloader().download_mix("abc-123_X"))
    finally:
        events.desassinar(eventos.append)
    out = capsys.readouterr().out
    assert res.ok and res.album_id == "abc-123_X"
    assert [(t.item_kind, t.item_index, t.item_total) for t in res.tracks] == [
        ("faixa", 1, 4),
        ("vídeo", 2, 4),
        ("faixa", 3, 4),
        ("vídeo", 4, 4),
    ]
    assert res.tracks[3].skipped and res.tracks[3].path == res.tracks[1].path
    assert "Mixes" in res.tracks[1].path and res.tracks[1].path.endswith(".mp4")
    assert os.path.isfile(res.tracks[1].path)
    assert any(nome.endswith(".m3u8") for nome in os.listdir(res.folder))
    assert "MIX" in out and "Meu Mix" in out and "RESUMO DO MIX" in out
    iniciado = [e for e in eventos if e["evento"] == "lancamento_iniciado"]
    concluido = [e for e in eventos if e["evento"] == "lancamento_concluido"]
    assert iniciado and iniciado[-1]["tipo"] == "mix" and iniciado[-1]["faixas"] == 4
    assert concluido and concluido[-1]["tipo"] == "mix"
    assert concluido[-1]["url"] == "https://tidal.com/mix/abc-123_X"


def test_download_mix_so_videos_e_sem_videos(tmp_path, capsys):
    sc = _cenario_mix(tmp_path)
    sc.settings.so_videos = True
    res = run(sc.downloader().download_mix("abc-123_X"))
    out = capsys.readouterr().out
    assert res.ok and len(res.tracks) == 2
    assert all(t.item_kind == "vídeo" for t in res.tracks)
    assert "0 · ignoradas (--so-videos)" in out
    assert not os.path.exists(sc.dir)  # raiz de áudio nem é criada

    sc2 = _cenario_mix(tmp_path / "outro")
    sc2.settings.sem_videos = True
    res2 = run(sc2.downloader().download_mix("abc-123_X"))
    out2 = capsys.readouterr().out
    assert res2.ok and len(res2.tracks) == 2
    assert all(t.item_kind == "faixa" for t in res2.tracks)
    assert "ignorados (--sem-videos)" in " ".join(out2.replace("│", " ").split())


def test_download_mix_so_de_videos_sem_pasta_de_audio(tmp_path):
    sc = _cenario_mix(tmp_path, tracks=1)
    original = sc.backend.handler

    def handler(method, url, params, data, headers):
        if url.endswith("/pages/mix"):
            return fakes.jresp(
                {
                    "rows": [
                        {"modules": [{"mix": {"id": "v", "title": "Só Vídeos"}}]},
                        {
                            "modules": [
                                {
                                    "type": "VIDEO_LIST",
                                    "pagedList": {
                                        "items": [
                                            {
                                                "id": 901,
                                                "title": "Clipe1",
                                                "artist": {"id": 1, "name": "Art"},
                                                "releaseDate": "2020-01-02",
                                                "duration": 180,
                                            }
                                        ]
                                    },
                                }
                            ]
                        },
                    ]
                }
            )
        return original(method, url, params, data, headers)

    sc.backend.handler = handler
    res = run(sc.downloader().download_mix("v"))
    assert res.ok and len(res.tracks) == 1 and res.tracks[0].item_kind == "vídeo"
    assert "Mixes" in res.folder
    assert not os.path.exists(sc.dir)


# -- sinal: restauração sem atropelar troca ------------------------------------


@pytest.fixture
def _handler_original():
    antes = {numero: signal.getsignal(numero) for numero in (signal.SIGINT, signal.SIGTERM)}
    yield
    for numero, handler in antes.items():
        signal.signal(numero, handler)


def _callable(_numero, _quadro):
    pass


@pytest.mark.parametrize("anterior", [signal.SIG_DFL, signal.SIG_IGN, _callable])
def test_sigint_guard_restaura_anterior(_handler_original, anterior):
    signal.signal(signal.SIGINT, anterior)
    with progress.sigint_guard():
        assert signal.getsignal(signal.SIGINT) is not anterior
    assert signal.getsignal(signal.SIGINT) is anterior


def test_sigint_guard_nao_atropela_troca_e_aninhado(_handler_original):
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    with progress.sigint_guard():
        signal.signal(signal.SIGINT, _callable)  # troca dentro do bloco
    assert signal.getsignal(signal.SIGINT) is _callable

    signal.signal(signal.SIGINT, signal.SIG_DFL)
    with progress.sigint_guard():
        externo = signal.getsignal(signal.SIGINT)
        with progress.sigint_guard():
            assert signal.getsignal(signal.SIGINT) is not externo
        assert signal.getsignal(signal.SIGINT) is externo
    assert signal.getsignal(signal.SIGINT) is signal.SIG_DFL


@pytest.mark.parametrize("anterior", [signal.SIG_DFL, signal.SIG_IGN, _callable])
def test_sinais_encerramento_restaura_anterior(_handler_original, anterior):
    signal.signal(signal.SIGTERM, anterior)
    with ponte.sinais_encerramento(lambda numero: None, sinais=[signal.SIGTERM]):
        assert signal.getsignal(signal.SIGTERM) is not anterior
    assert signal.getsignal(signal.SIGTERM) is anterior


def test_sinais_encerramento_nao_atropela_troca(_handler_original):
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    with ponte.sinais_encerramento(lambda numero: None, sinais=[signal.SIGTERM]):
        signal.signal(signal.SIGTERM, _callable)
    assert signal.getsignal(signal.SIGTERM) is _callable


def test_restaurar_handler_sinal_none_e_troca(_handler_original):
    nosso = lambda numero, quadro: None  # noqa: E731
    signal.signal(signal.SIGTERM, nosso)
    # Anterior None (handler fora do Python): cai p/ SIG_DFL, sem vazar o nosso.
    assert ponte.restaurar_handler_sinal(signal.SIGTERM, nosso, None) is True
    assert signal.getsignal(signal.SIGTERM) is signal.SIG_DFL
    # Atual já é outro: não mexe.
    signal.signal(signal.SIGTERM, _callable)
    assert ponte.restaurar_handler_sinal(signal.SIGTERM, nosso, signal.SIG_IGN) is False
    assert signal.getsignal(signal.SIGTERM) is _callable


def test_login_assistente_nao_atropela_troca(tmp_path, monkeypatch, _handler_original):
    from tidal_dl.auxiliares import assistente
    from tidal_dl.configuracao.settings import TidalDLSettings

    monkeypatch.setattr(assistente, "interativo", lambda: True)

    async def inner(settings, paths, metodo, http=None):
        signal.signal(signal.SIGINT, _callable)  # troca durante o login
        return ("creds", "onde")

    monkeypatch.setattr(assistente, "_fazer_login_inner", inner)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    resultado = run(assistente.fazer_login(TidalDLSettings(disable_keyring=True), {}, "device_code"))
    assert resultado == ("creds", "onde")
    assert signal.getsignal(signal.SIGINT) is _callable


def test_mix_homonimo_nao_mistura_com_playlist(tmp_path):
    sc = _cenario_mix(tmp_path)
    dl = sc.downloader()
    assert dl.mix_folder("Meu Mix", "abc-123_X") != dl.playlist_folder("Meu Mix", "pl-1", "Eu")
    assert os.path.basename(os.path.dirname(dl.mix_folder("Meu Mix", "abc-123_X"))) == "Mix"
    res = run(dl.download_mix("abc-123_X"))
    assert res.ok and f"{os.sep}Mix{os.sep}" in res.folder
    m3u = [nome for nome in os.listdir(res.folder) if nome.endswith(".m3u8")]
    assert m3u and "Song1" in Path(os.path.join(res.folder, m3u[0])).read_text(encoding="utf-8")


def test_mix_so_videos_com_sem_videos_nao_baixa(tmp_path, capsys):
    sc = _cenario_mix(tmp_path, tracks=1)
    original = sc.backend.handler

    def handler(method, url, params, data, headers):
        if url.endswith("/pages/mix"):
            return fakes.jresp(
                {
                    "rows": [
                        {"modules": [{"mix": {"id": "v", "title": "Só Vídeos"}}]},
                        {
                            "modules": [
                                {
                                    "type": "VIDEO_LIST",
                                    "pagedList": {
                                        "items": [
                                            {
                                                "id": 901,
                                                "title": "Clipe1",
                                                "artist": {"id": 1, "name": "Art"},
                                                "releaseDate": "2020-01-02",
                                                "duration": 180,
                                            }
                                        ]
                                    },
                                }
                            ]
                        },
                    ]
                }
            )
        return original(method, url, params, data, headers)

    sc.backend.handler = handler
    sc.settings.sem_videos = True
    res = run(sc.downloader().download_mix("v"))
    assert not res.ok and res.tracks == []
    assert "nada a baixar com --sem-videos" in capsys.readouterr().out
    assert not os.path.exists(sc.settings.video_directory)


def test_resumo_atalho_mostra_mix_e_falha():
    from tidal_dl.auxiliares import events as ev

    ev.reiniciar()
    a = atalho.Atalho(executar=lambda comando: 0)
    ev.assinar(a.ao_evento)
    try:
        ev.lancamento_iniciado("/m/Mix/Meu Mix", "mix", "Meu Mix", "", "abc", 2)
        ev.faixa(
            "/m/Mix/Meu Mix", 1, "t1", "Song1", "Art", "concluido", lancamento_tipo="mix", lancamento_id="abc"
        )
        ev.faixa(
            "/m/Mix/Meu Mix",
            2,
            "t2",
            "Clipe1",
            "Art",
            "falha",
            "erro de rede",
            lancamento_tipo="mix",
            lancamento_id="abc",
        )
        ev.lancamento_concluido("/m/Mix/Meu Mix", False, tipo="mix", item_id="abc", titulo="Meu Mix")
        texto, _dados = a.resumo(ok=False)
    finally:
        ev.reiniciar()
    assert "[ MIX ]" in texto and "Meu Mix" in texto and "Clipe1" in texto


def test_tag_only_mix_acha_faixas_na_pasta_do_mix(tmp_path, capsys):
    from tidal_dl.auth import Credentials, CredentialStore
    from tidal_dl.core import TidalDL

    sc = _cenario_mix(tmp_path)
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
    assert run(t.handle_url(MIX)) is True
    capsys.readouterr()
    sc.settings.tag_only = True
    assert run(t.handle_url(MIX)) is True
    assert "Tags reaplicadas" in capsys.readouterr().out


def test_tag_only_playlist_as_albums_nao_retaga_copia_da_colecao(tmp_path, capsys):
    from tidal_dl.auth import Credentials, CredentialStore
    from tidal_dl.core import TidalDL

    sc = _cenario_mix(tmp_path)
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
    assert run(t.handle_url(MIX)) is True  # cópia na pasta Mix/
    capsys.readouterr()
    # Sem cópia de álbum no disco, o modo como-álbuns não pode
    # reaplicar na cópia da coleção e dizer que deu certo.
    sc.settings.playlist_as_albums = True
    sc.settings.tag_only = True
    sc.settings.no_database = True
    assert run(t.handle_url(MIX)) is False
    assert "Tags reaplicadas" not in capsys.readouterr().out
