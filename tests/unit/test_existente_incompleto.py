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


def test_falta_por_formato_embutido(tmp_path):
    """Devin #181: LRC embutido não mascara TTML embutido ausente."""
    sc = Scenario(tmp_path, tracks=1, og_cover=False)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    caminho = _arquivos(res.folder)[0]
    sc.settings.lyrics_format = "ttml"
    sc.settings.sincronizar_destinos_letra()
    dl = Downloader(sc.api, sc.settings, db_path=None)
    assert dl._faltas_existente(caminho) == ["sem letra"]


def test_sidecar_bilingue_sem_tempos_preservado_no_download(tmp_path):
    """Devin #181: monolíngue sincronizada não apaga .lrc bilíngue."""
    sc = Scenario(
        tmp_path,
        tracks=1,
        og_cover=False,
        lyrics_format="lrc",
        lyrics_location="arquivo",
    )
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    caminho = _arquivos(res.folder)[0]
    sidecar = os.path.splitext(caminho)[0] + ".lrc"
    original = "[la:en+pt]\nhello\nolá\n"
    with open(sidecar, "w", encoding="utf-8") as handle:
        handle.write(original)
    dl = Downloader(sc.api, sc.settings, db_path=None)
    res2 = asyncio.run(dl.download_album(10))
    assert res2.ok
    with open(sidecar, encoding="utf-8") as handle:
        assert handle.read() == original


def test_album_com_quality_tag_no_nome_completa(tmp_path):
    """Devin #181: existente com {quality_tag} é localizado pelo ID."""
    sc = Scenario(
        tmp_path,
        tracks=1,
        lyrics=False,
        embed_art=False,
        og_cover=False,
        track_format="{track_title_base} [{quality_tag}]",
    )
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    caminho = _arquivos(res.folder)[0]
    assert "[" in os.path.basename(caminho)
    sc.settings.lyrics = True
    sc.settings.embed_art = True
    res2 = asyncio.run(sc.downloader().download_album(10))
    assert res2.skipped
    assert capas_embutidas(caminho)
    assert ler_tags(caminho, vocabulario_tidal()).get("LYRICS")


def test_completar_mesmo_caminho_em_paralelo_serializa(tmp_path):
    """Devin #181: faixa repetida não grava no mesmo arquivo ao mesmo tempo."""
    sc = Scenario(tmp_path, tracks=1, lyrics=False, embed_art=False, og_cover=False)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    caminho = _arquivos(res.folder)[0]
    sc.settings.lyrics = True
    sc.settings.embed_art = True
    dl = Downloader(sc.api, sc.settings, db_path=None)

    async def rodar():
        album, tracks = await sc.api.get_album_with_tracks(10)
        faltas = dl._faltas_existente(caminho)
        return await asyncio.gather(
            dl._completar_existente(tracks[0], album, caminho, faltas),
            dl._completar_existente(tracks[0], album, caminho, faltas),
        )

    desfechos = asyncio.run(rodar())
    assert sorted(desfechos) == [([], []), (["capa", "letra"], [])]
    assert capas_embutidas(caminho)
    assert ler_tags(caminho, vocabulario_tidal()).get("LYRICS")


def test_completar_ttml_preserva_metadados_da_principal(tmp_path):
    """Devin #181: TTML novo não reatribui o LRC bilíngue preservado."""
    from tidal_dl.letras import lyrics as lyr
    from ultra_core.tags import gravar_tags

    sc = Scenario(tmp_path, tracks=1, og_cover=False)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    caminho = _arquivos(res.folder)[0]
    gravar_tags(
        caminho,
        {"LYRICS_BILINGUAL": "1", "LYRICS_SOURCE": "Musixmatch", "LYRICS_LANG": "en+pt"},
        vocabulario=vocabulario_tidal(),
    )
    sc.settings.lyrics_format = "ambos"
    sc.settings.sincronizar_destinos_letra()
    dl = Downloader(sc.api, sc.settings, db_path=None)
    ttml = (
        '<tt xmlns="http://www.w3.org/ns/ttml"><body><div>'
        '<p begin="00:00:01.000" end="00:00:02.000">hello</p>'
        "</div></body></tt>"
    )

    class _Buscador:
        async def buscar(self, **_kwargs):
            return lyr.ResultadoLetra(
                "hello", "[00:01.00] hello", "Tidal", language="en", ttml=ttml
            )

        def fechar(self):
            pass

    dl._letras = _Buscador()

    async def rodar():
        album, tracks = await sc.api.get_album_with_tracks(10)
        return await dl._completar_existente(
            tracks[0], album, caminho, dl._faltas_existente(caminho)
        )

    completadas, restantes = asyncio.run(rodar())
    assert completadas == ["letra"] and restantes == []
    tags = ler_tags(caminho, vocabulario_tidal())
    assert tags.get("LYRICS_TTML")
    assert tags.get("LYRICS_SOURCE") == ["Musixmatch"]
    assert tags.get("LYRICS_BILINGUAL") == ["1"]
    assert tags.get("LYRICS_LANG") == ["en+pt"]
