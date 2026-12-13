"""Cor de destaque do tidal-dl-ultra, sobre o núcleo compartilhado.

Fase 4: detecção de cor, presets, preview e derivados do ``accent_color``
são os do ultra-core (``ultra_core.ui.cor``) -- os mesmos do qobuz. Este
módulo só guarda o que é do programa: onde fica o ``config.ini`` (para ler
o accent 1x no import, antes do argparse) e os nomes históricos que o
resto do tidal importa (``HIGHLIGHT``/``INFO``/``ACCENT_PRESETS``...).

A decisão de cor acontece 1x, aqui no import (``NO_COLOR``/``--no-color``
no argv/``FORCE_COLOR``/TTY, via ``detectar_cor`` do núcleo): as
constantes já nascem vazias com a cor desligada, então nenhum ``print``
solto vaza ANSI. O ``ui.configure(cor=...)`` da CLI é a segunda camada.
Sem colorama no caminho da cor; ``just_fix_windows_console`` só liga o
VT/ANSI em console legado do Windows (no-op em Linux/macOS/a-Shell).
"""

from __future__ import annotations

import configparser
import os
import shutil

from ultra_core.ui.cor import (
    AMARELO,
    AZUL,
    CINZA,
    ESMAECIDO,
    NEGRITO,
    PRESETS_ACCENT,
    RESET as _RESET,
    VERMELHO,
    VERMELHO_CLARO,
    VERDE,
    Accent,
    analisar_rgb,
    detectar_cor,
    preview_accent,
)

try:  # colorama é dependência declarada; sem ela, só o Windows legado perde.
    from colorama import just_fix_windows_console

    just_fix_windows_console()
except Exception:  # pragma: no cover - ambiente sem colorama
    pass


def _detect_color_capability() -> bool:
    """A regra única de cor do núcleo (nome histórico do tidal)."""
    return detectar_cor()


COLOR_ON = _detect_color_capability()


def _e(seq: str) -> str:
    return seq if COLOR_ON else ""


# Estilo/cores fixas (nascem vazias com a cor desligada).
DF = _e("\033[22m")
BG = _e(NEGRITO)  # negrito (nome histórico: "bright")
RESET = _e(_RESET)
OFF = _e(_RESET)  # terminador: quem escreve {OFF} quer encerrar a cor
RED = _e(VERMELHO)
BLUE = _e(AZUL)
GREEN = _e(VERDE)
YELLOW = _e(AMARELO)
ERROR = _e(VERMELHO)
SUCCESS = _e(VERDE)
WARNING = _e(AMARELO)
WARNING_SAFE = _e(VERMELHO_CLARO)
MUTED = _e(ESMAECIDO)
CINZA_ = _e(CINZA)


def _find_config_file() -> str:
    """Localiza o config.ini sem importar utils (evita ciclo no boot)."""
    ios_home = os.environ.get("TIDAL_DL_IOS_HOME")
    config_dir = os.environ.get("CONFIG_DIR")
    if not config_dir:
        if ios_home:
            config_dir = ios_home
        elif os.name == "nt":
            config_dir = os.environ.get("APPDATA", "")
        else:
            home_dir = os.environ.get("HOME", "")
            if "Containers/Data/Application" in home_dir:
                config_dir = os.path.join(home_dir, "Documents")
            else:
                config_dir = os.path.join(home_dir, ".config")
    from tidal_dl import perfil  # só biblioteca padrão: sem ciclo de importação

    return os.path.join(
        perfil.subpasta(os.path.join(config_dir, "tidal-dl")), "config.ini"
    )


def _load_accent_texto() -> str:
    """``accent_color`` do config.ini; qualquer problema -> padrão do núcleo."""
    try:
        cfg_file = _find_config_file()
        if not os.path.exists(cfg_file):
            return ""
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(cfg_file, encoding="utf-8")
        return cfg.get("tidal", "accent_color", fallback="").strip()
    except (configparser.Error, OSError):
        return ""


# Lido 1x no import: vale para toda a execução (editar o config.ini no meio
# de uma execução só muda o accent na próxima, como sempre foi).
ACCENT = Accent.de_texto(_load_accent_texto(), cor=COLOR_ON)
_ACCENT_RGB = ACCENT.rgb
_ACCENT = ACCENT.escape
ACCENT_DARK = ACCENT.escape_escuro
# Apelidos semânticos da mesma cor de destaque.
HIGHLIGHT = _ACCENT
INFO = _ACCENT
PROGRESS = _ACCENT

# Presets do assistente no formato histórico (nome, "R;G;B"|None, escape):
# os mesmos 8 + personalizada do núcleo/qobuz. Sem cor, o escape zera mas
# o None da personalizada fica (é como o assistente a reconhece).
ACCENT_PRESETS = [
    (preset.nome, preset.rgb, preset.escape if COLOR_ON else ("" if preset.rgb else None))
    for preset in PRESETS_ACCENT
]


def accent_preview(escape: str, label: str = "") -> str:
    """Preview escuro/claro do assistente (o do núcleo, mesma largura)."""
    cols, _ = shutil.get_terminal_size((80, 24))
    rgb = analisar_rgb(
        ";".join(
            parte
            for parte in (escape or "").replace("\033[38;2;", "").rstrip("m").split(";")
            if parte.isdigit()
        )
    )
    return preview_accent(rgb or ACCENT.rgb, cor=COLOR_ON and bool(escape), largura=cols)
