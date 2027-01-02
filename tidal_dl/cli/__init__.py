"""Ponto de entrada do tidal-dl-ultra (``tidal-dl``).

Comandos que NÃO precisam de login (doctor, scan, library, stats, lyrics,
inspect, tags, duplicates, cleanup, organize, config, fila sem baixar,
logout) rodam mesmo com token expirado ou config quebrado -- justamente
quando são necessários. ``tags``/``lyrics`` usam a API quando há login
(retaguear/letra do Tidal) e degradam sem ele (normalização local/cascata
sem o Tidal). ``artists``/``sync-db``/``watch`` também entram por aqui e só
pedem a API (login) sob demanda. Os demais criam ``TidalDL`` e renovam o
token sozinhos. ``--perfil NOME`` troca a pasta de
config/credenciais/bancos inteira (ver perfil.py; a fila é única e
compartilhada, o perfil vai gravado no item); é lido antes do argparse,
em ``tidal_dl/__init__.py``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from typing import Any, Optional

from tidal_dl import ui
from tidal_dl.api.auth import METHOD_DEVICE, METHOD_PKCE, CredentialStore
from tidal_dl.auxiliares import assistente, executores
from tidal_dl.auxiliares.utils import (
    clean_leftovers,
    deduplicar_pastas,
    get_config_paths,
    parse_url,
)
from tidal_dl.biblioteca import db as dbm
from tidal_dl.configuracao import perfil
from tidal_dl.configuracao.constants import DEFAULT_FOLDER, DEFAULT_TRACK, QUALITY_LABELS, TMP_PREFIX
from tidal_dl.configuracao.settings import TidalDLSettings, nomes_com_virgula
from tidal_dl.nucleo.core import TidalDL, read_url_file
from tidal_dl.nucleo.exceptions import (
    AuthenticationError,
    ConfigError,
    TidalDLException,
)
from tidal_dl.rede.net import (
    NetworkError,
    aplicar_proxy_ambiente,
    create_client,
    proxy_efetivo,
    validar_proxy,
)

from .commands import build_parser

OFFLINE = {
    "doctor": "doctor",
    "check": "doctor",
    "scan": "scan",
    "library-scan": "scan",
    "library": "library",
    "lib": "library",
    "stats": "stats",
    "lyrics": "lyrics",
    "inspect": "inspect",
    "tags": "tags",
    "config": "config",
    "cfg": "config",
    "duplicates": "duplicates",
    "dups": "duplicates",
    "cleanup": "cleanup",
    "clean": "cleanup",
    "organize": "organize",
    "rename": "organize",
    "logout": "logout",
    "completion": "completion",
    "hooks": "hooks",
    "update": "update",
    "upgrade": "update",
    # Bônus artists/sync-db/watch: rodam sem login quando nada precisa da
    # API (a API é pedida sob demanda); ver artist_review/sync_db/watcher.
    "artists": "artists",
    "artist-review": "artists",
    "sync-db": "sync-db",
    "watch": "watch",
    # Flag legada da raiz (sem subcomando, igual ao qobuz): só lista os
    # grupos por fingerprint; ver duplicates_cmd.cmd_find_duplicates.
    "find-duplicates": "find-duplicates",
}
SYNC = {"sync-favorites", "sf"}
DOWNLOAD_CMDS = {
    "dl",
    "search",
    "interactive",
    "i",
    "fun",
    "lucky",
    "retry",
    "fila",
    "sync-playlist",
    "sp",
    "import-playlist",
    "ip",
    "export-playlist",
} | SYNC


def _persistir_offline(command: str, args) -> bool:
    """A leitura offline pode regravar o config (autocorreção iOS)?

    Só fluxos que gravam de verdade: simulação (``--dry-run``),
    diagnóstico sem ``--fix``, ``cleanup`` sem ``--apagar`` e comandos
    de leitura (stats/scan/library/inspect/duplicates/completion/
    update/logout/config show|get|path|perfis) não alteram o
    config.ini -- a correção vale só em memória neles.
    """
    if getattr(args, "dry_run", False):
        return False
    if command in ("doctor", "check"):
        return bool(getattr(args, "fix", False))
    if command in ("cleanup", "clean"):
        return bool(getattr(args, "apagar", False))
    if command in (
        "stats",
        "scan",
        "library-scan",
        "library",
        "lib",
        "inspect",
        "duplicates",
        "dups",
        "completion",
        "hooks",
        "update",
        "upgrade",
        "logout",
    ):
        return False
    if command in ("config", "cfg") and getattr(args, "acao", None) in (
        None,
        "show",
        "get",
        "path",
        "perfis",
        "backup",
        "exportar",
    ):
        return False
    return True


def _superficie_silenciosa(args, settings=None) -> bool:
    """Superfície sem linha solta: --quiet/--json/--atalho/progress_json."""
    return bool(
        getattr(args, "quiet", False)
        or getattr(args, "json", False)
        or getattr(args, "atalho", False)
        or getattr(args, "atalho_json", False)
        or getattr(args, "progress_json", False)
        or getattr(settings, "progress_json", False)
        or ui.is_quiet()
        or ui.atalho_ativo()
    )


async def _gatilho_lixeira(args, settings, *, forcar: bool = False):
    """Limpeza automática da lixeira do iOS no início do comando.

    Vale p/ dl direto/fila/retry/delegado e doctor (``--fix`` força o
    throttle). ``--dry-run`` nunca apaga; superfície silenciosa
    (--quiet/--json/--atalho/progress_json) limpa sem linha solta.
    Fora do iOS é no-op. Nunca derruba o comando principal.
    """
    from tidal_dl.auxiliares import lixeira

    return await lixeira.executar_async(
        settings,
        forcar=forcar,
        dry_run=bool(getattr(args, "dry_run", False) or getattr(settings, "dry_run", False)),
        mostrar_linha=not _superficie_silenciosa(args, settings),
    )


def _load_settings(paths: dict, args) -> TidalDLSettings:
    # --dry-run simula sem gravar nada: nem a autocorreção de
    # container iOS antigo regrava o config (vale só em memória).
    settings = TidalDLSettings.from_config(
        paths["config_file"], persistir=not getattr(args, "dry_run", False)
    )
    return settings.apply_args(args)


# ---------------------------------------------------------------------------
# login / user / logout
# ---------------------------------------------------------------------------


async def cmd_login(args, settings: TidalDLSettings, paths: dict, http=None) -> int:
    """Login em qualquer perfil: menu servidor × QR, ou flag direta.

    Deslogado e interativo sem flag, mostra o mesmo menu do assistente.
    ``--navegador`` vai direto ao servidor local; ``--device``/``--qr`` ao
    QR/dispositivo -- inclusive em perfil novo, sem o assistente
    interceptar. Falha ou cancelamento de um método volta ao menu (só
    interativo); já logado sem flag pergunta manter/trocar, e flag
    explícita avisa que substitui a sessão deste perfil se concluir.
    """
    explicito = None
    if getattr(args, "navegador", False):
        explicito = METHOD_PKCE
    elif getattr(args, "device", False) or getattr(args, "qr", False):
        explicito = METHOD_DEVICE
    interativo = assistente.interativo()
    existente = assistente.login_existente(settings, paths)
    conta = "deslogado"
    # Sem TTY não há menu: mantém o comportamento scriptável de sempre
    # (navegador/PKCE pedindo a URL de retorno, sem abrir nada sozinho).
    metodo = explicito or (None if interativo else METHOD_PKCE)
    try:
        if existente is not None and explicito is None and interativo and not getattr(args, "force", False):
            if assistente.confirmar_manter_login(existente):
                assistente.registrar_login_existente(settings, paths, existente)
                return 0
            ui.emit_always("")
            conta = "trocar o login atual"
        elif existente is not None:
            assistente.cabecalho_login(f"usuário {existente.user_id} · país {existente.country_code}")
            ui.warn("Este login substitui a sessão deste perfil se for concluído.")
            ui.emit_always("")
            conta = "trocar o login atual"
        elif explicito is not None or not interativo:
            assistente.cabecalho_login(conta)
        while True:
            if metodo is None:
                metodo = assistente.menu_login(conta=conta)
            try:
                creds, where = await assistente.fazer_login(settings, paths, metodo, http=http)
            except assistente.VoltarMenuLogin:
                if not interativo:
                    ui.emit_always("")
                    ui.warn("Login cancelado.")
                    return 130
                ui.emit_always("")
                ui.warn("Login cancelado. Escolha outro método.")
                ui.emit_always("")
                metodo = None
                continue
            except (AuthenticationError, ValueError) as exc:
                if not interativo:
                    ui.error(f"Login falhou: {exc}")
                    return 1
                ui.emit_always("")
                ui.error(f"Login falhou: {exc}")
                ui.emit_always("")
                metodo = None
                continue
            assistente.mostrar_login_feito(creds, where)
            try:
                if assistente.marcar_apos_login_explicito(settings, paths):
                    ui.emit_always("")
                    ui.emit_always("Perfil incompleto: próximo comando segue da etapa 3, sem login.")
            except OSError as exc:
                ui.warn(f"Login salvo, mas não consegui marcar a configuração pendente: {exc}")
            return 0
    except assistente._Interrompido:
        ui.emit_always("")
        ui.warn("Login cancelado.")
        return 130


async def cmd_user(tidal: TidalDL, como_json: bool = False) -> int:
    api = tidal.api
    if api is None:
        ui.error("Você não está logado. Rode: tidal-dl login")
        return 1
    creds = api.creds
    info: dict = {}
    sub: dict = {}
    erro = ""
    try:
        info = await api.user_info()
        sub = await api.subscription()
    except TidalDLException as exc:
        erro = str(exc)
    if como_json:
        # Conta/assinatura como a API devolve (o --json do auth do qobuz
        # traz o bruto do endpoint); credencial/token nunca entram.
        dados = {
            "id": creds.user_id,
            "pais": creds.country_code,
            "login": creds.auth_method,
            "conta": info,
            "assinatura": sub,
        }
        if erro:
            dados["erro"] = erro
        ui.emit_json(dados)
        # Falha ao ler conta/assinatura não é sucesso, nem em JSON:
        # script que confere o código de saída precisa enxergar o erro.
        return 1 if erro else 0
    ap = ui.apresentacao()
    pares_conta: list = [
        ("Usuário (ID)", creds.user_id),
        ("País", creds.country_code),
        ("Login", creds.auth_method + ("" if creds.auth_method == "pkce" else " (só AAC)")),
    ]
    if erro:
        ap.emitir(
            ap.painel("CONTA", pares=pares_conta),
            ap.conclusao(f"Não foi possível ler o plano: {erro}", status="atencao"),
        )
        return 1
    if info.get("username") or info.get("email"):
        pares_conta.append(("Conta", info.get("username") or info.get("email")))
    plano = sub.get("subscription") or {}
    pares_conta += [
        ("Plano", plano.get("type", "?")),
        ("Status", sub.get("status", "?")),
        ("Qualidade máxima", sub.get("highestSoundQuality", "?")),
    ]
    ap.emitir(ap.painel("CONTA", pares=pares_conta))
    return 0


def cmd_logout(paths: dict, settings: TidalDLSettings) -> int:
    store = CredentialStore(paths["credentials_file"], use_keyring=not settings.disable_keyring)
    apagou, falhas = store.delete_detalhado()
    if falhas:
        # Não mentir: token que ficou no keyring volta no próximo load().
        for falha in falhas:
            ui.error(f"Logout incompleto: {falha}.")
        ui.warn("Login pode seguir ativo: destrave o keyring, repita `tidal-dl logout`.")
        return 1
    if apagou:
        ui.ok("Token apagado.")
    else:
        ui.info("Não havia token salvo.")
    return 0


# ---------------------------------------------------------------------------
# stats / config
# ---------------------------------------------------------------------------


def cmd_stats(paths: dict, artistas: bool = False, como_json: bool = False) -> int:
    st = dbm.get_stats(paths["tidal_db"])
    if como_json:
        # Mesmas chaves do get_stats do núcleo (as do stats --json do
        # qobuz); artist_list só entra com --artistas, como lá.
        dados = dict(st or {})
        if not artistas:
            dados.pop("artist_list", None)
        ui.emit_json(dados)
        return 0
    ap = ui.apresentacao()
    if not st["total"]:
        ap.emitir(ap.conclusao("Nenhum download registrado ainda.", status="atencao"))
        return 0
    total = st["total"]

    def pct(n: int) -> str:
        return f"{n} ({round(100 * n / total)}%)" if total else str(n)

    blocos: list = [
        ap.painel(
            "BIBLIOTECA",
            pares=[
                ("Downloads", total),
                ("Álbuns", st.get("albums", 0)),
                ("Avulsas", st.get("tracks", 0)),
                ("Artistas", st.get("unique_artists", 0)),
                ("Álbuns únicos", st.get("unique_albums", 0)),
            ],
        )
    ]
    qualidade: list = []
    if st.get("hires") is not None:
        qualidade.append(("Hi-Res ≥24bit", pct(st["hires"])))
    if st.get("quality_met") is not None:
        qualidade.append(("Meta atingida", pct(st["quality_met"])))
    if st.get("quality_not_met"):
        qualidade.append(("Reduzida", st["quality_not_met"]))
    if st.get("bit_depths"):
        qualidade.append(
            (
                "Bit depths",
                " / ".join(f"{bd}bit→{n}" for bd, n in st["bit_depths"].items()),
            )
        )
    if st.get("sample_rates"):

        def _khz(valor: object) -> str:
            try:
                numero = float(str(valor))
            except ValueError:
                return str(valor)
            return f"{numero / 1000:.1f}kHz" if numero >= 1000 else f"{numero:g}kHz"

        qualidade.append(
            (
                "Sample rates",
                " / ".join(f"{_khz(sr)}→{n}" for sr, n in st["sample_rates"].items()),
            )
        )
    if qualidade:
        blocos.append(ap.painel("QUALIDADE DE ÁUDIO", pares=qualidade))
    if st.get("formats"):
        blocos.append(ap.painel("FORMATOS", pares=[(str(fmt), pct(n)) for fmt, n in st["formats"].items()]))
    if st.get("oldest") or st.get("newest"):

        def _data(valor: object) -> str:
            texto = str(valor or "")[:10]
            partes = texto.split("-")
            if len(partes) == 3 and all(p.isdigit() for p in partes):
                return f"{partes[2]}/{partes[1]}/{partes[0]}"
            return texto or "-"

        blocos.append(
            ap.painel(
                "PERÍODO",
                pares=[
                    ("Mais antigo", _data(st.get("oldest"))),
                    ("Mais recente", _data(st.get("newest"))),
                ],
            )
        )
    if st.get("top_artists"):
        peak = max(n for _nome, n in st["top_artists"]) or 1
        blocos.append(
            ap.painel(
                "TOP ARTISTAS",
                linhas=[
                    f"{rank:>2}. {nome} {ui.bar_gauge(n, peak, 17)} {n}"
                    for rank, (nome, n) in enumerate(st["top_artists"], 1)
                ],
            )
        )
    if artistas and st.get("artist_list"):
        blocos.append(
            ap.painel(
                f"TODOS OS ARTISTAS ({st['unique_artists']})",
                linhas=[f"· {nome}" for nome in st["artist_list"]],
            )
        )
    elif st.get("artist_list"):
        blocos.append(
            ap.comando_sugerido(
                "tidal-dl stats --artistas",
                rotulo="Dica",
                sufixo="para ver a lista completa",
            )
        )
    ap.emitir(*blocos)
    return 0


# O seletor de accent mora no assistente (etapa 1); o nome histórico
# continua importável daqui.
_pick_accent_color = assistente.escolher_cor


# Chaves de hook não-secretas (hooks.py): aparecem no `config show` com o
# valor do config.ini (ou o padrão). Os segredos (webhook_url,
# webhook_secret, ntfy, ntfy_token, plex_token, jellyfin_api_key) ficam
# fora da tabela e não aparecem aqui.
_HOOKS_VISIVEIS = {
    "events_file": "",
    "on_complete": "",
    "on_error": "",
    "on_finish": "",
    "hook_timeout": "60",
    "hook_http_timeout": "10",
    "webhook_events": "",
    "ntfy_events": "",
    "rescan": "",
    "subsonic_url": "",
    "subsonic_user": "",
    "plex_url": "",
    "plex_section": "",
    "jellyfin_url": "",
}


def _opcoes_visiveis(st: TidalDLSettings) -> dict[str, str]:
    """``vars(st)`` como texto, com a credencial do proxy redigida.

    Uma fonte só para o painel e para o ``config show --json``: o JSON
    despejava ``vars(st)`` cru e vazava a senha do proxy do config.ini
    (e a do ``--proxy`` em ``proxy_cli``), enquanto o painel redigia --
    igual ao qobuz-dl-ultra, que redige nos dois formatos.
    """
    opcoes: dict[str, str] = {}
    for key, val in vars(st).items():
        # true/false minúsculos, como o config show do qobuz (e o INI).
        texto = "true" if val is True else "false" if val is False else "" if val is None else str(val)
        if key in ("proxy", "proxy_cli") and "@" in texto:
            texto = texto.split("@", 1)[0].rsplit(":", 1)[0] + ":<redacted>@…"
        opcoes[key] = texto
    return opcoes


def _config_show(cfg_file: str, st: TidalDLSettings) -> int:
    """``config show``: CONFIGURAÇÃO + [tidal], como o qobuz (proxy redigido)."""
    from tidal_dl.configuracao.settings import SECTION

    pasta = os.path.dirname(cfg_file)
    ap = ui.apresentacao()
    opcoes = [
        (key.upper(), texto if texto != "" else "(vazio)")
        for key, texto in _opcoes_visiveis(st).items()
        if key != "proxy_cli"  # flag da sessão; o proxy do INI já aparece
    ]
    valores_hooks = dict(_HOOKS_VISIVEIS)
    try:
        import configparser

        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(cfg_file, encoding="utf-8")
        secao = SECTION if cfg.has_section(SECTION) else "DEFAULT"
        for chave in valores_hooks:
            valores_hooks[chave] = cfg.get(secao, chave, fallback=valores_hooks[chave], raw=True)
    except Exception:
        pass  # config quebrado: mostra os padrões, como o resto do show
    opcoes += [(chave.upper(), valor if valor != "" else "(vazio)") for chave, valor in valores_hooks.items()]
    ap.emitir(
        ap.painel(
            "CONFIGURAÇÃO",
            pares=[
                ("Perfil", perfil.nome_ativo() or "padrão"),
                ("Arquivo", cfg_file),
                ("Banco de downloads", os.path.join(pasta, "tidal_dl.db")),
                ("Catálogo", os.path.join(pasta, "library.db")),
            ],
        ),
        ap.painel(f"[{SECTION}]", pares=opcoes),
    )
    return 0


def _listar_perfis(cfg_file: str, como_json: bool) -> int:
    """`config perfis`: o perfil em uso e os que já têm pasta (como no qobuz)."""
    ativo = perfil.nome_ativo()
    existentes = perfil.listar_de(cfg_file)
    if como_json:
        ui.emit_json(
            {
                "ativo": ativo or "padrao",
                "perfis": ["padrao", *existentes],
                "pasta_dos_perfis": os.path.join(perfil.raiz_do_programa(cfg_file), perfil.PASTA),
            }
        )
        return 0
    # Igual ao qobuz: um Painel só, comando sugerido dentro da caixa.
    painel = ui.painel("PERFIS")
    painel.kv("Em uso", ativo or "padrão")
    painel.rule()
    painel.text(f"{'*' if ativo is None else ' '} padrão")
    for nome in existentes:
        painel.text(f"{'*' if nome == ativo else ' '} {nome}")
    painel.rule()
    painel.detail(
        ui.colorir_rotulo("Use outro perfil com:", ui.padrao)
        + " "
        + ui.colorir_rotulo("tidal-dl --perfil NOME <comando>", ui.padrao)
    )
    painel.detail("Um perfil novo nasce na primeira vez que você o usa.")
    painel.emit()
    return 0


_PREFERENCIAS: tuple[dict[str, Any], ...] = (
    {
        "grupo": "Downloads",
        "rotulo": "Qualidade padrão",
        "chave": "quality",
        "opcoes": tuple((str(valor), QUALITY_LABELS[valor]) for valor in range(5)),
    },
    {
        "grupo": "Downloads",
        "rotulo": "Permitir qualidade inferior quando necessário",
        "chave": "allow_quality_fallback",
        "opcoes": (("true", "Sim"), ("false", "Não")),
    },
    {
        "grupo": "Downloads",
        "rotulo": "Downloads simultâneos",
        "chave": "max_workers",
        "opcoes": tuple(
            (str(valor), f"{valor} por vez" if valor == 1 else f"{valor} em paralelo") for valor in (1, 2, 3)
        ),
    },
    {
        "grupo": "Biblioteca e nomes",
        "rotulo": "Estrutura de pastas",
        "chave": "folder_format",
        "opcoes": (
            (DEFAULT_FOLDER, "Padrão"),
            ("{album_artist}/{year} - {album_title}", "Artista / ano - álbum"),
            ("{album_artist}/{album_title}", "Artista / álbum"),
            (".", "Tudo na pasta principal"),
        ),
    },
    {
        "grupo": "Biblioteca e nomes",
        "rotulo": "Nome dos arquivos de faixa",
        "chave": "track_format",
        "opcoes": (
            (DEFAULT_TRACK, "Padrão: número - título"),
            ("{track_number} - {track_title_base}", "Número - título"),
            ("{track_title_base}", "Somente título"),
        ),
    },
    {
        "grupo": "Biblioteca e nomes",
        "rotulo": "Separar discos em subpastas",
        "chave": "multiple_disc_one_dir",
        "opcoes": (("false", "Sim, uma pasta por disco"), ("true", "Não, juntar discos")),
    },
    {
        "grupo": "Playlists",
        "rotulo": "Manter a estrutura do álbum nas faixas de playlist",
        "chave": "playlist_as_albums",
        "opcoes": (("true", "Sim"), ("false", "Não")),
    },
    {
        "grupo": "Playlists",
        "rotulo": "Criar arquivo M3U para playlists",
        "chave": "no_m3u",
        "opcoes": (("false", "Sim"), ("true", "Não")),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Baixar letras",
        "chave": "lyrics",
        "opcoes": (("true", "Sim"), ("false", "Não")),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Só letra sincronizada (descarta a plana)",
        "chave": "only_synced_lyrics",
        "opcoes": (("true", "Sim, sempre"),),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Formato da letra",
        "chave": "lyrics_format",
        "opcoes": (("lrc", "LRC"), ("ttml", "TTML"), ("ambos", "LRC + TTML")),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Onde gravar a letra",
        "chave": "lyrics_location",
        "opcoes": (
            ("embutida", "Embutida"),
            ("arquivo", "Arquivo .lrc/.ttml"),
            ("ambos", "Embutida + arquivo"),
        ),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Incluir sincronização palavra por palavra",
        "chave": "lyrics_word_sync",
        "opcoes": (("true", "Sim"), ("false", "Não")),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Tradução juntas ou separadas",
        "chave": "lyrics_translation_layout",
        "opcoes": (
            ("juntas", "Juntas na principal (padrão)"),
            ("separadas", "Separadas (player não lê o campo)"),
        ),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Tradução automática (Google Tradutor web não oficial; "
        "linhas da letra enviadas ao Google, só sem tradução humana)",
        "chave": "lyrics_auto_translation",
        "opcoes": (("false", "Não"), ("true", "Sim")),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Embutir capa no arquivo de áudio",
        "chave": "embed_art",
        "opcoes": (("true", "Sim"), ("false", "Não")),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Salvar capa como arquivo separado",
        "chave": "save_cover_file",
        "opcoes": (("true", "Sim"), ("false", "Não")),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Capa animada (canvas.mp4 uma vez por álbum)",
        "chave": "animated_cover",
        "opcoes": (("false", "Não"), ("true", "Sim")),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Gravar tag de gênero",
        "chave": "no_genre_tag",
        "opcoes": (("false", "Sim"), ("true", "Não")),
    },
    {
        "grupo": "Tags, letras e capas",
        "rotulo": "Gravar tags ReplayGain",
        "chave": "no_replaygain_tag",
        "opcoes": (("false", "Sim"), ("true", "Não")),
    },
    {
        "grupo": "Biblioteca e nomes",
        "rotulo": "Limpar a lixeira do iOS automaticamente (só no iOS/a-Shell)",
        "chave": "trash_auto_clean",
        "opcoes": (("true", "Sim (padrão)"), ("false", "Não")),
    },
    {
        "grupo": "Interface",
        "rotulo": "Layout das buscas interativas",
        "chave": "interactive_layout",
        "opcoes": (
            ("auto", "Automático"),
            ("cartao", "Cartões"),
            ("compacto", "Compacto"),
            ("tabela", "Tabela"),
        ),
    },
    {
        "grupo": "Interface",
        "rotulo": "Mostrar barra de progresso",
        "chave": "progress_bar",
        "opcoes": (("true", "Sim"), ("false", "Não")),
    },
)


def _rotulo_preferencia(item: dict[str, Any], valor: str) -> str:
    for opcao, rotulo in item["opcoes"]:
        if opcao == valor:
            return rotulo
    if item["chave"] in {"folder_format", "track_format"}:
        return "Formato personalizado"
    return valor or "(vazio)"


def _carregar_valores_preferencias(cfg_file: str) -> dict[str, str]:
    """Lê o config sem persistir migrações antes de abrir o menu."""
    settings = TidalDLSettings.from_config(cfg_file, persistir=False)
    return _opcoes_visiveis(settings)


def _menu_preferencias(valores: dict[str, str]) -> dict[str, str] | None:
    """Executa prompts no thread principal; None significa sem gravação."""
    pendentes: dict[str, str] = {}
    ui.emit_always("PREFERÊNCIAS DO TIDAL-DL-ULTRA")
    ui.emit_always("Escolha pelo número; grava só após confirmar.")
    ui.emit_always("Para formatos personalizados ou opções avançadas, use `config set`.")

    while True:
        ui.emit_always("")
        grupo_atual = None
        for numero, item in enumerate(_PREFERENCIAS, 1):
            if item["grupo"] != grupo_atual:
                grupo_atual = item["grupo"]
                ui.emit_always(f"{grupo_atual}:")
            valor = pendentes.get(item["chave"], valores.get(item["chave"], ""))
            ui.emit_always(f"  {numero:>2}. {item['rotulo']} [{_rotulo_preferencia(item, valor)}]")
        ui.emit_always("   0. Revisar e salvar")
        ui.emit_always("   q. Sair sem salvar")

        try:
            escolha = input("Opção: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            ui.emit_always("Preferências canceladas; nada foi alterado.")
            return None
        if escolha in {"q", "sair"}:
            ui.emit_always("Preferências canceladas; nada foi alterado.")
            return None
        if escolha == "0":
            break
        if not escolha.isdigit() or not 1 <= int(escolha) <= len(_PREFERENCIAS):
            ui.warn("Escolha um número da lista, 0 para salvar ou q para sair.")
            continue

        item = _PREFERENCIAS[int(escolha) - 1]
        valor_atual = pendentes.get(item["chave"], valores.get(item["chave"], ""))
        ui.emit_always("")
        ui.emit_always(f"{item['rotulo']}:")
        for indice, (valor, rotulo) in enumerate(item["opcoes"], 1):
            marcador = " (atual)" if valor == valor_atual else ""
            ui.emit_always(f"  {indice}. {rotulo}{marcador}")
        ui.emit_always("  0. Voltar")
        try:
            resposta = input("Escolha: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            ui.emit_always("Preferências canceladas; nada foi alterado.")
            return None
        if resposta in {"q", "sair"}:
            ui.emit_always("Preferências canceladas; nada foi alterado.")
            return None
        if resposta == "0" or not resposta:
            continue
        if not resposta.isdigit() or not 1 <= int(resposta) <= len(item["opcoes"]):
            ui.warn("Escolha uma opção da lista ou 0 para voltar.")
            continue
        valor, rotulo = item["opcoes"][int(resposta) - 1]
        pendentes[item["chave"]] = valor
        ui.emit_always(f"Selecionado: {rotulo}.")

    if not pendentes:
        ui.emit_always("Nenhuma preferência foi alterada.")
        return {}

    ui.emit_always("")
    ui.emit_always("Alterações selecionadas:")
    itens_pendentes = [item for item in _PREFERENCIAS if item["chave"] in pendentes]
    for item in itens_pendentes:
        ui.emit_always(f"  {item['rotulo']}: {_rotulo_preferencia(item, pendentes[item['chave']])}")
    try:
        confirmar = input("Gravar no config.ini? [s/N]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        confirmar = ""
    if confirmar not in {"s", "sim", "y", "yes"}:
        ui.emit_always("Preferências não gravadas.")
        return None

    return pendentes


def _gravar_preferencias(cfg_file: str, pendentes: dict[str, str]) -> str | None:
    """Valida e grava em lote; chamada apenas após confirmação explícita."""
    import configparser

    from ultra_core.configuracao import (
        ErroConfig,
        definir_no_texto,
        gravar_texto,
        validar_valor,
    )

    from tidal_dl.configuracao.settings import CHAVES_EXTRAS, SECTION

    try:
        if os.path.isfile(cfg_file):
            with open(cfg_file, encoding="utf-8") as arquivo:
                texto = arquivo.read()
        else:
            texto = f"[{SECTION}]\n"
        if not texto.strip():
            texto = f"[{SECTION}]\n"
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read_string(texto)
        secao = SECTION if cfg.has_section(SECTION) else "DEFAULT"
        for item in _PREFERENCIAS:
            chave = item["chave"]
            if chave not in pendentes:
                continue
            valor = pendentes[chave]
            validar_valor(chave, valor, extras=CHAVES_EXTRAS)
            texto, _ = definir_no_texto(texto, secao, chave, valor, criar=True)
            if chave == "lyrics_translation_layout":
                texto, _ = definir_no_texto(
                    texto,
                    secao,
                    "lyrics_separate_translation",
                    "true" if valor == "separadas" else "false",
                    criar=True,
                )
        gravar_texto(cfg_file, texto)
    except (ErroConfig, OSError, configparser.Error) as exc:
        return str(exc)
    return None


def _emitir_preferencias_salvas(cfg_file: str, pendentes: dict[str, str]) -> None:
    painel = ui.painel("PREFERÊNCIAS SALVAS")
    painel.kv("Arquivo", cfg_file)
    painel.kv("Opções alteradas", str(len(pendentes)))
    for item in _PREFERENCIAS:
        chave = item["chave"]
        if chave in pendentes:
            painel.kv(item["rotulo"], _rotulo_preferencia(item, pendentes[chave]))
    painel.emit()


def _preferencias(cfg_file: str, como_json: bool) -> int:
    """Caminho síncrono mantido para consumidores internos e testes."""
    if como_json:
        ui.error("A ação preferencias é interativa e não aceita --json.")
        return 1
    try:
        valores = _carregar_valores_preferencias(cfg_file)
    except ConfigError as exc:
        ui.error(f"Configuração inválida; nada foi alterado: {exc}")
        return 1
    pendentes = _menu_preferencias(valores)
    if not pendentes:
        return 0
    erro = _gravar_preferencias(cfg_file, pendentes)
    if erro:
        ui.error(f"Não alterei nada: {erro}")
        return 1
    _emitir_preferencias_salvas(cfg_file, pendentes)
    return 0


async def _preferencias_async(cfg_file: str, como_json: bool) -> int:
    """Mantém input no thread principal e faz leitura/gravação fora do loop."""
    if como_json:
        ui.error("A ação preferencias é interativa e não aceita --json.")
        return 1
    try:
        valores = await executores.rodar("scan", _carregar_valores_preferencias, cfg_file)
    except ConfigError as exc:
        ui.error(f"Configuração inválida; nada foi alterado: {exc}")
        return 1
    # async-audit: accept[async-bloqueio-indireto] — terminal input fica na thread principal para Ctrl+C.
    pendentes = _menu_preferencias(valores)
    if not pendentes:
        return 0
    erro = await executores.rodar_concluindo("escrita", _gravar_preferencias, cfg_file, pendentes)
    if erro:
        ui.error(f"Não alterei nada: {erro}")
        return 1
    _emitir_preferencias_salvas(cfg_file, pendentes)
    return 0


def _cmd_config_acao(args, paths: dict) -> int | None:
    """Ações não-interativas do ``config``; None = assistente (reset).

    Sem ação é ``show``, igual ao qobuz; o assistente só pelo caminho
    explícito (``config reset``, ``--reset`` ou ``-r``).
    """
    from ultra_core.configuracao import ErroConfig, completar, definir, obter

    from tidal_dl.configuracao.settings import CHAVES_EXTRAS, SECTION

    cfg_file = paths["config_file"]
    acao = getattr(args, "acao", None)
    if getattr(args, "show", False):
        acao = "show"
    if getattr(args, "reset", False):
        acao = "reset"
    if acao is None:
        acao = "show"
    if acao == "reset":
        return None
    if acao == "perfis":
        return _listar_perfis(cfg_file, bool(getattr(args, "json", False)))
    if acao == "preferencias":
        return _preferencias(cfg_file, bool(getattr(args, "json", False)))
    if acao == "path":
        ui.emit_always(cfg_file)
        return 0
    if acao in ("backup", "exportar"):
        # Backup/export sem segredos: preferência compartilhável, nunca
        # sessão. Backup nunca sobrescreve (nem o próprio config).
        from tidal_dl.compatibilidade.plataforma import backup_sem_segredos, texto_sem_segredos

        if not os.path.isfile(cfg_file):
            ui.error(f"config.ini não encontrado: {cfg_file} (rode `tidal-dl config reset`)")
            return 2
        if acao == "exportar":
            with open(cfg_file, encoding="utf-8") as arquivo:
                ui.emit_always(texto_sem_segredos(arquivo.read()), end="")
            return 0
        destino = getattr(args, "chave", None)  # `config backup [DESTINO]`
        try:
            gravado = backup_sem_segredos(cfg_file, os.path.expanduser(destino) if destino else None)
        except (OSError, ValueError) as exc:
            ui.error(str(exc))
            return 2
        if getattr(args, "json", False):
            ui.emit_json({"backup": gravado, "origem": cfg_file, "segredos": "redigidos"})
            return 0
        ui.painel("BACKUP DO CONFIG").kv("Arquivo", gravado).detail(
            "Segredos redigidos (<redacted>); o config ativo não foi alterado."
        ).emit()
        return 0
    if acao == "show":
        try:
            st = TidalDLSettings.from_config(cfg_file, persistir=False)
        except ConfigError as exc:
            ui.warn(f"{exc} -- mostrando os padrões.")
            st = TidalDLSettings()
        if getattr(args, "json", False):
            from tidal_dl.configuracao.settings import SECTION

            pasta = os.path.dirname(cfg_file)
            ui.emit_json(
                {
                    "perfil": perfil.nome_ativo() or "padrao",
                    "arquivo": cfg_file,
                    "estado": "ok",
                    "banco_de_downloads": os.path.join(pasta, "tidal_dl.db"),
                    "catalogo": os.path.join(pasta, "library.db"),
                    "opcoes": {SECTION: _opcoes_visiveis(st)},
                }
            )
            return 0
        return _config_show(cfg_file, st)
    if acao in ("set", "completar") and not os.path.exists(cfg_file):
        # Scriptável desde a primeira vez: cria o config.ini mínimo e a
        # ação do núcleo preenche o resto (sem assistente interativo).
        os.makedirs(os.path.dirname(cfg_file) or ".", exist_ok=True)
        with open(cfg_file, "w", encoding="utf-8") as arquivo:
            arquivo.write(f"[{SECTION}]\n")
        os.chmod(cfg_file, 0o600)
    chave = getattr(args, "chave", None)
    valor = getattr(args, "valor", None)
    try:
        if acao == "get":
            if not chave:
                ui.error("Uso: tidal-dl config get CHAVE")
                return 2
            ui.emit_always(obter(cfg_file, SECTION, chave, extras=CHAVES_EXTRAS))
            return 0
        if acao == "set":
            if not chave or valor is None:
                ui.error("Uso: tidal-dl config set CHAVE VALOR")
                return 2
            if chave.lower() == "quality" and not (valor.isdigit() and 0 <= int(valor) <= 4):
                ui.error("quality inválido: use 0, 1, 2, 3 ou 4")
                return 2
            if chave.lower() == "accent_color":
                # Nome de cor básico vale: grava o R;G;B canônico (o
                # núcleo só valida/grava esse formato). Inválido aqui é
                # erro claro sem gravar -- diferente do valor já no
                # config.ini, que nunca bloqueia comando nenhum.
                from tidal_dl.configuracao.accent import normalizar_accent

                aplicado, aviso = normalizar_accent(valor)
                if aviso:
                    ui.error(aviso)
                    return 2
                valor = aplicado
            if chave.lower() == "only_synced_lyrics":
                # Valida o booleano antes: inválido é erro, não vira true.
                from ultra_core.configuracao import validar_valor

                validar_valor(chave, valor, extras=CHAVES_EXTRAS)
                # Regra absoluta: false gravado vira true.
                valor = "true"
            antigo = definir(
                cfg_file,
                SECTION,
                chave,
                valor,
                criar=bool(getattr(args, "nova", False)),
                extras=CHAVES_EXTRAS,
            )
            # Layout e compat sempre consistentes via CLI: quem seta um
            # sincroniza o outro (edição manual conflitante: layout vence).
            if chave.lower() == "lyrics_translation_layout":
                definir(
                    cfg_file,
                    SECTION,
                    "lyrics_separate_translation",
                    "true" if valor.strip().lower() == "separadas" else "false",
                    criar=True,
                    extras=CHAVES_EXTRAS,
                )
            elif chave.lower() == "lyrics_separate_translation":
                definir(
                    cfg_file,
                    SECTION,
                    "lyrics_translation_layout",
                    "separadas" if valor.strip().lower() in ("true", "1", "yes", "sim", "on") else "juntas",
                    criar=True,
                    extras=CHAVES_EXTRAS,
                )
            if chave.lower() == "accent_color":
                # Painel já na cor nova: o usuário vê o accent aplicado.
                ui.configure(accent=valor)
            # Igual ao qobuz: painel OPÇÃO ALTERADA (Opção/Antes/Agora em
            # accent_color), sem a linha verde solta de antes.
            antes = "(nova)" if antigo is None else (antigo if antigo != "" else "(vazio)")
            ui.painel("OPÇÃO ALTERADA").kv("Opção", f"[{SECTION}] {chave.lower()}").kv("Antes", antes).kv(
                "Agora", valor if valor != "" else "(vazio)"
            ).emit()
            return 0
        if acao == "completar":
            # Canônico (igual ao qobuz): painel/JSON com o que entrou,
            # sem alterar nenhuma opção que já existia.
            # Completar não cria a armadilha layout=juntas por cima de
            # compat true já gravada, nem grava a compat à toa: entra
            # só o layout (derivado da compat quando ela já existe).
            import configparser as _cp

            _cfg_atual = _cp.ConfigParser(interpolation=None)
            _cfg_atual.read(cfg_file, encoding="utf-8")
            _secao_atual = SECTION if _cfg_atual.has_section(SECTION) else "DEFAULT"
            _tem_layout = _cfg_atual.has_option(_secao_atual, "lyrics_translation_layout")
            _tem_compat = _cfg_atual.has_option(_secao_atual, "lyrics_separate_translation")
            _extras_completar = tuple(c for c in CHAVES_EXTRAS if c.nome != "lyrics_separate_translation")
            if _tem_compat and not _tem_layout:
                _extras_completar = tuple(
                    c for c in _extras_completar if c.nome != "lyrics_translation_layout"
                )
            acrescentadas = completar(cfg_file, SECTION, extras=_extras_completar)
            if _tem_compat and not _tem_layout:
                _compat = _cfg_atual.get(_secao_atual, "lyrics_separate_translation")
                definir(
                    cfg_file,
                    SECTION,
                    "lyrics_translation_layout",
                    "separadas" if _compat.strip().lower() in ("true", "1", "yes", "sim", "on") else "juntas",
                    criar=True,
                    extras=CHAVES_EXTRAS,
                )
                acrescentadas = list(acrescentadas) + ["lyrics_translation_layout"]
            # Regra absoluta: false antigo é corrigido p/ true.
            try:
                if str(
                    obter(cfg_file, SECTION, "only_synced_lyrics", extras=CHAVES_EXTRAS)
                ).strip().lower() in ("false", "0", "no", "não", "nao", "off"):
                    definir(cfg_file, SECTION, "only_synced_lyrics", "true", extras=CHAVES_EXTRAS)
            except Exception:
                pass
            from ultra_core.configuracao import tabela_completa

            _tabela = tabela_completa(CHAVES_EXTRAS)
            novas = {chave: (_tabela[chave].padrao or "") for chave in acrescentadas if chave in _tabela}
            if _tem_compat and not _tem_layout and "lyrics_translation_layout" in novas:
                novas["lyrics_translation_layout"] = (
                    "separadas" if _compat.strip().lower() in ("true", "1", "yes", "sim", "on") else "juntas"
                )
            if getattr(args, "json", False):
                ui.emit_json(
                    {
                        "arquivo": cfg_file,
                        "secao": SECTION,
                        "acrescentadas": novas,
                    }
                )
                return 0
            # Igual ao qobuz: Painel com divisória entre o cabeçalho, as
            # chaves que entraram e o aviso final.
            if not acrescentadas:
                ui.painel("CONFIG COMPLETO").kv("Arquivo", cfg_file).detail(
                    "Todas as opções já estão no config.ini. Nada foi alterado."
                ).emit()
                return 0
            painel = ui.painel("CONFIG COMPLETADO")
            painel.kv("Arquivo", cfg_file)
            painel.kv("Seção", f"[{SECTION}]")
            painel.kv("Acrescentadas", str(len(acrescentadas)))
            painel.rule()
            for chave_nova, valor_novo in novas.items():
                painel.kv(chave_nova, valor_novo if valor_novo != "" else "(vazio)")
            painel.rule()
            painel.detail("Nenhuma opção que já existia foi alterada.")
            painel.emit()
            return 0
    except (ErroConfig, OSError) as exc:
        ui.error(str(exc))
        return 2
    return None


async def cmd_config(args, paths: dict, http=None) -> int:
    """`config`: ações scriptáveis ou o assistente de 6 etapas (reset)."""
    if (
        getattr(args, "acao", None) == "preferencias"
        and not getattr(args, "show", False)
        and not getattr(args, "reset", False)
    ):
        return await _preferencias_async(paths["config_file"], bool(getattr(args, "json", False)))
    acao_rc = await executores.rodar_concluindo("escrita", _cmd_config_acao, args, paths)
    if acao_rc is not None:
        return acao_rc
    # Assistente (reset): confirma antes de sobrescrever um config
    # completo, como o qobuz; -y/--yes pula, arquivo inexistente ou
    # assistente incompleto (retomada) não pergunta nada.
    confirmar = (
        not getattr(args, "yes", False)
        and not getattr(args, "force", False)
        and getattr(args, "acao", None) == "reset"
    )
    return await assistente.executar(paths, confirmar_reset=confirmar, http=http)


# ---------------------------------------------------------------------------
# despacho
# ---------------------------------------------------------------------------


def _expand_sources(sources: list[str]) -> list[str]:
    urls: list[str] = []
    for s in sources:
        if s.lower().endswith(".txt") and os.path.isfile(os.path.expanduser(s)):
            urls.extend(read_url_file(s))
        else:
            urls.append(s)
    return urls


def _api_v2_download_source_error(
    fontes: list[str], *, queue_token: str, tag_only: bool = False
) -> Optional[str]:
    if tag_only:
        return "--api-v2-download não se aplica com --tag-only."
    if len(fontes) != 1 or queue_token in fontes:
        return "--api-v2-download aceita somente uma faixa; informe uma única URL direta de faixa."
    parsed = parse_url(fontes[0])
    if parsed is None or parsed[0] != "track":
        return "--api-v2-download aceita somente URL de faixa; use v1 para álbuns e filas."
    return None


def _opcoes_rodada(args) -> list[str]:
    """Opções explícitas da rodada (`dl --eps --limit-rate ... @fila`).

    Item próprio com flags guardadas delega a si mesmo: sem isto a
    delegação perderia as opções da rodada que o download nativo
    aplicaria (`--eps`, `--limit-rate`, `--no-db`...). Serializa os
    campos do `dl` que diferem do padrão do parser, na ordem dele;
    as flags do item vão depois e vencem. Fora: fontes/perfil/Atalho
    (a delegação já monta), simulação/seleção (vão no `extra` do
    contexto), hooks/notificação (são da rodada inteira, não de cada
    item), abrir pasta (o pai captura o JSON do delegado e abre os
    destinos efetivos uma vez no fim; a flag guardada no item vai nas
    flags dele) e `--api-v2-download` (só faixa direta).
    """
    import argparse as _argparse

    from tidal_dl.cli.commands import build_parser

    fora = {
        "help",
        "SOURCE",
        "command",
        "perfil",
        "atalho",
        "atalho_json",
        "dry_run",
        "tag_only",
        "so_videos",
        "sem_videos",
        "albums_only",
        "api_v2_download",
        "events_file",
        "on_complete",
        "on_error",
        "on_finish",
        "webhook",
        "ntfy",
        "rescan",
        "abrir_pasta",
        "notificar",
    }
    parser = build_parser()
    dl = None
    for acao in parser._actions:
        escolhas = acao.choices
        if isinstance(escolhas, dict) and "dl" in escolhas:
            dl = escolhas["dl"]
            break
    if dl is None:  # pragma: no cover - parser sem dl não existe
        return []
    opcoes: list[str] = []
    vistos: set[str] = set()
    for acao in dl._actions:
        dest = acao.dest
        if dest in fora or dest in vistos or not acao.option_strings:
            continue
        valor = getattr(args, dest, _argparse.SUPPRESS)
        if valor is _argparse.SUPPRESS or valor is None:
            continue
        nome = next(
            (o for o in acao.option_strings if o.startswith("--")),
            acao.option_strings[0],
        )
        if isinstance(acao, _argparse._StoreTrueAction):
            if valor:
                opcoes.append(nome)
                vistos.add(dest)
        elif isinstance(acao, _argparse._StoreFalseAction):
            if not valor:
                opcoes.append(nome)
                vistos.add(dest)
        elif isinstance(acao, _argparse._ExtendAction):
            grupos = valor if isinstance(valor, list) else [valor]
            for grupo in grupos:
                valores = grupo if isinstance(grupo, (list, tuple)) else [grupo]
                for item in valores:
                    # `=` junto: valor começando por hífen (formato de
                    # nome) não vira opção no argparse do delegado.
                    opcoes.append(f"{nome}={item}")
            vistos.add(dest)
        elif valor != acao.default:
            opcoes.append(f"{nome}={valor}")
            vistos.add(dest)
    return opcoes


def _destino_explicito_rodada(opcoes: list[str] | None) -> str:
    """``-d/--directory`` explícito da rodada (último vence, como argparse).

    ``_opcoes_rodada`` serializa ``--directory=<valor>``; as outras
    grafias cobrem chamada direta/teste. Sem destino explícito, "".
    """
    destino = ""
    lista = list(opcoes or [])
    for indice, opcao in enumerate(lista):
        texto = str(opcao)
        if texto.startswith("--directory="):
            destino = texto.partition("=")[2]
        elif texto in ("-d", "--directory") and indice + 1 < len(lista):
            destino = str(lista[indice + 1])
        elif texto.startswith("-d") and len(texto) > 2:
            destino = texto[2:].lstrip("=")
    return destino


def _sem_herdadas_conflitantes(herdadas: list[str], flags_item: list[str]) -> list[str]:
    """Tira da rodada o que o item redefine sem o argparse resolver.

    Opção simples: a do item, depois, vence. Mas `--provedor`
    acumula, e os pares créditos/tags múltiplas/vídeos têm prioridade
    fixa no `apply_args` (ou se anulam): se o item define o ajuste,
    a ocorrência herdada da rodada sai e só vale a do item.
    """

    def grupo(nome: str) -> str:
        if nome.startswith(("--prov", "--lyrics-p")):
            return "provedor"
        if nome == "--no-credits" or nome.startswith("--wi"):
            return "creditos"
        if nome.startswith(("--multi-", "--no-mu")):
            return "multi-tags"
        if nome.startswith(("--so", "--sem")):
            return "videos"
        # Pares liga/desliga da sessão: prioridade fixa no apply_args,
        # então a herdada sai quando o item define qualquer lado.
        if nome in ("-e", "--embed-art", "--no-embed-art"):
            return "embed-art"
        if nome in ("--og-cover", "--no-og-cover"):
            return "og-cover"
        if nome in ("--only-synced-lyrics", "--no-only-synced-lyrics"):
            return "only-synced"
        if nome in ("--lyrics-auto-translation", "--no-lyrics-auto-translation"):
            return "auto-translation"
        if nome in (
            "--lyrics-translation-layout",
            "--lyrics-separate-translation",
            "--no-lyrics-separate-translation",
        ):
            return "lyrics-layout"
        return ""

    definidos = {grupo(str(flag).partition("=")[0]) for flag in flags_item} - {""}
    if not definidos:
        return herdadas
    return [opcao for opcao in herdadas if grupo(opcao.partition("=")[0]) not in definidos]


def _contexto_fila(
    tidal: TidalDL,
    fila_obj,
    modo,
    *,
    include_eps: bool = False,
    opcoes_rodada: list[str] | None = None,
):
    """``(baixar_item, total_problemas, detalhes, duracoes)`` da fila.

    Compartilhado pelo baixar (`@fila`) e pelo retry: nativo só Tidal
    no perfil ativo sem flags guardadas além da seleção (login
    preguiçoso, só quando um item nativo aparece; falha de login vira
    falha do item com instrução), o resto delega ao dono com o
    perfil/flags do item (item próprio com flags delega a si mesmo p/
    aplicar o pedido).
    Flag que não baixa (`--help`, `--dry-run`...) falha o item com
    instrução, nunca sucesso sem baixar. No retry a
    delegação captura sempre o JSON interno (parcial mesmo com
    código 1, resumo nome/novas/já estavam) em sessão externa com
    modo retry (banner `Retry i/N`)."""
    import time as _time

    from tidal_dl.auxiliares import fila as _fila

    problemas = [0]
    perfil_ativo = perfil.nome_ativo() or ""
    extra: list[str] = []
    if getattr(getattr(tidal, "settings", None), "dry_run", False):
        extra.append("--dry-run")
    if getattr(getattr(tidal, "settings", None), "tag_only", False):
        extra.append("--tag-only")
    if getattr(getattr(tidal, "settings", None), "force_download", False):
        extra.append("--force")
    # Seleção da rodada vai junto na delegação e fica gravada no item
    # que falhar: o retry repete a MESMA seleção (ex.: só vídeos).
    selecao: list[str] = []
    for attr, flag in (
        ("so_videos", "--so-videos"),
        ("sem_videos", "--sem-videos"),
        ("albums_only", "--albums-only"),
    ):
        if getattr(getattr(tidal, "settings", None), attr, False):
            selecao.append(flag)
    extra.extend(selecao)
    inicializado = [getattr(tidal, "api", None) is not None]
    detalhes: dict[int, dict] = {}
    duracoes: dict[int, float] = {}
    # Base cumulativa do anel da rodada (feito/total): o delegado
    # continua de onde a rodada parou, no Atalho e no terminal
    # (retry captura o JSON e o delegado mostra o banner).
    anel_base_rodada: list[tuple[int, int]] = [(0, 0)]
    # Terminal (sem modo Atalho): coletor leve de eventos p/ o resumo
    # retry/baixar ter nome/novas/já estavam igual ao Atalho.
    coletor: dict[str, dict] = {}

    def _coletar(ev: dict) -> None:
        pasta = str(ev.get("pasta") or "").replace("\\", "/")
        if not pasta:
            return
        # Faixas vêm na pasta de trabalho (ou subpasta de disco) e a
        # conclusão na pasta final: correlaciona p/ não somar duas vezes.
        nome_ev = " — ".join(x for x in (str(ev.get("artista") or ""), str(ev.get("titulo") or "")) if x)
        chave_pasta = pasta
        if pasta not in coletor:
            for existente, registro in coletor.items():
                if pasta.startswith(existente + "/") or existente.startswith(pasta + "/"):
                    chave_pasta = existente
                    break
                if ev.get("evento") == "lancamento_concluido" and nome_ev and registro.get("nome") == nome_ev:
                    chave_pasta = existente
                    break
        lanc = coletor.setdefault(
            chave_pasta,
            {
                "nome": "",
                "tipo": "",
                "novas": 0,
                "ja_estavam": 0,
                "total": 0,
                "falhas": 0,
                "faltaram": [],
                "motivo": "",
                "terminais": {},
                "descartadas": 0,
            },
        )
        nome = " — ".join(x for x in (str(ev.get("artista") or ""), str(ev.get("titulo") or "")) if x)
        if nome and ev.get("evento") in ("lancamento_iniciado", "lancamento_concluido"):
            lanc["nome"] = nome
        if ev.get("evento") == "lancamento_iniciado":
            lanc["total"] = max(lanc["total"], int(ev.get("faixas") or 0))
        elif ev.get("evento") == "faixa":
            # Por id: faixa que falhou e depois concluiu (retry interno)
            # conta uma vez, pelo estado final.
            lanc["terminais"][str(ev.get("id") or ev.get("numero") or "")] = {
                "situacao": str(ev.get("situacao") or ""),
                "nova": bool(ev.get("nova")),
                "numero": str(ev.get("numero") or ""),
                "titulo": str(ev.get("titulo") or ""),
                "motivo": str(ev.get("motivo") or "falha no download"),
            }
        elif ev.get("evento") == "lancamento_concluido":
            resumo_ev = ev.get("resumo") or {}
            lanc["novas"] = int(ev.get("faixas_novas") or lanc["novas"])
            lanc["ja_estavam"] = max(lanc["ja_estavam"], int(resumo_ev.get("puladas") or 0))
            lanc["total"] = max(lanc["total"], int(resumo_ev.get("total") or 0))
            lanc["falhas"] = max(lanc["falhas"], int(resumo_ev.get("falhas") or 0))
            lanc["descartadas"] = int(resumo_ev.get("descartadas") or 0)

    def _detalhe_coletor() -> dict:
        if not coletor:
            return {}
        detalhe: dict = {
            "nome": "",
            "tipo": "",
            "novas": 0,
            "ja_estavam": 0,
            "prontas": 0,
            "total": 0,
            "falhas": 0,
            "faltaram": [],
            "motivo": "",
            "completo": False,
            "login_expirado": False,
        }
        for lanc in coletor.values():
            terminais = list(lanc["terminais"].values())
            novas = lanc["novas"] or sum(1 for t in terminais if t["situacao"] == "concluido" and t["nova"])
            ja = max(
                lanc["ja_estavam"] - lanc["descartadas"],
                sum(1 for t in terminais if t["situacao"] == "pulada")
                + sum(1 for t in terminais if t["situacao"] == "concluido" and not t["nova"]),
                0,
            )
            faltaram = [
                {"numero": t["numero"], "titulo": t["titulo"], "motivo": t["motivo"]}
                for t in terminais
                if t["situacao"] == "falha"
            ]
            detalhe["novas"] += novas
            detalhe["ja_estavam"] += ja
            detalhe["total"] += max(lanc["total"] - lanc["descartadas"], 0)
            detalhe["falhas"] += max(lanc["falhas"], len(faltaram)) if faltaram else lanc["falhas"]
            detalhe["faltaram"].extend(faltaram)
            if faltaram and not detalhe["motivo"]:
                detalhe["motivo"] = faltaram[0]["motivo"]
            if not detalhe["nome"] and len(coletor) == 1:
                detalhe["nome"] = lanc["nome"]
            if not detalhe["motivo"]:
                detalhe["motivo"] = lanc["motivo"]
        detalhe["prontas"] = detalhe["novas"] + detalhe["ja_estavam"]
        detalhe["completo"] = bool(
            len(coletor) == 1
            and not detalhe["falhas"]
            and not detalhe["faltaram"]
            and detalhe["total"]
            and detalhe["prontas"] >= detalhe["total"]
        )
        return detalhe

    if modo is None:
        from tidal_dl.auxiliares import events as _events

        _events.assinar(_coletar)

    def fechar() -> None:
        if modo is None:
            from tidal_dl.auxiliares import events as _events

            _events.desassinar(_coletar)

    async def baixar(links: list[str]) -> None:
        if not inicializado[0]:
            try:
                await tidal.initialize()
            except AuthenticationError as exc:
                raise RuntimeError(
                    f"login expirado/ausente no Tidal ({exc}): "
                    "rode `tidal-dl login` e depois `tidal-dl retry`"
                ) from exc
            inicializado[0] = True
        summary = await tidal.download_urls(links, include_eps=include_eps)
        problemas[0] += summary["failed"]

    async def baixar_item(
        link, item, indice: int, total: int, *, retry: bool = False, executados: str = ""
    ) -> None:
        comeco = _time.monotonic()
        programa = item.dono if item is not None else (_fila.programa_do_link(link) or "tidal")
        perfil_item = item.perfil if item is not None else perfil_ativo
        nome_conhecido = (
            fila_obj.nome_do_item(item) if item is not None else fila_obj.nome_do_link(link, rede=False)
        )
        flags_item = list(item.flags) if item is not None else []
        bloqueada = _fila.flag_que_nao_baixa(flags_item)
        if bloqueada:
            raise RuntimeError(
                f"flag {bloqueada} do item não baixa: remova a flag e rode `tidal-dl retry` de novo"
            )
        # Seleção gravada no item (--so-videos etc.) a sessão nativa
        # reaplica sozinha; qualquer outra flag guardada delega ao dono
        # (mesmo perfil), porque a sessão não reaplica qualidade/pasta/
        # opções do item.
        selecao_item = {"--so-videos", "--sem-videos", "--albums-only"}
        try:
            if programa == "tidal" and perfil_item == perfil_ativo and set(flags_item) <= selecao_item:
                coletor.clear()
                ajustes = {}
                for flag, attr in (
                    ("--so-videos", "so_videos"),
                    ("--sem-videos", "sem_videos"),
                    ("--albums-only", "albums_only"),
                ):
                    if flag in flags_item and hasattr(tidal.settings, attr):
                        ajustes[attr] = getattr(tidal.settings, attr)
                        setattr(tidal.settings, attr, True)
                problemas_antes = problemas[0]
                try:
                    await baixar([link])
                    ajustes_sessao = getattr(tidal, "settings", None)
                    if (
                        ajustes_sessao is not None
                        and getattr(ajustes_sessao, "tag_only", False)
                        and problemas[0] == problemas_antes
                    ):
                        # --tag-only local não emite lançamento: a raiz
                        # de ÁUDIO do perfil ativo é o destino dele
                        # (tag-only só reaplica tags em música já
                        # baixada; flag guardada --so-videos no item
                        # não troca p/ a raiz de vídeos, devin-ai
                        # #158). Sem este registro, a pasta do
                        # delegado de outro perfil bloqueava o
                        # fallback e só ela abria. Escopo da rodada:
                        # sem pedido da rodada, o registro não abre
                        # nada.
                        from tidal_dl.auxiliares import atalho as _atalho_tag

                        raiz_tag = ajustes_sessao.directory
                        if raiz_tag:
                            _atalho_tag.registrar_destinos_externos([raiz_tag], esperado=False)
                finally:
                    # Nome/detalhe aprendidos ficam no item/cache: resumo
                    # e `listar` seguintes não caem no ID, e o parcial
                    # gravado diz o que falta p/ o retry.
                    detalhe = modo.detalhe_link() if modo is not None else _detalhe_coletor()
                    aprendido = modo.ultimo_nome() if modo is not None else ""
                    if aprendido and not detalhe.get("nome"):
                        detalhe["nome"] = aprendido
                    if item is not None:
                        if detalhe:
                            fila_obj.guardar_detalhe(item, detalhe)
                        detalhes[id(item)] = detalhe
                    if modo is not None:
                        anel_base_rodada[0] = modo.base_para_delegado()
                    else:
                        from tidal_dl.auxiliares import atalho as _atalho_esc

                        esc = _atalho_esc.escala_do_ambiente()
                        base_n, base_m = anel_base_rodada[0]
                        total_link = int(detalhe.get("total") or 0) * esc
                        anel_base_rodada[0] = (
                            base_n + total_link,
                            max(base_m, base_n + total_link),
                        )
                    for attr, valor in ajustes.items():
                        setattr(tidal.settings, attr, valor)
                return
            if modo is not None:
                modo.delegando = True
            # Mesmo perfil delegado só pelas flags: opções da rodada
            # como base (o nativo aplicaria) e destino da sessão se o
            # item não pediu pasta própria; a flag do item, depois,
            # vence no argparse do dono.
            extra_sessao: list[str] = []
            if programa == "tidal" and perfil_item == perfil_ativo and flags_item:
                extra_sessao += list(opcoes_rodada or [])
                destino_sessao = str(getattr(tidal.settings, "directory", "") or "")
                if (
                    destino_sessao
                    and not _fila.tem_destino_guardado(flags_item)
                    and not _fila.tem_destino_guardado(extra_sessao)
                ):
                    extra_sessao += ["-d", destino_sessao]
                destino_video = str(getattr(tidal.settings, "video_directory", "") or "")
                if (
                    destino_video
                    and not _fila.tem_destino_guardado(flags_item, "--video-directory")
                    and not _fila.tem_destino_guardado(extra_sessao, "--video-directory")
                ):
                    extra_sessao += ["--video-directory", destino_video]
            elif programa == "qobuz" and not _fila.tem_destino_guardado(flags_item):
                # Decisão do Eduardo (2026-12-24): item Qobuz delegado
                # preserva o destino explícito da sessão (-d da rodada)
                # quando houver; sem ele, cai na pasta do config do
                # Tidal — a fila consumida por esta porta grava na mesma
                # biblioteca, não na pasta separada do config do Qobuz.
                # Destino guardado no item vence os dois (acima).
                destino_qobuz = _destino_explicito_rodada(opcoes_rodada) or str(
                    getattr(getattr(tidal, "settings", None), "directory", "") or ""
                )
                if destino_qobuz:
                    extra_sessao += ["-d", destino_qobuz]
            herdadas = [*extra, *extra_sessao]
            if programa == "tidal" and perfil_item == perfil_ativo and flags_item:
                herdadas = _sem_herdadas_conflitantes(herdadas, flags_item)
            extra_delegado = [*herdadas, *flags_item]
            # ``--abrir-pasta`` (rodada ou flag guardada no item) no
            # terminal também captura o JSON interno do delegado:
            # sem ele o delegado não recebe a opção da rodada nem
            # devolve os caminhos ao pai (o JSON só vinha no Atalho/
            # retry) e o pai abria a raiz dele, não o destino efetivo
            # do item (outro programa/perfil/pasta própria/vídeo).
            # Quem abre é o pai, uma vez no fim, deduplicado e com o
            # escopo do pedido; o delegado em sessão externa não abre.
            pedido_item = _fila.pede_abrir_pasta(flags_item)
            pedido_rodada = bool(getattr(getattr(tidal, "settings", None), "abrir_pasta", False))
            capturar = modo is not None or retry or pedido_item or pedido_rodada
            base_delegado = modo.base_para_delegado() if modo is not None else anel_base_rodada[0]
            try:
                if _fila.sem_subprocesso():
                    resultado = await _fila.delegar_no_processo(
                        link,
                        programa,
                        perfil=perfil_item,
                        posicao=f"{indice}/{total}",
                        executados=executados or f"{indice}/{total}",
                        atalho=capturar,
                        diretorio=fila_obj.dir,
                        extra=extra_delegado,
                        modo=_fila.MODO_RETRY if retry else "",
                        anel_base=base_delegado if capturar else None,
                    )
                else:
                    resultado = await asyncio.to_thread(
                        _fila.delegar,
                        link,
                        programa,
                        perfil=perfil_item,
                        posicao=f"{indice}/{total}",
                        executados=executados or f"{indice}/{total}",
                        atalho=capturar,
                        diretorio=fila_obj.dir,
                        extra=extra_delegado,
                        modo=_fila.MODO_RETRY if retry else "",
                        anel_base=base_delegado if capturar else None,
                    )
            finally:
                if modo is not None:
                    modo.delegando = False
            detalhe = resultado.get("detalhe") or {}
            # Rodada continua acima do total final do anel do
            # delegado (JSON interno); delegado antigo sem o campo
            # avança pelo total de faixas dele.
            dados_delegado = resultado.get("dados") or {}
            anel_final = dados_delegado.get("anel") if isinstance(dados_delegado, dict) else None
            try:
                final_n = int(anel_final.get("feito") or 0) if isinstance(anel_final, dict) else 0
                final_m = int(anel_final.get("total") or 0) if isinstance(anel_final, dict) else 0
            except (TypeError, ValueError):
                final_n = final_m = 0
            if final_m > 0:
                anel_base_rodada[0] = (
                    max(anel_base_rodada[0][0], min(final_n, final_m)),
                    max(anel_base_rodada[0][1], final_m),
                )
            else:
                from tidal_dl.auxiliares import atalho as _atalho_esc2

                esc2 = _atalho_esc2.escala_do_ambiente()
                total_link2 = int(detalhe.get("total") or 0) * esc2
                base_n2, base_m2 = base_delegado
                anel_base_rodada[0] = (
                    max(anel_base_rodada[0][0], base_n2 + total_link2),
                    max(anel_base_rodada[0][1], base_m2, base_n2 + total_link2),
                )
            # Destinos efetivos do delegado (os eventos dele não
            # chegam aqui), com o escopo DESTE item: flag guardada ou
            # sinal do dono (config do perfil dele) abre só as pastas
            # dele; pedido da rodada abre as de todos no fim.
            from tidal_dl.auxiliares import atalho as _atalho_destinos

            _atalho_destinos.registrar_destinos_externos(
                detalhe.get("pastas"),
                abrir=pedido_item or bool(detalhe.get("abrir_pasta")),
                esperado=bool(resultado.get("ok") or detalhe.get("prontas")),
            )
            nome_dono = " ".join(str(detalhe.get("nome") or "").split())
            chave_link = _fila.chave_geral(link)
            if nome_dono and nome_dono != (chave_link[2] if chave_link else ""):
                nome_conhecido = nome_dono
            if item is not None:
                if detalhe:
                    fila_obj.guardar_detalhe(item, detalhe)
                detalhes[id(item)] = detalhe
            if modo is not None:
                modo.registrar_delegado(programa, link, resultado["dados"], resultado["ok"], nome_conhecido)
            if not resultado["ok"]:
                raise RuntimeError(resultado["motivo"] or "delegação falhou")
        finally:
            if item is not None:
                duracoes[id(item)] = _time.monotonic() - comeco

    def total_problemas() -> int:
        return problemas[0] + (modo.problemas() if modo is not None else 0)

    return baixar_item, total_problemas, detalhes, duracoes, fechar, selecao


async def _retry_fila(
    tidal: TidalDL,
    somente: int | None = None,
    *,
    opcoes_rodada: list[str] | None = None,
) -> int:
    """`tidal-dl retry`/`fila retry`: baixa só o que faltou/falhou.

    Mesma fila única do `udl retry`: só `.falhou`, ordem original, um
    por vez, nativo/delegado com perfil do item; pendentes intocados.
    Sem falha: texto `Nenhuma falha para repetir.` e código 0. Outro
    consumidor ativo avisa sem mexer. Resumo texto puro (Atalho pelo
    atalho.py; terminal aqui), nome/novas/já estavam."""
    from tidal_dl.auxiliares import atalho as _atalho
    from tidal_dl.auxiliares import fila as _fila

    fila_obj = _fila.Fila()
    modo = _atalho.ativo()
    _selecionados, total_falhos = _fila.selecionar_falhos(fila_obj, somente, simular=True)
    if not total_falhos:
        tidal._fila_sem_mexer = True  # não limpar temporários de outro download
        if modo is not None:
            # Só este texto volta ao Atalho (sem resumo depois dele).
            modo.definir_texto_final(_fila.SEM_FALHA)
        else:
            ui.emit_always(_fila.SEM_FALHA)
        return 0
    baixar_item, total_problemas, detalhes, duracoes, fechar, _selecao = _contexto_fila(
        tidal, fila_obj, modo, opcoes_rodada=opcoes_rodada
    )

    async def baixar_falho(item, posicao: int, total: int) -> None:
        await baixar_item(
            item.link,
            item,
            posicao,
            total,
            retry=True,
            executados="1/1" if somente is not None else f"{posicao}/{total}",
        )

    async def ao_link(item, posicao: int, total: int) -> None:
        # Cache vazio + link sem trecho legível (entrou por outra
        # porta): pergunta ao dono com prazo curto (perfil gravado no
        # item) e grava em `nomes.json`, p/ o banner/resumo mostrarem
        # `Artista — Título`, não só a posição. A busca síncrona roda
        # fora do laço: consultas lentas em sequência + delegação que
        # falha sem suspender (dono ausente no a-Shell) não podem
        # bloquear a renovação da marca `ativo` da fila.
        nome = await asyncio.to_thread(fila_obj.nome_do_item, item, rede=True)
        falta = _fila.falta_conhecida(item)
        if modo is not None:
            modo.definir_link(posicao, total, total - posicao, retry=True, nome=nome, falta=falta)
            return
        titulo = _fila.titulo_retry(posicao, total, nome)
        fila_obj.gravar_andamento(
            titulo,
            _fila.titulo_falta(falta) if falta else nome,
            modo=_fila.MODO_RETRY,
            programa=item.dono,
            posicao=f"{posicao}/{total}",
        )
        ui.info(titulo)
        if falta:
            ui.info(_fila.titulo_falta(falta))

    try:
        resultado = await _fila.consumir_falhos(
            baixar_falho,
            fila_obj,
            somente=somente,
            ao_link=ao_link,
            problemas=total_problemas,
            detalhe_de=lambda item: detalhes.get(id(item), {}),
        )
    except _fila.FilaOcupada as exc:
        fechar()
        tidal._fila_sem_mexer = True
        if modo is not None:
            modo.definir_texto_final(str(exc))
        else:
            ui.warn(str(exc))
        return 1
    except ValueError as exc:
        fechar()
        tidal._fila_sem_mexer = True
        if modo is not None:
            modo.definir_texto_final(str(exc))
        else:
            ui.warn(str(exc))
        return 2
    except BaseException:
        fechar()
        raise
    fechar()
    if modo is not None:
        # Falho sem lançamento/delegado (login, dono ausente) entra no
        # bloco com nome e motivo; parcial já aparece no bloco dele.
        for item in resultado.falhos:
            modo.registrar_link_falho(item.link, item.dono, fila_obj.nome_do_item(item), item.motivo)
    else:
        ui.info(_fila.resumo_retry_texto(resultado, fila_obj, detalhes, duracoes))
    return resultado.codigo


async def _baixar_fontes(
    tidal: TidalDL,
    fontes: list[str],
    paths: dict,
    *,
    include_eps: bool = False,
    opcoes_rodada: list[str] | None = None,
):
    """Baixa as fontes; com ``@fila``, esvazia a fila única compartilhada.

    Link do Tidal baixa nativamente; link do Qobuz (e link do Tidal com
    perfil gravado diferente do ativo) é delegado ao programa dono em
    sessão externa da fila, na ordem global de chegada. Devolve o
    ``fila.Resultado`` quando a fila foi consumida (None quando não havia
    ``@fila`` ou quando a fila está ocupada por outro download); o
    ``fila baixar`` usa isso para o código de saída, como no qobuz.
    """
    from tidal_dl.auxiliares import atalho as _atalho
    from tidal_dl.auxiliares import fila as _fila

    if _fila.TOKEN not in fontes:
        return await tidal.download_urls(fontes, include_eps=include_eps)
    fila_obj = _fila.Fila()
    modo = _atalho.ativo()  # modo Atalho: banner ganha a tela da fila
    baixar_item, total_problemas, detalhes, _duracoes, fechar, selecao = _contexto_fila(
        tidal, fila_obj, modo, include_eps=include_eps, opcoes_rodada=opcoes_rodada
    )

    async def baixar(links: list[str]) -> None:
        # Sem baixar_item (não usado aqui): mantém a assinatura do consumir.
        for link in links:
            await baixar_item(link, None, 1, 1)

    def ao_link(indice: int, total: int, esperando: int) -> None:
        if modo is not None:
            modo.definir_link(indice, total, esperando)
            return
        titulo = f"Fila: link {indice}/{total}"
        if esperando:
            titulo += f" · {esperando} esperando"
        _fila.publicar_andamento(titulo, fila=fila_obj)

    try:
        resultado = await _fila.consumir(
            baixar,
            [f for f in fontes if f != _fila.TOKEN],
            fila=fila_obj,
            ao_link=ao_link,
            problemas=total_problemas,
            ao_falhar=(
                (
                    lambda link, programa, motivo="": modo.registrar_link_falho(
                        link,
                        programa,
                        fila_obj.nome_do_link(link, rede=False),
                        motivo,
                    )
                )
                if modo is not None
                else None
            ),
            baixar_item=baixar_item,
            simular=bool(getattr(getattr(tidal, "settings", None), "dry_run", False)),
            detalhe_de=lambda item: detalhes.get(id(item), {}) if item is not None else {},
            flags_falha=selecao,
        )
    except _fila.FilaOcupada as exc:
        fechar()
        tidal._fila_sem_mexer = True
        ui.warn(str(exc))
        return None
    except BaseException:
        fechar()
        _fila.encerrar_andamento(fila_obj)
        raise
    fechar()
    _fila.encerrar_andamento(fila_obj)
    if modo is None and resultado.itens:
        # Terminal: resumo final único, com o programa em cada item (no
        # modo Atalho quem mostra é o resumo do atalho.py).
        linhas = [f"Fila: {resultado.links} link(s) processado(s)"]
        for registro in resultado.itens:
            marca = "⚠" if not registro["ok"] else "✓"
            nome_reg = str((registro.get("detalhe") or {}).get("nome") or "") or fila_obj.nome_do_link(
                registro["link"], rede=False
            )
            linhas.append(
                f"{marca} [{registro['programa'].upper()}] "
                f"{_fila.rotulo_com_nome(registro['link'], nome_reg)}"
            )
            if not registro["ok"] and registro.get("motivo"):
                linhas.append(f"  motivo: {registro['motivo']}")
        if resultado.falharam:
            linhas.append("rode `tidal-dl retry` para baixar o que faltou.")
        ui.info("\n".join(linhas))
    return resultado


def _retry_e_da_fila(command: str, args) -> bool:
    """`retry` é da fila única ou da sentinela dos álbuns?

    Da fila: `fila retry`, `retry N`, `retry --atalho/--simular` e
    `retry` sem pasta com falho na fila. Da sentinela: `retry PASTA`
    e `retry` sem falho (comportamento antigo preservado)."""
    if command == "fila":
        return getattr(args, "action", "") == "retry"
    if command != "retry":
        return False
    alvo = getattr(args, "DIR", None)
    if alvo and str(alvo).isdigit():
        return True
    if alvo:
        return False
    if getattr(args, "atalho", False) or getattr(args, "simular", False):
        return True
    try:
        from tidal_dl.auxiliares import fila as _fila

        _sel, total = _fila.selecionar_falhos(_fila.Fila(), simular=True)
        return total > 0
    except Exception:
        return False


async def run_online(command: str, args, settings: TidalDLSettings, paths: dict) -> int:
    from tidal_dl.auxiliares import _partida

    tidal = TidalDL(settings, paths=paths)
    # Fila única: o login é preguiçoso (só quando um item nativo aparece,
    # ver `_baixar_fontes`) -- fila só do Qobuz, ou só de outro perfil,
    # baixa sem login neste perfil.
    from tidal_dl.auxiliares import fila as _fila_mod

    fluxo_fila = (
        command == "fila"
        or (command == "dl" and _fila_mod.TOKEN in _expand_sources(getattr(args, "SOURCE", [])))
        or _retry_e_da_fila(command, args)
    )
    if not fluxo_fila:
        try:
            _partida.fase("entrando na conta")  # banner da partida (modo Atalho)
            await tidal.initialize()
            _partida.fase("lendo o link")
        except AuthenticationError as exc:
            ui.error(str(exc))
            return 1
    try:
        if command in ("user", "me", "auth", "account", "profile", "info"):
            return await cmd_user(tidal, bool(getattr(args, "json", False)))
        if command == "dl":
            # Blacklist: arquivo explícito que não existe é aviso (o
            # padrão blacklist.txt ausente é silêncio, igual ao qobuz);
            # carregada, diz quantas palavras valem.
            from tidal_dl.ui import selecao as _selecao

            explicita = getattr(args, "blacklist", None)
            if explicita and not os.path.isfile(os.path.expanduser(explicita)):
                ui.warn(f"Blacklist não encontrada: {explicita} (seguindo sem filtro)")
            else:
                palavras = _selecao.carregar_blacklist(settings.blacklist)
                if palavras:
                    ui.info(f"Blacklist: {len(palavras)} palavra(s) de {settings.blacklist}")
            fontes = _expand_sources(args.SOURCE)
            from tidal_dl.auxiliares import fila as _fila

            if getattr(args, "api_v2_download", False):
                erro_v2 = _api_v2_download_source_error(
                    fontes, queue_token=_fila.TOKEN, tag_only=getattr(args, "tag_only", False)
                )
                if erro_v2:
                    ui.error(erro_v2)
                    return 2
                if tidal.api is None:
                    ui.error("Cliente TIDAL não inicializado.")
                    return 1
                tidal.api.use_api_v2_track_downloads = True
                ui.warn("v2 experimental: só esta faixa; padrão v1 intacto.")

            if _fila.TOKEN in fontes:
                resultado = await _baixar_fontes(
                    tidal,
                    fontes,
                    paths,
                    include_eps=args.eps,
                    opcoes_rodada=_opcoes_rodada(args),
                )
                return 1 if resultado is None or resultado.falharam else 0
            summary = await tidal.download_urls(fontes, include_eps=args.eps)
            return 1 if summary["failed"] else 0
        if command == "fila":  # só `baixar`/`retry` chegam aqui (resto é offline)
            from tidal_dl.auxiliares import fila as _fila

            if getattr(args, "action", "listar") == "retry":
                itens = [str(i) for i in getattr(args, "items", [])]
                if len(itens) > 1 or (itens and not itens[0].isdigit()):
                    ui.warn("Uso: tidal-dl fila retry [N] [--atalho] [--simular]")
                    return 2
                return await _retry_fila(
                    tidal,
                    int(itens[0]) if itens else None,
                    opcoes_rodada=_opcoes_rodada(args),
                )
            # Links dados depois de `baixar` vão antes da fila (como `dl LINK @fila`).
            resultado = await _baixar_fontes(
                tidal,
                [*getattr(args, "items", []), _fila.TOKEN],
                paths,
                opcoes_rodada=_opcoes_rodada(args),
            )
            if resultado is None:
                # Fila ocupada por outro download (o aviso já foi mostrado):
                # nada foi baixado, e um script não pode tomar isso por sucesso.
                return 1
            if resultado.falharam:
                ui.warn(
                    f"{len(resultado.falharam)} link(s) não baixaram; "
                    "veja com: tidal-dl fila listar (e baixe o que faltou com: tidal-dl retry)."
                )
                return 1
            return 0
        if command == "search":
            if getattr(args, "sort_date", False):
                settings.interactive_sort_date = True
            if args.QUERY:
                ok = await tidal.interactive(
                    " ".join(args.QUERY),
                    args.type,
                    limit=getattr(args, "limit", None),
                )
            else:
                if getattr(args, "limit", None) is not None:
                    settings.default_limit = args.limit
                ok = await tidal.interactive_menu()
            return 0 if ok else 1
        if command in ("interactive", "i", "fun"):
            if getattr(args, "sort_date", False):
                settings.interactive_sort_date = True
            if getattr(args, "limit", None) is not None:
                settings.default_limit = args.limit
            ok = await tidal.interactive_menu()
            return 0 if ok else 1
        if command == "lucky":
            return 0 if await tidal.lucky(" ".join(args.QUERY), args.type, args.number) else 1
        if command in SYNC:
            from tidal_dl.biblioteca.library_cmd import cmd_sync_favorites

            return await cmd_sync_favorites(args, tidal)
        if command == "retry":
            if _retry_e_da_fila(command, args):
                alvo = getattr(args, "DIR", None)
                return await _retry_fila(
                    tidal,
                    int(alvo) if alvo and str(alvo).isdigit() else None,
                    opcoes_rodada=_opcoes_rodada(args),
                )
            from tidal_dl.biblioteca.retry_missing import run_retry

            retry_root = getattr(args, "DIR", None) or settings.directory
            return await run_retry(tidal, retry_root)
        if command in ("sync-playlist", "sp"):
            from tidal_dl.playlists.sync_playlist import sync_playlist

            ok = await sync_playlist(tidal, args.URL, auto_confirm=args.yes)
            return 0 if ok else 1
        if command == "export-playlist":
            from tidal_dl.playlists.playlist_manifest import export_tidal_playlist

            try:
                payload = await export_tidal_playlist(
                    tidal.api,
                    args.URL,
                    args.output,
                    force=args.force,
                )
            except (OSError, TidalDLException, ValueError) as exc:
                ui.error(str(exc))
                return 1
            ui.ok(f"Manifesto salvo: {len(payload['tracks'])} faixas de '{payload['name']}'.")
            return 0
        if command in ("import-playlist", "ip"):
            ok = await tidal.import_playlist_from_url_or_file(
                source=args.SOURCE,
                name=args.name or None,
                auto=args.auto,
                dry_run=getattr(args, "dry_run", False),
            )
            return 0 if ok else 1
        raise TidalDLException(f"comando desconhecido: {command}")
    finally:
        await tidal.aclose()
        if not getattr(tidal, "_fila_sem_mexer", False):
            for root in {settings.directory, settings.video_directory}:
                if os.path.isdir(root):
                    clean_leftovers(root, TMP_PREFIX)


async def _api_retro(args, settings: TidalDLSettings, paths: dict):
    """(api, http) p/ os retroativos, ou (None, None) sem login/undo/offline.

    ``tags``/``lyrics`` não EXIGEM login: sem credencial (ou com --undo/
    --undo-list/--offline) devolve None e o comando degrada (normalização
    local / cascata sem o provedor Tidal). Com credencial, o cliente nasce
    com o proxy efetivo (flag > ambiente > config), como no download.
    """
    if getattr(args, "undo", None) or getattr(args, "undo_list", False):
        return None, None
    # Só leitura das tags locais (como no qobuz): não autentica.
    if getattr(args, "suggest_names", False) or getattr(args, "report", None):
        return None, None
    if getattr(args, "offline", False):
        return None, None
    store = CredentialStore(paths["credentials_file"], use_keyring=not settings.disable_keyring)
    try:
        creds = store.load()
    except Exception:  # credencial ilegível = sem login p/ o retroativo
        creds = None
    if creds is None:
        return None, None
    from tidal_dl.api import TidalAPI

    http = create_client(
        requests_per_minute=settings.requests_per_minute,
        retries=settings.retries,
        proxy=proxy_efetivo(settings),
        max_workers=settings.max_workers,
    )
    api = TidalAPI(http, creds, on_refresh=lambda c: store.save(c))
    try:
        await api.ensure_token()
    except AuthenticationError:
        await http.aclose()
        ui.warn("Token expirado: rodando sem a API. Rode `tidal-dl login`.")
        return None, None
    except NetworkError:
        # API é opcional nos retroativos/watch: falha de rede ao renovar
        # não encerra o comando nem vaza o cliente já criado.
        await http.aclose()
        ui.warn("Sem rede p/ renovar a sessão: rodando sem a API do Tidal.")
        return None, None
    return api, http


_FLAGS_COM_VALOR_GLOBAIS = frozenset(
    {
        "--perfil",
        "--profile",
        "--proxy",
        "--ui",
        "--layout",
        "--interactive-layout",
        "--log-level",
        "--limit-rate",
        "--sync-db",
        "--find-duplicates",
        "--watch",
    }
)


def _find_command(argv: list) -> str | None:
    """Primeiro argumento que é o nome (ou apelido) de um subcomando; None se não há."""
    parser = build_parser()
    sub_action = next(
        (a for a in parser._actions if isinstance(a, argparse._SubParsersAction)),
        None,
    )
    names = set(sub_action.choices) if sub_action is not None else set()
    # O valor de --perfil/--proxy/... não é comando (um perfil pode se
    # chamar "stats"): pula o argumento que vem logo depois dessas flags.
    pula = False
    for arg in argv:
        if pula:
            pula = False
            continue
        if arg.partition("=")[0] in _FLAGS_COM_VALOR_GLOBAIS:
            pula = "=" not in arg
            continue
        if arg in names:
            return arg
    return None


# Flags de download guardadas no item pelo `adicionar`/`fila adicionar`
# da rodada atual (separadas do argv antes do argparse, que as recusaria).
_FLAGS_GUARDADAS_ADICIONAR: list[str] = []

_OPCOES_ANTES_DA_ACAO_COM_VALOR = frozenset(
    {
        "--perfil",
        "--profile",
        "--proxy",
        "--ui",
        "--layout",
        "--interactive-layout",
        "--log-level",
        "--max-workers",
        "--concurrency",
        "--segment-workers",
        "--download-parts",
        "--limit-rate",
    }
)
_OPCOES_ANTES_DA_ACAO_SEM_VALOR = frozenset(
    {"--quiet", "--no-color", "-v", "--verbose", "--simular", "--atalho", "--atalho-json"}
)


def _indice_comando(argv: list[str], comando: str) -> int:
    """Posição do comando, pulando valor de flag global (perfil pode se
    chamar como o comando)."""
    pula = False
    for i, arg in enumerate(argv):
        if pula:
            pula = False
            continue
        if arg.partition("=")[0] in _FLAGS_COM_VALOR_GLOBAIS:
            pula = "=" not in arg
            continue
        if arg == comando:
            return i
    return 0


def _normalizar_adicionar(argv: list[str]) -> list[str]:
    """Tira as flags guardadas do `adicionar`/`fila adicionar` do argv.

    Devolve o argv limpo (comando + links + opções do próprio comando,
    links antes das opções p/ o argparse não perder link depois de
    `--simular`) e guarda as flags de download em
    `_FLAGS_GUARDADAS_ADICIONAR`, p/ o handler offline gravar no item.
    Sem `adicionar` na linha, devolve o argv intacto. `--help` antes do
    link continua no argv (ajuda, sem adicionar); depois do link vira
    flag guardada, como no ultra-core/qobuz.
    """
    global _FLAGS_GUARDADAS_ADICIONAR
    _FLAGS_GUARDADAS_ADICIONAR = []
    comando = _find_command(argv)
    if comando not in ("adicionar", "add", "fila"):
        return argv
    indice = _indice_comando(argv, comando)
    resto = argv[indice + 1 :]
    if comando == "fila":
        # Opções do comando podem vir entre `fila` e a ação
        # (`fila --perfil casa adicionar LINK`); `--help`/desconhecida
        # antes da ação fica p/ o argparse (ajuda/uso errado).
        opcoes_antes: list[str] = []
        i = 0
        while i < len(resto):
            arg = resto[i]
            if arg in ("adicionar", "add"):
                break
            nome = arg.partition("=")[0]
            if arg in _OPCOES_ANTES_DA_ACAO_SEM_VALOR or (
                nome in _OPCOES_ANTES_DA_ACAO_COM_VALOR and "=" in arg
            ):
                opcoes_antes.append(arg)
                i += 1
            elif arg in _OPCOES_ANTES_DA_ACAO_COM_VALOR:
                opcoes_antes.extend(resto[i : i + 2])
                i += 2
            else:
                return argv
        else:
            return argv
        prefixo = [*argv[: indice + 1], resto[i]]
        resto = resto[i + 1 :]
    else:
        opcoes_antes = []
        prefixo = argv[: indice + 1]
    from tidal_dl.auxiliares import fila as _fila

    links, opcoes, guardadas = _fila.separar_adicionar(resto)
    _FLAGS_GUARDADAS_ADICIONAR = guardadas
    return [*prefixo, *links, *opcoes_antes, *opcoes]


def _atalho_pedido(argv: list[str]) -> bool:
    """O modo Atalho foi pedido (flag ou ambiente) para um comando que baixa?

    Mesmo filtro leve da partida (`_partida.comando_baixa`, alinhado
    ao parser real): referência pelada sem subcomando, `--` antes
    dele, fila que o parser rejeita e simulação
    (`--simular`/`--dry-run` antes do `--`) não ligam banner.
    """
    from tidal_dl.auxiliares import _partida
    from tidal_dl.auxiliares import atalho as _atalho

    pedido = _atalho.ligado(argparse.Namespace(atalho="--atalho" in argv))
    return pedido and _partida.comando_baixa(argv)


def _partida_antecipada(argv: list[str]) -> None:
    """Modo Atalho: o banner do iOS passa a andar desde o início do `async_main`.

    Sem isto o título ficava em "carregando" até a leitura do config terminar
    (o batimento só nascia mais adiante). Vale também para `TIDAL_DL_ATALHO=1`
    sem `--atalho` na linha de comando (o aviso da importação só ouve a flag).
    Comando que não baixa/simulação fecha o banner que a importação
    possa ter aberto, em vez de pendurar.
    """
    from tidal_dl.auxiliares import _partida

    if not _atalho_pedido(argv):
        _partida.fechar()
        return
    if not _partida.ligado():
        _partida.ligar()
    _partida.fase("lendo a configuração")
    _partida.iniciar_batimento()
    # Terminal mudo e sem cores desde o primeiro texto (como o qobuz).
    ui.configure(quiet=True, color=False)


# ---------------------------------------------------------------------------
# Aviso de demora: superfície + vigia do modo (todos os modos, uma vez)
# ---------------------------------------------------------------------------


_OPERACOES_DEMORA = {
    "dl": "baixando",
    "download": "baixando",
    "interactive": "baixando",
    "i": "baixando",
    "fun": "baixando",
    "lucky": "baixando",
    "search": "buscando",
    "fila": "processando a fila",
    "adicionar": "adicionando à fila",
    "add": "adicionando à fila",
    "retry": "repetindo o que faltou",
    "organize": "organizando a biblioteca",
    "rename": "organizando a biblioteca",
    "inspect": "inspecionando a biblioteca",
    "duplicates": "procurando duplicatas",
    "dups": "procurando duplicatas",
    "cleanup": "limpando a biblioteca",
    "clean": "limpando a biblioteca",
    "doctor": "verificando o programa",
    "check": "verificando o programa",
    "scan": "varrendo a biblioteca",
    "library-scan": "varrendo a biblioteca",
    "library": "processando a biblioteca",
    "lib": "processando a biblioteca",
    "tags": "atualizando tags",
    "lyrics": "buscando letras",
    "sync-favorites": "sincronizando favoritos",
    "sf": "sincronizando favoritos",
    "sync-playlist": "sincronizando playlist",
    "sp": "sincronizando playlist",
    "import-playlist": "importando playlist",
    "ip": "importando playlist",
    "export-playlist": "exportando playlist",
    "sync-db": "sincronizando o banco",
    "watch": "monitorando a pasta",
    "hooks": "executando hooks",
    "login": "fazendo login",
    "logout": "encerrando a sessão",
    "user": "consultando a conta",
    "me": "consultando a conta",
    "auth": "consultando a conta",
    "account": "consultando a conta",
    "profile": "consultando a conta",
    "info": "consultando a conta",
    "update": "verificando atualização",
    "upgrade": "verificando atualização",
    "config": "processando a configuração",
    "cfg": "processando a configuração",
    "stats": "lendo estatísticas",
    "artists": "revisando artistas",
    "artist-review": "revisando artistas",
    "completion": "gerando completions",
}

# Modos em que esperar é o desenho (usuário digitando, watch vigiando,
# download/fila com waits internos instrumentados): sem linha
# permanente de demora incomum pelo vigia do modo e sem heartbeat
# no terminal (só Atalho/banner; a árvore já mostra vida).
_AGUARDA_USUARIO = {
    "login",
    "watch",
    "config",
    "cfg",
    "interactive",
    "i",
    "fun",
    "search",
    "dl",
    "download",
    "lucky",
    "fila",
    "retry",
    "adicionar",
    "add",
}


def _configurar_demora_da_cli(argv: list[str]) -> Any:
    """Traduz a superfície da CLI para o vigia de demora (uma vez).

    ``--quiet`` cala até 60 s; JSON/``--progress-json`` não recebe texto
    (só evento estruturado em stderr); Atalho não recebe linha nenhuma
    (o batimento de 32 caracteres é a tela dele); ``--no-color``/
    ``NO_COLOR`` tiram o ANSI. Rótulo em accent, resto padrão.
    """
    from tidal_dl.auxiliares.demora import configurar_demora

    # Ambiente e flag se somam: TIDAL_DL_DEMORA=quiet|json vale mesmo
    # sem flag (a CLI não sobrescreve o modo do ambiente com False).
    modo_env = (os.environ.get("TIDAL_DL_DEMORA") or os.environ.get("ULTRA_CORE_DEMORA", "")).strip().lower()
    # No Atalho nem o evento JSON da demora sai: o resultado é só o
    # resumo total em texto puro (banner é o canal ao vivo).
    json_modo = not _atalho_pedido(argv) and (
        modo_env == "json"
        or any(
            arg in ("--json", "--progress-json", "--sincronizar-checklist")
            or arg.startswith(("--json=", "--sincronizar-checklist="))
            for arg in argv
        )
    )

    def _evento(dados: dict) -> None:
        print(json.dumps(dados, ensure_ascii=False), file=sys.stderr, flush=True)

    return configurar_demora(
        # off do ambiente vale mesmo se o vigia já nasceu ativo neste
        # processo (delegado/testes): sem isto o banner anunciava a
        # espera com TIDAL_DL_DEMORA=off (devin-ai #158).
        ativo=modo_env not in {"off", "0", "nao", "não", "false"},
        accent=getattr(ui.padrao, "accent", None),
        quiet=modo_env == "quiet" or "--quiet" in argv,
        json_modo=json_modo,
        atalho=_atalho_pedido(argv),
        cor=False if ("--no-color" in argv or "NO_COLOR" in os.environ) else None,
        eventos=_evento if json_modo else None,
    )


def _destinos_abrir_pasta(
    coletados: list[str],
    externos: list[str],
    settings: TidalDLSettings,
    *,
    sessao_ok: bool,
    pedido_rodada: bool,
    permitir_fallback: bool = False,
) -> list[str]:
    """Pastas que o ``--abrir-pasta`` abre ao fim da rodada.

    Destino EFETIVO de cada lançamento concluído (``AlbumResult.folder``
    via evento ``pastas``; delegado via JSON interno), nunca a raiz
    configurada escolhida pela flag ``--so-videos``: vídeo direto sem a
    flag mora na raiz de vídeo, álbum misto tem duas pastas,
    playlist-as-albums abre playlist e álbuns, item de fila/retry pode
    ter pasta própria -- abrir ``settings.directory`` nesses casos
    abria a pasta de músicas errada (devin-ai #158). Quem chama já
    entrega ``coletados``/``externos`` no escopo do pedido (rodada:
    todos; flag guardada/config do dono: só os daquele item).
    Deduplica, colapsa pasta dentro de outra já listada e pula pasta
    que não existe (filtro/sem vídeos: nada foi gravado ali). Sem
    destino conhecido NÃO inventa a raiz: retry sem falhos, fila
    vazia e sessão que não baixou nada não abrem pasta nenhuma. A
    única exceção é ``permitir_fallback`` (``--tag-only`` da rodada,
    que processa sem emitir lançamento): aí vale a raiz de ÁUDIO
    (tag-only só reaplica tags em música; ``--so-videos`` guardada
    ou da rodada não troca p/ a raiz de vídeos, devin-ai #158).
    """
    # Mesmo destino por symlink/caixa (Windows/macOS) abre uma vez;
    # cada pasta distinta resolve uma vez só, sem custo quadrático
    # com centenas de álbuns (devin-ai #158).
    destinos = deduplicar_pastas([*coletados, *externos], exigir_existente=True)
    if destinos or not (sessao_ok and pedido_rodada and permitir_fallback):
        return destinos
    raiz = settings.directory
    return [raiz] if raiz else []


async def async_main(argv: Optional[list[str]] = None) -> int:
    # O perfil vale para ESTA execução: restaura a variável ao sair, para
    # uma chamada seguinte no mesmo processo (testes, uso como biblioteca)
    # não herdar o --perfil da anterior. No terminal é um processo por
    # comando e nada muda.
    anterior = os.environ.get(perfil.ENV)
    # Coleta de avisos do Atalho desde já (config/login já podem avisar
    # antes de o modo completo nascer): nada intermediário atravessa
    # p/ o resultado, o relevante dobra no resumo total.
    from tidal_dl.auxiliares import atalho as _atalho_coleta

    coletando = _atalho_pedido(list(argv) if argv is not None else sys.argv[1:])
    if coletando:
        _atalho_coleta.iniciar_coleta()
    try:
        return await _async_main_com_demora(argv)
    finally:
        if coletando:
            _atalho_coleta.encerrar_coleta()
        if anterior is None:
            os.environ.pop(perfil.ENV, None)
        else:
            os.environ[perfil.ENV] = anterior


def _startup_timing(stage: str, started: Optional[float] = None) -> None:
    """Métricas de inicialização só quando pedidas (TIDAL_DL_STARTUP_TIMING=1).

    Mesmo nome/semântica do QOBUZ_DL_STARTUP_TIMING do qobuz-dl-ultra.
    Nunca registra credenciais.
    """
    if os.environ.get("TIDAL_DL_STARTUP_TIMING", "").strip().lower() not in {
        "1",
        "true",
        "yes",
        "on",
    }:
        return
    import time as _time

    elapsed = _time.perf_counter() - started if started is not None else None
    if elapsed is None:
        logging.getLogger(__name__).warning("[startup-timing] %s", stage)
    else:
        logging.getLogger(__name__).warning("[startup-timing] %s: %.3fs", stage, elapsed)


async def _async_main_com_demora(argv: Optional[list[str]] = None) -> int:
    """Entrada com aviso de demora em todos os modos relevantes.

    O vigia do modo cobre o despacho inteiro (organize, inspect,
    duplicates, cleanup, doctor, tags, lyrics, sync, watch, hooks,
    login, fila, retry, download...); os waits conhecidos de dentro
    (retry/429, letras, capa, MusicBrainz, travas) instrumentam os
    próprios pontos e agregam no mesmo aviso. Resumo de esperas
    >= 30 s sai no fim, mesmo com ``SystemExit`` do comando.
    """
    from tidal_dl.auxiliares.demora import vigia_padrao, vigiar_async

    argv_lista = list(argv) if argv is not None else list(sys.argv[1:])
    _configurar_demora_da_cli(argv_lista)
    comando = _find_command(argv_lista) or "dl"
    operacao = _OPERACOES_DEMORA.get(comando, "processando")
    # sync-favorites --every: a pausa entre rodadas é o desenho do
    # modo; o vigia do comando não gera permanente por ela (a espera
    # conhecida interna mostra a contagem).
    aguardando = comando in _AGUARDA_USUARIO or (
        comando in ("sync-favorites", "sf")
        and any(arg == "--every" or arg.startswith("--every=") for arg in argv_lista)
    )
    try:
        async with vigiar_async(
            operacao,
            servico="Tidal" if comando in ("dl", "download", "fun", "lucky") else "",
            motivo="usuario" if aguardando else "processando",
            aguardando_usuario=aguardando,
        ):
            return await _async_main(argv)
    finally:
        vigia_padrao().emitir_resumo()


async def _async_main(argv: Optional[list[str]] = None) -> int:
    import time as _time

    _inicio = _time.perf_counter()
    # Perfil de conta: já foi lido na importação (tidal_dl/__init__.py);
    # repetir aqui cobre quem chama async_main(argv) direto e transforma
    # nome inválido em erro limpo (código 2), sem cair no perfil padrão.
    argv_lista = list(argv) if argv is not None else sys.argv[1:]
    try:
        perfil.preparar(argv_lista)
    except perfil.PerfilErro as exc:
        ui.error(f"Erro: {exc}")
        return 2
    # `adicionar`/`fila adicionar`: flags de download depois do link são
    # guardadas no item, não erro do argparse (ver _normalizar_adicionar).
    argv_lista = _normalizar_adicionar(argv_lista)
    if argv is None:
        sys.argv = [sys.argv[0], *argv_lista]
    _partida_antecipada(argv_lista)
    parser = build_parser()
    args = parser.parse_args(argv_lista)
    from tidal_dl.auxiliares import atalho as _atalho

    modo_atalho = _atalho.aplicavel(args)  # --atalho ou TIDAL_DL_ATALHO=1
    if modo_atalho and not getattr(args, "dry_run", False) and not getattr(args, "simular", False):
        # Avisa o iOS desde já (o login pode demorar e o Long Command é
        # cancelado se ficar muito tempo sem progresso); o `--atalho` na linha
        # de comando já ligou isto na importação do pacote. Dry-run/
        # simulação detectável aqui não abre banner (resumo preservado,
        # sem telas); se a partida já abriu, o fechamento final manda
        # o --done exatamente uma vez.
        from tidal_dl.auxiliares import _partida

        _partida.ligar()
        _partida.fase("preparando")
        _partida.iniciar_batimento()
    # `adicionar`/`fila` leve com --atalho não liga o banner, mas o
    # resultado continua sendo só a confirmação em texto puro: sem
    # cor/progresso/log intermediário antes dela.
    atalho_saida = modo_atalho or _atalho.ligado(args)
    ui.configure(
        quiet=args.quiet or atalho_saida,
        verbose=args.verbose,
        color=False if args.no_color or atalho_saida else None,
    )
    from tidal_dl.cli.commands import normalizar_ui

    _densidade, _layout = normalizar_ui(getattr(args, "ui", None), getattr(args, "interactive_layout", None))
    if _densidade:
        ui.configure(ui_mode=_densidade)
    if _layout:
        ui.configure(layout_interativo=_layout)
        args.interactive_layout = _layout
    nivel_log = getattr(args, "log_level", None)
    ui.install_logging(level=getattr(logging, nivel_log) if nivel_log else None, atalho=atalho_saida)

    command = args.command
    if command in ("help", "ajuda"):
        # Ajuda sem login/config pesada: sem alvo, a home; com alvo
        # (comando ou alias), o painel dele; alvo desconhecido é erro
        # limpo (código 2) listando os comandos, sem traceback.
        import argparse as _argparse

        sub = next(
            (a for a in parser._actions if isinstance(a, _argparse._SubParsersAction)),
            None,
        )
        alvo = getattr(args, "alvo", None)
        if not alvo:
            parser.print_help()
            return 0
        destino = sub.choices.get(alvo) if sub is not None else None
        if destino is None:
            nomes = [escolha.dest for escolha in sub._choices_actions] if sub else []
            ui.error(f"comando inválido: '{alvo}'")
            if nomes:
                ui.detail("Comandos: " + ", ".join(nomes))
            ui.detail("Ajuda de um comando: tidal-dl help COMANDO")
            return 2
        destino.print_help()
        return 0
    paths = get_config_paths()
    _startup_timing("parser e caminhos prontos", _inicio)

    # Fila sem baixar e `config perfis`: só mexem na pasta da fila/do
    # perfil, sem login, sem assistente de primeira execução e sem ler o
    # config.ini (o Atalho rápido tem que funcionar mesmo com config
    # quebrado ou perfil novo ainda sem config). A porta top-level
    # `adicionar` é o `fila adicionar` (mesma fila, mesma confirmação).
    if command in ("adicionar", "add") or (
        command == "fila" and getattr(args, "action", "listar") not in ("baixar", "retry")
    ):
        from tidal_dl.auxiliares import fila as _fila

        acao_fila = "adicionar" if command in ("adicionar", "add") else getattr(args, "action", "listar")
        simular_adicionar = acao_fila in ("adicionar", "add") and bool(getattr(args, "simular", False))
        proxy_explicito = getattr(args, "proxy", None)
        if proxy_explicito and not simular_adicionar:
            # O nome do link consulta a API: --proxy explícito vale aqui
            # (sem ele, o proxy do perfil do item vale no opener local da
            # fila). Inválido é uso errado, sem adicionar. O ambiente é
            # restaurado no fim (chamada seguinte no mesmo processo não
            # herda o proxy desta).
            try:
                proxy_limpo = validar_proxy(proxy_explicito)
            except NetworkError as exc:
                ui.error(f"Erro: {exc}")
                return 2
            anterior_proxy = os.environ.get("TIDAL_DL_PROXY")
            os.environ["TIDAL_DL_PROXY"] = proxy_limpo or "off"
            try:
                return _fila.executar(
                    acao_fila,
                    getattr(args, "items", []),
                    _fila.Fila(),
                    perfil=getattr(args, "perfil", None),
                    flags=_FLAGS_GUARDADAS_ADICIONAR,
                    simular=simular_adicionar,
                )
            finally:
                if anterior_proxy is None:
                    os.environ.pop("TIDAL_DL_PROXY", None)
                else:
                    os.environ["TIDAL_DL_PROXY"] = anterior_proxy
        return _fila.executar(
            acao_fila,
            getattr(args, "items", []),
            _fila.Fila(),
            perfil=getattr(args, "perfil", None),
            flags=_FLAGS_GUARDADAS_ADICIONAR,
            simular=simular_adicionar,
        )
    if getattr(args, "simular", False) and (
        command == "retry" or (command == "fila" and getattr(args, "action", "") == "retry")
    ):
        # Simulação é só leitura da fila: sem login, sem config, sem mexer.
        from tidal_dl.auxiliares import fila as _fila

        if command == "retry":
            alvo = getattr(args, "DIR", None)
            if alvo and not str(alvo).isdigit():
                ui.warn("Uso: tidal-dl retry [N] [--atalho] [--simular] (PASTA é da sentinela)")
                return 2
            itens = [str(alvo)] if alvo else []
        else:
            itens = [str(i) for i in getattr(args, "items", [])]
        from tidal_dl.auxiliares import _partida

        _partida.parar()
        return _fila.executar("retry", [*itens, "--simular"], _fila.Fila())
    if command in ("config", "cfg") and getattr(args, "acao", None) == "perfis":
        return _listar_perfis(paths["config_file"], bool(getattr(args, "json", False)))

    # `-r`/`--reset`: (re)cria o config.ini pelo assistente e sai. Também roda
    # sozinho na primeira vez (config.ini ainda não existe) -- a MENOS que
    # `-r`/`--reset` já tenha sido pedido explicitamente, para não rodar 2x.
    # `-sc`/`--show-config`: mostra a configuração e sai (igual ao qobuz),
    # sem assistente de primeira execução.
    if getattr(args, "show_config", False):
        try:
            settings = TidalDLSettings.from_config(paths["config_file"], persistir=False)
        except ConfigError as exc:
            ui.warn(f"{exc} -- mostrando os padrões.")
            settings = TidalDLSettings()
        if settings.accent_color:
            ui.configure(accent=settings.accent_color)
        return _config_show(paths["config_file"], settings)

    # Primeira vez = sem config.ini OU assistente interrompido no meio
    # (marca de retomada: cor/login já feitos não se repetem).
    first_run = not os.path.isfile(paths["config_file"]) or bool(
        assistente.etapa_pendente(paths["config_file"])
    )
    # Comandos de leitura/manutenção não disparam o assistente de primeira
    # vez: `config path/get`, `completion`, `update` e `doctor` têm que
    # funcionar (e ser scriptáveis) antes de existir config.ini.
    # `logout` também: apagar o login tem que funcionar sem config (e com
    # ele quebrado), como no qobuz-dl-ultra.
    # `login` idem: ele já é a etapa 2 do assistente. Sem a isenção, um
    # perfil novo com `login --device` caía no assistente (Enter = PKCE,
    # ignorando o --device) e, ao fim dele, o login rodava de novo por
    # cima. Explícito vai direto ao método pedido; sem flag, o menu
    # servidor × QR aparece aqui mesmo. Perfil novo que só logou fica
    # marcado para retomar o assistente da etapa 3, sem repetir login.
    # Fila única idem: `fila baixar`/`dl @fila` chega ao consumidor com os
    # padrões do perfil -- fila só do outro programa não pode parar no
    # assistente do Tidal (Atalho sem entrada interativa).
    from tidal_dl.auxiliares import fila as _fila_assistente

    # Delegado de um item (flags guardadas/perfil): quem consome já
    # decidiu baixar; configuração pendente na etapa 3 não pode abrir
    # o assistente interativo no meio da fila/Atalho.
    delegado_fila = os.environ.get(_fila_assistente.ENV_DELEGADO) == "1" or bool(
        os.environ.get(_fila_assistente.ENV_SESSAO)
    )
    fluxo_fila = (
        command == "fila"
        or (command == "dl" and _fila_assistente.TOKEN in _expand_sources(getattr(args, "SOURCE", [])))
        or _retry_e_da_fila(command, args)
    )
    if (
        fluxo_fila
        and not delegado_fila
        and first_run
        and sys.stdin.isatty()
        and not modo_atalho
        and not getattr(args, "dry_run", False)
    ):
        # Mas fila com item nativo deste perfil, em terminal interativo,
        # merece o assistente (login) antes de marcar o item como falho.
        # Atalho (flag, TIDAL_DL_ATALHO ou sessão externa) nunca espera
        # respostas, e simulação não grava config.ini pelo assistente.
        fontes = _expand_sources(getattr(args, "SOURCE", []) or getattr(args, "items", []))
        perfil_ativo = perfil.nome_ativo() or ""
        if _retry_e_da_fila(command, args):
            # Retry só tenta os falhos selecionados: pendente Tidal na
            # fila não abre o assistente p/ retry de item do Qobuz.
            alvo = getattr(args, "DIR", None) or (
                (getattr(args, "items", []) or [None])[0] if command == "fila" else None
            )
            somente = int(alvo) if alvo and str(alvo).isdigit() else None
            selecionados, _total = _fila_assistente.selecionar_falhos(
                _fila_assistente.Fila(), somente, simular=True
            )
            precisa_local = any(
                item.dono == "tidal" and item.perfil == perfil_ativo for _pos, item in selecionados
            )
        else:
            precisa_local = any(
                _fila_assistente.programa_do_link(f) == "tidal" for f in fontes if f != _fila_assistente.TOKEN
            ) or any(
                item.dono == "tidal" and item.perfil == perfil_ativo
                for item in _fila_assistente.Fila().pendentes()
            )
        fluxo_fila = not precisa_local
    sem_assistente = (
        delegado_fila
        or fluxo_fila
        or modo_atalho
        or command
        in (
            "config",
            "cfg",
            "completion",
            "hooks",
            "update",
            "upgrade",
            "doctor",
            "check",
            "login",
            "logout",
        )
    )
    if getattr(args, "reset", False) or (
        first_run and not sem_assistente and (command or sys.stdin.isatty())
    ):
        import argparse as _argparse

        rc = await cmd_config(_argparse.Namespace(show=False, acao="reset", yes=True), paths)
        if getattr(args, "reset", False):
            if rc == 0 and not assistente.etapa_pendente(paths["config_file"]):
                from tidal_dl.ui.welcome import print_welcome

                try:
                    settings = TidalDLSettings.from_config(paths["config_file"])
                except ConfigError:
                    settings = TidalDLSettings()
                if settings.accent_color:
                    ui.configure(accent=settings.accent_color)
                ui.blank()
                print_welcome(parser, paths, settings)
            return rc
        if rc != 0 or assistente.etapa_pendente(paths["config_file"]):
            # Interrompido (ou resumo recusado): não segue para o comando
            # pedido -- ele falharia por falta de login/configuração.
            return rc or 130

    # `-p`/`--purge`: apaga o banco de downloads-já-feitos e sai (sem pedir
    # confirmação, igual ao qobuz-dl-ultra -- é reversível, só perde o dedup).
    if getattr(args, "purge", False):
        try:
            await executores.rodar("escrita", os.remove, paths["tidal_db"])
            ui.ok("O banco de dados de downloads foi apagado.")
        except FileNotFoundError:
            ui.info("Não havia banco de dados para apagar.")
        return 0

    # Flags legadas `--sync-db [PASTA]`/`--find-duplicates [PASTA]`/
    # `--watch [PASTA]`: o mesmo que os subcomandos, quando há um (igual
    # ao qobuz, a flag manda sobre o subcomando).
    for flag, comando in (("sync_db", "sync-db"), ("find_duplicates", "find-duplicates"), ("watch", "watch")):
        valor = getattr(args, flag, None)
        if valor:
            command = comando
            args.command = comando
            args.DIR = None if valor == "DEFAULT" else valor
            break

    if not command:
        from tidal_dl.ui.welcome import print_welcome

        try:
            settings = TidalDLSettings.from_config(paths["config_file"], persistir=False)
        except ConfigError:
            settings = TidalDLSettings()
        if settings.accent_color:
            ui.configure(accent=settings.accent_color)
        print_welcome(parser, paths, settings)
        return 0

    try:
        if command in OFFLINE or command == "login":
            # from_config mesmo sem config.ini (perfil/instalação nova):
            # ele devolve os padrões já com o ambiente aplicado -- sem
            # isso o login ignorava TIDAL_DL_DISABLE_KEYRING=1, salvava
            # no cofre e o download pós-assistente não achava a sessão.
            # Simulação/diagnóstico/leitura não gravam nada, nem a
            # autocorreção de container iOS antigo (ver
            # _persistir_offline); ela vale só em memória nesses.
            settings = TidalDLSettings.from_config(
                paths["config_file"], persistir=_persistir_offline(command, args)
            )
            # Sem validate(): comando offline (doctor!) roda mesmo com
            # config quebrado -- só o que afeta a tela é aplicado aqui.
            if getattr(args, "proxy", None):
                settings.proxy_cli = args.proxy
            try:
                aplicar_proxy_ambiente(settings)
            except NetworkError:
                # doctor/config/logout/completion rodam mesmo com o proxy
                # do config quebrado; quem usa rede recebe o erro claro.
                if command not in (
                    "doctor",
                    "check",
                    "config",
                    "logout",
                    "completion",
                    "hooks",
                    "stats",
                ):
                    raise
            if getattr(args, "interactive_layout", None):
                settings.interactive_layout = args.interactive_layout
            if getattr(args, "ffmpeg_location", None):
                settings.ffmpeg_location = args.ffmpeg_location
            if settings.accent_color:
                ui.configure(accent=settings.accent_color)
            ui.configure(layout_interativo=settings.interactive_layout)
            kind = OFFLINE.get(command, "login")
            from tidal_dl.auxiliares import doctor

            directory = os.path.expanduser(
                doctor.resolve_directory(paths["config_file"]) or settings.directory
            )
            if kind == "login":
                return await cmd_login(args, settings, paths)
            if kind == "logout":
                return cmd_logout(paths, settings)
            if kind == "stats":
                return cmd_stats(
                    paths,
                    artistas=bool(getattr(args, "artistas", False)),
                    como_json=bool(getattr(args, "json", False)),
                )
            if kind == "config":
                rc = await cmd_config(args, paths)
                if (
                    rc == 0
                    and getattr(args, "acao", None) == "reset"
                    and not assistente.etapa_pendente(paths["config_file"])
                ):
                    from tidal_dl.ui.welcome import print_welcome

                    try:
                        st_pos = TidalDLSettings.from_config(paths["config_file"])
                    except ConfigError:
                        st_pos = TidalDLSettings()
                    if st_pos.accent_color:
                        ui.configure(accent=st_pos.accent_color)
                    ui.blank()
                    print_welcome(parser, paths, st_pos)
                return rc
            if kind == "completion":
                from tidal_dl.auxiliares.completion import gerar_completion

                ui.emit_always(gerar_completion(parser, args.shell), end="")
                return 0
            if kind == "hooks":
                from tidal_dl.compatibilidade.plataforma import exemplos_hooks

                ui.emit_always(exemplos_hooks())
                return 0
            if kind == "update":
                from tidal_dl.auxiliares.atualizacao import cmd_update

                return cmd_update(args)
            if kind == "lyrics":
                if getattr(args, "lyrics_watch", False):
                    from tidal_dl.auxiliares.watcher import cmd_watch

                    api, http = await _api_retro(args, settings, paths)
                    try:
                        return await cmd_watch(
                            args, directory=directory, settings=settings, api=api, http=http
                        )
                    finally:
                        if http is not None:
                            await http.aclose()
                from tidal_dl.letras.lyrics_cmd import cmd_lyrics

                api, http = await _api_retro(args, settings, paths)
                try:
                    return await cmd_lyrics(
                        args,
                        directory=directory,
                        settings=settings,
                        api=api,
                        journal_base=paths["config_path"],
                    )
                finally:
                    if http is not None:
                        await http.aclose()
            if kind == "inspect":
                from tidal_dl.auxiliares.inspect_cmd import cmd_inspect

                # `inspect --comparar` confere contra o Tidal quando há login
                # (como o qobuz autentica no --comparar); sem login, degrada
                # para a simulação offline do `tags`, sem travar o comando.
                # O resto do inspect é todo local e não autentica.
                if getattr(args, "comparar", False):
                    tidal = TidalDL(settings, paths=paths)
                    try:
                        await tidal.initialize()
                    except AuthenticationError:
                        return await cmd_inspect(
                            args, directory=directory, ffmpeg_location=settings.ffmpeg_location
                        )
                    try:
                        return await cmd_inspect(
                            args, directory=directory, api=tidal.api, ffmpeg_location=settings.ffmpeg_location
                        )
                    finally:
                        await tidal.aclose()
                return await cmd_inspect(args, directory=directory, ffmpeg_location=settings.ffmpeg_location)
            if kind == "tags":
                from tidal_dl.tags.tags_cmd import cmd_tags

                api, http = await _api_retro(args, settings, paths)
                try:
                    return await cmd_tags(
                        args,
                        directory=directory,
                        settings=settings,
                        api=api,
                        journal_base=paths["config_path"],
                    )
                finally:
                    if http is not None:
                        await http.aclose()
            if kind == "duplicates":
                from tidal_dl.biblioteca.duplicates_cmd import cmd_duplicates

                return await cmd_duplicates(
                    args,
                    directory=getattr(args, "DIR", None) or directory,
                    db_path=paths["tidal_db"],
                )
            if kind == "find-duplicates":
                from tidal_dl.biblioteca.duplicates_cmd import cmd_find_duplicates

                return await cmd_find_duplicates(getattr(args, "DIR", None) or directory)
            if kind == "cleanup":
                from tidal_dl.biblioteca.library_cleanup import cmd_cleanup

                return await cmd_cleanup(
                    args, directory=getattr(args, "DIR", None) or directory, settings=settings
                )
            if kind == "organize":
                from tidal_dl.biblioteca.library_organizer import cmd_organize

                return await cmd_organize(
                    args,
                    directory=directory,
                    journal_base=paths["config_path"],
                    folder_format=getattr(args, "folder_format", None) or settings.folder_format,
                    track_format=getattr(args, "track_format", None) or settings.track_format,
                    artists_with_comma=nomes_com_virgula(settings),
                    video_directory=settings.video_directory,
                    db_path=paths["tidal_db"],
                )
            if kind in ("artists", "sync-db", "watch"):
                # API sob demanda: só cria TidalDL (e exige login) se o
                # comando realmente precisar dela.
                _tidal: list = []

                async def obter_api():
                    if not _tidal:
                        tidal = TidalDL(settings, paths=paths)
                        await tidal.initialize()
                        _tidal.append(tidal)
                    return _tidal[0].api

                try:
                    if kind == "artists":
                        from tidal_dl.biblioteca.artist_review import cmd_artist_review

                        return await cmd_artist_review(
                            args,
                            obter_api=obter_api,
                            library_db=paths["library_db"],
                            config_dir=paths["config_path"],
                        )
                    if kind == "sync-db":
                        from tidal_dl.biblioteca.sync_db import cmd_sync_db

                        return await cmd_sync_db(
                            args,
                            directory=directory,
                            db_path=paths["tidal_db"],
                            obter_api=obter_api,
                        )
                    from tidal_dl.auxiliares.watcher import cmd_watch

                    api, http = await _api_retro(args, settings, paths)
                    try:
                        return await cmd_watch(
                            args, directory=directory, settings=settings, api=api, http=http
                        )
                    finally:
                        if http is not None:
                            await http.aclose()
                finally:
                    for tidal in _tidal:
                        await tidal.aclose()
            from tidal_dl.biblioteca.library_cmd import cmd_library, cmd_scan

            if kind == "doctor":
                # Gatilho da lixeira do iOS: doctor varre (1x/24h) e
                # --fix força sem throttle; --json não recebe linha
                # solta, o resultado vai no objeto `trash`.
                resultado_lixeira = await _gatilho_lixeira(
                    args, settings, forcar=bool(getattr(args, "fix", False))
                )
                fixes = []
                if getattr(args, "fix", False):
                    fixes = doctor.apply_fixes(
                        config_file=paths["config_file"],
                        directory=directory,
                        credentials_file=paths["credentials_file"],
                        lixeira_resultado=resultado_lixeira,
                        settings=settings,
                    )
                results = doctor.run_checks(
                    config_file=paths["config_file"],
                    downloads_db=paths["tidal_db"],
                    library_db=paths["library_db"],
                    directory=directory,
                    credentials_file=paths["credentials_file"],
                    use_keyring=not settings.disable_keyring,
                    completo=bool(getattr(args, "completo", False)),
                    fila_dir=paths.get("fila_dir"),
                    ffmpeg_location=settings.ffmpeg_location,
                    lixeira_resultado=resultado_lixeira,
                    settings=settings,
                )
                if getattr(args, "json", False):
                    saida = {
                        "verificacoes": doctor.to_json(results),
                        "trash": doctor.trash_json(resultado_lixeira, settings),
                    }
                    if getattr(args, "fix", False):
                        saida["correcoes"] = [vars(f) for f in fixes]
                    print(json.dumps(saida, ensure_ascii=False, indent=2), flush=True)
                    return 1 if any(r.level == doctor.FAIL for r in results) else 0
                codigo = doctor.render(results)
                if getattr(args, "fix", False):
                    doctor.render_fixes(fixes)
                return codigo
            if not settings.write_sentinel:
                args.no_sentinel = True
            if kind == "scan":
                return await cmd_scan(
                    args,
                    directory=directory,
                    quality=settings.quality,
                    downloads_db=None if settings.no_database else paths["tidal_db"],
                )
            return await cmd_library(args, directory=directory)

        settings = _load_settings(paths, args)
        aplicar_proxy_ambiente(settings)
        if settings.accent_color:
            ui.configure(accent=settings.accent_color)
        ui.configure(layout_interativo=settings.interactive_layout)
        if command in ("user", "me", "auth", "account", "profile", "info"):
            return await run_online(command, args, settings, paths)
        if command in DOWNLOAD_CMDS:
            # Hooks (hooks.py): None (e custo zero) quando nada foi
            # configurado. Falha de hook nunca derruba o download.
            import configparser

            from tidal_dl import __version__ as _versao_pacote
            from tidal_dl.auxiliares import hooks as _hooks
            from tidal_dl.configuracao.settings import SECTION

            cfg_hooks = configparser.ConfigParser(interpolation=None)
            cfg_hooks.read(paths["config_file"], encoding="utf-8")
            secao_hooks = SECTION if cfg_hooks.has_section(SECTION) else "DEFAULT"
            if modo_atalho:
                # Resultado do Atalho é só texto puro: JSON de progresso e
                # NDJSON no stderr (flag ou config) ficam desligados nesta
                # rodada; o JSON interno do delegado é canal capturado.
                settings.progress_json = False
            automacao = _hooks.preparar(args, cfg_hooks, secao_hooks, _versao_pacote, sem_stderr=modo_atalho)
            # Modo Atalho do iOS (--atalho): banner de progresso + resumo
            # em texto puro (None, e custo zero, quando desligado).
            from tidal_dl.auxiliares import _partida
            from tidal_dl.auxiliares import atalho as _atalho

            modo = _atalho.preparar(args, _versao_pacote, automacao_ativa=automacao is not None)
            if modo is not None:
                modo.concorrencia = max(1, int(getattr(settings, "max_workers", 1) or 1))
                # Pedido efetivo de abrir (flag ou config deste
                # perfil) atravessa no JSON interno: delegado em
                # sessão externa não abre, o pai abre só este item.
                modo.pedido_abrir_pasta = bool(getattr(settings, "abrir_pasta", False))
                if getattr(settings, "tag_only", False) and not getattr(settings, "dry_run", False):
                    # Tag-only não emite lançamento: a raiz de ÁUDIO
                    # deste perfil é o destino que o pai deve abrir
                    # (só reaplica tags em música já baixada;
                    # --so-videos não troca p/ vídeos, devin-ai #158).
                    raiz_tag = settings.directory
                    modo.pastas_sem_lancamento = [raiz_tag] if raiz_tag else []
            _partida.parar()  # o modo completo assume o banner (ou não há banner)
            # Destinos efetivos da rodada p/ o ``--abrir-pasta``: coletor
            # leve dos concluídos nativos (``pastas`` do evento); item
            # delegado registra os dele via JSON interno. Delegado não
            # limpa o registro do pai; em sessão externa do Atalho quem
            # abre é o pai (uma vez, antes do resumo final).
            from tidal_dl.auxiliares import events as _events_destinos
            from tidal_dl.auxiliares.fila import ENV_DELEGADO as _ENV_DELEGADO

            _delegado_fila = os.environ.get(_ENV_DELEGADO) == "1"
            if not _delegado_fila:
                _atalho.limpar_destinos_externos()
            _destinos_coletados: list[str] = []

            def _coletar_destino(ev: dict) -> None:
                if ev.get("evento") != "lancamento_concluido":
                    return
                pastas = ev.get("pastas")
                if isinstance(pastas, (list, tuple)) and pastas:
                    _destinos_coletados.extend(str(p) for p in pastas if p)
                elif ev.get("pasta"):
                    _destinos_coletados.append(str(ev["pasta"]))

            _events_destinos.assinar(_coletar_destino)
            sessao_ok = False
            interrompida = False
            try:
                # Lixeira do iOS no início do download (direto, fila,
                # retry e delegado -- o delegado chega como `dl`):
                # 1x/24h, sem linha em quiet/json/atalho/progress_json
                # e sem apagar em --dry-run. Fora do iOS, no-op.
                if command in ("dl", "retry") or (
                    command == "fila" and getattr(args, "action", "listar") in ("baixar", "retry")
                ):
                    await _gatilho_lixeira(args, settings)
                codigo = await run_online(command, args, settings, paths)
                sessao_ok = codigo == 0
                if modo is not None and codigo == 1 and modo.processou():
                    # Como no qobuz: download que rodou e terminou sai 0
                    # mesmo com falhas (o resumo/JSON diz o que falhou; um
                    # código != 0 faria o iOS mostrar erro em vez do
                    # resumo). Sem o modo atalho, o `dl` continua saindo 1.
                    # O código de saída especial NÃO vira resultado:
                    # ``sessao_ok`` fica False p/ o resumo/JSON (e
                    # hooks/notificação) dizerem a falha real -- antes
                    # ele virava True e a discografia delegada com
                    # álbum falho sem evento fechava sucesso na fila,
                    # que removia o link sem retry (devin-ai #158).
                    return 0
                return codigo
            except (KeyboardInterrupt, asyncio.CancelledError):
                interrompida = True
                raise
            except TidalDLException as exc:
                # Auth/rede/API ao buscar o link (download_urls): o
                # motivo entra no resumo/JSON ANTES de fechar a sessão
                # -- antes ele só aparecia depois, suprimido pelo
                # resumo já emitido, e o Atalho via falha sem motivo
                # (devin-ai #158). Fora do Atalho, sobe como sempre.
                if modo is None:
                    raise
                prefixo = "Falha de rede: " if isinstance(exc, NetworkError) else ""
                modo.registrar_erro_fatal(f"{prefixo}{exc}")
                sessao_ok = False
                if isinstance(exc, ConfigError):
                    raise  # código 2 de sempre, mas com motivo no resumo
                # Rodou (ou é delegado da fila): sai 0 e o resumo/JSON
                # diz o que falhou, como no codigo == 1 acima.
                return 0 if modo.processou() else 1
            except Exception as exc:
                # Mesma classe: inesperado também não deixa o resumo
                # sem motivo (a exceção sobe p/ a última rede do main).
                if modo is not None:
                    modo.registrar_erro_fatal(f"Erro inesperado: {exc}")
                    sessao_ok = False
                raise
            finally:
                await _hooks.encerrar(automacao, sessao_ok, interrompida)
                if not interrompida and not getattr(settings, "dry_run", False):
                    from tidal_dl.compatibilidade import plataforma as _ponte

                    # Notificação do sistema: só com opt-in explícito
                    # (config notificar = true ou --notificar).
                    _ponte.notificar(
                        "tidal-dl",
                        "Download concluído." if sessao_ok else "Download terminou com problemas.",
                        habilitado=bool(getattr(settings, "notificar", False)),
                    )
                    # --abrir-pasta vale também no Atalho, e ANTES do
                    # resumo: a falha dobra nele como aviso e nada sai
                    # depois do resumo (devin-ai #158). Abre o destino
                    # EFETIVO de cada lançamento (vídeo direto sem
                    # --so-videos mora na raiz de vídeo; misto abre as
                    # duas pastas; playlist-as-albums abre playlist e
                    # álbuns; fila/retry idem, nativo e delegado),
                    # nunca a raiz escolhida pela flag. Delegado em
                    # sessão externa não abre: o pai abre no fim, uma
                    # vez e deduplicado. Escopo do pedido: rodada
                    # (flag/config deste perfil) abre todos os itens;
                    # flag guardada/config do dono abre SÓ as pastas
                    # daquele item -- nativo e outros delegados da
                    # mesma fila/retry não abrem junto. Sem destino
                    # conhecido (retry sem falhos, fila vazia) não
                    # abre raiz nenhuma; só o --tag-only da rodada,
                    # que processa sem emitir lançamento, usa a raiz.
                    (
                        _externos,
                        _externos_abrir,
                        _sem_pasta,
                        _sem_pasta_abrir,
                    ) = _atalho.destinos_externos()
                    _pedido_rodada = bool(getattr(settings, "abrir_pasta", False))
                    _pedido_item = bool(_externos_abrir or _sem_pasta_abrir)
                    if (_pedido_rodada or _pedido_item) and not (modo is not None and modo.sessao_externa):
                        _coletados_escopo = _destinos_coletados if _pedido_rodada else []
                        _externos_escopo = _externos if _pedido_rodada else _externos_abrir
                        _delegado_sem_pasta = _sem_pasta if _pedido_rodada else _sem_pasta_abrir
                        _destinos = _destinos_abrir_pasta(
                            _coletados_escopo,
                            _externos_escopo,
                            settings,
                            sessao_ok=sessao_ok,
                            pedido_rodada=_pedido_rodada,
                            permitir_fallback=bool(getattr(settings, "tag_only", False))
                            and not _delegado_sem_pasta,
                        )
                        if _delegado_sem_pasta and sessao_ok:
                            # Mesmo abrindo outros destinos: o item
                            # delegado que baixou sem informar a pasta
                            # não some em silêncio nem vira a raiz.
                            ui.warn("Não abri a pasta do delegado: dono sem destino informado.")
                        _falharam = [destino for destino in _destinos if not _ponte.abrir_pasta(destino)]
                        if len(_falharam) == 1:
                            ui.warn(f"Não abri a pasta {_falharam[0]} aqui; caminho acima.")
                        elif _falharam:
                            ui.warn("Não abri as pastas " + "; ".join(_falharam) + " aqui; caminhos acima.")
                _events_destinos.desassinar(_coletar_destino)
                await _atalho.encerrar(modo, sessao_ok, interrompida)
    except ConfigError as exc:
        ui.error(f"Configuração inválida: {exc}")
        return 2
    except AuthenticationError as exc:
        ui.error(str(exc))
        return 1
    except NetworkError as exc:
        ui.error(f"Falha de rede: {exc}")
        return 1
    except TidalDLException as exc:
        ui.error(str(exc))
        return 1
    parser.print_help()
    return 2


def _armar_saida_do_atalho(codigo: int) -> None:
    """Modo Atalho: se o Python não sair sozinho, sai à força (não fica no a-Shell)."""
    from tidal_dl.auxiliares import vigia

    if vigia.limite_do_ambiente() > 0 and _atalho_pedido(sys.argv[1:]):
        vigia.armar_saida(codigo)


class _EncerramentoPorSinal(Exception):
    """SIGTERM recebido: sai 143 (128+15), sem traceback."""

    def __init__(self, sinal: int) -> None:
        super().__init__(sinal)
        self.sinal = sinal


def main() -> None:
    # UTF-8 nos fluxos + VT no Windows antes de qualquer saída: o CMD
    # em cp1252 derrubava o comando no primeiro ✔/acento.
    from tidal_dl.compatibilidade.plataforma import preparar_terminal, sinais_encerramento

    preparar_terminal()
    from tidal_dl.auxiliares import atalho as _atalho_main

    _atalho_main.esquecer_resumo_emitido()
    codigo = 0
    try:
        # SIGTERM (kill, systemd, fechar o Termux) encerra limpo com
        # 143; SIGINT continua o KeyboardInterrupt de sempre (130).
        import signal as _signal

        def _ao_sinal(numero: int) -> None:
            raise _EncerramentoPorSinal(numero)

        with sinais_encerramento(_ao_sinal, sinais=[_signal.SIGTERM]):
            codigo = asyncio.run(async_main())
    except _EncerramentoPorSinal:
        # Resumo do Atalho já saiu: nada depois dele no resultado.
        from tidal_dl.auxiliares import atalho as _atalho_main

        if not _atalho_main.resumo_emitido():
            ui.warn("\nEncerrado (SIGTERM). Rode o mesmo comando de novo para retomar.")
        codigo = 143
    except KeyboardInterrupt:
        from tidal_dl.auxiliares import atalho as _atalho_main

        if not _atalho_main.resumo_emitido():
            ui.warn("\nInterrompido. Rode o mesmo comando de novo para retomar.")
        # No modo Atalho, interromper sai 1 (como no qobuz); fora dele, 130.
        codigo = 1 if _atalho_pedido(sys.argv[1:]) else 130
    except asyncio.CancelledError:
        # O vigia cancelou um download travado (o resumo já saiu): sai 1,
        # sem traceback, como no qobuz. Cancelamento sem modo atalho sobe.
        if not _atalho_pedido(sys.argv[1:]):
            raise
        codigo = 1
    except Exception as exc:
        # Última rede: exceção inesperada vira mensagem limpa + código 1,
        # nunca traceback cru no terminal (o detalhe vai p/ o log, que só
        # aparece com -v/--log-level DEBUG).
        logging.getLogger(__name__).debug("Erro inesperado", exc_info=True)
        from tidal_dl.auxiliares import atalho as _atalho_main

        if not _atalho_main.resumo_emitido():
            ui.error(f"Erro inesperado: {exc}")
        codigo = 1
    finally:
        # Erro inicial depois da partida fecha o banner (idempotente;
        # delegado com canal/SEM_DONE não fecha no meio da rodada).
        from tidal_dl.auxiliares import _partida as _partida_main

        _partida_main.fechar()
        _armar_saida_do_atalho(codigo)
    sys.exit(codigo)


if __name__ == "__main__":
    main()
