"""Identifica "é a mesma música?" em NÍVEIS DE CERTEZA (duplicates).

Mesmo desenho do ``identidade.py`` do qobuz-dl-ultra, adaptado aos formatos
do tidal (FLAC/MP3/M4A, lidos pelo ``ultra_core.tags.ler_tags``):

  certeza ALTA   mesmo ISRC válido        -> mesma GRAVAÇÃO (pode agir: --mover)
  só INFORMA     mesmo artista + mesmo título-base, ISRC diferente
                 -> OUTRA VERSÃO da música (remaster, ao vivo, deluxe...):
                    é listada em `--versoes`, nunca movida

O ISRC identifica a gravação (remaster/ao vivo/clean têm ISRC próprio),
então ele não confunde versões. Título parecido NÃO prova nada, por isso só
informa. ISRC ausente ou mal formado (ex.: "000000000000") é ignorado.
"""

from __future__ import annotations

import os
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from tidal_dl.auxiliares.marcador_explicito import sem_marcador_final, tem_marcador_final

EXTENSOES = (".flac", ".mp3", ".m4a")
_ISRC_VALIDO = re.compile(r"^[A-Z]{2}[A-Z0-9]{3}\d{7}$")

# Palavras que marcam uma VERSÃO da música (em pt, en, fr, es). Comparadas
# sem acento e sem caixa. O rótulo é o que aparece em `--versoes`.
_QUALIFICADORES = {
    "remaster": r"remaster\w*|remasteris\w*|remasteriz\w*",
    "deluxe": r"deluxe|luxe",
    "mono": r"mono",
    "stereo": r"stereo|estereo",
    "ao vivo": r"live|ao vivo|en direct|en concert|en vivo|en directo",
    "acústica": r"acoustic\w*|acoustiqu\w*|acustic\w*",
    "remix": r"remix\w*|rework|re-edit",
    "instrumental": r"instrumental",
    "demo": r"demo",
    "edit": r"radio edit|single edit|edit",
    "explícita": r"explicit\w*|explicita",
    "limpa": r"clean",
    "bônus": r"bonus",
    "aniversário": r"anniversary|aniversario|anniversaire",
    "extendida": r"extended|estendida|extendida",
    "karaokê": r"karaoke",
    "a cappella": r"a cappella|acapella",
    "sessão": r"session|sessao",
    "unplugged": r"unplugged",
    "edição": r"edition|edicao|version|versao|versione",
}
_QUALIFICADORES_RE = {nome: re.compile(rf"\b(?:{padrao})\b") for nome, padrao in _QUALIFICADORES.items()}
_PARENTESES = re.compile(r"[(\[{]([^)\]}]*)[)\]}]")


@dataclass(frozen=True)
class LeituraFaixa:
    """O que interessa de um arquivo para decidir "é a mesma música?"."""

    caminho: str
    isrc: str = ""
    titulo: str = ""
    artista: str = ""
    duracao_s: float = 0.0
    # Extras do mesmo parse (fingerprint de duplicatas sem reler).
    track_id: str = ""
    album: str = ""
    md5_flac: int = 0


# ---------------------------------------------------------------- normalização
def chave_texto(texto: Any) -> str:
    """Minúsculas, sem acentos nem pontuação: 'Beyoncé - Halo!' == 'beyoncehalo'."""
    # Marcador final não distingue obra: "Song 🅴"/"Song [E]" == "Song".
    base = unicodedata.normalize("NFKD", sem_marcador_final(texto))
    sem_acento = "".join(c for c in base if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", "", sem_acento.casefold())


def _sem_acento(texto: str) -> str:
    base = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in base if not unicodedata.combining(c)).casefold()


def normalizar_isrc(isrc: Any) -> str:
    """ISRC em maiúsculas e sem hífens; vazio se não tiver o formato válido."""
    limpo = re.sub(r"[\s-]+", "", str(isrc or "")).upper()
    return limpo if _ISRC_VALIDO.match(limpo) else ""


def _qualificadores_em(texto: str) -> set[str]:
    alvo = _sem_acento(texto)
    return {nome for nome, rx in _QUALIFICADORES_RE.items() if rx.search(alvo)}


def separar_titulo(titulo: Any) -> tuple[str, set[str]]:
    """Título sem os qualificadores de versão + os qualificadores achados.

    "Creep (Remastered 2011)" -> ("Creep", {"remaster"});
    "Halo - Live at Wembley"  -> ("Halo", {"ao vivo"});
    "Song (feat. X)"          -> ("Song (feat. X)", set()): parênteses sem
    palavra de versão ficam, porque mudam a música.
    """
    achados: set[str] = set()
    # Marcador 🅴/[E] final é advisory, não versão nem título-base:
    # "Song 🅴" e "Song" são a mesma obra p/ dedup/versões.
    if tem_marcador_final(titulo):
        achados.add("explícita")
    titulo = sem_marcador_final(titulo)

    def _trocar(m: re.Match[str]) -> str:
        marcas = _qualificadores_em(m.group(1))
        achados.update(marcas)
        return " " if marcas else m.group(0)

    texto_limpo = _PARENTESES.sub(_trocar, str(titulo or ""))
    partes = re.split(r"\s+[-–—]\s+", texto_limpo, maxsplit=1)
    if len(partes) == 2:
        marcas = _qualificadores_em(partes[1])
        if marcas:
            achados.update(marcas)
            texto_limpo = partes[0]
    return " ".join(texto_limpo.split()), achados


def _primeiro_artista(artista: Any) -> str:
    primeiro = re.split(r"[,;/&]|\bfeat\.?|\bft\.?", str(artista or ""), flags=re.I)[0]
    return chave_texto(primeiro)


# -------------------------------------------------------------------- leitura
def ler_faixa(caminho: str) -> LeituraFaixa:
    """Lê ISRC, título, artista e duração num parse só (sessão local).

    Arquivo ilegível devolve só o caminho.
    """
    try:
        from tidal_dl.tags.sessao import abrir_audio

        aberto = abrir_audio(caminho)
        return LeituraFaixa(
            caminho,
            aberto.primeiro("ISRC"),
            aberto.primeiro("TITLE"),
            aberto.primeiro("ARTIST"),
            aberto.duracao_s,
            track_id=aberto.primeiro("TIDALTRACKID"),
            album=aberto.primeiro("ALBUM"),
            md5_flac=aberto.md5_flac,
        )
    except Exception:
        return LeituraFaixa(caminho)


def listar_audio(diretorio: str, ignorar: Iterable[str] = ("_duplicatas",)) -> list[str]:
    """Caminhos de FLAC/MP3/M4A da pasta (recursivo), pulando `ignorar`."""
    pular = set(ignorar)
    achados: list[str] = []
    for raiz, pastas, arquivos in os.walk(diretorio):
        pastas[:] = [p for p in pastas if p not in pular]
        achados += [os.path.join(raiz, a) for a in arquivos if a.lower().endswith(EXTENSOES)]
    return sorted(achados)


async def ler_pasta(diretorio: str, leitor: Callable[[str], LeituraFaixa] = ler_faixa) -> list[LeituraFaixa]:
    """Lê todos os arquivos de áudio da pasta sem travar o laço de eventos.

    Leitura em janela paralela no executor dedicado de scan (ordem
    preservada): antes era série numa thread só, e biblioteca grande
    pagava a latência de cada arquivo somada.
    """
    from tidal_dl.auxiliares import executores

    caminhos = await executores.rodar("scan", listar_audio, diretorio)
    return await executores.mapear_scan(leitor, caminhos)


# -------------------------------------------------------------------- grupos
def agrupar_por_isrc(leituras: Iterable[LeituraFaixa]) -> dict[str, list[str]]:
    """{"isrc:XX...": [caminhos]} só para ISRC válido que aparece em 2+ arquivos."""
    grupos: dict[str, list[str]] = defaultdict(list)
    for leitura in leituras:
        isrc = normalizar_isrc(leitura.isrc)
        if isrc:
            grupos[f"isrc:{isrc}"].append(leitura.caminho)
    return {k: sorted(set(v)) for k, v in grupos.items() if len(set(v)) > 1}


def _raiz(pai: dict[str, str], x: str) -> str:
    """Raiz do conjunto de `x` (união-busca com compressão de caminho)."""
    while pai[x] != x:
        pai[x] = pai[pai[x]]
        x = pai[x]
    return x


def _ligar(conjuntos: tuple[dict[str, list[str]], ...]) -> dict[str, str]:
    """Liga num só conjunto todos os arquivos que aparecem juntos em algum grupo."""
    pai: dict[str, str] = {}
    for conjunto in conjuntos:
        for caminhos in conjunto.values():
            for caminho in caminhos:
                pai.setdefault(caminho, caminho)
            for caminho in caminhos[1:]:
                pai[_raiz(pai, caminho)] = _raiz(pai, caminhos[0])
    return pai


def unir_grupos(*conjuntos: dict[str, list[str]]) -> dict[str, list[str]]:
    """Junta grupos que compartilham algum arquivo (um arquivo, um só grupo).

    O grupo unido leva o nome do primeiro grupo de origem em que seus
    arquivos apareceram (ex.: "md5:..." antes de "isrc:...").
    """
    pai = _ligar(conjuntos)
    nomes: dict[str, str] = {}
    for conjunto in conjuntos:
        for chave, caminhos in conjunto.items():
            if caminhos:
                nomes.setdefault(_raiz(pai, caminhos[0]), chave)
    unidos: dict[str, list[str]] = defaultdict(list)
    for caminho in pai:
        unidos[_raiz(pai, caminho)].append(caminho)
    return {
        nomes[raiz]: sorted(membros)
        for raiz, membros in sorted(unidos.items(), key=lambda i: nomes[i[0]])
        if len(membros) > 1
    }


def agrupar_versoes(leituras: Iterable[LeituraFaixa]) -> list[dict[str, Any]]:
    """Grupos "mesma música, gravações diferentes" (só informativo).

    Mesmo primeiro artista e mesmo título-base, mas ISRC diferente (ou, sem
    ISRC, arquivos diferentes). Quem tem o MESMO ISRC é a mesma gravação e
    entra como uma só versão. Cada versão mostra os qualificadores do título.
    """
    por_obra: dict[tuple[str, str], list[LeituraFaixa]] = defaultdict(list)
    for leitura in leituras:
        base, _marcas = separar_titulo(leitura.titulo)
        chave = (_primeiro_artista(leitura.artista), chave_texto(base))
        if chave[0] and len(chave[1]) >= 2:
            por_obra[chave].append(leitura)
    grupos: list[dict[str, Any]] = []
    for membros in por_obra.values():
        versoes = _versoes_distintas(membros)
        if len(versoes) > 1:
            grupos.append(_descrever_obra(versoes))
    return sorted(grupos, key=lambda g: g["obra"].casefold())


def _versoes_distintas(membros: list[LeituraFaixa]) -> list[list[LeituraFaixa]]:
    """Agrupa os arquivos pela gravação: mesmo ISRC válido = a mesma versão."""
    por_gravacao: dict[str, list[LeituraFaixa]] = defaultdict(list)
    for leitura in membros:
        isrc = normalizar_isrc(leitura.isrc)
        por_gravacao[isrc or f"arquivo:{leitura.caminho}"].append(leitura)
    return list(por_gravacao.values())


def _descrever_obra(versoes: list[list[LeituraFaixa]]) -> dict[str, Any]:
    primeira = versoes[0][0]
    base, _ = separar_titulo(primeira.titulo)
    itens: list[dict[str, Any]] = []
    for arquivos in versoes:
        amostra = arquivos[0]
        _, marcas = separar_titulo(amostra.titulo)
        itens.append(
            {
                "titulo": amostra.titulo,
                "qualificadores": sorted(marcas),
                "isrc": normalizar_isrc(amostra.isrc),
                "duracao_s": round(amostra.duracao_s, 1),
                "arquivos": sorted(a.caminho for a in arquivos),
            }
        )
    itens.sort(key=lambda i: (len(i["qualificadores"]), i["titulo"].casefold()))
    return {"obra": f"{primeira.artista} — {base}", "versoes": itens}
