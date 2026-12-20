"""Regressão: ``accent_color`` nomeado/inválido nunca bloqueia comando.

``accent_color = red`` no config.ini levantava ``ErroConfig`` na
validação da tabela do ultra-core (só ``R;G;B``) e derrubava login,
``config show`` e qualquer comando que carrega as configurações com
código 2; a home degradava em silêncio para o azul-aço padrão. Nome
básico válido (EN/pt-BR) tem que ser aceito e aplicado; inválido cai
na cor padrão com aviso claro, sem bloquear nada.
"""

import asyncio

import pytest

from tidal_dl import cli, ui
from tidal_dl.configuracao import accent
from tidal_dl.configuracao.accent import normalizar_accent
from tidal_dl.configuracao.settings import TidalDLSettings


@pytest.fixture(autouse=True)
def _avisos_limpos():
    accent._AVISADOS.clear()
    yield
    accent._AVISADOS.clear()


@pytest.mark.parametrize(
    "bruto,esperado",
    [
        ("red", "255;0;0"),
        ("vermelho", "255;0;0"),
        ("VERMELHO", "255;0;0"),
        ("Blue", "0;0;255"),
        ("azul", "0;0;255"),
        ("verde", "0;128;0"),
        ("amarelo", "255;255;0"),
        ("ciano", "0;255;255"),
        ("laranja", "255;165;0"),
        ("rosa", "255;192;203"),
        ("roxo", "128;0;128"),
        ("cinza", "128;128;128"),
        ("salmão", "250;128;114"),
        ("salmao", "250;128;114"),
        ("azul-aço", "95;168;211"),
        ("95;168;211", "95;168;211"),
        ("255, 0, 0", "255;0;0"),
        ("", ""),
        ("   ", ""),
    ],
)
def test_normalizar_accent_nome_e_rgb(bruto, esperado):
    aplicado, aviso = normalizar_accent(bruto)
    assert aplicado == esperado
    assert aviso is None


@pytest.mark.parametrize("bruto", ["banana", "999;0;0", "1;2", "#ff0000"])
def test_normalizar_accent_invalido_cai_no_padrao_com_aviso(bruto):
    aplicado, aviso = normalizar_accent(bruto)
    assert aplicado == "95;168;211"
    assert aviso is not None
    assert "accent_color inválido" in aviso
    assert "cor padrão" in aviso


def _config(tmp_path, accent_color):
    cfg = tmp_path / "config.ini"
    cfg.write_text(
        f"[tidal]\ndirectory = {tmp_path}\nquality = 4\naccent_color = {accent_color}\n",
        encoding="utf-8",
    )
    return cfg


def test_from_config_red_aplica_vermelho_e_preserva_o_resto(tmp_path):
    cfg = _config(tmp_path, "red")
    st = TidalDLSettings.from_config(str(cfg))
    assert st.accent_color == "255;0;0"
    assert st.quality == 4  # o resto do config não se perde
    st.validate()  # não levanta
    assert st.accent_color == "255;0;0"
    # O arquivo do usuário não é reescrito pela resolução.
    assert "accent_color = red" in cfg.read_text(encoding="utf-8")


def test_from_config_invalido_padrao_com_aviso_uma_vez(tmp_path, capsys):
    cfg = _config(tmp_path, "banana-accent-teste")
    st = TidalDLSettings.from_config(str(cfg))
    assert st.accent_color == "95;168;211"
    assert st.quality == 4
    st.validate()  # inválido nunca bloqueia
    # Relê no mesmo comando: o aviso não se repete.
    TidalDLSettings.from_config(str(cfg))
    erro = capsys.readouterr().err
    assert erro.count("accent_color inválido") == 1
    assert "usando a cor padrão" in erro


def test_validate_direto_nome_e_invalido(capsys):
    st = TidalDLSettings(accent_color="vermelho")
    st.validate()
    assert st.accent_color == "255;0;0"
    st = TidalDLSettings(accent_color="cor-que-nao-existe")
    st.validate()  # não levanta
    assert st.accent_color == "95;168;211"
    assert "accent_color inválido" in capsys.readouterr().err


def _env_cli(monkeypatch, tmp_path, accent_color):
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    pasta = tmp_path / "tidal-dl"
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "config.ini").write_text(
        f"[tidal]\ndirectory = {tmp_path}\naccent_color = {accent_color}\n",
        encoding="utf-8",
    )


def test_config_show_red_nao_bloqueia_e_mostra_rgb(tmp_path, monkeypatch, capsys):
    _env_cli(monkeypatch, tmp_path, "red")
    assert asyncio.run(cli.async_main(["config", "show"])) == 0
    saida = capsys.readouterr()
    assert "255;0;0" in saida.out
    assert "inválido" not in saida.err


def test_config_show_invalido_nao_bloqueia_e_avisa_no_stderr(tmp_path, monkeypatch, capsys):
    _env_cli(monkeypatch, tmp_path, "banana-config-show")
    assert asyncio.run(cli.async_main(["config", "show", "--json"])) == 0
    saida = capsys.readouterr()
    # JSON limpo no stdout, aviso claro no stderr, cor padrão aplicada.
    assert '"accent_color": "95;168;211"' in saida.out
    assert "accent_color inválido" in saida.err


def test_login_red_chega_ao_login_com_vermelho(tmp_path, monkeypatch):
    _env_cli(monkeypatch, tmp_path, "red")
    chamados = []

    async def login_falso(args, settings, paths, http=None):
        chamados.append(settings.accent_color)
        return 0

    monkeypatch.setattr(cli, "cmd_login", login_falso)
    assert asyncio.run(cli.async_main(["login"])) == 0
    assert chamados == ["255;0;0"]
    assert ui.padrao.accent.rgb == (255, 0, 0)


def test_login_invalido_chega_ao_login_com_padrao_e_aviso(tmp_path, monkeypatch, capsys):
    _env_cli(monkeypatch, tmp_path, "banana-login")
    chamados = []

    async def login_falso(args, settings, paths, http=None):
        chamados.append(settings.accent_color)
        return 0

    monkeypatch.setattr(cli, "cmd_login", login_falso)
    assert asyncio.run(cli.async_main(["login"])) == 0
    assert chamados == ["95;168;211"]
    assert ui.padrao.accent.rgb == (95, 168, 211)
    assert "accent_color inválido" in capsys.readouterr().err


def test_home_red_aplica_vermelho(tmp_path, monkeypatch, capsys):
    _env_cli(monkeypatch, tmp_path, "vermelho")
    assert asyncio.run(cli.async_main([])) == 0
    assert ui.padrao.accent.rgb == (255, 0, 0)
    assert "inválido" not in capsys.readouterr().err


def test_config_set_nome_grava_rgb_canonico(tmp_path, monkeypatch, capsys):
    _env_cli(monkeypatch, tmp_path, "95;168;211")
    assert asyncio.run(cli.async_main(["config", "set", "accent_color", "red"])) == 0
    cfg = (tmp_path / "tidal-dl" / "config.ini").read_text(encoding="utf-8")
    assert "accent_color = 255;0;0" in cfg
    assert ui.padrao.accent.rgb == (255, 0, 0)


def test_config_set_invalido_erro_claro_sem_gravar(tmp_path, monkeypatch, capsys):
    _env_cli(monkeypatch, tmp_path, "red")
    assert asyncio.run(cli.async_main(["config", "set", "accent_color", "banana-set"])) == 2
    cfg = (tmp_path / "tidal-dl" / "config.ini").read_text(encoding="utf-8")
    assert "accent_color = red" in cfg  # nada foi gravado por cima


def test_aviso_com_stderr_fechado_nao_vaza_nem_derruba(tmp_path, monkeypatch, capsys):
    # `config show --json 2>&-`: sem stderr, o aviso se perde em
    # silêncio -- nunca vai para o stdout (JSON) nem levanta.
    import io
    import sys

    fechado = io.StringIO()
    fechado.close()
    monkeypatch.setattr(sys, "stderr", fechado)
    cfg = _config(tmp_path, "banana-stderr-fechado")
    st = TidalDLSettings.from_config(str(cfg))  # não levanta
    assert st.accent_color == "95;168;211"
    monkeypatch.setattr(sys, "stderr", None)
    cfg2 = _config(tmp_path, "banana-stderr-none")
    assert TidalDLSettings.from_config(str(cfg2)).accent_color == "95;168;211"
    assert "accent_color inválido" not in capsys.readouterr().out


def test_doctor_aponta_accent_invalido_sem_falhar(tmp_path):
    from tidal_dl.auxiliares import doctor

    cfg = _config(tmp_path, "banana-doctor")
    checks = doctor.check_config(str(cfg))
    accent_checks = [c for c in checks if c.name == "accent_color"]
    assert len(accent_checks) == 1
    assert accent_checks[0].level == doctor.WARN
    assert "cor padrão" in accent_checks[0].detail
    # E os valores do config em si continuam válidos (sem FAIL).
    assert not [c for c in checks if c.level == doctor.FAIL]


def test_doctor_sem_aviso_para_nome_valido(tmp_path):
    from tidal_dl.auxiliares import doctor

    cfg = _config(tmp_path, "red")
    checks = doctor.check_config(str(cfg))
    assert not [c for c in checks if c.name == "accent_color"]
    assert not [c for c in checks if c.level == doctor.FAIL]
