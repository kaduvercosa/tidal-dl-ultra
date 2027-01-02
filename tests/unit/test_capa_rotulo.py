"""Rótulo da capa: aviso único de reuso, sem repetir por faixa."""

import asyncio

from scenario import Scenario


def run(coro):
    return asyncio.run(coro)


def test_album_mostra_so_capa_salva(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=3, og_cover=False)
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert res.ok
    assert out.count("Capa salva") == 1 and "reutilizada" not in out
    assert "segmentos" not in out
    # Renderer #137: exatamente 1 branco antes do primeiro Baixando
    # (respiro Booklet/preparação -> largada), nenhum antes dos
    # demais nem branco duplo; no paralelo, qual faixa anuncia
    # primeiro é corrida legítima.
    import re

    from tidal_dl import ui

    esperado = 1 if ui.TEM_RENDERER else 0  # núcleo antigo: ponte sem o branco
    assert len(re.findall(r"\n\n\[0[123]/03\] Baixando:", out)) == esperado
    assert "\n\n\n" not in out
    assert "capa Tidal" not in out
    assert "capa Apple" not in out


def test_playlist_avisa_capa_reutilizada_uma_vez_por_album(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=3, og_cover=False)
    res = run(sc.downloader().download_playlist("pl-1"))
    out = capsys.readouterr().out
    assert res.ok
    assert out.count("Capa reutilizada do álbum Alb") == 1
    assert "capa Tidal" not in out
    assert "capa Apple" not in out


def test_faixa_avulsa_nao_espera_capa_nem_avisa_reuso(tmp_path, capsys):
    # Capa primeiro na avulsa também; a capa entra nas tags/COMMENT
    # e a avulsa nunca avisa "reutilizada".
    sc = Scenario(tmp_path, tracks=1, og_cover=False)
    res = run(sc.downloader().download_track(1))
    out = capsys.readouterr().out
    assert res.ok
    assert "reutilizada" not in out
    arquivos = list((tmp_path / "music").rglob("*.flac"))
    assert len(arquivos) == 1
    from mutagen.flac import FLAC

    audio = FLAC(arquivos[0])
    assert audio.pictures  # capa embutida chegou pelo pós
    comentario = " ".join(audio.get("COMMENT") or [])
    assert "Capa" in comentario and "Tidal" in comentario


def test_aguardar_capa_antes_audio_espera_ate_o_fim_e_tolera_falha(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=1, og_cover=False)
    downloader = sc.downloader()

    async def cenario():
        ordem = []

        async def capa_lenta():
            await asyncio.sleep(0.3)
            ordem.append("capa")

        tarefa = asyncio.ensure_future(capa_lenta())
        await downloader._aguardar_capa_antes_audio(tarefa, None)
        ordem.append("audio")
        return ordem

    assert run(cenario()) == ["capa", "audio"]
    assert "sem esperar" not in capsys.readouterr().out

    async def cenario_falha():
        async def capa_falha():
            raise RuntimeError("sem capa")

        tarefa = asyncio.ensure_future(capa_falha())
        await downloader._aguardar_capa_antes_audio(tarefa, None)  # não derruba

    run(cenario_falha())


def test_capa_apple_lenta_cai_na_do_tidal_sem_travar_audio(tmp_path, monkeypatch, capsys):
    import tidal_dl.downloads.downloader as dl_mod

    buscas = []

    async def apple_lenta(**kwargs):
        buscas.append(1)
        await asyncio.sleep(30)

    monkeypatch.setattr(dl_mod, "PRAZO_CAPA_APPLE_S", 0.05)
    monkeypatch.setattr(dl_mod, "get_apple_hq_cover", apple_lenta)
    sc = Scenario(tmp_path, tracks=3, og_cover=True)
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert res.ok
    assert len(buscas) == 1  # desistiu uma vez, ninguém repete a busca
    # Teto vencido avisa igual ao qobuz e libera o áudio; o fallback
    # Tidal ainda é salvo e nomeado pela origem (capa tardia).
    assert "Capa: demorou mais de 0.05s; seguindo sem esperar" in out
    assert "Capa salva   cover.jpg · Tidal" in out


def test_album_info_capa_antes_das_faixas(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=3, og_cover=False)
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert res.ok
    # Informação da capa primeiro: antes da primeira faixa baixar.
    assert out.index("Capa salva") < out.index("Baixando:")


def test_cli_nao_mostra_espera_curta_nem_aviso_permanente_no_terminal(monkeypatch):
    import sys

    from tidal_dl import ui
    from tidal_dl.auxiliares.demora import vigia_padrao

    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    ui.configure(accent="95;168;211")
    config = vigia_padrao().config
    assert config.limiar_viva == 30.0 and config.limiar_conhecida == 30.0
    assert config.limiar_permanente == float("inf")
