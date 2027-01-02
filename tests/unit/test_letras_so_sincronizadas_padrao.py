"""Só letra sincronizada, em qualquer hipótese (2027-01-01).

Plana do Tidal/cascata/LRCLIB e TTML sem tempos nunca entram:
``only_synced_lyrics = false`` antigo é normalizado p/ true e
``--no-only-synced-lyrics`` é aceita sem efeito.
"""

import asyncio
import struct
import threading
from types import SimpleNamespace

from scenario import Scenario
from tidal_dl.metadata import vocabulario_tidal
from ultra_core.configuracao import ChaveConfig, completar, obter, tabela_completa
from ultra_core.tags import gravar_tags, ler_tags

from tidal_dl import lyrics_cmd
from tidal_dl.configuracao.settings import (
    CHAVES_EXTRAS,
    SECTION,
    TidalDLSettings,
    _deduplicar_extras,
)
from tidal_dl.letras import lyrics as ly
from tidal_dl.letras.lyrics_cmd import cmd_lyrics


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


def _config(tmp_path, texto):
    caminho = tmp_path / "config.ini"
    caminho.write_text(texto, encoding="utf-8")
    return str(caminho)


# ------------------------------------------------------------------ padrão


def test_padrao_settings_tabela_e_fallback():
    assert TidalDLSettings().only_synced_lyrics is True
    tabela = tabela_completa(CHAVES_EXTRAS)
    assert tabela["only_synced_lyrics"].padrao == "true"
    # Settings duck-typed sem o atributo lê o padrão novo.
    assert ly.so_sincronizada(SimpleNamespace()) is True
    assert ly.so_sincronizada(SimpleNamespace(only_synced_lyrics=False)) is True
    assert ly.so_sincronizada(None) is True


def test_config_sem_chave_e_false_antigo_leem_true(tmp_path):
    sem = _config(tmp_path, "[tidal]\nquality = 3\n")
    assert TidalDLSettings.from_config(sem).only_synced_lyrics is True
    falso = _config(tmp_path, "[tidal]\nonly_synced_lyrics = false\n")
    assert TidalDLSettings.from_config(falso).only_synced_lyrics is True
    assert TidalDLSettings.from_config(str(tmp_path / "nada.ini")).only_synced_lyrics is True


def test_completar_acrescenta_true_e_false_antigo_nao_reabre(tmp_path):
    caminho = _config(tmp_path, "[tidal]\nquality = 3\n")
    acrescentadas = completar(caminho, SECTION, extras=CHAVES_EXTRAS)
    assert "only_synced_lyrics" in acrescentadas
    assert obter(caminho, SECTION, "only_synced_lyrics", extras=CHAVES_EXTRAS) == "true"

    caminho2 = tmp_path / "outro.ini"
    caminho2.write_text("[tidal]\nonly_synced_lyrics = false\n", encoding="utf-8")
    # Núcleo novo corrige o false antigo p/ true no completar
    # (só sincronizada, nunca plana); a leitura local continua
    # normalizando p/ núcleo antigo.
    acrescentadas2 = completar(str(caminho2), SECTION, extras=CHAVES_EXTRAS)
    from tidal_dl import ui

    if ui.TEM_RENDERER:  # núcleo novo corrige no completar
        assert "only_synced_lyrics" in acrescentadas2
        assert "only_synced_lyrics = true" in caminho2.read_text(encoding="utf-8")
    else:  # núcleo antigo: arquivo fica, leitura normaliza (abaixo)
        assert "only_synced_lyrics" not in acrescentadas2
    assert TidalDLSettings.from_config(str(caminho2)).only_synced_lyrics is True


def test_dedupe_com_tabela_comum_do_nucleo():
    local = (ChaveConfig("only_synced_lyrics", "bool", "true"),)
    comum_true = (ChaveConfig("only_synced_lyrics", "bool", "true"),)
    assert _deduplicar_extras(local, comum_true) == ()
    # Comum com outro padrão: a local fica e substitui (uma só na tabela).
    comum_false = (ChaveConfig("only_synced_lyrics", "bool", "false"),)
    assert _deduplicar_extras(local, comum_false) == local
    # Núcleo publicado sem a chave: a local continua valendo.
    assert _deduplicar_extras(local, ()) == local


def test_flag_liga_na_sessao_sobre_false_do_config():
    st = TidalDLSettings(only_synced_lyrics=False)
    st.apply_args(SimpleNamespace(only_synced_lyrics=True))
    assert st.only_synced_lyrics is True
    # --no-only-synced-lyrics sem efeito: continua só sincronizada.
    st2 = TidalDLSettings(only_synced_lyrics=False)
    st2.apply_args(SimpleNamespace(no_only_synced_lyrics=True))
    assert st2.only_synced_lyrics is True


def test_opcoes_letra_sem_kwarg_quebrando_nucleo_publicado():
    opcoes = ly.opcoes_de_settings(TidalDLSettings())
    assert opcoes.only_synced_lyrics is True
    opcoes2 = ly.opcoes_de_settings(TidalDLSettings(only_synced_lyrics=False))
    assert opcoes2.only_synced_lyrics is True
    # Defaults vizinhos intactos nesta fatia.
    assert opcoes.lyrics_auto_translation is False
    assert opcoes.lyrics_word_sync is False


# ------------------------------------------------------------------ cascata


class _EngineFalsa:
    def __init__(self, candidata):
        self._candidata = candidata

    def buscar(self, *_args):
        return self._candidata

    def close(self):
        pass


def test_candidata_plana_da_cascata_nao_vira_lrc():
    candidata = SimpleNamespace(
        text="verso sem tempos",
        source="Musixmatch",
        synchronized=False,
        bilingual=False,
        language="pt",
        estruturada=None,
    )
    buscador = ly.BuscadorLetras(settings=TidalDLSettings(), engine=_EngineFalsa(candidata))
    resultado = asyncio.run(buscador.buscar(artist="A", title="T"))
    assert resultado.plain == ""
    assert resultado.lrc is None
    assert resultado.ttml == ""


def test_candidata_sincronizada_da_cascata_entra():
    candidata = SimpleNamespace(
        text="[00:01.00] verso",
        source="LrcRed",
        synchronized=True,
        bilingual=False,
        language="pt",
        estruturada=None,
    )
    buscador = ly.BuscadorLetras(settings=TidalDLSettings(), engine=_EngineFalsa(candidata))
    resultado = asyncio.run(buscador.buscar(artist="A", title="T"))
    assert resultado.lrc == "[00:01.00] verso"


# ---------------------------------------------------------------- retroativo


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
    resultado = ly.ResultadoLetra("só plana", None, "LRCLIB")

    def __init__(self, settings=None, http=None, **_kwargs):
        self.settings = settings

    async def buscar(self, **_kwargs):
        return _BuscadorFalso.resultado

    def fechar(self):
        pass


def _cmd_lyrics(tmp_path, monkeypatch, settings, *, existentes=None, force=False):
    path = _flac(tmp_path / "a.flac")
    tags = {"TITLE": "Faixa", "ARTIST": "Artista", "ALBUM": "Álbum"}
    tags.update(existentes or {})
    gravar_tags(path, tags, vocabulario=vocabulario_tidal())
    _semear_cru(path, existentes or {})
    monkeypatch.setattr(lyrics_cmd.lyrics, "BuscadorLetras", _BuscadorFalso)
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
            settings=settings,
            journal_base=str(tmp_path / "cfg"),
            http=object(),
        )
    )
    return rc, path


def test_lyrics_padrao_descarta_plana_e_ttml_sem_tempos(tmp_path, monkeypatch, capsys):
    _BuscadorFalso.resultado = ly.ResultadoLetra(
        "só plana", None, "LRCLIB", ttml="<tt><body><p>só plana</p></body></tt>"
    )
    settings = TidalDLSettings(lyrics_format="ambos", lyrics_location="ambos", max_workers=1)
    rc, path = _cmd_lyrics(tmp_path, monkeypatch, settings)
    assert rc == 0
    lidas = ler_tags(path, vocabulario_tidal())
    assert not lidas.get("LYRICS") and not lidas.get("UNSYNCEDLYRICS")
    assert not lidas.get("LYRICS_TTML")
    assert not (tmp_path / "a.lrc").exists() and not (tmp_path / "a.ttml").exists()
    saida = capsys.readouterr().out
    assert "só letra plana encontrada" in saida and "nada gravado" in saida


def test_lyrics_false_antigo_nao_grava_plana(tmp_path, monkeypatch):
    _BuscadorFalso.resultado = ly.ResultadoLetra("só plana", None, "LRCLIB")
    settings = TidalDLSettings(only_synced_lyrics=False, max_workers=1)
    rc, path = _cmd_lyrics(tmp_path, monkeypatch, settings)
    assert rc == 0
    lidas = ler_tags(path, vocabulario_tidal())
    assert not lidas.get("UNSYNCEDLYRICS") and not lidas.get("LYRICS")


def test_lyrics_force_sem_sincronizada_mantem_existente(tmp_path, monkeypatch, capsys):
    _BuscadorFalso.resultado = ly.ResultadoLetra("plana nova", None, "LRCLIB")
    rc, path = _cmd_lyrics(
        tmp_path,
        monkeypatch,
        TidalDLSettings(max_workers=1),
        existentes={"UNSYNCEDLYRICS": "plana antiga guardada"},
        force=True,
    )
    assert rc == 0
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas.get("UNSYNCEDLYRICS") == ["plana antiga guardada"]
    assert "mantida" in capsys.readouterr().out


def test_lyrics_padrao_grava_sincronizada(tmp_path, monkeypatch):
    _BuscadorFalso.resultado = ly.ResultadoLetra("verso", "[00:01.00] verso", "LrcRed")
    rc, path = _cmd_lyrics(tmp_path, monkeypatch, TidalDLSettings(max_workers=1))
    assert rc == 0
    lidas = ler_tags(path, vocabulario_tidal())
    assert "[00:01.00] verso" in (lidas.get("LYRICS") or [""])[0]


# ------------------------------------------------------------------ download


def _download_com_letra(tmp_path, resultado, **settings):
    sc = Scenario(tmp_path, tracks=1, max_workers=1, **settings)
    dl = sc.downloader()

    class _Letras:
        async def buscar(self, **_kwargs):
            return resultado

    dl._letras = _Letras()
    res = asyncio.run(dl.download_album(10))
    import os

    arquivos = [
        os.path.join(raiz, nome)
        for raiz, _dirs, nomes in os.walk(res.folder)
        for nome in nomes
        if nome.endswith((".flac", ".m4a"))
    ]
    assert arquivos
    return ler_tags(arquivos[0], vocabulario_tidal()), res.folder


def test_download_padrao_descarta_plana(tmp_path):
    lidas, _pasta = _download_com_letra(tmp_path, ly.ResultadoLetra("só plana", None, "Tidal"))
    assert not lidas.get("LYRICS") and not lidas.get("UNSYNCEDLYRICS")


def test_download_false_antigo_nao_grava_plana(tmp_path):
    lidas, _pasta = _download_com_letra(
        tmp_path,
        ly.ResultadoLetra("só plana", None, "Tidal"),
        only_synced_lyrics=False,
    )
    assert not lidas.get("UNSYNCEDLYRICS") and not lidas.get("LYRICS")


def test_download_padrao_grava_sincronizada(tmp_path):
    lidas, _pasta = _download_com_letra(tmp_path, ly.ResultadoLetra("verso", "[00:01.00] verso", "Tidal"))
    assert "[00:01.00] verso" in (lidas.get("LYRICS") or [""])[0]


# ------------------------------------------------------------- idioma real
# Letra em português rotulada EN: o idioma gravado é o do texto entregue.

_PT = (
    "[00:01.00] eu não sei o que você quer de mim\n"
    "[00:02.00] mas eu sei que o meu amor é para você\n"
    "[00:03.00] quando você está aqui comigo eu sou feliz\n"
    "[00:04.00] e tudo que eu quero é ficar com você\n"
)
_EN = (
    "[00:01.00] I don't know what you want from me\n"
    "[00:02.00] but I know that my love is for you\n"
    "[00:03.00] when you are here with me I am happy\n"
    "[00:04.00] and all that I want is to be with you\n"
)


def test_idioma_pt_rotulado_en_sai_pt():
    assert ly.idioma_real(_PT, "en") == "pt"
    assert ly.idioma_real(_PT, "unknown") == "pt"
    assert ly.idioma_real(_PT) == "pt"
    resultado = ly._completar_resultado(ly.ResultadoLetra("", _PT, "Musixmatch", language="en"))
    assert resultado.language == "pt"
    linha = ly.linha_comentario_letra("Musixmatch", synced=True, language=resultado.language)
    assert "PT" in linha and "EN" not in linha


def test_idioma_en_de_verdade_fica_en_e_unknown_nao_vira_en():
    assert ly.idioma_real(_EN, "en") == "en"
    assert ly.idioma_real(_EN, "unknown") == "en"
    # Sem evidência forte, unknown continua unknown (nunca EN chutado).
    assert ly.idioma_real("[00:01.00] la la la\n[00:02.00] oh oh oh", "unknown") == "unknown"
    assert ly.idioma_real("", "unknown") == "unknown"


def test_idioma_bilingue_en_pt_preserva_e_corrige_parte_errada():
    bilingue = "".join(
        f"{original}{traducao}"
        for original, traducao in zip(_EN.splitlines(True), _PT.splitlines(True), strict=True)
    )
    assert ly.idioma_real(bilingue, "en+pt", bilingue=True) == "en+pt"
    # Original PT com tradução PT rotulado en+pt: sai um idioma só.
    so_pt = "".join(
        f"{original}{traducao}"
        for original, traducao in zip(_PT.splitlines(True), _PT.splitlines(True), strict=True)
    )
    assert ly.idioma_real(so_pt, "en+pt", bilingue=True) == "pt"


def test_candidata_pt_rotulada_en_corrige_language_e_campo():
    candidata = SimpleNamespace(
        text=_PT,
        source="Musixmatch",
        synchronized=True,
        bilingual=False,
        language="en",
        estruturada=None,
    )
    buscador = ly.BuscadorLetras(settings=TidalDLSettings(), engine=_EngineFalsa(candidata))
    resultado = asyncio.run(buscador.buscar(artist="A", title="T"))
    assert resultado.language == "pt"


def test_ttml_pt_sai_pt_br_e_en_fica_en():
    resultado = ly._completar_resultado(ly.ResultadoLetra("", _PT, "Musixmatch", language="en"))
    assert 'xml:lang="pt-BR"' in resultado.ttml
    assert 'xml:lang="en"' not in resultado.ttml
    resultado_en = ly._completar_resultado(ly.ResultadoLetra("", _EN, "LrcRed", language="en"))
    assert 'xml:lang="en"' in resultado_en.ttml
    # TTML pré-renderizado pelo provedor com raiz errada também corrige.
    pre = ly.ResultadoLetra(
        "",
        _PT,
        "Musixmatch",
        language="en",
        ttml='<tt xml:lang="en"><body><p begin="00:00:01.000">eu</p></body></tt>',
    )
    # Sem estruturada derivável do LRC curto, a raiz é corrigida; com
    # derivável, o TTML é re-renderizado já em pt-BR.
    ly._completar_resultado(pre)
    assert 'xml:lang="pt-BR"' in pre.ttml and 'xml:lang="en"' not in pre.ttml
    assert ly.idioma_para_ttml("pt") == "pt-br"
    assert ly.idioma_para_ttml("en") == "en"
    assert ly.idioma_para_ttml("unknown") == ""


def test_duracao_divergente_nao_vence_e_dentro_da_tolerancia_vence():
    longa = "[00:01.00] verso\n[05:00.00] verso de outra versão\n"
    assert ly.duracao_cabe(longa, 180) is False  # último verso após o fim + folga
    assert ly.duracao_cabe(_PT, 180) is True
    assert ly.duracao_cabe(_PT, 180, 183) is True  # metadado dentro de 4 s
    assert ly.duracao_cabe(_PT, 180, 240) is False  # metadado divergente
    assert ly.duracao_cabe(longa, 0) is True  # sem duração conhecida, sem reprova

    candidata = SimpleNamespace(
        text=longa,
        source="Musixmatch",
        synchronized=True,
        bilingual=False,
        language="pt",
        estruturada=None,
    )
    buscador = ly.BuscadorLetras(settings=TidalDLSettings(), engine=_EngineFalsa(candidata))
    resultado = asyncio.run(buscador.buscar(artist="A", title="T", duration=180))
    assert resultado.lrc is None and resultado.source == ""

    candidata_ok = SimpleNamespace(
        text=_PT,
        source="Musixmatch",
        synchronized=True,
        bilingual=False,
        language="en",
        estruturada=None,
        duration=182,
    )
    buscador_ok = ly.BuscadorLetras(settings=TidalDLSettings(), engine=_EngineFalsa(candidata_ok))
    resultado_ok = asyncio.run(buscador_ok.buscar(artist="A", title="T", duration=180))
    assert resultado_ok.lrc == _PT and resultado_ok.language == "pt"


def test_carimbos_com_mais_de_tres_casas_continuam_sincronizados():
    # devin: LRCLIB com 4 casas passava pelo núcleo e era reclassificado.
    lrc = "[00:02.1234] eu não vou deixar você partir\n[00:04.5678] porque eu te amo\n"
    assert ly.synced_lyrics({"subtitles": lrc}) == lrc.strip()
    candidata = SimpleNamespace(
        text=lrc, source="LRCLIB", synchronized=True, bilingual=False, language="pt", estruturada=None
    )
    buscador = ly.BuscadorLetras(settings=TidalDLSettings(), engine=_EngineFalsa(candidata))
    resultado = asyncio.run(buscador.buscar(artist="A", title="T", duration=180))
    assert resultado.lrc == lrc


def test_bilingue_parcial_por_timestamp_preserva_canal():
    # devin: verso sem tradução inverte paridade; agrupa por timestamp.
    linhas = []
    for i in range(12):
        linhas.append(f"[00:{i * 4:02d}.00] I will love you and I will hold you in my heart")
        if i % 2 == 0:
            linhas.append(f"[00:{i * 4:02d}.00] eu vou te amar e eu vou te guardar no meu coração")
    texto = "\n".join(linhas) + "\n"
    assert ly.idioma_real(texto, "en+pt", bilingue=True) == "en+pt"


def test_raiz_ttml_especifica_preserva_traducao():
    ttml = '<tt xmlns="urn:x"><body><div xml:lang="en"><p begin="00:00:01.000">hello</p></div></body></tt>'
    corrigido = ly._ttml_raiz_idioma(ttml, "pt-BR")
    assert '<tt xmlns="urn:x" xml:lang="pt-BR">' in corrigido
    assert '<div xml:lang="en">' in corrigido


def test_tags_derivados_grava_idioma_corrigido_e_preserva_ttml_existente(tmp_path):
    from tidal_dl.tags.tags_cmd import _aplicar_derivados, _prever_derivados_letra

    settings = TidalDLSettings(lyrics_format="ambos", lyrics_location="arquivo")
    faixa = tmp_path / "faixa.flac"
    faixa.write_bytes(b"fLaC")
    antes = {"LYRICS": [_PT], "LYRICS_LANG": ["en"], "LYRICS_SOURCE": ["Musixmatch"]}
    novas, sidecars = _prever_derivados_letra(str(faixa), antes, {}, settings)
    assert novas.get("LYRICS_LANG") == "pt"  # previsão = gravação ([la:pt])
    assert ".ttml" in sidecars
    # TTML pré-existente do usuário: completar derivados não o reescreve.
    sidecar = tmp_path / "faixa.ttml"
    original = '<tt xml:lang="en"><body><p begin="00:00:01.000">mine</p></body></tt>'
    sidecar.write_text(original, encoding="utf-8")
    _aplicar_derivados(str(faixa), settings)
    assert sidecar.read_text(encoding="utf-8") == original


def test_tags_prever_derivados_roda_fora_do_event_loop(monkeypatch):
    from tidal_dl.tags import tags_cmd

    loop_thread = threading.get_ident()
    executada_em = []

    def prever(*_args):
        executada_em.append(threading.get_ident())
        return {"LYRICS_LANG": "pt"}, [".lrc"]

    monkeypatch.setattr(tags_cmd, "_prever_derivados_letra", prever)
    resultado = asyncio.run(tags_cmd._prever_derivados_letra_async("faixa.flac", {}, {}, None))

    assert resultado == ({"LYRICS_LANG": "pt"}, [".lrc"])
    assert len(executada_em) == 1
    assert executada_em[0] != loop_thread


def test_variante_regional_preservada_e_campo_separado_detecta_original():
    # devin: pt-PT não vira pt; tradução em campo separado não
    # impede detectar o original PT rotulado en+es.
    assert ly.idioma_real(_PT, "pt-PT") == "pt-pt"  # região preservada
    assert ly.idioma_real(_PT, "en+es", bilingue=True) == "pt+es"
    assert ly.idioma_real(_EN, "en-GB") == "en-gb"


# ------------------------------------------------- identidade forte / HIGH


def _candidata_lrcred(**extra):
    base = dict(
        text="[00:08.13]<00:08.13>I've <00:08.46>promised\n[02:20.00]Again",
        source="LrcRed",
        synchronized=True,
        bilingual=False,
        language="en",
        estruturada=None,
        track="HIGH",
        artist="PRISCILLA",
        album="PRISCILLA",
        isrc="",
        duration=148,
    )
    base.update(extra)
    return SimpleNamespace(**base)


def test_lrcred_high_identidade_forte_vence_duracao_e_vira_linha():
    # Arquivo 2:12, LrcRed 2:28, word-by-word: entra sincronizada
    # linha por linha (lyrics_word_sync=false por padrão).
    buscador = ly.BuscadorLetras(settings=TidalDLSettings(), engine=_EngineFalsa(_candidata_lrcred()))
    resultado = asyncio.run(
        buscador.buscar(artist="PRISCILLA", title="HIGH", album="PRISCILLA", duration=132)
    )
    assert resultado.lrc is not None
    assert "<00:08.46>" not in resultado.lrc
    assert "[00:08.13]I've promised" in resultado.lrc


def test_lrcred_homonimo_sem_identidade_forte_recusa_duracao():
    buscador = ly.BuscadorLetras(
        # Sem a reserva LrcRed local: teste não toca a rede.
        settings=TidalDLSettings(lyrics_providers="tidal"),
        engine=_EngineFalsa(_candidata_lrcred(album="Outro Álbum")),
    )
    resultado = asyncio.run(
        buscador.buscar(artist="PRISCILLA", title="HIGH", album="PRISCILLA", duration=132)
    )
    assert resultado.lrc is None


def test_lrcred_isrc_exato_vence_duracao():
    buscador = ly.BuscadorLetras(
        settings=TidalDLSettings(),
        engine=_EngineFalsa(_candidata_lrcred(album="", isrc="BRABC2600001")),
    )
    resultado = asyncio.run(
        buscador.buscar(
            artist="PRISCILLA",
            title="HIGH",
            album="PRISCILLA",
            isrc="BRABC2600001",
            duration=132,
        )
    )
    assert resultado.lrc is not None


def test_identidade_forte_isrc_valido_divergente_recusa_mesmo_com_nome_igual():
    # Explícita x limpa: título/artista/álbum iguais, ISRCs válidos
    # diferentes = outra gravação; o nome não reabilita (devin #207).
    base = dict(track="Happier Than Ever", artist="Billie Eilish", album="Happier Than Ever")
    consulta = dict(artist="Billie Eilish", title="Happier Than Ever", album="Happier Than Ever")
    explicita = SimpleNamespace(**base, isrc="USUM72105936")
    assert ly.identidade_forte_candidata(explicita, isrc="USUM72106987", **consulta) is False
    # ISRC exato vence; faltando ISRC válido de um lado, o nome decide.
    assert ly.identidade_forte_candidata(explicita, isrc="USUM72105936", **consulta) is True
    assert ly.identidade_forte_candidata(explicita, isrc="", **consulta) is True
    sem_isrc = SimpleNamespace(**base, isrc="")
    assert ly.identidade_forte_candidata(sem_isrc, isrc="USUM72106987", **consulta) is True
    invalido = SimpleNamespace(**base, isrc="USUM7210593")
    assert ly.identidade_forte_candidata(invalido, isrc="USUM72106987", **consulta) is True


def test_reserva_lrcred_nao_grava_explicita_na_limpa():
    # Direta da limpa sem sincronia e busca listando a explícita
    # (ISRC divergente) primeiro: a reserva recusa a divergente em
    # vez de gravar o verso explícito no áudio limpo (devin #207).
    def _ttml(verso):
        return (
            '<tt xmlns="http://www.w3.org/ns/ttml"><body><div>'
            f'<p begin="00:00:08.130" end="00:00:11.760">{verso}</p>'
            '<p begin="00:02:20.000" end="00:02:24.000">Again</p>'
            "</div></body></tt>"
        )

    class _Http:
        async def request(self, _method, url, params=None):
            if "search.json" in url:
                hits = [
                    {
                        "title": "Happier Than Ever",
                        "artist": "Billie Eilish",
                        "album": "Happier Than Ever",
                        "isrc": codigo,
                    }
                    for codigo in ("USUM72105936", "USUM72106987")
                ]
                return SimpleNamespace(status=200, text="", json=lambda: {"hits": hits})
            if "USUM72105936" in url:
                return SimpleNamespace(status=200, text=_ttml("verso explicito"), json=lambda: {})
            # Limpa existe, mas sem tempos: não entra (só sincronizada).
            plana = '<tt xmlns="http://www.w3.org/ns/ttml"><body><div><p>verso limpo</p></div></body></tt>'
            return SimpleNamespace(status=200, text=plana, json=lambda: {})

    buscador = ly.BuscadorLetras(
        settings=TidalDLSettings(),
        http=_Http(),
        engine=_EngineFalsa(None),
    )
    resultado = asyncio.run(
        buscador.buscar(
            artist="Billie Eilish",
            title="Happier Than Ever",
            album="Happier Than Ever",
            isrc="USUM72106987",
            duration=132,
        )
    )
    assert resultado.lrc is None
    assert "verso explicito" not in (resultado.plain or "")


def test_word_sync_explicito_preserva_palavra_a_palavra():
    buscador = ly.BuscadorLetras(
        settings=TidalDLSettings(lyrics_word_sync=True),
        engine=_EngineFalsa(_candidata_lrcred()),
    )
    resultado = asyncio.run(
        buscador.buscar(artist="PRISCILLA", title="HIGH", album="PRISCILLA", duration=132)
    )
    assert resultado.lrc is not None and "<00:08.46>" in resultado.lrc
    assert TidalDLSettings().lyrics_word_sync is False


def test_plana_do_tidal_sem_fallback_nunca_entra():
    buscador = ly.BuscadorLetras(settings=TidalDLSettings(only_synced_lyrics=False))
    resultado = asyncio.run(
        buscador.buscar(
            resposta_tidal={"lyrics": "verso plano"},
            artist="A",
            title="T",
            fallback=False,
        )
    )
    assert resultado.plain == "" and resultado.lrc is None and resultado.source == ""


def test_reserva_lrcred_local_aceita_high_e_recusa_homonimo():
    # Núcleo publicado filtra por duração antes da candidata: a
    # reserva local busca sem pré-filtro e exige identidade forte.
    ttml = (
        '<tt xmlns="http://www.w3.org/ns/ttml"><body><div>'
        '<p begin="00:00:08.130" end="00:00:11.760">'
        '<span begin="00:00:08.130">I\'ve</span> '
        '<span begin="00:00:08.460">promised</span></p>'
        '<p begin="00:02:20.000" end="00:02:24.000">Again</p>'
        "</div></body></tt>"
    )

    class _Http:
        def __init__(self, album_hit):
            self.album_hit = album_hit

        async def request(self, _method, url, params=None):
            if "search.json" in url:
                return SimpleNamespace(
                    status=200,
                    text="",
                    json=lambda: {
                        "hits": [
                            {
                                "title": "HIGH",
                                "artist": "PRISCILLA",
                                "album": self.album_hit,
                                "isrc": "BRABC2600001",
                                "duration": 148,
                            }
                        ]
                    },
                )
            return SimpleNamespace(status=200, text=ttml, json=lambda: {})

    for album_hit, esperado in (("PRISCILLA", True), ("Outro Álbum", False)):
        buscador = ly.BuscadorLetras(
            settings=TidalDLSettings(),
            http=_Http(album_hit),
            engine=_EngineFalsa(None),
        )
        resultado = asyncio.run(
            buscador.buscar(artist="PRISCILLA", title="HIGH", album="PRISCILLA", duration=132)
        )
        assert (resultado.lrc is not None) is esperado
        if esperado:
            assert resultado.source == "LrcRed"
            assert "<00:08.46>" not in (resultado.lrc or "")
