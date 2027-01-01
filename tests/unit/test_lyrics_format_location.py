"""lyrics_format x lyrics_location (desenho aprovado 2026-12-25).

Padrão lrc+embutida, TTML opcional sem deslocar a principal intercalada
(timestamps iguais, Neutron), legado lyrics_ttml -> ambos/ambos,
word-sync independente, inválido com erro claro e vazio nunca apaga.
"""

import asyncio
import struct
from types import SimpleNamespace

import mutagen.id3 as id3
import pytest
from ultra_core.tags import gravar_tags, ler_tags

from tidal_dl.cli.commands import build_parser
from tidal_dl.configuracao.settings import ConfigError, TidalDLSettings
from tidal_dl.letras import lyrics as ly
from tidal_dl.letras.lyrics_cmd import cmd_lyrics, read_audio_info, write_lyrics
from tidal_dl.tags.metadata import vocabulario_tidal
from tidal_dl.tags.tags_cmd import processar_arquivo

pytestmark = pytest.mark.unit

LRC_BILINGUE = "[00:01.000]hello\n[00:01.00] olá\n[00:02.00] world\n[00:02.00] mundo"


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


def _box(tipo, payload):
    return struct.pack(">I", 8 + len(payload)) + tipo + payload


def m4a_minimo(caminho):
    caminho.write_bytes(_box(b"ftyp", b"M4A \x00\x00\x00\x00M4A mp42") + _box(b"moov", b""))
    return str(caminho)


def mp3_minimo(caminho):
    id3.ID3().save(str(caminho))
    return str(caminho)


@pytest.mark.parametrize(
    ("formato", "local", "esperado"),
    [
        ("lrc", "embutida", (True, False, False, False)),
        ("lrc", "arquivo", (False, True, False, False)),
        ("lrc", "ambos", (True, True, False, False)),
        ("ttml", "embutida", (False, False, True, False)),
        ("ttml", "arquivo", (False, False, False, True)),
        ("ttml", "ambos", (False, False, True, True)),
        ("ambos", "embutida", (True, False, True, False)),
        ("ambos", "arquivo", (False, True, False, True)),
        ("ambos", "ambos", (True, True, True, True)),
    ],
)
def test_matriz_formato_local(formato, local, esperado):
    st = TidalDLSettings(lyrics_format=formato, lyrics_location=local)
    d = st.destinos_letra()
    assert (d.lrc_embutida, d.lrc_arquivo, d.ttml_embutida, d.ttml_arquivo) == esperado


def test_padrao_e_migracao_legada():
    st = TidalDLSettings()
    assert (st.lyrics_format, st.lyrics_location, st.embed_lyrics, st.save_lrc) == (
        "lrc",
        "embutida",
        True,
        False,
    )
    legado = TidalDLSettings(lyrics_ttml=True)
    assert (legado.lyrics_format, legado.lyrics_location) == ("ambos", "ambos")
    assert TidalDLSettings(save_lrc=True).lyrics_location == "ambos"
    assert TidalDLSettings(embed_lyrics=False).lyrics_location == "arquivo"
    assert TidalDLSettings(embed_lyrics=False, save_lrc=False).destinos_letra() is None


def test_invalido_erro_claro_e_word_sync_independente():
    with pytest.raises(ConfigError, match="lyrics_format inválido"):
        TidalDLSettings(lyrics_format="x")
    with pytest.raises(ConfigError, match="lyrics_location inválido"):
        TidalDLSettings(lyrics_location="x")
    st = TidalDLSettings(lyrics_format="ttml", lyrics_location="arquivo", lyrics_word_sync=True)
    opcoes = ly.opcoes_de_settings(st)
    assert opcoes.lyrics_word_sync is True
    assert (opcoes.lyrics_format, opcoes.lyrics_location) == ("ttml", "arquivo")


def test_flags_cli_e_apply_args():
    parser = build_parser()
    for comando in (["dl", "https://tidal.com/track/1"], ["lyrics"], ["tags"], ["watch"]):
        args = parser.parse_args([*comando, "--lyrics-format", "ambos", "--lyrics-location", "arquivo"])
        assert (args.lyrics_format, args.lyrics_location) == ("ambos", "arquivo")
    # Extras que o qobuz não tem no lyrics saem: --lyrics-ttml legado e
    # --lyrics-word-sync só valem no download/config, não aqui.
    with pytest.raises(SystemExit):
        parser.parse_args(["lyrics", "--lyrics-ttml"])
    with pytest.raises(SystemExit):
        parser.parse_args(["lyrics", "--lyrics-word-sync"])
    args = parser.parse_args(["dl", "https://tidal.com/track/1", "--lyrics-ttml", "--lyrics-word-sync"])
    st = TidalDLSettings()
    st.apply_args(args)
    assert (st.lyrics_format, st.lyrics_location, st.lyrics_word_sync) == ("ambos", "ambos", True)
    with pytest.raises(SystemExit):
        parser.parse_args(["lyrics", "--lyrics-format", "x"])


def test_resultado_bilingue_timestamps_iguais_ttml_e_campo():
    resultado = ly.ResultadoLetra(
        plain="hello\nolá", lrc=LRC_BILINGUE, source="LRCLIB", language="en+pt", bilingual=True
    )
    ly._completar_resultado(resultado)
    assert resultado.campo_traducao == "LYRICS-PT"
    assert "[00:01.000]olá" in resultado.texto_traducao
    assert "<tt" in resultado.ttml and "olá" in resultado.ttml
    # Principal intercalada canônica: mesmo timestamp original/tradução.
    assert resultado.lrc == "[00:01.000]hello\n[00:01.000]olá\n[00:02.000]world\n[00:02.000]mundo"


@pytest.mark.parametrize(
    "criador,nome", [(flac_minimo, "a.flac"), (m4a_minimo, "a.m4a"), (mp3_minimo, "a.mp3")]
)
def test_write_lyrics_ttml_campo_e_vazio_nao_apaga(tmp_path, criador, nome):
    path = criador(tmp_path / nome)
    resultado = ly.ResultadoLetra(
        plain="hello", lrc=LRC_BILINGUE, source="LRCLIB", language="en+pt", bilingual=True
    )
    ly._completar_resultado(resultado)
    write_lyrics(
        path,
        "hello",
        LRC_BILINGUE,
        "LRCLIB",
        "en+pt",
        True,
        ttml=resultado.ttml,
        campo_traducao=resultado.campo_traducao,
        texto_traducao=resultado.texto_traducao,
        ttml_arquivo=True,
        layout="separadas",
    )
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas["LYRICS_TTML"] and "olá" in lidas["LYRICS_TTML"][0]
    assert "olá" in lidas["LYRICS-PT"][0]
    assert "TTML embutido" in lidas["COMMENT"][0]
    assert "TTML arquivo" in lidas["COMMENT"][0]
    info = read_audio_info(path)
    assert info.ttml_text and info.campo_traducao == "LYRICS-PT"
    # Vazio nunca apaga: gravar só TTML novo preserva principal/campo.
    write_lyrics(path, "", "", "LRCLIB", "en+pt", True, ttml=resultado.ttml, gravar_principal=False)
    lidas2 = ler_tags(path, vocabulario_tidal())
    assert "hello" in lidas2["LYRICS"][0] and "olá" in lidas2["LYRICS-PT"][0]


class _BuscadorFalso:
    def __init__(self, settings=None, http=None, **kwargs):
        self.settings = settings

    async def buscar(self, **kwargs):
        resultado = ly.ResultadoLetra(
            plain="hello", lrc=LRC_BILINGUE, source="LRCLIB", language="en+pt", bilingual=True
        )
        return ly._completar_resultado(resultado)

    def fechar(self):
        pass


def _args(**extra):
    base = dict(
        DIR=None,
        force=False,
        dry_run=False,
        limit=None,
        max_workers=1,
        refazer_pausas=False,
        resume=False,
        incremental=False,
        no_undo=False,
        undo=False,
        undo_list=False,
        undo_force=False,
        lyrics_providers=None,
        lyrics_auto_translation=False,
        lyrics_format=None,
        lyrics_location=None,
        lyrics_ttml=False,
        lyrics_word_sync=False,
    )
    base.update(extra)
    return SimpleNamespace(**base)


def test_lyrics_retroativo_ambos_ambos_e_idempotente(tmp_path, monkeypatch):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        path,
        {"TITLE": "Faixa", "ARTIST": "Artista", "ALBUM": "Álbum"},
        vocabulario=vocabulario_tidal(),
    )
    monkeypatch.setattr("tidal_dl.letras.lyrics_cmd.lyrics.BuscadorLetras", _BuscadorFalso)
    settings = TidalDLSettings(lyrics_format="ambos", lyrics_location="ambos", max_workers=1)
    rc = asyncio.run(
        cmd_lyrics(
            _args(DIR=str(tmp_path)),
            directory=str(tmp_path),
            settings=settings,
            journal_base=str(tmp_path / "cfg"),
            http=object(),
        )
    )
    assert rc == 0
    assert (tmp_path / "a.lrc").is_file() and (tmp_path / "a.ttml").is_file()
    lidas = ler_tags(path, vocabulario_tidal())
    # Juntas (padrão): principal bilíngue sem campo duplicado.
    assert lidas["LYRICS_TTML"] and "LYRICS-PT" not in lidas
    assert "[00:01.000]olá" in lidas["LYRICS"][0]
    # Segunda execução: destinos completos, pula sem --force.
    rc = asyncio.run(
        cmd_lyrics(
            _args(DIR=str(tmp_path)),
            directory=str(tmp_path),
            settings=settings,
            journal_base=str(tmp_path / "cfg"),
            http=object(),
        )
    )
    assert rc == 0


def test_tags_retroativo_derivados_dry_run_e_real(tmp_path):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        path,
        {
            "TITLE": "Faixa",
            "ARTIST": "Artista",
            "ALBUM": "Álbum",
            "LYRICS": LRC_BILINGUE,
            "LYRICS_SOURCE": "LRCLIB",
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
        vocabulario=vocabulario_tidal(),
    )
    settings = TidalDLSettings(lyrics_format="ambos", lyrics_location="ambos")
    seco = processar_arquivo(path, dry_run=True, settings=settings)
    assert seco.gravado and any(".ttml" in m for m in seco.mudancas)
    assert not (tmp_path / "a.ttml").exists()
    assert "LYRICS_TTML" not in ler_tags(path, vocabulario_tidal())
    real = processar_arquivo(path, dry_run=False, settings=settings)
    assert real.gravado
    assert (tmp_path / "a.lrc").is_file() and (tmp_path / "a.ttml").is_file()
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas["LYRICS_TTML"] and "LYRICS-PT" not in lidas
    # Idempotente: segunda vez sem mudança de derivado.
    de_novo = processar_arquivo(path, dry_run=True, settings=settings)
    assert not any(".ttml" in m or "LYRICS_TTML" in m for m in de_novo.mudancas)


def test_organize_sync_report_conhecem_ttml(tmp_path):
    from tidal_dl.biblioteca.library_organizer import SIDECAR_SUFFIXES
    from tidal_dl.biblioteca.library_report import _has_lrc_sidecar
    from tidal_dl.playlists.sync_playlist import _mover_para_removidas

    assert ".ttml" in SIDECAR_SUFFIXES
    audio = tmp_path / "a.flac"
    audio.write_bytes(b"x")
    (tmp_path / "a.ttml").write_text("<tt/>", encoding="utf-8")
    assert _has_lrc_sidecar(str(audio)) is True
    assert _mover_para_removidas(str(tmp_path), str(audio)) is True
    assert (tmp_path / "_removidas" / "a.flac").is_file()
    assert (tmp_path / "_removidas" / "a.ttml").is_file()


def test_no_lrc_files_so_suprime_arquivo():
    st = TidalDLSettings(lyrics_format="ambos", lyrics_location="ambos")
    st.apply_args(SimpleNamespace(no_lrc_files=True))
    d = st.destinos_letra()
    assert (d.lrc_embutida, d.lrc_arquivo, d.ttml_embutida, d.ttml_arquivo) == (
        True,
        False,
        True,
        True,
    )
    st2 = TidalDLSettings(lyrics_format="lrc", lyrics_location="arquivo")
    st2.apply_args(SimpleNamespace(no_lrc_files=True))
    assert st2.destinos_letra() is None and not st2.embed_lyrics


def test_undo_diario_legado_sem_ttml(tmp_path):
    import json

    from tidal_dl.tags.retro_journal import DiarioRetro, _hash_estado, undo

    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(path, {"TITLE": "Faixa"}, vocabulario=vocabulario_tidal())
    diario = DiarioRetro.create(str(tmp_path), "tags", str(tmp_path), incluir_lrc=True)
    snap = diario.snapshot(path)
    gravar_tags(path, {"TITLE": "Outra"}, vocabulario=vocabulario_tidal())
    assert diario.record(snap)
    # Reescreve a entrada como diário antigo: sem chave ttml e hash
    # calculado só com tags/capa/lrc do estado depois.
    journal = tmp_path / "tags_undo" / diario.run_id / "journal.jsonl"
    entrada = json.loads(journal.read_text(encoding="utf-8"))
    depois = DiarioRetro.create(str(tmp_path), "tags", str(tmp_path), incluir_lrc=True).snapshot(path)
    entrada.pop("ttml", None)
    entrada["depois_hash"] = _hash_estado(depois, incluir_ttml=False)
    journal.write_text(json.dumps(entrada, ensure_ascii=False) + "\n", encoding="utf-8")
    resultado = undo(str(tmp_path), "tags", diario.run_id)
    assert resultado and resultado["restored"] == 1


def test_plana_embutida_nao_vira_lrc_nem_pula_busca(tmp_path, monkeypatch):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        path,
        {"TITLE": "Faixa", "ARTIST": "Artista", "UNSYNCEDLYRICS": "Olá sem tempos"},
        vocabulario=vocabulario_tidal(),
    )
    monkeypatch.setattr("tidal_dl.letras.lyrics_cmd.lyrics.BuscadorLetras", _BuscadorFalso)
    settings = TidalDLSettings(
        lyrics_format="lrc", lyrics_location="arquivo", only_synced_lyrics=True, max_workers=1
    )
    rc = asyncio.run(
        cmd_lyrics(
            _args(DIR=str(tmp_path)),
            directory=str(tmp_path),
            settings=settings,
            journal_base=str(tmp_path / "cfg"),
            http=object(),
        )
    )
    assert rc == 0
    conteudo = (tmp_path / "a.lrc").read_text(encoding="utf-8")
    assert "[00:01.000]hello" in conteudo and "Olá sem tempos" not in conteudo
