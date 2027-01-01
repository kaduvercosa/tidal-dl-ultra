"""Retroativo de tags em streaming por álbum + gênero posto.

Cobre o desenho aprovado em vídeo (2026-12-29): pré-varredura de IDs
só p/ índice/grupo, bloco com flush na ordem de conclusão do pool
(também com API, sem esperar o álbum fechar), painel ÁLBUM uma vez
junto do primeiro item do grupo (Título/Artista/Tipo/Faixas N de
M/Gênero+fonte/Capa reaproveitada com aviso único), painel SEM ID DO
TIDAL, índice ``[03/16]`` sem posição no título, resumo sem os extras
Álbuns/API/Gênero/Campos/Capas, gênero da cadeia faixa Tidal -> álbum
Tidal -> Apple substituindo o existente conforme o ``multi_tags``
(FLAC/MP3/M4A), vazio nunca apagando, offline/sem ID convertendo o
existente, ``--covers-only`` sem tocar no gênero, ``no_genre_tag``,
sentinelas, single/multi-CD/compilação/parcial/erro/já correto/dry-run/
limit e tela estreita. Sem rede real: API do Tidal, v2 de gênero e
Apple são dublês.
"""

import asyncio
import struct
import zlib
from pathlib import Path
from types import SimpleNamespace

import mutagen.id3 as id3
import pytest
from mutagen.mp4 import MP4
from tidal_dl.genre_lookup import GenreLookup, generos_validos
from tidal_dl.metadata import vocabulario_tidal
from tidal_dl.models import Album, Artist, Track
from tidal_dl.settings import TidalDLSettings
from tidal_dl.tags_cmd import _CacheCapas, _dicionario_da_api, cmd_tags, processar_arquivo
from ultra_core.tags import OpcoesTags, gravar_tags, ler_tags

from tidal_dl import ui
from tidal_dl.api import genre_lookup
from tidal_dl.api.api_v2 import TidalAPIV2

pytestmark = pytest.mark.unit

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


def png(largura, altura):
    def chunk(tipo, dados):
        corpo = struct.pack(">I", len(dados)) + tipo + dados
        return corpo + struct.pack(">I", zlib.crc32(tipo + dados) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", largura, altura, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b"")


def _album(album_id=999, **extra):
    base = dict(
        id=album_id,
        title=f"Álbum {album_id}",
        artist=Artist(7, "Artista A"),
        artists=[Artist(7, "Artista A")],
        release_date="2024-05-01",
        number_of_tracks=12,
        number_of_volumes=1,
        upc="123456789012",
        url=f"https://tidal.com/album/{album_id}",
    )
    base.update(extra)
    return Album(**base)


def _track(track_id, album_id=999, **extra):
    base = dict(
        id=track_id,
        title=f"Faixa {track_id}",
        artist=Artist(7, "Artista A"),
        artists=[Artist(7, "Artista A")],
        album_id=album_id,
        track_number=track_id % 100,
        volume_number=1,
        duration=200,
        url=f"https://tidal.com/track/{track_id}",
    )
    base.update(extra)
    return Track(**base)


class ApiFalsa:
    """Tidal dublê com vários álbuns; atraso por álbum p/ provar o buffer."""

    def __init__(self, albums, tracks, atrasos=None, falhar_tracks=()):
        self.albums = {album.id: album for album in albums}
        self.tracks = {track.id: track for track in tracks}
        self.atrasos = atrasos or {}
        self.falhar_tracks = set(falhar_tracks)
        self.chamadas = []

    async def get_track(self, track_id):
        self.chamadas.append(("track", int(track_id)))
        if int(track_id) in self.falhar_tracks:
            raise RuntimeError("faixa indisponível")
        return self.tracks[int(track_id)]

    async def get_album(self, album_id):
        self.chamadas.append(("album", int(album_id)))
        atraso = self.atrasos.get(int(album_id), 0)
        if atraso:
            await asyncio.sleep(atraso)
        return self.albums[int(album_id)]

    async def get_album_tracks(self, album_id):
        self.chamadas.append(("album_tracks", int(album_id)))
        return [t for t in self.tracks.values() if t.album_id == int(album_id)]


def _args(**kwargs):
    base = dict(
        DIR=None,
        dry_run=False,
        limit=None,
        max_workers=3,
        resume=False,
        incremental=False,
        no_undo=True,
        undo=None,
        undo_list=False,
        undo_force=False,
        offline=False,
        tags_only=True,
        covers_only=False,
        both=False,
        force_covers=False,
        suggest_names=False,
        report=None,
        continuous_track_numbers=False,
        multi_value_tags=False,
        no_multi_tags=False,
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


def _semear(path, track_id, album_id=999, capa=None, **extra):
    tags = {
        "TITLE": f"Velha {track_id}",
        "ARTIST": "Artista A",
        "ALBUM": f"Álbum {album_id}",
        "TRACKNUMBER": str(track_id % 100),
        "TIDALTRACKID": str(track_id),
        "TIDALALBUMID": str(album_id),
    }
    tags.update(extra)
    gravar_tags(path, tags, capa=capa, vocabulario=vocabulario_tidal())
    return path


@pytest.fixture(autouse=True)
def _genero_sem_rede(monkeypatch):
    """v2 e Apple vazios por padrão; cada teste sobrescreve o que usa."""

    async def sem_v2(self, ident):
        return []

    async def sem_apple(api, album, track, faixas):
        return []

    monkeypatch.setattr(TidalAPIV2, "get_track_genres", sem_v2)
    monkeypatch.setattr(TidalAPIV2, "get_album_genres", sem_v2)
    monkeypatch.setattr(genre_lookup, "_genero_apple", sem_apple)


def _rodar(tmp_path, api=None, settings=None, **kwargs):
    return asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), **kwargs),
            directory=str(tmp_path),
            api=api,
            settings=settings or TidalDLSettings(),
        )
    )


# --------------------------------------------------------------- agrupamento
def test_streaming_painel_no_primeiro_item_do_grupo_e_sem_id(tmp_path, capsys):
    # Arquivos intercalados A B A + sem ID: cada bloco sai ao concluir,
    # o painel de cada grupo sai uma vez, com o primeiro item dele.
    album_a = _album(999, title="Álbum A", genres=["Rock", "Alternative"])
    album_b = _album(888, title="Álbum B", number_of_tracks=10)
    tracks = [
        _track(101, 999, track_number=1),
        _track(102, 999, track_number=2),
        _track(201, 888, track_number=1),
    ]
    _semear(flac_minimo(tmp_path / "a1.flac"), 101, 999, GENRE="Pop")
    _semear(flac_minimo(tmp_path / "b1.flac"), 201, 888)
    _semear(flac_minimo(tmp_path / "a2.flac"), 102, 999, GENRE="Pop")
    solto = flac_minimo(tmp_path / "z.flac")
    gravar_tags(solto, {"TITLE": "Solta", "ARTIST": "X", "GENRE": "Jazz, Fusion"}, opcoes=SEM_QUEBRA)
    api = ApiFalsa([album_a, album_b], tracks, atrasos={999: 0.05})
    rc = _rodar(tmp_path, api, TidalDLSettings(multi_value_tags=True))
    assert rc == 0
    out = capsys.readouterr().out
    assert out.count("╭─ ÁLBUM") == 2  # um painel por álbum
    assert out.count("SEM ID DO TIDAL") == 1
    # Painel antes do primeiro bloco do grupo, sem posição no título.
    assert out.index("Álbum A") < min(out.index("[01/04]"), out.index("[02/04]"))
    assert out.index("Álbum B") < out.index("[03/04]")
    assert out.index("SEM ID DO TIDAL") < out.index("[04/04]")
    assert "[01/12]" not in out and "[02/12]" not in out
    assert "Faixas : 2 de 12 encontradas" in out  # parcial: N de M
    assert "Gênero : Rock · Alternative (Tidal)" in out
    assert "Tipo   : álbum" in out
    # Resumo sem os extras Álbuns/API/Gênero/Campos/Capas.
    assert "Álbuns" not in out and "Gênero posto" not in out
    assert "Pela API" not in out and "Campos mais alterados" not in out
    # Sem ID: gênero existente convertido (multi ligado), nenhum inventado.
    assert ler_tags(solto)["GENRE"] == ["Jazz", "Fusion"]


def test_capa_reaproveitada_aviso_unico_no_painel(tmp_path, capsys):
    album = _album(999, genres=["Rock"])
    tracks = [_track(101, 999, track_number=1), _track(102, 999, track_number=2)]
    for track in tracks:
        _semear(flac_minimo(tmp_path / f"{track.id}.flac"), track.id, 999, capa=png(100, 100))
    buscas = []

    async def buscar(album_, track):
        buscas.append(track.id)
        return png(1500, 1500), "Apple/iTunes", None

    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), tags_only=False, both=True),
            directory=str(tmp_path),
            api=ApiFalsa([album], tracks),
            settings=TidalDLSettings(),
            buscador_capa=buscar,
        )
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert len(buscas) == 1  # busca única por álbum
    assert out.count("Apple única, reaproveitada") == 1  # aviso único, no painel
    assert "Capa   : Apple única, reaproveitada nas 2 faixas" in out


@pytest.mark.parametrize("levanta_excecao", [False, True])
def test_falha_da_capa_apple_e_reaproveitada_no_album(levanta_excecao):
    album = _album(999)
    tracks = [_track(101, 999, track_number=1), _track(102, 999, track_number=2)]
    chamadas = []

    async def buscar(album_, track, faixas):
        chamadas.append(track.id)
        await asyncio.sleep(0)
        if levanta_excecao:
            raise TimeoutError("prazo Apple")
        return None, None, "busca Apple excedeu 30 s", "not_found"

    cache = _CacheCapas(buscar)

    async def executar():
        return await asyncio.gather(*(cache.obter(album, track, tracks) for track in tracks))

    resultados = asyncio.run(executar())
    assert len(chamadas) == 1
    assert sum("busca única do álbum" in resultado[2] for resultado in resultados) == 1
    assert (
        sum(
            ("prazo Apple" in resultado[2]) or ("busca Apple excedeu 30 s" in resultado[2])
            for resultado in resultados
        )
        == 1
    )
    assert all(resultado[0] is None for resultado in resultados)


def test_single_compilacao_parcial(tmp_path, capsys):
    album = _album(
        999,
        title="Coletânea",
        type="COMPILATION",
        artist=Artist(1, "Various Artists"),
        artists=[Artist(1, "Various Artists")],
        number_of_tracks=12,
        genres=["Pop"],
    )
    track = _track(101, 999, track_number=3, artist=Artist(9, "Cantora"), artists=[Artist(9, "Cantora")])
    _semear(flac_minimo(tmp_path / "a.flac"), 101, 999, ARTIST="Cantora")
    assert _rodar(tmp_path, ApiFalsa([album], [track])) == 0
    out = capsys.readouterr().out
    assert "Artista: Various Artists" in out  # artista do álbum
    assert "Tipo   : compilação" in out
    assert "Faixas : 1 de 12 encontradas" in out
    assert "[01/01] Cantora - Velha 101" in out  # sem posição; faixa mantém o artista


def test_multi_cd_um_painel_e_indices_do_lote(tmp_path, capsys):
    album = _album(999, number_of_tracks=3, number_of_volumes=2, genres=["Rock"])
    tracks = [
        _track(101, 999, track_number=1, volume_number=1),
        _track(102, 999, track_number=2, volume_number=1),
        _track(201, 999, track_number=1, volume_number=2),
    ]
    for track in tracks:
        _semear(
            flac_minimo(tmp_path / f"{track.id}.flac"),
            track.id,
            999,
            TRACKNUMBER=str(track.track_number),
            DISCNUMBER=str(track.volume_number),
        )
    assert _rodar(tmp_path, ApiFalsa([album], tracks)) == 0
    out = capsys.readouterr().out
    assert out.count("╭─ ÁLBUM") == 1
    assert "[01/03]" in out and "[02/03]" in out and "[03/03]" in out
    assert "[CD1" not in out and "[CD2" not in out  # sem posição no título


def test_erro_numa_faixa_bloco_vermelho_dentro_do_album(tmp_path, capsys):
    album = _album(999, genres=["Rock"])
    tracks = [_track(101, 999, track_number=1), _track(102, 999, track_number=2)]
    _semear(flac_minimo(tmp_path / "a.flac"), 101, 999)
    _semear(flac_minimo(tmp_path / "b.flac"), 102, 999)
    api = ApiFalsa([album], tracks, falhar_tracks={101})
    rc = _rodar(tmp_path, api)
    assert rc == 1
    out = capsys.readouterr().out
    assert out.index("╭─ ÁLBUM") < out.index("faixa indisponível")
    assert "[01/02]" in out and "[02/02]" in out
    assert str(tmp_path / "a.flac") not in out  # erro sem caminho
    assert "faixa indisponível" in out
    assert ler_tags(str(tmp_path / "b.flac"))["GENRE"] == ["Rock"]  # resto continua


def test_limit_corta_antes_de_agrupar_e_dry_run(tmp_path, capsys):
    album = _album(999, genres=["Rock", "Pop"])
    tracks = [_track(100 + i, 999, track_number=i) for i in (1, 2, 3)]
    paths = [_semear(flac_minimo(tmp_path / f"{t.id}.flac"), t.id, 999, GENRE="Jazz") for t in tracks]
    antes = [Path(p).read_bytes() for p in paths]
    rc = _rodar(tmp_path, ApiFalsa([album], tracks), limit=1, dry_run=True)
    assert rc == 0
    out = capsys.readouterr().out
    assert "Faixas : 1 de 12 encontradas" in out  # painel diz quantas entraram
    assert "regravaria" in out and "Gênero que seria posto" not in out
    assert [Path(p).read_bytes() for p in paths] == antes  # dry-run não grava


def test_ja_correto_nao_regrava(tmp_path, capsys):
    album = _album(999, genres=["Rock"])
    track = _track(101, 999, track_number=1)
    path = _semear(flac_minimo(tmp_path / "a.flac"), 101, 999, GENRE="Jazz")
    api = ApiFalsa([album], [track])
    assert _rodar(tmp_path, api) == 0
    capsys.readouterr()
    bytes_antes = Path(path).read_bytes()
    assert _rodar(tmp_path, api) == 0
    out = capsys.readouterr().out
    assert "já normalizado" in out
    assert Path(path).read_bytes() == bytes_antes
    assert "Gênero posto" not in out  # resumo sem o extra de gênero


def test_tela_estreita_painel_curto(tmp_path, capsys):
    album = _album(999, title="Álbum Exemplo", genres=["Rock", "Alternative"])
    track = _track(101, 999, track_number=1)
    _semear(flac_minimo(tmp_path / "a.flac"), 101, 999)
    ui.configure(quiet=False, verbose=False, color=False, largura=40)
    assert _rodar(tmp_path, ApiFalsa([album], [track])) == 0
    out = capsys.readouterr().out
    assert "Artista A · 1 de 12 faixas" in out
    assert "Gênero: Rock · Alternative (Tidal)" in out
    # Sem cor, a URL do diff do COMMENT sai íntegra numa linha lógica
    # copiável (desenho do núcleo); todo o resto cabe nas 40 colunas.
    assert all(len(linha) <= 40 or "https://" in linha for linha in out.splitlines())


# -------------------------------------------------------------------- gênero
@pytest.mark.parametrize("multi", [True, False])
def test_genero_substitui_existente_conforme_multi(tmp_path, multi):
    album = _album(999, genres=["Rock", "Alternative"])
    track = _track(101, 999, track_number=1)
    path = _semear(flac_minimo(tmp_path / "a.flac"), 101, 999, GENRE="Pop")
    assert _rodar(tmp_path, ApiFalsa([album], [track]), TidalDLSettings(multi_value_tags=multi)) == 0
    esperado = ["Rock", "Alternative"] if multi else ["Rock, Alternative"]
    assert ler_tags(path)["GENRE"] == esperado


@pytest.mark.parametrize("ext,criador", [("mp3", mp3_minimo), ("m4a", m4a_minimo)])
def test_genero_multi_mp3_m4a_valores_separados(tmp_path, ext, criador):
    # Fonte com valor juntado e repetido: quebra e deduplica.
    album = _album(999)
    track = _track(101, 999, track_number=1, genres=["Rock, Pop", "Alternative", "rock"])
    path = _semear(criador(tmp_path / f"a.{ext}"), 101, 999, GENRE="Jazz")
    assert _rodar(tmp_path, ApiFalsa([album], [track]), TidalDLSettings(multi_value_tags=True)) == 0
    assert ler_tags(path)["GENRE"] == ["Rock", "Pop", "Alternative"]
    if ext == "mp3":
        tags = id3.ID3(path)
        assert tags.version == (2, 4, 0)  # TCON multivalorado é ID3 v2.4
        assert tags.getall("TCON")[0].text == ["Rock", "Pop", "Alternative"]
    else:
        assert MP4(path).tags["\xa9gen"] == ["Rock", "Pop", "Alternative"]


def test_cadeia_faixa_tidal_vence_album_e_apple(tmp_path, monkeypatch, capsys):
    album = _album(999)
    track = _track(101, 999, track_number=1)
    path = _semear(flac_minimo(tmp_path / "a.flac"), 101, 999, GENRE="Pop")

    async def v2_track(self, ident):
        return ["Hip-Hop", "Rap"]

    async def v2_album(self, ident):
        return ["Jazz"]

    async def apple(api, album_, track_, faixas):
        return ["Fusion"]

    monkeypatch.setattr(TidalAPIV2, "get_track_genres", v2_track)
    monkeypatch.setattr(TidalAPIV2, "get_album_genres", v2_album)
    monkeypatch.setattr(genre_lookup, "_genero_apple", apple)
    assert _rodar(tmp_path, ApiFalsa([album], [track]), TidalDLSettings(multi_value_tags=True)) == 0
    assert ler_tags(path)["GENRE"] == ["Hip-Hop", "Rap"]
    assert "(Tidal)" in capsys.readouterr().out


def test_cadeia_album_tidal_e_depois_apple_varios(tmp_path, monkeypatch, capsys):
    album = _album(999)
    track = _track(101, 999, track_number=1)
    path = _semear(flac_minimo(tmp_path / "a.flac"), 101, 999, GENRE="Pop")

    async def v2_album(self, ident):
        return ["Jazz", "Fusion"]

    monkeypatch.setattr(TidalAPIV2, "get_album_genres", v2_album)
    assert _rodar(tmp_path, ApiFalsa([album], [track]), TidalDLSettings(multi_value_tags=True)) == 0
    assert ler_tags(path)["GENRE"] == ["Jazz", "Fusion"]

    # Sem Tidal: Apple, vários gêneros, fonte nomeada e contada.
    path2 = _semear(flac_minimo(tmp_path / "b.flac"), 101, 999, GENRE="Pop")

    async def sem_v2(self, ident):
        return []

    async def apple(api, album_, track_, faixas):
        return ["Soul", "Funk"]

    monkeypatch.setattr(TidalAPIV2, "get_album_genres", sem_v2)
    monkeypatch.setattr(genre_lookup, "_genero_apple", apple)
    (tmp_path / "a.flac").unlink()
    assert (
        _rodar(
            tmp_path,
            ApiFalsa([_album(999)], [_track(101, 999, track_number=1)]),
            TidalDLSettings(multi_value_tags=True),
        )
        == 0
    )
    assert ler_tags(path2)["GENRE"] == ["Soul", "Funk"]
    out = capsys.readouterr().out
    assert "(Apple)" in out and "0 Tidal, 1 Apple" not in out


def test_sem_fonte_mantem_existente_e_sentinela_sai(tmp_path, capsys):
    album = _album(999)
    track = _track(101, 999, track_number=1)
    path = _semear(flac_minimo(tmp_path / "a.flac"), 101, 999)
    gravar_tags(path, {"GENRE": ["Rock, Pop"]}, opcoes=SEM_QUEBRA)
    assert _rodar(tmp_path, ApiFalsa([album], [track]), TidalDLSettings(multi_value_tags=True)) == 0
    assert ler_tags(path)["GENRE"] == ["Rock", "Pop"]  # convertido, não apagado
    out = capsys.readouterr().out
    assert "Rock · Pop (arquivo)" in out  # existente mantido, no painel
    assert "Sem gênero na fonte" not in out

    gravar_tags(path, {"GENRE": ["Unknown"]}, opcoes=SEM_QUEBRA)
    assert _rodar(tmp_path, ApiFalsa([_album(999)], [_track(101, 999, track_number=1)])) == 0
    assert "GENRE" not in ler_tags(path)


def test_no_genre_remove_e_covers_only_nao_toca(tmp_path, capsys):
    album = _album(999, genres=["Rock"])
    track = _track(101, 999, track_number=1)
    path = _semear(flac_minimo(tmp_path / "a.flac"), 101, 999, GENRE="Pop", capa=png(100, 100))

    async def buscar(album_, track_):
        return png(1500, 1500), "Apple/iTunes", None

    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), tags_only=False, covers_only=True),
            directory=str(tmp_path),
            api=ApiFalsa([album], [track]),
            settings=TidalDLSettings(),
            buscador_capa=buscar,
        )
    )
    assert rc == 0
    assert ler_tags(path)["GENRE"] == ["Pop"]  # covers-only não toca
    out = capsys.readouterr().out
    assert "╭─ ÁLBUM" in out  # painel aparece mesmo assim
    assert "Pop (arquivo; --covers-only não toca)" in out

    assert _rodar(tmp_path, ApiFalsa([album], [track]), TidalDLSettings(no_genre_tag=True)) == 0
    assert "GENRE" not in ler_tags(path)
    assert "removido (no_genre_tag)" in capsys.readouterr().out


@pytest.mark.parametrize("multi,esperado", [(True, ["Rock", "Pop", "Jazz"]), (False, ["Rock, Pop, Jazz"])])
def test_offline_converte_existente_sem_painel(tmp_path, capsys, multi, esperado):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        path,
        {
            "TITLE": "Faixa",
            "ARTIST": "A",
            "ALBUM": "Álbum",
            "TIDALALBUMID": "999",
            "GENRE": ["Rock, Pop", "Jazz"],
        },
        opcoes=SEM_QUEBRA,
    )
    rc = _rodar(tmp_path, None, TidalDLSettings(multi_value_tags=multi), offline=True, tags_only=False)
    assert rc == 0
    assert ler_tags(path)["GENRE"] == esperado
    assert "╭─ ÁLBUM" not in capsys.readouterr().out  # offline: sem painel/busca


def test_offline_sentinela_sai(tmp_path):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(path, {"TITLE": "Faixa", "GENRE": ["None"]}, opcoes=SEM_QUEBRA)
    resultado = processar_arquivo(path, settings=TidalDLSettings())
    assert "GENRE" not in ler_tags(path)
    assert any(m.startswith("GENRE:") for m in resultado.mudancas)


def test_bug_genre_lista_com_virgula_multi():
    # O bug: GENRE=["Rock, Pop"] atravessava o multi como um valor só.
    assert generos_validos(["Rock, Pop", "rock", "Unknown", "Jazz"]) == ["Rock", "Pop", "Jazz"]
    tags, _ = _dicionario_da_api(
        {"GENRE": ["Rock, Pop"]},
        _track(101, 999, track_number=1),
        _album(999),
        ".flac",
        settings=TidalDLSettings(multi_value_tags=True),
    )
    assert tags["GENRE"] == ["Rock", "Pop"]
    tags, _ = _dicionario_da_api(
        {"GENRE": ["Rock", "Pop"]},
        _track(101, 999, track_number=1),
        _album(999),
        ".flac",
        settings=TidalDLSettings(multi_value_tags=False),
    )
    assert tags["GENRE"] == "Rock, Pop"


def test_resolver_cadeia_e_fonte(monkeypatch):
    lookup = GenreLookup(object())
    track = SimpleNamespace(id="17", genres=[])
    album = SimpleNamespace(id="42", genres=["Jazz"])

    async def nao_consultar(*args):
        raise AssertionError("álbum já tem gênero")

    monkeypatch.setattr(lookup.v2, "get_track_genres", nao_consultar)
    assert asyncio.run(lookup.resolver(track, album)) == (["Jazz"], "Tidal")
    album.genres = []
    assert asyncio.run(lookup.resolver(track, album, apple=False)) == ([], "")


# --------------------------------------------------------------- devin PR #138
def test_genero_album_cacheado_nao_vence_genero_da_faixa_seguinte(tmp_path, capsys, monkeypatch):
    # Faixa 1 sem gênero próprio usa o fallback do álbum (v2); a faixa 2
    # tem gênero próprio na v2 e não pode herdar o Rock cacheado.
    async def v2_faixa(self, ident):
        return ["Rap"] if int(ident) == 102 else []

    async def v2_album(self, ident):
        return ["Rock"]

    monkeypatch.setattr(TidalAPIV2, "get_track_genres", v2_faixa)
    monkeypatch.setattr(TidalAPIV2, "get_album_genres", v2_album)
    album = _album(999)
    tracks = [_track(101, 999, track_number=1), _track(102, 999, track_number=2)]
    f1 = _semear(flac_minimo(tmp_path / "1.flac"), 101, 999)
    f2 = _semear(flac_minimo(tmp_path / "2.flac"), 102, 999)
    rc = _rodar(tmp_path, ApiFalsa([album], tracks), max_workers=1)
    assert rc == 0
    assert ler_tags(f1)["GENRE"] == ["Rock"]
    assert ler_tags(f2)["GENRE"] == ["Rap"]
    assert album.genres == []  # resolver não muta o modelo compartilhado


def test_genero_apple_repetido_continua_apple(tmp_path, capsys, monkeypatch):
    # Mesma faixa em dois arquivos: a fonte continua Apple nas duas
    # (mutar o modelo faria a segunda contar como Tidal).
    async def com_apple(api, album, track, faixas):
        return ["Jazz"]

    monkeypatch.setattr(genre_lookup, "_genero_apple", com_apple)
    album = _album(999)
    track = _track(101, 999, track_number=1)
    _semear(flac_minimo(tmp_path / "a.flac"), 101, 999, GENRE="Pop")
    _semear(flac_minimo(tmp_path / "b.flac"), 101, 999, GENRE="Pop")
    rc = _rodar(tmp_path, ApiFalsa([album], [track]), max_workers=1)
    assert rc == 0
    out = capsys.readouterr().out
    assert "(Apple)" in out and "0 Tidal, 2 Apple" not in out
    assert ler_tags(str(tmp_path / "a.flac"))["GENRE"] == ["Jazz"]
    assert ler_tags(str(tmp_path / "b.flac"))["GENRE"] == ["Jazz"]


def test_tracknumber_unicode_invalido_nao_aborta_lote(tmp_path, capsys):
    # "²" passa em isdigit() mas int() recusa: não aborta a pré-varredura.
    ruim = flac_minimo(tmp_path / "ruim.flac")
    gravar_tags(
        ruim,
        {"TITLE": "Ruim", "TRACKNUMBER": "²", "TIDALTRACKID": "²", "GENRE": "Rock, Pop"},
        opcoes=SEM_QUEBRA,
    )
    bom = flac_minimo(tmp_path / "bom.flac")
    gravar_tags(bom, {"TITLE": "Bom", "GENRE": "Jazz, Fusion"}, opcoes=SEM_QUEBRA)
    rc = _rodar(tmp_path, None, TidalDLSettings(multi_value_tags=True), offline=True, tags_only=False)
    assert rc == 0
    assert ler_tags(bom)["GENRE"] == ["Jazz", "Fusion"]


def test_offline_pipe_fechado_para_cedo(tmp_path, monkeypatch):
    # Sem API a emissão é item a item: pipe fechado no primeiro bloco
    # interrompe antes de regravar o restante da pasta.
    arquivos = []
    for nome in ("a.flac", "b.flac", "c.flac"):
        path = flac_minimo(tmp_path / nome)
        gravar_tags(path, {"TITLE": nome, "GENRE": "Rock, Pop"}, opcoes=SEM_QUEBRA)
        arquivos.append(path)
    real = ui.apresentacao()

    class SemLeitor:
        def __init__(self):
            self.chamadas = 0

        def __getattr__(self, nome):
            return getattr(real, nome)

        def emitir(self, texto, *args, **kwargs):
            self.chamadas += 1
            if self.chamadas > 1:  # cabeçalho sai; primeiro bloco, pipe fechado
                raise BrokenPipeError
            real.emitir(texto, *args, **kwargs)

    monkeypatch.setattr(ui, "apresentacao", SemLeitor)
    with pytest.raises(BrokenPipeError):
        _rodar(
            tmp_path,
            None,
            TidalDLSettings(multi_value_tags=True),
            offline=True,
            tags_only=False,
            max_workers=1,
        )
    convertidos = [p for p in arquivos if ler_tags(p)["GENRE"] == ["Rock", "Pop"]]
    assert len(convertidos) == 1  # só o primeiro; o resto nem foi tocado


def test_disco_unicode_decimal_casa_faixa_certa_sem_id_de_faixa(tmp_path, capsys):
    # DISCNUMBER=２ (decimal Unicode) vale 2: sem ID de faixa, casa a
    # faixa 1 do disco 2, não a do disco 1.
    album = _album(999, number_of_volumes=2, number_of_tracks=2)
    tracks = [
        _track(101, 999, track_number=1, volume_number=1, title="Disco Um"),
        _track(201, 999, track_number=1, volume_number=2, title="Disco Dois"),
    ]
    path = flac_minimo(tmp_path / "d2.flac")
    gravar_tags(
        path,
        {
            "TITLE": "Velha",
            "TRACKNUMBER": "1",
            "DISCNUMBER": "２",
            "TIDALALBUMID": "999",
        },
        vocabulario=vocabulario_tidal(),
    )
    rc = _rodar(tmp_path, ApiFalsa([album], tracks))
    assert rc == 0
    tags = ler_tags(path)
    assert tags["TITLE"] == ["Disco Dois"]
    assert tags["DISCNUMBER"] == ["2"]


def test_pipe_fechado_nao_deixa_gravacao_fora_do_diario(tmp_path, monkeypatch):
    # 2 workers offline: o primeiro bloco detecta o pipe fechado com a
    # segunda gravação em andamento; ela termina E entra no diário
    # (--undo restaura os dois), em vez de ficar alterada sem registro.
    import threading

    from tidal_dl.tags import tags_cmd as tags_cmd_mod

    for nome in ("a.flac", "b.flac"):
        gravar_tags(
            flac_minimo(tmp_path / nome),
            {"TITLE": nome, "GENRE": "Rock, Pop"},
            opcoes=SEM_QUEBRA,
        )
    real_processar = tags_cmd_mod.processar_arquivo
    b_comecou = threading.Event()
    liberar_b = threading.Event()

    def processar_lento(path, **kwargs):
        if path.endswith("b.flac"):
            b_comecou.set()
            liberar_b.wait(timeout=10)
        else:
            b_comecou.wait(timeout=10)  # garante os dois em andamento
        return real_processar(path, **kwargs)

    monkeypatch.setattr(tags_cmd_mod, "processar_arquivo", processar_lento)
    real_ap = ui.apresentacao()

    class SemLeitor:
        def __init__(self):
            self.chamadas = 0

        def __getattr__(self, nome):
            return getattr(real_ap, nome)

        def emitir(self, texto, *args, **kwargs):
            self.chamadas += 1
            if self.chamadas > 1:
                threading.Timer(0.3, liberar_b.set).start()
                raise BrokenPipeError
            real_ap.emitir(texto, *args, **kwargs)

    monkeypatch.setattr(ui, "apresentacao", SemLeitor)
    journal = tmp_path / "journal"
    with pytest.raises(BrokenPipeError):
        asyncio.run(
            cmd_tags(
                _args(DIR=str(tmp_path), offline=True, tags_only=False, max_workers=2, no_undo=False),
                directory=str(tmp_path),
                api=None,
                settings=TidalDLSettings(multi_value_tags=True),
                journal_base=str(journal),
            )
        )
    assert ler_tags(str(tmp_path / "b.flac"))["GENRE"] == ["Rock", "Pop"]
    registros = "".join(
        arquivo.read_text(encoding="utf-8", errors="ignore")
        for arquivo in journal.rglob("*")
        if arquivo.is_file()
    )
    assert "a.flac" in registros and "b.flac" in registros
