"""Qualidade real em tudo: cabeçalho, árvore, pasta, resumo, tags.

Nada de "192 kHz" prometido nem bits/taxa estimados: a qualidade
exibida/gravada é a entregue por faixa (probe > playback), agregada
com codec; desconhecida sai como desconhecida.
"""

import asyncio
import json
import os
import re
from pathlib import Path

import fakes
import pytest
from scenario import Scenario
from tidal_dl.downloader import TrackResult, _aviso_fallback
from tidal_dl.exceptions import AuthenticationError
from tidal_dl.models import Album, Artist, Stream, Track
from tidal_dl.qualidade import (
    QualidadeReal,
    agregar_qualidades,
    qualidade_do_playback,
)

from tidal_dl import sentinel


def run(c):
    return asyncio.run(c)


def _sem_quebras(texto: str) -> str:
    # Remove bordas da caixa e colapsa quebras de linha do terminal
    # estreito dos testes.
    texto = re.sub(r"[│╭╮╰╯─]", " ", texto)
    return re.sub(r"\s+", " ", texto)


def _assert_sem_192_khz(texto: str) -> None:
    # 192 KB/s pode aparecer na barra de progresso; o contrato deste teste é
    # não inventar a taxa de amostragem de 192 kHz para o tier.
    assert re.search(r"\b192\s*kHz\b", texto, re.IGNORECASE) is None


def test_aviso_de_downgrade_e_curto_para_tela_mobile():
    aviso = _aviso_fallback("Faixa", "HI_RES_LOSSLESS", "LOSSLESS")
    assert aviso == "Faixa: FLAC 24b → FLAC 16b"
    assert "\n" not in aviso and len(aviso) < 45


def _comment(caminho: str) -> str:
    from ultra_core.tags import ler_tags

    valores = ler_tags(caminho).get("COMMENT") or [""]
    return valores[0]


# ------------------------------------------------------------------ unidade
def test_playback_sem_campos_nao_inventa_bits_nem_taxa():
    stream = Stream(1, "HI_RES_LOSSLESS", "flac", [])
    qualidade = qualidade_do_playback(stream)
    assert qualidade.formato == "FLAC"
    assert qualidade.bits is None and qualidade.taxa_hz is None
    assert "24" not in qualidade.rotulo_curto  # nenhum número inventado
    # AAC: bitrate é a definição do tier; bits/taxa PCM nunca.
    aac = qualidade_do_playback(Stream(1, "HIGH", "mp4a.40.2", []))
    assert aac.rotulo_curto == "AAC 320 kbps"
    assert aac.bits is None and aac.taxa_hz is None
    # ec-3 sem sinal de Atmos é EAC3, nunca Atmos deduzido.
    dolby = qualidade_do_playback(Stream(1, "HIGH", "ec-3", []))
    assert dolby.formato == "EAC3" and not dolby.atmos


def test_templates_misto_sem_orfao(tmp_path):
    sc = Scenario(
        tmp_path,
        folder_format="{album_title} [{quality_tag}] {quality} [{bit_depth}/{sampling_rate}]",
        track_format="{track_title_base} [{quality_tag}]",
    )
    dl = sc.downloader()
    album = Album(10, "Alb", artist=Artist(name="Art"), number_of_tracks=15, release_date="2020-01-02")
    misto = agregar_qualidades(
        [QualidadeReal("FLAC", 24, 96000)] * 10 + [QualidadeReal("FLAC", 16, 44100)] * 5
    )
    pasta = dl.album_folder(album, agregado=misto)
    assert pasta.endswith("Alb [FLAC 24／96 · 16／44.1] MIXED")
    assert "  " not in os.path.basename(pasta)
    track = Track(1, "Song", track_number=1, artists=[Artist(name="Art")])
    assert (
        dl.track_basename(
            track,
            album,
            multi_disc=False,
            qualidade=QualidadeReal("FLAC", 24, 48000),
        )
        == "Song [FLAC 24／48]"
    )
    # Desconhecida: sem tag falsa.
    desconhecido = agregar_qualidades([QualidadeReal()])
    assert dl.album_folder(album, agregado=desconhecido).endswith("Alb")


# ---------------------------------------------------------------- faixa única
def test_faixa_unica_24_48_cabecalho_pasta_comment(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=1)
    sc.backend.files["https://cdn/1/init.mp4"] = fakes.make_init(48000, 2, 24)
    playback_original = sc.playback

    def playback(tid, tier):
        dados = playback_original(tid, tier)
        dados["bitDepth"] = 24
        dados["sampleRate"] = 48000
        return dados

    sc.playback = playback
    res = run(sc.downloader().download_track(1))
    out = _sem_quebras(capsys.readouterr().out)
    assert res.ok
    # Playback sondado 1x e reaproveitado no download (sem baixar 2x).
    assert sc.asked == [(1, "HI_RES_LOSSLESS")]
    assert "QUALIDADE PEDIDA" in out
    assert "Hi-Res Lossless (FLAC 24-bit, taxa por faixa)" in out
    assert "QUALIDADE DO PLAYBACK" in out and "FLAC 24-bit / 48 kHz" in out
    _assert_sem_192_khz(out)
    assert res.folder.endswith("[FLAC 24／48]")
    arquivo = os.path.join(res.folder, "01. Song1.flac")
    comment = _comment(arquivo)
    assert "Qualidade: FLAC 24-bit / 48 kHz / Estéreo" in comment
    _assert_sem_192_khz(comment)
    assert "FLAC 24bit/48kHz · 1 faixa" in out  # resumo com codec


# ------------------------------------------------------------- álbum uniforme
def test_album_uniforme_24_96(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=2)
    res = run(sc.downloader().download_album(10))
    out = _sem_quebras(capsys.readouterr().out)
    assert res.ok and res.folder.endswith("[FLAC 24／96]")
    assert "QUALIDADE PEDIDA" in out and "taxa por faixa" in out
    _assert_sem_192_khz(out)
    assert "Concluído: Song1 FLAC 24bit/96kHz" in out  # árvore
    assert "FLAC 24bit/96kHz · 2 faixas" in out  # resumo
    payload = sentinel.read_sentinel(res.folder)
    assert payload["quality"]["quality_tag"] == "FLAC 24/96"
    assert payload["quality"]["misto"] is False
    assert [t["quality"]["bit_depth"] for t in payload["tracks"]] == [24, 24]
    report = json.loads(Path(os.path.join(res.folder, ".report.json")).read_text(encoding="utf-8"))
    assert report["qualidade"]["quality_tag"] == "FLAC 24/96"
    assert report["faixas"][0]["qualidade"]["sampling_rate"] == 96
    indice = [
        json.loads(linha)
        for linha in Path(os.path.join(os.path.dirname(sc.db), "collection_index.jsonl"))
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert indice[-1]["qualidade_agregada"]["quality_tag"] == "FLAC 24/96"
    tracklist = Path(os.path.join(res.folder, "Alb - Tracklist.txt")).read_text(encoding="utf-8")
    assert "QUALIDADE : FLAC 24bit/96kHz · 2 faixas" in tracklist


# ---------------------------------------------------------------- álbum misto
def test_album_misto_10x24_96_5x16_44(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=15, max_workers=1)
    for t in range(11, 16):
        sc.backend.files[f"https://cdn/{t}/init.mp4"] = fakes.make_init(44100, 2, 16)
    res = run(sc.downloader().download_album(10))
    out = _sem_quebras(capsys.readouterr().out)
    assert res.ok
    assert res.folder.endswith("[FLAC 24／96 · 16／44.1]")
    assert "FLAC 24bit/96kHz · 10 faixas" in out
    assert "FLAC 16bit/44,1kHz · 5 faixas" in out
    payload = sentinel.read_sentinel(res.folder)
    qualidade = payload["quality"]
    assert qualidade["misto"] is True and qualidade["tier"] == "MIXED"
    assert qualidade.get("bit_depth") is None  # nada da 1ª faixa
    assert [(g["bit_depth"], g["faixas"]) for g in qualidade["grupos"]] == [(24, 10), (16, 5)]
    assert qualidade["quality_tag"] == "FLAC 24/96 · 16/44.1"


# ------------------------------------------------------------ playlist c/ AAC
def test_playlist_mista_com_aac_pasta_sem_qualidade(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=2, max_workers=1)
    for tier in ("HI_RES_LOSSLESS", "HI_RES", "LOSSLESS"):
        sc.protected.add((2, tier))  # cai para AAC 320
    res = run(sc.downloader().download_playlist("pl-1"))
    out = _sem_quebras(capsys.readouterr().out)
    assert res.ok
    assert "FLAC" not in os.path.basename(res.folder)
    assert "AAC" not in os.path.basename(res.folder)
    assert "AAC 320 kbps · 1 faixa" in out  # resumo com codec
    assert "FLAC 24bit/96kHz · 1 faixa" in out
    assert "Concluído: Art - Song2 🅴 AAC 320 kbps" in out  # árvore
    # AAC não vira FLAC em lugar nenhum.
    assert not any(n.endswith("Song2 🅴.flac") for n in os.listdir(res.folder))
    assert any(n.endswith("Song2 🅴.m4a") for n in os.listdir(res.folder))
    assert "stream protegido" in out  # diagnóstico com o motivo certo
    assert "limite do catálogo" not in out


def test_playlist_as_albums_corrige_pasta_do_album(tmp_path):
    sc = Scenario(tmp_path, tracks=2, playlist_as_albums=True)
    res = run(sc.downloader().download_playlist("pl-1"))
    assert res.ok
    albuns = []
    for cur, _dirs, files in os.walk(sc.dir):
        if any(f.endswith(".flac") for f in files):
            albuns.append(cur)
    assert albuns and all(p.endswith("[FLAC 24／96]") for p in albuns)


# --------------------------------------------------------- parcial e retry
def test_parcial_e_retry_corrigem_pasta(tmp_path):
    sc = Scenario(tmp_path, tracks=3, max_workers=1)
    sc.status401_tracks = {3}
    sc.creds.refresh_token = None
    sc.api.creds.refresh_token = None
    with pytest.raises(AuthenticationError):
        run(sc.downloader().download_album(10))
    single = os.path.join(sc.dir, "Single")
    pastas = os.listdir(single)
    # Parcial já corrigida pela qualidade real das concluídas.
    assert pastas == ["[INCOMPLETE] Art - Alb (2020) [FLAC 24／96]"]
    incompleta = os.path.join(single, pastas[0])

    sc.status401_tracks = set()
    res = run(sc.downloader().download_album(10, force_album_dir=incompleta, only_track_ids={"3"}))
    assert res.ok
    assert res.folder.endswith("Art - Alb (2020) [FLAC 24／96]")
    assert "[INCOMPLETE]" not in res.folder
    assert len([n for n in os.listdir(res.folder) if n.endswith(".flac")]) == 3


def test_faixa_avulsa_corrige_pasta_existente(tmp_path):
    sc = Scenario(tmp_path, tracks=2)
    res = run(sc.downloader().download_track(1))
    assert res.ok and res.folder.endswith("[FLAC 24／96]")
    # Segunda faixa do mesmo álbum cai na mesma pasta corrigida.
    res2 = run(sc.downloader().download_track(2))
    assert res2.ok and res2.folder == res.folder
    assert len([n for n in os.listdir(res2.folder) if n.endswith(".flac")]) == 2


def test_destino_existente_nao_sobrescreve(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=2)
    destino = os.path.join(sc.dir, "Single", "Art - Alb (2020) [FLAC 24／96]")
    os.makedirs(destino)
    with open(os.path.join(destino, "outro.txt"), "w", encoding="utf-8") as fh:
        fh.write("não apaga")
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert res.ok
    assert Path(os.path.join(destino, "outro.txt")).read_text(encoding="utf-8") == "não apaga"
    assert res.folder != destino  # manteve a pasta, sem sobrescrever
    assert "já existe" in out


# -------------------------------------------------------------- desconhecida
def test_desconhecida_sem_numero_inventado(tmp_path, capsys):
    # Playback sem bitDepth/sampleRate e arquivo ilegível p/ o probe:
    # a faixa conclui como qualidade desconhecida, sem 16/44,1 falso.
    sc = Scenario(tmp_path, tracks=1, quality="HIGH")
    sc.settings.quality = 1
    sc.backend.files["https://cdn/1/plain.m4a"] = b"lixo" * 64
    resultado = TrackResult(
        track_id=1,
        title="Song1",
        success=True,
        file_format="AAC",
    )
    from tidal_dl.downloader import garantir_qualidade

    assert garantir_qualidade(resultado) == QualidadeReal(formato="AAC")
    assert resultado.qualidade_real.bitrate_kbps is None


def test_existente_entra_no_agregado_pelo_probe(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=2)
    res = run(sc.downloader().download_album(10))
    assert res.ok
    # Apaga o banco: a 2ª execução acha os arquivos e sonda cada um.
    os.remove(sc.db)
    capsys.readouterr()
    res2 = run(sc.downloader().download_album(10))
    out = _sem_quebras(capsys.readouterr().out)
    assert res2.ok and res2.folder == res.folder
    assert "FLAC 24bit/96kHz · 2 faixas" in out
    assert "já existente · FLAC 24bit/96kHz" in out


def test_sentinela_antiga_sem_qualidade_por_faixa(tmp_path):
    # Compatibilidade: sentinela antiga (só agregado da 1ª faixa) é
    # lida, e a qualidade das anteriores vem do probe, não dela.
    sc = Scenario(tmp_path, tracks=2, max_workers=1, lyrics_location="ambos")
    res = run(sc.downloader().download_album(10))
    payload = sentinel.read_sentinel(res.folder)
    for faixa in payload["tracks"]:
        faixa.pop("quality", None)
    payload["quality"] = {"format": "FLAC", "bit_depth": 16, "sampling_rate": 44.1, "tier": "LOSSLESS"}
    sentinel.write_sentinel(res.folder, payload)
    audio = os.path.join(res.folder, "02. Song2 🅴.flac")
    lrc = os.path.splitext(audio)[0] + ".lrc"
    os.remove(audio)
    with open(lrc, "w", encoding="utf-8") as handle:
        handle.write("[00:00.00]letra anterior\n")
    os.remove(sc.db)
    res2 = run(sc.downloader().download_album(10, force_album_dir=res.folder, only_track_ids={"2"}))
    assert res2.ok and res2.folder.endswith("[FLAC 24／96]")
    letra_atualizada = Path(lrc).read_text(encoding="utf-8")
    assert "letra anterior" not in letra_atualizada
    assert "la la" in letra_atualizada
    novo = sentinel.read_sentinel(res2.folder)
    assert novo["quality"]["quality_tag"] == "FLAC 24/96"


def test_falha_publicar_audio_preserva_lrc_preexistente(tmp_path, monkeypatch):
    from tidal_dl.downloads import downloader as downloader_module

    sc = Scenario(tmp_path, tracks=1, max_workers=1)
    inicial = run(sc.downloader().download_album(10))
    audio = inicial.tracks[0].path
    lrc = os.path.splitext(audio)[0] + ".lrc"
    os.remove(audio)
    letra_anterior = "[00:00.00]letra anterior\n"
    with open(lrc, "w", encoding="utf-8") as handle:
        handle.write(letra_anterior)

    def falha_publicacao(_staged, _destination):
        raise OSError("falha simulada ao publicar áudio")

    monkeypatch.setattr(downloader_module, "_publish_no_replace", falha_publicacao)
    resultado = run(sc.downloader().download_album(10, force_album_dir=inicial.folder, only_track_ids={"1"}))

    assert not resultado.ok
    lrcs = []
    achados = []
    for raiz, _dirs, nomes in os.walk(sc.dir):
        for nome in nomes:
            caminho = os.path.join(raiz, nome)
            achados.append(nome)
            if nome.endswith(".lrc"):
                lrcs.append(caminho)
    assert not any(nome.endswith(".flac") for nome in achados)
    assert len(lrcs) == 1
    assert Path(lrcs[0]).read_text(encoding="utf-8") == letra_anterior
    assert not any(".tidal-stage-" in nome for nome in achados)


def test_cabecalhos_sem_rotulo_de_teto_do_catalogo(tmp_path, capsys):
    """Álbum/faixa/playlist: só pedida + real entregue, sem teto."""
    for metodo, arg in (("download_album", 10), ("download_track", 1), ("download_playlist", "pl-1")):
        sc = Scenario(tmp_path / metodo, tracks=2, og_cover=False)
        res = run(getattr(sc.downloader(), metodo)(arg))
        out = capsys.readouterr().out
        assert res.ok
        assert "Máx. no catálogo" not in out
        assert "máximo do catálogo" not in out.lower()
        assert "QUALIDADE PEDIDA" in out


def test_album_misto_existente_agrupa_sem_teto_do_catalogo(tmp_path, capsys):
    """Existente misto: agrupamento real por faixa, sem teto prometido."""
    sc = Scenario(tmp_path, tracks=4, max_workers=1)
    for t in (3, 4):
        sc.backend.files[f"https://cdn/{t}/init.mp4"] = fakes.make_init(44100, 2, 16)
    res = run(sc.downloader().download_album(10))
    out = _sem_quebras(capsys.readouterr().out)
    assert res.ok and res.folder.endswith("[FLAC 24／96 · 16／44.1]")
    assert "FLAC 24bit/96kHz · 2 faixas" in out
    assert "FLAC 16bit/44,1kHz · 2 faixas" in out
    assert "Máx." not in out and "catálogo" not in out.lower().split("qualidade pedida")[0]
    capsys.readouterr()
    res2 = run(sc.downloader().download_album(10))
    out2 = _sem_quebras(capsys.readouterr().out)
    assert res2.ok
    assert "Máx. no catálogo" not in out2
    payload = sentinel.read_sentinel(res2.folder)
    assert payload["quality"]["misto"] is True
    assert [(g["bit_depth"], g["faixas"]) for g in payload["quality"]["grupos"]] == [(24, 2), (16, 2)]


def test_resumo_qualidade_mista_escalonada_larguras(capsys):
    """Árvore escalonada indentada em 79/60/48/40/37, sem corte."""
    from tidal_dl import ui

    grupos = ("FLAC 24bit/96kHz · 10 faixas", "FLAC 16bit/44,1kHz · 5 faixas")
    try:
        for largura in (79, 60, 48, 40, 37):
            ui.configure(quiet=False, verbose=False, color=False, largura=largura)
            ui.summary_downloads("DO ÁLBUM", "Alb", 15, 15, qualidade=grupos)
            out = capsys.readouterr().out
            assert "Qualidade entregue:" in out
            assert "   ├─ FLAC 24bit/96kHz" in out
            assert "   └─ FLAC 16bit/44,1kHz" in out
            assert "Máx." not in out
            assert "\n\n\n" not in out
            for linha in out.splitlines():
                assert len(linha) <= largura, (largura, linha)
    finally:
        ui.configure(quiet=False, verbose=False, color=None, largura=None)


def test_resumo_qualidade_uniforme_sem_pontuacao_de_tupla(capsys):
    from tidal_dl import ui

    try:
        ui.configure(quiet=False, verbose=False, color=False, largura=60)
        ui.summary_downloads("DO ÁLBUM", "Alb", 2, 2, qualidade=("FLAC 24bit/96kHz · 2 faixas",))
        out = capsys.readouterr().out
        assert "Qualidade entregue: FLAC 24bit/96kHz · 2 faixas" in out
        assert "('" not in out and "',)" not in out
    finally:
        ui.configure(quiet=False, verbose=False, color=None, largura=None)
