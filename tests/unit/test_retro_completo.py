"""Retroativos completos: tags/lyrics pela API + proxy na cascata.

Sem rede real: API do Tidal falsa (mesmos métodos do cliente existente),
arquivos FLAC mínimos reais e engine de letras dublê quando preciso.
"""

import asyncio
import json
import struct
from types import SimpleNamespace

from tidal_dl.lyrics_cmd import cmd_lyrics
from tidal_dl.metadata import vocabulario_tidal
from tidal_dl.models import Album, Artist, Track
from tidal_dl.settings import TidalDLSettings
from tidal_dl.tags_cmd import cmd_tags, extrair_ids
from ultra_core.tags import gravar_tags, ler_tags

from tidal_dl import lyrics as ly
from tidal_dl import lyrics_cmd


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


def _album():
    return Album(
        id=999,
        title="Álbum Novo",
        artist=Artist(7, "Artista"),
        artists=[Artist(7, "Artista")],
        release_date="2024-05-01",
        number_of_tracks=10,
        number_of_volumes=1,
        upc="123456789012",
        copyright="© 2024 Selo",
        label="Selo",
        url="https://tidal.com/album/999",
    )


def _track(track_id=123):
    return Track(
        id=track_id,
        title="Faixa Nova",
        artist=Artist(7, "Artista"),
        artists=[Artist(7, "Artista"), Artist(8, "Convidado")],
        album_id=999,
        track_number=3,
        volume_number=1,
        duration=200,
        isrc="BRXXX2400001",
        url=f"https://tidal.com/track/{track_id}",
    )


class ApiFalsa:
    """Cliente Tidal dublê: só os métodos que os retroativos usam."""

    def __init__(self, delay=0.0):
        self.delay = delay
        self.chamadas = []
        self.ativas = 0
        self.max_ativas = 0

    async def _entra(self, nome, ident):
        self.chamadas.append((nome, ident))
        self.ativas += 1
        self.max_ativas = max(self.max_ativas, self.ativas)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
        finally:
            self.ativas -= 1

    async def get_track(self, track_id):
        await self._entra("track", track_id)
        return _track(int(track_id))

    async def get_album(self, album_id):
        await self._entra("album", album_id)
        return _album()

    async def get_album_tracks(self, album_id):
        await self._entra("album_tracks", album_id)
        return [_track(123)]

    async def get_lyrics(self, track_id):
        await self._entra("lyrics", track_id)
        return {"lyrics": "letra do tidal", "subtitles": "[00:01.00] letra do tidal"}


def _args(**kwargs):
    base = dict(
        DIR=None,
        dry_run=False,
        limit=None,
        max_workers=1,
        both=True,
        resume=False,
        incremental=False,
        no_undo=False,
        undo=None,
        undo_list=False,
        undo_force=False,
        offline=False,
        force=False,
        lyrics_providers=None,
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


def _semear(path, **extra):
    tags = {
        "TITLE": "Título Velho",
        "ARTIST": "Artista",
        "ALBUM": "Álbum Velho",
        "TIDALTRACKID": "123",
        "QOBUZTRACKID": "555",
        "LYRICS": "[00:01.00] letra guardada",
        "COMMENT": "Fonte: Tidal\nQualidade: FLAC 16-bit / 44.1 kHz / Estéreo\n"
        "Faixa Tidal: https://tidal.com/track/123",
    }
    tags.update(extra)
    gravar_tags(path, tags, vocabulario=vocabulario_tidal())
    return path


def test_extrair_ids_de_id_link_e_comment():
    assert extrair_ids({"TIDALTRACKID": ["42"]}) == (42, None)
    assert extrair_ids(
        {
            "TIDAL_TRACK_URL": ["https://tidal.com/browse/track/43"],
            "COMMENT": ["Álbum Tidal: https://tidal.com/album/44"],
        }
    ) == (43, 44)
    assert extrair_ids({"TITLE": ["x"]}) == (None, None)


def test_tags_retagueia_pela_api_preservando_o_resto(tmp_path, capsys):
    path = _semear(flac_minimo(tmp_path / "a.flac"))
    api = ApiFalsa()
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path)),
            directory=str(tmp_path),
            api=api,
            settings=TidalDLSettings(multi_value_tags=True),
            journal_base=str(tmp_path / "cfg"),
        )
    )
    assert rc == 0
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas["TITLE"] == ["Faixa Nova"]
    assert lidas["ARTIST"] == ["Artista", "Convidado"]  # multivalorado
    assert lidas["ALBUM"] == ["Álbum Novo"] and lidas["DATE"] == ["2024-05-01"]
    assert lidas["ISRC"] == ["BRXXX2400001"] and lidas["LABEL"] == ["Selo"]
    assert lidas["TIDALALBUMID"] == ["999"]
    assert lidas["TIDAL_TRACK_URL"] == ["https://tidal.com/track/123"]
    assert lidas["TIDAL_ALBUM_URL"] == ["https://tidal.com/album/999"]
    # Preservados: vocabulário alheio, letra e COMMENT (qualidade entregue).
    assert lidas["QOBUZTRACKID"] == ["555"]
    assert lidas["LYRICS"] == ["[00:01.00] letra guardada"]
    assert "Qualidade: FLAC 16-bit" in lidas["COMMENT"][0]
    out = capsys.readouterr().out
    assert "• Pela API" not in out and "TITLE:" in out  # resumo sem o extra API


def test_tags_so_com_album_casa_numero_e_sem_id_normaliza(tmp_path, capsys):
    so_album = flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        so_album,
        {"TITLE": "Velho", "ARTIST": "Artista", "TRACKNUMBER": "3", "TIDALALBUMID": "999"},
        vocabulario=vocabulario_tidal(),
    )
    sem_id = flac_minimo(tmp_path / "b.flac")
    gravar_tags(sem_id, {"TITLE": "Solto", "ARTIST": "A, B"})
    api = ApiFalsa()
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path)),
            directory=str(tmp_path),
            api=api,
            settings=TidalDLSettings(multi_value_tags=True),
            journal_base=str(tmp_path / "cfg"),
        )
    )
    assert rc == 0
    assert ler_tags(so_album)["TITLE"] == ["Faixa Nova"]
    assert ler_tags(sem_id)["ARTIST"] == ["A", "B"]  # normalização local
    assert ("album_tracks", 999) in api.chamadas
    assert "Sem ID do Tidal" in capsys.readouterr().out


def test_tags_resume_incremental_e_undo(tmp_path, capsys):
    path = _semear(flac_minimo(tmp_path / "a.flac"))
    cfg = str(tmp_path / "cfg")
    api = ApiFalsa()
    assert (
        asyncio.run(cmd_tags(_args(DIR=str(tmp_path)), directory=str(tmp_path), api=api, journal_base=cfg))
        == 0
    )
    chamadas = len(api.chamadas)
    # Incremental: arquivo igual desde a última execução é pulado.
    assert (
        asyncio.run(
            cmd_tags(
                _args(DIR=str(tmp_path), incremental=True), directory=str(tmp_path), api=api, journal_base=cfg
            )
        )
        == 0
    )
    assert len(api.chamadas) == chamadas
    assert "pulados" in capsys.readouterr().out
    # Resume com falha registrada refaz só o pendente.
    progresso_path = tmp_path / "cfg" / "tags_progress.json"
    dados = json.loads(progresso_path.read_text(encoding="utf-8"))
    entrada = next(iter(dados["roots"].values()))
    entrada["complete"] = False
    for item in entrada["files"].values():
        item["status"] = "falha"
    progresso_path.write_text(json.dumps(dados), encoding="utf-8")
    assert (
        asyncio.run(
            cmd_tags(
                _args(DIR=str(tmp_path), resume=True), directory=str(tmp_path), api=api, journal_base=cfg
            )
        )
        == 0
    )
    assert len(api.chamadas) > chamadas
    # Undo lista e restaura o título velho.
    assert (
        asyncio.run(
            cmd_tags(_args(DIR=str(tmp_path), undo_list=True), directory=str(tmp_path), journal_base=cfg)
        )
        == 0
    )
    assert "arquivo(s)" in capsys.readouterr().out
    assert (
        asyncio.run(
            cmd_tags(_args(DIR=str(tmp_path), undo="last"), directory=str(tmp_path), journal_base=cfg)
        )
        == 0
    )
    assert ler_tags(path)["TITLE"] == ["Título Velho"]


def test_tags_undo_recusa_alterado_sem_force(tmp_path):
    path = _semear(flac_minimo(tmp_path / "a.flac"))
    cfg = str(tmp_path / "cfg")
    assert (
        asyncio.run(
            cmd_tags(_args(DIR=str(tmp_path)), directory=str(tmp_path), api=ApiFalsa(), journal_base=cfg)
        )
        == 0
    )
    gravar_tags(path, {"TITLE": "Mexido Depois"})
    assert (
        asyncio.run(
            cmd_tags(_args(DIR=str(tmp_path), undo="last"), directory=str(tmp_path), journal_base=cfg)
        )
        == 0
    )
    assert ler_tags(path)["TITLE"] == ["Mexido Depois"]  # recusou
    assert (
        asyncio.run(
            cmd_tags(
                _args(DIR=str(tmp_path), undo="last", undo_force=True),
                directory=str(tmp_path),
                journal_base=cfg,
            )
        )
        == 0
    )
    assert ler_tags(path)["TITLE"] == ["Título Velho"]


def test_tags_workers_paralelos_com_teto_3(tmp_path):
    for i in range(6):
        _semear(flac_minimo(tmp_path / f"{i}.flac"), TIDALTRACKID=str(100 + i))
    api = ApiFalsa(delay=0.05)
    rc = asyncio.run(
        cmd_tags(
            _args(DIR=str(tmp_path), max_workers=99),
            directory=str(tmp_path),
            api=api,
            journal_base=str(tmp_path / "cfg"),
        )
    )
    assert rc == 0
    assert 1 < api.max_ativas <= 3


class _BuscadorFalso:
    instancias: list["_BuscadorFalso"] = []

    def __init__(self, settings=None, http=None, **kwargs):
        self.settings = settings
        self.kwargs = kwargs
        self.buscas = []
        _BuscadorFalso.instancias.append(self)

    async def buscar(self, **kwargs):
        self.buscas.append(kwargs)
        return ly.ResultadoLetra("letra plana", "[00:01.00] letra plana", "LRCLIB")

    def fechar(self):
        pass


def test_lyrics_respeita_config_provedor_e_api(tmp_path, monkeypatch):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        path,
        {
            "TITLE": "Faixa",
            "ARTIST": "Artista",
            "ALBUM": "Álbum",
            "TIDALTRACKID": "123",
            "ISRC": "BRXXX2400001",
        },
        vocabulario=vocabulario_tidal(),
    )
    monkeypatch.setattr(lyrics_cmd.lyrics, "BuscadorLetras", _BuscadorFalso)
    _BuscadorFalso.instancias.clear()
    settings = TidalDLSettings(
        lyrics_providers="lrclib", lyrics_translation_lang="es", max_workers=1, lyrics_location="ambos"
    )
    api = ApiFalsa()
    rc = asyncio.run(
        cmd_lyrics(
            _args(DIR=str(tmp_path)),
            directory=str(tmp_path),
            settings=settings,
            api=api,
            journal_base=str(tmp_path / "cfg"),
            http=object(),
        )
    )
    assert rc == 0
    buscador = _BuscadorFalso.instancias[0]
    assert buscador.settings.lyrics_providers == "lrclib"
    assert buscador.settings.lyrics_translation_lang == "es"
    assert ("lyrics", 123) in api.chamadas  # Tidal primeiro, pelo ID gravado
    assert buscador.buscas[0]["resposta_tidal"]["lyrics"] == "letra do tidal"
    assert buscador.buscas[0]["isrc"] == "BRXXX2400001"
    lidas = ler_tags(path)
    assert lidas["LYRICS"] == ["[00:01.00] letra plana"]
    # .lrc do lote 1: cabeçalho [by:]/[la:] e marca normalizada.
    assert (tmp_path / "a.lrc").read_text(encoding="utf-8") == (
        "[by:LRCLIB]\n[la:unknown]\n[00:01.000]letra plana\n"
    )
    # --provedor vence o config.ini.
    _BuscadorFalso.instancias.clear()
    assert (
        asyncio.run(
            cmd_lyrics(
                _args(DIR=str(tmp_path), force=True, lyrics_providers=["musixmatch,lrclib"]),
                directory=str(tmp_path),
                settings=settings,
                api=api,
                journal_base=str(tmp_path / "cfg"),
                http=object(),
            )
        )
        == 0
    )
    assert _BuscadorFalso.instancias[0].settings.lyrics_providers == "musixmatch,lrclib"
    assert settings.lyrics_providers == "lrclib"  # original intacto


def test_lyrics_undo_e_incremental(tmp_path, monkeypatch):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(path, {"TITLE": "Faixa", "ARTIST": "Artista"})
    monkeypatch.setattr(lyrics_cmd.lyrics, "BuscadorLetras", _BuscadorFalso)
    _BuscadorFalso.instancias.clear()
    cfg = str(tmp_path / "cfg")
    assert (
        asyncio.run(
            cmd_lyrics(
                _args(DIR=str(tmp_path)),
                directory=str(tmp_path),
                settings=TidalDLSettings(max_workers=1),
                journal_base=cfg,
                http=object(),
            )
        )
        == 0
    )
    assert ler_tags(path)["LYRICS"]
    # Incremental pula o já feito (nenhuma busca nova).
    assert (
        asyncio.run(
            cmd_lyrics(
                _args(DIR=str(tmp_path), incremental=True),
                directory=str(tmp_path),
                settings=TidalDLSettings(max_workers=1),
                journal_base=cfg,
                http=object(),
            )
        )
        == 0
    )
    assert _BuscadorFalso.instancias[-1].buscas == []
    # Undo tira a letra embutida e o .lrc.
    assert (
        asyncio.run(
            cmd_lyrics(
                _args(DIR=str(tmp_path), undo="last"),
                directory=str(tmp_path),
                journal_base=cfg,
                http=object(),
            )
        )
        == 0
    )
    assert not ler_tags(path).get("LYRICS")
    assert not (tmp_path / "a.lrc").exists()


def test_proxy_chega_a_engine_da_cascata(monkeypatch):
    for var in ("TIDAL_DL_PROXY", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    capturado = {}

    class EngineFalsa:
        def buscar(self, *args):
            return None

        def close(self):
            pass

    def criar_engine(settings=None, session=None):
        capturado["settings"] = settings
        capturado["session"] = session
        return EngineFalsa()

    monkeypatch.setattr(ly, "_criar_engine", criar_engine)
    settings = TidalDLSettings(
        proxy="http://proxyhost:3128", lyrics_providers="lrclib", lyrics_translation_lang="es"
    )
    buscador = ly.BuscadorLetras(settings=settings)
    asyncio.run(buscador.buscar(resposta_tidal={"lyrics": "plana"}, artist="A", title="T"))
    sessao = capturado["session"]
    assert sessao is not None
    transportes = list(sessao._mounts.values())
    assert any(
        getattr(t._pool, "_proxy_url", None) is not None and b"proxyhost" in bytes(t._pool._proxy_url.host)
        for t in transportes
    )
    buscador.fechar()
    # Sem proxy: sessão padrão do núcleo (None injetado).
    capturado.clear()
    buscador = ly.BuscadorLetras(settings=TidalDLSettings())
    asyncio.run(buscador.buscar(resposta_tidal={"lyrics": "plana"}, artist="A", title="T"))
    assert capturado["session"] is None
    buscador.fechar()
