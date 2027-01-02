"""Renomeio aninhado/raiz: classe do qobuz #176 no tidal.

Antes: destino ancestral (``Álbum/FLAC`` -> ``Álbum`` misto) e
descendente (``Álbum`` -> ``Álbum/24``) sempre recusavam (pasta
provisória com aviso falso de destino existente) e origem igual à
raiz da biblioteca renomeava a raiz inteira. Agora o contrato é o
``renomear_pasta_seguro`` do núcleo, com guarda de raiz também no
caminho de núcleo antigo.
"""

import os
from types import SimpleNamespace

import pytest
from tidal_dl.downloader import Downloader
from tidal_dl.settings import TidalDLSettings

pytestmark = pytest.mark.unit


def _downloader(tmp_path):
    st = TidalDLSettings(directory=str(tmp_path))
    st.validate()
    return Downloader(SimpleNamespace(http=None), st)


def _pasta(base, *partes, arquivo="01.flac"):
    caminho = base.joinpath(*partes)
    caminho.mkdir(parents=True)
    (caminho / arquivo).write_bytes(b"fLaC")
    return caminho


def test_renomear_ancestral_album_misto(tmp_path):
    dl = _downloader(tmp_path)
    origem = _pasta(tmp_path, "Disco", "FLAC")
    destino = tmp_path / "Disco"
    assert dl._renomear_pasta(str(origem), str(destino))
    assert (destino / "01.flac").is_file()
    assert not (destino / "FLAC").exists()


def test_renomear_ancestral_com_alheio_recusa(tmp_path):
    dl = _downloader(tmp_path)
    origem = _pasta(tmp_path, "Disco", "FLAC")
    _pasta(tmp_path, "Disco", "OutraEdicao", arquivo="alheia.flac")
    assert not dl._renomear_pasta(str(origem), str(tmp_path / "Disco"))
    assert (origem / "01.flac").is_file()
    assert (tmp_path / "Disco" / "OutraEdicao" / "alheia.flac").is_file()


def test_renomear_descendente_bit_depth(tmp_path):
    dl = _downloader(tmp_path)
    origem = _pasta(tmp_path, "Disco")
    destino = origem / "24"
    assert dl._renomear_pasta(str(origem), str(destino))
    assert (destino / "01.flac").is_file()


def test_renomear_raiz_nunca(tmp_path, capsys):
    dl = _downloader(tmp_path)
    _pasta(tmp_path, "OutroAlbum", arquivo="outro.flac")
    destino = tmp_path.parent / f"{tmp_path.name} [FLAC]"
    assert not dl._renomear_pasta(str(tmp_path), str(destino))
    assert (tmp_path / "OutroAlbum" / "outro.flac").is_file()
    assert not destino.exists()
    assert "raiz da biblioteca" in capsys.readouterr().out


def test_corrigir_pasta_template_aninhado(tmp_path):
    # {album_title}/{format}: provisória Disco/FLAC, misto sem
    # formato -> destino ancestral Disco, sem aviso falso.
    from tidal_dl.models import Album, Artist

    from tidal_dl.tags.qualidade import QualidadeReal, agregar_qualidades

    dl = _downloader(tmp_path)
    dl.settings.folder_format = "{album_title}/{format}"
    album = Album(
        10,
        "Disco",
        artist=Artist(1, "Artista", "MAIN"),
        artists=[Artist(1, "Artista", "MAIN")],
        release_date="2026-01-01",
        number_of_tracks=2,
    )
    atual = dl.album_folder(album)
    os.makedirs(atual)
    with open(os.path.join(atual, "01.flac"), "wb") as fh:
        fh.write(b"fLaC")
    misto = agregar_qualidades(
        [
            QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100),
            QualidadeReal(formato="AAC", bitrate_kbps=320),
        ]
    )
    final = dl._corrigir_pasta(album, atual, misto, [])
    assert final == os.path.join(str(tmp_path), "Disco")
    assert os.path.isfile(os.path.join(final, "01.flac"))


def test_busca_acha_misto_sem_formato_com_prova(tmp_path):
    # Depois do renomeio misto p/ Disco (sem /{format}), a próxima
    # faixa avulsa precisa achar essa pasta -- com prova de ID.
    from tidal_dl.models import Album, Artist

    from tidal_dl.biblioteca import sentinel

    dl = _downloader(tmp_path)
    dl.settings.folder_format = "{album_title}/{format}"
    album = Album(
        10,
        "Disco",
        artist=Artist(1, "Artista", "MAIN"),
        artists=[Artist(1, "Artista", "MAIN")],
        release_date="2026-01-01",
        number_of_tracks=3,
    )
    misto = _pasta(tmp_path, "Disco")
    sentinel.write_sentinel(str(misto), sentinel.build_payload("tidal", "10", "Disco", "Artista", 3))
    provisoria = dl.album_folder(album)
    assert provisoria.endswith(os.path.join("Disco", "FLAC"))
    assert dl._pasta_album_existente(album, provisoria) == str(misto)
    assert dl._eh_pasta_template_atual(album, str(misto))


def test_busca_pai_misto_nao_rouba_prova_da_subpasta(tmp_path):
    # Disco é só o pai de Disco/FLAC: a tag da subpasta prova a
    # subpasta, não o pai -- a próxima FLAC fica junto da primeira.
    from fakes import make_m4a
    from mutagen.mp4 import MP4, MP4FreeForm
    from tidal_dl.models import Album, Artist

    dl = _downloader(tmp_path)
    dl.settings.folder_format = "{album_title}/{format}"
    album = Album(
        10,
        "Disco",
        artist=Artist(1, "Artista", "MAIN"),
        artists=[Artist(1, "Artista", "MAIN")],
        release_date="2026-01-01",
        number_of_tracks=3,
    )
    flac = tmp_path / "Disco" / "FLAC"
    flac.mkdir(parents=True)
    faixa = flac / "01. Um.m4a"
    faixa.write_bytes(make_m4a())
    audio = MP4(str(faixa))
    audio.add_tags()
    audio["----:com.apple.iTunes:TIDALALBUMID"] = [MP4FreeForm(b"10")]
    audio.save()
    assert dl._pasta_album_existente(album, dl.album_folder(album)) == str(flac)


def test_finish_workdir_preserva_temporaria(tmp_path, monkeypatch):
    # Falha no meio + restauração falhando: o núcleo devolve a
    # temporária com o áudio; a finalização aponta p/ ela, nunca
    # p/ a origem que não existe mais (Devin #217).
    dl = _downloader(tmp_path)
    work = _pasta(tmp_path, "[IN PROGRESS] Disco")
    temporaria = tmp_path / ".renomeando-1-1"
    chamadas = []

    def falso_efetivo(origem, destino):
        chamadas.append((origem, destino))
        os.rename(origem, temporaria)
        return str(temporaria)

    monkeypatch.setattr(dl, "_renomear_pasta_efetivo", falso_efetivo)
    final = dl._finish_workdir(str(work), str(tmp_path / "Disco"), True, str(tmp_path / "Disco"))
    assert final == str(temporaria)
    assert (temporaria / "01.flac").is_file()
    assert len(chamadas) == 1
