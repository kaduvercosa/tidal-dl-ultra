"""Pasta só com o artista principal (desenho aprovado, paridade qobuz).

``{album_artist}``/``{artist}`` do ``folder_format`` mostram só o 1º
artista principal (álbum, faixa avulsa, playlist como álbuns, vídeo do
álbum e ``organize`` retroativo). Tags, créditos, relatório e nome do
arquivo continuam com todos; nome com vírgula fica intacto e
compilação continua ``Various Artists``.
"""

import os
import struct
from types import SimpleNamespace

from tidal_dl.constants import DEFAULT_FOLDER, DEFAULT_TRACK
from tidal_dl.downloader import Downloader
from tidal_dl.library_organizer import organize_directory
from tidal_dl.models import Album, Artist, Track
from tidal_dl.settings import TidalDLSettings
from ultra_core.tags import gravar_tags


def _downloader(tmp_path, **settings):
    st = TidalDLSettings(directory=str(tmp_path), **settings)
    st.validate()
    return Downloader(SimpleNamespace(http=None), st)


def _album(artists, title="Disco"):
    return Album(
        10,
        title,
        artist=artists[0],
        artists=artists,
        release_date="2026-01-01",
        number_of_tracks=10,
        audio_quality="LOSSLESS",
    )


def test_pasta_album_so_primeiro_principal(tmp_path):
    dl = _downloader(tmp_path)
    album = _album(
        [
            Artist(1, "Artista A", "MAIN"),
            Artist(2, "Artista B", "MAIN"),
            Artist(3, "Convidado", "FEATURED"),
        ]
    )
    pasta = dl.album_folder(album)
    assert os.path.basename(pasta).startswith("Artista A - Disco (2026)")
    assert "Artista B" not in pasta
    # Tags/relatório continuam com todos os principais.
    assert album.album_artist == "Artista A, Artista B"
    # Pasta de vídeo do álbum segue a mesma regra.
    assert "Artista A - Disco" in dl.album_video_folder(album)
    assert "Artista B" not in dl.album_video_folder(album)


def test_pasta_nome_com_virgula_e_compilacao_intactos(tmp_path):
    dl = _downloader(tmp_path)
    tyler = _album([Artist(1, "Tyler, The Creator", "MAIN"), Artist(2, "Outro", "MAIN")])
    assert "Tyler, The Creator - Disco" in dl.album_folder(tyler)
    compilacao = _album([Artist(1, "Various Artists", "MAIN")])
    assert "Various Artists - Disco" in dl.album_folder(compilacao)


def test_arquivo_continua_com_todos(tmp_path):
    dl = _downloader(tmp_path, track_format="{album_artist} - {track_title}")
    album = _album([Artist(1, "Artista A", "MAIN"), Artist(2, "Artista B", "MAIN")])
    track = Track(
        1,
        "Faixa",
        artist=Artist(1, "Artista A", "MAIN"),
        artists=[Artist(1, "Artista A", "MAIN"), Artist(2, "Artista B", "MAIN")],
        track_number=1,
    )
    assert dl.track_basename(track, album, multi_disc=False) == "Artista A, Artista B - Faixa"


def _flac_minimo(caminho, tags):
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    gravar_tags(str(caminho), tags)
    return caminho


def _organize(tmp_path, tags, **kwargs):
    raiz = tmp_path / "musica"
    _flac_minimo(raiz / "pasta-velha" / "faixa.flac", tags)
    resultado = organize_directory(
        str(raiz),
        folder_format=DEFAULT_FOLDER,
        track_format=DEFAULT_TRACK,
        journal_base=str(tmp_path / "config"),
        dry_run=True,
        **kwargs,
    )
    assert resultado["errors"] == 0
    return resultado["changes"][0]["destination"]


_TAGS = {
    "TITLE": "Um",
    "ALBUM": "Disco",
    "TRACKNUMBER": "1",
    "TRACKTOTAL": "10",
    "DATE": "2026-01-01",
}


def test_organize_tag_unida_so_primeiro(tmp_path):
    destino = _organize(
        tmp_path,
        {**_TAGS, "ARTIST": "Artista A, Artista B", "ALBUMARTIST": "Artista A, Artista B"},
    )
    assert os.path.join("Album", "Artista A - Disco (2026)") in destino
    assert "Artista B" not in destino


def test_organize_tag_multivalorada_so_primeiro(tmp_path):
    destino = _organize(
        tmp_path,
        {**_TAGS, "ARTIST": ["Artista A", "Artista B"], "ALBUMARTIST": ["Artista A", "Artista B"]},
    )
    assert "Artista A - Disco" in destino
    assert "Artista B" not in destino


def test_organize_nome_com_virgula_protegido(tmp_path):
    destino = _organize(
        tmp_path,
        {
            **_TAGS,
            "ARTIST": "Tyler, The Creator, Outro",
            "ALBUMARTIST": "Tyler, The Creator, Outro",
        },
    )
    assert "Tyler, The Creator - Disco" in destino
    # Nome protegido só pelo config (artists_with_comma): a tag unida
    # gravada por outro programa só divide certo com a proteção.
    destino = _organize(
        tmp_path / "b",
        {
            **_TAGS,
            "ARTIST": ["Fulano, O Tal, Outro"],
            "ALBUMARTIST": ["Fulano, O Tal, Outro"],
        },
        artists_with_comma=("Fulano, O Tal",),
    )
    assert "Fulano, O Tal - Disco" in destino


def test_existente_homonimo_de_outro_lancamento_nao_pula(tmp_path):
    # Dois singles homônimos do mesmo principal compartilham a pasta:
    # arquivo de mesmo nome sem prova de ID não é aceito como baixado.
    dl = _downloader(tmp_path)
    pasta = tmp_path / "Album" / "Ana - Encontro (2026) [FLAC]"
    pasta.mkdir(parents=True)
    (pasta / "01. Encontro.flac").write_bytes(b"audio do outro single")
    assert dl._existing(str(pasta), "01. Encontro", track_id=999) is None


def test_pasta_legada_e_retomada_sem_duplicar(tmp_path):
    from tidal_dl import sentinel

    dl = _downloader(tmp_path)
    album = _album([Artist(1, "Ana", "MAIN"), Artist(2, "Bia", "MAIN")], title="Disco")
    legada = tmp_path / "Album" / "[INCOMPLETE] Ana, Bia - Disco (2026) [FLAC 16／44.1]"
    legada.mkdir(parents=True)
    (legada / "01. Um.flac").write_bytes(b"audio")
    sentinel.write_sentinel(legada, sentinel.build_payload("tidal", "10", "Disco", "Ana, Bia", 10))
    achada = dl._pasta_album_existente(album, dl.album_folder(album))
    assert achada == str(legada)


def test_corrigir_pasta_legada_preserva_nome(tmp_path):
    from tidal_dl.tags.qualidade import QualidadeReal, agregar_qualidades

    dl = _downloader(tmp_path)
    album = _album([Artist(1, "Ana", "MAIN"), Artist(2, "Bia", "MAIN")], title="Disco")
    legada = tmp_path / "Ana, Bia" / "Disco (2026) [FLAC]"
    legada.mkdir(parents=True)
    agregado = agregar_qualidades([QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100)])
    final = dl._corrigir_pasta(album, str(legada), agregado, [])
    assert final == str(tmp_path / "Ana, Bia" / "Disco (2026) [FLAC 16／44.1]")
    assert os.path.isdir(final)


def test_existente_homonima_com_sufixo_e_achada_pelo_id(tmp_path):

    dl = _downloader(tmp_path)
    pasta = tmp_path / "Playlist" / "Lista"
    arquivo = _flac_minimo(
        pasta / "Ana - Encontro (2).flac",
        {"TITLE": "Encontro", "ARTIST": "Ana", "TIDALTRACKID": "999"},
    )
    assert dl._existing(str(pasta), "Ana - Encontro", track_id=999) == str(arquivo)
    assert dl._existing(str(pasta), "Ana - Encontro", track_id=111) is None


def test_corrigir_pasta_preserva_colchete_do_titulo(tmp_path):
    from tidal_dl.tags.qualidade import QualidadeReal, agregar_qualidades

    dl = _downloader(tmp_path, folder_format="{album_title}")
    album = _album([Artist(1, "Ana", "MAIN")], title="Disco [Deluxe]")
    pasta = tmp_path / "Disco [Deluxe]"
    pasta.mkdir(parents=True)
    agregado = agregar_qualidades([QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100)])
    final = dl._corrigir_pasta(album, str(pasta), agregado, [])
    assert final == str(pasta)


def test_mp4_bruto_retomada_pelo_indice_da_pasta(tmp_path):
    # MP4 bruto (--remux none) não carrega TIDALTRACKID: a identidade
    # vem do índice ID->arquivo da pasta. Mesmo ID retoma; outro ID
    # homônimo não entra no arquivo alheio.
    import asyncio
    import json

    dl = _downloader(tmp_path)
    pasta = tmp_path / "Playlist" / "Lista"
    pasta.mkdir(parents=True)
    arquivo = pasta / "Ana - Encontro.mp4"
    arquivo.write_bytes(b"mp4 bruto sem tag de id")
    assert dl._existing(str(pasta), "Ana - Encontro", track_id=999) is None
    asyncio.run(dl._registrar_faixa_pasta(str(pasta), 999, str(arquivo)))
    # Índice em memória com flush em lote/fim: já vale p/ retomada na
    # mesma execução; o arquivo sai no descarregar.
    assert dl._existing(str(pasta), "Ana - Encontro", track_id=999) == str(arquivo)
    asyncio.run(dl._descarregar_indice())
    assert json.loads((pasta / ".tidal-faixas.json").read_text()) == {"999": "Ana - Encontro.mp4"}
    assert dl._existing(str(pasta), "Ana - Encontro", track_id=999) == str(arquivo)
    assert dl._existing(str(pasta), "Ana - Encontro", track_id=111) is None


def test_mp4_flush_concorrente_preserva_registros_entre_lotes(tmp_path, monkeypatch):
    import asyncio
    import json

    from tidal_dl.downloads import downloader as downloader_mod

    dl = _downloader(tmp_path)
    pasta = tmp_path / "Playlist" / "Lista"
    pasta.mkdir(parents=True)
    primeira_iniciada = asyncio.Event()
    liberar_primeira = asyncio.Event()
    segunda_iniciada = asyncio.Event()
    liberar_segunda = asyncio.Event()
    original_rodar = downloader_mod.executores.rodar
    gravacoes = 0

    async def controlar_flush(nome, funcao, /, *args, **kwargs):
        nonlocal gravacoes
        if getattr(funcao, "__name__", "") == "gravar":
            gravacoes += 1
            if gravacoes == 1:
                primeira_iniciada.set()
                await liberar_primeira.wait()
            elif gravacoes == 2:
                segunda_iniciada.set()
                await liberar_segunda.wait()
        return await original_rodar(nome, funcao, *args, **kwargs)

    monkeypatch.setattr(downloader_mod.executores, "rodar", controlar_flush)

    async def cenario():
        for track_id in range(1, 8):
            await dl._registrar_faixa_pasta(str(pasta), track_id, f"{track_id}.mp4")
        primeiro = asyncio.create_task(dl._registrar_faixa_pasta(str(pasta), 8, "8.mp4"))
        await primeira_iniciada.wait()
        for track_id in range(9, 16):
            await dl._registrar_faixa_pasta(str(pasta), track_id, f"{track_id}.mp4")
        segundo = asyncio.create_task(dl._registrar_faixa_pasta(str(pasta), 16, "16.mp4"))
        await asyncio.sleep(0)
        liberar_primeira.set()
        await primeiro
        await segunda_iniciada.wait()
        # Registro durante o segundo replace precisa sobreviver ao último flush.
        await dl._registrar_faixa_pasta(str(pasta), 17, "17.mp4")
        liberar_segunda.set()
        await segundo
        await dl._descarregar_indice(str(pasta))

    try:
        asyncio.run(cenario())
    finally:
        liberar_primeira.set()
        liberar_segunda.set()
    indice = json.loads((pasta / ".tidal-faixas.json").read_text(encoding="utf-8"))
    assert set(indice) == {str(track_id) for track_id in range(1, 18)}
