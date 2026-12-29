"""Inspetor completo do `inspect` (equivalente ao qobuz): --completo,
análise espectral (com/sem extra `analyze`), --comparar (iguais/diferentes),
navegador interativo e degradação sem TTY. Tudo offline: ffmpeg/numpy são
fakes injetados, a API do Tidal é um objeto falso."""

import asyncio
import json
import math
import os
import struct
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
from tidal_dl.commands import build_parser
from tidal_dl.inspect_cmd import (
    _checar_genuinidade,
    _gerar_grafico_html,
    _listar_diretorio,
    abrir_link_do_arquivo,
    cmd_inspect,
    comparar_com_tidal,
)
from tidal_dl.metadata import vocabulario_tidal
from tidal_dl.models import Album, Artist, Track
from ultra_core.tags import gravar_tags

from tidal_dl import inspect_cmd, inspect_data


def run(coro):
    return asyncio.run(coro)


def flac_minimo(caminho, tags=None):
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36) | (44100 * 180)).to_bytes(8, "big")  # 180s
        + bytes(16)
    )
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    if tags:
        gravar_tags(str(caminho), tags, vocabulario=vocabulario_tidal())
    return str(caminho)


TAGS_COMPLETAS = {
    "TITLE": "Um",
    "TITLESORT": "Um",
    "ARTIST": "Art",
    "ALBUMARTIST": "Art",
    "ALBUM": "Alb",
    "ALBUMSORT": "Alb",
    "TRACKNUMBER": "1",
    "TRACKTOTAL": "1",
    "DISCNUMBER": "1",
    "DISCTOTAL": "1",
    "DATE": "2020-01-01",
    "ISRC": "USUM71703861",
    "TIDALTRACKID": "1",
    "TIDALALBUMID": "10",
    "COMMENT": "Fonte: Tidal\nFaixa Tidal: https://tidal.com/track/1",
    "LYRICS": "[00:01.00]oi",
}


@pytest.fixture()
def arquivo(tmp_path):
    return flac_minimo(tmp_path / "Album" / "01. Um.flac", dict(TAGS_COMPLETAS))


def args_inspect(caminho, **kw):
    base = dict(
        caminho=caminho,
        resumo=False,
        auditar=False,
        json=False,
        limit=None,
        completo=False,
        sem_espectro=True,
        comparar=False,
        abrir=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


# --------------------------------------------------------------------- parser
def test_parser_inspect_flags_do_qobuz():
    ns = build_parser().parse_args(
        [
            "inspect",
            "/musica/faixa.flac",
            "--resumo",
            "--auditar",
            "--json",
            "--completo",
            "--sem-espectro",
            "--comparar",
            "--limit",
            "3",
        ]
    )
    assert ns.resumo and ns.auditar and ns.json and ns.completo
    assert ns.sem_espectro and ns.comparar and ns.limit == 3
    ns = build_parser().parse_args(["inspect", "/musica/faixa.flac", "--abrir", "tidal"])
    assert ns.abrir == "tidal"
    ns = build_parser().parse_args(["inspect"])
    assert ns.caminho is None and not ns.completo and not ns.comparar


# ------------------------------------------------------------------- arquivo
def test_inspect_arquivo_paineis_e_json(arquivo, capsys):
    assert run(cmd_inspect(args_inspect(arquivo), directory="/tmp")) == 0
    out = capsys.readouterr().out
    for trecho in (
        "INSPETOR DE ÁUDIO",
        "IDENTIFICAÇÃO",
        "IDS DO TIDAL",
        "CAPAS EMBUTIDAS",
        "LETRAS",
        "DIAGNÓSTICO",
        "ignorada (--sem-espectro)",
    ):
        assert trecho in out

    assert run(cmd_inspect(args_inspect(arquivo, json=True), directory="/tmp")) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["campos"]["titulo"] == "Um"
    assert dados["campos"]["track_id"] == "1"
    assert dados["tecnico"]["Codec"] == "FLAC"
    assert dados["problemas_texto"] == ["sem capa embutida"]
    assert "autenticidade" not in dados  # --sem-espectro


def test_inspect_arquivo_ilegivel_e_inexistente(tmp_path, capsys):
    ruim = tmp_path / "ruim.flac"
    ruim.write_bytes(b"nao e audio")
    assert run(cmd_inspect(args_inspect(str(ruim)), directory="/tmp")) == 1
    assert run(cmd_inspect(args_inspect(str(tmp_path / "nada")), directory="/tmp")) == 1


# ------------------------------------------------------------------ completo
def test_completo_acrescenta_integridade_e_volume(arquivo, monkeypatch, capsys):
    monkeypatch.setattr(
        inspect_data,
        "verificar_integridade",
        lambda caminho, timeout=180, **kw: {"ok": True, "mensagem": ""},
    )
    monkeypatch.setattr(
        inspect_data,
        "medir_volume",
        lambda caminho, timeout=300, **kw: {
            "integrado_lufs": -14.0,
            "faixa_dinamica_lu": 8.0,
            "pico_dbfs": -0.1,
        },
    )
    assert run(cmd_inspect(args_inspect(arquivo, completo=True), directory="/tmp")) == 0
    out = capsys.readouterr().out
    assert "INTEGRIDADE E VOLUME" in out and "Áudio íntegro" in out
    assert "-14.0 LUFS" in out and "-0.1 dBFS" in out

    assert run(cmd_inspect(args_inspect(arquivo, completo=True, json=True), directory="/tmp")) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["integridade"]["ok"] is True
    assert dados["volume"]["integrado_lufs"] == -14.0


def test_sem_completo_nao_roda_ffmpeg(arquivo, monkeypatch, capsys):
    def explode(*a, **kw):
        raise AssertionError("ffmpeg não devia rodar sem --completo")

    monkeypatch.setattr(inspect_data, "verificar_integridade", explode)
    monkeypatch.setattr(inspect_data, "medir_volume", explode)
    assert run(cmd_inspect(args_inspect(arquivo), directory="/tmp")) == 0
    assert "INTEGRIDADE" not in capsys.readouterr().out


def test_completo_sem_ffmpeg_degrada_com_aviso(arquivo, monkeypatch, capsys):
    from tidal_dl.auxiliares import ffmpeg as ffmpeg_helper

    monkeypatch.setattr(
        ffmpeg_helper,
        "descobrir_ffmpeg",
        lambda loc="": ffmpeg_helper.InfoFFmpeg(motivo="ffmpeg não encontrado"),
    )
    assert inspect_data.verificar_integridade(arquivo)["ok"] is None
    assert inspect_data.medir_volume(arquivo) is None
    assert run(cmd_inspect(args_inspect(arquivo, completo=True), directory="/tmp")) == 0
    out = capsys.readouterr().out
    assert "Integridade não verificada: ffmpeg não encontrado" in out


def test_resumo_completo_marca_corrompido(tmp_path, monkeypatch, capsys):
    flac_minimo(tmp_path / "01. Um.flac", dict(TAGS_COMPLETAS))
    monkeypatch.setattr(
        inspect_data,
        "verificar_integridade",
        lambda caminho, timeout=180, **kw: {"ok": False, "mensagem": "frame inválido"},
    )
    args = args_inspect(str(tmp_path), resumo=True, completo=True)
    assert run(cmd_inspect(args, directory="/tmp")) == 1
    out = capsys.readouterr().out
    assert "CORROMPIDO: frame inválido" in out and "ÁUDIO CORROMPIDO" in out.upper()


# ------------------------------------------------------------------ espectral
def test_espectral_sem_extra_avisa_e_nao_quebra(arquivo, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "numpy", None)  # import numpy -> ImportError
    resultado = _checar_genuinidade(arquivo, 44100, 180.0)
    assert resultado["disponivel"] is False
    assert "tidal-dl-ultra[analyze]" in resultado["motivo"]

    assert run(cmd_inspect(args_inspect(arquivo, sem_espectro=False), directory="/tmp")) == 0
    out = capsys.readouterr().out
    assert "AUTENTICIDADE" in out and "numpy" in out


class _FakeArray(list):
    """O mínimo de numpy que a heurística usa (elementwise + tolist)."""

    def __getitem__(self, item):
        resultado = super().__getitem__(item)
        return _FakeArray(resultado) if isinstance(item, slice) else resultado

    def __mul__(self, outro):
        if isinstance(outro, (list, tuple)):
            return _FakeArray(a * b for a, b in zip(self, outro, strict=False))
        return _FakeArray(a * outro for a in self)

    __rmul__ = __mul__

    def __add__(self, outro):
        return _FakeArray(a + outro for a in self)

    def __ge__(self, outro):
        return [a >= outro for a in self]

    def tolist(self):
        return list(self)


def _numpy_falso(corte_frac):
    """numpy falso: espectro forte até `corte_frac` da banda, ruído depois."""
    modulo = ModuleType("numpy")
    modulo.float32 = "float32"
    modulo.frombuffer = lambda dados, dtype=None: _FakeArray([0.1] * 8192)
    modulo.hanning = lambda n: _FakeArray([1.0] * n)

    def rfft(amostras):
        total = len(amostras) // 2 + 1
        corte = int(total * corte_frac)
        return _FakeArray([1000.0] * corte + [0.001] * (total - corte))

    modulo.fft = SimpleNamespace(rfft=rfft)
    modulo.abs = lambda a: _FakeArray(abs(x) for x in a)
    modulo.mean = lambda arrays, axis=0: _FakeArray(
        sum(coluna) / len(coluna) for coluna in zip(*arrays, strict=False)
    )
    modulo.log10 = lambda a: _FakeArray(math.log10(x) for x in a)
    modulo.linspace = lambda ini, fim, n: _FakeArray(ini + (fim - ini) * i / (n - 1) for i in range(n))
    modulo.max = lambda a: max(a)
    modulo.min = lambda a: min(a)
    modulo.median = lambda a: sorted(a)[len(a) // 2]
    modulo.isnan = math.isnan
    modulo.isinf = math.isinf
    modulo.where = lambda cond: (_FakeArray(i for i, ok in enumerate(cond) if ok),)
    return modulo


def _ffmpeg_falso(monkeypatch):
    from tidal_dl.auxiliares import ffmpeg as ffmpeg_helper

    monkeypatch.setattr(
        inspect_cmd,
        "descobrir_ffmpeg",
        lambda loc="": ffmpeg_helper.InfoFFmpeg(caminho="/bin/ffmpeg", origem="PATH"),
    )
    monkeypatch.setattr(
        inspect_cmd,
        "sondar_ffmpeg",
        lambda info: ffmpeg_helper.SondaFFmpeg(
            caminho="/bin/ffmpeg",
            versao="7.0",
            completa=True,
            muxers=frozenset({"f32le"}),
            codificadores=frozenset({"pcm_f32le"}),
        ),
    )
    monkeypatch.setattr(
        inspect_cmd,
        "executar_sync",
        lambda *a, **kw: ffmpeg_helper.ResultadoExecucao(returncode=0, stdout=b"\x00" * 32768),
    )


def test_espectral_com_extra_genuino_e_grafico(arquivo, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "numpy", _numpy_falso(0.97))
    _ffmpeg_falso(monkeypatch)
    resultado = _checar_genuinidade(arquivo, 44100, 180.0)
    assert resultado["disponivel"] is True
    assert resultado["veredito"] == "genuino"
    assert resultado["proporcao"] >= 0.90

    destino = _gerar_grafico_html(arquivo, resultado)
    assert destino and os.path.isfile(destino)
    html = Path(destino).read_text(encoding="utf-8")
    assert "TIDAL-DL INSPECTOR" in html and "genuinamente" in html

    assert run(cmd_inspect(args_inspect(arquivo, sem_espectro=False), directory="/tmp")) == 0
    out = capsys.readouterr().out
    assert "Gráfico salvo em" in out and "BANDA UTILIZADA" in out


def test_espectral_com_extra_suspeito(arquivo, monkeypatch):
    monkeypatch.setitem(sys.modules, "numpy", _numpy_falso(0.35))
    _ffmpeg_falso(monkeypatch)
    resultado = _checar_genuinidade(arquivo, 96000, 180.0)
    assert resultado["veredito"] == "suspeito"
    assert resultado["proporcao"] < 0.60
    assert "upsampleada" in resultado["mensagem"]


def test_espectral_sem_ffmpeg_e_faixa_curta(arquivo, monkeypatch):
    monkeypatch.setitem(sys.modules, "numpy", _numpy_falso(0.97))
    from tidal_dl.auxiliares import ffmpeg as ffmpeg_helper

    monkeypatch.setattr(
        inspect_cmd,
        "descobrir_ffmpeg",
        lambda loc="": ffmpeg_helper.InfoFFmpeg(motivo="ffmpeg não encontrado"),
    )
    resultado = _checar_genuinidade(arquivo, 44100, 180.0)
    assert resultado["disponivel"] is False and "ffmpeg" in resultado["motivo"]
    _ffmpeg_falso(monkeypatch)
    resultado = _checar_genuinidade(arquivo, 44100, 2.0)
    assert resultado["disponivel"] is False and "curta" in resultado["motivo"]


def test_espectral_numpy_quebrado_degrada_e_relatorio_sai(arquivo, monkeypatch, capsys):
    # Regressão a-Shell (2026-12-23): numpy presente, mas o cálculo levanta
    # TypeError do dispatcher e derrubava o inspect inteiro como "Não foi
    # possível ler esse arquivo". Análise opcional degrada com motivo.
    modulo = _numpy_falso(0.97)

    def mean_quebrado(*a, **kw):
        raise TypeError(
            "descriptor '__name__' for 'type' objects doesn't apply to a "
            "'numpy._ArrayFunctionDispatcher' object"
        )

    modulo.mean = mean_quebrado
    monkeypatch.setitem(sys.modules, "numpy", modulo)
    _ffmpeg_falso(monkeypatch)

    resultado = _checar_genuinidade(arquivo, 44100, 180.0)
    assert resultado["disponivel"] is False
    assert "Análise espectral indisponível" in resultado["motivo"]
    assert "_ArrayFunctionDispatcher" in resultado["motivo"]

    assert run(cmd_inspect(args_inspect(arquivo, sem_espectro=False), directory="/tmp")) == 0
    out = capsys.readouterr().out
    assert "INSPETOR DE ÁUDIO" in out and "AUTENTICIDADE" in out
    assert "Análise espectral indisponível" in out
    assert "Não foi possível ler esse arquivo" not in out

    assert run(cmd_inspect(args_inspect(arquivo, sem_espectro=False, json=True), directory="/tmp")) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["campos"]["titulo"] == "Um"
    assert dados["autenticidade"]["disponivel"] is False
    assert "indisponível" in dados["autenticidade"]["motivo"]


def test_completo_falhando_degrada_arquivo_e_pasta(arquivo, tmp_path, monkeypatch, capsys):
    # --completo é análise opcional: ffmpeg falhando de forma inesperada
    # degrada (ok=None) no arquivo, no JSON e no resumo da pasta, sem
    # derrubar o relatório nem marcar o áudio como corrompido.
    def completar_quebrado(detalhes, ffmpeg_location=""):
        raise RuntimeError("ffmpeg explodiu")

    monkeypatch.setattr(inspect_data, "completar", completar_quebrado)
    assert run(cmd_inspect(args_inspect(arquivo, completo=True), directory="/tmp")) == 0
    out = capsys.readouterr().out
    assert "INSPETOR DE ÁUDIO" in out
    assert "Integridade não verificada" in out and "ffmpeg explodiu" in out

    assert run(cmd_inspect(args_inspect(arquivo, completo=True, json=True), directory="/tmp")) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["integridade"]["ok"] is None
    assert "ffmpeg explodiu" in dados["integridade"]["mensagem"]
    assert dados["volume"] is None

    pasta = tmp_path / "Pasta"
    flac_minimo(pasta / "01. Um.flac", dict(TAGS_COMPLETAS))

    def integridade_quebrada(caminho, timeout=180, **kw):
        raise RuntimeError("ffmpeg explodiu")

    monkeypatch.setattr(inspect_data, "verificar_integridade", integridade_quebrada)
    assert run(cmd_inspect(args_inspect(str(pasta), resumo=True, completo=True), directory="/tmp")) == 0
    out = capsys.readouterr().out
    assert "RESUMO DA PASTA" in out and "CORROMPIDO" not in out
    assert "NÃO VERIFICADA" in out and "ffmpeg explodiu" in out
    assert "Integridade não verificada" in out

    args = args_inspect(str(pasta), resumo=True, completo=True, json=True)
    assert run(cmd_inspect(args, directory="/tmp")) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["arquivos"][0]["integridade"]["ok"] is None
    assert dados["totais"]["corrompidos"] == 0
    assert dados["totais"]["integridade_nao_verificada"] == 1


# ------------------------------------------------------------------ comparar
class ApiFalsa:
    def __init__(self, titulo="Um", isrc="USUM71703861"):
        self.titulo = titulo
        self.isrc = isrc
        self.chamadas = []

    async def get_track(self, track_id):
        self.chamadas.append(("track", track_id))
        return Track(
            id=1,
            title=self.titulo,
            artist=Artist(7, "Art"),
            artists=[Artist(7, "Art")],
            album_id=10,
            track_number=1,
            volume_number=1,
            duration=180,
            isrc=self.isrc,
        )

    async def get_album(self, album_id):
        self.chamadas.append(("album", album_id))
        return Album(
            id=10,
            title="Alb",
            artist=Artist(7, "Art"),
            artists=[Artist(7, "Art")],
            release_date="2020-01-01",
            number_of_tracks=1,
            number_of_volumes=1,
        )


def test_comparar_iguais(arquivo, capsys):
    api = ApiFalsa()
    antes = os.stat(arquivo).st_mtime_ns
    assert run(comparar_com_tidal(arquivo, api=api)) == 0
    out = capsys.readouterr().out
    assert "campo(s) iguais ao Tidal" in out
    assert "Nenhuma diferença de tags contra o Tidal" in out
    assert "não mudaria nada" in out
    assert api.chamadas == [("track", "1"), ("album", "10")]
    assert os.stat(arquivo).st_mtime_ns == antes  # simulação não grava


def test_comparar_diferentes(arquivo, capsys):
    api = ApiFalsa(titulo="Um (Remaster)", isrc="BRXXX0000001")
    assert run(comparar_com_tidal(arquivo, api=api, como_json=True)) == 0
    dados = json.loads(capsys.readouterr().out)
    diferentes = {d["campo"]: d for d in dados["tidal"]["diferentes"]}
    assert diferentes["TITLE"]["tidal"] == "Um (Remaster)"
    assert diferentes["ISRC"]["local"] == "USUM71703861"
    assert "ARTIST" in dados["tidal"]["iguais"]


def test_comparar_sem_login_so_simula_tags(tmp_path, capsys):
    caminho = flac_minimo(tmp_path / "01. Um.flac", dict(TAGS_COMPLETAS))
    # Tag crua via mutagen (o gravar_tags já normalizaria na escrita):
    # ARTIST multivalorado num texto só NÃO é mais quebrado pela simulação
    # do `tags` offline sem multi-tags (padrão desligado, igual ao qobuz):
    # texto único já é o normalizado.
    from mutagen.flac import FLAC

    audio = FLAC(caminho)
    audio["ARTIST"] = "Art, Outro"
    audio.save()
    assert run(comparar_com_tidal(caminho, api=None)) == 0
    out = capsys.readouterr().out
    assert "sem login" in out
    assert "SIMULAÇÃO DO `tags`" in out and "já normalizado" in out


def test_comparar_recusa_pasta_e_formato(tmp_path, arquivo, capsys):
    assert run(comparar_com_tidal(str(tmp_path))) == 1
    outro = tmp_path / "nota.txt"
    outro.write_text("oi")
    assert run(comparar_com_tidal(str(outro))) == 1


# ----------------------------------------------------------------- navegador
def test_listar_diretorio_pastas_depois_audios(tmp_path):
    (tmp_path / "Sub").mkdir()
    (tmp_path / ".oculta").mkdir()
    flac_minimo(tmp_path / "b.flac")
    flac_minimo(tmp_path / "a.flac")
    (tmp_path / "capa.jpg").write_bytes(b"x")
    entradas = _listar_diretorio(str(tmp_path))
    assert [e["nome"] for e in entradas] == ["📁 Sub/", "🎵 a.flac", "🎵 b.flac"]
    assert _listar_diretorio(str(tmp_path / "nada")) == []


def test_navegacao_sem_tty_degrada_para_resumo(tmp_path, monkeypatch, capsys):
    flac_minimo(tmp_path / "01. Um.flac", dict(TAGS_COMPLETAS))
    monkeypatch.setattr(inspect_cmd, "_terminal_interativo", lambda: False)

    async def nao_abre(diretorio):
        raise AssertionError("navegador não pode abrir sem TTY")

    monkeypatch.setattr(inspect_cmd, "_navegar_arquivos", nao_abre)
    assert run(cmd_inspect(args_inspect(str(tmp_path)), directory="/tmp")) == 0
    out = capsys.readouterr().out
    assert "Sem terminal interativo" in out and "RESUMO DA PASTA" in out


def test_navegacao_com_tty_escolhe_e_inspeciona(tmp_path, monkeypatch, capsys):
    escolhido = flac_minimo(tmp_path / "01. Um.flac", dict(TAGS_COMPLETAS))
    monkeypatch.setattr(inspect_cmd, "_terminal_interativo", lambda: True)
    recebido = {}

    async def navegador(diretorio):
        recebido["dir"] = diretorio
        return escolhido

    monkeypatch.setattr(inspect_cmd, "_navegar_arquivos", navegador)
    assert run(cmd_inspect(args_inspect(str(tmp_path)), directory="/tmp")) == 0
    assert recebido["dir"] == str(tmp_path)
    assert "INSPETOR DE ÁUDIO" in capsys.readouterr().out


def test_navegacao_cancelada_sai_sem_erro(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(inspect_cmd, "_terminal_interativo", lambda: True)

    async def cancelado(diretorio):
        return None

    monkeypatch.setattr(inspect_cmd, "_navegar_arquivos", cancelado)
    assert run(cmd_inspect(args_inspect(str(tmp_path)), directory="/tmp")) == 0
    assert "Nenhum arquivo escolhido" in capsys.readouterr().out


# --------------------------------------------------------------------- abrir
def test_abrir_link_do_arquivo(arquivo, capsys):
    abertos = []
    assert abrir_link_do_arquivo(arquivo, "tidal", abridor=lambda url: abertos.append(url) or True) == 0
    assert abertos == ["https://tidal.com/track/1"]
    assert abrir_link_do_arquivo(arquivo, "apple", abridor=lambda url: True) == 1
    assert "Sem o link 'apple'" in capsys.readouterr().out


def test_dimensoes_imagem_sem_pillow():
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8 + struct.pack(">II", 800, 600)
    assert inspect_data.dimensoes_imagem(png) == (800, 600)
    assert inspect_data.dimensoes_imagem(b"nada") is None


def test_completo_bloqueante_nao_trava_o_laco(arquivo, tmp_path, monkeypatch):
    """Devin-ai #158: decodificação síncrona roda no executor.

    Bloqueio controlado por eventos: enquanto o --completo está
    preso na thread, o laço (e o vigia de demora) continua andando,
    no arquivo único e no resumo da pasta.
    """
    import threading

    comecou = threading.Event()
    liberar = threading.Event()

    def completar_bloqueante(detalhes, ffmpeg_location=""):
        comecou.set()
        assert liberar.wait(timeout=10)
        detalhes["integridade"] = {"ok": True, "mensagem": ""}
        detalhes["volume"] = None

    def integridade_bloqueante(caminho, timeout=180, **kw):
        comecou.set()
        assert liberar.wait(timeout=10)
        return {"ok": True, "mensagem": ""}

    monkeypatch.setattr(inspect_data, "completar", completar_bloqueante)
    monkeypatch.setattr(inspect_data, "verificar_integridade", integridade_bloqueante)
    pasta = tmp_path / "PastaBloqueante"
    flac_minimo(pasta / "01. Um.flac", dict(TAGS_COMPLETAS))

    async def rodar(args):
        comecou.clear()
        liberar.clear()
        tarefa = asyncio.ensure_future(cmd_inspect(args, directory="/tmp"))
        try:
            for _ in range(200):
                if comecou.is_set():
                    break
                await asyncio.sleep(0.01)
            assert comecou.is_set(), "decodificação não começou"
            assert not tarefa.done()
            # O laço anda com a decodificação presa: o vigia ticka.
            ticks = 0
            for _ in range(5):
                await asyncio.sleep(0.01)
                ticks += 1
            assert ticks == 5 and not tarefa.done()
        finally:
            liberar.set()
        return await asyncio.wait_for(tarefa, timeout=10)

    assert run(rodar(args_inspect(arquivo, completo=True))) == 0
    assert run(rodar(args_inspect(str(pasta), resumo=True, completo=True))) == 0
