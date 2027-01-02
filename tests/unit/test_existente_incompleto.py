"""Existente incompleto completa capa/letra no download (sem rebaixar)."""

import asyncio
import json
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
    # Bilíngue plana preservada, mas só-sincronizada não prova
    # completude: parcial com [INCOMPLETE], nunca sucesso completo.
    assert not res2.ok and res2.tracks[0].restantes == ["letra sem sincronia"]
    assert os.path.basename(res2.folder).startswith("[INCOMPLETE] ")
    with open(os.path.splitext(_arquivos(res2.folder)[0])[0] + ".lrc", encoding="utf-8") as handle:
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
    # TTML sem tempos preservado, mas não prova completude
    # (só-sincronizada): upgrade entregue, álbum parcial.
    assert not res2.ok and os.path.basename(res2.folder).startswith("[INCOMPLETE] ")
    novo = _arquivos(res2.folder)[0]
    with open(os.path.splitext(novo)[0] + ".ttml", encoding="utf-8") as handle:
        assert handle.read() == ttml_bilingue
    assert not ler_tags(novo, vocabulario_tidal()).get("GENRE")


def test_comment_so_com_nota_completa_preservando_nota(tmp_path, capsys):
    """COMMENT sem slot técnico é falta; completa sem rebaixar nem apagar nota."""
    from mutagen.flac import FLAC

    sc = Scenario(tmp_path, tracks=1, og_cover=False, max_workers=1)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    caminho = _arquivos(res.folder)[0]
    audio = FLAC(caminho)
    audio["comment"] = ["minha nota fica"]
    audio.save()
    dl = Downloader(sc.api, sc.settings, db_path=None)
    assert dl._faltas_existente(caminho) == ["sem COMMENT"]
    pedidos = list(sc.asked)
    res2 = asyncio.run(dl.download_album(10))
    assert res2.ok and sc.asked == pedidos
    comentario = FLAC(caminho)["comment"][0]
    assert "Fonte: Tidal" in comentario
    assert "24" in comentario  # qualidade real do probe, não teto inventado
    assert "minha nota fica" in comentario
    assert res2.tracks[0].completadas == ["COMMENT"]
    out = " ".join(capsys.readouterr().out.split())
    assert "completado COMMENT" in out
    assert "Completadas" in out and "Já completas" in out


def test_falha_essencial_de_tags_mantem_incomplete_e_retry_completa(tmp_path, capsys, monkeypatch):
    """Gravação de tags que não entra: falha honesta, [INCOMPLETE], retry completa."""
    from mutagen.flac import FLAC

    from tidal_dl.tags import metadata

    sc = Scenario(tmp_path, tracks=1, og_cover=False, max_workers=1)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    caminho = _arquivos(res.folder)[0]
    audio = FLAC(caminho)
    for chave in ("title", "album", "artist"):
        audio.pop(chave, None)
    audio.save()

    def nao_grava(*_args, **_kwargs):
        raise OSError("disco somente leitura")

    monkeypatch.setattr(metadata, "gravar_tags_com_ordenacao", nao_grava)
    dl = Downloader(sc.api, sc.settings, db_path=None)
    pedidos = list(sc.asked)
    res2 = asyncio.run(dl.download_album(10))
    assert not res2.ok and res2.failed == 1 and sc.asked == pedidos
    assert os.path.basename(res2.folder).startswith("[INCOMPLETE] ")
    assert res2.tracks[0].error == "existente incompleto: sem tags"
    assert not [n for n in os.listdir(res2.folder) if n.endswith(".missing.txt")]
    out = " ".join(capsys.readouterr().out.split())
    assert "Falhas" in out
    # Retry sem o defeito: completa no lugar, marcador sai, sem rebaixar.
    monkeypatch.undo()
    res3 = asyncio.run(dl.download_album(10, only_track_ids={"1"}))
    assert res3.ok and not os.path.basename(res3.folder).startswith("[")
    assert sc.asked == pedidos
    assert ler_tags(_arquivos(res3.folder)[0], vocabulario_tidal())["TITLE"] == ["Song1"]


def test_banco_album_arquivo_sumido_falha_e_proxima_baixa_so_ele(tmp_path):
    """Banco diz pronto mas arquivo sumiu: incompleto honesto, depois baixa só ele."""
    sc = Scenario(tmp_path, tracks=2, og_cover=False, max_workers=1)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    os.remove(_arquivos(res.folder)[1])
    res2 = asyncio.run(sc.downloader().download_album(10))
    assert not res2.ok and res2.failed == 1
    assert os.path.basename(res2.folder).startswith("[INCOMPLETE] ")
    assert res2.tracks[1].restantes == ["sem arquivo"]
    sc.asked.clear()
    res3 = asyncio.run(sc.downloader().download_album(10))
    assert res3.ok and sc.asked == [(2, "HI_RES_LOSSLESS")]
    assert len(_arquivos(res3.folder)) == 2
    assert not os.path.exists(res2.folder)


def test_variante_do_marcador_retoma_sem_duplicar_nem_rebaixar(tmp_path):
    """[incomplete] com caixa/espaço diferentes é a mesma retomada."""
    sc = Scenario(tmp_path, tracks=2, retries=1, og_cover=False, max_workers=1)
    sc.forbidden = {(2, q) for q in ("HI_RES_LOSSLESS", "HI_RES", "LOSSLESS", "HIGH", "LOW")}
    res = asyncio.run(sc.downloader().download_album(10))
    assert not res.ok
    pai, folha = os.path.split(res.folder)
    variante = os.path.join(pai, folha.replace("[INCOMPLETE] ", "[incomplete]  "))
    os.replace(res.folder, variante)
    sc.forbidden.clear()
    sc.asked.clear()
    res2 = asyncio.run(sc.downloader().download_album(10))
    assert res2.ok and sc.asked == [(2, "HI_RES_LOSSLESS")]
    assert len(_arquivos(res2.folder)) == 2
    assert not os.path.exists(variante)


def test_nome_mudado_adota_por_id_e_completa(tmp_path):
    """track_format mudou: existente achado pelo TIDALTRACKID, sem duplicar."""
    from mutagen.flac import FLAC

    sc = Scenario(tmp_path, tracks=1, lyrics=False, embed_art=False, og_cover=False, max_workers=1)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    caminho = _arquivos(res.folder)[0]
    renomeado = os.path.join(res.folder, "nome qualquer do dono.flac")
    os.replace(caminho, renomeado)
    sc.settings.lyrics = True
    sc.settings.embed_art = True
    pedidos = list(sc.asked)
    dl = Downloader(sc.api, sc.settings, db_path=None)
    res2 = asyncio.run(dl.download_album(10))
    assert res2.ok and sc.asked == pedidos
    assert _arquivos(res2.folder) == [renomeado]
    assert capas_embutidas(renomeado)
    assert FLAC(renomeado).get("lyrics")


def _png_cabecalho(largura, altura):
    import struct
    import zlib

    def chunk(tipo, dados):
        corpo = tipo + dados
        return struct.pack(">I", len(dados)) + corpo + struct.pack(">I", zlib.crc32(corpo) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", largura, altura, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b"")


def test_capa_preservada_nao_rebaixa():
    from tidal_dl.downloads.downloader import _capa_preservada

    grande = _png_cabecalho(3000, 3000)
    pequena = _png_cabecalho(1280, 1280)
    assert _capa_preservada([grande], pequena) == grande
    assert _capa_preservada([pequena], grande) is None
    assert _capa_preservada([grande], b"ilegivel") == grande
    assert _capa_preservada([], pequena) is None
    assert _capa_preservada([grande], None) == grande


def test_force_nao_rebaixa_capa_embutida(tmp_path, monkeypatch):
    """--force com candidata menor mantém a capa HQ já embutida."""
    from mutagen.flac import FLAC, Picture

    sc = Scenario(tmp_path, tracks=1, og_cover=False, max_workers=1)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    caminho = _arquivos(res.folder)[0]
    grande = _png_cabecalho(3000, 3000)
    audio = FLAC(caminho)
    audio.clear_pictures()
    pic = Picture()
    pic.type = 3
    pic.mime = "image/png"
    pic.data = grande
    audio.add_picture(pic)
    audio.save()
    sc.settings.force_download = True
    dl = Downloader(sc.api, sc.settings, db_path=None)
    pequena = _png_cabecalho(640, 640)

    async def capa_pequena(*_args, **_kwargs):
        return pequena, "Tidal"

    monkeypatch.setattr(dl, "_capa_com_origem", capa_pequena)
    res2 = asyncio.run(dl.download_album(10))
    assert res2.ok
    assert capas_embutidas(_arquivos(res2.folder)[0]) == [grande]


def test_letra_ausente_resumo_e_json_honestos(tmp_path, capsys):
    """Sem letra em fonte nenhuma: parcial, [INCOMPLETE] fica, JSON nomeia."""
    from tidal_dl.letras import lyrics as lyr

    sc = Scenario(tmp_path, tracks=2, lyrics=False, og_cover=False, max_workers=1, progress_json=True)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    sc.settings.lyrics = True
    dl = Downloader(sc.api, sc.settings, db_path=None)

    class _Vazio:
        async def buscar(self, **_kwargs):
            return lyr.ResultadoLetra("", None, "")

        def fechar(self):
            pass

    dl._letras = _Vazio()
    capsys.readouterr()
    res2 = asyncio.run(dl.download_album(10))
    assert not res2.ok and res2.failed == 2 and not res2.skipped
    assert os.path.basename(res2.folder).startswith("[INCOMPLETE] ")
    assert all(t.restantes == ["sem letra"] and not t.success for t in res2.tracks)
    out = capsys.readouterr().out
    assert "incompleto: sem letra" in out
    assert '"restantes": ["sem letra"]' in out
    assert '"ja_completas": 0' in out


def test_banco_faixa_completada_conta_no_resumo_do_evento(tmp_path):
    from tidal_dl.downloads.downloader import _resumo_evento

    sc = Scenario(tmp_path, tracks=1, lyrics=False, embed_art=False, og_cover=False)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    sc.settings.lyrics = True
    sc.settings.embed_art = True
    res2 = asyncio.run(sc.downloader().download_track(1))
    assert res2.ok and res2.tracks[0].completadas == ["capa", "letra"]
    resumo = _resumo_evento(res2)
    assert resumo["completadas"] == 1 and resumo["ja_completas"] == 0 and resumo["falhas"] == 0


def test_quiet_completa_sem_estado_na_tela(tmp_path, capsys):
    from tidal_dl import ui

    sc = Scenario(tmp_path, tracks=1, lyrics=False, embed_art=False, og_cover=False)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    sc.settings.lyrics = True
    sc.settings.embed_art = True
    capsys.readouterr()
    with ui.estado_temporario(quiet=True):
        res2 = asyncio.run(Downloader(sc.api, sc.settings, db_path=None).download_album(10))
    assert res2.ok
    caminho = _arquivos(res.folder)[0]
    assert capas_embutidas(caminho) and ler_tags(caminho, vocabulario_tidal()).get("LYRICS")
    assert "Estado" not in capsys.readouterr().out


def test_marcador_so_sai_apos_auditoria_completa_letras(tmp_path, capsys):
    """Regressão: [INCOMPLETE] não sai com letra faltando; sai provado."""
    from mutagen.flac import FLAC

    from tidal_dl.biblioteca import sentinel

    sc = Scenario(tmp_path, tracks=2, og_cover=False, max_workers=1)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    # Álbum volta a incompleto: letra removida + marcador restaurado.
    for caminho in _arquivos(res.folder):
        audio = FLAC(caminho)
        audio.pop("lyrics", None)
        audio.save()
    pai, folha = os.path.split(res.folder)
    incompleta = os.path.join(pai, "[INCOMPLETE] " + folha)
    os.replace(res.folder, incompleta)
    # Provedor vazio: baixar de novo NÃO tira o marcador nem diz já
    # existente completo; resumo parcial e sentinela marcam falha.
    from tidal_dl.letras import lyrics as lyr

    dl = Downloader(sc.api, sc.settings, db_path=None)

    class _Vazio:
        async def buscar(self, **_kwargs):
            return lyr.ResultadoLetra("", None, "")

        def fechar(self):
            pass

    dl._letras = _Vazio()
    pedidos = list(sc.asked)
    capsys.readouterr()
    res2 = asyncio.run(dl.download_album(10))
    assert sc.asked == pedidos  # áudio não rebaixa
    assert not res2.ok and not res2.skipped and res2.failed == 2
    assert os.path.basename(res2.folder).startswith("[INCOMPLETE] ")
    assert all(t.restantes == ["sem letra"] for t in res2.tracks)
    payload = sentinel.read_sentinel(res2.folder)
    assert payload and not any(f["success"] for f in payload["tracks"])
    out = " ".join(capsys.readouterr().out.split())
    assert "Falhas" in out and "existente incompleto: sem letra" in out
    # Com letra de volta, auditoria prova e só então o marcador sai.
    dl2 = Downloader(sc.api, sc.settings, db_path=None)
    res3 = asyncio.run(dl2.download_album(10))
    assert res3.ok and not os.path.basename(res3.folder).startswith("[")
    assert all(FLAC(c).get("lyrics") for c in _arquivos(res3.folder))


def test_marcador_fica_sem_booklet_e_sem_cover(tmp_path, monkeypatch, capsys):
    """Booklet/cover.jpg não provados: parcial + [INCOMPLETE] restaurado."""
    from tidal_dl.biblioteca import sentinel
    from tidal_dl.biblioteca.retry_missing import find_pending

    sc = Scenario(tmp_path, tracks=1, og_cover=False, max_workers=1)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    booklet = os.path.join(res.folder, "Alb - Tracklist.txt")
    assert os.path.isfile(booklet) and os.path.isfile(os.path.join(res.folder, "cover.jpg"))
    os.remove(booklet)
    os.remove(os.path.join(res.folder, "cover.jpg"))
    dl = sc.downloader()
    monkeypatch.setattr(dl, "_gerar_tracklist", lambda *a, **k: False)

    async def sem_cover(*_args, **_kwargs):
        return None

    monkeypatch.setattr(dl, "_completar_cover_sol_existente", sem_cover)
    capsys.readouterr()
    res2 = asyncio.run(dl.download_album(10))
    assert not res2.ok and not res2.skipped
    assert res2.incompletudes == ["sem cover.jpg", "sem booklet"]
    assert os.path.basename(res2.folder).startswith("[INCOMPLETE] ")
    out = " ".join(capsys.readouterr().out.split())
    assert "álbum incompleto: sem cover.jpg, sem booklet" in out
    payload = sentinel.read_sentinel(res2.folder)
    assert payload and payload["incompletudes"] == ["sem cover.jpg", "sem booklet"]
    pendentes = find_pending(sc.dir)
    assert pendentes and pendentes[0].incompletudes == ["sem cover.jpg", "sem booklet"]
    # Sem o defeito, completa booklet/cover e o marcador sai.
    monkeypatch.undo()
    res3 = asyncio.run(sc.downloader().download_album(10))
    assert res3.ok and not os.path.basename(res3.folder).startswith("[")
    assert os.path.isfile(os.path.join(res3.folder, "Alb - Tracklist.txt"))
    assert os.path.isfile(os.path.join(res3.folder, "cover.jpg"))


def test_retry_acha_incomplete_com_progress_no_nome(tmp_path):
    """[INCOMPLETE] Work in Progress não some da busca do retry (devin)."""
    from tidal_dl.biblioteca import sentinel
    from tidal_dl.biblioteca.retry_missing import find_pending

    pasta = tmp_path / "[INCOMPLETE] Work in Progress"
    pasta.mkdir()
    payload = sentinel.build_payload(
        "tidal",
        10,
        "Work in Progress",
        "Art",
        1,
        [{"id": "1", "title": "Song1", "success": False, "path": None, "kind": "track", "number": "01"}],
    )
    assert sentinel.write_sentinel(str(pasta), payload)
    achados = find_pending(str(tmp_path))
    assert len(achados) == 1 and achados[0].tracks[0].id == "1"


def _buscador_fixo(resultado):

    class _Buscador:
        async def buscar(self, **_kwargs):
            return resultado

        def fechar(self):
            pass

    return _Buscador()


def test_existente_es_en_upgrade_pt_sem_force_juntas_e_separadas(tmp_path):
    """Revelación existente es+en: PT entra sem --force, layout certo."""
    from mutagen.flac import FLAC
    from ultra_core.tags import gravar_tags

    from tidal_dl.letras import lyrics as lyr

    for layout in ("juntas", "separadas"):
        sc = Scenario(
            tmp_path / layout,
            tracks=1,
            og_cover=False,
            max_workers=1,
            lyrics_translation_layout=layout,
        )
        res = asyncio.run(sc.downloader().download_album(10))
        assert res.ok
        caminho = _arquivos(res.folder)[0]
        gravar_tags(
            caminho,
            {
                "LYRICS": "[00:01.00] hola\n[00:01.00] (hello)",
                "LYRICS_BILINGUAL": "1",
                "LYRICS_SOURCE": "Musixmatch",
                "LYRICS_LANG": "es+en",
            },
            vocabulario=vocabulario_tidal(),
        )
        sc.settings.lyrics_translation_lang = "pt-BR"
        dl = Downloader(sc.api, sc.settings, db_path=None)
        dl._letras = _buscador_fixo(
            lyr.ResultadoLetra(
                "hola\nolá",
                "[00:01.00] hola\n[00:01.00] (olá)",
                "Musixmatch",
                language="es+pt",
                bilingual=True,
            )
        )
        pedidos = list(sc.asked)
        res2 = asyncio.run(dl.download_album(10))
        assert res2.ok and sc.asked == pedidos
        tags = ler_tags(_arquivos(res2.folder)[0], vocabulario_tidal())
        assert tags["LYRICS_LANG"] == ["es+pt"]
        assert "hello" not in tags["LYRICS"][0]
        comentario = FLAC(_arquivos(res2.folder)[0])["comment"][0]
        assert "ES+PT" in comentario and "ES+EN" not in comentario
        if layout == "juntas":
            assert "(olá)" in tags["LYRICS"][0]
            assert not any(str(c).upper().startswith("LYRICS-") for c in tags)
        else:
            assert "(olá)" not in tags["LYRICS"][0]
            campo = [v for c, v in tags.items() if str(c).upper() == "LYRICS-PT"]
            assert campo and "olá" in campo[0][0]


def test_force_nunca_rebaixa_pt_para_en(tmp_path):
    """--force com busca EN sobre existente es+pt: PT fica."""
    from ultra_core.tags import gravar_tags

    from tidal_dl.letras import lyrics as lyr

    sc = Scenario(tmp_path, tracks=1, og_cover=False, max_workers=1)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    caminho = _arquivos(res.folder)[0]
    gravar_tags(
        caminho,
        {
            "LYRICS": "[00:01.00] hola\n[00:01.00] (olá)",
            "LYRICS_BILINGUAL": "1",
            "LYRICS_SOURCE": "Musixmatch",
            "LYRICS_LANG": "es+pt",
        },
        vocabulario=vocabulario_tidal(),
    )
    sc.settings.lyrics_translation_lang = "pt-BR"
    sc.settings.force_download = True
    dl = Downloader(sc.api, sc.settings, db_path=None)
    dl._letras = _buscador_fixo(
        lyr.ResultadoLetra(
            "hola\nhello",
            "[00:01.00] hola\n[00:01.00] (hello)",
            "Musixmatch",
            language="es+en",
            bilingual=True,
        )
    )
    res2 = asyncio.run(dl.download_album(10))
    assert res2.ok
    tags = ler_tags(_arquivos(res2.folder)[0], vocabulario_tidal())
    assert tags["LYRICS_LANG"] == ["es+pt"]
    assert "(olá)" in tags["LYRICS"][0] and "hello" not in tags["LYRICS"][0]


def test_erro_deliver_letras_parcial_incomplete_nunca_concluido(tmp_path, capsys):
    """Erro de contrato de letras: parcial honesto, [INCOMPLETE] fica."""

    class _BuscadorQuebrado:
        async def buscar(self, **_kwargs):
            raise TypeError(
                "_EngineTidal._deliver() got an unexpected keyword argument 'lyrics_separate_translation'"
            )

        def fechar(self):
            pass

    sc = Scenario(tmp_path, tracks=2, og_cover=False, max_workers=2)
    dl = Downloader(sc.api, sc.settings, db_path=None)
    dl._letras = _BuscadorQuebrado()
    res = asyncio.run(dl.download_album(10))
    saida = capsys.readouterr().out
    assert not res.ok
    assert "[INCOMPLETE]" in os.path.basename(res.folder)
    assert all(not r.success and "sem letra" in r.restantes for r in res.tracks)
    assert "Incompleto" in saida or "incompleto" in saida
    assert "Já existentes: 2" not in saida
    sentinela = json.loads(open(os.path.join(res.folder, ".streamrip.json"), encoding="utf-8").read())
    assert not all(f.get("success") for f in sentinela.get("tracks", []))


def test_sem_branco_entre_blocos_download_estreito_largo(tmp_path, capsys, monkeypatch):
    """Renderer #137: 1 branco Booklet->1º Baixando, nenhum entre blocos."""
    for largura in ("40", "100"):
        monkeypatch.setenv("COLUMNS", largura)
        sc = Scenario(tmp_path / largura, tracks=3, og_cover=False, max_workers=2)
        res = asyncio.run(sc.downloader().download_album(10))
        assert res.ok
        linhas = capsys.readouterr().out.splitlines()
        # Painel: exatamente um branco antes e um depois.
        inicio = next(i for i, linha in enumerate(linhas) if linha.startswith("╭─ ÁLBUM"))
        fim = next(i for i, linha in enumerate(linhas) if linha.startswith("╰") and i > inicio)
        assert linhas[inicio - 1] == "" and (inicio == 1 or linhas[inicio - 2] != "")
        assert linhas[fim + 1] == "" and linhas[fim + 2].startswith("[+] Capa salva")
        # Booklet -> primeiro Baixando: exatamente 1 branco com o
        # renderer; núcleo antigo (ponte) mantém o contínuo.
        # Concluído -> próximo bloco: sem branco nenhum.
        from tidal_dl import ui

        for i, linha in enumerate(linhas):
            if "Concluído:" in linha and "Tracklist" in linha:
                if ui.TEM_RENDERER:
                    assert linhas[i + 1] == ""
                    assert "Baixando:" in linhas[i + 2]
                else:
                    assert "Baixando:" in linhas[i + 1]
            if "Concluído:" in linha and "Song" in linha:
                assert linhas[i + 1].strip()
        # Resumo: um branco antes do painel, um depois, nenhum duplo.
        resumo = next(i for i, linha in enumerate(linhas) if "RESUMO DO ÁLBUM" in linha)
        assert linhas[resumo - 1] == "" and linhas[resumo - 2].strip()
        assert not any(a == "" and b == "" for a, b in zip(linhas, linhas[1:], strict=False))


def test_variante_sentinela_outro_album_nao_e_retomada(tmp_path):
    """[incomplete] com sentinela de outro álbum/serviço fica intacta."""
    sc = Scenario(tmp_path, tracks=1, og_cover=False, max_workers=1)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    pai = os.path.dirname(res.folder)
    folha = os.path.basename(res.folder)
    alheia = os.path.join(pai, f"[incomplete]  {folha}")
    os.makedirs(alheia)
    sentinela = {
        "source": "qobuz",
        "album_id": "999",
        "title": "Outro",
        "tracks": [{"id": "x", "success": False}],
    }
    with open(os.path.join(alheia, ".streamrip.json"), "w", encoding="utf-8") as fh:
        json.dump(sentinela, fh)
    dl = Downloader(sc.api, sc.settings, db_path=None)
    work = dl._prepare_workdir(res.folder, album_id=10)
    assert os.path.isdir(alheia)
    with open(os.path.join(alheia, ".streamrip.json"), encoding="utf-8") as fh:
        assert json.load(fh) == sentinela
    assert work != alheia


def test_retry_nova_pendencia_conta_falha(tmp_path):
    """Retry resolve a original mas descobre outra: código de falha."""
    from tidal_dl.biblioteca.retry_missing import PendingAlbum, PendingTrack, retry_album_folder
    from tidal_dl.biblioteca.sentinel import SENTINEL_FILENAME

    pasta = tmp_path / "Alb"
    pasta.mkdir()

    class _App:
        async def retry_album(self, album_id, folder, ids):
            payload = {
                "source": "tidal",
                "album_id": album_id,
                "title": "Alb",
                "tracks": [
                    {"id": "1", "title": "Um", "success": True, "number": "1"},
                    {
                        "id": "2",
                        "title": "Dois",
                        "success": False,
                        "number": "2",
                        "error": "existente incompleto: sem arquivo",
                    },
                ],
            }
            with open(pasta / SENTINEL_FILENAME, "w", encoding="utf-8") as fh:
                json.dump(payload, fh)

    pending = PendingAlbum(
        folder=str(pasta),
        album_id="10",
        title="Alb",
        tracks=[PendingTrack(id="1", numero="1", titulo="Um", situacao="falha")],
    )
    counts = asyncio.run(retry_album_folder(_App(), pending))
    assert counts["baixadas"] == 1 and counts["falhas"] == 1


def test_pt_automatica_opt_in_no_alvo_e_completa(tmp_path):
    """PT automática aceita não segura [INCOMPLETE] esperando humana."""
    from ultra_core.tags import gravar_tags

    sc = Scenario(tmp_path, tracks=1, og_cover=False, max_workers=1)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    caminho = _arquivos(res.folder)[0]
    gravar_tags(
        caminho,
        {
            "LYRICS": "[00:01.00] hola\n[00:01.00] (olá)",
            "LYRICS_BILINGUAL": "1",
            "LYRICS_SOURCE": "Google Tradutor (automática)",
            "LYRICS_LANG": "es+pt",
            "COMMENT": ler_tags(caminho, vocabulario_tidal())["COMMENT"][0]
            + "\nLetra: Google Tradutor (tradução automática)",
        },
        vocabulario=vocabulario_tidal(),
    )
    sc.settings.lyrics_translation_lang = "pt-BR"
    sc.settings.lyrics_auto_translation = True
    dl = Downloader(sc.api, sc.settings, db_path=None)
    assert dl._faltas_existente(caminho) == []
