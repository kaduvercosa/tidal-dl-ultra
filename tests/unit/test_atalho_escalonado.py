"""Progresso escalonado do Atalho (aprovado 2026-12-25): nome + etapa.

Matriz: sequencial/paralelo, faixa/álbum/playlist/vídeo/misto, já
existia, letra sincronizada/não sincronizada/sem letra/tradução com
provedor real numa tela só, falha, espera, fila/retry/delegado e
100+ faixas. Toda tela ≤32, nome cortando no meio com …, etapa
inteira. No paralelo, buffer ordenado por item: etapas completas de
uma faixa/vídeo antes das do próximo, na ordem total do álbum/fila
(numeração geral no misto), sem intercalar e sem descartar etapa;
Pronta/Falha na ordem do item. Anel/heartbeat pelo progresso real,
podendo estar à frente do banner.
"""

from __future__ import annotations

import pytest

from tidal_dl.auxiliares import atalho, events
from tidal_dl.ui import progresso_bytes

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _limpo():
    events.reiniciar()
    progresso_bytes.reiniciar()
    yield
    events.reiniciar()
    progresso_bytes.reiniciar()


def _novo(agora, **kwargs):
    a = atalho.Atalho(executar=lambda comando: 0, relogio=lambda: agora[0], **kwargs)
    events.assinar(a.ao_evento)
    return a


def _telas(a, agora, voltas):
    vistas = []
    for _ in range(voltas):
        vistas.append(a.titulo())
        agora[0] += atalho.TELA_ETAPA_S
    return vistas


def _sequencia(pasta, numero, titulo, *, fonte="LrcRed", resultado="sync", traducao=False):
    fases = [("baixando", ""), ("capa", ""), ("letra", "")]
    if resultado == "sync":
        fases.append(("letra_sync", fonte))
    elif resultado == "sem_sync":
        fases.append(("letra_sem_sync", fonte))
    else:
        fases.append(("sem_letra", ""))
    if traducao:
        fases.append(("traducao", ""))
    fases.append(("tags", ""))
    for fase, detalhe in fases:
        events.faixa_fase(pasta, numero, f"t{numero}", titulo, fase, detalhe)


def test_album_sequencial_etapas_na_ordem_nome_e_etapa_inteira():
    agora = [100.0]
    a = _novo(agora)
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 10)
    _sequencia("/m/A", 1, "Hootie Frutti")
    events.faixa("/m/A", 1, "t1", "Hootie Frutti", "Artista", "concluido")
    telas = _telas(a, agora, 6)
    # Provedor + sincronia numa tela só; nunca provedor sozinho nem
    # "Letra sync" em tela separada.
    assert telas[3] == "[01/10] LrcRed - sincronizada"
    assert not any(t.endswith("- LrcRed") or t.endswith("Letra sync") for t in telas)
    etapas = [t.rsplit(" - ", 1)[-1] for t in telas]
    assert etapas == ["Download", "Capa", "Letra", "sincronizada", "Tags", "Pronta ✓"]
    assert all(t.startswith("[01/10] ") and len(t) <= 32 for t in telas)
    assert "Hootie Frutti" in telas[0]  # nome da música, não do álbum


def test_faixa_avulsa_e_sem_letra():
    agora = [100.0]
    a = _novo(agora)
    events.lancamento_iniciado("/m/F", "track", "Solta", "Artista", "9", 1)
    _sequencia("/m/F", 1, "Solta", resultado="sem_letra")
    events.faixa("/m/F", 1, "t1", "Solta", "Artista", "concluido")
    telas = _telas(a, agora, 6)
    assert telas[0] == "[01/01] Solta - Download"
    assert any(t.endswith("Sem letra") for t in telas)
    # Sem letra: nenhum provedor falso na tela.
    assert not any("LrcRed" in t or "Musixmatch" in t for t in telas)
    assert telas[-1].endswith("Pronta ✓")


def test_paralelo_buffer_ordenado_passo_a_passo_sem_intercalar():
    agora = [100.0]
    a = _novo(agora)
    a.concorrencia = 4
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 10)
    for numero, fase in (
        (1, "baixando"),
        (2, "baixando"),
        (3, "baixando"),
        (1, "letra"),
        (4, "baixando"),
        (2, "tags"),
    ):
        events.faixa_fase("/m/A", numero, f"t{numero}", f"Musica {numero}", fase)
    events.faixa("/m/A", 1, "t1", "Musica 1", "Artista", "concluido")
    # Eventos chegaram intercalados (1,2,3,1,4,2,1), mas o banner
    # mostra o bloco completo da faixa 1, depois o da 2; 3 e 4 ficam
    # no buffer enquanto a 2 não termina (download não espera).
    telas = _telas(a, agora, 7)
    assert [t.split("]")[0] + "]" for t in telas] == [
        "[01/10]",
        "[01/10]",
        "[01/10]",
        "[02/10]",
        "[02/10]",
        "[02/10]",  # parado na última etapa da 2, sem intercalar 3/4
        "[02/10]",
    ]
    assert telas[2].endswith("Pronta ✓")
    assert telas[3].endswith("Download") and telas[4].endswith("Tags")
    assert not any("baixando" in t or "%" in t for t in telas)
    # 2, 3 e 4 terminam (fora de ordem): blocos saem na ordem 2,3,4.
    for numero in (4, 2, 3):
        events.faixa("/m/A", numero, f"t{numero}", f"Musica {numero}", "Artista", "concluido")
    resto = _telas(a, agora, 5)
    assert [t.split("]")[0] + "]" for t in resto] == [
        "[02/10]",
        "[03/10]",
        "[03/10]",
        "[04/10]",
        "[04/10]",
    ]
    assert resto[0].endswith("Pronta ✓") and resto[-1].endswith("Pronta ✓")


def test_playlist_posicao_e_misto_faixa_video_mesmo_denominador():
    agora = [100.0]
    a = _novo(agora)
    events.lancamento_iniciado("/m/P", "playlist", "Lista", "", "7", 10)
    events.faixa_fase("/m/P", "02/10", "t2", "Segunda", "tags", lancamento_tipo="playlist", lancamento_id="7")
    events.faixa_fase(
        "/m/P", "04/10", "v4", "Clipe", "baixando", lancamento_tipo="playlist", lancamento_id="7"
    )
    events.faixa(
        "/m/P", "04/10", "v4", "Clipe", "Artista", "concluido", lancamento_tipo="playlist", lancamento_id="7"
    )
    # Vídeo 4 já terminou em paralelo, mas espera a faixa 2 (ordem da
    # playlist): banner fica na etapa dela, sem intercalar.
    telas = _telas(a, agora, 2)
    assert telas[0].startswith("[02/10]") and telas[0].endswith("Tags")
    assert telas[1] == telas[0]
    events.faixa(
        "/m/P",
        "02/10",
        "t2",
        "Segunda",
        "Artista",
        "concluido",
        lancamento_tipo="playlist",
        lancamento_id="7",
    )
    resto = _telas(a, agora, 3)
    assert resto[0].startswith("[02/10]") and resto[0].endswith("Pronta ✓")
    assert resto[1].startswith("[04/10]") and resto[1].endswith("Download")
    assert resto[2].startswith("[04/10]")


def test_video_convertendo_tags_pronto():
    agora = [100.0]
    a = _novo(agora)
    events.lancamento_iniciado("/v/C.mp4", "video", "Clipe", "Artista", "9", 1)
    for fase in ("baixando", "convertendo", "tags"):
        events.faixa_fase("/v", 1, "9", "Clipe", fase, lancamento_tipo="video", lancamento_id="9")
    events.faixa("/v", 1, "9", "Clipe", "Artista", "concluido", lancamento_tipo="video", lancamento_id="9")
    telas = _telas(a, agora, 4)
    assert [t.rsplit(" - ", 1)[-1] for t in telas] == ["Download", "Convertendo", "Tags", "Pronto ✓"]


def test_ja_existia_e_falha_nunca_descartadas():
    agora = [100.0]
    a = _novo(agora)
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 3)
    events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido", "Arquivo já existente")
    events.faixa("/m/A", 2, "t2", "Dois", "Artista", "falha", "HTTP 500")
    # Falha entra na ordem do item, sem aviso preemptando fora de ordem.
    telas = _telas(a, agora, 2)
    assert telas[0].endswith("Já existia ✓")
    assert telas[1].endswith("Falha")
    assert all(len(t) <= 32 for t in telas)


def test_espera_preempta_e_fila_prefixo_com_nome_cortado():
    agora = [100.0]
    a = _novo(agora)
    a.definir_link(2, 5, 3)
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 10)
    events.faixa_fase("/m/A", 1, "t1", "Nome Comprido Demais", "tags")
    tela = a.titulo()
    assert tela.startswith("Fila 2/5 · [01/10]") and tela.endswith("Tags") and len(tela) <= 32
    a.espelhar("Tidal lento, tentativa 2/5")
    assert a.titulo() == "⚠ Tidal lento · tenta 2/5"  # espera preempta


def test_100_mais_faixas_etapa_inteira():
    agora = [100.0]
    a = _novo(agora)
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 100)
    events.faixa_fase("/m/A", 100, "t100", "Ultima Musica Longa", "letra_sync", "LrcRed")
    tela = a.titulo()
    assert tela == "[100/100] LrcRed - sincronizada" and len(tela) <= 32


def test_buffer_atrasado_mantem_etapas_completas_sem_coalescer():
    agora = [100.0]
    a = _novo(agora)
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 10)
    _sequencia("/m/A", 1, "Um")
    events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido")
    assert a.titulo().endswith("Download")  # primeira tela sai
    agora[0] += 60  # resto do buffer atrasou (paralelo rápido)
    telas = _telas(a, agora, 5)
    # Nenhuma etapa some: passo a passo completo, na ordem, mesmo
    # atrasado; Pronta fecha o bloco.
    etapas = [t.rsplit(" - ", 1)[-1] for t in telas]
    assert etapas == ["Capa", "Letra", "sincronizada", "Tags", "Pronta ✓"]


def test_backlog_paralelo_buffer_completo_na_ordem_dos_itens():
    agora = [100.0]
    a = _novo(agora)
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 30)
    for numero in range(1, 16):
        _sequencia("/m/A", numero, f"Musica {numero}")
        events.faixa("/m/A", numero, f"t{numero}", f"Musica {numero}", "Artista", "concluido")
    # Backlog completo: nenhuma etapa coalescida/descartada.
    terminais = [t for t in a._telas_etapa if t.terminal]
    assert len(terminais) == 15
    assert len(a._telas_etapa) == 15 * 6
    telas = _telas(a, agora, len(a._telas_etapa))
    assert sum(t.endswith("Pronta ✓") for t in telas) == 15
    # Blocos em ordem: 6 telas da faixa 1, depois 6 da 2, etc.
    numeros = [t.split("]")[0] + "]" for t in telas]
    assert numeros == [f"[{n:02d}/30]" for n in range(1, 16) for _ in range(6)]
    assert all(len(t) <= 32 for t in telas)


def test_letra_provedores_sync_e_nao_sync_etapa_inteira_32():
    # Todos os provedores reais da cascata (+ Tidal): etapa inteira
    # em <=32, sincronizada e não sincronizada, sem tela separada.
    provedores = [
        "Tidal",
        "LrcRed",
        "BetterLyrics",
        "BiniLyrics",
        "Musixmatch",
        "Unison",
        "LyricsPlus",
        "SimpMusic",
        "LRCLIB",
        "KuGou",
        "Megalobiz",
    ]
    for fonte in provedores:
        for fase, estado in (("letra_sync", "sincronizada"), ("letra_sem_sync", "não sincronizada")):
            agora = [100.0]
            a = _novo(agora)
            events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 10)
            events.faixa_fase("/m/A", 1, "t1", "Nome Comprido Demais", fase, fonte)
            tela = a.titulo()
            assert tela.endswith(f"{fonte} - {estado}"), tela
            assert len(tela) <= 32, tela
            events.reiniciar()


def test_letra_sem_provedor_e_legado_combinado_sem_tela_separada():
    agora = [100.0]
    a = _novo(agora)
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 10)
    # Sem provedor conhecido: só o estado, sem inventar fonte.
    events.faixa_fase("/m/A", 1, "t1", "Um", "letra_sync", "")
    # Evento legado provedor-sozinho combina com a sincronia seguinte.
    events.faixa_fase("/m/A", 2, "t2", "Dois", "letra_fonte", "Musixmatch")
    events.faixa_fase("/m/A", 2, "t2", "Dois", "letra_sem_sync", "sem sincronia")
    # Provedor pendente não vaza p/ "Sem letra".
    events.faixa_fase("/m/A", 3, "t3", "Tres", "letra_fonte", "LRCLIB")
    events.faixa_fase("/m/A", 3, "t3", "Tres", "sem_letra")
    for numero, nome in ((1, "Um"), (2, "Dois"), (3, "Tres")):
        events.faixa("/m/A", numero, f"t{numero}", nome, "Artista", "concluido")
    telas = _telas(a, agora, 6)
    # Bloco por faixa: etapa da letra e Pronta, na ordem 1,2,3.
    assert telas[0].endswith("Sincronizada") and " - sincronizada" not in telas[0]
    assert telas[2].endswith("Musixmatch - não sincronizada")
    assert telas[4].endswith("Sem letra") and "LRCLIB" not in telas[4]
    assert all(len(t) <= 32 for t in telas)


def test_letra_traducao_nao_apaga_provedor_nem_sincronia():
    agora = [100.0]
    a = _novo(agora)
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 10)
    _sequencia(
        "/m/A",
        1,
        "Hootie Frutti",
        fonte="LrcRed (tradução automática)",
        resultado="sync",
        traducao=True,
    )
    events.faixa("/m/A", 1, "t1", "Hootie Frutti", "Artista", "concluido")
    telas = _telas(a, agora, 7)
    # Marca de tradução sai do provedor; Tradução é a tela seguinte e
    # a do provedor/sincronia continua na fila, na ordem.
    assert "[01/10] LrcRed - sincronizada" in telas
    assert telas.index("[01/10] LrcRed - sincronizada") < next(
        i for i, t in enumerate(telas) if t.endswith("Tradução")
    )
    assert telas[-1].endswith("Pronta ✓")
    assert all(len(t) <= 32 for t in telas)


def test_nome_longo_corta_com_reticencias_etapa_inteira():
    agora = [100.0]
    a = _novo(agora)
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 10)
    events.faixa_fase("/m/A", 1, "t1", "Um Nome Muito Comprido Mesmo", "baixando")
    events.faixa_fase("/m/A", 1, "t1", "Um Nome Muito Comprido Mesmo", "letra_sync", "")
    telas = _telas(a, agora, 2)
    assert telas[0].startswith("[01/10] ") and "…" in telas[0] and telas[0].endswith("Download")
    assert "…" in telas[1] and telas[1].endswith("Sincronizada")
    assert all(len(t) <= 32 for t in telas)


def test_paralelo_provedores_buffer_ordenado_sem_intercalar():
    agora = [100.0]
    a = _novo(agora)
    a.concorrencia = 4
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 10)
    events.faixa_fase("/m/A", 1, "t1", "Musica 1", "letra_sync", "LrcRed")
    events.faixa_fase("/m/A", 2, "t2", "Musica 2", "baixando")
    events.faixa_fase("/m/A", 2, "t2", "Musica 2", "letra_sem_sync", "Musixmatch")
    # Faixa 2 já baixou e achou letra em paralelo, mas o banner fica
    # no bloco da 1 enquanto ela não termina.
    telas = _telas(a, agora, 2)
    assert telas[0].endswith("LrcRed - sincronizada")
    assert telas[1] == telas[0]
    events.faixa("/m/A", 1, "t1", "Musica 1", "Artista", "concluido")
    events.faixa("/m/A", 2, "t2", "Musica 2", "Artista", "falha", "HTTP 500")
    telas += _telas(a, agora, 4)
    assert telas[2].endswith("Pronta ✓")
    assert telas[3].startswith("[02/10]") and telas[3].endswith("Download")
    assert telas[4].endswith("Musixmatch - não sincronizada")
    assert telas[5].endswith("Falha")  # falha na ordem do item
    assert all(len(t) <= 32 for t in telas)


def test_fila_retry_e_delegado_etapa_letra_inteira():
    # Fila (consumidor): prefixo + provedor/sincronia cabe exato.
    agora = [100.0]
    a = _novo(agora)
    a.definir_link(2, 5, 3)
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 10)
    events.faixa_fase("/m/A", 1, "t1", "Um", "letra_sync", "LrcRed")
    assert a.titulo() == "Fila 2/5 · LrcRed - sincronizada"
    events.reiniciar()
    # Retry: prefixo encurta, etapa nunca corta.
    agora = [100.0]
    a = _novo(agora)
    a.definir_link(1, 3, 2, retry=True, nome="Disco", falta=2)
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 10)
    events.faixa_fase("/m/A", 1, "t1", "Um", "letra_sync", "LrcRed")
    tela = a.titulo()
    assert tela == "Retry · LrcRed - sincronizada" and len(tela) <= 32
    events.reiniciar()
    # Delegado (sessão externa da fila): mesmo desenho do consumidor.
    agora = [100.0]
    a = _novo(agora, sessao_externa_fila=True, posicao_fila="2/5")
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 10)
    events.faixa_fase("/m/A", 1, "t1", "Um", "letra_sem_sync", "Musixmatch")
    tela = a.titulo()
    # Etapa longa demais p/ prefixo+cabeça: sacrifica os dois, nunca
    # a etapa (provedor + não sincronizada inteiros em <=32).
    assert tela == "Musixmatch - não sincronizada" and len(tela) <= 32


def test_downloader_emite_uma_tela_de_letra_com_provedor(tmp_path):
    # Integração: o downloader emite UM evento de resultado com o
    # provedor vencedor (sync, não sync, sem letra e plana descartada
    # por only_synced_lyrics), e a tradução vem depois sem apagar.
    import asyncio

    from scenario import Scenario

    from tidal_dl.letras import lyrics as ly

    casos = [
        (
            ly.ResultadoLetra("la", "[00:01.00] la", "LrcRed", traducao_automatica=True),
            {},
            [("letra_sync", "LrcRed"), ("traducao", "")],
        ),
        (
            ly.ResultadoLetra("la", None, "Musixmatch"),
            {"only_synced_lyrics": False},  # false antigo: plana nunca entra
            [("sem_letra", "")],
        ),
        (
            ly.ResultadoLetra("la", None, "Musixmatch"),
            {},  # padrão: só sincronizada, plana descartada
            [("sem_letra", "")],
        ),
        (ly.ResultadoLetra(), {}, [("sem_letra", "")]),
        (
            ly.ResultadoLetra("la", None, "Musixmatch"),
            {"only_synced_lyrics": True},
            [("sem_letra", "")],  # plana descartada: sem provedor falso
        ),
    ]
    for indice, (resultado, extra, esperado) in enumerate(casos):
        events.reiniciar()
        recebidos = []

        def _coleta(ev, _recebidos=recebidos):
            if ev.get("evento") == "faixa_fase":
                _recebidos.append((ev.get("fase"), ev.get("detalhe")))

        events.assinar(_coleta)
        sc = Scenario(tmp_path / f"caso{indice}", tracks=1, max_workers=1, **extra)
        dl = sc.downloader()

        class _Letras:
            def __init__(self, resultado_letra):
                self._resultado = resultado_letra

            async def buscar(self, **_kw):
                return self._resultado

        dl._letras = _Letras(resultado)
        res = asyncio.run(dl.download_album(10))
        if esperado and esperado[0][0] == "sem_letra":
            assert not res.ok and res.tracks[0].restantes == ["sem letra"]
        else:
            assert res.ok
        fases_letra = [
            (fase, detalhe)
            for fase, detalhe in recebidos
            if fase in ("letra_fonte", "letra_sync", "letra_sem_sync", "sem_letra", "traducao")
        ]
        assert fases_letra == esperado
        events.reiniciar()


def test_troca_de_link_preserva_resultado_pendente():
    # Devin #171: Já existia em lote + próximo link — resultado não some.
    agora = [100.0]
    a = _novo(agora)
    a.definir_link(1, 2, 1)
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 3)
    for numero in (1, 2, 3):
        events.faixa(
            "/m/A",
            numero,
            f"t{numero}",
            f"Musica {numero}",
            "Artista",
            "concluido",
            "Arquivo já existente",
        )
    a.definir_link(2, 2, 0)  # próximo link começa
    telas = _telas(a, agora, 3)
    assert all(t.endswith("Já existia ✓") for t in telas)
    assert all(t.startswith("Fila 1/2 · ") for t in telas)  # contexto do link
    assert all(len(t) <= 32 for t in telas)


def test_finalizar_envia_resultados_pendentes_ao_progress():
    agora = [100.0]
    comandos = []
    a = atalho.Atalho(
        executar=lambda comando: comandos.append(comando) or 0,
        relogio=lambda: agora[0],
    )
    events.assinar(a.ao_evento)
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 3)
    events.faixa_fase("/m/A", 1, "t1", "Um", "baixando")
    for numero in (1, 2, 3):
        events.faixa(
            "/m/A",
            numero,
            f"t{numero}",
            f"Musica {numero}",
            "Artista",
            "concluido",
            "Arquivo já existente",
        )
    a.finalizar(True)
    titulos = [c for c in comandos if c.startswith("progress --title")]
    assert sum("Já existia ✓" in c for c in titulos) == 3
    assert not any("Download" in c for c in titulos)  # intermediária sai


def test_finalizar_muitos_resultados_envios_limitados_com_falha(monkeypatch):
    # Devin #171: playlist já baixada com 300 resultados pendentes não
    # faz 300 chamadas síncronas nem regrava o andamento a cada título.
    agora = [100.0]
    comandos = []
    publicados = []
    monkeypatch.setattr(atalho, "publicar_andamento", lambda titulo, nome="": publicados.append(titulo))
    a = atalho.Atalho(
        executar=lambda comando: comandos.append(comando) or 0,
        relogio=lambda: agora[0],
    )
    events.assinar(a.ao_evento)
    events.lancamento_iniciado("/m/P", "playlist", "Lista", "", "7", 301)
    for numero in range(1, 301):
        events.faixa(
            "/m/P",
            numero,
            f"t{numero}",
            f"Musica {numero}",
            "Artista",
            "concluido",
            "Arquivo já existente",
        )
    events.faixa("/m/P", 301, "t301", "Quebrou", "Artista", "falha", "HTTP 500")
    a.finalizar(False)
    titulos = [c for c in comandos if c.startswith("progress --title")]
    assert len(titulos) <= atalho.DRENAR_TERMINAIS_MAX + 1  # drenagem + final
    assert any("Falha" in c for c in titulos)  # falha sempre representada
    assert len(publicados) <= 1  # só o estado final no andamento


def _misto_22_5(*, ultimo_terminal=True):
    """Álbum da foto: 22 faixas + 5 vídeos, posição geral 1..27.

    O número do terminal continua separado (faixa ``22/22``, vídeo
    ``04/05``); o banner usa ``posicao_geral`` (``26/27``)."""
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 27)
    for numero in range(1, 23):
        events.faixa_fase(
            "/m/A",
            f"{numero:02d}/22",
            f"t{numero}",
            f"Musica {numero}",
            "baixando",
            lancamento_tipo="album",
            lancamento_id="1",
            posicao_geral=f"{numero}/27",
            tipo_item="faixa",
        )
        events.faixa(
            "/m/A",
            f"{numero:02d}/22",
            f"t{numero}",
            f"Musica {numero}",
            "Artista",
            "concluido",
            lancamento_tipo="album",
            lancamento_id="1",
            posicao_geral=f"{numero}/27",
            tipo_item="faixa",
        )
    for numero in range(1, 6):
        nome = "Timeless" if numero == 4 else f"Clipe {numero}"
        comum = {
            "lancamento_tipo": "album",
            "lancamento_id": "1",
            "posicao_geral": f"{22 + numero}/27",
            "tipo_item": "video",
        }
        events.faixa_fase("/v", f"{numero:02d}/05", f"v{numero}", nome, "baixando", **comum)
        if numero < 5 or ultimo_terminal:
            events.faixa("/v", f"{numero:02d}/05", f"v{numero}", nome, "Artista", "concluido", **comum)


def test_album_misto_22_faixas_5_videos_numeracao_geral_anel():
    # Foto do Eduardo: banner `[04/05] Timeless - Pronta` com anel
    # 26011/27000 confundia (denominador dos vídeos x total 27).
    agora = [100.0]
    a = _novo(agora, escala=1000, batida=0)
    _misto_22_5(ultimo_terminal=False)
    # 26 prontas, última unidade baixando: anel na penúltima unidade.
    assert a._anel_locked() == (26000, 27000)
    telas = _telas(a, agora, 54)
    assert all(len(t) <= 32 for t in telas)
    assert not any("[04/05]" in t or "[22/22]" in t for t in telas)
    assert "[22/27] Musica 22 - Pronta ✓" in telas
    # Tipo explícito quando nome inteiro + etapa cabem em 32.
    assert "[26/27] Timeless - Vídeo Pronto" in telas
    # Último vídeo tem tela Download (não some atrás do Pronto anterior).
    assert telas[-1] == "[27/27] Clipe 5 - Vídeo Download"
    events.faixa(
        "/v",
        "05/05",
        "v5",
        "Clipe 5",
        "Artista",
        "concluido",
        lancamento_tipo="album",
        lancamento_id="1",
        posicao_geral="27/27",
        tipo_item="video",
    )
    assert a._anel_locked() == (27000, 27000)
    agora[0] += atalho.TELA_ETAPA_S
    assert a.titulo() == "[27/27] Clipe 5 - Vídeo Pronto"


def test_misto_paralelo_mesmo_id_faixa_e_video_nao_colidem():
    agora = [100.0]
    a = _novo(agora, escala=1000, batida=0)
    a.concorrencia = 4
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 2)
    comum_faixa = {
        "lancamento_tipo": "album",
        "lancamento_id": "1",
        "posicao_geral": "1/2",
        "tipo_item": "faixa",
    }
    comum_video = {**comum_faixa, "posicao_geral": "2/2", "tipo_item": "video"}
    # Mesmo ID, Download dos dois em voo: nenhum coalesce/apaga o outro.
    events.faixa_fase("/m/A", "01/01", "9", "Musica", "baixando", **comum_faixa)
    events.faixa_fase("/v", "01/01", "9", "Clipe", "baixando", **comum_video)
    events.faixa("/m/A", "01/01", "9", "Musica", "Artista", "concluido", **comum_faixa)
    events.faixa("/v", "01/01", "9", "Clipe", "Artista", "concluido", **comum_video)
    telas = _telas(a, agora, 4)
    # Bloco da faixa antes do bloco do vídeo, sem intercalar.
    assert telas == [
        "[01/02] Musica - Download",
        "[01/02] Musica - Pronta ✓",
        "[02/02] Clipe - Vídeo Download",
        "[02/02] Clipe - Vídeo Pronto",
    ]
    assert a._anel_locked() == (2000, 2000)  # conta os dois, não 1/2


def test_misto_fila_e_retry_prefixo_com_numeracao_geral():
    for retry in (False, True):
        agora = [100.0]
        a = _novo(agora)
        a.definir_link(2, 5, 3, retry=retry, nome="Disco", falta=2)
        events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 2)
        events.faixa_fase(
            "/m/A",
            "22/22",
            "t22",
            "Ultima",
            "baixando",
            lancamento_tipo="album",
            lancamento_id="1",
            posicao_geral="1/2",
            tipo_item="faixa",
        )
        events.faixa_fase(
            "/v",
            "05/05",
            "v5",
            "Clipe",
            "baixando",
            lancamento_tipo="album",
            lancamento_id="1",
            posicao_geral="2/2",
            tipo_item="video",
        )
        events.faixa(
            "/m/A",
            "22/22",
            "t22",
            "Ultima",
            "Artista",
            "concluido",
            lancamento_tipo="album",
            lancamento_id="1",
            posicao_geral="1/2",
            tipo_item="faixa",
        )
        events.faixa(
            "/v",
            "05/05",
            "v5",
            "Clipe",
            "Artista",
            "concluido",
            lancamento_tipo="album",
            lancamento_id="1",
            posicao_geral="2/2",
            tipo_item="video",
        )
        telas = _telas(a, agora, 4)
        prefixo = "Retry 2/5 · " if retry else "Fila 2/5 · "
        assert all(t.startswith(prefixo) and len(t) <= 32 for t in telas)
        assert "[01/02]" in telas[0] and telas[0].endswith("Download")
        assert "[01/02]" in telas[1] and telas[1].endswith("Pronta ✓")
        # Com prefixo o tipo explícito não cabe com o nome inteiro:
        # vale a numeração geral + etapa inteira, nome cortando.
        assert "[02/02]" in telas[2] and telas[2].endswith("Download")
        assert "[02/02]" in telas[3]
        events.reiniciar()


def test_misto_buffer_completo_mantem_download_da_ultima():
    agora = [100.0]
    a = _novo(agora)
    _misto_22_5(ultimo_terminal=False)
    # Buffer completo, sem coalescer: Download+terminal de cada uma
    # das 26 prontas e o Download da última unidade, na ordem geral.
    assert len(a._telas_etapa) == 53
    telas = _telas(a, agora, len(a._telas_etapa))
    assert sum(t.endswith(("Pronta ✓", "Vídeo Pronto")) for t in telas) == 26
    assert telas[-1] == "[27/27] Clipe 5 - Vídeo Download"
    assert all(len(t) <= 32 for t in telas)


def test_misto_video_ja_existia_falha_e_nome_longo():
    agora = [100.0]
    a = _novo(agora)
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 27)
    comum = {"lancamento_tipo": "album", "lancamento_id": "1", "tipo_item": "video"}
    events.faixa(
        "/v",
        "04/05",
        "v4",
        "Clipe",
        "Artista",
        "concluido",
        "Arquivo já existente",
        posicao_geral="26/27",
        **comum,
    )
    events.faixa(
        "/v",
        "05/05",
        "v5",
        "Nome De Video Muito Comprido Mesmo",
        "Artista",
        "falha",
        "HTTP 500",
        posicao_geral="27/27",
        **comum,
    )
    # Falha da última entra na ordem, sem aviso fora de ordem.
    telas = _telas(a, agora, 2)
    assert telas[0] == "[26/27] Clipe - Vídeo Já existia"
    # Nome longo: tipo explícito não cabe com nome inteiro; nome corta
    # no meio e a etapa Falha fica inteira em 32.
    assert telas[1].startswith("[27/27] ") and telas[1].endswith("Falha")
    assert "…" in telas[1] and len(telas[1]) <= 32


def test_downloader_album_misto_e_retry_emitem_posicao_geral(tmp_path):
    # Integração: jobs do álbum misto (sequencial e paralelo) e do
    # retry emitem Download/terminal com posição geral; o índice do
    # terminal continua separado (faixa /2, vídeo /2 neste cenário).
    import asyncio

    from scenario import Scenario

    from tidal_dl.api.models import Artist, Video
    from tidal_dl.downloads.downloader import TrackResult

    for trabalhadores in (1, 4):
        events.reiniciar()
        recebidos = []
        events.assinar(lambda ev, lista=recebidos: lista.append(dict(ev)))
        sc = Scenario(tmp_path / f"w{trabalhadores}", tracks=2, max_workers=trabalhadores)
        dl = sc.downloader()
        album, tracks, _videos = asyncio.run(sc.api.get_album_with_items(10))
        videos = [
            Video(901, "Timeless", artist=Artist(name="Art")),
            Video(902, "Clipe Dois", artist=Artist(name="Art")),
        ]

        async def _video_inner(video, dest_dir, **_kw):
            return TrackResult(video.id, video.full_title, success=True, path=f"{dest_dir}/v.mp4")

        dl._download_video_inner = _video_inner
        res = asyncio.run(dl.download_album(10, prefetched_items=(album, tracks, videos)))
        assert res.ok
        fases = [
            (ev.get("tipo_item"), ev.get("posicao_geral"), ev.get("fase"))
            for ev in recebidos
            if ev.get("evento") == "faixa_fase" and ev.get("fase") == "baixando"
        ]
        assert sorted(fases) == [
            ("faixa", "1/4", "baixando"),
            ("faixa", "2/4", "baixando"),
            ("video", "3/4", "baixando"),
            ("video", "4/4", "baixando"),
        ]
        terminais = [
            (ev.get("tipo_item"), ev.get("posicao_geral"), ev.get("numero"))
            for ev in recebidos
            if ev.get("evento") == "faixa"
        ]
        assert sorted(terminais) == [
            ("faixa", "1/4", "01/02"),
            ("faixa", "2/4", "02/02"),
            ("video", "3/4", "01/02"),
            ("video", "4/4", "02/02"),
        ]
        # Retry só do que faltou (1 faixa + 1 vídeo): posição geral da
        # rodada do retry (1/2, 2/2), denominador do anel do retry.
        events.reiniciar()
        recebidos.clear()
        events.assinar(lambda ev, lista=recebidos: lista.append(dict(ev)))
        asyncio.run(
            dl.download_album(
                10,
                only_track_ids={"2", "902"},
                prefetched_items=(album, tracks, videos),
            )
        )
        fases = [
            (ev.get("tipo_item"), ev.get("posicao_geral"))
            for ev in recebidos
            if ev.get("evento") == "faixa_fase" and ev.get("fase") == "baixando"
        ]
        assert sorted(fases) == [("faixa", "1/2"), ("video", "2/2")]
        events.reiniciar()


def test_misto_paralelo_fora_de_ordem_banner_na_ordem_total():
    # Vídeos terminam antes das faixas em paralelo; o banner mostra
    # faixa 1, faixa 2, vídeo 3, vídeo 4 (ordem total do álbum).
    agora = [100.0]
    a = _novo(agora, escala=1000, batida=0)
    a.concorrencia = 4
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 4)
    comum = {"lancamento_tipo": "album", "lancamento_id": "1"}
    for numero, ident, nome, tipo in (
        ("01/02", "v1", "Clipe 1", "video"),
        ("02/02", "v2", "Clipe 2", "video"),
    ):
        posicao = "3/4" if ident == "v1" else "4/4"
        events.faixa_fase(
            "/v", numero, ident, nome, "baixando", posicao_geral=posicao, tipo_item=tipo, **comum
        )
        events.faixa(
            "/v", numero, ident, nome, "Artista", "concluido", posicao_geral=posicao, tipo_item=tipo, **comum
        )
    for numero, ident, nome in (("01/02", "t1", "Um"), ("02/02", "t2", "Dois")):
        posicao = "1/4" if ident == "t1" else "2/4"
        events.faixa_fase(
            "/m/A", numero, ident, nome, "baixando", posicao_geral=posicao, tipo_item="faixa", **comum
        )
        events.faixa(
            "/m/A",
            numero,
            ident,
            nome,
            "Artista",
            "concluido",
            posicao_geral=posicao,
            tipo_item="faixa",
            **comum,
        )
    # Anel já fechou (progresso real); banner drena na ordem total.
    assert a._anel_locked() == (4000, 4000)
    telas = _telas(a, agora, 8)
    assert [t.split("]")[0] + "]" for t in telas] == [
        "[01/04]",
        "[01/04]",
        "[02/04]",
        "[02/04]",
        "[03/04]",
        "[03/04]",
        "[04/04]",
        "[04/04]",
    ]
    assert telas[-1].endswith("Vídeo Pronto")
    assert all(len(t) <= 32 for t in telas)


def test_buffer_item_sem_terminal_liberado_no_fim_do_lancamento():
    agora = [100.0]
    a = _novo(agora)
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 2)
    events.faixa_fase("/m/A", 1, "t1", "Um", "baixando")
    events.faixa_fase("/m/A", 2, "t2", "Dois", "baixando")
    events.faixa("/m/A", 2, "t2", "Dois", "Artista", "concluido")
    telas = _telas(a, agora, 2)
    assert telas[0].endswith("Download") and "[01/02]" in telas[0]
    assert telas[1] == telas[0]  # faixa 2 espera a 1 (sem terminal)
    # Falha fatal: lançamento conclui sem terminal da faixa 1 e o
    # buffer libera -- a faixa 2 aparece, sem travar p/ sempre.
    events.lancamento_concluido("/m/A", False, tipo="album", titulo="Disco", artista="Artista", item_id="1")
    resto = _telas(a, agora, 2)
    assert "[02/02]" in resto[0] and resto[0].endswith("Download")
    assert resto[1].endswith("Pronta ✓")


def test_fila_buffer_link_anterior_drena_antes_do_proximo():
    agora = [100.0]
    a = _novo(agora)
    a.definir_link(1, 2, 1)
    events.lancamento_iniciado("/m/A", "album", "Disco A", "Artista", "1", 1)
    events.faixa_fase("/m/A", 1, "t1", "Um", "baixando")
    events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido")
    events.lancamento_concluido("/m/A", True, tipo="album", titulo="Disco A", artista="Artista", item_id="1")
    # Próximo link já baixa enquanto o banner drena o anterior.
    a.definir_link(2, 2, 0)
    events.lancamento_iniciado("/m/B", "album", "Disco B", "Artista", "2", 1)
    events.faixa_fase("/m/B", 1, "t9", "Nove", "baixando")
    events.faixa("/m/B", 1, "t9", "Nove", "Artista", "concluido")
    telas = _telas(a, agora, 4)
    assert telas[0].startswith("Fila 1/2 · [01/01]") and telas[0].endswith("Download")
    assert telas[1].startswith("Fila 1/2 · [01/01]") and telas[1].endswith("Pronta ✓")
    assert telas[2].startswith("Fila 2/2 · [01/01]") and telas[2].endswith("Download")
    assert telas[3].startswith("Fila 2/2 · [01/01]") and telas[3].endswith("Pronta ✓")
    assert all(len(t) <= 32 for t in telas)


def test_anel_avanca_enquanto_banner_no_item_anterior():
    # Heartbeat/anel pelo progresso real: faixa 2 pronta em paralelo
    # conta no anel mesmo com o banner ainda no bloco da faixa 1.
    agora = [100.0]
    a = _novo(agora, escala=1000, batida=0)
    a.concorrencia = 2
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 2)
    events.faixa_fase("/m/A", 1, "t1", "Um", "baixando")
    events.faixa_fase("/m/A", 2, "t2", "Dois", "baixando")
    events.faixa("/m/A", 2, "t2", "Dois", "Artista", "concluido")
    assert a.titulo().startswith("[01/02]")
    feito, total = a._anel_locked()
    assert total == 2000 and feito >= 1000  # 1 pronta + parcial da 1


def test_timing_1s_por_tela_sem_pular_e_anel_avancando():
    # Download paralelo termina tudo de uma vez; o banner mostra
    # cada tela por 1s (chamadas do laço a cada 0,5s não pulam
    # etapa) e o anel/heartbeat avança durante a exibição, sem
    # travar download nem resumo.
    agora = [100.0]
    a = _novo(agora, escala=1000)  # batida padrão ligada
    a.concorrencia = 2
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 2)
    for numero, nome in ((1, "Um"), (2, "Dois")):
        events.faixa_fase("/m/A", numero, f"t{numero}", nome, "baixando")
        events.faixa_fase("/m/A", numero, f"t{numero}", nome, "tags")
        events.faixa("/m/A", numero, f"t{numero}", nome, "Artista", "concluido")
    assert atalho.TELA_ETAPA_S == 1.0
    vistas = []
    aneis = []
    for _ in range(12):  # 12 chamadas de 0,5s = 6 telas de 1s
        vistas.append(a.titulo())
        aneis.append(a._anel_locked()[0])
        agora[0] += 0.5
    # Cada tela aparece em 2 chamadas seguidas (1s), nenhuma pula.
    assert vistas[::2] == [
        "[01/02] Um - Download",
        "[01/02] Um - Tags",
        "[01/02] Um - Pronta ✓",
        "[02/02] Dois - Download",
        "[02/02] Dois - Tags",
        "[02/02] Dois - Pronta ✓",
    ]
    assert vistas[1::2] == vistas[::2]
    # Anel já no total real e nunca andando p/ trás durante a espera
    # de exibição (heartbeat não congela com o banner).
    assert aneis[-1] == 2000
    assert aneis == sorted(aneis)


def test_registro_ordem_antes_do_pool_video_espera_faixa_preparando():
    # Devin #173: mix faixa 1 ainda buscando capa (sem etapa) e vídeo
    # 2 já em Download -- banner não mostra 02 antes do bloco da 01.
    agora = [100.0]
    a = _novo(agora)
    a.concorrencia = 4
    events.lancamento_iniciado("/m/M", "mix", "Mix", "", "9", 2)
    events.registrar_itens(
        "/m/M",
        "mix",
        "9",
        [
            {"numero": "01/02", "id": "t1", "titulo": "Um", "posicao_geral": "01/02", "tipo_item": "faixa"},
            {
                "numero": "02/02",
                "id": "v2",
                "titulo": "Clipe",
                "posicao_geral": "02/02",
                "tipo_item": "video",
            },
        ],
    )
    comum = {"lancamento_tipo": "mix", "lancamento_id": "9"}
    events.faixa_fase(
        "/v", "02/02", "v2", "Clipe", "baixando", posicao_geral="02/02", tipo_item="video", **comum
    )
    events.faixa(
        "/v",
        "02/02",
        "v2",
        "Clipe",
        "Artista",
        "concluido",
        posicao_geral="02/02",
        tipo_item="video",
        **comum,
    )
    # Faixa 1 sem etapa ainda: nada do vídeo aparece, nem na rotação
    # de espera (detalhe/última pronta) ao longo do tempo.
    for _ in range(8):
        titulo = a.titulo()
        assert "02/02" not in titulo and "Clipe" not in titulo and "✓" not in titulo
        agora[0] += atalho.ROTACAO_S
    # Faixa 1 entra e termina: bloco dela, depois o do vídeo.
    events.faixa_fase(
        "/m/M", "01/02", "t1", "Um", "baixando", posicao_geral="01/02", tipo_item="faixa", **comum
    )
    events.faixa(
        "/m/M", "01/02", "t1", "Um", "Artista", "concluido", posicao_geral="01/02", tipo_item="faixa", **comum
    )
    telas = _telas(a, agora, 4)
    assert [t.split("]")[0] + "]" for t in telas] == ["[01/02]", "[01/02]", "[02/02]", "[02/02]"]
    assert telas[-1].endswith("Vídeo Pronto")
