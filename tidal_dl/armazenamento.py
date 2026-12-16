"""Pré-verificação de armazenamento para downloads locais (``--check-storage``).

Mesmo desenho do ``storage.py`` do qobuz-dl-ultra, com os tiers do
Tidal: o serviço informa duração e qualidade, mas nem sempre o tamanho
final antes do manifesto. A estimativa é deliberadamente conservadora
e a checagem pode ser desligada (``--no-check-storage``): ela evita
iniciar álbuns grandes quando o dispositivo já está sem espaço.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from typing import Any

MIN_FREE_RESERVE = 64 * 1024 * 1024
SAFETY_MARGIN = 1.20

# Bitrate alvo dos tiers AAC; FLAC estima pelo PCM (fator 0,75).
_BITRATE_AAC = {0: 96_000, 1: 320_000}
# (bit_depth, sample_rate) típicos por tier FLAC quando a faixa não diz.
_FLAC_TIER = {2: (16, 44_100), 3: (24, 48_000), 4: (24, 96_000)}


class InsufficientStorageError(RuntimeError):
    """O espaço livre não cobre a estimativa do download."""


@dataclass(frozen=True)
class StorageCheck:
    path: str
    free_bytes: int
    required_bytes: int
    # Erro ao medir (disk_usage levantou OSError): espaço DESCONHECIDO,
    # não insuficiente -- a pré-verificação é best-effort e quem chama
    # avisa e segue, em vez de o álbum morrer num EPERM do statvfs.
    erro: str = ""

    @property
    def enough(self) -> bool:
        return bool(self.erro) or self.free_bytes >= self.required_bytes


def estimate_audio_bytes(
    duration_seconds: Any,
    quality: int,
    bit_depth: Any = None,
    sampling_rate: Any = None,
) -> int:
    """Estima os bytes do áudio por duração + qualidade, com margem.

    Duração desconhecida/inválida devolve 0: quem chama pula a
    pré-verificação em vez de inventar tamanho.
    """
    try:
        duration = float(duration_seconds or 0)
    except (TypeError, ValueError):
        return 0
    if duration <= 0:
        return 0
    tier = int(quality)
    if tier in _BITRATE_AAC:
        bitrate = float(_BITRATE_AAC[tier])
    else:
        padrao_depth, padrao_rate = _FLAC_TIER.get(tier, (16, 44_100))
        try:
            depth = float(bit_depth or padrao_depth)
            rate = float(str(sampling_rate or padrao_rate).replace(",", "."))
            if rate < 1000:
                rate *= 1000
            bitrate = depth * rate * 2 * 0.75
        except (TypeError, ValueError):
            bitrate = 1_411_200.0
    return int(duration * bitrate / 8 * SAFETY_MARGIN) + MIN_FREE_RESERVE


def format_bytes(n: int) -> str:
    valor = float(n)
    for unidade in ("B", "KiB", "MiB", "GiB", "TiB"):
        if valor < 1024 or unidade == "TiB":
            texto = f"{valor:.1f}".rstrip("0").rstrip(".")
            return f"{texto} {unidade}"
        valor /= 1024
    return f"{n} B"  # pragma: no cover


def check_free_space(path: str, required_bytes: int) -> StorageCheck:
    """Espaço livre no sistema de arquivos que contém ``path``.

    A pasta pode ainda não existir (primeiro download): sobe até o
    ancestral existente mais próximo.
    """
    alvo = os.path.abspath(os.path.expanduser(path))
    while not os.path.exists(alvo):
        pai = os.path.dirname(alvo)
        if pai == alvo:
            break
        alvo = pai
    try:
        free = shutil.disk_usage(alvo).free
    except OSError as exc:
        # No a-Shell o statvfs de um caminho fora de Documents devolve
        # EPERM: medir é best-effort, nunca motivo p/ derrubar o álbum.
        return StorageCheck(
            path=path,
            free_bytes=0,
            required_bytes=max(0, required_bytes),
            erro=str(exc),
        )
    return StorageCheck(path=path, free_bytes=free, required_bytes=max(0, required_bytes))


def ensure_free_space(path: str, required_bytes: int) -> StorageCheck:
    """Levanta erro amigável quando a estimativa não cabe no disco."""
    check = check_free_space(path, required_bytes)
    if not check.enough:
        raise InsufficientStorageError(
            f"Espaço insuficiente em {path}: são necessários aproximadamente "
            f"{format_bytes(check.required_bytes)}, mas há apenas "
            f"{format_bytes(check.free_bytes)} livres. "
            "Libere espaço ou desative com --no-check-storage."
        )
    return check


def estimativa_album(tracks: Any, quality: int) -> int:
    """Estimativa do álbum inteiro (reserva mínima uma vez só)."""
    duracao = 0.0
    for track in tracks or []:
        try:
            duracao += float(getattr(track, "duration", 0) or 0)
        except (TypeError, ValueError):
            continue
    return estimate_audio_bytes(duracao, quality)
