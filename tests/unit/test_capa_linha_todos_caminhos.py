"""Linha da capa uma vez por álbum, antes do áudio, em todo caminho.

Foto do Eduardo (single Kali Uchis/KAROL G pela fila): painel,
baixando, áudio, montando, letras, qualidade, concluído, booklet e
resumo -- sem linha da capa. O furo: ``cover.jpg`` já existente (ou
só embutida, ou sem capa) não anunciava nada, e a origem Apple saía
como ``Apple/iTunes`` em vez do ``Apple (HQ)`` do qobuz.
"""

import asyncio
import os

from scenario import Scenario


def run(coro):
    return asyncio.run(coro)


def _linhas_capa(out):
    return [
        linha
        for linha in out.splitlines()
        if "Capa salva" in linha
        or "Pulando cover art" in linha
        or "Capa embutida" in linha
        or "Capa do álbum" in linha
        or "Capa reutilizada" in linha
        or "Pulando capa:" in linha
    ]


def test_single_album_cover_existente_nomeia_antes_booklet_e_audio(tmp_path, capsys):
    # Reproduz a foto: single (álbum de 1 faixa) com cover.jpg de
    # rodada anterior na pasta -- a linha some sem o conserto.
    sc = Scenario(tmp_path, tracks=1, og_cover=False, max_workers=1)
    res = run(sc.downloader().download_album(10))
    assert res.ok
    capsys.readouterr()
    # Segunda rodada na mesma pasta, sem banco: faixa e cover existem.
    sc2 = Scenario(tmp_path, tracks=1, og_cover=False, max_workers=1)
    res2 = run(sc2.downloader().download_album(10))
    out = capsys.readouterr().out
    assert res2.ok
    assert _linhas_capa(out) == ["[=] Pulando cover art: cover.jpg (Já baixado)"] or (
        out.count("Pulando cover art: cover.jpg (Já baixado)") == 1
    )
    # Banco pula o álbum inteiro: capa nomeada antes do "Pulando".
    assert out.index("Pulando cover art") < out.index("Pulando: Art - Alb")


def test_album_cover_existente_faixa_faltando_uma_linha(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=2, og_cover=False, max_workers=1)
    res = run(sc.downloader().download_album(10))
    assert res.ok
    pasta = res.folder
    capsys.readouterr()
    # Apaga uma faixa, mantém o cover.jpg: retry/download de novo.
    flacs = sorted(
        os.path.join(raiz, nome)
        for raiz, _dirs, nomes in os.walk(pasta)
        for nome in nomes
        if nome.endswith(".flac")
    )
    os.remove(flacs[0])
    sc2 = Scenario(tmp_path, tracks=2, og_cover=False, max_workers=1)
    downloader2 = sc2.downloader()
    downloader2.db_path = ""
    res2 = run(downloader2.download_album(10))
    out = capsys.readouterr().out
    assert res2.ok
    assert out.count("Pulando cover art: cover.jpg (Já baixado)") == 1
    assert "Capa salva" not in out
    if "Gerando booklet" in out:
        assert out.index("Pulando cover art") < out.index("Gerando booklet")
    assert out.index("Pulando cover art") < out.index("Baixando:")


def test_faixa_avulsa_capa_salva_apple_hq_antes_do_audio(tmp_path, monkeypatch, capsys):
    import tidal_dl.downloads.downloader as dl_mod

    async def apple_ok(**_kwargs):
        return "https://apple/capa.jpg", "apple", ""

    async def baixar_apple(self, _url):
        return b"\xff\xd8\xff" + b"a" * 40, "", ""

    monkeypatch.setattr(dl_mod, "get_apple_hq_cover", apple_ok)
    monkeypatch.setattr(dl_mod.Downloader, "_baixar_capa_apple", baixar_apple)
    sc = Scenario(tmp_path, tracks=1, og_cover=True, max_workers=1)
    res = run(sc.downloader().download_track(1))
    out = capsys.readouterr().out
    assert res.ok
    assert out.count("[+] Capa salva   cover.jpg · Apple (HQ)") == 1
    assert "Apple/iTunes" not in out
    assert out.index("Capa salva") < out.index("Baixando:")
    # Painel primeiro: a linha nunca sai antes dele.
    assert out.index("FAIXA") < out.index("Capa salva")
    # Exatamente um branco entre a borda do painel e a capa salva:
    # nem agarrada na caixa, nem respiro duplo.
    linhas = out.splitlines()
    capa = next(i for i, linha in enumerate(linhas) if "Capa salva" in linha)
    fim = max(i for i, linha in enumerate(linhas[:capa]) if linha.startswith("╰"))
    assert capa == fim + 2 and not linhas[fim + 1].strip()


def test_album_sem_cover_sol_so_embutida_nomeia_origem(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=2, og_cover=False, save_cover_file=False)
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert res.ok
    assert out.count("Capa embutida · Tidal") == 1
    assert "Capa salva" not in out
    assert out.index("Capa embutida") < out.index("Gerando booklet")


def test_album_sem_nenhuma_capa_avisa_uma_vez(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=2, og_cover=False)
    for lado in (80, 160, 320, 640, 750, 1080, 1280):
        sc.backend.files.pop(f"https://resources.tidal.com/images/aa/bb/cc/{lado}x{lado}.jpg", None)
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert not res.ok and res.incompletudes == ["sem cover.jpg"]
    assert all(t.restantes == ["sem capa embutida"] for t in res.tracks)
    assert out.count("Pulando capa: nenhuma fonte disponível") == 1
    assert out.index("Pulando capa:") < out.index("Gerando booklet")


def test_playlist_comum_uma_faixa_por_album_nomeia_capa(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=1, og_cover=False, max_workers=1)
    res = run(sc.downloader().download_playlist("pl-1"))
    out = capsys.readouterr().out
    assert res.ok
    assert out.count("Capa do álbum Alb · Tidal") == 1
    assert out.index("Capa do álbum") < out.index("Baixando:")


def test_playlist_como_albuns_cover_existente_uma_linha(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=2, og_cover=False, playlist_as_albums=True)
    res = run(sc.downloader().download_playlist("pl-1"))
    assert res.ok
    capsys.readouterr()
    sc2 = Scenario(tmp_path, tracks=2, og_cover=False, playlist_as_albums=True)
    res2 = run(sc2.downloader().download_playlist("pl-1"))
    out = capsys.readouterr().out
    assert res2.ok
    assert out.count("Pulando cover art: cover.jpg (Já baixado)") == 1
    assert "Capa salva" not in out
    assert "Capa reutilizada" not in out


def test_sem_capa_ligada_nenhuma_linha(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=1, og_cover=False, save_cover_file=False, embed_art=False)
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert res.ok
    assert _linhas_capa(out) == []


def test_playlist_titulo_com_chaves_nao_quebra_linha_capa(tmp_path, capsys, monkeypatch):
    # Título do catálogo com chaves literais: a linha nomeia, sem
    # interpretar {Live} como campo de formatação (devin PR #196).
    import tidal_dl.downloads.downloader as dl_mod

    album_real = dl_mod.Album.from_dict

    def album_chaves(data):
        album = album_real(data)
        album.title = "Sessions {Live}"
        return album

    monkeypatch.setattr(dl_mod.Album, "from_dict", classmethod(lambda cls, data: album_chaves(data)))
    sc = Scenario(tmp_path, tracks=1, og_cover=False, max_workers=1)
    res = run(sc.downloader().download_playlist("pl-1"))
    out = capsys.readouterr().out
    assert res.ok
    assert out.count("Capa do álbum Sessions {Live} · Tidal") == 1


def test_playlist_como_albuns_sem_cover_sol_existente_nao_suprime_embutida(tmp_path, capsys):
    # --playlist-as-albums --no-cover: faixa existente não reserva a
    # linha; a faixa nova anuncia Capa embutida (devin PR #196).
    sc = Scenario(
        tmp_path, tracks=2, og_cover=False, playlist_as_albums=True, save_cover_file=False, max_workers=1
    )
    res = run(sc.downloader().download_playlist("pl-1"))
    assert res.ok
    capsys.readouterr()
    # Apaga a segunda faixa: primeira existe, segunda baixa de novo.
    import glob

    flacs = sorted(glob.glob(str(tmp_path / "**" / "*.flac"), recursive=True))
    assert len(flacs) == 2
    os.remove(flacs[1])
    sc2 = Scenario(
        tmp_path, tracks=2, og_cover=False, playlist_as_albums=True, save_cover_file=False, max_workers=1
    )
    downloader2 = sc2.downloader()
    downloader2.db_path = ""
    res2 = run(downloader2.download_playlist("pl-1"))
    out = capsys.readouterr().out
    assert res2.ok
    assert out.count("Capa embutida · Tidal") == 1
