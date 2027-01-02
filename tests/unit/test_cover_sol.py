"""``cover.jpg`` solto: nunca sobrescreve o existente, nunca derruba o download.

Regressões: ``--so-videos`` regravava um ``cover.jpg`` personalizado na
pasta de vídeos; ``OSError`` ao gravar a capa solta (EPERM do a-Shell,
disco cheio) derrubava o álbum ``--so-videos`` e o álbum normal antes
de qualquer faixa/vídeo, e na playlist como álbuns derrubava cada faixa
do álbum. A regra é única (``Downloader._salvar_cover_sol``): existente
fica, falha de escrita vira aviso uma vez por destino.
"""

import asyncio
import builtins
import os

from scenario import Scenario
from test_ashell_eperm import _album_com_videos


def run(c):
    return asyncio.run(c)


CUSTOM = b"cover-personalizado-do-dono"


def _semear_cover(pasta):
    os.makedirs(pasta, exist_ok=True)
    with open(os.path.join(pasta, "cover.jpg"), "wb") as fh:
        fh.write(CUSTOM)


def _cover_de(pasta):
    with open(os.path.join(pasta, "cover.jpg"), "rb") as fh:
        return fh.read()


def _open_sem_cover(monkeypatch):
    """Gravar a capa (temporário atômico) levanta EPERM; o resto abre."""
    abrir = builtins.open

    def falso(caminho, modo="r", *args, **kwargs):
        if "cover.jpg" in str(caminho) and "w" in str(modo):
            raise PermissionError(1, "Operation not permitted (simulado)")
        return abrir(caminho, modo, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", falso)


def test_so_videos_preserva_cover_personalizado(tmp_path):
    sc = _album_com_videos(Scenario(tmp_path, tracks=2), videos=1)
    sc.settings.so_videos = True
    dl = sc.downloader()
    album, _tracks, _videos = run(sc.api.get_album_with_items(10))
    _semear_cover(dl.album_video_folder(album))

    res = run(dl.download_album(10))

    assert res.ok and len(res.tracks) == 1 and res.tracks[0].success
    assert _cover_de(res.folder) == CUSTOM


def test_so_videos_preserva_cover_variante_de_caixa(tmp_path):
    # iOS/a-Shell (e Windows): filesystem sem distinção de caixa --
    # gravar cover.jpg sobrescreveria um Cover.JPG personalizado.
    sc = _album_com_videos(Scenario(tmp_path, tracks=2), videos=1)
    sc.settings.so_videos = True
    dl = sc.downloader()
    album, _tracks, _videos = run(sc.api.get_album_with_items(10))
    pasta = dl.album_video_folder(album)
    os.makedirs(pasta, exist_ok=True)
    with open(os.path.join(pasta, "Cover.JPG"), "wb") as fh:
        fh.write(CUSTOM)

    res = run(dl.download_album(10))

    assert res.ok and res.tracks[0].success
    with open(os.path.join(res.folder, "Cover.JPG"), "rb") as fh:
        assert fh.read() == CUSTOM
    # Nada de ``exists(cover.jpg)``: em filesystem sem distinção de
    # caixa (APFS/NTFS/iOS) ele enxerga o próprio Cover.JPG. O que
    # prova que nada foi gravado por cima é a listagem exata: só a
    # variante do dono, com o nome e o conteúdo originais.
    variantes = [n for n in os.listdir(res.folder) if n.lower() == "cover.jpg"]
    assert variantes == ["Cover.JPG"]


def test_so_videos_oserror_na_capa_nao_derruba_videos(tmp_path, monkeypatch, capsys):
    sc = _album_com_videos(Scenario(tmp_path, tracks=2), videos=1)
    sc.settings.so_videos = True
    _open_sem_cover(monkeypatch)

    res = run(sc.downloader().download_album(10))

    assert res.ok and len(res.tracks) == 1 and res.tracks[0].success
    assert os.path.isfile(res.tracks[0].path)
    assert not os.path.exists(os.path.join(res.folder, "cover.jpg"))
    assert "Não consegui salvar a capa" in capsys.readouterr().out


def test_album_normal_preserva_cover_personalizado(tmp_path):
    sc = Scenario(tmp_path, tracks=2)
    dl = sc.downloader()
    album, _tracks, _videos = run(sc.api.get_album_with_items(10))
    _semear_cover(dl.album_folder(album))

    res = run(dl.download_album(10))

    assert res.ok and all(t.success for t in res.tracks)
    assert _cover_de(res.folder) == CUSTOM


def test_album_normal_oserror_na_capa_nao_derruba_album(tmp_path, monkeypatch, capsys):
    sc = Scenario(tmp_path, tracks=2)
    _open_sem_cover(monkeypatch)

    res = run(sc.downloader().download_album(10))

    assert not res.ok and res.incompletudes == ["sem cover.jpg"]
    assert len(res.tracks) == 2 and all(t.success for t in res.tracks)
    assert "[INCOMPLETE]" in res.folder
    assert not os.path.exists(os.path.join(res.folder, "cover.jpg"))
    assert capsys.readouterr().out.count("Não consegui salvar a capa") == 1


def test_album_normal_escrita_parcial_da_capa_nao_deixa_cover_truncado(tmp_path, monkeypatch):
    sc = Scenario(tmp_path, tracks=2)
    abrir = builtins.open

    class EscritorQueFalha:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def write(self, dados):
            raise OSError(28, "No space left on device (simulado)")

    def falso(caminho, modo="r", *args, **kwargs):
        if "cover.jpg" in str(caminho) and "w" in str(modo):
            abrir(caminho, modo, *args, **kwargs).close()  # cria o temporário
            return EscritorQueFalha()
        return abrir(caminho, modo, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", falso)
    res = run(sc.downloader().download_album(10))

    assert not res.ok and res.incompletudes == ["sem cover.jpg"]
    assert all(t.success for t in res.tracks)
    assert not os.path.exists(os.path.join(res.folder, "cover.jpg"))


def test_playlist_como_albuns_oserror_na_capa_nao_derruba_faixas(tmp_path, monkeypatch, capsys):
    sc = Scenario(tmp_path, tracks=2, playlist_as_albums=True)
    _open_sem_cover(monkeypatch)

    res = run(sc.downloader().download_playlist("pl-1"))

    assert not res.ok and res.incompletudes == ["sem cover.jpg"]
    assert len(res.tracks) == 2 and all(t.success for t in res.tracks)
    # Um aviso por destino, mesmo com as faixas do mesmo álbum em paralelo.
    assert capsys.readouterr().out.count("Não consegui salvar a capa") == 1


def test_faixa_avulsa_oserror_na_capa_nao_derruba_faixa(tmp_path, monkeypatch, capsys):
    sc = Scenario(tmp_path, tracks=2)
    _open_sem_cover(monkeypatch)

    res = run(sc.downloader().download_track(1))

    assert res.ok and res.tracks[0].success
    assert "Não consegui salvar a capa" in capsys.readouterr().out
