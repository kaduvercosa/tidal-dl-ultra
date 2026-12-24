"""Resumo do Atalho sempre ``Artista — Título`` (matriz nome longo).

Caso do Eduardo no Qobuz (faixa avulsa direta sem nome/artista no
resumo) auditado no Tidal: o resumo cortava o nome só no fim em
``NOME_MAX`` caracteres, então artista longo apagava o título inteiro
-- em faixa/álbum/playlist/vídeo, sucesso/parcial/falha/já existia,
nativo ou delegado. A correção divide o orçamento entre artista e
título com corte no meio das duas partes (como o banner de 32), e o
nome da fila (cache/item/retry/adicionar) idem no teto de 200.

Matriz capturando stdout+stderr: o resultado devolvido ao Atalho é só
o resumo total em texto puro (sem barra/log/JSON/ANSI); o banner
durante a execução continua pelo comando `progress`, fora da saída.
"""

from __future__ import annotations

import pytest

from tidal_dl import atalho, events, ui
from tidal_dl.auxiliares import fila

pytestmark = pytest.mark.unit

ARTISTA_LONGO = "Artista Com Nome Extremamente Longo Mesmo De Verdade"
TITULO_LONGO = "Título Também Bastante Longo Que Precisa Aparecer"
NOME_LONGO = f"{ARTISTA_LONGO} — {TITULO_LONGO}"


@pytest.fixture(autouse=True)
def _restaura():
    yield
    events.reiniciar()
    ui.configure(quiet=False, verbose=False, color=None)
    ui.padrao.espelho = None


def _assert_nome_legivel(texto: str) -> None:
    """Artista e título sobrevivem: separador, começos e fins das partes."""
    assert " — " in texto, texto
    assert "Artista C" in texto and "Verdade" in texto, texto
    assert "Título Ta" in texto and "Aparecer" in texto, texto
    assert "\x1b" not in texto
    assert "{" not in texto  # sem JSON no resumo do Atalho


def _sessao(
    tipo: str,
    *,
    artista: str = ARTISTA_LONGO,
    titulo: str = TITULO_LONGO,
    situacoes: tuple[str, ...] = ("concluido",),
    puladas: int = 0,
    falhas: int = 0,
    completo: bool = True,
    modo_retry: bool = False,
) -> atalho.Atalho:
    events.reiniciar()
    a = atalho.Atalho(executar=lambda comando: 0, modo_retry=modo_retry)
    events.assinar(a.ao_evento)
    pasta = "/m/Pasta"
    total = len(situacoes)
    events.lancamento_iniciado(pasta, tipo, titulo, artista, "1", total)
    for numero, situacao in enumerate(situacoes, start=1):
        events.faixa(
            pasta,
            numero,
            f"t{numero}",
            titulo,
            artista,
            situacao,
            "erro de rede" if situacao == "falha" else "",
            lancamento_tipo=tipo,
            lancamento_id="1",
        )
    events.lancamento_concluido(
        pasta,
        completo,
        tipo=tipo,
        item_id="1",
        titulo=titulo,
        artista=artista,
        resumo={
            "total": total,
            "concluidas": total - falhas,
            "puladas": puladas,
            "falhas": falhas,
            "pendentes": 0,
        },
        faixas_novas=total - puladas - falhas,
    )
    return a


# -- nome_resumo / nome_puro ---------------------------------------------------


def test_nome_resumo_divide_orcamento_entre_artista_e_titulo() -> None:
    nome = atalho.nome_resumo(ARTISTA_LONGO, TITULO_LONGO)
    _assert_nome_legivel(nome)
    assert len(nome) <= atalho.NOME_MAX
    # Nome já juntado (delegado/sem evento) divide igual, com — ou -.
    assert atalho.nome_resumo(NOME_LONGO) == nome
    _assert_nome_legivel(atalho.nome_resumo(f"{ARTISTA_LONGO} - {TITULO_LONGO}"))
    # Artista longo + título curto: título inteiro sobrevive.
    curto = atalho.nome_resumo(ARTISTA_LONGO, "Curto")
    assert curto.endswith(" — Curto") and len(curto) <= atalho.NOME_MAX
    # Título longo + artista curto: artista inteiro sobrevive.
    curto = atalho.nome_resumo("Curto", TITULO_LONGO)
    assert curto.startswith("Curto — ") and "Aparecer" in curto
    # Parte única (playlist sem criador): só ela, sem inventar artista.
    assert atalho.nome_resumo("", TITULO_LONGO).startswith("Título Também")
    assert " — " not in atalho.nome_resumo("", TITULO_LONGO)
    # Curto sai inteiro.
    assert atalho.nome_resumo("KATSEYE", "WILD") == "KATSEYE — WILD"


def test_nome_puro_da_fila_nao_perde_titulo_no_teto() -> None:
    nome = fila.nome_puro("A" * 250 + " — " + "B" * 250)
    assert len(nome) <= 200 and " — " in nome
    assert nome.startswith("A") and nome.endswith("B")
    rotulo = fila.rotulo_com_nome("https://tidal.com/track/1", "A" * 250 + " — " + "B" * 250)
    assert " — " in rotulo and rotulo.endswith("B")
    # Nome vindo da API (adicionar): artista enorme não apaga o título.
    da_api = fila._nome_da_resposta("track", {"artist": {"name": "A" * 250}, "title": "B" * 250})
    assert " — " in da_api and da_api.endswith("B")
    da_playlist = fila._nome_da_resposta("playlist", {"creator": {"name": "A" * 250}, "title": "B" * 250})
    assert " — " in da_playlist and da_playlist.endswith("B")
    # Sem criador: só o título, nunca artista inventado.
    assert fila._nome_da_resposta("playlist", {"title": "Só Título"}) == "Só Título"


# -- matriz tipo × desfecho no resumo ------------------------------------------


@pytest.mark.parametrize("tipo", ["track", "album", "playlist", "video"])
@pytest.mark.parametrize(
    ("situacoes", "puladas", "falhas", "completo", "trecho"),
    [
        (("concluido",), 0, 0, True, "1 nova"),
        (("pulada",), 1, 0, True, "1 pulada"),  # já existia
        (("concluido", "falha"), 0, 1, False, "1 falha"),  # parcial
        (("falha",), 0, 1, False, "1 falha"),
    ],
)
def test_resumo_nome_longo_em_todo_tipo_e_desfecho(
    tipo, situacoes, puladas, falhas, completo, trecho
) -> None:
    a = _sessao(tipo, situacoes=situacoes, puladas=puladas, falhas=falhas, completo=completo)
    texto, dados = a.resumo(ok=completo)
    events.desassinar(a.ao_evento)
    _assert_nome_legivel(texto)
    if tipo == "video":  # vídeo conta como vídeo, nunca faixa nova/pulada
        trecho = {"1 nova": "1 novo", "1 pulada": "1 pulado"}.get(trecho, trecho)
    assert trecho in texto
    # JSON interno (delegado udl/fila) leva o nome inteiro, sem corte.
    assert dados["itens"][0]["nome"] == NOME_LONGO


@pytest.mark.parametrize("tipo", ["track", "album", "playlist", "video"])
def test_resumo_ja_existia_modo_retry_diz_ja_estava_com_nome(tipo) -> None:
    a = _sessao(tipo, situacoes=("pulada",), puladas=1, modo_retry=True)
    texto, _dados = a.resumo(ok=True)
    events.desassinar(a.ao_evento)
    _assert_nome_legivel(texto)
    assert "já estava" in texto


def test_resumo_playlist_sem_criador_mostra_titulo_sem_inventar() -> None:
    a = _sessao("playlist", artista="", titulo=TITULO_LONGO)
    texto, _dados = a.resumo(ok=True)
    events.desassinar(a.ao_evento)
    assert "Título Também" in texto and "Aparecer" in texto
    assert "[ PLAYLIST ]" in texto


def test_resumo_delegado_sem_evento_e_link_falho_com_nome_longo() -> None:
    a = atalho.Atalho(executar=lambda comando: 0)
    a.registrar_delegado(
        "qobuz",
        "https://qobuz.com/album/1",
        {
            "ok": True,
            "itens": [
                {
                    "tipo": "Álbum",
                    "nome": NOME_LONGO,
                    "novas": 0,
                    "puladas": 1,
                    "prontas": 1,
                    "total": 1,
                    "falhas": 0,
                    "ok": True,
                }
            ],
        },
        True,
    )
    texto, _dados = a.resumo(ok=True)
    _assert_nome_legivel(texto)
    assert "[ QOBUZ · ÁLBUM ]" in texto and "1 pulada" in texto

    b = atalho.Atalho(executar=lambda comando: 0)
    b.registrar_falha_sem_evento(NOME_LONGO, "falha de rede")
    texto, _dados = b.resumo(ok=False)
    _assert_nome_legivel(texto)

    c = atalho.Atalho(executar=lambda comando: 0)
    c.definir_link(1, 1, 0, nome=NOME_LONGO)
    c.registrar_link_falho("https://tidal.com/track/1", "tidal", nome=NOME_LONGO, motivo="falha de rede")
    texto, _dados = c.resumo(ok=False)
    _assert_nome_legivel(texto)
    assert "[ LINKS QUE FALHARAM ]" in texto


def test_resumo_faixa_que_falhou_titulo_longo_corta_no_meio() -> None:
    a = _sessao(
        "album",
        artista="Artista",
        titulo="Disco",
        situacoes=("falha",),
        falhas=1,
        completo=False,
    )
    # A faixa que falhou tem o título longo dela.
    events.faixa("/m/Pasta", 2, "t2", TITULO_LONGO, "Artista", "falha", "erro")
    texto, _dados = a.resumo(ok=False)
    events.desassinar(a.ao_evento)
    linhas = [linha for linha in texto.splitlines() if "falhou:" in linha]
    assert any("Título" in linha and "Aparecer" in linha for linha in linhas), linhas


def test_faixa_avulsa_direta_sucesso_mostra_artista_e_titulo(capsys) -> None:
    """Foto do Eduardo: `dl --atalho` direto terminava só com
    ``[ FAIXA ] ✓ 1 faixa``, sem ``The Kid LAROI — SLEEP`` no resumo."""
    a = _sessao("track", artista="The Kid LAROI", titulo="SLEEP")
    a.finalizar(True)
    events.desassinar(a.ao_evento)
    capturado = capsys.readouterr()
    saida = capturado.out + capturado.err
    assert "[ FAIXA ]" in saida
    assert "✓ 1 faixa" in saida
    assert "The Kid LAROI — SLEEP" in saida
    assert "\x1b" not in saida and "{" not in saida


@pytest.mark.parametrize("tipo", ["track", "album"])
def test_pasta_renomeada_pela_qualidade_real_nao_duplica_o_item(tipo) -> None:
    """Iniciado/faixas na pasta provisória `[FLAC]`, concluído na final
    `[FLAC 24／96]`: é o mesmo lançamento, um bloco só, contagem uma vez."""
    events.reiniciar()
    a = atalho.Atalho(executar=lambda comando: 0)
    events.assinar(a.ao_evento)
    provisoria = "/m/The Kid LAROI - SLEEP - Single (2024) [FLAC]"
    final = "/m/The Kid LAROI - SLEEP - Single (2024) [FLAC 24／96]"
    events.lancamento_iniciado(provisoria, tipo, "SLEEP", "The Kid LAROI", "1", 1)
    events.faixa(
        provisoria,
        1,
        "t1",
        "SLEEP",
        "The Kid LAROI",
        "concluido",
        lancamento_tipo=tipo,
        lancamento_id="1",
    )
    events.lancamento_concluido(
        final,
        True,
        tipo=tipo,
        item_id="1",
        titulo="SLEEP",
        artista="The Kid LAROI",
        resumo={"total": 1, "concluidas": 1, "puladas": 0, "falhas": 0, "pendentes": 0},
        faixas_novas=1,
    )
    texto, dados = a.resumo(ok=True)
    events.desassinar(a.ao_evento)
    assert texto.count("The Kid LAROI — SLEEP") == 1, texto
    assert "Concluído · 1 faixa" in texto and "1 nova" in texto
    assert len(dados["itens"]) == 1 and dados["novas"] == 1


# -- stdout+stderr: só o resumo, banner fora da saída ---------------------------


def test_finalizar_devolve_so_resumo_texto_puro(capsys) -> None:
    comandos: list[str] = []
    events.reiniciar()
    a = atalho.Atalho(executar=lambda comando: comandos.append(comando) or 0)
    events.assinar(a.ao_evento)
    a.iniciar()
    try:
        events.lancamento_iniciado("/m/Pasta", "track", TITULO_LONGO, ARTISTA_LONGO, "1", 1)
        events.faixa("/m/Pasta", 1, "t1", TITULO_LONGO, ARTISTA_LONGO, "pulada")
        events.lancamento_concluido(
            "/m/Pasta",
            True,
            tipo="track",
            titulo=TITULO_LONGO,
            artista=ARTISTA_LONGO,
            resumo={"total": 1, "concluidas": 1, "puladas": 1, "falhas": 0, "pendentes": 0},
            faixas_novas=0,
        )
        a.finalizar(True)
    finally:
        a.parar()
        events.desassinar(a.ao_evento)
    capturado = capsys.readouterr()
    saida = capturado.out + capturado.err
    _assert_nome_legivel(saida)
    assert "1 pulada" in saida
    assert "%|" not in saida and "progress" not in saida  # sem barra/banner na saída
    assert comandos and comandos[-1] == "progress --done"  # banner intacto, fora do stdout


# -- retry da fila (terminal/Atalho) com nome longo -----------------------------


def test_resumo_retry_texto_nome_longo_ja_estava(tmp_path) -> None:
    f = fila.Fila(str(tmp_path / "fila"))
    f.adicionar("https://tidal.com/track/1")
    item = f.reivindicar()
    assert item is not None
    f.falhar(item, "parcial")
    falho = f.falhos()[-1]
    resultado = fila.Resultado(links=1, concluidos=[falho], codigo=0)
    detalhe = {
        "nome": "A" * 250 + " — " + "B" * 250,
        "novas": 0,
        "ja_estavam": 1,
        "prontas": 1,
        "total": 1,
        "falhas": 0,
        "faltaram": [],
    }
    texto = fila.resumo_retry_texto(resultado, f, {id(falho): detalhe})
    assert " — " in texto and texto.splitlines()[2].endswith("B")
    assert "1 já estava" in texto
    assert "\x1b" not in texto and "{" not in texto


# -- vídeo: dedup, contagem e rótulo (foto do Eduardo) -------------------------


def _video_direto(situacao: str, *, modo_retry: bool = False) -> atalho.Atalho:
    """Fluxo real do vídeo direto: iniciado no arquivo SEM extensão,
    faixa na pasta de vídeo, concluído no arquivo .mp4."""
    events.reiniciar()
    a = atalho.Atalho(executar=lambda comando: 0, modo_retry=modo_retry)
    events.assinar(a.ao_evento)
    raiz = "/m/TIDAL Vídeos"
    arquivo = f"{raiz}/Teyana Taylor - Request (2025) [TIDAL ID 42]"
    events.lancamento_iniciado(arquivo, "video", "Request", "Teyana Taylor", "42", 1)
    events.faixa(
        raiz,
        "01/01",
        "42",
        "Request",
        "Teyana Taylor",
        situacao,
        "já existe" if situacao == "pulada" else "",
        lancamento_tipo="video",
        lancamento_id="42",
    )
    puladas = 1 if situacao == "pulada" else 0
    falhas = 1 if situacao == "falha" else 0
    events.lancamento_concluido(
        arquivo + ".mp4",
        situacao != "falha",
        tipo="video",
        item_id="42",
        titulo="Request",
        artista="Teyana Taylor",
        resumo={
            "total": 1,
            "concluidas": 1 - falhas,
            "puladas": puladas,
            "falhas": falhas,
            "pendentes": 0,
        },
        faixas_novas=1 - puladas - falhas,
    )
    return a


@pytest.mark.parametrize(
    ("situacao", "trechos"),
    [
        ("concluido", ["Concluído · 1 vídeo", "1 novo", "[ VÍDEO ]"]),
        ("pulada", ["Concluído · 1 vídeo", "1 pulado", "[ VÍDEO ]"]),
        ("falha", ["1 falha", "[ VÍDEO ]"]),
    ],
)
def test_video_direto_um_so_conta_como_video(capsys, situacao, trechos) -> None:
    """Foto: mesmo vídeo duas vezes, `2 faixas · 2 novas`, `[ VÍDEOS ]`."""
    a = _video_direto(situacao)
    a.finalizar(situacao != "falha")
    events.desassinar(a.ao_evento)
    capturado = capsys.readouterr()
    saida = capturado.out + capturado.err
    assert saida.count("Teyana Taylor — Request") == 1, saida
    for trecho in trechos:
        assert trecho in saida, saida
    assert "2 faixas" not in saida and "faixa" not in saida.splitlines()[0]
    assert "\x1b" not in saida and "{" not in saida


def test_video_direto_retry_ja_estava_e_delegado_video() -> None:
    a = _video_direto("pulada", modo_retry=True)
    texto, dados = a.resumo(ok=True)
    events.desassinar(a.ao_evento)
    assert "Retry · 1/1 vídeos" in texto and "1 já estava" in texto
    assert len(dados["itens"]) == 1 and dados["itens"][0]["tipo"] == "Vídeo"

    b = atalho.Atalho(executar=lambda comando: 0)
    b.registrar_delegado(
        "tidal",
        "https://tidal.com/video/42",
        {
            "ok": True,
            "itens": [
                {
                    "tipo": "Vídeo",
                    "nome": "Teyana Taylor — Request",
                    "novas": 1,
                    "puladas": 0,
                    "prontas": 1,
                    "total": 1,
                    "falhas": 0,
                    "ok": True,
                }
            ],
        },
        True,
    )
    texto, _dados = b.resumo(ok=True)
    assert texto.count("Teyana Taylor — Request") == 1
    assert "Concluído · 1 vídeo" in texto and "1 novo" in texto
    assert "[ TIDAL · VÍDEO ]" in texto


def test_album_com_videos_e_playlist_videos_sem_fantasma() -> None:
    """Vídeo do álbum grava na raiz de vídeo; o da playlist, na pasta
    dela: nenhum vira lançamento fantasma duplicando a contagem."""
    events.reiniciar()
    a = atalho.Atalho(executar=lambda comando: 0)
    events.assinar(a.ao_evento)
    events.lancamento_iniciado("/m/Artista - Disco [FLAC]", "album", "Disco", "Artista", "7", 3)
    events.faixa(
        "/m/Artista - Disco [FLAC]",
        1,
        "t1",
        "Um",
        "Artista",
        "concluido",
        lancamento_tipo="album",
        lancamento_id="7",
    )
    events.faixa(
        "/m/TIDAL Vídeos/Albums/Artista - Disco (2024)",
        "01/01",
        "v1",
        "Clipe",
        "Artista",
        "concluido",
        lancamento_tipo="album",
        lancamento_id="7",
    )
    events.lancamento_concluido(
        "/m/Artista - Disco [FLAC 24／96]",
        True,
        tipo="album",
        item_id="7",
        titulo="Disco",
        artista="Artista",
        resumo={"total": 2, "concluidas": 2, "puladas": 0, "falhas": 0, "pendentes": 0},
        faixas_novas=2,
    )
    events.lancamento_iniciado(
        "/m/TIDAL Vídeos/Playlists/Favoritas", "playlist", "Favoritas", "", "uuid-1", 1
    )
    events.faixa(
        "/m/TIDAL Vídeos/Playlists/Favoritas",
        "01/01",
        "v2",
        "Clipe Dois",
        "Outra",
        "concluido",
        lancamento_tipo="playlist",
        lancamento_id="uuid-1",
    )
    events.lancamento_concluido(
        "/m/TIDAL Vídeos/Playlists/Favoritas",
        True,
        tipo="playlist",
        item_id="uuid-1",
        titulo="Favoritas",
        artista="",
        resumo={"total": 1, "concluidas": 1, "puladas": 0, "falhas": 0, "pendentes": 0},
        faixas_novas=1,
    )
    texto, dados = a.resumo(ok=True)
    events.desassinar(a.ao_evento)
    assert len(dados["itens"]) == 2, texto
    assert texto.count("Artista — Disco") == 1 and "Favoritas" in texto
    assert "Concluído · 3 faixas" in texto and "3 novas" in texto


def test_faixa_e_video_mesmo_id_nao_se_misturam() -> None:
    events.reiniciar()
    a = atalho.Atalho(executar=lambda comando: 0)
    events.assinar(a.ao_evento)
    events.lancamento_iniciado("/m/Artista - Song", "track", "Song", "Artista", "42", 1)
    events.faixa(
        "/m/Artista - Song",
        1,
        "42",
        "Song",
        "Artista",
        "concluido",
        lancamento_tipo="track",
        lancamento_id="42",
    )
    events.lancamento_concluido(
        "/m/Artista - Song",
        True,
        tipo="track",
        item_id="42",
        titulo="Song",
        artista="Artista",
        resumo={"total": 1, "concluidas": 1, "puladas": 0, "falhas": 0, "pendentes": 0},
        faixas_novas=1,
    )
    events.lancamento_iniciado("/m/Videos/Artista - Song", "video", "Song", "Artista", "42", 1)
    events.faixa(
        "/m/Videos",
        "01/01",
        "42",
        "Song",
        "Artista",
        "concluido",
        lancamento_tipo="video",
        lancamento_id="42",
    )
    events.lancamento_concluido(
        "/m/Videos/Artista - Song.mp4",
        True,
        tipo="video",
        item_id="42",
        titulo="Song",
        artista="Artista",
        resumo={"total": 1, "concluidas": 1, "puladas": 0, "falhas": 0, "pendentes": 0},
        faixas_novas=1,
    )
    texto, dados = a.resumo(ok=True)
    events.desassinar(a.ao_evento)
    assert [item["tipo"] for item in dados["itens"]] == ["Faixa", "Vídeo"], texto
    assert texto.count("Artista — Song") == 2  # dois conteúdos, um de cada tipo


def test_playlists_que_so_diferem_pelo_colchete_nao_fundem() -> None:
    """Devin #162: `Favoritas` e `Favoritas [FLAC]` são duas playlists."""
    events.reiniciar()
    a = atalho.Atalho(executar=lambda comando: 0)
    events.assinar(a.ao_evento)
    for titulo, total in (("Favoritas", 3), ("Favoritas [FLAC]", 5)):
        pasta = f"/m/Playlists/{titulo}"
        events.lancamento_iniciado(pasta, "playlist", titulo, "", titulo, total)
        events.lancamento_concluido(
            pasta,
            True,
            tipo="playlist",
            item_id=titulo,
            titulo=titulo,
            artista="",
            resumo={
                "total": total,
                "concluidas": total,
                "puladas": 0,
                "falhas": 0,
                "pendentes": 0,
            },
            faixas_novas=total,
        )
    texto, dados = a.resumo(ok=True)
    events.desassinar(a.ao_evento)
    assert len(dados["itens"]) == 2, texto
    assert "Concluído · 8 faixas" in texto and "8 novas" in texto


def test_slug_legado_do_qobuz_nao_fixa_como_nome(tmp_path) -> None:
    """Devin #162: slug >200 gravado pela versão antiga (corte no fim)
    continua provisório: não bloqueia consulta nem entra no cache."""
    slug = "-".join(["palavra"] * 40)
    link = f"https://www.qobuz.com/album/{slug}/123456"
    bruto = " ".join(["Palavra"] * 40)
    legado = fila._texto_puro(bruto)  # corte só no fim da versão antiga
    assert fila.nome_do_slug_qobuz(link) != legado  # corte novo é no meio
    item = fila.Item("item.json", "/tmp/item.json", link, "pendente", nome_aprendido=legado)
    assert fila._nome_aprendido(item) == ""
    f = fila.Fila(str(tmp_path / "fila"))
    assert f.nome_do_item(item).startswith("Palavra")  # só exibição, sem rede


def test_playlists_homonimas_uuid_nao_fundem_e_mesmo_album_dois_pedidos() -> None:
    events.reiniciar()
    a = atalho.Atalho(executar=lambda comando: 0)
    events.assinar(a.ao_evento)
    for uuid, total in (("uuid-a", 3), ("uuid-b", 5)):
        pasta = f"/m/Playlists/Favoritas-{uuid}"
        events.lancamento_iniciado(pasta, "playlist", "Favoritas", "", uuid, total)
        events.lancamento_concluido(
            pasta,
            True,
            tipo="playlist",
            item_id=uuid,
            titulo="Favoritas",
            artista="",
            resumo={
                "total": total,
                "concluidas": total,
                "puladas": 0,
                "falhas": 0,
                "pendentes": 0,
            },
            faixas_novas=total,
        )
    # Mesmo álbum pedido de novo (áudio, depois --so-videos): dois registros.
    for pasta, total, novas in (("/m/Artista - Disco", 10, 10), ("/m/Videos/Albums/Disco", 2, 0)):
        events.lancamento_iniciado(pasta, "album", "Disco", "Artista", "7", total)
        events.lancamento_concluido(
            pasta,
            True,
            tipo="album",
            item_id="7",
            titulo="Disco",
            artista="Artista",
            resumo={
                "total": total,
                "concluidas": total,
                "puladas": total - novas,
                "falhas": 0,
                "pendentes": 0,
            },
            faixas_novas=novas,
        )
    texto, dados = a.resumo(ok=True)
    events.desassinar(a.ao_evento)
    assert len(dados["itens"]) == 4, texto
    assert texto.count("Favoritas") == 2
    assert "Concluído · 20 faixas" in texto
