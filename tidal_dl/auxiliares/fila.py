# ==============================================================================
# MÓDULO: fila.py (TIDAL-DL-ULTRA)
# DESCRIÇÃO: Fila de links para o modo Atalho do iOS.
#
# Por que existe
#   O iOS só roda UM "Execute Long Command" por vez; uma segunda chamada falha
#   na hora. Para acrescentar links com um download em andamento, um Atalho
#   rápido ("Execute Command") grava o link na fila e o Long Command em
#   andamento o encontra sozinho.
#
#     adicionar (rápido):  python3 -m tidal_dl.fila adicionar "LINK"
#     baixar (Long):       tidal-dl dl --atalho @fila
#     baixar (no a-Shell): tidal-dl fila baixar      (ou: tidal-dl dl @fila)
#
#   `@fila` pode vir junto de links normais: `dl --atalho LINK1 @fila`.
#
#   O mesmo conjunto de ações existe como subcomando do programa:
#   `tidal-dl fila adicionar|listar|nome|repetir|limpar|baixar` (`executar` daqui
#   cuida das cinco primeiras, sem login; o `baixar` roda pelo `dl @fila`).
#   Com `--perfil NOME` (ou TIDAL_DL_PROFILE) a fila é a do perfil.
#
#   Com `--atalho` (atalho.py) o banner do iOS ganha a tela da fila e o
#   resumo final lista os links que falharam; sem ele, o download sai com
#   a saída normal do terminal (ver docs/IOS_ATALHO.md).
#
# Como a fila é guardada (sem trava, sem banco)
#   Uma pasta `fila/` ao lado do config.ini, um arquivo por link:
#     <instante>-<id>.link        pendente
#     <instante>-<id>.andamento   sendo baixado agora
#     <instante>-<id>.falhou      não baixou (volta com `repetir`)
#   Criar e renomear arquivo é atômico: dois Atalhos nunca se atrapalham, e a
#   ordem é a do nome do arquivo (instante em nanossegundos).
#
# "Está rodando?"
#   O consumidor atualiza o arquivo `ativo` a cada poucos segundos. Quem
#   adiciona lê a idade dele (até 30 s = rodando). Se o iPhone matar o comando,
#   a marca expira sozinha e a fila volta a ser considerada parada.
#
# O consumidor termina quando a fila esvazia. Esperar parado por novos links
# não vale a pena: sem progresso, o iOS pode cancelar o Long Command.
#
# Este módulo não importa nada pesado (rodar `adicionar` tem que ser rápido).
# ==============================================================================

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Iterable

logger = logging.getLogger(__name__)

TOKEN = "@fila"  # no lugar de um link: "esvazie a fila"

SUFIXO_PENDENTE = ".link"
SUFIXO_ANDAMENTO = ".andamento"
SUFIXO_FALHOU = ".falhou"
ARQUIVO_ATIVO = "ativo"

ATIVO_VALIDADE_S = 30.0  # idade máxima da marca para "está rodando"
ARQUIVO_ANDAMENTO = "andamento.json"
ANDAMENTO_VALIDADE_S = 30.0  # o andamento é regravado a cada ~2 s; mais velho = parado
BATIMENTO_S = 5.0  # de quanto em quanto tempo o consumidor renova a marca

# Mesma regra de `utils.parse_url`, mas exigindo link de verdade (http(s) do
# tidal.com ou tidal://): arquivo local ou texto solto não entra na fila.
# Em /album/123/track/456 o alvo é a faixa (o último segmento manda).
_LINK = re.compile(
    r"^(?:https?://(?:www\.|listen\.)?tidal\.com/(?:browse/)?"
    r"(?:album/\d+/)?|tidal://)"
    r"(album|track|playlist|artist|video)/([0-9A-Za-z-]+)",
    re.IGNORECASE,
)
_TIPOS = {
    "album": "Álbum",
    "track": "Faixa",
    "playlist": "Playlist",
    "artist": "Artista",
    "video": "Vídeo",
}


class FilaOcupada(RuntimeError):
    """Já existe um consumidor da fila rodando (marca `ativo` recente)."""


def chave_do_link(link: str) -> tuple[str, str] | None:
    """(tipo, id) do link do Tidal, ou None se não for um link aceito."""
    achado = _LINK.match(str(link).strip())
    if achado is None:
        return None
    tipo, ident = achado.group(1).lower(), achado.group(2)
    if tipo != "playlist" and not ident.isdigit():
        return None  # só playlist tem id não numérico (UUID)
    return tipo, ident


def link_curto(link: str, limite: int = 40) -> str:
    """`tidal.com/browse/album/123` (sem esquema, cortado)."""
    texto = re.sub(r"^https?://", "", str(link).strip())
    return texto if len(texto) <= limite else texto[: limite - 1] + "…"


def rotulo_do_link(link: str) -> str:
    """`Álbum 123`: o que dá para dizer sem consultar a rede."""
    chave = chave_do_link(link)
    if chave is None:
        return link_curto(link)
    return f"{_TIPOS[chave[0]]} {chave[1]}"


# -- nomes legíveis ----------------------------------------------------------
# O link só traz o id (`Álbum 123456`). O nome e o artista vêm da API v1 do
# Tidal (a mesma do programa: `api.tidalhifi.com/v1`, com o token da conta) e
# ficam guardados em `nomes.json`, na pasta da fila, para o `listar` não
# repetir a consulta. Sem login neste perfil, o nome não vem (o Tidal não
# tem consulta pública como a do Qobuz): aparece `[ ÁLBUM ] <id>` e o motivo
# na última linha. O token é lido pelo mesmo CredentialStore do programa;
# em HTTP 401 a fila tenta renovar uma vez e repetir a consulta.
API_BASE = "https://api.tidalhifi.com/v1"  # o mesmo de `constants.API_URL`
ARQUIVO_NOMES = "nomes.json"
BUSCA_TIMEOUT_S = 4.0  # por consulta
LISTAR_ORCAMENTO_S = 8.0  # tempo total de rede do `listar` (o resto vem do cache)
_ENDPOINT = {
    "album": "albums",
    "track": "tracks",
    "playlist": "playlists",
    "artist": "artists",
    "video": "videos",
}


def etiqueta_do_tipo(tipo: str) -> str:
    """`[ ÁLBUM ]`, `[ PLAYLIST ]`... (o tipo entre colchetes, como no resumo)."""
    return f"[ {_TIPOS.get(tipo, tipo).upper()} ]"


def rotulo_com_nome(link: str, nome: str = "") -> str:
    """`[ ÁLBUM ] Artista — Título`; sem nome, `[ ÁLBUM ] <id>`."""
    chave = chave_do_link(link)
    if chave is None:
        return link_curto(link)
    return f"{etiqueta_do_tipo(chave[0])} {nome or chave[1]}"


def _rede_ligada() -> bool:
    return os.environ.get("TIDAL_DL_FILA_REDE", "1").strip().lower() not in {
        "0",
        "false",
        "nao",
        "não",
    }


def _aplicar_proxy_do_ini() -> None:
    """Proxy (TIDAL_DL_PROXY > config.ini) em HTTPS_PROXY p/ o urllib.

    Mesma precedência do programa (flag não existe aqui: o `python3 -m
    tidal_dl.fila` roda sozinho, como no qobuz-dl-ultra).
    """
    if os.environ.get("TIDAL_DL_PROXY"):
        proxy = os.environ["TIDAL_DL_PROXY"].strip()
    else:
        proxy = ""
        try:
            import configparser

            from tidal_dl.auxiliares.utils import get_config_paths

            cfg = configparser.ConfigParser(interpolation=None)
            cfg.read(get_config_paths()["config_file"], encoding="utf-8")
            secao = "tidal" if cfg.has_section("tidal") else "DEFAULT"
            proxy = cfg.get(secao, "proxy", fallback="").strip()
        except Exception:
            proxy = ""
    if proxy:
        if "://" not in proxy:
            proxy = f"http://{proxy}"
        for nome in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            os.environ[nome] = proxy
            os.environ[nome.lower()] = proxy


def _ler_credenciais() -> tuple[str, str]:
    """(token, país) do perfil em uso, pelo keyring ou credentials.json."""
    try:
        from tidal_dl.api.auth import CredentialStore
        from tidal_dl.auxiliares.utils import get_config_paths
        from tidal_dl.configuracao.settings import TidalDLSettings

        caminhos = get_config_paths()
        settings = TidalDLSettings.from_config(caminhos["config_file"])
        store = CredentialStore(
            caminhos["credentials_file"],
            use_keyring=not settings.disable_keyring,
        )
        creds = store.load()
        if creds:
            return creds.access_token, creds.country_code or "US"
    except Exception:  # sem login, arquivo ilegível ou programa sem dependências
        pass
    return "", "US"


# Por que o último nome não veio (para o `adicionar`/`listar` dizerem na tela).
_ultimo_erro: list[str] = []


def ultimo_erro() -> str:
    return _ultimo_erro[-1] if _ultimo_erro else ""


def _registrar_erro(texto: str) -> None:
    _ultimo_erro.append(texto[:140])


def _renovar_token() -> tuple[str, str]:
    """Renova uma vez pelo mesmo CredentialStore/TidalAPI do downloader."""
    from tidal_dl.api import TidalAPI
    from tidal_dl.api.auth import CredentialStore
    from tidal_dl.auxiliares.utils import get_config_paths
    from tidal_dl.configuracao.settings import TidalDLSettings
    from tidal_dl.rede.net import create_client, proxy_efetivo

    caminhos = get_config_paths()
    settings = TidalDLSettings.from_config(caminhos["config_file"])
    store = CredentialStore(
        caminhos["credentials_file"],
        use_keyring=not settings.disable_keyring,
    )
    creds = store.load()
    if creds is None or not creds.refresh_token:
        return "", creds.country_code if creds else "US"
    http = create_client(
        requests_per_minute=settings.requests_per_minute,
        retries=settings.retries,
        proxy=proxy_efetivo(settings),
    )

    def _salvar_credenciais(renovadas: Any) -> None:
        # CredentialStore.save retorna uma string de status; o callback da API
        # serve apenas para persistir as credenciais e deve retornar None.
        store.save(renovadas)

    api = TidalAPI(http, creds, on_refresh=_salvar_credenciais)

    async def renovar() -> Any:
        try:
            await api.refresh()
            return api.creds
        finally:
            await http.aclose()

    renovadas = asyncio.run(renovar())
    return renovadas.access_token, renovadas.country_code or "US"


def _nome_da_resposta(tipo: str, dados: Any) -> str:
    """`Artista — Título` (álbum/faixa/vídeo) ou só o nome (playlist/artista)."""
    if not isinstance(dados, dict):
        return ""

    def _artista() -> str:
        artista = dados.get("artist")
        if isinstance(artista, dict) and artista.get("name"):
            return str(artista["name"]).strip()
        artistas = dados.get("artists")
        if isinstance(artistas, list) and artistas and isinstance(artistas[0], dict):
            return str(artistas[0].get("name") or "").strip()
        return ""

    if tipo == "artist":
        return str(dados.get("name") or "").strip()
    titulo = str(dados.get("title") or "").strip()
    versao = str(dados.get("version") or "").strip()
    if titulo and versao and versao.lower() not in titulo.lower():
        titulo = f"{titulo} ({versao})"
    if tipo == "playlist":
        return titulo
    artista = _artista()
    return f"{artista} — {titulo}" if artista and titulo else titulo or artista


def buscar_nome(
    link: str,
    timeout: float = BUSCA_TIMEOUT_S,
    abrir: Any = None,
    renovar: Any = None,
) -> str | None:
    """Pergunta o nome à API do Tidal. None se não deu (rede, id, resposta).

    Em HTTP 401 tenta renovar uma vez e repetir; se não der, mostra uma
    mensagem curta e usa o ID do link. O motivo fica em `ultimo_erro()`.
    """
    chave = chave_do_link(link)
    if chave is None or not _rede_ligada() or timeout <= 0:
        return None
    _aplicar_proxy_do_ini()
    tipo, ident = chave
    token, pais = _ler_credenciais()
    if not token and abrir is None:
        _registrar_erro("sem login neste perfil (rode: tidal-dl login)")
        return None
    abrir_req = abrir or urllib.request.urlopen

    def consultar(access_token: str, country: str) -> Any:
        consulta = urllib.parse.urlencode({"countryCode": country})
        url = f"{API_BASE}/{_ENDPOINT[tipo]}/{ident}?{consulta}"
        cabecalhos = {"User-Agent": "Mozilla/5.0"}
        if access_token:
            cabecalhos["Authorization"] = f"Bearer {access_token}"
        pedido = urllib.request.Request(url, headers=cabecalhos)
        with abrir_req(pedido, timeout=timeout) as resposta:
            return json.loads(resposta.read().decode("utf-8"))

    try:
        dados = consultar(token, pais)
    except urllib.error.HTTPError as exc:
        if exc.code != 401:
            mensagem = ""
            try:
                corpo = json.loads(exc.read().decode("utf-8"))
                mensagem = str(corpo.get("userMessage") or corpo.get("message") or "")
            except Exception:
                pass
            _registrar_erro(f"HTTP {exc.code}" + (f": {mensagem}" if mensagem else ""))
            return None
        try:
            renovar_fn = renovar or (_renovar_token if abrir is None else None)
            token_novo, pais_novo = renovar_fn() if renovar_fn else ("", pais)
        except Exception:
            token_novo, pais_novo = "", pais
        if not token_novo:
            _registrar_erro("token expirado; rode tidal-dl login")
            return None
        try:
            dados = consultar(token_novo, pais_novo or pais)
        except urllib.error.HTTPError as retry_exc:
            if retry_exc.code == 401:
                _registrar_erro("token expirado; rode tidal-dl login")
            else:
                _registrar_erro(f"HTTP {retry_exc.code}")
            return None
        except Exception as retry_exc:
            _registrar_erro(f"{type(retry_exc).__name__}: {retry_exc}")
            return None
    except Exception as exc:  # sem rede, tempo esgotado, JSON ruim
        _registrar_erro(f"{type(exc).__name__}: {exc}")
        return None
    nome = _nome_da_resposta(tipo, dados)
    if nome:
        return nome
    _registrar_erro("resposta sem nome")
    return None


_PUBLICADO: list[Any] = ["", 0.0, None]  # último texto, quando, Fila usada


def publicar_andamento(
    titulo: str, nome: str = "", fila: "Fila | None" = None, agora: float | None = None
) -> None:
    """Grava o andamento (no máx. 1x a cada 2 s se o texto não mudou). Nunca falha."""
    try:
        instante = time.monotonic() if agora is None else agora
        texto = f"{nome}\n{titulo}"
        if fila is None:
            if _PUBLICADO[2] is None:
                _PUBLICADO[2] = Fila()
            fila = _PUBLICADO[2]
        if texto == _PUBLICADO[0] and instante - float(_PUBLICADO[1]) < 2.0:
            return
        fila.gravar_andamento(titulo, nome)
        _PUBLICADO[0], _PUBLICADO[1] = texto, instante
    except Exception as exc:  # informação de cortesia: nunca atrapalha o download
        logger.debug("fila: não consegui publicar o andamento: %s", exc)


def encerrar_andamento(fila: "Fila | None" = None) -> None:
    try:
        (fila or _PUBLICADO[2] or Fila()).limpar_andamento()
        _PUBLICADO[0], _PUBLICADO[1] = "", 0.0
    except Exception as exc:  # idem
        logger.debug("fila: não consegui limpar o andamento: %s", exc)


def diretorio_padrao() -> str:
    """`<config>/tidal-dl/fila` (do perfil). TIDAL_DL_FILA_DIR muda o lugar (testes)."""
    manual = os.environ.get("TIDAL_DL_FILA_DIR", "").strip()
    if manual:
        return manual
    try:
        from tidal_dl.auxiliares.utils import get_config_paths

        base = str(get_config_paths()["config_path"])
    except Exception:  # sem as dependências do programa: cai num lugar seguro
        base = os.path.join(os.path.expanduser("~"), "Documents", "tidal-dl")
    return os.path.join(base, "fila")


@dataclass
class Item:
    nome: str  # nome do arquivo
    caminho: str
    link: str
    estado: str  # "pendente" | "andamento" | "falhou"
    motivo: str = ""


@dataclass
class Adicao:
    link: str
    resultado: str  # "novo" | "repetido" | "andamento" | "invalido"
    posicao: int = 0
    rodando: bool = False


@dataclass
class Resultado:
    """O que a fila fez numa execução do consumidor."""

    links: int = 0
    falharam: list[str] = field(default_factory=list)


class Fila:
    def __init__(
        self,
        diretorio: str | None = None,
        relogio: Callable[[], float] = time.time,
    ) -> None:
        self.dir = diretorio or diretorio_padrao()
        self._relogio = relogio
        self._nomes_cache: dict[str, str] | None = None
        self._nomes_assinatura: tuple[int, int] | None = None
        self._nomes_pendentes: dict[str, str] = {}

    # -- arquivos ----------------------------------------------------------
    def _garantir(self) -> None:
        os.makedirs(self.dir, exist_ok=True)

    def _ler(self, nome: str, estado: str) -> Item | None:
        caminho = os.path.join(self.dir, nome)
        try:
            with open(caminho, encoding="utf-8") as arquivo:
                # Só link + motivo importam; não ler o arquivo inteiro.
                linhas = [arquivo.readline().rstrip("\n"), arquivo.readline().rstrip("\n")]
        except OSError:
            return None  # sumiu entre o `listdir` e a leitura
        if not linhas or not linhas[0].strip():
            return None
        motivo = linhas[1].strip() if len(linhas) > 1 else ""
        return Item(nome, caminho, linhas[0].strip(), estado, motivo)

    def _listar(self, sufixo: str, estado: str) -> list[Item]:
        try:
            nomes = sorted(n for n in os.listdir(self.dir) if n.endswith(sufixo))
        except OSError:
            return []
        itens = (self._ler(nome, estado) for nome in nomes)
        return [item for item in itens if item is not None]

    def listar_tudo(self) -> tuple[list[Item], list[Item], list[Item]]:
        """(pendentes, andamento, falhos) com UM listdir."""
        try:
            nomes = sorted(os.listdir(self.dir))
        except OSError:
            return [], [], []
        grupos: dict[str, list[Item]] = {}
        for sufixo, estado in (
            (SUFIXO_PENDENTE, "pendente"),
            (SUFIXO_ANDAMENTO, "andamento"),
            (SUFIXO_FALHOU, "falhou"),
        ):
            grupos[estado] = [
                item
                for nome in nomes
                if nome.endswith(sufixo) and (item := self._ler(nome, estado)) is not None
            ]
        return grupos["pendente"], grupos["andamento"], grupos["falhou"]

    def pendentes(self) -> list[Item]:
        return self._listar(SUFIXO_PENDENTE, "pendente")

    def em_andamento(self) -> list[Item]:
        return self._listar(SUFIXO_ANDAMENTO, "andamento")

    def falhos(self) -> list[Item]:
        return self._listar(SUFIXO_FALHOU, "falhou")

    # -- andamento ao vivo ------------------------------------------------------
    # No iPad o banner do Atalho só mostra o botão de parar e o anel (o título
    # não aparece). Quem baixa grava aqui o que o banner diria, e o `listar`
    # (um Execute Command, que roda ao lado do Long Command) mostra na hora.
    def gravar_andamento(self, titulo: str, nome: str = "") -> None:
        try:
            self._garantir()
            temporario = os.path.join(self.dir, f".tmp-andamento-{uuid.uuid4().hex[:6]}")
            with open(temporario, "w", encoding="utf-8") as arquivo:
                json.dump(
                    {"titulo": titulo, "nome": nome, "ts": time.time()},
                    arquivo,
                    ensure_ascii=False,
                )
            os.replace(temporario, os.path.join(self.dir, ARQUIVO_ANDAMENTO))
        except OSError:
            pass  # é só informação: sem ela o download segue igual

    def ler_andamento(self) -> dict[str, str] | None:
        """O andamento gravado há pouco, ou None (nada rodando ou parado)."""
        try:
            with open(os.path.join(self.dir, ARQUIVO_ANDAMENTO), encoding="utf-8") as arquivo:
                dados = json.load(arquivo)
            if time.time() - float(dados.get("ts", 0)) > ANDAMENTO_VALIDADE_S:
                return None
            return {
                "titulo": str(dados.get("titulo", "")),
                "nome": str(dados.get("nome", "")),
            }
        except (OSError, ValueError, AttributeError):
            return None  # sem arquivo ou ilegível: não há andamento a mostrar

    def limpar_andamento(self) -> None:
        try:
            os.remove(os.path.join(self.dir, ARQUIVO_ANDAMENTO))
        except OSError:
            pass  # já não existia

    # -- nomes em cache ----------------------------------------------------
    def nomes(self) -> dict[str, str]:
        """Cache de nomes, relido só quando o arquivo muda (mtime+tamanho)."""
        caminho = os.path.join(self.dir, ARQUIVO_NOMES)
        try:
            info = os.stat(caminho)
            assinatura = (info.st_mtime_ns, info.st_size)
        except OSError:
            assinatura = None
        if self._nomes_cache is not None and assinatura == self._nomes_assinatura:
            return dict(self._nomes_cache, **self._nomes_pendentes)
        try:
            with open(caminho, encoding="utf-8") as arquivo:
                dados = json.load(arquivo)
        except (OSError, ValueError):
            dados = {}
        self._nomes_cache = (
            {str(k): str(v) for k, v in dados.items()} if isinstance(dados, dict) else {}
        )
        self._nomes_assinatura = assinatura
        return dict(self._nomes_cache, **self._nomes_pendentes)

    def guardar_nomes(self, novos: dict[str, str]) -> None:
        """Grava vários nomes com uma leitura/escrita do JSON (sob trava)."""
        if not novos:
            return
        try:
            self._garantir()
            from tidal_dl.auxiliares.utilidades import trava_de_arquivo

            with trava_de_arquivo(os.path.join(self.dir, ARQUIVO_NOMES), timeout=5.0):
                self._nomes_cache = None  # relê sob a trava: outro Atalho pode ter gravado
                dados = self.nomes()
                dados.update(novos)
                temporario = os.path.join(self.dir, f".tmp-nomes-{uuid.uuid4().hex[:6]}")
                with open(temporario, "w", encoding="utf-8") as arquivo:
                    json.dump(dados, arquivo, ensure_ascii=False)
                os.replace(temporario, os.path.join(self.dir, ARQUIVO_NOMES))
            self._nomes_cache = dados
            try:
                info = os.stat(os.path.join(self.dir, ARQUIVO_NOMES))
                self._nomes_assinatura = (info.st_mtime_ns, info.st_size)
            except OSError:
                self._nomes_assinatura = None
            for chave in novos:
                self._nomes_pendentes.pop(chave, None)
        except (OSError, TimeoutError):
            pass  # o nome é só enfeite: sem cache, a próxima consulta refaz

    def guardar_nome(self, chave: str, nome: str) -> None:
        self.guardar_nomes({chave: nome})

    def descarregar_nomes(self) -> None:
        """Persiste os nomes aprendidos nesta execução, de uma vez."""
        if self._nomes_pendentes:
            self.guardar_nomes(dict(self._nomes_pendentes))

    def nome_do_link(
        self,
        link: str,
        *,
        rede: bool = True,
        timeout: float = BUSCA_TIMEOUT_S,
        buscar: Callable[[str, float], str | None] | None = None,
    ) -> str:
        """Nome legível do link: cache → API → ``""`` (link do Tidal não tem trecho com nome).

        Nome aprendido fica em memória até ``descarregar_nomes()``:
        listar/adicionar muitos links não relê nem reescreve o JSON
        de nomes por item.
        """
        chave = chave_do_link(link)
        if chave is None:
            return ""
        indice = f"{chave[0]}:{chave[1]}"
        guardado = self.nomes().get(indice, "")
        if guardado:
            return guardado
        if rede:
            achado = (buscar or buscar_nome)(link, timeout)
            if achado:
                self._nomes_pendentes[indice] = achado
                return achado
        return ""

    def _base_nova(self) -> str:
        """Nome ordenável estritamente depois dos que já estão na fila.

        ``time.time_ns()`` no Windows tem resolução de ~15 ms: dois links
        adicionados em seguida empatam no instante e o UUID desempatava ao
        acaso, embaralhando a ordem. Olhar os arquivos existentes e ficar
        um passo acima do maior instante garante a ordem de chegada.
        """
        instante = max(time.time_ns(), self._maior_instante() + 1)
        return self._base_do_instante(instante)

    def _maior_instante(self) -> int:
        maior = 0
        try:
            nomes = os.listdir(self.dir)
        except OSError:
            nomes = []
        for nome in nomes:
            prefixo, _, _ = nome.partition("-")
            # Só o formato que o gerador usa: arquivo alheio na pasta
            # (ex.: "2²-notas.txt") não pode derrubar a adição.
            if len(prefixo) == 20 and prefixo.isascii() and prefixo.isdecimal():
                maior = max(maior, int(prefixo))
        return maior

    @staticmethod
    def _base_do_instante(instante: int) -> str:
        # UUID curto (6) como antes: o completo alonga o caminho no
        # Windows e pode estourar o limite em pasta de fila profunda.
        return f"{instante:020d}-{uuid.uuid4().hex[:6]}"

    def contar_pendentes(self) -> int:
        try:
            return sum(1 for n in os.listdir(self.dir) if n.endswith(SUFIXO_PENDENTE))
        except OSError:
            return 0

    # -- quem adiciona -----------------------------------------------------
    def adicionar(self, link: str) -> Adicao:
        return self.adicionar_varios([link])[0]

    def adicionar_varios(self, links: list[str]) -> list[Adicao]:
        """Adiciona em lote: uma varredura da fila, não uma por link.

        Antes cada ``adicionar`` relia todos os pendentes/andamento e
        listava a pasta p/ a base nova -- adicionar N links era O(N²)
        em leituras. Posições/resultados são os mesmos da sequência
        um a um (repetido dentro do próprio lote conta como repetido).
        """
        rodando = self.esta_ativo()
        pendentes, andamento, _falhos = self.listar_tudo()
        indice: dict[tuple[str, str], Adicao] = {}
        for posicao, item in enumerate(pendentes, start=1):
            chave_item = chave_do_link(item.link)
            if chave_item is not None and chave_item not in indice:
                indice[chave_item] = Adicao(item.link, "repetido", posicao, rodando)
        for item in andamento:
            chave_item = chave_do_link(item.link)
            if chave_item is not None and chave_item not in indice:
                indice[chave_item] = Adicao(item.link, "andamento", 0, rodando)
        total_pendentes = len(pendentes)
        proximo_instante: int | None = None
        saida: list[Adicao] = []
        for bruto in links:
            link = str(bruto).strip()
            chave = chave_do_link(link)
            if chave is None:
                saida.append(Adicao(link, "invalido"))
                continue
            existente = indice.get(chave)
            if existente is not None:
                saida.append(Adicao(link, existente.resultado, existente.posicao, rodando))
                continue
            self._garantir()
            if proximo_instante is None:
                proximo_instante = max(time.time_ns(), self._maior_instante() + 1)
            base = self._base_do_instante(proximo_instante)
            proximo_instante += 1
            temporario = os.path.join(self.dir, f".tmp-{base}")
            with open(temporario, "w", encoding="utf-8") as arquivo:
                arquivo.write(link + "\n")
            os.replace(temporario, os.path.join(self.dir, base + SUFIXO_PENDENTE))
            total_pendentes += 1
            adicao = Adicao(link, "novo", total_pendentes, rodando)
            indice[chave] = Adicao(link, "repetido", total_pendentes, rodando)
            saida.append(adicao)
        return saida

    # -- quem consome ------------------------------------------------------
    def reivindicar(self) -> Item | None:
        """Pega o próximo pendente (renomeia para `.andamento`) ou None.

        Só lê o candidato da vez (antes lia todos os pendentes a cada
        reivindicação: consumir a fila era O(N²) em leituras).
        """
        try:
            nomes = sorted(n for n in os.listdir(self.dir) if n.endswith(SUFIXO_PENDENTE))
        except OSError:
            return None
        for nome in nomes:
            item = self._ler(nome, "pendente")
            if item is None:
                continue
            destino = item.caminho[: -len(SUFIXO_PENDENTE)] + SUFIXO_ANDAMENTO
            try:
                os.rename(item.caminho, destino)
            except OSError:
                continue  # outro consumidor foi mais rápido
            item.caminho, item.estado = destino, "andamento"
            item.nome = os.path.basename(destino)
            return item
        return None

    def _mover(self, item: Item, sufixo_novo: str, estado: str) -> None:
        raiz, _ = os.path.splitext(item.caminho)
        destino = raiz + sufixo_novo
        os.replace(item.caminho, destino)
        item.caminho, item.estado = destino, estado
        item.nome = os.path.basename(destino)

    def concluir(self, item: Item) -> None:
        try:
            os.remove(item.caminho)
        except OSError:
            pass  # o arquivo já sumiu (outro Atalho limpou): nada a concluir

    def devolver(self, item: Item) -> None:
        """Volta à fila (comando interrompido no meio do link)."""
        try:
            self._mover(item, SUFIXO_PENDENTE, "pendente")
        except OSError:
            pass  # o arquivo já foi movido ou apagado por outro comando: a fila já está certa

    def falhar(self, item: Item, motivo: str = "") -> None:
        try:
            if motivo:
                with open(item.caminho, "a", encoding="utf-8") as arquivo:
                    arquivo.write(" ".join(motivo.split())[:200] + "\n")
            self._mover(item, SUFIXO_FALHOU, "falhou")
        except OSError:
            pass  # o arquivo sumiu: o link já não está na fila, não há o que marcar

    def registrar_falho(self, link: str, motivo: str = "") -> None:
        """Link dado na linha de comando que falhou: `repetir` também o traz."""
        try:
            self._garantir()
            base = self._base_nova()
            temporario = os.path.join(self.dir, f".tmp-{base}")
            with open(temporario, "w", encoding="utf-8") as arquivo:
                arquivo.write(str(link).strip() + "\n")
                if motivo:
                    arquivo.write(" ".join(motivo.split())[:200] + "\n")
            os.replace(temporario, os.path.join(self.dir, base + SUFIXO_FALHOU))
        except OSError as exc:
            logger.debug("fila: não consegui guardar o link que falhou (%s)", exc)

    def recuperar_andamento(self) -> int:
        """Links que ficaram `.andamento` de um comando morto voltam à fila."""
        total = 0
        for item in self.em_andamento():
            self.devolver(item)
            total += 1
        return total

    def repetir(self) -> int:
        """`.falhou` volta a `.link` (mantém a posição original)."""
        total = 0
        for item in self.falhos():
            try:
                self._mover(item, SUFIXO_PENDENTE, "pendente")
                total += 1
            except OSError:
                pass  # o item sumiu ou já voltou por outro Atalho: segue para o próximo
        return total

    def limpar(self, pendentes: bool = True, falhos: bool = True) -> int:
        total = 0
        grupos = []
        if pendentes:
            grupos.append(self.pendentes())
        if falhos:
            grupos.append(self.falhos())
        for itens in grupos:
            for item in itens:
                try:
                    os.remove(item.caminho)
                    total += 1
                except OSError:
                    pass  # já apagado por outro Atalho: segue para o próximo
        return total

    # -- marca "está rodando" ----------------------------------------------
    @property
    def _caminho_ativo(self) -> str:
        return os.path.join(self.dir, ARQUIVO_ATIVO)

    def marcar_ativo(self) -> None:
        try:
            self._garantir()
            with open(self._caminho_ativo, "w", encoding="utf-8") as arquivo:
                arquivo.write(f"{self._relogio():.0f}\n")
        except OSError as exc:
            logger.debug("fila: não consegui renovar a marca (%s)", exc)

    def limpar_ativo(self) -> None:
        try:
            os.remove(self._caminho_ativo)
        except OSError:
            pass  # a marca já não existe: nada a limpar

    def esta_ativo(self) -> bool:
        try:
            idade = self._relogio() - os.path.getmtime(self._caminho_ativo)
        except OSError:
            return False
        return idade <= ATIVO_VALIDADE_S


# ----------------------------------------------------------------------------
# Consumidor: roda dentro do `dl`
# ----------------------------------------------------------------------------
async def consumir(
    baixar: Callable[[list[str]], Awaitable[Any]],
    iniciais: Iterable[str] = (),
    fila: Fila | None = None,
    ao_link: Callable[[int, int, int], None] | None = None,
    problemas: Callable[[], int] | None = None,
    ao_falhar: Callable[[str], None] | None = None,
    batimento: float = BATIMENTO_S,
) -> Resultado:
    """Baixa os links dados e depois esvazia a fila, um link por vez.

    * `baixar([link])` faz o download de um link (`TidalDL.download_urls`).
    * `ao_link(indice, total, esperando)` avisa antes de cada link
      (o andamento ao vivo do `listar`; no qobuz, também o banner do iOS).
    * `problemas()` devolve um contador que SÓ SOBE quando algo deu errado
      (faixa que falhou, álbum incompleto); se subir durante um link, o link
      conta como "não baixou".
    * Um link que levanta erro vai para `.falhou` e a fila segue.
    * Interrompido no meio (Ctrl+C, cancelamento), o link volta à fila.

    Levanta `FilaOcupada` se outro consumidor já está rodando.
    """
    f = fila or Fila()
    if f.esta_ativo():
        raise FilaOcupada(
            "Outro download da fila já está rodando "
            f"(se ele foi encerrado, aguarde {ATIVO_VALIDADE_S:.0f} s)."
        )
    voltaram = f.recuperar_andamento()
    if voltaram:
        logger.debug("fila: %d link(s) de uma execução anterior voltaram", voltaram)
    f.marcar_ativo()

    async def _bater() -> None:
        while True:
            await asyncio.sleep(batimento)
            f.marcar_ativo()

    coracao = asyncio.get_running_loop().create_task(_bater())
    resultado = Resultado()
    restantes = [str(link) for link in iniciais]
    try:
        while True:
            item: Item | None = None
            if restantes:
                link = restantes.pop(0)
            else:
                item = f.reivindicar()
                if item is None:
                    break
                link = item.link
            resultado.links += 1
            esperando = len(restantes) + f.contar_pendentes()
            if ao_link is not None:
                ao_link(resultado.links, resultado.links + esperando, esperando)
            antes = problemas() if problemas is not None else 0
            motivo = ""
            try:
                await baixar([link])
            except (asyncio.CancelledError, KeyboardInterrupt, SystemExit):
                if item is not None:
                    f.devolver(item)  # não foi baixado: continua na fila
                raise
            except Exception as exc:
                motivo = f"{type(exc).__name__}: {exc}"
                logger.warning("Falha ao baixar %s: %s", link_curto(link), exc)
            if not motivo and problemas is not None and problemas() > antes:
                motivo = "faixas com falha ou álbum incompleto"
            if motivo:
                resultado.falharam.append(link)
                if ao_falhar is not None:
                    ao_falhar(link)
                if item is not None:
                    f.falhar(item, motivo)
                else:
                    f.registrar_falho(link, motivo)
            elif item is not None:
                f.concluir(item)
    finally:
        coracao.cancel()
        f.limpar_ativo()
    return resultado


# ----------------------------------------------------------------------------
# Linha de comando:  python3 -m tidal_dl.fila adicionar|listar|repetir|limpar
# ----------------------------------------------------------------------------
def _texto_adicao(adicao: Adicao, nome: str = "") -> str:
    rotulo = rotulo_com_nome(adicao.link, nome)
    if adicao.resultado == "invalido":
        return (
            "Link não reconhecido: só álbum, faixa, playlist, artista ou "
            f"vídeo do Tidal.\n{link_curto(adicao.link)}"
        )
    if adicao.resultado == "repetido":
        return f"Já está na fila (posição {adicao.posicao})\n{rotulo}"
    if adicao.resultado == "andamento":
        return f"Já está sendo baixado agora\n{rotulo}"
    if adicao.rodando:
        aviso = "Há um download em andamento: este link entra sozinho."
    else:
        aviso = "Nenhum download rodando: inicie o Long Command."
    return f"{_rotulo_accent('Na fila')}: posição {adicao.posicao}\n{rotulo}\n{aviso}"


def _rotulo_accent(texto: str) -> str:
    """Rótulo antes de ``:`` em accent, só quando há cor de verdade.

    A saída da fila é consumida pelo Atalho do iOS (texto puro): sem TTY
    e sem FORCE_COLOR, ou com NO_COLOR, nada de ANSI -- igual ao qobuz.
    """
    if os.environ.get("NO_COLOR") or not (sys.stdout.isatty() or os.environ.get("FORCE_COLOR")):
        return texto
    try:
        from tidal_dl.ui.color import ACCENT

        escape = ACCENT.escape if hasattr(ACCENT, "escape") else str(ACCENT)
    except Exception:
        return texto
    if not escape:
        return texto
    cabeca, sep, cauda = texto.partition(":")
    if not sep:
        return f"{escape}{texto}\x1b[0m"
    return f"{escape}{cabeca}:{sep and ''}\x1b[0m{cauda}"


def _aviso_sem_nome() -> str:
    """Linha final dizendo por que uma consulta de nome falhou (se falhou)."""
    motivo = ultimo_erro()
    return f"\n\nSem o nome: {motivo}" if motivo else ""


def _comando_adicionar(fila: Fila, links: list[str]) -> int:
    _ultimo_erro.clear()
    adicoes = fila.adicionar_varios(links)
    textos = []
    for a in adicoes:
        nome = "" if a.resultado == "invalido" else fila.nome_do_link(a.link)
        textos.append(_texto_adicao(a, nome))
    fila.descarregar_nomes()
    print("\n\n".join(textos) + _aviso_sem_nome())
    return 2 if any(a.resultado == "invalido" for a in adicoes) else 0


def _comando_listar(fila: Fila) -> int:
    _ultimo_erro.clear()
    pendentes, andamento, falhos = fila.listar_tudo()
    partes = [f"{len(pendentes)} esperando"]
    if andamento:
        partes.append(f"{len(andamento)} baixando")
    if falhos:
        verbo = "falhou" if len(falhos) == 1 else "falharam"
        partes.append(f"{len(falhos)} {verbo}")
    ao_vivo = fila.ler_andamento()
    if fila.esta_ativo() or ao_vivo:
        estado = "Download em andamento."
    else:
        estado = "Nenhum download rodando."
    linhas = [f"{_rotulo_accent('Fila')}: {' · '.join(partes)}", estado]
    if ao_vivo:
        linhas.append(f"Agora: {ao_vivo['nome'] or ao_vivo['titulo']}")
        if ao_vivo["nome"] and ao_vivo["titulo"]:
            linhas.append(f"       {ao_vivo['titulo']}")
    fim_da_rede = time.monotonic() + LISTAR_ORCAMENTO_S
    for titulo, itens in (
        ("Baixando", andamento),
        ("Esperando", pendentes),
        ("Falharam", falhos),
    ):
        if not itens:
            continue
        linhas.append("")
        linhas.append(_rotulo_accent(titulo))
        for n, item in enumerate(itens, start=1):
            extra = f" ({item.motivo})" if item.motivo else ""
            restante = fim_da_rede - time.monotonic()
            nome = fila.nome_do_link(
                item.link,
                rede=restante > 0,
                timeout=min(BUSCA_TIMEOUT_S, max(restante, 0.0)),
            )
            linhas.append(f"{n}. {rotulo_com_nome(item.link, nome)}{extra}")
    fila.descarregar_nomes()
    print("\n".join(linhas) + _aviso_sem_nome())
    return 0


def _comando_nome(fila: Fila, links: list[str]) -> int:
    """Mostra `[ ÁLBUM ] Artista — Título` de cada link (para o Atalho avisar antes)."""
    _ultimo_erro.clear()
    linhas = []
    for link in links:
        if chave_do_link(link) is None:
            linhas.append(f"Link não reconhecido: {link_curto(link)}")
        else:
            linhas.append(rotulo_com_nome(link, fila.nome_do_link(link)))
    fila.descarregar_nomes()
    print("\n".join(linhas) + _aviso_sem_nome())
    return 0


ACOES = ("adicionar", "listar", "nome", "repetir", "limpar")
LIMPAR_OPCOES = ("tudo", "falhos", "pendentes")


def _comando_repetir(fila: Fila) -> int:
    total = fila.repetir()
    print(f"{total} link(s) voltaram para a fila.")
    return 0


def _comando_limpar(fila: Fila, o_que: str = "tudo") -> int:
    total = fila.limpar(
        pendentes=o_que in ("tudo", "pendentes"),
        falhos=o_que in ("tudo", "falhos"),
    )
    print(f"{total} link(s) apagados da fila.")
    return 0


def _uso(texto: str) -> int:
    """Mensagem de uso errado (código 2, como os demais comandos)."""
    print(texto, file=sys.stderr)
    return 2


def executar(acao: str, argumentos: Iterable[str] = (), fila: Fila | None = None) -> int:
    """Roda uma ação da fila e devolve o código de saída.

    É o que `tidal-dl fila AÇÃO ...` usa (sem login nem rede, exceto a consulta
    do nome do link). `python3 -m tidal_dl.fila` faz o mesmo pelo argparse
    daqui. Uso errado devolve 2 e escreve no stderr.
    """
    itens = [str(a) for a in argumentos]
    f = fila or Fila()
    if acao in ("adicionar", "nome"):
        if not itens:
            return _uso(f"Uso: tidal-dl fila {acao} LINK [LINK ...]")
        return (_comando_adicionar if acao == "adicionar" else _comando_nome)(f, itens)
    if acao == "limpar":
        o_que = itens[0] if itens else "tudo"
        if len(itens) > 1 or o_que not in LIMPAR_OPCOES:
            return _uso(f"Uso: tidal-dl fila limpar [{' | '.join(LIMPAR_OPCOES)}]")
        return _comando_limpar(f, o_que)
    if acao in ("listar", "repetir"):
        if itens:
            return _uso(f"Uso: tidal-dl fila {acao} (sem argumentos)")
        return _comando_listar(f) if acao == "listar" else _comando_repetir(f)
    return _uso(f"Ação desconhecida: {acao}. Use: {', '.join(ACOES)}.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m tidal_dl.fila",
        description=(
            "Fila de links do modo Atalho do iOS. Para baixar a fila: "
            "tidal-dl dl --atalho @fila (no Atalho) ou tidal-dl fila baixar "
            "(direto no a-Shell)"
        ),
    )
    parser.add_argument("--dir", metavar="PASTA", default=None, help="pasta da fila (avançado)")
    sub = parser.add_subparsers(dest="acao", required=True)
    add = sub.add_parser("adicionar", help="coloca um ou mais links na fila")
    add.add_argument("LINK", nargs="+")
    sub.add_parser("listar", help="mostra o que está na fila e o andamento")
    nm = sub.add_parser("nome", help="mostra o tipo, o artista e o título de um link")
    nm.add_argument("LINK", nargs="+")
    sub.add_parser("repetir", help="devolve à fila os links que falharam")
    lim = sub.add_parser("limpar", help="apaga links da fila")
    lim.add_argument(
        "o_que",
        nargs="?",
        choices=LIMPAR_OPCOES,
        default="tudo",
        help="o que apagar (padrão: pendentes e falhos)",
    )
    args = parser.parse_args(argv)
    fila = Fila(args.dir)
    if args.acao in ("adicionar", "nome"):
        return executar(args.acao, args.LINK, fila)
    if args.acao == "limpar":
        return executar("limpar", [args.o_que], fila)
    return executar(args.acao, (), fila)


if __name__ == "__main__":
    sys.exit(main())
