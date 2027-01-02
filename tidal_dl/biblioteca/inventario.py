"""Inventário único da biblioteca: um walk serve a vários consumidores.

Library review fazia até 5 walks (relatório, temporários, pastas
vazias, duplicatas e catálogo do núcleo); cleanup fazia 2 e doctor 2.
Aqui a árvore é levantada UMA vez -- áudios, arquivos e pastas -- e
cada consumidor deriva o que precisa da foto, com as regras dele
(ignorar ``_duplicatas`` nas duplicatas, idade dos temporários,
pastas vazias de baixo para cima).

Limites honestos: o catálogo (``run_scan``) e a descoberta de
sentinelas do ultra-core fazem o próprio walk (regras de
profundidade/symlink/classificação deles) e não aceitam inventário
injetado; replicar essa lógica aqui só para evitar o walk criaria
divergência. Esses dois continuam com a varredura deles.
"""

from __future__ import annotations

import fnmatch
import os
import re
import time
from dataclasses import dataclass, field

EXTENSOES_AUDIO = (".flac", ".mp3", ".m4a")


@dataclass
class Inventario:
    """Foto da árvore: entradas (pasta, subpastas, arquivos) + áudios."""

    raiz: str
    entradas: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = field(default_factory=list)
    audios: list[str] = field(default_factory=list)

    def audios_sem(self, ignorar: tuple[str, ...] = ("_duplicatas",)) -> list[str]:
        """Áudios fora das pastas ignoradas (regra das duplicatas)."""
        pular = set(ignorar)
        return [
            caminho
            for caminho in self.audios
            if not pular.intersection(os.path.relpath(caminho, self.raiz).split(os.sep)[:-1])
        ]

    def temporarios(self, padroes: tuple[str, ...], *, max_age_seconds: float = 24 * 3600) -> list[str]:
        """Temporários parados há mais de ``max_age_seconds`` (sem apagar)."""
        cutoff = time.time() - max_age_seconds
        achados: list[str] = []
        for pasta, _subpastas, arquivos in self.entradas:
            for nome in arquivos:
                if not any(fnmatch.fnmatchcase(nome, padrao) for padrao in padroes):
                    continue
                caminho = os.path.join(pasta, nome)
                try:
                    if os.path.islink(caminho) or os.stat(caminho).st_mtime > cutoff:
                        continue
                except OSError:
                    continue
                achados.append(caminho)
        return sorted(achados)

    def pastas_vazias(self, ignorar: frozenset = frozenset()) -> list[str]:
        """Pastas sem nenhum arquivo (nem em subpastas), de baixo para cima.

        ``ignorar`` são arquivos que serão apagados antes. A raiz
        nunca entra; symlink de pasta não conta.
        """
        vazias: set[str] = set()
        resultado: list[str] = []
        for pasta, subpastas, arquivos in reversed(self.entradas):
            if os.path.abspath(pasta) == os.path.abspath(self.raiz):
                continue
            if os.path.islink(pasta):
                continue
            tem_arquivo = any(os.path.join(pasta, nome) not in ignorar for nome in arquivos)
            subpastas_ok = all(os.path.join(pasta, sub) in vazias for sub in subpastas)
            if not tem_arquivo and subpastas_ok:
                vazias.add(pasta)
                resultado.append(pasta)
        return resultado

    def contagens_doctor(self) -> tuple[int, int]:
        """(temporários ~tmp_, pastas [IN PROGRESS]) p/ o doctor."""
        leftovers = sum(
            1 for _pasta, _subs, arquivos in self.entradas for nome in arquivos if nome.startswith("~tmp_")
        )
        stuck = sum(
            1
            for _pasta, subpastas, _arquivos in self.entradas
            for nome in subpastas
            if re.match(r"\[\s*IN\s+PROGRESS\s*\]", nome, re.IGNORECASE)
        )
        return leftovers, stuck


def levantar(raiz: str) -> Inventario:
    """Um walk só, ordem estável (pastas e nomes ordenados)."""
    raiz = os.path.expanduser(raiz)
    inventario = Inventario(raiz=raiz)
    for pasta, subpastas, arquivos in os.walk(raiz):
        subpastas.sort()
        nomes = tuple(sorted(arquivos))
        inventario.entradas.append((pasta, tuple(subpastas), nomes))
        for nome in nomes:
            if os.path.splitext(nome)[1].lower() in EXTENSOES_AUDIO:
                inventario.audios.append(os.path.join(pasta, nome))
    return inventario
