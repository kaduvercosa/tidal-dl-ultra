"""Testes dos utilitários puros."""

import asyncio
import os
from pathlib import Path

import pytest

from tidal_dl import utils as u


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://tidal.com/browse/album/123", ("album", "123")),
        ("https://listen.tidal.com/album/1/track/2", ("track", "2")),
        ("tidal.com/track/9", ("track", "9")),
        ("https://tidal.com/browse/playlist/abcd-1234", ("playlist", "abcd-1234")),
        ("tidal://album/55", ("album", "55")),
        ("https://tidal.com/browse/artist/77?x=1", ("artist", "77")),
        ("https://open.spotify.com/album/1", None),
        ("https://tidal.com/browse/mix/abc", ("mix", "abc")),
        ("https://tidal.com/browse/album/abc", None),
        ("", None),
    ],
)
def test_parse_url(url, expected):
    assert u.parse_url(url) == expected


def test_sanitize_component():
    assert (
        u.sanitize_component("AC/DC: Back In Black?.") == "AC／DC： Back In Black？"
    )  # fullwidth, igual ao qobuz
    assert u.sanitize_component("CON") == "_CON"
    assert u.sanitize_component("   ") == "_"
    assert len(u.sanitize_component("x" * 500)) == 200


def test_render_path_sanitiza_valores_e_mantem_vazios():
    out = u.render_path("{a}/{b}{c}", {"a": "X/Y", "b": "z", "c": ""}, "fb")
    assert out == os.path.join("X／Y", "z")  # "/" do valor vira fullwidth, não subpasta


def test_render_path_fallback_em_chave_desconhecida():
    assert u.render_path("{nao_existe}", {"a": "1"}, "padrao") == "padrao"


def test_validate_template():
    assert u.validate_template("{a} {b}", {"a", "b"}) == []
    assert u.validate_template("{x}", {"a"}) == ["x"]
    assert u.validate_template("{a", {"a"})[0].startswith("template inválido")


def test_truncate_name():
    assert u.truncate_name("a" * 300, 100, ".flac") == "a" * 95
    assert u.truncate_name("curto", 100) == "curto"


def test_cover_url():
    assert u.cover_url("aa-bb-cc", 640) == "https://resources.tidal.com/images/aa/bb/cc/640x640.jpg"
    assert u.cover_url(None) is None


def test_human():
    assert u.human_size(512) == "512 B" and u.human_size(2048) == "2.0 KB"
    assert u.human_duration(125) == "2:05" and u.human_duration(3725) == "1:02:05"
    assert u.human_duration(None) == "--:--"


def test_config_paths_por_env(monkeypatch, tmp_path):
    monkeypatch.setenv("TIDAL_DL_IOS_HOME", str(tmp_path))
    monkeypatch.delenv("CONFIG_DIR", raising=False)
    p = u.get_config_paths()
    assert p["config_file"] == str(tmp_path / "tidal-dl" / "config.ini")
    assert u.is_ios() and u.default_download_folder() == str(tmp_path / "TidalDownloads")
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path / "x"))
    assert u.get_config_paths()["config_dir"] == str(tmp_path / "x")


def test_config_paths_autodeteccao_ashell(monkeypatch):
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    monkeypatch.delenv("TIDAL_DL_NO_IOS_AUTODETECT", raising=False)
    monkeypatch.delenv("CONFIG_DIR", raising=False)
    monkeypatch.setenv("HOME", "/private/var/mobile/Containers/Data/Application/ABC/Documents/..")
    assert u.is_ios()
    # HOME com separador do Windows (simulação no runner Windows): o
    # marcador do container casa igual, sem depender da barra.
    monkeypatch.setenv("HOME", r"C:\Temp\Containers\Data\Application\ABC")
    assert u.is_ios()
    monkeypatch.setenv("HOME", "/private/var/mobile/Containers/Data/Application/ABC/Documents/..")
    # Simulação iOS rodando no Windows: o join devolve separador "\".
    assert u.get_config_paths()["config_dir"].replace(os.sep, "/").endswith("/Documents")


def test_retry_async_sucesso_apos_falhas():
    calls = []

    async def fn():
        calls.append(1)
        if len(calls) < 3:
            raise ValueError("x")
        return "ok"

    async def nosleep(_):
        pass

    assert asyncio.run(u.retry_async(fn, attempts=3, sleep=nosleep)) == "ok"


def test_retry_async_esgota_e_relevanta():
    async def fn():
        raise KeyError("k")

    async def nosleep(_):
        pass

    with pytest.raises(KeyError):
        asyncio.run(u.retry_async(fn, attempts=2, sleep=nosleep))


def test_retry_async_respeita_retry_after():
    waited = []

    class E(Exception):
        retry_after = 7

    async def fn():
        raise E()

    async def sleep(s):
        waited.append(s)

    with pytest.raises(E):
        asyncio.run(u.retry_async(fn, attempts=2, base_delay=1, sleep=sleep))
    assert waited == [7.0]


def test_atomic_write_e_leftovers(tmp_path):
    p = str(tmp_path / "sub" / "a.txt")
    u.atomic_write_text(p, "oi", mode=0o600)
    assert Path(p).read_text(encoding="utf-8") == "oi"
    (tmp_path / "~tmp_1.part").write_bytes(b"x")
    assert u.clean_leftovers(str(tmp_path), "~tmp_") == 1


def test_atomic_write_nao_reaproveita_tmp_antigo_e_nao_deixa_sobra(tmp_path):
    # Um ``.tmp`` antigo com permissões abertas não pode vazar para o arquivo
    # final (credentials.json/config.ini são gravados com 0600).
    alvo = tmp_path / "credentials.json"
    antigo = tmp_path / "credentials.json.tmp"
    antigo.write_text("lixo")
    antigo.chmod(0o666)

    u.atomic_write_text(str(alvo), "segredo", mode=0o600)

    assert alvo.read_text() == "segredo"
    if os.name != "nt":
        assert (alvo.stat().st_mode & 0o777) == 0o600
    assert antigo.read_text() == "lixo"  # intocado
    sobras = [p.name for p in tmp_path.iterdir() if p.name.endswith(".atomic.tmp")]
    assert sobras == []


def test_atomic_write_usa_nomes_temporarios_distintos(tmp_path, monkeypatch):
    nomes = []
    real_replace = os.replace

    def espiao(origem, destino):
        nomes.append(os.path.basename(origem))
        return real_replace(origem, destino)

    monkeypatch.setattr(os, "replace", espiao)
    u.atomic_write_text(str(tmp_path / "a.ini"), "1")
    u.atomic_write_text(str(tmp_path / "a.ini"), "2")
    assert len(set(nomes)) == 2
    assert all(n.endswith(".atomic.tmp") for n in nomes)
