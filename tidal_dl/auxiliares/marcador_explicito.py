"""Marcador de explícito (🅴) único, sempre último token, em toda saída.

Regra: explícita leva EXATAMENTE um ``🅴`` como ÚLTIMO token do
TITLE/TITLESORT, do nome do arquivo (álbum, faixa avulsa, playlist,
multi-disco e vídeo) e do título exibido (busca, tracklist/booklet,
painéis/árvore/resumo do terminal e nome do Atalho), independente de
template customizado ou de onde ``{explicit}``/versão/ISRC/ID/
qualidade/ano estejam no formato -- marcador no meio é movido p/ o
fim, nunca duplicado; limpa não leva marcador nenhum, mesmo quando o
título da API já vem com ``🅴``/``[E]`` colado ou antes da versão.
A saída é sempre o símbolo ``🅴``, nunca ``[E]``: ``[E]`` só é
legado de entrada (API/arquivo antigo), deduplicado/movido p/ ``🅴``
no fim ou removido se limpo. O ultra-core na base só tem
``marcador_explicito`` (placeholder ``{explicit}``); se ele ganhar a
canonicalização (``ultra_core.explicito``), ela é usada daqui -- até
lá, esta é a versão local fina, igual à do qobuz-dl-ultra.

Não mexe em nome de pasta de álbum nem no COMMENT (marcador é da
faixa; ALBUM/ALBUMSORT saem sem marcador).
"""

from __future__ import annotations

import os
import re
import stat
import tempfile
import unicodedata
from typing import Any, Mapping, Optional

try:  # ultra-core com a fatia 🅴 (ainda não na base): usa a regra dele
    from ultra_core.explicito import (
        tem_marcador_explicito as _tem_marcador_core,
    )
    from ultra_core.explicito import (
        titulo_com_marcador_explicito as _titulo_core,
    )
    from ultra_core.explicito import (
        titulo_sem_marcador_explicito as _sem_marcador_core,
    )
except Exception:  # núcleo publicado: regra local fina abaixo
    _tem_marcador_core = None
    _titulo_core = None
    _sem_marcador_core = None

MARCADOR = "🅴"

# Marcador final repetido, nas duas grafias que a API/arquivo usam
# (inclusive a fullwidth que a sanitização de nome produz).
_MARCADOR_FINAL = re.compile(r"(?:\s*(?:🅴|\[\s*e\s*\]|［\s*ｅ\s*］))+\s*$", re.IGNORECASE)

# Marcador conhecido em qualquer posição do stem/título (regra do
# núcleo #125/#130, também na ponte p/ núcleo antigo): no fim, antes
# de sufixo de nome (``X 🅴 (Álbum)``, ``X 🅴 [ISRC]``), colado a
# separador de template (``X 🅴-[ISRC]``, ``X🅴_US...``) ou colado
# numa palavra (``Song🅴Y`` -> ``Song Y``): sai daí e volta uma vez
# só como último token se explícito, ou não volta se limpo.
_MARCADOR_TOKEN = re.compile(r"(?:🅴|\[\s*e\s*\]|［\s*ｅ\s*］)+", re.IGNORECASE)

# Relacionados da faixa que acompanham uma renomeação só de marcador
# (mesmo stem; espelha SIDECAR_SUFFIXES do organize + capa da faixa).
_SUFIXOS_RELACIONADOS = (
    ".missing.txt",
    ".lrc",
    ".ttml",
    ".txt",
    ".cue",
    ".log",
    ".nfo",
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
)

_VALORES_EXPLICITOS = {"1", "true", "yes", "sim", "explicit", "explicito", "🅴", "(explicit)"}
_VALORES_LIMPOS = {"0", "false", "no", "nao", "não", "clean", "limpo", "edited", "not explicit"}


def sem_marcador_final(texto: Any) -> str:
    """Texto sem ``🅴``/``[E]`` final (repetido inclusive), sem espaços sobrando."""
    if _sem_marcador_core is not None:
        return str(_sem_marcador_core(texto))
    return _MARCADOR_FINAL.sub("", str(texto or "")).rstrip()


def tem_marcador_final(texto: Any) -> bool:
    """True se o texto termina em ``🅴`` ou ``[E]``."""
    if _tem_marcador_core is not None:
        return bool(_tem_marcador_core(texto))
    return bool(_MARCADOR_FINAL.search(str(texto or "")))


def tem_marcador(texto: Any) -> bool:
    """True se há marcador conhecido em qualquer posição.

    ``X 🅴 (Remix)``, ``X🅴_US...`` e ``Song🅴Y`` contam (regra do
    núcleo, igual na ponte p/ núcleo antigo).
    """
    return bool(_MARCADOR_TOKEN.search(str(texto or "")))


def sem_marcadores(texto: Any) -> str:
    """Texto sem marcador conhecido em posição nenhuma do stem.

    Remove ``🅴``/``[E]`` em qualquer posição (``Artista - X 🅴
    (Álbum)`` -> ``Artista - X (Álbum)``; ``Song🅴Y`` -> ``Song
    Y``), como o núcleo. Sem marcador, o texto volta intacto
    (espaçamento personalizado preservado: ``01.  Faixa (Ao Vivo )``
    limpa não é renomeada só p/ compactar espaços). É a base sobre
    a qual o marcador único final é recolocado (explícita) ou não
    (limpa).
    """
    bruto = str(texto or "")
    if not _MARCADOR_TOKEN.search(bruto):
        return bruto.strip()

    def _troca(match: re.Match[str]) -> str:
        antes = bruto[match.start() - 1] if match.start() else ""
        depois = bruto[match.end()] if match.end() < len(bruto) else ""
        # Entre palavras (Song🅴Y) ou antes de sufixo entre
        # parênteses/colchetes, um espaço; colado a separador
        # (Song 🅴-[ISRC], X🅴_US) ou no fim, nenhum.
        if antes.isalnum() and (depois.isalnum() or depois in "(["):
            return " "
        return ""

    return re.sub(r"\s*(?:🅴|\[\s*e\s*\]|［\s*ｅ\s*］)+\s*", _troca, bruto, flags=re.IGNORECASE).strip()


def titulo_com_marcador(texto: Any, explicito: Optional[bool]) -> str:
    """Título com exatamente um ``🅴`` final, ou nenhum.

    ``explicito=None`` (sem evidência): não inventa nem apaga -- só
    move o marcador presente p/ o fim como token único (``X 🅴
    (Remix)`` vira ``X (Remix) 🅴``; ``[E]`` legado vira ``🅴``).
    Título vazio continua vazio (nunca apagar nem inventar com vazio).
    """
    bruto = str(texto or "").strip()
    if not bruto:
        return bruto
    if _titulo_core is not None:
        return str(_titulo_core(bruto, explicito))
    base = sem_marcadores(bruto)
    if explicito is True:
        return f"{base} {MARCADOR}" if base else MARCADOR
    if explicito is False:
        return base
    if tem_marcador(bruto):
        return f"{base} {MARCADOR}" if base else MARCADOR
    return bruto


def titulo_versao_canonico(titulo: Any, versao: Any, explicito: Optional[bool]) -> str:
    """``Título (Versão) 🅴``: marcador da API sai da base, um só no fim.

    A versão só entra se ainda não estiver no título (mesma regra do
    ``full_title`` dos modelos); marcador colado na versão também
    não duplica, e marcador antes da versão (``X 🅴 (Live)``) sai da
    base p/ voltar uma vez só no fim.
    """
    base = sem_marcadores(titulo)
    versao_limpa = sem_marcadores(versao)
    # Palavra solta no título (``Live Forever`` versão ``Live``) não
    # é a versão: só o sufixo explícito conta como presente.
    if versao_limpa and _titulo_sem_sufixo_versao(base, versao_limpa) == base:
        base = f"{base} ({versao_limpa})" if base else f"({versao_limpa})"
    return titulo_com_marcador(base, explicito)


def titulo_exibicao_de(item: Any) -> str:
    """Título de exibição de álbum/faixa/vídeo (modelo ou duck-type).

    Modelo traz ``titulo_exibicao`` pronto; objeto só com
    ``title``/``version``/``explicit`` (ou só ``full_title``) é
    canonicalizado aqui -- 🅴 último token se explícito, nenhum se
    limpo, ``[E]`` legado nunca sai.
    """
    pronto = getattr(item, "titulo_exibicao", None)
    if isinstance(pronto, str) and pronto:
        return pronto
    titulo = getattr(item, "title", None)
    if titulo is not None and hasattr(item, "explicit"):
        return titulo_versao_canonico(titulo, getattr(item, "version", ""), bool(item.explicit))
    return titulo_com_marcador(getattr(item, "full_title", "") or titulo or "", None)


def _valores(valor: Any) -> list[str]:
    if isinstance(valor, (list, tuple)):
        return [str(item).strip() for item in valor if str(item).strip()]
    texto = str(valor or "").strip()
    return [texto] if texto else []


def evidencia_explicita(tags: Mapping[str, Any]) -> Optional[bool]:
    """Evidência de explícito nas tags do arquivo, sem inventar.

    True se qualquer sinal diz explícito (marcador no
    TITLE/TITLESORT em qualquer posição -- ``X 🅴 (Remix)`` também
    prova --, ``EXPLICIT``/``ITUNESADVISORY``=1,
    ``RATING``=Explicit); False só com sinal limpo explícito
    (0/false/clean, ITUNESADVISORY=2); None sem sinal nenhum.
    Sinal explícito vence sinal limpo contraditório: reconciliar
    nunca rebaixa. ``RATING`` estranho (nota de outro programa,
    ex.: ``"5"``) não é evidência nenhuma.
    """
    limpo = False
    for chave in ("TITLE", "TITLESORT"):
        for valor in _valores(tags.get(chave)):
            if tem_marcador(valor):
                return True
    for chave in ("EXPLICIT", "ITUNESADVISORY", "RATING"):
        for valor in _valores(tags.get(chave)):
            texto = valor.strip().lower()
            if texto in _VALORES_EXPLICITOS:
                return True
            if texto in _VALORES_LIMPOS or (chave == "ITUNESADVISORY" and texto == "2"):
                limpo = True
    return False if limpo else None


def stem_com_marcador(stem: Any, explicito: Optional[bool]) -> str:
    """Stem de arquivo com exatamente um ``🅴`` final (ou nenhum).

    O marcador vai DEPOIS de todos os sufixos do nome: candidato de
    playlist ``Artista - X 🅴 (Álbum) [123]`` vira
    ``Artista - X (Álbum) [123] 🅴``. Limpa perde o marcador
    conhecido em qualquer posição. Sem evidência (``None``),
    marcador presente é só recolocado no fim (um só); ausente,
    nada é inventado nem apagado.
    """
    bruto = str(stem or "").rstrip()
    if not bruto:
        return bruto
    base = sem_marcadores(bruto)
    if explicito is True:
        return f"{base} {MARCADOR}" if base else MARCADOR
    if explicito is False:
        return base
    if tem_marcador(bruto):
        return f"{base} {MARCADOR}" if base else MARCADOR
    return bruto


def _sanitizar_componente(texto: Any) -> str:
    """Componente sanitizado igual ao stem (``/`` -> ``／`` etc.)."""
    try:
        from ultra_core.biblioteca.nomes import sanitize_component

        return str(sanitize_component(str(texto or "")))
    except Exception:
        return re.sub(r'[/\\:*?"<>|]', "／", str(texto or ""))


def _truncar_stem(resultado: str, explicito: Optional[bool]) -> str:
    if len(resultado) > 180:
        try:
            from ultra_core.biblioteca.nomes import truncar_nome_faixa

            resultado = stem_com_marcador(truncar_nome_faixa(resultado), explicito)
        except Exception:
            pass
    return resultado


def _titulo_sem_sufixo_versao(titulo: str, versao: str) -> str:
    """Título sem o sufixo da própria versão (``(Live)``/``[Live]``/``- Live``).

    A API às vezes traz o sufixo no título E a versão separada:
    compor de novo duplicava (``Song (Live) (Live)``).
    """
    if not titulo or not versao:
        return titulo
    for grafia in {versao, _sanitizar_componente(versao)}:
        padrao = re.compile(
            r"\s*(?:\("
            + re.escape(grafia)
            + r"\)|\["
            + re.escape(grafia)
            + r"\]|(?:\s+-\s+|\s*[–—]\s*)"
            + re.escape(grafia)
            + r")\s*$",
            re.IGNORECASE,
        )
        novo = padrao.sub("", titulo).rstrip()
        if novo and novo != titulo:
            return novo
    return titulo


def stem_com_versao_e_marcador(stem: Any, titulo_base: Any, versao: Any, explicito: Optional[bool]) -> str:
    """Stem já montado com a versão após o título e ``🅴`` final.

    P/ nome já composto (vídeo: título+versão sanitizados juntos).
    A versão só conta como presente pelo sufixo explícito
    ``(versão)`` na grafia sanitizada -- palavra solta no título/
    artista (``Live Forever`` versão ``Live``) não esconde a
    versão, e versão com barra (``Radio/Club Mix``) entra
    sanitizada (``Radio／Club Mix``), nunca como subpasta. Sem o
    sufixo, ele entra após a última ocorrência do título ou no
    fim, sempre antes do ``🅴``. Template de faixa/playlist/
    organize usa :func:`renderizar_stem_com_versao`, que compõe
    título+versão antes de interpolar (ocorrência certa).
    """
    base = sem_marcadores(stem)
    versao_limpa = sem_marcadores(versao)
    titulo = sem_marcadores(titulo_base)
    if versao_limpa:
        trecho = f"({_sanitizar_componente(versao_limpa)})"
        ja_tem = (
            _titulo_sem_sufixo_versao(base, versao_limpa) != base
            or _titulo_sem_sufixo_versao(titulo, versao_limpa) != titulo
            or trecho.casefold() in base.casefold()
        )
        if not ja_tem:
            candidatos = [titulo, _sanitizar_componente(titulo)]
            pos, fim = -1, -1
            for candidato in candidatos:
                if candidato:
                    # Última ocorrência: em ``artista - título`` o
                    # título é o fim; a 1ª pode ser o artista
                    # (``One`` de ``One Direction``).
                    pos = base.casefold().rfind(candidato.casefold())
                    if pos >= 0:
                        fim = pos + len(candidato)
                        break
            if pos >= 0:
                base = f"{base[:fim]} {trecho}{base[fim:]}"
            elif base:
                base = f"{base} {trecho}"
            else:
                base = trecho
    return _truncar_stem(stem_com_marcador(base, explicito), explicito)


def renderizar_stem_com_versao(
    template: Any,
    valores: Mapping[str, Any],
    renderizar: Any,
    titulo_base: Any,
    versao: Any,
    explicito: Optional[bool],
) -> str:
    """Renderiza o template do filename diferenciando a versão.

    Determinação do Eduardo: TODO filename leva a versão após o
    título (``Song (Live)`` x ``Song (Remix)``), independente do
    template -- o padrão usa ``{track_title_base}`` e ela sumia.
    Template com ``{version}`` ou ``{track_title}`` (completo) já
    diferencia e nada duplica. Com só ``{track_title_base}``, o
    campo é trocado por uma sentinela antes de interpolar e a
    sentinela vira ``Título (Versão)`` sanitizado depois -- a
    versão entra na ocorrência do campo título, não na 1ª palavra
    igual do artista/álbum, e barra da versão nunca vira subpasta.
    Sem título nem versão no template, ``(Versão)`` entra no fim.
    ``🅴`` sempre último token.
    """
    versao_limpa = sem_marcadores(versao)
    titulo = _titulo_sem_sufixo_versao(sem_marcadores(titulo_base), versao_limpa)
    if not versao_limpa:
        return stem_com_marcador(renderizar(dict(valores)), explicito)
    campos = [trecho.split("}")[0].strip() for trecho in str(template or "").split("{")[1:] if "}" in trecho]
    placeholders = {campo.split(":")[0].split("!")[0].strip() for campo in campos}
    if "version" in placeholders or "track_title" in placeholders:
        valores2 = dict(valores)
        versao_inteira = True
        if "version" in placeholders:
            # Os dois campos juntos duplicariam: título completo já
            # traz a versão que o campo {version} renderiza. Mas
            # {version:.4} abreviado não diferencia versões com o
            # mesmo prefixo: aí o título mantém a versão completa.
            campo_versao = next(
                campo for campo in campos if campo.split(":")[0].split("!")[0].strip() == "version"
            )
            resto = campo_versao[len("version") :]
            if resto.startswith("!"):
                resto = resto[2:]
            especificacao = resto[1:] if resto.startswith(":") else ""
            # Só a precisão corta conteúdo; largura/preenchimento
            # (``{version:>8}``) só acrescenta e mostra a versão
            # inteira -- comparar a string formatada duplicava.
            m_precisao = re.search(r"\.(\d+)", especificacao)
            precisao = int(m_precisao.group(1)) if m_precisao else None
            versao_inteira = precisao is None or precisao >= len(versao_limpa)
        if versao_inteira and "track_title" in placeholders and "version" in placeholders:
            valores2["track_title"] = titulo
        if versao_inteira and "version" in placeholders and "track_title_base" in placeholders:
            # Base já com o sufixo da versão duplicaria com o campo
            # {version} do template padrão (``Song - Live (Live)``);
            # {version:.4} abreviado mantém a completa na base.
            valores2["track_title_base"] = titulo
        return stem_com_marcador(renderizar(valores2), explicito)
    trecho = f"({_sanitizar_componente(versao_limpa)})"
    if "track_title_base" in placeholders:
        # Campo com precisão/alinhamento (``{track_title_base:.20}``):
        # a precisão vale só p/ o título e a versão entra após o
        # campo formatado -- título ocupando todo o limite não pode
        # apagar a versão (Live x Remix mesmo nome), e a sentinela
        # cortada vazaria p/ o nome.
        formatados = [
            campo
            for campo in campos
            if campo.split(":")[0].split("!")[0].strip() == "track_title_base"
            and (":" in campo or "!" in campo)
        ]
        if formatados:
            valores2 = dict(valores)
            valores2["track_title_base"] = titulo
            stem = str(renderizar(valores2))
            for campo in formatados:
                resto = campo[len("track_title_base") :]
                conversao = ""
                if resto.startswith("!"):
                    conversao, resto = resto[1:2], resto[2:]
                especificacao = resto[1:] if resto.startswith(":") else ""
                texto = repr(titulo) if conversao == "r" else titulo
                try:
                    formatado = format(texto, especificacao)
                except (ValueError, TypeError):
                    formatado = texto
                pos = stem.rfind(formatado) if formatado.strip() else -1
                if pos >= 0:
                    fim = pos + len(formatado)
                    stem = f"{stem[:fim]} {trecho}{stem[fim:]}"
                elif trecho.casefold() not in stem.casefold():
                    stem = f"{stem} {trecho}" if stem else trecho
            return _truncar_stem(stem_com_marcador(stem, explicito), explicito)
        sentinela = "TITULOCOMVERSAO0"
        textos = " ".join(str(v) for v in valores.values())
        while sentinela in textos:
            sentinela += "0"
        valores2 = dict(valores)
        valores2["track_title_base"] = sentinela
        stem = str(renderizar(valores2))
        composto = _sanitizar_componente(f"{titulo} ({versao_limpa})" if titulo else trecho)
        stem = stem.replace(sentinela, composto)
        return _truncar_stem(stem_com_marcador(stem, explicito), explicito)
    stem = sem_marcadores(renderizar(dict(valores)))
    stem = f"{stem} {trecho}" if stem else trecho
    return _truncar_stem(stem_com_marcador(stem, explicito), explicito)


def mesmo_stem_sem_marcador(a: Any, b: Any) -> bool:
    """Stems iguais a menos do marcador (caixa/NFC insensível)."""

    def chave(texto: Any) -> str:
        normalizado = unicodedata.normalize("NFC", sem_marcadores(texto))
        return " ".join(normalizado.split()).casefold()

    return bool(chave(a)) and chave(a) == chave(b)


def caminho_com_marcador(caminho: str, explicito: Optional[bool]) -> str:
    """Mesmo caminho com o stem canonicalizado (pasta/extensão intactas)."""
    pasta, nome = os.path.split(str(caminho))
    stem, extensao = os.path.splitext(nome)
    novo_stem = stem_com_marcador(stem, explicito)
    return os.path.join(pasta, novo_stem + extensao) if pasta else novo_stem + extensao


def _relacionados(caminho: str, destino: str) -> list[tuple[str, str]]:
    """Sidecars do mesmo stem que acompanhariam a renomeação."""
    pasta = os.path.dirname(caminho)
    stem = os.path.splitext(os.path.basename(caminho))[0]
    destino_stem = os.path.splitext(destino)[0]
    achados: list[tuple[str, str]] = []
    try:
        nomes = os.listdir(pasta or ".")
    except OSError:
        return achados
    for nome in sorted(nomes):
        dobrado = nome.casefold()
        for sufixo in _SUFIXOS_RELACIONADOS:
            if dobrado.endswith(sufixo) and len(nome) > len(sufixo):
                resto = nome[len(nome) - len(sufixo) :]
                if nome[: len(nome) - len(sufixo)].casefold() == stem.casefold():
                    achados.append((os.path.join(pasta, nome), destino_stem + resto))
                break
    return achados


def renomear_para_destino(
    caminho: str, destino: str, *, dry_run: bool = False
) -> tuple[Optional[str], list[tuple[str, str]], str]:
    """Renomeia p/ ``destino`` (mesma pasta/extensão), com proteções.

    Devolve ``(destino, relacionados_movidos, motivo)``: destino
    ``None`` = nada a renomear (motivo vazio) ou renomeação recusada
    (motivo explica; o arquivo fica como está). Proteções: origem
    symlink nunca move; destino ocupado (inclusive sidecar) recusa
    tudo sem mover nada; stem vazio/nome longo demais recusa;
    falha no meio desfaz o que já moveu. ``dry_run`` só confere e
    devolve o destino que seria usado, sem tocar no disco.
    """
    if os.path.normcase(os.path.abspath(destino)) == os.path.normcase(os.path.abspath(caminho)):
        return None, [], ""
    if (
        os.path.dirname(os.path.abspath(destino)) != os.path.dirname(os.path.abspath(caminho))
        or os.path.splitext(destino)[1].lower() != os.path.splitext(caminho)[1].lower()
    ):
        return None, [], "destino fora da pasta ou com outra extensão"
    if os.path.islink(caminho):
        return None, [], "arquivo é link simbólico"
    if not os.path.isfile(caminho):
        return None, [], "arquivo não encontrado para renomear"
    stem_destino = os.path.splitext(os.path.basename(destino))[0]
    if not stem_destino.strip():
        return None, [], "nome ficaria vazio sem o marcador"
    if len(os.path.basename(destino).encode("utf-8", "surrogateescape")) > 255:
        return None, [], "nome com o marcador passaria do limite do sistema"
    relacionados = _relacionados(caminho, destino)
    for origem, alvo in [(caminho, destino), *relacionados]:
        if os.path.islink(origem):
            return None, [], f"relacionado é link simbólico: {os.path.basename(origem)}"
        if os.path.lexists(alvo):
            return None, [], f"destino já existe: {os.path.basename(alvo)}"
    if dry_run:
        return destino, relacionados, ""
    movidos: list[tuple[str, str]] = []
    try:
        for origem, alvo in [*relacionados, (caminho, destino)]:
            os.rename(origem, alvo)
            movidos.append((origem, alvo))
    except OSError as exc:
        for origem, alvo in reversed(movidos):
            try:
                os.rename(alvo, origem)
            except OSError:
                pass  # melhor esforço: o erro original é o que importa
        return None, [], f"falha ao renomear: {exc}"
    return destino, relacionados, ""


def renomear_so_marcador(
    caminho: str, explicito: Optional[bool], *, dry_run: bool = False
) -> tuple[Optional[str], list[tuple[str, str]], str]:
    """Renomeia só o marcador final do stem (ver ``renomear_para_destino``)."""
    return renomear_para_destino(caminho, caminho_com_marcador(caminho, explicito), dry_run=dry_run)


def normalizar_isrc(valor: Any) -> str:
    """ISRC comparável (só alfanumérico, maiúsculas); vazio se ausente."""
    return "".join(ch for ch in str(valor or "") if ch.isalnum()).upper()


def preparar_temporario(caminho: str, conteudo: bytes) -> str:
    """Grava ``conteudo`` em temporário na pasta de ``caminho``.

    Preserva o modo (permissões) do arquivo original: playlist
    compartilhada não perde leitura dos outros ao ser substituída.
    Devolve o caminho do temporário; publicar é ``os.replace``.
    """
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(caminho) or ".", prefix=".~ultra_", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(conteudo)
        try:
            os.chmod(tmp, stat.S_IMODE(os.stat(caminho).st_mode))
        except OSError:
            pass  # sem modo p/ preservar (ex.: Windows): segue
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return tmp


def gravar_atomico(caminho: str, conteudo: bytes) -> None:
    """Substitui ``caminho`` sem truncar: temporário + replace."""
    tmp = preparar_temporario(caminho, conteudo)
    try:
        os.replace(tmp, caminho)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


__all__ = [
    "MARCADOR",
    "caminho_com_marcador",
    "evidencia_explicita",
    "gravar_atomico",
    "mesmo_stem_sem_marcador",
    "normalizar_isrc",
    "preparar_temporario",
    "renomear_para_destino",
    "renomear_so_marcador",
    "sem_marcador_final",
    "sem_marcadores",
    "stem_com_marcador",
    "renderizar_stem_com_versao",
    "stem_com_versao_e_marcador",
    "tem_marcador",
    "tem_marcador_final",
    "titulo_com_marcador",
    "titulo_exibicao_de",
    "titulo_versao_canonico",
]
