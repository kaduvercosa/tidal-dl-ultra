"""Renderer e pasta do ultra-core #137 no tidal.

Contrato aprovado: 1 branco entre o ``Concluído`` do Booklet e o
primeiro ``Baixando``, nenhum branco entre blocos de faixa, painel
com 1 branco antes/depois, download paralelo sem ordenação/fila de
exibição (sai à medida que acontece, coerência só da mesma faixa),
``tags`` ordenado por álbum pelo ``EmissorOrdenado`` e pasta padrão
com formato + qualidade real (``[FLAC 24/48]``; misto lista as
distintas sem prometer a maior). Núcleo antigo cai na ponte.
"""

import asyncio

import pytest

from tidal_dl import ui
from tidal_dl.tags import qualidade as qualidade_mod
from tidal_dl.tags.qualidade import (
    QualidadeReal,
    agregar_qualidades,
    agregar_qualidades_de_arquivos,
    qualidade_de_arquivo,
    valores_template_agregado,
    valores_template_faixa,
)

pytestmark = pytest.mark.unit

# Núcleo publicado antigo (ex.: workflow Python novo, que instala do
# PyPI p/ provar wheel): renderer/emissor não existem e vale a ponte;
# pasta/ponte continuam testadas nos dois.
sem_renderer = pytest.mark.skipif(not ui.TEM_RENDERER, reason="núcleo antigo: ponte local")


@sem_renderer
def test_renderer_presente_e_painel_um_branco(capsys):
    assert ui.renderer is not None
    ui.emitir_blocos(
        ui.bloco_painel(["╭─ X ─╮", "╰─╯"]),
        ui.bloco_secao(["seção"]),
        ui.bloco_painel(["╭─ Y ─╮", "╰─╯"]),
    )
    linhas = capsys.readouterr().out.splitlines()
    # Painel: 1 branco antes e 1 depois; nenhum branco duplo.
    assert linhas[0] == "" and linhas[1].startswith("╭─ X")
    assert linhas[3] == "" and linhas[4] == "seção"
    assert linhas[5] == "" and linhas[6].startswith("╭─ Y")
    assert linhas[8] == ""
    assert not any(a == "" and b == "" for a, b in zip(linhas, linhas[1:], strict=False))


@sem_renderer
def test_booklet_um_branco_e_paralelo_sem_ordenar(capsys):
    ui.step("Gerando booklet...")
    ui.ok("└─ Concluído: Alb - Tracklist.txt")

    async def main():
        largada = asyncio.Event()

        async def tarefa(indice, titulo, primeiro):
            with ui.bloco_faixa(indice, paralelo=True, titulo=titulo) as faixa:
                if not primeiro:
                    await largada.wait()
                faixa.baixando(f"Baixando: {titulo}")
                if primeiro:
                    largada.set()
                    await asyncio.sleep(0.05)
                faixa.concluir(titulo, sucesso=True)

        await asyncio.gather(
            tarefa("01/02", "Um", False),
            tarefa("02/02", "Dois", True),
        )

    asyncio.run(main())
    linhas = capsys.readouterr().out.splitlines()
    booklet = next(i for i, linha in enumerate(linhas) if "Tracklist" in linha)
    # Exatamente 1 branco Booklet -> primeiro Baixando.
    assert linhas[booklet + 1] == ""
    assert "Baixando: Dois" in linhas[booklet + 2]
    # Paralelo sem ordenação: Dois larga antes, Um conclui antes;
    # nenhum branco entre blocos e Baixando nunca depois do
    # Concluído da mesma faixa.
    ordem = [linha for linha in linhas if "Baixando:" in linha or "Concluído:" in linha]
    assert "Dois" in ordem[1] and "Um" in ordem[2]
    assert "Concluído: Um" in ordem[3] and "Concluído: Dois" in ordem[4]
    assert not any(a == "" and b == "" for a, b in zip(linhas, linhas[1:], strict=False))
    for titulo in ("Um", "Dois"):
        baixando = next(i for i, linha in enumerate(linhas) if f"Baixando: {titulo}" in linha)
        concluido = next(i for i, linha in enumerate(linhas) if f"Concluído: {titulo}" in linha)
        assert baixando < concluido


@sem_renderer
def test_emissor_ordenado_e_so_do_tags():
    emitidos = []
    emissor = ui.emissor_ordenado(
        [("album-a", "painel-a", ["a1", "a2"]), ("album-b", "painel-b", ["b1"])],
        emitir=emitidos.append,
    )
    assert emissor is not None
    emissor.concluir("a2", "bloco-a2")
    emissor.concluir("b1", "bloco-b1")
    assert emitidos == []  # bufferiza até o predecessor sair
    emissor.concluir("a1", "bloco-a1")
    emissor.finalizar()
    assert emitidos == ["painel-a", "bloco-a1", "bloco-a2", "painel-b", "bloco-b1"]


def test_pasta_uniforme_mista_e_desconhecida():
    faixa = valores_template_faixa(QualidadeReal(formato="FLAC", bits=24, taxa_hz=48000))
    assert faixa["quality_tag"] == "FLAC 24/48"
    assert faixa["format"] == "FLAC" and faixa["bit_depth"] == 24 and faixa["sampling_rate"] == 48

    misto = agregar_qualidades(
        [
            QualidadeReal(formato="FLAC", bits=24, taxa_hz=96000),
            QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100),
        ]
    )
    valores = valores_template_agregado(misto)
    assert valores["quality_tag"] == "FLAC 24/96 · 16/44.1"
    assert valores["format"] == "FLAC"
    # Misto não promete número único nem a maior faixa.
    assert valores["bit_depth"] == "" and valores["sampling_rate"] == ""
    assert valores["quality"] == "MIXED"
    arvore = misto.linhas_arvore()
    assert len(arvore) == 2 and "1 faixa" in arvore[0] and "1 faixa" in arvore[1]

    desconhecida = valores_template_faixa(QualidadeReal())
    assert desconhecida["quality_tag"] == "" and desconhecida["format"] == ""


def test_agregar_de_arquivos_sonda_cada_um():
    sondados = []
    qualidades = {
        "a.flac": QualidadeReal(formato="FLAC", bits=24, taxa_hz=48000),
        "b.flac": QualidadeReal(formato="FLAC", bits=24, taxa_hz=48000),
    }

    def sondar(caminho):
        sondados.append(caminho)
        return qualidades[caminho]

    agregado = agregar_qualidades_de_arquivos(["a.flac", "b.flac"], sondar=sondar)
    assert sondados == ["a.flac", "b.flac"]
    assert agregado.uniforme
    assert valores_template_agregado(agregado)["quality_tag"] == "FLAC 24/48"


def test_ponte_sem_renderer(monkeypatch):
    monkeypatch.setattr(ui, "TEM_RENDERER", False)
    monkeypatch.setattr(ui, "renderer", None)
    assert ui.bloco_painel(["x"]) == ["x"]
    assert ui.bloco_secao(["y"]) == ["y"]
    assert ui.emissor_ordenado([], emitir=lambda bloco: None) is None


def test_atmos_uniforme_sem_atmos_e_misto(monkeypatch):
    """[ATMOS] só com Atmos real sondado; misto lista ambos reais."""
    uniforme = agregar_qualidades([QualidadeReal(atmos=True), QualidadeReal(atmos=True)])
    assert valores_template_agregado(uniforme)["quality_tag"] == "ATMOS"

    sem_atmos = agregar_qualidades([QualidadeReal(formato="FLAC", bits=24, taxa_hz=48000)])
    assert valores_template_agregado(sem_atmos)["quality_tag"] == "FLAC 24/48"

    misto = agregar_qualidades(
        [QualidadeReal(atmos=True), QualidadeReal(formato="FLAC", bits=24, taxa_hz=48000)]
    )
    valores = valores_template_agregado(misto)
    assert valores["quality_tag"] == "FLAC 24/48 · ATMOS"
    assert valores["quality"] == "MIXED" and valores["format"] == ""

    # Arquivo EAC3 sem evidência gravada: EAC3, nunca Atmos deduzido.
    monkeypatch.setattr(
        qualidade_mod,
        "sondar_qualidade",
        lambda caminho: QualidadeReal(formato="EAC3", bitrate_kbps=768),
    )
    assert qualidade_de_arquivo("a.m4a", {"COMMENT": ["Fonte: Tidal"]}).formato == "EAC3"
    # EAC3 com a evidência da entrega no COMMENT: Atmos de verdade.
    provado = qualidade_de_arquivo("a.m4a", {"COMMENT": ["Fonte: Tidal\nQualidade: Dolby Atmos"]})
    assert provado.atmos
    # COMMENT Atmos num FLAC não prova nada: vale o probe real.
    monkeypatch.setattr(
        qualidade_mod,
        "sondar_qualidade",
        lambda caminho: QualidadeReal(formato="FLAC", bits=24, taxa_hz=48000),
    )
    flac = qualidade_de_arquivo("a.flac", {"COMMENT": ["Qualidade: Dolby Atmos"]})
    assert not flac.atmos and flac.formato == "FLAC"
