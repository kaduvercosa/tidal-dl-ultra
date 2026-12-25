"""Utilitários puros do tidal-dl-ultra (sem rede, sem mutagen).

Tudo aqui roda em qualquer ambiente, inclusive a-Shell/iOS: só biblioteca
padrão. Espelha o papel do utils.py do qobuz-dl-ultra.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
from collections.abc import Iterable
from typing import Any, Awaitable, Callable, Optional, TypeVar
from urllib.parse import urlsplit

from tidal_dl.configuracao.constants import IMAGE_URL, OK_MAX_CHARACTER_LENGTH, VIDEO_COVER_URL

logger = logging.getLogger(__name__)
T = TypeVar("T")

# ---------------------------------------------------------------------------
# Plataforma / caminhos
# ---------------------------------------------------------------------------


def is_ios() -> bool:
    """True em iOS/iPadOS (a-Shell): $HOME dentro de Containers/Data/Application."""
    if os.environ.get("TIDAL_DL_IOS_HOME"):
        return True
    if os.environ.get("TIDAL_DL_NO_IOS_AUTODETECT") == "1":
        return False
    # replace: HOME com separador "\" (simulação no Windows) casa igual.
    return "Containers/Data/Application" in os.environ.get("HOME", "").replace("\\", "/")


def _caminho_absoluto(texto: str) -> bool:
    """Absoluto no sistema atual OU caminho POSIX com raiz (``/...``).

    Desde o Python 3.13, ``ntpath.isabs("/private/...")`` é False no
    Windows (só unidade/UNC conta): um caminho gravado no a-Shell e
    lido na simulação Windows parecia relativo, a autocorreção de
    container antigo não disparava e o externo POSIX era juntado à
    base virando ``C:\\var\\...``. Caminho com raiz POSIX é absoluto
    para as regras de pasta daqui em qualquer sistema.
    """
    return os.path.isabs(texto) or texto.startswith("/")


def deduplicar_pastas(pastas: Iterable[Any], *, exigir_existente: bool = False) -> list[str]:
    """Pastas distintas, sem descendente de outra já listada.

    Arquivo vira a pasta dele. Cada caminho distinto é resolvido no
    sistema de arquivos UMA vez (``realpath``+``normcase``: symlink e
    caixa do Windows/macOS colapsam) e a ancestralidade é consulta a
    conjunto subindo os pais da chave canônica -- nunca resolver os
    anteriores de novo a cada inclusão. Era quadrático: playlist
    baixada como álbuns com 500 pastas gastava ~9,5 s só nisto, mesmo
    sem ``--abrir-pasta`` (devin-ai #158). Ordem de primeira aparição
    preservada; ancestral que aparece depois substitui os
    descendentes na posição dele.
    """
    brutas: list[str] = []
    vistas: set[str] = set()
    for bruta in pastas:
        pasta = str(bruta or "").strip()
        if pasta and os.path.isfile(pasta):
            pasta = os.path.dirname(pasta)
        if not pasta or pasta in vistas:
            continue
        if exigir_existente and not os.path.isdir(pasta):
            continue
        vistas.add(pasta)
        brutas.append(pasta)
    if len(brutas) <= 1:
        return brutas
    chaves = {pasta: os.path.normcase(os.path.realpath(pasta)) for pasta in brutas}
    # Menor chave primeiro: ancestral (prefixo mais curto) entra antes
    # dos descendentes, que então acham o pai no conjunto.
    mantidas: set[str] = set()
    for pasta in sorted(brutas, key=lambda p: len(chaves[p])):
        chave = chaves[pasta]
        if chave in mantidas:
            continue
        pai = os.path.dirname(chave)
        dentro = False
        while pai and pai != chave:
            if pai in mantidas:
                dentro = True
                break
            chave_pai = pai
            pai = os.path.dirname(pai)
            if pai == chave_pai:
                break
        if not dentro:
            mantidas.add(chave)
    resultado: list[str] = []
    emitidas: set[str] = set()
    for pasta in brutas:
        chave = chaves[pasta]
        if chave in mantidas and chave not in emitidas:
            emitidas.add(chave)
            resultado.append(pasta)
    return resultado


def _user_config_dir() -> str:
    """Pasta-mãe da config nativa do sistema (sem depender de platformdirs).

    Windows ``%APPDATA%``, macOS ``~/Library/Application Support``,
    Linux XDG/``~/.config``, Termux ``~/.config`` -- a mesma pasta que
    o platformdirs devolvia, agora pela ponte cross-platform (núcleo
    quando ele publicar, fallback local enquanto não). O iOS não passa
    por aqui: ``get_config_paths`` mantém ``~/Documents/tidal-dl``,
    o caminho histórico visível no Arquivos.
    """
    from tidal_dl.compatibilidade.plataforma import pasta_config_nativa

    return os.path.dirname(pasta_config_nativa("tidal-dl"))


def _pastas_config_legadas() -> list[str]:
    """Pastas ``tidal-dl`` de instalações anteriores à regra nativa.

    Windows com platformdirs gravava em ``%LOCALAPPDATA%`` (Local, não
    o Roaming nativo); macOS sem o extra gravava em ``~/.config``.
    Trocar a pasta sem olhar o legado fazia a atualização parecer
    instalação nova, órfã de config/sessão/bancos (devin-ai #117).
    """
    from tidal_dl.compatibilidade.plataforma import detectar_dispositivo

    aparelho = detectar_dispositivo()
    candidatas: list[str] = []
    if aparelho == "windows":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            candidatas.append(os.path.join(local, "tidal-dl"))
    elif aparelho == "macos":
        candidatas.append(os.path.join(os.path.expanduser("~"), ".config", "tidal-dl"))
    try:  # platformdirs instalado pode apontar p/ outro lugar ainda
        import platformdirs

        candidatas.append(os.path.join(platformdirs.user_config_dir(), "tidal-dl"))
    except Exception:
        pass
    return candidatas


def _fila_dir_compartilhado() -> str:
    """Pasta da fila única compartilhada (ver auxiliares/fila.py)."""
    from tidal_dl.auxiliares.fila import diretorio_padrao

    return diretorio_padrao()


def get_config_paths(perfil: str | None = None) -> dict:
    """Resolve os caminhos de config (Windows, Linux/macOS e iOS/a-Shell).

    Ordem: ``CONFIG_DIR`` > ``TIDAL_DL_IOS_HOME`` > auto-detecção do a-Shell
    (``~/Documents``) > padrão do sistema. Mesma lógica do qobuz-dl-ultra.
    ``perfil`` explícito (``""`` = padrão, ``"casa"`` = esse perfil)
    resolve a subpasta dele sem ler nem trocar o ambiente -- é o que a
    consulta de nome de um item da fila usa (o perfil vai no item);
    ``None`` (padrão) é o perfil ativo do processo, como sempre.
    """
    ios_home = os.environ.get("TIDAL_DL_IOS_HOME")
    config_dir = os.environ.get("CONFIG_DIR")
    if not config_dir:
        if ios_home:
            config_dir = ios_home
        elif is_ios():
            # normpath: HOME terminando em ".../Documents/.." (shell do
            # a-Shell) não vira ".../Documents/../Documents".
            config_dir = os.path.normpath(os.path.join(os.environ["HOME"], "Documents"))
        else:
            config_dir = _user_config_dir()
    # Perfil de conta (--perfil NOME): outra subpasta, com config.ini,
    # credenciais e bancos próprios. A fila NÃO é do perfil: é única e
    # compartilhada (udl/Qobuz/Tidal), o perfil vai gravado no item.
    # Sem perfil, o caminho é o de sempre (ver perfil.py).
    from tidal_dl.configuracao import perfil as _perfil

    raiz_nativa = os.path.join(config_dir, "tidal-dl")
    config_path = (
        _perfil.subpasta(raiz_nativa) if perfil is None else _perfil.subpasta_de(raiz_nativa, perfil)
    )
    if not os.environ.get("CONFIG_DIR") and not ios_home and not is_ios():
        # Instalação anterior na pasta legada e nada na nativa: a árvore
        # inteira continua na legada (config, sessão, bancos, fila e
        # perfis novos juntos), sem mover nem apagar nada. A decisão é
        # pelo config do perfil PADRÃO: perfil novo nasce ao lado dos
        # outros, e `config perfis` lista todos da mesma raiz.
        tem_nativo = os.path.isfile(os.path.join(raiz_nativa, "config.ini")) or os.path.isfile(
            os.path.join(config_path, "config.ini")
        )
        if not tem_nativo:
            for legada in _pastas_config_legadas():
                # Vale o config padrão, o do perfil ativo ou qualquer
                # perfil existente na legada: quem só usava --perfil
                # não perde acesso na atualização.
                tem_legado = os.path.isfile(os.path.join(legada, "config.ini")) or os.path.isfile(
                    os.path.join(
                        _perfil.subpasta(legada) if perfil is None else _perfil.subpasta_de(legada, perfil),
                        "config.ini",
                    )
                )
                if not tem_legado:
                    pasta_perfis = os.path.join(legada, _perfil.PASTA)
                    try:
                        tem_legado = any(
                            os.path.isfile(os.path.join(pasta_perfis, nome, "config.ini"))
                            for nome in os.listdir(pasta_perfis)
                        )
                    except OSError:
                        tem_legado = False
                if os.path.abspath(legada) != os.path.abspath(raiz_nativa) and tem_legado:
                    config_dir = os.path.dirname(legada)
                    config_path = (
                        _perfil.subpasta(legada) if perfil is None else _perfil.subpasta_de(legada, perfil)
                    )
                    break
    return {
        "config_dir": config_dir,
        "config_path": config_path,
        "config_file": os.path.join(config_path, "config.ini"),
        "tidal_db": os.path.join(config_path, "tidal_dl.db"),
        "library_db": os.path.join(config_path, "library.db"),
        "credentials_file": os.path.join(config_path, "credentials.json"),
        "fila_dir": _fila_dir_compartilhado(),
    }


def default_download_folder() -> str:
    ios_home = os.environ.get("TIDAL_DL_IOS_HOME")
    if ios_home:
        return os.path.join(ios_home, "TidalDownloads")
    if is_ios():
        return os.path.join(os.environ["HOME"], "Documents", "TidalDownloads")
    from tidal_dl.compatibilidade.plataforma import detectar_dispositivo, pasta_downloads_padrao

    if detectar_dispositivo() == "termux":
        # Termux: dentro do Download compartilhado (visível nos outros
        # apps) quando o termux-setup-storage já rodou; senão na casa
        # do app. Relativo aqui cairia na pasta do processo, que no
        # Android some com o app.
        return os.path.join(pasta_downloads_padrao(), "TidalDownloads")
    return "TidalDownloads"


def documentos_ios() -> str:
    """Pasta gravável do a-Shell: ``TIDAL_DL_IOS_HOME`` ou ``$HOME/Documents``.

    No a-Shell o shell chama ``~/Documents`` de ``~``, mas o ``$HOME`` do
    Python é a raiz do container do app
    (``.../Containers/Data/Application/<UUID>``), um nível acima -- e
    gravar ali dá ``[Errno 1] Operation not permitted``. Toda pasta de
    download no iOS tem que morar dentro de ``Documents`` (ou numa pasta
    externa escolhida, iCloud/Arquivos). Sempre absoluta: base relativa
    (``TIDAL_DL_IOS_HOME=DadosTidal``) fazia a normalização não ser
    idempotente -- normalizar de novo acrescentava a base outra vez
    (``DadosTidal/DadosTidal/...``, devin-ai PR #103).
    """
    ios_home = os.environ.get("TIDAL_DL_IOS_HOME")
    if ios_home:
        return os.path.abspath(os.path.expanduser(ios_home))
    return os.path.abspath(os.path.join(os.environ.get("HOME", ""), "Documents"))


def _resto_no_container(caminho: str) -> Optional[str]:
    """Parte de ``caminho`` depois de ``Containers/Data/Application/<UUID>``.

    ``""`` quando o caminho É a raiz do container, ``None`` quando ele
    não está dentro de container nenhum. Vale p/ o container atual e p/
    o de uma instalação antiga (o UUID muda a cada reinstalação).
    Percorre de trás para frente para lidar também com caminhos aninhados
    (ex.: testes simulando um container dentro do tmp_path no iOS).
    """
    # Só no Windows "\" é separador; em POSIX (a-Shell) ele pode ser
    # parte do nome da pasta (ex.: "AC\\DC") e precisa sobreviver.
    barra = caminho.replace("\\", "/") if os.name == "nt" else caminho
    partes = [p for p in barra.split("/") if p]
    for i in range(len(partes) - 4, -1, -1):
        if partes[i : i + 3] == ["Containers", "Data", "Application"]:
            return "/".join(partes[i + 4 :])
    return None


def _uuid_container(caminho: str) -> Optional[str]:
    """UUID do container em ``.../Containers/Data/Application/<UUID>/...``."""
    marcador = "/Containers/Data/Application/"
    # Separador normalizado: caminho/HOME com "\" (simulação no
    # Windows) identifica o container igual ao POSIX do a-Shell.
    normalizado = caminho.replace("\\", "/")
    if marcador not in normalizado:
        return None
    uuid = normalizado.rsplit(marcador, 1)[1].split("/")[0]
    return uuid or None


def _uuid_container_atual() -> Optional[str]:
    """UUID do container atual, pelo ``$HOME`` -- independente de
    ``TIDAL_DL_IOS_HOME``, que pode apontar p/ uma subpasta de
    ``Documents`` e não identifica a raiz do container."""
    return _uuid_container(os.environ.get("HOME", ""))


def caminho_portatil_container_antigo(caminho: Any) -> Optional[str]:
    """``~/Documents/...`` se ``caminho`` é de um container iOS antigo.

    Reinstalar/atualizar o a-Shell troca o UUID do container
    (``.../Containers/Data/Application/<UUID>/Documents/...``) e o
    ``config.ini`` restaurado fica com o UUID velho: o caminho gravado
    não existe mais, embora a pasta seja a mesma em ``~/Documents``.
    Quando o sufixo é ``Documents/...`` de outro container, devolve a
    forma portátil ``~/Documents/...`` com o mesmo sufixo, para o
    config ser regravado uma vez e o aviso de destino indisponível
    sumir (igual aos irmãos amazon/deezer).

    Devolve ``None`` (nada a corrigir, valor preservado como está)
    para: container atual, ``~/...``/relativo/``$PWD``, caminho de
    container sem o sufixo ``Documents``, destino externo
    (iCloud/Arquivos, volume) mesmo indisponível e destino de outro
    container que comprovadamente existe (pasta de outro app exposta
    no Arquivos, ou container ainda vivo) -- só UUID de container que
    não existe mais é instalação antiga; o resto não é remapeado nem
    regravado por cima da escolha da pessoa.
    """
    if not is_ios():
        return None
    bruto = str(caminho or "").strip()
    if not _caminho_absoluto(bruto):
        return None
    normalizado = os.path.normpath(bruto)
    documentos = os.path.normpath(documentos_ios())
    # Comparações com separador normalizado: o caminho gravado no
    # config é POSIX (a-Shell) mesmo quando a simulação roda no
    # Windows, onde o normpath troca "/" por "\" e o marcador com
    # "/" nunca casava -- a autocorreção não disparava.
    # Só no Windows "\" é separador; em POSIX ele pode ser parte do
    # nome (ex.: pasta "AC\\DC" restaurada do container antigo) e o
    # sufixo portátil precisa preservar o nome como veio.
    if os.name == "nt":
        barra = normalizado.replace("\\", "/")
        docs_barra = documentos.replace("\\", "/")
    else:
        barra = normalizado
        docs_barra = documentos
    if barra == docs_barra or barra.startswith(docs_barra + "/"):
        return None  # container atual: já vale como está
    marcador = "/Containers/Data/Application/"
    if marcador not in barra:
        return None  # externo (iCloud/Arquivos/volume): preservado
    # Última ocorrência: vale também p/ container aninhado (testes
    # simulando um container dentro de outro caminho).
    resto = barra.rsplit(marcador, 1)[1]
    partes = resto.split("/")
    if len(partes) < 2 or not partes[0] or partes[1] != "Documents":
        return None  # container sem sufixo Documents/...: preservado
    if partes[0] == _uuid_container_atual():
        return None  # container atual, mesmo fora da base TIDAL_DL_IOS_HOME
    if os.path.isdir(normalizado):
        return None  # destino acessível (outro app/container vivo): preservado
    sufixo = partes[2:]
    return "~/Documents" + ("/" + "/".join(sufixo) if sufixo else "")


def normalizar_pasta_download(valor: Any, rotulo: str = "directory") -> str:
    """Normaliza/valida ``directory``/``video_directory`` já na partida.

    - vazio ou raiz do sistema de arquivos: ``ValueError`` nomeando a
      chave e o caminho (nunca um ``[Errno 1]`` pelado no meio do álbum);
    - no iOS/a-Shell, ``~/...`` resolve dentro de ``~/Documents`` (o
      ``~`` do shell), não na raiz do container (o ``$HOME`` do Python);
    - absoluto dentro do container (inclusive de container antigo,
      com ou sem ``/Documents``) é remapeado p/ dentro de
      ``~/Documents`` preservando o resto do caminho;
    - relativo no iOS nasce dentro de ``~/Documents``; fora do iOS,
      relativo e absoluto externos passam como vieram (só ``~`` expande).
    """
    texto = str(valor or "").strip()
    if not texto:
        raise ValueError(
            f"{rotulo} vazio: informe a pasta de downloads (ex.: ~/Documents/TidalDownloads no a-Shell)."
        )
    ios = is_ios()
    if texto == "~" or texto.startswith(("~/", "~\\")):
        resto = texto[1:].lstrip("/\\")
        if ios:
            base = documentos_ios()
            # "~/Documents/X" e "~/X" são a mesma pasta p/ quem digita
            # no a-Shell: sem duplicar o Documents.
            if resto == "Documents" or resto.startswith(("Documents/", "Documents\\")):
                resto = resto[len("Documents") :].lstrip("/\\")
            return os.path.normpath(os.path.join(base, resto)) if resto else base
        return os.path.normpath(os.path.expanduser(texto))
    # %USERPROFILE% (Windows) e $HOME/${HOME} (POSIX/Termux) expandem;
    # variável desconhecida fica como veio (nunca vira vazio e apaga
    # meio caminho configurado).
    from tidal_dl.compatibilidade.plataforma import expandir_caminho

    expandido = expandir_caminho(texto)
    if ios and not _caminho_absoluto(expandido):
        # Relativo no a-Shell: dentro de Documents, nunca contra um CWD
        # que pode ser a raiz do container. "../X" sobe e o remapeamento
        # do container abaixo traz de volta p/ Documents/X.
        expandido = os.path.normpath(os.path.join(documentos_ios(), expandido))
    if _caminho_absoluto(expandido):
        normalizado = os.path.normpath(expandido)
        if os.path.dirname(normalizado) == normalizado:
            raise ValueError(
                f"{rotulo} inválido: '{texto}' é a raiz do sistema de arquivos, não uma pasta de downloads."
            )
        if ios:
            base = os.path.normpath(documentos_ios())
            if normalizado == base or normalizado.startswith(base + os.sep):
                return normalizado
            resto_container = _resto_no_container(normalizado)
            if (
                resto_container is not None
                and (resto_container == "Documents" or resto_container.startswith("Documents/"))
                and _uuid_container(normalizado) == _uuid_container_atual()
                and _uuid_container_atual() is not None
            ):
                # Documents do container atual já vale como está, mesmo
                # fora da base TIDAL_DL_IOS_HOME (que pode ser subpasta).
                return normalizado
            if (
                resto_container is not None
                and (resto_container == "Documents" or resto_container.startswith("Documents/"))
                and os.path.isdir(normalizado)
            ):
                # Destino de outro container que existe (pasta de outro
                # app no Arquivos): escolha válida, sem remapear.
                return normalizado
            if resto_container is not None:
                # Container antigo (UUID trocado na reinstalação do
                # a-Shell): o sufixo Documents/... é a mesma pasta no
                # container atual, sem duplicar o Documents. Sem o
                # sufixo, o resto inteiro entra em Documents (EPERM).
                if resto_container == "Documents":
                    return base
                if resto_container.startswith("Documents/"):
                    resto_container = resto_container[len("Documents/") :]
                # Join por partes: resto com "/" não vira separador
                # misto ("...\\TidalDownloads/Albuns") no Windows.
                return os.path.join(base, *resto_container.split("/")) if resto_container else base
            # Externo absoluto (iCloud/Arquivos/volume): preservado como
            # veio, só sem o separador final -- o normpath no Windows
            # reescreveria um caminho POSIX do a-Shell com "\\" e até
            # prefixo de unidade ("C:\\var\\mobile\\...").
            return expandido.rstrip("/\\") or expandido
        # Fora do iOS, absoluto externo também passa como veio (só "~"
        # e variáveis expandem), sem separador final.
        return expandido.rstrip("/\\") or expandido
    return expandido


def default_video_folder() -> str:
    """Pasta irmã de música, para vídeos avulsos e de álbuns.

    Assim, o padrão é ``TIDAL Vídeos`` ao lado de ``TidalDownloads``; no
    a-Shell ambos ficam em ``~/Documents``. Configuração antiga gerada com
    ``TidalVideos`` é migrada em :meth:`TidalDLSettings.from_config`.
    """
    musica = normalizar_pasta_download(default_download_folder(), "directory")
    return os.path.join(os.path.dirname(musica), "TIDAL Vídeos")


def legacy_default_video_folder() -> str:
    """Destino padrão antigo, usado apenas para migrar config.ini existente."""
    ios_home = os.environ.get("TIDAL_DL_IOS_HOME")
    if ios_home:
        return os.path.join(ios_home, "TidalVideos")
    if is_ios():
        return os.path.join(os.environ["HOME"], "Documents", "TidalVideos")
    return "TidalVideos"


# ---------------------------------------------------------------------------
# Binários externos (opcionais)
# ---------------------------------------------------------------------------


def encontrar_binario(nome: str, *, ffmpeg_location: str = "") -> Optional[str]:
    """Procura um executável no PATH seguro e em ``$APPDIR/bin``.

    A regra é a de ``auxiliares/ffmpeg.py`` (com cache lá): PATH sem
    entrada vazia/relativa (cwd implícito do Windows), PATHEXT seguro
    no Windows, ``%VAR%``/``~`` expandidos e nada de ``shutil.which``
    -- o fallback antigo furava a regra segura e achava binário
    plantado na pasta atual. ``ffmpeg``/``ffprobe`` respeitam o
    ``ffmpeg_location`` explícito (pasta ou arquivo); quem precisa do
    motivo da ausência usa ``descobrir_ffmpeg`` direto.
    """
    from tidal_dl.auxiliares.ffmpeg import descobrir_binario_seguro, descobrir_ffmpeg

    if nome in ("ffmpeg", "ffprobe"):
        info = descobrir_ffmpeg(ffmpeg_location)
        return info.caminho if nome == "ffmpeg" else info.ffprobe
    return descobrir_binario_seguro(nome)


# ---------------------------------------------------------------------------
# Nomes de arquivo: desenho único da biblioteca compartilhada (ultra-core)
# ---------------------------------------------------------------------------
# Sanitização fullwidth + reservados do Windows, truncamento no meio e
# renderização de templates são os mesmos do qobuz-dl-ultra
# (``ultra_core.biblioteca.nomes``). As funções abaixo mantêm as assinaturas
# históricas do tidal; só a regra por baixo unificou (ex.: "AC/DC" vira
# "AC／DC", não mais "AC - DC").

from ultra_core.biblioteca.nomes import (  # noqa: E402
    render_path,
    render_template,
    truncar_nome_faixa,
    validate_template,
)
from ultra_core.biblioteca.nomes import (  # noqa: E402
    sanitize_component as _sanitize_component_nucleo,
)

# Reexportados: assinaturas históricas do tidal sobre a regra única do núcleo.
__all__ = ["render_path", "render_template", "validate_template"]


def sanitize_component(value: Any, *, max_len: int = 200) -> str:
    """Um componente de caminho seguro e nunca vazio (``"_"`` se sobrar nada).

    Ilegais do Windows viram fullwidth (``AC／DC``), nomes reservados
    (``CON``...) ganham ``_`` e espaços/pontos finais saem.
    """
    return _sanitize_component_nucleo(value, max_len=max_len)


def truncate_name(name: str, budget: int = OK_MAX_CHARACTER_LENGTH, ext: str = "") -> str:
    """Corta ``name`` para caber em ``budget`` caracteres contando a extensão.

    No limite padrão (180) vale o truncamento no meio do qobuz
    (``110...60``: preserva começo e fim); limites menores cortam seco.
    """
    if budget >= OK_MAX_CHARACTER_LENGTH:
        return truncar_nome_faixa(name, limite=budget, extensao=ext)
    room = max(8, budget - len(ext))
    return name if len(name) <= room else name[:room].rstrip(". ")


# ---------------------------------------------------------------------------
# URLs do Tidal
# ---------------------------------------------------------------------------

_URL_RE = re.compile(r"(?:^|/)(album|track|playlist|artist|mix|video|v)/([0-9A-Za-z_-]+)", re.IGNORECASE)


def parse_url(url: str) -> Optional[tuple[str, str]]:
    """``https://tidal.com/browse/album/123`` -> ``("album", "123")``.

    Aceita tidal.com, listen.tidal.com, ``tidal://album/123``, mix com
    ou sem ``/browse/`` (``/mix/<id>``, ``/browse/mix/<id>``) e links com
    ``/track/456`` no fim (nesse caso o alvo é a FAIXA). None se não reconhecer.
    """
    url = (url or "").strip()
    if not url:
        return None
    if url.startswith("tidal://"):
        path = url[len("tidal://") :]
    else:
        try:
            # Python 3.16: urlsplit levanta ValueError na hora p/
            # porta inválida (antes só ao ler .port).
            parts = urlsplit(url if "://" in url else f"https://{url}")
        except ValueError:
            return None
        host = (parts.netloc or "").lower()
        if host and "tidal.com" not in host:
            return None
        path = parts.path
    found = _URL_RE.findall("/" + path.strip("/"))
    if not found:
        return None
    kind, ident = found[-1]  # o último segmento manda (/album/1/track/2 -> track 2)
    kind = kind.lower()
    if kind == "v":
        kind = "video"
    # Playlist (UUID) e mix (id opaco) não são numéricos; o resto é.
    if kind not in ("playlist", "mix") and not ident.isdigit():
        return None
    return kind, ident


def cover_url(cover_uuid: Optional[str], size: int = 1280) -> Optional[str]:
    """URL da capa a partir do UUID (``a-b-c`` -> ``a/b/c``)."""
    if not cover_uuid:
        return None
    return f"{IMAGE_URL}/{cover_uuid.replace('-', '/')}/{size}x{size}.jpg"


def animated_cover_url(video_cover_uuid: Optional[str], size: int = 1280) -> Optional[str]:
    """URL do canvas (``videoCover`` do álbum) a partir do UUID.

    Mesmo desenho da capa parada na CDN do Tidal, trocando ``images``/
    ``.jpg`` por ``videos``/``.mp4``; tamanhos válidos são os da capa
    (80/160/320/640/1280) e fora deles cai no maior.
    """
    if not video_cover_uuid or not isinstance(video_cover_uuid, str):
        return None
    lado = size if size in (80, 160, 320, 640, 1280) else 1280
    return f"{VIDEO_COVER_URL}/{video_cover_uuid.replace('-', '/')}/{lado}x{lado}.mp4"


# ---------------------------------------------------------------------------
# Formatação humana
# ---------------------------------------------------------------------------


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def human_duration(seconds: Any) -> str:
    try:
        s = int(seconds)
    except (TypeError, ValueError):
        return "--:--"
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


# ---------------------------------------------------------------------------
# Retry assíncrono (sem tenacity: menos dependências no a-Shell)
# ---------------------------------------------------------------------------


async def retry_async(
    fn: Callable[[], Awaitable[T]],
    *,
    attempts: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 20.0,
    retry_on: tuple[type[BaseException], ...] = (Exception,),
    give_up_on: tuple[type[BaseException], ...] = (asyncio.CancelledError, KeyboardInterrupt),
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    on_retry: Optional[Callable[[int, BaseException], None]] = None,
) -> T:
    """Executa ``fn`` com backoff exponencial. Relevanta a última exceção."""
    last: Optional[BaseException] = None
    for attempt in range(1, attempts + 1):
        try:
            return await fn()
        except give_up_on:
            raise
        except retry_on as exc:
            last = exc
            if attempt >= attempts:
                break
            delay = min(max_delay, base_delay * (2 ** (attempt - 1)))
            retry_after = getattr(exc, "retry_after", 0) or 0
            delay = max(delay, float(retry_after))
            if on_retry:
                on_retry(attempt, exc)
            # Banner do Atalho com tentativa/prazo (mesma classe da
            # pausa; DEMORA=off cala na origem do evento).
            from tidal_dl.auxiliares import events as _events

            _events.espera_demora(servico="Tidal", tentativa=attempt + 1, tentativas=attempts, espera_s=delay)
            from tidal_dl.auxiliares.demora import vigia_padrao, vigiar_async

            async with vigiar_async(
                "aguardando nova tentativa",
                motivo="limite" if retry_after else "reconectando",
                tentativa=attempt + 1,
                total_tentativas=attempts,
                espera_conhecida=delay,
            ) as espera_demora:
                if sleep is asyncio.sleep:
                    await vigia_padrao().dormir_async(delay, espera_demora)
                else:
                    await sleep(delay)
    assert last is not None
    raise last


# ---------------------------------------------------------------------------
# Arquivos
# ---------------------------------------------------------------------------


def atomic_write_text(path: str, text: str, *, mode: Optional[int] = None) -> None:
    """Grava texto de forma atômica (tmp + replace); ``mode`` ex.: 0o600.

    O temporário tem nome único (pid + aleatório) e é criado com ``O_EXCL``:
    dois escritores simultâneos não se pisam e um ``.tmp`` antigo, com
    permissões mais abertas, nunca é reaproveitado. O sufixo ``.atomic.tmp``
    é o que o ``cleanup`` já reconhece como temporário abandonado.
    """
    tmp = f"{path}.{os.getpid()}.{secrets.token_hex(4)}.atomic.tmp"
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode if mode is not None else 0o666)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def remove_quiet(path: Optional[str]) -> None:
    if not path:
        return
    try:
        os.remove(path)
    except OSError:
        pass


def clean_leftovers(directory: str, tmp_prefix: str) -> int:
    """Apaga arquivos temporários órfãos (``~tmp_*``) sob ``directory``."""
    n = 0
    for cur, _dirs, files in os.walk(directory):
        for f in files:
            if f.startswith(tmp_prefix):
                remove_quiet(os.path.join(cur, f))
                n += 1
    return n
