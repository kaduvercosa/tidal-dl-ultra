"""Assistente de primeira configuração em 6 etapas (desenho aprovado).

Ordem: boas-vindas, cor de destaque (já aplicada e gravada), login
embutido, pasta, qualidade, nomes e preferências, com resumo e
confirmação no fim. Uma pergunta por bloco, prompt ``- `` na linha
seguinte, título de etapa/comandos/rótulos antes de ``:`` em
``accent_color`` e explicações na cor padrão do terminal -- o mesmo
desenho organizado do assistente do qobuz-dl-ultra, com etapas
numeradas.

Interromper (Ctrl+C/EOF) não perde o que já foi feito: a cor e o login
ficam gravados e a chave ``assistente_incompleto`` no config.ini guarda
a próxima etapa, para a execução seguinte retomar sem repetir cor nem
login. As respostas das etapas 3-6 só são gravadas no resumo confirmado.
"""

from __future__ import annotations

import asyncio
import configparser
import os
from typing import Optional

from tidal_dl import ui
from tidal_dl.api.auth import (
    METHOD_DEVICE,
    METHOD_PKCE,
    PKCE_REDIRECT_URI,
    Credentials,
    CredentialStore,
    login_device,
    login_pkce,
    uses_local_pkce_callback,
)
from tidal_dl.auxiliares.utils import (
    is_ios,
    normalizar_pasta_download,
    render_template,
    validate_template,
)
from tidal_dl.configuracao import perfil
from tidal_dl.configuracao.constants import (
    FOLDER_PLACEHOLDERS,
    QUALITY_LABELS,
    TRACK_PLACEHOLDERS,
)
from tidal_dl.configuracao.settings import SECTION, TidalDLSettings
from tidal_dl.nucleo.exceptions import AuthenticationError, ConfigError
from tidal_dl.rede.net import create_client, proxy_efetivo

CHAVE_INCOMPLETO = "assistente_incompleto"


class _Interrompido(Exception):
    """Ctrl+C/EOF/recusa no assistente: saída limpa, código 130."""


# ---------------------------------------------------------------------------
# Marca de assistente incompleto (retomada sem repetir cor/login)
# ---------------------------------------------------------------------------


def etapa_pendente(config_file: str) -> int:
    """Próxima etapa a retomar (2 ou 3), ou 0 se o assistente terminou."""
    try:
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(config_file, encoding="utf-8")
        valor = cfg.get(SECTION, CHAVE_INCOMPLETO, fallback="", raw=True)
        etapa = int(str(valor).strip())
    except (configparser.Error, OSError, ValueError):
        return 0
    return etapa if etapa in (2, 3) else 0


def _gravar_parcial(st: TidalDLSettings, config_file: str, proxima_etapa: int) -> None:
    """Grava o config atual + a marca de retomada (cor/login já feitos)."""
    st.save(config_file)
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(config_file, encoding="utf-8")
    if not cfg.has_section(SECTION):
        cfg.add_section(SECTION)
    cfg.set(SECTION, CHAVE_INCOMPLETO, str(proxima_etapa))
    with open(config_file, "w", encoding="utf-8") as arquivo:
        cfg.write(arquivo)
    os.chmod(config_file, 0o600)


def _limpar_marca(config_file: str) -> None:
    try:
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(config_file, encoding="utf-8")
        if cfg.remove_option(SECTION, CHAVE_INCOMPLETO):
            with open(config_file, "w", encoding="utf-8") as arquivo:
                cfg.write(arquivo)
            os.chmod(config_file, 0o600)
    except (configparser.Error, OSError):
        pass


# ---------------------------------------------------------------------------
# Desenho: título de etapa, rótulos e comandos em accent, resto padrão
# ---------------------------------------------------------------------------


def _accent(texto: str) -> str:
    return f"{ui.padrao.accent.escape}{texto}{ui.c(ui_reset())}"


def ui_reset() -> str:
    from ultra_core.ui.cor import RESET

    return RESET


def _rotulo(texto: str) -> str:
    """``Rótulo: resto`` com o trecho antes dos ``:`` em accent."""
    cabeca, sep, cauda = texto.partition(":")
    if not sep:
        return texto
    return _accent(cabeca + ":") + cauda


def _titulo_etapa(numero: int, nome: str) -> None:
    from ultra_core.ui.cor import NEGRITO

    ui.emit_always("")
    ui.emit_always(
        f"{ui.padrao.accent.escape}{ui.c(NEGRITO)}[ ETAPA {numero} DE 6 · {nome} ]{ui.c(ui_reset())}"
    )
    ui.emit_always("")


def linhas_qr_login(url: str, largura: int) -> list[str]:
    """QR do login por dispositivo (segno), só em tela larga.

    Desenho aprovado por Eduardo (2026-12-22): tela larga mostra o QR
    com endereço e código em texto logo abaixo; iPhone/tela estreita
    mostra só endereço clicável e código, sem QR. O QR é gerado
    localmente só da URL pública de autorização, nunca de token.
    Sem segno instalado, degrada para só endereço/código.
    """
    if largura < 64 or not url:
        return []
    try:
        import io

        import segno

        saida = io.StringIO()
        segno.make(url, error="m").terminal(out=saida, compact=True)
        texto = saida.getvalue()
    except Exception:
        return []
    linhas = [linha.rstrip() for linha in str(texto).splitlines() if linha.strip()]
    from tidal_dl.auxiliares.utilidades import largura_texto

    if not linhas or max(largura_texto(linha) for linha in linhas) > largura - 4:
        return []
    return linhas


def _caixa(titulo: str, linhas: list[str]) -> None:
    for linha in ui.padrao.caixa(titulo, linhas):
        ui.emit_always(linha)


def _perguntar(*linhas: str) -> str:
    """Um bloco de pergunta: texto, linha em branco não, prompt ``- ``.

    EOF/Ctrl+C viram :class:`_Interrompido` (sem traceback).
    """
    for linha in linhas:
        ui.emit_always(linha)
    try:
        return input(f"{ui.padrao.accent.escape}- {ui.c(ui_reset())}").strip()
    except (EOFError, KeyboardInterrupt) as exc:
        raise _Interrompido from exc


def _escolha(pergunta: list[str], opcoes: dict[str, str], padrao: str) -> str:
    """Pergunta de escolha numerada; repete até uma opção válida."""
    while True:
        resposta = _perguntar(*pergunta) or padrao
        if resposta in opcoes:
            return resposta
        ui.emit_always("")
        ui.warn(f"Digite um número de {min(opcoes)} a {max(opcoes)}.")
        ui.emit_always("")


def _sim_nao(pergunta: str, padrao_sim: bool = True) -> bool:
    resposta = _perguntar(pergunta).lower()
    if not resposta:
        return padrao_sim
    return resposta.startswith(("s", "y"))


# ---------------------------------------------------------------------------
# Etapa 1: cor de destaque (seletor do ultra-core, título da etapa)
# ---------------------------------------------------------------------------


def escolher_cor(atual: str = "") -> str:
    """Seletor de ``accent_color`` do ultra-core, já no desenho das etapas.

    Presets + RGB personalizado + preview escuro/claro; Enter mantém o
    preset atual quando a cor já é um deles. A cor escolhida já vale na
    sessão (``ui.configure(accent=...)``) para as etapas seguintes.
    """
    from ultra_core.ui import PRESETS_ACCENT, escolher_accent

    atual_idx = next(
        (i for i, preset in enumerate(PRESETS_ACCENT, 1) if preset.rgb == atual),
        0,
    )

    def ler(prompt: str) -> str:
        texto = prompt.strip().rstrip(":").strip()
        if atual_idx and "Escolha" in texto:
            texto = texto.replace("[Enter = 1 padrão]", f"[Enter = {atual_idx} atual]")
            resposta = _perguntar("", texto)
            return resposta or str(atual_idx)
        return _perguntar("", texto)

    def escrever(texto: str) -> None:
        for linha in texto.splitlines():
            limpa = linha.strip()
            if limpa.startswith("[ COR DE DESTAQUE"):
                _titulo_etapa(1, "COR DE DESTAQUE")
            elif limpa.startswith("Aparece em nomes de faixas"):
                ui.emit_always("    Aparece em comandos, títulos e rótulos.")
                ui.emit_always("    As explicações ficam na cor padrão do terminal.")
            else:
                ui.emit_always(linha)

    try:
        escolhida = escolher_accent(
            ler=ler,
            escrever=escrever,
            cor=ui.color_enabled(),
            largura=ui.raw_width(),
        )
    except (EOFError, KeyboardInterrupt) as exc:
        raise _Interrompido from exc
    ui.configure(accent=escolhida)
    return escolhida


def _nome_cor(rgb: str) -> str:
    from ultra_core.ui import PRESETS_ACCENT

    for preset in PRESETS_ACCENT:
        if preset.rgb == rgb:
            return preset.nome.replace(" (padrão)", "")
    return f"Personalizada ({rgb})" if rgb else "Azul Aço (padrão)"


# ---------------------------------------------------------------------------
# Etapa 2: login embutido (mesmo miolo do comando `login`)
# ---------------------------------------------------------------------------


def _onde_token(where: str) -> str:
    return "cofre de senhas do sistema" if where == "keyring" else where


async def fazer_login(
    settings: TidalDLSettings,
    paths: dict,
    metodo: str,
    http=None,
) -> tuple[Credentials, str]:
    """Login PKCE ou por dispositivo, com a tela em caixa das etapas.

    Devolve ``(credenciais, onde_gravou)``. Levanta
    :class:`AuthenticationError`/:class:`ValueError` em falha e
    :class:`_Interrompido` em Ctrl+C/EOF.
    """
    store = CredentialStore(paths["credentials_file"], use_keyring=not settings.disable_keyring)
    http = http or create_client(proxy=proxy_efetivo(settings))
    try:
        if metodo == METHOD_DEVICE:

            def show_code(url: str, code: str) -> None:
                _caixa(
                    "LOGIN POR CÓDIGO DE DISPOSITIVO",
                    [
                        "Abra o link abaixo, entre na conta e confirme",
                        "o código:",
                    ],
                )
                # Link no retângulo LINKS, na mesma largura das caixas
                # do assistente, quebrando visualmente dentro dele
                # (bordas intactas, nada vaza) e um link só: cada
                # segmento OSC 8 para a URI inteira, mesmo id. Sem
                # cor/TTY ou no espelho do Atalho, sai inteiro fora da
                # caixa, copiável (fallback igual ao do qobuz).
                for linha_qr in linhas_qr_login(url, ui.raw_width()):
                    ui.emit_always(f"  {linha_qr}")
                ui.painel_links([("Confirmar o código no Tidal", url)], cols=48, sempre=True)
                ui.emit_always(f"  {_rotulo(f'Código: {code}')}")
                ui.emit_always("")
                ui.emit_always("Aguardando autorização...")

            creds = await login_device(http, show_code=show_code, sleep=asyncio.sleep)
        else:

            def show_url(url: str) -> None:
                if uses_local_pkce_callback():
                    instrucoes = [
                        "1  O navegador abrirá para você entrar e autorizar.",
                        "2  O retorno será capturado automaticamente.",
                        "   Se o callback local não funcionar, haverá",
                        "   opção de colar a URL manualmente.",
                        "Redirect registrado no app:",
                        f"   {PKCE_REDIRECT_URI}",
                    ]
                else:
                    instrucoes = [
                        "1  Abra a URL abaixo no navegador.",
                        "2  Entre na sua conta Tidal e autorize.",
                        "3  A página final dá erro ou fica em branco: é",
                        "   normal. Copie a URL da barra de endereço;",
                        "   ela começa com",
                        "   tidal.com/android/login/auth?code=",
                    ]
                _caixa(
                    "LOGIN PELO NAVEGADOR",
                    instrucoes,
                )
                # Link no retângulo LINKS, na mesma largura das caixas
                # do assistente, quebrando visualmente dentro dele
                # (bordas intactas, nada vaza) e um link só: cada
                # segmento OSC 8 para a URI inteira, mesmo id. Sem
                # cor/TTY ou no espelho do Atalho, sai inteiro fora da
                # caixa, copiável (fallback igual ao do qobuz).
                ui.painel_links([("Entrar no Tidal pelo navegador", url)], cols=48, sempre=True)
                if not uses_local_pkce_callback():
                    ui.emit_always("Se o app do Tidal abrir sozinho,")
                    ui.emit_always("abra o link em outro navegador")
                    ui.emit_always("ou em aba anônima.")
                    ui.emit_always("")

            def on_error(mensagem: str) -> None:
                # Erro de colagem em bloco próprio, sem colar no prompt;
                # a pergunta se repete sem refazer o login.
                ui.emit_always("")
                ui.warn(mensagem)
                ui.emit_always("")

            async def ask() -> str:
                return _perguntar("Se necessário, cole a URL completa do retorno")

            creds = await login_pkce(http, show_url=show_url, ask_redirect=ask, on_error=on_error)
    except (EOFError, KeyboardInterrupt) as exc:
        raise _Interrompido from exc
    finally:
        await http.aclose()
    where = store.save(creds)
    return creds, where


def _login_existente(settings: TidalDLSettings, paths: dict) -> Optional[Credentials]:
    """Login já salvo (keyring ou arquivo), mesmo se o INI desliga o keyring."""
    store = CredentialStore(
        paths["credentials_file"],
        use_keyring=not settings.disable_keyring or not is_ios(),
    )
    try:
        return store.load()
    except Exception:
        return None


def _armazenamento_definido(config_file: str) -> bool:
    """True se disable_keyring já foi escolhido (ambiente ou INI original).

    Precisa ser lido ANTES da gravação parcial da etapa 1, que escreve
    todas as chaves (inclusive esta, com o padrão) no config.ini.
    """
    if "TIDAL_DL_DISABLE_KEYRING" in os.environ:
        return True
    try:
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(config_file, encoding="utf-8")
        return cfg.has_option(SECTION, "disable_keyring")
    except configparser.Error:
        return False


def _perguntar_armazenamento(st: TidalDLSettings, config_file: str, ja_definido: bool = False) -> None:
    """Keyring × credentials.json, como no qobuz (nota no a-Shell)."""
    if is_ios():
        st.disable_keyring = True
        ui.emit_always(
            "No a-Shell não há cofre de senhas: o token fica em "
            "credentials.json (0600), dentro do sandbox do app."
        )
        ui.emit_always("")
        return
    # Só pergunta se a escolha ainda não foi feita (INI ou ambiente).
    if ja_definido:
        return
    padrao = "2" if st.disable_keyring else "1"
    escolha = _escolha(
        [
            "Onde guardar o token do login?",
            "",
            "  1  Cofre de senhas do sistema (recomendado)",
            "  2  Arquivo credentials.json (0600), ao lado do config.ini",
            "",
            f"Escolha (1-2) [Enter = {padrao}]",
        ],
        {"1": "keyring", "2": "arquivo"},
        padrao,
    )
    st.disable_keyring = escolha == "2"
    ui.emit_always("")


async def _etapa_login(
    st: TidalDLSettings,
    paths: dict,
    http=None,
    armazenamento_definido: bool = False,
) -> tuple[Optional[Credentials], str]:
    """Etapa 2 inteira. Devolve (credenciais ou None se pulou, método)."""
    _titulo_etapa(2, "LOGIN")
    existente = _login_existente(st, paths)
    if existente is not None:
        metodo_txt = (
            "pelo navegador (Hi-Res liberado)"
            if existente.auth_method == METHOD_PKCE
            else "por dispositivo (só AAC)"
        )
        ui.emit_always(
            f"Você já está logado (usuário {existente.user_id}, país {existente.country_code}, {metodo_txt})."
        )
        ui.emit_always("")
        if _sim_nao("Manter este login? [Enter = sim, n = trocar]"):
            return existente, existente.auth_method
        ui.emit_always("")
    while True:
        escolha = _escolha(
            [
                "Como você quer entrar na sua conta Tidal?",
                "",
                "  1  Pelo navegador (recomendado)",
                "     Libera Lossless e Hi-Res.",
                "  2  Por código de dispositivo",
                "     Mais simples, mas limita a AAC 320 kbps.",
                "  3  Pular por enquanto",
                "     Você configura o resto e entra depois com: " + _accent("tidal-dl login"),
                "",
                "Escolha (1-3) [Enter = 1]",
            ],
            {"1": METHOD_PKCE, "2": METHOD_DEVICE, "3": "pular"},
            "1",
        )
        ui.emit_always("")
        if escolha == "3":
            ui.emit_always("Sem login por enquanto. Para entrar depois: " + _accent("tidal-dl login"))
            return None, ""
        metodo = METHOD_PKCE if escolha == "1" else METHOD_DEVICE
        _perguntar_armazenamento(st, paths["config_file"], ja_definido=armazenamento_definido)
        try:
            creds, where = await fazer_login(st, paths, metodo, http=http)
        except (AuthenticationError, ValueError) as exc:
            ui.emit_always("")
            ui.error(f"Login falhou: {exc}")
            ui.emit_always("")
            if _sim_nao("Tentar de novo? [Enter = sim, n = pular]"):
                ui.emit_always("")
                continue
            return None, ""
        ui.emit_always("")
        ui.ok("Login feito.")
        metodo_txt = (
            "pelo navegador (Hi-Res liberado)"
            if creds.auth_method == METHOD_PKCE
            else "por dispositivo (só AAC)"
        )
        ui.emit_always(
            "    " + _rotulo(f"Conta: usuário {creds.user_id} · país {creds.country_code} · {metodo_txt}")
        )
        ui.emit_always("    " + _rotulo(f"Token salvo em: {_onde_token(where)}"))
        return creds, creds.auth_method


# ---------------------------------------------------------------------------
# Etapas 3-6
# ---------------------------------------------------------------------------


def _pasta_valida(pergunta: str, atual: str) -> str:
    """Pergunta uma pasta, cria/valida na hora e repete se inutilizável."""
    while True:
        valor = _perguntar(f"{pergunta} [{atual}]") or atual
        try:
            # "~/..." no a-Shell é ~/Documents (o ~ do shell), não a
            # raiz do container do $HOME do Python -- expanduser cru
            # criava na raiz e o makedirs morria com EPERM em loop.
            caminho = normalizar_pasta_download(valor, pergunta)
        except ValueError as exc:
            ui.emit_always("")
            ui.warn(str(exc))
            ui.emit_always("")
            continue
        try:
            os.makedirs(caminho, exist_ok=True)
        except OSError as exc:
            ui.emit_always("")
            ui.warn(f"Não consegui criar {caminho}: {exc}")
            ui.emit_always("")
            continue
        if not os.path.isdir(caminho) or not os.access(caminho, os.W_OK):
            ui.emit_always("")
            ui.warn(f"{caminho} não é uma pasta gravável. Escolha outra.")
            ui.emit_always("")
            continue
        ui.emit_always("")
        return caminho


def _etapa_pastas(st: TidalDLSettings) -> None:
    _titulo_etapa(3, "PASTA DE DOWNLOADS")
    ui.emit_always("Onde os álbuns baixados vão ficar?")
    ui.emit_always("")
    st.directory = _pasta_valida("Pasta", st.directory)
    st.video_directory = _pasta_valida("Pasta de vídeo", st.video_directory)


def _etapa_qualidade(st: TidalDLSettings, metodo_login: str) -> None:
    _titulo_etapa(4, "QUALIDADE")
    if metodo_login == METHOD_DEVICE:
        ui.emit_always("Seu login é por dispositivo: o áudio fica limitado a AAC 320 kbps.")
        ui.emit_always("")
    linhas = [f"  {k}  {v}" for k, v in QUALITY_LABELS.items()]
    escolha = _escolha(
        [*linhas, "", f"Qualidade de áudio [Enter = {st.quality}]"],
        {str(k): str(k) for k in QUALITY_LABELS},
        str(st.quality),
    )
    st.quality = int(escolha)
    ui.emit_always("")
    while True:
        vq = (
            (
                _perguntar(f"Qualidade de vídeo: low, medium ou high [Enter = {st.video_quality.lower()}]")
                or st.video_quality.lower()
            )
            .strip()
            .lower()
        )
        if vq in ("low", "medium", "high"):
            st.video_quality = vq.upper()
            break
        ui.emit_always("")
        ui.warn("Digite low, medium ou high.")
        ui.emit_always("")


_EXEMPLO_PASTA = {
    "release_type": "Album",
    "album_artist": "Daft Punk",
    "album_title": "Random Access Memories",
    "year": "2013",
    "quality_tag": "FLAC 24/96",
    "album_url": "https://tidal.com/browse/album/123",
    "artist": "Daft Punk",
    "title": "Give Life Back to Music",
}
_EXEMPLO_FAIXA = {
    "track_number": "01",
    "track_title_base": "Give Life Back to Music",
    "track_title": "Give Life Back to Music",
    "explicit": "",
    "artist": "Daft Punk",
    "album_artist": "Daft Punk",
    "album_title": "Random Access Memories",
    "disc_number": "1",
    "year": "2013",
    "bit_depth": "24",
    "sampling_rate": "96",
    "isrc": "USQX91300105",
}


def _formato(pergunta: str, atual: str, permitidos, exemplo_valores: dict) -> str:
    while True:
        exemplo = render_template(atual, exemplo_valores).strip()
        valor = (
            _perguntar(
                pergunta,
                "  " + _rotulo(f"Atual: {atual}"),
                "  " + _rotulo(f"Exemplo: {exemplo}"),
            )
            or atual
        )
        ruins = validate_template(valor, permitidos)
        if valor.strip() and not ruins:
            ui.emit_always("")
            return valor
        ui.emit_always("")
        if ruins:
            ui.warn(
                "Placeholder desconhecido: " + ", ".join(ruins) + ". "
                "Válidos: " + ", ".join(sorted(permitidos))
            )
        else:
            ui.warn("O formato não pode ficar vazio.")
        ui.emit_always("")


def _etapa_nomes(st: TidalDLSettings) -> None:
    _titulo_etapa(5, "NOMES DAS PASTAS E FAIXAS")
    st.folder_format = _formato(
        "Formato da pasta do álbum",
        st.folder_format,
        FOLDER_PLACEHOLDERS,
        _EXEMPLO_PASTA,
    )
    st.track_format = _formato("Formato da faixa", st.track_format, TRACK_PLACEHOLDERS, _EXEMPLO_FAIXA)


def _etapa_preferencias(st: TidalDLSettings) -> None:
    _titulo_etapa(6, "PREFERÊNCIAS")
    st.lyrics = _sim_nao(
        f"Baixar letras junto com as faixas? (s/n) [Enter = {'s' if st.lyrics else 'n'}]",
        padrao_sim=st.lyrics,
    )
    ui.emit_always("")
    if st.lyrics:
        # Desenho aprovado: padrão Não, aviso explícito antes da pergunta.
        # Na reconfiguração, Enter preserva a escolha já gravada.
        atual = bool(getattr(st, "lyrics_auto_translation", False))
        ui.emit_always("A tradução automática usa o Google Tradutor web não oficial:")
        ui.emit_always("as linhas da letra são enviadas ao Google, e ela só entra")
        ui.emit_always("quando nenhuma fonte traz tradução humana.")
        ui.emit_always("")
        st.lyrics_auto_translation = _sim_nao(
            f"Tradução automática: {'[ Sim ] Não' if atual else '[ Não ] Sim'} "
            f"(s/n) [Enter = {'s' if atual else 'n'}]",
            padrao_sim=atual,
        )
        ui.emit_always("")
    else:
        # Sem letras, tradução automática não faz sentido: fica desligada.
        st.lyrics_auto_translation = False
    # Desenho aprovado: padrão Não; Enter preserva na reconfiguração.
    atual_canvas = bool(getattr(st, "animated_cover", False))
    st.animated_cover = _sim_nao(
        f"Capa animada: {'[ Sim ] Não' if atual_canvas else '[ Não ] Sim'} "
        f"(s/n) [Enter = {'s' if atual_canvas else 'n'}]",
        padrao_sim=atual_canvas,
    )
    ui.emit_always("")
    while True:
        bruto = _perguntar(
            "Downloads ao mesmo tempo (1 a 16)",
            "  1 baixa um por vez, com barra de progresso.",
            f"  Mais que 1 baixa em paralelo, com a árvore de faixas. [Enter = {st.max_workers}]",
        ) or str(st.max_workers)
        if bruto.isdigit() and 1 <= int(bruto) <= 16:
            st.max_workers = int(bruto)
            break
        ui.emit_always("")
        ui.warn("Digite um número de 1 a 16.")
        ui.emit_always("")
    ui.emit_always("")
    while True:
        layout = (
            (
                _perguntar(
                    "Layout da busca interativa: auto, cartao, compacto ou "
                    f"tabela [Enter = {st.interactive_layout}]"
                )
                or st.interactive_layout
            )
            .strip()
            .lower()
        )
        if layout in ("auto", "cartao", "compacto", "tabela"):
            st.interactive_layout = layout
            break
        ui.emit_always("")
        ui.warn("Digite auto, cartao, compacto ou tabela.")
        ui.emit_always("")


# ---------------------------------------------------------------------------
# Boas-vindas, resumo e o assistente inteiro
# ---------------------------------------------------------------------------


def _boas_vindas(retomando: int) -> None:
    linhas: list[str] = []
    nome_perfil = perfil.nome_ativo()
    if nome_perfil:
        linhas.append(_rotulo(f"Perfil: {nome_perfil} (novo)"))
        linhas.append("")
    linhas.append("São 6 etapas rápidas:")
    linhas.append("")
    for numero, nome in (
        (1, "Cor de destaque"),
        (2, "Login na sua conta Tidal"),
        (3, "Pasta de downloads"),
        (4, "Qualidade"),
        (5, "Nomes das pastas e faixas"),
        (6, "Preferências"),
    ):
        linhas.append(f"  {numero}  {nome}")
    linhas.append("")
    linhas.append("Enter aceita o valor sugerido.")
    linhas.append("Ctrl+C sai sem perder o que já foi feito.")
    if retomando:
        linhas.append("")
        linhas.append(f"Retomando da etapa {retomando}: cor e login já feitos não se repetem.")
    _caixa("TIDAL-DL-ULTRA · PRIMEIRA CONFIGURAÇÃO", linhas)
    ui.emit_always("")
    if not _sim_nao("Começar? [Enter = sim]"):
        raise _Interrompido


def _resumo(st: TidalDLSettings, creds: Optional[Credentials], metodo_login: str) -> bool:
    if creds is not None:
        login_txt = f"usuário {creds.user_id} · país {creds.country_code}"
    elif metodo_login:
        login_txt = metodo_login
    else:
        login_txt = "pulado — " + _accent("tidal-dl login") + " depois"
    pares = [
        ("Cor:", _nome_cor(st.accent_color)),
        ("Login:", login_txt),
        ("Pasta:", st.directory),
        ("Vídeo:", st.video_directory),
        ("Qualidade:", f"{st.quality} = {QUALITY_LABELS[st.quality]}"),
        (
            "Nomes:",
            render_template(st.folder_format, _EXEMPLO_PASTA).strip(),
        ),
        (
            "Letras:",
            (
                "sim · tradução automática: "
                + ("sim" if getattr(st, "lyrics_auto_translation", False) else "não")
            )
            if st.lyrics
            else "não",
        ),
        (
            "Capa animada:",
            "sim" if getattr(st, "animated_cover", False) else "não",
        ),
        ("Paralelos:", str(st.max_workers)),
        ("Layout:", st.interactive_layout),
    ]
    linhas = [f"{_accent(rotulo.ljust(12))}{valor}" for rotulo, valor in pares]
    ui.emit_always("")
    _caixa("RESUMO", linhas)
    ui.emit_always("")
    return _sim_nao("Salvar esta configuração? [Enter = sim, n = sair sem salvar]")


def _proximos_passos(cfg_file: str) -> None:
    ui.emit_always("")
    ui.ok(f"Configuração salva em {cfg_file}")
    ui.emit_always("")
    ui.emit_always(_rotulo("Próximos passos:"))
    for comando, texto in (
        ("tidal-dl search daft punk", "procura e baixa pelo menu"),
        ("tidal-dl dl <URL do Tidal>", "baixa direto pelo link"),
        ("tidal-dl doctor", "confere se está tudo certo"),
    ):
        ui.emit_always(f"  {_accent(comando.ljust(28))}{texto}")


async def executar(
    paths: dict,
    *,
    confirmar_reset: bool = False,
    http=None,
) -> int:
    """Roda o assistente de 6 etapas. 0 = salvo, 130 = interrompido."""
    cfg_file = paths["config_file"]
    retomando = etapa_pendente(cfg_file)
    if confirmar_reset and not retomando and os.path.isfile(cfg_file):
        ui.emit_always("Isto recria o config.ini e apaga as opções atuais.")
        ui.emit_always("")
        try:
            if not _sim_nao("Continuar? [s/N]", padrao_sim=False):
                ui.info("Nada foi alterado.")
                return 0
        except _Interrompido:
            ui.emit_always("")
            ui.warn("Configuração interrompida. Nada foi alterado.")
            return 130
        ui.emit_always("")
    try:
        st = TidalDLSettings.from_config(cfg_file)
    except ConfigError as exc:
        ui.warn(f"{exc} -- começando dos padrões.")
        st = TidalDLSettings()
    if st.accent_color:
        ui.configure(accent=st.accent_color)
    creds: Optional[Credentials] = None
    metodo_login = ""
    armazenamento_definido = _armazenamento_definido(cfg_file)
    try:
        _boas_vindas(retomando)
        if retomando <= 1:
            st.accent_color = escolher_cor(st.accent_color)
            _gravar_parcial(st, cfg_file, proxima_etapa=2)
        if retomando <= 2:
            creds, metodo_login = await _etapa_login(
                st,
                paths,
                http=http,
                armazenamento_definido=armazenamento_definido,
            )
            _gravar_parcial(st, cfg_file, proxima_etapa=3)
        else:
            # Retomada depois do login: reconhece o que já está salvo
            # para o resumo, sem pedir login de novo.
            creds = _login_existente(st, paths)
            metodo_login = creds.auth_method if creds else ""
        _etapa_pastas(st)
        _etapa_qualidade(st, metodo_login)
        _etapa_nomes(st)
        _etapa_preferencias(st)
        if not _resumo(st, creds, metodo_login):
            ui.emit_always("")
            ui.info(
                "Nada mais foi salvo. Cor e login já feitos ficam guardados; rode tidal-dl -r para continuar."
            )
            return 130
        try:
            st.validate()
        except ConfigError as exc:
            ui.error(str(exc))
            return 1
        st.save(cfg_file)
        _limpar_marca(cfg_file)
        ui.configure(accent=st.accent_color, layout_interativo=st.interactive_layout)
        _proximos_passos(cfg_file)
        return 0
    except _Interrompido:
        ui.emit_always("")
        ui.warn("Configuração interrompida. Rode tidal-dl -r para continuar.")
        return 130
