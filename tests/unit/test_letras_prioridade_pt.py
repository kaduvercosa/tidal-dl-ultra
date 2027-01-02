"""Prioridade PT nas letras: padrão pt-BR, hierarquia e upgrade.

Padrão ausente vira pt-BR preservando explícita; hierarquia PT humana
> PT automática opt-in > EN humana > monolíngue, com cascata reserva
fora do alvo; existente es+en faz upgrade, --force nunca rebaixa e o
``tags`` sinaliza tradução fora do alvo sem mexer na letra.
"""

import argparse
import asyncio
import struct
from types import SimpleNamespace

import pytest
from tidal_dl.lyrics_cmd import cmd_lyrics
from tidal_dl.settings import TidalDLSettings
from ultra_core.tags import gravar_tags, ler_tags

from tidal_dl import cli, lyrics_cmd
from tidal_dl import lyrics as ly
from tidal_dl.tags.tags_cmd import _sinal_letra_fora_alvo

LETRA_ES_EN = "[00:01.00] hola\n[00:01.00] (hello)"
LETRA_ES_PT = "[00:01.00] hola\n[00:01.00] (olá)"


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


# ---------------------------------------------------------------------------
# Padrão pt-BR preservando explícita
# ---------------------------------------------------------------------------


def test_padrao_pt_br_ausente_e_explicita_preservada(tmp_path):
    assert TidalDLSettings().lyrics_translation_lang == "pt-BR"
    cfg = tmp_path / "config.ini"
    cfg.write_text("[tidal]\nquality = 2\n", encoding="utf-8")
    assert TidalDLSettings.from_config(str(cfg)).lyrics_translation_lang == "pt-BR"
    for explicita in ("pt", "pt-PT", "es", "en", ""):
        cfg.write_text(f"[tidal]\nlyrics_translation_lang = {explicita}\n", encoding="utf-8")
        assert TidalDLSettings.from_config(str(cfg)).lyrics_translation_lang == explicita


def test_config_completar_grava_pt_br(tmp_path, capsys):
    cfg = tmp_path / "config.ini"
    cfg.write_text("[tidal]\nquality = 2\n", encoding="utf-8")
    args = argparse.Namespace(
        acao="completar", chave=None, valor=None, show=False, reset=False, nova=False, json=False
    )
    assert cli._cmd_config_acao(args, {"config_file": str(cfg)}) == 0
    capsys.readouterr()
    assert "lyrics_translation_lang = pt-BR" in cfg.read_text(encoding="utf-8")
    # Explícita não é reescrita pelo completar.
    cfg.write_text("[tidal]\nlyrics_translation_lang = es\n", encoding="utf-8")
    assert cli._cmd_config_acao(args, {"config_file": str(cfg)}) == 0
    texto = cfg.read_text(encoding="utf-8")
    assert "lyrics_translation_lang = es" in texto and "pt-BR" not in texto


# ---------------------------------------------------------------------------
# Hierarquia
# ---------------------------------------------------------------------------


def test_hierarquia_niveis():
    alvo = "pt"
    humana_pt = ly.nivel_traducao("es+pt", bilingue=True, automatica=False, alvo=alvo)
    auto_pt = ly.nivel_traducao("es+pt", bilingue=True, automatica=True, alvo=alvo, automatica_opt_in=True)
    humana_en = ly.nivel_traducao("es+en", bilingue=True, automatica=False, alvo=alvo)
    auto_sem_opt = ly.nivel_traducao("es+pt", bilingue=True, automatica=True, alvo=alvo)
    mono = ly.nivel_traducao("es", bilingue=False, automatica=False, alvo=alvo)
    assert humana_pt > auto_pt > humana_en > auto_sem_opt > mono
    # Original já no alvo é completo; alvo vazio não pede upgrade.
    assert ly.nivel_traducao("pt", bilingue=False, automatica=False, alvo=alvo) == humana_pt
    st = TidalDLSettings(lyrics_translation_lang="")
    assert not ly.precisa_upgrade_idioma("es+en", bilingue=True, automatica=False, settings=st)
    st = TidalDLSettings()
    assert ly.precisa_upgrade_idioma("es+en", bilingue=True, automatica=False, settings=st)
    assert not ly.precisa_upgrade_idioma("es+pt", bilingue=True, automatica=False, settings=st)
    assert not ly.precisa_upgrade_idioma("pt", bilingue=False, automatica=False, settings=st)


# ---------------------------------------------------------------------------
# Cascata reserva fora do alvo (EN humana)
# ---------------------------------------------------------------------------


class _EngineFila:
    """Engine substituta: cada busca devolve a próxima candidata."""

    def __init__(self, candidatas):
        self.candidatas = list(candidatas)
        self.buscas = 0

    def buscar(self, *args, **kwargs):
        self.buscas += 1
        return self.candidatas.pop(0) if self.candidatas else None

    def close(self):
        pass


def _candidata(texto, idioma, *, bilingue=False, automatica=False):
    return SimpleNamespace(
        text=texto,
        source="LRCLIB",
        synchronized=True,
        bilingual=bilingue,
        language=idioma,
        traducao_automatica=automatica,
        estruturada=None,
    )


def _buscar(settings, candidatas):
    engine = _EngineFila(candidatas)
    buscador = ly.BuscadorLetras(settings=settings, engine=engine)
    resultado = asyncio.run(buscador.buscar(artist="Artista", title="Faixa"))
    return resultado, engine.buscas


def test_cascata_reserva_entrega_en_humana():
    st = TidalDLSettings()
    resultado, buscas = _buscar(
        st,
        [
            _candidata("[00:01.00] hola", "es"),
            _candidata(LETRA_ES_EN, "es+en", bilingue=True),
        ],
    )
    assert buscas == 2
    assert resultado.language == "es+en" and resultado.bilingual


def test_cascata_reserva_nao_roda_com_pt_humana_ou_auto_opt_in():
    st = TidalDLSettings()
    resultado, buscas = _buscar(st, [_candidata(LETRA_ES_PT, "es+pt", bilingue=True)])
    assert buscas == 1 and resultado.language == "es+pt"
    st = TidalDLSettings(lyrics_auto_translation=True)
    resultado, buscas = _buscar(st, [_candidata(LETRA_ES_PT, "es+pt", bilingue=True, automatica=True)])
    assert buscas == 1 and resultado.traducao_automatica


def test_cascata_reserva_rejeita_automatica_e_sem_idioma():
    st = TidalDLSettings()
    resultado, _ = _buscar(
        st,
        [
            _candidata("[00:01.00] hola", "es"),
            _candidata(LETRA_ES_EN, "es+en", bilingue=True, automatica=True),
        ],
    )
    assert resultado.language == "es" and not resultado.bilingual
    resultado, _ = _buscar(
        st,
        [
            _candidata("[00:01.00] hola", "es"),
            _candidata(LETRA_ES_EN, "unknown", bilingue=True),
        ],
    )
    assert resultado.language == "es"


def test_cascata_reserva_nao_roda_alvo_vazio_en_ou_original_en():
    for settings, candidata in (
        (TidalDLSettings(lyrics_translation_lang=""), _candidata("[00:01.00] hola", "es")),
        (TidalDLSettings(lyrics_translation_lang="en"), _candidata("[00:01.00] hola", "es")),
        (TidalDLSettings(), _candidata("[00:01.00] hello", "en")),
    ):
        _resultado, buscas = _buscar(settings, [candidata])
        assert buscas == 1


# ---------------------------------------------------------------------------
# Retroativo lyrics: existente es+en faz upgrade; sem candidata, preserva
# ---------------------------------------------------------------------------


class _BuscadorFixo:
    resultado = None
    buscas = 0

    def __init__(self, settings=None, http=None, **kwargs):
        self.settings = settings

    async def buscar(self, **kwargs):
        type(self).buscas += 1
        return type(self).resultado

    def fechar(self):
        pass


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


def _semear_es_en(tmp_path):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        path,
        {
            "TITLE": "Faixa",
            "ARTIST": "Artista",
            "LYRICS": LETRA_ES_EN,
            "LYRICS_BILINGUAL": "1",
            "LYRICS_SOURCE": "Musixmatch",
            "LYRICS_LANG": "es+en",
            "LYRICS-EN": "[00:01.000]hello",
        },
    )
    return path


def _rodar_retro(tmp_path, monkeypatch, resultado, settings=None, **kwargs):
    monkeypatch.setattr(lyrics_cmd.lyrics, "BuscadorLetras", _BuscadorFixo)
    _BuscadorFixo.resultado = resultado
    _BuscadorFixo.buscas = 0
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
        refazer_pausas=False,
        lyrics_providers=None,
        lyrics_auto_translation=False,
    )
    base.update(kwargs)
    return asyncio.run(
        cmd_lyrics(
            SimpleNamespace(**base),
            directory=str(tmp_path),
            settings=settings or TidalDLSettings(max_workers=1),
            journal_base=str(tmp_path / "cfg"),
            http=object(),
        )
    )


def test_retro_es_en_upgrade_pt_humana(tmp_path, monkeypatch):
    path = _semear_es_en(tmp_path)
    pt = ly.ResultadoLetra("hola\nolá", LETRA_ES_PT, "Musixmatch", language="es+pt", bilingual=True)
    assert _rodar_retro(tmp_path, monkeypatch, pt) == 0
    assert _BuscadorFixo.buscas == 1
    lidas = ler_tags(path)
    assert "olá" in lidas["LYRICS"][0]
    assert lidas["LYRICS_LANG"] == ["es+pt"]


def test_retro_es_en_upgrade_pt_automatica_opt_in(tmp_path, monkeypatch):
    path = _semear_es_en(tmp_path)
    auto = ly.ResultadoLetra(
        "hola\nolá",
        LETRA_ES_PT,
        "LRCLIB",
        language="es+pt",
        bilingual=True,
        traducao_automatica=True,
    )
    settings = TidalDLSettings(max_workers=1, lyrics_auto_translation=True)
    assert _rodar_retro(tmp_path, monkeypatch, auto, settings=settings) == 0
    assert "olá" in ler_tags(path)["LYRICS"][0]


def test_retro_es_en_sem_candidata_melhor_preserva(tmp_path, monkeypatch):
    path = _semear_es_en(tmp_path)
    mono = ly.ResultadoLetra("hola", "[00:01.00] hola", "LRCLIB", language="es")
    assert _rodar_retro(tmp_path, monkeypatch, mono) == 0
    assert ler_tags(path)["LYRICS"] == [LETRA_ES_EN]


# ---------------------------------------------------------------------------
# --force sem rebaixar
# ---------------------------------------------------------------------------


def _info_existente(idioma, *, automatica=False):
    return SimpleNamespace(
        path="a.flac",
        lyrics_text=LETRA_ES_PT,
        lyrics_bilingual=True,
        lyrics_source="Musixmatch",
        lyrics_lang=idioma,
        campo_traducao="",
        ttml_text="",
        comment="tradução automática" if automatica else "",
    )


def _candidata_resultado(idioma, *, automatica=False):
    return ly.ResultadoLetra(
        "hola\nx",
        LETRA_ES_EN,
        "Musixmatch",
        language=idioma,
        bilingual=True,
        traducao_automatica=automatica,
    )


def test_force_nao_rebaixa_pt_humana_nem_auto_opt_in():
    st = TidalDLSettings(lyrics_auto_translation=True)
    pode = lyrics_cmd._force_resultado_pode_substituir
    assert not pode(_info_existente("es+pt"), _candidata_resultado("es+en"), st)
    assert not pode(_info_existente("es+pt", automatica=True), _candidata_resultado("es+en"), st)
    # Upgrade continua permitido no force.
    assert pode(
        _info_existente("es+en"),
        _candidata_resultado("es+pt", automatica=True),
        st,
    )
    assert pode(_info_existente("es+en"), _candidata_resultado("es+pt"), st)


# ---------------------------------------------------------------------------
# tags sinaliza sem mexer na letra
# ---------------------------------------------------------------------------


def test_tags_sinaliza_fora_do_alvo():
    st = TidalDLSettings()
    sinal = _sinal_letra_fora_alvo({"LYRICS_LANG": ["es+en"], "LYRICS_BILINGUAL": ["1"]}, st)
    assert "en" in sinal and "tidal-dl lyrics" in sinal
    assert not _sinal_letra_fora_alvo({"LYRICS_LANG": ["es+pt"], "LYRICS_BILINGUAL": ["1"]}, st)
    assert not _sinal_letra_fora_alvo({"LYRICS_LANG": ["pt"]}, st)
    sem_alvo = TidalDLSettings(lyrics_translation_lang="")
    assert not _sinal_letra_fora_alvo({"LYRICS_LANG": ["es+en"], "LYRICS_BILINGUAL": ["1"]}, sem_alvo)


@pytest.mark.parametrize("idioma", ["es+en", "es+pt"])
def test_sinal_campo_traducao(idioma):
    campo = "LYRICS-" + idioma.split("+")[1].upper()
    sinal = _sinal_letra_fora_alvo({"LYRICS_LANG": [idioma], campo: ["[00:01.000]x"]}, TidalDLSettings())
    assert bool(sinal) is (idioma == "es+en")


def test_download_existente_es_en_e_falta(tmp_path):
    from tidal_dl.downloads.downloader import Downloader

    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        path,
        {
            "TITLE": "Faixa",
            "TITLESORT": "Faixa",
            "ALBUM": "Álbum",
            "ALBUMSORT": "Álbum",
            "ARTIST": "Artista",
            "LYRICS": LETRA_ES_EN,
            "LYRICS_BILINGUAL": "1",
            "LYRICS_LANG": "es+en",
            "LYRICS-EN": "[00:01.000]hello",
        },
    )
    settings = TidalDLSettings(embed_art=False, no_database=True)
    dl = Downloader(SimpleNamespace(http=None), settings, db_path=None)
    assert "tradução fora do idioma alvo" in dl._faltas_existente(path)
    gravar_tags(path, {"LYRICS": LETRA_ES_PT, "LYRICS_LANG": "es+pt", "LYRICS-PT": "[00:01.000]olá"})
    assert "tradução fora do idioma alvo" not in dl._faltas_existente(path)


# ---------------------------------------------------------------------------
# Nível por destino (devin #205): automática PT não sai por EN humana,
# TTML/sidecar melhores ficam, só-.lrc es+en faz upgrade
# ---------------------------------------------------------------------------

TTML_PT_HUMANO = (
    '<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="es"><head>'
    '<ttm:translation type="subtitle" xml:lang="pt-BR"/></head>'
    '<body><div><p begin="00:00:01.000" end="00:00:02.000">hola</p>'
    "</div></body></tt>"
)


def test_retro_auto_pt_nao_sai_por_en_humana(tmp_path, monkeypatch):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        path,
        {
            "TITLE": "Faixa",
            "ARTIST": "Artista",
            "LYRICS": LETRA_ES_PT,
            "LYRICS_BILINGUAL": "1",
            "LYRICS_SOURCE": "LRCLIB",
            "LYRICS_LANG": "es+pt",
            "LYRICS-PT": "[00:01.000]olá",
            "COMMENT": "Letra: LRCLIB (sincronizada, bilíngue ES+PT, tradução automática)",
        },
    )
    en = ly.ResultadoLetra("hola\nhello", LETRA_ES_EN, "Musixmatch", language="es+en", bilingual=True)
    settings = TidalDLSettings(max_workers=1, lyrics_auto_translation=True)
    assert _rodar_retro(tmp_path, monkeypatch, en, settings=settings) == 0
    assert ler_tags(path)["LYRICS"] == [LETRA_ES_PT]


def test_retro_so_lrc_es_en_upgrade_pt(tmp_path, monkeypatch):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(path, {"TITLE": "Faixa", "ARTIST": "Artista"})
    sidecar = tmp_path / "a.lrc"
    sidecar.write_text("[by:Musixmatch]\n[la:es+en]\n" + LETRA_ES_EN + "\n", encoding="utf-8")
    pt = ly.ResultadoLetra("hola\nolá", LETRA_ES_PT, "Musixmatch", language="es+pt", bilingual=True)
    settings = TidalDLSettings(max_workers=1, lyrics_location="arquivo")
    assert _rodar_retro(tmp_path, monkeypatch, pt, settings=settings) == 0
    assert _BuscadorFixo.buscas == 1
    texto = sidecar.read_text(encoding="utf-8")
    assert "olá" in texto and "hello" not in texto


def test_retro_ttml_pt_humano_preservado_no_upgrade_auto(tmp_path, monkeypatch):
    path = _semear_es_en(tmp_path)
    _semear_cru(path, {"LYRICS_TTML": TTML_PT_HUMANO})
    auto = ly.ResultadoLetra(
        "hola\nolá",
        LETRA_ES_PT,
        "LRCLIB",
        language="es+pt",
        bilingual=True,
        traducao_automatica=True,
        ttml=TTML_PT_HUMANO.replace("hola", "hola auto"),
    )
    settings = TidalDLSettings(max_workers=1, lyrics_auto_translation=True, lyrics_format="ambos")
    settings.sincronizar_destinos_letra()
    assert _rodar_retro(tmp_path, monkeypatch, auto, settings=settings) == 0
    lidas = ler_tags(path)
    assert "olá" in lidas["LYRICS"][0]  # principal subiu p/ PT automática
    assert lidas["LYRICS_TTML"] == [TTML_PT_HUMANO]  # TTML humano ficou


def test_cobre_original_repeticao_e_marcas_palavra():
    from tidal_dl.letras.lyrics_cmd import _lrc_cobre_original, _preserva_traducao

    atual = "[00:30.00]estribillo\n[00:30.00](chorus)\n[01:30.00]estribillo\n[01:30.00](chorus)\n"
    curta = "[00:30.00]estribillo\n[00:30.00](refrão)\n"
    completa = curta + "[01:30.00]estribillo\n[01:30.00](refrão)\n"
    assert not _lrc_cobre_original(curta, atual)
    assert _lrc_cobre_original(completa, atual)
    com_marcas = "[00:01.000]<00:01.000>hola\n[00:01.000](hello)\n"
    assert _lrc_cobre_original(LETRA_ES_PT, com_marcas)
    # TTML bilíngue sem idioma declarado: só candidata no topo substitui.
    st = TidalDLSettings()
    en = _candidata_resultado("es+en")
    pt = _candidata_resultado("es+pt")
    assert not _preserva_traducao(True, False, en, True, idioma_atual="", settings=st)
    assert _preserva_traducao(True, False, pt, True, idioma_atual="", settings=st)


def test_cobre_original_traducao_identica_e_plano():
    from tidal_dl.letras.lyrics_cmd import _lrc_cobre_original

    atual = "[00:01.00]Ah\n[00:01.00](Ah)\n[01:01.00]Ah\n[01:01.00](Ah)\n"
    curta = "[00:01.00]Ah\n[00:01.00](Ah)\n"
    assert not _lrc_cobre_original(curta, atual)
    plano = "[by:Musixmatch]\n[la:es+en]\nhola\n(hello)\n"
    assert _lrc_cobre_original(LETRA_ES_PT, plano)
    assert not _lrc_cobre_original("[00:01.00]adios\n[00:01.00](adeus)\n", plano)
    # Sem marca explícita a paridade é ambígua: cobertura integral.
    ambiguo = "[by:Musixmatch]\n[la:es+en]\nhola\nhello\nte busco\nte espero\n"
    assert not _lrc_cobre_original(
        "[00:01.00]hola\n[00:01.00](olá)\n[00:05.00]te busco\n[00:05.00](te procuro)\n",
        ambiguo,
    )


def test_cobre_original_plano_pares_consecutivos():
    from tidal_dl.letras.lyrics_cmd import _lrc_cobre_original

    parcial = "[la:es+en]\nhola\n(hello)\n(ay, mi amor)\nte espero\n"
    candidata = "[00:01.00]hola\n[00:01.00](olá)\n[00:05.00]te espero\n[00:05.00](te espero pt)\n"
    assert not _lrc_cobre_original(candidata, parcial)


def test_espanhol_pt_automatica_opt_in_vence_en_humana(monkeypatch):
    """Revelación: PT automática opt-in não cai p/ EN humana disponível."""
    from tidal_dl.settings import TidalDLSettings

    from tidal_dl.letras import lyrics as ly

    class _EngineFila:
        def __init__(self, candidatas):
            self.candidatas = list(candidatas)

        def buscar(self, *args, **kwargs):
            return self.candidatas.pop(0) if self.candidatas else None

        def close(self):
            pass

    def candidata(texto, idioma, bilingue=False):
        return SimpleNamespace(
            text=texto,
            source="LRCLIB",
            synchronized=True,
            bilingual=bilingue,
            language=idioma,
            traducao_automatica=False,
            estruturada=None,
        )

    st = TidalDLSettings(lyrics_auto_translation=True, lyrics_providers="tidal,lrclib,musixmatch")
    engine = _EngineFila(
        [
            candidata("[00:01.00] hola", "es"),
            candidata("[00:01.00] hola\n[00:01.00] (hello)", "es+en", bilingue=True),
        ]
    )
    buscador = ly.BuscadorLetras(settings=st, engine=engine)

    async def entrega_pt(resultado, estruturada=None, *, on_provider=None):
        return ly.ResultadoLetra(
            "hola\nolá",
            "[00:01.00] hola\n[00:01.00] (olá)",
            "Google Tradutor (automática)",
            language="es+pt",
            bilingual=True,
            traducao_automatica=True,
        )

    monkeypatch.setattr(buscador, "_entrega_com_traducao_automatica", entrega_pt)
    resultado = asyncio.run(buscador.buscar(artist="Artista", title="Revelación"))
    assert resultado.language == "es+pt" and resultado.traducao_automatica
