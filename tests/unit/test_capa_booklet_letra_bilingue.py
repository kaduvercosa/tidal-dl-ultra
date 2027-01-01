"""Capa acima do booklet e rótulo BILINGUAL em todas as superfícies."""

import asyncio
from types import SimpleNamespace

from scenario import Scenario

from tidal_dl.auxiliares import atalho, events
from tidal_dl.letras import lyrics_cmd
from tidal_dl.letras.lyrics import ResultadoLetra


def run(coro):
    return asyncio.run(coro)


def _bilingue(downloader):
    async def buscar(**_kwargs):
        return ResultadoLetra(
            plain="hello\nolá",
            lrc="[00:01.00] hello\n[00:01.00] olá",
            source="Musixmatch",
            language="en+pt",
            bilingual=True,
        )

    downloader._letras.buscar = buscar
    return downloader


def test_album_capa_acima_do_booklet_antes_dos_audios(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=3, og_cover=False)
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert res.ok
    # Informação da capa primeira, acima do booklet, antes do áudio.
    assert out.index("Capa salva") < out.index("Gerando booklet...")
    assert out.index("Gerando booklet...") < out.index("Song1")
    # Nome real do arquivo no tidal, não o do qobuz.
    assert "└─ Concluído: Alb - Tracklist.txt" in out
    assert "Digital Booklet.txt" not in out


def test_booklet_falha_nao_anuncia_nem_derruba(tmp_path, monkeypatch):
    import ultra_core.auxiliares.tracklist as tracklist_core

    def explode(*_args, **_kwargs):
        raise OSError("disco cheio")

    monkeypatch.setattr(tracklist_core, "gerar_tracklist", explode)
    sc = Scenario(tmp_path, tracks=1, og_cover=False)
    album = SimpleNamespace(
        full_title="Alb",
        album_artist="Art",
        label="",
        release_date="2020-01-02",
        explicit=False,
        number_of_volumes=1,
    )
    assert sc.downloader()._gerar_tracklist(album, [], str(tmp_path)) is False


def test_download_sequencial_rotulo_bilingue(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=1, og_cover=False, max_workers=1)
    res = run(_bilingue(sc.downloader()).download_album(10))
    out = capsys.readouterr().out
    assert res.ok
    assert "BILINGUAL · sincronizadas" in out
    assert "via Musixmatch" in out


def test_download_paralelo_rotulo_bilingue(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=3, og_cover=False, max_workers=3)
    res = run(_bilingue(sc.downloader()).download_album(10))
    out = capsys.readouterr().out
    assert res.ok
    assert "BILINGUAL · sincronizadas" in out
    assert "via Musixmatch" in out


def test_download_monolingue_sem_bilingual(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=1, og_cover=False, max_workers=1)
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert res.ok
    assert "sincronizadas · só no metadata · via Tidal" in out
    assert "BILINGUAL" not in out


def test_retroativo_resumo_rotulo_bilingue_e_monolingue():
    atual_bilingue = SimpleNamespace(
        lyrics_text="[00:01.00] hello\n[00:01.00] olá",
        ttml_text="",
        lyrics_lang="en+pt",
        lyrics_bilingual=True,
        lyrics_source="Musixmatch",
        comment="",
        campo_traducao="",
    )
    assert lyrics_cmd._descricao_atual(atual_bilingue).startswith(
        "BILINGUAL · sincronizadas · via Musixmatch"
    )
    nova_monolingue = SimpleNamespace(
        language="en", bilingual=False, traducao_automatica=False, source="LRCLIB"
    )
    assert lyrics_cmd._descricao_nova(nova_monolingue, "hello", "[00:01.00] hello", "").startswith(
        "sincronizadas · via LRCLIB"
    )
    nova_bilingue = SimpleNamespace(
        language="en+pt", bilingual=True, traducao_automatica=False, source="Musixmatch"
    )
    assert lyrics_cmd._descricao_nova(
        nova_bilingue, "hello\nolá", "[00:01.00] hello\n[00:01.00] olá", ""
    ).startswith("BILINGUAL · sincronizadas · via Musixmatch")


def test_resumo_letra_mostra_destino_em_vez_de_ttml_auxiliar():
    resultado = SimpleNamespace(
        language="en+pt",
        bilingual=True,
        traducao_automatica=False,
        source="Musixmatch",
    )
    ttml_auxiliar = '<tt><body><p begin="00:00:01.000">hello</p></body></tt>'

    resumo_lrc = lyrics_cmd._descricao_nova(
        resultado,
        "hello\nolá",
        "[00:01.00] hello\n[00:01.00] olá",
        ttml_auxiliar,
        destinos_saida=["LRC embutida"],
    )
    assert "saída: LRC embutida" in resumo_lrc
    assert "TTML" not in resumo_lrc

    resumo_arquivo = lyrics_cmd._descricao_nova(
        resultado,
        "hello\nolá",
        "[00:01.00] hello\n[00:01.00] olá",
        ttml_auxiliar,
        destinos_saida=[".lrc"],
    )
    assert "saída: .lrc" in resumo_arquivo
    assert "TTML" not in resumo_arquivo


def test_atalho_etapa_bilingue_cabe_em_32():
    assert atalho.etapa_letra("Musixmatch", True, bilingue=True) == "Musixmatch BILINGUAL sync"
    assert atalho.etapa_letra("Musixmatch", False, bilingue=True) == "Musixmatch BILINGUAL sem sync"
    assert atalho.etapa_letra("", True, bilingue=True) == "BILINGUAL sincronizada"
    assert atalho.etapa_letra("LrcRed", True) == "LrcRed - sincronizada"
    for etapa in (
        atalho.etapa_letra("Musixmatch", True, bilingue=True),
        atalho.etapa_letra("Musixmatch", False, bilingue=True),
        atalho.etapa_letra("", True, bilingue=True),
    ):
        assert len(etapa) <= 32


def test_atalho_evento_bilingue_vira_tela():
    agora = [0.0]
    a = atalho.Atalho(executar=lambda _cmd: 0, relogio=lambda: agora[0])
    events.assinar(a.ao_evento)
    try:
        events.lancamento_iniciado("/m/A", "album", "Disco", "Artista", "1", 3)
        events.faixa_fase("/m/A", 1, "t1", "Um", "baixando")
        events.faixa_fase("/m/A", 1, "t1", "Um", "letra_sync_bilingue", "Musixmatch")
        events.faixa("/m/A", 1, "t1", "Um", "Artista", "concluido")
        assert a.titulo() == "[01/03] Um - Download"
        agora[0] += atalho.TELA_ETAPA_S
        titulo = a.titulo()
        # Etapa longa sacrifica nome/cabeça, nunca corta a etapa
        # (mesma regra de `Musixmatch - não sincronizada`).
        assert titulo == "Musixmatch BILINGUAL sync"
        assert len(titulo) <= 32
    finally:
        events.desassinar(a.ao_evento)
