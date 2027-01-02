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
