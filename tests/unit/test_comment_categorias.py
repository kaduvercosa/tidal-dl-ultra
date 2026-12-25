"""COMMENT com categorias e endereço fixo (desenho aprovado 2026-12-23).

Cabeçalho de categoria só no painel, slot vazio colapsa, notas na
categoria 08 e o ``tags`` retroativo FORÇANDO a ordem canônica mesmo
só reordenando (teste exato: fora de ordem, sem valor novo, regrava
canônico; segunda execução sem mudança). Todos os caminhos: download/
re-download preservando capa/letra/Apple sem valor novo, ``tags`` pela
API e offline, ``--covers-only`` trocando 05/06 no lugar, links que
faltam em 04/05, ``lyrics`` trocando 07 com a nota em 08, fragmento
parcial preenchendo depois, vazio nunca apagando, inspect/diff
agrupados com coluna fixa. A ponte consome ``ultra_core.comentario``
do ultra-core 0.10.0 e a reserva local mínima p/ núcleo anterior sem
a API: as duas são testadas aqui (a ponte deduplica slot antes de
delegar o ordenar, divergência conhecida do 0.10.0).
"""

from __future__ import annotations

import asyncio
import re
import struct
from pathlib import Path
from types import SimpleNamespace

import mutagen.id3 as id3
import pytest
from tidal_dl.lyrics_cmd import write_lyrics
from tidal_dl.metadata import comentario_tecnico, tag_file, vocabulario_tidal
from tidal_dl.models import Album, Artist, Stream, Track
from tidal_dl.settings import TidalDLSettings
from tidal_dl.tags_cmd import _comentario_com_capa, _dicionario_da_api, cmd_tags, processar_arquivo
from ultra_core.tags import gravar_tags, ler_tags

from tidal_dl import ui
from tidal_dl.auxiliares import inspect_cmd
from tidal_dl.tags import comentario as ponte

pytestmark = pytest.mark.unit

ANSI = re.compile(r"\x1b(?:\[[0-9;]*m|\]8;[^;\x07]*;[^\x07]*\x07)")

CANONICO = (
    "Fonte: Tidal\n"
    "Qualidade: FLAC 24-bit / 96 kHz / Estéreo\n"
    "Hi-res: Sim\n"
    "Duração: 3:20\n"
    "Tipo: Album\n"
    "Lançamento: 01/05/2024\n"
    "Trk ID: 123\n"
    "Faixa Tidal: https://tidal.com/track/123\n"
    "Álbum Tidal: https://tidal.com/album/999\n"
    "Artista Tidal: https://tidal.com/artist/7\n"
    "Faixa Apple Music: https://music.apple.com/br/song/1\n"
    "Álbum Apple Music: https://music.apple.com/br/album/2\n"
    "Capa embutida: 1.2 MiB | Solicitada: org\n"
    "Capa: Apple/iTunes\n"
    "Letra: LRCLIB (sincronizada)\n"
    "minha nota"
)


def flac_minimo(caminho):
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    return str(caminho)


def mp3_minimo(caminho):
    id3.ID3().save(str(caminho))
    return str(caminho)


def _box(tipo, payload):
    return struct.pack(">I", 8 + len(payload)) + tipo + payload


def m4a_minimo(caminho):
    caminho.write_bytes(_box(b"ftyp", b"M4A \x00\x00\x00\x00M4A mp42") + _box(b"moov", b""))
    return str(caminho)


def _album(**extra):
    base = dict(
        id=999,
        title="Álbum",
        artist=Artist(7, "Artista"),
        artists=[Artist(7, "Artista")],
        release_date="2024-05-01",
        number_of_tracks=10,
        number_of_volumes=1,
        url="https://tidal.com/album/999",
    )
    base.update(extra)
    return Album(**base)


def _track(**extra):
    base = dict(
        id=123,
        title="Faixa",
        artist=Artist(7, "Artista"),
        artists=[Artist(7, "Artista")],
        album_id=999,
        track_number=3,
        volume_number=1,
        duration=200,
        url="https://tidal.com/track/123",
    )
    base.update(extra)
    return Track(**base)


class ApiFalsa:
    async def get_track(self, track_id):
        return _track()

    async def get_album(self, album_id):
        return _album()

    async def get_album_tracks(self, album_id):
        return [_track()]


def _args(**extra):
    base = dict(
        DIR=None,
        dry_run=False,
        offline=False,
        limit=None,
        max_workers=1,
        resume=False,
        incremental=False,
        undo=None,
        undo_list=False,
        undo_force=False,
        no_undo=True,
        suggest_names=False,
        report=None,
        covers_only=False,
        tags_only=True,
        both=False,
        force_covers=False,
    )
    base.update(extra)
    return SimpleNamespace(**base)


# ---------------------------------------------------------------------------
# Ponte/reserva: montar, mesclar, ordenar, comparar
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "montar,mesclar,atualizar,ordenar,agrupar,equivalentes,precisa,forcar,valor,largura",
    [
        (
            ponte.montar_comentario,
            ponte.mesclar_comentario,
            ponte.atualizar_comentario,
            ponte.ordenar_comentario,
            ponte.agrupar_comentario,
            ponte.comentarios_equivalentes,
            ponte.precisa_canonicalizar_comentario,
            ponte.forcar_ordem_canonica_comentario,
            ponte.valor_do_slot_comentario,
            ponte.largura_rotulo_comentario,
        ),
        (
            ponte._reserva_montar,
            ponte._reserva_mesclar,
            ponte._reserva_atualizar,
            ponte._reserva_ordenar,
            ponte._reserva_agrupar,
            ponte._reserva_equivalentes,
            ponte._reserva_precisa_canonicalizar,
            ponte._reserva_forcar,
            ponte._reserva_valor_do_slot,
            ponte._reserva_largura_rotulo,
        ),
    ],
    ids=["ponte", "reserva"],
)
def test_registro_slots_colapsa_e_notas_no_fim(
    montar, mesclar, atualizar, ordenar, agrupar, equivalentes, precisa, forcar, valor, largura
):
    # Slot vazio colapsa (sem Máx./placeholder), cabeçalho não vai na tag.
    montado = montar(
        {"fonte": "Tidal", "qualidade": "FLAC 16-bit", "hi_res": "Não", "letra": "LRCLIB"},
        servico="Tidal",
        notas="minha nota",
    )
    assert montado == "Fonte: Tidal\nQualidade: FLAC 16-bit\nHi-res: Não\nLetra: LRCLIB\nminha nota"
    assert "01 ORIGEM" not in montado and "—" not in montado
    assert largura("Tidal") == 17  # maior rótulo canônico, coluna fixa

    # Troca no slot, sem valor novo mantém, vazio nunca apaga, nota em 08.
    atualizado = atualizar(CANONICO, servico="Tidal", letra="Genius", capa="", faixa_apple=None)
    linhas = atualizado.splitlines()
    assert linhas[-2] == "Letra: Genius" and linhas[-1] == "minha nota"
    assert "Capa: Apple/iTunes" in linhas
    assert "Faixa Apple Music: https://music.apple.com/br/song/1" in linhas

    # Fragmento parcial preenche depois: caminho completo sem capa/
    # letra novos mantém os slots do fragmento, cada um no endereço.
    fragmento = "Capa: Tidal\nLetra: LRCLIB"
    sem_capa_letra = "\n".join(
        linha for linha in CANONICO.splitlines() if not linha.startswith(("Capa", "Letra:"))
    )
    completo = mesclar(fragmento, sem_capa_letra, servico="Tidal")
    assert completo == CANONICO.replace(
        "Capa embutida: 1.2 MiB | Solicitada: org\nCapa: Apple/iTunes\nLetra: LRCLIB (sincronizada)",
        "Capa: Tidal\nLetra: LRCLIB",
    )

    # Legado pelo slot, texto preservado até reescrever; duplicata fica a 1ª.
    legado = "Letra: LRCLIB\nminha nota\nCover: 3000x3000\nÁlbum na Apple Music: https://music.apple.com/br/album/2\nFonte: Tidal\nFonte: Qobuz"
    assert ordenar(legado) == (
        "Fonte: Tidal\n"
        "Álbum na Apple Music: https://music.apple.com/br/album/2\n"
        "Cover: 3000x3000\n"
        "Letra: LRCLIB\n"
        "minha nota"
    )
    assert valor(legado, "capa_embutida") == "3000x3000"
    assert valor(legado, "album_apple") == "https://music.apple.com/br/album/2"

    # Só reordenar não é diff por slot, mas precisa canonicalizar (tags).
    fora = "\n".join(reversed(CANONICO.splitlines()[:-1])) + "\nminha nota"
    assert equivalentes(CANONICO, fora)
    assert precisa(fora) and not precisa(CANONICO)
    assert forcar(fora) == CANONICO
    assert forcar(forcar(fora)) == CANONICO  # idempotente

    # Agrupar p/ painel: cabeçalhos 01..08, slot vazio fora.
    grupos = agrupar(CANONICO)
    assert [grupo.cabecalho for grupo in grupos] == [
        "01 ORIGEM",
        "02 QUALIDADE",
        "03 FAIXA",
        "04 LINKS DO SERVIÇO",
        "05 LINKS EXTERNOS",
        "06 CAPA",
        "07 LETRA",
        "08 NOTAS",
    ]


def test_ordenar_duplicata_pipe_e_lista():
    # Legado MP3 em pipe continua em pipe, duplicata fica a primeira;
    # COMMENT em lista de valores também deduplica pelo slot.
    assert ponte.ordenar_comentario("Letra: LRCLIB | Fonte: Tidal | Fonte: Qobuz") == (
        "Fonte: Tidal | Letra: LRCLIB"
    )
    assert ponte.ordenar_comentario(["Letra: LRCLIB", "Fonte: Tidal", "Fonte: Qobuz"]) == (
        "Fonte: Tidal\nLetra: LRCLIB"
    )


def test_album_apple_novo_sem_faixa_nova_descarta_faixa_antiga():
    novo = ponte.atualizar_comentario(
        CANONICO, servico="Tidal", album_apple="https://music.apple.com/br/album/3"
    )
    assert "Faixa Apple Music" not in novo
    assert "Álbum Apple Music: https://music.apple.com/br/album/3" in novo


# ---------------------------------------------------------------------------
# Download e re-download
# ---------------------------------------------------------------------------


def test_comentario_tecnico_monta_nos_slots():
    stream = Stream(track_id=123, quality="HI_RES_LOSSLESS", codec="flac", urls=[])
    comentario = comentario_tecnico(_track(), _album(), stream, cover=b"x" * 2048)
    linhas = comentario.splitlines()
    assert linhas[0] == "Fonte: Tidal"
    assert linhas.index("Capa: Tidal") == len(linhas) - 1
    assert not ponte.precisa_canonicalizar_comentario(comentario)


def test_redownload_preserva_capa_letra_apple_e_nota_sem_valor_novo(tmp_path):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(path, {"TITLE": "Faixa", "COMMENT": CANONICO}, vocabulario=vocabulario_tidal())
    # Re-download sem capa/letra/Apple novos: só a espinha nova entra.
    novo = (
        "Fonte: Tidal\nQualidade: FLAC 16-bit / 44,1 kHz / Estéreo\nHi-res: Não\n"
        "Faixa Tidal: https://tidal.com/track/123"
    )
    tag_file(path, {"TITLE": "Faixa", "COMMENT": novo})
    lido = ler_tags(path, vocabulario_tidal())["COMMENT"][0]
    linhas = lido.splitlines()
    assert "Qualidade: FLAC 16-bit / 44,1 kHz / Estéreo" in linhas  # novo troca 02.1
    assert "Faixa Apple Music: https://music.apple.com/br/song/1" in linhas  # 05 fica
    assert "Capa: Apple/iTunes" in linhas  # 06 fica
    assert linhas[-2] == "Letra: LRCLIB (sincronizada)"  # 07 fica
    assert linhas[-1] == "minha nota"  # 08 fica
    assert linhas.index("Faixa Apple Music: https://music.apple.com/br/song/1") < linhas.index(
        "Capa: Apple/iTunes"
    )


# ---------------------------------------------------------------------------
# tags retroativo: força ordem canônica (teste exato) + API + offline
# ---------------------------------------------------------------------------


def test_tags_offline_fora_de_ordem_sem_valor_novo_regrava_canonico_e_converge(tmp_path):
    """Teste exato da decisão: só reordenar regrava; 2ª execução, nada."""
    path = flac_minimo(tmp_path / "a.flac")
    fora_de_ordem = (
        "Letra: LRCLIB (sincronizada)\n"
        "minha nota\n"
        "Capa: Apple/iTunes\n"
        "Fonte: Tidal\n"
        "Qualidade: FLAC 24-bit / 96 kHz / Estéreo\n"
        "Faixa Tidal: https://tidal.com/track/123"
    )
    gravar_tags(
        path,
        {"TITLE": "Faixa", "ARTIST": "Artista"},
        vocabulario=vocabulario_tidal(),
    )
    # COMMENT fora de ordem gravado cru (como uma versão antiga deixava;
    # o núcleo novo ordena na gravação e mascararia o caso).
    from mutagen.flac import FLAC

    audio = FLAC(path)
    audio["COMMENT"] = [fora_de_ordem]
    audio.save()
    resultado = processar_arquivo(path)
    assert resultado.gravado
    assert any(mudanca.startswith("COMMENT:") for mudanca in resultado.mudancas)
    esperado = (
        "Fonte: Tidal\n"
        "Qualidade: FLAC 24-bit / 96 kHz / Estéreo\n"
        "Faixa Tidal: https://tidal.com/track/123\n"
        "Capa: Apple/iTunes\n"
        "Letra: LRCLIB (sincronizada)\n"
        "minha nota"
    )
    assert ler_tags(path, vocabulario_tidal())["COMMENT"] == [esperado]
    bytes_antes = Path(path).read_bytes()
    segunda = processar_arquivo(path)
    assert segunda.mudancas == [] and not segunda.gravado
    assert Path(path).read_bytes() == bytes_antes


def test_tags_pela_api_fora_de_ordem_regrava_e_segunda_sem_mudanca(tmp_path, capsys):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        path,
        {
            "TITLE": "Faixa",
            "ARTIST": "Artista",
            "ALBUM": "Álbum",
            "TIDALTRACKID": "123",
        },
        vocabulario=vocabulario_tidal(),
    )
    from mutagen.flac import FLAC

    audio = FLAC(path)
    audio["COMMENT"] = [
        "Letra: LRCLIB\nminha nota\nFonte: Tidal\n"
        "Qualidade: FLAC 24-bit / 96 kHz / Estéreo\n"
        "Faixa Tidal: https://tidal.com/track/123"
    ]
    audio.save()

    def rodar():
        return asyncio.run(
            cmd_tags(
                _args(DIR=str(tmp_path)),
                directory=str(tmp_path),
                settings=TidalDLSettings(),
                api=ApiFalsa(),
            )
        )

    assert rodar() == 0
    capsys.readouterr()
    comentario = ler_tags(path, vocabulario_tidal())["COMMENT"][0]
    linhas = comentario.splitlines()
    # Canônico, qualidade entregue preservada, links que faltavam em 04,
    # fragmento preenchido (duração/tipo/lançamento/ID), nota em 08.
    assert linhas[0] == "Fonte: Tidal"
    assert "Qualidade: FLAC 24-bit / 96 kHz / Estéreo" in linhas
    assert "Álbum Tidal: https://tidal.com/album/999" in linhas
    assert "Artista Tidal: https://tidal.com/artist/7" in linhas
    assert linhas[-2] == "Letra: LRCLIB" and linhas[-1] == "minha nota"
    assert not ponte.precisa_canonicalizar_comentario(comentario)
    bytes_antes = Path(path).read_bytes()
    assert rodar() == 0
    saida = ANSI.sub("", capsys.readouterr().out)
    assert "já normalizado" in saida
    assert Path(path).read_bytes() == bytes_antes


def test_dicionario_da_api_sem_comment_apple_entra_no_slot_05():
    tags, _remover = _dicionario_da_api(
        {},
        _track(),
        _album(),
        ".flac",
        capa=b"x" * 1024,
        capa_fonte="Apple/iTunes",
        linhas_apple=["Faixa Apple Music: https://music.apple.com/br/song/1"],
    )
    linhas = tags["COMMENT"].splitlines()
    assert linhas.index("Faixa Apple Music: https://music.apple.com/br/song/1") < next(
        indice for indice, linha in enumerate(linhas) if linha.startswith("Capa embutida:")
    )


# ---------------------------------------------------------------------------
# --covers-only (05/06 no lugar) e lyrics (07, nota em 08)
# ---------------------------------------------------------------------------


def test_covers_only_troca_05_06_no_lugar_sem_mover_o_resto():
    novo = _comentario_com_capa(
        CANONICO,
        "Apple/iTunes",
        b"x" * 4096,
        ["Álbum Apple Music: https://music.apple.com/br/album/9"],
    )
    linhas = novo.splitlines()
    assert "Álbum Apple Music: https://music.apple.com/br/album/9" in linhas
    assert "Faixa Apple Music" not in novo  # álbum trocou: faixa antiga sai
    assert any(linha.startswith("Capa embutida: 4.0 KiB") for linha in linhas)
    assert linhas[-2] == "Letra: LRCLIB (sincronizada)" and linhas[-1] == "minha nota"
    assert not ponte.precisa_canonicalizar_comentario(novo)


@pytest.mark.parametrize("extensao", [".flac", ".m4a", ".mp3"])
def test_lyrics_troca_slot_07_e_nota_continua_em_08(tmp_path, extensao):
    path = {"flac": flac_minimo, "m4a": m4a_minimo, "mp3": mp3_minimo}[extensao[1:]](
        tmp_path / f"a{extensao}"
    )
    gravar_tags(path, {"TITLE": "Faixa", "COMMENT": CANONICO}, vocabulario=vocabulario_tidal())
    write_lyrics(path, "plana", "[00:01.00] verso", source="Genius")
    comentario = ler_tags(path, vocabulario_tidal())["COMMENT"][0]
    linhas = comentario.splitlines()
    assert linhas[-2].startswith("Letra: Genius")
    assert linhas[-1] == "minha nota"
    assert "Capa: Apple/iTunes" in linhas
    assert not ponte.precisa_canonicalizar_comentario(comentario)


def test_lyrics_sem_comment_cria_fragmento_que_depois_preenche(tmp_path):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(path, {"TITLE": "Faixa"}, vocabulario=vocabulario_tidal())
    write_lyrics(path, "plana", "[00:01.00] verso", source="Genius")
    fragmento = ler_tags(path, vocabulario_tidal())["COMMENT"][0]
    assert fragmento.startswith("Letra: Genius") and "\n" not in fragmento
    sem_letra = "\n".join(linha for linha in CANONICO.splitlines() if not linha.startswith("Letra:"))
    completo = ponte.mesclar_comentario(fragmento, sem_letra, servico="Tidal")
    assert completo.splitlines()[-2].startswith("Letra: Genius")


# ---------------------------------------------------------------------------
# Inspect/diff agrupados, coluna fixa
# ---------------------------------------------------------------------------


def test_inspect_agrupa_fora_de_ordem_sem_gravar_e_coluna_fixa(capsys):
    ui.configure(quiet=False, verbose=False, color=False, largura=72)
    fora = "Letra: LRCLIB\nminha nota\nFonte: Tidal\nQualidade: FLAC 16-bit"
    inspect_cmd._mostrar_comment(fora)
    out = capsys.readouterr().out
    assert out.index("01 ORIGEM") < out.index("02 QUALIDADE") < out.index("07 LETRA")
    assert out.index("07 LETRA") < out.index("08 NOTAS") < out.index("minha nota")
    assert "Fonte            : Tidal" in out  # coluna fixa 17
    assert "Qualidade        : FLAC 16-bit" in out


def test_diff_comment_so_slots_alterados_e_reordenacao():
    from tidal_dl.tags_cmd import _diffs

    # Igual ao qobuz: só o slot que mudou (Fonte igual não aparece),
    # coluna de rótulo fixa; o renderizador agrupa por categoria.
    antes = {"COMMENT": ["Fonte: Tidal\nLetra: LRCLIB"]}
    dicionario = {"COMMENT": "Fonte: Tidal\nLetra: Genius"}
    diffs = _diffs(antes, dicionario, ".flac")
    assert len(diffs) == 1 and diffs[0].campo == "COMMENT"
    assert diffs[0].antigos == ("Letra            : LRCLIB",)
    assert diffs[0].novos == ("Letra            : Genius",)
    # Reordenação pura: uma linha explicativa, sem linhas iguais.
    reordenado = _diffs(
        {"COMMENT": ["Capa: Tidal\nFonte: Tidal"]},
        {"COMMENT": "Fonte: Tidal\nCapa: Tidal"},
        ".flac",
    )
    assert reordenado[0].antigos == ("fora da ordem canônica (endereço fixo)",)
    assert reordenado[0].novos == ("ordem canônica aplicada (categorias 01–08)",)


@pytest.mark.parametrize("largura", [40, 120])
def test_diff_comment_tela_renderizada_link_inteiro_clicavel(largura):
    import re

    from tidal_dl.tags_cmd import _diffs

    url_antiga = "https://tidal.com/track/111111111111111111111111111111"
    url_nova = "https://tidal.com/track/222222222222222222222222222222"
    antes = {"COMMENT": [f"Fonte: Tidal\nFaixa Tidal: {url_antiga}\nCapa: Tidal\nLetra: LRCLIB"]}
    dicionario = {"COMMENT": f"Fonte: Tidal\nFaixa Tidal: {url_nova}\nCapa: Apple/iTunes\nLetra: LRCLIB"}
    diffs = [d for d in _diffs(antes, dicionario, ".flac") if d.campo == "COMMENT"]
    ui.configure(quiet=False, verbose=False, color=True, largura=largura)
    try:
        linhas = ui.apresentacao().bloco_item(
            ui.BlocoItem("Artista - Musica", status="alterado", indice=(1, 2), diffs=diffs)
        )
    finally:
        ui.configure(quiet=False, verbose=False, color=None, largura=None)
    texto = "\n".join(linhas)
    # Só slots alterados, agrupados uma vez por categoria.
    assert texto.count("04 LINKS DO SERVIÇO") == 2  # antes e depois
    assert texto.count("06 CAPA") == 2
    assert "01 ORIGEM" not in texto and "07 LETRA" not in texto
    assert "Fonte" not in texto and "LRCLIB" not in texto
    # Link inteiro clicável: OSC 8 com a URL completa em cada pedaço
    # (estreita quebra a exibição, nunca o endereço), sem truncar.
    assert f";{url_antiga}\x1b" in texto
    assert f";{url_nova}\x1b" in texto
    assert "…" not in texto
    # Largura visível respeitada nas duas telas.
    visivel = re.sub(r"\x1b\]8;[^\x1b]*\x1b.", "", texto)
    visivel = re.sub(r"\x1b\[[0-9;]*m", "", visivel)
    assert all(len(linha) <= largura for linha in visivel.splitlines())


# ---------------------------------------------------------------------------
# Devin PR #141: biblioteca mista e legado compacto/misto
# ---------------------------------------------------------------------------


def test_misto_qobuz_tidal_offline_preserva_os_dois_links_e_link_tag(tmp_path):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        path,
        {
            "TITLE": "Faixa",
            "ARTIST": "Artista",
            "TIDAL_TRACK_URL": "https://tidal.com/track/123",
        },
        vocabulario=vocabulario_tidal(),
    )
    from mutagen.flac import FLAC

    audio = FLAC(path)
    audio["COMMENT"] = [
        "Faixa Qobuz: https://www.qobuz.com/track/11\nFonte: Qobuz\nFaixa Tidal: https://tidal.com/track/123"
    ]
    audio.save()
    assert processar_arquivo(path).gravado
    lidas = ler_tags(path, vocabulario_tidal())
    assert "Faixa Qobuz: https://www.qobuz.com/track/11" in lidas["COMMENT"][0]
    assert "Faixa Tidal: https://tidal.com/track/123" in lidas["COMMENT"][0]
    assert lidas["TIDAL_TRACK_URL"] == ["https://tidal.com/track/123"]
    # Segunda execução: nada muda (excedente estável no fim).
    segunda = processar_arquivo(path)
    assert segunda.mudancas == [] and not segunda.gravado


def test_misto_api_link_tidal_entra_e_qobuz_fica_como_excedente():
    antes = {
        "COMMENT": [
            "Fonte: Qobuz\nQualidade: FLAC 24-bit / 96 kHz / Estéreo\n"
            "Faixa Qobuz: https://www.qobuz.com/track/11"
        ]
    }
    tags, _remover = _dicionario_da_api(antes, _track(), _album(), ".flac")
    comentario = tags["COMMENT"]
    assert "Faixa Tidal: https://tidal.com/track/123" in comentario
    assert "Faixa Qobuz: https://www.qobuz.com/track/11" in comentario
    assert comentario.index("Faixa Tidal:") < comentario.index("Faixa Qobuz:")


@pytest.mark.parametrize(
    "antigo",
    [
        "Fonte:Tidal | Letra:LRCLIB",
        "Fonte: Tidal\nCapa: Tidal | Letra: LRCLIB",
        "Fonte:Tidal\nLetra:LRCLIB",
    ],
)
def test_lyrics_legado_compacto_e_misto_nao_deixa_fonte_antiga(tmp_path, antigo):
    path = mp3_minimo(tmp_path / "a.mp3")
    gravar_tags(path, {"TITLE": "Faixa", "COMMENT": antigo}, vocabulario=vocabulario_tidal())
    write_lyrics(path, "plana", "[00:01.00] verso", source="Genius")
    comentario = ler_tags(path, vocabulario_tidal())["COMMENT"][0]
    assert comentario.count("Letra:") == 1
    assert "Letra: Genius" in comentario and "LRCLIB" not in comentario


def test_mp3_comentario_auxiliar_preservado_no_misto(tmp_path):
    """Devin rodada 2: restaurar não apaga COMM com descrição (iTunNORM)."""
    path = mp3_minimo(tmp_path / "a.mp3")
    gravar_tags(path, {"TITLE": "Faixa"}, vocabulario=vocabulario_tidal())
    tags = id3.ID3(path)
    tags.add(
        id3.COMM(
            encoding=3,
            lang="eng",
            desc="",
            text=[
                "Faixa Qobuz: https://www.qobuz.com/track/11\n"
                "Fonte: Qobuz\nFaixa Tidal: https://tidal.com/track/123"
            ],
        )
    )
    tags.add(id3.COMM(encoding=3, lang="eng", desc="iTunNORM", text=["0000 0000"]))
    tags.save(path)
    assert processar_arquivo(path).gravado
    descricoes = {str(frame.desc): list(frame.text) for frame in id3.ID3(path).getall("COMM")}
    assert descricoes["iTunNORM"] == ["0000 0000"]
    principal = descricoes[""][0]
    assert "Faixa Qobuz: https://www.qobuz.com/track/11" in principal
    assert "Faixa Tidal: https://tidal.com/track/123" in principal


def test_lyrics_nota_livre_com_pipe_letra_nao_e_cortada(tmp_path):
    """Devin rodada 2: nota livre com ' | Letra:' fica inteira."""
    path = mp3_minimo(tmp_path / "a.mp3")
    gravar_tags(
        path,
        {"TITLE": "Faixa", "COMMENT": "Letra: LRCLIB\nGravação ao vivo | Letra: anotação pessoal"},
        vocabulario=vocabulario_tidal(),
    )
    write_lyrics(path, "plana", "[00:01.00] verso", source="Genius")
    comentario = ler_tags(path, vocabulario_tidal())["COMMENT"][0]
    assert "Letra: Genius" in comentario
    assert "Gravação ao vivo | Letra: anotação pessoal" in comentario
    assert "LRCLIB" not in comentario


def test_undo_recupera_valores_separados_de_comment(tmp_path):
    """Devin rodada 2: undo devolve a lista original de COMMENT."""
    from mutagen.flac import FLAC

    from tidal_dl.tags.retro_journal import DiarioRetro, undo

    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(path, {"TITLE": "Faixa"}, vocabulario=vocabulario_tidal())
    audio = FLAC(path)
    audio["COMMENT"] = [
        "Faixa Qobuz: https://www.qobuz.com/track/11",
        "Faixa Tidal: https://tidal.com/track/123",
    ]
    audio.save()
    diario = DiarioRetro.create(str(tmp_path), "tags", str(tmp_path))
    snap = diario.snapshot(path)
    assert processar_arquivo(path).gravado
    assert diario.record(snap)
    resultado = undo(str(tmp_path), "tags")
    assert resultado and resultado["restored"] == 1
    assert list(FLAC(path).get("COMMENT") or []) == [
        "Faixa Qobuz: https://www.qobuz.com/track/11",
        "Faixa Tidal: https://tidal.com/track/123",
    ]


def test_misto_api_nao_troca_link_tidal_existente_em_nenhuma_ordem():
    """Devin rodada 2: Tidal presente (antes ou depois) não é trocado."""
    tidal = "Faixa Tidal: https://listen.tidal.com/track/123"
    qobuz = "Faixa Qobuz: https://www.qobuz.com/track/11"
    for antigo in (f"{tidal}\n{qobuz}", f"{qobuz}\n{tidal}"):
        tags, _remover = _dicionario_da_api({"COMMENT": [antigo]}, _track(), _album(), ".flac")
        assert "https://listen.tidal.com/track/123" in tags["COMMENT"], antigo
        assert "https://www.qobuz.com/track/11" in tags["COMMENT"], antigo


def test_misto_rotulo_generico_servico_pela_url_nas_duas_ordens():
    """Devin rodada 3: 'Faixa:' genérico não apaga o link do Qobuz."""
    tidal = "Faixa: https://tidal.com/track/123"
    qobuz = "Faixa Qobuz: https://www.qobuz.com/track/11"
    for antigo in (f"{tidal}\n{qobuz}", f"{qobuz}\n{tidal}"):
        tags, _remover = _dicionario_da_api(
            {"COMMENT": [antigo], "TIDALTRACKID": ["123"]}, _track(), _album(), ".flac"
        )
        assert "https://tidal.com/track/123" in tags["COMMENT"], antigo
        assert "https://www.qobuz.com/track/11" in tags["COMMENT"], antigo


def test_lyrics_mp3_apos_undo_preserva_valores_separados(tmp_path):
    """Devin rodada 3: lyrics lê todos os valores do COMM principal."""
    from tidal_dl.tags.retro_journal import DiarioRetro, undo

    path = mp3_minimo(tmp_path / "a.mp3")
    gravar_tags(path, {"TITLE": "Faixa"}, vocabulario=vocabulario_tidal())
    tags = id3.ID3(path)
    tags.add(
        id3.COMM(
            encoding=3,
            lang="eng",
            desc="",
            text=[
                "Faixa Qobuz: https://www.qobuz.com/track/11",
                "Faixa Tidal: https://tidal.com/track/123",
            ],
        )
    )
    tags.save(path)
    diario = DiarioRetro.create(str(tmp_path), "tags", str(tmp_path))
    snap = diario.snapshot(path)
    assert processar_arquivo(path).gravado
    assert diario.record(snap)
    assert undo(str(tmp_path), "tags")["restored"] == 1
    write_lyrics(path, "plana", "[00:01.00] verso", source="Genius")
    comentario = ler_tags(path, vocabulario_tidal())["COMMENT"][0]
    assert "https://www.qobuz.com/track/11" in comentario
    assert "https://tidal.com/track/123" in comentario
    assert "Letra: Genius" in comentario


@pytest.mark.parametrize(
    "antigo",
    [
        "Maximum on Tidal: FLAC 24-bit | Lyrics: LRCLIB",
        "Hi-resolution: Yes | Lyrics: LRCLIB",
    ],
)
def test_lyrics_pipe_rotulo_tecnico_ingles_nao_deixa_fonte_antiga(tmp_path, antigo):
    """Devin rodada 3: pipe após rótulo técnico EN separa a letra."""
    path = mp3_minimo(tmp_path / "a.mp3")
    gravar_tags(path, {"TITLE": "Faixa", "COMMENT": antigo}, vocabulario=vocabulario_tidal())
    write_lyrics(path, "plana", "[00:01.00] verso", source="Genius")
    comentario = ler_tags(path, vocabulario_tidal())["COMMENT"][0]
    assert comentario.count("Letra:") == 1
    assert "Letra: Genius" in comentario and "LRCLIB" not in comentario


def test_lyrics_pipe_faixa_no_tidal_nao_deixa_fonte_antiga(tmp_path):
    """Devin rodada 4: 'Faixa no Tidal: url | Letra:' separa e troca."""
    path = mp3_minimo(tmp_path / "a.mp3")
    antigo = "Faixa no Tidal: https://tidal.com/track/123 | Letra: LRCLIB (tradução automática)"
    gravar_tags(path, {"TITLE": "Faixa", "COMMENT": antigo}, vocabulario=vocabulario_tidal())
    write_lyrics(path, "plana", "[00:01.00] verso", source="Genius")
    comentario = ler_tags(path, vocabulario_tidal())["COMMENT"][0]
    assert comentario.count("Letra:") == 1
    assert "Letra: Genius" in comentario
    assert "LRCLIB" not in comentario and "tradução automática" not in comentario
    assert "https://tidal.com/track/123" in comentario


def test_lyrics_nota_com_link_preposicao_nao_e_descartada(tmp_path):
    """Devin rodada 5: URL + texto livre após preposição é nota (08)."""
    path = mp3_minimo(tmp_path / "a.mp3")
    antigo = (
        "Faixa Tidal: https://tidal.com/track/123\n"
        "Faixa no Tidal: https://tidal.com/track/456 — versão ao vivo que prefiro"
    )
    gravar_tags(path, {"TITLE": "Faixa", "COMMENT": antigo}, vocabulario=vocabulario_tidal())
    write_lyrics(path, "plana", "[00:01.00] verso", source="Genius")
    comentario = ler_tags(path, vocabulario_tidal())["COMMENT"][0]
    assert "versão ao vivo que prefiro" in comentario
    assert "https://tidal.com/track/123" in comentario
    assert "Letra: Genius" in comentario


def test_diff_comment_misto_qobuz_preservado_e_duplicata_removida():
    from tidal_dl.tags_cmd import _diffs

    # Devin #171: link Qobuz preservado não aparece; Tidal só entra,
    # com o rótulo dele (não o do Qobuz).
    diffs = _diffs(
        {"COMMENT": ["Faixa Qobuz: https://www.qobuz.com/track/11\nFonte: Qobuz"]},
        {
            "COMMENT": (
                "Fonte: Qobuz\nFaixa Tidal: https://tidal.com/track/123\n"
                "Faixa Qobuz: https://www.qobuz.com/track/11"
            )
        },
        ".flac",
    )
    comment = [d for d in diffs if d.campo == "COMMENT"][0]
    assert comment.antigos == ()
    assert comment.novos == ("Faixa Tidal      : https://tidal.com/track/123",)
    # Duplicata removida aparece no lado antigo, não vira "reordenação".
    duplicata = _diffs(
        {"COMMENT": ["Fonte: Tidal\nLetra: LRCLIB\nLetra: Genius"]},
        {"COMMENT": "Fonte: Tidal\nLetra: LRCLIB"},
        ".flac",
    )
    comment = [d for d in duplicata if d.campo == "COMMENT"][0]
    assert comment.antigos == ("Letra            : Genius",)
    assert not any("ordem canônica" in linha for linha in comment.novos)


def test_diff_comment_nota_preservada_nao_vira_removida():
    from tidal_dl.tags_cmd import _diffs

    # Devin #171: nota sem rótulo e `Nota: <mesmo texto>` são notas
    # distintas; a preservada não aparece em nenhum lado.
    diffs = _diffs(
        {
            "COMMENT": [
                "Letra: LRCLIB",
                "Qobuz | Trk ID: 555",
                "Nota: Qobuz | Trk ID: 555",
            ]
        },
        {"COMMENT": "Letra: LRCLIB\nTrk ID: 555\nNota: Qobuz | Trk ID: 555"},
        ".flac",
    )
    comment = [d for d in diffs if d.campo == "COMMENT"][0]
    assert not any("Nota: Qobuz" in linha for linha in comment.antigos + comment.novos)
