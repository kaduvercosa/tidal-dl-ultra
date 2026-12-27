"""EPERM do a-Shell (foto do iPhone): ``directory ~/...`` + álbum c/ vídeos.

No a-Shell o shell chama ``~/Documents`` de ``~``, mas o ``$HOME`` do
Python é a raiz do container do app, um nível acima: ``directory =
~/TidalDownloads`` expandia p/ a raiz do container e o álbum (22
faixas + 5 vídeos, ``--multi-tags``) mostrava o cabeçalho e morria com
``[Errno 1] Operation not permitted``. A fatia normaliza/valida as
pastas na partida, torna o ``disk_usage`` best-effort, isola cada item
(makedirs/dedup dentro do try; ``PreviewOnly`` de vídeo é falha do
item) e cria a pasta de trabalho antes do cabeçalho -- mais três
furos: pasta ``[FLAC]`` órfã na qualidade desconhecida, rótulo
``QUALIDADE DO PLAYBACK`` truncado em 40 colunas e ``44.1`` com ponto
no diagnóstico.
"""

import asyncio
import json
import os
import re

import fakes
import pytest
from scenario import Scenario
from tidal_dl.exceptions import ConfigError
from tidal_dl.models import Album, Artist, Track, Video
from tidal_dl.qualidade import QualidadeReal, agregar_qualidades
from tidal_dl.settings import TidalDLSettings
from tidal_dl.utils import normalizar_pasta_download

from tidal_dl import armazenamento, ui

MEDIA = "#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:0\nseg0.ts\n#EXT-X-ENDLIST\n"


def run(c):
    return asyncio.run(c)


def _container(tmp_path, monkeypatch):
    """$HOME = raiz do container do a-Shell, com Documents dentro."""
    home = tmp_path / "Containers" / "Data" / "Application" / "UUID-1"
    (home / "Documents").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    monkeypatch.delenv("TIDAL_DL_NO_IOS_AUTODETECT", raising=False)
    return home


# ------------------------------------------------------------- normalização
def test_til_no_ios_resolve_dentro_de_documents(tmp_path, monkeypatch):
    home = _container(tmp_path, monkeypatch)
    docs = str(home / "Documents")
    assert normalizar_pasta_download("~/TidalDownloads") == os.path.join(docs, "TidalDownloads")
    assert normalizar_pasta_download("~/Documents/TidalDownloads") == (os.path.join(docs, "TidalDownloads"))
    assert normalizar_pasta_download("~") == docs
    assert normalizar_pasta_download("~/Documents") == docs
    # Relativo nasce em Documents; "../X" não escapa p/ a raiz.
    assert normalizar_pasta_download("TidalDownloads") == os.path.join(docs, "TidalDownloads")
    assert normalizar_pasta_download("../TidalDownloads") == os.path.join(docs, "TidalDownloads")


def test_absoluto_de_container_sem_documents_remapeia(tmp_path, monkeypatch):
    home = _container(tmp_path, monkeypatch)
    docs = str(home / "Documents")
    # Raiz do container atual e pasta de container ANTIGO (UUID muda a
    # cada reinstalação): o resto do caminho é preservado em Documents.
    assert normalizar_pasta_download(str(home)) == docs
    assert normalizar_pasta_download(str(home / "TidalDownloads")) == (os.path.join(docs, "TidalDownloads"))
    antigo = "/private/var/mobile/Containers/Data/Application/UUID-VELHO/TidalDownloads/Albuns"
    assert normalizar_pasta_download(antigo) == os.path.join(docs, "TidalDownloads", "Albuns")
    # Já dentro de Documents e pasta externa (iCloud) ficam onde estão.
    dentro = os.path.join(docs, "TidalDownloads")
    assert normalizar_pasta_download(dentro) == dentro
    icloud = (
        "/private/var/mobile/Library/Mobile Documents/iCloud~AsheKube~app~a-Shell/Documents/TidalDownloads"
    )
    assert normalizar_pasta_download(icloud) == icloud


def test_vazio_e_raiz_recusados_nomeando_o_caminho(tmp_path, monkeypatch):
    _container(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="directory vazio"):
        normalizar_pasta_download("", "directory")
    with pytest.raises(ValueError, match="video_directory.*raiz"):
        normalizar_pasta_download("/", "video_directory")
    st = TidalDLSettings(directory="/")
    with pytest.raises(ConfigError, match="directory inválido: '/'"):
        st.validate()
    st = TidalDLSettings(directory="  ")
    with pytest.raises(ConfigError, match="directory vazio"):
        st.validate()


def test_fora_do_ios_nada_muda(tmp_path, monkeypatch):
    from tidal_dl import utils

    monkeypatch.setenv("HOME", str(tmp_path))
    # No Windows o expanduser usa USERPROFILE, não HOME.
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    # Quando a suíte roda no próprio a-Shell, tmp_path já fica dentro de
    # Containers/Data/Application; aqui simulamos explicitamente um SO não-iOS.
    monkeypatch.setattr(utils, "is_ios", lambda: False)
    assert normalizar_pasta_download("~/Musica") == str(tmp_path / "Musica")
    assert normalizar_pasta_download("TidalDownloads") == "TidalDownloads"
    assert normalizar_pasta_download("/srv/musica/") == "/srv/musica"


def test_default_video_fica_ao_lado_da_pasta_de_musicas(tmp_path, monkeypatch):
    from tidal_dl import utils

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(utils, "is_ios", lambda: False)
    assert utils.default_video_folder() == "TIDAL Vídeos"


def test_config_legacy_video_folder_migra_no_desktop(tmp_path, monkeypatch):
    from tidal_dl import utils

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(utils, "is_ios", lambda: False)
    cfg = tmp_path / "config.ini"
    cfg.write_text(
        "[tidal]\ndirectory = TidalDownloads\nvideo_directory = TidalVideos\n",
        encoding="utf-8",
    )
    settings = TidalDLSettings.from_config(str(cfg))
    assert settings.video_directory == "TIDAL Vídeos"


def test_config_e_flag_com_til_no_ios(tmp_path, monkeypatch):
    home = _container(tmp_path, monkeypatch)
    docs = home / "Documents"
    cfg = tmp_path / "config.ini"
    cfg.write_text(
        "[tidal]\ndirectory = ~/TidalDownloads\nvideo_directory = ~/TidalVideos\n",
        encoding="utf-8",
    )
    st = TidalDLSettings.from_config(str(cfg))
    assert st.directory == str(docs / "TidalDownloads")
    assert st.video_directory == str(docs / "TIDAL Vídeos")

    class Args:
        directory = "~/OutraPasta"
        video_directory = None

    st.apply_args(Args())
    assert st.directory == str(docs / "OutraPasta")


def test_config_ruim_de_video_continua_legivel_para_doctor(tmp_path, monkeypatch):
    _container(tmp_path, monkeypatch)
    cfg = tmp_path / "config.ini"
    cfg.write_text("[tidal]\nvideo_directory = /\n", encoding="utf-8")
    st = TidalDLSettings.from_config(str(cfg))
    assert st.video_directory == "/"


# ------------------------------------------------------- caso da foto (iOS)
def _album_com_videos(sc, *, videos=2, preview=()):
    """Álbum do Scenario + vídeos embutidos (HLS falso), como na foto."""
    original = sc.handler

    def handler(method, url, params, data, headers):
        if "/albums/" in url and url.endswith("/items"):
            itens = []
            for t in range(1, sc.n + 1):
                faixa = sc.track_json(t)
                faixa["duration"] = 5  # estimativa cabe no disco do CI
                itens.append({"type": "track", "item": faixa})
            for v in range(1, videos + 1):
                ultima = sc.track_json(sc.n)
                itens.append(
                    {
                        "type": "video",
                        "item": {
                            "id": 900 + v,
                            "title": f"Clipe{v}",
                            "artist": {"id": 1, "name": "Art"},
                            "artists": [{"id": 1, "name": "Art", "type": "MAIN"}],
                            "releaseDate": "2020-01-02",
                            "duration": 180,
                            "volumeNumber": ultima["volumeNumber"],
                            "trackNumber": ultima["trackNumber"] + v,
                        },
                    }
                )
            return fakes.jresp(
                {
                    "items": itens,
                    "totalNumberOfItems": len(itens),
                }
            )
        if "/videos/" in url and "playbackinfopostpaywall" in url:
            vid = int(url.split("/videos/")[1].split("/")[0])
            return fakes.jresp(
                {
                    "assetPresentation": ("PREVIEW" if vid in preview else "FULL"),
                    "manifestMimeType": "application/vnd.tidal.emu",
                    "manifest": fakes.b64('{"urls": ["https://cdn/media.m3u8"]}'),
                }
            )
        return original(method, url, params, data, headers)

    sc.backend.handler = handler
    sc.backend.files["https://cdn/media.m3u8"] = MEDIA.encode()
    sc.backend.files["https://cdn/seg0.ts"] = fakes.make_ts()
    return sc


def test_caso_da_foto_directory_til_album_com_videos_sem_eperm(tmp_path, monkeypatch, capsys):
    home = _container(tmp_path, monkeypatch)
    sc = _album_com_videos(Scenario(tmp_path, tracks=3), videos=2)
    # Como na foto: directory ~/... no config, --multi-tags ligado.
    sc.settings.directory = "~/TidalDownloads"
    sc.settings.video_directory = "~/TIDAL Vídeos"
    sc.settings.multi_value_tags = True
    sc.settings.validate()
    docs = home / "Documents"
    assert sc.settings.directory == str(docs / "TidalDownloads")
    assert sc.settings.video_directory == str(docs / "TIDAL Vídeos")

    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert "Operation not permitted" not in out
    assert res.ok and res.successful == 5 and res.failed == 0
    assert res.folder.startswith(str(docs / "TidalDownloads"))
    videos = [t for t in res.tracks if t.item_kind == "vídeo"]
    assert len(videos) == 2 and all(t.success for t in videos)
    for video in videos:
        assert video.path.startswith(str(docs / "TIDAL Vídeos"))
        assert os.path.isfile(video.path)
    # Nada nasceu na raiz do container: só Documents mora lá.
    assert os.listdir(home) == ["Documents"]


def test_album_mostra_videos_fora_da_numeracao_musical(tmp_path, monkeypatch, capsys):
    home = _container(tmp_path, monkeypatch)
    sc = _album_com_videos(Scenario(tmp_path, tracks=4, volumes=2), videos=2)
    sc.settings.directory = "~/TidalDownloads"
    sc.settings.video_directory = "~/TIDAL Vídeos"
    sc.settings.validate()

    res = run(sc.downloader().download_album(10))
    out = re.sub(r"\x1b\[[0-9;]*m", "", capsys.readouterr().out)
    out = " ".join(out.replace("│", " ").split()).casefold().replace("\\", "/")
    docs = home / "Documents"
    assert res.ok and res.successful == 6
    assert "cd 01: faixas 01–02 · cd 02: faixas 01–02, vídeos 03–04" in out
    assert "vídeos 2 · fora da numeração das faixas" in out
    assert "pasta dos vídeos tidal vídeos/albums/" in out
    # Um resumo só do álbum (faixas+vídeos juntos, [VIDEO] no item),
    # igual ao qobuz -- nada de segundo RESUMO DOS VÍDEOS.
    assert out.count("resumo do álbum") == 1
    assert "resumo dos vídeos" not in out
    assert "itens: 6 itens" in out
    assert "[video] clipe1" in out and "[video] clipe2" in out
    assert "baixando: [video] clipe1" in out
    assert "concluído: [video] clipe1" in out
    videos = [track for track in res.tracks if track.item_kind == "vídeo"]
    assert len(videos) == 2
    assert len({video.path for video in videos}) == 2
    assert "[TIDAL ID 901]" in videos[0].path
    assert "[TIDAL ID 902]" in videos[1].path
    assert all(os.path.isfile(video.path) for video in videos)
    assert all(video.path.startswith(str(docs / "TIDAL Vídeos" / "Albums")) for video in videos)


def test_preview_only_de_video_e_falha_do_item_nao_do_album(tmp_path, capsys):
    sc = _album_com_videos(Scenario(tmp_path, tracks=2), videos=1, preview={901})
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert not res.ok and res.failed == 1 and res.successful == 2
    assert os.path.basename(res.folder).startswith("[INCOMPLETE] ")
    video = [t for t in res.tracks if t.item_kind == "vídeo"][0]
    assert not video.success and "prévia" in video.error.lower()
    assert "fica pendente" in " ".join(out.split())  # aviso, não morte


# ------------------------------------------------------------- disk_usage
def test_disk_usage_que_falha_vira_aviso_e_album_segue(tmp_path, monkeypatch, capsys):
    def eperm(path):
        raise PermissionError(1, "Operation not permitted", str(path))

    monkeypatch.setattr("shutil.disk_usage", eperm)
    medicao = armazenamento.check_free_space(str(tmp_path), 10**9)
    assert medicao.erro and medicao.enough  # desconhecido != insuficiente
    assert armazenamento.ensure_free_space(str(tmp_path), 10**9).erro

    # O Scenario desliga a checagem por padrão; aqui ela é o objeto do teste.
    sc = _album_com_videos(Scenario(tmp_path, tracks=2, check_storage=True), videos=0)
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert res.ok and res.successful == 2
    assert "Não consegui verificar o espaço livre" in out


# ------------------------------------------------------ isolamento por item
def test_makedirs_da_faixa_e_do_video_falham_no_item(tmp_path):
    sc = Scenario(tmp_path, tracks=1)
    dl = sc.downloader()
    arquivo = tmp_path / "arquivo"
    arquivo.write_text("x", encoding="utf-8")
    album = Album(10, "Alb", artist=Artist(name="Art"), number_of_tracks=1)
    track = Track(1, "Song", track_number=1, artists=[Artist(name="Art")])
    res = run(
        dl._download_one_inner(
            track,
            album,
            str(arquivo),
            "01. Song",
            cover=None,
            total_tracks=1,
            label="Song",
        )
    )
    assert not res.success and res.error  # sem levantar p/ o álbum

    video = Video(99, "Clipe", artist=Artist(name="Art"))
    res = run(
        dl._download_video_inner(
            video,
            str(arquivo),
            album=album,
            label="Clipe",
        )
    )
    assert not res.success and res.error


def test_destino_inacessivel_antes_do_cabecalho_usa_default_local(tmp_path, capsys, monkeypatch):
    sc = Scenario(tmp_path, tracks=2)
    arquivo = tmp_path / "arquivo"
    arquivo.write_text("x", encoding="utf-8")
    sc.settings.directory = str(arquivo)  # pasta-mãe é um arquivo: EPERM-like
    from tidal_dl.downloads import downloader as downloader_module

    fallback = tmp_path / "runtime-default" / "TidalDownloads"
    monkeypatch.setattr(downloader_module, "default_download_folder", lambda: str(fallback))
    monkeypatch.setattr(
        downloader_module,
        "default_video_folder",
        lambda: str(tmp_path / "runtime-default" / "TIDAL Vídeos"),
    )
    sc.settings.video_directory = str(tmp_path / "video")
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert res.ok
    assert os.path.commonpath((res.folder, str(fallback))) == str(fallback)
    assert str(fallback) in out
    assert "Não consegui criar a pasta do álbum em" not in out


# ---------------------------------------------------------------- três furos
def test_pasta_sem_tag_orfa_na_qualidade_desconhecida(tmp_path):
    sc = Scenario(tmp_path, tracks=1)
    dl = sc.downloader()
    album = Album(10, "Alb", artist=Artist(name="Art"), release_date="2020-01-02", number_of_tracks=1)
    # Agregado vazio (nada baixou) e só-desconhecidas: sem [FLAC].
    assert dl.album_folder(album, agregado=agregar_qualidades([])).endswith("Art - Alb (2020)")
    pasta = dl.album_folder(album)  # provisória, com [FLAC]
    assert pasta.endswith("[FLAC]")
    os.makedirs(pasta)
    with open(os.path.join(pasta, "01. Song.flac"), "wb") as fh:
        fh.write(b"x")
    final = dl._corrigir_pasta(album, pasta, agregar_qualidades([QualidadeReal()]), [])
    assert final.endswith("Art - Alb (2020)")
    assert os.path.isdir(final)


def test_album_so_de_videos_nao_ganha_tag_flac(tmp_path):
    sc = _album_com_videos(Scenario(tmp_path, tracks=0), videos=1)
    res = run(sc.downloader().download_album(10))
    assert res.ok
    assert "[FLAC]" not in os.path.basename(res.folder)


def test_falha_no_destino_de_video_nao_bloqueia_audio_do_album(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from tidal_dl.downloads import downloader as downloader_module

    class DownloadDirectoryUnavailableError(Exception):
        def __init__(self, preferred_error, fallback_error):
            self.preferred_error = preferred_error
            self.fallback_error = fallback_error

    sc = _album_com_videos(Scenario(tmp_path, tracks=1), videos=1)
    target = tmp_path / "icloud-video-offline"
    fallback = tmp_path / "local-video-default"
    sc.settings.video_directory = str(target)
    errors = []

    def _dentro(path, root):
        try:
            return os.path.commonpath((os.path.abspath(path), os.path.abspath(root))) == os.path.abspath(root)
        except ValueError:
            return False  # unidades/raízes diferentes (Windows): fora

    def prepare(preferred, fallback_path, *, preferred_error=None):
        candidates = (preferred, fallback_path)
        if any(
            path is not None and any(_dentro(path, root) for root in (target, fallback))
            for path in candidates
        ):
            raise DownloadDirectoryUnavailableError(
                PermissionError(f"sem escrita: {preferred}"),
                PermissionError(f"sem escrita: {fallback_path}"),
            )
        os.makedirs(preferred, exist_ok=True)
        return SimpleNamespace(path=str(preferred), fallback_used=False, reason=None)

    monkeypatch.setattr(downloader_module, "prepare_download_directory", prepare)
    monkeypatch.setattr(
        downloader_module, "DownloadDirectoryUnavailableError", DownloadDirectoryUnavailableError
    )
    monkeypatch.setattr(downloader_module, "default_video_folder", lambda: str(fallback))
    monkeypatch.setattr(downloader_module.ui, "error", lambda message: errors.append(str(message)))
    result = run(sc.downloader().download_album(10))
    audio = [item for item in result.tracks if item.item_kind == "faixa"]
    videos = [item for item in result.tracks if item.item_kind == "vídeo"]

    assert len(audio) == 1 and audio[0].success and os.path.isfile(audio[0].path)
    assert len(videos) == 1 and not videos[0].success and "default do dispositivo/runtime" in videos[0].error
    assert "Destino de vídeo indisponível" in videos[0].error
    assert any("O vídeo não foi gravado" in message for message in errors)
    assert not target.exists() and not fallback.exists()
    assert sc.settings.video_directory == str(target)


def test_rotulo_playback_inteiro_em_40_colunas(capsys):
    with ui.estado_temporario(largura=40, cor=False):
        ui.header(
            "FAIXA",
            [
                ("Título", "Song"),
                ("Qualidade pedida", "Hi-Res Lossless (FLAC 24-bit)"),
                ("Qualidade do playback", "FLAC 24-bit/96 kHz"),
                ("Modo", "sequencial"),
            ],
        )
    out = capsys.readouterr().out
    assert "QUALIDADE DO PLAYBACK" in out
    assert "QUALIDADE DO P..." not in out
    assert "FLAC 24-bit/96 kHz" in out


def test_diagnostico_com_virgula_decimal(tmp_path):
    sc = Scenario(tmp_path, tracks=1)
    # Pedido HI_RES, entregue 16/44,1: diagnóstico nomeia a real.
    sc.backend.files["https://cdn/1/init.mp4"] = fakes.make_init(44100, 2, 16)
    res = run(sc.downloader().download_track(1))
    assert res.ok
    motivo = res.tracks[0].quality_reason
    assert "16 bits e 44,1 kHz" in motivo
    assert "44.1" not in motivo


def test_config_json_nao_vaza_caminho_de_container(tmp_path, monkeypatch):
    # Regressão de leitura: config antigo com absoluto de container é
    # lido já remapeado (doctor/config show enxergam a pasta real).
    home = _container(tmp_path, monkeypatch)
    cfg = tmp_path / "config.ini"
    cfg.write_text(f"[tidal]\ndirectory = {home}/TidalDownloads\n", encoding="utf-8")
    st = TidalDLSettings.from_config(str(cfg))
    assert st.directory == str(home / "Documents" / "TidalDownloads")
    assert json.dumps({"directory": st.directory})
