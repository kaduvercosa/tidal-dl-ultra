"""Capa Apple HQ no Tidal (implementação em ``ultra_core.apple.capa``).

Lote 5 da paridade com o qobuz-dl-ultra: mesma busca, mesma prova de
identidade por UPC/ISRC (duração, posição, nº de faixas, imagem quando
há Pillow) e mesmos links Apple Music. Este módulo reexporta o núcleo,
injeta o vocabulário do Tidal e adapta o cliente HTTP do programa
(``net.HttpClient``: proxy/rate-limit/retry de sempre) à interface que a
busca espera (``get``/``head`` estilo httpx).
"""

from __future__ import annotations

import asyncio as _asyncio
import re as _re
import sys as _sys
import types as _types
import urllib as urllib  # reexportado; saiu do núcleo na 0.9.2
import urllib.parse  # noqa: F401
from typing import Any, Protocol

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
    vocabulario_de as vocabulario_de,
)

from tidal_dl.apple.vocabulario import VOCABULARIO_TIDAL

globals().update({nome: valor for nome, valor in vars(_nucleo).items() if not nome.startswith("__")})

# Prazo da busca de capa Apple, igual nos três programas (constante do
# núcleo; 15 s cortava busca lenta que entregaria). Núcleo publicado
# antigo (0.10.6) ainda não tem a constante nem aplica o teto na busca:
# vale o mesmo número aqui e o wrapper abaixo impõe o prazo.
try:
    from ultra_core.pipeline import PRAZO_BUSCA_CAPA_APPLE_S
except ImportError:  # ultra-core 0.10.6 publicado
    PRAZO_BUSCA_CAPA_APPLE_S = 30.0

_SUFIXO_ALBUM_DE_VIDEO = _re.compile(
    r"\s*(?:\(\s*video\s+album\s*\)|\[\s*video\s+album\s*\])\s*$",
    _re.IGNORECASE,
)


def preparar_album_apple(
    titulo: Any, faixas: Any, total_catalogo: Any
) -> tuple[str, list[str] | None, int | None, int | None]:
    """Prepara nome, lista de áudio e totais p/ busca/prova na Apple Music.

    Devolve (nome, títulos de áudio, total com vídeos, nº de vídeos).
    Alguns álbuns do Tidal acrescentam "(Video Album)" ao título. Isso é
    uma descrição de formato, não parte do nome da edição musical. Os
    itens também podem trazer vídeos: só objetos Track entram na lista
    comparada, e os vídeos vão contados à parte -- a Apple conta os
    clipes no `trackCount` em alguns álbuns e só o áudio em outros, e
    o núcleo aceita as duas leituras com o total + vídeos separados.
    Sem a lista de itens, o total do catálogo (`numberOfTracks`) já é
    só áudio e vídeos ficam desconhecidos (None).
    """
    from tidal_dl.api.models import Track, Video

    nome = _SUFIXO_ALBUM_DE_VIDEO.sub("", str(titulo or "")).strip()
    faixas_audio = [item for item in (faixas or []) if isinstance(item, Track)]
    videos = [item for item in (faixas or []) if isinstance(item, Video)]
    titulos = [item.full_title for item in faixas_audio]
    if faixas is not None:
        total = (len(titulos) + len(videos)) or None
        total_videos = len(videos) or None
        if not titulos:
            # Só vídeos em mãos: sem lista de áudio não há prova de
            # contagem para cobrar da Apple.
            total, total_videos = None, None
    else:
        total = int(total_catalogo or 0) or None
        total_videos = None
    return nome, titulos or None, total, total_videos


_MAX_HEAD_WORKERS = 4


class _ComJson(Protocol):
    """Resposta (ou corpo em streaming) da qual só o JSON importa."""

    def json(self) -> Any: ...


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

    def _guardar_generos(self, resposta: _ComJson) -> None:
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

    def _guardar_generos_de_stream(self, corpo: bytes) -> None:
        """Gênero do JSON da Apple também quando ele vem em streaming."""
        if not corpo:
            return

        class _Resp:
            def json(_self: Any) -> Any:
                import json as _json

                return _json.loads(corpo)

        self._guardar_generos(_Resp())

    def stream(self, *args: Any, headers: Any = None, timeout: Any = None, **kw: Any) -> Any:
        """Stream do cliente do programa, nos dois formatos de chamada.

        O uso interno chama ``stream(url)`` e lê ``status``/``iter_chunks``;
        o ultra-core 0.9.2 chama estilo httpx, ``stream("GET", url,
        params=..., headers=..., timeout=...)``, e lê
        ``status_code``/``aiter_bytes``. Os dois caem no mesmo stream cru.
        """
        if self._http is None or not hasattr(self._http, "stream"):
            raise RuntimeError("cliente HTTP sem stream")
        if len(args) == 2:  # estilo httpx: (método, url)
            _metodo, url = args
            params = kw.get("params")
            if params:
                separador = "&" if "?" in url else "?"
                url = url + separador + urllib.parse.urlencode(params)
            abrir = getattr(self._http, "stream_com_politica", self._http.stream)
            return _StreamEstiloHttpx(
                abrir(url, headers=headers, timeout=timeout),
                ao_fechar=self._guardar_generos_de_stream,
            )
        (url,) = args
        return self._http.stream(url, headers=headers, timeout=timeout)


class _StreamEstiloHttpx:
    """Adapta o stream cru (``status``/``iter_chunks``) p/ estilo httpx."""

    def __init__(self, contexto: Any, ao_fechar: Any = None):
        self._contexto = contexto
        self._resp: Any = None
        self._ao_fechar = ao_fechar
        self._corpo = bytearray()

    async def __aenter__(self) -> "_StreamEstiloHttpx":
        self._resp = await self._contexto.__aenter__()
        return self

    async def __aexit__(self, *exc: Any) -> Any:
        resultado = await self._contexto.__aexit__(*exc)
        if self._ao_fechar is not None:
            self._ao_fechar(bytes(self._corpo) or self.content)
        return resultado

    @property
    def status_code(self) -> int:
        return int(getattr(self._resp, "status", 0) or 0)

    @property
    def headers(self) -> dict:
        return dict(getattr(self._resp, "headers", {}) or {})

    @property
    def content(self) -> bytes:
        return bytes(getattr(self._resp, "content", b"") or b"")

    async def aiter_bytes(self, tamanho: int = 65536) -> Any:
        async for pedaco in self._resp.iter_chunks(tamanho):
            self._corpo += pedaco
            yield pedaco


def _content_length(headers: Any) -> int | None:
    for chave, valor in dict(headers or {}).items():
        if str(chave).lower() == "content-length":
            try:
                tamanho = int(str(valor).strip())
            except ValueError:
                return None
            return tamanho if tamanho >= 0 else None
    return None


def _tipo_status_capa(status: int) -> str:
    """Tipo da falha HTTP da capa: ausência não penaliza a fonte."""
    if status == 429:
        return "limite"
    if status >= 500 or status == 408:
        return "rede"
    return ""


async def _baixar_get_com_teto_detalhado(http: Any, url: str, teto: int) -> tuple:
    """GET único: (bytes|None, tipo_falha, motivo)."""
    try:
        resp = await http.get(url, timeout=30)
    except Exception as exc:
        return None, "rede", f"transferência da capa Apple falhou ({type(exc).__name__})"
    dados = getattr(resp, "content", b"") or b""
    status = int(getattr(resp, "status_code", 0) or 0)
    if status == 200 and 0 < len(dados) <= teto:
        return dados, "", ""
    tipo = _tipo_status_capa(status)
    return None, tipo, f"CDN da Apple respondeu HTTP {status}" if tipo else ""


async def _baixar_get_com_teto(http: Any, url: str, teto: int) -> bytes | None:
    """GET único conferindo o teto no corpo (fallback sem stream)."""
    dados, _tipo, _motivo = await _baixar_get_com_teto_detalhado(http, url, teto)
    return dados


async def _baixar_com_teto_detalhado(http: Any, url: str, teto: int) -> tuple:
    """Streaming com teto: (bytes|None, tipo_falha, motivo).

    Ausência/tamanho incompatível devolve tipo vazio (não penaliza);
    429/5xx/rede devolve tipo temporário p/ o diário aprender.
    """
    try:
        async with http.stream(url, timeout=30) as resp:
            status = int(getattr(resp, "status", 0) or 0)
            if status != 200:
                # Stream indisponível p/ esta URL mas o HEAD confirmou
                # que existe: um GET resolve (cliente/fake sem stream
                # de CDN). 404 de verdade também cai aqui uma vez só.
                dados, tipo, motivo = await _baixar_get_com_teto_detalhado(http, url, teto)
                if dados or tipo:
                    return dados, tipo, motivo
                tipo = _tipo_status_capa(status)
                return None, tipo, f"CDN da Apple respondeu HTTP {status}" if tipo else ""
            anunciado = _content_length(getattr(resp, "headers", {}))
            if anunciado is not None and not (0 < anunciado <= teto):
                return None, "", ""  # nem lê o corpo: já se sabe que não cabe
            pedacos: list[bytes] = []
            total = 0
            async for chunk in resp.iter_chunks(128 * 1024):
                total += len(chunk)
                if total > teto:
                    return None, "", ""
                pedacos.append(chunk)
    except RuntimeError:
        # Cliente sem stream (fakes/embeds antigos).
        return await _baixar_get_com_teto_detalhado(http, url, teto)
    except Exception as exc:
        return None, "rede", f"transferência da capa Apple falhou ({type(exc).__name__})"
    dados = pedacos[0] if len(pedacos) == 1 else b"".join(pedacos)
    return (dados or None), "", ""


async def _baixar_com_teto(http: Any, url: str, teto: int) -> bytes | None:
    dados, _tipo, _motivo = await _baixar_com_teto_detalhado(http, url, teto)
    return dados


async def baixar_capa_apple_cascata_detalhada(http: Any, url: str, tamanhos: Any, teto: int) -> tuple:
    """Maior capa Apple que couber no teto, sem descartar corpos em série.

    Antes cada tamanho era baixado inteiro (``resp.content``) do maior
    para o menor e descartado se passasse de 16 MiB: no pior caso, três
    corpos gigantes em série para ficar com o quarto. Agora os
    ``HEAD`` dos candidatos rodam em paralelo e só o maior tamanho que
    cabe é baixado, em streaming com aborto no teto. Sem
    ``Content-Length`` confiável, cai para streaming em ordem (ainda
    abortando no teto, nunca o corpo inteiro acima dele).
    """
    candidatos: list[str] = []
    for tamanho in tamanhos:
        candidata = _re.sub(r"/\d+x\d+bb\.(jpg|png)$", f"/{tamanho}.\\1", url)
        if candidata not in candidatos:
            candidatos.append(candidata)
    if not candidatos:
        return None, "", ""

    limite_head = _asyncio.Semaphore(_MAX_HEAD_WORKERS)

    async def sondar(candidata: str) -> tuple[int, int | None]:
        async with limite_head:
            try:
                resp = await http.head(candidata, timeout=30)
            except Exception:
                return -1, None
            return int(getattr(resp, "status_code", 0) or 0), _content_length(getattr(resp, "headers", {}))

    sondagens: list[tuple[int, int | None]] = []
    for inicio in range(0, len(candidatos), _MAX_HEAD_WORKERS):
        sondagens.extend(
            await _asyncio.gather(*(sondar(c) for c in candidatos[inicio : inicio + _MAX_HEAD_WORKERS]))
        )
    conhecidos = [
        (candidata, status, tamanho)
        for candidata, (status, tamanho) in zip(candidatos, sondagens, strict=False)
    ]
    # Ordem de resolução preservada; o HEAD só elimina o que já se
    # sabe que não serve (grande demais, vazio, inexistente). Tamanho
    # sem Content-Length continua candidato na posição dele, e falha
    # de um tamanho não pula os seguintes que cabem.
    falha_tipo = ""
    falha_motivo = ""
    for candidata, status, tamanho in conhecidos:
        if status == 200 and tamanho is not None and not (0 < tamanho <= teto):
            continue
        if status in (401, 403, 404, 451):
            continue
        # HEAD que lançou (status -1) não prova ausência: candidata
        # segue na ordem e o GET em streaming decide (devin #191).
        dados, tipo, motivo = await _baixar_com_teto_detalhado(http, candidata, teto)
        if dados:
            return dados, "", ""
        if tipo and not falha_tipo:
            falha_tipo, falha_motivo = tipo, motivo
    return None, falha_tipo, falha_motivo


async def baixar_capa_apple_cascata(http: Any, url: str, tamanhos: Any, teto: int) -> bytes | None:
    dados, _tipo, _motivo = await baixar_capa_apple_cascata_detalhada(http, url, tamanhos, teto)
    return dados


async def registrar_diario_capa(
    diario: Any,
    kwargs: dict,
    *,
    sucesso: bool,
    motivo: str = "",
    tipo: str = "prazo",
    transferencia: bool = False,
) -> None:
    """Aprendizado da busca no diário, fora do laço (grava arquivo)."""
    from tidal_dl.auxiliares import executores
    from tidal_dl.nucleo.diario import chave_segura

    chave = chave_segura(
        kwargs.get("upc"),
        kwargs.get("isrc"),
        kwargs.get("artist"),
        kwargs.get("album"),
        kwargs.get("track_title"),
    )
    if not chave:
        return
    # Transferência tem contagem própria: sucesso da busca (URL) não
    # apaga falhas repetidas da CDN, e vice-versa (devin #191).
    sufixo = "_transferencia" if transferencia else ""
    chaves = (
        (f"capa_apple{sufixo}", chave),
        (f"capa_apple_fonte{sufixo}", chave_segura("apple")),
    )

    def anotar() -> None:
        for operacao, chave_op in chaves:
            if sucesso:
                diario.registrar_sucesso(operacao, "apple", chave_op)
            else:
                diario.registrar_falha(
                    operacao,
                    "apple",
                    chave_op,
                    tipo=tipo,
                    motivo=motivo,
                    prazo_s=PRAZO_BUSCA_CAPA_APPLE_S,
                    fallback=str(kwargs.get("fallback_capa") or ""),
                )

    await executores.rodar("pos", anotar)


async def prazo_transferencia_capa(diario: Any, identidade: dict, restante: float) -> float:
    """Prazo da transferência conforme o diário (devin #191).

    Falha repetida da CDN reduz a espera e, no backoff, pula a
    transferência (0) sem tocar na busca/gênero. Quem chama mantém o
    teto total e o fallback do fluxo.
    """
    if restante <= 0 or getattr(diario, "desligado", False):
        return max(0.0, restante)
    import time as _time

    inicio_consulta = _time.monotonic()
    from tidal_dl.auxiliares import executores
    from tidal_dl.nucleo.diario import chave_segura

    chave = chave_segura(
        identidade.get("upc"),
        identidade.get("isrc"),
        identidade.get("artist"),
        identidade.get("album"),
        identidade.get("track_title"),
    )
    if not chave:
        return restante

    def consultar() -> float:
        prazo = restante
        for operacao, chave_op, limiar in (
            ("capa_apple_transferencia", chave, 2),
            ("capa_apple_fonte_transferencia", chave_segura("apple"), 3),
        ):
            decisao = diario.decisao(operacao, "apple", chave_op, min_vezes_pular=limiar)
            if decisao.pular:
                return 0.0
            if decisao.acao == "reduzir_prazo" and decisao.prazo_sugerido_s:
                prazo = min(prazo, float(decisao.prazo_sugerido_s))
        return prazo

    prazo = await executores.rodar("pos", consultar)
    if prazo <= 0:
        return 0.0
    # A consulta consome do mesmo teto total (devin #191): saldo
    # recalculado, nunca prazo velho liberando transferência nova.
    saldo = restante - (_time.monotonic() - inicio_consulta)
    return max(0.0, min(prazo, saldo))


async def get_apple_hq_cover(*args: Any, **kwargs: Any) -> Any:
    """Busca da capa Apple com o vocabulário do Tidal (ver núcleo).

    Prazo único de ``PRAZO_BUSCA_CAPA_APPLE_S`` (30 s, igual nos três
    programas) e diário de erros que aprende do programa entram aqui,
    para download, retroativo ``tags`` e gênero compartilharem o mesmo
    teto e o mesmo aprendizado. ``fallback_capa`` nomeia o que o
    programa usará se a Apple falhar (``"tidal"`` no download); com
    ``forcar=True`` (``--force-covers``) o diário não pula a busca.
    Núcleo publicado antigo (0.10.6), sem prazo/diário na busca: o teto
    é imposto aqui e o aprendizado fica no diário local do programa.
    """
    import inspect as _inspect

    from tidal_dl.nucleo.diario import diario_sem_pulo, diario_tidal

    forcar = bool(kwargs.pop("forcar", False))
    kwargs.setdefault("vocabulario", VOCABULARIO_TIDAL)
    prazo = kwargs.get("prazo_s")
    prazo = PRAZO_BUSCA_CAPA_APPLE_S if prazo is None else max(0.0, float(prazo))
    kwargs["prazo_s"] = prazo
    diario_real = kwargs.get("diario") or diario_tidal()
    kwargs["diario"] = diario_sem_pulo() if forcar else diario_real
    kwargs.setdefault("fallback_capa", "")
    parametros = _inspect.signature(_nucleo.get_apple_hq_cover).parameters
    if not forcar and kwargs.get("trace") is None and not getattr(diario_real, "desligado", False):
        # Primeira falha temporária reduz o prazo da próxima busca
        # (devin #191): o núcleo só pula na repetida; o orçamento
        # menor vale aqui p/ os dois núcleos, sem pular identidade nova
        # além do desenho da fonte fora do ar (3+ seguidas, backoff).
        from tidal_dl.auxiliares import executores
        from tidal_dl.nucleo.diario import chave_segura

        chave = chave_segura(
            kwargs.get("upc"),
            kwargs.get("isrc"),
            kwargs.get("artist"),
            kwargs.get("album"),
            kwargs.get("track_title"),
        )
        if chave:

            def consultar_reducao() -> Any:
                sugeridos = []
                for operacao, chave_op, limiar in (
                    ("capa_apple", chave, 2),
                    ("capa_apple_fonte", chave_segura("apple"), 3),
                ):
                    decisao = diario_real.decisao(operacao, "apple", chave_op, min_vezes_pular=limiar)
                    if decisao.acao == "reduzir_prazo" and decisao.prazo_sugerido_s:
                        sugeridos.append(float(decisao.prazo_sugerido_s))
                return min(sugeridos) if sugeridos else None

            sugerido = await executores.rodar("pos", consultar_reducao)
            if sugerido:
                prazo = min(prazo, sugerido)
                kwargs["prazo_s"] = prazo
    if "album_video_count" in kwargs and "album_video_count" not in parametros:
        # Núcleo publicado antigo (sem album_video_count): tira o
        # parâmetro -- mesmo None, que o núcleo antigo recusa como
        # kwarg desconhecida -- e volta ao total só de áudio em vez
        # de quebrar a busca da capa.
        videos = int(kwargs.pop("album_video_count") or 0)
        total = kwargs.get("album_track_count")
        if videos and total:
            kwargs["album_track_count"] = max(0, int(total) - videos) or None
    if "prazo_s" not in parametros:
        # Núcleo antigo: sem teto nem diário na busca. O prazo vale
        # aqui (motivo nomeado, sem travar quem chama) e o diário do
        # programa decide/aprende do mesmo jeito que o núcleo novo:
        # pular só falha temporária repetida no backoff (pedido
        # expresso nunca pula), sucesso limpa.
        if not forcar and kwargs.get("trace") is None:
            from tidal_dl.auxiliares import executores
            from tidal_dl.nucleo.diario import chave_segura

            chave = chave_segura(
                kwargs.get("upc"),
                kwargs.get("isrc"),
                kwargs.get("artist"),
                kwargs.get("album"),
                kwargs.get("track_title"),
            )
            if chave:

                def consultar() -> Any:
                    for operacao, chave_op, limiar in (
                        ("capa_apple", chave, 2),
                        ("capa_apple_fonte", chave_segura("apple"), 3),
                    ):
                        decisao = diario_real.decisao(operacao, "apple", chave_op, min_vezes_pular=limiar)
                        if decisao.pular:
                            return decisao
                    return None

                decisao = await executores.rodar("pos", consultar)
                if decisao is not None:
                    motivo = (
                        f"capa Apple pulada pelo diário de erros ({decisao.vezes}x "
                        f"{decisao.tipo or 'falha'}: {decisao.motivo or 'sem resposta'})"
                    )
                    fallback = kwargs.get("fallback_capa") or decisao.fallback_que_funcionou
                    if fallback:
                        motivo += f"; fallback: {fallback}"
                    return None, None, motivo
        chamada = {
            nome: valor
            for nome, valor in kwargs.items()
            if nome not in ("prazo_s", "diario", "fallback_capa")
        }
        try:
            resultado = await _asyncio.wait_for(_nucleo.get_apple_hq_cover(*args, **chamada), timeout=prazo)
        except (_asyncio.TimeoutError, TimeoutError):
            motivo = f"busca de capa Apple excedeu o prazo de {prazo:g}s"
            if not forcar:
                await registrar_diario_capa(diario_real, kwargs, sucesso=False, motivo=motivo)
            return None, None, motivo
        if resultado and resultado[0]:
            await registrar_diario_capa(diario_real, kwargs, sucesso=True)
        return resultado
    resultado = await _nucleo.get_apple_hq_cover(*args, **kwargs)
    if forcar and resultado and resultado[0]:
        # Pedido expresso que entregou limpa a penalidade aprendida.
        await registrar_diario_capa(diario_real, kwargs, sucesso=True)
    return resultado


# Wrappers deste shim: atribuição neles NÃO propaga p/ o núcleo
# (senão o núcleo passaria a chamar o wrapper: recursão).
_WRAPPERS = {"get_apple_hq_cover"}


class _ModuloShim(_types.ModuleType):
    def __setattr__(self, nome: str, valor: Any) -> None:
        super().__setattr__(nome, valor)
        if nome not in _WRAPPERS and hasattr(_nucleo, nome):
            setattr(_nucleo, nome, valor)


_sys.modules[__name__].__class__ = _ModuloShim
