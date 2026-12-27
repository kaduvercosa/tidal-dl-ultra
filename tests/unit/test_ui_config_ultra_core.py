"""Contrato Fase 4: árvore/caixas/config iguais ao qobuz (ultra-core 0.4.0).

Mesmo cenário fictício do snapshot do núcleo (sequencial/paralelo,
sucesso/erro/já-existe), sem cor e com largura fixa: o diff pro desenho
do qobuz é só o dado do serviço (capa Tidal, qualidade Tidal/Atmos).
"""

import argparse
import asyncio
import io
import os
import re

import pytest
from scenario import Scenario
from tidal_dl.settings import TidalDLSettings

from tidal_dl import cli, ui


@pytest.fixture()
def tela():
    """Terminal do núcleo capturado: sem cor, 80 colunas, Unicode."""
    saida = io.StringIO()
    ui.configure(
        cor=False,
        unicode=True,
        largura=80,
        quiet=False,
        verbose=False,
        saida=lambda texto, fim="\n": saida.write(texto + fim),
    )
    yield saida
    ui.configure(cor=None, unicode=None, largura=None, saida=lambda texto, fim="\n": print(texto, end=fim))


def _normalizar(texto: str) -> str:
    texto = re.sub(r"\d+(?:[.,]\d+)? (?:B|KB|MB|GB)", "<tam>", texto)
    texto = re.sub(r"\d+(?:[.,]\d+)? s\b", "<tempo>", texto)
    texto = re.sub(r"\d+(?:[.,]\d+)? (?:B|KB|MB|GB)/s", "<taxa>", texto)
    return texto


def _linhas_arvore(texto: str) -> list[str]:
    return [
        linha.rstrip()
        for linha in _normalizar(texto).splitlines()
        # Só a árvore indexada; "[*] Gerando booklet..." (lote 4)
        # é linha de etapa, não da árvore.
        if re.match(r"\[\d", linha)
    ]


def test_snapshot_sequencial_ramos_ao_vivo(tmp_path, tela):
    sc = Scenario(tmp_path, tracks=2, max_workers=1)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    arvore = _linhas_arvore(tela.getvalue())
    assert arvore[0].startswith("[01/02] Baixando: Song1")
    assert "capa Tidal" not in arvore[0]
    assert tela.getvalue().count("Capa do álbum reutilizada em todas as faixas") == 1
    assert any(linha.startswith("[01/02] ├─ Áudio transferido") for linha in arvore)
    assert any(linha.startswith("[01/02] ├─ Procurando letras: Song1") for linha in arvore)
    assert any(linha.startswith("[01/02] ├─ Letras: Song1") for linha in arvore)
    # Um único fechamento └─ por faixa, sem emoji na árvore.
    assert [linha for linha in arvore if "└─" in linha] == [
        "[01/02] └─ Concluído: Song1   FLAC 24bit/96kHz",
        "[02/02] └─ Concluído: Song2   FLAC 24bit/96kHz",
    ]
    assert not any(emoji in tela.getvalue() for emoji in ("🔎", "📝", "⚠️", "🎵"))
    # Header e resumo em caixa accent (sem cor aqui, borda Unicode).
    texto = tela.getvalue()
    assert "╭─ ÁLBUM " in texto and "RESUMO DO ÁLBUM" in texto


def test_snapshot_paralelo_bloco_atomico(tmp_path, tela):
    sc = Scenario(tmp_path, tracks=2, max_workers=2)
    res = asyncio.run(sc.downloader().download_album(10))
    assert res.ok
    texto = _normalizar(tela.getvalue())
    # Bloco atômico: largada, um único └─ e os ramos
    # Arquivo/Origem/Letras/Qualidade (Capa reutilizada do álbum é
    # avisada uma vez, sem repetir a fonte por faixa).
    assert texto.count("└─ Concluído: Song") == 2  # + o booklet (Tracklist.txt)
    assert texto.count("├─ Arquivo") == 2
    assert re.search(r"├─ Origem\s+via Tidal", texto)
    assert "├─ Letras" in texto
    assert texto.count("└─ Qualidade") == 2
    assert "capa Tidal" not in texto
    # Sem ramos ao vivo no paralelo.
    assert "Áudio transferido" not in texto
    assert "Procurando letras" not in texto


def test_snapshot_erro_e_ja_existe(tmp_path, tela):
    sc = Scenario(tmp_path, tracks=2, max_workers=1, retries=1)
    sc.forbidden = {(2, q) for q in ("HI_RES_LOSSLESS", "HI_RES", "LOSSLESS", "HIGH", "LOW")}
    res = asyncio.run(sc.downloader().download_album(10))
    assert not res.ok and res.failed == 1
    texto = tela.getvalue()
    # Falha antes da largada (playback negado): linha de erro com índice,
    # sem árvore pra fechar; o resumo conta a falha.
    assert "[02/02] Song2: sem permissão" in texto
    assert "RESUMO DO ÁLBUM" in texto and "Falhas" in texto

    tela.truncate(0)
    tela.seek(0)
    sc2 = Scenario(tmp_path / "b", tracks=1, max_workers=1, no_database=True)
    asyncio.run(sc2.downloader().download_album(10))
    tela.truncate(0)
    tela.seek(0)
    asyncio.run(sc2.downloader().download_album(10))
    texto = tela.getvalue()
    assert "[01/01] Pulando: Song1 (Já existe · " in texto
    assert "└─" not in texto.split("Pulando")[1].splitlines()[0]


def test_header_ascii_sem_unicode(tela):
    ui.configure(unicode=False)
    ui.header("ÁLBUM", [("Título", "Alb"), ("Qualidade", "Dolby Atmos")])
    texto = tela.getvalue()
    assert "ÁLBUM" in texto and "Dolby Atmos" in texto
    assert "╭" not in texto and "+" in texto


def test_config_novo_e_antigo_mesmo_comportamento(tmp_path):
    novo = tmp_path / "novo.ini"
    novo.write_text(
        "[tidal]\nquality = 2\nallow_quality_fallback = false\n"
        "lyrics = false\nsave_lrc = false\nembedded_art_size = 640\n"
        "saved_art_size = 320\ndirectory = /tmp/musica\n"
        "interactive_layout = compacto\nmax_workers = 5\n",
        encoding="utf-8",
    )
    antigo = tmp_path / "antigo.ini"
    antigo.write_text(
        "[tidal]\ndefault_quality = 2\nno_fallback = true\n"
        "fetch_lyrics = false\nno_lrc_files = true\ncover_size = 640\n"
        "default_folder = /tmp/musica\n",
        encoding="utf-8",
    )
    st_novo = TidalDLSettings.from_config(str(novo))
    st_antigo = TidalDLSettings.from_config(str(antigo))
    for st in (st_novo, st_antigo):
        assert st.quality == 2
        assert st.allow_quality_fallback is False
        assert st.lyrics is False
        assert st.save_lrc is False
        # No Windows o normpath devolve "\tmp\musica" (raiz da unidade
        # atual): mesma pasta, separador do sistema.
        assert st.directory.replace(os.sep, "/") == "/tmp/musica"
        assert st.embedded_art_size == "640"
    assert st_novo.saved_art_size == "320"
    assert st_antigo.saved_art_size == "640"  # cover_size migra pros dois
    assert st_novo.interactive_layout == "compacto"
    assert st_novo.max_workers == 5
    # Default unificado: paralelo 3 (antes o tidal nascia sequencial).
    assert TidalDLSettings().max_workers == 3
    # Chave nova manda sobre a antiga quando as duas existem.
    ambos = tmp_path / "ambos.ini"
    ambos.write_text("[tidal]\nquality = 4\ndefault_quality = 1\n", encoding="utf-8")
    assert TidalDLSettings.from_config(str(ambos)).quality == 4


def test_config_cli_get_set_completar_path(tmp_path, tela):
    cfg = tmp_path / "config.ini"
    paths = {"config_file": str(cfg)}

    def acao(**kw):
        base = dict(acao=None, chave=None, valor=None, show=False, reset=False, nova=False)
        base.update(kw)
        return cli._cmd_config_acao(argparse.Namespace(**base), paths)

    assert acao(acao="set", chave="quality", valor="2") == 0
    assert acao(acao="get", chave="quality") == 0
    assert "\n2\n" in "\n" + tela.getvalue()
    assert acao(acao="set", chave="quality", valor="9") == 2  # faixa do tidal
    assert acao(acao="set", chave="max_workers", valor="abc") == 2
    assert acao(acao="completar") == 0
    assert acao(acao="get", chave="interactive_layout") == 0
    assert "auto" in tela.getvalue()
    assert acao(acao="path") == 0
    assert str(cfg) in tela.getvalue()
    assert acao(acao="show") == 0
    assert "CONFIG" in tela.getvalue() and "QUALITY" in tela.getvalue()


def test_seletor_compacto_ordenar_tons_accent(tmp_path):
    from tidal_dl.interactive_ui import qualidade_classe, tema_atual
    from ultra_core.ui.seletor import ordenar_itens, textos_linha_compacta

    itens = [
        {"title": "B", "artist": "Zed", "year": "2020", "quality": "AAC 320k"},
        {"title": "A", "artist": "Ana", "year": "2024", "quality": "FLAC 24bit"},
    ]
    assert [i["title"] for i in ordenar_itens(itens, "data_desc")] == ["A", "B"]
    assert [i["title"] for i in ordenar_itens(itens, "titulo")] == ["A", "B"]
    # Qualidade ordena pelo degrau traduzido do rótulo Tidal (core._tui_select).
    assert qualidade_classe(itens[1]["quality"]) > qualidade_classe(itens[0]["quality"])
    principal, _sub, ano, qualidade = textos_linha_compacta(
        {**itens[1], "year": "2024", "album": "Alb"}, "track", 100
    )
    assert principal == "A" and ano == "2024" and qualidade == "FLAC 24bit"
    # Qualidade em tons do accent, sem o dourado fixo antigo.
    assert qualidade_classe("FLAC 24bit") == "class:quality_3"
    assert qualidade_classe("AAC 320k") == "class:quality_1"
    regras = dict(tema_atual().style_rules)
    assert "quality_3" in regras and "#c59b27" not in str(regras.values())


def test_historico_busca_sobe_desce(tmp_path):
    from ultra_core.ui import HistoricoBusca

    historico = HistoricoBusca()
    historico.registrar("daft punk")
    historico.registrar("pink floyd")
    assert len(historico) == 2
    assert historico.anterior("") == "pink floyd"
    assert historico.anterior("pink floyd") == "daft punk"
    assert historico.proxima("daft punk") == "pink floyd"


def test_completion_e_update_sem_rede(tela):
    from tidal_dl.atualizacao import cmd_update
    from tidal_dl.commands import build_parser
    from tidal_dl.completion import gerar_completion

    parser = build_parser()
    for shell in ("bash", "zsh", "fish"):
        script = gerar_completion(parser, shell)
        assert "config" in script and "completion" in script
        assert "--proxy" in script or "proxy" in script
    assert cmd_update(buscar=lambda: "999.0.0") == 0
    assert "999.0.0" in tela.getvalue()
    assert cmd_update(buscar=lambda: "") == 1


def test_proxy_config_flag_e_ambiente(tmp_path, monkeypatch):
    from tidal_dl.net import proxy_efetivo

    st = TidalDLSettings(proxy="http://host:3128")
    assert proxy_efetivo(st) == "http://host:3128"
    monkeypatch.setenv("TIDAL_DL_PROXY", "http://env:3128")
    assert proxy_efetivo(TidalDLSettings()) == "http://env:3128"
    # Lote 7: precedência igual à do qobuz/hooks: flag > ambiente > config.
    assert proxy_efetivo(st) == "http://env:3128"
    st.proxy_cli = "http://flag:3128"
    assert proxy_efetivo(st) == "http://flag:3128"
    cfg = tmp_path / "config.ini"
    cfg.write_text("[tidal]\nproxy = http://cfg:3128\n", encoding="utf-8")
    assert TidalDLSettings.from_config(str(cfg)).proxy == "http://cfg:3128"
    assert os.path.basename(str(cfg)) == "config.ini"
