"""``tags`` em streaming: bloco ao concluir, viva de 5 s, superfícies limpas.

Desenho aprovado em vídeo (2026-12-29, igual nos três programas):
cabeçalho no início com respiro 1/1, bloco por arquivo concluído com
flush mesmo em pipe, ``--max-workers`` com emissão serializada na
ordem de conclusão e índice ``[03/16]``, painel ÁLBUM no primeiro
item do grupo (sem esperar o álbum fechar, também com API), linha
viva só após 5 s sem bloco (etapa/provedor/tempo/teto, some no bloco,
sem permanente), ``--quiet``/Atalho/JSON limpos, guia de 40 colunas,
accent só no rótulo, resumo sem Álbuns/API/Gênero/Campos/Capas/Letras,
atenção amarela sem ID/capa não achada, scan fora do loop e Ctrl+C
com os blocos já concluídos na tela. Sem rede real: API é dublê.
"""

import asyncio
import re
import struct
import sys
import threading
from types import SimpleNamespace

import pytest
from tidal_dl.metadata import vocabulario_tidal
from tidal_dl.models import Album, Artist, Track
from tidal_dl.settings import TidalDLSettings
from tidal_dl.tags_cmd import _VivaTags, cmd_tags
from ultra_core.tags import OpcoesTags, gravar_tags, ler_tags

from tidal_dl import ui
from tidal_dl.tags import tags_cmd as tags_cmd_mod

pytestmark = pytest.mark.unit

SEM_QUEBRA = OpcoesTags(multi_value_fields=frozenset())
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def flac_minimo(caminho):
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    return str(caminho)


def _album(album_id, **extra):
    base = dict(
        id=album_id,
        title=f"Álbum {album_id}",
        artist=Artist(7, "Artista A"),
        artists=[Artist(7, "Artista A")],
        release_date="2024-05-01",
        number_of_tracks=12,
        number_of_volumes=1,
        genres=["Rock"],
        url=f"https://tidal.com/album/{album_id}",
    )
    base.update(extra)
    return Album(**base)


def _track(track_id, album_id, **extra):
    base = dict(
        id=track_id,
        title=f"Faixa {track_id}",
        artist=Artist(7, "Artista A"),
        artists=[Artist(7, "Artista A")],
        album_id=album_id,
        track_number=1,
        volume_number=1,
        duration=200,
        url=f"https://tidal.com/track/{track_id}",
    )
    base.update(extra)
    return Track(**base)


class ApiFalsa:
    """Tidal dublê: ``get_album`` pode esperar evento ou falhar por álbum."""

    def __init__(self, albums, tracks, *, eventos=None, falhar_albuns=()):
        self.albums = {album.id: album for album in albums}
        self.tracks = {track.id: track for track in tracks}
        self.eventos = eventos or {}
        self.falhar_albuns = set(falhar_albuns)
        self.ativos = 0
        self.max_ativos = 0

    async def get_track(self, track_id):
        return self.tracks[int(track_id)]

    async def get_album(self, album_id):
        album_id = int(album_id)
        self.ativos += 1
        self.max_ativos = max(self.max_ativos, self.ativos)
        try:
            if album_id in self.falhar_albuns:
                raise KeyboardInterrupt
            evento = self.eventos.get(album_id)
            if evento is not None:
                await evento.wait()
            return self.albums[album_id]
        finally:
            self.ativos -= 1

    async def get_album_tracks(self, album_id):
        return [t for t in self.tracks.values() if t.album_id == int(album_id)]


def _args(**kwargs):
    base = dict(
        DIR=None,
        dry_run=False,
        limit=None,
        max_workers=3,
        resume=False,
        incremental=False,
        no_undo=True,
        undo=None,
        undo_list=False,
        undo_force=False,
        offline=False,
        tags_only=True,
        covers_only=False,
        both=False,
        force_covers=False,
        suggest_names=False,
        report=None,
        continuous_track_numbers=False,
        multi_value_tags=False,
        no_multi_tags=False,
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


def _semear(path, track_id, album_id):
    gravar_tags(
        path,
        {
            "TITLE": f"Velha {track_id}",
            "ARTIST": "Artista A",
            "ALBUM": f"Álbum {album_id}",
            "TRACKNUMBER": "1",
            "TIDALTRACKID": str(track_id),
            "TIDALALBUMID": str(album_id),
        },
        vocabulario=vocabulario_tidal(),
    )
    return path


class Coletor:
    """stdout/stderr falso (pipe ou TTY) contando flushes."""

    encoding = "utf-8"

    def __init__(self, tty=False, eventos=None, nome=""):
        self.partes = []
        self.flushes = 0
        self._tty = tty
        self._eventos = eventos
        self._nome = nome

    def write(self, texto):
        self.partes.append(str(texto))
        if self._eventos is not None:
            self._eventos.append((self._nome, str(texto)))
        return len(str(texto))

    def flush(self):
        self.flushes += 1

    def isatty(self):
        return self._tty

    @property
    def texto(self):
        return "".join(self.partes)


async def _esperar(condicao, limite=5.0):
    loop = asyncio.get_running_loop()
    fim = loop.time() + limite
    while not condicao():
        if loop.time() > fim:
            raise AssertionError("condição não chegou a tempo")
        await asyncio.sleep(0.01)


def _tres_albuns(tmp_path):
    albums = [_album(901), _album(902), _album(903)]
    tracks = [_track(101, 901), _track(201, 902), _track(301, 903)]
    for nome, track in zip(("a.flac", "b.flac", "c.flac"), tracks, strict=True):
        _semear(flac_minimo(tmp_path / nome), track.id, track.album_id)
    return albums, tracks


# ------------------------------------------------------------ streaming
def test_bloco_posterior_bufferiza_ate_predecessor_sair_com_flush(tmp_path, monkeypatch):
    albums, tracks = _tres_albuns(tmp_path)
    liberar_a = asyncio.Event()
    api = ApiFalsa(albums[:2], tracks[:2], eventos={901: liberar_a})
    (tmp_path / "c.flac").unlink()
    saida = Coletor(tty=False)  # pipe: flush mesmo assim
    monkeypatch.setattr(sys, "stdout", saida)
    ui.configure(quiet=False, verbose=False, color=False, largura=80)

    async def rodar():
        tarefa = asyncio.ensure_future(
            cmd_tags(
                _args(DIR=str(tmp_path), max_workers=2),
                directory=str(tmp_path),
                api=api,
                settings=TidalDLSettings(),
            )
        )
        # Álbum rápido conclui, mas bufferiza: ordem certa por álbum.
        await asyncio.sleep(0.3)
        assert "[02/02]" not in saida.texto
        assert "[01/02]" not in saida.texto
        liberar_a.set()
        return await tarefa

    assert asyncio.run(rodar()) == 0
    out = saida.texto
    assert out.index("[01/02]") < out.index("[02/02]") < out.index("Resumo")
    assert saida.flushes >= 2
    assert out.count("╭─ ÁLBUM") == 2


def test_fora_de_ordem_emite_na_ordem_certa_e_indice_zero(tmp_path, monkeypatch):
    albums, tracks = _tres_albuns(tmp_path)
    eventos = {album.id: asyncio.Event() for album in albums}
    api = ApiFalsa(albums, tracks, eventos=eventos)
    saida = Coletor()
    monkeypatch.setattr(sys, "stdout", saida)
    ui.configure(quiet=False, verbose=False, color=False, largura=80)

    async def rodar():
        tarefa = asyncio.ensure_future(
            cmd_tags(
                _args(DIR=str(tmp_path), max_workers=3),
                directory=str(tmp_path),
                api=api,
                settings=TidalDLSettings(),
            )
        )
        await _esperar(lambda: api.ativos == 3)  # os 3 workers em voo
        eventos[903].set()  # conclui fora de ordem: bufferiza
        await asyncio.sleep(0.3)
        assert "[03/03]" not in saida.texto
        eventos[901].set()
        await _esperar(lambda: "[01/03]" in saida.texto)
        assert "[03/03]" not in saida.texto  # ainda falta o 02
        eventos[902].set()
        return await tarefa

    assert asyncio.run(rodar()) == 0
    out = saida.texto
    posicoes = [out.index(indice) for indice in ("[01/03]", "[02/03]", "[03/03]")]
    assert posicoes == sorted(posicoes)  # ordem certa, não a de conclusão
    assert api.max_ativos == 3


def test_max_workers_um_serializa_o_processamento(tmp_path, capsys):
    albums, tracks = _tres_albuns(tmp_path)
    api = ApiFalsa(albums, tracks)
    ui.configure(quiet=False, verbose=False, color=False, largura=80)
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), max_workers=1),
            directory=str(tmp_path),
            api=api,
            settings=TidalDLSettings(),
        )
    )
    assert rc == 0
    assert api.max_ativos == 1
    out = capsys.readouterr().out
    posicoes = [out.index(indice) for indice in ("[01/03]", "[02/03]", "[03/03]")]
    assert posicoes == sorted(posicoes)


def test_scan_fora_do_loop(tmp_path, monkeypatch, capsys):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(path, {"TITLE": "Um", "ARTIST": "A", "GENRE": "Rock, Pop"}, opcoes=SEM_QUEBRA)
    real = tags_cmd_mod.iter_tag_files
    fios = []

    def espiar(root):
        fios.append(threading.get_ident())
        yield from real(root)

    monkeypatch.setattr(tags_cmd_mod, "iter_tag_files", espiar)
    ui.configure(quiet=False, verbose=False, color=False, largura=80)
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), offline=True, tags_only=False),
            directory=str(tmp_path),
            settings=TidalDLSettings(multi_value_tags=True),
        )
    )
    assert rc == 0
    assert fios and fios[0] != threading.get_ident()  # pool de scan, não o loop
    assert ler_tags(path)["GENRE"] == ["Rock", "Pop"]


# ------------------------------------------------------------------ viva
def test_viva_so_apos_5s_sem_bloco_e_some_no_bloco():
    relogio = [100.0]
    escritas = []
    viva = _VivaTags(
        escrever=escritas.append,
        tty=True,
        largura=40,
        cor=True,
        accent="\x1b[38;2;1;2;3m",
        relogio=lambda: relogio[0],
    )
    viva.etapa("item-1", "Capa", "Apple", 30.0)
    relogio[0] = 104.9
    viva.tick()
    assert escritas == []  # antes dos 5 s, nada
    relogio[0] = 105.0
    viva.tick()
    assert len(escritas) == 1
    linha = escritas[0]
    assert linha.startswith("\n\r\033[K")
    limpa = ANSI.sub("", linha)
    assert "Capa: Apple" in limpa and "5s/30s" in limpa  # etapa/provedor/tempo/teto
    assert len(limpa.strip()) <= 39  # nunca a última das 40 colunas
    # Accent só no rótulo: reset logo depois de "Capa: ".
    assert "\x1b[38;2;1;2;3m[*] Capa: \x1b[0mApple" in linha
    # Bloco sai: a viva some e a contagem recomeça do bloco.
    relogio[0] = 108.0
    assert viva.registrar_bloco() is True  # bloco ocupa o lugar, sem blank extra
    assert escritas[-1] == "\r\033[K"
    relogio[0] = 112.9
    viva.tick()
    assert escritas[-1] == "\r\033[K"  # ainda sem 5 s do bloco
    relogio[0] = 113.0
    viva.tick()
    assert "13s/30s" in ANSI.sub("", escritas[-1])
    viva.parar()
    assert escritas[-1] == "\r\033[K"  # sem resíduo, sem permanente
    assert "[!]" not in "".join(escritas)


def test_viva_desligada_nao_escreve():
    escritas = []
    for ativa, tty in ((False, True), (True, False)):
        viva = _VivaTags(escrever=escritas.append, tty=tty, ativa=ativa, relogio=lambda: 1000.0)
        viva.etapa("x", "Tags", "Tidal")
        viva.tick()
        viva.parar()
    assert escritas == []


def test_viva_integracao_some_no_bloco_sem_permanente(tmp_path, monkeypatch):
    albums, tracks = _tres_albuns(tmp_path)
    (tmp_path / "b.flac").unlink()
    (tmp_path / "c.flac").unlink()
    liberar = asyncio.Event()
    api = ApiFalsa(albums[:1], tracks[:1], eventos={901: liberar})
    eventos = []
    saida = Coletor(eventos=eventos, nome="stdout")
    erros = Coletor(tty=True, eventos=eventos, nome="stderr")
    monkeypatch.setattr(sys, "stdout", saida)
    monkeypatch.setattr(sys, "stderr", erros)
    monkeypatch.setattr(tags_cmd_mod, "_LIMIAR_VIVA_TAGS_S", 0.05)
    ui.configure(quiet=False, verbose=False, color=False, largura=40)

    async def rodar():
        tarefa = asyncio.ensure_future(
            cmd_tags(
                _args(DIR=str(tmp_path), max_workers=1),
                directory=str(tmp_path),
                api=api,
                settings=TidalDLSettings(),
            )
        )
        await _esperar(lambda: "\n\r\033[K[*]" in erros.texto)
        assert "[01/01]" not in saida.texto  # viva antes do bloco
        liberar.set()
        return await tarefa

    assert asyncio.run(rodar()) == 0
    assert "[01/01]" in saida.texto and "Resumo" in saida.texto
    assert erros.texto.startswith("\n\r\033[K")  # linha própria
    assert erros.texto.endswith("\r\033[K")  # apagada, bloco no lugar dela
    combinado = "".join(texto for _, texto in eventos)
    viva = combinado.index("\n\r\033[K[*]")
    apagada = combinado.rindex("\r\033[K", viva)
    bloco = combinado.index("[01/01]", apagada)
    assert viva < apagada < bloco
    assert "[!]" not in erros.texto  # nenhuma linha permanente de demora
    for linha in saida.texto.splitlines():
        assert len(linha) <= 40 or "https://" in linha  # guia de 40 colunas


# ------------------------------------------------------- superfícies limpas
@pytest.mark.parametrize("superficie", ["quiet", "atalho", "json"])
def test_quiet_atalho_json_limpos(tmp_path, monkeypatch, capsys, superficie):
    albums, tracks = _tres_albuns(tmp_path)
    (tmp_path / "b.flac").unlink()
    (tmp_path / "c.flac").unlink()
    api = ApiFalsa(albums[:1], tracks[:1])
    extras = {}
    if superficie == "quiet":
        ui.configure(quiet=True, verbose=False, color=False, largura=80)
    elif superficie == "atalho":
        from tidal_dl.auxiliares import atalho

        monkeypatch.setattr(atalho, "_COLETA_PROFUNDIDADE", 1)
        ui.configure(quiet=False, verbose=False, color=False, largura=80)
    else:
        extras = {"progress_json": True}
        ui.configure(quiet=False, verbose=False, color=False, largura=80)
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), **extras),
            directory=str(tmp_path),
            api=api,
            settings=TidalDLSettings(),
        )
    )
    assert rc == 0
    capturado = capsys.readouterr()
    assert capturado.out == "" and capturado.err == ""
    assert ler_tags(str(tmp_path / "a.flac"))["GENRE"] == ["Rock"]  # processou igual


def test_progress_json_do_perfil_e_env_demora_nao_calam_tags(tmp_path, monkeypatch):
    """Devin #193: progress_json persistente e TIDAL_DL_DEMORA=json são
    do download/dos avisos de espera; a prévia do --dry-run aparece e
    a viva em texto não sai no stderr TTY nem passando do limiar."""
    _semear(flac_minimo(tmp_path / "a.flac"), 101, 901)
    monkeypatch.setenv("TIDAL_DL_DEMORA", "json")
    liberar = asyncio.Event()
    api = ApiFalsa([_album(901)], [_track(101, 901)], eventos={901: liberar})
    saida, erros = Coletor(), Coletor(tty=True)
    monkeypatch.setattr(sys, "stdout", saida)
    monkeypatch.setattr(sys, "stderr", erros)
    monkeypatch.setattr(tags_cmd_mod, "_LIMIAR_VIVA_TAGS_S", 0.05)
    ui.configure(quiet=False, verbose=False, color=False, largura=80)

    async def rodar():
        tarefa = asyncio.ensure_future(
            cmd_tags(
                _args(DIR=str(tmp_path), dry_run=True),
                directory=str(tmp_path),
                api=api,
                settings=TidalDLSettings(progress_json=True),
            )
        )
        await asyncio.sleep(0.2)  # bem além do limiar da viva
        assert erros.texto == ""  # sem aviso de espera em texto
        liberar.set()
        return await tarefa

    assert asyncio.run(rodar()) == 0
    assert "[01/01]" in saida.texto and "Seriam atualizados" in saida.texto


def test_ctrl_c_mantem_blocos_e_nao_resume(tmp_path, capsys):
    albums, tracks = _tres_albuns(tmp_path)
    (tmp_path / "c.flac").unlink()
    api = ApiFalsa(albums[:2], tracks[:2], falhar_albuns={902})
    ui.configure(quiet=False, verbose=False, color=False, largura=80)
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), max_workers=1),
            directory=str(tmp_path),
            api=api,
            settings=TidalDLSettings(),
        )
    )
    assert rc == 130
    out = capsys.readouterr().out
    assert "[01/02]" in out  # bloco concluído já estava na tela
    assert "Interrompido" in out
    assert "Resumo" not in out


# ------------------------------------------------------------- atenção/resumo
def test_atencao_amarela_sem_id_e_capa_nao_achada(tmp_path, capsys):
    album, track = _album(901), _track(101, 901)
    _semear(flac_minimo(tmp_path / "a.flac"), 101, 901)
    solto = flac_minimo(tmp_path / "z.flac")
    gravar_tags(solto, {"TITLE": "Solta", "ARTIST": "X"}, opcoes=SEM_QUEBRA)

    async def sem_capa(album_, track_):
        return None, None, "nenhum candidato passou pelos filtros", "not_found"

    ui.configure(quiet=False, verbose=False, color=True, largura=80)
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), tags_only=False, both=True),
            directory=str(tmp_path),
            api=ApiFalsa([album], [track]),
            settings=TidalDLSettings(),
            buscador_capa=sem_capa,
        )
    )
    assert rc == 0
    linhas = capsys.readouterr().out.splitlines()
    blocos = [linha for linha in linhas if "[0" in ANSI.sub("", linha) and "/02]" in linha]
    assert len(blocos) == 2
    # Os dois blocos (capa não achada e sem ID) abrem em amarelo.
    assert all(linha.startswith("\x1b[33m") for linha in blocos)


def test_cabecalho_respiro_accent_so_rotulo_e_resumo_sem_extras(tmp_path, capsys):
    album, track = _album(901), _track(101, 901)
    _semear(flac_minimo(tmp_path / "a.flac"), 101, 901)
    ui.configure(quiet=False, verbose=False, color=True, largura=80)
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path)),
            directory=str(tmp_path),
            api=ApiFalsa([album], [track]),
            settings=TidalDLSettings(),
        )
    )
    assert rc == 0
    bruto = capsys.readouterr().out
    out = ANSI.sub("", bruto)
    assert out.startswith("\n╭─ TAGS RETROATIVAS ")  # respiro antes
    assert "╯\n\n Legenda das cores:" in out  # e um depois do painel
    # Accent só no rótulo do cabeçalho; o valor sai na cor padrão.
    accent = ui.padrao.accent.escape
    assert f"{accent}Pasta raiz" in bruto
    linha_pasta = next(linha for linha in bruto.splitlines() if "Pasta raiz" in linha)
    assert linha_pasta.index("\x1b[0m") < linha_pasta.index(":")  # valor sem accent
    for extra in (
        "Álbuns",
        "Pela API",
        "Só normalização",
        "Gênero posto",
        "Campos mais",
        "Capas\n",
        "Letras",
    ):
        assert extra not in out
    assert "Arquivos analisados" in out and "Sem ID do Tidal" in out and "Erros" in out


def test_viva_tags_largura_ao_vivo_ao_girar():
    relogio = [100.0]
    largura = [80]
    escritas = []
    viva = _VivaTags(
        escrever=escritas.append,
        tty=True,
        largura=lambda: largura[0],
        relogio=lambda: relogio[0],
    )
    viva.etapa("item-1", "Capa", "Apple Music Servico Bem Longo", 30.0)
    relogio[0] = 106.0
    viva.tick()
    largura[0] = 40  # girou/dividiu a janela no a-Shell
    relogio[0] = 107.0
    viva.tick()
    linha = ANSI.sub("", escritas[-1]).removeprefix("\r\033[K")
    assert len(linha) <= 39  # redesenha no lugar, sem quebrar/duplicar
    assert viva.registrar_bloco() is True
    assert viva.registrar_bloco() is False
