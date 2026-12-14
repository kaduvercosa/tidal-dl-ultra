"""Shim: report.html (implementação em ``ultra_core.auxiliares.report_viewer``).

Mesmo HTML do qobuz-dl-ultra (lote 4). ``python3 -m tidal_dl.report_viewer``.
"""

from __future__ import annotations

import sys as _sys
import types as _types
from typing import Any

from ultra_core.auxiliares import report_viewer as _nucleo

# Reexports explícitos (mypy enxerga; o globals() abaixo cobre o resto).
from ultra_core.auxiliares.report_viewer import (
    argparse as argparse,
    html as html,
    json as json,
    os as os,
    sys as sys,
    webbrowser as webbrowser,
    Optional as Optional,
    REPORT_FILENAME as REPORT_FILENAME,
    carregar_report as carregar_report,
    esc as esc,
    _STATUS_LABEL as _STATUS_LABEL,
    _ESTADO_LABEL as _ESTADO_LABEL,
    _TIPO_LABEL as _TIPO_LABEL,
    _fmt_dt as _fmt_dt,
    _badge as _badge,
    _renderizar_faixa as _renderizar_faixa,
    renderizar_html as renderizar_html,
    main as main,
)

globals().update(
    {nome: valor for nome, valor in vars(_nucleo).items() if not nome.startswith("__")}
)


class _ModuloShim(_types.ModuleType):
    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim

if __name__ == "__main__":
    _nucleo.main()
