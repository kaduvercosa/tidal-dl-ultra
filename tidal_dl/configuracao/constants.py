# ==============================================================================
# MÓDULO: constants.py (TIDAL-DL-ULTRA)
# DESCRIÇÃO: Constantes de API, qualidades e formatos padrão de nome.
#            Espelha o papel do constants.py do qobuz-dl-ultra.
# ==============================================================================

from ultra_core.biblioteca.nomes import (
    DEFAULT_FOLDER,
    DEFAULT_MULTIPLE_DISC_TRACK,
    MARK_IN_PROGRESS,
    MARK_INCOMPLETE,
    OK_MAX_CHARACTER_LENGTH,
    TEMPLATE_PASTA_PLAYLIST,
)
from ultra_core.biblioteca.nomes import (
    FOLDER_PLACEHOLDERS as _FOLDER_PLACEHOLDERS_NUCLEO,
)
from ultra_core.biblioteca.nomes import (
    TRACK_PLACEHOLDERS as _TRACK_PLACEHOLDERS_NUCLEO,
)

API_URL = "https://api.tidalhifi.com/v1"
LISTEN_URL = "https://listen.tidal.com/v1"
API_V2_URL = "https://openapi.tidal.com/v2"
AUTH_URL = "https://auth.tidal.com/v1/oauth2"
IMAGE_URL = "https://resources.tidal.com/images"
VIDEO_COVER_URL = "https://resources.tidal.com/videos"

# Qualidade: número -> valor de `audioquality` da API.
#   0 LOW  = AAC 96 kbps         1 HIGH = AAC 320 kbps
#   2 LOSSLESS = FLAC 16/44,1    3 HI_RES = FLAC (legado, taxa por faixa)
#   4 HI_RES_LOSSLESS = FLAC 24-bit, taxa por faixa
# O rótulo do tier NUNCA promete a taxa do conteúdo (o antigo "até
# 192 kHz" fixo): a taxa real é por faixa e só playback/arquivo dizem
# (fatia "qualidade real em tudo", 2026-12-15).
QUALITY_MAP = {
    0: "LOW",
    1: "HIGH",
    2: "LOSSLESS",
    3: "HI_RES",
    4: "HI_RES_LOSSLESS",
}
QUALITY_BY_NAME = {v: k for k, v in QUALITY_MAP.items()}
QUALITY_LABELS = {
    0: "AAC 96 kbps",
    1: "AAC 320 kbps",
    2: "FLAC 16-bit/44,1 kHz",
    3: "FLAC (Hi-Res legado, taxa por faixa)",
    4: "FLAC 24-bit, taxa por faixa",
}
# Nome do tier p/ cabeçalho/COMMENT ("Hi-Res Lossless", "Lossless"...):
# o "Máx. no Tidal:" das tags é só o nome, sem taxa prometida.
QUALITY_NAMES = {
    0: "Low",
    1: "High",
    2: "Lossless",
    3: "Hi-Res (legado)",
    4: "Hi-Res Lossless",
}
DEFAULT_QUALITY = 4

# Codecs Dolby (Atmos) entregues pelo Tidal via DASH/BTS junto de faixas
# normais -- não têm profundidade/taxa de amostragem PCM comum (o conceito
# "16bit/44.1kHz" não se aplica), então são rotulados à parte no terminal e
# no nome de pasta/arquivo em vez de herdar o bit_depth "de mentirinha" que
# o manifesto às vezes devolve pra eles.
#
# IMPORTANTE: o identificador de codec no manifesto (RFC 6381, atributo
# "codecs" do MPD/BTS) normalmente vem HIFENIZADO -- "ec-3" (E-AC-3/Dolby
# Digital Plus, usado no JOC/Atmos) e "ac-4" (Dolby AC-4), não "eac3"/"ac4"
# "colados". A lista cobre as duas formas (com e sem hífen/mais) porque o
# valor exato pode variar; ANTES só "eac3"/"ac4" estavam aqui e nunca davam
# match em "ec-3"/"ac-4" de verdade -- a faixa caía no branch normal (que
# assume FLAC/AAC) e acabava rotulada/tratada como se fosse áudio comum.
DOLBY_CODECS = ("eac3", "ec-3", "ec+3", "ac-4", "ac4", "atmos")

# Tier de qualidade que pede explicitamente o stream Dolby Atmos original
# (em vez de deixar o Tidal decidir e devolver um downmix estéreo comum na
# qualidade "normal" pedida). Só é tentado quando a própria faixa/álbum já
# informa "DOLBY_ATMOS" como o audioQuality dela.
DOLBY_ATMOS_TIER = "DOLBY_ATMOS"

# Nome padrão de pasta/arquivo: o desenho único da biblioteca compartilhada
# (ultra_core.biblioteca.nomes, Fase 3) -- os mesmos templates, placeholders
# e limites do qobuz-dl-ultra. Quem já tem folder_format/track_format/
# playlist_folder no config.ini continua com o formato dele; só o padrão
# de quem não configurou nada mudou para o padrão único.

# Padrão do config.ini/example com a versão explícita no template
# (determinação do Eduardo): ``Song (Live) 🅴``; sem versão, o
# ``({version})`` vazio colapsa sem parênteses órfãos. Quem já tem
# track_format customizado no config.ini mantém o dele intacto --
# só o padrão de quem não configurou traz {version}.
DEFAULT_TRACK = "{track_number}. {track_title_base} ({version}) {explicit}"
# Qualidade real também no nome da faixa (renomeada após o probe):
# {format}/{quality_tag}/{quality} além de {bit_depth}/{sampling_rate}.
FOLDER_PLACEHOLDERS = frozenset(_FOLDER_PLACEHOLDERS_NUCLEO)
TRACK_PLACEHOLDERS = frozenset(set(_TRACK_PLACEHOLDERS_NUCLEO) | {"format", "quality_tag", "quality"})

# Pasta de playlist padrão: "Playlist/<nome>", singular, igual ao qobuz
# (antes era "Playlists/{playlist_title}"; a chave playlist_folder do
# config.ini continua valendo para quem a definiu).
DEFAULT_PLAYLIST_FOLDER = TEMPLATE_PASTA_PLAYLIST

# Nomes de álbum-artista que indicam coletânea (COMPILATION=1), os mesmos
# padrões do qobuz-dl-ultra (lá configuráveis em config.ini; aqui ainda não
# há a chave -- a tabela comum do núcleo não a traz).
DEFAULT_VARIOUS_ARTISTS_ALIASES = (
    "Various Artists",
    "VA",
    "Artisti Vari",
    "Vários Artistas",
    "Varios Artistas",
)

__all__ = [
    "API_URL",
    "LISTEN_URL",
    "API_V2_URL",
    "AUTH_URL",
    "IMAGE_URL",
    "VIDEO_COVER_URL",
    "QUALITY_MAP",
    "QUALITY_BY_NAME",
    "QUALITY_LABELS",
    "QUALITY_NAMES",
    "DEFAULT_QUALITY",
    "DOLBY_CODECS",
    "DOLBY_ATMOS_TIER",
    "DEFAULT_FOLDER",
    "DEFAULT_TRACK",
    "DEFAULT_MULTIPLE_DISC_TRACK",
    "DEFAULT_PLAYLIST_FOLDER",
    "FOLDER_PLACEHOLDERS",
    "TRACK_PLACEHOLDERS",
    "OK_MAX_CHARACTER_LENGTH",
    "MARK_IN_PROGRESS",
    "MARK_INCOMPLETE",
    "DEFAULT_VARIOUS_ARTISTS_ALIASES",
    "TMP_PREFIX",
    "CHUNK_SIZE",
]

# Prefixo de arquivo temporário (sem ponto: o iOS/Arquivos esconde arquivos
# que começam com "." e o a-Shell lista mal esse tipo de coisa).
TMP_PREFIX = "~tmp_"

CHUNK_SIZE = 2**17  # 128 KiB
