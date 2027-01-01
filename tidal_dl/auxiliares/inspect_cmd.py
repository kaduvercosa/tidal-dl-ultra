"""`tidal-dl inspect`: inspeciona um arquivo de áudio local (inspetor completo).

Espelho do `inspector.py` do qobuz-dl-ultra -- mesma organização e
complexidade, só diverge o que a plataforma impõe (vocabulário Tidal,
`tags` offline, M4A no `--comparar`):

  inspect [ARQUIVO]          relatório em painéis: técnico, tags por assunto,
                             capas, letras, diagnóstico, sentinela da pasta e
                             autenticidade (heurística espectral + gráfico
                             HTML `-spec.html` ao lado do arquivo)
  inspect [PASTA]            navegador de arquivos em tela cheia
                             (prompt_toolkit, mesmas teclas do seletor)
  inspect [PASTA] --resumo   resumo das faixas da pasta, sem navegador
  inspect [PASTA] --auditar  confere pasta/sentinela/COMMENT contra o áudio
  inspect ... --json         relatório em JSON (para scripts)
  inspect ... --completo     também decodifica o áudio inteiro (integridade)
                             e mede volume/pico com o ffmpeg
  inspect [ARQUIVO] --sem-espectro  pula a análise espectral (mais rápido)
  inspect ARQUIVO --comparar compara com o Tidal (com login e TIDALTRACKID)
                             e simula o `tags` numa cópia (nada é gravado)
  inspect ARQUIVO --abrir D  abre o link gravado no arquivo (tidal/album/
                             artista/qobuz/apple/apple-album)
  inspect [PASTA] --limit N  limita a N arquivos no resumo (compatibilidade)

Degradações elegantes (a-Shell): sem terminal interativo (script/cron), a
pasta cai para o resumo com aviso em vez de travar; sem o extra opcional
`analyze` (numpy, compilado) ou sem ffmpeg -- ou com qualquer um dos dois
presente mas falhando no cálculo --, a análise espectral e o
`--completo` avisam o motivo e o resto do relatório sai igual; sem login,
o `--comparar` mostra só a simulação do `tags`. Só leitura -- a única
escrita é o gráfico `-spec.html` da análise espectral, como no qobuz.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
from collections import Counter
from typing import Any, Optional, TypedDict

from tidal_dl import ui
from tidal_dl.auxiliares import executores as _executores
from tidal_dl.auxiliares import inspect_data
from tidal_dl.auxiliares.ffmpeg import (
    descobrir_ffmpeg,
    executar_sync,
    motivo_feature_ausente,
    sondar_ffmpeg,
)
from tidal_dl.auxiliares.marcador_explicito import stem_com_marcador
from tidal_dl.auxiliares.utils import human_size
from tidal_dl.biblioteca import sentinel
from tidal_dl.biblioteca.library_scan import is_disc_folder

logger = logging.getLogger(__name__)

Application: Any = None
try:
    from prompt_toolkit import Application as _Application
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout.containers import HSplit, ScrollOffsets, Window
    from prompt_toolkit.layout.controls import FormattedTextControl
    from prompt_toolkit.layout.layout import Layout

    Application = _Application
except ImportError:
    # Dependência opcional ausente: o navegador degrada para o resumo.
    pass

_AUDIO_EXTS = inspect_data.AUDIO_EXTS


class _EntradaDiretorio(TypedDict):
    nome: str
    caminho: str
    is_dir: bool


def _detectar_pasta_padrao() -> str:
    """De onde o navegador abre sem pasta digitada (mesma lógica do qobuz).

    Segue a convenção de detecção de iOS do resto do projeto
    (`TIDAL_DL_IOS_HOME` como override, depois "Containers/Data/Application"
    no $HOME para o a-Shell): iOS -> ~/Documents; Termux -> música do
    armazenamento compartilhado; desktop -> ~/Music (ou ~/Música); por fim
    HOME/diretório atual. Cada candidato só vale se existir.
    """
    candidatos = []

    ios_home = os.environ.get("TIDAL_DL_IOS_HOME")
    if ios_home:
        candidatos.append(ios_home)

    home_dir = os.environ.get("HOME", "")

    if "Containers/Data/Application" in home_dir.replace("\\", "/"):
        candidatos.append(os.path.join(home_dir, "Documents"))

    if "com.termux" in home_dir or os.environ.get("ANDROID_ROOT") or os.environ.get("ANDROID_DATA"):
        candidatos.append("/storage/emulated/0/Music")
        candidatos.append("/sdcard/Music")
        candidatos.append(os.path.join(home_dir, "storage", "music"))

    candidatos.append(os.path.join(home_dir or os.path.expanduser("~"), "Music"))
    candidatos.append(os.path.join(home_dir or os.path.expanduser("~"), "Música"))

    for candidato in candidatos:
        if candidato and os.path.isdir(candidato):
            return candidato

    if home_dir and os.path.isdir(home_dir):
        return home_dir
    return os.getcwd()


def _listar_diretorio(caminho: Any) -> list:
    """Lista um diretório para a navegação: subpastas primeiro, depois áudios.

    Tudo mais (fotos, .txt, .lrc, ocultos) fica fora -- o objetivo é
    escolher um ARQUIVO DE ÁUDIO. Diretório sem permissão aparece vazio,
    sem derrubar a navegação.
    """
    entradas: list[_EntradaDiretorio] = []
    try:
        with os.scandir(caminho) as it:
            brutos = list(it)
    except (PermissionError, FileNotFoundError, NotADirectoryError):
        return entradas

    pastas = sorted(
        (e for e in brutos if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")),
        key=lambda e: e.name.lower(),
    )
    arquivos = sorted(
        (
            e
            for e in brutos
            if e.is_file(follow_symlinks=False)
            and not e.name.startswith(".")
            and e.name.lower().endswith(_AUDIO_EXTS)
        ),
        key=lambda e: e.name.lower(),
    )

    for e in pastas:
        entradas.append({"nome": f"📁 {e.name}/", "caminho": e.path, "is_dir": True})
    for e in arquivos:
        entradas.append({"nome": f"🎵 {e.name}", "caminho": e.path, "is_dir": False})

    return entradas


def _terminal_interativo() -> bool:
    """True só com stdin E stdout em TTY (script/cron/pipe degradam p/ resumo)."""
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except (AttributeError, ValueError):
        return False


async def _navegar_arquivos(diretorio_inicial: Any) -> Any:
    """Navegador de arquivos em tela cheia (mesmo esquema do qobuz/seletor).

    Retorna o caminho escolhido, ou None se cancelou (Esc/Ctrl+C) ou se o
    prompt_toolkit não está instalado.

        ↑/↓ ou j/k          -- move o cursor
        PageUp/PageDown     -- pula 10 itens
        g / G               -- primeiro / último item
        1-9                 -- pula direto para o item daquela posição
        Enter ou → ou l     -- entra na pasta / escolhe o arquivo
        ← ou h ou Backspace -- volta para a pasta anterior
        r                   -- redesenha (girar a tela no iPad/iPhone)
        Ctrl+C ou Esc       -- cancela (devolve None)
    """
    if Application is None:
        ui.error("prompt_toolkit não está instalado. Rode: pip install prompt_toolkit")
        return None

    # Mesmo estilo visual do seletor principal (accent vigente do config).
    from tidal_dl.ui.interactive_ui import tema_atual

    estado: dict = {
        "dir": os.path.abspath(os.path.expanduser(diretorio_inicial)),
        "entradas": [],
        "cursor": 0,
        "erro": None,
    }

    def _recarregar() -> None:
        estado["entradas"] = _listar_diretorio(estado["dir"])
        estado["cursor"] = min(estado["cursor"], max(0, len(estado["entradas"]) - 1))

    _recarregar()

    bindings = KeyBindings()

    def _mover(delta: Any) -> Any:
        def _fn(event: Any) -> None:
            if estado["entradas"]:
                estado["cursor"] = max(0, min(len(estado["entradas"]) - 1, estado["cursor"] + delta))

        return _fn

    bindings.add("up")(_mover(-1))
    bindings.add("k")(_mover(-1))
    bindings.add("down")(_mover(1))
    bindings.add("j")(_mover(1))

    @bindings.add("pageup")
    def _(event: Any) -> None:
        if estado["entradas"]:
            estado["cursor"] = max(0, estado["cursor"] - 10)

    @bindings.add("pagedown")
    def _(event: Any) -> None:
        if estado["entradas"]:
            estado["cursor"] = min(len(estado["entradas"]) - 1, estado["cursor"] + 10)

    @bindings.add("g")
    def _(event: Any) -> None:
        estado["cursor"] = 0

    @bindings.add("G")
    def _(event: Any) -> None:
        if estado["entradas"]:
            estado["cursor"] = len(estado["entradas"]) - 1

    def _make_digit_jump(n: Any) -> Any:
        def _fn(event: Any) -> None:
            idx = n - 1
            if estado["entradas"] and idx < len(estado["entradas"]):
                estado["cursor"] = idx

        return _fn

    for _digito in range(1, 10):
        bindings.add(str(_digito))(_make_digit_jump(_digito))

    def _entrar_ou_escolher(event: Any) -> None:
        if not estado["entradas"]:
            return
        item = estado["entradas"][estado["cursor"]]
        if item["is_dir"]:
            estado["dir"] = item["caminho"]
            estado["cursor"] = 0
            estado["erro"] = None
            _recarregar()
        else:
            event.app.exit(result=item["caminho"])

    bindings.add("enter")(_entrar_ou_escolher)
    bindings.add("right")(_entrar_ou_escolher)
    bindings.add("l")(_entrar_ou_escolher)

    def _voltar(event: Any) -> None:
        pai = os.path.dirname(estado["dir"].rstrip(os.sep))
        if pai and pai != estado["dir"]:
            estado["dir"] = pai
            estado["cursor"] = 0
            estado["erro"] = None
            _recarregar()

    bindings.add("left")(_voltar)
    bindings.add("h")(_voltar)
    bindings.add("backspace")(_voltar)

    @bindings.add("r")
    def _(event: Any) -> None:
        _recarregar()
        event.app.invalidate()

    @bindings.add("c-c")
    def _(event: Any) -> None:
        event.app.exit(result=None)

    @bindings.add("escape")
    def _(event: Any) -> None:
        event.app.exit(result=None)

    def get_header_text() -> list:
        return [
            ("class:title", "\n === Escolha um arquivo de áudio ===\n\n"),
            ("class:footer", f" 📂 {estado['dir']}\n"),
            ("class:meta", ""),
        ]

    def get_list_text() -> list:
        res = []
        if not estado["entradas"]:
            res.append(("class:footer", "\n   (pasta vazia ou sem arquivos de áudio)\n"))
            return res
        for i, item in enumerate(estado["entradas"]):
            hovered = i == estado["cursor"]
            estilo = "class:hovered" if hovered else ("class:item_title" if item["is_dir"] else "")
            prefixo = "▶ " if hovered else "  "
            res.append((estilo, f" {prefixo}{item['nome']}\n"))
        return res

    def get_footer_text() -> list:
        msg = " [↑↓/jk] Mover   [→/l/Enter] Entrar/Escolher   [←/h] Voltar   [1-9] Ir para   [Esc] Cancelar"
        return [("class:footer", msg + "\n")]

    header_window = Window(
        content=FormattedTextControl(text=get_header_text),
        dont_extend_height=True,
    )
    list_window = Window(
        content=FormattedTextControl(text=get_list_text, focusable=True),
        scroll_offsets=ScrollOffsets(top=2, bottom=2),
        wrap_lines=False,
    )
    footer_window = Window(
        content=FormattedTextControl(text=get_footer_text),
        dont_extend_height=True,
    )

    layout = Layout(HSplit([header_window, list_window, footer_window]))
    app = Application(
        layout=layout,
        key_bindings=bindings,
        full_screen=True,
        style=tema_atual(),
        mouse_support=True,
    )

    return await app.run_async()


# --------------------------------------------------------------------------
# Análise espectral de autenticidade (extra opcional `analyze`: numpy)
# --------------------------------------------------------------------------
def _checar_genuinidade(caminho: Any, sample_rate: Any, duracao_s: Any, ffmpeg_location: str = "") -> dict:
    """Heurística espectral com degradação total: nunca derruba o inspect.

    A análise é opcional (extra `analyze`/numpy compilado + ffmpeg): além
    de ausente, o numpy presente pode falhar no cálculo (no a-Shell, um
    `TypeError` do dispatcher do numpy escapava e o comando inteiro saía
    como "Não foi possível ler esse arquivo"). Qualquer exceção do cálculo
    vira disponivel=False com o motivo em pt-BR e o relatório/JSON sai
    igual, só sem o veredito de autenticidade.
    """
    try:
        return _calcular_genuinidade(caminho, sample_rate, duracao_s, ffmpeg_location)
    except Exception as exc:  # noqa: BLE001 -- análise opcional não derruba
        logger.debug("análise espectral falhou", exc_info=True)
        return {
            "disponivel": False,
            "motivo": (
                "Análise espectral indisponível: o cálculo opcional "
                f"(numpy/ffmpeg) falhou ({exc}). O restante do relatório "
                "não foi afetado; use --sem-espectro para pular a análise "
                "ou reinstale o extra 'analyze'."
            ),
        }


def _calcular_genuinidade(caminho: Any, sample_rate: Any, duracao_s: Any, ffmpeg_location: str = "") -> dict:
    """Heurística "genuinamente lossless/hi-res ou upsample de fonte lossy?".

    Mesma do qobuz: decodifica janelas via ffmpeg, FFT em cada uma e mede
    até que frequência o espectro tem conteúdo antes do piso de ruído.
    HEURÍSTICA, não prova: master antigo pode dar falso positivo e transcode
    de bitrate alto pode passar. Sem numpy (extra `analyze`, compilado --
    no a-Shell pode não existir) ou sem ffmpeg, devolve disponivel=False
    com o motivo, sem quebrar o relatório.
    """
    try:
        import numpy as np
    except ImportError:
        return {
            "disponivel": False,
            "motivo": (
                "Pacote opcional 'numpy' não instalado -- necessário pra "
                "análise espectral. Rode: pip install 'tidal-dl-ultra[analyze]'"
            ),
        }

    info = descobrir_ffmpeg(ffmpeg_location)
    if not info.caminho:
        return {
            "disponivel": False,
            "motivo": (
                f"{info.motivo_indisponivel()} -- necessário pra decodificar o áudio antes da análise."
            ),
        }
    motivo = sondar_ffmpeg(info).motivo_faltantes(
        "a análise espectral", muxers=["f32le"], codificadores=["pcm_f32le"]
    )
    if motivo:
        return {"disponivel": False, "motivo": motivo}
    ffmpeg = info.caminho

    if not sample_rate or not duracao_s or duracao_s < 3:
        return {
            "disponivel": False,
            "motivo": "Faixa curta demais ou sample rate desconhecido pra uma análise confiável.",
        }

    nyquist = sample_rate / 2
    janela_s = min(6.0, duracao_s / 4)
    espectros = []

    # 4 janelas nos primeiros 90% da faixa -- evita fade-in/fade-out.
    for proporcao_inicio in (0.10, 0.35, 0.60, 0.85):
        inicio = duracao_s * proporcao_inicio
        if inicio + janela_s > duracao_s:
            continue
        resultado = executar_sync(
            [
                ffmpeg,
                "-v",
                "error",
                "-ss",
                str(inicio),
                "-t",
                str(janela_s),
                "-i",
                caminho,
                "-ac",
                "1",
                "-f",
                "f32le",
                "-",
            ],
            timeout=30,
            capturar_stdout=True,
            limite_stdout=16 * 1024 * 1024,
            nostdin=True,
        )
        motivo = motivo_feature_ausente(resultado, "a análise espectral")
        if motivo:
            return {"disponivel": False, "motivo": motivo}
        if resultado.timeout or resultado.returncode != 0 or not resultado.stdout:
            logger.debug("ffmpeg falhou na janela de %.1fs: %s", inicio, resultado.motivo_curto())
            continue
        if resultado.stdout_truncado:
            return {
                "disponivel": False,
                "motivo": "ffmpeg devolveu amostras demais para a análise espectral.",
            }

        amostras = np.frombuffer(resultado.stdout, dtype=np.float32)
        if len(amostras) < 1024:
            continue

        janela_hann = np.hanning(len(amostras))
        espectro = np.abs(np.fft.rfft(amostras * janela_hann))
        espectros.append(espectro)

    if not espectros:
        return {
            "disponivel": False,
            "motivo": "Não foi possível decodificar amostras suficientes pra análise.",
        }

    tamanho_min = min(len(e) for e in espectros)
    media = np.mean([e[:tamanho_min] for e in espectros], axis=0)
    media_db = 20 * np.log10(media + 1e-12)
    freqs = np.linspace(0, nyquist, tamanho_min)

    pico_db = float(np.max(media_db))
    # Piso de ruído pelos últimos 5% da banda.
    fatia_topo = max(1, tamanho_min // 20)
    fatia_lista = media_db[-fatia_topo:].tolist()
    if isinstance(fatia_lista, list):
        fatia_limpa = [x for x in fatia_lista if not (np.isnan(x) or np.isinf(x))]
        if fatia_limpa:
            fatia_limpa.sort()
            mid = len(fatia_limpa) // 2
            piso_db = float(
                fatia_limpa[mid]
                if len(fatia_limpa) % 2 != 0
                else (fatia_limpa[mid - 1] + fatia_limpa[mid]) / 2
            )
        else:
            piso_db = float(np.min(media_db))
    else:
        piso_db = float(np.median(media_db[-fatia_topo:]))

    limiar_db = max(piso_db + 10, pico_db - 60)

    acima = np.where(media_db >= limiar_db)[0]
    corte_hz = float(freqs[acima[-1]]) if len(acima) else 0.0
    proporcao = (corte_hz / nyquist) if nyquist else 0.0

    if proporcao >= 0.90:
        veredito, cor = "genuino", "ok"
        mensagem = "  Espectro ocupa quase toda a banda declarada -- consistente com áudio genuinamente lossless/hi-res."
    elif proporcao >= 0.60:
        veredito, cor = "inconclusivo", "warn"
        mensagem = (
            "  Corte um pouco abaixo do esperado -- pode ser masterização/"
            "gravação real, ou compressão leve. Não é conclusivo sozinho."
        )
    else:
        veredito, cor = "suspeito", "error"
        mensagem = (
            f"  Corte abrupto em ~{corte_hz / 1000:.1f} kHz, bem abaixo dos "
            f"~{nyquist / 1000:.1f} kHz esperados pra {sample_rate} Hz -- "
            "padrão típico de fonte lossy (MP3/AAC) upsampleada pra "
            "parecer lossless/hi-res."
        )

    return {
        "disponivel": True,
        "veredito": veredito,
        "cor": cor,
        "mensagem": mensagem,
        "corte_hz": corte_hz,
        "nyquist_hz": nyquist,
        "proporcao": proporcao,
        # Listas Python puras (não arrays numpy) p/ o gráfico não depender
        # de numpy de novo.
        "freqs_hz": freqs.tolist(),
        "media_db": media_db.tolist(),
        "piso_db": piso_db,
        "limiar_db": limiar_db,
        "pico_db": pico_db,
    }


# --------------------------------------------------------------------------
# Paleta inspirada na linguagem visual da Nothing (preto/branco + um único
# vermelho de destaque, grid de pontinhos lembrando os componentes expostos
# do design deles) -- NÃO usa o logo, a fonte "NType" ou qualquer asset
# registrado da marca; é só a mesma ideia de "poucas cores, grid de pontos,
# tudo em caixa alta monoespaçada" aplicada a um gráfico técnico.
#
# As cores abaixo são o modo ESCURO (usado como valor inicial/`:root` no
# CSS); o modo claro é definido só como um bloco `@media
# (prefers-color-scheme: light)` que sobrescreve essas mesmas variáveis --
# ver _gerar_grafico_html() logo abaixo.
# --------------------------------------------------------------------------
_CSS_VARS_ESCURO = {
    "--cor-fundo": "#0a0a0a",
    "--cor-texto": "#f5f5f5",
    "--cor-destaque": "#e4182b",
    "--cor-secundario": "#9a9a9a",
    "--cor-grade": "#333333",
    "--cor-hachura": "#3a1216",
    "--cor-painel-fundo": "#141414",
}
_CSS_VARS_CLARO = {
    "--cor-fundo": "#fafaf8",
    "--cor-texto": "#141414",
    "--cor-destaque": "#c81023",
    "--cor-secundario": "#6e6e6e",
    "--cor-grade": "#dedede",
    "--cor-hachura": "#ffd6d9",
    "--cor-painel-fundo": "#f1f1ef",
}


def _suavizar(valores: Any, janela: int = 11) -> Any:
    # Média móvel simples -- a curva crua do FFT é serrilhada demais pra
    # quem não é engenheiro de áudio enxergar o que importa (o formato
    # geral e onde o corte acontece). Suavizar deixa só o essencial
    # visível, sem mudar a conclusão (o corte continua no mesmo lugar).
    """Smooth pixel array for cover art display."""
    n = len(valores)
    if janela <= 1 or n == 0:
        return list(valores)
    metade = janela // 2
    return [
        sum(valores[max(0, i - metade) : min(n, i + metade + 1)])
        / len(valores[max(0, i - metade) : min(n, i + metade + 1)])
        for i in range(n)
    ]


def _esc(txt: Any) -> str:
    # Escapa texto antes de embutir em HTML/SVG -- o nome da faixa vem
    # do nome do arquivo do usuário, que pode ter "&", "<", ">" etc.
    """Escape HTML special characters."""
    import html

    return html.escape(str(txt), quote=True)


def _gerar_grafico_html(caminho_audio: Any, genuinidade: Any) -> Any:
    """
    Gera um gráfico de resposta em frequência como um arquivo HTML
    autocontido (SVG embutido, CSS embutido, sem dependências externas
    nem JavaScript) -- no lugar de uma imagem PNG estática.

    POR QUÊ HTML E NÃO PNG: um PNG é "congelado" no instante em que foi
    gerado -- não existe forma de uma imagem estática reagir ao modo
    claro/escuro do dispositivo de quem for ABRIR o arquivo depois (na
    melhor das hipóteses, só saberia o modo de quem gerou o arquivo).
    HTML + CSS resolve isso de verdade: o navegador aplica a media query
    `prefers-color-scheme` com base no modo do APARELHO DE QUEM ESTÁ
    VENDO, e atualiza sozinho, ao vivo, se a pessoa alternar o modo do
    sistema com o arquivo já aberto -- sem precisar gerar o arquivo de
    novo.

    Como bônus, texto em HTML/SVG é renderizado pela fonte do sistema do
    navegador, então acentos e travessão funcionam sem o problema de
    fonte de fallback que existia na versão em PNG (Pillow, sem uma TTF
    disponível no dispositivo, caía numa fonte bitmap sem esses glifos).

    Mesma ideia visual da versão anterior: manchete em português simples
    com a conclusão, curva suavizada, área "morta" (do corte até o
    Nyquist esperado) destacada com hachura, seta apontando pro ponto do
    corte, linha de referência do limite da audição humana (~20kHz), e
    um parágrafo explicando o que aquele padrão significa.

    Salva como "<nome-da-faixa>-spec.html" na MESMA pasta do arquivo de
    áudio (confirmado via os.path.dirname(caminho_audio) -- nunca em
    outro lugar). Devolve o caminho do HTML gerado, ou None se os dados
    do espectro não estiverem disponíveis.
    """
    if not genuinidade.get("disponivel") or not genuinidade.get("freqs_hz"):
        return None

    freqs = genuinidade["freqs_hz"]
    media_db = _suavizar(genuinidade["media_db"])
    nyquist_hz = genuinidade["nyquist_hz"]
    corte_hz = genuinidade["corte_hz"]
    piso_db = genuinidade["piso_db"]
    pico_db = genuinidade["pico_db"]
    veredito = genuinidade["veredito"]
    corte_khz = corte_hz / 1000
    nyquist_khz = nyquist_hz / 1000
    nome_faixa = os.path.splitext(os.path.basename(caminho_audio))[0]
    # Exibição: 🅴 último token (legado [E]/meio dedup/move); o
    # nome do HTML de saída continua o do arquivo.
    nome_exibicao = stem_com_marcador(nome_faixa, None)

    largura = 1200
    margem_esq, margem_dir = 70, 40
    y0, y1 = 190, 560
    x0, x1 = margem_esq, largura - margem_dir

    db_min = piso_db - 10
    db_max = pico_db + 5

    def _x_px(hz: Any) -> float:
        """Calculate X position for cover art pixels."""
        return x0 + (hz / nyquist_hz) * (x1 - x0) if nyquist_hz else x0

    def _y_px(db: Any) -> float:
        """Calculate Y position for cover art pixels."""
        db_clamp = max(db_min, min(db_max, db))
        return y1 - (db_clamp - db_min) / (db_max - db_min) * (y1 - y0)

    # -- Manchete e explicação, adaptadas ao veredito --------------------
    manchete = {
        "genuino": "Este arquivo parece genuinamente Hi-Res / lossless",
        "inconclusivo": "Não dá pra confirmar com certeza -- resultado inconclusivo",
        "suspeito": "Este arquivo provavelmente NÃO é o Hi-Res genuíno que alega ser",
    }[veredito]
    explicacao = {
        "genuino": (
            f"O som continua até perto do limite máximo esperado ({nyquist_khz:.1f}kHz)",
            "sem nenhum degrau abrupto no meio do caminho.",
            "Isso é consistente com uma fonte genuinamente lossless/Hi-Res.",
            "Na prática: vale a pena manter esse arquivo na qualidade que está.",
        ),
        "inconclusivo": (
            f"O corte em {corte_khz:.1f}kHz está um pouco abaixo do esperado",
            f"({nyquist_khz:.1f}kHz), mas não o suficiente pra ter certeza sozinho.",
            "Pode ser uma gravação/masterização real, ou uma compressão leve.",
            "Na prática: não dá pra cravar upsample só com este teste -- se quiser",
            "mais certeza, compare com outra fonte da mesma faixa.",
        ),
        "suspeito": (
            f"O som para de repente em {corte_khz:.1f}kHz, bem abaixo dos",
            f"{nyquist_khz:.1f}kHz que esse arquivo deveria ter.",
            "Isso é o padrão clássico de um MP3/AAC comprimido, convertido",
            "depois pra parecer um FLAC/Hi-Res.",
            "Na prática: baixar em qualidade maior não vai trazer mais detalhe",
            "sonoro real aqui -- só ocupa mais espaço.",
        ),
    }[veredito]
    veredito_txt = {
        "genuino": "GENUÍNO",
        "inconclusivo": "INCONCLUSIVO",
        "suspeito": "SUSPEITO",
    }[veredito]

    saiba_mais = (
        (
            "O que significa \u201clossless\u201d e \u201clossy\u201d?",
            "Lossless (FLAC, ALAC, WAV) guarda o áudio sem descartar nenhuma "
            "informação do original. Lossy (MP3, AAC) descarta partes do som pra "
            "ocupar menos espaço -- geralmente as frequências mais agudas, que "
            "são as primeiras a serem cortadas.",
        ),
        (
            "O que é a \u201cfrequência de corte\u201d e o \u201cNyquist esperado\u201d?",
            "Todo áudio digital tem um limite teórico de frequência que consegue "
            "representar: a frequência de Nyquist, que é metade da taxa de "
            "amostragem (sample rate). Um arquivo de 48kHz, por exemplo, pode "
            "conter som até 24kHz. A \u201cfrequência de corte\u201d é onde o som DE "
            "VERDADE para de existir no arquivo -- se for bem menor que o "
            "Nyquist esperado, é sinal de que o conteúdo original já tinha "
            "menos informação do que o arquivo promete ter.",
        ),
        (
            "Por que alguém faria upsample e disfarçaria um arquivo?",
            "Converter um MP3 de baixa qualidade pra FLAC não adiciona nenhuma "
            "informação nova -- só reempacota o mesmo som (incluindo os cortes "
            "e perdas que já existiam) num formato que parece Hi-Res. Isso é "
            "feito às vezes pra vender ou distribuir arquivos como se fossem de "
            "qualidade maior do que realmente são.",
        ),
        (
            "Como esse teste funciona, exatamente?",
            "O inspetor decodifica pedaços do áudio, roda uma FFT (Transformada "
            "Rápida de Fourier) em cada um, e mede a energia média em cada "
            "frequência. Depois procura o ponto onde essa energia cai "
            "abruptamente pro nível de ruído de fundo -- esse é o \u201ccorte\u201d. "
            "É uma HEURÍSTICA, não uma prova matemática: masterizações antigas "
            "ou gravações com corte natural podem dar falso positivo, e um "
            "upsample de bitrate muito alto pode passar despercebido.",
        ),
    )

    # -- Elementos SVG: grade, hachura, curva, linhas de referência -------
    partes_svg = []

    px_corte = _x_px(corte_hz)
    if genuinidade["proporcao"] < 0.98:
        partes_svg.append(
            f'<rect x="{px_corte:.1f}" y="{y0}" width="{x1 - px_corte:.1f}" '
            f'height="{y1 - y0}" fill="url(#hachura)" '
            f'stroke="var(--cor-destaque)" stroke-width="1"/>'
        )

    passo_khz = 2000
    hz_atual = 0
    while hz_atual <= nyquist_hz:
        px = _x_px(hz_atual)
        partes_svg.append(
            f'<line x1="{px:.1f}" y1="{y0}" x2="{px:.1f}" y2="{y1}" '
            f'stroke="var(--cor-grade)" stroke-width="1" stroke-dasharray="1,5"/>'
        )
        partes_svg.append(
            f'<text x="{px - 16:.1f}" y="{y1 + 22}" class="rotulo-pequeno">{hz_atual / 1000:.0f}kHz</text>'
        )
        hz_atual += passo_khz

    partes_svg.append(
        f'<rect x="{x0}" y="{y0}" width="{x1 - x0}" height="{y1 - y0}" '
        f'fill="none" stroke="var(--cor-secundario)" stroke-width="1"/>'
    )
    partes_svg.append(f'<text x="8" y="{y0 - 4}" class="rotulo-pequeno">MAIS SOM</text>')
    partes_svg.append(f'<text x="8" y="{y1 + 16}" class="rotulo-pequeno">MENOS SOM</text>')

    if 0 < 20000 < nyquist_hz * 1.02:
        px_20k = _x_px(20000)
        partes_svg.append(
            f'<line x1="{px_20k:.1f}" y1="{y0}" x2="{px_20k:.1f}" y2="{y1}" '
            f'stroke="var(--cor-secundario)" stroke-width="1" stroke-dasharray="2,4"/>'
        )
        partes_svg.append(
            f'<text x="{px_20k - 90:.1f}" y="{y0 - 10}" class="rotulo-pequeno">'
            f"LIMITE DA AUDIÇÃO HUMANA</text>"
        )

    pontos = " ".join(
        f"{_x_px(f):.1f},{_y_px(db):.1f}" for f, db in zip(freqs, media_db, strict=False) if f <= nyquist_hz
    )
    partes_svg.append(
        f'<polyline points="{pontos}" fill="none" stroke="var(--cor-destaque)" '
        f'stroke-width="2.5" stroke-linejoin="round"/>'
    )

    partes_svg.append(
        f'<line x1="{px_corte:.1f}" y1="{y0}" x2="{px_corte:.1f}" y2="{y1}" '
        f'stroke="var(--cor-texto)" stroke-width="1.5" stroke-dasharray="4,5"/>'
    )
    idx_corte = min(range(len(freqs)), key=lambda i: abs(freqs[i] - corte_hz))
    y_curva_no_corte = _y_px(media_db[idx_corte])
    label_y = max(y0 + 30, y_curva_no_corte - 55)
    # Estimativa simples de largura de texto (monoespaçado, ~8.4px por
    # caractere em 14px de fonte) -- só pra decidir de que lado da linha
    # o rótulo cabe sem vazar da imagem, igual fazíamos com
    # multiline_textbbox no Pillow.
    texto_corte_linha1 = "AQUI O SOM PARA"
    largura_estimada = len(texto_corte_linha1) * 8.4
    if px_corte + 14 + largura_estimada > x1:
        label_x = px_corte - 14 - largura_estimada
        ancora = "start"
    else:
        label_x = px_corte + 14
        ancora = "start"
    partes_svg.append(
        f'<text x="{label_x:.1f}" y="{label_y:.1f}" text-anchor="{ancora}" '
        f'class="rotulo-corte">AQUI O SOM PARA'
        f'<tspan x="{label_x:.1f}" dy="18">({corte_khz:.1f}kHz)</tspan></text>'
    )
    origem_x = label_x + largura_estimada / 2
    partes_svg.append(
        f'<line x1="{origem_x:.1f}" y1="{label_y + 26:.1f}" x2="{px_corte:.1f}" '
        f'y2="{y_curva_no_corte:.1f}" stroke="var(--cor-texto)" stroke-width="1"/>'
    )
    partes_svg.append(
        f'<polygon points="{px_corte:.1f},{y_curva_no_corte:.1f} '
        f"{px_corte - 4:.1f},{y_curva_no_corte - 8:.1f} "
        f'{px_corte + 4:.1f},{y_curva_no_corte - 8:.1f}" fill="var(--cor-texto)"/>'
    )

    def _css(d: Any) -> str:
        """Generate CSS for cover art pixel display."""
        return ";".join(f"{k}:{v}" for k, v in d.items())

    html_doc = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(nome_exibicao)} -- Inspetor de Áudio</title>
<style>
  :root {{ {_css(_CSS_VARS_ESCURO)} }}
  @media (prefers-color-scheme: light) {{
    :root {{ {_css(_CSS_VARS_CLARO)} }}
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 24px 16px 40px;
    background: var(--cor-fundo); color: var(--cor-texto);
    font-family: "Menlo", "SF Mono", "Consolas", "DejaVu Sans Mono", ui-monospace, monospace;
  }}
  .container {{ max-width: 1200px; margin: 0 auto; }}
  h1 {{
    font-size: 1.6rem; margin: 0 0 4px; color: var(--cor-destaque);
    text-transform: none;
  }}
  .veredito-suspeito h1 {{ color: var(--cor-destaque); }}
  .veredito-genuino h1 {{ color: var(--cor-texto); }}
  .veredito-inconclusivo h1 {{ color: var(--cor-secundario); }}
  .subtitulo {{ color: var(--cor-secundario); font-size: 0.85rem; margin: 0 0 14px; }}
  .regua {{ border: none; border-top: 2px solid var(--cor-destaque); margin: 0 0 14px; }}
  .intro {{ color: var(--cor-secundario); font-size: 0.85rem; line-height: 1.5; margin: 0 0 18px; }}
  svg {{ width: 100%; height: auto; display: block; }}
  .rotulo-pequeno {{ fill: var(--cor-secundario); font-size: 12px; }}
  .rotulo-corte {{ fill: var(--cor-texto); font-size: 14px; font-weight: bold; }}
  .painel {{
    border: 1px solid var(--cor-grade); background: var(--cor-painel-fundo);
    border-radius: 4px; padding: 12px 16px; margin: 20px 0; font-size: 0.85rem;
    line-height: 1.7;
  }}
  .painel p:first-child {{ color: var(--cor-texto); margin: 0; }}
  .painel p {{ color: var(--cor-secundario); margin: 0; }}
  .rodape {{ display: flex; align-items: center; gap: 16px; flex-wrap: wrap; }}
  .saiba-mais {{ margin: 20px 0; }}
  .saiba-mais summary {{
    cursor: pointer; font-size: 0.9rem; font-weight: bold; color: var(--cor-texto);
    padding: 4px 0;
  }}
  .saiba-mais summary:hover {{ color: var(--cor-destaque); }}
  details {{
    border: 1px solid var(--cor-grade); border-radius: 4px; padding: 10px 16px;
    margin-bottom: 8px; background: var(--cor-painel-fundo);
  }}
  details > summary {{ list-style: none; }}
  details > summary::-webkit-details-marker {{ display: none; }}
  details > summary::before {{ content: "+ "; color: var(--cor-destaque); }}
  details[open] > summary::before {{ content: "- "; }}
  details p {{
    color: var(--cor-secundario); font-size: 0.85rem; line-height: 1.6;
    margin: 10px 0 0;
  }}
  .badge {{
    display: inline-block; padding: 8px 18px; font-weight: bold; font-size: 1rem;
    border-radius: 3px; border: 1px solid var(--cor-secundario);
  }}
  .badge-suspeito {{ background: var(--cor-destaque); color: var(--cor-fundo); border-color: var(--cor-destaque); }}
  .badge-genuino {{ background: transparent; color: var(--cor-texto); border-color: var(--cor-texto); }}
  .badge-inconclusivo {{ background: transparent; color: var(--cor-secundario); }}
  .proporcao {{ color: var(--cor-secundario); font-size: 0.85rem; }}
  .marca {{ margin-top: 30px; color: var(--cor-grade); font-size: 0.7rem; text-align: right; }}
</style>
</head>
<body class="veredito-{veredito}">
<div class="container">
  <h1>{_esc(manchete)}</h1>
  <p class="subtitulo">{_esc(nome_exibicao.upper())}</p>
  <hr class="regua">
  <p class="intro">
    Este gráfico mostra o quanto de som existe em cada frequência -- graves à
    esquerda, agudos à direita. Uma faixa saudável tem som até perto do
    limite da direita, sem um degrau abrupto no meio do caminho.
  </p>
  <svg viewBox="0 0 {largura} {y1 + 40}" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <pattern id="hachura" width="11" height="11" patternTransform="rotate(45)"
               patternUnits="userSpaceOnUse">
        <line x1="0" y1="0" x2="0" y2="11" stroke="var(--cor-hachura)" stroke-width="4"/>
      </pattern>
    </defs>
    {"".join(partes_svg)}
  </svg>
  <div class="painel">
    {"".join(f"<p>{_esc(linha)}</p>" for linha in explicacao)}
  </div>
  <div class="saiba-mais">
    {
        "".join(
            f"<details><summary>{_esc(titulo)}</summary><p>{_esc(corpo)}</p></details>"
            for titulo, corpo in saiba_mais
        )
    }
  </div>
  <div class="rodape">
    <span class="badge badge-{veredito}">{veredito_txt}</span>
    <span class="proporcao">{genuinidade["proporcao"] * 100:.0f}% da banda com som de verdade</span>
  </div>
  <p class="marca">TIDAL-DL INSPECTOR</p>
</div>
</body>
</html>
"""

    destino = os.path.join(os.path.dirname(caminho_audio), f"{nome_faixa}-spec.html")
    with open(destino, "w", encoding="utf-8") as f:
        f.write(html_doc)
    return destino


# --------------------------------------------------------------------------
# Relatório em painéis (caixas accent do núcleo, como no qobuz)
# --------------------------------------------------------------------------
def _mostrar_autenticidade(caminho: Any, genuinidade: Any) -> None:
    """Painel "AUTENTICIDADE": veredito da heurística espectral + gráfico HTML."""
    painel = ui.painel("AUTENTICIDADE (heurística espectral)")
    if genuinidade is None:
        painel.warn("Análise espectral ignorada (--sem-espectro).")
    elif not genuinidade["disponivel"]:
        painel.warn(genuinidade["motivo"])
    else:
        tom = {"ok": painel.ok, "warn": painel.warn, "error": painel.error}
        tom[genuinidade["cor"]](genuinidade["mensagem"])
        painel.kv("Corte detectado", f"{genuinidade['corte_hz'] / 1000:.2f} kHz")
        painel.kv("Nyquist esperado", f"{genuinidade['nyquist_hz'] / 1000:.2f} kHz")
        painel.kv("Banda utilizada", f"{genuinidade['proporcao'] * 100:.0f}%")
        painel.rule()
        try:
            destino = _gerar_grafico_html(caminho, genuinidade)
            if destino:
                assert os.path.dirname(destino) == os.path.dirname(caminho)
                painel.ok(f"Gráfico salvo em '{destino}' (abra no navegador)")
            else:
                painel.warn("Não havia dados de espectro suficientes pra desenhar o gráfico.")
        except Exception as e:  # noqa: BLE001 -- gráfico é bônus, não derruba
            painel.error(f"Erro ao gerar o gráfico: {e}")
    painel.emit(lead=False)


def _mostrar_capas(capas: Any) -> None:
    painel = ui.painel(f"🖼️  CAPAS EMBUTIDAS ({len(capas)})")
    if not capas:
        painel.warn("Nenhuma capa embutida no arquivo.")
    for capa in capas:
        medidas = f"{capa['largura']}x{capa['altura']}" if capa["largura"] else "dimensões ?"
        avisos = []
        if capa["largura"] and min(capa["largura"], capa["altura"]) < (inspect_data.MIN_COVER_SIDE):
            avisos.append(f"pequena (< {inspect_data.MIN_COVER_SIDE}px)")
        if capa["quadrada"] is False:
            avisos.append("não quadrada")
        partes = [
            capa["origem"],
            capa["tipo"],
            capa["mime"],
            medidas,
            inspect_data.formatar_tamanho(capa["bytes"]),
        ]
        painel.text(" · ".join(p for p in partes if p))
        if avisos:
            painel.warn("atenção: " + ", ".join(avisos))
    painel.emit(lead=False)


def _mostrar_letras(letras: Any) -> None:
    painel = ui.painel("LETRAS")
    if letras.get("embutida"):
        tipo = "sincronizada" if letras.get("sincronizada") else "sem sincronia"
        extra = f" · {letras['linhas']} linhas" if letras.get("linhas") else ""
        painel.kv("Letra embutida", f"sim ({tipo}){extra}")
        if letras.get("previa"):
            painel.kv("Começa com", letras["previa"])
    else:
        painel.kv("Letra embutida", "não")
    painel.kv("TTML embutido", "sim" if letras.get("ttml_embutida") else "não")
    if letras.get("traducao_campo"):
        painel.kv("Campo de tradução", letras["traducao_campo"])
    for rotulo, chave in (("Arquivo .lrc ao lado", "lrc"), ("Arquivo .ttml ao lado", "ttml")):
        lado = letras.get(chave)
        if lado:
            tipo = "sincronizado" if lado.get("sincronizada") else "sem sincronia"
            painel.kv(rotulo, f"{lado['arquivo']} ({tipo}, {lado['linhas']} linhas)")
        else:
            painel.kv(rotulo, "nenhum")
    painel.emit(lead=False)


def _mostrar_diagnostico(problemas: Any) -> None:
    painel = ui.painel("DIAGNÓSTICO")
    if not problemas:
        painel.ok("Nada a corrigir: tags, IDs do serviço e capa estão completos.")
    else:
        for problema in problemas:
            painel.warn(problema["rotulo"])
            painel.detail(problema["dica"], indent=2)
        painel.detail("Em lote: simule abaixo, depois rode sem --dry-run (offline).")
    painel.emit(lead=False)


def _mostrar_ffmpeg(detalhes: Any) -> None:
    painel = ui.painel("INTEGRIDADE E VOLUME (ffmpeg)")
    integ = detalhes.get("integridade") or {}
    if integ.get("ok") is True:
        painel.ok("Áudio íntegro: decodificado por inteiro, sem erros.")
    elif integ.get("ok") is False:
        painel.error("Problema ao decodificar o áudio:")
        painel.detail(integ.get("mensagem") or "erro desconhecido", indent=2)
    else:
        painel.warn(f"Integridade não verificada: {integ.get('mensagem', 'sem ffmpeg')}.")
    volume = detalhes.get("volume")
    if not volume:
        painel.warn("Não foi possível medir o volume (ffmpeg ausente ou sem resumo).")
        painel.emit(lead=False)
        return
    if volume.get("integrado_lufs") is not None:
        painel.kv("Volume integrado", f"{volume['integrado_lufs']:.1f} LUFS")
    if volume.get("faixa_dinamica_lu") is not None:
        painel.kv("Faixa dinâmica (LRA)", f"{volume['faixa_dinamica_lu']:.1f} LU")
    pico = volume.get("pico_dbfs")
    if pico is not None:
        painel.kv("Pico (true peak)", f"{pico:.1f} dBFS")
        if pico >= -0.05:
            painel.warn("Pico em 0 dBFS: o áudio pode ter clipping (distorção por volume).")
    painel.emit(lead=False)


def _mostrar_sentinela(caminho: str) -> None:
    """Sentinela da pasta do arquivo (vocabulário da biblioteca compartilhada)."""
    pasta = os.path.dirname(os.path.abspath(caminho))
    payload = sentinel.read_sentinel(pasta)
    if payload is None and is_disc_folder(os.path.basename(pasta)):
        payload = sentinel.read_sentinel(os.path.dirname(pasta))
    if not payload:
        return
    painel = ui.painel("SENTINELA DA PASTA")
    painel.kv("Fonte", payload.get("source", "?"))
    painel.kv("Álbum (ID)", payload.get("album_id", "?"))
    painel.kv("Faixas", payload.get("tracks_count", "?"))
    qualidade = sentinel.extrair_qualidade(payload)
    if qualidade:
        painel.kv("Qualidade registrada", qualidade)
    painel.emit(lead=False)


def _eh_url(valor: Any) -> bool:
    texto = str(valor).strip()
    return texto.startswith(("http://", "https://")) and not any(c.isspace() for c in texto)


def _mostrar_links(links: list) -> None:
    """Painel LINKS dentro do retângulo, um link só por URL.

    Desenho corrigido pelo dono (foto do qobuz PR #76): rótulo legível
    em accent (``Faixa no Tidal:``, ``Álbum no Tidal:``, ``Artista no
    Tidal:``, ``Faixa na Apple Music:``...) e a URL quebrando
    visualmente dentro do retângulo — cortada para a linha de baixo por
    causa da caixa, bordas intactas, nada vazando e painel sem crescer,
    na mesma largura dos vizinhos. Continua um link só: cada segmento
    visual leva OSC 8 para a URI inteira, todos com o mesmo ``id``, e
    clicar qualquer pedaço abre o endereço completo. Sem cor/TTY ou no
    espelho do Atalho, cada URL sai inteira numa linha só, fora do
    retângulo, pronta para copiar. A primitiva ainda é ponte local
    (``tidal_dl/ui/links.py``) até o ultra-core publicar a dele.
    """
    # Tag multivalor chega juntada com " / ": cada URL é um link só,
    # nunca o texto combinado como destino do clique.
    separados = [
        (str(rotulo), parte.strip())
        for rotulo, url in links
        for parte in str(url).split(" / ")
        if parte.strip()
    ]
    ui.painel_links(separados)


def _accent(texto: str) -> str:
    """Texto em accent_color (o resto da linha fica na cor padrão)."""
    from ultra_core.ui.cor import RESET

    reset = ui.c(RESET)
    if not reset:
        return texto
    return f"{ui.padrao.accent.escape}{texto}{reset}"


def _rotulo_accent(rotulo: str) -> str:
    """``Rótulo:`` em accent_color (o resto da linha fica na cor padrão)."""
    return _accent(f"{rotulo}:")


def _mostrar_comment(valor: Any) -> None:
    """Painel COMMENT destrinchado e agrupado por categoria, coluna fixa.

    Desenho aprovado (foto do dono, 2026-12-21; categorias/endereço
    fixo, 2026-12-23): o COMMENT não é um valor único agarrado em
    OUTRAS TAGS. Cada parte sai na própria linha sob o cabeçalho da
    categoria dela (``01 ORIGEM`` ... ``08 NOTAS`` -- cabeçalho só no
    painel, nunca gravado na tag), na ordem dos endereços fixos mesmo
    se o arquivo gravou fora de ordem (inspect não grava nada), com o
    rótulo em ``accent_color`` preenchido até a coluna fixa do maior
    rótulo canônico (``largura_rotulo_comentario``: sem ``Máx.``, a
    coluna não anda; slot vazio colapsa) e o valor na cor padrão
    quebrando alinhado sob a coluna. Link (``Faixa Tidal:``,
    ``Faixa Apple Music:``...) tem o rótulo na linha anterior e a URL
    recuada quebrando visualmente dentro do retângulo (bordas
    intactas, nada vaza), um link só com cada segmento OSC 8 para a
    URI inteira e mesmo ``id``, como no painel LINKS e na mesma largura
    dos painéis vizinhos. Nota do usuário/desconhecida fecha em
    ``08 NOTAS``, na ordem relativa dela. Sem slot técnico nenhum
    (só recado), sai como antes, sem cabeçalho inventado. Sem cor/TTY,
    a URL sai inteira na linha dela quando cabe e segmentada dentro da
    caixa quando não cabe.
    """
    from ultra_core.ui.texto import largura_celulas, quebrar_linhas

    from tidal_dl.tags.comentario import (
        agrupar_comentario,
        analisar_comentario,
        largura_rotulo_comentario,
    )

    interno = ui.largura_interna_caixa()
    partes = inspect_data.destrinchar_comentario(valor)
    # Destrinchar primeiro separa o colapsado/legado " | "; agrupar
    # depois classifica por slot (legado inclusive) e ordena p/ exibir.
    reconstruido = "\n".join(
        f"{rotulo}: {parte}" if rotulo else parte for rotulo, parte in partes if rotulo or parte
    )
    if not any(linha.tecnica for linha in analisar_comentario(reconstruido)):
        internas: list = []
        for rotulo, parte in partes:
            if not rotulo and not parte:
                internas.append("")
            elif _eh_url(parte):
                if rotulo:
                    internas.append(_rotulo_accent(rotulo))
                internas.append(ui.UrlInteira(parte))
            elif rotulo:
                prefixo = f"{rotulo}: "
                if largura_celulas(prefixo) <= interno - 12:
                    pedacos = quebrar_linhas(parte, interno - largura_celulas(prefixo))
                    internas.append(f"{_rotulo_accent(rotulo)} {pedacos[0]}")
                    internas.extend(" " * largura_celulas(prefixo) + p for p in pedacos[1:])
                else:
                    internas.append(_rotulo_accent(rotulo))
                    internas.extend("  " + p for p in quebrar_linhas(parte, interno - 2))
            else:
                internas.extend(quebrar_linhas(parte, interno))
        if internas:
            ui.emitir_caixa_com_links("COMMENT", internas)
        return
    largura_rotulo = largura_rotulo_comentario("Tidal")
    internas = []
    for grupo in agrupar_comentario(reconstruido):
        internas.append(_accent(grupo.cabecalho))
        for linha in grupo.linhas:
            if _eh_url(linha.valor) and linha.rotulo:
                # Link com rótulo: um link só dentro do retângulo,
                # nunca texto comum partido sem clique.
                internas.append(_rotulo_accent(linha.rotulo))
                internas.append(ui.UrlInteira(linha.valor))
            elif linha.tecnica and linha.rotulo:
                rotulo_txt = linha.rotulo + " " * max(0, largura_rotulo - largura_celulas(linha.rotulo))
                prefixo = f"{rotulo_txt}: "
                if largura_celulas(prefixo) <= interno - 8:
                    pedacos = quebrar_linhas(linha.valor, interno - largura_celulas(prefixo))
                    internas.append(f"{_accent(prefixo.rstrip())} {pedacos[0]}")
                    internas.extend(" " * largura_celulas(prefixo) + p for p in pedacos[1:])
                else:
                    internas.append(_rotulo_accent(linha.rotulo))
                    internas.extend("  " + p for p in quebrar_linhas(linha.valor, interno - 2))
            elif _eh_url(linha.texto):
                internas.append(ui.UrlInteira(linha.texto))
            else:
                internas.extend(quebrar_linhas(linha.texto, interno))
    if internas:
        ui.emitir_caixa_com_links("COMMENT", internas)


def _mostrar_detalhes(detalhes: Any) -> None:
    """Relatório completo organizado em painéis (tags por assunto, capas...)."""
    arquivo = ui.painel("INSPETOR DE ÁUDIO")
    for chave, valor in detalhes["tecnico"].items():
        arquivo.kv(chave, valor)
    arquivo.kv("Campos de tag", len(detalhes["tags"]))
    arquivo.emit(lead=True)
    links: list = []
    for titulo, itens in detalhes["grupos"]:
        if titulo.startswith("🔗"):
            links.extend(itens)
            _mostrar_links(links)
            links = []
            continue
        # O COMMENT sai do grupo (OUTRAS TAGS) e ganha painel próprio
        # destrinchado logo depois dele, na mesma posição do relatório.
        comentarios = [valor for rotulo, valor in itens if inspect_data.eh_comentario(rotulo)]
        itens = [(rotulo, valor) for rotulo, valor in itens if not inspect_data.eh_comentario(rotulo)]
        titulo_limpo = (
            titulo.split(" ", 1)[-1]
            if titulo[:1] not in ("ABCDEFGHIJKLMNOPQRSTUVWXYZÁÉÍÓÚÂÊÔÃÕÇ")
            else titulo
        )
        if comentarios and titulo_limpo.startswith("OUTRAS TAGS"):
            titulo_limpo = f"OUTRAS TAGS ({len(itens)})"
        grupo = ui.painel(titulo_limpo)
        for rotulo, valor in itens:
            if _eh_url(valor):
                links.append((rotulo, valor))
            else:
                grupo.kv(str(rotulo), valor)
        if grupo:
            grupo.emit(lead=False)
        for comentario in comentarios:
            if _eh_url(str(comentario).strip()):
                # COMMENT que é só uma URL: continua indo para o painel
                # LINKS, como antes do destrinchamento (clicável com cor
                # e inteira copiável sem cor).
                links.append(("COMMENT", str(comentario).strip()))
            else:
                _mostrar_comment(comentario)
    if links:
        _mostrar_links(links)
    if not detalhes["tags"]:
        ui.painel("TAGS").detail("(nenhuma tag encontrada no arquivo)").emit(lead=False)
    _mostrar_capas(detalhes["capas"])
    _mostrar_letras(detalhes["letras"])
    _mostrar_diagnostico(detalhes["problemas"])
    _mostrar_sentinela(detalhes["caminho"])
    if "integridade" in detalhes:
        _mostrar_ffmpeg(detalhes)


def _json_autenticidade(genuinidade: Any) -> Any:
    if not genuinidade:
        return None
    chaves = ("disponivel", "motivo", "cor", "mensagem", "corte_hz", "nyquist_hz")
    saida = {k: genuinidade[k] for k in chaves if k in genuinidade}
    if "proporcao" in genuinidade:
        saida["proporcao"] = float(genuinidade["proporcao"])
    if "veredito" in genuinidade:
        saida["veredito"] = genuinidade["veredito"]
    return saida


def _imprimir_json(dados: Any) -> None:
    # print() direto: a saída tem de ser só o JSON, mesmo com --quiet
    print(json.dumps(dados, ensure_ascii=False, indent=2, default=str), flush=True)


def _analisar_arquivo(
    caminho: Any, completo: Any, espectro: Any, falar: bool = True, ffmpeg_location: str = ""
) -> Any:
    """(detalhes, genuinidade) de um arquivo; levanta se ele é ilegível.

    falar=False: sem mensagens de andamento (para a saída `--json` ficar limpa).
    """
    detalhes = inspect_data.ler_arquivo(caminho)
    if completo:
        if falar:
            ui.step("Decodificando o áudio e medindo o volume (ffmpeg)...")
        try:
            inspect_data.completar(detalhes, ffmpeg_location)
        except Exception as exc:  # noqa: BLE001 -- --completo é opcional
            # ffmpeg presente mas falhando de forma inesperada degrada
            # como ffmpeg ausente (ok=None), sem derrubar o relatório.
            logger.debug("--completo falhou", exc_info=True)
            detalhes["integridade"] = {
                "ok": None,
                "mensagem": f"análise opcional do ffmpeg falhou: {exc}",
            }
            detalhes["volume"] = None
    genuinidade = None
    if espectro:
        if falar:
            ui.step("Analisando o espectro de áudio (pode levar alguns segundos)...")
        genuinidade = _checar_genuinidade(
            caminho, detalhes.get("_sample_rate"), detalhes.get("_duracao_s"), ffmpeg_location
        )
    return detalhes, genuinidade


async def _analisar_arquivo_async(
    caminho: Any, completo: Any, espectro: Any, falar: bool = True, ffmpeg_location: str = ""
) -> Any:
    """``_analisar_arquivo`` sem bloquear o laço (vigia de demora livre).

    Leitura, decodificação do ``--completo`` (ffmpeg) e espectro
    rodam no executor de scan; os passos de tela ficam no laço, na
    mesma ordem de antes. Síncrono no laço, o ``--completo`` travava
    a tarefa do vigia e a espera ficava muda (devin-ai #158).
    """
    from tidal_dl.auxiliares import executores

    detalhes = await executores.rodar("scan", inspect_data.ler_arquivo, caminho)
    if completo:
        if falar:
            ui.step("Decodificando o áudio e medindo o volume (ffmpeg)...")
        try:
            await executores.rodar("scan", inspect_data.completar, detalhes, ffmpeg_location)
        except Exception as exc:  # noqa: BLE001 -- --completo é opcional
            logger.debug("--completo falhou", exc_info=True)
            detalhes["integridade"] = {
                "ok": None,
                "mensagem": f"análise opcional do ffmpeg falhou: {exc}",
            }
            detalhes["volume"] = None
    genuinidade = None
    if espectro:
        if falar:
            ui.step("Analisando o espectro de áudio (pode levar alguns segundos)...")
        genuinidade = await executores.rodar(
            "scan",
            _checar_genuinidade,
            caminho,
            detalhes.get("_sample_rate"),
            detalhes.get("_duracao_s"),
            ffmpeg_location,
        )
    return detalhes, genuinidade


# --------------------------------------------------------------------------
# Compatibilidade: linha-resumo histórica do tidal (inspect_audio)
# --------------------------------------------------------------------------
_PROBLEMAS_TEXTO = {
    "no_cover": "sem capa embutida",
    "no_lyrics": "sem letra",
    "no_track_id": "sem ID do serviço (TIDALTRACKID/QOBUZTRACKID)",
}


def _problemas_texto(detalhes: dict) -> list:
    """Diagnóstico como lista de textos (formato histórico de `inspect_audio`)."""
    textos = [_PROBLEMAS_TEXTO.get(p["codigo"], p["rotulo"].lower()) for p in detalhes["problemas"]]
    caminho = detalhes["caminho"]
    if caminho.lower().endswith(".flac") and not detalhes.get("_bits"):
        textos.append("FLAC sem profundidade de bits legível")
    return textos


def inspect_audio(path: str) -> dict:
    """Dados técnicos + tags (núcleo) + capa + letra de UM arquivo.

    Formato histórico do tidal (chaves em inglês, `problemas` como textos),
    agora sobre o `inspect_data.ler_arquivo` completo; o relatório em
    painéis/JSON do arquivo usa os `detalhes` inteiros. Um parse só:
    a sessão entrega tags e o objeto mutagen p/ o ler_arquivo (antes
    eram read_audio_info + ler_arquivo + ler_tags = 3 parses).
    """
    from tidal_dl.tags.sessao import abrir_audio

    result: dict[str, Any] = {
        "path": path,
        "artist": "",
        "title": "",
        "album": "",
        "has_lyrics": False,
        "format": os.path.splitext(path)[1].lower().lstrip("."),
        "size": os.path.getsize(path) if os.path.isfile(path) else 0,
    }
    try:
        aberto = abrir_audio(path)
    except Exception:
        aberto = None
    if aberto is not None:
        result["artist"] = aberto.primeiro("ARTIST")
        result["title"] = aberto.primeiro("TITLE")
        result["album"] = aberto.primeiro("ALBUM")
        result["has_lyrics"] = bool(aberto.primeiro("LYRICS", "UNSYNCEDLYRICS", "LYRICS_TTML"))
    try:
        detalhes = inspect_data.ler_arquivo(path, audio=aberto.audio if aberto else None)
    except Exception as exc:  # noqa: BLE001 -- linha de erro, não exceção
        result["error"] = str(exc)
        return result
    campos = detalhes["campos"]
    result["artist"] = campos.get("artista", "") or result["artist"]
    result["title"] = campos.get("titulo", "") or result["title"]
    result["album"] = campos.get("album", "") or result["album"]
    result["codec"] = detalhes["tecnico"].get("Codec", "")
    result["sample_rate"] = detalhes.get("_sample_rate")
    result["bit_depth"] = detalhes.get("_bits")
    result["bitrate"] = detalhes.get("_bitrate")
    result["duration"] = detalhes.get("_duracao_s")
    if aberto is not None:
        result["tags"] = {k: list(v) for k, v in sorted(aberto.tags.items())}
    else:
        result["tags"] = {k: v.split(" / ") for k, v in sorted(detalhes["tags"].items())}
    result["has_lyrics"] = bool(detalhes["letras"].get("alguma", detalhes["letras"]["embutida"]))
    result["cover_bytes"] = sum(c["bytes"] for c in detalhes["capas"])
    result["problemas"] = _problemas_texto(detalhes)
    result["problemas_codigos"] = [p["codigo"] for p in detalhes["problemas"]]
    return result


def _primeiro(tags: dict, chave: str) -> str:
    valores = tags.get(chave) or []
    return str(valores[0]) if valores else ""


def _qualidade(row: dict) -> str:
    if row.get("bit_depth") and row.get("sample_rate"):
        return f"{row['bit_depth']}bit/{row['sample_rate'] / 1000:g}kHz"
    if row.get("bit_depth"):
        return f"{row['bit_depth']}bit"
    if row.get("bitrate"):
        return f"{int(row['bitrate']) // 1000}kbps"
    return "?"


def _auditar_pasta(_root: str, rows: list) -> list:
    """Confere nome da pasta, sentinela e COMMENT contra o áudio real."""
    achados: list = []
    por_pasta: dict = {}
    for row in rows:
        por_pasta.setdefault(os.path.dirname(os.path.abspath(row["path"])), []).append(row)
    for pasta, faixas in sorted(por_pasta.items()):
        problemas: list = []
        payload = sentinel.read_sentinel(pasta)
        if payload is None:
            problemas.append("sem sentinela (.streamrip.json)")
        else:
            problemas += sentinel.validate_folder(pasta, payload)
            qualidade = sentinel.extrair_qualidade(payload)
            profundidade = qualidade.get("bit_depth")
            reais = {int(r["bit_depth"]) for r in faixas if r.get("bit_depth")}
            if profundidade and reais and int(profundidade) not in reais:
                problemas.append(f"sentinela diz {profundidade}bit, áudio tem {sorted(reais)}bit")
        nome = os.path.basename(pasta)
        m = re.search(r"\[(FLAC|MP3|AAC|ATMOS)(?: (\d+))?\]$", nome)
        if m and m.group(2):
            reais = {int(r["bit_depth"]) for r in faixas if r.get("bit_depth")}
            if reais and int(m.group(2)) not in reais:
                problemas.append(f"pasta diz [{m.group(1)} {m.group(2)}], áudio tem {sorted(reais)}bit")
        for row in faixas:
            comentario = _primeiro(row.get("tags") or {}, "COMMENT")
            m = re.search(r"Qualidade: .*?(\d+)-bit", comentario)
            if m and row.get("bit_depth") and int(m.group(1)) != row["bit_depth"]:
                problemas.append(
                    f"{os.path.basename(row['path'])}: COMMENT diz {m.group(1)}-bit, "
                    f"áudio tem {row['bit_depth']}bit"
                )
        achados.append({"folder": pasta, "problemas": problemas})
    return achados


def _inspecionar_pasta(
    pasta: Any,
    completo: Any,
    json_saida: Any,
    auditar: bool = False,
    limit: int = 0,
    ffmpeg_location: str = "",
) -> int:
    """`inspect PASTA --resumo`: uma entrada por faixa e os totais da pasta.

    Com `completo`, decodifica cada faixa (integridade via ffmpeg; volume e
    espectro são só do arquivo único, como no qobuz). Com `auditar`, confere
    pasta/sentinela/COMMENT contra o áudio. JSON: objeto com
    pasta/totais/arquivos/auditoria (antes era lista solta; ver CHANGELOG).
    """
    arquivos = inspect_data.listar_audios(pasta)
    if limit and limit > 0:
        arquivos = arquivos[:limit]

    def _linha(caminho: str) -> dict:
        try:
            row = inspect_audio(caminho)
        except Exception as exc:  # noqa: BLE001 -- um arquivo ruim não derruba
            row = {"path": caminho, "error": str(exc)}
        if completo and not row.get("error"):
            try:
                row["integridade"] = inspect_data.verificar_integridade(
                    caminho, ffmpeg_location=ffmpeg_location
                )
            except Exception as exc:  # noqa: BLE001 -- opcional não derruba
                # Uma faixa com ffmpeg falhando não derruba o resumo da
                # pasta nem marca o áudio como corrompido (ok=None).
                logger.debug("integridade falhou em %s", caminho, exc_info=True)
                row["integridade"] = {
                    "ok": None,
                    "mensagem": f"análise opcional do ffmpeg falhou: {exc}",
                }
        return row

    # Paralelismo limitado (ordem preservada): parse é I/O+CPU leve;
    # com ffmpeg decodificando, menos workers p/ não saturar o aparelho.
    if len(arquivos) > 1:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=min(2 if completo else 4, len(arquivos))) as pool:
            from tidal_dl.auxiliares.executores import isolada

            rows = list(pool.map(isolada(_linha), arquivos))
    else:
        rows = [_linha(caminho) for caminho in arquivos]

    auditoria = _auditar_pasta(pasta, rows) if auditar else None
    legiveis = [r for r in rows if not r.get("error")]
    problemas = Counter(c for r in legiveis for c in r.get("problemas_codigos", []))
    formatos = Counter(f"{r.get('codec') or r.get('format', '')} {_qualidade(r)}".strip() for r in legiveis)
    corrompidos = [r for r in rows if (r.get("integridade") or {}).get("ok") is False]
    # ok=None: ffmpeg ausente/falhando -- não verificada, nunca "íntegra"
    # nem corrompida; o resumo precisa dizer isso (não só o JSON).
    nao_verificados = [r for r in rows if completo and (r.get("integridade") or {}).get("ok") is None]
    totais: dict = {
        "arquivos": len(arquivos),
        "legiveis": len(legiveis),
        "ilegiveis": len(rows) - len(legiveis),
        "duracao_s": round(sum(float(r.get("duration") or 0) for r in legiveis)),
        "tamanho_bytes": sum(int(r.get("size") or 0) for r in rows),
        "formatos": dict(formatos),
        "problemas": dict(problemas),
    }
    if completo:
        totais["corrompidos"] = len(corrompidos)
        totais["integridade_nao_verificada"] = len(nao_verificados)

    erros = any(r.get("error") for r in rows) or bool(corrompidos)
    if auditoria and any(a["problemas"] for a in auditoria):
        erros = True

    if json_saida:
        _imprimir_json(
            {
                "pasta": os.path.abspath(pasta),
                "totais": totais,
                "arquivos": rows,
                "auditoria": auditoria,
            }
        )
        return 1 if erros else 0

    ap = ui.apresentacao()
    if not arquivos:
        ap.emitir(
            ap.painel(
                "RESUMO DA PASTA",
                pares=[
                    ("Pasta", os.path.abspath(pasta)),
                    ("Arquivos de áudio", 0),
                ],
                linhas=["Nenhum arquivo de áudio encontrado nesta pasta."],
            )
        )
        return 0
    blocos: list = [
        ap.painel(
            "RESUMO DA PASTA",
            pares=[
                ("Pasta", os.path.abspath(pasta)),
                ("Arquivos de áudio", len(arquivos)),
            ],
        )
    ]
    itens = []
    for indice, row in enumerate(rows, start=1):
        name = f"{row.get('artist') or '?'} - {row.get('title') or os.path.basename(row['path'])}"
        if row.get("error"):
            itens.append(
                ui.BlocoItem(
                    name,
                    status="erro",
                    indice=(indice, len(rows)),
                    detalhes=[("Erro", row["error"]), ("Arquivo", row["path"])],
                )
            )
            continue
        lyric = "letra" if row.get("has_lyrics") else "sem letra"
        capa = "capa" if row.get("cover_bytes") else "sem capa"
        detalhes: list = [
            ("Formato", f"{row.get('codec') or row['format']} {_qualidade(row)} · {lyric} · {capa}"),
            ("Arquivo", os.path.basename(row["path"])),
        ]
        integridade = row.get("integridade") or {}
        status = "inalterado"
        if integridade.get("ok") is False:
            status = "erro"
            detalhes.append(
                (
                    "Integridade",
                    f"CORROMPIDO: {str(integridade.get('mensagem'))[:120]}",
                )
            )
        elif completo and integridade.get("ok") is None:
            status = "atencao"
            detalhes.append(
                (
                    "Integridade",
                    f"NÃO VERIFICADA: {str(integridade.get('mensagem'))[:120]}",
                )
            )
        problemas_faixa = row.get("problemas") or []
        if problemas_faixa and status == "inalterado":
            status = "atencao"
        for problema in problemas_faixa:
            detalhes.append(("Atenção", problema))
        itens.append(
            ui.BlocoItem(
                name,
                status=status,
                indice=(indice, len(rows)),
                detalhes=detalhes,
            )
        )
    blocos.append(ap.blocos_itens(itens))
    pares_totais: list = [
        ("Faixas lidas", f"{len(legiveis)} de {len(arquivos)}"),
        ("Duração total", inspect_data.formatar_duracao(totais["duracao_s"])),
        ("Tamanho total", human_size(totais["tamanho_bytes"])),
        *((formato, f"{qtd} faixa(s)") for formato, qtd in formatos.most_common()),
    ]
    if completo:
        pares_totais.append(("Áudio corrompido", len(corrompidos)))
        pares_totais.append(("Integridade não verificada", len(nao_verificados)))
    linhas_totais = [] if problemas else ["Nenhum problema encontrado nas tags desta pasta."]
    blocos.append(ap.painel("TOTAIS", pares=pares_totais, linhas=linhas_totais))
    if problemas:
        blocos.append(
            ap.painel(
                "O QUE FALTA CORRIGIR",
                pares=[
                    (inspect_data.ISSUES[codigo][0], f"{qtd} faixa(s)")
                    for codigo, qtd in problemas.most_common()
                ],
            )
        )
    if auditoria is not None:
        blocos.append(ap.titulo_secao("AUDITORIA DA PASTA"))
        blocos.append(
            ap.blocos_itens(
                ui.BlocoItem(
                    item["folder"],
                    status="atencao" if item["problemas"] else "alterado",
                    detalhes=[("Problema", problema) for problema in item["problemas"]]
                    or [("Resultado", "consistente")],
                )
                for item in auditoria
            )
        )
    ap.emitir(*blocos)
    return 1 if erros else 0


# --------------------------------------------------------------------------
# --abrir: link gravado no arquivo
# --------------------------------------------------------------------------
def abrir_url(url: str) -> bool:
    """Abre a URL no app/navegador; no a-Shell delega ao comando nativo `open`."""
    import shlex
    import webbrowser

    plataforma: str = sys.platform
    try:
        if plataforma == "ios":
            return os.system(f"open {shlex.quote(url)}") == 0
        return bool(webbrowser.open(url))
    except Exception:  # noqa: BLE001 -- sem navegador/app: o chamador avisa
        return False


def abrir_link_do_arquivo(caminho: str, destino: str, abridor: Any = None) -> int:
    """`inspect ARQUIVO --abrir DESTINO`: abre o link gravado no arquivo."""
    if not os.path.isfile(caminho):
        ui.error("--abrir precisa de um ARQUIVO: tidal-dl inspect ARQUIVO --abrir tidal")
        return 1
    try:
        campos = inspect_data.ler_arquivo(caminho)["campos"]
    except Exception as e:  # noqa: BLE001 -- arquivo ilegível: avisa e sai
        ui.error(f"Não foi possível ler esse arquivo: {e}")
        return 1
    url = inspect_data.link_do_arquivo(campos, destino)
    if not url:
        ui.warn(f"Sem o link '{destino}'. Rode `tidal-dl tags` nele p/ derivar as link tags.")
        return 1
    rotulo = {
        "tidal": "Faixa no Tidal",
        "album": "Álbum no Tidal",
        "artista": "Artista no Tidal",
        "qobuz": "Faixa no Qobuz",
        "apple": "Faixa na Apple Music",
        "apple-album": "Álbum na Apple Music",
    }.get(destino, "Link")
    if (abridor or abrir_url)(url):
        ui.info("Link aberto.")
        ui.painel_links([(rotulo, url)])
        return 0
    ui.error("Link não abriu. Abra manualmente:")
    # Erro sai mesmo com --quiet (como o ui.error); sem OSC 8 a URL
    # sai inteira fora da caixa, copiável: é o caminho manual que resta.
    ui.painel_links([(rotulo, url)], sempre=True)
    return 1


# --------------------------------------------------------------------------
# --comparar: Tidal (com login) + simulação do `tags` numa cópia
# --------------------------------------------------------------------------
# Campos que o download grava a partir da API e que dá para conferir sem
# stream (COMMENT/letra/ReplayGain dependem da entrega; ficam fora).
_CAMPOS_COMPARAVEIS = (
    "TITLE",
    "TITLESORT",
    "ARTIST",
    "ALBUMARTIST",
    "ALBUM",
    "ALBUMSORT",
    "TRACKNUMBER",
    "TRACKTOTAL",
    "DISCNUMBER",
    "DISCTOTAL",
    "DATE",
    "ISRC",
    "BARCODE",
    "COPYRIGHT",
    "LABEL",
    "BPM",
    "TIDALTRACKID",
    "TIDALALBUMID",
)


def _normalizar_comparacao(valor: Any) -> str:
    texto = str(valor or "").strip()
    if texto.isdigit():
        return str(int(texto))
    return texto


async def _comparar_com_api(api: Any, caminho: str) -> dict:
    """Tags locais x o que o download gravaria hoje (build_tags da API)."""
    from ultra_core.tags import ler_tags

    from tidal_dl.api.models import Stream
    from tidal_dl.auxiliares import executores
    from tidal_dl.tags.metadata import build_tags, total_do_disco, vocabulario_tidal

    locais = await executores.rodar("scan", ler_tags, caminho, vocabulario_tidal())
    track_id = _primeiro(locais, "TIDALTRACKID")
    if not track_id:
        return {"disponivel": False, "motivo": "arquivo sem TIDALTRACKID"}
    track = await api.get_track(track_id)
    album_id = _primeiro(locais, "TIDALALBUMID") or getattr(getattr(track, "album", None), "id", None)
    album = await api.get_album(album_id)
    # TRACKTOTAL esperado é por disco, como o download grava hoje:
    # multi-disco precisa da lista completa do álbum; sem ela o campo
    # sai do esperado e não é comparado (não inventar total).
    faixas = []
    if int(getattr(album, "number_of_volumes", 1) or 1) > 1:
        try:
            faixas = await api.get_album_tracks(album_id)
        except Exception:
            faixas = []
    esperado = build_tags(
        track,
        album,
        Stream(track_id=int(track.id), quality="", codec="flac", urls=[]),
        total_tracks=total_do_disco(track, album, faixas),
    )
    iguais: list = []
    diferentes: list = []
    for campo in _CAMPOS_COMPARAVEIS:
        if campo not in esperado:
            continue
        local = " | ".join(locais.get(campo) or [])
        if _normalizar_comparacao(local) == _normalizar_comparacao(esperado[campo]):
            iguais.append(campo)
        else:
            diferentes.append({"campo": campo, "local": local or "(ausente)", "tidal": esperado[campo]})
    return {
        "disponivel": True,
        "track_id": str(track_id),
        "iguais": iguais,
        "diferentes": diferentes,
    }


async def comparar_com_tidal(caminho: Any, api: Any = None, como_json: bool = False) -> int:
    """`inspect ARQUIVO --comparar`: o que mudaria neste arquivo (só simula).

    Duas camadas, como o qobuz (que simula o `tags` dele, o qual consulta a
    API): 1) com login (`api`) e TIDALTRACKID, confere as tags locais
    contra o que o download gravaria hoje a partir da API; 2) sempre,
    simula o `tags` offline numa cópia temporária -- a biblioteca não é
    tocada. Sem login/ID, a camada 1 avisa o motivo e a 2 roda igual
    (o `tags` do tidal é offline; forçar login seria divergência pior).
    """
    import shutil
    import tempfile

    from tidal_dl.tags.tags_cmd import EXTENSOES, processar_arquivo

    if not os.path.isfile(caminho):
        ui.error("--comparar precisa de um ARQUIVO de áudio (não de uma pasta).")
        return 1
    if os.path.splitext(caminho)[1].lower() not in EXTENSOES:
        ui.error("--comparar: só FLAC, MP3 e M4A (os que o `tags` corrige).")
        return 1

    comparacao: Optional[dict] = None
    if api is not None:
        try:
            comparacao = await _comparar_com_api(api, caminho)
        except Exception as exc:  # noqa: BLE001 -- rede/auth não derruba a simulação
            comparacao = {"disponivel": False, "motivo": f"API do Tidal: {exc}"}
    else:
        comparacao = {
            "disponivel": False,
            "motivo": "sem login (rode `tidal-dl login` para conferir contra o Tidal)",
        }

    with tempfile.TemporaryDirectory(prefix="tdl_inspect_") as pasta:
        copia = os.path.join(pasta, os.path.basename(caminho))
        await asyncio.to_thread(shutil.copy2, caminho, copia)
        resultado = await asyncio.to_thread(processar_arquivo, copia, dry_run=True)
    mudancas = list(resultado.mudancas)
    diffs = list(resultado.diffs)

    if como_json:
        _imprimir_json(
            {
                "arquivo": os.path.abspath(caminho),
                "tidal": comparacao,
                "mudancas_tags": mudancas,
            }
        )
        return 0

    painel = ui.painel("COMPARAÇÃO COM O TIDAL")
    if comparacao and comparacao.get("disponivel"):
        painel.kv("Faixa (ID)", comparacao["track_id"])
        painel.ok(f"{len(comparacao['iguais'])} campo(s) iguais ao Tidal.")
        for dif in comparacao["diferentes"]:
            painel.warn(f"{dif['campo']}: local {dif['local']!r} x Tidal {dif['tidal']!r}")
        if not comparacao["diferentes"]:
            painel.ok("Nenhuma diferença de tags contra o Tidal.")
    else:
        painel.warn(f"Comparação com o Tidal indisponível: {(comparacao or {}).get('motivo', 'sem login')}.")
    painel.emit(lead=True)

    ap = ui.apresentacao()
    if diffs:
        ap.emitir(
            ap.bloco_item(
                ui.BlocoItem(
                    "SIMULAÇÃO DO `tags` (nada será gravado)",
                    status="alterado",
                    detalhes=[("Resultado", f"o `tags` mudaria {len(diffs)} campo(s)")],
                    diffs=diffs,
                )
            )
        )
    else:
        ap.emitir(ap.conclusao("SIMULAÇÃO DO `tags`: não mudaria nada, já normalizado."))
    return 0


# --------------------------------------------------------------------------
# Despacho do comando
# --------------------------------------------------------------------------
async def cmd_inspect(args: Any, *, directory: str, api: Any = None, ffmpeg_location: str = "") -> int:
    """Ponto de entrada do `tidal-dl inspect` (ver docstring do módulo)."""
    alvo_bruto = getattr(args, "caminho", None) or getattr(args, "DIR", None)
    alvo_base = alvo_bruto or directory
    if not alvo_base:
        alvo_base = await _executores.rodar("scan", _detectar_pasta_padrao)
    alvo = os.path.expanduser(alvo_base)
    como_json = bool(getattr(args, "json", False))
    completo = bool(getattr(args, "completo", False))
    espectro = not bool(getattr(args, "sem_espectro", False))
    auditar = bool(getattr(args, "auditar", False))
    resumo = bool(getattr(args, "resumo", False))
    limit = int(getattr(args, "limit", None) or 0)
    ffmpeg_location = ffmpeg_location or str(getattr(args, "ffmpeg_location", "") or "")

    abrir = getattr(args, "abrir", None)
    if abrir:
        return abrir_link_do_arquivo(alvo, str(abrir))

    if bool(getattr(args, "comparar", False)):
        return await comparar_com_tidal(alvo, api=api, como_json=como_json)

    if os.path.isfile(alvo):
        caminho = alvo
    elif os.path.isdir(alvo):
        if resumo or como_json or auditar or limit > 0:
            # Pasta (listar/ler/decodificar cada faixa) fora do laço:
            # pool.map síncrono também travava o vigia de demora.
            from tidal_dl.auxiliares import executores

            return await executores.rodar(
                "scan", _inspecionar_pasta, alvo, completo, como_json, auditar, limit, ffmpeg_location
            )
        if Application is None or not _terminal_interativo():
            # Script/cron/sem prompt_toolkit: resumo com aviso, sem travar.
            ui.warn("Sem terminal interativo: resumo da pasta (--resumo silencia).")
            from tidal_dl.auxiliares import executores

            return await executores.rodar(
                "scan", _inspecionar_pasta, alvo, completo, como_json, auditar, limit, ffmpeg_location
            )
        caminho = await _navegar_arquivos(alvo)
        if not caminho:
            ui.skip("Nenhum arquivo escolhido.")
            return 0
    else:
        ui.error(f"Arquivo ou pasta não encontrado: {alvo}")
        return 1

    if not como_json:
        ui.step(f"Lendo tags de {os.path.basename(caminho)}...")
    try:
        detalhes, genuinidade = await _analisar_arquivo_async(
            caminho, completo, espectro, falar=not como_json, ffmpeg_location=ffmpeg_location
        )
    except Exception as e:  # noqa: BLE001 -- arquivo ilegível: avisa e sai
        ui.error(f"Não foi possível ler esse arquivo: {e}")
        return 1

    if como_json:
        from tidal_dl.auxiliares import executores

        saida = await executores.rodar("scan", inspect_audio, caminho)
        saida.update(inspect_data.para_json(detalhes))
        saida["problemas_texto"] = _problemas_texto(detalhes)
        if espectro:
            saida["autenticidade"] = _json_autenticidade(genuinidade)
        _imprimir_json(saida)
        return 0

    _mostrar_detalhes(detalhes)
    _mostrar_autenticidade(caminho, genuinidade)
    return 0
