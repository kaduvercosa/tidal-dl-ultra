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
        help="densidade: auto|compact|comfortable (antigos viram --layout)",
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
    return "qualidade: 0=AAC96, 1=AAC320, 2=FLAC16/44,1, 3=Hi-Res, 4=24-bit"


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
    ("--no-link-tags", "links do Tidal só no COMMENT, sem tags TIDAL_*_URL"),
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
        help="só esta fonte de letra (vírgula ou repita; fontes na wiki)",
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
        help="tradução Google web (não oficial; sem humana; padrão: desligada)",
    )
    p.add_argument(
        "--no-lyrics-auto-translation",
        dest="no_lyrics_auto_translation",
        action="store_true",
        default=argparse.SUPPRESS,
        help="desliga a tradução automática nesta sessão (nada vai ao Google)",
    )


def _add_only_synced_lyrics_args(p) -> None:  # parser ou grupo de argumentos
    """--only-synced-lyrics/--no-only-synced-lyrics: só sincronizada.

    Regra absoluta (2027-01-01): letra plana nunca entra. As duas
    flags seguem aceitas por compatibilidade, sem efeito.
    """
    p.add_argument(
        "--only-synced-lyrics",
        dest="only_synced_lyrics",
        action="store_true",
        default=False,
        help="só letra sincronizada, sempre (only_synced_lyrics)",
    )
    p.add_argument(
        "--no-only-synced-lyrics",
        dest="no_only_synced_lyrics",
        action="store_true",
        default=argparse.SUPPRESS,
        help="sem efeito: letra plana nunca entra (compatibilidade)",
    )


def _add_lyrics_format_args(p, *, legado_ttml: bool = True) -> None:
    """Formato/local da letra (desenho aprovado) + legado --lyrics-ttml.

    O legado só entra nos comandos de download: no ``lyrics`` ele é
    extra que o qobuz não tem (formato/local mandam; o config
    ``lyrics_ttml`` continua migrando p/ ambos/ambos).
    """
    p.add_argument(
        "--lyrics-format",
        dest="lyrics_format",
        choices=("lrc", "ttml", "ambos"),
        default=None,
        metavar="{lrc,ttml,ambos}",
        help="letra: lrc (padrão), ttml ou ambos (lyrics_format)",
    )
    p.add_argument(
        "--lyrics-location",
        dest="lyrics_location",
        choices=("embutida", "arquivo", "ambos"),
        default=None,
        metavar="{embutida,arquivo,ambos}",
        help="letra: embutida (padrão), arquivo ou ambos (lyrics_location)",
    )
    p.add_argument(
        "--lyrics-translation-layout",
        dest="lyrics_translation_layout",
        choices=("juntas", "separadas"),
        default=None,
        metavar="{juntas,separadas}",
        help="tradução juntas (padrão) ou separadas (player não lê o campo)",
    )
    p.add_argument(
        "--lyrics-separate-translation",
        dest="lyrics_separate_translation",
        action="store_true",
        default=False,
        help="compat: equivale a --lyrics-translation-layout separadas",
    )
    p.add_argument(
        "--no-lyrics-separate-translation",
        dest="no_lyrics_separate_translation",
        action="store_true",
        default=argparse.SUPPRESS,
        help="compat: equivale a --lyrics-translation-layout juntas",
    )
    if legado_ttml:
        p.add_argument(
            "--lyrics-ttml",
            dest="lyrics_ttml",
            action="store_true",
            default=False,
            help="legado: equivale a --lyrics-format ambos --lyrics-location ambos",
        )


def _add_lyrics_word_sync_arg(p) -> None:
    p.add_argument(
        "--lyrics-word-sync",
        dest="lyrics_word_sync",
        action="store_true",
        default=False,
        help="letra sincronizada por palavra (LRC estendido), quando a fonte oferece",
    )


def _add_ffmpeg_location_arg(p) -> None:  # parser ou grupo de argumentos
    """--ffmpeg-location PASTA_OU_ARQUIVO, estilo yt-dlp."""
    p.add_argument(
        "--ffmpeg-location",
        dest="ffmpeg_location",
        metavar="PASTA_OU_ARQUIVO",
        default=None,
        help="pasta/arquivo do ffmpeg (expande ~, %%VAR%%, $VAR; ffprobe ao lado)",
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
        help="DASH→FLAC: auto (Python puro) ou ffmpeg; vídeo TS vira MP4",
    )
    _add_ffmpeg_location_arg(qualidade)
    qualidade.add_argument("--no-db", action="store_true", default=False, help="ignora o banco de dedup")
    qualidade.add_argument(
        "--force",
        dest="force_download",
        action="store_true",
        default=False,
        help="sobrescreve existente pela config atual (só com substituto válido)",
    )
    qualidade.add_argument(
        "--no-progress",
        action="store_true",
        default=False,
        help="sem barra de progresso (logs/cron; progress_bar=false)",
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
        help="pasta de vídeo (padrão: TIDAL Vídeos)",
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
        help="formato de pasta alternativo se o principal falhar",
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
        help="notifica ao fim do download (opt-in; notificar no config)",
    )
    selecao.add_argument(
        "--no-m3u", action="store_true", default=False, help="não cria arquivos .m3u8 ao baixar playlists"
    )
    selecao.add_argument(
        "-s",
        "--smart-discography",
        action="store_true",
        default=False,
        help="filtra spam/tributos na discografia do artista",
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
        help="só lançamentos desta gravadora (por nome)",
    )
    discos = p.add_argument_group("opções para múltiplos discos")
    discos.add_argument(
        "--multiple-disc-prefix",
        default=None,
        metavar="PREFIXO",
        help="prefixo da subpasta de disco (padrão: CD)",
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
        help="formato da faixa multi-disco (com --multiple-disc-one-dir)",
    )
    discos.add_argument(
        "--continuous-track-numbers",
        dest="continuous_track_numbers",
        action="store_true",
        default=False,
        help="numeração seguida entre discos (DISCNUMBER fica)",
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
        help="letra só em arquivo .lrc/.ttml, sem embutir",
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
        help="não embute capa nesta sessão (cover.jpg da pasta continua)",
    )
    letras.add_argument(
        "--embedded-art-size",
        metavar="TAMANHO",
        default=None,
        help="capa embutida: pixels, max ou org (padrão: org)",
    )
    letras.add_argument(
        "--saved-art-size",
        metavar="TAMANHO",
        default=None,
        help="capa salva: pixels, max ou org (padrão: org; saved_art_size)",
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
        help="capa Apple HQ validada; sem par, a do Tidal",
    )
    letras.add_argument(
        "--no-og-cover",
        dest="no_og_cover",
        action="store_true",
        default=argparse.SUPPRESS,
        help="só capa do Tidal nesta sessão (sem Apple)",
    )
    letras.add_argument(
        "--animated-cover",
        dest="animated_cover",
        action="store_true",
        default=False,
        help="capa animada do álbum (canvas.mp4, 1x por álbum; padrão: desligada)",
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
        help="IDs MusicBrainz se título/versão/álbum/artista conferem",
    )
    rede = p.add_argument_group("opções de download paralelo")
    rede.add_argument(
        "--max-workers",
        "--concurrency",
        dest="max_workers",
        type=int,
        metavar="N",
        default=None,
        help="downloads paralelos (padrão: 3; 1 = sequencial; max_workers)",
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
        help="um artista por valor nas tags, sem vírgula",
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
        help="decodifica com ffmpeg após baixar (detecta corrupção)",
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
        help="limite total de velocidade (500k, 2M, 1.5MiB/s; 0 desliga; limit_rate)",
    )
    rede.add_argument(
        "--segment-workers",
        type=int,
        metavar="N",
        default=None,
        help="segmentos DASH em paralelo/faixa (0 = automático)",
    )
    rede.add_argument(
        "--download-parts",
        type=int,
        metavar="N",
        default=None,
        help="conexões por BTS inteiro (1-4; padrão: 1)",
    )
    rede.add_argument(
        "--no-pipeline",
        dest="no_pipeline",
        action="store_true",
        default=False,
        help="sem pipeline: pós não roda junto dos próximos downloads",
    )
    rede.add_argument(
        "--adaptive-workers",
        dest="adaptive_workers",
        action="store_true",
        default=False,
        help="workers adaptativos: metade na falha, +1 a cada 4 bons",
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
        description="Menu deslogado: navegador local (Hi-Res) ou QR/dispositivo (AAC).",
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
    p.add_argument(
        "--force",
        action="store_true",
        default=False,
        help="força login novo, ignorando a sessão salva",
    )
    grupo.add_argument(
        "--qr",
        action="store_true",
        default=False,
        help="login por QR code/dispositivo (AAC apenas; mesmo que --device)",
    )
    return p


def logout_args(sub):
    return sub.add_parser(
        "logout",
        usage="tidal-dl logout",
        help="apaga o token salvo neste aparelho",
        description="Apaga o login deste aparelho, sem apagar preferências.",
    )


def user_args(sub):
    # Mesmos apelidos do qobuz-dl-ultra: auth/account/profile/me/info
    # mostram a conta; entrar é `login`, sair é `logout`.
    p = sub.add_parser(
        "user",
        aliases=["me", "auth", "account", "profile", "info"],
        usage="tidal-dl user [--json]",
        help="mostra conta, país e assinatura",
        description="Mostra a conta e a assinatura: país, plano e qualidade máxima do plano.",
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
        description="Baixa por URL do Tidal (álbum, faixa, playlist, mix, vídeo) ou lista .txt.",
    )
    p.add_argument(
        "SOURCE",
        metavar="URL_OU_ARQUIVO",
        nargs="+",
        help="URL(s) do Tidal, .txt com URLs ou @fila (fila única Tidal/Qobuz)",
    )
    p.add_argument(
        "--api-v2-download",
        action="store_true",
        default=False,
        help="experimental: manifesto v2 numa faixa (THIRD_PARTY; padrão: v1)",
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
        help="simula sem baixar nem gravar (vence o --tag-only; sem hooks)",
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
        help="reaplica tags sem baixar; pula ausentes (--dry-run simula)",
    )
    add_common_arg(p)
    return p


def search_args(sub):
    p = sub.add_parser(
        "search",
        usage="tidal-dl search [-t TIPO] [TERMO...]",
        help="busca por termo e escolhe resultados; sem termo, interativo",
        description=("Busca no Tidal por tipo e abre a tabela; sem termo, interativo."),
    )
    p.add_argument("QUERY", nargs="*", help="termo de busca (omita para abrir o modo interativo completo)")
    p.add_argument("-t", "--type", choices=SEARCH_TYPES, default="album", help="tipo (padrão: album)")
    p.add_argument(
        "-l",
        "--limit",
        metavar="N",
        type=_inteiro_na_faixa("--limit", 1),
        default=None,
        help="limite de resultados (padrão: default_limit; teto de 500)",
    )
    p.add_argument(
        "-sd",
        "--sort-date",
        dest="sort_date",
        action="store_true",
        default=False,
        help="busca ordenada por lançamento, mais novo primeiro",
    )
    p.add_argument(
        "-sq",
        "--skip-quality",
        dest="skip_quality",
        action="store_true",
        default=False,
        help="não pergunta a qualidade: usa -q/config.ini (interactive_skip_quality)",
    )
    add_common_arg(p)
    return p


def interactive_args(sub):
    p = sub.add_parser(
        "interactive",
        aliases=["i", "fun"],
        usage="tidal-dl interactive",
        help="abre o modo interativo completo (atalhos: i, fun)",
        description="Escolhe tipo, pesquisa ou explora favoritos e baixa.",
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
        description="Busca e baixa os primeiros resultados, sem tabela.",
    )
    p.add_argument("QUERY", nargs="+", metavar="TERMO", help="termo de busca")
    p.add_argument(
        "-t",
        "--type",
        choices=["album", "track", "artist", "playlist"],
        default="album",
        help="tipo (padrão: album)",
    )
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
        description="Favoritos × catálogo local: novos/removidos; baixa o que falta.",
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
        description=("Baixa de novo só o que faltou/falhou; sem falho, pendências da sentinela."),
        help="baixa de novo só o que faltou/falhou; sem falho, sentinela",
    )
    p.add_argument(
        "DIR",
        nargs="?",
        default=None,
        metavar="N|PASTA",
        help=("N = falho da fila; PASTA = álbuns; vazio = padrão"),
    )
    p.add_argument(
        "--simular",
        action="store_true",
        default=False,
        help="lista os falhos que o retry tentaria, sem baixar nem mexer na fila",
    )
    p.add_argument(
        "--force",
        dest="force_download",
        action="store_true",
        default=False,
        help="sobrescreve existente pela config atual (só com substituto válido)",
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
        description="Pasta local = playlist: baixa ausentes, move removidas p/ _removidas/.",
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
        help="importa playlist por link público ou arquivo (TXT/CSV/JSON)",
        description=("Importa playlist por link público ou arquivo, casa no Tidal e baixa."),
    )
    p.add_argument(
        "SOURCE",
        metavar="URL_OU_ARQUIVO",
        help="link público (ListenBrainz/Deezer/Tidal) ou arquivo .txt/.csv/.json",
    )
    p.add_argument(
        "--name",
        "-n",
        metavar="NOME",
        type=str,
        default=None,
        help="pasta local das faixas (padrão: nome da playlist/arquivo)",
    )
    p.add_argument(
        "--auto",
        action="store_true",
        default=False,
        # %% escapa o % literal: o argparse do Python 3.14+ valida o
        # help no add_argument e rejeita "% d" como formato inválido.
        help="aceita duvidosas (>=60%% de similaridade)",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="mostra correspondências sem baixar nem criar arquivos",
    )
    p.add_argument(
        "--force",
        dest="force_download",
        action="store_true",
        default=False,
        help="sobrescreve existente pela config atual ao baixar",
    )
    return p


def export_playlist_args(sub):
    p = sub.add_parser(
        "export-playlist",
        usage="tidal-dl export-playlist [opções] <URL_DA_PLAYLIST>",
        help="exporta playlist TIDAL para um manifesto portátil Ultra Playlist",
        description=("Salva playlist do Tidal em JSON Ultra (sem áudio nem credenciais)."),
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
        description="Casa álbuns do disco com o catálogo (ID, UPC, nome). Offline.",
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
    p.add_argument(
        "--rescan",
        "--force",
        dest="rescan",
        action="store_true",
        default=False,
        help="reexamina pastas com sentinela (--force = --rescan)",
    )
    p.add_argument(
        "--max-depth",
        type=_inteiro_na_faixa("--max-depth", 0),
        default=4,
        metavar="N",
        help="profundidade da varredura (0 = só a pasta dada; padrão: 4)",
    )
    p.add_argument(
        "--fuzzy-threshold",
        type=_limiar_fuzzy,
        default=0.85,
        metavar="0-1",
        help="limiar da correspondência por nome (padrão: 0,85)",
    )
    p.add_argument("--json", metavar="ARQUIVO", default=None, help="salva o relatório em JSON")
    return p


def library_args(sub):
    p = sub.add_parser(
        "library",
        aliases=["lib"],
        usage="tidal-dl library [ação]",
        help="status e manutenção do catálogo local",
        description="Catálogo local: status, missing, list, history, review e mais.",
    )
    p.add_argument(
        "action",
        nargs="?",
        default="status",
        choices=LIBRARY_ACTIONS,
        metavar="ação",
        help="status|missing|list|history|review|reconcile|reset-stuck|unmark",
    )
    p.add_argument("TARGET", nargs="?", default=None, help="pasta (reconcile) ou ID do álbum (unmark)")
    p.add_argument("--limit", type=int, default=None, metavar="N", help="limita a N itens do relatório")
    p.add_argument(
        "--fix",
        "--force",
        dest="fix",
        action="store_true",
        default=False,
        help="corrige o que a ação permite (--force = --fix; não apaga catálogo)",
    )
    p.add_argument("--dry-run", action="store_true", default=False, help="simula sem gravar nada")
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
        help="com review: duplicatas locais (pode demorar)",
    )
    p.add_argument(
        "--catalog",
        action="store_true",
        default=False,
        help="com review: sentinelas × catálogo local, sem gravar",
    )
    return p


def doctor_args(sub):
    p = sub.add_parser(
        "doctor",
        aliases=["check"],
        usage="tidal-dl doctor [--fix] [--json] [--completo]",
        help="verifica a saúde da instalação e da biblioteca",
        description="Ambiente, config, login, bancos e lixeira iOS, sem segredos; --fix corrige.",
    )
    p.add_argument(
        "--fix",
        "--force",
        dest="fix",
        action="store_true",
        default=False,
        help="corrige o seguro (permissões, pasta, lixeira; --force = --fix)",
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
        help="arquivos em paralelo (padrão/máximo: 3; max_workers)",
    )
    skip = p.add_mutually_exclusive_group()
    skip.add_argument(
        "--resume",
        action="store_true",
        default=False,
        help="continua execução interrompida: refaz falhas, pula feitos",
    )
    skip.add_argument(
        "--incremental",
        action="store_true",
        default=False,
        help="só novos/alterados desde a última execução (+ falhas)",
    )
    p.add_argument(
        "--no-undo",
        dest="no_undo",
        action="store_true",
        default=False,
        help="sem registro p/ desfazer (padrão: guarda as 5 últimas execuções)",
    )
    undo = p.add_mutually_exclusive_group()
    undo.add_argument(
        "--undo",
        nargs="?",
        const="last",
        metavar="ID",
        default=None,
        help="desfaz execução (última ou ID; --undo-list), sem Tidal",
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
    # Mesma ordem/flags do lyrics do qobuz: provedor, only_synced,
    # tradução, formato/local, force, limit, workers, watch, dry-run,
    # resume/incremental, refazer-pausas e undo. Extras que o qobuz
    # não tem aqui (--lyrics-ttml legado, --lyrics-word-sync) saem;
    # os dois continuam valendo pelo config.ini.
    p = sub.add_parser(
        "lyrics",
        usage="tidal-dl lyrics [opções] [PASTA]",
        help="preenche letras ausentes na biblioteca local",
        description="Injeta letras/traduções faltantes na pasta (Tidal, depois cascata).",
    )
    p.add_argument(
        "DIR",
        metavar="PASTA",
        nargs="?",
        default=None,
        help="pasta a varrer (padrão: diretório de downloads)",
    )
    _add_provedor_arg(p)
    _add_only_synced_lyrics_args(p)
    _add_traducao_automatica_arg(p)
    _add_lyrics_format_args(p, legado_ttml=False)
    p.add_argument("--force", action="store_true", default=False, help="substitui letras já existentes")
    p.add_argument("--limit", type=int, default=None, metavar="N", help="limita a N arquivos")
    p.add_argument(
        "--max-workers",
        "--concurrency",
        dest="max_workers",
        type=int,
        metavar="N",
        default=None,
        help="arquivos em paralelo (padrão/máximo: 3; max_workers)",
    )
    p.add_argument(
        "--watch",
        dest="lyrics_watch",
        action="store_true",
        default=False,
        help="observa a PASTA e injeta letra nos novos",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="SIMULA: consulta as fontes e mostra o que faria, sem gravar nada",
    )
    skip = p.add_mutually_exclusive_group()
    skip.add_argument(
        "--resume",
        action="store_true",
        default=False,
        help="continua uma execução interrompida e refaz os arquivos com falha",
    )
    skip.add_argument(
        "--incremental",
        action="store_true",
        default=False,
        help="só arquivos novos/alterados desde a última execução (mais os com falha)",
    )
    p.add_argument(
        "--refazer-pausas",
        dest="refazer_pausas",
        action="store_true",
        default=False,
        help="refaz as pausas ♪ ♪ ♪ já gravadas (só quem tem o símbolo; use --dry-run)",
    )
    p.add_argument(
        "--no-undo",
        dest="no_undo",
        action="store_true",
        default=False,
        help="não guarda o estado anterior (sem isso, dá p/ desfazer as 5 últimas)",
    )
    undo = p.add_mutually_exclusive_group()
    undo.add_argument(
        "--undo",
        nargs="?",
        const="last",
        metavar="ID",
        default=None,
        help="desfaz uma execução (a mais recente, ou a do ID; veja --undo-list)",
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
    return p


def inspect_args(sub):
    p = sub.add_parser(
        "inspect",
        usage="tidal-dl inspect [opções] [ARQUIVO_OU_PASTA]",
        help="inspeciona tags, capa, letras e autenticidade da faixa local",
        description="Faixa local: técnica, tags, capas, letras e autenticidade; pasta com --resumo.",
    )
    p.add_argument(
        "caminho",
        nargs="?",
        default=None,
        metavar="ARQUIVO_OU_PASTA",
        help="arquivo (inspeciona direto) ou pasta (padrão: config.ini/dispositivo)",
    )
    p.add_argument(
        "--resumo",
        action="store_true",
        default=False,
        help="resume a pasta: formato, qualidade, capa, problemas",
    )
    p.add_argument(
        "--auditar",
        action="store_true",
        default=False,
        help="com PASTA: nome/sentinela/COMMENT × qualidade (leitura)",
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
        help="decodifica tudo e mede volume/pico (ffmpeg)",
    )
    _add_ffmpeg_location_arg(p)
    p.add_argument(
        "--sem-espectro",
        dest="sem_espectro",
        action="store_true",
        default=False,
        help="pula análise espectral (mais rápido no celular)",
    )
    p.add_argument(
        "--comparar",
        action="store_true",
        default=False,
        help="compara com o Tidal e simula o `tags` (nada gravado)",
    )
    p.add_argument(
        "--abrir",
        choices=["tidal", "album", "artista", "qobuz", "apple", "apple-album"],
        metavar="DESTINO",
        default=None,
        help="abre o link gravado: tidal|album|artista|qobuz|apple|apple-album",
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
        description="Faixas repetidas e qual cópia fica; --mover p/ _duplicatas.",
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
        help="só informa versões diferentes (remaster/ao vivo/deluxe); nunca move",
    )
    p.add_argument(
        "--por-isrc",
        dest="por_isrc",
        action="store_true",
        default=False,
        help="também agrupa pelo mesmo ISRC (mesma gravação, outro lançamento)",
    )
    p.add_argument("--json", action="store_true", default=False, help="saída em JSON")
    p.add_argument(
        "--force", action="store_true", default=False, help="reexamina tudo; mover continua exigindo --mover"
    )
    return p


def cleanup_args(sub):
    p = sub.add_parser(
        "cleanup",
        aliases=["clean"],
        usage="tidal-dl cleanup [PASTA] [--apagar] [--force] [--idade HORAS]",
        help="limpa temporários abandonados e pastas vazias (simula por padrão)",
        description="Temporários abandonados e pastas vazias; simula, --apagar remove.",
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
        help="lixeira iOS sem throttle 24h (exige --apagar p/ apagar)",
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
        description="Reaplica formatos de pasta/faixa, sem rede; --dry-run/--undo.",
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
        "--force",
        action="store_true",
        default=False,
        help="reaplica formatos pela config atual (destino ocupado não sobrescreve)",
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
        description="Remonta tags/capa da pasta pelo Tidal; --dry-run simula, --undo desfaz.",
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
        help="SIMULA: diff real sem gravar (vale p/ --undo)",
    )
    p.add_argument(
        "--calcular-replaygain",
        action="store_true",
        default=False,
        help="ReplayGain (FFmpeg/EBU R128, -18 LUFS) onde falta/zerado; válido fica",
    )
    p.add_argument(
        "--replaygain-tolerante",
        action="store_true",
        default=False,
        help="com --calcular-replaygain: repete após erro (medição aproximada)",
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
        help="um valor por artista nas tags (ARTIST/ALBUMARTIST e *SORT)",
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
        help="número seguido entre discos (1 a 11; DISCNUMBER/DISCTOTAL ficam)",
    )
    # O que alterar: só tags, só capas ou os dois (padrão), igual ao qobuz.
    what = p.add_mutually_exclusive_group()
    what.add_argument(
        "--tags-only",
        dest="tags_only",
        action="store_true",
        default=False,
        help="só tags; capa intacta (Apple só p/ gênero)",
    )
    what.add_argument(
        "--covers-only",
        dest="covers_only",
        action="store_true",
        default=False,
        help="só troca a capa validada; tags intactas (COMMENT da capa)",
    )
    p.add_argument(
        "--force",
        dest="force_tags",
        action="store_true",
        default=False,
        help="recalcula tags pela config; capas não substituem uma melhor",
    )
    p.add_argument(
        "--force-covers",
        dest="force_covers",
        action="store_true",
        default=False,
        help="troca capa se a Apple validar outra (risco: outra edição)",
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
        help="sugere artistas com vírgula p/ artists_with_comma (só leitura)",
    )
    p.add_argument(
        "--report",
        dest="report",
        nargs="?",
        const="relatorio_biblioteca.html",
        default=None,
        metavar="ARQUIVO",
        help="relatório do que falta (HTML, ou CSV por .csv; só leitura)",
    )
    _add_retro_args(p)
    return p


def config_args(sub):
    p = sub.add_parser(
        "config",
        aliases=["cfg"],
        usage="tidal-dl config [show|path|get|set|completar|reset|perfis|preferencias|backup|exportar] [CHAVE] [VALOR]",
        help="mostra e altera o config.ini (show/get/set/reset/perfis)",
        description="Mostra/altera o config.ini: show, get/set, reset, perfis, backup.",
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
    p.add_argument("chave", nargs="?", default=None, metavar="CHAVE", help="chave do config.ini (get/set)")
    p.add_argument("valor", nargs="?", default=None, metavar="VALOR", help="valor novo da chave (set)")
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
    p.add_argument(
        "--force",
        action="store_true",
        default=False,
        help="com reset/completar: reaplica sem confirmação (backup antes)",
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
        description=("Fila única de links (udl/Qobuz/Tidal): adicionar, listar, retry, baixar."),
        help="fila única: adicionar, listar, repetir, retry, limpar, baixar",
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
        help="links (adicionar/nome/baixar), alvo do limpar/remover ou N do retry",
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
        help="simula adicionar/retry sem gravar, consultar nome ou baixar",
    )
    p.add_argument(
        "--force",
        dest="force_download",
        action="store_true",
        default=False,
        help="com baixar/retry: sobrescreve pela config atual",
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
        description=("Põe link na fila única e confirma com o nome, sem login."),
        help="atalho p/ fila adicionar: link na fila única, confirma o nome",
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
        help="downloads paralelos (antes do link; depois, no item)",
    )
    rede.add_argument(
        "--segment-workers",
        type=int,
        metavar="N",
        default=None,
        help="segmentos DASH em paralelo/faixa (antes do link)",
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
        description="Script de autocompletar do shell, gerado do parser real.",
    )
    p.add_argument(
        "shell",
        choices=["bash", "zsh", "fish", "powershell"],
        metavar="SHELL",
        help="bash|zsh|fish|powershell",
    )
    return p


def hooks_args(sub):
    p = sub.add_parser(
        "hooks",
        usage="tidal-dl hooks exemplos",
        help="exemplos de hooks por shell (PowerShell, CMD, bash/zsh, Termux)",
        description="Exemplos de hooks por shell; dados em TIDAL_DL_*, sem interpolar.",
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
        description="Artistas seguidos p/ conferir no Tidal e marcar revisado.",
    )
    p.add_argument(
        "--modo",
        choices=("alfabetica", "sorteio"),
        default="alfabetica",
        help="ordem alfabética ou sorteio (padrão: alfabetica)",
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
        help="artistas em JSON (id, nome, URL), sem interface nem discografia",
    )
    p.add_argument(
        "--sincronizar-checklist",
        nargs="?",
        const=True,
        default=False,
        metavar="ARQUIVO",
        help="importa a checklist do Apple Notas (padrão: tracklist-artists.txt)",
    )
    p.add_argument(
        "--espelhar",
        action="store_true",
        default=False,
        help="com --sincronizar-checklist: a Nota manda e reabre desmarcados",
    )
    p.add_argument(
        "--atualizar-seguidos",
        action="store_true",
        default=False,
        help="com --sincronizar-checklist: atualiza seguidos (login)",
    )
    return p


def sync_db_args(sub):
    p = sub.add_parser(
        "sync-db",
        usage="tidal-dl sync-db [PASTA]",
        help="restaura no banco os IDs das faixas que já estão na pasta",
        description="Restaura IDs do Tidal no banco a partir da pasta (= --sync-db).",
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
        description="Observa a pasta e injeta letras nos arquivos novos (= --watch).",
    )
    p.add_argument(
        "DIR", metavar="PASTA", nargs="?", default=None, help="pasta a observar (padrão: a do config.ini)"
    )
    _add_traducao_automatica_arg(p)
    _add_only_synced_lyrics_args(p)
    _add_provedor_arg(p)
    _add_lyrics_format_args(p)
    _add_lyrics_word_sync_arg(p)
    p.add_argument(
        "--force",
        action="store_true",
        default=False,
        help="substitui letras existentes nos arquivos novos observados",
    )
    return p


def update_args(sub):
    p = sub.add_parser(
        "update",
        aliases=["upgrade"],
        usage="tidal-dl update [--check] [-y] [--json]",
        help="confere o PyPI e atualiza o programa (pip, pipx, Docker, a-Shell)",
        description="Confere o PyPI e atualiza do jeito certo; --check só confere.",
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
    p.add_argument(
        "--force",
        action="store_true",
        default=False,
        help="reinstala a versão atual mesmo já em dia (exige confirmação ou -y)",
    )
    return p


def help_args(sub):
    p = sub.add_parser(
        "help",
        aliases=["ajuda"],
        usage="tidal-dl help [COMANDO]",
        help="mostra a tela inicial ou a ajuda de um comando",
        description="Tela inicial ou ajuda completa de um comando/alias.",
    )
    p.add_argument(
        "alvo",
        nargs="?",
        default=None,
        metavar="COMANDO",
        help="comando ou alias (omita p/ a tela inicial)",
    )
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
        help="restaura IDs do Tidal no banco a partir da pasta local",
    )
    parser.add_argument(
        "--find-duplicates",
        metavar="PASTA",
        nargs="?",
        const="DEFAULT",
        default=None,
        help="duplicadas por fingerprint (Chromaprint/AcoustID)",
    )
    parser.add_argument(
        "--watch",
        metavar="PASTA",
        nargs="?",
        const="DEFAULT",
        default=None,
        help="observa a pasta e injeta letras em arquivos novos automaticamente",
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
        help="outra conta: config/token/bancos em perfis/NOME (ou TIDAL_DL_PROFILE)",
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
        help_args,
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
            help="outra conta em perfis/NOME (ou TIDAL_DL_PROFILE)",
        )
    return parser
