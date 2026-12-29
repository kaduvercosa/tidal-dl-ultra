"""Correções de tags e do resumo final (fatia tags/resumo).

Regras fixadas aqui:
- diff do retroativo modela a preservação do núcleo: campo preservado
  (``COVER_SOURCE`` com a capa mantida) não vira diff fantasma nem
  regravação à toa -- rodar de novo converge sem tocar o arquivo;
- campo factual que a API devolve vazio preserva o valor existente
  (remoção automática só nos booleanos explícito/coletânea e no
  ``YEAR`` quando há ``DATE``);
- toggle ``no_*_tag`` remove o campo de arquivo existente (download e
  retroativo), não só omite do dicionário;
- covers-only sem troca não grava nem diz "regravado";
- letra MP3 guarda a plana no ``TXXX:UNSYNCEDLYRICS`` e preserva o
  frame existente quando só a sincronizada é nova;
- resumo final estruturado no desenho aprovado (snapshots 40/80,
  rótulo em accent, nada cinza, decimais com vírgula, itens resumidos
  com falhas/puladas todas).
"""

from __future__ import annotations

import asyncio
import re
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest
from tidal_dl.lyrics_cmd import read_audio_info, write_lyrics
from tidal_dl.metadata import tag_flac, vocabulario_tidal
from tidal_dl.models import Album, Artist, Track
from tidal_dl.settings import TidalDLSettings
from tidal_dl.tags_cmd import _diffs, _mudancas, cmd_tags, processar_arquivo
from ultra_core.tags import gravar_tags, ler_tags

from tidal_dl import ui

pytestmark = pytest.mark.unit

ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _flac_minimo(caminho):
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    return str(caminho)


def _album(**kwargs):
    base = dict(
        id=999,
        title="Álbum Novo",
        artist=Artist(7, "Artista"),
        artists=[Artist(7, "Artista")],
        release_date="2024-05-01",
        number_of_tracks=10,
        number_of_volumes=1,
        upc="123456789012",
        copyright="© 2024 Selo",
        label="Selo",
        url="https://tidal.com/album/999",
    )
    base.update(kwargs)
    return Album(**base)


def _track(**kwargs):
    base = dict(
        id=123,
        title="Faixa Nova",
        artist=Artist(7, "Artista"),
        artists=[Artist(7, "Artista")],
        album_id=999,
        track_number=3,
        volume_number=1,
        duration=200,
        isrc="BRXXX2400001",
        url="https://tidal.com/track/123",
    )
    base.update(kwargs)
    return Track(**base)


class ApiFalsa:
    def __init__(self, track=None, album=None):
        self._track = track or _track()
        self._album = album or _album()

    async def get_track(self, track_id):
        return self._track

    async def get_album(self, album_id):
        return self._album

    async def get_album_tracks(self, album_id):
        return [self._track]


def _args(**kwargs):
    base = dict(
        DIR=None,
        dry_run=False,
        offline=False,
        limit=None,
        max_workers=1,
        resume=False,
        incremental=False,
        undo=None,
        undo_list=False,
        undo_force=False,
        no_undo=True,
        suggest_names=False,
        report=None,
        covers_only=False,
        tags_only=True,
        both=False,
        force_covers=False,
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


def _semear(path, **extra):
    tags = {
        "TITLE": "Título Velho",
        "ARTIST": "Artista",
        "ALBUM": "Álbum Velho",
        "TIDALTRACKID": "123",
        "COVER_SOURCE": "Apple/iTunes",
        "COMMENT": "Fonte: Tidal\nFaixa Tidal: https://tidal.com/track/123",
    }
    tags.update(extra)
    gravar_tags(path, tags, vocabulario=vocabulario_tidal())
    return path


def _rodar_tags(pasta, api, **kwargs):
    return asyncio.run(
        cmd_tags(
            _args(**kwargs),
            directory=str(pasta),
            settings=TidalDLSettings(),
            api=api,
        )
    )


# ---------------------------------------------------------------------------
# Diff fantasma / convergência
# ---------------------------------------------------------------------------


def test_diff_sem_fantasma_de_campo_preservado():
    antes = {
        "TITLE": ["Faixa"],
        "COVER_SOURCE": ["Apple/iTunes"],
        "BPM": ["120"],
        "GENRE": ["Rock"],
    }
    dicionario = {"TITLE": "Faixa"}
    assert _mudancas(antes, dicionario, ".flac") == []
    assert _diffs(antes, dicionario, ".flac") == []


def test_tags_converge_sem_regravar_cover_source(tmp_path, capsys, monkeypatch):
    path = _semear(_flac_minimo(tmp_path / "faixa.flac"))
    api = ApiFalsa()
    assert _rodar_tags(tmp_path, api) == 0
    capsys.readouterr()
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas["TITLE"] == ["Faixa Nova"]
    assert lidas["COVER_SOURCE"] == ["Apple/iTunes"]  # capa mantida
    bytes_antes = Path(path).read_bytes()

    # Segunda execução: nada muda, nada regrava, sem diff fantasma.
    gravacoes = []
    gravar_original = gravar_tags

    def gravar_contando(*args, **kwargs):
        gravacoes.append(args[0])
        return gravar_original(*args, **kwargs)

    monkeypatch.setattr("ultra_core.tags.gravar_tags", gravar_contando)
    assert _rodar_tags(tmp_path, api) == 0
    saida = ANSI.sub("", capsys.readouterr().out)
    assert "COVER_SOURCE" not in saida
    assert "já normalizado" in saida
    assert re.search(r"Regravados\s*:\s*0\b", saida)
    assert re.search(r"Atualizados\s*:\s*0\b", saida)
    assert gravacoes == []
    assert Path(path).read_bytes() == bytes_antes


def test_normalizacao_local_sem_mudanca_nao_regrava(tmp_path):
    path = _flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        path,
        {"TITLE": "Faixa", "TITLESORT": "Faixa", "COVER_SOURCE": "Apple/iTunes"},
        vocabulario=vocabulario_tidal(),
    )
    bytes_antes = Path(path).read_bytes()
    resultado = processar_arquivo(path)
    assert resultado.mudancas == []
    assert resultado.gravado is False
    assert Path(path).read_bytes() == bytes_antes


def test_covers_only_sem_troca_nao_regrava_nem_diz_regravado(tmp_path, capsys):
    path = _semear(_flac_minimo(tmp_path / "faixa.flac"))
    bytes_antes = Path(path).read_bytes()

    async def buscador(album, track):
        return None, None, "nenhum candidato", "not_found"

    codigo = asyncio.run(
        cmd_tags(
            _args(tags_only=False, covers_only=True),
            directory=str(tmp_path),
            settings=TidalDLSettings(),
            api=ApiFalsa(),
            buscador_capa=buscador,
        )
    )
    assert codigo == 0
    saida = ANSI.sub("", capsys.readouterr().out)
    assert "regravado" not in saida
    assert re.search(r"Regravados\s*:\s*0\b", saida)
    assert Path(path).read_bytes() == bytes_antes
    assert ler_tags(path)["COVER_SOURCE"] == ["Apple/iTunes"]


# ---------------------------------------------------------------------------
# Campos factuais / booleanos / toggles
# ---------------------------------------------------------------------------


def test_campo_factual_vazio_na_api_preserva_existente(tmp_path):
    factuais = {
        "BPM": "120",
        "ISRC": "BRXXX0000001",
        "BARCODE": "7890000000000",
        "COPYRIGHT": "© 1999 Selo Antigo",
        "LABEL": "Selo Antigo",
        "DATE": "1999-03-02",
        "TRACKTOTAL": "12",
        "DISCTOTAL": "2",
        "RELEASETYPE": "album",
        "MEDIATYPE": "ALBUM",
        "ARTISTSORT": "Artista",
        "ALBUMARTISTSORT": "Artista",
        "REPLAYGAIN_TRACK_GAIN": "-7.5 dB",
        "REPLAYGAIN_TRACK_PEAK": "0.99",
        "EXPLICIT": "1",
        "ITUNESADVISORY": "1",
        "RATING": "Explicit",
        "COMPILATION": "1",
        "YEAR": "1999",
    }
    path = _semear(_flac_minimo(tmp_path / "faixa.flac"), **factuais)
    # API devolve vazio/ausente em tudo que é factual; faixa não é
    # explícita e álbum não é coletânea (booleanos: ausência é o valor).
    api = ApiFalsa(
        track=_track(isrc="", bpm=None, replay_gain=None, peak=None, explicit=False),
        album=_album(
            release_date="", number_of_tracks=0, number_of_volumes=0, upc="", copyright="", label="", type=""
        ),
    )
    assert _rodar_tags(tmp_path, api) == 0
    lidas = ler_tags(path, vocabulario_tidal())
    for chave in (
        "BPM",
        "ISRC",
        "BARCODE",
        "COPYRIGHT",
        "LABEL",
        "DATE",
        "TRACKTOTAL",
        "DISCTOTAL",
        "RELEASETYPE",
        "MEDIATYPE",
        "REPLAYGAIN_TRACK_GAIN",
        "REPLAYGAIN_TRACK_PEAK",
    ):
        assert lidas[chave] == [factuais[chave]], chave
    # Booleanos somem: a API disse que não é explícita/coletânea.
    for chave in ("EXPLICIT", "ITUNESADVISORY", "RATING", "COMPILATION"):
        assert chave not in lidas, chave
    # Sem DATE novo, YEAR antigo também fica (não se apaga o ano).
    assert lidas["YEAR"] == ["1999"]


def test_year_sai_quando_api_traz_date(tmp_path):
    path = _semear(_flac_minimo(tmp_path / "faixa.flac"), YEAR="1999")
    assert _rodar_tags(tmp_path, ApiFalsa()) == 0
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas["DATE"] == ["2024-05-01"]
    assert "YEAR" not in lidas


def test_toggle_remove_campo_existente_no_retroativo(tmp_path):
    path = _semear(
        _flac_minimo(tmp_path / "faixa.flac"),
        GENRE="Rock",
        LABEL="Selo",
        ISRC="BRXXX0000001",
    )
    settings = TidalDLSettings()
    settings.no_genre_tag = True
    settings.no_label_tag = True
    settings.no_isrc_tag = True
    settings.no_link_tags = True
    codigo = asyncio.run(
        cmd_tags(
            _args(),
            directory=str(tmp_path),
            settings=settings,
            api=ApiFalsa(),
        )
    )
    assert codigo == 0
    lidas = ler_tags(path, vocabulario_tidal())
    for chave in ("GENRE", "LABEL", "ISRC", "TIDAL_TRACK_URL", "TIDAL_ALBUM_URL", "TIDAL_ARTIST_URL"):
        assert chave not in lidas, chave


def test_toggle_remove_campo_existente_no_download(tmp_path):
    path = _flac_minimo(tmp_path / "faixa.flac")
    gravar_tags(
        path,
        {
            "TITLE": "Velha",
            "GENRE": "Rock",
            "LABEL": "Selo Antigo",
            "COMMENT": "Faixa Tidal: https://tidal.com/track/123",
        },
        vocabulario=vocabulario_tidal(),
    )
    settings = TidalDLSettings()
    settings.no_genre_tag = True
    settings.no_label_tag = True
    settings.no_link_tags = True
    tag_flac(path, {"TITLE": "Nova"}, settings=settings)
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas["TITLE"] == ["Nova"]
    for chave in ("GENRE", "LABEL", "TIDAL_TRACK_URL"):
        assert chave not in lidas, chave


# ---------------------------------------------------------------------------
# Letra MP3
# ---------------------------------------------------------------------------


def _mp3_minimo(caminho):
    from mutagen.id3 import ID3, TIT2, TXXX, USLT

    tags = ID3()
    tags.add(TIT2(encoding=3, text="Faixa"))
    tags.add(USLT(encoding=3, lang="por", desc="Tidal", text="[00:01.00] velha"))
    tags.add(TXXX(encoding=3, desc="UNSYNCEDLYRICS", text="plana velha"))
    tags.save(str(caminho))
    return str(caminho)


def test_lyrics_mp3_guarda_plana_e_preserva_frame(tmp_path):
    from mutagen.id3 import ID3

    path = _mp3_minimo(tmp_path / "faixa.mp3")
    write_lyrics(path, "plana nova", "[00:02.00] nova", source="Tidal")
    tags = ID3(path)
    assert str(tags.getall("USLT")[0].text) == "[00:02.00] nova"
    plana = [f for f in tags.getall("TXXX") if f.desc == "UNSYNCEDLYRICS"]
    assert [str(f.text[0]) for f in plana] == ["plana nova"]

    # Só sincronizada nova: a plana guardada não é apagada.
    write_lyrics(path, "", "[00:03.00] outra", source="Tidal")
    tags = ID3(path)
    assert str(tags.getall("USLT")[0].text) == "[00:03.00] outra"
    plana = [f for f in tags.getall("TXXX") if f.desc == "UNSYNCEDLYRICS"]
    assert [str(f.text[0]) for f in plana] == ["plana nova"]


def test_lyrics_mp3_le_plana_guardada(tmp_path):
    from mutagen.id3 import ID3, TIT2, TXXX

    caminho = tmp_path / "faixa.mp3"
    tags = ID3()
    tags.add(TIT2(encoding=3, text="Faixa"))
    tags.add(TXXX(encoding=3, desc="UNSYNCEDLYRICS", text="só plana"))
    tags.save(str(caminho))
    with open(caminho, "ab") as arquivo:  # frame MPEG mínimo p/ o mutagen
        quadro = b"\xff\xfb\x90\x00" + b"\x00" * 413  # MPEG1 L3 128k
        arquivo.write(quadro * 3)
    info = read_audio_info(str(caminho))
    assert info.has_lyrics
    assert info.lyrics_text == "só plana"


# ---------------------------------------------------------------------------
# Resumo final estruturado (ultra-core 0.7)
# ---------------------------------------------------------------------------

_TITULOS = [
    "Abertura em Maré Alta",
    "Quando a Cidade Dorme Cedo Demais",
    "Sinal Verde",
    "Cartas Que Eu Nunca Enviei Para Você",
    "Meio-Dia no Cais",
] + [f"Faixa {i}" for i in range(6, 16)]


def _resumo_estruturado():
    """O cenário da proposta aprovada, pelos dados estruturados."""
    return ui.apresentacao().resumo_download(
        "RESUMO DO ÁLBUM",
        subtitulo="Maré Alta — Edição Comemorativa de Dez Anos",
        pares=[
            ui.Par("Baixadas", "15/15", tom="verde"),
            ("Tamanho baixado", "412 MB"),
            ("Velocidade média", "9,8 MB/s"),
            ("Tempo total", "42,0 s"),
        ],
        itens=[ui.ItemResumo(titulo, indice=(i, 15)) for i, titulo in enumerate(_TITULOS, start=1)],
        qualidade="24bit/44,1kHz · 15 faixas",
        diagnostico=("15 faixas no limite do catálogo, confirmado pelo playback (é o máximo deste álbum)."),
    )


@pytest.fixture
def terminal_limpo():
    yield
    ui.configure(quiet=False, verbose=False, color=None, largura=None)


def test_resumo_snapshot_40(terminal_limpo):
    ui.configure(largura=40, color=False)
    assert "\n".join(_resumo_estruturado()) == (
        "╭─ RESUMO DO ÁLBUM ───────────────────╮\n"
        "│ Maré Alta — Edição Comemorativa de  │\n"
        "│ Dez Anos                            │\n"
        "├─────────────────────────────────────┤\n"
        "│ Baixadas        : 15/15             │\n"
        "│ Tamanho baixado : 412 MB            │\n"
        "│ Velocidade média: 9,8 MB/s          │\n"
        "│ Tempo total     : 42,0 s            │\n"
        "│                                     │\n"
        "│ Itens: 15 faixas                    │\n"
        "│ • [01/15] Abertura em Maré Alta     │\n"
        "│ • [02/15] Quando a Cidade Dorme     │\n"
        "│           Cedo Demais               │\n"
        "│ • [03/15] Sinal Verde               │\n"
        "│ • [04/15] Cartas Que Eu Nunca       │\n"
        "│           Enviei Para Você          │\n"
        "│ • [05/15] Meio-Dia no Cais          │\n"
        "│ • … e mais 10 faixas                │\n"
        "│                                     │\n"
        "│ Qualidade entregue:                 │\n"
        "│    24bit/44,1kHz · 15 faixas        │\n"
        "│ Diagnóstico:                        │\n"
        "│    15 faixas no limite do catálogo, │\n"
        "│    confirmado pelo playback (é o    │\n"
        "│    máximo deste álbum).             │\n"
        "╰─────────────────────────────────────╯"
    )


def test_resumo_snapshot_80(terminal_limpo):
    ui.configure(largura=80, color=False)
    assert "\n".join(_resumo_estruturado()) == (
        "╭─ RESUMO DO ÁLBUM ────────────────────────────────────────────────────╮\n"
        "│ Maré Alta — Edição Comemorativa de Dez Anos                          │\n"
        "├──────────────────────────────────────────────────────────────────────┤\n"
        "│ Baixadas        : 15/15                                              │\n"
        "│ Tamanho baixado : 412 MB                                             │\n"
        "│ Velocidade média: 9,8 MB/s                                           │\n"
        "│ Tempo total     : 42,0 s                                             │\n"
        "│                                                                      │\n"
        "│ Itens: 15 faixas                                                     │\n"
        "│ • [01/15] Abertura em Maré Alta                                      │\n"
        "│ • [02/15] Quando a Cidade Dorme Cedo Demais                          │\n"
        "│ • [03/15] Sinal Verde                                                │\n"
        "│ • [04/15] Cartas Que Eu Nunca Enviei Para Você                       │\n"
        "│ • [05/15] Meio-Dia no Cais                                           │\n"
        "│ • … e mais 10 faixas                                                 │\n"
        "│                                                                      │\n"
        "│ Qualidade entregue: 24bit/44,1kHz · 15 faixas                        │\n"
        "│ Diagnóstico: 15 faixas no limite do catálogo, confirmado pelo        │\n"
        "│              playback (é o máximo deste álbum).                      │\n"
        "╰──────────────────────────────────────────────────────────────────────╯"
    )


def test_resumo_cores_sem_cinza(terminal_limpo):
    ui.configure(largura=80, color=True)
    texto = "\n".join(_resumo_estruturado())
    assert "38;5;245" not in texto  # nada do cinza da caixa antiga
    assert "\x1b[32m15/15" in texto  # Baixadas com tom semântico
    # Rótulo + ":" em accent, valor na cor padrão.
    assert re.search(r"38;2;\d+;\d+;\d+mVelocidade média:\x1b\[0m 9,8 MB/s", texto)
    assert re.search(r"38;2;\d+;\d+;\d+mItens:\x1b\[0m 15 faixas", texto)
    assert re.search(r"38;2;\d+;\d+;\d+mDiagnóstico:\x1b\[0m", texto)


def test_print_summary_estruturado(terminal_limpo, capsys):
    from tidal_dl.downloader import AlbumResult, Downloader, TrackResult

    ui.configure(largura=40, color=False, quiet=False)
    downloader = object.__new__(Downloader)
    downloader.settings = SimpleNamespace(quality=3, progress_json=False)
    faixas = [
        TrackResult(
            track_id=i,
            title=titulo,
            success=True,
            quality="HI_RES_LOSSLESS",
            bit_depth=24,
            sample_rate=44100,
            requested_quality=3,
            item_index=i,
            item_total=15,
            size_bytes=27 * 1024 * 1024,
            quality_reason=("playback confirmou o limite do catálogo para este álbum"),
        )
        for i, titulo in enumerate(_TITULOS, start=1)
    ]
    resultado = AlbumResult(album_id=999, title="Maré Alta", tracks=faixas)
    downloader._print_summary(
        "ÁLBUM",
        "Maré Alta — Edição Comemorativa de Dez Anos",
        resultado,
        elapsed=42.0,
    )
    saida = capsys.readouterr().out
    assert "RESUMO DO ÁLBUM" in saida
    assert "Baixadas        : 15/15" in saida
    assert "Tempo total     : 42,0 s" in saida  # decimal com vírgula
    assert "• … e mais 10 faixas" in saida
    assert "Qualidade entregue:" in saida
    assert "24bit/44,1kHz · 15 faixas" in saida
    assert "Diagnóstico:" in saida
    assert "38;5;245" not in saida
    assert all(len(linha) <= 39 for linha in saida.splitlines())


def test_print_summary_falhas_e_puladas_todas(terminal_limpo, capsys):
    from tidal_dl.downloader import AlbumResult, Downloader, TrackResult

    ui.configure(largura=80, color=False, quiet=False)
    downloader = object.__new__(Downloader)
    downloader.settings = SimpleNamespace(quality=3, progress_json=False)
    faixas = [
        TrackResult(
            track_id=i,
            title=f"Faixa {i}",
            success=True,
            quality="LOSSLESS",
            bit_depth=16,
            sample_rate=44100,
            requested_quality=3,
            item_index=i,
            item_total=12,
        )
        for i in range(1, 10)
    ]
    faixas.append(
        TrackResult(
            track_id=10,
            title="Quebrou",
            success=False,
            error="rede caiu",
            item_index=10,
            item_total=12,
        )
    )
    faixas.append(
        TrackResult(
            track_id=11,
            title="Já tinha",
            success=True,
            skipped=True,
            item_index=11,
            item_total=12,
        )
    )
    faixas.append(
        TrackResult(
            track_id=12,
            title="Quebrou também",
            success=False,
            error="404",
            item_index=12,
            item_total=12,
        )
    )
    resultado = AlbumResult(album_id=999, title="Álbum", tracks=faixas)
    downloader._print_summary("ÁLBUM", "Álbum", resultado, elapsed=10.0)
    saida = capsys.readouterr().out
    assert "• … e mais 4 faixas" in saida
    assert "[10/12] Quebrou — rede caiu" in saida
    assert "[11/12] Já tinha — já existente" in saida
    assert "[12/12] Quebrou também — 404" in saida
    assert "Já existentes" in saida and "Falhas" in saida
