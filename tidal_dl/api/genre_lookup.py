"""Preenche gêneros ausentes pela TIDAL v2 e, como fallback, Apple Music."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from tidal_dl.api.api_v2 import TidalAPIV2

logger = logging.getLogger(__name__)

_AUSENCIAS = {"", "none", "null", "undefined", "n/a", "unknown"}


def generos_validos(values: Any) -> list[str]:
    """Normaliza valores de gênero e remove sentinelas/vazios.

    Um valor único juntado por vírgula (``"Rock, Pop"`` -- como o gênero
    fica gravado com ``multi_tags`` desligado, ou como algumas fontes o
    devolvem) é quebrado nos gêneros individuais: sem isso,
    ``GENRE=["Rock, Pop"]`` atravessava o caminho multivalorado como um
    valor só com vírgula dentro. Ordem da fonte, sem repetir
    (caixa-insensível).
    """
    if isinstance(values, str):
        valores = [values]
    else:
        try:
            valores = list(values or [])
        except TypeError:
            valores = [values]
    resultado: list[str] = []
    vistos: set[str] = set()
    for value in valores:
        for parte in str(value or "").split(","):
            texto = parte.strip()
            chave = texto.casefold()
            if texto and chave not in _AUSENCIAS and chave not in vistos:
                resultado.append(texto)
                vistos.add(chave)
    return resultado


def _generos_modelos(track: Any, album: Any) -> list[str]:
    resultado: list[str] = []
    vistos: set[str] = set()
    for origem in (getattr(track, "genres", []), getattr(album, "genres", [])):
        for genero in generos_validos(origem):
            chave = genero.casefold()
            if chave not in vistos:
                resultado.append(genero)
                vistos.add(chave)
    return resultado


async def _genero_apple(api: Any, album: Any, track: Any, faixas: Any) -> list[str]:
    """Consulta somente metadados Apple; não baixa nem altera a capa."""
    from tidal_dl.apple.cover import (  # noqa: PLC0415
        ClienteHttpTidal,
        get_apple_hq_cover,
        preparar_album_apple,
    )

    generos_por_capa: dict[str, str] = {}
    http = ClienteHttpTidal(
        getattr(api, "http", None),
        generos_por_capa=generos_por_capa,
    )
    titulo_apple, faixas_apple, total_faixas_apple, videos_apple = preparar_album_apple(
        album.full_title, faixas, album.number_of_tracks
    )
    url, _fonte, _motivo = await get_apple_hq_cover(
        session=http,
        upc=album.upc or None,
        isrc=track.isrc if track else None,
        artist=album.album_artist,
        album=titulo_apple,
        track_title=track.full_title if track else None,
        release_kind="single" if album.release_type == "Single" else "full",
        strict_edition=True,
        album_tracks=faixas_apple,
        deep_album_search=bool(faixas_apple),
        fallback_countries=bool(faixas_apple),
        duration=(track.duration or None) if track else None,
        track_number=(track.track_number or None) if track else None,
        disc_number=(track.volume_number or None) if track else None,
        album_track_count=total_faixas_apple,
        album_video_count=videos_apple,
        reference_cover_url=None,
        # Mesmo teto/diário da capa: gênero é bônus e não trava o lote.
        fallback_capa="sem-genero",
    )
    return generos_validos([http.genero_da_capa(url)]) if url else []


class GenreLookup:
    """Preenche modelos sem substituir gêneros já informados pela API v1.

    A consulta de álbum e o fallback Apple são serializados/cacheados por
    álbum, para downloads paralelos não repetirem a mesma busca. A consulta
    de gênero específico da faixa ocorre antes dela, quando necessário.
    """

    def __init__(self, api: Any):
        self.api = api
        self.v2 = TidalAPIV2(api)
        self._album_v2_genres: dict[Any, list[str]] = {}
        self._album_v2_checked: set[Any] = set()
        self._album_apple_genres: dict[Any, list[str]] = {}
        self._album_apple_checked: set[Any] = set()
        self._album_locks: dict[Any, asyncio.Lock] = {}
        self._track_v2_genres: dict[Any, list[str]] = {}
        self._track_locks: dict[Any, asyncio.Lock] = {}

    async def _track_v2(self, track: Any) -> list[str]:
        """Gêneros v2 da faixa, com dedup/cache por ID (uma consulta só)."""
        track_id = getattr(track, "id", None)
        if not track_id:
            return []
        # Dedup por faixa: mesma faixa repetida na playlist (ou em
        # jobs simultâneos) consulta a v2 uma vez só.
        async with self._track_locks.setdefault(track_id, asyncio.Lock()):
            if track_id not in self._track_v2_genres:
                try:
                    self._track_v2_genres[track_id] = generos_validos(
                        await self.v2.get_track_genres(track_id)
                    )
                except Exception:
                    logger.debug("Gênero TIDAL v2 indisponível para a faixa %s", track_id, exc_info=True)
                    self._track_v2_genres[track_id] = []
            return list(self._track_v2_genres[track_id])

    async def fill_tidal(self, track: Any, album: Any, faixas: Any = None) -> list[str]:
        """Preenche com v1/v2 apenas, sem consultar Apple."""
        existing = _generos_modelos(track, album)
        if existing:
            return existing

        names = await self._track_v2(track)
        if names:
            track.genres = list(names)
            return _generos_modelos(track, album)

        return await self._album_v2(album, track=track)

    async def resolver(
        self,
        track: Any,
        album: Any,
        faixas: Any = None,
        *,
        apple: bool = True,
    ) -> tuple[list[str], str]:
        """Gêneros da fonte na cadeia faixa Tidal -> álbum Tidal -> Apple.

        Devolve ``(gêneros, fonte)`` com a fonte nomeada (``"Tidal"`` ou
        ``"Apple"``; ``""`` sem gênero em nenhuma fonte) para o
        retroativo mostrar de onde o gênero veio e contar por fonte no
        resumo. Diferente de ``fill_tidal``/``enrich`` (download, que
        unem faixa+álbum no modelo), aqui a primeira fonte com gênero
        vence inteira: é o gênero posto de verdade no arquivo, vários
        sem repetir, na ordem da fonte. ``apple=False`` para na cadeia
        Tidal (o modo padrão consulta a Apple só depois da capa).
        """
        # A faixa inteira (modelo v1 e relação v2) vem antes do álbum:
        # o gênero de álbum cacheado de uma faixa anterior nunca pode
        # vencer o gênero próprio da faixa seguinte. E nada aqui muta
        # os modelos compartilhados (álbum/faixa do cache do
        # retroativo): mutar faria a próxima faixa ler o fallback como
        # se fosse metadado original -- e um gênero Apple viraria
        # "Tidal" na repetição da mesma faixa.
        nomes = generos_validos(getattr(track, "genres", []))
        if nomes:
            return nomes, "Tidal"
        nomes = await self._track_v2(track)
        if nomes:
            return nomes, "Tidal"
        nomes = generos_validos(getattr(album, "genres", []))
        if nomes:
            return nomes, "Tidal"
        nomes = await self._album_v2_nomes(album)
        if nomes:
            return nomes, "Tidal"
        if not apple:
            return [], ""
        nomes = await self._apple_nomes(album, track=track, faixas=faixas)
        return (nomes, "Apple") if nomes else ([], "")

    async def enrich(
        self,
        track: Any,
        album: Any,
        faixas: Any = None,
        *,
        apple_fallback: bool = True,
    ) -> list[str]:
        """Usa TIDAL v2 e, se continuar sem gênero, Apple Music."""
        existing = await self.fill_tidal(track, album, faixas)
        if existing or not apple_fallback:
            return existing
        return await self._apple_fallback(album, track=track, faixas=faixas)

    async def enrich_album(self, album: Any, *, track: Any = None, faixas: Any = None) -> list[str]:
        """Preenche o gênero do álbum pela v2 e depois por Apple."""
        existing = await self._album_v2(album, track=track)
        if existing:
            return existing
        return await self._apple_fallback(album, track=track, faixas=faixas)

    def _album_key(self, album: Any) -> Any:
        album_id = getattr(album, "id", None)
        return album_id if album_id not in (None, 0, "") else id(album)

    async def _album_v2_nomes(self, album: Any) -> list[str]:
        """Gêneros v2 do álbum (cache por álbum), sem mutar o modelo."""
        album_id: Any = getattr(album, "id", None)
        lock_key = self._album_key(album)
        async with self._album_locks.setdefault(lock_key, asyncio.Lock()):
            if lock_key not in self._album_v2_checked:
                names: list[str] = []
                if album_id not in (None, 0, ""):
                    try:
                        names = generos_validos(await self.v2.get_album_genres(album_id))
                    except Exception:
                        logger.debug("Gênero TIDAL v2 indisponível para o álbum %s", album_id, exc_info=True)
                self._album_v2_genres[lock_key] = names
                self._album_v2_checked.add(lock_key)
            return list(self._album_v2_genres.get(lock_key, []))

    async def _album_v2(self, album: Any, *, track: Any = None) -> list[str]:
        existing = _generos_modelos(track, album)
        if existing:
            return existing
        names = await self._album_v2_nomes(album)
        if names and not generos_validos(getattr(album, "genres", [])):
            album.genres = list(names)
        return _generos_modelos(track, album)

    async def _apple_nomes(self, album: Any, *, track: Any = None, faixas: Any = None) -> list[str]:
        """Gêneros Apple do álbum (cache por álbum), sem mutar modelos."""
        lock_key = self._album_key(album)
        async with self._album_locks.setdefault(lock_key, asyncio.Lock()):
            if lock_key not in self._album_apple_checked:
                try:
                    names = await _genero_apple(self.api, album, track, faixas)
                except Exception:
                    logger.debug(
                        "Gênero Apple indisponível para o álbum %s", getattr(album, "id", "?"), exc_info=True
                    )
                    names = []
                self._album_apple_genres[lock_key] = generos_validos(names)
                self._album_apple_checked.add(lock_key)
            return list(self._album_apple_genres.get(lock_key, []))

    async def _apple_fallback(self, album: Any, *, track: Any = None, faixas: Any = None) -> list[str]:
        existing = _generos_modelos(track, album)
        if existing:
            return existing
        names = await self._apple_nomes(album, track=track, faixas=faixas)
        if names:
            if track is not None and not generos_validos(getattr(track, "genres", [])):
                # Apple é aplicado à faixa consultada; não espalha o
                # primeiro gênero encontrado para todas as faixas do álbum.
                track.genres = list(names)
            elif not generos_validos(getattr(album, "genres", [])):
                album.genres = list(names)
        return _generos_modelos(track, album)
