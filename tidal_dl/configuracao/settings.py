"""Configuração do tidal-dl-ultra (config.ini) e settings em runtime.

Fase 4 do núcleo compartilhado: nomes, polaridades e defaults das chaves
comuns são os da tabela única do ultra-core
(``ultra_core.configuracao.CHAVES_COMUNS``) -- os mesmos do qobuz-dl-ultra.
A leitura migra as chaves antigas dos dois programas (``default_quality``,
``no_fallback``, ``fetch_lyrics``/``embed_lyrics``, ``no_lrc_files``,
``cover_size`` -> ``embedded_art_size``/``saved_art_size``,
``default_folder`` -> ``directory``): a chave nova manda quando existe, a
antiga continua valendo quando é a única presente, e nenhum config.ini
existente precisa mudar. Valor inválido é erro claro nomeando a chave --
com uma exceção: ``accent_color`` é cosmético e nunca bloqueia comando
(nome de cor básico vale e é aplicado; inválido cai na cor padrão com
aviso, ver ``configuracao/accent.py``). Pasta gravada de container iOS
antigo (UUID trocado na reinstalação do a-Shell) com sufixo
``Documents/...`` é autocorrigida na leitura: regravada uma vez como
``~/Documents/...`` no config; destino externo indisponível é
preservado sem regravar.

Só o que a plataforma impõe fica fora da tabela comum, como extras do
Tidal: vídeo (``video_directory``/``video_quality``/``remux``), a cascata
de letras opcional (``lyrics_fallback``) e ``proxy``.
"""

from __future__ import annotations

import configparser
import os
import re
from dataclasses import dataclass, field, fields
from typing import Any, Optional

from ultra_core.biblioteca.nomes import PLACEHOLDERS_PASTA_PLAYLIST
from ultra_core.configuracao import (
    CHAVES_COMUNS,
    ChaveConfig,
    ErroConfig,
    gravar_texto,
    ler_config,
    ler_valores,
    secao_padrao,
)

from tidal_dl.auxiliares.utils import (
    atomic_write_text,
    caminho_portatil_container_antigo,
    default_download_folder,
    default_video_folder,
    is_ios,
    legacy_default_video_folder,
    normalizar_pasta_download,
    validate_template,
)
from tidal_dl.configuracao.accent import resolver_accent
from tidal_dl.configuracao.constants import (
    DEFAULT_FOLDER,
    DEFAULT_PLAYLIST_FOLDER,
    DEFAULT_QUALITY,
    DEFAULT_TRACK,
    FOLDER_PLACEHOLDERS,
    QUALITY_MAP,
    TRACK_PLACEHOLDERS,
)
from tidal_dl.nucleo.exceptions import ConfigError

SECTION = "tidal"

# Toggles --no-*-tag (24) + --no-link-tags: mesmos nomes do qobuz.
_TOGGLES_TAG = (
    "no_album_artist_tag",
    "no_album_title_tag",
    "no_track_artist_tag",
    "no_track_title_tag",
    "no_release_date_tag",
    "no_media_type_tag",
    "no_release_type_tag",
    "no_genre_tag",
    "no_track_number_tag",
    "no_track_total_tag",
    "no_disc_number_tag",
    "no_disc_total_tag",
    "no_composer_tag",
    "no_conductor_tag",
    "no_ensemble_tag",
    "no_work_tag",
    "no_credits_tag",
    "no_replaygain_tag",
    "no_album_url_tag",
    "no_explicit_tag",
    "no_copyright_tag",
    "no_label_tag",
    "no_upc_tag",
    "no_isrc_tag",
    "no_link_tags",
)

# Defaults que são do serviço (a tabela comum deixa ``directory``/``quality``
# sem default de propósito: pasta e escala de qualidade são da plataforma).
# ``max_workers=3`` é o default unificado da tabela (o tidal usava 1; quem
# já tem a chave no config.ini continua com o valor dele).
# ``accent_color`` vazio = azul-aço padrão do núcleo (o assistente grava o
# valor escolhido; ``config completar`` acrescenta o padrão explícito).
_PADROES_PROGRAMA: dict[str, Any] = {
    "directory": None,  # resolvido por default_download_folder()
    "quality": DEFAULT_QUALITY,
    "accent_color": "",
    "folder_format": DEFAULT_FOLDER,
    "track_format": DEFAULT_TRACK,
    # Padrão histórico do qobuz (prefixa o disco), não o do núcleo:
    # com --multiple-disc-one-dir é este formato que nomeia a faixa, e
    # sem o disco no nome faixas de discos diferentes colidiriam. Antes
    # a chave não nomeava arquivo nenhum no tidal (subpasta mandava),
    # então trocar o padrão não renomeia biblioteca existente.
    "multiple_disc_track_format": "{disc_number}.{track_number} - {track_title_base} ({version}) {explicit}",
    "playlist_folder": DEFAULT_PLAYLIST_FOLDER,
}

# Chaves só do Tidal (vídeo/Atmos é da plataforma), na mesma tabela.
CHAVES_EXTRAS: tuple[ChaveConfig, ...] = (
    ChaveConfig("video_directory", "texto", None, descricao="pasta de downloads de vídeo"),
    ChaveConfig(
        "video_quality",
        "escolha",
        "high",
        opcoes=("low", "medium", "high"),
        descricao="qualidade de vídeo",
    ),
    ChaveConfig(
        "remux",
        "escolha",
        "auto",
        opcoes=("auto", "python", "ffmpeg", "none"),
        descricao="como converter o DASH em FLAC",
    ),
    # ffmpeg_location estilo yt-dlp: pasta que contém o binário ou o
    # arquivo dele, com expansão de ~/%VAR%/$VAR; vazio = PATH seguro
    # + $APPDIR/bin (auxiliares/ffmpeg.py). Explícito inválido é
    # indisponível com motivo, nunca cai em silêncio p/ outro ffmpeg.
    ChaveConfig(
        "ffmpeg_location",
        "texto",
        "",
        descricao="pasta ou arquivo do ffmpeg (ex.: ~/bin ou C:\\ffmpeg\\bin\\ffmpeg.exe); "
        "vazio = PATH/$APPDIR/bin; --ffmpeg-location e TIDAL_DL_FFMPEG_LOCATION também valem",
    ),
    ChaveConfig(
        "lyrics_fallback",
        "bool",
        "true",
        descricao="cascata do ultra-core quando o Tidal não tem letra sincronizada",
    ),
    # Tradução automática opt-in (desenho aprovado): chave local do
    # programa (o ultra-core >=0.10 também conhece a chave comum); o
    # efeito é o núcleo ler o atributo em OpcoesLetra.
    ChaveConfig(
        "lyrics_auto_translation",
        "bool",
        "false",
        descricao="tradução automática opt-in via Google Tradutor web não oficial "
        "(linhas da letra enviadas ao Google; só quando nenhuma fonte traz tradução humana)",
    ),
    # Layout da tradução (desenho 2027-01-01): juntas é o padrão de
    # fato dos players (principal bilíngue no mesmo timestamp, sem
    # campo duplicado); separadas é opt-in -- nenhum player comum lê
    # LYRICS-<LANG>, a tradução fica invisível na maioria deles.
    ChaveConfig(
        "lyrics_translation_layout",
        "escolha",
        "juntas",
        opcoes=("juntas", "separadas"),
        descricao="tradução juntas na principal (padrão, mesmo timestamp, sem campo duplicado) "
        "ou separadas em LYRICS-<LANG> (opt-in: nenhum player comum lê o campo, "
        "tradução invisível na maioria)",
    ),
    ChaveConfig(
        "lyrics_separate_translation",
        "bool",
        "false",
        descricao="compatibilidade: true = lyrics_translation_layout separadas, "
        "false = juntas; com as duas chaves, o layout vence",
    ),
    ChaveConfig(
        "animated_cover",
        "bool",
        "false",
        descricao="capa animada opt-in: baixa o canvas.mp4 do álbum (videoCover do Tidal), "
        "uma vez por álbum, ao lado das músicas; player sem suporte ignora o arquivo",
    ),
    ChaveConfig(
        "notificar",
        "bool",
        "false",
        descricao="notificação do sistema ao fim do download (opt-in; --notificar liga na sessão)",
    ),
    ChaveConfig(
        "proxy",
        "texto",
        "",
        descricao="proxy HTTP(S) (ex.: http://host:porta); vazio = direto/env",
    ),
    # Hooks pós-download (hooks.py), mesmas chaves do qobuz-dl-ultra. Só as
    # não-secretas entram na tabela (completar/get/set); os segredos
    # (webhook_url, webhook_secret, ntfy, ntfy_token, plex_token,
    # jellyfin_api_key) ficam fora, como credenciais: `config get` os
    # devolve como <redacted> e `config set` os recusa (ultra-core).
    ChaveConfig("events_file", "texto", "", descricao="arquivo NDJSON de eventos (--events; - = stderr)"),
    ChaveConfig("on_complete", "texto", "", descricao="comando ao concluir cada lançamento (TIDAL_DL_*)"),
    ChaveConfig("on_error", "texto", "", descricao="comando quando um lançamento termina incompleto"),
    ChaveConfig("on_finish", "texto", "", descricao="comando uma vez, no fim da sessão de download"),
    ChaveConfig(
        "hook_timeout",
        "int",
        "60",
        minimo=0,
        descricao="prazo (s) dos comandos de hook",
    ),
    ChaveConfig(
        "hook_http_timeout",
        "int",
        "10",
        minimo=0,
        descricao="prazo (s) das requisições dos hooks",
    ),
    ChaveConfig(
        "webhook_events",
        "texto",
        "",
        descricao="eventos do webhook (vazio = lançamento e sessão concluídos)",
    ),
    ChaveConfig(
        "ntfy_events",
        "texto",
        "",
        descricao="eventos do ntfy (vazio = só sessão concluída)",
    ),
    ChaveConfig(
        "rescan",
        "texto",
        "",
        descricao="servidores p/ reescanear no fim: navidrome, subsonic, plex, jellyfin",
    ),
    ChaveConfig("subsonic_url", "texto", "", descricao="URL do servidor Navidrome/Subsonic"),
    ChaveConfig("subsonic_user", "texto", "", descricao="usuário do Navidrome/Subsonic"),
    ChaveConfig("plex_url", "texto", "", descricao="URL do servidor Plex"),
    ChaveConfig(
        "plex_section",
        "texto",
        "",
        descricao="id(s) da biblioteca de música no Plex (vírgula p/ vários)",
    ),
    ChaveConfig("jellyfin_url", "texto", "", descricao="URL do servidor Jellyfin"),
    # Bloco comum de download (lote 3) + múltiplos discos/letras:
    # mesmas chaves/padrões do qobuz-dl-ultra onde a plataforma não
    # impõe diferença. ``og_cover`` nasce ligado (capa Apple HQ dos
    # lotes 4/5, mesmo padrão do qobuz; a capa do Tidal respeita
    # embedded/saved_art_size) e ``blacklist`` segue o padrão de lá
    # (blacklist.txt no diretório atual, só vale se existir).
    ChaveConfig("no_m3u", "bool", "false", descricao="não criar .m3u8 ao baixar playlists"),
    ChaveConfig("albums_only", "bool", "false", descricao="não baixar singles, EPs nem coletâneas VA"),
    ChaveConfig(
        "smart_discography", "bool", "false", descricao="filtrar spam/tributos na discografia do artista"
    ),
    ChaveConfig(
        "playlist_as_albums",
        "bool",
        "false",
        descricao="baixar itens de playlist na pasta do álbum de origem",
    ),
    ChaveConfig(
        "fallback_folder_format",
        "texto",
        DEFAULT_FOLDER,
        descricao="formato de pasta alternativo quando o principal falha",
    ),
    ChaveConfig(
        "multiple_disc_prefix", "texto", "CD", descricao="prefixo da subpasta de disco (CD 01, CD 02...)"
    ),
    ChaveConfig(
        "multiple_disc_one_dir",
        "bool",
        "false",
        descricao="multi-disco numa pasta só (nome pelo multiple_disc_track_format)",
    ),
    ChaveConfig(
        "continuous_track_numbers", "bool", "false", descricao="TRACKNUMBER seguido 1..N em multi-disco"
    ),
    # Padrão deste programa é pt-BR (a tabela comum do núcleo diz
    # "pt"): chave ausente lê pt-BR e completar grava pt-BR; valor
    # explícito no config.ini (pt, pt-PT, es, vazio = sem tradução)
    # é escolha do usuário e fica como está.
    ChaveConfig(
        "lyrics_translation_lang",
        "texto",
        "pt-BR",
        descricao="idioma alvo da tradução da letra (padrão pt-BR; vazio = sem tradução)",
    ),
    ChaveConfig(
        "only_synced_lyrics",
        "bool",
        "true",
        descricao="só grava letra sincronizada, sempre (false antigo é normalizado p/ true)",
    ),
    # Lixeira do a-Shell/iOS (tidal_dl/auxiliares/lixeira.py): limpeza automática
    # segura de ~/Documents/.Trash só no iOS, 1x/24h (espaço livre
    # baixo ou doctor --fix/cleanup --apagar destravam). Nasceram
    # locais porque o ultra-core publicado (0.10.6) ainda não as traz
    # na tabela comum; completar só acrescenta a faltante, nunca
    # sobrescreve a escolha gravada.
    ChaveConfig(
        "trash_auto_clean",
        "bool",
        "true",
        descricao="limpar a lixeira do a-Shell/iOS automaticamente (só no iOS)",
    ),
    ChaveConfig(
        "trash_retention_days",
        "int",
        "7",
        minimo=0,
        maximo=365,
        descricao="dias na lixeira do iOS antes de apagar (0 = sem espera)",
    ),
    ChaveConfig(
        "trash_max_size_mb",
        "int",
        "1024",
        minimo=0,
        maximo=1048576,
        descricao="teto da lixeira do iOS em MB (0 = sem teto; graça de 1 hora)",
    ),
    ChaveConfig(
        "og_cover", "bool", "true", descricao="capa Apple HQ; no Tidal, respeita embedded/saved_art_size"
    ),
    ChaveConfig("embed_lyrics", "bool", "true", descricao="embutir a letra nas tags (false = só .lrc)"),
    ChaveConfig(
        "multi_value_tags", "bool", "false", descricao="artistas como tags multivaloradas de verdade"
    ),
    ChaveConfig(
        "artists_with_comma",
        "texto",
        "",
        descricao="artistas com vírgula no nome, separados por ; "
        "(ex.: Tyler, The Creator; Earth, Wind & Fire)",
    ),
    ChaveConfig(
        "musicbrainz", "bool", "false", descricao="gravar IDs do MusicBrainz quando a correspondência confere"
    ),
    ChaveConfig(
        "interactive_skip_quality", "bool", "false", descricao="busca interativa não pergunta a qualidade"
    ),
    ChaveConfig("filter_label", "texto", "", descricao="baixar só lançamentos desta gravadora (nome)"),
    ChaveConfig("blacklist", "texto", "blacklist.txt", descricao="arquivo com palavras-chave para ignorar"),
    ChaveConfig(
        "since_date", "texto", "", descricao="baixar só lançamentos a partir desta data (YYYY ou YYYY-MM-DD)"
    ),
    ChaveConfig(
        "before_date", "texto", "", descricao="baixar só lançamentos até esta data (YYYY ou YYYY-MM-DD)"
    ),
    # Engine/rede (lote 3, parte B): mesmos nomes/padrões do qobuz.
    ChaveConfig("check_storage", "bool", "true", descricao="verificar espaço livre antes de cada álbum"),
    ChaveConfig(
        "verify_after_download", "bool", "false", descricao="decodificar cada faixa com ffmpeg após baixar"
    ),
    ChaveConfig(
        "segment_workers",
        "int",
        "0",
        minimo=0,
        descricao="segmentos DASH em paralelo por faixa (0 = automático)",
    ),
    ChaveConfig("download_parts", "int", "1", minimo=1, descricao="conexões por arquivo BTS inteiro (1 a 4)"),
    ChaveConfig(
        "adaptive_workers", "bool", "false", descricao="ajustar downloads simultâneos conforme falhas de rede"
    ),
    ChaveConfig("limit_rate", "texto", "", descricao="limite total de banda (ex.: 500k, 2M; 0 desliga)"),
    ChaveConfig("no_album_artist_tag", "bool", "false", descricao="não gravar a tag (album artist)"),
    ChaveConfig("no_album_title_tag", "bool", "false", descricao="não gravar a tag (album title)"),
    ChaveConfig("no_track_artist_tag", "bool", "false", descricao="não gravar a tag (track artist)"),
    ChaveConfig("no_track_title_tag", "bool", "false", descricao="não gravar a tag (track title)"),
    ChaveConfig("no_release_date_tag", "bool", "false", descricao="não gravar a tag (release date)"),
    ChaveConfig("no_media_type_tag", "bool", "false", descricao="não gravar a tag (media type)"),
    ChaveConfig("no_release_type_tag", "bool", "false", descricao="não gravar a tag (release type)"),
    ChaveConfig("no_genre_tag", "bool", "false", descricao="não gravar a tag (genre)"),
    ChaveConfig("no_track_number_tag", "bool", "false", descricao="não gravar a tag (track number)"),
    ChaveConfig("no_track_total_tag", "bool", "false", descricao="não gravar a tag (track total)"),
    ChaveConfig("no_disc_number_tag", "bool", "false", descricao="não gravar a tag (disc number)"),
    ChaveConfig("no_disc_total_tag", "bool", "false", descricao="não gravar a tag (disc total)"),
    ChaveConfig("no_composer_tag", "bool", "false", descricao="não gravar a tag (composer)"),
    ChaveConfig("no_conductor_tag", "bool", "false", descricao="não gravar a tag (conductor)"),
    ChaveConfig("no_ensemble_tag", "bool", "false", descricao="não gravar a tag (ensemble)"),
    ChaveConfig("no_work_tag", "bool", "false", descricao="não gravar a tag (work)"),
    ChaveConfig("no_credits_tag", "bool", "false", descricao="não gravar a tag (credits)"),
    ChaveConfig("no_replaygain_tag", "bool", "false", descricao="não gravar a tag (replaygain)"),
    ChaveConfig("no_album_url_tag", "bool", "false", descricao="não gravar a tag (album url)"),
    ChaveConfig("no_explicit_tag", "bool", "false", descricao="não gravar a tag (explicit)"),
    ChaveConfig("no_copyright_tag", "bool", "false", descricao="não gravar a tag (copyright)"),
    ChaveConfig("no_label_tag", "bool", "false", descricao="não gravar a tag (label)"),
    ChaveConfig("no_upc_tag", "bool", "false", descricao="não gravar a tag (upc)"),
    ChaveConfig("no_isrc_tag", "bool", "false", descricao="não gravar a tag (isrc)"),
    ChaveConfig("no_link_tags", "bool", "false", descricao="não gravar tags de link TIDAL_*_URL"),
)


# Extras locais com o mesmo nome/padrão que a tabela comum do núcleo
# pode passar a trazer (feature detection sem duplicar a chave).
_EXTRAS_QUE_O_NUCLEO_PODE_TRAZER = frozenset(
    {
        "only_synced_lyrics",
        "trash_auto_clean",
        "trash_retention_days",
        "trash_max_size_mb",
        "lyrics_translation_lang",
        "lyrics_translation_layout",
        "lyrics_separate_translation",
    }
)


def _deduplicar_extras(
    extras: tuple[ChaveConfig, ...], comuns: tuple[ChaveConfig, ...]
) -> tuple[ChaveConfig, ...]:
    """Extras sem duplicar chave que a tabela comum já traz no padrão.

    ``only_synced_lyrics`` e as chaves ``trash_*`` nasceram locais (o
    ultra-core publicado ainda não as conhece); quando o núcleo
    passar a trazê-las na tabela comum já com o mesmo padrão, a cópia
    local sai -- completar/get/set enxergam uma chave só. Se a comum
    vier com outro padrão, a local fica e substitui a comum na
    ``tabela_completa`` (também uma só), mantendo o padrão deste
    programa.
    """
    comuns_por_nome = {chave.nome: chave for chave in comuns}
    resultado = []
    for chave in extras:
        comum = comuns_por_nome.get(chave.nome)
        if (
            chave.nome in _EXTRAS_QUE_O_NUCLEO_PODE_TRAZER
            and comum is not None
            and str(comum.padrao).strip().lower() == str(chave.padrao).strip().lower()
        ):
            continue
        resultado.append(chave)
    return tuple(resultado)


CHAVES_EXTRAS = _deduplicar_extras(CHAVES_EXTRAS, tuple(CHAVES_COMUNS))


# Pastas gravadas no config que a autocorreção de container antigo alcança.
CHAVES_PASTA = ("directory", "video_directory")


def _regravar_chave_ini(texto: str, secao: str, chave: str, valor: str) -> Optional[tuple[str, str]]:
    """Troca ``chave`` na seção que a declara, preservando o resto.

    A ocorrência válida é a da seção do programa; sem ela, a de
    ``[DEFAULT]`` (herdada) -- nunca cria cópia local por cima da
    herança. Opções irmãs com o mesmo recuo são preservadas: só
    continuação de verdade (recuo maior que o da chave) sai junto
    com o valor antigo. Comentários, ordem e linhas em branco
    ficam. Devolve ``(novo_texto, seção_declarante)`` ou ``None``
    quando a chave não é declarada em nenhuma das duas. Mesmo
    desenho do deezer-dl-ultra (o ``definir_no_texto`` do núcleo
    criaria cópia local sobre o ``[DEFAULT]`` herdado).
    """
    # Mesmo cabeçalho do ConfigParser (SECTCRE, ganancioso até o
    # último "]"): comentário após o colchete vale, nome é exato
    # (caixa/espaços distinguem seção; só [DEFAULT] herda).
    padrao_secao = re.compile(r"^\s*\[(?P<nome>.+)\]")
    padrao_chave = re.compile(r"^(?P<recuo>\s*)(?P<chave>[^\s=:#;][^=:]*?)(?P<sep>\s*[=:])(?P<valor>.*)$")
    linhas = texto.splitlines()
    ocorrencias: dict[str, int] = {}
    atual = ""
    recuo_opcao: Optional[int] = None
    for i, linha in enumerate(linhas):
        if not linha.strip() or linha.lstrip()[:1] in ("#", ";"):
            continue  # branco/comentário não encerra continuação
        # Recuo como no ConfigParser: todo espaço em branco (tabulação,
        # não separável...) conta 1 caractere.
        recuo_linha = len(linha) - len(linha.lstrip())
        if recuo_opcao is not None and recuo_linha > recuo_opcao:
            continue  # continuação do valor anterior, mesmo com "[...]"
        casamento = padrao_secao.match(linha)
        if casamento:
            atual = casamento.group("nome")
            recuo_opcao = None
            continue
        casamento = padrao_chave.match(linha)
        if casamento:
            recuo_opcao = recuo_linha
            if casamento.group("chave").strip().lower() == chave and atual in (secao, "DEFAULT"):
                ocorrencias.setdefault(atual, i)
    declarante = secao if secao in ocorrencias else ("DEFAULT" if "DEFAULT" in ocorrencias else None)
    if declarante is None:
        return None
    i = ocorrencias[declarante]
    casamento = padrao_chave.match(linhas[i])
    assert casamento is not None
    recuo = len(casamento.group("recuo"))
    # Continuações do valor antigo saem (mesmo após branco/comentário,
    # como no ConfigParser); branco/comentário e opção irmã ficam.
    remover: set[int] = set()
    for j in range(i + 1, len(linhas)):
        seguinte = linhas[j]
        if not seguinte.strip() or seguinte.lstrip()[:1] in ("#", ";"):
            continue
        recuo_seguinte = len(seguinte) - len(seguinte.lstrip())
        if recuo_seguinte <= recuo:
            break  # opção irmã (mesmo recuo ou menos): preservada
        remover.add(j)
    linhas = [linha for j, linha in enumerate(linhas) if j not in remover]
    # Valor multilinha (continuação no INI): as linhas seguintes voltam
    # recuadas além da opção, senão a releitura rejeita o config inteiro.
    partes_valor = valor.split("\n")
    linhas[i] = (
        f"{casamento.group('recuo')}{casamento.group('chave')}{casamento.group('sep')} {partes_valor[0]}"
    )
    continuacoes = [f"{casamento.group('recuo')}    {parte}" for parte in partes_valor[1:]]
    linhas[i + 1 : i + 1] = continuacoes
    novo = "\n".join(linhas) + ("\n" if texto.endswith("\n") else "")
    return novo, declarante


def _autocorrigir_container_antigo(
    cfg: configparser.ConfigParser, secao: str, caminho: str, *, persistir: bool = True
) -> None:
    """Regrava uma vez pasta de container iOS antigo como ``~/Documents/...``.

    Só o sufixo ``Documents/...`` de outro container é corrigido
    (``utils.caminho_portatil_container_antigo``); destino externo
    indisponível fica preservado, sem regravar. A gravação preserva
    comentários/ordem e acontece uma vez: na leitura seguinte o
    valor já é ``~/Documents/...`` e nada muda. Com
    ``persistir=False`` (``--dry-run``: simulação não grava nada) a
    correção vale só em memória. Falha ao gravar (config
    somente-leitura) nunca bloqueia o comando: em memória a
    normalização já remapeia p/ o container atual, e a próxima
    leitura tenta de novo.
    """
    correcoes: list[tuple[str, str]] = []
    for chave in CHAVES_PASTA:
        if not cfg.has_option(secao, chave):
            continue
        bruto = cfg.get(secao, chave)
        corrigido = caminho_portatil_container_antigo(bruto)
        if corrigido and corrigido != bruto.strip():
            correcoes.append((chave, corrigido))
    if not correcoes:
        return
    texto = None
    if persistir:
        try:
            with open(caminho, encoding="utf-8") as arquivo:
                texto = arquivo.read()
        except OSError:
            texto = None
    for chave, corrigido in correcoes:
        declarante = secao
        if texto is not None:
            regravado = _regravar_chave_ini(texto, secao, chave, corrigido)
            if regravado is not None:
                texto, declarante = regravado
        cfg.set(declarante, chave, corrigido)
    if texto is not None:
        try:
            gravar_texto(caminho, texto)
        except OSError:
            pass  # só em memória desta vez; próxima leitura tenta de novo


def tamanho_capa(valor: Any) -> int:
    """``embedded_art_size``/``saved_art_size`` -> lado em px p/ a CDN.

    ``org`` (default unificado, o maior que o Tidal entrega) e qualquer
    valor não numérico viram 1280, o tamanho histórico do tidal; número
    explícito (ex.: ``640``, ou o antigo ``cover_size = 1280`` migrado)
    vale como está.
    """
    texto = str(valor or "").strip().lower()
    if texto.isdigit() and int(texto) > 0:
        return int(texto)
    return 1280


def nomes_com_virgula(settings: Any = None) -> tuple[str, ...]:
    """Nomes do ``artists_with_comma`` do config (separados por ``;``).

    Aceita também lista/tupla (settings montado à mão nos testes), como o
    ``_parse_names_with_comma`` do qobuz. A lista embutida do núcleo
    (``NOMES_COM_VIRGULA_PADRAO``) entra na união em quem grava.
    """
    bruto = getattr(settings, "artists_with_comma", "") or ""
    if isinstance(bruto, (list, tuple)):
        nomes = [str(nome).strip() for nome in bruto]
    else:
        nomes = [parte.strip() for parte in str(bruto).split(";")]
    return tuple(nome for nome in nomes if nome)


@dataclass
class TidalDLSettings:
    directory: str = field(default_factory=default_download_folder)
    video_directory: str = field(default_factory=default_video_folder)
    quality: int = DEFAULT_QUALITY
    video_quality: str = "HIGH"  # LOW | MEDIUM | HIGH (enum da API, não resolução em pixels)
    allow_quality_fallback: bool = True
    folder_format: str = DEFAULT_FOLDER
    track_format: str = DEFAULT_TRACK
    multiple_disc_track_format: str = (
        "{disc_number}.{track_number} - {track_title_base} ({version}) {explicit}"
    )
    multiple_disc_prefix: str = "CD"
    multiple_disc_one_dir: bool = False
    continuous_track_numbers: bool = False
    # Só letra sincronizada, em qualquer hipótese (2027-01-01):
    # false antigo no config.ini é normalizado p/ true na leitura.
    only_synced_lyrics: bool = True
    # Lixeira do a-Shell/iOS: limpeza automática só no iOS (fora é
    # no-op); ULTRA_TRASH_AUTO_CLEAN=0/1 sobrescreve na rodada.
    trash_auto_clean: bool = True
    trash_retention_days: int = 7  # 0-365; mais velho que isto sai
    trash_max_size_mb: int = 1024  # teto em MB; 0 = sem teto
    embed_art: bool = True
    save_cover_file: bool = True  # cover.jpg na pasta do álbum
    # Capa Apple HQ + links Apple Music (mesma chave/default do qobuz):
    # og_cover liga a busca na Apple com prova de identidade por UPC/ISRC;
    # desligada, vale só a capa do Tidal e nenhum link Apple novo.
    og_cover: bool = True
    # Canvas opt-in (desenho aprovado): padrão desligado; ligado, grava
    # canvas.mp4 uma vez por álbum, sem tocar cover.jpg/capa embutida.
    animated_cover: bool = False
    # Arquivos auxiliares (mesmas chaves/defaults do qobuz): no_credits
    # desliga o "<Álbum> - Tracklist.txt"; .report.json/report.html e
    # collection_index.jsonl são sempre gerados. musicbrainz (opt-in)
    # grava os IDs do MusicBrainz com correspondência estrita.
    no_credits: bool = False
    musicbrainz: bool = False
    # Tamanhos de capa separados, iguais ao qobuz (default "org" = maior).
    # O antigo cover_size único migra para os dois na leitura.
    embedded_art_size: str = "org"
    saved_art_size: str = "org"
    lyrics: bool = True  # busca e embute letra sincronizada
    lyrics_fallback: bool = True  # cascata do ultra-core quando o Tidal não tem letra sincronizada
    lyrics_providers: str = ""  # fontes da cascata separadas por vírgula; "" = todas
    lyrics_word_sync: bool = False  # sincronização por palavra quando a fonte oferece
    lyrics_translation_lang: str = "pt-BR"  # idioma alvo da tradução; "" explícito = sem tradução
    # Opt-in desligado por padrão: Google Tradutor web não oficial, linhas
    # da letra enviadas ao Google, só sem tradução humana (motor no núcleo).
    lyrics_auto_translation: bool = False
    # Formato x local independentes (desenho aprovado 2026-12-25):
    # padrão lrc + embutida (principal intercalada, timestamps iguais,
    # Neutron). TTML embutido vai em LYRICS_TTML; arquivo é sidecar
    # .lrc/.ttml. lyrics_word_sync é independente dos dois.
    # lyrics_ttml é a chave legada: true migra p/ ambos/ambos.
    lyrics_format: str = "lrc"  # lrc | ttml | ambos
    lyrics_location: str = "embutida"  # embutida | arquivo | ambos
    # Layout da tradução: juntas (padrão de fato dos players, principal
    # bilíngue mesmo timestamp sem campo duplicado) ou separadas
    # (opt-in; nenhum player comum lê LYRICS-<LANG>). None = não
    # explícito: o __post_init__ resolve pela compat
    # lyrics_separate_translation (true=separadas) ou pelo padrão.
    lyrics_translation_layout: Optional[str] = None
    lyrics_separate_translation: Optional[bool] = None
    lyrics_ttml: bool = False  # legada: migra p/ lyrics_format/location=ambos
    # Legados derivados de formato/local; None = não explícito na
    # construção (o __post_init__ resolve sem apagar destino).
    save_lrc: Optional[bool] = None  # grava .lrc (derivado)
    no_database: bool = False
    write_sentinel: bool = True
    disable_keyring: bool = field(default_factory=is_ios)  # a-Shell não tem keyring
    max_workers: int = 3  # default unificado; 1 = sequencial (com barra), >1 = paralelo
    progress_bar: bool = True
    progress_json: bool = False  # progresso em JSON (mesma chave do qobuz)
    interactive_layout: str = "auto"  # auto | cartao | compacto | tabela
    interactive_sort_date: bool = False  # seletor ordenado por data
    default_limit: int = 500
    retries: int = 5
    requests_per_minute: int = 240
    delay: float = 0.0  # pausa (s) entre faixas
    remux: str = "auto"  # auto | python | ffmpeg | none
    ffmpeg_location: str = ""  # pasta/arquivo do ffmpeg; "" = PATH/$APPDIR/bin
    playlist_folder: str = DEFAULT_PLAYLIST_FOLDER  # "Playlist/{playlist_title}" (singular, igual ao qobuz)
    accent_color: str = ""
    proxy: str = ""  # do config.ini
    proxy_cli: str = ""  # do --proxy (não grava no INI; ver net.proxy_efetivo)

    # Bloco comum de download (lote 3), mesmos nomes do qobuz.
    no_m3u: bool = False
    albums_only: bool = False
    smart_discography: bool = False
    playlist_as_albums: bool = False
    fallback_folder_format: str = DEFAULT_FOLDER
    embed_lyrics: Optional[bool] = None  # embute LRC (derivado)
    multi_value_tags: bool = False
    # Nomes com vírgula protegidos na quebra multivalorada, separados por
    # ";" (mesma chave/formato do qobuz; `tags --suggest-names` sugere).
    artists_with_comma: str = ""
    interactive_skip_quality: bool = False
    filter_label: str = ""
    blacklist: str = "blacklist.txt"
    since_date: str = ""
    before_date: str = ""
    # Engine/rede (lote 3, parte B).
    check_storage: bool = True
    verify_after_download: bool = False
    segment_workers: int = 0  # 0 = automático (orçamento de conexões)
    download_parts: int = 1
    adaptive_workers: bool = False
    no_pipeline: bool = False  # só flag de sessão, como no qobuz
    limit_rate: str = ""
    # Só de sessão (flags do dl, sem chave de config, como no qobuz):
    dry_run: bool = False
    force_download: bool = False  # --force da sessão: sobrescreve pela config atual
    so_videos: bool = False  # --so-videos: álbum/playlist/artista só vídeos
    sem_videos: bool = False  # --sem-videos: ignora os vídeos, só as músicas
    abrir_pasta: bool = False  # --abrir-pasta: abre o destino ao terminar
    notificar: bool = False  # notificação opt-in (config notificar/--notificar)
    tag_only: bool = False
    no_album_artist_tag: bool = False
    no_album_title_tag: bool = False
    no_track_artist_tag: bool = False
    no_track_title_tag: bool = False
    no_release_date_tag: bool = False
    no_media_type_tag: bool = False
    no_release_type_tag: bool = False
    no_genre_tag: bool = False
    no_track_number_tag: bool = False
    no_track_total_tag: bool = False
    no_disc_number_tag: bool = False
    no_disc_total_tag: bool = False
    no_composer_tag: bool = False
    no_conductor_tag: bool = False
    no_ensemble_tag: bool = False
    no_work_tag: bool = False
    no_credits_tag: bool = False
    no_replaygain_tag: bool = False
    no_album_url_tag: bool = False
    no_explicit_tag: bool = False
    no_copyright_tag: bool = False
    no_label_tag: bool = False
    no_upc_tag: bool = False
    no_isrc_tag: bool = False
    no_link_tags: bool = False

    _letra_sem_destino: bool = field(default=False, repr=False, compare=False)
    # --no-lrc-files suprime só o destino .lrc arquivo (devin #174):
    # não muda formato/local nem a LRC embutida.
    _sem_lrc_arquivo: bool = field(default=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        self._resolver_layout_traducao()
        formato_padrao = str(self.lyrics_format or "lrc").strip().lower() == "lrc"
        local_padrao = str(self.lyrics_location or "embutida").strip().lower() == "embutida"
        embed_explicito = self.embed_lyrics is not None
        save_explicito = self.save_lrc is not None
        if (
            self.lyrics_ttml
            and formato_padrao
            and local_padrao
            and not embed_explicito
            and not save_explicito
        ):
            # Legado lyrics_ttml=true: superset ambos/ambos, sem apagar.
            self.lyrics_format = "ambos"
            self.lyrics_location = "ambos"
        elif formato_padrao and local_padrao and (embed_explicito or save_explicito):
            # Construção direta legada (testes/código antigo): o local
            # deriva dos booleanos explícitos, como na migração do INI.
            if embed_explicito and save_explicito:
                if self.embed_lyrics and self.save_lrc:
                    self.lyrics_location = "ambos"
                elif self.save_lrc:
                    self.lyrics_location = "arquivo"
                elif not self.embed_lyrics and not self.save_lrc:
                    self._letra_sem_destino = True
            elif save_explicito and self.save_lrc:
                self.lyrics_location = "ambos"  # embutir era o padrão histórico
            elif embed_explicito and not self.embed_lyrics:
                self.lyrics_location = "arquivo"  # .lrc era o padrão histórico
        self.sincronizar_destinos_letra()

    def _resolver_layout_traducao(self) -> None:
        """Layout explícito vence; compat decide sem ele; padrão juntas."""
        from tidal_dl.letras.layout import resolver_layout

        try:
            self.lyrics_translation_layout = resolver_layout(self)
        except ValueError as exc:
            raise ConfigError(str(exc)) from exc
        self.lyrics_separate_translation = self.lyrics_translation_layout == "separadas"

    def sincronizar_destinos_letra(self) -> None:
        """Valida formato/local e deriva embed_lyrics/save_lrc legados.

        Valor inválido é ``ConfigError`` claro nomeando a chave e os
        valores aceitos -- nunca fallback silencioso.
        """
        formato = str(self.lyrics_format or "").strip().lower()
        local = str(self.lyrics_location or "").strip().lower()
        if formato not in ("lrc", "ttml", "ambos"):
            raise ConfigError(f"lyrics_format inválido: {self.lyrics_format!r} (valores: lrc, ttml, ambos)")
        if local not in ("embutida", "arquivo", "ambos"):
            raise ConfigError(
                f"lyrics_location inválido: {self.lyrics_location!r} (valores: embutida, arquivo, ambos)"
            )
        self.lyrics_format, self.lyrics_location = formato, local
        if self._letra_sem_destino:
            self.embed_lyrics = False
            self.save_lrc = False
            return
        self.embed_lyrics = local in ("embutida", "ambos")
        self.save_lrc = (
            formato in ("lrc", "ambos") and local in ("arquivo", "ambos") and not self._sem_lrc_arquivo
        )

    def destinos_letra(self) -> Any:
        """``DestinosLetra`` do núcleo, ou None sem destino (legado)."""
        if self._letra_sem_destino:
            return None
        import inspect

        from ultra_core.letras.provedores import destinos_letra

        # Núcleo publicado sem layout não recebe o argumento que não
        # declara (quem aplica o layout é este programa); núcleo novo
        # recebe. Filtrar pela assinatura, sem try/except de TypeError
        # mascarando erro de verdade dentro da chamada.
        extras: dict[str, Any] = {}
        if "lyrics_translation_layout" in inspect.signature(destinos_letra).parameters:
            extras["lyrics_translation_layout"] = self.lyrics_translation_layout
        destinos = destinos_letra(self.lyrics_format, self.lyrics_location, **extras)
        if not self._sem_lrc_arquivo:
            return destinos
        from types import SimpleNamespace

        return SimpleNamespace(
            formato=destinos.formato,
            local=destinos.local,
            lrc_embutida=destinos.lrc_embutida,
            lrc_arquivo=False,
            ttml_embutida=destinos.ttml_embutida,
            ttml_arquivo=destinos.ttml_arquivo,
            algum=bool(destinos.lrc_embutida or destinos.ttml_embutida or destinos.ttml_arquivo),
            lyrics_translation_layout=self.lyrics_translation_layout,
        )

    # Compatibilidade: o tamanho único antigo continua legível como o da
    # capa embutida (quem gravava cover_size=1280 lê o mesmo número).
    @property
    def cover_size(self) -> int:
        return tamanho_capa(self.embedded_art_size)

    @cover_size.setter
    def cover_size(self, valor: int) -> None:
        self.embedded_art_size = str(valor)
        self.saved_art_size = str(valor)

    # -- validação ---------------------------------------------------------

    def _normalizar_pastas(self, *, estrito: bool) -> None:
        """``directory``/``video_directory`` normalizadas já na partida.

        No a-Shell, ``~/...`` no config.ini expandia pelo ``$HOME`` do
        Python (raiz do container, um nível acima do ``Documents``) e o
        download morria com ``[Errno 1] Operation not permitted`` depois
        do cabeçalho. A normalização (``utils.normalizar_pasta_download``)
        traz ``~/...`` e absoluto de container sem ``/Documents`` p/
        dentro de ``~/Documents``. Estrito (``validate``): vazio/raiz é
        ``ConfigError`` nomeando a chave e o caminho. Não-estrito (ler o
        config p/ comando offline/doctor): o valor quebrado fica como
        veio, p/ o doctor rodar e apontar o problema em vez de cair.
        """
        for nome in ("directory", "video_directory"):
            try:
                setattr(
                    self,
                    nome,
                    normalizar_pasta_download(getattr(self, nome), nome),
                )
            except ValueError as exc:
                if estrito:
                    raise ConfigError(str(exc)) from exc

    def validate(self) -> None:
        # accent_color nunca é erro: nome válido vira o RGB da cor e
        # inválido vira a cor padrão com aviso (configuracao/accent.py).
        self.accent_color = resolver_accent(self.accent_color)
        self.sincronizar_destinos_letra()
        self._normalizar_pastas(estrito=True)
        if self.quality not in QUALITY_MAP:
            raise ConfigError(f"quality inválida: {self.quality} (use 0-4)")
        if self.remux not in ("auto", "python", "ffmpeg", "none"):
            raise ConfigError(f"remux inválido: {self.remux}")
        self.video_quality = (self.video_quality or "HIGH").upper()
        if self.video_quality not in ("LOW", "MEDIUM", "HIGH"):
            raise ConfigError(f"video_quality inválida: {self.video_quality} (use LOW, MEDIUM ou HIGH)")
        if self.interactive_layout not in ("auto", "cartao", "compacto", "tabela"):
            raise ConfigError(
                f"interactive_layout inválido: {self.interactive_layout} "
                "(use auto, cartao, compacto ou tabela)"
            )
        self.trash_retention_days = max(0, min(int(self.trash_retention_days), 365))
        self.trash_max_size_mb = max(0, min(int(self.trash_max_size_mb), 1048576))
        self.max_workers = max(1, min(int(self.max_workers), 16))
        self.retries = max(1, min(int(self.retries), 10))
        for name, tpl, allowed in (
            ("folder_format", self.folder_format, FOLDER_PLACEHOLDERS),
            ("track_format", self.track_format, TRACK_PLACEHOLDERS),
            ("multiple_disc_track_format", self.multiple_disc_track_format, TRACK_PLACEHOLDERS),
            ("fallback_folder_format", self.fallback_folder_format, FOLDER_PLACEHOLDERS),
            ("playlist_folder", self.playlist_folder, PLACEHOLDERS_PASTA_PLAYLIST),
        ):
            bad = validate_template(tpl, allowed)
            if bad:
                raise ConfigError(
                    f"{name} usa placeholders desconhecidos: {', '.join(bad)}. "
                    f"Válidos: {', '.join(sorted(allowed))}"
                )
        # Datas do filtro de lançamento: normaliza (ano -> ano inteiro)
        # e recusa formato inválido nomeando a chave -- flag parseada e
        # ignorada era o bug que o lote 3 corrige.
        from tidal_dl.ui.selecao import normalizar_data, normalizar_filtro_gravadora

        try:
            self.since_date = normalizar_data(self.since_date) or ""
            self.before_date = normalizar_data(self.before_date, fim=True) or ""
        except ValueError as exc:
            raise ConfigError(str(exc)) from exc
        if self.since_date and self.before_date and self.since_date > self.before_date:
            raise ConfigError(
                f"since_date ({self.since_date}) depois de before_date "
                f"({self.before_date}): nenhum lançamento entra no intervalo"
            )
        self.filter_label = normalizar_filtro_gravadora(self.filter_label) or ""
        for nome in ("embedded_art_size", "saved_art_size"):
            valor = str(getattr(self, nome) or "org").strip().lower()
            if valor not in ("max", "org") and not (valor.isdigit() and int(valor) > 0):
                raise ConfigError(f"{nome} inválido: {valor!r} (use um número de pixels, max ou org)")
            setattr(self, nome, valor)
        if not str(self.multiple_disc_prefix or "").strip():
            raise ConfigError("multiple_disc_prefix vazio (ex.: CD)")
        self.segment_workers = max(0, min(int(self.segment_workers or 0), 16))
        self.download_parts = max(1, min(int(self.download_parts or 1), 4))
        # limit-rate inválido é erro claro já na validação (flag, config
        # ou TIDAL_DL_LIMIT_RATE), nunca um limite silenciosamente off.
        from tidal_dl.rede import RedeErro, interpretar_taxa

        bruto_limite = self.limit_rate or os.environ.get("TIDAL_DL_LIMIT_RATE", "")
        try:
            interpretar_taxa(bruto_limite)
        except RedeErro as exc:
            raise ConfigError(str(exc)) from exc

    # -- config.ini --------------------------------------------------------

    @classmethod
    def from_config(cls, config_file: str, *, persistir: bool = True) -> "TidalDLSettings":
        """Lê o config.ini pela tabela unificada do núcleo (com migração).

        Seção ``[tidal]`` quando existe, senão ``[DEFAULT]`` (formato
        antigo). Chave desconhecida é ignorada; valor inválido levanta
        ``ConfigError`` nomeando a chave -- nada de fallback silencioso.
        ``persistir=False`` (``--dry-run``) não grava nada: nem a
        autocorreção de container antigo regrava o config.ini.
        """
        base = cls()
        if not os.path.isfile(config_file):
            base._normalizar_pastas(estrito=False)
            return cls._com_env_disable_keyring(base)
        try:
            cfg = ler_config(config_file)
            secao = secao_padrao(cfg, SECTION)
            # Container iOS antigo (UUID trocado na reinstalação do
            # a-Shell): pasta gravada com sufixo Documents/... é
            # regravada uma vez como ~/Documents/... e o aviso de
            # destino indisponível some; externo indisponível é
            # preservado sem regravar.
            _autocorrigir_container_antigo(cfg, secao, config_file, persistir=persistir)
            # accent_color resolvido ANTES da tabela do núcleo: o
            # ultra-core 0.9.1 só aceita R;G;B e levantava ErroConfig
            # para "red"/inválido, bloqueando até o login. Nome válido
            # vira o RGB da cor; inválido, a cor padrão com aviso --
            # só em memória, o config.ini do usuário não é reescrito.
            if cfg.has_option(secao, "accent_color"):
                cfg.set(
                    secao,
                    "accent_color",
                    resolver_accent(cfg.get(secao, "accent_color")),
                )
            padroes = {
                nome: (getattr(base, nome) if valor is None else valor)
                for nome, valor in _PADROES_PROGRAMA.items()
            }
            # disable_keyring: no iOS o padrão é automático (a-Shell sem
            # keyring); a tabela comum diz false, o programa injeta o dele.
            padroes["disable_keyring"] = base.disable_keyring
            padroes["video_directory"] = base.video_directory
            # Só sincronizada é o padrão mesmo se a tabela do núcleo
            # instalado ainda não trouxer a chave (ou trouxer outro
            # padrão): config sem a chave lê true; false explícito
            # no config.ini continua valendo (ler_valores só usa o
            # padrão do programa quando a chave está ausente).
            padroes["only_synced_lyrics"] = True
            # Layout x compat: a tabela preenche padrões dos dois, mas
            # só o que está no arquivo é explícito -- layout ausente
            # não pode vencer lyrics_separate_translation=true gravado.
            layout_explicito = cfg.has_option(secao, "lyrics_translation_layout")
            separada_explicita = cfg.has_option(secao, "lyrics_separate_translation")
            valores = ler_valores(cfg, secao, extras=CHAVES_EXTRAS, padroes_programa=padroes)
            if not layout_explicito:
                valores.pop("lyrics_translation_layout", None)
            if not separada_explicita:
                valores.pop("lyrics_separate_translation", None)
            # Regra absoluta: false antigo não reabre a plana.
            valores["only_synced_lyrics"] = True
            video_configurado = valores.get("video_directory")
            if video_configurado:
                # Configs antigos normalmente gravaram o default relativo
                # "TidalVideos"; migra só esse destino, sem tocar em pastas
                # de vídeo personalizadas.
                try:
                    legado = normalizar_pasta_download(legacy_default_video_folder(), "video_directory")
                    atual = normalizar_pasta_download(video_configurado, "video_directory")
                    if os.path.normcase(os.path.abspath(atual)) == os.path.normcase(os.path.abspath(legado)):
                        valores["video_directory"] = base.video_directory
                except ValueError:
                    # A leitura do config é best-effort para doctor/offline;
                    # a validação estrita informa a pasta inválida depois.
                    pass
        except ErroConfig as exc:
            raise ConfigError(str(exc)) from exc
        nomes = {f.name for f in fields(cls)}
        kwargs = {nome: valor for nome, valor in valores.items() if nome in nomes}
        # embed_lyrics/save_lrc são derivados: a migração do núcleo já
        # pôs o efeito deles (e de lyrics_ttml) em
        # lyrics_format/lyrics_location; os booleanos da tabela
        # (defaults true/true) não podem recriar o local antigo.
        kwargs.pop("embed_lyrics", None)
        kwargs.pop("save_lrc", None)
        # video_quality na tabela é minúscula (escolha); em runtime é o
        # enum da API em maiúsculas, como sempre foi.
        if "video_quality" in kwargs:
            kwargs["video_quality"] = str(kwargs["video_quality"]).upper()
        st = cls(**kwargs)
        # Sem expanduser cru: "~/..." no a-Shell tem que cair em
        # ~/Documents, não na raiz do container (ver _normalizar_pastas).
        st._normalizar_pastas(estrito=False)
        return cls._com_env_disable_keyring(st)

    @staticmethod
    def _com_env_disable_keyring(st: "TidalDLSettings") -> "TidalDLSettings":
        """TIDAL_DL_DISABLE_KEYRING vence o config.ini (como no qobuz)."""
        do_ambiente = os.environ.get("TIDAL_DL_DISABLE_KEYRING")
        if do_ambiente is not None:
            texto = do_ambiente.strip().lower()
            if texto in ("1", "true", "yes", "y", "on", "sim", "s"):
                st.disable_keyring = True
            elif texto in ("0", "false", "no", "n", "off", "nao", "não", ""):
                st.disable_keyring = False
        return st

    def apply_args(self, args: Any) -> "TidalDLSettings":
        """Sobrepõe por argumentos (só os que o usuário realmente passou)."""
        mapping = {
            "directory": "directory",
            "video_directory": "video_directory",
            "quality": "quality",
            "video_quality": "video_quality",
            "folder_format": "folder_format",
            "track_format": "track_format",
            "max_workers": "max_workers",
            "delay": "delay",
            "remux": "remux",
            "ffmpeg_location": "ffmpeg_location",
            "proxy": "proxy_cli",
            "fallback_folder_format": "fallback_folder_format",
            "multiple_disc_prefix": "multiple_disc_prefix",
            "multiple_disc_track_format": "multiple_disc_track_format",
            "embedded_art_size": "embedded_art_size",
            "saved_art_size": "saved_art_size",
            "filter_label": "filter_label",
            "blacklist": "blacklist",
            "since": "since_date",
            "before": "before_date",
            "segment_workers": "segment_workers",
            "download_parts": "download_parts",
            "limit_rate": "limit_rate",
        }
        for arg, attr in mapping.items():
            val = getattr(args, arg, None)
            if val is not None:
                if attr == "video_quality":
                    val = str(val).upper()
                # directory/video_directory crus: quem expande/normaliza
                # é o validate() (~/... no a-Shell -> ~/Documents, não a
                # raiz do container que o expanduser cru devolveria).
                setattr(self, attr, val)
        if getattr(args, "no_db", False):
            self.no_database = True
        if getattr(args, "no_sentinel", False):
            self.write_sentinel = False
        if getattr(args, "no_progress", False):
            self.progress_bar = False
        if getattr(args, "progress_json", False):
            self.progress_json = True
        if getattr(args, "no_lyrics", False):
            self.lyrics = False
        if getattr(args, "no_lyrics_fallback", False):
            self.lyrics_fallback = False
        if getattr(args, "no_fallback", False):
            self.allow_quality_fallback = False
        # Pares liga/desliga da sessão (igual ao qobuz): a negativa
        # desliga mesmo com true no config.ini e vence se as duas
        # vierem juntas; a positiva liga mesmo com false.
        if getattr(args, "no_embed_art", False):
            self.embed_art = False
        elif getattr(args, "embed_art", False):
            self.embed_art = True
        if getattr(args, "no_cover", False):
            # Igual ao qobuz: --no-cover é "não salvar o cover.jpg";
            # embutir é outra chave (embed_art / -e). Antes o tidal
            # desligava os dois com uma flag só.
            self.save_cover_file = False
        if getattr(args, "no_og_cover", False):
            self.og_cover = False
        elif getattr(args, "og_cover", False):
            self.og_cover = True
        if getattr(args, "animated_cover", False):
            self.animated_cover = True
        if getattr(args, "no_credits", False):
            self.no_credits = True
        if getattr(args, "with_credits", False):
            self.no_credits = False
        # --no-only-synced-lyrics é aceita por compatibilidade, sem
        # efeito: plana nunca entra (regra absoluta).
        self.only_synced_lyrics = True
        # Flags novas explícitas vencem; legadas suprimem só o
        # destino delas (--no-lrc-files não toca a LRC embutida).
        if getattr(args, "lyrics_ttml", False):
            self.lyrics_ttml = True
            self.lyrics_format = "ambos"
            self.lyrics_location = "ambos"
            self._letra_sem_destino = False
            self._sem_lrc_arquivo = False
        formato_flag = getattr(args, "lyrics_format", None)
        if formato_flag is not None:
            self.lyrics_format = str(formato_flag)
            self._letra_sem_destino = False
        local_flag = getattr(args, "lyrics_location", None)
        if local_flag is not None:
            self.lyrics_location = str(local_flag)
            self._letra_sem_destino = False
            self._sem_lrc_arquivo = False
        if getattr(args, "no_embed_lyrics", False) and local_flag is None:
            self.lyrics_location = "arquivo"
            self._letra_sem_destino = False
        if getattr(args, "no_lrc_files", False) and local_flag is None:
            self._sem_lrc_arquivo = True
            if self.lyrics_format == "lrc" and self.lyrics_location == "arquivo":
                # Só havia o .lrc: nenhum destino (não passa a embutir).
                self._letra_sem_destino = True
        self.sincronizar_destinos_letra()
        if getattr(args, "lyrics_word_sync", False):
            self.lyrics_word_sync = True
        # Layout da tradução: flag de layout vence a compat na sessão.
        layout_flag = getattr(args, "lyrics_translation_layout", None)
        if layout_flag is not None:
            self.lyrics_translation_layout = str(layout_flag)
            self._resolver_layout_traducao()
        elif getattr(args, "no_lyrics_separate_translation", False):
            self.lyrics_translation_layout = "juntas"
            self._resolver_layout_traducao()
        elif getattr(args, "lyrics_separate_translation", False):
            self.lyrics_translation_layout = "separadas"
            self._resolver_layout_traducao()
        if getattr(args, "no_lyrics_auto_translation", False):
            self.lyrics_auto_translation = False
        elif getattr(args, "lyrics_auto_translation", False):
            self.lyrics_auto_translation = True
        provedores = getattr(args, "lyrics_providers", None)
        if provedores:
            # --provedor pode repetir e cada uso traz uma lista.
            provedores = [
                nome
                for grupo in provedores
                for nome in (grupo if isinstance(grupo, (list, tuple)) else [grupo])
            ]
            from tidal_dl.letras.lyrics import normalizar_provedores_tidal

            try:
                self.lyrics_providers = ",".join(normalizar_provedores_tidal(provedores))
            except ValueError as exc:
                raise ConfigError(str(exc)) from exc
        for nome in (
            "albums_only",
            "no_m3u",
            "smart_discography",
            "playlist_as_albums",
            "multiple_disc_one_dir",
            "continuous_track_numbers",
            "multi_value_tags",
            "musicbrainz",
            "dry_run",
            "so_videos",
            "sem_videos",
            "abrir_pasta",
            "notificar",
            "tag_only",
            "force_download",
        ):
            if getattr(args, nome, False):
                setattr(self, nome, True)
        if self.so_videos and self.sem_videos:
            raise ConfigError("--so-videos e --sem-videos se anulam: use só um dos dois")
        if getattr(args, "no_multi_tags", False):
            self.multi_value_tags = False
        if getattr(args, "verify_after_download", False):
            self.verify_after_download = True
        if getattr(args, "check_storage", None) is not None:
            self.check_storage = bool(args.check_storage)
        if getattr(args, "adaptive_workers", False):
            self.adaptive_workers = True
        if getattr(args, "no_pipeline", False):
            self.no_pipeline = True
        if getattr(args, "sort_date", False):
            self.interactive_sort_date = True
        if getattr(args, "skip_quality", False):
            self.interactive_skip_quality = True
        for nome in _TOGGLES_TAG:
            if getattr(args, nome, False):
                setattr(self, nome, True)
        # --ui é densidade (compact|comfortable); valor antigo de layout
        # (cartao|compacto|tabela) mapeia p/ o layout do seletor, e
        # --layout explícito manda. ui_layout é o nome antigo do dest.
        from tidal_dl.cli.commands import normalizar_ui

        _densidade, layout = normalizar_ui(
            getattr(args, "ui", None) or getattr(args, "ui_layout", None),
            getattr(args, "interactive_layout", None),
        )
        if layout:
            self.interactive_layout = str(layout)
        # Pastas relativas/~/.../de container no iOS: a normalização da
        # partida mora no validate() (_normalizar_pastas), valendo p/
        # flag, config.ini e construção direta -- antes só o relativo
        # passado por flag era prefixado aqui, e "~/..." (config ou -d)
        # expandia p/ a raiz do container e morria com EPERM.
        self.validate()
        return self

    def save(self, config_file: str) -> None:
        """Grava todas as chaves (nomes unificados) preservando o resto.

        Chaves de outra seção ficam; comentários não sobrevivem ao
        configparser (quem edita preservando o arquivo é o
        ``config set/completar`` do núcleo). Chaves antigas migradas saem,
        porque a nova já carrega o valor. Gravação atômica 0600.
        """
        import configparser
        import io

        cfg = configparser.ConfigParser(interpolation=None)
        if os.path.isfile(config_file):
            cfg.read(config_file, encoding="utf-8")
        if not cfg.has_section(SECTION):
            cfg.add_section(SECTION)
        for antiga in (
            "cover_size",
            "default_quality",
            "default_folder",
            "no_fallback",
            "no_lrc_files",
            "fetch_lyrics",
            "embed_lyrics",
        ):
            cfg.remove_option(SECTION, antiga)
        for f in fields(self):
            if f.name.startswith("_") or f.name in (
                "proxy_cli",
                "dry_run",
                "force_download",
                "tag_only",
                "no_pipeline",
                "sem_videos",
                "abrir_pasta",
            ):
                continue  # sessão: não vão ao config.ini
            val = getattr(self, f.name)
            if f.name == "video_quality":
                val = str(val).lower()
            cfg.set(SECTION, f.name, str(val).lower() if isinstance(val, bool) else str(val))
        buf = io.StringIO()
        cfg.write(buf)
        atomic_write_text(config_file, buf.getvalue(), mode=0o600)
