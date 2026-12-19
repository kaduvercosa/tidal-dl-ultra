"""Aliases preguiçosos para os caminhos de módulos anteriores à reorganização."""

from __future__ import annotations

from importlib import import_module
from importlib.abc import Loader, MetaPathFinder
from importlib.util import spec_from_loader
from pathlib import Path
import sys
from types import ModuleType


class _AliasLoader(Loader):
    """Carrega o módulo canônico e reutiliza o mesmo objeto no nome legado."""

    def __init__(self, destino: str) -> None:
        self.destino = destino

    def create_module(self, spec: object) -> ModuleType:
        return import_module(self.destino)

    def exec_module(self, module: ModuleType) -> None:
        # create_module já devolveu o módulo canônico e executado.
        return None


class _AliasFinder(MetaPathFinder):
    """Resolve imports antigos sem manter dezenas de arquivos-fachada na raiz."""

    def __init__(self) -> None:
        self.aliases = self._descobrir_aliases()

    @staticmethod
    def _descobrir_aliases() -> dict[str, str]:
        raiz = Path(__file__).resolve().parents[1]
        prefixo = raiz.name
        aliases: dict[str, str] = {}

        for pacote in raiz.iterdir():
            if (
                not pacote.is_dir()
                or pacote.name == "compatibilidade"
                or not (pacote / "__init__.py").is_file()
            ):
                continue

            for arquivo in pacote.glob("*.py"):
                if arquivo.stem in {"__init__", "__main__"}:
                    continue

                legado = arquivo.stem
                if pacote.name == "apple":
                    legado = f"apple_{legado}"
                elif pacote.name == "ui" and legado == "progress_tracker":
                    legado = "progress"

                nome_antigo = f"{prefixo}.{legado}"
                caminho_antigo = raiz / f"{legado}.py"
                pacote_antigo = raiz / legado / "__init__.py"
                if caminho_antigo.exists() or pacote_antigo.is_file():
                    continue

                aliases[nome_antigo] = (
                    f"{prefixo}.{pacote.name}.{arquivo.stem}"
                )

        aliases[f"{prefixo}._compat"] = f"{prefixo}.compatibilidade.legacy"
        return aliases

    def find_spec(
        self,
        fullname: str,
        path: object = None,
        target: ModuleType | None = None,
    ):
        destino = self.aliases.get(fullname)
        if destino is None:
            return None
        return spec_from_loader(fullname, _AliasLoader(destino))


_FINDER = _AliasFinder()


def instalar_aliases_legados() -> None:
    """Registra uma única busca preguiçosa pelos caminhos antigos do pacote."""
    if _FINDER not in sys.meta_path:
        sys.meta_path.insert(0, _FINDER)
