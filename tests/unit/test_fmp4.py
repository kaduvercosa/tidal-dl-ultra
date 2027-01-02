"""Testes do remux Python puro FLAC-em-fMP4 -> FLAC.

Critério soundspan: cada sample do segmento é um quadro FLAC inteiro,
então o remux valida o sync de cada quadro, gera SEEKTABLE a partir do
nº de amostra/blocksize dos cabeçalhos e copia os quadros verbatim --
amostras idênticas, sem recodificar.
"""

import hashlib
import os
import shutil
import struct
import subprocess
from pathlib import Path

import pytest
from fakes import box, make_flac_frame, make_init, make_segment, make_segment_frames
from tidal_dl.exceptions import DownloadError

from tidal_dl import fmp4


def _write(tmp_path, data, name="a.mp4"):
    p = tmp_path / name
    p.write_bytes(data)
    return str(p)


def _pcm(samples: int, seed: int = 0) -> bytes:
    """PCM estéreo 16-bit determinístico (L/R distintos)."""
    out = bytearray()
    for i in range(samples):
        out += struct.pack(">hh", (seed + i * 37) % 20000 - 10000, (seed + i * 91) % 20000 - 10000)
    return bytes(out)


def _blocks(data: bytes):
    """Blocos de metadata de um FLAC: [(tipo, corpo)], e onde o áudio começa."""
    assert data[:4] == b"fLaC"
    pos, parts = 4, []
    while True:
        head = data[pos]
        length = int.from_bytes(data[pos + 1 : pos + 4], "big")
        parts.append((head & 0x7F, data[pos + 4 : pos + 4 + length]))
        pos += 4 + length
        if head & 0x80:
            return parts, pos


def _seek_points(data: bytes):
    parts, audio_at = _blocks(data)
    for tipo, corpo in parts:
        if tipo == 3:
            pontos = [
                (
                    int.from_bytes(corpo[i : i + 8], "big"),
                    int.from_bytes(corpo[i + 8 : i + 16], "big"),
                    int.from_bytes(corpo[i + 16 : i + 18], "big"),
                )
                for i in range(0, len(corpo), 18)
            ]
            return pontos, audio_at
    return [], audio_at


def test_remux_devolve_streaminfo_e_frames_em_ordem(tmp_path):
    frames = [make_flac_frame(_pcm(300, s), s * 300) for s in range(3)]
    data = make_init(96000, 2, 24, total_samples=900) + b"".join(
        make_segment_frames([f], i * 300) for i, f in enumerate(frames)
    )
    src, dst = _write(tmp_path, data), str(tmp_path / "a.flac")
    info = fmp4.remux_fmp4_flac(src, dst)
    assert (info["sample_rate"], info["bit_depth"], info["channels"]) == (96000, 24, 2)
    out = Path(dst).read_bytes()
    _pontos, audio_at = _seek_points(out)
    assert out[audio_at:] == b"".join(frames)  # quadros verbatim, em ordem


def test_44k_16bit(tmp_path):
    src = _write(tmp_path, make_init(44100, 2, 16) + make_segment(b"x" * 12))
    dst = str(tmp_path / "o.flac")
    info = fmp4.remux_fmp4_flac(src, dst)
    assert (info["sample_rate"], info["bit_depth"]) == (44100, 16)


def test_seektable_pontos_espaceados_e_offsets_certos(tmp_path, monkeypatch):
    monkeypatch.setattr(fmp4, "_SEEK_INTERVAL_S", 1)  # 1 s p/ o teste não inchar
    # 8000 Hz, quadros de 2000 amostras: ponto a cada 4 quadros (8000).
    frames = [make_flac_frame(_pcm(2000, i), i * 2000) for i in range(12)]
    segmentos = [make_segment_frames(frames[i : i + 3], i * 2000) for i in range(0, 12, 3)]
    data = make_init(8000, 2, 16, total_samples=0) + b"".join(segmentos)
    src, dst = _write(tmp_path, data), str(tmp_path / "a.flac")
    info = fmp4.remux_fmp4_flac(src, dst)
    out = Path(dst).read_bytes()
    pontos, audio_at = _seek_points(out)
    assert [p[0] for p in pontos] == [0, 8000, 16000]
    assert info["seek_points"] == 3
    # Offset de cada ponto cai exatamente no sync do quadro da amostra.
    esperado = {}
    pos = 0
    for i, frame in enumerate(frames):
        esperado[i * 2000] = pos
        pos += len(frame)
    for amostra, offset, frame_samples in pontos:
        assert offset == esperado[amostra]
        assert frame_samples == 2000
        assert out[audio_at + offset : audio_at + offset + 2] == b"\xff\xf9"
    # STREAMINFO zerado no init foi completado com o total contado.
    assert info["total_samples"] == 24000


def test_sem_trun_seek_so_no_inicio_do_segmento(tmp_path, monkeypatch):
    monkeypatch.setattr(fmp4, "_SEEK_INTERVAL_S", 1)
    frames = [make_flac_frame(_pcm(4000, i), i * 4000) for i in range(4)]
    # moof sem traf/trun: layout antigo, sem tamanhos declarados.
    segmentos = b"".join(box(b"moof", b"\0" * 16) + box(b"mdat", f) for f in frames)
    data = make_init(8000, 2, 16, total_samples=16000) + segmentos
    src, dst = _write(tmp_path, data), str(tmp_path / "a.flac")
    fmp4.remux_fmp4_flac(src, dst)
    pontos, audio_at = _seek_points(Path(dst).read_bytes())
    assert [p[0] for p in pontos] == [0, 8000]
    assert pontos[1][1] == len(frames[0]) + len(frames[1])
    assert Path(dst).read_bytes()[audio_at:] == b"".join(frames)


def test_sync_invalido_e_erro_nomeado_e_remove_saida(tmp_path):
    frame = bytearray(make_flac_frame(_pcm(100)))
    frame[0] = 0x00  # quebra o sync: sample não é quadro FLAC
    data = make_init() + make_segment_frames([bytes(frame)])
    src, dst = _write(tmp_path, data), str(tmp_path / "o.flac")
    with pytest.raises(DownloadError, match="sync FLAC"):
        fmp4.remux_fmp4_flac(src, dst)
    assert not os.path.exists(dst)


def test_sync_invalido_sem_trun_tambem_e_erro(tmp_path):
    data = make_init() + box(b"moof", b"\0" * 16) + box(b"mdat", b"NAOFLAC" * 10)
    src, dst = _write(tmp_path, data), str(tmp_path / "o.flac")
    with pytest.raises(DownloadError, match="sync FLAC"):
        fmp4.remux_fmp4_flac(src, dst)
    assert not os.path.exists(dst)


def test_moov_repetido_nao_reescreve_cabecalho_no_meio(tmp_path):
    f1 = make_flac_frame(_pcm(100), 0)
    f2 = make_flac_frame(_pcm(100, 7), 100)
    data = (
        make_init(44100, 2, 16, total_samples=200)
        + make_segment_frames([f1], 0)
        + make_init(44100, 2, 16, total_samples=200)  # init reenviado
        + make_segment_frames([f2], 100)
    )
    src, dst = _write(tmp_path, data), str(tmp_path / "o.flac")
    fmp4.remux_fmp4_flac(src, dst)
    out = Path(dst).read_bytes()
    _pontos, audio_at = _seek_points(out)
    assert out[audio_at:] == f1 + f2
    assert out.count(b"fLaC") == 1


def test_numero_de_amostra_divergente_degrada_sem_tabela(tmp_path, monkeypatch):
    monkeypatch.setattr(fmp4, "_SEEK_INTERVAL_S", 1)
    # Segundo quadro declara amostra 999999: tabela não confiável, mas o
    # remux copia o áudio igual (fallback sem SEEKTABLE, sem recodificar).
    frames = [make_flac_frame(_pcm(4000), 0), make_flac_frame(_pcm(4000, 3), 999999)]
    data = make_init(8000, 2, 16, total_samples=0) + make_segment_frames(frames)
    src, dst = _write(tmp_path, data), str(tmp_path / "o.flac")
    info = fmp4.remux_fmp4_flac(src, dst)
    out = Path(dst).read_bytes()
    pontos, audio_at = _seek_points(out)
    assert pontos == [] and info["seek_points"] == 0
    assert out[audio_at:] == b"".join(frames)
    assert info["total_samples"] == 0  # total divergente não completa


def test_box_de_64_bits(tmp_path):
    frame = make_flac_frame(_pcm(50))
    mdat64 = (1).to_bytes(4, "big") + b"mdat" + (16 + len(frame)).to_bytes(8, "big") + frame
    src = _write(tmp_path, make_init() + box(b"moof", b"\0" * 8) + mdat64)
    dst = str(tmp_path / "o.flac")
    fmp4.remux_fmp4_flac(src, dst)
    assert Path(dst).read_bytes().endswith(frame)


def test_sem_dfla_falha_e_remove_saida(tmp_path):
    moov = box(b"moov", box(b"trak", b"\0" * 20))
    src, dst = _write(tmp_path, moov + make_segment(b"x" * 4)), str(tmp_path / "o.flac")
    with pytest.raises(DownloadError):
        fmp4.remux_fmp4_flac(src, dst)
    assert not os.path.exists(dst)


def test_dfla_falso_dentro_de_outro_box_nao_vira_cabecalho(tmp_path):
    # "dfLa" dentro de um box livre, com tamanho que estoura o moov: o
    # dfLa de verdade (depois) é o que vale.
    falso = box(b"free", b"xxxxdfLa" + b"\xff" * 40)
    init = make_init(48000, 2, 24)
    ftyp, moov = init[:16], init[16:]
    moov = box(b"moov", falso + moov[8:])
    frame = make_flac_frame(_pcm(10))
    src = _write(tmp_path, ftyp + moov + make_segment_frames([frame]))
    dst = str(tmp_path / "o.flac")
    info = fmp4.remux_fmp4_flac(src, dst)
    assert (info["sample_rate"], info["bit_depth"]) == (48000, 24)


def test_sem_audio_e_truncado(tmp_path):
    dst = str(tmp_path / "o.flac")
    with pytest.raises(DownloadError):
        fmp4.remux_fmp4_flac(_write(tmp_path, make_init()), dst)
    trunc = make_init() + box(b"moof", b"\0" * 8) + (100).to_bytes(4, "big") + b"mdat" + b"curto"
    with pytest.raises(DownloadError):
        fmp4.remux_fmp4_flac(_write(tmp_path, trunc, "t.mp4"), dst)
    assert not os.path.exists(dst)


def test_mdat_antes_do_init(tmp_path):
    with pytest.raises(DownloadError):
        fmp4.remux_fmp4_flac(_write(tmp_path, make_segment(b"x" * 4) + make_init()), str(tmp_path / "o.flac"))


def test_flag_ultimo_bloco_so_no_final():
    si = bytes(34)
    padding = bytes(10)
    blocks = (
        bytes([0x00]) + (34).to_bytes(3, "big") + si + bytes([0x80 | 1]) + (10).to_bytes(3, "big") + padding
    )
    hdr = fmp4.build_flac_header(blocks)
    assert hdr[4] == 0x00 and hdr[4 + 4 + 34] == 0x81


def test_seektable_substitui_tabela_vinda_no_dfla():
    si = bytearray(34)
    packed = (44100 << 44) | (1 << 41) | (15 << 36) | 1000
    si[10:18] = packed.to_bytes(8, "big")
    velha = bytes(18)  # um ponto zerado qualquer
    blocks = (
        bytes([0x00])
        + (34).to_bytes(3, "big")
        + bytes(si)
        + bytes([0x83])
        + len(velha).to_bytes(3, "big")
        + velha
    )
    hdr = fmp4.build_flac_header(blocks, [(0, 0, 4096)])
    partes, _audio = _blocks(hdr)
    assert [t for t, _c in partes] == [0, 3]
    assert partes[1][1] == (0).to_bytes(8, "big") + (0).to_bytes(8, "big") + (4096).to_bytes(2, "big")


def _bloco(tipo: int, corpo: bytes, ultimo: bool = False) -> bytes:
    return bytes([(0x80 if ultimo else 0) | tipo]) + len(corpo).to_bytes(3, "big") + corpo


def _streaminfo(total: int = 0, md5: bytes = bytes(16)) -> bytes:
    si = bytearray(34)
    si[0:2] = (16).to_bytes(2, "big")
    si[2:4] = (65535).to_bytes(2, "big")
    packed = (44100 << 44) | (1 << 41) | (15 << 36) | total
    si[10:18] = packed.to_bytes(8, "big")
    si[18:34] = md5  # MD5 das amostras (campo do STREAMINFO)
    return bytes(si)


def _init_com_blocos(blocks: bytes) -> bytes:
    dfla = box(b"dfLa", b"\0\0\0\0" + blocks)
    entry = box(b"fLaC", bytes(28) + dfla)
    stsd = box(b"stsd", b"\0\0\0\0\0\0\0\1" + entry)
    moov = box(b"moov", box(b"trak", box(b"mdia", box(b"minf", box(b"stbl", stsd)))))
    return box(b"ftyp", b"isom\0\0\0\0") + moov


def test_ordem_valida_streaminfo_primeiro_seektable_depois_e_md5_preservado(tmp_path):
    # Ordem válida: STREAMINFO, SEEKTABLE velha do dfLa, PADDING. A gerada
    # substitui a velha logo após o STREAMINFO; completar o total zerado
    # não toca o MD5 das amostras gravado no STREAMINFO.
    md5 = bytes(range(16))
    blocks = _bloco(0, _streaminfo(total=0, md5=md5)) + _bloco(3, bytes(18)) + _bloco(1, bytes(10), True)
    frame = make_flac_frame(_pcm(100), 0)
    src = _write(tmp_path, _init_com_blocos(blocks) + make_segment_frames([frame]))
    dst = str(tmp_path / "o.flac")
    info = fmp4.remux_fmp4_flac(src, dst)
    partes, audio_at = _blocks(Path(dst).read_bytes())
    assert [t for t, _c in partes] == [0, 3, 1]
    assert partes[0][1][18:34] == md5
    assert info["total_samples"] == 100
    assert Path(dst).read_bytes()[audio_at:] == frame


def test_seektable_antes_do_streaminfo_rejeita_layout(tmp_path):
    blocks = _bloco(3, bytes(18)) + _bloco(0, _streaminfo(total=100), True)
    frame = make_flac_frame(_pcm(100), 0)
    src = _write(tmp_path, _init_com_blocos(blocks) + make_segment_frames([frame]))
    dst = str(tmp_path / "o.flac")
    with pytest.raises(DownloadError, match="SEEKTABLE antes do STREAMINFO"):
        fmp4.remux_fmp4_flac(src, dst)
    assert not os.path.exists(dst)  # nunca FLAC inválido silencioso


def test_dfla_sem_streaminfo_rejeita_layout(tmp_path):
    blocks = _bloco(1, bytes(10)) + _bloco(4, bytes(8), True)
    frame = make_flac_frame(_pcm(100), 0)
    src = _write(tmp_path, _init_com_blocos(blocks) + make_segment_frames([frame]))
    dst = str(tmp_path / "o.flac")
    with pytest.raises(DownloadError, match="dfLa sem STREAMINFO"):
        fmp4.remux_fmp4_flac(src, dst)
    assert not os.path.exists(dst)


@pytest.mark.parametrize(
    ("blocks", "trecho"),
    [
        (_bloco(0, _streaminfo()) + _bloco(0, _streaminfo(), True), "STREAMINFO repetido"),
        (_bloco(0, bytes(33), True), "STREAMINFO com 33 bytes"),
        (_bloco(0, _streaminfo()) + _bloco(127, bytes(4), True), "tipo 127"),
        (_bloco(0, _streaminfo()) + _bloco(7, bytes(4), True), "tipo 7"),
        (_bloco(0, _streaminfo()) + _bloco(3, bytes(17), True), "SEEKTABLE do dfLa com 17 bytes"),
        (_bloco(0, _streaminfo(), True) + b"sobra", "sobra após o último bloco"),
        (_bloco(0, _streaminfo()) + b"\x81\x00", "truncado"),
    ],
)
def test_layout_fora_de_ordem_ou_invalido_rejeita(blocks, trecho):
    with pytest.raises(DownloadError, match="layout FLAC rejeitado|truncado"):
        fmp4.build_flac_header(blocks, [(0, 0, 100)])
    try:
        fmp4.build_flac_header(blocks, [(0, 0, 100)])
    except DownloadError as exc:
        assert trecho in str(exc)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg ausente neste ambiente")
def test_quadros_verbatim_decodificam_pcm_identico(tmp_path):
    pcm = _pcm(4000, 5)
    frames = [make_flac_frame(pcm, 0), make_flac_frame(pcm, 4000)]
    data = make_init(8000, 2, 16, total_samples=0) + make_segment_frames(frames)
    src, dst = _write(tmp_path, data), str(tmp_path / "v.flac")
    fmp4.remux_fmp4_flac(src, dst)
    decodificado = subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-i", dst, "-f", "s16be", "-"],
        check=True,
        capture_output=True,
    ).stdout
    assert decodificado == pcm * 2


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg ausente neste ambiente")
def test_flac_real_amostras_identicas_e_seektable(tmp_path):
    """FLAC real (ffmpeg) -> fMP4 fragmentado -> remux: MD5 das amostras
    decodificadas idêntico ao original e SEEKTABLE presente/correta."""
    original = tmp_path / "orig.flac"
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=12",
            "-ac",
            "2",
            "-sample_fmt",
            "s32",
            "-c:a",
            "flac",
            str(original),
        ],
        check=True,
    )
    fragmentado = tmp_path / "frag.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(original),
            "-c",
            "copy",
            "-movflags",
            "frag_keyframe+empty_moov+default_base_moof",
            str(fragmentado),
        ],
        check=True,
    )
    dst = str(tmp_path / "remux.flac")
    info = fmp4.remux_fmp4_flac(str(fragmentado), dst)
    assert (info["sample_rate"], info["channels"]) == (48000, 2)
    assert info["total_samples"] == 48000 * 12

    def md5_amostras(path):
        pcm = subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-i", str(path), "-f", "s32le", "-"],
            check=True,
            capture_output=True,
        ).stdout
        return hashlib.md5(pcm).hexdigest(), len(pcm)

    assert md5_amostras(dst) == md5_amostras(original)
    out = Path(dst).read_bytes()
    # Ordem real: STREAMINFO primeiro, SEEKTABLE gerada logo depois dele;
    # o MD5 das amostras do STREAMINFO original é preservado (não zerado
    # nem recalculado errado ao completar total/gerar a tabela).
    partes, _audio = _blocks(out)
    assert [t for t, _c in partes[:2]] == [0, 3]
    partes_orig, _audio_orig = _blocks(original.read_bytes())
    assert partes_orig[0][0] == 0 and partes_orig[0][1][18:34] != bytes(16)
    assert partes[0][1][18:34] == partes_orig[0][1][18:34]
    pontos, audio_at = _seek_points(out)
    assert pontos and pontos[0][0] == 0 and pontos[0][1] == 0
    assert len(pontos) >= 2  # 12 s com ponto a cada ~5 s
    for amostra, offset, _fs in pontos:
        assert out[audio_at + offset] == 0xFF
        assert out[audio_at + offset + 1] & 0xFE == 0xF8
        assert amostra < info["total_samples"]


def test_trun_com_todos_os_campos_e_tfhd_default_size():
    # trun com duration+size+flags+cto: o tamanho é o 2º campo da entrada.
    entrada = (100).to_bytes(4, "big") + (55).to_bytes(4, "big") + bytes(8)
    trun = box(
        b"trun",
        b"\x00\x00\x0f\x01" + (2).to_bytes(4, "big") + (0).to_bytes(4, "big") + entrada * 2,
    )
    tfhd = box(b"tfhd", b"\x00\x02\x00\x00" + (1).to_bytes(4, "big"))
    moof = box(b"moof", box(b"traf", tfhd + trun))[8:]
    assert fmp4._sample_sizes_from_moof(moof) == [55, 55]
    # Sem sample-size no trun, vale o default-sample-size do tfhd
    # (flags base-data-offset + description-index + duration + size).
    tfhd2 = box(
        b"tfhd",
        b"\x00\x00\x00\x1b" + (1).to_bytes(4, "big") + bytes(8 + 4 + 4) + (77).to_bytes(4, "big"),
    )
    trun2 = box(b"trun", b"\x00\x00\x01\x04" + (3).to_bytes(4, "big") + bytes(4) + bytes(12))
    moof2 = box(b"moof", box(b"traf", tfhd2 + trun2))[8:]
    assert fmp4._sample_sizes_from_moof(moof2) == [77, 77, 77]
    # Malformados degradam p/ None, nunca exceção.
    assert fmp4._sample_sizes_from_moof(b"") is None
    assert fmp4._sample_sizes_from_moof(box(b"traf", box(b"tfhd", b"\0"))[8:]) is None
    assert fmp4._sample_sizes_from_moof(box(b"traf", box(b"trun", b"\0"))[8:]) is None
    sem_tamanho = box(b"traf", box(b"trun", b"\x00\x00\x01\x00" + (1).to_bytes(4, "big") + bytes(4)))
    assert fmp4._sample_sizes_from_moof(box(b"moof", sem_tamanho)[8:]) is None
    truncado = box(b"traf", box(b"trun", b"\x00\x00\x02\x00" + (9).to_bytes(4, "big") + bytes(4)))
    assert fmp4._sample_sizes_from_moof(box(b"moof", truncado)[8:]) is None


def test_cabecalho_de_quadro_codigos_e_invalidos():
    # Blocking fixo, blocksize código 1 (192), nº de quadro codificado.
    assert fmp4._frame_header(b"\xff\xf8\x10\x18\x03\x00") == (False, 3, 192)
    # Códigos 2-5 (576<<n), 6 (8-bit), 8-15 (256<<n).
    assert fmp4._frame_header(b"\xff\xf9\x20\x18\x00\x00")[2] == 576
    assert fmp4._frame_header(b"\xff\xf9\x60\x18\x00\x63\x00")[2] == 100
    assert fmp4._frame_header(b"\xff\xf9\xc0\x18\x00\x00")[2] == 4096
    # Inválidos: curto, blocksize reservado, sample-rate inválido,
    # nº codificado truncado/sem continuação.
    assert fmp4._frame_header(b"\xff\xf9") is None
    assert fmp4._frame_header(b"\xff\xf9\x00\x18\x00\x00") is None
    assert fmp4._frame_header(b"\xff\xf9\x1f\x18\x00\x00") is None
    assert fmp4._frame_header(b"\xff\xf9\x70\x18\xc0") is None
    assert fmp4._frame_header(b"\xff\xf9\x70\x18\xc0\x41\x00\x00") is None
    assert fmp4._coded_number(b"", 0) is None
    assert fmp4._coded_number(b"\xfe", 0) is None
    assert fmp4._sync_ok(b"\xff") is False


def test_blocking_fixo_acumula_amostras(tmp_path, monkeypatch):
    monkeypatch.setattr(fmp4, "_SEEK_INTERVAL_S", 1)
    # Quadros verbatim com blocking fixo: nº é de quadro, amostra acumula.
    frames = []
    for i in range(6):
        frame = bytearray(make_flac_frame(_pcm(2000, i), i))
        frame[1] = 0xF8
        frames.append(bytes(frame))
    data = make_init(8000, 2, 16, total_samples=0) + make_segment_frames(frames)
    src, dst = _write(tmp_path, data), str(tmp_path / "o.flac")
    info = fmp4.remux_fmp4_flac(src, dst)
    pontos, _audio = _seek_points(Path(dst).read_bytes())
    assert [p[0] for p in pontos] == [0, 8000]
    assert info["total_samples"] == 12000


def test_total_declarado_divergente_nao_e_sobrescrito():
    si = bytearray(34)
    packed = (44100 << 44) | (1 << 41) | (15 << 36) | 555
    si[10:18] = packed.to_bytes(8, "big")
    blocks = bytes([0x80]) + (34).to_bytes(3, "big") + bytes(si)
    hdr = fmp4.build_flac_header(blocks, [(0, 0, 100)], total_samples=999)
    assert fmp4.parse_streaminfo(hdr)["total_samples"] == 555
    with pytest.raises(DownloadError):
        fmp4.build_flac_header(bytes([0x81]) + (4).to_bytes(3, "big") + bytes(4))
    assert fmp4.parse_streaminfo(b"fLaC") == {}


def test_trun_contagem_impossivel_nao_expande_lista():
    # Devin #212: contagem gigante sem campos por sample (tamanho vem do
    # tfhd) não pode expandir lista pela contagem do cabeçalho.
    tfhd = box(
        b"tfhd",
        b"\x00\x00\x00\x10" + (1).to_bytes(4, "big") + (100).to_bytes(4, "big"),
    )
    trun = box(b"trun", b"\x00\x00\x00\x00" + (50_000_000).to_bytes(4, "big"))
    moof = box(b"moof", box(b"traf", tfhd + trun))[8:]
    assert fmp4._sample_sizes_from_moof(moof, max_total_bytes=10_000) is None
    assert fmp4._sample_sizes_from_moof(moof) is None  # teto absoluto
    trun_ok = box(b"trun", b"\x00\x00\x00\x00" + (3).to_bytes(4, "big"))
    moof_ok = box(b"moof", box(b"traf", tfhd + trun_ok))[8:]
    assert fmp4._sample_sizes_from_moof(moof_ok, max_total_bytes=10_000) == [100, 100, 100]


def test_fixo_segmento_sem_tamanhos_nao_desloca_ponto(tmp_path, monkeypatch):
    # Devin #212: 1º segmento sem tamanhos reconhecidos + 2º com trun,
    # blocking fixo -- o ponto sai do nº do quadro, não do acumulado
    # incompleto (que rotularia a amostra 8000 no quadro da 16000).
    monkeypatch.setattr(fmp4, "_SEEK_INTERVAL_S", 1)
    frames = []
    for i in range(6):
        frame = bytearray(make_flac_frame(_pcm(4000, i), i))
        frame[1] = 0xF8  # blocking fixo: nº codificado é o do quadro
        frames.append(bytes(frame))
    sem_trun = box(b"moof", b"\0" * 16) + box(b"mdat", frames[0] + frames[1])
    com_trun = make_segment_frames(frames[2:], 8000)
    data = make_init(8000, 2, 16, total_samples=24000) + sem_trun + com_trun
    src, dst = _write(tmp_path, data), str(tmp_path / "o.flac")
    fmp4.remux_fmp4_flac(src, dst)
    pontos, audio_at = _seek_points(Path(dst).read_bytes())
    assert [p[0] for p in pontos] == [0, 8000, 16000]
    esperado = {0: 0, 8000: len(frames[0]) + len(frames[1])}
    esperado[16000] = esperado[8000] + len(frames[2]) + len(frames[3])
    for amostra, offset, _fs in pontos:
        assert offset == esperado[amostra]


def test_trex_default_sample_size_herdado(tmp_path, monkeypatch):
    monkeypatch.setattr(fmp4, "_SEEK_INTERVAL_S", 1)
    frames = []
    for i in range(4):
        frame = bytearray(make_flac_frame(_pcm(4000, i), i))
        frame[1] = 0xF8  # blocking fixo: nº do quadro, tamanhos iguais
        frames.append(bytes(frame))
    assert len({len(f) for f in frames}) == 1  # mesmo tamanho p/ o trex
    trex = box(
        b"trex",
        b"\x00\x00\x00\x00"
        + (1).to_bytes(4, "big")  # track_ID
        + (1).to_bytes(4, "big")  # description index
        + (0).to_bytes(4, "big")  # default duration
        + len(frames[0]).to_bytes(4, "big")  # default sample size
        + (0).to_bytes(4, "big"),  # default flags
    )
    init = make_init(8000, 2, 16, total_samples=16000)
    ftyp, moov = init[:16], init[16:]
    moov = box(b"moov", moov[8:] + box(b"mvex", trex))
    # trun sem campo de tamanho e tfhd sem default: herda do trex.
    trun = box(b"trun", b"\x00\x00\x00\x01" + (4).to_bytes(4, "big") + (0).to_bytes(4, "big"))
    tfhd = box(b"tfhd", b"\x00\x02\x00\x00" + (1).to_bytes(4, "big"))
    moof = box(b"moof", box(b"traf", tfhd + trun))
    data = ftyp + moov + moof + box(b"mdat", b"".join(frames))
    src, dst = _write(tmp_path, data), str(tmp_path / "o.flac")
    info = fmp4.remux_fmp4_flac(src, dst)
    pontos, _audio = _seek_points(Path(dst).read_bytes())
    assert [p[0] for p in pontos] == [0, 8000]
    assert info["total_samples"] == 16000
