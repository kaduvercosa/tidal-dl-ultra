"""Comando `tidal-dl cleanup [PASTA]`: limpa o que ficou para trás.

Mesmas flags e comportamento do `cleanup` do qobuz-dl-ultra:

  cleanup [PASTA]            só mostra o que seria removido (simulação)
  cleanup [PASTA] --apagar   remove de verdade
  cleanup --idade HORAS      idade mínima dos temporários (padrão: 24)

Remove dois tipos de lixo, e nada além deles:
  1. temporários de download abandonados (`*.part`, `~tmp_*`, `*.atomic.tmp`
     e o tmp da sentinela); só entram os parados há mais de `--idade`
     horas, então um download em andamento nunca é tocado;
  2. pastas que ficaram completamente vazias (sem arquivo nenhum, nem oculto).

Nunca apaga áudio, capa, letra, relatório nem a própria pasta raiz.
Links simbólicos nunca são seguidos nem apagados.
"""

from __future__ import annotations

import fnmatch
import os
import time
from typing import Any

from tidal_dl import ui

IDADE_PADRAO_HORAS = 24.0
_LISTA_MAX = 15

# Temporários que os dois programas deixam quando um download é interrompido.
STALE_PATTERNS = (
    "*.part",
    "*.atomic.tmp",
    "~tmp_*",
    ".streamrip.json.tmp",
    ".~tidal-organize-*",
    ".~tidal-undo-*",
)


def temporarios_abandonados(
    raiz: str, *, max_age_seconds: float = 24 * 3600, dry_run: bool = True
) -> list[str]:
    """Temporários parados há mais de ``max_age_seconds`` sob ``raiz``.

    ``dry_run=True`` (padrão) apenas lista; com False, apaga e devolve os
    caminhos removidos. Symlinks são ignorados.
    """
    cutoff = time.time() - max_age_seconds
    found: list[str] = []
    for dirpath, _dirnames, filenames in os.walk(raiz):
        for name in filenames:
            if not any(fnmatch.fnmatchcase(name, pat) for pat in STALE_PATTERNS):
                continue
            full = os.path.join(dirpath, name)
            try:
                if os.path.islink(full) or os.stat(full).st_mtime > cutoff:
                    continue
            except OSError:
                continue
            found.append(full)
    found.sort()
    if dry_run:
        return found
    removidos: list[str] = []
    for caminho in found:
        try:
            os.remove(caminho)
            removidos.append(caminho)
        except OSError:
            continue  # sumiu ou sem permissão: deixa
    return removidos


def pastas_vazias(raiz: str, ignorar: frozenset = frozenset()) -> list[str]:
    """Pastas sob ``raiz`` sem nenhum arquivo, nem em subpastas.

    ``ignorar`` são arquivos que serão apagados antes (os temporários):
    pastas que só tinham eles contam como vazias. Links simbólicos nunca
    contam. A própria ``raiz`` nunca entra. A ordem é de baixo para cima,
    então apagar na sequência esvazia os pais.
    """
    vazias: set[str] = set()
    resultado: list[str] = []
    for dirpath, dirnames, filenames in os.walk(raiz, topdown=False):
        if os.path.abspath(dirpath) == os.path.abspath(raiz):
            continue
        if os.path.islink(dirpath):
            continue
        tem_arquivo = any(os.path.join(dirpath, nome) not in ignorar for nome in filenames)
        subpastas_ok = all(os.path.join(dirpath, d) in vazias for d in dirnames)
        if not tem_arquivo and subpastas_ok:
            vazias.add(dirpath)
            resultado.append(dirpath)
    return resultado


def _remover_pastas(pastas: list[str]) -> list[str]:
    removidas = []
    for pasta in pastas:
        try:
            os.rmdir(pasta)
        except OSError:
            continue  # ganhou arquivo desde a varredura, ou sem permissão
        removidas.append(pasta)
    return removidas


async def cmd_cleanup(args: Any, *, directory: str) -> int:
    """Executa ``cleanup``; devolve 0 (ok) ou 1 (pasta inexistente)."""
    raiz = os.path.abspath(os.path.expanduser(directory))
    if not os.path.isdir(raiz):
        ui.error(f"Pasta não encontrada: {raiz}")
        return 1

    apagar = bool(getattr(args, "apagar", False))
    horas = getattr(args, "idade", None)
    horas = IDADE_PADRAO_HORAS if horas is None else float(horas)

    temporarios = temporarios_abandonados(raiz, max_age_seconds=horas * 3600, dry_run=not apagar)
    # Em simulação os temporários ainda existem: conte-os como já removidos.
    vazias = pastas_vazias(raiz, ignorar=frozenset(temporarios))
    if apagar:
        vazias = _remover_pastas(vazias)

    titulo = "LIMPEZA" if apagar else "LIMPEZA (simulação)"
    verbo = "Removidos" if apagar else "A remover"
    ap = ui.apresentacao()
    blocos: list = [
        ap.painel(
            titulo,
            pares=[
                ("Pasta", raiz),
                (f"{verbo}: temporários", len(temporarios)),
                (f"{verbo}: pastas vazias", len(vazias)),
            ],
        )
    ]
    if not temporarios and not vazias:
        blocos.append(ap.conclusao("Nada para limpar."))
    for rotulo, itens in (("Temporários", temporarios), ("Pastas vazias", vazias)):
        if not itens:
            continue
        lista = [os.path.relpath(caminho, raiz) for caminho in itens[:_LISTA_MAX]]
        if len(itens) > _LISTA_MAX:
            lista.append(f"… e mais {len(itens) - _LISTA_MAX}")
        blocos.append(ap.painel(rotulo.upper(), linhas=lista))
    if (temporarios or vazias) and not apagar:
        blocos.append(
            ap.comando_sugerido(
                "tidal-dl cleanup --apagar",
                rotulo="Para remover de verdade",
                sufixo="(nada foi apagado)",
            )
        )
    ap.emitir(*blocos)
    return 0
