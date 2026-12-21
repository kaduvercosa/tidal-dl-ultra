"""Autocorreção de caminho de container iOS antigo no config.

Reinstalar o a-Shell troca o UUID do container; o config restaurado
fica com ``.../Containers/Data/Application/<UUID velho>/Documents/...``
(caso real: ``directory`` no container antigo, download certo pelo
fallback, mas o aviso de destino indisponível voltava toda execução
porque o ``config.ini`` era preservado). Na leitura, esse valor é
regravado uma vez como ``~/Documents/...`` (mesmo sufixo) e o aviso
some. Destino externo realmente indisponível é preservado, sem
regravar. Igual aos irmãos amazon-music-ultra (PR #9) e
deezer-dl-ultra (PR #2).
"""

from __future__ import annotations

import os

import pytest
from tidal_dl.settings import TidalDLSettings

from tidal_dl.auxiliares import doctor, utils
from tidal_dl.configuracao import settings as settings_mod

ANTIGO = "/private/var/mobile/Containers/Data/Application/UUID-ANTIGO/Documents"
EXTERNO = "/var/mobile/Library/Mobile Documents/com~apple~CloudDocs/TidalDownloads"


@pytest.fixture()
def ios(tmp_path, monkeypatch):
    """$HOME = raiz do container novo do a-Shell, com Documents dentro."""
    casa = tmp_path / "Containers" / "Data" / "Application" / "UUID-NOVO"
    (casa / "Documents" / "TidalDownloads").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(casa))
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    monkeypatch.delenv("TIDAL_DL_NO_IOS_AUTODETECT", raising=False)
    assert utils.is_ios()
    return casa


def _gravar_config(pasta, texto):
    pasta.mkdir(parents=True, exist_ok=True)
    caminho = pasta / "config.ini"
    caminho.write_text(texto, encoding="utf-8")
    return caminho


def test_caminho_portatil_container_antigo_so_sufixo_documents(ios):
    corrigir = utils.caminho_portatil_container_antigo
    assert corrigir(f"{ANTIGO}/TidalDownloads") == "~/Documents/TidalDownloads"
    assert corrigir(f"{ANTIGO}/Musica/Sub Pasta") == "~/Documents/Musica/Sub Pasta"
    assert corrigir(ANTIGO) == "~/Documents"
    # Container atual já vale; portátil/relativo não é caminho gravado velho.
    assert corrigir(str(ios / "Documents" / "TidalDownloads")) is None
    assert corrigir("~/Documents/TidalDownloads") is None
    assert corrigir("TidalDownloads") is None
    assert corrigir("$PWD/TidalDownloads") is None
    # Externo indisponível e container sem sufixo Documents: preservados.
    assert corrigir(EXTERNO) is None
    assert corrigir("/Volumes/Externo/TidalDownloads") is None
    assert corrigir("/var/mobile/Containers/Data/Application/UUID-ANTIGO/Library/X") is None
    assert corrigir("") is None
    if os.name == "posix":
        # Barra invertida literal no nome (POSIX): não vira separador
        # na migração -- a pasta restaurada continua sendo uma só.
        assert corrigir(f"{ANTIGO}/AC\\DC") == "~/Documents/AC\\DC"


def test_normalizar_remapeia_container_antigo_com_documents(ios):
    # Em memória (dry-run/config somente-leitura) o destino já é o atual.
    docs = str(ios / "Documents")
    assert utils.normalizar_pasta_download(f"{ANTIGO}/TidalDownloads") == os.path.join(
        docs, "TidalDownloads"
    )
    assert utils.normalizar_pasta_download(ANTIGO) == docs
    # Externo continua intacto na normalização.
    assert utils.normalizar_pasta_download(EXTERNO) == EXTERNO


def test_from_config_regrava_uma_vez_directory_e_video(ios, tmp_path):
    caminho = _gravar_config(
        tmp_path / "cfg",
        "[tidal]\n"
        "# comentário preservado\n"
        f"directory = {ANTIGO}/TidalDownloads\n"
        f"video_directory = {ANTIGO}/Tidal Videos\n"
        "quality = 2\n",
    )
    settings = TidalDLSettings.from_config(str(caminho))
    texto = caminho.read_text(encoding="utf-8")
    assert "directory = ~/Documents/TidalDownloads" in texto
    assert "video_directory = ~/Documents/Tidal Videos" in texto
    assert "# comentário preservado" in texto
    assert "quality = 2" in texto
    assert "UUID-ANTIGO" not in texto
    assert settings.directory == str(ios / "Documents" / "TidalDownloads")
    assert settings.video_directory == str(ios / "Documents" / "Tidal Videos")
    # Uma vez só: a leitura seguinte não regrava nada.
    os.utime(caminho, (1_000_000, 1_000_000))
    TidalDLSettings.from_config(str(caminho))
    assert caminho.read_text(encoding="utf-8") == texto
    assert caminho.stat().st_mtime == 1_000_000


def test_externo_indisponivel_preservado_sem_regravar(ios, tmp_path):
    original = f"[tidal]\ndirectory = {EXTERNO}\nvideo_directory = /Volumes/Externo/Videos\n"
    caminho = _gravar_config(tmp_path / "cfg", original)
    os.utime(caminho, (1_000_000, 1_000_000))
    settings = TidalDLSettings.from_config(str(caminho))
    assert caminho.read_text(encoding="utf-8") == original
    assert caminho.stat().st_mtime == 1_000_000
    assert settings.directory == EXTERNO  # escolha externa intacta


def test_container_atual_nao_regrava(ios, tmp_path):
    original = f"[tidal]\ndirectory = {ios}/Documents/TidalDownloads\n"
    caminho = _gravar_config(tmp_path / "cfg", original)
    os.utime(caminho, (1_000_000, 1_000_000))
    TidalDLSettings.from_config(str(caminho))
    assert caminho.read_text(encoding="utf-8") == original
    assert caminho.stat().st_mtime == 1_000_000


def test_fora_do_ios_nao_regrava(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    # Quando a suíte roda no próprio a-Shell, tmp_path já fica dentro de
    # Containers/Data/Application; aqui simulamos explicitamente um SO não-iOS.
    monkeypatch.setattr(utils, "is_ios", lambda: False)
    original = f"[tidal]\ndirectory = {ANTIGO}/TidalDownloads\n"
    caminho = _gravar_config(tmp_path / "cfg", original)
    settings = TidalDLSettings.from_config(str(caminho))
    assert caminho.read_text(encoding="utf-8") == original
    assert settings.directory == f"{ANTIGO}/TidalDownloads"


def test_dry_run_nao_regrava_config(ios, tmp_path):
    original = f"[tidal]\ndirectory = {ANTIGO}/TidalDownloads\n"
    caminho = _gravar_config(tmp_path / "cfg", original)
    # persistir=False é o caminho do --dry-run: vale só em memória.
    settings = TidalDLSettings.from_config(str(caminho), persistir=False)
    assert caminho.read_text(encoding="utf-8") == original
    assert settings.directory == str(ios / "Documents" / "TidalDownloads")
    # Sem simulação, a leitura seguinte autocorrige normalmente.
    TidalDLSettings.from_config(str(caminho))
    assert "directory = ~/Documents/TidalDownloads" in caminho.read_text(encoding="utf-8")


def test_load_settings_dry_run_nao_regrava(ios, tmp_path):
    import argparse

    from tidal_dl.cli import _load_settings

    original = f"[tidal]\ndirectory = {ANTIGO}/TidalDownloads\n"
    caminho = _gravar_config(tmp_path / "cfg", original)
    paths = {"config_file": str(caminho)}
    settings = _load_settings(paths, argparse.Namespace(dry_run=True))
    assert caminho.read_text(encoding="utf-8") == original
    assert settings.directory == str(ios / "Documents" / "TidalDownloads")
    _load_settings(paths, argparse.Namespace(dry_run=False))
    assert "directory = ~/Documents/TidalDownloads" in caminho.read_text(encoding="utf-8")


def test_doctor_sem_aviso_apos_autocorrecao(ios, tmp_path):
    caminho = _gravar_config(
        tmp_path / "cfg", f"[tidal]\ndirectory = {ANTIGO}/TidalDownloads\n"
    )
    settings = TidalDLSettings.from_config(str(caminho))
    checks = doctor.check_directory(settings.directory)
    assert checks[0].level == doctor.PASS
    assert "ainda não existe" not in checks[0].detail


def test_falha_ao_gravar_nao_bloqueia(ios, tmp_path, monkeypatch):
    original = f"[tidal]\ndirectory = {ANTIGO}/TidalDownloads\n"
    caminho = _gravar_config(tmp_path / "cfg", original)

    def _falha(*_args, **_kwargs):
        raise OSError("somente leitura")

    monkeypatch.setattr(settings_mod, "gravar_texto", _falha)
    settings = TidalDLSettings.from_config(str(caminho))
    assert settings.directory == str(ios / "Documents" / "TidalDownloads")
    assert caminho.read_text(encoding="utf-8") == original


def test_opcoes_irmas_recuadas_preservadas(ios, tmp_path):
    caminho = _gravar_config(
        tmp_path / "cfg",
        "[tidal]\n"
        f"    directory = {ANTIGO}/TidalDownloads\n"
        "    quality = 2\n"
        "    check_storage = false\n",
    )
    TidalDLSettings.from_config(str(caminho))
    texto = caminho.read_text(encoding="utf-8")
    assert "directory = ~/Documents/TidalDownloads" in texto
    assert "quality = 2" in texto and "check_storage = false" in texto
    relido = TidalDLSettings.from_config(str(caminho))
    assert relido.quality == 2 and relido.check_storage is False


def test_default_herdado_corrigido_na_origem(ios, tmp_path):
    caminho = _gravar_config(
        tmp_path / "cfg",
        f"[DEFAULT]\ndirectory = {ANTIGO}/TidalDownloads\n[tidal]\nquality = 2\n",
    )
    settings = TidalDLSettings.from_config(str(caminho))
    texto = caminho.read_text(encoding="utf-8")
    assert texto.count("directory") == 1  # sem cópia local por cima da herança
    assert "[DEFAULT]\ndirectory = ~/Documents/TidalDownloads" in texto
    assert settings.directory == str(ios / "Documents" / "TidalDownloads")


def test_explicito_sobrescreve_default_sem_tocar_nele(ios, tmp_path):
    caminho = _gravar_config(
        tmp_path / "cfg",
        f"[DEFAULT]\ndirectory = {ANTIGO}/Outra Pasta\n"
        f"[tidal]\ndirectory = {ANTIGO}/TidalDownloads\n",
    )
    TidalDLSettings.from_config(str(caminho))
    texto = caminho.read_text(encoding="utf-8")
    assert f"[DEFAULT]\ndirectory = {ANTIGO}/Outra Pasta" in texto
    assert "[tidal]\ndirectory = ~/Documents/TidalDownloads" in texto


def test_cabecalho_com_comentario_corrige_secao_local(ios, tmp_path):
    caminho = _gravar_config(
        tmp_path / "cfg",
        f"[DEFAULT]\ndirectory = /Volumes/Music\n[tidal] # iOS\ndirectory = {ANTIGO}/Music\n",
    )
    TidalDLSettings.from_config(str(caminho))
    texto = caminho.read_text(encoding="utf-8")
    assert "[DEFAULT]\ndirectory = /Volumes/Music" in texto
    assert "[tidal] # iOS\ndirectory = ~/Documents/Music" in texto


def test_continuacao_com_colchete_nao_e_cabecalho(ios, tmp_path):
    caminho = _gravar_config(
        tmp_path / "cfg",
        "[DEFAULT]\ndirectory = /Volumes/Music\n"
        "[tidal]\n"
        "on_complete = echo concluído\n"
        '    [ -d "$HOME/Archive" ] && echo ok\n'
        f"directory = {ANTIGO}/Music\n",
    )
    TidalDLSettings.from_config(str(caminho))
    texto = caminho.read_text(encoding="utf-8")
    assert "[DEFAULT]\ndirectory = /Volumes/Music" in texto
    assert '    [ -d "$HOME/Archive" ] && echo ok' in texto
    assert "directory = ~/Documents/Music" in texto
    assert "UUID-ANTIGO" not in texto


def test_valor_multilinha_regrava_com_continuacao_recuada(ios, tmp_path):
    # devin-ai PR #103: continuação sem recuo corrompia o config.ini e a
    # releitura rejeitava o arquivo inteiro.
    caminho = _gravar_config(
        tmp_path / "cfg", f"[tidal]\ndirectory = {ANTIGO}/Musica\n    Colecao\n"
    )
    settings = TidalDLSettings.from_config(str(caminho))
    texto = caminho.read_text(encoding="utf-8")
    assert "directory = ~/Documents/Musica\n    Colecao\n" in texto
    esperado = str(ios / "Documents" / "Musica\nColecao")
    assert settings.directory == esperado
    # Releitura com o mesmo parser: válida e sem regravar de novo.
    os.utime(caminho, (1_000_000, 1_000_000))
    relido = TidalDLSettings.from_config(str(caminho))
    assert relido.directory == esperado
    assert caminho.stat().st_mtime == 1_000_000


def test_resolve_directory_normaliza_container_antigo(ios, tmp_path):
    # devin-ai PR #103: no --dry-run offline o config não é regravado e a
    # leitura crua do ramo offline encontrava o UUID antigo.
    caminho = _gravar_config(
        tmp_path / "cfg", f"[tidal]\ndirectory = {ANTIGO}/TidalDownloads\n"
    )
    assert doctor.resolve_directory(str(caminho)) == str(ios / "Documents" / "TidalDownloads")
    # Sem [tidal], o [DEFAULT] herdado também resolve normalizado.
    caminho_default = _gravar_config(
        tmp_path / "cfg2", f"[DEFAULT]\ndirectory = {ANTIGO}/TidalDownloads\n"
    )
    assert doctor.resolve_directory(str(caminho_default)) == str(
        ios / "Documents" / "TidalDownloads"
    )


def test_ios_home_subpasta_nao_confunde_container_atual(ios, tmp_path, monkeypatch):
    # devin-ai PR #103: TIDAL_DL_IOS_HOME em subpasta de Documents não
    # identifica o container atual; destino absoluto válido no Documents
    # atual, fora da base, não é container antigo nem é regravado.
    monkeypatch.setenv("TIDAL_DL_IOS_HOME", str(ios / "Documents" / "DadosTidal"))
    atual = str(ios / "Documents" / "Musica")
    assert utils.caminho_portatil_container_antigo(atual) is None
    assert utils.normalizar_pasta_download(atual) == atual
    original = f"[tidal]\ndirectory = {atual}\n"
    caminho = _gravar_config(tmp_path / "cfg", original)
    settings = TidalDLSettings.from_config(str(caminho))
    assert caminho.read_text(encoding="utf-8") == original
    assert settings.directory == atual
    # O antigo, esse sim, continua autocorrigido p/ a base configurada.
    caminho_antigo = _gravar_config(
        tmp_path / "cfg2", f"[tidal]\ndirectory = {ANTIGO}/Musica\n"
    )
    settings_antigo = TidalDLSettings.from_config(str(caminho_antigo))
    assert "directory = ~/Documents/Musica" in caminho_antigo.read_text(encoding="utf-8")
    assert settings_antigo.directory == str(ios / "Documents" / "DadosTidal" / "Musica")


def test_ios_home_relativo_nao_duplica_base_no_doctor_fix(ios, tmp_path, monkeypatch):
    # devin-ai PR #103: base relativa + directory relativo fazia o
    # doctor --fix criar DadosTidal/DadosTidal/Musica.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TIDAL_DL_IOS_HOME", "DadosTidal")
    caminho = _gravar_config(tmp_path / "cfg", "[tidal]\ndirectory = Musica\n")
    resolvido = doctor.resolve_directory(str(caminho))
    assert resolvido == str(tmp_path / "DadosTidal" / "Musica")
    # Normalizar de novo é idempotente (sem duplicar a base).
    assert utils.normalizar_pasta_download(resolvido) == resolvido
    fixes = doctor.apply_fixes(
        config_file=str(caminho),
        directory=resolvido,
        credentials_file=str(tmp_path / "credentials.json"),
    )
    assert any(f.name == "Pasta de downloads" and f.ok for f in fixes)
    assert (tmp_path / "DadosTidal" / "Musica").is_dir()
    assert not (tmp_path / "DadosTidal" / "DadosTidal").exists()


def test_container_de_outro_app_existente_preservado(ios, tmp_path):
    # devin-ai PR #106: pasta de outro app exposta no Arquivos também mora
    # em Containers/Data/Application/<UUID>/Documents; se ela existe, é
    # destino válido escolhido -- não é instalação antiga do a-Shell.
    outro = tmp_path / "Containers" / "Data" / "Application" / "UUID-OUTRO" / "Documents" / "Biblioteca"
    outro.mkdir(parents=True)
    assert utils.caminho_portatil_container_antigo(str(outro)) is None
    assert utils.normalizar_pasta_download(str(outro)) == str(outro)
    original = f"[tidal]\ndirectory = {outro}\n"
    caminho = _gravar_config(tmp_path / "cfg", original)
    settings = TidalDLSettings.from_config(str(caminho))
    assert caminho.read_text(encoding="utf-8") == original
    assert settings.directory == str(outro)


def test_doctor_e_cleanup_sem_gravar_nao_regravam_config(ios, tmp_path, monkeypatch, capsys):
    # devin-ai PR #106: diagnóstico/simulação prometem não gravar; a
    # autocorreção vale só em memória até um fluxo de escrita.
    import asyncio

    from tidal_dl import cli

    pasta_cfg = tmp_path / "cfgdir" / "tidal-dl"
    caminho = _gravar_config(pasta_cfg, f"[tidal]\ndirectory = {ANTIGO}/TidalDownloads\n")
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path / "cfgdir"))
    original = caminho.read_text(encoding="utf-8")
    os.utime(caminho, (1_000_000, 1_000_000))
    assert asyncio.run(cli.async_main(["doctor", "--json"])) == 0
    capsys.readouterr()
    assert caminho.read_text(encoding="utf-8") == original
    assert caminho.stat().st_mtime == 1_000_000
    assert asyncio.run(cli.async_main(["cleanup"])) == 0
    capsys.readouterr()
    assert caminho.read_text(encoding="utf-8") == original
    assert caminho.stat().st_mtime == 1_000_000
    # Com --fix, o diagnóstico pode gravar e a autocorreção persiste.
    assert asyncio.run(cli.async_main(["doctor", "--fix", "--json"])) == 0
    capsys.readouterr()
    assert "directory = ~/Documents/TidalDownloads" in caminho.read_text(encoding="utf-8")
