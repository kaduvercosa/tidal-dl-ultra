"""Fatia 2 (médios) da auditoria: retroativos x config, keyring,
falha de tags/.lrc não conta sucesso e dry-run sem gravar nada.

Sem rede real: API/buscador/keyring falsos e o cenário de download
falso do ``scenario.py``.
"""

import asyncio
import configparser
import json
import os
import struct
import sys
import time
from types import SimpleNamespace

from scenario import Scenario
from tidal_dl.auth import Credentials, CredentialStore
from tidal_dl.core import TidalDL
from tidal_dl.lyrics_cmd import cmd_lyrics
from tidal_dl.metadata import vocabulario_tidal
from tidal_dl.models import Album, Artist, Track
from tidal_dl.settings import TidalDLSettings
from tidal_dl.tags_cmd import cmd_tags
from ultra_core.tags import gravar_tags, ler_tags

from tidal_dl import auth, cli, db, doctor, hooks, lyrics_cmd, sentinel
from tidal_dl import lyrics as ly


def run(coro):
    return asyncio.run(coro)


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


def _args(**kwargs):
    base = dict(
        DIR=None,
        dry_run=False,
        limit=None,
        max_workers=1,
        resume=False,
        incremental=False,
        no_undo=False,
        undo=None,
        undo_list=False,
        undo_force=False,
        offline=False,
        force=False,
        lyrics_providers=None,
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


class ApiFalsa:
    async def get_track(self, track_id):
        return Track(
            id=int(track_id),
            title="Faixa Nova",
            artist=Artist(7, "Artista"),
            artists=[Artist(7, "Artista")],
            album_id=999,
            track_number=3,
            volume_number=1,
            duration=200,
            isrc="BRXXX2400001",
            url=f"https://tidal.com/track/{track_id}",
        )

    async def get_album(self, album_id):
        return Album(
            id=999,
            title="Álbum Novo",
            artist=Artist(7, "Artista"),
            artists=[Artist(7, "Artista")],
            release_date="2024-05-01",
            number_of_tracks=10,
            number_of_volumes=1,
            upc="123456789012",
            copyright="© 2024 Selo",
            label="Selo",
            url="https://tidal.com/album/999",
        )

    async def get_album_tracks(self, album_id):
        return [await self.get_track(123)]

    async def get_lyrics(self, track_id):
        return {"lyrics": "letra do tidal", "subtitles": "[00:01.00] letra do tidal"}


# --------------------------------------------------------------------- 5a
def test_tags_api_respeita_toggles_no_tag_e_no_link(tmp_path):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        path,
        {
            "TITLE": "Velho",
            "ARTIST": "Artista",
            "GENRE": "Rock",
            "LABEL": "Selo Velho",
            "ISRC": "BRVELHO00001",
            "TIDALTRACKID": "123",
            "COMMENT": "Fonte: Tidal\nFaixa Tidal: https://tidal.com/track/123",
        },
        vocabulario=vocabulario_tidal(),
    )
    settings = TidalDLSettings(
        no_label_tag=True,
        no_isrc_tag=True,
        no_genre_tag=True,
        no_link_tags=True,
        max_workers=1,
    )
    rc = run(
        cmd_tags(
            _args(DIR=str(tmp_path)),
            directory=str(tmp_path),
            settings=settings,
            api=ApiFalsa(),
            journal_base=str(tmp_path / "cfg"),
        )
    )
    assert rc == 0
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas["TITLE"] == ["Faixa Nova"]  # retagueou pela API
    assert "LABEL" not in lidas and "ISRC" not in lidas
    assert "GENRE" not in lidas  # toggle vale mesmo sem gênero na API
    assert "TIDAL_TRACK_URL" not in lidas
    assert "TIDAL_ALBUM_URL" not in lidas


def test_tags_local_respeita_toggles(tmp_path):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        path,
        {
            "TITLE": "Faixa",
            "ARTIST": "Artista",
            "GENRE": "Rock",
            "LABEL": "Selo",
            "BARCODE": "123456789012",
            "COMMENT": "Faixa Tidal: https://tidal.com/track/123",
        },
        vocabulario=vocabulario_tidal(),
    )
    settings = TidalDLSettings(
        no_genre_tag=True,
        no_label_tag=True,
        no_upc_tag=True,
        no_album_url_tag=True,
        max_workers=1,
    )
    rc = run(
        cmd_tags(
            _args(DIR=str(tmp_path), offline=True),
            directory=str(tmp_path),
            settings=settings,
            api=None,
            journal_base=str(tmp_path / "cfg"),
        )
    )
    assert rc == 0
    lidas = ler_tags(path, vocabulario_tidal())
    assert lidas["TITLE"] == ["Faixa"]
    assert "GENRE" not in lidas and "LABEL" not in lidas
    assert "BARCODE" not in lidas
    # no_album_url_tag não apaga a link tag da faixa.
    assert lidas["TIDAL_TRACK_URL"] == ["https://tidal.com/track/123"]


# --------------------------------------------------------------------- 5b
class BuscadorFalso:
    instancias: list["BuscadorFalso"] = []
    resultado = ly.ResultadoLetra("letra plana", "[00:01.00] letra plana", "LRCLIB")

    def __init__(self, settings=None, http=None, **kwargs):
        self.settings = settings
        self.buscas = []
        BuscadorFalso.instancias.append(self)

    async def buscar(self, **kwargs):
        self.buscas.append(kwargs)
        return BuscadorFalso.resultado

    def fechar(self):
        pass


def _cmd_lyrics(tmp_path, monkeypatch, settings):
    path = flac_minimo(tmp_path / "a.flac")
    gravar_tags(
        path,
        {"TITLE": "Faixa", "ARTIST": "Artista", "ALBUM": "Álbum", "TIDALTRACKID": "123"},
        vocabulario=vocabulario_tidal(),
    )
    monkeypatch.setattr(lyrics_cmd.lyrics, "BuscadorLetras", BuscadorFalso)
    BuscadorFalso.instancias.clear()
    rc = run(
        cmd_lyrics(
            _args(DIR=str(tmp_path)),
            directory=str(tmp_path),
            settings=settings,
            api=ApiFalsa(),
            journal_base=str(tmp_path / "cfg"),
            http=object(),
        )
    )
    return rc, path


def test_lyrics_respeita_lyrics_fallback_false(tmp_path, monkeypatch):
    BuscadorFalso.resultado = ly.ResultadoLetra("letra plana", "[00:01.00] letra plana", "Tidal")
    rc, _path = _cmd_lyrics(tmp_path, monkeypatch, TidalDLSettings(lyrics_fallback=False, max_workers=1))
    assert rc == 0
    assert BuscadorFalso.instancias[0].buscas[0]["fallback"] is False


def test_lyrics_only_synced_descarta_plana(tmp_path, monkeypatch, capsys):
    BuscadorFalso.resultado = ly.ResultadoLetra("só plana", None, "LRCLIB")
    rc, path = _cmd_lyrics(tmp_path, monkeypatch, TidalDLSettings(only_synced_lyrics=True, max_workers=1))
    assert rc == 0
    assert not ler_tags(path).get("LYRICS")
    assert not ler_tags(path).get("UNSYNCEDLYRICS")
    assert not (tmp_path / "a.lrc").exists()
    assert "sincronizada" in capsys.readouterr().out


def test_lyrics_embed_false_grava_so_o_lrc(tmp_path, monkeypatch):
    BuscadorFalso.resultado = ly.ResultadoLetra("letra plana", "[00:01.00] letra plana", "LRCLIB")
    rc, path = _cmd_lyrics(
        tmp_path, monkeypatch, TidalDLSettings(embed_lyrics=False, save_lrc=True, max_workers=1)
    )
    assert rc == 0
    assert not ler_tags(path).get("LYRICS")
    assert not ler_tags(path).get("UNSYNCEDLYRICS")
    assert (tmp_path / "a.lrc").exists()


def test_lyrics_embed_false_sem_lrc_nao_grava_nada(tmp_path, monkeypatch, capsys):
    BuscadorFalso.resultado = ly.ResultadoLetra("só plana", None, "LRCLIB")
    rc, path = _cmd_lyrics(
        tmp_path, monkeypatch, TidalDLSettings(embed_lyrics=False, only_synced_lyrics=False, max_workers=1)
    )
    assert rc == 0
    assert not ler_tags(path).get("LYRICS")
    assert not (tmp_path / "a.lrc").exists()
    assert "sincronizada" in capsys.readouterr().out


# ---------------------------------------------------------------------- 6
class KeyringFalso:
    def __init__(self, dados=None, falhar_delete=False):
        self.dados = dict(dados or {})
        self.falhar_delete = falhar_delete

    def set_password(self, servico, chave, valor):
        self.dados[(servico, chave)] = valor

    def get_password(self, servico, chave):
        return self.dados.get((servico, chave))

    def delete_password(self, servico, chave):
        if self.falhar_delete:
            raise RuntimeError("cofre travado")
        if (servico, chave) not in self.dados:
            raise RuntimeError("não existe")
        del self.dados[(servico, chave)]


def _blob():
    return json.dumps(
        {
            "access_token": "SEGREDO",
            "refresh_token": "REF",
            "token_expiry": time.time() + 7200,
            "auth_method": "pkce",
        }
    )


def test_doctor_enxerga_login_so_no_keyring(tmp_path, monkeypatch):
    kr = KeyringFalso({("tidal-dl-ultra", "credentials"): _blob()})
    monkeypatch.setitem(sys.modules, "keyring", kr)
    monkeypatch.delenv("CONFIG_DIR", raising=False)  # cofre é da config padrão
    monkeypatch.delenv("TIDAL_DL_PROFILE", raising=False)
    res = doctor.check_credentials(str(tmp_path / "credentials.json"), use_keyring=True)
    assert res[-1].level == doctor.PASS and "pkce" in res[-1].detail
    assert "SEGREDO" not in " ".join(f"{r.name} {r.detail}" for r in res)
    # run_checks repassa o use_keyring (o CLI passa o do config).
    cfg = tmp_path / "config.ini"
    cfg.write_text("[tidal]\ndirectory = /musica\n", encoding="utf-8")
    res = doctor.run_checks(
        config_file=str(cfg),
        downloads_db=str(tmp_path / "t.db"),
        library_db=str(tmp_path / "l.db"),
        directory=None,
        credentials_file=str(tmp_path / "credentials.json"),
        use_keyring=True,
    )
    login = [r for r in res if r.name == "Login"]
    assert login and login[-1].level == doctor.PASS


def test_doctor_keyring_do_perfil(tmp_path, monkeypatch):
    kr = KeyringFalso({("tidal-dl-ultra:casa", "credentials"): _blob()})
    monkeypatch.setitem(sys.modules, "keyring", kr)
    monkeypatch.delenv("CONFIG_DIR", raising=False)  # cofre é da config padrão
    monkeypatch.setenv("TIDAL_DL_PROFILE", "casa")
    res = doctor.check_credentials(str(tmp_path / "credentials.json"), use_keyring=True)
    assert res[-1].level == doctor.PASS


def test_logout_nao_mente_quando_keyring_falha(tmp_path, monkeypatch, capsys):
    kr = KeyringFalso({("tidal-dl-ultra", "credentials"): _blob()}, falhar_delete=True)
    monkeypatch.setitem(sys.modules, "keyring", kr)
    monkeypatch.delenv("CONFIG_DIR", raising=False)  # cofre é da config padrão
    monkeypatch.delenv("TIDAL_DL_PROFILE", raising=False)
    caminho = tmp_path / "credentials.json"
    caminho.write_text(_blob(), encoding="utf-8")
    paths = {"credentials_file": str(caminho)}
    rc = cli.cmd_logout(paths, TidalDLSettings(disable_keyring=False))
    out = capsys.readouterr().out
    assert rc == 1
    assert "Token apagado" not in out
    assert "keyring" in out.lower()
    # O token continua vivo no cofre: load() ressuscitaria o login.
    assert CredentialStore(str(caminho), use_keyring=True).load() is not None


def test_delete_devolve_false_quando_keyring_falha(tmp_path, monkeypatch):
    kr = KeyringFalso({("tidal-dl-ultra", "credentials"): _blob()}, falhar_delete=True)
    monkeypatch.setitem(sys.modules, "keyring", kr)
    monkeypatch.delenv("CONFIG_DIR", raising=False)  # cofre é da config padrão
    monkeypatch.delenv("TIDAL_DL_PROFILE", raising=False)
    store = auth.CredentialStore(str(tmp_path / "credentials.json"))
    assert store.delete() is False


# ---------------------------------------------------------------------- 7
def _arquivos(raiz):
    achados = []
    for root, _dirs, files in os.walk(raiz):
        achados += [os.path.relpath(os.path.join(root, f), raiz) for f in files]
    return sorted(achados)


def test_falha_de_tags_nao_conta_sucesso_e_retoma(tmp_path, monkeypatch):
    sc = Scenario(tmp_path, tracks=1, lyrics=False)

    def tag_quebrada(path, tags, cover=None, settings=None):
        raise OSError("disco cheio")

    monkeypatch.setattr("tidal_dl.metadata.tag_file", tag_quebrada)
    from tidal_dl.downloads import downloader as downloader_module

    monkeypatch.setattr(downloader_module, "prepare_download_directory", None)
    res = run(sc.downloader().download_album(10))
    assert not res.ok and res.failed == 1
    assert "tags" in (res.tracks[0].error or "")
    nomes = _arquivos(sc.dir)
    # Staging descartado: a retomada não pula pelo nome final e nenhuma
    # mídia incompleta fica sob o nome definitivo.
    assert not any(n.endswith(".flac") for n in nomes)
    assert not any("tidal-stage" in n or n.endswith(".flac.incompleto") for n in nomes)
    assert "[INCOMPLETE]" in res.folder
    assert db.is_downloaded(sc.db, 10, "album", 4) is None
    payload = sentinel.read_sentinel(res.folder)
    assert payload["tracks"][0]["success"] is False

    monkeypatch.undo()
    res2 = run(sc.downloader().download_album(10))
    assert res2.ok and res2.successful == 1
    assert any(n.endswith(".flac") for n in _arquivos(sc.dir))


def test_falha_do_lrc_nao_conta_sucesso(tmp_path, monkeypatch):
    sc = Scenario(tmp_path, tracks=1, lyrics_location="ambos")
    original_open = open

    def open_quebrado(path, *args, **kwargs):
        if str(path).endswith(".lrc"):
            raise OSError("sem permissão")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr("builtins.open", open_quebrado)
    from tidal_dl.downloads import downloader as downloader_module

    monkeypatch.setattr(downloader_module, "prepare_download_directory", None)
    res = run(sc.downloader().download_album(10))
    assert not res.ok and res.failed == 1
    assert ".lrc" in (res.tracks[0].error or "")
    nomes = _arquivos(sc.dir)
    assert not any(n.endswith(".flac") for n in nomes)
    assert not any("tidal-stage" in n or n.endswith(".flac.incompleto") for n in nomes)
    assert db.is_downloaded(sc.db, 10, "album", 4) is None


def test_falha_de_escrita_apos_bytes_descarta_audio_e_nao_conta_sucesso(tmp_path, monkeypatch):
    from tidal_dl.downloads.downloader import Downloader

    sc = Scenario(tmp_path, tracks=1, lyrics=False)

    async def escrita_parcial(_self, _stream, tmp, _name, capa="", **_kwargs):
        with open(tmp, "wb") as handle:
            handle.write(b"bytes parciais antes do disco cheio")
            handle.flush()
        raise OSError("disco cheio depois de gravar bytes")

    monkeypatch.setattr(Downloader, "_download_stream", escrita_parcial)
    result = run(sc.downloader().download_album(10))

    assert not result.ok and result.failed == 1 and not result.tracks[0].success
    assert "disco cheio" in result.tracks[0].error
    nomes = _arquivos(sc.dir)
    assert not any(n.endswith((".flac", ".m4a", ".mp4")) for n in nomes)
    assert not any("tidal-stage" in n or "~tmp_" in n for n in nomes)


# ---------------------------------------------------------------------- 8
def _make_core(tmp_path, **kw):
    sc = Scenario(tmp_path, **kw)
    base = tmp_path / "cfg"
    paths = {
        "credentials_file": str(base / "credentials.json"),
        "tidal_db": str(tmp_path / "t.db"),
        "config_file": str(base / "config.ini"),
        "library_db": str(tmp_path / "library.db"),
        "config_path": str(base),
    }
    CredentialStore(paths["credentials_file"]).save(Credentials("tok", "ref", 9e12, "7", "BR"))
    t = TidalDL(sc.settings, paths=paths, http=sc.client)
    run(t.initialize())
    return sc, t


def test_dry_run_video_resolve_e_id_invalido_falha(tmp_path, capsys):
    sc, t = _make_core(tmp_path, dry_run=True)
    # O cenário falso não conhece vídeos: 404 = ID inválido, sem sucesso.
    assert run(t.download_from_id(999, "video")) is False
    assert "não encontrado" in capsys.readouterr().out

    async def get_video(video_id):
        from tidal_dl.models import Video

        return Video(id=int(video_id), title="Clipe", artist=Artist(name="Art"), release_date="2023-05-01")

    t.api.get_video = get_video
    assert run(t.download_from_id(99, "video")) is True
    out = capsys.readouterr().out
    assert "Clipe" in out and "Art" in out
    assert _arquivos(sc.dir) == []


def test_dry_run_com_tag_only_avisa_e_nao_grava(tmp_path, capsys):
    sc, t = _make_core(tmp_path, dry_run=True, tag_only=True)
    assert run(t.handle_url("https://tidal.com/album/10")) is True
    out = capsys.readouterr().out
    assert "--dry-run" in out and "--tag-only" in out
    assert _arquivos(sc.dir) == []


def test_hooks_nao_disparam_em_dry_run(tmp_path):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read_string(
        "[tidal]\nwebhook_url = http://exemplo.invalid/hook\n"
        "ntfy = topico\n"
        f"events_file = {tmp_path / 'eventos.jsonl'}\n"
    )
    args = SimpleNamespace(command="dl", dry_run=True)
    assert hooks.preparar(args, cfg, "tidal", ambiente={}) is None
    assert not (tmp_path / "eventos.jsonl").exists()
    # Sem dry-run, a mesma configuração liga a automação.
    args = SimpleNamespace(command="dl", dry_run=False)
    automacao = hooks.preparar(args, cfg, "tidal", ambiente={})
    assert automacao is not None
    run(hooks.encerrar(automacao, ok=True))
