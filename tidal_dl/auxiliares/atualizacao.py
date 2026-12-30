"""``tidal-dl update``: confere o PyPI e atualiza o programa.

Mesmo desenho do ``update`` do qobuz-dl-ultra (padrão único do lote 2):

    update            confere e, havendo versão nova, pergunta antes de rodar
    update --check    só confere (código de saída 10 = há versão nova)
    update -y         roda sem perguntar
    update --json     resultado em JSON (nunca roda o pip)

O comando depende de COMO foi instalado (``como_instalado``): pip comum
roda ``python -m pip install -U``; pipx roda ``pipx upgrade``; código-fonte
(editável) e Docker só ORIENTAM (git pull / puxar a imagem); no iOS/a-Shell
não se abre processo (pode encerrar o app), então só mostra o comando.
Nunca atualiza sem perguntar, a não ser com ``-y``. Tudo que toca o mundo
(rede, pip, pergunta) entra por parâmetro para os testes.

A checagem da home (aviso de versão nova) usa ``nova_versao_disponivel``
e pode ser desligada com ``TIDAL_DL_NO_UPDATE_CHECK=1``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from importlib import metadata
from typing import Any, Optional

from tidal_dl import __version__, ui

PACOTE = "tidal-dl-ultra"
URL_PYPI = f"https://pypi.org/pypi/{PACOTE}/json"
COMANDO_ATUALIZAR = f"pip install -U {PACOTE}"
ENV_DESLIGAR = "TIDAL_DL_NO_UPDATE_CHECK"


def desativada() -> bool:
    """True se a pessoa desligou a checagem (TIDAL_DL_NO_UPDATE_CHECK)."""
    return os.environ.get(ENV_DESLIGAR, "").strip().lower() not in ("", "0", "false")


def ultima_versao_pypi(timeout: float = 2.0) -> str:
    """Última versão publicada no PyPI, consultada ao vivo (sem cache)."""
    url = f"{URL_PYPI}?t={int(time.time() // 60)}"
    pedido = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"tidal-dl-ultra/{__version__}",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        },
    )
    from tidal_dl.auxiliares.demora import vigiar

    with vigiar("verificando atualização", servico="PyPI", motivo="atualizacao"):
        with urllib.request.urlopen(pedido, timeout=timeout) as resposta:
            dados = json.loads(resposta.read().decode("utf-8"))
    return str(dados["info"]["version"]).lstrip("vV")


def _tupla_versao(versao: str) -> tuple[int, ...]:
    partes = []
    for trecho in str(versao).replace("-", ".").split("."):
        digitos = "".join(c for c in trecho if c.isdigit())
        partes.append(int(digitos) if digitos else 0)
    return tuple(partes)


def _mais_nova(remota: str, instalada: str) -> bool:
    try:
        from packaging.version import Version

        return Version(remota) > Version(instalada)
    except Exception:
        return _tupla_versao(remota) > _tupla_versao(instalada)


def nova_versao_disponivel(atual: Optional[str] = None, timeout: float = 2.0) -> Optional[str]:
    """A versão do PyPI (texto) se for MAIS NOVA que a instalada; senão None."""
    instalada = __version__ if atual is None else atual
    remota = ultima_versao_pypi(timeout=timeout)
    return remota if _mais_nova(remota, instalada) else None


CODIGO_HA_VERSAO_NOVA = 10  # só com --check


def _eh_ios() -> bool:
    """iOS / a-Shell: não se abre processo (pode encerrar o app inteiro)."""
    return (
        sys.platform in {"ios", "emscripten", "wasi"}
        or "Containers/Data/Application" in os.environ.get("HOME", "").replace("\\", "/")
        or bool(os.environ.get("TIDAL_DL_IOS_HOME"))
    )


def como_instalado(
    *,
    prefixo: Optional[str] = None,
    dockerenv: Optional[bool] = None,
    ios: Optional[bool] = None,
    direct_url: Optional[str] = "__ler__",
) -> str:
    """``"ios"``, ``"docker"``, ``"editavel"``, ``"pipx"`` ou ``"pip"``.

    Os parâmetros existem só para os testes; em uso normal tudo é detectado.
    """
    if ios if ios is not None else _eh_ios():
        return "ios"
    if dockerenv if dockerenv is not None else os.path.exists("/.dockerenv"):
        return "docker"
    if direct_url == "__ler__":
        try:
            direct_url = metadata.distribution(PACOTE).read_text("direct_url.json")
        except (metadata.PackageNotFoundError, OSError):
            direct_url = None
    if direct_url:
        try:
            info = json.loads(direct_url).get("dir_info", {})
        except (ValueError, AttributeError):
            info = {}
        if info.get("editable"):
            return "editavel"
    caminho = (prefixo if prefixo is not None else sys.prefix).replace("\\", "/")
    if "/pipx/venvs/" in caminho.lower():
        return "pipx"
    return "pip"


def comando_para(modo: str) -> Optional[list[str]]:
    """O comando que atualiza no ``modo`` dado; None se o jeito é só orientar."""
    if modo == "pipx":
        return ["pipx", "upgrade", PACOTE]
    if modo == "pip":
        return [sys.executable, "-m", "pip", "install", "-U", PACOTE]
    return None


def _orientacao(modo: str) -> str:
    if modo == "ios":
        return (
            f"No a-Shell, rode: {COMANDO_ATUALIZAR} "
            "(o iOS não deixa o programa abrir o pip por conta própria)."
        )
    if modo == "docker":
        return "Em Docker, baixe a imagem nova: docker compose pull && docker compose up -d"
    if modo == "editavel":
        return "Instalado a partir do código-fonte: atualize com git pull e reinstale (pip install -e .)."
    return f"Rode: {COMANDO_ATUALIZAR}"


def _perguntar(texto: str) -> bool:
    ui.emit_always(f"{texto} [s/N] ", end="")
    try:
        resposta = input().strip().lower()
    except (EOFError, OSError):
        return False
    return resposta in ("s", "sim", "y", "yes")


def _rodar(comando: list[str]) -> int:
    try:
        ambiente = dict(os.environ, PYTHONIOENCODING="utf-8")
        return subprocess.run(  # noqa: S603
            comando, check=False, env=ambiente
        ).returncode
    except OSError as erro:
        ui.error(f"Não consegui rodar {comando[0]}: {erro}")
        return 1


def cmd_update(
    args: Any = None,
    *,
    buscar: Callable[..., str] | None = None,
    instalada: Optional[str] = None,
    modo: Optional[str] = None,
    rodar: Callable[[list[str]], int] = _rodar,
    perguntar: Callable[[str], bool] = _perguntar,
) -> int:
    """Executa ``update``; devolve o código de saída.

    ``buscar`` é a consulta ao PyPI injetável dos testes (com ou sem
    ``timeout=``); ``args`` traz ``--check``/``-y``/``--json``.
    """
    if instalada is None:
        instalada = __version__
    como_json = bool(getattr(args, "json", False))
    so_conferir = bool(getattr(args, "check", False))
    sim = bool(getattr(args, "yes", False))
    forcar = bool(getattr(args, "force", False))
    modo = modo or como_instalado()

    try:
        if buscar is None:
            remota = ultima_versao_pypi(timeout=10.0)
        else:
            try:
                remota = buscar(timeout=10.0)
            except TypeError:
                remota = buscar()
        if not remota:
            raise ValueError("PyPI não devolveu versão")
    except Exception as erro:  # rede, PyPI fora do ar, JSON estranho
        if como_json:
            # Só o JSON no stdout: quem lê a saída não pode receber texto junto.
            ui.emit_json({"instalada": instalada, "erro": type(erro).__name__})
        else:
            ui.error(
                f"Não consegui consultar o PyPI ({type(erro).__name__}). Confira a internet ou use --proxy."
            )
        return 1

    nova = _mais_nova(remota, instalada)
    comando = comando_para(modo)
    if como_json:
        ui.emit_json(
            {
                "instalada": instalada,
                "mais_nova": remota,
                "atualizar": nova,
                "instalacao": modo,
                "comando": " ".join(comando) if comando else None,
            }
        )
        return CODIGO_HA_VERSAO_NOVA if (nova and so_conferir) else 0

    painel = ui.painel("ATUALIZAÇÃO")
    painel.kv("Instalada", instalada)
    painel.kv("Mais nova no PyPI", remota)
    painel.kv("Instalação", modo)
    painel.rule()
    if nova:
        painel.warn(f"Há uma versão mais nova: {remota}")
    else:
        painel.ok("Você já está na versão mais nova.")
    painel.emit()
    if not nova and not forcar:
        return 0
    if so_conferir and not forcar:
        ui.info(_orientacao(modo))
        return CODIGO_HA_VERSAO_NOVA
    if comando is None:
        ui.info(_orientacao(modo))
        return 0

    texto = " ".join(comando)
    if not sim and not perguntar(f"Rodar agora: {texto}?"):
        ui.info(f"Nada foi alterado. Para atualizar depois: {texto}")
        return 0
    codigo = rodar(comando)
    if codigo != 0:
        ui.error(f"A atualização falhou (código {codigo}). Comando: {texto}")
        return 1
    ui.ok("Atualizado. Abra o programa de novo para usar a versão nova.")
    return 0
