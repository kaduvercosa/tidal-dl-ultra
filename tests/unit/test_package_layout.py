"""Compatibilidade dos módulos agrupados por domínio."""

from importlib import import_module


def test_apple_legacy_imports_alias_domain_modules():
    old_path = import_module("tidal_dl.apple_cover")
    domain_path = import_module("tidal_dl.apple.cover")

    assert old_path is domain_path
    assert old_path.get_apple_hq_cover is domain_path.get_apple_hq_cover


def test_library_legacy_imports_alias_domain_modules():
    old_path = import_module("tidal_dl.library_db")
    domain_path = import_module("tidal_dl.biblioteca.library_db")

    assert old_path is domain_path


def test_vocabulary_legacy_import_aliases_domain_module():
    old_path = import_module("tidal_dl.vocabulario")
    domain_path = import_module("tidal_dl.biblioteca.vocabulario")

    assert old_path is domain_path


def test_lyrics_legacy_import_aliases_domain_module():
    old_path = import_module("tidal_dl.lyrics_cmd")
    domain_path = import_module("tidal_dl.letras.lyrics_cmd")

    assert old_path is domain_path


def test_tags_legacy_import_aliases_domain_module():
    old_path = import_module("tidal_dl.metadata")
    domain_path = import_module("tidal_dl.tags.metadata")

    assert old_path is domain_path


def test_ui_legacy_import_aliases_domain_module():
    old_path = import_module("tidal_dl.color")
    domain_path = import_module("tidal_dl.ui.color")

    assert old_path is domain_path


def test_download_progress_path_does_not_shadow_terminal_progress():
    old_path = import_module("tidal_dl.progress")
    domain_path = import_module("tidal_dl.ui.progress_tracker")
    terminal_ui = import_module("tidal_dl.ui")

    assert old_path is domain_path
    assert callable(terminal_ui.progress)


def test_playlist_legacy_import_aliases_domain_module():
    old_path = import_module("tidal_dl.playlist_import")
    domain_path = import_module("tidal_dl.playlists.playlist_import")

    assert old_path is domain_path


def test_api_v2_legacy_import_aliases_domain_module():
    old_path = import_module("tidal_dl.api_v2")
    domain_path = import_module("tidal_dl.api.api_v2")

    assert old_path is domain_path


def test_download_legacy_import_aliases_domain_module():
    old_path = import_module("tidal_dl.downloader")
    domain_path = import_module("tidal_dl.downloads.downloader")

    assert old_path is domain_path


def test_network_legacy_import_aliases_domain_module():
    old_path = import_module("tidal_dl.net")
    domain_path = import_module("tidal_dl.rede.net")

    assert old_path is domain_path


def test_auxiliary_legacy_import_aliases_domain_module():
    old_path = import_module("tidal_dl.postprocess")
    domain_path = import_module("tidal_dl.auxiliares.postprocess")

    assert old_path is domain_path


def test_configuration_legacy_import_aliases_domain_module():
    old_path = import_module("tidal_dl.settings")
    domain_path = import_module("tidal_dl.configuracao.settings")

    assert old_path is domain_path
