"""Lote 2 da paridade qobuz × tidal (divergências que quebram hábito)."""

from __future__ import annotations

import argparse
import json
import os
import stat
from pathlib import Path

from tidal_dl.commands import build_parser, normalizar_ui
from tidal_dl.settings import TidalDLSettings


def _parse(*argv):
    return build_parser().parse_args(list(argv))


def test_ui_densidade_e_layout_antigo_mapeia():
    assert normalizar_ui("compact") == ("compact", None)
    assert normalizar_ui("cartao") == (None, "cartao")
    assert normalizar_ui("tabela", "compacto") == (None, "compacto")
    args = _parse("--ui", "compact", "dl", "x")
    assert args.ui == "compact"
    args = _parse("dl", "x", "--ui", "tabela")
    st = TidalDLSettings().apply_args(args)
    assert st.interactive_layout == "tabela"
    args = _parse("dl", "x", "--layout", "cartao", "--ui", "comfortable")
    st = TidalDLSettings().apply_args(args)
    assert st.interactive_layout == "cartao"


def test_log_level_critical_e_max_workers_padrao_3(capsys):
    assert _parse("--log-level", "CRITICAL", "doctor").log_level == "CRITICAL"
    import io

    parser = build_parser()
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    saida = io.StringIO()
    sub.choices["dl"].print_help(saida)
    ajuda = saida.getvalue()
    assert "padrão: 3" in ajuda
    assert "Chaves de formato" in ajuda or "playlist_title" in ajuda


def test_config_sem_acao_e_show_e_reset_assistente(tmp_path, capsys):
    from tidal_dl import cli

    cfg = tmp_path / "config.ini"
    paths = {"config_file": str(cfg)}
    args = argparse.Namespace(acao=None, show=False, reset=False, json=False)
    assert cli._cmd_config_acao(args, paths) == 0
    assert "CONFIG" in capsys.readouterr().out
    args = argparse.Namespace(acao="reset", show=False, reset=False, json=False)
    assert cli._cmd_config_acao(args, paths) is None


def test_config_completar_json_e_painel(tmp_path, capsys):
    from tidal_dl import cli

    cfg = tmp_path / "config.ini"
    paths = {"config_file": str(cfg)}
    args = argparse.Namespace(acao="completar", show=False, reset=False, json=True)
    assert cli._cmd_config_acao(args, paths) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["secao"] == "tidal"
    assert isinstance(dados["acrescentadas"], dict)
    assert "multiple_disc_prefix" in dados["acrescentadas"]
    texto = cfg.read_text(encoding="utf-8")
    assert "multiple_disc_one_dir" in texto
    assert "continuous_track_numbers" in texto
    assert "only_synced_lyrics" in texto


def test_update_check_json_e_instala_com_yes(capsys):
    from tidal_dl.atualizacao import cmd_update

    args = argparse.Namespace(check=True, json=True, yes=False)
    assert cmd_update(args, buscar=lambda timeout=0: "999.0.0", modo="pip") == 10
    dados = json.loads(capsys.readouterr().out)
    assert dados["atualizar"] is True and dados["instalacao"] == "pip"
    rodados = []
    args = argparse.Namespace(check=False, json=False, yes=True)
    rc = cmd_update(
        args,
        buscar=lambda: "999.0.0",
        modo="pipx",
        rodar=lambda c: rodados.append(c) or 0,
    )
    assert rc == 0
    assert rodados == [["pipx", "upgrade", "tidal-dl-ultra"]]
    # Sem -y e sem confirmação, não instala.
    rodados.clear()
    rc = cmd_update(
        argparse.Namespace(check=False, json=False, yes=False),
        buscar=lambda: "999.0.0",
        modo="pipx",
        rodar=lambda c: rodados.append(c) or 0,
        perguntar=lambda _t: False,
    )
    assert rc == 0 and rodados == []


def test_doctor_fix_chmod_e_pasta(tmp_path):
    from tidal_dl import doctor

    cfg = tmp_path / "config.ini"
    cfg.write_text("[tidal]\n", encoding="utf-8")
    os.chmod(cfg, 0o644)
    pasta = tmp_path / "musica"
    fixes = doctor.apply_fixes(config_file=str(cfg), directory=str(pasta))
    assert pasta.is_dir()
    if os.name == "posix":
        # chmod 600 não existe no Windows (ACL): lá o fix de permissão
        # nem é tentado e só a pasta entra.
        assert stat.S_IMODE(os.stat(cfg).st_mode) == 0o600
        assert {f.name for f in fixes} == {"Permissão do config", "Pasta de downloads"}
    else:
        assert {f.name for f in fixes} == {"Pasta de downloads"}


def test_default_limit_e_sort_date():
    args = _parse("search", "-l", "7", "-sd", "termo")
    assert args.limit == 7 and args.sort_date is True
    from tidal_dl.core import TidalDL

    dl = TidalDL.__new__(TidalDL)
    dl.settings = TidalDLSettings(default_limit=42)
    assert dl._limite_busca() == 42
    assert dl._limite_busca(5) == 5


def test_tui_criterios_e_sentinelas():
    from tidal_dl.core import (
        NAV_ARTIST,
        NAV_HOME,
        NAV_NEW_SEARCH,
        TECLAS_ORDENACAO,
        proximo_criterio,
    )

    assert proximo_criterio("relevancia") == "data_desc"
    assert proximo_criterio("qualidade") == "relevancia"
    assert TECLAS_ORDENACAO == {"a": "titulo", "y": "data_desc", "Y": "data_asc"}
    assert len({NAV_NEW_SEARCH, NAV_HOME, NAV_ARTIST}) == 3


def test_title_explicito_e_copyright_sem_na():
    from tidal_dl.metadata import build_tags
    from tidal_dl.models import Album, Stream, Track

    track = Track(id=1, title="Song", explicit=True, copyright="n/a")
    album = Album(id=2, title="Alb", copyright="n/a")
    tags = build_tags(track, album, Stream(track_id=1, quality="LOSSLESS", codec="flac", urls=[]))
    assert tags["TITLE"] == "Song 🅴"
    assert "COPYRIGHT" not in tags


def test_m3u8_formato_unico(tmp_path):
    from tidal_dl.downloader import Downloader
    from tidal_dl.models import Track

    track = Track(id=1, title="Song", explicit=True, duration=61)
    track.artists = []
    arquivo = tmp_path / "a.flac"
    arquivo.write_bytes(b"x")
    caminho = Downloader.escrever_m3u8(str(tmp_path), "Mix", [(track, str(arquivo))])
    texto = Path(caminho).read_text(encoding="utf-8")
    assert "#EXTINF:61, " in texto and "Song 🅴" in texto
    assert texto.endswith("\n")


def test_progress_json_canonico(capsys):
    from tidal_dl.downloader import emitir_progresso

    emitir_progresso("faixa_iniciada", track_id=1, titulo="A", erro=None)
    linha = capsys.readouterr().out.strip()
    dados = json.loads(linha)
    assert dados["evento"] == "faixa_iniciada"
    assert isinstance(dados["ts"], float)
    assert "erro" not in dados


def test_track_basename_multi_disc_format():
    from tidal_dl.downloader import Downloader
    from tidal_dl.models import Album, Track

    dl = Downloader.__new__(Downloader)
    dl.settings = TidalDLSettings(
        track_format="{track_number} - {track_title}",
        multiple_disc_track_format="{disc_number}-{track_number} - {track_title}",
    )
    track = Track(id=1, title="Song", track_number=3, volume_number=2)
    album = Album(id=2, title="Alb")
    assert dl.track_basename(track, album, multi_disc=False).startswith("03")
    # Com subpasta de disco, quem diz o disco é a pasta e o nome é o
    # normal (lote 3, igual ao qobuz); o multiple_disc_track_format
    # nomeia com --multiple-disc-one-dir, sem subpasta.
    assert dl.track_basename(track, album, multi_disc=True).startswith("03")
    dl.settings.multiple_disc_one_dir = True
    assert "2-03" in dl.track_basename(track, album, multi_disc=True)
    dl.settings.multiple_disc_one_dir = False
    # Pasta de disco: prefixo e one-dir.
    dl.settings.multiple_disc_prefix = "Disco"
    assert dl._pasta_faixa("/m", track, True).endswith("Disco 02")
    dl.settings.multiple_disc_one_dir = True
    assert dl._pasta_faixa("/m", track, True) == "/m"


def test_home_tem_sessao_e_aviso_update(tmp_path, capsys, monkeypatch):
    from tidal_dl import welcome

    monkeypatch.setenv("TIDAL_DL_NO_UPDATE_CHECK", "1")
    paths = {
        "credentials_file": str(tmp_path / "cred.json"),
        "tidal_db": str(tmp_path / "tidal.db"),
        "config_file": str(tmp_path / "config.ini"),
    }
    welcome.print_welcome(build_parser(), paths, TidalDLSettings(), nova_versao="999.0.0")
    saida = capsys.readouterr().out
    assert "Sessão" in saida and "Login:" in saida
    assert "999.0.0" in saida


def test_search_canonico_e_aliases():
    assert _parse("search", "termo").command == "search"
    assert _parse("search").command == "search"
    assert _parse("interactive").command == "interactive"
    assert _parse("i").command == "i"
    assert _parse("fun").command == "fun"
    assert _parse("cfg").command == "cfg"
    assert _parse("upgrade", "--check").command == "upgrade"
