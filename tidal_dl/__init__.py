"""tidal-dl-ultra: downloader de terminal para o Tidal (irmão do qobuz-dl-ultra)."""

from .compatibilidade.imports_legados import (
    instalar_aliases_legados as _instalar_aliases_legados,
)

_instalar_aliases_legados()

import os as _os
import sys as _sys

if any(a.startswith(("--perfil", "--profile")) for a in _sys.argv) or (
    "TIDAL_DL_PROFILE" in _os.environ
):  # perfil de conta: tem de valer ANTES de `color`/`cli` calcularem os caminhos
    from tidal_dl.configuracao import perfil as _perfil

    _perfil.preparar_ou_sair(_sys.argv[1:])

if "--atalho" in _sys.argv:  # modo Atalho do iOS: avisar o iOS já na partida
    from tidal_dl.auxiliares import _partida

    _partida.ligar()

__version__ = "0.5.8.4"
