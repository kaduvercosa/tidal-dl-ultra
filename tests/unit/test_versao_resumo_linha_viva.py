"""Versão no filename, resumo com artista/destino e linha viva.

Determinações do Eduardo: linha viva atualiza/some na mesma linha
(permanente ocupa o lugar), resumo com o artista principal ao lado
do nome do álbum, todo filename com a versão após o título
diferenciando e ``🅴`` final, painel com um branco antes/depois e
Destino final com a qualidade real/Atmos.
"""

import io
import sys
from types import SimpleNamespace

from tidal_dl import ui
from tidal_dl.api.models import Album, Artist, Track, Video
from tidal_dl.auxiliares import demora
from tidal_dl.auxiliares.marcador_explicito import stem_com_versao_e_marcador
from tidal_dl.biblioteca.library_organizer import _destination
from tidal_dl.configuracao.settings import TidalDLSettings
from tidal_dl.downloads.downloader import AlbumResult, Downloader, TrackResult
from tidal_dl.ui.progress_tracker import SimpleBar


def _album(**kw):
    return Album(
        id=10,
        title=kw.pop("title", "Alb"),
        artist=Artist(name="Ana"),
        artists=[Artist(name="Ana", type="MAIN"), Artist(name="Beto", type="FEATURED")],
        number_of_tracks=2,
        release_date="2026-01-01",
        **kw,
    )


def _track(**kw):
    return Track(
        id=kw.pop("id", 99),
        title=kw.pop("title", "Song"),
        version=kw.pop("version", ""),
        artist=Artist(name="Ana"),
        artists=[Artist(name="Ana", type="MAIN")],
        album_id=10,
        track_number=2,
        volume_number=1,
        **kw,
    )


def _dl(tmp_path, **settings):
    dl = Downloader.__new__(Downloader)
    dl.settings = TidalDLSettings(directory=str(tmp_path), **settings)
    return dl


# -- versão após o título, 🅴 final ---------------------------------------


def test_stem_versao_apos_titulo_e_marcador_final():
    assert stem_com_versao_e_marcador("02. Song", "Song", "Live", True) == "02. Song (Live) 🅴"
    assert stem_com_versao_e_marcador("02. Song [US123]", "Song", "Remix", True) == (
        "02. Song (Remix) [US123] 🅴"
    )
    # Já traz a versão: não duplica.
    assert stem_com_versao_e_marcador("02. Song (Live)", "Song", "Live", False) == "02. Song (Live)"
    # Sem versão: nada inventado; limpa sem marcador.
    assert stem_com_versao_e_marcador("02. Song 🅴", "Song", "", False) == "02. Song"
    # Template sem título: versão no fim, antes do 🅴 (diferencia).
    assert stem_com_versao_e_marcador("99", "Song", "Live", True) == "99 (Live) 🅴"


def test_filename_padrao_e_multidisco_diferenciam_versao(tmp_path):
    dl = _dl(tmp_path)
    album = _album()
    live = dl.track_basename(_track(version="Live", explicit=True), album, multi_disc=False)
    remix = dl.track_basename(_track(version="Remix", explicit=True), album, multi_disc=False)
    assert live == "02. Song (Live) 🅴"
    assert remix == "02. Song (Remix) 🅴"
    assert live != remix
    multi = dl.track_basename(_track(version="Live", explicit=True), album, multi_disc=True)
    assert "(Live)" in multi and multi.endswith("🅴")


def test_filename_template_customizado_sem_versao_ganha_versao(tmp_path):
    dl = _dl(tmp_path, track_format="{track_number} - {track_title_base} [{isrc}]")
    nome = dl.track_basename(
        _track(version="Acoustic", explicit=True, isrc="US123"), _album(), multi_disc=False
    )
    assert nome == "02 - Song (Acoustic) [US123] 🅴"


def test_video_filename_versao_apos_titulo_marcador_final(tmp_path):
    dl = _dl(tmp_path)
    video = Video(
        id=7,
        title="Clip",
        version="Live",
        artist=Artist(name="Ana"),
        artists=[Artist(name="Ana", type="MAIN")],
        explicit=True,
        release_date="2026-01-01",
    )
    nome = dl.video_filename(video)
    assert nome.startswith("Ana - Clip (Live) (2026) [TIDAL ID 7]")
    assert nome.endswith("🅴")


def test_organize_filename_versao_do_title_e_marcador_final(tmp_path):
    attrs = {
        "artist": "Ana",
        "album_artist": "Ana",
        "album_title": "Alb",
        "album_title_base": "Alb",
        "track_title": "Song (Live) 🅴",
        "track_title_base": "Song",
        "track_number": 2,
        "disc_number": 1,
        "disc_count": 1,
        "year": "2026",
        "release_type": "Album",
        "quality_tag": "FLAC 24/48",
        "explicit": True,
        "_evidencia_explicita": True,
        "_versao_faixa": "",
        "_artista_pasta": "Ana",
    }
    destino, _pasta = _destination(
        str(tmp_path),
        str(tmp_path / "origem.flac"),
        attrs,
        "{release_type}/{album_artist} - {album_title} ({year}) [{quality_tag}]",
        "{track_number}. {track_title_base} {explicit}",
    )
    assert destino.endswith("02. Song (Live) 🅴.flac")


# -- resumo: artista principal + Destino real ------------------------------


def test_resumo_artista_principal_e_destino_final_real(tmp_path, monkeypatch):
    dl = _dl(tmp_path)
    capturado = {}

    def falso_summary(kind, name, success, total, **kwargs):
        capturado.update(kind=kind, name=name, success=success, total=total, **kwargs)

    monkeypatch.setattr(ui, "summary_downloads", falso_summary)
    result = AlbumResult(10, "Alb", "Ana")
    result.folder = str(tmp_path / "Album" / "Ana - Alb (2026) [ATMOS]")
    result.tracks = [TrackResult(99, "Song", success=True)]
    dl._print_summary("ÁLBUM", "Alb", result, elapsed=1.0, artista="Ana")
    assert capturado["name"] == "Ana — Alb"
    import os

    assert ("Destino", os.path.join("Album", "Ana - Alb (2026) [ATMOS]")) in capturado["pares"]


# -- painel: um branco antes e um depois -----------------------------------


def test_painel_um_branco_antes_e_depois(capsys):
    ui.configure(quiet=False, cor=False, largura=60)
    try:
        ui.step("antes")
        ui.header("ÁLBUM", [("Título", "Alb"), ("Destino", "Album/Ana - Alb [FLAC]")])
        ui.step("depois")
        ui.summary_downloads("DO ÁLBUM", "Ana — Alb", 1, 1)
        ui.step("fim")
    finally:
        ui.configure(largura=None)
    linhas = capsys.readouterr().out.split("\n")
    # Sem branco duplo em lugar nenhum e painel respirando 1/1.
    assert all(not (a == "" and b == "") for a, b in zip(linhas, linhas[1:], strict=False))
    topo = next(i for i, linha in enumerate(linhas) if "ÁLBUM" in linha and "╭" in linha)
    assert linhas[topo - 1] == ""
    base = next(i for i, linha in enumerate(linhas) if linha.startswith("╰"))
    assert linhas[base + 1] == "" and "depois" in linhas[base + 2]


# -- linha viva: mesma linha, permanente ocupa o lugar ---------------------


def test_viva_etapa_stderr_atualiza_e_some_na_mesma_linha(monkeypatch):
    saida = io.StringIO()
    saida.isatty = lambda: True  # type: ignore[method-assign]
    monkeypatch.setattr(sys, "stderr", saida)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False)
    ui.configure(quiet=False, cor=False, largura=60)
    try:
        ui.step_inline("Aguardando: Song · 5s")
        ui.step_inline("Aguardando: Song · 6s")
        ui.step("Capa salva: Apple HQ")
    finally:
        ui.configure(largura=None)
    texto = saida.getvalue()
    # Duas atualizações e a limpeza, tudo com \r e sem \n da viva.
    assert texto.count("\r\033[K") >= 3
    assert "Aguardando: Song · 5s" in texto and "Aguardando: Song · 6s" in texto
    assert "\n" not in texto.split("Aguardando")[0]


def test_viva_etapa_nao_desenha_sobre_barra(monkeypatch):
    chamadas = []
    monkeypatch.setattr(ui, "_barra_ativa", lambda: True)
    monkeypatch.setattr(ui._term, "step_inline", lambda mensagem: chamadas.append(mensagem))
    ui.step_inline("Aguardando: Song · 5s")
    assert chamadas == []


def test_barra_ativa_consulta():
    demora.definir_barra_ativa(True)
    try:
        assert demora.barra_ativa() is True
    finally:
        demora.definir_barra_ativa(False)
    assert demora.barra_ativa() is False


def test_simple_bar_nunca_ocupa_ultima_coluna(monkeypatch):
    fluxo = io.StringIO()
    fluxo.isatty = lambda: True  # type: ignore[method-assign]
    fluxo.fileno = lambda: 1  # type: ignore[method-assign]
    monkeypatch.setattr("os.get_terminal_size", lambda fd: SimpleNamespace(columns=40, lines=24))
    barra = SimpleBar(100, "⬇️", stream=fluxo)
    barra.update(50)
    linha = fluxo.getvalue().lstrip("\r")
    assert ui.largura_celulas(linha) <= 39


# -- regressões do Devin #218 ----------------------------------------------


def test_versao_com_barra_sanitizada_sem_subpasta(tmp_path):
    dl = _dl(tmp_path)
    nome = dl.track_basename(_track(version="Radio/Club Mix"), _album(), multi_disc=False)
    assert nome == "02. Song (Radio／Club Mix)"
    assert "/" not in nome
    video = Video(
        id=7,
        title="Clip",
        version="Radio/Club Mix",
        artist=Artist(name="Ana"),
        artists=[Artist(name="Ana", type="MAIN")],
        release_date="2026-01-01",
    )
    nome_video = dl.video_filename(video)
    assert nome_video.count("Radio／Club Mix") == 1
    assert "/" not in nome_video


def test_palavra_do_titulo_nao_esconde_versao(tmp_path):
    dl = _dl(tmp_path)
    nome = dl.track_basename(_track(title="Live Forever", version="Live"), _album(), multi_disc=False)
    assert nome == "02. Live Forever (Live)"


def test_versao_na_ocorrencia_do_titulo_nao_do_artista(tmp_path):
    dl = _dl(tmp_path, track_format="{track_artist} - {track_title_base}")
    track = _track(title="One", version="Live")
    track.artist = Artist(name="One Direction", type="MAIN")
    track.artists = [Artist(name="One Direction", type="MAIN")]
    assert dl.track_basename(track, _album(), multi_disc=False) == "One Direction - One (Live)"


def test_organize_template_sem_titulo_mantem_versao(tmp_path):
    import struct

    from tidal_dl.biblioteca.library_organizer import metadata_for_file

    arquivo = tmp_path / "Song.flac"
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    arquivo.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    from ultra_core.tags import gravar_tags

    from tidal_dl.tags.metadata import vocabulario_tidal

    gravar_tags(
        str(arquivo),
        {"TITLE": ["Song (Live) 🅴"], "ARTIST": ["Ana"], "ALBUM": ["Alb"], "TRACKNUMBER": ["2"]},
        vocabulario=vocabulario_tidal(),
    )
    attrs = metadata_for_file(str(arquivo))
    assert attrs["_versao_faixa"] == "Live"
    assert attrs["track_title_base"] == "Song"
    destino, _pasta = _destination(
        str(tmp_path),
        str(arquivo),
        attrs,
        "{release_type}/{album_artist} - {album_title} ({year}) [{quality_tag}]",
        "{track_id}",
    )
    assert destino.endswith("(Live) 🅴.flac")


def test_titulo_ja_com_sufixo_da_versao_nao_duplica(tmp_path):
    dl = _dl(tmp_path)
    assert (
        dl.track_basename(_track(title="Song (Live)", version="Live"), _album(), multi_disc=False)
        == "02. Song (Live)"
    )
    video = Video(
        id=7,
        title="Clip [Live]",
        version="Live",
        artist=Artist(name="Ana"),
        artists=[Artist(name="Ana", type="MAIN")],
        release_date="2026-01-01",
    )
    assert dl.video_filename(video).count("Live") == 1


def test_template_com_precisao_preserva_titulo_e_versao(tmp_path):
    dl = _dl(tmp_path, track_format="{track_number}. {track_title_base:.12}")
    nome = dl.track_basename(_track(version="Live"), _album(), multi_disc=False)
    assert nome == "02. Song (Live)"
    assert "TITULOCOMVER" not in nome


def test_organize_track_title_com_version_separada(tmp_path):
    attrs = {
        "artist": "Ana",
        "album_artist": "Ana",
        "album_title": "Alb",
        "album_title_base": "Alb",
        "track_title": "Song",
        "track_title_base": "Song",
        "track_number": 2,
        "disc_number": 1,
        "disc_count": 1,
        "year": "2026",
        "release_type": "Album",
        "quality_tag": "FLAC 24/48",
        "explicit": False,
        "_evidencia_explicita": False,
        "_versao_faixa": "Live",
        "_artista_pasta": "Ana",
    }
    destino, _pasta = _destination(
        str(tmp_path),
        str(tmp_path / "origem.flac"),
        attrs,
        "{release_type}/{album_artist} - {album_title} ({year}) [{quality_tag}]",
        "{track_number}. {track_title}",
    )
    assert destino.endswith("02. Song (Live).flac")


def test_precisao_que_ocupa_titulo_nao_apaga_versao(tmp_path):
    dl = _dl(tmp_path, track_format="{track_title_base:.20}")
    live = dl.track_basename(_track(title="Dancing in the Night", version="Live"), _album(), multi_disc=False)
    remix = dl.track_basename(
        _track(title="Dancing in the Night", version="Remix"), _album(), multi_disc=False
    )
    assert live == "Dancing in the Night (Live)"
    assert remix == "Dancing in the Night (Remix)"


def test_hifen_interno_nao_e_separador_de_versao(tmp_path):
    dl = _dl(tmp_path)
    assert (
        dl.track_basename(_track(title="Re-Live", version="Live"), _album(), multi_disc=False)
        == "02. Re-Live (Live)"
    )
    assert (
        dl.track_basename(_track(title="Song - Live", version="Live"), _album(), multi_disc=False)
        == "02. Song (Live)"
    )


def test_organize_versao_no_titulo_e_campo_version(tmp_path):
    base = {
        "artist": "Ana",
        "album_artist": "Ana",
        "album_title": "Alb",
        "album_title_base": "Alb",
        "track_number": 2,
        "disc_number": 1,
        "disc_count": 1,
        "year": "2026",
        "release_type": "Album",
        "quality_tag": "FLAC 24/48",
        "explicit": False,
        "_evidencia_explicita": False,
        "_artista_pasta": "Ana",
    }
    pasta = "{release_type}/{album_artist} - {album_title} ({year}) [{quality_tag}]"
    destino, _ = _destination(
        str(tmp_path),
        str(tmp_path / "a.flac"),
        {
            **base,
            "track_title": "Live Forever (Live)",
            "track_title_base": "Live Forever",
            "_versao_faixa": "Live",
        },
        pasta,
        "{track_title}",
    )
    assert destino.endswith("Live Forever (Live).flac")
    destino, _ = _destination(
        str(tmp_path),
        str(tmp_path / "b.flac"),
        {**base, "track_title": "Song", "track_title_base": "Song", "_versao_faixa": "Live"},
        pasta,
        "{track_title} ({version})",
    )
    assert destino.endswith("Song (Live).flac")
    assert destino.count("(Live)") == 1


def test_travessao_sem_espacos_e_separador(tmp_path):
    dl = _dl(tmp_path)
    assert (
        dl.track_basename(_track(title="Song—Live", version="Live"), _album(), multi_disc=False)
        == "02. Song (Live)"
    )


def test_version_abreviado_mantem_versao_completa_no_titulo(tmp_path):
    dl = _dl(tmp_path, track_format="{track_title} ({version:.4})")
    paris = dl.track_basename(_track(version="Live at Paris"), _album(), multi_disc=False)
    roma = dl.track_basename(_track(version="Live at Rome"), _album(), multi_disc=False)
    assert paris != roma
    assert "Live at Paris" in paris and "Live at Rome" in roma


def test_version_alinhado_nao_duplica(tmp_path):
    dl = _dl(tmp_path, track_format="{track_title} ({version:>8})")
    nome = dl.track_basename(_track(version="Live"), _album(), multi_disc=False)
    assert nome.count("Live") == 1


def test_organize_extrai_versao_apos_travessao(tmp_path):
    import struct

    from ultra_core.tags import gravar_tags

    from tidal_dl.biblioteca.library_organizer import metadata_for_file
    from tidal_dl.tags.metadata import vocabulario_tidal

    arquivo = tmp_path / "Song.flac"
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    arquivo.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    gravar_tags(
        str(arquivo),
        {"TITLE": ["Song—Live at Paris"], "ARTIST": ["Ana"], "ALBUM": ["Alb"]},
        vocabulario=vocabulario_tidal(),
    )
    attrs = metadata_for_file(str(arquivo))
    assert attrs["_versao_faixa"] == "Live at Paris"


def test_organize_hifen_espacado_e_titulo_nao_versao(tmp_path):
    import struct

    from ultra_core.tags import gravar_tags

    from tidal_dl.biblioteca.library_organizer import metadata_for_file
    from tidal_dl.tags.metadata import vocabulario_tidal

    for titulo, esperado in (
        ("Love - Hate", ""),
        ("Song - Part II (Live)", "Live"),
        ("Song — Live (2024)", "Live (2024)"),
        ("Song (Live — 2024)", "Live — 2024"),
        ("Song (Intro) — Live (2024)", "Live (2024)"),
        ("Song (Intro) — Part II (Live)", "Live"),
        ("Song — Live in Paris (Acoustic)", "Live in Paris (Acoustic)"),
    ):
        arquivo = tmp_path / f"{titulo}.flac"
        info = (
            struct.pack(">HH", 4096, 4096)
            + (0).to_bytes(3, "big")
            + (0).to_bytes(3, "big")
            + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
            + bytes(16)
        )
        arquivo.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
        gravar_tags(
            str(arquivo),
            {"TITLE": [titulo], "ARTIST": ["Ana"], "ALBUM": ["Alb"]},
            vocabulario=vocabulario_tidal(),
        )
        assert metadata_for_file(str(arquivo))["_versao_faixa"] == esperado


def test_padrao_config_com_version_e_custom_preservado(tmp_path):
    from tidal_dl.configuracao.settings import TidalDLSettings

    padrao = TidalDLSettings()
    assert "({version})" in padrao.track_format
    assert "({version})" in padrao.multiple_disc_track_format
    dl = _dl(tmp_path, track_format=padrao.track_format)
    assert dl.track_basename(_track(version="Live", explicit=True), _album(), multi_disc=False) == (
        "02. Song (Live) 🅴"
    )
    assert dl.track_basename(_track(), _album(), multi_disc=False) == "02. Song"
    cfg = tmp_path / "config.ini"
    cfg.write_text(
        "[tidal]\ndirectory = /tmp/musica\ntrack_format = {track_title_base}\n",
        encoding="utf-8",
    )
    assert TidalDLSettings.from_config(str(cfg)).track_format == "{track_title_base}"


def test_organize_version_nao_e_a_do_album(tmp_path):
    attrs = {
        "artist": "Ana",
        "album_artist": "Ana",
        "album_title": "Alb",
        "album_title_base": "Alb",
        "track_title": "Song",
        "track_title_base": "Song",
        "track_number": 2,
        "disc_number": 1,
        "disc_count": 1,
        "year": "2026",
        "release_type": "Album",
        "quality_tag": "FLAC 24/48",
        "explicit": False,
        "_evidencia_explicita": False,
        "_versao_faixa": "",
        "version": "Deluxe",
        "_artista_pasta": "Ana",
    }
    destino, _ = _destination(
        str(tmp_path),
        str(tmp_path / "a.flac"),
        attrs,
        "{release_type}/{album_artist} - {album_title} ({year}) [{quality_tag}]",
        "{track_number}. {track_title_base} ({version}) {explicit}",
    )
    assert destino.endswith("02. Song.flac")


def test_title_base_com_version_abreviado_diferencia(tmp_path):
    dl = _dl(tmp_path, track_format="{track_title_base} ({version:.4})")
    paris = dl.track_basename(
        _track(title="Song - Live at Paris", version="Live at Paris"), _album(), multi_disc=False
    )
    roma = dl.track_basename(
        _track(title="Song - Live at Rome", version="Live at Rome"), _album(), multi_disc=False
    )
    assert paris != roma
