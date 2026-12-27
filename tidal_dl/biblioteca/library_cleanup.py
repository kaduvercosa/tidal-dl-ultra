"""Comando `tidal-dl cleanup [PASTA]`: limpa o que ficou para trás.

Mesmas flags e comportamento do `cleanup` do qobuz-dl-ultra:

  cleanup [PASTA]            só mostra o que seria removido (simulação)
  cleanup [PASTA] --apagar   remove de verdade
  cleanup --idade HORAS      idade mínima dos temporários (padrão: 24)

Remove dois tipos de lixo da biblioteca, e nada além deles:
  1. temporários de download abandonados (`*.part`, `~tmp_*`, `*.atomic.tmp`
     e o tmp da sentinela); só entram os parados há mais de `--idade`
     horas, então um download em andamento nunca é tocado;
  2. pastas que ficaram completamente vazias (sem arquivo nenhum, nem oculto).

Nunca apaga áudio, capa, letra, relatório nem a própria pasta raiz.
Links simbólicos nunca são seguidos nem apagados.

O painel também reporta a lixeira do a-Shell/iOS (``~/Documents/.Trash``,
só no iOS; fora é no-op): na simulação diz o que liberaria, e com
``--apagar`` força a limpeza automática dela (ignora o throttle de
24h, respeitando retenção/teto/graça de 1 hora e ``trash_auto_clean``).
``--force`` sozinho nunca apaga nada: só força a simulação da lixeira.
"""

from __future__ import annotations

import os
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
    raiz: str,
    *,
    max_age_seconds: float = 24 * 3600,
    dry_run: bool = True,
    inventario: Any = None,
) -> list[str]:
    """Temporários parados há mais de ``max_age_seconds`` sob ``raiz``.

    ``dry_run=True`` (padrão) apenas lista; com False, apaga e devolve os
    caminhos removidos. Symlinks são ignorados. ``inventario`` é a
    foto já levantada por quem chama (sem novo walk).
    """
    if inventario is None:
        from tidal_dl.biblioteca.inventario import levantar

        inventario = levantar(raiz)
    found = inventario.temporarios(STALE_PATTERNS, max_age_seconds=max_age_seconds)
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


def pastas_vazias(raiz: str, ignorar: frozenset = frozenset(), inventario: Any = None) -> list[str]:
    """Pastas sob ``raiz`` sem nenhum arquivo, nem em subpastas.

    ``ignorar`` são arquivos que serão apagados antes (os temporários):
    pastas que só tinham eles contam como vazias. Links simbólicos nunca
    contam. A própria ``raiz`` nunca entra. A ordem é de baixo para cima,
    então apagar na sequência esvazia os pais.
    """
    if inventario is None:
        from tidal_dl.biblioteca.inventario import levantar

        inventario = levantar(raiz)
    return inventario.pastas_vazias(ignorar)


def _remover_pastas(pastas: list[str]) -> list[str]:
    removidas = []
    for pasta in pastas:
        try:
            os.rmdir(pasta)
        except OSError:
            continue  # ganhou arquivo desde a varredura, ou sem permissão
        removidas.append(pasta)
    return removidas


async def cmd_cleanup(args: Any, *, directory: str, settings: Any = None) -> int:
    """Executa ``cleanup``; devolve 0 (ok) ou 1 (pasta inexistente)."""
    raiz = os.path.abspath(os.path.expanduser(directory))
    apagar = bool(getattr(args, "apagar", False))
    if not os.path.isdir(raiz):
        # A lixeira tem caminho independente da biblioteca (ex.: a
        # pasta de downloads foi movida para ela): reporta/força a
        # lixeira mesmo assim, sem mudar o código de saída.
        from tidal_dl.auxiliares import lixeira

        resultado_lixeira = await lixeira.executar_async(
            settings,
            forcar=apagar or bool(getattr(args, "force", False)),
            dry_run=not apagar,
            mostrar_linha=False,
        )
        ui.error(f"Pasta não encontrada: {raiz}")
        ui.emit(ui.colorir_rotulo(f"Lixeira: {lixeira.detalhe_curto(resultado_lixeira)}", ui.padrao))
        return 1

    horas = getattr(args, "idade", None)
    horas = IDADE_PADRAO_HORAS if horas is None else float(horas)

    # Um walk só (inventário) e fora do event loop: antes eram dois
    # walks síncronos travando o laço.
    import asyncio

    def _limpar() -> tuple[list[str], list[str]]:
        from tidal_dl.biblioteca.inventario import levantar

        inventario = levantar(raiz)
        temporarios = temporarios_abandonados(
            raiz, max_age_seconds=horas * 3600, dry_run=not apagar, inventario=inventario
        )
        # Em simulação os temporários ainda existem: conte-os como já removidos.
        vazias = pastas_vazias(raiz, ignorar=frozenset(temporarios), inventario=inventario)
        if apagar:
            vazias = _remover_pastas(vazias)
        return temporarios, vazias

    temporarios, vazias = await asyncio.to_thread(_limpar)

    # Lixeira do iOS: simulação reporta o que liberaria; --apagar
    # força a varredura (sem throttle). --force sozinho continua
    # simulação -- apagar exige --apagar, como sempre.
    from tidal_dl.auxiliares import lixeira

    resultado_lixeira = await lixeira.executar_async(
        settings,
        forcar=apagar or bool(getattr(args, "force", False)),
        dry_run=not apagar,
        mostrar_linha=False,
    )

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
                ("Lixeira", lixeira.detalhe_curto(resultado_lixeira)),
            ],
        )
    ]
    if not temporarios and not vazias and not resultado_lixeira.bytes_liberados:
        blocos.append(ap.conclusao("Nada para limpar."))
    for rotulo, itens in (("Temporários", temporarios), ("Pastas vazias", vazias)):
        if not itens:
            continue
        lista = [os.path.relpath(caminho, raiz) for caminho in itens[:_LISTA_MAX]]
        if len(itens) > _LISTA_MAX:
            lista.append(f"… e mais {len(itens) - _LISTA_MAX}")
        blocos.append(ap.painel(rotulo.upper(), linhas=lista))
    if (temporarios or vazias or resultado_lixeira.bytes_liberados) and not apagar:
        blocos.append(
            ap.comando_sugerido(
                "tidal-dl cleanup --apagar",
                rotulo="Para remover de verdade",
                sufixo="(nada foi apagado)",
            )
        )
    ap.emitir(*blocos)
    return 0
