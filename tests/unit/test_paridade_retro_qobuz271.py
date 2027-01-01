"""Paridade retroativa com o qobuz-dl-ultra 2.7.1 (só tidal).

Fecha os furos: `tags --tags-only/--covers-only/--both` + `--force-covers`,
`tags --suggest-names`, `tags --report` (HTML/CSV só leitura),
`tags --continuous-track-numbers` no retroativo e
`lyrics --refazer-pausas`. Sem rede real: API do Tidal e busca de capa
Apple são dublês; arquivos FLAC mínimos reais, como nos demais testes.
"""

import asyncio
import struct
import zlib
from types import SimpleNamespace

import pytest
from tidal_dl.commands import build_parser
from tidal_dl.lyrics_cmd import cmd_lyrics
from tidal_dl.metadata import vocabulario_tidal
from tidal_dl.models import Album, Artist, Track
from tidal_dl.settings import TidalDLSettings
from tidal_dl.tags_cmd import _dicionario_da_api, cmd_tags
from ultra_core.tags import dimensoes_imagem, gravar_tags, ler_capa, ler_tags

pytestmark = pytest.mark.unit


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


def png(largura, altura):
    """PNG mínimo (só cabeçalho): dimensões legíveis sem Pillow."""

    def chunk(tipo, dados):
        corpo = struct.pack(">I", len(dados)) + tipo + dados
        return corpo + struct.pack(">I", zlib.crc32(tipo + dados) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", largura, altura, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b"")


def _album(**extra):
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
    base.update(extra)
    return Album(**base)


def _track(track_id=123, **extra):
    base = dict(
        id=track_id,
        title="Faixa Nova",
        artist=Artist(7, "Artista"),
        artists=[Artist(7, "Artista")],
        album_id=999,
        track_number=3,
        volume_number=1,
        duration=200,
        isrc="BRXXX2400001",
        url=f"https://tidal.com/track/{track_id}",
    )
    base.update(extra)
    return Track(**base)


class ApiFalsa:
    def __init__(self, album=None, faixas=None, letra=None):
        self.album = album or _album()
        self.faixas = faixas if faixas is not None else [_track(123)]
        self.letra = letra or {}
        self.chamadas = []

    async def get_track(self, track_id):
        self.chamadas.append(("track", track_id))
        for faixa in self.faixas:
            if faixa.id == int(track_id):
                return faixa
        return _track(int(track_id))

    async def get_album(self, album_id):
        self.chamadas.append(("album", album_id))
        return self.album

    async def get_album_tracks(self, album_id):
        self.chamadas.append(("album_tracks", album_id))
        return list(self.faixas)

    async def get_lyrics(self, track_id):
        self.chamadas.append(("lyrics", track_id))
        return dict(self.letra)


def _args(**kwargs):
    base = dict(
        DIR=None,
        dry_run=False,
        limit=None,
        max_workers=1,
        resume=False,
        incremental=False,
        no_undo=True,
        undo=None,
        undo_list=False,
        undo_force=False,
        offline=False,
        force=False,
        lyrics_providers=None,
        tags_only=False,
        covers_only=False,
        both=False,
        force_covers=False,
        suggest_names=False,
        report=None,
        continuous_track_numbers=False,
        refazer_pausas=False,
        multi_value_tags=False,
        no_multi_tags=False,
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


def _semear(path, capa=None, **extra):
    tags = {
        "TITLE": "Título Velho",
        "ARTIST": "Artista",
        "ALBUM": "Álbum Velho",
        "TIDALTRACKID": "123",
        "TIDALALBUMID": "999",
        "COMMENT": "Fonte: Tidal\nFaixa Tidal: https://tidal.com/track/123",
    }
    tags.update(extra)
    gravar_tags(path, tags, capa=capa, vocabulario=vocabulario_tidal())
    return path


def _buscador(capa_bytes, registro=None):
    async def buscar(album, track):
        if registro is not None:
            registro.append((album.id if album else None, track.id if track else None))
        return capa_bytes, "Apple/iTunes", None

    return buscar


# --------------------------------------------------------------------- parser
def test_parser_tags_modos_mutuamente_exclusivos():
    parser = build_parser()
    assert parser.parse_args(["tags", "--tags-only"]).tags_only is True
    assert parser.parse_args(["tags", "--covers-only"]).covers_only is True
    assert parser.parse_args(["tags", "--both"]).both is True
    assert parser.parse_args(["tags", "--force-covers"]).force_covers is True
    for combo in (
        ["--tags-only", "--covers-only"],
        ["--tags-only", "--both"],
        ["--covers-only", "--both"],
    ):
        with pytest.raises(SystemExit):
            parser.parse_args(["tags", *combo])


def test_retag_genero_da_fonte_substitui_e_remove_sentinela():
    # Desenho aprovado 2026-12-23: o gênero da fonte é posto de verdade
    # e substitui o existente (antes só completava vazio); sem fonte, o
    # existente válido fica; sentinela sai.
    settings = TidalDLSettings(multi_value_tags=False)
    album = _album(genres=["New genre"])
    track = _track(genres=["New genre"])

    tags, remover = _dicionario_da_api(
        {"GENRE": ["Existing genre"]}, track, album, ".flac", settings=settings
    )
    assert tags["GENRE"] == "New genre"
    assert "GENRE" not in remover

    tags, remover = _dicionario_da_api(
        {"GENRE": ["Existing genre"]}, _track(), _album(), ".flac", settings=settings
    )
    assert tags["GENRE"] == "Existing genre"  # vazio nunca apaga
    assert "GENRE" not in remover

    tags, remover = _dicionario_da_api({"GENRE": ["None"]}, _track(), _album(), ".flac", settings=settings)
    assert "GENRE" not in tags
    assert "GENRE" in remover


def test_parser_suggest_report_continuous_refazer():
    parser = build_parser()
    assert parser.parse_args(["tags", "--suggest-names"]).suggest_names is True
    assert parser.parse_args(["tags", "--report"]).report == "relatorio_biblioteca.html"
    assert parser.parse_args(["tags", "--report", "x.csv"]).report == "x.csv"
    assert parser.parse_args(["tags"]).report is None
    assert parser.parse_args(["tags", "--continuous-track-numbers"]).continuous_track_numbers is True
    assert parser.parse_args(["lyrics", "--refazer-pausas"]).refazer_pausas is True
    assert parser.parse_args(["lyrics"]).refazer_pausas is False


# ------------------------------------------------------------------ só tags
def test_tags_only_consulta_genero_sem_mexer_na_capa(tmp_path, monkeypatch):
    path = _semear(flac_minimo(tmp_path / "a.flac"), capa=png(100, 100))
    registro = []
    chamadas_genero = []

    async def genero_apple(api, album, track, faixas):
        chamadas_genero.append(album.id)
        return ["Rock"]

    monkeypatch.setattr("tidal_dl.genre_lookup._genero_apple", genero_apple)
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), tags_only=True),
            directory=str(tmp_path),
            api=ApiFalsa(),
            settings=TidalDLSettings(),
            buscador_capa=_buscador(png(1500, 1500), registro),
        )
    )
    assert rc == 0
    assert registro == []  # nenhuma capa é buscada
    assert chamadas_genero == [999]
    assert ler_tags(path)["TITLE"] == ["Faixa Nova"]
    assert ler_tags(path)["GENRE"] == ["Rock"]
    assert dimensoes_imagem(ler_capa(path)) == (100, 100)


def test_tags_only_reusa_genero_apple_uma_vez_por_album(tmp_path, monkeypatch):
    primeiro = _semear(flac_minimo(tmp_path / "a.flac"))
    segundo = _semear(flac_minimo(tmp_path / "b.flac"), TIDALTRACKID="124")
    faixas = [_track(123), _track(124)]
    api = ApiFalsa(faixas=faixas)
    chamadas = []

    async def genero_apple(_api, album, track, album_tracks):
        chamadas.append(album.id)
        return ["Rock"]

    monkeypatch.setattr("tidal_dl.genre_lookup._genero_apple", genero_apple)
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), tags_only=True, max_workers=1),
            directory=str(tmp_path),
            api=api,
            settings=TidalDLSettings(),
        )
    )
    assert rc == 0
    assert chamadas == [999]
    assert ler_tags(primeiro)["GENRE"] == ["Rock"]
    assert ler_tags(segundo)["GENRE"] == ["Rock"]


def test_force_covers_com_tags_only_avisa_sem_efeito(tmp_path, capsys):
    _semear(flac_minimo(tmp_path / "a.flac"))
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), tags_only=True, force_covers=True),
            directory=str(tmp_path),
            api=ApiFalsa(),
            settings=TidalDLSettings(),
            buscador_capa=_buscador(png(1500, 1500)),
        )
    )
    assert rc == 0
    assert "--force-covers não troca capa em --tags-only" in capsys.readouterr().out


# ----------------------------------------------------------------- só capas
def test_covers_only_troca_capa_sem_regravar_tags(tmp_path, capsys):
    path = _semear(flac_minimo(tmp_path / "a.flac"), capa=png(100, 100))
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), covers_only=True),
            directory=str(tmp_path),
            api=ApiFalsa(),
            settings=TidalDLSettings(),
            buscador_capa=_buscador(png(1500, 1500)),
        )
    )
    assert rc == 0
    lidas = ler_tags(path)
    assert lidas["TITLE"] == ["Título Velho"]  # nenhuma tag regravada
    assert dimensoes_imagem(ler_capa(path)) == (1500, 1500)
    assert lidas["COVER_SOURCE"] == ["Apple/iTunes"]
    assert "Capa: Apple/iTunes" in lidas["COMMENT"][0]
    out = capsys.readouterr().out
    assert "substituída pela capa da Apple/iTunes" in out  # no bloco
    assert "capa trocada" not in out  # resumo sem o extra Capas


def test_covers_only_mantem_capa_maior_e_force_troca(tmp_path, capsys):
    path = _semear(flac_minimo(tmp_path / "a.flac"), capa=png(2000, 2000))
    buscador = _buscador(png(1500, 1500))
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), covers_only=True),
            directory=str(tmp_path),
            api=ApiFalsa(),
            settings=TidalDLSettings(),
            buscador_capa=buscador,
        )
    )
    assert rc == 0
    assert dimensoes_imagem(ler_capa(path)) == (2000, 2000)  # mantida
    assert "mantida" in capsys.readouterr().out
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), covers_only=True, force_covers=True),
            directory=str(tmp_path),
            api=ApiFalsa(),
            settings=TidalDLSettings(),
            buscador_capa=buscador,
        )
    )
    assert rc == 0
    assert dimensoes_imagem(ler_capa(path)) == (1500, 1500)  # forçada


def test_capa_nao_quadrada_nao_troca_quadrada(tmp_path):
    path = _semear(flac_minimo(tmp_path / "a.flac"), capa=png(1000, 1000))
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), covers_only=True),
            directory=str(tmp_path),
            api=ApiFalsa(),
            settings=TidalDLSettings(),
            buscador_capa=_buscador(png(2000, 1000)),
        )
    )
    assert rc == 0
    assert dimensoes_imagem(ler_capa(path)) == (1000, 1000)


def test_both_padrao_regrava_tags_e_troca_capa(tmp_path, capsys):
    path = _semear(flac_minimo(tmp_path / "a.flac"), capa=png(100, 100))
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), both=True),
            directory=str(tmp_path),
            api=ApiFalsa(),
            settings=TidalDLSettings(),
            buscador_capa=_buscador(png(1500, 1500)),
        )
    )
    assert rc == 0
    assert ler_tags(path)["TITLE"] == ["Faixa Nova"]
    assert dimensoes_imagem(ler_capa(path)) == (1500, 1500)
    assert ler_tags(path)["COVER_SOURCE"] == ["Apple/iTunes"]


def test_covers_only_dry_run_nao_grava(tmp_path):
    path = _semear(flac_minimo(tmp_path / "a.flac"), capa=png(100, 100))
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), covers_only=True, dry_run=True),
            directory=str(tmp_path),
            api=ApiFalsa(),
            settings=TidalDLSettings(),
            buscador_capa=_buscador(png(1500, 1500)),
        )
    )
    assert rc == 0
    assert dimensoes_imagem(ler_capa(path)) == (100, 100)


def test_capa_nao_encontrada_mantem_e_nao_falha(tmp_path, capsys):
    path = _semear(flac_minimo(tmp_path / "a.flac"), capa=png(100, 100))

    async def buscar(album, track):
        return None, None, "nenhum candidato passou pelos filtros"

    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), covers_only=True),
            directory=str(tmp_path),
            api=ApiFalsa(),
            settings=TidalDLSettings(),
            buscador_capa=buscar,
        )
    )
    assert rc == 0
    assert dimensoes_imagem(ler_capa(path)) == (100, 100)
    assert "não encontrada na Apple" in capsys.readouterr().out


# -------------------------------------------------------------- suggest-names
def test_suggest_names_so_leitura_e_linha_de_config(tmp_path, capsys):
    for i in range(4):
        path = flac_minimo(tmp_path / f"f{i}.flac")
        gravar_tags(path, {"TITLE": f"F{i}", "ARTIST": "Fulano, O Tal, Convidado"}, opcoes=_sem_quebra())
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), suggest_names=True),
            directory=str(tmp_path),
            settings=TidalDLSettings(),
        )
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "Fulano, O Tal" in out
    assert "artists_with_comma = Fulano, O Tal" in out
    assert "[tidal]" in out


def _sem_quebra():
    from ultra_core.tags import OpcoesTags

    return OpcoesTags(multi_value_fields=frozenset())


def test_suggest_names_pasta_inexistente_sai_1(tmp_path):
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path / "nao"), suggest_names=True),
            directory=str(tmp_path),
            settings=TidalDLSettings(),
        )
    )
    assert rc == 1


def test_artists_with_comma_do_config_protege_na_normalizacao(tmp_path):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(path, {"TITLE": "F", "ARTIST": "Fulano, O Tal, Convidado"}, opcoes=_sem_quebra())
    settings = TidalDLSettings(multi_value_tags=True, artists_with_comma="Fulano, O Tal")
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), offline=True, tags_only=True),
            directory=str(tmp_path),
            settings=settings,
        )
    )
    assert rc == 0
    assert ler_tags(path)["ARTIST"] == ["Fulano, O Tal", "Convidado"]


# --------------------------------------------------------------------- report
def test_report_html_e_csv_so_leitura(tmp_path, capsys):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(path, {"TITLE": "F", "ARTIST": "Artista", "ALBUM": "Álbum"})
    antes = (tmp_path / "a.flac").read_bytes()
    destino = tmp_path / "rel.html"
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), report=str(destino)),
            directory=str(tmp_path),
            settings=TidalDLSettings(),
        )
    )
    assert rc == 0
    html = destino.read_text(encoding="utf-8")
    assert "Relatório da biblioteca" in html and "Sem capa" in html
    assert "Sem ID do Tidal da faixa" in html
    assert (tmp_path / "a.flac").read_bytes() == antes  # só leitura
    destino_csv = tmp_path / "rel.csv"
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), report=str(destino_csv)),
            directory=str(tmp_path),
            settings=TidalDLSettings(),
        )
    )
    assert rc == 0
    csv = destino_csv.read_text(encoding="utf-8-sig")
    assert csv.splitlines()[0].startswith("pasta,arquivo,artista")
    assert "Sem capa" in csv


def test_report_sem_musicas_e_pasta_inexistente_saem_1(tmp_path):
    assert (
        asyncio.run(
            cmd_tags(
                _args(DIR=str(tmp_path), report=str(tmp_path / "r.html")),
                directory=str(tmp_path),
                settings=TidalDLSettings(),
            )
        )
        == 1
    )
    assert not (tmp_path / "r.html").exists()
    assert (
        asyncio.run(
            cmd_tags(
                _args(DIR=str(tmp_path / "nao"), report=str(tmp_path / "r.html")),
                directory=str(tmp_path),
                settings=TidalDLSettings(),
            )
        )
        == 1
    )


# ------------------------------------------------------- numeração contínua
def _album_dois_discos():
    faixas = [_track(100 + n, track_number=n, volume_number=1) for n in range(1, 6)] + [
        _track(200 + n, track_number=n, volume_number=2) for n in range(1, 7)
    ]
    album = _album(number_of_tracks=11, number_of_volumes=2)
    return album, faixas


def test_continuous_no_retroativo_numera_1_a_n(tmp_path):
    album, faixas = _album_dois_discos()
    path = _semear(flac_minimo(tmp_path / "a.flac"), TIDALTRACKID="201", TRACKNUMBER="1", DISCNUMBER="2")
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), tags_only=True, continuous_track_numbers=True),
            directory=str(tmp_path),
            api=ApiFalsa(album, faixas),
            settings=TidalDLSettings(),
        )
    )
    assert rc == 0
    lidas = ler_tags(path)
    assert lidas["TRACKNUMBER"] == ["6"] and lidas["TRACKTOTAL"] == ["11"]
    assert lidas["DISCNUMBER"] == ["2"] and lidas["DISCTOTAL"] == ["2"]


def test_continuous_por_config_e_lista_parcial_mantem_por_disco(tmp_path):
    album, faixas = _album_dois_discos()
    path = _semear(flac_minimo(tmp_path / "a.flac"), TIDALTRACKID="201", TRACKNUMBER="1", DISCNUMBER="2")
    # Lista parcial (10 de 11): sem numeração contínua inventada.
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), tags_only=True),
            directory=str(tmp_path),
            api=ApiFalsa(album, faixas[:-1]),
            settings=TidalDLSettings(continuous_track_numbers=True),
        )
    )
    assert rc == 0
    assert ler_tags(path)["TRACKNUMBER"] == ["1"]


# ------------------------------------------------------------- refazer pausas
LETRA_ERRADA = "[00:01.00]Verso 1\n[00:07.00] ♪ ♪ ♪\n[00:10.00]Verso 2"
# Marcador explícito vazio em 4s, próximo verso em 10s: pausa de 6s.
SUBTITLES_PAUSA = "[00:01.00]Verso 1\n[00:04.00]\n[00:10.00]Verso 2"
# Marcador em 4s, próximo verso em 4,6s: pausa curta, sem símbolo.
SUBTITLES_CURTA = "[00:01.00]Verso 1\n[00:04.00]\n[00:04.60]Verso 2"


def _semear_letra(path, letra=LETRA_ERRADA, fonte="Tidal", **extra):
    tags = {
        "TITLE": "Faixa",
        "ARTIST": "Artista",
        "ALBUM": "Álbum",
        "TIDALTRACKID": "123",
        "LYRICS": letra,
        "LYRICS_SOURCE": fonte,
        "LYRICS_BILINGUAL": "0",
    }
    tags.update(extra)
    gravar_tags(path, tags, vocabulario=vocabulario_tidal())
    return path


def _rodar_refazer(tmp_path, api, *, settings=None, **kwargs):
    return asyncio.run(
        cmd_lyrics(
            _args(DIR=str(tmp_path), refazer_pausas=True, **kwargs),
            directory=str(tmp_path),
            settings=settings or TidalDLSettings(),
            api=api,
            journal_base=str(tmp_path / "cfg"),
        )
    )


def test_refazer_pausas_move_simbolo_e_regrava(tmp_path, capsys):
    path = _semear_letra(flac_minimo(tmp_path / "a.flac"))
    api = ApiFalsa(letra={"lyrics": "Verso 1\nVerso 2", "subtitles": SUBTITLES_PAUSA})
    assert _rodar_refazer(tmp_path, api) == 0
    letra = ler_tags(path)["LYRICS"][0]
    assert "[00:04.00] ♪ ♪ ♪" in letra and "[00:07.00]" not in letra
    assert "refeitas: 1 → 1" in capsys.readouterr().out


def test_refazer_pausas_registra_origem_no_ttml_sidecar(tmp_path):
    path = _semear_letra(flac_minimo(tmp_path / "a.flac"))
    api = ApiFalsa(letra={"lyrics": "Verso 1\nVerso 2", "subtitles": SUBTITLES_PAUSA})
    settings = TidalDLSettings(lyrics_format="ttml", lyrics_location="arquivo")

    assert _rodar_refazer(tmp_path, api, settings=settings) == 0

    from tidal_dl.letras.lyrics_cmd import _fonte_ttml_sidecar

    sidecar = path.replace(".flac", ".ttml")
    with open(sidecar, encoding="utf-8") as handle:
        assert _fonte_ttml_sidecar(handle.read()) == "Tidal"


def test_refazer_pausas_curta_remove_simbolo(tmp_path, capsys):
    path = _semear_letra(flac_minimo(tmp_path / "a.flac"))
    api = ApiFalsa(letra={"lyrics": "Verso 1\nVerso 2", "subtitles": SUBTITLES_CURTA})
    assert _rodar_refazer(tmp_path, api) == 0
    assert "♪" not in ler_tags(path)["LYRICS"][0]
    assert "refeitas: 1 → 0" in capsys.readouterr().out


def test_refazer_pausas_ja_corretas_nao_regrava(tmp_path, capsys):
    letra_certa = "[00:01.00]Verso 1\n[00:04.00] ♪ ♪ ♪\n[00:10.00]Verso 2"
    _semear_letra(flac_minimo(tmp_path / "a.flac"), letra=letra_certa)
    antes = (tmp_path / "a.flac").read_bytes()
    api = ApiFalsa(letra={"lyrics": "Verso 1\nVerso 2", "subtitles": SUBTITLES_PAUSA})
    assert _rodar_refazer(tmp_path, api) == 0
    assert (tmp_path / "a.flac").read_bytes() == antes
    assert "Pausas já corretas (1)" in capsys.readouterr().out


def test_refazer_pausas_filtro_local_sem_rede(tmp_path, capsys):
    _semear_letra(flac_minimo(tmp_path / "a.flac"), letra="[00:01.00]Verso 1\n[00:10.00]Verso 2")
    _semear_letra(flac_minimo(tmp_path / "b.flac"), fonte="BiniLyrics")
    api = ApiFalsa(letra={"subtitles": SUBTITLES_PAUSA})
    assert _rodar_refazer(tmp_path, api) == 0
    assert api.chamadas == []  # sem símbolo / outro provedor: sem consulta
    out = " ".join(capsys.readouterr().out.split())
    assert "A letra não tem ♪ ♪ ♪" in out
    assert "só letras do Tidal são refeitas" in out


def test_refazer_pausas_dry_run_e_resume_ignorado(tmp_path, capsys):
    _semear_letra(flac_minimo(tmp_path / "a.flac"))
    antes = (tmp_path / "a.flac").read_bytes()
    api = ApiFalsa(letra={"lyrics": "Verso 1\nVerso 2", "subtitles": SUBTITLES_PAUSA})
    assert _rodar_refazer(tmp_path, api, dry_run=True, resume=True) == 0
    assert (tmp_path / "a.flac").read_bytes() == antes
    assert "--resume/--incremental não valem com --refazer-pausas" in capsys.readouterr().out
