"""Existente incompleto completa capa/letra no download (sem rebaixar)."""

import asyncio
import os

from scenario import Scenario
from tidal_dl.metadata import vocabulario_tidal
from ultra_core.tags import ler_tags

from tidal_dl.downloads.downloader import Downloader
from tidal_dl.tags.metadata import capas_embutidas


def _arquivos(pasta):
    return sorted(os.path.join(pasta, nome) for nome in os.listdir(pasta) if nome.endswith(".flac"))


def test_album_no_banco_completa_capa_e_letra(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=2, lyrics=False, embed_art=False, og_cover=False)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    for caminho in _arquivos(res.folder):
        assert not capas_embutidas(caminho)
        assert not ler_tags(caminho, vocabulario_tidal()).get("LYRICS")
    # Segunda rodada, agora pedindo capa+letra: o atalho do banco
    # completa o que falta em vez de só nomear a falta.
    sc.settings.lyrics = True
    sc.settings.embed_art = True
    res2 = asyncio.run(sc.downloader().download_album(10))
    assert res2.skipped
    for caminho in _arquivos(res.folder):
        assert capas_embutidas(caminho)
        assert "[00:01.00] la la" in (ler_tags(caminho, vocabulario_tidal()).get("LYRICS") or [""])[0]
    out = " ".join(capsys.readouterr().out.split())
    assert "completado capa + letra" in out
    assert "complete com" not in out


def test_existente_no_disco_sem_banco_completa(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=1, lyrics=False, embed_art=False, og_cover=False)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    sc.settings.lyrics = True
    sc.settings.embed_art = True
    # Sem banco: cai no _download_one_inner de cada faixa existente.
    dl = Downloader(sc.api, sc.settings, db_path=None)
    res2 = asyncio.run(dl.download_album(10))
    assert res2.ok
    caminho = _arquivos(res.folder)[0]
    assert capas_embutidas(caminho)
    assert ler_tags(caminho, vocabulario_tidal()).get("LYRICS")
    out = " ".join(capsys.readouterr().out.split())
    assert "Estado completado: capa + letra" in out


def test_existente_completo_nao_busca_nada(tmp_path):
    sc = Scenario(tmp_path, tracks=1, og_cover=False)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    dl = sc.downloader()
    assert dl._faltas_existente(_arquivos(res.folder)[0]) == []
