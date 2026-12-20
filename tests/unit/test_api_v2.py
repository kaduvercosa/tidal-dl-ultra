"""Testes do cliente TIDAL v2 (JSON:API, somente leituras)."""

import asyncio

import pytest
from fakes import jresp, make_client
from tidal_dl.api_v2 import JSON_API_MEDIA_TYPE, JsonApiDocument, JsonApiResource, TidalAPIV2
from tidal_dl.api_v2_smoke import _relationship_ids, _search_resources, _single_resource
from tidal_dl.constants import API_V2_URL, AUTH_URL

from tidal_dl import auth
from tidal_dl.api import TidalAPI


def run(coro):
    return asyncio.run(coro)


def make_api(handler, **kw):
    client, backend = make_client(handler)
    creds = auth.Credentials(
        kw.get("access", "token"),
        kw.get("refresh", "refresh"),
        kw.get("expiry", 9e12),
        "7",
        "BR",
    )
    transport = TidalAPI(client, creds, on_refresh=kw.get("on_refresh"))
    return TidalAPIV2(transport), transport, backend


def test_busca_v2_envia_get_query_pais_bearer_e_accept_jsonapi():
    payload = {
        "data": [
            {
                "id": "search-1",
                "type": "searchResults",
                "attributes": {"query": "Beyoncé", "trackingId": "trace-1"},
                "relationships": {
                    "albums": {"data": [{"id": "album-42", "type": "albums"}]},
                    "tracks": {"links": {"related": "/searchResults/search-1/relationships/tracks"}},
                },
            }
        ],
        "included": [{"id": "album-42", "type": "albums", "attributes": {"title": "Lemonade"}}],
        "links": {"self": "/searchResults?filter%5Bquery%5D=Beyonc%C3%A9"},
    }
    api, _transport, backend = make_api(lambda *args: jresp(payload))

    document = run(api.search("  Beyoncé  "))

    method, url, params, data, headers = backend.calls[0]
    assert method == "GET" and data is None
    assert url == f"{API_V2_URL}/searchResults"
    assert params == {
        "countryCode": "BR",
        "filter[query]": "Beyoncé",
        "includeLinkage": "albums,tracks",
    }
    assert headers["Authorization"] == "Bearer token"
    assert headers["Accept"] == JSON_API_MEDIA_TYPE
    assert isinstance(document.data, list)
    assert document.data[0].type == "searchResults"
    assert document.data[0].relationships["albums"]["data"][0]["id"] == "album-42"
    assert document.included[0].attributes["title"] == "Lemonade"
    assert document.links["self"].startswith("/searchResults")


@pytest.mark.parametrize(
    ("method_name", "endpoint", "resource_type", "resource_id", "attributes"),
    [
        ("get_album", "albums/42", "albums", "42", {"title": "Example album", "numberOfTrackItems": 2}),
        ("get_track", "tracks/17", "tracks", "17", {"title": "Example track", "duration": "PT3M"}),
    ],
)
def test_leituras_de_album_e_faixa_preservam_documento_jsonapi(
    method_name, endpoint, resource_type, resource_id, attributes
):
    payload = {
        "data": {
            "id": resource_id,
            "type": resource_type,
            "attributes": attributes,
            "relationships": {"artists": {"data": [{"id": "9", "type": "artists"}]}},
        },
        "links": {"self": f"/{endpoint}"},
    }
    api, _transport, backend = make_api(lambda *args: jresp(payload))

    document = run(getattr(api, method_name)(resource_id))

    method, url, params, data, headers = backend.calls[0]
    assert method == "GET" and data is None
    assert url == f"{API_V2_URL}/{endpoint}"
    assert params == {"countryCode": "BR"}
    assert headers["Accept"] == JSON_API_MEDIA_TYPE
    assert isinstance(document.data, JsonApiResource)
    assert document.data.id == resource_id
    assert document.data.type == resource_type
    assert document.data.attributes == attributes
    assert document.data.relationships["artists"]["data"][0]["id"] == "9"


def test_generos_v2_usa_relacionamentos_e_filtra_nomes_invalidos():
    payload = {
        "data": [
            {"id": "4", "type": "genres", "attributes": {"genreName": "Pop"}},
            {"id": "8", "type": "genres", "attributes": {"genreName": "Rock"}},
            {"id": "9", "type": "genres", "attributes": {"genreName": "None"}},
        ],
    }
    api, _transport, backend = make_api(lambda *args: jresp(payload))

    assert run(api.get_track_genres("17")) == ["Pop", "Rock"]
    assert run(api.get_track_genres("17")) == ["Pop", "Rock"]
    assert len(backend.calls) == 1
    method, url, params, data, headers = backend.calls[0]
    assert method == "GET" and data is None
    assert url == f"{API_V2_URL}/tracks/17/relationships/genres"
    assert params == {"countryCode": "BR", "include": "genres"}
    assert headers["Accept"] == JSON_API_MEDIA_TYPE


def test_generos_v2_busca_recursos_quando_include_nao_os_traz():
    def handler(method, url, params, data, headers):
        if url == f"{API_V2_URL}/albums/42/relationships/genres":
            return jresp(
                {
                    "data": [{"id": "4", "type": "genres"}],
                    "included": [],
                }
            )
        if url == f"{API_V2_URL}/genres":
            return jresp({"data": [{"id": "4", "type": "genres", "attributes": {"genreName": "Jazz"}}]})
        pytest.fail(f"endpoint inesperado: {url}")

    api, _transport, backend = make_api(handler)

    assert run(api.get_album_genres("42")) == ["Jazz"]
    assert [call[1] for call in backend.calls] == [
        f"{API_V2_URL}/albums/42/relationships/genres",
        f"{API_V2_URL}/genres",
    ]
    assert backend.calls[0][2] == {"countryCode": "BR", "include": "genres"}
    assert backend.calls[1][2] == {"countryCode": "BR", "filter[id]": ["4"]}


def test_cliente_v2_escapa_id_e_rejeita_id_vazio():
    api, _transport, backend = make_api(lambda *args: jresp({"data": {"id": "a%2Fb", "type": "albums"}}))

    run(api.get_album("a/b"))

    assert backend.calls[0][1] == f"{API_V2_URL}/albums/a%2Fb"
    with pytest.raises(ValueError, match="ID TIDAL"):
        run(api.get_album(" "))
    assert len(backend.calls) == 1


def test_busca_v2_valida_o_limite_da_especificacao_sem_fazer_rede():
    api, _transport, backend = make_api(lambda *args: pytest.fail("não deveria fazer requisição"))

    with pytest.raises(ValueError, match="1 a 256"):
        run(api.search(" "))
    with pytest.raises(ValueError, match="1 a 256"):
        run(api.search("x" * 257))
    assert backend.calls == []


def test_jsonapi_documento_rejeita_respostas_invalidas():
    with pytest.raises(ValueError, match="data ausente"):
        JsonApiDocument.from_dict({})
    with pytest.raises(ValueError, match="sem id ou type"):
        JsonApiResource.from_dict({"type": "albums"})


def test_smoke_test_extrai_ids_de_album_e_faixa_dos_linkages():
    resource = JsonApiResource.from_dict(
        {
            "id": "search-1",
            "type": "searchResults",
            "relationships": {
                "albums": {"data": [{"id": "album-42", "type": "albums"}]},
                "tracks": {"data": [{"id": "track-17", "type": "tracks"}]},
            },
        }
    )
    document = JsonApiDocument.from_dict({"data": [resource.__dict__]})

    results = _search_resources(document)
    single = _single_resource(JsonApiDocument.from_dict({"data": {"id": "42", "type": "albums"}}))

    assert _relationship_ids(results[0], "albums") == ["album-42"]
    assert _relationship_ids(results[0], "tracks") == ["track-17"]
    assert single is not None and single.id == "42"


def test_401_v2_renova_token_e_preserva_accept_na_retentativa():
    calls = []
    refreshed = []

    def handler(method, url, params, data, headers):
        calls.append((method, url, params, data, headers))
        if url.startswith(f"{AUTH_URL}/token"):
            return jresp({"access_token": "new-token", "expires_in": 3600})
        if headers["Authorization"] == "Bearer token":
            return jresp({"error": "expired"}, 401)
        return jresp({"data": {"id": "42", "type": "albums", "attributes": {"title": "Ready"}}})

    api, transport, _backend = make_api(handler, on_refresh=refreshed.append)

    document = run(api.get_album("42"))

    reads = [call for call in calls if call[1].startswith(API_V2_URL)]
    assert len(reads) == 2
    assert reads[0][0] == reads[1][0] == "GET"
    assert reads[0][4]["Accept"] == reads[1][4]["Accept"] == JSON_API_MEDIA_TYPE
    assert reads[0][4]["Authorization"] == "Bearer token"
    assert reads[1][4]["Authorization"] == "Bearer new-token"
    assert document.data.attributes["title"] == "Ready"
    assert transport.creds.access_token == "new-token"
    assert refreshed[0].access_token == "new-token"


def test_facade_namespaced_catalog_preserva_metodos_anteriores():
    payload = {
        "data": {"id": "42", "type": "albums", "attributes": {"title": "Lemonade"}}
    }
    api, _transport, backend = make_api(lambda *args: jresp(payload))

    document = run(api.catalog.get_album("42"))

    assert api.catalog is not None
    assert document.data.id == "42"
    assert backend.calls[0][1] == f"{API_V2_URL}/albums/42"
    assert backend.calls[0][0] == "GET"


def test_favoritos_v2_leem_pagina_com_user_id_e_extraem_proximo_cursor():
    payload = {
        "data": [{"id": "album-42", "type": "albums"}],
        "included": [
            {"id": "album-42", "type": "albums", "attributes": {"title": "Lemonade"}}
        ],
        "links": {"next": "https://openapi.tidal.com/v2/favorites?page%5Bcursor%5D=next%2Fpage"},
    }
    api, _transport, backend = make_api(lambda *args: jresp(payload))

    document = run(api.favorites.get_albums())

    assert backend.calls[0][0] == "GET"
    assert backend.calls[0][1] == (
        f"{API_V2_URL}/userCollections/7/relationships/albums"
    )
    assert backend.calls[0][2] == {"countryCode": "BR", "include": "albums"}
    assert document.included[0].attributes["title"] == "Lemonade"
    assert api.favorites.next_cursor(document) == "next/page"


def test_favoritos_v2_aplicam_cursor_na_pagina_seguinte():
    api, _transport, backend = make_api(lambda *args: jresp({"data": [], "links": {}}))

    run(api.favorites.get_tracks("cursor-2"))

    assert backend.calls[0][0] == "GET"
    assert backend.calls[0][1] == f"{API_V2_URL}/userCollections/7/relationships/tracks"
    assert backend.calls[0][2] == {
        "countryCode": "BR",
        "include": "tracks",
        "page[cursor]": "cursor-2",
    }


def test_playlists_v2_listam_e_leem_itens_com_cursor_sem_escrita():
    api, _transport, backend = make_api(lambda *args: jresp({"data": [], "links": {}}))

    run(api.playlists.list("list-cursor"))
    run(api.playlists.get_items("playlist/a", "item-cursor"))

    assert [call[0] for call in backend.calls] == ["GET", "GET"]
    assert backend.calls[0][1] == f"{API_V2_URL}/playlists"
    assert backend.calls[0][2] == {
        "countryCode": "BR",
        "filter[owners.id]": "me",
        "page[cursor]": "list-cursor",
    }
    assert backend.calls[1][1] == (
        f"{API_V2_URL}/playlists/playlist%2Fa/relationships/items"
    )
    assert backend.calls[1][2] == {
        "countryCode": "BR",
        "include": "items",
        "page[cursor]": "item-cursor",
    }
    assert api.playlists.next_cursor(JsonApiDocument.from_dict({"data": [], "links": {}})) is None
