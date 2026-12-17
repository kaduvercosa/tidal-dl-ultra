"""Cliente experimental somente de leitura para a API TIDAL v2.

Este cliente compartilha autenticação, país, refresh e transporte com
``TidalAPI``, mas usa uma base URL explícita e preserva a resposta JSON:API.
Não altera o fluxo de downloads nem substitui os endpoints v1.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from tidal_dl.api import TidalAPI
from tidal_dl.constants import API_V2_URL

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
        if resource_id is None or not str(resource_id).strip() or not isinstance(resource_type, str) or not resource_type:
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
    """Endpoints de leitura de busca, álbum e faixa; sem métodos de escrita."""

    def __init__(self, transport: TidalAPI):
        self._transport = transport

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
