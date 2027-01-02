"""Backend HTTP falso do Tidal para os testes (sem rede, sem httpx)."""

from __future__ import annotations

import base64
import contextlib
import json
import struct

from tidal_dl.net import HttpClient, Response


def box(t: bytes, p: bytes) -> bytes:
    return struct.pack(">I", 8 + len(p)) + t + p


def make_init(sample_rate=44100, channels=2, bits=16, total_samples=1000) -> bytes:
    si = bytearray(34)
    si[0:2] = (16).to_bytes(2, "big")  # min blocksize
    si[2:4] = (65535).to_bytes(2, "big")  # max blocksize
    packed = (sample_rate << 44) | ((channels - 1) << 41) | ((bits - 1) << 36) | total_samples
    si[10:18] = packed.to_bytes(8, "big")
    blocks = bytes([0x80]) + (34).to_bytes(3, "big") + bytes(si)
    dfla = box(b"dfLa", b"\0\0\0\0" + blocks)
    entry = box(b"fLaC", bytes(28) + dfla)
    stsd = box(b"stsd", b"\0\0\0\0\0\0\0\1" + entry)
    moov = box(b"moov", box(b"trak", box(b"mdia", box(b"minf", box(b"stbl", stsd)))))
    return box(b"ftyp", b"isom\0\0\0\0") + moov


def _crc8(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def _crc16(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x8005) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def _coded_number(value: int) -> bytes:
    """Nº de amostra codificado estilo UTF-8 do cabeçalho de quadro FLAC."""
    if value < 0x80:
        return bytes([value])
    for extra in range(1, 7):
        if value < (1 << (6 * extra + 7 - extra - 1)):
            out = bytearray()
            rest = value
            for _ in range(extra):
                out.append(0x80 | (rest & 0x3F))
                rest >>= 6
            lead_bits = 7 - extra - 1
            out.append((0xFE << (6 - extra)) & 0xFF | rest & ((1 << lead_bits) - 1))
            return bytes(reversed(out))
    raise ValueError(value)


def make_flac_frame(pcm: bytes, sample_number: int = 0) -> bytes:
    """Quadro FLAC real decodificável: subframes verbatim estéreo 16-bit.

    ``pcm`` é interleaved L/R 16-bit big-endian (múltiplo de 4 bytes);
    o blocksize é o nº de amostras por canal. Blocking variável, então
    o cabeçalho carrega o nº absoluto da primeira amostra -- igual ao
    sample que o Tidal entrega em cada segmento fMP4.
    """
    assert len(pcm) % 4 == 0 and pcm
    blocksize = len(pcm) // 4
    header = bytearray(b"\xff\xf9")  # sync + blocking variável
    header.append(0x70)  # blocksize código 7 (16-bit) + sample-rate do STREAMINFO
    header.append(0x18)  # 2 canais independentes + 16 bps
    header += _coded_number(sample_number)
    header += (blocksize - 1).to_bytes(2, "big")
    header.append(_crc8(bytes(header)))
    left = b"".join(pcm[i : i + 2] for i in range(0, len(pcm), 4))
    right = b"".join(pcm[i + 2 : i + 4] for i in range(0, len(pcm), 4))
    frame = bytes(header) + b"\x02" + left + b"\x02" + right
    return frame + _crc16(frame).to_bytes(2, "big")


def make_segment_frames(frames, sample_number: int = 0) -> bytes:
    """Segmento fMP4 de verdade: moof (mfhd/traf/tfhd/tfdt/trun) + mdat.

    Cada frame é um sample declarado no ``trun`` (data-offset +
    sample-size), como no DASH do Tidal.
    """
    frames = list(frames)
    trun_body = (
        b"\x00\x00\x02\x01"  # version/flags: data-offset + sample-size
        + len(frames).to_bytes(4, "big")
        + (0).to_bytes(4, "big")  # data-offset, corrigido abaixo
        + b"".join(len(f).to_bytes(4, "big") for f in frames)
    )
    tfhd = box(b"tfhd", b"\x00\x02\x00\x00" + (1).to_bytes(4, "big"))  # default-base-is-moof
    tfdt = box(b"tfdt", b"\x01\x00\x00\x00" + sample_number.to_bytes(8, "big"))
    traf = box(b"traf", tfhd + tfdt + box(b"trun", trun_body))
    mfhd = box(b"mfhd", b"\x00\x00\x00\x00" + (1).to_bytes(4, "big"))
    moof = box(b"moof", mfhd + traf)
    data_offset = len(moof) + 8  # payload do mdat logo após o header dele
    moof = moof.replace(
        b"\x00\x00\x02\x01" + len(frames).to_bytes(4, "big") + bytes(4),
        b"\x00\x00\x02\x01" + len(frames).to_bytes(4, "big") + data_offset.to_bytes(4, "big"),
        1,
    )
    return moof + box(b"mdat", b"".join(frames))


def make_segment(payload: bytes, sample_number: int = 0) -> bytes:
    """Segmento com um quadro FLAC verbatim a partir de ``payload`` (PCM).

    O payload antigo era bytes crus sem sync FLAC; desde a validação de
    sync do remux o fake entrega quadro de verdade. Payload que não é
    múltiplo de 4 é completado com zeros.
    """
    pcm = payload + bytes((-len(payload)) % 4) or bytes(4)
    return make_segment_frames([make_flac_frame(pcm, sample_number)], sample_number)


def make_flac(sample_rate=44100, channels=2, bits=16) -> bytes:
    """FLAC mínimo válido (STREAMINFO + PADDING), p/ o mutagen taguear.

    O fake antigo (``fLaC`` + ``P``*200) não era FLAC de verdade: a
    gravação de tags falhava em silêncio e os testes passavam com o
    arquivo sem tags. Desde a fatia 2 falha de tags é falha da faixa,
    então o áudio falso precisa aceitar tags como o real.
    """
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((sample_rate << 44) | ((channels - 1) << 41) | ((bits - 1) << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    padding = bytes([0x81]) + (160).to_bytes(3, "big") + bytes(160)
    return b"fLaC" + bytes([0x00, 0, 0, 34]) + info + padding


def make_m4a() -> bytes:
    """M4A mínimo que o mutagen aceita taguear (ftyp M4A + moov vazio)."""
    return box(b"ftyp", b"M4A \x00\x00\x00\x00M4A mp42") + box(b"moov", b"")


def dash_mpd(base: str, segments: int = 2) -> str:
    return (
        '<?xml version="1.0"?><MPD xmlns="urn:mpeg:dash:schema:mpd:2011"><Period><AdaptationSet>'
        '<Representation codecs="flac" bandwidth="1"><SegmentTemplate '
        f'initialization="{base}/init.mp4" media="{base}/seg$Number$.m4s" startNumber="1">'
        f'<SegmentTimeline><S d="1" r="{segments - 1}"/></SegmentTimeline></SegmentTemplate>'
        "</Representation></AdaptationSet></Period></MPD>"
    )


def _pacote_ts(pid: int, carga: bytes, *, inicio: bool = False) -> bytes:
    """Pacote TS de 188 bytes com stuffing no adaptation field."""
    cab = bytes([0x47, (0x40 if inicio else 0) | (pid >> 8), pid & 0xFF, 0x30])
    resto = 188 - 4 - len(carga)
    adaptacao = bytes([resto - 1, 0]) + b"\xff" * (resto - 2) if resto >= 2 else b""
    pacote = cab + adaptacao + carga
    return pacote + b"\xff" * (188 - len(pacote))


def _pes(stream_id: int, pts: int, carga: bytes) -> bytes:
    def tempo(prefixo: int, valor: int) -> bytes:
        return bytes(
            [
                (prefixo << 4) | (((valor >> 30) & 7) << 1) | 1,
                (valor >> 22) & 0xFF,
                (((valor >> 15) & 0x7F) << 1) | 1,
                (valor >> 7) & 0xFF,
                ((valor & 0x7F) << 1) | 1,
            ]
        )

    cab = b"\x00\x00\x01" + bytes([stream_id]) + b"\x00\x00" + bytes([0x80, 0x80, 5])
    return cab + tempo(2, pts) + carga


def make_ts() -> bytes:
    """MPEG-TS mínimo H.264 (320x240) + AAC, p/ o remux Python puro."""
    pat = bytes([0, 0xB0, 13, 0, 1, 0xC1, 0, 0, 0, 1, 0xF0, 0x00, 0, 0, 0, 0])
    pmt = bytes(
        [
            2,
            0xB0,
            23,
            0,
            1,
            0xC1,
            0,
            0,
            0xE1,
            0x00,
            0xF0,
            0,
            0x1B,
            0xE1,
            0x00,
            0xF0,
            0,
            0x0F,
            0xE1,
            0x01,
            0xF0,
            0,
            0,
            0,
            0,
            0,
        ]
    )
    sps = bytes.fromhex("6764000dacd94141fb011000000300100000030320f1429960")
    pps = bytes.fromhex("68ebe3cb22c0")
    idr = b"\x65" + b"\x88" * 40
    quadro = b"\x41" + b"\x9a" * 20
    video1 = b"".join(b"\x00\x00\x00\x01" + nal for nal in (sps, pps, idr))
    video2 = b"\x00\x00\x00\x01" + quadro
    # ADTS AAC-LC 44,1 kHz estéreo, quadro de 20 bytes.
    adts = bytes([0xFF, 0xF1, 0x50, 0x80, 0x02, 0x9F, 0xFC]) + b"\x11" * 13
    return b"".join(
        [
            _pacote_ts(0, b"\x00" + pat, inicio=True),
            _pacote_ts(0x1000, b"\x00" + pmt, inicio=True),
            _pacote_ts(0x100, _pes(0xE0, 90000, video1), inicio=True),
            _pacote_ts(0x101, _pes(0xC0, 90000, adts * 2), inicio=True),
            _pacote_ts(0x100, _pes(0xE0, 93600, video2), inicio=True),
            _pacote_ts(0x101, _pes(0xC0, 94176, adts), inicio=True),
        ]
    )


def b64(s) -> str:
    return base64.b64encode(s if isinstance(s, bytes) else s.encode()).decode()


class FakeStream:
    def __init__(self, status, content, headers=None, cut_after=None):
        self.status, self.headers, self._c, self._cut = status, headers or {}, content, cut_after

    async def iter_chunks(self, size):
        from tidal_dl.net import NetworkError

        if self._cut is not None:  # conexão cai no meio do arquivo
            if self._cut:
                yield self._c[: self._cut]
            raise NetworkError("conexão caiu")
        for i in range(0, len(self._c), size):
            yield self._c[i : i + size]


class FakeBackend:
    """Roteia por (método, URL). ``handler``: (method, url, params, data, headers) -> Response."""

    def __init__(self, handler=None):
        self.calls: list[tuple] = []
        self.handler = handler
        self.files: dict[str, bytes] = {}
        self.cut: dict[str, int] = {}  # url -> bytes entregues antes de a conexão cair (uma vez)
        self.honor_range = True

    async def request(self, method, url, *, params=None, data=None, headers=None, timeout=None):
        self.calls.append((method, url, params, data, headers))
        if url in self.files:
            return Response(200, {}, self.files[url])
        return self.handler(method, url, params or {}, data or {}, headers or {})

    @contextlib.asynccontextmanager
    async def stream(self, url, *, headers=None, timeout=None):
        self.calls.append(("STREAM", url, None, None, headers))
        if url not in self.files:
            # Como o backend real: stream de URL qualquer vai à rede
            # (aqui, ao handler falso), não só a arquivos registrados.
            # O ultra-core 0.9.2 busca JSON da Apple em streaming.
            if self.handler is None:
                yield FakeStream(404, b"")
                return
            from urllib.parse import parse_qsl, urlsplit

            partes = urlsplit(url)
            params = dict(parse_qsl(partes.query))
            limpa = partes._replace(query="").geturl()
            resp = self.handler("GET", limpa, params, {}, headers or {})
            yield FakeStream(resp.status, resp.content, resp.headers)
            return
        data = self.files[url]
        rng = (headers or {}).get("Range", "")
        start, end, status, hdrs = 0, len(data) - 1, 200, {}
        if rng.startswith("bytes=") and self.honor_range:
            inicio, _, fim = rng.split("=", 1)[1].partition("-")
            start = int(inicio) if inicio else 0
            if start >= len(data):
                yield FakeStream(416, b"", {"content-range": f"bytes */{len(data)}"})
                return
            # CDN de verdade honra o fim do Range (206 exato da faixa).
            end = min(int(fim), len(data) - 1) if fim else len(data) - 1
            status = 206
            hdrs["content-range"] = f"bytes {start}-{end}/{len(data)}"
        corpo = data[start : end + 1]
        hdrs["content-length"] = str(len(corpo))
        yield FakeStream(status, corpo, hdrs, cut_after=self.cut.pop(url, None))

    async def aclose(self):
        pass


def jresp(obj, status=200, headers=None) -> Response:
    return Response(status, headers or {}, json.dumps(obj).encode())


def make_client(handler=None, **kw):
    backend = FakeBackend(handler)

    async def nosleep(_):
        return None

    return HttpClient(backend, requests_per_minute=0, sleep=nosleep, base_delay=0.0, **kw), backend


def exigir_cryptography():
    """Pula o teste se o `cryptography` não carrega neste ambiente.

    `pytest.importorskip` só pula em ModuleNotFoundError (pytest>=8.2); no a-Shell
    o pacote existe mas a extensão nativa falha no dlopen (ImportError puro).
    """
    import pytest

    try:
        import cryptography.hazmat.primitives.ciphers  # noqa: F401
        import cryptography.hazmat.primitives.padding  # noqa: F401
    except ImportError as exc:
        pytest.skip(f"cryptography indisponível neste ambiente: {str(exc)[:80]}")
