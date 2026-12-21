"""Canário da API do Tidal (tools/canary_check*.py) -- offline, sem rede.

Respostas simuladas nos contratos que o programa já usa: device_authorization
(deviceCode/userCode/verificationUriComplete/interval/expiresIn) e, com
sessão, sessions + search/albums + albums/{id} + albums/{id}/items +
playbackinfopostpaywall (manifest/audioQuality). Mudança de formato tem que
virar problema nomeado; token nunca aparece na saída.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path

import pytest
from tidal_dl.net import HttpClient, Response

from tests.unit.fakes import FakeBackend
from tidal_dl.api import TidalAPI
from tidal_dl.api.auth import Credentials

_TOOLS = Path(__file__).resolve().parents[2] / "tools"


def _carregar(nome: str):
    spec = importlib.util.spec_from_file_location(nome, _TOOLS / f"{nome}.py")
    assert spec is not None and spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


canary = _carregar("canary_check")
canary_busca = _carregar("canary_check_busca")


def _resposta(obj, status=200):
    return Response(status, {}, json.dumps(obj).encode())


_DEVICE_OK = {
    "deviceCode": "codigo-aparelho",
    "userCode": "ABCD-EFGH",
    "verificationUri": "link.tidal.com",
    "verificationUriComplete": "https://link.tidal.com/ABCD-EFGH",
    "interval": 2,
    "expiresIn": 300,
}


def _http_device(body, status=200):
    return HttpClient(backend=FakeBackend(lambda *_a: _resposta(body, status)))


def test_canary_device_ok():
    problemas = asyncio.run(canary.checar(_http_device(_DEVICE_OK)))
    assert problemas == []


def test_canary_device_campo_renomeado_avisa():
    body = dict(_DEVICE_OK)
    body["device_code"] = body.pop("deviceCode")
    problemas = asyncio.run(canary.checar(_http_device(body)))
    assert any("deviceCode" in p for p in problemas)


def test_canary_device_sem_url_de_verificacao():
    body = {k: v for k, v in _DEVICE_OK.items() if "verification" not in k}
    assert any("verificationUri" in p for p in canary.problemas_device(body))


def test_canary_device_cliente_recusado():
    problemas = asyncio.run(canary.checar(_http_device({"error": "invalid_client"}, status=401)))
    assert any("device_authorization falhou" in p for p in problemas)


def test_canary_pkce_url_contrato():
    assert canary.problemas_pkce() == []


# ---------------------------------------------------------------------------
# Com sessão: busca + metadata + itens + playback
# ---------------------------------------------------------------------------

_ALBUM = {
    "id": 123,
    "title": "Álbum Canário",
    "artist": {"id": 9, "name": "Artista"},
    "artists": [{"id": 9, "name": "Artista", "type": "MAIN"}],
    "numberOfTracks": 1,
    "numberOfVolumes": 1,
    "duration": 200,
    "audioQuality": "LOSSLESS",
}
_FAIXA = {
    "id": 456,
    "title": "Faixa Canário",
    "artist": {"id": 9, "name": "Artista"},
    "artists": [{"id": 9, "name": "Artista", "type": "MAIN"}],
    "album": {"id": 123, "title": "Álbum Canário"},
    "trackNumber": 1,
    "volumeNumber": 1,
    "duration": 200,
    "isrc": "BRXXX0000001",
    "audioQuality": "LOSSLESS",
}


def _api(handler):
    creds = Credentials(access_token="token-secreto", user_id="42", country_code="BR")
    return TidalAPI(HttpClient(backend=FakeBackend(handler)), creds)


def _handler_ok(metodo, url, params, data, headers):
    if url.endswith("/sessions"):
        return _resposta({"userId": 42, "countryCode": "BR"})
    if "/search/albums" in url:
        return _resposta({"items": [_ALBUM], "totalNumberOfItems": 1, "limit": 5, "offset": 0})
    if url.endswith("/albums/123/items"):
        return _resposta(
            {"items": [{"item": _FAIXA, "type": "track"}], "totalNumberOfItems": 1}
        )
    if url.endswith("/albums/123"):
        return _resposta(_ALBUM)
    if "/playbackinfopostpaywall" in url:
        return _resposta({"manifest": "manifesto-assinado", "audioQuality": "LOSSLESS"})
    return _resposta({}, status=404)


def test_canary_busca_ok_sem_vazar_token(capsys):
    problemas = asyncio.run(canary_busca.checar(_api(_handler_ok)))
    assert problemas == []
    saida = capsys.readouterr()
    assert "token-secreto" not in saida.out + saida.err
    assert "manifesto-assinado" not in saida.out + saida.err


def test_canary_busca_sem_secrets_pula_sem_falhar():
    # Camada opcional fora do caminho padrão: sem sessão, não pede nada.
    assert asyncio.run(canary_busca.checar(env={})) == []
    creds, erros = canary_busca.credenciais_do_ambiente({})
    assert creds is None and erros == []


def test_canary_busca_sessao_recusada_distingue_token():
    def handler(metodo, url, params, data, headers):
        return _resposta({"userMessage": "expired"}, status=401)

    problemas = asyncio.run(canary_busca.checar(_api(handler)))
    assert any("Sessão recusada" in p for p in problemas)
    assert not any("token-secreto" in p for p in problemas)


def test_canary_busca_formato_busca_mudou():
    def handler(metodo, url, params, data, headers):
        if url.endswith("/sessions"):
            return _resposta({"userId": 42})
        return _resposta({"resultados": []})  # items/totalNumberOfItems sumiram

    problemas = asyncio.run(canary_busca.checar(_api(handler)))
    assert any("Busca de álbuns voltou vazia" in p for p in problemas)


def test_canary_busca_metadata_sem_campo():
    album = dict(_ALBUM)
    album.pop("numberOfTracks")

    def handler(metodo, url, params, data, headers):
        if url.endswith("/albums/123"):
            return _resposta(album)
        return _handler_ok(metodo, url, params, data, headers)

    problemas = asyncio.run(canary_busca.checar(_api(handler)))
    assert any("numberOfTracks" in p for p in problemas)


def test_canary_busca_playback_sem_manifest():
    def handler(metodo, url, params, data, headers):
        if "/playbackinfopostpaywall" in url:
            return _resposta({"audioQuality": "LOSSLESS"})
        return _handler_ok(metodo, url, params, data, headers)

    problemas = asyncio.run(canary_busca.checar(_api(handler)))
    assert any("playback" in p for p in problemas)


@pytest.mark.parametrize("metodo", ["pkce", "device_code"])
def test_canary_busca_credenciais_do_ambiente(metodo):
    creds, erros = canary_busca.credenciais_do_ambiente(
        {
            "TIDAL_REFRESH_TOKEN": "refresh",
            "TIDAL_USER_ID": "42",
            "TIDAL_AUTH_METHOD": metodo,
        }
    )
    assert erros == []
    assert creds is not None and creds.auth_method == metodo


def test_canary_device_codigo_nao_texto_avisa():
    body = dict(_DEVICE_OK, deviceCode={"valor": "x"})
    assert any("deviceCode" in p for p in canary.problemas_device(body))


def test_canary_busca_sem_total_number_of_items():
    def handler(metodo, url, params, data, headers):
        if "/search/albums" in url:
            return _resposta({"items": [_ALBUM], "limit": 5, "offset": 0})
        return _handler_ok(metodo, url, params, data, headers)

    problemas = asyncio.run(canary_busca.checar(_api(handler)))
    assert any("totalNumberOfItems" in p for p in problemas)


def test_canary_device_url_nao_texto_avisa():
    body = dict(_DEVICE_OK, verificationUriComplete={"url": "https://link.tidal.com/ABCD"})
    assert any("URL de verificação" in p for p in canary.problemas_device(body))


def test_canary_device_prazo_nan_avisa():
    body = dict(_DEVICE_OK, expiresIn="NaN")
    assert any("expiresIn" in p for p in canary.problemas_device(body))


def test_canary_busca_metodo_invalido_com_sessao_falha():
    creds, erros = canary_busca.credenciais_do_ambiente(
        {"TIDAL_ACCESS_TOKEN": "x", "TIDAL_USER_ID": "42", "TIDAL_AUTH_METHOD": "banana"}
    )
    assert creds is None and any("TIDAL_AUTH_METHOD" in e for e in erros)
