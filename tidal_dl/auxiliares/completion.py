"""Autocompletar do shell (``tidal-dl completion bash|zsh|fish|powershell``).

Gerado do parser real (comandos, aliases e flags de cada subcomando),
como no qobuz-dl-ultra: comando novo entra no completion sozinho, sem
lista mantida à mão. Só imprime o script; quem instala é a pessoa.
"""

from __future__ import annotations

import argparse


def _inventario(parser: argparse.ArgumentParser) -> tuple[list[str], dict[str, list[str]], list[str]]:
    """``(comandos+aliases, {comando: flags}, flags globais)`` do parser."""
    comandos: list[str] = []
    flags_por_comando: dict[str, list[str]] = {}
    globais: list[str] = []
    for acao in parser._actions:
        if isinstance(acao, argparse._SubParsersAction):
            for nome, sub in acao.choices.items():
                comandos.append(nome)
                flags = []
                for sub_acao in sub._actions:
                    flags.extend(sub_acao.option_strings)
                flags_por_comando[nome] = sorted(set(flags))
        elif acao.option_strings:
            globais.extend(acao.option_strings)
    return sorted(set(comandos)), flags_por_comando, sorted(set(globais))


def gerar_completion(parser: argparse.ArgumentParser, shell: str) -> str:
    comandos, por_comando, globais = _inventario(parser)
    todas_flags = sorted(set(globais) | {f for flags in por_comando.values() for f in flags})
    if shell == "bash":
        casos = "\n".join(
            f'        {nome}) opts="{" ".join(flags)}" ;;' for nome, flags in sorted(por_comando.items())
        )
        return (
            "# tidal-dl completion (bash) -- gerado por `tidal-dl completion bash`\n"
            "_tidal_dl() {\n"
            "    local cur prev opts\n"
            '    cur="${COMP_WORDS[COMP_CWORD]}"\n'
            '    prev="${COMP_WORDS[COMP_CWORD-1]}"\n'
            f'    local comandos="{" ".join(comandos)}"\n'
            f'    local globais="{" ".join(globais)}"\n'
            '    if [ "$COMP_CWORD" -eq 1 ]; then\n'
            '        COMPREPLY=( $(compgen -W "$comandos $globais" -- "$cur") )\n'
            "        return\n"
            "    fi\n"
            '    case "${COMP_WORDS[1]}" in\n'
            f"{casos}\n"
            '        *) opts="$globais" ;;\n'
            "    esac\n"
            '    COMPREPLY=( $(compgen -W "$opts" -- "$cur") )\n'
            "}\n"
            "complete -F _tidal_dl tidal-dl tdl\n"
        )
    if shell == "zsh":
        linhas_cmd = "\n".join(f"    '{nome}:comando tidal-dl'" for nome in comandos)
        return (
            "#compdef tidal-dl tdl\n"
            "# tidal-dl completion (zsh) -- gerado por `tidal-dl completion zsh`\n"
            "_tidal_dl() {\n"
            "  local -a comandos\n"
            "  comandos=(\n"
            f"{linhas_cmd}\n"
            "  )\n"
            "  if (( CURRENT == 2 )); then\n"
            "    _describe 'comando' comandos\n"
            f"    _arguments '*: :({' '.join(globais)})'\n"
            "  else\n"
            f"    _arguments '*: :({' '.join(todas_flags)})'\n"
            "  fi\n"
            "}\n"
            '_tidal_dl "$@"\n'
        )
    if shell == "fish":
        linhas = [
            "# tidal-dl completion (fish) -- gerado por `tidal-dl completion fish`",
            "complete -c tidal-dl -f",
        ]
        for nome in comandos:
            linhas.append(f"complete -c tidal-dl -n '__fish_use_subcommand' -a {nome}")
        for nome, flags in sorted(por_comando.items()):
            for flag in flags:
                if flag.startswith("--"):
                    linhas.append(
                        f"complete -c tidal-dl -n '__fish_seen_subcommand_from {nome}' -l {flag[2:]}"
                    )
                elif flag.startswith("-") and len(flag) == 2:
                    linhas.append(
                        f"complete -c tidal-dl -n '__fish_seen_subcommand_from {nome}' -s {flag[1]}"
                    )
        return "\n".join(linhas) + "\n"
    if shell == "powershell":
        # Register-ArgumentCompleter nativo do PowerShell 5.1+/7: sem
        # módulo externo. Instalar: `tidal-dl completion powershell >>
        # $PROFILE` e reabrir o terminal.
        mapa = "\n".join(
            f"        '{nome}' = @({', '.join(repr(flag) for flag in flags)})"
            for nome, flags in sorted(por_comando.items())
        )
        return (
            "# tidal-dl completion (powershell) -- gerado por `tidal-dl completion powershell`\n"
            "# Instalar: tidal-dl completion powershell >> $PROFILE\n"
            "Register-ArgumentCompleter -Native -CommandName tidal-dl, tdl -ScriptBlock {\n"
            "    param($wordToComplete, $commandAst, $cursorPosition)\n"
            f"    $comandos = @({', '.join(repr(nome) for nome in comandos)})\n"
            f"    $globais = @({', '.join(repr(flag) for flag in globais)})\n"
            "    $flagsPorComando = @{\n"
            f"{mapa}\n"
            "    }\n"
            "    $palavras = @($commandAst.CommandElements | ForEach-Object { $_.ToString() })\n"
            "    if ($palavras.Count -le 2) {\n"
            "        $candidatos = $comandos + $globais\n"
            "    } elseif ($flagsPorComando.ContainsKey($palavras[1])) {\n"
            "        $candidatos = $flagsPorComando[$palavras[1]] + $globais\n"
            "    } else {\n"
            "        $candidatos = $globais\n"
            "    }\n"
            "    $candidatos | Where-Object { $_ -like \"$wordToComplete*\" } | ForEach-Object {\n"
            "        [System.Management.Automation.CompletionResult]::new($_, $_, 'ParameterValue', $_)\n"
            "    }\n"
            "}\n"
        )
    raise ValueError(f"shell desconhecido: {shell} (use bash, zsh, fish ou powershell)")
