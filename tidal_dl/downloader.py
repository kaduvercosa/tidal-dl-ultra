"""Downloader do tidal-dl-ultra: álbuns, faixas, playlists e vídeos.

Terminal (Fase 4 do núcleo compartilhado): a árvore de cada faixa é a do
ultra-core, igual à do qobuz-dl-ultra -- sequencial com ramos ao vivo
(``├─ Áudio transferido``, ``├─ Procurando letras``, ``├─ Letras``) e um
único ``└─ Concluído``; paralelo com a largada ``Baixando:`` e o bloco
atômico no fim (``Arquivo``/``Origem``/``Letras`` num ``└─`` só), índice
``01/15`` (``02.05`` multi-disco, ``05`` playlist), sem emoji na árvore.
Cabeçalhos ÁLBUM/FAIXA/PLAYLIST/VÍDEO e o resumo final são caixas accent
do núcleo; o dado de qualidade/capa é o do Tidal (Atmos parametrizado).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from tidal_dl import db as dbm
from tidal_dl import apple_links, events, historico, musicbrainz, postprocess
from tidal_dl import fmp4, lyrics as lyr, metadata, progress, progresso_bytes, sentinel, ui, vigia
from tidal_dl.constants import (
    CHUNK_SIZE,
    DOLBY_ATMOS_TIER,
    DOLBY_CODECS,
    MARK_INCOMPLETE,
    MARK_IN_PROGRESS,
    OK_MAX_CHARACTER_LENGTH,
    QUALITY_BY_NAME,
    QUALITY_LABELS,
    QUALITY_MAP,
    TMP_PREFIX,
)
from tidal_dl.exceptions import (
    AuthenticationError,
    DownloadError,
    NonStreamable,
    PermanentDownloadError,
    PreviewOnly,
)
from tidal_dl import hls
from tidal_dl.manifest import resolve_stream, resolve_video_playback
from tidal_dl.models import Album, Stream, Track, Video
from tidal_dl.apple_cover import ClienteHttpTidal, get_apple_hq_cover
from tidal_dl.metadata import COVER_SOURCE_APPLE, COVER_SOURCE_TIDAL
from tidal_dl.net import NetworkError
from tidal_dl import rede, selecao
from tidal_dl.settings import TidalDLSettings, tamanho_capa
from ultra_core.biblioteca.nomes import (
    caminho_playlist,
    nome_faixa,
    nome_faixa_playlist,
    nome_pasta_album,
    pasta_disco,
    sufixo_qualidade,
)

from tidal_dl.utils import (
    cover_url,
    encontrar_binario,
    human_size,
    remove_quiet,
    retry_async,
    sanitize_component,
    truncate_name,
)

logger = logging.getLogger(__name__)
FFMPEG_TIMEOUT = 120

# Capa Apple HQ (lote 5, igual ao qobuz): cascata de tamanhos do CDN da
# Apple, do maior p/ o menor, com teto de tamanho -- acima disso tenta o
# próximo; nenhum servindo, cai p/ a capa do Tidal.
MAX_COVER_BYTES = 16 * 1024 * 1024
_APPLE_COVER_SIZES = ("10000x10000bb", "6000x6000bb", "3000x3000bb", "1200x1200bb", "600x600bb")
FATAL = (AuthenticationError, PreviewOnly)


@dataclass
class TrackResult:
    track_id: int
    title: str
    success: bool = False
    skipped: bool = False
    path: str = ""
    error: str = ""
    quality: str = ""
    file_format: str = ""
    bit_depth: Optional[int] = None
    sample_rate: Optional[int] = None
    requested_quality: Optional[int] = None
    fallback_steps: list[tuple[str, str, str]] = field(default_factory=list)
    quality_reason: str = ""
    item_kind: str = "faixa"
    item_index: int = 0
    item_total: int = 0
    number: str = ""  # número da faixa no álbum (sentinela/retry)
    size_bytes: int = 0
    elapsed: float = 0.0


@dataclass
class AlbumResult:
    album_id: Any
    title: str = ""
    artist: str = ""
    folder: str = ""
    skipped: bool = False
    tracks: list[TrackResult] = field(default_factory=list)

    @property
    def successful(self) -> int:
        return sum(1 for t in self.tracks if t.success)

    @property
    def failed(self) -> int:
        return sum(1 for t in self.tracks if not t.success)

    @property
    def ok(self) -> bool:
        return self.skipped or (bool(self.tracks) and self.failed == 0)


# ----------------------------------------------------------------------------
# Eventos p/ os hooks (events.py/hooks.py): mesmos campos do qobuz-dl-ultra.
# Emitir é barato e nunca levanta erro; sem hook configurado, ninguém escuta.
# ----------------------------------------------------------------------------
def _resumo_evento(result: AlbumResult) -> dict:
    return {
        "total": len(result.tracks),
        "concluidas": result.successful,
        "puladas": sum(1 for t in result.tracks if t.skipped),
        "falhas": result.failed,
        "pendentes": 0,
    }


def _qualidade_evento(result: AlbumResult) -> dict:
    """Formato entregue (1ª faixa nova; senão a 1ª concluída). Taxa em kHz,
    como no qobuz (``sampling_rate: 96``)."""
    faixa = next(
        (t for t in result.tracks if t.success and not t.skipped and t.file_format),
        None,
    ) or next((t for t in result.tracks if t.success and t.file_format), None)
    if faixa is None:
        return {"formato": "", "bit_depth": None, "sampling_rate": None}
    taxa = faixa.sample_rate / 1000 if faixa.sample_rate else None
    return {
        "formato": faixa.file_format,
        "bit_depth": faixa.bit_depth,
        "sampling_rate": int(taxa) if taxa and float(taxa).is_integer() else taxa,
    }


def _emitir_concluido(
    result: AlbumResult,
    *,
    pasta: str,
    tipo: str,
    tipo_lancamento: str,
    titulo: str,
    artista: str,
    item_id: Any,
    url: str,
    completo: bool,
    resumo: dict | None = None,
) -> None:
    events.lancamento_concluido(
        pasta,
        completo,
        tipo=tipo,
        tipo_lancamento=tipo_lancamento,
        titulo=titulo,
        artista=artista,
        item_id=item_id,
        url=url,
        resumo=resumo if resumo is not None else _resumo_evento(result),
        faixas_novas=sum(1 for t in result.tracks if t.success and not t.skipped),
        qualidade=_qualidade_evento(result),
    )


def emitir_progresso(evento: str, **campos: Any) -> None:
    """Uma linha JSON por evento do ``--progress-json`` (formato único).

    Mesmo formato nos dois programas: ``evento`` (faixa_iniciada/
    faixa_concluida/faixa_falhou/faixa_pulada/resumo), ``ts`` epoch e os
    mesmos nomes de campo (track_id/indice/titulo/artista/qualidade/
    formato/bytes/erro/caminho). Campo None sai do objeto.
    """
    registro = {"evento": evento, "ts": round(time.time(), 3)}
    registro.update({k: v for k, v in campos.items() if v is not None})
    ui.emit_always(json.dumps(registro, ensure_ascii=False, default=str))


def _url_tidal(tipo: str, item_id: Any, url: str = "") -> str:
    return url or (f"https://tidal.com/{tipo}/{item_id}" if item_id else "")


# Rótulo do tipo de lançamento no cabeçalho (classificação interna em
# inglês), o mesmo mapa do qobuz-dl-ultra.
_TIPO_LANCAMENTO_ROTULO = {
    "Album": "Álbum", "Live": "Ao vivo", "Compilation": "Coletânea",
}


def rotulo_tipo_lancamento(tipo: Any) -> str:
    """Tipo p/ o cabeçalho ("Álbum", "EP", "Single"...); vazio se desconhecido."""
    texto = str(tipo or "").strip()
    if not texto or texto == "Desconhecido":
        return ""
    return _TIPO_LANCAMENTO_ROTULO.get(texto, texto)


def rotulo_destino(path: Any, base: Any = None) -> str:
    """Pasta de destino p/ o cabeçalho: relativa a ``base`` quando couber.

    Mesmo ``destination_label`` do qobuz-dl-ultra.
    """
    if not path:
        return ""
    texto = str(path)
    if base:
        try:
            rel = os.path.relpath(texto, str(base))
        except ValueError:  # outro drive no Windows
            return texto
        if rel != "." and not rel.startswith(".."):
            return rel
    return texto


def cabecalho_download(kind: str, rows: list) -> None:
    """Cabeçalho de download sem linhas vazias (``print_download_header``).

    Campo que o modelo/API não traz (gravadora, ISRC, duração...) some da
    caixa em vez de sair em branco -- nada é inventado.
    """
    ui.header(kind, [(r, v) for r, v in rows if v not in (None, "")])


def _rotulo_faixa_missing(track: Track, volumes: int) -> str:
    """Número da faixa no ``.missing.txt``: "03" ou "02.03" multi-disco."""
    numero = f"{track.track_number or 0:02d}"
    if volumes and volumes > 1:
        return f"{track.volume_number or 1:02d}.{numero}"
    return numero


def criar_missing_placeholder(track: Track, folder: str, reason: str,
                              volumes: int = 1) -> None:
    """Marcador ``<nº>. <título> [INDISPONÍVEL].missing.txt`` na pasta.

    Mesmo arquivo/conteúdo do qobuz-dl-ultra (``create_missing_placeholder``):
    quem abre a pasta vê o que falta e por quê, sem abrir a sentinela.
    Best-effort: nunca derruba o download.
    """
    try:
        numero = _rotulo_faixa_missing(track, volumes)
        titulo = track.full_title.replace("/", "-").replace("\\", "-")
        caminho = os.path.join(
            folder, f"{numero}. {titulo} [INDISPONÍVEL].missing.txt"
        )
        os.makedirs(folder, exist_ok=True)
        with open(caminho, "w", encoding="utf-8") as fh:
            fh.write(f"Faixa: {numero}. {track.full_title}\n")
            fh.write(f"Artista: {track.artist_names}\n")
            fh.write(f"Duração: {track.duration or 0}s\n")
            fh.write(f"Motivo: {reason}\n")
            fh.write("Status: Faixa indisponível para streaming na conta/região.\n")
    except Exception as exc:  # marcador é bônus, não requisito
        logger.debug("Falha ao criar .missing.txt em %s: %s", folder, exc)


def remover_missing_placeholder(folder: str, track: Track) -> bool:
    """Apaga o ``.missing.txt`` da faixa que acabou de baixar (retry).

    Mesmo critério do qobuz: sufixo ". <título> [INDISPONÍVEL].missing.txt".
    """
    seguro = track.full_title.replace("/", "-").replace("\\", "-")
    sufixo = f". {seguro} [INDISPONÍVEL].missing.txt"
    removido = False
    try:
        nomes = os.listdir(folder)
    except OSError:
        return False
    for nome in nomes:
        if nome.endswith(sufixo):
            try:
                os.remove(os.path.join(folder, nome))
                removido = True
            except OSError:
                continue
    return removido


def is_dolby_codec(codec: str) -> bool:
    codec_l = (codec or "").lower()
    return any(dc in codec_l for dc in DOLBY_CODECS)


def dolby_file_format(codec: str) -> str:
    codec_l = (codec or "").lower()
    if "ac-4" in codec_l or "ac4" in codec_l:
        return "AC4"
    return "EAC3"


def is_dolby_atmos(
    value: str,
    modes: Optional[list[str]] = None,
    media_metadata_tags: Optional[list[str]] = None,
) -> bool:
    value_l = (value or "").upper()
    if value_l == DOLBY_ATMOS_TIER:
        return True
    if DOLBY_ATMOS_TIER in {(m or "").upper() for m in (modes or [])}:
        return True
    if DOLBY_ATMOS_TIER in {(t or "").upper() for t in (media_metadata_tags or [])}:
        return True
    return False


def format_real_quality(codec: str, bit_depth: Optional[int], sample_rate: Optional[int]) -> str:
    if is_dolby_codec(codec):
        return "Dolby Atmos"
    if bit_depth and sample_rate:
        return f"{bit_depth}bit/{sample_rate / 1000:g}kHz"
    if bit_depth:
        return f"{bit_depth}bit"
    return ""


def quality_fields(
    album_quality: str,
    cfg_quality: int,
    audio_modes=None,
    media_metadata_tags=None,
):
    if is_dolby_atmos(album_quality, audio_modes, media_metadata_tags):
        return "ATMOS", None, ""

    configured = max(0, min(int(cfg_quality), 4))
    album_rank = QUALITY_BY_NAME.get((album_quality or "").upper())
    if album_rank is not None:
        configured = min(configured, album_rank)

    name = QUALITY_MAP[configured]
    if name in ("LOW", "HIGH"):
        return "AAC", 16, "44.1"
    if name in ("LOSSLESS", "HI_RES"):
        return "FLAC", 16, "44.1"
    return "FLAC", 24, ""



def effective_quality(album: Album, configured: int) -> int:
    """Qualidade a pedir ao playback: a configurada, sem subir nem descer.

    Vale para ``-q/--quality``, ``quality`` do config.ini, a etapa do
    assistente e a pergunta da busca -- todos deságuam em
    ``settings.quality``. O máximo que o catálogo anuncia
    (``album.audio_quality``) não é teto nem piso do pedido: com 4 o
    playback é sondado no tier máximo mesmo num álbum só-LOSSLESS (o
    catálogo pode subestimar a faixa) e com menos que 4 o pedido sai
    exatamente no tier escolhido -- o fallback, quando permitido,
    desce a partir dele, e o dedup consulta o banco nessa qualidade.
    """
    return max(0, min(int(configured), 4))


def quality_request_reason(album: Album, configured: int, requested: int) -> str:
    if requested >= 4:
        return "sondagem do tier máximo; Playback define a qualidade disponível por faixa"
    maximum = album.max_quality_rank
    if maximum is None or maximum >= requested:
        # Pedido abaixo do máximo do catálogo é escolha de quem pediu
        # (-q/config/assistente/busca), não limite da plataforma.
        return ""
    return f"Playback/catalogo limitou a faixa a {QUALITY_MAP[maximum]} ({QUALITY_LABELS[maximum]})"


def _falha_de_rede(resultado: Any) -> bool:
    """Resultado de faixa que falhou por rede (p/ o --adaptive-workers)."""
    erro = str(getattr(resultado, "error", "") or "").lower()
    if getattr(resultado, "success", True) or not erro:
        return False
    return any(
        marca in erro
        for marca in ("rede", "http", "timeout", "conex", "download", "segmento")
    )


async def run_limited(coros: list, limit: int, *, adaptive: bool = False) -> list:
    """Roda ``coros`` com no máximo ``limit`` ao mesmo tempo, na ordem.

    Com ``adaptive`` (--adaptive-workers): falha de rede corta o limite
    pela metade (mínimo 1) e 4 downloads bons seguidos sobem 1, nunca
    acima do teto inicial — mesma regra do qobuz.
    """
    teto = max(1, limit)
    if not adaptive:
        sem = asyncio.Semaphore(teto)

        async def guarded(c):
            async with sem:
                return await c

        tasks = [asyncio.ensure_future(guarded(c)) for c in coros]
        try:
            return list(await asyncio.gather(*tasks))
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise

    estado = {"atual": teto, "rodando": 0, "bons": 0}
    cond = asyncio.Condition()

    async def guarded_adaptive(c):
        async with cond:
            while estado["rodando"] >= estado["atual"]:
                await cond.wait()
            estado["rodando"] += 1
        try:
            resultado = await c
        finally:
            async with cond:
                estado["rodando"] -= 1
                cond.notify_all()
        async with cond:
            if _falha_de_rede(resultado):
                estado["atual"] = max(1, estado["atual"] // 2)
                estado["bons"] = 0
            elif getattr(resultado, "success", False):
                estado["bons"] += 1
                if estado["bons"] >= 4 and estado["atual"] < teto:
                    estado["atual"] += 1
                    estado["bons"] = 0
            cond.notify_all()
        return resultado

    tasks = [asyncio.ensure_future(guarded_adaptive(c)) for c in coros]
    try:
        return list(await asyncio.gather(*tasks))
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


class Downloader:
    def __init__(self, api: Any, settings: TidalDLSettings, *, db_path: Optional[str] = None,
                 sleep=asyncio.sleep):
        self.api = api
        self.settings = settings
        self.db_path = None if settings.no_database else db_path
        self._sleep = sleep
        self._album_cache: dict[int, Album] = {}
        self._cover_cache: dict[str, Optional[bytes]] = {}
        self._album_tracks_cache: dict[int, list[Track]] = {}
        # Capa Apple por álbum: (bytes, origem) -- buscada uma vez por
        # álbum; None = tentou e a Apple não serviu (cai p/ o Tidal).
        self._apple_cache: dict[Any, Optional[tuple]] = {}
        self._apple_locks: dict[Any, asyncio.Lock] = {}
        self._http_apple = ClienteHttpTidal(getattr(api, "http", None))
        self._warned_tags = False
        self._warned_remux = False
        self._parallel = False
        self._workers = 1
        self._letras = lyr.BuscadorLetras(settings, http=self.api.http)
        # Blacklist (-b): arquivo ausente = sem filtro (padrão do qobuz).
        self._blacklist = selecao.carregar_blacklist(settings.blacklist)
        # Limite de banda global (--limit-rate > TIDAL_DL_LIMIT_RATE >
        # config; a precedência flag>config já veio das settings).
        rede.configurar_limite(settings.limit_rate)
        self._warned_verify = False
        # Pipeline: semáforos de rede/pós-processamento da rodada atual.
        self._sem_rede: Optional[asyncio.Semaphore] = None
        self._sem_pos: Optional[asyncio.Semaphore] = None

    def _video_root(self) -> str:
        root = os.path.expanduser(self.settings.video_directory)
        music = os.path.abspath(os.path.expanduser(self.settings.directory))
        return os.path.join(root, "Videos") if os.path.abspath(root) == music else root

    def album_video_folder(self, album: Album) -> str:
        name = sanitize_component(f"{album.album_artist} - {album.full_title} ({album.year})")
        return os.path.join(self._video_root(), "Albums", name)

    async def _fetch_bytes(self, url: str) -> Optional[bytes]:
        try:
            resp = await self.api.http.request("GET", url)
        except NetworkError:
            return None
        return resp.content if resp.status < 400 and resp.content else None

    def _configure_mode(self, track_count: int) -> str:
        workers = int(self.settings.max_workers)
        self._parallel = False
        label = "Sequencial"
        if self.settings.delay > 0:
            workers = 1
            label = "Sequencial (Safety Delay ativo)"
        elif workers > 1 and track_count > 1:
            self._parallel = True
            label = f"Paralelo ({workers} workers)"
        else:
            workers = 1
        self._workers = workers
        return label

    async def _rodar_jobs(self, jobs: list) -> list:
        """Roda os jobs da rodada com pipeline/adaptive conforme settings.

        Pipeline (padrão com workers > 1; ``--no-pipeline`` desliga): a
        vaga de rede é liberada assim que o áudio baixa e o
        pós-processamento (remux/letras/tags/verificação) roda num
        semáforo próprio — até ``workers`` baixando + ``workers``
        pós-processando. Sem pipeline, a vaga é da faixa inteira, como
        sempre foi.
        """
        pipeline = (
            self._parallel
            and self._workers > 1
            and not self.settings.no_pipeline
            and len(jobs) > 1
        )
        if pipeline:
            self._sem_rede = asyncio.Semaphore(self._workers)
            self._sem_pos = asyncio.Semaphore(self._workers)
            limite = self._workers * 2
        else:
            self._sem_rede = None
            self._sem_pos = None
            limite = self._workers
        try:
            return await run_limited(
                jobs, limite, adaptive=self.settings.adaptive_workers
            )
        finally:
            self._sem_rede = None
            self._sem_pos = None

    @staticmethod
    def _hdr(headers: dict, name: str) -> str:
        lname = name.lower()
        for key, value in (headers or {}).items():
            if key.lower() == lname:
                return str(value)
        return ""
        

    def _partes_efetivas(self) -> int:
        """Conexões por arquivo BTS, no orçamento total de ~16 conexões."""
        pedido = max(1, min(int(self.settings.download_parts or 1), 4))
        teto = max(1, 16 // max(1, self._workers))
        return max(1, min(pedido, teto))

    def _segmentos_efetivos(self) -> int:
        """Segmentos DASH em paralelo por faixa (0 = automático).

        Automático divide o orçamento de ~16 conexões entre as faixas
        em paralelo (mínimo 2), como o segment_workers do qobuz.
        """
        pedido = int(self.settings.segment_workers or 0)
        if pedido > 0:
            return max(1, min(pedido, 16))
        base = min(8, max(2, (os.cpu_count() or 4) * 2))
        return max(2, min(base, 16 // max(1, self._workers)))

    async def _bts_em_partes(
        self, url: str, tmp: str, state: dict, name: str, bar_on: bool, partes: int
    ) -> bool:
        """Download BTS em faixas de bytes paralelas (--download-parts).

        Sonda com ``Range: bytes=0-0``; sem 206/total, devolve False e
        quem chama volta para a conexão única. Cada parte escreve no
        seu deslocamento e corta no fim da faixa pedida (servidor que
        ignora o fim do Range não corrompe o arquivo).
        """
        async with self.api.http.stream(
            url, headers={"Range": "bytes=0-0"}
        ) as response:
            if response.status in (401, 403, 404, 451):
                raise PermanentDownloadError(
                    f"HTTP {response.status}: áudio indisponível (região, direitos ou sessão)"
                )
            if response.status != 206:
                return False
            content_range = self._hdr(response.headers, "content-range")
            total = 0
            if "/" in content_range:
                fim = content_range.rsplit("/", 1)[1].strip()
                total = int(fim) if fim.isdigit() else 0
            if total <= 0:
                return False
        state["total"] = total
        if not state.get("announced"):
            meta = ui.join_meta(
                f"{total / (1024 * 1024):.1f} MB", state.get("capa", "")
            )
            ui.progress(ui.tail(f"Baixando: {name}", meta))
            state["announced"] = True
        faixas = []
        tamanho = (total + partes - 1) // partes
        for inicio in range(0, total, tamanho):
            faixas.append((inicio, min(total, inicio + tamanho) - 1))
        with open(tmp, "wb") as out:
            out.truncate(total)
        baixados = [0]

        async def uma_parte(inicio: int, fim: int) -> None:
            esperado = fim - inicio + 1
            async with self.api.http.stream(
                url, headers={"Range": f"bytes={inicio}-{fim}"}
            ) as response:
                if response.status not in (200, 206):
                    raise DownloadError(f"HTTP {response.status} ao baixar o áudio")
                escritos = 0
                with open(tmp, "r+b") as out:
                    out.seek(inicio)
                    async for chunk in response.iter_chunks(CHUNK_SIZE):
                        if progress.abort_event.is_set():
                            raise KeyboardInterrupt
                        if escritos >= esperado:
                            break
                        pedaco = chunk[: esperado - escritos]
                        out.write(pedaco)
                        escritos += len(pedaco)
                        baixados[0] += len(pedaco)
                        await rede.consumir(len(pedaco))
                if escritos < esperado:
                    raise DownloadError("download incompleto (parte)")

        with progress.track_bar(total, " ⬇️", enabled=bar_on) as bar:
            tarefas = [
                asyncio.ensure_future(uma_parte(inicio, fim))
                for inicio, fim in faixas
            ]
            try:
                while tarefas:
                    feitos, pendentes = await asyncio.wait(
                        tarefas, timeout=0.2
                    )
                    bar.update(baixados[0] - bar.n if hasattr(bar, "n") else 0)
                    for tarefa in feitos:
                        tarefa.result()  # levanta o erro da parte
                    tarefas = list(pendentes)
            except BaseException:
                for tarefa in tarefas:
                    tarefa.cancel()
                await asyncio.gather(*tarefas, return_exceptions=True)
                state["bytes"] = 0
                raise
            bar.update(total - (bar.n if hasattr(bar, "n") else 0))
        state["bytes"] = total
        return True

    async def _bts_attempt(self, url: str, tmp: str, state: dict, name: str, bar_on: bool) -> None:
        partes = self._partes_efetivas()
        if partes > 1 and not state["bytes"]:
            if await self._bts_em_partes(url, tmp, state, name, bar_on, partes):
                return
        headers = {"Range": f"bytes={state['bytes']}-"} if state["bytes"] else None
        async with self.api.http.stream(url, headers=headers) as response:
            if response.status in (401, 403, 404, 451):
                raise PermanentDownloadError(f"HTTP {response.status}: áudio indisponível (região, direitos ou sessão)")
            if response.status == 416:
                total = state.get("total", 0)
                if state["bytes"] and state["bytes"] == total:
                    return
                state["bytes"] = 0
                raise DownloadError("HTTP 416 antes de o arquivo local estar completo")
            if response.status not in (200, 206):
                raise DownloadError(f"HTTP {response.status} ao baixar o áudio")

            mode = "wb"
            if state["bytes"] and response.status == 206:
                content_range = self._hdr(response.headers, "content-range")
                start = content_range.split()[-1].split("-")[0] if content_range.lower().startswith("bytes ") else ""
                if start.isdigit() and int(start) == state["bytes"]:
                    mode = "ab"
                else:
                    state["bytes"] = 0
            else:
                state["bytes"] = 0

            length = int(self._hdr(response.headers, "content-length") or 0)
            total = state["bytes"] + length if length else 0
            state["total"] = total
            if not state.get("announced"):
                # Largada da árvore: no paralelo sai com o tamanho quando o
                # servidor o informa; no sequencial já saiu antes (a barra
                # acompanha o resto). Capa entra como métrica, igual ao qobuz.
                meta = ui.join_meta(
                    f"{total / (1024 * 1024):.1f} MB" if total else "",
                    state.get("capa", ""),
                )
                ui.progress(ui.tail(f"Baixando: {name}", meta))
                state["announced"] = True

            with progress.track_bar(total, " ⬇️", enabled=bar_on, initial=state["bytes"]) as bar:
                with open(tmp, mode) as out:
                    async for chunk in response.iter_chunks(CHUNK_SIZE):
                        if progress.abort_event.is_set():
                            raise KeyboardInterrupt
                        out.write(chunk)
                        state["bytes"] += len(chunk)
                        bar.update(len(chunk))
                        vigia.pulso()  # bytes chegando = não está travado (vigia do Atalho)
                        progresso_bytes.registrar(tmp, state["bytes"], total or None)
                        await rede.consumir(len(chunk))
        if total and state["bytes"] < total:
            raise DownloadError("download incompleto")

    async def _fetch_segment(self, url: str) -> bytes:
        buf = bytearray()
        async with self.api.http.stream(url) as response:
            if response.status in (401, 403, 404, 451):
                raise PermanentDownloadError(f"HTTP {response.status} em segmento DASH")
            if response.status >= 400:
                raise DownloadError(f"HTTP {response.status} em segmento DASH")
            async for chunk in response.iter_chunks(CHUNK_SIZE):
                buf += chunk
                await rede.consumir(len(chunk))
        if not buf:
            raise DownloadError("segmento DASH vazio")
        return bytes(buf)

    async def _dash_attempt(self, urls: list, tmp: str, state: dict, name: str, bar_on: bool) -> None:
        done = state["seg"]
        if not state.get("announced"):
            meta = ui.join_meta(f"{len(urls)} segmentos", state.get("capa", ""))
            ui.progress(ui.tail(f"Baixando: {name}", meta))
            state["announced"] = True
        trabalhadores = self._segmentos_efetivos()
        with progress.track_bar(len(urls), " ↪️", unit="seg", enabled=bar_on, initial=done) as bar:
            with open(tmp, "ab" if done else "wb") as out:
                if trabalhadores <= 1 or len(urls) - done <= 1:
                    for index in range(done, len(urls)):
                        if progress.abort_event.is_set():
                            raise KeyboardInterrupt
                        data = await self._fetch_segment(urls[index])
                        out.write(data)
                        state["seg"] = index + 1
                        state["bytes"] += len(data)
                        bar.update(1)
                        bar.set_postfix_str(human_size(state["bytes"]))
                        vigia.pulso()  # segmento chegou = não está travado (vigia do Atalho)
                        # Fração por segmentos: o total em bytes só se sabe no fim.
                        progresso_bytes.registrar(tmp, state["seg"], len(urls))
                    return
                # Segmentos em paralelo, escrita em ordem: state["seg"]
                # só avança no prefixo contíguo já gravado, então a
                # retomada continua por contagem, como no sequencial.
                pendentes: dict[int, asyncio.Task] = {}
                proximo_buscar = done
                proximo_gravar = done
                try:
                    while proximo_gravar < len(urls):
                        while (
                            proximo_buscar < len(urls)
                            and len(pendentes) < trabalhadores
                        ):
                            pendentes[proximo_buscar] = asyncio.ensure_future(
                                self._fetch_segment(urls[proximo_buscar])
                            )
                            proximo_buscar += 1
                        if progress.abort_event.is_set():
                            raise KeyboardInterrupt
                        data = await pendentes.pop(proximo_gravar)
                        out.write(data)
                        state["seg"] = proximo_gravar + 1
                        state["bytes"] += len(data)
                        bar.update(1)
                        bar.set_postfix_str(human_size(state["bytes"]))
                        vigia.pulso()  # segmento chegou = não está travado (vigia do Atalho)
                        progresso_bytes.registrar(tmp, state["seg"], len(urls))
                        proximo_gravar += 1
                except BaseException:
                    for tarefa in pendentes.values():
                        tarefa.cancel()
                    await asyncio.gather(
                        *pendentes.values(), return_exceptions=True
                    )
                    raise

    async def _download_stream(self, stream: Stream, tmp: str, name: str,
                               capa: str = "") -> int:
        attempts = self.settings.retries
        bar_on = self.settings.progress_bar and not self._parallel
        state: dict = {"bytes": 0, "seg": 0, "capa": capa}

        def warn_retry(number: int, exc: BaseException) -> None:
            ui.warn(f"Falha de rede. Tentativa {number + 1}/{attempts} para {name} ({exc})")

        async def once() -> None:
            if progress.abort_event.is_set():
                raise KeyboardInterrupt
            if stream.is_dash:
                await self._dash_attempt(stream.urls, tmp, state, name, bar_on)
            else:
                await self._bts_attempt(stream.urls[0], tmp, state, name, bar_on)

        try:
            await retry_async(
                once, attempts=attempts, base_delay=2.0, max_delay=32.0,
                retry_on=(NetworkError, DownloadError, OSError),
                give_up_on=(asyncio.CancelledError, KeyboardInterrupt, PermanentDownloadError),
                sleep=self._sleep, on_retry=warn_retry,
            )
        finally:
            progresso_bytes.concluir(tmp)  # sai da conta do anel do Atalho
        if state["bytes"] == 0:
            raise DownloadError("download vazio")
        return state["bytes"]

    @staticmethod
    def _probe_audio_file(path: str) -> dict[str, Any]:
        exe = encontrar_binario("ffprobe")
        if not exe:
            return {}
        try:
            completed = subprocess.run(
                [exe, "-v", "error", "-select_streams", "a:0",
                 "-show_entries", "stream=codec_name,bits_per_raw_sample,bits_per_sample,sample_rate",
                 "-of", "json", path],
                capture_output=True, text=True, timeout=20, check=False,
            )
            if completed.returncode != 0:
                return {}
            streams = json.loads(completed.stdout or "{}").get("streams") or []
            if not streams:
                return {}
            stream = streams[0]
            depth = stream.get("bits_per_raw_sample") or stream.get("bits_per_sample")
            rate = stream.get("sample_rate")
            return {
                "codec": str(stream.get("codec_name") or "").lower(),
                "bit_depth": int(depth) if str(depth or "").isdigit() and int(depth) > 0 else None,
                "sample_rate": int(rate) if str(rate or "").isdigit() and int(rate) > 0 else None,
            }
        except (OSError, ValueError, subprocess.SubprocessError):
            return {}

    async def _ffmpeg_remux(self, src: str, dst: str) -> bool:
        exe = encontrar_binario("ffmpeg")
        if not exe:
            return False
        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                exe, "-loglevel", "error", "-y", "-i", src,
                "-c:a", "copy", "-vn", "-f", "flac", dst,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(proc.wait(), timeout=FFMPEG_TIMEOUT)
        except asyncio.TimeoutError:
            logger.debug("ffmpeg travou por mais de %ss; abortado", FFMPEG_TIMEOUT)
            if proc is not None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                with contextlib.suppress(Exception):
                    await proc.wait()
            remove_quiet(dst)
            return False
        except (OSError, NotImplementedError) as exc:
            logger.debug("ffmpeg indisponível: %s", exc)
            return False
        if proc.returncode != 0 or not os.path.exists(dst) or os.path.getsize(dst) == 0:
            logger.debug("ffmpeg falhou no remux de áudio (código %s)", proc.returncode)
            remove_quiet(dst)
            return False
        return True

    async def _remux_flac(self, src: str, dst: str) -> dict:
        mode = self.settings.remux
        if mode in ("auto", "python"):
            try:
                return await asyncio.to_thread(fmp4.remux_fmp4_flac, src, dst)
            except DownloadError as exc:
                if mode == "python":
                    raise
                logger.debug("remux Python falhou (%s); tentando ffmpeg", exc)
        if mode in ("auto", "ffmpeg") and await self._ffmpeg_remux(src, dst):
            return {}
        raise DownloadError("não foi possível converter o stream para FLAC (remux Python e ffmpeg falharam)")

    async def _capa_apple(self, album: Album, track: Optional[Track] = None,
                          faixas: Optional[list] = None) -> Optional[tuple]:
        """Capa Apple HQ do álbum: (bytes, COVER_SOURCE_APPLE) ou None.

        Mesma busca/prova de identidade do qobuz (ultra-core): UPC do
        álbum, ISRC/duração/posição da faixa quando há uma em mãos, nº de
        faixas, lista de faixas (separa Deluxe de padrão) e a capa 1280 do
        Tidal como imagem de referência. Os links Apple Music achados
        ficam registrados p/ as tags/COMMENT. Busca uma vez por álbum;
        qualquer falha devolve None (capa do Tidal).
        """
        if album.id in self._apple_cache:
            return self._apple_cache[album.id]
        # Playlist paralela: várias faixas do mesmo álbum pedem a capa ao
        # mesmo tempo -- uma busca só, as outras esperam o cache.
        async with self._apple_locks.setdefault(album.id, asyncio.Lock()):
            if album.id in self._apple_cache:
                return self._apple_cache[album.id]
            return await self._capa_apple_buscar(album, track, faixas)

    async def _capa_apple_buscar(self, album: Album,
                                 track: Optional[Track] = None,
                                 faixas: Optional[list] = None) -> Optional[tuple]:
        resultado: Optional[tuple] = None
        captura = apple_links.iniciar_captura()
        try:
            url, _fonte, _motivo = await get_apple_hq_cover(
                session=self._http_apple,
                upc=album.upc or None,
                isrc=track.isrc if track else None,
                artist=album.album_artist,
                # Título + versão: "Rare (Deluxe)" não busca a edição padrão.
                album=album.full_title,
                track_title=track.full_title if track else None,
                release_kind=(
                    "single" if album.release_type == "Single" else "full"
                ),
                strict_edition=True,
                album_tracks=[f.full_title for f in (faixas or [])] or None,
                deep_album_search=bool(faixas),
                fallback_countries=bool(faixas),
                duration=(track.duration or None) if track else None,
                track_number=(track.track_number or None) if track else None,
                disc_number=(track.volume_number or None) if track else None,
                album_track_count=album.number_of_tracks or None,
                reference_cover_url=cover_url(album.cover, 1280) or None,
            )
            if url:
                dados = await self._baixar_capa_apple(url)
                if dados:
                    resultado = (dados, COVER_SOURCE_APPLE)
        except Exception:
            logger.debug("Capa Apple indisponível p/ %s", album.id, exc_info=True)
            resultado = None
        finally:
            apple_links.finalizar_captura(
                captura, album.id, track.id if track else None
            )
        self._apple_cache[album.id] = resultado
        return resultado

    async def _baixar_capa_apple(self, url: str) -> Optional[bytes]:
        """Baixa a capa Apple na maior resolução que couber no teto."""
        import re as _re

        for tamanho in _APPLE_COVER_SIZES:
            candidata = _re.sub(r"/\d+x\d+bb\.(jpg|png)$", f"/{tamanho}.\\1", url)
            try:
                resp = await self._http_apple.get(candidata, timeout=30)
            except Exception:
                continue
            if resp.status_code == 200 and 0 < len(resp.content) <= MAX_COVER_BYTES:
                return resp.content
        return None

    async def _capa_com_origem(self, album: Album, tamanho: Any = None,
                               track: Optional[Track] = None,
                               faixas: Optional[list] = None) -> tuple:
        """(bytes|None, origem): Apple HQ quando og_cover, senão Tidal."""
        if not (self.settings.embed_art or self.settings.save_cover_file):
            return None, COVER_SOURCE_TIDAL
        if getattr(self.settings, "og_cover", True):
            apple = await self._capa_apple(album, track, faixas)
            if apple:
                return apple
        return await self._cover(album, tamanho), COVER_SOURCE_TIDAL

    async def _cover(self, album: Album, tamanho: Any = None) -> Optional[bytes]:
        """Capa no tamanho pedido (``embedded_art_size``/``saved_art_size``).

        ``org`` = o maior que a CDN do Tidal entrega (1280). Cache por
        (capa, tamanho): embutida e solta podem ser tamanhos diferentes,
        como no qobuz.
        """
        if not album.cover or not (self.settings.embed_art or self.settings.save_cover_file):
            return None
        # og_cover liga a busca Apple HQ (maior que couber); quando a capa
        # vem do Tidal, o tamanho pedido vale (embedded/saved_art_size),
        # sem forçar "org" por cima da configuração.
        lado = tamanho_capa(
            self.settings.embedded_art_size if tamanho is None else tamanho
        )
        chave = f"{album.cover}:{lado}"
        if chave not in self._cover_cache:
            url = cover_url(album.cover, lado)
            self._cover_cache[chave] = await self._fetch_bytes(url) if url else None
        return self._cover_cache[chave]

    def _capa_meta(self, cover: Optional[bytes],
                   cover_source: Optional[str] = None) -> str:
        """Métrica de capa da largada (``capa Tidal (1280)``), forma do qobuz."""
        if not cover or not self.settings.embed_art:
            return ""
        if cover_source == COVER_SOURCE_APPLE:
            return "capa Apple (HQ)"
        rotulo = str(self.settings.embedded_art_size or "org")
        return f"capa Tidal ({rotulo})"

    async def _musicbrainz_ids(self, track: Track, album: Album) -> Any:
        """IDs do MusicBrainz (opt-in), correspondência estrita do núcleo.

        Nunca derruba o download: sem correspondência ou com falha, None
        e as tags saem sem os IDs, como no qobuz.
        """
        try:
            return await musicbrainz.lookup_matching(
                isrc=track.isrc or "",
                title=track.title,
                version=track.version,
                album=album.title,
                album_version=album.version,
                artists=[a.name for a in track.artists if a.name],
                artist_text=track.artist_names,
                upc=album.upc or "",
                duration=track.duration or None,
                session=self._http_apple,
            )
        except Exception:
            logger.debug("MusicBrainz: falha ao buscar IDs", exc_info=True)
            return None

    # -- arquivos auxiliares (lote 4, iguais aos do qobuz) ----------------
    def _gerar_tracklist(self, album: Album, tracks: list, pasta: str) -> None:
        """``<Álbum> - Tracklist.txt`` na pasta (desliga com no_credits).

        Mesmo formato do qobuz (geração no ultra-core); o Tidal não expõe
        gênero/compositor/descrição, então valem os textos de ausência de
        lá ("Unknown Genre" etc.) -- divergência que a plataforma impõe.
        """
        if getattr(self.settings, "no_credits", False):
            return
        from ultra_core.auxiliares import tracklist as _tracklist

        if os.path.isfile(
            _tracklist.caminho_tracklist(pasta, album.full_title, sanitize_component)
        ):
            return
        ui.step("Gerando Digital Booklet...")
        fmt, depth, rate = quality_fields(
            album.audio_quality, self.settings.quality,
            album.audio_modes, album.media_metadata_tags,
        )
        qualidade = (
            f"{fmt} ({depth}-Bit / {rate} kHz)" if depth and rate else fmt
        )
        dados = {
            "titulo": album.full_title,
            "artista": album.album_artist or "Unknown Artist",
            "compositor": "N/A",
            "rotulo": album.label or "Independent",
            "genero": "Unknown Genre",
            "data_lancamento": album.release_date or "Unknown Date",
            "qualidade": qualidade,
            "explicito": album.explicit,
            "total_discos": album.number_of_volumes,
            "descricao": "",
            "faixas": [
                {
                    "numero": track.track_number or indice,
                    "disco": track.volume_number,
                    "titulo": track.full_title,
                    "explicito": track.explicit,
                    "duracao": track.duration,
                    "artista": track.artist_names,
                    "creditos": [],
                }
                for indice, track in enumerate(tracks, start=1)
            ],
        }
        try:
            if _tracklist.gerar_tracklist(
                pasta, dados, sanitizar=sanitize_component
            ):
                ui.ok("└─ Concluído: Digital Booklet.txt")
        except Exception:
            logger.debug("Falha ao gerar o Tracklist.txt", exc_info=True)

    def _anexar_letras_tracklist(self, album: Album, pasta: str) -> None:
        """Anexa as letras baixadas ao Tracklist.txt (extra, nunca falha)."""
        if getattr(self.settings, "no_credits", False):
            return
        from ultra_core.auxiliares import tracklist as _tracklist

        try:
            if _tracklist.anexar_letras(
                pasta, album.full_title, sanitizar=sanitize_component,
                extensoes=(".flac", ".m4a", ".mp4", ".mp3"),
            ):
                ui.ok("Letras formatadas e anexadas ao Digital Booklet.")
        except Exception:
            logger.debug("Falha ao anexar letras ao Digital Booklet", exc_info=True)

    async def _report_faixa(self, pasta: str, track: Track, album: Album,
                            numero: Any, resultado: TrackResult, *,
                            tipo_default: str = "album",
                            titulo_default: Optional[str] = None,
                            id_default: str = "") -> None:
        """Atualiza a faixa no .report.json (status/motivo do qobuz)."""
        if resultado.success and resultado.skipped:
            status, motivo = "ok", "Arquivo já existente"
        elif resultado.success:
            status, motivo = "ok", ""
        else:
            status, motivo = "falha", resultado.error or ""
        try:
            await postprocess.update_track_status(
                pasta,
                numero=str(numero).zfill(2),
                item_id=track.id,
                titulo=track.full_title,
                status=status,
                artista=track.artist_names,
                artista_album=album.album_artist,
                tipo_lancamento=album.release_type,
                motivo=motivo,
                isrc=track.isrc or "",
                tipo_default=tipo_default,
                titulo_default=titulo_default,
                id_default=id_default,
            )
        except Exception:
            logger.debug("Falha ao atualizar o relatório", exc_info=True)

    async def _album_for(self, track: Track) -> Album:
        if track.album_id in self._album_cache:
            return self._album_cache[track.album_id]
        album = await self.api.get_album(track.album_id)
        self._album_cache[track.album_id] = album
        return album

    def album_folder(self, album: Album, *, quality_override: Optional[tuple[str, Optional[int], Any]] = None) -> str:
        fmt, depth, rate = quality_override or quality_fields(
            album.audio_quality, self.settings.quality, album.audio_modes, album.media_metadata_tags
        )
        # Nome único da biblioteca compartilhada (ultra-core): template
        # padrão com {quality_tag} ("FLAC 24", "AAC", "ATMOS" -- nunca
        # "[ATMOS ]"), sanitização fullwidth e truncamento de pasta do
        # qobuz. Templates antigos do config.ini (ex.: "[{format}
        # {bit_depth}]") continuam valendo: todos os placeholders seguem
        # disponíveis, e placeholder vazio não deixa espaço sobrando.
        values = {
            "release_type": album.release_type, "album_artist": album.album_artist,
            "artist": album.album_artist,
            "album_title": album.full_title, "album_title_base": album.title,
            "album": album.full_title, "album_version": album.version,
            "version_tag": f"({album.version})" if album.version else "",
            "year": album.year, "release_date": album.release_date,
            "format": fmt, "bit_depth": depth or "", "sampling_rate": rate,
            "quality_tag": sufixo_qualidade(fmt, depth),
            "album_id": album.id, "quality": QUALITY_MAP[self.settings.quality],
            "album_url": _url_tidal("album", album.id, album.url),
            "label": album.label, "copyright": album.copyright,
            "upc": album.upc, "barcode": album.upc,
            "track_count": album.number_of_tracks,
            "disc_count": album.number_of_volumes,
            "explicit": album.explicit,
            "media_type": album.release_type,
        }
        def renderizar(template: str) -> str:
            if not depth:
                # Template antigo "[{format} {bit_depth}]" sem profundidade
                # (Atmos/AAC...): o placeholder vazio sai com o espaço dele,
                # para nunca virar "[ATMOS ]".
                template = template.replace(" {bit_depth}", "").replace("{bit_depth} ", "")
            return nome_pasta_album(values, template)

        # --fallback-folder-format: se o formato principal falhar (erro
        # de template ou resultado vazio/com placeholder cru), tenta o
        # alternativo e, por fim, o padrão do núcleo -- mesma escada do
        # qobuz, sem derrubar o download por nome de pasta.
        rel = ""
        for template in (
            self.settings.folder_format,
            self.settings.fallback_folder_format,
        ):
            # Placeholder que não existe nos valores é falha do
            # template (o núcleo renderizaria um nome genérico e o
            # fallback nunca entraria).
            nomes = {
                trecho.split("}")[0].split(":")[0].split("!")[0]
                for trecho in template.split("{")[1:]
                if "}" in trecho
            }
            if any(nome and nome not in values for nome in nomes):
                rel = ""
                continue
            try:
                rel = renderizar(template)
            except Exception:
                rel = ""
            if rel and rel != "." and "{" not in rel:
                break
            rel = ""
        if not rel:
            from tidal_dl.constants import DEFAULT_FOLDER

            rel = renderizar(DEFAULT_FOLDER)
        return os.path.join(self.settings.directory, rel)

    def track_basename(self, track: Track, album: Album, *, multi_disc: bool) -> str:
        # Nome único (ultra-core): template padrão pelo título BASE (sem
        # "(versão)" -- a versão continua nas tags) e marcador de explícito
        # "🅴" igual ao qobuz (antes "(Explicit)"). Template do config.ini
        # continua valendo, com todos os placeholders disponíveis.
        # Multi-disco com subpasta: quem diz o disco é a subpasta
        # "CD 01" e o nome é o normal (track_format), sem duplicar o
        # disco. Com --multiple-disc-one-dir não há subpasta e quem
        # nomeia é o multiple_disc_track_format (ex.: "2.03 - Título"),
        # igual ao qobuz.
        # {bit_depth}/{sampling_rate} da faixa: a qualidade que o álbum
        # anuncia p/ o pedido configurado (a mesma conta da pasta; a taxa
        # exata só o manifesto diz, e nome de arquivo não espera por ele).
        _fmt, _depth, _rate = quality_fields(
            album.audio_quality, self.settings.quality,
            album.audio_modes, album.media_metadata_tags,
        )
        values = {
            "track_number": track.track_number, "disc_number": track.volume_number,
            "track_title": track.full_title, "track_title_base": track.title,
            "version": track.version,
            "track_artist": track.artist_names, "artist": track.artist_names,
            "album_artist": album.album_artist, "albumartist": album.album_artist,
            "album_title": album.full_title, "album_title_base": album.title,
            "explicit": track.explicit, "track_id": track.id,
            "isrc": track.isrc, "year": album.year,
            "bit_depth": _depth or "", "sampling_rate": _rate,
            "release_date": album.release_date,
        }
        template = (
            self.settings.multiple_disc_track_format
            if multi_disc and self.settings.multiple_disc_one_dir
            else self.settings.track_format
        )
        return nome_faixa(values, template)

    def _pasta_faixa(self, base_dir: str, track: Track, multi_disc: bool) -> str:
        """Pasta da faixa: subpasta de disco (prefixo configurável), ou a
        base direto com multiple_disc_one_dir / disco único."""
        if not multi_disc or getattr(self.settings, "multiple_disc_one_dir", False):
            return base_dir
        prefixo = getattr(self.settings, "multiple_disc_prefix", "CD") or "CD"
        return os.path.join(base_dir, pasta_disco(track.volume_number, prefixo))

    def _existing(self, folder: str, base: str) -> Optional[str]:
        for ext in ("flac", "m4a", "mp4"):
            path = os.path.join(folder, f"{base}.{ext}")
            if os.path.isfile(path) and os.path.getsize(path) > 0:
                return path
        return None

    async def _download_one_com_report(self, track: Track, album: Album,
                                       *args: Any, report_pasta: str,
                                       numero: Any, tipo_default: str = "album",
                                       titulo_default: Optional[str] = None,
                                       id_default: str = "",
                                       **kwargs: Any) -> TrackResult:
        """Baixa a faixa e registra o desfecho no .report.json da pasta."""
        resultado = await self._download_one(track, album, *args, **kwargs)
        await self._report_faixa(
            report_pasta, track, album, numero, resultado,
            tipo_default=tipo_default, titulo_default=titulo_default,
            id_default=id_default,
        )
        return resultado

    async def _download_one(self, track: Track, album: Album, folder: str, base: str, *, cover: Optional[bytes],
                            total_tracks: int, label: str, requested_quality: Optional[int] = None,
                            indice: str = "", titulo: str = "",
                            cover_source: Optional[str] = None,
                            numero_tag: Optional[int] = None,
                            total_tag: Optional[int] = None,
                            numero_continuo: Optional[int] = None) -> TrackResult:
        """Uma faixa dentro da árvore do núcleo (índice + vista por tarefa).

        O estado da vista é ``contextvars``: no paralelo cada tarefa tem a
        sua, e o bloco atômico do fechamento não mistura linhas de faixas
        diferentes. Já-existe não fecha árvore; falha fecha com
        ``Não concluída`` quando houve ramo aberto.
        """
        titulo = titulo or track.full_title
        indice = indice or ui.format_index(
            track.track_number, total_tracks,
            track.volume_number, album.number_of_volumes,
        )
        token_vista = ui.begin_track_view(parallel=self._parallel)
        token_indice = ui.set_track_index(indice)
        if self.settings.progress_json:
            emitir_progresso(
                "faixa_iniciada", track_id=track.id, indice=indice,
                titulo=titulo, artista=track.artist_names,
            )
        try:
            result = await self._download_one_inner(
                track, album, folder, base, cover=cover,
                total_tracks=total_tracks, label=titulo,
                requested_quality=requested_quality,
                cover_source=cover_source,
                numero_tag=numero_tag, total_tag=total_tag,
                numero_continuo=numero_continuo,
            )
            ui.finish_track_view(titulo, success=result.success)
            events.faixa(
                folder,
                indice,
                track.id,
                track.full_title,
                track.artist_names,
                "concluido" if result.success else "falha",
                events.MOTIVO_EXISTENTE if result.skipped else result.error,
            )
            if self.settings.progress_json:
                emitir_progresso(
                    "faixa_pulada" if result.skipped else (
                        "faixa_concluida" if result.success else "faixa_falhou"
                    ),
                    track_id=track.id, indice=indice, titulo=titulo,
                    artista=track.artist_names, qualidade=result.quality or None,
                    formato=result.file_format or None, bytes=result.size_bytes,
                    erro=result.error or None, caminho=result.path or None,
                )
            return result
        finally:
            ui.reset_track_index(token_indice)
            ui.end_track_view(token_vista)

    async def _verificar_audio(self, caminho: str, label: str) -> bool:
        """``--verify-download``: decodifica o arquivo inteiro com ffmpeg.

        Sem ffmpeg: avisa uma vez e mantém o arquivo (verificação é
        opcional, não pode virar falha). Com ffmpeg e erro de decode:
        False — quem chama renomeia para ``.corrupt`` e trata como falha.
        """
        exe = encontrar_binario("ffmpeg")
        if not exe:
            if not self._warned_verify:
                ui.warn(
                    "--verify-download: ffmpeg não encontrado; "
                    "arquivos mantidos sem verificação."
                )
                self._warned_verify = True
            return True
        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                exe, "-v", "error", "-i", caminho, "-f", "null", "-",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            _saida, erro = await asyncio.wait_for(
                proc.communicate(), timeout=FFMPEG_TIMEOUT
            )
        except asyncio.TimeoutError:
            if proc is not None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                with contextlib.suppress(Exception):
                    await proc.wait()
            ui.warn(f"{label}: verificação passou do prazo; arquivo mantido")
            return True
        except (OSError, NotImplementedError) as exc:
            if not self._warned_verify:
                ui.warn(f"--verify-download indisponível aqui ({exc}); mantendo arquivos.")
                self._warned_verify = True
            return True
        if proc.returncode != 0:
            detalhe = erro.decode("utf-8", "replace").strip().splitlines()
            ui.error(
                f"{label}: áudio corrompido na verificação"
                + (f" ({detalhe[-1][:120]})" if detalhe else "")
            )
            return False
        return True

    async def _download_one_inner(self, track: Track, album: Album, folder: str, base: str, *, cover: Optional[bytes],
                            total_tracks: int, label: str, requested_quality: Optional[int] = None,
                            cover_source: Optional[str] = None,
                            numero_tag: Optional[int] = None,
                            total_tag: Optional[int] = None,
                            numero_continuo: Optional[int] = None) -> TrackResult:
        requested_quality = effective_quality(album, self.settings.quality) if requested_quality is None else requested_quality
        result = TrackResult(
            track.id, track.full_title, requested_quality=requested_quality,
            quality_reason=quality_request_reason(album, self.settings.quality, requested_quality),
        )
        os.makedirs(folder, exist_ok=True)
        found = self._existing(folder, base)
        if found:
            if self.settings.verify_after_download and not await self._verificar_audio(
                found, label
            ):
                # Existente corrompido: guarda como .corrupt e baixa de novo.
                with contextlib.suppress(OSError):
                    os.replace(found, found + ".corrupt")
                ui.warn(f"{label}: arquivo existente corrompido; baixando de novo")
            else:
                ui.skip(f"Pulando: {label} (já existe)")
                result.success = result.skipped = True
                result.path = found
                return result

        # MusicBrainz (opt-in) em paralelo com o download, como no qobuz:
        # a consulta de ~1 s/faixa não soma ao tempo da faixa.
        mb_task = None
        if getattr(self.settings, "musicbrainz", False) and track.isrc:
            mb_task = asyncio.ensure_future(self._musicbrainz_ids(track, album))
        tmp = os.path.join(folder, f"{TMP_PREFIX}{track.id}.part")
        remux_tmp = os.path.join(folder, f"{TMP_PREFIX}{track.id}.flac")
        sem_rede, sem_pos = self._sem_rede, self._sem_pos
        rede_presa = pos_presa = False
        try:
            if sem_rede is not None:
                await sem_rede.acquire()
                rede_presa = True
            if not track.available:
                raise NonStreamable("faixa indisponível na sua região/conta")

            def on_fallback(frm: str, to: str, why: Exception) -> None:
                result.fallback_steps.append((frm, to, str(why)))
                ui.warn(f"{label}: {frm} indisponível ({why}), tentando {to}")

            stream = await resolve_stream(
                self.api, track.id, requested_quality,
                allow_fallback=self.settings.allow_quality_fallback, on_fallback=on_fallback,
                preferred_tier=(
                    DOLBY_ATMOS_TIER
                    if is_dolby_atmos(track.audio_quality, track.audio_modes, track.media_metadata_tags)
                    or is_dolby_atmos(album.audio_quality, album.audio_modes, album.media_metadata_tags)
                    else None
                ),
            )
            inicio = time.monotonic()
            size = await self._download_stream(
                stream, tmp, label, capa=self._capa_meta(cover, cover_source)
            )
            result.size_bytes = size
            result.elapsed = time.monotonic() - inicio
            # Pipeline: áudio no disco, vaga de rede liberada; o resto
            # (remux/letras/tags/verificação) é pós-processamento.
            if rede_presa and sem_rede is not None:
                sem_rede.release()
                rede_presa = False
            if sem_pos is not None:
                await sem_pos.acquire()
                pos_presa = True
            # Ramo "Áudio transferido" no sequencial; no paralelo as
            # métricas são anotadas p/ o bloco atômico (Arquivo/Origem).
            ui.done(ui.tail(
                f"Concluído: {label}",
                ui.stats_text(size, result.elapsed, size),
            ))
            bit_depth, rate = stream.bit_depth, stream.sample_rate
            audio_path, ext = tmp, stream.extension
            if stream.is_dash and stream.is_flac:
                if self.settings.remux == "none":
                    ext = "mp4"
                else:
                    if not self._parallel:
                        ui.step(f"{ui.tree_mid()} Montando o arquivo FLAC final")
                    info = await self._remux_flac(tmp, remux_tmp)
                    remove_quiet(tmp)
                    audio_path = remux_tmp
                    bit_depth = info.get("bit_depth") or bit_depth
                    rate = info.get("sample_rate") or rate
            elif stream.is_dash:
                ext = "m4a"

            lyrics_plain, lrc, lyrics_source = "", None, ""
            lyrics_language, lyrics_bilingual = "unknown", False
            if self.settings.lyrics:
                ui.search(f"Procurando letras: {label}")
                data = await self.api.get_lyrics(track.id)
                resultado = await self._letras.buscar(
                    resposta_tidal=data,
                    artist=track.artist_names,
                    title=track.title,
                    album=album.full_title,
                    isrc=track.isrc,
                    duration=track.duration,
                    fallback=self.settings.lyrics_fallback,
                )
                lyrics_plain, lrc, lyrics_source = (
                    resultado.plain, resultado.lrc, resultado.source,
                )
                if getattr(self.settings, "only_synced_lyrics", False) and not lrc:
                    # only_synced_lyrics: letra plana é descartada, igual
                    # ao comportamento (sempre sincronizado) do qobuz.
                    lyrics_plain = ""
                lyrics_language = resultado.language
                lyrics_bilingual = resultado.bilingual
                if lrc:
                    ui.lyrics(ui.tail(
                        f"Letras: {label}",
                        ui.join_meta("sincronizadas", f"via {lyrics_source}"),
                    ))
                elif lyrics_plain:
                    ui.lyrics(ui.tail(
                        f"Letras: {label}",
                        ui.join_meta("sem sincronia", f"via {lyrics_source}"),
                    ))
                else:
                    # Aviso amarelo imediato no sequencial; no paralelo é
                    # anotado p/ o ramo Letras do bloco (tagged_lines).
                    for linha in ui.tagged_lines("warn", ui.tail(
                        f"Nenhuma letra encontrada: {label}",
                        "via Tidal e cascata do ultra-core",
                    )):
                        ui.emit_always(linha)

            final = os.path.join(folder, truncate_name(base, OK_MAX_CHARACTER_LENGTH, f".{ext}") + f".{ext}")
            musicbrainz_ids = None
            if mb_task is not None:
                with contextlib.suppress(Exception):
                    musicbrainz_ids = await mb_task
            tags = None
            if ext in ("flac", "m4a"):
                # --no-embed-lyrics: a letra não entra nas tags (o .lrc
                # continua, se save_lrc); a linha "Letra:" do COMMENT só
                # existe quando a letra foi embutida.
                embutir = self.settings.embed_lyrics
                tags = metadata.build_tags(
                    track, album, stream,
                    total_tracks=total_tag if total_tag is not None else total_tracks,
                    total_discs=album.number_of_volumes,
                    lyrics=lyrics_plain if embutir else "",
                    lyrics_synced=(lrc or "") if embutir else "",
                    lyrics_source=lyrics_source if embutir else "",
                    lyrics_language=lyrics_language if embutir else "",
                    lyrics_bilingual=lyrics_bilingual if embutir else False,
                    cover=cover if self.settings.embed_art else None,
                    cover_size=self.settings.embedded_art_size,
                    cover_source=cover_source,
                    musicbrainz_ids=musicbrainz_ids,
                    bit_depth=bit_depth, sample_rate=rate,
                    settings=self.settings,
                    track_number=numero_tag if numero_tag is not None else numero_continuo,
                )

            os.replace(audio_path, final)
            # Falha de pós-processamento (tags/.lrc) NÃO conta sucesso:
            # sem isso a faixa entrava no banco/sentinela como completa
            # e nunca era retomada. O desfecho é falha (abaixo), com o
            # áudio guardado fora do nome final p/ a retomada não pular
            # pelo "já existe".
            falhas_pos: list[str] = []
            if tags is not None:
                try:
                    await asyncio.to_thread(
                        metadata.tag_file, final, tags,
                        cover if self.settings.embed_art else None,
                        settings=self.settings,
                    )
                except ImportError:
                    if not self._warned_tags:
                        ui.warn("mutagen não instalado: arquivos ficarão SEM tags (pip install mutagen)")
                        self._warned_tags = True
                    falhas_pos.append(
                        "falha ao gravar tags (mutagen não instalado; "
                        "pip install mutagen)"
                    )
                except Exception as exc:
                    falhas_pos.append(f"falha ao gravar tags ({exc})")
            if lrc and self.settings.save_lrc:
                caminho_lrc = os.path.splitext(final)[0] + ".lrc"
                try:
                    # .lrc do qobuz/núcleo: cabeçalho [by:]/[la:] e marcas
                    # normalizadas (a tag guarda o texto da fonte).
                    with open(caminho_lrc, "w", encoding="utf-8") as fh:
                        fh.write(lyr.conteudo_arquivo_lrc(
                            lrc, lyrics_source, lyrics_language,
                        ))
                except OSError as exc:
                    remove_quiet(caminho_lrc)  # .lrc parcial não fica
                    falhas_pos.append(f"falha ao gravar .lrc ({exc})")
            probed = await asyncio.to_thread(self._probe_audio_file, final)
            if probed.get("bit_depth"):
                bit_depth = probed["bit_depth"]
            if probed.get("sample_rate"):
                rate = probed["sample_rate"]
            if probed.get("codec"):
                result.file_format = probed["codec"].upper()

            if self.settings.verify_after_download and not await self._verificar_audio(
                final, label
            ):
                with contextlib.suppress(OSError):
                    os.replace(final, final + ".corrupt")
                raise DownloadError(
                    "verificação de áudio falhou (arquivo guardado como .corrupt)"
                )
            if falhas_pos:
                # Fora do nome final: sentinela/banco registram a falha
                # e a retomada (mesmo comando ou `retry`) baixa de novo
                # em vez de pular pelo arquivo existente sem tags/.lrc.
                guardado = final + ".incompleto"
                try:
                    os.replace(final, guardado)
                    detalhe = f"áudio guardado como {os.path.basename(guardado)}"
                except OSError as exc:
                    detalhe = f"não foi possível renomear o áudio ({exc})"
                raise DownloadError(
                    "; ".join(falhas_pos)
                    + f" ({detalhe}; rode de novo para retomar)"
                )
            result.success = True
            result.path = final
            result.quality = stream.quality
            result.file_format = result.file_format or (
                dolby_file_format(stream.codec) if is_dolby_codec(stream.codec)
                else ("FLAC" if ext == "flac" else "AAC")
            )
            result.bit_depth, result.sample_rate = bit_depth, rate
            actual_rank = QUALITY_BY_NAME.get((stream.quality or "").upper())
            fallback_detail = next(
                (why for _frm, _to, why in result.fallback_steps if why), ""
            )
            detail = f"; resposta da API: {fallback_detail}" if fallback_detail else ""
            if actual_rank is not None and actual_rank < requested_quality:
                chain = " → ".join([step[0] for step in result.fallback_steps] + [stream.quality])
                catalog_rank = album.max_quality_rank
                if catalog_rank is not None and actual_rank <= catalog_rank:
                    result.quality_reason = (
                        f"playback confirmou o limite do catálogo "
                        f"({QUALITY_MAP[catalog_rank]}); caminho efetivo: {chain}{detail}"
                    )
                else:
                    result.quality_reason = (
                        f"playback não entregou o tier solicitado; caminho efetivo: {chain}{detail}"
                    )
            elif result.fallback_steps:
                chain = " → ".join([step[0] for step in result.fallback_steps] + [stream.quality])
                result.quality_reason = f"Atmos indisponível; caminho efetivo: {chain}{detail}"
            elif (
                actual_rank is not None
                and album.max_quality_rank is not None
                and album.max_quality_rank < requested_quality
                and actual_rank >= requested_quality
            ):
                result.quality_reason = (
                    f"o playback entregou {stream.quality}, acima do limite "
                    f"{QUALITY_MAP[album.max_quality_rank]} informado pelo catálogo"
                )
            elif requested_quality >= 4 and bit_depth is not None and bit_depth < 24:
                result.quality_reason = (
                    f"o manifesto respondeu HI_RES_LOSSLESS, mas informou {bit_depth} bits"
                    + (f" e {rate / 1000:g} kHz" if rate else "")
                )
            real_quality = format_real_quality(stream.codec, bit_depth, rate) or stream.quality
            if self.db_path:
                # Linha do tempo p/ `duplicates --historico` (melhor esforço,
                # igual ao qobuz: nunca derruba o download).
                await asyncio.to_thread(
                    historico.registrar, self.db_path, track.id, track.isrc,
                    track.full_title, track.artist_names, result.file_format,
                    bit_depth or "", f"{rate / 1000:g}" if rate else "",
                    os.path.dirname(final),
                )
            # Quem fecha a árvore é o wrapper (finish_track_view): aqui
            # só registramos a qualidade entregue p/ o resumo. A forma é
            # a do qobuz -- qualidade no cabeçalho/resumo, não no └─.
            _ = real_quality
        except FATAL:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            result.error = str(exc) or type(exc).__name__
            ui.error(f"{label}: {result.error}")
            logger.debug("falha em %s", track.id, exc_info=True)
        finally:
            if mb_task is not None and not mb_task.done():
                mb_task.cancel()
            if rede_presa and sem_rede is not None:
                sem_rede.release()
            if pos_presa and sem_pos is not None:
                sem_pos.release()
            remove_quiet(tmp)
            remove_quiet(remux_tmp)
            if self.settings.delay:
                await self._sleep(self.settings.delay)
        return result

    @staticmethod
    def _variants(final_dir: str) -> tuple[str, str]:
        parent, leaf = os.path.split(final_dir.rstrip("/\\"))
        return os.path.join(parent, MARK_IN_PROGRESS + leaf), os.path.join(parent, MARK_INCOMPLETE + leaf)

    def _prepare_workdir(self, final_dir: str) -> str:
        progress_dir, incomplete = self._variants(final_dir)
        for old in (progress_dir, incomplete, final_dir):
            if os.path.isdir(old):
                if old != progress_dir:
                    os.replace(old, progress_dir)
                return progress_dir
        os.makedirs(progress_dir, exist_ok=True)
        return progress_dir

    def _finish_workdir(self, work: str, final_dir: str, ok: bool) -> str:
        _, incomplete = self._variants(final_dir)
        target = final_dir if ok else incomplete
        if os.path.isdir(target) and target != work:
            shutil.rmtree(target, ignore_errors=True)
        os.replace(work, target)
        return target

    def _print_summary(self, kind: str, title: str, result: AlbumResult,
                       elapsed: float | None = None) -> None:
        """Resumo final estruturado (``RESUMO DO ÁLBUM`` etc.).

        Desenho único do ultra-core 0.7 (``summary_downloads`` com
        seções estruturadas sobre ``Apresentacao``): caixa de até 72
        colunas, rótulos em accent, itens resumidos com falhas e
        puladas todas, qualidade/diagnóstico em frase única e decimais
        com vírgula -- nada de nota em texto livre cinza. O conteúdo de
        qualidade continua o do Tidal: alvo × entregue, fallback e
        motivo, sem inventar dado.
        """
        total = len(result.tracks)
        skipped = sum(1 for track in result.tracks if track.skipped)
        failed = result.failed
        downloaded = sum(1 for track in result.tracks if track.success and not track.skipped)
        lowered_tracks = [
            track for track in result.tracks
            if track.item_kind == "faixa" and track.success and not track.skipped
            and QUALITY_BY_NAME.get(track.quality, 9)
            < (track.requested_quality if track.requested_quality is not None else self.settings.quality)
        ]
        quality_diagnostics: dict[str, tuple[int, str]] = {}
        delivered_qualities: dict[str, int] = {}
        for track in result.tracks:
            if track.success and not track.skipped and track.quality_reason:
                group = self._quality_reason_group(track.quality_reason)
                count, example = quality_diagnostics.get(group, (0, track.quality_reason))
                quality_diagnostics[group] = (count + 1, example)
            if track.success and not track.skipped and track.item_kind == "faixa":
                delivered = format_real_quality("", track.bit_depth, track.sample_rate) or track.quality
                delivered_qualities[delivered] = delivered_qualities.get(delivered, 0) + 1
        compact_audio_items = len(delivered_qualities) == 1 and not failed and not skipped

        itens: list[ui.ItemResumo] = []
        for track in result.tracks:
            indice = (
                f"{track.item_index:02d}/{track.item_total:02d}"
                if track.item_index and track.item_total else ""
            )
            if track.skipped:
                itens.append(ui.ItemResumo(
                    track.title, status="pulada", indice=indice,
                    detalhe="já existente",
                ))
            elif track.success:
                if track.item_kind == "vídeo":
                    delivered = f"{track.quality or '?'} / {track.file_format or '?'}"
                    itens.append(ui.ItemResumo(
                        track.title, indice=indice, detalhe=delivered,
                    ))
                elif compact_audio_items:
                    # Qualidade uniforme vai na seção própria; item limpo.
                    itens.append(ui.ItemResumo(track.title, indice=indice))
                else:
                    delivered = format_real_quality("", track.bit_depth, track.sample_rate) or track.quality
                    requested = track.requested_quality if track.requested_quality is not None else self.settings.quality
                    wanted = QUALITY_LABELS.get(requested, QUALITY_MAP.get(requested, "?"))
                    actual_rank = QUALITY_BY_NAME.get((track.quality or "").upper())
                    same_quality = actual_rank == requested
                    if requested >= 4 and (track.bit_depth or 0) < 24:
                        same_quality = False
                    entregue = delivered.replace(".", ",")
                    detalhe = (
                        f"entregue {entregue}" if same_quality
                        else f"alvo {wanted} → entregue {entregue}"
                    )
                    itens.append(ui.ItemResumo(
                        track.title, indice=indice, detalhe=detalhe,
                    ))
            else:
                itens.append(ui.ItemResumo(
                    track.title, status="falha", indice=indice,
                    detalhe=track.error or "falhou",
                ))

        qualidade = ""
        if compact_audio_items:
            delivered, count = next(iter(delivered_qualities.items()))
            qualidade = (
                f"{delivered.replace('.', ',')} · {count} "
                f"{'faixa' if count == 1 else 'faixas'}"
            )
        elif delivered_qualities:
            qualidade = " · ".join(
                f"{qualidade_entregue.replace('.', ',')} ({count} "
                f"{'faixa' if count == 1 else 'faixas'})"
                for qualidade_entregue, count in delivered_qualities.items()
            )
        # Diagnóstico em frase única, sem repetir grupo + exemplo igual;
        # o ajuste automático entra na mesma frase.
        frases = []
        if lowered_tracks:
            frases.append(
                f"ajuste automático de qualidade em "
                f"{len(lowered_tracks)} faixa(s)"
            )
        for group, (count, example) in quality_diagnostics.items():
            frase = f"{count} {'faixa' if count == 1 else 'faixas'}: {group}"
            if example != group:
                frase += f" -- {example}"
            frases.append(frase)
        diagnostico = "; ".join(frases)

        rotulo = {
            "ÁLBUM": "DO ÁLBUM", "PLAYLIST": "DA PLAYLIST",
            "PLAYLIST IMPORTADA": "DA PLAYLIST IMPORTADA",
            "VÍDEO": "DO VÍDEO", "FAIXA": "DA FAIXA", "LOTE": "DO LOTE",
        }.get(kind, f"DO {kind}")
        total_bytes = sum(track.size_bytes for track in result.tracks) or None
        so_videos = bool(result.tracks) and all(
            track.item_kind == "vídeo" for track in result.tracks
        )
        ui.summary_downloads(
            rotulo, title, downloaded, total,
            existing=skipped, failed=failed,
            elapsed=elapsed, total_bytes=total_bytes,
            itens=itens,
            unidade_itens="vídeos" if so_videos else "faixas",
            qualidade=qualidade,
            diagnostico=diagnostico,
        )
        if self.settings.progress_json:
            emitir_progresso(
                "resumo", tipo=kind.lower(), titulo=title,
                baixadas=downloaded, total=total,
                ja_existentes=skipped, falhas=failed,
                bytes=total_bytes, tempo_s=round(elapsed, 3) if elapsed else None,
            )

    @staticmethod
    def _quality_reason_group(reason: str) -> str:
        lower = reason.lower()
        if lower.startswith("playback confirmou o limite do catálogo"):
            return "limite informado pelo catálogo confirmado pelo playback"
        if lower.startswith("playback não entregou o tier solicitado"):
            return "playback devolveu qualidade abaixo da solicitada"
        if lower.startswith("atmos indisponível"):
            return "Dolby Atmos indisponível; foi usado fallback"
        if lower.startswith("o manifesto respondeu"):
            return "manifesto informou profundidade menor que a esperada"
        return reason


    def _motivo_pular_album(self, album: Album) -> str:
        """Motivo p/ pular o álbum pelos filtros de seleção, ou "".

        ``--albums-only``, ``--since``/``--before`` e ``--filter-label``
        conferidos no álbum inteiro (a listagem do artista já filtra
        antes, mas URL direta de álbum também respeita). Blacklist é
        por título de lançamento/faixa e mora em quem lista os itens.
        """
        st = self.settings
        if st.albums_only and selecao.albums_only_descarta(album):
            return "single/EP/VA (--albums-only)"
        if not selecao.album_no_intervalo(album, st):
            return (
                f"lançamento de {album.release_date} fora do intervalo "
                f"({st.since_date or '...'} a {st.before_date or '...'})"
            )
        if st.filter_label and not selecao.gravadora_casa(album.label, st.filter_label):
            return f"gravadora {album.label or '?'} fora do filtro ({st.filter_label})"
        return ""

    async def _numero_continuo(self, track: Track, album: Album) -> Optional[int]:
        """Posição 1..N da faixa no álbum (``--continuous-track-numbers``).

        Só em multi-disco; sem a lista de faixas do álbum não dá para
        saber o deslocamento dos discos anteriores, então busca (com
        cache) em vez de inventar número.
        """
        if not self.settings.continuous_track_numbers:
            return None
        if album.number_of_volumes <= 1:
            return None
        faixas = self._album_tracks_cache.get(album.id)
        if faixas is None:
            try:
                faixas = await self.api.get_album_tracks(album.id)
            except Exception:
                return None
            self._album_tracks_cache[album.id] = faixas
        for indice, item in enumerate(faixas, start=1):
            if item.id == track.id:
                return indice
        return None

    async def download_album(
        self,
        album_id: Any,
        *,
        only_track_ids: Optional[set[str]] = None,
        force_album_dir: Optional[str] = None,
        suppress_header: bool = False,
        suppress_summary: bool = False,
    ) -> AlbumResult:
        """Baixa um álbum inteiro -- ou, no `retry`, só as faixas pedidas.

        Os parâmetros do `retry` espelham os atributos homônimos do
        downloader do qobuz-dl-ultra (`force_album_dir`, `only_track_ids`,
        `suppress_album_summary` + o `suppress_header` da chamada): grava na
        pasta que já existe (não na recalculada pelo folder_format), mexe só
        nas faixas de `only_track_ids`, não consulta o banco de "já baixado"
        (o álbum consta lá justamente por ter sido baixado antes) e deixa
        cabeçalho/resumo para quem chamou (`retry_missing`).

        Persistência das falhas: a sentinela (`.streamrip.json`) é gravada
        também quando o álbum fica parcial -- com o `success` REAL de cada
        faixa e o `error` de quem falhou -- e já antes de baixar (tudo
        pendente), para um Ctrl+C/morte do processo não apagar o rastro.
        É dela que o comando `retry` descobre o que falta, como o qobuz
        descobre pelo `.report.json`. O banco de dedup continua só para
        álbum completo: parcial não entra, senão o `dl` pularia o resto.
        """
        album, tracks, videos = await self.api.get_album_with_items(album_id)
        self._album_cache[album.id] = album
        result = AlbumResult(album.id, album.full_title, album.album_artist)
        album_quality = effective_quality(album, self.settings.quality)
        album_atmos = (
            is_dolby_atmos(album.audio_quality, album.audio_modes, album.media_metadata_tags)
            or any(
                is_dolby_atmos(track.audio_quality, track.audio_modes, track.media_metadata_tags)
                for track in tracks
            )
        )
        atmos_folder = ("ATMOS", None, "") if album_atmos else None
        final_dir = force_album_dir or self.album_folder(album, quality_override=atmos_folder)
        result.folder = final_dir
        retry_mode = only_track_ids is not None
        # Posição 1..N de cada faixa (numeração contínua), calculada
        # antes de qualquer filtro p/ faixa pulada não renumerar o álbum.
        posicoes = {
            track.id: indice
            for indice, track in enumerate(
                sorted(tracks, key=lambda t: (t.volume_number, t.track_number)),
                start=1,
            )
        }
        if not retry_mode:
            # Filtros de seleção (--albums-only/--since/--before/
            # --filter-label/blacklist do título): pular sem baixar e
            # sem contar como falha, igual ao qobuz. O retry ignora:
            # quem pede a faixa pelo id já decidiu.
            motivo = self._motivo_pular_album(album)
            if not motivo and selecao.na_blacklist(album.title, album.version, self._blacklist):
                motivo = "título na blacklist"
            if motivo:
                ui.skip(
                    f"Pulando: {album.album_artist} - {album.full_title} ({motivo})"
                )
                result.skipped = True
                total = len(tracks) + len(videos) or album.number_of_tracks
                _emitir_concluido(
                    result, pasta=final_dir, tipo="album",
                    tipo_lancamento=album.release_type, titulo=album.full_title,
                    artista=album.album_artist, item_id=album.id,
                    url=_url_tidal("album", album.id, album.url), completo=True,
                    resumo={"total": total, "concluidas": total, "puladas": total,
                            "falhas": 0, "pendentes": 0},
                )
                return result
            if self._blacklist:
                # Faixa/vídeo na blacklist sai da lista (e da sentinela):
                # não é falha nem pendência. A posição original fica
                # guardada p/ a numeração contínua não renumerar o álbum.
                mantidas = []
                for track in tracks:
                    if selecao.na_blacklist(track.title, track.version, self._blacklist):
                        ui.skip(f"Blacklist: pulando {track.full_title}")
                    else:
                        mantidas.append(track)
                tracks = mantidas
                videos = [
                    v for v in videos
                    if not selecao.na_blacklist(v.title, v.version, self._blacklist)
                ]
        if self.db_path and not retry_mode:
            prev = await dbm.a_is_downloaded(self.db_path, album.id, "album", album_quality)
            if prev is not None:
                ui.skip(
                    f"Pulando: {album.album_artist} - {album.full_title} "
                    f"(já existe: {prev or 'sem caminho'})"
                )
                result.skipped = True
                total = len(tracks) + len(videos) or album.number_of_tracks
                _emitir_concluido(
                    result, pasta=final_dir, tipo="album",
                    tipo_lancamento=album.release_type, titulo=album.full_title,
                    artista=album.album_artist, item_id=album.id,
                    url=_url_tidal("album", album.id, album.url), completo=True,
                    resumo={"total": total, "concluidas": total, "puladas": total,
                            "falhas": 0, "pendentes": 0},
                )
                return result

        # Itens do álbum na ordem da sentinela (faixas, depois vídeos) e o
        # que a sentinela anterior já sabia deles (retomada/retry).
        # Número com zero à esquerda ("03"), como o `numero` do report do
        # qobuz -- é o rótulo que o `retry` mostra ("03. Giorgio (baixada)").
        itens: list[tuple[str, Any, str]] = [
            ("faixa", track, str(track.track_number or index).zfill(2))
            for index, track in enumerate(tracks, start=1)
        ] + [
            ("vídeo", video, str(index).zfill(2))
            for index, video in enumerate(videos, start=1)
        ]
        anteriores = await asyncio.to_thread(self._sentinel_tracks, final_dir)

        def selecionado(kind: str, item: Any) -> bool:
            return only_track_ids is None or str(item.id) in only_track_ids

        multi = album.number_of_volumes > 1
        total_items = sum(1 for kind, item, _n in itens if selecionado(kind, item))
        mode = self._configure_mode(total_items)

        # Qualidade alvo no cabeçalho, forma do qobuz (uma linha QUALIDADE);
        # a entregue por faixa vai no resumo. Sem sondar o playback antes:
        # isso duplicaria chamadas -- o dado é o alvo configurado/Atmos.
        qualidade_label = (
            "Dolby Atmos" if album_atmos
            else QUALITY_LABELS.get(self.settings.quality, "?")
        )
        if not suppress_header:
            # Cabeçalho completo do qobuz: tipo/gravadora/duração/destino
            # e discos na linha de faixas. Sem gênero: o modelo não o
            # captura (não inventar campo de API).
            faixas_label = str(len(tracks) or album.number_of_tracks)
            if album.number_of_volumes > 1:
                faixas_label += f" · {album.number_of_volumes} discos"
            duracao_album = album.duration or sum(t.duration or 0 for t in tracks)
            header_rows = [
                ("Título", album.full_title),
                ("Artista", album.album_artist),
                ("Tipo", rotulo_tipo_lancamento(album.release_type)),
                ("Ano", str(album.year) if album.release_date else ""),
                ("Gravadora", album.label),
                ("Faixas", faixas_label),
            ]
            if videos:
                header_rows.append(("Vídeos", str(len(videos))))
            header_rows += [
                ("Duração", ui.format_clock(duracao_album)),
                ("Qualidade", qualidade_label),
                ("Modo", mode),
                ("Destino", rotulo_destino(final_dir, self.settings.directory)),
            ]
            cabecalho_download("ÁLBUM", header_rows)
        events.lancamento_iniciado(
            final_dir, "album", album.full_title, album.album_artist,
            album.id, total_items,
        )

        if not tracks and not videos:
            ui.warn("Álbum sem faixas disponíveis.")
            _emitir_concluido(
                result, pasta=final_dir, tipo="album",
                tipo_lancamento=album.release_type, titulo=album.full_title,
                artista=album.album_artist, item_id=album.id,
                url=_url_tidal("album", album.id, album.url), completo=False,
            )
            return result

        if self.settings.check_storage and not retry_mode:
            # --check-storage: estimativa conservadora antes de começar;
            # não caber pula o álbum com erro (não é falha de faixa).
            from tidal_dl import armazenamento

            estimativa = armazenamento.estimativa_album(tracks, album_quality)
            if estimativa:
                try:
                    armazenamento.ensure_free_space(
                        self.settings.directory, estimativa
                    )
                except armazenamento.InsufficientStorageError as exc:
                    ui.error(str(exc))
                    _emitir_concluido(
                        result, pasta=final_dir, tipo="album",
                        tipo_lancamento=album.release_type,
                        titulo=album.full_title, artista=album.album_artist,
                        item_id=album.id,
                        url=_url_tidal("album", album.id, album.url),
                        completo=False,
                    )
                    return result
        work = await asyncio.to_thread(self._prepare_workdir, final_dir)
        # Sentinela "tudo pendente" antes de baixar: se o processo morrer no
        # meio, a pasta [INCOMPLETE] continua dizendo o que falta (o `retry`
        # acha); no fim ela é regravada com o resultado real de cada faixa.
        await self._write_album_sentinel(
            album,
            self._merged_results(itens, {}, anteriores, selecionado),
            work,
        )
        # Arquivos auxiliares iguais aos do qobuz (lote 4): Tracklist.txt
        # e .report.json nascem na pasta de trabalho e acompanham o rename
        # p/ a pasta final/[INCOMPLETE]; o report.html sai a cada atualização.
        self._gerar_tracklist(album, tracks, work)
        fmt_alvo, depth_alvo, rate_alvo = quality_fields(
            album.audio_quality, self.settings.quality,
            album.audio_modes, album.media_metadata_tags,
        )
        try:
            await postprocess.init_report(
                work,
                tipo="album",
                titulo=album.full_title,
                artista=album.album_artist,
                tipo_lancamento=album.release_type,
                item_id=str(album.id),
                extra={
                    "rotulo": album.label or "",
                    "genero": "",
                    "upc": album.upc or "",
                    "url": _url_tidal("album", album.id, album.url),
                },
                qualidade={
                    "formato": fmt_alvo,
                    "bit_depth": depth_alvo,
                    "sampling_rate": rate_alvo,
                },
                faixas_previstas=[
                    {
                        "numero": str(track.track_number or indice).zfill(2),
                        "id": track.id,
                        "titulo": track.full_title,
                        "artista": track.artist_names,
                        "artista_album": album.album_artist,
                        "tipo_lancamento": album.release_type,
                        "isrc": track.isrc or "",
                        "compositor": "",
                    }
                    for indice, track in enumerate(tracks, start=1)
                ],
            )
        except Exception:
            logger.debug("Falha ao iniciar o relatório", exc_info=True)
        cover, cover_source = await self._capa_com_origem(
            album, self.settings.embedded_art_size, faixas=tracks
        )
        if self.settings.save_cover_file:
            # Apple serve embutida e solta (maior que couber, como no
            # qobuz); Tidal respeita saved_art_size.
            cover_sol = (
                cover if cover_source == COVER_SOURCE_APPLE
                else await self._cover(album, self.settings.saved_art_size)
            )
            if cover_sol:
                with open(os.path.join(work, "cover.jpg"), "wb") as fh:
                    fh.write(cover_sol)
                ui.ok(f"Capa salva   cover.jpg · {cover_source or 'Tidal'}")
        total = len(tracks)
        video_dir = self.album_video_folder(album)
        jobs = []
        job_keys: list[tuple[str, str]] = []
        # TRACKTOTAL é por disco (igual ao qobuz); com
        # continuous_track_numbers o TRACKNUMBER segue 1..N no álbum todo
        # e o total vira o do álbum. DISCNUMBER/DISCTOTAL não mudam.
        total_por_disco: dict[int, int] = {}
        for track in tracks:
            disco = track.volume_number or 1
            total_por_disco[disco] = total_por_disco.get(disco, 0) + 1
        continua = bool(getattr(self.settings, "continuous_track_numbers", False))
        for index, track in enumerate(tracks, start=1):
            if not selecionado("faixa", track):
                continue
            base = self.track_basename(track, album, multi_disc=multi)
            sub = self._pasta_faixa(work, track, multi)
            jobs.append(self._download_one_com_report(
                track, album, sub, base, cover=cover, total_tracks=total,
                numero_tag=index if continua else None,
                total_tag=total if continua else total_por_disco.get(
                    track.volume_number or 1, total
                ),
                label=track.full_title, requested_quality=album_quality,
                # Índice só com o número da faixa, como o qobuz ([01]).
                indice=ui.format_index(
                    track.track_number or index, None,
                    track.volume_number, album.number_of_volumes,
                ),
                titulo=track.full_title, cover_source=cover_source,
                numero_continuo=(
                    posicoes.get(track.id)
                    if multi and self.settings.continuous_track_numbers
                    else None
                ),
                report_pasta=work, numero=track.track_number or index,
            ))
            job_keys.append(("faixa", str(track.id)))
        for index, video in enumerate(videos, start=1):
            if not selecionado("vídeo", video):
                continue
            jobs.append(self._download_video_one(
                video, video_dir, album=album, cover=cover,
                label=video.full_title,
                indice=ui.format_index(index, len(videos), playlist=True),
            ))
            job_keys.append(("vídeo", str(video.id)))
        inicio_album = time.monotonic()
        try:
            with progress.sigint_guard():
                feitos = await self._rodar_jobs(jobs)
        except BaseException:
            progress.abort_event.set()
            await asyncio.to_thread(self._finish_workdir, work, final_dir, False)
            for root, _dirs, files in os.walk(os.path.dirname(work)):
                for filename in files:
                    if filename.startswith(TMP_PREFIX):
                        remove_quiet(os.path.join(root, filename))
            if os.path.isdir(self._video_root()):
                for root, _dirs, files in os.walk(self._video_root()):
                    for filename in files:
                        if filename.startswith(TMP_PREFIX):
                            remove_quiet(os.path.join(root, filename))
            raise

        for feito in feitos:
            if feito.path.startswith(work):
                feito.path = final_dir + feito.path[len(work):]
        result.tracks = self._merged_results(
            itens, dict(zip(job_keys, feitos)), anteriores, selecionado
        )
        # .missing.txt por faixa que não baixou (e remoção da que baixou
        # agora, no retry), igual ao qobuz. Na pasta de trabalho: o
        # marcador acompanha a renomeação p/ [INCOMPLETE]/final.
        for track, feito in zip(tracks, result.tracks[:len(tracks)]):
            if feito.success:
                remover_missing_placeholder(work, track)
            else:
                criar_missing_placeholder(
                    track, work,
                    feito.error or "Faixa indisponível para streaming na conta/região.",
                    album.number_of_volumes,
                )
        ok = bool(result.tracks) and result.failed == 0
        target_dir = final_dir
        if ok and not force_album_dir:
            real_track = next((track for track in result.tracks if track.success and not track.skipped
                               and track.bit_depth and track.file_format not in ("EAC3", "AC4")), None)
            if real_track is not None:
                corrected = self.album_folder(album, quality_override=("FLAC", real_track.bit_depth,
                                                                        f"{real_track.sample_rate / 1000:g}" if real_track.sample_rate else ""))
                if corrected != final_dir:
                    target_dir = corrected
        final = await asyncio.to_thread(self._finish_workdir, work, target_dir, ok)
        result.folder = final
        if final != final_dir:
            for track in result.tracks:
                if track.path.startswith(final_dir):
                    track.path = final + track.path[len(final_dir):]
        for track in result.tracks:
            if track.path.startswith(work):
                track.path = final + track.path[len(work):]
        for index, track in enumerate(result.tracks[:len(tracks)], start=1):
            track.item_kind, track.item_index, track.item_total = "faixa", index, len(tracks)
        for index, video_result in enumerate(result.tracks[len(tracks):], start=1):
            video_result.item_kind, video_result.item_index, video_result.item_total = "vídeo", index, len(videos)
        # Fecha os auxiliares na pasta final (lote 4): letras no booklet,
        # .report.json/report.html finalizados e a linha no
        # collection_index.jsonl ao lado do banco, como no qobuz.
        self._anexar_letras_tracklist(album, final)
        try:
            await postprocess.finalize_report(final, completo=ok)
            if self.db_path:
                primeira = next(
                    (t for t in result.tracks if t.file_format), None
                )
                postprocess.generate_index_entry(
                    self.db_path,
                    str(album.id),
                    album.full_title,
                    album.album_artist,
                    final,
                    primeira.file_format if primeira else fmt_alvo,
                    primeira.bit_depth if primeira else depth_alvo,
                    (primeira.sample_rate / 1000
                     if primeira and primeira.sample_rate else rate_alvo),
                    album.release_date,
                    _url_tidal("album", album.id, album.url),
                )
        except Exception:
            logger.debug("Falha ao fechar os arquivos auxiliares", exc_info=True)
        if not suppress_summary:
            self._print_summary(
                "ÁLBUM", album.full_title, result,
                elapsed=time.monotonic() - inicio_album,
            )
        await self._record_album(album, result, final, complete=ok)
        if not ok and not suppress_summary:
            ui.warn(
                f"{result.failed} faixa(s) falharam: pasta marcada como [INCOMPLETE]. "
                "Rode o mesmo comando de novo para retomar, ou `tidal-dl retry` "
                "para repetir só as pendentes."
            )
        _emitir_concluido(
            result, pasta=final, tipo="album",
            tipo_lancamento=album.release_type, titulo=album.full_title,
            artista=album.album_artist, item_id=album.id,
            url=_url_tidal("album", album.id, album.url), completo=ok,
        )
        return result

    def _sentinel_tracks(self, final_dir: str) -> dict[tuple[str, str], dict]:
        """Faixas da sentinela que já existe (pasta final/[INCOMPLETE]/[IN PROGRESS]).

        Chave ``(kind, id)`` com kind ``faixa``/``vídeo`` (sentinela antiga,
        sem kind, é faixa). Só vale sentinela do próprio Tidal: numa
        biblioteca mista, a do qobuz não diz nada sobre este álbum.
        """
        progress_dir, incomplete = self._variants(final_dir)
        for pasta in (incomplete, progress_dir, final_dir):
            payload = sentinel.read_sentinel(pasta)
            if not payload or payload.get("source") != "tidal":
                continue
            faixas: dict[tuple[str, str], dict] = {}
            for faixa in payload.get("tracks") or []:
                if not isinstance(faixa, dict) or faixa.get("id") is None:
                    continue
                kind = "vídeo" if faixa.get("kind") == "video" else "faixa"
                faixas[(kind, str(faixa["id"]))] = faixa
            return faixas
        return {}

    @staticmethod
    def _merged_results(
        itens: list[tuple[str, Any, str]],
        feitos: dict[tuple[str, str], TrackResult],
        anteriores: dict[tuple[str, str], dict],
        selecionado: Callable[[str, Any], bool],
    ) -> list[TrackResult]:
        """Resultado de TODOS os itens: o que baixou agora + o que já estava.

        Quem não foi tentado nesta rodada (retry) mantém o estado da
        sentinela anterior -- sucesso continua sucesso (pulada), pendência
        continua pendência com o erro anterior. Quem foi tentado e ainda
        não tem resultado (sentinela pré-download) entra pendente.
        """
        resultados: list[TrackResult] = []
        totais = {
            "faixa": sum(1 for kind, _i, _n in itens if kind == "faixa"),
            "vídeo": sum(1 for kind, _i, _n in itens if kind == "vídeo"),
        }
        indices = {"faixa": 0, "vídeo": 0}
        for kind, item, numero in itens:
            indices[kind] += 1
            feito = feitos.get((kind, str(item.id)))
            if feito is None:
                anterior = anteriores.get((kind, str(item.id)), {})
                sucesso = bool(anterior.get("success")) and not selecionado(kind, item)
                feito = TrackResult(
                    item.id,
                    item.full_title,
                    success=sucesso,
                    skipped=sucesso,
                    path=str(anterior.get("path") or "") if sucesso else "",
                    error="" if sucesso else str(anterior.get("error") or ""),
                )
            feito.item_kind = kind
            feito.item_index = indices[kind]
            feito.item_total = totais[kind]
            feito.number = numero
            resultados.append(feito)
        return resultados

    async def _write_album_sentinel(
        self, album: Album, results: list[TrackResult], folder: str
    ) -> None:
        """Grava a sentinela do álbum (completa ou parcial) em ``folder``.

        Só faixas: vídeo mora em outra pasta (``Videos/``) e o
        ``validate_folder`` conta arquivos de áudio NESTA pasta -- vídeo na
        sentinela marcaria todo álbum com vídeo como parcial para sempre.
        Vídeo que falhou se retoma rodando o `dl` de novo, como antes (o
        `retry` do qobuz também é só de faixas).
        """
        if not self.settings.write_sentinel:
            return
        faixas = [track for track in results if track.item_kind == "faixa"]
        ranks = [QUALITY_BY_NAME.get(track.quality, self.settings.quality) for track in faixas if track.quality]
        quality = min(ranks) if ranks else self.settings.quality
        first = next((track for track in faixas if track.file_format), None)
        payload = sentinel.build_payload(
            "tidal", album.id, album.full_title, album.album_artist,
            album.number_of_tracks or len(faixas),
            [
                {
                    "id": str(track.track_id),
                    "title": track.title,
                    "success": track.success,
                    # Caminho relativo à pasta do álbum (com a subpasta
                    # de disco), igual ao qobuz -- basename perdia o CD 01/.
                    "path": (
                        os.path.relpath(track.path, folder) if track.path else None
                    ),
                    "kind": "track",
                    "number": track.number,
                    **({"error": track.error} if track.error else {}),
                }
                for track in faixas
            ],
            release_date=album.release_date,
            quality={"tier": QUALITY_MAP.get(quality), "format": first.file_format if first else "",
                     "bit_depth": first.bit_depth if first else None,
                     # Taxa em kHz (96, 44.1), como a sentinela do qobuz.
                     "sampling_rate": (
                         int(first.sample_rate / 1000)
                         if first and first.sample_rate
                         and float(first.sample_rate / 1000).is_integer()
                         else (first.sample_rate / 1000
                               if first and first.sample_rate else None)
                     )},
        )
        await asyncio.to_thread(sentinel.write_sentinel, folder, payload)

    async def _record_album(
        self, album: Album, result: AlbumResult, final: str, *, complete: bool = True
    ) -> None:
        """Sentinela sempre (é o rastro do `retry`); banco só se completo."""
        await self._write_album_sentinel(album, result.tracks, final)
        if complete and self.db_path:
            ranks = [QUALITY_BY_NAME.get(track.quality, self.settings.quality) for track in result.tracks if track.quality]
            quality = min(ranks) if ranks else self.settings.quality
            first = next((track for track in result.tracks if track.file_format), None)
            await dbm.a_mark_downloaded(self.db_path, album.id, "album", quality=quality, saved_path=final,
                                        file_format=first.file_format if first else "",
                                        bit_depth=first.bit_depth if first else None,
                                        artist=album.album_artist, album=album.full_title,
                                        release_date=album.release_date)

    async def download_track(self, track_id: Any) -> AlbumResult:
        track = await self.api.get_track(track_id)
        album = await self._album_for(track)
        result = AlbumResult(track.album_id, album.full_title, album.album_artist)
        # Filtros de seleção valem p/ a faixa avulsa também (data,
        # gravadora, blacklist) -- menos --albums-only, que é sobre a
        # lista de lançamentos: quem pede a faixa pelo link já decidiu.
        motivo = ""
        if not selecao.album_no_intervalo(album, self.settings):
            motivo = f"lançamento de {album.release_date} fora do intervalo"
        elif self.settings.filter_label and not selecao.gravadora_casa(
            album.label, self.settings.filter_label
        ):
            motivo = f"gravadora fora do filtro ({self.settings.filter_label})"
        elif selecao.na_blacklist(track.title, track.version, self._blacklist) or (
            selecao.na_blacklist(album.title, album.version, self._blacklist)
        ):
            motivo = "título na blacklist"
        if motivo:
            ui.skip(f"Pulando: {track.artist_names} - {track.full_title} ({motivo})")
            result.skipped = True
            result.folder = self.album_folder(album)
            _emitir_concluido(
                result, pasta=result.folder, tipo="track",
                tipo_lancamento=album.release_type, titulo=track.full_title,
                artista=track.artist_names, item_id=track.id,
                url=_url_tidal("track", track.id, track.url), completo=True,
                resumo={"total": 1, "concluidas": 1, "puladas": 1,
                        "falhas": 0, "pendentes": 0},
            )
            return result
        track_quality = effective_quality(album, self.settings.quality)
        if self.db_path:
            previous = await dbm.a_is_downloaded(self.db_path, track.id, "track", track_quality)
            if previous:
                ui.skip(
                    f"Pulando: {track.artist_names} - {track.full_title} "
                    f"(já existe: {previous})"
                )
                result.skipped = True
                pasta = self.album_folder(album)
                result.folder = pasta
                _emitir_concluido(
                    result, pasta=pasta, tipo="track",
                    tipo_lancamento=album.release_type, titulo=track.full_title,
                    artista=track.artist_names, item_id=track.id,
                    url=_url_tidal("track", track.id, track.url), completo=True,
                    resumo={"total": 1, "concluidas": 1, "puladas": 1,
                            "falhas": 0, "pendentes": 0},
                )
                return result
        track_atmos = (is_dolby_atmos(track.audio_quality, track.audio_modes, track.media_metadata_tags)
                       or is_dolby_atmos(album.audio_quality, album.audio_modes, album.media_metadata_tags))
        atmos_folder = (
            ("ATMOS", None, "")
            if track_atmos else None
        )
        folder = self.album_folder(album, quality_override=atmos_folder)
        result.folder = folder
        multi = album.number_of_volumes > 1
        mode = self._configure_mode(1)
        qualidade_label = (
            "Dolby Atmos" if track_atmos
            else QUALITY_LABELS.get(self.settings.quality, "?")
        )
        # Cabeçalho completo do qobuz: posição no álbum, duração,
        # gravadora e ISRC (só o que o modelo traz).
        if track.track_number and album.number_of_tracks:
            faixa_label = f"{track.track_number} de {album.number_of_tracks}"
        else:
            faixa_label = str(track.track_number) if track.track_number else ""
        cabecalho_download("FAIXA", [
            ("Título", track.full_title),
            ("Artista", track.artist_names),
            ("Álbum", album.full_title),
            ("Faixa", faixa_label),
            ("Ano", str(album.year) if album.release_date else ""),
            ("Duração", ui.format_clock(track.duration)),
            ("Gravadora", album.label),
            ("ISRC", track.isrc),
            ("Qualidade", qualidade_label),
            ("Modo", mode),
            ("Destino", rotulo_destino(folder, self.settings.directory)),
        ])
        events.lancamento_iniciado(
            folder, "track", track.full_title, track.artist_names, track.id, 1
        )

        sub = self._pasta_faixa(folder, track, multi)
        base = self.track_basename(track, album, multi_disc=multi)
        cover, cover_source = await self._capa_com_origem(
            album, self.settings.embedded_art_size, track=track
        )
        # cover.jpg solta também na faixa avulsa (save_cover_file), como
        # no álbum: na raiz da pasta do álbum; Apple serve a maior que
        # couber, Tidal respeita saved_art_size.
        if self.settings.save_cover_file:
            cover_sol = (
                cover if cover_source == COVER_SOURCE_APPLE
                else await self._cover(album, self.settings.saved_art_size)
            )
            destino_capa = os.path.join(folder, "cover.jpg")
            if cover_sol and not os.path.exists(destino_capa):
                os.makedirs(folder, exist_ok=True)
                with open(destino_capa, "wb") as fh:
                    fh.write(cover_sol)
        inicio = time.monotonic()
        with progress.sigint_guard():
            single = await self._download_one_com_report(
                track, album, sub, base, cover=cover,
                total_tracks=album.number_of_tracks,
                label=track.full_title, requested_quality=track_quality,
                indice=ui.format_index(
                    track.track_number, None,
                    track.volume_number, album.number_of_volumes,
                ),
                titulo=track.full_title, cover_source=cover_source,
                numero_continuo=await self._numero_continuo(track, album),
                report_pasta=folder, numero=track.track_number or 1,
                tipo_default="faixa", titulo_default=album.full_title,
            )
        try:
            await postprocess.finalize_report(folder, completo=single.success)
        except Exception:
            logger.debug("Falha ao finalizar o relatório", exc_info=True)
        result.tracks = [single]
        if single.success:
            remover_missing_placeholder(folder, track)
        else:
            criar_missing_placeholder(
                track, folder,
                single.error or "Faixa indisponível para streaming na conta/região.",
                album.number_of_volumes,
            )
        self._print_summary(
            "FAIXA", track.full_title, result,
            elapsed=time.monotonic() - inicio,
        )
        single.item_kind, single.item_index, single.item_total = "faixa", 1, 1
        if single.success and not single.skipped and self.db_path:
            await dbm.a_mark_downloaded(self.db_path, track.id, "track",
                                        quality=QUALITY_BY_NAME.get(single.quality, self.settings.quality),
                                        saved_path=single.path, file_format=single.file_format,
                                        bit_depth=single.bit_depth, artist=track.artist_names,
                                        album=album.full_title, title=track.full_title,
                                        release_date=album.release_date)
        _emitir_concluido(
            result, pasta=folder, tipo="track",
            tipo_lancamento=album.release_type, titulo=track.full_title,
            artista=track.artist_names, item_id=track.id,
            url=_url_tidal("track", track.id, track.url),
            completo=single.success,
        )
        return result

    @staticmethod
    def escrever_m3u8(folder: str, title: str, entradas: list[tuple[Track, str]]) -> str:
        """Grava ``<pasta>/<nome>.m3u8`` na ordem dada; devolve o caminho.

        Igual ao qobuz: só ".m3u8", com "#EXTINF" por faixa e caminho
        relativo à pasta da playlist (link p/ arquivo de álbum vira
        ``../...``, como no ``make_m3u`` de lá).
        """
        os.makedirs(folder, exist_ok=True)
        caminho = os.path.join(folder, sanitize_component(title) + ".m3u8")
        linhas = ["#EXTM3U"]
        for item, path in entradas:
            duracao = int(item.duration or 0)
            # Formato único: "#EXTINF:{dur}, {artista} - {titulo}" com o
            # 🅴 do TITLE quando explícita, e newline no fim do arquivo.
            titulo = item.full_title
            if item.explicit and "🅴" not in titulo:
                titulo = f"{titulo} 🅴"
            linhas.append(f"#EXTINF:{duracao}, {item.artist_names} - {titulo}")
            linhas.append(os.path.relpath(path, folder))
        with open(caminho, "w", encoding="utf-8") as fh:
            fh.write("\n".join(linhas) + "\n")
        return caminho

    async def download_playlist_tracks(
        self,
        title: str,
        tracks: list[Track],
        folder: str,
        *,
        creator: str = "",
        header_kind: str = "PLAYLIST",
        header_rows: Optional[list[tuple[str, str]]] = None,
        indices: Optional[list[int]] = None,
        total_indice: Optional[int] = None,
        ordem_m3u: Optional[list[Track]] = None,
        caminhos_existentes: Optional[dict[int, str]] = None,
        write_m3u: bool = True,
        aplicar_filtros: bool = False,
        como_albuns: Optional[bool] = None,
    ) -> AlbumResult:
        """Baixa ``tracks`` para a pasta da playlist (núcleo comum).

        Usado por ``dl`` de playlist, ``import-playlist`` e
        ``sync-playlist`` -- mesma árvore sequencial/paralela, mesmo nome
        "artista - título" sem índice e mesmo resumo em caixa. No sync,
        ``tracks`` é só o que falta: ``indices``/``total_indice`` mantêm
        a posição na playlist remota e ``ordem_m3u`` +
        ``caminhos_existentes`` fazem o .m3u8 sair completo, na ordem
        remota, incluindo o que já estava no disco (tag, sem tag
        reconhecido ou link).
        """
        if aplicar_filtros:
            # dl de playlist: blacklist/data/gravadora/albums-only
            # filtram a lista (sync/import não: a lista deles já é a
            # decisão -- quem sincroniza quer a playlist inteira).
            mantidas: list[Track] = []
            for item in tracks:
                if selecao.na_blacklist(item.title, item.version, self._blacklist):
                    ui.skip(f"Blacklist: pulando {item.full_title}")
                    continue
                album_item = await self._album_for(item)
                motivo = self._motivo_pular_album(album_item)
                if motivo:
                    ui.skip(f"Pulando: {item.full_title} ({motivo})")
                    continue
                mantidas.append(item)
            tracks = mantidas
        if como_albuns is None:
            como_albuns = self.settings.playlist_as_albums
        result = AlbumResult(title, title, creator)
        result.folder = folder
        mode = self._configure_mode(len(tracks))
        # ``header_rows`` são as linhas do meio (sync/import); Título,
        # Qualidade e Modo são sempre do núcleo comum.
        meio = list(header_rows) if header_rows is not None else [
            ("Criador", creator or "?"),
            ("Faixas", str(len(tracks))),
        ]
        # Duração (soma das faixas que vão baixar) e destino, como no
        # cabeçalho de playlist do qobuz; sync/import já trazem Destino.
        rotulos = {rotulo for rotulo, _v in meio}
        if "Duração" not in rotulos:
            meio.append((
                "Duração",
                ui.format_clock(sum(t.duration or 0 for t in tracks)),
            ))
        cabecalho_download(header_kind, [
            ("Título", title),
            *meio,
            ("Qualidade", QUALITY_LABELS.get(self.settings.quality, "?")),
            ("Modo", mode),
            *([] if "Destino" in rotulos else [
                ("Destino", rotulo_destino(folder, self.settings.directory)),
            ]),
        ])
        events.lancamento_iniciado(
            folder, "playlist", title, creator, title, len(tracks)
        )
        os.makedirs(folder, exist_ok=True)
        posicoes = indices or list(range(1, len(tracks) + 1))
        total = total_indice or len(tracks)

        async def one(index: int, item: Track) -> TrackResult:
            album = await self._album_for(item)
            cover, cover_source = await self._capa_com_origem(
                album, self.settings.embedded_art_size, track=item
            )
            titulo = f"{item.artist_names} - {item.full_title}"
            if como_albuns:
                # --playlist-as-albums: a faixa mora na pasta do álbum
                # (com subpasta de disco), nomeada pelo track_format; o
                # .m3u8 da playlist aponta p/ lá (../), igual ao qobuz.
                pasta_album = self.album_folder(album)
                multi = album.number_of_volumes > 1
                destino = self._pasta_faixa(pasta_album, item, multi)
                base = self.track_basename(item, album, multi_disc=multi)
                if self.settings.save_cover_file:
                    destino_capa = os.path.join(pasta_album, "cover.jpg")
                    if not os.path.exists(destino_capa):
                        cover_sol = (
                            cover if cover_source == COVER_SOURCE_APPLE
                            else await self._cover(
                                album, self.settings.saved_art_size
                            )
                        )
                        if cover_sol:
                            os.makedirs(pasta_album, exist_ok=True)
                            with open(destino_capa, "wb") as fh:
                                fh.write(cover_sol)
            else:
                # Igual ao qobuz: "artista - título", SEM índice numérico.
                destino = folder
                base = nome_faixa_playlist({
                    "artist": item.artist_names, "track_artist": item.artist_names,
                    "track_title": item.full_title, "track_title_base": item.title,
                    "album_title": album.full_title, "album_artist": album.album_artist,
                    "explicit": item.explicit, "track_id": item.id,
                })
            return await self._download_one_com_report(
                item, album, destino, base, cover=cover,
                total_tracks=album.number_of_tracks, label=titulo,
                indice=ui.format_index(index, total, playlist=True),
                titulo=titulo, cover_source=cover_source,
                numero_continuo=await self._numero_continuo(item, album),
                report_pasta=folder, numero=index,
                tipo_default="playlist", titulo_default=title,
            )

        inicio = time.monotonic()
        with progress.sigint_guard():
            result.tracks = await self._rodar_jobs(
                [one(index, item) for index, item in zip(posicoes, tracks)]
            )
        for index, track_result in zip(posicoes, result.tracks):
            track_result.item_kind = "faixa"
            track_result.item_index, track_result.item_total = index, total
        try:
            await postprocess.finalize_report(folder, completo=result.ok)
        except Exception:
            logger.debug("Falha ao finalizar o relatório", exc_info=True)
        self._print_summary(
            header_kind, title, result, elapsed=time.monotonic() - inicio,
        )
        if write_m3u and not self.settings.no_m3u:
            baixados = {
                item.id: res.path
                for item, res in zip(tracks, result.tracks)
                if res.success and res.path
            }
            existentes = caminhos_existentes or {}
            entradas = []
            for item in (ordem_m3u if ordem_m3u is not None else tracks):
                path = baixados.get(item.id) or existentes.get(item.id)
                if path:
                    entradas.append((item, path))
            if entradas:
                self.escrever_m3u8(folder, title, entradas)
        _emitir_concluido(
            result, pasta=folder, tipo="playlist", tipo_lancamento="Playlist",
            titulo=title, artista=creator, item_id=title,
            url="", completo=result.ok,
        )
        return result

    async def download_playlist(self, uuid: str) -> AlbumResult:
        playlist = await self.api.get_playlist(uuid)
        tracks = await self.api.get_playlist_tracks(uuid)
        rel = caminho_playlist(
            playlist.title, self.settings.playlist_folder,
            playlist_id=uuid, creator=playlist.creator,
        )
        folder = os.path.join(self.settings.directory, rel)
        result = await self.download_playlist_tracks(
            playlist.title, tracks, folder, creator=playlist.creator,
            aplicar_filtros=True,
        )
        result.album_id = uuid
        return result

    async def _ffmpeg_remux_generic(self, src: str, dst: str, *, extra: list[str] = ()) -> bool:
        exe = encontrar_binario("ffmpeg")
        if not exe:
            return False
        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                exe, "-loglevel", "error", "-y", "-i", src, "-c", "copy", *extra, dst,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(proc.wait(), timeout=FFMPEG_TIMEOUT)
        except asyncio.TimeoutError:
            logger.debug("ffmpeg (vídeo) travou por mais de %ss no remux; abortado", FFMPEG_TIMEOUT)
            if proc is not None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                with contextlib.suppress(Exception):
                    await proc.wait()
            remove_quiet(dst)
            return False
        except (OSError, NotImplementedError) as exc:
            logger.debug("ffmpeg indisponível para remux de vídeo: %s", exc)
            return False
        if proc.returncode != 0 or not os.path.exists(dst) or os.path.getsize(dst) == 0:
            logger.debug("ffmpeg (vídeo) falhou no remux (código %s)", proc.returncode)
            remove_quiet(dst)
            return False
        return True

    def video_filename(self, video: Video) -> str:
        year = f" ({video.year})" if video.release_date else ""
        return sanitize_component(f"{video.artist_names} - {video.full_title}{year}")

    async def _download_video_one(
        self, video: Video, dest_dir: str, *, album: Optional[Album] = None,
        cover: Optional[bytes] = None, label: Optional[str] = None,
        indice: str = "",
    ) -> TrackResult:
        label = label or video.full_title
        token_vista = ui.begin_track_view(parallel=self._parallel)
        token_indice = ui.set_track_index(indice)
        try:
            result = await self._download_video_inner(
                video, dest_dir, album=album, cover=cover, label=label
            )
            ui.finish_track_view(label, success=result.success)
            events.faixa(
                dest_dir,
                indice,
                video.id,
                video.full_title,
                video.artist_names,
                "concluido" if result.success else "falha",
                events.MOTIVO_EXISTENTE if result.skipped else result.error,
            )
            return result
        finally:
            ui.reset_track_index(token_indice)
            ui.end_track_view(token_vista)

    async def _download_video_inner(
        self, video: Video, dest_dir: str, *, album: Optional[Album] = None,
        cover: Optional[bytes] = None, label: str = "",
    ) -> TrackResult:
        os.makedirs(dest_dir, exist_ok=True)
        base = self.video_filename(video)
        if self.db_path:
            saved = await dbm.a_is_downloaded(self.db_path, video.id, "video")
            if saved and os.path.isfile(saved):
                ui.skip(f"Pulando: {label} (já existe)")
                return TrackResult(video.id, video.full_title, success=True, skipped=True, path=saved)

        result = TrackResult(video.id, video.full_title)
        tmp = os.path.join(dest_dir, f"{TMP_PREFIX}{video.id}.video")
        try:
            if not video.available:
                raise NonStreamable("vídeo indisponível na sua região/conta")
            top_url = await resolve_video_playback(self.api, video.id, self.settings.video_quality)

            def warn_retry(number: int, exc: BaseException) -> None:
                ui.warn(f"Falha de rede. Tentativa {number + 1}/{self.settings.retries} para {label} ({exc})")

            playlist = await hls.resolve_media_playlist(self.api.http, top_url, self.settings.video_quality)
            ui.progress(ui.tail(
                f"Baixando: {label}", f"{len(playlist.segments)} segmentos"
            ))
            inicio = time.monotonic()
            bar_on = self.settings.progress_bar and not self._parallel

            def ao_progresso(_bytes: int, prontos: int, total_seg: int) -> None:
                vigia.pulso()  # segmento de vídeo = sinal de vida (vigia do Atalho)
                progresso_bytes.registrar(tmp, prontos, total_seg)

            with progress.track_bar(len(playlist.segments), " ↪️", unit="seg", enabled=bar_on) as bar:
                try:
                    stats = await hls.download_hls(self.api.http, top_url, tmp,
                                                   quality=self.settings.video_quality, retries=self.settings.retries,
                                                   sleep=self._sleep, bar=bar, on_retry=warn_retry,
                                                   abort_check=progress.abort_event.is_set, playlist=playlist,
                                                   on_progress=ao_progresso)
                finally:
                    progresso_bytes.concluir(tmp)  # sai da conta do anel do Atalho

            ext = "mp4" if stats["fragmented"] else "ts"
            final = os.path.join(dest_dir, f"{base}.{ext}")
            if not stats["fragmented"] and self.settings.remux != "none":
                remuxed = os.path.join(dest_dir, f"{TMP_PREFIX}remux_{video.id}.mp4")
                if await self._ffmpeg_remux_generic(tmp, remuxed):
                    final = os.path.join(dest_dir, f"{base}.mp4")
                    os.replace(remuxed, final)
                    remove_quiet(tmp)
                else:
                    os.replace(tmp, final)
            else:
                os.replace(tmp, final)

            # Mesma regra do áudio: falha ao gravar tags/sidecar não
            # conta sucesso nem entra no banco; o vídeo sai do nome
            # final (.incompleto) p/ a retomada baixar de novo.
            falhas_pos: list[str] = []
            if final.endswith(".mp4"):
                try:
                    await asyncio.to_thread(metadata.tag_video_file, final, video, album=album, cover=cover)
                except Exception as exc:
                    falhas_pos.append(f"falha ao gravar tags do vídeo ({exc})")
            else:
                sidecar = {
                    "title": video.full_title, "artist": video.artist_names,
                    "album": album.full_title if album else "",
                    "album_artist": album.album_artist if album else "",
                    "release_date": album.release_date if album else video.release_date,
                    "tidal_video_id": video.id,
                }
                try:
                    with open(final + ".json", "w", encoding="utf-8") as fh:
                        json.dump(sidecar, fh, ensure_ascii=False, indent=2)
                except OSError as exc:
                    remove_quiet(final + ".json")
                    falhas_pos.append(
                        f"falha ao gravar o sidecar do vídeo ({exc})")
            if falhas_pos:
                guardado = final + ".incompleto"
                try:
                    os.replace(final, guardado)
                    detalhe = f"vídeo guardado como {os.path.basename(guardado)}"
                except OSError as exc:
                    detalhe = f"não foi possível renomear o vídeo ({exc})"
                raise DownloadError(
                    "; ".join(falhas_pos)
                    + f" ({detalhe}; rode de novo para retomar)"
                )
            result.success = True
            result.path = final
            result.quality = self.settings.video_quality
            result.file_format = "MP4" if final.endswith(".mp4") else "TS"
            result.size_bytes = int(stats["bytes"])
            result.elapsed = time.monotonic() - inicio
            ui.done(ui.tail(
                f"Concluído: {label}",
                ui.join_meta(
                    ui.stats_text(result.size_bytes, result.elapsed, result.size_bytes),
                    result.file_format,
                ),
            ))
            if self.db_path:
                await dbm.a_mark_downloaded(self.db_path, video.id, "video", quality=0,
                                            saved_path=final, file_format=result.file_format,
                                            artist=video.artist_names, title=video.full_title,
                                            release_date=video.release_date)
        except FATAL:
            remove_quiet(tmp)
            raise
        except asyncio.CancelledError:
            remove_quiet(tmp)
            raise
        except Exception as exc:
            result.error = str(exc) or type(exc).__name__
            ui.error(f"{label}: {result.error}")
            logger.debug("falha ao baixar vídeo %s", video.id, exc_info=True)
            remove_quiet(tmp)
        return result

    async def download_video(self, video_id: Any) -> AlbumResult:
        video = await self.api.get_video(video_id)
        result = AlbumResult(video.id, video.full_title, video.artist_names)
        video_dir = self._video_root()
        os.makedirs(video_dir, exist_ok=True)
        result.folder = video_dir
        mode = self._configure_mode(1)
        ui.header("VÍDEO", [
            ("Título", video.full_title), ("Artista", video.artist_names),
            ("Ano", str(video.year or "?")),
            ("Qualidade", self.settings.video_quality),
            ("Modo", mode),
        ])
        events.lancamento_iniciado(
            os.path.join(video_dir, self.video_filename(video)), "video",
            video.full_title, video.artist_names, video.id, 1,
        )
        inicio = time.monotonic()
        track_result = await self._download_video_one(
            video, video_dir, indice=ui.format_index(1, 1)
        )
        result.tracks = [track_result]
        result.skipped = track_result.skipped
        track_result.item_kind, track_result.item_index, track_result.item_total = "vídeo", 1, 1
        self._print_summary(
            "VÍDEO", video.full_title, result,
            elapsed=time.monotonic() - inicio,
        )
        _emitir_concluido(
            result, pasta=track_result.path or video_dir, tipo="video",
            tipo_lancamento="Video",
            titulo=video.full_title, artista=video.artist_names,
            item_id=video.id, url=_url_tidal("video", video.id),
            completo=result.ok,
        )
        return result
