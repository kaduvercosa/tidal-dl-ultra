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
    from ultra_core.tags import gravar_tags

    from tidal_dl.letras import lyrics as lyr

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
            return lyr.ResultadoLetra("hello", "[00:01.00] hello", "Tidal", language="en", ttml=ttml)

        def fechar(self):
            pass

    dl._letras = _Buscador()

    async def rodar():
        album, tracks = await sc.api.get_album_with_tracks(10)
        return await dl._completar_existente(tracks[0], album, caminho, dl._faltas_existente(caminho))

    completadas, restantes = asyncio.run(rodar())
    assert completadas == ["letra"] and restantes == ["tradução fora da principal"]
    tags = ler_tags(caminho, vocabulario_tidal())
    assert tags.get("LYRICS_TTML")
    assert tags.get("LYRICS_SOURCE") == ["Musixmatch"]
    assert tags.get("LYRICS_BILINGUAL") == ["1"]
    assert tags.get("LYRICS_LANG") == ["en+pt"]


def test_tags_essenciais_faltando_completam_sem_rebaixar(tmp_path, capsys):
    """TITLE/ALBUM/ARTIST/DATE/... apagados: falta nomeada e completada.

    Sem pedir áudio de novo (``asked`` intacto), preservando tag
    personalizada e valor presente; segunda rodada não falta nada.
    """
    from mutagen.flac import FLAC

    sc = Scenario(tmp_path, tracks=1, og_cover=False, max_workers=1)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    caminho = _arquivos(res.folder)[0]
    audio = FLAC(caminho)
    for chave in ("title", "album", "artist", "albumartist", "date", "tracknumber", "genre"):
        audio.pop(chave, None)
    audio["minha_nota"] = ["fica"]
    audio.save()
    dl = Downloader(sc.api, sc.settings, db_path=None)
    assert dl._faltas_existente(caminho) == ["sem tags"]
    pedidos = list(sc.asked)
    res2 = asyncio.run(dl.download_album(10))
    assert res2.ok and sc.asked == pedidos  # completou sem rebaixar
    tags = ler_tags(caminho, vocabulario_tidal())
    assert tags["TITLE"] == ["Song1"] and tags["ALBUM"] == ["Alb"]
    assert tags["ARTIST"] and tags["DATE"] and tags["TRACKNUMBER"]
    assert FLAC(caminho)["minha_nota"] == ["fica"]
    assert dl._faltas_existente(caminho) == []
    out = " ".join(capsys.readouterr().out.split())
    assert "completado: tags" in out


def test_incomplete_retoma_completa_existente_e_renomeia(tmp_path):
    """[INCOMPLETE] reconhecido: só a pendente baixa, existente completa.

    A faixa que já estava (sem capa/letra) é completada no lugar, a
    que faltava baixa, a pasta perde o [INCOMPLETE] e nada duplica.
    """
    sc = Scenario(tmp_path, tracks=2, retries=1, lyrics=False, embed_art=False, og_cover=False, max_workers=1)
    sc.forbidden = {(2, q) for q in ("HI_RES_LOSSLESS", "HI_RES", "LOSSLESS", "HIGH", "LOW")}
    res = asyncio.run(sc.downloader().download_album(10))
    assert not res.ok and os.path.basename(res.folder).startswith("[INCOMPLETE] ")
    sc.forbidden.clear()
    sc.settings.lyrics = True
    sc.settings.embed_art = True
    pedidos_faixa1 = [a for a in sc.asked if a[0] == 1]
    res2 = asyncio.run(sc.downloader().download_album(10))
    assert res2.ok and not os.path.basename(res2.folder).startswith("[")
    assert [a for a in sc.asked if a[0] == 1] == pedidos_faixa1  # sem rebaixar
    arquivos = _arquivos(res2.folder)
    assert len(arquivos) == 2
    for caminho in arquivos:
        assert capas_embutidas(caminho)
        assert ler_tags(caminho, vocabulario_tidal()).get("LYRICS")
    assert not os.path.exists(res.folder)
    pastas = [nome for _raiz, nomes, _f in os.walk(sc.dir) for nome in nomes]
    assert not any("[INCOMPLETE]" in nome or "[IN PROGRESS]" in nome for nome in pastas)


def test_upgrade_qualidade_substitui_sem_duplicar(tmp_path):
    """Existente 16-bit com pedido/catálogo Hi-Res: upgrade no lugar."""
    sc = Scenario(tmp_path, tracks=1, og_cover=False, max_workers=1)
    sc.settings.quality = 2
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok and "[FLAC 16" in os.path.basename(res.folder)
    sc.settings.quality = 4
    sc.asked.clear()
    res2 = asyncio.run(sc.downloader().download_album(10))
    assert res2.ok and sc.asked == [(1, "HI_RES_LOSSLESS")]
    assert "[FLAC 24" in os.path.basename(res2.folder)
    assert len(_arquivos(res2.folder)) == 1
    assert not os.path.exists(res.folder)  # pasta antiga renomeada, sem duplicar
    # Já no tier pedido: não rebaixa de novo.
    sc.asked.clear()
    res3 = asyncio.run(sc.downloader().download_album(10))
    assert res3.skipped and sc.asked == []


def test_sem_upgrade_quando_catalogo_nao_passa_do_existente(tmp_path):
    """Pedido 4 em catálogo só-LOSSLESS: existente 16 fica, sem loop."""
    sc = Scenario(tmp_path, tracks=1, og_cover=False, max_workers=1, quality="LOSSLESS")
    sc.settings.quality = 2
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    sc.settings.quality = 4
    sc.asked.clear()
    dl = Downloader(sc.api, sc.settings, db_path=None)
    res2 = asyncio.run(dl.download_album(10))
    assert res2.ok and sc.asked == []


def test_force_em_incomplete_sem_duplicar(tmp_path):
    """--force sobre [INCOMPLETE]: substitui no lugar, pasta final única."""
    sc = Scenario(tmp_path, tracks=2, retries=1, og_cover=False, max_workers=1)
    sc.forbidden = {(2, q) for q in ("HI_RES_LOSSLESS", "HI_RES", "LOSSLESS", "HIGH", "LOW")}
    res = asyncio.run(sc.downloader().download_album(10))
    assert not res.ok and "[INCOMPLETE]" in res.folder
    sc.forbidden.clear()
    sc.settings.force_download = True
    res2 = asyncio.run(sc.downloader().download_album(10))
    assert res2.ok and "[INCOMPLETE]" not in res2.folder
    assert len(_arquivos(res2.folder)) == 2
    assert not os.path.exists(res.folder)


def test_retry_completa_existente_sem_rebaixar_nem_duplicar(tmp_path):
    """Retry: pendente baixa, existente incompleta completa no lugar."""
    sc = Scenario(tmp_path, tracks=2, retries=1, lyrics=False, embed_art=False, og_cover=False, max_workers=1)
    sc.forbidden = {(2, q) for q in ("HI_RES_LOSSLESS", "HI_RES", "LOSSLESS", "HIGH", "LOW")}
    res = asyncio.run(sc.downloader().download_album(10))
    assert not res.ok and "[INCOMPLETE]" in res.folder
    sc.forbidden.clear()
    sc.settings.lyrics = True
    sc.settings.embed_art = True
    pedidos_faixa1 = [a for a in sc.asked if a[0] == 1]
    dl = sc.downloader()
    res2 = asyncio.run(dl.download_album(10, only_track_ids={"2"}))
    assert res2.ok and "[INCOMPLETE]" not in res2.folder
    assert [a for a in sc.asked if a[0] == 1] == pedidos_faixa1
    arquivos = _arquivos(res2.folder)
    assert len(arquivos) == 2 and not os.path.exists(res.folder)
    for caminho in arquivos:
        assert capas_embutidas(caminho)
        assert ler_tags(caminho, vocabulario_tidal()).get("LYRICS")


def test_upgrade_sem_melhora_na_conta_mantem_original(tmp_path):
    """Catálogo Hi-Res, conta só entrega LOSSLESS: FLAC 16 fica (devin #211)."""
    sc = Scenario(tmp_path, tracks=1, og_cover=False, max_workers=1)
    sc.settings.quality = 2
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    caminho = _arquivos(res.folder)[0]
    # Pedido 4 com catálogo Hi-Res, mas playback cai p/ LOSSLESS.
    sc.forbidden = {(1, "HI_RES_LOSSLESS"), (1, "HI_RES")}
    sc.settings.quality = 4
    sc.asked.clear()
    dl = Downloader(sc.api, sc.settings, db_path=None)
    res2 = asyncio.run(dl.download_album(10))
    assert res2.ok and os.path.isfile(caminho)
    assert _arquivos(res2.folder) == [caminho]  # sem M4A, sem duplicar
    assert ler_tags(caminho, vocabulario_tidal())["TITLE"] == ["Song1"]


def test_upgrade_preserva_tags_capa_e_letra_bilingue(tmp_path, monkeypatch):
    """Upgrade não é --force: personalizado/capa/tradução ficam (devin #211)."""
    from mutagen.flac import FLAC
    from ultra_core.tags import gravar_tags

    from tidal_dl.letras import lyrics as lyr

    sc = Scenario(tmp_path, tracks=1, og_cover=False, max_workers=1)
    sc.settings.quality = 2
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    caminho = _arquivos(res.folder)[0]
    audio = FLAC(caminho)
    audio["title"] = ["Meu Título Editado"]
    audio["minha_nota"] = ["fica"]
    audio.save()
    gravar_tags(
        caminho,
        {
            "LYRICS": "[00:01.00] hello\n[00:01.00] olá",
            "LYRICS_BILINGUAL": "1",
            "LYRICS_SOURCE": "Musixmatch",
            "LYRICS_LANG": "en+pt",
        },
        vocabulario=vocabulario_tidal(),
    )
    capa_original = capas_embutidas(caminho)
    assert capa_original
    # Busca nova volta monolíngue; capa nova indisponível.
    dl = Downloader(sc.api, sc.settings, db_path=None)

    class _Buscador:
        async def buscar(self, **_kwargs):
            return lyr.ResultadoLetra("hello", "[00:01.00] hello", "Tidal", language="en")

        def fechar(self):
            pass

    dl._letras = _Buscador()
    monkeypatch.setattr(dl, "_capa_com_origem", lambda *_a, **_k: _sem_capa())
    sc.settings.quality = 4
    res2 = asyncio.run(dl.download_album(10))
    assert res2.ok and "[FLAC 24" in os.path.basename(res2.folder)
    novo = _arquivos(res2.folder)[0]
    tags = ler_tags(novo, vocabulario_tidal())
    assert tags["TITLE"] == ["Meu Título Editado"]
    assert FLAC(novo)["minha_nota"] == ["fica"]
    assert "olá" in tags["LYRICS"][0] and tags["LYRICS_BILINGUAL"] == ["1"]
    assert capas_embutidas(novo) == capa_original


async def _sem_capa():
    return None, "Tidal"


def test_retry_cancelado_na_complementacao_volta_incomplete(tmp_path, monkeypatch):
    """Ctrl+C completando existente no retry: pasta volta [INCOMPLETE]."""
    sc = Scenario(tmp_path, tracks=2, retries=1, lyrics=False, embed_art=False, og_cover=False, max_workers=1)
    sc.forbidden = {(2, q) for q in ("HI_RES_LOSSLESS", "HI_RES", "LOSSLESS", "HIGH", "LOW")}
    res = asyncio.run(sc.downloader().download_album(10))
    assert not res.ok and "[INCOMPLETE]" in res.folder
    sc.forbidden.clear()
    sc.settings.lyrics = True
    sc.settings.embed_art = True
    dl = sc.downloader()

    async def cancelar(*_args, **_kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(dl, "_completar_existentes_album", cancelar)
    try:
        asyncio.run(dl.download_album(10, only_track_ids={"2"}))
        raise AssertionError("devia cancelar")
    except asyncio.CancelledError:
        pass
    pastas = [nome for _raiz, nomes, _f in os.walk(sc.dir) for nome in nomes]
    assert any("[INCOMPLETE]" in nome for nome in pastas)
    assert not any("[IN PROGRESS]" in nome for nome in pastas)


def test_upgrade_nao_grava_ttml_vazio_nem_desfaz_toggle(tmp_path, monkeypatch):
    """Devin #211: .ttml bilíngue fica; --no-genre-tag vale no upgrade."""
    from ultra_core.tags import gravar_tags

    from tidal_dl.letras import lyrics as lyr

    sc = Scenario(
        tmp_path,
        tracks=1,
        og_cover=False,
        max_workers=1,
        lyrics_format="ambos",
        lyrics_location="ambos",
    )
    sc.settings.quality = 2
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    caminho = _arquivos(res.folder)[0]
    gravar_tags(
        caminho,
        {
            "LYRICS": "[00:01.00] hello\n[00:01.00] olá",
            "LYRICS_BILINGUAL": "1",
            "LYRICS_SOURCE": "Musixmatch",
            "LYRICS_LANG": "en+pt",
            "GENRE": "Rock",
        },
        vocabulario=vocabulario_tidal(),
    )
    # Sem TTML embutido; sidecar bilíngue é o que não pode sumir.
    from mutagen.flac import FLAC

    audio = FLAC(caminho)
    audio.pop("lyrics_ttml", None)
    audio.save()
    sidecar = os.path.splitext(caminho)[0] + ".ttml"
    ttml_bilingue = "<tt><body><div><p>hello</p><p>olá</p></div></body></tt>\n"
    with open(sidecar, "w", encoding="utf-8") as handle:
        handle.write(ttml_bilingue)
    dl = Downloader(sc.api, sc.settings, db_path=None)

    class _Buscador:
        async def buscar(self, **_kwargs):
            return lyr.ResultadoLetra(
                "hello",
                "[00:01.00] hello",
                "Tidal",
                language="en",
                ttml="<tt><body><div><p>hello</p></div></body></tt>",
            )

        def fechar(self):
            pass

    dl._letras = _Buscador()
    sc.settings.quality = 4
    sc.settings.no_genre_tag = True
    res2 = asyncio.run(dl.download_album(10))
    assert res2.ok
    novo = _arquivos(res2.folder)[0]
    with open(os.path.splitext(novo)[0] + ".ttml", encoding="utf-8") as handle:
        assert handle.read() == ttml_bilingue
    assert not ler_tags(novo, vocabulario_tidal()).get("GENRE")
