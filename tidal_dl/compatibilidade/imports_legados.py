"""Aliases preguiçosos para os caminhos de módulos anteriores à reorganização."""

from __future__ import annotations

import sys
from importlib import import_module
from importlib.abc import Loader, MetaPathFinder
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import CodeType, ModuleType


class _AliasLoader(Loader):
    """Carrega o módulo canônico e reutiliza o mesmo objeto no nome legado."""

    def __init__(self, destino: str) -> None:
        self.destino = destino

    def create_module(self, spec: object) -> ModuleType:
        return import_module(self.destino)

    def exec_module(self, module: ModuleType) -> None:
        # create_module devolveu o módulo canônico (mesmo objeto no
        # nome legado); o import system gravou nele nome/spec do
        # alias, deixando loader/package divergindo do spec --
        # DeprecationWarning no 3.15 (hooks/auth legados avisavam).
        # Restaura a identidade canônica inteira e consistente.
        canonico = self._spec_canonico()
        module.__name__ = self.destino
        module.__spec__ = canonico
        module.__loader__ = canonico.loader
        module.__package__ = canonico.parent
        module.__cached__ = canonico.cached  # type: ignore[attr-defined]
        if canonico.origin is not None:
            module.__file__ = canonico.origin
        if canonico.submodule_search_locations is not None:
            module.__path__ = canonico.submodule_search_locations

    # `python -m <nome legado>` passa pelo runpy, que não importa o módulo: ele
    # pede ao loader o código (`get_code`) e o arquivo de origem. Sem estes
    # métodos o erro é "'_AliasLoader' object has no attribute 'get_code'".
    # Todos delegam ao loader do módulo canônico, então valem igual na
    # instalação do PyPI e na editável (`pip install -e`).
    def _spec_canonico(self) -> ModuleSpec:
        # Não usa `find_spec(destino)`: depois que o alias é importado o
        # importlib grava o spec do alias em `sys.modules[destino].__spec__`, e
        # `find_spec` devolveria este mesmo loader (recursão infinita). Pergunta
        # direto aos finders reais, pulando o dos aliases; assim também vale o
        # finder da instalação editável.
        pai = self.destino.rpartition(".")[0]
        caminho = getattr(import_module(pai), "__path__", None) if pai else None
        for finder in sys.meta_path:
            procurar = getattr(finder, "find_spec", None)
            if procurar is None or isinstance(finder, _AliasFinder):
                continue
            spec = procurar(self.destino, caminho)
            if spec is not None and spec.loader is not None:
                return spec
        raise ImportError(f"módulo canônico {self.destino!r} não encontrado", name=self.destino)

    def get_filename(self, fullname: str) -> str:
        origem = self._spec_canonico().origin
        if origem is None:
            raise ImportError(f"{self.destino!r} não tem arquivo", name=fullname)
        return origem

    def get_code(self, fullname: str) -> CodeType | None:
        loader = self._spec_canonico().loader
        obter = getattr(loader, "get_code", None)
        return obter(self.destino) if obter is not None else None

    def get_source(self, fullname: str) -> str | None:
        loader = self._spec_canonico().loader
        obter = getattr(loader, "get_source", None)
        return obter(self.destino) if obter is not None else None

    def is_package(self, fullname: str) -> bool:
        return self._spec_canonico().submodule_search_locations is not None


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

                aliases[nome_antigo] = f"{prefixo}.{pacote.name}.{arquivo.stem}"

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
        loader = _AliasLoader(destino)
        # Spec do alias consistente com o canônico (origin/cached/
        # parent): module_from_spec grava loader/cached/
        # __package__ a partir dele, e divergir de __spec__ é
        # DeprecationWarning no 3.15. Sem spec canônico legível,
        # spec mínimo (exec_module restaura a identidade).
        try:
            canonico = loader._spec_canonico()
        except ImportError:
            return ModuleSpec(fullname, loader)
        spec = ModuleSpec(
            fullname,
            loader,
            origin=canonico.origin,
            is_package=canonico.submodule_search_locations is not None,
        )
        spec.cached = canonico.cached
        spec.submodule_search_locations = canonico.submodule_search_locations
        return spec


_FINDER = _AliasFinder()


def instalar_aliases_legados() -> None:
    """Registra uma única busca preguiçosa pelos caminhos antigos do pacote."""
    if _FINDER not in sys.meta_path:
        sys.meta_path.insert(0, _FINDER)
