"""Porta top-level `adicionar`: alias exato de `fila adicionar`.

Paridade com o ultra-core (`python3 -m ultra_core adicionar "LINK"`) e
com o qobuz-dl-ultra: mesma fila única, confirmação em texto puro com
nome, `--perfil` e flags guardadas preservados, `--simular` sem gravar
nem consultar o nome, `--help` antes do link sem adicionar e link
inválido sem devolver a URL crua (query/token).
"""

from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace

import pytest

from tidal_dl import cli
from tidal_dl.auxiliares import fila
from tidal_dl.auxiliares.completion import gerar_completion
from tidal_dl.cli.commands import build_parser
from tidal_dl.configuracao import perfil
from tidal_dl.ui import welcome

pytestmark = pytest.mark.unit

ALBUM = "https://tidal.com/browse/album/123"
FAIXA = "https://tidal.com/browse/track/456"
QOBUZ = "https://open.qobuz.com/album/abc123"


@pytest.fixture(autouse=True)
def _ambiente(tmp_path, monkeypatch):
    monkeypatch.setenv("ULTRA_DL_FILA_DIR", str(tmp_path / "fila"))
    monkeypatch.setenv("ULTRA_DL_FILA_REDE", "0")
    monkeypatch.delenv(perfil.ENV, raising=False)
    monkeypatch.delenv("TIDAL_DL_PROXY", raising=False)
    monkeypatch.delenv("TIDAL_DL_ATALHO", raising=False)
    monkeypatch.delenv(fila.ENV_DELEGADO, raising=False)
    monkeypatch.delenv(fila.ENV_SESSAO, raising=False)
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    fila._ultimo_erro.clear()
    return tmp_path


def _rodar(*argv: str) -> int:
    try:
        return asyncio.run(cli.async_main(list(argv)))
    except SystemExit as saida:
        return int(saida.code or 0)


# --- parser / superfícies ----------------------------------------------------
def test_parser_adicionar_e_alias_add():
    a = build_parser().parse_args(["adicionar", ALBUM, FAIXA])
    assert (a.command, a.items) == ("adicionar", [ALBUM, FAIXA])
    b = build_parser().parse_args(["add", ALBUM])
    assert b.command == "add" and b.items == [ALBUM]
    c = build_parser().parse_args(["fila", "add", ALBUM])
    assert (c.command, c.action, c.items) == ("fila", "add", [ALBUM])
    assert "adicionar" in welcome.COMMAND_DESCRIPTIONS_PT
    assert "adicionar" in welcome.COMMAND_USAGE
    script = gerar_completion(build_parser(), "bash")
    assert "adicionar" in script and "--simular" in script


def test_adicionar_nao_liga_banner_do_atalho():
    assert cli._atalho_pedido(["adicionar", ALBUM, "--atalho"]) is False
    assert cli._atalho_pedido(["fila", "adicionar", ALBUM, "-d", "baixar", "--atalho"]) is False
    assert cli._atalho_pedido(["fila", "baixar", "--atalho"]) is True


# --- equivalência das portas -------------------------------------------------
def test_top_level_equivale_a_fila_adicionar(capsys, tmp_path, monkeypatch):
    fila.Fila().guardar_nome_do_link(ALBUM, "Artista — Título")
    assert _rodar("adicionar", ALBUM) == 0
    saida_top = capsys.readouterr().out
    assert fila.Fila().contar_pendentes() == 1
    assert "[ TIDAL · ÁLBUM ] Artista — Título" in saida_top
    assert "\x1b" not in saida_top and "{" not in saida_top
    # Sem config.ini: adicionar não dispara assistente nem login.
    assert not list(tmp_path.rglob("config.ini"))

    monkeypatch.setenv("ULTRA_DL_FILA_DIR", str(tmp_path / "outra"))
    fila.Fila().guardar_nome_do_link(ALBUM, "Artista — Título")
    assert _rodar("fila", "adicionar", ALBUM) == 0
    assert capsys.readouterr().out == saida_top


def test_top_level_aceita_link_do_qobuz(capsys):
    fila.Fila().guardar_nome_do_link(QOBUZ, "Artista — Álbum")
    assert _rodar("adicionar", QOBUZ) == 0
    assert "[ QOBUZ · ÁLBUM ] Artista — Álbum" in capsys.readouterr().out
    (item,) = fila.Fila().pendentes()
    assert item.dono == "qobuz"


def test_top_level_perfil_antes_e_depois_do_link(capsys):
    assert _rodar("--perfil", "casa", "adicionar", ALBUM) == 0
    capsys.readouterr()
    assert _rodar("adicionar", FAIXA, "--perfil", "trabalho") == 0
    capsys.readouterr()
    perfis = {item.link: item.perfil for item in fila.Fila().pendentes()}
    assert perfis == {ALBUM: "casa", FAIXA: "trabalho"}


def test_perfil_depois_de_flag_guardada_identifica_o_pedido(capsys):
    assert _rodar("--perfil", "casa", "adicionar", ALBUM) == 0
    capsys.readouterr()
    assert (
        _rodar(
            "--perfil",
            "casa",
            "adicionar",
            ALBUM,
            "--max-workers",
            "1",
            "--perfil",
            "trabalho",
        )
        == 0
    )
    saida = capsys.readouterr().out
    assert "Já está na fila" not in saida
    perfis = {i.perfil: list(i.flags) for i in fila.Fila().pendentes()}
    assert perfis == {"casa": [], "trabalho": ["--max-workers", "1"]}


def test_flags_guardadas_depois_do_link(capsys):
    assert _rodar("adicionar", ALBUM, "-q", "4", "--so-videos") == 0
    capsys.readouterr()
    (item,) = fila.Fila().pendentes()
    assert item.flags == ["-q", "4", "--so-videos"]
    # `fila adicionar` guarda do mesmo jeito (mesma porta, mesmo item).
    assert _rodar("fila", "adicionar", FAIXA, "-q", "3") == 0
    capsys.readouterr()
    flags = {i.link: i.flags for i in fila.Fila().pendentes()}
    assert flags[FAIXA] == ["-q", "3"]


def test_opcao_de_rede_depois_do_link_e_flag_guardada(capsys):
    assert _rodar("adicionar", ALBUM, "--max-workers", "1", "--limit-rate=500k") == 0
    capsys.readouterr()
    (item,) = fila.Fila().pendentes()
    assert item.flags == ["--max-workers", "1", "--limit-rate=500k"]
    links, opcoes, guardadas = fila.separar_adicionar(["--max-workers", "1", ALBUM, "--segment-workers=2"])
    assert links == [ALBUM] and "--max-workers" in opcoes
    assert guardadas == ["--segment-workers=2"]


def test_flag_antes_do_link_e_uso_errado_sem_adicionar(capsys):
    assert _rodar("adicionar", "-q", "4", ALBUM) == 2
    capsys.readouterr()
    assert _rodar("adicionar", "--inventada", ALBUM) == 2
    capsys.readouterr()
    assert fila.Fila().contar_pendentes() == 0


def test_separar_adicionar_casos_de_borda():
    links, opcoes, guardadas = fila.separar_adicionar([ALBUM, "--", "--help"])
    assert links == [ALBUM] and opcoes == [] and guardadas == ["--help"]
    links, opcoes, guardadas = fila.separar_adicionar(["--", ALBUM, FAIXA])
    assert links == [ALBUM, FAIXA] and guardadas == []
    links, opcoes, guardadas = fila.separar_adicionar([ALBUM, "-q", "4", "--simular", "--perfil=casa"])
    assert links == [ALBUM]
    assert opcoes == ["--simular", "--perfil=casa"]
    assert guardadas == ["-q", "4"]


# --- simular -----------------------------------------------------------------
def test_simular_nao_grava_nem_consulta_nome(capsys, monkeypatch):
    monkeypatch.delenv("ULTRA_DL_FILA_REDE")
    chamadas = []
    monkeypatch.setattr(fila, "buscar_nome", lambda *a, **kw: chamadas.append(a) or "X — Y")
    monkeypatch.setattr(fila, "buscar_nome_qobuz", lambda *a, **kw: chamadas.append(a) or "X — Y")
    assert _rodar("adicionar", "--simular", ALBUM) == 0
    saida = capsys.readouterr().out
    assert "Simulação" in saida and "nada foi gravado" in saida
    assert "[ TIDAL · ÁLBUM ] 123" in saida
    assert chamadas == []
    assert fila.Fila().contar_pendentes() == 0
    assert _rodar("fila", "adicionar", ALBUM, "--simular") == 0
    capsys.readouterr()
    assert fila.Fila().contar_pendentes() == 0


def test_executar_simular_e_flags(capsys):
    assert fila.executar("adicionar", [ALBUM], simular=True) == 0
    assert "Simulação" in capsys.readouterr().out
    assert fila.Fila().contar_pendentes() == 0
    assert fila.executar("add", [ALBUM], flags=["-q", "4"]) == 0
    capsys.readouterr()
    (item,) = fila.Fila().pendentes()
    assert item.flags == ["-q", "4"]


# --- ajuda e link inválido ---------------------------------------------------
def test_help_antes_do_link_nao_adiciona(capsys):
    assert _rodar("adicionar", "--help", ALBUM) == 0
    capsys.readouterr()
    assert fila.Fila().contar_pendentes() == 0


def test_help_depois_do_link_e_flag_guardada(capsys):
    assert _rodar("adicionar", ALBUM, "--help") == 0
    capsys.readouterr()
    (item,) = fila.Fila().pendentes()
    assert item.flags == ["--help"]


def test_link_invalido_sem_query_nem_token(capsys):
    codigo = _rodar("adicionar", "https://exemplo.com/album/1?token=<redacted>")
    saida = capsys.readouterr().out
    assert codigo == 2
    assert "Link não reconhecido" in saida
    assert "segredo123" not in saida and "token=" not in saida
    assert fila.Fila().contar_pendentes() == 0


def test_sem_link_e_uso_errado(capsys):
    assert _rodar("adicionar") == 2
    assert "adicionar LINK" in capsys.readouterr().err


def test_proxy_invalido_nao_adiciona(capsys):
    assert _rodar("adicionar", "--proxy", "ftp://host", ALBUM) == 2
    capsys.readouterr()
    assert fila.Fila().contar_pendentes() == 0
    # Simular não consulta nome: proxy nem é validado.
    assert _rodar("adicionar", "--simular", "--proxy", "ftp://host", ALBUM) == 0
    capsys.readouterr()
    assert fila.Fila().contar_pendentes() == 0


# --- porta leve --------------------------------------------------------------
def test_porta_leve_simular_flags_e_add(capsys):
    assert fila.main(["adicionar", "--simular", ALBUM]) == 0
    assert "Simulação" in capsys.readouterr().out
    assert fila.Fila().contar_pendentes() == 0
    assert fila.main(["add", ALBUM, "-q", "4"]) == 0
    capsys.readouterr()
    (item,) = fila.Fila().pendentes()
    assert item.flags == ["-q", "4"]
    assert fila.main(["adicionar", FAIXA, "--help"]) == 0
    capsys.readouterr()
    flags = {i.link: i.flags for i in fila.Fila().pendentes()}
    assert flags[FAIXA] == ["--help"]


def test_porta_leve_perfil_depois_da_acao_vence(capsys):
    assert fila.main(["--perfil", "casa", "adicionar", ALBUM, "--perfil", "trabalho"]) == 0
    capsys.readouterr()
    (item,) = fila.Fila().pendentes()
    assert item.perfil == "trabalho"
    assert fila.main(["--profile", "casa", "adicionar", FAIXA, "--profile=trabalho"]) == 0
    capsys.readouterr()
    perfis = {i.link: i.perfil for i in fila.Fila().pendentes()}
    assert perfis[FAIXA] == "trabalho"


def test_listar_mostra_flags_sem_valores(capsys):
    f = fila.Fila()
    f.adicionar(ALBUM, flags=["-d", "/segredo/caminho", "--proxy", "http://u:senha@host"])
    assert fila.executar("listar", [], f) == 0
    saida = capsys.readouterr().out
    assert "(flags guardadas)" in saida
    assert "segredo" not in saida and "senha" not in saida


# --- consumidor --------------------------------------------------------------
class _TidalFalso:
    def __init__(self, directory="/musicas/sessao", video_directory="/videos/sessao"):
        self.settings = SimpleNamespace(
            directory=directory,
            video_directory=video_directory,
            dry_run=False,
            tag_only=False,
            so_videos=False,
            sem_videos=False,
            albums_only=False,
        )
        self.api = object()

    async def initialize(self):  # pragma: no cover - não deve ser chamado
        raise AssertionError("item com flags não baixa nativo")

    async def download_urls(self, urls, include_eps=False):  # pragma: no cover
        raise AssertionError("item com flags não baixa nativo")


def _baixar_item(monkeypatch, item, *, tidal=None, opcoes_rodada=None):
    chamadas = []

    def delegar(link, programa, **kw):
        chamadas.append((link, programa, kw))
        return {"ok": True, "dados": {}, "detalhe": {}, "motivo": ""}

    monkeypatch.setattr(fila, "sem_subprocesso", lambda: False)
    monkeypatch.setattr(fila, "delegar", delegar)
    f = fila.Fila()
    baixar_item, _problemas, _detalhes, _duracoes, fechar, _selecao = cli._contexto_fila(
        tidal or _TidalFalso(), f, None, opcoes_rodada=opcoes_rodada
    )
    try:
        asyncio.run(baixar_item(item.link, item, 1, 1))
    finally:
        fechar()
    return chamadas


def test_consumir_item_nativo_com_flags_delega_ao_dono(monkeypatch):
    f = fila.Fila()
    f.adicionar(ALBUM, flags=["-q", "3", "-q", "4"])
    (item,) = f.pendentes()
    chamadas = _baixar_item(monkeypatch, item)
    assert len(chamadas) == 1
    link, programa, kw = chamadas[0]
    assert (link, programa) == (ALBUM, "tidal")
    # Destino da sessão herdado + flags do item (repetidas preservadas).
    assert kw["extra"] == [
        "-d",
        "/musicas/sessao",
        "--video-directory",
        "/videos/sessao",
        "-q",
        "3",
        "-q",
        "4",
    ]


def test_destino_do_item_nao_e_sobrescrito(monkeypatch):
    assert fila.tem_destino_guardado(["-d/musicas/teste"])
    assert fila.tem_destino_guardado(["--directory=/musicas/teste"])
    assert fila.tem_destino_guardado(["--video-directory=/videos/teste"], "--video-directory")
    assert not fila.tem_destino_guardado(["-q", "4"])
    f = fila.Fila()
    f.adicionar(
        ALBUM,
        flags=["-d/musicas/item", "--video-directory=/videos/item"],
    )
    (item,) = f.pendentes()
    chamadas = _baixar_item(monkeypatch, item)
    assert chamadas[0][2]["extra"] == ["-d/musicas/item", "--video-directory=/videos/item"]


@pytest.mark.parametrize("flag", ["--help", "--dry-run", "--version", "--tag-only"])
def test_consumir_flag_que_nao_baixa_falha_sem_delegar(monkeypatch, flag):
    f = fila.Fila()
    f.adicionar(ALBUM, flags=[flag])
    (item,) = f.pendentes()
    with pytest.raises(RuntimeError, match="não baixa"):
        _baixar_item(monkeypatch, item)


def test_fila_dir_do_ambiente_e_o_mesmo():
    # A fixture aponta a fila única p/ tmp: nenhuma porta cria outra.
    assert fila.Fila().dir == os.environ["ULTRA_DL_FILA_DIR"]


def test_opcoes_rodada_serializa_explicitas_e_item_vence(monkeypatch):
    from tidal_dl.cli.commands import build_parser

    args = build_parser().parse_args(
        [
            "dl",
            "--eps",
            "--limit-rate",
            "500k",
            "--no-db",
            "--no-check-storage",
            "--provedor",
            "lrclib",
            "-q",
            "2",
            "--webhook",
            "https://exemplo.invalid/hook",
            "@fila",
        ]
    )
    opcoes = cli._opcoes_rodada(args)
    assert "--eps" in opcoes
    assert "--limit-rate=500k" in opcoes
    assert "--no-db" in opcoes and "--no-check-storage" in opcoes
    assert "--provedor=lrclib" in opcoes
    assert not any(o.startswith("--webhook") for o in opcoes)  # hook é da rodada
    f = fila.Fila()
    f.adicionar(ALBUM, flags=["-q", "4"])
    (item,) = f.pendentes()
    chamadas = _baixar_item(monkeypatch, item, opcoes_rodada=opcoes)
    extra = chamadas[0][2]["extra"]
    # Rodada como base, destino da sessão herdado, item por último.
    assert extra.index("--eps") < extra.index("--quality=2")
    assert extra[-2:] == ["-q", "4"]


def test_opcoes_rodada_valor_com_hifen_e_conflitos_do_item(monkeypatch):
    from tidal_dl.cli.commands import build_parser

    args = build_parser().parse_args(
        [
            "dl",
            "--track-format=-{track_title}",
            "--provedor",
            "lrclib",
            "--with-credits",
            "--no-multi-tags",
            "--so-videos",
            "@fila",
        ]
    )
    opcoes = cli._opcoes_rodada(args)
    assert "--track-format=-{track_title}" in opcoes
    f = fila.Fila()
    f.adicionar(
        ALBUM,
        flags=["--provedor", "tidal", "--no-credits", "--multi-tags", "--sem-videos"],
    )
    (item,) = f.pendentes()
    tidal = _TidalFalso()
    tidal.settings.so_videos = True
    chamadas = _baixar_item(monkeypatch, item, tidal=tidal, opcoes_rodada=opcoes)
    extra = chamadas[0][2]["extra"]
    # Item redefine provedor/créditos/tags/vídeos: herdadas saem.
    assert "--provedor=lrclib" not in extra
    assert "--with-credits" not in extra
    assert "--no-multi-tags" not in extra
    assert "--so-videos" not in extra
    assert extra[-5:] == [
        "--provedor",
        "tidal",
        "--no-credits",
        "--multi-tags",
        "--sem-videos",
    ]


def test_qobuz_delegado_preserva_destino_explicito_da_sessao(monkeypatch):
    # Decisão do Eduardo (2026-12-24): -d explícito da rodada vale p/
    # o item Qobuz delegado; sem ele, cai na pasta do config do Tidal.
    f = fila.Fila()
    f.adicionar(QOBUZ)
    (item,) = f.pendentes()
    chamadas = _baixar_item(monkeypatch, item, opcoes_rodada=["--directory=/sessao/explicita"])
    link, programa, kw = chamadas[0]
    assert (link, programa) == (QOBUZ, "qobuz")
    assert kw["extra"] == ["-d", "/sessao/explicita"]


def test_qobuz_delegado_sem_destino_explicito_usa_config_tidal(monkeypatch):
    f = fila.Fila()
    f.adicionar(QOBUZ)
    (item,) = f.pendentes()
    chamadas = _baixar_item(monkeypatch, item)
    assert chamadas[0][2]["extra"] == ["-d", "/musicas/sessao"]


def test_qobuz_delegado_destino_do_item_vence_sessao_e_config(monkeypatch):
    f = fila.Fila()
    f.adicionar(QOBUZ, flags=["-d", "/musicas/item"])
    (item,) = f.pendentes()
    chamadas = _baixar_item(monkeypatch, item, opcoes_rodada=["--directory=/sessao/explicita"])
    assert chamadas[0][2]["extra"] == ["-d", "/musicas/item"]


def test_destino_audio_nao_esconde_destino_video_da_sessao(monkeypatch):
    assert not fila.tem_destino_guardado(["-d", "/musicas/item"], "--video-directory")
    f = fila.Fila()
    f.adicionar(ALBUM, flags=["-d", "/musicas/item"])
    (item,) = f.pendentes()
    chamadas = _baixar_item(monkeypatch, item)
    assert chamadas[0][2]["extra"] == [
        "--video-directory",
        "/videos/sessao",
        "-d",
        "/musicas/item",
    ]


@pytest.mark.parametrize("flag", ["--dry-r", "--ta", "--h", "-vh"])
def test_flag_que_nao_baixa_abreviada(monkeypatch, flag):
    assert fila.flag_que_nao_baixa([flag]) == flag
    f = fila.Fila()
    f.adicionar(ALBUM, flags=[flag])
    (item,) = f.pendentes()
    with pytest.raises(RuntimeError, match="não baixa"):
        _baixar_item(monkeypatch, item)


def test_item_gravado_so_do_dono():
    import stat

    f = fila.Fila()
    f.adicionar(ALBUM, flags=["--proxy", "http://u:senha@host"])
    (item,) = f.pendentes()
    if os.name != "nt":
        assert stat.S_IMODE(os.stat(item.caminho).st_mode) == 0o600


def test_delegado_no_processo_restaura_limitador_e_marca_ambiente(monkeypatch):
    import sys
    import types

    from tidal_dl import rede

    chamadas = []
    modulo = types.ModuleType("tidal_dl.cli")

    async def async_main(argv):
        chamadas.append(os.environ.get(fila.ENV_DELEGADO))
        rede.definir_limite(500 * 1024)
        return 0

    modulo.async_main = async_main
    monkeypatch.setitem(sys.modules, "tidal_dl.cli", modulo)
    rede.definir_limite(1024 * 1024)
    try:
        resultado = asyncio.run(fila.delegar_no_processo(ALBUM, "tidal"))
        assert resultado["ok"] is True
        assert chamadas == ["1"]
        assert rede.limite_atual() == 1024 * 1024
        assert fila.ENV_DELEGADO not in os.environ
    finally:
        rede.definir_limite(None)


def test_delegado_nao_abre_assistente_com_config_pendente(monkeypatch, tmp_path):
    baixados = []

    class TidalDelegado:
        def __init__(self, settings, paths=None):
            self.settings = settings
            self.api = None

        async def initialize(self):
            self.api = object()

        async def download_urls(self, urls, include_eps=False):
            baixados.extend(urls)
            return {"failed": 0}

        async def aclose(self):
            return None

    monkeypatch.setattr(cli, "TidalDL", TidalDelegado)
    monkeypatch.setenv(fila.ENV_DELEGADO, "1")
    # Sem config.ini (assistente pendente): delegado baixa direto.
    assert _rodar("dl", "-q", "4", ALBUM) == 0
    assert baixados == [ALBUM]


def test_conflito_multi_tags_preserva_musicbrainz_e_varios_discos():
    herdadas = [
        "--musicbrainz",
        "--multiple-disc-one-dir",
        "--multiple-disc-prefix=CD",
        "--multi-tags",
    ]
    assert cli._sem_herdadas_conflitantes(herdadas, ["--no-multi-tags"]) == herdadas[:3]
    assert cli._sem_herdadas_conflitantes(herdadas, ["--multi-"]) == herdadas[:3]
    assert cli._sem_herdadas_conflitantes(herdadas, ["--no-mu"]) == herdadas[:3]
    assert cli._sem_herdadas_conflitantes(herdadas, ["--musicbrainz"]) == herdadas
    assert cli._sem_herdadas_conflitantes(herdadas, ["--multiple-disc-one-dir"]) == herdadas
