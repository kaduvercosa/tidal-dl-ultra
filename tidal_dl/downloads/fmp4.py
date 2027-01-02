"""Remux FLAC-em-fMP4 -> FLAC nativo, em Python puro (sem ffmpeg).

POR QUE EXISTE
--------------
O Tidal entrega Lossless/Hi-Res Lossless como DASH: um segmento de
inicialização + N segmentos, todos fragmented-MP4 com quadros FLAC dentro.
Concatenados viram um ``.mp4`` que muitos players/taggers não aceitam (o
mutagen.flac falha em "sem cabeçalho FLAC"). A solução comum é
``ffmpeg -c:a copy`` -- mas o a-Shell/iOS nem sempre deixa o Python chamar o
ffmpeg. Como o conteúdo é só FLAC embrulhado, dá para desembrulhar na mão:

  1. o box ``dfLa`` do init traz os blocos de metadata FLAC (STREAMINFO);
  2. cada sample do ``mdat`` é um quadro FLAC inteiro, em ordem;
  3. FLAC nativo = ``b"fLaC"`` + blocos de metadata + quadros.

Sem re-encode, sem perda, sem dependência. Lê/escreve em streaming (nunca
carrega o arquivo inteiro: um 24/192 passa de 100 MB e o iPhone não perdoa).

SEEKTABLE (critério soundspan, 2027-01-01)
------------------------------------------
O ``dfLa`` em geral só traz STREAMINFO, sem tabela de seek: navegar no
arquivo depende de bisseção do player. Como cada sample do ``trun`` é um
quadro FLAC inteiro, a primeira passada mapeia os quadros (sync validado,
nº de amostra e blocksize do cabeçalho de cada quadro) e gera um bloco
SEEKTABLE com pontos espaçados; a segunda copia os ``mdat`` verbatim.
Layout inesperado (sem ``trun``, cabeçalho ilegível, nº de amostra
divergente) degrada para remux sem tabela -- nunca recodifica. Sync
inválido num sample é erro nomeado: no modo ``auto`` o chamador cai para
o ffmpeg em vez de entregar FLAC corrompido em silêncio.

ORDEM DOS BLOCOS (conferido a pedido de Eduardo, 2027-01-02)
------------------------------------------------------------
STREAMINFO é o primeiro bloco, obrigatório e único (34 bytes); a
SEEKTABLE gerada entra logo depois dele. ``dfLa`` fora dessa ordem
(SEEKTABLE antes do STREAMINFO, sem STREAMINFO, STREAMINFO repetido,
tipo reservado/inválido, SEEKTABLE que não é múltiplo de 18 bytes ou
sobra após o último bloco) é layout rejeitado com erro nomeado -- no
modo ``auto`` o chamador cai para o ffmpeg (``-c:a copy``) e no modo
``python`` o erro sobe; nunca sai FLAC inválido em silêncio.
"""

from __future__ import annotations

import os
from typing import BinaryIO, Optional

from tidal_dl.nucleo.exceptions import DownloadError

_CHUNK = 1 << 17
# Ponto de seek a cada ~5 s: tabela pequena (18 bytes/ponto) e navegação
# fina no player. Teto de pontos p/ faixa absurdamente longa não inchar
# o cabeçalho -- o intervalo cresce se o total de amostras exigir.
_SEEK_INTERVAL_S = 5
_MAX_SEEK_POINTS = 512
# Cabeçalho de quadro FLAC: sync(2) + códigos(2) + nº codificado(<=7) +
# extras de blocksize/sample-rate(<=4) + CRC-8(1).
_FRAME_HEADER_MAX = 16
# Teto de samples declarados por moof sem campos por sample: segmento
# real tem centenas de quadros; acima disso é cabeçalho inválido e a
# lista nem é expandida (devin #212).
_MAX_SAMPLES_PER_MOOF = 250_000


# Tipos de bloco FLAC definidos: 0 STREAMINFO, 1 PADDING, 2 APPLICATION,
# 3 SEEKTABLE, 4 VORBIS_COMMENT, 5 CUESHEET, 6 PICTURE. 7-126 são
# reservados e 127 é inválido -- nenhum deles vira cabeçalho.
_NOMES_BLOCO = {
    0: "STREAMINFO",
    1: "PADDING",
    2: "APPLICATION",
    3: "SEEKTABLE",
    4: "VORBIS_COMMENT",
    5: "CUESHEET",
    6: "PICTURE",
}


def _iter_metadata_blocks(data: bytes):
    """Percorre blocos de metadata FLAC: yield (tipo, corpo)."""
    pos = 0
    while pos < len(data):
        if pos + 4 > len(data):
            raise DownloadError("bloco de metadata FLAC truncado no box dfLa")
        head = data[pos]
        length = int.from_bytes(data[pos + 1 : pos + 4], "big")
        end = pos + 4 + length
        if end > len(data):
            raise DownloadError("bloco de metadata FLAC truncado no box dfLa")
        yield head & 0x7F, data[pos + 4 : end]
        pos = end
        if head & 0x80:
            break


def _validar_ordem_blocos(parts: list[tuple[int, bytes]], consumido: int, total: int) -> None:
    """Rejeita layout de blocos que geraria FLAC inválido (erro nomeado).

    STREAMINFO primeiro, obrigatório e único; SEEKTABLE (quando vem no
    ``dfLa``) depois dele e com corpo múltiplo de 18 bytes (um ponto de
    seek); tipos reservados/inválidos e sobra após o último bloco fora.
    """
    if consumido != total:
        raise DownloadError("layout FLAC rejeitado: sobra após o último bloco de metadata no box dfLa")
    if not parts:
        raise DownloadError("layout FLAC rejeitado: dfLa sem STREAMINFO (nenhum bloco)")
    primeiro, corpo = parts[0]
    if primeiro != 0:
        nome = _NOMES_BLOCO.get(primeiro, f"tipo {primeiro}")
        if all(tipo != 0 for tipo, _corpo in parts):
            raise DownloadError(
                f"layout FLAC rejeitado: dfLa sem STREAMINFO (primeiro bloco é {nome}; "
                "STREAMINFO é o primeiro bloco, obrigatório)"
            )
        raise DownloadError(
            f"layout FLAC rejeitado: {nome} antes do STREAMINFO no box dfLa "
            "(STREAMINFO é o primeiro bloco, obrigatório)"
        )
    if len(corpo) != 34:
        raise DownloadError(
            f"layout FLAC rejeitado: STREAMINFO com {len(corpo)} bytes no box dfLa (esperado 34)"
        )
    vistos: set[int] = set()
    for tipo, corpo_bloco in parts:
        if tipo not in _NOMES_BLOCO:
            raise DownloadError(
                f"layout FLAC rejeitado: bloco de metadata tipo {tipo} reservado/inválido no box dfLa"
            )
        if tipo in (0, 3, 4, 5) and tipo in vistos:
            raise DownloadError(f"layout FLAC rejeitado: {_NOMES_BLOCO[tipo]} repetido no box dfLa")
        vistos.add(tipo)
        if tipo == 3 and len(corpo_bloco) % 18:
            raise DownloadError(
                "layout FLAC rejeitado: SEEKTABLE do dfLa com "
                f"{len(corpo_bloco)} bytes (não é múltiplo de 18 por ponto de seek)"
            )


def _seektable_body(points: list[tuple[int, int, int]]) -> bytes:
    """Corpo do bloco SEEKTABLE: (amostra, offset do quadro, amostras)."""
    out = bytearray()
    for sample, offset, frame_samples in points:
        out += sample.to_bytes(8, "big")
        out += offset.to_bytes(8, "big")
        out += min(frame_samples, 0xFFFF).to_bytes(2, "big")
    return bytes(out)


def build_flac_header(
    blocks: bytes,
    seek_points: Optional[list[tuple[int, int, int]]] = None,
    total_samples: Optional[int] = None,
) -> bytes:
    """``fLaC`` + blocos, flag 'último' só no último bloco.

    Com ``seek_points`` a SEEKTABLE gerada entra logo após o STREAMINFO
    (substituindo uma eventual tabela vinda no ``dfLa``); sem pontos os
    blocos originais são preservados como vieram. ``total_samples``
    completa o STREAMINFO quando ele vem zerado (streaming) e o total
    real foi contado quadro a quadro -- nunca sobrescreve total já
    declarado e divergente.
    """
    parts = list(_iter_metadata_blocks(blocks))
    _validar_ordem_blocos(parts, sum(4 + len(corpo) for _t, corpo in parts), len(blocks))
    if total_samples:
        si = bytearray(parts[0][1])
        packed = int.from_bytes(si[10:18], "big")
        declared = packed & 0xFFFFFFFFF
        if declared in (0, total_samples):
            packed = (packed & ~0xFFFFFFFFF) | (total_samples & 0xFFFFFFFFF)
            si[10:18] = packed.to_bytes(8, "big")
            parts[0] = (0, bytes(si))
    if seek_points:
        parts = [parts[0], (3, _seektable_body(seek_points))] + [p for p in parts[1:] if p[0] != 3]
    out = bytearray(b"fLaC")
    for i, (btype, body) in enumerate(parts):
        last = 0x80 if i == len(parts) - 1 else 0
        out += bytes([last | btype]) + len(body).to_bytes(3, "big") + body
    return bytes(out)


def parse_streaminfo(header: bytes) -> dict:
    """Extrai sample_rate/canais/bit_depth/total_samples do STREAMINFO."""
    si = header[8:42]  # 'fLaC'(4) + hdr(4) + 34 bytes
    if len(si) < 34:
        return {}
    packed = int.from_bytes(si[10:18], "big")
    sample_rate = (packed >> 44) & 0xFFFFF
    channels = ((packed >> 41) & 0x7) + 1
    bits = ((packed >> 36) & 0x1F) + 1
    total = packed & 0xFFFFFFFFF
    return {"sample_rate": sample_rate, "channels": channels, "bit_depth": bits, "total_samples": total}


def _blocks_from_moov(moov: bytes) -> bytes:
    """Blocos de metadata do ``dfLa``, com o box validado contra o moov.

    Procura candidatos ``dfLa`` e só aceita o que tem tamanho coerente
    com o ``moov`` e blocos que parseiam até o fim do payload -- um
    ``dfLa`` falso dentro de outro box não vira cabeçalho. Candidato
    coerente mas com layout fora de ordem (SEEKTABLE antes do
    STREAMINFO, sem STREAMINFO etc.) não é aceito nem vira FLAC
    inválido: se nenhum candidato válido aparecer, o erro nomeia o
    layout rejeitado p/ o chamador cair no fallback (ffmpeg copy).
    """
    start = 0
    layout_rejeitado: Optional[DownloadError] = None
    while True:
        idx = moov.find(b"dfLa", start)
        if idx < 4:
            if layout_rejeitado is not None:
                raise layout_rejeitado
            raise DownloadError("init do stream sem box dfLa (não é FLAC-em-MP4?)")
        start = idx + 4
        size = int.from_bytes(moov[idx - 4 : idx], "big")
        end = idx - 4 + size
        if size < 12 or end > len(moov):
            continue
        payload = moov[idx + 4 : end]
        blocks = payload[4:]  # pula version/flags do FullBox
        try:
            parts = list(_iter_metadata_blocks(blocks))
            consumed = sum(4 + len(body) for _t, body in parts)
            _validar_ordem_blocos(parts, consumed, len(blocks))
        except DownloadError as exc:
            # Só guarda o motivo de candidato coerente (tamanho dentro do
            # moov e blocos parseando até o fim); truncado pode ser falso.
            if "truncado" not in str(exc) and layout_rejeitado is None:
                layout_rejeitado = exc
            continue
        return blocks


def flac_header_from_moov(moov: bytes) -> bytes:
    return build_flac_header(_blocks_from_moov(moov))


def _read_box_header(f: BinaryIO, remaining: int) -> Optional[tuple[bytes, int, int]]:
    """Lê o header de um box: ``(tipo, tamanho_do_payload, tamanho_do_header)``."""
    hdr = f.read(8)
    if len(hdr) < 8:
        return None
    size = int.from_bytes(hdr[:4], "big")
    typ = hdr[4:8]
    hlen = 8
    if size == 1:
        ext = f.read(8)
        if len(ext) < 8:
            return None
        size, hlen = int.from_bytes(ext, "big"), 16
    elif size == 0:
        size = remaining
    if size < hlen:
        raise DownloadError("box MP4 corrompido")
    return typ, size - hlen, hlen


def _child_boxes(data: bytes):
    """Boxes filhos de um payload: yield (tipo, início, fim) do payload."""
    pos = 0
    while pos + 8 <= len(data):
        size = int.from_bytes(data[pos : pos + 4], "big")
        typ = data[pos + 4 : pos + 8]
        hlen = 8
        if size == 1:
            if pos + 16 > len(data):
                return
            size = int.from_bytes(data[pos + 8 : pos + 16], "big")
            hlen = 16
        elif size == 0:
            size = len(data) - pos
        if size < hlen or pos + size > len(data):
            return
        yield typ, pos + hlen, pos + size
        pos += size


def _default_sample_size_from_moov(moov: bytes) -> int:
    """``default_sample_size`` do ``trex`` (mvex), 0 se ausente.

    Fragmento pode herdar o tamanho do sample daqui e omitir os campos
    por sample no ``trun`` e o default no ``tfhd``.
    """
    for typ, ini, fim in _child_boxes(moov):
        if typ != b"mvex":
            continue
        for ttyp, tini, tfim in _child_boxes(moov[ini:fim]):
            if ttyp != b"trex":
                continue
            body = moov[ini + tini : ini + tfim]
            # version/flags + track_ID + description_index + duration + size
            if len(body) >= 20:
                return int.from_bytes(body[16:20], "big")
    return 0


def _sample_sizes_from_moof(
    moof: bytes, max_total_bytes: int = 0, trex_default_size: int = 0
) -> Optional[list[int]]:
    """Tamanhos dos samples (quadros) declarados nos ``trun`` do moof.

    ``None`` quando o layout não declara tamanhos utilizáveis -- o
    chamador degrada para validação/seek só no início de cada ``mdat``.
    Contagem impossível (declarada maior que o áudio que cabe no
    arquivo) também degrada: sem campos por sample, expandir a lista
    pela contagem do cabeçalho esgotaria a memória antes do fallback
    (devin #212).
    """
    sizes: list[int] = []
    for typ, ini, fim in _child_boxes(moof):
        if typ != b"traf":
            continue
        traf = moof[ini:fim]
        default_size: Optional[int] = trex_default_size or None
        truns: list[bytes] = []
        for ttyp, tini, tfim in _child_boxes(traf):
            if ttyp == b"tfhd":
                body = traf[tini:tfim]
                if len(body) < 8:
                    return None
                flags = int.from_bytes(body[1:4], "big")
                pos = 8  # version/flags + track_ID
                if flags & 0x000001:
                    pos += 8
                if flags & 0x000002:
                    pos += 4
                if flags & 0x000008:
                    pos += 4
                if flags & 0x000010:
                    if pos + 4 > len(body):
                        return None
                    default_size = int.from_bytes(body[pos : pos + 4], "big")
            elif ttyp == b"trun":
                truns.append(traf[tini:tfim])
        for body in truns:
            if len(body) < 8:
                return None
            flags = int.from_bytes(body[1:4], "big")
            count = int.from_bytes(body[4:8], "big")
            pos = 8
            if flags & 0x000001:
                pos += 4
            if flags & 0x000004:
                pos += 4
            entry = 0
            size_at: Optional[int] = None
            for bit in (0x000100, 0x000200, 0x000400, 0x000800):
                if flags & bit:
                    if bit == 0x000200:
                        size_at = entry
                    entry += 4
            if size_at is None and default_size is None:
                return None
            if pos + count * entry > len(body):
                return None
            if entry == 0 and (
                count > _MAX_SAMPLES_PER_MOOF
                or (max_total_bytes and count * int(default_size or 0) > max_total_bytes)
            ):
                return None
            for i in range(count):
                if size_at is not None:
                    at = pos + i * entry + size_at
                    sizes.append(int.from_bytes(body[at : at + 4], "big"))
                else:
                    sizes.append(int(default_size or 0))
    if not sizes or any(s <= 0 for s in sizes):
        return None
    return sizes


def _coded_number(data: bytes, pos: int) -> Optional[tuple[int, int]]:
    """Nº de quadro/amostra codificado estilo UTF-8 do cabeçalho FLAC."""
    if pos >= len(data):
        return None
    first = data[pos]
    if first < 0x80:
        return first, pos + 1
    extra = 0
    mask = 0x40
    while first & mask:
        extra += 1
        mask >>= 1
        if extra > 6:
            return None
    if extra == 0 or pos + extra >= len(data):
        return None
    value = first & (0x7F >> (extra + 1))
    for i in range(1, extra + 1):
        cont = data[pos + i]
        if cont & 0xC0 != 0x80:
            return None
        value = (value << 6) | (cont & 0x3F)
    return value, pos + extra + 1


def _frame_header(data: bytes) -> Optional[tuple[bool, int, Optional[int]]]:
    """(variável, nº codificado, blocksize) de um cabeçalho de quadro.

    ``None`` se o cabeçalho não parseia (o sync é validado à parte);
    blocksize ``None`` quando o código manda buscar no STREAMINFO e ele
    não fixa um tamanho único -- quem chama decide degradar.
    """
    if len(data) < 4:
        return None
    variable = bool(data[1] & 0x01)
    blocksize_code = data[2] >> 4
    sample_rate_code = data[2] & 0x0F
    if blocksize_code == 0 or sample_rate_code == 0x0F:
        return None
    coded = _coded_number(data, 4)
    if coded is None:
        return None
    number, pos = coded
    blocksize: Optional[int]
    if blocksize_code == 1:
        blocksize = 192
    elif 2 <= blocksize_code <= 5:
        blocksize = 576 << (blocksize_code - 2)
    elif blocksize_code == 6:
        if pos >= len(data):
            return None
        blocksize = data[pos] + 1
        pos += 1
    elif blocksize_code == 7:
        if pos + 2 > len(data):
            return None
        blocksize = int.from_bytes(data[pos : pos + 2], "big") + 1
        pos += 2
    else:
        blocksize = 256 << (blocksize_code - 8)
    return variable, number, blocksize


def _sync_ok(data: bytes) -> bool:
    return len(data) >= 2 and data[0] == 0xFF and data[1] & 0xFE == 0xF8


class _SeekMap:
    """Acumula pontos de seek a partir dos quadros mapeados.

    Dois modos: quadro a quadro (``trun`` declarou todos os tamanhos) ou
    só início de segmento (sem ``trun``). Qualquer inconsistência --
    cabeçalho ilegível, nº de amostra divergente do acumulado, ordem
    quebrada -- desliga a tabela inteira: melhor sem SEEKTABLE do que
    com ponto errado. O remux em si continua.
    """

    def __init__(self, sample_rate: int, total_declared: int) -> None:
        interval = max(sample_rate, 1) * _SEEK_INTERVAL_S
        if total_declared > interval * _MAX_SEEK_POINTS:
            interval = total_declared // _MAX_SEEK_POINTS + 1
        self._interval = interval
        self._next_at = 0
        self.points: list[tuple[int, int, int]] = []
        self.total_samples = 0
        self.complete = True  # todos os quadros mapeados e contados
        self._usable = sample_rate > 0
        self._fixed_blocksize: Optional[int] = None

    def fixed_sample(self, frame_number: int, blocksize: Optional[int]) -> Optional[int]:
        """Amostra absoluta de quadro de blocking fixo, ou ``None``.

        Com a contagem completa o acumulado manda; com segmento anterior
        não mapeado (ex.: tamanho herdado do ``trex``), o rótulo sai do
        nº do quadro × blocksize fixo verificado -- usar o acumulado
        incompleto deslocaria o ponto (devin #212). Blocksize divergente
        (último quadro menor) usa o fixo já visto p/ rotular.
        """
        if blocksize and self._fixed_blocksize is None:
            self._fixed_blocksize = blocksize
        if self.complete:
            return self.total_samples
        if self._fixed_blocksize:
            return frame_number * self._fixed_blocksize
        return None

    def frame(self, sample: int, offset: int, blocksize: Optional[int]) -> None:
        if not self._usable:
            return
        if self.points and sample <= self.points[-1][0] and sample != 0:
            self._usable = False
            return
        if sample >= self._next_at and blocksize:
            self.points.append((sample, offset, blocksize))
            self._next_at = sample + self._interval

    def finish(self) -> list[tuple[int, int, int]]:
        if not self._usable or not self.points or self.points[0][0] != 0:
            return []
        return self.points


def remux_fmp4_flac(src: str, dst: str) -> dict:
    """Converte ``src`` (fMP4 com FLAC) em FLAC nativo ``dst``.

    Devolve ``{"sample_rate", "bit_depth", "channels", "total_samples",
    "seek_points"}``. Em erro remove ``dst`` parcial e levanta
    ``DownloadError``.
    """
    total = os.path.getsize(src)
    info: dict = {}
    try:
        with open(src, "rb") as f:
            blocks: Optional[bytes] = None
            trex_default_size = 0
            mdats: list[tuple[int, int]] = []  # (offset do payload, tamanho)
            pending_sizes: list[int] = []
            seek: Optional[_SeekMap] = None
            audio_offset = 0  # offset no fluxo de quadros (sem cabeçalho)
            segment = 0
            while True:
                start = f.tell()
                box = _read_box_header(f, total - start)
                if box is None:
                    break
                typ, payload, _hlen = box
                payload_at = f.tell()
                if typ == b"moov":
                    if blocks is None:
                        moov = f.read(payload)
                        blocks = _blocks_from_moov(moov)
                        trex_default_size = _default_sample_size_from_moov(moov)
                        info = parse_streaminfo(build_flac_header(blocks))
                        seek = _SeekMap(info.get("sample_rate", 0), info.get("total_samples", 0))
                    # moov repetido (init reenviado no meio) é ignorado:
                    # reescrever o cabeçalho no meio do áudio corromperia
                    # o FLAC. O primeiro init manda.
                    f.seek(payload_at + payload)
                elif typ == b"moof":
                    sizes = _sample_sizes_from_moof(f.read(payload), total, trex_default_size)
                    if sizes is None:
                        pending_sizes = []
                        if seek is not None:
                            seek.complete = False
                    elif len(pending_sizes) + len(sizes) > _MAX_SAMPLES_PER_MOOF:
                        pending_sizes = []
                        if seek is not None:
                            seek.complete = False
                    else:
                        pending_sizes.extend(sizes)
                elif typ == b"mdat":
                    if blocks is None or seek is None:
                        raise DownloadError("mdat antes do init (moov)")
                    segment += 1
                    if payload:
                        _map_segment(f, payload_at, payload, pending_sizes, seek, audio_offset, segment)
                        mdats.append((payload_at, payload))
                        audio_offset += payload
                    pending_sizes = []
                    f.seek(payload_at + payload)
                else:
                    f.seek(payload, os.SEEK_CUR)
            if blocks is None or not mdats:
                raise DownloadError("nenhum áudio encontrado no fMP4")
            assert seek is not None  # blocks presente => seek criado junto
            points = seek.finish()
            counted = seek.total_samples if seek.complete and seek.total_samples else None
            header = build_flac_header(blocks, points or None, counted)
            info = parse_streaminfo(header)
            info["seek_points"] = len(points)
            with open(dst, "wb") as out:
                out.write(header)
                for offset, length in mdats:
                    f.seek(offset)
                    left = length
                    while left > 0:
                        chunk = f.read(min(_CHUNK, left))
                        if not chunk:
                            raise DownloadError("mdat truncado")
                        out.write(chunk)
                        left -= len(chunk)
        return info
    except (OSError, DownloadError) as exc:
        try:
            os.remove(dst)
        except OSError:
            pass
        if isinstance(exc, DownloadError):
            raise
        raise DownloadError(f"remux falhou: {exc}") from exc


def _map_segment(
    f: BinaryIO,
    payload_at: int,
    payload: int,
    sizes: list[int],
    seek: _SeekMap,
    audio_offset: int,
    segment: int,
) -> None:
    """Valida sync e mapeia os quadros de um ``mdat`` p/ a SEEKTABLE."""
    if sizes and sum(sizes) == payload:
        pos = payload_at
        offset = audio_offset
        for size in sizes:
            f.seek(pos)
            head = f.read(min(_FRAME_HEADER_MAX, size))
            if not _sync_ok(head):
                raise DownloadError(
                    f"sample sem sync FLAC no segmento {segment} "
                    "(layout inesperado; não é quadro FLAC inteiro)"
                )
            parsed = _frame_header(head)
            if parsed is None:
                seek.complete = False
                seek._usable = False
            else:
                variable, number, blocksize = parsed
                if variable:
                    if seek.complete and number != seek.total_samples:
                        # Nº de amostra divergente do acumulado: tabela
                        # e total contado não são confiáveis, mas o
                        # áudio copia igual.
                        seek._usable = False
                        seek.complete = False
                    sample = number
                else:
                    absoluto = seek.fixed_sample(number, blocksize)
                    if absoluto is None:
                        seek._usable = False
                        absoluto = seek.total_samples
                    sample = absoluto
                seek.frame(sample, offset, blocksize)
                if blocksize:
                    seek.total_samples += blocksize
                else:
                    seek.complete = False
            pos += size
            offset += size
        return
    # Sem tamanhos declarados (ou divergentes do mdat): valida o sync do
    # primeiro quadro e só oferece ponto de seek no início do segmento,
    # com o nº de amostra que o próprio quadro declara (variável).
    seek.complete = False
    f.seek(payload_at)
    head = f.read(min(_FRAME_HEADER_MAX, payload))
    if not _sync_ok(head):
        raise DownloadError(
            f"mdat sem sync FLAC no segmento {segment} (layout inesperado; não é quadro FLAC inteiro)"
        )
    parsed = _frame_header(head)
    if parsed is not None and parsed[0]:
        seek.frame(parsed[1], audio_offset, parsed[2])
    elif parsed is not None:
        absoluto = seek.fixed_sample(parsed[1], parsed[2])
        if absoluto is not None:
            seek.frame(absoluto, audio_offset, parsed[2])
        elif audio_offset:
            # Sem nº de amostra absoluto não dá p/ posicionar o ponto.
            seek._usable = False
        else:
            seek.frame(0, 0, parsed[2])
    elif audio_offset:
        seek._usable = False
    else:
        seek.frame(0, 0, None)
