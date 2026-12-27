"""Definição dos argumentos de linha de comando (argparse).

Mesma organização do commands.py do qobuz-dl-ultra: uma função por
subcomando e um ``build_parser()`` que monta tudo. Argumentos de download
têm ``default=None`` de propósito: só o que o usuário digitar sobrepõe o
config.ini (ver ``TidalDLSettings.apply_args``).

Ajuda: ``tidal-dl --help`` é a home completa (a mesma de rodar sem
argumentos) e
``tidal-dl <comando> --help`` é o painel de ajuda do comando
(``render_ajuda_comando``), com opções agrupadas do parser real -- o
mesmo desenho do qobuz, sem texto de ajuda duplicado à mão.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from typing import NoReturn

from tidal_dl import __version__
from tidal_dl.configuracao.constants import QUALITY_LABELS

LIBRARY_ACTIONS = [
    "status",
    "missing",
    "list",
    "history",
    "review",
    "reconcile",
    "reset-stuck",
    "unmark",
]
SEARCH_TYPES = ["album", "track", "artist", "playlist"]


class CustomHelpFormatter(argparse.RawTextHelpFormatter):
    """Largura do texto de ajuda acompanha o terminal (iPhone em pé x iPad)."""

    def __init__(self, prog, indent_increment=2, max_help_position=50, width=None):
        try:
            term_width = shutil.get_terminal_size((100, 24)).columns
        except Exception:
            term_width = 100
        max_pos = min(max_help_position, max(24, int(term_width * 0.4)))
        super().__init__(prog, indent_increment, max_pos, term_width)


class ColoredArgumentParser(argparse.ArgumentParser):
    """Parser cuja ajuda sai nos painéis do ultra-core (home/help).

    Erro de uso no desenho único: usage curto, mensagem em pt-BR com o
    rótulo/comando em accent e a lista de comandos quebrada em linhas
    legíveis (nada da lista de 560 colunas do argparse cru).
    """

    def __init__(self, *args, **kwargs):
        kwargs["formatter_class"] = CustomHelpFormatter
        kwargs.setdefault("add_help", False)
        super().__init__(*args, **kwargs)
        self._eh_raiz = False
        self._nome_comando = ""
        self.add_argument(
            "-h",
            "--help",
            action="help",
            help="mostra a ajuda geral (ou de um comando)",
        )

    def error(self, message: str) -> NoReturn:  # noqa: D102 -- argparse chama e sai 2
        # No Atalho o resultado é só texto puro: uso errado sem caixa.
        mod = sys.modules.get("tidal_dl.auxiliares.atalho")
        if mod is not None and mod.coletando():
            uso = self.format_usage().strip()
            for prefixo in ("usage: ", "Uso: "):
                if uso.startswith(prefixo):
                    uso = uso[len(prefixo) :]
                    break
            sys.stderr.write(f"Uso: {uso}\n{_traduzir_erro(message)}\n")
            raise SystemExit(2)
        from tidal_dl import ui

        ap = ui.apresentacao()
        uso = self.format_usage().strip()
        for prefixo in ("usage: ", "Uso: "):
            if uso.startswith(prefixo):
                uso = uso[len(prefixo) :]
                break
        # Usage curto da raiz, igual ao qobuz; subcomando mantém o seu.
        if self._eh_raiz:
            uso = "tidal-dl [FLAGS] COMANDO [ARGUMENTOS]..."
        texto = _traduzir_erro(message)
        blocos: list = [
            ap.pares([("Uso", uso)]),
            ap.conclusao(texto, status="erro"),
        ]
        if self._eh_raiz and "comando" in message or "invalid choice" in message:
            comandos = _nomes_comandos(self)
            if comandos:
                blocos.append(ap.titulo_secao("Comandos"))
                blocos.append(ap.texto(", ".join(comandos), recuo=1))
                blocos.append(
                    ap.comando_sugerido(
                        "tidal-dl <comando> -h",
                        rotulo="Ajuda de um comando",
                    )
                )
        sys.stderr.write(ap.juntar(*blocos) + "\n")
        raise SystemExit(2)

    def print_help(self, file=None):
        destino = file or sys.stdout
        if self._nome_comando:
            destino.write(self._ajuda_comando() + "\n")
            return
        if self._eh_raiz:
            # --help da raiz mostra a mesma tela inicial informativa da
            # invocação sem argumentos.
            from tidal_dl.auxiliares.utils import get_config_paths
            from tidal_dl.configuracao.settings import TidalDLSettings
            from tidal_dl.ui import welcome

            paths = get_config_paths()
            try:
                settings = TidalDLSettings.from_config(paths["config_file"], persistir=False)
            except Exception:
                settings = TidalDLSettings()
            if settings.accent_color:
                from tidal_dl import ui

                ui.configure(accent=settings.accent_color)
            welcome.print_welcome(self, paths, settings)
            return
        destino.write(self.format_help())

    def _ajuda_comando(self) -> str:
        from ultra_core.ui import render_ajuda_comando

        from tidal_dl import ui
        from tidal_dl.ui import welcome

        uso = self.format_usage().strip()
        for prefixo in ("usage: ", "Uso: "):
            if uso.startswith(prefixo):
                uso = uso[len(prefixo) :]
                break
        grupos = []
        for grupo in self._action_groups:
            itens = []
            for acao in grupo._group_actions:
                if acao.help is argparse.SUPPRESS:
                    continue
                if acao.option_strings:
                    rotulo = ", ".join(acao.option_strings)
                    if acao.metavar:
                        rotulo += f" {acao.metavar}"
                    elif acao.nargs not in (0, None):
                        rotulo += f" {str(acao.dest).upper()}"
                else:
                    rotulo = str(acao.metavar or acao.dest)
                # %% é o escape do % literal p/ o argparse (3.14+ valida o
                # help); o painel próprio exibe um % só.
                ajuda = (acao.help or "").replace("%(prog)s", "tidal-dl").replace("%%", "%")
                itens.append((rotulo, ajuda))
            if itens:
                titulo = {
                    "positional arguments": "Argumentos",
                    "options": "Opções",
                    "optional arguments": "Opções",
                }.get(grupo.title or "", (grupo.title or "Opções").capitalize())
                grupos.append((titulo, itens))
        grupos += list(getattr(self, "paineis_extras", ()))
        _uso, exemplo = welcome.COMMAND_USAGE.get(self._nome_comando, ("", ""))
        return render_ajuda_comando(
            "tidal-dl",
            uso,
            self.description or "",
            grupos,
            exemplo=exemplo,
            terminal=ui.padrao,
        )


def _nomes_comandos(parser) -> list:
    """Nomes primários dos subcomandos, na ordem da home."""
    for acao in parser._actions:
        if isinstance(acao, argparse._SubParsersAction):
            return [escolha.dest for escolha in acao._choices_actions]
    return []


def _traduzir_erro(message: str) -> str:
    """Mensagem do argparse em pt-BR, sem a lista gigante de escolhas."""
    import re

    texto = str(message)
    m = re.match(
        r"argument \S+: invalid choice: ('[^']*') \(choose from .*\)$",
        texto,
        re.DOTALL,
    )
    if m:
        return f"comando inválido: {m.group(1)}"
    m = re.match(r"unrecognized arguments: (.+)$", texto, re.DOTALL)
    if m:
        return f"argumentos não reconhecidos: {m.group(1).strip()}"
    m = re.match(r"the following arguments are required: (.+)$", texto, re.DOTALL)
    if m:
        return f"faltam argumentos obrigatórios: {m.group(1).strip()}"
    m = re.match(r"argument (\S+): expected one argument$", texto)
    if m:
        return f"a opção {m.group(1)} precisa de um valor"
    m = re.match(r"argument (\S+): invalid (\w+) value: ('[^']*')$", texto)
    if m:
        return f"valor inválido para {m.group(1)}: {m.group(3)}"
    m = re.match(
        r"argument (\S+): invalid choice: ('[^']*') \(choose from ([^)]*)\)$",
        texto,
        re.DOTALL,
    )
    if m:
        return f"valor inválido para {m.group(1)}: {m.group(2)} (escolha entre {m.group(3)})"
    return texto


# Chaves dos padrões de nome (-ff, -tf): painel próprio no fim da ajuda
# dos comandos que baixam, igual ao qobuz-dl-ultra.
CHAVES_PASTA = (
    "release_type, album_artist, album_title, album_title_base, year, "
    "format, bit_depth, sampling_rate, quality_tag, quality, album_id, "
    "label, copyright, upc, barcode, release_date, media_type, "
    "album_version, disc_count, track_count, explicit"
)
CHAVES_FAIXA = (
    "track_number, disc_number, track_title, track_title_base, "
    "track_artist, album_artist, album_title, album_title_base, "
    "track_id, isrc, year, release_date, explicit"
)
PAINEL_CHAVES = (
    "Chaves de formato",
    [
        ("Pasta (-ff)", CHAVES_PASTA),
        ("Faixa (-tf, --multiple-disc-track-format)", CHAVES_FAIXA),
        ("Playlist (playlist_folder)", "playlist_title, playlist_id, creator"),
    ],
)

# Valores do --ui: densidade (padrão único com o qobuz) + os antigos de
# layout do seletor, aceitos e mapeados p/ --layout sem quebrar scripts.
UI_DENSIDADES = ("auto", "compact", "comfortable")
UI_LAYOUTS_ANTIGOS = ("cartao", "compacto", "tabela")
LAYOUTS_SELETOR = ("auto", "cartao", "compacto", "tabela")


def normalizar_ui(valor, layout=None):
    """``--ui``/``--layout`` -> ``(densidade, layout)``.

    ``--ui compact|comfortable|auto`` é densidade (igual ao qobuz);
    ``--ui cartao|compacto|tabela`` (valor antigo daqui) vira o layout do
    seletor, como se fosse ``--layout``. ``--layout`` explícito manda.
    """
    densidade = None
    if valor in UI_LAYOUTS_ANTIGOS:
        layout = layout or valor
    elif valor:
        densidade = valor
    return densidade, layout


def _add_ui_args(parser, suppress=False):
    """``--ui`` (densidade) + ``--layout`` (seletor), globais e por comando."""
    padrao = argparse.SUPPRESS if suppress else None
    parser.add_argument(
        "--ui",
        dest="ui",
        default=padrao,
        choices=[*UI_DENSIDADES, *UI_LAYOUTS_ANTIGOS],
        help="densidade visual: auto detecta a largura; compact usa "
        "cartões para celular/iPad; comfortable privilegia detalhes "
        "(cartao|compacto|tabela, valores antigos, viram --layout)",
    )
    parser.add_argument(
        "--layout",
        "--interactive-layout",
        dest="interactive_layout",
        default=padrao,
        choices=list(LAYOUTS_SELETOR),
        help="layout do seletor interativo (interactive_layout no config.ini)",
    )


def _quality_help() -> str:
    return "qualidade: " + "; ".join(f"{k}={v}" for k, v in QUALITY_LABELS.items())


# Os 24 toggles --no-*-tag + --no-link-tags, com os textos do qobuz.
# Gênero/compositor/regente/conjunto/obra/créditos: o modelo da API v1
# usado aqui não captura esses dados (metadata.py), então hoje o toggle
# só garante que nada seja gravado se o dado um dia existir -- igual ao
# qobuz quando o álbum não traz o campo.
_TOGGLES_TAG_AJUDA = (
    ("--no-album-artist-tag", "não adiciona a tag do artista do álbum"),
    ("--no-album-title-tag", "não adiciona a tag de título do álbum"),
    ("--no-track-artist-tag", "não adiciona a tag do artista da faixa"),
    ("--no-track-title-tag", "não adiciona a tag de título da faixa"),
    ("--no-release-date-tag", "não adiciona a tag da data de lançamento"),
    ("--no-media-type-tag", "não adiciona a tag do tipo de mídia (media type)"),
    ("--no-genre-tag", "não adiciona a tag do gênero"),
    ("--no-replaygain-tag", "não adiciona tags de ReplayGain nos arquivos de áudio"),
    ("--no-album-url-tag", "não adiciona a tag TIDAL_ALBUM_URL nos arquivos de áudio"),
    ("--no-track-number-tag", "não adiciona o número da faixa"),
    ("--no-track-total-tag", "não adiciona o total de faixas"),
    ("--no-disc-number-tag", "não adiciona o número do disco"),
    ("--no-disc-total-tag", "não adiciona o total de discos"),
    ("--no-composer-tag", "não adiciona a tag do compositor"),
    ("--no-conductor-tag", "não adiciona a tag do regente (música clássica)"),
    ("--no-ensemble-tag", "não adiciona a tag do conjunto/orquestra/coro (música clássica)"),
    ("--no-work-tag", "não adiciona a tag da obra (música clássica)"),
    ("--no-credits-tag", "não adiciona as tags de créditos (produtor, mixagem, letrista...)"),
    ("--no-release-type-tag", "não adiciona a tag RELEASETYPE (album, single, ep, compilation, live)"),
    ("--no-link-tags", "não grava os links do Tidal em tags próprias (TIDAL_*_URL), só no COMMENT"),
    ("--no-explicit-tag", "não adiciona a tag de conteúdo explícito"),
    ("--no-copyright-tag", "não adiciona a tag de copyright"),
    ("--no-label-tag", "não adiciona a tag da gravadora/selo"),
    ("--no-upc-tag", "não adiciona a tag do UPC/código de barras"),
    ("--no-isrc-tag", "não adiciona a tag do ISRC"),
)


def _data_de_lancamento(texto: str) -> str:
    """``type=`` de --since/--before: valida na hora (YYYY ou YYYY-MM-DD)."""
    from tidal_dl.ui.selecao import normalizar_data

    try:
        normalizar_data(texto)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None
    return texto


def _numero_lucky(texto: str) -> int:
    """``type=`` do ``lucky -n``: pelo menos 1 (0 saía 0 sem baixar).

    Acima do teto de 100 o core limita com aviso; aqui só o inválido
    é recusado na hora, com código de saída 2 do argparse.
    """
    try:
        numero = int(texto)
    except ValueError:
        raise argparse.ArgumentTypeError(f"-n precisa ser um número inteiro (recebido: {texto!r})") from None
    if numero < 1:
        raise argparse.ArgumentTypeError(f"-n precisa ser pelo menos 1 (recebido: {numero})")
    return numero


def _inteiro_na_faixa(nome: str, minimo: int):
    """``type=`` de limite inteiro: recusa abaixo do mínimo na hora.

    0/negativo em --limit/--every/--max-depth não pode virar "sem
    limite"/"usa o padrão" em silêncio; é erro do parser (código 2),
    como o ``lucky -n``.
    """

    def converter(texto: str) -> int:
        try:
            numero = int(texto)
        except ValueError:
            raise argparse.ArgumentTypeError(
                f"{nome} precisa ser um número inteiro (recebido: {texto!r})"
            ) from None
        if numero < minimo:
            raise argparse.ArgumentTypeError(f"{nome} precisa ser pelo menos {minimo} (recebido: {numero})")
        return numero

    return converter


def _limiar_fuzzy(texto: str) -> float:
    """``type=`` do ``scan --fuzzy-threshold``: número entre 0 e 1."""
    try:
        numero = float(texto)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"--fuzzy-threshold precisa ser um número (recebido: {texto!r})"
        ) from None
    if not 0.0 <= numero <= 1.0:
        raise argparse.ArgumentTypeError(f"--fuzzy-threshold precisa ficar entre 0 e 1 (recebido: {numero})")
    return numero


def _provedor_de_letra(texto: str) -> tuple[str, ...]:
    """``type=`` do --provedor: valida os nomes na hora, com os válidos."""
    from tidal_dl.letras.lyrics import normalizar_provedores_tidal

    try:
        return normalizar_provedores_tidal(texto)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _add_provedor_arg(p) -> None:  # parser ou grupo de argumentos
    """--provedor NOME[,NOME]: restringe a busca de letras (lyrics e downloads)."""
    p.add_argument(
        "--provedor",
        "--lyrics-provider",
        dest="lyrics_providers",
        action="extend",
        type=_provedor_de_letra,
        metavar="NOME",
        default=argparse.SUPPRESS,
        help="busca letras só nesta fonte: tidal, lrcred, betterlyrics, "
        "binilyrics, musixmatch, unison, lyricsplus, simpmusic, lrclib, "
        "kugou ou megalobiz (vários: separe por vírgula ou repita a opção; "
        "a ordem da cascata não muda). Sem a opção, usa todas. Também lê "
        "lyrics_providers do config.ini",
    )


def _add_traducao_automatica_arg(p) -> None:  # parser ou grupo de argumentos
    """--lyrics-auto-translation/--no-lyrics-auto-translation (par).

    Mesmo desenho do qobuz-dl-ultra: a positiva liga na sessão e a
    negativa desliga na sessão mesmo com ``true`` no config.ini
    (nenhuma linha vai ao Google). Se as duas vierem juntas, a
    negativa vence (``apply_args``/``_settings_efetivo``).
    """
    p.add_argument(
        "--lyrics-auto-translation",
        dest="lyrics_auto_translation",
        action="store_true",
        default=False,
        help="tradução automática opt-in via Google Tradutor web não oficial: "
        "as linhas da letra são enviadas ao Google, e ela só entra quando "
        "nenhuma fonte traz tradução humana (ou lyrics_auto_translation = true "
        "no config.ini; padrão: desligada)",
    )
    p.add_argument(
        "--no-lyrics-auto-translation",
        dest="no_lyrics_auto_translation",
        action="store_true",
        default=argparse.SUPPRESS,
        help="desliga a tradução automática só nesta sessão, mesmo com "
        "lyrics_auto_translation = true no config.ini (nenhuma linha é "
        "enviada ao Google)",
    )


def _add_only_synced_lyrics_args(p) -> None:  # parser ou grupo de argumentos
    """--only-synced-lyrics/--no-only-synced-lyrics: padrão ligado.

    Mesmo desenho do qobuz-dl-ultra: a positiva liga na sessão mesmo
    com ``false`` no config.ini; a negativa desliga na sessão e a
    letra plana volta a ser aceita. Se as duas vierem juntas, a
    negativa vence.
    """
    p.add_argument(
        "--only-synced-lyrics",
        dest="only_synced_lyrics",
        action="store_true",
        default=False,
        help="só grava letra sincronizada, descartando a plana "
        "(já é o padrão: only_synced_lyrics = true; false no config.ini aceita a plana)",
    )
    p.add_argument(
        "--no-only-synced-lyrics",
        dest="no_only_synced_lyrics",
        action="store_true",
        default=argparse.SUPPRESS,
        help="desliga only_synced_lyrics só nesta sessão (o padrão é "
        "ligado): a letra plana volta a ser aceita nesta rodada",
    )


def _add_lyrics_format_args(p) -> None:  # parser ou grupo de argumentos
    """Formato/local da letra (desenho aprovado) + legado --lyrics-ttml."""
    p.add_argument(
        "--lyrics-format",
        dest="lyrics_format",
        choices=("lrc", "ttml", "ambos"),
        default=None,
        metavar="{lrc,ttml,ambos}",
        help="formato da letra: lrc (principal intercalada, padrão), ttml ou ambos "
        "(ou lyrics_format no config.ini)",
    )
    p.add_argument(
        "--lyrics-location",
        dest="lyrics_location",
        choices=("embutida", "arquivo", "ambos"),
        default=None,
        metavar="{embutida,arquivo,ambos}",
        help="onde gravar a letra: embutida (padrão), arquivo (.lrc/.ttml ao lado) "
        "ou ambos (ou lyrics_location no config.ini)",
    )
    p.add_argument(
        "--lyrics-ttml",
        dest="lyrics_ttml",
        action="store_true",
        default=False,
        help="legado: equivale a --lyrics-format ambos --lyrics-location ambos "
        "(TTML opcional, sem deslocar a principal LRC)",
    )


def _add_lyrics_word_sync_arg(p) -> None:
    p.add_argument(
        "--lyrics-word-sync",
        dest="lyrics_word_sync",
        action="store_true",
        default=False,
        help="grava letras sincronizadas por palavra (LRC estendido) quando a "
        "fonte oferece; independente de formato/local; a maioria dos players só lê por linha",
    )


def _add_ffmpeg_location_arg(p) -> None:  # parser ou grupo de argumentos
    """--ffmpeg-location PASTA_OU_ARQUIVO, estilo yt-dlp."""
    p.add_argument(
        "--ffmpeg-location",
        dest="ffmpeg_location",
        metavar="PASTA_OU_ARQUIVO",
        default=None,
        help="pasta que contém o ffmpeg ou o arquivo do binário "
        "(expande ~, %%VAR%% e $VAR; ffprobe é procurado ao lado). "
        "Sem a opção vale ffmpeg_location do config.ini, "
        "TIDAL_DL_FFMPEG_LOCATION ou o PATH/$APPDIR/bin",
    )


def add_common_arg(p: argparse.ArgumentParser, *, so_videos: bool = True) -> None:
    """Opções compartilhadas por todo comando que baixa, agrupadas por
    assunto na ajuda (mesmos grupos do qobuz-dl-ultra).

    ``so_videos=False`` esconde o ``--so-videos``: o sync-favorites
    marca o álbum completo no catálogo quando o download volta sucesso,
    e só clipes baixados não são álbum de áudio completo -- as próximas
    sincronizações pulariam as músicas para sempre.
    """
    p.paineis_extras = [PAINEL_CHAVES]  # type: ignore[attr-defined]
    qualidade = p.add_argument_group("qualidade e execução")
    qualidade.add_argument(
        "-q", "--quality", metavar="N", type=int, choices=range(5), default=None, help=_quality_help()
    )
    qualidade.add_argument(
        "--video-quality",
        choices=["low", "medium", "high", "LOW", "MEDIUM", "HIGH"],
        default=None,
        help="qualidade de vídeo (padrão: high)",
    )
    qualidade.add_argument(
        "--no-fallback",
        action="store_true",
        default=False,
        help="falha em vez de baixar em qualidade menor quando a pedida não existir",
    )
    qualidade.add_argument(
        "--remux",
        choices=["auto", "python", "ffmpeg", "none"],
        default=None,
        help="como converter o DASH em FLAC (auto = Python puro, ffmpeg como plano B); vídeo TS sempre vira MP4",
    )
    _add_ffmpeg_location_arg(qualidade)
    qualidade.add_argument("--no-db", action="store_true", default=False, help="ignora o banco de dedup")
    qualidade.add_argument(
        "--no-progress",
        action="store_true",
        default=False,
        help="sem barra de progresso (útil em logs/cron; o mesmo que progress_bar = false)",
    )
    qualidade.add_argument(
        "--progress-json",
        action="store_true",
        default=False,
        help="progresso em JSON (uma linha por evento, com ts, p/ scripts)",
    )
    pastas = p.add_argument_group("pastas e nomes")
    pastas.add_argument("-d", "--directory", metavar="PASTA", default=None, help="pasta de downloads")
    pastas.add_argument(
        "--video-directory",
        metavar="PASTA",
        default=None,
        help="pasta de downloads de vídeo (padrão: TIDAL Vídeos, ao lado de --directory)",
    )
    pastas.add_argument(
        "-ff",
        "--folder-format",
        metavar="FORMATO",
        default=None,
        help="formato do nome da pasta (chaves no fim desta ajuda)",
    )
    pastas.add_argument(
        "-tf",
        "--track-format",
        metavar="FORMATO",
        default=None,
        help="formato do nome da faixa (chaves no fim desta ajuda)",
    )
    pastas.add_argument(
        "--no-sentinel", action="store_true", default=False, help="não grava .streamrip.json nas pastas"
    )
    pastas.add_argument(
        "-fbff",
        "--fallback-folder-format",
        metavar="PADRÃO",
        default=None,
        help="padrão alternativo (fallback) para pastas quando o formato principal falhar",
    )
    selecao = p.add_argument_group("opções de seleção")
    selecao.add_argument(
        "--albums-only",
        action="store_true",
        default=False,
        help="não baixa singles, EPs ou lançamentos de vários artistas (VA)",
    )
    if so_videos:
        selecao.add_argument(
            "--so-videos",
            dest="so_videos",
            action="store_true",
            default=False,
            help="baixa só os vídeos do álbum/playlist/artista e ignora as músicas",
        )
    selecao.add_argument(
        "--sem-videos",
        dest="sem_videos",
        action="store_true",
        default=False,
        help="ignora os vídeos do álbum/playlist/artista e baixa só as músicas",
    )
    selecao.add_argument(
        "--abrir-pasta",
        dest="abrir_pasta",
        action="store_true",
        default=False,
        help="abre a pasta de destino efetiva no gerenciador de arquivos ao terminar",
    )
    selecao.add_argument(
        "--notificar",
        dest="notificar",
        action="store_true",
        default=False,
        help="notificação do sistema ao fim do download (opt-in; ou notificar = true no config.ini)",
    )
    selecao.add_argument(
        "--no-m3u", action="store_true", default=False, help="não cria arquivos .m3u8 ao baixar playlists"
    )
    selecao.add_argument(
        "-s",
        "--smart-discography",
        action="store_true",
        default=False,
        help="tenta filtrar álbuns de spam/tributos ao buscar a discografia de um artista",
    )
    selecao.add_argument(
        "--playlist-as-albums",
        action="store_true",
        default=False,
        help="baixa itens de playlist usando a estrutura de pastas do álbum de origem",
    )
    selecao.add_argument(
        "--filter-label",
        metavar="GRAVADORA",
        default=None,
        help="baixa só lançamentos desta gravadora (nome; o Tidal não expõe ID de gravadora)",
    )
    discos = p.add_argument_group("opções para múltiplos discos")
    discos.add_argument(
        "--multiple-disc-prefix",
        default=None,
        metavar="PREFIXO",
        help="prefixo da subpasta de disco (padrão: CD, ou multiple_disc_prefix do config.ini)",
    )
    discos.add_argument(
        "--multiple-disc-one-dir",
        action="store_true",
        default=False,
        help="armazena todos os discos no mesmo diretório base",
    )
    discos.add_argument(
        "--multiple-disc-track-format",
        default=None,
        metavar="FORMATO",
        help="formato da faixa para lançamentos com múltiplos discos (vale com --multiple-disc-one-dir)",
    )
    discos.add_argument(
        "--continuous-track-numbers",
        dest="continuous_track_numbers",
        action="store_true",
        default=False,
        help="grava o número da faixa seguido em álbuns com vários discos "
        "(1 a 11, em vez de reiniciar em cada disco); DISCNUMBER/DISCTOTAL "
        "continuam gravados (ou continuous_track_numbers = true no config.ini)",
    )
    letras = p.add_argument_group("letras e capa")
    letras.add_argument("--no-lyrics", action="store_true", default=False, help="não busca letras")
    letras.add_argument(
        "--no-lyrics-fallback",
        action="store_true",
        default=False,
        help="não completa letras faltantes no Tidal usando Musixmatch/LRCLIB",
    )
    _add_only_synced_lyrics_args(letras)
    letras.add_argument(
        "--no-lrc-files",
        action="store_true",
        default=False,
        help="não salva letras sincronizadas em arquivos .lrc externos",
    )
    letras.add_argument(
        "--no-embed-lyrics",
        action="store_true",
        default=False,
        help="não embute letras nas tags do arquivo de áudio (salva apenas em arquivo .lrc/.ttml)",
    )
    _add_lyrics_format_args(letras)
    _add_provedor_arg(letras)
    _add_lyrics_word_sync_arg(letras)
    _add_traducao_automatica_arg(letras)
    letras.add_argument(
        "-e", "--embed-art", action="store_true", default=False, help="embute a capa no arquivo de áudio"
    )
    letras.add_argument(
        "--no-embed-art",
        dest="no_embed_art",
        action="store_true",
        default=argparse.SUPPRESS,
        help="não embute a capa nesta sessão, mesmo com embed_art = true "
        "no config.ini (o cover.jpg da pasta continua)",
    )
    letras.add_argument(
        "--embedded-art-size",
        metavar="TAMANHO",
        default=None,
        help="tamanho da arte embutida: pixels (ex.: 640, 1280), max ou org "
        "(padrão: org, ou embedded_art_size do config.ini)",
    )
    letras.add_argument(
        "--saved-art-size",
        metavar="TAMANHO",
        default=None,
        help="tamanho da capa salva no diretório: pixels, max ou org "
        "(padrão: org, ou saved_art_size do config.ini)",
    )
    letras.add_argument(
        "--no-cover",
        action="store_true",
        default=False,
        help="não salva o cover.jpg na pasta (embutir é o embed_art/-e)",
    )
    # Capa Apple + arquivos auxiliares + MusicBrainz: mesmas flags do
    # qobuz-dl-ultra (lotes 4/5 da paridade).
    letras.add_argument(
        "--og-cover",
        action="store_true",
        default=False,
        help="busca a capa Apple HQ com prova de identidade; sem correspondência, a do Tidal no tamanho configurado (embedded/saved_art_size)",
    )
    letras.add_argument(
        "--no-og-cover",
        dest="no_og_cover",
        action="store_true",
        default=argparse.SUPPRESS,
        help="só capa do Tidal nesta sessão, mesmo com og_cover = true no config.ini (não consulta a Apple)",
    )
    letras.add_argument(
        "--animated-cover",
        dest="animated_cover",
        action="store_true",
        default=False,
        help="baixa a capa animada do álbum (canvas.mp4, uma vez por álbum, "
        "ao lado das músicas; ou animated_cover = true no config.ini; "
        "padrão: desligada)",
    )
    letras.add_argument(
        "--no-credits",
        action="store_true",
        default=False,
        help="desativa a geração do arquivo Tracklist.txt (Créditos e Notas do Álbum)",
    )
    letras.add_argument(
        "--with-credits",
        action="store_true",
        default=False,
        help="força a geração do arquivo Tracklist.txt (sobrescreve o config.ini)",
    )
    letras.add_argument(
        "--musicbrainz",
        action="store_true",
        default=False,
        help="grava os IDs do MusicBrainz (faixa, álbum, artista) quando título, "
        "versão, álbum e artista conferem; adiciona cerca de 1 s por faixa",
    )
    rede = p.add_argument_group("opções de download paralelo")
    rede.add_argument(
        "--max-workers",
        "--concurrency",
        dest="max_workers",
        type=int,
        metavar="N",
        default=None,
        help="downloads paralelos (padrão: 3; 1 = sequencial; também lê max_workers do config.ini)",
    )
    rede.add_argument(
        "--delay",
        type=float,
        metavar="SEGUNDOS",
        default=None,
        help="pausa entre faixas (força modo sequencial: Safety Delay)",
    )
    tags = p.add_argument_group("opções de tags")
    for flag, ajuda in _TOGGLES_TAG_AJUDA:
        tags.add_argument(flag, action="store_true", default=False, help=ajuda)
    tags.add_argument(
        "--multi-tags",
        dest="multi_value_tags",
        action="store_true",
        default=False,
        help="grava artistas como tags múltiplas de verdade: ARTIST/ALBUMARTIST "
        "(e os *SORT) com um valor por artista, em vez de um "
        "texto único com vírgula (sobrescreve config.ini)",
    )
    tags.add_argument(
        "--no-multi-tags",
        action="store_true",
        default=False,
        help="desativa temporariamente as tags múltiplas (sobrescreve config.ini)",
    )
    # Engine/rede (mesmas flags do qobuz, adaptadas ao DASH/BTS).
    qualidade.add_argument(
        "--verify-download",
        dest="verify_after_download",
        action="store_true",
        default=False,
        help="decodifica cada faixa com ffmpeg logo após o download para detectar corrupção real no áudio",
    )
    qualidade.add_argument(
        "--check-storage",
        dest="check_storage",
        action="store_true",
        default=None,
        help="verifica o espaço livre antes de iniciar cada álbum (padrão)",
    )
    qualidade.add_argument(
        "--no-check-storage",
        dest="check_storage",
        action="store_false",
        default=None,
        help="desativa a verificação automática de espaço livre antes do álbum",
    )
    qualidade.add_argument(
        "--limit-rate",
        dest="limit_rate",
        metavar="TAXA",
        default=None,
        help="limita a velocidade total de download (ex.: 500k, 2M, "
        "1.5MiB/s; número sozinho = bytes por segundo; 0 desliga). "
        "Também limit_rate no config.ini ou TIDAL_DL_LIMIT_RATE",
    )
    rede.add_argument(
        "--segment-workers",
        type=int,
        metavar="N",
        default=None,
        help="segmentos DASH baixados em paralelo por faixa (0 = automático pelo orçamento de conexões)",
    )
    rede.add_argument(
        "--download-parts",
        type=int,
        metavar="N",
        default=None,
        help="conexões por arquivo de áudio inteiro BTS (1 a 4; "
        "padrão: 1). No DASH quem manda é --segment-workers. "
        "Se o servidor não aceitar Range, volta para uma conexão",
    )
    rede.add_argument(
        "--no-pipeline",
        dest="no_pipeline",
        action="store_true",
        default=False,
        help="desliga o pipeline de download (por padrão, com "
        "--max-workers > 1, a vaga de rede é liberada assim "
        "que o arquivo baixa e tags/letras/verificação rodam "
        "em paralelo com os próximos downloads)",
    )
    rede.add_argument(
        "--adaptive-workers",
        dest="adaptive_workers",
        action="store_true",
        default=False,
        help="ajusta o número de downloads simultâneos: corta pela "
        "metade quando há falha de rede e sobe 1 a cada 4 "
        "downloads bons (nunca passa de --max-workers)",
    )
    # Hooks pós-download (--events, --on-complete, --webhook...), iguais ao qobuz.
    from tidal_dl.auxiliares.hooks import adicionar_args as _adicionar_args_hooks

    _adicionar_args_hooks(p)

    # Modo Atalho do iOS (a-Shell "Execute Long Command"): --atalho.
    from tidal_dl.auxiliares.atalho import adicionar_args as _adicionar_args_atalho

    _adicionar_args_atalho(p)


def login_args(sub):
    p = sub.add_parser(
        "login",
        usage="tidal-dl login [--navegador | --device | --qr]",
        help="entra na sua conta Tidal",
        description="Sem flag, deslogado, mostra o menu: navegador com servidor "
        "local (Lossless/Hi-Res conforme o plano) ou QR code/dispositivo "
        "(AAC 320 kbps). Vale no perfil padrão e em qualquer --perfil.",
    )
    grupo = p.add_mutually_exclusive_group()
    grupo.add_argument(
        "--navegador",
        action="store_true",
        default=False,
        help="login pelo navegador com servidor local (Lossless/Hi-Res)",
    )
    grupo.add_argument(
        "--device",
        action="store_true",
        default=False,
        help="login por código de dispositivo (AAC apenas)",
    )
    grupo.add_argument(
        "--qr",
        action="store_true",
        default=False,
        help="login por QR code/dispositivo (AAC apenas; mesmo que --device)",
    )
    return p


def logout_args(sub):
    return sub.add_parser("logout", help="apaga o token salvo neste aparelho")


def user_args(sub):
    # Mesmos apelidos do qobuz-dl-ultra: auth/account/profile/me/info
    # mostram a conta; entrar é `login`, sair é `logout`.
    p = sub.add_parser(
        "user",
        aliases=["me", "auth", "account", "profile", "info"],
        usage="tidal-dl user [--json]",
        help="mostra conta, país e assinatura",
    )
    p.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="saída em JSON (conta e assinatura como a API devolve)",
    )
    return p


def dl_args(sub):
    p = sub.add_parser(
        "dl",
        usage="tidal-dl dl [opções] ITEM [ITEM...]",
        help="baixa por URL ou arquivo .txt",
        description="Baixa álbuns, faixas, playlists, mixes, artistas e vídeos musicais a partir de URLs "
        "do Tidal (ou de um .txt com uma URL por linha).",
    )
    p.add_argument(
        "SOURCE",
        metavar="URL_OU_ARQUIVO",
        nargs="+",
        help="URL(s) do Tidal ou caminho de um .txt; @fila esvazia a fila única "
        "compartilhada (Tidal e Qobuz, delegando os do outro programa; "
        "python3 -m tidal_dl.fila adicionar LINK)",
    )
    p.add_argument(
        "--api-v2-download",
        action="store_true",
        default=False,
        help="experimental: usa o manifesto v2 para uma única faixa (exige acesso THIRD_PARTY); "
        "o padrão continua usando v1",
    )
    p.add_argument(
        "--eps", action="store_true", default=False, help="em URL de artista, inclui EPs e singles"
    )
    p.add_argument(
        "-b",
        "--blacklist",
        metavar="ARQUIVO",
        default=None,
        help="arquivo de texto com palavras-chave para ignorar (blacklist)",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="simula o que seria baixado sem baixar nem gravar nada "
        "(sem hooks/webhook/ntfy; com --tag-only, o --dry-run "
        "vence e nem as tags são gravadas)",
    )
    p.add_argument(
        "--since",
        metavar="DATA",
        type=_data_de_lancamento,
        default=None,
        help="baixa apenas lançamentos a partir desta data (YYYY-MM-DD ou YYYY)",
    )
    p.add_argument(
        "--before",
        metavar="DATA",
        type=_data_de_lancamento,
        default=None,
        help="baixa apenas lançamentos até esta data, inclusive (YYYY-MM-DD ou YYYY)",
    )
    p.add_argument(
        "--tag-only",
        action="store_true",
        default=False,
        help="reaplica as tags nos arquivos já baixados sem baixar novamente; "
        "pula ausentes (com --dry-run, nada é gravado)",
    )
    add_common_arg(p)
    return p


def search_args(sub):
    p = sub.add_parser(
        "search",
        usage="tidal-dl search [-t TIPO] [TERMO...]",
        help="busca por termo e deixa escolher os resultados (sem termo, abre o interativo)",
        description=(
            "Busca no índice do Tidal dentro do tipo escolhido (álbuns, faixas, artistas ou playlists) "
            "e abre a tabela. Sem TERMO, abre o modo interativo completo (escolhe tipo, busca ou "
            "favoritos), igual ao qobuz-dl-ultra. A busca não equivale à discografia completa de um "
            "artista; pagina até o limite configurado, com teto de 500 resultados."
        ),
    )
    p.add_argument("QUERY", nargs="*", help="termo de busca (omita para abrir o modo interativo completo)")
    p.add_argument("-t", "--type", choices=SEARCH_TYPES, default="album", help="tipo (padrão: album)")
    p.add_argument(
        "-l",
        "--limit",
        metavar="N",
        type=_inteiro_na_faixa("--limit", 1),
        default=None,
        help="limite de resultados da pesquisa (padrão: default_limit do config.ini; pagina de 100 em 100 até o limite, teto de 500)",
    )
    p.add_argument(
        "-sd",
        "--sort-date",
        dest="sort_date",
        action="store_true",
        default=False,
        help="ordena os resultados da busca por data de lançamento, do mais novo ao mais antigo",
    )
    p.add_argument(
        "-sq",
        "--skip-quality",
        dest="skip_quality",
        action="store_true",
        default=False,
        help="não pergunta a qualidade no fim da seleção: usa a de -q ou do "
        "config.ini (também interactive_skip_quality no config.ini)",
    )
    add_common_arg(p)
    return p


def interactive_args(sub):
    p = sub.add_parser(
        "interactive",
        aliases=["i", "fun"],
        usage="tidal-dl interactive",
        help="abre o modo interativo completo (atalhos: i, fun)",
        description="Escolhe o tipo de conteúdo, pesquisa ou explora favoritos e seleciona o que baixar.",
    )
    p.add_argument(
        "-l",
        "--limit",
        metavar="N",
        type=_inteiro_na_faixa("--limit", 1),
        default=None,
        help="limite de resultados por pesquisa (padrão: default_limit do config.ini)",
    )
    p.add_argument(
        "-sd",
        "--sort-date",
        dest="sort_date",
        action="store_true",
        default=False,
        help="ordena resultados por data de lançamento, do mais novo ao mais antigo",
    )
    p.add_argument(
        "-sq",
        "--skip-quality",
        dest="skip_quality",
        action="store_true",
        default=False,
        help="não pergunta a qualidade ao final da seleção",
    )
    add_common_arg(p)
    return p


def lucky_args(sub):
    p = sub.add_parser(
        "lucky",
        usage="tidal-dl lucky [-t TIPO] [-n N] TERMO...",
        help="baixa direto o(s) primeiro(s) resultado(s)",
    )
    p.add_argument("QUERY", nargs="+")
    p.add_argument("-t", "--type", choices=["album", "track", "artist", "playlist"], default="album")
    p.add_argument(
        "-n",
        "--number",
        type=_numero_lucky,
        default=1,
        help="quantos resultados baixar (padrão 1; mínimo 1, teto de 100)",
    )
    add_common_arg(p)
    return p


def sync_favorites_args(sub):
    p = sub.add_parser(
        "sync-favorites",
        aliases=["sf"],
        usage="tidal-dl sync-favorites [opções]",
        help="sincroniza favoritos da conta com o catálogo local",
        description="Compara seus álbuns favoritos com o catálogo local (library.db): mostra "
        "novos/removidos e, opcionalmente, baixa o que falta. Na primeira vez rode "
        "`tidal-dl scan` antes, para marcar o que você já tem.",
    )
    p.add_argument(
        "--download-new",
        action="store_true",
        default=False,
        help="baixa os favoritados desde a última sincronização",
    )
    p.add_argument(
        "--download-missing",
        action="store_true",
        default=False,
        help="baixa TODOS os favoritos ainda não completos no disco",
    )
    p.add_argument(
        "--limit",
        type=_inteiro_na_faixa("--limit", 1),
        metavar="N",
        default=None,
        help="máximo de álbuns por execução",
    )
    p.add_argument(
        "--every",
        type=_inteiro_na_faixa("--every", 1),
        metavar="MIN",
        default=None,
        help="repete a cada MIN minutos (modo contínuo)",
    )
    p.add_argument("--dry-run", action="store_true", default=False, help="só mostra o diff")
    p.add_argument("--yes", "-y", action="store_true", default=False, help="não pede confirmação")
    # Sem --so-videos: sucesso só com clipes marcaria o álbum completo
    # no catálogo e as músicas nunca seriam baixadas depois.
    add_common_arg(p, so_videos=False)
    return p


def retry_args(sub):
    """Define o subcomando 'retry': fila única e, sem falho, sentinela.

    `tidal-dl retry [--atalho]` baixa de novo só o que faltou/falhou
    na fila única compartilhada (mesma do `udl retry`; `retry N` só o
    N-ésimo falho, `--simular` só lista). Sem falho na fila e sem
    --atalho/--simular, mantém o comportamento antigo: repete as
    faixas pendentes dos álbuns já baixados (sentinela
    .streamrip.json) na PASTA dada ou na de downloads do config.ini.
    `retry PASTA` (não numérica) é sempre a sentinela."""
    p = sub.add_parser(
        "retry",
        usage="tidal-dl retry [N|PASTA] [--atalho] [--simular]",
        description=(
            "Baixa de novo só o que faltou/falhou: os itens falhos da fila "
            "única compartilhada (udl, Qobuz e Tidal), na ordem original, um "
            "por vez, delegando ao programa dono com o perfil gravado no item; "
            "as prontas são puladas, pendentes não são tocados, completou sai "
            "da fila e o que faltar de novo continua falho com o motivo. "
            "'retry N' tenta só o N-ésimo falho; '--simular' lista o que "
            "tentaria, sem baixar; '--atalho' é o Long Command do iOS (texto "
            "puro). Sem falho na fila (e sem --atalho/--simular) ou com PASTA, "
            "repete as faixas pendentes de álbuns já baixados pela sentinela "
            ".streamrip.json, como antes."
        ),
        help="baixa de novo só o que faltou/falhou na fila (sem falho: álbuns já baixados)",
    )
    p.add_argument(
        "DIR",
        nargs="?",
        default=None,
        metavar="N|PASTA",
        help=(
            "N = só o N-ésimo falho da fila; PASTA = álbuns já baixados "
            "(sentinela); sem nada: falhos da fila, ou a pasta de downloads"
        ),
    )
    p.add_argument(
        "--simular",
        action="store_true",
        default=False,
        help="lista os falhos que o retry tentaria, sem baixar nem mexer na fila",
    )
    p.add_argument(
        "--abrir-pasta",
        dest="abrir_pasta",
        action="store_true",
        default=False,
        help="abre a pasta de destino efetiva no gerenciador de arquivos ao terminar",
    )
    from tidal_dl.auxiliares.atalho import adicionar_args as _adicionar_args_atalho

    _adicionar_args_atalho(p)
    return p


def sync_playlist_args(sub):
    # Mesmas flags do qobuz-dl-ultra: URL + --yes, mais as comuns de
    # download (add_common_arg, como lá o sync-playlist também recebe).
    p = sub.add_parser(
        "sync-playlist",
        aliases=["sp"],
        usage="tidal-dl sync-playlist [opções] <URL>",
        help="sincroniza uma pasta local com uma playlist do Tidal",
        description="Sincroniza uma pasta local com uma playlist do Tidal. "
        "Baixa faixas ausentes e remove faixas que não estão mais "
        "na playlist (movidas para _removidas/, nada é apagado; "
        "arquivo sem tag TIDALTRACKID nunca é removido). A pasta "
        "é a mesma do `dl` de playlist (playlist_folder).",
    )
    p.add_argument("URL", help="URL da playlist do Tidal (ex. https://tidal.com/browse/playlist/UUID)")
    p.add_argument(
        "--yes",
        "-y",
        action="store_true",
        default=False,
        help="pula o aviso de confirmação antes de remover/baixar",
    )
    add_common_arg(p)
    return p


def import_playlist_args(sub):
    # Mesmas flags do qobuz-dl-ultra: fonte + --name/--auto (sem as
    # comuns de download, como lá). Divergência da plataforma: no
    # qobuz o menu também cria a playlist na conta; o cliente da API
    # do Tidal só lê playlists/favoritos, então aqui o destino é a
    # pasta local (ver core.import_playlist_from_url_or_file).
    p = sub.add_parser(
        "import-playlist",
        aliases=["ip"],
        usage="tidal-dl import-playlist [opções] <URL_OU_ARQUIVO>",
        help="importa playlist por link (ListenBrainz, Deezer, Tidal) ou arquivo (TXT, CSV, JSON)",
        description=(
            "Importa uma playlist de qualquer plataforma via link público ou arquivo "
            "exportado (TXT, CSV, JSON), casa as faixas no Tidal e baixa para a "
            "pasta da playlist (com .m3u8).\n\n"
            "Fontes suportadas:\n"
            "  Link ListenBrainz: listenbrainz.org/playlist/...\n"
            "  Link Deezer      : deezer.com/playlist/... (só playlist pública)\n"
            "  Link Tidal       : tidal.com/browse/playlist/... (lido pela API)\n"
            "  TXT : um 'Artista - Título' por linha\n"
            "  CSV : colunas 'artist,title' (Exportify/Soundiiz/TuneMyMusic)\n"
            "  JSON: Spotify (Exportify), ListenBrainz (playlist JSPF ou histórico "
            "de escutas), Last.fm e manifestos Ultra Playlist com ISRC\n\n"
            "Spotify, Apple Music, YouTube e Qobuz não abrem por link sem login: "
            "exporte a playlist para CSV/JSON (Exportify, Soundiiz, TuneMyMusic) "
            "e importe o arquivo. Criar a playlist na conta Tidal não está "
            "disponível: o cliente da API só lê playlists/favoritos."
        ),
    )
    p.add_argument(
        "SOURCE",
        metavar="URL_OU_ARQUIVO",
        help="link de playlist pública (ListenBrainz, Deezer, Tidal) "
        "ou caminho para arquivo exportado (.txt, .csv, .json).",
    )
    p.add_argument(
        "--name",
        "-n",
        metavar="NOME",
        type=str,
        default=None,
        help="nome da pasta local onde as faixas serão salvas (padrão: nome da playlist/arquivo)",
    )
    p.add_argument(
        "--auto",
        action="store_true",
        default=False,
        # %% escapa o % literal: o argparse do Python 3.14+ valida o
        # help no add_argument e rejeita "% d" como formato inválido.
        help="aceita automaticamente correspondências duvidosas (>=60%% de similaridade)",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help=(
            "consulta a origem e mostra quantas faixas têm correspondência, "
            "sem baixar áudio nem criar arquivos."
        ),
    )
    return p


def export_playlist_args(sub):
    p = sub.add_parser(
        "export-playlist",
        usage="tidal-dl export-playlist [opções] <URL_DA_PLAYLIST>",
        help="exporta playlist TIDAL para um manifesto portátil Ultra Playlist",
        description=(
            "Salva os metadados de uma playlist TIDAL em JSON compatível com "
            "qobuz-dl-ultra e tidal-dl-ultra. O arquivo pode ser importado "
            "em outro serviço sem carregar áudio ou credenciais."
        ),
    )
    p.add_argument(
        "URL",
        help="link da playlist TIDAL (ex.: https://tidal.com/browse/playlist/UUID)",
    )
    p.add_argument(
        "--output",
        "-o",
        required=True,
        metavar="ARQUIVO",
        help="caminho do manifesto JSON de saída",
    )
    p.add_argument(
        "--force",
        action="store_true",
        default=False,
        help="substitui o arquivo de saída se já existir",
    )
    return p


def scan_args(sub):
    p = sub.add_parser(
        "scan",
        aliases=["library-scan"],
        usage="tidal-dl scan [opções] [DIR]",
        help="reconcilia sua pasta de música com o catálogo",
        description="Casa cada álbum do disco com o catálogo (tag TIDALALBUMID, UPC, nome, fuzzy). "
        "Funciona offline.",
    )
    p.add_argument(
        "DIR",
        metavar="PASTA",
        nargs="?",
        default=None,
        help="pasta a varrer (padrão: diretório de downloads)",
    )
    p.add_argument("--dry-run", action="store_true", default=False, help="classifica sem gravar")
    p.add_argument("--no-sentinel", action="store_true", default=False, help="não grava .streamrip.json")
    p.add_argument(
        "--no-adopt",
        action="store_true",
        default=False,
        help="não adota pastas com tag de ID que não estão nos favoritos",
    )
    p.add_argument("--no-review", action="store_true", default=False, help="não pergunta sobre dúvidas")
    p.add_argument("--rescan", action="store_true", default=False, help="reexamina pastas com sentinela")
    p.add_argument(
        "--max-depth",
        type=_inteiro_na_faixa("--max-depth", 0),
        default=4,
        metavar="N",
        help="profundidade da varredura (0 = só a pasta dada; padrão: 4)",
    )
    p.add_argument("--fuzzy-threshold", type=_limiar_fuzzy, default=0.85, metavar="0-1")
    p.add_argument("--json", metavar="ARQUIVO", default=None, help="salva o relatório em JSON")
    return p


def library_args(sub):
    p = sub.add_parser(
        "library",
        aliases=["lib"],
        usage="tidal-dl library [ação]",
        help="status e manutenção do catálogo local",
        description="Ações: " + ", ".join(LIBRARY_ACTIONS),
    )
    p.add_argument("action", nargs="?", default="status", choices=LIBRARY_ACTIONS, metavar="ação")
    p.add_argument("TARGET", nargs="?", default=None, help="pasta (reconcile) ou ID do álbum (unmark)")
    p.add_argument("--limit", type=int, default=None, metavar="N")
    p.add_argument("--fix", action="store_true", default=False)
    p.add_argument("--dry-run", action="store_true", default=False)
    p.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="saída em JSON (inclui o relatório completo em review)",
    )
    p.add_argument(
        "--report",
        dest="report",
        nargs="?",
        const="relatorio_biblioteca.html",
        default=None,
        metavar="ARQUIVO",
        help="com review, grava HTML/CSV sem sobrescrever um arquivo existente",
    )
    p.add_argument(
        "--duplicates",
        action="store_true",
        default=False,
        help="com review, calcula duplicatas locais (pode demorar em bibliotecas grandes)",
    )
    p.add_argument(
        "--catalog",
        action="store_true",
        default=False,
        help="com review, compara sentinelas com o catálogo local sem gravar alterações",
    )
    return p


def doctor_args(sub):
    p = sub.add_parser(
        "doctor",
        aliases=["check"],
        usage="tidal-dl doctor [--fix] [--json] [--completo]",
        help="verifica a saúde da instalação e da biblioteca",
        description="Diagnostica ambiente, config, login, bancos, sentinelas e a "
        "lixeira do iOS, sem rede e sem nunca mostrar segredos. No iOS/a-Shell "
        "também varre a lixeira automática (1x/24h; --fix força). Somente "
        "leitura no resto, a não ser com --fix, que corrige só o seguro: "
        "chmod 600 no config.ini e no token e criar a pasta de downloads "
        "que falta.",
    )
    p.add_argument(
        "--fix",
        action="store_true",
        default=False,
        help="corrige o que é seguro (permissão do config/token, pasta de downloads, "
        "limpeza da lixeira do iOS sem throttle)",
    )
    p.add_argument("--json", action="store_true", default=False, help="saída em JSON")
    p.add_argument(
        "--completo",
        action="store_true",
        default=False,
        help="inclui sistema/dispositivo, pastas nativas, terminal (UTF-8/VT) e fila",
    )
    _add_ffmpeg_location_arg(p)
    return p


def stats_args(sub):
    p = sub.add_parser(
        "stats",
        usage="tidal-dl stats [--artistas] [--json]",
        help="estatísticas dos seus downloads",
        description="Mostra estatísticas detalhadas sobre sua biblioteca.",
    )
    p.add_argument(
        "--artistas",
        action="store_true",
        default=False,
        help="mostra a lista completa de todos os artistas únicos baixados",
    )
    p.add_argument("--json", action="store_true", default=False, help="saída em JSON")
    return p


def _add_retro_args(p) -> None:
    """Salvaguardas dos retroativos, iguais às do qobuz: workers/resume/undo."""
    p.add_argument(
        "--max-workers",
        "--concurrency",
        dest="max_workers",
        type=int,
        metavar="N",
        default=None,
        help="arquivos processados ao mesmo tempo (padrão: 3, ou "
        "max_workers do config.ini; máximo efetivo: 3)",
    )
    skip = p.add_mutually_exclusive_group()
    skip.add_argument(
        "--resume",
        action="store_true",
        default=False,
        help="continua uma execução interrompida (CTRL+C, queda de "
        "rede) e refaz os arquivos com falha: pula os já feitos",
    )
    skip.add_argument(
        "--incremental",
        action="store_true",
        default=False,
        help="só processa arquivos novos ou alterados desde a última "
        "execução nesta pasta (mais os com falha)",
    )
    p.add_argument(
        "--no-undo",
        dest="no_undo",
        action="store_true",
        default=False,
        help="não guarda o estado anterior; sem isso cada execução cria "
        "um registro para desfazer (são mantidas as 5 últimas)",
    )
    undo = p.add_mutually_exclusive_group()
    undo.add_argument(
        "--undo",
        nargs="?",
        const="last",
        metavar="ID",
        default=None,
        help="desfaz uma execução (a mais recente, ou a do ID dado; veja --undo-list) e não consulta o Tidal",
    )
    undo.add_argument(
        "--undo-list",
        dest="undo_list",
        action="store_true",
        default=False,
        help="lista as execuções que podem ser desfeitas",
    )
    p.add_argument(
        "--undo-force",
        dest="undo_force",
        action="store_true",
        default=False,
        help="com --undo: restaura mesmo arquivos alterados depois",
    )


def lyrics_args(sub):
    p = sub.add_parser(
        "lyrics",
        usage="tidal-dl lyrics [opções] [DIR]",
        help="preenche letras ausentes na biblioteca local",
        description="Varre FLAC/M4A/MP3 e busca a letra na mesma cascata do "
        "download: a do próprio Tidal primeiro (pelo TIDALTRACKID "
        "gravado, com login), depois as fontes do ultra-core, "
        "respeitando lyrics_providers e a tradução do config.ini "
        "e o --proxy. Sem login, roda a cascata sem o Tidal.",
    )
    p.add_argument(
        "DIR",
        metavar="PASTA",
        nargs="?",
        default=None,
        help="pasta a varrer (padrão: diretório de downloads)",
    )
    _add_provedor_arg(p)
    _add_traducao_automatica_arg(p)
    _add_only_synced_lyrics_args(p)
    _add_lyrics_format_args(p)
    _add_lyrics_word_sync_arg(p)
    p.add_argument("--force", action="store_true", default=False, help="substitui letras já existentes")
    p.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="SIMULA: consulta as fontes e mostra o que faria, sem "
        "gravar letra, .lrc/.ttml nem progresso (também vale p/ --undo)",
    )
    p.add_argument("--limit", type=int, default=None, metavar="N", help="limita a N arquivos")
    _add_retro_args(p)
    p.add_argument(
        "--refazer-pausas",
        dest="refazer_pausas",
        action="store_true",
        default=False,
        help="refaz as pausas ♪ ♪ ♪ das letras do Tidal já gravadas, "
        "pela regra atual (só marcadores explícitos com pausa de "
        "3 s ou mais). Só olha arquivos cuja letra já tem o "
        "símbolo e só regrava os que mudam; não insere nem troca "
        "nenhuma outra letra. Combine com --dry-run para ver antes",
    )
    p.add_argument(
        "--watch",
        dest="lyrics_watch",
        action="store_true",
        default=False,
        help="fica observando a PASTA e injeta letras nos arquivos de áudio novos "
        "que aparecerem; é o mesmo que a flag global --watch",
    )
    return p


def inspect_args(sub):
    p = sub.add_parser(
        "inspect",
        usage="tidal-dl inspect [opções] [ARQUIVO_OU_PASTA]",
        help="inspeciona tags, capa, letras e autenticidade de um arquivo de áudio local",
        description="Mostra TUDO sobre uma faixa de áudio local: dados técnicos, tags "
        "organizadas por assunto, capas, letras, sentinela da pasta, um "
        "diagnóstico do que falta corrigir e uma checagem heurística de "
        "autenticidade (é genuinamente lossless/hi-res ou um upsample de "
        "fonte lossy?). Sem argumento abre um navegador de arquivos; com um "
        "ARQUIVO inspeciona direto; com uma PASTA e --resumo, resume todas "
        "as faixas dela.",
    )
    p.add_argument(
        "caminho",
        nargs="?",
        default=None,
        metavar="ARQUIVO_OU_PASTA",
        help="arquivo de áudio (inspeciona direto) ou pasta (onde começar a "
        "navegação; padrão: a pasta do config.ini; sem ela, detecta "
        "pelo dispositivo)",
    )
    p.add_argument(
        "--resumo",
        action="store_true",
        default=False,
        help="resume todas as faixas da pasta (formato, qualidade, capa, problemas) sem abrir o navegador",
    )
    p.add_argument(
        "--auditar",
        action="store_true",
        default=False,
        help="com PASTA: confere se o nome da pasta, a sentinela e o comentário "
        "de cada arquivo batem com a qualidade real do áudio (só leitura; "
        "implica --resumo)",
    )
    p.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="imprime só o JSON do relatório (para scripts); com PASTA, o resumo dela",
    )
    p.add_argument(
        "--completo",
        action="store_true",
        default=False,
        help="também decodifica o áudio inteiro (integridade) e mede volume e pico com o ffmpeg",
    )
    _add_ffmpeg_location_arg(p)
    p.add_argument(
        "--sem-espectro",
        dest="sem_espectro",
        action="store_true",
        default=False,
        help="pula a análise espectral de autenticidade (bem mais rápido, ideal no celular)",
    )
    p.add_argument(
        "--comparar",
        action="store_true",
        default=False,
        help="compara o ARQUIVO com o Tidal (com login) e mostra o que o "
        "`tags` mudaria (simulação; nada é gravado)",
    )
    p.add_argument(
        "--abrir",
        choices=["tidal", "album", "artista", "qobuz", "apple", "apple-album"],
        metavar="DESTINO",
        default=None,
        help="abre no app o link gravado no ARQUIVO: tidal (faixa), album, "
        "artista, qobuz, apple (faixa) ou apple-album; no a-Shell usa "
        "o comando `open`",
    )
    p.add_argument(
        "--limit", type=int, default=None, metavar="N", help="com PASTA --resumo: limita a N arquivos"
    )
    return p


def duplicates_args(sub):
    p = sub.add_parser(
        "duplicates",
        aliases=["dups"],
        usage="tidal-dl duplicates [PASTA] [--por-isrc] "
        "[--mover | --desfazer | --historico | --versoes] [--json]",
        help="acha faixas repetidas e tira as sobras do caminho (sem apagar)",
        description="Acha faixas repetidas (MD5 do áudio FLAC, ID/ISRC ou metadados) e "
        "diz qual cópia ficaria: FLAC antes de outros formatos, depois o "
        "maior arquivo. Por padrão só lista. Com --mover, as sobras vão para "
        "PASTA/_duplicatas (nada é apagado); --desfazer devolve tudo. "
        "--por-isrc também junta a mesma gravação em lançamentos diferentes; "
        "--versoes só informa a mesma música em versões diferentes; "
        "--historico lista faixas baixadas mais de uma vez.",
    )
    p.add_argument(
        "DIR",
        metavar="PASTA",
        nargs="?",
        default=None,
        help="biblioteca a verificar (padrão: directory do config.ini)",
    )
    grupo = p.add_mutually_exclusive_group()
    grupo.add_argument(
        "--mover", action="store_true", default=False, help="move as cópias a mais para PASTA/_duplicatas"
    )
    grupo.add_argument(
        "--desfazer", action="store_true", default=False, help="devolve ao lugar o que o último --mover tirou"
    )
    grupo.add_argument(
        "--historico",
        action="store_true",
        default=False,
        help="lista as faixas baixadas mais de uma vez (do histórico de downloads)",
    )
    grupo.add_argument(
        "--versoes",
        action="store_true",
        default=False,
        help="só informa a mesma música em versões diferentes (remaster, ao vivo, "
        "deluxe...), mesmo artista e título-base com ISRC diferente; nunca move",
    )
    p.add_argument(
        "--por-isrc",
        dest="por_isrc",
        action="store_true",
        default=False,
        help="também agrupa arquivos com o mesmo ISRC (a mesma gravação em "
        "lançamentos diferentes, que o MD5 do áudio não pega)",
    )
    p.add_argument("--json", action="store_true", default=False, help="saída em JSON")
    return p


def cleanup_args(sub):
    p = sub.add_parser(
        "cleanup",
        aliases=["clean"],
        usage="tidal-dl cleanup [PASTA] [--apagar] [--force] [--idade HORAS]",
        help="limpa temporários abandonados e pastas vazias (simula por padrão)",
        description="Remove temporários de download abandonados (.part, ~tmp_* e similares, "
        "parados há mais de 24 h) e pastas que ficaram vazias. Por padrão só "
        "mostra o que seria removido; --apagar remove de verdade. O painel "
        "também reporta a lixeira do a-Shell/iOS (só no iOS): --apagar força "
        "a limpeza automática dela e --force sozinho nunca apaga nada. "
        "Nunca toca em áudio, capas, letras ou relatórios.",
    )
    p.add_argument(
        "DIR",
        metavar="PASTA",
        nargs="?",
        default=None,
        help="biblioteca a limpar (padrão: directory do config.ini)",
    )
    p.add_argument(
        "--apagar", action="store_true", default=False, help="remove de verdade (sem isto, só simula)"
    )
    p.add_argument(
        "--force",
        action="store_true",
        default=False,
        help="força a varredura da lixeira do iOS sem o throttle de 24h; "
        "sozinho nunca apaga nada (apagar continua exigindo --apagar)",
    )
    p.add_argument(
        "--idade",
        type=float,
        default=None,
        metavar="HORAS",
        help="idade mínima dos temporários, em horas (padrão: 24)",
    )
    return p


def organize_args(sub):
    p = sub.add_parser(
        "organize",
        aliases=["rename"],
        usage="tidal-dl organize [opções] [PASTA]",
        help="reaplica os formatos na biblioteca local (com prévia e undo)",
        description="Reaplica os formatos de pasta e faixa aos arquivos locais, sem "
        "consultar o Tidal nem alterar áudio ou tags. Use --dry-run para uma "
        "prévia somente leitura e --show-files para ver cada caminho. Destinos "
        "já existentes não são sobrescritos. A pasta Playlist é preservada por "
        "padrão; --include-playlists a inclui. Relacionados da faixa (mesmo "
        "nome: .lrc/.txt/.missing.txt/.cue/.log/.nfo e capa da faixa) acompanham "
        "renomeados; relacionados conhecidos do álbum (capa, canvas.mp4, "
        "sentinela, report, booklet, tracklist) acompanham quando a pasta "
        "inteira muda. Desconhecido e lixo de sistema (.DS_Store, Thumbs.db, "
        ".part) ficam no lugar, com aviso, mantendo a pasta. Pasta esvaziada "
        "pela execução é removida (nunca a raiz nem link simbólico); --dry-run "
        "lista as que sumiriam e as mantidas com o motivo. O journal permite "
        "--undo (recria a origem e limpa o destino vazio), mas não é backup "
        "dos arquivos: faça uma cópia independente antes da execução real.",
    )
    p.add_argument(
        "DIR",
        metavar="PASTA",
        nargs="?",
        default=None,
        help="biblioteca a reorganizar (padrão: directory do config.ini)",
    )
    p.add_argument(
        "-ff",
        "--folder-format",
        dest="folder_format",
        default=None,
        metavar="FORMATO",
        help="formato de pasta a aplicar (padrão: folder_format do config.ini)",
    )
    p.add_argument(
        "-tf",
        "--track-format",
        dest="track_format",
        default=None,
        metavar="FORMATO",
        help="formato de faixa a aplicar (padrão: track_format do config.ini)",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="prévia somente leitura; não move arquivos nem cria journal",
    )
    p.add_argument(
        "--show-files",
        action="store_true",
        default=False,
        help="com --dry-run, lista cada arquivo e os caminhos relativos",
    )
    p.add_argument(
        "--include-playlists",
        action="store_true",
        default=False,
        help="inclui a pasta Playlist (por padrão, ela é preservada)",
    )
    p.add_argument(
        "--no-undo",
        action="store_true",
        default=False,
        help="não registra movimentos para --undo (não recomendado)",
    )
    undo = p.add_mutually_exclusive_group()
    undo.add_argument(
        "--undo",
        nargs="?",
        const="last",
        metavar="ID",
        default=None,
        help="restaura a última execução ou a execução informada no journal",
    )
    undo.add_argument(
        "--undo-list",
        dest="undo_list",
        action="store_true",
        default=False,
        help="lista as execuções registradas disponíveis para desfazer",
    )
    return p


def tags_args(sub):
    p = sub.add_parser(
        "tags",
        usage="tidal-dl tags [opções] [DIR]",
        help="corrige retroativamente as tags da biblioteca local (API do Tidal)",
        description="Varre FLAC/MP3/M4A, identifica cada faixa pelo TIDALTRACKID "
        "ou pela link tag/COMMENT gravados e remonta as tags a partir "
        "dos metadados atuais do Tidal, pelo ultra-core. Também tenta "
        "trocar a capa embutida por uma capa em alta resolução da "
        "Apple/iTunes, mas só quando a correspondência é validada "
        "(sem certeza, a capa atual é mantida). Preserva as letras e "
        "as tags de outro serviço (ex.: Qobuz). Escolha o que "
        "alterar: --tags-only (só tags), --covers-only (só capas) ou "
        "nenhuma das duas / --both (tags e capas, o padrão). Sem "
        "login, com --offline ou sem ID identificável, só normaliza "
        "local (número/total, link tags; multivalorado só com "
        "--multi-tags/multi_value_tags), sem rede e sem pesquisar "
        "capa. --calcular-replaygain mede o áudio com FFmpeg e preenche "
        "GAIN/PEAK de faixa ausentes/zerados, preservando valores válidos. "
        "Use --dry-run para simular e --undo para desfazer.",
    )
    p.add_argument(
        "DIR",
        metavar="PASTA",
        nargs="?",
        default=None,
        help="pasta a varrer (padrão: diretório de downloads)",
    )
    p.add_argument(
        "--offline",
        action="store_true",
        default=False,
        help="não consulta a API: só normaliza as tags locais (sem rede)",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="SIMULA: mostra o diff real de cada arquivo sem gravar nada (também vale p/ --undo)",
    )
    p.add_argument(
        "--calcular-replaygain",
        action="store_true",
        default=False,
        help="analisa o áudio com FFmpeg/EBU R128 (-18 LUFS) e preenche "
        "REPLAYGAIN_TRACK_GAIN/PEAK ausentes ou zerados; preserva valores "
        "válidos e não altera o padrão",
    )
    p.add_argument(
        "--replaygain-tolerante",
        action="store_true",
        default=False,
        help="com --calcular-replaygain, repete uma vez após erro de decodificação; "
        "pode ignorar frames danificados e gerar medição aproximada",
    )
    _add_ffmpeg_location_arg(p)
    p.add_argument("--limit", type=int, default=None, metavar="N", help="limita a N arquivos")
    # Igual ao qobuz: liga/desliga por execução, por cima do
    # multi_value_tags do config.ini (apply_args: CLI > config).
    multi = p.add_mutually_exclusive_group()
    multi.add_argument(
        "--multi-tags",
        dest="multi_value_tags",
        action="store_true",
        default=False,
        help="grava artistas como tags múltiplas de verdade: "
        "ARTIST/ALBUMARTIST (e os *SORT) com um valor por "
        "artista, em vez de um texto único com vírgula "
        "(sobrescreve config.ini)",
    )
    multi.add_argument(
        "--no-multi-tags",
        action="store_true",
        default=False,
        help='grava artistas como texto único "A, B" (sobrescreve config.ini)',
    )
    _add_lyrics_format_args(p)
    p.add_argument(
        "--continuous-track-numbers",
        dest="continuous_track_numbers",
        action="store_true",
        default=False,
        help="grava o número da faixa seguido em álbuns com vários "
        "discos (1 a 11, em vez de reiniciar em cada disco); "
        "DISCNUMBER/DISCTOTAL continuam gravados e o nome do "
        "arquivo continua por disco (ou "
        "continuous_track_numbers = true no config.ini)",
    )
    # O que alterar: só tags, só capas ou os dois (padrão), igual ao qobuz.
    what = p.add_mutually_exclusive_group()
    what.add_argument(
        "--tags-only",
        dest="tags_only",
        action="store_true",
        default=False,
        help="só regrava as tags; a imagem fica intacta, mas a Apple pode ser consultada apenas para pôr o gênero",
    )
    what.add_argument(
        "--covers-only",
        dest="covers_only",
        action="store_true",
        default=False,
        help="só troca a capa embutida (quando a Apple/iTunes tem "
        "uma validada e de resolução maior); NÃO regrava "
        "nenhuma tag de metadados",
    )
    p.add_argument(
        "--force-covers",
        dest="force_covers",
        action="store_true",
        default=False,
        help="troca a capa embutida SEMPRE que a Apple/iTunes "
        "devolver uma capa validada, mesmo que a atual tenha "
        "resolução igual ou maior (ou seja quadrada e a nova "
        "não). POR SUA CONTA E RISCO: se a Apple devolver uma "
        "capa de outra edição, ela será gravada. Não vale com "
        "--tags-only",
    )
    what.add_argument(
        "--both",
        dest="both",
        action="store_true",
        default=False,
        help="regrava as tags E troca a capa quando validada (é o padrão)",
    )
    p.add_argument(
        "--suggest-names",
        dest="suggest_names",
        action="store_true",
        default=False,
        help="só lê as tags da pasta e sugere artistas com vírgula "
        'no nome (como "Tyler, The Creator") para o '
        "artists_with_comma do config.ini; não consulta o "
        "Tidal nem grava nada",
    )
    p.add_argument(
        "--report",
        dest="report",
        nargs="?",
        const="relatorio_biblioteca.html",
        default=None,
        metavar="ARQUIVO",
        help="só lê a pasta e gera um relatório do que está "
        "faltando (sem capa, sem ISRC, ID do Tidal "
        "inválido...): HTML, ou CSV se o nome terminar em "
        ".csv (padrão: relatorio_biblioteca.html); não "
        "consulta o Tidal nem grava nos arquivos de música",
    )
    _add_retro_args(p)
    return p


def config_args(sub):
    p = sub.add_parser(
        "config",
        aliases=["cfg"],
        usage="tidal-dl config [show|path|get|set|completar|reset|perfis|preferencias|backup|exportar] [CHAVE] [VALOR]",
        help="mostra e altera o config.ini (show, path, get, set, completar, reset, perfis, preferencias, backup, exportar)",
        description="Sem ação, mostra a configuração (show). O assistente é o "
        "reset (ou -r/--reset). Ações: show (mostra tudo), "
        "path (caminho do config.ini), get CHAVE, set CHAVE VALOR "
        "(validado pela tabela unificada; --nova cria chave fora "
        "da tabela), completar (acrescenta as chaves que faltam "
        "com o padrão, sem mudar comportamento), backup [DESTINO] "
        "(cópia do config.ini sem segredos, nunca sobrescreve), "
        "exportar (imprime o config sem segredos, p/ compartilhar), reset "
        "(assistente de novo), perfis (lista os perfis de "
        "conta; veja --perfil) e preferencias (menu guiado com "
        "confirmação antes de gravar). Chaves antigas (cover_size, "
        "default_quality, no_fallback...) continuam lidas.",
    )
    p.add_argument(
        "acao",
        nargs="?",
        default=None,
        choices=[
            "show",
            "path",
            "get",
            "set",
            "completar",
            "reset",
            "perfis",
            "preferencias",
            "backup",
            "exportar",
        ],
        metavar="ação",
        help="show|path|get|set|completar|reset|perfis|preferencias|backup|exportar",
    )
    p.add_argument("chave", nargs="?", default=None, metavar="CHAVE")
    p.add_argument("valor", nargs="?", default=None, metavar="VALOR")
    p.add_argument(
        "--show",
        action="store_true",
        default=False,
        help="só mostra a configuração atual (atalho de `config show`)",
    )
    p.add_argument(
        "--nova", action="store_true", default=False, help="com set: cria a chave mesmo fora da tabela"
    )
    p.add_argument(
        "--reset", action="store_true", default=False, help="atalho de `config reset` (assistente)"
    )
    p.add_argument(
        "-y", "--yes", dest="yes", action="store_true", default=False, help="com reset: não pede confirmação"
    )
    p.add_argument("--json", action="store_true", default=False, help="saída em JSON")
    return p


def fila_args(sub):
    """Fila única compartilhada do Atalho, como no qobuz-dl-ultra.

    Só o ``baixar`` entra na conta (é o ``dl [LINK...] @fila`` com a saída
    normal do terminal); as demais ações mexem só na pasta da fila, sem
    login. No ``adicionar``, flags de download depois do link ficam
    guardadas no item; qualidade/pasta da rodada entram por
    ``dl [opções] @fila`` (e o banner do Atalho, por ``dl --atalho @fila``).
    """
    p = sub.add_parser(
        "fila",
        usage="tidal-dl fila [adicionar|listar|nome|repetir|retry|limpar|remover|baixar] [LINK ...]",
        description=(
            "Fila única compartilhada de links (udl, Qobuz e Tidal), do modo "
            "Atalho do iOS e também direto no terminal: qualquer porta aceita "
            "link dos dois serviços e enxerga os mesmos itens. 'adicionar "
            "LINK...' coloca links na fila; 'listar' (padrão) mostra o que "
            "espera, baixa e falhou, com o programa de cada item; 'nome "
            "LINK...' mostra artista e título; 'repetir' devolve à fila os que "
            "falharam; 'retry [N] [--atalho] [--simular]' baixa de novo só o "
            "que faltou/falhou (o mesmo que tidal-dl retry); 'limpar "
            "[tudo|pendentes|falhos]' apaga links; 'remover "
            "N|LINK' remove um item (N é a posição do listar); 'baixar' esvazia "
            "a fila na ordem de chegada, baixando os do Tidal e delegando os do "
            "Qobuz ao qobuz-dl (o mesmo que dl @fila; links dados depois de "
            "'baixar' vão primeiro; com banner do iOS e resumo para a "
            "notificação, use dl --atalho @fila). Só o 'baixar' entra na conta; "
            "as demais ações não pedem login. A fila é uma só para todos os "
            "perfis: com --perfil NOME ao adicionar, o perfil fica gravado no "
            "item e a delegação usa esse perfil no programa dono. "
            "No 'adicionar', flags de download depois do link (ex.: -q 4) "
            "ficam guardadas no item p/ o dono baixar com elas, e "
            "'--simular' mostra o que entraria sem gravar nem consultar o "
            "nome; o atalho 'tidal-dl adicionar LINK...' faz exatamente o "
            "mesmo que 'fila adicionar'. "
            "O 'baixar' usa as opções do config.ini e aceita as de rede "
            "(--max-workers, --segment-workers, --download-parts, --limit-rate); "
            "para qualidade, pasta e outras opções de download da rodada, "
            "use: tidal-dl dl [opções] @fila."
        ),
        help="fila única compartilhada: adicionar, listar, repetir, retry, limpar, remover e baixar",
    )
    p.add_argument(
        "action",
        nargs="?",
        default="listar",
        choices=["adicionar", "add", "listar", "nome", "repetir", "retry", "limpar", "remover", "baixar"],
        help="o que fazer (padrão: listar)",
    )
    p.add_argument(
        "items",
        nargs="*",
        metavar="LINK",
        help="links do Tidal ou do Qobuz (adicionar, nome, baixar), o que limpar "
        "(tudo, pendentes ou falhos), a posição/link a remover ou o N do retry",
    )
    rede = p.add_argument_group("opções de rede (valem só para 'baixar')")
    rede.add_argument(
        "--max-workers",
        "--concurrency",
        dest="max_workers",
        type=int,
        metavar="N",
        default=None,
        help="downloads paralelos (padrão: 3, ou max_workers do config.ini)",
    )
    rede.add_argument(
        "--segment-workers",
        type=int,
        metavar="N",
        default=None,
        help="segmentos DASH em paralelo por faixa (0 = automático)",
    )
    rede.add_argument(
        "--download-parts",
        type=int,
        metavar="N",
        default=None,
        help="conexões por arquivo BTS inteiro (1 a 4)",
    )
    rede.add_argument(
        "--limit-rate",
        dest="limit_rate",
        metavar="TAXA",
        default=None,
        help="limita a velocidade total de download (ex.: 500k, 2M)",
    )
    p.add_argument(
        "--simular",
        action="store_true",
        default=False,
        help="com 'adicionar': mostra o que entraria, sem gravar nem consultar o nome; com 'retry': lista o que tentaria, sem baixar nem mexer na fila",
    )
    p.add_argument(
        "--abrir-pasta",
        dest="abrir_pasta",
        action="store_true",
        default=False,
        help="com 'baixar'/'retry': abre a pasta de destino efetiva ao terminar",
    )
    from tidal_dl.auxiliares.atalho import adicionar_args as _adicionar_args_atalho

    _adicionar_args_atalho(p)
    return p


def adicionar_args(sub):
    """Atalho top-level ``adicionar`` (= ``fila adicionar``), como no ultra-core/qobuz."""
    p = sub.add_parser(
        "adicionar",
        aliases=["add"],
        usage="tidal-dl adicionar LINK [LINK ...] [--simular] [flags de download]",
        description=(
            "Atalho p/ 'tidal-dl fila adicionar': coloca links do Tidal ou "
            "do Qobuz na fila única compartilhada (a mesma do qobuz-dl e do "
            "udl), sem pedir login, e confirma em texto puro com o nome "
            "('[ TIDAL · ÁLBUM ] Artista — Título'; sem nome, o id e o "
            "motivo curto). Com --perfil NOME o perfil fica gravado no "
            "item. Flags de download depois do link (ex.: -q 4) ficam "
            "guardadas no item p/ o programa dono baixar com elas. "
            "'--simular' mostra o que entraria, sem gravar nem consultar "
            "o nome. Para baixar a fila: tidal-dl fila baixar (ou dl @fila)."
        ),
        help="atalho p/ fila adicionar: coloca links do Tidal/Qobuz na fila única e confirma com o nome",
    )
    p.add_argument(
        "items",
        nargs="*",
        metavar="LINK",
        help="links do Tidal/Qobuz p/ a fila única",
    )
    rede = p.add_argument_group("opções de rede")
    rede.add_argument(
        "--max-workers",
        "--concurrency",
        dest="max_workers",
        type=int,
        metavar="N",
        default=None,
        help="downloads paralelos (antes do link; depois do link fica guardado no item)",
    )
    rede.add_argument(
        "--segment-workers",
        type=int,
        metavar="N",
        default=None,
        help="segmentos DASH em paralelo por faixa (antes do link; depois fica guardado)",
    )
    rede.add_argument(
        "--download-parts",
        type=int,
        metavar="N",
        default=None,
        help="conexões por arquivo BTS inteiro (antes do link; depois fica guardado)",
    )
    rede.add_argument(
        "--limit-rate",
        dest="limit_rate",
        metavar="TAXA",
        default=None,
        help="limita a velocidade total (antes do link; depois fica guardado no item)",
    )
    p.add_argument(
        "--simular",
        action="store_true",
        default=False,
        help="mostra o que entraria, sem gravar nem consultar o nome",
    )
    from tidal_dl.auxiliares.atalho import adicionar_args as _adicionar_args_atalho

    _adicionar_args_atalho(p)
    return p


def completion_args(sub):
    p = sub.add_parser(
        "completion",
        usage="tidal-dl completion bash|zsh|fish|powershell",
        help="gera o script de autocompletar do shell",
        description="Imprime o script de autocompletar gerado do parser real "
        "(comandos, aliases e flags). Ex.: "
        "`tidal-dl completion zsh > ~/.zsh/completions/_tidal-dl` ou, no "
        "PowerShell, `tidal-dl completion powershell >> $PROFILE`.",
    )
    p.add_argument("shell", choices=["bash", "zsh", "fish", "powershell"], metavar="SHELL")
    return p


def hooks_args(sub):
    p = sub.add_parser(
        "hooks",
        usage="tidal-dl hooks exemplos",
        help="exemplos de hooks por shell (PowerShell, CMD, bash/zsh, Termux)",
        description="Imprime exemplos de on_complete/on_error/on_finish para "
        "PowerShell, CMD, bash/zsh e Termux. Os dados do evento vão por "
        "variável de ambiente (TIDAL_DL_*), nunca interpolados no comando.",
    )
    p.add_argument(
        "acao",
        nargs="?",
        default="exemplos",
        choices=["exemplos"],
        metavar="ação",
        help="exemplos (padrão)",
    )
    return p


def artists_args(sub):
    # Mesmo desenho do qobuz, sem --criar-playlist-vazia/--id-artista/
    # --abrir-perfil: o cliente do Tidal não tem endpoint de criar
    # playlist e endpoint não se inventa (ver artist_review.py).
    p = sub.add_parser(
        "artists",
        aliases=["artist-review"],
        allow_abbrev=False,
        usage="tidal-dl artists [--modo alfabetica|sorteio] [--sem-sincronizar] "
        "[--json] [--sincronizar-checklist [ARQUIVO] [--espelhar] "
        "[--atualizar-seguidos]]",
        help="revisa artistas seguidos em ordem alfabética ou por sorteio",
        description="Sincroniza artistas seguidos e lançamentos e mostra a lista "
        "para conferir no Tidal e marcar como revisado. Também pode "
        "espelhar a checklist exportada do Apple Notas no banco local.",
    )
    p.add_argument(
        "--modo",
        choices=("alfabetica", "sorteio"),
        default="alfabetica",
        help="lista todos em ordem alfabética ou sorteia um artista (padrão: alfabetica)",
    )
    p.add_argument(
        "--sem-sincronizar",
        action="store_true",
        default=False,
        help="usa o catálogo local sem consultar favoritos e discografias no Tidal",
    )
    p.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="emite os artistas como JSON (id, nome e URL), sem abrir a interface "
        "interativa nem consultar as discografias",
    )
    p.add_argument(
        "--sincronizar-checklist",
        nargs="?",
        const=True,
        default=False,
        metavar="ARQUIVO",
        help="traz para o banco o que está marcado na checklist do Apple Notas; sem "
        "ARQUIVO usa tracklist-artists.txt junto ao config.ini. Só marca por "
        "padrão e não exige login",
    )
    p.add_argument(
        "--espelhar",
        action="store_true",
        default=False,
        help="com --sincronizar-checklist: a Nota manda; reabre quem está conferido "
        "no banco mas desmarcado na Nota",
    )
    p.add_argument(
        "--atualizar-seguidos",
        action="store_true",
        default=False,
        help="com --sincronizar-checklist: antes, atualiza a lista de seguidos pela API (exige login)",
    )
    return p


def sync_db_args(sub):
    p = sub.add_parser(
        "sync-db",
        usage="tidal-dl sync-db [PASTA]",
        help="restaura no banco os IDs das faixas que já estão na pasta",
        description="Varre uma pasta local e restaura no banco de downloads os IDs do "
        "Tidal que estiverem faltando. Equivale a --sync-db [PASTA].",
    )
    p.add_argument(
        "DIR", metavar="PASTA", nargs="?", default=None, help="pasta a varrer (padrão: a do config.ini)"
    )
    return p


def watch_args(sub):
    p = sub.add_parser(
        "watch",
        usage="tidal-dl watch [PASTA]",
        help="observa a pasta e injeta letras em arquivos novos",
        description="Observa a pasta e injeta letras automaticamente quando aparecem "
        "arquivos novos. Equivale a --watch [PASTA]. Polling com a "
        "biblioteca padrão: nenhuma dependência nova (a-Shell).",
    )
    p.add_argument(
        "DIR", metavar="PASTA", nargs="?", default=None, help="pasta a observar (padrão: a do config.ini)"
    )
    _add_traducao_automatica_arg(p)
    _add_only_synced_lyrics_args(p)
    _add_provedor_arg(p)
    _add_lyrics_format_args(p)
    _add_lyrics_word_sync_arg(p)
    return p


def update_args(sub):
    p = sub.add_parser(
        "update",
        aliases=["upgrade"],
        usage="tidal-dl update [--check] [-y] [--json]",
        help="confere o PyPI e atualiza o programa (pip, pipx, Docker, a-Shell)",
        description="Confere no PyPI se há uma versão mais nova do tidal-dl-ultra e, "
        "havendo, mostra (ou roda, depois de perguntar) o comando certo para "
        "o seu jeito de instalação: pip, pipx, código-fonte, Docker ou a-Shell. "
        "Com --check só confere (código de saída 10 se há versão nova).",
    )
    p.add_argument(
        "--check",
        action="store_true",
        default=False,
        help="só confere: código de saída 0 se está em dia, 10 se há versão nova",
    )
    p.add_argument(
        "-y",
        "--yes",
        dest="yes",
        action="store_true",
        default=False,
        help="não pergunta antes de rodar a atualização",
    )
    p.add_argument("--json", action="store_true", default=False, help="saída em JSON")
    return p


def build_parser() -> argparse.ArgumentParser:
    parser = ColoredArgumentParser(
        prog="tidal-dl",
        description="tidal-dl-ultra: downloader de terminal para o Tidal (Lossless/Hi-Res).",
    )
    parser.add_argument(
        "--version", action="version", version=f"tidal-dl-ultra {__version__}", help="mostra a versão e sai"
    )
    parser.add_argument(
        "-r",
        "--reset",
        action="store_true",
        default=False,
        help="cria/reseta o arquivo de configuração (assistente interativo)",
    )
    parser.add_argument(
        "-p",
        "--purge",
        action="store_true",
        default=False,
        help="apaga o banco de dados de downloads-já-feitos (tidal_dl.db)",
    )
    parser.add_argument(
        "-sc", "--show-config", action="store_true", default=False, help="mostra a configuração atual"
    )
    parser.add_argument(
        "--sync-db",
        metavar="PASTA",
        nargs="?",
        const="DEFAULT",
        default=None,
        help="escaneia um diretório local para restaurar IDs ausentes do Tidal no banco de dados",
    )
    parser.add_argument(
        "--find-duplicates",
        metavar="PASTA",
        nargs="?",
        const="DEFAULT",
        default=None,
        help="escaneia o diretório local em busca de faixas duplicadas por impressão digital de áudio "
        "(Chromaprint/AcoustID), não apenas tags",
    )
    parser.add_argument(
        "--watch",
        metavar="PASTA",
        nargs="?",
        const="DEFAULT",
        default=None,
        help="observa o diretório local e executa a retro-marcação (injeção de letras) "
        "automaticamente sempre que novos arquivos de áudio aparecerem",
    )
    parser.add_argument("--quiet", action="store_true", default=False, help="mostra só avisos e erros")
    parser.add_argument("-v", "--verbose", action="store_true", default=False, help="mensagens de depuração")
    parser.add_argument("--no-color", action="store_true", default=False, help="sem cores")
    _add_ui_args(parser)
    parser.add_argument(
        "--log-level",
        dest="log_level",
        default=None,
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="nível de log",
    )
    parser.add_argument(
        "--proxy",
        default=None,
        metavar="URL",
        help="proxy HTTP(S) p/ as requisições (ex.: http://host:porta)",
    )
    # O --perfil é lido ANTES do argparse (perfil.preparar, chamado em
    # tidal_dl/__init__.py), porque decide onde ficam o config.ini, as
    # credenciais e os bancos; aqui ele só existe para aparecer na ajuda e
    # não ser recusado como opção desconhecida.
    parser.add_argument(
        "--perfil",
        "--profile",
        dest="perfil",
        default=None,
        metavar="NOME",
        help="usa outra conta: config.ini, token e bancos separados em "
        "perfis/NOME (também TIDAL_DL_PROFILE). Sem a opção, vale "
        "o perfil padrão",
    )
    sub = parser.add_subparsers(dest="command", metavar="comando", title="comandos")
    parser._eh_raiz = True
    # Ordem da home igual à do qobuz-dl-ultra (busca/download primeiro,
    # conta, biblioteca, manutenção e utilidades no fim).
    for fn in (
        search_args,
        interactive_args,
        dl_args,
        import_playlist_args,
        export_playlist_args,
        lucky_args,
        lyrics_args,
        tags_args,
        sync_playlist_args,
        stats_args,
        inspect_args,
        user_args,
        login_args,
        logout_args,
        retry_args,
        sync_favorites_args,
        artists_args,
        scan_args,
        library_args,
        organize_args,
        doctor_args,
        config_args,
        duplicates_args,
        cleanup_args,
        fila_args,
        adicionar_args,
        sync_db_args,
        watch_args,
        update_args,
        completion_args,
        hooks_args,
    ):
        fn(sub)
    # Nome do comando em cada subparser p/ a ajuda em painel.
    for nome, subparser in sub.choices.items():
        if not getattr(subparser, "_nome_comando", ""):
            subparser._nome_comando = nome
    # Flags globais também DEPOIS do subcomando, igual ao qobuz-dl-ultra
    # (``tidal-dl dl URL --quiet``). default=SUPPRESS: a ausência depois do
    # comando não apaga o que veio antes dele; presente, vale True.
    vistos = set()
    for subparser in sub.choices.values():
        if id(subparser) in vistos:
            continue  # aliases apontam para o mesmo parser
        vistos.add(id(subparser))
        subparser.add_argument(
            "--quiet", action="store_true", default=argparse.SUPPRESS, help="mostra só avisos e erros"
        )
        subparser.add_argument(
            "-v", "--verbose", action="store_true", default=argparse.SUPPRESS, help="mensagens de depuração"
        )
        subparser.add_argument("--no-color", action="store_true", default=argparse.SUPPRESS, help="sem cores")
        _add_ui_args(subparser, suppress=True)
        subparser.add_argument(
            "--log-level",
            dest="log_level",
            default=argparse.SUPPRESS,
            choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
            help="nível de log",
        )
        subparser.add_argument(
            "--proxy", default=argparse.SUPPRESS, metavar="URL", help="proxy HTTP(S) p/ as requisições"
        )
        subparser.add_argument(
            "--perfil",
            "--profile",
            dest="perfil",
            default=argparse.SUPPRESS,
            metavar="NOME",
            help="usa outra conta (config.ini, token e bancos em perfis/NOME; também TIDAL_DL_PROFILE)",
        )
    return parser
