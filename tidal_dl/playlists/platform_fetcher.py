"""Lê a playlist de OUTRA plataforma a partir do link (``import-playlist``).

Mesmo módulo do qobuz-dl-ultra (``platform_fetcher.py``), com os papéis
trocados onde a plataforma impõe: link do Tidal é lido pelo próprio
cliente da API (``core`` intercepta antes de chegar aqui) e link do
Qobuz entra na lista dos que pedem exportação. Devolve sempre:

    {"platform": "listenbrainz", "name": "Meu mix",
     "tracks": [{"artist": "...", "title": "..."}, ...]}

Plataformas com link (só API pública, sem token nem raspagem):
  - ListenBrainz  https://listenbrainz.org/playlist/<id>
  - Deezer        https://www.deezer.com/br/playlist/<id> e link.deezer.com
Spotify, Apple Music, YouTube, Qobuz e SoundCloud pedem login ou
raspagem: o erro explica como exportar (Exportify, Soundiiz,
TuneMyMusic) e importar o ARQUIVO, que já funciona.

Toda a rede passa por ``_obter_json``/``_resolver_deezer_curto`` (os
pontos que os testes trocam); ``proxy`` é o efetivo das settings, para o
``--proxy`` valer também aqui, igual ao qobuz.
"""

from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import urlsplit

_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_RE_LISTENBRAINZ = re.compile(rf"/playlist/({_UUID})", re.IGNORECASE)
_RE_DEEZER = re.compile(r"/playlist/(\d+)")
_DEEZER_PAGINAS_MAX = 50  # 50 x 100 = até 5000 faixas
_USER_AGENT = "tidal-dl-ultra (import-playlist)"

_PLATAFORMAS_SEM_LINK = {
    "open.spotify.com": "Spotify",
    "spotify.link": "Spotify",
    "music.apple.com": "Apple Music",
    "youtube.com": "YouTube",
    "www.youtube.com": "YouTube",
    "music.youtube.com": "YouTube Music",
    "play.qobuz.com": "Qobuz",
    "open.qobuz.com": "Qobuz",
    "www.qobuz.com": "Qobuz",
    "soundcloud.com": "SoundCloud",
}


def _cliente_http(proxy: str = ""):
    """Cliente httpx (import tardio) com o proxy efetivo, se houver."""
    import httpx

    kwargs: dict[str, Any] = {
        "headers": {"Accept": "application/json", "User-Agent": _USER_AGENT},
        "timeout": httpx.Timeout(20.0),
        "follow_redirects": True,
    }
    if proxy:
        try:
            return httpx.AsyncClient(proxy=proxy, **kwargs)
        except TypeError:  # httpx antigo usa proxies=
            kwargs["proxies"] = proxy
            return httpx.AsyncClient(**kwargs)
    return httpx.AsyncClient(**kwargs)


async def _obter_json(url: str, params: Optional[dict] = None, *, proxy: str = "") -> Any:
    """GET que devolve o JSON (ou levanta ValueError com mensagem pronta)."""
    import httpx

    try:
        async with _cliente_http(proxy) as cliente:
            resposta = await cliente.get(url, params=params)
    except httpx.HTTPError as erro:
        try:
            host = urlsplit(url).netloc
        except ValueError:  # 3.16: porta inválida levanta no urlsplit
            host = "o serviço"
        raise ValueError(
            f"Não consegui acessar {host} ({type(erro).__name__}). "
            "Confira a internet (ou use --proxy)."
        ) from None
    if resposta.status_code in (401, 403):
        raise ValueError("Essa playlist é privada: só playlists públicas abrem por link.")
    if resposta.status_code == 404:
        raise ValueError("Playlist não encontrada (confira o link).")
    if resposta.status_code >= 400:
        raise ValueError(f"O serviço respondeu com erro {resposta.status_code}.")
    try:
        return resposta.json()
    except ValueError:
        raise ValueError("O serviço devolveu uma resposta que não é JSON.") from None


def identificar(url: str) -> tuple[str, str]:
    """``(plataforma, id)`` de um link suportado. ValueError se não for."""
    try:
        # Python 3.16: porta inválida levanta ValueError no urlsplit.
        partes = urlsplit(url.strip())
        host = (partes.hostname or "").lower()
    except ValueError:
        raise ValueError(
            "Link não reconhecido. Por link, funcionam ListenBrainz, Deezer e o "
            "próprio Tidal; para outras plataformas exporte para CSV/JSON e "
            "importe o arquivo."
        ) from None
    if host.endswith("listenbrainz.org"):
        achou = _RE_LISTENBRAINZ.search(partes.path)
        if achou:
            return "listenbrainz", achou.group(1).lower()
        raise ValueError(
            "Link do ListenBrainz sem playlist. Use o formato https://listenbrainz.org/playlist/<id>."
        )
    if host.endswith("deezer.com") and host not in ("link.deezer.com",):
        achou = _RE_DEEZER.search(partes.path)
        if achou:
            return "deezer", achou.group(1)
        raise ValueError(
            "Link do Deezer sem playlist. Use o formato https://www.deezer.com/br/playlist/<número>."
        )
    if host in ("link.deezer.com", "deezer.page.link"):
        return "deezer_curto", url.strip()
    nome = _PLATAFORMAS_SEM_LINK.get(host)
    if nome:
        raise ValueError(
            f"{nome} não deixa ler playlist por link sem login. Exporte a playlist "
            "para CSV ou JSON (Exportify, Soundiiz ou TuneMyMusic) e rode: "
            "tidal-dl import-playlist ARQUIVO"
        )
    raise ValueError(
        "Link não reconhecido. Por link, funcionam ListenBrainz, Deezer e o "
        "próprio Tidal; para outras plataformas exporte para CSV/JSON e "
        "importe o arquivo."
    )


def _limpo(valor: Any) -> str:
    return str(valor or "").strip()


async def _listenbrainz(playlist_id: str, *, proxy: str = "") -> dict[str, Any]:
    dados = await _obter_json(f"https://api.listenbrainz.org/1/playlist/{playlist_id}", proxy=proxy)
    lista = dados.get("playlist") if isinstance(dados, dict) else None
    if not isinstance(lista, dict):
        raise ValueError("Resposta inesperada do ListenBrainz (sem playlist).")
    faixas = []
    for item in lista.get("track") or []:
        if not isinstance(item, dict):
            continue
        titulo, artista = _limpo(item.get("title")), _limpo(item.get("creator"))
        if titulo:
            faixas.append({"artist": artista, "title": titulo})
    return {
        "platform": "listenbrainz",
        "name": _limpo(lista.get("title")) or "Playlist do ListenBrainz",
        "tracks": faixas,
    }


async def _deezer(playlist_id: str, *, proxy: str = "") -> dict[str, Any]:
    base = f"https://api.deezer.com/playlist/{playlist_id}"
    dados = await _obter_json(base, proxy=proxy)
    if isinstance(dados, dict) and dados.get("error"):
        raise ValueError(
            "O Deezer não abriu essa playlist (privada ou removida): "
            f"{_limpo((dados['error'] or {}).get('message'))}".rstrip(": ")
        )
    if not isinstance(dados, dict):
        raise ValueError("Resposta inesperada do Deezer.")
    faixas: list[dict[str, str]] = []

    def _juntar(itens: Any) -> None:
        for item in itens or []:
            if not isinstance(item, dict):
                continue
            artista = item.get("artist")
            nome = _limpo(artista.get("name")) if isinstance(artista, dict) else ""
            titulo = _limpo(item.get("title"))
            if titulo:
                faixas.append({"artist": nome, "title": titulo})

    # A resposta da playlist traz só as primeiras faixas: o resto vem paginado.
    indice = 0
    for _ in range(_DEEZER_PAGINAS_MAX):
        pagina = await _obter_json(f"{base}/tracks", {"limit": 100, "index": indice}, proxy=proxy)
        itens = pagina.get("data") if isinstance(pagina, dict) else None
        if not itens:
            break
        _juntar(itens)
        if not pagina.get("next"):
            break
        indice += len(itens)
    if not faixas:  # plano B: o que veio na própria resposta da playlist
        _juntar((dados.get("tracks") or {}).get("data"))
    return {
        "platform": "deezer",
        "name": _limpo(dados.get("title")) or "Playlist do Deezer",
        "tracks": faixas,
    }


async def _resolver_deezer_curto(url: str, *, proxy: str = "") -> str:
    """link.deezer.com/s/... redireciona para a página da playlist."""
    import httpx

    try:
        async with _cliente_http(proxy) as cliente:
            resposta = await cliente.get(url)
    except httpx.HTTPError:
        raise ValueError("Não consegui abrir o link curto do Deezer.") from None
    return str(resposta.url)


async def fetch_playlist_from_url(url: str, *, proxy: str = "") -> dict[str, Any]:
    """Playlist do link como ``{"platform", "name", "tracks"}``.

    Levanta ``ValueError`` com mensagem pronta (link não suportado,
    playlist privada, sem internet...).
    """
    plataforma, ident = identificar(url)
    if plataforma == "deezer_curto":
        plataforma, ident = identificar(await _resolver_deezer_curto(ident, proxy=proxy))
        if plataforma == "deezer_curto":
            raise ValueError("O link curto do Deezer não leva a uma playlist.")
    if plataforma == "listenbrainz":
        return await _listenbrainz(ident, proxy=proxy)
    return await _deezer(ident, proxy=proxy)
