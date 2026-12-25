"""Cliente TIDAL (API v1 por padrão; manifesto v2 opcional para uma faixa).

O catálogo, favoritos, playlists e playback continuam na API v1. Somente quando
``--api-v2-download`` é selecionado para uma faixa, o manifesto de áudio vem de
``/trackManifests/{id}`` na API v2. Toda chamada:
  * leva ``countryCode`` e ``Authorization: Bearer``;
  * renova o token sozinha uma vez no 401 e repete;
  * converte erro HTTP em exceção do projeto (net.raise_for_status).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable, Optional

from tidal_dl.api import auth as auth_mod
from tidal_dl.api.models import Album, Mix, Page, Playlist, Track, Video
from tidal_dl.configuracao.constants import API_URL, LISTEN_URL
from tidal_dl.nucleo.exceptions import AuthenticationError, NonStreamable, ResourceNotFoundError
from tidal_dl.rede.net import HttpClient, raise_for_status

logger = logging.getLogger(__name__)

PAGE = 100  # máximo por página da API v1 para itens de álbum/playlist


class TidalAPI:
    def __init__(
        self,
        http: HttpClient,
        creds: auth_mod.Credentials,
        *,
        # O retorno do callback é ignorado (store.save devolve o caminho).
        on_refresh: Optional[Callable[[auth_mod.Credentials], object]] = None,
    ):
        self.http = http
        self.creds = creds
        self._on_refresh = on_refresh
        self._refresh_lock: Optional[asyncio.Lock] = None
        self.use_api_v2_track_downloads = False

    # -- token -------------------------------------------------------------

    @property
    def country(self) -> str:
        return self.creds.country_code or "US"

    @property
    def user_id(self) -> str:
        return self.creds.user_id

    async def refresh(self) -> None:
        """Renova o token (serializado: várias tarefas em 401 fazem UM refresh)."""
        if self._refresh_lock is None:
            self._refresh_lock = asyncio.Lock()
        before = self.creds.access_token
        async with self._refresh_lock:
            if self.creds.access_token != before:
                return  # outra tarefa já renovou
            self.creds = await auth_mod.refresh_credentials(self.http, self.creds)
            if self._on_refresh:
                self._on_refresh(self.creds)

    async def ensure_token(self, window: float = 300.0) -> bool:
        """Renova se o token expira em breve. True se renovou."""
        if not self.creds.is_stale(window):
            return False
        try:
            await self.refresh()
            return True
        except AuthenticationError:
            if self.creds.expires_in() <= 0:
                raise
            return False  # ainda válido: deixa o 401 real decidir

    # -- transporte --------------------------------------------------------

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.creds.access_token}"}

    async def _send(
        self,
        method: str,
        url: str,
        params: Optional[dict],
        data: Optional[dict],
        *,
        accept: Optional[str] = None,
    ):
        merged = {"countryCode": self.country}
        if params:
            merged.update(params)
        headers = self._headers()
        if accept:
            headers["Accept"] = accept
        return await self.http.request(method, url, params=merged, data=data, headers=headers)

    async def _call(
        self,
        method: str,
        endpoint: str,
        params: Optional[dict] = None,
        *,
        data: Optional[dict] = None,
        base: str = API_URL,
        allow: tuple[int, ...] = (),
        accept: Optional[str] = None,
    ) -> dict:
        url = f"{base}/{endpoint.lstrip('/')}"
        resp = await self._send(method, url, params, data, accept=accept)
        if resp.status == 401 and self.creds.refresh_token:
            try:
                await self.refresh()
            except AuthenticationError:
                raise_for_status(resp)
            resp = await self._send(method, url, params, data, accept=accept)
        if resp.status not in allow:
            raise_for_status(resp)
        body = resp.json()
        return body if isinstance(body, dict) else {}

    async def get(
        self,
        endpoint: str,
        params: Optional[dict] = None,
        *,
        base: str = API_URL,
        accept: Optional[str] = None,
    ) -> dict:
        return await self._call("GET", endpoint, params, base=base, accept=accept)

    # -- conta -------------------------------------------------------------

    async def session_info(self) -> dict:
        return await self.get("sessions")

    async def user_info(self) -> dict:
        return await self.get(f"users/{self.user_id}")

    async def subscription(self) -> dict:
        return await self.get(f"users/{self.user_id}/subscription")

    # -- catálogo ----------------------------------------------------------

    async def get_album(self, album_id: Any) -> Album:
        return Album.from_dict(await self.get(f"albums/{album_id}"))

    async def _paged_items(self, endpoint: str, *, extra: Optional[dict] = None) -> list[dict]:
        """Junta todas as páginas de ``.../items`` (desembrulha ``{item, type}``)."""
        return [d for t, d in await self._paged_items_typed(endpoint, extra=extra) if t == "track"]

    async def _paged_items_typed(
        self, endpoint: str, *, extra: Optional[dict] = None
    ) -> list[tuple[str, dict]]:
        """Como ``_paged_items``, mas preserva o ``type`` de cada entrada
        (``"track"``/``"video"``) em vez de descartar tudo que não é faixa.

        Usado por ``get_album_items`` para não perder mais vídeos embutidos
        num álbum (deluxe editions costumam ter 1-2 videoclipes junto das
        faixas) -- ver comentário em ``get_album_items``.
        """
        out: list[tuple[str, dict]] = []
        offset = 0
        while True:
            params = {"limit": PAGE, "offset": offset, **(extra or {})}
            body = await self.get(endpoint, params)
            items = body.get("items") or []
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                etype = entry.get("type") or "track"
                if etype not in ("track", "video"):
                    continue
                out.append((etype, entry.get("item", entry)))
            total = int(body.get("totalNumberOfItems") or 0)
            if not items or len(items) < PAGE or (total and offset + len(items) >= total):
                break
            offset += len(items)
        return out

    async def get_album_tracks(self, album_id: Any) -> list[Track]:
        return [Track.from_dict(i) for i in await self._paged_items(f"albums/{album_id}/items")]

    async def get_album_items(self, album_id: Any) -> tuple[list[Track], list[Video]]:
        """``(faixas, vídeos)`` de um álbum.

        ANTES: ``_paged_items`` descartava silenciosamente qualquer entrada
        com ``type != "track"`` ("# vídeos etc." no comentário original) --
        álbuns/deluxe editions que trazem um videoclipe junto das faixas
        (comum em lançamentos "deluxe: ... visualizer" etc.) tinham esse
        vídeo simplesmente ignorado: não contava nas faixas do álbum, não
        baixava com o resto. Agora os dois tipos são preservados numa única
        passada pela paginação (não busca a lista 2x).
        """
        entries = await self._paged_items_typed(f"albums/{album_id}/items")
        tracks = [Track.from_dict(d) for t, d in entries if t == "track"]
        videos = [Video.from_dict(d) for t, d in entries if t == "video"]
        return tracks, videos

    async def get_album_with_tracks(self, album_id: Any) -> tuple[Album, list[Track]]:
        album, tracks, _videos = await self.get_album_with_items(album_id)
        return album, tracks

    async def get_album_with_items(self, album_id: Any) -> tuple[Album, list[Track], list[Video]]:
        album, (tracks, videos) = await asyncio.gather(
            self.get_album(album_id), self.get_album_items(album_id)
        )
        return album, tracks, videos

    async def get_track(self, track_id: Any) -> Track:
        return Track.from_dict(await self.get(f"tracks/{track_id}"))

    async def get_playlist(self, uuid: str) -> Playlist:
        return Playlist.from_dict(await self.get(f"playlists/{uuid}"))

    async def get_playlist_tracks(self, uuid: str) -> list[Track]:
        return [Track.from_dict(i) for i in await self._paged_items(f"playlists/{uuid}/items")]

    async def get_playlist_items(self, uuid: str) -> tuple[list[Track], list[Video]]:
        """``(faixas, vídeos)`` da playlist, sem descartar os vídeos."""
        entries = await self._paged_items_typed(f"playlists/{uuid}/items")
        tracks = [Track.from_dict(d) for t, d in entries if t == "track"]
        videos = [Video.from_dict(d) for t, d in entries if t == "video"]
        return tracks, videos

    async def get_mix(self, mix_id: str) -> Mix:
        """Mix pela página v1 ``pages/mix?mixId=...&deviceType=BROWSER``.

        Uma chamada só: cabeçalho e itens (faixas/vídeos) vêm na mesma
        página. Página sem nenhum item utilizável é mix indisponível
        nesta conta/região (o cliente v1 trata página vazia como não
        encontrado), nunca uma coleção vazia com cara de sucesso.
        """
        pagina = await self.get("pages/mix", {"mixId": mix_id, "deviceType": "BROWSER"})
        mix = Mix.from_page(pagina, mix_id)
        if not mix.items:
            raise ResourceNotFoundError(f"mix {mix_id} não encontrado ou sem itens")
        return mix

    async def get_artist(self, artist_id: Any) -> dict:
        return await self.get(f"artists/{artist_id}")

    async def get_artist_albums(self, artist_id: Any, *, eps_and_singles: bool = False) -> list[Album]:
        albums: list[Album] = []
        offset = 0
        while True:
            params: dict[str, Any] = {"limit": PAGE, "offset": offset}
            if eps_and_singles:
                params["filter"] = "EPSANDSINGLES"
            page = Page.from_dict(await self.get(f"artists/{artist_id}/albums", params))
            albums.extend(Album.from_dict(i) for i in page.items)
            if not page.items or not page.has_more:
                break
            offset += len(page.items)
        return albums

    async def search(self, kind: str, query: str, *, limit: int = 25, offset: int = 0) -> Page:
        """``kind``: albums | tracks | artists | playlists."""
        body = await self.get(f"search/{kind}", {"query": query, "limit": limit, "offset": offset})
        if isinstance(body.get(kind), dict):  # alguns retornos vêm aninhados
            body = body[kind]
        return Page.from_dict(body)

    async def get_track_ids_from_list(
        self,
        tracks_list: list[dict],
        *,
        auto: bool = False,
        perguntar: Callable[[str], str] = input,
    ) -> list[int]:
        """Casa ``[{"artist", "title"}]`` com faixas do Tidal (import-playlist).

        Mesmo matching do qobuz-dl-ultra (``Client.get_track_ids_from_list``):
        busca "artista título", similaridade fuzzy de "artista título" e
        limiares iguais -- >= 75% aceita sozinho, 60-75% pergunta (ou
        aceita com ``auto=True``, o ``--auto`` do comando; no qobuz a
        flag existe mas não chegava ao matching), abaixo pula avisando.
        Erro de busca numa faixa não derruba as outras.
        """
        from tidal_dl import ui
        from tidal_dl.auxiliares import fuzzy

        ui.step(
            "Correspondência de faixas com o catálogo do Tidal "
            "(ISRC exato antes do fuzzy; duvidosas "
            + ("aceitas com --auto" if auto else "perguntadas")
            + ")..."
        )
        valid_track_ids: list[int] = []
        isrc_hits = 0
        auto_accept = 0.75
        prompt_threshold = 0.60
        for item in tracks_list:
            artist = str(item.get("artist") or "")
            title = str(item.get("title") or "")
            isrc = str(item.get("isrc") or "").strip().upper()
            if isrc:
                try:
                    isrc_page = await self.search("tracks", isrc, limit=5)
                    exact = next(
                        (
                            Track.from_dict(raw)
                            for raw in isrc_page.items
                            if isinstance(raw, dict) and str(raw.get("isrc") or "").strip().upper() == isrc
                        ),
                        None,
                    )
                    if exact is not None:
                        valid_track_ids.append(exact.id)
                        isrc_hits += 1
                        continue
                except Exception as exc:
                    ui.detail(f"Busca por ISRC indisponível; usando título/artista ({type(exc).__name__}).")
            query = f"{artist} {title}".strip()
            try:
                page = await self.search("tracks", query, limit=5)
            except Exception as exc:
                ui.warn(f"Erro ao procurar por '{query}': {exc}")
                continue
            best: Optional[Track] = None
            highest = 0.0
            target = f"{artist} {title}".lower()
            for raw in page.items:
                if not isinstance(raw, dict):
                    continue
                candidate = Track.from_dict(raw)
                ratio = fuzzy.ratio(target, f"{candidate.artist_names} {candidate.full_title}".lower())
                if ratio > highest:
                    highest, best = ratio, candidate
            if best is not None and highest >= auto_accept:
                valid_track_ids.append(best.id)
            elif best is not None and highest >= prompt_threshold:
                if auto:
                    valid_track_ids.append(best.id)
                    ui.detail(
                        f"[+] Aceita com --auto ({highest * 100:.0f}%): "
                        f"{artist} - {title} → {best.artist_names} - {best.full_title}"
                    )
                    continue
                ui.warn(f"Correspondência limítrofe ({highest * 100:.0f}% de semelhança)")
                ui.detail(f"Procurado: {artist} - {title}")
                ui.detail(f"Achado no Tidal: {best.artist_names} - {best.full_title}")
                try:
                    choice = perguntar("  Baixar esta faixa mesmo assim? [s/N]: ")
                except (EOFError, KeyboardInterrupt):
                    choice = ""
                if choice.strip().lower() in ("s", "sim", "y", "yes"):
                    valid_track_ids.append(best.id)
                    ui.ok("Faixa aceita manualmente.")
                else:
                    ui.warn("Faixa ignorada manualmente.")
            else:
                ui.warn(f"Pulando: '{query}' (melhor correspondência: {highest * 100:.0f}% de semelhança)")
        ui.ok(
            f"Correspondência: {len(valid_track_ids)} de {len(tracks_list)} faixas "
            f"encontradas no Tidal; {isrc_hits} por ISRC exato."
        )
        return valid_track_ids

    # -- favoritos ---------------------------------------------------------
    # Só leitura (GET): este cliente não conhece endpoint verificado de
    # criar/editar playlist nem de favoritar, então import-playlist baixa
    # localmente em vez de inventar escrita na conta (ver SKILL.md).

    async def favorite_albums_page(self, *, limit: int = 100, offset: int = 0) -> Page:
        body = await self.get(
            f"users/{self.user_id}/favorites/albums",
            {"limit": limit, "offset": offset, "order": "DATE", "orderDirection": "DESC"},
        )
        return Page.from_dict(body)

    async def favorite_tracks_page(self, *, limit: int = 100, offset: int = 0) -> Page:
        return Page.from_dict(
            await self.get(f"users/{self.user_id}/favorites/tracks", {"limit": limit, "offset": offset})
        )

    async def favorite_artists_page(self, *, limit: int = 100, offset: int = 0) -> Page:
        return Page.from_dict(
            await self.get(
                f"users/{self.user_id}/favorites/artists",
                {"limit": limit, "offset": offset, "order": "DATE", "orderDirection": "DESC"},
            )
        )

    async def favorite_playlists_page(self, *, limit: int = 100, offset: int = 0) -> Page:
        return Page.from_dict(
            await self.get(
                f"users/{self.user_id}/favorites/playlists",
                {"limit": limit, "offset": offset, "order": "DATE", "orderDirection": "DESC"},
            )
        )

    # -- letras / playback -------------------------------------------------

    async def get_lyrics(self, track_id: Any) -> dict:
        """Letras (``lyrics`` texto + ``subtitles`` LRC). ``{}`` se não houver."""
        try:
            return await self._call("GET", f"tracks/{track_id}/lyrics", base=LISTEN_URL)
        except (ResourceNotFoundError, AuthenticationError):
            return {}
        except Exception as exc:  # letra nunca pode derrubar o download
            logger.debug("letra indisponível para %s: %s", track_id, exc)
            return {}

    async def playback_info(self, track_id: Any, audio_quality: str) -> dict:
        if self.use_api_v2_track_downloads:
            from tidal_dl.api.api_v2 import TidalAPIV2

            return await TidalAPIV2(self).playback_info(track_id, audio_quality)
        body = await self.get(
            f"tracks/{track_id}/playbackinfopostpaywall",
            {"audioquality": audio_quality, "playbackmode": "STREAM", "assetpresentation": "FULL"},
        )
        if "manifest" not in body:
            raise NonStreamable(str(body.get("userMessage") or "resposta sem manifest"))
        return body

    # -- vídeos --------------------------------------------------------

    async def get_video(self, video_id: Any) -> Video:
        return Video.from_dict(await self.get(f"videos/{video_id}"))

    async def video_playback_info(self, video_id: Any, video_quality: str = "HIGH") -> dict:
        """``video_quality``: ``LOW`` | ``MEDIUM`` | ``HIGH`` (enum da API, não resolução)."""
        body = await self.get(
            f"videos/{video_id}/playbackinfopostpaywall",
            {"videoquality": video_quality, "playbackmode": "STREAM", "assetpresentation": "FULL"},
        )
        if "manifest" not in body:
            raise NonStreamable(str(body.get("userMessage") or "resposta de vídeo sem manifest"))
        return body
