"""Remux MPEG-TS (H.264 + AAC) para MP4 em Python puro.

O HLS de vídeo do Tidal entrega segmentos MPEG-TS. Sem ffmpeg (a-Shell),
o vídeo ficava ``.ts``; aqui o contêiner é trocado sem re-encode: demux
dos pacotes TS/PES, amostras H.264 (Annex B -> length-prefixed, SPS/PPS
no ``avcC``) e AAC (ADTS -> quadros crus, ``esds``) e escrita das caixas
MP4 (``ftyp``/``mdat``/``moov``). Codec fora de H.264/AAC levanta
``DownloadError`` -- quem chama tenta o ffmpeg e, sem ele, falha o item
em vez de entregar TS como final.
"""

from __future__ import annotations

import contextlib
import os
import struct
from dataclasses import dataclass, field

from tidal_dl.nucleo.exceptions import DownloadError

_TAMANHO_PACOTE = 188
_TIPO_H264 = 0x1B
_TIPO_AAC_ADTS = 0x0F
# stream_types de áudio que este remux NÃO sabe preservar (AAC-LATM,
# AC-3/E-AC-3, DTS, MP2/MP3, dados privados de PES -- onde mora o AC-3
# de DVB -- etc.): presentes na PMT, o remux falha p/ quem chama tentar
# o ffmpeg, em vez de publicar um MP4 mudo como se fosse completo.
_TIPOS_AUDIO_NAO_SUPORTADO = frozenset(
    {0x03, 0x04, 0x06, 0x11, 0x81, 0x82, 0x83, 0x84, 0x85, 0x86, 0x87, 0x8A, 0xA0, 0xA1, 0xA2}
)
_TAXAS_AAC = (96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350)


@dataclass
class _Amostra:
    dados: bytes
    dts: int  # relógio de 90 kHz do TS
    pts: int
    chave: bool = False


@dataclass
class _Trilha:
    tipo: str  # "video" | "audio"
    amostras: list[_Amostra] = field(default_factory=list)
    sps: bytes = b""
    pps: bytes = b""
    largura: int = 0
    altura: int = 0
    taxa: int = 0
    canais: int = 0
    perfil_aac: int = 2


def _caixa(tipo: bytes, conteudo: bytes) -> bytes:
    return struct.pack(">I", len(conteudo) + 8) + tipo + conteudo


def _caixa_full(tipo: bytes, versao: int, flags: int, conteudo: bytes) -> bytes:
    return _caixa(tipo, bytes([versao]) + flags.to_bytes(3, "big") + conteudo)


# -- demux TS/PES ----------------------------------------------------------


def _pids_pmt(dados: bytes) -> dict[int, int]:
    """PID -> stream_type, lendo PAT (PID 0) e a PMT apontada."""
    pmt_pid = None
    tipos: dict[int, int] = {}
    for inicio in range(0, len(dados) - _TAMANHO_PACOTE + 1, _TAMANHO_PACOTE):
        pacote = dados[inicio : inicio + _TAMANHO_PACOTE]
        if pacote[0] != 0x47:
            continue
        pusi = bool(pacote[1] & 0x40)
        pid = ((pacote[1] & 0x1F) << 8) | pacote[2]
        adaptacao = (pacote[3] >> 4) & 0x3
        pos = 4
        if adaptacao in (2, 3):
            pos += 1 + pacote[4]
        if adaptacao == 2 or pos >= _TAMANHO_PACOTE or not pusi:
            continue
        carga = pacote[pos:]
        if pid == 0 and pmt_pid is None:
            ponteiro = carga[0]
            secao = carga[1 + ponteiro :]
            if len(secao) >= 12 and secao[0] == 0x00:
                tamanho = ((secao[1] & 0x0F) << 8) | secao[2]
                fim = min(len(secao), 3 + tamanho - 4)
                for i in range(8, fim - 3, 4):
                    programa = (secao[i] << 8) | secao[i + 1]
                    if programa:
                        pmt_pid = ((secao[i + 2] & 0x1F) << 8) | secao[i + 3]
        elif pmt_pid is not None and pid == pmt_pid and not tipos:
            ponteiro = carga[0]
            secao = carga[1 + ponteiro :]
            if len(secao) >= 12 and secao[0] == 0x02:
                tamanho = ((secao[1] & 0x0F) << 8) | secao[2]
                info_programa = ((secao[10] & 0x0F) << 8) | secao[11]
                i = 12 + info_programa
                fim = min(len(secao), 3 + tamanho - 4)
                while i + 5 <= fim:
                    tipo = secao[i]
                    pid_fluxo = ((secao[i + 1] & 0x1F) << 8) | secao[i + 2]
                    info = ((secao[i + 3] & 0x0F) << 8) | secao[i + 4]
                    tipos[pid_fluxo] = tipo
                    i += 5 + info
            if tipos:
                break
    return tipos


def _pes_por_pid(dados: bytes, pids: set[int]) -> dict[int, list[tuple[int, int, bytes]]]:
    """PID -> [(pts, dts, carga)] remontando os PES dos pacotes TS."""
    abertos: dict[int, bytearray] = {}
    cabecalhos: dict[int, tuple[int, int]] = {}
    prontos: dict[int, list[tuple[int, int, bytes]]] = {pid: [] for pid in pids}

    def fechar(pid: int) -> None:
        if pid in abertos and abertos[pid]:
            pts, dts = cabecalhos.get(pid, (0, 0))
            prontos[pid].append((pts, dts, bytes(abertos[pid])))
        abertos.pop(pid, None)

    for inicio in range(0, len(dados) - _TAMANHO_PACOTE + 1, _TAMANHO_PACOTE):
        pacote = dados[inicio : inicio + _TAMANHO_PACOTE]
        if pacote[0] != 0x47:
            continue
        pusi = bool(pacote[1] & 0x40)
        pid = ((pacote[1] & 0x1F) << 8) | pacote[2]
        if pid not in pids:
            continue
        adaptacao = (pacote[3] >> 4) & 0x3
        pos = 4
        if adaptacao in (2, 3):
            pos += 1 + pacote[4]
        if adaptacao == 2 or pos >= _TAMANHO_PACOTE:
            continue
        carga = pacote[pos:]
        if pusi:
            fechar(pid)
            if len(carga) < 9 or carga[:3] != b"\x00\x00\x01":
                continue
            flags = carga[7]
            tamanho_cab = carga[8]
            pts = dts = 0

            def _tempo(bruto: bytes) -> int:
                return (
                    ((bruto[0] >> 1) & 0x7) << 30
                    | bruto[1] << 22
                    | ((bruto[2] >> 1) & 0x7F) << 15
                    | bruto[3] << 7
                    | ((bruto[4] >> 1) & 0x7F)
                )

            if flags & 0x80 and len(carga) >= 14:
                pts = _tempo(carga[9:14])
                dts = pts
            if flags & 0x40 and len(carga) >= 19:
                dts = _tempo(carga[14:19])
            cabecalhos[pid] = (pts, dts)
            abertos[pid] = bytearray(carga[9 + tamanho_cab :])
        elif pid in abertos:
            abertos[pid] += carga
    for pid in list(abertos):
        fechar(pid)
    return prontos


# -- H.264 -----------------------------------------------------------------


class _Bits:
    def __init__(self, dados: bytes) -> None:
        # Remove emulation prevention (00 00 03 -> 00 00).
        self.dados = dados.replace(b"\x00\x00\x03", b"\x00\x00")
        self.pos = 0

    def bit(self) -> int:
        byte = self.dados[self.pos // 8]
        valor = (byte >> (7 - self.pos % 8)) & 1
        self.pos += 1
        return valor

    def bits(self, n: int) -> int:
        valor = 0
        for _ in range(n):
            valor = (valor << 1) | self.bit()
        return valor

    def ue(self) -> int:
        zeros = 0
        while self.bit() == 0:
            zeros += 1
        return (1 << zeros) - 1 + self.bits(zeros)

    def se(self) -> int:
        codigo = self.ue()
        return (codigo + 1) // 2 if codigo % 2 else -(codigo // 2)


def _dimensoes_sps(sps: bytes) -> tuple[int, int]:
    bits = _Bits(sps[1:])
    perfil = bits.bits(8)
    bits.bits(16)  # constraint flags + level
    bits.ue()  # sps id
    chroma = 1
    if perfil in (100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135):
        chroma = bits.ue()
        if chroma == 3:
            bits.bit()
        bits.ue()  # bit_depth_luma_minus8
        bits.ue()  # bit_depth_chroma_minus8
        bits.bit()  # qpprime
        if bits.bit():  # seq_scaling_matrix_present
            for i in range(8 if chroma != 3 else 12):
                if bits.bit():
                    tamanho = 16 if i < 6 else 64
                    ultimo = proximo = 8
                    for _ in range(tamanho):
                        if proximo:
                            delta = bits.se()
                            proximo = (ultimo + delta + 256) % 256
                        ultimo = proximo or ultimo
    bits.ue()  # log2_max_frame_num_minus4
    ordem = bits.ue()
    if ordem == 0:
        bits.ue()
    elif ordem == 1:
        bits.bit()
        bits.se()
        bits.se()
        for _ in range(bits.ue()):
            bits.se()
    bits.ue()  # max_num_ref_frames
    bits.bit()  # gaps
    largura_mbs = bits.ue() + 1
    altura_mbs = bits.ue() + 1
    frame_mbs_only = bits.bit()
    if not frame_mbs_only:
        bits.bit()  # mb_adaptive_frame_field
    bits.bit()  # direct_8x8
    crop = (0, 0, 0, 0)
    if bits.bit():
        crop = (bits.ue(), bits.ue(), bits.ue(), bits.ue())
    largura = largura_mbs * 16 - (crop[0] + crop[1]) * 2
    altura = (2 - frame_mbs_only) * altura_mbs * 16 - (crop[2] + crop[3]) * 2 * (2 - frame_mbs_only)
    return largura, altura


def _nals(dados: bytes) -> list[bytes]:
    saida = []
    pos = 0
    while True:
        i = dados.find(b"\x00\x00\x01", pos)
        if i < 0:
            break
        inicio = i + 3
        j = dados.find(b"\x00\x00\x01", inicio)
        fim = len(dados) if j < 0 else j
        # O zero extra do código de 4 bytes pertence ao próximo início.
        if fim > inicio and dados[fim - 1] == 0 and j >= 0:
            fim -= 1
        if fim > inicio:
            saida.append(dados[inicio:fim])
        if j < 0:
            break
        pos = j
    return saida


def _trilha_video(pes: list[tuple[int, int, bytes]]) -> _Trilha:
    trilha = _Trilha("video")
    for pts, dts, carga in pes:
        partes = []
        chave = False
        for nal in _nals(carga):
            tipo = nal[0] & 0x1F
            if tipo == 7 and not trilha.sps:
                trilha.sps = nal
            elif tipo == 8 and not trilha.pps:
                trilha.pps = nal
            elif tipo in (1, 5):
                chave = chave or tipo == 5
                partes.append(struct.pack(">I", len(nal)) + nal)
            elif tipo == 6:  # SEI fica na amostra
                partes.append(struct.pack(">I", len(nal)) + nal)
        if partes:
            trilha.amostras.append(_Amostra(b"".join(partes), dts or pts, pts, chave))
    if not trilha.amostras or not trilha.sps or not trilha.pps:
        raise DownloadError("vídeo TS sem H.264 completo (SPS/PPS/amostras)")
    trilha.largura, trilha.altura = _dimensoes_sps(trilha.sps)
    return trilha


def _trilha_audio(pes: list[tuple[int, int, bytes]]) -> _Trilha:
    trilha = _Trilha("audio")
    for pts, _dts, carga in pes:
        pos = 0
        indice = 0
        while pos + 7 <= len(carga):
            if carga[pos] != 0xFF or (carga[pos + 1] & 0xF0) != 0xF0:
                pos += 1
                continue
            sem_crc = carga[pos + 1] & 0x01
            perfil = ((carga[pos + 2] >> 6) & 0x3) + 1
            taxa_idx = (carga[pos + 2] >> 2) & 0x0F
            canais = ((carga[pos + 2] & 0x01) << 2) | (carga[pos + 3] >> 6)
            tamanho = ((carga[pos + 3] & 0x03) << 11) | (carga[pos + 4] << 3) | (carga[pos + 5] >> 5)
            cab = 7 if sem_crc else 9
            if tamanho < cab or taxa_idx >= len(_TAXAS_AAC) or pos + tamanho > len(carga):
                break
            taxa = _TAXAS_AAC[taxa_idx]
            if not trilha.taxa:
                trilha.taxa, trilha.canais, trilha.perfil_aac = taxa, canais or 2, perfil
            inicio = pts + indice * 1024 * 90000 // taxa
            trilha.amostras.append(_Amostra(carga[pos + cab : pos + tamanho], inicio, inicio))
            pos += tamanho
            indice += 1
    if not trilha.amostras:
        raise DownloadError("áudio TS sem quadros AAC (ADTS)")
    return trilha


# -- caixas MP4 ------------------------------------------------------------


def _duracoes(amostras: list[_Amostra], escala: int, padrao: int) -> list[int]:
    """Duração de cada amostra na escala da trilha (diff de DTS)."""
    duracoes = []
    for i, amostra in enumerate(amostras):
        if i + 1 < len(amostras):
            diff = amostras[i + 1].dts - amostra.dts
            duracoes.append(max(1, round(diff * escala / 90000)) if diff > 0 else padrao)
        else:
            duracoes.append(duracoes[-1] if duracoes else padrao)
    return duracoes


def _stts(duracoes: list[int]) -> bytes:
    entradas: list[list[int]] = []
    for duracao in duracoes:
        if entradas and entradas[-1][1] == duracao:
            entradas[-1][0] += 1
        else:
            entradas.append([1, duracao])
    corpo = struct.pack(">I", len(entradas)) + b"".join(struct.pack(">II", n, d) for n, d in entradas)
    return _caixa_full(b"stts", 0, 0, corpo)


def _ctts(amostras: list[_Amostra], escala: int) -> bytes:
    deslocamentos = [round((a.pts - a.dts) * escala / 90000) for a in amostras]
    if not any(deslocamentos):
        return b""
    minimo = min(deslocamentos)
    entradas: list[list[int]] = []
    for valor in deslocamentos:
        valor -= minimo
        if entradas and entradas[-1][1] == valor:
            entradas[-1][0] += 1
        else:
            entradas.append([1, valor])
    corpo = struct.pack(">I", len(entradas)) + b"".join(struct.pack(">II", n, d) for n, d in entradas)
    return _caixa_full(b"ctts", 0, 0, corpo)


def _stsd_video(trilha: _Trilha) -> bytes:
    avcc = (
        bytes([1, trilha.sps[1], trilha.sps[2], trilha.sps[3], 0xFF, 0xE1])
        + struct.pack(">H", len(trilha.sps))
        + trilha.sps
        + bytes([1])
        + struct.pack(">H", len(trilha.pps))
        + trilha.pps
    )
    avc1 = (
        b"\x00" * 6
        + struct.pack(">H", 1)
        + b"\x00" * 16
        + struct.pack(">HH", trilha.largura, trilha.altura)
        + struct.pack(">II", 0x00480000, 0x00480000)
        + b"\x00" * 4
        + struct.pack(">H", 1)
        + b"\x00" * 32
        + struct.pack(">Hh", 0x18, -1)
        + _caixa(b"avcC", avcc)
    )
    return _caixa_full(b"stsd", 0, 0, struct.pack(">I", 1) + _caixa(b"avc1", avc1))


def _descritor(tag: int, conteudo: bytes) -> bytes:
    tamanho = len(conteudo)
    codificado = bytes(
        [
            0x80 | ((tamanho >> 21) & 0x7F),
            0x80 | ((tamanho >> 14) & 0x7F),
            0x80 | ((tamanho >> 7) & 0x7F),
            tamanho & 0x7F,
        ]
    )
    return bytes([tag]) + codificado + conteudo


def _stsd_audio(trilha: _Trilha) -> bytes:
    taxa_idx = _TAXAS_AAC.index(trilha.taxa)
    asc = bytes([(trilha.perfil_aac << 3) | (taxa_idx >> 1), ((taxa_idx & 1) << 7) | (trilha.canais << 3)])
    esds = _descritor(
        0x03,
        b"\x00\x00\x00"
        + _descritor(
            0x04,
            bytes([0x40, 0x15]) + b"\x00\x00\x00" + struct.pack(">II", 0, 0) + _descritor(0x05, asc),
        )
        + _descritor(0x06, b"\x02"),
    )
    mp4a = (
        b"\x00" * 6
        + struct.pack(">H", 1)
        + b"\x00" * 8
        + struct.pack(">HH", trilha.canais, 16)
        + b"\x00" * 4
        + struct.pack(">I", trilha.taxa << 16)
        + _caixa_full(b"esds", 0, 0, esds)
    )
    return _caixa_full(b"stsd", 0, 0, struct.pack(">I", 1) + _caixa(b"mp4a", mp4a))


def _trak(trilha: _Trilha, numero: int, deslocamentos: list[int], origem: int) -> bytes:
    video = trilha.tipo == "video"
    escala = 90000 if video else trilha.taxa
    padrao = 3600 if video else 1024
    duracoes = _duracoes(trilha.amostras, escala, padrao)
    duracao_trilha = sum(duracoes)
    inicio = round((trilha.amostras[0].dts - origem) * escala / 90000)
    duracao_filme = round((inicio + duracao_trilha) * 1000 / escala)

    tkhd = _caixa_full(
        b"tkhd",
        0,
        0x000007,
        struct.pack(">IIII", 0, 0, numero, 0)
        + struct.pack(">I", duracao_filme)
        + b"\x00" * 8
        + struct.pack(">hhhh", 0, 0, 0x0100 if video else 0, 0)
        + struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)
        + struct.pack(">II", (trilha.largura << 16) if video else 0, (trilha.altura << 16) if video else 0),
    )
    mdhd = _caixa_full(b"mdhd", 0, 0, struct.pack(">IIIIHH", 0, 0, escala, duracao_trilha, 0x55C4, 0))
    hdlr = _caixa_full(
        b"hdlr",
        0,
        0,
        struct.pack(">I", 0)
        + (b"vide" if video else b"soun")
        + b"\x00" * 12
        + (b"VideoHandler\x00" if video else b"SoundHandler\x00"),
    )
    cabecalho_midia = (
        _caixa_full(b"vmhd", 0, 1, struct.pack(">HHHH", 0, 0, 0, 0))
        if video
        else _caixa_full(b"smhd", 0, 0, struct.pack(">HH", 0, 0))
    )
    dinf = _caixa(
        b"dinf",
        _caixa_full(b"dref", 0, 0, struct.pack(">I", 1) + _caixa_full(b"url ", 0, 1, b"")),
    )
    stsc = _caixa_full(b"stsc", 0, 0, struct.pack(">IIII", 1, 1, 1, 1))
    stsz = _caixa_full(
        b"stsz",
        0,
        0,
        struct.pack(">II", 0, len(trilha.amostras))
        + b"".join(struct.pack(">I", len(a.dados)) for a in trilha.amostras),
    )
    if deslocamentos and deslocamentos[-1] > 0xFFFFFFFF:
        stco = _caixa_full(
            b"co64",
            0,
            0,
            struct.pack(">I", len(deslocamentos)) + b"".join(struct.pack(">Q", o) for o in deslocamentos),
        )
    else:
        stco = _caixa_full(
            b"stco",
            0,
            0,
            struct.pack(">I", len(deslocamentos)) + b"".join(struct.pack(">I", o) for o in deslocamentos),
        )
    stss = b""
    if video:
        chaves = [i + 1 for i, a in enumerate(trilha.amostras) if a.chave]
        if chaves and len(chaves) < len(trilha.amostras):
            stss = _caixa_full(
                b"stss",
                0,
                0,
                struct.pack(">I", len(chaves)) + b"".join(struct.pack(">I", n) for n in chaves),
            )
    stbl = _caixa(
        b"stbl",
        (_stsd_video(trilha) if video else _stsd_audio(trilha))
        + _stts(duracoes)
        + _ctts(trilha.amostras, escala)
        + stss
        + stsc
        + stsz
        + stco,
    )
    minf = _caixa(b"minf", cabecalho_midia + dinf + stbl)
    mdia = _caixa(b"mdia", mdhd + hdlr + minf)
    # Edit list: atrasa a trilha que começa depois da origem comum.
    edts = b""
    if inicio > 0:
        atraso_ms = round(inicio * 1000 / escala)
        edts = _caixa(
            b"edts",
            _caixa_full(
                b"elst",
                0,
                0,
                struct.pack(">IIIhH", 2, atraso_ms, 0xFFFFFFFF, 0, 0)
                + struct.pack(">IIhH", duracao_filme - atraso_ms, 0, 1, 0),
            ),
        )
    return _caixa(b"trak", tkhd + edts + mdia)


def remux_ts_mp4(src: str, dst: str) -> None:
    """Converte o MPEG-TS ``src`` em MP4 ``dst`` sem re-encode."""
    with open(src, "rb") as fh:
        dados = fh.read()
    if len(dados) < _TAMANHO_PACOTE or dados[0] != 0x47:
        raise DownloadError("arquivo de vídeo não é MPEG-TS")
    tipos = _pids_pmt(dados)
    pids_video = [pid for pid, t in tipos.items() if t == _TIPO_H264]
    pids_audio = [pid for pid, t in tipos.items() if t == _TIPO_AAC_ADTS]
    # Áudio presente mas não preservável (ou trilha repetida, que seria
    # descartada em silêncio): falhar aqui aciona o fallback p/ ffmpeg;
    # sem ele, o item falha honesto em vez de virar MP4 mudo registrado
    # como bom e pulado nos próximos downloads.
    nao_suportado = sorted(t for t in tipos.values() if t in _TIPOS_AUDIO_NAO_SUPORTADO)
    if nao_suportado:
        raise DownloadError(
            "vídeo TS com áudio não suportado pelo remux Python "
            f"(stream_types: {[hex(t) for t in nao_suportado]}); "
            "só AAC-ADTS (0x0f) é preservado"
        )
    if len(pids_video) > 1 or len(pids_audio) > 1:
        raise DownloadError(
            "vídeo TS com trilhas repetidas "
            f"({len(pids_video)} de vídeo, {len(pids_audio)} de áudio); "
            "o remux Python preserva uma de cada"
        )
    pid_video = pids_video[0] if pids_video else None
    pid_audio = pids_audio[0] if pids_audio else None
    if pid_video is None:
        raise DownloadError(f"vídeo TS sem H.264 (stream_types: {sorted(tipos.values())})")
    pids = {pid_video} | ({pid_audio} if pid_audio is not None else set())
    pes = _pes_por_pid(dados, pids)
    trilhas = [_trilha_video(pes[pid_video])]
    if pid_audio is not None:
        trilhas.append(_trilha_audio(pes[pid_audio]))
    for trilha in trilhas:
        trilha.amostras.sort(key=lambda a: a.dts)
    origem = min(t.amostras[0].dts for t in trilhas)

    ftyp = _caixa(b"ftyp", b"isom" + struct.pack(">I", 0x200) + b"isomiso2avc1mp41")
    # Amostras intercaladas por DTS; um chunk por amostra.
    ordem = sorted(
        ((a.dts, i, j) for i, t in enumerate(trilhas) for j, a in enumerate(t.amostras)),
    )
    pares: list[list[tuple[int, int]]] = [[] for _ in trilhas]
    posicao = len(ftyp) + 8  # cabeçalho do mdat
    for _dts, i, j in ordem:
        pares[i].append((j, posicao))
        posicao += len(trilhas[i].amostras[j].dados)
    deslocamentos = [[offset for _j, offset in sorted(p)] for p in pares]
    duracao_ms = 0
    for trilha in trilhas:
        escala = 90000 if trilha.tipo == "video" else trilha.taxa
        duracoes = _duracoes(trilha.amostras, escala, 3600 if trilha.tipo == "video" else 1024)
        fim = round((trilha.amostras[0].dts - origem) * 1000 / 90000) + round(sum(duracoes) * 1000 / escala)
        duracao_ms = max(duracao_ms, fim)
    mvhd = _caixa_full(
        b"mvhd",
        0,
        0,
        struct.pack(">IIII", 0, 0, 1000, duracao_ms)
        + struct.pack(">Ih", 0x00010000, 0x0100)
        + b"\x00" * 10
        + struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)
        + b"\x00" * 24
        + struct.pack(">I", len(trilhas) + 1),
    )
    moov = _caixa(
        b"moov",
        mvhd + b"".join(_trak(t, i + 1, deslocamentos[i], origem) for i, t in enumerate(trilhas)),
    )
    temporario = dst + ".parcial"
    try:
        with open(temporario, "wb") as fh:
            fh.write(ftyp)
            tamanho_mdat = sum(len(a.dados) for t in trilhas for a in t.amostras) + 8
            fh.write(struct.pack(">I", tamanho_mdat) + b"mdat")
            for _dts, i, j in ordem:
                fh.write(trilhas[i].amostras[j].dados)
            fh.write(moov)
        os.replace(temporario, dst)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(temporario)
        raise
