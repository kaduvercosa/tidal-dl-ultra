"""`perfil.py`: perfis de conta (--perfil NOME): pastas, keyring e validação.

Mesma superfície do qobuz-dl-ultra, adaptada ao tidal: `TIDAL_DL_PROFILE`,
pasta `tidal-dl/perfis/<nome>/` com config.ini, credentials.json, bancos e
fila próprios, e serviço de keyring `tidal-dl-ultra:<nome>`.
"""

import asyncio
import json
import os
import stat

import pytest
from tidal_dl.auth import Credentials, CredentialStore
from tidal_dl.settings import TidalDLSettings
from tidal_dl.utils import get_config_paths

from tidal_dl import cli, perfil

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _sem_perfil(monkeypatch):
    # `perfil.preparar` grava em os.environ direto. O setenv+delenv faz o
    # monkeypatch lembrar que a variável NÃO existia e desfazer o que vazar
    # (só delenv(raising=False) não registra nada quando ela já está ausente).
    monkeypatch.setenv(perfil.ENV, "x")
    monkeypatch.delenv(perfil.ENV)
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)


@pytest.fixture
def config_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    return tmp_path


@pytest.mark.parametrize("nome", ["casa", "trabalho-2", "a.b_c", "X", "1", "a" * 32])
def test_nomes_validos(nome):
    assert perfil.validar(nome) == nome


@pytest.mark.parametrize("nome", [None, "", "  ", "padrao", "padrão", "DEFAULT"])
def test_nomes_que_significam_padrao(nome):
    assert perfil.validar(nome) is None


@pytest.mark.parametrize(
    "nome",
    ["..", ".oculto", "a/b", "a\\b", "-x", "_x", "a b", "a" * 33, "con", "nul.txt", "x."],
)
def test_nomes_invalidos(nome):
    with pytest.raises(perfil.PerfilErro):
        perfil.validar(nome)


def test_sem_perfil_o_caminho_e_o_de_sempre(config_dir):
    caminhos = get_config_paths()
    assert caminhos["config_path"] == str(config_dir / "tidal-dl")
    assert caminhos["config_file"] == str(config_dir / "tidal-dl" / "config.ini")
    assert caminhos["tidal_db"] == str(config_dir / "tidal-dl" / "tidal_dl.db")
    assert caminhos["library_db"] == str(config_dir / "tidal-dl" / "library.db")
    assert caminhos["credentials_file"] == str(config_dir / "tidal-dl" / "credentials.json")
    # A fila é única e compartilhada: não mora na pasta do programa/perfil.
    import sys

    esperado = (
        config_dir / "AppData" / "Roaming" / "ultra-dl" / "fila"
        if sys.platform.startswith("win")
        else config_dir / "Library" / "Application Support" / "ultra-dl" / "fila"
        if sys.platform == "darwin"
        else config_dir / ".config" / "ultra-dl" / "fila"
    )
    assert caminhos["fila_dir"] == str(esperado)


def test_perfil_tem_pasta_propria(config_dir, monkeypatch):
    monkeypatch.setenv(perfil.ENV, "casa")
    caminhos = get_config_paths()
    base = config_dir / "tidal-dl" / "perfis" / "casa"
    assert caminhos["config_path"] == str(base)
    assert caminhos["config_file"] == str(base / "config.ini")
    assert caminhos["tidal_db"] == str(base / "tidal_dl.db")
    assert caminhos["library_db"] == str(base / "library.db")
    assert caminhos["credentials_file"] == str(base / "credentials.json")
    import sys

    esperado = (
        config_dir / "AppData" / "Roaming" / "ultra-dl" / "fila"
        if sys.platform.startswith("win")
        else config_dir / "Library" / "Application Support" / "ultra-dl" / "fila"
        if sys.platform == "darwin"
        else config_dir / ".config" / "ultra-dl" / "fila"
    )
    assert caminhos["fila_dir"] == str(esperado)


def test_perfil_invalido_na_variavel_cai_no_padrao_sem_levantar(monkeypatch):
    monkeypatch.setenv(perfil.ENV, "../fora")
    assert perfil.nome_ativo() is None
    assert perfil.servico_keyring() == "tidal-dl-ultra"


def test_keyring_separado_por_perfil(monkeypatch):
    assert perfil.servico_keyring() == "tidal-dl-ultra"
    monkeypatch.setenv(perfil.ENV, "casa")
    assert perfil.servico_keyring() == "tidal-dl-ultra:casa"


@pytest.mark.parametrize(
    ("argv", "esperado"),
    [
        (["dl", "--perfil", "casa", "URL"], "casa"),
        (["--profile", "casa", "dl"], "casa"),
        (["--perfil=casa", "dl"], "casa"),
        (["--profile=casa"], "casa"),
        (["--perfil", "a", "--perfil", "b"], "b"),  # o último vence
        (["dl", "URL"], None),
    ],
)
def test_le_a_flag(argv, esperado):
    assert perfil.preparar(argv) == esperado
    assert os.environ.get(perfil.ENV) == esperado


def test_flag_vence_a_variavel(monkeypatch):
    monkeypatch.setenv(perfil.ENV, "da-variavel")
    assert perfil.preparar(["--perfil", "da-linha"]) == "da-linha"
    assert os.environ[perfil.ENV] == "da-linha"


def test_variavel_vale_sem_flag(monkeypatch):
    monkeypatch.setenv(perfil.ENV, "da-variavel")
    assert perfil.preparar(["dl"]) == "da-variavel"


def test_flag_padrao_limpa_a_variavel(monkeypatch):
    monkeypatch.setenv(perfil.ENV, "casa")
    assert perfil.preparar(["--perfil", "padrao"]) is None
    assert perfil.ENV not in os.environ


def test_flag_sem_valor_e_erro():
    with pytest.raises(perfil.PerfilErro, match="precisa de um nome"):
        perfil.preparar(["dl", "--perfil"])


def test_preparar_ou_sair_encerra_com_mensagem():
    with pytest.raises(SystemExit) as saida:
        perfil.preparar_ou_sair(["--perfil", "../x"])
    assert "nome de perfil inválido" in str(saida.value)


def test_listar_perfis(tmp_path):
    raiz = tmp_path / "tidal-dl"
    (raiz / "perfis" / "trabalho").mkdir(parents=True)
    (raiz / "perfis" / "casa").mkdir()
    (raiz / "perfis" / "arquivo.txt").write_text("x")
    (raiz / "config.ini").write_text("[tidal]\n")
    # do perfil padrão
    assert perfil.listar_de(str(raiz / "config.ini")) == ["casa", "trabalho"]
    # de dentro de um perfil: a mesma lista
    dentro = raiz / "perfis" / "casa" / "config.ini"
    assert perfil.listar_de(str(dentro)) == ["casa", "trabalho"]
    assert perfil.raiz_do_programa(str(dentro)) == str(raiz)


def test_listar_sem_pasta_de_perfis(tmp_path):
    assert perfil.listar_de(str(tmp_path / "tidal-dl" / "config.ini")) == []


def test_config_e_credenciais_nao_vazam_entre_perfis(config_dir, monkeypatch):
    # Perfil padrão: config + token próprios, 0600.
    padrao = get_config_paths()
    st = TidalDLSettings()
    st.quality = 2
    st.save(padrao["config_file"])
    CredentialStore(padrao["credentials_file"]).save(Credentials("tok-padrao", "ref", 9e12, "1", "BR"))
    # Perfil casa: nasce vazio, sem herdar config nem token do padrão.
    monkeypatch.setenv(perfil.ENV, "casa")
    casa = get_config_paths()
    assert not os.path.exists(casa["config_file"])
    assert CredentialStore(casa["credentials_file"]).load() is None
    st_casa = TidalDLSettings()
    st_casa.quality = 4
    st_casa.save(casa["config_file"])
    CredentialStore(casa["credentials_file"]).save(Credentials("tok-casa", "ref", 9e12, "2", "US"))
    if os.name == "posix":  # chmod 600 não existe no Windows (ACL)
        for caminho in (casa["config_file"], casa["credentials_file"]):
            assert stat.S_IMODE(os.stat(caminho).st_mode) == 0o600
    # Logout num perfil não apaga o token do outro.
    assert CredentialStore(casa["credentials_file"]).delete()
    assert CredentialStore(padrao["credentials_file"]).load().access_token == "tok-padrao"
    assert TidalDLSettings.from_config(padrao["config_file"]).quality == 2
    assert TidalDLSettings.from_config(casa["config_file"]).quality == 4


def test_keyring_do_store_e_por_perfil(config_dir, monkeypatch):
    gravados = {}

    class KeyringFalso:
        def set_password(self, servico, usuario, segredo):
            gravados[(servico, usuario)] = segredo

        def get_password(self, servico, usuario):
            return gravados.get((servico, usuario))

        def delete_password(self, servico, usuario):
            gravados.pop((servico, usuario), None)

    falso = KeyringFalso()
    monkeypatch.setattr(CredentialStore, "_keyring", lambda self, **_kw: falso)
    padrao = CredentialStore(get_config_paths()["credentials_file"], use_keyring=True)
    assert padrao.save(Credentials("tok-padrao")) == "keyring"
    servico_padrao = padrao.servico_keyring
    monkeypatch.setenv(perfil.ENV, "casa")
    casa = CredentialStore(get_config_paths()["credentials_file"], use_keyring=True)
    # O perfil novo não enxerga o token do padrão no keyring.
    assert casa.load() is None
    casa.save(Credentials("tok-casa"))
    # Chave vinculada à pasta+perfil (a legada era só perfil).
    assert set(gravados) == {
        (servico_padrao, "credentials"),
        (casa.servico_keyring, "credentials"),
    }
    assert servico_padrao.startswith("tidal-dl-ultra:")
    assert casa.servico_keyring.startswith("tidal-dl-ultra:casa:")
    casa.delete()
    monkeypatch.delenv(perfil.ENV)  # volta ao processo do perfil padrão
    assert padrao.load().access_token == "tok-padrao"


def test_login_no_cofre_registra_pasta_do_perfil_novo(config_dir, monkeypatch):
    # Devin no PR #136: login explícito em perfil inédito com token só no
    # cofre não criava a pasta do perfil, e `config perfis` o omitia.
    # A pasta nasce, mas sem config.ini (o assistente ainda roda depois).
    gravados = {}

    class KeyringFalso:
        def set_password(self, servico, usuario, segredo):
            gravados[(servico, usuario)] = segredo

        def get_password(self, servico, usuario):
            return gravados.get((servico, usuario))

        def delete_password(self, servico, usuario):
            gravados.pop((servico, usuario), None)

    monkeypatch.setattr(CredentialStore, "_keyring", lambda self, **_kw: KeyringFalso())
    monkeypatch.setenv(perfil.ENV, "trabalho")
    paths = get_config_paths()
    store = CredentialStore(paths["credentials_file"], use_keyring=True)
    assert store.save(Credentials("tok")) == "keyring"
    assert perfil.listar_de(paths["config_file"]) == ["trabalho"]
    assert not os.path.exists(paths["config_file"])


def test_cor_le_o_config_do_perfil(config_dir, monkeypatch):
    from tidal_dl import color

    monkeypatch.setenv(perfil.ENV, "casa")
    esperado = str(config_dir / "tidal-dl" / "perfis" / "casa" / "config.ini")
    assert color._find_config_file() == esperado


def test_cli_config_perfis_e_path_por_perfil(config_dir, capsys):
    (config_dir / "tidal-dl" / "perfis" / "casa").mkdir(parents=True)
    assert asyncio.run(cli.async_main(["config", "perfis"])) == 0
    saida = capsys.readouterr().out
    assert "PERFIS" in saida and "casa" in saida and "* padrão" in saida
    assert asyncio.run(cli.async_main(["--perfil", "casa", "config", "perfis", "--json"])) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["ativo"] == "casa"
    assert dados["perfis"] == ["padrao", "casa"]
    assert dados["pasta_dos_perfis"].endswith(os.path.join("tidal-dl", "perfis"))
    # config path aponta para dentro do perfil, mesmo sem config.ini lá.
    assert asyncio.run(cli.async_main(["config", "path", "--perfil", "casa"])) == 0
    assert capsys.readouterr().out.strip().endswith(os.path.join("perfis", "casa", "config.ini"))


def test_cli_perfil_invalido_e_erro_2_sem_cair_no_padrao(config_dir, capsys):
    assert asyncio.run(cli.async_main(["--perfil", "../x", "config", "perfis"])) == 2
    capturado = capsys.readouterr()
    assert "nome de perfil inválido" in capturado.err + capturado.out


def test_cli_config_show_mostra_o_perfil(config_dir, capsys):
    TidalDLSettings().save(get_config_paths()["config_file"])
    assert asyncio.run(cli.async_main(["config", "show"])) == 0
    assert "padrão" in capsys.readouterr().out
