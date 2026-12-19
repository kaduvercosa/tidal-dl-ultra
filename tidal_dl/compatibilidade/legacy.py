"""Compatibilidade de import para módulos reorganizados em subpacotes."""

import sys
from importlib import import_module
from types import ModuleType


def alias_legacy(name: str, target: str) -> ModuleType:
    """Aponta um caminho antigo de módulo para sua implementação atual."""
    module = import_module(target)
    sys.modules[name] = module
    return module
