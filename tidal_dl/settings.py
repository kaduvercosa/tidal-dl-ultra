"""Configuração do tidal-dl-ultra (config.ini) e settings em runtime.

Fase 4 do núcleo compartilhado: nomes, polaridades e defaults das chaves
comuns são os da tabela única do ultra-core
(``ultra_core.configuracao.CHAVES_COMUNS``) -- os mesmos do qobuz-dl-ultra.
A leitura migra as chaves antigas dos dois programas (``default_quality``,
``no_fallback``, ``fetch_lyrics``/``embed_lyrics``, ``no_lrc_files``,
``cover_size`` -> ``embedded_art_size``/``saved_art_size``,
``default_folder`` -> ``directory``): a chave nova manda quando existe, a
antiga continua valendo quando é a única presente, e nenhum config.ini
existente precisa mudar. Valor inválido é erro claro nomeando a chave.

Só o que a plataforma impõe fica fora da tabela comum, como extras do
Tidal: vídeo (``video_directory``/``video_quality``/``remux``), a cascata
de letras opcional (``lyrics_fallback``) e ``proxy``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from typing import Any

from ultra_core.biblioteca.nomes import PLACEHOLDERS_PASTA_PLAYLIST
from ultra_core.configuracao import (
    ChaveConfig,
    ErroConfig,
    ler_config,
    ler_valores,
    secao_padrao,
)

from tidal_dl.constants import (
    DEFAULT_FOLDER,
    DEFAULT_MULTIPLE_DISC_TRACK,
    DEFAULT_PLAYLIST_FOLDER,
    DEFAULT_QUALITY,
    DEFAULT_TRACK,
    FOLDER_PLACEHOLDERS,
    QUALITY_MAP,
    TRACK_PLACEHOLDERS,
)
from tidal_dl.exceptions import ConfigError
from tidal_dl.utils import (
    atomic_write_text,
    default_download_folder,
    default_video_folder,
    is_ios,
    validate_template,
)

SECTION = "tidal"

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
    "multiple_disc_track_format": DEFAULT_MULTIPLE_DISC_TRACK,
    "playlist_folder": DEFAULT_PLAYLIST_FOLDER,
}

# Chaves só do Tidal (vídeo/Atmos é da plataforma), na mesma tabela.
CHAVES_EXTRAS: tuple[ChaveConfig, ...] = (
    ChaveConfig("video_directory", "texto", None, descricao="pasta de downloads de vídeo"),
    ChaveConfig(
        "video_quality", "escolha", "high",
        opcoes=("low", "medium", "high"), descricao="qualidade de vídeo",
    ),
    ChaveConfig(
        "remux", "escolha", "auto",
        opcoes=("auto", "python", "ffmpeg", "none"),
        descricao="como converter o DASH em FLAC",
    ),
    ChaveConfig(
        "lyrics_fallback", "bool", "true",
        descricao="cascata do ultra-core quando o Tidal não tem letra sincronizada",
    ),
    ChaveConfig(
        "proxy", "texto", "",
        descricao="proxy HTTP(S) (ex.: http://host:porta); vazio = direto/env",
    ),
    # Hooks pós-download (hooks.py), mesmas chaves do qobuz-dl-ultra. Só as
    # não-secretas entram na tabela (completar/get/set); os segredos
    # (webhook_url, webhook_secret, ntfy, ntfy_token, plex_token,
    # jellyfin_api_key) ficam fora, como credenciais: `config get` os
    # devolve como <redacted> e `config set` os recusa (ultra-core).
    ChaveConfig(
        "hook_http_timeout", "int", "10", minimo=0,
        descricao="prazo (s) das requisições dos hooks",
    ),
    ChaveConfig(
        "webhook_events", "texto", "",
        descricao="eventos do webhook (vazio = lançamento e sessão concluídos)",
    ),
    ChaveConfig(
        "ntfy_events", "texto", "",
        descricao="eventos do ntfy (vazio = só sessão concluída)",
    ),
    ChaveConfig(
        "rescan", "texto", "",
        descricao="servidores p/ reescanear no fim: plex, jellyfin",
    ),
    ChaveConfig("plex_url", "texto", "", descricao="URL do servidor Plex"),
    ChaveConfig(
        "plex_section", "texto", "",
        descricao="id(s) da biblioteca de música no Plex (vírgula p/ vários)",
    ),
    ChaveConfig("jellyfin_url", "texto", "", descricao="URL do servidor Jellyfin"),
    # Múltiplos discos / letras: mesmas chaves do qobuz-dl-ultra.
    ChaveConfig("multiple_disc_prefix", "texto", "CD",
                descricao="prefixo da subpasta de disco (CD 01, CD 02...)"),
    ChaveConfig("multiple_disc_one_dir", "bool", "false",
                descricao="todos os discos no mesmo diretório base"),
    ChaveConfig("continuous_track_numbers", "bool", "false",
                descricao="TRACKNUMBER seguido (1..N) em álbuns com vários discos"),
    ChaveConfig("only_synced_lyrics", "bool", "false",
                descricao="só grava letra sincronizada (descarta a plana)"),
)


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


@dataclass
class TidalDLSettings:
    directory: str = field(default_factory=default_download_folder)
    video_directory: str = field(default_factory=default_video_folder)
    quality: int = DEFAULT_QUALITY
    video_quality: str = "HIGH"  # LOW | MEDIUM | HIGH (enum da API, não resolução em pixels)
    allow_quality_fallback: bool = True
    folder_format: str = DEFAULT_FOLDER
    track_format: str = DEFAULT_TRACK
    multiple_disc_track_format: str = DEFAULT_MULTIPLE_DISC_TRACK
    multiple_disc_prefix: str = "CD"
    multiple_disc_one_dir: bool = False
    continuous_track_numbers: bool = False
    only_synced_lyrics: bool = False
    embed_art: bool = True
    save_cover_file: bool = True  # cover.jpg na pasta do álbum
    # Capa Apple HQ + links Apple Music (mesma chave/default do qobuz):
    # og_cover liga a busca na Apple com prova de identidade por UPC/ISRC;
    # desligada, vale só a capa do Tidal e nenhum link Apple novo.
    og_cover: bool = True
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
    lyrics_translation_lang: str = "pt"  # idioma da tradução bilíngue; "" = sem tradução
    save_lrc: bool = True  # grava .lrc quando há letra sincronizada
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
    playlist_folder: str = DEFAULT_PLAYLIST_FOLDER  # "Playlist/{playlist_title}" (singular, igual ao qobuz)
    accent_color: str = ""
    proxy: str = ""  # do config.ini
    proxy_cli: str = ""  # do --proxy (não grava no INI; ver net.proxy_efetivo)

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

    def validate(self) -> None:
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
        self.max_workers = max(1, min(int(self.max_workers), 16))
        self.retries = max(1, min(int(self.retries), 10))
        for name, tpl, allowed in (
            ("folder_format", self.folder_format, FOLDER_PLACEHOLDERS),
            ("track_format", self.track_format, TRACK_PLACEHOLDERS),
            ("multiple_disc_track_format", self.multiple_disc_track_format, TRACK_PLACEHOLDERS),
            ("playlist_folder", self.playlist_folder, PLACEHOLDERS_PASTA_PLAYLIST),
        ):
            bad = validate_template(tpl, allowed)
            if bad:
                raise ConfigError(
                    f"{name} usa placeholders desconhecidos: {', '.join(bad)}. "
                    f"Válidos: {', '.join(sorted(allowed))}"
                )

    # -- config.ini --------------------------------------------------------

    @classmethod
    def from_config(cls, config_file: str) -> "TidalDLSettings":
        """Lê o config.ini pela tabela unificada do núcleo (com migração).

        Seção ``[tidal]`` quando existe, senão ``[DEFAULT]`` (formato
        antigo). Chave desconhecida é ignorada; valor inválido levanta
        ``ConfigError`` nomeando a chave -- nada de fallback silencioso.
        """
        base = cls()
        if not os.path.isfile(config_file):
            return cls._com_env_disable_keyring(base)
        try:
            cfg = ler_config(config_file)
            secao = secao_padrao(cfg, SECTION)
            padroes = {
                nome: (getattr(base, nome) if valor is None else valor)
                for nome, valor in _PADROES_PROGRAMA.items()
            }
            # disable_keyring: no iOS o padrão é automático (a-Shell sem
            # keyring); a tabela comum diz false, o programa injeta o dele.
            padroes["disable_keyring"] = base.disable_keyring
            padroes["video_directory"] = base.video_directory
            valores = ler_valores(
                cfg, secao, extras=CHAVES_EXTRAS, padroes_programa=padroes
            )
        except ErroConfig as exc:
            raise ConfigError(str(exc)) from exc
        nomes = {f.name for f in fields(cls)}
        kwargs = {nome: valor for nome, valor in valores.items() if nome in nomes}
        # video_quality na tabela é minúscula (escolha); em runtime é o
        # enum da API em maiúsculas, como sempre foi.
        if "video_quality" in kwargs:
            kwargs["video_quality"] = str(kwargs["video_quality"]).upper()
        st = cls(**kwargs)
        st.directory = os.path.expanduser(st.directory)
        st.video_directory = os.path.expanduser(st.video_directory)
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
            "directory": "directory", "video_directory": "video_directory", "quality": "quality",
            "video_quality": "video_quality", "folder_format": "folder_format",
            "track_format": "track_format", "max_workers": "max_workers", "delay": "delay",
            "remux": "remux", "proxy": "proxy_cli",
            "multiple_disc_prefix": "multiple_disc_prefix",
            "multiple_disc_track_format": "multiple_disc_track_format",
        }
        for arg, attr in mapping.items():
            val = getattr(args, arg, None)
            if val is not None:
                if attr == "video_quality":
                    val = str(val).upper()
                setattr(self, attr, os.path.expanduser(val) if attr in ("directory", "video_directory") else val)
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
        if getattr(args, "no_cover", False):
            self.embed_art = False
            self.save_cover_file = False
        if getattr(args, "og_cover", False):
            self.og_cover = True
        if getattr(args, "no_credits", False):
            self.no_credits = True
        if getattr(args, "with_credits", False):
            self.no_credits = False
        if getattr(args, "musicbrainz", False):
            self.musicbrainz = True
        if getattr(args, "multiple_disc_one_dir", False):
            self.multiple_disc_one_dir = True
        if getattr(args, "continuous_track_numbers", False):
            self.continuous_track_numbers = True
        if getattr(args, "only_synced_lyrics", False):
            self.only_synced_lyrics = True
        # --ui é densidade (compact|comfortable); valor antigo de layout
        # (cartao|compacto|tabela) mapeia p/ o layout do seletor, e
        # --layout explícito manda. ui_layout é o nome antigo do dest.
        from tidal_dl.commands import normalizar_ui

        _densidade, layout = normalizar_ui(
            getattr(args, "ui", None) or getattr(args, "ui_layout", None),
            getattr(args, "interactive_layout", None),
        )
        if layout:
            self.interactive_layout = str(layout)
        if is_ios():
            # ANTES: só prefixava se a variável TIDAL_DL_IOS_HOME estivesse
            # setada explicitamente -- mas is_ios() também detecta o a-Shell
            # sozinho (via "Containers/Data/Application" no $HOME), e nesse
            # caso `ios_home` ficava vazio e o prefixo nunca era aplicado,
            # deixando pastas relativas passadas por -d/-D (ou lidas de um
            # config.ini antigo) resolverem contra o CWD em vez de
            # ~/Documents. Mesma auto-detecção do default_video_folder().
            ios_home = os.environ.get("TIDAL_DL_IOS_HOME") or os.path.join(
                os.environ.get("HOME", ""), "Documents"
            )
            if ios_home:
                if self.directory and not os.path.isabs(self.directory):
                    self.directory = os.path.join(ios_home, self.directory)
                if self.video_directory and not os.path.isabs(self.video_directory):
                    self.video_directory = os.path.join(ios_home, self.video_directory)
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
        for antiga in ("cover_size", "default_quality", "default_folder",
                       "no_fallback", "no_lrc_files", "fetch_lyrics",
                       "embed_lyrics"):
            cfg.remove_option(SECTION, antiga)
        for f in fields(self):
            if f.name == "proxy_cli":
                continue  # flag da sessão, não é chave do config.ini
            val = getattr(self, f.name)
            if f.name == "video_quality":
                val = str(val).lower()
            cfg.set(SECTION, f.name, str(val).lower() if isinstance(val, bool) else str(val))
        buf = io.StringIO()
        cfg.write(buf)
        atomic_write_text(config_file, buf.getvalue(), mode=0o600)
