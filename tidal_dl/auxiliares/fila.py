# ==============================================================================
# MÓDULO: fila.py (TIDAL-DL-ULTRA)
# DESCRIÇÃO: Fila ÚNICA compartilhada de links (udl, Qobuz e Tidal).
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
#     retry (Long):        tidal-dl retry --atalho   (ou: tidal-dl fila retry)
#
#   `retry` baixa de novo só o que faltou/falhou (itens `.falhou`, na
#   ordem original, um por vez, delegando ao dono/perfil do item);
#   pendentes intocados, prontas puladas pelo já-existe do dono,
#   completou sai da fila, faltou continua falho com falta/motivo real
#   e tentativas+1. `repetir` continua só devolvendo p/ pendente.
#
#   `@fila` pode vir junto de links normais: `dl --atalho LINK1 @fila`.
#
#   UMA fila só, compartilhada pelos três programas (udl, qobuz-dl e
#   tidal-dl): qualquer porta aceita link do Tidal e do Qobuz, e quem
#   consome baixa os próprios e DELEGA os do outro programa ao dono, na
#   ordem global de chegada, intercalados. Não existe fila "do Tidal":
#   cada item sabe qual programa é dono do link.
#
#   O mesmo conjunto de ações existe como subcomando do programa:
#   `tidal-dl fila adicionar|listar|nome|repetir|limpar|baixar|remover`
#   (`executar` daqui cuida de todas menos `baixar`, sem login; o `baixar`
#   roda pelo `dl @fila`). Perfil não cria fila separada: `--perfil NOME`
#   ao adicionar grava o perfil NO ITEM, e a delegação usa esse perfil no
#   programa dono (sem perfil gravado, vale o padrão de cada programa).
#
#   Com `--atalho` (atalho.py) o banner do iOS ganha a tela da fila e o
#   resumo final lista os links que falharam; sem ele, o download sai com
#   a saída normal do terminal (ver docs/IOS_ATALHO.md).
#
# Como a fila é guardada (sem trava, sem banco)
#   Na pasta compartilhada do ultra-core (`<config ultra-dl>/fila`; no
#   a-Shell, `Documents/.ultra-dl/fila`), um arquivo por item:
#     <instante>-<id>.link        pendente
#     <instante>-<id>.andamento   sendo baixado agora
#     <instante>-<id>.falhou      não baixou (volta com `repetir`)
#   mais a marca `ativo`, o andamento ao vivo e o cache `nomes.json`
#   compartilhado (chaves com o programa: `tidal:album:123`,
#   `qobuz:album:123`). Criar e renomear arquivo é atômico: dois Atalhos
#   nunca se atrapalham, e a ordem é a do nome do arquivo (instante em
#   nanossegundos) -- a ordem global entre os dois serviços.
#   Conteúdo do item, uma informação por linha (formato igual nos três):
#     linha 1: o link
#     linhas seguintes: `campo: valor` (programa, perfil, tentativas,
#       flags em JSON, motivo) -- item antigo (link + motivo solto na
#       linha 2) continua sendo lido.
#   `ULTRA_DL_FILA_DIR` muda o lugar para os três de uma vez; as variáveis
#   antigas (`TIDAL_DL_FILA_DIR`/`QOBUZ_DL_FILA_DIR`) apontam para o mesmo
#   lugar. O ultra-core publicado (0.9.4) ainda não traz a fila
#   compartilhada: este módulo é a ponte/reserva local, no MESMO formato
#   e caminho que o núcleo novo vai usar (feature detection em
#   `diretorio_padrao`), sem subir o pin.
#
# Migração das filas antigas do Tidal
#   Na primeira leitura, a fila antiga (padrão e de cada perfil) é fundida
#   na única, na posição original de cada item, preservando pendentes,
#   falhos, motivo e perfil (o da pasta vira o perfil gravado no item);
#   `.andamento` órfão volta a pendente e link repetido entra uma vez só.
#   Nada some: a pasta antiga fica como backup, com a marca
#   `migrada-para-fila-unica.json` listando o que já foi importado -- se
#   uma versão antiga ainda gravar lá, a próxima leitura importa o item
#   novo (idempotente, sem duplicar). Migração só roda sem consumidor
#   ativo. As filas antigas do Qobuz e o `fila.json` do udl são fundidos
#   pelos donos (qobuz-dl e ultra-core), no mesmo formato.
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
import importlib.util
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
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

PROGRAMA_TIDAL = "tidal"
PROGRAMA_QOBUZ = "qobuz"
PROGRAMAS = (PROGRAMA_TIDAL, PROGRAMA_QOBUZ)
ENV_FILA_DIR = "ULTRA_DL_FILA_DIR"  # muda o lugar da fila única p/ os três
ENV_SESSAO = "ULTRA_DL_FILA_SESSAO"  # "1": chamado como delegado da fila
ENV_POSICAO = "ULTRA_DL_FILA_POSICAO"  # "i/N": posição na rodada da fila
ENV_MODO = "ULTRA_DL_FILA_MODO"  # "retry": posição é entre os falhos
MODO_RETRY = "retry"
SEM_FALHA = "Nenhuma falha para repetir."  # retry sem falho: texto, código 0
TITULO_MAX = 32  # banner do iOS: toda tela do retry cabe em 32
ARQUIVO_MIGRADA = "migrada-para-fila-unica.json"  # marca na pasta antiga
_CAMPOS_ITEM = ("programa", "perfil", "tentativas", "flags", "motivo", "nome", "parcial", "origem_andamento")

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

# Link do Qobuz, a MESMA regra do qobuz-dl-ultra (`auxiliares/fila.py` de
# lá): a fila única aceita os dois serviços em qualquer porta.
_LINK_QOBUZ = re.compile(
    r"^https?://(?:w{3}|open|play)\.qobuz\.com"
    r"(?:/[a-z]{2}-[a-z]{2})?/(album|artist|track|playlist|label)"
    r"(?:/[-\w]+)?/(\w+)",
    re.IGNORECASE,
)
_TIPOS_QOBUZ = {
    "album": "Álbum",
    "artist": "Artista",
    "track": "Faixa",
    "playlist": "Playlist",
    "label": "Gravadora",
}
_TIPOS_POR_PROGRAMA = {PROGRAMA_TIDAL: _TIPOS, PROGRAMA_QOBUZ: _TIPOS_QOBUZ}
_ROTULO_PROGRAMA = {PROGRAMA_TIDAL: "TIDAL", PROGRAMA_QOBUZ: "QOBUZ"}


class FilaOcupada(RuntimeError):
    """Já existe um consumidor da fila rodando (marca `ativo` recente)."""


class ProgramaAusente(RuntimeError):
    """O programa dono do link não está instalado (a mensagem instrui)."""


def chave_do_link(link: str) -> tuple[str, str] | None:
    """(tipo, id) do link do Tidal, ou None se não for um link do Tidal."""
    achado = _LINK.match(str(link).strip())
    if achado is None:
        return None
    tipo, ident = achado.group(1).lower(), achado.group(2)
    if tipo != "playlist" and not ident.isdigit():
        return None  # só playlist tem id não numérico (UUID)
    return tipo, ident


def chave_do_link_qobuz(link: str) -> tuple[str, str] | None:
    """(tipo, id) do link do Qobuz, ou None (mesma regra do qobuz-dl)."""
    achado = _LINK_QOBUZ.match(str(link).strip())
    if achado is None:
        return None
    return achado.group(1).lower(), achado.group(2)


def chave_geral(link: str) -> tuple[str, str, str] | None:
    """(programa, tipo, id) de um link da fila única, ou None."""
    chave = chave_do_link(link)
    if chave is not None:
        return (PROGRAMA_TIDAL, chave[0], chave[1])
    chave_q = chave_do_link_qobuz(link)
    if chave_q is not None:
        return (PROGRAMA_QOBUZ, chave_q[0], chave_q[1])
    return None


def programa_do_link(link: str) -> str | None:
    """`tidal`/`qobuz`: qual programa é dono do link (None se não é link)."""
    geral = chave_geral(link)
    return geral[0] if geral is not None else None


def link_curto(link: str, limite: int = 40) -> str:
    """`tidal.com/browse/album/123` (sem esquema, sem query, cortado).

    A query pode carregar token/código: nunca vai para o resultado do
    Atalho (texto puro) nem para o resumo."""
    texto = re.sub(r"^https?://", "", str(link).strip())
    texto = texto.split("?", 1)[0].split("#", 1)[0]
    return texto if len(texto) <= limite else texto[: limite - 1] + "…"


def rotulo_do_link(link: str) -> str:
    """`Álbum 123`: o que dá para dizer sem consultar a rede."""
    geral = chave_geral(link)
    if geral is None:
        return link_curto(link)
    tipos = _TIPOS_POR_PROGRAMA[geral[0]]
    return f"{tipos.get(geral[1], geral[1])} {geral[2]}"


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


def etiqueta_do_tipo(tipo: str, programa: str = PROGRAMA_TIDAL) -> str:
    """`[ TIDAL · ÁLBUM ]`, `[ QOBUZ · PLAYLIST ]`... (programa e tipo)."""
    tipos = _TIPOS_POR_PROGRAMA.get(programa, _TIPOS)
    rotulo = _ROTULO_PROGRAMA.get(programa, programa.upper())
    return f"[ {rotulo} · {tipos.get(tipo, tipo).upper()} ]"


def rotulo_com_nome(link: str, nome: str = "") -> str:
    """`[ TIDAL · ÁLBUM ] Artista — Título`; sem nome, o id do link."""
    geral = chave_geral(link)
    if geral is None:
        return link_curto(link)
    return f"{etiqueta_do_tipo(geral[1], geral[0])} {nome or geral[2]}"


def _corte_meio(texto: str, limite: int) -> str:
    """Corta no meio com reticências (começo e fim sobrevivem)."""
    texto = " ".join(str(texto).split())
    if len(texto) <= limite:
        return texto
    if limite < 5:
        return texto[: max(limite - 1, 0)] + "…" if limite > 0 else ""
    resto = limite - 1
    esquerda = (resto + 1) // 2
    return texto[:esquerda].rstrip() + "…" + texto[-(resto - esquerda):].lstrip()


def encurtar_nome(nome: str, limite: int = TITULO_MAX) -> str:
    """``Artista — Título`` dentro de ``limite``, orçamento dividido."""
    texto = " ".join(str(nome or "").split())
    if len(texto) <= limite:
        return texto
    artista, sep, titulo = texto.partition(" — ")
    if not sep:
        artista, sep, titulo = texto.partition(" - ")
    if not sep or not artista or not titulo:
        return _corte_meio(texto, limite)
    sobra = limite - len(" — ")
    if sobra < 2:
        return _corte_meio(texto, limite)
    limite_titulo = min(len(titulo), max((sobra * 3 + 4) // 5, sobra - len(artista)))
    limite_artista = sobra - limite_titulo
    if limite_artista > len(artista):
        limite_titulo += limite_artista - len(artista)
        limite_artista = len(artista)
    return f"{_corte_meio(artista, limite_artista)} — {_corte_meio(titulo, limite_titulo)}"


def titulo_retry(indice: int, total: int, nome: str = "") -> str:
    """Tela do banner: ``Retry 1/3 · KATSEYE — WILD`` (≤ 32).

    Posição entre os falhos só com mais de 1 (sem ``Retry 1/1``); sem
    nome conhecido, só a posição (nunca o ID sozinho na tela)."""
    base = f"Retry {indice}/{total}" if total > 1 else "Retry"
    limpo = " ".join(str(nome or "").split())
    if not limpo:
        return base[:TITULO_MAX]
    prefixo = f"{base} · "
    return prefixo + encurtar_nome(limpo, TITULO_MAX - len(prefixo))


def titulo_falta(quantidade: int) -> str:
    """Tela do que falta: ``Retry · falta 1 faixa`` (≤ 32)."""
    if quantidade <= 1:
        return "Retry · falta 1 faixa"
    return f"Retry · faltam {quantidade} faixas"[:TITULO_MAX]


def _inteiro_detalhe(dados: Any, chave: str) -> int:
    valor = dados.get(chave) if isinstance(dados, dict) else None
    return valor if isinstance(valor, int) and not isinstance(valor, bool) else 0


def detalhe_do_json(dados: Any) -> dict[str, Any]:
    """Detalhe de um item a partir do JSON interno do dono.

    Lido mesmo com código de saída 1 (parcial): nome, novas, já
    estavam (puladas), prontas/total, faltaram com motivo e o
    ``completo`` real -- 13/13 prontas sem falha é completo mesmo se
    o processo saiu 1 (o sucesso não vira falha no retry/resumo)."""
    detalhe: dict[str, Any] = {
        "nome": "", "tipo": "", "novas": 0, "ja_estavam": 0, "prontas": 0,
        "total": 0, "falhas": 0, "faltaram": [], "motivo": "",
        "completo": False, "login_expirado": False,
    }
    if not isinstance(dados, dict):
        return detalhe
    itens = [i for i in dados.get("itens") or [] if isinstance(i, dict)] if isinstance(dados.get("itens"), list) else []
    fonte = itens[0] if len(itens) == 1 else dados
    if len(itens) > 1:  # discografia/playlist de álbuns: soma, nome do 1º
        detalhe["nome"] = str(itens[0].get("nome") or "")
        for item in itens:
            for chave in ("novas", "prontas", "total", "falhas"):
                detalhe[chave] += _inteiro_detalhe(item, chave)
            detalhe["ja_estavam"] += _inteiro_detalhe(item, "puladas") or _inteiro_detalhe(item, "ja_estavam")
            if isinstance(item.get("faltaram"), list):
                detalhe["faltaram"].extend(f for f in item["faltaram"] if isinstance(f, dict))
            if not detalhe["motivo"]:
                detalhe["motivo"] = str(item.get("motivo") or "")
    else:
        detalhe["nome"] = str(fonte.get("nome") or "")
        detalhe["tipo"] = str(fonte.get("tipo") or "")
        for chave in ("novas", "prontas", "total", "falhas"):
            detalhe[chave] = _inteiro_detalhe(fonte, chave)
        detalhe["ja_estavam"] = _inteiro_detalhe(fonte, "puladas") or _inteiro_detalhe(fonte, "ja_estavam")
        if isinstance(fonte.get("faltaram"), list):
            detalhe["faltaram"] = [f for f in fonte["faltaram"] if isinstance(f, dict)]
        detalhe["motivo"] = str(fonte.get("motivo") or "")
    if not detalhe["prontas"]:
        detalhe["prontas"] = detalhe["novas"] + detalhe["ja_estavam"]
    if not detalhe["total"] and detalhe["prontas"] and detalhe["faltaram"]:
        detalhe["total"] = detalhe["prontas"] + len(detalhe["faltaram"])
    if not detalhe["falhas"] and detalhe["faltaram"]:
        detalhe["falhas"] = len(detalhe["faltaram"])
    detalhe["completo"] = bool(
        (len(itens) <= 1 or all(i.get("ok") for i in itens))
        and not detalhe["falhas"]
        and not detalhe["faltaram"]
        and detalhe["total"]
        and detalhe["prontas"] >= detalhe["total"]
    ) or bool(dados.get("ok") and not detalhe["falhas"] and not detalhe["faltaram"] and (itens or detalhe["total"]))
    motivo_min = detalhe["motivo"].lower()
    detalhe["login_expirado"] = any(
        marca in motivo_min
        for marca in ("login expirado", "sessão expirada", "sessao expirada", "autenticação expirada", "login ausente")
    )
    return detalhe


def motivo_do_detalhe(detalhe: dict[str, Any], programa: str = "") -> str:
    """Motivo real em pt-BR p/ o ``.falhou`` (nunca só ID/código 1)."""
    faltaram = detalhe.get("faltaram") or []
    prontas, total = int(detalhe.get("prontas") or 0), int(detalhe.get("total") or 0)
    motivo = " ".join(str(detalhe.get("motivo") or "").split())
    nome_programa = _ROTULO_PROGRAMA.get(programa, programa.upper()) if programa else ""
    if detalhe.get("login_expirado"):
        base = motivo or "login expirado"
        if programa == PROGRAMA_TIDAL:
            return f"{base}: rode `tidal-dl login` e depois `tidal-dl retry`"
        if programa == PROGRAMA_QOBUZ:
            return f"{base}: rode `qobuz-dl login` e depois `tidal-dl retry`"
        return f"{base}: entre de novo no programa dono e rode `tidal-dl retry`"
    if faltaram:
        partes = []
        if total and prontas:
            partes.append(f"parcial: {prontas}/{total} faixas prontas")
        elif prontas:
            partes.append(f"parcial: {prontas} faixa(s) pronta(s)")
        primeira = faltaram[0] if isinstance(faltaram[0], dict) else {}
        numero = str(primeira.get("numero") or "").strip()
        titulo_faixa = str(primeira.get("titulo") or primeira.get("nome") or "").strip()
        rotulo = f"{numero.zfill(2)} {titulo_faixa}".strip() if numero else titulo_faixa
        motivo_faixa = " ".join(str(primeira.get("motivo") or "").split()) or motivo
        falta = f"falta {len(faltaram)} faixa" if len(faltaram) == 1 else f"faltam {len(faltaram)} faixas"
        if rotulo:
            falta += f" ({rotulo})"
        if motivo_faixa:
            falta += f": {motivo_faixa}"
        partes.append(falta)
        return "; ".join(partes)
    if motivo:
        return motivo
    if nome_programa:
        return f"{nome_programa} não baixou e não informou o motivo"
    return "não baixou e o programa dono não informou o motivo"


def _rede_ligada() -> bool:
    desligada = {"0", "false", "nao", "não"}
    return all(
        os.environ.get(nome, "1").strip().lower() not in desligada
        for nome in ("TIDAL_DL_FILA_REDE", "QOBUZ_DL_FILA_REDE")
    )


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


# Nome de link do Qobuz visto daqui: cache compartilhado, o trecho legível
# do próprio link (slug) e a API pública do Qobuz (só com o app_id padrão
# do qobuz-dl-ultra, SEM token: credencial do outro programa não se lê
# daqui). Sem nome de verdade, mostra o id -- nunca inventa.
API_BASE_QOBUZ = "https://www.qobuz.com/api.json/0.2"
APP_ID_QOBUZ_PADRAO = "798273057"  # o mesmo padrão do qobuz-dl-ultra
_PARAMETRO_ID_QOBUZ = {
    "album": "album_id",
    "artist": "artist_id",
    "track": "track_id",
    "playlist": "playlist_id",
    "label": "label_id",
}
_SLUG_QOBUZ = re.compile(
    r"/(?:album|artist|track|playlist|label)/([-\w]+)/\w+", re.IGNORECASE
)


def nome_do_slug_qobuz(link: str) -> str:
    """Plano B sem rede: o trecho do link (`esu-baixo-eru` → `Esu Baixo Eru`)."""
    achado = _SLUG_QOBUZ.search(str(link))
    if achado is None:
        return ""
    return " ".join(parte.capitalize() for parte in achado.group(1).split("-") if parte)


def _nome_da_resposta_qobuz(tipo: str, dados: Any) -> str:
    """`Artista — Título` (álbum/faixa) ou só o nome, como no qobuz-dl."""
    if not isinstance(dados, dict):
        return ""

    def _nome(valor: Any) -> str:
        return str(valor.get("name") or "").strip() if isinstance(valor, dict) else ""

    if tipo in ("album", "track"):
        titulo = str(dados.get("title") or "").strip()
        versao = str(dados.get("version") or "").strip()
        if titulo and versao:
            titulo = f"{titulo} ({versao})"
        if tipo == "album":
            artista = _nome(dados.get("artist"))
        else:
            album_bruto = dados.get("album")
            album: dict[str, Any] = album_bruto if isinstance(album_bruto, dict) else {}
            artista = _nome(dados.get("performer")) or _nome(album.get("artist"))
        return f"{artista} — {titulo}" if artista and titulo else titulo or artista
    return str(dados.get("name") or "").strip()


def buscar_nome_qobuz(
    link: str, timeout: float = BUSCA_TIMEOUT_S, abrir: Any = None
) -> str | None:
    """Pergunta o nome à API pública do Qobuz (sem login). None se não deu."""
    chave = chave_do_link_qobuz(link)
    if chave is None or not _rede_ligada() or timeout <= 0:
        return None
    tipo, ident = chave
    consulta = urllib.parse.urlencode(
        {_PARAMETRO_ID_QOBUZ[tipo]: ident, "app_id": APP_ID_QOBUZ_PADRAO}
    )
    url = f"{API_BASE_QOBUZ}/{tipo}/get?{consulta}"
    pedido = urllib.request.Request(
        url,
        headers={"X-App-Id": APP_ID_QOBUZ_PADRAO, "User-Agent": "Mozilla/5.0"},
    )
    try:
        with (abrir or urllib.request.urlopen)(pedido, timeout=timeout) as resposta:
            dados = json.loads(resposta.read().decode("utf-8"))
    except Exception as exc:  # sem rede, tempo esgotado, JSON ruim
        _registrar_erro(f"{type(exc).__name__}: {exc}")
        return None
    nome = _nome_da_resposta_qobuz(tipo, dados)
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


def _pasta_config_ultra() -> str:
    """`<config ultra-dl>`: a pasta do orquestrador (`udl`), onde a fila mora.

    Mesma regra do ultra-core (`orquestrador.config.pasta_config`): no
    a-Shell, `Documents/.ultra-dl`; fora, `~/.config/ultra-dl`;
    `ULTRA_DL_CONFIG_DIR` muda. Quando o núcleo instalado expõe a regra,
    ela é usada (feature detection); a reserva local é idêntica.
    """
    manual = os.environ.get("ULTRA_DL_CONFIG_DIR", "").strip()
    if manual:
        return os.path.normpath(os.path.expanduser(manual))
    for nome in ("TIDAL_DL_IOS_HOME", "QOBUZ_DL_IOS_HOME"):
        ios_home = os.environ.get(nome, "").strip()
        if ios_home:
            return os.path.join(ios_home, ".ultra-dl")
    try:
        from ultra_core.orquestrador.config import pasta_config

        return str(pasta_config())
    except Exception:
        pass
    casa = os.path.expanduser("~")
    if "/Containers/Data/Application/" in casa.replace("\\", "/") and os.path.isdir(
        os.path.join(casa, "Documents")
    ):
        return os.path.join(casa, "Documents", ".ultra-dl")
    return os.path.join(casa, ".config", "ultra-dl")


def diretorio_padrao() -> str:
    """Pasta da fila única: `<config ultra-dl>/fila`, igual nos três.

    `ULTRA_DL_FILA_DIR` muda o lugar para todos; as variáveis antigas por
    programa (`TIDAL_DL_FILA_DIR`, `QOBUZ_DL_FILA_DIR`) apontam para o
    mesmo lugar. Se o ultra-core instalado já trouxer a fila
    compartilhada (`ultra_core.fila`), o caminho é o dele; com o núcleo
    publicado (0.9.4, sem a fila), vale a reserva local, mesmo caminho.
    Perfil não muda a pasta: a fila é uma só para todos os perfis.
    """
    for nome in (ENV_FILA_DIR, "QOBUZ_DL_FILA_DIR", "TIDAL_DL_FILA_DIR"):
        manual = os.environ.get(nome, "").strip()
        if manual:
            return manual
    try:
        # Feature detection: o núcleo novo expõe ultra_core.fila; o
        # publicado (0.9.4) não, e a reserva local usa o mesmo caminho.
        modulo = importlib.import_module("ultra_core.fila")
        return str(modulo.diretorio_padrao())
    except Exception:
        pass
    return os.path.join(_pasta_config_ultra(), "fila")


def _pastas_antigas() -> list[tuple[str, str]]:
    """Filas antigas do Tidal a fundir: [(pasta, perfil)] padrão + perfis."""
    try:
        from tidal_dl.auxiliares.utils import get_config_paths
        from tidal_dl.configuracao import perfil as _perfil

        caminhos = get_config_paths()
        raiz = _perfil.raiz_do_programa(caminhos["config_file"])
    except Exception:
        return []
    pastas = [(os.path.join(raiz, "fila"), "")]
    pasta_perfis = os.path.join(raiz, "perfis")
    try:
        nomes = sorted(os.listdir(pasta_perfis))
    except OSError:
        nomes = []
    for nome in nomes:
        candidata = os.path.join(pasta_perfis, nome, "fila")
        if os.path.isdir(candidata):
            pastas.append((candidata, nome))
    return pastas


def perfil_ativo() -> str:
    """Perfil em vigor neste processo (``""`` = padrão), sem levantar erro."""
    try:
        from tidal_dl.configuracao import perfil as _perfil

        return _perfil.nome_ativo() or ""
    except Exception:
        return os.environ.get("TIDAL_DL_PROFILE", "").strip()


@dataclass
class Item:
    nome: str  # nome do arquivo
    caminho: str
    link: str
    estado: str  # "pendente" | "andamento" | "falhou"
    motivo: str = ""
    programa: str = ""  # dono do link: "tidal" | "qobuz" ("" = deduzir)
    perfil: str = ""  # perfil gravado no item ("" = padrão do programa)
    tentativas: int = 0
    flags: list[str] = field(default_factory=list)
    nome_aprendido: str = ""  # nome aprendido (resumo/listar sem depender só do ID)
    parcial: dict[str, Any] = field(default_factory=dict)  # falta/motivo do parcial
    origem_andamento: str = ""  # "retry" | "baixar": p/ onde o órfão volta
    dados: dict[str, Any] = field(default_factory=dict)  # JSON do ultra-core, preservado

    @property
    def dono(self) -> str:
        """Programa dono do item (gravado, ou deduzido do link)."""
        return self.programa or programa_do_link(self.link) or PROGRAMA_TIDAL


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
    # Um registro por link processado, na ordem: {"link", "programa",
    # "ok", "motivo"} -- é o que o resumo final único mostra por item.
    itens: list[dict[str, Any]] = field(default_factory=list)
    concluidos: list[Item] = field(default_factory=list)  # retry: completaram
    falhos: list[Item] = field(default_factory=list)  # retry: continuam falhos
    cancelado: bool = False
    codigo: int = 0


class Fila:
    def __init__(
        self,
        diretorio: str | None = None,
        relogio: Callable[[], float] = time.time,
        antigas: list[tuple[str, str]] | None = None,
    ) -> None:
        self.dir = diretorio or diretorio_padrao()
        self._relogio = relogio
        self._nomes_cache: dict[str, str] | None = None
        self._nomes_assinatura: tuple[int, int] | None = None
        self._nomes_pendentes: dict[str, str] = {}
        # Filas antigas do Tidal a fundir na única. Só a fila padrão
        # migra sozinha; pasta explícita (testes, --dir) só migra o que
        # for passado em `antigas`.
        if antigas is not None:
            self._antigas = list(antigas)
        elif diretorio is None:
            self._antigas = _pastas_antigas()
        else:
            self._antigas = []
        self._migrando = False
        self.sem_migracao = False  # simulação: só leitura, não importa antigas

    # -- arquivos ----------------------------------------------------------
    def _garantir(self) -> None:
        os.makedirs(self.dir, exist_ok=True)

    @staticmethod
    def _item_de_linhas(nome: str, caminho: str, estado: str, linhas: list[str]) -> Item | None:
        if not linhas or not linhas[0].strip():
            return None
        item = Item(nome, caminho, linhas[0].strip(), estado)
        for linha in linhas[1:]:
            texto = linha.strip()
            if not texto:
                continue
            campo, sep, valor = texto.partition(":")
            if not sep or campo.strip().lower() not in _CAMPOS_ITEM:
                campo, sep, valor = texto.partition("=")
            campo = campo.strip().lower()
            if sep and campo in _CAMPOS_ITEM:
                valor = valor.strip()
                if campo == "programa" and valor.lower() in PROGRAMAS:
                    item.programa = valor.lower()
                elif campo == "perfil":
                    item.perfil = valor
                elif campo == "tentativas":
                    try:
                        item.tentativas = max(0, int(valor))
                    except ValueError:
                        pass
                elif campo == "flags":
                    try:
                        dados = json.loads(valor)
                    except ValueError:
                        dados = []
                    if isinstance(dados, list):
                        item.flags = [str(f) for f in dados]
                elif campo == "motivo":
                    item.motivo = valor
                elif campo == "nome":
                    item.nome_aprendido = valor
                elif campo == "parcial":
                    try:
                        dados_parcial = json.loads(valor)
                    except ValueError:
                        dados_parcial = {}
                    if isinstance(dados_parcial, dict):
                        item.parcial = dados_parcial
                elif campo == "origem_andamento":
                    item.origem_andamento = valor
            elif not item.motivo:
                item.motivo = texto  # motivo solto do formato antigo
        return item

    def _ler(self, nome: str, estado: str, pasta: str | None = None) -> Item | None:
        caminho = os.path.join(pasta or self.dir, nome)
        try:
            with open(caminho, encoding="utf-8") as arquivo:
                texto = arquivo.read()
        except OSError:
            return None  # sumiu entre o `listdir` e a leitura
        bruto = texto.strip()
        if bruto.startswith("{"):
            # Item gravado pelo ultra-core novo (JSON): mesma fila, e os
            # campos dele são preservados na regravação (ponte/reserva).
            try:
                dados = json.loads(bruto)
            except ValueError:
                dados = None
            if isinstance(dados, dict) and str(dados.get("link") or "").strip():
                item = Item(nome, caminho, str(dados["link"]).strip(), estado)
                item.programa = str(dados.get("programa") or "").lower()
                if item.programa not in PROGRAMAS:
                    item.programa = ""
                item.perfil = str(dados.get("perfil") or "")
                item.tentativas = max(0, _inteiro_detalhe(dados, "tentativas"))
                flags = dados.get("flags")
                item.flags = [str(f) for f in flags] if isinstance(flags, list) else []
                item.motivo = str(dados.get("erro") or dados.get("motivo") or "")
                item.nome_aprendido = str(dados.get("nome") or "")
                parcial = dados.get("parcial")
                item.parcial = dict(parcial) if isinstance(parcial, dict) else {}
                item.origem_andamento = str(dados.get("origem_andamento") or "")
                item.dados = dict(dados)
                return item
        return self._item_de_linhas(nome, caminho, estado, texto.splitlines())

    @staticmethod
    def _conteudo(item: Item) -> str:
        """Texto do arquivo do item (formato igual nos três programas).

        Item vindo do JSON do ultra-core volta em JSON, com os campos
        dele preservados; os demais seguem nas linhas `campo: valor`
        da ponte/reserva (o núcleo publicado ainda não tem a fila)."""
        if item.dados:
            dados = dict(item.dados)
            dados.update({
                "link": item.link,
                "programa": item.dono,
                "perfil": item.perfil,
                "tentativas": item.tentativas,
                "flags": list(item.flags),
                "erro": item.motivo,
            })
            if item.nome_aprendido:
                dados["nome"] = item.nome_aprendido
            if item.parcial:
                dados["parcial"] = item.parcial
            else:
                dados.pop("parcial", None)
            if item.origem_andamento:
                dados["origem_andamento"] = item.origem_andamento
            else:
                dados.pop("origem_andamento", None)
            return json.dumps(dados, ensure_ascii=False) + "\n"
        linhas = [item.link]
        dono = item.programa or programa_do_link(item.link)
        if dono:
            linhas.append(f"programa: {dono}")
        if item.perfil:
            linhas.append(f"perfil: {item.perfil}")
        if item.tentativas:
            linhas.append(f"tentativas: {item.tentativas}")
        if item.flags:
            linhas.append("flags: " + json.dumps(item.flags, ensure_ascii=False))
        if item.motivo:
            linhas.append("motivo: " + " ".join(item.motivo.split())[:200])
        if item.nome_aprendido:
            # Depois do motivo: leitor antigo ignora a linha desconhecida
            # em vez de tomá-la como motivo solto.
            linhas.append("nome: " + " ".join(item.nome_aprendido.split())[:200])
        if item.parcial:
            linhas.append("parcial: " + json.dumps(item.parcial, ensure_ascii=False))
        if item.origem_andamento:
            linhas.append(f"origem_andamento: {item.origem_andamento}")
        return "\n".join(linhas) + "\n"

    def _gravar(self, caminho: str, item: Item) -> None:
        temporario = os.path.join(
            os.path.dirname(caminho) or ".", f".tmp-{uuid.uuid4().hex[:8]}"
        )
        with open(temporario, "w", encoding="utf-8") as arquivo:
            arquivo.write(self._conteudo(item))
        os.replace(temporario, caminho)

    def _listar(self, sufixo: str, estado: str) -> list[Item]:
        self.migrar_antigas()  # leitura importa o que a versão antiga gravou
        try:
            nomes = sorted(n for n in os.listdir(self.dir) if n.endswith(sufixo))
        except OSError:
            return []
        itens = (self._ler(nome, estado) for nome in nomes)
        return [item for item in itens if item is not None]

    def listar_tudo(self) -> tuple[list[Item], list[Item], list[Item]]:
        """(pendentes, andamento, falhos), migrando as antigas antes."""
        self.migrar_antigas()
        return self._listar_tudo_sem_migrar()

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
    def gravar_andamento(
        self, titulo: str, nome: str = "", *, modo: str = "", programa: str = "", posicao: str = ""
    ) -> None:
        try:
            self._garantir()
            temporario = os.path.join(self.dir, f".tmp-andamento-{uuid.uuid4().hex[:6]}")
            with open(temporario, "w", encoding="utf-8") as arquivo:
                json.dump(
                    {
                        "titulo": titulo, "nome": nome, "ts": time.time(),
                        "modo": modo, "programa": programa, "posicao": posicao,
                    },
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
                "modo": str(dados.get("modo", "")),
                "programa": str(dados.get("programa", "")),
                "posicao": str(dados.get("posicao", "")),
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
        self._nomes_cache = {str(k): str(v) for k, v in dados.items()} if isinstance(dados, dict) else {}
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
        de nomes por item. Vale para os dois serviços (cache com o
        programa na chave); link do Qobuz sem nome da API mostra o slug.
        """
        geral = chave_geral(link)
        if geral is None:
            return ""
        programa, tipo, ident = geral
        indice = f"{programa}:{tipo}:{ident}"
        cache = self.nomes()
        guardado = cache.get(indice, "")
        if not guardado and programa == PROGRAMA_TIDAL:
            # Cache antigo do Tidal (`album:id`, sem programa) continua
            # valendo p/ link do Tidal; p/ Qobuz nunca se inventa dele.
            guardado = cache.get(f"{tipo}:{ident}", "")
        if guardado:
            return guardado
        if rede:
            if buscar is not None:
                achado = buscar(link, timeout)
            elif programa == PROGRAMA_QOBUZ:
                achado = buscar_nome_qobuz(link, timeout)
            else:
                achado = buscar_nome(link, timeout)
            if achado:
                self._nomes_pendentes[indice] = achado
                return achado
        if programa == PROGRAMA_QOBUZ:
            # Sem nome da API, o trecho legível do próprio link (não inventa).
            return nome_do_slug_qobuz(link)
        return ""

    def nome_do_item(self, item: Item) -> str:
        """Nome conhecido do item sem rede: aprendido, cache ou slug."""
        if item.nome_aprendido and not item.nome_aprendido.isdigit():
            return item.nome_aprendido
        nome_parcial = str(item.parcial.get("nome") or "")
        if nome_parcial and not nome_parcial.isdigit():
            return nome_parcial
        return self.nome_do_link(item.link, rede=False)

    def guardar_detalhe(self, item: Item, detalhe: dict[str, Any]) -> None:
        """Grava nome/parcial aprendidos no item (vazio nunca apaga)."""
        mudou = False
        nome = " ".join(str(detalhe.get("nome") or "").split())
        if nome and not nome.isdigit() and nome != item.nome_aprendido:
            item.nome_aprendido = nome
            mudou = True
            geral = chave_geral(item.link)
            if geral is not None:
                self.guardar_nome(f"{geral[0]}:{geral[1]}:{geral[2]}", nome)
        parcial = {
            chave: detalhe[chave]
            for chave in ("nome", "tipo", "novas", "ja_estavam", "falhas", "prontas", "total", "faltaram", "motivo")
            if detalhe.get(chave)
        }
        if parcial and parcial != item.parcial:
            item.parcial = parcial
            mudou = True
        if mudou and item.caminho and os.path.exists(item.caminho):
            try:
                self._gravar(item.caminho, item)
            except OSError:
                pass  # detalhe é enfeite p/ resumo/listar; a fila segue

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
    def adicionar(self, link: str, perfil: str | None = None) -> Adicao:
        return self.adicionar_varios([link], perfil=perfil)[0]

    def adicionar_varios(
        self, links: list[str], perfil: str | None = None
    ) -> list[Adicao]:
        """Adiciona em lote: uma varredura da fila, não uma por link.

        Aceita link do Tidal e do Qobuz (fila única). O perfil gravado no
        item é o de ``perfil`` (None = perfil ativo do processo; "" =
        padrão do programa dono). Posições/resultados são os mesmos da
        sequência um a um (repetido dentro do próprio lote conta como
        repetido; repetido é por programa+tipo+id).
        """
        perfil_item = perfil_ativo() if perfil is None else perfil.strip()
        rodando = self.esta_ativo()
        pendentes, andamento, _falhos = self.listar_tudo()
        indice: dict[tuple[str, str, str], Adicao] = {}
        for posicao, item in enumerate(pendentes, start=1):
            chave_item = chave_geral(item.link)
            if chave_item is not None and chave_item not in indice:
                indice[chave_item] = Adicao(item.link, "repetido", posicao, rodando)
        for item in andamento:
            chave_item = chave_geral(item.link)
            if chave_item is not None and chave_item not in indice:
                indice[chave_item] = Adicao(item.link, "andamento", 0, rodando)
        total_pendentes = len(pendentes)
        proximo_instante: int | None = None
        saida: list[Adicao] = []
        for bruto in links:
            link = str(bruto).strip()
            chave = chave_geral(link)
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
            novo = Item(
                base + SUFIXO_PENDENTE,
                os.path.join(self.dir, base + SUFIXO_PENDENTE),
                link,
                "pendente",
                programa=chave[0],
                perfil=perfil_item,
            )
            self._gravar(novo.caminho, novo)
            total_pendentes += 1
            adicao = Adicao(link, "novo", total_pendentes, rodando)
            indice[chave] = Adicao(link, "repetido", total_pendentes, rodando)
            saida.append(adicao)
        return saida

    # -- quem consome ------------------------------------------------------
    def reivindicar(self, excluir: set[str] | None = None) -> Item | None:
        """Pega o próximo pendente (renomeia para `.andamento`) ou None.

        Só lê o candidato da vez (antes lia todos os pendentes a cada
        reivindicação: consumir a fila era O(N²) em leituras). `excluir`
        pula nomes já processados nesta rodada (simulação devolve o item
        à fila e ele não pode ser reivindicado de novo).
        """
        try:
            nomes = sorted(n for n in os.listdir(self.dir) if n.endswith(SUFIXO_PENDENTE))
        except OSError:
            return None
        for nome in nomes:
            if excluir and nome in excluir:
                continue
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
            item.origem_andamento = "baixar"
            try:
                self._gravar(item.caminho, item)
            except OSError:
                pass
            return item
        return None

    def reivindicar_falho(self, item: Item) -> Item | None:
        """Pega um `.falhou` específico p/ o retry (vira `.andamento`).

        Posição original preservada; pendentes nunca são tocados. Se o
        sistema matar o retry, o órfão volta a `.falhou` (origem
        gravada), não a pendente."""
        if item.estado != "falhou":
            return None
        destino = item.caminho[: -len(SUFIXO_FALHOU)] + SUFIXO_ANDAMENTO
        try:
            os.rename(item.caminho, destino)
        except OSError:
            return None  # sumiu ou outra porta pegou: segue p/ o próximo
        reivindicado = self._ler(os.path.basename(destino), "andamento") or item
        reivindicado.caminho, reivindicado.estado = destino, "andamento"
        reivindicado.nome = os.path.basename(destino)
        reivindicado.origem_andamento = MODO_RETRY
        try:
            self._gravar(reivindicado.caminho, reivindicado)
        except OSError:
            pass
        return reivindicado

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
        item.origem_andamento = ""
        try:
            self._gravar(item.caminho, item)
            self._mover(item, SUFIXO_PENDENTE, "pendente")
        except OSError:
            pass  # o arquivo já foi movido ou apagado por outro comando: a fila já está certa

    def falhar(self, item: Item, motivo: str = "", *, quantidade: int = 1) -> None:
        try:
            item.motivo = " ".join(motivo.split())[:300] or item.motivo
            item.tentativas += max(0, quantidade)
            item.origem_andamento = ""
            if not item.programa:
                item.programa = item.dono
            self._gravar(item.caminho, item)
            self._mover(item, SUFIXO_FALHOU, "falhou")
        except OSError:
            pass  # o arquivo sumiu: o link já não está na fila, não há o que marcar

    def devolver_falho(self, item: Item, motivo: str = "") -> None:
        """Volta a `.falhou` sem somar tentativa (Ctrl+C no retry)."""
        self.falhar(item, motivo, quantidade=0)

    def registrar_falho(
        self, link: str, motivo: str = "", perfil: str = "", flags: Iterable[str] = ()
    ) -> None:
        """Link dado na linha de comando que falhou: `repetir` também o traz."""
        try:
            self._garantir()
            base = self._base_nova()
            item = Item(
                base + SUFIXO_FALHOU,
                os.path.join(self.dir, base + SUFIXO_FALHOU),
                str(link).strip(),
                "falhou",
                motivo=" ".join(motivo.split())[:200],
                programa=programa_do_link(link) or PROGRAMA_TIDAL,
                perfil=perfil,
                tentativas=1,
                flags=list(flags),
            )
            self._gravar(item.caminho, item)
        except OSError as exc:
            logger.debug("fila: não consegui guardar o link que falhou (%s)", exc)

    def remover(self, item: Item) -> bool:
        """Apaga um item da fila (pendente ou falho). True se apagou."""
        try:
            os.remove(item.caminho)
            return True
        except OSError:
            return False

    def remover_por_posicao(self, posicao: int) -> Item | None:
        """Remove o item da posição do `listar` (1 = primeiro da tela).

        A numeração do `listar` é global: baixando, esperando, falharam.
        Item baixando não se remove (devolve None e nada é apagado).
        """
        if self.esta_ativo():
            return None  # posição muda com a rodada: remova pelo link
        pendentes, andamento, falhos = self.listar_tudo()
        todos = [*andamento, *pendentes, *falhos]
        if not 1 <= posicao <= len(todos):
            return None
        item = todos[posicao - 1]
        if item.estado == "andamento":
            return None
        return item if self.remover(item) else None

    def remover_por_link(self, link: str) -> Item | None:
        """Remove o item desse link (pendente ou falho), se estiver na fila."""
        chave = chave_geral(link)
        if chave is None:
            return None
        pendentes, _andamento, falhos = self.listar_tudo()
        for item in [*pendentes, *falhos]:
            if chave_geral(item.link) == chave:
                return item if self.remover(item) else None
        return None

    def recuperar_andamento(self) -> int:
        """`.andamento` órfão volta à origem: baixar→pendente, retry→falho."""
        total = 0
        for item in self.em_andamento():
            if item.origem_andamento == MODO_RETRY:
                self.devolver_falho(item)
            else:
                self.devolver(item)
            total += 1
        return total

    def repetir(self) -> int:
        """`.falhou` volta a `.link` (mantém a posição original)."""
        total = 0
        for item in self.falhos():
            try:
                item.origem_andamento = ""
                self._gravar(item.caminho, item)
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

    # -- migração das filas antigas do Tidal --------------------------------
    def migrar_antigas(self) -> int:
        """Funde as filas antigas do Tidal na única. Devolve quantos entraram.

        Idempotente e sem perda: a pasta antiga fica como backup com a
        marca `migrada-para-fila-unica.json` (o que já foi importado não
        volta, nem se o item já tiver sido baixado/limpo da única); item
        novo gravado por versão antiga é importado na próxima leitura.
        Só roda sem consumidor ativo. Link repetido (já na única, em
        qualquer estado) entra uma vez só. `.andamento` órfão volta a
        pendente, na posição original; o perfil da pasta antiga vira o
        perfil gravado no item. O cache de nomes antigo entra com a chave
        prefixada (`tidal:...`), sem sobrescrever nome já compartilhado.
        """
        if self._migrando or self.sem_migracao or not self._antigas or self.esta_ativo():
            return 0
        self._migrando = True
        try:
            return self._migrar_antigas()
        except OSError as exc:
            logger.debug("fila: migração adiada (%s)", exc)
            return 0
        finally:
            self._migrando = False

    def _migrar_antigas(self) -> int:
        destino = os.path.abspath(self.dir)
        pendentes, andamento, falhos = self._listar_tudo_sem_migrar()
        chaves = {
            chave
            for item in [*pendentes, *andamento, *falhos]
            if (chave := chave_geral(item.link)) is not None
        }
        importados_total = 0
        for pasta, perfil_pasta in self._antigas:
            if os.path.abspath(pasta) == destino or not os.path.isdir(pasta):
                continue
            marca = self._ler_marca(pasta)
            ja_importados = {
                str(n) for n in (marca.get("arquivos") or marca.get("importados") or [])
            }
            novos: list[str] = []
            try:
                nomes = sorted(os.listdir(pasta))
            except OSError:
                continue
            for nome in nomes:
                sufixo = next(
                    (
                        s
                        for s in (SUFIXO_PENDENTE, SUFIXO_ANDAMENTO, SUFIXO_FALHOU)
                        if nome.endswith(s)
                    ),
                    None,
                )
                if sufixo is None or nome in ja_importados:
                    continue
                estado = {
                    SUFIXO_PENDENTE: "pendente",
                    SUFIXO_ANDAMENTO: "andamento",
                    SUFIXO_FALHOU: "falhou",
                }[sufixo]
                item = self._ler(nome, estado, pasta=pasta)
                novos.append(nome)
                if item is None:
                    continue  # arquivo ilegível/vazio: fica no backup, marcado
                chave = chave_geral(item.link)
                if chave is not None and chave in chaves:
                    continue  # repetido: já está na única, entra uma vez só
                if chave is not None:
                    chaves.add(chave)
                item.programa = item.programa or (chave[0] if chave else PROGRAMA_TIDAL)
                item.perfil = item.perfil or perfil_pasta
                sufixo_destino = SUFIXO_PENDENTE if estado == "andamento" else sufixo
                base = nome[: -len(sufixo)]
                self._garantir()
                caminho = os.path.join(self.dir, base + sufixo_destino)
                # Colisão de nome com outro item: anda o instante até caber.
                prefixo, _, resto = base.partition("-")
                while os.path.exists(caminho):
                    if len(prefixo) == 20 and prefixo.isdecimal():
                        prefixo = f"{int(prefixo) + 1:020d}"
                        base = f"{prefixo}-{resto}" if resto else prefixo
                    else:
                        base = base + "-migrado"
                    caminho = os.path.join(self.dir, base + sufixo_destino)
                item.nome = os.path.basename(caminho)
                item.caminho = caminho
                item.estado = "pendente" if estado == "andamento" else estado
                self._gravar(caminho, item)
                importados_total += 1
            if not marca.get("nomes"):
                self._migrar_nomes(pasta)
                marca["nomes"] = True
            if novos or not marca:
                marca["arquivos"] = sorted(ja_importados | set(novos))
                marca["destino"] = destino
                marca["quando"] = int(self._relogio())
                self._gravar_marca(pasta, marca)
        return importados_total

    def falhos_projetados(self) -> list[Item]:
        """Falhos das filas antigas como a migração os importaria, sem gravar.

        P/ a simulação numerar igual ao retry real (que migra antes):
        mesma deduplicação por link, mesma ordem/nome de destino.
        """
        destino = os.path.abspath(self.dir)
        pendentes, andamento, falhos = self._listar_tudo_sem_migrar()
        chaves = {
            chave
            for item in [*pendentes, *andamento, *falhos]
            if (chave := chave_geral(item.link)) is not None
        }
        nomes_usados = {i.nome for i in [*pendentes, *andamento, *falhos]}
        projetados: list[Item] = []
        for pasta, perfil_pasta in self._antigas:
            if os.path.abspath(pasta) == destino or not os.path.isdir(pasta):
                continue
            marca = self._ler_marca(pasta)
            ja_importados = {
                str(n) for n in (marca.get("arquivos") or marca.get("importados") or [])
            }
            try:
                nomes = sorted(os.listdir(pasta))
            except OSError:
                continue
            for nome in nomes:
                if not nome.endswith(SUFIXO_FALHOU) or nome in ja_importados:
                    continue
                item = self._ler(nome, "falhou", pasta=pasta)
                if item is None:
                    continue
                chave = chave_geral(item.link)
                if chave is not None and chave in chaves:
                    continue
                if chave is not None:
                    chaves.add(chave)
                item.programa = item.programa or (chave[0] if chave else PROGRAMA_TIDAL)
                item.perfil = item.perfil or perfil_pasta
                base = nome[: -len(SUFIXO_FALHOU)]
                nome_destino = base + SUFIXO_FALHOU
                prefixo, _, resto = base.partition("-")
                while nome_destino in nomes_usados:
                    if len(prefixo) == 20 and prefixo.isdecimal():
                        prefixo = f"{int(prefixo) + 1:020d}"
                        base = f"{prefixo}-{resto}" if resto else prefixo
                    else:
                        base = base + "-migrado"
                    nome_destino = base + SUFIXO_FALHOU
                nomes_usados.add(nome_destino)
                item.nome = nome_destino
                projetados.append(item)
        return projetados

    def _listar_tudo_sem_migrar(self) -> tuple[list[Item], list[Item], list[Item]]:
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

    @staticmethod
    def _ler_marca(pasta: str) -> dict[str, Any]:
        try:
            with open(os.path.join(pasta, ARQUIVO_MIGRADA), encoding="utf-8") as arquivo:
                dados = json.load(arquivo)
            return dados if isinstance(dados, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _gravar_marca(pasta: str, marca: dict[str, Any]) -> None:
        try:
            temporario = os.path.join(pasta, f".tmp-migrada-{uuid.uuid4().hex[:6]}")
            with open(temporario, "w", encoding="utf-8") as arquivo:
                json.dump(marca, arquivo, ensure_ascii=False, indent=2)
                arquivo.write("\n")
            os.replace(temporario, os.path.join(pasta, ARQUIVO_MIGRADA))
        except OSError:
            pass  # sem marca, a próxima leitura deduplica pelo link

    def _migrar_nomes(self, pasta: str) -> None:
        try:
            with open(os.path.join(pasta, ARQUIVO_NOMES), encoding="utf-8") as arquivo:
                dados = json.load(arquivo)
        except (OSError, ValueError):
            return
        if not isinstance(dados, dict):
            return
        atuais = self.nomes()
        novos = {}
        for chave, nome in dados.items():
            texto = str(chave)
            # Chave antiga sem programa é do Tidal; já prefixada, mantém.
            indice = texto if texto.startswith(("tidal:", "qobuz:")) else f"tidal:{texto}"
            if indice not in atuais and str(nome).strip():
                novos[indice] = str(nome)
        if novos:
            self.guardar_nomes(novos)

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
# Delegação ao programa dono do link
# ----------------------------------------------------------------------------
_INFO_PROGRAMA = {
    PROGRAMA_QOBUZ: {
        "nome": "qobuz-dl-ultra",
        "comandos": ("qdl", "qobuz-dl"),
        "modulo": "qobuz_dl",
        "env": "ULTRA_DL_QOBUZ_CMD",
        "pacote": "qobuz-dl-ultra",
    },
    PROGRAMA_TIDAL: {
        "nome": "tidal-dl-ultra",
        "comandos": ("tdl", "tidal-dl"),
        "modulo": "tidal_dl",
        "env": "ULTRA_DL_TIDAL_CMD",
        "pacote": "tidal-dl-ultra",
    },
}


def comando_do_programa(programa: str) -> list[str] | None:
    """Como chamar o programa dono, ou None se ele não está instalado.

    Mesma ordem do `udl`: variável `ULTRA_DL_<PROGRAMA>_CMD` -> comando
    curto/longo no PATH -> módulo Python instalado (`python -m ...`), que
    é o caminho do a-Shell quando o script de entrada não está no PATH.
    """
    info = _INFO_PROGRAMA[programa]
    manual = os.environ.get(str(info["env"]), "").strip()
    if manual:
        try:
            partes = shlex.split(manual)
        except ValueError:
            partes = manual.split()
        if partes:
            return partes
    comandos = info["comandos"]
    for comando in comandos if isinstance(comandos, tuple) else ():
        achado = shutil.which(str(comando))
        if achado:
            return [achado]
    if importlib.util.find_spec(str(info["modulo"])) is not None:
        return [sys.executable, "-m", str(info["modulo"])]
    return None


def instrucao_instalacao(programa: str) -> str:
    """O que fazer quando o programa dono não está instalado."""
    info = _INFO_PROGRAMA[programa]
    return (
        f"{info['nome']} não instalado; instale com: "
        f"pip install {info['pacote']} (depois: tidal-dl retry)"
    )


def _json_da_saida(saida: str) -> dict[str, Any] | None:
    """Última linha JSON da saída do delegado (o `--atalho-json` dele)."""
    for linha in reversed(saida.splitlines()):
        linha = linha.strip()
        if linha.startswith("{") and linha.endswith("}"):
            try:
                dados = json.loads(linha)
            except ValueError:
                continue
            if isinstance(dados, dict):
                return dados
    return None


_ENVS_PERFIL = ("TIDAL_DL_PROFILE", "QOBUZ_DL_PROFILE", "ULTRA_DL_PERFIL")


def sem_subprocesso() -> bool:
    """True onde abrir processo não é permitido (iOS/a-Shell pode encerrar
    o app inteiro, nem se tenta -- mesma regra dos hooks)."""
    return sys.platform in {"ios", "emscripten", "wasi"}


def _ambiente_delegado(
    perfil: str, posicao: str, atalho: bool, diretorio: str, modo: str = ""
) -> dict[str, str]:
    """Ambiente do delegado: sessão externa só no modo Atalho (no terminal
    ela ligaria o modo Atalho no filho e o código de saída deixaria de
    dizer a falha) e perfil do item sem herdar o do consumidor (item sem
    perfil é o padrão do dono, nunca a conta de quem consome)."""
    ambiente = dict(os.environ)
    for nome in _ENVS_PERFIL:
        ambiente.pop(nome, None)
    if atalho:
        ambiente[ENV_SESSAO] = "1"
        if posicao:
            ambiente[ENV_POSICAO] = posicao
        if modo:
            ambiente[ENV_MODO] = modo
        else:
            ambiente.pop(ENV_MODO, None)
    else:
        ambiente.pop(ENV_SESSAO, None)
        ambiente.pop(ENV_POSICAO, None)
        ambiente.pop(ENV_MODO, None)
    if diretorio:
        ambiente[ENV_FILA_DIR] = diretorio
    return ambiente


def _argv_delegado(
    link: str, perfil: str, atalho: bool, extra: Iterable[str]
) -> list[str]:
    argv = ["dl"]
    if atalho:
        argv += ["--atalho", "--atalho-json"]
    if perfil:
        argv += ["--perfil", perfil]
    argv += [str(opcao) for opcao in extra]
    argv.append(link)
    return argv


def _resultado_delegacao(
    programa: str, codigo: int, dados: dict[str, Any] | None
) -> dict[str, Any]:
    """Resultado da delegação, com parcial como estado próprio.

    O JSON interno é agregado mesmo com código 1: itens com X/Y prontas
    e falhas é parcial (volta p/ `.falhou`, `repetir` baixa só o que
    faltou), nunca descarte nem "saiu com código 1" no resumo. O código
    fica só no campo interno `codigo`."""
    detalhe = detalhe_do_json(dados)
    # JSON completo (13/13, sem falha) vence código 1: sucesso completo
    # não vira falha nem some com o motivo (caso real do Atalho).
    ok = bool(detalhe["completo"]) or (
        codigo == 0 and (dados is None or bool(dados.get("ok", True)))
    )
    prontas = int((dados or {}).get("prontas") or 0) or int(detalhe["prontas"])
    total = int((dados or {}).get("total") or 0) or int(detalhe["total"])
    falhas = int((dados or {}).get("falhas") or 0) or int(detalhe["falhas"])
    parcial = bool(not ok and prontas and (falhas or (total and total > prontas)))
    motivo = ""
    if not ok:
        nome_programa = _INFO_PROGRAMA[programa]["nome"]
        detalhe_txt = str((dados or {}).get("motivo") or "").strip() or str(detalhe["motivo"])
        if detalhe["faltaram"] or detalhe["login_expirado"]:
            motivo = motivo_do_detalhe(detalhe, programa)
        elif parcial and total:
            motivo = f"parcial: {prontas}/{total} prontas"
            if detalhe_txt:
                motivo += f" · {detalhe_txt}"
        elif falhas:
            motivo = f"{nome_programa}: {falhas} falha(s)"
            if detalhe_txt:
                motivo += f" · {detalhe_txt}"
        elif detalhe_txt:
            motivo = f"{nome_programa}: {detalhe_txt}"
        else:
            motivo = f"{nome_programa}: não concluiu"
    return {
        "ok": ok,
        "codigo": codigo,
        "dados": dados,
        "motivo": motivo,
        "parcial": parcial,
        "detalhe": detalhe,
    }


def delegar(
    link: str,
    programa: str,
    *,
    perfil: str = "",
    posicao: str = "",
    atalho: bool = False,
    diretorio: str = "",
    extra: Iterable[str] = (),
    modo: str = "",
    executar: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Chama o programa dono e devolve o resultado da delegação.

    No modo Atalho, o delegado roda em sessão externa
    (`ULTRA_DL_FILA_SESSAO=1`, `ULTRA_DL_FILA_POSICAO=i/N`, banner com
    prefixo `Fila i/N`, resumo do link suprimido) com `--atalho-json`, e
    o JSON é lido para o consumidor agregar no resumo final único. No
    terminal, herda o terminal sem sessão externa: o código de saída do
    filho diz a falha de verdade. `extra` propaga opções da rodada
    compatíveis com o dono (ex.: `--dry-run`, `--tag-only`).
    Devolve {"ok", "codigo", "dados", "motivo"}. Levanta
    `ProgramaAusente` (com a instrução de instalação) se o dono não
    estiver instalado; Ctrl+C propaga. No iOS/a-Shell não se abre
    subprocesso: quem chama usa `delegar_no_processo`.
    """
    comando = comando_do_programa(programa)
    if comando is None:
        raise ProgramaAusente(instrucao_instalacao(programa))
    argv = [*comando, *_argv_delegado(link, perfil, atalho, extra)]
    ambiente = _ambiente_delegado(perfil, posicao, atalho, diretorio, modo)
    rodar = executar or subprocess.run
    try:
        if atalho:
            resultado = rodar(
                argv, capture_output=True, text=True, env=ambiente, check=False
            )
        else:
            resultado = rodar(argv, env=ambiente, check=False)
    except OSError as exc:
        raise ProgramaAusente(
            f"não consegui executar {_INFO_PROGRAMA[programa]['nome']}: {exc}; "
            + instrucao_instalacao(programa)
        ) from exc
    codigo = int(getattr(resultado, "returncode", 1))
    dados = _json_da_saida(getattr(resultado, "stdout", "") or "") if atalho else None
    return _resultado_delegacao(programa, codigo, dados)


async def delegar_no_processo(
    link: str,
    programa: str,
    *,
    perfil: str = "",
    posicao: str = "",
    atalho: bool = False,
    diretorio: str = "",
    extra: Iterable[str] = (),
    modo: str = "",
) -> dict[str, Any]:
    """Delegação sem subprocesso (iOS/a-Shell): o dono roda neste processo.

    Importa o `cli` do programa dono e chama o `async_main` dele com os
    mesmos argumentos/ambiente da sessão externa, capturando a saída no
    modo Atalho para ler o JSON. Ambiente, `sys.argv` e (na delegação a
    si mesmo) o estado do modo Atalho/eventos do consumidor são
    restaurados no fim. Programa não instalado levanta `ProgramaAusente`
    com a instrução; Ctrl+C/cancelamento propaga.
    """
    import contextlib
    import inspect
    import io

    modulo = str(_INFO_PROGRAMA[programa]["modulo"])
    if importlib.util.find_spec(modulo) is None:
        raise ProgramaAusente(instrucao_instalacao(programa))
    argv = _argv_delegado(link, perfil, atalho, extra)
    ambiente = _ambiente_delegado(perfil, posicao, atalho, diretorio, modo)
    env_antigo = dict(os.environ)
    argv_antigo = list(sys.argv)
    foto: dict[str, Any] = {}
    if programa == PROGRAMA_TIDAL:
        # Delegação a si mesmo: o filho mexe nos globais do consumidor.
        try:
            from tidal_dl import ui as _ui
            from tidal_dl.auxiliares import atalho as _atalho_mod
            from tidal_dl.auxiliares import events as _events

            estado = _events._estado
            foto = {
                "ativo": _atalho_mod._ATIVO,
                "espelho": _ui.padrao.espelho,
                # Estado de eventos inteiro do consumidor: o filho reinicia
                # a sessão (fecha destino, zera contadores) e nada disso
                # pode vazar p/ a rodada. O arquivo do consumidor fica
                # estacionado (o `fechar` do filho não o fecha).
                "eventos": {
                    "arquivo": estado.arquivo,
                    "fecha_arquivo": estado.fecha_arquivo,
                    "destino": estado.destino,
                    "assinantes": list(estado.assinantes),
                    "anunciados": set(estado.anunciados),
                    "ultimo_fim": dict(estado.ultimo_fim),
                    "faixas": dict(estado.faixas),
                    "lancamentos": list(estado.lancamentos),
                    "inicio": estado.inicio,
                },
            }
            estado.arquivo = None
            estado.fecha_arquivo = False
        except Exception:
            foto = {}
    saida = io.StringIO()
    erros = io.StringIO()
    codigo = 1
    try:
        os.environ.clear()
        os.environ.update(ambiente)
        sys.argv = [f"{programa}-dl", *argv]
        cli_modulo = importlib.import_module(f"{modulo}.cli")
        async_main = getattr(cli_modulo, "async_main", None)
        # No Atalho, stdout E stderr do dono são canal interno: o JSON é
        # lido do stdout e o stderr (ANSI/traceback) não atravessa para o
        # resultado em texto puro.
        contexto = contextlib.ExitStack()
        if atalho:
            contexto.enter_context(contextlib.redirect_stdout(saida))
            contexto.enter_context(contextlib.redirect_stderr(erros))
        with contexto:
            if callable(async_main):
                parametros = inspect.signature(async_main).parameters
                resultado = (
                    await async_main(argv) if parametros else await async_main()
                )
            else:
                resultado = await asyncio.to_thread(cli_modulo.main)
        codigo = int(resultado) if isinstance(resultado, int) else 0
    except SystemExit as exc:
        codigo = int(exc.code) if isinstance(exc.code, int) else 1
    finally:
        os.environ.clear()
        os.environ.update(env_antigo)
        sys.argv = argv_antigo
        if foto:
            from tidal_dl import ui as _ui
            from tidal_dl.auxiliares import atalho as _atalho_mod
            from tidal_dl.auxiliares import events as _events

            _atalho_mod._ATIVO = foto["ativo"]
            _ui.padrao.espelho = foto["espelho"]
            estado = _events._estado
            arquivo_filho = estado.arquivo
            if arquivo_filho is not None and arquivo_filho is not foto["eventos"]["arquivo"]:
                try:
                    arquivo_filho.close()
                except Exception:
                    pass
            for campo, valor in foto["eventos"].items():
                setattr(estado, campo, valor)
    dados = _json_da_saida(saida.getvalue()) if atalho else None
    return _resultado_delegacao(programa, codigo, dados)


# ----------------------------------------------------------------------------
# Consumidor: roda dentro do `dl`
# ----------------------------------------------------------------------------
async def consumir(
    baixar: Callable[[list[str]], Awaitable[Any]],
    iniciais: Iterable[str] = (),
    fila: Fila | None = None,
    ao_link: Callable[[int, int, int], None] | None = None,
    problemas: Callable[[], int] | None = None,
    ao_falhar: Callable[..., None] | None = None,
    batimento: float = BATIMENTO_S,
    baixar_item: Callable[[str, Item | None, int, int], Awaitable[Any]] | None = None,
    simular: bool = False,
    detalhe_de: Callable[[Item | None], dict[str, Any]] | None = None,
    flags_falha: Iterable[str] = (),
) -> Resultado:
    """Baixa os links dados e depois esvazia a fila única, um link por vez.

    * `baixar_item(link, item, indice, total)` decide por item (baixar
      nativo ou delegar ao programa dono, com o perfil gravado); sem ele,
      `baixar([link])` faz o download de um link.
    * A rodada segue a ordem global de chegada (Tidal e Qobuz
      intercalados); link adicionado durante a rodada, por qualquer
      porta, entra na mesma rodada.
    * `ao_link(indice, total, esperando)` avisa antes de cada link
      (o andamento ao vivo do `listar` e o banner `Fila i/N` do iOS).
    * `problemas()` devolve um contador que SÓ SOBE quando algo deu errado
      (faixa que falhou, álbum incompleto); se subir durante um link, o link
      conta como "não baixou".
    * Um link que levanta erro (inclusive programa dono ausente) vai para
      `.falhou` com o motivo e a fila segue; `repetir` devolve.
    * Interrompido no meio (Ctrl+C, cancelamento), o link volta à fila.
    * `simular` (`--dry-run`): nada é confirmado nem removido -- o item
      volta à fila ao fim de cada link, tenha dado certo ou não.

    Levanta `FilaOcupada` se outro consumidor já está rodando (a marca
    `ativo` é compartilhada pelos três programas).
    """
    f = fila or Fila()
    f.migrar_antigas()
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
    simulados: set[str] = set()
    try:
        while True:
            item: Item | None = None
            if restantes:
                link = restantes.pop(0)
            else:
                item = f.reivindicar(simulados)
                if item is None:
                    break
                link = item.link
            resultado.links += 1
            esperando = len(restantes) + f.contar_pendentes()
            total = resultado.links + esperando
            if ao_link is not None:
                ao_link(resultado.links, total, esperando)
            antes = problemas() if problemas is not None else 0
            motivo = ""
            programa = item.dono if item is not None else (programa_do_link(link) or PROGRAMA_TIDAL)
            try:
                if baixar_item is not None:
                    await baixar_item(link, item, resultado.links, total)
                else:
                    await baixar([link])
            except (asyncio.CancelledError, KeyboardInterrupt, SystemExit):
                if item is not None:
                    f.devolver(item)  # não foi baixado: continua na fila
                raise
            except Exception as exc:
                motivo = str(exc) or f"{type(exc).__name__}: {exc}"
                logger.warning("Falha ao baixar %s: %s", link_curto(link), exc)
            detalhe = detalhe_de(item) if detalhe_de is not None else {}
            # Completo NÃO apaga problema/exceção: discografia com álbum
            # que falhou sem anunciar fecha a conta dos anunciados.
            if not motivo and problemas is not None and problemas() > antes:
                motivo = (
                    motivo_do_detalhe(detalhe, programa)
                    if detalhe.get("faltaram") or detalhe.get("motivo")
                    else "faixas com falha ou álbum incompleto"
                )
            resultado.itens.append(
                {
                    "link": link, "programa": programa, "ok": not motivo,
                    "motivo": motivo, "detalhe": detalhe,
                }
            )
            if motivo:
                resultado.falharam.append(link)
                if ao_falhar is not None:
                    try:
                        ao_falhar(link, programa, motivo)
                    except TypeError:
                        ao_falhar(link, programa)
            if simular:
                if item is not None:
                    f.devolver(item)  # simulação não confirma nem remove
                    simulados.add(item.nome)  # nome já de volta a `.link`
            elif motivo:
                if item is not None:
                    for flag in flags_falha:
                        if flag not in item.flags:
                            item.flags.append(flag)
                    f.falhar(item, motivo)
                else:
                    f.registrar_falho(link, motivo, flags=flags_falha)
            elif item is not None:
                f.concluir(item)
    finally:
        coracao.cancel()
        f.limpar_ativo()
    return resultado


def selecionar_falhos(
    fila: Fila, somente: int | None = None, *, simular: bool = False
) -> tuple[list[tuple[int, Item]], int]:
    """``[(posição entre os falhos, item)]`` e total de falhos.

    Simular é só leitura: órfão de retry morto conta como falho sem
    mover nada (com consumidor ativo, `.andamento` é download em
    curso e não entra). Fora da simulação, quem chama recupera o
    órfão antes (sob a marca `ativo`)."""
    if simular:
        fila.sem_migracao = True  # só leitura, nem via falhos()
        orfaos = (
            []
            if fila.esta_ativo()
            else [i for i in fila.em_andamento() if i.origem_andamento == MODO_RETRY]
        )
        falhos = sorted(
            [*fila.falhos(), *orfaos, *fila.falhos_projetados()], key=lambda i: i.nome
        )
    else:
        falhos = fila.falhos()
    total = len(falhos)
    if somente is None:
        return list(enumerate(falhos, start=1)), total
    if 1 <= somente <= total:
        return [(somente, falhos[somente - 1])], total
    return [], total


def falta_conhecida(item: Item) -> int:
    """Quantas faixas faltavam no parcial gravado (0 = desconhecido)."""
    faltaram = item.parcial.get("faltaram")
    if isinstance(faltaram, list) and faltaram:
        return len(faltaram)
    total, prontas = _inteiro_detalhe(item.parcial, "total"), _inteiro_detalhe(item.parcial, "prontas")
    return total - prontas if total > prontas else 0


async def consumir_falhos(
    baixar_item: Callable[[Item, int, int], Awaitable[Any]],
    fila: Fila | None = None,
    *,
    somente: int | None = None,
    ao_link: Callable[[Item, int, int], None] | None = None,
    problemas: Callable[[], int] | None = None,
    detalhe_de: Callable[[Item], dict[str, Any]] | None = None,
    batimento: float = BATIMENTO_S,
) -> Resultado:
    """Retry: baixa de novo só os `.falhou`, um por vez, ordem original.

    Pendentes intocados; uma passada por item. Completou (inclusive
    JSON completo mesmo com código/problemas), sai da fila; faltou,
    continua `.falhou` com falta/motivo real e tentativas+1; login/
    dono ausente fica falho com instrução e os demais seguem; Ctrl+C
    devolve o atual a falho sem somar tentativa. Levanta
    `FilaOcupada` com outro consumidor ativo (avisa sem mexer) e
    `ValueError` se `somente` não apontar p/ um falho existente."""
    f = fila or Fila()
    f.migrar_antigas()
    if f.esta_ativo():
        raise FilaOcupada(
            "Outro download da fila já está rodando "
            f"(se ele foi encerrado, aguarde {ATIVO_VALIDADE_S:.0f} s)."
        )
    selecionados, total = selecionar_falhos(f, somente)
    # Órfão de retry só aparece depois de recuperar; selecionar de novo
    # se a recuperação trouxe falho que a 1ª leitura não viu.
    if f.recuperar_andamento():
        selecionados, total = selecionar_falhos(f, somente)
    if somente is not None and total and not selecionados:
        raise ValueError(
            f"retry {somente} não existe: a fila tem {total} falha(s) "
            f"(use tidal-dl retry 1..{total} ou tidal-dl retry para todas)"
        )
    f.marcar_ativo()

    async def _bater() -> None:
        while True:
            await asyncio.sleep(batimento)
            f.marcar_ativo()

    coracao = asyncio.get_running_loop().create_task(_bater())
    resultado = Resultado()
    try:
        for posicao, original in selecionados:
            item = f.reivindicar_falho(original)
            if item is None:
                continue  # sumiu/foi pego por outra porta: segue
            resultado.links += 1
            if ao_link is not None:
                ao_link(item, posicao, total)
            antes = problemas() if problemas is not None else 0
            motivo = ""
            try:
                await baixar_item(item, posicao, total)
            except (asyncio.CancelledError, KeyboardInterrupt):
                f.devolver_falho(item)
                resultado.cancelado = True
                resultado.codigo = 130
                resultado.falhos.append(item)
                raise
            except Exception as exc:
                motivo = str(exc) or f"{type(exc).__name__}: {exc}"
                logger.warning("Retry falhou em %s: %s", link_curto(item.link), exc)
            detalhe = detalhe_de(item) if detalhe_de is not None else {}
            # Completo NÃO apaga problema/exceção (discografia parcial).
            if not motivo and problemas is not None and problemas() > antes:
                motivo = (
                    motivo_do_detalhe(detalhe, item.dono)
                    if detalhe.get("faltaram") or detalhe.get("motivo")
                    else "faixas com falha ou álbum incompleto"
                )
            registro = {
                "link": item.link, "programa": item.dono,
                "ok": not motivo, "motivo": motivo, "detalhe": detalhe,
            }
            resultado.itens.append(registro)
            if motivo:
                f.falhar(item, motivo)
                resultado.falharam.append(item.link)
                resultado.falhos.append(item)
                if not resultado.codigo:
                    resultado.codigo = 1
            else:
                item.parcial = {}
                f.concluir(item)
                resultado.concluidos.append(item)
    finally:
        coracao.cancel()
        f.limpar_ativo()
        f.limpar_andamento()
    return resultado


def _duracao_texto(segundos: float) -> str:
    total = int(segundos)
    if total < 1:
        return ""
    if total < 60:
        return f"{total} s"
    return f"{total // 60} min {total % 60:02d} s"


def resumo_retry_texto(
    resultado: Resultado,
    fila: Fila,
    detalhes: dict[int, dict[str, Any]] | None = None,
    duracoes: dict[int, float] | None = None,
) -> str:
    """Resumo final do retry, só texto puro (terminal e Atalho).

    ``✓ Retry · 13/13 faixas``, bloco por item com programa/tipo/
    nome e novas/já estavam; se faltar, faixa e motivo reais e a
    indicação de rodar `tidal-dl retry` de novo depois."""
    detalhes = detalhes or {}
    duracoes = duracoes or {}
    concluidos, falhos = resultado.concluidos, resultado.falhos

    def det(item: Item) -> dict[str, Any]:
        return detalhes.get(id(item), {})

    prontas = sum(int(det(i).get("prontas") or 0) for i in concluidos + falhos)
    total_faixas = sum(int(det(i).get("total") or 0) for i in concluidos + falhos)
    if resultado.cancelado:
        primeira = "⚠ Retry interrompido"
        if concluidos:
            primeira += f": {len(concluidos)} link(s) completos"
    elif not falhos and total_faixas and prontas >= total_faixas:
        primeira = f"✓ Retry · {total_faixas}/{total_faixas} faixas"
    elif not falhos:
        primeira = f"✓ Retry · {len(concluidos)} link(s) completos"
    elif concluidos or prontas:
        primeira = "⚠ Retry parcial"
        primeira += (
            f" · {prontas}/{total_faixas} faixas" if total_faixas
            else f": {len(concluidos)} de {resultado.links} link(s) completos"
        )
    else:
        primeira = f"⚠ Retry · 0 de {resultado.links} link(s) completos"
    linhas = [primeira, ""]
    for completo, itens in ((True, concluidos), (False, falhos)):
        for item in itens:
            detalhe = det(item)
            nome = str(detalhe.get("nome") or "") or fila.nome_do_item(item)
            rotulo = rotulo_com_nome(item.link, nome if nome and not nome.isdigit() else "")
            etiqueta, _, resto = rotulo.partition("] ")
            sinal = "✓" if completo else "⚠"
            cabeca = f"{etiqueta}] {sinal} {resto}" if resto else f"{sinal} {rotulo}"
            partes: list[str] = []
            novas, ja = int(detalhe.get("novas") or 0), int(detalhe.get("ja_estavam") or 0)
            if completo:
                if novas:
                    partes.append(f"{novas} nova" if novas == 1 else f"{novas} novas")
                if ja:
                    partes.append(f"{ja} já estava" if ja == 1 else f"{ja} já estavam")
                if not partes and detalhe.get("total"):
                    partes.append(f"{detalhe['total']}/{detalhe['total']} faixas")
            else:
                if detalhe.get("total") and detalhe.get("prontas"):
                    partes.append(f"{detalhe['prontas']}/{detalhe['total']} faixas")
                faltaram = detalhe.get("faltaram") or []
                if faltaram:
                    partes.append(
                        f"falta {len(faltaram)} faixa" if len(faltaram) == 1
                        else f"faltam {len(faltaram)} faixas"
                    )
                if novas:
                    partes.append(f"{novas} nova" if novas == 1 else f"{novas} novas")
                if ja:
                    partes.append(f"{ja} já estava" if ja == 1 else f"{ja} já estavam")
                if not faltaram and item.motivo:
                    partes.append(item.motivo)
            tempo = _duracao_texto(duracoes.get(id(item), 0.0))
            if tempo:
                partes.append(tempo)
            linhas.append(cabeca)
            if partes:
                linhas.append("  " + " · ".join(partes))
            for falta in (detalhe.get("faltaram") or [])[:10]:
                if not isinstance(falta, dict):
                    continue
                numero = str(falta.get("numero") or "").strip()
                titulo_faixa = str(falta.get("titulo") or falta.get("nome") or "").strip()
                rotulo_faixa = f"{numero.zfill(2)} {titulo_faixa}".strip() if numero else titulo_faixa
                motivo_faixa = str(falta.get("motivo") or "").strip()
                texto = "  falhou"
                if rotulo_faixa:
                    texto += f": {rotulo_faixa}"
                if motivo_faixa:
                    texto += f" — {motivo_faixa}"
                linhas.append(texto)
    if falhos and not resultado.cancelado:
        linhas += ["", "rode `tidal-dl retry` de novo depois para tentar o que faltou."]
    elif resultado.cancelado:
        linhas += ["", "O item interrompido continua falho: rode `tidal-dl retry` para tentar de novo."]
    return "\n".join(linhas)


# ----------------------------------------------------------------------------
# Linha de comando:  python3 -m tidal_dl.fila adicionar|listar|nome|repetir|retry|limpar|remover
# ----------------------------------------------------------------------------
def _texto_adicao(adicao: Adicao, nome: str = "") -> str:
    rotulo = rotulo_com_nome(adicao.link, nome)
    if adicao.resultado == "invalido":
        return (
            "Link não reconhecido: só álbum, faixa, playlist, artista, "
            f"vídeo ou gravadora do Tidal ou do Qobuz.\n{link_curto(adicao.link)}"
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
    (mesmo com FORCE_COLOR herdado), ou com NO_COLOR, nada de ANSI.
    """
    if os.environ.get("NO_COLOR") or not sys.stdout.isatty():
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


def _comando_adicionar(fila: Fila, links: list[str], perfil: str | None = None) -> int:
    _ultimo_erro.clear()
    adicoes = fila.adicionar_varios(links, perfil=perfil)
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
        posicao = ao_vivo.get("posicao") or ""
        total_pos = posicao.partition("/")[2]
        rotulo_modo = "Retry" if ao_vivo.get("modo") == MODO_RETRY else "Fila"
        prefixo = f"{rotulo_modo} {posicao} · " if posicao and total_pos not in ("", "1") else ""
        linhas.append(f"Agora: {prefixo}{ao_vivo['nome'] or ao_vivo['titulo']}")
        if ao_vivo["nome"] and ao_vivo["titulo"]:
            linhas.append(f"       {ao_vivo['titulo']}")
    fim_da_rede = time.monotonic() + LISTAR_ORCAMENTO_S
    numero = 0  # numeração global da tela: é a posição do `remover N`
    for titulo, itens in (
        ("Baixando", andamento),
        ("Esperando", pendentes),
        ("Falharam", falhos),
    ):
        if not itens:
            continue
        linhas.append("")
        linhas.append(_rotulo_accent(titulo))
        for item in itens:
            numero += 1
            extra = f" ({item.motivo})" if item.motivo else ""
            if item.perfil:
                extra += f" (perfil {item.perfil})"
            restante = fim_da_rede - time.monotonic()
            nome = fila.nome_do_link(
                item.link,
                rede=restante > 0,
                timeout=min(BUSCA_TIMEOUT_S, max(restante, 0.0)),
            )
            linhas.append(f"{numero}. {rotulo_com_nome(item.link, nome)}{extra}")
    fila.descarregar_nomes()
    print("\n".join(linhas) + _aviso_sem_nome())
    return 0


def _comando_nome(fila: Fila, links: list[str]) -> int:
    """Mostra `[ ÁLBUM ] Artista — Título` de cada link (para o Atalho avisar antes)."""
    _ultimo_erro.clear()
    linhas = []
    for link in links:
        if chave_geral(link) is None:
            linhas.append(f"Link não reconhecido: {link_curto(link)}")
        else:
            linhas.append(rotulo_com_nome(link, fila.nome_do_link(link)))
    fila.descarregar_nomes()
    print("\n".join(linhas) + _aviso_sem_nome())
    return 0


ACOES = ("adicionar", "listar", "nome", "repetir", "retry", "limpar", "remover")
LIMPAR_OPCOES = ("tudo", "falhos", "pendentes")


def _comando_repetir(fila: Fila) -> int:
    total = fila.repetir()
    print(f"{total} link(s) voltaram para a fila.")
    return 0


def _parse_retry(argumentos: list[str]) -> tuple[int | None, bool, bool, bool] | None:
    """``retry [N] [--atalho] [--atalho-json] [--simular]`` ou None (uso)."""
    somente: int | None = None
    atalho = atalho_json = simular = False
    for arg in argumentos:
        if arg == "--atalho":
            atalho = True
        elif arg == "--atalho-json":
            atalho = atalho_json = True
        elif arg == "--simular":
            simular = True
        elif arg.isdigit() and somente is None and int(arg) >= 1:
            somente = int(arg)
        else:
            return None
    return somente, atalho, atalho_json, simular


def _comando_retry_simular(fila: Fila, somente: int | None) -> int:
    """`retry --simular`: lista o que tentaria, sem baixar nem mexer.

    Só leitura (vale mesmo com outro consumidor ativo); sem falha, o
    mesmo texto do retry de verdade."""
    fila.sem_migracao = True  # só leitura: nem importar fila antiga
    selecionados, total = selecionar_falhos(fila, somente, simular=True)
    if not total:
        print(SEM_FALHA)
        return 0
    if somente is not None and not selecionados:
        print(
            f"retry {somente} não existe: a fila tem {total} falha(s) "
            f"(use tidal-dl retry 1..{total} ou tidal-dl retry para todas)",
            file=sys.stderr,
        )
        return 2
    ativo = perfil_ativo()
    for posicao, item in selecionados:
        titulo = titulo_retry(posicao, total, fila.nome_do_item(item))
        falta = falta_conhecida(item)
        detalhe_falta = f" · {titulo_falta(falta).removeprefix('Retry · ')}" if falta else ""
        if item.dono == PROGRAMA_TIDAL and item.perfil == ativo:
            destino = "baixaria aqui (Tidal)"
        elif comando_do_programa(item.dono) is None:
            destino = f"{_INFO_PROGRAMA[item.dono]['nome']} não instalado (continuaria falho)"
        else:
            destino = f"delegaria ao {_INFO_PROGRAMA[item.dono]['nome']}"
        if item.perfil:
            destino += f" (perfil {item.perfil})"
        print(f"{titulo}{detalhe_falta} · {destino}")
    return 0


def _comando_retry(fila: Fila, argumentos: list[str]) -> int:
    """`python3 -m tidal_dl.fila retry`: mesma fila, pelo programa.

    A porta leve só lista na simulação; baixar (nativo/delegado, com
    login do perfil do item) é do `tidal-dl fila retry`, importado
    tardiamente p/ o `adicionar` continuar leve."""
    parse = _parse_retry(argumentos)
    if parse is None:
        return _uso("Uso: tidal-dl fila retry [N] [--atalho] [--simular]")
    somente, _atalho, _json, simular = parse
    if simular:
        return _comando_retry_simular(fila, somente)
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:  # já dentro do programa: quem chama roteia p/ o fluxo online
        return _uso("Uso: tidal-dl fila retry [N] [--atalho] [--simular]")
    anterior = os.environ.get(ENV_FILA_DIR)
    os.environ[ENV_FILA_DIR] = fila.dir
    try:
        from tidal_dl.cli import async_main

        return asyncio.run(async_main(["fila", "retry", *argumentos]))
    finally:
        if anterior is None:
            os.environ.pop(ENV_FILA_DIR, None)
        else:
            os.environ[ENV_FILA_DIR] = anterior


def _comando_remover(fila: Fila, alvo: str) -> int:
    """`remover N` (posição do listar) ou `remover LINK`."""
    item = None
    if alvo.isdigit():
        item = fila.remover_por_posicao(int(alvo))
    elif chave_geral(alvo) is not None:
        item = fila.remover_por_link(alvo)
    else:
        return _uso("Uso: tidal-dl fila remover N|LINK (N é a posição do listar)")
    if item is None:
        if alvo.isdigit() and fila.esta_ativo():
            print(
                "Nada removido: há um download da fila rodando e a posição "
                "muda com a rodada; remova pelo link."
            )
        else:
            print("Nada removido: esse item não está esperando nem falhou na fila.")
        return 1
    nome = fila.nome_do_link(item.link, rede=False)
    fila.descarregar_nomes()
    print(f"Removido da fila:\n{rotulo_com_nome(item.link, nome)}")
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


def executar(
    acao: str,
    argumentos: Iterable[str] = (),
    fila: Fila | None = None,
    perfil: str | None = None,
) -> int:
    """Roda uma ação da fila única e devolve o código de saída.

    É o que `tidal-dl fila AÇÃO ...` usa (sem login nem rede, exceto a consulta
    do nome do link). `python3 -m tidal_dl.fila` faz o mesmo pelo argparse
    daqui. Uso errado devolve 2 e escreve no stderr. Antes de mexer, a
    leitura importa o que uma versão antiga ainda gravar na fila velha.
    """
    itens = [str(a) for a in argumentos]
    f = fila or Fila()
    if not (acao == "retry" and "--simular" in itens):
        f.migrar_antigas()
    if acao == "adicionar":
        if not itens:
            return _uso("Uso: tidal-dl fila adicionar LINK [LINK ...]")
        return _comando_adicionar(f, itens, perfil=perfil)
    if acao == "nome":
        if not itens:
            return _uso("Uso: tidal-dl fila nome LINK [LINK ...]")
        return _comando_nome(f, itens)
    if acao == "remover":
        if len(itens) != 1:
            return _uso("Uso: tidal-dl fila remover N|LINK (N é a posição do listar)")
        return _comando_remover(f, itens[0])
    if acao == "limpar":
        o_que = itens[0] if itens else "tudo"
        if len(itens) > 1 or o_que not in LIMPAR_OPCOES:
            return _uso(f"Uso: tidal-dl fila limpar [{' | '.join(LIMPAR_OPCOES)}]")
        return _comando_limpar(f, o_que)
    if acao == "retry":
        return _comando_retry(f, itens)
    if acao in ("listar", "repetir"):
        if itens:
            return _uso(f"Uso: tidal-dl fila {acao} (sem argumentos)")
        return _comando_listar(f) if acao == "listar" else _comando_repetir(f)
    return _uso(f"Ação desconhecida: {acao}. Use: {', '.join(ACOES)}.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m tidal_dl.fila",
        description=(
            "Fila única compartilhada de links (udl, Qobuz e Tidal), do modo "
            "Atalho do iOS. Aceita link dos dois serviços. Para baixar a fila: "
            "tidal-dl dl --atalho @fila (no Atalho) ou tidal-dl fila baixar "
            "(direto no a-Shell)"
        ),
    )
    parser.add_argument("--dir", metavar="PASTA", default=None, help="pasta da fila (avançado)")
    parser.add_argument(
        "--perfil",
        metavar="NOME",
        default=None,
        help="perfil gravado no item ao adicionar (a delegação usa esse perfil)",
    )
    sub = parser.add_subparsers(dest="acao", required=True)
    add = sub.add_parser("adicionar", help="coloca um ou mais links na fila")
    add.add_argument("LINK", nargs="+")
    sub.add_parser("listar", help="mostra o que está na fila e o andamento")
    nm = sub.add_parser("nome", help="mostra o tipo, o artista e o título de um link")
    nm.add_argument("LINK", nargs="+")
    sub.add_parser("repetir", help="devolve à fila os links que falharam")
    ret = sub.add_parser("retry", help="baixa de novo só o que faltou/falhou na fila")
    ret.add_argument("N", nargs="?", help="só o N-ésimo falho da lista")
    ret.add_argument("--atalho", action="store_true", help="modo Atalho do iOS (texto puro)")
    ret.add_argument("--atalho-json", action="store_true", help="resumo com linha JSON interna")
    ret.add_argument("--simular", action="store_true", help="lista o que tentaria, sem baixar")
    lim = sub.add_parser("limpar", help="apaga links da fila")
    lim.add_argument(
        "o_que",
        nargs="?",
        choices=LIMPAR_OPCOES,
        default="tudo",
        help="o que apagar (padrão: pendentes e falhos)",
    )
    rem = sub.add_parser("remover", help="remove um item (posição do listar ou link)")
    rem.add_argument("alvo", metavar="N|LINK")
    args = parser.parse_args(argv)
    fila = Fila(args.dir)
    if args.acao == "adicionar":
        return executar("adicionar", args.LINK, fila, perfil=args.perfil)
    if args.acao == "nome":
        return executar("nome", args.LINK, fila)
    if args.acao == "limpar":
        return executar("limpar", [args.o_que], fila)
    if args.acao == "remover":
        return executar("remover", [args.alvo], fila)
    if args.acao == "retry":
        extras = [args.N] if args.N else []
        if args.atalho:
            extras.append("--atalho")
        if args.atalho_json:
            extras.append("--atalho-json")
        if args.simular:
            extras.append("--simular")
        return executar("retry", extras, fila)
    return executar(args.acao, (), fila)


if __name__ == "__main__":
    sys.exit(main())
