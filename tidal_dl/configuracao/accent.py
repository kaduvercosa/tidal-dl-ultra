"""Resolução do ``accent_color``: nome de cor, ``R;G;B`` ou padrão.

O ultra-core (0.9.1) só aceita ``R;G;B`` na validação da tabela de
configuração (``ultra_core.configuracao._converter``): um
``accent_color = red`` escrito à mão no ``config.ini`` levantava
``ErroConfig`` na leitura e bloqueava qualquer comando que carrega as
configurações -- inclusive o ``login`` --, enquanto a home degradava
em silêncio para o azul-aço padrão. Cor de destaque é cosmética: nunca
pode impedir o programa de abrir.

Este módulo é a ponte local até o núcleo aprender nomes de cor (a
correção de raiz é dele; quando publicar, esta tabela sai e o tidal
volta a delegar): nome básico válido (inglês ou pt-BR, com ou sem
acento/caixa) vira o ``R;G;B`` correspondente e é aplicado de verdade;
valor inválido vira a cor padrão com aviso claro, uma vez por
execução, no stderr (o stdout continua livre para ``--json``). O
arquivo do usuário nunca é reescrito por esta resolução: quem grava
(assistente/``config set``) grava o ``R;G;B`` canônico.
"""

from __future__ import annotations

import os
import sys
import unicodedata

from ultra_core.ui.cor import ACCENT_PADRAO, analisar_rgb, formatar_rgb

# Cores básicas nomeadas (valores CSS), inglês e pt-BR. A chave já vai
# normalizada (minúsculas, sem acento, sem separador): "azul-aço",
# "azul aco" e "AzulAço" caem na mesma entrada.
CORES_NOMEADAS: dict[str, str] = {
    "black": "0;0;0",
    "preto": "0;0;0",
    "white": "255;255;255",
    "branco": "255;255;255",
    "red": "255;0;0",
    "vermelho": "255;0;0",
    "green": "0;128;0",
    "verde": "0;128;0",
    "lime": "0;255;0",
    "blue": "0;0;255",
    "azul": "0;0;255",
    "yellow": "255;255;0",
    "amarelo": "255;255;0",
    "magenta": "255;0;255",
    "cyan": "0;255;255",
    "ciano": "0;255;255",
    "orange": "255;165;0",
    "laranja": "255;165;0",
    "pink": "255;192;203",
    "rosa": "255;192;203",
    "purple": "128;0;128",
    "roxo": "128;0;128",
    "violet": "238;130;238",
    "violeta": "238;130;238",
    "brown": "165;42;42",
    "marrom": "165;42;42",
    "gray": "128;128;128",
    "grey": "128;128;128",
    "cinza": "128;128;128",
    "silver": "192;192;192",
    "prata": "192;192;192",
    "gold": "255;215;0",
    "dourado": "255;215;0",
    "teal": "0;128;128",
    "navy": "0;0;128",
    "azulmarinho": "0;0;128",
    "maroon": "128;0;0",
    "vinho": "128;0;0",
    "olive": "128;128;0",
    "oliva": "128;128;0",
    "beige": "245;245;220",
    "bege": "245;245;220",
    "turquoise": "64;224;208",
    "turquesa": "64;224;208",
    "coral": "255;127;80",
    "lavender": "230;230;250",
    "lavanda": "230;230;250",
    "salmon": "250;128;114",
    "salmao": "250;128;114",
    "indigo": "75;0;130",
    "crimson": "220;20;60",
    "carmesim": "220;20;60",
    # O padrão histórico dos programas ultra, pelo nome do preset.
    "azulaco": ACCENT_PADRAO,
    "steelblue": ACCENT_PADRAO,
}

# Valores inválidos já avisados nesta execução: o aviso sai uma vez,
# mesmo com o config relido várias vezes no mesmo comando (home,
# offline e o miolo do comando carregam as configurações em sequência).
_AVISADOS: set[str] = set()


def _chave_nome(texto: str) -> str:
    """Nome de cor -> chave da tabela (sem caixa/acento/separador)."""
    sem_acento = unicodedata.normalize("NFKD", texto.strip().lower())
    return "".join(
        caractere for caractere in sem_acento if not unicodedata.combining(caractere) and caractere.isalnum()
    )


def normalizar_accent(valor: object) -> tuple[str, str | None]:
    """``accent_color`` bruto -> (``R;G;B`` aplicado, aviso ou None).

    Vazio continua vazio (é o "padrão do núcleo" de sempre, sem aviso);
    ``R;G;B`` válido volta canônico; nome básico válido vira o RGB da
    cor; qualquer outra coisa vira a cor padrão com o aviso pronto
    para mostrar. Nunca levanta: isto roda na partida do programa.
    """
    texto = str(valor or "").strip()
    if not texto:
        return "", None
    rgb = analisar_rgb(texto)
    if rgb is not None:
        return formatar_rgb(rgb), None
    nomeada = CORES_NOMEADAS.get(_chave_nome(texto))
    if nomeada is not None:
        return nomeada, None
    aviso = (
        f"accent_color inválido: {texto!r} -- usando a cor padrão "
        f"({ACCENT_PADRAO}). Use um nome de cor (ex.: red, vermelho, "
        "azul) ou R;G;B (ex.: 255;0;0)."
    )
    return ACCENT_PADRAO, aviso


def avisar_accent_invalido(valor: object, aviso: str | None) -> None:
    """Mostra o aviso de ``accent_color`` inválido, uma vez por valor.

    Vai para o stderr: comando com ``--json`` mantém o stdout só com o
    JSON, e o aviso aparece mesmo com ``--quiet`` (é problema de
    configuração, não progresso).
    """
    if not aviso or sys.stderr is None:
        return
    # No Atalho o resultado é só o resumo: o aviso não sai solto no
    # stderr; é recolhido p/ dobrar no resumo quando a coleta já ligou
    # (na importação, antes dela, só cala sem marcar como avisado).
    mod = sys.modules.get("tidal_dl.auxiliares.atalho")
    if (
        "--atalho" in sys.argv
        or os.environ.get("TIDAL_DL_ATALHO", "").strip().lower() in {"1", "true", "yes", "on", "sim", "s"}
        or os.environ.get("ULTRA_DL_FILA_SESSAO", "").strip() == "1"
        or (mod is not None and mod.coletando())
    ):
        if mod is not None and mod.coletando():
            mod.registrar_pendente(aviso)
        return
    chave = str(valor or "").strip()
    if chave in _AVISADOS:
        return
    _AVISADOS.add(chave)
    try:
        print(f"[!] {aviso}", file=sys.stderr, flush=True)
    except (OSError, ValueError):
        # stderr fechado (ex.: `config show --json 2>&-`): o aviso se
        # perde, mas nunca vaza para o stdout nem derruba o comando.
        pass


def resolver_accent(valor: object) -> str:
    """Normaliza e já avisa se inválido; devolve o ``R;G;B`` aplicado."""
    aplicado, aviso = normalizar_accent(valor)
    avisar_accent_invalido(valor, aviso)
    return aplicado
