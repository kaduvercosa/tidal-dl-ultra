"""Pergunta de modo do ``tags``: só TTY sem flag, cancelamento sem gravar.

A pergunta (tags e capas / só tags / só capas) só aparece em terminal
interativo, sem flag de modo e com capa pesquisável (API/buscador,
fora do --offline). Quiet, dry-run, offline, report, JSON e Atalho
não perguntam. Enter é a única resposta vazia que vale o padrão;
inválida pergunta de novo; Ctrl+C/EOF cancelam sem gravar nada.
Durante a pergunta o vigia de demora fica desligado (a linha viva
não esconde o prompt no a-Shell) e só volta depois da resposta.
Sem rede real: API e buscador de capa são dublês.
"""

import asyncio
import struct
import sys
import zlib
from types import SimpleNamespace

import pytest
from tidal_dl.metadata import vocabulario_tidal
from tidal_dl.models import Album, Artist, Track
from tidal_dl.settings import TidalDLSettings
from tidal_dl.tags_cmd import _escolher_modo, cmd_tags
from ultra_core.tags import gravar_tags, ler_capa, ler_tags

from tidal_dl import ui
from tidal_dl.auxiliares import executores
from tidal_dl.auxiliares.demora import vigia_padrao
from tidal_dl.tags import tags_cmd as tags_cmd_mod

pytestmark = pytest.mark.unit


class _Fluxo:
    encoding = "utf-8"

    def __init__(self, tty=True):
        self.partes = []
        self.flushes = 0
        self._tty = tty

    def write(self, texto):
        self.partes.append(str(texto))
        return len(str(texto))

    def flush(self):
        self.flushes += 1

    def isatty(self):
        return self._tty

    @property
    def texto(self):
        return "".join(self.partes)


def _args(**kwargs):
    base = dict(
        DIR=None,
        dry_run=False,
        limit=None,
        max_workers=1,
        resume=False,
        incremental=False,
        no_undo=True,
        undo=None,
        undo_list=False,
        undo_force=False,
        offline=False,
        tags_only=False,
        covers_only=False,
        both=False,
        force_covers=False,
        suggest_names=False,
        report=None,
        continuous_track_numbers=False,
        multi_value_tags=False,
        no_multi_tags=False,
        quiet=False,
        json=False,
        progress_json=False,
        atalho=False,
        atalho_json=False,
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


def _tty(monkeypatch, respostas):
    """stdin/stdout TTY + perguntar_async dublê devolvendo ``respostas``."""
    saida = _Fluxo(tty=True)
    monkeypatch.setattr(sys, "stdin", _Fluxo(tty=True))
    monkeypatch.setattr(sys, "stdout", saida)
    pedidos = []
    fila = list(respostas)

    async def perguntar(prompt=""):
        pedidos.append(prompt)
        resposta = fila.pop(0)
        if isinstance(resposta, BaseException):
            raise resposta
        return resposta

    monkeypatch.setattr(executores, "perguntar_async", perguntar)
    return saida, pedidos


@pytest.mark.parametrize(
    "flag",
    [
        "tags_only",
        "covers_only",
        "both",
        "quiet",
        "dry_run",
        "offline",
        "suggest_names",
        "undo_list",
        "json",
        "progress_json",
        "atalho",
        "atalho_json",
    ],
)
def test_nao_pergunta_com_flag_ou_superficie_fechada(monkeypatch, flag):
    _saida, pedidos = _tty(monkeypatch, ["3"])
    args = _args(**{flag: True})
    asyncio.run(_escolher_modo(args))
    assert pedidos == []
    if flag not in ("tags_only", "covers_only"):
        assert not args.tags_only and not args.covers_only


def test_nao_pergunta_report_undo_sem_capa_quiet_e_atalho_do_ambiente(monkeypatch):
    _saida, pedidos = _tty(monkeypatch, ["3"])
    asyncio.run(_escolher_modo(_args(report="relatorio.html")))
    asyncio.run(_escolher_modo(_args(undo="last")))
    # Offline/sem login: capa não é pesquisada, não oferece "só capas".
    asyncio.run(_escolher_modo(_args(), capas_disponiveis=False))
    monkeypatch.setattr(ui, "is_quiet", lambda: True)
    asyncio.run(_escolher_modo(_args()))
    monkeypatch.setattr(ui, "is_quiet", lambda: False)
    monkeypatch.setattr(ui, "atalho_ativo", lambda: True)
    asyncio.run(_escolher_modo(_args()))
    assert pedidos == []


def test_nao_pergunta_sem_tty(monkeypatch):
    monkeypatch.setattr(sys, "stdin", _Fluxo(tty=False))
    monkeypatch.setattr(sys, "stdout", _Fluxo(tty=True))
    pedidos = []

    async def perguntar(prompt=""):
        pedidos.append(prompt)
        return "3"

    monkeypatch.setattr(executores, "perguntar_async", perguntar)
    asyncio.run(_escolher_modo(_args()))
    monkeypatch.setattr(sys, "stdin", _Fluxo(tty=True))
    monkeypatch.setattr(sys, "stdout", _Fluxo(tty=False))
    asyncio.run(_escolher_modo(_args()))
    assert pedidos == []


@pytest.mark.parametrize(
    "resposta,tags_only,covers_only",
    [("", False, False), ("1", False, False), ("2", True, False), ("3", False, True)],
)
def test_respostas_e_enter_e_o_padrao(monkeypatch, resposta, tags_only, covers_only):
    saida, pedidos = _tty(monkeypatch, [resposta])
    args = _args()
    asyncio.run(_escolher_modo(args))
    assert (args.tags_only, args.covers_only) == (tags_only, covers_only)
    assert pedidos == ["Escolha [1-3, Enter = 1]: "]
    assert "O que atualizar?" in saida.texto
    assert "COMMENT da capa atualiza" in saida.texto
    assert saida.flushes >= 1  # pergunta na tela antes de esperar (a-Shell)


def test_invalida_pergunta_de_novo_nunca_cai_no_padrao(monkeypatch):
    # Espaços + Enter também não confirma o padrão: só Enter vazio.
    saida, pedidos = _tty(monkeypatch, ["9", "xyz", "   ", "2"])
    args = _args()
    asyncio.run(_escolher_modo(args))
    assert args.tags_only and not args.covers_only
    assert len(pedidos) == 4
    assert "não reconhecida" in saida.texto


@pytest.mark.parametrize("erro", [EOFError, KeyboardInterrupt])
def test_ctrlc_e_eof_cancelam_sem_padrao(monkeypatch, erro):
    _saida, pedidos = _tty(monkeypatch, [erro()])
    args = _args()
    with pytest.raises(erro):
        asyncio.run(_escolher_modo(args))
    assert len(pedidos) == 1
    assert not args.tags_only and not args.covers_only


def test_vigia_desligado_durante_a_pergunta_e_volta_depois(monkeypatch):
    vigia = vigia_padrao()
    anterior = vigia.config.ativo
    vigia.config.ativo = True
    estados = []
    try:
        _saida, _pedidos = _tty(monkeypatch, ["1"])
        original = executores.perguntar_async

        async def perguntar(prompt=""):
            estados.append(vigia.config.ativo)
            return await original(prompt)

        monkeypatch.setattr(executores, "perguntar_async", perguntar)
        asyncio.run(_escolher_modo(_args()))
        assert estados == [False]  # vigia só depois da resposta
        assert vigia.config.ativo is True
        # Cancelando, o estado anterior também volta.
        _tty(monkeypatch, [EOFError()])
        with pytest.raises(EOFError):
            asyncio.run(_escolher_modo(_args()))
        assert vigia.config.ativo is True
    finally:
        vigia.config.ativo = anterior


def _flac(caminho):
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    return str(caminho)


def _png(largura, altura):
    def chunk(tipo, dados):
        corpo = struct.pack(">I", len(dados)) + tipo + dados
        return corpo + struct.pack(">I", zlib.crc32(tipo + dados) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", largura, altura, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b"")


class _ApiFalsa:
    def __init__(self, albums, tracks):
        self.albums = {album.id: album for album in albums}
        self.tracks = {track.id: track for track in tracks}

    async def get_track(self, track_id):
        return self.tracks[int(track_id)]

    async def get_album(self, album_id):
        return self.albums[int(album_id)]

    async def get_album_tracks(self, album_id):
        return [t for t in self.tracks.values() if t.album_id == int(album_id)]


def _album(album_id):
    return Album(
        id=album_id,
        title=f"Álbum {album_id}",
        artist=Artist(7, "Artista"),
        artists=[Artist(7, "Artista")],
        release_date="2024-05-01",
        number_of_tracks=1,
        number_of_volumes=1,
        url=f"https://tidal.com/album/{album_id}",
    )


def _track(track_id, album_id):
    return Track(
        id=track_id,
        title=f"Faixa {track_id}",
        artist=Artist(7, "Artista"),
        artists=[Artist(7, "Artista")],
        album_id=album_id,
        track_number=1,
        volume_number=1,
        duration=200,
        url=f"https://tidal.com/track/{track_id}",
    )


@pytest.mark.parametrize("erro", [EOFError, KeyboardInterrupt])
def test_cancelar_na_pergunta_nao_grava_nada(tmp_path, monkeypatch, erro):
    path = _flac(tmp_path / "a.flac")
    gravar_tags(
        path,
        {"TITLE": "Velha", "TIDALTRACKID": "1", "TIDALALBUMID": "10"},
        vocabulario=vocabulario_tidal(),
    )
    antes = (tmp_path / "a.flac").read_bytes()
    saida, pedidos = _tty(monkeypatch, [erro()])
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), no_undo=False),
            directory=str(tmp_path),
            settings=TidalDLSettings(max_workers=1),
            api=_ApiFalsa([_album(10)], [_track(1, 10)]),
            journal_base=str(tmp_path / "cfg"),
        )
    )
    assert rc == 130
    assert len(pedidos) == 1
    assert (tmp_path / "a.flac").read_bytes() == antes
    assert not (tmp_path / "cfg").exists()  # nem diário/progresso nasceu
    assert "nada foi alterado" in saida.texto


def test_escolha_so_capas_troca_capa_sem_tocar_tags_e_mantem_ordem(tmp_path, monkeypatch):
    # Dois álbuns: a escolha 3 troca a capa, preserva as tags (salvo o
    # COMMENT da capa) e os blocos saem na ordem de álbum já existente.
    caminhos = []
    for album_id, track_id in ((10, 1), (20, 2)):
        path = _flac(tmp_path / f"{track_id}.flac")
        gravar_tags(
            path,
            {
                "TITLE": f"Título velho {track_id}",
                "ARTIST": "Artista",
                "ALBUM": f"Álbum velho {album_id}",
                "GENRE": "Rock",
                "TIDALTRACKID": str(track_id),
                "TIDALALBUMID": str(album_id),
                "COMMENT": f"Faixa Tidal: https://tidal.com/track/{track_id}",
            },
            capa=_png(100, 100),
            vocabulario=vocabulario_tidal(),
        )
        caminhos.append(path)

    async def buscador(album, track):
        return _png(600, 600), "Apple/iTunes", None

    saida, pedidos = _tty(monkeypatch, ["3"])
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), max_workers=3),
            directory=str(tmp_path),
            settings=TidalDLSettings(max_workers=3),
            api=_ApiFalsa([_album(10), _album(20)], [_track(1, 10), _track(2, 20)]),
            journal_base=str(tmp_path / "cfg"),
            buscador_capa=buscador,
        )
    )
    assert rc == 0
    assert len(pedidos) == 1
    for track_id, path in enumerate(caminhos, start=1):
        tags = ler_tags(path, vocabulario_tidal())
        assert tags["TITLE"] == [f"Título velho {track_id}"]  # tag intacta
        assert tags["GENRE"] == ["Rock"]
        assert ler_capa(path) == _png(600, 600)  # capa trocada
        comentario = " ".join(tags.get("COMMENT") or [])
        assert "Apple" in comentario  # COMMENT da capa atualizado
    texto = saida.texto
    assert texto.index("Álbum 10") < texto.index("Álbum 20")  # ordem por álbum


def test_cmd_tags_superficies_fechadas_nao_perguntam(tmp_path, monkeypatch):
    # Integração: quiet/dry-run/offline/JSON/Atalho com TTY não abrem a
    # pergunta (o dublê explode se chamarem) e o padrão continua.
    path = _flac(tmp_path / "a.flac")
    gravar_tags(
        path,
        {"TITLE": "Velha", "TIDALTRACKID": "1", "TIDALALBUMID": "10"},
        vocabulario=vocabulario_tidal(),
    )

    async def proibido(prompt=""):
        raise AssertionError("não devia perguntar nesta superfície")

    monkeypatch.setattr(sys, "stdin", _Fluxo(tty=True))
    monkeypatch.setattr(sys, "stdout", _Fluxo(tty=True))
    monkeypatch.setattr(executores, "perguntar_async", proibido)
    for extra in (
        {"quiet": True},
        {"dry_run": True},
        {"offline": True},
        {"progress_json": True},
        {"atalho": True},
    ):
        rc = asyncio.run(
            cmd_tags(
                _args(DIR=str(tmp_path), **extra),
                directory=str(tmp_path),
                settings=TidalDLSettings(max_workers=1),
                api=_ApiFalsa([_album(10)], [_track(1, 10)]),
                journal_base=str(tmp_path / "cfg"),
            )
        )
        assert rc == 0, extra
    # Sem API (sem login) também não oferece capas.
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path)),
            directory=str(tmp_path),
            settings=TidalDLSettings(max_workers=1),
            api=None,
            journal_base=str(tmp_path / "cfg"),
        )
    )
    assert rc == 0
    assert tags_cmd_mod is not None
