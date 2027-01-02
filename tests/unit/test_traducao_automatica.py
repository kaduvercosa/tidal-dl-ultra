"""Tradução automática opt-in (desenho aprovado): programa, sem lançar.

Padrão desligado, aviso do Google Tradutor web não oficial com as linhas
da letra enviadas ao Google, só sem tradução humana (motor no ultra-core),
COMMENT marcando ``tradução automática`` e retroativo trocando a automática
por humana sem nunca rebaixar. O núcleo publicado (0.9.2) não conhece o
campo: nada aqui pode quebrar com ele.
"""

import argparse
import asyncio
import builtins
import struct
from dataclasses import dataclass
from types import SimpleNamespace

import pytest
from tidal_dl.commands import build_parser
from tidal_dl.lyrics_cmd import cmd_lyrics, read_audio_info, write_lyrics
from tidal_dl.settings import TidalDLSettings
from ultra_core.tags import gravar_tags, ler_tags

from tidal_dl import assistente, cli, lyrics_cmd
from tidal_dl import lyrics as ly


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
# Settings/config: chave local, padrão false, get/set/completar
# ---------------------------------------------------------------------------


def test_settings_padrao_desligado_e_config_lido(tmp_path):
    assert TidalDLSettings().lyrics_auto_translation is False
    cfg = tmp_path / "config.ini"
    cfg.write_text("[tidal]\nlyrics_auto_translation = true\n", encoding="utf-8")
    assert TidalDLSettings.from_config(str(cfg)).lyrics_auto_translation is True
    cfg.write_text("[tidal]\nquality = 2\n", encoding="utf-8")
    assert TidalDLSettings.from_config(str(cfg)).lyrics_auto_translation is False


def test_config_get_set_completar_aceita_chave(tmp_path, capsys):
    cfg = tmp_path / "config.ini"
    paths = {"config_file": str(cfg)}

    def acao(**kw):
        base = dict(acao=None, chave=None, valor=None, show=False, reset=False, nova=False, json=False)
        base.update(kw)
        return cli._cmd_config_acao(argparse.Namespace(**base), paths)

    assert acao(acao="set", chave="lyrics_auto_translation", valor="true") == 0
    assert "lyrics_auto_translation = true" in cfg.read_text(encoding="utf-8")
    capsys.readouterr()
    assert acao(acao="get", chave="lyrics_auto_translation") == 0
    assert "true" in capsys.readouterr().out
    assert acao(acao="set", chave="lyrics_auto_translation", valor="talvez") == 2
    # Completar num config sem a chave acrescenta o padrão false.
    outro = tmp_path / "outro.ini"
    outro.write_text("[tidal]\nquality = 2\n", encoding="utf-8")
    paths["config_file"] = str(outro)
    assert acao(acao="completar") == 0
    assert "lyrics_auto_translation = false" in outro.read_text(encoding="utf-8")


def test_preferencias_lista_traducao_automatica_com_aviso():
    itens = [i for i in cli._PREFERENCIAS if i["chave"] == "lyrics_auto_translation"]
    assert len(itens) == 1
    assert "Google Tradutor web não oficial" in itens[0]["rotulo"]
    assert "linhas da letra enviadas ao Google" in itens[0]["rotulo"]
    assert itens[0]["opcoes"][0] == ("false", "Não")  # padrão Não primeiro


def test_flag_nos_downloads_e_no_retroativo():
    parser = build_parser()
    assert parser.parse_args(["dl", "https://tidal.com/track/1"]).lyrics_auto_translation is False
    args = parser.parse_args(["dl", "--lyrics-auto-translation", "https://tidal.com/track/1"])
    assert args.lyrics_auto_translation is True
    st = TidalDLSettings()
    st.apply_args(args)
    assert st.lyrics_auto_translation is True
    assert parser.parse_args(["lyrics", "--lyrics-auto-translation"]).lyrics_auto_translation is True
    # Retroativo: flag vence o config sem tocar as settings originais.
    original = TidalDLSettings()
    efetivo = lyrics_cmd._settings_efetivo(
        SimpleNamespace(lyrics_providers=None, lyrics_auto_translation=True), original
    )
    assert efetivo.lyrics_auto_translation is True
    assert original.lyrics_auto_translation is False


# ---------------------------------------------------------------------------
# Assistente: [ Não ] Sim, aviso, preservação e letras desligadas
# ---------------------------------------------------------------------------


def _etapa(monkeypatch, st, respostas):
    fila = iter(respostas)
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(fila))
    assistente._etapa_preferencias(st)


def test_assistente_padrao_nao_com_aviso(monkeypatch, capsys):
    st = TidalDLSettings()
    _etapa(
        monkeypatch, st, ["", "", "", "", "", "", "", "", ""]
    )  # letras, automática, formato, local, layout tradução, capa, lixeira, paralelos, layout
    out = capsys.readouterr().out
    assert "Google Tradutor web não oficial" in out
    assert "linhas da letra são enviadas ao Google" in out
    assert "nenhuma fonte traz tradução humana" in out
    assert "Tradução automática: [ Não ] Sim" in out
    assert st.lyrics is True and st.lyrics_auto_translation is False


def test_assistente_sim_e_reconfiguracao_preserva(monkeypatch, capsys):
    st = TidalDLSettings()
    _etapa(monkeypatch, st, ["", "s", "", "", "", "", "", "", ""])
    assert st.lyrics_auto_translation is True
    # Reconfigurar com Enter preserva o sim já gravado.
    _etapa(monkeypatch, st, ["", "", "", "", "", "", "", "", ""])
    out = capsys.readouterr().out
    assert "Tradução automática: [ Sim ] Não" in out
    assert st.lyrics_auto_translation is True
    # E dá para desligar explicitamente.
    _etapa(monkeypatch, st, ["", "n", "", "", "", "", "", "", ""])
    assert st.lyrics_auto_translation is False


def test_assistente_sem_letras_nao_pergunta_e_desliga(monkeypatch, capsys):
    st = TidalDLSettings(lyrics=True, lyrics_auto_translation=True)
    _etapa(monkeypatch, st, ["n", "", "", "", ""])  # sem letras, capa animada, lixeira, paralelos, layout
    out = capsys.readouterr().out
    assert "Tradução automática:" not in out
    assert st.lyrics is False and st.lyrics_auto_translation is False


# ---------------------------------------------------------------------------
# Núcleo antigo: OpcoesLetra frozen sem o campo não quebra
# ---------------------------------------------------------------------------


def test_opcoes_com_nucleo_publicado_sem_campo():
    opcoes = ly.opcoes_de_settings(TidalDLSettings(lyrics_auto_translation=True))
    assert opcoes.lyrics_auto_translation is True
    opcoes = ly.opcoes_de_settings(TidalDLSettings())
    assert opcoes.lyrics_auto_translation is False


def test_opcoes_com_slots_sem_campo_nao_quebra(monkeypatch):
    @dataclass(frozen=True, slots=True)
    class OpcoesAntiga:
        lyrics_providers: tuple = ()
        lyrics_word_sync: bool = False
        lyrics_translation_lang: str = "pt"

    import ultra_core.letras.provedores as provedores

    monkeypatch.setattr(provedores, "OpcoesLetra", OpcoesAntiga)
    opcoes = ly.opcoes_de_settings(TidalDLSettings(lyrics_auto_translation=True))
    assert opcoes.lyrics_translation_lang == "pt-BR"  # padrão novo, sem erro


def test_candidata_automatica_marca_resultado_e_comentario():
    candidata = SimpleNamespace(
        text="[00:01.00] hello\n[00:01.00] (olá)",
        source="LRCLIB",
        synchronized=True,
        bilingual=True,
        language="en+pt",
        auto_translation=True,
    )

    class Engine:
        def buscar(self, *args):
            return candidata

        def close(self):
            pass

    buscador = ly.BuscadorLetras(engine=Engine())
    resultado = asyncio.run(buscador.buscar(resposta_tidal={}, artist="A", title="T"))
    assert resultado.bilingual is True and resultado.traducao_automatica is True
    linha = ly.linha_comentario_letra(
        resultado.source,
        synced=True,
        language=resultado.language,
        bilingual=True,
        traducao_automatica=True,
    )
    assert linha.count("tradução automática") == 1
    # Fonte já marcada pelo núcleo não duplica a marca.
    linha2 = ly.linha_comentario_letra(
        "LRCLIB (tradução automática)", synced=True, language="en+pt", bilingual=True
    )
    assert linha2.count("tradução automática") == 1


# ---------------------------------------------------------------------------
# Retroativo: automática não é humana, upgrade só p/ humana, nunca rebaixa
# ---------------------------------------------------------------------------

LETRA_AUTO = "[00:01.00] hello\n[00:01.00] (olá)"
COMENTARIO_AUTO = "Fonte: Tidal\nLetra: LRCLIB (sincronizada, bilíngue EN+PT, tradução automática)"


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


def _semear_automatica(tmp_path):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        path,
        {
            "TITLE": "Faixa",
            "ARTIST": "Artista",
            "ALBUM": "Álbum",
            "LYRICS": LETRA_AUTO,
            "UNSYNCEDLYRICS": "hello\nolá",
            "LYRICS_SOURCE": "LRCLIB",
            "LYRICS_LANG": "en+pt",
            "LYRICS_BILINGUAL": "1",
            "COMMENT": COMENTARIO_AUTO,
        },
    )
    _semear_cru(path, {"UNSYNCEDLYRICS": "hello\nolá"})
    return path


def _args_retro(tmp_path, **kwargs):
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
    return SimpleNamespace(**base)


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


def _rodar_retro(tmp_path, monkeypatch, resultado, **kwargs):
    monkeypatch.setattr(lyrics_cmd.lyrics, "BuscadorLetras", _BuscadorFixo)
    _BuscadorFixo.resultado = resultado
    _BuscadorFixo.buscas = 0
    return asyncio.run(
        cmd_lyrics(
            _args_retro(tmp_path, **kwargs),
            directory=str(tmp_path),
            settings=TidalDLSettings(max_workers=1, lyrics_location="ambos"),
            journal_base=str(tmp_path / "cfg"),
            http=object(),
        )
    )


def test_retro_troca_automatica_por_humana(tmp_path, monkeypatch):
    path = _semear_automatica(tmp_path)
    assert read_audio_info(path).comment == COMENTARIO_AUTO
    humana = ly.ResultadoLetra(
        "hello\nolá humana",
        "[00:01.00] hello\n[00:01.00] (olá humana)",
        "Musixmatch",
        language="en+pt",
        bilingual=True,
    )
    assert _rodar_retro(tmp_path, monkeypatch, humana) == 0
    lidas = ler_tags(path)
    assert "olá humana" in lidas["LYRICS"][0]
    assert lidas["LYRICS_SOURCE"] == ["Musixmatch"]
    assert "tradução automática" not in lidas["COMMENT"][0]
    assert (tmp_path / "a.lrc").exists()


@pytest.mark.parametrize(
    "resultado",
    [
        ly.ResultadoLetra(),  # vazio nunca apaga o gravado
        ly.ResultadoLetra("hello", "[00:01.00] hello", "LRCLIB", language="en"),  # sem tradução
        ly.ResultadoLetra(  # automática de novo não troca
            "hello\nolá de novo",
            "[00:01.00] hello\n[00:01.00] (olá de novo)",
            "LRCLIB",
            language="en+pt",
            bilingual=True,
            traducao_automatica=True,
        ),
    ],
)
def test_retro_nunca_rebaixa_automatica(tmp_path, monkeypatch, resultado):
    path = _semear_automatica(tmp_path)
    assert _rodar_retro(tmp_path, monkeypatch, resultado) == 0
    lidas = ler_tags(path)
    assert lidas["LYRICS"] == [LETRA_AUTO]
    # Sem escrita nova (nada rebaixado), o existente fica inteiro:
    # plano só sai quando uma sincronizada substituta é gravada.
    assert lidas["UNSYNCEDLYRICS"] == ["hello\nolá"]
    assert lidas["COMMENT"] == [COMENTARIO_AUTO]
    # Destino ausente pode ser preenchido sem rebaixar o áudio: só o
    # resultado vazio não cria .lrc nenhum.
    assert (tmp_path / "a.lrc").exists() is bool(resultado.lrc)


def test_retro_humana_existente_nao_busca(tmp_path, monkeypatch):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        path,
        {
            "TITLE": "Faixa",
            "ARTIST": "Artista",
            "LYRICS": LETRA_AUTO,
            "LYRICS_BILINGUAL": "1",
            "LYRICS-PT": "[00:01.000]olá",
            "COMMENT": "Letra: Musixmatch (sincronizada, bilíngue EN+PT, LYRICS-PT)",
        },
    )
    (tmp_path / "a.lrc").write_text("[by:Musixmatch]\n[la:en+pt]\n" + LETRA_AUTO + "\n", encoding="utf-8")
    humana = ly.ResultadoLetra("x", "[00:01.00] x", "LRCLIB", language="en+pt", bilingual=True)
    assert _rodar_retro(tmp_path, monkeypatch, humana) == 0
    assert _BuscadorFixo.buscas == 0
    assert ler_tags(path)["LYRICS"] == [LETRA_AUTO]


def test_write_lyrics_automatica_marca_comment(tmp_path):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(path, {"TITLE": "Faixa", "ARTIST": "Artista"})
    write_lyrics(
        path,
        "hello\nolá",
        LETRA_AUTO,
        "LRCLIB",
        "en+pt",
        True,
        traducao_automatica=True,
    )
    lidas = ler_tags(path)
    assert "tradução automática" in lidas["COMMENT"][0]
    assert lidas["LYRICS_BILINGUAL"] == ["1"]


# ---------------------------------------------------------------------------
# Apontamentos do devin-ai no PR: .lrc, watch, plana bilíngue, dry-run
# ---------------------------------------------------------------------------


def test_retro_so_lrc_nunca_rebaixa_e_humana_atualiza(tmp_path, monkeypatch):
    path = _semear_automatica(tmp_path)
    lrc = tmp_path / "a.lrc"
    lrc.write_text("[by:LRCLIB (tradução automática)]\n[la:en+pt]\n" + LETRA_AUTO + "\n", encoding="utf-8")
    settings = TidalDLSettings(max_workers=1, embed_lyrics=False)
    sem_traducao = ly.ResultadoLetra("hello", "[00:01.00] hello", "LRCLIB", language="en")
    monkeypatch.setattr(lyrics_cmd.lyrics, "BuscadorLetras", _BuscadorFixo)
    _BuscadorFixo.resultado = sem_traducao
    assert (
        asyncio.run(
            cmd_lyrics(
                _args_retro(tmp_path),
                directory=str(tmp_path),
                settings=settings,
                journal_base=str(tmp_path / "cfg"),
                http=object(),
            )
        )
        == 0
    )
    assert "olá" in lrc.read_text(encoding="utf-8")  # .lrc bilíngue preservado
    humana = ly.ResultadoLetra(
        "hello\nolá humana",
        "[00:01.00] hello\n[00:01.00] (olá humana)",
        "Musixmatch",
        language="en+pt",
        bilingual=True,
    )
    _BuscadorFixo.resultado = humana
    assert (
        asyncio.run(
            cmd_lyrics(
                _args_retro(tmp_path),
                directory=str(tmp_path),
                settings=settings,
                journal_base=str(tmp_path / "cfg"),
                http=object(),
            )
        )
        == 0
    )
    assert "olá humana" in lrc.read_text(encoding="utf-8")
    assert "tradução automática" not in lrc.read_text(encoding="utf-8")
    assert ler_tags(path)["LYRICS"] == [LETRA_AUTO]  # áudio intocado no modo só .lrc


def test_retro_lrc_marcado_sem_embutida_nao_rebaixa(tmp_path, monkeypatch):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(path, {"TITLE": "Faixa", "ARTIST": "Artista"})
    lrc = tmp_path / "a.lrc"
    original = "[by:LRCLIB (tradução automática)]\n[la:en+pt]\n" + LETRA_AUTO + "\n"
    lrc.write_text(original, encoding="utf-8")
    sem_traducao = ly.ResultadoLetra("hello", "[00:01.00] hello", "LRCLIB", language="en")
    assert _rodar_retro(tmp_path, monkeypatch, sem_traducao) == 0
    assert lrc.read_text(encoding="utf-8") == original  # .lrc protegido
    assert ler_tags(path)["LYRICS"] == ["[00:01.00] hello"]  # embutida ausente preenchida


def test_conteudo_lrc_marca_traducao_automatica():
    conteudo = ly.conteudo_arquivo_lrc(LETRA_AUTO, "LRCLIB", "en+pt", traducao_automatica=True)
    assert conteudo.startswith("[by:LRCLIB (tradução automática)]")
    assert "tradução automática" not in ly.conteudo_arquivo_lrc(LETRA_AUTO, "LRCLIB", "en+pt")


def test_plana_bilingue_deriva_da_candidata():
    candidata = SimpleNamespace(
        text="[00:01.00] hello\n[00:01.00] (olá)",
        source="LRCLIB",
        synchronized=True,
        bilingual=True,
        language="en+pt",
        auto_translation=True,
    )

    class Engine:
        def buscar(self, *args):
            return candidata

        def close(self):
            pass

    buscador = ly.BuscadorLetras(engine=Engine())
    resultado = asyncio.run(buscador.buscar(resposta_tidal={"lyrics": "hello"}, artist="A", title="T"))
    assert resultado.plain == "hello\n(olá)"


def test_watch_passa_flag_e_settings(tmp_path, monkeypatch):
    from tidal_dl import watcher

    capturado = {}

    async def cmd_lyrics_falso(args, *, directory, settings=None, **kwargs):
        capturado["args"] = args
        capturado["directory"] = directory
        capturado["settings"] = settings
        return 0

    monkeypatch.setattr(lyrics_cmd, "cmd_lyrics", cmd_lyrics_falso)
    settings = TidalDLSettings()
    asyncio.run(watcher._processar_letras(str(tmp_path), settings=settings, lyrics_auto_translation=True))
    assert capturado["args"].lyrics_auto_translation is True
    assert capturado["settings"] is settings

    # E o cmd_watch monta o processamento com a flag do parser.
    async def watch_falso(root, processar=None):
        await processar(root)

    monkeypatch.setattr(watcher, "watch_directory", watch_falso)
    capturado.clear()
    rc = asyncio.run(
        watcher.cmd_watch(
            SimpleNamespace(DIR=str(tmp_path), lyrics_auto_translation=True),
            directory=str(tmp_path),
            settings=settings,
        )
    )
    assert rc == 0
    assert capturado["args"].lyrics_auto_translation is True
    assert capturado["settings"] is settings
    assert build_parser().parse_args(["watch", "--lyrics-auto-translation"]).lyrics_auto_translation


def test_dry_run_comando_sugerido_preserva_flag(tmp_path, monkeypatch, capsys):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(path, {"TITLE": "Faixa", "ARTIST": "Artista"})
    automatica = ly.ResultadoLetra(
        "hello\nolá",
        LETRA_AUTO,
        "LRCLIB",
        language="en+pt",
        bilingual=True,
        traducao_automatica=True,
    )
    assert _rodar_retro(tmp_path, monkeypatch, automatica, dry_run=True, lyrics_auto_translation=True) == 0
    out = capsys.readouterr().out
    # Igual ao qobuz: a sugestão é repetir o mesmo comando sem --dry-run
    # (a flag de tradução já estava nele).
    assert "Para aplicar de verdade: mesmo comando, sem --dry-run" in out


def test_retro_embutida_humana_com_lrc_automatico_so_troca_lrc(tmp_path, monkeypatch):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        path,
        {
            "TITLE": "Faixa",
            "ARTIST": "Artista",
            "LYRICS": "[00:01.00] hello\n[00:01.00] (olá humana antiga)",
            "LYRICS_BILINGUAL": "1",
            "LYRICS-PT": "[00:01.000]olá",
            "COMMENT": "Letra: Musixmatch (sincronizada, bilíngue EN+PT, LYRICS-PT)",
        },
    )
    lrc = tmp_path / "a.lrc"
    lrc.write_text("[by:LRCLIB (tradução automática)]\n[la:en+pt]\n" + LETRA_AUTO + "\n", encoding="utf-8")
    humana = ly.ResultadoLetra(
        "hello\nolá nova",
        "[00:01.00] hello\n[00:01.00] (olá nova)",
        "BiniLyrics",
        language="en+pt",
        bilingual=True,
    )
    assert _rodar_retro(tmp_path, monkeypatch, humana) == 0
    assert "olá humana antiga" in ler_tags(path)["LYRICS"][0]  # embutida humana intacta
    assert "olá nova" in lrc.read_text(encoding="utf-8")  # só o .lrc trocou


def test_retro_so_lrc_ausente_nao_e_bloqueado_pela_marca_no_audio(tmp_path, monkeypatch):
    _semear_automatica(tmp_path)
    sem_traducao = ly.ResultadoLetra("hello", "[00:01.00] hello", "LRCLIB", language="en")
    monkeypatch.setattr(lyrics_cmd.lyrics, "BuscadorLetras", _BuscadorFixo)
    _BuscadorFixo.resultado = sem_traducao
    assert (
        asyncio.run(
            cmd_lyrics(
                _args_retro(tmp_path),
                directory=str(tmp_path),
                settings=TidalDLSettings(max_workers=1, embed_lyrics=False),
                journal_base=str(tmp_path / "cfg"),
                http=object(),
            )
        )
        == 0
    )
    assert "hello" in (tmp_path / "a.lrc").read_text(encoding="utf-8")


def test_watch_passa_api_e_avisa_sem_fonte(tmp_path, monkeypatch, capsys):
    from tidal_dl import watcher

    capturado = {}

    async def cmd_lyrics_falso(args, *, directory, settings=None, api=None, http=None, **kwargs):
        capturado.update(api=api, http=http)
        return 0

    monkeypatch.setattr(lyrics_cmd, "cmd_lyrics", cmd_lyrics_falso)
    api, http = object(), object()
    asyncio.run(watcher._processar_letras(str(tmp_path), api=api, http=http))
    assert capturado == {"api": api, "http": http}

    async def watch_falso(root, processar=None):
        return None

    monkeypatch.setattr(watcher, "watch_directory", watch_falso)
    rc = asyncio.run(
        watcher.cmd_watch(
            SimpleNamespace(DIR=str(tmp_path)),
            directory=str(tmp_path),
            settings=TidalDLSettings(lyrics_fallback=False),
        )
    )
    assert rc == 0
    assert "sem letra" in capsys.readouterr().out


def test_retro_revisita_automatica_preserva_lrc_manual(tmp_path, monkeypatch):
    path = _semear_automatica(tmp_path)
    lrc = tmp_path / "a.lrc"
    manual = "[00:01.500] hello\n"
    lrc.write_text(manual, encoding="utf-8")
    sem_traducao = ly.ResultadoLetra("hello", "[00:01.00] hello", "LRCLIB", language="en")
    assert _rodar_retro(tmp_path, monkeypatch, sem_traducao) == 0
    assert lrc.read_text(encoding="utf-8") == manual
    assert ler_tags(path)["LYRICS"] == [LETRA_AUTO]
    humana = ly.ResultadoLetra(
        "hello\nolá humana",
        "[00:01.00] hello\n[00:01.00] (olá humana)",
        "Musixmatch",
        language="en+pt",
        bilingual=True,
    )
    assert _rodar_retro(tmp_path, monkeypatch, humana) == 0
    assert "olá humana" in ler_tags(path)["LYRICS"][0]  # áudio trocou
    assert lrc.read_text(encoding="utf-8") == manual  # .lrc manual preservado


def test_api_retro_falha_de_rede_degrada_sem_api(tmp_path, monkeypatch):
    from tidal_dl.rede.net import NetworkError

    fechado = []

    class HttpFalso:
        async def aclose(self):
            fechado.append(True)

    class ApiFalsa:
        def __init__(self, http, creds, on_refresh=None):
            pass

        async def ensure_token(self):
            raise NetworkError("sem rede")

    monkeypatch.setattr(cli, "create_client", lambda **kwargs: HttpFalso())
    monkeypatch.setattr(cli.CredentialStore, "load", lambda self: SimpleNamespace(user_id="1"))
    import tidal_dl.api as api_mod

    monkeypatch.setattr(api_mod, "TidalAPI", ApiFalsa)
    api, http = asyncio.run(
        cli._api_retro(
            SimpleNamespace(),
            TidalDLSettings(disable_keyring=True),
            {"credentials_file": str(tmp_path / "credentials.json")},
        )
    )
    assert (api, http) == (None, None)
    assert fechado == [True]


# ---------------------------------------------------------------------------
# Reserva LrcRed local (devin #207): mesma entrega da engine do núcleo
# ---------------------------------------------------------------------------


def _ttml_reserva(idioma, versos, traducoes=None):
    blocos = ""
    if traducoes:
        itens = "".join(
            f'<translation type="subtitle" xml:lang="{lang}">'
            + "".join(f'<text for="L{i + 1}">{verso}</text>' for i, verso in enumerate(linhas))
            + "</translation>"
            for lang, linhas in traducoes.items()
        )
        blocos = (
            "<head><metadata>"
            '<iTunesMetadata xmlns="http://music.apple.com/lyric-ttml-internal">'
            f"<translations>{itens}</translations></iTunesMetadata>"
            "</metadata></head>"
        )
    tempos = ("00:00:08.130", "00:02:20.000")
    corpo = "".join(
        f'<p begin="{tempos[i]}" end="{tempos[i]}" itunes:key="L{i + 1}">{verso}</p>'
        for i, verso in enumerate(versos)
    )
    return (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
        f'xml:lang="{idioma}">{blocos}<body><div>{corpo}</div></body></tt>'
    )


def _rodar_reserva_lrcred(monkeypatch, ttml, *, auto, traducao="pt", candidatas=None, lang="pt-BR"):
    """Cascata rejeita (duração), reserva recupera; tradutor é simulado."""
    import ultra_core.letras.engine as engine_mod
    from ultra_core.http_resiliente import tempo_restante_orcamento

    chamadas = []

    def traduzir_falso(session, text, destino, **kwargs):
        chamadas.append(
            {
                "session": session,
                "text": text,
                "destino": destino,
                "restante": tempo_restante_orcamento(),
            }
        )
        if traducao is None:
            return None
        return SimpleNamespace(
            lrc="[00:08.130]Eu prometi meu coração a você esta noite\n"
            "[02:20.000]De novo e de novo ficarei com você",
            idioma_origem="en" if "promised" in text else "es",
            idioma_destino=destino,
        )

    monkeypatch.setattr(engine_mod, "traduzir_lrc_automatico", traduzir_falso)
    settings = TidalDLSettings(
        lyrics_providers="lrcred", lyrics_auto_translation=auto, lyrics_translation_lang=lang
    )
    sessao = object()
    engine = ly._criar_engine(settings, session=sessao)
    fila = list(candidatas or [])
    engine.buscar = lambda *args, **kwargs: fila.pop(0) if fila else None

    class _Http:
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
                                "album": "PRISCILLA",
                                "isrc": "BRABC2600001",
                                "duration": 148,
                            }
                        ]
                    },
                )
            return SimpleNamespace(status=200, text=ttml, json=lambda: {})

    buscador = ly.BuscadorLetras(settings=settings, http=_Http(), engine=engine)
    try:
        resultado = asyncio.run(
            buscador.buscar(artist="PRISCILLA", title="HIGH", album="PRISCILLA", duration=132)
        )
    finally:
        buscador.fechar()
    return resultado, chamadas, sessao


_TTML_EN = _ttml_reserva(
    "en",
    ["I have promised you my heart tonight", "Again and again I will stay with you"],
)
_TTML_ES_EN = _ttml_reserva(
    "es",
    ["Te he prometido mi corazón esta noche", "Una y otra vez me quedaré contigo"],
    {"en-US": ["I have promised you my heart tonight", "Again and again I will stay with you"]},
)


def test_reserva_lrcred_opt_in_traduz_pela_entrega_do_nucleo(monkeypatch):
    # devin #207: monolíngue recuperada + opt-in = bilíngue automática,
    # mesma sessão/orçamento da engine, estruturada/campo/TTML juntos.
    resultado, chamadas, sessao = _rodar_reserva_lrcred(monkeypatch, _TTML_EN, auto=True)
    assert len(chamadas) == 1
    assert chamadas[0]["session"] is sessao
    assert chamadas[0]["destino"] == "pt-br"
    assert 0 < chamadas[0]["restante"] <= ly.LYRICS_NETWORK_BUDGET
    assert resultado.source == "LrcRed"
    assert resultado.bilingual is True and resultado.traducao_automatica is True
    assert resultado.language == "en+pt-br"  # região do destino preservada
    assert "[00:08.130]I have promised" in (resultado.lrc or "")
    assert "Eu prometi meu coração" in (resultado.lrc or "")
    assert "Eu prometi meu coração" in resultado.plain
    assert resultado.campo_traducao == "LYRICS-PT"
    assert "Eu prometi meu coração" in resultado.texto_traducao
    assert "Eu prometi meu coração" in resultado.ttml


def test_reserva_lrcred_sem_opt_in_nunca_chama_google(monkeypatch):
    resultado, chamadas, _sessao = _rodar_reserva_lrcred(monkeypatch, _TTML_EN, auto=False)
    assert chamadas == []
    assert resultado.bilingual is False and resultado.traducao_automatica is False
    assert resultado.lrc is not None and "promised" in resultado.lrc


def test_reserva_lrcred_pt_humana_vence_sem_google(monkeypatch):
    ttml = _ttml_reserva(
        "en",
        ["I have promised you my heart tonight", "Again and again I will stay with you"],
        {"pt-BR": ["Prometi meu coração a você esta noite", "De novo ficarei com você"]},
    )
    resultado, chamadas, _sessao = _rodar_reserva_lrcred(monkeypatch, ttml, auto=True)
    assert chamadas == []
    assert resultado.bilingual is True and resultado.traducao_automatica is False
    assert resultado.language == "en+pt-br"
    assert "Prometi meu coração" in (resultado.lrc or "")


def test_reserva_lrcred_hierarquia_pt_auto_sobre_en_humana(monkeypatch):
    # ES+EN humana no TTML: sem opt-in vale a EN; com opt-in, PT
    # automática vence; Google falhando, volta p/ a EN humana.
    sem_opt_in, chamadas, _ = _rodar_reserva_lrcred(monkeypatch, _TTML_ES_EN, auto=False)
    assert chamadas == []
    assert sem_opt_in.bilingual is True and sem_opt_in.traducao_automatica is False
    assert sem_opt_in.language == "es+en-us"

    com_opt_in, chamadas, _ = _rodar_reserva_lrcred(monkeypatch, _TTML_ES_EN, auto=True)
    assert len(chamadas) == 1
    assert com_opt_in.bilingual is True and com_opt_in.traducao_automatica is True
    assert com_opt_in.language == "es+pt-br"

    google_falhou, chamadas, _ = _rodar_reserva_lrcred(monkeypatch, _TTML_ES_EN, auto=True, traducao=None)
    assert len(chamadas) == 1
    assert google_falhou.bilingual is True and google_falhou.traducao_automatica is False
    assert google_falhou.language == "es+en-us"


def test_reserva_en_humana_nao_vence_pt_automatica_da_forte(monkeypatch):
    # Cascata do alvo monolíngue ES + reserva EN humana: a forte
    # ainda é conferida e a PT automática opt-in (nível maior)
    # vence; sem opt-in, a EN humana continua vencendo a monolíngue.
    def candidata(text, language, bilingual=False):
        return SimpleNamespace(
            text=text,
            source="Musixmatch",
            synchronized=True,
            bilingual=bilingual,
            language=language,
            estruturada=None,
        )

    es = "[00:01.00]Te he prometido mi corazón esta noche"
    es_en = es + "\n[00:01.00]I have promised you my heart tonight"
    ttml_es = _ttml_reserva(
        "es",
        ["Te he prometido mi corazón esta noche", "Una y otra vez me quedaré contigo"],
    )
    com_opt_in, chamadas, _ = _rodar_reserva_lrcred(
        monkeypatch,
        ttml_es,
        auto=True,
        candidatas=[candidata(es, "es"), candidata(es_en, "es+en", bilingual=True)],
    )
    assert len(chamadas) == 1
    assert com_opt_in.source == "LrcRed" and com_opt_in.traducao_automatica is True
    assert com_opt_in.language == "es+pt-br"

    sem_opt_in, chamadas, _ = _rodar_reserva_lrcred(
        monkeypatch,
        ttml_es,
        auto=False,
        candidatas=[candidata(es, "es"), candidata(es_en, "es+en", bilingual=True)],
    )
    assert chamadas == []
    assert sem_opt_in.source == "Musixmatch" and sem_opt_in.language == "es+en"


def test_reserva_lrcred_alvo_vazio_so_original_sem_google(monkeypatch):
    # Alvo vazio explícito = sem tradução: nem a humana do TTML entra.
    ttml = _ttml_reserva(
        "en",
        ["I have promised you my heart tonight", "Again and again I will stay with you"],
        {"pt-BR": ["Prometi meu coração a você esta noite", "De novo ficarei com você"]},
    )
    resultado, chamadas, _ = _rodar_reserva_lrcred(monkeypatch, ttml, auto=True, lang="")
    assert chamadas == []
    assert resultado.bilingual is False and resultado.language == "en"


def test_reserva_lrcred_original_ja_no_alvo_sem_google(monkeypatch):
    ttml = _ttml_reserva(
        "pt-BR",
        ["Eu prometi meu coração a você esta noite", "De novo e de novo ficarei com você"],
    )
    resultado, chamadas, _ = _rodar_reserva_lrcred(monkeypatch, ttml, auto=True)
    assert chamadas == []
    assert resultado.bilingual is False and resultado.language == "pt-br"


def test_reserva_lrcred_engine_sem_entrega_mantem_original(monkeypatch):
    # Engine substituta/antiga sem a entrega do núcleo: degrada p/ a
    # monolíngue recuperada, sem erro e sem inventar tradução.
    settings = TidalDLSettings(lyrics_providers="lrcred", lyrics_auto_translation=True)
    engine = SimpleNamespace(buscar=lambda *args, **kwargs: None, close=lambda: None)

    class _Http:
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
                                "album": "PRISCILLA",
                                "isrc": "BRABC2600001",
                            }
                        ]
                    },
                )
            return SimpleNamespace(status=200, text=_TTML_EN, json=lambda: {})

    buscador = ly.BuscadorLetras(settings=settings, http=_Http(), engine=engine)
    resultado = asyncio.run(
        buscador.buscar(artist="PRISCILLA", title="HIGH", album="PRISCILLA", duration=132)
    )
    assert resultado.source == "LrcRed" and resultado.bilingual is False
    assert resultado.lrc is not None and "promised" in resultado.lrc
