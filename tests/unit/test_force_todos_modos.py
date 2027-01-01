"""--force em todos os modos: matriz e substituto válido."""

from __future__ import annotations

from types import SimpleNamespace

from tidal_dl.cli.commands import build_parser
from tidal_dl.configuracao.settings import TidalDLSettings
from tidal_dl.downloads.downloader import _gravar_bytes_atomico, _publish_track_files
from tidal_dl.tags.tags_cmd import _force_covers_requested, _retomada_tags


def test_parser_force_todos_comandos_aplicaveis():
    parser = build_parser()
    casos = [
        ["dl", "--force", "x"],
        ["search", "--force", "x"],
        ["retry", "--force"],
        ["fila", "baixar", "--force"],
        ["sync-playlist", "--force", "x"],
        ["sync-favorites", "--force"],
        ["import-playlist", "--force", "x"],
        ["tags", "--force"],
        ["lyrics", "--force"],
        ["organize", "--force"],
        ["duplicates", "--force"],
        ["cleanup", "--force"],
        ["scan", "--force"],
        ["library", "reconcile", "--force"],
        ["config", "reset", "--force"],
        ["login", "--force"],
        ["doctor", "--force"],
        ["watch", "--force"],
        ["update", "--force"],
        ["export-playlist", "--force", "-o", "saida.json", "x"],
    ]
    for argv in casos:
        args = parser.parse_args(argv)  # não levanta SystemExit
        assert any(
            getattr(args, nome, False) for nome in ("force", "force_download", "force_tags", "rescan", "fix")
        ), argv


def test_force_download_sessao_nao_grava_no_config(tmp_path):
    settings = TidalDLSettings()
    parser = build_parser()
    settings.apply_args(parser.parse_args(["dl", "--force", "x"]))
    assert settings.force_download is True
    destino = tmp_path / "config.ini"
    settings.save(str(destino))
    assert "force_download" not in destino.read_text(encoding="utf-8")


def test_publish_force_substitui_so_com_substituto(tmp_path):
    final = tmp_path / "faixa.flac"
    final.write_bytes(b"antigo")
    staged = tmp_path / "novo.flac"
    staged.write_bytes(b"novo")
    _publish_track_files(str(staged), str(final), None, None, substituir=True)
    assert final.read_bytes() == b"novo"
    # Sem substituto válido (staged ausente), existente fica.
    try:
        _publish_track_files(str(tmp_path / "sumiu.flac"), str(final), None, None, substituir=True)
    except OSError:
        pass
    assert final.read_bytes() == b"novo"


def test_bytes_atomico_force_e_sem_force(tmp_path):
    destino = tmp_path / "cover.jpg"
    destino.write_bytes(b"personalizada")
    assert not _gravar_bytes_atomico(str(tmp_path), str(destino), b"nova", "cover.jpg")
    assert destino.read_bytes() == b"personalizada"
    assert _gravar_bytes_atomico(str(tmp_path), str(destino), b"nova", "cover.jpg", substituir=True)
    assert destino.read_bytes() == b"nova"
    assert not list(tmp_path.glob("*.tmp-*"))


def test_cleanup_force_sozinho_nao_apaga():
    args = build_parser().parse_args(["cleanup", "--force"])
    assert args.force is True
    assert args.apagar is False


def test_tags_force_nao_ativa_force_covers():
    args = build_parser().parse_args(["tags", "--force"])
    assert args.force_tags is True
    assert args.force_covers is False
    assert _force_covers_requested(args) is False
    args_com_checkpoint = SimpleNamespace(force_tags=True, resume=True, incremental=True)
    assert _retomada_tags(args_com_checkpoint) == (False, False)
    args_explicitos = build_parser().parse_args(["tags", "--force-covers"])
    assert _force_covers_requested(args_explicitos) is True


def test_duplicates_force_nao_move_sozinho():
    args = build_parser().parse_args(["duplicates", "--force"])
    assert args.force is True
    assert args.mover is False


def test_publish_force_falha_sidecar_restaura_original(tmp_path, monkeypatch):
    """Devin #198: rollback não apaga o original restaurado."""
    import tidal_dl.downloads.downloader as dl

    final = tmp_path / "faixa.flac"
    final.write_bytes(b"antigo")
    staged = tmp_path / "novo.flac"
    staged.write_bytes(b"novo")
    staged_lrc = tmp_path / "staged.lrc"
    staged_lrc.write_text("[00:01.00]x", encoding="utf-8")
    real_replace = dl.os.replace

    def replace_falha_lrc(origem, destino):
        if str(destino).endswith(".lrc"):
            raise OSError("falha sidecar")
        return real_replace(origem, destino)

    monkeypatch.setattr(dl.os, "replace", replace_falha_lrc)
    try:
        _publish_track_files(str(staged), str(final), str(staged_lrc), None, substituir=True)
    except OSError:
        pass
    assert final.read_bytes() == b"antigo"
