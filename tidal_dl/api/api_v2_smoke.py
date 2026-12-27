"""Smoke test manual e somente de leitura para a API TIDAL v2.

Execute com ``python -m tidal_dl.api_v2_smoke --query "nome do artista"``.
Usa as credenciais locais já salvas pelo ``tidal-dl login`` e nunca imprime
tokens ou segredos.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from typing import Any

from tidal_dl.api import TidalAPI, auth
from tidal_dl.api.api_v2 import JsonApiDocument, JsonApiResource, TidalAPIV2
from tidal_dl.auxiliares.utils import get_config_paths
from tidal_dl.configuracao.settings import TidalDLSettings
from tidal_dl.rede.net import create_client, proxy_efetivo


def _search_resources(document: JsonApiDocument) -> list[JsonApiResource]:
    if isinstance(document.data, JsonApiResource):
        return [document.data]
    if isinstance(document.data, list):
        return document.data
    return []


def _relationship_ids(resource: JsonApiResource, name: str) -> list[str]:
    relationship = resource.relationships.get(name)
    if not isinstance(relationship, dict):
        return []
    data = relationship.get("data")
    entries = data if isinstance(data, list) else [data]
    return [str(entry["id"]) for entry in entries if isinstance(entry, dict) and entry.get("id") is not None]


def _single_resource(document: JsonApiDocument) -> JsonApiResource | None:
    if isinstance(document.data, JsonApiResource):
        return document.data
    if isinstance(document.data, list) and document.data:
        return document.data[0]
    return None


async def run_smoke(query: str) -> int:
    paths = get_config_paths()
    settings = TidalDLSettings.from_config(paths["config_file"])
    store = auth.CredentialStore(paths["credentials_file"], use_keyring=not settings.disable_keyring)
    try:
        creds = store.load()
    except Exception as exc:
        print(
            f"Não consegui ler o login local: {type(exc).__name__}. Rode `tidal-dl login`.",
            file=sys.stderr,
            flush=True,
        )
        return 1
    if creds is None:
        print("Nenhum login salvo. Rode `tidal-dl login` primeiro.", file=sys.stderr, flush=True)
        return 1

    http = create_client(
        requests_per_minute=settings.requests_per_minute,
        retries=settings.retries,
        proxy=proxy_efetivo(settings),
    )
    transport = TidalAPI(http, creds, on_refresh=store.save)
    api = TidalAPIV2(transport)
    try:
        results = await api.search(query)
        search_items = _search_resources(results)
        print(f"Busca v2: {len(search_items)} recurso(s) de resultado", flush=True)
        if not search_items:
            print("A busca respondeu sem recursos; não há IDs para consultar.", flush=True)
            return 0

        root = search_items[0]
        for name, fetch in (("albums", api.get_album), ("tracks", api.get_track)):
            identifiers = _relationship_ids(root, name)
            if not identifiers:
                print(f"{name}: nenhum ID retornado", flush=True)
                continue
            document = await fetch(identifiers[0])
            resource = _single_resource(document)
            if resource is None:
                print(f"{name}: resposta sem recurso", flush=True)
                continue
            title: Any = resource.attributes.get("title") or "(sem título)"
            print(f"{name}: {resource.id} — {title}", flush=True)
        print(
            "Smoke test concluído. Os endpoints de catálogo usaram somente GET; nenhum download foi iniciado.",
            flush=True,
        )
        return 0
    finally:
        await http.aclose()


def main() -> int:
    parser = argparse.ArgumentParser(description="Testa busca, álbum e faixa da API TIDAL v2 sem escrita.")
    parser.add_argument("--query", required=True, help="Termo de busca no catálogo TIDAL")
    args = parser.parse_args()
    try:
        return asyncio.run(run_smoke(args.query))
    except Exception as exc:
        print(f"Smoke test TIDAL v2 falhou: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
