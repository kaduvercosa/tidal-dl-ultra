"""Assistente de primeira configuração em 6 etapas (desenho aprovado).

Cor primeiro já valendo nas telas seguintes, login embutido, uma
pergunta por bloco, resumo com confirmação e retomada sem repetir
cor/login quando interrompido.
"""

import asyncio
import builtins
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from tidal_dl.auth import Credentials, CredentialStore
from tidal_dl.settings import TidalDLSettings

from tidal_dl import assistente, cli, ui


@pytest.fixture(autouse=True)
def _terminal_limpo(monkeypatch):
    # O assistente muda accent/cor da sessão; isola do resto da suíte.
    monkeypatch.delenv("TIDAL_DL_PROFILE", raising=False)
    ui.configure(cor=False, accent="95;168;211")
    yield
    ui.configure(cor=False, accent="95;168;211")


def _paths(tmp_path):
    base = tmp_path / "tidal-dl"
    return {
        "config_file": str(base / "config.ini"),
        "credentials_file": str(base / "credentials.json"),
    }


def _responder(monkeypatch, respostas):
    fila = iter(respostas)
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(fila))


def _rodar(paths, http=None):
    args = SimpleNamespace(show=False, acao="reset", yes=True)
    return asyncio.run(cli.cmd_config(args, paths, http=http))


# Boas-vindas, cor (escolha+confirmar), login pulado, pastas, qualidade,
# nomes, preferências e resumo: tudo no padrão.
_PADRAO = ["", "", "", "3"] + [""] * 15  # + formato/local/lixeira (só sincronizada não pergunta)


def test_fluxo_completo_pulando_login(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    paths = _paths(tmp_path)
    _responder(monkeypatch, list(_PADRAO))
    assert _rodar(paths) == 0
    out = capsys.readouterr().out
    # Etapas na ordem aprovada, cor antes do login.
    marcos = [
        "PRIMEIRA CONFIGURAÇÃO",
        "ETAPA 1 DE 6 · COR DE DESTAQUE",
        "ETAPA 2 DE 6 · LOGIN",
        "ETAPA 3 DE 6 · PASTA DE DOWNLOADS",
        "ETAPA 4 DE 6 · QUALIDADE",
        "ETAPA 5 DE 6 · NOMES DAS PASTAS E FAIXAS",
        "ETAPA 6 DE 6 · PREFERÊNCIAS",
        "RESUMO",
        "Próximos passos:",
    ]
    posicoes = [out.index(marco) for marco in marcos]
    assert posicoes == sorted(posicoes)
    # Sem despejar a home depois; resumo e próximos passos curtos.
    assert "Início rápido" not in out
    assert "tidal-dl search daft punk" in out
    assert "Login:      pulado" in out
    # Pastas criadas na hora e config completo, sem marca de retomada.
    assert (tmp_path / "TidalDownloads").is_dir()
    assert (tmp_path / "TIDAL Vídeos").is_dir()
    cfg = Path(paths["config_file"]).read_text(encoding="utf-8")
    assert "accent_color = 95;168;211" in cfg
    assert assistente.CHAVE_INCOMPLETO not in cfg


def test_login_pkce_embutido_com_armazenamento(tmp_path, monkeypatch, capsys):
    from fakes import jresp, make_client

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TIDAL_DL_DISABLE_KEYRING", raising=False)
    paths = _paths(tmp_path)
    client, _ = make_client(
        lambda *a: jresp(
            {
                "access_token": "A",
                "refresh_token": "R",
                "expires_in": 3600,
                "user": {"userId": 123456, "countryCode": "BR"},
            }
        )
    )
    respostas = [
        "",  # boas-vindas
        "",
        "",  # cor: padrão + confirmar
        "1",  # login pelo navegador
        "2",  # token em credentials.json
        "https://tidal.com/android/login/auth?code=abc",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",  # etapas 3-6 (só sincronizada/formato/local/lixeira) + resumo
    ]
    _responder(monkeypatch, respostas)
    assert _rodar(paths, http=client) == 0
    out = capsys.readouterr().out
    assert "LOGIN PELO NAVEGADOR" in out
    assert "Conta: usuário 123456 · país BR" in out
    assert "Token salvo em:" in out
    assert "Login:      usuário 123456 · país BR" in out
    creds = CredentialStore(paths["credentials_file"]).load()
    assert creds is not None and creds.auth_method == "pkce"
    cfg = Path(paths["config_file"]).read_text(encoding="utf-8")
    assert "disable_keyring = true" in cfg


def test_login_existente_mantido_sem_rede(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    paths = _paths(tmp_path)
    os.makedirs(os.path.dirname(paths["config_file"]), exist_ok=True)
    TidalDLSettings(
        directory=str(tmp_path / "musica"),
        video_directory=str(tmp_path / "videos"),
        disable_keyring=True,
    ).save(paths["config_file"])
    CredentialStore(paths["credentials_file"]).save(
        Credentials("t", "r", time.time() + 7200, "7", "BR", "pkce")
    )
    # Boas-vindas, cor, manter login (Enter), resto no padrão.
    _responder(monkeypatch, [""] * 20)
    assert _rodar(paths) == 0
    out = capsys.readouterr().out
    assert "Conta: usuário 7 · país BR" in out
    assert "Você já está logado" in out
    assert "Manter este login?" in out
    assert "Como você quer entrar" not in out
    assert CredentialStore(paths["credentials_file"]).load().access_token == "t"


def test_interrupcao_apos_cor_retoma_sem_repetir(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    paths = _paths(tmp_path)

    fila = ["", "", ""]

    def input_fila(prompt=""):
        if fila:
            return fila.pop(0)
        raise EOFError

    monkeypatch.setattr(builtins, "input", input_fila)
    assert _rodar(paths) == 130
    out = capsys.readouterr().out
    assert "Traceback" not in out
    assert "Configuração interrompida" in out
    # Cor gravada e marca na etapa 2.
    assert assistente.etapa_pendente(paths["config_file"]) == 2
    cfg = Path(paths["config_file"]).read_text(encoding="utf-8")
    assert "accent_color = 95;168;211" in cfg

    # Retomada: sem etapa 1, direto ao login (pulado) e ao resto.
    _responder(
        monkeypatch,
        ["", "3"] + [""] * 16,
    )
    assert _rodar(paths) == 0
    out = capsys.readouterr().out
    assert "Retomando da etapa 2" in out
    assert "ETAPA 1 DE 6" not in out
    assert "ETAPA 2 DE 6 · LOGIN" in out
    assert assistente.etapa_pendente(paths["config_file"]) == 0


def test_resumo_recusado_guarda_cor_e_login(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    paths = _paths(tmp_path)
    respostas = list(_PADRAO)
    respostas[4] = str(tmp_path / "outra-pasta")  # etapa 3
    respostas[-1] = "n"  # recusa o resumo
    _responder(monkeypatch, respostas)
    assert _rodar(paths) == 130
    out = capsys.readouterr().out
    assert "Nada mais salvo" in out
    # Cor/login (etapas 1-2) gravados; a pasta da etapa 3, não.
    assert assistente.etapa_pendente(paths["config_file"]) == 3
    st = TidalDLSettings.from_config(paths["config_file"])
    assert st.accent_color == "95;168;211"
    assert st.directory == "TidalDownloads"


def test_perfil_novo_na_boas_vindas(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TIDAL_DL_PROFILE", "casa")
    _responder(monkeypatch, ["n"])  # não começar
    assert _rodar(_paths(tmp_path)) == 130
    out = capsys.readouterr().out
    assert "Perfil: casa (novo)" in out


def test_pasta_e_formato_invalidos_repetem(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    arquivo = tmp_path / "arquivo.txt"
    arquivo.write_text("x", encoding="utf-8")
    respostas = [
        "",
        "",
        "",
        "3",  # boas-vindas, cor, login pulado
        str(arquivo),
        str(tmp_path / "musica"),  # pasta inválida, depois ok
        "",  # vídeo
        "",
        "",  # qualidade
        "{desconhecido}",
        "",  # formato inválido, depois padrão
        "",  # faixa
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",  # preferências (letras, só sincronizada, tradução, formato, local, capa, lixeira, paralelos, layout)
        "",  # resumo
    ]
    _responder(monkeypatch, respostas)
    assert _rodar(_paths(tmp_path)) == 0
    out = capsys.readouterr().out
    assert "Não consegui criar" in out or "não é uma pasta gravável" in out
    assert "Placeholder desconhecido" in out


def test_cor_escolhida_vale_nas_etapas_seguintes(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    ui.configure(cor=True)
    try:
        respostas = list(_PADRAO)
        respostas[1] = "2"  # Roxo Lavanda
        _responder(monkeypatch, respostas)
        assert _rodar(_paths(tmp_path)) == 0
        out = capsys.readouterr().out
    finally:
        ui.configure(cor=None, accent="")
    # Título da etapa 2 já no roxo escolhido (180;140;255).
    trecho = out[out.index("ETAPA 2 DE 6") - 40 : out.index("ETAPA 2 DE 6")]
    assert "180;140;255" in trecho


@pytest.mark.parametrize("resposta", ["n", "nao"])
def test_nao_comecar_sai_limpo(tmp_path, monkeypatch, capsys, resposta):
    _responder(monkeypatch, [resposta])
    assert _rodar(_paths(tmp_path)) == 130
    assert "Traceback" not in capsys.readouterr().out


def test_etapa_login_menu_servidor_qr_e_falha_volta_ao_menu(tmp_path, monkeypatch, capsys):
    # Mesmo menu do comando login (+ pular): falha no navegador volta ao
    # menu e o QR conclui, sem perguntar armazenamento de novo.
    paths = _paths(tmp_path)
    _responder(monkeypatch, ["1", "2"])
    metodos = []

    async def fazer_login_falso(st, paths_, metodo, http=None):
        metodos.append(metodo)
        if metodo == "pkce":
            from tidal_dl.exceptions import AuthenticationError

            raise AuthenticationError("recusado")
        return Credentials("A", "R", 0, "7", "BR", metodo), paths_["credentials_file"]

    monkeypatch.setattr(assistente, "fazer_login", fazer_login_falso)
    st = TidalDLSettings(disable_keyring=True)
    creds, metodo = asyncio.run(assistente._etapa_login(st, paths, armazenamento_definido=True))
    assert metodos == ["pkce", "device_code"]
    assert creds.user_id == "7" and metodo == "device_code"
    out = capsys.readouterr().out
    assert out.count("Navegador com servidor local (recomendado)") == 2
    assert "QR code / código de dispositivo" in out
    assert "Pular por enquanto" in out
    assert "Perfil: padrão" in out and "Conta: deslogado" in out
    assert "Login falhou: recusado" in out
    assert "por QR/dispositivo (só AAC 320 kbps)" in out


def test_login_existente_prefere_arquivo_quando_keyring_desligado(tmp_path, monkeypatch):
    # Devin PR #136: contas distintas no cofre (Ana) e no arquivo (Bruno)
    # com keyring desligado -- confirmar tem que ser a do arquivo, que é
    # a que o download usa; manter migra e apaga a cópia antiga do cofre.
    import json as _json

    monkeypatch.delenv("CONFIG_DIR", raising=False)
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    paths = _paths(tmp_path)
    gravados = {
        ("tidal-dl-ultra", "credentials"): _json.dumps(
            Credentials("ana", "r", 0, "1", "BR", "pkce").to_dict()
        )
    }

    class KeyringFalso:
        def set_password(self, servico, usuario, segredo):
            gravados[(servico, usuario)] = segredo

        def get_password(self, servico, usuario):
            return gravados.get((servico, usuario))

        def delete_password(self, servico, usuario):
            gravados.pop((servico, usuario), None)

    monkeypatch.setattr(
        CredentialStore,
        "_keyring",
        lambda self, forcar=False: KeyringFalso() if (self.use_keyring or forcar) else None,
    )
    CredentialStore(paths["credentials_file"]).save(Credentials("bruno", "r", 0, "2", "BR", "pkce"))
    # Salvar em arquivo já apaga a sessão antiga do cofre.
    assert gravados == {}
    st = TidalDLSettings(disable_keyring=True)
    existente = assistente.login_existente(st, paths)
    assert existente is not None and existente.access_token == "bruno"

    # Só no cofre: oferece recuperar e manter migra para o arquivo.
    gravados[("tidal-dl-ultra", "credentials")] = _json.dumps(
        Credentials("ana", "r", 0, "1", "BR", "pkce").to_dict()
    )
    os.remove(paths["credentials_file"])
    existente = assistente.login_existente(st, paths)
    assert existente is not None and existente.access_token == "ana"
    assistente.registrar_login_existente(st, paths, existente)
    assert CredentialStore(paths["credentials_file"]).load().access_token == "ana"
    assert gravados == {}


def test_cancelamento_da_autorizacao_volta_ao_menu(tmp_path, monkeypatch):
    # SIGINT real durante a autorização cancela só a tentativa e volta
    # ao menu; cancelamento externo (SIGTERM/encerramento) propaga sem
    # reabrir o menu.
    import signal as _signal

    paths = _paths(tmp_path)
    monkeypatch.setattr(assistente, "interativo", lambda: True)

    async def login_device_lento(http, *, show_code, sleep):
        await asyncio.sleep(300)

    monkeypatch.setattr(assistente, "login_device", login_device_lento)

    class HttpFalso:
        async def aclose(self):
            return None

    async def cenario_sigint():
        tarefa = asyncio.create_task(
            assistente.fazer_login(
                TidalDLSettings(disable_keyring=True), paths, "device_code", http=HttpFalso()
            )
        )
        await asyncio.sleep(0.05)
        os.kill(os.getpid(), _signal.SIGINT)
        with pytest.raises(assistente.VoltarMenuLogin):
            await tarefa

    if sys.platform != "win32":
        # No Windows, os.kill(SIGINT) não entrega o sinal como no POSIX
        # (sem console no CI); o tratador vale para o Ctrl+C real.
        asyncio.run(cenario_sigint())

    # Espera em thread (servidor do navegador): o tratador precisa
    # acordar o loop, senão o menu só volta no timeout de 5 min.
    import threading as _threading
    import time as _time

    evento = _threading.Event()

    async def login_pkce_espera(http, **_kw):
        try:
            await asyncio.to_thread(evento.wait, 30)
        except asyncio.CancelledError:
            evento.set()  # libera a thread, como o close() do servidor
            raise

    monkeypatch.setattr(assistente, "login_pkce", login_pkce_espera)
    monkeypatch.setattr(assistente, "_perguntar_abertura_navegador", lambda: "abrir")

    async def cenario_thread():
        tarefa = asyncio.create_task(
            assistente.fazer_login(TidalDLSettings(disable_keyring=True), paths, "pkce", http=HttpFalso())
        )
        await asyncio.sleep(0.1)
        inicio = _time.monotonic()
        os.kill(os.getpid(), _signal.SIGINT)
        with pytest.raises(assistente.VoltarMenuLogin):
            await tarefa
        assert _time.monotonic() - inicio < 5

    if sys.platform != "win32":
        asyncio.run(cenario_thread())

    async def cenario_externo():
        tarefa = asyncio.create_task(
            assistente.fazer_login(
                TidalDLSettings(disable_keyring=True), paths, "device_code", http=HttpFalso()
            )
        )
        await asyncio.sleep(0.05)
        tarefa.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tarefa

    asyncio.run(cenario_externo())


def test_config_dir_separado_nao_toca_cofre_principal(tmp_path, monkeypatch):
    # Devin PR #136: CONFIG_DIR de teste não pode apagar nem ler a
    # sessão principal: a chave do cofre é vinculada à pasta, e a
    # legada (só perfil) de outra instalação fica intacta.
    import json as _json

    paths = _paths(tmp_path)
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    gravados = {
        ("tidal-dl-ultra", "credentials"): _json.dumps(
            Credentials("ana", "r", 0, "1", "BR", "pkce").to_dict()
        )
    }

    class KeyringFalso:
        def set_password(self, servico, usuario, segredo):
            gravados[(servico, usuario)] = segredo

        def get_password(self, servico, usuario):
            return gravados.get((servico, usuario))

        def delete_password(self, servico, usuario):
            gravados.pop((servico, usuario), None)

    monkeypatch.setattr(
        CredentialStore,
        "_keyring",
        lambda self, forcar=False: KeyringFalso() if (self.use_keyring or forcar) else None,
    )
    store = CredentialStore(paths["credentials_file"], use_keyring=True)
    assert store.servico_keyring != store.servico_keyring_legado
    assert store.load() is None  # não enxerga a Ana da outra instalação
    CredentialStore(paths["credentials_file"]).save(Credentials("bruno", "r", 0, "2", "BR", "pkce"))
    assert CredentialStore(paths["credentials_file"]).load().access_token == "bruno"
    assert ("tidal-dl-ultra", "credentials") in gravados  # legada intacta


def test_config_dir_igual_ao_padrao_preserva_cofre(tmp_path, monkeypatch):
    # CONFIG_DIR com o caminho padrão é a mesma configuração: o cofre
    # continua valendo; pasta diferente isola (teste anterior).
    from tidal_dl.auxiliares import utils as _utils

    monkeypatch.setattr(_utils, "_user_config_dir", lambda: str(tmp_path))
    monkeypatch.setattr(_utils, "is_ios", lambda: False)
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    monkeypatch.delenv("TIDAL_DL_PROFILE", raising=False)
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    caminho = str(tmp_path / "tidal-dl" / "credentials.json")
    store = CredentialStore(caminho, use_keyring=True)
    assert store._cofre_e_desta_config() is True
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path / "outra"))
    outra = CredentialStore(str(tmp_path / "outra" / "tidal-dl" / "credentials.json"), use_keyring=True)
    assert outra._cofre_e_desta_config() is False


def test_arquivo_novo_vence_legado_do_cofre(tmp_path, monkeypatch):
    # Instalação legada com Ana no cofre (chave só perfil) e login novo
    # do Bruno em arquivo na pasta nativa: o arquivo vence, sem voltar
    # à conta antiga; sem arquivo, o legado migra (load encontra Ana).
    import json as _json

    monkeypatch.delenv("CONFIG_DIR", raising=False)
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    paths = _paths(tmp_path)
    gravados = {
        ("tidal-dl-ultra", "credentials"): _json.dumps(
            Credentials("ana", "r", 0, "1", "BR", "pkce").to_dict()
        )
    }

    class KeyringFalso:
        def set_password(self, servico, usuario, segredo):
            gravados[(servico, usuario)] = segredo

        def get_password(self, servico, usuario):
            return gravados.get((servico, usuario))

        def delete_password(self, servico, usuario):
            gravados.pop((servico, usuario), None)

    monkeypatch.setattr(
        CredentialStore,
        "_keyring",
        lambda self, forcar=False: KeyringFalso() if (self.use_keyring or forcar) else None,
    )
    store = CredentialStore(paths["credentials_file"], use_keyring=True)
    assert store.load().access_token == "ana"  # migração do legado
    os.makedirs(os.path.dirname(paths["credentials_file"]), exist_ok=True)
    with open(paths["credentials_file"], "w", encoding="utf-8") as fh:
        _json.dump(Credentials("bruno", "r", 0, "2", "BR", "pkce").to_dict(), fh)
    assert store.load().access_token == "bruno"  # arquivo novo vence


@pytest.mark.skipif(sys.platform == "win32", reason="link simbólico exige privilégio no Windows")
def test_cofre_mesma_chave_por_link_simbolico(tmp_path, monkeypatch):
    # Login pelo caminho real, logout pelo link: mesma pasta física,
    # mesma chave do cofre.
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    a = CredentialStore(str(real / "credentials.json"), use_keyring=True)
    b = CredentialStore(str(link / "credentials.json"), use_keyring=True)
    assert a.servico_keyring == b.servico_keyring


@pytest.mark.skipif(sys.platform == "win32", reason="link simbólico exige privilégio no Windows")
def test_cofre_ignora_link_do_arquivo_de_credenciais(tmp_path, monkeypatch):
    # credentials.json como link para outra pasta: a chave é da pasta
    # do perfil; gravar no cofre (que remove o link) e reler encontra.
    import json as _json

    monkeypatch.delenv("CONFIG_DIR", raising=False)
    perfil = tmp_path / "perfil"
    segredos = tmp_path / "segredos"
    perfil.mkdir()
    segredos.mkdir()
    alvo = segredos / "tidal.json"
    alvo.write_text("{}", encoding="utf-8")
    link = perfil / "credentials.json"
    link.symlink_to(alvo)
    gravados = {}

    class KeyringFalso:
        def set_password(self, servico, usuario, segredo):
            gravados[(servico, usuario)] = segredo

        def get_password(self, servico, usuario):
            return gravados.get((servico, usuario))

        def delete_password(self, servico, usuario):
            gravados.pop((servico, usuario), None)

    monkeypatch.setattr(
        CredentialStore,
        "_keyring",
        lambda self, forcar=False: KeyringFalso() if (self.use_keyring or forcar) else None,
    )
    store = CredentialStore(str(link), use_keyring=True)
    assert store.save(Credentials("bruno", "r", 0, "2", "BR", "pkce")) == "keyring"
    assert not link.exists()  # link removido, sessão no cofre da pasta
    assert CredentialStore(str(link), use_keyring=True).load().access_token == "bruno"
    assert _json.loads(alvo.read_text(encoding="utf-8")) == {}


@pytest.mark.skipif(sys.platform == "win32", reason="link simbólico exige privilégio no Windows")
def test_cofre_link_seguido_de_dois_pontos(tmp_path):
    # CONFIG_DIR com link seguido de ..: a pasta física é outra e a
    # chave do cofre não pode colidir com a da configuração vizinha.
    testes = tmp_path / "testes"
    subpasta = testes / "subpasta"
    subpasta.mkdir(parents=True)
    config = tmp_path / "config"
    config.mkdir()
    (config / "atalho").symlink_to(subpasta, target_is_directory=True)
    via_link = CredentialStore(
        str(config / "atalho" / ".." / "tidal-dl" / "credentials.json"), use_keyring=True
    )
    vizinha = CredentialStore(str(config / "tidal-dl" / "credentials.json"), use_keyring=True)
    fisica = CredentialStore(str(testes / "tidal-dl" / "credentials.json"), use_keyring=True)
    assert via_link.servico_keyring == fisica.servico_keyring
    assert via_link.servico_keyring != vizinha.servico_keyring
