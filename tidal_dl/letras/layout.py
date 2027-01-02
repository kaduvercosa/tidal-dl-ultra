"""Layout da tradução: juntas (padrão) ou separadas, nunca duplicadas.

Desenho do Eduardo (2027-01-01, substitui o campo extra):

- ``lyrics_translation_layout = juntas`` (padrão): a principal
  ``LYRICS`` é a LRC bilíngue intercalada original/tradução no mesmo
  timestamp (o que o Neutron lê) e **não** há campo ``LYRICS-<LANG>``
  duplicando a tradução.
- ``lyrics_translation_layout = separadas``: ``LYRICS`` guarda só o
  original sincronizado e ``LYRICS-<LANG>`` guarda só a tradução
  sincronizada; a principal não traz tradução.
- Compatibilidade: ``lyrics_separate_translation = true`` equivale a
  ``separadas`` e ``false`` a ``juntas``; quando as duas chaves estão
  no config.ini, ``lyrics_translation_layout`` vence.

Matriz formato x local (sem duplicar dentro do mesmo destino):

- LRC embutida segue o layout (juntas na principal, ou original +
  campo nas separadas).
- Sidecar ``.lrc`` é um arquivo só: segue juntas nos dois layouts
  (a tradução não se perde nem ganha arquivo novo); com
  ``lyrics_location = ambos`` ele repete o destino arquivo da matriz,
  como a principal já repetia.
- TTML (embutido ou ``.ttml``) segue a estrutura própria do formato,
  original e tradução no mesmo documento, nos dois layouts.

Migração de arquivo existente só com ``--force``: juntas remove só o
campo que é duplicata exata da tradução já intercalada (ou intercala
principal monolíngue + campo e então remove a duplicata); separadas
tira a tradução da principal p/ o campo. Alternativa diferente,
outro idioma, multivalor e word-sync só no campo são preservados --
sem prova exata, nada é apagado. Sem ``--force`` o existente não é
reescrito à toa.

``UNSYNCEDLYRICS`` novo não é gravado em nenhum caminho; o existente
só sai quando há substituta sincronizada segura (principal
sincronizada gravada) e o valor guardado é plano.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from typing import Any

JUNTAS = "juntas"
SEPARADAS = "separadas"
LAYOUTS = (JUNTAS, SEPARADAS)

_MARCA_LINHA = re.compile(r"^\s*((?:\[\d{1,3}:\d{2}(?:[.:]\d+)?\])+)\s*(.*)$")
_MARCA_TEMPO = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d+))?\]")
_MARCA_PALAVRA = re.compile(r"<\d{1,3}:\d{2}(?:[.:]\d+)?>")
_MARCA_OFFSET = re.compile(r"^\s*\[offset:\s*([+-]?\d+)\s*\]\s*$", re.IGNORECASE | re.MULTILINE)


def normalizar_layout(valor: Any) -> str:
    """``juntas``/``separadas`` normalizado; inválido é erro claro."""
    texto = str(valor or "").strip().lower()
    if texto in LAYOUTS:
        return texto
    raise ValueError(f"lyrics_translation_layout inválido: {valor!r} (valores: juntas, separadas)")


def resolver_layout(origem: Any = None) -> str:
    """Layout efetivo de settings/args/dict (padrão juntas).

    ``lyrics_translation_layout`` explícito vence; sem ele,
    ``lyrics_separate_translation`` decide (true = separadas).
    """
    if isinstance(origem, dict):
        layout = origem.get("lyrics_translation_layout")
        separada = origem.get("lyrics_separate_translation")
    else:
        layout = getattr(origem, "lyrics_translation_layout", None)
        separada = getattr(origem, "lyrics_separate_translation", None)
    if layout is not None and str(layout).strip():
        return normalizar_layout(layout)
    if separada is not None:
        if isinstance(separada, str):
            return SEPARADAS if separada.strip().lower() in ("true", "1", "yes", "sim", "on") else JUNTAS
        return SEPARADAS if separada else JUNTAS
    return JUNTAS


def _offset_ms(texto: Any) -> int:
    casamento = _MARCA_OFFSET.search(str(texto or ""))
    return int(casamento.group(1)) if casamento else 0


def _linha_offset(texto: Any) -> str:
    casamento = _MARCA_OFFSET.search(str(texto or ""))
    return casamento.group(0).strip() if casamento else ""


def _com_offset(texto: str, origem: Any) -> str:
    """Prepende o ``[offset:]`` de ``origem`` (tempos crus preservados)."""
    linha = _linha_offset(origem)
    if linha and not _linha_offset(texto):
        return linha + "\n" + texto
    return texto


def _linhas(texto: Any) -> list[tuple[tuple[int, ...], str, str]]:
    """``[(tempos_ms_efetivos, texto_util, linha_crua)]`` sincronizadas.

    Tempos já incluem o ``[offset:]`` global: principal e campo com
    offsets diferentes comparam pelo tempo que o player mostra.
    """
    offset = _offset_ms(texto)
    resultado = []
    for bruta in str(texto or "").splitlines():
        casamento = _MARCA_LINHA.match(bruta.rstrip())
        if not casamento:
            continue
        tempos = tuple(
            int(m.group(1)) * 60000
            + int(m.group(2)) * 1000
            + int((m.group(3) or "0").ljust(3, "0")[:3])
            + offset
            for m in _MARCA_TEMPO.finditer(casamento.group(1))
        )
        util = _MARCA_PALAVRA.sub("", casamento.group(2)).strip()
        if util:
            resultado.append((tempos, util, bruta.rstrip()))
    return resultado


def tem_sincronia(texto: Any) -> bool:
    return bool(_linhas(texto))


def _chave_linha(linha: tuple[tuple[int, ...], str, str]) -> tuple[tuple[int, ...], str]:
    return (linha[0], linha[1])


def campo_e_duplicata_exata(principal: Any, campo: Any, *, word_sync: bool = False) -> bool:
    """Campo é exatamente a tradução já intercalada na principal?

    Cada linha do campo (timestamp + texto) aparece na principal como
    linha excedente do mesmo timestamp, e a principal continua com o
    original. Word-sync só no campo (principal por linha) não é
    duplicata exata quando ``word_sync`` está ligado: preserva.
    """
    linhas_principal = _linhas(principal)
    linhas_campo = _linhas(campo)
    if not linhas_principal or not linhas_campo:
        return False
    if word_sync and _MARCA_PALAVRA.search(str(campo or "")):
        # Marcas do campo precisam estar representadas linha a linha
        # na principal; marca só no original não protege a tradução.
        brutas = Counter(linha.strip() for linha in str(principal or "").splitlines() if linha.strip())
        for bruta in str(campo or "").splitlines():
            if not bruta.strip():
                continue
            if brutas[bruta.strip()] <= 0:
                return False
            brutas[bruta.strip()] -= 1
    disponiveis = Counter(_chave_linha(linha) for linha in linhas_principal)
    for linha in linhas_campo:
        chave = _chave_linha(linha)
        if disponiveis[chave] <= 0:
            return False
        disponiveis[chave] -= 1
    # Sobra original sincronizado depois de tirar a tradução.
    return sum(disponiveis.values()) >= 1


def _linhas_sem_tempo(texto: Any) -> list[str]:
    """Linhas não cronometradas (verso falado/metadado), sem offset."""
    resultado = []
    for bruta in str(texto or "").splitlines():
        if not bruta.strip() or _MARCA_LINHA.match(bruta.rstrip()):
            continue
        if _MARCA_OFFSET.match(bruta.strip()):
            continue
        resultado.append(bruta.rstrip())
    return resultado


def separar_principal(principal: Any, campo: Any = "") -> tuple[str, str] | None:
    """``(original, tradução)`` da principal intercalada, ou ``None``.

    Com o campo conhecido, a tradução é exatamente ele (removido da
    principal linha a linha); sem campo, a 2ª linha de cada timestamp
    pareado é a tradução. Sem pareamento inequívoco, ``None`` --
    nada é inventado nem perdido.
    """
    linhas = _linhas(principal)
    if not linhas:
        return None
    if campo and campo_e_duplicata_exata(principal, campo):
        restantes = Counter(_chave_linha(linha) for linha in _linhas(campo))
        sem_tempo_campo = Counter(_linhas_sem_tempo(campo))
        # Reconstrói na ordem de origem: sai a tradução cronometrada e
        # a sem timestamp comprovadamente do campo; o resto fica no lugar.
        iter_linhas = iter(linhas)
        original = []
        for bruta in str(principal or "").splitlines():
            if not bruta.strip() or _MARCA_OFFSET.match(bruta.strip()):
                continue
            if _MARCA_LINHA.match(bruta.rstrip()):
                linha = next(iter_linhas, None)
                if linha is None:
                    original.append(bruta.rstrip())
                    continue
                chave = _chave_linha(linha)
                if restantes[chave] > 0:
                    restantes[chave] -= 1
                    continue
                original.append(linha[2])
            elif sem_tempo_campo[bruta.rstrip()] > 0:
                sem_tempo_campo[bruta.rstrip()] -= 1
            else:
                original.append(bruta.rstrip())
        if not any(_MARCA_LINHA.match(linha) for linha in original):
            return None
        return _com_offset("\n".join(original), principal), str(campo).strip()
    if campo:
        return None
    grupos: dict[tuple[int, ...], list[tuple[tuple[int, ...], str, str]]] = {}
    ordem: list[tuple[int, ...]] = []
    for linha in linhas:
        if linha[0] not in grupos:
            grupos[linha[0]] = []
            ordem.append(linha[0])
        grupos[linha[0]].append(linha)
    if not any(len(grupo) == 2 for grupo in grupos.values()):
        return None
    if any(len(grupo) > 2 for grupo in grupos.values()):
        return None
    traducao = [grupos[tempos][1][2] for tempos in ordem if len(grupos[tempos]) == 2]
    if not traducao:
        return None
    # Original na ordem de origem, sem mover verso sem timestamp.
    vistos: Counter = Counter()
    iter_linhas = iter(linhas)
    original = []
    for bruta in str(principal or "").splitlines():
        if not bruta.strip() or _MARCA_OFFSET.match(bruta.strip()):
            continue
        if _MARCA_LINHA.match(bruta.rstrip()):
            linha = next(iter_linhas, None)
            if linha is None:
                original.append(bruta.rstrip())
                continue
            vistos[linha[0]] += 1
            if vistos[linha[0]] == 2 and len(grupos[linha[0]]) == 2:
                continue
            original.append(linha[2])
        else:
            original.append(bruta.rstrip())
    return _com_offset("\n".join(original), principal), _com_offset("\n".join(traducao), principal)


def juntar_principal(original: Any, campo: Any) -> str | None:
    """Principal intercalada de original + campo (mesmos timestamps).

    Só com pareamento exato de timestamp p/ cada linha do campo;
    timestamp divergente devolve ``None`` (quem chama decide o
    pareamento por ordem do ``--force`` com contagens iguais).
    """
    linhas_original = _linhas(original)
    linhas_campo = _linhas(campo)
    if not linhas_original or not linhas_campo:
        return None
    tempos_original = {linha[0] for linha in linhas_original}
    if any(linha[0] not in tempos_original for linha in linhas_campo):
        return None
    if len(linhas_campo) > len(linhas_original):
        return None
    diferenca = _offset_ms(campo) - _offset_ms(original)
    if diferenca and _MARCA_PALAVRA.search(str(campo or "")):
        return None  # deslocar marcas por palavra não é inequívoco

    def _deslocada(crua: str) -> str:
        if not diferenca:
            return crua

        def _troca(m: re.Match) -> str:
            total = (
                int(m.group(1)) * 60000
                + int(m.group(2)) * 1000
                + int((m.group(3) or "0").ljust(3, "0")[:3])
                + diferenca
            )
            total = max(total, 0)
            return f"[{total // 60000:02d}:{(total // 1000) % 60:02d}.{total % 1000:03d}]"

        casamento = _MARCA_LINHA.match(crua)
        if not casamento:
            return crua
        return _MARCA_TEMPO.sub(_troca, casamento.group(1)) + casamento.group(2)

    por_tempo: dict[tuple[int, ...], list[str]] = {}
    for linha in linhas_campo:
        por_tempo.setdefault(linha[0], []).append(_deslocada(linha[2]))
    resultado = []
    iter_linhas = iter(linhas_original)
    for bruta in str(original or "").splitlines():
        if not bruta.strip() or _MARCA_OFFSET.match(bruta.strip()):
            continue
        if _MARCA_LINHA.match(bruta.rstrip()):
            linha_junta = next(iter_linhas, None)
            resultado.append(linha_junta[2] if linha_junta else bruta.rstrip())
            if linha_junta:
                linha = linha_junta
                fila = por_tempo.get(linha[0])
                if fila:
                    resultado.append(fila.pop(0))
        else:
            resultado.append(bruta.rstrip())
    if any(por_tempo.values()):
        return None
    resultado += _linhas_sem_tempo(campo)
    return _com_offset("\n".join(resultado), original)


def aplicar_layout_resultado(resultado: Any, layout: str) -> Any:
    """Aplica o layout num ``ResultadoLetra`` antes de gravar.

    Juntas: campo sai do resultado (a principal já é a intercalada;
    se ela ainda é só original com campo, intercala). Separadas: a
    principal vira só original e o campo guarda a tradução. Sem
    bilíngue/campo, nada muda. O sidecar/TTML não passam por aqui:
    quem grava usa a principal juntas p/ o ``.lrc`` (ver
    ``principal_juntas``) e o TTML próprio.
    """
    layout = normalizar_layout(layout)
    lrc = str(getattr(resultado, "lrc", "") or "")
    texto_campo = str(getattr(resultado, "texto_traducao", "") or "")
    if not lrc:
        return resultado
    if not texto_campo:
        # Separadas com principal intercalada e sem campo (clone/
        # provedor que só entrega juntas): a 2ª linha de cada
        # timestamp pareado é a tradução -- separa sem inventar.
        if layout == SEPARADAS and getattr(resultado, "bilingual", False):
            separado = separar_principal(lrc, "")
            if separado:
                original, traducao = separado
                resultado.lrc = original
                resultado.texto_traducao = traducao
                if not str(getattr(resultado, "campo_traducao", "") or ""):
                    resultado.campo_traducao = _campo_novo_de_idioma(
                        str(getattr(resultado, "language", "") or ""), True
                    )
                resultado.plain = "\n".join(linha[1] for linha in _linhas(original))
        return resultado
    if layout == JUNTAS:
        if campo_e_duplicata_exata(lrc, texto_campo):
            resultado.campo_traducao = ""
            resultado.texto_traducao = ""
            return resultado
        tempos = Counter(linha[0] for linha in _linhas(lrc))
        if any(n > 1 for n in tempos.values()):
            # Principal já bilíngue e campo é alternativa: preserva o
            # campo separado, sem misturar três linhas por timestamp.
            return resultado
        juntas = juntar_principal(lrc, texto_campo)
        if juntas:
            resultado.lrc = juntas
            resultado.campo_traducao = ""
            resultado.texto_traducao = ""
            resultado.bilingual = True
        return resultado
    separado = separar_principal(lrc, texto_campo)
    if separado:
        original, traducao = separado
        resultado.lrc = original
        resultado.texto_traducao = traducao
        if not str(getattr(resultado, "campo_traducao", "") or ""):
            resultado.campo_traducao = _campo_novo_de_idioma(
                str(getattr(resultado, "language", "") or ""), True
            )
        # plain acompanha a principal gravada (só original).
        resultado.plain = "\n".join(linha[1] for linha in _linhas(original))
    return resultado


def principal_juntas(resultado: Any) -> str:
    """Principal juntas p/ o sidecar ``.lrc`` (arquivo único).

    Nas separadas a principal embutida é só original; o ``.lrc``
    continua juntas p/ a tradução não se perder no destino arquivo.
    """
    lrc = str(getattr(resultado, "lrc", "") or "")
    texto_campo = str(getattr(resultado, "texto_traducao", "") or "")
    if lrc and texto_campo and not campo_e_duplicata_exata(lrc, texto_campo):
        juntas = juntar_principal(lrc, texto_campo)
        if juntas:
            return juntas
    return lrc


# ---------------------------------------------------------------------------
# Migração em arquivo existente (só --force; UNSYNCED com substituta)
# ---------------------------------------------------------------------------


def _eh_campo_traducao(chave: str) -> bool:
    nome = str(chave or "").strip().upper()
    return nome.startswith("LYRICS-") and nome != "LYRICS-TTML"


def _plano_migracao(
    principal: str,
    campos: dict[str, list[str]],
    layout: str,
    *,
    word_sync: bool = False,
    campo_novo: str = "",
) -> tuple[str | None, dict[str, list[str]]]:
    """``(nova_principal|None, campos_finais)`` sem tocar no disco.

    Só migra com prova exata; alternativa/outro idioma/multivalor
    ficam. ``campos_finais`` igual ao de entrada = nenhum campo sai.
    """
    finais = {chave: list(valores) for chave, valores in campos.items()}
    if not principal or not tem_sincronia(principal):
        return None, finais
    if layout == JUNTAS:
        for chave, valores in campos.items():
            for valor in valores:
                if campo_e_duplicata_exata(principal, valor, word_sync=word_sync):
                    finais[chave] = [v for v in valores if v != valor]
                    return None, finais
        # Principal só original + um campo: intercala e remove a
        # duplicata que acabou de nascer. Mais de um campo/valor é
        # multivalor: preserva tudo.
        # Principal já intercalada: só duplicata exata sai (acima);
        # alternativa/word-sync só no campo ficam, sem intercalar de novo.
        tempos = Counter(linha[0] for linha in _linhas(principal))
        if any(n > 1 for n in tempos.values()):
            return None, finais
        candidatos = [(chave, valores[0]) for chave, valores in campos.items() if len(valores) == 1]
        if len(campos) == 1 and len(candidatos) == 1:
            chave, valor = candidatos[0]
            juntas = juntar_principal(principal, valor)
            if juntas is None:
                # --force: timestamps diferentes pareiam por ordem só
                # com contagens iguais (inequívoco).
                originais = _linhas(principal)
                traducoes = _linhas(valor)
                if (
                    originais
                    and len(originais) == len(traducoes)
                    and not (
                        _offset_ms(principal) != _offset_ms(valor) and _MARCA_PALAVRA.search(str(valor or ""))
                    )
                ):
                    linhas = []
                    for (_tempos, _texto, crua), (_t, _x, crua_traducao) in zip(
                        originais, traducoes, strict=True
                    ):
                        # Todas as marcas do original (repetições do
                        # verso) valem p/ a tradução pareada.
                        casamento = _MARCA_LINHA.match(crua)
                        marcas = casamento.group(1) if casamento else crua[: crua.index("]") + 1]
                        texto_traducao = _MARCA_LINHA.match(crua_traducao)
                        linhas.append(crua)
                        linhas.append(marcas + (texto_traducao.group(2) if texto_traducao else ""))
                    juntas = _com_offset("\n".join(linhas), principal)
            if juntas:
                finais[chave] = []
                return juntas, finais
        return None, finais
    # separadas
    for _chave, valores in campos.items():
        for valor in valores:
            separado = separar_principal(principal, valor)
            if separado:
                return separado[0], finais
    if campos:
        # Campo alternativo já existe: tirar a tradução da principal
        # perderia uma das versões. Preserva os dois estados.
        return None, finais
    separado = separar_principal(principal)
    if separado and campo_novo and _eh_campo_traducao(campo_novo):
        finais[campo_novo.upper()] = [separado[1]]
        return separado[0], finais
    return None, finais


def aplicar_layout_arquivo(
    caminho: str,
    layout: str,
    *,
    forcar: bool = False,
    word_sync: bool = False,
    remover_unsynced_com_substituta: bool = False,
) -> bool:
    """Migra o arquivo p/ o layout (só ``--force``) e/ou limpa UNSYNCED.

    Devolve ``True`` se gravou algo. Sem ``forcar`` e sem substituta
    sincronizada recém-gravada, não reescreve à toa. MP3 com vários
    USLT principais e FLAC/M4A com principal multivalor não migram
    (outras versões ficam intactas).
    """
    layout = normalizar_layout(layout)
    if not forcar and not remover_unsynced_com_substituta:
        return False
    ext = os.path.splitext(str(caminho))[1].lower()
    if ext == ".flac":
        return _aplicar_flac(caminho, layout, forcar, word_sync, remover_unsynced_com_substituta)
    if ext in (".m4a", ".mp4"):
        return _aplicar_m4a(caminho, layout, forcar, word_sync, remover_unsynced_com_substituta)
    if ext == ".mp3":
        return _aplicar_mp3(caminho, layout, forcar, word_sync, remover_unsynced_com_substituta)
    return False


def _campo_novo_de_idioma(idioma: str, bilingue: bool) -> str:
    """``LYRICS-<LANG>`` do idioma declarado ``en+pt``, ou vazio."""
    partes = str(idioma or "").strip().lower().split("+")
    if not bilingue or len(partes) < 2:
        return ""
    traducao = partes[1].split("-")[0].strip()
    return f"LYRICS-{traducao.upper()}" if traducao and traducao != "unknown" else ""


def unsynced_coberto(principal: str, valor: str) -> bool:
    """Plano é redundante: sequência dele é subsequência da principal.

    Ocorrências expandem por horário distinto e ordenam pelo tempo
    efetivo (empate = ordem das linhas); versos a mais na principal
    não impedem, ordem diferente impede.
    """
    if not tem_sincronia(principal) or tem_sincronia(valor):
        return False
    ocorrencias: list[tuple[int, int, str]] = []
    for indice, (tempos, texto, _crua) in enumerate(_linhas(principal)):
        for tempo in set(tempos):
            ocorrencias.append((tempo, indice, texto))
    sequencia = [texto for _tempo, _indice, texto in sorted(ocorrencias)]
    posicao = 0
    for bruta in str(valor or "").splitlines():
        texto = _MARCA_PALAVRA.sub("", bruta).strip()
        texto = re.sub(r"^\[[^\]]+\]\s*", "", texto).strip()
        if not texto:
            continue
        while posicao < len(sequencia) and sequencia[posicao] != texto:
            posicao += 1
        if posicao >= len(sequencia):
            return False
        posicao += 1
    return True


def _unsynced_sai(principal: str, valores: list[str]) -> list[str]:
    """Valores UNSYNCED que ficam (plano só sai coberto pela principal)."""
    return [v for v in valores if not unsynced_coberto(principal, v)]


def _aplicar_flac(caminho: str, layout: str, forcar: bool, word_sync: bool, remover_unsynced: bool) -> bool:
    from mutagen.flac import FLAC, VCFLACDict

    audio = FLAC(caminho)
    tags = audio.tags
    if not isinstance(tags, VCFLACDict):
        return False
    principais = [str(v) for v in tags.get("LYRICS", []) if str(v).strip()]
    campos = {
        str(chave).upper(): [str(v) for v in valores if str(v).strip()]
        for chave, valores in tags.items()
        if _eh_campo_traducao(str(chave))
    }
    nova_principal, finais = (None, campos)
    if forcar and len(principais) == 1:
        idioma = next((str(v) for v in tags.get("LYRICS_LANG", []) if str(v).strip()), "")
        bilingue = next((str(v) for v in tags.get("LYRICS_BILINGUAL", [])), "") in ("1", "true", "True")
        nova_principal, finais = _plano_migracao(
            principais[0],
            campos,
            layout,
            word_sync=word_sync,
            campo_novo=_campo_novo_de_idioma(idioma, bilingue),
        )
    principal_final = nova_principal or (principais[0] if principais else "")
    mudou = False
    if nova_principal:
        audio["LYRICS"] = [nova_principal]
        mudou = True
    for chave, valores in finais.items():
        if valores != campos.get(chave):
            if valores:
                audio[chave] = valores
            elif chave in audio:
                del audio[chave]
            mudou = True
    if remover_unsynced or forcar:
        atuais = [str(v) for v in tags.get("UNSYNCEDLYRICS", []) if str(v).strip()]
        ficam = _unsynced_sai(principal_final, atuais)
        if ficam != atuais:
            if ficam:
                audio["UNSYNCEDLYRICS"] = ficam
            elif "UNSYNCEDLYRICS" in audio:
                del audio["UNSYNCEDLYRICS"]
            mudou = True
    if mudou:
        audio.save()
    return mudou


def _aplicar_m4a(caminho: str, layout: str, forcar: bool, word_sync: bool, remover_unsynced: bool) -> bool:
    from mutagen.mp4 import MP4, MP4FreeForm

    audio = MP4(caminho)
    tags = audio.tags
    if tags is None:
        return False
    principais = [str(v) for v in tags.get("\xa9lyr", []) if str(v).strip()]
    campos: dict[str, list[str]] = {}
    for atomo, valores in list(tags.items()):
        if atomo.startswith("----:"):
            chave = atomo.rsplit(":", 1)[-1].upper()
            if _eh_campo_traducao(chave):
                campos[chave] = [bytes(v).decode("utf-8", "replace") for v in valores if bytes(v).strip()]
    nova_principal, finais = (None, campos)
    if forcar and len(principais) == 1:

        def _freeform(nome: str) -> str:
            valores = tags.get(f"----:com.apple.iTunes:{nome}", [])
            return bytes(valores[0]).decode("utf-8", "replace") if valores else ""

        nova_principal, finais = _plano_migracao(
            principais[0],
            campos,
            layout,
            word_sync=word_sync,
            campo_novo=_campo_novo_de_idioma(
                _freeform("LYRICS_LANG"), _freeform("LYRICS_BILINGUAL") in ("1", "true", "True")
            ),
        )
    principal_final = nova_principal or (principais[0] if principais else "")
    mudou = False
    if nova_principal:
        audio["\xa9lyr"] = [nova_principal]
        mudou = True
    for chave, valores in finais.items():
        if valores != campos.get(chave):
            atomo = f"----:com.apple.iTunes:{chave}"
            if valores:
                audio[atomo] = [MP4FreeForm(v.encode("utf-8")) for v in valores]
            elif atomo in audio:
                del audio[atomo]
            mudou = True
    if remover_unsynced or forcar:
        atomo = "----:com.apple.iTunes:UNSYNCEDLYRICS"
        atuais = [bytes(v).decode("utf-8", "replace") for v in tags.get(atomo, []) if bytes(v).strip()]
        ficam = _unsynced_sai(principal_final, atuais)
        if ficam != atuais:
            if ficam:
                audio[atomo] = [MP4FreeForm(v.encode("utf-8")) for v in ficam]
            elif atomo in audio:
                del audio[atomo]
            mudou = True
    if mudou:
        audio.save()
    return mudou


def _aplicar_mp3(caminho: str, layout: str, forcar: bool, word_sync: bool, remover_unsynced: bool) -> bool:
    from mutagen.id3 import ID3, ID3NoHeaderError

    try:
        tags = ID3(caminho)
    except ID3NoHeaderError:
        return False
    principais = [q for q in tags.getall("USLT") if str(q.desc or "") != "UNSYNCEDLYRICS"]
    campos: dict[str, list[str]] = {}
    for quadro in tags.getall("TXXX"):
        chave = str(quadro.desc or "").upper()
        if _eh_campo_traducao(chave):
            campos[chave] = [str(v) for v in quadro.text if str(v).strip()]
    idioma = ""
    bilingue = False
    for quadro in tags.getall("TXXX"):
        chave = str(quadro.desc or "").upper()
        if chave == "LYRICS_LANG" and quadro.text:
            idioma = str(quadro.text[0])
        elif chave == "LYRICS_BILINGUAL" and quadro.text:
            bilingue = str(quadro.text[0]) in ("1", "true", "True")
    nova_principal, finais = (None, campos)
    if forcar and len(principais) == 1:
        nova_principal, finais = _plano_migracao(
            str(principais[0].text),
            campos,
            layout,
            word_sync=word_sync,
            campo_novo=_campo_novo_de_idioma(idioma, bilingue),
        )
    principal_final = nova_principal or (str(principais[0].text) if principais else "")
    mudou = False
    if nova_principal and principais:
        # USLT principal preservado (idioma/descrição); só o texto muda.
        principais[0].text = nova_principal
        mudou = True
    for chave, valores in finais.items():
        if valores != campos.get(chave):
            tags.delall(f"TXXX:{chave}")
            if valores:
                from mutagen.id3 import TXXX

                tags.add(TXXX(encoding=3, desc=chave, text=valores))
            mudou = True
    if remover_unsynced or forcar:
        # UNSYNCED no MP3: TXXX e USLT de descrição própria; plano sai
        # só com principal sincronizada, sincronizado fica.
        if tem_sincronia(principal_final):
            for quadro in list(tags.getall("TXXX")):
                if str(quadro.desc or "").upper() == "UNSYNCEDLYRICS":
                    ficam = _unsynced_sai(principal_final, [str(v) for v in quadro.text])
                    if ficam != [str(v) for v in quadro.text]:
                        tags.delall("TXXX:UNSYNCEDLYRICS")
                        if ficam:
                            from mutagen.id3 import TXXX

                            tags.add(TXXX(encoding=3, desc="UNSYNCEDLYRICS", text=ficam))
                        mudou = True
            for quadro in list(tags.getall("USLT")):
                if str(quadro.desc or "") == "UNSYNCEDLYRICS" and unsynced_coberto(
                    principal_final, str(quadro.text)
                ):
                    tags.delall(f"USLT:{quadro.desc}:{quadro.lang}")
                    mudou = True
    if mudou:
        tags.save(caminho)
    return mudou


def prever_migracao_arquivo(caminho: str, layout: str, *, word_sync: bool = False) -> bool:
    """``--force`` mudaria algo neste arquivo? (dry-run exato, sem gravar)."""
    layout = normalizar_layout(layout)
    ext = os.path.splitext(str(caminho))[1].lower()
    principal = ""
    campos: dict[str, list[str]] = {}
    unsynced: list[str] = []
    idioma = ""
    bilingue = False
    try:
        if ext == ".flac":
            from mutagen.flac import FLAC

            audio: Any = FLAC(caminho)
            tags: Any = audio.tags or {}
            principal = next((str(v) for v in tags.get("LYRICS", []) if str(v).strip()), "")
            if len([v for v in tags.get("LYRICS", []) if str(v).strip()]) > 1:
                return False
            campos = {
                str(k).upper(): [str(v) for v in valores if str(v).strip()]
                for k, valores in tags.items()
                if _eh_campo_traducao(str(k))
            }
            unsynced = [str(v) for v in tags.get("UNSYNCEDLYRICS", []) if str(v).strip()]
            idioma = next((str(v) for v in tags.get("LYRICS_LANG", []) if str(v).strip()), "")
            bilingue = next((str(v) for v in tags.get("LYRICS_BILINGUAL", [])), "") in (
                "1",
                "true",
                "True",
            )
        elif ext in (".m4a", ".mp4"):
            from mutagen.mp4 import MP4

            audio = MP4(caminho)
            tags = audio.tags or {}
            principais = [str(v) for v in tags.get("\xa9lyr", []) if str(v).strip()]
            if len(principais) > 1:
                return False
            principal = principais[0] if principais else ""
            for atomo, valores in tags.items():
                if atomo.startswith("----:"):
                    nome = atomo.rsplit(":", 1)[-1].upper()
                    textos = [bytes(v).decode("utf-8", "replace") for v in valores if bytes(v).strip()]
                    if _eh_campo_traducao(nome):
                        campos[nome] = textos
                    elif nome == "UNSYNCEDLYRICS":
                        unsynced = textos
                    elif nome == "LYRICS_LANG":
                        idioma = textos[0] if textos else ""
                    elif nome == "LYRICS_BILINGUAL":
                        bilingue = bool(textos and textos[0] in ("1", "true", "True"))
        elif ext == ".mp3":
            from mutagen.id3 import ID3

            id3_tags: Any = ID3(caminho)
            principais_mp3: list[Any] = [
                q for q in id3_tags.getall("USLT") if str(q.desc or "") != "UNSYNCEDLYRICS"
            ]
            if len(principais_mp3) > 1:
                return False
            principal = str(principais_mp3[0].text) if principais_mp3 else ""
            for quadro in id3_tags.getall("TXXX"):
                nome = str(quadro.desc or "").upper()
                textos = [str(v) for v in quadro.text if str(v).strip()]
                if _eh_campo_traducao(nome):
                    campos[nome] = textos
                elif nome == "UNSYNCEDLYRICS":
                    unsynced = textos
                elif nome == "LYRICS_LANG":
                    idioma = textos[0] if textos else ""
                elif nome == "LYRICS_BILINGUAL":
                    bilingue = bool(textos and textos[0] in ("1", "true", "True"))
            unsynced += [
                str(q.text) for q in id3_tags.getall("USLT") if str(q.desc or "") == "UNSYNCEDLYRICS"
            ]
        else:
            return False
    except Exception:
        return False
    if not principal or not tem_sincronia(principal):
        return False
    nova_principal, finais = _plano_migracao(
        principal,
        campos,
        layout,
        word_sync=word_sync,
        campo_novo=_campo_novo_de_idioma(idioma, bilingue),
    )
    if nova_principal or finais != campos:
        return True
    return _unsynced_sai(principal, unsynced) != unsynced
