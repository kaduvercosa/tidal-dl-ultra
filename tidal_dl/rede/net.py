"""Camada HTTP do tidal-dl-ultra.

DESIGN
------
Todo o projeto fala com a rede por UMA interface pequena (``Backend``):

  * ``request()``  -> ``Response`` (status, headers, bytes, .json())
  * ``stream()``   -> context manager assíncrono que entrega chunks

A implementação real (``HttpxBackend``) usa ``httpx`` -- pacote Python puro,
que instala no a-Shell. Os testes injetam um ``FakeBackend`` e por isso a
lógica de API/downloader é testável sem rede e sem httpx instalado.

``HttpClient`` acrescenta o que toda chamada precisa: limite de requisições
por minuto, retry com backoff em erro de rede/5xx/429 (respeitando
``Retry-After``) e mapeamento de status para exceções do projeto.
"""

from __future__ import annotations

import asyncio
import contextlib
import json as _json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Optional, Protocol
from urllib.parse import urlsplit, urlunsplit

from tidal_dl.auxiliares.demora import motivo_de_status, vigia_padrao, vigiar_async
from tidal_dl.nucleo.exceptions import (
    ApiError,
    AuthenticationError,
    ForbiddenError,
    RateLimitError,
    ResourceNotFoundError,
    TidalDLException,
)

logger = logging.getLogger(__name__)


def _user_agent() -> str:
    """UA honesto com a versão instalada (não um ``0.1`` congelado)."""
    try:
        from importlib.metadata import version

        return f"tidal-dl-ultra/{version('tidal-dl-ultra')}"
    except Exception:
        return "tidal-dl-ultra"


USER_AGENT = _user_agent()


class NetworkError(TidalDLException):
    """Falha de transporte (DNS, conexão, timeout, TLS)."""


@dataclass
class Response:
    status: int
    headers: dict = field(default_factory=dict)
    content: bytes = b""

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        try:
            return _json.loads(self.content.decode("utf-8")) if self.content else {}
        except (ValueError, UnicodeDecodeError):
            return {}

    def header(self, name: str, default: str = "") -> str:
        lname = name.lower()
        for k, v in self.headers.items():
            if k.lower() == lname:
                return str(v)
        return default


class StreamResponse(Protocol):
    status: int
    headers: dict

    def iter_chunks(self, size: int) -> AsyncIterator[bytes]: ...


class Backend(Protocol):
    async def request(
        self,
        method: str,
        url: str,
        *,
        params: Optional[dict] = None,
        data: Optional[dict] = None,
        headers: Optional[dict] = None,
        timeout: Optional[float] = None,
    ) -> Response: ...

    def stream(
        self, url: str, *, headers: Optional[dict] = None, timeout: Optional[float] = None
    ) -> "contextlib.AbstractAsyncContextManager[StreamResponse]": ...

    async def aclose(self) -> None: ...


# ---------------------------------------------------------------------------
# Backend real (httpx)
# ---------------------------------------------------------------------------


def limites_conexoes(max_workers: int = 3) -> tuple[int, int]:
    """(conexões, keepalive) do httpx pelo orçamento de downloads.

    Segmentos/partes dividem ~16 conexões; letra/gênero/capa/API em
    prefetch somam por worker. Fixo em 20/10, a fila invisível era do
    httpx com workers/segmentos altos; agora escala até 32/16.
    """
    total = min(32, max(20, 16 + 2 * max(1, int(max_workers or 1))))
    return total, total // 2


class HttpxBackend:
    """Backend baseado em ``httpx`` (import tardio: o módulo carrega sem ele)."""

    def __init__(
        self,
        *,
        timeout: float = 30.0,
        verify: bool = True,
        proxy: str = "",
        max_connections: Optional[int] = None,
        max_workers: int = 3,
    ):
        import httpx  # noqa: PLC0415 - import tardio de propósito

        self._httpx = httpx
        try:
            import h2  # noqa: F401

            self._http2 = True
        except Exception:
            self._http2 = False
        conexoes, keepalive = limites_conexoes(max_workers)
        if max_connections:
            conexoes = max(1, int(max_connections))
            keepalive = max(1, conexoes // 2)
        self.max_connections = conexoes
        self.max_keepalive_connections = keepalive
        kwargs: dict[str, Any] = {}
        if proxy:
            # httpx >= 0.26 usa proxy=; versões antigas, proxies=.
            try:
                self._client = httpx.AsyncClient(
                    http2=self._http2,
                    follow_redirects=True,
                    timeout=httpx.Timeout(timeout, connect=15.0),
                    verify=verify,
                    proxy=proxy,
                    headers={"User-Agent": USER_AGENT},
                    limits=httpx.Limits(max_connections=conexoes, max_keepalive_connections=keepalive),
                )
                return
            except TypeError:
                kwargs["proxies"] = proxy
        self._client = httpx.AsyncClient(
            http2=self._http2,
            follow_redirects=True,
            timeout=httpx.Timeout(timeout, connect=15.0),
            verify=verify,
            headers={"User-Agent": USER_AGENT},
            limits=httpx.Limits(max_connections=conexoes, max_keepalive_connections=keepalive),
            **kwargs,
        )

    async def request(self, method, url, *, params=None, data=None, headers=None, timeout=None):
        try:
            r = await self._client.request(
                method,
                url,
                params=params,
                data=data,
                headers=headers,
                timeout=timeout if timeout is not None else httpx_default(self._httpx),
            )
        except self._httpx.HTTPError as exc:
            raise NetworkError(f"{type(exc).__name__}: {exc}") from exc
        return Response(r.status_code, dict(r.headers), r.content)

    @contextlib.asynccontextmanager
    async def stream(self, url, *, headers=None, timeout=None):
        try:
            async with self._client.stream(
                "GET",
                url,
                headers=headers,
                timeout=timeout if timeout is not None else httpx_default(self._httpx),
            ) as r:
                yield _HttpxStream(r, self._httpx)
        except self._httpx.HTTPError as exc:
            raise NetworkError(f"{type(exc).__name__}: {exc}") from exc

    async def aclose(self) -> None:
        await self._client.aclose()


def httpx_default(httpx_mod):
    return httpx_mod.USE_CLIENT_DEFAULT


class _HttpxStream:
    def __init__(self, response, httpx_mod):
        self._r = response
        self._httpx = httpx_mod
        self.status = response.status_code
        self.headers = dict(response.headers)

    async def iter_chunks(self, size: int):
        try:
            async for chunk in self._r.aiter_bytes(size):
                yield chunk
        except self._httpx.HTTPError as exc:
            raise NetworkError(f"{type(exc).__name__}: {exc}") from exc


# ---------------------------------------------------------------------------
# Limitador simples (intervalo mínimo entre requisições)
# ---------------------------------------------------------------------------


class RateLimiter:
    def __init__(self, per_minute: int = 240, *, clock=time.monotonic, sleep=asyncio.sleep):
        self._interval = 60.0 / per_minute if per_minute and per_minute > 0 else 0.0
        self._clock, self._sleep = clock, sleep
        self._next = 0.0
        self._lock: Optional[asyncio.Lock] = None

    async def wait(self) -> None:
        if not self._interval:
            return
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            now = self._clock()
            if now < self._next:
                espera = self._next - now
                if espera >= 4.0:
                    from tidal_dl.auxiliares import events as _events

                    _events.espera_demora(motivo="aguardando_vaga", espera_s=espera)
                async with vigiar_async(
                    "aguardando vaga", motivo="aguardando_vaga", espera_conhecida=espera
                ) as espera_demora:
                    if self._sleep is asyncio.sleep:
                        await vigia_padrao().dormir_async(espera, espera_demora)
                    else:
                        await self._sleep(espera)
                now = self._clock()
            self._next = max(now, self._next) + self._interval


# ---------------------------------------------------------------------------
# Cliente
# ---------------------------------------------------------------------------

_STATUS_EXC = {401: AuthenticationError, 403: ForbiddenError, 404: ResourceNotFoundError}


def error_message(resp: Response) -> str:
    body = resp.json()
    if isinstance(body, dict):
        for key in ("userMessage", "error_description", "description", "message", "error"):
            if body.get(key):
                return str(body[key])
    return f"HTTP {resp.status}"


def raise_for_status(resp: Response) -> None:
    """Converte status >= 400 na exceção certa do projeto."""
    if resp.status < 400:
        return
    msg = error_message(resp)
    if resp.status == 429:
        try:
            retry_after = float(resp.header("Retry-After", "0") or 0)
        except ValueError:
            retry_after = 0.0
        raise RateLimitError(msg, retry_after=retry_after)
    exc = _STATUS_EXC.get(resp.status)
    if exc:
        raise exc(msg)
    raise ApiError(resp.status, msg)


def _servico_da_url(url: str) -> str:
    """Nome do serviço pelo host (nunca URL/query/token na linha)."""
    try:
        host = (urlsplit(str(url or "")).hostname or "").lower()
    except (ValueError, AttributeError):
        return ""
    for trecho, nome in (
        ("tidal", "Tidal"),
        ("apple", "Apple"),
        ("mzstatic", "Apple"),
        ("musicbrainz", "MusicBrainz"),
        ("lrclib", "LRCLIB"),
        ("musixmatch", "Musixmatch"),
        ("google", "Google Tradutor"),
        ("pypi", "PyPI"),
    ):
        if trecho in host:
            return nome
    return host


class HttpClient:
    """Backend + rate limit + retry. Não conhece a API do Tidal."""

    def __init__(
        self,
        backend: Backend,
        *,
        requests_per_minute: int = 240,
        retries: int = 3,
        base_delay: float = 1.0,
        sleep=asyncio.sleep,
        clock=time.monotonic,
    ):
        self.backend = backend
        self._limiter = RateLimiter(requests_per_minute, clock=clock, sleep=sleep)
        self._limitador_ponte = None
        if clock is time.monotonic and sleep is asyncio.sleep and requests_per_minute:
            from tidal_dl.auxiliares.utilidades import criar_limitador

            taxa = max(1.0, requests_per_minute / 60.0)
            periodo = max(1.0, 60.0 / requests_per_minute)
            self._limitador_ponte = criar_limitador(taxa, periodo)
        self._retries = max(1, retries)
        self._base_delay = base_delay
        self._sleep = sleep

    async def _esperar_limite(self) -> None:
        if self._limitador_ponte is not None:
            async with self._limitador_ponte:
                pass
        else:
            await self._limiter.wait()

    async def request(
        self,
        method: str,
        url: str,
        *,
        params: Optional[dict] = None,
        data: Optional[dict] = None,
        headers: Optional[dict] = None,
        timeout: Optional[float] = None,
        retry: bool = True,
    ) -> Response:
        """Faz a requisição com retry em rede/5xx/429. NÃO levanta por 4xx
        (quem chama decide, p.ex. para tentar refresh de token no 401)."""
        attempts = self._retries if retry else 1
        resp: Optional[Response] = None
        servico = _servico_da_url(url)
        for attempt in range(1, attempts + 1):
            await self._esperar_limite()
            try:
                async with vigiar_async(
                    "aguardando resposta",
                    servico=servico,
                    tentativa=attempt if attempt > 1 else None,
                    total_tentativas=attempts if attempt > 1 else None,
                ):
                    resp = await self.backend.request(
                        method, url, params=params, data=data, headers=headers, timeout=timeout
                    )
            except NetworkError as exc:
                if attempt >= attempts:
                    raise
                logger.debug("rede falhou (%s), tentativa %d/%d", exc, attempt, attempts)
                await self._esperar_retry(
                    self._base_delay * 2 ** (attempt - 1),
                    servico=servico,
                    motivo="sem_resposta",
                    tentativa=attempt + 1,
                    total=attempts,
                )
                continue
            if (resp.status == 429 or resp.status >= 500) and attempt < attempts:
                try:
                    wait = float(resp.header("Retry-After", "0") or 0)
                except ValueError:
                    wait = 0.0
                wait = max(wait, self._base_delay * 2 ** (attempt - 1))
                logger.debug("HTTP %s; nova tentativa em %.1fs", resp.status, wait)
                await self._esperar_retry(
                    min(wait, 60.0),
                    servico=servico,
                    motivo=motivo_de_status(resp.status),
                    tentativa=attempt + 1,
                    total=attempts,
                )
                continue
            return resp
        assert resp is not None
        return resp

    def stream(self, url: str, *, headers: Optional[dict] = None, timeout: Optional[float] = None):
        return self.backend.stream(url, headers=headers, timeout=timeout)

    @contextlib.asynccontextmanager
    async def stream_com_politica(
        self, url: str, *, headers: Optional[dict] = None, timeout: Optional[float] = None
    ):
        """Stream com a mesma política do ``request``: limite + retry.

        Para consultas (JSON da Apple via ultra-core 0.9.2), que antes
        iam pelo ``request``: cada tentativa passa pelo limitador e
        429/5xx fecha a resposta, espera o ``Retry-After`` e abre um
        stream novo, sem antecipar a leitura do corpo. Erro de rede ao
        abrir também repete; erro no meio do corpo sobe p/ quem lê.
        """
        servico = _servico_da_url(url)
        for attempt in range(1, self._retries + 1):
            await self._esperar_limite()
            contexto = self.backend.stream(url, headers=headers, timeout=timeout)
            try:
                async with vigiar_async("aguardando resposta", servico=servico):
                    resp = await contexto.__aenter__()
            except NetworkError:
                if attempt >= self._retries:
                    raise
                await self._esperar_retry(
                    self._base_delay * 2 ** (attempt - 1),
                    servico=servico,
                    motivo="sem_resposta",
                    tentativa=attempt + 1,
                    total=self._retries,
                )
                continue
            status = int(getattr(resp, "status", 0) or 0)
            if (status == 429 or status >= 500) and attempt < self._retries:
                cabecalhos = getattr(resp, "headers", {}) or {}
                bruto = cabecalhos.get("Retry-After") or cabecalhos.get("retry-after") or 0
                try:
                    wait = float(bruto or 0)
                except (TypeError, ValueError):
                    wait = 0.0
                wait = max(wait, self._base_delay * 2 ** (attempt - 1))
                await contexto.__aexit__(None, None, None)
                logger.debug("HTTP %s; nova tentativa em %.1fs", status, wait)
                await self._esperar_retry(
                    min(wait, 60.0),
                    servico=servico,
                    motivo=motivo_de_status(status),
                    tentativa=attempt + 1,
                    total=self._retries,
                )
                continue
            try:
                yield resp
            finally:
                await contexto.__aexit__(None, None, None)
            return

    async def _esperar_retry(
        self, espera: float, *, servico: str, motivo: str, tentativa: int, total: int
    ) -> None:
        """Espera conhecida entre tentativas: >= 4 s avisa já, com contagem.

        O banner do Atalho recebe o prazo pela fase (o vigia não
        desenha lá): contagem da próxima tentativa em <= 32 chars.
        """
        from tidal_dl.auxiliares import events as _events

        _events.espera_demora(servico=servico, tentativa=tentativa, tentativas=total, espera_s=espera)
        async with vigiar_async(
            "aguardando nova tentativa",
            servico=servico,
            motivo=motivo,
            tentativa=tentativa,
            total_tentativas=total,
            espera_conhecida=espera,
        ) as espera_demora:
            if self._sleep is asyncio.sleep:
                await vigia_padrao().dormir_async(espera, espera_demora)
            else:
                await self._sleep(espera)

    async def aclose(self) -> None:
        await self.backend.aclose()


def create_client(**kwargs: Any) -> HttpClient:
    """Cria o cliente real. Falha com mensagem clara se httpx faltar."""
    try:
        backend = HttpxBackend(
            timeout=kwargs.pop("timeout", 30.0),
            verify=kwargs.pop("verify", True),
            proxy=kwargs.pop("proxy", "") or "",
            max_connections=kwargs.pop("max_connections", None),
            max_workers=kwargs.pop("max_workers", 3),
        )
    except ImportError as exc:  # pragma: no cover
        raise TidalDLException("O pacote 'httpx' não está instalado. Rode: pip install httpx") from exc
    return HttpClient(backend, **kwargs)


ESQUEMAS_PROXY = ("http", "https", "socks5", "socks5h")


def _ocultar_credenciais(url: str) -> str:
    """``http://user:senha@host:8080`` -> ``http://***@host:8080``."""
    try:
        partes = urlsplit(url)
    except ValueError:
        return "<proxy inválido>"
    if "@" not in partes.netloc:
        return url
    host = partes.netloc.rsplit("@", 1)[1]
    return urlunsplit(partes._replace(netloc=f"***@{host}"))


def validar_proxy(texto: Any) -> str:
    """URL do proxy limpa, ou "" se vazia. ``NetworkError`` se inválida.

    Mesmas regras do qobuz-dl-ultra (``rede.validar_proxy``): aceita
    http/https/socks5/socks5h; sem esquema (``host:8080``) assume http://;
    senha no endereço nunca aparece na mensagem de erro.
    """
    bruto = (str(texto) if texto is not None else "").strip()
    if not bruto or bruto.lower() in ("0", "off", "no", "none", "sem", "false"):
        return ""
    if "://" not in bruto:
        bruto = f"http://{bruto}"
    try:
        partes = urlsplit(bruto)
        _ = partes.port  # levanta ValueError se a porta for inválida
    except ValueError:
        raise NetworkError("proxy inválido (porta?). Exemplo: --proxy http://127.0.0.1:8080") from None
    if partes.scheme.lower() not in ESQUEMAS_PROXY or not partes.hostname:
        raise NetworkError(
            f"proxy inválido: {_ocultar_credenciais(bruto)!r}. Use "
            "http://, https://, socks5:// ou socks5h:// (ex.: http://127.0.0.1:8080)."
        )
    return bruto


def proxy_efetivo(settings: Any) -> str:
    """Proxy efetivo: --proxy > TIDAL_DL_PROXY > config.ini > HTTPS_PROXY
    > ALL_PROXY.

    A mesma precedência do qobuz-dl-ultra (``rede.configurar``) e dos hooks
    dos dois programas (flag > ambiente > config.ini).
    """
    bruto = (
        getattr(settings, "proxy_cli", "")
        or os.environ.get("TIDAL_DL_PROXY", "")
        or getattr(settings, "proxy", "")
        or os.environ.get("HTTPS_PROXY", "")
        or os.environ.get("https_proxy", "")
        or os.environ.get("ALL_PROXY", "")
        or os.environ.get("all_proxy", "")
    )
    return validar_proxy(bruto)


_proxy_aplicado = False  # o CLI já resolveu --proxy/config (não é só import)
_proxy_explicito = False  # override --proxy/TIDAL_DL_PROXY (vence o perfil)
_proxy_aplicado_valor = ""  # proxy que foi parar no ambiente ("" = nenhum)
_proxy_origem = ""  # explicito | perfil | sistema | "" (nenhum)
_proxy_herdado = ""  # HTTPS_PROXY/ALL_PROXY de antes da sobrescrita


def proxy_aplicado() -> bool:
    """O CLI já aplicou o proxy efetivo neste processo?

    A consulta de nome da fila usa isto p/ não reconfigurar a rede:
    com o proxy aplicado, o `urlopen` comum já o respeita; sem ele
    (porta leve), o proxy do config vale só num opener local.
    """
    return _proxy_aplicado


def proxy_explicito() -> bool:
    """O proxy aplicado veio de override (--proxy/TIDAL_DL_PROXY)?

    Override explícito vence até o proxy do perfil gravado no item
    da fila; sem ele, o aplicado é só o do perfil ativo e a consulta
    de nome de um item de outro perfil usa o proxy dele (opener
    local, sem tocar no ambiente do download).
    """
    return _proxy_explicito


def proxy_aplicado_valor() -> str:
    """Proxy que `aplicar_proxy_ambiente` pôs no ambiente ("" = nenhum)."""
    return _proxy_aplicado_valor


def proxy_origem() -> str:
    """De onde veio o proxy aplicado: explicito, perfil, sistema ou "".

    A consulta de nome de item de outro perfil precisa distinguir:
    proxy só herdado do sistema (HTTPS_PROXY) continua valendo p/
    item sem proxy próprio; proxy do perfil ativo, não.
    """
    return _proxy_origem


def proxy_herdado() -> str:
    """Proxy do sistema (HTTPS_PROXY/ALL_PROXY) antes da sobrescrita."""
    return _proxy_herdado


def aplicar_proxy_ambiente(settings: Any) -> str:
    """Põe o proxy efetivo em HTTP(S)_PROXY/ALL_PROXY p/ quem lê do ambiente.

    É o que faz o proxy valer também nos hooks (httpx), no `update` e na
    fila (urllib) -- o mesmo truque do qobuz (``rede.aplicar_proxy``).
    Registra a origem (override explícito, perfil ativo ou herdado do
    sistema) e o herdado de antes da sobrescrita: a consulta de nome
    de item de outro perfil usa o herdado, nunca o do perfil ativo.
    ``off`` explícito/do perfil limpa o ambiente (direto, sem cair no
    proxy do sistema). Devolve o proxy aplicado ("" se nenhum).
    """
    global _proxy_aplicado, _proxy_explicito, _proxy_aplicado_valor
    global _proxy_origem, _proxy_herdado
    herdado_bruto = (
        os.environ.get("HTTPS_PROXY", "")
        or os.environ.get("https_proxy", "")
        or os.environ.get("ALL_PROXY", "")
        or os.environ.get("all_proxy", "")
    )
    try:
        herdado = validar_proxy(herdado_bruto)
    except Exception:
        herdado = ""  # herdado inválido só importa se ele for o efetivo
    explicito_bruto = getattr(settings, "proxy_cli", "") or os.environ.get("TIDAL_DL_PROXY", "")
    perfil_bruto = getattr(settings, "proxy", "")
    if str(explicito_bruto or "").strip():
        origem, bruto = "explicito", explicito_bruto
    elif str(perfil_bruto or "").strip():
        origem, bruto = "perfil", perfil_bruto
    elif str(herdado_bruto or "").strip():
        origem, bruto = "sistema", herdado_bruto
    else:
        origem, bruto = "", ""
    url = validar_proxy(bruto)
    if url:
        for nome in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            os.environ[nome] = url
            os.environ[nome.lower()] = url
    elif origem in ("explicito", "perfil"):
        # off explícito/do perfil: direto, sem o herdado do sistema.
        for nome in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            os.environ.pop(nome, None)
            os.environ.pop(nome.lower(), None)
    _proxy_aplicado = True
    _proxy_explicito = origem == "explicito"
    _proxy_aplicado_valor = url
    _proxy_origem = origem
    _proxy_herdado = herdado
    return url
