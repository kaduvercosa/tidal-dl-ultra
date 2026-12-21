"""Flag legada ``--find-duplicates [PASTA]`` na raiz, espelho do qobuz.

No qobuz-dl-ultra a flag varre a pasta agrupando por assinatura
(Chromaprint/AcoustID anunciado; na prática o híbrido MD5 do FLAC ->
ID/ISRC -> metadados, com aviso quando o ``fpcalc`` falta) e sai 0 em
qualquer resultado da varredura. Aqui o fingerprint acústico de verdade
entra quando o extra ``duplicates`` (pyacoustid) e o programa ``fpcalc``
existem; sem um dos dois (a-Shell), avisa com a instrução de instalação
e degrada para o mesmo híbrido do subcomando ``duplicates`` -- nunca
aborta nem exige nada compilado.

O fingerprint é trocado por dublês: nenhum áudio real é decodificado.
"""

import asyncio
import sys
from types import SimpleNamespace

import pytest
from tidal_dl.commands import build_parser

from tidal_dl import cli, duplicates_cmd

pytestmark = pytest.mark.unit


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("HOME", str(tmp_path))
    from tidal_dl.settings import TidalDLSettings
    from tidal_dl.utils import get_config_paths

    TidalDLSettings().save(get_config_paths()["config_file"])


def _criar(tmp_path, *nomes):
    caminhos = []
    for nome in nomes:
        destino = tmp_path / nome
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(b"x")
        caminhos.append(str(destino))
    return caminhos


def _assinaturas(monkeypatch, por_nome):
    def fake(caminho, acustico):
        nome = caminho.replace("\\", "/").rsplit("/", 1)[-1]
        return por_nome[nome]

    monkeypatch.setattr(duplicates_cmd, "_assinatura", fake)


def _sem_acustico(monkeypatch, motivo="ambos"):
    monkeypatch.setattr(duplicates_cmd, "_acustico_disponivel", lambda: (False, motivo))


# ---------------------------------------------------------------- parser


def test_parser_flag_sem_pasta_usa_default():
    assert build_parser().parse_args(["--find-duplicates"]).find_duplicates == "DEFAULT"


def test_parser_flag_com_pasta():
    ns = build_parser().parse_args(["--find-duplicates", "/musicas"])
    assert ns.find_duplicates == "/musicas"
    assert ns.command is None


def test_parser_flag_ausente_e_none():
    assert build_parser().parse_args([]).find_duplicates is None


def test_ajuda_da_raiz_menciona_chromaprint(capsys):
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--help"])
    assert "--find-duplicates" in capsys.readouterr().out


# ---------------------------------------------------------------- varredura


def test_pasta_vazia_sai_zero(tmp_path, monkeypatch, capsys):
    _sem_acustico(monkeypatch)
    assert run(duplicates_cmd.cmd_find_duplicates(str(tmp_path))) == 0
    assert "Nenhum arquivo de áudio encontrado" in capsys.readouterr().out


def test_pasta_inexistente_sai_zero_como_no_qobuz(tmp_path, monkeypatch, capsys):
    _sem_acustico(monkeypatch)
    assert run(duplicates_cmd.cmd_find_duplicates(str(tmp_path / "nao-existe"))) == 0
    assert "Nenhum arquivo de áudio encontrado" in capsys.readouterr().out


def test_sem_duplicatas(tmp_path, monkeypatch, capsys):
    _sem_acustico(monkeypatch)
    _criar(tmp_path, "a.flac", "b.flac")
    _assinaturas(monkeypatch, {"a.flac": "fp:1", "b.flac": "fp:2"})
    assert run(duplicates_cmd.cmd_find_duplicates(str(tmp_path))) == 0
    assert "Nenhuma faixa duplicada encontrada." in capsys.readouterr().out


def test_agrupa_e_lista_os_caminhos(tmp_path, monkeypatch, capsys):
    _sem_acustico(monkeypatch)
    a, b, _c = _criar(tmp_path, "a.flac", "sub/b.flac", "c.mp3")
    _assinaturas(monkeypatch, {"a.flac": "fp:1", "b.flac": "fp:1", "c.mp3": "fp:2"})
    assert run(duplicates_cmd.cmd_find_duplicates(str(tmp_path))) == 0
    saida = capsys.readouterr().out
    assert "1 grupo(s) de duplicatas encontrados (1 arquivo(s) redundante(s))" in saida
    # O caminho completo quebra na largura do painel e, com o tmp longo
    # do macOS (/private/var/folders/...), o próprio nome do arquivo
    # parte entre linhas: compara sem bordas/quebras/espaços.
    compacta = "".join(saida.replace("│", " ").split())
    assert "a.flac" in compacta and "b.flac" in compacta


def test_m4a_tambem_varre_e_duplicatas_e_pulado(tmp_path, monkeypatch, capsys):
    # Formatos do tidal (FLAC/MP3/M4A, como o sync-db) e a pasta de sobras
    # do subcomando `duplicates` fora da varredura.
    _sem_acustico(monkeypatch)
    _criar(tmp_path, "a.m4a", "b.M4A", "_duplicatas/c.m4a", "capa.jpg")
    _assinaturas(monkeypatch, {"a.m4a": "k", "b.M4A": "k"})
    assert run(duplicates_cmd.cmd_find_duplicates(str(tmp_path))) == 0
    assert "1 grupo(s)" in capsys.readouterr().out


def test_ilegiveis_sao_pulados_e_contados(tmp_path, monkeypatch, capsys):
    _sem_acustico(monkeypatch)
    _criar(tmp_path, "a.flac", "b.flac", "ruim.flac")
    _assinaturas(monkeypatch, {"a.flac": "k", "b.flac": "k", "ruim.flac": None})
    assert run(duplicates_cmd.cmd_find_duplicates(str(tmp_path))) == 0
    saida = capsys.readouterr().out
    assert "Ignorados" in saida and "falha total de leitura" in saida
    assert "1 grupo(s)" in saida


def test_progresso_a_cada_25_arquivos(tmp_path, monkeypatch, capsys):
    _sem_acustico(monkeypatch)
    nomes = [f"{i:03d}.flac" for i in range(26)]
    _criar(tmp_path, *nomes)
    _assinaturas(monkeypatch, {n: f"unico:{n}" for n in nomes})
    assert run(duplicates_cmd.cmd_find_duplicates(str(tmp_path))) == 0
    saida = capsys.readouterr().out
    assert "[25/26] processados..." in saida and "[26/26] processados..." in saida


# ------------------------------------------------- degradação sem a ferramenta


def test_sem_extra_e_sem_fpcalc_avisa_e_degrada(tmp_path, monkeypatch, capsys):
    _sem_acustico(monkeypatch, "ambos")
    _criar(tmp_path, "a.flac", "b.flac")
    _assinaturas(monkeypatch, {"a.flac": "k", "b.flac": "k"})
    assert run(duplicates_cmd.cmd_find_duplicates(str(tmp_path))) == 0
    saida = capsys.readouterr().out
    assert "pip install 'tidal-dl-ultra[duplicates]'" in saida
    assert "fpcalc" in saida
    assert "1 grupo(s)" in saida  # degradou, não abortou


def test_so_sem_fpcalc_avisa_o_programa(tmp_path, monkeypatch, capsys):
    _sem_acustico(monkeypatch, "fpcalc")
    _criar(tmp_path, "a.flac")
    _assinaturas(monkeypatch, {"a.flac": "k"})
    assert run(duplicates_cmd.cmd_find_duplicates(str(tmp_path))) == 0
    saida = capsys.readouterr().out
    assert "libchromaprint-tools" in saida
    assert "pip install" not in saida


def test_so_sem_extra_avisa_o_pip(tmp_path, monkeypatch, capsys):
    _sem_acustico(monkeypatch, "extra")
    _criar(tmp_path, "a.flac")
    _assinaturas(monkeypatch, {"a.flac": "k"})
    assert run(duplicates_cmd.cmd_find_duplicates(str(tmp_path))) == 0
    saida = capsys.readouterr().out
    assert "pip install 'tidal-dl-ultra[duplicates]'" in saida
    assert "libchromaprint-tools" not in saida


def test_disponibilidade_sem_acoustid_nem_fpcalc(monkeypatch):
    monkeypatch.setitem(sys.modules, "acoustid", None)
    monkeypatch.setattr(duplicates_cmd, "encontrar_binario", lambda nome: None)
    assert duplicates_cmd._acustico_disponivel() == (False, "ambos")


def test_disponibilidade_com_tudo(monkeypatch):
    monkeypatch.setitem(sys.modules, "acoustid", SimpleNamespace())
    monkeypatch.setattr(duplicates_cmd, "encontrar_binario", lambda nome: "/usr/bin/fpcalc")
    assert duplicates_cmd._acustico_disponivel() == (True, "")


# ------------------------------------------------------- fingerprint acústico


def _acoustid_falso(monkeypatch, por_nome):
    def fingerprint_file(caminho):
        nome = caminho.replace("\\", "/").rsplit("/", 1)[-1]
        valor = por_nome[nome]
        if valor is None:
            raise RuntimeError("fpcalc falhou")
        return 180.0, valor

    monkeypatch.setitem(sys.modules, "acoustid", SimpleNamespace(fingerprint_file=fingerprint_file))
    monkeypatch.setattr(duplicates_cmd, "encontrar_binario", lambda nome: "/usr/bin/fpcalc")


def test_chromaprint_agrupa_mesmo_com_tags_diferentes(tmp_path, monkeypatch, capsys):
    _acoustid_falso(monkeypatch, {"a.flac": b"AAAA", "b.mp3": b"AAAA", "c.flac": b"BBBB"})
    _criar(tmp_path, "a.flac", "b.mp3", "c.flac")
    # O híbrido diria que são todos diferentes: quem agrupou foi o áudio.
    monkeypatch.setattr(duplicates_cmd, "_fingerprint", lambda caminho: f"meta:{caminho}")
    assert run(duplicates_cmd.cmd_find_duplicates(str(tmp_path))) == 0
    saida = capsys.readouterr().out
    assert "1 grupo(s)" in saida
    assert "pip install" not in saida  # ferramenta presente: sem aviso


def test_falha_do_fpcalc_num_arquivo_cai_para_o_hibrido(tmp_path, monkeypatch, capsys):
    _acoustid_falso(monkeypatch, {"a.flac": None, "b.flac": None})
    _criar(tmp_path, "a.flac", "b.flac")
    monkeypatch.setattr(duplicates_cmd, "_fingerprint", lambda caminho: "meta:igual")
    assert run(duplicates_cmd.cmd_find_duplicates(str(tmp_path))) == 0
    assert "1 grupo(s)" in capsys.readouterr().out


# ---------------------------------------------------------------- CLI / raiz


def test_cli_flag_com_pasta_roda_sem_login(tmp_path, monkeypatch, capsys):
    _sem_acustico(monkeypatch)
    pasta = tmp_path / "musicas"
    pasta.mkdir()
    _criar(pasta, "a.flac", "b.flac")
    _assinaturas(monkeypatch, {"a.flac": "k", "b.flac": "k"})
    assert run(cli.async_main(["--find-duplicates", str(pasta)])) == 0
    assert "1 grupo(s)" in capsys.readouterr().out


def test_cli_flag_sem_pasta_usa_a_do_config(tmp_path, monkeypatch, capsys):
    _sem_acustico(monkeypatch)
    from tidal_dl.settings import TidalDLSettings
    from tidal_dl.utils import get_config_paths

    pasta = tmp_path / "biblioteca"
    pasta.mkdir()
    _criar(pasta, "a.flac", "b.flac")
    _assinaturas(monkeypatch, {"a.flac": "k", "b.flac": "k"})
    settings = TidalDLSettings()
    settings.directory = str(pasta)
    settings.save(get_config_paths()["config_file"])
    assert run(cli.async_main(["--find-duplicates"])) == 0
    assert "1 grupo(s)" in capsys.readouterr().out


def test_home_lista_a_flag_como_no_qobuz():
    from tidal_dl.welcome import FLAG_DESCRIPTIONS_PT

    assert FLAG_DESCRIPTIONS_PT["find_duplicates"] == (
        "acha faixas duplicadas por fingerprint de áudio (Chromaprint), não só tag"
    )


def test_doctor_conhece_acoustid_e_fpcalc(monkeypatch):
    from tidal_dl import doctor

    assert "acoustid" in doctor.OPTIONAL_MODULES
    monkeypatch.setattr(
        "tidal_dl.utils.encontrar_binario",
        lambda nome: "/usr/bin/fpcalc" if nome == "fpcalc" else None,
    )
    checks = {c.name: c for c in doctor.check_binaries()}
    assert checks["fpcalc"].level == doctor.PASS
    monkeypatch.setattr("tidal_dl.utils.encontrar_binario", lambda nome: None)
    checks = {c.name: c for c in doctor.check_binaries()}
    assert checks["fpcalc"].level == doctor.WARN
    assert "--find-duplicates" in checks["fpcalc"].detail
