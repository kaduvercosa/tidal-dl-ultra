"""Cross-platform do tidal: ponte p/ o ultra-core PR #34 e adoção local.

Simulação em Linux (sem aparelho Windows/macOS/Termux real): detecção,
pastas nativas, parse Windows, orçamento/colisão, backup sem segredos,
completion PowerShell, hooks exemplos, doctor completo, --sem-videos,
--abrir-pasta, notificação opt-in e SIGTERM.
"""

from __future__ import annotations

import asyncio
import os
import signal
import unicodedata

import pytest
from scenario import Scenario
from test_ashell_eperm import _album_com_videos

from tidal_dl.compatibilidade import plataforma as ponte


def run(c):
    return asyncio.run(c)


# ---------------------------------------------------------------------------
# Detecção e pastas nativas (simulação)
# ---------------------------------------------------------------------------


def test_detectar_dispositivo_simulacao():
    assert ponte.detectar_dispositivo({}, "win32", "C:\\Users\\Eduardo") == "windows"
    assert ponte.detectar_dispositivo({}, "darwin", "/Users/eduardo") == "macos"
    assert ponte.detectar_dispositivo({}, "linux", "/home/eduardo") == "linux"
    assert (
        ponte.detectar_dispositivo(
            {"TERMUX_VERSION": "0.118", "PREFIX": "/data/data/com.termux/files/usr"},
            "linux",
            "/data/data/com.termux/files/home",
        )
        == "termux"
    )
    assert (
        ponte.detectar_dispositivo(
            {}, "darwin", "/private/var/mobile/Containers/Data/Application/UUID"
        )
        == "ios"
    )


def test_pastas_nativas_simulacao():
    win = ponte.pasta_config_nativa(
        "tidal-dl", env={"APPDATA": "C:\\Users\\Eduardo\\AppData\\Roaming"}, sistema="win32", casa="C:\\Users\\Eduardo"
    )
    assert win.endswith(os.path.join("Roaming", "tidal-dl"))
    mac = ponte.pasta_config_nativa("tidal-dl", env={}, sistema="darwin", casa="/Users/eduardo")
    assert mac == os.path.join("/Users/eduardo", "Library", "Application Support", "tidal-dl")
    linux = ponte.pasta_config_nativa(
        "tidal-dl", env={"XDG_CONFIG_HOME": "/home/eduardo/.config"}, sistema="linux", casa="/home/eduardo"
    )
    assert linux == os.path.join("/home/eduardo/.config", "tidal-dl")
    termux = ponte.pasta_config_nativa(
        "tidal-dl",
        env={"TERMUX_VERSION": "0.118"},
        sistema="linux",
        casa="/data/data/com.termux/files/home",
    )
    assert termux.endswith(os.path.join(".config", "tidal-dl"))


def test_termux_destino_padrao_simulacao(tmp_path):
    casa = tmp_path / "home"
    casa.mkdir()
    env = {"TERMUX_VERSION": "0.118"}
    # Sem termux-setup-storage: dentro da casa do app.
    assert ponte.pasta_downloads_padrao(env=env, sistema="linux", casa=str(casa)) == str(
        casa / "Downloads"
    )
    # Com ~/storage: Download compartilhado, visível nos outros apps.
    (casa / "storage").mkdir()
    assert ponte.pasta_downloads_padrao(env=env, sistema="linux", casa=str(casa)) == str(
        casa / "storage" / "shared" / "Download"
    )


def test_default_download_folder_termux(tmp_path, monkeypatch):
    from tidal_dl.auxiliares.utils import default_download_folder

    casa = tmp_path / "home"
    (casa / "storage").mkdir(parents=True)
    monkeypatch.setenv("TERMUX_VERSION", "0.118")
    monkeypatch.setenv("HOME", str(casa))
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    assert default_download_folder() == str(casa / "storage" / "shared" / "Download" / "TidalDownloads")


# ---------------------------------------------------------------------------
# Parse Windows / expansão / executável
# ---------------------------------------------------------------------------


def test_dividir_comando_windows_preserva_barras():
    assert ponte.dividir_comando(r"C:\Users\Eduardo\tdl.exe dl --quiet", windows=True) == [
        r"C:\Users\Eduardo\tdl.exe",
        "dl",
        "--quiet",
    ]
    assert ponte.dividir_comando(
        r'"C:\Program Files\tdl.exe" dl "https://tidal.com/browse/album/1?x=1&y=2"',
        windows=True,
    ) == [r"C:\Program Files\tdl.exe", "dl", "https://tidal.com/browse/album/1?x=1&y=2"]
    assert ponte.dividir_comando("tdl dl 'a b'", windows=False) == ["tdl", "dl", "a b"]


def test_citar_argumento_windows_protege_do_cmd():
    assert ponte.citar_argumento("https://tidal.com/browse/album/1?a=1&b=2", windows=True).startswith('"')
    assert ponte.citar_argumento("album", windows=True) == "album"
    assert ponte.juntar_comando(["tdl", "dl", "a b"], windows=False) == "tdl dl 'a b'"


def test_expandir_caminho_variaveis():
    env = {"USERPROFILE": "C:\\Users\\Eduardo", "HOME": "/home/eduardo"}
    assert ponte.expandir_caminho(r"%USERPROFILE%\Music", env=env) == r"C:\Users\Eduardo\Music"
    assert ponte.expandir_caminho("$HOME/Music", env=env) == "/home/eduardo/Music"
    assert ponte.expandir_caminho("${HOME}/Music", env=env) == "/home/eduardo/Music"
    # Desconhecida fica como veio: nunca apaga meio caminho.
    assert ponte.expandir_caminho("%NAO_EXISTE%/Music", env=env) == "%NAO_EXISTE%/Music"


def test_resolver_executavel_windows_pathext(tmp_path):
    exe = tmp_path / "ffmpeg.exe"
    exe.write_text("binario falso", encoding="utf-8")
    env = {"PATH": str(tmp_path)}
    # Caixa exata do arquivo: em filesystem sem distinção de caixa
    # (APFS/NTFS) tentar ".EXE" antes casava com o ffmpeg.exe e
    # devolvia o caminho maiúsculo (falha do CI macOS 2026-12-21).
    assert ponte.resolver_executavel("ffmpeg", env=env, windows=True) == str(exe)
    assert ponte.resolver_executavel("nao-existe", env=env, windows=True) is None


def test_resolver_executavel_windows_pathext_do_ambiente(tmp_path):
    exe = tmp_path / "ffmpeg.exe"
    exe.write_text("binario falso", encoding="utf-8")
    (tmp_path / "ferramenta.ps1").write_text("script", encoding="utf-8")
    env = {"PATH": str(tmp_path), "PATHEXT": ".EXE;.BAT;.CMD"}
    assert ponte.resolver_executavel("ffmpeg", env=env, windows=True) == str(exe)
    # Extensão fora da lista segura nunca entra, mesmo vindo do PATHEXT.
    env_inseguro = {"PATH": str(tmp_path), "PATHEXT": ".PS1;.EXE"}
    assert ponte.resolver_executavel("ferramenta", env=env_inseguro, windows=True) is None
    assert ponte.resolver_executavel("ffmpeg", env=env_inseguro, windows=True) == str(exe)


def test_resolver_executavel_windows_extensao_maiuscula(tmp_path):
    exe = tmp_path / "FFMPEG.EXE"
    exe.write_text("binario falso", encoding="utf-8")
    env = {"PATH": str(tmp_path)}
    achado = ponte.resolver_executavel("FFMPEG", env=env, windows=True)
    # No Linux (simulação) só a variante maiúscula casa; no APFS/NTFS
    # a minúscula casaria antes com o mesmo arquivo -- nos dois casos
    # o caminho devolvido aponta para o arquivo que existe.
    assert achado is not None and os.path.isfile(achado)


def test_conftest_guarda_input_real_da_plataforma():
    # Regressão do CI Windows: o conftest importava Vt100Input, cujo
    # módulo tem ``assert sys.platform != "win32"`` -- AssertionError
    # na coleta, suíte inteira sem rodar. A guarda precisa barrar o
    # input real DESTA plataforma (Win32Input no Windows, Vt100Input
    # nos POSIX/iOS) e deixar pipe/dummy passar.
    import sys

    from prompt_toolkit.application import Application
    from prompt_toolkit.input import DummyInput
    from prompt_toolkit.output import DummyOutput

    if sys.platform == "win32":
        from prompt_toolkit.input.win32 import Win32Input as InputReal
    else:
        from prompt_toolkit.input.vt100 import Vt100Input as InputReal

    # output dummy também: sem console (runner Windows) o Win32Output
    # real levanta NoConsoleScreenBufferError já na construção.
    app = Application(input=DummyInput(), output=DummyOutput())
    app.input = object.__new__(InputReal)  # sem abrir terminal de verdade
    with pytest.raises(AssertionError, match="terminal real"):
        run(app.run_async())


# ---------------------------------------------------------------------------
# Orçamento de caminho e colisão
# ---------------------------------------------------------------------------


def test_orcamento_caminho_windows_total_e_componente():
    base = "C:\\Users\\Eduardo\\Music"
    relativo = "Artista - " + "Álbum Longo " * 30 + "/01. " + "Faixa Longa " * 30 + ".flac"
    final = ponte.ajustar_caminho_total(base, relativo, sistema="win32")
    assert len(final) <= 260
    for parte in final.replace("\\", "/").split("/"):
        assert len(parte.encode("utf-8")) <= 255
    assert final.endswith(".flac")


def test_orcamento_base_longa_demais_e_erro_claro():
    with pytest.raises(ValueError, match="pasta base longa demais"):
        ponte.ajustar_caminho_total("C:\\" + "pasta\\" * 60, "album/faixa.flac", sistema="win32")


def test_truncar_componente_bytes_preserva_extensao_e_fim():
    nome = "á" * 200 + " [FLAC 24/96].flac"
    cortado = ponte.truncar_componente_bytes(nome)
    assert len(cortado.encode("utf-8")) <= 255
    assert cortado.endswith("[FLAC 24/96].flac")


def test_colisao_caixa_e_nfc_nfd(tmp_path):
    existente = tmp_path / "Música.flac"
    existente.write_bytes(b"x")
    # Mesmo nome exato: retomada, volta como veio (sem sufixo).
    assert ponte.caminho_final(str(tmp_path), "Música.flac") == str(existente)
    # Só caixa diferente: o Windows/APFS enxerga como o mesmo arquivo.
    assert ponte.caminho_final(str(tmp_path), "música.flac").endswith("música (2).flac")
    # NFD normaliza p/ NFC: é o próprio arquivo existente (retomada).
    nfd = unicodedata.normalize("NFD", "Música.flac")
    assert ponte.caminho_final(str(tmp_path), nfd) == str(existente)
    assert ponte.chave_colisao("Álbum/01 - Música.flac") == ponte.chave_colisao(
        unicodedata.normalize("NFD", "álbum/01 - música.flac")
    )


# ---------------------------------------------------------------------------
# Terminal, notificação, sinais, hooks
# ---------------------------------------------------------------------------


def test_preparar_e_estado_terminal():
    class Fluxo:
        encoding = "cp1252"

        def __init__(self):
            self.reconfigurado = None

        def reconfigure(self, encoding, errors):
            self.reconfigurado = (encoding, errors)
            self.encoding = encoding

        def isatty(self):
            return True

    fluxo = Fluxo()
    estado = ponte.preparar_terminal(sistema="linux", fluxos=[fluxo])
    assert fluxo.reconfigurado == ("utf-8", "replace")
    assert estado["utf8"] is True and estado["windows"] is False
    assert ponte.estado_terminal(env={"NO_COLOR": "1"}, sistema="linux", fluxo=fluxo)["no_color"] is True


def test_notificacao_so_com_opt_in():
    chamadas = []

    class Resultado:
        returncode = 0

    def runner(comando, **kwargs):
        chamadas.append(comando)
        return Resultado()

    assert ponte.notificar("t", "m", habilitado=False, dispositivo="linux", runner=runner) is False
    assert chamadas == []
    assert ponte.notificar("t", "m", habilitado=True, dispositivo="linux", runner=runner) is True
    assert chamadas[0][0] == "notify-send"
    assert ponte.comando_notificacao("t", "m", dispositivo="termux")[0] == "termux-notification"
    assert ponte.comando_notificacao("t", "m", dispositivo="ios") is None


def test_sinais_encerramento_restaura_handler():
    antes = signal.getsignal(signal.SIGTERM)
    recebidos = []
    with ponte.sinais_encerramento(recebidos.append, sinais=[signal.SIGTERM]):
        if os.name == "nt":
            # No Windows, os.kill(pid, SIGTERM) chama TerminateProcess
            # e mata o processo do pytest na hora (handler nunca roda;
            # a suíte morria na posição aleatória deste teste, sem
            # JUnit). Invoca o handler instalado direto: prova a
            # instalação/restauração sem matar a suíte.
            handler = signal.getsignal(signal.SIGTERM)
            assert callable(handler)
            handler(signal.SIGTERM, None)
        else:
            os.kill(os.getpid(), signal.SIGTERM)
    assert recebidos == [signal.SIGTERM]
    assert signal.getsignal(signal.SIGTERM) == antes


def test_exemplos_hooks_por_shell():
    texto = ponte.exemplos_hooks()
    for trecho in ("PowerShell", "CMD", "bash/zsh", "Termux", "TIDAL_DL_PASTA"):
        assert trecho in texto


def test_abrir_pasta_comando_por_dispositivo(tmp_path):
    assert ponte.comando_abrir_pasta(str(tmp_path), dispositivo="windows")[0] == "explorer"
    assert ponte.comando_abrir_pasta(str(tmp_path), dispositivo="macos")[0] == "open"
    assert ponte.comando_abrir_pasta(str(tmp_path), dispositivo="linux")[0] == "xdg-open"
    assert ponte.comando_abrir_pasta(str(tmp_path), dispositivo="termux")[0] == "termux-open"
    assert ponte.comando_abrir_pasta(str(tmp_path), dispositivo="ios") is None
    chamadas = []
    assert (
        ponte.abrir_pasta(
            str(tmp_path), dispositivo="linux", runner=lambda comando, **kw: chamadas.append(comando)
        )
        is True
    )
    assert chamadas and chamadas[0][0] == "xdg-open"
    assert ponte.abrir_pasta(str(tmp_path / "nao-existe"), dispositivo="linux") is False


# ---------------------------------------------------------------------------
# Backup/export sem segredos
# ---------------------------------------------------------------------------


def test_backup_sem_segredos_redige_e_nao_sobrescreve(tmp_path):
    cfg = tmp_path / "config.ini"
    cfg.write_text(
        "[tidal]\nquality = 3\ndirectory = ~/Music\naccess_token = segredo123\n"
        "webhook_secret = outro-segredo\nntfy_token =\n  continuacao-secreta\n",
        encoding="utf-8",
    )
    destino = ponte.backup_sem_segredos(str(cfg))
    texto = open(destino, encoding="utf-8").read()
    assert "quality = 3" in texto and "directory = ~/Music" in texto
    assert "segredo123" not in texto and "outro-segredo" not in texto
    assert "continuacao-secreta" not in texto
    assert texto.count("<redacted>") >= 2
    # Destino existente (inclusive o próprio config) nunca sobrescreve.
    with pytest.raises(FileExistsError):
        ponte.backup_sem_segredos(str(cfg), str(cfg))
    with pytest.raises(FileExistsError):
        ponte.backup_sem_segredos(str(cfg), destino)
    # O config ativo fica intacto.
    assert "segredo123" in cfg.read_text(encoding="utf-8")


def test_config_backup_e_exportar_cli(tmp_path, monkeypatch, capsys):
    from tidal_dl.cli import async_main

    cfg_dir = tmp_path / "cfg"
    (cfg_dir / "tidal-dl").mkdir(parents=True)
    cfg = cfg_dir / "tidal-dl" / "config.ini"
    cfg.write_text("[tidal]\nquality = 2\nrefresh_token = segredo\n", encoding="utf-8")
    monkeypatch.setenv("CONFIG_DIR", str(cfg_dir))
    assert run(async_main(["config", "exportar"])) == 0
    saida = capsys.readouterr().out
    assert "quality = 2" in saida and "segredo" not in saida and "<redacted>" in saida
    assert run(async_main(["config", "backup"])) == 0
    backups = list((cfg_dir / "tidal-dl").glob("config.ini.backup.ini"))
    assert len(backups) == 1 and "segredo" not in backups[0].read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Completion PowerShell, hooks exemplos, doctor completo
# ---------------------------------------------------------------------------


def test_completion_powershell_do_parser_real():
    from tidal_dl.auxiliares.completion import gerar_completion
    from tidal_dl.cli.commands import build_parser

    script = gerar_completion(build_parser(), "powershell")
    assert "Register-ArgumentCompleter" in script
    assert "-Native" in script
    assert "'dl'" in script and "'--sem-videos'" in script and "'--abrir-pasta'" in script
    assert "$PROFILE" in script


def test_hooks_exemplos_cli(capsys):
    from tidal_dl.cli import async_main

    assert run(async_main(["hooks", "exemplos"])) == 0
    saida = capsys.readouterr().out
    assert "PowerShell" in saida and "TIDAL_DL_PASTA" in saida


def test_doctor_completo_inclui_cross_platform(tmp_path):
    from tidal_dl.auxiliares import doctor

    resultados = doctor.run_checks(
        config_file=str(tmp_path / "config.ini"),
        downloads_db=str(tmp_path / "tidal_dl.db"),
        library_db=str(tmp_path / "library.db"),
        directory=str(tmp_path),
        completo=True,
        fila_dir=str(tmp_path / "fila"),
    )
    nomes = {r.name for r in resultados}
    assert {"Dispositivo", "Pasta de config nativa", "Terminal", "Fila"} <= nomes
    dados = doctor.to_json(resultados)
    assert all(set(item) == {"level", "name", "detail"} for item in dados)


# ---------------------------------------------------------------------------
# --sem-videos / --abrir-pasta / --notificar
# ---------------------------------------------------------------------------


def test_flags_parseiam_e_aplicam(tmp_path):
    from tidal_dl.settings import TidalDLSettings

    from tidal_dl.cli.commands import build_parser

    args = build_parser().parse_args(
        ["dl", "https://tidal.com/browse/album/10", "--sem-videos", "--abrir-pasta", "--notificar"]
    )
    settings = TidalDLSettings(
        directory=str(tmp_path / "musicas"), video_directory=str(tmp_path / "videos")
    )
    settings.apply_args(args)
    assert settings.sem_videos and settings.abrir_pasta and settings.notificar


def test_so_videos_e_sem_videos_conflitam(tmp_path):
    from tidal_dl.exceptions import ConfigError
    from tidal_dl.settings import TidalDLSettings

    from tidal_dl.cli.commands import build_parser

    args = build_parser().parse_args(
        ["dl", "https://tidal.com/browse/album/10", "--so-videos", "--sem-videos"]
    )
    settings = TidalDLSettings(
        directory=str(tmp_path / "musicas"), video_directory=str(tmp_path / "videos")
    )
    with pytest.raises(ConfigError, match="se anulam"):
        settings.apply_args(args)


def test_album_sem_videos_baixa_so_musicas(tmp_path, capsys):
    sc = _album_com_videos(Scenario(tmp_path, tracks=3), videos=2)
    sc.settings.sem_videos = True
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert res.ok and len(res.tracks) == 3
    assert all(t.item_kind != "vídeo" and t.success for t in res.tracks)
    assert "ignorados" in out and "(--sem-videos)" in out
    videos = [
        nome
        for _raiz, _pastas, arquivos in os.walk(tmp_path)
        for nome in arquivos
        if nome.endswith(".mp4")
    ]
    assert videos == []


def test_notificar_config_opt_in(tmp_path):
    from tidal_dl.settings import TidalDLSettings

    cfg = tmp_path / "config.ini"
    cfg.write_text("[tidal]\nnotificar = true\n", encoding="utf-8")
    assert TidalDLSettings.from_config(str(cfg)).notificar is True
    cfg.write_text("[tidal]\nquality = 2\n", encoding="utf-8")
    assert TidalDLSettings.from_config(str(cfg)).notificar is False


# ---------------------------------------------------------------------------
# Regressões do review devin-ai (PR #117)
# ---------------------------------------------------------------------------


def test_orcamento_base_quase_no_limite_nao_trava():
    # Base de 237 chars + nome longo .flac: sobram 22 p/ a folha; o
    # laço tem que encurtar até caber (antes girava no piso de 24).
    base = "C:\\" + "p" * 235
    final = ponte.ajustar_caminho_total(
        base, "Nome Longo " * 10 + ".flac", sistema="win32", ultimo_e_arquivo=True
    )
    assert len(final) <= 260 and final.endswith(".flac")
    # Sem espaço nenhum: erro claro, nunca laço infinito.
    with pytest.raises(ValueError, match="não cabe|longa demais"):
        ponte.ajustar_caminho_total("C:\\" + "p" * 255, "faixa.flac", sistema="win32")


def test_publicacao_sem_hard_link_termux(tmp_path, monkeypatch):
    from tidal_dl.downloads.downloader import _publish_no_replace

    staged = tmp_path / ".tidal-stage-x.flac"
    staged.write_bytes(b"audio")
    destino = tmp_path / "01. Faixa.flac"

    def sem_hard_link(origem, alvo):
        raise OSError(1, "Operation not permitted")

    monkeypatch.setattr(os, "link", sem_hard_link)
    _publish_no_replace(str(staged), str(destino))
    assert destino.read_bytes() == b"audio"
    assert not staged.exists()
    # Destino existente nunca sobrescreve, nem no caminho da cópia.
    outro = tmp_path / ".tidal-stage-y.flac"
    outro.write_bytes(b"outro")
    with pytest.raises(FileExistsError):
        _publish_no_replace(str(outro), str(destino))
    assert destino.read_bytes() == b"audio"


def test_backup_redige_destinos_secretos_de_hooks(tmp_path):
    cfg = tmp_path / "config.ini"
    cfg.write_text(
        "[tidal]\nwebhook_url = https://exemplo.com/segredo\nntfy = topico-secreto\n"
        "webhook_events = sessao\nquality = 2\n",
        encoding="utf-8",
    )
    texto = ponte.texto_sem_segredos(cfg.read_text(encoding="utf-8"))
    assert "segredo" not in texto and "topico-secreto" not in texto
    assert "quality = 2" in texto


def test_completion_powershell_virgulas_entre_literais():
    from tidal_dl.auxiliares.completion import gerar_completion
    from tidal_dl.cli.commands import build_parser

    script = gerar_completion(build_parser(), "powershell")
    assert "@('dl', " in script or "', '" in script
    assert "'dl' 'doctor'" not in script


def test_existente_com_nome_encurtado(tmp_path):
    from tidal_dl.downloads.downloader import Downloader

    base = "01. " + "Nome Muito Longo " * 20
    gravado = ponte.caminho_final(str(tmp_path), base + ".flac")
    with open(gravado, "wb") as arquivo:
        arquivo.write(b"audio")
    downloader = object.__new__(Downloader)  # _existing não usa api/settings
    assert downloader._existing(str(tmp_path), base) == gravado


def test_config_legado_windows_local_e_macos(tmp_path, monkeypatch):
    from tidal_dl.auxiliares import utils

    legada = tmp_path / "Local" / "tidal-dl"
    legada.mkdir(parents=True)
    (legada / "config.ini").write_text("[tidal]\nquality = 2\n", encoding="utf-8")
    monkeypatch.delenv("CONFIG_DIR", raising=False)
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    monkeypatch.setattr(utils, "_user_config_dir", lambda: str(tmp_path / "Roaming"))
    monkeypatch.setattr(utils, "_pastas_config_legadas", lambda: [str(legada)])
    paths = utils.get_config_paths()
    assert paths["config_file"] == str(legada / "config.ini")
    # Com config na pasta nativa, a nativa manda.
    nativa = tmp_path / "Roaming" / "tidal-dl"
    nativa.mkdir(parents=True)
    (nativa / "config.ini").write_text("[tidal]\nquality = 3\n", encoding="utf-8")
    assert utils.get_config_paths()["config_file"] == str(nativa / "config.ini")


def test_truncar_limite_pequeno_preserva_extensao():
    for limite in (12, 13, 14, 15):
        cortado = ponte.truncar_componente_bytes("Nome Muito Longo Da Faixa.flac", limite)
        assert cortado.endswith(".flac"), (limite, cortado)
        assert len(cortado.encode("utf-8")) <= limite


def test_copia_interrompida_nao_deixa_parcial(tmp_path, monkeypatch):
    import shutil as _shutil

    from tidal_dl.downloads.downloader import _publish_no_replace

    staged = tmp_path / ".tidal-stage-x.flac"
    staged.write_bytes(b"audio completo")
    destino = tmp_path / "01. Faixa.flac"
    monkeypatch.setattr(os, "link", lambda a, b: (_ for _ in ()).throw(OSError(1, "sem hard link")))

    def copia_que_falha(origem, saida, length=0):
        saida.write(b"parcial")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(_shutil, "copyfileobj", copia_que_falha)
    with pytest.raises(OSError, match="No space"):
        _publish_no_replace(str(staged), str(destino))
    assert not destino.exists()


def test_pasta_playlist_reutiliza_sufixo(tmp_path):
    (tmp_path / "Playlist").mkdir()
    (tmp_path / "Playlist (2)").mkdir()
    # Colisão caixa: a pasta com sufixo já criada é reutilizada.
    assert ponte.caminho_final(str(tmp_path), "playlist", reutilizar_sufixo=True) == str(
        tmp_path / "Playlist (2)"
    )


def test_backup_preferencia_alinhada_apos_segredo():
    texto = "[tidal]\n    ntfy = topico-secreto\n    quality = 2\n    directory = ~/Music\n"
    saida = ponte.texto_sem_segredos(texto)
    assert "topico-secreto" not in saida
    assert "quality = 2" in saida and "directory = ~/Music" in saida


def test_ajustar_caminho_multibyte_nao_trava():
    # Espelho do qobuz (PR #93): base longa + componente multibyte com
    # ponto. Delegando ao ultra-core 0.9.3 isto entrava em laço
    # infinito (o corte preserva a "extensão" longa e não encolhe);
    # a ponte usa sempre a reserva local, com redução estrita.
    base = "C:\\" + "x" * 246
    caminho = ponte.ajustar_caminho_total(base, "夜に駆ける.完全生産限定盤", sistema="win32")
    assert len(caminho) <= 260


def test_ajustar_caminho_preserva_extensao_flac_no_limite():
    # devin-ai no PR #134: com 8 caracteres livres p/ o arquivo, o
    # corte derrubava o .flac (reticências opcionais, extensão não);
    # o temporário herdava o sufixo errado e as tags rejeitavam.
    base = "C:\\" + "x" * 248
    caminho = ponte.ajustar_caminho_total(
        base, "01. 夜に駆ける.flac", sistema="win32", ultimo_e_arquivo=True
    )
    assert len(caminho) <= 260
    assert caminho.endswith(".flac")


def test_ajustar_caminho_pasta_mp3_e_titulos_distintivos():
    # devin-ai no PR #134: pasta de playlist terminada em .mp3 pode
    # abreviar (extensão obrigatória é só de arquivo) e títulos que só
    # diferem no sufixo multibyte não colidem na mesma pasta.
    base = "C:\\" + "x" * 243
    caminho = ponte.ajustar_caminho_total(base, "Playlist/夜に駆ける.mp3", sistema="win32")
    assert len(caminho) <= 260
    raiz = "C:\\" + "x" * 232
    um = ponte.ajustar_caminho_total(
        raiz, "Playlist/Test night.完全生産限定盤", sistema="win32"
    )
    outro = ponte.ajustar_caminho_total(
        raiz, "Playlist/Test night.完全生産通常盤", sistema="win32"
    )
    assert len(um) <= 260 and len(outro) <= 260
    assert um != outro


def test_pasta_abreviada_deixa_espaco_para_faixa():
    # devin-ai no PR #134: título misto ASCII/multibyte; o corte de
    # pasta por caracteres consumia os 260 e nenhuma faixa cabia
    # depois (nem com o prefixo da pasta de trabalho).
    raiz = "C:\\" + "x" * 165
    titulo = "夜" * 33 + "a" * 92 + "駆" * 21
    pasta = ponte.ajustar_caminho_total(raiz, titulo, sistema="win32")
    assert len(pasta) <= 260 - 25
    pai, folha = pasta.rsplit("\\", 1)
    trabalho = pai + "\\[IN PROGRESS] " + folha
    faixa = ponte.ajustar_caminho_total(
        trabalho, "01. a.flac", sistema="win32", ultimo_e_arquivo=True
    )
    assert len(faixa) <= 260 and faixa.endswith(".flac")


def test_backup_nome_do_contrato_e_sufixo_sem_sobrescrever(tmp_path):
    # Contrato igual ao do qobuz, mesmo com o núcleo 0.9.3 presente:
    # config.ini.backup.ini ao lado (o backup do núcleo usa
    # config-backup-<carimbo>.ini); ocupado ganha sufixo, sem tocar
    # no anterior.
    cfg = tmp_path / "config.ini"
    cfg.write_text("[tidal]\nquality = 2\naccess_token = segredo\n", encoding="utf-8")
    primeiro = ponte.backup_sem_segredos(str(cfg))
    assert primeiro.endswith("config.ini.backup.ini")
    segundo = ponte.backup_sem_segredos(str(cfg))
    assert segundo.endswith("config.ini.backup (2).ini")
    assert "segredo" not in open(primeiro, encoding="utf-8").read()
    assert "segredo" not in open(segundo, encoding="utf-8").read()


def test_backup_redige_proxy_webhook_ntfy_e_continuacao(tmp_path):
    cfg = tmp_path / "config.ini"
    cfg.write_text(
        "[tidal]\n"
        "proxy = http://usuario:senha-proxy@exemplo.com:8080\n"
        "webhook_url = https://exemplo.com/segredo-webhook\n"
        "ntfy = topico-secreto\n"
        "quality = 2\n",
        encoding="utf-8",
    )
    destino = ponte.backup_sem_segredos(str(cfg))
    texto = open(destino, encoding="utf-8").read()
    assert "senha-proxy" not in texto
    # Proxy sai vazio (não <redacted>): backup restaurado não pode
    # bloquear os downloads com um proxy inválido (devin-ai #134).
    assert "proxy =" in texto and "<redacted>" not in texto.split("proxy =")[1].splitlines()[0]
    assert "segredo-webhook" not in texto
    assert "topico-secreto" not in texto
    assert "quality = 2" in texto


def test_backup_continuacao_chave_recuada_continua_legivel(tmp_path):
    # Espelho do devin-ai no qobuz PR #93: chave sensível recuada 4
    # espaços + continuação multilinha com recuo maior; o backup
    # precisa continuar um INI legível e a preferência seguinte, no
    # mesmo recuo da chave, não é engolida.
    import configparser

    cfg = tmp_path / "config.ini"
    cfg.write_text(
        "[tidal]\n    access_token = parte1\n        parte2-secreta\n    quality = 2\n",
        encoding="utf-8",
    )
    destino = ponte.backup_sem_segredos(str(cfg))
    texto = open(destino, encoding="utf-8").read()
    assert "parte1" not in texto and "parte2-secreta" not in texto
    leitor = configparser.ConfigParser()
    leitor.read(destino, encoding="utf-8")
    assert leitor.get("tidal", "quality") == "2"


def test_backup_redige_segredo_com_dois_pontos(tmp_path):
    # Espelho do devin-ai no qobuz PR #93: INI aceita ":" como
    # separador; preferência com ":" fica intacta.
    cfg = tmp_path / "config.ini"
    cfg.write_text(
        "[tidal]\naccess_token: segredo\nproxy: http://u:senha@exemplo.com\nquality: 2\n",
        encoding="utf-8",
    )
    destino = ponte.backup_sem_segredos(str(cfg))
    texto = open(destino, encoding="utf-8").read()
    assert "segredo" not in texto and "senha" not in texto
    assert "<redacted>" in texto
    assert "proxy:" in texto and "proxy: <redacted>" not in texto
    assert "quality: 2" in texto


def test_existente_encurtado_de_outra_faixa_nao_pula(tmp_path):
    from tidal_dl.downloads.downloader import Downloader

    base = "01. " + "Nome Muito Longo " * 20
    gravado = ponte.caminho_final(str(tmp_path), base + ".flac")
    with open(gravado, "wb") as arquivo:
        arquivo.write(b"audio de outra faixa sem tag")
    downloader = object.__new__(Downloader)
    # Sem prova de identidade (tag), não pula: baixa e publica com sufixo.
    assert downloader._existing(str(tmp_path), base, track_id=999) is None
    destino = ponte.caminho_final(str(tmp_path), base + ".flac")
    assert destino != gravado and destino.endswith("(2).flac")


def test_sufixo_colisao_dentro_do_limite_de_bytes(tmp_path):
    nome = "á" * 120 + ".flac"  # 245 bytes: sufixo estouraria sem encurtar
    (tmp_path / nome).write_bytes(b"x")
    destino = ponte.caminho_final(str(tmp_path), "Á" * 120 + ".flac")
    assert destino.endswith("(2).flac")
    assert len(os.path.basename(destino).encode("utf-8")) <= 255


def test_retomada_acha_faixa_com_sufixo(tmp_path):
    from tidal_dl.downloads.downloader import Downloader

    base = "01. " + "Nome Muito Longo " * 20
    ajustado = ponte.ajustar_caminho_total(str(tmp_path), base + ".flac", ultimo_e_arquivo=True)
    com_sufixo = ponte.resolver_colisao(ajustado, [ajustado])
    with open(com_sufixo, "wb") as arquivo:
        arquivo.write(b"audio mp4 sem tag")
    downloader = object.__new__(Downloader)
    # MP4 sem TIDALTRACKID: o nome encurtado com sufixo é a retomada.
    assert downloader._existing(str(tmp_path), base, track_id=999) is None  # flac exige prova
    base_mp4 = base
    ajustado_mp4 = ponte.ajustar_caminho_total(
        str(tmp_path), base_mp4 + ".mp4", ultimo_e_arquivo=True
    )
    com_sufixo_mp4 = ponte.resolver_colisao(ajustado_mp4, [ajustado_mp4])
    with open(com_sufixo_mp4, "wb") as arquivo:
        arquivo.write(b"audio mp4 sem tag")
    # MP4 bruto: identidade pelo índice da pasta (ID->arquivo).
    import json as _json

    (tmp_path / ".tidal-faixas.json").write_text(
        _json.dumps({"999": os.path.basename(com_sufixo_mp4)})
    )
    achado = downloader._existing(str(tmp_path), base_mp4, track_id=999)
    assert achado == com_sufixo_mp4


def test_perfil_so_na_pasta_legada(tmp_path, monkeypatch):
    from tidal_dl.auxiliares import utils
    from tidal_dl.configuracao import perfil

    legada = tmp_path / "Local" / "tidal-dl"
    perfil_dir = legada / "perfis" / "casa"
    perfil_dir.mkdir(parents=True)
    (perfil_dir / "config.ini").write_text("[tidal]\nquality = 2\n", encoding="utf-8")
    monkeypatch.delenv("CONFIG_DIR", raising=False)
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    monkeypatch.setenv(perfil.ENV, "casa")
    monkeypatch.setattr(utils, "_user_config_dir", lambda: str(tmp_path / "Roaming"))
    monkeypatch.setattr(utils, "_pastas_config_legadas", lambda: [str(legada)])
    assert utils.get_config_paths()["config_file"] == str(perfil_dir / "config.ini")


def test_orcamento_total_preserva_sufixo_colisao():
    pasta = "C:\\" + "pasta longa\\" * 20
    caminho = pasta + "Nome Muito Longo Da Faixa (2).mp4"
    assert len(caminho) > 260
    ajustado = ponte._dentro_do_orcamento(caminho, "windows")
    assert len(ajustado) <= 260
    assert ajustado.endswith(" (2).mp4")
