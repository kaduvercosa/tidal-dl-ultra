"""Testes de autenticação (PKCE, device-code, refresh, armazenamento)."""

import asyncio
import base64
import json
import os
import shlex
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from fakes import jresp, make_client
from tidal_dl.exceptions import AuthenticationError
from tidal_dl.net import Response

from tidal_dl import auth


def run(c):
    return asyncio.run(c)


def test_pkce_pair_e_url():
    v, c, k = auth.generate_pkce_pair()
    import hashlib

    expect = base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()
    assert c == expect and len(k) == 16
    url = auth.build_pkce_authorize_url(c, k)
    assert "%" not in url  # sem %: nada para o terminal/navegador recodificar (%3A -> %253A)
    assert "redirect_uri=https://tidal.com/android/login/auth" in url
    q = parse_qs(urlsplit(url).query)
    assert q["redirect_uri"] == [auth.PKCE_REDIRECT_URI]
    assert q["code_challenge"] == [c] and q["client_unique_key"] == [k]
    assert q["code_challenge_method"] == ["S256"] and q["client_id"] == [auth.CLIENT_ID_PKCE]


@pytest.mark.parametrize(
    "value,code",
    [
        ("https://tidal.com/android/login/auth?code=abc123&state=x", "abc123"),
        ("abcdefghijklmnopqrstuvwxyz", "abcdefghijklmnopqrstuvwxyz"),
    ],
)
def test_extract_code(value, code):
    assert auth.extract_code_from_redirect(value) == code


@pytest.mark.parametrize("bad", ["", "   ", "https://tidal.com/x", "curto"])
def test_extract_code_invalido(bad):
    with pytest.raises(ValueError):
        auth.extract_code_from_redirect(bad)


def test_exchange_pkce_ok_e_erro():
    def ok(method, url, params, data, headers):
        assert data["grant_type"] == "authorization_code" and data["code_verifier"] == "ver"
        return jresp(
            {
                "access_token": "A",
                "refresh_token": "R",
                "expires_in": 3600,
                "user": {"userId": 9, "countryCode": "BR"},
            }
        )

    client, _ = make_client(ok)
    c = run(auth.exchange_pkce_code(client, "code", "ver", "key"))
    assert (c.access_token, c.refresh_token, c.user_id, c.country_code, c.auth_method) == (
        "A",
        "R",
        "9",
        "BR",
        "pkce",
    )
    assert 3500 < c.expires_in() <= 3600

    client, _ = make_client(lambda *a: jresp({"error_description": "invalid code"}, 400))
    with pytest.raises(AuthenticationError):
        run(auth.exchange_pkce_code(client, "x", "v", "k"))


def test_login_pkce_guiado():
    shown = []

    def handler(method, url, params, data, headers):
        return jresp({"access_token": "A", "expires_in": 10, "user": {"userId": 1}})

    client, _ = make_client(handler)

    async def ask():
        return "https://tidal.com/android/login/auth?code=zzz"

    c = run(auth.login_pkce(client, show_url=shown.append, ask_redirect=ask))
    assert c.access_token == "A" and shown and shown[0].startswith(auth.PKCE_AUTHORIZE_URL)


def test_refresh_pkce_usa_client_secret_e_preserva_refresh():
    seen = {}

    def handler(method, url, params, data, headers):
        seen.update(data)
        seen["auth"] = headers.get("Authorization")
        return jresp({"access_token": "N", "expires_in": 100})

    client, _ = make_client(handler)
    old = auth.Credentials("O", "R1", 1, "5", "BR", auth.METHOD_PKCE)
    new = run(auth.refresh_credentials(client, old))
    assert new.access_token == "N" and new.refresh_token == "R1" and new.user_id == "5"
    assert seen["client_id"] == auth.CLIENT_ID_PKCE and "client_secret" in seen and seen["auth"] is None


def test_refresh_pkce_custom_nao_envia_secret_padrao_nem_scope_legacy(monkeypatch):
    monkeypatch.setattr(auth, "_CUSTOM_PKCE_FLOW", True)
    monkeypatch.setattr(auth, "_CLIENT_SECRET_PKCE_CONFIGURED", None)
    monkeypatch.setattr(auth, "PKCE_SCOPE", None)
    seen = {}

    def handler(method, url, params, data, headers):
        seen.update(data)
        return jresp({"access_token": "N", "expires_in": 100})

    client, _ = make_client(handler)
    old = auth.Credentials("O", "R1", 1, "5", "BR", auth.METHOD_PKCE)

    run(auth.refresh_credentials(client, old))

    assert "client_secret" not in seen
    assert "scope" not in seen


def test_refresh_device_usa_basic_auth():
    seen = {}

    def handler(method, url, params, data, headers):
        seen["auth"] = headers.get("Authorization")
        seen["cid"] = data["client_id"]
        return jresp({"access_token": "N", "refresh_token": "R2", "expires_in": 100})

    client, _ = make_client(handler)
    new = run(auth.refresh_credentials(client, auth.Credentials("O", "R1", auth_method=auth.METHOD_DEVICE)))
    assert seen["auth"].startswith("Basic ") and seen["cid"] == auth.CLIENT_ID and new.refresh_token == "R2"


def test_refresh_sem_refresh_token_ou_erro():
    client, _ = make_client(lambda *a: jresp({"error": "x"}, 400))
    with pytest.raises(AuthenticationError):
        run(auth.refresh_credentials(client, auth.Credentials("O", "")))
    with pytest.raises(AuthenticationError):
        run(auth.refresh_credentials(client, auth.Credentials("O", "R")))


def test_is_stale():
    assert auth.Credentials("a", token_expiry=time.time() + 10).is_stale(300)
    assert not auth.Credentials("a", token_expiry=time.time() + 9999).is_stale(300)
    assert not auth.Credentials("a", token_expiry=0).is_stale(300)


def test_login_device_polling_ate_autorizar():
    polls = [
        Response(400, {}, json.dumps({"status": 400, "sub_status": 1002}).encode()),
        Response(400, {}, json.dumps({"error": "authorization_pending"}).encode()),
        jresp({"access_token": "A", "refresh_token": "R", "expires_in": 5, "user": {"userId": 2}}),
    ]

    def handler(method, url, params, data, headers):
        if url.endswith("device_authorization"):
            return jresp(
                {
                    "deviceCode": "dc",
                    "userCode": "ABCD",
                    "verificationUriComplete": "link.tidal.com/ABCD",
                    "interval": 1,
                    "expiresIn": 300,
                }
            )
        return polls.pop(0)

    client, _ = make_client(handler)
    shown, sleeps = [], []

    async def sleep(s):
        sleeps.append(s)

    c = run(auth.login_device(client, show_code=lambda u, code: shown.append((u, code)), sleep=sleep))
    assert (
        c.auth_method == "device_code"
        and shown == [("https://link.tidal.com/ABCD", "ABCD")]
        and len(sleeps) == 2
    )


def test_login_device_recusado_e_expirado():
    def handler(method, url, params, data, headers):
        if url.endswith("device_authorization"):
            return jresp({"deviceCode": "dc", "userCode": "X", "interval": 1, "expiresIn": 300})
        return jresp({"error": "access_denied"}, 400)

    client, _ = make_client(handler)

    async def sleep(_):
        pass

    with pytest.raises(AuthenticationError):
        run(auth.login_device(client, show_code=lambda *a: None, sleep=sleep))

    ticks = iter([0, 1000])  # relógio pula o prazo

    def handler2(method, url, params, data, headers):
        if url.endswith("device_authorization"):
            return jresp({"deviceCode": "dc", "userCode": "X", "interval": 1, "expiresIn": 5})
        return jresp({}, 400)

    client, _ = make_client(handler2)
    with pytest.raises(AuthenticationError):
        run(auth.login_device(client, show_code=lambda *a: None, sleep=sleep, clock=lambda: next(ticks)))


def test_store_arquivo_0600_roundtrip_e_delete(tmp_path):
    path = str(tmp_path / "sub" / "credentials.json")
    store = auth.CredentialStore(path)
    creds = auth.Credentials("tok", "ref", 123.0, "7", "BR", auth.METHOD_PKCE)
    assert store.save(creds) == path
    if os.name == "posix":
        assert oct(os.stat(path).st_mode & 0o777) == "0o600"
    back = store.load()
    assert back.access_token == "tok" and back.auth_method == "pkce" and back.user_id == "7"
    assert store.delete() is True and store.load() is None and store.delete() is False


def test_store_ignora_arquivo_corrompido_ou_sem_token(tmp_path):
    p = tmp_path / "c.json"
    p.write_text("{quebrado")
    assert auth.CredentialStore(str(p)).load() is None
    p.write_text(json.dumps({"access_token": ""}))
    assert auth.CredentialStore(str(p)).load() is None


def test_url_de_login_colada_por_engano_tem_mensagem_propria():
    url = auth.build_pkce_authorize_url("chal", "key")
    for bad in (url, url.replace("https://tidal", "https%253A%252F%252Ftidal")):
        with pytest.raises(ValueError) as e:
            auth.extract_code_from_redirect(bad)
        assert "URL de LOGIN" in str(e.value)
    with pytest.raises(ValueError) as e:
        auth.extract_code_from_redirect(
            "https://login.tidal.com/authorize?redirect_uri=https%253A%252F%252Fx&a=1"
        )
    assert "%25" in str(e.value)


def test_deep_link_do_app_tambem_serve():
    assert auth.extract_code_from_redirect("tidal://login/auth?code=abc123") == "abc123"


def test_fluxo_pkce_custom_usa_redirect_e_state_registrados(monkeypatch):
    monkeypatch.setattr(auth, "_CUSTOM_PKCE_FLOW", True)
    monkeypatch.setattr(auth, "_CLIENT_ID_PKCE_CONFIGURED", "configured-client-id")
    monkeypatch.setattr(auth, "PKCE_REDIRECT_URI", "http://localhost:11112/callback")
    monkeypatch.setattr(auth, "PKCE_SCOPE", "playback search.read")

    url = auth.build_pkce_authorize_url("challenge", "unused", state="state-123")
    params = parse_qs(urlsplit(url).query)

    assert params["redirect_uri"] == ["http://localhost:11112/callback"]
    assert params["state"] == ["state-123"]
    assert params["scope"] == ["playback search.read"]
    assert "client_unique_key" not in params


def test_abertura_do_login_usa_comando_nativo_no_ios(monkeypatch):
    comandos = []
    monkeypatch.setattr(auth, "sys", SimpleNamespace(platform="ios"))
    monkeypatch.setattr(auth.os, "system", lambda command: comandos.append(command) or 0)
    url = "https://login.tidal.com/authorize?redirect_uri=http://localhost:11112/callback"

    assert auth._open_authorization_url(url)
    assert comandos == [f"open {shlex.quote(url)}"]


def test_retorno_pkce_custom_exige_state_correspondente():
    assert (
        auth.extract_code_from_redirect(
            "http://localhost/callback?code=abc&state=expected", expected_state="expected"
        )
        == "abc"
    )
    with pytest.raises(ValueError, match="estado de segurança"):
        auth.extract_code_from_redirect(
            "http://localhost/callback?code=abc&state=wrong", expected_state="expected"
        )
    with pytest.raises(ValueError, match="estado de segurança"):
        auth.extract_code_from_redirect("http://localhost/callback?code=abc", expected_state="expected")


def test_login_pkce_custom_abre_navegador_e_captura_callback_local(monkeypatch):
    monkeypatch.setattr(auth, "_CUSTOM_PKCE_FLOW", True)
    monkeypatch.setattr(auth, "_CLIENT_ID_PKCE_CONFIGURED", "configured-client-id")
    monkeypatch.setattr(auth, "PKCE_SCOPE", "playback")
    monkeypatch.setattr(auth, "_CLIENT_SECRET_PKCE_CONFIGURED", None)
    monkeypatch.setattr(auth, "PKCE_REDIRECT_URI", "http://127.0.0.1:11112/callback")
    callbacks = []

    class FakeCallback:
        def __init__(self, redirect_uri, expected_state):
            self.redirect_uri = redirect_uri
            self.expected_state = expected_state
            self.code = None
            self.error = None
            callbacks.append(self)

        def start(self):
            return None

        def wait(self, timeout):
            return bool(self.code)

        def close(self):
            return None

    monkeypatch.setattr(auth, "_LocalOAuthCallback", FakeCallback)

    seen = {}

    def handler(method, url, params, data, headers):
        seen.update(data)
        return jresp(
            {
                "access_token": "A",
                "refresh_token": "R",
                "expires_in": 3600,
                "user": {"userId": 9, "countryCode": "BR"},
            }
        )

    client, _ = make_client(handler)

    def open_browser(url):
        auth_query = parse_qs(urlsplit(url).query)
        assert auth_query["redirect_uri"] == [auth.PKCE_REDIRECT_URI]
        callbacks[0].code = "local-code" if auth_query["state"][0] == callbacks[0].expected_state else None
        return True

    async def should_not_ask_redirect():
        raise AssertionError("o callback local deveria evitar a colagem manual")

    creds = run(
        auth.login_pkce(
            client,
            show_url=lambda _: None,
            ask_redirect=should_not_ask_redirect,
            open_browser=open_browser,
            callback_timeout_s=2,
        )
    )

    assert creds.access_token == "A"
    assert seen["code"] == "local-code"
    assert seen["code_verifier"]
    assert seen["scope"] == "playback"
    assert "client_secret" not in seen
    assert "client_unique_key" not in seen


def test_redirect_custom_exige_client_id_do_app(monkeypatch):
    monkeypatch.setattr(auth, "_CUSTOM_PKCE_FLOW", True)
    monkeypatch.setattr(auth, "_CLIENT_ID_PKCE_CONFIGURED", None)
    client, _ = make_client(lambda *args, **kwargs: pytest.fail("não deveria fazer requisições"))

    async def ask_redirect():
        return ""

    with pytest.raises(auth.AuthenticationError, match="TIDAL_DL_CLIENT_ID_PKCE"):
        run(
            auth.login_pkce(
                client,
                show_url=lambda _: None,
                ask_redirect=ask_redirect,
            )
        )


def test_login_pkce_repete_pergunta_sem_trocar_o_par_pkce():
    shown, warned, answers = (
        [],
        [],
        iter(
            [
                "https://login.tidal.com/authorize?code_challenge=x",
                "",
                "https://tidal.com/android/login/auth?code=ok123",
            ]
        ),
    )
    seen = {}

    def handler(method, url, params, data, headers):
        seen["verifier"] = data["code_verifier"]
        return jresp({"access_token": "A", "expires_in": 9, "user": {"userId": 1}})

    client, _ = make_client(handler)

    async def ask():
        return next(answers)

    c = run(auth.login_pkce(client, show_url=shown.append, ask_redirect=ask, on_error=warned.append))
    assert c.access_token == "A" and len(shown) == 1 and len(warned) == 2  # uma URL só, dois avisos


def test_login_pkce_desiste_apos_tentativas():
    client, _ = make_client(lambda *a: jresp({}, 400))

    async def ask():
        return "lixo"

    with pytest.raises(ValueError):
        run(auth.login_pkce(client, show_url=lambda u: None, ask_redirect=ask, attempts=2))


def _http_local(url, metodo="GET", corpo=None):
    import http.client

    partes = urlsplit(url)
    conexao = http.client.HTTPConnection(partes.hostname, partes.port, timeout=5)
    conexao.request(
        metodo,
        partes.path or "/",
        body=corpo,
        headers={"Content-Type": "application/x-www-form-urlencoded"} if corpo else {},
    )
    resposta = conexao.getresponse()
    texto = resposta.read().decode("utf-8")
    conexao.close()
    return resposta.status, texto


def test_login_navegador_servidor_local_recebe_retorno_colado_na_pagina():
    # Cliente embutido: sem redirect loopback registrado, a página local
    # (localhost:11112 em produção; porta 0 aqui) recebe a URL final colada
    # na mesma sessão PKCE -- sem prometer retorno automático.
    vistos = {}

    def handler(method, url, params, data, headers):
        vistos.update(data)
        return jresp(
            {
                "access_token": "A",
                "refresh_token": "R",
                "expires_in": 3600,
                "user": {"userId": 9, "countryCode": "BR"},
            }
        )

    client, _ = make_client(handler)
    servidores = []

    def open_browser(url_local):
        assert url_local.startswith("http://localhost:")
        status, pagina = _http_local(url_local)
        assert status == 200
        assert "Autorizar no Tidal" in pagina and "login.tidal.com/authorize" in pagina
        import re

        token = re.search(r"name='token' value='([^']+)'", pagina).group(1)
        # Token errado e retorno sem código não concluem nem derrubam a página.
        status, _ = _http_local(
            url_local + "retorno", "POST", "token=errado&retorno=https://tidal.com/x?code=abc"
        )
        assert status == 400
        status, pagina = _http_local(
            url_local + "retorno", "POST", f"token={token}&retorno=https://tidal.com/sem-codigo"
        )
        assert status == 400 and "code=" in pagina
        status, pagina = _http_local(
            url_local + "retorno",
            "POST",
            f"token={token}&retorno=https://tidal.com/android/login/auth?code=da-pagina",
        )
        assert status == 200 and "Login recebido" in pagina
        return True

    async def nao_perguntar():
        raise AssertionError("o retorno da página local deveria concluir o login")

    creds = run(
        auth.login_pkce(
            client,
            show_url=lambda _: None,
            ask_redirect=nao_perguntar,
            on_servidor=lambda url, automatico: servidores.append((url, automatico)),
            servidor_local=True,
            open_browser=open_browser,
            callback_timeout_s=5,
            porta_servidor_local=0,
        )
    )
    assert creds.access_token == "A"
    assert vistos["code"] == "da-pagina" and vistos["code_verifier"]
    assert servidores and servidores[0][0].startswith("http://localhost:")
    assert servidores[0][1] is False  # embutido: nada de automático prometido


def test_login_navegador_servidor_timeout_e_porta_ocupada_caem_para_colagem():
    import socket

    def handler(method, url, params, data, headers):
        return jresp({"access_token": "A", "expires_in": 9, "user": {"userId": 1}})

    client, _ = make_client(handler)
    avisos = []

    async def ask():
        return "https://tidal.com/android/login/auth?code=manual"

    # Timeout da página local: mesma sessão, colagem no terminal.
    creds = run(
        auth.login_pkce(
            client,
            show_url=lambda _: None,
            ask_redirect=ask,
            on_error=avisos.append,
            servidor_local=True,
            open_browser=lambda _: True,
            callback_timeout_s=0.01,
            porta_servidor_local=0,
        )
    )
    assert creds.access_token == "A"
    assert any("não recebeu o retorno" in aviso for aviso in avisos)

    # Porta ocupada: avisa e cai para a colagem, sem erro fatal.
    ocupada = socket.socket()
    ocupada.bind(("127.0.0.1", 0))
    ocupada.listen(1)
    try:
        servidores = []
        creds = run(
            auth.login_pkce(
                client,
                show_url=lambda _: None,
                ask_redirect=ask,
                on_error=avisos.append,
                on_servidor=lambda url, automatico: servidores.append((url, automatico)),
                servidor_local=True,
                open_browser=lambda _: True,
                callback_timeout_s=0.01,
                porta_servidor_local=ocupada.getsockname()[1],
            )
        )
    finally:
        ocupada.close()
    assert creds.access_token == "A"
    assert servidores == [(None, False)]
    assert any("Não consegui abrir o servidor local" in aviso for aviso in avisos)


def test_login_custom_u_so_mostra_link_sem_abrir_navegador(monkeypatch):
    monkeypatch.setattr(auth, "_CUSTOM_PKCE_FLOW", True)
    monkeypatch.setattr(auth, "_CLIENT_ID_PKCE_CONFIGURED", "configured-client-id")
    monkeypatch.setattr(auth, "PKCE_REDIRECT_URI", "http://localhost:11112/callback")
    mostradas = []
    client, _ = make_client(
        lambda *a: jresp({"access_token": "A", "expires_in": 9, "user": {"userId": 1}})
    )

    async def ask():
        state = parse_qs(urlsplit(mostradas[0]).query)["state"][0]
        return f"http://localhost:11112/callback?code=manual&state={state}"

    creds = run(
        auth.login_pkce(
            client,
            show_url=mostradas.append,
            ask_redirect=ask,
            servidor_local=False,
            abrir_navegador=False,
            open_browser=lambda _: pytest.fail("u não pode abrir o navegador"),
        )
    )
    assert creds.access_token == "A"


def test_cancelar_espera_do_servidor_local_nao_trava():
    # Ctrl+C sob asyncio.run cancela a tarefa: a espera de 300s na thread
    # precisa ser liberada pelo fechamento, não segurar o processo.
    import time as _time

    client, _ = make_client(lambda *a: jresp({"access_token": "A", "expires_in": 9}))

    async def ask():
        return "https://tidal.com/android/login/auth?code=manual"

    async def cenario():
        tarefa = asyncio.create_task(
            auth.login_pkce(
                client,
                show_url=lambda _: None,
                ask_redirect=ask,
                servidor_local=True,
                open_browser=lambda _: True,
                callback_timeout_s=300,
                porta_servidor_local=0,
            )
        )
        await asyncio.sleep(0.2)
        inicio = _time.monotonic()
        tarefa.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tarefa
        return _time.monotonic() - inicio

    assert run(cenario()) < 5


def test_servidor_local_limita_conexoes_simultaneas():
    import socket

    servidor = auth._ServidorAjudaLogin("https://login.tidal.com/authorize?x=1", port=0)
    servidor.start()
    presas = []
    try:
        for _ in range(auth._ServidorLocalLimitado._max_conexoes):
            conexao = socket.create_connection(("127.0.0.1", servidor.port), timeout=5)
            conexao.sendall(b"GET / HTTP/1.1\r\n")  # requisição incompleta, segura a thread
            presas.append(conexao)
        # Acima do teto: conexão recusada/fechada, sem nova thread.
        extra = socket.create_connection(("127.0.0.1", servidor.port), timeout=5)
        extra.sendall(b"GET / HTTP/1.0\r\n\r\n")
        extra.settimeout(5)
        try:
            assert extra.recv(4096) == b""
        except (ConnectionResetError, ConnectionAbortedError):
            pass  # Windows aborta a conexão recusada em vez de fechar limpo
        extra.close()
    finally:
        for conexao in presas:
            conexao.close()
        servidor.close()
