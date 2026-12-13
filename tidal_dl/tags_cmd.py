"""Comando ``tags`` retroativo mínimo: normaliza as tags do que já está no disco.

Varre uma pasta (FLAC/MP3/M4A), lê as tags de cada arquivo pelo núcleo
compartilhado (``ultra_core.tags.ler_tags``) e regrava pelo mesmo núcleo
(``gravar_tags``), normalizando o que já existe: campos multivalorados
(``ARTIST "A, B"`` vira dois valores, protegendo nomes com vírgula), pares
número/total e as link tags do Tidal derivadas das linhas de link do
COMMENT (``Faixa Tidal: https://...`` -> ``TIDAL_TRACK_URL``).

É a fatia mínima, de propósito: SEM rede e SEM API -- não busca metadado
novo, não inventa valor, não renomeia nem move arquivo. (O comando
retroativo completo do qobuz-dl-ultra, que consulta a API e remonta o
dicionário inteiro, é escopo de fatia futura.)

Preservação (o critério da Fase 2): a capa embutida fica, e só os campos
conhecidos de ``CAMPOS_NORMALIZADOS`` entram no dicionário regravado. Todo
o resto -- vocabulário de outro serviço (``QOBUZTRACKID``,
``QOBUZ_APP_TRACK_URL``, ``APPLE_MUSIC_*``...) e chaves desconhecidas --
não é mencionado e o núcleo o preserva intacto
(``preservar_desconhecidas=True``, o padrão). Mencionar o vocabulário
alheio seria o erro: no MP3, uma link tag do Qobuz lida sem o vocabulário
dele voltaria como TXXX em vez do frame WXXX original.

``.mp4`` fica fora: aqui é contêiner de vídeo (ver ``tag_video_file``),
não faixa de áudio para retaguear.
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from typing import Any

from tidal_dl import ui
from tidal_dl.metadata import vocabulario_tidal

EXTENSOES = {".flac", ".mp3", ".m4a"}

# Campos que o comando normaliza/regrava: os que o núcleo sabe traduzir
# para cada contêiner mais o vocabulário do Tidal. Fora da lista = não
# mencionado = preservado intacto pelo núcleo.
CAMPOS_NORMALIZADOS = frozenset(
    {
        "TITLE", "ARTIST", "ALBUMARTIST", "ALBUM", "GENRE",
        "TRACKNUMBER", "TRACKTOTAL", "DISCNUMBER", "DISCTOTAL",
        "DATE", "YEAR", "ISRC", "BARCODE", "COPYRIGHT", "BPM",
        "LYRICS", "UNSYNCEDLYRICS", "COMMENT",
        "COMPOSER", "LABEL", "CONDUCTOR", "LYRICIST", "PERFORMER",
        "WORK", "MEDIATYPE", "ENCODER", "LANGUAGE",
        "ARTISTSORT", "ALBUMARTISTSORT", "ALBUMSORT", "TITLESORT",
        "COMPILATION", "ITUNESADVISORY",
        "REPLAYGAIN_TRACK_GAIN", "REPLAYGAIN_TRACK_PEAK",
        "REPLAYGAIN_ALBUM_GAIN", "REPLAYGAIN_ALBUM_PEAK",
        "TIDALTRACKID", "TIDALALBUMID",
        "MUSICBRAINZ_TRACKID", "MUSICBRAINZ_ALBUMID", "MUSICBRAINZ_ARTISTID",
    }
)


@dataclass
class ResultadoArquivo:
    path: str
    rotulo: str = ""
    mudancas: list[str] = field(default_factory=list)


def iter_tag_files(root: str):
    """FLAC/MP3/M4A sob ``root``, em ordem estável (pasta e nome)."""
    for folder, dirs, names in os.walk(os.path.expanduser(root)):
        dirs.sort()
        for name in sorted(names):
            if os.path.splitext(name)[1].lower() in EXTENSOES:
                yield os.path.join(folder, name)


def _resumo(valores: list[str] | None) -> str:
    if not valores:
        return "(ausente)"
    texto = " | ".join(valores)
    if len(texto) > 80:
        texto = texto[:77] + "..."
    return repr(texto)


def _dicionario_normalizacao(antes: dict[str, list[str]]) -> dict[str, Any]:
    """Dicionário a regravar: só campos conhecidos, prontos p/ normalizar.

    Campo multivalorado com UM valor vai como texto (``"A, B"``), não como
    lista: o núcleo grava sequência como está, e é o texto que ele quebra em
    valores múltiplos protegendo nomes com vírgula. Com vários valores, a
    lista vai como está (já é multivalorado de verdade).
    """
    from ultra_core.tags import CAMPOS_MULTI_VALOR_PADRAO  # noqa: PLC0415

    dicionario: dict[str, Any] = {}
    for chave, valores in antes.items():
        if chave not in CAMPOS_NORMALIZADOS:
            continue
        if chave in CAMPOS_MULTI_VALOR_PADRAO and len(valores) == 1:
            dicionario[chave] = valores[0]
        else:
            dicionario[chave] = list(valores)
    return dicionario


def _esperado(antes: dict[str, list[str]], ext: str) -> dict[str, list[str]]:
    """Como os campos normalizados ficam depois da regravação (prévia exata).

    Espelha o que ``gravar_tags`` faz com o dicionário entregue: normalização
    de valores (multivalorado, espaços), ``YEAR``/``DATE`` no MP3/M4A (data
    completa vence; ano sozinho vira a data) e link tags do Tidal
    sincronizadas com o COMMENT existente (link que saiu do COMMENT, sai).
    """
    from ultra_core.tags import OpcoesTags, normalizar_tags, urls_do_comentario  # noqa: PLC0415

    vocabulario = vocabulario_tidal()
    novas = normalizar_tags(_dicionario_normalizacao(antes), OpcoesTags())
    if ext != ".flac":
        if novas.get("DATE"):
            novas.pop("YEAR", None)
        elif novas.get("YEAR"):
            novas["DATE"] = novas.pop("YEAR")
    if ext == ".m4a":
        # tmpo/rtng são inteiros no contêiner: "120.0" volta como "120".
        for chave in ("BPM", "ITUNESADVISORY"):
            if novas.get(chave):
                try:
                    novas[chave] = [str(int(float(novas[chave][0])) or 1)
                                    if chave == "ITUNESADVISORY"
                                    else str(int(float(novas[chave][0])))]
                except ValueError:
                    pass
    urls = urls_do_comentario("\n".join(antes.get("COMMENT", [])), vocabulario)
    for campo in vocabulario.campos_link:
        if campo in urls:
            novas[campo] = [urls[campo]]
        else:
            novas.pop(campo, None)
    return novas


def _mudancas(antes: dict[str, list[str]], ext: str) -> list[str]:
    esperado = _esperado(antes, ext)
    chaves = sorted(set(esperado) | set(vocabulario_tidal().campos_link))
    return [
        f"{chave}: {_resumo(antes.get(chave))} -> {_resumo(esperado.get(chave))}"
        for chave in chaves
        if antes.get(chave) != esperado.get(chave)
    ]


def processar_arquivo(path: str, *, dry_run: bool = False) -> ResultadoArquivo:
    """Lê, calcula as mudanças e (fora do ``--dry-run``) regrava um arquivo.

    Regrava mesmo sem mudança de valor: a normalização também é do
    contêiner (frame/átomo no lugar certo), e o relatório separa quem só
    foi regravado de quem mudou de valor. Capa e vocabulário alheio são
    preservados pelo núcleo (``capa=None`` + padrão de preservação).
    """
    from ultra_core.tags import OpcoesTags, gravar_tags, ler_tags  # noqa: PLC0415

    vocabulario = vocabulario_tidal()
    antes = ler_tags(path, vocabulario)
    ext = os.path.splitext(path)[1].lower()
    artista = (antes.get("ARTIST") or [""])[0]
    titulo = (antes.get("TITLE") or [""])[0]
    resultado = ResultadoArquivo(
        path=path,
        rotulo=f"{artista} - {titulo}".strip(" -") or os.path.basename(path),
        mudancas=_mudancas(antes, ext),
    )
    if not dry_run:
        gravar_tags(path, _dicionario_normalizacao(antes), capa=None,
                    opcoes=OpcoesTags(),
                    vocabulario=vocabulario)
    return resultado


async def cmd_tags(args: Any, *, directory: str) -> int:
    root = os.path.expanduser(getattr(args, "DIR", None) or directory)
    if not os.path.isdir(root):
        ui.error(f"Pasta não encontrada: {root}")
        return 1
    dry = bool(getattr(args, "dry_run", False))
    limit = int(getattr(args, "limit", None) or 0)
    files = list(iter_tag_files(root))
    if limit > 0:
        files = files[:limit]
    stats = {"regravados": 0, "com_mudancas": 0, "sem_mudancas": 0, "falhas": 0}
    ui.banner("TIDAL-DL-ULTRA  ·  TAGS RETROATIVAS")
    ui.kv("Pasta", root)
    ui.kv("Arquivos", len(files))
    ui.kv("Modo", "simulação (--dry-run)" if dry else "regravar normalizando (sem rede)")
    for index, path in enumerate(files, start=1):
        try:
            resultado = await asyncio.to_thread(processar_arquivo, path, dry_run=dry)
        except Exception as exc:
            stats["falhas"] += 1
            ui.error(f"[{index}/{len(files)}] {path}: {exc}")
            continue
        rotulo = f"[{index}/{len(files)}] {resultado.rotulo}"
        if resultado.mudancas:
            stats["com_mudancas"] += 1
            ui.info(f"{rotulo}: {'regravaria' if dry else 'regravado'} com "
                    f"{len(resultado.mudancas)} mudança(s)")
            for mudanca in resultado.mudancas:
                ui.detail(mudanca, indent=6)
        else:
            stats["sem_mudancas"] += 1
            ui.skip(f"{rotulo}: já normalizado"
                    + ("" if dry else " (regravado sem mudança de valor)"))
        if not dry:
            stats["regravados"] += 1
    ui.section("RESULTADO")
    for key, label in (
        ("regravados", "Regravados"), ("com_mudancas", "Com mudanças"),
        ("sem_mudancas", "Já normalizados"), ("falhas", "Falhas"),
    ):
        ui.kv(label, stats[key])
    return 1 if stats["falhas"] else 0
