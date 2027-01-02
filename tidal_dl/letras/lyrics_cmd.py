"""Comando de letras retroativas para uma biblioteca já baixada.

Equivalente ao ``lyrics`` do qobuz-dl-ultra, com o vocabulário do Tidal:
varre FLAC/M4A/MP3, lê artista/álbum/faixa/ISRC e o ``TIDALTRACKID`` dos
metadados locais e busca a letra na mesma cascata do download -- a letra
do próprio Tidal primeiro (quando há ID gravado e login), depois a
cascata do ultra-core respeitando ``lyrics_providers``/tradução do
config.ini (ou ``--provedor``) e o ``--proxy``. As demais chaves de
letra do config valem como no download: ``lyrics_fallback = false``
limita a busca à letra do próprio Tidal, ``only_synced_lyrics``
(sempre ``true``; ``false`` antigo normalizado) descarta a
letra plana e o TTML sem tempos, e ``lyrics_format``/``lyrics_location``
(lrc|ttml|ambos x embutida|arquivo|ambos; padrão lrc+embutida,
``lyrics_ttml`` legado migra p/ ambos/ambos) mandam nos destinos. Letra já sincronizada é preservada sem ``--force``; letra
existente SEM sincronia é candidata a upgrade: a sincronizada do
provedor a substitui sem ``--force`` (igual ao qobuz), e se nenhum
provedor achar sincronizada ela fica como está -- nunca apaga nem
rebaixa letra boa (bilíngue humana só sai por bilíngue). Salvaguardas iguais às do qobuz: ``--dry-run``,
``--max-workers`` (máximo efetivo 3), ``--resume``/``--incremental`` e
undo (``--undo``/``--undo-list``/``--no-undo``/``--undo-force``, cobrindo
letra embutida e ``.lrc``/``.ttml``; ver ``retro_journal``). Sem login, a cascata
roda sem o provedor Tidal, como antes. Letra bilíngue com ``tradução
automática`` no COMMENT (Google Tradutor web não oficial, opt-in via
``lyrics_auto_translation``/``--lyrics-auto-translation``) não conta como
tradução humana: sem ``--force`` ela é candidata a upgrade e só é trocada
por bilíngue humana -- resultado vazio, sem tradução ou automático de novo
mantém o arquivo como está (nunca rebaixa, nunca apaga valor com vazio).

``--refazer-pausas`` espelha o modo homônimo do qobuz: só olha arquivos
cuja letra embutida já tem ``♪ ♪ ♪`` e só regrava os em que as pausas
mudam pela regra atual; não insere nem troca nenhuma outra letra e não
usa o progresso do ``lyrics`` normal. Adaptação ao dado do Tidal: lá a
letra do serviço traz linhas vazias de pausa com o fim do verso
conhecido; aqui a letra sincronizada do Tidal é LRC (sem fim de verso),
então o marcador explícito é a linha vazia/``♪`` do LRC e a pausa é
medida dele até o próximo verso (símbolo só com 3 s ou mais). Só
letras de fonte Tidal (ou sem fonte registrada) são refeitas, pelo
``TIDALTRACKID`` gravado; Letra bilíngue não é tocada (a consulta ao
Tidal não entrega tradução -- quem decide é o ``lyrics`` normal).
"""

from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from tidal_dl import ui
from tidal_dl.auxiliares import executores
from tidal_dl.auxiliares.marcador_explicito import titulo_com_marcador
from tidal_dl.letras import lyrics

AUDIO_EXTENSIONS = {".flac", ".m4a", ".mp3", ".mp4"}

# Teto total por faixa (igual ao qobuz): vale p/ a busca; depois que a
# gravação começa, ela e o registro p/ --undo terminam sem cancelamento.
_TIMEOUT_FAIXA_S = 300.0


@dataclass
class AudioInfo:
    path: str
    artist: str = ""
    title: str = ""
    album: str = ""
    has_lyrics: bool = False
    track_id: Optional[int] = None
    isrc: str = ""
    # Letra embutida e sua origem (p/ o --refazer-pausas decidir sem rede).
    lyrics_text: str = ""
    lyrics_source: str = ""
    lyrics_lang: str = ""
    lyrics_bilingual: bool = False
    comment: str = ""  # COMMENT gravado (marca de tradução automática)
    ttml_text: str = ""  # LYRICS_TTML embutido
    campo_traducao: str = ""  # LYRICS-<LANG> existente
    texto_traducao: str = ""
    duration: float = 0.0  # duração real do arquivo (valida candidata)
    album_artist: str = ""  # ALBUMARTIST (painel ÁLBUM)
    upc: str = ""  # UPC/BARCODE do álbum (valida a letra certa)
    explicit: bool = False  # ITUNESADVISORY/EXPLICIT/RATING (🅴 no nome)
    uslt_quadros: int = 0  # MP3: quadros USLT principais (outros idiomas)
    aberto: Any = field(default=None, repr=False, compare=False)  # sessão do parse


def _value(tags: Any, *keys: str) -> str:
    for key in keys:
        try:
            value = tags.get(key)
        except AttributeError:
            value = None
        if isinstance(value, (list, tuple)):
            value = value[0] if value else ""
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def read_audio_info(path: str) -> AudioInfo:
    """Lê tags sem alterar o arquivo, num parse só (sessão local).

    A sessão fica em ``info.aberto`` p/ snapshot/gravação/estado
    depois reusarem o mesmo objeto mutagen em vez de reabrir o
    arquivo 3-4 vezes por faixa.
    """
    from tidal_dl.tags.sessao import abrir_audio  # noqa: PLC0415
    from tidal_dl.tags.tags_cmd import extrair_ids  # noqa: PLC0415

    try:
        aberto = abrir_audio(path)
    except Exception:
        # Arquivo ilegível/extensão estranha: info vazia, como antes
        # (mutagen File devolvia None) -- o bloco da faixa reporta.
        return AudioInfo(path)
    tags = aberto.tags
    existing = _value(tags, "LYRICS") or _value(tags, "UNSYNCEDLYRICS")
    campo_traducao = ""
    texto_traducao = ""
    try:
        chaves = list(tags.keys()) if hasattr(tags, "keys") else []
    except Exception:
        chaves = []
    for chave in chaves:
        nome = str(chave).strip().upper()
        if nome.startswith("LYRICS-") and nome != "LYRICS-TTML":
            valor = _value(tags, str(chave))
            if valor:
                campo_traducao, texto_traducao = nome, valor
                break
    track_id, _album_id = extrair_ids(tags)
    uslt_quadros = 0
    if path.lower().endswith(".mp3"):
        # Vários USLT = versões em outros idiomas: a leitura normalizada
        # só guarda a última, então a contagem protege as demais.
        try:
            quadros = aberto.audio.tags.getall("USLT")
            uslt_quadros = sum(1 for q in quadros if str(q.desc or "") != "UNSYNCEDLYRICS")
        except Exception:
            uslt_quadros = 0
    return AudioInfo(
        path,
        _value(tags, "ARTIST"),
        _value(tags, "TITLE"),
        _value(tags, "ALBUM"),
        bool(existing or _value(tags, "LYRICS_TTML")),
        track_id,
        _value(tags, "ISRC"),
        lyrics_text=str(existing or ""),
        lyrics_source=_value(tags, "LYRICS_SOURCE") or aberto.letra_fonte_uslt,
        lyrics_lang=_value(tags, "LYRICS_LANG"),
        lyrics_bilingual=_value(tags, "LYRICS_BILINGUAL") in ("1", "true", "True"),
        comment=_value(tags, "COMMENT"),
        ttml_text=_value(tags, "LYRICS_TTML"),
        campo_traducao=campo_traducao,
        texto_traducao=texto_traducao,
        duration=float(getattr(getattr(aberto, "qualidade", None), "duracao_s", 0) or 0),
        album_artist=_value(tags, "ALBUMARTIST", "ALBUM ARTIST"),
        upc=_value(tags, "UPC", "BARCODE"),
        explicit=(
            _value(tags, "ITUNESADVISORY", "EXPLICIT", "RATING").strip().lower()
            in ("1", "true", "explicit", "yes")
        ),
        uslt_quadros=uslt_quadros,
        aberto=aberto,
    )


def _plano_escrita_letra(
    existente_principal: str,
    existentes_campos: dict,
    synced: str,
    campo_traducao: str,
    texto_traducao: str,
    *,
    layout: str,
    forcar: bool,
    gravar_principal: bool,
    language: str = "",
    bilingual: bool = False,
    word_sync: bool = False,
) -> dict:
    """Plano de gravação pelo layout, sem tocar no disco.

    Juntas grava só a principal intercalada (campo duplicado antigo só
    sai com ``forcar``); separadas grava original + campo. Sem synced
    novo, ``forcar`` migra o existente com prova exata. UNSYNCED plano
    sai só com principal sincronizada final segura.
    """
    from types import SimpleNamespace

    from tidal_dl.letras.layout import (
        SEPARADAS,
        _plano_migracao,
        aplicar_layout_resultado,
        campo_e_duplicata_exata,
        tem_sincronia,
    )

    plano: dict[str, Any] = {
        "principal": None,
        "campo": "",
        "valores_campo": [],
        "remover_campos": {},
        "remover_unsynced": False,
    }
    if gravar_principal and synced:
        resultado = SimpleNamespace(
            lrc=synced,
            plain="",
            campo_traducao=campo_traducao,
            texto_traducao=texto_traducao,
            bilingual=bilingual,
            language=language,
        )
        aplicar_layout_resultado(resultado, layout)
        plano["principal"] = resultado.lrc
        if resultado.campo_traducao and resultado.texto_traducao:
            nome = str(resultado.campo_traducao).upper()
            # Multivalor alternativo do mesmo campo fica; a tradução
            # nova entra sem duplicar valor igual.
            valores = [v for v in existentes_campos.get(nome, []) if v != resultado.texto_traducao]
            plano["campo"] = nome
            plano["valores_campo"] = valores + [resultado.texto_traducao]
        if forcar and layout != SEPARADAS:
            for nome, valores in existentes_campos.items():
                duplicados = [
                    v for v in valores if campo_e_duplicata_exata(resultado.lrc, v, word_sync=word_sync)
                ]
                if duplicados:
                    plano["remover_campos"][nome] = duplicados
        # Lista final do campo exclui duplicatas removidas (alternativa
        # em 1º + duplicata em 2º não repõe a duplicata).
        if plano["campo"] in plano["remover_campos"]:
            removidos = plano["remover_campos"][plano["campo"]]
            plano["valores_campo"] = [v for v in plano["valores_campo"] if v not in removidos]
        plano["principal_final"] = resultado.lrc
        plano["remover_unsynced"] = tem_sincronia(resultado.lrc)
        return plano
    if campo_traducao and texto_traducao and layout == SEPARADAS:
        nome = str(campo_traducao).upper()
        valores = [v for v in existentes_campos.get(nome, []) if v != texto_traducao]
        plano["campo"] = nome
        plano["valores_campo"] = valores + [texto_traducao]
    if forcar and existente_principal and tem_sincronia(existente_principal):
        from tidal_dl.letras.layout import _campo_novo_de_idioma

        nova_principal, finais = _plano_migracao(
            existente_principal,
            existentes_campos,
            layout,
            word_sync=word_sync,
            campo_novo=_campo_novo_de_idioma(language, bilingual),
        )
        if nova_principal and gravar_principal:
            plano["principal"] = nova_principal
        # Migração é inseparável: sem gravar a principal nova (ex.:
        # --lyrics-format ttml), remover o campo apagaria a tradução
        # que só existe nele. Duplicata exata (principal inalterada)
        # pode sair; o resto fica como está.
        if nova_principal and nova_principal != existente_principal and not gravar_principal:
            finais = {}
        for nome, valores in finais.items():
            antigos = existentes_campos.get(nome, [])
            if valores != antigos:
                if valores and not plano["campo"]:
                    plano["campo"] = nome
                    plano["valores_campo"] = valores
                removidos = [v for v in antigos if v not in valores]
                if removidos:
                    plano["remover_campos"][nome] = removidos
        plano["principal_final"] = plano["principal"] or existente_principal
        plano["remover_unsynced"] = True
    return plano


def write_lyrics(
    path: str,
    plain: str,
    synced: str,
    source: str = "",
    language: str = "unknown",
    bilingual: bool = False,
    traducao_automatica: bool = False,
    audio: Any = None,
    ttml: str = "",
    campo_traducao: str = "",
    texto_traducao: str = "",
    ttml_arquivo: bool = False,
    gravar_principal: bool = True,
    layout: str = "juntas",
    forcar: bool = False,
    word_sync: bool = False,
) -> None:
    """Atualiza os campos de letra e preserva os demais metadados.

    Além do texto: ``LYRICS_SOURCE``/``LYRICS_LANG``/``LYRICS_BILINGUAL``
    e a linha "Letra: ..." do COMMENT (com idioma), como o núcleo grava
    no qobuz-dl-ultra -- trocada no slot 07 do endereço fixo
    (``tidal_dl.tags.comentario``), sem descer para o fim: capa/links
    ficam nos slots deles e a nota do usuário continua na categoria
    08. Sem COMMENT antigo, nasce o fragmento só com a letra, que o
    próximo caminho completo preenche no lugar certo. Sincronizada sem idioma conhecido grava
    ``LYRICS_LANG=unknown`` (candidatas Musixmatch/LRCLIB de lá); plana
    só grava idioma quando conhecido. No MP3, a fonte é a descrição do
    frame USLT e o idioma dele é o ISO 639-2 do núcleo (``uslt_lang``).
    ``UNSYNCEDLYRICS`` novo não é gravado; o plano existente só sai com
    principal sincronizada segura. Layout juntas (padrão) grava só a
    principal bilíngue, sem campo duplicado; separadas grava original
    + ``LYRICS-<LANG>`` (opt-in: player comum não lê o campo).
    """
    from tidal_dl.tags.comentario import atualizar_comentario  # noqa: PLC0415

    idioma = str(language or "").strip()
    idioma_conhecido = idioma if idioma.lower() != "unknown" else ""
    lang_tag = (idioma or "unknown") if (synced or ttml) and source else idioma_conhecido
    linha = (
        lyrics.linha_comentario_letra(
            source,
            synced=bool(synced or ttml),
            language=language,
            bilingual=bilingual,
            traducao_automatica=traducao_automatica,
            campo_traducao=campo_traducao if texto_traducao and layout == "separadas" else "",
            ttml_embutido=bool(ttml),
            ttml_arquivo=ttml_arquivo,
        )
        if source and (synced or plain or ttml or ttml_arquivo)
        else ""
    )
    suffix = os.path.splitext(path)[1].lower()
    if suffix == ".flac":
        from mutagen.flac import FLAC  # noqa: PLC0415

        audio = audio if audio is not None else FLAC(path)
        existentes_campos = {
            str(chave).upper(): [str(v) for v in valores if str(v).strip()]
            for chave, valores in (audio.tags or {}).items()
            if str(chave).upper().startswith("LYRICS-") and str(chave).upper() != "LYRICS-TTML"
        }
        plano = _plano_escrita_letra(
            _value(audio.tags or {}, "LYRICS"),
            existentes_campos,
            synced,
            campo_traducao,
            texto_traducao,
            layout=layout,
            forcar=forcar,
            gravar_principal=gravar_principal,
            language=language,
            bilingual=bilingual,
            word_sync=word_sync,
        )
        if plano["principal"]:
            audio["LYRICS"] = [plano["principal"]]
        elif gravar_principal and plain and not synced:
            audio["LYRICS"] = [plain]
        if plano["remover_unsynced"]:
            from tidal_dl.letras.layout import _unsynced_sai

            ficam = _unsynced_sai(
                plano.get("principal_final") or "",
                [str(v) for v in audio.get("UNSYNCEDLYRICS", [])],
            )
            if ficam:
                audio["UNSYNCEDLYRICS"] = ficam
            elif "UNSYNCEDLYRICS" in audio:
                del audio["UNSYNCEDLYRICS"]
        if ttml:
            audio["LYRICS_TTML"] = [ttml]
        for nome, removidos in plano["remover_campos"].items():
            restantes = [v for v in audio.get(nome, []) if str(v) not in removidos]
            if restantes:
                audio[nome] = restantes
            elif nome in audio:
                del audio[nome]
        if plano["campo"] and plano["valores_campo"]:
            audio[plano["campo"]] = plano["valores_campo"]
        if source:
            audio["LYRICS_SOURCE"] = [source]
            audio["LYRICS_BILINGUAL"] = ["1" if bilingual else "0"]
            if lang_tag:
                audio["LYRICS_LANG"] = [lang_tag]
            if linha:
                audio["COMMENT"] = [atualizar_comentario(audio.get("COMMENT"), servico="Tidal", letra=linha)]
        audio.save()
        return
    if suffix in (".m4a", ".mp4"):
        from mutagen.mp4 import MP4, MP4FreeForm  # noqa: PLC0415

        audio = audio if audio is not None else MP4(path)
        existentes_campos = {}
        for atomo, valores in list((audio.tags or {}).items()):
            if atomo.startswith("----:"):
                nome = atomo.rsplit(":", 1)[-1].upper()
                if nome.startswith("LYRICS-") and nome != "LYRICS-TTML":
                    existentes_campos[nome] = [
                        bytes(v).decode("utf-8", "replace") for v in valores if bytes(v).strip()
                    ]
        principal_atual = next((str(v) for v in (audio.tags or {}).get("\xa9lyr", []) if str(v).strip()), "")
        plano = _plano_escrita_letra(
            principal_atual,
            existentes_campos,
            synced,
            campo_traducao,
            texto_traducao,
            layout=layout,
            forcar=forcar,
            gravar_principal=gravar_principal,
            language=language,
            bilingual=bilingual,
            word_sync=word_sync,
        )
        if plano["principal"]:
            audio["\xa9lyr"] = [plano["principal"]]
        elif gravar_principal and plain and not synced:
            audio["\xa9lyr"] = [plain]
        if plano["remover_unsynced"]:
            atomo_unsynced = "----:com.apple.iTunes:UNSYNCEDLYRICS"
            from tidal_dl.letras.layout import _unsynced_sai

            atuais = list((audio.tags or {}).get(atomo_unsynced, []))
            textos_ficam = _unsynced_sai(
                plano.get("principal_final") or "",
                [bytes(v).decode("utf-8", "replace") for v in atuais],
            )
            ficam = [v for v in atuais if bytes(v).decode("utf-8", "replace") in textos_ficam]
            if ficam:
                audio[atomo_unsynced] = ficam
            elif atomo_unsynced in audio:
                del audio[atomo_unsynced]
        if ttml:
            audio["----:com.apple.iTunes:LYRICS_TTML"] = [MP4FreeForm(ttml.encode("utf-8"))]
        for nome, removidos in plano["remover_campos"].items():
            atomo = f"----:com.apple.iTunes:{nome}"
            restantes = [
                v
                for v in (audio.tags or {}).get(atomo, [])
                if bytes(v).decode("utf-8", "replace") not in removidos
            ]
            if restantes:
                audio[atomo] = restantes
            elif atomo in audio:
                del audio[atomo]
        if plano["campo"] and plano["valores_campo"]:
            audio[f"----:com.apple.iTunes:{plano['campo']}"] = [
                MP4FreeForm(v.encode("utf-8")) for v in plano["valores_campo"]
            ]
        if source:
            audio["----:com.apple.iTunes:LYRICS_SOURCE"] = [MP4FreeForm(source.encode("utf-8"))]
            audio["----:com.apple.iTunes:LYRICS_BILINGUAL"] = [MP4FreeForm(b"1" if bilingual else b"0")]
            if lang_tag:
                audio["----:com.apple.iTunes:LYRICS_LANG"] = [MP4FreeForm(lang_tag.encode("utf-8"))]
            if linha:
                atual = audio.get("\xa9cmt") or []
                audio["\xa9cmt"] = [atualizar_comentario(list(atual), servico="Tidal", letra=linha)]
        audio.save()
        return
    if suffix == ".mp3":
        from mutagen.id3 import COMM, ID3, TXXX, USLT, ID3NoHeaderError  # noqa: PLC0415
        from ultra_core.letras.idiomas import uslt_lang  # noqa: PLC0415

        if audio is not None and getattr(audio, "tags", None) is not None:
            tags = audio.tags
        else:
            try:
                tags = ID3(path)
            except ID3NoHeaderError:
                tags = ID3()
            if audio is not None:
                audio.tags = tags
        existentes_campos = {}
        for quadro in tags.getall("TXXX"):
            nome = str(quadro.desc or "").upper()
            if nome.startswith("LYRICS-") and nome != "LYRICS-TTML":
                existentes_campos[nome] = [str(v) for v in quadro.text if str(v).strip()]
        principal_atual = next(
            (
                str(q.text)
                for q in tags.getall("USLT")
                if str(q.desc or "") != "UNSYNCEDLYRICS" and str(q.text).strip()
            ),
            "",
        )
        plano = _plano_escrita_letra(
            principal_atual,
            existentes_campos,
            synced,
            campo_traducao,
            texto_traducao,
            layout=layout,
            forcar=forcar,
            gravar_principal=gravar_principal,
            language=language,
            bilingual=bilingual,
            word_sync=word_sync,
        )
        texto_principal = plano["principal"] or (plain if gravar_principal and plain and not synced else "")
        if texto_principal:
            # Só o quadro principal é substituído (mesmo idioma ou
            # mesma fonte na descrição): USLT de outro idioma/fonte é
            # outra versão da letra e fica (devin #180).
            idioma_uslt = uslt_lang(language, bilingual)
            for quadro in list(tags.getall("USLT")):
                if str(quadro.desc or "") == "UNSYNCEDLYRICS":
                    continue
                mesmo_idioma = str(quadro.lang or "") == idioma_uslt
                mesma_fonte = bool(source) and str(quadro.desc or "") == source
                if mesmo_idioma or mesma_fonte:
                    tags.delall(f"USLT:{quadro.desc}:{quadro.lang}")
            tags.add(
                USLT(
                    encoding=3,
                    lang=idioma_uslt,
                    desc=source or "",
                    text=texto_principal,
                )
            )
        if plano["remover_unsynced"]:
            from tidal_dl.letras.layout import _unsynced_sai, unsynced_coberto

            for quadro in list(tags.getall("TXXX")):
                if str(quadro.desc or "").upper() == "UNSYNCEDLYRICS":
                    ficam = _unsynced_sai(plano.get("principal_final") or "", [str(v) for v in quadro.text])
                    tags.delall("TXXX:UNSYNCEDLYRICS")
                    if ficam:
                        tags.add(TXXX(encoding=3, desc="UNSYNCEDLYRICS", text=ficam))
            for quadro in list(tags.getall("USLT")):
                if str(quadro.desc or "") == "UNSYNCEDLYRICS" and unsynced_coberto(
                    plano.get("principal_final") or "", str(quadro.text)
                ):
                    tags.delall(f"USLT:{quadro.desc}:{quadro.lang}")
        if ttml:
            tags.delall("TXXX:LYRICS_TTML")
            tags.add(TXXX(encoding=3, desc="LYRICS_TTML", text=ttml))
        for nome, removidos in plano["remover_campos"].items():
            restantes = [
                str(v)
                for quadro in tags.getall("TXXX")
                if str(quadro.desc or "").upper() == nome
                for v in quadro.text
                if str(v) not in removidos
            ]
            tags.delall(f"TXXX:{nome}")
            if restantes:
                tags.add(TXXX(encoding=3, desc=nome, text=restantes))
        if plano["campo"] and plano["valores_campo"]:
            tags.delall(f"TXXX:{plano['campo']}")
            tags.add(TXXX(encoding=3, desc=plano["campo"], text=plano["valores_campo"]))
        if source:
            if lang_tag:
                tags.delall("TXXX:LYRICS_LANG")
                tags.add(TXXX(encoding=3, desc="LYRICS_LANG", text=lang_tag))
            tags.delall("TXXX:LYRICS_BILINGUAL")
            tags.add(
                TXXX(
                    encoding=3,
                    desc="LYRICS_BILINGUAL",
                    text="1" if bilingual else "0",
                )
            )
            if linha:
                comm = next(
                    (
                        f
                        for f in tags.getall("COMM")
                        if not str(f.desc or "").strip() and any(str(t).strip() for t in (f.text or []))
                    ),
                    None,
                )
                if comm is not None:
                    # Todos os valores do frame (undo pode restaurar
                    # links em valores separados): só o primeiro
                    # apagava os demais (devin PR #141 rodada 3).
                    comm.text = [
                        atualizar_comentario(
                            [str(t) for t in (comm.text or [])],
                            servico="Tidal",
                            letra=linha,
                        )
                    ]
                else:
                    tags.add(COMM(encoding=3, lang="eng", desc="", text=[linha]))
        tags.save(path)
        return
    raise ValueError(f"extensão sem suporte a letras: {suffix}")


def iter_audio_files(root: str):
    for folder, _dirs, names in os.walk(os.path.expanduser(root)):
        for name in sorted(names):
            if os.path.splitext(name)[1].lower() in AUDIO_EXTENSIONS:
                yield os.path.join(folder, name)


_LRC_LINHA = re.compile(r"^\[(\d{1,3}):(\d{2})(?:[.:](\d+))?\]\s*(.*)$")
_SIMBOLO_PAUSA = "♪ ♪ ♪"
_PAUSA_MINIMA_MS = 3000  # mesma regra do qobuz: só pausas de 3 s ou mais


def _tempo_ms(minutos: str, segundos: str, fracao: Any) -> int:
    ms = int(minutos) * 60000 + int(segundos) * 1000
    if fracao:
        ms += int(str(fracao).ljust(3, "0")[:3])
    return ms


def refazer_pausas_lrc(synced: str) -> str:
    """LRC do Tidal com as Pausas ♪ ♪ ♪ refeitas pela regra atual.

    Marcador explícito = linha LRC vazia ou só com o símbolo. O símbolo
    fica (no tempo do marcador) só quando o próximo verso começa 3 s ou
    mais depois dele; marcador de pausa curta sai. Linhas sem marca de
    tempo e versos passam intactos. Ver o topo do módulo p/ a adaptação
    (o LRC do Tidal não traz o fim do verso, como a API do Qobuz).
    """
    linhas: list[tuple[Any, ...]] = []
    for linha in str(synced or "").splitlines():
        achado = _LRC_LINHA.match(linha.strip())
        if not achado:
            if linha.strip():
                linhas.append((None, linha))
            continue
        tempo = _tempo_ms(achado.group(1), achado.group(2), achado.group(3))
        texto = achado.group(4).strip()
        linhas.append((tempo, texto, linha.strip()))
    saida: list[str] = []
    for indice, item in enumerate(linhas):
        if item[0] is None:
            saida.append(item[1])
            continue
        tempo, texto, original = item
        if texto and texto != _SIMBOLO_PAUSA:
            saida.append(original)
            continue
        proximo = next(
            (
                outro[0]
                for outro in linhas[indice + 1 :]
                if outro[0] is not None and outro[1] and outro[1] != _SIMBOLO_PAUSA
            ),
            None,
        )
        if proximo is not None and proximo - tempo >= _PAUSA_MINIMA_MS:
            marca = original.split("]", 1)[0] + "]"
            saida.append(f"{marca} {_SIMBOLO_PAUSA}")
    return "\n".join(saida)


def _settings_efetivo(args: Any, settings: Any) -> Any:
    """Settings do comando: config + flags, sem tocar o original.

    ``--provedor``, tradução automática, formato/local (e o legado
    ``--lyrics-ttml``) e word-sync vencem o config.ini. Valor inválido
    levanta erro claro antes de varrer/gravar.
    """
    provedores = getattr(args, "lyrics_providers", None)
    automatica = bool(getattr(args, "lyrics_auto_translation", False))
    sem_automatica = bool(getattr(args, "no_lyrics_auto_translation", False))
    so_sincronizada_flag = bool(getattr(args, "only_synced_lyrics", False))
    plana_flag = bool(getattr(args, "no_only_synced_lyrics", False))
    formato = getattr(args, "lyrics_format", None)
    local = getattr(args, "lyrics_location", None)
    layout_flag = getattr(args, "lyrics_translation_layout", None)
    separada_flag = bool(getattr(args, "lyrics_separate_translation", False))
    juntas_flag = bool(getattr(args, "no_lyrics_separate_translation", False))
    ttml_legado = bool(getattr(args, "lyrics_ttml", False))
    word_sync = bool(getattr(args, "lyrics_word_sync", False))
    if (
        not provedores
        and not automatica
        and not sem_automatica
        and not so_sincronizada_flag
        and not plana_flag
        and formato is None
        and local is None
        and layout_flag is None
        and not separada_flag
        and not juntas_flag
        and not ttml_legado
        and not word_sync
    ):
        return settings
    import copy  # noqa: PLC0415

    efetivo = copy.copy(settings) if settings is not None else None
    if efetivo is None:
        from tidal_dl.configuracao.settings import TidalDLSettings  # noqa: PLC0415

        efetivo = TidalDLSettings()
    if provedores:
        from tidal_dl.letras.lyrics import normalizar_provedores_tidal  # noqa: PLC0415

        efetivo.lyrics_providers = ",".join(normalizar_provedores_tidal(provedores))
    # Pares liga/desliga da sessão: a negativa vence se as duas
    # vierem juntas (mesmo desenho do apply_args/qobuz).
    if sem_automatica:
        efetivo.lyrics_auto_translation = False
    elif automatica:
        efetivo.lyrics_auto_translation = True
    # --no-only-synced-lyrics sem efeito: só sincronizada, sempre.
    efetivo.only_synced_lyrics = True
    if ttml_legado:
        efetivo.lyrics_ttml = True
        efetivo.lyrics_format = "ambos"
        efetivo.lyrics_location = "ambos"
    if formato is not None:
        efetivo.lyrics_format = str(formato)
    if local is not None:
        efetivo.lyrics_location = str(local)
    if word_sync:
        efetivo.lyrics_word_sync = True
    if layout_flag is not None:
        efetivo.lyrics_translation_layout = str(layout_flag)
    elif juntas_flag:
        efetivo.lyrics_translation_layout = "juntas"
    elif separada_flag:
        efetivo.lyrics_translation_layout = "separadas"
    if layout_flag is not None or separada_flag or juntas_flag:
        resolver = getattr(efetivo, "_resolver_layout_traducao", None)
        if callable(resolver):
            resolver()
        else:
            from tidal_dl.letras.layout import resolver_layout

            efetivo.lyrics_translation_layout = resolver_layout(efetivo)
            efetivo.lyrics_separate_translation = efetivo.lyrics_translation_layout == "separadas"
    if hasattr(efetivo, "_letra_sem_destino"):
        efetivo._letra_sem_destino = False
    sincronizar = getattr(efetivo, "sincronizar_destinos_letra", None)
    if callable(sincronizar):
        sincronizar()
    else:
        lyrics.destinos_de_settings(efetivo)  # valida com erro claro
    return efetivo


def _estado_lrc(path: str) -> tuple[bool, bool, bool]:
    """``(existe, marca_automatica, bilingue)`` do ``.lrc`` ao lado do áudio.

    Bilíngue pelo cabeçalho ``[la:en+pt]`` ou pela marca de tradução
    automática no ``[by:]`` ou por linhas intercaladas no mesmo timestamp.
    Isso protege traduções sem cabeçalho explícito de rebaixamento sem
    confundir o destino do sidecar com o da letra embutida.
    """
    try:
        with open(os.path.splitext(path)[0] + ".lrc", encoding="utf-8", errors="replace") as handle:
            cabecalho = handle.read(262144)
    except OSError:
        return False, False, False
    marca = lyrics.tem_marca_traducao_automatica(cabecalho)
    bilingue = (
        marca
        or bool(re.search(r"^\[la:[^\]]*\+[^\]]*\]", cabecalho, re.MULTILINE))
        or lyrics.principal_bilingue_intercalada(cabecalho)
    )
    return True, marca, bilingue


def _lrc_cobre_texto_existente(candidato: str, atual: str) -> bool:
    """A candidata mantém todos os versos já gravados no sidecar.

    Verso existente sem timestamp também conta (bilíngue plana no
    ``.lrc`` só ganha sincronia se a candidata sincronizada conservar
    original e tradução, repetições incluídas); cabeçalho e linha
    vazia não são verso. Na candidata só verso com tempo cobre.
    """

    def cobertura(texto: str, *, sem_tempo: bool = False) -> dict[str, int]:
        texto = str(texto or "").removeprefix("\ufeff")
        contagem: dict[str, int] = {}

        def contar(linha: str) -> None:
            chave = re.sub(r"\s+", " ", linha).strip().casefold()
            if chave:
                contagem[chave] = contagem.get(chave, 0) + 1

        for _tempo, linha in lyrics._linhas_lrc(texto, aplicar_deslocamento=False):
            contar(linha)
        if sem_tempo:
            for bruta in str(texto or "").splitlines():
                linha = lyrics.remover_sincronia_palavra(bruta).strip()
                if not linha or re.match(r"^\[\d{1,3}:\d{2}(?:[.:]\d+)?\]", linha):
                    continue
                if re.fullmatch(r"\[[a-zA-Z][a-zA-Z0-9_-]*:[^\]]*\]", linha):
                    continue
                contar(linha)
        return contagem

    existentes = cobertura(atual, sem_tempo=True)
    novos = cobertura(candidato)
    return bool(existentes) and all(novos.get(texto, 0) >= total for texto, total in existentes.items())


def _ttml_automatico(texto: str) -> bool:
    """TTML só com tradução automática (substituível por humana).

    Misto (manual + automática) não é substituível integral sem
    --force: a gravação descartaria a manual (devin #174).
    """
    valores = re.findall(r'automaticallyCreated="(true|false)"', texto)
    if valores:
        return all(v == "true" for v in valores)
    return lyrics.tem_marca_traducao_automatica(texto)


def _ttml_bilingue(texto: str) -> bool:
    """TTML traz tradução (``ttm:translation`` ou marca automática)?"""
    return "ttm:translation" in texto or "automaticallyCreated" in texto


def _idioma_ttml(texto: str) -> str:
    """Idioma ``original+tradução`` do próprio TTML (destino independente).

    Raiz ``xml:lang`` é o original; ``ttm:translation`` com
    ``xml:lang`` é a tradução. Bilíngue sem idioma de tradução
    declarado devolve vazio: nível existente vale o topo e o destino
    não é rebaixado no escuro.
    """
    if not texto:
        return ""
    raiz = re.search(r"<tt\b[^>]*xml:lang=\"([^\"]+)\"", texto)
    original = raiz.group(1).strip() if raiz else ""
    traducao = re.search(r"<ttm:translation\b[^>]*xml:lang=\"([^\"]+)\"", texto)
    if traducao:
        return f"{original or 'unknown'}+{traducao.group(1).strip()}"
    if _ttml_bilingue(texto):
        return ""
    return original


def _lrc_cobre_original(candidato: str, atual: str) -> bool:
    """Candidata mantém os versos originais do sidecar intercalado.

    No upgrade de idioma a tradução antiga sai de propósito; a
    cobertura exigida é só do original (primeira linha de cada
    timestamp nos dois textos, p/ tradução idêntica ao original não
    contar como ocorrência), com repetições contadas ocorrência a
    ocorrência e marcas por palavra removidas pelo mesmo parser.
    Sidecar plano bilíngue só separa original/tradução com a tradução
    entre parênteses (marca explícita); sem ela, cobertura integral.
    """
    from collections import Counter  # noqa: PLC0415

    def normalizar(texto: str) -> str:
        return re.sub(r"\s+", " ", texto).strip().strip("()").casefold()

    def originais_sincronizados(texto: str) -> Counter:
        contagem: Counter = Counter()
        vistos: set[int] = set()
        for ms, linha in lyrics._linhas_lrc(texto, aplicar_deslocamento=False):
            if ms in vistos:
                continue
            vistos.add(ms)
            chave = normalizar(linha)
            if chave:
                contagem[chave] += 1
        return contagem

    originais = originais_sincronizados(atual)
    if not originais:
        # Plano bilíngue só separa com marca explícita: tradução entre
        # parênteses, uma p/ cada original. Paridade sozinha é
        # ambígua (verso sem tradução viraria "tradução" descartável).
        linhas = [
            linha.strip()
            for linha in lyrics.remover_sincronia_palavra(atual).splitlines()
            if linha.strip() and not re.fullmatch(r"\[[a-zA-Z][^\]]*\]", linha.strip())
        ]
        pares_ok = (
            len(linhas) >= 2
            and len(linhas) % 2 == 0
            and all(
                not (linhas[i].startswith("(") and linhas[i].endswith(")"))
                and linhas[i + 1].startswith("(")
                and linhas[i + 1].endswith(")")
                for i in range(0, len(linhas), 2)
            )
        )
        if not pares_ok:
            return _lrc_cobre_texto_existente(candidato, atual)
        originais = Counter(normalizar(linha) for linha in linhas[0::2] if normalizar(linha))
    novos = originais_sincronizados(candidato)
    return bool(originais) and all(novos.get(texto, 0) >= total for texto, total in originais.items())


def _preserva_traducao(
    bilingue: bool,
    marca_automatica: bool,
    resultado: Any,
    humana: bool,
    *,
    idioma_atual: str = "",
    settings: Any = None,
) -> bool:
    """Upgrade sem perder tradução daquele destino (hierarquia do alvo).

    Com idioma/settings, manda o nível: alvo humana > alvo automática
    opt-in > EN humana > outra humana > automática > monolíngue.
    Assim es+en sai por PT humana e por PT automática opt-in, mas PT
    humana/automática opt-in não sai por EN humana nem monolíngue.
    Sem idioma (chamador antigo), vale a regra histórica: bilíngue
    humana só sai por bilíngue humana; automática, por qualquer
    bilíngue; monolíngue sempre pode ganhar sincronia.
    """
    if not bilingue:
        return True
    if not getattr(resultado, "bilingual", False):
        # Bilíngue existente nunca sai por monolíngue, nem original
        # já no alvo: a tradução gravada se perderia.
        return False
    if settings is not None:
        nivel_atual = _nivel_existente(
            idioma_atual, bilingue=True, automatica=marca_automatica, settings=settings
        )
        return lyrics.nivel_resultado(resultado, settings) >= nivel_atual
    if marca_automatica:
        return bool(getattr(resultado, "bilingual", False))
    return humana


def _nivel_existente(idioma: Any, *, bilingue: bool, automatica: bool, settings: Any) -> int:
    """Nível do existente; bilíngue sem tradução declarada não rebaixa.

    Sem idioma gravado não dá p/ provar que a tradução está fora do
    alvo (pode ser PT humana sem ``LYRICS_LANG``): vale o topo, e só
    candidata também no topo (com rank/tipo conferidos) substitui.
    """
    _original, traducao = lyrics.idiomas_original_traducao(idioma)
    if bilingue and not traducao:
        return 5
    return lyrics.nivel_traducao(
        idioma,
        bilingue=bilingue,
        automatica=automatica,
        alvo=lyrics.alvo_traducao(settings),
        automatica_opt_in=bool(getattr(settings, "lyrics_auto_translation", False)),
    )


def _fonte_ttml_sidecar(texto: str) -> str:
    """Lê a proveniência gravada pelo Tidal-DL Ultra no comentário XML."""
    match = re.search(r"<!--\s*tidal-dl-ultra:source=([^\r\n]*?)\s*-->", texto, re.IGNORECASE)
    return match.group(1).strip() if match else ""


def _ttml_sem_fonte_sidecar(texto: str) -> str:
    return re.sub(r"<!--\s*tidal-dl-ultra:source=.*?-->\s*", "", texto, flags=re.IGNORECASE).strip()


def _fonte_ttml_resultado(resultado: Any, texto: str) -> str:
    """Não infere a fonte de TTML local a partir do LRC ou da tag geral."""
    if getattr(resultado, "local_existente", False):
        return _fonte_ttml_sidecar(texto)
    return str(getattr(resultado, "source", "") or "").strip()


def _fonte_ttml_saida(info: Any, resultado: Any, texto: str) -> str:
    """Preserva a origem do sidecar ao regravar a mesma cópia local."""
    fonte = _fonte_ttml_resultado(resultado, texto)
    if fonte or not getattr(resultado, "local_existente", False):
        return fonte
    atual = _ler_sidecar_letra_inteiro(info.path, ".ttml")
    if atual and _ttml_sem_fonte_sidecar(atual).strip() == _ttml_sem_fonte_sidecar(texto).strip():
        return _fonte_ttml_sidecar(atual)
    return ""


def _sidecar_local_pode_substituir(info: Any, resultado: Any, settings: Any, ext: str) -> bool:
    formato = str(getattr(settings, "lyrics_format", "lrc") or "lrc")
    local = str(getattr(settings, "lyrics_location", "embutida") or "embutida")
    if formato not in (ext[1:], "ambos") or local not in ("arquivo", "ambos"):
        return True
    candidato = str(getattr(resultado, "lrc" if ext == ".lrc" else "ttml", "") or "")
    # Integral: validar contra leitura truncada rejeitaria ou aprovaria
    # sem ver os versos após o limite (e a conversão regrava o arquivo).
    atual = _ler_sidecar_letra_inteiro(info.path, ext) if candidato else ""
    if not atual:
        return True
    if ext == ".ttml":
        if _ttml_sem_fonte_sidecar(atual) == _ttml_sem_fonte_sidecar(candidato):
            return True
        fonte_atual = _fonte_ttml_sidecar(atual)
        fonte_nova = _fonte_ttml_resultado(resultado, candidato)
    else:
        _existe_lrc, marca_lrc, bilingue_lrc = _estado_lrc(info.path)
        if bilingue_lrc and not marca_lrc and not _lrc_cobre_texto_existente(candidato, atual):
            return False
        if atual.strip() == candidato.strip():
            return True
        atual_by = re.search(r"^\[by:([^\]]+)\]", atual, re.IGNORECASE | re.MULTILINE)
        fonte_atual = atual_by.group(1).strip() if atual_by else ""
        if not fonte_atual and atual.strip() == str(getattr(info, "lyrics_text", "") or "").strip():
            fonte_atual = str(getattr(info, "lyrics_source", "") or "").strip()
        fonte_nova = str(getattr(resultado, "source", "") or "").strip()
        if (
            fonte_atual
            and fonte_nova
            and bool(getattr(resultado, "bilingual", False))
            and not bool(getattr(resultado, "traducao_automatica", False))
            and not _estado_lrc(info.path)[2]
        ):
            return True
    return bool(fonte_atual and fonte_nova and fonte_atual.casefold() == fonte_nova.casefold())


def _force_resultado_pode_substituir(info: Any, resultado: Any, settings: Any) -> bool:
    """`--force` só publica letra externa válida e de nível conhecido.

    Uma conversão local do que já existe é segura: ela aplica o formato
    configurado sem trocar a fonte. Para candidatas de rede, qualquer
    saída sincronizada existente com origem desconhecida protege o arquivo;
    fontes conhecidas só aceitam empate/melhoria, nunca rebaixamento.
    """
    fonte_nova = str(getattr(resultado, "source", "") or "").strip()
    texto_lrc = str(getattr(resultado, "lrc", "") or "")
    texto_ttml = str(getattr(resultado, "ttml", "") or "")
    texto_plano = str(getattr(resultado, "plain", "") or "")
    if not any(texto.strip() for texto in (texto_lrc, texto_ttml, texto_plano)):
        return False
    if getattr(settings, "only_synced_lyrics", True) and not (
        (texto_lrc and lyrics.tem_sincronia(texto_lrc)) or (texto_ttml and lyrics.ttml_tem_tempos(texto_ttml))
    ):
        return False
    formato = str(getattr(settings, "lyrics_format", "lrc") or "lrc")
    local = str(getattr(settings, "lyrics_location", "embutida") or "embutida")
    if getattr(resultado, "local_existente", False):
        # Conversão local só atualiza sidecar existente quando conhece
        # a mesma origem; sidecar manual/desconhecido fica intacto.
        for ext in (".lrc", ".ttml"):
            if not _sidecar_local_pode_substituir(info, resultado, settings, ext):
                return False
        return True

    tipo_novo = (
        "automatica"
        if getattr(resultado, "traducao_automatica", False)
        else "humana"
        if getattr(resultado, "bilingual", False)
        else "nenhuma"
    )
    from ultra_core.letras.engine import lyrics_source_rank

    def _rank(fonte: str, bilingue: bool, tipo: str):
        rank = lyrics_source_rank(fonte, bilingual=bilingue, translation_kind=tipo)
        # Compatibilidade com o núcleo publicado antes do alias Tidal:
        # a engine do Tidal usa o mesmo rank nativo do Qobuz.
        if rank is None and "tidal" in fonte.lower():
            rank = lyrics_source_rank("Qobuz", bilingual=bilingue, translation_kind=tipo)
        return rank

    rank_novo = _rank(fonte_nova, bool(getattr(resultado, "bilingual", False)), tipo_novo)
    if rank_novo is None:
        return False

    existentes: list[tuple[str, bool, str, str]] = []
    fonte_atual = str(getattr(info, "lyrics_source", "") or "").strip()
    comentario = str(getattr(info, "comment", "") or "")
    tipo_atual = (
        "automatica"
        if lyrics.tem_marca_traducao_automatica(comentario)
        else "humana"
        if getattr(info, "lyrics_bilingual", False)
        else "nenhuma"
    )
    texto_audio = str(getattr(info, "lyrics_text", "") or "")
    if (
        formato in ("lrc", "ambos")
        and local in ("embutida", "ambos")
        and texto_audio
        and lyrics.tem_sincronia(texto_audio)
    ):
        existentes.append(
            (
                fonte_atual,
                bool(info.lyrics_bilingual),
                tipo_atual,
                str(getattr(info, "lyrics_lang", "") or ""),
            )
        )
    texto_ttml = str(getattr(info, "ttml_text", "") or "")
    if (
        formato in ("ttml", "ambos")
        and local in ("embutida", "ambos")
        and texto_ttml
        and lyrics.ttml_tem_tempos(texto_ttml)
    ):
        bilingue_ttml = _ttml_bilingue(texto_ttml)
        tipo_ttml = "automatica" if _ttml_automatico(texto_ttml) else "humana" if bilingue_ttml else "nenhuma"
        existentes.append(
            (fonte_atual, bilingue_ttml, tipo_ttml, str(getattr(info, "lyrics_lang", "") or ""))
        )

    if formato in ("lrc", "ambos") and local in ("arquivo", "ambos"):
        sidecar = _ler_sidecar_letra_inteiro(info.path, ".lrc")
        if sidecar and lyrics.tem_sincronia(sidecar):
            match = re.search(r"^\[by:([^\]]+)\]", sidecar, re.IGNORECASE | re.MULTILINE)
            fonte_lrc = match.group(1).strip() if match else ""
            _existe, marca_auto, bilingue = _estado_lrc(info.path)
            tipo_lrc = "automatica" if marca_auto else "humana" if bilingue else "nenhuma"
            la = re.search(r"^\[la:([^\]]+)\]", sidecar, re.IGNORECASE | re.MULTILINE)
            existentes.append(
                (
                    fonte_lrc,
                    bilingue,
                    tipo_lrc,
                    la.group(1).strip() if la else str(getattr(info, "lyrics_lang", "") or ""),
                )
            )
    if formato in ("ttml", "ambos") and local in ("arquivo", "ambos"):
        sidecar_ttml = _ler_sidecar_letra_inteiro(info.path, ".ttml")
        if sidecar_ttml and lyrics.ttml_tem_tempos(sidecar_ttml):
            fonte_ttml = _fonte_ttml_sidecar(sidecar_ttml)
            if not fonte_ttml and sidecar_ttml == texto_ttml:
                fonte_ttml = fonte_atual
            bilingue_ttml = _ttml_bilingue(sidecar_ttml)
            tipo_ttml = (
                "automatica" if _ttml_automatico(sidecar_ttml) else "humana" if bilingue_ttml else "nenhuma"
            )
            existentes.append(
                (fonte_ttml, bilingue_ttml, tipo_ttml, str(getattr(info, "lyrics_lang", "") or ""))
            )

    # Hierarquia do alvo manda no --force: nível menor nunca substitui
    # (PT humana/automática opt-in não sai por EN humana/monolíngue);
    # nível maior substitui mesmo com rank de fonte pior (PT
    # automática opt-in sobre es+en); empate segue rank/tipo.
    nivel_novo = lyrics.nivel_resultado(resultado, settings)
    for fonte_antiga, bilingue_antiga, tipo_antigo, idioma_antigo in existentes:
        nivel_antigo = _nivel_existente(
            idioma_antigo,
            bilingue=bilingue_antiga,
            automatica=tipo_antigo == "automatica",
            settings=settings,
        )
        rank_antigo = _rank(fonte_antiga, bilingue_antiga, tipo_antigo)
        if rank_antigo is None:
            # Origem desconhecida protege mesmo contra nível maior:
            # pode ser tradução manual sem fonte gravada.
            return False
        if nivel_novo < nivel_antigo:
            return False
        if nivel_novo > nivel_antigo:
            continue
        if rank_novo > rank_antigo:
            return False
        if tipo_antigo == "humana" and tipo_novo != "humana":
            return False
    return True


def _estado_ttml(path: str) -> tuple[bool, bool, bool]:
    """``(existe, marca_automatica, bilingue)`` do ``.ttml`` ao lado."""
    try:
        with open(os.path.splitext(path)[0] + ".ttml", encoding="utf-8", errors="replace") as handle:
            conteudo = handle.read(8192)
    except OSError:
        return False, False, False
    return bool(conteudo.strip()), _ttml_automatico(conteudo), _ttml_bilingue(conteudo)


def _ler_sidecar_letra(path: str, extensao: str = ".lrc") -> str:
    try:
        with open(os.path.splitext(path)[0] + extensao, encoding="utf-8", errors="replace") as handle:
            return handle.read(262144)
    except OSError:
        return ""


def _ler_sidecar_letra_inteiro(path: str, extensao: str = ".lrc") -> str:
    """Sidecar completo p/ regravar sem perder versos após o limite de leitura."""
    try:
        with open(os.path.splitext(path)[0] + extensao, encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return ""


def _resultado_local_existente(info: Any, path: str, settings: Any, *, forcar: bool = False):
    """Conversão local do existente, sem rede e sem trocar a fonte.

    Principal monolíngue + tradução em campo/TTML/sidecar bilíngue
    vira principal LRC intercalada (mesmo timestamp, Neutron);
    ``--force`` também pareia campo com timestamps diferentes por
    ordem. Word-sync só fica com escolha explícita: sem ela, as
    marcas por palavra/letra saem e sobra LRC linha por linha.
    """
    sidecar = _ler_sidecar_letra(path, ".lrc")
    tipo = (
        "automatica"
        if lyrics.tem_marca_traducao_automatica(info.comment)
        or lyrics.tem_marca_traducao_automatica(sidecar[:4096])
        else ""
    )
    estruturada = lyrics.estruturada_de_existentes(
        info.lyrics_text,
        campo=info.texto_traducao,
        campo_nome=info.campo_traducao,
        ttml=info.ttml_text,
        sidecar_lrc=sidecar,
        idioma=info.lyrics_lang or "unknown",
        tipo_traducao=tipo,
        forcar=forcar,
    )
    if estruturada is None or not getattr(estruturada, "sincronizada", False):
        return None
    fonte = info.lyrics_source
    if not fonte and sidecar:
        cabecalho = re.search(r"^\[by:([^\]]+)\]", sidecar, flags=re.MULTILINE)
        fonte = cabecalho.group(1).strip() if cabecalho else ""
    resultado = lyrics.ResultadoLetra(
        plain="",
        lrc=info.lyrics_text or None,
        source=fonte,
        language=info.lyrics_lang or "unknown",
        bilingual=bool(info.lyrics_bilingual or getattr(estruturada, "bilingue", False)),
        traducao_automatica=bool(tipo),
    )
    lyrics._completar_resultado(
        resultado,
        estruturada,
        word_sync=bool(getattr(settings, "lyrics_word_sync", False)),
    )
    if info.ttml_text:
        resultado.ttml = info.ttml_text  # TTML existente não é reescrito à toa
    resultado.local_existente = True
    return resultado


def _alvo_traducao(settings: Any) -> str:
    return lyrics.alvo_traducao(settings)


def _precisa_upgrade_bilingue(
    texto: str,
    idioma: str,
    settings: Any,
    *,
    bilingue: bool = False,
    automatica: bool = False,
) -> bool:
    """Sincronizada abaixo do topo da hierarquia: vale buscar upgrade.

    Monolíngue fora do alvo sobe p/ bilíngue; bilíngue fora do alvo
    (es+en com alvo pt) sobe p/ tradução no alvo; alvo automática
    sobe p/ humana. Alvo humana e original já no alvo completam.
    """
    if not texto or not lyrics.tem_sincronia(texto):
        return False
    intercalada = lyrics.principal_bilingue_intercalada(texto)
    return lyrics.precisa_upgrade_idioma(
        idioma,
        bilingue=bilingue or intercalada,
        automatica=automatica,
        settings=settings,
    )


def _nome_exibicao(info: Any, path: str) -> str:
    """``artista - título`` com 🅴 último token se explícita.

    ``[E]``/🅴 legado no TITLE é deduplicado/movido p/ o fim; sem
    evidência de explícita, marcador presente vira um 🅴 final.
    """
    titulo = str(getattr(info, "title", "") or "").strip()
    if titulo:
        titulo = titulo_com_marcador(titulo, True if getattr(info, "explicit", False) else None)
    artista = str(getattr(info, "artist", "") or "").strip()
    if artista and titulo:
        return f"{artista} - {titulo}"
    return titulo or artista or os.path.splitext(os.path.basename(path))[0]


def _rotulo_letra(
    *,
    bilingue: bool,
    automatica: bool,
    sincronizada: bool,
    fonte: str,
    idioma: str = "",
    extras: tuple[str, ...] = (),
) -> str:
    """Rótulo único da letra, igual ao download (qobuz/núcleo).

    Bilíngue sincronizada: ``BILINGUAL · sincronizadas · via X``;
    monolíngue: ``sincronizadas · via X``. Idioma/formato são extras
    depois da fonte, nunca antes do BILINGUAL/sincronia."""
    partes: list[str] = []
    if bilingue:
        partes.append("BILINGUAL (tradução automática)" if automatica else "BILINGUAL")
    partes.append("sincronizadas" if sincronizada else "sem sincronia")
    if fonte:
        partes.append(f"via {fonte}")
    if idioma and idioma.lower() != "unknown":
        partes.append(idioma)
    partes.extend(extra for extra in extras if extra)
    return " · ".join(partes)


def _descricao_atual(info: Any) -> str:
    """Resumo conciso da letra que o arquivo tem hoje (Antes/Atual)."""
    texto = str(getattr(info, "lyrics_text", "") or "")
    ttml = str(getattr(info, "ttml_text", "") or "")
    if not texto and not ttml:
        return "sem letra"
    bilingue = bool(getattr(info, "lyrics_bilingual", False))
    return _rotulo_letra(
        bilingue=bilingue,
        automatica=bilingue and lyrics.tem_marca_traducao_automatica(getattr(info, "comment", "")),
        sincronizada=lyrics.tem_sincronia(texto) or lyrics.ttml_tem_tempos(ttml),
        fonte=str(getattr(info, "lyrics_source", "") or "").strip(),
        idioma=str(getattr(info, "lyrics_lang", "") or "").strip(),
        extras=(
            "TTML embutido" if ttml else "",
            str(getattr(info, "campo_traducao", "") or ""),
        ),
    )


def _nomes_destinos_saida(
    *,
    lrc_embutida: bool,
    campo_traducao: str,
    ttml_embutido: bool,
    lrc_arquivo: bool,
    ttml_arquivo: bool,
) -> list[str]:
    """Saídas que esta execução realmente vai gravar."""
    nomes = []
    if lrc_embutida:
        nomes.append("LRC embutida")
    if campo_traducao:
        nomes.append(campo_traducao)
    if ttml_embutido:
        nomes.append("TTML embutido")
    if lrc_arquivo:
        nomes.append(".lrc")
    if ttml_arquivo:
        nomes.append(".ttml")
    return nomes


def _descricao_nova(
    resultado: Any,
    plain: str,
    synced: str,
    ttml: str,
    *,
    destinos_saida: list[str] | None = None,
) -> str:
    """Resume a letra e as saídas selecionadas, não formatos auxiliares."""
    if not plain and not synced and not ttml:
        return "sem letra"
    saida = " + ".join(destinos_saida or ())
    return _rotulo_letra(
        bilingue=bool(getattr(resultado, "bilingual", False)),
        automatica=bool(getattr(resultado, "traducao_automatica", False)),
        sincronizada=bool(synced) or lyrics.ttml_tem_tempos(ttml),
        fonte=str(getattr(resultado, "source", "") or "").strip(),
        idioma=str(getattr(resultado, "language", "") or "").strip(),
        extras=(f"saída: {saida}" if saida else "",),
    )


def _sidecar_sincronizado(path: str, extensao: str) -> bool:
    """Sidecar ``.lrc``/``.ttml`` ao lado traz tempos de verdade?"""
    try:
        with open(os.path.splitext(path)[0] + extensao, encoding="utf-8", errors="replace") as handle:
            conteudo = handle.read(65536)
    except OSError:
        return False
    if extensao == ".ttml":
        return lyrics.ttml_tem_tempos(conteudo)
    return lyrics.tem_sincronia(conteudo)


async def cmd_lyrics(
    args: Any,
    *,
    directory: str,
    settings: Any = None,
    api: Any = None,
    journal_base: Optional[str] = None,
    http: Any = None,
    sleep=asyncio.sleep,
    arquivos_alvo: list[str] | None = None,
) -> int:
    from tidal_dl.tags.retro_journal import DiarioRetro, abrir_progresso, cmd_undo  # noqa: PLC0415

    root = os.path.expanduser(getattr(args, "DIR", None) or directory)
    desfazer = cmd_undo(journal_base, "lyrics", args, ui)
    if desfazer is not None:
        return desfazer
    if not os.path.isdir(root):
        ui.error(f"A pasta não existe no dispositivo: '{root}'")
        return 1
    try:
        settings = _settings_efetivo(args, settings)
        destinos = lyrics.destinos_de_settings(settings) if settings is not None else None
        if settings is None:
            from ultra_core.letras.provedores import destinos_letra

            destinos = destinos_letra("lrc", "embutida")
    except Exception as exc:
        ui.error(str(exc))
        return 1
    refazer = bool(getattr(args, "refazer_pausas", False))
    own_http = http is None and not refazer
    if own_http:
        from tidal_dl.rede.net import create_client, proxy_efetivo  # noqa: PLC0415

        http = create_client(
            requests_per_minute=60,
            retries=2,
            base_delay=1.0,
            sleep=sleep,
            proxy=proxy_efetivo(settings) if settings is not None else "",
        )
    buscador = None if refazer else lyrics.BuscadorLetras(settings=settings, http=http)
    force = bool(getattr(args, "force", False))
    dry = bool(getattr(args, "dry_run", False))
    limit = int(getattr(args, "limit", None) or 0)
    workers = int(getattr(args, "max_workers", None) or getattr(settings, "max_workers", None) or 1)
    workers = max(1, min(workers, 3))  # máximo efetivo, igual ao qobuz
    # Destinos formato x local mandam; booleanos legados só derivam.
    save_lrc = bool(destinos and destinos.lrc_arquivo)
    save_ttml = bool(destinos and destinos.ttml_arquivo)
    from tidal_dl.letras.layout import resolver_layout as _resolver_layout

    layout = _resolver_layout(settings)
    fallback = bool(getattr(settings, "lyrics_fallback", True))
    only_synced = lyrics.so_sincronizada(settings)
    stats = {
        "found": 0,
        "updated": 0,
        "simulados": 0,
        "skipped": 0,
        "missing": 0,
        "failed": 0,
        "updated_pausas": 0,
        "unchanged_pausas": 0,
    }
    # Categorias do detalhe final (só as não-zero aparecem).
    categorias = {
        "novas": 0,
        "plana_sincronizada": 0,
        "humana": 0,
        "destinos": 0,
        "pausas": 0,
    }
    if refazer:
        # --refazer-pausas nunca usa o progresso do lyrics normal: ele só
        # confere pausas e não pode marcar como "feito" arquivos que o
        # lyrics normal ainda precisa analisar (mesmo aviso do qobuz).
        if getattr(args, "incremental", False) or getattr(args, "resume", False):
            ui.warn("--resume/--incremental não valem com --refazer-pausas.")
        progresso = None
    else:
        progresso = abrir_progresso(
            journal_base,
            "lyrics",
            root,
            resume=bool(getattr(args, "resume", False)),
            incremental=bool(getattr(args, "incremental", False)),
            dry_run=dry,
            ui=ui,
        )
    diario = None
    if journal_base and not dry and not getattr(args, "no_undo", False):
        try:
            diario = DiarioRetro.create(journal_base, "lyrics", root, incluir_lrc=True)
        except OSError as exc:
            if buscador is not None:
                buscador.fechar()
            if own_http and http is not None:
                await http.aclose()
            ui.error(f"Sem registro p/ desfazer ({exc}). Nada alterado; --no-undo roda sem backup.")
            return 1
    try:
        # arquivos_alvo (watch incremental): só os novos/alterados,
        # sem varrer a biblioteca inteira; raiz/progresso são os mesmos.
        files = (
            list(arquivos_alvo)
            if arquivos_alvo is not None
            else await executores.rodar("scan", lambda: list(iter_audio_files(root)))
        )
        pulados = 0
        if progresso is not None:
            files, pulados = progresso.filter_pending(files)
        if limit > 0:
            files = files[:limit]
        ap = ui.apresentacao()
        # Painel inicial no desenho do qobuz: Pasta, Idioma alvo,
        # Gravação, Provedor/Prioridade, Paralelismo e, quando valem,
        # Modo (refazer), Forçado e Simulação em amarelo. only_synced
        # e tradução automática mandam pelo comportamento/resumo, sem
        # linha própria (extra que o qobuz não tem).
        idioma_alvo = str(getattr(settings, "lyrics_translation_lang", "pt-BR") or "").strip()
        if destinos is None:
            gravacao = "nada (embutida e arquivo desligados)"
        else:
            nomes = []
            if destinos.lrc_embutida:
                nomes.append("LRC embutida")
            if destinos.ttml_embutida:
                nomes.append("TTML embutido")
            if destinos.lrc_arquivo:
                nomes.append("arquivo .lrc")
            if destinos.ttml_arquivo:
                nomes.append("arquivo .ttml")
            gravacao = " + ".join(nomes) or "nada (embutida e arquivo desligados)"
        pares_cabecalho: list = [
            ui.Par("Pasta", root),
            ui.Par(
                "Idioma alvo",
                idioma_alvo.upper() if idioma_alvo else "ORIGINAL (Sem traducao forcada)",
            ),
            ui.Par("Gravação", gravacao),
        ]
        # --refazer-pausas não usa a cascata: provedor inválido no
        # config não bloqueia. No modo normal, vale a mesma política
        # da cascata (inválido = todos, com aviso conciso).
        provedores: tuple = ()
        if not refazer:
            try:
                provedores = lyrics.normalizar_provedores_tidal(
                    getattr(settings, "lyrics_providers", "") or ""
                )
            except ValueError:
                ui.warn("lyrics_providers inválido: usando todos os provedores")
                provedores = ()
        rotulos = {
            "tidal": "Tidal",
            "lrcred": "LRCred",
            "betterlyrics": "BetterLyrics",
            "binilyrics": "BiniLyrics",
            "musixmatch": "Musixmatch",
            "unison": "Unison",
            "lyricsplus": "LyricsPlus",
            "simpmusic": "SimpMusic",
            "lrclib": "LRCLIB",
            "kugou": "Kugou",
            "megalobiz": "MegaLobiz",
        }
        if provedores:
            pares_cabecalho.append(
                ui.Par(
                    "Provedor",
                    "só "
                    + ", ".join(rotulos.get(n, n) for n in provedores)
                    + " (--provedor); as outras fontes não serão consultadas",
                )
            )
        elif refazer:
            pares_cabecalho.append(ui.Par("Prioridade", "só Tidal (refazer pausas)"))
        elif not fallback:
            pares_cabecalho.append(ui.Par("Prioridade", "só Tidal (lyrics_fallback = false)"))
        else:
            pares_cabecalho.append(
                ui.Par(
                    "Prioridade",
                    "Tidal bilíngue > Tidal > cascata do ultra-core"
                    + (" (só letra sincronizada)" if only_synced else ""),
                )
            )
        pares_cabecalho.append(
            ui.Par(
                "Paralelismo",
                f"{workers} faixas por vez" if workers > 1 else "1 faixa por vez",
            )
        )
        if refazer:
            pares_cabecalho.append(
                ui.Par(
                    "Modo",
                    "refazer pausas ♪ ♪ ♪ (só letras do Tidal que já têm o símbolo)",
                    tom_rotulo="amarelo",
                )
            )
        if force and not refazer:
            pares_cabecalho.append(
                ui.Par(
                    "Forçado",
                    "letras já existentes serão substituídas (--force)",
                    tom_rotulo="amarelo",
                )
            )
        if dry:
            pares_cabecalho.append(
                ui.Par(
                    "Simulação",
                    "nada será gravado (nem letra, nem .lrc/.ttml, nem progresso); "
                    "as fontes são consultadas normalmente",
                    tom_rotulo="amarelo",
                )
            )
        ap.emitir(
            ap.painel("LETRAS RETROATIVAS", pares=pares_cabecalho),
            ap.legenda_cores(
                [
                    ("verde", "letra inserida ou alterada"),
                    ("amarelo", "atenção"),
                    ("cinza", "nada a alterar"),
                    ("vermelho", "erro"),
                ]
            ),
        )
        if not files:
            ui.blank()
            if pulados:
                ap.emitir(
                    ap.conclusao(
                        f"Nada a fazer: os {pulados} arquivo(s) já estavam em dia. "
                        "Rode sem --resume/--incremental para refazer tudo."
                    )
                )
            else:
                ap.emitir(
                    ap.conclusao(
                        "Nenhum arquivo .flac/.m4a/.mp3/.mp4 encontrado na pasta.",
                        status="atencao",
                    )
                )
            if diario is not None:
                diario.fechar()
            if progresso is not None:
                progresso.finish()
            return 0
        nota_pulados = f" ({pulados} já em dia, pulados)" if pulados else ""
        ui.blank()
        ap.emitir(ap.texto(f"{len(files)} arquivo(s) para verificar{nota_pulados}."))

        # Saída sempre na ordem dos arquivos, mesmo em paralelo: os
        # blocos prontos esperam o prefixo fechar (desenho do qobuz),
        # com painel ÁLBUM uma vez por pasta. Processar não serializa;
        # só a emissão espera a vez.
        import time as _time

        _inicio_faixa: dict[int, float] = {}
        _metas: dict[int, dict] = {}
        _buffer: dict[int, tuple] = {}
        _proximo = [1]
        _pasta_atual: list = [None]
        _por_pasta: dict[str, int] = {}
        for _arquivo in files:
            _pasta = os.path.dirname(_arquivo)
            _por_pasta[_pasta] = _por_pasta.get(_pasta, 0) + 1
        _digitos = len(str(len(files)))

        def _emitir_prontos() -> None:
            while _proximo[0] in _buffer:
                indice = _proximo[0]
                titulo, status, detalhes = _buffer.pop(indice)
                meta = _metas.get(indice) or {}
                pasta = meta.get("pasta") or ""
                if pasta != _pasta_atual[0]:
                    _pasta_atual[0] = pasta
                    pares_album = [("Título", meta.get("album") or os.path.basename(pasta) or pasta)]
                    if meta.get("album_artist"):
                        pares_album.append(("Artista", meta["album_artist"]))
                    pares_album.append(("Faixas", str(_por_pasta.get(pasta, 1))))
                    ui.blank()
                    ap.emitir(ap.painel("ÁLBUM", pares=pares_album))
                ui.blank()
                ap.emitir(
                    ap.bloco_item(
                        ui.BlocoItem(
                            titulo,
                            status=status,
                            indice=f"[{indice:0{_digitos}d}/{len(files)}]",
                            detalhes=detalhes,
                        )
                    )
                )
                _proximo[0] += 1

        def bloco(
            titulo: str,
            indice: int,
            status: str,
            resultado: str,
            extras: list | None = None,
            *,
            antes: str = "",
            agora: str = "",
            motivo: str = "",
        ) -> None:
            prefixos = {
                "alterado": "Seria alterada" if dry else "Alterada",
                "inalterado": "Sem alterações",
                "atencao": "Atenção",
                "erro": "Erro",
            }
            prefixo = prefixos.get(status, "")
            texto = f"{prefixo} — {resultado}" if prefixo else resultado
            detalhes: list = [("Resultado", texto)]
            meta = _metas.get(indice) or {}
            atual = meta.get("atual") or ""
            if antes or agora:
                if antes:
                    detalhes.append(("Antes", antes))
                if agora:
                    detalhes.append(("Agora", agora))
            elif atual:
                detalhes.append(("Atual", atual))
            detalhes += list(extras or [])
            if motivo:
                detalhes.append(("Motivo", motivo))
            decorrido = _time.monotonic() - _inicio_faixa.get(indice, _time.monotonic())
            if decorrido >= 10:
                detalhes.append(("Tempo", f"{int(decorrido)}s"))
            _buffer[indice] = (titulo, status, detalhes)
            _emitir_prontos()

        # Dedup de rede da mesma faixa (cópias/qualidades na pasta):
        # resposta do Tidal por track_id e cascata por faixa/metadados,
        # incluindo resultado negativo. Exceção não fica cacheada p/
        # tentativa sequencial posterior poder repetir; quem espera em
        # voo compartilha o desfecho. Provedores/ordem não mudam.
        _cache_resposta: dict[Any, asyncio.Task] = {}
        _cache_busca: dict[tuple, asyncio.Task] = {}

        async def _resposta_tidal(track_id: Any) -> Any:
            tarefa = _cache_resposta.get(track_id)
            if tarefa is None:
                tarefa = asyncio.ensure_future(api.get_lyrics(track_id))
                _cache_resposta[track_id] = tarefa
            try:
                return await tarefa
            except BaseException:
                if _cache_resposta.get(track_id) is tarefa:
                    _cache_resposta.pop(track_id, None)
                raise

        async def _buscar_letra(info: Any, resposta: Any) -> Any:
            if buscador is None:  # --refazer-pausas nunca chama a cascata
                raise RuntimeError("busca de letra sem buscador (modo refazer-pausas)")
            buscar = buscador.buscar
            chave = (
                info.track_id,
                info.artist.casefold(),
                info.title.casefold(),
                info.album.casefold(),
                info.isrc.casefold(),
                # UPC separa edições: sem ele, a 2ª edição reaproveitava
                # o resultado (até negativo) da 1ª sem validar a sua.
                str(getattr(info, "upc", "") or "").strip().casefold(),
                fallback,
                round(float(getattr(info, "duration", 0) or 0)),
            )
            tarefa = _cache_busca.get(chave)
            if tarefa is None:
                tarefa = asyncio.ensure_future(
                    buscar(
                        resposta_tidal=resposta,
                        artist=info.artist,
                        title=info.title,
                        album=info.album,
                        isrc=info.isrc,
                        duration=getattr(info, "duration", 0) or 0,
                        fallback=fallback,
                        upc=getattr(info, "upc", "") or "",
                        forcar=force,
                    )
                )
                _cache_busca[chave] = tarefa
            try:
                return await tarefa
            except BaseException:
                if _cache_busca.get(chave) is tarefa:
                    _cache_busca.pop(chave, None)
                raise

        def _snapshot(info: Any, path: str) -> Any:
            if diario is None:
                return None
            if getattr(info, "aberto", None) is not None:
                return diario.snapshot_de_aberto(info.aberto)
            return diario.snapshot(path)

        def _gravar_sessao(info: Any, path: str, *args: Any, **kwargs: Any) -> None:
            kwargs.setdefault("audio", info.aberto.audio if info.aberto else None)
            write_lyrics(path, *args, **kwargs)

        def _estado_depois(info: Any) -> Any:
            """Estado depois (tags da sessão + sidecars já gravados), sem reler."""
            if diario is not None and info.aberto is not None:
                from tidal_dl.tags.sessao import atualizar_tags  # noqa: PLC0415

                return diario.estado_de_aberto(atualizar_tags(info.aberto))
            return None

        # Timeout não cancela gravação já começada: a sequência
        # gravar -> registrar no diário roda protegida (shield) e o
        # executar espera por ela; só a busca tem o teto de 300 s.
        _gravando: set[int] = set()
        _gravou: set[int] = set()

        async def _gravar_sem_cancelar(indice: int, fabrica: Any) -> None:
            tarefa = asyncio.ensure_future(fabrica())
            _gravando.add(indice)
            try:
                await asyncio.shield(tarefa)
            except asyncio.CancelledError:
                await tarefa  # termina gravação + diário antes de sair
                _gravou.add(indice)
                raise
            _gravou.add(indice)

        async def processar_refazer(titulo: str, indice: int, path: str, info: Any) -> str:
            """``--refazer-pausas`` de um arquivo; devolve o status."""
            from ultra_core.letras.engine import pause_marks  # noqa: PLC0415

            pausas_atuais = pause_marks(info.lyrics_text)
            # Filtro local, sem rede: só entra quem tem letra do Tidal
            # (ou sem fonte registrada) que já traz o símbolo.
            if not info.has_lyrics or not info.lyrics_text:
                stats["unchanged_pausas"] += 1
                bloco(titulo, indice, "inalterado", "Arquivo sem letra: nada a refazer")
                return "sem_letra"
            if not pausas_atuais:
                stats["unchanged_pausas"] += 1
                bloco(titulo, indice, "inalterado", "A letra não tem ♪ ♪ ♪: nada a refazer")
                return "sem_pausas"
            fonte = (info.lyrics_source or "").strip()
            if fonte and fonte.casefold() != "tidal":
                stats["unchanged_pausas"] += 1
                bloco(titulo, indice, "inalterado", f"Letra de {fonte}: só letras do Tidal são refeitas")
                return "outro_provedor"
            if info.lyrics_bilingual:
                stats["unchanged_pausas"] += 1
                bloco(
                    titulo,
                    indice,
                    "inalterado",
                    "Letra bilíngue: o Tidal hoje entrega outro tipo de "
                    "letra (tradução nova ou removida); rode o lyrics "
                    "sem --refazer-pausas",
                )
                return "bilingue"
            if api is None or not info.track_id:
                stats["unchanged_pausas"] += 1
                bloco(titulo, indice, "atencao", "sem TIDALTRACKID gravado ou sem login: nada alterado")
                return "sem_id"
            resposta = await _resposta_tidal(info.track_id)
            synced = lyrics.synced_lyrics(resposta)
            if not synced:
                stats["unchanged_pausas"] += 1
                bloco(
                    titulo,
                    indice,
                    "inalterado",
                    "O Tidal não tem letra sincronizada para esta faixa hoje; nada alterado",
                )
                return "sem_sincronizada"
            refeita = refazer_pausas_lrc(synced)
            novas = pause_marks(refeita)
            if novas == pausas_atuais:
                stats["unchanged_pausas"] += 1
                bloco(titulo, indice, "inalterado", f"Pausas já corretas ({len(pausas_atuais)})")
                return "pausas_corretas"
            stats["updated_pausas"] += 1
            stats["updated"] += 1
            categorias["pausas"] += 1
            if dry:
                stats["simulados"] += 1
            if dry:
                bloco(
                    titulo,
                    indice,
                    "alterado",
                    f"Pausas ♪ ♪ ♪ seriam refeitas: {len(pausas_atuais)} → {len(novas)}",
                )
                return "pausas_refeitas"
            snap = await asyncio.to_thread(_snapshot, info, path)
            plain = lyrics.plain_lyrics(resposta)
            idioma = info.lyrics_lang or "unknown"
            # TTML derivado da refeita só entra nos destinos TTML pedidos.
            resultado_pausas = lyrics.ResultadoLetra(
                plain=plain, lrc=refeita, source="Tidal", language=idioma
            )
            lyrics._completar_resultado(resultado_pausas)
            idioma = resultado_pausas.language  # corrigido do texto, não o gravado errado
            ttml_refeito = resultado_pausas.ttml
            escreve_ttml_arquivo = bool(save_ttml and ttml_refeito)

            async def _escrever_pausas() -> None:
                if destinos is not None and (destinos.lrc_embutida or destinos.ttml_embutida):
                    await asyncio.to_thread(
                        _gravar_sessao,
                        info,
                        path,
                        plain if destinos.lrc_embutida else "",
                        refeita if destinos.lrc_embutida else "",
                        "Tidal",
                        idioma,
                        False,
                        ttml=ttml_refeito if destinos.ttml_embutida else info.ttml_text,
                        campo_traducao=info.campo_traducao,
                        texto_traducao=info.texto_traducao,
                        ttml_arquivo=escreve_ttml_arquivo,
                        gravar_principal=bool(destinos.lrc_embutida),
                        layout=layout,
                    )
                if save_lrc:
                    lrc_path = os.path.splitext(path)[0] + ".lrc"
                    await asyncio.to_thread(
                        _gravar_lrc,
                        lrc_path,
                        refeita,
                        "Tidal",
                        idioma,
                    )
                if escreve_ttml_arquivo:
                    await asyncio.to_thread(
                        _gravar_ttml,
                        os.path.splitext(path)[0] + ".ttml",
                        ttml_refeito,
                        resultado_pausas.source,
                    )
                if diario is not None:
                    depois = await asyncio.to_thread(_estado_depois, info)
                    await asyncio.to_thread(diario.record, snap, depois)

            await _gravar_sem_cancelar(indice, _escrever_pausas)
            bloco(titulo, indice, "alterado", f"Pausas ♪ ♪ ♪ refeitas: {len(pausas_atuais)} → {len(novas)}")
            return "pausas_refeitas"

        async def _destinos_completos(info: Any, path: str) -> bool:
            """Todos os destinos pedidos já existem (sem marca automática)."""
            if destinos is None or force:
                return False
            if lyrics.tem_marca_traducao_automatica(info.comment):
                return False
            if destinos.lrc_embutida:
                if not info.lyrics_text:
                    return False
                # Letra plana existente é candidata a upgrade p/
                # sincronizada do provedor (sem --force): não pula.
                if not lyrics.tem_sincronia(info.lyrics_text):
                    return False
                if layout == "separadas" and info.lyrics_bilingual and not info.campo_traducao:
                    return False
                # Juntas: principal só original (tradução em campo/
                # TTML/sidecar) não é a intercalada do Neutron: converte.
                # Separadas com campo está completa mesmo se a principal
                # antiga ainda é intercalada (sem --force não reescreve).
                if (
                    layout == "juntas"
                    and (info.lyrics_bilingual or info.campo_traducao)
                    and not lyrics.principal_bilingue_intercalada(info.lyrics_text)
                ):
                    return False
                # Monolíngue sincronizada sobe p/ bilíngue no idioma
                # alvo sem --force (busca; sem candidata, fica).
                if _precisa_upgrade_bilingue(
                    info.lyrics_text,
                    info.lyrics_lang,
                    settings,
                    bilingue=bool(info.lyrics_bilingual or info.campo_traducao),
                    automatica=lyrics.tem_marca_traducao_automatica(info.comment),
                ):
                    return False
                # Padrão linha por linha: word-sync existente converte.
                if not getattr(settings, "lyrics_word_sync", False) and lyrics.tem_sincronia_palavra(
                    info.lyrics_text
                ):
                    return False
            if destinos.ttml_embutida and (
                not info.ttml_text
                or _ttml_automatico(info.ttml_text)
                or not lyrics.ttml_tem_tempos(info.ttml_text)
                or lyrics.precisa_upgrade_idioma(
                    _idioma_ttml(info.ttml_text),
                    bilingue=_ttml_bilingue(info.ttml_text),
                    automatica=_ttml_automatico(info.ttml_text),
                    settings=settings,
                )
            ):
                return False
            if destinos.lrc_arquivo:
                existe, marca, _bil = await executores.rodar("scan", _estado_lrc, path)
                if (
                    not existe
                    or marca
                    or not await executores.rodar("scan", _sidecar_sincronizado, path, ".lrc")
                ):
                    return False
                conteudo_sidecar = await executores.rodar("scan", _ler_sidecar_letra, path, ".lrc")
                if not getattr(settings, "lyrics_word_sync", False) and lyrics.tem_sincronia_palavra(
                    conteudo_sidecar
                ):
                    return False
                la_sidecar = re.search(r"^\[la:([^\]]+)\]", conteudo_sidecar, re.IGNORECASE | re.MULTILINE)
                idioma_sidecar = la_sidecar.group(1).strip() if la_sidecar else info.lyrics_lang
                if _precisa_upgrade_bilingue(
                    conteudo_sidecar, idioma_sidecar, settings, bilingue=_bil, automatica=marca
                ):
                    return False
            if destinos.ttml_arquivo:
                existe, marca, _bil = await executores.rodar("scan", _estado_ttml, path)
                if (
                    not existe
                    or marca
                    or not await executores.rodar("scan", _sidecar_sincronizado, path, ".ttml")
                ):
                    return False
                conteudo_ttml = await executores.rodar("scan", _ler_sidecar_letra, path, ".ttml")
                if lyrics.precisa_upgrade_idioma(
                    _idioma_ttml(conteudo_ttml),
                    bilingue=_bil,
                    automatica=marca,
                    settings=settings,
                ):
                    return False
            return True

        async def processar(index: int, path: str) -> None:
            import time as _time_faixa

            _inicio_faixa[index] = _time_faixa.monotonic()
            _metas[index] = {"pasta": os.path.dirname(path)}
            status = "ok"
            try:
                info = await asyncio.to_thread(read_audio_info, path)
                _metas[index] = {
                    "pasta": os.path.dirname(path),
                    "album": info.album,
                    "album_artist": info.album_artist or info.artist,
                    "atual": _descricao_atual(info),
                }
                titulo = _nome_exibicao(info, path)
                if refazer:
                    status = await processar_refazer(titulo, index, path, info)
                elif not info.artist or not info.title:
                    stats["missing"] += 1
                    status = "sem_tags"
                    bloco(titulo, index, "atencao", "tags ARTIST/TITLE ausentes")
                elif await _destinos_completos(info, path):
                    # Só pula se TODOS os destinos da matriz já existem;
                    # faltando .ttml/TTML embutido/campo, preenche o que falta.
                    # Bilíngue automática não pula: pode virar humana.
                    stats["skipped"] += 1
                    status = "ja_tinha"
                    bloco(
                        titulo,
                        index,
                        "inalterado",
                        "já tem letra nos destinos pedidos (use --force para substituir)",
                    )
                else:
                    # Conversão local primeiro (sem rede): principal
                    # monolíngue + campo/TTML/sidecar bilíngue vira a
                    # intercalada do Neutron e word-sync sai no padrão
                    # linha por linha. Com --force a busca vem antes e
                    # o local é a reserva que converte timestamps
                    # diferentes se nenhuma candidata bilíngue vier.
                    local = _resultado_local_existente(info, path, settings, forcar=force)
                    resultado = None
                    # Automática não dispensa a busca: humana pode
                    # substituí-la (nunca o contrário).
                    if (
                        local is not None
                        and not force
                        and not local.traducao_automatica
                        and destinos is not None
                    ):
                        faltas = []
                        if lyrics.precisa_upgrade_idioma(
                            local.language,
                            bilingue=local.bilingual,
                            automatica=local.traducao_automatica,
                            settings=settings,
                        ):
                            # Local fora do alvo (es+en): busca o alvo
                            # primeiro; sem candidata melhor, o local
                            # continua sendo a reserva de conversão.
                            faltas.append(False)
                        if destinos.lrc_embutida:
                            faltas.append(
                                bool(local.lrc)
                                and (
                                    not info.lyrics_text
                                    or lyrics.principal_bilingue_intercalada(local.lrc or "")
                                    or not _precisa_upgrade_bilingue(
                                        info.lyrics_text, info.lyrics_lang, settings
                                    )
                                )
                            )
                            if layout == "separadas" and info.lyrics_bilingual and not info.campo_traducao:
                                faltas.append(bool(local.campo_traducao))
                        if destinos.ttml_embutida and not info.ttml_text:
                            faltas.append(bool(local.ttml))
                        if (
                            destinos.lrc_arquivo
                            and not (await executores.rodar("scan", _estado_lrc, path))[0]
                        ):
                            faltas.append(bool(local.lrc))
                        if (
                            destinos.ttml_arquivo
                            and not (await executores.rodar("scan", _estado_ttml, path))[0]
                        ):
                            faltas.append(bool(local.ttml))
                        # Word-sync pedido e local só por linha: busca.
                        if getattr(settings, "lyrics_word_sync", False) and "<" not in (local.lrc or ""):
                            faltas = []
                        if faltas and all(faltas):
                            resultado = local
                    if resultado is None:
                        resposta = None
                        if api is not None and info.track_id:
                            resposta = await _resposta_tidal(info.track_id)
                        resultado = await _buscar_letra(info, resposta)
                        if force and not _force_resultado_pode_substituir(info, resultado, settings):
                            # Preserva o que já existe e ainda permite
                            # normalização/conversão local pela configuração.
                            resultado = local or lyrics.ResultadoLetra("", None, "")
                        if local is not None and local.bilingual and local.lrc:
                            # Busca vazia/monolíngue/automática não
                            # impede a conversão local bilíngue humana;
                            # automática local só entra com --force.
                            if (
                                (
                                    not resultado.bilingual
                                    or not resultado.lrc
                                    or getattr(resultado, "traducao_automatica", False)
                                )
                                and lyrics.nivel_resultado(resultado, settings)
                                <= lyrics.nivel_resultado(local, settings)
                                and (force or not local.traducao_automatica)
                            ):
                                # Nível maior da busca (PT automática
                                # opt-in sobre es+en) não cai p/ o local.
                                resultado = local
                        elif (
                            local is not None
                            and local.lrc
                            and not resultado.bilingual
                            and lyrics.tem_sincronia_palavra(info.lyrics_text)
                            and not getattr(settings, "lyrics_word_sync", False)
                        ):
                            resultado = local
                    plain, synced = resultado.plain, resultado.lrc or ""
                    ttml = str(getattr(resultado, "ttml", "") or "")
                    campo = str(getattr(resultado, "campo_traducao", "") or "")
                    texto_campo = str(getattr(resultado, "texto_traducao", "") or "")
                    if only_synced and not synced:
                        # Só sincronizada (padrão), como no download:
                        # plana, TTML sem tempos e campo sem principal
                        # sincronizada não gravam nem rebaixam a
                        # existente -- nem com --force.
                        plain = ""
                        if not lyrics.ttml_tem_tempos(ttml):
                            ttml = ""
                        campo = ""
                        texto_campo = ""
                    elif only_synced and not lyrics.ttml_tem_tempos(ttml):
                        ttml = ""  # TTML sem tempos não acompanha LRC
                    if destinos is not None and destinos.formato == "ttml" and not ttml:
                        # Só TTML: plana/LRC fora da matriz não entrega.
                        plain, synced = "", ""
                    # Proteção por destino, nunca rebaixar: embutida
                    # humana não é trocada sem --force (mesmo com .lrc
                    # automático ao lado), automática só sai por humana,
                    # .lrc bilíngue idem -- e destino ausente (embutida
                    # ou .lrc) pode ser preenchido sem bloquear o outro.
                    marca_audio = lyrics.tem_marca_traducao_automatica(info.comment)
                    _lrc_existe, marca_lrc, lrc_bilingue = (
                        await executores.rodar("scan", _estado_lrc, path)
                        if save_lrc
                        else (False, False, False)
                    )
                    _ttml_existe, marca_ttml, ttml_bilingue = (
                        await executores.rodar("scan", _estado_ttml, path)
                        if save_ttml
                        else (False, False, False)
                    )
                    humana = bool(
                        resultado.bilingual
                        and not getattr(resultado, "traducao_automatica", False)
                        and (plain or synced or ttml)
                    )
                    # Upgrade plana -> sincronizada (igual ao qobuz):
                    # existente sem sincronia sai pela sincronizada do
                    # provedor sem --force; bilíngue existente só sai
                    # por bilíngue (não rebaixa tradução boa) e plana
                    # nova nunca troca plana velha. Sem sincronizada
                    # encontrada, nada é apagado (cai nos ramos abaixo).
                    existente_plana = bool(info.lyrics_text and not lyrics.tem_sincronia(info.lyrics_text))
                    # Bilíngue humana não sai por automática nem por
                    # monolíngue; automática só sai por bilíngue.
                    upgrade_plana = bool(
                        existente_plana
                        and synced
                        and _preserva_traducao(
                            info.lyrics_bilingual,
                            marca_audio,
                            resultado,
                            humana,
                            idioma_atual=info.lyrics_lang,
                            settings=settings,
                        )
                    )
                    # MP3 com vários USLT: sem --force, a principal não
                    # é substituída (as outras versões ficam intactas).
                    multi_uslt = bool(not force and getattr(info, "uslt_quadros", 0) > 1)
                    if multi_uslt:
                        # Vários USLT = outros idiomas: sem --force,
                        # nenhuma conversão apaga quadro alheio.
                        upgrade_plana = False
                    # Upgrade de idioma: existente bilíngue fora do
                    # alvo (es+en) sai por candidata de nível maior
                    # (PT humana, ou PT automática com opt-in); nível
                    # igual/menor nunca troca sem --force.
                    # Nível por destino: automática PT (4) não sai por
                    # EN humana (3) em nenhum destino, e TTML/sidecar
                    # com tradução melhor que a principal fica.
                    nivel_candidata = lyrics.nivel_resultado(resultado, settings)
                    nivel_audio = _nivel_existente(
                        info.lyrics_lang,
                        bilingue=bool(info.lyrics_bilingual or info.campo_traducao),
                        automatica=marca_audio,
                        settings=settings,
                    )
                    nivel_ttml_embed = _nivel_existente(
                        _idioma_ttml(info.ttml_text),
                        bilingue=_ttml_bilingue(info.ttml_text),
                        automatica=_ttml_automatico(info.ttml_text),
                        settings=settings,
                    )
                    upgrade_idioma = bool(
                        synced
                        and resultado.bilingual
                        and lyrics.principal_bilingue_intercalada(synced)
                        and nivel_candidata > nivel_audio
                        and not multi_uslt
                    )
                    upgrade_idioma_ttml = bool(
                        ttml and resultado.bilingual and nivel_candidata > nivel_ttml_embed
                    )
                    upgrade_bilingue = bool(
                        synced
                        and resultado.bilingual
                        and lyrics.principal_bilingue_intercalada(synced)
                        and not lyrics.principal_bilingue_intercalada(info.lyrics_text)
                        and (humana or getattr(resultado, "local_existente", False))
                        and not multi_uslt
                    )
                    conversao_palavra = bool(
                        synced
                        and not getattr(settings, "lyrics_word_sync", False)
                        and lyrics.tem_sincronia_palavra(info.lyrics_text)
                        and not lyrics.tem_sincronia_palavra(synced)
                        and _preserva_traducao(
                            info.lyrics_bilingual,
                            marca_audio,
                            resultado,
                            humana,
                            idioma_atual=info.lyrics_lang,
                            settings=settings,
                        )
                        and not multi_uslt
                    )
                    escreve_lrc_embed = bool(
                        destinos
                        and destinos.lrc_embutida
                        and (plain or synced)
                        and (
                            force
                            or not info.lyrics_text
                            or (marca_audio and humana and nivel_candidata >= nivel_audio)
                            or upgrade_plana
                            or upgrade_bilingue
                            or upgrade_idioma
                            or conversao_palavra
                        )
                    )
                    ttml_sem_tempos = bool(info.ttml_text and not lyrics.ttml_tem_tempos(info.ttml_text))
                    escreve_ttml_embed = bool(
                        destinos
                        and destinos.ttml_embutida
                        and ttml
                        and (
                            force
                            or not info.ttml_text
                            or upgrade_idioma_ttml
                            or (
                                _ttml_automatico(info.ttml_text)
                                and humana
                                and nivel_candidata >= nivel_ttml_embed
                            )
                            or (
                                ttml_sem_tempos
                                and lyrics.ttml_tem_tempos(ttml)
                                and _preserva_traducao(
                                    _ttml_bilingue(info.ttml_text),
                                    _ttml_automatico(info.ttml_text),
                                    resultado,
                                    humana,
                                    idioma_atual=_idioma_ttml(info.ttml_text),
                                    settings=settings,
                                )
                            )
                        )
                    )
                    if not escreve_lrc_embed and info.lyrics_text:
                        # Campo acompanha a principal preservada, nunca
                        # outra versão da busca (devin #174).
                        derivado_campo = _resultado_local_existente(info, path, settings, forcar=force)
                        if derivado_campo is not None:
                            campo = derivado_campo.campo_traducao
                            texto_campo = derivado_campo.texto_traducao
                    escreve_campo = bool(
                        layout == "separadas"
                        and destinos
                        and destinos.lrc_embutida
                        and campo
                        and texto_campo
                        and (
                            escreve_lrc_embed
                            or force
                            or not info.campo_traducao
                            or (marca_audio and humana and nivel_candidata >= nivel_audio)
                        )
                    )
                    escreve_embed = bool(escreve_lrc_embed or escreve_ttml_embed or escreve_campo)
                    resultado_local = bool(getattr(resultado, "local_existente", False))
                    local_lrc_pode_gravar = not resultado_local or _sidecar_local_pode_substituir(
                        info, resultado, settings, ".lrc"
                    )
                    local_ttml_pode_gravar = not resultado_local or _sidecar_local_pode_substituir(
                        info, resultado, settings, ".ttml"
                    )
                    sidecar_atual = (
                        await executores.rodar("scan", _ler_sidecar_letra, path, ".lrc")
                        if save_lrc and _lrc_existe
                        else ""
                    )
                    _la_pre = re.search(r"^\[la:([^\]]+)\]", sidecar_atual, re.IGNORECASE | re.MULTILINE)
                    _idioma_lrc_pre = _la_pre.group(1).strip() if _la_pre else info.lyrics_lang
                    _upgrade_lrc = bool(
                        sidecar_atual.lstrip().startswith("[by:")
                        and resultado.bilingual
                        and nivel_candidata
                        > _nivel_existente(
                            _idioma_lrc_pre,
                            bilingue=lrc_bilingue,
                            automatica=marca_lrc,
                            settings=settings,
                        )
                    )
                    sidecar_lrc_candidato_pode_gravar = (
                        not (save_lrc and _lrc_existe and lrc_bilingue and not marca_lrc)
                        or _lrc_cobre_texto_existente(synced, sidecar_atual)
                        or (_upgrade_lrc and _lrc_cobre_original(synced, sidecar_atual))
                    )
                    # Texto do destino .lrc pode divergir da candidata
                    # dos outros destinos (conversão local abaixo).
                    lrc_arquivo_texto = synced
                    lrc_arquivo_fonte = resultado.source
                    lrc_arquivo_idioma = resultado.language
                    lrc_arquivo_automatica = bool(getattr(resultado, "traducao_automatica", False))
                    _la_sidecar = re.search(r"^\[la:([^\]]+)\]", sidecar_atual, re.IGNORECASE | re.MULTILINE)
                    idioma_lrc_atual = _la_sidecar.group(1).strip() if _la_sidecar else info.lyrics_lang
                    escreve_lrc = bool(
                        save_lrc
                        and local_lrc_pode_gravar
                        and sidecar_lrc_candidato_pode_gravar
                        and synced
                        and (
                            force
                            or not _lrc_existe
                            or (
                                marca_lrc
                                and humana
                                and nivel_candidata
                                >= _nivel_existente(
                                    idioma_lrc_atual,
                                    bilingue=lrc_bilingue,
                                    automatica=marca_lrc,
                                    settings=settings,
                                )
                            )
                            or (
                                _lrc_existe
                                and not lyrics.tem_sincronia(sidecar_atual)
                                and _preserva_traducao(
                                    lrc_bilingue,
                                    marca_lrc,
                                    resultado,
                                    humana,
                                    idioma_atual=idioma_lrc_atual,
                                    settings=settings,
                                )
                            )
                            or (
                                _lrc_existe
                                and resultado.bilingual
                                and lyrics.principal_bilingue_intercalada(synced)
                                and not lyrics.principal_bilingue_intercalada(sidecar_atual)
                                and (sidecar_atual.lstrip().startswith("[by:") or marca_lrc or force)
                                and (
                                    humana
                                    or (
                                        getattr(resultado, "local_existente", False)
                                        and not resultado.traducao_automatica
                                    )
                                    or marca_lrc
                                    or force
                                )
                            )
                            or (_lrc_existe and _upgrade_lrc)
                            or (
                                _lrc_existe
                                and (sidecar_atual.lstrip().startswith("[by:") or force)
                                and not getattr(settings, "lyrics_word_sync", False)
                                and lyrics.tem_sincronia_palavra(sidecar_atual)
                                and not lyrics.tem_sincronia_palavra(synced)
                                and (
                                    humana
                                    or marca_lrc
                                    or force
                                    or getattr(resultado, "local_existente", False)
                                )
                            )
                        )
                    )
                    if (
                        not escreve_lrc
                        and force
                        and save_lrc
                        and _lrc_existe
                        and not sidecar_lrc_candidato_pode_gravar
                        and local is not None
                        and local.lrc
                        and not resultado_local
                        and not getattr(settings, "lyrics_word_sync", False)
                        and lyrics.tem_sincronia_palavra(sidecar_atual)
                        and not lyrics.tem_sincronia_palavra(local.lrc)
                        and _sidecar_local_pode_substituir(info, local, settings, ".lrc")
                    ):
                        # Candidata de rede omitiu versos do .lrc: ela
                        # segue nos outros destinos, mas a conversão
                        # local (palavra -> linha) ainda vale só para
                        # este sidecar no --force. Converte o próprio
                        # sidecar, não a embutida: tempos ajustados,
                        # ordem e cabeçalhos dele ficam; [by:]/[la:]
                        # saem do texto porque o gravador os repõe.
                        # Valida e converte o conteúdo integral: a
                        # leitura truncada de sidecar_atual apagaria
                        # versos após 262.144 caracteres ao regravar.
                        completo = await executores.rodar("scan", _ler_sidecar_letra_inteiro, path, ".lrc")
                        if completo and _lrc_cobre_texto_existente(local.lrc, completo):
                            escreve_lrc = True
                            convertido = lyrics.remover_sincronia_palavra(completo.removeprefix("\ufeff"))
                            fonte_sidecar = re.search(
                                r"^\[by:([^\]]+)\]", convertido, re.IGNORECASE | re.MULTILINE
                            )
                            idioma_sidecar = re.search(
                                r"^\[la:([^\]]+)\]", convertido, re.IGNORECASE | re.MULTILINE
                            )
                            lrc_arquivo_texto = re.sub(
                                r"^\[(?:by|la):[^\]]*\]\s*\n?",
                                "",
                                convertido,
                                flags=re.IGNORECASE | re.MULTILINE,
                            )
                            lrc_arquivo_fonte = (
                                fonte_sidecar.group(1).strip() if fonte_sidecar else local.source
                            )
                            lrc_arquivo_idioma = (
                                idioma_sidecar.group(1).strip() if idioma_sidecar else local.language
                            )
                            lrc_arquivo_automatica = bool(local.traducao_automatica)
                    ttml_sidecar_texto = (
                        await executores.rodar("scan", _ler_sidecar_letra, path, ".ttml")
                        if save_ttml and _ttml_existe
                        else ""
                    )
                    nivel_ttml_sidecar = _nivel_existente(
                        _idioma_ttml(ttml_sidecar_texto),
                        bilingue=ttml_bilingue,
                        automatica=marca_ttml,
                        settings=settings,
                    )
                    upgrade_idioma_ttml_sidecar = bool(
                        ttml
                        and resultado.bilingual
                        and nivel_candidata > nivel_ttml_sidecar
                        and _fonte_ttml_sidecar(ttml_sidecar_texto)
                    )
                    escreve_ttml = bool(
                        save_ttml
                        and local_ttml_pode_gravar
                        and ttml
                        and (
                            force
                            or not _ttml_existe
                            or upgrade_idioma_ttml_sidecar
                            or (marca_ttml and humana and nivel_candidata >= nivel_ttml_sidecar)
                            or (
                                _ttml_existe
                                and lyrics.ttml_tem_tempos(ttml)
                                and not await executores.rodar("scan", _sidecar_sincronizado, path, ".ttml")
                                and _preserva_traducao(
                                    ttml_bilingue,
                                    marca_ttml,
                                    resultado,
                                    humana,
                                    idioma_atual=_idioma_ttml(ttml_sidecar_texto),
                                    settings=settings,
                                )
                            )
                        )
                        and not (
                            marca_audio
                            and not force
                            and not upgrade_idioma_ttml_sidecar
                            and _ttml_existe
                            and not marca_ttml
                        )
                    )
                    upgrade_automatica = bool(
                        humana
                        and (
                            (marca_audio and escreve_embed)
                            or (marca_lrc and escreve_lrc)
                            or (marca_ttml and escreve_ttml)
                        )
                    )
                    migra_layout = bool(
                        force
                        and not escreve_embed
                        and not escreve_lrc
                        and not escreve_ttml
                        and info.lyrics_text
                        and lyrics.tem_sincronia(info.lyrics_text)
                    )
                    if migra_layout:
                        from tidal_dl.letras.layout import prever_migracao_arquivo

                        migra_layout = await executores.rodar(
                            "scan",
                            prever_migracao_arquivo,
                            path,
                            layout,
                            word_sync=bool(getattr(settings, "lyrics_word_sync", False)),
                        )
                    if migra_layout:
                        stats["found"] += 1
                        categorias["destinos"] += 1
                        if dry:
                            stats["simulados"] += 1
                            bloco(
                                titulo,
                                index,
                                "alterado",
                                f"layout da tradução seria migrado p/ {layout} (--force)",
                                antes=_descricao_atual(info),
                            )
                        else:

                            async def _migrar_layout() -> None:
                                from tidal_dl.letras.layout import aplicar_layout_arquivo

                                snap = (
                                    await asyncio.to_thread(diario.snapshot, path)
                                    if diario is not None
                                    else None
                                )
                                mudou = await asyncio.to_thread(
                                    aplicar_layout_arquivo,
                                    path,
                                    layout,
                                    forcar=True,
                                    word_sync=bool(getattr(settings, "lyrics_word_sync", False)),
                                )
                                if mudou:
                                    if diario is not None:
                                        await asyncio.to_thread(diario.record, snap)
                                    stats["updated"] += 1

                            await _gravar_sem_cancelar(index, _migrar_layout)
                            bloco(
                                titulo,
                                index,
                                "alterado",
                                f"layout da tradução migrado p/ {layout} (--force)",
                                antes=_descricao_atual(info),
                            )
                    elif (
                        (marca_audio or marca_lrc or marca_ttml)
                        and not escreve_embed
                        and not escreve_lrc
                        and not escreve_ttml
                    ):
                        stats["skipped"] += 1
                        status = "traducao_automatica_mantida"
                        bloco(
                            titulo,
                            index,
                            "inalterado",
                            "tradução automática mantida: nenhuma tradução "
                            "humana encontrada (nada rebaixado)",
                        )
                    elif not plain and not synced and not ttml:
                        stats["missing"] += 1
                        status = "sem_letra"
                        if only_synced and resultado.plain:
                            bloco(
                                titulo,
                                index,
                                "atencao",
                                "só letra plana encontrada e "
                                "only_synced_lyrics (só sincronizada) "
                                "está ligado; nada gravado"
                                + ("; letra existente mantida" if info.lyrics_text or info.ttml_text else ""),
                            )
                        elif info.lyrics_text or info.ttml_text:
                            bloco(
                                titulo,
                                index,
                                "atencao",
                                "nenhum provedor encontrou letra; letra existente mantida",
                            )
                        else:
                            bloco(titulo, index, "atencao", "nenhum provedor encontrou letra")
                    elif not escreve_embed and not escreve_lrc and not escreve_ttml:
                        stats["found"] += 1
                        stats["skipped"] += 1
                        status = "sem_gravar"
                        bloco(
                            titulo,
                            index,
                            "atencao",
                            "MP3 com várias letras: nada substituído sem --force"
                            if multi_uslt
                            else "letra encontrada, mas nenhum destino "
                            "formato/local pede gravação nova; nada gravado",
                            agora=_descricao_nova(resultado, plain, synced, ttml),
                            motivo=(
                                ""
                                if multi_uslt
                                else "nenhuma tradução bilíngue encontrada; existente mantida"
                                if info.lyrics_text and not resultado.bilingual
                                else "embed_lyrics/save_lrc legados desligados"
                            ),
                        )
                    else:
                        stats["found"] += 1
                        if upgrade_plana and escreve_lrc_embed:
                            categorias["plana_sincronizada"] += 1
                        elif upgrade_automatica:
                            categorias["humana"] += 1
                        elif not info.lyrics_text and not info.ttml_text:
                            categorias["novas"] += 1
                        else:
                            categorias["destinos"] += 1
                        antes = _descricao_atual(info)
                        nomes_destino = _nomes_destinos_saida(
                            lrc_embutida=escreve_lrc_embed,
                            campo_traducao=campo if escreve_campo else "",
                            ttml_embutido=escreve_ttml_embed,
                            lrc_arquivo=escreve_lrc,
                            ttml_arquivo=escreve_ttml,
                        )
                        agora = _descricao_nova(
                            resultado,
                            plain,
                            synced,
                            ttml,
                            destinos_saida=nomes_destino,
                        )
                        if dry:
                            stats["simulados"] += 1
                            destino = " + ".join(nomes_destino)
                            bloco(
                                titulo,
                                index,
                                "alterado",
                                (
                                    "letra sem sincronia seria substituída "
                                    f"por sincronizada (gravaria {destino})"
                                    if upgrade_plana and escreve_lrc_embed
                                    else "tradução automática seria trocada por humana"
                                    if upgrade_automatica
                                    else "tradução seria atualizada para o idioma alvo"
                                    if upgrade_idioma
                                    else f"letra seria gravada ({destino})"
                                ),
                                antes=antes,
                                agora=agora,
                            )
                        else:

                            async def _escrever_letra() -> None:
                                snap = await asyncio.to_thread(_snapshot, info, path)
                                if escreve_embed:
                                    await asyncio.to_thread(
                                        _gravar_sessao,
                                        info,
                                        path,
                                        plain if escreve_lrc_embed else "",
                                        synced if escreve_lrc_embed else "",
                                        resultado.source
                                        if escreve_lrc_embed or not info.lyrics_text
                                        else info.lyrics_source,
                                        resultado.language
                                        if escreve_lrc_embed or not info.lyrics_text
                                        else info.lyrics_lang or "unknown",
                                        resultado.bilingual
                                        if escreve_lrc_embed or not info.lyrics_text
                                        else info.lyrics_bilingual,
                                        bool(getattr(resultado, "traducao_automatica", False))
                                        if escreve_lrc_embed or not info.lyrics_text
                                        else marca_audio,
                                        ttml=ttml if escreve_ttml_embed else info.ttml_text,
                                        campo_traducao=campo if escreve_campo else info.campo_traducao,
                                        texto_traducao=(
                                            texto_campo if escreve_campo else info.texto_traducao
                                        ),
                                        ttml_arquivo=bool(escreve_ttml),
                                        gravar_principal=escreve_lrc_embed,
                                        layout=layout,
                                        forcar=force,
                                        word_sync=bool(getattr(settings, "lyrics_word_sync", False)),
                                    )
                                if escreve_lrc:
                                    lrc_path = os.path.splitext(path)[0] + ".lrc"
                                    await asyncio.to_thread(
                                        _gravar_lrc,
                                        lrc_path,
                                        lrc_arquivo_texto,
                                        lrc_arquivo_fonte,
                                        lrc_arquivo_idioma,
                                        lrc_arquivo_automatica,
                                    )
                                if escreve_ttml:
                                    await asyncio.to_thread(
                                        _gravar_ttml,
                                        os.path.splitext(path)[0] + ".ttml",
                                        ttml,
                                        _fonte_ttml_saida(info, resultado, ttml),
                                    )
                                if diario is not None:
                                    depois = await asyncio.to_thread(_estado_depois, info)
                                    await asyncio.to_thread(diario.record, snap, depois)
                                stats["updated"] += 1

                            await _gravar_sem_cancelar(index, _escrever_letra)
                            bloco(
                                titulo,
                                index,
                                "alterado",
                                (
                                    "letra sem sincronia substituída por sincronizada"
                                    if upgrade_plana and escreve_lrc_embed
                                    else "tradução automática trocada por humana"
                                    if upgrade_automatica
                                    else "tradução atualizada para o idioma alvo"
                                    if upgrade_idioma
                                    else "letra atualizada"
                                ),
                                antes=antes,
                                agora=agora,
                            )
            except asyncio.CancelledError:
                raise  # timeout do executar decide o bloco (gravou ou não)
            except Exception as exc:
                stats["failed"] += 1
                status = "falha"
                bloco(os.path.basename(path), index, "erro", str(exc), [("Arquivo", path)])
            if progresso is not None:
                progresso.record(path, status)

        async def executar(indice: int, path: str) -> None:
            # Teto por faixa igual ao qobuz (300 s) p/ a busca: faixa
            # travada vira bloco de erro e as próximas continuam. Se a
            # gravação já começou, ela e o diário terminam (sem timeout
            # cancelando entre gravar e registrar p/ --undo).
            numero = indice + 1
            tarefa = asyncio.ensure_future(processar(numero, path))
            prontas, _pendentes = await asyncio.wait({tarefa}, timeout=_TIMEOUT_FAIXA_S)
            if tarefa in prontas:
                tarefa.result()
                return
            if numero in _gravando:
                await tarefa
                return
            tarefa.cancel()
            try:
                await tarefa
            except asyncio.CancelledError:
                pass
            _metas.setdefault(numero, {"pasta": os.path.dirname(path)})
            nome = os.path.splitext(os.path.basename(path))[0]
            if numero in _gravou:
                bloco(nome, numero, "alterado", "letra gravada após o prazo; desfazer registrado")
                if progresso is not None:
                    progresso.record(path, "ok")
                return
            stats["failed"] += 1
            bloco(
                nome,
                numero,
                "erro",
                f"tempo esgotado nesta faixa ({int(_TIMEOUT_FAIXA_S)}s); nada gravado nela",
            )
            if progresso is not None:
                progresso.record(path, "falha")

        try:
            # Pool com backpressure via run_limited (workers fixos +
            # fila limitada, sem tarefa/coroutine por arquivo). Falha
            # de arquivo já vira stats/bloco dentro de processar;
            # exceção que escapa dele (ex.: BrokenPipeError ao imprimir
            # o bloco, com o leitor do pipe fechado) é fatal via
            # is_fatal do pool do ultra-core 0.9.1: cancela os
            # arquivos ainda na fila em vez de continuar gravando
            # sem conseguir imprimir, e sobe aqui. Ctrl+C idem, como
            # KeyboardInterrupt (130). Import tardio: o downloader é
            # pesado e o CLI já importa os retroativos sob demanda.
            from tidal_dl.downloads.downloader import run_limited  # noqa: PLC0415

            await run_limited(files, executar, workers)
        except KeyboardInterrupt:
            ui.warn("Interrompido. Rode de novo com --resume para continuar.")
            return 130
        if diario is not None:
            diario.fechar()
        if progresso is not None:
            progresso.finish()
        atualizados = stats["simulados"] if dry else stats["updated"]
        if refazer:
            linhas_resumo = [
                ui.LinhaResumo(
                    "Arquivos analisados",
                    len(files),
                    "faixas .flac/.m4a/.mp3/.mp4 encontradas na pasta",
                    tom="cinza",
                ),
                ui.LinhaResumo(
                    "Atualizados",
                    atualizados,
                    "pausas ♪ ♪ ♪ recalculadas",
                    tom="verde" if atualizados else "cinza",
                ),
                ui.LinhaResumo(
                    "Sem alterações",
                    stats["unchanged_pausas"],
                    "nada a refazer",
                    tom="cinza",
                ),
                ui.LinhaResumo(
                    "Erros",
                    stats["failed"],
                    "falhas ao processar a faixa",
                    tom="vermelho" if stats["failed"] else "cinza",
                ),
            ]
        else:
            # Resumo conciso do qobuz: analisados, atualizados, sem
            # alterações, sem letra/com falha e erros.
            linhas_resumo = [
                ui.LinhaResumo(
                    "Arquivos analisados",
                    len(files),
                    "faixas .flac/.m4a/.mp3/.mp4 encontradas na pasta",
                    tom="cinza",
                ),
                ui.LinhaResumo(
                    "Atualizados",
                    atualizados,
                    "faixas com letra inserida ou alterada",
                    tom="verde" if atualizados else "cinza",
                ),
                ui.LinhaResumo(
                    "Sem alterações",
                    stats["skipped"],
                    "faixas cuja letra já estava como deveria",
                    tom="cinza",
                ),
                ui.LinhaResumo(
                    "Sem letra / com falha",
                    stats["missing"],
                    "nenhuma fonte tinha letra sincronizada",
                    tom="amarelo" if stats["missing"] else "cinza",
                ),
                ui.LinhaResumo(
                    "Erros",
                    stats["failed"],
                    "falhas ao processar a faixa",
                    tom="vermelho" if stats["failed"] else "cinza",
                ),
            ]
        blocos_resumo: list = [
            ap.resumo(
                "Resumo",
                linhas_resumo,
                conclusao=(
                    "Simulação concluída: nada foi gravado." if dry else "Verificação de letras concluída."
                ),
                status_conclusao="erro" if stats["failed"] else "alterado",
                comando="mesmo comando, sem --dry-run" if dry and atualizados else "",
                rotulo_comando="Para aplicar de verdade",
            )
        ]
        rotulos_categoria = [
            ("plana_sincronizada", "texto simples → sincronizada"),
            ("humana", "tradução automática → humana"),
            ("novas", "letras novas"),
            ("destinos", "destinos completados"),
            ("pausas", "pausas refeitas"),
        ]
        detalhes_categoria = [
            ui.LinhaResumo(rotulo, categorias[chave], tom="verde")
            for chave, rotulo in rotulos_categoria
            if categorias[chave]
        ]
        if detalhes_categoria:
            blocos_resumo.append(ap.titulo_secao("Letras (o que houve em cada faixa)"))
            blocos_resumo.append(ap.pares(detalhes_categoria))
        if diario is not None and diario.recorded:
            blocos_resumo.append(
                ap.comando_sugerido(
                    "tidal-dl lyrics --undo",
                    rotulo="Para desfazer",
                    sufixo=f"({diario.recorded} arquivo(s) guardados)",
                )
            )
        ui.blank()
        ap.emitir(*blocos_resumo)
        return 1 if stats["failed"] else 0
    finally:
        if buscador is not None:
            buscador.fechar()
        if own_http and http is not None:
            await http.aclose()


def _gravar_ttml(path: str, ttml: str, source: str = "") -> None:
    """Sidecar ``.ttml`` integral, com origem em comentário XML válido."""
    fonte = re.sub(r"[^A-Za-z0-9_. -]", "", str(source or "")).strip()
    if fonte and not _fonte_ttml_sidecar(ttml):
        marca = f"<!-- tidal-dl-ultra:source={fonte} -->\n"
        inicio_declaracao = len(ttml) - len(ttml.lstrip("\ufeff \t\r\n"))
        tem_declaracao = ttml[inicio_declaracao:].startswith("<?xml")
        inicio_xml = ttml.find("?>", inicio_declaracao) if tem_declaracao else -1
        if inicio_xml >= 0:
            pos = inicio_xml + 2
            ttml = ttml[:pos] + "\n" + marca + ttml[pos:].lstrip("\r\n")
        else:
            ttml = marca + ttml
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(ttml if ttml.endswith("\n") else ttml + "\n")


def _gravar_lrc(
    path: str, synced: str, source: str = "", language: str = "", traducao_automatica: bool = False
) -> None:
    """``.lrc`` com cabeçalho [by:]/[la:] e marcas normalizadas (núcleo)."""
    conteudo = lyrics.conteudo_arquivo_lrc(synced, source, language, traducao_automatica)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(conteudo if conteudo.endswith("\n") else conteudo + "\n")
