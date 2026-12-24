"""Regressão: resultado do Atalho é SÓ o resumo total da fila.

Bug reportado pelo Eduardo (2026-12-24, faixa avulsa do Qobuz pelo
Atalho): linhas de barra tqdm ``0%...100%`` com tamanhos/tempos saíam
antes do resumo. Determinação: "deveria aparecer só o resumo total da
fila, independente dos tipos de conteúdo que foram baixados".

Matriz coberta aqui, sem rede e sem baixar nada (Tidal falso que emite
os eventos do downloader + todo o barulho intermediário que o terminal
mostraria; Qobuz delegado falso despejando barra/banner/JSON):

- faixa/álbum/playlist/vídeo, sequencial e paralelo;
- sucesso, parcial, falha total e retry (parcial/sem falha/ocupada);
- portas ``dl`` direto, ``dl @fila``, ``fila baixar``, ``retry``,
  ``adicionar`` e delegado em sessão externa (``udl``/fila única),
  por subprocesso e no mesmo processo (stdout E stderr capturados);
- ``--progress-json``/``--events -``/``-v``/``--log-level DEBUG``
  ligados junto não vazam JSON/log;
- banner do Long Command continua durante a execução (comando
  ``progress``, nunca stdout) e o resumo preserva nome, parcial/falha
  com motivo real e instrução de retry, em texto puro.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import stat
import sys
from pathlib import Path

import pytest
from tidal_dl.utils import get_config_paths

from tidal_dl import cli, events, fila, ui
from tidal_dl.auxiliares import atalho as atalho_mod
from tidal_dl.nucleo.exceptions import AuthenticationError
from tidal_dl.ui import progress_tracker as progress

pytestmark = pytest.mark.unit

T_ALBUM = "https://tidal.com/album/111"
T_FAIXA = "https://tidal.com/track/222"
T_PLAYLIST = "https://tidal.com/playlist/333"
T_VIDEO = "https://tidal.com/video/444"
Q1 = "https://play.qobuz.com/album/abc123"
SEGREDO = "SEGREDO123"
_CAIXA = "╭╮╰╯│├┤┬┴┼─━═║┌┐└┘"
_BARULHO = (
    "Baixando:",
    "banner do dono",
    "resumo do link",
    "log intermediário",
    "progresso-json",
    "MiB",
    "[!]",
    "[+]",
    "[*]",
    "Traceback",
    SEGREDO,
)


def assert_so_resumo(saida: str) -> None:
    """Nada intermediário: sem barra/ANSI/caixa/JSON/log/tag de terminal."""
    assert "\x1b" not in saida, f"ANSI no resultado: {saida!r}"
    assert "%|" not in saida and "% |" not in saida, f"barra no resultado: {saida!r}"
    achada = [c for c in _CAIXA if c in saida]
    assert not achada, f"caixa no resultado: {achada} em {saida!r}"
    for marca in _BARULHO:
        assert marca not in saida, f"{marca!r} vazou p/ o resultado: {saida!r}"
    for linha in saida.splitlines():
        texto = linha.strip()
        if texto.startswith(("{", "[")) and texto.endswith(("}", "]")) and ":" in texto:
            try:
                json.loads(texto)
            except ValueError:
                continue
            raise AssertionError(f"linha JSON crua no resultado: {linha!r}")


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch, tmp_path):
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("ULTRA_DL_FILA_DIR", str(tmp_path / "fila-unica"))
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "0")
    monkeypatch.setenv("NO_COLOR", "1")
    for variavel in (
        "TIDAL_DL_IOS_HOME",
        "TIDAL_DL_PROFILE",
        "TIDAL_DL_ATALHO",
        "ULTRA_DL_FILA_SESSAO",
        "ULTRA_DL_FILA_POSICAO",
        "ULTRA_DL_FILA_MODO",
        "ULTRA_DL_QOBUZ_CMD",
        "ULTRA_DL_TIDAL_CMD",
    ):
        monkeypatch.delenv(variavel, raising=False)
    raiz = logging.getLogger()
    handlers_antes, nivel_antes = list(raiz.handlers), raiz.level
    fila._ultimo_erro.clear()
    yield
    events.reiniciar()
    atalho_mod.limpar_destinos_externos()
    atalho_mod._ATIVO = None
    atalho_mod._COLETA_PROFUNDIDADE = 0
    atalho_mod._PENDENTES.clear()
    atalho_mod._EMITINDO_FINAL = 0
    ui.configure(quiet=False, verbose=False, color=None)
    ui.padrao.espelho = None
    for handler in list(raiz.handlers):
        raiz.removeHandler(handler)
    for handler in handlers_antes:
        raiz.addHandler(handler)
    raiz.setLevel(nivel_antes)
    from tidal_dl.auxiliares.demora import reiniciar_demora_para_testes

    reiniciar_demora_para_testes()


def _config(tmp_path) -> None:
    paths = get_config_paths()
    os.makedirs(paths["config_path"], exist_ok=True)
    Path(paths["config_file"]).write_text(
        f"[tidal]\ndirectory = {tmp_path / 'downloads'}\nvideo_directory = {tmp_path / 'videos'}\n",
        encoding="utf-8",
    )


def _barulho() -> None:
    """Tudo que o terminal mostraria no caminho (e o Atalho não pode ver)."""
    # Mesmo com quiet desligado por outra via, nada atravessa.
    ui.configure(quiet=False, verbose=True)
    ui.header("ÁLBUM", [("Título", "Disco")])
    ui.progress("Baixando: Um")
    ui.step("Preparando")
    ui.info("informação intermediária")
    ui.ok("faixa pronta intermediária")
    ui.detail("detalhe intermediário")
    ui.debug("debug intermediário")
    ui.rule()
    ui.separator()
    ui.skip("Pulando: Um (já existe)")
    ui.warn("Falha de rede. Tentativa 2/5 para Um (timeout)")
    ui.warn("Nenhuma letra encontrada: Um")
    ui.emit_always("  Efetivo: /tmp/downloads")
    ui.emit_json({"progresso-json": True})
    from tidal_dl.downloads.downloader import emitir_progresso

    emitir_progresso("faixa_iniciada", track_id=1, titulo="Um")
    ui.summary_downloads("DO ÁLBUM", "Disco", 1, 1)
    ui.emit_box("CAIXA", ["linha da caixa"])
    logging.getLogger("teste.barulho").warning("log intermediário de aviso")
    logging.getLogger("teste.barulho").error("log intermediário de erro")
    with progress.track_bar(29 * 1024 * 1024, " ⬇️") as bar:
        bar.update(12 * 1024 * 1024)
        bar.set_postfix_str("sem dados há 9s")
        bar.update(17 * 1024 * 1024)
    token = ui.begin_track_view(parallel=True)
    try:
        ui.anotar_ramo("Letras", "nenhuma letra")
        ui.finish_track_view("Um", True)
    finally:
        ui.end_track_view(token)


class _TidalFalso:
    """Emite eventos + barulho; cenário por tipo de link."""

    # url -> (tipo, título, total, falhas)
    cenarios: dict = {}
    deslogado = False
    erro_download = False
    erro_inesperado = False
    paralelo = False
    baixados: list = []
    # url -> destinos efetivos do concluído (``pastas`` do evento)
    pastas_por_url: dict = {}

    def __init__(self, settings, paths=None):
        self.settings = settings
        self.paths = paths
        self.api = None

    async def initialize(self):
        if _TidalFalso.deslogado:
            raise AuthenticationError("Você não está logado. Rode: tidal-dl login")
        self.api = object()
        return self

    async def download_urls(self, urls, include_eps=False):
        if _TidalFalso.erro_inesperado:
            raise RuntimeError("boom inesperado")
        if _TidalFalso.erro_download:
            # Token expira ao buscar o link na API (initialize passou).
            raise AuthenticationError("Sessão expirada ao buscar o link. Rode: tidal-dl login")
        falhas_total = 0
        for url in urls:
            _TidalFalso.baixados.append(url)
            tipo, titulo, total, falhas = _TidalFalso.cenarios.get(url, ("album", "Disco", 1, 0))
            pastas = _TidalFalso.pastas_por_url.get(url) or [f"/m/{url.rsplit('/', 1)[-1]}"]
            pasta = pastas[0]
            _barulho()
            events.lancamento_iniciado(pasta, tipo, titulo, "Art", "1", total)
            if _TidalFalso.paralelo:
                for numero in range(1, total + 1):
                    events.faixa_fase(pasta, numero, f"t{numero}", f"Faixa {numero}", "baixando")
            novas = 0
            for numero in range(1, total + 1):
                if numero > total - falhas:
                    falhas_total += 1
                    ui.error(f"{numero:02d} Faixa {numero}: tempo esgotado")
                    events.faixa(
                        pasta,
                        numero,
                        f"t{numero}",
                        f"Faixa {numero}",
                        "Art",
                        "falha",
                        "tempo esgotado (rede)",
                    )
                else:
                    novas += 1
                    events.faixa(pasta, numero, f"t{numero}", f"Faixa {numero}", "Art", "concluido")
            events.lancamento_concluido(
                pasta,
                falhas == 0,
                pastas=list(pastas),
                tipo=tipo,
                titulo=titulo,
                artista="Art",
                resumo={"total": total, "concluidas": novas, "puladas": 0, "falhas": falhas, "pendentes": 0},
                faixas_novas=novas,
            )
        return {"ok": len(urls), "failed": falhas_total}

    async def aclose(self):
        pass


@pytest.fixture
def tidal_falso(monkeypatch, tmp_path):
    _TidalFalso.cenarios = {}
    _TidalFalso.deslogado = False
    _TidalFalso.erro_download = False
    _TidalFalso.erro_inesperado = False
    _TidalFalso.paralelo = False
    _TidalFalso.baixados = []
    _TidalFalso.pastas_por_url = {}
    monkeypatch.setattr(cli, "TidalDL", _TidalFalso)
    _config(tmp_path)
    return _TidalFalso


def _qobuz_falso(
    tmp_path,
    monkeypatch,
    *,
    parcial=False,
    sem_json=False,
    pastas=None,
    sinal_abrir=False,
    programa="qobuz",
    discografia_falha=False,
) -> None:
    """Delegado que despeja barra/banner/JSON no stdout e no stderr.

    ``pastas``: lista de destinos efetivos do JSON, ou dict
    ``{sufixo_do_link: [pastas]}`` p/ vários itens delegados.
    ``sinal_abrir``: JSON informa ``abrir_pasta`` (config do perfil
    do dono). ``programa='tidal'`` instala o falso como dono Tidal
    (item de outro perfil) via ``ULTRA_DL_TIDAL_CMD``.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    itens = (
        "[{'programa': 'qobuz', 'tipo': 'Faixa', 'nome': 'Artista — Solta', "
        "'novas': 1, 'puladas': 0, 'prontas': 1, 'total': 2, 'falhas': 1, "
        "'parcial': True, 'ok': False, 'motivo': 'tempo esgotado (rede)', "
        "'faltaram': [{'numero': '02', 'titulo': 'Outra', "
        "'motivo': 'tempo esgotado (rede)'}]}]"
        if parcial
        else "[{'programa': 'qobuz', 'tipo': 'Faixa', 'nome': 'Artista — Solta', "
        "'novas': 1, 'puladas': 0, 'prontas': 1, 'total': 1, 'falhas': 0, "
        "'parcial': False, 'ok': True, 'motivo': '', 'faltaram': []}]"
    )
    if discografia_falha:
        # Discografia: 2 álbuns terminaram e 1 falhou antes de emitir
        # evento (item falho no JSON, ok False, código de saída 0 do
        # Atalho -- o resultado real é o JSON, não o código).
        itens = (
            "[{'programa': 'qobuz', 'tipo': 'Álbum', 'nome': 'Art — Um', "
            "'novas': 2, 'puladas': 0, 'prontas': 2, 'total': 2, 'falhas': 0, "
            "'parcial': False, 'ok': True, 'motivo': '', 'faltaram': []}, "
            "{'programa': 'qobuz', 'tipo': 'Álbum', 'nome': 'Art — Dois', "
            "'novas': 2, 'puladas': 0, 'prontas': 2, 'total': 2, 'falhas': 0, "
            "'parcial': False, 'ok': True, 'motivo': '', 'faltaram': []}, "
            "{'programa': 'qobuz', 'tipo': 'Álbum', 'nome': 'Art — Três', "
            "'novas': 0, 'puladas': 0, 'prontas': 0, 'total': 0, 'falhas': 1, "
            "'parcial': False, 'ok': False, "
            "'motivo': 'erro inesperado: indisponível', "
            "'faltaram': [{'numero': '', 'titulo': 'Art — Três', "
            "'motivo': 'erro inesperado: indisponível'}]}]"
        )
    itens = itens.replace("'qobuz'", repr(programa))
    corpo = (
        "import json, sys\n"
        "print('banner do dono')\n"
        "print(' ⬇️:   0%|          | 0.00/29.1MiB [00:00<00:04]')\n"
        "print(' ⬇️: 100%|██████████| 29.1MiB/29.1MiB [00:04<00:00]', file=sys.stderr)\n"
        "print('[!] log intermediário do dono', file=sys.stderr)\n"
        "print('resumo do link (deve ser suprimido no atalho)')\n"
    )
    if sem_json:
        corpo += (
            "print('[!] Você não está logado no Qobuz. Rode: qobuz-dl login', file=sys.stderr)\nsys.exit(1)\n"
        )
    else:
        corpo += (
            f"_pastas = {pastas!r}\n"
            "if isinstance(_pastas, dict):\n"
            "    _pastas = _pastas.get(sys.argv[-1].rsplit('/', 1)[-1], [])\n"
            f"_itens = {itens}\n"
            "for _item in _itens:\n"
            "    _item['pastas'] = list(_pastas or [])\n"
            f"print(json.dumps({{'ok': {not (parcial or discografia_falha)}, "
            f"'programa': {programa!r}, "
            f"'novas': {4 if discografia_falha else 1}, "
            f"'falhas': {1 if (parcial or discografia_falha) else 0}, "
            f"'parcial': {bool(discografia_falha)!r}, "
            f"'motivo': {'erro inesperado: indisponível' if discografia_falha else ''!r}, "
            f"'itens': _itens, "
            f"'pastas': list(_pastas or []), 'abrir_pasta': {bool(sinal_abrir)!r}}}))\n"
            f"sys.exit({1 if parcial else 0})\n"
        )
    nome_script = "qdl" if programa == "qobuz" else "tdl-falso"
    if sys.platform == "win32":
        (bin_dir / f"{nome_script}.py").write_text(corpo, encoding="utf-8")
        script = bin_dir / f"{nome_script}.bat"
        script.write_text(
            f'@echo off\r\n"{sys.executable}" "%~dp0{nome_script}.py" %*\r\nexit /b %ERRORLEVEL%\r\n',
            encoding="utf-8",
            newline="",
        )
    else:
        script = bin_dir / nome_script
        script.write_text("#!/usr/bin/env python3\n" + corpo, encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
    if programa == "qobuz":
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    else:
        monkeypatch.setenv("ULTRA_DL_TIDAL_CMD", str(script))


# --- unidade: limpeza/recolha de avisos --------------------------------------


def test_limpar_aviso_tira_barra_json_ansi_url_e_transiente():
    assert atalho_mod.limpar_aviso(" ⬇️: 42%|████ | 12.3MiB/29.1MiB [00:03<00:04]") == []
    assert atalho_mod.limpar_aviso('{"evento": "faixa", "ts": 1}') == []
    assert atalho_mod.limpar_aviso("\x1b[33m[!] Falha de rede. Tentativa 2/5\x1b[0m") == []
    assert atalho_mod.limpar_aviso("╭─ [!] Blacklist não encontrada ─╮") == ["Blacklist não encontrada"]
    (linha,) = atalho_mod.limpar_aviso(
        f"URL não reconhecida: https://exemplo.com/x?code={SEGREDO} token={SEGREDO}"
    )
    assert SEGREDO not in linha and "https://" not in linha


def test_fachada_e_barra_calam_no_atalho_e_banner_continua(capsys):
    comandos: list[str] = []
    atalho = atalho_mod.Atalho(executar=lambda c: comandos.append(c) or 0)
    atalho.iniciar()
    try:
        _barulho()
        ui.warn("Destino indisponível; usando fallback")
    finally:
        atalho.finalizar(True)
    saida = capsys.readouterr()
    assert saida.err == ""
    assert_so_resumo(saida.out)
    # Só o resumo (com o aviso relevante dobrado), nada antes dele.
    assert saida.out.startswith("Nenhum álbum foi processado.")
    assert "[ AVISOS ]" in saida.out
    assert "Nenhuma letra encontrada: Um" in saida.out
    assert "Destino indisponível; usando fallback" in saida.out
    # Banner do Long Command andou durante a execução e fechou no fim.
    assert any(c.startswith("progress --title") for c in comandos)
    assert comandos[-1] == "progress --done"


def test_logging_silenciado_no_atalho_mesmo_com_nivel_explicito(capsys):
    ui.install_logging(level=logging.DEBUG, atalho=True)
    logging.getLogger("teste").warning("log intermediário")
    logging.getLogger("teste").error("log intermediário")
    saida = capsys.readouterr()
    assert saida.out == "" and saida.err == ""


# --- dl direto: tipos, sucesso/parcial/falha, flags de vazamento --------------


@pytest.mark.parametrize(
    ("url", "cenario", "rotulo", "primeira"),
    [
        (T_ALBUM, ("album", "Disco", 3, 0), "[ ÁLBUM ]", "Concluído · 3 faixas"),
        (T_FAIXA, ("track", "Solta", 1, 0), "[ FAIXA ]", "Concluído · 1 faixa"),
        (T_PLAYLIST, ("playlist", "Minha lista", 4, 1), "[ PLAYLIST ]", "⚠ Parcial · 3/4 faixas"),
        (T_VIDEO, ("video", "Clipe", 1, 1), "[ VÍDEO ]", "⚠ Falhou · 0/1 vídeos"),
    ],
)
def test_dl_atalho_direto_so_resumo_por_tipo(tidal_falso, capsys, url, cenario, rotulo, primeira):
    _TidalFalso.cenarios = {url: cenario}
    codigo = asyncio.run(
        cli.async_main(
            ["dl", "--atalho", "--progress-json", "--events", "-", "-v", "--log-level", "DEBUG", url]
        )
    )
    assert codigo == 0
    saida = capsys.readouterr()
    assert saida.err == ""
    assert_so_resumo(saida.out)
    assert saida.out.splitlines()[0].startswith(primeira)
    assert rotulo in saida.out
    assert "Art —" in saida.out  # nome, nunca só ID
    if cenario[3]:
        assert "motivo: tempo esgotado (rede)" in saida.out


def test_dl_atalho_paralelo_parcial_so_resumo(tidal_falso, capsys):
    _TidalFalso.paralelo = True
    _TidalFalso.cenarios = {T_ALBUM: ("album", "Disco", 4, 1)}
    assert asyncio.run(cli.async_main(["dl", "--atalho", T_ALBUM])) == 0
    saida = capsys.readouterr()
    assert saida.err == ""
    assert_so_resumo(saida.out)
    assert saida.out.splitlines()[0].startswith("⚠ Parcial · 3/4 faixas")
    assert "falhou: 04 Faixa 4" in saida.out
    assert "motivo: tempo esgotado (rede)" in saida.out


def test_dl_atalho_deslogado_so_resumo_com_motivo(tidal_falso, capsys):
    _TidalFalso.deslogado = True
    assert asyncio.run(cli.async_main(["dl", "--atalho", T_FAIXA])) == 1
    saida = capsys.readouterr()
    assert saida.err == ""
    assert_so_resumo(saida.out)
    assert "Nenhum álbum foi processado." in saida.out
    assert "Você não está logado. Rode: tidal-dl login" in saida.out
    # O erro não sai solto antes do resumo: ele está dentro dele.
    assert saida.out.index("Nenhum álbum") < saida.out.index("Você não está logado")


def test_dl_atalho_fila_ocupada_so_resumo_com_motivo(tidal_falso, capsys):
    f = fila.Fila()
    f.adicionar(T_ALBUM)
    f.marcar_ativo()
    try:
        assert asyncio.run(cli.async_main(["dl", "--atalho", "@fila"])) == 1
    finally:
        f.limpar_ativo()
    saida = capsys.readouterr()
    assert saida.err == ""
    assert_so_resumo(saida.out)
    assert "Nenhum álbum foi processado." in saida.out
    assert "Outro download da fila já está rodando" in saida.out
    assert saida.out.count("Outro download") == 1


def test_erro_argparse_no_atalho_texto_puro_sem_caixa(tidal_falso, capsys):
    with pytest.raises(SystemExit) as erro:
        asyncio.run(cli.async_main(["dl", "--atalho", "--inventada", T_ALBUM]))
    assert erro.value.code == 2
    saida = capsys.readouterr()
    assert saida.out == ""
    assert_so_resumo(saida.err)
    assert "Uso:" in saida.err


# --- fila: nativo + delegado, baixar, retry -----------------------------------


def test_dl_atalho_fila_nativo_e_delegado_parcial_so_resumo_total(tidal_falso, tmp_path, monkeypatch, capsys):
    _qobuz_falso(tmp_path, monkeypatch, parcial=True)
    _TidalFalso.cenarios = {T_ALBUM: ("album", "Disco", 2, 0)}
    f = fila.Fila()
    f.adicionar(Q1)
    f.adicionar(T_ALBUM)
    assert asyncio.run(cli.async_main(["dl", "--atalho", "@fila"])) == 0
    saida = capsys.readouterr()
    assert saida.err == ""
    assert_so_resumo(saida.out)
    assert "Fila: 2 links" in saida.out
    assert "[ QOBUZ · FAIXA ]" in saida.out
    assert "Artista — Solta" in saida.out
    assert "[ TIDAL · ÁLBUM ]" in saida.out
    assert "motivo: tempo esgotado (rede)" in saida.out
    assert "rode `tidal-dl retry`" in saida.out


def test_fila_baixar_atalho_falha_so_resumo_com_retry(tidal_falso, capsys):
    _TidalFalso.cenarios = {T_ALBUM: ("album", "Disco", 2, 2)}
    fila.Fila().adicionar(T_ALBUM)
    assert asyncio.run(cli.async_main(["fila", "baixar", "--atalho"])) == 0
    saida = capsys.readouterr()
    assert saida.err == ""
    assert_so_resumo(saida.out)
    assert "⚠ Falhou · 0/2 faixas" in saida.out
    assert "Art — Disco" in saida.out
    assert "rode `tidal-dl retry` para baixar o que faltou." in saida.out
    # O aviso "N link(s) não baixaram" não duplica fora do resumo.
    assert "não baixaram; veja" not in saida.out


def test_retry_atalho_parcial_so_resumo(tidal_falso, capsys):
    _TidalFalso.cenarios = {T_ALBUM: ("album", "Disco", 3, 1)}
    f = fila.Fila()
    f.adicionar(T_ALBUM)
    item = f.reivindicar()
    assert item is not None
    f.falhar(item, "tempo esgotado (rede)")
    assert asyncio.run(cli.async_main(["retry", "--atalho"])) == 0
    saida = capsys.readouterr()
    assert saida.err == ""
    assert_so_resumo(saida.out)
    assert saida.out.splitlines()[0].startswith("⚠ Retry parcial · 2/3 faixas")
    assert "Art — Disco" in saida.out
    assert "motivo: tempo esgotado (rede)" in saida.out
    assert "rode `tidal-dl retry` de novo" in saida.out


def test_retry_atalho_sem_falha_e_ocupada_texto_unico(tidal_falso, capsys):
    assert asyncio.run(cli.async_main(["retry", "--atalho"])) == 0
    saida = capsys.readouterr()
    assert saida.out == fila.SEM_FALHA + "\n"
    assert saida.err == ""

    f = fila.Fila()
    f.adicionar(T_ALBUM)
    item = f.reivindicar()
    assert item is not None
    f.falhar(item, "rede caiu")
    f.marcar_ativo()
    try:
        assert asyncio.run(cli.async_main(["retry", "--atalho"])) == 1
    finally:
        f.limpar_ativo()
    saida = capsys.readouterr()
    assert saida.err == ""
    assert_so_resumo(saida.out)
    assert saida.out.count("Outro download") == 1
    assert "Nenhum álbum" not in saida.out


# --- adicionar -----------------------------------------------------------------


def test_adicionar_atalho_so_confirmacao_sem_log(tidal_falso, monkeypatch, capsys):
    original = fila.Fila.nomes_dos_links

    def nomes_com_log(self, links, **kwargs):
        logging.getLogger("teste.nome").warning("log intermediário do nome")
        return original(self, links, **kwargs)

    monkeypatch.setattr(fila.Fila, "nomes_dos_links", nomes_com_log)
    codigo = asyncio.run(cli.async_main(["adicionar", "--atalho", "--log-level", "DEBUG", T_ALBUM]))
    assert codigo == 0
    saida = capsys.readouterr()
    assert saida.err == ""
    assert_so_resumo(saida.out)
    assert "Na fila: posição 1" in saida.out
    assert "[ TIDAL · ÁLBUM ] 111" in saida.out


# --- delegado: sessão externa, subprocesso e no processo -----------------------


def test_sessao_externa_so_json_sem_barulho(tidal_falso, capsys):
    _TidalFalso.cenarios = {T_FAIXA: ("track", "Solta", 1, 0)}
    codigo = asyncio.run(cli.async_main(["dl", "--atalho", "--atalho-json", T_FAIXA]))
    assert codigo == 0
    saida = capsys.readouterr()
    assert saida.err == ""
    linhas = [linha for linha in saida.out.splitlines() if linha.strip()]
    # Direto com --atalho-json (contrato do pai): resumo + 1 linha JSON.
    dados = json.loads(linhas[-1])
    assert dados["ok"] is True and dados["itens"][0]["nome"] == "Art — Solta"
    assert_so_resumo("\n".join(linhas[:-1]))


def test_sessao_externa_deslogado_json_com_motivo_real(tidal_falso, monkeypatch, capsys):
    _TidalFalso.deslogado = True
    monkeypatch.setenv("ULTRA_DL_FILA_SESSAO", "1")
    monkeypatch.setenv("ULTRA_DL_FILA_POSICAO", "1/1")
    codigo = asyncio.run(cli.async_main(["dl", "--atalho", "--atalho-json", T_FAIXA]))
    # Delegado sai 0 e o pai lê o JSON (ok=false + motivo real).
    assert codigo == 0
    saida = capsys.readouterr()
    assert saida.err == ""
    linhas = [linha for linha in saida.out.splitlines() if linha.strip()]
    assert len(linhas) == 1  # delegado: só o JSON interno, sem resumo/barra
    dados = json.loads(linhas[0])
    assert dados["ok"] is False
    assert "não está logado" in dados["motivo"]


def test_delegar_subprocesso_captura_barra_stdout_e_stderr(tmp_path, monkeypatch, capsys):
    _qobuz_falso(tmp_path, monkeypatch)
    resultado = fila.delegar(Q1, "qobuz", posicao="1/2", atalho=True)
    saida = capsys.readouterr()
    assert saida.out == "" and saida.err == ""
    assert resultado["ok"] is True
    assert resultado["dados"]["itens"][0]["nome"] == "Artista — Solta"


def test_delegar_subprocesso_sem_json_preserva_motivo(tmp_path, monkeypatch, capsys):
    _qobuz_falso(tmp_path, monkeypatch, sem_json=True)
    resultado = fila.delegar(Q1, "qobuz", posicao="1/1", atalho=True)
    saida = capsys.readouterr()
    assert saida.out == "" and saida.err == ""
    assert resultado["ok"] is False
    assert "não está logado no Qobuz" in resultado["motivo"]


def test_delegar_no_processo_captura_barra_e_restaura_saida(monkeypatch, capsys):
    import types

    modulo = types.ModuleType("qobuz_dl")
    cli_modulo = types.ModuleType("qobuz_dl.cli")

    async def async_main(argv):
        print("banner do dono")
        print(" ⬇️: 100%|██████████| 29.1MiB/29.1MiB [00:04<00:00]")
        print("[!] log intermediário do dono", file=sys.stderr)
        ui.configure(quiet=False, verbose=True)
        ui.install_logging(level=logging.DEBUG)  # filho mexe no logging global
        logging.getLogger("dono").warning("log intermediário do dono")
        print(json.dumps({"ok": True, "programa": "qobuz", "novas": 1, "falhas": 0, "itens": []}))
        return 0

    cli_modulo.async_main = async_main
    modulo.cli = cli_modulo
    monkeypatch.setitem(sys.modules, "qobuz_dl", modulo)
    monkeypatch.setitem(sys.modules, "qobuz_dl.cli", cli_modulo)
    monkeypatch.setattr(fila.importlib.util, "find_spec", lambda nome: object())

    # Consumidor em modo Atalho: quiet + logging silenciado.
    ui.configure(quiet=True, verbose=False, color=False)
    ui.install_logging(atalho=True)
    resultado = asyncio.run(fila.delegar_no_processo(Q1, "qobuz", posicao="1/2", atalho=True))
    saida = capsys.readouterr()
    assert saida.out == "" and saida.err == ""
    assert resultado["ok"] is True
    # Saída do consumidor restaurada: quiet e logging silenciado voltam.
    assert ui.is_quiet() is True
    assert isinstance(logging.getLogger().handlers[0], logging.NullHandler)
    logging.getLogger("consumidor").warning("log intermediário")
    assert capsys.readouterr().err == ""


def test_coleta_sem_resumo_emite_so_o_pendente(capsys):
    atalho_mod.iniciar_coleta()
    try:
        atalho_mod.registrar_pendente("[!] Configuração inválida: qualidade")
        atalho_mod.registrar_pendente(" ⬇️: 100%|████| 29.1MiB/29.1MiB")
    finally:
        atalho_mod.encerrar_coleta()
    saida = capsys.readouterr()
    assert saida.out == "Configuração inválida: qualidade\n"
    assert saida.err == ""


def test_accent_invalido_no_atalho_vira_aviso_do_resumo(monkeypatch, capsys):
    from tidal_dl.configuracao import accent

    monkeypatch.setattr(sys, "argv", ["tidal-dl", "dl", "--atalho", T_ALBUM])
    atalho_mod.iniciar_coleta()
    try:
        accent.resolver_accent("cor-inventada")
    finally:
        atalho_mod.encerrar_coleta()
    saida = capsys.readouterr()
    assert saida.err == ""
    assert "accent_color" in saida.out
    assert_so_resumo(saida.out)


def test_motivo_da_saida_ignora_barra_json_e_traceback():
    motivo = fila._motivo_da_saida(
        " ⬇️: 100%|████| 29.1MiB/29.1MiB [00:04<00:00]\n"
        '{"ok": false}\n'
        "Traceback (most recent call last):\n"
        '  File "x.py", line 1\n'
        f"[!] Erro de rede em https://exemplo.com/a?code={SEGREDO}\n"
    )
    assert motivo.startswith("Erro de rede")
    assert SEGREDO not in motivo and "MiB" not in motivo


# --- devin-ai #158: erro fatal no download_urls e --abrir-pasta ------------


def test_dl_atalho_auth_no_download_urls_resumo_com_motivo(tidal_falso, capsys):
    _TidalFalso.erro_download = True
    assert asyncio.run(cli.async_main(["dl", "--atalho", T_FAIXA])) == 1
    saida = capsys.readouterr()
    assert saida.err == ""
    assert_so_resumo(saida.out)
    assert "Nenhum álbum foi processado." in saida.out
    assert saida.out.count("Sessão expirada ao buscar o link") == 1
    assert saida.out.index("Nenhum álbum") < saida.out.index("Sessão expirada")


def test_sessao_externa_auth_no_download_urls_json_com_motivo(tidal_falso, monkeypatch, capsys):
    _TidalFalso.erro_download = True
    monkeypatch.setenv("ULTRA_DL_FILA_SESSAO", "1")
    monkeypatch.setenv("ULTRA_DL_FILA_POSICAO", "1/1")
    codigo = asyncio.run(cli.async_main(["dl", "--atalho", "--atalho-json", T_FAIXA]))
    assert codigo == 0  # delegado: o pai lê o JSON (ok=false + motivo)
    saida = capsys.readouterr()
    assert saida.err == ""
    linhas = [linha for linha in saida.out.splitlines() if linha.strip()]
    assert len(linhas) == 1
    dados = json.loads(linhas[0])
    assert dados["ok"] is False
    assert "Sessão expirada ao buscar o link" in dados["motivo"]


def _preparar_abrir(monkeypatch, abriu=True):
    from tidal_dl.compatibilidade import plataforma

    destinos = []
    monkeypatch.setattr(plataforma, "abrir_pasta", lambda destino: destinos.append(destino) or abriu)
    return destinos


@pytest.mark.parametrize("abriu", [True, False])
def test_dl_atalho_abrir_pasta_preserva_e_dobra_aviso(tidal_falso, tmp_path, monkeypatch, capsys, abriu):
    # Pastas distintas (downloads x videos): faixa abre a pasta efetiva
    # do álbum dela, não a raiz configurada.
    destino = tmp_path / "downloads" / "Art - Solta"
    destino.mkdir(parents=True)
    _TidalFalso.cenarios = {T_FAIXA: ("track", "Solta", 1, 0)}
    _TidalFalso.pastas_por_url = {T_FAIXA: [str(destino)]}
    destinos = _preparar_abrir(monkeypatch, abriu)
    codigo = asyncio.run(cli.async_main(["dl", "--atalho", "--abrir-pasta", T_FAIXA]))
    assert codigo == 0
    assert destinos == [str(destino)]
    saida = capsys.readouterr()
    assert saida.err == ""
    assert_so_resumo(saida.out)
    if abriu:
        assert "Não consegui abrir a pasta" not in saida.out
    else:
        # Aviso dobrado no resumo, uma vez, sem saída depois dele.
        assert saida.out.count("Não consegui abrir a pasta") == 1
        assert "Não consegui abrir a pasta" in saida.out.splitlines()[-1]


@pytest.mark.parametrize(
    ("url", "cenario", "flags", "relativos"),
    [
        # Álbum/faixa/playlist: pasta efetiva sob a raiz de músicas.
        (T_ALBUM, ("album", "Disco", 2, 0), [], ["downloads/Art - Disco"]),
        (T_PLAYLIST, ("playlist", "Lista", 2, 0), [], ["downloads/Lista"]),
        # Vídeo direto SEM --so-videos: mora na raiz de vídeos (o bug).
        (T_VIDEO, ("video", "Clipe", 1, 0), [], ["videos"]),
        # --so-videos álbum/playlist: pasta de vídeos do lançamento.
        (
            T_ALBUM,
            ("album", "Disco", 1, 0),
            ["--so-videos"],
            ["videos/Albums/Art - Disco"],
        ),
        (
            T_PLAYLIST,
            ("playlist", "Lista", 1, 0),
            ["--so-videos"],
            ["videos/Playlists/Lista"],
        ),
        # Álbum misto: músicas e vídeos em pastas distintas, abre as duas.
        (
            T_ALBUM,
            ("album", "Disco", 3, 0),
            [],
            ["downloads/Art - Disco", "videos/Albums/Art - Disco"],
        ),
    ],
)
def test_dl_atalho_abrir_pasta_destino_efetivo_matriz(
    tidal_falso, tmp_path, monkeypatch, capsys, url, cenario, flags, relativos
):
    esperados = []
    for relativo in relativos:
        pasta = tmp_path / relativo
        pasta.mkdir(parents=True)
        esperados.append(str(pasta))
    _TidalFalso.cenarios = {url: cenario}
    _TidalFalso.pastas_por_url = {url: esperados}
    destinos = _preparar_abrir(monkeypatch, abriu=False)
    codigo = asyncio.run(cli.async_main(["dl", "--atalho", "--abrir-pasta", *flags, url]))
    assert codigo == 0
    assert destinos == esperados
    saida = capsys.readouterr()
    assert saida.err == ""
    assert_so_resumo(saida.out)
    # Falha (iOS sem rota) dobra num aviso só, última linha do resumo.
    assert saida.out.count("Não consegui abrir") == 1
    assert "Não consegui abrir" in saida.out.splitlines()[-1]


def test_dl_atalho_abrir_pasta_fila_video_e_retry_video(tidal_falso, tmp_path, monkeypatch, capsys):
    # Fila nativa e retry: item de vídeo abre a raiz de vídeos efetiva,
    # mesmo sem --so-videos na rodada.
    destino = tmp_path / "videos"
    destino.mkdir(parents=True)
    _TidalFalso.cenarios = {T_VIDEO: ("video", "Clipe", 1, 0)}
    _TidalFalso.pastas_por_url = {T_VIDEO: [str(destino)]}
    destinos = _preparar_abrir(monkeypatch)
    fila.Fila().adicionar(T_VIDEO)
    assert asyncio.run(cli.async_main(["dl", "--atalho", "--abrir-pasta", "@fila"])) == 0
    assert destinos == [str(destino)]
    capsys.readouterr()
    destinos.clear()
    f = fila.Fila()
    f.adicionar(T_VIDEO)
    item = f.reivindicar()
    assert item is not None
    f.falhar(item, "tempo esgotado (rede)")
    assert asyncio.run(cli.async_main(["retry", "--atalho", "--abrir-pasta"])) == 0
    assert destinos == [str(destino)]
    saida = capsys.readouterr()
    assert saida.err == ""
    assert_so_resumo(saida.out)


def test_dl_atalho_abrir_pasta_delegado_sem_pastas_nao_inventa_raiz(
    tidal_falso, tmp_path, monkeypatch, capsys
):
    # Dono que ainda não informa ``pastas`` no JSON: não abre a raiz do
    # Tidal como se fosse o destino do item delegado; aviso dobrado.
    _qobuz_falso(tmp_path, monkeypatch)
    destinos = _preparar_abrir(monkeypatch)
    fila.Fila().adicionar(Q1)
    assert asyncio.run(cli.async_main(["dl", "--atalho", "--abrir-pasta", "@fila"])) == 0
    assert destinos == []
    saida = capsys.readouterr()
    assert saida.err == ""
    assert_so_resumo(saida.out)
    assert saida.out.count("Não consegui abrir a pasta do item delegado") == 1
    assert "item delegado" in saida.out.splitlines()[-1]


def test_sessao_externa_nao_abre_e_json_leva_pastas(tidal_falso, tmp_path, monkeypatch, capsys):
    # Delegado não abre (o pai abre no fim); o JSON interno leva os
    # destinos efetivos p/ ele abrir a pasta certa.
    destino = tmp_path / "videos"
    destino.mkdir(parents=True)
    _TidalFalso.cenarios = {T_VIDEO: ("video", "Clipe", 1, 0)}
    _TidalFalso.pastas_por_url = {T_VIDEO: [str(destino)]}
    destinos = _preparar_abrir(monkeypatch)
    monkeypatch.setenv("ULTRA_DL_FILA_SESSAO", "1")
    monkeypatch.setenv("ULTRA_DL_FILA_POSICAO", "1/1")
    codigo = asyncio.run(cli.async_main(["dl", "--atalho", "--atalho-json", "--abrir-pasta", T_VIDEO]))
    assert codigo == 0
    assert destinos == []
    linhas = [linha for linha in capsys.readouterr().out.splitlines() if linha.strip()]
    dados = json.loads(linhas[-1])
    assert dados["itens"][0]["pastas"] == [str(destino)]


def test_dl_atalho_erro_inesperado_resumo_com_motivo(tidal_falso, capsys):
    _TidalFalso.erro_inesperado = True
    with pytest.raises(RuntimeError, match="boom inesperado"):
        asyncio.run(cli.async_main(["dl", "--atalho", T_FAIXA]))
    saida = capsys.readouterr()
    assert_so_resumo(saida.out)
    assert saida.out.count("Erro inesperado: boom inesperado") == 1


# --- devin-ai #158 (2ª rodada): escopo do --abrir-pasta por item ------------

Q2 = "https://play.qobuz.com/album/def456"


def _falhar_na_fila(link, **kwargs):
    f = fila.Fila()
    f.adicionar(link, **kwargs)
    item = f.reivindicar()
    assert item is not None
    f.falhar(item, "tempo esgotado (rede)")


def test_terminal_fila_abrir_pasta_delegado_devolve_pastas_ao_pai(tidal_falso, tmp_path, monkeypatch, capsys):
    # Terminal (sem Atalho): `dl @fila --abrir-pasta` com item do Qobuz
    # captura o JSON interno do delegado e o pai abre o destino
    # efetivo dele uma vez -- antes o delegado não recebia a opção nem
    # devolvia caminhos (JSON só no Atalho) e o pai abria a raiz.
    destino = tmp_path / "qobuz" / "Art - Solta"
    destino.mkdir(parents=True)
    _qobuz_falso(tmp_path, monkeypatch, pastas=[str(destino)])
    destinos = _preparar_abrir(monkeypatch)
    fila.Fila().adicionar(Q1)
    assert asyncio.run(cli.async_main(["dl", "@fila", "--abrir-pasta"])) == 0
    assert destinos == [str(destino)]
    saida = capsys.readouterr()
    # Banner/barra/JSON do dono não vazam p/ o terminal do pai.
    assert "banner do dono" not in saida.out + saida.err
    assert "%|" not in saida.out + saida.err
    assert '"pastas"' not in saida.out
    assert "Artista — Solta" in saida.out  # resumo da fila com nome


def test_terminal_fila_baixar_abrir_pasta_nativo_e_delegado_dedup_subpasta(
    tidal_falso, tmp_path, monkeypatch, capsys
):
    # Rodada pede abrir: nativo + delegado, com dedup e colapso de
    # subpasta (CD dentro do álbum não abre de novo).
    album_q = tmp_path / "qobuz" / "Art - Disco"
    (album_q / "CD 1").mkdir(parents=True)
    videos_q = tmp_path / "videos-q" / "Art - Disco"
    videos_q.mkdir(parents=True)
    album_t = tmp_path / "downloads" / "Art - Disco"
    album_t.mkdir(parents=True)
    _qobuz_falso(
        tmp_path,
        monkeypatch,
        pastas=[str(album_q), str(album_q / "CD 1"), str(videos_q), str(album_q)],
    )
    _TidalFalso.cenarios = {T_ALBUM: ("album", "Disco", 2, 0)}
    _TidalFalso.pastas_por_url = {T_ALBUM: [str(album_t)]}
    destinos = _preparar_abrir(monkeypatch)
    f = fila.Fila()
    f.adicionar(Q1)
    f.adicionar(T_ALBUM)
    assert asyncio.run(cli.async_main(["fila", "baixar", "--abrir-pasta"])) == 0
    assert sorted(destinos) == sorted([str(album_q), str(videos_q), str(album_t)])
    capsys.readouterr()


def test_abrir_pasta_flag_do_item_escopo_so_dele_fila_e_retry(tidal_falso, tmp_path, monkeypatch, capsys):
    # Flag guardada num item delegado abre SÓ as pastas dele: outro
    # delegado sem flag e o nativo da mesma rodada não abrem (antes o
    # indicador único abria as pastas de todos os itens do retry).
    pasta_q1 = tmp_path / "qobuz" / "Um"
    pasta_q2 = tmp_path / "qobuz" / "Dois"
    pasta_t = tmp_path / "downloads" / "Art - Disco"
    for pasta in (pasta_q1, pasta_q2, pasta_t):
        pasta.mkdir(parents=True)
    _qobuz_falso(
        tmp_path,
        monkeypatch,
        pastas={"abc123": [str(pasta_q1)], "def456": [str(pasta_q2)]},
    )
    _TidalFalso.cenarios = {T_ALBUM: ("album", "Disco", 2, 0)}
    _TidalFalso.pastas_por_url = {T_ALBUM: [str(pasta_t)]}
    destinos = _preparar_abrir(monkeypatch)
    f = fila.Fila()
    f.adicionar(Q1, flags=["--abrir-pasta"])
    f.adicionar(Q2)
    f.adicionar(T_ALBUM)
    assert asyncio.run(cli.async_main(["dl", "--atalho", "@fila"])) == 0
    assert destinos == [str(pasta_q1)]
    saida = capsys.readouterr()
    assert_so_resumo(saida.out)
    # Retry: mesma regra entre os falhos.
    destinos.clear()
    _falhar_na_fila(Q1, flags=["--abrir-pasta"])
    _falhar_na_fila(Q2)
    _falhar_na_fila(T_ALBUM)
    assert asyncio.run(cli.async_main(["retry", "--atalho"])) == 0
    assert destinos == [str(pasta_q1)]
    saida = capsys.readouterr()
    assert_so_resumo(saida.out)


def test_abrir_pasta_sinal_do_dono_escopo_so_dele(tidal_falso, tmp_path, monkeypatch, capsys):
    # Config do perfil do dono (`abrir_pasta = true` lá): o JSON do
    # delegado sinaliza o pedido e o pai abre só as pastas dele,
    # mesmo sem flag na rodada nem no item.
    pasta_q = tmp_path / "qobuz" / "Art - Solta"
    pasta_t = tmp_path / "downloads" / "Art - Disco"
    pasta_q.mkdir(parents=True)
    pasta_t.mkdir(parents=True)
    _qobuz_falso(tmp_path, monkeypatch, pastas=[str(pasta_q)], sinal_abrir=True)
    _TidalFalso.cenarios = {T_ALBUM: ("album", "Disco", 2, 0)}
    _TidalFalso.pastas_por_url = {T_ALBUM: [str(pasta_t)]}
    destinos = _preparar_abrir(monkeypatch)
    f = fila.Fila()
    f.adicionar(Q1)
    f.adicionar(T_ALBUM)
    assert asyncio.run(cli.async_main(["dl", "--atalho", "@fila"])) == 0
    assert destinos == [str(pasta_q)]
    assert_so_resumo(capsys.readouterr().out)


def test_terminal_abrir_pasta_outro_perfil_e_no_processo(tidal_falso, tmp_path, monkeypatch, capsys):
    # Outro perfil (subprocesso): destino efetivo do perfil do item.
    pasta_perfil = tmp_path / "casa" / "Art - Disco"
    pasta_perfil.mkdir(parents=True)
    _qobuz_falso(tmp_path, monkeypatch, pastas=[str(pasta_perfil)], programa="tidal")
    destinos = _preparar_abrir(monkeypatch)
    fila.Fila().adicionar(T_ALBUM, perfil="casa")
    assert asyncio.run(cli.async_main(["dl", "@fila", "--abrir-pasta"])) == 0
    assert destinos == [str(pasta_perfil)]
    assert "banner do dono" not in capsys.readouterr().out

    # No mesmo processo (iOS/a-Shell sem subprocesso): idem, sem vazar
    # banner/JSON do delegado p/ o terminal do pai.
    import types

    pasta_processo = tmp_path / "qobuz" / "Art - Solta"
    pasta_processo.mkdir(parents=True)
    modulo = types.ModuleType("qobuz_dl")
    cli_modulo = types.ModuleType("qobuz_dl.cli")

    async def async_main(argv):
        print("banner do dono")
        print(
            json.dumps(
                {
                    "ok": True,
                    "programa": "qobuz",
                    "novas": 1,
                    "falhas": 0,
                    "pastas": [str(pasta_processo)],
                    "itens": [
                        {
                            "programa": "qobuz",
                            "tipo": "Faixa",
                            "nome": "Artista — Solta",
                            "novas": 1,
                            "puladas": 0,
                            "prontas": 1,
                            "total": 1,
                            "falhas": 0,
                            "ok": True,
                            "pastas": [str(pasta_processo)],
                        }
                    ],
                }
            )
        )
        return 0

    cli_modulo.async_main = async_main
    modulo.cli = cli_modulo
    monkeypatch.setitem(sys.modules, "qobuz_dl", modulo)
    monkeypatch.setitem(sys.modules, "qobuz_dl.cli", cli_modulo)
    monkeypatch.setattr(fila.importlib.util, "find_spec", lambda nome: object())
    monkeypatch.setattr(fila, "sem_subprocesso", lambda: True)
    destinos.clear()
    fila.Fila().adicionar(Q1)
    assert asyncio.run(cli.async_main(["dl", "@fila", "--abrir-pasta"])) == 0
    assert destinos == [str(pasta_processo)]
    assert "banner do dono" not in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv",
    [
        ["retry", "--abrir-pasta"],
        ["retry", "--atalho", "--abrir-pasta"],
        ["fila", "retry", "--abrir-pasta"],
        ["fila", "retry", "--atalho", "--abrir-pasta"],
    ],
)
def test_retry_sem_falhos_abrir_pasta_nao_abre_raiz(tidal_falso, tmp_path, monkeypatch, capsys, argv):
    # Sem falho p/ repetir, nada baixou: não abre a raiz configurada.
    (tmp_path / "downloads").mkdir(parents=True, exist_ok=True)
    destinos = _preparar_abrir(monkeypatch)
    assert asyncio.run(cli.async_main(argv)) == 0
    assert destinos == []
    saida = capsys.readouterr()
    # `retry` puro sem falho cai no retry da sentinela (comportamento
    # antigo); as outras portas dizem o texto da fila. Nenhuma abre.
    assert fila.SEM_FALHA in saida.out or "Nenhuma faixa pendente" in saida.out
    assert saida.err == ""


@pytest.mark.parametrize(
    "argv",
    [
        ["dl", "@fila", "--abrir-pasta"],
        ["dl", "--atalho", "@fila", "--abrir-pasta"],
        ["fila", "baixar", "--abrir-pasta"],
        ["fila", "baixar", "--atalho", "--abrir-pasta"],
    ],
)
def test_fila_vazia_abrir_pasta_nao_abre_raiz(tidal_falso, tmp_path, monkeypatch, capsys, argv):
    (tmp_path / "downloads").mkdir(parents=True, exist_ok=True)
    destinos = _preparar_abrir(monkeypatch)
    assert asyncio.run(cli.async_main(argv)) == 0
    assert destinos == []
    capsys.readouterr()


def test_delegado_sem_pastas_avisa_mesmo_abrindo_outros(tidal_falso, tmp_path, monkeypatch, capsys):
    # Rodada pede abrir, nativo abre, delegado (dono antigo, sem
    # ``pastas`` no JSON) não some em silêncio: aviso dobrado no
    # resumo, sem abrir a raiz como se fosse o destino dele.
    pasta_t = tmp_path / "downloads" / "Art - Disco"
    pasta_t.mkdir(parents=True)
    _qobuz_falso(tmp_path, monkeypatch)  # sem pastas no JSON
    _TidalFalso.cenarios = {T_ALBUM: ("album", "Disco", 2, 0)}
    _TidalFalso.pastas_por_url = {T_ALBUM: [str(pasta_t)]}
    destinos = _preparar_abrir(monkeypatch)
    f = fila.Fila()
    f.adicionar(Q1)
    f.adicionar(T_ALBUM)
    assert asyncio.run(cli.async_main(["dl", "--atalho", "@fila", "--abrir-pasta"])) == 0
    assert destinos == [str(pasta_t)]
    saida = capsys.readouterr()
    assert_so_resumo(saida.out)
    assert saida.out.count("Não consegui abrir a pasta do item delegado") == 1
    assert "item delegado" in saida.out.splitlines()[-1]


def test_destinos_abrir_pasta_dedup_subpasta_e_fallback(tmp_path):
    from tidal_dl.configuracao.settings import TidalDLSettings

    album = tmp_path / "downloads" / "Art - Disco"
    (album / "CD 1").mkdir(parents=True)
    arquivo = album / "01.flac"
    arquivo.write_bytes(b"x")
    settings = TidalDLSettings(
        directory=str(tmp_path / "downloads"),
        video_directory=str(tmp_path / "videos"),
    )
    destinos = cli._destinos_abrir_pasta(
        [str(album / "CD 1"), str(arquivo), str(tmp_path / "nao-existe")],
        [str(album)],
        settings,
        sessao_ok=True,
        pedido_rodada=True,
    )
    assert destinos == [str(album)]  # subpasta colapsa no álbum
    # Sem destino conhecido e sem tag-only: não inventa a raiz.
    assert cli._destinos_abrir_pasta([], [], settings, sessao_ok=True, pedido_rodada=True) == []
    # Tag-only (não emite lançamento): raiz da rodada é o destino.
    assert cli._destinos_abrir_pasta(
        [],
        [],
        settings,
        sessao_ok=True,
        pedido_rodada=True,
        permitir_fallback=True,
    ) == [str(tmp_path / "downloads")]


def test_pede_abrir_pasta_flag_guardada_e_detalhe_json(tmp_path):
    assert fila.pede_abrir_pasta(["--abrir-pasta"])
    assert fila.pede_abrir_pasta(["--qualidade=alta", "--abrir-p"])
    assert not fila.pede_abrir_pasta(["--sem-videos", "--ab"])
    assert not fila.pede_abrir_pasta([])
    detalhe = fila.detalhe_do_json(
        {
            "ok": True,
            "abrir_pasta": True,
            "pastas": [str(tmp_path / "a")],
            "itens": [{"nome": "Art — Disco", "pastas": [str(tmp_path / "a")]}],
        }
    )
    assert detalhe["abrir_pasta"] is True
    assert detalhe["pastas"] == [str(tmp_path / "a")]


def test_terminal_abrir_pasta_item_proprio_no_processo_escopo(tidal_falso, tmp_path, monkeypatch, capsys):
    # Item Tidal com flag guardada delega a si mesmo; no processo
    # (a-Shell) o filho em sessão externa não abre nem limpa o
    # registro do pai, que abre só a pasta dele no fim.
    pasta_t = tmp_path / "downloads" / "Art - Disco"
    pasta_outra = tmp_path / "downloads" / "Art - Outro"
    pasta_t.mkdir(parents=True)
    pasta_outra.mkdir(parents=True)
    _TidalFalso.cenarios = {
        T_ALBUM: ("album", "Disco", 2, 0),
        "https://tidal.com/album/999": ("album", "Outro", 1, 0),
    }
    _TidalFalso.pastas_por_url = {
        T_ALBUM: [str(pasta_t)],
        "https://tidal.com/album/999": [str(pasta_outra)],
    }
    monkeypatch.setattr(fila, "sem_subprocesso", lambda: True)
    destinos = _preparar_abrir(monkeypatch)
    f = fila.Fila()
    f.adicionar(T_ALBUM, flags=["--abrir-pasta"])
    f.adicionar("https://tidal.com/album/999")
    assert asyncio.run(cli.async_main(["dl", "@fila"])) == 0
    assert destinos == [str(pasta_t)]
    capsys.readouterr()


def test_json_tag_only_leva_raiz_e_sinal_abrir(tmp_path):
    # Delegado --tag-only não emite lançamento: o JSON interno leva a
    # raiz do perfil do dono + o pedido efetivo, p/ o pai abrir só ela.
    raiz = tmp_path / "downloads"
    raiz.mkdir()
    atalho = atalho_mod.Atalho(com_json=True, sem_download=True)
    atalho.pedido_abrir_pasta = True
    atalho.pastas_sem_lancamento = [str(raiz)]
    _texto, dados = atalho.resumo(ok=True)
    assert dados["pastas"] == [str(raiz)]
    assert dados["abrir_pasta"] is True
    detalhe = fila.detalhe_do_json(dados)
    assert detalhe["pastas"] == [str(raiz)] and detalhe["abrir_pasta"] is True


def test_registro_destinos_externos_escopo_e_sem_pasta(tmp_path):
    atalho_mod.limpar_destinos_externos()
    try:
        atalho_mod.registrar_destinos_externos([str(tmp_path / "a")])
        atalho_mod.registrar_destinos_externos([str(tmp_path / "b")], abrir=True)
        # Falhou sem baixar: sem pasta não vira aviso.
        atalho_mod.registrar_destinos_externos([], abrir=True, esperado=False)
        todos, so_abrir, sem_pasta, sem_pasta_abrir = atalho_mod.destinos_externos()
        assert todos == [str(tmp_path / "a"), str(tmp_path / "b")]
        assert so_abrir == [str(tmp_path / "b")]
        assert sem_pasta is False and sem_pasta_abrir is False
        # Baixou sem informar pasta, pedindo abrir: aviso no escopo dele.
        atalho_mod.registrar_destinos_externos([], abrir=True)
        _t, _a, sem_pasta, sem_pasta_abrir = atalho_mod.destinos_externos()
        assert sem_pasta is True and sem_pasta_abrir is True
    finally:
        atalho_mod.limpar_destinos_externos()


# --- devin-ai #158 (3ª rodada): discografia, playlist-as-albums, tag-only -----


def test_discografia_delegada_abrir_pasta_falha_sem_evento_fica_p_retry(
    tidal_falso, tmp_path, monkeypatch, capsys
):
    # Outro perfil, terminal, --abrir-pasta: a fila julga pelo JSON do
    # delegado. Álbum que falhou antes de emitir evento entra na conta:
    # parcial, item guardado p/ retry (não removido como sucesso) e as
    # pastas dos que terminaram abrem.
    pasta = tmp_path / "casa" / "Art - Um"
    pasta.mkdir(parents=True)
    _qobuz_falso(
        tmp_path,
        monkeypatch,
        pastas=[str(pasta)],
        programa="tidal",
        discografia_falha=True,
    )
    destinos = _preparar_abrir(monkeypatch)
    fila.Fila().adicionar("https://tidal.com/artist/999", perfil="casa")
    assert asyncio.run(cli.async_main(["dl", "@fila", "--abrir-pasta"])) == 1
    assert destinos == [str(pasta)]
    falhos = fila.Fila().falhos()
    assert len(falhos) == 1
    assert "indisponível" in falhos[0].motivo or "parcial" in falhos[0].motivo
    capsys.readouterr()


def test_resumo_falha_sem_evento_e_ok_real_separado_do_codigo():
    # Unidade: 2 álbuns anunciados completos + 1 falho sem evento.
    a = atalho_mod.Atalho(com_json=True)
    events.assinar(a.ao_evento)
    try:
        for nome in ("Um", "Dois"):
            events.lancamento_iniciado(f"/m/{nome}", "album", nome, "Art", nome, 2)
            events.faixa(f"/m/{nome}", 1, "t1", "A", "Art", "concluido")
            events.faixa(f"/m/{nome}", 2, "t2", "B", "Art", "concluido")
            events.lancamento_concluido(
                f"/m/{nome}",
                True,
                pastas=[f"/m/{nome}"],
                tipo="album",
                titulo=nome,
                artista="Art",
                resumo={
                    "total": 2,
                    "concluidas": 2,
                    "puladas": 0,
                    "falhas": 0,
                    "pendentes": 0,
                },
                faixas_novas=2,
            )
        a.registrar_falha_sem_evento("Art — Três", "erro inesperado: indisponível")
        texto, dados = a.resumo(ok=False)
    finally:
        events.desassinar(a.ao_evento)
    assert dados["ok"] is False
    assert dados["falhas"] == 1 and dados["parcial"] is True
    assert dados["prontas"] == 4 and dados["total"] == 4
    assert "Art — Três" in texto and "indisponível" in texto
    # O pai (fila) julga parcial mesmo com código de saída 0 do Atalho.
    resultado = fila._resultado_delegacao("tidal", 0, dados)
    assert resultado["ok"] is False and resultado["parcial"] is True
    assert resultado["detalhe"]["completo"] is False
    # Defesa da mesma classe: ok=False real sem registro nenhum também
    # não vira sucesso só com os anunciados completos.
    b = atalho_mod.Atalho(com_json=True)
    events.assinar(b.ao_evento)
    try:
        events.lancamento_iniciado("/m/Um", "album", "Um", "Art", "1", 1)
        events.faixa("/m/Um", 1, "t1", "A", "Art", "concluido")
        events.lancamento_concluido(
            "/m/Um",
            True,
            pastas=["/m/Um"],
            tipo="album",
            titulo="Um",
            artista="Art",
            resumo={"total": 1, "concluidas": 1, "puladas": 0, "falhas": 0, "pendentes": 0},
            faixas_novas=1,
        )
        _texto, dados_b = b.resumo(ok=False)
    finally:
        events.desassinar(b.ao_evento)
    assert dados_b["ok"] is False
    assert dados_b["falhas"] == 1 and dados_b["parcial"] is True


def test_core_discografia_registra_album_falho_antes_do_evento():
    # _download_artist: metadados de um álbum indisponíveis (exceção
    # antes de qualquer evento) registram nome+motivo no Atalho ativo.
    import types

    from tidal_dl.nucleo.core import TidalDL

    def album(i, titulo):
        return types.SimpleNamespace(
            id=i,
            title=titulo,
            full_title=titulo,
            album_artist="Art",
            release_date="2020-01-01",
            label="",
            version="",
        )

    albuns = [album(1, "Um"), album(2, "Dois"), album(3, "Três")]

    class Api:
        async def get_artist(self, _id):
            return {"name": "Art"}

        async def get_artist_albums(self, _id, eps_and_singles=False):
            return list(albuns)

    class Dl:
        async def download_album(self, album_id, prefetched_items=None):
            if prefetched_items is not None:
                await prefetched_items  # prefetch do próximo: erro dele
            if album_id == 3:
                raise RuntimeError("indisponível")
            pasta = f"/m/{album_id}"
            events.lancamento_iniciado(pasta, "album", str(album_id), "Art", album_id, 1)
            events.faixa(pasta, 1, "t1", "A", "Art", "concluido")
            events.lancamento_concluido(
                pasta,
                True,
                pastas=[pasta],
                tipo="album",
                titulo=str(album_id),
                artista="Art",
                resumo={"total": 1, "concluidas": 1, "puladas": 0, "falhas": 0, "pendentes": 0},
                faixas_novas=1,
            )
            return types.SimpleNamespace(ok=True)

    tidal = object.__new__(TidalDL)
    tidal.settings = types.SimpleNamespace(
        smart_discography=False,
        albums_only=False,
        blacklist="",
        filter_label="",
        since="",
        before="",
    )
    tidal._need = lambda: (Api(), Dl())
    # Prefetch usa api.get_album_with_items: o erro do álbum 3 nasce lá.
    Api.get_album_with_items = lambda self, i: _coro_falho() if i == 3 else _coro_ok()

    async def _coro_falho():
        raise RuntimeError("indisponível")

    async def _coro_ok():
        return None

    a = atalho_mod.Atalho(com_json=True)
    atalho_mod._ATIVO = a
    events.assinar(a.ao_evento)
    try:
        ok = asyncio.run(tidal._download_artist(9, False))
        _texto, dados = a.resumo(ok=ok)
    finally:
        events.desassinar(a.ao_evento)
        atalho_mod._ATIVO = None
    assert ok is False
    assert dados["ok"] is False and dados["falhas"] == 1
    assert dados["parcial"] is True
    assert any(item["nome"] == "Art — Três" and not item["ok"] for item in dados["itens"])


def test_deduplicar_pastas_resolve_uma_vez_por_pasta(tmp_path, monkeypatch):
    # Playlist-as-albums com 500 pastas: cada distinta resolve UMA vez
    # (antes: quadrático, ~9,5 s), ancestral colapsa descendente.
    import time as _time

    from tidal_dl.auxiliares import utils
    from tidal_dl.downloads.downloader import AlbumResult

    pastas = []
    for i in range(500):
        pasta = tmp_path / "albuns" / f"Art - Disco {i:03d}"
        pasta.mkdir(parents=True)
        pastas.append(str(pasta))
    realpath = os.path.realpath
    chamadas = [0]

    def contando(caminho):
        chamadas[0] += 1
        return realpath(caminho)

    monkeypatch.setattr(utils.os.path, "realpath", contando)
    resultado = AlbumResult("pl", "Lista", "Eu", folder=str(tmp_path / "lista"))
    resultado.pastas_extras = pastas
    comeco = _time.monotonic()
    destinos = resultado.pastas_destino
    assert _time.monotonic() - comeco < 2
    assert len(destinos) == 501
    assert chamadas[0] <= 501
    album = tmp_path / "albuns" / "Art - Disco 000"
    assert utils.deduplicar_pastas([str(album / "CD 1"), str(album), str(album)]) == [str(album)]


def test_tag_only_fila_local_e_delegado_abre_as_duas_raizes(tidal_falso, tmp_path, monkeypatch, capsys):
    # --tag-only --abrir-pasta: item local (perfil ativo, sem evento de
    # lançamento) + delegado de outro programa: as DUAS raízes abrem.
    raiz_local = tmp_path / "downloads"
    raiz_local.mkdir(parents=True, exist_ok=True)
    pasta_q = tmp_path / "qobuz" / "Art - Solta"
    pasta_q.mkdir(parents=True)
    _qobuz_falso(tmp_path, monkeypatch, pastas=[str(pasta_q)])
    _TidalFalso.cenarios = {T_ALBUM: ("album", "Disco", 2, 0)}
    destinos = _preparar_abrir(monkeypatch)
    f = fila.Fila()
    f.adicionar(T_ALBUM)
    f.adicionar(Q1)
    assert asyncio.run(cli.async_main(["dl", "@fila", "--tag-only", "--abrir-pasta"])) == 0
    assert sorted(destinos) == sorted([str(raiz_local), str(pasta_q)])
    capsys.readouterr()
    # Só delegado: a raiz local NÃO abre junto.
    destinos.clear()
    fila.Fila().adicionar(Q1)
    assert asyncio.run(cli.async_main(["dl", "@fila", "--tag-only", "--abrir-pasta"])) == 0
    assert destinos == [str(pasta_q)]
    capsys.readouterr()


def test_comando_manual_caminho_windows_intacto(monkeypatch):
    # Simulação Windows (CI #158): shlex POSIX comia as barras do
    # ULTRA_DL_TIDAL_CMD e o delegado de outro perfil não nascia.
    caminho = r"C:\Users\runneradmin\AppData\Local\Temp\bin\tdl-falso.bat"
    assert fila._dividir_comando_manual(caminho, windows=True) == [caminho]
    # Pela porta real (env), em qualquer sistema.
    monkeypatch.setenv("ULTRA_DL_TIDAL_CMD", caminho)
    assert fila.comando_do_programa("tidal") == [caminho]
    com_espaco = r'"C:\Program Files\tdl\tdl.exe" --perfil casa'
    assert fila._dividir_comando_manual(com_espaco, windows=True) == [
        r"C:\Program Files\tdl\tdl.exe",
        "--perfil",
        "casa",
    ]
    assert fila._dividir_comando_manual("/usr/bin/tdl --perfil casa", windows=False) == [
        "/usr/bin/tdl",
        "--perfil",
        "casa",
    ]


def test_tag_only_fila_mista_so_videos_guardado_abre_raiz_audio_e_delegado(
    tidal_falso, tmp_path, monkeypatch, capsys
):
    # devin-ai #158: --tag-only só reaplica tags em áudio já baixado;
    # flag guardada --so-videos no álbum local não troca o destino
    # p/ a raiz de vídeos. Fila mista: raiz de áudio do item local e
    # pasta do delegado abrem, cada uma a sua (raízes separadas).
    raiz_audio = tmp_path / "downloads"
    raiz_video = tmp_path / "videos"
    raiz_audio.mkdir(parents=True, exist_ok=True)
    raiz_video.mkdir(parents=True, exist_ok=True)
    pasta_q = tmp_path / "qobuz" / "Art - Solta"
    pasta_q.mkdir(parents=True)
    _qobuz_falso(tmp_path, monkeypatch, pastas=[str(pasta_q)])
    _TidalFalso.cenarios = {T_ALBUM: ("album", "Disco", 2, 0)}
    destinos = _preparar_abrir(monkeypatch)
    f = fila.Fila()
    f.adicionar(T_ALBUM, flags=["--so-videos"])
    f.adicionar(Q1)
    assert asyncio.run(cli.async_main(["dl", "@fila", "--tag-only", "--abrir-pasta"])) == 0
    assert sorted(destinos) == sorted([str(raiz_audio), str(pasta_q)])
    assert str(raiz_video) not in destinos
    capsys.readouterr()


def test_destinos_abrir_pasta_fallback_tag_only_e_raiz_audio(tmp_path):
    # Mesma classe no fallback direto/delegado: permitir_fallback só
    # existe p/ --tag-only, então a raiz é sempre a de áudio, mesmo
    # com --so-videos na rodada/item.
    import types

    raiz_audio = tmp_path / "downloads"
    raiz_video = tmp_path / "videos"
    raiz_audio.mkdir()
    raiz_video.mkdir()
    settings = types.SimpleNamespace(
        directory=str(raiz_audio),
        video_directory=str(raiz_video),
        so_videos=True,
    )
    assert cli._destinos_abrir_pasta(
        [],
        [],
        settings,
        sessao_ok=True,
        pedido_rodada=True,
        permitir_fallback=True,
    ) == [str(raiz_audio)]


def test_delegado_sem_metadados_total_zero_explicito_nao_infla_resumo():
    # devin-ai #158: álbum delegado que falhou antes dos metadados
    # vem com total=0 explícito e 1 falha (a falha é do álbum, não
    # uma faixa): o resumo não soma a falha como faixa (4/4, nunca
    # 4/5) e continua parcial.
    a = atalho_mod.Atalho(com_json=True)
    a.registrar_delegado(
        "qobuz",
        "https://play.qobuz.com/artist/999",
        {
            "ok": False,
            "itens": [
                {
                    "programa": "qobuz",
                    "tipo": "Álbum",
                    "nome": "Art — Um",
                    "novas": 4,
                    "puladas": 0,
                    "prontas": 4,
                    "total": 4,
                    "falhas": 0,
                    "parcial": False,
                    "ok": True,
                    "motivo": "",
                    "faltaram": [],
                },
                {
                    "programa": "qobuz",
                    "tipo": "Álbum",
                    "nome": "Art — Dois",
                    "novas": 0,
                    "puladas": 0,
                    "prontas": 0,
                    "total": 0,
                    "falhas": 1,
                    "parcial": False,
                    "ok": False,
                    "motivo": "erro inesperado: indisponível",
                    "faltaram": [
                        {
                            "numero": "",
                            "titulo": "Art — Dois",
                            "motivo": "erro inesperado: indisponível",
                        }
                    ],
                },
            ],
        },
        False,
    )
    texto, dados = a.resumo(ok=False)
    assert dados["prontas"] == 4 and dados["total"] == 4
    assert dados["falhas"] == 1 and dados["parcial"] is True
    assert texto.splitlines()[0].startswith("⚠ Parcial · 4/4 faixas")
    assert "4/5" not in texto
    assert [item["total"] for item in dados["itens"]] == [4, 0]


def test_delegado_total_omitido_infere_e_zero_explicito_preserva():
    # Inferência só p/ campo omitido (JSON antigo/sem o campo), nas
    # duas formas do delegado (com itens e só o agregado) e no
    # detalhe da fila; zero explícito nunca vira prontas+falhas.
    a = atalho_mod.Atalho(com_json=True)
    a.registrar_delegado(
        "qobuz",
        Q1,
        {
            "itens": [
                {
                    "programa": "qobuz",
                    "tipo": "Álbum",
                    "nome": "Art — Um",
                    "novas": 2,
                    "puladas": 1,
                    "prontas": 3,
                    "falhas": 1,
                    "ok": False,
                    "faltaram": [],
                }
            ]
        },
        False,
    )
    a.registrar_delegado(
        "qobuz",
        "https://play.qobuz.com/album/def456",
        {"novas": 1, "puladas": 0, "prontas": 1, "falhas": 1, "ok": False},
        False,
    )
    _texto, dados = a.resumo(ok=False)
    assert [item["total"] for item in dados["itens"]] == [4, 2]

    sem_metadados = {
        "ok": False,
        "itens": [
            {
                "nome": "Art — Dois",
                "novas": 2,
                "puladas": 0,
                "prontas": 2,
                "total": 0,
                "falhas": 1,
                "ok": False,
                "faltaram": [{"numero": "", "titulo": "Art — Dois", "motivo": "indisponível"}],
            }
        ],
    }
    assert fila.detalhe_do_json(sem_metadados)["total"] == 0
    omitido = {
        "ok": False,
        "itens": [
            {
                "nome": "Art — Dois",
                "novas": 2,
                "puladas": 0,
                "prontas": 2,
                "falhas": 1,
                "ok": False,
                "faltaram": [{"numero": "03", "titulo": "Três", "motivo": "tempo esgotado"}],
            }
        ],
    }
    assert fila.detalhe_do_json(omitido)["total"] == 3
