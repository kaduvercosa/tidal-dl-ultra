"""Shim: report.html (implementação em ``ultra_core.auxiliares.report_viewer``).

Mesmo HTML do qobuz-dl-ultra (lote 4). ``python3 -m tidal_dl.report_viewer``.
"""

from __future__ import annotations

import sys as _sys
import types as _types
from typing import Any

from ultra_core.auxiliares import report_viewer as _nucleo
from ultra_core.auxiliares.report_viewer import (
    _ESTADO_LABEL as _ESTADO_LABEL,
)
from ultra_core.auxiliares.report_viewer import (
    _STATUS_LABEL as _STATUS_LABEL,
)
from ultra_core.auxiliares.report_viewer import (
    _TIPO_LABEL as _TIPO_LABEL,
)
from ultra_core.auxiliares.report_viewer import (
    REPORT_FILENAME as REPORT_FILENAME,
)
from ultra_core.auxiliares.report_viewer import (
    Optional as Optional,
)
from ultra_core.auxiliares.report_viewer import (
    _badge as _badge,
)
from ultra_core.auxiliares.report_viewer import (
    _fmt_dt as _fmt_dt,
)
from ultra_core.auxiliares.report_viewer import (
    _renderizar_faixa as _renderizar_faixa,
)

# Reexports explícitos (mypy enxerga; o globals() abaixo cobre o resto).
from ultra_core.auxiliares.report_viewer import (
    argparse as argparse,
)
from ultra_core.auxiliares.report_viewer import (
    carregar_report as carregar_report,
)
from ultra_core.auxiliares.report_viewer import (
    esc as esc,
)
from ultra_core.auxiliares.report_viewer import (
    html as html,
)
from ultra_core.auxiliares.report_viewer import (
    json as json,
)
from ultra_core.auxiliares.report_viewer import (
    main as main,
)
from ultra_core.auxiliares.report_viewer import (
    os as os,
)
from ultra_core.auxiliares.report_viewer import (
    renderizar_html as renderizar_html,
)
from ultra_core.auxiliares.report_viewer import (
    sys as sys,
)
from ultra_core.auxiliares.report_viewer import (
    webbrowser as webbrowser,
)

globals().update({nome: valor for nome, valor in vars(_nucleo).items() if not nome.startswith("__")})


class _ModuloShim(_types.ModuleType):
    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim

if __name__ == "__main__":
    _nucleo.main()
