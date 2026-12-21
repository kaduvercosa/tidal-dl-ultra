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
    assert ponte.resolver_executavel("ffmpeg", env=env, windows=True) == str(exe)
    assert ponte.resolver_executavel("nao-existe", env=env, windows=True) is None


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
    backups = list((cfg_dir / "tidal-dl").glob("config-backup-*.ini"))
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
