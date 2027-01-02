"""Ponte cross-platform para ``ultra_core.plataforma`` (PR #34 do núcleo).

O ultra-core já traz ``ultra_core.plataforma`` desde a 0.9.3 (parse
Windows, orçamento de caminho, pastas nativas, Termux, UTF-8/VT,
notificação opt-in, sinais, exemplos de hooks; pin atual
``ultra-core>=0.10.0,<0.11``): quando o núcleo instalado tem a API,
ela é usada como veio (fonte única da regra); com núcleo anterior,
vale a implementação local equivalente daqui.

Exceções deliberadas, sempre na reserva local mesmo com o núcleo:
``sinais_encerramento`` (o do núcleo restaura o handler anterior sem
conferir se alguém trocou o handler dentro do bloco, atropelando a
troca; aqui a restauração só acontece se o handler atual ainda for o
nosso, inclusive quando o anterior é ``SIG_DFL``/``SIG_IGN``),
``ajustar_caminho_total`` (no núcleo, o corte forçado de componente
multibyte com ponto preserva a "extensão" longa e nunca encolhe o
componente -- laço infinito que travou a suíte do qobuz no PR #92) e
``backup_sem_segredos``/``texto_sem_segredos`` (o equivalente do núcleo
usa outro nome de arquivo, ``config-backup-<carimbo>.ini``, e outra
redação; o contrato daqui, igual ao do qobuz, é
``config.ini.backup.ini`` com sufixo sem sobrescrever e redação de
proxy/webhook/ntfy e de continuação multilinha). Quando o núcleo
corrigir os dois, a delegação volta sem mudar chamador nenhum.

Tudo aqui é biblioteca padrão e roda no a-Shell/Termux: detecção e
pastas aceitam ``env``/``sistema``/``casa`` para simulação em teste,
sem depender de aparelho Windows/macOS/Android real.
"""

from __future__ import annotations

import contextlib
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import Any

try:  # núcleo novo (pós PR #34): a regra mora lá, a ponte só repassa
    import importlib as _importlib

    _nucleo: Any = _importlib.import_module("ultra_core.plataforma")
except Exception:  # ImportError no 0.9.2 publicado; qualquer falha degrada
    _nucleo = None


def nucleo_tem_plataforma() -> bool:
    """O ultra-core instalado já traz ``ultra_core.plataforma``?"""
    return _nucleo is not None


LIMITE_CAMINHO_WINDOWS = 260
LIMITE_COMPONENTE_BYTES = 255
# Extensões que o corte de caminho nunca pode perder (mídia/auxiliares).
_EXTENSOES_MIDIA = frozenset(
    {".flac", ".mp3", ".m4a", ".mp4", ".jpg", ".jpeg", ".png", ".lrc", ".txt", ".json", ".html"}
)

_ROTULOS = {
    "ios": "iOS/a-Shell",
    "termux": "Android/Termux",
    "windows": "Windows",
    "macos": "macOS",
    "linux": "Linux",
    "outro": "outro sistema",
}


def eh_windows(sistema: str | None = None) -> bool:
    if _nucleo is not None:
        return bool(_nucleo.eh_windows(sistema))
    return (sys.platform if sistema is None else sistema).startswith("win")


def detectar_dispositivo(
    env: Mapping[str, str] | None = None,
    sistema: str | None = None,
    casa: str | None = None,
) -> str:
    """``ios``/``termux``/``windows``/``macos``/``linux``/``outro``.

    Mesma ordem de sinais do núcleo: iOS/a-Shell (plataforma ``ios`` ou
    container no ``HOME``), Termux (``TERMUX_VERSION``, ``PREFIX`` ou
    casa com ``com.termux``), depois o ``sys.platform``. Os envs do
    próprio tidal (``TIDAL_DL_IOS_HOME``) também contam como iOS, para
    a simulação dos testes existentes continuar valendo.
    """
    if _nucleo is not None:
        aparelho = str(_nucleo.detectar_dispositivo(env, sistema, casa))
        if aparelho != "ios" and env is None and os.environ.get("TIDAL_DL_IOS_HOME"):
            return "ios"
        return aparelho
    ambiente = os.environ if env is None else env
    plataforma = sys.platform if sistema is None else sistema
    lar = os.path.expanduser("~") if casa is None else casa
    if (
        plataforma == "ios"
        or ambiente.get("TIDAL_DL_IOS_HOME")
        or (plataforma == "darwin" and "/Containers/Data/Application/" in lar.replace("\\", "/"))
        or "/Containers/Data/Application/" in ambiente.get("HOME", "").replace("\\", "/")
    ):
        return "ios"
    prefixo = ambiente.get("PREFIX", "")
    if (
        plataforma == "android"
        or ambiente.get("TERMUX_VERSION")
        or "com.termux" in prefixo
        or "com.termux" in lar
    ):
        return "termux"
    if plataforma.startswith("win"):
        return "windows"
    if plataforma == "darwin":
        return "macos"
    if plataforma.startswith("linux"):
        return "linux"
    return "outro"


def rotulo_dispositivo(dispositivo: str) -> str:
    if _nucleo is not None:
        return str(_nucleo.rotulo_dispositivo(dispositivo))
    return _ROTULOS.get(dispositivo, _ROTULOS["outro"])


# ---------------------------------------------------------------------------
# Comando em texto: shlex POSIX x regra do Windows
# ---------------------------------------------------------------------------


def dividir_comando(texto: str, *, windows: bool | None = None) -> list[str]:
    """Divide ``texto`` em argv na regra do sistema alvo.

    POSIX: ``shlex.split``. Windows: regra do ``CommandLineToArgvW``
    simplificada (espaço separa, aspa dupla agrupa, barra só escapa
    antes de aspa) -- ``C:\\Users\\...\\tdl.exe`` sai intacto, sem a
    aspa simples que o shlex POSIX inventaria.
    """
    if _nucleo is not None:
        return list(_nucleo.dividir_comando(texto, windows=windows))
    if not (eh_windows() if windows is None else windows):
        return shlex.split(texto)
    partes: list[str] = []
    atual: list[str] = []
    dentro_aspa = False
    tem_atual = False
    i = 0
    while i < len(texto):
        char = texto[i]
        if char == "\\":
            j = i
            while j < len(texto) and texto[j] == "\\":
                j += 1
            barras = j - i
            if j < len(texto) and texto[j] == '"':
                atual.append("\\" * (barras // 2))
                if barras % 2:
                    atual.append('"')
                else:
                    dentro_aspa = not dentro_aspa
                tem_atual = True
                i = j + 1
                continue
            atual.append("\\" * barras)
            tem_atual = True
            i = j
            continue
        if char == '"':
            dentro_aspa = not dentro_aspa
            tem_atual = True
        elif char in " \t" and not dentro_aspa:
            if tem_atual:
                partes.append("".join(atual))
                atual = []
                tem_atual = False
        else:
            atual.append(char)
            tem_atual = True
        i += 1
    if tem_atual:
        partes.append("".join(atual))
    return partes


_META_CMD = set(' \t"&|<>^%()')


def citar_argumento(argumento: str, *, windows: bool | None = None) -> str:
    """Um argumento citado para colar no shell do sistema alvo.

    No Windows, metacaractere do CMD (``&`` de URL, ``%``...) força
    aspa dupla em volta -- é o que CMD e PowerShell respeitam; o
    ``list2cmdline`` sozinho não protege do CMD.
    """
    if _nucleo is not None:
        return str(_nucleo.citar_argumento(argumento, windows=windows))
    if eh_windows() if windows is None else windows:
        if not argumento or any(c in _META_CMD for c in argumento):
            return '"' + argumento.replace('"', '\\"') + '"'
        return argumento
    return shlex.quote(argumento)


def juntar_comando(partes: Sequence[str], *, windows: bool | None = None) -> str:
    if _nucleo is not None:
        return str(_nucleo.juntar_comando(partes, windows=windows))
    return " ".join(citar_argumento(parte, windows=windows) for parte in partes)


def expandir_caminho(
    texto: str,
    *,
    env: Mapping[str, str] | None = None,
    casa: str | None = None,
) -> str:
    """Expande ``~``, ``%VAR%`` e ``$VAR``/``${VAR}``; desconhecida fica."""
    if _nucleo is not None:
        return str(_nucleo.expandir_caminho(texto, env=env, casa=casa))
    ambiente = os.environ if env is None else env
    resultado = str(texto).strip()
    if casa is not None and (resultado == "~" or resultado.startswith(("~/", "~\\"))):
        resultado = casa + resultado[1:]
    else:
        resultado = os.path.expanduser(resultado)

    def _trocar(nome: str, original: str) -> str:
        return ambiente.get(nome, original)

    saida: list[str] = []
    i = 0
    while i < len(resultado):
        char = resultado[i]
        if char == "%":
            fim = resultado.find("%", i + 1)
            if fim > i + 1:
                saida.append(_trocar(resultado[i + 1 : fim], resultado[i : fim + 1]))
                i = fim + 1
                continue
        if char == "$":
            if resultado[i + 1 : i + 2] == "{":
                fim = resultado.find("}", i + 2)
                if fim > i + 2:
                    saida.append(_trocar(resultado[i + 2 : fim], resultado[i : fim + 1]))
                    i = fim + 1
                    continue
            j = i + 1
            while j < len(resultado) and (resultado[j].isalnum() or resultado[j] == "_"):
                j += 1
            if j > i + 1:
                saida.append(_trocar(resultado[i + 1 : j], resultado[i:j]))
                i = j
                continue
        saida.append(char)
        i += 1
    return "".join(saida)


_PATHEXT_SEGURO = (".EXE", ".BAT", ".CMD", ".COM")


def resolver_executavel(
    nome: str,
    *,
    env: Mapping[str, str] | None = None,
    windows: bool | None = None,
    casa: str | None = None,
) -> str | None:
    """Caminho do executável ou ``None`` (nunca levanta).

    No Windows procura também as extensões do ``PATHEXT`` seguro
    (``.exe``/``.bat``/``.cmd``/``.com``): o ``tdl`` do pip é
    ``tdl.exe`` e procurar só ``tdl`` dizia "não instalado". Mesma
    regra do núcleo: o ``PATHEXT`` do ambiente só entra filtrado
    pela lista segura e a variante minúscula vem antes da
    maiúscula -- em filesystem sem distinção de caixa (NTFS/APFS),
    tentar ``.EXE`` primeiro casa com o ``ffmpeg.exe`` existente e
    devolve o caminho com a caixa errada.

    Entrada vazia, ``.`` ou relativa do PATH nunca entra: é a pasta
    atual implícita do Windows (binário plantado no cwd). Nome com
    separador é caminho explícito do usuário e continua valendo.
    """
    if _nucleo is not None:
        achado = _nucleo.resolver_executavel(nome, env=env, windows=windows, casa=casa)
        if achado is None:
            return None
        texto = str(achado)
        # O núcleo pode devolver caminho relativo vindo de entrada
        # relativa do PATH; nome pelado só vale com caminho absoluto.
        pelado = "/" not in str(nome) and "\\" not in str(nome)
        absoluto = (
            texto.startswith(("/", "\\"))
            or re.match(r"^[A-Za-z]:[\\/]", texto) is not None
            or os.path.isabs(texto)
        )
        return texto if absoluto or not pelado else None
    ambiente = os.environ if env is None else env
    win = eh_windows() if windows is None else windows
    bruto = expandir_caminho(str(nome).strip().strip('"'), env=ambiente, casa=casa)
    if not bruto:
        return None
    extensoes: tuple[str, ...] = ("",)
    if win and not os.path.splitext(bruto)[1]:
        pathext = ambiente.get("PATHEXT", "")
        do_env = tuple(
            ext if ext.startswith(".") else f".{ext}"
            for ext in (parte.strip().upper() for parte in pathext.split(";"))
            if ext
        )
        seguras = tuple(ext for ext in do_env if ext in _PATHEXT_SEGURO) or _PATHEXT_SEGURO
        # Minúscula antes da maiúscula: no Windows/APFS o FS ignora a
        # caixa e a primeira variante que casa é a devolvida; na
        # simulação em Linux o arquivo em maiúsculas também casa.
        variantes = tuple(dict.fromkeys([*(ext.lower() for ext in seguras), *seguras]))
        extensoes = ("", *variantes)
    if os.path.sep in bruto or (win and ("\\" in bruto or "/" in bruto)):
        for ext in extensoes:
            if os.path.isfile(bruto + ext):
                return bruto + ext
        return None
    separador = ";" if win else os.pathsep
    for pasta in ambiente.get("PATH", "").split(separador):
        if not pasta.strip():
            continue
        base = expandir_caminho(pasta.strip().strip('"'), env=ambiente, casa=casa)
        absoluto = (
            base.startswith(("/", "\\"))
            or re.match(r"^[A-Za-z]:[\\/]", base) is not None
            or os.path.isabs(base)
        )
        if not absoluto:
            continue  # cwd implícito/relativo do PATH: nunca
        for ext in extensoes:
            candidato = os.path.join(base, bruto + ext)
            if os.path.isfile(candidato) and (win or os.access(candidato, os.X_OK)):
                return candidato
    # Sem fallback shutil.which: ele reintroduzia o cwd pela entrada
    # vazia/relativa do PATH que a regra acima acabou de recusar.
    return None


# ---------------------------------------------------------------------------
# Pastas nativas por sistema
# ---------------------------------------------------------------------------


def _casa(env: Mapping[str, str], casa: str | None) -> str:
    if casa is not None:
        return casa
    return env.get("HOME") or env.get("USERPROFILE") or os.path.expanduser("~")


def pasta_config_nativa(
    app: str,
    *,
    env: Mapping[str, str] | None = None,
    sistema: str | None = None,
    casa: str | None = None,
    dispositivo: str | None = None,
) -> str:
    """Pasta de config nativa: ``%APPDATA%``, Application Support, XDG,
    Termux ``~/.config``, iOS ``~/Documents/.<app>`` (o tidal mantém o
    ``Documents/tidal-dl`` histórico no iOS; ver ``get_config_paths``).
    """
    if _nucleo is not None:
        return str(
            _nucleo.pasta_config_nativa(app, env=env, sistema=sistema, casa=casa, dispositivo=dispositivo)
        )
    ambiente = os.environ if env is None else env
    aparelho = dispositivo or detectar_dispositivo(ambiente, sistema, casa)
    lar = _casa(ambiente, casa)
    if aparelho == "ios":
        return os.path.join(lar, "Documents", f".{app}")
    if aparelho == "windows":
        base = ambiente.get("APPDATA") or os.path.join(lar, "AppData", "Roaming")
        return os.path.join(base, app)
    if aparelho == "macos":
        return os.path.join(lar, "Library", "Application Support", app)
    if aparelho == "termux":
        return os.path.join(lar, ".config", app)
    xdg = ambiente.get("XDG_CONFIG_HOME", "").strip()
    return os.path.join(xdg or os.path.join(lar, ".config"), app)


def pasta_cache_nativa(
    app: str,
    *,
    env: Mapping[str, str] | None = None,
    sistema: str | None = None,
    casa: str | None = None,
    dispositivo: str | None = None,
) -> str:
    if _nucleo is not None:
        return str(
            _nucleo.pasta_cache_nativa(app, env=env, sistema=sistema, casa=casa, dispositivo=dispositivo)
        )
    ambiente = os.environ if env is None else env
    aparelho = dispositivo or detectar_dispositivo(ambiente, sistema, casa)
    lar = _casa(ambiente, casa)
    if aparelho == "ios":
        return os.path.join(lar, "Documents", f".{app}", "cache")
    if aparelho == "windows":
        base = ambiente.get("LOCALAPPDATA") or os.path.join(lar, "AppData", "Local")
        return os.path.join(base, app, "Cache")
    if aparelho == "macos":
        return os.path.join(lar, "Library", "Caches", app)
    if aparelho == "termux":
        return os.path.join(lar, ".cache", app)
    xdg = ambiente.get("XDG_CACHE_HOME", "").strip()
    return os.path.join(xdg or os.path.join(lar, ".cache"), app)


def pasta_downloads_padrao(
    *,
    env: Mapping[str, str] | None = None,
    sistema: str | None = None,
    casa: str | None = None,
    dispositivo: str | None = None,
) -> str:
    """Destino padrão sugerido (não cria): Termux
    ``~/storage/shared/Download`` com ``termux-setup-storage`` já
    rodado, senão ``~/Downloads`` do app; iOS ``~/Documents``;
    Windows/macOS/Linux ``~/Downloads`` (XDG manda no Linux).
    """
    if _nucleo is not None:
        return str(
            _nucleo.pasta_downloads_padrao(env=env, sistema=sistema, casa=casa, dispositivo=dispositivo)
        )
    ambiente = os.environ if env is None else env
    aparelho = dispositivo or detectar_dispositivo(ambiente, sistema, casa)
    lar = _casa(ambiente, casa)
    if aparelho == "ios":
        return os.path.join(lar, "Documents")
    if aparelho == "termux":
        if os.path.isdir(os.path.join(lar, "storage")):
            return os.path.join(lar, "storage", "shared", "Download")
        return os.path.join(lar, "Downloads")
    if aparelho == "linux":
        xdg = ambiente.get("XDG_DOWNLOAD_DIR", "").strip()
        if xdg:
            return expandir_caminho(xdg, env=ambiente, casa=lar)
    return os.path.join(lar, "Downloads")


# ---------------------------------------------------------------------------
# Orçamento de caminho e colisão
# ---------------------------------------------------------------------------


def _bytes(texto: str) -> int:
    return len(texto.encode("utf-8"))


def _cortar_bytes(texto: str, limite: int) -> str:
    return texto.encode("utf-8")[:limite].decode("utf-8", errors="ignore").rstrip(" .")


def truncar_componente_bytes(nome: str, limite: int = LIMITE_COMPONENTE_BYTES) -> str:
    """Componente dentro de ``limite`` bytes, extensão preservada.

    Trunca no meio (``começo...fim``) para o fim do nome -- qualidade,
    ``[FLAC 24/96]``, versão -- continuar legível.
    """
    # Local sempre: com limite pequeno (12-15) a extensão continua
    # preservada -- sem ela a gravação de tags rejeita o arquivo.
    texto = unicodedata.normalize("NFC", str(nome))
    if _bytes(texto) <= limite:
        return texto
    raiz, ext = os.path.splitext(texto)
    if not ext or _bytes(ext) > 16 or raiz in ("", "."):
        raiz, ext = texto, ""
    orcamento = limite - _bytes(ext) - 3
    if orcamento < 8:
        if ext and limite > _bytes(ext) + 3:
            inicio = _cortar_bytes(raiz, limite - _bytes(ext) - 3)
            return f"{inicio}...{ext}" if inicio else f"...{ext}"
        if ext and limite > _bytes(ext):
            return _cortar_bytes(raiz, limite - _bytes(ext)) + ext
        return _cortar_bytes(texto, limite) or "_"
    inicio = _cortar_bytes(raiz, (orcamento * 2) // 3)
    resto = orcamento - _bytes(inicio)
    fim_bruto = raiz.encode("utf-8")[-resto:].decode("utf-8", errors="ignore") if resto > 0 else ""
    fim = fim_bruto.lstrip(" .")
    while fim and unicodedata.combining(fim[0]):
        fim = fim[1:]
    resultado = f"{inicio}...{fim}{ext}" if fim else f"{inicio}...{ext}"
    return resultado if _bytes(resultado) <= limite else _cortar_bytes(resultado, limite)


def chave_colisao(caminho: str) -> str:
    """Chave de colisão NFC + casefold: como Windows/APFS enxergam."""
    if _nucleo is not None:
        return str(_nucleo.chave_colisao(caminho))
    texto = unicodedata.normalize("NFC", str(caminho)).replace("\\", "/")
    return "/".join(parte.casefold() for parte in texto.split("/"))


def resolver_colisao(caminho: str, existentes: Iterable[str] | None = None) -> str:
    """``caminho`` livre de colisão case-insensitive/NFC-NFD (`` (2)``...).

    Sem ``existentes``, lê a pasta do destino quando ela existe.
    """
    # Local sempre: o sufixo " (n)" entra DENTRO do limite de bytes do
    # componente (encurta a raiz), senão o segundo download falha ao
    # salvar um nome já no teto.
    destino = unicodedata.normalize("NFC", str(caminho))
    if existentes is None:
        pasta = os.path.dirname(os.path.abspath(destino))
        try:
            ocupados = {chave_colisao(os.path.join(pasta, nome)) for nome in os.listdir(pasta)}
        except OSError:
            ocupados = set()
        alvo = chave_colisao(os.path.abspath(destino))
    else:
        lista = list(existentes)
        ocupados = {chave_colisao(item) for item in lista}
        ocupados |= {chave_colisao(os.path.basename(item)) for item in lista}
        alvo = chave_colisao(destino)
        if chave_colisao(os.path.basename(destino)) in ocupados:
            alvo = chave_colisao(os.path.basename(destino))
    if alvo not in ocupados:
        return destino
    raiz, ext = os.path.splitext(destino)
    pasta_destino, folha_raiz = os.path.split(raiz)
    for numero in range(2, 1000):
        sufixo = f" ({numero}){ext}"
        folha = folha_raiz
        if _bytes(folha + sufixo) > LIMITE_COMPONENTE_BYTES:
            folha = _cortar_bytes(folha, LIMITE_COMPONENTE_BYTES - _bytes(sufixo))
        candidato = os.path.join(pasta_destino, folha + sufixo) if pasta_destino else folha + sufixo
        chaves = {chave_colisao(candidato), chave_colisao(os.path.basename(candidato))}
        if not chaves & ocupados:
            return candidato
    return destino


def ajustar_caminho_total(
    base: str,
    relativo: str,
    *,
    limite_total: int | None = None,
    sistema: str | None = None,
    limite_componente: int = LIMITE_COMPONENTE_BYTES,
    ultimo_e_arquivo: bool = False,
) -> str:
    """``base/relativo`` dentro do orçamento do sistema.

    Cada componente cabe em ``limite_componente`` bytes; no Windows
    (ou com ``limite_total``) o total cabe em 260 caracteres,
    truncando o componente relativo mais longo. Base sozinha maior
    que o orçamento é ``ValueError`` claro -- truncar a base mandaria
    o download para outra pasta sem avisar. ``ultimo_e_arquivo``
    distingue arquivo de pasta (devin-ai no PR #134): só no arquivo a
    extensão é obrigatória; pasta corta preservando começo e fim
    distintivos do título, mesmo se ele termina em ``.mp3``.
    """
    # Local sempre, sem delegar ao núcleo 0.9.3: lá o corte forçado
    # multibyte não garante progresso e o laço vira infinito (ver topo
    # do módulo). O laço daqui distribui o corte entre os componentes
    # em vez de esmagar um só até perder a extensão quando
    # base+álbum+faixa estouram muito o orçamento, e cada iteração
    # reduz o total estritamente.
    win = eh_windows(sistema)
    teto = limite_total if limite_total is not None else (LIMITE_CAMINHO_WINDOWS if win else None)
    base_limpa = str(base).rstrip("/\\") or str(base)
    partes = [
        truncar_componente_bytes(parte, limite_componente)
        for parte in str(relativo).replace("\\", "/").split("/")
        if parte not in ("", ".")
    ]
    if not partes:
        return base_limpa
    separador = "\\" if win else os.path.sep

    def montar() -> str:
        return separador.join([base_limpa, *partes])

    if teto is None:
        return montar()
    if len(base_limpa) + 1 + len(partes) > teto:
        raise ValueError(
            f"pasta base longa demais para o limite de {teto} caracteres: {base_limpa!r} "
            f"({len(base_limpa)} caracteres); escolha uma pasta mais curta"
        )
    while len(montar()) > teto:
        excesso = len(montar()) - teto
        # Corta o componente mais longo, mas um passo só nunca derruba
        # um componente abaixo de 24 caracteres enquanto outro ainda
        # pode ceder (distribui o corte e preserva a extensão). Sem
        # componente acima de 24, o piso cai: o alvo é o que falta
        # (mínimo 4 caracteres; abaixo disso o erro é claro) -- cada
        # iteração reduz o total, nunca gira no mesmo corte
        # (devin-ai #117). O piso antigo de 12 levantava ValueError
        # num componente multibyte curto que cabia truncado (caso do
        # qobuz PR #93: base de 249 + "夜に駆ける.完全生産限定盤").
        longos = [i for i, parte in enumerate(partes) if len(parte) > 24]
        if longos:
            indice = max(longos, key=lambda i: len(partes[i]))
            alvo_chars = max(24, len(partes[indice]) - excesso)
        else:
            indice = max(range(len(partes)), key=lambda i: len(partes[i]))
            alvo_chars = len(partes[indice]) - excesso
            if alvo_chars < 4:
                raise ValueError(
                    f"caminho não cabe em {teto} caracteres mesmo truncando: {montar()!r}; "
                    "escolha uma pasta base mais curta"
                )
        atual = partes[indice]
        if not (ultimo_e_arquivo and indice == len(partes) - 1):
            # Pasta (ou componente do meio): começo + fim, p/ títulos
            # que só diferem no sufixo não colidirem na mesma pasta
            # (a sincronização moveria faixas da playlist errada). O
            # comprimento não passa do corte por bytes de antes: em
            # título misto ASCII/multibyte ele deixava a pasta bem
            # abaixo do teto, com espaço p/ o prefixo [IN PROGRESS]
            # e p/ o nome da faixa; consumir os 260 na pasta impede
            # salvar qualquer faixa (devin-ai no PR #134).
            por_bytes = truncar_componente_bytes(atual, max(4, _bytes(atual) * alvo_chars // len(atual)))
            alvo_pasta = min(alvo_chars, len(por_bytes)) if len(por_bytes) >= 4 else alvo_chars
            if alvo_pasta >= 7:
                inicio = (alvo_pasta - 3 + 1) // 2
                fim = alvo_pasta - 3 - inicio
                novo = f"{atual[:inicio]}...{atual[-fim:]}"
            else:
                novo = f"{atual[: alvo_pasta - 3]}..."
            partes[indice] = novo
            continue
        novo = truncar_componente_bytes(atual, max(4, _bytes(atual) * alvo_chars // len(atual)))
        if len(novo) >= len(atual) or len(novo) > alvo_chars:
            raiz, ext = os.path.splitext(atual)
            if ext and _bytes(ext) <= 16 and alvo_chars > len(ext):
                # Extensão de verdade (curta) nunca cai: reticências
                # são opcionais, a extensão de mídia não é -- sem ela
                # o temporário herda o sufixo errado e a gravação de
                # tags rejeita a faixa (devin-ai no PR #134). Com
                # pouco espaço, corta a raiz sem reticências.
                if alvo_chars >= len(ext) + 4:
                    novo = f"{raiz[: alvo_chars - len(ext) - 3]}...{ext}"
                else:
                    novo = raiz[: alvo_chars - len(ext)].rstrip(" .") + ext
            elif ext and ext.lower() in _EXTENSOES_MIDIA:
                raise ValueError(
                    f"caminho não cabe em {teto} caracteres preservando a extensão "
                    f"{ext}: {montar()!r}; escolha uma pasta base mais curta"
                )
            else:
                # "Extensão" longa demais p/ o alvo (ponto no meio de
                # título multibyte): começo + fim, sem tratar o
                # sufixo como extensão -- senão o corte não encolhe.
                if alvo_chars >= 7:
                    inicio = (alvo_chars - 3 + 1) // 2
                    fim = alvo_chars - 3 - inicio
                    novo = f"{atual[:inicio]}...{atual[-fim:]}"
                else:
                    novo = f"{atual[: alvo_chars - 3]}..."
        if len(novo) >= len(atual):  # progresso garantido, sem laço infinito
            raise ValueError(
                f"caminho não cabe em {teto} caracteres mesmo truncando: {montar()!r}; "
                "escolha uma pasta base mais curta"
            )
        partes[indice] = novo
    return montar()


def _dentro_do_orcamento(caminho: str, sistema: str | None) -> str:
    """Encurta a folha (preservando sufixo/extensão) p/ o total caber."""
    if not eh_windows(sistema) or len(caminho) <= LIMITE_CAMINHO_WINDOWS:
        return caminho
    pasta, folha = os.path.split(caminho)
    excesso = len(caminho) - LIMITE_CAMINHO_WINDOWS
    raiz, ext = os.path.splitext(folha)
    # O sufixo de colisão " (n)" nunca é cortado: sem ele o segundo
    # arquivo sobrescreve o primeiro.
    casamento = re.search(r" \(\d+\)$", raiz)
    sufixo = casamento.group(0) if casamento else ""
    if sufixo:
        raiz = raiz[: -len(sufixo)]
    corte = max(4, len(raiz) - excesso)
    return os.path.join(pasta, raiz[:corte].rstrip(" .") + sufixo + ext)


def _resolver_dentro_do_orcamento(ajustado: str, nomes: list[str], sistema: str | None) -> str:
    """Sufixo de colisão + orçamento total, re-checando após o corte.

    O corte final pode fazer dois nomes numerados virarem o mesmo
    destino: cada candidato é conferido contra a pasta depois de
    cortado, e o próximo sufixo entra se colidir.
    """
    pasta = os.path.dirname(os.path.abspath(ajustado))
    ocupados = [os.path.join(pasta, nome) for nome in nomes]
    chaves = {chave_colisao(nome) for nome in nomes}
    for _ in range(50):
        candidato = _dentro_do_orcamento(resolver_colisao(ajustado, ocupados), sistema)
        if chave_colisao(os.path.basename(candidato)) not in chaves:
            return candidato
        ocupados.append(candidato)
    return candidato


def caminho_final(
    base: str,
    relativo: str,
    *,
    sistema: str | None = None,
    reutilizar_sufixo: bool = False,
    ultimo_e_arquivo: bool | None = None,
    nomes_existentes: Iterable[str] | None = None,
) -> str:
    """Caminho de destino pronto: orçamento + colisão resolvida.

    Colisão só é resolvida contra nome DIFERENTE que o sistema
    enxerga como o mesmo (caixa/NFC-NFD): o próprio caminho já
    existente é o arquivo da retomada/dedup e volta como veio --
    quem decide pular/sobrescrever é o downloader, não esta função.
    Exceção: nome encurtado pelo orçamento que já existe pode ser de
    OUTRO item que encurtou para o mesmo nome; aí vale o próximo
    sufixo livre (a identidade do existente é conferida no dedup).
    ``reutilizar_sufixo`` (pasta de álbum/playlist): a pasta com
    sufixo já criada é reutilizada em vez de ganhar outro sufixo a
    cada sincronização.
    """
    # Pasta de álbum/playlist (reutilizar_sufixo) não é arquivo; os
    # demais chamadores montam destino de arquivo.
    if ultimo_e_arquivo is None:
        ultimo_e_arquivo = not reutilizar_sufixo
    ajustado = ajustar_caminho_total(base, relativo, sistema=sistema, ultimo_e_arquivo=ultimo_e_arquivo)
    pasta = os.path.dirname(os.path.abspath(ajustado))
    if nomes_existentes is not None:
        # Quem chama já listou a pasta (índice do downloader): não
        # listar de novo por candidato/extensão.
        nomes = list(nomes_existentes)
    else:
        try:
            nomes = os.listdir(pasta)
        except OSError:
            return ajustado
    folha = os.path.basename(ajustado)
    alvo = chave_colisao(folha)
    pedido = os.path.basename(str(relativo).replace("\\", "/").rstrip("/"))
    if any(nome == folha for nome in nomes):
        # Encurtado pelo orçamento (folha menor que o pedido NFC) pode
        # ser de outro item: próximo sufixo livre. Igual (inclusive
        # pedido em NFD) é ele mesmo: retomada, sem sufixo.
        encurtado = folha != unicodedata.normalize("NFC", pedido)
        if not encurtado or reutilizar_sufixo:
            return ajustado
        return _resolver_dentro_do_orcamento(ajustado, nomes, sistema)
    if any(chave_colisao(nome) == alvo for nome in nomes):
        raiz, ext = os.path.splitext(folha)
        if reutilizar_sufixo:
            # O nome gravado pode ter sido encurtado p/ o sufixo caber:
            # procura pelo nome que o resolvedor realmente gerou.
            gerado = os.path.basename(resolver_colisao(ajustado, [ajustado]))
            for nome in nomes:
                if chave_colisao(nome) == chave_colisao(gerado) and os.path.isdir(os.path.join(pasta, nome)):
                    return os.path.join(pasta, nome)
        return _resolver_dentro_do_orcamento(ajustado, nomes, sistema)
    return ajustado


# ---------------------------------------------------------------------------
# Terminal: UTF-8 + VT no Windows
# ---------------------------------------------------------------------------


def preparar_terminal(
    *,
    sistema: str | None = None,
    fluxos: Sequence[Any] | None = None,
) -> dict[str, Any]:
    """UTF-8 nos fluxos e VT no Windows; devolve o estado aplicado.

    ``errors="replace"``: caractere fora do encoding vira ``?`` em vez
    de derrubar o comando (o clássico do CMD em cp1252 com ``✔``).
    Idempotente e best-effort; nunca levanta.
    """
    if _nucleo is not None:
        return dict(_nucleo.preparar_terminal(sistema=sistema, fluxos=fluxos))
    win = eh_windows(sistema)
    vt = False
    if win:
        try:
            import ctypes

            windll = getattr(ctypes, "windll", None)
            if windll is None:  # só existe no Windows de verdade
                raise OSError("ctypes.windll ausente")
            kernel32 = windll.kernel32
            for handle_id in (-11, -12):
                handle = kernel32.GetStdHandle(handle_id)
                modo = ctypes.c_ulong()
                if kernel32.GetConsoleMode(handle, ctypes.byref(modo)):
                    kernel32.SetConsoleMode(handle, modo.value | 0x0004)
            vt = True
        except Exception:
            vt = False
    utf8 = True
    for fluxo in fluxos if fluxos is not None else (sys.stdout, sys.stderr):
        reconfigurar = getattr(fluxo, "reconfigure", None)
        if reconfigurar is None:
            continue
        try:
            reconfigurar(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            utf8 = False
    return {"windows": win, "vt": vt, "utf8": utf8}


def estado_terminal(
    *,
    env: Mapping[str, str] | None = None,
    sistema: str | None = None,
    fluxo: Any = None,
) -> dict[str, Any]:
    """Estado do terminal para o doctor (sem tocar em nada)."""
    if _nucleo is not None:
        return dict(_nucleo.estado_terminal(env=env, sistema=sistema, fluxo=fluxo))
    ambiente = os.environ if env is None else env
    saida = sys.stdout if fluxo is None else fluxo
    encoding = str(getattr(saida, "encoding", "") or "")
    return {
        "tty": bool(getattr(saida, "isatty", lambda: False)()),
        "encoding": encoding,
        "utf8": encoding.lower().replace("-", "") == "utf8",
        "no_color": "NO_COLOR" in ambiente,
        "term": ambiente.get("TERM", ""),
        "vt": bool(
            ambiente.get("WT_SESSION")
            or ambiente.get("ANSICON")
            or ambiente.get("TERM_PROGRAM")
            or not eh_windows(sistema)
        ),
    }


# ---------------------------------------------------------------------------
# Notificação opt-in, sinais e hooks
# ---------------------------------------------------------------------------


def comando_notificacao(
    titulo: str,
    mensagem: str,
    *,
    dispositivo: str | None = None,
    env: Mapping[str, str] | None = None,
    sistema: str | None = None,
    casa: str | None = None,
) -> list[str] | None:
    if _nucleo is not None:
        comando = _nucleo.comando_notificacao(
            titulo, mensagem, dispositivo=dispositivo, env=env, sistema=sistema, casa=casa
        )
        return None if comando is None else list(comando)
    aparelho = dispositivo or detectar_dispositivo(env, sistema, casa)
    if aparelho == "termux":
        return ["termux-notification", "--title", titulo, "--content", mensagem]
    if aparelho == "macos":
        seguro = mensagem.replace('"', "'")
        titulo_seguro = titulo.replace('"', "'")
        return ["osascript", "-e", f'display notification "{seguro}" with title "{titulo_seguro}"']
    if aparelho == "linux":
        return ["notify-send", titulo, mensagem]
    if aparelho == "windows":
        script = (
            "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
            "ContentType = WindowsRuntime] > $null; "
            "$xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
            "[Windows.UI.Notifications.ToastTemplateType]::ToastText02); "
            "$textos = $xml.GetElementsByTagName('text'); "
            "$textos.Item(0).AppendChild($xml.CreateTextNode('" + titulo.replace("'", "''") + "')) > $null; "
            "$textos.Item(1).AppendChild($xml.CreateTextNode('"
            + mensagem.replace("'", "''")
            + "')) > $null; "
            "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('tidal-dl')"
            ".Show([Windows.UI.Notifications.ToastNotification]::new($xml))"
        )
        return ["powershell", "-NoProfile", "-Command", script]
    return None


def notificar(
    titulo: str,
    mensagem: str,
    *,
    habilitado: bool = False,
    dispositivo: str | None = None,
    env: Mapping[str, str] | None = None,
    runner: Callable[..., Any] | None = None,
) -> bool:
    """Notifica **só** com opt-in explícito; falha nunca levanta."""
    if not habilitado:
        return False
    if _nucleo is not None:
        return bool(
            _nucleo.notificar(
                titulo, mensagem, habilitado=habilitado, dispositivo=dispositivo, env=env, runner=runner
            )
        )
    comando = comando_notificacao(titulo, mensagem, dispositivo=dispositivo, env=env)
    if comando is None:
        return False
    executar = runner or subprocess.run
    try:
        resultado = executar(
            comando,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return getattr(resultado, "returncode", 1) == 0


def restaurar_handler_sinal(numero: int, nosso: Any, anterior: Any) -> bool:
    """Restaura ``anterior`` só se o handler atual ainda for ``nosso``.

    Troca feita dentro do bloco (outro guard, biblioteca, usuário)
    nunca é atropelada pela restauração. ``anterior`` pode ser
    callable, ``SIG_DFL`` ou ``SIG_IGN`` -- os três voltam como
    estavam. ``None`` (handler instalado fora do Python, que
    ``signal.signal`` não aceita de volta) cai p/ ``SIG_DFL``: deixar
    o nosso instalado vazaria o guard p/ o resto do processo.
    Fora da thread principal/sem o sinal, devolve False sem levantar.
    """
    try:
        atual = signal.getsignal(numero)
    except (ValueError, OSError, AttributeError):
        return False
    if atual is not nosso:
        return False
    try:
        signal.signal(numero, signal.SIG_DFL if anterior is None else anterior)
    except (ValueError, OSError, AttributeError, TypeError):
        return False
    return True


@contextlib.contextmanager
def sinais_encerramento(
    callback: Callable[[int], None],
    *,
    sinais: Sequence[int] | None = None,
) -> Iterator[None]:
    """SIGTERM/SIGINT chamam ``callback(sinal)`` durante o bloco.

    Fora da thread principal vira no-op; restaura os handlers
    anteriores ao sair, mesmo com exceção -- sem atropelar troca de
    handler feita dentro do bloco (ver ``restaurar_handler_sinal``).
    Sempre a reserva local, mesmo com o núcleo: a versão dele ainda
    restaura sem conferir a troca.
    """
    alvos = list(sinais) if sinais is not None else [signal.SIGTERM, signal.SIGINT]
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    anteriores: dict[int, Any] = {}

    def _handler(numero: int, _frame: Any) -> None:
        callback(numero)

    try:
        for numero in alvos:
            with contextlib.suppress(OSError, ValueError, AttributeError):
                anteriores[numero] = signal.signal(numero, _handler)
        yield
    finally:
        for numero, anterior in anteriores.items():
            restaurar_handler_sinal(numero, _handler, anterior)


def exemplos_hooks() -> str:
    """Exemplos de hook por shell (PowerShell, CMD, bash/zsh, Termux).

    Os dados do evento vão por variável de ambiente (``TIDAL_DL_*``),
    nunca interpolados na linha de comando -- caminho com espaço/aspa
    não quebra o hook.
    """
    # Sempre o texto local: as variáveis são as do tidal (TIDAL_DL_*),
    # não as genéricas ULTRA_* do exemplo do núcleo.
    return "\n".join(
        [
            "Hooks são comandos seus rodados ao fim de cada item; o programa",
            "passa o caminho e o estado por variáveis de ambiente",
            "(TIDAL_DL_EVENTO, TIDAL_DL_PASTA, TIDAL_DL_TITULO) e nunca por",
            "interpolação na linha de comando.",
            "",
            "PowerShell (Windows), no config.ini:",
            '  on_finish = powershell -NoProfile -Command "Add-Content $HOME\\tidal.log $env:TIDAL_DL_PASTA"',
            "",
            "CMD (Windows), no config.ini:",
            '  on_finish = cmd /c echo %TIDAL_DL_PASTA% >> "%USERPROFILE%\\tidal.log"',
            "",
            "bash/zsh (macOS/Linux), no config.ini:",
            "  on_finish = printf '%s\\n' \"$TIDAL_DL_PASTA\" >> ~/tidal.log",
            "",
            "Termux (Android, com Termux:API), no config.ini:",
            '  on_finish = termux-notification --title tidal-dl --content "$TIDAL_DL_PASTA"',
            "",
            "Caminho com espaço/aspas vai só na variável: hook que monta",
            "comando com o caminho entre aspas no texto quebra no primeiro",
            "álbum com aspa no nome.",
        ]
    )


# ---------------------------------------------------------------------------
# Backup/export do config sem segredos
# ---------------------------------------------------------------------------

_RE_SENSIVEL = re.compile(
    r"(token|password|senha|secret|cookie|auth|credential|api[_-]?key|proxy)", re.IGNORECASE
)
# Destinos secretos dos hooks do tidal: a URL do webhook e o tópico
# ntfy são credencial na prática (quem tem, posta no canal).
_CHAVES_SECRETAS = frozenset({"proxy", "webhook_url", "ntfy", "ntfy_token", "plex_token", "jellyfin_api_key"})
_RE_LINHA_CHAVE = re.compile(r"^(?P<recuo>\s*)(?P<chave>[^=:\[#][^=:]*?)(?P<sep>\s*[=:]\s*)(?P<valor>.*)$")


def texto_sem_segredos(texto: str) -> str:
    """Texto do INI com valor de chave sensível trocado por ``<redacted>``.

    Vale qualquer chave cujo nome pareça credencial (``*_token``,
    ``*_secret``...), incluindo continuação recuada do valor: backup
    é para compartilhar/restaurar preferência, nunca sessão. O
    ``proxy`` sai com valor vazio, não ``<redacted>``: restaurado, o
    marcador viraria um endereço de proxy inválido e bloquearia os
    downloads (devin-ai no PR #134); vazio volta ao proxy do ambiente.
    """
    # Sempre local: a tabela do núcleo não conhece os destinos
    # secretos do tidal (proxy com credencial, webhook_url/ntfy).
    linhas: list[str] = []
    redigindo = False
    recuo_chave = 0
    for linha in texto.splitlines():
        # Continuação de valor é recuo MAIOR que o da chave; opção
        # seguinte com o mesmo recuo é preferência, não segredo.
        recuo = len(linha) - len(linha.lstrip(" \t"))
        if redigindo and linha.strip() and recuo > recuo_chave:
            continue
        redigindo = False
        casamento = _RE_LINHA_CHAVE.match(linha)
        if casamento:
            chave = casamento.group("chave").strip().lower()
            if chave in _CHAVES_SECRETAS or _RE_SENSIVEL.search(chave):
                redigindo = True
                recuo_chave = len(casamento.group("recuo"))
                if casamento.group("valor").strip():
                    marcador = "" if chave == "proxy" or chave.endswith("_proxy") else "<redacted>"
                    linha = (
                        f"{casamento.group('recuo')}{casamento.group('chave')}"
                        f"{casamento.group('sep')}{marcador}"
                    ).rstrip()
                linhas.append(linha)
                continue
        linhas.append(linha)
    return "\n".join(linhas) + ("\n" if texto.endswith("\n") else "")


def backup_sem_segredos(caminho: str, destino: str | None = None) -> str:
    """Backup do config sem segredos, atômico e privado; devolve o destino.

    Sem ``destino``, grava ao lado como ``config.ini.backup.ini``
    (mesmo contrato do qobuz; colisão ganha sufixo `` (2)``).
    Destino explícito que já existe -- inclusive o próprio config
    ativo -- é ``FileExistsError``: backup nunca sobrescreve.
    """
    # Sempre local, sem delegar ao núcleo 0.9.3 (nome de arquivo e
    # redação diferentes; ver topo do módulo).
    with open(caminho, encoding="utf-8") as arquivo:
        texto = arquivo.read()
    if destino is None:
        destino = f"{caminho}.backup.ini"
        raiz, ext = os.path.splitext(destino)
        numero = 2
        while os.path.exists(destino):
            destino = f"{raiz} ({numero}){ext}"
            numero += 1
    if os.path.exists(destino):
        raise FileExistsError(f"o destino do backup já existe: {destino}")
    from tidal_dl.auxiliares.utils import atomic_write_text

    atomic_write_text(destino, texto_sem_segredos(texto), mode=0o600)
    return destino


# ---------------------------------------------------------------------------
# Abrir a pasta no gerenciador de arquivos (--abrir-pasta)
# ---------------------------------------------------------------------------


def comando_abrir_pasta(
    caminho: str,
    *,
    dispositivo: str | None = None,
    env: Mapping[str, str] | None = None,
    sistema: str | None = None,
    casa: str | None = None,
) -> list[str] | None:
    """Comando do gerenciador de arquivos, ou ``None`` sem rota (iOS)."""
    aparelho = dispositivo or detectar_dispositivo(env, sistema, casa)
    if aparelho == "windows":
        return ["explorer", caminho]
    if aparelho == "macos":
        return ["open", caminho]
    if aparelho == "termux":
        return ["termux-open", caminho]
    if aparelho == "linux":
        return ["xdg-open", caminho]
    return None


def abrir_pasta(
    caminho: str,
    *,
    dispositivo: str | None = None,
    runner: Callable[..., Any] | None = None,
) -> bool:
    """Abre ``caminho`` no gerenciador de arquivos; falha nunca levanta."""
    comando = comando_abrir_pasta(caminho, dispositivo=dispositivo)
    if comando is None or not os.path.isdir(caminho):
        return False
    executar = runner or subprocess.Popen
    try:
        executar(comando, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return False
    return True


__all__ = [
    "LIMITE_CAMINHO_WINDOWS",
    "LIMITE_COMPONENTE_BYTES",
    "abrir_pasta",
    "ajustar_caminho_total",
    "backup_sem_segredos",
    "caminho_final",
    "chave_colisao",
    "citar_argumento",
    "comando_abrir_pasta",
    "comando_notificacao",
    "detectar_dispositivo",
    "dividir_comando",
    "eh_windows",
    "estado_terminal",
    "exemplos_hooks",
    "expandir_caminho",
    "juntar_comando",
    "notificar",
    "nucleo_tem_plataforma",
    "pasta_cache_nativa",
    "pasta_config_nativa",
    "pasta_downloads_padrao",
    "preparar_terminal",
    "resolver_colisao",
    "resolver_executavel",
    "restaurar_handler_sinal",
    "rotulo_dispositivo",
    "sinais_encerramento",
    "texto_sem_segredos",
    "truncar_componente_bytes",
]
