"""Atalho em 32 caracteres (escalonado aprovado em 2026-12-25).

Banner de uma linha: toda tela ≤ 32 caracteres Unicode, nome da música
+ etapa inteira (`[01/10] Nome - Download`) na ordem real dos eventos,
sequencial e paralelo, nome cortando no meio. Sem prefixo que não
informa (`Fila 1/1`). O resultado do Atalho continua só texto puro;
JSON é canal interno entre programas.
"""

from __future__ import annotations

import pytest

from tidal_dl.auxiliares import atalho, events, fila
from tidal_dl.ui import progresso_bytes

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _limpo():
    events.reiniciar()
    progresso_bytes.reiniciar()
    yield
    events.reiniciar()
    progresso_bytes.reiniciar()


def _novo(agora=None, **kwargs):
    relogio = (lambda: agora[0]) if agora is not None else (lambda: 100.0)
    a = atalho.Atalho(executar=lambda comando: 0, relogio=relogio, **kwargs)
    events.assinar(a.ao_evento)
    return a


def _telas(a, agora, voltas=10):
    vistas = []
    for _ in range(voltas):
        vistas.append(a.titulo())
        agora[0] += atalho.ROTACAO_S
    return vistas


def test_nome_curto_corta_no_meio_das_duas_partes():
    nome = atalho.nome_curto("Tyler, The Creator", "Chromakopia", 32)
    assert len(nome) <= 32
    assert nome.startswith("Tyler")
    assert "Chromakopia" in nome  # título não some atrás do artista
    longo = atalho.nome_curto("A" * 60, "B" * 60, 32)
    assert len(longo) == 32
    assert longo.startswith("A") and longo.endswith("B") and "…" in longo
    assert atalho.nome_curto("KATSEYE", "WILD") == "KATSEYE — WILD"
    assert atalho.nome_curto("", "Só título") == "Só título"


def test_motivo_curto_mapa_e_generico_sem_cru():
    assert atalho.motivo_curto("HTTP 429 Too Many Requests") == "limite de pedidos (429)"
    assert atalho.motivo_curto("ReadTimeout: timed out") == "tempo esgotado (rede)"
    assert atalho.motivo_curto("401 Unauthorized") == "login expirado"
    assert atalho.motivo_curto("not available in your region") == "indisponível na região"
    assert atalho.motivo_curto("erro estranho ?code=SEGREDO") == "falha no download"
    assert atalho.motivo_curto("") == "falha no download"


def test_etapa_vem_do_mapa_curto_e_desconhecida_nao_trunca():
    assert atalho.classificar_etapa("  ├─ Procurando letras: X") == (
        "letra",
        "Buscando letra",
        False,
    )
    assert atalho.classificar_etapa("Consultando Apple Music p/ capa")[1] == ("Consultando Apple · capa")
    assert atalho.classificar_etapa("Gravando tags e capa")[1] == "Gravando tags"
    assert atalho.classificar_etapa("nova tentativa em 18 s") == (
        "esperando",
        "Nova tentativa em 18 s",
        True,
    )
    assert atalho.classificar_etapa("Tidal lento, tentativa 2/5")[1] == ("⚠ Tidal lento · tenta 2/5")
    assert atalho.classificar_etapa("linha qualquer do terminal " * 5) == ("", "", False)


def test_sequencial_progresso_nome_faixa_atual_com_percentual():
    agora = [100.0]
    a = _novo(agora)
    events.lancamento_iniciado("/m/W", "album", "WILD", "KATSEYE", "152663613", 13)
    events.faixa_fase("/m/W", 7, "t7", "Hootie Frutti", "baixando")
    progresso_bytes.registrar("/m/W/t7", 62, 100)
    # Sequencial: Download com % (anel e % concordam), nome corta.
    assert a.titulo() == "[07/13] Hoot…utti - Download 62%"
    assert len(a.titulo()) <= 32


def test_sequencial_etapa_da_faixa_atual():
    agora = [100.0]
    a = _novo(agora)
    events.lancamento_iniciado("/m/W", "album", "WILD", "KATSEYE", "1", 13)
    events.faixa_fase("/m/W", 7, "t7", "Hootie Frutti", "letra")
    assert a.titulo() == "[07/13] Hootie Frutti - Letra"


def test_paralelo_agregado_em_voo_ultima_pronta_e_falha():
    agora = [100.0]
    a = _novo(agora)
    a.concorrencia = 4
    a.definir_link(2, 5, 3)
    events.lancamento_iniciado("/m/W", "album", "WILD", "KATSEYE", "1", 13)
    for n in range(1, 8):
        events.faixa("/m/W", n, f"t{n}", f"Faixa {n}", "KATSEYE", "concluido")
    events.faixa("/m/W", 8, "t8", "Quebrou", "KATSEYE", "falha", "HTTP 500")
    for n, fase in ((9, "baixando"), (10, "baixando"), (11, "baixando"), (12, "letra")):
        events.faixa_fase("/m/W", n, f"t{n}", f"Faixa {n}", fase)
    telas = []
    for _ in range(12):
        telas.append(a.titulo())
        agora[0] += atalho.TELA_ETAPA_S
    assert all(len(t) <= 32 for t in telas)
    assert all(t.startswith("Fila 2/5 · ") for t in telas)
    # Buffer ordenado: terminais 1..7, Falha 8 na ordem, depois o
    # bloco da 9; 10/11/12 esperam a 9 terminar, sem intercalar.
    assert "[01/13]" in telas[0] and telas[0].endswith("Pronta ✓")
    assert "[08/13]" in telas[7] and telas[7].endswith("Falha")
    assert "[09/13]" in telas[8] and telas[8].endswith("Download")
    assert all("[09/13]" in t for t in telas[8:])
    assert not any("baixando" in t for t in telas)
    for n in (9, 10, 11):
        events.faixa("/m/W", n, f"t{n}", f"Faixa {n}", "KATSEYE", "concluido")
    resto = []
    for _ in range(7):
        resto.append(a.titulo())
        agora[0] += atalho.TELA_ETAPA_S
    assert any("[12/13]" in t and t.endswith("Letra") for t in resto)
    # % de faixa só no sequencial: no paralelo enganaria.
    assert not any("%" in t for t in telas)


def test_fila_um_de_um_e_album_um_de_um_saem_do_banner():
    agora = [100.0]
    a = _novo(agora)
    a.definir_link(1, 1, 0)
    events.lancamento_iniciado("/m/W", "album", "WILD", "KATSEYE", "1", 13)
    telas = _telas(a, agora, 4)
    assert not any("Fila 1/1" in t or "Álbum 1/1" in t for t in telas)
    assert telas[0] == "Álbum 0/13 · KATSEYE"


def test_espera_preempta_a_rotacao():
    agora = [100.0]
    a = _novo(agora)
    events.lancamento_iniciado("/m/W", "album", "WILD", "KATSEYE", "1", 13)
    a.espelhar("Tidal lento, tentativa 2/5")
    assert a.titulo() == "⚠ Tidal lento · tenta 2/5"
    agora[0] += atalho.ROTACAO_S
    assert a.titulo() == "⚠ Tidal lento · tenta 2/5"  # parado no aviso


def test_toda_tela_cabe_em_32_com_nomes_longos_e_unicode():
    agora = [100.0]
    a = _novo(agora)
    a.definir_link(12, 34, 22)
    artista = "Björk Guðmundsdóttir 🎧 " * 4
    titulo = "Álbum com nome comprido demais para o banner 日本語タイトル " * 3
    events.lancamento_iniciado("/m/X", "album", titulo, artista, "1", 123)
    for n in range(1, 100):
        events.faixa("/m/X", n, f"t{n}", "Faixa " + "é" * 50, artista, "concluido")
    events.faixa("/m/X", 100, "t100", "Falhou " + "ü" * 50, artista, "falha", "timeout")
    agora[0] += atalho.AVISO_S + 1
    for n, fase in ((101, "baixando"), (102, "letra"), (103, "tags"), (104, "capa")):
        events.faixa_fase("/m/X", n, f"t{n}", "Faixa " + "🎵" * 30, fase)
    for tela in _telas(a, agora, 12):
        assert len(tela) <= 32, tela
    a.travamento = "Travou: sem sinal de vida há 3 min; cancelado " + "x" * 80
    assert len(a.titulo()) <= 32


def test_parcial_nativo_resumo_com_nome_faixa_e_motivo():
    a = _novo()
    a.definir_link(1, 1, 0)
    events.lancamento_iniciado("/m/W", "album", "WILD", "KATSEYE", "152663613", 13)
    for n in range(1, 14):
        if n == 7:
            events.faixa("/m/W", n, f"t{n}", "Hootie Frutti", "KATSEYE", "falha", "timeout")
        else:
            events.faixa("/m/W", n, f"t{n}", f"Faixa {n}", "KATSEYE", "concluido")
    events.lancamento_concluido(
        "/m/W",
        False,
        tipo="album",
        titulo="WILD",
        artista="KATSEYE",
        resumo={"total": 13, "concluidas": 12, "puladas": 0, "falhas": 1},
        faixas_novas=12,
    )
    a.registrar_link_falho("https://tidal.com/album/152663613", "tidal")
    texto, dados = a.resumo(ok=False)
    linhas = texto.splitlines()
    assert linhas[0] == "⚠ Parcial · 12/13 faixas"
    assert "[ TIDAL · ÁLBUM ]" in linhas
    assert "⚠ KATSEYE — WILD" in linhas
    assert "    falhou: 07 Hootie Frutti" in linhas
    assert "    motivo: tempo esgotado (rede)" in linhas
    assert "152663613" not in texto  # nunca só o ID
    assert "código 1" not in texto
    assert "rode `tidal-dl retry`: baixa só a que faltou; as 12 prontas são puladas." in texto
    assert dados["parcial"] is True
    assert dados["prontas"] == 12 and dados["total"] == 13
    item = dados["itens"][0]
    assert item["faltaram"] == [
        {"numero": "07", "titulo": "Hootie Frutti", "motivo": "tempo esgotado (rede)"}
    ]


def test_parcial_delegado_codigo_1_agrega_json_com_nome():
    dados_dono = {
        "ok": False,
        "novas": 12,
        "puladas": 0,
        "prontas": 12,
        "total": 13,
        "falhas": 1,
        "parcial": True,
        "motivo": "tempo esgotado (rede)",
        "itens": [
            {
                "programa": "tidal",
                "tipo": "Álbum",
                "nome": "KATSEYE — WILD",
                "novas": 12,
                "puladas": 0,
                "prontas": 12,
                "total": 13,
                "falhas": 1,
                "faltaram": [{"numero": "07", "titulo": "Hootie Frutti", "motivo": "timeout"}],
                "motivo": "tempo esgotado (rede)",
                "parcial": True,
                "ok": False,
            }
        ],
    }
    resultado = fila._resultado_delegacao("tidal", 1, dados_dono)
    assert resultado["ok"] is False  # volta p/ .falhou; repetir tenta de novo
    assert resultado["parcial"] is True
    assert "código" not in resultado["motivo"]
    a = _novo()
    a.definir_link(1, 1, 0)
    a.registrar_delegado("qobuz", "https://tidal.com/album/152663613", dados_dono, False)
    a.registrar_link_falho("https://tidal.com/album/152663613", "tidal")
    texto, dados = a.resumo(ok=False)
    assert texto.splitlines()[0] == "⚠ Parcial · 12/13 faixas"
    assert "⚠ KATSEYE — WILD" in texto
    assert "12/13 prontas" in texto
    assert "    falhou: 07 Hootie Frutti" in texto
    assert "    motivo: tempo esgotado (rede)" in texto
    assert "152663613" not in texto
    assert dados["parcial"] is True


def test_delegado_sem_nome_usa_cache_e_so_depois_id():
    a = _novo()
    a.registrar_delegado(
        "tidal",
        "https://tidal.com/album/152663613?code=SEGREDO",
        {"ok": False, "novas": 0, "falhas": 1, "itens": []},
        False,
        nome_conhecido="KATSEYE — WILD",
    )
    texto, _ = a.resumo(ok=False)
    assert "KATSEYE — WILD" in texto
    assert "SEGREDO" not in texto
    b = _novo()
    b.registrar_link_falho(
        "https://tidal.com/album/152663613?code=SEGREDO",
        "tidal",
        nome="",
        motivo="HTTP 429",
    )
    texto_b, _ = b.resumo(ok=False)
    assert "[ LINKS QUE FALHARAM ]" in texto_b
    assert "152663613" in texto_b  # ID só sem nome nenhum, com motivo ao lado
    assert "motivo: limite de pedidos (429)" in texto_b
    assert "SEGREDO" not in texto_b


def test_item_da_fila_guarda_nome_aprendido_e_repete(tmp_path):
    f = fila.Fila(str(tmp_path))
    f.adicionar("https://tidal.com/album/152663613")
    item = f.reivindicar()
    assert item is not None
    item.nome_aprendido = "KATSEYE — WILD"
    f.falhar(item, "parcial: 12/13 prontas")
    falhos = f.falhos()
    assert falhos[0].nome_aprendido == "KATSEYE — WILD"
    assert f.repetir() == 1
    de_volta = f.reivindicar()
    assert de_volta is not None
    assert de_volta.nome_aprendido == "KATSEYE — WILD"


def test_faixa_fase_e_interno_sem_ndjson(tmp_path):
    destino = tmp_path / "eventos.ndjson"
    assert events.configurar(str(destino))
    recebidos = []
    events.assinar(recebidos.append)
    events.faixa_fase("/m/W", 7, "t7", "Hootie", "baixando")
    events.faixa("/m/W", 7, "t7", "Hootie", "K", "concluido")
    events.fechar()
    assert [e["evento"] for e in recebidos] == ["faixa_fase", "faixa"]
    linhas = destino.read_text(encoding="utf-8").splitlines()
    assert len(linhas) == 1 and "faixa_fase" not in linhas[0]


def test_nome_aprendido_nao_vaza_do_item_anterior_nem_de_artista():
    a = _novo()
    a.definir_link(1, 2, 0)
    events.lancamento_iniciado("/m/A", "album", "Disco A", "Art", "1", 2)
    assert a.ultimo_nome() == "Art — Disco A"
    a.definir_link(2, 2, 0)  # link seguinte falha antes de anunciar
    assert a.ultimo_nome() == ""
    events.lancamento_iniciado("/m/B1", "album", "Um", "Art", "2", 2)
    events.lancamento_iniciado("/m/B2", "album", "Dois", "Art", "3", 2)
    assert a.ultimo_nome() == ""  # artista: nenhum álbum nomeia o link


def test_fase_em_subpasta_nao_cria_lancamento_fantasma():
    agora = [100.0]
    a = _novo(agora)
    events.lancamento_iniciado("/m/Album", "album", "Disco", "Art", "1", 4)
    events.faixa_fase("/m/Album/CD 01", 1, "t1", "Um", "baixando")
    assert len(a._lancs) == 1
    assert a.titulo() == "[01/04] Um - Download"
    events.faixa("/m/Album/CD 01", 1, "t1", "Um", "Art", "concluido")
    assert len(a._lancs) == 1
    # Vídeo avulso: anúncio é o arquivo, fase é a pasta dele.
    b = _novo(agora)
    events.lancamento_iniciado("/v/Clip.mp4", "video", "Clip", "Art", "9", 1)
    events.faixa_fase("/v", 1, "9", "Clip", "baixando")
    assert len(b._lancs) == 1
    assert b.titulo() == "[01/01] Clip - Download"


def test_delegado_antigo_sem_total_nao_esconde_parcial():
    a = _novo()
    a.registrar_delegado(
        "qobuz",
        "https://play.qobuz.com/album/abc",
        {
            "ok": True,
            "novas": 4,
            "falhas": 0,
            "itens": [
                {
                    "programa": "qobuz",
                    "tipo": "Álbum",
                    "nome": "Q — Disco",
                    "novas": 4,
                    "falhas": 0,
                    "ok": True,
                }
            ],
        },
        True,
    )
    events.lancamento_iniciado("/m/W", "album", "WILD", "KATSEYE", "1", 2)
    events.faixa("/m/W", 1, "t1", "Um", "K", "concluido")
    events.faixa("/m/W", 2, "t2", "Dois", "K", "falha", "timeout")
    texto, dados = a.resumo(ok=False)
    assert texto.splitlines()[0] == "⚠ Parcial · 5/6 faixas"
    assert dados["parcial"] is True
    assert dados["prontas"] == 5 and dados["total"] == 6


def test_discografia_parcial_conta_como_parcial_na_fila():
    # Delegado: 1º álbum 0/1, 2º 1/1 -> link parcial, não falha total.
    a = _novo()
    a.definir_link(1, 1, 0)
    a.registrar_delegado(
        "tidal",
        "https://tidal.com/artist/9",
        {
            "ok": False,
            "itens": [
                {
                    "programa": "tidal",
                    "tipo": "Álbum",
                    "nome": "Art — Um",
                    "novas": 0,
                    "prontas": 0,
                    "total": 1,
                    "falhas": 1,
                    "ok": False,
                },
                {
                    "programa": "tidal",
                    "tipo": "Álbum",
                    "nome": "Art — Dois",
                    "novas": 1,
                    "prontas": 1,
                    "total": 1,
                    "falhas": 0,
                    "ok": True,
                },
            ],
        },
        False,
    )
    a.registrar_link_falho("https://tidal.com/artist/9", "tidal")
    texto, dados = a.resumo(ok=False)
    assert "Fila: 1 link · 1 parcial" in texto
    assert dados["fila"] == {"links": 1, "falharam": 0, "parciais": 1}
    # Nativo: álbum pulado por já estar no disco conta como pronto.
    b = _novo()
    b.definir_link(1, 1, 0)
    events.lancamento_iniciado("/m/Um", "album", "Um", "Art", "1", 1)
    events.faixa("/m/Um", 1, "t1", "Um", "Art", "falha", "timeout")
    events.lancamento_concluido(
        "/m/Um",
        False,
        tipo="album",
        titulo="Um",
        artista="Art",
        resumo={"total": 1, "concluidas": 0, "puladas": 0, "falhas": 1},
        faixas_novas=0,
    )
    events.lancamento_iniciado("/m/Dois", "album", "Dois", "Art", "2", 2)
    events.lancamento_concluido(
        "/m/Dois",
        True,
        tipo="album",
        titulo="Dois",
        artista="Art",
        resumo={"total": 2, "concluidas": 0, "puladas": 2, "falhas": 0},
        faixas_novas=0,
    )
    b.registrar_link_falho("https://tidal.com/artist/9", "tidal")
    texto_b, dados_b = b.resumo(ok=False)
    assert "Fila: 1 link · 1 parcial" in texto_b
    assert dados_b["fila"]["parciais"] == 1


def test_album_descartado_por_filtro_nao_conta_como_pronto():
    a = _novo()
    a.definir_link(1, 1, 0)
    events.lancamento_iniciado("/m/Um", "album", "Um", "Art", "1", 1)
    events.lancamento_concluido(
        "/m/Um",
        True,
        tipo="album",
        titulo="Um",
        artista="Art",
        resumo={"total": 1, "concluidas": 1, "puladas": 1, "descartadas": 1, "falhas": 0},
        faixas_novas=0,
    )
    events.lancamento_iniciado("/m/Dois", "album", "Dois", "Art", "2", 1)
    events.faixa("/m/Dois", 1, "t2", "Dois", "Art", "falha", "indisponível na região")
    events.lancamento_concluido(
        "/m/Dois",
        False,
        tipo="album",
        titulo="Dois",
        artista="Art",
        resumo={"total": 1, "concluidas": 0, "puladas": 0, "falhas": 1},
        faixas_novas=0,
    )
    a.registrar_link_falho("https://tidal.com/artist/9", "tidal")
    texto, dados = a.resumo(ok=False)
    assert "Fila: 1 link · 1 não baixou" in texto
    assert dados["fila"] == {"links": 1, "falharam": 1, "parciais": 0}
    assert dados["prontas"] == 0


def test_descartadas_nao_inflam_total_do_parcial():
    a = _novo()
    events.lancamento_iniciado("/m/Fora", "album", "Fora", "Art", "1", 10)
    events.lancamento_concluido(
        "/m/Fora",
        True,
        tipo="album",
        titulo="Fora",
        artista="Art",
        resumo={"total": 10, "concluidas": 10, "puladas": 10, "descartadas": 10, "falhas": 0},
        faixas_novas=0,
    )
    events.lancamento_iniciado("/m/Dentro", "album", "Dentro", "Art", "2", 2)
    events.faixa("/m/Dentro", 1, "t1", "Um", "Art", "concluido")
    events.faixa("/m/Dentro", 2, "t2", "Dois", "Art", "falha", "timeout")
    texto, dados = a.resumo(ok=False)
    assert texto.splitlines()[0] == "⚠ Parcial · 1/2 faixas"
    assert dados["total"] == 2 and dados["prontas"] == 1
