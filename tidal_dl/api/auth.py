"""Autenticação OAuth do Tidal: PKCE (Lossless/Hi-Res) e device-code (AAC).

FLUXOS
------
* **PKCE** (padrão): abre uma URL no navegador e, no fluxo legado, você cola
  a URL final de retorno. Com um app próprio e ``TIDAL_DL_PKCE_REDIRECT_URI``
  configurado para loopback, abre o navegador e captura o retorno
  automaticamente; a colagem manual continua como fallback. Libera LOSSLESS /
  HI_RES / HI_RES_LOSSLESS conforme o plano.
* **Device-code** (``--device``): mostra um código para digitar em
  link.tidal.com. Mais simples, mas o cliente é limitado a AAC ~320 kbps.

As credenciais de cliente abaixo são públicas na comunidade de ferramentas
Tidal (vêm dos apps oficiais). Podem ser trocadas por variáveis de ambiente
(``TIDAL_DL_CLIENT_ID``, ``TIDAL_DL_CLIENT_SECRET``, ``TIDAL_DL_CLIENT_ID_PKCE``,
``TIDAL_DL_CLIENT_SECRET_PKCE``, ``TIDAL_DL_PKCE_REDIRECT_URI``,
``TIDAL_DL_PKCE_SCOPE``) se o Tidal as revogar ou se usar um app próprio.

ARMAZENAMENTO
-------------
Tokens ficam em ``credentials.json`` (permissão 0600) ao lado do config.ini, ou
no keyring do sistema quando ele existe e ``use_keyring`` está ligado
(um serviço por perfil: ``tidal-dl-ultra`` ou ``tidal-dl-ultra:<perfil>``). No
a-Shell não há keyring: o arquivo dentro do sandbox do app é o caminho normal.
É o mesmo modelo do qobuz-dl-ultra (``qobuz_dl/auth.py``, lote 7): padrão de
``disable_keyring`` ligado no iOS, ``TIDAL_DL_DISABLE_KEYRING`` vence o INI e
o ``logout`` apaga de todos os lugares.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import secrets
import shlex
import sys
import threading
import time
import webbrowser
from dataclasses import asdict, dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Awaitable, Callable, Optional
from urllib.parse import parse_qs, urlencode, urlsplit

from tidal_dl.auxiliares.utils import atomic_write_text
from tidal_dl.configuracao.constants import AUTH_URL
from tidal_dl.nucleo.exceptions import AuthenticationError
from tidal_dl.rede.net import HttpClient, error_message

logger = logging.getLogger(__name__)

PKCE_AUTHORIZE_URL = "https://login.tidal.com/authorize"
_REDIRECT_ANDROID = "https://tidal.com/android/login/auth"
_CONFIGURED_PKCE_REDIRECT_URI = (os.environ.get("TIDAL_DL_PKCE_REDIRECT_URI") or "").strip()
PKCE_REDIRECT_URI = _CONFIGURED_PKCE_REDIRECT_URI or _REDIRECT_ANDROID
_CUSTOM_PKCE_FLOW = bool(_CONFIGURED_PKCE_REDIRECT_URI)
SCOPE = "r_usr+w_usr+w_sub"
PKCE_SCOPE = (os.environ.get("TIDAL_DL_PKCE_SCOPE") or "").strip() or None
KEYRING_SERVICE = "tidal-dl-ultra"  # base; com --perfil NOME vira "tidal-dl-ultra:NOME"


def _b64(s: str) -> str:
    return base64.b64decode(s).decode("ascii")


CLIENT_ID = os.environ.get("TIDAL_DL_CLIENT_ID") or _b64("ZlgySnhkbW50WldLMGl4VA==")
CLIENT_SECRET = os.environ.get("TIDAL_DL_CLIENT_SECRET") or _b64(
    "MU5tNUFmREFqeHJnSkZKYktOV0xlQXlLR1ZHbUlOdVhQUExIVlhBdnhBZz0="
)
_CLIENT_ID_PKCE_CONFIGURED = (os.environ.get("TIDAL_DL_CLIENT_ID_PKCE") or "").strip() or None
CLIENT_ID_PKCE = _CLIENT_ID_PKCE_CONFIGURED or _b64("NkJEU1JkcEs5aHFFQlRnVQ==")
_CLIENT_SECRET_PKCE_CONFIGURED = (os.environ.get("TIDAL_DL_CLIENT_SECRET_PKCE") or "").strip() or None
CLIENT_SECRET_PKCE = _CLIENT_SECRET_PKCE_CONFIGURED or _b64(
    "eGV1UG1ZN25icFo5SUliTEFjUTkzc2hrYTFWTmhlVUFxTjZJY3N6alRHOD0="
)

METHOD_PKCE = "pkce"
METHOD_DEVICE = "device_code"


# ---------------------------------------------------------------------------
# Credenciais
# ---------------------------------------------------------------------------


@dataclass
class Credentials:
    access_token: str
    refresh_token: str = ""
    token_expiry: float = 0.0
    user_id: str = ""
    country_code: str = "US"
    auth_method: str = METHOD_PKCE
    extra: dict = field(default_factory=dict)

    def expires_in(self, now: Optional[float] = None) -> float:
        return self.token_expiry - (time.time() if now is None else now)

    def is_stale(self, window: float = 300.0, now: Optional[float] = None) -> bool:
        """True se expira dentro de ``window`` segundos (token_expiry 0 = desconhecido)."""
        return self.token_expiry > 0 and self.expires_in(now) < window

    @classmethod
    def from_dict(cls, d: dict) -> "Credentials":
        return cls(
            access_token=str(d.get("access_token") or ""),
            refresh_token=str(d.get("refresh_token") or ""),
            token_expiry=float(d.get("token_expiry") or 0),
            user_id=str(d.get("user_id") or ""),
            country_code=str(d.get("country_code") or "US"),
            auth_method=str(d.get("auth_method") or METHOD_DEVICE),
            extra=dict(d.get("extra") or {}),
        )

    def to_dict(self) -> dict:
        return asdict(self)


class CredentialStore:
    """Guarda/lê ``Credentials`` (keyring opcional + arquivo 0600)."""

    def __init__(self, path: str, *, use_keyring: bool = False):
        self.path = path
        self.use_keyring = use_keyring

    @property
    def servico_keyring(self) -> str:
        """Um item do keyring por perfil de conta (ver perfil.py)."""
        from tidal_dl.configuracao import perfil

        return perfil.servico_keyring(KEYRING_SERVICE)

    def _keyring(self, *, forcar: bool = False):
        if not self.use_keyring and not forcar:
            return None
        try:
            import keyring

            get_keyring = getattr(keyring, "get_keyring", None)
            if callable(get_keyring):
                backend = get_keyring()
                # Backend fail/null = keyring instalado sem cofre
                # utilizável (ex.: Linux headless): vale como ausente.
                # A classe se chama só "Keyring"; o módulo é que diz
                # (keyring.backends.fail / .null).
                name = (f"{type(backend).__module__}.{type(backend).__name__}").lower()
                if "fail" in name or "null" in name:
                    return None
            return keyring
        except Exception:
            return None

    def save(self, creds: Credentials) -> str:
        """Devolve onde gravou: ``"keyring"`` ou o caminho do arquivo."""
        blob = json.dumps(creds.to_dict(), ensure_ascii=False)
        kr = self._keyring()
        if kr is not None:
            try:
                kr.set_password(self.servico_keyring, "credentials", blob)
                # Registra a pasta do perfil mesmo com o token só no
                # cofre: sem ela `config perfis` omite o perfil recém-
                # autenticado. Sem config.ini de propósito -- a ausência
                # dele ainda dispara o assistente no próximo comando.
                os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
                if os.path.exists(self.path):
                    os.remove(self.path)  # não deixa segredo duplicado em disco
                return "keyring"
            except Exception as exc:
                logger.debug("keyring indisponível (%s); usando arquivo", exc)
        atomic_write_text(self.path, blob, mode=0o600)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        return self.path

    def load(self) -> Optional[Credentials]:
        kr = self._keyring()
        if kr is not None:
            try:
                blob = kr.get_password(self.servico_keyring, "credentials")
                if blob:
                    return Credentials.from_dict(json.loads(blob))
            except Exception:
                pass
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return None
        creds = Credentials.from_dict(data) if isinstance(data, dict) else None
        return creds if creds and creds.access_token else None

    def delete_detalhado(self) -> tuple[bool, list[str]]:
        """Apaga o login de TODOS os lugares; devolve ``(apagou_algo, falhas)``.

        Mesmo com o keyring desligado no config: quem pede logout quer o
        token fora daqui. Falha ao apagar (keyring travado, arquivo sem
        permissão) NÃO é engolida: volta em ``falhas`` para o ``logout``
        não dizer "Token apagado" com o token vivo no cofre, que o
        próximo ``load()`` ressuscitaria. Item ausente não é falha:
        confere antes com ``get_password``/existência do arquivo.
        """
        removed = False
        falhas: list[str] = []
        kr = self._keyring(forcar=True)
        if kr is not None:
            try:
                presente = kr.get_password(self.servico_keyring, "credentials")
            except Exception as exc:
                presente = None
                falhas.append(f"keyring ilegível ({exc})")
            if presente:
                try:
                    kr.delete_password(self.servico_keyring, "credentials")
                    if kr.get_password(self.servico_keyring, "credentials"):
                        falhas.append("o token continua no keyring após apagar")
                    else:
                        removed = True
                except Exception as exc:
                    falhas.append(f"não foi possível apagar do keyring ({exc})")
        if os.path.exists(self.path):
            try:
                os.remove(self.path)
                removed = True
            except OSError as exc:
                falhas.append(f"não foi possível apagar {self.path} ({exc})")
        return removed, falhas

    def delete(self) -> bool:
        """True só se apagou algo e nada falhou (ver ``delete_detalhado``)."""
        removed, falhas = self.delete_detalhado()
        return removed and not falhas


# ---------------------------------------------------------------------------
# Parsing de tokens
# ---------------------------------------------------------------------------


def _creds_from_token_body(body: dict, method: str, *, previous: Optional[Credentials] = None) -> Credentials:
    if "access_token" not in body:
        raise AuthenticationError("Resposta de token sem access_token")
    user = body.get("user") or {}
    return Credentials(
        access_token=body["access_token"],
        refresh_token=body.get("refresh_token") or (previous.refresh_token if previous else ""),
        token_expiry=time.time() + float(body.get("expires_in") or 0),
        user_id=str(user.get("userId") or (previous.user_id if previous else "")),
        country_code=str(user.get("countryCode") or (previous.country_code if previous else "US")),
        auth_method=method,
    )


def _basic(client_id: str, secret: str) -> dict:
    token = base64.b64encode(f"{client_id}:{secret}".encode()).decode("ascii")
    return {"Authorization": f"Basic {token}"}


async def _post_form(http: HttpClient, path: str, data: dict, headers: Optional[dict] = None):
    return await http.request("POST", f"{AUTH_URL}/{path}", data=data, headers=headers)


# ---------------------------------------------------------------------------
# PKCE
# ---------------------------------------------------------------------------


def generate_pkce_pair() -> tuple[str, str, str]:
    """``(verifier, challenge_S256, client_unique_key)``."""
    verifier = base64.urlsafe_b64encode(os.urandom(32)).rstrip(b"=").decode("ascii")
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    return verifier, challenge, secrets.token_hex(8)


def build_pkce_authorize_url(challenge: str, unique_key: str, *, state: Optional[str] = None) -> str:
    params = {
        "response_type": "code",
        "redirect_uri": PKCE_REDIRECT_URI,
        "client_id": CLIENT_ID_PKCE,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if _CUSTOM_PKCE_FLOW:
        if PKCE_SCOPE:
            params["scope"] = PKCE_SCOPE
        if state:
            params["state"] = state
    else:
        params.update(
            {
                "lang": "EN",
                "appMode": "android",
                "client_unique_key": unique_key,
                "restrict_signup": "true",
            }
        )
    # safe=":/": o redirect_uri fica LEGÍVEL (sem %3A/%2F). Assim a URL não tem
    # nenhum "%" e não pode ser recodificada por terminal/navegador (o a-Shell e
    # o Safari transformavam %3A em %253A, o Tidal recusava o redirect_uri e o
    # login nunca terminava).
    return f"{PKCE_AUTHORIZE_URL}?{urlencode(params, safe=':/')}"


def uses_local_pkce_callback() -> bool:
    """True quando o redirect configurado pode ser recebido neste dispositivo."""
    try:
        parsed = urlsplit(PKCE_REDIRECT_URI)
        return (
            parsed.scheme == "http"
            and parsed.hostname in {"localhost", "127.0.0.1"}
            and parsed.port is not None
            and parsed.port > 0
            and bool(parsed.path)
            and not parsed.query
            and not parsed.fragment
            and not parsed.username
            and not parsed.password
        )
    except ValueError:
        return False


def _open_authorization_url(url: str) -> bool:
    """Abre a autorização no navegador padrão, inclusive pelo comando nativo do a-Shell."""
    try:
        if sys.platform == "ios":
            return os.system(f"open {shlex.quote(url)}") == 0
        return bool(webbrowser.open(url))
    except Exception:
        return False


def extract_code_from_redirect(redirect_url: str, *, expected_state: Optional[str] = None) -> str:
    """Tira o ``code`` da URL colada (aceita também só o código puro)."""
    value = (redirect_url or "").strip()
    if not value:
        raise ValueError("Nada foi colado.")
    parts = urlsplit(value)
    if "code_challenge=" in value or (
        parts.netloc.endswith("login.tidal.com") and parts.path.startswith("/authorize")
    ):
        hint = (
            " (o '%25' mostra que a URL foi recodificada: abra a URL de novo, sem editar)"
            if "%25" in value
            else ""
        )
        raise ValueError(
            "Você colou a URL de LOGIN (a que o programa mostrou), não a de RETORNO"
            f"{hint}. Abra-a no navegador, ENTRE na conta, autorize e só então copie a URL "
            "final da barra de endereço (começa com https://tidal.com/android/login/auth?code=...)."
        )
    query = parse_qs(parts.query)
    if expected_state is not None:
        states = query.get("state") or []
        if not states or not secrets.compare_digest(states[0], expected_state):
            raise ValueError("O estado de segurança do retorno não confere; inicie o login novamente.")
    errors = query.get("error") or []
    if errors:
        raise ValueError("O login TIDAL foi cancelado ou recusado.")
    if "code=" not in value:
        if expected_state is not None:
            raise ValueError("O retorno OAuth não contém o código de autorização.")
        if "/" not in value and "?" not in value and len(value) >= 16:
            return value  # o usuário colou só o código
        raise ValueError(
            "A URL colada não tem 'code='. Copie a URL COMPLETA da barra de "
            "endereço depois que o Tidal redirecionar (a página pode dar 404)."
        )
    codes = query.get("code")
    if not codes:
        raise ValueError("A URL colada não tem o parâmetro 'code'.")
    return codes[0]


class _LocalOAuthCallback:
    """Recebe um callback OAuth loopback sem registrar query strings ou códigos."""

    def __init__(self, redirect_uri: str, expected_state: str):
        parsed = urlsplit(redirect_uri)
        if (
            parsed.scheme != "http"
            or parsed.hostname not in {"localhost", "127.0.0.1"}
            or parsed.port is None
            or parsed.port <= 0
            or not parsed.path
            or parsed.query
            or parsed.fragment
            or parsed.username
            or parsed.password
        ):
            raise ValueError("O redirect automático precisa usar http://localhost:<porta>/<caminho>.")
        self.host = "127.0.0.1" if parsed.hostname == "localhost" else parsed.hostname
        self.port = parsed.port
        self.path = parsed.path
        self.expected_state = expected_state
        self.code: Optional[str] = None
        self.error: Optional[str] = None
        self.received = threading.Event()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - API da stdlib
                request = urlsplit(self.path)
                if request.path != owner.path:
                    self._reply(404, "Caminho de retorno inválido.")
                    return
                query = parse_qs(request.query)
                states = query.get("state") or []
                if not states or not secrets.compare_digest(states[0], owner.expected_state):
                    self._reply(400, "Retorno de login inválido. Volte ao terminal.")
                    return
                errors = query.get("error") or []
                codes = query.get("code") or []
                if errors:
                    owner.error = "cancelled"
                elif codes:
                    owner.code = codes[0]
                else:
                    owner.error = "missing_code"
                owner.received.set()
                self._reply(
                    200,
                    "Login concluído. Você pode voltar ao TIDAL-DL-ULTRA e fechar esta página.",
                )

            def _reply(self, status: int, message: str) -> None:
                body = (
                    "<!doctype html><html lang='pt-BR'><meta charset='utf-8'>"
                    "<title>TIDAL-DL-ULTRA</title><body><p>" + message + "</p></body></html>"
                ).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                # O caminho de retorno contém o código OAuth; nunca o registrar.
                return

        self.server = HTTPServer((self.host, self.port), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.started = False

    def start(self) -> None:
        self.thread.start()
        self.started = True

    def wait(self, timeout: float) -> bool:
        return self.received.wait(timeout)

    def close(self) -> None:
        if self.started:
            self.server.shutdown()
        self.server.server_close()
        if self.thread.is_alive():
            self.thread.join(timeout=1)


async def exchange_pkce_code(http: HttpClient, code: str, verifier: str, unique_key: str) -> Credentials:
    data = {
        "code": code,
        "client_id": CLIENT_ID_PKCE,
        "grant_type": "authorization_code",
        "redirect_uri": PKCE_REDIRECT_URI,
        "code_verifier": verifier,
    }
    if _CUSTOM_PKCE_FLOW:
        if PKCE_SCOPE:
            data["scope"] = PKCE_SCOPE
        if _CLIENT_SECRET_PKCE_CONFIGURED:
            data["client_secret"] = _CLIENT_SECRET_PKCE_CONFIGURED
    else:
        data["scope"] = SCOPE
        data["client_unique_key"] = unique_key
    resp = await _post_form(
        http,
        "token",
        data,
    )
    if resp.status >= 400:
        raise AuthenticationError(f"Troca do código PKCE falhou: {error_message(resp)}")
    return _creds_from_token_body(resp.json(), METHOD_PKCE)


async def login_pkce(
    http: HttpClient,
    *,
    show_url: Callable[[str], None],
    ask_redirect: Callable[[], Awaitable[str]],
    on_error: Optional[Callable[[str], None]] = None,
    attempts: int = 3,
    open_browser: Optional[Callable[[str], bool]] = None,
    callback_timeout_s: float = 300.0,
) -> Credentials:
    """PKCE compatível com callback local e, como fallback, colagem manual.

    Se a URL colada estiver errada, avisa (``on_error``) e pergunta de novo até
    ``attempts`` vezes SEM gerar outro par PKCE: o link já aberto no navegador
    continua válido, então o usuário não precisa refazer o login do zero.
    """
    if _CUSTOM_PKCE_FLOW and not _CLIENT_ID_PKCE_CONFIGURED:
        raise AuthenticationError("Configure TIDAL_DL_CLIENT_ID_PKCE junto com TIDAL_DL_PKCE_REDIRECT_URI.")
    verifier, challenge, unique_key = generate_pkce_pair()
    state = secrets.token_urlsafe(24) if _CUSTOM_PKCE_FLOW else None
    url = build_pkce_authorize_url(challenge, unique_key, state=state)
    show_url(url)

    if _CUSTOM_PKCE_FLOW:
        opener = open_browser or _open_authorization_url
        if uses_local_pkce_callback():
            callback: Optional[_LocalOAuthCallback] = None
            candidate: Optional[_LocalOAuthCallback] = None
            try:
                candidate = _LocalOAuthCallback(PKCE_REDIRECT_URI, state or "")
                candidate.start()
                callback = candidate
            except (OSError, RuntimeError) as exc:
                if candidate is not None:
                    candidate.close()
                if on_error:
                    on_error(f"Não consegui abrir o callback local ({exc}); use o retorno manual.")
            if callback is not None:
                try:
                    try:
                        opened = await asyncio.to_thread(opener, url)
                    except Exception:
                        opened = False
                    if opened and await asyncio.to_thread(callback.wait, callback_timeout_s):
                        if callback.error:
                            raise AuthenticationError("O login TIDAL foi cancelado ou retornou sem código.")
                        if callback.code:
                            return await exchange_pkce_code(http, callback.code, verifier, unique_key)
                    if on_error:
                        on_error(
                            "Não recebi o retorno automático; você ainda pode colar a URL final do navegador."
                        )
                finally:
                    await asyncio.to_thread(callback.close)
        else:
            try:
                await asyncio.to_thread(opener, url)
            except Exception:
                pass

    last: Optional[ValueError] = None
    for attempt in range(max(1, attempts)):
        try:
            code = extract_code_from_redirect(await ask_redirect(), expected_state=state)
        except ValueError as exc:
            last = exc
            if on_error and attempt < attempts - 1:
                on_error(str(exc))
            continue
        return await exchange_pkce_code(http, code, verifier, unique_key)
    assert last is not None
    raise last


# ---------------------------------------------------------------------------
# Device code
# ---------------------------------------------------------------------------


async def request_device_code(http: HttpClient) -> dict:
    resp = await _post_form(http, "device_authorization", {"client_id": CLIENT_ID, "scope": SCOPE})
    if resp.status >= 400:
        raise AuthenticationError(f"device_authorization falhou: {error_message(resp)}")
    return resp.json()


async def poll_device_code(http: HttpClient, device_code: str) -> tuple[str, Optional[Credentials]]:
    """``("ok", creds)`` | ``("pending", None)`` | ``("error", None)``."""
    resp = await _post_form(
        http,
        "token",
        {
            "client_id": CLIENT_ID,
            "device_code": device_code,
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "scope": SCOPE,
        },
        headers=_basic(CLIENT_ID, CLIENT_SECRET),
    )
    body = resp.json()
    if resp.status == 200 and isinstance(body, dict) and "access_token" in body:
        return "ok", _creds_from_token_body(body, METHOD_DEVICE)
    if isinstance(body, dict) and (
        body.get("sub_status") == 1002 or body.get("error") == "authorization_pending"
    ):
        return "pending", None
    return "error", None


async def login_device(
    http: HttpClient,
    *,
    show_code: Callable[[str, str], None],
    sleep: Callable[[float], Awaitable[None]],
    clock: Callable[[], float] = time.monotonic,
) -> Credentials:
    """Device-code: chama ``show_code(url, user_code)`` e faz polling até autorizar."""
    info = await request_device_code(http)
    url = str(info.get("verificationUriComplete") or info.get("verificationUri") or "")
    if url and not url.startswith("http"):
        url = f"https://{url}"
    show_code(url, str(info.get("userCode") or ""))
    interval = max(1.0, float(info.get("interval") or 2))
    deadline = clock() + float(info.get("expiresIn") or 300)
    while clock() < deadline:
        state, creds = await poll_device_code(http, str(info["deviceCode"]))
        if state == "ok" and creds:
            return creds
        if state == "error":
            raise AuthenticationError("Autorização recusada ou inválida.")
        await sleep(interval)
    raise AuthenticationError("O código expirou antes de ser autorizado.")


# ---------------------------------------------------------------------------
# Refresh
# ---------------------------------------------------------------------------


async def refresh_credentials(http: HttpClient, creds: Credentials) -> Credentials:
    """Renova o access_token com o par de cliente que o emitiu."""
    if not creds.refresh_token:
        raise AuthenticationError("Sem refresh_token: faça login de novo (tidal-dl login).")
    if creds.auth_method == METHOD_PKCE:
        data = {
            "client_id": CLIENT_ID_PKCE,
            "refresh_token": creds.refresh_token,
            "grant_type": "refresh_token",
        }
        if _CUSTOM_PKCE_FLOW:
            if PKCE_SCOPE:
                data["scope"] = PKCE_SCOPE
            if _CLIENT_SECRET_PKCE_CONFIGURED:
                data["client_secret"] = _CLIENT_SECRET_PKCE_CONFIGURED
        else:
            data["scope"] = SCOPE
            data["client_secret"] = CLIENT_SECRET_PKCE
        headers = None
    else:
        data = {
            "client_id": CLIENT_ID,
            "refresh_token": creds.refresh_token,
            "grant_type": "refresh_token",
            "scope": SCOPE,
        }
        headers = _basic(CLIENT_ID, CLIENT_SECRET)
    resp = await _post_form(http, "token", data, headers)
    if resp.status >= 400:
        raise AuthenticationError(f"Renovação do token falhou: {error_message(resp)}")
    return _creds_from_token_body(resp.json(), creds.auth_method, previous=creds)
