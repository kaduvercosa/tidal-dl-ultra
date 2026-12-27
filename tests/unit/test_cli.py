"""Testes da CLI: parser e comandos offline (com CONFIG_DIR isolado)."""

import asyncio
import json
import os
from pathlib import Path

import pytest
from tidal_dl.auth import Credentials, CredentialStore
from tidal_dl.commands import build_parser

from tidal_dl import cli


def run(argv):
    return asyncio.run(cli.async_main(argv))


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    # config.ini já existe por padrão: evita disparar o assistente de primeira
    # execução no meio de testes que não são sobre ele (ver test_primeira_execucao_*).
    from tidal_dl.settings import TidalDLSettings
    from tidal_dl.utils import get_config_paths

    TidalDLSettings().save(get_config_paths()["config_file"])


@pytest.mark.parametrize(
    "argv,attrs",
    [
        (["dl", "https://tidal.com/browse/album/1", "-q", "2", "--no-db"], {"quality": 2, "no_db": True}),
        (["dl", "u1", "u2", "--eps"], {"SOURCE": ["u1", "u2"], "eps": True}),
        (["search", "-t", "track", "daft", "punk"], {"type": "track", "QUERY": ["daft", "punk"]}),
        (["search"], {"command": "search", "QUERY": []}),
        (["interactive"], {"command": "interactive"}),
        (["i"], {"command": "i"}),
        (["fun"], {"command": "fun"}),
        (
            ["interactive", "-l", "50", "-sd", "-sq"],
            {"command": "interactive", "limit": 50, "sort_date": True, "skip_quality": True},
        ),
        (["sf", "--download-new", "--every", "30", "-y"], {"download_new": True, "every": 30, "yes": True}),
        (["scan", "/x", "--dry-run"], {"DIR": "/x", "dry_run": True}),
        (["lib", "reconcile", "/m", "--fix"], {"action": "reconcile", "TARGET": "/m", "fix": True}),
        (["login", "--device"], {"device": True}),
    ],
)
def test_parser(argv, attrs):
    ns = build_parser().parse_args(argv)
    for k, v in attrs.items():
        assert getattr(ns, k) == v


def test_parser_rejeita_qualidade_invalida():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["dl", "x", "-q", "9"])


def test_sem_comando_mostra_tela_inicial(capsys, monkeypatch):
    monkeypatch.setenv("TIDAL_DL_NO_UPDATE_CHECK", "1")
    assert run([]) == 0
    out = capsys.readouterr().out
    for trecho in (
        "█",
        "Sessão",
        "não logado",
        "Início rápido",
        "Comandos",
        "sync-favorites",
        "interactive",
        "Flags globais",
        "--no-color",
        "login",
    ):
        assert trecho in out


def test_sem_comando_sem_config_em_tty_abre_assistente(monkeypatch, capsys):
    import io
    import sys

    from tidal_dl.utils import get_config_paths

    class TTYInput(io.StringIO):
        def isatty(self):
            return True

    chamadas = []

    async def cmd_config_falso(ns, paths):
        chamadas.append(ns.acao)
        return 0

    monkeypatch.setenv("TIDAL_DL_NO_UPDATE_CHECK", "1")
    os.remove(get_config_paths()["config_file"])
    monkeypatch.setattr(sys, "stdin", TTYInput())
    monkeypatch.setattr(cli, "cmd_config", cmd_config_falso)
    assert run([]) == 0
    assert chamadas == ["reset"]


@pytest.mark.parametrize("command", ["interactive", "i", "fun", "search"])
def test_comando_interativo_e_search_sem_termo_abrem_menu(monkeypatch, command):
    chamadas = []

    async def run_online(command_arg, args, settings, paths):
        chamadas.append((command_arg, getattr(args, "QUERY", None)))
        return 0

    monkeypatch.setattr(cli, "run_online", run_online)
    assert run([command]) == 0
    assert chamadas == [(command, [] if command == "search" else None)]


@pytest.mark.parametrize("argv", [["search", "-l", "0", "x"], ["interactive", "-l", "-5"]])
def test_parser_rejeita_limit_invalido(argv):
    with pytest.raises(SystemExit):
        build_parser().parse_args(argv)


def test_tela_inicial_logado_nao_mostra_primeiros_passos(capsys):
    import time

    from tidal_dl.utils import get_config_paths

    CredentialStore(get_config_paths()["credentials_file"]).save(
        Credentials("t", "r", time.time() + 7200, "1", "BR", "pkce")
    )
    assert run([]) == 0
    out = capsys.readouterr().out
    assert "PKCE · país BR" in out and "entra na conta" not in out


def test_logo_adapta_a_tela_estreita(capsys):
    from tidal_dl import welcome

    welcome.print_logo(30)  # iPhone em pé: cai para o logo curto
    curto = capsys.readouterr().out
    welcome.print_logo(120)
    longo = capsys.readouterr().out
    assert len(curto.splitlines()[0]) < len(longo.splitlines()[0]) and len(curto.splitlines()) == 5


def test_ajuda_em_portugues(capsys):
    from tidal_dl.commands import build_parser

    build_parser().print_help()
    out = capsys.readouterr().out
    assert "Comandos" in out and "Flags globais" in out and "show this help" not in out
    assert "Uso:" in out


def test_doctor_json_sem_login(capsys):
    rc = run(["doctor", "--json"])
    data = json.loads(capsys.readouterr().out)
    # Objeto com verificações + `trash` (lixeira do iOS), mesmo desenho
    # dos irmãos; fora do iOS o trash é no-op com motivo.
    assert isinstance(data, dict)
    assert any(d["name"] == "Login" for d in data["verificacoes"])
    assert any(d["name"] == "Lixeira" for d in data["verificacoes"])
    assert data["trash"]["motivo"] == "fora do iOS/a-Shell"
    assert data["trash"]["trash_auto_clean"] is True
    assert rc in (0, 1)  # 1 só se faltar httpx/mutagen no ambiente de teste


def test_stats_vazio_e_logout_sem_token(capsys):
    assert run(["stats"]) == 0
    assert run(["logout"]) == 0


def test_logout_apaga_token(tmp_path):
    from tidal_dl.utils import get_config_paths

    store = CredentialStore(get_config_paths()["credentials_file"])
    store.save(Credentials("t", "r"))
    assert run(["logout"]) == 0 and store.load() is None


def test_config_show(tmp_path, capsys):
    assert run(["config", "--show"]) == 0
    assert "quality" in capsys.readouterr().out


def test_reset_global_roda_o_assistente_uma_unica_vez(monkeypatch, tmp_path, capsys):
    import builtins

    # O assistente com os padrões cria TidalDownloads/ e TIDAL Vídeos/
    # relativos ao cwd: sem chdir, suja a raiz do repositório.
    monkeypatch.chdir(tmp_path)

    # -r/--reset é o ÚNICO "reset" do programa (o antigo `config --reset`, que
    # só apagava o arquivo sem perguntar nada, foi removido: colidia com esta
    # flag global e confundia -- "reset" agora sempre quer dizer "assistente").
    # Assistente de 6 etapas: boas-vindas, cor, login pulado (3) e o
    # resto no padrão (Enter).
    respostas = iter(["", "", "", "3"] + [""] * 10)
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(respostas, ""))
    assert run(["-r"]) == 0
    out = capsys.readouterr().out
    assert "PRIMEIRA CONFIGURAÇÃO" in out and out.count("PRIMEIRA CONFIGURAÇÃO") == 1
    assert "Início rápido" in out  # mostra a página inicial depois do reset completo
    from tidal_dl.utils import get_config_paths

    assert os.path.isfile(get_config_paths()["config_file"])


def test_purge_apaga_o_banco_de_downloads(tmp_path, capsys):
    from tidal_dl.utils import get_config_paths

    from tidal_dl import db

    db_path = get_config_paths()["tidal_db"]
    db.init_db(db_path)
    assert os.path.isfile(db_path)
    assert run(["-p"]) == 0
    assert "apagado" in capsys.readouterr().out
    assert not os.path.isfile(db_path)
    assert run(["-p"]) == 0  # idempotente: não existe mais, não quebra
    assert "Não havia" in capsys.readouterr().out


def test_primeira_execucao_roda_assistente_automaticamente(monkeypatch, tmp_path, capsys):
    import builtins

    from tidal_dl.utils import get_config_paths

    monkeypatch.chdir(tmp_path)  # assistente cria as pastas padrão no cwd
    os.remove(get_config_paths()["config_file"])  # simula instalação nova (sem env fixture)
    respostas = iter(["", "", "", "3"] + [""] * 10)
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(respostas, ""))
    assert run(["stats"]) == 0  # comando comum: o assistente roda ANTES, sozinho
    out = capsys.readouterr().out
    assert "PRIMEIRA CONFIGURAÇÃO" in out and "Nenhum download registrado" in out
    assert os.path.isfile(get_config_paths()["config_file"])


@pytest.mark.parametrize(
    "argv,device",
    [
        (["--perfil", "teste-qr", "login", "--device"], True),
        (["login", "--device"], True),
        (["login"], False),
    ],
)
def test_login_explicito_sem_config_nao_abre_assistente(monkeypatch, argv, device):
    # Foto do Eduardo (2026-12-23): perfil novo + `login --device` caía no
    # assistente de primeira configuração, cuja etapa 2 tem Enter = PKCE;
    # o --device era ignorado e, ao fim do assistente, o login rodaria de
    # novo. Login explícito é a própria etapa 2: vai direto, sem assistente.
    from tidal_dl.utils import get_config_paths

    if "--perfil" not in argv:
        os.remove(get_config_paths()["config_file"])
    chamadas = []

    async def cmd_config_falso(ns, paths):
        chamadas.append(("assistente", ns.acao))
        return 0

    async def cmd_login_falso(args, settings, paths, http=None):
        chamadas.append(("login", bool(args.device)))
        return 0

    monkeypatch.setattr(cli, "cmd_config", cmd_config_falso)
    monkeypatch.setattr(cli, "cmd_login", cmd_login_falso)
    assert run(argv) == 0
    assert chamadas == [("login", device)]


def test_login_sem_config_respeita_disable_keyring_do_ambiente(monkeypatch):
    # Devin no PR #136: sem config.ini o despacho usava TidalDLSettings()
    # cru e ignorava TIDAL_DL_DISABLE_KEYRING=1 -- o token ia pro cofre e,
    # depois do assistente (que grava disable_keyring), o download não o
    # encontrava. from_config aceita INI ausente e aplica o ambiente.
    from tidal_dl.utils import get_config_paths

    os.remove(get_config_paths()["config_file"])
    monkeypatch.setenv("TIDAL_DL_DISABLE_KEYRING", "1")
    vistos = []

    async def cmd_login_falso(args, settings, paths, http=None):
        vistos.append(settings.disable_keyring)
        return 0

    monkeypatch.setattr(cli, "cmd_login", cmd_login_falso)
    assert run(["login", "--device"]) == 0
    assert vistos == [True]


def test_config_invalido_retorna_2(tmp_path):
    from tidal_dl.utils import get_config_paths

    cfg = get_config_paths()["config_file"]
    import os

    os.makedirs(os.path.dirname(cfg), exist_ok=True)
    Path(cfg).write_text("[tidal]\nquality = 9\n", encoding="utf-8")
    assert run(["dl", "https://tidal.com/browse/album/1"]) == 2


def test_dl_sem_login_retorna_1(capsys):
    assert run(["dl", "https://tidal.com/browse/album/1"]) == 1


def test_library_status_offline(tmp_path):
    assert run(["library"]) == 0
    assert run(["scan", str(tmp_path / "vazia"), "--dry-run"]) == 1  # pasta inexistente


def test_expand_sources(tmp_path):
    f = tmp_path / "l.txt"
    f.write_text("https://tidal.com/browse/album/1\n")
    assert cli._expand_sources([str(f), "https://tidal.com/browse/track/2"]) == [
        "https://tidal.com/browse/album/1",
        "https://tidal.com/browse/track/2",
    ]


def _paths():
    from tidal_dl.utils import get_config_paths

    return get_config_paths()


def test_stats_com_dados(capsys):
    from tidal_dl import db

    p = _paths()["tidal_db"]
    db.mark_downloaded(
        p, 1, "album", quality=4, saved_path="", artist="A", album="B", release_date="2021-01-01"
    )
    db.mark_downloaded(p, 2, "track", quality=4, file_format="FLAC", artist="A", title="T")
    assert run(["stats"]) == 0
    out = capsys.readouterr().out
    assert "BIBLIOTECA" in out and "Downloads" in out and "FLAC" in out and "2021" in out


def test_login_pkce_grava_token(monkeypatch):
    import builtins

    from fakes import jresp, make_client
    from tidal_dl.settings import TidalDLSettings

    client, _ = make_client(
        lambda *a: jresp(
            {
                "access_token": "A",
                "refresh_token": "R",
                "expires_in": 100,
                "user": {"userId": 3, "countryCode": "PT"},
            }
        )
    )
    monkeypatch.setattr(builtins, "input", lambda prompt="": "https://tidal.com/android/login/auth?code=abc")
    ns = build_parser().parse_args(["login"])
    assert asyncio.run(cli.cmd_login(ns, TidalDLSettings(disable_keyring=True), _paths(), http=client)) == 0
    creds = CredentialStore(_paths()["credentials_file"]).load()
    assert creds.access_token == "A" and creds.country_code == "PT" and creds.auth_method == "pkce"


def test_login_pkce_url_invalida_falha(monkeypatch):
    import builtins

    from fakes import jresp, make_client
    from tidal_dl.settings import TidalDLSettings

    client, _ = make_client(lambda *a: jresp({}, 400))
    monkeypatch.setattr(builtins, "input", lambda prompt="": "https://tidal.com/sem-codigo")
    ns = build_parser().parse_args(["login"])
    assert asyncio.run(cli.cmd_login(ns, TidalDLSettings(disable_keyring=True), _paths(), http=client)) == 1
    assert CredentialStore(_paths()["credentials_file"]).load() is None


def test_login_tolera_url_errada_e_aceita_a_certa(monkeypatch, capsys):
    import builtins

    from fakes import jresp, make_client
    from tidal_dl.settings import TidalDLSettings

    respostas = iter(
        [
            "https://login.tidal.com/authorize?code_challenge=x",
            "https://tidal.com/android/login/auth?code=abc",
        ]
    )
    client, _ = make_client(lambda *a: jresp({"access_token": "A", "expires_in": 9, "user": {"userId": 1}}))
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(respostas))
    ns = build_parser().parse_args(["login"])
    assert asyncio.run(cli.cmd_login(ns, TidalDLSettings(disable_keyring=True), _paths(), http=client)) == 0
    assert "URL de LOGIN" in capsys.readouterr().out


def test_login_device(monkeypatch):
    from fakes import jresp, make_client
    from tidal_dl.settings import TidalDLSettings

    def h(method, url, params, data, headers):
        if url.endswith("device_authorization"):
            return jresp({"deviceCode": "dc", "userCode": "ABCD", "interval": 1, "expiresIn": 60})
        return jresp({"access_token": "A", "expires_in": 5, "user": {"userId": 1}})

    client, _ = make_client(h)
    ns = build_parser().parse_args(["login", "--device"])
    assert asyncio.run(cli.cmd_login(ns, TidalDLSettings(disable_keyring=True), _paths(), http=client)) == 0
    assert CredentialStore(_paths()["credentials_file"]).load().auth_method == "device_code"


def test_cmd_user(capsys, tmp_path):
    from fakes import jresp
    from scenario import Scenario
    from tidal_dl.core import TidalDL

    sc = Scenario(tmp_path)
    orig = sc.backend.handler

    def h(method, url, params, data, headers):
        if url.endswith("/users/7"):
            return jresp({"username": "fulano"})
        if url.endswith("/subscription"):
            return jresp(
                {
                    "status": "ACTIVE",
                    "subscription": {"type": "HIFI_PLUS"},
                    "highestSoundQuality": "HI_RES_LOSSLESS",
                }
            )
        return orig(method, url, params, data, headers)

    sc.backend.handler = h
    t = TidalDL(sc.settings, paths=_paths(), http=sc.client)
    t.api, t.downloader = sc.api, sc.downloader()
    assert asyncio.run(cli.cmd_user(t)) == 0
    out = capsys.readouterr().out
    assert "fulano" in out and "HIFI_PLUS" in out and "HI_RES_LOSSLESS" in out


def test_inspect_e_lyrics_sem_pasta_nao_quebram(tmp_path, monkeypatch):
    # Regressão: `directory` era usado antes de ser definido no despacho
    # dos comandos offline (NameError em `lyrics` e `inspect`).
    assert run(["inspect", str(tmp_path)]) == 0
    recebido = {}

    async def falso_cmd_lyrics(args, *, directory, **_kwargs):
        recebido["directory"] = directory
        return 0

    monkeypatch.setattr("tidal_dl.lyrics_cmd.cmd_lyrics", falso_cmd_lyrics)
    assert run(["lyrics", str(tmp_path), "--dry-run"]) == 0
    assert recebido["directory"]


def test_parser_login_navegador_qr_e_conflito():
    assert build_parser().parse_args(["login", "--navegador"]).navegador is True
    assert build_parser().parse_args(["login", "--qr"]).qr is True
    with pytest.raises(SystemExit):
        build_parser().parse_args(["login", "--navegador", "--qr"])


def test_login_deslogado_interativo_mostra_menu_servidor_ou_qr(monkeypatch, capsys):
    # Qualquer perfil: sem flag e deslogado, o menu aprovado aparece com
    # cabeçalho do perfil; escolher 2 vai ao QR/dispositivo.
    import builtins

    from fakes import jresp, make_client
    from tidal_dl.settings import TidalDLSettings

    from tidal_dl.auxiliares import assistente

    def h(method, url, params, data, headers):
        if url.endswith("device_authorization"):
            return jresp({"deviceCode": "dc", "userCode": "ABCD", "interval": 1, "expiresIn": 60})
        return jresp({"access_token": "A", "expires_in": 5, "user": {"userId": 1}})

    client, _ = make_client(h)
    monkeypatch.setattr(assistente, "interativo", lambda: True)
    monkeypatch.setenv("TIDAL_DL_PROFILE", "casa")
    monkeypatch.setattr(builtins, "input", lambda prompt="": "2")
    ns = build_parser().parse_args(["login"])
    assert asyncio.run(cli.cmd_login(ns, TidalDLSettings(disable_keyring=True), _paths(), http=client)) == 0
    out = capsys.readouterr().out
    assert "Perfil: casa" in out and "Conta: deslogado" in out
    assert "Navegador com servidor local (recomendado)" in out
    assert "QR code / código de dispositivo" in out
    assert CredentialStore(_paths()["credentials_file"]).load().auth_method == "device_code"


def test_login_falha_e_cancelamento_voltam_ao_menu(monkeypatch, capsys):
    import builtins

    from tidal_dl.exceptions import AuthenticationError
    from tidal_dl.settings import TidalDLSettings

    from tidal_dl.auxiliares import assistente

    monkeypatch.setattr(assistente, "interativo", lambda: True)
    respostas = iter(["1", "2", "1"])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(respostas))
    metodos = []

    async def fazer_login_falso(settings, paths, metodo, http=None):
        metodos.append(metodo)
        if len(metodos) == 1:
            raise AuthenticationError("recusado")
        if len(metodos) == 2:
            raise assistente.VoltarMenuLogin
        return Credentials("A", "R", 0, "7", "BR", metodo), paths["credentials_file"]

    monkeypatch.setattr(assistente, "fazer_login", fazer_login_falso)
    ns = build_parser().parse_args(["login"])
    assert asyncio.run(cli.cmd_login(ns, TidalDLSettings(disable_keyring=True), _paths())) == 0
    assert metodos == ["pkce", "device_code", "pkce"]
    out = capsys.readouterr().out
    assert out.count("Como você quer entrar") == 3
    assert "Login falhou: recusado" in out and "Login cancelado" in out


def test_login_qr_perfil_novo_marca_retomada_etapa_3(monkeypatch, tmp_path, capsys):
    from fakes import jresp, make_client
    from tidal_dl.settings import TidalDLSettings

    from tidal_dl.auxiliares import assistente

    def h(method, url, params, data, headers):
        if url.endswith("device_authorization"):
            return jresp({"deviceCode": "dc", "userCode": "ABCD", "interval": 1, "expiresIn": 60})
        return jresp({"access_token": "A", "expires_in": 5, "user": {"userId": 1}})

    client, _ = make_client(h)
    base = tmp_path / "perfil-novo"
    paths = {
        "config_file": str(base / "config.ini"),
        "credentials_file": str(base / "credentials.json"),
    }
    ns = build_parser().parse_args(["login", "--qr"])
    assert asyncio.run(cli.cmd_login(ns, TidalDLSettings(disable_keyring=True), paths, http=client)) == 0
    assert assistente.etapa_pendente(paths["config_file"]) == 3
    assert "continua da etapa 3, sem repetir o login" in capsys.readouterr().out


def test_login_ja_logado_manter_e_flag_avisa_substituicao(monkeypatch, capsys):
    import builtins
    import time

    from fakes import jresp, make_client
    from tidal_dl.settings import TidalDLSettings

    from tidal_dl.auxiliares import assistente

    CredentialStore(_paths()["credentials_file"]).save(
        Credentials("velho", "r", time.time() + 7200, "7", "BR", "pkce")
    )
    monkeypatch.setattr(assistente, "interativo", lambda: True)
    monkeypatch.setattr(builtins, "input", lambda prompt="": "")
    ns = build_parser().parse_args(["login"])
    assert asyncio.run(cli.cmd_login(ns, TidalDLSettings(disable_keyring=True), _paths())) == 0
    out = capsys.readouterr().out
    assert "Você já está logado" in out and "Manter este login?" in out
    assert CredentialStore(_paths()["credentials_file"]).load().access_token == "velho"

    def h(method, url, params, data, headers):
        if url.endswith("device_authorization"):
            return jresp({"deviceCode": "dc", "userCode": "ABCD", "interval": 1, "expiresIn": 60})
        return jresp({"access_token": "novo", "expires_in": 5, "user": {"userId": 8}})

    client, _ = make_client(h)
    ns = build_parser().parse_args(["login", "--qr"])
    assert asyncio.run(cli.cmd_login(ns, TidalDLSettings(disable_keyring=True), _paths(), http=client)) == 0
    out = capsys.readouterr().out
    assert "substitui a sessão deste perfil" in out
    assert CredentialStore(_paths()["credentials_file"]).load().access_token == "novo"
