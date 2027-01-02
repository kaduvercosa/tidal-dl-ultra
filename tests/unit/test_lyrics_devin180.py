"""Devin #180: tradução preservada, MP3 multi-USLT, timeout/undo,
UPC no cache e provedor inválido sem bloquear --refazer-pausas."""

import asyncio
import os
import struct
import time
from types import SimpleNamespace

from tidal_dl.metadata import vocabulario_tidal
from ultra_core.tags import gravar_tags, ler_tags

from tidal_dl import lyrics_cmd
from tidal_dl.configuracao.settings import TidalDLSettings
from tidal_dl.letras import lyrics as ly
from tidal_dl.letras.lyrics_cmd import cmd_lyrics, write_lyrics

SINCRONIZADA = ly.ResultadoLetra("verso novo", "[00:01.00] verso novo", "LrcRed", language="en")
BILINGUE_AUTO = ly.ResultadoLetra(
    "hello\nolá (google)",
    "[00:01.00] hello\n[00:01.00] olá (google)",
    "LrcRed",
    language="en+pt",
    bilingual=True,
    traducao_automatica=True,
)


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


class _BuscadorFalso:
    resultado = SINCRONIZADA
    chamadas = []
    atraso = 0.0

    def __init__(self, settings=None, http=None, **_kwargs):
        self.settings = settings

    async def buscar(self, **kwargs):
        _BuscadorFalso.chamadas.append(kwargs)
        if _BuscadorFalso.atraso:
            await asyncio.sleep(_BuscadorFalso.atraso)
        return _BuscadorFalso.resultado

    def fechar(self):
        pass


def _args(tmp_path, **kw):
    base = dict(
        DIR=str(tmp_path),
        dry_run=False,
        limit=None,
        max_workers=1,
        resume=False,
        incremental=False,
        no_undo=False,
        undo=None,
        undo_list=False,
        undo_force=False,
        force=False,
        lyrics_providers=None,
        refazer_pausas=False,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _semear_cru(path, tags):
    """Existente como veio de outro programa (mutagen cru).

    O ``gravar_tags`` do núcleo novo filtra na escrita o que não se
    grava mais (UNSYNCEDLYRICS novo, plana, word-sync no padrão, TTML
    sem tradução) -- semear "existente" por ele fazia o existente nem
    nascer. O estado prévio entra cru, como arquivo alheio.
    """
    if not tags:
        return
    from mutagen.flac import FLAC

    audio = FLAC(path)
    for chave, valor in tags.items():
        audio[chave] = valor if isinstance(valor, list) else [str(valor)]
    audio.save()


def _rodar(tmp_path, monkeypatch, *, existentes=None, settings=None, nome="a.flac", **kw):
    path = _flac(tmp_path / nome)
    tags = {
        "TITLE": "Faixa",
        "ARTIST": "Artista",
        "ALBUM": "Álbum",
        "ALBUMARTIST": "Artista",
        "ISRC": "BRXXX2600001",
        "UPC": "123456789012",
    }
    tags.update(existentes or {})
    gravar_tags(path, tags, vocabulario=vocabulario_tidal())
    _semear_cru(path, existentes or {})
    _BuscadorFalso.chamadas = []
    _BuscadorFalso.atraso = 0.0
    monkeypatch.setattr(lyrics_cmd.lyrics, "BuscadorLetras", _BuscadorFalso)
    rc = asyncio.run(
        cmd_lyrics(
            _args(tmp_path, **kw),
            directory=str(tmp_path),
            settings=settings or TidalDLSettings(max_workers=1),
            journal_base=str(tmp_path / "cfg"),
            http=object(),
        )
    )
    return rc, path


def test_bilingue_humana_plana_nao_sai_por_automatica(tmp_path, monkeypatch):
    _BuscadorFalso.resultado = BILINGUE_AUTO
    rc, path = _rodar(
        tmp_path,
        monkeypatch,
        existentes={
            "UNSYNCEDLYRICS": "hello\nolá",
            "LYRICS_BILINGUAL": "1",
            "LYRICS_SOURCE": "Musixmatch",
        },
    )
    assert rc == 0
    lidas = ler_tags(path, vocabulario_tidal())
    assert not lidas.get("LYRICS")
    assert lidas.get("UNSYNCEDLYRICS") == ["hello\nolá"]


def test_lrc_bilingue_plano_nao_sai_por_monolingue(tmp_path, monkeypatch):
    _BuscadorFalso.resultado = SINCRONIZADA
    settings = TidalDLSettings(max_workers=1, lyrics_format="lrc", lyrics_location="arquivo")
    # Sidecar bilíngue sem tempos; embutida fora da matriz.
    (tmp_path / "a.lrc").write_text("[la:en+pt]\nhello\nolá\n", encoding="utf-8")
    rc, _path = _rodar(tmp_path, monkeypatch, settings=settings)
    assert rc == 0
    assert (tmp_path / "a.lrc").read_text(encoding="utf-8") == "[la:en+pt]\nhello\nolá\n"


def test_ttml_bilingue_sem_tempos_nao_sai_por_monolingue(tmp_path, monkeypatch):
    _BuscadorFalso.resultado = ly.ResultadoLetra(
        "verso",
        "[00:01.00] verso",
        "LrcRed",
        language="en",
        ttml='<tt><head><ttm:translation type="subtitle"/></head>'
        '<body><p begin="00:00:01.000">verso</p></body></tt>',
    )
    settings = TidalDLSettings(max_workers=1, lyrics_format="ttml", lyrics_location="arquivo")
    original = '<tt><head><ttm:translation type="subtitle"/></head><body><p>hello</p><p>olá</p></body></tt>'
    (tmp_path / "a.ttml").write_text(original, encoding="utf-8")
    rc, _path = _rodar(tmp_path, monkeypatch, settings=settings)
    assert rc == 0
    assert (tmp_path / "a.ttml").read_text(encoding="utf-8") == original


def test_write_lyrics_mp3_preserva_uslt_outro_idioma(tmp_path):
    from mutagen.id3 import ID3, TIT2, USLT

    path = str(tmp_path / "a.mp3")
    tags = ID3()
    tags.add(TIT2(encoding=3, text="Faixa"))
    tags.add(USLT(encoding=3, lang="eng", desc="Manual", text="hello"))
    tags.add(USLT(encoding=3, lang="por", desc="Manual", text="olá"))
    tags.save(path)
    write_lyrics(path, "hello", "[00:01.00] hello", "LrcRed", "en")
    quadros = ID3(path).getall("USLT")
    textos = {(q.lang, str(q.text)) for q in quadros}
    assert ("por", "olá") in textos
    assert ("eng", "[00:01.00] hello") in textos


def test_cache_busca_separa_edicoes_por_upc(tmp_path, monkeypatch):
    _BuscadorFalso.resultado = SINCRONIZADA
    for nome, upc in (("a.flac", "111"), ("b.flac", "222")):
        path = _flac(tmp_path / nome)
        gravar_tags(
            path,
            {"TITLE": "Faixa", "ARTIST": "Artista", "ALBUM": "Álbum", "ISRC": "X1", "UPC": upc},
            vocabulario=vocabulario_tidal(),
        )
    _BuscadorFalso.chamadas = []
    monkeypatch.setattr(lyrics_cmd.lyrics, "BuscadorLetras", _BuscadorFalso)
    rc = asyncio.run(
        cmd_lyrics(
            _args(tmp_path),
            directory=str(tmp_path),
            settings=TidalDLSettings(max_workers=1),
            journal_base=str(tmp_path / "cfg"),
            http=object(),
        )
    )
    assert rc == 0
    assert sorted(c["upc"] for c in _BuscadorFalso.chamadas) == ["111", "222"]


def test_provedor_invalido_nao_bloqueia_refazer_pausas(tmp_path, monkeypatch, capsys):
    settings = TidalDLSettings(max_workers=1, lyrics_providers="lrclibb")
    rc, _path = _rodar(
        tmp_path,
        monkeypatch,
        existentes={"LYRICS": "[00:01.00] verso", "LYRICS_SOURCE": "Tidal"},
        settings=settings,
        refazer_pausas=True,
    )
    assert rc == 0
    assert "só Tidal (refazer pausas)" in " ".join(capsys.readouterr().out.split())


def test_provedor_invalido_modo_normal_usa_todos_com_aviso(tmp_path, monkeypatch, capsys):
    _BuscadorFalso.resultado = SINCRONIZADA
    settings = TidalDLSettings(max_workers=1, lyrics_providers="lrclibb")
    rc, path = _rodar(tmp_path, monkeypatch, settings=settings)
    assert rc == 0
    assert ler_tags(path, vocabulario_tidal()).get("LYRICS")
    assert "lyrics_providers inválido: usando todos" in " ".join(capsys.readouterr().out.split())


def test_timeout_na_busca_nada_grava(tmp_path, monkeypatch, capsys):
    _BuscadorFalso.resultado = SINCRONIZADA
    monkeypatch.setattr(lyrics_cmd, "_TIMEOUT_FAIXA_S", 0.05)
    path = _flac(tmp_path / "a.flac")
    gravar_tags(
        path,
        {"TITLE": "Faixa", "ARTIST": "Artista", "ALBUM": "Álbum"},
        vocabulario=vocabulario_tidal(),
    )
    _BuscadorFalso.chamadas = []
    _BuscadorFalso.atraso = 0.3
    monkeypatch.setattr(lyrics_cmd.lyrics, "BuscadorLetras", _BuscadorFalso)
    try:
        rc = asyncio.run(
            cmd_lyrics(
                _args(tmp_path),
                directory=str(tmp_path),
                settings=TidalDLSettings(max_workers=1),
                journal_base=str(tmp_path / "cfg"),
                http=object(),
            )
        )
    finally:
        _BuscadorFalso.atraso = 0.0
    assert rc == 1  # faixa com erro (timeout) sai com código 1
    assert not ler_tags(path, vocabulario_tidal()).get("LYRICS")
    assert "nada gravado nela" in " ".join(capsys.readouterr().out.split())


def test_timeout_durante_gravacao_registra_undo(tmp_path, monkeypatch):
    # Gravação lenta atravessa o prazo: termina e o diário registra
    # (undo possível), em vez de gravar sem registro.
    _BuscadorFalso.resultado = SINCRONIZADA
    monkeypatch.setattr(lyrics_cmd, "_TIMEOUT_FAIXA_S", 0.05)
    original = lyrics_cmd.write_lyrics

    def lenta(*args, **kwargs):
        time.sleep(0.2)
        return original(*args, **kwargs)

    monkeypatch.setattr(lyrics_cmd, "write_lyrics", lenta)
    rc, path = _rodar(tmp_path, monkeypatch)
    assert rc == 0
    assert ler_tags(path, vocabulario_tidal()).get("LYRICS")
    diarios = []
    for raiz, _dirs, nomes in os.walk(tmp_path / "cfg"):
        diarios += [os.path.join(raiz, n) for n in nomes if n.endswith(".jsonl")]
    assert diarios and any(os.path.getsize(d) > 0 for d in diarios)
