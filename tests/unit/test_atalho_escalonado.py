"""Progresso escalonado do Atalho (aprovado 2026-12-25): nome + etapa.

Matriz: sequencial/paralelo, faixa/álbum/playlist/vídeo/misto, já
existia, letra sincronizada/não sincronizada/sem letra/tradução com
provedor real numa tela só, falha, espera, fila/retry/delegado e
100+ faixas. Toda tela ≤32, nome cortando no meio com …, etapa
inteira; intermediária atrasada coalesce, Pronta/Falha nunca são
descartadas.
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


def test_paralelo_eventos_reais_intercalados_sem_agregado():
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
    telas = _telas(a, agora, 7)
    assert [t.split("]")[0] + "]" for t in telas] == [
        "[01/10]",
        "[02/10]",
        "[03/10]",
        "[01/10]",
        "[04/10]",
        "[02/10]",
        "[01/10]",
    ]
    assert telas[-1].endswith("Pronta ✓")
    assert not any("baixando" in t or "%" in t for t in telas)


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
    telas = _telas(a, agora, 3)
    assert telas[0].startswith("[02/10]") and telas[0].endswith("Tags")
    assert telas[1].startswith("[04/10]") and telas[1].endswith("Download")
    assert telas[2].startswith("[04/10]")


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
    # Aviso da falha preempta; depois as telas terminais aparecem.
    assert a.titulo().startswith("⚠ 02 falhou")
    agora[0] += atalho.AVISO_S + 1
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


def test_coalesce_intermediaria_atrasada_mas_nao_terminal():
    agora = [100.0]
    a = _novo(agora)
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 10)
    _sequencia("/m/A", 1, "Um")
    events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido")
    assert a.titulo().endswith("Download")  # primeira tela sai
    agora[0] += atalho.ATRASO_TELA_S + 10  # resto da fila atrasou
    telas = _telas(a, agora, 3)
    # Intermediárias velhas coalescem p/ a mais recente (Tags);
    # Pronta nunca é descartada.
    assert telas[0].endswith("Tags")
    assert telas[1].endswith("Pronta ✓")


def test_backlog_paralelo_coalesce_mantendo_terminais():
    agora = [100.0]
    a = _novo(agora)
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 30)
    for numero in range(1, 16):
        _sequencia("/m/A", numero, f"Musica {numero}")
        events.faixa("/m/A", numero, f"t{numero}", f"Musica {numero}", "Artista", "concluido")
    # Backlog coalescido: terminais todos presentes na fila.
    terminais = [t for t in a._telas_etapa if t.terminal]
    assert len(terminais) == 15
    assert len(a._telas_etapa) < 15 * 6
    telas = _telas(a, agora, len(a._telas_etapa))
    assert sum(t.endswith("Pronta ✓") for t in telas) == 15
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
    telas = _telas(a, agora, 3)
    assert telas[0].endswith("Sincronizada") and " - sincronizada" not in telas[0]
    assert telas[1].endswith("Musixmatch - não sincronizada")
    assert telas[2].endswith("Sem letra") and "LRCLIB" not in telas[2]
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


def test_paralelo_provedores_reais_intercalados():
    agora = [100.0]
    a = _novo(agora)
    a.concorrencia = 4
    events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 10)
    events.faixa_fase("/m/A", 1, "t1", "Musica 1", "letra_sync", "LrcRed")
    events.faixa_fase("/m/A", 2, "t2", "Musica 2", "baixando")
    events.faixa_fase("/m/A", 2, "t2", "Musica 2", "letra_sem_sync", "Musixmatch")
    telas = _telas(a, agora, 3)
    events.faixa("/m/A", 1, "t1", "Musica 1", "Artista", "concluido")
    events.faixa("/m/A", 2, "t2", "Musica 2", "Artista", "falha", "HTTP 500")
    agora[0] += atalho.AVISO_S + 1  # aviso da falha sai da frente
    telas += _telas(a, agora, 2)
    assert telas[0].endswith("LrcRed - sincronizada")
    assert telas[1].startswith("[02/10]") and telas[1].endswith("Download")
    assert telas[2].endswith("Musixmatch - não sincronizada")
    assert telas[3].endswith("Pronta ✓") and telas[4].endswith("Falha")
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
            {},
            [("letra_sem_sync", "Musixmatch")],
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
