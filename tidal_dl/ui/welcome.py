"""Tela inicial informativa (``tidal-dl`` sem argumentos e ``--help`` da raiz).

Os painéis são os do ultra-core (``render_home``, o mesmo desenho do
qobuz-dl-ultra -- logo/versão, início rápido, comandos em tabela ou
cartões, flags globais, dicas, até 110 colunas), mais o painel Sessão
(login/qualidade/pasta/baixados, só arquivos locais) e o aviso de versão
nova no PyPI -- os dois, como no qobuz. A checagem roda em segundo plano
enquanto a tela é montada e pode ser desligada com
``TIDAL_DL_NO_UPDATE_CHECK=1``.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from typing import Optional

from ultra_core.ui import ComandoInfo, render_home

from tidal_dl import __version__, ui
from tidal_dl.biblioteca import db as dbm
from tidal_dl.configuracao.constants import QUALITY_LABELS

_LOGO_FONT = {
    "A": ["01110", "10001", "11111", "10001", "10001"],
    "D": ["11110", "10001", "10001", "10001", "11110"],
    "I": ["11111", "00100", "00100", "00100", "11111"],
    "L": ["10000", "10000", "10000", "10000", "11111"],
    "R": ["11110", "10001", "11110", "10100", "10010"],
    "T": ["11111", "00100", "00100", "00100", "00100"],
    "U": ["10001", "10001", "10001", "10001", "01110"],
    "-": ["00000", "00000", "11111", "00000", "00000"],
}
_BLOCK = "\u2588"

COMMAND_DESCRIPTIONS_PT = {
    "login": "Entra no Tidal: navegador (Hi-Res) ou QR (AAC), por perfil.",
    "logout": "Apaga o login deste aparelho, sem apagar preferências.",
    "user": "Conta e assinatura: país, plano, qualidade (--json).",
    "dl": "Baixa álbum, faixa, playlist, mix, artista ou vídeo por URL/lista.",
    "search": "Busca no catálogo e deixa escolher (sem termo: interativo).",
    "interactive": "Abre o menu completo de busca e favoritos (atalhos: i, fun).",
    "lucky": "Baixa os N primeiros resultados de uma busca, sem passar URL.",
    "sync-favorites": "Sincroniza álbuns favoritos e baixa o que falta.",
    "retry": "Baixa de novo só o que faltou/falhou (N, --simular).",
    "sync-playlist": "Pasta local = playlist: baixa o que falta, remove o que saiu.",
    "import-playlist": "Importa playlist por link público ou arquivo e baixa as faixas.",
    "export-playlist": "Exporta playlist p/ manifesto Ultra (qobuz importa).",
    "scan": "Casa a pasta com o catálogo (ID, UPC, nome) e grava sentinelas.",
    "library": "Catálogo local: status, review de tags/capas/letras.",
    "doctor": "Diagnostica ambiente, config, bancos e lixeira iOS (--fix).",
    "inspect": "Faixa local: técnica, tags, capas, letras, autenticidade.",
    "tags": "Corrige tags/capas da pasta, por álbum (--dry-run/--undo).",
    "lyrics": "Injeta letras/traduções faltantes (plana vira sincronizada).",
    "duplicates": "Repetidas: --mover p/ _duplicatas, --desfazer devolve.",
    "cleanup": "Temporários e pastas vazias; lixeira iOS. Simula; --apagar remove.",
    "organize": "Reaplica formatos de pasta/faixa, sem rede (--dry-run/--undo).",
    "stats": "Estatísticas da biblioteca e dos downloads.",
    "config": "config.ini: show, get/set, completar, reset, perfis, backup.",
    "fila": "Fila única (udl/Qobuz/Tidal): adicionar, listar, retry, baixar.",
    "adicionar": "Põe link na fila única e confirma com o nome, sem login.",
    "completion": "Gera o script de autocompletar do shell (bash/zsh/fish/powershell).",
    "hooks": "Exemplos de hooks por shell, dados em TIDAL_DL_*.",
    "update": "Atualiza pelo jeito certo (pip/pipx/Docker/a-Shell); --check confere.",
    "artists": "Artistas seguidos: lista ou sorteia p/ conferir e marcar.",
    "sync-db": "Restaura IDs do Tidal no banco a partir da pasta.",
    "watch": "Observa a pasta e injeta letras em arquivos novos (o mesmo que --watch).",
    "help": "Mostra a tela inicial ou a ajuda completa de um comando (alias: ajuda).",
}

# Uso/exemplo por comando p/ a tabela da home (sem o nome do programa).
COMMAND_USAGE = {
    "login": ("login [--navegador|--qr]", "login"),
    "logout": ("logout", ""),
    "user": ("user [--json]", ""),
    "dl": ("dl [opções] ITEM...", "dl https://tidal.com/browse/album/123456"),
    "search": ("search [-t TIPO] [TERMO...]", "search daft punk"),
    "interactive": ("interactive", "interactive"),
    "lucky": ("lucky [-t TIPO] [-n N] TERMO...", "lucky -t album -n 3 pink floyd"),
    "sync-favorites": ("sync-favorites [opções]", "sync-favorites --download-missing"),
    "retry": ("retry [N|PASTA] [--atalho] [--simular]", "retry --atalho"),
    "sync-playlist": ("sync-playlist [opções] <URL>", "sync-playlist https://tidal.com/browse/playlist/UUID"),
    "import-playlist": ("import-playlist [opções] <URL_OU_ARQUIVO>", "import-playlist playlist.csv"),
    "export-playlist": (
        "export-playlist --output ARQUIVO <URL>",
        "export-playlist --output mix.ultra.json https://tidal.com/browse/playlist/UUID",
    ),
    "scan": ("scan [opções] [DIR]", "scan"),
    "library": ("library [ação] [opções]", "library review ~/Music --json"),
    "doctor": ("doctor [--fix] [--json] [--completo]", "doctor"),
    "inspect": ("inspect [opções] [ARQUIVO_OU_PASTA]", "inspect ~/Music/faixa.flac --completo"),
    "tags": ("tags [--tags-only | --covers-only] [--dry-run] [DIR]", "tags --report"),
    "lyrics": ("lyrics [opções] [PASTA]", "lyrics --dry-run"),
    "duplicates": ("duplicates [PASTA] [opções]", "duplicates --mover"),
    "cleanup": ("cleanup [PASTA] [--apagar] [--force]", "cleanup"),
    "organize": ("organize [opções] [PASTA]", "organize --dry-run"),
    "stats": ("stats [--artistas] [--json]", "stats --artistas"),
    "config": ("config [show|path|get|set|completar|reset|perfis|backup]", "config get quality"),
    "fila": ("fila [adicionar|listar|nome|repetir|retry|limpar|remover|baixar] [LINK ...]", "fila retry"),
    "adicionar": (
        "adicionar LINK [LINK ...] [--simular] [flags]",
        "adicionar https://tidal.com/album/123456",
    ),
    "completion": ("completion bash|zsh|fish|powershell", "completion zsh"),
    "hooks": ("hooks exemplos", "hooks exemplos"),
    "update": ("update [--check] [-y]", "update --check"),
    "artists": ("artists [--modo alfabetica|sorteio] [opções]", "artists --modo sorteio"),
    "sync-db": ("sync-db [PASTA]", "sync-db"),
    "watch": ("watch [PASTA]", "watch"),
    "help": ("help [COMANDO]", "help lyrics"),
}

FLAG_DESCRIPTIONS_PT = {
    "quiet": "mostra só avisos e erros",
    "verbose": "mensagens de depuração",
    "no_color": "desliga as cores",
    "version": "mostra a versão e sai",
    "reset": "cria/reseta o config.ini (assistente)",
    "purge": "apaga o banco de downloads-já-feitos",
    "show_config": "mostra a configuração atual",
    "sync_db": "recupera IDs do Tidal no banco pela pasta local",
    "find_duplicates": "duplicadas por fingerprint de áudio (Chromaprint)",
    "watch": "observa a pasta e injeta letras nos arquivos novos",
    "ui": "densidade visual: auto|compact|comfortable",
    "interactive_layout": "layout do seletor: auto|cartao|compacto|tabela",
    "log_level": "nível de log (DEBUG|INFO|WARNING|ERROR|CRITICAL)",
    "proxy": "proxy HTTP(S) p/ as requisições",
    "perfil": "outra conta em perfis/NOME (fila única; perfil no item)",
}


def _render_word(word: str) -> list[str]:
    rows = ["" for _ in range(5)]
    for i, ch in enumerate(word):
        glyph = _LOGO_FONT[ch]
        for r in range(5):
            rows[r] += "".join(_BLOCK if px == "1" else " " for px in glyph[r])
            if i != len(word) - 1:
                rows[r] += " "
    return rows


def logo_texto(cols: int, *, centrar: bool = True) -> str:
    """Logo TIDAL-DL / ULTRA; em tela estreita (iPhone em pé) cai p/ TDL.

    ``centrar=False`` devolve as linhas cruas (o ``render_home`` do núcleo
    centraliza o bloco; pad aqui dentro deslocaria o logo).
    """
    line1, line2 = _render_word("TIDAL-DL"), _render_word("ULTRA")
    if cols >= len(line1[0]) + 5:
        linhas = []
        for word in (line1, line2):
            pad = " " * max((cols - len(word[0])) // 2, 0) if centrar else ""
            linhas += [pad + row for row in word]
        return "\n".join(linhas)
    short = _render_word("TDL")
    pad = " " * max((cols - len(short[0])) // 2, 0)
    return "\n".join(pad + row for row in short)


def _logo_com_versao(cols: int) -> str:
    """Logo seguido apenas pelo número da versão, centralizado e em cinza."""
    logo = logo_texto(cols)
    versao = f"v{__version__}"
    recuo = " " * max((cols - len(versao)) // 2, 0)
    cinza = ui.padrao.c("\x1b[38;5;245m")
    reset = ui.padrao.c("\x1b[0m")
    return f"{logo}\n{recuo}{cinza}{versao}{reset}"


def print_logo(cols: int) -> None:
    ui.emit(logo_texto(cols))


def extract_subcommands(parser: argparse.ArgumentParser) -> list[tuple[str, Optional[str], str]]:
    action = next((a for a in parser._actions if isinstance(a, argparse._SubParsersAction)), None)
    if action is None:
        return []
    out = []
    for choice in action._choices_actions:
        primary = choice.dest
        sp = action.choices[primary]
        aliases = [n for n, p in action.choices.items() if p is sp and n != primary]
        out.append((primary, ", ".join(aliases) or None, (choice.help or "").replace("%%", "%")))
    return out


def extract_global_flags(parser: argparse.ArgumentParser) -> list[tuple[str, str, str]]:
    out = []
    for a in parser._actions:
        if isinstance(a, (argparse._HelpAction, argparse._SubParsersAction)):
            continue
        out.append((", ".join(a.option_strings), a.dest, (a.help or "").replace("%%", "%")))
    return out


def program_name() -> str:
    """``tidal-dl`` quando instalado; ``python3 -m tidal_dl`` quando rodado da pasta."""
    argv0 = os.path.basename(sys.argv[0] or "")
    return "python3 -m tidal_dl" if argv0 in ("__main__.py", "-m", "", "-c") else "tidal-dl"


def session_lines(paths: dict, settings) -> list[tuple[str, str, bool]]:
    """``(rótulo, valor, ok)`` da sessão -- só arquivos locais."""
    from tidal_dl.api.auth import CredentialStore

    rows: list[tuple[str, str, bool]] = []
    creds = CredentialStore(paths["credentials_file"], use_keyring=not settings.disable_keyring).load()
    if creds is None:
        rows.append(("Login", "não logado", False))
    else:
        left = creds.token_expiry - time.time()
        if left > 0:
            tok = f"token válido por {int(left // 3600)}h"
        elif creds.refresh_token:
            tok = "renova sozinho"
        else:
            tok = "token expirado"
        method = "PKCE" if creds.auth_method == "pkce" else "dispositivo (só AAC)"
        rows.append(("Login", f"{method} · país {creds.country_code} · {tok}", creds.auth_method == "pkce"))
    rows.append(("Qualidade", f"{settings.quality} = {QUALITY_LABELS.get(settings.quality, '?')}", True))
    rows.append(("Pasta", settings.directory, True))
    total = dbm.get_stats(paths["tidal_db"])["total"]
    rows.append(("Baixados", f"{total} registro(s)" if total else "nada ainda", True))
    return rows


def comandos_info(parser: argparse.ArgumentParser) -> list[ComandoInfo]:
    """Comandos do parser real como dados da home/help do núcleo."""
    infos = []
    for name, aliases, help_text in extract_subcommands(parser):
        uso, exemplo = COMMAND_USAGE.get(name, (name, ""))
        infos.append(
            ComandoInfo(
                nome=name,
                descricao=COMMAND_DESCRIPTIONS_PT.get(name, help_text),
                aliases=aliases or "",
                uso=uso,
                exemplo=exemplo,
            )
        )
    return infos


def flags_info(parser: argparse.ArgumentParser) -> list[tuple[str, str]]:
    return [
        (flag_str, FLAG_DESCRIPTIONS_PT.get(dest, help_text))
        for flag_str, dest, help_text in extract_global_flags(parser)
    ]


def _start_update_probe(timeout: float = 1.2):
    """Consulta o PyPI em segundo plano; devolve ``esperar()`` (versão ou None).

    Sem terminal (pipe/script) ou com a checagem desligada, não consulta:
    a home sai igual, sem rede. ``TIDAL_DL_UPDATE_CHECK=1`` força.
    """
    from tidal_dl.auxiliares import atualizacao

    forcado = os.environ.get("TIDAL_DL_UPDATE_CHECK", "").strip() == "1"
    if atualizacao.desativada() or not (forcado or sys.stdout.isatty()):
        return lambda: None
    achado: list = []

    def _consultar() -> None:
        try:
            achado.append(atualizacao.nova_versao_disponivel(timeout=timeout))
        except Exception:
            pass  # sem rede/timeout: a home sai sem aviso, como antes

    from tidal_dl.auxiliares.executores import iniciar_isolada

    worker = iniciar_isolada(_consultar)

    def _esperar():
        worker.join(timeout + 0.3)
        return achado[0] if achado else None

    return _esperar


def print_welcome(parser: argparse.ArgumentParser, paths: dict, settings, nova_versao=None) -> None:
    """Home nos painéis do núcleo + Sessão + aviso de update.

    ``nova_versao`` injetável p/ teste (texto da versão nova, ou ``""``
    para nenhum aviso); sem ela, vale a checagem em segundo plano.
    """
    esperar_update = (lambda: nova_versao) if nova_versao is not None else _start_update_probe()
    prog = program_name()
    sessao = session_lines(paths, settings)
    logged = not any(label == "Login" and (not ok or "não logado" in value) for label, value, ok in sessao)
    if logged:
        inicio_rapido = [
            ("1", f'{prog} dl "<URL>"', "baixa um álbum, faixa, playlist, mix, artista ou vídeo"),
            ("2", f"{prog} search", "ou procure pelo menu, sem copiar URL"),
            ("3", f"{prog} doctor", "se algo der errado"),
        ]
    else:
        # Mesmo início rápido do qobuz: configurar, baixar, procurar.
        inicio_rapido = [
            ("1", f"{prog} -r", "configura conta, pasta e qualidade (só na primeira vez)"),
            ("2", f'{prog} dl "<URL>"', "baixa um álbum, faixa, playlist, mix, artista ou vídeo"),
            ("3", f"{prog} search", "ou procure pelo menu, sem copiar URL"),
        ]
    dicas = [
        (f"{prog} <comando> -h", "ajuda completa de um comando e de todas as suas opções"),
        (f"{prog} doctor", "se algo der errado, diagnostica config, banco e ambiente"),
    ]
    total = ui.raw_width(fallback=(100, 24))
    texto = render_home(
        prog,
        comandos_info(parser),
        versao="",
        logo=_logo_com_versao(min(total, 110)),
        flags=flags_info(parser),
        inicio_rapido=inicio_rapido,
        dicas=dicas,
        terminal=ui.padrao,
    )
    ui.emit_always("\n" + texto)
    nova = esperar_update()
    if nova:
        from ultra_core.ui import render_aviso_update

        from tidal_dl.auxiliares.atualizacao import COMANDO_ATUALIZAR

        ui.emit_always("")
        ui.emit_always(
            render_aviso_update(
                __version__,
                nova,
                comando=COMANDO_ATUALIZAR,
                terminal=ui.padrao,
            )
        )
    # Sessão: painel do tidal no mesmo desenho da home (neutro: bordas e
    # título na cor padrão, como os demais painéis; mesma largura/margem;
    # só o rótulo antes do ":" leva accent).
    caixa = min(max(total, 24), 110)
    margem = " " * ((total - caixa) // 2) if total > caixa else ""
    # Rótulo antes do ":" em accent, valor na cor padrão (regra da home).
    accent, reset = ui.padrao.accent.escape, ui.c(ui.RESET)
    linhas = [
        f"{accent}{label}:{reset} {value}" if accent else f"{label}: {value}" for label, value, _ok in sessao
    ]
    painel = ui.padrao.caixa("Sessão", linhas, largura_exata=caixa, neutro=True)
    ui.emit_always("")
    ui.emit_always("\n".join(margem + linha for linha in painel))
