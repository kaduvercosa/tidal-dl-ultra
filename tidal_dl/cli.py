"""Ponto de entrada do tidal-dl-ultra (``tidal-dl``).

Comandos que NÃO precisam de login (doctor, scan, library, stats, lyrics,
inspect, tags, duplicates, cleanup, organize, config, fila sem baixar,
logout) rodam mesmo com token expirado ou config quebrado -- justamente
quando são necessários. Os demais criam ``TidalDL`` e renovam o token sozinhos.
``--perfil NOME`` troca a pasta de config/credenciais/bancos/fila inteira
(ver perfil.py); é lido antes do argparse, em ``tidal_dl/__init__.py``.
"""

from __future__ import annotations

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
from tidal_dl.net import NetworkError, create_client, proxy_efetivo
from tidal_dl.settings import TidalDLSettings
from tidal_dl.utils import clean_leftovers, get_config_paths

OFFLINE = {
    "doctor": "doctor", "check": "doctor", "scan": "scan", "library-scan": "scan",
    "library": "library", "lib": "library", "stats": "stats", "lyrics": "lyrics",
    "inspect": "inspect", "tags": "tags", "config": "config",
    "duplicates": "duplicates", "dups": "duplicates",
    "cleanup": "cleanup", "clean": "cleanup",
    "organize": "organize", "rename": "organize",
    "logout": "logout", "completion": "completion", "update": "update",
}
SYNC = {"sync-favorites", "sf"}
DOWNLOAD_CMDS = {"dl", "search", "interactive", "fun", "i", "lucky", "fila"} | SYNC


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


async def cmd_user(tidal: TidalDL) -> int:
    api = tidal.api
    ui.banner("TIDAL-DL-ULTRA  ·  CONTA")
    creds = api.creds
    ui.kv("Usuário (ID)", creds.user_id)
    ui.kv("País", creds.country_code)
    ui.kv("Login", creds.auth_method + ("" if creds.auth_method == "pkce" else " (só AAC)"))
    try:
        info = await api.user_info()
        if info.get("username") or info.get("email"):
            ui.kv("Conta", info.get("username") or info.get("email"))
        sub = await api.subscription()
        s = sub.get("subscription") or {}
        ui.kv("Plano", s.get("type", "?"))
        ui.kv("Status", sub.get("status", "?"))
        ui.kv("Qualidade máxima", sub.get("highestSoundQuality", "?"))
    except TidalDLException as exc:
        ui.warn(f"Não foi possível ler o plano: {exc}")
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


def cmd_stats(paths: dict) -> int:
    st = dbm.get_stats(paths["tidal_db"])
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


def _config_show(cfg_file: str, st: TidalDLSettings) -> int:
    """``config show``: painel accent com todas as chaves (proxy redigido)."""
    painel = ui.painel("CONFIG", cols=72)
    painel.kv("Perfil", perfil.nome_ativo() or "padrão")
    painel.kv("Arquivo", cfg_file)
    for key, val in vars(st).items():
        texto = str(val)
        if key == "proxy" and "@" in texto:
            texto = texto.split("@", 1)[0].rsplit(":", 1)[0] + ":<redacted>@…"
        painel.kv(key, texto)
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
    """Ações não-interativas do ``config``; None = cair no assistente."""
    from ultra_core.configuracao import ErroConfig, completar, definir, obter

    from tidal_dl.settings import CHAVES_EXTRAS, SECTION

    cfg_file = paths["config_file"]
    acao = getattr(args, "acao", None)
    if getattr(args, "show", False):
        acao = "show"
    if getattr(args, "reset", False):
        acao = "reset"
    if acao in (None, "reset"):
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
            acrescentadas = completar(cfg_file, SECTION, extras=CHAVES_EXTRAS)
            if acrescentadas:
                ui.ok(
                    "Chaves acrescentadas com o padrão (sem mudar o "
                    f"comportamento): {', '.join(acrescentadas)}"
                )
            else:
                ui.info("Nada a completar: todas as chaves já estão no config.ini.")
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
    from tidal_dl import fila as _fila

    if _fila.TOKEN not in fontes:
        return await tidal.download_urls(fontes, include_eps=include_eps)
    fila_obj = _fila.Fila(paths.get("fila_dir") or os.path.join(paths["config_path"], "fila"))
    problemas = [0]

    async def baixar(links: list[str]) -> None:
        summary = await tidal.download_urls(links, include_eps=include_eps)
        problemas[0] += summary["failed"]

    def ao_link(indice: int, total: int, esperando: int) -> None:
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
            problemas=lambda: problemas[0],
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
    tidal = TidalDL(settings, paths=paths)
    try:
        await tidal.initialize()
    except AuthenticationError as exc:
        ui.error(str(exc))
        return 1
    try:
        if command in ("user", "me"):
            return await cmd_user(tidal)
        if command == "dl":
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
            if args.QUERY:
                ok = await tidal.interactive(" ".join(args.QUERY), args.type)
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
        raise TidalDLException(f"comando desconhecido: {command}")
    finally:
        await tidal.aclose()
        for root in {settings.directory, settings.video_directory}:
            if os.path.isdir(root):
                clean_leftovers(root, TMP_PREFIX)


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


async def _async_main(argv: Optional[list[str]] = None) -> int:
    # Perfil de conta: já foi lido na importação (tidal_dl/__init__.py);
    # repetir aqui cobre quem chama async_main(argv) direto e transforma
    # nome inválido em erro limpo (código 2), sem cair no perfil padrão.
    try:
        perfil.preparar(list(argv) if argv is not None else sys.argv[1:])
    except perfil.PerfilErro as exc:
        ui.error(f"Erro: {exc}")
        return 2
    parser = build_parser()
    args = parser.parse_args(argv)
    ui.configure(quiet=args.quiet, verbose=args.verbose,
                 color=False if args.no_color else None)
    if getattr(args, "ui_layout", None):
        ui.configure(layout_interativo=args.ui_layout)
    nivel_log = getattr(args, "log_level", None)
    ui.install_logging(
        level=getattr(logging, nivel_log) if nivel_log else None
    )

    command = args.command
    paths = get_config_paths()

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
    if command == "config" and getattr(args, "acao", None) == "perfis":
        return _listar_perfis(paths["config_file"], bool(getattr(args, "json", False)))

    # `-r`/`--reset`: (re)cria o config.ini pelo assistente e sai. Também roda
    # sozinho na primeira vez (config.ini ainda não existe) -- a MENOS que
    # `-r`/`--reset` já tenha sido pedido explicitamente, para não rodar 2x.
    first_run = not os.path.isfile(paths["config_file"])
    # Comandos de leitura/manutenção não disparam o assistente de primeira
    # vez: `config path/get`, `completion`, `update` e `doctor` têm que
    # funcionar (e ser scriptáveis) antes de existir config.ini.
    sem_assistente = command in ("config", "completion", "update", "doctor", "check")
    if getattr(args, "reset", False) or (first_run and command and not sem_assistente):
        import argparse as _argparse

        rc = await cmd_config(_argparse.Namespace(show=False), paths)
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
                settings.proxy = args.proxy
            if getattr(args, "ui_layout", None):
                settings.interactive_layout = args.ui_layout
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
                return cmd_stats(paths)
            if kind == "config":
                return await cmd_config(args, paths)
            if kind == "completion":
                from tidal_dl.completion import gerar_completion

                ui.emit_always(gerar_completion(parser, args.shell), end="")
                return 0
            if kind == "update":
                from tidal_dl.atualizacao import cmd_update

                return cmd_update()
            if kind == "lyrics":
                from tidal_dl.lyrics_cmd import cmd_lyrics

                return await cmd_lyrics(args, directory=directory)
            if kind == "inspect":
                from tidal_dl.inspect_cmd import cmd_inspect

                return await cmd_inspect(args, directory=directory)
            if kind == "tags":
                from tidal_dl.tags_cmd import cmd_tags

                return await cmd_tags(args, directory=directory)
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
            from tidal_dl.library_cmd import cmd_library, cmd_scan

            if kind == "doctor":
                results = doctor.run_checks(
                    config_file=paths["config_file"], downloads_db=paths["tidal_db"],
                    library_db=paths["library_db"], directory=directory,
                    credentials_file=paths["credentials_file"],
                )
                if getattr(args, "json", False):
                    print(json.dumps(doctor.to_json(results), ensure_ascii=False, indent=2))
                    return 1 if any(r.level == doctor.FAIL for r in results) else 0
                return doctor.render(results)
            if not settings.write_sentinel:
                args.no_sentinel = True
            if kind == "scan":
                return await cmd_scan(
                    args, directory=directory, quality=settings.quality,
                    downloads_db=None if settings.no_database else paths["tidal_db"],
                )
            return await cmd_library(args, directory=directory)

        settings = _load_settings(paths, args)
        if settings.accent_color:
            ui.configure(accent=settings.accent_color)
        ui.configure(layout_interativo=settings.interactive_layout)
        if command in DOWNLOAD_CMDS or command in ("user", "me"):
            return await run_online(command, args, settings, paths)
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


def main() -> None:
    try:
        code = asyncio.run(async_main())
    except KeyboardInterrupt:
        ui.warn("\nInterrompido. Rode o mesmo comando de novo para retomar.")
        code = 130
    sys.exit(code)


if __name__ == "__main__":
    main()
