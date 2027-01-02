"""Lyrics igual ao qobuz: plana existente vira sincronizada do provedor.

Sem --force, sem apagar se não achar sincronizada, sem rebaixar letra
boa (sincronizada/bilíngue), COMMENT coerente com a nova fonte.
Tradução do provedor primeiro; Google (opt-in) por último e nunca
chamado quando já há tradução humana. UPC/ISRC chegam à cascata.
"""

import asyncio
import struct
from types import SimpleNamespace

from tidal_dl.metadata import vocabulario_tidal
from ultra_core.tags import gravar_tags, ler_tags

from tidal_dl import lyrics_cmd
from tidal_dl.configuracao.settings import TidalDLSettings
from tidal_dl.letras import lyrics as ly
from tidal_dl.letras.lyrics_cmd import cmd_lyrics

SINCRONIZADA = ly.ResultadoLetra("verso novo", "[00:01.00] verso novo", "LrcRed", language="pt")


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
    resultado = SINCRONIZADA
    chamadas = []

    def __init__(self, settings=None, http=None, **_kwargs):
        self.settings = settings

    async def buscar(self, **kwargs):
        _BuscadorFalso.chamadas.append(kwargs)
        return _BuscadorFalso.resultado

    def fechar(self):
        pass


def _rodar(tmp_path, monkeypatch, *, existentes=None, force=False, dry=False, settings=None):
    path = _flac(tmp_path / "a.flac")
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
    monkeypatch.setattr(lyrics_cmd.lyrics, "BuscadorLetras", _BuscadorFalso)
    args = SimpleNamespace(
        DIR=str(tmp_path),
        dry_run=dry,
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


def test_plana_existente_vira_sincronizada_sem_force(tmp_path, monkeypatch, capsys):
    _BuscadorFalso.resultado = SINCRONIZADA
    rc, path = _rodar(
        tmp_path,
        monkeypatch,
        existentes={"UNSYNCEDLYRICS": "verso velho sem tempos", "LYRICS_SOURCE": "Manual"},
    )
    assert rc == 0
    lidas = ler_tags(path, vocabulario_tidal())
    assert "[00:01.00] verso novo" in (lidas.get("LYRICS") or [""])[0]
    assert lidas.get("LYRICS_SOURCE") == ["LrcRed"]
    comentario = " ".join(lidas.get("COMMENT") or [])
    assert "LrcRed" in comentario and "Manual" not in comentario
    out = " ".join(capsys.readouterr().out.split())
    assert "letra sem sincronia substituída por sincronizada" in out
    assert "Antes" in out and "sem sincronia" in out
    assert "Agora" in out and "sincronizada" in out
    assert "texto simples → sincronizada" in out
    assert "ÁLBUM" in out and "[1/1]" in out
    # UPC/ISRC da faixa chegam à cascata (letra certa).
    assert _BuscadorFalso.chamadas[0]["isrc"] == "BRXXX2600001"
    assert _BuscadorFalso.chamadas[0]["upc"] == "123456789012"


def test_plana_existente_sem_sincronizada_encontrada_fica(tmp_path, monkeypatch, capsys):
    _BuscadorFalso.resultado = ly.ResultadoLetra("", None, "")
    rc, path = _rodar(
        tmp_path,
        monkeypatch,
        existentes={"UNSYNCEDLYRICS": "verso velho sem tempos"},
    )
    assert rc == 0
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas.get("UNSYNCEDLYRICS") == ["verso velho sem tempos"]
    assert "letra existente mantida" in " ".join(capsys.readouterr().out.split())


def test_force_preserva_origem_desconhecida_e_nao_rebaixa(tmp_path):
    from tidal_dl.letras.lyrics_cmd import _force_resultado_pode_substituir

    info = SimpleNamespace(
        path=str(tmp_path / "faixa.flac"),
        lyrics_text="[00:01.00] atual",
        lyrics_source="Tidal",
        lyrics_bilingual=False,
        comment="",
        ttml_text="",
    )
    settings = TidalDLSettings()
    inferior = ly.ResultadoLetra("pior", "[00:02.00] pior", "LRCLIB")
    igual = ly.ResultadoLetra("refresh", "[00:02.00] refresh", "Tidal")
    vazio = ly.ResultadoLetra("", "", "Tidal")
    assert not _force_resultado_pode_substituir(info, inferior, settings)
    assert _force_resultado_pode_substituir(info, igual, settings)
    assert not _force_resultado_pode_substituir(info, vazio, settings)
    settings.lyrics_format = "ttml"
    ttml = ly.ResultadoLetra(
        "nova",
        None,
        "LRCLIB",
        ttml='<tt><body><p begin="00:00:01.000">nova</p></body></tt>',
    )
    assert _force_resultado_pode_substituir(info, ttml, settings)
    info.lyrics_source = ""
    settings.lyrics_format = "lrc"
    assert not _force_resultado_pode_substituir(info, igual, settings)


def test_force_nao_rebaixa_origem_conhecida(tmp_path, monkeypatch):
    _BuscadorFalso.resultado = ly.ResultadoLetra("pior", "[00:02.00] pior", "LRCLIB")
    rc, path = _rodar(
        tmp_path,
        monkeypatch,
        existentes={"LYRICS": "[00:01.00] atual", "LYRICS_SOURCE": "Tidal"},
        force=True,
    )
    assert rc == 0
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas.get("LYRICS") == ["[00:01.00] atual"]
    assert lidas.get("LYRICS_SOURCE") == ["Tidal"]


def test_force_preserva_origem_desconhecida_no_arquivo(tmp_path, monkeypatch):
    _BuscadorFalso.resultado = SINCRONIZADA
    rc, path = _rodar(
        tmp_path,
        monkeypatch,
        existentes={"LYRICS": "[00:01.00] manual"},
        force=True,
    )
    assert rc == 0
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas.get("LYRICS") == ["[00:01.00] manual"]
    assert not lidas.get("LYRICS_SOURCE")


def test_force_preserva_traducao_manual_intercalada_no_sidecar(tmp_path, monkeypatch):
    sidecar = tmp_path / "a.lrc"
    manual = (
        "[by:Tidal]\n"
        "[00:01.00]hello\n[00:01.00]minha tradução manual\n"
        "[00:05.00]world\n[00:05.00]outro verso manual\n"
    )
    sidecar.write_text(manual, encoding="utf-8")
    _BuscadorFalso.resultado = ly.ResultadoLetra(
        "hello\nworld\nhello\nworld",
        "[00:01.00]hello\n[00:01.00]nova tradução\n[00:05.00]world\n[00:05.00]nova tradução 2",
        "Tidal",
        language="en+pt",
        bilingual=True,
    )
    settings = TidalDLSettings(lyrics_format="lrc", lyrics_location="arquivo")

    rc, _path = _rodar(
        tmp_path,
        monkeypatch,
        existentes={
            "LYRICS": "[00:01.00]hello\n[00:05.00]world",
            "LYRICS_SOURCE": "Tidal",
            "LYRICS_LANG": "en",
        },
        force=True,
        settings=settings,
    )

    assert rc == 0
    assert sidecar.read_text(encoding="utf-8") == manual


def test_force_destinos_ambos_atualiza_embutida_sem_tocar_lrc_manual(tmp_path, monkeypatch):
    sidecar = tmp_path / "a.lrc"
    manual = (
        "[by:Tidal]\n"
        "[00:01.00]hello\n[00:01.00]minha tradução manual\n"
        "[00:05.00]world\n[00:05.00]outro verso manual\n"
    )
    sidecar.write_text(manual, encoding="utf-8")
    _BuscadorFalso.resultado = ly.ResultadoLetra(
        "hello\ntradução humana nova\nworld\ntradução humana 2",
        "[00:01.00]hello\n[00:01.00]tradução humana nova\n[00:05.00]world\n[00:05.00]tradução humana 2",
        "Tidal",
        language="en+pt",
        bilingual=True,
    )
    settings = TidalDLSettings(lyrics_format="lrc", lyrics_location="ambos")
    rc, path = _rodar(
        tmp_path,
        monkeypatch,
        existentes={
            "LYRICS": "[00:01.00]hello\n[00:01.00]olá automática\n"
            "[00:05.00]world\n[00:05.00]mundo automático",
            "LYRICS_SOURCE": "Tidal",
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
            "COMMENT": "tradução automática",
        },
        force=True,
        settings=settings,
    )

    assert rc == 0
    assert sidecar.read_text(encoding="utf-8") == manual
    assert "tradução humana nova" in (ler_tags(path, vocabulario_tidal()).get("LYRICS") or [""])[0]


def test_lrc_bilingue_sem_tempos_ganha_sincronia_sem_force(tmp_path, monkeypatch):
    sidecar = tmp_path / "a.lrc"
    sidecar.write_text(
        "[ti:Faixa]\n[la:en+pt]\n\nhello\nolá\nworld\nmundo\n",
        encoding="utf-8-sig",
    )
    _BuscadorFalso.resultado = ly.ResultadoLetra(
        "hello\nolá\nworld\nmundo",
        "[00:01.00]hello\n[00:01.00]olá\n[00:05.00]world\n[00:05.00]mundo",
        "Tidal",
        language="en+pt",
        bilingual=True,
    )
    settings = TidalDLSettings(lyrics_format="lrc", lyrics_location="arquivo")

    rc, _path = _rodar(tmp_path, monkeypatch, settings=settings)

    assert rc == 0
    gravado = sidecar.read_text(encoding="utf-8")
    assert "[00:01.000]hello" in gravado
    assert "[00:01.000]olá" in gravado
    assert "[00:05.000]mundo" in gravado


def test_lrc_bilingue_sem_tempos_fica_se_candidata_omite_traducao(tmp_path, monkeypatch):
    sidecar = tmp_path / "a.lrc"
    manual = "[la:en+pt]\nhello\nolá\nworld\nmundo\n"
    sidecar.write_text(manual, encoding="utf-8")
    _BuscadorFalso.resultado = ly.ResultadoLetra(
        "hello\nolá\nworld",
        "[00:01.00]hello\n[00:01.00]olá\n[00:05.00]world",
        "Tidal",
        language="en+pt",
        bilingual=True,
    )
    settings = TidalDLSettings(lyrics_format="lrc", lyrics_location="arquivo")

    rc, _path = _rodar(tmp_path, monkeypatch, settings=settings)

    assert rc == 0
    assert sidecar.read_text(encoding="utf-8") == manual


def test_cobertura_lrc_conta_versos_sem_tempo_e_repeticoes():
    from tidal_dl.letras.lyrics_cmd import _lrc_cobre_texto_existente

    atual = "[la:en+pt]\n[by:Manual]\n\nhello\nolá\nhello\nolá\n"
    completa = "[00:01.00]hello\n[00:01.00]olá\n[00:05.00]hello\n[00:05.00]olá"
    incompleta = "[00:01.00]hello\n[00:01.00]olá\n[00:05.00]hello"

    assert _lrc_cobre_texto_existente(completa, atual)
    assert not _lrc_cobre_texto_existente(incompleta, atual)


def test_force_traducao_incompleta_nao_impede_conversao_local_do_lrc(tmp_path, monkeypatch):
    sidecar = tmp_path / "a.lrc"
    # Tempos ajustados no sidecar diferem dos da embutida: a conversão
    # local preserva os do arquivo, só tirando as marcas por palavra.
    sidecar.write_text(
        "[ti:Faixa]\n[by:Tidal]\n[la:en+pt]\n"
        "[00:09.00]<00:09.00>hello\n[00:09.00]<00:09.00>olá\n"
        "[00:12.00]<00:12.00>world\n[00:12.00]<00:12.00>mundo\n",
        encoding="utf-8",
    )
    _BuscadorFalso.resultado = ly.ResultadoLetra(
        "hello\nnova tradução",
        "[00:01.00]hello\n[00:01.00]nova tradução",
        "Tidal",
        language="en+pt",
        bilingual=True,
    )
    settings = TidalDLSettings(
        lyrics_format="lrc",
        lyrics_location="ambos",
        lyrics_word_sync=False,
    )

    rc, path = _rodar(
        tmp_path,
        monkeypatch,
        existentes={
            "LYRICS": "[00:01.00]hello\n[00:01.00]olá\n[00:05.00]world\n[00:05.00]mundo",
            "LYRICS_SOURCE": "Tidal",
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
        force=True,
        settings=settings,
    )

    assert rc == 0
    gravado = sidecar.read_text(encoding="utf-8")
    assert "<00:" not in gravado
    assert "[00:09.000]hello" in gravado and "[00:12.000]mundo" in gravado
    assert "[00:01.000]" not in gravado and "[00:05.000]" not in gravado
    assert "[ti:Faixa]" in gravado
    assert gravado.count("[by:") == 1 and gravado.count("[la:") == 1
    assert "olá" in gravado and "mundo" in gravado
    assert "nova tradução" not in gravado
    # A rejeição é só do destino .lrc: a embutida recebe a candidata.
    assert "nova tradução" in (ler_tags(path, vocabulario_tidal()).get("LYRICS") or [""])[0]


def test_force_conversao_local_preserva_fim_de_lrc_longo(tmp_path, monkeypatch):
    sidecar = tmp_path / "a.lrc"
    repeticoes = "".join(
        f"[{i // 60:02d}:{i % 60:02d}.00]<{i // 60:02d}:{i % 60:02d}.00>hello\n"
        f"[{i // 60:02d}:{i % 60:02d}.00]<{i // 60:02d}:{i % 60:02d}.00>olá\n"
        for i in range(6000)
    )
    sidecar.write_text(
        "[by:Tidal]\n[la:en+pt]\n" + repeticoes + "[100:12.00]<100:12.00>world\n"
        "[100:12.00]<100:12.00>mundo final\n",
        encoding="utf-8",
    )
    _BuscadorFalso.resultado = ly.ResultadoLetra(
        "hello\nnova tradução",
        "[00:01.00]hello\n[00:01.00]nova tradução",
        "Tidal",
        language="en+pt",
        bilingual=True,
    )
    settings = TidalDLSettings(lyrics_format="lrc", lyrics_location="arquivo", lyrics_word_sync=False)

    rc, _path = _rodar(
        tmp_path,
        monkeypatch,
        existentes={
            "LYRICS": "".join(
                f"[{i // 60:02d}:{i % 60:02d}.00]hello\n[{i // 60:02d}:{i % 60:02d}.00]olá\n"
                for i in range(6000)
            )
            + "[100:05.00]world\n[100:05.00]mundo final",
            "LYRICS_SOURCE": "Tidal",
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
        },
        force=True,
        settings=settings,
    )

    assert rc == 0
    gravado = sidecar.read_text(encoding="utf-8")
    assert gravado.count("hello") == 6000 and gravado.count("olá") == 6000
    assert "<00:" not in gravado
    assert "[100:12.000]mundo final" in gravado


def test_sidecar_local_cobre_destinos_sem_arquivo_e_identicos(tmp_path):
    from tidal_dl.letras.lyrics_cmd import _fonte_ttml_saida, _sidecar_local_pode_substituir

    path = tmp_path / "faixa.flac"
    info = SimpleNamespace(path=str(path), lyrics_text="[00:01.00]hello", lyrics_source="Tidal")
    settings_lrc = TidalDLSettings(lyrics_format="lrc", lyrics_location="arquivo")
    settings_ttml = TidalDLSettings(lyrics_format="ttml", lyrics_location="arquivo")

    # Sem sidecar atual, a cópia local pode criar o destino.
    assert _sidecar_local_pode_substituir(
        info, SimpleNamespace(lrc="[00:01.00]hello", source="Tidal"), settings_lrc, ".lrc"
    )
    # Sidecar idêntico ao candidato pode ser regravado sem perda.
    path.with_suffix(".lrc").write_text("[00:01.00]hello", encoding="utf-8")
    assert _sidecar_local_pode_substituir(
        info, SimpleNamespace(lrc="[00:01.00]hello", source=""), settings_lrc, ".lrc"
    )
    # Sem [by:], sidecar igual à embutida herda a fonte conhecida dela.
    assert _sidecar_local_pode_substituir(
        info,
        SimpleNamespace(lrc="[00:02.00]hello", source="Tidal", bilingual=False),
        settings_lrc,
        ".lrc",
    )
    ttml = '<tt><body><p begin="00:00:01.000">hello</p></body></tt>'
    path.with_suffix(".ttml").write_text(ttml, encoding="utf-8")
    assert _sidecar_local_pode_substituir(
        info, SimpleNamespace(ttml=ttml, source="", local_existente=True), settings_ttml, ".ttml"
    )
    # Cópia local diferente do sidecar não herda fonte nenhuma.
    diferente = '<tt><body><p begin="00:00:02.000">outra</p></body></tt>'
    local = SimpleNamespace(source="Tidal", local_existente=True)
    assert _fonte_ttml_saida(info, local, diferente) == ""


def test_force_local_e_ranks_protegem_traducao_humana(tmp_path):
    from tidal_dl.letras.lyrics_cmd import _force_resultado_pode_substituir

    path = tmp_path / "faixa.flac"
    ttml_bilingue = (
        '<tt><body><p begin="00:00:01.000">hello<span ttm:role="x-translation">olá</span></p></body></tt>'
    )
    info = SimpleNamespace(
        path=str(path),
        lyrics_text="",
        lyrics_source="Tidal",
        lyrics_bilingual=False,
        comment="",
        ttml_text=ttml_bilingue,
    )
    # Conversão local sem sidecar para proteger pode substituir.
    local = ly.ResultadoLetra("hello", "[00:01.00]hello", "Tidal")
    local.local_existente = True
    assert _force_resultado_pode_substituir(info, local, TidalDLSettings())
    # Fonte de rank desconhecido nunca substitui no --force.
    desconhecida = ly.ResultadoLetra("hello", "[00:01.00]hello", "FonteInventadaXYZ")
    assert not _force_resultado_pode_substituir(info, desconhecida, TidalDLSettings())
    # TTML embutido bilíngue humano aceita candidata humana de mesmo rank.
    settings_ambos = TidalDLSettings(lyrics_format="ambos", lyrics_location="embutida")
    humana = ly.ResultadoLetra(
        "hello\nolá",
        "[00:01.00]hello\n[00:01.00]olá",
        "Tidal",
        language="en+pt",
        bilingual=True,
    )
    assert _force_resultado_pode_substituir(info, humana, settings_ambos)
    # Sidecar TTML sem fonte, igual ao embutido, usa a fonte conhecida.
    path.with_suffix(".ttml").write_text(ttml_bilingue, encoding="utf-8")
    settings_arquivo = TidalDLSettings(lyrics_format="ambos", lyrics_location="arquivo")
    assert _force_resultado_pode_substituir(info, humana, settings_arquivo)
    # Rank igual ou melhor monolíngue não apaga tradução humana existente.
    info_humana = SimpleNamespace(
        path=str(path),
        lyrics_text="[00:01.00]hello\n[00:01.00]olá",
        lyrics_source="Musixmatch",
        lyrics_bilingual=True,
        comment="",
        ttml_text="",
    )
    monolingue = ly.ResultadoLetra("hello", "[00:01.00]hello", "LrcRed")
    assert not _force_resultado_pode_substituir(info_humana, monolingue, TidalDLSettings())


def test_force_preserva_ttml_manual_na_conversao_local(tmp_path):
    from tidal_dl.letras.lyrics_cmd import (
        _force_resultado_pode_substituir,
        _sidecar_local_pode_substituir,
    )

    path = tmp_path / "faixa.flac"
    sidecar = path.with_suffix(".ttml")
    sidecar.write_text(
        '<tt><body><p begin="00:00:01.000">letra manual</p></body></tt>',
        encoding="utf-8",
    )
    info = SimpleNamespace(
        path=str(path),
        lyrics_text="",
        lyrics_source="",
        lyrics_bilingual=False,
        comment="",
        ttml_text="",
    )
    local = SimpleNamespace(
        plain="nova",
        lrc=None,
        ttml='<tt><body><p begin="00:00:01.000">letra convertida</p></body></tt>',
        source="",
        bilingual=False,
        traducao_automatica=False,
        local_existente=True,
    )
    settings = TidalDLSettings(lyrics_format="ttml", lyrics_location="arquivo")

    assert not _force_resultado_pode_substituir(info, local, settings)
    assert not _sidecar_local_pode_substituir(info, local, settings, ".ttml")
    assert "letra manual" in sidecar.read_text(encoding="utf-8")


def test_force_local_nao_sobrescreve_sidecar_ttml_manual(tmp_path, monkeypatch):
    _BuscadorFalso.resultado = ly.ResultadoLetra()
    settings = TidalDLSettings(lyrics_format="ttml", lyrics_location="arquivo")
    sidecar = tmp_path / "a.ttml"
    manual = '<tt><body><p begin="00:00:01.000">versão manual</p></body></tt>\n'
    sidecar.write_text(manual, encoding="utf-8")

    rc, _path = _rodar(
        tmp_path,
        monkeypatch,
        existentes={
            "LYRICS": "[00:01.00]letra embutida",
            "LYRICS_SOURCE": "Tidal",
            "LYRICS_LANG": "pt",
        },
        force=True,
        settings=settings,
    )

    assert rc == 0
    assert sidecar.read_text(encoding="utf-8") == manual


def test_ttml_local_nao_herda_origem_do_lrc(tmp_path):
    from tidal_dl.letras.lyrics_cmd import _fonte_ttml_resultado

    embutido = '<tt><body><p begin="00:00:01.000">manual</p></body></tt>'
    local = SimpleNamespace(source="Tidal", local_existente=True)

    assert _fonte_ttml_resultado(local, embutido) == ""


def test_ttml_local_identico_preserva_fonte_do_sidecar(tmp_path):
    from tidal_dl.letras.lyrics_cmd import _fonte_ttml_saida, _gravar_ttml

    path = tmp_path / "faixa.flac"
    sidecar = path.with_suffix(".ttml")
    ttml = '<tt><body><p begin="00:00:01.000">mesma letra</p></body></tt>'
    _gravar_ttml(str(sidecar), ttml, "Tidal")
    info = SimpleNamespace(path=str(path))
    local = SimpleNamespace(local_existente=True, source="LrcRed")

    assert _fonte_ttml_saida(info, local, ttml) == "Tidal"


def test_force_regravacao_ttml_longo_preserva_fonte(tmp_path, monkeypatch):
    from tidal_dl.letras.lyrics_cmd import _gravar_ttml

    ttml = (
        "<tt><body>"
        + '<p begin="00:00:01.000">hello</p>' * 9000
        + '<p begin="00:00:02.000">final</p></body></tt>'
    )
    assert len(ttml) > 262144
    sidecar = tmp_path / "a.ttml"
    _gravar_ttml(str(sidecar), ttml, "Tidal")
    _BuscadorFalso.resultado = ly.ResultadoLetra()
    settings = TidalDLSettings(lyrics_format="ttml", lyrics_location="arquivo")

    rc, _path = _rodar(
        tmp_path,
        monkeypatch,
        existentes={
            "LYRICS": "[00:01.00]hello",
            "LYRICS_TTML": ttml,
            "LYRICS_SOURCE": "Tidal",
            "LYRICS_LANG": "en",
        },
        force=True,
        settings=settings,
    )

    assert rc == 0
    gravado = sidecar.read_text(encoding="utf-8")
    assert "tidal-dl-ultra:source=Tidal" in gravado
    assert "final" in gravado and len(gravado) > 262144


def test_sidecar_ttml_registra_fonte_e_permite_refresh_da_mesma_fonte(tmp_path):
    from tidal_dl.letras.lyrics_cmd import (
        _fonte_ttml_sidecar,
        _force_resultado_pode_substituir,
        _gravar_ttml,
    )

    path = tmp_path / "faixa.flac"
    sidecar = path.with_suffix(".ttml")
    antigo = '<tt><body><p begin="00:00:01.000">antiga</p></body></tt>'
    _gravar_ttml(str(sidecar), antigo, "Tidal")
    gravado = sidecar.read_text(encoding="utf-8")
    assert _fonte_ttml_sidecar(gravado) == "Tidal"

    info = SimpleNamespace(
        path=str(path),
        lyrics_text="",
        lyrics_source="",
        lyrics_bilingual=False,
        comment="",
        ttml_text="",
    )
    candidata = ly.ResultadoLetra(
        "nova",
        None,
        "Tidal",
        ttml='<tt><body><p begin="00:00:01.000">nova</p></body></tt>',
    )
    settings = TidalDLSettings(lyrics_format="ttml", lyrics_location="arquivo")
    assert _force_resultado_pode_substituir(info, candidata, settings)


def test_gravador_ttml_preserva_bom_e_declaracao_xml(tmp_path):
    import xml.etree.ElementTree as ET

    from tidal_dl.letras.lyrics_cmd import _gravar_ttml

    path = tmp_path / "faixa.ttml"
    ttml = (
        '\ufeff<?xml version="1.0" encoding="UTF-8"?>\n'
        '<tt><body><p begin="00:00:01.000">letra</p></body></tt>'
    )
    _gravar_ttml(str(path), ttml, "Tidal")

    ET.parse(path)
    assert path.read_text(encoding="utf-8").startswith("\ufeff<?xml")


def test_force_sobrescreve_sem_sync_mas_nao_apaga_sem_achar(tmp_path, monkeypatch):
    _BuscadorFalso.resultado = SINCRONIZADA
    rc, path = _rodar(
        tmp_path,
        monkeypatch,
        existentes={"UNSYNCEDLYRICS": "verso velho sem tempos"},
        force=True,
    )
    assert rc == 0
    assert "[00:01.00] verso novo" in (ler_tags(path, vocabulario_tidal()).get("LYRICS") or [""])[0]


def test_sincronizada_boa_nao_e_rebaixada_sem_force(tmp_path, monkeypatch):
    _BuscadorFalso.resultado = ly.ResultadoLetra("outro", "[00:02.00] outro", "LRCLIB")
    rc, path = _rodar(
        tmp_path,
        monkeypatch,
        existentes={"LYRICS": "[00:01.00] verso bom", "LYRICS_SOURCE": "Tidal"},
    )
    assert rc == 0
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas.get("LYRICS") == ["[00:01.00] verso bom"]
    assert len(_BuscadorFalso.chamadas) == 1  # busca bilíngue; monolíngue não rebaixa


def test_bilingue_plana_so_sai_por_bilingue(tmp_path, monkeypatch):
    _BuscadorFalso.resultado = SINCRONIZADA  # sincronizada, sem tradução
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
    assert not lidas.get("LYRICS")  # não trocou bilíngue por monolíngue
    assert lidas.get("UNSYNCEDLYRICS") == ["hello\nolá"]


def test_dry_run_upgrade_nao_grava_e_conta_simulado(tmp_path, monkeypatch, capsys):
    _BuscadorFalso.resultado = SINCRONIZADA
    rc, path = _rodar(
        tmp_path,
        monkeypatch,
        existentes={"UNSYNCEDLYRICS": "verso velho sem tempos"},
        dry=True,
    )
    assert rc == 0
    assert not ler_tags(path, vocabulario_tidal()).get("LYRICS")
    out = capsys.readouterr().out
    assert "seria substituída" in out
    assert "Simulação concluída: nada foi gravado." in out
    assert "mesmo comando, sem --dry-run" in out


def test_google_nao_e_chamado_com_traducao_humana(monkeypatch):
    # Provedor primeiro, Google por último: candidata já bilíngue
    # (humana) entrega sem tocar o Google; sem tradução, ele entra.
    import ultra_core.letras.engine as engine_core

    chamadas = []
    monkeypatch.setattr(
        engine_core,
        "traduzir_lrc_automatico",
        lambda *a, **k: chamadas.append(1),
    )
    settings = TidalDLSettings(lyrics_auto_translation=True, lyrics_translation_lang="pt")
    import httpx

    engine = ly._criar_engine(settings, session=httpx.Client(trust_env=False))
    try:
        humana = SimpleNamespace(
            text="[00:01.00] hello\n[00:01.00] olá",
            source="Musixmatch",
            synchronized=True,
            bilingual=True,
            language="en+pt",
            translation_kind="humana",
            estruturada=None,
        )
        assert engine._com_traducao_automatica(humana) is humana
        assert chamadas == []
        # Ação da cascata: humana entrega; automática fica de reserva
        # p/ uma humana seguinte vencer.
        assert engine._acao_da_candidata(humana, "_provider_musixmatch", True, False) == "entregar"
        automatica = SimpleNamespace(
            text="[00:01.00] hello",
            bilingual=True,
            translation_kind="automatica",
        )
        assert engine._acao_da_candidata(automatica, "_provider_binilyrics", True, False) == "reserva"
    finally:
        engine.close()


def test_buscador_passa_upc_e_isrc_para_engine():
    recebidos = {}

    class _Engine:
        def buscar(self, *args, **kwargs):
            recebidos.update(kwargs)
            recebidos["args"] = args
            return None

        def close(self):
            pass

    buscador = ly.BuscadorLetras(settings=TidalDLSettings(), engine=_Engine())
    asyncio.run(
        buscador.buscar(
            artist="A",
            title="T",
            album="Alb",
            isrc="BRXXX2600001",
            upc="123456789012",
        )
    )
    assert recebidos["upc"] == "123456789012"
    assert "BRXXX2600001" in recebidos["args"]
