"""Tags de áudio (FLAC/M4A) e capa.

A montagem dos tags (``build_tags``) é PURA e testável e continua aqui: é o
vocabulário do Tidal (ISRC, BARCODE, ReplayGain, ``TIDALTRACKID``/
``TIDALALBUMID`` para o ``scan`` casar por tag). A GRAVAÇÃO é delegada ao
núcleo compartilhado (``ultra_core.tags.gravar_tags``, Fase 2), com o
vocabulário do Tidal descrito em ``vocabulario_tidal()``; os imports são
tardios, como os do ``mutagen`` eram, para o programa abrir mesmo sem as
dependências de tags (quem chama avisa e mantém o arquivo).

Comportamento do caminho de download (unificação com o qobuz-dl-ultra,
lote 1): ``preservar_desconhecidas=True``, igual ao qobuz -- tag que já
estava no arquivo e não está no dicionário (desconhecida ou de outro
vocabulário, ex.: ``QOBUZTRACKID`` ao retaguear) sobrevive, e a capa
existente fica quando nenhuma nova é entregue. Sem ``--multi-tags``,
``ARTIST`` etc. continuam texto único ``"A, B"``; com a opção, os
artistas estruturados do modelo viram valores múltiplos de verdade no
mesmo campo (igual ao qobuz; não há campos plurais ARTISTS/...). Os
toggles ``--no-*-tag`` omitem a tag correspondente E removem o valor
velho de arquivo existente (``campos_desligados`` vira ``remover_chaves``
na gravação, no download e no retroativo ``tags``); gênero, compositor,
regente, conjunto, obra e créditos não têm dado no modelo da API v1
(ver ``build_tags``), então esses toggles hoje só garantem a omissão e a
remoção do que já estava gravado. Campo factual que a API devolve vazio
não apaga o valor existente: ausência preserva, só valor novo substitui
(remoção automática só nos booleanos explícito/coletânea, cuja ausência
é o valor, e no ``YEAR`` quando há ``DATE``).
O COMMENT
técnico segue o mesmo formato do qobuz (``Fonte:``/``Qualidade:``/...),
com o vocabulário do Tidal e endereço fixo por categoria/slot
(``tidal_dl.tags.comentario``: cabeçalho de categoria só no painel,
slot vazio colapsa, notas na categoria 08); as link tags
``TIDAL_*_URL`` derivam do COMMENT final no núcleo. Num re-download
sobre arquivo existente, slot sem valor novo nesta execução (capa,
letra, links Apple, nota) é preservado no endereço dele -- vazio nunca
apaga (paridade com o qobuz). ``TITLESORT``/``ALBUMSORT`` são cópia
exata de ``TITLE``/``ALBUM`` (sem código de ordenação próprio: player
que trata palavra inicial como artigo, ex.: "Die", ordenaria a faixa
na letra errada); ``ARTISTSORT``/``ALBUMARTISTSORT`` seguem o nome de
ordenação de sempre. Representação legada de ordenação
(``TXXX:<campo>`` no MP3, freeform no M4A) sai quando o campo é
gravado/removido -- o núcleo grava a canônica (TSOT/TSOA/TSOP/TSO2,
sonm/soal/soar/soaa) mas não apaga a velha, e o player leria as duas.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

from ultra_core.biblioteca.nomes import classificar_release_type

from tidal_dl.api.models import Album, Stream, Track, Video
from tidal_dl.auxiliares.marcador_explicito import titulo_versao_canonico
from tidal_dl.configuracao.constants import (
    DEFAULT_VARIOUS_ARTISTS_ALIASES,
)
from tidal_dl.tags.qualidade import QualidadeReal, qualidade_do_playback

logger = logging.getLogger(__name__)

# Origem da capa gravada em COVER_SOURCE e na linha "Capa: ..." do COMMENT
# (mesmos textos do qobuz-dl-ultra; lote 5 da paridade).
COVER_SOURCE_TAG = "COVER_SOURCE"
COVER_SOURCE_APPLE = "Apple/iTunes"
COVER_SOURCE_TIDAL = "Tidal"
COVER_SOURCE_UNKNOWN = "Desconhecida"
# Artigos iniciais movidos para o fim no nome de ordenação, a mesma lista
# do _make_sort_name do qobuz-dl-ultra.
_ARTIGOS_SORT = (
    "The ",
    "A ",
    "An ",
    "Os ",
    "As ",
    "O ",
    "Los ",
    "Las ",
    "El ",
    "La ",
    "Les ",
    "Le ",
    "L'",
    "Die ",
    "Das ",
    "Der ",
    "Gli ",
    "I ",
    "Il ",
)

# Toggle ``no_<nome>_tag`` do config.ini -> campos que ele desliga.
# Espelha o que ``build_tags`` omite no download e cobre também os
# campos que a API não traz (GENRE/COMPOSER/...): em arquivo existente
# eles podem estar gravados, e o toggle manda removê-los (não só omitir
# do dicionário novo). Créditos são os campos de crédito sem toggle
# próprio (compositor/regente têm o deles). Download e retroativo
# ``tags`` usam o mesmo mapa (``campos_desligados``).
CAMPOS_POR_TOGGLE = {
    "album_artist": ("ALBUMARTIST", "ALBUMARTISTSORT"),
    "album_title": ("ALBUM", "ALBUMSORT"),
    "track_artist": ("ARTIST", "ARTISTSORT"),
    "track_title": ("TITLE", "TITLESORT"),
    "release_date": ("DATE", "YEAR"),
    "media_type": ("MEDIATYPE",),
    "release_type": ("RELEASETYPE",),
    "genre": ("GENRE",),
    "track_number": ("TRACKNUMBER",),
    "track_total": ("TRACKTOTAL",),
    "disc_number": ("DISCNUMBER",),
    "disc_total": ("DISCTOTAL",),
    "composer": ("COMPOSER",),
    "conductor": ("CONDUCTOR",),
    "ensemble": ("ENSEMBLE",),
    "work": ("WORK",),
    "credits": ("PERFORMER", "LYRICIST", "PRODUCER", "ENGINEER", "MIXER", "ARRANGER"),
    "replaygain": (
        "REPLAYGAIN_TRACK_GAIN",
        "REPLAYGAIN_TRACK_PEAK",
        "REPLAYGAIN_ALBUM_GAIN",
        "REPLAYGAIN_ALBUM_PEAK",
    ),
    "explicit": ("ITUNESADVISORY", "EXPLICIT", "RATING"),
    "copyright": ("COPYRIGHT",),
    "label": ("LABEL",),
    "upc": ("BARCODE",),
    "isrc": ("ISRC",),
}

# Booleanos cuja AUSÊNCIA é o valor: a API diz que não é explícita/não é
# coletânea, então a tag velha sai. Todo o resto é factual: API vazia
# preserva o valor existente (só valor novo substitui).
CAMPOS_BOOLEANOS = frozenset({"ITUNESADVISORY", "EXPLICIT", "RATING", "COMPILATION"})


def campos_desligados(settings: Any) -> frozenset:
    """Campos que os toggles ``no_*_tag``/link do config mandam tirar."""
    desligados: set[str] = set()
    for nome, campos in CAMPOS_POR_TOGGLE.items():
        if getattr(settings, f"no_{nome}_tag", False):
            desligados.update(campos)
    if getattr(settings, "no_link_tags", False):
        desligados.update(vocabulario_tidal().campos_link)
    elif getattr(settings, "no_album_url_tag", False):
        desligados.add("TIDAL_ALBUM_URL")
    return frozenset(desligados)


# Campos de ordenação com representação canônica própria (MP3
# TSOT/TSOA/TSOP/TSO2, M4A sonm/soal/soar/soaa, FLAC a própria chave).
# Só TITLESORT/ALBUMSORT são cópia exata de TITLE/ALBUM;
# ARTISTSORT/ALBUMARTISTSORT seguem o nome de ordenação de sempre e só
# entram aqui p/ a representação velha (TXXX/freeform) sair quando o
# campo é gravado/removido/migrado.
CAMPOS_ORDENACAO = ("TITLESORT", "ALBUMSORT", "ARTISTSORT", "ALBUMARTISTSORT")
# TITLE/ALBUM entram na limpeza de legado: TXXX:TITLE/freeform ao lado
# do TIT2/©nam divergente fazia a leitura comum fundir os dois e o
# retroativo regravar p/ sempre (diff fantasma, sem idempotência).
# Link tag explícita em MP3/M4A vira TXXX/freeform; remover pelo
# vocabulário só acha o WXXX -- a representação velha sai na limpeza,
# mas só em remoção explícita: gravar a link tag é gravar o próprio
# TXXX/freeform, e limpar depois apagaria o que acabou de gravar
# (undo restaurando URL só em tag).
CAMPOS_LINK = frozenset(
    {
        "TIDAL_TRACK_URL",
        "TIDAL_ALBUM_URL",
        "TIDAL_ARTIST_URL",
        "APPLE_MUSIC_TRACK_URL",
        "APPLE_MUSIC_ALBUM_URL",
    }
)
CAMPOS_LEGADO_LIMPAR = CAMPOS_ORDENACAO + ("TITLE", "ALBUM") + tuple(CAMPOS_LINK)
_FONTE_ORDENACAO = {"TITLESORT": "TITLE", "ALBUMSORT": "ALBUM"}
_QUADROS_ORDENACAO_MP3 = {
    "TITLESORT": "TSOT",
    "ALBUMSORT": "TSOA",
    "ARTISTSORT": "TSOP",
    "ALBUMARTISTSORT": "TSO2",
}
_ATOMOS_ORDENACAO_M4A = {
    "TITLESORT": "sonm",
    "ALBUMSORT": "soal",
    "ARTISTSORT": "soar",
    "ALBUMARTISTSORT": "soaa",
}


def _primeiro_valor(valores: Any) -> str:
    """Primeiro valor não vazio, aparado (é assim que o núcleo grava)."""
    if isinstance(valores, (str, bytes)):
        valores = [valores]
    for valor in valores or []:
        texto = valor.decode("utf-8", "replace") if isinstance(valor, bytes) else str(valor)
        if texto.strip():
            return texto.strip()
    return ""


def estado_ordenacao(
    path: str, audio: Any = None
) -> tuple[dict[str, str], dict[str, tuple[list[list[str]], list[list[str]]]]]:
    """(fontes, representações) de ordenação do arquivo, sem gravar.

    ``fontes``: TITLE/ALBUM locais por campo de ordenação (``""`` sem
    fonte), na seleção que o player vê -- canônica presente manda
    (TIT2/TALB, ©nam/©alb, chave Vorbis); sem ela, a última tag livre
    equivalente (``TXXX:TITLE``/freeform em qualquer caixa/namespace).
    ``representações``: ``{campo: (canônicas, velhas)}`` com os valores
    crus de cada representação física; separadas porque legado sozinho
    com o texto certo ainda precisa migrar p/ a canônica, e a leitura
    comum (``ler_tags``) funde tudo escondendo a divergência.
    ``audio`` é o objeto mutagen de uma sessão já aberta (um parse só).
    Erro de leitura devolve tudo vazio: quem chama não inventa falta.
    """
    fontes = {campo: "" for campo in _FONTE_ORDENACAO}
    # TITLE/ALBUM entram nas representações (lista completa) p/ o
    # snapshot de undo não reduzir título multivalorado ao primeiro.
    representacoes: dict[str, tuple[list[list[str]], list[list[str]]]] = {
        campo: ([], []) for campo in (*CAMPOS_ORDENACAO, "TITLE", "ALBUM")
    }
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".flac":
            if audio is None:
                from mutagen.flac import FLAC  # noqa: PLC0415

                audio = FLAC(path)
            tags_flac = {
                str(chave).upper(): [str(v) for v in valores] for chave, valores in (audio.tags or {}).items()
            }
            for campo, fonte_campo in _FONTE_ORDENACAO.items():
                fontes[campo] = _primeiro_valor(tags_flac.get(fonte_campo))
            for campo, (canonicas, _velhas) in representacoes.items():
                if campo in tags_flac:
                    canonicas.append(tags_flac[campo])
        elif ext == ".mp3":
            id3 = getattr(audio, "tags", audio)
            if id3 is None and audio is None:
                import mutagen.id3 as _id3  # noqa: PLC0415

                try:
                    id3 = _id3.ID3(path)
                except _id3.ID3NoHeaderError:
                    id3 = _id3.ID3()
            if id3 is not None:
                for campo, fonte_campo in _FONTE_ORDENACAO.items():
                    quadro_id = "TIT2" if fonte_campo == "TITLE" else "TALB"
                    quadro = id3.get(quadro_id)
                    livres = [
                        [str(v) for v in q.text]
                        for q in id3.getall("TXXX")
                        if str(getattr(q, "desc", "")).upper() == fonte_campo
                    ]
                    if quadro is not None:
                        valores = [str(v) for v in quadro.text]
                        representacoes[fonte_campo][0].append(valores)
                    else:
                        valores = livres[-1] if livres else []
                    representacoes[fonte_campo][1].extend(livres)
                    fontes[campo] = _primeiro_valor(valores)
                for campo in CAMPOS_ORDENACAO:
                    canonicas, velhas = representacoes[campo]
                    for quadro in id3.getall(_QUADROS_ORDENACAO_MP3[campo]):
                        canonicas.append([str(v) for v in quadro.text])
                    for quadro in id3.getall("TXXX"):
                        if str(getattr(quadro, "desc", "")).upper() == campo:
                            velhas.append([str(v) for v in quadro.text])
        elif ext in (".m4a", ".mp4"):
            if audio is None:
                from mutagen.mp4 import MP4  # noqa: PLC0415

                audio = MP4(path)
            tags_mp4 = audio.tags or {}

            def _livres(campo: str) -> list[list[str]]:
                return [
                    [
                        v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v)
                        for v in tags_mp4[chave]
                    ]
                    for chave in tags_mp4.keys()
                    if str(chave).startswith("----:") and str(chave).rsplit(":", 1)[-1].upper() == campo
                ]

            for campo, fonte_campo in _FONTE_ORDENACAO.items():
                atomo = "\xa9nam" if fonte_campo == "TITLE" else "\xa9alb"
                livres = _livres(fonte_campo)
                if atomo in tags_mp4:
                    valores = [str(v) for v in tags_mp4[atomo]]
                    representacoes[fonte_campo][0].append(valores)
                else:
                    valores = livres[-1] if livres else []
                representacoes[fonte_campo][1].extend(livres)
                fontes[campo] = _primeiro_valor(valores)
            for campo in CAMPOS_ORDENACAO:
                canonicas, velhas = representacoes[campo]
                atomo_sort = _ATOMOS_ORDENACAO_M4A[campo]
                if atomo_sort in tags_mp4:
                    canonicas.append([str(v) for v in tags_mp4[atomo_sort]])
                velhas.extend(_livres(campo))
    except Exception:
        logger.debug("Sem estado de ordenação legível em %s", path, exc_info=True)
        return {campo: "" for campo in _FONTE_ORDENACAO}, {
            campo: ([], []) for campo in (*CAMPOS_ORDENACAO, "TITLE", "ALBUM")
        }
    return fontes, representacoes


def snapshot_ordenacao(path: Any, antes: dict) -> dict:
    """``antes`` p/ o diário de undo com a representação canônica mandando.

    A leitura comum funde canônica+legado na mesma chave (TIT2 e
    TXXX:TITLE viram TITLE, ordem-dependente): snapshot com o valor
    legado divergente faria o ``--undo`` gravar o legado no campo
    canônico e perder o título original. Fonte (TITLE/ALBUM) e sort
    entram pelo valor canônico quando existe, senão pelo legado --
    o valor que o player via. A representação legada em si não
    ressuscita no undo (documentado).
    """
    _fontes, representacoes = estado_ordenacao(path)
    snapshot = dict(antes)
    for campo, (canonicas, velhas) in representacoes.items():
        valores = [
            str(valor)
            for grupo in (canonicas or velhas)
            for valor in (grupo if isinstance(grupo, (list, tuple)) else [grupo])
            if str(valor).strip()
        ]
        if valores:
            snapshot[campo] = valores
    return snapshot


def completar_sort_fonte_local(tags: dict[str, Any], fontes: Any = None, remover: Any = ()) -> dict[str, Any]:
    """Dicionário com TITLESORT/ALBUMSORT exatos do TITLE/ALBUM final.

    TITLE/ALBUM no dicionário mandam (o sort é cópia deles, mesmo se o
    dicionário trazia código velho); sem eles no dicionário, o
    TITLE/ALBUM local fica no arquivo (vazio nunca apaga) e o sort é
    cópia exata dele (``fontes`` de ``estado_ordenacao``). Campo em
    ``remover`` (toggle de título ligado) não nasce. TITLE/ALBUM
    explicitamente vazios no dicionário são remoção: o sort sai junto.
    """
    resultado = dict(tags)
    removidos = {str(campo).upper() for campo in remover or ()}
    for campo, fonte_campo in _FONTE_ORDENACAO.items():
        if campo in removidos:
            resultado.pop(campo, None)
            continue
        if fonte_campo in resultado:
            valor = _primeiro_valor(resultado.get(fonte_campo))
            resultado[campo] = valor if valor else []
        elif campo not in resultado and fontes and fontes.get(campo):
            resultado[campo] = fontes[campo]
    return resultado


def plano_ordenacao_existente(
    path: str, settings: Any = None, audio: Any = None
) -> tuple[dict[str, list[str]], frozenset]:
    """(tags, remover) p/ corrigir a ordenação de um existente.

    TITLESORT/ALBUMSORT desatualizados (ausentes, código errado,
    duplicados ou só em representação velha) viram cópia exata do
    TITLE/ALBUM local; sem fonte local, o valor existente fica (vazio
    nunca apaga) e só a representação velha migra p/ a canônica.
    ARTISTSORT/ALBUMARTISTSORT só migram de representação, valor como
    está. Toggle de título/artista ligado: representação velha sai
    (a canônica junto); canônica sozinha sob toggle é remoção do
    caminho completo (download/tags), não do completar existente.
    Plano vazio = ordenação já exata (idempotente).
    """
    fontes, representacoes = estado_ordenacao(path, audio)
    desligados = campos_desligados(settings)
    plano: dict[str, list[str]] = {}
    remover: set[str] = set()
    for campo in CAMPOS_ORDENACAO:
        canonicas, velhas = representacoes[campo]
        if campo in desligados:
            if velhas:
                remover.add(campo)
            continue
        fonte = fontes.get(campo, "")
        if fonte:
            if canonicas != [[fonte]] or velhas:
                plano[campo] = [fonte]
        elif velhas and canonicas:
            # Só limpar o legado: regrava a canônica como está.
            plano[campo] = list(canonicas[0])
        elif velhas:
            valor = _primeiro_valor(velhas[-1])
            if valor:
                plano[campo] = [valor]
            else:
                remover.add(campo)
    return plano, frozenset(remover)


def limpar_legado_ordenacao(path: str, campos: Any) -> bool:
    """Apaga ``TXXX:<campo>``/freeform dos campos; True se apagou algo.

    O núcleo grava/remove a representação canônica (TSOT/sonm...) mas
    não a velha; sem isto o player lê as duas e pode ordenar pelo
    código antigo. FLAC não tem representação velha (a chave é a
    canônica). Só grava se algo saiu.
    """
    alvos = {str(campo).upper() for campo in campos or ()} & set(CAMPOS_LEGADO_LIMPAR)
    if not alvos:
        return False
    ext = os.path.splitext(path)[1].lower()
    if ext == ".mp3":
        import mutagen.id3 as id3  # noqa: PLC0415

        try:
            tags_id3 = id3.ID3(path)
        except id3.ID3NoHeaderError:
            return False
        velhos = [
            quadro for quadro in tags_id3.getall("TXXX") if str(getattr(quadro, "desc", "")).upper() in alvos
        ]
        if not velhos:
            return False
        for quadro in velhos:
            del tags_id3[quadro.HashKey]
        tags_id3.save(path)
        return True
    if ext in (".m4a", ".mp4"):
        from mutagen.mp4 import MP4  # noqa: PLC0415

        audio = MP4(path)
        if not audio.tags:
            return False
        chaves = [
            chave
            for chave in list(audio.tags.keys())
            if str(chave).startswith("----:") and str(chave).rsplit(":", 1)[-1].upper() in alvos
        ]
        if not chaves:
            return False
        for chave in chaves:
            del audio.tags[chave]
        audio.save()
        return True
    return False


def kwargs_letra_opcoes(opcoes_cls: Any, settings: Any) -> dict[str, Any]:
    """Kwargs de letra do ``OpcoesTags`` que o núcleo instalado aceita.

    ``lyrics_word_sync`` só existe no núcleo novo: com o publicado
    antigo a chave é omitida (ponte), com o novo o ``true`` explícito
    do config chega à escrita -- sem isto o núcleo convertia a letra
    embutida p/ linha por linha antes do ajuste de layout (Devin
    #215).
    """
    import dataclasses  # noqa: PLC0415

    campos = (
        {f.name for f in dataclasses.fields(opcoes_cls)} if dataclasses.is_dataclass(opcoes_cls) else set()
    )
    kwargs: dict[str, Any] = {}
    if "lyrics_word_sync" in campos:
        kwargs["lyrics_word_sync"] = bool(getattr(settings, "lyrics_word_sync", False))
    return kwargs


def _unsynced_existente(path: str) -> list[str]:
    """Valores crus do ``UNSYNCEDLYRICS`` existente (FLAC/MP3/M4A)."""
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".flac":
            from mutagen.flac import FLAC  # noqa: PLC0415

            audio: Any = FLAC(path)
            if not audio.tags:
                return []
            return [
                str(v)
                for chave, valores in audio.tags.items()
                if chave.upper() == "UNSYNCEDLYRICS"
                for v in valores
            ]
        if ext == ".mp3":
            import mutagen.id3 as id3  # noqa: PLC0415

            try:
                quadros = id3.ID3(path)
            except id3.ID3NoHeaderError:
                return []
            valores = [str(q.text) for q in quadros.getall("USLT") if str(q.desc or "") == "UNSYNCEDLYRICS"]
            valores += [
                str(v)
                for q in quadros.getall("TXXX")
                if str(getattr(q, "desc", "")).upper() == "UNSYNCEDLYRICS"
                for v in q.text
            ]
            return valores
        if ext in (".m4a", ".mp4"):
            from mutagen.mp4 import MP4  # noqa: PLC0415

            audio_mp4 = MP4(path)
            if not audio_mp4.tags:
                return []
            return [
                bytes(v).decode("utf-8", "replace")
                for chave, valores in audio_mp4.tags.items()
                if str(chave).startswith("----:")
                and str(chave).rsplit(":", 1)[-1].upper() == "UNSYNCEDLYRICS"
                for v in valores
            ]
    except Exception:
        logger.debug("Sem leitura do UNSYNCEDLYRICS existente em %s", path, exc_info=True)
    return []


def _restaurar_unsynced(path: str, valores: list[str]) -> None:
    """Regrava cru o ``UNSYNCEDLYRICS`` preservado (USLT no MP3)."""
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".flac":
            from mutagen.flac import FLAC  # noqa: PLC0415

            audio = FLAC(path)
            if audio.tags is None:
                audio.add_tags()
            audio["UNSYNCEDLYRICS"] = valores
            audio.save()
        elif ext == ".mp3":
            import mutagen.id3 as id3  # noqa: PLC0415

            try:
                quadros = id3.ID3(path)
            except id3.ID3NoHeaderError:
                quadros = id3.ID3()
            for quadro in list(quadros.getall("USLT")):
                if str(quadro.desc or "") == "UNSYNCEDLYRICS":
                    quadros.delall(quadro.HashKey)
            for quadro in list(quadros.getall("TXXX")):
                if str(getattr(quadro, "desc", "")).upper() == "UNSYNCEDLYRICS":
                    quadros.delall(quadro.HashKey)
            if len(valores) == 1:
                quadros.add(id3.USLT(encoding=3, lang="eng", desc="UNSYNCEDLYRICS", text=valores[0]))
            else:
                # Multivalor volta como lista em TXXX, sem mesclar.
                quadros.add(id3.TXXX(encoding=3, desc="UNSYNCEDLYRICS", text=valores))
            quadros.save(path)
        elif ext in (".m4a", ".mp4"):
            from mutagen.mp4 import MP4, MP4FreeForm  # noqa: PLC0415

            audio_mp4 = MP4(path)
            if audio_mp4.tags is None:
                audio_mp4.add_tags()
            audio_mp4["----:com.apple.iTunes:UNSYNCEDLYRICS"] = [
                MP4FreeForm(v.encode("utf-8")) for v in valores
            ]
            audio_mp4.save()
    except Exception:
        logger.debug("Sem restauração do UNSYNCEDLYRICS em %s", path, exc_info=True)


def gravar_tags_com_ordenacao(
    path: str,
    tags: dict[str, Any],
    capa: Optional[bytes] = None,
    opcoes: Any = None,
    vocabulario: Any = None,
) -> None:
    """``gravar_tags`` do núcleo + limpeza do legado de ordenação.

    Campo de ordenação (e TITLE/ALBUM) gravado ou removido nesta
    escrita perde a representação velha (TXXX/freeform); campo não
    mencionado fica como está (preservação de sempre).

    O núcleo novo aposenta o ``UNSYNCEDLYRICS`` existente ao gravar
    principal sincronizada; aqui ele só sai quando a principal cobre
    o conteúdo dele (``unsynced_coberto``) -- tradução plana única ao
    lado de um ``.lrc`` monolíngue incorporado pelo ``tags`` não some
    (Devin #215). Remoção explícita (valor vazio/remover_chaves)
    continua valendo.
    """
    from ultra_core.tags import gravar_tags  # noqa: PLC0415

    principal_bruta = tags.get("LYRICS", tags.get("©lyr"))
    principais = [
        str(v)
        for v in (principal_bruta if isinstance(principal_bruta, (list, tuple)) else [principal_bruta])
        if v
    ]
    remover = {str(c).upper() for c in getattr(opcoes, "remover_chaves", ()) or ()}
    unsynced_antes: list[str] = []
    if principais and "UNSYNCEDLYRICS" not in remover and tags.get("UNSYNCEDLYRICS") not in ([], [""]):
        from tidal_dl.letras.layout import tem_sincronia  # noqa: PLC0415

        if any(tem_sincronia(p) for p in principais):
            unsynced_antes = _unsynced_existente(path)
    gravar_tags(path, tags, capa=capa, opcoes=opcoes, vocabulario=vocabulario)
    if unsynced_antes:
        from tidal_dl.letras.layout import unsynced_coberto  # noqa: PLC0415

        ficam = [v for v in unsynced_antes if not any(unsynced_coberto(p, v) for p in principais)]
        if ficam and _unsynced_existente(path) != ficam:
            _restaurar_unsynced(path, ficam)
    # Advisory limpo/nenhum no M4A: o núcleo na base grava rtng com
    # ``or 1`` ("0" virava explícito); até ele corrigir, o átomo é
    # acertado aqui p/ o valor pedido (0 nenhum, 2 limpo, 1 explícito).
    advisory = tags.get("ITUNESADVISORY")
    if advisory is not None and os.path.splitext(path)[1].lower() in (".m4a", ".mp4"):
        valor = advisory[0] if isinstance(advisory, (list, tuple)) else advisory
        try:
            numero = int(float(str(valor)))
        except (TypeError, ValueError):
            numero = None
        if numero in (0, 1, 2):
            try:
                from mutagen.mp4 import MP4

                audio = MP4(path)
                if audio.tags is not None and list(audio.tags.get("rtng") or []) != [numero]:
                    audio["rtng"] = [numero]
                    audio.save()
            except Exception:
                logger.debug("Sem acerto de rtng em %s", path, exc_info=True)
    gravados = {str(chave).upper() for chave in tags}
    removidos = {str(chave).upper() for chave in getattr(opcoes, "remover_chaves", ()) or ()}
    # Link gravado explicitamente é o próprio TXXX/freeform: só limpa
    # em remoção explícita, nunca logo após gravar.
    campos = (gravados - CAMPOS_LINK) | removidos
    limpar_legado_ordenacao(path, campos)


def make_sort_name(name: str) -> str:
    """Nome de ordenação: "The Beatles" -> "Beatles, The" (igual ao qobuz)."""
    texto = str(name or "")
    for artigo in _ARTIGOS_SORT:
        if texto.startswith(artigo):
            return texto[len(artigo) :].strip() + ", " + artigo.strip()
    return texto


def _nomes_unicos(nomes: list[str]) -> list[str]:
    return list(dict.fromkeys(n.strip() for n in nomes if n and n.strip()))


def _nomes_faixa(track: Track) -> list[str]:
    nomes = _nomes_unicos([a.name for a in track.artists])
    return nomes or _nomes_unicos([track.artist.name])


def _nomes_album(album: Album) -> list[str]:
    principais = [a.name for a in album.artists if (a.type or "").upper() == "MAIN"]
    nomes = _nomes_unicos(principais) or _nomes_unicos([a.name for a in album.artists])
    return nomes or _nomes_unicos([album.artist.name])


def _eh_coletanea(album: Album, release_type: str) -> bool:
    """COMPILATION=1: classificação compilation ou álbum-artista Various.

    Mesma regra do qobuz (classificação corrigida, não o type cru da API,
    para a tag não discordar da pasta; aliases padrão de Various Artists).
    """
    if release_type == "compilation":
        return True
    aliases = {a.casefold() for a in DEFAULT_VARIOUS_ARTISTS_ALIASES}
    return any(nome.casefold() in aliases for nome in _nomes_album(album))


def _idioma_letra(language: str) -> str:
    """Idioma da letra p/ tag/COMMENT; "unknown" do núcleo vira ausência."""
    texto = str(language or "").strip()
    return "" if texto.lower() == "unknown" else texto


def image_mime(data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return "image/jpeg"


def _db(v: Optional[float]) -> Optional[str]:
    # Formato cru, igual ao qobuz-dl-ultra: o valor como veio da API, sem
    # arredondar para 2 casas (``-7.123456 dB``, não ``-7.12 dB``).
    return f"{v} dB" if v is not None else None


def _peak(v: Optional[float]) -> Optional[str]:
    return f"{v}" if v is not None else None


def _tamanho_legivel(n: int) -> str:
    # Mesmo espírito do humanize.naturalsize(binary=True) do qobuz.
    valor = float(n)
    for unidade in ("B", "KiB", "MiB", "GiB"):
        if valor < 1024 or unidade == "GiB":
            return f"{valor:.0f} {unidade}" if unidade == "B" else f"{valor:.1f} {unidade}"
        valor /= 1024
    return f"{valor:.1f} GiB"  # pragma: no cover


def _url_tidal(url: str, tipo: str, ident: int) -> str:
    """URL do modelo quando a API a deu; senão a canônica tidal.com/<tipo>/<id>."""
    if url:
        return url
    return f"https://tidal.com/{tipo}/{ident}" if ident else ""


def comentario_tecnico(
    track: Track,
    album: Album,
    stream: Optional[Stream],
    *,
    bit_depth: Optional[int] = None,
    sample_rate: Optional[int] = None,
    cover: Optional[bytes] = None,
    cover_size: Any = None,
    cover_source: Optional[str] = None,
    lyrics: str = "",
    lyrics_synced: str = "",
    lyrics_source: str = "",
    lyrics_language: str = "",
    lyrics_bilingual: bool = False,
    lyrics_auto_translation: bool = False,
    lyrics_campo_traducao: str = "",
    lyrics_ttml_embutido: bool = False,
    lyrics_ttml_arquivo: bool = False,
    qualidade_real: Optional[QualidadeReal] = None,
) -> str:
    """COMMENT técnico no mesmo formato do qobuz-dl-ultra, vocabulário Tidal.

    Uma linha por item, cada parte no slot do endereço fixo dela
    (``montar_comentario``): fonte (01), qualidade entregue/hi-res
    (02), duração/tipo/lançamento/ID (03), URLs da faixa/álbum/artista
    (04, das quais o núcleo deriva as link tags), links Apple (05),
    capa embutida/fonte (06) e letra (07). O que o modelo não tem não é
    inventado: sem capa nova não há valor novo de capa, sem letra não há
    valor novo de letra -- slot vazio colapsa aqui e, na gravação sobre
    arquivo existente, o valor antigo do slot fica (ver ``tag_flac``).

    A linha ``Qualidade:`` é a qualidade REAL da faixa
    (``qualidade_real`` do probe/remux/playback, ``rotulo_longo`` do
    núcleo): AAC sai ``AAC 320 kbps``, Atmos só com sinal real de
    Atmos, e sem fonte confiável sai ``qualidade desconhecida`` --
    nunca bits/taxa assumidos do tier, e sem rótulo de teto do
    catálogo: só a qualidade real entregue.
    """
    real = qualidade_real or qualidade_do_playback(stream, bit_depth=bit_depth, sample_rate=sample_rate)
    atmos = real.atmos
    if atmos:
        linha_qualidade = "Dolby Atmos"
        hires = False
    elif real.conhecida:
        # Mesmo desenho do qobuz: "FLAC 24-bit / 96 kHz / Estéreo"
        # (vírgula decimal do rotulo_longo: "44,1 kHz").
        linha_qualidade = f"{real.rotulo_longo} / Estéreo"
        hires = bool(
            (real.bits is not None and real.bits > 16) or (real.taxa_hz is not None and real.taxa_hz > 44100)
        )
    else:
        linha_qualidade = real.rotulo_longo  # "qualidade desconhecida"
        hires = False

    from tidal_dl.tags.comentario import montar_comentario, valor_do_slot_comentario

    valores: dict[str, Any] = {"fonte": "Tidal", "qualidade": linha_qualidade}
    dur = int(track.duration or 0)
    rel = album.release_date or ""
    if len(rel) >= 10 and rel[4] == "-" and rel[7] == "-":
        rel = f"{rel[8:10]}/{rel[5:7]}/{rel[:4]}"
    valores.update(
        {
            "hi_res": "Sim" if hires else "Não",
            "duracao": f"{dur // 60}:{dur % 60:02d}" if dur else "?",
            "tipo": album.release_type,
            "lancamento": rel or "?",
            "trk_id": track.id or "?",
        }
    )
    artista_id = album.artist.id or track.artist.id
    for slot, url in (
        ("faixa_servico", _url_tidal(track.url, "track", track.id)),
        ("album_servico", _url_tidal(album.url, "album", album.id)),
        ("artista_servico", _url_tidal("", "artist", artista_id)),
    ):
        if url:
            valores[slot] = url
    # Links Apple Music achados junto com a capa (lote 5): slots 05,
    # logo abaixo dos links do Tidal, como no qobuz. Bônus: nunca
    # derruba a gravação; sem registro novo, o slot antigo fica na
    # mescla da gravação (re-download).
    linhas_apple = _linhas_links_apple(track, album)
    for slot in ("faixa_apple", "album_apple"):
        valor_apple = valor_do_slot_comentario(linhas_apple, slot)
        if valor_apple:
            valores[slot] = valor_apple
    if cover:
        capa = _tamanho_legivel(len(cover))
        if cover_size:
            # "org" (default unificado) sai como no qobuz; número vira NxN.
            solicitada = f"{cover_size}x{cover_size}" if str(cover_size).isdigit() else str(cover_size)
            capa += f" | Solicitada: {solicitada}"
        valores["capa_embutida"] = capa
        valores["capa"] = cover_source or COVER_SOURCE_TIDAL
    if lyrics_source and (lyrics_synced or lyrics or lyrics_ttml_embutido):
        from tidal_dl.letras.lyrics import linha_comentario_letra  # noqa: PLC0415

        valores["letra"] = linha_comentario_letra(
            lyrics_source,
            synced=bool(lyrics_synced or lyrics_ttml_embutido),
            language=lyrics_language,
            bilingual=lyrics_bilingual,
            traducao_automatica=lyrics_auto_translation,
            campo_traducao=lyrics_campo_traducao,
            ttml_embutido=lyrics_ttml_embutido,
            ttml_arquivo=lyrics_ttml_arquivo,
        )
    return montar_comentario(valores, servico="Tidal")


def _item_apple(track: Track) -> dict:
    """Dict neutro da faixa p/ o registro de links Apple (ultra-core)."""
    return {
        "id": track.id,
        "title": track.title,
        "version": track.version,
        "track_number": track.track_number,
        "media_number": track.volume_number,
        "duration": track.duration,
    }


def _linhas_links_apple(track: Track, album: Album) -> list:
    """Linhas "Faixa/Álbum Apple Music" do COMMENT (ver apple_links.py).

    Usa o que a busca da capa achou nesta execução; sem registro (capa do
    Tidal, og_cover desligado), nenhuma linha nova -- as que o arquivo já
    tinha ficam nos slots 05 na mescla da gravação (``tag_flac``), sem
    sumir no re-download.
    """
    try:
        from tidal_dl.apple import links as apple_links

        return apple_links.linhas_para(album.id, _item_apple(track))
    except Exception:  # os links são um bônus: nunca derrubam as tags
        logger.debug("Falha ao montar os links do Apple Music", exc_info=True)
        return []


def total_do_disco(track: Track, album: Album, faixas: Any = None) -> Optional[int]:
    """``TRACKTOTAL`` por disco: faixas do disco da faixa, não do álbum.

    Igual ao ``_tracktotal_do_disco`` do qobuz: disco único usa o total
    do álbum (é o total do disco); multi-disco só com a lista completa
    de faixas do álbum (``len(faixas) == number_of_tracks``), contando
    as do mesmo ``volume_number``. Sem a lista completa o total por
    disco não é conhecido: devolve ``None`` e quem chama omite/preserva
    o ``TRACKTOTAL`` em vez de gravar o total do álbum como se fosse o
    do disco (número não se inventa). Com
    ``continuous_track_numbers`` o total é o do álbum e quem chama
    passa esse valor explicitamente ao ``build_tags``.
    """
    total_album = int(getattr(album, "number_of_tracks", 0) or 0)
    if int(getattr(album, "number_of_volumes", 1) or 1) <= 1:
        if total_album:
            return total_album
        return len(faixas) if faixas else None
    if not total_album or not faixas or len(faixas) != total_album:
        return None
    disco = int(getattr(track, "volume_number", 0) or 1)
    no_disco = sum(1 for faixa in faixas if int(getattr(faixa, "volume_number", 0) or 1) == disco)
    return no_disco or None


def build_tags(
    track: Track,
    album: Album,
    stream: Optional[Stream] = None,
    *,
    total_tracks: Optional[int] = None,
    total_discs: Optional[int] = None,
    lyrics: str = "",
    lyrics_synced: str = "",
    lyrics_source: str = "",
    lyrics_language: str = "",
    lyrics_bilingual: bool = False,
    lyrics_auto_translation: bool = False,
    lyrics_ttml: str = "",
    lyrics_campo_traducao: str = "",
    lyrics_texto_traducao: str = "",
    lyrics_ttml_arquivo: bool = False,
    cover: Optional[bytes] = None,
    cover_size: Any = None,
    cover_source: Optional[str] = None,
    musicbrainz_ids: Any = None,
    bit_depth: Optional[int] = None,
    sample_rate: Optional[int] = None,
    settings: Any = None,
    track_number: Optional[int] = None,
    incluir_comentario: bool = True,
    qualidade_real: Optional[QualidadeReal] = None,
) -> dict[str, Any]:
    """Dicionário ``CHAVE -> valor`` (estilo Vorbis). Valores vazios são omitidos.

    ``LYRICS`` prefere a versão SINCRONIZADA (LRC, ``[mm:ss.xx] ...``) quando
    ela existe -- a maioria dos players que leem essa tag mostra o texto
    igual mesmo sem suportar sincronia, e os poucos que suportam ganham a
    sincronia de graça. ANTES só a versão plana ia pra tag, mesmo quando uma
    versão sincronizada estava disponível (o ``.lrc`` avulso continua sendo
    a fonte "oficial" de sincronia pra quem prefere isso a um tag).
    ``UNSYNCEDLYRICS`` novo não é gravado (só sincronizada entra; o
    existente plano sai na gravação quando há substituta sincronizada).
    Layout da tradução: juntas (padrão) grava só a principal bilíngue
    intercalada, sem campo duplicado; separadas (opt-in, player comum
    não lê ``LYRICS-<LANG>``) grava original + campo.
    """
    # stream=None é o --tag-only: sem baixar o áudio não há manifesto;
    # replay gain vem da faixa e o COMMENT existente é preservado
    # (incluir_comentario=False), sem inventar qualidade entregue.
    tg = stream.replay_gain if stream and stream.replay_gain is not None else track.replay_gain
    tp = stream.peak if stream and stream.peak is not None else track.peak
    generos: list[str] = []
    for origem in (getattr(track, "genres", []), getattr(album, "genres", [])):
        valores = [origem] if isinstance(origem, str) else list(origem or [])
        for valor in valores:
            # Valor juntado por vírgula ("Rock, Pop") é mais de um gênero:
            # sem quebrar, o multi-tags gravava GENRE=["Rock, Pop"] como
            # um valor só. Sem repetir, ordem da fonte.
            for parte in str(valor or "").split(","):
                texto = parte.strip()
                if texto and texto.casefold() not in {"none", "null", "undefined", "n/a", "unknown"}:
                    if texto.casefold() not in {g.casefold() for g in generos}:
                        generos.append(texto)
    copyright_ = (track.copyright or album.copyright or "").strip()
    if copyright_.lower() == "n/a":
        copyright_ = ""  # sem copyright é ausência, nunca o literal "n/a"
    # RELEASETYPE minúsculo (album/single/ep/compilation/live), como o
    # MusicBrainz e o qobuz: mesma classificação da pasta (contagem real
    # de faixas e palavras-chave valem mais que o type da API). Sem tipo
    # reconhecido, não grava nada.
    release_type = classificar_release_type(
        title=album.title,
        version=album.version,
        track_count=album.number_of_tracks,
        duration_seconds=album.duration,
        api_release_type=album.type,
    )
    if release_type == "unknown":
        release_type = ""
    idioma = _idioma_letra(lyrics_language)
    if lyrics_synced or lyrics:
        # Idioma da letra entregue vence metadado errado (PT rotulado
        # EN); unknown sem evidência forte continua ausência.
        from tidal_dl.letras.lyrics import idioma_real

        corrigido = idioma_real(lyrics_synced or lyrics, idioma, bilingue=lyrics_bilingual)
        idioma = "" if corrigido == "unknown" else corrigido
    tem_letra = bool(lyrics_synced or lyrics or lyrics_ttml)
    # Layout na fronteira: resultado interno é juntas; aqui vira o
    # que grava (juntas sem campo, separadas original + campo).
    if lyrics_synced and lyrics_texto_traducao:
        from types import SimpleNamespace

        from tidal_dl.letras.layout import aplicar_layout_resultado, resolver_layout

        _layout_resultado = SimpleNamespace(
            lrc=lyrics_synced,
            plain=lyrics,
            campo_traducao=lyrics_campo_traducao,
            texto_traducao=lyrics_texto_traducao,
            bilingual=lyrics_bilingual,
            language=lyrics_language,
        )
        aplicar_layout_resultado(_layout_resultado, resolver_layout(settings))
        lyrics_synced = _layout_resultado.lrc
        lyrics_campo_traducao = _layout_resultado.campo_traducao
        lyrics_texto_traducao = _layout_resultado.texto_traducao

    def ligado(nome: str) -> bool:
        """True se o toggle --no-<nome>-tag NÃO foi pedido."""
        return not getattr(settings, f"no_{nome}_tag", False)

    # TITLE com exatamente um 🅴 quando explícita, igual ao qobuz (o
    # marcador também vai no nome do arquivo e no ITUNESADVISORY);
    # título da API já com 🅴/[E] não duplica e limpa não mantém.
    titulo = titulo_versao_canonico(track.title, track.version, bool(track.explicit))
    # Marcador é da faixa, não do álbum: ALBUM/ALBUMSORT sem 🅴/[E]
    # final vindo da API (pasta não é tocada aqui).
    album_titulo = titulo_versao_canonico(album.title, album.version, False)
    tags: dict[str, Any] = {
        "TITLE": titulo if ligado("track_title") else None,
        # Ordenação exata: mesma grafia do título/álbum final (com
        # versão e 🅴), sem tirar artigo nem gerar código.
        "TITLESORT": titulo if ligado("track_title") else None,
        "ARTIST": track.artist_names if ligado("track_artist") else None,
        "ARTISTSORT": ", ".join(make_sort_name(n) for n in _nomes_faixa(track))
        if ligado("track_artist")
        else None,
        "ALBUMARTIST": album.album_artist if ligado("album_artist") else None,
        "ALBUMARTISTSORT": ", ".join(make_sort_name(n) for n in _nomes_album(album))
        if ligado("album_artist")
        else None,
        "ALBUM": album_titulo if ligado("album_title") else None,
        "ALBUMSORT": album_titulo if ligado("album_title") else None,
        "TRACKNUMBER": ((track_number if track_number is not None else track.track_number) or None)
        if ligado("track_number")
        else None,
        # total_tracks explícito é o total por disco (ou o do álbum na
        # numeração contínua), calculado por quem chama
        # (total_do_disco). Sem ele: disco único cai no total do álbum;
        # multi-disco omite -- o total do álbum não é o do disco e
        # gravá-lo como TRACKTOTAL era o erro que esta fatia corrige.
        "TRACKTOTAL": (total_tracks if total_tracks is not None else total_do_disco(track, album)) or None
        if ligado("track_total")
        else None,
        "DISCNUMBER": (track.volume_number or None) if ligado("disc_number") else None,
        "DISCTOTAL": (total_discs or album.number_of_volumes or None) if ligado("disc_total") else None,
        # Só DATE, igual ao qobuz (YEAR junto duplicava o ano).
        "DATE": (album.release_date or None) if ligado("release_date") else None,
        "ISRC": (track.isrc or None) if ligado("isrc") else None,
        "BARCODE": (album.upc or None) if ligado("upc") else None,
        "GENRE": (", ".join(generos) or None) if ligado("genre") else None,
        "COPYRIGHT": (copyright_ or None) if ligado("copyright") else None,
        "LABEL": (album.label or None) if ligado("label") else None,
        "MEDIATYPE": ((album.type or "").strip().upper() or None) if ligado("media_type") else None,
        "RELEASETYPE": (release_type.lower() if release_type and release_type != "Desconhecido" else None)
        if ligado("release_type")
        else None,
        "BPM": track.bpm,
        "LYRICS": lyrics_synced or lyrics or None,
        # TTML embutido segue a matriz; campo só nas separadas.
        # Vazio nunca apaga o existente (preservação do núcleo).
        "LYRICS_TTML": lyrics_ttml or None,
        # Origem/idioma/bilinguismo da letra, como o núcleo grava no qobuz
        # (LYRICS_SOURCE/LANG/BILINGUAL; bilíngue sempre 1/0 quando há
        # letra com fonte conhecida, idioma só quando conhecido).
        "LYRICS_SOURCE": lyrics_source if tem_letra else None,
        # Sincronizada sem idioma conhecido grava "unknown", como o
        # núcleo faz com Musixmatch/LRCLIB no qobuz; plana só com idioma.
        "LYRICS_LANG": (
            (idioma or "unknown") if lyrics_synced and lyrics_source else (idioma if tem_letra else None)
        ),
        "LYRICS_BILINGUAL": (("1" if lyrics_bilingual else "0") if tem_letra and lyrics_source else None),
        "REPLAYGAIN_TRACK_GAIN": _db(tg) if ligado("replaygain") else None,
        "REPLAYGAIN_TRACK_PEAK": _peak(tp) if ligado("replaygain") else None,
        "REPLAYGAIN_ALBUM_GAIN": _db(stream.album_replay_gain if stream else None)
        if ligado("replaygain")
        else None,
        "REPLAYGAIN_ALBUM_PEAK": _peak(stream.album_peak if stream else None)
        if ligado("replaygain")
        else None,
        "TIDALTRACKID": track.id or None,
        "TIDALALBUMID": album.id or None,
        "ITUNESADVISORY": ("1" if track.explicit else None) if ligado("explicit") else None,
        # EXPLICIT/RATING: ícone nativo 🅴 em players FLAC, igual ao qobuz.
        "EXPLICIT": ("1" if track.explicit else None) if ligado("explicit") else None,
        "RATING": ("Explicit" if track.explicit else None) if ligado("explicit") else None,
        "COMPILATION": "1" if _eh_coletanea(album, release_type) else None,
        # Só com capa embutida nesta gravação: sem capa nova, a origem da
        # capa existente (preservada) não é alegada nem apagada.
        COVER_SOURCE_TAG: (cover_source or COVER_SOURCE_TIDAL) if cover else None,
        "COMMENT": comentario_tecnico(
            track,
            album,
            stream,
            bit_depth=bit_depth,
            sample_rate=sample_rate,
            cover=cover,
            cover_size=cover_size,
            cover_source=cover_source,
            lyrics=lyrics,
            lyrics_synced=lyrics_synced,
            lyrics_source=lyrics_source,
            lyrics_language=lyrics_language,
            lyrics_bilingual=lyrics_bilingual,
            lyrics_auto_translation=lyrics_auto_translation,
            lyrics_campo_traducao=lyrics_campo_traducao if lyrics_texto_traducao else "",
            lyrics_ttml_embutido=bool(lyrics_ttml),
            lyrics_ttml_arquivo=lyrics_ttml_arquivo,
            qualidade_real=qualidade_real,
        )
        if incluir_comentario and stream is not None
        else None,
    }
    if lyrics_campo_traducao and lyrics_texto_traducao:
        tags[lyrics_campo_traducao] = lyrics_texto_traducao
    if cover:
        # Origem da capa em tag própria, igual ao qobuz (COVER_SOURCE).
        tags[COVER_SOURCE_TAG] = cover_source or COVER_SOURCE_TIDAL
    if musicbrainz_ids:
        if musicbrainz_ids.get("track"):
            tags["MUSICBRAINZ_TRACKID"] = str(musicbrainz_ids["track"])
        if musicbrainz_ids.get("album"):
            tags["MUSICBRAINZ_ALBUMID"] = str(musicbrainz_ids["album"])
        artistas = [str(a) for a in musicbrainz_ids.get("artists") or [] if a]
        if artistas:
            tags["MUSICBRAINZ_ARTISTID"] = artistas if len(artistas) > 1 else artistas[0]
    resultado: dict[str, Any] = {}
    for chave, valor in tags.items():
        if valor in (None, "", 0):
            continue
        resultado[chave] = [str(v) for v in valor] if isinstance(valor, (list, tuple)) else str(valor)
    # --multi-tags: artistas estruturados viram valores múltiplos no
    # próprio campo (lista exata do modelo, sem quebrar nome com
    # vírgula), inclusive os *SORT, igual ao qobuz; campo com um artista
    # só continua texto único.
    if getattr(settings, "multi_value_tags", False):
        nomes_faixa = _nomes_faixa(track)
        if len(nomes_faixa) > 1 and "ARTIST" in resultado:
            resultado["ARTIST"] = nomes_faixa
            if "ARTISTSORT" in resultado:
                resultado["ARTISTSORT"] = [make_sort_name(n) for n in nomes_faixa]
        nomes_album = _nomes_album(album)
        if len(nomes_album) > 1 and "ALBUMARTIST" in resultado:
            resultado["ALBUMARTIST"] = nomes_album
            if "ALBUMARTISTSORT" in resultado:
                resultado["ALBUMARTISTSORT"] = [make_sort_name(n) for n in nomes_album]
        if len(generos) > 1 and "GENRE" in resultado:
            resultado["GENRE"] = generos
    return resultado


def vocabulario_tidal():
    """Vocabulário do Tidal para o núcleo de tags (IDs e links do COMMENT).

    As linhas de link (``Faixa Tidal: https://...``) são montadas pelo
    download no COMMENT técnico (``comentario_tecnico``) e o núcleo deriva
    delas as link tags (``TIDAL_TRACK_URL`` etc.) já na gravação; o comando
    retroativo ``tags`` faz o mesmo a partir de um COMMENT existente, sem
    tocar nas tags de link de outro serviço (ex.: ``QOBUZ_APP_TRACK_URL``),
    que o núcleo preserva como vocabulário alheio.
    """
    from ultra_core.tags import VocabularioServico  # noqa: PLC0415

    return VocabularioServico(
        nome_fonte="Tidal",
        chave_id_faixa="TIDALTRACKID",
        chave_id_album="TIDALALBUMID",
        links=(
            ("Faixa Tidal:", "TIDAL_TRACK_URL", "Tidal (faixa)"),
            ("Álbum Tidal:", "TIDAL_ALBUM_URL", "Tidal (álbum)"),
            ("Artista Tidal:", "TIDAL_ARTIST_URL", "Tidal (artista)"),
            # Links Apple Music (lote 5), mesmas tags do qobuz.
            ("Faixa Apple Music:", "APPLE_MUSIC_TRACK_URL", "Apple Music (faixa)"),
            ("Álbum Apple Music:", "APPLE_MUSIC_ALBUM_URL", "Apple Music (álbum)"),
        ),
    )


def _opcoes_download(tags: dict[str, Any], settings: Any = None):
    """Opções de gravação do download (ver topo): preservação igual ao qobuz.

    Com DATE no dicionário, um YEAR antigo do arquivo sai (o download não
    grava mais YEAR junto de DATE); sem DATE, o YEAR existente é preservado
    como qualquer outra tag desconhecida -- apagar seria perder o ano.
    ``--no-link-tags`` desliga a derivação das TIDAL_*_URL do COMMENT e
    remove as que já estavam no arquivo; ``--no-album-url-tag`` remove só
    a do álbum (``remover_chaves`` também bloqueia a derivação dela no
    núcleo). Toggle ``no_*_tag`` ligado remove o campo do arquivo
    existente, não só omite do dicionário (``campos_desligados``).
    """
    from ultra_core.tags import NOMES_COM_VIRGULA_PADRAO, OpcoesTags  # noqa: PLC0415

    from tidal_dl.configuracao.settings import nomes_com_virgula  # noqa: PLC0415

    remover = {"YEAR"} if tags.get("DATE") else set()
    # Explícito/coletânea que a API diz que NÃO é: a tag velha sai (o qobuz
    # grava "" nesses campos; aqui ausência no dicionário + remoção é o
    # mesmo recado, sem deixar EXPLICIT=1 de uma gravação anterior).
    # Campo factual ausente (BPM, ISRC, LABEL...) preserva o existente.
    remover |= {chave for chave in CAMPOS_BOOLEANOS if chave not in tags}
    remover |= campos_desligados(settings)
    return OpcoesTags(
        preservar_desconhecidas=True,
        multi_value_fields=frozenset(),
        # Lista embutida do núcleo + artists_with_comma do config.ini,
        # como o _nomes_protegidos do qobuz.
        nomes_com_virgula=frozenset(NOMES_COM_VIRGULA_PADRAO) | frozenset(nomes_com_virgula(settings)),
        remover_chaves=frozenset(remover),
        aplicar_link_tags=not getattr(settings, "no_link_tags", False),
        **kwargs_letra_opcoes(OpcoesTags, settings),
    )


def capas_embutidas(path: str) -> list[bytes]:
    """Bytes de TODAS as capas embutidas (FLAC/MP3/M4A); [] se nenhuma.

    O ``ler_capa`` do núcleo devolve só a primeira; a comparação de capas
    do retroativo (``tags --covers-only``) e o relatório precisam de
    todas, como o ``should_replace_embedded_cover`` do qobuz. Erro de
    leitura devolve [] (quem chama decide se isso é "sem capa").
    """
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".flac":
            from mutagen.flac import FLAC  # noqa: PLC0415

            return [bytes(pic.data) for pic in FLAC(path).pictures if pic.data]
        if ext == ".mp3":
            import mutagen.id3 as id3  # noqa: PLC0415

            try:
                tags = id3.ID3(path)
            except id3.ID3NoHeaderError:
                return []
            return [bytes(frame.data) for frame in tags.getall("APIC") if getattr(frame, "data", None)]
        if ext in (".m4a", ".mp4"):
            from mutagen.mp4 import MP4  # noqa: PLC0415

            audio = MP4(path)
            return [bytes(capa) for capa in (audio.get("covr") or []) if capa]
    except Exception:
        logger.debug("Não foi possível ler as capas de %s", path, exc_info=True)
    return []


def _tags_com_comentario_mesclado(
    path: str, tags: dict[str, Any], existente: list | None = None
) -> dict[str, Any]:
    """Dicionário com o COMMENT novo mesclado slot a slot sobre o do arquivo.

    Re-download sobre arquivo existente (paridade com o qobuz): slot sem
    valor novo nesta execução -- capa (06), letra (07), links Apple
    (05), nota (08) -- fica no endereço dele, em vez de o COMMENT novo
    substituir o antigo inteiro e as linhas sumirem mesmo com
    capa/letra no arquivo. Valor novo troca só o slot dele; vazio nunca
    apaga. Sem COMMENT novo no dicionário (``--tag-only``), nada muda:
    o existente é preservado como está pelo núcleo (só o ``tags``
    retroativo força a ordem canônica). Arquivo novo/ilegível: vale o
    COMMENT montado, sem inventar preservação.
    """
    novo = tags.get("COMMENT")
    if not novo:
        return tags
    if existente is None:
        try:
            from ultra_core.tags import ler_tags  # noqa: PLC0415

            existente = ler_tags(path, vocabulario_tidal()).get("COMMENT") or []
        except Exception:
            logger.debug("Sem COMMENT existente legível em %s", path, exc_info=True)
            return tags
    if not any(str(valor).strip() for valor in existente):
        return tags
    from tidal_dl.tags.comentario import mesclar_comentario  # noqa: PLC0415

    mesclado = dict(tags)
    mesclado["COMMENT"] = mesclar_comentario(existente, novo, servico="Tidal")
    return mesclado


def tag_flac(
    path: str,
    tags: dict[str, Any],
    cover: Optional[bytes] = None,
    settings: Any = None,
    comentario_existente: list | None = None,
) -> None:
    # Preservação (igual ao qobuz): sem capa nova, a embutida existente
    # fica; sem capa/letra/Apple novos, os slots do COMMENT existente
    # ficam nos endereços deles (re-download não apaga linha).
    _gravar_download(path, tags, cover, settings, comentario_existente)
    from tidal_dl.tags.comentario import restaurar_excedentes

    restaurar_excedentes(path, tags.get("COMMENT"), remover_link_tags=campos_desligados(settings))


def tag_m4a(
    path: str,
    tags: dict[str, Any],
    cover: Optional[bytes] = None,
    settings: Any = None,
    comentario_existente: list | None = None,
) -> None:
    # Disco ausente NÃO é inventado (padrão único com o qobuz): sem
    # DISCNUMBER/DISCTOTAL no dicionário, o M4A fica sem o átomo de disco,
    # em vez de ganhar um (1, 1) que a API não informou. Com a preservação
    # igual ao qobuz, tag/capa existentes fora do dicionário sobrevivem;
    # COMMENT novo mescla por slot sobre o ©cmt existente (re-download
    # sem capa/letra/Apple novos preserva 05/06/07/08).
    _gravar_download(path, tags, cover, settings, comentario_existente)


def _gravar_download(
    path: str,
    tags: dict[str, Any],
    cover: Optional[bytes],
    settings: Any,
    comentario_existente: list | None,
) -> None:
    """Gravação do download/``--tag-only`` (FLAC/M4A) num lugar só.

    COMMENT mesclado por slot, TITLESORT/ALBUMSORT exatos do
    TITLE/ALBUM final (do dicionário ou, catálogo vazio, do arquivo),
    toggles removendo o campo e o sort junto, legado de ordenação
    limpo na mesma escrita.
    """
    tags = _tags_com_comentario_mesclado(path, tags, comentario_existente)
    remover = campos_desligados(settings)
    fontes: dict[str, str] = {}
    if any(
        campo not in tags and fonte_campo not in tags and campo not in remover
        for campo, fonte_campo in _FONTE_ORDENACAO.items()
    ):
        fontes, _representacoes = estado_ordenacao(path)
    tags = completar_sort_fonte_local(tags, fontes, remover)
    gravar_tags_com_ordenacao(
        path, tags, capa=cover, opcoes=_opcoes_download(tags, settings), vocabulario=vocabulario_tidal()
    )
    # UNSYNCED plano existente sai com substituta sincronizada segura;
    # campo duplicado antigo só sai com --force (layout juntas).
    try:
        from tidal_dl.letras.layout import (
            aplicar_layout_arquivo,
            resolver_layout,
            tem_sincronia,
        )

        principal = tags.get("LYRICS")
        principal_texto = principal[0] if isinstance(principal, (list, tuple)) and principal else principal
        aplicar_layout_arquivo(
            path,
            resolver_layout(settings),
            forcar=bool(getattr(settings, "force_download", False)),
            word_sync=bool(getattr(settings, "lyrics_word_sync", False)),
            remover_unsynced_com_substituta=bool(principal_texto and tem_sincronia(principal_texto)),
        )
    except Exception:
        logger.debug("Layout/UNSYNCED não aplicado em %s", path, exc_info=True)
    from tidal_dl.tags.comentario import restaurar_excedentes

    restaurar_excedentes(path, tags.get("COMMENT"), remover_link_tags=remover)


def tag_file(
    path: str,
    tags: dict[str, Any],
    cover: Optional[bytes] = None,
    settings: Any = None,
    comentario_existente: list | None = None,
) -> None:
    """Grava tags conforme a extensão. Levanta em erro (quem chama decide).

    Só FLAC/M4A (e ``.mp4`` de áudio), como sempre: MP3 não é formato de
    download do Tidal aqui -- quem retagueia MP3 é o comando ``tags``,
    direto pelo núcleo.
    """
    ext = os.path.splitext(path)[1].lower()
    if ext == ".flac":
        tag_flac(path, tags, cover, settings=settings, comentario_existente=comentario_existente)
    elif ext in (".m4a", ".mp4"):
        tag_m4a(path, tags, cover, settings=settings, comentario_existente=comentario_existente)
    else:
        raise ValueError(f"extensão sem suporte a tags: {ext}")


def tag_video_file(
    path: str, video: Video, *, album: Optional[Album] = None, cover: Optional[bytes] = None
) -> None:
    """Preenche metadados básicos do vídeo no contêiner MP4.

    MPEG-TS não possui um padrão de tags equivalente; nesse caso o downloader
    mantém o arquivo e grava um sidecar JSON. MP4 recebe tags nativas que
    players de iOS, macOS e bibliotecas de mídia reconhecem.

    Fica LOCAL de propósito (não delega ao ``ultra_core.tags``): é contêiner
    de VÍDEO, não faixa de áudio -- só preenche título/artista/álbum/capa e
    o ``TIDALVIDEOID``, sem apagar átomo nenhum do contêiner e sem a
    semântica de faixa (número/total, link tags) do núcleo. Se um dia o
    núcleo ganhar um modo vídeo, esta função é o ponto de troca.
    """
    from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm  # noqa: PLC0415

    audio = MP4(path)
    titulo_video = titulo_versao_canonico(video.title, video.version, bool(video.explicit))
    audio["\xa9nam"] = [titulo_video]
    # Ordenação exata também no vídeo: sonm/soal cópia de ©nam/©alb,
    # sem código que o player leia como artigo; legado freeform dos
    # campos gravados sai na mesma escrita.
    audio["sonm"] = [titulo_video]
    audio["\xa9ART"] = [video.artist_names]
    if album:
        album_titulo_video = titulo_versao_canonico(album.title, album.version, False)
        audio["\xa9alb"] = [album_titulo_video]
        if album_titulo_video:
            audio["soal"] = [album_titulo_video]
        audio["aART"] = [album.album_artist]
        if album.release_date:
            audio["\xa9day"] = [album.release_date]
        if album.copyright and album.copyright.strip().lower() != "n/a":
            audio["cprt"] = [album.copyright]

        # Sem ©gen: o modelo não captura gênero (ver build_tags).
    audio["----:com.apple.iTunes:TIDALVIDEOID"] = [MP4FreeForm(str(video.id).encode("utf-8"))]
    # Advisory do vídeo reconciliado: explícito 1, limpo 0 (rtng
    # velho 1 não sobrevive a um retag de vídeo limpo).
    audio["rtng"] = [1 if video.explicit else 0]
    if cover:
        fmt = MP4Cover.FORMAT_PNG if image_mime(cover) == "image/png" else MP4Cover.FORMAT_JPEG
        audio["covr"] = [MP4Cover(cover, imageformat=fmt)]
    if audio.tags:
        gravados = {"TITLESORT"} | ({"ALBUMSORT"} if album and album.title else set())
        for chave in list(audio.tags.keys()):
            if str(chave).startswith("----:") and str(chave).rsplit(":", 1)[-1].upper() in gravados:
                del audio.tags[chave]
    audio.save()
