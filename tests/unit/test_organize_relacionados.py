"""Organize: relacionados faixa/álbum e pasta vazia (desenho aprovado).

Relacionado da faixa (mesmo stem, sufixos ampliados, caixa-insensível)
acompanha e renomeia junto; relacionado do álbum conhecido acompanha
quando a pasta inteira muda; desconhecido/lixo de SO fica e avisa,
mantendo a pasta (decisão do Eduardo, 2026-12-23). Pasta esvaziada pela
execução (e pais vazios até, sem incluir, a raiz) é removida; dry-run
lista, journal registra removidas/criadas e o undo recria a origem e
limpa o destino vazio. Sem rede: FLAC mínimo com tags reais.
"""

import asyncio
import json
import os
import struct
from types import SimpleNamespace

import pytest
from tidal_dl.constants import DEFAULT_FOLDER, DEFAULT_TRACK
from tidal_dl.library_organizer import cmd_organize, organize_directory, undo_run
from ultra_core.tags import gravar_tags


def _flac(caminho, tags):
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    gravar_tags(str(caminho), tags)
    return caminho


def _tags(titulo="Um", numero="1", **extra):
    return {
        "TITLE": titulo,
        "ARTIST": "Art",
        "ALBUMARTIST": "Art",
        "ALBUM": "Alb",
        "TRACKNUMBER": numero,
        "TRACKTOTAL": "10",
        "DATE": "2020-01-01",
        **extra,
    }


def _biblioteca(tmp_path):
    """raiz/artista-velho/album-velho com 2 faixas; devolve (raiz, pasta)."""
    raiz = tmp_path / "musica"
    pasta = raiz / "artista-velho" / "album-velho"
    _flac(pasta / "velha1.flac", _tags("Um", "1"))
    _flac(pasta / "velha2.flac", _tags("Dois", "2"))
    return raiz, pasta


def _organize(raiz, tmp_path, **kwargs):
    return organize_directory(
        str(raiz),
        folder_format=kwargs.pop("folder_format", DEFAULT_FOLDER),
        track_format=kwargs.pop("track_format", DEFAULT_TRACK),
        journal_base=str(tmp_path / "config"),
        **kwargs,
    )


def _destino(resultado):
    faixa = next(m for m in resultado["changes"] if m["tipo"] == "faixa")
    return os.path.dirname(faixa["destination"])


def test_relacionados_faixa_album_e_pasta_vazia_com_undo(tmp_path):
    raiz, pasta = _biblioteca(tmp_path)
    # Da faixa: sufixos ampliados, caixa-insensível e capa da faixa.
    for nome in (
        "VELHA1.LRC",
        "velha1.cue",
        "velha1.log",
        "velha1.nfo",
        "velha1.missing.txt",
        "velha1.jpg",
        "velha2.txt",
    ):
        (pasta / nome).write_text("x", encoding="utf-8")
    # Do álbum: conhecidos, inclusive subpasta de arte preservada.
    for nome in (
        "cover.jpg",
        "canvas.mp4",
        ".streamrip.json",
        ".report.json",
        "report.html",
        "Alb - Tracklist.txt",
        "booklet.pdf",
        ".tidal-faixas.json",
        "03. Falta [INDISPONÍVEL].missing.txt",
    ):
        (pasta / nome).write_text("x", encoding="utf-8")
    (pasta / "Scans").mkdir()
    (pasta / "Scans" / "foto.png").write_bytes(b"x")

    previa = _organize(raiz, tmp_path, dry_run=True, show_files=True)
    assert previa["errors"] == 0 and previa["avisos"] == []
    assert previa["sidecars_faixa"] == 7
    assert previa["sidecars_album"] == 10
    assert previa["sidecars"] == 17
    seriam = {os.path.relpath(p, raiz) for p in previa["pastas_vazias_seriam_removidas"]}
    assert seriam == {
        os.path.join("artista-velho", "album-velho"),
        os.path.join("artista-velho", "album-velho", "Scans"),
        "artista-velho",
    }
    assert (pasta / "velha1.flac").exists()  # dry-run não move nem apaga

    resultado = _organize(raiz, tmp_path)
    destino = _destino(resultado)
    assert resultado["errors"] == 0
    for nome in (
        "01. Um.LRC",
        "01. Um.cue",
        "01. Um.log",
        "01. Um.nfo",
        "01. Um.missing.txt",
        "01. Um.jpg",
        "02. Dois.txt",
        "cover.jpg",
        "canvas.mp4",
        ".streamrip.json",
        ".report.json",
        "report.html",
        "Alb - Tracklist.txt",
        "booklet.pdf",
        ".tidal-faixas.json",
        "03. Falta [INDISPONÍVEL].missing.txt",
    ):
        assert os.path.isfile(os.path.join(destino, nome)), nome
    assert os.path.isfile(os.path.join(destino, "Scans", "foto.png"))
    # Pasta antiga e pai vazios somem; a raiz nunca.
    assert not pasta.exists()
    assert not (raiz / "artista-velho").exists()
    assert raiz.is_dir()
    assert len(resultado["pastas_vazias_removidas"]) == 3
    assert resultado["pastas_mantidas"] == []

    journal = json.loads(
        (tmp_path / "config" / "organize_undo" / resultado["run_id"] / "journal.json").read_text(
            encoding="utf-8"
        )
    )
    assert len(journal["pastas_removidas"]) == 3
    assert destino in journal["pastas_criadas"]
    assert {m["tipo"] for m in journal["moves"]} == {
        "faixa",
        "relacionado_faixa",
        "relacionado_album",
    }

    desfeito = undo_run(str(tmp_path / "config"), "last")
    assert desfeito["restored"] == resultado["moved"]
    assert desfeito["pastas_recriadas"] == 3
    assert desfeito["pastas_destino_removidas"] >= 2
    assert (pasta / "velha1.flac").is_file()
    assert (pasta / "VELHA1.LRC").is_file()
    assert (pasta / "Scans" / "foto.png").is_file()
    assert not os.path.exists(destino)  # destino vazio limpo no undo
    assert not (raiz / "Album").exists()


def test_desconhecido_e_lixo_so_ficam_e_avisam_mantendo_pasta(tmp_path):
    raiz, pasta = _biblioteca(tmp_path)
    (pasta / "cover.jpg").write_bytes(b"x")
    sobras = (
        ".DS_Store",
        "Thumbs.db",
        "desktop.ini",
        "velha1.flac.part",
        "desconhecido.xyz",
        "notas.docx",
        "letra-solta.lrc",
    )
    for nome in sobras:
        (pasta / nome).write_text("x", encoding="utf-8")
    (pasta / "Extras").mkdir()
    (pasta / "Extras" / "coisa.xyz").write_text("x", encoding="utf-8")

    previa = _organize(raiz, tmp_path, dry_run=True)
    assert previa["pastas_vazias_seriam_removidas"] == []
    assert {os.path.basename(a["source"]) for a in previa["avisos"]} == set(sobras) | {"coisa.xyz"}
    mantidas = {os.path.relpath(m["pasta"], raiz) for m in previa["pastas_mantidas"]}
    assert mantidas == {os.path.join("artista-velho", "album-velho"), "artista-velho"}

    resultado = _organize(raiz, tmp_path)
    destino = _destino(resultado)
    assert os.path.isfile(os.path.join(destino, "cover.jpg"))  # conhecido acompanha
    for nome in sobras:  # desconhecido/lixo: fica, nunca é movido nem apagado
        assert (pasta / nome).is_file(), nome
        assert not os.path.exists(os.path.join(destino, nome)), nome
    assert (pasta / "Extras" / "coisa.xyz").is_file()
    assert pasta.is_dir() and (raiz / "artista-velho").is_dir()
    assert resultado["pastas_vazias_removidas"] == []
    motivos = " ".join(m["motivo"] for m in resultado["pastas_mantidas"])
    assert ".DS_Store" in motivos
    razoes = " ".join(a["reason"] for a in resultado["avisos"])
    assert "lixo de sistema" in razoes and "desconhecido" in razoes


def test_aninhado_symlink_e_vazia_preexistente_ficam(tmp_path):
    raiz, pasta = _biblioteca(tmp_path)
    (pasta / "cover.jpg").write_bytes(b"x")
    aninhado = pasta / "outro-album"
    _flac(aninhado / "solto.flac", {"ALBUM": "Outro"})  # sem TITLE: bloqueia o dele
    (aninhado / "cover.jpg").write_bytes(b"y")
    (pasta / "vazia-antes").mkdir()
    try:
        os.symlink(pasta / "cover.jpg", pasta / "capa-link.jpg")
    except (OSError, NotImplementedError):
        pytest.skip("sem symlink neste sistema")

    resultado = _organize(raiz, tmp_path)
    destino = _destino(resultado)
    assert os.path.isfile(os.path.join(destino, "01. Um.flac"))
    assert os.path.isfile(os.path.join(destino, "cover.jpg"))
    # Aninhado não é relacionado deste álbum; symlink e vazia alheia ficam.
    assert (aninhado / "cover.jpg").is_file()
    assert (aninhado / "solto.flac").is_file()
    assert os.path.islink(pasta / "capa-link.jpg")
    assert (pasta / "vazia-antes").is_dir()
    assert pasta.is_dir()
    razoes = " ".join(a["reason"] for a in resultado["avisos"])
    assert "aninhado" in razoes and "link simbólico" in razoes


def test_so_renomeia_faixa_relacionado_renomeia_e_pasta_fica(tmp_path):
    raiz = tmp_path / "musica"
    pasta = raiz / "Art" / "Alb"
    _flac(pasta / "velha.flac", _tags())
    (pasta / "velha.cue").write_text("x", encoding="utf-8")
    (pasta / "cover.jpg").write_bytes(b"x")
    (pasta / "desconhecido.xyz").write_text("x", encoding="utf-8")

    resultado = _organize(raiz, tmp_path, folder_format="{album_artist}/{album_title}")
    assert resultado["errors"] == 0
    assert (pasta / "01. Um.flac").is_file()
    assert (pasta / "01. Um.cue").is_file()  # não fica órfão com stem velho
    assert (pasta / "cover.jpg").is_file()
    assert (pasta / "desconhecido.xyz").is_file()
    assert resultado["avisos"] == []  # pasta não muda: sem aviso à toa
    assert resultado["pastas_vazias_removidas"] == []
    assert resultado["sidecars_faixa"] == 1 and resultado["sidecars_album"] == 0


def test_raiz_da_biblioteca_nao_move_acompanhantes_nem_bloqueia(tmp_path):
    raiz = tmp_path / "musica"
    _flac(raiz / "velha.flac", _tags())
    (raiz / "cover.jpg").write_bytes(b"x")
    (raiz / "desconhecido.xyz").write_text("x", encoding="utf-8")

    resultado = _organize(raiz, tmp_path)
    assert resultado["errors"] == 0 and resultado["tracks"] == 1
    assert (raiz / "cover.jpg").is_file()
    assert (raiz / "desconhecido.xyz").is_file()
    assert raiz.is_dir()
    assert any("raiz da biblioteca" in a["reason"] for a in resultado["avisos"])


def test_multi_disco_ativos_do_pai_acompanham_e_pastas_somem(tmp_path):
    raiz = tmp_path / "musica"
    pasta = raiz / "album-velho"
    _flac(pasta / "CD 01" / "velha1.flac", _tags("Um", "1", DISCNUMBER="1", DISCTOTAL="2"))
    _flac(pasta / "CD 02" / "velha2.flac", _tags("Dois", "1", DISCNUMBER="2", DISCTOTAL="2"))
    (pasta / "cover.jpg").write_bytes(b"x")  # ativo na pasta-pai
    (pasta / "canvas.mp4").write_bytes(b"x")
    (pasta / "CD 01" / "velha1.lrc").write_text("x", encoding="utf-8")

    resultado = _organize(raiz, tmp_path)
    assert resultado["errors"] == 0
    destino = _destino(resultado)
    # destino é a pasta do disco da 1ª faixa; o álbum é o pai dela.
    album = os.path.dirname(destino)
    assert os.path.isfile(os.path.join(album, "cover.jpg"))
    assert os.path.isfile(os.path.join(album, "canvas.mp4"))
    assert os.path.isfile(os.path.join(album, "CD 01", "01. Um.lrc"))
    assert os.path.isfile(os.path.join(album, "CD 02", "01. Dois.flac"))
    assert not pasta.exists()


def test_destino_de_relacionado_ocupado_bloqueia_album(tmp_path):
    raiz, pasta = _biblioteca(tmp_path)
    (pasta / "cover.jpg").write_bytes(b"x")
    previa = _organize(raiz, tmp_path, dry_run=True)
    destino = _destino(previa)
    os.makedirs(destino)
    with open(os.path.join(destino, "cover.jpg"), "wb") as fh:
        fh.write(b"outro")

    resultado = _organize(raiz, tmp_path)
    assert resultado["errors"] >= 1 and resultado["moved"] == 0
    assert (pasta / "velha1.flac").is_file()  # nada parcial
    assert (pasta / "cover.jpg").read_bytes() == b"x"
    with open(os.path.join(destino, "cover.jpg"), "rb") as fh:
        assert fh.read() == b"outro"


def test_undo_journal_antigo_sem_pastas_nao_apaga_destino(tmp_path):
    raiz, pasta = _biblioteca(tmp_path)
    resultado = _organize(raiz, tmp_path)
    destino = _destino(resultado)
    journal_path = tmp_path / "config" / "organize_undo" / resultado["run_id"] / "journal.json"
    journal = json.loads(journal_path.read_text(encoding="utf-8"))
    for campo in ("pastas_criadas", "pastas_removidas", "pastas_seriam_removidas", "pastas_mantidas"):
        journal.pop(campo, None)
    journal_path.write_text(json.dumps(journal), encoding="utf-8")

    desfeito = undo_run(str(tmp_path / "config"), "last")
    assert desfeito["restored"] == resultado["moved"]
    assert (pasta / "velha1.flac").is_file()
    assert os.path.isdir(destino)  # sem registro, pasta alheia não é apagada


def test_cmd_resumo_separa_faixa_album_pastas_e_avisos(tmp_path, capsys):
    raiz, pasta = _biblioteca(tmp_path)
    (pasta / "velha1.cue").write_text("x", encoding="utf-8")
    (pasta / "cover.jpg").write_bytes(b"x")
    (pasta / ".DS_Store").write_text("x", encoding="utf-8")
    args = SimpleNamespace(
        DIR=str(raiz),
        dry_run=True,
        show_files=True,
        include_playlists=False,
        no_undo=False,
        undo=None,
        undo_list=False,
    )
    rc = asyncio.run(
        cmd_organize(
            args,
            directory=str(raiz),
            journal_base=str(tmp_path / "config"),
            folder_format=DEFAULT_FOLDER,
            track_format=DEFAULT_TRACK,
        )
    )
    assert rc == 0
    saida = capsys.readouterr().out
    assert "Relacionados da faixa" in saida
    assert "Relacionados do álbum" in saida
    assert "Pastas vazias que seriam removidas" in saida
    assert "Pastas mantidas com sobra" in saida
    assert ".DS_Store" in saida
    assert (pasta / "velha1.flac").exists()  # dry-run


def test_destino_symlink_quebrado_bloqueia_e_nao_e_trocado(tmp_path):
    # devin PR #137: exists() segue o link e via destino livre; o rename
    # substituía o link quebrado e o undo não o restaurava.
    raiz, pasta = _biblioteca(tmp_path)
    (pasta / "velha1.cue").write_text("x", encoding="utf-8")
    previa = _organize(raiz, tmp_path, dry_run=True)
    destino = _destino(previa)
    os.makedirs(destino)
    try:
        os.symlink("/disco-externo-desconectado/01. Um.cue", os.path.join(destino, "01. Um.cue"))
    except (OSError, NotImplementedError):
        pytest.skip("sem symlink neste sistema")

    resultado = _organize(raiz, tmp_path)
    assert resultado["errors"] >= 1 and resultado["moved"] == 0
    assert (pasta / "velha1.flac").is_file() and (pasta / "velha1.cue").is_file()
    assert os.path.islink(os.path.join(destino, "01. Um.cue"))


def test_capa_do_album_nao_vira_capa_de_faixa_cover(tmp_path):
    # devin PR #137: faixa ``Cover.flac`` roubava o ``cover.jpg`` do álbum.
    raiz = tmp_path / "musica"
    pasta = raiz / "Art" / "Alb"
    _flac(pasta / "Cover.flac", _tags())
    (pasta / "cover.jpg").write_bytes(b"capa do album")
    (pasta / "Cover.lrc").write_text("letra", encoding="utf-8")

    # Renomeação na mesma pasta: capa fica com o nome do álbum.
    resultado = _organize(raiz, tmp_path, folder_format="{album_artist}/{album_title}")
    assert resultado["errors"] == 0
    assert (pasta / "01. Um.flac").is_file()
    assert (pasta / "01. Um.lrc").is_file()
    assert (pasta / "cover.jpg").read_bytes() == b"capa do album"
    assert not (pasta / "01. Um.jpg").exists()

    # Mudança de pasta: capa acompanha como relacionado do álbum.
    resultado = _organize(raiz, tmp_path)
    destino = _destino(resultado)
    assert os.path.isfile(os.path.join(destino, "cover.jpg"))
    assert not os.path.exists(os.path.join(destino, "01. Um.jpg"))
    assert resultado["sidecars_album"] >= 1


def test_sidecar_unicode_casefold_comprimento_diferente(tmp_path):
    # devin PR #137: casefold de ﬀ vira ff (comprimento muda); cortar o
    # resto pelo tamanho do stem perdia o sidecar.
    raiz = tmp_path / "musica"
    pasta = raiz / "album-velho"
    _flac(pasta / "ﬀaixa.flac", _tags())
    (pasta / "FFAIXA.LRC").write_text("letra", encoding="utf-8")

    resultado = _organize(raiz, tmp_path)
    destino = _destino(resultado)
    assert resultado["errors"] == 0
    assert os.path.isfile(os.path.join(destino, "01. Um.LRC"))


def test_mp4_bruto_do_indice_acompanha_album_video_desconhecido_fica(tmp_path):
    # devin PR #137: MP4 bruto é áudio do álbum (.tidal-faixas.json);
    # vídeo fora do índice continua desconhecido e fica.
    raiz, pasta = _biblioteca(tmp_path)
    (pasta / ".tidal-faixas.json").write_text(json.dumps({"123": "03. Bruta.mp4"}), encoding="utf-8")
    (pasta / "03. Bruta.mp4").write_bytes(b"audio mp4")
    (pasta / "video-solto.mp4").write_bytes(b"video")

    resultado = _organize(raiz, tmp_path)
    destino = _destino(resultado)
    assert os.path.isfile(os.path.join(destino, "03. Bruta.mp4"))
    assert os.path.isfile(os.path.join(destino, ".tidal-faixas.json"))
    assert (pasta / "video-solto.mp4").is_file()
    assert any("video-solto.mp4" in a["source"] for a in resultado["avisos"])


def test_mp4_bruto_leva_letra_e_album_aninhado_so_mp4_fica(tmp_path):
    # devin PR #137 rodada 2: .lrc do MP4 indexado acompanha; álbum
    # aninhado só com MP4 indexado não é levado junto com o álbum-pai.
    raiz, pasta = _biblioteca(tmp_path)
    (pasta / ".tidal-faixas.json").write_text(json.dumps({"123": "03. Bruta.mp4"}), encoding="utf-8")
    (pasta / "03. Bruta.mp4").write_bytes(b"audio mp4")
    (pasta / "03. Bruta.lrc").write_text("letra", encoding="utf-8")
    aninhado = pasta / "Outro álbum"
    aninhado.mkdir()
    (aninhado / ".tidal-faixas.json").write_text(json.dumps({"456": "Duas.mp4"}), encoding="utf-8")
    (aninhado / "Duas.mp4").write_bytes(b"outro album")
    (aninhado / "cover.jpg").write_bytes(b"capa do outro")

    resultado = _organize(raiz, tmp_path)
    destino = _destino(resultado)
    assert os.path.isfile(os.path.join(destino, "03. Bruta.mp4"))
    assert os.path.isfile(os.path.join(destino, "03. Bruta.lrc"))
    assert (aninhado / "Duas.mp4").is_file()
    assert (aninhado / "cover.jpg").is_file()
    assert (aninhado / ".tidal-faixas.json").is_file()
    assert not os.path.exists(os.path.join(destino, "Outro álbum"))
    assert any("aninhado" in a["reason"] for a in resultado["avisos"])
