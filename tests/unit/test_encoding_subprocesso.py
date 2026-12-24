"""Encoding de subprocesso: filho fala UTF-8, pai lê UTF-8.

No Windows com locale cp1252, `text=True` sem encoding decodifica a
saída do filho como cp1252: acento vira mojibake e emoji (fora do
cp1252) quebra a leitura. Todo filho com saída em texto usa
``encoding="utf-8", errors="replace"`` e o ambiente delegado leva
``PYTHONIOENCODING=utf-8`` p/ o filho Python escrever UTF-8.
"""

from __future__ import annotations

import subprocess
import sys

import pytest

from tidal_dl import fila

pytestmark = pytest.mark.unit

NOME = "Artista — Canção 🎵"


def test_delegar_le_saida_utf8_e_manda_pythonioencoding(monkeypatch):
    monkeypatch.setattr(fila, "comando_do_programa", lambda p: ["qobuz-dl"])
    chamadas = []

    class Resultado:
        returncode = 0
        stdout = '{"ok":true,"nome":"' + NOME + '","itens":[]}\n'

    def executar(argv, **kwargs):
        chamadas.append(kwargs)
        return Resultado()

    saida = fila.delegar(
        "https://play.qobuz.com/album/1",
        "qobuz",
        atalho=True,
        executar=executar,
    )
    kwargs = chamadas[0]
    assert kwargs["encoding"] == "utf-8"
    assert kwargs["errors"] == "replace"
    assert kwargs["env"]["PYTHONIOENCODING"] == "utf-8"
    assert saida["dados"]["nome"] == NOME


def test_filho_python_acento_e_emoji_como_no_windows_cp1252():
    # Filho real escrevendo acento/emoji: com PYTHONIOENCODING=utf-8
    # no ambiente e leitura utf-8/replace, nada quebra nem vira
    # mojibake -- é o contrato que o pai cp1252 precisa.
    ambiente = fila._ambiente_delegado("", "", True, "")
    assert ambiente["PYTHONIOENCODING"] == "utf-8"
    resultado = subprocess.run(
        [sys.executable, "-c", f"print({NOME!r})"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=ambiente,
        check=False,
    )
    assert resultado.returncode == 0
    assert resultado.stdout.strip() == NOME
    # A mesma saída lida como cp1252 (o padrão sem encoding no
    # Windows) não reproduz o nome: é o defeito que a fatia fecha.
    bruto = resultado.stdout.encode("utf-8")
    assert bruto.decode("cp1252", errors="replace").strip() != NOME


def test_notificar_le_saida_utf8(monkeypatch):
    from tidal_dl.compatibilidade import plataforma

    monkeypatch.setattr(plataforma, "_nucleo", None)
    chamadas = []

    class Resultado:
        returncode = 0

    def runner(comando, **kwargs):
        chamadas.append(kwargs)
        return Resultado()

    assert plataforma.notificar("Título 🎵", "mensagem", habilitado=True, runner=runner) in (True, False)
    if chamadas:  # sem comando de notificação neste sistema, nada roda
        assert chamadas[0]["encoding"] == "utf-8"
        assert chamadas[0]["errors"] == "replace"


def test_inspect_ffmpeg_le_stderr_utf8(monkeypatch):
    # O stderr do ffmpeg é lido em bytes e decodificado UTF-8 com
    # replace pelo helper (auxiliares/ffmpeg.py), com teto de tamanho
    # e -nostdin no argv final: acento/emoji no caminho não vira
    # mojibake nem quebra a leitura no Windows cp1252.
    from tidal_dl.auxiliares import ffmpeg as ffmpeg_helper
    from tidal_dl.auxiliares import inspect_data

    monkeypatch.setattr(
        ffmpeg_helper,
        "descobrir_ffmpeg",
        lambda loc="": ffmpeg_helper.InfoFFmpeg(caminho="ffmpeg", origem="PATH"),
    )
    monkeypatch.setattr(
        ffmpeg_helper,
        "sondar_ffmpeg",
        lambda info: ffmpeg_helper.SondaFFmpeg(
            caminho="ffmpeg",
            versao="7.0",
            completa=True,
            muxers=frozenset({"null"}),
            filtros=frozenset({"ebur128"}),
        ),
    )
    chamadas = []

    def executar(comando, **kwargs):
        chamadas.append((comando, kwargs))
        return ffmpeg_helper.ResultadoExecucao(returncode=0, stderr="[info] caminho/Canção 🎵.flac\n")

    monkeypatch.setattr(ffmpeg_helper, "executar_sync", executar)
    integridade, _volume, _cacheavel = inspect_data._passada_combinada("caminho/Canção 🎵.flac", 10)
    assert integridade["ok"] is True
    assert chamadas[0][1]["limite_stderr"] > 0
    assert "-nostdin" in ffmpeg_helper.comando_executavel(chamadas[0][0])
