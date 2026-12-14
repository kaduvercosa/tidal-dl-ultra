"""Fase 2: tags pelo ultra-core (delegação do download + comando ``tags``).

Arquivos reais mínimos (mesma técnica dos testes do ultra-core), sem rede.
O teste de contrato é o critério da fase: arquivo tagueado pelo vocabulário
do Qobuz (IDs e link tags) atravessa o caminho/comando do tidal sem perda.
"""

import asyncio
import hashlib
import struct
from types import SimpleNamespace

import mutagen.id3 as id3
import pytest
from ultra_core.tags import OpcoesTags, VocabularioServico, gravar_tags, ler_capa, ler_tags

from tidal_dl import metadata as md
from tidal_dl.commands import build_parser
from tidal_dl.settings import TidalDLSettings
from tidal_dl.tags_cmd import cmd_tags, processar_arquivo

# A normalização só divide multivalorado com multi-tags ligado (igual ao
# qobuz); estes testes de contrato exercitam esse modo.
MULTI = TidalDLSettings(multi_value_tags=True)

VOCAB_QOBUZ = VocabularioServico(
    nome_fonte="Qobuz",
    chave_id_faixa="QOBUZTRACKID",
    chave_id_album="QOBUZALBUMID",
    links=(
        ("Faixa Qobuz:", "QOBUZ_APP_TRACK_URL", "Qobuz app (faixa)"),
        ("Álbum Qobuz:", "QOBUZ_APP_ALBUM_URL", "Qobuz app (álbum)"),
        ("Artista Qobuz:", "QOBUZ_APP_ARTIST_URL", "Qobuz app (artista)"),
    ),
)
COMENTARIO_QOBUZ = (
    "Fonte: Qobuz\n"
    "Faixa Qobuz: https://open.qobuz.com/track/555\n"
    "Álbum Qobuz: https://open.qobuz.com/album/999"
)
# Como o download antigo gravava: texto único, sem quebrar multivalorado.
SEM_QUEBRA = OpcoesTags(multi_value_fields=frozenset())


def flac_minimo(caminho):
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    return str(caminho)


def mp3_minimo(caminho):
    id3.ID3().save(str(caminho))
    return str(caminho)


def _box(tipo, payload):
    return struct.pack(">I", 8 + len(payload)) + tipo + payload


def m4a_minimo(caminho):
    caminho.write_bytes(_box(b"ftyp", b"M4A \x00\x00\x00\x00M4A mp42") + _box(b"moov", b""))
    return str(caminho)


def png_minimo(largura=600, altura=600):
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", 13)
        + b"IHDR"
        + struct.pack(">II", largura, altura)
        + bytes(20)
    )


CRIADORES = {"flac": flac_minimo, "mp3": mp3_minimo, "m4a": m4a_minimo}


@pytest.fixture(params=["flac", "mp3", "m4a"])
def arquivo(request, tmp_path):
    return CRIADORES[request.param](tmp_path / f"faixa.{request.param}")


TAGS_DOWNLOAD = {
    "TITLE": "Faixa",
    "ARTIST": "A, B",
    "ALBUMARTIST": "A",
    "ALBUM": "Álbum",
    "TRACKNUMBER": "3",
    "TRACKTOTAL": "10",
    "DATE": "2020-05-01",
    "LABEL": "Selo X",
    "COMMENT": "Fonte: Tidal\nFaixa Tidal: https://tidal.com/track/999\n"
               "Álbum Tidal: https://tidal.com/album/888\n"
               "Artista Tidal: https://tidal.com/artist/77",
    "ISRC": "US1234567890",
    "BARCODE": "1234567890123",
    "BPM": "120",
    "LYRICS": "[00:01.00] la",
    "UNSYNCEDLYRICS": "la",
    "REPLAYGAIN_TRACK_GAIN": "-6.5 dB",
    "TIDALTRACKID": "999",
    "TIDALALBUMID": "888",
    "ITUNESADVISORY": "1",
}


# ---------------------------------------------------------------------------
# Delegação do download (preservação igual ao qobuz, lote 1 de unificação)
# ---------------------------------------------------------------------------


def test_vocabulario_tidal():
    vocab = md.vocabulario_tidal()
    assert vocab.chaves_id == ("TIDALTRACKID", "TIDALALBUMID")
    assert vocab.campos_link == (
        "TIDAL_TRACK_URL", "TIDAL_ALBUM_URL", "TIDAL_ARTIST_URL",
        # Links Apple Music do lote 5, mesmas tags do qobuz.
        "APPLE_MUSIC_TRACK_URL", "APPLE_MUSIC_ALBUM_URL",
    )


def test_tag_flac_preserva_desconhecidas_e_texto_unico(tmp_path):
    # Igual ao qobuz: retaguear não apaga vocabulário alheio/desconhecido.
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(path, {"QOBUZTRACKID": "555", "CHAVE_DESCONHECIDA": "fica", "YEAR": "1999"},
                capa=png_minimo(100, 100), vocabulario=VOCAB_QOBUZ)
    md.tag_file(path, TAGS_DOWNLOAD, cover=png_minimo())
    lidas = ler_tags(path, md.vocabulario_tidal())
    assert lidas["QOBUZTRACKID"] == ["555"] and lidas["CHAVE_DESCONHECIDA"] == ["fica"]
    assert lidas["ARTIST"] == ["A, B"]  # download nunca quebrou multivalorado
    assert lidas["DATE"] == ["2020-05-01"] and "YEAR" not in lidas  # só DATE
    assert lidas["LABEL"] == ["Selo X"]
    assert lidas["TIDAL_TRACK_URL"] == ["https://tidal.com/track/999"]
    assert lidas["TIDAL_ALBUM_URL"] == ["https://tidal.com/album/888"]
    assert lidas["TIDAL_ARTIST_URL"] == ["https://tidal.com/artist/77"]
    assert lidas["TIDALTRACKID"] == ["999"] and lidas["TIDALALBUMID"] == ["888"]
    assert ler_capa(path) == png_minimo()


def test_tag_flac_sem_capa_nova_preserva_capa_existente(tmp_path):
    # O clear() antigo apagava tags, não imagens.
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(path, {"TITLE": "Antes"}, capa=png_minimo())
    md.tag_flac(path, {"TITLE": "Depois"})
    assert ler_tags(path)["TITLE"] == ["Depois"]
    assert ler_capa(path) == png_minimo()


def test_tag_m4a_preserva_desconhecidas_sem_inventar_disco_e_freeform(tmp_path):
    path = m4a_minimo(tmp_path / "a.m4a")
    gravar_tags(path, {"QOBUZTRACKID": "555", "TITLE": "Antes", "YEAR": "1999"},
                capa=png_minimo(), vocabulario=VOCAB_QOBUZ)
    md.tag_m4a(path, TAGS_DOWNLOAD)
    lidas = ler_tags(path, md.vocabulario_tidal())
    assert lidas["QOBUZTRACKID"] == ["555"]  # preservação igual ao qobuz
    assert ler_capa(path) == png_minimo()  # sem capa nova, a existente fica
    assert lidas["TIDAL_TRACK_URL"] == ["https://tidal.com/track/999"]
    assert lidas["ARTIST"] == ["A, B"]
    # Lote 2: disco ausente não é inventado (igual ao qobuz).
    assert "DISCNUMBER" not in lidas and "DISCTOTAL" not in lidas
    assert lidas["TRACKNUMBER"] == ["3"] and lidas["TRACKTOTAL"] == ["10"]
    assert lidas["ISRC"] == ["US1234567890"] and lidas["TIDALTRACKID"] == ["999"]
    assert lidas["ITUNESADVISORY"] == ["1"] and lidas["BPM"] == ["120"]
    assert lidas["DATE"] == ["2020-05-01"] and "YEAR" not in lidas


def test_tag_file_extensao_sem_suporte(tmp_path):
    # MP3 não é formato de download: continua erro (quem retagueia é `tags`).
    with pytest.raises(ValueError, match="extensão sem suporte"):
        md.tag_file(str(tmp_path / "a.mp3"), TAGS_DOWNLOAD)
    with pytest.raises(ValueError, match="extensão sem suporte"):
        md.tag_file(str(tmp_path / "a.ogg"), TAGS_DOWNLOAD)


def test_tag_file_mp4_de_audio_delega_m4a(tmp_path):
    path = m4a_minimo(tmp_path / "a.mp4")
    md.tag_file(path, {"TITLE": "Faixa"})
    assert ler_tags(path)["TITLE"] == ["Faixa"]


# ---------------------------------------------------------------------------
# Comando `tags` retroativo mínimo + contrato de preservação cruzada
# ---------------------------------------------------------------------------


def _semear_qobuz(path):
    """Arquivo como o qobuz-dl-ultra deixaria (IDs, link tags, capa)."""
    gravar_tags(
        path,
        {
            "TITLE": "Faixa",
            "ARTIST": "A, B",
            "ALBUM": "Álbum",
            "TRACKNUMBER": "3",
            "TRACKTOTAL": "10",
            "COMMENT": COMENTARIO_QOBUZ,
            "QOBUZTRACKID": "555",
            "QOBUZALBUMID": "999",
        },
        capa=png_minimo(),
        opcoes=SEM_QUEBRA,
        vocabulario=VOCAB_QOBUZ,
    )


def test_contrato_vocabulario_qobuz_sem_perda(arquivo):
    _semear_qobuz(arquivo)
    resultado = processar_arquivo(arquivo, settings=MULTI)
    # Normalizou o que é conhecido (multivalorado quebrado)...
    assert any(m.startswith("ARTIST:") for m in resultado.mudancas)
    lidas = ler_tags(arquivo, VOCAB_QOBUZ)
    assert lidas["ARTIST"] == ["A", "B"]
    # ...sem perder nada do vocabulário alheio nem a capa.
    assert lidas["QOBUZTRACKID"] == ["555"] and lidas["QOBUZALBUMID"] == ["999"]
    assert lidas["QOBUZ_APP_TRACK_URL"] == ["https://open.qobuz.com/track/555"]
    assert lidas["QOBUZ_APP_ALBUM_URL"] == ["https://open.qobuz.com/album/999"]
    assert lidas["COMMENT"] == [COMENTARIO_QOBUZ]
    assert ler_capa(arquivo) == png_minimo()
    # Idempotente: rodar de novo não muda mais nada (prévia == regravação).
    assert processar_arquivo(arquivo, settings=MULTI).mudancas == []


def test_contrato_mp3_frame_wxxx_do_qobuz_fica_wxxx(tmp_path):
    path = mp3_minimo(tmp_path / "a.mp3")
    _semear_qobuz(path)
    processar_arquivo(path)
    frames = id3.ID3(path).getall("WXXX")
    assert {(f.desc, str(f.url)) for f in frames} == {
        ("Qobuz app (faixa)", "https://open.qobuz.com/track/555"),
        ("Qobuz app (álbum)", "https://open.qobuz.com/album/999"),
    }


def test_link_tags_tidal_derivadas_do_comment(arquivo):
    gravar_tags(
        arquivo,
        {
            "TITLE": "Faixa",
            "COMMENT": "Faixa Tidal: https://tidal.com/track/999\n"
                       "Álbum Tidal: https://tidal.com/album/888",
            "TIDALTRACKID": "999",
        },
        opcoes=SEM_QUEBRA,
    )
    resultado = processar_arquivo(arquivo)
    lidas = ler_tags(arquivo, md.vocabulario_tidal())
    assert lidas["TIDAL_TRACK_URL"] == ["https://tidal.com/track/999"]
    assert lidas["TIDAL_ALBUM_URL"] == ["https://tidal.com/album/888"]
    assert any(m.startswith("TIDAL_TRACK_URL:") for m in resultado.mudancas)


def test_link_tag_tidal_orfa_sai_na_normalizacao(tmp_path):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(path, {"TITLE": "Faixa", "TIDAL_TRACK_URL": "https://tidal.com/track/1"},
                opcoes=SEM_QUEBRA)
    processar_arquivo(path)
    assert "TIDAL_TRACK_URL" not in ler_tags(path, md.vocabulario_tidal())


def test_dry_run_mostra_e_nao_altera(arquivo):
    _semear_qobuz(arquivo)
    antes = hashlib.sha256(open(arquivo, "rb").read()).hexdigest()
    resultado = processar_arquivo(arquivo, dry_run=True, settings=MULTI)
    assert resultado.mudancas  # ARTIST seria quebrado
    assert hashlib.sha256(open(arquivo, "rb").read()).hexdigest() == antes
    assert ler_tags(arquivo, VOCAB_QOBUZ)["ARTIST"] == ["A, B"]


def test_ja_normalizado_sem_mudancas(tmp_path):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(path, {"TITLE": "Faixa", "ARTIST": ["A", "B"],
                       "DATE": "2020-05-01", "YEAR": "2020"})
    assert processar_arquivo(path).mudancas == []
    lidas = ler_tags(path)
    assert lidas["DATE"] == ["2020-05-01"] and lidas["YEAR"] == ["2020"]


def test_cmd_tags_varre_pasta_e_ignora_mp4(tmp_path, capsys):
    for ext, criar in CRIADORES.items():
        _semear_qobuz(criar(tmp_path / f"faixa.{ext}"))
    video = m4a_minimo(tmp_path / "video.mp4")
    (tmp_path / "notas.txt").write_text("nada")
    bytes_video = open(video, "rb").read()
    args = SimpleNamespace(DIR=str(tmp_path), dry_run=False, limit=None)
    assert asyncio.run(cmd_tags(args, directory=str(tmp_path),
                                settings=MULTI)) == 0
    out = capsys.readouterr().out
    assert "TAGS RETROATIVAS" in out and "Regravados" in out
    for ext in CRIADORES:
        lidas = ler_tags(str(tmp_path / f"faixa.{ext}"), VOCAB_QOBUZ)
        assert lidas["ARTIST"] == ["A", "B"]
        assert lidas["QOBUZ_APP_TRACK_URL"] == ["https://open.qobuz.com/track/555"]
    assert open(video, "rb").read() == bytes_video


def test_cmd_tags_dry_run_e_pasta_inexistente(tmp_path, capsys):
    _semear_qobuz(flac_minimo(tmp_path / "a.flac"))
    args = SimpleNamespace(DIR=str(tmp_path), dry_run=True, limit=1)
    assert asyncio.run(cmd_tags(args, directory=str(tmp_path),
                                settings=MULTI)) == 0
    out = capsys.readouterr().out
    assert "simulação" in out and "ARTIST:" in out
    assert ler_tags(str(tmp_path / "a.flac"), VOCAB_QOBUZ)["ARTIST"] == ["A, B"]
    args = SimpleNamespace(DIR=str(tmp_path / "nada"), dry_run=False, limit=None)
    assert asyncio.run(cmd_tags(args, directory=str(tmp_path))) == 1


def test_nome_com_virgula_nao_e_quebrado(tmp_path):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(path, {"TITLE": "Faixa", "ARTIST": "Tyler, The Creator, Outro"},
                opcoes=SEM_QUEBRA)
    processar_arquivo(path, settings=MULTI)
    assert ler_tags(path)["ARTIST"] == ["Tyler, The Creator", "Outro"]


def test_tags_e_comando_offline():
    from tidal_dl import cli

    assert cli.OFFLINE["tags"] == "tags"  # sem login, como lyrics/inspect


def test_parser_comando_tags():
    ns = build_parser().parse_args(["tags", "/musica", "--dry-run", "--limit", "5"])
    assert ns.command == "tags" and ns.DIR == "/musica"
    assert ns.dry_run is True and ns.limit == 5
    ns = build_parser().parse_args(["tags"])
    assert ns.command == "tags" and ns.DIR is None and ns.dry_run is False
