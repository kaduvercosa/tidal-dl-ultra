"""Ponto de entrada do tidal-dl-ultra (``tidal-dl``).

Comandos que NÃO precisam de login (doctor, scan, library, stats, lyrics,
inspect, tags, duplicates, cleanup, organize, config, fila sem baixar,
logout) rodam mesmo com token expirado ou config quebrado -- justamente
quando são necessários. ``tags``/``lyrics`` usam a API quando há login
(retaguear/letra do Tidal) e degradam sem ele (normalização local/cascata
sem o Tidal). ``artists``/``sync-db``/``watch`` também entram por aqui e só
pedem a API (login) sob demanda. Os demais criam ``TidalDL`` e renovam o
token sozinhos. ``--perfil NOME`` troca a pasta de
config/credenciais/bancos/fila inteira (ver perfil.py); é lido antes do
argparse, em ``tidal_dl/__init__.py``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from typing import Optional

from tidal_dl import db as dbm, perfil, ui
from tidal_dl.auth import CredentialStore, login_device, login_pkce
from tidal_dl.commands import build_parser
from tidal_dl.constants import QUALITY_LABELS, TMP_PREFIX
from tidal_dl.core import TidalDL, read_url_file
from tidal_dl.exceptions import (
    AuthenticationError,
    ConfigError,
    TidalDLException,
)
from tidal_dl.net import (
    NetworkError,
    aplicar_proxy_ambiente,
    create_client,
    proxy_efetivo,
)
from tidal_dl.settings import TidalDLSettings
from tidal_dl.utils import clean_leftovers, get_config_paths

OFFLINE = {
    "doctor": "doctor", "check": "doctor", "scan": "scan", "library-scan": "scan",
    "library": "library", "lib": "library", "stats": "stats", "lyrics": "lyrics",
    "inspect": "inspect", "tags": "tags", "config": "config", "cfg": "config",
    "duplicates": "duplicates", "dups": "duplicates",
    "cleanup": "cleanup", "clean": "cleanup",
    "organize": "organize", "rename": "organize",
    "logout": "logout", "completion": "completion", "update": "update",
    "upgrade": "update",
    # Bônus artists/sync-db/watch: rodam sem login quando nada precisa da
    # API (a API é pedida sob demanda); ver artist_review/sync_db/watcher.
    "artists": "artists", "artist-review": "artists",
    "sync-db": "sync-db", "watch": "watch",
}
SYNC = {"sync-favorites", "sf"}
DOWNLOAD_CMDS = {
    "dl", "search", "interactive", "fun", "i", "lucky", "retry", "fila",
    "sync-playlist", "sp", "import-playlist", "ip",
} | SYNC


def _load_settings(paths: dict, args) -> TidalDLSettings:
    settings = TidalDLSettings.from_config(paths["config_file"])
    return settings.apply_args(args)


# ---------------------------------------------------------------------------
# login / user / logout
# ---------------------------------------------------------------------------


async def cmd_login(args, settings: TidalDLSettings, paths: dict, http=None) -> int:
    store = CredentialStore(paths["credentials_file"], use_keyring=not settings.disable_keyring)
    http = http or create_client(proxy=proxy_efetivo(settings))
    try:
        if getattr(args, "device", False):
            ui.warn("Login por dispositivo: limitado a AAC 320 kbps. Prefira `tidal-dl login`.")

            def show_code(url: str, code: str) -> None:
                ui.info("Abra o link abaixo, entre na conta e confirme:")
                ui.emit_always(f"\n  {url}\n")
                ui.info(f"Código: {code}")
                ui.step("Aguardando autorização...")

            creds = await login_device(http, show_code=show_code, sleep=asyncio.sleep)
        else:

            def show_url(url: str) -> None:
                ui.section("LOGIN")
                ui.info("1) Copie e abra a URL abaixo no navegador (Safari/Chrome).")
                ui.info("2) ENTRE na sua conta Tidal e autorize.")
                ui.info("3) A página final dá erro ou fica em branco: é normal. Copie a URL")
                ui.info("   da barra de endereço; ela COMEÇA com tidal.com/android/login/auth?code=")
                ui.info("   (não é a URL abaixo, que é só o começo do login).")
                ui.emit_always(f"\n{url}\n")
                ui.detail("Se o app do Tidal abrir sozinho no fim, abra o link de novo em outro "
                          "navegador ou em aba anônima.", indent=2)

            async def ask() -> str:
                return await asyncio.to_thread(input, "URL colada: ")

            creds = await login_pkce(http, show_url=show_url, ask_redirect=ask, on_error=ui.warn)
    except (AuthenticationError, ValueError) as exc:
        ui.error(f"Login falhou: {exc}")
        return 1
    except (EOFError, KeyboardInterrupt):
        ui.warn("Login cancelado.")
        return 130
    finally:
        await http.aclose()
    where = store.save(creds)
    ui.ok(f"Login feito (usuário {creds.user_id}, país {creds.country_code}, {creds.auth_method}).")
    ui.detail(f"Token salvo em: {where}")
    return 0


async def cmd_user(tidal: TidalDL, como_json: bool = False) -> int:
    api = tidal.api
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
        return 0
    ui.banner("TIDAL-DL-ULTRA  ·  CONTA")
    ui.kv("Usuário (ID)", creds.user_id)
    ui.kv("País", creds.country_code)
    ui.kv("Login", creds.auth_method + ("" if creds.auth_method == "pkce" else " (só AAC)"))
    if erro:
        ui.warn(f"Não foi possível ler o plano: {erro}")
        return 0
    if info.get("username") or info.get("email"):
        ui.kv("Conta", info.get("username") or info.get("email"))
    plano = sub.get("subscription") or {}
    ui.kv("Plano", plano.get("type", "?"))
    ui.kv("Status", sub.get("status", "?"))
    ui.kv("Qualidade máxima", sub.get("highestSoundQuality", "?"))
    return 0


def cmd_logout(paths: dict, settings: TidalDLSettings) -> int:
    store = CredentialStore(paths["credentials_file"], use_keyring=not settings.disable_keyring)
    if store.delete():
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
    ui.banner("TIDAL-DL-ULTRA  ·  ESTATÍSTICAS")
    if not st["total"]:
        ui.info("Nenhum download registrado ainda.")
        return 0
    ui.kv("Registros", st["total"])
    for kind, n in st["by_type"].items():
        ui.kv(f"  {kind}", n)
    if st["by_format"]:
        ui.section("FAIXAS POR FORMATO")
        for fmt, n in st["by_format"].items():
            ui.kv(fmt, n)
    if st["by_year"]:
        ui.section("ÁLBUNS POR ANO")
        peak = max(st["by_year"].values())
        for year, n in st["by_year"].items():
            ui.kv(str(year), f"{ui.bar_gauge(n, peak, 12)} {n}")
    if st.get("unique_artists"):
        ui.kv("Artistas únicos", st["unique_artists"])
    if st.get("top_artists"):
        ui.section("TOP ARTISTAS")
        peak = max(n for _nome, n in st["top_artists"]) or 1
        for rank, (nome, n) in enumerate(st["top_artists"], 1):
            ui.detail(f"{rank:>2}. {nome} {ui.bar_gauge(n, peak, 12)} {n}", indent=2)
    if artistas and st.get("artist_list"):
        ui.section(f"TODOS OS ARTISTAS ({st['unique_artists']})")
        for nome in st["artist_list"]:
            ui.detail(f"· {nome}", indent=2)
    elif st.get("artist_list"):
        ui.detail(
            "Dica: use  tidal-dl stats --artistas  para ver a lista completa.",
            indent=2,
        )
    if st["latest"]:
        ui.section("ÚLTIMOS")
        for r in st["latest"]:
            ui.detail(f"{r['artist']} - {r['album'] or r['title']}", indent=2)
    return 0


async def _prompt(text: str, default: str) -> str:
    ans = await asyncio.to_thread(input, f"{text} [{default}]: ")
    return ans.strip() or default


def _pick_accent_color(atual: str = "") -> str:
    """Seletor de ``accent_color`` do assistente: o do ultra-core.

    Presets + RGB personalizado + preview escuro/claro
    (``escolher_accent``), igual ao qobuz. Enter mantém o preset atual
    quando a cor já é um deles (o núcleo, sozinho, voltaria ao padrão).
    A cor escolhida já vale na sessão (``ui.configure(accent=...)``).
    """
    from ultra_core.ui import PRESETS_ACCENT, escolher_accent

    atual_idx = next(
        (i for i, preset in enumerate(PRESETS_ACCENT, 1) if preset.rgb == atual),
        0,
    )

    def ler(prompt: str) -> str:
        if atual_idx and "Escolha" in prompt:
            prompt = prompt.replace(
                "[Enter = 1 padrão]", f"[Enter = {atual_idx} atual]"
            )
            return input(prompt).strip() or str(atual_idx)
        return input(prompt)

    escolhida = escolher_accent(
        ler=ler,
        escrever=lambda texto: ui.emit_always(texto),
        cor=ui.color_enabled(),
        largura=ui.raw_width(),
    )
    ui.configure(accent=escolhida)
    return escolhida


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


def _config_show(cfg_file: str, st: TidalDLSettings) -> int:
    """``config show``: painel accent com todas as chaves (proxy redigido)."""
    painel = ui.painel("CONFIG", cols=72)
    painel.kv("Perfil", perfil.nome_ativo() or "padrão")
    painel.kv("Arquivo", cfg_file)
    for key, val in vars(st).items():
        if key == "proxy_cli":
            continue  # flag da sessão; o proxy do INI já aparece como proxy
        texto = str(val)
        if key == "proxy" and "@" in texto:
            texto = texto.split("@", 1)[0].rsplit(":", 1)[0] + ":<redacted>@…"
        painel.kv(key, texto)
    valores_hooks = dict(_HOOKS_VISIVEIS)
    try:
        import configparser

        from tidal_dl.settings import SECTION

        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(cfg_file, encoding="utf-8")
        secao = SECTION if cfg.has_section(SECTION) else "DEFAULT"
        for chave in valores_hooks:
            valores_hooks[chave] = cfg.get(
                secao, chave, fallback=valores_hooks[chave], raw=True
            )
    except Exception:
        pass  # config quebrado: mostra os padrões, como o resto do show
    for chave, valor in valores_hooks.items():
        painel.kv(chave, valor)
    painel.emit()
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
                "pasta_dos_perfis": os.path.join(
                    perfil.raiz_do_programa(cfg_file), perfil.PASTA
                ),
            }
        )
        return 0
    painel = ui.painel("PERFIS", cols=72)
    painel.kv("Em uso", ativo or "padrão")
    painel.rule()
    painel.text(f"{'*' if ativo is None else ' '} padrão")
    for nome in existentes:
        painel.text(f"{'*' if nome == ativo else ' '} {nome}")
    painel.rule()
    painel.detail("Use outro perfil com: tidal-dl --perfil NOME <comando>")
    painel.detail("Um perfil novo nasce na primeira vez que você o usa.")
    painel.emit()
    return 0


def _cmd_config_acao(args, paths: dict) -> int | None:
    """Ações não-interativas do ``config``; None = assistente (reset).

    Sem ação é ``show``, igual ao qobuz; o assistente só pelo caminho
    explícito (``config reset``, ``--reset`` ou ``-r``).
    """
    from ultra_core.configuracao import ErroConfig, completar, definir, obter

    from tidal_dl.settings import CHAVES_EXTRAS, SECTION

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
    if acao == "path":
        ui.emit_always(cfg_file)
        return 0
    if acao == "show":
        try:
            st = TidalDLSettings.from_config(cfg_file)
        except ConfigError as exc:
            ui.warn(f"{exc} -- mostrando os padrões.")
            st = TidalDLSettings()
        if getattr(args, "json", False):
            ui.emit_json({
                "perfil": perfil.nome_ativo() or "padrao",
                "arquivo": cfg_file,
                "opcoes": {k: str(v) for k, v in vars(st).items()},
            })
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
            if chave.lower() == "quality" and not (
                valor.isdigit() and 0 <= int(valor) <= 4
            ):
                ui.error("quality inválido: use 0, 1, 2, 3 ou 4")
                return 2
            antigo = definir(
                cfg_file, SECTION, chave, valor,
                criar=bool(getattr(args, "nova", False)), extras=CHAVES_EXTRAS,
            )
            if chave.lower() == "accent_color":
                ui.configure(accent=valor)
            ui.ok(
                f"{chave.lower()} = {valor}"
                + (f" (antes: {antigo})" if antigo is not None else " (nova)")
            )
            return 0
        if acao == "completar":
            # Canônico (igual ao qobuz): painel/JSON com o que entrou,
            # sem alterar nenhuma opção que já existia.
            acrescentadas = completar(cfg_file, SECTION, extras=CHAVES_EXTRAS)
            from ultra_core.configuracao import tabela_completa

            _tabela = tabela_completa(CHAVES_EXTRAS)
            novas = {
                chave: (_tabela[chave].padrao or "")
                for chave in acrescentadas if chave in _tabela
            }
            if getattr(args, "json", False):
                ui.emit_json({
                    "arquivo": cfg_file, "secao": SECTION,
                    "acrescentadas": novas,
                })
                return 0
            if not acrescentadas:
                ui.painel("✅ CONFIG COMPLETO").kv("Arquivo", cfg_file).detail(
                    "Todas as opções já estão no config.ini. Nada foi alterado."
                ).emit()
                return 0
            painel = ui.painel("🧩 CONFIG COMPLETADO")
            painel.kv("Arquivo", cfg_file)
            painel.kv("Seção", f"[{SECTION}]")
            painel.kv("Acrescentadas", str(len(acrescentadas)))
            painel.rule()
            for chave, valor in novas.items():
                painel.kv(chave, valor if valor != "" else "(vazio)")
            painel.rule()
            painel.detail("Nenhuma opção que já existia foi alterada.")
            painel.emit()
            return 0
    except (ErroConfig, OSError) as exc:
        ui.error(str(exc))
        return 2
    return None


async def cmd_config(args, paths: dict) -> int:
    cfg_file = paths["config_file"]
    acao_rc = _cmd_config_acao(args, paths)
    if acao_rc is not None:
        return acao_rc
    # Assistente (reset): confirma antes de sobrescrever, como o qobuz;
    # -y/--yes pula, e arquivo que ainda não existe não pergunta nada.
    if (
        os.path.isfile(cfg_file)
        and not getattr(args, "yes", False)
        and getattr(args, "acao", None) == "reset"
    ):
        ui.emit_always(
            "Isto recria o config.ini e apaga as opções atuais.\nContinuar? [s/N] ",
            end="",
        )
        try:
            resposta = input().strip().lower()
        except EOFError:
            resposta = ""
        if resposta not in ("s", "sim", "y", "yes"):
            ui.info("Nada foi alterado.")
            return 0
    try:
        st = TidalDLSettings.from_config(cfg_file)
    except ConfigError as exc:
        ui.warn(f"{exc} -- começando dos padrões.")
        st = TidalDLSettings()
    ui.banner("TIDAL-DL-ULTRA  ·  CONFIGURAÇÃO")
    ui.info("Enter mantém o valor entre colchetes.")
    st.directory = os.path.expanduser(await _prompt("Pasta de downloads", st.directory))
    for k, v in QUALITY_LABELS.items():
        ui.detail(f"{k} = {v}", indent=2)
    while True:
        q = await _prompt("Qualidade (0-4)", str(st.quality))
        if q.isdigit() and int(q) in QUALITY_LABELS:
            st.quality = int(q)
            break
        ui.warn("Digite um número de 0 a 4.")
    st.folder_format = await _prompt("Formato da pasta", st.folder_format)
    st.track_format = await _prompt("Formato da faixa", st.track_format)
    st.video_directory = os.path.expanduser(await _prompt("Pasta de downloads de vídeo", st.video_directory))
    while True:
        vq = (await _prompt("Qualidade de vídeo (low/medium/high)", st.video_quality.lower())).strip().upper()
        if vq in ("LOW", "MEDIUM", "HIGH"):
            st.video_quality = vq
            break
        ui.warn("Digite low, medium ou high.")
    ui.detail("1 = sequencial (com barra de progresso); mais que 1 = paralelo (sem barras).", indent=2)
    while True:
        bruto = await _prompt("Downloads paralelos (1-16)", str(st.max_workers))
        if bruto.isdigit() and 1 <= int(bruto) <= 16:
            st.max_workers = int(bruto)
            break
        ui.warn("Digite um número de 1 a 16.")
    while True:
        layout = (await _prompt(
            "Layout do seletor (auto/cartao/compacto/tabela)",
            st.interactive_layout,
        )).strip().lower()
        if layout in ("auto", "cartao", "compacto", "tabela"):
            st.interactive_layout = layout
            break
        ui.warn("Digite auto, cartao, compacto ou tabela.")
    lyr = await _prompt("Baixar letras? (s/n)", "s" if st.lyrics else "n")
    st.lyrics = lyr.lower().startswith(("s", "y"))
    st.accent_color = await asyncio.to_thread(_pick_accent_color, st.accent_color)
    try:
        st.validate()
    except ConfigError as exc:
        ui.error(str(exc))
        return 1
    st.save(cfg_file)
    ui.configure(accent=st.accent_color, layout_interativo=st.interactive_layout)
    ui.ok(f"Configuração salva em {cfg_file}")
    return 0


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


async def _baixar_fontes(tidal: TidalDL, fontes: list[str], paths: dict,
                         *, include_eps: bool = False):
    """Baixa as fontes; com ``@fila``, esvazia também a fila do Atalho.

    Devolve o ``fila.Resultado`` quando a fila foi consumida (None quando
    não havia ``@fila`` ou quando a fila está ocupada por outro download);
    o ``fila baixar`` usa isso para o código de saída, como no qobuz.
    """
    from tidal_dl import atalho as _atalho
    from tidal_dl import fila as _fila

    if _fila.TOKEN not in fontes:
        return await tidal.download_urls(fontes, include_eps=include_eps)
    fila_obj = _fila.Fila(paths.get("fila_dir") or os.path.join(paths["config_path"], "fila"))
    problemas = [0]
    modo = _atalho.ativo()  # modo Atalho: banner ganha a tela da fila

    async def baixar(links: list[str]) -> None:
        summary = await tidal.download_urls(links, include_eps=include_eps)
        problemas[0] += summary["failed"]

    def ao_link(indice: int, total: int, esperando: int) -> None:
        if modo is not None:
            modo.definir_link(indice, total, esperando)
            return
        titulo = f"Fila: link {indice}/{total}"
        if esperando:
            titulo += f" · {esperando} esperando"
        _fila.publicar_andamento(titulo, fila=fila_obj)

    def total_problemas() -> int:
        return problemas[0] + (modo.problemas() if modo is not None else 0)

    try:
        resultado = await _fila.consumir(
            baixar,
            [f for f in fontes if f != _fila.TOKEN],
            fila=fila_obj,
            ao_link=ao_link,
            problemas=total_problemas,
            ao_falhar=modo.registrar_link_falho if modo is not None else None,
        )
    except _fila.FilaOcupada as exc:
        ui.warn(str(exc))
        return None
    except BaseException:
        _fila.encerrar_andamento(fila_obj)
        raise
    _fila.encerrar_andamento(fila_obj)
    return resultado


async def run_online(command: str, args, settings: TidalDLSettings, paths: dict) -> int:
    from tidal_dl import _partida

    tidal = TidalDL(settings, paths=paths)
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
            from tidal_dl import selecao as _selecao

            explicita = getattr(args, "blacklist", None)
            if explicita and not os.path.isfile(os.path.expanduser(explicita)):
                ui.warn(f"Blacklist não encontrada: {explicita} (seguindo sem filtro)")
            else:
                palavras = _selecao.carregar_blacklist(settings.blacklist)
                if palavras:
                    ui.info(
                        f"Blacklist: {len(palavras)} palavra(s) de {settings.blacklist}"
                    )
            fontes = _expand_sources(args.SOURCE)
            from tidal_dl import fila as _fila

            if _fila.TOKEN in fontes:
                resultado = await _baixar_fontes(
                    tidal, fontes, paths, include_eps=args.eps
                )
                return 1 if resultado is None or resultado.falharam else 0
            summary = await tidal.download_urls(fontes, include_eps=args.eps)
            return 1 if summary["failed"] else 0
        if command == "fila":  # só `baixar` chega aqui (o resto é offline)
            from tidal_dl import fila as _fila

            # Links dados depois de `baixar` vão antes da fila (como `dl LINK @fila`).
            resultado = await _baixar_fontes(
                tidal, [*getattr(args, "items", []), _fila.TOKEN], paths
            )
            if resultado is None:
                # Fila ocupada por outro download (o aviso já foi mostrado):
                # nada foi baixado, e um script não pode tomar isso por sucesso.
                return 1
            if resultado.falharam:
                ui.warn(
                    f"{len(resultado.falharam)} link(s) não baixaram; "
                    "veja com: tidal-dl fila listar (e devolva com: tidal-dl fila repetir)."
                )
                return 1
            return 0
        if command in ("search", "interactive", "fun", "i"):
            if getattr(args, "sort_date", False):
                settings.interactive_sort_date = True
            if args.QUERY:
                ok = await tidal.interactive(
                    " ".join(args.QUERY), args.type,
                    limit=getattr(args, "limit", None),
                )
            else:
                # Sem TERMO: abre o fluxo completo -- primeiro escolhe o tipo
                # (ou "Favoritos"), depois pergunta o termo, só então mostra
                # a tabela. Com TERMO já dado na linha de comando, continua
                # indo direto pra busca (uso não-interativo/scripts).
                ok = await tidal.interactive_menu()
            return 0 if ok else 1
        if command == "lucky":
            return 0 if await tidal.lucky(" ".join(args.QUERY), args.type, args.number) else 1
        if command in SYNC:
            from tidal_dl.library_cmd import cmd_sync_favorites

            return await cmd_sync_favorites(args, tidal)
        if command == "retry":
            from tidal_dl.retry_missing import run_retry

            retry_root = getattr(args, "DIR", None) or settings.directory
            return await run_retry(tidal, retry_root)
        if command in ("sync-playlist", "sp"):
            from tidal_dl.sync_playlist import sync_playlist

            ok = await sync_playlist(tidal, args.URL, auto_confirm=args.yes)
            return 0 if ok else 1
        if command in ("import-playlist", "ip"):
            ok = await tidal.import_playlist_from_url_or_file(
                source=args.SOURCE,
                name=args.name or None,
                auto=args.auto,
            )
            return 0 if ok else 1
        raise TidalDLException(f"comando desconhecido: {command}")
    finally:
        await tidal.aclose()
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
    if getattr(args, "offline", False):
        return None, None
    store = CredentialStore(
        paths["credentials_file"], use_keyring=not settings.disable_keyring
    )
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
    )
    api = TidalAPI(http, creds, on_refresh=lambda c: store.save(c))
    try:
        await api.ensure_token()
    except AuthenticationError:
        await http.aclose()
        ui.warn("Token expirado: rodando sem a API. Rode `tidal-dl login`.")
        return None, None
    return api, http


_FLAGS_COM_VALOR_GLOBAIS = frozenset(
    {"--perfil", "--profile", "--proxy", "--ui", "--log-level"}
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
        if arg in _FLAGS_COM_VALOR_GLOBAIS:
            pula = True
            continue
        if arg in names:
            return arg
    return None


def _atalho_pedido(argv: list[str]) -> bool:
    """O modo Atalho foi pedido (flag ou ambiente) para um comando que baixa?"""
    from tidal_dl import atalho as _atalho

    pedido = _atalho.ligado(argparse.Namespace(atalho="--atalho" in argv))
    return pedido and _find_command(argv) in _atalho.COMANDOS_DE_DOWNLOAD


def _partida_antecipada(argv: list[str]) -> None:
    """Modo Atalho: o banner do iOS passa a andar desde o início do `async_main`.

    Sem isto o título ficava em "carregando" até a leitura do config terminar
    (o batimento só nascia mais adiante). Vale também para `TIDAL_DL_ATALHO=1`
    sem `--atalho` na linha de comando (o aviso da importação só ouve a flag).
    Comando que não baixa nunca liga o batimento (a importação pode ter
    ligado o primeiro aviso com `--atalho` num comando errado).
    """
    from tidal_dl import _partida

    if not _atalho_pedido(argv):
        _partida.parar()
        return
    if not _partida.ligado():
        _partida.ligar()
    _partida.fase("lendo a configuração")
    _partida.iniciar_batimento()
    # Terminal mudo e sem cores desde o primeiro texto (como o qobuz).
    ui.configure(quiet=True, color=False)


async def async_main(argv: Optional[list[str]] = None) -> int:
    # O perfil vale para ESTA execução: restaura a variável ao sair, para
    # uma chamada seguinte no mesmo processo (testes, uso como biblioteca)
    # não herdar o --perfil da anterior. No terminal é um processo por
    # comando e nada muda.
    anterior = os.environ.get(perfil.ENV)
    try:
        return await _async_main(argv)
    finally:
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
        logging.getLogger(__name__).warning(
            "[startup-timing] %s: %.3fs", stage, elapsed
        )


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
    _partida_antecipada(argv_lista)
    parser = build_parser()
    args = parser.parse_args(argv)
    from tidal_dl import atalho as _atalho

    modo_atalho = _atalho.aplicavel(args)  # --atalho ou TIDAL_DL_ATALHO=1
    if modo_atalho:
        # Avisa o iOS desde já (o login pode demorar e o Long Command é
        # cancelado se ficar muito tempo sem progresso); o `--atalho` na linha
        # de comando já ligou isto na importação do pacote.
        from tidal_dl import _partida

        _partida.ligar()
        _partida.fase("preparando")
        _partida.iniciar_batimento()
    ui.configure(quiet=args.quiet or modo_atalho, verbose=args.verbose,
                 color=False if args.no_color or modo_atalho else None)
    from tidal_dl.commands import normalizar_ui

    _densidade, _layout = normalizar_ui(
        getattr(args, "ui", None), getattr(args, "interactive_layout", None)
    )
    if _densidade:
        ui.configure(ui_mode=_densidade)
    if _layout:
        ui.configure(layout_interativo=_layout)
        args.interactive_layout = _layout
    nivel_log = getattr(args, "log_level", None)
    ui.install_logging(
        level=getattr(logging, nivel_log) if nivel_log else None
    )

    command = args.command
    paths = get_config_paths()
    _startup_timing("parser e caminhos prontos", _inicio)

    # Fila sem baixar e `config perfis`: só mexem na pasta da fila/do
    # perfil, sem login, sem assistente de primeira execução e sem ler o
    # config.ini (o Atalho rápido tem que funcionar mesmo com config
    # quebrado ou perfil novo ainda sem config).
    if command == "fila" and getattr(args, "action", "listar") != "baixar":
        from tidal_dl import fila as _fila

        return _fila.executar(
            getattr(args, "action", "listar"),
            getattr(args, "items", []),
            _fila.Fila(paths["fila_dir"]),
        )
    if command in ("config", "cfg") and getattr(args, "acao", None) == "perfis":
        return _listar_perfis(paths["config_file"], bool(getattr(args, "json", False)))

    # `-r`/`--reset`: (re)cria o config.ini pelo assistente e sai. Também roda
    # sozinho na primeira vez (config.ini ainda não existe) -- a MENOS que
    # `-r`/`--reset` já tenha sido pedido explicitamente, para não rodar 2x.
    # `-sc`/`--show-config`: mostra a configuração e sai (igual ao qobuz),
    # sem assistente de primeira execução.
    if getattr(args, "show_config", False):
        try:
            settings = TidalDLSettings.from_config(paths["config_file"])
        except ConfigError as exc:
            ui.warn(f"{exc} -- mostrando os padrões.")
            settings = TidalDLSettings()
        return _config_show(paths["config_file"], settings)

    first_run = not os.path.isfile(paths["config_file"])
    # Comandos de leitura/manutenção não disparam o assistente de primeira
    # vez: `config path/get`, `completion`, `update` e `doctor` têm que
    # funcionar (e ser scriptáveis) antes de existir config.ini.
    # `logout` também: apagar o login tem que funcionar sem config (e com
    # ele quebrado), como no qobuz-dl-ultra.
    sem_assistente = command in (
        "config", "cfg", "completion", "update", "upgrade", "doctor",
        "check", "logout",
    )
    if getattr(args, "reset", False) or (first_run and command and not sem_assistente):
        import argparse as _argparse

        rc = await cmd_config(
            _argparse.Namespace(show=False, acao="reset", yes=True), paths
        )
        if getattr(args, "reset", False):
            if rc == 0:
                # Reset deu certo: cai direto na página inicial (mesmo texto
                # que apareceria rodando `tidal-dl` sem argumentos), em vez
                # de só voltar pro shell -- evita ter que rodar o comando de
                # novo pra ver os próximos passos.
                from tidal_dl.welcome import print_welcome

                try:
                    settings = TidalDLSettings.from_config(paths["config_file"])
                except ConfigError:
                    settings = TidalDLSettings()
                print_welcome(parser, paths, settings)
            return rc

    # `-p`/`--purge`: apaga o banco de downloads-já-feitos e sai (sem pedir
    # confirmação, igual ao qobuz-dl-ultra -- é reversível, só perde o dedup).
    if getattr(args, "purge", False):
        try:
            os.remove(paths["tidal_db"])
            ui.ok("O banco de dados de downloads foi apagado.")
        except FileNotFoundError:
            ui.info("Não havia banco de dados para apagar.")
        return 0

    # Flags legadas `--sync-db [PASTA]`/`--watch [PASTA]`: o mesmo que os
    # subcomandos (igual ao qobuz, a flag manda sobre o subcomando).
    for flag, comando in (("sync_db", "sync-db"), ("watch", "watch")):
        valor = getattr(args, flag, None)
        if valor:
            command = comando
            args.command = comando
            args.DIR = None if valor == "DEFAULT" else valor
            break

    if not command:
        from tidal_dl.welcome import print_welcome

        try:
            settings = TidalDLSettings.from_config(paths["config_file"])
        except ConfigError:
            settings = TidalDLSettings()
        print_welcome(parser, paths, settings)
        return 0

    try:
        if command in OFFLINE or command == "login":
            settings = TidalDLSettings.from_config(paths["config_file"]) if os.path.exists(
                paths["config_file"]
            ) else TidalDLSettings()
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
                    "doctor", "check", "config", "logout", "completion", "stats",
                ):
                    raise
            if getattr(args, "interactive_layout", None):
                settings.interactive_layout = args.interactive_layout
            if settings.accent_color:
                ui.configure(accent=settings.accent_color)
            ui.configure(layout_interativo=settings.interactive_layout)
            kind = OFFLINE.get(command, "login")
            from tidal_dl import doctor

            directory = os.path.expanduser(doctor.resolve_directory(paths["config_file"]) or settings.directory)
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
                return await cmd_config(args, paths)
            if kind == "completion":
                from tidal_dl.completion import gerar_completion

                ui.emit_always(gerar_completion(parser, args.shell), end="")
                return 0
            if kind == "update":
                from tidal_dl.atualizacao import cmd_update

                return cmd_update(args)
            if kind == "lyrics":
                if getattr(args, "lyrics_watch", False):
                    from tidal_dl.watcher import cmd_watch

                    return await cmd_watch(args, directory=directory)
                from tidal_dl.lyrics_cmd import cmd_lyrics

                api, http = await _api_retro(args, settings, paths)
                try:
                    return await cmd_lyrics(
                        args, directory=directory, settings=settings, api=api,
                        journal_base=paths["config_path"],
                    )
                finally:
                    if http is not None:
                        await http.aclose()
            if kind == "inspect":
                from tidal_dl.inspect_cmd import cmd_inspect

                # `inspect --comparar` confere contra o Tidal quando há login
                # (como o qobuz autentica no --comparar); sem login, degrada
                # para a simulação offline do `tags`, sem travar o comando.
                # O resto do inspect é todo local e não autentica.
                if getattr(args, "comparar", False):
                    tidal = TidalDL(settings, paths=paths)
                    try:
                        await tidal.initialize()
                    except AuthenticationError:
                        return await cmd_inspect(args, directory=directory)
                    try:
                        return await cmd_inspect(
                            args, directory=directory, api=tidal.api
                        )
                    finally:
                        await tidal.aclose()
                return await cmd_inspect(args, directory=directory)
            if kind == "tags":
                from tidal_dl.tags_cmd import cmd_tags

                api, http = await _api_retro(args, settings, paths)
                try:
                    return await cmd_tags(
                        args, directory=directory, settings=settings, api=api,
                        journal_base=paths["config_path"],
                    )
                finally:
                    if http is not None:
                        await http.aclose()
            if kind == "duplicates":
                from tidal_dl.duplicates_cmd import cmd_duplicates

                return await cmd_duplicates(
                    args,
                    directory=getattr(args, "DIR", None) or directory,
                    db_path=paths["tidal_db"],
                )
            if kind == "cleanup":
                from tidal_dl.library_cleanup import cmd_cleanup

                return await cmd_cleanup(
                    args, directory=getattr(args, "DIR", None) or directory
                )
            if kind == "organize":
                from tidal_dl.library_organizer import cmd_organize

                return await cmd_organize(
                    args,
                    directory=directory,
                    journal_base=paths["config_path"],
                    folder_format=getattr(args, "folder_format", None) or settings.folder_format,
                    track_format=getattr(args, "track_format", None) or settings.track_format,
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
                        from tidal_dl.artist_review import cmd_artist_review

                        return await cmd_artist_review(
                            args,
                            obter_api=obter_api,
                            library_db=paths["library_db"],
                            config_dir=paths["config_path"],
                        )
                    if kind == "sync-db":
                        from tidal_dl.sync_db import cmd_sync_db

                        return await cmd_sync_db(
                            args,
                            directory=directory,
                            db_path=paths["tidal_db"],
                            obter_api=obter_api,
                        )
                    from tidal_dl.watcher import cmd_watch

                    return await cmd_watch(args, directory=directory)
                finally:
                    for tidal in _tidal:
                        await tidal.aclose()
            from tidal_dl.library_cmd import cmd_library, cmd_scan

            if kind == "doctor":
                fixes = []
                if getattr(args, "fix", False):
                    fixes = doctor.apply_fixes(
                        config_file=paths["config_file"], directory=directory,
                        credentials_file=paths["credentials_file"],
                    )
                results = doctor.run_checks(
                    config_file=paths["config_file"], downloads_db=paths["tidal_db"],
                    library_db=paths["library_db"], directory=directory,
                    credentials_file=paths["credentials_file"],
                )
                if getattr(args, "json", False):
                    saida = doctor.to_json(results)
                    if getattr(args, "fix", False):
                        saida = {"verificacoes": saida,
                                 "correcoes": [vars(f) for f in fixes]}
                    print(json.dumps(saida, ensure_ascii=False, indent=2))
                    return 1 if any(r.level == doctor.FAIL for r in results) else 0
                codigo = doctor.render(results)
                if getattr(args, "fix", False):
                    doctor.render_fixes(fixes)
                return codigo
            if not settings.write_sentinel:
                args.no_sentinel = True
            if kind == "scan":
                return await cmd_scan(
                    args, directory=directory, quality=settings.quality,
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
            from tidal_dl import hooks as _hooks
            from tidal_dl.settings import SECTION

            cfg_hooks = configparser.ConfigParser(interpolation=None)
            cfg_hooks.read(paths["config_file"], encoding="utf-8")
            secao_hooks = SECTION if cfg_hooks.has_section(SECTION) else "DEFAULT"
            automacao = _hooks.preparar(
                args, cfg_hooks, secao_hooks, _versao_pacote
            )
            # Modo Atalho do iOS (--atalho): banner de progresso + resumo
            # em texto puro (None, e custo zero, quando desligado).
            from tidal_dl import _partida
            from tidal_dl import atalho as _atalho

            modo = _atalho.preparar(
                args, _versao_pacote, automacao_ativa=automacao is not None
            )
            _partida.parar()  # o modo completo assume o banner (ou não há banner)
            sessao_ok = False
            interrompida = False
            try:
                codigo = await run_online(command, args, settings, paths)
                sessao_ok = codigo == 0
                if modo is not None and codigo == 1 and modo.processou():
                    # Como no qobuz: download que rodou e terminou sai 0
                    # mesmo com falhas (o resumo/JSON diz o que falhou; um
                    # código != 0 faria o iOS mostrar erro em vez do
                    # resumo). Sem o modo atalho, o `dl` continua saindo 1.
                    sessao_ok = True
                    return 0
                return codigo
            except (KeyboardInterrupt, asyncio.CancelledError):
                interrompida = True
                raise
            finally:
                await _hooks.encerrar(automacao, sessao_ok, interrompida)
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
    from tidal_dl import vigia

    if vigia.limite_do_ambiente() > 0 and _atalho_pedido(sys.argv[1:]):
        vigia.armar_saida(codigo)


def main() -> None:
    codigo = 0
    try:
        codigo = asyncio.run(async_main())
    except KeyboardInterrupt:
        ui.warn("\nInterrompido. Rode o mesmo comando de novo para retomar.")
        # No modo Atalho, interromper sai 1 (como no qobuz); fora dele, 130.
        codigo = 1 if _atalho_pedido(sys.argv[1:]) else 130
    except asyncio.CancelledError:
        # O vigia cancelou um download travado (o resumo já saiu): sai 1,
        # sem traceback, como no qobuz. Cancelamento sem modo atalho sobe.
        if not _atalho_pedido(sys.argv[1:]):
            raise
        codigo = 1
    finally:
        _armar_saida_do_atalho(codigo)
    sys.exit(codigo)


if __name__ == "__main__":
    main()
