"""Camada de similaridade de texto com degradacao para a biblioteca padrao.

MOTIVO DESTE MODULO
-------------------
O `rapidfuzz` e' rapido (C++/Cython) mas e' um pacote **compilado**. Isso o
torna impossivel de instalar em ambientes que so' aceitam pacotes Python
puros -- o caso do a-Shell no iOS/iPadOS, que declara na propria
documentacao que `pip install` so' funciona "if they are pure Python".

ANTES: `cli.py` fazia `from rapidfuzz import ...` no topo do arquivo, entao
o `rapidfuzz` era obrigatorio so' pra **importar** o CLI. Sem ele o programa
nao subia -- nem `tidal-dl --help` funcionava -- mesmo que a unica coisa que
ele fizesse fosse sugerir o nome certo de uma chave de config digitada
errado.

DEPOIS: o `rapidfuzz` e' usado quando esta presente (mesma velocidade de
antes, nada muda em quem ja o tem instalado) e cai pro `difflib` da
biblioteca padrao quando nao esta. O `difflib` e' mais lento, mas resolve o
mesmo problema, e "mais lento" e' infinitamente melhor que "nao roda".

Toda a decisao mora aqui, num lugar so', em vez de espalhar `try/except
ImportError` pelos modulos que precisam comparar strings.
"""

import difflib
from types import ModuleType
from typing import Optional

try:
    from rapidfuzz import fuzz as _rf_importado
except ImportError:  # pragma: no cover - depende do ambiente
    _rf_importado = None

_rf_fuzz: Optional[ModuleType] = _rf_importado
RAPIDFUZZ_DISPONIVEL = _rf_fuzz is not None


def ratio(a: str, b: str) -> float:
    """Similaridade entre duas strings, **normalizada de 0.0 a 1.0**.

    Cuidado que ja causou bug neste projeto: `rapidfuzz.fuzz.ratio()` devolve
    0-100 e `difflib.SequenceMatcher.ratio()` devolve 0-1. Esta funcao
    padroniza tudo em 0-1 para que quem chama nao precise saber qual motor
    esta ativo.
    """
    if not a or not b:
        return 0.0
    if RAPIDFUZZ_DISPONIVEL:
        assert _rf_fuzz is not None
        return _rf_fuzz.ratio(a, b) / 100.0
    return difflib.SequenceMatcher(None, a, b).ratio()
