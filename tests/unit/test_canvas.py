"""Capa animada opt-in (canvas): desenho aprovado, sem lançar versão.

Padrão desligado; ligado, grava ``canvas.mp4`` uma vez por álbum
(álbum, faixa avulsa e playlist como álbuns), sem sobrescrever o
existente e sem derrubar as músicas em falha. Sem ``videoCover``,
nada extra e sem erro.
"""

import argparse
import asyncio
import builtins
import os

from scenario import Scenario
from tidal_dl.commands import build_parser
from tidal_dl.settings import TidalDLSettings

from tidal_dl import assistente, cli
from tidal_dl.api.models import Album, Track
from tidal_dl.auxiliares.utils import animated_cover_url

CANVAS_URL = "https://resources.tidal.com/videos/dd/ee/ff/1280x1280.mp4"


def run(c):
    return asyncio.run(c)


def _canvas_de(pasta):
    with open(os.path.join(pasta, "canvas.mp4"), "rb") as fh:
        return fh.read()


def _pedidos_canvas(sc):
    return [c for c in sc.backend.calls if c[1] == CANVAS_URL]


# ---------------------------------------------------------------------------
# Modelo/URL/config/flag/assistente
# ---------------------------------------------------------------------------


def test_modelo_le_video_cover_e_url():
    album = Album.from_dict({"id": 1, "title": "A", "videoCover": "dd-ee-ff"})
    assert album.video_cover == "dd-ee-ff"
    assert Album.from_dict({"id": 1, "title": "A"}).video_cover is None
    # Formato inesperado (lista da API v2) não inventa canvas.
    assert Album.from_dict({"id": 1, "title": "A", "videoCover": []}).video_cover is None
    faixa = Track.from_dict({"id": 2, "title": "T", "album": {"id": 1, "videoCover": "dd-ee-ff"}})
    assert faixa.album_video_cover == "dd-ee-ff"
    assert animated_cover_url("dd-ee-ff") == CANVAS_URL
    assert animated_cover_url("dd-ee-ff", 640).endswith("/640x640.mp4")
    assert animated_cover_url("dd-ee-ff", 999).endswith("/1280x1280.mp4")
    assert animated_cover_url(None) is None


def test_settings_padrao_desligado_e_config_lido(tmp_path):
    assert TidalDLSettings().animated_cover is False
    cfg = tmp_path / "config.ini"
    cfg.write_text("[tidal]\nanimated_cover = true\n", encoding="utf-8")
    assert TidalDLSettings.from_config(str(cfg)).animated_cover is True
    cfg.write_text("[tidal]\nquality = 2\n", encoding="utf-8")
    assert TidalDLSettings.from_config(str(cfg)).animated_cover is False


def test_config_get_set_completar_e_preferencias(tmp_path, capsys):
    cfg = tmp_path / "config.ini"
    paths = {"config_file": str(cfg)}

    def acao(**kw):
        base = dict(acao=None, chave=None, valor=None, show=False, reset=False, nova=False, json=False)
        base.update(kw)
        return cli._cmd_config_acao(argparse.Namespace(**base), paths)

    assert acao(acao="set", chave="animated_cover", valor="true") == 0
    assert "animated_cover = true" in cfg.read_text(encoding="utf-8")
    capsys.readouterr()
    assert acao(acao="get", chave="animated_cover") == 0
    assert "true" in capsys.readouterr().out
    outro = tmp_path / "outro.ini"
    outro.write_text("[tidal]\nquality = 2\n", encoding="utf-8")
    paths["config_file"] = str(outro)
    assert acao(acao="completar") == 0
    assert "animated_cover = false" in outro.read_text(encoding="utf-8")
    itens = [i for i in cli._PREFERENCIAS if i["chave"] == "animated_cover"]
    assert len(itens) == 1 and itens[0]["opcoes"][0] == ("false", "Não")


def test_flag_liga_so():
    parser = build_parser()
    assert parser.parse_args(["dl", "https://tidal.com/track/1"]).animated_cover is False
    args = parser.parse_args(["dl", "--animated-cover", "https://tidal.com/track/1"])
    assert args.animated_cover is True
    st = TidalDLSettings()
    st.apply_args(args)
    assert st.animated_cover is True


def _etapa(monkeypatch, st, respostas):
    fila = iter(respostas)
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(fila))
    assistente._etapa_preferencias(st)


def test_assistente_padrao_nao_e_preserva(monkeypatch, capsys):
    st = TidalDLSettings()
    # letras, tradução, formato, local, layout tradução, capa, lixeira, paralelos, layout
    _etapa(monkeypatch, st, ["", "", "", "", "", "", "", "", ""])
    assert "Capa animada: [ Não ] Sim" in capsys.readouterr().out
    assert st.animated_cover is False
    _etapa(monkeypatch, st, ["", "", "", "", "", "s", "", "", ""])
    assert st.animated_cover is True
    _etapa(monkeypatch, st, ["", "", "", "", "", "", "", "", ""])  # Enter preserva
    assert "Capa animada: [ Sim ] Não" in capsys.readouterr().out
    assert st.animated_cover is True


# ---------------------------------------------------------------------------
# Download: álbum/faixa/playlist, uma vez, existente e falhas
# ---------------------------------------------------------------------------


def test_desligado_nao_baixa_canvas(tmp_path):
    sc = Scenario(tmp_path, tracks=2)
    res = run(sc.downloader().download_album(10))
    assert res.ok
    assert not os.path.exists(os.path.join(res.folder, "canvas.mp4"))
    assert _pedidos_canvas(sc) == []


def test_album_grava_canvas_uma_vez_com_aviso(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=2, animated_cover=True)
    res = run(sc.downloader().download_album(10))
    assert res.ok and all(t.success for t in res.tracks)
    assert _canvas_de(res.folder)[4:8] == b"ftyp"
    assert os.path.exists(os.path.join(res.folder, "cover.jpg"))  # capa parada intacta
    assert len(_pedidos_canvas(sc)) == 1
    assert capsys.readouterr().out.count("CAPA ANIMADA: canvas.mp4 (uma vez no álbum)") == 1


def test_faixa_avulsa_grava_canvas_na_pasta_dela(tmp_path):
    sc = Scenario(tmp_path, tracks=2, animated_cover=True)
    res = run(sc.downloader().download_track(1))
    assert res.ok and res.tracks[0].success
    assert _canvas_de(res.folder)[4:8] == b"ftyp"
    assert len(_pedidos_canvas(sc)) == 1


def test_playlist_como_albuns_agrupa_por_album(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=2, playlist_as_albums=True, animated_cover=True)
    res = run(sc.downloader().download_playlist("pl-1"))
    assert res.ok and all(t.success for t in res.tracks)
    pasta_album = os.path.dirname(res.tracks[0].path)
    assert _canvas_de(pasta_album)[4:8] == b"ftyp"
    assert len(_pedidos_canvas(sc)) == 1
    assert capsys.readouterr().out.count("CAPA ANIMADA:") == 1


def test_playlist_comum_nao_grava_canvas(tmp_path):
    # Pasta única: canvas.mp4 de álbuns diferentes colidiria no nome.
    sc = Scenario(tmp_path, tracks=2, animated_cover=True)
    res = run(sc.downloader().download_playlist("pl-1"))
    assert res.ok
    assert not os.path.exists(os.path.join(res.folder, "canvas.mp4"))
    assert _pedidos_canvas(sc) == []


def test_canvas_existente_nunca_sobrescrito_nem_baixado(tmp_path):
    sc = Scenario(tmp_path, tracks=2, animated_cover=True)
    dl = sc.downloader()
    album, _tracks, _videos = run(sc.api.get_album_with_items(10))
    pasta = dl.album_folder(album)
    os.makedirs(pasta, exist_ok=True)
    with open(os.path.join(pasta, "Canvas.MP4"), "wb") as fh:
        fh.write(b"canvas-do-dono")
    res = run(dl.download_album(10))
    assert res.ok
    variantes = [n for n in os.listdir(res.folder) if n.lower() == "canvas.mp4"]
    assert variantes == ["Canvas.MP4"]
    with open(os.path.join(res.folder, "Canvas.MP4"), "rb") as fh:
        assert fh.read() == b"canvas-do-dono"
    assert _pedidos_canvas(sc) == []


def test_sem_video_cover_nada_extra_sem_erro(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=2, animated_cover=True)
    dl = sc.downloader()
    album = Album(id=10, title="Alb")
    assert run(dl._salvar_canvas(str(tmp_path), album)) is False
    assert not os.path.exists(os.path.join(str(tmp_path), "canvas.mp4"))
    assert "capa animada" not in capsys.readouterr().out


def test_falha_de_rede_vira_aviso_e_nao_derruba(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=2, animated_cover=True)
    del sc.backend.files[CANVAS_URL]
    res = run(sc.downloader().download_album(10))
    assert res.ok and all(t.success for t in res.tracks)
    assert not os.path.exists(os.path.join(res.folder, "canvas.mp4"))
    assert capsys.readouterr().out.count("Não consegui baixar a capa animada") == 1


def test_resposta_que_nao_e_mp4_nao_vira_canvas(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=2, animated_cover=True)
    sc.backend.files[CANVAS_URL] = b"<html>erro</html>"
    res = run(sc.downloader().download_album(10))
    assert res.ok and all(t.success for t in res.tracks)
    assert not os.path.exists(os.path.join(res.folder, "canvas.mp4"))
    assert "Não consegui baixar a capa animada" in capsys.readouterr().out


def test_oserror_ao_gravar_vira_aviso_e_nao_derruba(tmp_path, monkeypatch, capsys):
    sc = Scenario(tmp_path, tracks=2, animated_cover=True)
    abrir = builtins.open

    def falso(caminho, modo="r", *args, **kwargs):
        if "canvas.mp4" in str(caminho) and any(c in str(modo) for c in "wx"):  # temporário atômico incluso
            raise PermissionError(1, "Operation not permitted (simulado)")
        return abrir(caminho, modo, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", falso)
    res = run(sc.downloader().download_album(10))
    assert res.ok and all(t.success for t in res.tracks)
    assert not os.path.exists(os.path.join(res.folder, "canvas.mp4"))
    assert capsys.readouterr().out.count("Não consegui salvar a capa animada") == 1


def test_repetir_album_ja_baixado_adiciona_canvas(tmp_path):
    # devin-ai PR #129: ativar depois e repetir não pulava o canvas.
    sc = Scenario(tmp_path, tracks=2)
    res = run(sc.downloader().download_album(10))
    assert res.ok and not os.path.exists(os.path.join(res.folder, "canvas.mp4"))
    sc.settings.animated_cover = True
    res2 = run(sc.downloader().download_album(10))
    assert res2.skipped
    assert _canvas_de(res.folder)[4:8] == b"ftyp"
    assert len(_pedidos_canvas(sc)) == 1


def test_repetir_faixa_ja_baixada_adiciona_canvas(tmp_path):
    sc = Scenario(tmp_path, tracks=2)
    res = run(sc.downloader().download_track(1))
    assert res.ok and not os.path.exists(os.path.join(res.folder, "canvas.mp4"))
    sc.settings.animated_cover = True
    res2 = run(sc.downloader().download_track(1))
    assert res2.skipped
    assert _canvas_de(res.folder)[4:8] == b"ftyp"
    assert len(_pedidos_canvas(sc)) == 1


def test_canvas_depois_do_audio_e_sem_reter_bytes(tmp_path, monkeypatch):
    # devin-ai PR #129: canvas não ocupa o espaço da música nem fica
    # retido na memória depois de gravado.
    from tidal_dl.downloader import Downloader

    sc = Scenario(tmp_path, tracks=2, animated_cover=True)
    dl = sc.downloader()
    original = Downloader._salvar_canvas
    viu_audio = []

    async def espiar(self, pasta, album):
        viu_audio.append(any(n.endswith(".flac") for n in os.listdir(pasta)))
        return await original(self, pasta, album)

    monkeypatch.setattr(Downloader, "_salvar_canvas", espiar)
    res = run(dl.download_album(10))
    assert res.ok and viu_audio == [True]
    assert dl._canvas_tasks == {}


def test_repetir_faixa_em_outro_destino_adiciona_canvas_no_original(tmp_path):
    # devin-ai PR #129 (2ª rodada): banco acha o arquivo no destino
    # original mesmo repetindo com outro --directory.
    sc = Scenario(tmp_path, tracks=2)
    res = run(sc.downloader().download_track(1))
    assert res.ok
    sc.settings.directory = str(tmp_path / "outro-destino")
    sc.settings.animated_cover = True
    res2 = run(sc.downloader().download_track(1))
    assert res2.skipped
    assert _canvas_de(res.folder)[4:8] == b"ftyp"
    assert not os.path.exists(os.path.join(str(tmp_path / "outro-destino"), "canvas.mp4"))


def test_repetir_faixa_multidisco_canvas_na_raiz(tmp_path):
    sc = Scenario(tmp_path, tracks=4, volumes=2)
    res = run(sc.downloader().download_track(3))
    assert res.ok
    sc.settings.animated_cover = True
    res2 = run(sc.downloader().download_track(3))
    assert res2.skipped
    assert _canvas_de(res.folder)[4:8] == b"ftyp"
    assert not os.path.exists(os.path.join(res.folder, "CD 02", "canvas.mp4"))


def test_raiz_do_arquivo_nao_confunde_playlist_de_mesmo_nome(tmp_path):
    # devin-ai PR #129 (3ª rodada): playlist comum indexada pelo
    # sync-db com o mesmo nome da pasta do álbum não recebe canvas.
    sc = Scenario(tmp_path, tracks=2)
    dl = sc.downloader()
    album = run(sc.api.get_album(100))
    playlist = tmp_path / "outra-raiz" / "Playlist" / "Art - Alb (2020)"
    playlist.mkdir(parents=True)
    arquivo = playlist / "01. Faixa 1.flac"
    arquivo.write_bytes(b"x")
    assert dl._raiz_album_do_arquivo(str(arquivo), album) is None
    relativa = os.path.relpath(dl.album_folder(album), sc.settings.directory)
    album_dir = tmp_path / "outra-raiz" / relativa
    album_dir.mkdir(parents=True)
    arquivo2 = album_dir / "01. Faixa 1.flac"
    arquivo2.write_bytes(b"x")
    assert dl._raiz_album_do_arquivo(str(arquivo2), album) == str(album_dir)


def test_repetir_faixa_quality_tag_na_pasta_pai(tmp_path):
    # devin-ai PR #129 (4ª rodada): {quality_tag} na pasta pai muda
    # de FLAC (provisória) p/ FLAC 24／96 (real) e não pode barrar.
    sc = Scenario(tmp_path, tracks=2)
    sc.settings.folder_format = "Qualidade {quality_tag}/{album_title}"
    res = run(sc.downloader().download_track(1))
    assert res.ok
    sc.settings.animated_cover = True
    res2 = run(sc.downloader().download_track(1))
    assert res2.skipped
    assert _canvas_de(res.folder)[4:8] == b"ftyp"


def test_raiz_do_arquivo_playlist_sem_rotulo_de_qualidade(tmp_path):
    # devin-ai PR #129 (5ª rodada): Playlist != Playlist FLAC.
    sc = Scenario(tmp_path, tracks=2)
    sc.settings.folder_format = "Playlist {quality_tag}/{album_title}"
    dl = sc.downloader()
    album = run(sc.api.get_album(100))
    playlist = tmp_path / "outra" / "Playlist" / "Alb"
    playlist.mkdir(parents=True)
    arquivo = playlist / "01. Faixa 1.flac"
    arquivo.write_bytes(b"x")
    assert dl._raiz_album_do_arquivo(str(arquivo), album) is None
    real = tmp_path / "outra" / "Playlist FLAC 16／44.1" / "Alb"
    real.mkdir(parents=True)
    arquivo2 = real / "01. Faixa 1.flac"
    arquivo2.write_bytes(b"x")
    assert dl._raiz_album_do_arquivo(str(arquivo2), album) == str(real)


def test_repetir_faixa_aac_sem_sentinela_outro_destino(tmp_path):
    # devin-ai PR #129 (6ª rodada): pasta [AAC 320] sem sentinela.
    sc = Scenario(tmp_path, tracks=2)
    sc.settings.quality = 1
    sc.settings.write_sentinel = False
    res = run(sc.downloader().download_track(1))
    assert res.ok
    sc.settings.directory = str(tmp_path / "outro")
    sc.settings.animated_cover = True
    res2 = run(sc.downloader().download_track(1))
    assert res2.skipped
    assert _canvas_de(res.folder)[4:8] == b"ftyp"


def test_raiz_do_arquivo_album_flac_misto_sem_sentinela(tmp_path):
    # devin-ai PR #129 (7ª rodada): pasta [FLAC 24／192 · 16／44.1].
    sc = Scenario(tmp_path, tracks=2)
    dl = sc.downloader()
    album = run(sc.api.get_album(100))
    relativa = os.path.relpath(dl.album_folder(album), sc.settings.directory)
    pai = os.path.dirname(relativa)
    pasta = tmp_path / "outra" / pai / "Art - Alb (2020) [FLAC 24／192 · 16／44.1]"
    pasta.mkdir(parents=True)
    arquivo = pasta / "01. Faixa 1.flac"
    arquivo.write_bytes(b"x")
    assert dl._raiz_album_do_arquivo(str(arquivo), album) == str(pasta)


def test_raiz_do_arquivo_album_misto_aac96_sem_sentinela(tmp_path):
    # devin-ai PR #129 (8ª rodada): [FLAC 24／192 · AAC 96].
    sc = Scenario(tmp_path, tracks=2)
    dl = sc.downloader()
    album = run(sc.api.get_album(100))
    relativa = os.path.relpath(dl.album_folder(album), sc.settings.directory)
    pai = os.path.dirname(relativa)
    pasta = tmp_path / "outra" / pai / "Art - Alb (2020) [FLAC 24／192 · AAC 96]"
    pasta.mkdir(parents=True)
    arquivo = pasta / "01. Faixa 1.flac"
    arquivo.write_bytes(b"x")
    assert dl._raiz_album_do_arquivo(str(arquivo), album) == str(pasta)


def test_repetir_faixa_template_quality_tag_e_quality(tmp_path):
    # devin-ai PR #129 (9ª rodada): Alb [FLAC 24／96] HI_RES_LOSSLESS.
    sc = Scenario(tmp_path, tracks=2)
    sc.settings.folder_format = "{release_type}/{album_title} [{quality_tag}] {quality}"
    res = run(sc.downloader().download_track(1))
    assert res.ok
    sc.settings.animated_cover = True
    res2 = run(sc.downloader().download_track(1))
    assert res2.skipped
    assert _canvas_de(res.folder)[4:8] == b"ftyp"


def test_repetir_faixa_format_como_componente(tmp_path):
    # devin-ai PR #129 (10ª rodada): {format}/... sem sentinela.
    sc = Scenario(tmp_path, tracks=2)
    sc.settings.folder_format = "{format}/{album_title} {quality_tag}"
    sc.settings.write_sentinel = False
    res = run(sc.downloader().download_track(1))
    assert res.ok
    sc.settings.animated_cover = True
    res2 = run(sc.downloader().download_track(1))
    assert res2.skipped
    assert _canvas_de(res.folder)[4:8] == b"ftyp"


def test_repetir_faixa_quality_tag_colado_khz(tmp_path):
    # devin-ai PR #129 (11ª rodada): (FLAC 24／96kHz) sem sentinela.
    sc = Scenario(tmp_path, tracks=2)
    sc.settings.folder_format = "{release_type}/{album_title} ({quality_tag}kHz)"
    sc.settings.write_sentinel = False
    res = run(sc.downloader().download_track(1))
    assert res.ok
    sc.settings.animated_cover = True
    res2 = run(sc.downloader().download_track(1))
    assert res2.skipped
    assert _canvas_de(res.folder)[4:8] == b"ftyp"
