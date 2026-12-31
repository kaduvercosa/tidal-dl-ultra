"""tidal-dl-ultra: downloader de terminal para o Tidal (irmão do qobuz-dl-ultra)."""

import os as _os
import sys as _sys

from .compatibilidade.imports_legados import (
    instalar_aliases_legados as _instalar_aliases_legados,
)

_instalar_aliases_legados()

if any(a.startswith(("--perfil", "--profile")) for a in _sys.argv) or (
    "TIDAL_DL_PROFILE" in _os.environ
):  # perfil de conta: tem de valer ANTES de `color`/`cli` calcularem os caminhos
    from tidal_dl.configuracao import perfil as _perfil

    _perfil.preparar_ou_sair(_sys.argv[1:])

if (
    "--atalho" in _sys.argv
    or "--atalho-json" in _sys.argv
    or _os.environ.get("TIDAL_DL_ATALHO", "").strip() == "1"
):  # modo Atalho do iOS: avisar o iOS já na partida
    from tidal_dl.auxiliares import _partida

    # Só comando que baixa liga na importação: com o ambiente
    # herdado, consulta (`fila listar`) gravava andamento falso.
    if _partida.comando_baixa(_sys.argv[1:]):
        _partida.ligar()

__version__ = "0.7.0"
