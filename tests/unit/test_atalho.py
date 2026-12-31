"""Modo Atalho do iOS (atalho.py): banner via `progress` e resumo em texto puro."""

from __future__ import annotations

import argparse
import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from tidal_dl import atalho, events, ui


@pytest.fixture(autouse=True)
def _restaura_ui():
    """O modo atalho liga quiet/sem cor no cli; não vaza p/ os outros testes."""
    yield
    ui.configure(quiet=False, verbose=False, color=None)
    ui.padrao.espelho = None
    events.reiniciar()


class _Gravador:
    """Faz as vezes do `progress` do a-Shell: guarda cada comando recebido."""

    def __init__(self, retorno: int = 0) -> None:
        self.comandos: list[str] = []
        self.retorno = retorno

    def __call__(self, comando: str) -> int:
        self.comandos.append(comando)
        return self.retorno


def _relatorio(
    total: int,
    falhas: int = 0,
    titulo: str = "Disco",
    artista: str = "Artista",
    tipo: str = "album",
    puladas: int = 0,
) -> dict:
    """Kwargs do `events.lancamento_concluido` do tidal (campos planos)."""
    return {
        "tipo": tipo,
        "titulo": titulo,
        "artista": artista,
        "resumo": {
            "total": total,
            "concluidas": total - falhas,
            "puladas": puladas,
            "falhas": falhas,
            "pendentes": 0,
        },
        "faixas_novas": total - falhas - puladas,
    }


def _novo(**kw):
    events.reiniciar()
    a = atalho.Atalho(**kw)
    events.assinar(a.ao_evento)
    return a


# --- ligar ------------------------------------------------------------------
def test_ligado_por_flag_ou_ambiente() -> None:
    assert atalho.ligado(SimpleNamespace(atalho=True), {})
    assert atalho.ligado(SimpleNamespace(atalho=False), {"TIDAL_DL_ATALHO": "1"})
    assert atalho.ligado(SimpleNamespace(), {"TIDAL_DL_ATALHO": "sim"})
    assert not atalho.ligado(SimpleNamespace(atalho=False), {"TIDAL_DL_ATALHO": "0"})
    assert not atalho.ligado(SimpleNamespace(), {})


def test_ambiente_nao_deixa_comando_que_nao_baixa_mudo() -> None:
    amb = {"TIDAL_DL_ATALHO": "1"}
    assert atalho.aplicavel(SimpleNamespace(command="dl"), amb)
    assert not atalho.aplicavel(SimpleNamespace(command="stats"), amb)
    assert not atalho.aplicavel(SimpleNamespace(command="dl"), {})


def test_flags_registradas_no_parser() -> None:
    parser = argparse.ArgumentParser()
    atalho.adicionar_args(parser)
    assert parser.parse_args(["--atalho"]).atalho is True
    assert parser.parse_args([]).atalho is False
    assert parser.parse_args(["--atalho", "--atalho-json"]).atalho_json is True
    assert parser.parse_args([]).atalho_json is False


def test_links_de_faixa_dao_total_de_faixas_na_preparacao() -> None:
    args = SimpleNamespace(
        command="dl",
        atalho=True,
        SOURCE=["https://tidal.com/track/1", "https://tidal.com/track/2"],
    )

    async def roda() -> None:
        sessao = atalho.preparar(args, "9.9", {"TIDAL_DL_ATALHO_LIMITE_S": "0"})
        assert sessao is not None
        assert sessao.faixas_esperadas == 2
        assert sessao.esperados == 2
        await atalho.encerrar(sessao, True)

    with ui.estado_temporario(quiet=True):
        asyncio.run(roda())


def test_preparar_desligado_nao_custa_nada() -> None:
    assert atalho.preparar(SimpleNamespace(command="dl", atalho=False), "x", {}) is None
    assert ui.padrao.espelho is None


# --- links esperados --------------------------------------------------------
def test_esperados_so_quando_todos_os_links_sao_conhecidos() -> None:
    album = "https://tidal.com/album/abc"
    faixa = "https://tidal.com/track/123"
    assert atalho.esperados_de_fontes([album, faixa]) == 2
    assert atalho.esperados_de_fontes([album, "https://x/artist/1"]) == 0
    assert atalho.esperados_de_fontes(["lista.txt"]) == 0
    assert atalho.esperados_de_fontes([]) == 0
    assert atalho.esperados_de_fontes(None) == 0


def test_faixas_esperadas_so_quando_todos_os_links_sao_de_faixa() -> None:
    faixa = "https://tidal.com/track/1"
    album = "https://tidal.com/album/abc"
    assert atalho.faixas_esperadas_de_fontes([faixa, faixa + "0"]) == 2
    assert atalho.faixas_esperadas_de_fontes([faixa, album]) == 0
    assert atalho.faixas_esperadas_de_fontes([]) == 0
    assert atalho.faixas_esperadas_de_fontes(None) == 0


# --- texto ------------------------------------------------------------------
def test_limpar_linha_tira_cor_moldura_e_tag() -> None:
    colorida = "\x1b[32m  ├─ Baixando: Faixa 1\x1b[0m"
    assert atalho.limpar_linha(colorida) == "Baixando: Faixa 1"
    assert atalho.limpar_linha("[ok] Pronto") == "Pronto"
    assert atalho.limpar_linha("─────────") == ""
    assert atalho.limpar_linha("\n\n") == ""
    assert atalho.limpar_linha("linha 1\nÚltima linha boa\n  ") == "Última linha boa"


def test_limpar_linha_corta_texto_longo() -> None:
    saida = atalho.limpar_linha("x" * 200, limite=20)
    assert len(saida) == 20
    assert saida.endswith("…")


# --- banner -----------------------------------------------------------------
def test_total_soma_lancamentos_e_feito_nunca_volta() -> None:
    a = _novo(executar=_Gravador())
    events.lancamento_iniciado("/m/[IN PROGRESS] A", "album", "A", "X", "1", 3)
    events.faixa("/m/[IN PROGRESS] A", 1, "t1", "Um", "X", "concluido")
    events.faixa("/m/[IN PROGRESS] A", 2, "t2", "Dois", "X", "pulada")
    assert a._totais() == (2, 3)
    events.lancamento_iniciado("/m/B", "album", "B", "Y", "2", 4)
    assert a._totais() == (2, 7)  # o total cresce com o segundo álbum
    events.faixa("/m/B", 1, "u1", "Um", "Y", "concluido")
    assert a._totais() == (3, 7)
    events.desassinar(a.ao_evento)


def test_faixa_repetida_nao_conta_duas_vezes() -> None:
    a = _novo(executar=_Gravador())
    events.lancamento_iniciado("/m/A", "album", "A", "X", "1", 2)
    for _ in range(3):
        events.faixa("/m/A", 1, "t1", "Um", "X", "concluido")
    assert a._totais() == (1, 2)
    events.desassinar(a.ao_evento)


def test_album_encerrado_fecha_a_barra_mesmo_sem_evento_de_todas_as_faixas() -> None:
    a = _novo(executar=_Gravador())
    events.lancamento_iniciado("/m/A", "album", "A", "X", "1", 5)
    events.faixa("/m/A", 1, "t1", "Um", "X", "concluido")
    assert a._totais() == (1, 5)
    events.lancamento_concluido("/m/A", True, **_relatorio(5))
    assert a._totais() == (5, 5)
    events.desassinar(a.ao_evento)


def test_playlist_anunciada_antes_ja_tem_o_total_certo() -> None:
    a = _novo(executar=_Gravador())
    events.lancamento_iniciado("/m/Playlist/P", "playlist", "P", "", "7", 50)
    assert a._totais() == (0, 50)
    events.faixa("/m/Playlist/P", 1, "t1", "Um", "", "concluido")
    # o evento tardio do postprocess (faixas=1) não encolhe nem repete o total
    events.lancamento_iniciado("/m/Playlist/P", "playlist", "P", "", "7", 1)
    assert a._totais() == (1, 50)
    events.desassinar(a.ao_evento)


def test_faixas_esperadas_dao_o_total_desde_o_inicio() -> None:
    a = _novo(executar=_Gravador(), faixas_esperadas=4)
    assert a._totais() == (0, 4)
    events.lancamento_iniciado("/m/A", "track", "Um", "X", "1", 1)
    events.faixa("/m/A", 1, "t1", "Um", "X", "concluido")
    assert a._totais() == (1, 4)
    assert a.titulo() == "[01/01] Um - Pronta ✓"  # escalonado: nome + etapa
    events.desassinar(a.ao_evento)


def _relogio_manual(inicio: float = 100.0):
    agora = [inicio]

    def relogio() -> float:
        return agora[0]

    return agora, relogio


def test_titulo_gira_entre_andamento_etapa_e_nome() -> None:
    # Desenho escalonado (2026-12-25): nome da música + etapa na ordem
    # real, sem rotação progresso/nome/detalhe.
    agora, relogio = _relogio_manual()
    a = _novo(executar=_Gravador(), esperados=3, relogio=relogio)
    assert a.titulo() == "Tidal · lendo o link · 0 s"
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 12)
    events.faixa_fase("/m/A", 1, "t1", "Um", "baixando")
    events.faixa_fase("/m/A", 1, "t1", "Um", "tags")
    events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido")
    assert a.titulo() == "[01/12] Um - Download"
    agora[0] += atalho.TELA_ETAPA_S
    assert a.titulo() == "[01/12] Um - Tags"
    agora[0] += atalho.TELA_ETAPA_S
    assert a.titulo() == "[01/12] Um - Pronta ✓"
    events.desassinar(a.ao_evento)


def test_titulo_sem_total_quando_o_numero_de_albuns_e_desconhecido() -> None:
    a = _novo(executar=_Gravador(), esperados=0)
    events.lancamento_iniciado("/m/A", "album", "A", "X", "1", 5)
    assert a.titulo() == "Álbum 0/5 · X"  # sem Álbum 1/1
    events.desassinar(a.ao_evento)


def test_titulo_de_playlist_e_faixa_avulsa() -> None:
    a = _novo(executar=_Gravador())
    events.lancamento_iniciado("/m/P", "playlist", "P", "", "1", 8)
    assert a.titulo() == "Playlist 0/8"
    events.lancamento_iniciado("/m/F", "track", "F", "X", "2", 1)
    assert a.titulo() == "Faixa · X"  # sem Faixa 1/1 nem índice seco
    events.desassinar(a.ao_evento)


def test_falha_na_ordem_do_item_e_depois_o_banner_segue() -> None:
    agora, relogio = _relogio_manual()
    a = _novo(executar=_Gravador(), relogio=relogio)
    events.lancamento_iniciado("/m/A", "album", "A", "X", "1", 4)
    events.faixa("/m/A", 3, "t3", "Três", "X", "falha", "erro")
    # Falha é a tela terminal do item, na ordem dele (sem aviso fora
    # de ordem); fica 1s e a próxima faixa entra no bloco dela.
    assert a.titulo() == "[03/04] Três - Falha"
    events.faixa_fase("/m/A", 4, "t4", "Quatro", "baixando")
    assert a.titulo() == "[03/04] Três - Falha"  # ainda dentro do 1s
    agora[0] += atalho.TELA_ETAPA_S
    assert a.titulo() == "[04/04] Quatro - Download"
    events.desassinar(a.ao_evento)


def test_album_incompleto_avisa_no_banner() -> None:
    a = _novo(executar=_Gravador())
    events.lancamento_iniciado("/m/A", "album", "A", "X", "1", 2)
    events.lancamento_concluido("/m/A", False, **_relatorio(2, falhas=1))
    assert a.titulo() == "⚠ Álbum incompleto"
    events.desassinar(a.ao_evento)


def test_titulo_nunca_passa_do_limite_do_banner() -> None:
    agora, relogio = _relogio_manual()
    a = _novo(executar=_Gravador(), relogio=relogio)
    events.lancamento_iniciado("/m/A", "album", "A" * 90, "B" * 90, "1", 4)
    a.espelhar("y" * 300)
    for _ in range(4):
        assert len(a.titulo()) <= atalho.TITULO_MAX
        agora[0] += atalho.ROTACAO_S
    events.desassinar(a.ao_evento)


def test_envia_so_o_que_mudou() -> None:
    agora, relogio = _relogio_manual()
    gravador = _Gravador()
    a = _novo(executar=gravador, relogio=relogio)
    a._enviar(forcar=True)
    assert gravador.comandos == [
        "progress --title 'Tidal · lendo o link · 0 s'",
        "progress --indeterminate",
    ]
    gravador.comandos.clear()
    a._enviar()
    assert gravador.comandos == []  # nada mudou
    events.lancamento_iniciado("/m/A", "album", "A", "X", "1", 2)
    a._enviar()
    assert gravador.comandos == [
        "progress --title 'Álbum 0/2 · X'",
        "progress 0/2",
    ]
    gravador.comandos.clear()
    events.faixa("/m/A", 1, "t1", "Um", "X", "concluido")
    a._enviar()
    assert gravador.comandos[-1] == "progress 1/2"
    events.desassinar(a.ao_evento)


def test_antes_do_primeiro_lancamento_o_titulo_conta_os_segundos() -> None:
    agora, relogio = _relogio_manual()
    a = _novo(executar=_Gravador(), relogio=relogio)
    assert a.titulo() == "Tidal · lendo o link · 0 s"
    agora[0] += 1.9
    assert a.titulo() == "Tidal · lendo o link · 0 s"  # só muda de 2 em 2
    agora[0] += 0.2
    assert a.titulo() == "Tidal · lendo o link · 2 s"
    agora[0] += 11
    assert a.titulo() == "Tidal · lendo o link · 12 s"
    events.desassinar(a.ao_evento)


def test_segundos_da_partida_continuam_de_onde_o_processo_comecou() -> None:
    agora, relogio = _relogio_manual(200.0)
    events.reiniciar()
    a = atalho.Atalho(executar=_Gravador(), relogio=relogio, inicio_processo=187.0)
    assert a.titulo() == "Tidal · lendo o link · 12 s"  # 13 s desde o início
    events.desassinar(a.ao_evento)


def test_o_titulo_muda_sozinho_enquanto_espera_o_primeiro_lancamento() -> None:
    agora, relogio = _relogio_manual()
    gravador = _Gravador()
    a = _novo(executar=gravador, relogio=relogio)
    a._enviar(forcar=True)
    gravador.comandos.clear()
    agora[0] += 2
    a._enviar()
    assert gravador.comandos == ["progress --title 'Tidal · lendo o link · 2 s'"]
    events.desassinar(a.ao_evento)


def test_aspas_no_titulo_nao_quebram_o_comando() -> None:
    import shlex

    gravador = _Gravador()
    a = _novo(executar=gravador)
    events.lancamento_iniciado("/m/A", "album", "A", "X", "1", 2)
    a._aviso, a._aviso_ate = '⚠ It\'s "Live"; rm -rf /', 1e12
    a._enviar()
    partes = shlex.split(gravador.comandos[0])
    assert partes[:2] == ["progress", "--title"]
    assert len(partes) == 3  # o título inteiro virou UM argumento
    events.desassinar(a.ao_evento)


def test_sem_comando_progress_o_banner_se_desliga_sem_erro() -> None:
    gravador = _Gravador(retorno=127)  # "command not found"
    a = _novo(executar=gravador)
    a._enviar(forcar=True)
    assert len(gravador.comandos) == 1  # tentou uma vez e desistiu
    events.lancamento_iniciado("/m/A", "album", "A", "X", "1", 2)
    a._enviar()
    assert len(gravador.comandos) == 1
    events.desassinar(a.ao_evento)


def test_executar_que_levanta_erro_nao_derruba_o_download() -> None:
    def explode(_c: str) -> int:
        raise OSError("sem ios_system")

    a = _novo(executar=explode)
    a._enviar(forcar=True)  # não pode levantar
    events.desassinar(a.ao_evento)


def test_fora_do_ios_nao_chama_progress() -> None:
    import sys

    a = atalho.Atalho()
    if sys.platform != "ios":
        assert a._executar is None


# --- espelho do terminal ----------------------------------------------------
def test_ui_repassa_cada_mensagem_ao_espelho_mesmo_em_quiet() -> None:
    vistos: list[str] = []
    with ui.estado_temporario(quiet=True, espelho=lambda t: vistos.append(str(t))):
        ui.emit("  ├─ Baixando: Faixa 1")
        ui.emit_always("aviso")
    assert vistos == ["  ├─ Baixando: Faixa 1", "aviso"]
    assert ui.padrao.espelho is None


def test_espelho_com_defeito_se_desliga_sozinho() -> None:
    def ruim(_t: object) -> None:
        raise RuntimeError("boom")

    with ui.estado_temporario(quiet=True, espelho=ruim):
        ui.emit("a")
        assert ui.padrao.espelho is None
        ui.emit("b")  # segue funcionando


def test_iniciar_e_parar_ligam_e_desligam_o_espelho() -> None:
    a = atalho.Atalho(executar=_Gravador())
    a.iniciar()
    try:
        assert ui.padrao.espelho is not None
    finally:
        a.parar()
    assert ui.padrao.espelho is None


# --- resumo -----------------------------------------------------------------
def _sessao_mista(com_json: bool = False):
    """1 álbum ok, 1 playlist com 2 falhas e 1 pulada, 3 faixas avulsas."""
    a = _novo(executar=_Gravador(), com_json=com_json)
    events.lancamento_iniciado("/m/A", "album", "Disco A", "Art A", "1", 2)
    events.faixa("/m/A", 1, "a1", "Um", "Art A", "concluido")
    events.faixa("/m/A", 2, "a2", "Dois", "Art A", "concluido")
    events.lancamento_concluido("/m/A", True, **_relatorio(2, titulo="Disco A", artista="Art A"))
    pasta_pl = "/m/Playlist/P"
    events.lancamento_iniciado(pasta_pl, "playlist", "Minha Playlist", "", "9", 5)
    events.faixa(pasta_pl, 1, "p1", "Um", "", "concluido")
    events.faixa(pasta_pl, 2, "p2", "Dois", "", "pulada")
    events.faixa(pasta_pl, 3, "p3", "Três", "", "falha", "erro")
    events.faixa(pasta_pl, 4, "p4", "Quatro", "", "falha", "erro")
    events.faixa(pasta_pl, 5, "p5", "Cinco", "", "concluido")
    rel = _relatorio(5, falhas=2, titulo="Minha Playlist", artista="", tipo="playlist", puladas=1)
    events.lancamento_concluido(pasta_pl, False, **rel)
    for n in (1, 2, 3):
        pasta = f"/m/Single {n}"
        events.lancamento_iniciado(pasta, "track", f"S{n}", "Art", str(n), 1)
        events.faixa(pasta, 1, f"s{n}", f"S{n}", "Art", "concluido")
    return a


def test_resumo_comeca_pelo_status_e_agrupa_por_tipo() -> None:
    a = _sessao_mista()
    texto, dados = a.resumo(ok=True)
    events.desassinar(a.ao_evento)
    linhas = texto.splitlines()
    assert linhas[0] == "⚠ Parcial · 8/10 faixas"
    assert "novas · 1 pulada · 2 falhas" in linhas[1]
    assert linhas.index("[ ÁLBUM ]") < linhas.index("[ PLAYLIST ]") < linhas.index("[ FAIXAS AVULSAS ]")
    assert "✓ Art A — Disco A" in linhas
    assert any(linha.startswith("  2 faixas") for linha in linhas)
    assert "⚠ Minha Playlist" in linhas
    assert "    falhou: 03 Três" in linhas
    assert "    falhou: 04 Quatro" in linhas
    assert "✓ 3 faixas" in linhas
    assert "\x1b" not in texto  # texto puro
    assert dados["falhas"] == 2
    assert dados["ok"] is False


def test_resumo_sem_json_por_padrao_e_com_json_quando_pedido() -> None:
    a = _sessao_mista(com_json=False)
    texto, _ = a.resumo(ok=True)
    events.desassinar(a.ao_evento)
    assert "{" not in texto

    b = _sessao_mista(com_json=True)
    texto, dados = b.resumo(ok=True)
    events.desassinar(b.ao_evento)
    assert json.loads(texto.splitlines()[-1]) == dados
    assert set(dados) == {
        "ok",
        "programa",
        "albuns",
        "novas",
        "puladas",
        "prontas",
        "total",
        "falhas",
        "parcial",
        "motivo",
        "itens",
        "pastas",
        "abrir_pasta",
        "anel",
    }


def test_resumo_plural_dos_titulos_dos_blocos() -> None:
    a = _novo(executar=_Gravador())
    for n in (1, 2):
        pasta = f"/m/A{n}"
        events.lancamento_iniciado(pasta, "album", f"D{n}", "X", str(n), 1)
        events.faixa(pasta, 1, f"t{n}", "Um", "X", "concluido")
        events.lancamento_concluido(pasta, True, **_relatorio(1, titulo=f"D{n}"))
    texto, dados = a.resumo(ok=True)
    events.desassinar(a.ao_evento)
    assert "[ ÁLBUNS ]" in texto.splitlines()
    assert texto.splitlines()[0].startswith("Concluído · 2 faixas")
    assert dados["ok"] is True


def test_etiqueta_poe_o_tipo_entre_colchetes_em_maiusculas() -> None:
    assert atalho.etiqueta("Álbum") == "[ ÁLBUM ]"
    assert atalho.etiqueta("playlist") == "[ PLAYLIST ]"
    assert atalho.etiqueta("Faixas  avulsas") == "[ FAIXAS AVULSAS ]"


def test_resumo_de_uma_faixa_avulsa_usa_o_tipo_no_singular() -> None:
    a = _novo(executar=_Gravador())
    events.lancamento_iniciado("/m/S", "track", "S", "Art", "1", 1)
    events.faixa("/m/S", 1, "s1", "S", "Art", "concluido")
    texto, _ = a.resumo(ok=True)
    events.desassinar(a.ao_evento)
    linhas = texto.splitlines()
    assert "[ FAIXA ]" in linhas
    assert "[ FAIXAS AVULSAS ]" not in linhas
    assert "✓ 1 faixa" in linhas


def test_resumo_alinha_detalhes_sob_o_nome_e_separa_blocos_por_linha_vazia() -> None:
    a = _sessao_mista()
    texto, _ = a.resumo(ok=True)
    events.desassinar(a.ao_evento)
    linhas = texto.splitlines()
    for rotulo in ("[ ÁLBUM ]", "[ PLAYLIST ]", "[ FAIXAS AVULSAS ]"):
        i = linhas.index(rotulo)
        assert linhas[i - 1] == ""  # linha vazia antes de cada bloco
        assert linhas[i + 1][:2] in (atalho.MARCA_OK + " ", atalho.MARCA_ATENCAO + " ")
    assert "\n\n[ ÁLBUM ]\n" in texto


def test_resumo_ok_quando_tudo_deu_certo() -> None:
    a = _novo(executar=_Gravador())
    events.lancamento_iniciado("/m/A", "album", "A", "X", "1", 1)
    events.faixa("/m/A", 1, "t1", "Um", "X", "concluido")
    events.lancamento_concluido("/m/A", True, **_relatorio(1))
    _, dados = a.resumo(ok=True)
    events.desassinar(a.ao_evento)
    assert dados["ok"] is True


def test_resumo_sem_albuns_nao_e_sucesso() -> None:
    a = _novo(executar=_Gravador())
    texto, dados = a.resumo(ok=True)
    events.desassinar(a.ao_evento)
    assert "Nenhum álbum foi processado." in texto
    assert dados == {
        "ok": False,
        "programa": "tidal",
        "albuns": 0,
        "novas": 0,
        "puladas": 0,
        "prontas": 0,
        "total": 0,
        "falhas": 0,
        "parcial": False,
        "motivo": "",
        "itens": [],
        "pastas": [],
        "abrir_pasta": False,
        "anel": {"feito": 0, "total": 0},
    }


def test_resumo_de_album_que_nao_terminou() -> None:
    a = _novo(executar=_Gravador())
    events.lancamento_iniciado("/m/A", "album", "A", "X", "1", 5)
    events.faixa("/m/A", 1, "t1", "Um", "X", "concluido")
    texto, dados = a.resumo(ok=False, interrompida=True)
    events.desassinar(a.ao_evento)
    assert texto.splitlines()[0].startswith("Interrompido")
    assert "⚠ X — A" in texto
    assert "não terminou" in texto
    assert dados["ok"] is False


def test_finalizar_interrompida_sem_100_done_uma_vez(capsys) -> None:
    # Cancelamento (auditoria do Ctrl+C do deezer): finalizar não
    # espera telas, não fecha o anel em 100% com item pendente,
    # resumo diz interrompido e o --done sai exatamente uma vez.
    gravador = _Gravador()
    a = _novo(executar=gravador)
    events.lancamento_iniciado("/m/A", "album", "A", "X", "1", 5)
    events.faixa("/m/A", 1, "t1", "Um", "X", "concluido")
    a.finalizar(ok=False, interrompida=True)
    a.finalizar(ok=False, interrompida=True)
    events.desassinar(a.ao_evento)
    comandos = gravador.comandos
    assert comandos.count("progress --done") == 1
    fracoes = [
        c.removeprefix("progress ")
        for c in comandos
        if c.startswith("progress ") and "/" in c and "--" not in c
    ]
    assert all(int(f.split("/")[0]) < int(f.split("/")[1]) for f in fracoes), comandos
    assert "Interrompido" in capsys.readouterr().out


def test_lista_de_falhas_e_limitada() -> None:
    a = _novo(executar=_Gravador())
    events.lancamento_iniciado("/m/A", "album", "A", "X", "1", 9)
    for n in range(1, 9):
        events.faixa("/m/A", n, f"t{n}", f"F{n}", "X", "falha", "erro")
    texto, _ = a.resumo(ok=True)
    events.desassinar(a.ao_evento)
    assert texto.count("falhou:") == atalho.FALHAS_POR_ALBUM
    assert "… e mais 3" in texto


def test_nome_longo_nao_quebra_o_resumo() -> None:
    a = _novo(executar=_Gravador())
    events.lancamento_iniciado("/m/A", "album", "T" * 200, "A" * 200, "1", 1)
    events.faixa("/m/A", 1, "t1", "Um", "X", "concluido")
    events.lancamento_concluido("/m/A", True, **_relatorio(1, titulo="T" * 200))
    texto, _ = a.resumo(ok=True)
    events.desassinar(a.ao_evento)
    assert all(len(linha) <= atalho.NOME_MAX + 8 for linha in texto.splitlines())


# --- ciclo completo ---------------------------------------------------------
def test_simulacao_completa_gera_banner_e_resumo() -> None:
    gravador = _Gravador()
    a = asyncio.run(atalho.simular(pausa=0.01, executar=gravador, emitir_resumo=False))
    comandos = gravador.comandos
    assert comandos[0].startswith("progress --title 'Tidal · lendo o link")
    assert "progress 13/13" in comandos
    # nunca anda para trás
    fracoes = [
        int(c.split()[1].split("/")[0])
        for c in comandos
        if c.startswith("progress ") and "/" in c and "--" not in c
    ]
    assert fracoes == sorted(fracoes)
    texto, dados = a.resumo(ok=False)
    assert dados["ok"] is False and dados["programa"] == "tidal"
    assert (dados["albuns"], dados["novas"], dados["falhas"]) == (4, 12, 1)
    assert len(dados["itens"]) == 4
    linhas = texto.splitlines()
    assert linhas.index("[ ÁLBUM ]") < linhas.index("[ PLAYLIST ]")
    assert "[ FAIXAS AVULSAS ]" in linhas
    assert ui.padrao.espelho is None


def test_simulacao_com_json_acrescenta_a_linha_de_dados() -> None:
    a = asyncio.run(atalho.simular(pausa=0.01, executar=_Gravador(), emitir_resumo=False, com_json=True))
    texto, dados = a.resumo(ok=False)
    assert json.loads(texto.splitlines()[-1]) == dados


def test_preparar_e_encerrar_abrem_e_fecham_a_sessao() -> None:
    gravador = _Gravador()
    args = SimpleNamespace(
        command="dl",
        atalho=True,
        atalho_json=True,
        SOURCE=["https://x/album/1"],
    )

    async def roda() -> None:
        sessao = atalho.preparar(args, "9.9", {"TIDAL_DL_ATALHO_LIMITE_S": "0"})
        assert sessao is not None
        assert sessao.esperados == 1
        assert sessao.faixas_esperadas == 0  # link de álbum: faixas desconhecidas
        assert sessao.com_json is True
        sessao._executar = gravador
        assert sessao.emite_sessao is True
        assert ui.padrao.espelho is not None
        events.lancamento_iniciado("/m/A", "album", "A", "X", "1", 1)
        events.faixa("/m/A", 1, "t1", "Um", "X", "concluido")
        events.lancamento_concluido("/m/A", True, **_relatorio(1))
        await atalho.encerrar(sessao, True)
        assert ui.padrao.espelho is None

    with ui.estado_temporario(quiet=True):
        asyncio.run(roda())
    assert gravador.comandos[-1] == "progress --done"


def test_com_hooks_ativos_o_atalho_nao_reinicia_os_eventos() -> None:
    events.reiniciar()
    marcador: list[dict] = []
    events.assinar(marcador.append)
    args = SimpleNamespace(command="dl", atalho=True, SOURCE=[])

    async def roda() -> None:
        sessao = atalho.preparar(args, "9.9", {"TIDAL_DL_ATALHO_LIMITE_S": "0"}, automacao_ativa=True)
        assert sessao is not None
        assert sessao.emite_sessao is False
        events.lancamento_iniciado("/m/A", "album", "A", "X", "1", 1)  # chega aos dois
        await atalho.encerrar(sessao, True)

    with ui.estado_temporario(quiet=True):
        asyncio.run(roda())
    events.desassinar(marcador.append)
    assert any(e["evento"] == "lancamento_iniciado" for e in marcador)


def test_falha_passageira_do_progress_repete_o_envio_no_proximo_tique() -> None:
    chamadas: list[str] = []

    def executar(comando: str) -> int:
        chamadas.append(comando)
        return 1 if len(chamadas) == 3 else 0  # a 3ª falha; o resto funciona

    a = _novo(executar=executar, rotacao=0)
    a._enviar(forcar=True)  # título + barra indeterminada (chamadas 1 e 2)
    events.lancamento_iniciado("/m/A", "album", "A", "X", "1", 4)
    a._enviar()  # título novo: chamada 3 falha
    antes = len(chamadas)
    a._enviar()  # mesmo título: tem de tentar de novo
    events.desassinar(a.ao_evento)
    assert len(chamadas) > antes
    assert a._executar is not None  # não se desligou


def test_progress_que_nunca_funcionou_desliga_o_banner() -> None:
    a = _novo(executar=lambda c: 1)
    a._enviar(forcar=True)
    events.desassinar(a.ao_evento)
    assert a._executar is None


def test_com_fila_o_titulo_antes_do_1o_lancamento_alterna_fila_e_etapa() -> None:
    relogio = [0.0]
    a = _novo(executar=_Gravador(), relogio=lambda: relogio[0], rotacao=3.0)
    a.definir_link(1, 1, 0)
    assert a.titulo() == "Tidal · lendo o link · 0 s"  # sem Fila 1/1
    a.definir_link(2, 5, 3)
    assert a.titulo() == "Fila 2/5 · 3 esperando"
    relogio[0] = 3.5
    assert a.titulo().startswith("Fila 2/5 · lendo o link")
    relogio[0] = 6.5
    assert a.titulo() == "Fila 2/5 · 3 esperando"
    events.desassinar(a.ao_evento)


def test_resumo_com_travamento_vira_interrompido_e_avisa() -> None:
    a = _novo(executar=_Gravador())
    events.lancamento_iniciado("/m/A", "album", "Disco", "Art", "1", 4)
    events.faixa("/m/A", 1, "a1", "Um", "Art", "concluido")
    a.travamento = "Travou: sem sinal de vida há 3 min 05 s; cancelado"
    texto, dados = a.resumo(ok=False)
    events.desassinar(a.ao_evento)
    linhas = texto.splitlines()
    assert linhas[0].startswith("Interrompido")
    assert "⚠ Travou: sem sinal de vida há 3 min 05 s; cancelado" in linhas
    assert dados["ok"] is False


def test_ligar_vigia_cancela_a_tarefa_e_pede_aborto_ao_travar() -> None:
    import asyncio
    import sys
    import threading
    import types

    falso = types.ModuleType("tidal_dl.progress")
    falso.abort_event = threading.Event()  # type: ignore[attr-defined]
    anterior = sys.modules.get("tidal_dl.progress")
    sys.modules["tidal_dl.progress"] = falso

    async def cena() -> tuple[str, str]:
        a = _novo(executar=_Gravador())
        atalho._ligar_vigia(a, {"TIDAL_DL_ATALHO_LIMITE_S": "60"})
        assert a.vigia is not None
        a.vigia.parar()  # sem thread no teste: chamamos o callback à mão
        a.vigia.ao_travar(200.0)
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            return "cancelado", a.travamento
        return "seguiu", a.travamento

    try:
        estado, aviso = asyncio.run(cena())
    finally:
        if anterior is None:
            sys.modules.pop("tidal_dl.progress", None)
        else:
            sys.modules["tidal_dl.progress"] = anterior
    assert estado == "cancelado"
    assert aviso == "Travou: sem sinal de vida há 3 min 20 s; cancelado"
    assert falso.abort_event.is_set()


def test_ligar_vigia_desligado_com_limite_zero() -> None:
    a = _novo(executar=_Gravador())
    atalho._ligar_vigia(a, {"TIDAL_DL_ATALHO_LIMITE_S": "0"})
    assert a.vigia is None


def test_espelhar_conta_como_sinal_de_vida() -> None:
    from tidal_dl import vigia

    a = _novo(executar=_Gravador())
    vigia._pulso[0] = 0.0
    a.espelhar("Em Progresso: faixa")
    assert vigia.segundos_parado() < 5.0


def test_enviar_publica_o_andamento_com_o_nome_do_album_mesmo_sem_progress(monkeypatch) -> None:
    publicados: list[tuple[str, str]] = []

    def publicar_falso(titulo: str, nome: str = "", fila: Any = None, agora: Any = None) -> None:
        publicados.append((titulo, nome))

    monkeypatch.setattr(atalho, "publicar_andamento", publicar_falso)
    a = _novo(executar=_Gravador())
    a._executar = None  # fora do iOS: sem banner, mas o andamento vale igual
    try:
        events.lancamento_iniciado("/m/A", "album", "Chromatica", "Lady Gaga", "1", 12)
        a._enviar(forcar=True)
    finally:
        events.desassinar(a.ao_evento)
    titulo, nome = publicados[-1]
    assert nome == "Lady Gaga — Chromatica"
    assert titulo == "Álbum 0/12 · Lady Gaga"


def test_finalizar_apaga_o_andamento(monkeypatch) -> None:
    chamadas: list[str] = []

    def encerrar_falso(fila: Any = None) -> None:
        chamadas.append("limpou")

    monkeypatch.setattr(atalho, "encerrar_andamento", encerrar_falso)
    a = _novo(executar=_Gravador())
    try:
        events.lancamento_iniciado("/m/A", "album", "D", "A", "1", 1)
        events.faixa("/m/A", 1, "a1", "F", "A", "concluido")
        a.finalizar(True)
    finally:
        events.desassinar(a.ao_evento)
    assert chamadas == ["limpou"]


# --- tidal: vídeo, parser, fila, perfil e código de saída -------------------
def test_video_tem_bloco_e_banner_proprios() -> None:
    a = _novo(executar=_Gravador())
    events.lancamento_iniciado("/v/Clip.mp4", "video", "Clip", "Art", "9", 1)
    assert a.titulo() == "Vídeo · Art"
    events.faixa("/v/Clip.mp4", 1, "9", "Clip", "Art", "concluido")
    events.lancamento_concluido(
        "/v/Clip.mp4", True, **_relatorio(1, titulo="Clip", artista="Art", tipo="video")
    )
    texto, dados = a.resumo(ok=True)
    events.desassinar(a.ao_evento)
    assert "[ VÍDEO ]" in texto.splitlines()
    assert "✓ Art — Clip" in texto
    assert dados["ok"] is True


def test_video_incompleto_avisa_no_banner() -> None:
    a = _novo(executar=_Gravador())
    events.lancamento_iniciado("/v/Clip.mp4", "video", "Clip", "Art", "9", 1)
    events.lancamento_concluido(
        "/v/Clip.mp4",
        False,
        **_relatorio(1, falhas=1, titulo="Clip", artista="Art", tipo="video"),
    )
    assert a.titulo() == "⚠ Vídeo incompleto"
    events.desassinar(a.ao_evento)


def test_flags_atalho_nos_comandos_que_baixam_e_no_fila_retry() -> None:
    from tidal_dl.commands import build_parser

    parser = build_parser()
    for argv in (
        ["dl", "--atalho", "https://tidal.com/album/1"],
        ["dl", "https://tidal.com/album/1", "--atalho", "--atalho-json"],
        ["lucky", "--atalho", "termo"],
        ["search", "--atalho", "termo"],
        ["sync-playlist", "--atalho", "https://tidal.com/playlist/x"],
        ["sync-favorites", "--atalho"],
        ["--perfil", "casa", "dl", "--atalho", "@fila"],
    ):
        assert parser.parse_args(argv).atalho is True, argv
    # `fila baixar`/`fila retry` também são Long Commands do Atalho.
    for argv in (
        ["fila", "baixar", "--atalho"],
        ["fila", "retry", "--atalho"],
        ["retry", "--atalho"],
        ["retry", "2", "--simular"],
    ):
        args = parser.parse_args(argv)
        assert getattr(args, "atalho", False) or getattr(args, "simular", False), argv


def test_snapshot_do_resumo_igual_ao_do_qobuz() -> None:
    """O roteiro do `simular` gera o mesmo resumo do exemplo do
    docs/IOS_ATALHO.md do qobuz (só o tempo muda)."""
    a = asyncio.run(atalho.simular(pausa=0.001, executar=_Gravador(), emitir_resumo=False))
    texto, _ = a.resumo(ok=False)
    import re

    linhas = [re.sub(r" · \d+ s$", "", linha) for linha in texto.splitlines()]
    assert linhas == [
        "⚠ Parcial · 12/13 faixas",
        "12 novas · 1 falha",
        "",
        "[ ÁLBUM ]",
        "✓ Artista A — Primeiro álbum",
        "  5 faixas",
        "",
        "[ PLAYLIST ]",
        "⚠ Minha playlist",
        "  5 novas · 1 falha",
        "    falhou: 04 Minha playlist 4",
        "    motivo: tempo esgotado (rede)",
        "",
        "[ FAIXAS AVULSAS ]",
        "✓ 2 faixas",
        "  Artista C — Faixa solta 1",
        "  Artista D — Faixa solta 2",
    ]


class _TidalFalsoAtalho:
    """TidalDL falso que emite os eventos do downloader (álbum ok/falho)."""

    falhar: set = set()
    baixados: list = []

    def __init__(self, settings, paths=None):
        self.settings = settings
        self.paths = paths

    async def initialize(self):
        return self

    async def download_urls(self, urls, include_eps=False):
        falhas = 0
        for url in urls:
            _TidalFalsoAtalho.baixados.append(url)
            pasta = f"/m/{url.rsplit('/', 1)[-1]}"
            tipo = "track" if "/track/" in url else "album"
            item_id = url.rsplit("/", 1)[-1]
            events.lancamento_iniciado(pasta, tipo, "Disco", "Art", item_id, 1)
            if url in _TidalFalsoAtalho.falhar:
                falhas += 1
                events.faixa(
                    pasta,
                    1,
                    "t1",
                    "Um",
                    "Art",
                    "falha",
                    "erro",
                    lancamento_tipo=tipo,
                    lancamento_id=item_id,
                )
                events.lancamento_concluido(
                    pasta,
                    False,
                    item_id=item_id,
                    **_relatorio(1, falhas=1, titulo="Disco", artista="Art", tipo=tipo),
                )
            else:
                events.faixa(
                    pasta,
                    1,
                    "t1",
                    "Um",
                    "Art",
                    "concluido",
                    lancamento_tipo=tipo,
                    lancamento_id=item_id,
                )
                events.lancamento_concluido(
                    pasta,
                    True,
                    item_id=item_id,
                    **_relatorio(1, titulo="Disco", artista="Art", tipo=tipo),
                )
        return {"ok": len(urls) - falhas, "failed": falhas}

    async def aclose(self):
        pass


def _ambiente_cli(monkeypatch, tmp_path) -> None:
    import os

    from tidal_dl.settings import TidalDLSettings
    from tidal_dl.utils import get_config_paths

    from tidal_dl import perfil

    monkeypatch.delenv(perfil.ENV, raising=False)
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "0")
    paths = get_config_paths()
    os.makedirs(paths["config_path"], exist_ok=True)
    TidalDLSettings().save(paths["config_file"])


def test_cli_dl_atalho_arroba_fila_resumo_e_codigo_zero_com_falha(monkeypatch, tmp_path, capsys) -> None:
    from tidal_dl.utils import get_config_paths

    from tidal_dl import cli, fila

    _ambiente_cli(monkeypatch, tmp_path)
    _TidalFalsoAtalho.baixados = []
    _TidalFalsoAtalho.falhar = {"https://tidal.com/browse/album/123"}
    monkeypatch.setattr(cli, "TidalDL", _TidalFalsoAtalho)
    f = fila.Fila(get_config_paths()["fila_dir"])
    f.adicionar("https://tidal.com/browse/track/456")
    codigo = asyncio.run(
        cli.async_main(["dl", "--atalho", "--atalho-json", "https://tidal.com/browse/album/123", "@fila"])
    )
    saida = capsys.readouterr().out
    # Como no qobuz: rodou e terminou (com 1 falha) -> 0; o JSON diz o resto.
    assert codigo == 0
    assert "⚠ Parcial · 1/2 faixas" in saida
    assert "Fila: 2 links · 1 não baixou" in saida  # link 0/1 não é parcial
    # Parcial já está no bloco do álbum (nome/X/Y/motivo): sem duplicar ID.
    assert "[ LINKS QUE FALHARAM ]" not in saida
    assert "rode `tidal-dl retry`: baixa só a que faltou" in saida
    dados = json.loads(saida.strip().splitlines()[-1])
    assert dados["ok"] is False and dados["programa"] == "tidal"
    assert (dados["albuns"], dados["novas"], dados["falhas"]) == (2, 1, 1)
    assert dados["fila"] == {"links": 2, "falharam": 1, "parciais": 0}
    assert len(dados["itens"]) == 2
    assert "[ TIDAL · ÁLBUM ]" in saida  # resumo único com o programa
    assert "[ TIDAL · FAIXA ]" in saida
    assert [i.link for i in f.falhos()] == ["https://tidal.com/browse/album/123"]
    assert ui.padrao.espelho is None


def test_cli_dl_sem_atalho_continua_saindo_1_com_falha(monkeypatch, tmp_path, capsys) -> None:
    from tidal_dl import cli

    _ambiente_cli(monkeypatch, tmp_path)
    _TidalFalsoAtalho.baixados = []
    _TidalFalsoAtalho.falhar = {"https://tidal.com/browse/album/123"}
    monkeypatch.setattr(cli, "TidalDL", _TidalFalsoAtalho)
    codigo = asyncio.run(cli.async_main(["dl", "https://tidal.com/browse/album/123"]))
    assert codigo == 1
    assert "Concluído com" not in capsys.readouterr().out


def test_cli_dl_atalho_com_perfil_usa_a_fila_do_perfil(monkeypatch, tmp_path, capsys) -> None:
    import os

    from tidal_dl.settings import TidalDLSettings
    from tidal_dl.utils import get_config_paths

    from tidal_dl import cli, fila, perfil

    _ambiente_cli(monkeypatch, tmp_path)
    _TidalFalsoAtalho.baixados = []
    _TidalFalsoAtalho.falhar = set()
    monkeypatch.setattr(cli, "TidalDL", _TidalFalsoAtalho)
    monkeypatch.setenv(perfil.ENV, "casa")
    paths = get_config_paths()
    os.makedirs(paths["config_path"], exist_ok=True)
    TidalDLSettings().save(paths["config_file"])
    f = fila.Fila(paths["fila_dir"])
    f.adicionar("https://tidal.com/browse/album/123")
    monkeypatch.delenv(perfil.ENV)
    codigo = asyncio.run(cli.async_main(["--perfil", "casa", "dl", "--atalho", "@fila"]))
    assert codigo == 0
    assert _TidalFalsoAtalho.baixados == ["https://tidal.com/browse/album/123"]
    assert "Fila: 1 link" in capsys.readouterr().out
    assert f.pendentes() == []
