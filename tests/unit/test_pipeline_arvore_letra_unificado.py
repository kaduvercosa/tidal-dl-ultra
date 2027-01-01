"""Pipeline/árvore/letra unificados com qobuz/deezer (sem publicar).

Fixa: pares liga/desliga da sessão (capa/letra), herança rodada×item
na fila, orçamento de 15 s por fonte da cascata e o provedor corrente
na linha viva. A pré-busca da letra junto do áudio e a árvore do
núcleo já existiam; aqui entra o que faltava p/ o desenho único.
"""

from __future__ import annotations

import argparse
import asyncio
from types import SimpleNamespace

import pytest
from tidal_dl.commands import build_parser
from tidal_dl.settings import TidalDLSettings

from tidal_dl import cli
from tidal_dl import lyrics as ly

pytestmark = pytest.mark.unit


def _parse(*argv):
    return build_parser().parse_args(list(argv))


def test_flags_negativas_desligam_na_sessao():
    args = _parse(
        "dl",
        "https://tidal.com/album/10",
        "--no-embed-art",
        "--no-og-cover",
        "--no-only-synced-lyrics",
        "--no-lyrics-auto-translation",
    )
    settings = TidalDLSettings(lyrics_auto_translation=True)
    assert settings.embed_art and settings.og_cover and settings.only_synced_lyrics
    settings.apply_args(args)
    assert settings.embed_art is False
    assert settings.og_cover is False
    assert settings.only_synced_lyrics is True  # flag negativa sem efeito
    assert settings.lyrics_auto_translation is False


def test_flags_positivas_ligam_contra_config_desligado():
    args = _parse(
        "dl",
        "https://tidal.com/album/10",
        "-e",
        "--og-cover",
        "--only-synced-lyrics",
        "--lyrics-auto-translation",
    )
    settings = TidalDLSettings(
        embed_art=False,
        og_cover=False,
        only_synced_lyrics=False,
        lyrics_auto_translation=False,
    )
    settings.apply_args(args)
    assert settings.embed_art and settings.og_cover
    assert settings.only_synced_lyrics and settings.lyrics_auto_translation


def test_negativa_vence_quando_as_duas_vem_juntas():
    args = _parse(
        "dl",
        "https://tidal.com/album/10",
        "--embed-art",
        "--no-embed-art",
        "--lyrics-auto-translation",
        "--no-lyrics-auto-translation",
    )
    settings = TidalDLSettings(lyrics_auto_translation=True)
    settings.apply_args(args)
    assert settings.embed_art is False
    assert settings.lyrics_auto_translation is False


def test_lyrics_e_watch_tem_par_only_synced_e_traducao():
    for comando in ("lyrics", "watch"):
        args = _parse(comando, "--no-only-synced-lyrics", "--no-lyrics-auto-translation")
        assert args.no_only_synced_lyrics is True
        assert args.no_lyrics_auto_translation is True
        args = _parse(comando, "--only-synced-lyrics", "--lyrics-auto-translation")
        assert args.only_synced_lyrics is True
        assert args.lyrics_auto_translation is True


def test_settings_efetivo_lyrics_respeita_negativas():
    from tidal_dl.letras.lyrics_cmd import _settings_efetivo

    settings = TidalDLSettings(lyrics_auto_translation=True, only_synced_lyrics=True)
    args = argparse.Namespace(
        lyrics_providers=None,
        lyrics_auto_translation=False,
        no_lyrics_auto_translation=True,
        only_synced_lyrics=False,
        no_only_synced_lyrics=True,
        lyrics_format=None,
        lyrics_location=None,
        lyrics_ttml=False,
        lyrics_word_sync=False,
    )
    efetivo = _settings_efetivo(args, settings)
    assert efetivo.lyrics_auto_translation is False
    assert efetivo.only_synced_lyrics is True  # negativa sem efeito
    # O original não é mutado.
    assert settings.lyrics_auto_translation is True
    assert settings.only_synced_lyrics is True


def test_fila_item_define_par_e_herdada_sai():
    herdadas = [
        "--embed-art",
        "--og-cover",
        "--only-synced-lyrics",
        "--lyrics-auto-translation",
        "--eps",
    ]
    assert cli._sem_herdadas_conflitantes(herdadas, ["--no-embed-art"]) == herdadas[1:]
    assert cli._sem_herdadas_conflitantes(herdadas, ["--no-og-cover"]) == [
        herdadas[0],
        *herdadas[2:],
    ]
    assert cli._sem_herdadas_conflitantes(herdadas, ["--no-only-synced-lyrics"]) == [
        *herdadas[:2],
        *herdadas[3:],
    ]
    assert cli._sem_herdadas_conflitantes(herdadas, ["--no-lyrics-auto-translation"]) == [
        *herdadas[:3],
        herdadas[4],
    ]
    # --no-lyrics (outro ajuste) não derruba a herdada de tradução.
    assert cli._sem_herdadas_conflitantes(herdadas, ["--no-lyrics"]) == herdadas


def test_opcoes_rodada_serializa_negativas():
    args = _parse(
        "dl",
        "@fila",
        "--no-embed-art",
        "--no-og-cover",
        "--no-only-synced-lyrics",
        "--no-lyrics-auto-translation",
    )
    opcoes = cli._opcoes_rodada(args)
    for flag in (
        "--no-embed-art",
        "--no-og-cover",
        "--no-only-synced-lyrics",
        "--no-lyrics-auto-translation",
    ):
        assert flag in opcoes


def test_engine_buscar_passa_budget_e_provedor():
    engine = ly._criar_engine(TidalDLSettings(), session=object())
    capturado = {}

    def fetch_falso(*args, network_budget=None, on_provider=None, **kwargs):  # assinatura do núcleo novo
        capturado["network_budget"] = network_budget
        capturado["on_provider"] = on_provider
        capturado["kwargs"] = kwargs
        if on_provider is not None:
            on_provider("LrcRed")

    engine.fetch_and_inject = fetch_falso
    fontes = []
    engine.buscar({}, "A", "T", "Alb", "BR1", 200, on_provider=fontes.append)
    assert capturado["network_budget"] == ly.LYRICS_NETWORK_BUDGET == 15.0
    assert fontes == ["LrcRed"]
    engine.close()


def test_engine_buscar_nucleo_antigo_sem_argumentos_novos():
    engine = ly._criar_engine(TidalDLSettings(), session=object())
    capturado = {}

    def fetch_antigo(*args, **kwargs):  # sem network_budget/on_provider
        capturado.update(kwargs)

    engine.fetch_and_inject = fetch_antigo
    engine.buscar({}, "A", "T", "Alb", "BR1", 200, on_provider=lambda fonte: None)
    assert "network_budget" not in capturado
    assert "on_provider" not in capturado
    engine.close()


def test_buscador_repassa_on_provider_e_aceita_engine_antiga():
    class EngineNova:
        def __init__(self):
            self.fontes = []

        def buscar(self, resposta, artist, title, album, isrc, duration, on_provider=None):
            if on_provider is not None:
                on_provider("Musixmatch")
            return SimpleNamespace(
                text="[00:01.00] la",
                source="Musixmatch",
                synchronized=True,
                bilingual=False,
                language="unknown",
            )

        def close(self):
            pass

    fontes = []
    buscador = ly.BuscadorLetras(engine=EngineNova())
    resultado = asyncio.run(
        buscador.buscar(resposta_tidal={}, artist="A", title="T", on_provider=fontes.append)
    )
    assert resultado.source == "Musixmatch"
    assert fontes == ["Musixmatch"]

    class EngineAntiga:
        def buscar(self, resposta, artist, title, album, isrc, duration):
            return None

        def close(self):
            pass

    buscador = ly.BuscadorLetras(engine=EngineAntiga())
    resultado = asyncio.run(
        buscador.buscar(
            resposta_tidal={"lyrics": "plana"},
            artist="A",
            title="T",
            on_provider=fontes.append,
        )
    )
    assert resultado.plain == ""  # plana nunca entra


def test_fila_item_menos_e_remove_negativa_da_rodada():
    # devin #178: item com -e redefine o par; --no-embed-art da
    # rodada não pode sobreviver e desligar a capa do item.
    from tidal_dl.cli import _sem_herdadas_conflitantes

    herdadas = ["--no-embed-art", "--quality", "4"]
    assert _sem_herdadas_conflitantes(herdadas, ["-e"]) == ["--quality", "4"]
    assert _sem_herdadas_conflitantes(herdadas, ["--embed-art"]) == ["--quality", "4"]


def test_sem_ramo_capa_na_arvore():
    # Desenho do qobuz provado na fatia deezer: Qualidade sim, Capa não.
    import inspect

    from tidal_dl.downloads.downloader import Downloader

    fonte = inspect.getsource(Downloader._download_one)
    assert 'anotar_ramo("Qualidade"' in fonte
    assert 'anotar_ramo("Capa"' not in fonte


def test_resumo_album_com_videos_e_um_so(capsys):
    from tidal_dl.downloads.downloader import AlbumResult, Downloader, TrackResult

    dl = Downloader.__new__(Downloader)
    dl.settings = TidalDLSettings()
    faixa = TrackResult(1, "Faixa", success=True, indice="01/01")
    video = TrackResult(2, "Clipe", success=True, indice="01/01", item_kind="vídeo")
    resultado = AlbumResult(1, tracks=[faixa, video])
    dl._print_summary("ÁLBUM", "Disco", resultado, elapsed=1.0)
    saida = capsys.readouterr().out
    assert saida.count("RESUMO") == 1
    assert "DOS VÍDEOS" not in saida
    assert "[VIDEO] Clipe" in saida
