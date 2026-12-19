"""Caminho antigo compatível; a implementação fica em tidal_dl.biblioteca."""

from typing import Any

from tidal_dl._compat import alias_legacy

_implementation = alias_legacy(__name__, "tidal_dl.biblioteca.library_organizer")


def __getattr__(name: str) -> Any:
    return getattr(_implementation, name)
