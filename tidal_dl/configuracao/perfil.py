# ==============================================================================
# MÓDULO: perfil.py (TIDAL-DL-ULTRA)
# DESCRIÇÃO: Perfis de conta. `--perfil NOME` (ou TIDAL_DL_PROFILE=NOME) faz o
#   programa usar OUTRA pasta de configuração, com config.ini, credenciais
#   (`credentials.json`), bancos (`tidal_dl.db`, `library.db`) e token no
#   keyring próprios. A fila do Atalho é única e compartilhada (udl, Qobuz
#   e Tidal): o perfil vai gravado no item, não cria fila separada. Sem
#   perfil, tudo fica onde sempre ficou.
#
#     <config_dir>/tidal-dl/                 <- perfil padrão (como antes)
#     <config_dir>/tidal-dl/perfis/<nome>/   <- perfil "nome"
#
# DECISÕES:
#   - Só biblioteca padrão e SEM importar o resto do pacote: é lido na
#     importação (`tidal_dl/__init__.py`), antes de `color` e `cli`
#     calcularem os caminhos.
#   - O nome vira nome de pasta: só letras, números, `.`, `_` e `-` (1 a 32),
#     começando por letra ou número. Evita `..`, barras e nomes de sistema.
#     `padrao`/`default` significam "sem perfil".
#   - Um valor inválido em TIDAL_DL_PROFILE ou em --perfil encerra com mensagem
#     (não cai em silêncio no perfil padrão: baixar com a conta errada seria pior).
#   - A biblioteca de músicas (`directory`) é escolhida no config.ini de cada
#     perfil; perfis podem apontar para a mesma pasta ou para pastas diferentes.
#
# ONDE PROCURAR quando precisar mexer em algo:
#   - Onde o caminho muda          -> `subpasta` (usada por `utils.get_config_paths`
#                                     e `color._find_config_file`)
#   - Token do keyring por perfil  -> `servico_keyring` (usada por `auth.CredentialStore`)
#   - Leitura do --perfil          -> `preparar` (chamada em `__init__.py`)
#   - Listar perfis                -> `listar_de` (`config perfis`)
# ==============================================================================
from __future__ import annotations

import os
import re
from typing import Optional

ENV = "TIDAL_DL_PROFILE"
PASTA = "perfis"
NOMES_DO_PADRAO = ("", "padrao", "padrão", "default")
_VALIDO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
_RESERVADOS = {"con", "prn", "aux", "nul"}  # nomes proibidos no Windows
_FLAGS = ("--perfil", "--profile")


class PerfilErro(ValueError):
    """Nome de perfil inválido (a mensagem já é para a pessoa)."""


def validar(nome: object) -> Optional[str]:
    """Nome limpo do perfil, ou None para o padrão. ``PerfilErro`` se inválido."""
    texto = str(nome).strip() if nome is not None else ""
    if texto.lower() in NOMES_DO_PADRAO:
        return None
    if not _VALIDO.match(texto) or texto.endswith(".") or texto.split(".")[0].lower() in _RESERVADOS:
        raise PerfilErro(
            f"nome de perfil inválido: {texto!r}. Use de 1 a 32 letras, números, "
            "'.', '_' ou '-', começando por letra ou número (ex.: casa, trabalho-2)."
        )
    return texto


def nome_ativo() -> Optional[str]:
    """O perfil em vigor (da variável de ambiente), ou None para o padrão.

    Nunca levanta: um valor inválido só chega aqui se alguém ignorou
    :func:`preparar`, e nesse caso vale o perfil padrão.
    """
    try:
        return validar(os.environ.get(ENV))
    except PerfilErro:
        return None


def subpasta_de(config_path: str, nome: Optional[str]) -> str:
    """``config_path`` do perfil ``nome`` (``None``/``""`` = padrão).

    Explícito, sem ler nem trocar o ambiente: consultar o nome de um
    item gravado com outro perfil não pode mudar o perfil do processo
    (o trabalhador da consulta pode seguir após o prazo).
    """
    limpo = validar(nome)
    return os.path.join(config_path, PASTA, limpo) if limpo else config_path


def subpasta(config_path: str) -> str:
    """``config_path`` do perfil ativo (o próprio ``config_path`` no padrão)."""
    return subpasta_de(config_path, nome_ativo())


def servico_keyring_de(nome: Optional[str], base: str = "tidal-dl-ultra") -> str:
    """Serviço do keyring do perfil ``nome``: ``base`` ou ``base:nome``."""
    limpo = validar(nome)
    return f"{base}:{limpo}" if limpo else base


def servico_keyring(base: str = "tidal-dl-ultra") -> str:
    """Nome do serviço no keyring: o mesmo de sempre no padrão, ``base:nome`` nos perfis."""
    return servico_keyring_de(nome_ativo(), base)


def _valor_da_linha(argv: list[str]) -> Optional[str]:
    """Valor de ``--perfil X`` / ``--perfil=X`` (o último vence); None se não há."""
    achado: Optional[str] = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        for flag in _FLAGS:
            if arg == flag:
                if i + 1 >= len(argv):
                    raise PerfilErro(f"{flag} precisa de um nome (ex.: {flag} casa).")
                achado = argv[i + 1]
                i += 1
                break
            if arg.startswith(flag + "="):
                achado = arg.split("=", 1)[1]
                break
        i += 1
    return achado


def preparar(argv: list[str]) -> Optional[str]:
    """Lê ``--perfil`` (ou a variável) e deixa o perfil em ``TIDAL_DL_PROFILE``.

    A flag vence a variável. Devolve o nome ativo (None = padrão). Levanta
    ``PerfilErro`` se o nome for inválido.
    """
    da_linha = _valor_da_linha(argv)
    bruto = da_linha if da_linha is not None else os.environ.get(ENV)
    nome = validar(bruto)
    if nome:
        os.environ[ENV] = nome
    else:
        os.environ.pop(ENV, None)
    return nome


def preparar_ou_sair(argv: list[str]) -> Optional[str]:
    """Como :func:`preparar`, mas encerra com a mensagem em vez de levantar."""
    try:
        return preparar(argv)
    except PerfilErro as erro:
        raise SystemExit(f"Erro: {erro}") from None


def raiz_do_programa(config_file: str) -> str:
    """Pasta ``.../tidal-dl`` (a do perfil padrão) a partir do config.ini em uso."""
    pasta = os.path.dirname(os.path.abspath(config_file))
    if os.path.basename(os.path.dirname(pasta)) == PASTA:
        return os.path.dirname(os.path.dirname(pasta))
    return pasta


def listar_de(config_file: str) -> list[str]:
    """Nomes dos perfis que já têm pasta (ordenados), sem o padrão."""
    base = os.path.join(raiz_do_programa(config_file), PASTA)
    try:
        return sorted(n for n in os.listdir(base) if os.path.isdir(os.path.join(base, n)))
    except OSError:
        return []
