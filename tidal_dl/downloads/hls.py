"""Download de vídeos HLS (M3U8): playlists, AES-128 e segmentos.

Qualidade: ``video_quality`` (LOW/MEDIUM/HIGH, padrão HIGH) é o teto
pedido à API e à seleção da variante. HIGH escolhe a melhor variante
do master (resolução, banda, fps); MEDIUM a do meio dessa ordem; LOW
a menor. Configuração explícita nunca é ultrapassada p/ cima.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Callable, Optional
from urllib.parse import urljoin

from tidal_dl.auxiliares import executores
from tidal_dl.auxiliares.utils import human_size, retry_async
from tidal_dl.downloads.janela import ORCAMENTO_PADRAO, baixar_janela
from tidal_dl.nucleo.exceptions import DownloadError, PermanentDownloadError
from tidal_dl.rede.net import NetworkError

logger = logging.getLogger(__name__)
_ATTR_RE = re.compile(r'([A-Z0-9-]+)=("(?:[^"]*)"|[^,]*)')


class MissingDependencyError(DownloadError):
    """Falta um pacote opcional, como cryptography."""


class SemAudioMuxado(DownloadError):
    """Master só com áudio em rendition separada (baixaria MP4 mudo).

    Erro específico p/ o fallback de qualidade descer e tentar a
    qualidade abaixo, que pode ter áudio embutido."""


def _parse_attrs(line: str) -> dict:
    return {
        key: raw[1:-1] if raw.startswith('"') and raw.endswith('"') else raw
        for key, raw in _ATTR_RE.findall(line)
    }


@dataclass(frozen=True)
class Key:
    method: str
    uri: str
    iv: Optional[bytes] = None


@dataclass(frozen=True)
class Segment:
    url: str
    sequence: int
    key: Optional[Key] = None
    # Faixa de bytes (início, fim inclusivo) do #EXT-X-BYTERANGE: o
    # segmento é um pedaço de um MP4 único no CDN, buscado com Range
    # como no app -- sem isto, cada segmento baixaria o arquivo
    # inteiro e a concatenação duplicaria o vídeo.
    byte_range: Optional[tuple[int, int]] = None


@dataclass(frozen=True)
class Variant:
    bandwidth: int
    url: str
    resolution: str = ""
    codecs: str = ""
    frame_rate: float = 0.0
    average_bandwidth: int = 0
    audio_group: str = ""  # AUDIO="..." -> áudio em rendition separada

    @property
    def pixels(self) -> int:
        largura, _, altura = self.resolution.partition("x")
        try:
            return int(largura) * int(altura)
        except ValueError:
            return 0

    @property
    def rotulo_qualidade(self) -> str:
        """Qualidade REAL da variante escolhida (nunca o teto config)."""
        partes = []
        if self.resolution:
            partes.append(self.resolution)
        banda = self.average_bandwidth or self.bandwidth
        if banda:
            partes.append(f"{banda / 1_000_000:.1f} Mbps".replace(".", ","))
        if self.codecs:
            partes.append(self.codecs.split(",")[0].strip())
        return " · ".join(partes)


@dataclass
class MediaPlaylist:
    segments: list[Segment] = field(default_factory=list)
    init_url: Optional[str] = None
    init_byte_range: Optional[tuple[int, int]] = None  # BYTERANGE do EXT-X-MAP
    is_fragmented: bool = False
    variant: Optional[Variant] = None  # variante escolhida (qualidade real)


def _inteiro_attr(attrs: dict, chave: str) -> int:
    try:
        return int(attrs.get(chave, "0") or 0)
    except ValueError:
        return 0


def is_master_playlist(text: str) -> bool:
    return "#EXT-X-STREAM-INF" in text


def parse_master_playlist(text: str, base_url: str) -> list[Variant]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    variants = []
    for index, line in enumerate(lines):
        if not line.startswith("#EXT-X-STREAM-INF"):
            continue
        attrs = _parse_attrs(line.split(":", 1)[1] if ":" in line else "")
        if index + 1 >= len(lines) or lines[index + 1].startswith("#"):
            continue
        url = lines[index + 1]

        try:
            fps = float(attrs.get("FRAME-RATE", "0") or 0)
        except ValueError:
            fps = 0.0
        variants.append(
            Variant(
                _inteiro_attr(attrs, "BANDWIDTH"),
                url if url.startswith("http") else urljoin(base_url, url),
                attrs.get("RESOLUTION", ""),
                attrs.get("CODECS", ""),
                fps,
                _inteiro_attr(attrs, "AVERAGE-BANDWIDTH"),
                attrs.get("AUDIO", ""),
            )
        )
    if not variants:
        raise DownloadError("master playlist HLS sem variantes (#EXT-X-STREAM-INF)")
    return variants


_QUALITY_RANK = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}


def _ordem_qualidade(variant: Variant) -> tuple:
    """Ordem da pior p/ a melhor variante do master.

    Resolução manda, depois banda (média quando declarada) e fps.
    Variante com áudio em rendition separada (``AUDIO=``) fica atrás
    da equivalente muxada: baixar só a playlist dela entregaria
    vídeo sem o áudio separado, então ela só vence se for de fato
    superior em resolução/banda."""
    banda = variant.average_bandwidth or variant.bandwidth
    return (variant.pixels, banda, variant.frame_rate, not variant.audio_group)


def pick_variant(variants: list[Variant], quality: str = "HIGH") -> Variant:
    # Áudio em rendition separada não é baixado/muxado aqui: escolher
    # essa variante gravaria MP4 mudo como sucesso. Só variantes com
    # áudio na própria playlist; sem nenhuma, erro claro.
    utilizaveis = [v for v in variants if not v.audio_group]
    if not utilizaveis:
        raise SemAudioMuxado(
            "vídeo só com áudio em rendition separada (HLS), que ainda "
            "não é muxado; não vou gravar um MP4 mudo como concluído"
        )
    ordered = sorted(utilizaveis, key=_ordem_qualidade)
    rank = _QUALITY_RANK.get((quality or "HIGH").upper(), 2)
    if rank == 0:
        return ordered[0]
    if rank == 1:
        return ordered[len(ordered) // 2]
    return ordered[-1]


def _iv_from_hex(raw: str) -> bytes:
    value = raw[2:] if raw.lower().startswith("0x") else raw
    iv = bytes.fromhex(value)
    if len(iv) != 16:
        raise DownloadError(f"IV de HLS com tamanho inválido: {len(iv)} bytes")
    return iv


def _byterange(bruto: str) -> tuple[int, Optional[int]]:
    """``length[@offset]`` do HLS -> ``(comprimento, offset|None)``."""
    comprimento, _, offset = str(bruto).strip().partition("@")
    try:
        tamanho = int(comprimento)
        inicio = int(offset) if offset else None
    except ValueError as exc:
        raise DownloadError(f"BYTERANGE HLS inválido: {bruto!r}") from exc
    if tamanho <= 0 or (inicio is not None and inicio < 0):
        raise DownloadError(f"BYTERANGE HLS inválido: {bruto!r}")
    return tamanho, inicio


def parse_media_playlist(text: str, base_url: str) -> MediaPlaylist:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    playlist = MediaPlaylist()
    current_key: Optional[Key] = None
    sequence = 0
    proxima_faixa: Optional[tuple[int, Optional[int]]] = None
    fim_anterior: dict[str, int] = {}
    for line in lines:
        if line.startswith("#EXT-X-MEDIA-SEQUENCE"):
            try:
                sequence = int(line.split(":", 1)[1])
            except (IndexError, ValueError):
                pass
        elif line.startswith("#EXT-X-MAP"):
            attrs = _parse_attrs(line.split(":", 1)[1])
            uri = attrs.get("URI", "")
            if uri:
                init_url = uri if uri.startswith("http") else urljoin(base_url, uri)
                faixa = None
                if attrs.get("BYTERANGE"):
                    tamanho, inicio = _byterange(attrs["BYTERANGE"])
                    inicio = inicio if inicio is not None else 0
                    faixa = (inicio, inicio + tamanho - 1)
                if playlist.segments and (init_url != playlist.init_url or faixa != playlist.init_byte_range):
                    # Init novo no meio: concatenar com o init antigo
                    # geraria MP4 corrompido como sucesso.
                    raise DownloadError("playlist HLS troca o segmento inicial no meio")
                playlist.init_url = init_url
                playlist.init_byte_range = faixa
                playlist.is_fragmented = True
        elif line.startswith("#EXT-X-BYTERANGE"):
            proxima_faixa = _byterange(line.split(":", 1)[1] if ":" in line else "")
        elif line.startswith("#EXT-X-KEY"):
            attrs = _parse_attrs(line.split(":", 1)[1])
            method = attrs.get("METHOD", "NONE").upper()
            if method == "NONE":
                current_key = None
            else:
                uri = attrs.get("URI", "")
                iv = _iv_from_hex(attrs["IV"]) if attrs.get("IV") else None
                current_key = Key(method, uri if uri.startswith("http") else urljoin(base_url, uri), iv)
        elif not line.startswith("#"):
            url = line if line.startswith("http") else urljoin(base_url, line)
            faixa = None
            if proxima_faixa is not None:
                tamanho, inicio = proxima_faixa
                if inicio is None:
                    # Sem offset: continua de onde o segmento anterior
                    # da MESMA URL parou (regra do HLS/app).
                    inicio = fim_anterior.get(url, -1) + 1
                faixa = (inicio, inicio + tamanho - 1)
                fim_anterior[url] = faixa[1]
                proxima_faixa = None
            playlist.segments.append(Segment(url, sequence, current_key, faixa))
            sequence += 1
    if not playlist.is_fragmented and any(
        segment.url.rsplit("?", 1)[0].endswith((".m4s", ".mp4", ".cmfv", ".cmfa"))
        for segment in playlist.segments
    ):
        playlist.is_fragmented = True
    if not playlist.segments:
        raise DownloadError("media playlist HLS sem segmentos")
    return playlist


def derive_iv(key: Key, sequence: int) -> bytes:
    return key.iv if key.iv is not None else sequence.to_bytes(16, "big")


def decrypt_segment(data: bytes, key_bytes: bytes, iv: bytes) -> bytes:
    try:
        from cryptography.hazmat.primitives import padding as pkcs7
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except ImportError as exc:
        raise MissingDependencyError(
            "este vídeo tem segmentos criptografados (AES-128); instale "
            "'cryptography' para baixá-lo: pip install cryptography"
        ) from exc
    decryptor = Cipher(algorithms.AES(key_bytes), modes.CBC(iv)).decryptor()
    padded = decryptor.update(data) + decryptor.finalize()
    unpadder = pkcs7.PKCS7(128).unpadder()
    return unpadder.update(padded) + unpadder.finalize()


async def _get_text(api_http: Any, url: str) -> str:
    response = await api_http.request("GET", url)
    if response.status in (401, 403, 404, 451):
        raise PermanentDownloadError(f"HTTP {response.status} ao buscar playlist HLS")
    if response.status >= 400:
        raise DownloadError(f"HTTP {response.status} ao buscar playlist HLS")
    return response.content.decode("utf-8", errors="replace")


async def _get_bytes(
    api_http: Any,
    url: str,
    on_activity: Optional[Callable[[], None]] = None,
    byte_range: Optional[tuple[int, int]] = None,
) -> bytes:
    """Bytes do segmento/chave/init, íntegros ou erro repetível.

    Sem compressão de transporte (``Accept-Encoding: identity``, como
    no app) e sem Authorization p/ o CDN. Com faixa de bytes, pede
    ``Range`` e exige 206 exato; 200 só vale fatiando localmente.
    ``Content-Length`` divergente/corpo vazio não vira segmento.
    """
    headers = {"Accept-Encoding": "identity"}
    if byte_range is not None:
        headers["Range"] = f"bytes={byte_range[0]}-{byte_range[1]}"
    pedacos: list[bytes] = []
    recebidos = 0
    async with api_http.stream(url, headers=headers) as response:
        if response.status in (401, 403, 404, 451):
            raise PermanentDownloadError(f"HTTP {response.status} em segmento HLS")
        if response.status >= 400:
            raise DownloadError(f"HTTP {response.status} em segmento HLS")
        cabecalhos = {str(k).lower(): str(v) for k, v in (getattr(response, "headers", {}) or {}).items()}
        if byte_range is not None and response.status == 206:
            casamento = re.fullmatch(
                r"bytes (\d+)-(\d+)/(\d+|\*)", cabecalhos.get("content-range", "").strip().lower()
            )
            if not casamento or (int(casamento.group(1)), int(casamento.group(2))) != byte_range:
                raise DownloadError("CDN devolveu faixa de bytes diferente da pedida")
        comprimento = cabecalhos.get("content-length", "")
        esperado = int(comprimento) if comprimento.isdigit() else None
        async for chunk in response.iter_chunks(1 << 17):
            if chunk:
                pedacos.append(chunk)
                recebidos += len(chunk)
            if on_activity is not None:
                # Sinal de vida por chunk recebido: com limite de banda
                # e janela paralela, segmento gravado demora e o vigia
                # do Atalho não pode achar que travou (devin-ai #109).
                on_activity()
            from tidal_dl import rede

            await rede.consumir(len(chunk))
    if esperado is not None and recebidos != esperado:
        raise DownloadError("segmento HLS truncado")
    if byte_range is not None and response.status == 206 and recebidos != byte_range[1] - byte_range[0] + 1:
        # Content-Range anuncia a faixa, mas o corpo pode vir curto sem
        # Content-Length: 206 incompleto não vira segmento (devin #182).
        raise DownloadError("segmento HLS truncado")
    dados = pedacos[0] if len(pedacos) == 1 else b"".join(pedacos)
    if byte_range is not None and response.status == 200:
        dados = dados[byte_range[0] : byte_range[1] + 1]
        if len(dados) != byte_range[1] - byte_range[0] + 1:
            raise DownloadError("segmento HLS truncado")
    if not dados:
        raise DownloadError("segmento HLS vazio")
    return dados


async def resolve_media_playlist(api_http: Any, top_url: str, quality: str = "HIGH") -> MediaPlaylist:
    text = await _get_text(api_http, top_url)
    variant = None
    if is_master_playlist(text):
        variant = pick_variant(parse_master_playlist(text, top_url), quality)
        text = await _get_text(api_http, variant.url)
        base_url = variant.url
    else:
        base_url = top_url
    playlist = parse_media_playlist(text, base_url)
    playlist.variant = variant
    return playlist


def _gravar(output: Any, data: bytes, confirmado: int) -> None:
    """Grava em thread; falha parcial trunca ao confirmado (sem duplicar)."""
    try:
        output.write(data)
    except BaseException:
        with contextlib.suppress(OSError):
            output.truncate(confirmado)
            output.seek(confirmado)
        raise


async def _rodar_escrita_concluindo(funcao: Callable[..., Any], *args: Any) -> Any:
    """Executa I/O no pool sem deixar uma gravação sobreviver ao cancelamento."""
    loop = asyncio.get_running_loop()
    futuro = loop.run_in_executor(executores.executor("escrita"), funcao, *args)
    try:
        return await asyncio.shield(futuro)
    except asyncio.CancelledError:
        while not futuro.done():
            try:
                await asyncio.shield(futuro)
            except asyncio.CancelledError:
                continue
            except BaseException:
                break
        raise


@contextlib.asynccontextmanager
async def _abrir_saida_async(dest_path: str):
    """Abre/fecha arquivo fora do loop e não vaza handle ao cancelar."""
    holder: dict[str, Any] = {}

    def abrir():
        holder["arquivo"] = open(dest_path, "wb")
        return holder["arquivo"]

    try:
        output = await _rodar_escrita_concluindo(abrir)
    except asyncio.CancelledError:
        output = holder.get("arquivo")
        if output is not None:
            await _rodar_escrita_concluindo(output.close)
        raise
    try:
        yield output
    finally:
        await _rodar_escrita_concluindo(output.close)


async def download_hls(
    api_http: Any,
    top_url: str,
    dest_path: str,
    *,
    quality: str = "HIGH",
    retries: int = 3,
    sleep: Callable[[float], Any] = asyncio.sleep,
    bar: Optional[Any] = None,
    on_retry: Optional[Callable[[int, BaseException], None]] = None,
    abort_check: Optional[Callable[[], bool]] = None,
    playlist: Optional[MediaPlaylist] = None,
    on_progress: Optional[Callable[[int, int, int], None]] = None,
    segment_workers: int = 6,
    on_activity: Optional[Callable[[], None]] = None,
    orcamento_bytes: int = ORCAMENTO_PADRAO,
) -> dict:
    """Baixa os segmentos HLS em janela paralela, escrita em ordem.

    ``on_progress(bytes, segmentos_prontos, segmentos_total)`` avisa a
    cada segmento gravado (anel/vigia do modo Atalho). A janela
    (``segment_workers``, mesmo orçamento de conexões dos segmentos
    DASH) limita quantos segmentos ficam residentes por vez; a
    descriptografia AES e a escrita rodam fora do event loop
    (executores dedicados), com escritora separada e orçamento de
    bytes prontos esperando escrita, então um segmento lento no disco
    não trava a rede dos outros. Ordem de escrita, retry por segmento,
    aborto (``KeyboardInterrupt``) e cancelamento são os de antes:
    falha/aborto cancela os segmentos em voo e propaga a exceção.
    """
    if playlist is None:
        playlist = await resolve_media_playlist(api_http, top_url, quality)
    key_cache: dict[str, bytes] = {}
    key_locks: dict[str, asyncio.Lock] = {}
    total_bytes = 0

    async def fetch_key(key: Key) -> bytes:
        # Janela paralela: vários segmentos pedem a mesma chave ao mesmo
        # tempo -- uma busca só, os outros esperam o cache (sem corrida
        # check-then-await baixando a chave duplicada).
        if key.uri in key_cache:
            return key_cache[key.uri]
        async with key_locks.setdefault(key.uri, asyncio.Lock()):
            if key.uri not in key_cache:
                key_cache[key.uri] = await _get_bytes(api_http, key.uri, on_activity)
            return key_cache[key.uri]

    async def one_segment(segment: Segment) -> bytes:
        raw = await _get_bytes(api_http, segment.url, on_activity, segment.byte_range)
        if segment.key is None or segment.key.method == "NONE":
            return raw
        if segment.key.method != "AES-128":
            raise DownloadError(f"método de criptografia HLS não suportado: {segment.key.method}")
        chave = await fetch_key(segment.key)
        # AES fora do loop, no executor de pós: CPU do segmento não
        # bloqueia a rede alheia nem disputa com a escrita.
        return await executores.rodar(
            "pos", decrypt_segment, raw, chave, derive_iv(segment.key, segment.sequence)
        )

    def retry_callback(number: int, exc: BaseException) -> None:
        if on_retry:
            on_retry(number, exc)

    async def buscar(segment: Segment) -> bytes:
        return await retry_async(
            partial(one_segment, segment),
            attempts=retries,
            base_delay=1.5,
            retry_on=(NetworkError, DownloadError, OSError),
            give_up_on=(
                asyncio.CancelledError,
                KeyboardInterrupt,
                PermanentDownloadError,
                MissingDependencyError,
            ),
            sleep=sleep,
            on_retry=retry_callback,
        )

    janela = max(1, int(segment_workers or 1))
    segmentos = playlist.segments
    ultimo_byte = [time.monotonic()]
    tarefa_barra = None
    if bar is not None:
        from tidal_dl.ui.progress_tracker import vigiar_sem_dados

        tarefa_barra = asyncio.ensure_future(vigiar_sem_dados(bar, lambda: ultimo_byte[0]))
    # A tarefa da barra nasce antes da abertura/init: o try cobre
    # tudo a partir daqui, senão falha ao abrir o destino ou no
    # segmento inicial deixava o vigia da barra ativo (devin-ai #158).
    try:
        return await _baixar_hls_aberto(
            api_http,
            dest_path,
            playlist,
            segmentos,
            janela,
            bar,
            abort_check,
            on_progress,
            on_activity,
            orcamento_bytes,
            ultimo_byte,
            buscar,
            total_bytes,
        )
    finally:
        if tarefa_barra is not None:
            from tidal_dl.ui.progress_tracker import cancelar_e_recolher

            await cancelar_e_recolher(tarefa_barra)


async def _baixar_hls_aberto(
    api_http: Any,
    dest_path: str,
    playlist: MediaPlaylist,
    segmentos: list[Segment],
    janela: int,
    bar: Optional[Any],
    abort_check: Optional[Callable[[], bool]],
    on_progress: Optional[Callable[[int, int, int], None]],
    on_activity: Optional[Callable[[], None]],
    orcamento_bytes: int,
    ultimo_byte: list[float],
    buscar: Callable[[Segment], Any],
    total_bytes: int,
) -> dict:
    gravado = 0
    async with _abrir_saida_async(dest_path) as output:
        if playlist.init_url:
            init = await _get_bytes(api_http, playlist.init_url, on_activity, playlist.init_byte_range)
            await _rodar_escrita_concluindo(_gravar, output, init, 0)
            gravado += len(init)

        async def gravar(indice: int, data: bytes) -> None:
            nonlocal gravado, total_bytes
            # Escritora separada (janela.py): grava em ordem no
            # executor de escrita, sem segurar as buscas.
            await _rodar_escrita_concluindo(_gravar, output, data, gravado)
            gravado += len(data)
            total_bytes += len(data)
            ultimo_byte[0] = time.monotonic()
            if on_progress is not None:
                on_progress(total_bytes, indice + 1, len(segmentos))
            if bar is not None:
                bar.update(1)
                set_postfix = getattr(bar, "set_postfix_str", None)
                if set_postfix:
                    set_postfix(human_size(total_bytes))

        await baixar_janela(
            lambda indice: buscar(segmentos[indice]),
            gravar,
            total=len(segmentos),
            trabalhadores=janela,
            orcamento_bytes=orcamento_bytes,
            abort_check=abort_check,
        )

    if total_bytes == 0:
        raise DownloadError("download de vídeo vazio")
    return {"segments": len(segmentos), "bytes": total_bytes, "fragmented": playlist.is_fragmented}
