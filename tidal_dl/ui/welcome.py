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
    "login": (
        "Entra na sua conta Tidal: deslogado, menu navegador com servidor local "
        "(Lossless/Hi-Res) ou QR/dispositivo (AAC), em qualquer perfil. "
        "--navegador e --qr/--device vão direto."
    ),
    "logout": "Apaga o login salvo neste aparelho (keyring e credentials.json), sem apagar preferências.",
    "user": "Mostra a conta e a assinatura (país, plano, qualidade máxima; --json traz o bruto). Também responde por auth, account, profile, me e info.",
    "dl": "Baixa por URL de álbum, faixa, playlist, mix, artista ou vídeo do Tidal, ou um arquivo de texto com uma lista dessas URLs.",
    "search": "Busca um termo no catálogo e deixa escolher os resultados (sem termo, abre o modo interativo).",
    "interactive": "Abre o menu completo de busca e favoritos (atalhos: i, fun).",
    "lucky": "Baixa os N primeiros resultados de uma busca, sem passar URL.",
    "sync-favorites": "Sincroniza seus álbuns favoritos com o catálogo local (novos/removidos) e baixa o que falta.",
    "retry": "baixa de novo só o que faltou/falhou na fila (retry N, --simular; sem falho, repete as pendências dos álbuns já baixados).",
    "sync-playlist": "Sincroniza uma pasta local com uma playlist do Tidal (baixa o que falta, remove o que saiu).",
    "import-playlist": "Importa uma playlist por link público (ListenBrainz, Deezer, Tidal) ou por arquivo exportado (TXT, CSV, JSON) e baixa as faixas.",
    "export-playlist": "Exporta uma playlist TIDAL para um manifesto Ultra que o qobuz-dl-ultra também importa.",
    "scan": "Casa sua pasta de música com o catálogo (tag de ID, UPC, nome, fuzzy) e grava sentinelas.",
    "library": "Status e manutenção do catálogo local; review audita tags, capas, letras, temporários e pastas vazias sem API nem alterações. --duplicates e --catalog ativam análises locais opcionais.",
    "doctor": "Diagnostica ambiente, config, bancos, sentinelas e a lixeira do iOS (--fix corrige o seguro e força a lixeira; --completo traz dispositivo, pastas nativas e terminal).",
    "inspect": "Mostra tudo de uma faixa local: dados técnicos, tags por assunto, capas, letras, diagnóstico e autenticidade (ou resume uma pasta).",
    "tags": "Varre uma pasta já baixada e corrige as tags agrupando a exibição por álbum (painel ÁLBUM uma vez por álbum), pondo o gênero da cadeia faixa Tidal → álbum Tidal → Apple Music validada conforme o --multi-tags; --tags-only mantém a capa intacta, --covers-only só troca capas sem tocar no gênero. Use --dry-run, --undo, --resume/--incremental e --report conforme necessário.",
    "lyrics": "Varre uma pasta já baixada e injeta letras/traduções que estejam faltando.",
    "duplicates": "Acha faixas repetidas e diz qual cópia fica; --mover leva as sobras para _duplicatas (sem apagar) e --desfazer devolve; --historico lista as faixas baixadas mais de uma vez; --por-isrc também junta a mesma gravação em lançamentos diferentes; --versoes só informa a mesma música em versões diferentes.",
    "cleanup": "Limpa temporários de download abandonados e pastas vazias e reporta a lixeira do iOS. Simula por padrão; --apagar remove de verdade (e força a lixeira).",
    "organize": "Reaplica folder_format/track_format aos arquivos existentes, sem rede; use --dry-run para revisar e --undo para restaurar a organização anterior.",
    "stats": "Mostra estatísticas detalhadas sobre sua biblioteca e downloads efetuados.",
    "config": "Mostra e altera o config.ini sem abrir um editor: show, path, get CHAVE, set CHAVE VALOR (preserva comentários), reset (recria com todas as opções), completar (acrescenta as opções que faltam), perfis e backup/exportar sem segredos. Credenciais ficam ocultas.",
    "fila": "Fila única compartilhada (udl, Qobuz e Tidal): adicionar, listar, nome, repetir, retry, limpar, remover e baixar (o mesmo que dl @fila).",
    "adicionar": "atalho p/ fila adicionar: coloca links do Tidal/Qobuz na fila única e confirma com o nome (Artista — Título), sem login; --simular não grava.",
    "completion": "Gera o script de autocompletar do shell (bash/zsh/fish/powershell).",
    "hooks": "Exemplos de hooks por shell (PowerShell, CMD, bash/zsh, Termux), com os dados em TIDAL_DL_*.",
    "update": "Confere o PyPI e atualiza o programa pelo jeito certo (pip, pipx, Docker, a-Shell). --check só confere.",
    "artists": "Lista artistas seguidos em ordem alfabética ou sorteia um para você conferir no Tidal e marcar como revisado.",
    "sync-db": "Restaura no banco de downloads os IDs das faixas que já estão numa pasta (o mesmo que --sync-db).",
    "watch": "Observa a pasta e injeta letras em arquivos novos (o mesmo que --watch).",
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
    "lyrics": ("lyrics [opções] [DIR]", "lyrics --dry-run"),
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
}

FLAG_DESCRIPTIONS_PT = {
    "quiet": "mostra só avisos e erros",
    "verbose": "mensagens de depuração",
    "no_color": "desliga as cores",
    "version": "mostra a versão e sai",
    "reset": "cria/reseta o config.ini (assistente)",
    "purge": "apaga o banco de downloads-já-feitos",
    "show_config": "mostra a configuração atual",
    "sync_db": "escaneia uma pasta local pra recuperar IDs do Tidal perdidos no banco",
    "find_duplicates": "acha faixas duplicadas por fingerprint de áudio (Chromaprint), não só tag",
    "watch": "observa uma pasta e roda retro-tagging sozinho quando chegam arquivos novos",
    "ui": "densidade visual: auto|compact|comfortable",
    "interactive_layout": "layout do seletor: auto|cartao|compacto|tabela",
    "log_level": "nível de log (DEBUG|INFO|WARNING|ERROR|CRITICAL)",
    "proxy": "proxy HTTP(S) p/ as requisições",
    "perfil": "outra conta: config/token/bancos em perfis/NOME (a fila é única; o perfil vai no item)",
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
