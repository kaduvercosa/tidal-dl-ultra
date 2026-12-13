"""``tidal-dl update``: confere versão nova no PyPI (nunca instala).

Mesmo papel do ``update`` do qobuz-dl-ultra, sem o risco: no a-Shell quem
atualiza é a pessoa (``pip install -U tidal-dl-ultra``), então o comando
só consulta e avisa, com o aviso no desenho do núcleo
(``render_aviso_update``). A busca é injetável p/ teste sem rede.
"""

from __future__ import annotations

import json
import urllib.request
from collections.abc import Callable

from tidal_dl import __version__, ui

URL_PYPI = "https://pypi.org/pypi/tidal-dl-ultra/json"


def _buscar_pypi() -> str:
    """Versão mais recente publicada (string vazia se não der p/ saber)."""
    try:
        pedido = urllib.request.Request(
            URL_PYPI, headers={"User-Agent": f"tidal-dl-ultra/{__version__}"}
        )
        with urllib.request.urlopen(pedido, timeout=10) as resposta:
            dados = json.loads(resposta.read().decode("utf-8"))
        return str((dados.get("info") or {}).get("version") or "")
    except Exception:
        return ""


def _tupla_versao(versao: str) -> tuple[int, ...]:
    partes = []
    for trecho in str(versao).replace("-", ".").split("."):
        digitos = "".join(c for c in trecho if c.isdigit())
        partes.append(int(digitos) if digitos else 0)
    return tuple(partes)


def cmd_update(buscar: Callable[[], str] | None = None) -> int:
    """0 = atualizado ou versão nova avisada; 1 = não deu p/ conferir."""
    from ultra_core.ui import render_aviso_update

    nova = (buscar or _buscar_pypi)()
    if not nova:
        ui.warn("Não foi possível conferir a versão no PyPI (sem rede?).")
        return 1
    if _tupla_versao(nova) > _tupla_versao(__version__):
        ui.emit_always(render_aviso_update(
            __version__, nova,
            comando="pip install -U tidal-dl-ultra",
            terminal=ui.padrao,
        ))
        return 0
    ui.ok(f"tidal-dl-ultra {__version__} já é a versão mais recente.")
    return 0
