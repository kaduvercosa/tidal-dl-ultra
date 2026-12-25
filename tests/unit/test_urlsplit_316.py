"""urlsplit/urlparse do Python 3.16: porta inválida levanta na hora.

Até o 3.15, ``urlsplit("https://host:99999/x")`` só levanta
``ValueError`` ao ler ``.port``; no 3.16 o próprio parse levanta.
Todo ponto que recebe URL de fora trata o ``ValueError`` com o
mesmo erro/degradação de antes — nunca traceback cru. O teste
simula o 3.16 trocando o ``urlsplit`` do módulo por um que levanta,
e também usa a porta inválida real onde ela já levanta hoje.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.unit


def _levanta(url, *args, **kwargs):
    raise ValueError("Port out of range 0-65535")


def test_parse_url_porta_invalida_devolve_none(monkeypatch):
    from tidal_dl.auxiliares import utils

    monkeypatch.setattr(utils, "urlsplit", _levanta)
    assert utils.parse_url("https://tidal.com:99999/album/123") is None
    assert utils.parse_url("tidal.com:99999/album/123") is None


def test_identificar_porta_invalida_erro_tratado(monkeypatch):
    from tidal_dl.playlists import platform_fetcher as pf

    monkeypatch.setattr(pf, "urlsplit", _levanta)
    with pytest.raises(ValueError, match="Link não reconhecido"):
        pf.identificar("https://listenbrainz.org:99999/playlist/x")


def test_hooks_host_e_ntfy_porta_invalida(monkeypatch):
    from tidal_dl.auxiliares import hooks

    monkeypatch.setattr(hooks, "urlparse", _levanta)
    assert hooks._host("https://exemplo.com:99999/hook?token=segredo") == ("host inválido")
    servidor, topico = hooks.separar_ntfy("https://n.exemplo.com:99999/meu")
    assert topico == ""
    assert servidor == hooks._NTFY_PADRAO


def test_extract_code_porta_invalida_erro_tratado(monkeypatch):
    from tidal_dl.api import auth

    monkeypatch.setattr(auth, "urlsplit", _levanta)
    with pytest.raises(ValueError, match="URL colada é inválida"):
        auth.extract_code_from_redirect("https://tidal.com:99999/android/login/auth?code=abc")


def test_callback_local_porta_invalida_erro_tratado():
    from tidal_dl.api import auth

    # Porta fora do intervalo já levanta hoje ao ler .port; no 3.16
    # levanta no urlsplit. O erro tratado é o mesmo nos dois.
    with pytest.raises(ValueError, match="redirect automático"):
        auth._LocalOAuthCallback("http://localhost:99999/callback", "estado")


def test_apis_removidas_ausentes():
    # Grep da fatia: nenhuma API removida/depreciada em produção.
    import os

    raiz = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    proibidas = (
        "commonprefix",
        "get_event_loop_policy",
        "set_event_loop_policy",
        "EventLoopPolicy",
        "iscoroutinefunction",
        "is_reserved",
        "__loader__",
        "utcnow",
        "get_event_loop(",
    )
    achados = []
    for pasta, _sub, arquivos in os.walk(os.path.join(raiz, "tidal_dl")):
        for nome in arquivos:
            if not nome.endswith(".py"):
                continue
            caminho = os.path.join(pasta, nome)
            with open(caminho, encoding="utf-8") as arquivo:
                texto = arquivo.read()
            for proibida in proibidas:
                # imports_legados RESTAURA o loader canônico no alias
                # (correção do DeprecationWarning 3.15), não usa a API
                # depreciada: exceção nomeada e única.
                if proibida == "__loader__" and caminho.endswith("imports_legados.py"):
                    continue
                if proibida in texto:
                    achados.append((caminho, proibida))
    assert achados == []
