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


# --- Paridade reversa com os reforços devin do qobuz PR #95 (2026-12-23) ---


def test_album_aninhado_em_scans_nao_e_arte_do_externo(tmp_path):
    # devin qobuz PR #95: Scans com faixas próprias é outro álbum; a capa
    # dele não acompanha o álbum externo (antes a exceção de subpasta de
    # arte levava a capa do aninhado junto).
    raiz, pasta = _biblioteca(tmp_path)
    scans = pasta / "Scans"
    _flac(scans / "solto.flac", {"ALBUM": "Outro"})  # sem TITLE
    (scans / "cover.jpg").write_bytes(b"capa do outro")
    (pasta / "cover.jpg").write_bytes(b"capa deste")

    resultado = _organize(raiz, tmp_path)
    destino = _destino(resultado)
    assert os.path.isfile(os.path.join(destino, "cover.jpg"))
    assert (scans / "cover.jpg").read_bytes() == b"capa do outro"
    assert (scans / "solto.flac").is_file()
    assert not os.path.exists(os.path.join(destino, "Scans"))
    assert any("aninhado" in a["reason"] for a in resultado["avisos"])


def test_ativo_do_disco_segue_para_pasta_canonica(tmp_path):
    # devin qobuz PR #95: cover em "Disc 1" recriava "Disc 1" ao lado do
    # "CD 01" canônico das faixas.
    raiz = tmp_path / "musica"
    pasta = raiz / "album-velho"
    _flac(pasta / "Disc 1" / "velha1.flac", _tags("Um", "1", DISCNUMBER="1", DISCTOTAL="2"))
    _flac(pasta / "Disc 2" / "velha2.flac", _tags("Dois", "1", DISCNUMBER="2", DISCTOTAL="2"))
    (pasta / "Disc 1" / "cover.jpg").write_bytes(b"x")

    resultado = _organize(raiz, tmp_path)
    assert resultado["errors"] == 0
    album = os.path.dirname(_destino(resultado))
    assert os.path.isfile(os.path.join(album, "CD 01", "01. Um.flac"))
    assert os.path.isfile(os.path.join(album, "CD 01", "cover.jpg"))
    assert not os.path.exists(os.path.join(album, "Disc 1"))
    assert not pasta.exists()


def test_entre_volumes_falha_na_copia_nao_deixa_destino_truncado(tmp_path, monkeypatch):
    # devin qobuz PR #95: shutil.move direto no nome final deixava cópia
    # truncada bloqueando o destino após a reversão.
    import errno
    import shutil as shutil_mod

    from tidal_dl.biblioteca import library_organizer as organizer

    origem = tmp_path / "origem.flac"
    origem.write_bytes(b"audio completo")
    destino = tmp_path / "outro-volume" / "destino.flac"
    rename_real = os.rename

    def rename_exdev(src, dst):
        if os.path.abspath(dst) == os.path.abspath(destino):
            raise OSError(errno.EXDEV, "outro volume")
        return rename_real(src, dst)

    def copia_que_falha(src, dst, *args, **kwargs):
        with open(dst, "wb") as fh:
            fh.write(b"truncado")
        raise OSError(errno.ENOSPC, "sem espaço")

    monkeypatch.setattr(organizer.os, "rename", rename_exdev)
    monkeypatch.setattr(shutil_mod, "copy2", copia_que_falha)
    with pytest.raises(OSError):
        organizer._move_no_replace(str(origem), str(destino))
    assert origem.read_bytes() == b"audio completo"  # original intacto
    assert not destino.exists()  # nada truncado no nome final
    assert list(destino.parent.iterdir()) == []  # temporário limpo


def test_entre_volumes_copia_integral_publica_sem_sobrescrever(tmp_path, monkeypatch):
    import errno

    from tidal_dl.biblioteca import library_organizer as organizer

    origem = tmp_path / "origem.flac"
    origem.write_bytes(b"audio completo")
    destino = tmp_path / "outro-volume" / "destino.flac"
    rename_real = os.rename

    def rename_exdev(src, dst):
        if os.path.abspath(dst) == os.path.abspath(destino):
            raise OSError(errno.EXDEV, "outro volume")
        return rename_real(src, dst)

    monkeypatch.setattr(organizer.os, "rename", rename_exdev)
    organizer._move_no_replace(str(origem), str(destino))
    assert destino.read_bytes() == b"audio completo"
    assert not origem.exists()
    assert [p.name for p in destino.parent.iterdir()] == ["destino.flac"]


def test_faixa_symlink_fica_e_nao_vira_copia(tmp_path):
    # devin qobuz PR #95 rodada 2: entre volumes a cópia seguiria o link e
    # o undo devolveria arquivo comum. Link nunca é movido nem apagado.
    raiz, pasta = _biblioteca(tmp_path)
    referencia = tmp_path / "referencia.flac"
    _flac(referencia, _tags("Dois", "2"))
    (pasta / "velha2.flac").unlink()
    try:
        os.symlink(referencia, pasta / "velha2.flac")
    except (OSError, NotImplementedError):
        pytest.skip("sem symlink neste sistema")
    (pasta / "cover.jpg").write_bytes(b"x")

    resultado = _organize(raiz, tmp_path)
    destino = _destino(resultado)
    assert os.path.isfile(os.path.join(destino, "01. Um.flac"))
    assert os.path.islink(pasta / "velha2.flac")  # continua link, no lugar
    assert os.path.realpath(pasta / "velha2.flac") == os.path.realpath(referencia)
    assert (pasta / "cover.jpg").is_file()  # álbum parcial: capa fica
    assert resultado["skipped_tracks"] == 1
    assert resultado["errors"] == 0  # preservar link é aviso, não falha
    assert any("link simbólico" in a["reason"] for a in resultado["avisos"])

    desfeito = undo_run(str(tmp_path / "config"), "last")
    assert desfeito["restored"] >= 1
    assert os.path.islink(pasta / "velha2.flac")


def test_album_aninhado_so_com_link_mantem_a_capa(tmp_path):
    # devin qobuz PR #95 rodada 3: álbum aninhado só de links sumia do
    # índice de pastas com áudio e a capa dele ia para o álbum externo.
    raiz, pasta = _biblioteca(tmp_path)
    referencia = tmp_path / "referencia.flac"
    _flac(referencia, _tags("Solto", "1", ALBUM="Outro"))
    scans = pasta / "Scans"
    scans.mkdir()
    try:
        os.symlink(referencia, scans / "01.flac")
    except (OSError, NotImplementedError):
        pytest.skip("sem symlink neste sistema")
    (scans / "cover.jpg").write_bytes(b"capa do aninhado")

    resultado = _organize(raiz, tmp_path)
    destino = _destino(resultado)
    assert os.path.isfile(os.path.join(destino, "01. Um.flac"))
    assert (scans / "cover.jpg").read_bytes() == b"capa do aninhado"
    assert os.path.islink(scans / "01.flac")
    assert not os.path.exists(os.path.join(destino, "Scans"))


@pytest.mark.parametrize("relativo", [True, False])
def test_link_para_faixa_que_moveria_bloqueia_album(tmp_path, relativo):
    # devin qobuz PR #95 rodada 3: mover a faixa referenciada quebraria o
    # link preservado; o álbum bloqueia e nada se move.
    raiz, pasta = _biblioteca(tmp_path)
    alvo = "velha1.flac" if relativo else str(pasta / "velha1.flac")
    try:
        os.symlink(alvo, pasta / "atalho.flac")
    except (OSError, NotImplementedError):
        pytest.skip("sem symlink neste sistema")

    resultado = _organize(raiz, tmp_path)
    assert resultado["moved"] == 0
    assert resultado["errors"] >= 1
    assert (pasta / "velha1.flac").is_file()
    assert (pasta / "velha2.flac").is_file()
    assert os.path.islink(pasta / "atalho.flac")
    assert any("não quebrar o link" in e["reason"] for e in resultado["error_details"])


def test_biblioteca_por_symlink_atalho_para_faixa_bloqueia(tmp_path):
    # devin qobuz PR #95 rodada 4: raiz acessada por link simbólico — o
    # alvo resolvido do atalho tem o prefixo físico, a origem planejada
    # o do link; sem realpath dos dois lados o bloqueio não encontrava.
    raiz_real, pasta = _biblioteca(tmp_path)
    try:
        os.symlink("velha1.flac", pasta / "atalho.flac")
        raiz_link = tmp_path / "musica-link"
        os.symlink(raiz_real, raiz_link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("sem symlink neste sistema")

    resultado = _organize(raiz_link, tmp_path)
    assert resultado["moved"] == 0
    assert resultado["errors"] >= 1
    assert (pasta / "velha1.flac").is_file()
    assert os.path.islink(pasta / "atalho.flac")


def test_renomeacao_so_de_caixa_nao_bloqueia_atalho(tmp_path, monkeypatch):
    # devin qobuz PR #95 rodada 4: em volume que ignora caixa (APFS),
    # trocar só a capitalização mantém o atalho válido; não bloqueia. O
    # helper é dublado para simular o volume insensível neste sistema.
    from tidal_dl.biblioteca import library_organizer as organizer

    raiz = tmp_path / "musica"
    pasta = raiz / "Art" / "Alb"
    _flac(pasta / "01. faixa.flac", _tags("Faixa", "1"))
    try:
        os.symlink("01. faixa.flac", pasta / "favorita.flac")
    except (OSError, NotImplementedError):
        pytest.skip("sem symlink neste sistema")
    monkeypatch.setattr(organizer, "_so_muda_caixa", lambda _o, _d: True)

    resultado = _organize(raiz, tmp_path, folder_format="{album_artist}/{album_title}")
    assert resultado["errors"] == 0
    assert (pasta / "01. Faixa.flac").is_file()
    assert os.path.islink(pasta / "favorita.flac")


def test_destinos_diferentes_na_mesma_pasta_bloqueiam_sem_mover_capa(tmp_path):
    # Paridade qobuz PR #95 (já valia aqui): faixas da mesma pasta com
    # álbuns/destinos diferentes — não dá para saber de quem é a capa; o
    # álbum inteiro bloqueia, nada parcial.
    raiz = tmp_path / "musica"
    pasta = raiz / "album-velho"
    _flac(pasta / "velha1.flac", _tags("Um", "1"))
    _flac(pasta / "velha2.flac", _tags("Dois", "1", ALBUM="Outro"))
    (pasta / "cover.jpg").write_bytes(b"x")

    resultado = _organize(raiz, tmp_path)
    assert resultado["errors"] >= 1 and resultado["moved"] == 0
    assert (pasta / "velha1.flac").is_file()
    assert (pasta / "velha2.flac").is_file()
    assert (pasta / "cover.jpg").is_file()


def test_conflito_caixa_insensivel_bloqueia_sem_perder(tmp_path):
    # Paridade qobuz PR #95 (já valia aqui): destinos que só diferem na
    # caixa colidem em Windows/APFS; bloqueia sem perder faixa.
    raiz = tmp_path / "musica"
    pasta = raiz / "album-velho"
    _flac(pasta / "velha1.flac", _tags("Um", "1"))
    _flac(pasta / "velha2.flac", _tags("UM", "1"))

    resultado = _organize(raiz, tmp_path)
    assert resultado["errors"] >= 1 and resultado["moved"] == 0
    assert (pasta / "velha1.flac").is_file()
    assert (pasta / "velha2.flac").is_file()


def test_multi_disco_qualidade_mista_uma_pasta_de_album(tmp_path):
    # Paridade qobuz PR #95 (já valia aqui): agregado do álbum inteiro
    # (não por pasta física de disco) — qualidade mista entre discos gera
    # uma pasta só, sem bloquear o álbum.
    raiz = tmp_path / "musica"
    pasta = raiz / "album-velho"

    def flac_bits(caminho, tags, bits, taxa):
        info = (
            struct.pack(">HH", 4096, 4096)
            + (0).to_bytes(3, "big")
            + (0).to_bytes(3, "big")
            + ((taxa << 44) | (1 << 41) | ((bits - 1) << 36)).to_bytes(8, "big")
            + bytes(16)
        )
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
        gravar_tags(str(caminho), tags)

    flac_bits(pasta / "CD 01" / "velha1.flac", _tags("Um", "1", DISCNUMBER="1", DISCTOTAL="2"), 16, 44100)
    flac_bits(pasta / "CD 02" / "velha2.flac", _tags("Dois", "1", DISCNUMBER="2", DISCTOTAL="2"), 24, 96000)
    (pasta / "cover.jpg").write_bytes(b"x")

    resultado = _organize(raiz, tmp_path, folder_format="{album_artist}/{album_title} [{quality_tag}]")
    assert resultado["errors"] == 0
    albuns = {
        os.path.dirname(os.path.dirname(m["destination"]))
        for m in resultado["changes"]
        if m["tipo"] == "faixa"
    }
    assert len(albuns) == 1  # uma pasta só, com a qualidade mista real
    album = albuns.pop()
    assert "24" in album and "96" in album and "16" in album and "44.1" in album
    assert os.path.isfile(os.path.join(album, "cover.jpg"))
    assert not pasta.exists()


def test_entre_volumes_link_legado_continua_link(tmp_path, monkeypatch):
    # devin PR #139: diário antigo (antes de faixa link ficar) no undo
    # entre volumes — copy2 seguiria o link e restauraria cópia comum.
    import errno

    from tidal_dl.biblioteca import library_organizer as organizer

    referencia = tmp_path / "referencia.flac"
    referencia.write_bytes(b"audio de referencia")
    rename_real = os.rename

    def rename_exdev(src, dst):
        raise OSError(errno.EXDEV, "outro volume")

    monkeypatch.setattr(organizer.os, "rename", rename_exdev)
    for nome, alvo in (("valido.flac", str(referencia)), ("quebrado.flac", "/sumiu/faixa.flac")):
        origem = tmp_path / "origem" / nome
        origem.parent.mkdir(exist_ok=True)
        try:
            os.symlink(alvo, origem)
        except (OSError, NotImplementedError):
            pytest.skip("sem symlink neste sistema")
        destino = tmp_path / "outro-volume" / nome
        organizer._move_no_replace(str(origem), str(destino))
        assert os.path.islink(destino)
        # Windows pode devolver o alvo com prefixo de caminho estendido.
        lido = os.readlink(destino).removeprefix("\\\\?\\")
        assert os.path.normpath(lido) == os.path.normpath(alvo)
        assert not os.path.lexists(origem)
    assert referencia.read_bytes() == b"audio de referencia"
    assert rename_real is not None


def test_link_alvo_com_grafia_diferente_bloqueia(tmp_path, monkeypatch):
    # devin PR #139: no APFS que ignora caixa o alvo do link pode ter
    # grafia diferente da faixa; a identidade da entrada confirma o
    # bloqueio sem casefold indiscriminado. samefile é dublado para
    # simular o volume insensível neste sistema.
    raiz, pasta = _biblioteca(tmp_path)
    try:
        os.symlink("VELHA1.flac", pasta / "atalho.flac")
    except (OSError, NotImplementedError):
        pytest.skip("sem symlink neste sistema")
    samefile_real = os.path.samefile

    def samefile_apfs(a, b):
        if {os.path.basename(a), os.path.basename(b)} == {"atalho.flac", "velha1.flac"}:
            return True
        return samefile_real(a, b)

    monkeypatch.setattr(os.path, "samefile", samefile_apfs)
    resultado = _organize(raiz, tmp_path)
    assert resultado["moved"] == 0
    assert (pasta / "velha1.flac").is_file()
    assert os.path.islink(pasta / "atalho.flac")
    assert any("não quebrar o link" in e["reason"] for e in resultado["error_details"])


def test_ativo_disco_ambiguo_fica_com_aviso(tmp_path):
    # devin PR #139: subpasta com faixas de vários discos — a última
    # faixa decidia o CD da capa pela ordem dos nomes.
    raiz = tmp_path / "musica"
    pasta = raiz / "album-velho"
    _flac(pasta / "Disc 1" / "a.flac", _tags("Um", "1", DISCNUMBER="1", DISCTOTAL="2"))
    _flac(pasta / "Disc 1" / "z.flac", _tags("Dois", "1", DISCNUMBER="2", DISCTOTAL="2"))
    (pasta / "Disc 1" / "cover.jpg").write_bytes(b"x")

    resultado = _organize(raiz, tmp_path)
    assert resultado["errors"] == 0
    album = os.path.dirname(_destino(resultado))
    assert os.path.isfile(os.path.join(album, "CD 01", "01. Um.flac"))
    assert os.path.isfile(os.path.join(album, "CD 02", "01. Dois.flac"))
    assert (pasta / "Disc 1" / "cover.jpg").is_file()  # ambíguo: fica
    assert not os.path.exists(os.path.join(album, "CD 01", "cover.jpg"))
    assert not os.path.exists(os.path.join(album, "CD 02", "cover.jpg"))
    assert any("vários discos" in a["reason"] for a in resultado["avisos"])


def test_hardlink_de_faixa_organizada_nao_bloqueia_outro_album(tmp_path):
    # devin PR #139: samefile compara o arquivo, não a entrada — atalho
    # para faixa já organizada não bloqueia o hardlink dela em outro
    # álbum, que continua válido pelo nome que fica.
    raiz = tmp_path / "musica"
    pasta_a = raiz / "Art" / "Alb"
    _flac(pasta_a / "01. Um.flac", _tags("Um", "1"))
    pasta_b = raiz / "album-velho"
    pasta_b.mkdir(parents=True)
    try:
        os.link(pasta_a / "01. Um.flac", pasta_b / "original.flac")
        os.symlink(pasta_a / "01. Um.flac", pasta_a / "atalho.flac")
    except (OSError, NotImplementedError):
        pytest.skip("sem hardlink/symlink neste sistema")

    resultado = _organize(raiz, tmp_path, folder_format="{album_artist}/{album_title}")
    # O hardlink tem as mesmas tags: o destino dele é o arquivo já
    # organizado, então bloqueia por destino ocupado — nunca pela regra
    # do link, que aponta para a entrada que fica.
    assert resultado["moved"] == 0
    assert not any("não quebrar o link" in e["reason"] for e in resultado["error_details"])
    assert any("destino já existe" in e["reason"] for e in resultado["error_details"])
    assert (pasta_a / "01. Um.flac").is_file()
    assert os.path.islink(pasta_a / "atalho.flac")


def test_link_alvo_unicode_decomposto_bloqueia(tmp_path, monkeypatch):
    # devin PR #139: no APFS, acento composto e decomposto são a mesma
    # entrada; o índice normaliza NFC antes de confirmar a identidade.
    # samefile é dublado para simular o volume insensível neste sistema.
    import unicodedata

    raiz, pasta = _biblioteca(tmp_path)
    (pasta / "velha1.flac").rename(pasta / "Café.flac")
    alvo_nfd = unicodedata.normalize("NFD", "Café.flac")
    try:
        os.symlink(alvo_nfd, pasta / "atalho.flac")
    except (OSError, NotImplementedError):
        pytest.skip("sem symlink neste sistema")
    samefile_real = os.path.samefile

    def samefile_apfs(a, b):
        if {os.path.basename(a), os.path.basename(b)} == {"atalho.flac", "Café.flac"}:
            return True
        return samefile_real(a, b)

    monkeypatch.setattr(os.path, "samefile", samefile_apfs)
    resultado = _organize(raiz, tmp_path)
    assert resultado["moved"] == 0
    assert (pasta / "Café.flac").is_file()
    assert any("não quebrar o link" in e["reason"] for e in resultado["error_details"])


def test_hardlink_caixa_distinta_volume_sensivel_nao_bloqueia(tmp_path):
    # Paridade com o qobuz PR #96 (devin): em volume sensível à caixa,
    # duas entradas hardlink que só diferem na caixa são entradas
    # distintas — atalho para a que já está no nome correto continua
    # válido quando a outra renomeia, mesmo com samefile confirmando o
    # mesmo arquivo.
    raiz = tmp_path / "musica"
    pasta = raiz / "Art" / "Alb"
    _flac(pasta / "01. Um.FLAC", _tags("Um", "1"))
    try:
        os.link(pasta / "01. Um.FLAC", pasta / "01. um.flac")
        os.symlink("01. Um.FLAC", pasta / "favorita.flac")
    except (OSError, NotImplementedError):
        pytest.skip("sem hardlink/symlink neste sistema")
    if not {"01. Um.FLAC", "01. um.flac"} <= set(os.listdir(pasta)):
        pytest.skip("volume ignora caixa: entradas distintas não coexistem")

    resultado = _organize(raiz, tmp_path, folder_format="{album_artist}/{album_title}")
    assert resultado["errors"] == 0
    assert resultado["moved"] == 1
    assert (pasta / "01. Um.flac").is_file()  # renomeada (extensão preservada)
    assert (pasta / "01. Um.FLAC").is_file()  # entrada do atalho, intacta
    assert os.path.islink(pasta / "favorita.flac")
    assert os.path.exists(pasta / "favorita.flac")  # atalho continua válido


def test_letras_caixa_distinta_bloqueia_so_o_album(tmp_path):
    # Devin PR #142: liberada a renomeação do hardlink, duas letras que
    # só diferem na caixa não podem ser confundidas — o destino
    # "01. Um.lrc" está ocupado por entrada distinta que não sai do
    # lugar, então o álbum bloqueia no plano (sem abortar/reverter os
    # outros álbuns na execução).
    raiz = tmp_path / "musica"
    pasta = raiz / "Art" / "Alb"
    _flac(pasta / "01. Um.FLAC", _tags("Um", "1"))
    try:
        os.link(pasta / "01. Um.FLAC", pasta / "01. um.flac")
        os.symlink("01. Um.FLAC", pasta / "favorita.flac")
    except (OSError, NotImplementedError):
        pytest.skip("sem hardlink/symlink neste sistema")
    if not {"01. Um.FLAC", "01. um.flac"} <= set(os.listdir(pasta)):
        pytest.skip("volume ignora caixa: entradas distintas não coexistem")
    (pasta / "01. um.lrc").write_text("letra que moveria", encoding="utf-8")
    (pasta / "01. Um.lrc").write_text("letra que fica", encoding="utf-8")
    outro = raiz / "velho" / "outro"
    _flac(outro / "velha.flac", _tags("Outra", "1", ALBUM="Outro"))

    resultado = _organize(raiz, tmp_path, folder_format="{album_artist}/{album_title}")
    # Álbum do conflito intacto, com erro de destino ocupado...
    assert (pasta / "01. um.flac").is_file()
    assert (pasta / "01. Um.lrc").read_text(encoding="utf-8") == "letra que fica"
    assert any("destino já existe" in e["reason"] for e in resultado["error_details"])
    # ...e o outro álbum organizado normalmente.
    assert (raiz / "Art" / "Outro" / "01. Outra.flac").is_file()


def test_capa_pasta_so_muda_caixa_apfs_nao_bloqueia(tmp_path):
    # Devin PR #142 rodada 2: no APFS que ignora caixa, "alb" e "Alb"
    # são a mesma pasta; a capa com o mesmo nome é a própria entrada
    # planejada, não um destino ocupado por terceiro.
    raiz = tmp_path / "musica"
    pasta = raiz / "Art" / "alb"
    _flac(pasta / "velha.flac", _tags("Um", "1"))
    (pasta / "cover.jpg").write_bytes(b"capa")
    try:
        # Alias da mesma pasta, como alb/Alb no APFS que ignora caixa.
        os.symlink(pasta, raiz / "Art" / "Alb", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("sem symlink neste sistema")
    resultado = _organize(raiz, tmp_path, folder_format="{album_artist}/{album_title}")
    assert resultado["errors"] == 0
    assert (raiz / "Art" / "Alb" / "01. Um.flac").is_file()
    assert (raiz / "Art" / "Alb" / "cover.jpg").read_bytes() == b"capa"


def test_troca_pasta_so_caixa_apfs_desfaz(tmp_path):
    # Devin PR #142 rodada 3: troca de nomes em alb com destinos em
    # Alb (mesma pasta no APFS) organiza, e o undo tem que reconhecer
    # que quem ocupa cada origem é a outra faixa, que sai na primeira
    # fase — sem acusar conflito nas duas.
    raiz = tmp_path / "musica"
    pasta = raiz / "Art" / "alb"
    _flac(pasta / "01. Um.flac", _tags("Dois", "2"))
    _flac(pasta / "02. Dois.flac", _tags("Um", "1"))
    try:
        os.symlink(pasta, raiz / "Art" / "Alb", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("sem symlink neste sistema")

    resultado = _organize(raiz, tmp_path, folder_format="{album_artist}/{album_title}")
    assert resultado["errors"] == 0
    assert resultado["moved"] == 2
    desfeito = undo_run(str(tmp_path / "config"), "last")
    assert desfeito is not None
    assert desfeito.get("conflict", 0) == 0
    assert desfeito["restored"] == 2
    assert (pasta / "01. Um.flac").is_file()
    assert (pasta / "02. Dois.flac").is_file()


def test_troca_caixa_windows_undo_sem_conflito(tmp_path, monkeypatch):
    # Devin PR #142 rodada 4: no NTFS que ignora caixa, a origem
    # "01. um.flac" resolve para a entrada "01. Um.flac" da outra
    # faixa da troca; o undo reconhece a mesma entrada (grafia da
    # origem ausente na listagem + samefile) em vez de acusar
    # conflito nas duas. Simulado sobre volume sensível com dry-run.
    raiz = tmp_path / "musica"
    pasta = raiz / "Art" / "Alb"
    _flac(pasta / "01. um.flac", _tags("Dois", "2"))
    _flac(pasta / "02. Dois.flac", _tags("Um", "1"))
    resultado = _organize(raiz, tmp_path, folder_format="{album_artist}/{album_title}")
    assert resultado["errors"] == 0
    assert (pasta / "01. Um.flac").is_file()
    origem = str(pasta / "01. um.flac")
    lexists_real = os.path.lexists
    samefile_real = os.path.samefile
    monkeypatch.setattr(os.path, "lexists", lambda p: True if str(p) == origem else lexists_real(p))
    monkeypatch.setattr(
        os.path,
        "samefile",
        lambda a, b: (
            True
            if {os.path.basename(a), os.path.basename(b)} == {"01. um.flac", "01. Um.flac"}
            else samefile_real(a, b)
        ),
    )
    previa = undo_run(str(tmp_path / "config"), "last", dry_run=True)
    assert previa is not None
    assert previa.get("conflict", 0) == 0
    assert previa["would_restore"] == 2
