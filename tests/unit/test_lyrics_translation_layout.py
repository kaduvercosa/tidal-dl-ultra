"""Layout da tradução: juntas (padrão) ou separadas, sem duplicar.

Juntas é o padrão de fato dos players (principal bilíngue no mesmo
timestamp, sem ``LYRICS-<LANG>`` duplicado); separadas é opt-in --
nenhum player comum lê o campo, a tradução fica invisível na maioria.
Compat ``lyrics_separate_translation`` e layout vencendo, matriz
formato x local, ``--force`` migrando com prova exata (alternativa,
outro idioma, multivalor e word-sync só no campo preservados), sem
force sem reescrever à toa e ``UNSYNCEDLYRICS`` novo nunca gravado.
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
from tidal_dl.letras.layout import (
    aplicar_layout_arquivo,
    aplicar_layout_resultado,
    prever_migracao_arquivo,
    principal_juntas,
    resolver_layout,
)
from tidal_dl.letras.lyrics_cmd import cmd_lyrics, write_lyrics
from tidal_dl.tags.metadata import build_tags, vocabulario_tidal
from tidal_dl.tags.tags_cmd import processar_arquivo

pytestmark = pytest.mark.unit

JUNTAS = "[00:01.000]hello\n[00:01.000]olá\n[00:02.000]world\n[00:02.000]mundo"
ORIGINAL = "[00:01.000]hello\n[00:02.000]world"
TRADUCAO = "[00:01.000]olá\n[00:02.000]mundo"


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


def _resultado():
    resultado = ly.ResultadoLetra(
        plain="hello\nolá\nworld\nmundo",
        lrc=JUNTAS,
        source="LRCLIB",
        language="en+pt",
        bilingual=True,
    )
    return ly._completar_resultado(resultado)


def test_padrao_juntas_compat_e_layout_vence(tmp_path):
    assert TidalDLSettings().lyrics_translation_layout == "juntas"
    assert TidalDLSettings(lyrics_separate_translation=True).lyrics_translation_layout == "separadas"
    assert TidalDLSettings(lyrics_separate_translation=False).lyrics_translation_layout == "juntas"
    assert (
        TidalDLSettings(
            lyrics_translation_layout="juntas", lyrics_separate_translation=True
        ).lyrics_translation_layout
        == "juntas"
    )
    with pytest.raises(ConfigError, match="lyrics_translation_layout inválido"):
        TidalDLSettings(lyrics_translation_layout="x")
    cfg = tmp_path / "config.ini"
    cfg.write_text("[tidal]\nlyrics_separate_translation = true\n", encoding="utf-8")
    assert TidalDLSettings.from_config(str(cfg)).lyrics_translation_layout == "separadas"
    cfg.write_text(
        "[tidal]\nlyrics_separate_translation = true\nlyrics_translation_layout = juntas\n",
        encoding="utf-8",
    )
    assert TidalDLSettings.from_config(str(cfg)).lyrics_translation_layout == "juntas"
    assert resolver_layout(None) == "juntas"


def test_flags_cli_layout_e_compat():
    parser = build_parser()
    for comando in (["dl", "https://tidal.com/track/1"], ["lyrics"], ["tags"], ["watch"]):
        args = parser.parse_args([*comando, "--lyrics-translation-layout", "separadas"])
        assert args.lyrics_translation_layout == "separadas"
    args = parser.parse_args(["dl", "https://tidal.com/track/1", "--lyrics-separate-translation"])
    st = TidalDLSettings()
    st.apply_args(args)
    assert st.lyrics_translation_layout == "separadas"
    args = parser.parse_args(
        [
            "dl",
            "https://tidal.com/track/1",
            "--lyrics-separate-translation",
            "--lyrics-translation-layout",
            "juntas",
        ]
    )
    st.apply_args(args)
    assert st.lyrics_translation_layout == "juntas"


def test_resultado_juntas_sem_campo_separadas_original_e_campo():
    juntas = aplicar_layout_resultado(_resultado(), "juntas")
    assert juntas.lrc == JUNTAS
    assert juntas.campo_traducao == "" and juntas.texto_traducao == ""
    separadas = aplicar_layout_resultado(_resultado(), "separadas")
    assert separadas.lrc == ORIGINAL
    assert separadas.campo_traducao == "LYRICS-PT"
    assert separadas.texto_traducao == TRADUCAO
    # Sidecar .lrc (arquivo único) continua juntas nas separadas.
    assert principal_juntas(separadas) == JUNTAS


@pytest.mark.parametrize(
    "criador,nome", [(flac_minimo, "a.flac"), (m4a_minimo, "a.m4a"), (mp3_minimo, "a.mp3")]
)
@pytest.mark.parametrize("layout", ["juntas", "separadas"])
def test_write_lyrics_layout_sem_unsynced_novo(tmp_path, criador, nome, layout):
    path = criador(tmp_path / nome)
    resultado = _resultado()
    write_lyrics(
        path,
        resultado.plain,
        resultado.lrc,
        "LRCLIB",
        "en+pt",
        True,
        ttml=resultado.ttml,
        campo_traducao=resultado.campo_traducao,
        texto_traducao=resultado.texto_traducao,
        layout=layout,
    )
    lidas = ler_tags(path, vocabulario_tidal())
    assert "UNSYNCEDLYRICS" not in lidas
    assert lidas["LYRICS_TTML"] and "olá" in lidas["LYRICS_TTML"][0]
    if layout == "juntas":
        assert lidas["LYRICS"] == [JUNTAS]
        assert "LYRICS-PT" not in lidas
    else:
        assert lidas["LYRICS"] == [ORIGINAL]
        assert lidas["LYRICS-PT"] == [TRADUCAO]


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


def _flac_com(tmp_path, tags):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(path, {"TITLE": "Faixa", "ARTIST": "Artista", **tags}, vocabulario=vocabulario_tidal())
    _semear_cru(path, tags)
    return path


def test_force_juntas_remove_so_duplicata_exata(tmp_path):
    path = _flac_com(
        tmp_path,
        {
            "LYRICS": JUNTAS,
            "LYRICS-PT": TRADUCAO,
            "LYRICS-ES": "[00:01.000]hola\n[00:02.000]mundo",
            "UNSYNCEDLYRICS": "hello\nolá",
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
    )
    # Sem force não reescreve à toa.
    assert aplicar_layout_arquivo(path, "juntas") is False
    assert "LYRICS-PT" in ler_tags(path, vocabulario_tidal())
    assert prever_migracao_arquivo(path, "juntas") is True
    assert aplicar_layout_arquivo(path, "juntas", forcar=True) is True
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas["LYRICS"] == [JUNTAS]
    assert "LYRICS-PT" not in lidas  # duplicata exata saiu
    assert lidas["LYRICS-ES"]  # outro idioma fica
    assert "UNSYNCEDLYRICS" not in lidas  # plano com substituta sincronizada


def test_force_juntas_alternativa_multivalor_e_word_sync_ficam(tmp_path):
    alternativa = "[00:01.000]oi\n[00:02.000]terra"
    path = _flac_com(
        tmp_path,
        {"LYRICS": JUNTAS, "LYRICS-PT": [TRADUCAO, alternativa], "LYRICS_LANG": "en+pt"},
    )
    aplicar_layout_arquivo(path, "juntas", forcar=True)
    lidas = ler_tags(path, vocabulario_tidal())
    # Só o valor duplicado sai; a alternativa multivalor fica.
    assert lidas["LYRICS-PT"] == [alternativa]

    path2 = flac_minimo(tmp_path / "b.flac")
    gravar_tags(
        path2,
        {"TITLE": "Faixa", "ARTIST": "Artista", "LYRICS": JUNTAS},
        vocabulario=vocabulario_tidal(),
    )
    from mutagen.flac import FLAC

    audio = FLAC(path2)
    audio["LYRICS-PT"] = ["[00:01.000]<00:01.000>olá\n[00:02.000]<00:02.000>mundo"]
    audio.save()
    # Word-sync só no campo, com word_sync ligado: preserva.
    aplicar_layout_arquivo(path2, "juntas", forcar=True, word_sync=True)
    assert "LYRICS-PT" in ler_tags(path2, vocabulario_tidal())


def test_force_separadas_tira_traducao_da_principal(tmp_path):
    path = _flac_com(
        tmp_path,
        {
            "LYRICS": JUNTAS,
            "LYRICS-PT": TRADUCAO,
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
    )
    assert aplicar_layout_arquivo(path, "separadas", forcar=True) is True
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas["LYRICS"] == [ORIGINAL]
    assert lidas["LYRICS-PT"] == [TRADUCAO]
    # E volta p/ juntas intercalando e removendo a duplicata.
    assert aplicar_layout_arquivo(path, "juntas", forcar=True) is True
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas["LYRICS"] == [JUNTAS]
    assert "LYRICS-PT" not in lidas


def test_force_separadas_sem_campo_cria_do_idioma(tmp_path):
    path = _flac_com(
        tmp_path,
        {"LYRICS": JUNTAS, "LYRICS_LANG": "en+pt", "LYRICS_BILINGUAL": "1"},
    )
    assert aplicar_layout_arquivo(path, "separadas", forcar=True) is True
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas["LYRICS"] == [ORIGINAL]
    assert lidas["LYRICS-PT"] == [TRADUCAO]


def test_unsynced_existente_sem_substituta_fica(tmp_path):
    path = _flac_com(tmp_path, {"UNSYNCEDLYRICS": "só plana guardada"})
    assert aplicar_layout_arquivo(path, "juntas", forcar=True) is False
    assert ler_tags(path, vocabulario_tidal())["UNSYNCEDLYRICS"] == ["só plana guardada"]


def test_build_tags_layout_e_sem_unsynced():
    track = SimpleNamespace(
        title="Faixa",
        version="",
        explicit=False,
        artist_names="Artista",
        duration=120,
        release_date="2026-01-01",
        isrc="",
        copyright="",
        bpm=None,
        id=1,
        url="",
        track_number=1,
        volume_number=1,
        replay_gain=None,
        peak=None,
        genres=[],
        artist=SimpleNamespace(id=2, name="Artista"),
        artists=[SimpleNamespace(id=2, name="Artista", type="MAIN")],
    )
    album = SimpleNamespace(
        title="Álbum",
        version="",
        album_artist="Artista",
        release_date="2026-01-01",
        number_of_tracks=1,
        number_of_volumes=1,
        upc="",
        copyright="",
        label="",
        type="ALBUM",
        duration=120,
        id=3,
        url="",
        artist=SimpleNamespace(id=2, name="Artista"),
        artists=[SimpleNamespace(id=2, name="Artista", type="MAIN")],
        genres=[],
        release_type="album",
    )
    for layout, esperado_campo in (("juntas", False), ("separadas", True)):
        tags = build_tags(
            track,
            album,
            None,
            lyrics="hello\nolá",
            lyrics_synced=JUNTAS,
            lyrics_source="LRCLIB",
            lyrics_language="en+pt",
            lyrics_bilingual=True,
            lyrics_campo_traducao="LYRICS-PT",
            lyrics_texto_traducao=TRADUCAO,
            settings=TidalDLSettings(lyrics_translation_layout=layout),
        )
        assert "UNSYNCEDLYRICS" not in tags
        assert ("LYRICS-PT" in tags) is esperado_campo
        assert tags["LYRICS"] == (JUNTAS if layout == "juntas" else ORIGINAL)


def test_tags_derivados_separadas_e_juntas(tmp_path):
    for layout in ("juntas", "separadas"):
        pasta = tmp_path / layout
        pasta.mkdir()
        path = flac_minimo(pasta / "a.flac")
        gravar_tags(
            path,
            {
                "TITLE": "Faixa",
                "ARTIST": "Artista",
                "ALBUM": "Álbum",
                "LYRICS": JUNTAS,
                "LYRICS_SOURCE": "LRCLIB",
                "LYRICS_LANG": "en+pt",
                "LYRICS_BILINGUAL": "1",
            },
            vocabulario=vocabulario_tidal(),
        )
        settings = TidalDLSettings(
            lyrics_format="ambos", lyrics_location="ambos", lyrics_translation_layout=layout
        )
        processar_arquivo(path, dry_run=False, settings=settings)
        lidas = ler_tags(path, vocabulario_tidal())
        sidecar = (pasta / "a.lrc").read_text(encoding="utf-8")
        assert "olá" in sidecar  # .lrc juntas nos dois layouts
        if layout == "juntas":
            assert lidas["LYRICS"] == [JUNTAS]
            assert "LYRICS-PT" not in lidas
        else:
            assert lidas["LYRICS"] == [ORIGINAL]
            assert lidas["LYRICS-PT"] == [TRADUCAO]


class _BuscadorFalso:
    def __init__(self, settings=None, http=None, **kwargs):
        self.settings = settings

    async def buscar(self, **kwargs):
        return _resultado()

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
        lyrics_translation_layout=None,
        lyrics_separate_translation=False,
        lyrics_ttml=False,
        lyrics_word_sync=False,
    )
    base.update(extra)
    return SimpleNamespace(**base)


@pytest.mark.parametrize("layout", ["juntas", "separadas"])
def test_lyrics_retroativo_layout_matriz_ambos(tmp_path, monkeypatch, layout):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        path,
        {"TITLE": "Faixa", "ARTIST": "Artista", "ALBUM": "Álbum"},
        vocabulario=vocabulario_tidal(),
    )
    monkeypatch.setattr("tidal_dl.letras.lyrics_cmd.lyrics.BuscadorLetras", _BuscadorFalso)
    settings = TidalDLSettings(
        lyrics_format="ambos",
        lyrics_location="ambos",
        max_workers=1,
        lyrics_translation_layout=layout,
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
    lidas = ler_tags(path, vocabulario_tidal())
    assert "UNSYNCEDLYRICS" not in lidas
    assert "olá" in (tmp_path / "a.lrc").read_text(encoding="utf-8")
    assert (tmp_path / "a.ttml").is_file()
    if layout == "juntas":
        assert lidas["LYRICS"] == [JUNTAS]
        assert "LYRICS-PT" not in lidas
    else:
        assert lidas["LYRICS"] == [ORIGINAL]
        assert lidas["LYRICS-PT"] == [TRADUCAO]
    # Idempotente sem --force.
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
    assert ler_tags(path, vocabulario_tidal())["LYRICS"] == lidas["LYRICS"]


def test_lyrics_force_migra_layout_sem_candidata(tmp_path, monkeypatch):
    path = _flac_com(
        tmp_path,
        {
            "LYRICS": JUNTAS,
            "LYRICS-PT": TRADUCAO,
            "LYRICS_SOURCE": "LRCLIB",
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
    )

    class _SemLetra(_BuscadorFalso):
        async def buscar(self, **kwargs):
            return ly.ResultadoLetra()

    monkeypatch.setattr("tidal_dl.letras.lyrics_cmd.lyrics.BuscadorLetras", _SemLetra)
    settings = TidalDLSettings(max_workers=1)  # juntas padrão
    rc = asyncio.run(
        cmd_lyrics(
            _args(DIR=str(tmp_path), force=True),
            directory=str(tmp_path),
            settings=settings,
            journal_base=str(tmp_path / "cfg"),
            http=object(),
        )
    )
    assert rc == 0
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas["LYRICS"] == [JUNTAS]
    assert "LYRICS-PT" not in lidas


def test_ttml_only_force_juntas_nao_apaga_campo_sem_intercalar(tmp_path):
    """Devin #209: gravar_principal=False não remove o campo da migração."""
    path = _flac_com(tmp_path, {"LYRICS": ORIGINAL})
    from mutagen.flac import FLAC

    audio = FLAC(path)
    audio["LYRICS-PT"] = [TRADUCAO]
    audio.save()
    write_lyrics(
        path,
        "",
        "",
        source="Tidal",
        ttml="<tt/>",
        gravar_principal=False,
        layout="juntas",
        forcar=True,
    )
    tags = ler_tags(path, vocabulario_tidal())
    assert tags["LYRICS"] == [ORIGINAL]
    assert tags["LYRICS-PT"] == [TRADUCAO]


def test_alternativa_nao_mistura_na_principal_juntas():
    """Devin #209: principal bilíngue + campo alternativo preserva campo."""
    from types import SimpleNamespace

    from tidal_dl.letras.layout import aplicar_layout_resultado

    resultado = SimpleNamespace(
        lrc=JUNTAS,
        plain="",
        campo_traducao="LYRICS-PT",
        texto_traducao="[00:01.000]oi\n[00:02.000]mundo",
        bilingual=True,
        language="en+pt",
    )
    aplicar_layout_resultado(resultado, "juntas")
    assert resultado.lrc == JUNTAS
    assert resultado.campo_traducao == "LYRICS-PT"


def test_word_sync_marca_so_no_original_nao_apaga_campo():
    """Devin #209: marcas da tradução precisam estar na principal."""
    from tidal_dl.letras.layout import campo_e_duplicata_exata

    principal = "[00:01.000]<00:01.000>hello\n[00:01.000]olá"
    campo = "[00:01.000]<00:01.300>olá"
    assert campo_e_duplicata_exata(principal, campo, word_sync=True) is False
    principal_com_marca = "[00:01.000]<00:01.000>hello\n[00:01.000]<00:01.300>olá"
    assert campo_e_duplicata_exata(principal_com_marca, campo, word_sync=True) is True


def test_fila_layout_do_item_vence_rodada():
    """Devin #209: flags de layout herdadas saem quando o item define."""
    from tidal_dl.cli import _sem_herdadas_conflitantes

    herdadas = ["--lyrics-translation-layout=juntas", "--quality=3"]
    assert _sem_herdadas_conflitantes(herdadas, ["--lyrics-separate-translation"]) == ["--quality=3"]


def test_tags_force_migra_layout_offline(tmp_path):
    """Devin #209: tags --force migra duplicata (juntas) e separadas."""
    from types import SimpleNamespace

    from tidal_dl.configuracao.settings import TidalDLSettings
    from tidal_dl.tags.tags_cmd import _settings_efetivo, processar_arquivo

    path = _flac_com(
        tmp_path,
        {
            "LYRICS": JUNTAS,
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
            "LYRICS_SOURCE": "Tidal",
        },
    )
    from mutagen.flac import FLAC

    audio = FLAC(path)
    audio["LYRICS-PT"] = [TRADUCAO]
    audio.save()
    settings = _settings_efetivo(
        SimpleNamespace(force_tags=True, lyrics_translation_layout="juntas"),
        TidalDLSettings(),
    )
    resultado = processar_arquivo(path, settings=settings)
    assert resultado.mudancas
    assert "LYRICS-PT" not in ler_tags(path, vocabulario_tidal())
    # Separadas: tradução sai da principal p/ o campo.
    settings = _settings_efetivo(
        SimpleNamespace(force_tags=True, lyrics_translation_layout="separadas"),
        TidalDLSettings(),
    )
    processar_arquivo(path, settings=settings)
    tags = ler_tags(path, vocabulario_tidal())
    assert tags["LYRICS"] == [ORIGINAL]
    assert tags["LYRICS-PT"] == [TRADUCAO]


def test_offset_preservado_na_migracao():
    """Devin #209: [offset:] não se perde ao separar/juntar."""
    from tidal_dl.letras.layout import juntar_principal, separar_principal

    principal = "[offset:+750]\n[00:01.000]hello\n[00:01.000]olá"
    original, traducao = separar_principal(principal)
    assert original.startswith("[offset:+750]")
    assert traducao.startswith("[offset:+750]")
    juntas = juntar_principal(original, traducao)
    assert juntas.startswith("[offset:+750]")


def test_unsynced_sem_cobertura_fica(tmp_path):
    """Devin #209: plana com versos fora da sync não sai."""
    path = _flac_com(
        tmp_path,
        {"LYRICS": "[00:01.000]refrão", "UNSYNCEDLYRICS": "refrão\nverso só na plana"},
    )
    aplicar_layout_arquivo(path, "juntas", forcar=True)
    assert "UNSYNCEDLYRICS" in ler_tags(path, vocabulario_tidal())
    path2 = _flac_com(tmp_path, {"LYRICS": JUNTAS, "UNSYNCEDLYRICS": "hello\nolá\nworld\nmundo"})
    aplicar_layout_arquivo(path2, "juntas", forcar=True)
    assert "UNSYNCEDLYRICS" not in ler_tags(path2, vocabulario_tidal())


def test_duplicata_com_alternativa_sai_no_force(tmp_path):
    """Devin #209: alternativa 1ª + duplicata 2ª, duplicata sai."""
    path = _flac_com(tmp_path, {"LYRICS": JUNTAS})
    from mutagen.flac import FLAC

    audio = FLAC(path)
    audio["LYRICS-PT"] = ["[00:01.000]oi\n[00:02.000]mundo", TRADUCAO]
    audio.save()
    write_lyrics(
        path,
        "",
        JUNTAS,
        source="Tidal",
        campo_traducao="LYRICS-PT",
        texto_traducao="[00:01.000]oi\n[00:02.000]mundo",
        layout="juntas",
        forcar=True,
    )
    valores = ler_tags(path, vocabulario_tidal())["LYRICS-PT"]
    assert valores == ["[00:01.000]oi\n[00:02.000]mundo"]


def test_repeticoes_multi_tempo_pareamento_e_cobertura(tmp_path):
    """Devin #209: marcas repetidas valem no pareamento e na cobertura."""
    from tidal_dl.letras.layout import _plano_migracao, unsynced_coberto

    principal = "[offset:+750]\n[00:01.000][00:20.000]hello"
    campo = "[00:01.000][00:20.000]olá"
    juntas, finais = _plano_migracao(principal, {"LYRICS-PT": [campo]}, "juntas")
    assert "[00:01.000][00:20.000]olá" in juntas
    assert finais["LYRICS-PT"] == []
    assert unsynced_coberto("[00:01.000][00:10.000]refrão", "refrão\nrefrão")
    assert not unsynced_coberto("[00:01.000][00:10.000]refrão", "refrão\nrefrão\nrefrão")


def test_unsynced_ordem_e_word_sync_offset_diferente():
    """Devin #209: ordem conta; word-sync + offset diferente não funde."""
    from tidal_dl.letras.layout import _plano_migracao, unsynced_coberto

    principal = "[00:01.000][00:20.000]refrão\n[00:10.000]verso"
    assert unsynced_coberto(principal, "refrão\nverso\nrefrão")
    assert not unsynced_coberto(principal, "refrão\nrefrão\nverso")
    juntas, finais = _plano_migracao(
        "[offset:+750]\n[00:01.000]hello",
        {"LYRICS-PT": ["[00:01.750]<00:01.750>olá"]},
        "juntas",
    )
    assert juntas is None
    assert finais["LYRICS-PT"]


def test_resolver_layout_fontes_e_invalido():
    assert resolver_layout(None) == "juntas"
    assert resolver_layout({"lyrics_separate_translation": "true"}) == "separadas"
    assert resolver_layout({"lyrics_separate_translation": "false"}) == "juntas"
    assert (
        resolver_layout({"lyrics_translation_layout": "juntas", "lyrics_separate_translation": True})
        == "juntas"
    )
    with pytest.raises(ValueError):
        resolver_layout({"lyrics_translation_layout": "x"})


def test_aplicar_layout_m4a_mp3_e_prever(tmp_path):
    """Migração em arquivo nos três formatos + previsão p/ dry-run."""
    # M4A separadas -> juntas
    path = m4a_minimo(tmp_path / "a.m4a")
    write_lyrics(
        path,
        "",
        JUNTAS,
        source="Tidal",
        campo_traducao="LYRICS-PT",
        texto_traducao=TRADUCAO,
        layout="separadas",
    )
    assert prever_migracao_arquivo(path, "juntas") is True
    assert aplicar_layout_arquivo(path, "juntas", forcar=True) is True
    tags = ler_tags(path, vocabulario_tidal())
    assert tags["LYRICS"] == [JUNTAS]
    assert "LYRICS-PT" not in tags
    assert prever_migracao_arquivo(path, "juntas") is False
    # MP3 juntas -> separadas -> juntas
    path = mp3_minimo(tmp_path / "a.mp3")
    write_lyrics(
        path,
        "",
        JUNTAS,
        source="Tidal",
        language="en+pt",
        bilingual=True,
        campo_traducao="LYRICS-PT",
        texto_traducao=TRADUCAO,
        layout="juntas",
    )
    assert prever_migracao_arquivo(path, "separadas") is True
    assert aplicar_layout_arquivo(path, "separadas", forcar=True) is True
    tags = ler_tags(path, vocabulario_tidal())
    assert tags["LYRICS"] == [ORIGINAL]
    assert tags["LYRICS-PT"] == [TRADUCAO]
    assert aplicar_layout_arquivo(path, "juntas", forcar=True) is True
    tags = ler_tags(path, vocabulario_tidal())
    assert tags["LYRICS"] == [JUNTAS]
    assert "LYRICS-PT" not in tags
    # Sem force e sem substituta: não reescreve.
    assert aplicar_layout_arquivo(path, "separadas") is False
    # Extensão fora da matriz: nada.
    outro = tmp_path / "a.ogg"
    outro.write_bytes(b"x")
    assert aplicar_layout_arquivo(str(outro), "juntas", forcar=True) is False
    assert prever_migracao_arquivo(str(outro), "juntas") is False


def test_principal_juntas_sidecar_e_sem_pareamento():
    resultado = SimpleNamespace(lrc=ORIGINAL, texto_traducao=TRADUCAO, campo_traducao="LYRICS-PT")
    assert principal_juntas(resultado) == JUNTAS
    resultado = SimpleNamespace(lrc=JUNTAS, texto_traducao=TRADUCAO, campo_traducao="LYRICS-PT")
    assert principal_juntas(resultado) == JUNTAS
    from tidal_dl.letras.layout import juntar_principal, separar_principal

    assert separar_principal(ORIGINAL) is None
    assert separar_principal("") is None
    assert juntar_principal(ORIGINAL, "[00:09.000]olá") is None
    assert juntar_principal("", TRADUCAO) is None


def test_linhas_sem_timestamp_preservadas():
    """Devin #209: verso falado não some ao separar/juntar."""
    from tidal_dl.letras.layout import juntar_principal, separar_principal

    principal = "[00:01.000]Hello\n[00:01.000]Olá\nverso falado"
    original, traducao = separar_principal(principal)
    assert "verso falado" in original
    assert traducao == "[00:01.000]Olá"
    juntas = juntar_principal(original, traducao)
    assert "verso falado" in juntas


def test_write_lyrics_m4a_mp3_layouts_e_unsynced(tmp_path):
    for nome, minimo in (("a.m4a", m4a_minimo), ("a.mp3", mp3_minimo)):
        path = minimo(tmp_path / nome)
        write_lyrics(
            path,
            "hello\nolá\nworld\nmundo",
            JUNTAS,
            source="Tidal",
            language="en+pt",
            bilingual=True,
            campo_traducao="LYRICS-PT",
            texto_traducao=TRADUCAO,
            layout="separadas",
        )
        tags = ler_tags(path, vocabulario_tidal())
        assert tags["LYRICS"] == [ORIGINAL], nome
        assert tags["LYRICS-PT"] == [TRADUCAO], nome
        assert "UNSYNCEDLYRICS" not in tags, nome
        write_lyrics(
            path,
            "",
            JUNTAS,
            source="Tidal",
            language="en+pt",
            bilingual=True,
            campo_traducao="LYRICS-PT",
            texto_traducao=TRADUCAO,
            layout="juntas",
            forcar=True,
        )
        tags = ler_tags(path, vocabulario_tidal())
        assert tags["LYRICS"] == [JUNTAS], nome
        assert "LYRICS-PT" not in tags, nome


def test_config_set_completar_sincroniza_layout(tmp_path):
    from tidal_dl.cli import _cmd_config_acao

    cfg = tmp_path / "config.ini"
    cfg.write_text("[tidal]\nlyrics_separate_translation = true\n", encoding="utf-8")
    assert _cmd_config_acao(SimpleNamespace(acao="completar", json=True), {"config_file": str(cfg)}) == 0
    texto = cfg.read_text(encoding="utf-8")
    assert "lyrics_translation_layout = separadas" in texto
    assert (
        _cmd_config_acao(
            SimpleNamespace(acao="set", chave="lyrics_translation_layout", valor="juntas"),
            {"config_file": str(cfg)},
        )
        == 0
    )
    texto = cfg.read_text(encoding="utf-8")
    assert "lyrics_separate_translation = false" in texto
    assert (
        _cmd_config_acao(
            SimpleNamespace(acao="set", chave="lyrics_separate_translation", valor="true"),
            {"config_file": str(cfg)},
        )
        == 0
    )
    assert "lyrics_translation_layout = separadas" in cfg.read_text(encoding="utf-8")


def test_assistente_separadas_com_aviso(monkeypatch, capsys):
    import builtins

    from tidal_dl.auxiliares import assistente

    st = TidalDLSettings()
    respostas = iter(["", "", "", "", "separadas", "", "", "", ""])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(respostas))
    assistente._etapa_preferencias(st)
    assert st.lyrics_translation_layout == "separadas"
    assert st.lyrics_separate_translation is True
    assert "player comum não lê o campo" in capsys.readouterr().out


def test_sem_timestamp_ordem_e_desconto_do_campo():
    """Devin #209: verso falado fica no lugar; traduzido sai do original."""
    from tidal_dl.letras.layout import juntar_principal, separar_principal

    original = "[00:01.000]Hello\nverse spoken\n[00:04.000]Goodbye"
    juntas = juntar_principal(original, "[00:01.000]Olá\n[00:04.000]Adeus")
    assert juntas.splitlines() == [
        "[00:01.000]Hello",
        "[00:01.000]Olá",
        "verse spoken",
        "[00:04.000]Goodbye",
        "[00:04.000]Adeus",
    ]
    principal = "[00:01.000]Hello\n[00:01.000]Olá\nBoa noite!"
    separado, _traducao = separar_principal(principal, "[00:01.000]Olá\nBoa noite!")
    assert separado == "[00:01.000]Hello"
    separado2, _ = separar_principal(juntas)
    assert separado2.splitlines() == [
        "[00:01.000]Hello",
        "verse spoken",
        "[00:04.000]Goodbye",
    ]
