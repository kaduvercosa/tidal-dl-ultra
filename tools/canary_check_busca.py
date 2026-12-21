#!/usr/bin/env python3
"""tools/canary_check_busca.py -- verifica se sessão + busca + metadata +
playback ainda funcionam contra a API real do Tidal (equivalente ao
canary_check_busca.py do qobuz-dl-ultra).

POR QUE ESSE CHECK, ALÉM DO canary_check.py
------------------------------------------
canary_check.py cobre a autenticação sem conta. Depois do login, o Tidal
ainda pode mudar o FORMATO das respostas de busca/metadata/playback
(renomear um campo, aninhar diferente) sem que a auth tenha nada a ver
com isso. Este check exercita esse trecho com os contratos que o
downloader já usa: ``sessions``, ``search/albums`` (``items`` /
``totalNumberOfItems``), ``albums/{id}`` (``id``, ``title``,
``artist.name``, ``numberOfTracks``), ``albums/{id}/items``
(``{item, type}`` com ``id``/``title``/``artist.name``) e
``tracks/{id}/playbackinfopostpaywall`` (presença de ``manifest`` e
``audioQuality`` -- o manifesto em si nunca é impresso nem baixado).

OPCIONAL e fora do caminho padrão: o canário agendado roda só o
canary_check.py, sem conta e sem secrets de sessão, igual ao qobuz.
Este check só roda se alguém definir voluntariamente uma sessão via
variáveis de ambiente; sem elas, ele pula e sai com código 0, sem
pedir nada. Nenhum token é impresso, em sucesso ou em falha.

Um detalhe pra não confundir alerta: se o token expirar/for revogado,
este check falha por ISSO, não por mudança na API -- o problema aparece
como "sessão recusada" na mensagem, dá pra distinguir sem investigar.
Se a renovação rotacionar o refresh_token, o check avisa (sem mostrar o
valor) para atualizar o secret, senão a próxima rodada falha por token.

Uso: TIDAL_ACCESS_TOKEN=... TIDAL_USER_ID=... python tools/canary_check_busca.py
Saída: código 0 se tudo certo, código 1 (com mensagem clara) se algo
quebrou -- mesmo padrão do canary_check.py, pensado pra virar falha de CI.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Mapping
from typing import Any, Optional

from tidal_dl.api import TidalAPI
from tidal_dl.api import auth as auth_mod
from tidal_dl.nucleo.exceptions import AuthenticationError
from tidal_dl.rede.net import create_client

_TERMO_BUSCA = "The Beatles"
_QUALIDADE_PLAYBACK = "LOSSLESS"  # tier que playback_info já pede no programa


def credenciais_do_ambiente(env: Optional[Mapping[str, str]] = None) -> tuple[Optional[auth_mod.Credentials], list[str]]:
    valores: Mapping[str, str] = os.environ if env is None else env
    access = (valores.get("TIDAL_ACCESS_TOKEN") or "").strip()
    refresh = (valores.get("TIDAL_REFRESH_TOKEN") or "").strip()
    user_id = (valores.get("TIDAL_USER_ID") or "").strip()
    if not user_id or not (access or refresh):
        # Sem sessão definida: camada opcional pulada, não é falha.
        return None, []
    metodo = (valores.get("TIDAL_AUTH_METHOD") or auth_mod.METHOD_PKCE).strip()
    if metodo not in (auth_mod.METHOD_PKCE, auth_mod.METHOD_DEVICE):
        return None, [f"TIDAL_AUTH_METHOD inválido: {metodo!r} (use pkce ou device_code)."]
    creds = auth_mod.Credentials(
        access_token=access,
        refresh_token=refresh,
        user_id=user_id,
        country_code=(valores.get("TIDAL_COUNTRY_CODE") or "US").strip() or "US",
        auth_method=metodo,
    )
    return creds, []


def _faltando(prefixo: str, campos: dict) -> list[str]:
    faltam = [nome for nome, valor in campos.items() if not valor]
    if not faltam:
        return []
    return [
        f"{prefixo} veio sem os campos {faltam} -- o Tidal pode ter "
        "mudado o formato da resposta."
    ]


async def checar(api: Optional[Any] = None, env: Optional[Mapping[str, str]] = None) -> list[str]:
    """Devolve uma lista de problemas encontrados (vazia = tudo ok)."""
    problemas: list[str] = []
    proprio = api is None
    http = None
    refresh_antes = ""
    if proprio:
        creds, erros = credenciais_do_ambiente(env)
        if erros:
            return erros
        if creds is None:
            return []  # opcional sem sessão: nada a conferir
        refresh_antes = creds.refresh_token
        http = create_client()
        api = TidalAPI(http, creds)
        if not creds.access_token and creds.refresh_token:
            try:
                await api.refresh()
            except Exception as e:  # noqa: BLE001 - canário reporta, não propaga
                await http.aclose()
                return [
                    "Renovação do token falhou -- refresh_token inválido/"
                    f"revogado ou fluxo de auth quebrado: {type(e).__name__}: {e}"
                ]
    assert api is not None
    try:
        # Sessão: distingue token expirado de mudança de formato.
        try:
            sessao = await api.session_info()
        except AuthenticationError as e:
            return [f"Sessão recusada -- token expirado/revogado, não é mudança de formato: {e}"]
        except Exception as e:  # noqa: BLE001
            return [f"sessions lançou {type(e).__name__}: {e}"]
        if not isinstance(sessao, dict) or not sessao:
            problemas.append("sessions devolveu resposta vazia ou não-objeto.")

        # Busca de álbuns: contrato items/totalNumberOfItems.
        try:
            pagina = await api.search("albums", _TERMO_BUSCA, limit=5)
        except Exception as e:  # noqa: BLE001
            problemas.append(f"search/albums lançou {type(e).__name__}: {e}")
            return problemas
        if not pagina.items:
            problemas.append(
                "Busca de álbuns voltou vazia ou em formato inesperado "
                f"(totalNumberOfItems={pagina.total!r})."
            )
            return problemas
        if pagina.total < len(pagina.items):
            problemas.append(
                "Busca de álbuns com totalNumberOfItems menor que os itens "
                f"da página ({pagina.total!r} < {len(pagina.items)}) -- "
                "a paginação da busca quebraria em silêncio."
            )
            return problemas
        primeiro = pagina.items[0] if isinstance(pagina.items[0], dict) else {}
        album_id = primeiro.get("id")
        if not album_id:
            problemas.append(
                "Item de álbum da busca sem campo 'id'. Chaves recebidas: "
                f"{sorted(primeiro.keys())}"
            )
            return problemas

        # Metadata do álbum: campos que o downloader depende.
        try:
            album = await api.get_album(album_id)
        except Exception as e:  # noqa: BLE001
            problemas.append(f"albums/{{id}} lançou {type(e).__name__}: {e}")
            return problemas
        problemas.extend(
            _faltando(
                "Metadata do álbum",
                {
                    "id": album.id,
                    "title": album.title if album.title != "Unknown" else "",
                    "artist.name": album.artist.name if album.artist.name != "Unknown" else "",
                    "numberOfTracks": album.number_of_tracks,
                },
            )
        )

        # Itens do álbum: {item, type} desembrulhado em faixas reais.
        try:
            faixas, _videos = await api.get_album_items(album_id)
        except Exception as e:  # noqa: BLE001
            problemas.append(f"albums/{{id}}/items lançou {type(e).__name__}: {e}")
            return problemas
        if not faixas:
            problemas.append("albums/{id}/items sem nenhuma faixa -- formato de itens pode ter mudado.")
            return problemas
        faixa = faixas[0]
        problemas.extend(
            _faltando(
                "Faixa do álbum",
                {
                    "id": faixa.id,
                    "title": faixa.title if faixa.title != "Unknown" else "",
                    "artist.name": faixa.artist.name if faixa.artist.name != "Unknown" else "",
                },
            )
        )
        if problemas:
            return problemas

        # Playback: só presença de manifest/audioQuality, sem baixar nada
        # e sem imprimir o manifesto (contém URLs assinadas).
        try:
            playback = await api.playback_info(faixa.id, _QUALIDADE_PLAYBACK)
        except Exception as e:  # noqa: BLE001
            problemas.append(
                f"playbackinfopostpaywall lançou {type(e).__name__}: {e}"
            )
            return problemas
        problemas.extend(
            _faltando(
                "Resposta de playback",
                {
                    "manifest": playback.get("manifest"),
                    "audioQuality": playback.get("audioQuality"),
                },
            )
        )
        return problemas
    finally:
        if proprio and http is not None:
            if refresh_antes and api.creds.refresh_token != refresh_antes:
                print(
                    "AVISO: o refresh_token rotacionou nesta rodada -- "
                    "atualize o secret TIDAL_REFRESH_TOKEN, senão a "
                    "próxima rodada falha por token, não por API.",
                    file=sys.stderr,
                )
            await http.aclose()


def main() -> int:
    creds, erros = credenciais_do_ambiente()
    if creds is None and not erros:
        print("PULADO -- camada opcional sem sessão; canário padrão não pede conta nem secrets.")
        return 0
    problemas = asyncio.run(checar())
    if not problemas:
        print("OK -- sessão, busca, metadata, itens e playback no formato esperado.")
        return 0
    print("FALHOU -- possível mudança na API do Tidal:", file=sys.stderr)
    for p in problemas:
        print(f"  - {p}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
