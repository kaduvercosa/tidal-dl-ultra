"""Capa Apple HQ no Tidal (implementação em ``ultra_core.apple.capa``).

Lote 5 da paridade com o qobuz-dl-ultra: mesma busca, mesma prova de
identidade por UPC/ISRC (duração, posição, nº de faixas, imagem quando
há Pillow) e mesmos links Apple Music. Este módulo reexporta o núcleo,
injeta o vocabulário do Tidal e adapta o cliente HTTP do programa
(``net.HttpClient``: proxy/rate-limit/retry de sempre) à interface que a
busca espera (``get``/``head`` estilo httpx).
"""

from __future__ import annotations

import re as _re
import sys as _sys
import types as _types
from typing import Any

from ultra_core.apple import capa as _nucleo
from ultra_core.apple.capa import (
    _APPLE_FALLBACK_COUNTRIES as _APPLE_FALLBACK_COUNTRIES,
)
from ultra_core.apple.capa import (
    _APPLE_SINGLE as _APPLE_SINGLE,
)
from ultra_core.apple.capa import (
    _EDICOES_ALBUM as _EDICOES_ALBUM,
)
from ultra_core.apple.capa import (
    _MARCADORES_VERSAO as _MARCADORES_VERSAO,
)
from ultra_core.apple.capa import (
    _NUMERO_DE_SERIE as _NUMERO_DE_SERIE,
)
from ultra_core.apple.capa import (
    _NUMEROS_POR_EXTENSO as _NUMEROS_POR_EXTENSO,
)
from ultra_core.apple.capa import (
    _PALAVRAS_NEUTRAS_ALBUM as _PALAVRAS_NEUTRAS_ALBUM,
)
from ultra_core.apple.capa import (
    _PAREN_MARCADOR_VERSAO as _PAREN_MARCADOR_VERSAO,
)
from ultra_core.apple.capa import (
    _ROMANOS as _ROMANOS,
)
from ultra_core.apple.capa import (
    _SEPARADORES_ARTISTAS as _SEPARADORES_ARTISTAS,
)
from ultra_core.apple.capa import (
    _SUFIXO_EDICAO_INOFENSIVO as _SUFIXO_EDICAO_INOFENSIVO,
)
from ultra_core.apple.capa import (
    _TRANSLITERACAO as _TRANSLITERACAO,
)
from ultra_core.apple.capa import (
    Optional as Optional,
)
from ultra_core.apple.capa import (
    VocabularioApple as VocabularioApple,
)
from ultra_core.apple.capa import (
    _partes_artista as _partes_artista,
)
from ultra_core.apple.capa import (
    album_titulo_completo as album_titulo_completo,
)
from ultra_core.apple.capa import (
    apple_links as apple_links,
)
from ultra_core.apple.capa import (
    apple_release_kind as apple_release_kind,
)

# Reexports explícitos (mypy enxerga; o globals() abaixo cobre o resto).
from ultra_core.apple.capa import (
    asyncio as asyncio,
)
from ultra_core.apple.capa import (
    contar_faixas_em_comum as contar_faixas_em_comum,
)
from ultra_core.apple.capa import (
    difflib as difflib,
)
from ultra_core.apple.capa import (
    edicao_album as edicao_album,
)
from ultra_core.apple.capa import (
    extrair_essencia as extrair_essencia,
)
from ultra_core.apple.capa import (
    extrair_titulo_comparavel as extrair_titulo_comparavel,
)
from ultra_core.apple.capa import (
    extrair_titulo_completo as extrair_titulo_completo,
)
from ultra_core.apple.capa import (
    faixas_equivalentes as faixas_equivalentes,
)
from ultra_core.apple.capa import (
    faixas_mesma_lista as faixas_mesma_lista,
)
from ultra_core.apple.capa import (
    make_async_client as make_async_client,
)
from ultra_core.apple.capa import (
    marcadores_versao as marcadores_versao,
)
from ultra_core.apple.capa import (
    numeros_do_titulo as numeros_do_titulo,
)
from ultra_core.apple.capa import (
    re as re,
)
from ultra_core.apple.capa import (
    score_artista as score_artista,
)
from ultra_core.apple.capa import (
    termo_de_busca as termo_de_busca,
)
from ultra_core.apple.capa import (
    titulo_album_comparavel as titulo_album_comparavel,
)
from ultra_core.apple.capa import (
    unicodedata as unicodedata,
)
from ultra_core.apple.capa import (
    urllib as urllib,
)
from ultra_core.apple.capa import (
    vocabulario_de as vocabulario_de,
)

from tidal_dl.apple.vocabulario import VOCABULARIO_TIDAL

globals().update({nome: valor for nome, valor in vars(_nucleo).items() if not nome.startswith("__")})

_SUFIXO_ALBUM_DE_VIDEO = _re.compile(
    r"\s*(?:\(\s*video\s+album\s*\)|\[\s*video\s+album\s*\])\s*$",
    _re.IGNORECASE,
)


def preparar_album_apple(
    titulo: Any, faixas: Any, total_catalogo: Any
) -> tuple[str, list[str] | None, int | None]:
    """Prepara nome e lista só de faixas para busca/prova na Apple Music.

    Alguns álbuns do Tidal acrescentam "(Video Album)" ao título. Isso é
    uma descrição de formato, não parte do nome da edição musical. Os itens
    também podem trazer vídeos; apenas objetos Track entram na comparação e
    na contagem usada para validar o álbum Apple.
    """
    from tidal_dl.api.models import Track

    nome = _SUFIXO_ALBUM_DE_VIDEO.sub("", str(titulo or "")).strip()
    faixas_audio = [item for item in (faixas or []) if isinstance(item, Track)]
    titulos = [item.full_title for item in faixas_audio]
    if faixas is not None:
        total = len(titulos) or None
    else:
        total = int(total_catalogo or 0) or None
    return nome, titulos or None, total


class _Resposta:
    """Resposta no formato que a busca/MusicBrainz esperam (estilo httpx)."""

    def __init__(self, resp: Any):
        self.status_code = int(getattr(resp, "status", 0) or 0)
        self.headers = dict(getattr(resp, "headers", {}) or {})
        self.content = bytes(getattr(resp, "content", b"") or b"")
        self._resp = resp

    def json(self) -> Any:
        return self._resp.json()

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    async def aclose(self) -> None:
        return None


class ClienteHttpTidal:
    """Adapta ``net.HttpClient`` (request/stream) p/ get/head estilo httpx.

    Assim a busca na Apple e o MusicBrainz passam pelo mesmo proxy, rate
    limit e retry das requisições ao Tidal -- e pelos fakes dos testes.
    """

    def __init__(self, http: Any, generos_por_capa: dict[str, str] | None = None):
        self._http = http
        self._generos_por_capa = generos_por_capa

    @staticmethod
    def chave_capa(url: Any) -> str:
        """Normaliza tamanhos da mesma arte para encontrar o gênero do resultado."""
        texto = str(url or "").strip().split("?", 1)[0]
        return _re.sub(r"/\d+x\d+bb\.(?:jpg|png)$", "", texto, flags=_re.IGNORECASE)

    def _guardar_generos(self, resposta: _Resposta) -> None:
        if self._generos_por_capa is None:
            return
        try:
            dados = resposta.json()
            resultados = dados.get("results", []) if isinstance(dados, dict) else []
            for item in resultados:
                if not isinstance(item, dict):
                    continue
                genero = str(item.get("primaryGenreName") or "").strip()
                if genero.casefold() in {"none", "null", "undefined", "n/a"}:
                    continue
                arte = item.get("artworkUrl100") or item.get("artworkUrl60")
                chave = self.chave_capa(arte)
                if chave and genero:
                    self._generos_por_capa.setdefault(chave, genero)
        except Exception:
            # Capturar gênero é um bônus: nunca interrompe a busca da capa.
            return

    def genero_da_capa(self, url: Any) -> str:
        """Gênero do resultado Apple cuja arte foi escolhida pela validação."""
        if self._generos_por_capa is None:
            return ""
        return self._generos_por_capa.get(self.chave_capa(url), "")

    async def get(
        self, url: str, params: Any = None, headers: Any = None, timeout: Any = None, **_kw: Any
    ) -> _Resposta:
        resp = await self._http.request("GET", url, params=params, headers=headers, timeout=timeout)
        resposta = _Resposta(resp)
        self._guardar_generos(resposta)
        return resposta

    async def head(self, url: str, headers: Any = None, timeout: Any = None, **_kw: Any) -> _Resposta:
        resp = await self._http.request("HEAD", url, headers=headers, timeout=timeout)
        return _Resposta(resp)

    async def aclose(self) -> None:
        # O cliente é do programa (api.http): quem fecha é o dono dele.
        return None


async def get_apple_hq_cover(*args: Any, **kwargs: Any) -> Any:
    """Busca da capa Apple com o vocabulário do Tidal (ver núcleo)."""
    kwargs.setdefault("vocabulario", VOCABULARIO_TIDAL)
    return await _nucleo.get_apple_hq_cover(*args, **kwargs)


# Wrappers deste shim: atribuição neles NÃO propaga p/ o núcleo
# (senão o núcleo passaria a chamar o wrapper: recursão).
_WRAPPERS = {"get_apple_hq_cover"}


class _ModuloShim(_types.ModuleType):
    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in _WRAPPERS and hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim
