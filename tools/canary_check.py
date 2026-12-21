#!/usr/bin/env python3
"""tools/canary_check.py -- verifica o contrato de autenticação do Tidal
sem precisar de conta (equivalente ao canary_check.py do qobuz-dl-ultra).

POR QUE ESSE CHECK EM ESPECÍFICO
--------------------------------
No qobuz, o ponto frágil sem login é a extração de app_id/secrets do
bundle.js. No Tidal não há bundle: o ponto equivalente é o endpoint
``device_authorization`` do OAuth, que o login por código de aparelho
(``tidal_dl/api/auth.py``) depende de campo a campo -- ``deviceCode``
para o polling, ``userCode``/``verificationUriComplete`` para mostrar ao
usuário, ``interval``/``expiresIn`` para o ritmo e o prazo. Se o Tidal
renomear um campo ou recusar o cliente, o login quebra sem aviso; este
check pega a quebra no dia, sem conta e sem baixar nada.

Também confere localmente que a URL de autorização PKCE continua sendo
montada com os parâmetros que o fluxo espera (sem rede: é construção
pura do próprio código).

Uso: python tools/canary_check.py
Saída: código 0 se tudo certo, código 1 (com mensagem clara) se algo
quebrou -- pensado pra virar uma falha de CI que dispara notificação.
"""

from __future__ import annotations

import asyncio
import math
import sys
from typing import Any, Optional
from urllib.parse import parse_qs, urlsplit

from tidal_dl.api import auth as auth_mod
from tidal_dl.rede.net import create_client

# Campos que login_device() lê da resposta de device_authorization.
# verificationUri é alternativa aceita pelo código quando o Complete falta.
_CAMPOS_DEVICE = ("deviceCode", "userCode", "interval", "expiresIn")


def problemas_device(info: Any) -> list[str]:
    """Confere o formato da resposta de ``device_authorization``."""
    if not isinstance(info, dict) or not info:
        return [
            "device_authorization devolveu resposta vazia ou não-objeto -- "
            f"o formato pode ter mudado. Resposta bruta: {info!r}"
        ]
    problemas = []
    for campo in ("deviceCode", "userCode"):
        valor = info.get(campo)
        if not isinstance(valor, str) or not valor.strip():
            problemas.append(
                f"device_authorization com '{campo}' inutilizável "
                f"({type(valor).__name__}) -- o login por código de aparelho "
                "depende dele como texto. Chaves recebidas: "
                f"{sorted(info.keys())}"
            )
    for campo in _CAMPOS_DEVICE:
        if campo in ("deviceCode", "userCode"):
            continue
        if info.get(campo) in (None, ""):
            problemas.append(
                f"device_authorization sem o campo '{campo}' -- o login por "
                "código de aparelho depende dele. Chaves recebidas: "
                f"{sorted(info.keys())}"
            )
    url_efetiva = info.get("verificationUriComplete") or info.get("verificationUri")
    if not isinstance(url_efetiva, str) or not url_efetiva.strip():
        problemas.append(
            "device_authorization sem URL de verificação utilizável "
            "('verificationUriComplete'/'verificationUri' como texto) -- "
            "não há endereço para o usuário autorizar. Chaves recebidas: "
            f"{sorted(info.keys())}"
        )
    for campo in ("interval", "expiresIn"):
        valor = info.get(campo)
        if valor not in (None, ""):
            try:
                numero = float(valor)
                if not math.isfinite(numero) or numero <= 0:
                    problemas.append(f"'{campo}' veio inválido: {valor!r}")
            except (TypeError, ValueError):
                problemas.append(f"'{campo}' veio não-numérico: {valor!r}")
    return problemas


def problemas_pkce() -> list[str]:
    """A URL de autorização PKCE continua com os parâmetros esperados."""
    verifier, challenge, unique_key = auth_mod.generate_pkce_pair()
    if not verifier or not challenge or verifier == challenge:
        return ["generate_pkce_pair() não gerou verifier/challenge distintos."]
    url = auth_mod.build_pkce_authorize_url(challenge, unique_key)
    params = parse_qs(urlsplit(url).query)
    problemas = []
    esperados = {
        "response_type": "code",
        "client_id": auth_mod.CLIENT_ID_PKCE,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    for nome, valor in esperados.items():
        if params.get(nome) != [valor]:
            problemas.append(
                f"URL PKCE sem '{nome}={valor}' -- parâmetros recebidos: "
                f"{sorted(params.keys())}"
            )
    if not params.get("redirect_uri"):
        problemas.append("URL PKCE sem 'redirect_uri'.")
    return problemas


async def checar(http: Optional[Any] = None) -> list[str]:
    """Devolve uma lista de problemas encontrados (vazia = tudo ok)."""
    problemas = problemas_pkce()
    proprio = http is None
    if proprio:
        http = create_client()
    assert http is not None
    try:
        try:
            info = await auth_mod.request_device_code(http)
        except Exception as e:  # noqa: BLE001 - canário reporta, não propaga
            problemas.append(
                "device_authorization falhou -- cliente recusado ou "
                f"endpoint mudou: {type(e).__name__}: {e}"
            )
            return problemas
        problemas.extend(problemas_device(info))
        return problemas
    finally:
        if proprio:
            await http.aclose()


def main() -> int:
    problemas = asyncio.run(checar())
    if not problemas:
        print("OK -- device_authorization e URL PKCE no formato esperado.")
        return 0
    print("FALHOU -- possível mudança na API/auth do Tidal:", file=sys.stderr)
    for p in problemas:
        print(f"  - {p}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
