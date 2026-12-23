"""Cobertura das reservas locais e dos shims (Codecov).

O pin ``ultra-core>=0.9.1,<0.10`` permite núcleo antigo, sem
``ultra_core.plataforma``/``ultra_core.utilidades`` e sem os pacotes
avulsos (aiolimiter/filelock/wcwidth): nesses ambientes quem roda é a
reserva local das pontes. Como o CI instala o núcleo novo, esse caminho
quase não era exercitado -- e é justamente o do a-Shell com instalação
antiga. Aqui ele é forçado (``_nucleo=None``/sondagem vazia) e conferido
comportamento a comportamento, sem rede e sem aparelho real.

Também entram a construção real da caixa de busca (prompt_toolkit, sem
rodar o app) e o shim do ``report.html``, que estava em 0%.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import threading
import time
import types

import pytest

from tidal_dl.auxiliares import utilidades
from tidal_dl.compatibilidade import plataforma as ponte
from tidal_dl.ui import search_prompt


@pytest.fixture
def sem_nucleo(monkeypatch):
    """Força a reserva local da ponte de plataforma (núcleo antigo)."""
    monkeypatch.setattr(ponte, "_nucleo", None)
    return ponte


@pytest.fixture
def sondagem_limpa(monkeypatch):
    """Sondagem de utilidades zerada: cada teste monta o seu cenário."""
    monkeypatch.setattr(utilidades, "_sondado", {})
    return utilidades


# ---------------------------------------------------------------------------
# utilidades: limitador local (balde de fichas)
# ---------------------------------------------------------------------------


def test_limitador_local_rajada_e_espera():
    async def cenario():
        limitador = utilidades.LimitadorAssincrono(1, 0.2)
        inicio = time.monotonic()
        async with limitador:  # primeira ficha é imediata (rajada)
            pass
        assert time.monotonic() - inicio < 0.1
        async with limitador:  # segunda espera a reposição
            pass
        assert time.monotonic() - inicio >= 0.15

    asyncio.run(cenario())


def test_limitador_local_pisos_e_acquire():
    limitador = utilidades.LimitadorAssincrono(0, 0)
    assert limitador.taxa == 1.0
    assert limitador.periodo == 0.1
    asyncio.run(limitador.acquire())


def test_limitador_local_fila_nao_fura():
    async def cenario():
        limitador = utilidades.LimitadorAssincrono(1, 0.3)
        ordem = []

        async def entrar(nome):
            async with limitador:
                ordem.append(nome)

        inicio = time.monotonic()
        await asyncio.gather(entrar("a"), entrar("b"), entrar("c"))
        # a entra já; b e c esperam uma reposição cada, na ordem.
        assert ordem == ["a", "b", "c"]
        assert time.monotonic() - inicio >= 0.5

    asyncio.run(cenario())


# ---------------------------------------------------------------------------
# utilidades: trava de arquivo local
# ---------------------------------------------------------------------------


def test_trava_local_sufixo_pasta_e_release_idempotente(tmp_path):
    alvo = tmp_path / "sub" / "nomes.json"
    trava = utilidades.TravaArquivo(str(alvo), timeout=1.0)
    assert trava.caminho == str(alvo) + ".lock"
    with trava:
        assert os.path.isfile(trava.caminho)
    trava.release()  # segundo release não levanta
    # Caminho já terminado em .lock não ganha sufixo dobrado.
    assert utilidades.TravaArquivo(str(alvo) + ".lock").caminho == str(alvo) + ".lock"


def test_trava_local_contencao_estoura_timeout(tmp_path):
    alvo = str(tmp_path / "fila.json")
    with utilidades.TravaArquivo(alvo, timeout=1.0):
        inicio = time.monotonic()
        with pytest.raises(TimeoutError):
            utilidades.TravaArquivo(alvo, timeout=0.2).acquire()
        assert time.monotonic() - inicio >= 0.2
    # Liberada, a próxima entra sem esperar.
    with utilidades.TravaArquivo(alvo, timeout=0.2):
        pass


# ---------------------------------------------------------------------------
# utilidades: largura local
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("abc", 3),
        ("界界", 4),  # largura dupla (east asian W)
        ("é", 1),  # combinante não ocupa célula
        ("\x1b[31mvermelho\x1b[0m", 8),  # escape ANSI não conta
        ("a\x07b", 2),  # controle (Cc) não conta
        ("a​b", 2),  # zero width (Cf) não conta
        ("", 0),
    ],
)
def test_largura_local(texto, esperado):
    assert utilidades._largura_local(texto) == esperado


# ---------------------------------------------------------------------------
# utilidades: ordem de origem núcleo > pacote avulso > reserva
# ---------------------------------------------------------------------------


def _modulo_falso(**atributos):
    return types.SimpleNamespace(**atributos)


def test_origens_com_nucleo(sondagem_limpa, monkeypatch):
    chamadas = []

    def limitador_nucleo(taxa, periodo):
        chamadas.append(("limitador", taxa, periodo))
        return "limitador-do-nucleo"

    def trava_nucleo(caminho, timeout=-1.0):
        chamadas.append(("trava", caminho, timeout))
        return "trava-do-nucleo"

    nucleo = _modulo_falso(
        AsyncLimiter=limitador_nucleo,
        FileLock=trava_nucleo,
        largura_celulas=lambda texto: len(texto) + 100,
    )
    monkeypatch.setattr(utilidades, "_sondado", {"nucleo": nucleo})
    assert utilidades.origem_limitador() == "nucleo"
    assert utilidades.origem_trava() == "nucleo"
    assert utilidades.origem_largura() == "nucleo"
    # Pisos de taxa/período valem também na rota do núcleo.
    assert utilidades.criar_limitador(0, 0) == "limitador-do-nucleo"
    assert chamadas[0] == ("limitador", 1.0, 0.1)
    # A trava do núcleo recebe sempre o arquivo .lock ao lado.
    assert utilidades.criar_trava("/tmp/x.json", timeout=2.0) == "trava-do-nucleo"
    assert chamadas[1] == ("trava", "/tmp/x.json.lock", 2.0)
    # Escape ANSI sai antes de medir, mesmo na rota do núcleo.
    assert utilidades.largura_texto("\x1b[31mab\x1b[0m") == 102


def test_origens_com_pacotes_avulsos(sondagem_limpa, monkeypatch):
    monkeypatch.setattr(
        utilidades,
        "_sondado",
        {
            "nucleo": False,
            "texto_nucleo": False,
            "aiolimiter": _modulo_falso(AsyncLimiter=lambda taxa, periodo: ("aiolimiter", taxa, periodo)),
            "filelock": _modulo_falso(FileLock=lambda caminho, timeout=-1.0: ("filelock", caminho, timeout)),
            "wcwidth": _modulo_falso(wcswidth=lambda texto: 42),
        },
    )
    assert utilidades.origem_limitador() == "aiolimiter"
    assert utilidades.origem_trava() == "filelock"
    assert utilidades.origem_largura() == "wcwidth"
    assert utilidades.criar_limitador(3, 2.0) == ("aiolimiter", 3, 2.0)
    assert utilidades.criar_trava("/tmp/x.json.lock") == ("filelock", "/tmp/x.json.lock", -1.0)
    assert utilidades.largura_texto("qualquer") == 42


def test_origens_reserva_local(sondagem_limpa, monkeypatch, tmp_path):
    monkeypatch.setattr(
        utilidades,
        "_sondado",
        {"nucleo": False, "texto_nucleo": False, "aiolimiter": False, "filelock": False, "wcwidth": False},
    )
    assert utilidades.origem_limitador() == "local"
    assert utilidades.origem_trava() == "local"
    assert utilidades.origem_largura() == "local"
    assert isinstance(utilidades.criar_limitador(2), utilidades.LimitadorAssincrono)
    assert isinstance(utilidades.criar_trava(str(tmp_path / "x.json")), utilidades.TravaArquivo)
    assert utilidades.largura_texto("界a") == 3


def test_largura_wcwidth_negativo_cai_na_reserva(sondagem_limpa, monkeypatch):
    # wcswidth devolve -1 p/ caractere não imprimível: vale a reserva.
    monkeypatch.setattr(
        utilidades,
        "_sondado",
        {
            "nucleo": False,
            "texto_nucleo": False,
            "wcwidth": _modulo_falso(wcswidth=lambda texto: -1),
        },
    )
    assert utilidades.largura_texto("abc") == 3


def test_largura_texto_do_nucleo_ui(sondagem_limpa, monkeypatch):
    # Sem ultra_core.utilidades, a medida de ultra_core.ui.texto manda.
    monkeypatch.setattr(
        utilidades,
        "_sondado",
        {"nucleo": False, "texto_nucleo": lambda texto: 7},
    )
    assert utilidades.origem_largura() == "nucleo"
    assert utilidades.largura_texto("abc") == 7


def test_sondagem_falha_de_import_vira_ausencia(sondagem_limpa, monkeypatch):
    def importar(nome):
        raise ImportError(nome)

    monkeypatch.setattr(utilidades, "importlib", types.SimpleNamespace(import_module=importar))
    assert utilidades._do_nucleo("AsyncLimiter") is None
    assert utilidades._pacote("aiolimiter") is None
    assert utilidades.origem_limitador() == "local"
    assert utilidades.origem_largura() == "local"
    assert utilidades.largura_texto("ab") == 2
    # A falha fica cacheada: sondar de novo não tenta importar outra vez.
    assert utilidades._sondado["nucleo"] is False


def test_do_nucleo_atributo_ausente(sondagem_limpa, monkeypatch):
    monkeypatch.setattr(utilidades, "_sondado", {"nucleo": _modulo_falso(outra_coisa=1)})
    assert utilidades._do_nucleo("AsyncLimiter", "LimitadorAssincrono") is None


def test_trava_de_arquivo_converte_timeout_do_filelock(sondagem_limpa, monkeypatch, tmp_path):
    class Timeout(Exception):
        """Mesmo nome da exceção do filelock (não é OSError)."""

    class TravaOcupada:
        def __enter__(self):
            raise Timeout("ocupada")

        def __exit__(self, *args):
            return None

    monkeypatch.setattr(
        utilidades,
        "_sondado",
        {"nucleo": False, "filelock": _modulo_falso(FileLock=lambda caminho, timeout=-1.0: TravaOcupada())},
    )
    with pytest.raises(TimeoutError):
        with utilidades.trava_de_arquivo(str(tmp_path / "x.json"), timeout=0.1):
            pass


def test_trava_local_rota_windows(monkeypatch, tmp_path):
    # Sem Windows real: msvcrt falso registra as chamadas de locking.
    chamadas = []
    msvcrt_falso = types.SimpleNamespace(
        LK_NBLCK=2,
        LK_UNLCK=0,
        locking=lambda fd, modo, tamanho: chamadas.append((fd, modo, tamanho)),
    )
    monkeypatch.setattr(
        utilidades, "importlib", types.SimpleNamespace(import_module=lambda nome: msvcrt_falso)
    )
    monkeypatch.setattr(utilidades.os, "name", "nt")
    alvo = tmp_path / "fila.json"
    with utilidades.TravaArquivo(str(alvo), timeout=1.0):
        pass
    assert [modo for _fd, modo, _tam in chamadas] == [2, 0]  # trava e destrava
    assert all(tamanho == 1 for _fd, _modo, tamanho in chamadas)


def test_largura_sondagem_texto_nucleo(sondagem_limpa, monkeypatch):
    modulo = types.SimpleNamespace(largura_celulas=lambda texto: 9)
    monkeypatch.setattr(utilidades, "importlib", types.SimpleNamespace(import_module=lambda nome: modulo))
    monkeypatch.setattr(utilidades, "_sondado", {"nucleo": False})
    assert utilidades.origem_largura() == "nucleo"
    assert utilidades.largura_texto("abc") == 9


def test_trava_de_arquivo_outra_excecao_sobe_como_veio(sondagem_limpa, monkeypatch, tmp_path):
    class TravaQuebrada:
        def __enter__(self):
            raise ValueError("quebrou")

        def __exit__(self, *args):
            return None

    monkeypatch.setattr(
        utilidades,
        "_sondado",
        {"nucleo": False, "filelock": _modulo_falso(FileLock=lambda caminho, timeout=-1.0: TravaQuebrada())},
    )
    with pytest.raises(ValueError, match="quebrou"):
        with utilidades.trava_de_arquivo(str(tmp_path / "x.json")):
            pass


# ---------------------------------------------------------------------------
# plataforma: reserva local (núcleo antigo)
# ---------------------------------------------------------------------------


def test_plataforma_reserva_detecta_dispositivos(sem_nucleo):
    assert ponte.nucleo_tem_plataforma() is False
    assert ponte.eh_windows("win32") is True
    assert ponte.eh_windows("linux") is False
    assert ponte.detectar_dispositivo({}, "ios", "/home/x") == "ios"
    assert ponte.detectar_dispositivo({"TIDAL_DL_IOS_HOME": "/docs"}, "linux", "/home/x") == "ios"
    assert (
        ponte.detectar_dispositivo(
            {"HOME": "/var/mobile/Containers/Data/Application/UUID"}, "darwin", "/home/x"
        )
        == "ios"
    )
    assert ponte.detectar_dispositivo({}, "android", "/home/x") == "termux"
    assert (
        ponte.detectar_dispositivo({"PREFIX": "/data/data/com.termux/files/usr"}, "linux", "/x") == "termux"
    )
    assert ponte.detectar_dispositivo({}, "win32", "C:/Users/x") == "windows"
    assert ponte.detectar_dispositivo({}, "darwin", "/Users/x") == "macos"
    assert ponte.detectar_dispositivo({}, "linux", "/home/x") == "linux"
    assert ponte.detectar_dispositivo({}, "freebsd", "/home/x") == "outro"
    rotulos = [ponte.rotulo_dispositivo(d) for d in ("ios", "termux", "windows", "macos", "linux", "???")]
    assert rotulos == ["iOS/a-Shell", "Android/Termux", "Windows", "macOS", "Linux", "outro sistema"]


def test_plataforma_reserva_dividir_e_citar(sem_nucleo):
    assert ponte.dividir_comando(r'ffmpeg -i "a b.flac" C:\Users\x\tdl.exe', windows=True) == [
        "ffmpeg",
        "-i",
        "a b.flac",
        r"C:\Users\x\tdl.exe",
    ]
    # Barra antes de aspa: ímpar vira aspa literal, par fecha a aspa.
    assert ponte.dividir_comando(r'prog "a\"b" "" fim', windows=True) == ["prog", 'a"b', "", "fim"]
    assert ponte.dividir_comando(r'prog "a\\" b', windows=True) == ["prog", "a\\", "b"]
    assert ponte.dividir_comando("prog 'a b' c", windows=False) == ["prog", "a b", "c"]
    assert ponte.citar_argumento("a&b", windows=True) == '"a&b"'
    assert ponte.citar_argumento("", windows=True) == '""'
    assert ponte.citar_argumento("simples", windows=True) == "simples"
    assert ponte.citar_argumento('com"aspa', windows=True) == '"com\\"aspa"'
    assert ponte.juntar_comando(["prog", "a b"], windows=True) == 'prog "a b"'


def test_plataforma_reserva_expandir_caminho(sem_nucleo):
    env = {"PASTA": "A", "OUTRA": "B", "TERCEIRA": "C"}
    expandido = ponte.expandir_caminho(
        "~/Musica/%PASTA%/$OUTRA/${TERCEIRA}/%FALTA%/$FALTA", env=env, casa="/home/x"
    )
    assert expandido == "/home/x/Musica/A/B/C/%FALTA%/$FALTA"
    assert ponte.expandir_caminho("~", env={}, casa="/home/x") == "/home/x"
    # Marcador sem fecho fica como veio, nunca apaga meio caminho.
    assert ponte.expandir_caminho("%SOLTO", env={}, casa="/home/x") == "%SOLTO"
    assert ponte.expandir_caminho("${SOLTO", env={}, casa="/home/x") == "${SOLTO"
    assert ponte.expandir_caminho("preco $ solto", env={}, casa="/home/x") == "preco $ solto"


def test_plataforma_reserva_resolver_executavel(sem_nucleo, tmp_path):
    ferramenta = tmp_path / "ferramenta"
    ferramenta.write_text("#!/bin/sh\n", encoding="utf-8")
    ferramenta.chmod(0o755)
    env = {"PATH": str(tmp_path)}
    if os.name != "nt":
        assert ponte.resolver_executavel("ferramenta", env=env, windows=False) == str(ferramenta)
    assert ponte.resolver_executavel(str(ferramenta), env={}, windows=False) == str(ferramenta)
    assert ponte.resolver_executavel("nao-existe-mesmo", env=env, windows=False) is None
    assert ponte.resolver_executavel("  ", env=env, windows=False) is None
    # Windows: PATHEXT só da lista segura; .ps1 nunca resolve.
    (tmp_path / "tdl.exe").write_text("binario", encoding="utf-8")
    (tmp_path / "script.ps1").write_text("script", encoding="utf-8")
    env_win = {"PATH": str(tmp_path), "PATHEXT": ".PS1;.EXE"}
    assert ponte.resolver_executavel("tdl", env=env_win, windows=True) == str(tmp_path / "tdl.exe")
    assert ponte.resolver_executavel("script", env=env_win, windows=True) is None
    assert ponte.resolver_executavel(str(tmp_path / "tdl"), env={}, windows=True) == str(tmp_path / "tdl.exe")
    assert ponte.resolver_executavel(str(tmp_path / "sumiu"), env={}, windows=True) is None


def test_plataforma_reserva_pastas_nativas(sem_nucleo, tmp_path):
    casa = str(tmp_path)
    esperado_config = {
        "ios": os.path.join(casa, "Documents", ".tidal-dl"),
        "windows": os.path.join(casa, "AppData", "Roaming", "tidal-dl"),
        "macos": os.path.join(casa, "Library", "Application Support", "tidal-dl"),
        "termux": os.path.join(casa, ".config", "tidal-dl"),
        "linux": os.path.join(casa, ".config", "tidal-dl"),
    }
    esperado_cache = {
        "ios": os.path.join(casa, "Documents", ".tidal-dl", "cache"),
        "windows": os.path.join(casa, "AppData", "Local", "tidal-dl", "Cache"),
        "macos": os.path.join(casa, "Library", "Caches", "tidal-dl"),
        "termux": os.path.join(casa, ".cache", "tidal-dl"),
        "linux": os.path.join(casa, ".cache", "tidal-dl"),
    }
    for dispositivo in esperado_config:
        assert (
            ponte.pasta_config_nativa("tidal-dl", env={}, casa=casa, dispositivo=dispositivo)
            == esperado_config[dispositivo]
        )
        assert (
            ponte.pasta_cache_nativa("tidal-dl", env={}, casa=casa, dispositivo=dispositivo)
            == esperado_cache[dispositivo]
        )
    # Variáveis do sistema mandam quando existem.
    assert ponte.pasta_config_nativa(
        "app", env={"APPDATA": "D:/Roaming"}, casa=casa, dispositivo="windows"
    ) == os.path.join("D:/Roaming", "app")
    assert ponte.pasta_cache_nativa(
        "app", env={"LOCALAPPDATA": "D:/Local"}, casa=casa, dispositivo="windows"
    ) == os.path.join("D:/Local", "app", "Cache")
    assert ponte.pasta_config_nativa(
        "app", env={"XDG_CONFIG_HOME": "/xdg/config"}, casa=casa, dispositivo="linux"
    ) == os.path.join("/xdg/config", "app")
    assert ponte.pasta_cache_nativa(
        "app", env={"XDG_CACHE_HOME": "/xdg/cache"}, casa=casa, dispositivo="linux"
    ) == os.path.join("/xdg/cache", "app")


def test_plataforma_reserva_downloads_padrao(sem_nucleo, tmp_path):
    casa = str(tmp_path)
    assert ponte.pasta_downloads_padrao(env={}, casa=casa, dispositivo="ios") == os.path.join(
        casa, "Documents"
    )
    assert ponte.pasta_downloads_padrao(env={}, casa=casa, dispositivo="windows") == os.path.join(
        casa, "Downloads"
    )
    assert ponte.pasta_downloads_padrao(env={}, casa=casa, dispositivo="termux") == os.path.join(
        casa, "Downloads"
    )
    (tmp_path / "storage").mkdir()
    assert ponte.pasta_downloads_padrao(env={}, casa=casa, dispositivo="termux") == os.path.join(
        casa, "storage", "shared", "Download"
    )
    # normpath: a expansão mantém o "/" do XDG mesmo rodando no Windows.
    assert os.path.normpath(
        ponte.pasta_downloads_padrao(env={"XDG_DOWNLOAD_DIR": "~/Baixados"}, casa=casa, dispositivo="linux")
    ) == os.path.normpath(os.path.join(casa, "Baixados"))


def test_plataforma_reserva_terminal(sem_nucleo):
    assert ponte.preparar_terminal(sistema="linux", fluxos=[]) == {
        "windows": False,
        "vt": False,
        "utf8": True,
    }
    reconfigurados = []

    class FluxoBom:
        def reconfigure(self, **kwargs):
            reconfigurados.append(kwargs)

    class FluxoRuim:
        def reconfigure(self, **kwargs):
            raise ValueError("encoding fixo")

    estado = ponte.preparar_terminal(sistema="linux", fluxos=[FluxoBom(), FluxoRuim(), object()])
    assert reconfigurados == [{"encoding": "utf-8", "errors": "replace"}]
    assert estado["utf8"] is False

    class Saida:
        encoding = "UTF-8"

        def isatty(self):
            return True

    assert ponte.estado_terminal(env={"NO_COLOR": "1", "TERM": "xterm"}, sistema="linux", fluxo=Saida()) == {
        "tty": True,
        "encoding": "UTF-8",
        "utf8": True,
        "no_color": True,
        "term": "xterm",
        "vt": True,
    }

    # Windows sem WT/ANSICON/TERM_PROGRAM: sem VT conhecido.
    class SaidaCp1252:
        encoding = "cp1252"

    estado_win = ponte.estado_terminal(env={}, sistema="win32", fluxo=SaidaCp1252())
    assert estado_win["utf8"] is False
    assert estado_win["vt"] is False
    assert estado_win["tty"] is False


def test_plataforma_reserva_notificacao(sem_nucleo):
    assert ponte.comando_notificacao("t", "m", dispositivo="termux") == [
        "termux-notification",
        "--title",
        "t",
        "--content",
        "m",
    ]
    assert ponte.comando_notificacao("t", "m", dispositivo="linux") == ["notify-send", "t", "m"]
    mac = ponte.comando_notificacao('t"it', 'm"sg', dispositivo="macos")
    assert mac[0] == "osascript"
    assert '"' not in mac[2].split("display notification ", 1)[1].rsplit(" with title", 1)[0].strip('"')
    win = ponte.comando_notificacao("t", "m'sg", dispositivo="windows")
    assert win[:3] == ["powershell", "-NoProfile", "-Command"]
    assert "m''sg" in win[3]  # aspa simples dobrada no PowerShell
    assert ponte.comando_notificacao("t", "m", dispositivo="ios") is None

    # Opt-in desligado nunca chama o runner.
    assert ponte.notificar("t", "m", dispositivo="linux", runner=lambda *a, **k: 1 / 0) is False
    # Sem rota (iOS) devolve False sem levantar.
    assert ponte.notificar("t", "m", habilitado=True, dispositivo="ios") is False
    ok = ponte.notificar(
        "t",
        "m",
        habilitado=True,
        dispositivo="linux",
        runner=lambda comando, **kwargs: types.SimpleNamespace(returncode=0),
    )
    assert ok is True
    falhou = ponte.notificar(
        "t",
        "m",
        habilitado=True,
        dispositivo="linux",
        runner=lambda comando, **kwargs: types.SimpleNamespace(returncode=1),
    )
    assert falhou is False

    def runner_quebra(comando, **kwargs):
        raise OSError("sem notify-send")

    assert ponte.notificar("t", "m", habilitado=True, dispositivo="linux", runner=runner_quebra) is False


def test_plataforma_reserva_sinais(sem_nucleo):
    recebidos = []
    anterior = signal.getsignal(signal.SIGTERM)
    with ponte.sinais_encerramento(recebidos.append, sinais=[signal.SIGTERM]):
        handler = signal.getsignal(signal.SIGTERM)
        assert handler is not anterior
        handler(signal.SIGTERM, None)
    assert recebidos == [signal.SIGTERM]
    assert signal.getsignal(signal.SIGTERM) is anterior

    # Fora da thread principal vira no-op (não levanta ValueError).
    erros = []

    def fora_da_principal():
        try:
            with ponte.sinais_encerramento(lambda numero: None, sinais=[signal.SIGTERM]):
                pass
        except BaseException as exc:  # noqa: BLE001 - o teste registra p/ afirmar
            erros.append(exc)

    fio = threading.Thread(target=fora_da_principal)
    fio.start()
    fio.join(timeout=5)
    assert erros == []


# ---------------------------------------------------------------------------
# search_prompt: construção real da caixa e rotas de erro
# ---------------------------------------------------------------------------


def test_search_prompt_constroi_caixa_real(monkeypatch):
    from prompt_toolkit.application import Application
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput
    from prompt_toolkit.widgets.base import Border

    # Sem console real: no CI Windows, Application() sem output levanta
    # NoConsoleScreenBufferError já na construção. Input/output dummy
    # mantêm a construção real (layout, Frame, bindings) sem terminal.
    def application_dummy(*args, **kwargs):
        kwargs.setdefault("input", create_pipe_input())
        kwargs.setdefault("output", DummyOutput())
        return Application(*args, **kwargs)

    monkeypatch.setattr("prompt_toolkit.application.Application", application_dummy)
    cantos_antes = (Border.TOP_LEFT, Border.TOP_RIGHT, Border.BOTTOM_LEFT, Border.BOTTOM_RIGHT)
    app = search_prompt._build_application("faixas")
    assert isinstance(app, Application)
    # Os cantos arredondados são só durante a construção do Frame.
    assert (Border.TOP_LEFT, Border.TOP_RIGHT, Border.BOTTOM_LEFT, Border.BOTTOM_RIGHT) == cantos_antes
    assert search_prompt._hex_accent().startswith("#")
    assert len(search_prompt._hex_accent()) == 7

    # Enter aceita o texto; Ctrl+C cancela; Ctrl+D só sai com campo vazio.
    saidas = []
    app.exit = lambda result=None, exception=None: saidas.append((result, exception))
    buffer = app.layout.current_buffer
    buffer.text = "baco exu"
    buffer.validate_and_handle()
    assert saidas == [("baco exu", None)]
    handlers = {binding.keys[0].value: binding.handler for binding in app.key_bindings.bindings}
    evento = types.SimpleNamespace(app=app)
    handlers["c-d"](evento)  # com texto, Ctrl+D não sai
    assert len(saidas) == 1
    handlers["c-c"](evento)
    assert saidas[-1] == (None, KeyboardInterrupt)
    buffer.text = ""
    handlers["c-d"](evento)
    assert saidas[-1] == (None, EOFError)


def test_search_prompt_largura_e_interruptores():
    assert search_prompt.box_width(10) == search_prompt.MIN_BOX_WIDTH
    assert search_prompt.box_width(0) == search_prompt.MIN_BOX_WIDTH
    for valor in ("1", "true", "YES", " on "):
        assert search_prompt.box_enabled({"TIDAL_DL_SIMPLE_PROMPT": valor}) is False
    assert search_prompt.box_enabled({"TIDAL_DL_SIMPLE_PROMPT": "0"}) is True


def test_search_prompt_erro_cai_no_fallback_e_avisa_uma_vez(monkeypatch, caplog):
    monkeypatch.setattr(search_prompt, "_warned", False)

    async def fallback():
        return "simples"

    def build_quebra(rotulo):
        raise RuntimeError("terminal exótico")

    with caplog.at_level("WARNING", logger=search_prompt.logger.name):
        assert asyncio.run(search_prompt.ask_query("faixas", fallback, build_app=build_quebra)) == "simples"
        assert asyncio.run(search_prompt.ask_query("faixas", fallback, build_app=build_quebra)) == "simples"
    avisos = [registro for registro in caplog.records if "Caixa de busca" in registro.getMessage()]
    assert len(avisos) == 1


def test_search_prompt_sucesso_devolve_texto():
    class AppFalso:
        async def run_async(self):
            return "termo digitado"

    async def fallback():
        return "não devia"

    assert asyncio.run(search_prompt.ask_query("álbuns", fallback, build_app=lambda _: AppFalso())) == (
        "termo digitado"
    )


@pytest.mark.parametrize("excecao", [KeyboardInterrupt, EOFError])
def test_search_prompt_cancelamento_sobe(excecao):
    async def fallback():
        return "não devia"

    def build_cancela(rotulo):
        raise excecao

    with pytest.raises(excecao):
        asyncio.run(search_prompt.ask_query("faixas", fallback, build_app=build_cancela))


# ---------------------------------------------------------------------------
# report_viewer: shim do report.html
# ---------------------------------------------------------------------------


def test_report_viewer_shim_reexporta_e_propaga():
    from ultra_core.auxiliares import report_viewer as nucleo

    from tidal_dl.auxiliares import report_viewer as shim

    assert shim.REPORT_FILENAME == nucleo.REPORT_FILENAME
    assert shim.renderizar_html is nucleo.renderizar_html
    assert shim.esc('<a>&"') == "&lt;a&gt;&amp;&quot;"
    assert shim._badge("ok") == '<span class="badge chip">ok</span>'
    assert shim._fmt_dt(None) == "-"
    assert "2026" in shim._fmt_dt("2026-12-23T10:00:00")
    html = shim.renderizar_html({})
    assert html.startswith("<!DOCTYPE html>")
    assert 'lang="pt-BR"' in html
    # Atribuir no shim propaga p/ o núcleo (monkeypatch de teste vale).
    original = nucleo.REPORT_FILENAME
    try:
        shim.REPORT_FILENAME = "outro.json"
        assert nucleo.REPORT_FILENAME == "outro.json"
    finally:
        shim.REPORT_FILENAME = original


def test_report_viewer_carregar(tmp_path):
    from tidal_dl.auxiliares import report_viewer as shim

    caminho = tmp_path / shim.REPORT_FILENAME
    caminho.write_text(json.dumps({"itens": []}), encoding="utf-8")
    assert shim.carregar_report(str(caminho)) == {"itens": []}
    with pytest.raises(FileNotFoundError):
        shim.carregar_report(str(tmp_path / "sumiu.json"))
