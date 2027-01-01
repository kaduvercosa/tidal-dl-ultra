"""Dados do `tidal-dl inspect`: lê UM arquivo de áudio e devolve tudo organizado.

Espelho do `inspect_data.py` do qobuz-dl-ultra (mesma organização e
complexidade; só diverge o vocabulário da plataforma: IDs/links do Tidal,
com os do Qobuz/Apple lidos numa biblioteca mista). Este módulo não imprime
nada (quem mostra é o `inspect_cmd.py`), então dá para testar com arquivos
de verdade e também usar na saída `--json`.

O que sai de `ler_arquivo(caminho)`:

* ``tecnico``  -- codec, qualidade, bitrate real, encoder, MD5 do FLAC...
* ``campos``   -- as tags que o programa entende (título, ISRC, ID Tidal...),
                  iguais para FLAC, MP3, M4A e Ogg/Opus (cada formato chama a
                  mesma coisa de um jeito: ``TITLE``, ``TIT2``, ``©nam``).
* ``tags``     -- TODAS as tags como estão no arquivo (nada é descartado).
* ``capas``    -- cada imagem embutida (tipo, formato, dimensões, quadrada?).
* ``letras``   -- letra embutida/TTML/campo de tradução e `.lrc`/`.ttml` ao lado.
* ``problemas``-- diagnóstico do que falta/corrigir nesta faixa (só leitura).

O `--completo` (integridade + volume via ffmpeg) também mora aqui
(`completar`/`verificar_integridade`/`medir_volume`): ffmpeg é opcional --
sem ele, o resultado diz que não foi verificado, nunca quebra.
"""

from __future__ import annotations

import base64
import logging
import os
import re
import struct
import time
from typing import Any, Optional

from tidal_dl.auxiliares.marcador_explicito import (
    evidencia_explicita,
    sem_marcadores,
    titulo_com_marcador,
)

logger = logging.getLogger(__name__)

AUDIO_EXTS = (
    ".flac",
    ".mp3",
    ".m4a",
    ".alac",
    ".ogg",
    ".opus",
    ".wav",
    ".aiff",
    ".ape",
    ".wv",
)

# Lado mínimo esperado da capa (o mesmo do qobuz-dl-ultra).
MIN_COVER_SIDE = 500

# código -> (rótulo curto, explicação / o que fazer). Espelho dos ISSUES do
# qobuz, com o vocabulário daqui: o `tags` do tidal é offline (não busca
# metadado novo), então a dica nunca promete correção pela API.
ISSUES = {
    "no_cover": (
        "Sem capa",
        "Sem imagem embutida. `tags --covers-only` pode resolver.",
    ),
    "small_cover": (
        f"Capa pequena (< {MIN_COVER_SIDE}px)",
        "A capa embutida é de baixa resolução.",
    ),
    "bad_shape_cover": ("Capa não quadrada", "A capa embutida não é quadrada."),
    "no_track_id": (
        "Sem ID do serviço (TIDALTRACKID/QOBUZTRACKID)",
        "Sem ID, scan/dedup casam só por nome/ISRC e o --comparar não consegue conferir a faixa no Tidal.",
    ),
    "bad_track_id": (
        "ID da faixa inválido",
        "O TIDALTRACKID deveria ser um número.",
    ),
    "no_album_id": (
        "Sem ID do álbum (TIDALALBUMID/QOBUZALBUMID)",
        "Sem o ID do álbum, o scan casa o álbum só por nome/UPC.",
    ),
    "no_isrc": ("Sem ISRC", "Falta o código ISRC da gravação."),
    "no_albumartist": ("Sem artista do álbum", "Falta ALBUMARTIST."),
    "no_date": ("Sem data", "Falta a data/ano de lançamento."),
    "no_track_number": ("Sem número da faixa", "Falta TRACKNUMBER."),
    "no_title": ("Sem título", "Falta o título da faixa."),
    "no_artist": ("Sem artista", "Falta o artista da faixa."),
    "no_lyrics": (
        "Sem letra",
        "Sem letra embutida nem .lrc/.ttml ao lado; `tidal-dl lyrics PASTA` preenche as ausentes.",
    ),
}

# Formatos "sem perdas" (o resto é com perdas).
_LOSSLESS = {"FLAC", "WAVE", "AIFF", "MonkeysAudio", "WavPack", "TrueAudio"}

_CODEC_NOMES = {
    "FLAC": "FLAC",
    "MP3": "MP3",
    "OggVorbis": "Ogg Vorbis",
    "OggOpus": "Opus",
    "OggFLAC": "Ogg FLAC",
    "WAVE": "WAV (PCM)",
    "AIFF": "AIFF (PCM)",
    "MonkeysAudio": "Monkey's Audio",
    "WavPack": "WavPack",
}

# nome canônico -> nomes que cada formato usa (minúsculos)
_ALIASES = {
    "titulo": ("title", "tit2", "©nam"),
    "artista": ("artist", "tpe1", "©art"),
    "albumartista": ("albumartist", "album artist", "album_artist", "tpe2", "aart"),
    "album": ("album", "talb", "©alb"),
    "data": ("date", "year", "originaldate", "tdrc", "tyer", "tdor", "©day"),
    "genero": ("genre", "tcon", "©gen"),
    "compositor": ("composer", "tcom", "©wrt"),
    "faixa": ("tracknumber", "track", "trck", "trkn"),
    "faixa_total": ("tracktotal", "totaltracks", "track_total"),
    "disco": ("discnumber", "disc", "tpos", "disk"),
    "disco_total": ("disctotal", "totaldiscs", "disc_total"),
    "tipo_midia": ("mediatype", "media", "tmed"),
    "isrc": ("isrc", "tsrc"),
    "upc": ("upc", "barcode"),
    "gravadora": ("label", "organization", "publisher", "tpub"),
    "copyright": ("copyright", "tcop", "cprt"),
    "track_id": ("tidaltrackid", "tidal track id", "tidal_track_id"),
    "album_id": ("tidalalbumid", "tidal album id", "tidal_album_id"),
    "qobuz_track_id": ("qobuztrackid", "qobuz track id", "qobuz_track_id"),
    "qobuz_album_id": ("qobuzalbumid", "qobuz album id", "qobuz_album_id"),
    # Links em tags próprias (link tags do núcleo): campo do FLAC e
    # descrição do WXXX no MP3.
    "link_tidal_faixa": ("tidal_track_url", "tidal (faixa)"),
    "link_tidal_album": ("tidal_album_url", "tidal (álbum)"),
    "link_tidal_artista": ("tidal_artist_url", "tidal (artista)"),
    "link_qobuz_faixa": ("qobuz_app_track_url", "qobuz app (faixa)"),
    "link_qobuz_album": ("qobuz_app_album_url", "qobuz app (álbum)"),
    "link_qobuz_artista": ("qobuz_app_artist_url", "qobuz app (artista)"),
    "link_apple_faixa": ("apple_music_track_url", "apple music (faixa)"),
    "link_apple_album": ("apple_music_album_url", "apple music (álbum)"),
    "rg_faixa_ganho": ("replaygain_track_gain",),
    "rg_faixa_pico": ("replaygain_track_peak",),
    "rg_album_ganho": ("replaygain_album_gain",),
    "rg_album_pico": ("replaygain_album_peak",),
    "letra": ("lyrics", "unsyncedlyrics", "uslt", "©lyr"),
    "letra_sinc": ("syncedlyrics", "sylt"),
    "letra_ttml": ("lyrics_ttml",),
    "comentario": ("comment", "description", "comm", "©cmt"),
}
_REVERSE = {nome: canon for canon, nomes in _ALIASES.items() for nome in nomes}

# Grupos do relatório: (título, [(campo canônico, rótulo)]).
GRUPOS = [
    (
        "🎼 IDENTIFICAÇÃO",
        [
            ("titulo", "Título"),
            ("artista", "Artista"),
            ("albumartista", "Artista do álbum"),
            ("album", "Álbum"),
            ("data", "Data"),
            ("genero", "Gênero"),
            ("compositor", "Compositor"),
        ],
    ),
    (
        "🔢 FAIXA E DISCO",
        [("faixa", "Faixa"), ("disco", "Disco"), ("tipo_midia", "Tipo de mídia")],
    ),
    (
        "🏷️  CÓDIGOS E SELOS",
        [
            ("isrc", "ISRC"),
            ("upc", "Código de barras (UPC)"),
            ("gravadora", "Gravadora"),
            ("copyright", "Copyright"),
        ],
    ),
    (
        "🆔 IDS DO TIDAL",
        [
            ("track_id", "ID da faixa"),
            ("album_id", "ID do álbum"),
            ("qobuz_track_id", "ID da faixa (Qobuz)"),
            ("qobuz_album_id", "ID do álbum (Qobuz)"),
        ],
    ),
    (
        "🔗 LINKS",
        [
            ("link_tidal_faixa", "Faixa no Tidal"),
            ("link_tidal_album", "Álbum no Tidal"),
            ("link_tidal_artista", "Artista no Tidal"),
            ("link_qobuz_faixa", "Faixa no Qobuz"),
            ("link_qobuz_album", "Álbum no Qobuz"),
            ("link_qobuz_artista", "Artista no Qobuz"),
            ("link_apple_faixa", "Faixa na Apple Music"),
            ("link_apple_album", "Álbum na Apple Music"),
        ],
    ),
    (
        "🔊 VOLUME (REPLAYGAIN)",
        [
            ("rg_faixa_ganho", "Ganho da faixa"),
            ("rg_faixa_pico", "Pico da faixa"),
            ("rg_album_ganho", "Ganho do álbum"),
            ("rg_album_pico", "Pico do álbum"),
        ],
    ),
]
# Campos tratados em seções próprias (letras/comentário não entram nos grupos).
_CAMPOS_AGRUPADOS = {c for _, itens in GRUPOS for c, _ in itens} | {
    "faixa_total",
    "disco_total",
}

_TIPOS_CAPA = {0: "outra", 3: "frente", 4: "verso", 5: "encarte", 6: "disco"}
_LRC = re.compile(r"^\s*\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\]", re.MULTILINE)


def formatar_tamanho(num_bytes: float) -> str:
    """Tamanho legível: 1536 -> '1.5 KB'."""
    valor = float(num_bytes)
    for unidade in ("B", "KB", "MB", "GB"):
        if valor < 1024:
            return f"{int(valor)} B" if unidade == "B" else f"{valor:.1f} {unidade}"
        valor /= 1024
    return f"{valor:.1f} TB"


def formatar_duracao(segundos: Any) -> str:
    """HH:MM:SS (ou MM:SS abaixo de 1 hora)."""
    try:
        total = int(round(float(segundos)))
    except (TypeError, ValueError):
        return "?"
    horas, resto = divmod(total, 3600)
    minutos, seg = divmod(resto, 60)
    return f"{horas}:{minutos:02d}:{seg:02d}" if horas else f"{minutos}:{seg:02d}"


# --------------------------------------------------------------------------
# Tags
# --------------------------------------------------------------------------
def _chave_canonica(chave: Any) -> Optional[str]:
    """'TITLE' / 'TIT2' / 'TXXX:ISRC' / '----:com.apple.iTunes:ISRC' -> 'titulo'..."""
    baixa = str(chave).strip().lower()
    if baixa.startswith("txxx:"):
        baixa = baixa[5:]
    elif baixa.startswith("wxxx:"):
        baixa = baixa[5:]
    elif baixa.startswith("----:"):
        baixa = baixa.rsplit(":", 1)[-1]
    elif baixa.split(":", 1)[0] in ("comm", "uslt", "sylt"):
        baixa = baixa.split(":", 1)[0]
    return _REVERSE.get(baixa)


def _texto(valor: Any) -> str:
    if isinstance(valor, bytes):
        return valor.decode("utf-8", "replace")
    if isinstance(valor, bool):
        return "sim" if valor else "não"
    if isinstance(valor, tuple) and len(valor) == 2 and all(isinstance(v, int) for v in valor):
        return f"{valor[0]}/{valor[1]}" if valor[1] else str(valor[0])
    if isinstance(valor, (list, tuple)):
        return " / ".join(_texto(v) for v in valor)
    return str(valor)


def _tags_brutas(audio: Any) -> list:
    """Todas as tags como [(chave, texto)], sem as imagens (essas vão em `capas`)."""
    tags = getattr(audio, "tags", None)
    if not tags:
        return []
    saida = []
    if hasattr(tags, "getall"):  # ID3
        for chave, frame in tags.items():
            if chave.startswith("APIC"):
                continue
            if chave.startswith("SYLT"):
                texto = f"({len(getattr(frame, 'text', []))} linhas sincronizadas)"
            elif hasattr(frame, "text"):
                texto = _texto(frame.text)
            elif hasattr(frame, "url"):
                texto = str(frame.url)
            elif chave.startswith("PRIV"):
                texto = f"<{len(getattr(frame, 'data', b''))} bytes>"
            else:
                texto = str(frame)[:200]
            saida.append((chave, texto))
        return saida
    for chave, valor in tags.items():
        nome = str(chave)
        if nome == "covr" or nome.lower() == "metadata_block_picture":
            continue  # imagens
        saida.append((nome, _texto(valor)))
    return saida


def _fundir(tags: list) -> dict:
    """[(chave, texto)] -> {chave: texto}; chaves repetidas viram 'a / b'."""
    saida: dict = {}
    for chave, texto in tags:
        saida[chave] = f"{saida[chave]} / {texto}" if chave in saida else texto
    return saida


def _numero_total(texto: str) -> tuple:
    """'3/12' -> ('3', '12'); '3' -> ('3', '')."""
    atual, _, total = str(texto).partition("/")
    return atual.strip(), total.strip()


def _campos(tags: dict) -> dict:
    """Tags -> campos canônicos (os que o programa entende)."""
    campos = {}
    for chave, texto in tags.items():
        canon = _chave_canonica(chave)
        if canon and texto.strip() and canon not in campos:
            campos[canon] = texto.strip()
        # Campo só da tradução LYRICS-<LANG> (dinâmico): guarda o nome.
        bruto = str(chave).strip()
        if bruto.lower().startswith("txxx:"):
            bruto = bruto[5:]
        elif bruto.startswith("----:"):
            bruto = bruto.rsplit(":", 1)[-1]
        if texto.strip() and bruto.upper().startswith("LYRICS-") and bruto.upper() != "LYRICS-TTML":
            campos.setdefault("letra_traducao_campo", bruto.upper())
            campos.setdefault("letra_traducao", texto.strip())
    for item in ("faixa", "disco"):
        if item in campos:
            atual, total = _numero_total(campos[item])
            campos[item] = atual
            if total and f"{item}_total" not in campos:
                campos[f"{item}_total"] = total
    # Exibição canônica do marcador: título com 🅴 último token se a
    # evidência do arquivo diz explícita (advisory/RATING/marcador),
    # nenhum se limpa; álbum nunca leva marcador. [E] legado do
    # arquivo é entrada: na saída vira 🅴 final ou sai. As tags cruas
    # em ``tags`` continuam como estão (diagnóstico do arquivo).
    evidencia = evidencia_explicita(_tags_evidencia(tags))
    if campos.get("titulo"):
        campos["titulo"] = titulo_com_marcador(campos["titulo"], evidencia)
    if campos.get("album"):
        campos["album"] = sem_marcadores(campos["album"])
    return campos


def _tags_evidencia(tags: dict) -> dict:
    """Tags cruas -> chaves que ``evidencia_explicita`` entende."""
    saida: dict = {}
    for chave, texto in tags.items():
        bruto = str(chave).strip()
        baixa = bruto.lower()
        if baixa.startswith("txxx:"):
            bruto = bruto[5:]
        elif bruto.startswith("----:"):
            bruto = bruto.rsplit(":", 1)[-1]
        nome = bruto.upper()
        if nome in ("TIT2", "©NAM"):
            nome = "TITLE"
        elif nome in ("TSOT", "SONM"):
            nome = "TITLESORT"
        elif nome == "RTNG":
            nome = "ITUNESADVISORY"
        if nome in ("TITLE", "TITLESORT", "EXPLICIT", "ITUNESADVISORY", "RATING"):
            saida.setdefault(nome, texto)
    return saida


def agrupar_tags(campos: dict, tags: dict) -> list:
    """[(título do grupo, [(rótulo, valor)])] com TODAS as tags do arquivo.

    O que o programa entende vai para os grupos (Identificação, Faixa e disco,
    Códigos, IDs do Tidal, ReplayGain); o resto, sem exceção, vai para "Outras".
    """
    grupos = []
    for titulo, itens in GRUPOS:
        linhas = []
        for campo, rotulo in itens:
            valor = campos.get(campo)
            if not valor:
                continue
            if campo in ("faixa", "disco") and campos.get(f"{campo}_total"):
                valor = f"{valor} de {campos[f'{campo}_total']}"
            linhas.append((rotulo, valor))
        if linhas:
            grupos.append((titulo, linhas))
    # "Outras": tudo que não virou campo de grupo (nem letras, que têm seção própria)
    usados = set()
    for chave in tags:
        canon = _chave_canonica(chave)
        if canon in _CAMPOS_AGRUPADOS or canon in ("letra", "letra_sinc", "letra_ttml"):
            usados.add(chave)
    evidencia = evidencia_explicita(_tags_evidencia(tags))
    outras = []
    for chave, valor in tags.items():
        if chave in usados:
            continue
        nome = str(chave).strip().upper().removeprefix("TXXX:")
        if nome in ("TITLE", "TITLESORT", "TSOT", "SONM"):
            valor = titulo_com_marcador(valor, evidencia)
        elif nome in ("ALBUM", "ALBUMSORT", "TSOA", "SOAL"):
            valor = sem_marcadores(valor)
        outras.append((chave, valor))
    if outras:
        grupos.append((f"📝 OUTRAS TAGS ({len(outras)})", outras))
    return grupos


def eh_comentario(chave: Any) -> bool:
    """A tag é o COMMENT (``COMMENT``/``DESCRIPTION``/``COMM``/``©cmt``)?

    No relatório ele sai de OUTRAS TAGS e ganha painel próprio
    destrinchado (``destrinchar_comentario``): como valor único de kv, as
    partes ficavam agarradas na coluna do valor, com os rótulos sem cor
    e as URLs partidas pela quebra da caixa.
    """
    return _chave_canonica(chave) == "comentario"


# Rótulos do COMMENT técnico (``comentario_tecnico`` daqui e o espelho do
# qobuz, biblioteca mista), legados inclusive (``Cover:``, ``Álbum na
# Apple Music:``): servem para destrinchar também o COMMENT que algum
# gravador colapsou numa linha só, sem as quebras originais. Quem
# classifica cada parte no slot do endereço fixo p/ agrupar o painel é
# ``tidal_dl.tags.comentario``.
_ROTULOS_COMENTARIO = (
    "Fonte",
    "Qualidade",
    "Máx. no Tidal",
    "Máx. no Qobuz",
    "Hi-res",
    "Duração",
    "Tipo",
    "Lançamento",
    "Trk ID",
    "Faixa Tidal",
    "Álbum Tidal",
    "Artista Tidal",
    "Faixa Qobuz",
    "Álbum Qobuz",
    "Artista Qobuz",
    "Faixa Apple Music",
    "Álbum Apple Music",
    "Faixa na Apple Music",
    "Álbum na Apple Music",
    "Apple Music (faixa)",
    "Apple Music (álbum)",
    "Capa embutida",
    "Capa",
    "Cover source",
    "Cover",
    "Letra",
)
_ROTULOS_RE = "|".join(re.escape(rotulo) for rotulo in _ROTULOS_COMENTARIO)
# Espaço após os dois-pontos é opcional nos rótulos conhecidos: COMMENT
# compacto ("Faixa Tidal:https://...") também separa e abre o link.
_RE_COMENTARIO_AGARRADO = re.compile(r"\s+(?=(?:" + _ROTULOS_RE + r"):\s*)")
# COMMENT legado (MP3 antigo): as partes vinham juntadas com " | " em
# vez de quebra de linha ("Fonte: Tidal | ... | Faixa Tidal: https://...
# | Letra: ..."). O separador só corta antes de rótulo conhecido: o
# " | Solicitada: org" da linha da capa embutida continua dentro dela.
_RE_COMENTARIO_PIPE = re.compile(r"\s*\|\s*(?=(?:" + _ROTULOS_RE + r"):\s*)")
_RE_COMENTARIO_INICIO = re.compile(r"^(?:" + _ROTULOS_RE + r"):\s*")
_RE_LINHA_CONHECIDA = re.compile(r"^(" + _ROTULOS_RE + r"):\s*(.*)$")
_RE_LINHA_COMENTARIO = re.compile(r"^([^:]{1,40}):\s+(.*)$")


def destrinchar_comentario(texto: Any) -> list:
    """COMMENT -> ``[(rótulo, valor)]``, uma parte por item, na ordem.

    Cada linha do COMMENT técnico (``Fonte: Tidal``, ``Qualidade: ...``,
    ``Faixa Tidal: https://...``) vira um item próprio; linha em branco
    vira ``("", "")`` e linha sem ``Rótulo:`` vira ``("", linha)``. Se o
    COMMENT chegou colapsado (gravador que trocou as quebras por espaço,
    ou o legado MP3 que juntava as partes com ``" | "`` -- inclusive a
    ``Letra:`` no fim, depois dos links), as partes são separadas pelos
    rótulos conhecidos do formato técnico, em qualquer linha, sem
    inventar parte que não estava lá: o link sai sozinho no valor dele
    (clicável), sem o ``" |"`` do separador grudado.
    """
    brutas = [
        linha.strip() for linha in str(texto or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    ]
    # COMMENT inteiro numa linha só: separa mesmo começando com texto
    # livre antes da primeira parte técnica (comportamento anterior).
    linha_unica = len([linha for linha in brutas if linha]) == 1
    linhas = []
    for linha in brutas:
        if not linha:
            linhas.append("")
            continue
        for parte in _RE_COMENTARIO_PIPE.split(linha):
            parte = parte.strip()
            # Linha técnica colapsada com espaço ("Faixa Tidal: https://...
            # Letra: ..."): separa pelos rótulos conhecidos. Texto livre
            # (não começa com rótulo conhecido) fica como está.
            if linha_unica or _RE_COMENTARIO_INICIO.match(parte):
                linhas.extend(p.strip() for p in _RE_COMENTARIO_AGARRADO.split(parte))
            elif parte:
                linhas.append(parte)
    saida = []
    for linha in linhas:
        if not linha:
            saida.append(("", ""))
            continue
        achou = _RE_LINHA_CONHECIDA.match(linha) or _RE_LINHA_COMENTARIO.match(linha)
        if achou and "://" not in achou.group(1):
            # Separador legado que sobrou no fim do valor ("Tidal |").
            valor = re.sub(r"\s*\|\s*$", "", achou.group(2).strip())
            saida.append((achou.group(1).strip(), valor))
        else:
            saida.append(("", linha))
    while saida and saida[0] == ("", ""):
        saida.pop(0)
    while saida and saida[-1] == ("", ""):
        saida.pop()
    return saida


# --------------------------------------------------------------------------
# Capas
# --------------------------------------------------------------------------
def dimensoes_imagem(dados: bytes) -> Optional[tuple]:
    """(largura, altura) de PNG/JPEG/GIF/WebP lendo só o cabeçalho (sem Pillow).

    O a-Shell não garante Pillow; o cabeçalho basta para o diagnóstico de
    capa pequena/não quadrada. None quando não reconhece.
    """
    try:
        if dados[:8] == b"\x89PNG\r\n\x1a\n" and len(dados) >= 24:
            largura, altura = struct.unpack(">II", dados[16:24])
            return int(largura), int(altura)
        if dados[:6] in (b"GIF87a", b"GIF89a") and len(dados) >= 10:
            largura, altura = struct.unpack("<HH", dados[6:10])
            return int(largura), int(altura)
        if dados[:4] == b"RIFF" and dados[8:12] == b"WEBP" and len(dados) >= 30:
            if dados[12:16] == b"VP8X":
                largura = int.from_bytes(dados[24:27], "little") + 1
                altura = int.from_bytes(dados[27:30], "little") + 1
                return largura, altura
            return None
        if dados[:2] == b"\xff\xd8":  # JPEG: varre marcadores até um SOF
            pos = 2
            while pos + 4 <= len(dados):
                if dados[pos] != 0xFF:
                    pos += 1
                    continue
                marcador = dados[pos + 1]
                if marcador in (0xD8, 0x01) or 0xD0 <= marcador <= 0xD7:
                    pos += 2
                    continue
                tamanho = struct.unpack(">H", dados[pos + 2 : pos + 4])[0]
                if marcador in (
                    0xC0,
                    0xC1,
                    0xC2,
                    0xC3,
                    0xC5,
                    0xC6,
                    0xC7,
                    0xC9,
                    0xCA,
                    0xCB,
                    0xCD,
                    0xCE,
                    0xCF,
                ):
                    altura, largura = struct.unpack(">HH", dados[pos + 5 : pos + 9])
                    return int(largura), int(altura)
                if tamanho < 2:
                    return None
                pos += 2 + tamanho
    except (struct.error, IndexError):
        return None
    return None


def _capa(origem: str, tipo: str, mime: str, dados: bytes, dims: Any = None) -> dict:
    dims = dims or dimensoes_imagem(dados)
    capa = {
        "origem": origem,
        "tipo": tipo,
        "mime": mime,
        "bytes": len(dados),
        "largura": dims[0] if dims else None,
        "altura": dims[1] if dims else None,
        "quadrada": None,
    }
    if dims:
        capa["quadrada"] = abs(dims[0] - dims[1]) <= 0.03 * max(dims)
    return capa


def _capas(audio: Any) -> list:
    capas = []
    nome = type(audio).__name__
    if nome == "FLAC":
        for i, pic in enumerate(audio.pictures, 1):
            dims = (pic.width, pic.height) if pic.width and pic.height else None
            tipo = _TIPOS_CAPA.get(pic.type, f"tipo {pic.type}")
            capas.append(_capa(f"[{i}]", tipo, pic.mime, bytes(pic.data), dims))
        return capas
    tags = getattr(audio, "tags", None)
    if not tags:
        return capas
    if hasattr(tags, "getall"):  # ID3
        for frame in tags.getall("APIC"):
            tipo = _TIPOS_CAPA.get(int(frame.type), f"tipo {int(frame.type)}")
            capas.append(_capa("APIC", tipo, frame.mime, bytes(frame.data)))
    elif "covr" in tags:  # MP4
        for i, cover in enumerate(tags["covr"], 1):
            mime = "image/png" if getattr(cover, "imageformat", 13) == 14 else "image/jpeg"
            capas.append(_capa(f"[{i}]", "frente", mime, bytes(cover)))
    else:  # Ogg/Opus: imagem FLAC em base64 numa tag
        from mutagen.flac import Picture

        for i, bruto in enumerate(tags.get("metadata_block_picture", []), 1):
            try:
                pic = Picture(base64.b64decode(bruto))
            except Exception:  # noqa: BLE001
                logger.debug("Capa embutida [%d] ilegível; ignorada", i, exc_info=True)
                continue
            tipo = _TIPOS_CAPA.get(pic.type, f"tipo {pic.type}")
            capas.append(_capa(f"[{i}]", tipo, pic.mime, bytes(pic.data)))
    return capas


# --------------------------------------------------------------------------
# Técnico
# --------------------------------------------------------------------------
def _canais(n: Any) -> str:
    nomes = {1: "mono", 2: "estéreo"}
    return f"{n} ({nomes[n]})" if n in nomes else str(n)


def _tecnico(audio: Any, caminho: str, ext: str) -> dict:
    info = audio.info
    nome = type(audio).__name__
    tamanho = os.path.getsize(caminho)
    duracao = float(getattr(info, "length", 0) or 0)

    codec = _CODEC_NOMES.get(nome, nome)
    sem_perdas = nome in _LOSSLESS
    if nome == "MP4":
        cod = str(getattr(info, "codec", "") or "").lower()
        if cod == "alac":
            codec, sem_perdas = "ALAC", True
        else:
            codec = "AAC"
    tecnico: dict = {
        "Arquivo": os.path.basename(caminho),
        "Tamanho": formatar_tamanho(tamanho),
        "Extensão": ext.lstrip(".").upper(),
        "Codec": codec,
        "Compressão": "sem perdas (lossless)" if sem_perdas else "com perdas (lossy)",
    }
    taxa = getattr(info, "sample_rate", None)
    bits = getattr(info, "bits_per_sample", None)
    if taxa:
        tecnico["Sample rate"] = f"{taxa} Hz"
    if bits:
        tecnico["Profundidade de bits"] = f"{bits} bits"
    canais = getattr(info, "channels", None)
    if canais:
        tecnico["Canais"] = _canais(canais)
    if duracao:
        tecnico["Duração"] = formatar_duracao(duracao)
    informado = getattr(info, "bitrate", 0) or 0
    if informado:
        tecnico["Bitrate informado"] = f"{int(informado) // 1000} kbps"
    if duracao > 0:
        tecnico["Bitrate real (arquivo)"] = f"{int(tamanho * 8 / duracao / 1000)} kbps"
    modo = getattr(info, "bitrate_mode", None)
    if modo is not None and getattr(modo, "name", "") not in ("", "UNKNOWN"):
        tecnico["Modo do bitrate"] = modo.name
    encoder = getattr(info, "encoder_info", "") or ""
    if not encoder:
        encoder = getattr(getattr(audio, "tags", None), "vendor", "") or ""
    if encoder:
        tecnico["Encoder"] = str(encoder)
    if nome == "FLAC":
        md5 = getattr(info, "md5_signature", 0)
        tecnico["Assinatura MD5 do áudio"] = (
            "presente" if md5 else "ausente (não dá para verificar o conteúdo)"
        )
        if getattr(info, "total_samples", 0):
            tecnico["Total de amostras"] = f"{info.total_samples:,}".replace(",", ".")
    if sem_perdas and taxa and bits:
        tecnico["Qualidade"] = f"{bits} bits / {taxa / 1000:g} kHz"
    elif informado:
        tecnico["Qualidade"] = f"{int(informado) // 1000} kbps"
    return tecnico


# --------------------------------------------------------------------------
# Letras
# --------------------------------------------------------------------------
def _letras(caminho: str, campos: dict) -> dict:
    texto = campos.get("letra", "")
    ttml = campos.get("letra_ttml", "")
    sinc = bool(campos.get("letra_sinc") or ttml) or len(_LRC.findall(texto)) >= 2
    previa = next((linha.strip() for linha in texto.splitlines() if linha.strip()), "")
    previa = re.sub(r"^\[[^\]]*\]\s*", "", previa)
    base = os.path.splitext(caminho)[0]

    def _lado(ext: str):
        caminho_lado = base + ext
        if not os.path.isfile(caminho_lado):
            return None
        try:
            with open(caminho_lado, encoding="utf-8", errors="replace") as arq:
                conteudo = arq.read()
        except OSError:
            conteudo = ""
        return {
            "arquivo": os.path.basename(caminho_lado),
            "linhas": len([linha for linha in conteudo.splitlines() if linha.strip()]),
            "sincronizada": ext == ".ttml" or len(_LRC.findall(conteudo)) >= 2,
        }

    lado = _lado(".lrc")
    lado_ttml = _lado(".ttml")
    embutida = bool(texto or campos.get("letra_sinc") or ttml)
    return {
        "embutida": embutida,
        "ttml_embutida": bool(ttml),
        "traducao_campo": campos.get("letra_traducao_campo", ""),
        "sincronizada": sinc,
        "linhas": len([linha for linha in texto.splitlines() if linha.strip()]),
        "previa": previa[:80],
        "lrc": lado,
        "ttml": lado_ttml,
        "alguma": bool(embutida or lado or lado_ttml),
    }


# --------------------------------------------------------------------------
# Diagnóstico
# --------------------------------------------------------------------------
def _diagnostico(campos: dict, capas: list, letras: dict) -> list:
    """Códigos ISSUES desta faixa (só o que o arquivo mostra, sem rede)."""
    codigos = []
    if not campos.get("titulo"):
        codigos.append("no_title")
    if not campos.get("artista"):
        codigos.append("no_artist")
    if not campos.get("albumartista"):
        codigos.append("no_albumartist")
    if not campos.get("data"):
        codigos.append("no_date")
    if not campos.get("faixa"):
        codigos.append("no_track_number")
    if not campos.get("isrc"):
        codigos.append("no_isrc")
    track_id = campos.get("track_id", "")
    if not track_id and not campos.get("qobuz_track_id"):
        codigos.append("no_track_id")
    elif track_id and not track_id.isdigit():
        codigos.append("bad_track_id")
    if not campos.get("album_id") and not campos.get("qobuz_album_id"):
        codigos.append("no_album_id")
    if not capas:
        codigos.append("no_cover")
    else:
        maior = max(
            (c for c in capas if c["largura"]),
            key=lambda c: c["largura"] * c["altura"],
            default=None,
        )
        if maior is not None:
            if min(maior["largura"], maior["altura"]) < MIN_COVER_SIDE:
                codigos.append("small_cover")
            if maior["quadrada"] is False:
                codigos.append("bad_shape_cover")
    if not letras.get("alguma", letras.get("embutida")):
        codigos.append("no_lyrics")
    return [{"codigo": c, "rotulo": ISSUES[c][0], "dica": ISSUES[c][1]} for c in codigos]


# --------------------------------------------------------------------------
# Leitura completa de um arquivo
# --------------------------------------------------------------------------
def ler_arquivo(caminho: str, audio: Any = None) -> dict:
    """Lê TUDO de um arquivo de áudio. Levanta a exceção original se ele é ilegível.

    ``audio`` é o objeto mutagen de um parse já feito (sessão do
    inspect_audio): reaproveitar em vez de parsear de novo.
    """
    from mutagen import File as MutagenFile

    ext = os.path.splitext(caminho)[1].lower()
    if audio is None:
        audio = MutagenFile(caminho)
    if audio is None or getattr(audio, "info", None) is None:
        raise ValueError("Formato de áudio não reconhecido pelo mutagen.")

    brutas = _tags_brutas(audio)
    tags = _fundir(brutas)
    campos = _campos(tags)
    capas = _capas(audio)
    letras = _letras(caminho, campos)
    tecnico = _tecnico(audio, caminho, ext)
    info = audio.info
    return {
        "caminho": os.path.abspath(caminho),
        "tecnico": tecnico,
        "campos": campos,
        "tags": tags,
        "grupos": agrupar_tags(campos, tags),
        "capas": capas,
        "letras": letras,
        "problemas": _diagnostico(campos, capas, letras),
        "_sample_rate": getattr(info, "sample_rate", None),
        "_bits": getattr(info, "bits_per_sample", None),
        "_bitrate": getattr(info, "bitrate", None),
        "_duracao_s": getattr(info, "length", None),
    }


def resumo_curto(dados: dict) -> dict:
    """Linha de resumo de uma faixa (para `inspect PASTA --resumo`)."""
    campos, tec = dados["campos"], dados["tecnico"]
    maior = max(
        (c for c in dados["capas"] if c["largura"]),
        key=lambda c: c["largura"] * c["altura"],
        default=None,
    )
    return {
        "arquivo": tec["Arquivo"],
        "faixa": campos.get("faixa", ""),
        "titulo": campos.get("titulo", ""),
        "artista": campos.get("artista", ""),
        "album": campos.get("album", ""),
        "codec": tec["Codec"],
        "qualidade": tec.get("Qualidade", ""),
        "duracao": tec.get("Duração", ""),
        "capa": f"{maior['largura']}x{maior['altura']}" if maior else "",
        "problemas": [p["codigo"] for p in dados["problemas"]],
    }


# Destino de `inspect ARQUIVO --abrir DESTINO` -> (campo canônico, linha do COMMENT)
DESTINOS_LINK = {
    "tidal": ("link_tidal_faixa", "Faixa Tidal:"),
    "album": ("link_tidal_album", "Álbum Tidal:"),
    "artista": ("link_tidal_artista", "Artista Tidal:"),
    "qobuz": ("link_qobuz_faixa", "Faixa Qobuz:"),
    "apple": ("link_apple_faixa", "Apple Music (faixa):"),
    "apple-album": ("link_apple_album", "Apple Music (álbum):"),
}


def link_do_arquivo(campos: dict, destino: str) -> str:
    """URL do `destino` (chave de DESTINOS_LINK) ou "" se o arquivo não tem.

    Procura primeiro na tag própria; arquivo antigo, que só tem o link no
    COMMENT, também funciona (linha ``Rótulo: https://...``) -- inclusive
    o COMMENT legado MP3 com as partes juntadas por ``" | "``, pelo mesmo
    destrinchamento do painel COMMENT.
    """
    if destino not in DESTINOS_LINK:
        return ""
    canonico, prefixo = DESTINOS_LINK[destino]
    url = str(campos.get(canonico) or "").strip()
    if url.startswith(("http://", "https://")):
        return url.split(" / ")[0]
    rotulo = prefixo.rstrip(":")
    for parte_rotulo, valor in destrinchar_comentario(campos.get("comentario") or ""):
        if parte_rotulo == rotulo and valor.startswith(("http://", "https://")):
            return valor.split()[0]
    return ""


def listar_audios(pasta: str) -> list:
    """Todos os arquivos de áudio da pasta e subpastas, em ordem."""
    achados = []
    for raiz, subpastas, arquivos in os.walk(pasta):
        subpastas.sort()
        for nome in sorted(arquivos):
            if nome.lower().endswith(AUDIO_EXTS) and not nome.startswith("."):
                achados.append(os.path.join(raiz, nome))
    return achados


# --------------------------------------------------------------------------
# ffmpeg (opcional): integridade e volume (--completo)
# --------------------------------------------------------------------------
# Cache da passada combinada (integridade+volume numa decodificação):
# completar() chama verificar_integridade e depois medir_volume; a
# segunda reaproveita a passada da primeira em vez de decodificar o
# arquivo inteiro outra vez. Chave = assinatura do arquivo.
_cache_ffmpeg: dict[tuple, tuple[dict, Optional[dict]]] = {}


def _assinatura_arquivo(caminho: str) -> tuple:
    try:
        info = os.stat(caminho)
        return (os.path.abspath(caminho), info.st_mtime_ns, info.st_size)
    except OSError:
        return (os.path.abspath(caminho), None, None)


def _passada_combinada(
    caminho: str, timeout: int, ffmpeg_location: str = ""
) -> tuple[dict, Optional[dict], bool]:
    """(integridade, volume, cacheável) numa decodificação só (ebur128).

    ``-loglevel +level+info`` prefixa cada linha com o nível: erro de
    decodificação vem como ``[error]``/``[fatal]``, o resumo do
    ebur128 como ``[info]`` -- dá p/ julgar integridade e medir
    volume da mesma passada. Timeout não cacheia (medir_volume pode
    tentar com o prazo maior dele). Sem ffmpeg ou sem a feature
    (filtro ebur128/muxer null) na build: ``ok=None`` com o motivo,
    nunca áudio corrompido. Stderr com teto (início+fim) pelo helper.
    """
    from tidal_dl.auxiliares.ffmpeg import (
        descobrir_ffmpeg,
        executar_sync,
        motivo_feature_ausente,
        sondar_ffmpeg,
    )

    info = descobrir_ffmpeg(ffmpeg_location)
    if not info.caminho:
        return {"ok": None, "mensagem": info.motivo_indisponivel()}, None, True
    motivo = sondar_ffmpeg(info).motivo_faltantes(
        "o inspect --completo", muxers=["null"], filtros=["ebur128"]
    )
    if motivo:
        return {"ok": None, "mensagem": motivo}, None, True
    resultado = executar_sync(
        [
            info.caminho,
            "-hide_banner",
            "-nostats",
            "-loglevel",
            "+level+info",
            "-i",
            caminho,
            "-filter_complex",
            "ebur128=peak=true",
            "-f",
            "null",
            "-",
        ],
        timeout=timeout,
        limite_stderr=256 * 1024,
        nostdin=True,
    )
    if resultado.timeout:
        return (
            {"ok": None, "mensagem": f"ffmpeg passou do prazo de {timeout}s e foi encerrado"},
            None,
            False,
        )
    motivo = motivo_feature_ausente(resultado, "o inspect --completo")
    if motivo:
        return {"ok": None, "mensagem": motivo}, None, True
    saida = resultado.stderr or ""
    erros = [
        linha.split("] ", 1)[-1].strip()
        for linha in saida.splitlines()
        if "[error]" in linha or "[fatal]" in linha
    ]
    if not erros and ("[error]" in resultado.primeiro_erro or "[fatal]" in resultado.primeiro_erro):
        # Erro no meio de log maior que o teto: retido pelo helper.
        erros = [resultado.primeiro_erro.split("] ", 1)[-1].strip()]
    if resultado.returncode == 0 and not erros:
        integridade = {"ok": True, "mensagem": ""}
    else:
        integridade = {
            "ok": False,
            "mensagem": erros[0] if erros else f"ffmpeg saiu com {resultado.returncode}",
        }
    resumo = saida.rsplit("Summary:", 1)[-1] if "Summary:" in saida else ""
    medidas: dict = {}
    for chave, regex in _REGEXES_VOLUME.items():
        achou = regex.search(resumo)
        if achou:
            texto = achou.group(1)
            medidas[chave] = None if texto == "-inf" else float(texto)
    return integridade, (medidas or None), True


def _chave_cache(caminho: str, ffmpeg_location: str) -> tuple:
    # Trocar o ffmpeg (location ou binário no disco) invalida a
    # passada cacheada: integridade medida por outra build não vale.
    from tidal_dl.auxiliares.ffmpeg import descobrir_ffmpeg

    info = descobrir_ffmpeg(ffmpeg_location)
    assinatura_binario: tuple = (info.caminho, None, None)
    if info.caminho:
        try:
            stat = os.stat(info.caminho)
            assinatura_binario = (info.caminho, stat.st_mtime_ns, stat.st_size)
        except OSError:
            pass
    return (_assinatura_arquivo(caminho), assinatura_binario)


def verificar_integridade(caminho: str, timeout: int = 180, ffmpeg_location: str = "") -> dict:
    """Decodifica o arquivo inteiro. ok=None quando o ffmpeg não está disponível."""
    chave = _chave_cache(caminho, ffmpeg_location)
    guardado = _cache_ffmpeg.get(chave)
    if guardado is not None:
        return dict(guardado[0])
    integridade, volume, cacheavel = _passada_combinada(caminho, timeout, ffmpeg_location)
    if cacheavel:
        _cache_ffmpeg[chave] = (integridade, volume)
    return integridade


_NUM = r"(-?\d+(?:\.\d+)?|-inf)"
_REGEXES_VOLUME = {
    "integrado_lufs": re.compile(rf"\bI:\s*{_NUM}\s*LUFS"),
    "faixa_dinamica_lu": re.compile(rf"\bLRA:\s*{_NUM}\s*LU\b"),
    "pico_dbfs": re.compile(rf"\bPeak:\s*{_NUM}\s*dBFS"),
}


def medir_volume(caminho: str, timeout: int = 300, ffmpeg_location: str = "") -> Optional[dict]:
    """Loudness integrado (LUFS), faixa dinâmica (LU) e pico (dBFS) via ffmpeg ebur128.

    None se o ffmpeg não existe, deu erro ou não devolveu o resumo.
    Reaproveita a passada de ``verificar_integridade`` quando ela já
    decodificou este arquivo (``--completo`` decodifica uma vez só).
    """
    chave = _chave_cache(caminho, ffmpeg_location)
    guardado = _cache_ffmpeg.get(chave)
    if guardado is not None:
        return dict(guardado[1]) if guardado[1] is not None else None
    integridade, volume, cacheavel = _passada_combinada(caminho, timeout, ffmpeg_location)
    if cacheavel:
        _cache_ffmpeg[chave] = (integridade, volume)
    return volume


def completar(dados: dict, ffmpeg_location: str = "") -> dict:
    """Acrescenta integridade e volume (ffmpeg) aos dados de `ler_arquivo`."""
    inicio = time.perf_counter()
    dados["integridade"] = verificar_integridade(dados["caminho"], ffmpeg_location=ffmpeg_location)
    dados["volume"] = medir_volume(dados["caminho"], ffmpeg_location=ffmpeg_location)
    dados["_ffmpeg_s"] = round(time.perf_counter() - inicio, 1)
    return dados


def para_json(dados: dict) -> dict:
    """Versão do relatório sem campos internos e com tudo serializável."""
    return {chave: valor for chave, valor in dados.items() if not chave.startswith("_")}


__all__ = [
    "AUDIO_EXTS",
    "DESTINOS_LINK",
    "GRUPOS",
    "ISSUES",
    "MIN_COVER_SIDE",
    "agrupar_tags",
    "completar",
    "destrinchar_comentario",
    "eh_comentario",
    "dimensoes_imagem",
    "formatar_duracao",
    "formatar_tamanho",
    "ler_arquivo",
    "link_do_arquivo",
    "listar_audios",
    "medir_volume",
    "para_json",
    "resumo_curto",
    "verificar_integridade",
]
