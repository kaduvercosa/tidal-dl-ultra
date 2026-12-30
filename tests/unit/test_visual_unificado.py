"""Snapshots do desenho único (ultra-core 0.6) nos modos principais.

A auditoria visual mostrou o tags do tidal agarrado e sem cor (caixa-título
vazia de 48 colunas + pares soltos + faixa alterada sem cor). Estes testes
fixam o desenho novo: painel com conteúdo de 72 colunas, legenda, bloco por
faixa com respiro, alterada verde ``[+]`` com diff, resumo explicado com
comando em accent e vocabulário igual ao qobuz (Paralelismo/Resumo/Erros).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import struct

import pytest
from tidal_dl.commands import build_parser
from tidal_dl.settings import TidalDLSettings
from tidal_dl.tags_cmd import cmd_tags

from tidal_dl import cli, ui

pytestmark = pytest.mark.unit

ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _sem_ansi(texto: str) -> str:
    return ANSI.sub("", texto)


def _flac(caminho, tags: dict) -> str:
    # Tag crua via mutagen: gravar pelo núcleo já normalizaria (ex.:
    # "A, B" viraria dois valores) e o dry-run não teria diff p/ mostrar.
    from mutagen.flac import FLAC

    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    audio = FLAC(str(caminho))
    for chave, valor in tags.items():
        audio[chave] = [valor]
    audio.save()
    return str(caminho)


def _args(**kwargs):
    base = dict(
        DIR=None,
        dry_run=False,
        offline=False,
        limit=None,
        max_workers=None,
        resume=False,
        incremental=False,
        undo=None,
        undo_list=False,
        undo_force=False,
        no_undo=False,
        suggest_names=False,
        report=None,
        covers_only=False,
        tags_only=False,
        both=False,
        force_covers=False,
        multi_tags=None,
        force=False,
        refazer_pausas=False,
        provedor=None,
        lyrics_providers=None,
    )
    base.update(kwargs)
    return argparse.Namespace(**base)


@pytest.fixture(autouse=True)
def _terminal_80(monkeypatch):
    monkeypatch.setenv("COLUMNS", "80")
    ui.configure(quiet=False, verbose=False, color=True, largura=80)
    yield
    ui.configure(quiet=False, verbose=False, color=None, largura=None)


def test_tags_dry_run_desenho_unico(tmp_path, capsys):
    _flac(
        tmp_path / "01.flac",
        {
            "TITLE": "Um",
            "ARTIST": "A, B",
            "ALBUM": "Álbum",
            "TRACKNUMBER": "1",
            "TRACKTOTAL": "2",
        },
    )
    _flac(
        tmp_path / "02.flac",
        {
            "TITLE": "Dois",
            "ARTIST": "A",
            "ALBUM": "Álbum",
            "TRACKNUMBER": "2",
            "TRACKTOTAL": "2",
        },
    )
    settings = TidalDLSettings(multi_value_tags=True, max_workers=1)
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), dry_run=True, offline=True),
            directory=str(tmp_path),
            settings=settings,
        )
    )
    assert rc == 0
    bruto = capsys.readouterr().out
    out = _sem_ansi(bruto)
    # Painel com conteúdo dentro (nada de caixa vazia + pares soltos).
    assert "╭─ TAGS RETROATIVAS " in out
    assert "│ Pasta raiz" in out and "│ Paralelismo" in out
    assert "SIMULAÇÃO" in out
    # Legenda de cores e bloco por faixa com respiro (sem [+]/[-] antes do índice no tags).
    assert "Legenda das cores:" in out
    # Cabeçalho no início, um respiro antes e um depois do painel.
    assert out.startswith("\n╭─ TAGS RETROATIVAS ")
    assert "╯\n\n Legenda das cores:" in out
    assert "[01/02]" in out and "[+] [01/02]" not in out
    assert "[02/02]" in out and "[-] [02/02]" not in out and "[+] [02/02]" not in out
    assert "\n\n[01/02]" in out or "\n\n[02/02]" in out
    # Diff por campo do desenho único.
    assert "~ ARTIST:" in out
    assert "- 'A, B'" in out
    # Resumo explicado + comando de aplicar, vocabulário do qobuz.
    assert "Resumo da simulação:" in out
    assert "Arquivos analisados" in out and "Erros" in out
    assert "[i] Para aplicar de verdade:" in out
    assert "tidal-dl tags --offline" in out
    # Cor: accent no rótulo e no comando; verde na faixa alterada.
    assert ui.padrao.accent.escape in bruto
    assert "\x1b[32m" in bruto or "32m" in bruto


def test_tags_pasta_inexistente_rc_e_texto(tmp_path, capsys):
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path / "nada"), offline=True),
            directory=str(tmp_path),
            settings=TidalDLSettings(),
        )
    )
    assert rc == 1
    assert "A pasta não existe no dispositivo:" in capsys.readouterr().out


def test_tags_pasta_vazia_para_com_aviso(tmp_path, capsys):
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), dry_run=True, offline=True),
            directory=str(tmp_path),
            settings=TidalDLSettings(),
        )
    )
    assert rc == 0
    out = _sem_ansi(capsys.readouterr().out)
    assert "Nenhum arquivo de áudio encontrado" in out
    assert "Resumo" not in out


def test_lyrics_refazer_pausas_desenho_unico(tmp_path, capsys):
    from tidal_dl.lyrics_cmd import cmd_lyrics

    _flac(
        tmp_path / "01.flac",
        {
            "TITLE": "Um",
            "ARTIST": "A",
            "LYRICS": "[00:01.00] verso\n[00:05.00] ♪ ♪ ♪\n[00:09.00] outro",
        },
    )
    rc = asyncio.run(
        cmd_lyrics(
            _args(DIR=str(tmp_path), dry_run=True, refazer_pausas=True),
            directory=str(tmp_path),
            settings=TidalDLSettings(max_workers=1),
            http=object(),
        )
    )
    assert rc == 0
    out = _sem_ansi(capsys.readouterr().out)
    assert "╭─ LETRAS RETROATIVAS " in out
    assert "Legenda das cores:" in out
    assert "[1/1]" in out
    assert "Resumo:" in out
    assert "Simulação concluída: nada foi gravado." in out


def test_duplicates_e_stats_paineis_com_conteudo(tmp_path, capsys):
    from tidal_dl.duplicates_cmd import cmd_duplicates

    from tidal_dl import db

    _flac(tmp_path / "a.flac", {"TITLE": "Um", "ARTIST": "A", "ISRC": "BRXXX1"})
    _flac(tmp_path / "b.flac", {"TITLE": "Um", "ARTIST": "A", "ISRC": "BRXXX1"})
    rc = asyncio.run(
        cmd_duplicates(
            _args(),
            directory=str(tmp_path),
        )
    )
    out = _sem_ansi(capsys.readouterr().out)
    assert rc == 0
    assert "╭─ FAIXAS DUPLICADAS " in out and "│ Pasta" in out
    assert "Legenda das cores:" in out
    assert "Para tirar as sobras do caminho:" in out
    assert "tidal-dl duplicates --mover" in out

    banco = str(tmp_path / "tidal_dl.db")
    db.mark_downloaded(
        banco,
        1,
        "album",
        quality=4,
        saved_path="",
        artist="A",
        album="B",
        release_date="2021-01-01",
        file_format="FLAC",
        bit_depth=24,
        sampling_rate=96000,
    )
    assert cli.cmd_stats({"tidal_db": banco}) == 0
    out = _sem_ansi(capsys.readouterr().out)
    for painel in ("BIBLIOTECA", "QUALIDADE DE ÁUDIO", "FORMATOS", "PERÍODO", "TOP ARTISTAS"):
        assert f"╭─ {painel} " in out
    assert "FLAC" in out and "(100%)" in out


def test_home_ordem_inicio_rapido_e_dicas(tmp_path, capsys):
    from tidal_dl import __version__, welcome

    paths = {
        "config_file": str(tmp_path / "config.ini"),
        "credentials_file": str(tmp_path / "credentials.json"),
        "tidal_db": str(tmp_path / "tidal_dl.db"),
    }
    welcome.print_welcome(
        build_parser(),
        paths,
        TidalDLSettings(),
        nova_versao="",
    )
    out = _sem_ansi(capsys.readouterr().out)
    assert f"v{__version__}" in out
    assert f"tidal-dl v{__version__}" not in out
    assert "Início rápido" in out
    assert " -r" in out  # prog pode ser "python3 -m tidal_dl" no teste
    assert "configura conta, pasta e qualidade" in out
    # Ordem dos comandos igual à do qobuz.
    posicoes = [
        out.index(f"\n│ {nome}")
        for nome in (
            "search",
            "dl",
            "lyrics",
            "tags",
            "stats",
            "inspect",
            "doctor",
            "config",
            "duplicates",
            "cleanup",
            "completion",
        )
    ]
    assert posicoes == sorted(posicoes)
    assert "<comando> -h" in out
    assert "Sessão" in out and "Login:" in out


def test_versao_da_home_centralizada_em_cinza(monkeypatch):
    from tidal_dl import __version__, welcome

    monkeypatch.setattr(welcome.ui.padrao, "c", lambda codigo: codigo)
    linhas = welcome._logo_com_versao(40).splitlines()
    ultima = linhas[-1]
    sem_ansi = _sem_ansi(ultima)
    texto = f"v{__version__}"
    assert sem_ansi.strip() == texto
    assert sem_ansi.index(texto) == (40 - len(texto)) // 2
    assert len(sem_ansi) == (40 - len(texto)) // 2 + len(texto)
    assert "\x1b[38;5;245m" in ultima


def test_config_show_dois_paineis_e_true_false(tmp_path, capsys):
    cfg = str(tmp_path / "config.ini")
    assert cli._config_show(cfg, TidalDLSettings()) == 0
    out = _sem_ansi(capsys.readouterr().out)
    assert "╭─ CONFIGURAÇÃO " in out
    assert "╭─ [tidal] " in out
    assert "Banco de downloads" in out and "Catálogo" in out
    assert "(vazio)" in out
    assert " true" in out or " false" in out
    assert " True" not in out and " False" not in out
    assert "⚙" not in out


def test_doctor_titulo_sem_emoji(tmp_path, capsys):
    from tidal_dl import doctor

    resultados = [
        doctor.Check(doctor.PASS, "Python", "3.12"),
        doctor.Check(doctor.WARN, "Login", "não logado (rode `tidal-dl login`)"),
    ]
    assert doctor.render(resultados) == 0
    out = _sem_ansi(capsys.readouterr().out)
    assert "Doctor · saúde do ambiente" in out
    assert "Próximos passos" in out and "Resumo" in out


def test_erro_argparse_pt_br_com_lista_legivel(capsys):
    parser = build_parser()
    with pytest.raises(SystemExit) as exc:
        parser.parse_args(["comandoquenaoexiste"])
    assert exc.value.code == 2
    erro = capsys.readouterr().err
    out = _sem_ansi(erro)
    assert "comando inválido: 'comandoquenaoexiste'" in out
    assert "Uso:" in out and "Comandos:" in out
    assert "invalid choice" not in out
    assert max(len(linha) for linha in out.splitlines()) <= 80
    # Cor no rótulo/comando quando a cor está ligada.
    assert ui.padrao.accent.escape in erro


def test_ajuda_h_em_pt_br(capsys):
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["dl", "-h"])
    out = _sem_ansi(capsys.readouterr().out)
    assert "mostra a ajuda geral (ou de um comando)" in out
    assert "show this help message" not in out
    assert "URL_OU_ARQUIVO" in out


def test_sem_cor_sem_ansi(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    ui.configure(color=False)
    try:
        _flac(tmp_path / "01.flac", {"TITLE": "Um", "ARTIST": "A, B"})
        rc = asyncio.run(
            cmd_tags(
                _args(DIR=str(tmp_path), dry_run=True, offline=True),
                directory=str(tmp_path),
                settings=TidalDLSettings(multi_value_tags=True),
            )
        )
    finally:
        ui.configure(color=True)
    assert rc == 0
    assert "\x1b[" not in capsys.readouterr().out


def test_dependencia_ultra_core_0106():
    raiz = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    with open(os.path.join(raiz, "pyproject.toml"), encoding="utf-8") as fh:
        assert "ultra-core>=0.10.6,<0.11" in fh.read()
