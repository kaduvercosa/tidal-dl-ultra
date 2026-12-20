"""Cliente experimental somente de leitura para a API TIDAL v2.

Este cliente compartilha autenticação, país, refresh e transporte com
``TidalAPI``, mas usa uma base URL explícita e preserva a resposta JSON:API.
O download via v2 é opt-in e limitado a uma única faixa; o fluxo normal segue v1.
"""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, quote, unquote_to_bytes, urlparse

from tidal_dl.api import TidalAPI
from tidal_dl.configuracao.constants import API_V2_URL
from tidal_dl.nucleo.exceptions import (
    ForbiddenError,
    ManifestError,
    PreviewOnly,
    TidalDLException,
    UnsupportedProtection,
)

JSON_API_MEDIA_TYPE = "application/vnd.api+json"


def _mapping(value: Any, field_name: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"Documento JSON:API inválido: {field_name} deve ser um objeto.")
    return value


def _path_id(value: str | int) -> str:
    identifier = str(value).strip()
    if not identifier:
        raise ValueError("O ID TIDAL não pode estar vazio.")
    return quote(identifier, safe="")


def _next_cursor(links: Any) -> str | None:
    """Extrai ``page[cursor]`` de ``links.next`` sem supor formato de URL."""
    if not isinstance(links, dict):
        return None
    next_link = links.get("next")
    if not isinstance(next_link, str) or not next_link:
        return None
    try:
        values = parse_qs(urlparse(next_link).query).get("page[cursor]")
    except (TypeError, ValueError):
        return None
    return values[0] if values and values[0] else None


def _genre_names(resources: list["JsonApiResource"]) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for resource in resources:
        name = str(resource.attributes.get("genreName") or "").strip()
        key = name.casefold()
        if name and key not in {"none", "null", "undefined", "n/a"} and key not in seen:
            names.append(name)
            seen.add(key)
    return names


@dataclass(frozen=True)
class JsonApiResource:
    """Recurso JSON:API sem descartar atributos, relacionamentos, links ou meta."""

    id: str
    type: str
    attributes: dict[str, Any] = field(default_factory=dict)
    relationships: dict[str, Any] = field(default_factory=dict)
    links: Any = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, value: Any) -> "JsonApiResource":
        if not isinstance(value, dict):
            raise ValueError("Documento JSON:API inválido: recurso deve ser um objeto.")
        resource_id = value.get("id")
        resource_type = value.get("type")
        if (
            resource_id is None
            or not str(resource_id).strip()
            or not isinstance(resource_type, str)
            or not resource_type
        ):
            raise ValueError("Documento JSON:API inválido: recurso sem id ou type.")
        return cls(
            id=str(resource_id),
            type=resource_type,
            attributes=_mapping(value.get("attributes"), "attributes"),
            relationships=_mapping(value.get("relationships"), "relationships"),
            links=value.get("links") or {},
            meta=_mapping(value.get("meta"), "meta"),
        )


@dataclass(frozen=True)
class JsonApiDocument:
    """Documento JSON:API que aceita ``data`` singular, múltiplo ou nulo."""

    data: JsonApiResource | list[JsonApiResource] | None
    included: list[JsonApiResource] = field(default_factory=list)
    links: Any = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, value: Any) -> "JsonApiDocument":
        if not isinstance(value, dict) or "data" not in value:
            raise ValueError("Documento JSON:API inválido: campo data ausente.")

        raw_data = value["data"]
        if isinstance(raw_data, list):
            data: JsonApiResource | list[JsonApiResource] | None = [
                JsonApiResource.from_dict(item) for item in raw_data
            ]
        elif isinstance(raw_data, dict):
            data = JsonApiResource.from_dict(raw_data)
        elif raw_data is None:
            data = None
        else:
            raise ValueError("Documento JSON:API inválido: data deve ser objeto, lista ou null.")

        raw_included = value.get("included") or []
        if not isinstance(raw_included, list):
            raise ValueError("Documento JSON:API inválido: included deve ser uma lista.")

        return cls(
            data=data,
            included=[JsonApiResource.from_dict(item) for item in raw_included],
            links=value.get("links") or {},
            meta=_mapping(value.get("meta"), "meta"),
        )


class TidalAPIV2:
    """Leituras do catálogo e manifesto de download experimental; sem escrita."""

    def __init__(self, transport: TidalAPI):
        self._transport = transport
        self._genre_cache: dict[tuple[str, str], list[str]] = {}
        # Namespace shape follows the Qobuz/Tidal SDK facade, while keeping
        # the existing top-level methods as backward-compatible aliases.
        self.catalog = TidalV2Catalog(self)
        self.favorites = TidalV2Favorites(self)
        self.playlists = TidalV2Playlists(self)

    async def _get_document(self, endpoint: str, params: dict[str, Any] | None = None) -> JsonApiDocument:
        body = await self._transport.get(
            endpoint,
            params,
            base=API_V2_URL,
            accept=JSON_API_MEDIA_TYPE,
        )
        return JsonApiDocument.from_dict(body)

    async def search(self, query: str) -> JsonApiDocument:
        """Busca IDs de álbuns/faixas via ``GET /searchResults``."""
        query = query.strip()
        if not 1 <= len(query) <= 256:
            raise ValueError("A busca TIDAL v2 precisa ter de 1 a 256 caracteres.")
        return await self._get_document(
            "searchResults",
            {"filter[query]": query, "includeLinkage": "albums,tracks"},
        )

    async def get_album(self, album_id: str | int) -> JsonApiDocument:
        """Lê um álbum por ID, preservando o documento JSON:API original."""
        return await self._get_document(f"albums/{_path_id(album_id)}")

    async def get_track(self, track_id: str | int) -> JsonApiDocument:
        """Lê uma faixa por ID, preservando o documento JSON:API original."""
        return await self._get_document(f"tracks/{_path_id(track_id)}")

    async def get_genres(self, resource_type: str, resource_id: str | int) -> list[str]:
        """Retorna os nomes de gênero relacionados a uma faixa ou álbum.

        A API v2 expõe ``relationships.genres`` e inclui os recursos
        ``genres`` quando a consulta usa ``include=genres``. O endpoint de
        relacionamento continua sendo lido mesmo que o manifesto de áudio
        da faixa seja protegido por DRM.
        """
        kinds = {
            "album": "albums",
            "albums": "albums",
            "track": "tracks",
            "tracks": "tracks",
        }
        kind = kinds.get(str(resource_type).strip().lower())
        if kind is None:
            raise ValueError("O tipo de recurso para gênero deve ser album ou track.")
        identifier = str(resource_id).strip()
        if not identifier:
            raise ValueError("O ID TIDAL não pode estar vazio.")
        cache_key = (kind, identifier)
        if cache_key in self._genre_cache:
            return list(self._genre_cache[cache_key])

        document = await self._get_document(
            f"{kind}/{_path_id(identifier)}/relationships/genres",
            {"include": "genres"},
        )
        linkage: list[dict[str, Any]] = []
        if isinstance(document.data, list):
            direct_names = _genre_names([resource for resource in document.data if resource.type == "genres"])
            if direct_names:
                self._genre_cache[cache_key] = direct_names
                return list(direct_names)
            linkage = [{"id": resource.id, "type": resource.type} for resource in document.data]
        elif isinstance(document.data, JsonApiResource):
            relationship = document.data.relationships.get("genres")
            raw_linkage = relationship.get("data") if isinstance(relationship, dict) else None
            if isinstance(raw_linkage, list):
                linkage = [item for item in raw_linkage if isinstance(item, dict)]

        linked_ids = {
            str(item.get("id"))
            for item in linkage
            if item.get("id") is not None and item.get("type", "genres") == "genres"
        }
        included = [
            resource
            for resource in document.included
            if resource.type == "genres" and (not linked_ids or resource.id in linked_ids)
        ]
        names = _genre_names(included)
        if not names and linked_ids:
            genres_document = await self._get_document(
                "genres",
                {"filter[id]": sorted(linked_ids)},
            )
            if isinstance(genres_document.data, list):
                names = _genre_names(genres_document.data)
        self._genre_cache[cache_key] = names
        return list(names)

    async def get_album_genres(self, album_id: str | int) -> list[str]:
        return await self.get_genres("album", album_id)

    async def get_track_genres(self, track_id: str | int) -> list[str]:
        return await self.get_genres("track", track_id)

    async def playback_info(self, track_id: str | int, audio_quality: str) -> dict[str, Any]:
        """Adapta um manifesto v2 de faixa ao formato consumido pelo downloader.

        Só é usado quando o usuário ativa ``--api-v2-download`` para uma faixa
        isolada. A API v2 pode exigir acesso THIRD_PARTY. Streams com ``drmData``
        continuam explicitamente não suportados.
        """
        formats = {
            "LOW": "HEAACV1",
            "HIGH": "AACLC",
            "LOSSLESS": "FLAC",
            "HI_RES": "FLAC_HIRES",
            "HI_RES_LOSSLESS": "FLAC_HIRES",
            "DOLBY_ATMOS": "EAC3_JOC",
        }
        requested_format = formats.get(str(audio_quality).upper())
        if requested_format is None:
            raise ValueError(f"Qualidade incompatível com TIDAL v2: {audio_quality}")

        try:
            document = await self._get_document(
                f"trackManifests/{_path_id(track_id)}",
                {
                    "adaptive": True,
                    "formats": [requested_format],
                    "manifestType": "MPEG_DASH",
                    "uriScheme": "DATA",
                    "usage": "DOWNLOAD",
                },
            )
        except ForbiddenError as exc:
            raise TidalDLException(
                "TIDAL v2 recusou o manifesto de download; verifique o acesso THIRD_PARTY, "
                "o escopo playback e a permissão da faixa."
            ) from exc

        resource = document.data
        if not isinstance(resource, JsonApiResource) or resource.type != "trackManifests":
            raise ManifestError("Resposta TIDAL v2 sem recurso trackManifests.")
        attributes = resource.attributes
        if attributes.get("drmData") is not None:
            raise UnsupportedProtection("O manifesto TIDAL v2 veio protegido por DRM.")

        presentation = str(attributes.get("trackPresentation") or "FULL").upper()
        if presentation != "FULL":
            reason = str(attributes.get("previewReason") or "")
            if reason == "FULL_REQUIRES_HIGHER_ACCESS_TIER":
                raise TidalDLException(
                    "TIDAL v2 informa que o manifesto completo exige um nível de acesso maior (THIRD_PARTY)."
                )
            raise PreviewOnly("A TIDAL v2 disponibilizou apenas uma prévia da faixa.")

        uri = attributes.get("uri")
        if not isinstance(uri, str) or not uri:
            raise ManifestError("O manifesto TIDAL v2 não trouxe uma URI.")
        mime, raw_manifest = self._decode_data_uri(uri)
        if not raw_manifest:
            raise ManifestError("O manifesto TIDAL v2 está vazio.")
        if "dash" not in mime.lower() and "bts" not in mime.lower():
            raise ManifestError(f"Tipo de manifesto TIDAL v2 não suportado: {mime or 'desconhecido'}.")

        available = attributes.get("formats")
        actual_format = requested_format
        if isinstance(available, list) and requested_format not in available:
            actual_format = next((value for value in available if isinstance(value, str)), requested_format)
        qualities = {
            "HEAACV1": "LOW",
            "AACLC": "HIGH",
            "FLAC": "LOSSLESS",
            "FLAC_HIRES": "HI_RES_LOSSLESS",
            "EAC3_JOC": "DOLBY_ATMOS",
        }
        quality = qualities.get(actual_format, str(audio_quality).upper())
        track_normalization = attributes.get("trackAudioNormalizationData")
        album_normalization = attributes.get("albumAudioNormalizationData")
        if not isinstance(track_normalization, dict):
            track_normalization = {}
        if not isinstance(album_normalization, dict):
            album_normalization = {}
        atmos = actual_format == "EAC3_JOC"

        return {
            "assetPresentation": presentation,
            "manifestMimeType": mime,
            "manifest": base64.b64encode(raw_manifest).decode("ascii"),
            "audioQuality": quality,
            "audioMode": "DOLBY_ATMOS" if atmos else "STEREO",
            "trackReplayGain": track_normalization.get("replayGain"),
            "trackPeakAmplitude": track_normalization.get("peakAmplitude"),
            "albumReplayGain": album_normalization.get("replayGain"),
            "albumPeakAmplitude": album_normalization.get("peakAmplitude"),
        }

    @staticmethod
    def _decode_data_uri(uri: str) -> tuple[str, bytes]:
        if not uri.startswith("data:") or "," not in uri:
            raise ManifestError("TIDAL v2 não retornou uma URI de manifesto DATA.")
        header, payload = uri[5:].split(",", 1)
        parts = header.split(";")
        mime = parts[0].strip()
        try:
            if any(part.lower() == "base64" for part in parts[1:]):
                content = base64.b64decode(payload, validate=True)
            else:
                content = unquote_to_bytes(payload)
        except (binascii.Error, ValueError) as exc:
            raise ManifestError(f"URI DATA do manifesto TIDAL v2 inválida: {exc}") from exc
        return mime, content


class TidalV2Catalog:
    """Namespace de leituras do catálogo, no formato ``api.catalog.*``."""

    def __init__(self, api: TidalAPIV2):
        self._api = api

    async def search(self, query: str) -> JsonApiDocument:
        return await self._api.search(query)

    async def get_album(self, album_id: str | int) -> JsonApiDocument:
        return await self._api.get_album(album_id)

    async def get_track(self, track_id: str | int) -> JsonApiDocument:
        return await self._api.get_track(track_id)

    async def get_album_genres(self, album_id: str | int) -> list[str]:
        return await self._api.get_album_genres(album_id)

    async def get_track_genres(self, track_id: str | int) -> list[str]:
        return await self._api.get_track_genres(track_id)


class TidalV2Favorites:
    """Leitura paginada das coleções do usuário via API pública Tidal v2."""

    def __init__(self, api: TidalAPIV2):
        self._api = api

    async def _page(self, kind: str, cursor: str | None = None) -> JsonApiDocument:
        user_id = str(self._api._transport.user_id).strip()
        if not user_id:
            raise ValueError("A credencial TIDAL não contém um user_id para consultar favoritos.")
        params: dict[str, Any] = {"include": kind}
        if cursor:
            params["page[cursor]"] = cursor
        endpoint = f"userCollections/{_path_id(user_id)}/relationships/{kind}"
        return await self._api._get_document(endpoint, params)

    async def get_albums(self, cursor: str | None = None) -> JsonApiDocument:
        return await self._page("albums", cursor)

    async def get_tracks(self, cursor: str | None = None) -> JsonApiDocument:
        return await self._page("tracks", cursor)

    async def get_artists(self, cursor: str | None = None) -> JsonApiDocument:
        return await self._page("artists", cursor)

    @staticmethod
    def next_cursor(document: JsonApiDocument) -> str | None:
        return _next_cursor(document.links)


class TidalV2Playlists:
    """Leitura paginada de playlists e itens, sem operações de escrita."""

    def __init__(self, api: TidalAPIV2):
        self._api = api

    async def list(self, cursor: str | None = None) -> JsonApiDocument:
        params: dict[str, Any] = {"filter[owners.id]": "me"}
        if cursor:
            params["page[cursor]"] = cursor
        return await self._api._get_document("playlists", params)

    async def get(self, playlist_id: str | int) -> JsonApiDocument:
        return await self._api._get_document(f"playlists/{_path_id(playlist_id)}")

    async def get_items(
        self, playlist_id: str | int, cursor: str | None = None
    ) -> JsonApiDocument:
        params: dict[str, Any] = {"include": "items"}
        if cursor:
            params["page[cursor]"] = cursor
        endpoint = f"playlists/{_path_id(playlist_id)}/relationships/items"
        return await self._api._get_document(endpoint, params)

    @staticmethod
    def next_cursor(document: JsonApiDocument) -> str | None:
        return _next_cursor(document.links)
