"""Regressões da auditoria de ffmpeg (descoberta/sonda/execução).

Um teste por defeito: cancelamento que não matava o filho nos três
remux/verify, falta de ``-nostdin``, stderr do remux descartado,
verify sem ``-xerror``, feature ausente virando "áudio corrompido",
``shutil.which`` furando a regra segura Windows/cwd, ausência de
``ffmpeg_location`` explícito (pasta/arquivo, expansão), de sonda
versão/features com cache e do aviso ``ffmpeg.wasm`` × nativo no
a-Shell. Tudo offline; ffmpeg real só quando presente (skip).
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import time
from types import ModuleType, SimpleNamespace

import pytest

from tidal_dl.auxiliares import ffmpeg as ff
from tidal_dl.auxiliares.ffmpeg import (
    InfoFFmpeg,
    ResultadoExecucao,
    SondaFFmpeg,
    comando_executavel,
    descobrir_binario_seguro,
    descobrir_ffmpeg,
    executar_async,
    executar_sync,
    sondar_ffmpeg,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _caches_limpos():
    ff.limpar_caches()
    yield
    ff.limpar_caches()


def run(coro):
    return asyncio.run(coro)


def _binario(pasta, nome="ffmpeg", *, executavel=True):
    pasta.mkdir(parents=True, exist_ok=True)
    caminho = pasta / nome
    caminho.write_text("binário falso", encoding="utf-8")
    if executavel:
        caminho.chmod(0o755)
    return caminho


def _env(tmp_path, **kw):
    base = {"PATH": "", "HOME": str(tmp_path / "casa")}
    base.update(kw)
    return base


# ---------------------------------------------------------------------------
# Descoberta: explícito pasta/arquivo com expansão
# ---------------------------------------------------------------------------


def test_explicito_pasta_e_arquivo(tmp_path):
    pasta = tmp_path / "ferramentas"
    exe = _binario(pasta)
    _binario(pasta, "ffprobe")
    info = descobrir_ffmpeg(str(pasta), env=_env(tmp_path), windows=False)
    assert info.caminho == str(exe) and info.origem == "explicito"
    assert info.ffprobe == str(pasta / "ffprobe")
    ff.limpar_caches()
    info = descobrir_ffmpeg(str(exe), env=_env(tmp_path), windows=False)
    assert info.caminho == str(exe) and info.ffprobe == str(pasta / "ffprobe")


def test_explicito_expande_til_e_variaveis(tmp_path):
    casa = tmp_path / "casa"
    exe = _binario(casa / "bin")
    env = _env(tmp_path, FERRAMENTAS=str(casa))
    for bruto in ("~/bin", "$FERRAMENTAS/bin", "${FERRAMENTAS}/bin", "%FERRAMENTAS%/bin"):
        ff.limpar_caches()
        info = descobrir_ffmpeg(bruto, env=env, windows=False, casa=str(casa))
        assert os.path.normpath(info.caminho) == os.path.normpath(str(exe)), bruto


def test_explicito_invalido_nao_cai_para_path(tmp_path):
    pasta_path = tmp_path / "path"
    _binario(pasta_path)
    env = _env(tmp_path, PATH=str(pasta_path))
    info = descobrir_ffmpeg(str(tmp_path / "nada"), env=env, windows=False)
    assert info.caminho is None
    assert "não existe" in info.motivo and "limpe a chave" in info.motivo
    vazia = tmp_path / "vazia"
    vazia.mkdir()
    ff.limpar_caches()
    info = descobrir_ffmpeg(str(vazia), env=env, windows=False)
    assert info.caminho is None and "não há ffmpeg executável" in info.motivo


def test_explicito_wasm_e_ps1_recusados_com_motivo(tmp_path):
    wasm = _binario(tmp_path / "bin", "ffmpeg.wasm")
    info = descobrir_ffmpeg(str(wasm), env=_env(tmp_path), windows=False)
    assert info.caminho is None and "não executa" in info.motivo
    ps1 = _binario(tmp_path / "bin", "ffmpeg.ps1")
    ff.limpar_caches()
    info = descobrir_ffmpeg(str(ps1), env=_env(tmp_path), windows=True)
    assert info.caminho is None and "não executa" in info.motivo


def test_explicito_ffprobe_acha_irmao(tmp_path):
    pasta = tmp_path / "bin"
    exe = _binario(pasta)
    probe = _binario(pasta, "ffprobe")
    info = descobrir_ffmpeg(str(probe), env=_env(tmp_path), windows=False)
    assert info.caminho == str(exe) and info.ffprobe == str(probe)


@pytest.mark.skipif(sys.platform.startswith("win"), reason="permissão de execução é POSIX")
def test_explicito_sem_permissao_de_execucao(tmp_path):
    exe = _binario(tmp_path / "bin", executavel=False)
    exe.chmod(0o644)
    info = descobrir_ffmpeg(str(exe), env=_env(tmp_path), windows=False)
    assert info.caminho is None and "permissão de execução" in info.motivo


def test_env_localizacao_e_precedencia_do_explicito(tmp_path):
    pasta_env = tmp_path / "env"
    exe_env = _binario(pasta_env)
    pasta_cfg = tmp_path / "cfg"
    exe_cfg = _binario(pasta_cfg)
    env = _env(tmp_path, TIDAL_DL_FFMPEG_LOCATION=str(pasta_env))
    info = descobrir_ffmpeg("", env=env, windows=False)
    assert info.caminho == str(exe_env) and info.origem == "ambiente"
    ff.limpar_caches()
    info = descobrir_ffmpeg(str(pasta_cfg), env=env, windows=False)
    assert info.caminho == str(exe_cfg) and info.origem == "explicito"


# ---------------------------------------------------------------------------
# Descoberta: PATH seguro (cwd), PATHEXT/batch, APPDIR, ffprobe
# ---------------------------------------------------------------------------


def test_path_sem_cwd_implicito_posix_e_windows(tmp_path, monkeypatch):
    # Binário plantado na pasta atual + PATH vazio/relativo: nunca acha.
    _binario(tmp_path, "ffmpeg")
    _binario(tmp_path, "ffmpeg.exe")
    monkeypatch.chdir(tmp_path)
    for windows, path in ((False, ":.:bin"), (True, ";.;bin")):
        ff.limpar_caches()
        info = descobrir_ffmpeg("", env=_env(tmp_path, PATH=path), windows=windows)
        assert info.caminho is None, (windows, info)
        assert descobrir_binario_seguro("ffmpeg", env=_env(tmp_path, PATH=path), windows=windows) is None


def test_resolver_executavel_sem_cwd(tmp_path, monkeypatch):
    from tidal_dl.compatibilidade import plataforma as ponte

    _binario(tmp_path, "ffmpeg.exe")
    monkeypatch.chdir(tmp_path)
    env = {"PATH": ";.;bin"}
    assert ponte.resolver_executavel("ffmpeg", env=env, windows=True) is None


def test_path_absoluto_e_appdir_depois(tmp_path):
    pasta_path = tmp_path / "path"
    exe_path = _binario(pasta_path)
    appdir = tmp_path / "app"
    exe_app = _binario(appdir / "bin")
    env = _env(tmp_path, PATH=str(pasta_path), APPDIR=str(appdir))
    info = descobrir_ffmpeg("", env=env, windows=False)
    assert info.caminho == str(exe_path) and info.origem == "PATH"
    ff.limpar_caches()
    info = descobrir_ffmpeg("", env=_env(tmp_path, APPDIR=str(appdir)), windows=False)
    assert info.caminho == str(exe_app) and info.origem == "APPDIR"


def test_windows_pathext_batch_e_exe_preferido(tmp_path):
    pasta = tmp_path / "bin"
    pasta.mkdir()
    (pasta / "ffmpeg.bat").write_text("@echo off", encoding="utf-8")
    (pasta / "ffmpeg.ps1").write_text("script", encoding="utf-8")
    env = _env(tmp_path, PATH=str(pasta), PATHEXT=".PS1;.BAT;.EXE")
    info = descobrir_ffmpeg("", env=env, windows=True)
    assert info.caminho == str(pasta / "ffmpeg.bat")
    # .exe na mesma pasta vence o batch, mesmo com PATHEXT listando-o antes.
    (pasta / "ffmpeg.exe").write_text("binário", encoding="utf-8")
    ff.limpar_caches()
    info = descobrir_ffmpeg("", env=env, windows=True)
    assert info.caminho == str(pasta / "ffmpeg.exe")
    # Só .ps1: nunca entra, mesmo vindo do PATHEXT.
    (pasta / "ffmpeg.bat").unlink()
    (pasta / "ffmpeg.exe").unlink()
    ff.limpar_caches()
    info = descobrir_ffmpeg("", env=env, windows=True)
    assert info.caminho is None


def test_windows_arquivo_maiusculo(tmp_path):
    pasta = tmp_path / "bin"
    pasta.mkdir()
    (pasta / "FFMPEG.EXE").write_text("binário", encoding="utf-8")
    info = descobrir_ffmpeg("", env=_env(tmp_path, PATH=str(pasta)), windows=True)
    assert info.caminho is not None and os.path.isfile(info.caminho)


def test_ffprobe_ao_lado_path_e_appdir(tmp_path):
    pasta = tmp_path / "bin"
    _binario(pasta)
    appdir = tmp_path / "app"
    probe_app = _binario(appdir / "bin", "ffprobe")
    env = _env(tmp_path, PATH=str(pasta), APPDIR=str(appdir))
    info = descobrir_ffmpeg("", env=env, windows=False)
    assert info.ffprobe == str(probe_app)


def test_encontrar_binario_seguro_e_com_location(tmp_path, monkeypatch):
    from tidal_dl.auxiliares.utils import encontrar_binario

    pasta = tmp_path / "bin"
    exe = _binario(pasta)
    fpcalc = _binario(pasta, "fpcalc")
    if sys.platform.startswith("win"):
        exe = _binario(pasta, "ffmpeg.exe")
        fpcalc = _binario(pasta, "fpcalc.exe")
    monkeypatch.setenv("PATH", str(pasta))
    monkeypatch.delenv("APPDIR", raising=False)
    assert encontrar_binario("ffmpeg") == str(exe)
    assert encontrar_binario("fpcalc") == str(fpcalc)
    assert encontrar_binario("ffmpeg", ffmpeg_location=str(tmp_path / "nada")) is None


# ---------------------------------------------------------------------------
# a-Shell: ffmpeg.wasm × nativo
# ---------------------------------------------------------------------------


def test_so_wasm_indisponivel_com_motivo(tmp_path):
    casa = tmp_path / "casa"
    wasm = _binario(casa / "Documents" / "bin", "ffmpeg.wasm")
    info = descobrir_ffmpeg("", env=_env(tmp_path), windows=False, casa=str(casa))
    assert info.caminho is None
    assert info.wasm == str(wasm)
    assert "ffmpeg.wasm" in info.motivo and "não executa .wasm" in info.motivo
    assert info.aviso_wasm


def test_wasm_com_nativo_avisa_prioridade(tmp_path):
    casa = tmp_path / "casa"
    _binario(casa / "Documents" / "bin", "ffmpeg.wasm")
    appdir = tmp_path / "app"
    nativo = _binario(appdir / "bin")
    env = _env(tmp_path, APPDIR=str(appdir))
    info = descobrir_ffmpeg("", env=env, windows=False, casa=str(casa))
    assert info.caminho == str(nativo)
    assert "prioridade no terminal" in info.aviso_wasm
    assert "usando o ffmpeg nativo" in info.aviso_wasm


def test_doctor_wasm_e_explicito_invalido(tmp_path, monkeypatch):
    from tidal_dl.auxiliares import doctor

    casa = tmp_path / "casa"
    _binario(casa / "Documents" / "bin", "ffmpeg.wasm")
    monkeypatch.setenv("HOME", str(casa))
    monkeypatch.setenv("PATH", "")
    monkeypatch.delenv("APPDIR", raising=False)
    checks = doctor.check_binaries()
    ffmpeg_check = next(c for c in checks if c.name == "ffmpeg")
    assert ffmpeg_check.level == doctor.WARN
    assert "ffmpeg.wasm" in ffmpeg_check.detail
    checks = doctor.check_binaries(str(tmp_path / "nada"))
    ffmpeg_check = next(c for c in checks if c.name == "ffmpeg")
    assert ffmpeg_check.level == doctor.WARN and "não existe" in ffmpeg_check.detail


def test_doctor_versao_features_e_ffprobe(monkeypatch):
    from tidal_dl.auxiliares import doctor

    info = InfoFFmpeg(caminho="/bin/ffmpeg", ffprobe="/bin/ffprobe", origem="PATH")
    sonda = SondaFFmpeg(
        caminho="/bin/ffmpeg",
        versao="7.0",
        ffprobe_versao="7.0",
        completa=True,
        muxers=frozenset({"flac", "mp4", "null"}),  # sem f32le
        demuxers=frozenset({"mov", "mpegts"}),
        filtros=frozenset({"ebur128"}),
        decodificadores=frozenset({"flac", "aac", "mp3"}),
        codificadores=frozenset({"pcm_f32le"}),
    )
    monkeypatch.setattr(ff, "descobrir_ffmpeg", lambda loc="": info)
    monkeypatch.setattr(ff, "sondar_ffmpeg", lambda info_: sonda)
    checks = doctor.check_binaries()
    ffmpeg_check = next(c for c in checks if c.name == "ffmpeg")
    assert ffmpeg_check.level == doctor.WARN
    assert "versão 7.0" in ffmpeg_check.detail and "muxer f32le" in ffmpeg_check.detail
    assert next(c for c in checks if c.name == "ffprobe").level == doctor.PASS


# ---------------------------------------------------------------------------
# Sonda versão/features com cache
# ---------------------------------------------------------------------------


def _runner_sonda(chamadas, *, falhar_lista=False):
    saidas = {
        "-version": b"ffmpeg version 7.0.1 Copyright\nbuilt with gcc\n",
        "-formats": (
            b"Formats:\n D.. = Demuxing supported\n .E. = Muxing supported\n ---\n"
            b" DE flac            raw FLAC\n"
            b"  E mp4             MP4\n"
            b"  E null            raw null\n"
            b" D  mov,mp4,m4a     QuickTime\n"
            b" DE mpegts          MPEG-TS\n"
        ),
        "-filters": b"Filters:\n .. ebur128 A->N EBU R128 scanner.\n",
        "-decoders": b"Decoders:\n A....D flac FLAC\n A....D aac AAC\n",
        "-encoders": b"Encoders:\n A..... pcm_f32le PCM\n",
    }

    def rodar(argv, **kw):
        chamadas.append(argv)
        if argv[0].endswith("ffprobe"):
            return ResultadoExecucao(returncode=0, stdout=b"ffprobe version 7.0.1\n")
        opcao = argv[-1]
        if falhar_lista and opcao != "-version":
            return ResultadoExecucao(returncode=1, stderr="Unknown option")
        return ResultadoExecucao(returncode=0, stdout=saidas[opcao])

    return rodar


def test_sonda_parseia_e_cacheia(tmp_path):
    exe = _binario(tmp_path / "bin")
    probe = _binario(tmp_path / "bin", "ffprobe")
    info = InfoFFmpeg(caminho=str(exe), ffprobe=str(probe))
    chamadas = []
    sonda = sondar_ffmpeg(info, executar=_runner_sonda(chamadas))
    assert sonda.versao == "7.0.1" and sonda.ffprobe_versao == "7.0.1"
    assert sonda.completa
    assert "flac" in sonda.muxers and "mov" in sonda.demuxers and "mp4" in sonda.demuxers
    assert "ebur128" in sonda.filtros and "pcm_f32le" in sonda.codificadores
    total = len(chamadas)
    sonda2 = sondar_ffmpeg(info, executar=_runner_sonda(chamadas))
    assert sonda2 is sonda and len(chamadas) == total  # cache: não rodou de novo


def test_sonda_faltantes_com_motivo(tmp_path):
    exe = _binario(tmp_path / "bin")
    sonda = sondar_ffmpeg(InfoFFmpeg(caminho=str(exe)), executar=_runner_sonda([]))
    motivo = sonda.motivo_faltantes("o remux", muxers=["flac", "nada"], filtros=["ebur128"])
    assert motivo is not None and "muxer nada" in motivo and "7.0.1" in motivo
    assert sonda.motivo_faltantes("o remux", muxers=["flac"]) is None


def test_sonda_que_nao_responde_e_incompleta(tmp_path):
    exe = _binario(tmp_path / "bin")
    info = InfoFFmpeg(caminho=str(exe))

    def quebrado(argv, **kw):
        return ResultadoExecucao(erro_spawn="não foi possível executar")

    sonda = sondar_ffmpeg(info, executar=quebrado)
    assert sonda.motivo and "não respondeu como ffmpeg" in sonda.motivo
    assert sonda.motivo_faltantes("x", muxers=["flac"]) is not None
    ff.limpar_caches()
    sonda = sondar_ffmpeg(info, executar=_runner_sonda([], falhar_lista=True))
    assert not sonda.completa
    # Incompleta não bloqueia: quem protege é o stderr da execução.
    assert sonda.motivo_faltantes("x", muxers=["flac"]) is None


# ---------------------------------------------------------------------------
# Execução: -nostdin, batch, teto de stderr, timeout/cancelamento
# ---------------------------------------------------------------------------


def test_nostdin_so_no_ffmpeg():
    assert comando_executavel(["/bin/ffmpeg", "-i", "x"], windows=False)[1] == "-nostdin"
    assert "-nostdin" not in comando_executavel(["/bin/ffprobe", "-i", "x"], windows=False)
    ja_tem = comando_executavel(["ffmpeg", "-nostdin", "-i", "x"], windows=False)
    assert ja_tem.count("-nostdin") == 1
    # Binário com nome customizado (ffmpeg_location): quem chama sabe
    # que é ffmpeg e força o -nostdin.
    custom = comando_executavel(["/opt/meu-conversor", "-i", "x"], windows=False, nostdin=True)
    assert custom[1] == "-nostdin"


def test_batch_windows_via_cmd_com_citacao():
    comando = comando_executavel(
        [r"C:\Ferramentas & Cia\ffmpeg.bat", "-i", "a b.flac"],
        windows=True,
        env={"COMSPEC": r"C:\Windows\System32\cmd.exe"},
    )
    assert comando[:4] == [r"C:\Windows\System32\cmd.exe", "/d", "/s", "/c"]
    assert '"C:\\Ferramentas & Cia\\ffmpeg.bat"' in comando[4]
    assert '"a b.flac"' in comando[4]
    assert "-nostdin" in comando[4]


def test_stderr_com_teto_inicio_e_fim():
    script = "import sys; sys.stderr.write('INICIO' + 'x' * 200000 + 'FIM'); sys.exit(3)"
    resultado = executar_sync([sys.executable, "-c", script], timeout=30, limite_stderr=4096)
    assert resultado.returncode == 3 and resultado.stderr_truncado
    assert resultado.stderr.startswith("INICIO")
    assert resultado.stderr.rstrip().endswith("FIM")
    assert len(resultado.stderr.encode("utf-8")) < 6000


def test_stdout_com_teto_e_spawn():
    resultado = executar_sync(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'y' * 100000)"],
        timeout=30,
        capturar_stdout=True,
        limite_stdout=1024,
    )
    assert len(resultado.stdout) == 1024 and resultado.stdout_truncado
    resultado = executar_sync(["/nao/existe/ffmpeg"], timeout=5)
    assert resultado.erro_spawn and "não foi possível executar" in resultado.motivo_curto()


def test_feature_classificacao():
    for texto in (
        "Unknown encoder 'libx264'",
        "[AVFilterGraph] No such filter: 'ebur128'",
        "Unknown format 'flac'",
        "Unrecognized option 'xerror'.",
        "Decoder (codec flac) not found for input stream",
    ):
        assert ff.eh_erro_de_feature(texto), texto
    assert not ff.eh_erro_de_feature("Invalid data found when processing input")
    resultado = ResultadoExecucao(returncode=1, stderr="Unknown encoder 'x'\n")
    motivo = ff.motivo_feature_ausente(resultado, "o remux")
    assert motivo is not None and "indisponível" in motivo


def _script_dormir(tmp_path):
    pid_file = tmp_path / "pid.txt"
    script = f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(60)"
    return script, pid_file


def _pid_morreu(pid_file, prazo=5.0):
    limite = time.monotonic() + prazo
    while time.monotonic() < limite:
        try:
            pid = int(pid_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            time.sleep(0.05)
            continue
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        time.sleep(0.05)
    return False


@pytest.mark.skipif(sys.platform.startswith("win"), reason="pid POSIX")
def test_timeout_sync_mata_filho(tmp_path):
    script, pid_file = _script_dormir(tmp_path)
    inicio = time.monotonic()
    resultado = executar_sync([sys.executable, "-c", script], timeout=0.5, prazo_encerrar=1.0)
    assert resultado.timeout and time.monotonic() - inicio < 10
    assert _pid_morreu(pid_file)


@pytest.mark.skipif(sys.platform.startswith("win"), reason="pid POSIX")
def test_cancelamento_async_mata_filho(tmp_path):
    script, pid_file = _script_dormir(tmp_path)

    async def cenario():
        tarefa = asyncio.ensure_future(
            executar_async([sys.executable, "-c", script], timeout=60, prazo_encerrar=1.0)
        )
        await asyncio.sleep(0.7)
        tarefa.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tarefa

    run(cenario())
    assert _pid_morreu(pid_file)


class _ProcFalso:
    """Filho que ignora terminate: só o kill encerra."""

    def __init__(self):
        self.returncode = None
        self.pid = 424242
        self.chamadas = []
        self._morto = asyncio.Event()

    def terminate(self):
        self.chamadas.append("terminate")

    def kill(self):
        self.chamadas.append("kill")
        self.returncode = -9
        self._morto.set()

    async def wait(self):
        await self._morto.wait()
        return self.returncode


def test_terminate_depois_kill_async():
    proc = _ProcFalso()

    async def criar(*argv, **kw):
        proc.stderr = _FluxoVazio()
        return proc

    resultado = run(
        executar_async(
            ["/bin/ffmpeg", "-i", "x"],
            timeout=0.2,
            prazo_encerrar=0.2,
            criar_processo=criar,
        )
    )
    assert resultado.timeout
    assert proc.chamadas == ["terminate", "kill"]


class _FluxoVazio:
    async def read(self, _n):
        return b""


def test_keyboard_interrupt_sync_encerra_filho():
    chamadas = []

    class Proc:
        returncode = None
        pid = 1
        stdout = None
        stderr = None

        def wait(self, timeout=None):
            chamadas.append("wait")
            if len(chamadas) == 1:
                raise KeyboardInterrupt
            self.returncode = -15
            return self.returncode

        def poll(self):
            return self.returncode

        def terminate(self):
            chamadas.append("terminate")
            self.returncode = -15

        def kill(self):
            chamadas.append("kill")

    with pytest.raises(KeyboardInterrupt):
        executar_sync(["/bin/ffmpeg"], timeout=60, popen=lambda *a, **kw: Proc())
    assert "terminate" in chamadas


# ---------------------------------------------------------------------------
# Downloader: remux/verify com motivo, feature nunca corrompe
# ---------------------------------------------------------------------------


def _downloader(monkeypatch, *, info, sonda, resultado=None):
    from tidal_dl.downloads import downloader as dl_mod

    dl = object.__new__(dl_mod.Downloader)
    dl.settings = SimpleNamespace(ffmpeg_location="", remux="auto")
    dl._warned_verify = False
    dl._warned_ffmpeg_wasm = False
    monkeypatch.setattr(dl_mod, "descobrir_ffmpeg", lambda loc="": info)
    monkeypatch.setattr(dl_mod, "sondar_ffmpeg", lambda info_: sonda)
    chamadas = []

    async def executar(argv, **kw):
        chamadas.append(argv)
        return resultado or ResultadoExecucao(returncode=0)

    monkeypatch.setattr(dl_mod, "executar_async", executar)
    return dl, chamadas


def _sonda_completa(**kw):
    base = dict(
        caminho="/bin/ffmpeg",
        versao="7.0",
        completa=True,
        muxers=frozenset({"flac", "mp4", "null", "f32le"}),
        demuxers=frozenset({"mov", "mpegts"}),
        filtros=frozenset({"ebur128"}),
        decodificadores=frozenset({"flac", "aac", "mp3"}),
        codificadores=frozenset({"pcm_f32le"}),
    )
    base.update(kw)
    return SondaFFmpeg(**base)


def test_remux_feature_ausente_nao_executa(tmp_path, monkeypatch):
    info = InfoFFmpeg(caminho="/bin/ffmpeg", origem="PATH")
    sonda = _sonda_completa(muxers=frozenset({"mp4", "null"}))  # sem flac
    dl, chamadas = _downloader(monkeypatch, info=info, sonda=sonda)
    ok, motivo = run(dl._ffmpeg_remux("a.mp4", str(tmp_path / "a.flac")))
    assert not ok and "muxer flac" in motivo and chamadas == []


def test_remux_stderr_vira_motivo(tmp_path, monkeypatch):
    info = InfoFFmpeg(caminho="/bin/ffmpeg", origem="PATH")
    resultado = ResultadoExecucao(returncode=1, stderr="Unknown encoder 'flac'\n")
    dl, _ = _downloader(monkeypatch, info=info, sonda=_sonda_completa(), resultado=resultado)
    ok, motivo = run(dl._ffmpeg_remux("a.mp4", str(tmp_path / "a.flac")))
    assert not ok and "indisponível" in motivo and "Unknown encoder" in motivo
    # Genérico (vídeo) idem.
    dl, _ = _downloader(monkeypatch, info=info, sonda=_sonda_completa(), resultado=resultado)
    ok, motivo = run(dl._ffmpeg_remux_generic("a.ts", str(tmp_path / "a.mp4")))
    assert not ok and "indisponível" in motivo


def test_remux_sem_ffmpeg_motivo_wasm(tmp_path, monkeypatch):
    info = InfoFFmpeg(motivo="só há o ffmpeg.wasm: o Python não executa .wasm")
    dl, chamadas = _downloader(monkeypatch, info=info, sonda=_sonda_completa())
    ok, motivo = run(dl._ffmpeg_remux("a.mp4", str(tmp_path / "a.flac")))
    assert not ok and "ffmpeg.wasm" in motivo and chamadas == []


def test_layout_flac_rejeitado_cai_para_ffmpeg_copy_no_auto(tmp_path, monkeypatch):
    # dfLa fora de ordem (SEEKTABLE antes do STREAMINFO): o remux Python
    # rejeita com erro nomeado e o modo auto cai p/ ffmpeg -c:a copy --
    # nunca entrega FLAC inválido em silêncio. No modo python, o erro
    # nomeado sobe sem chamar o ffmpeg.
    from tidal_dl.exceptions import DownloadError

    from tidal_dl.downloads import downloader as dl_mod

    info = InfoFFmpeg(caminho="/bin/ffmpeg", origem="PATH")
    dl, chamadas = _downloader(monkeypatch, info=info, sonda=_sonda_completa())

    def remux_rejeita(src, dst):
        raise DownloadError(
            "layout FLAC rejeitado: SEEKTABLE antes do STREAMINFO no box dfLa "
            "(STREAMINFO é o primeiro bloco, obrigatório)"
        )

    monkeypatch.setattr(dl_mod.fmp4, "remux_fmp4_flac", remux_rejeita)

    async def executar(argv, **kw):
        chamadas.append(argv)
        with open(argv[-1], "wb") as f:
            f.write(b"fLaC-fallback")
        return ResultadoExecucao(returncode=0)

    monkeypatch.setattr(dl_mod, "executar_async", executar)
    dst = str(tmp_path / "a.flac")
    assert run(dl._remux_flac("a.mp4", dst)) == {}
    assert chamadas and "-c:a" in chamadas[0] and "copy" in chamadas[0]

    dl.settings = SimpleNamespace(ffmpeg_location="", remux="python")
    chamadas.clear()
    with pytest.raises(DownloadError, match="SEEKTABLE antes do STREAMINFO"):
        run(dl._remux_flac("a.mp4", dst))
    assert chamadas == []


def test_verify_xerror_e_feature_nao_corrompe(monkeypatch):
    info = InfoFFmpeg(caminho="/bin/ffmpeg", origem="PATH")
    resultado = ResultadoExecucao(returncode=1, stderr="Unknown decoder 'flac'\n")
    dl, chamadas = _downloader(monkeypatch, info=info, sonda=_sonda_completa(), resultado=resultado)
    assert run(dl._verificar_audio("faixa.flac", "Faixa")) is True
    assert "-xerror" in chamadas[0]
    assert "-nostdin" in comando_executavel(chamadas[0], windows=False)


def test_verify_corrompido_continua_falso(monkeypatch):
    info = InfoFFmpeg(caminho="/bin/ffmpeg", origem="PATH")
    resultado = ResultadoExecucao(returncode=1, stderr="frame crc mismatch\nError while decoding stream\n")
    dl, _ = _downloader(monkeypatch, info=info, sonda=_sonda_completa(), resultado=resultado)
    assert run(dl._verificar_audio("faixa.flac", "Faixa")) is False


def test_verify_decoder_ausente_na_sonda_mantem(monkeypatch):
    info = InfoFFmpeg(caminho="/bin/ffmpeg", origem="PATH")
    sonda = _sonda_completa(decodificadores=frozenset({"aac"}))  # sem flac
    dl, chamadas = _downloader(monkeypatch, info=info, sonda=sonda)
    assert run(dl._verificar_audio("faixa.flac", "Faixa")) is True
    assert chamadas == []


def test_aviso_wasm_uma_vez_no_downloader(tmp_path, monkeypatch):
    from tidal_dl.downloads import downloader as dl_mod

    avisos = []
    monkeypatch.setattr(dl_mod.ui, "warn", avisos.append)
    info = InfoFFmpeg(
        caminho="/bin/ffmpeg",
        origem="APPDIR",
        wasm="/casa/Documents/bin/ffmpeg.wasm",
        aviso_wasm="ffmpeg.wasm tem prioridade no terminal; usando o nativo",
    )
    dl, _ = _downloader(monkeypatch, info=info, sonda=_sonda_completa())
    run(dl._ffmpeg_remux("a.mp4", str(tmp_path / "a.flac")))
    run(dl._ffmpeg_remux("a.mp4", str(tmp_path / "a.flac")))
    assert len(avisos) == 1


# ---------------------------------------------------------------------------
# Inspect: feature ausente é ok=None, nunca corrompido
# ---------------------------------------------------------------------------


def _inspect_fake(monkeypatch, *, sonda, resultado):
    monkeypatch.setattr(
        ff,
        "descobrir_ffmpeg",
        lambda loc="": InfoFFmpeg(caminho="/bin/ffmpeg", origem="PATH"),
    )
    monkeypatch.setattr(ff, "sondar_ffmpeg", lambda info: sonda)
    monkeypatch.setattr(ff, "executar_sync", lambda argv, **kw: resultado)


def test_inspect_sem_ebur128_ok_none(monkeypatch):
    from tidal_dl.auxiliares import inspect_data

    _inspect_fake(
        monkeypatch,
        sonda=_sonda_completa(filtros=frozenset()),
        resultado=ResultadoExecucao(returncode=0),
    )
    integridade, volume, _ = inspect_data._passada_combinada("faixa.flac", 10)
    assert integridade["ok"] is None and "filtro ebur128" in integridade["mensagem"]
    assert volume is None


def test_inspect_stderr_feature_ok_none_e_corrompido_ok_false(monkeypatch):
    from tidal_dl.auxiliares import inspect_data

    _inspect_fake(
        monkeypatch,
        sonda=_sonda_completa(),
        resultado=ResultadoExecucao(returncode=1, stderr="[error] No such filter: 'ebur128'\n"),
    )
    integridade, _, _ = inspect_data._passada_combinada("faixa.flac", 10)
    assert integridade["ok"] is None and "indisponível" in integridade["mensagem"]

    _inspect_fake(
        monkeypatch,
        sonda=_sonda_completa(),
        resultado=ResultadoExecucao(returncode=1, stderr="[error] frame crc mismatch\n"),
    )
    integridade, _, _ = inspect_data._passada_combinada("faixa.flac", 10)
    assert integridade["ok"] is False


def test_inspect_timeout_ok_none_sem_cache(monkeypatch):
    from tidal_dl.auxiliares import inspect_data

    _inspect_fake(
        monkeypatch,
        sonda=_sonda_completa(),
        resultado=ResultadoExecucao(timeout=True),
    )
    integridade, _, cacheavel = inspect_data._passada_combinada("faixa.flac", 10)
    assert integridade["ok"] is None and not cacheavel


def test_espectral_sem_feature_motivo(monkeypatch):
    from tidal_dl.auxiliares import inspect_cmd

    monkeypatch.setitem(sys.modules, "numpy", ModuleType("numpy"))
    monkeypatch.setattr(
        inspect_cmd,
        "descobrir_ffmpeg",
        lambda loc="": InfoFFmpeg(caminho="/bin/ffmpeg", origem="PATH"),
    )
    monkeypatch.setattr(
        inspect_cmd,
        "sondar_ffmpeg",
        lambda info: _sonda_completa(muxers=frozenset({"null"})),
    )
    resultado = inspect_cmd._checar_genuinidade("faixa.flac", 44100, 180.0)
    assert resultado["disponivel"] is False and "muxer f32le" in resultado["motivo"]


# ---------------------------------------------------------------------------
# Config e flags
# ---------------------------------------------------------------------------


def test_config_ffmpeg_location(tmp_path):
    from tidal_dl.configuracao.settings import CHAVES_EXTRAS, TidalDLSettings

    assert "ffmpeg_location" in {c.nome for c in CHAVES_EXTRAS}
    cfg = tmp_path / "config.ini"
    cfg.write_text("[tidal]\nffmpeg_location = ~/ferramentas\n", encoding="utf-8")
    settings = TidalDLSettings.from_config(str(cfg))
    assert settings.ffmpeg_location == "~/ferramentas"
    settings.apply_args(SimpleNamespace(ffmpeg_location="/opt/ffmpeg/bin"))
    assert settings.ffmpeg_location == "/opt/ffmpeg/bin"


def test_adicionar_flag_ffmpeg_location_antes_do_link():
    from tidal_dl.auxiliares.fila import separar_adicionar

    # Antes do link é opção do comando (uso errado no adicionar,
    # código 2): o valor não pode virar link/item da fila.
    links, opcoes, guardadas = separar_adicionar(
        ["--ffmpeg-location", "/opt/bin", "https://tidal.com/album/1"]
    )
    assert links == ["https://tidal.com/album/1"]
    assert opcoes == ["--ffmpeg-location", "/opt/bin"] and guardadas == []
    # Depois do link é flag guardada do item, como as de rede.
    links, opcoes, guardadas = separar_adicionar(
        ["https://tidal.com/album/1", "--ffmpeg-location", "/opt/bin"]
    )
    assert guardadas == ["--ffmpeg-location", "/opt/bin"] and opcoes == []


def test_flags_ffmpeg_location():
    from tidal_dl.cli.commands import build_parser

    parser = build_parser()
    for argv in (
        ["dl", "https://tidal.com/album/1", "--ffmpeg-location", "/opt/bin"],
        ["inspect", "faixa.flac", "--ffmpeg-location", "/opt/bin"],
        ["tags", "--ffmpeg-location", "/opt/bin"],
        ["doctor", "--ffmpeg-location", "/opt/bin"],
    ):
        args = parser.parse_args(argv)
        assert args.ffmpeg_location == "/opt/bin", argv


# ---------------------------------------------------------------------------
# ffmpeg real (quando presente): verify e remux de verdade
# ---------------------------------------------------------------------------

_FFMPEG_REAL = shutil.which("ffmpeg")


@pytest.mark.skipif(not _FFMPEG_REAL, reason="sem ffmpeg real neste ambiente")
def test_real_sonda_verify_e_remux(tmp_path, monkeypatch):
    info = descobrir_ffmpeg("")
    assert info.caminho
    sonda = sondar_ffmpeg(info)
    assert sonda.versao and sonda.completa
    assert (
        sonda.motivo_faltantes(
            "teste",
            muxers=["flac", "mp4", "null", "f32le"],
            demuxers=["mov", "mpegts"],
            filtros=["ebur128"],
            decodificadores=["flac"],
        )
        is None
    )

    from tidal_dl.downloads import downloader as dl_mod

    dl = object.__new__(dl_mod.Downloader)
    dl.settings = SimpleNamespace(ffmpeg_location="", remux="auto")
    dl._warned_verify = False
    dl._warned_ffmpeg_wasm = False

    bom = tmp_path / "bom.flac"
    subprocess.run(
        [
            info.caminho,
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=0.2",
            "-c:a",
            "flac",
            str(bom),
        ],
        check=True,
        timeout=60,
    )
    assert run(dl._verificar_audio(str(bom), "Boa")) is True
    ruim = tmp_path / "ruim.flac"
    ruim.write_bytes(b"fLaC" + b"\x00" * 200)
    assert run(dl._verificar_audio(str(ruim), "Ruim")) is False

    ts = tmp_path / "video.ts"
    subprocess.run(
        [
            info.caminho,
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=0.2:size=64x64:rate=5",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=0.2",
            "-c:v",
            "mpeg2video",
            "-c:a",
            "aac",
            "-shortest",
            str(ts),
        ],
        check=True,
        timeout=60,
    )
    mp4 = tmp_path / "video.mp4"
    ok, motivo = run(dl._ffmpeg_remux_generic(str(ts), str(mp4)))
    assert ok, motivo
    assert mp4.stat().st_size > 0


def test_help_ffmpeg_location_nao_quebra_parser(capsys):
    # %VAR% no help é formato do argparse (3.13+ valida na criação):
    # tem que ir escapado como %%VAR%% e renderizar %VAR%.
    from tidal_dl.cli.commands import build_parser

    with pytest.raises(SystemExit):
        build_parser().parse_args(["dl", "--help"])
    ajuda = capsys.readouterr().out
    assert "--ffmpeg-location" in ajuda and "%VAR%" in ajuda
    sub = build_parser().parse_args(["dl", "https://tidal.com/album/1", "--ffmpeg-location", "/opt"])
    assert sub.ffmpeg_location == "/opt"


def test_explicito_relativo_vira_absoluto(tmp_path, monkeypatch):
    binario = _binario(tmp_path, "ffmpeg")
    monkeypatch.chdir(tmp_path)
    info = descobrir_ffmpeg(binario.name, env={"PATH": "/usr/bin"}, windows=False, usar_cache=False)
    assert info.caminho == str(binario)
    assert os.path.isabs(info.caminho)


def test_primeiro_erro_retido_fora_do_teto():
    from tidal_dl.auxiliares.ffmpeg import _BufferLimitado

    buf = _BufferLimitado(1024)
    buf.alimentar(b"[info] inicio\n" + b"x" * 2000 + b"\n")
    buf.alimentar(b"[error] quadro danificado no meio\n")
    buf.alimentar(b"[info] fim\n" + b"y" * 2000 + b"\n")
    assert buf.truncado
    assert "quadro danificado" in buf.primeiro_erro
    assert "quadro danificado" not in buf.texto()


def test_inspect_erro_no_meio_nao_declara_integro(tmp_path, monkeypatch):
    from tidal_dl.auxiliares import ffmpeg as mod_ffmpeg
    from tidal_dl.auxiliares import inspect_data

    arquivo = tmp_path / "01. Um.flac"
    arquivo.write_bytes(b"fLaC")
    monkeypatch.setattr(mod_ffmpeg, "descobrir_ffmpeg", lambda loc="": InfoFFmpeg(caminho="/usr/bin/ffmpeg"))
    monkeypatch.setattr(
        mod_ffmpeg,
        "sondar_ffmpeg",
        lambda info: SondaFFmpeg(
            caminho=info.caminho, muxers=frozenset({"null"}), filtros=frozenset({"ebur128"})
        ),
    )
    monkeypatch.setattr(
        mod_ffmpeg,
        "executar_sync",
        lambda *a, **kw: ResultadoExecucao(
            returncode=0,
            stderr="[info] Summary:\n",
            stderr_truncado=True,
            primeiro_erro="[error] quadro danificado no meio",
        ),
    )
    integridade, _volume, _cacheavel = inspect_data._passada_combinada(str(arquivo), 10)
    assert integridade["ok"] is False
    assert "quadro danificado" in integridade["mensagem"]


def test_batch_windows_linha_unica_sem_escape_de_aspas():
    from tidal_dl.auxiliares.ffmpeg import linha_cmd_windows

    linha = linha_cmd_windows(
        [r"C:\Program Files\ffmpeg.bat", "-i", r"C:\Musicas\a b.flac"],
        env={"COMSPEC": r"C:\Windows\System32\cmd.exe"},
    )
    assert linha.startswith(r'C:\Windows\System32\cmd.exe /d /s /c "')
    assert r'"C:\Program Files\ffmpeg.bat"' in linha
    assert '\\"' not in linha
    assert "-nostdin" in linha


def test_batch_sync_entrega_string_ao_popen():
    recebidos = []

    class ProcFalso:
        returncode = 0
        stdout = None
        stderr = None
        pid = 123

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0

    def popen_falso(alvo, **kw):
        recebidos.append(alvo)
        return ProcFalso()

    resultado = executar_sync(
        [r"C:\Program Files\ffmpeg.cmd", "-version"],
        timeout=5,
        windows=True,
        env={"COMSPEC": "cmd.exe"},
        popen=popen_falso,
    )
    assert resultado.ok
    assert isinstance(recebidos[0], str)
    assert recebidos[0].startswith('cmd.exe /d /s /c "')


def test_decoder_por_extensao_so_inequivoca():
    from tidal_dl.auxiliares.ffmpeg import DECODER_POR_EXTENSAO

    assert DECODER_POR_EXTENSAO[".flac"] == "flac"
    # Contêiner não deduz codec: FLAC em MP4/Dolby em M4A verificam.
    assert ".mp4" not in DECODER_POR_EXTENSAO
    assert ".m4a" not in DECODER_POR_EXTENSAO
    assert ".ogg" not in DECODER_POR_EXTENSAO


def test_feature_no_decoder_found_for():
    # Frase real do ffmpeg 7.1 sem decoder AAC: indisponível, não
    # áudio corrompido (a extensão .m4a não deduz o codec).
    from tidal_dl.auxiliares.ffmpeg import eh_erro_de_feature, motivo_feature_ausente

    assert eh_erro_de_feature("Decoding requested, but no decoder found for: aac")
    resultado = ResultadoExecucao(returncode=1, stderr="Decoding requested, but no decoder found for: aac")
    assert motivo_feature_ausente(resultado, "a verificação") is not None


@pytest.mark.skipif(sys.platform.startswith("win"), reason="link simbólico + .. é POSIX")
def test_explicito_com_link_e_ponto_ponto(tmp_path):
    # ".." depois de link simbólico quem resolve é o SO: normalizar
    # antes apontaria para outra pasta.
    real = tmp_path / "opt" / "ffmpeg" / "bin"
    exe = _binario(real)
    link = tmp_path / "tools"
    try:
        link.symlink_to(real, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("sem link simbólico neste ambiente")
    caminho = str(link / ".." / "bin" / exe.name)
    info = descobrir_ffmpeg(caminho, env=_env(tmp_path), windows=False, usar_cache=False)
    assert info.caminho == caminho
