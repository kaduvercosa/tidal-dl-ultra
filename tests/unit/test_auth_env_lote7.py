"""Lote 7 (lado tidal): logout completo, disable_keyring por ambiente,
proxy com a precedência/validação do qobuz, aliases de `user` e envs novos.

Tudo offline, com keyring falso em dict.
"""

import os

import pytest
from tidal_dl.commands import build_parser
from tidal_dl.net import NetworkError, aplicar_proxy_ambiente, proxy_efetivo, validar_proxy
from tidal_dl.settings import TidalDLSettings

from tidal_dl import auth


class KeyringFalso:
    def __init__(self):
        self.dados = {}

    def set_password(self, servico, chave, valor):
        self.dados[(servico, chave)] = valor

    def get_password(self, servico, chave):
        return self.dados.get((servico, chave))

    def delete_password(self, servico, chave):
        if (servico, chave) not in self.dados:
            raise RuntimeError("não existe")
        del self.dados[(servico, chave)]


def test_logout_apaga_keyring_mesmo_com_disable_keyring(tmp_path, monkeypatch):
    kr = KeyringFalso()
    kr.dados[("tidal-dl-ultra", "credentials")] = '{"access_token": "x"}'
    caminho = tmp_path / "credentials.json"
    caminho.write_text('{"access_token": "x"}', encoding="utf-8")
    monkeypatch.setitem(__import__("sys").modules, "keyring", kr)
    monkeypatch.delenv("CONFIG_DIR", raising=False)  # cofre é da config padrão
    store = auth.CredentialStore(str(caminho), use_keyring=False)
    assert store.delete() is True
    assert not caminho.exists() and kr.dados == {}


def test_disable_keyring_por_ambiente_vence_ini(tmp_path, monkeypatch):
    cfg = tmp_path / "config.ini"
    cfg.write_text("[tidal]\ndisable_keyring = false\n", encoding="utf-8")
    monkeypatch.setenv("TIDAL_DL_DISABLE_KEYRING", "1")
    assert TidalDLSettings.from_config(str(cfg)).disable_keyring is True
    cfg.write_text("[tidal]\ndisable_keyring = true\n", encoding="utf-8")
    monkeypatch.setenv("TIDAL_DL_DISABLE_KEYRING", "0")
    assert TidalDLSettings.from_config(str(cfg)).disable_keyring is False
    # Sem config.ini, o ambiente também vale.
    monkeypatch.setenv("TIDAL_DL_DISABLE_KEYRING", "true")
    assert TidalDLSettings.from_config(str(tmp_path / "nada.ini")).disable_keyring is True


def test_proxy_precedencia_flag_env_ini_https(monkeypatch):
    for nome in ("TIDAL_DL_PROXY", "HTTPS_PROXY", "https_proxy"):
        monkeypatch.delenv(nome, raising=False)
    st = TidalDLSettings(proxy="http://ini:3128")
    assert proxy_efetivo(st) == "http://ini:3128"
    monkeypatch.setenv("TIDAL_DL_PROXY", "http://env:3128")
    assert proxy_efetivo(st) == "http://env:3128"
    st.proxy_cli = "http://flag:3128"
    assert proxy_efetivo(st) == "http://flag:3128"
    monkeypatch.delenv("TIDAL_DL_PROXY")
    st.proxy_cli = ""
    st.proxy = ""
    monkeypatch.setenv("HTTPS_PROXY", "http://sistema:3128")
    assert proxy_efetivo(st) == "http://sistema:3128"


def test_proxy_validacao_igual_ao_qobuz():
    assert validar_proxy("") == ""
    assert validar_proxy("off") == ""
    assert validar_proxy("127.0.0.1:8080") == "http://127.0.0.1:8080"
    assert validar_proxy("socks5://127.0.0.1:1080") == "socks5://127.0.0.1:1080"
    with pytest.raises(NetworkError) as erro:
        validar_proxy("ftp://user:senha-ficticia@host:21")
    assert "senha-ficticia" not in str(erro.value)


def test_aplicar_proxy_ambiente_para_hooks_update_fila(monkeypatch):
    for nome in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "TIDAL_DL_PROXY"):
        monkeypatch.delenv(nome, raising=False)
        monkeypatch.delenv(nome.lower(), raising=False)
    st = TidalDLSettings(proxy="http://ini:3128")
    assert aplicar_proxy_ambiente(st) == "http://ini:3128"
    assert os.environ["HTTPS_PROXY"] == "http://ini:3128"
    assert os.environ["https_proxy"] == "http://ini:3128"


def test_proxy_cli_nao_grava_no_ini(tmp_path):
    st = TidalDLSettings(proxy="http://ini:3128", proxy_cli="http://flag:3128")
    caminho = tmp_path / "config.ini"
    st.save(str(caminho))
    texto = caminho.read_text(encoding="utf-8")
    assert "proxy = http://ini:3128" in texto
    assert "flag:3128" not in texto and "proxy_cli" not in texto


def test_aliases_de_user_iguais_aos_do_qobuz():
    parser = build_parser()
    for nome in ("user", "me", "auth", "account", "profile", "info"):
        assert parser.parse_args([nome]).command == nome
    assert parser.parse_args(["login"]).command == "login"
    assert parser.parse_args(["logout"]).command == "logout"


def test_env_mxm_traduz_para_o_nucleo(monkeypatch):
    from tidal_dl.lyrics import _traduzir_env_mxm

    monkeypatch.setenv("TIDAL_DL_MXM_TRADUCAO", "off")
    monkeypatch.delenv("ULTRA_CORE_MXM_TRADUCAO", raising=False)
    _traduzir_env_mxm()
    assert os.environ["ULTRA_CORE_MXM_TRADUCAO"] == "off"


def test_logout_sem_config_nao_dispara_assistente(tmp_path, monkeypatch, capsys):
    import asyncio

    from tidal_dl import cli

    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    assert asyncio.run(cli.async_main(["logout"])) == 0
    saida = capsys.readouterr().out
    assert "CONFIGURAÇÃO" not in saida
    assert "token" in saida.lower()
