"""Leitura local do relatório de saúde da biblioteca."""

import pytest

from tidal_dl import library_report as lr


def test_sem_letra_embutida_ou_externa_e_reportado(tmp_path, monkeypatch):
    audio = tmp_path / "01.flac"
    audio.write_bytes(b"fixture")
    tags = {
        "ARTIST": ["Artista"],
        "ALBUMARTIST": ["Artista"],
        "ALBUM": ["Álbum"],
        "TITLE": ["Faixa"],
        "DATE": ["2026"],
        "TRACKNUMBER": ["1"],
        "ISRC": ["US1234567890"],
        "TIDALTRACKID": ["123"],
        "TIDALALBUMID": ["456"],
    }
    from types import SimpleNamespace

    monkeypatch.setattr(
        "tidal_dl.tags.sessao.abrir_audio",
        lambda *_, **__: SimpleNamespace(tags=tags, capas=[]),
    )
    monkeypatch.setattr("tidal_dl.tags_cmd.extrair_ids", lambda *_: (None, None))

    assert "no_lyrics" in lr.inspect_file(str(audio))["issues"]
    lrc = tmp_path / "01.lrc"
    lrc.write_text("[00:01.00] letra", encoding="utf-8")
    assert "no_lyrics" not in lr.inspect_file(str(audio))["issues"]
    lrc.write_text("  \n\t\n", encoding="utf-8")
    assert "no_lyrics" in lr.inspect_file(str(audio))["issues"]


def test_html_da_revisao_mostra_achados_locais():
    html = lr.to_html(
        [],
        "/music",
        {
            "temporarios_abandonados": ["Album/track.flac.part"],
            "pastas_vazias": ["Album antigo"],
            "duplicatas": [["a.flac", "b.flac"]],
            "catalogo": {"pastas_analisadas": 3, "para_revisar": 1},
        },
    )
    assert "Temporários antigos" in html
    assert "Album antigo" in html
    assert "a.flac · b.flac" in html
    assert "pastas_analisadas: 3" in html


def test_relatorio_seguro_nao_sobrescreve_arquivo_existente(tmp_path):
    destination = tmp_path / "review.html"
    destination.write_text("conteúdo que deve ser preservado", encoding="utf-8")

    with pytest.raises(FileExistsError):
        lr.write_report([], str(destination), overwrite=False)
    assert destination.read_text(encoding="utf-8") == "conteúdo que deve ser preservado"
