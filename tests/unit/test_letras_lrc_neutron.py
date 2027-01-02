"""LRC linha por linha p/ o Neutron (padrão lrc+embutida, sem word-sync).

Principal é a intercalada original/tradução no mesmo timestamp;
campo separado, TTML e sidecar são fontes/destinos adicionais, nunca
substituto da principal. Existente monolíngue sobe p/ bilíngue,
``--force`` converte timestamps diferentes e sincronização por
palavra/letra só fica com ``lyrics_word_sync=true`` explícito.
"""

import asyncio
import struct
from types import SimpleNamespace

import pytest
from ultra_core.letras.ttml import LetraEstruturada, LinhaLetra, PalavraLetra, letra_de_lrcs
from ultra_core.tags import gravar_tags, ler_tags

from tidal_dl.configuracao.settings import TidalDLSettings
from tidal_dl.letras import lyrics as ly
from tidal_dl.letras.lyrics_cmd import cmd_lyrics
from tidal_dl.tags.metadata import vocabulario_tidal
from tidal_dl.tags.tags_cmd import processar_arquivo

pytestmark = pytest.mark.unit

MONO = "[00:01.00]hello\n[00:02.00]world"
CAMPO = "[00:01.00]olá\n[00:02.00]mundo"
INTERCALADA = "[00:01.000]hello\n[00:01.000]olá\n[00:02.000]world\n[00:02.000]mundo"
COM_PALAVRA = "[00:01.00]<00:01.00>hel<00:01.20>lo\n[00:02.00]<00:02.00>world"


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


class _BuscadorFalso:
    resultado = ly.ResultadoLetra()
    chamadas = 0

    def __init__(self, settings=None, http=None, **_kwargs):
        self.settings = settings

    async def buscar(self, **_kwargs):
        _BuscadorFalso.chamadas += 1
        return _BuscadorFalso.resultado

    def fechar(self):
        pass


def _rodar(tmp_path, monkeypatch, *, existentes=None, force=False, settings=None, sidecar=None):
    path = _flac(tmp_path / "a.flac")
    tags = {"TITLE": "Faixa", "ARTIST": "Artista", "ALBUM": "Álbum", "ALBUMARTIST": "Artista"}
    tags.update(existentes or {})
    gravar_tags(path, tags, vocabulario=vocabulario_tidal())
    _semear_cru(path, existentes or {})
    if sidecar is not None:
        (tmp_path / "a.lrc").write_text(sidecar, encoding="utf-8")
    _BuscadorFalso.chamadas = 0
    monkeypatch.setattr("tidal_dl.letras.lyrics_cmd.lyrics.BuscadorLetras", _BuscadorFalso)
    args = SimpleNamespace(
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
        force=force,
        lyrics_providers=None,
    )
    rc = asyncio.run(
        cmd_lyrics(
            args,
            directory=str(tmp_path),
            settings=settings or TidalDLSettings(max_workers=1),
            journal_base=str(tmp_path / "cfg"),
            http=object(),
        )
    )
    return rc, path


def _principal(path):
    return (ler_tags(path, vocabulario_tidal()).get("LYRICS") or [""])[0]


def test_candidata_campo_separado_vira_principal_intercalada_sem_word_sync():
    estruturada = letra_de_lrcs(MONO, CAMPO, idioma_original="en", idioma_traducao="pt")
    resultado = ly._completar_resultado(
        ly.ResultadoLetra("hello\nworld", COM_PALAVRA, "LrcRed", language="en+pt", bilingual=True),
        estruturada,
    )
    assert resultado.lrc == INTERCALADA
    assert resultado.plain == "hello\nolá\nworld\nmundo"
    assert resultado.campo_traducao == "LYRICS-PT"
    assert "<00:" not in resultado.lrc


def test_word_sync_explicito_preserva_palavras_intercaladas():
    estruturada = LetraEstruturada(
        linhas=(
            LinhaLetra(
                texto="hello",
                inicio_ms=1000,
                traducao="olá",
                palavras=(PalavraLetra("hel", 1000), PalavraLetra("lo", 1200)),
            ),
        ),
        idioma_original="en",
        idioma_traducao="pt",
    )
    resultado = ly._completar_resultado(
        ly.ResultadoLetra("hello", MONO, "LrcRed", language="en+pt", bilingual=True),
        estruturada,
        word_sync=True,
    )
    assert "<00:01.000>hel<00:01.200>lo" in resultado.lrc
    assert "[00:01.000]olá" in resultado.lrc


def test_existente_campo_exato_converte_local_sem_busca(tmp_path, monkeypatch):
    _BuscadorFalso.resultado = ly.ResultadoLetra()
    rc, path = _rodar(
        tmp_path,
        monkeypatch,
        existentes={
            "LYRICS": MONO,
            "LYRICS-PT": CAMPO,
            "LYRICS_SOURCE": "LrcRed",
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
    )
    assert rc == 0
    assert _principal(path) == INTERCALADA
    assert _BuscadorFalso.chamadas == 0
    tags = ler_tags(path, vocabulario_tidal())
    assert tags["LYRICS-PT"] and "LrcRed" in tags["COMMENT"][0]


def test_force_campo_timestamps_diferentes_pareia_por_ordem(tmp_path, monkeypatch):
    _BuscadorFalso.resultado = ly.ResultadoLetra()
    rc, path = _rodar(
        tmp_path,
        monkeypatch,
        force=True,
        existentes={
            "LYRICS": MONO,
            "LYRICS-PT": "[00:01.50]olá\n[00:02.50]mundo",
            "LYRICS_SOURCE": "LrcRed",
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
    )
    assert rc == 0
    assert _principal(path) == INTERCALADA


def test_existente_monolingue_sobe_bilingue_sem_force(tmp_path, monkeypatch):
    _BuscadorFalso.resultado = ly._completar_resultado(
        ly.ResultadoLetra("hello", INTERCALADA, "LrcRed", language="en+pt", bilingual=True)
    )
    rc, path = _rodar(
        tmp_path,
        monkeypatch,
        existentes={"LYRICS": MONO, "LYRICS_SOURCE": "Tidal", "LYRICS_LANG": "en"},
    )
    assert rc == 0
    assert _principal(path) == INTERCALADA
    assert _BuscadorFalso.chamadas == 1


def test_ttml_existente_completa_principal_e_preserva_ttml(tmp_path, monkeypatch):
    estruturada = letra_de_lrcs(MONO, CAMPO, idioma_original="en", idioma_traducao="pt")
    resultado = ly._completar_resultado(
        ly.ResultadoLetra("hello", MONO, "LrcRed", language="en+pt", bilingual=True), estruturada
    )
    _BuscadorFalso.resultado = ly.ResultadoLetra()
    rc, path = _rodar(
        tmp_path,
        monkeypatch,
        existentes={
            "LYRICS": MONO,
            "LYRICS_TTML": resultado.ttml,
            "LYRICS_SOURCE": "LrcRed",
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
    )
    assert rc == 0
    assert _principal(path) == INTERCALADA
    assert ler_tags(path, vocabulario_tidal())["LYRICS_TTML"][0].strip() == resultado.ttml.strip()


def test_formato_ttml_explicito_nao_converte_principal(tmp_path, monkeypatch):
    estruturada = letra_de_lrcs(MONO, CAMPO, idioma_original="en", idioma_traducao="pt")
    resultado = ly._completar_resultado(
        ly.ResultadoLetra("hello", MONO, "LrcRed", language="en+pt", bilingual=True), estruturada
    )
    _BuscadorFalso.resultado = ly.ResultadoLetra()
    rc, path = _rodar(
        tmp_path,
        monkeypatch,
        settings=TidalDLSettings(max_workers=1, lyrics_format="ttml", lyrics_location="embutida"),
        existentes={
            "LYRICS": MONO,
            "LYRICS_TTML": resultado.ttml,
            "LYRICS_SOURCE": "LrcRed",
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
    )
    assert rc == 0
    assert _principal(path) == MONO
    assert ler_tags(path, vocabulario_tidal())["LYRICS_TTML"][0].strip() == resultado.ttml.strip()


def test_sidecar_bilingue_completa_principal_sem_apagar_sidecar(tmp_path, monkeypatch):
    sidecar = "[by:LrcRed]\n[la:en+pt]\n" + INTERCALADA + "\n"
    _BuscadorFalso.resultado = ly.ResultadoLetra()
    rc, path = _rodar(
        tmp_path,
        monkeypatch,
        existentes={"LYRICS": MONO, "LYRICS_SOURCE": "Tidal", "LYRICS_LANG": "en"},
        sidecar=sidecar,
    )
    assert rc == 0
    assert _principal(path) == INTERCALADA
    assert (tmp_path / "a.lrc").read_text(encoding="utf-8") == sidecar


def test_principal_bilingue_completa_sidecar_monolingue(tmp_path, monkeypatch):
    _BuscadorFalso.resultado = ly.ResultadoLetra()
    rc, path = _rodar(
        tmp_path,
        monkeypatch,
        settings=TidalDLSettings(max_workers=1, lyrics_format="lrc", lyrics_location="ambos"),
        existentes={
            "LYRICS": INTERCALADA,
            "LYRICS-PT": CAMPO,
            "LYRICS_SOURCE": "LrcRed",
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
        sidecar="[by:Tidal]\n[la:en]\n" + MONO + "\n",
    )
    assert rc == 0
    conteudo = (tmp_path / "a.lrc").read_text(encoding="utf-8")
    assert "olá" in conteudo and "mundo" in conteudo


def test_force_preserva_sidecar_bilingue_intercalado_sem_cabecalho_la(tmp_path, monkeypatch):
    sidecar = "[by:LRCLIB]\n[00:01.000]hello\n[00:01.000]bonjour\n[00:02.000]world\n[00:02.000]monde\n"
    _BuscadorFalso.resultado = ly.ResultadoLetra()
    rc, _path = _rodar(
        tmp_path,
        monkeypatch,
        force=True,
        settings=TidalDLSettings(lyrics_format="lrc", lyrics_location="arquivo"),
        existentes={
            "LYRICS": INTERCALADA,
            "LYRICS_SOURCE": "Tidal",
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
        sidecar=sidecar,
    )

    assert rc == 0
    assert (tmp_path / "a.lrc").read_text(encoding="utf-8") == sidecar


def test_offset_negativo_nao_inventa_bilingue_nem_bloqueia_refresh(tmp_path, monkeypatch):
    sidecar = (
        "[by:Tidal]\n[la:en]\n[offset:-2250]\n"
        "[00:01.000]primeira linha\n[00:02.000]segunda linha\n[00:04.000]terceira linha\n"
    )
    _BuscadorFalso.resultado = ly.ResultadoLetra("linha atualizada", "[00:01.00]linha atualizada", "Tidal")
    rc, _path = _rodar(
        tmp_path,
        monkeypatch,
        force=True,
        settings=TidalDLSettings(lyrics_format="lrc", lyrics_location="arquivo"),
        sidecar=sidecar,
    )

    assert rc == 0
    conteudo = (tmp_path / "a.lrc").read_text(encoding="utf-8")
    assert "linha atualizada" in conteudo
    assert "primeira linha" not in conteudo


def test_word_sync_existente_sai_no_padrao_e_fica_no_explicito(tmp_path, monkeypatch):
    _BuscadorFalso.resultado = ly.ResultadoLetra()
    existentes = {
        "LYRICS": COM_PALAVRA,
        "LYRICS_SOURCE": "Tidal",
        "LYRICS_LANG": "pt",
    }
    rc, path = _rodar(tmp_path, monkeypatch, existentes=existentes)
    assert rc == 0
    assert _principal(path) == "[00:01.00]hello\n[00:02.00]world"

    outro = tmp_path / "outro"
    outro.mkdir()
    rc, path = _rodar(
        outro,
        monkeypatch,
        existentes=existentes,
        settings=TidalDLSettings(max_workers=1, lyrics_word_sync=True),
    )
    assert rc == 0
    assert _principal(path) == COM_PALAVRA


def test_tags_retroativo_converte_campo_e_completa_sidecar(tmp_path):
    path = _flac(tmp_path / "a.flac")
    gravar_tags(
        path,
        {
            "TITLE": "Faixa",
            "ARTIST": "Artista",
            "ALBUM": "Álbum",
            "LYRICS": MONO,
            "LYRICS-PT": CAMPO,
            "LYRICS_SOURCE": "LrcRed",
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
        vocabulario=vocabulario_tidal(),
    )
    (tmp_path / "a.lrc").write_text("[by:Tidal]\n[la:en]\n" + MONO + "\n", encoding="utf-8")
    settings = TidalDLSettings(lyrics_format="lrc", lyrics_location="ambos")
    seco = processar_arquivo(path, dry_run=True, settings=settings)
    assert seco.gravado and any("LYRICS" in mudanca for mudanca in seco.mudancas)
    assert _principal(path) == MONO
    real = processar_arquivo(path, dry_run=False, settings=settings)
    assert real.gravado
    assert _principal(path) == INTERCALADA
    assert "olá" in (tmp_path / "a.lrc").read_text(encoding="utf-8")
    de_novo = processar_arquivo(path, dry_run=True, settings=settings)
    assert not any("LYRICS" in mudanca or ".lrc" in mudanca for mudanca in de_novo.mudancas)


def test_mp3_multi_uslt_sem_force_nao_converte(tmp_path, monkeypatch):
    """Devin #197: conversão não apaga USLT de outro idioma."""
    from mutagen.id3 import ID3, TXXX, USLT

    path = tmp_path / "a.mp3"
    tags = ID3()
    tags.add(USLT(encoding=3, lang="eng", desc="Manual", text=MONO))
    tags.add(USLT(encoding=3, lang="por", desc="Manual", text=CAMPO))
    tags.add(USLT(encoding=3, lang="spa", desc="Manual", text="[00:01.00]hola\n[00:02.00]mundo"))
    tags.add(TXXX(encoding=3, desc="LYRICS-PT", text=CAMPO))
    tags.add(TXXX(encoding=3, desc="LYRICS_LANG", text="en"))
    tags.add(TXXX(encoding=3, desc="LYRICS_SOURCE", text="Manual"))
    tags.save(str(path))
    _BuscadorFalso.resultado = ly.ResultadoLetra()
    _BuscadorFalso.chamadas = 0
    monkeypatch.setattr("tidal_dl.letras.lyrics_cmd.lyrics.BuscadorLetras", _BuscadorFalso)
    args = SimpleNamespace(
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
    )
    asyncio.run(
        cmd_lyrics(
            args,
            directory=str(tmp_path),
            settings=TidalDLSettings(max_workers=1),
            journal_base=str(tmp_path / "cfg"),
            http=object(),
        )
    )
    depois = ID3(str(path))
    textos = sorted(str(q.text) for q in depois.getall("USLT"))
    assert any("hola" in t for t in textos)
    assert any(t == MONO for t in textos)


def test_force_offset_preservado_na_conversao():
    """Devin #197: [offset:] entra nos tempos convertidos."""
    estruturada = ly.estruturada_de_existentes(
        "[offset:+750]\n[00:10.00]hello\n[00:20.00]world",
        campo="[00:11.00]olá\n[00:21.00]mundo",
        campo_nome="LYRICS-PT",
        idioma="en",
        forcar=True,
    )
    assert estruturada is not None
    assert [linha.inicio_ms for linha in estruturada.linhas] == [10750, 20750]
