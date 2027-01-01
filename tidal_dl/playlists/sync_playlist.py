"""Sincronização playlist do Tidal ⇄ pasta local (``sync-playlist``/``sp``).

Mesma semântica do ``sync_playlist.py`` do qobuz-dl-ultra: compara os
IDs da playlist remota com os arquivos da pasta, baixa o que falta,
tira o que saiu e atualiza o ``.m3u8`` na ordem remota. O que muda é
só o que a plataforma impõe:

- a pasta é a mesma do ``dl`` de playlist (``playlist_folder`` do
  config, padrão ``Playlist/<nome>``), para não duplicar a biblioteca;
- os formatos varridos são FLAC/MP3/M4A e a tag de ID é
  ``TIDALTRACKID`` (lida pelo ``ultra_core.tags.ler_tags``, que também
  lê o vocabulário do Qobuz numa biblioteca mista);
- órfão não vai para a lixeira do sistema (o tidal não depende de
  ``send2trash`` e o a-Shell não tem lixeira): vai para
  ``<pasta>/_removidas/``, recuperável, como as sobras do
  ``duplicates`` vão para ``_duplicatas``. Nada é apagado;
- arquivo sem tag de ID nunca é removido: é reconhecido por ISRC ou
  por título **e** artista (igual ao qobuz) e conta como sincronizado;
- link de playlist (``.playlist_links.json``, faixa que mora na pasta
  do álbum) conta como sincronizado e, se sair da playlist, só o link
  some -- o arquivo do álbum nunca é tocado. (Quem cria links no
  qobuz é a absorção álbum→playlist; no tidal ela ainda não existe,
  mas o sync já respeita links presentes na pasta.)
- exclusão só depois de todos os downloads novos darem certo.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
from typing import Any, Callable, Optional

from ultra_core.biblioteca.nomes import caminho_playlist

from tidal_dl import ui
from tidal_dl.api.models import Track
from tidal_dl.auxiliares import executores
from tidal_dl.auxiliares.marcador_explicito import titulo_exibicao_de
from tidal_dl.auxiliares.utils import parse_url
from tidal_dl.biblioteca.identidade import chave_texto, normalizar_isrc
from tidal_dl.nucleo.exceptions import DownloadError, TidalDLException

logger = logging.getLogger(__name__)

EXTENSOES = (".flac", ".mp3", ".m4a")
PASTA_REMOVIDAS = "_removidas"
LINKS_FILENAME = ".playlist_links.json"
_PASTAS_IGNORADAS = {PASTA_REMOVIDAS, "_duplicatas"}


# --------------------------------------------------------------------- tags
def _ler_tags(path: str) -> dict[str, str]:
    """ID/ISRC/título/artista do arquivo (vazios se não der para ler)."""
    try:
        from tidal_dl.tags.sessao import abrir_audio

        tags = abrir_audio(path).tags
    except Exception as exc:
        logger.debug("Falha ao ler tags de %s: %s", path, exc)
        return {"id": "", "isrc": "", "title": "", "artist": ""}

    def campo(nome: str) -> str:
        valores = tags.get(nome) or []
        return str(valores[0]).strip() if valores else ""

    return {
        "id": campo("TIDALTRACKID"),
        "isrc": campo("ISRC"),
        "title": campo("TITLE"),
        "artist": campo("ARTIST"),
    }


def _scan_local_tracks(
    directory: str,
) -> tuple[dict[str, list[str]], list[str], dict[str, dict[str, str]]]:
    """``({id: [caminhos]}, [sem_tag], {sem_tag: info})`` numa varredura só.

    A info dos sem-tag (ISRC/título/artista) já sai deste parse: o
    casamento sem tag não relê o arquivo uma segunda vez.
    """
    local: dict[str, list[str]] = {}
    sem_tag: list[str] = []
    infos: dict[str, dict[str, str]] = {}
    for root, dirs, files in os.walk(directory):
        dirs[:] = [d for d in dirs if d not in _PASTAS_IGNORADAS]
        for fname in sorted(files):
            if not fname.lower().endswith(EXTENSOES):
                continue
            fpath = os.path.join(root, fname)
            info = _ler_tags(fpath)
            if info["id"].isdigit():
                local.setdefault(info["id"], []).append(fpath)
            else:
                sem_tag.append(fpath)
                infos[fpath] = info
    return local, sem_tag, infos


# ------------------------------------------------- reconhecimento sem tag
def _titulos_aceitos(item: Track) -> set[str]:
    chaves = {chave_texto(item.title), chave_texto(item.full_title)}
    chaves.discard("")
    return chaves


def _artistas_aceitos(item: Track) -> set[str]:
    nomes = [a.name for a in item.artists] + [item.artist.name, item.artist_names]
    return {chave for chave in map(chave_texto, nomes) if chave}


def _artista_confere(artista_local: str, aceitos: set[str]) -> bool:
    """Entende 'A, B', 'A & B' e 'A feat. B' (igual ao qobuz)."""
    if chave_texto(artista_local) in aceitos:
        return True
    partes = re.split(r"[,;/&]|\bfeat\.?|\bft\.?", artista_local or "", flags=re.I)
    return any(chave_texto(parte) in aceitos for parte in partes)


def _casar_sem_tag(
    arquivos: list[str],
    pendentes: dict[str, Track],
    infos: Optional[dict[str, dict[str, str]]] = None,
) -> dict[str, str]:
    """``{id_remoto: caminho}`` dos sem-tag que já são faixas pendentes.

    1) ISRC igual (identifica a gravação). 2) Título E artista iguais
    depois de normalizar: título sozinho não basta, e candidato com
    ISRC válido divergente do remoto nunca casa pelo título (edição
    limpa x explícita são gravações diferentes; devin #210). Um arquivo só
    serve para uma faixa. Índices por ISRC e por título normalizado:
    o casamento é linear, não pendentes x arquivos com normalização
    repetida a cada par. A ordem de desempate é a de antes (arquivos
    ordenados, ISRC antes de título/artista, pendentes na ordem dada).
    """
    if infos is None:
        infos = {caminho: _ler_tags(caminho) for caminho in sorted(arquivos)}
    por_isrc: dict[str, list[str]] = {}
    por_titulo: dict[str, list[str]] = {}
    for caminho in sorted(arquivos):
        info = infos.get(caminho) or {}
        isrc = normalizar_isrc(info.get("isrc"))
        if isrc:
            por_isrc.setdefault(isrc, []).append(caminho)
        titulo = chave_texto(info.get("title"))
        if titulo:
            por_titulo.setdefault(titulo, []).append(caminho)
    usados: set[str] = set()
    casados: dict[str, str] = {}
    for tid, item in pendentes.items():
        escolhido: str | None = None
        isrc = normalizar_isrc(item.isrc)
        if isrc:
            escolhido = next((c for c in por_isrc.get(isrc, []) if c not in usados), None)
        if escolhido is None:
            artistas = _artistas_aceitos(item)
            candidatos: list[str] = []
            vistos: set[str] = set()
            for titulo in _titulos_aceitos(item):
                for candidato in por_titulo.get(titulo, []):
                    if candidato not in vistos:
                        vistos.add(candidato)
                        candidatos.append(candidato)
            # Desempate igual ao de antes: primeiro arquivo ordenado.
            for candidato in sorted(candidatos):
                if candidato in usados:
                    continue
                isrc_local = normalizar_isrc((infos.get(candidato) or {}).get("isrc"))
                if isrc and isrc_local and isrc_local != isrc:
                    continue
                if _artista_confere((infos.get(candidato) or {}).get("artist", ""), artistas):
                    escolhido = candidato
                    break
        if escolhido:
            casados[tid] = escolhido
            usados.add(escolhido)
    return casados


# --------------------------------------------------------------------- links
def _load_links(folder: str) -> dict[str, str]:
    try:
        with open(os.path.join(folder, LINKS_FILENAME), encoding="utf-8") as f:
            data = json.load(f)
        links = data.get("links", {}) if isinstance(data, dict) else {}
        return {str(k): str(v) for k, v in links.items()}
    except (OSError, ValueError):
        return {}


def _valid_links(folder: str) -> dict[str, str]:
    """``{id: caminho absoluto}`` só dos links cujo arquivo ainda existe."""
    out = {}
    for tid, rel in _load_links(folder).items():
        path = os.path.normpath(os.path.join(folder, rel))
        if os.path.isfile(path):
            out[tid] = path
    return out


def _remove_links(folder: str, track_ids: Any) -> None:
    """Remove vários links com UMA leitura e UMA gravação do JSON."""
    links = _load_links(folder)
    removidos = [links.pop(str(track_id), None) for track_id in track_ids]
    if all(valor is None for valor in removidos):
        return
    path = os.path.join(folder, LINKS_FILENAME)
    if not links:
        try:
            os.remove(path)
        except OSError:
            pass
        return
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"links": links}, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def _remove_link(folder: str, track_id: str) -> None:
    _remove_links(folder, [track_id])


def _rebase_if_under_root(path: str, old_root: str, new_root: str) -> str:
    """Rebaseia somente caminhos pertencentes ao root original."""
    path_abs = os.path.abspath(path)
    old_abs = os.path.abspath(old_root)
    try:
        if os.path.commonpath((path_abs, old_abs)) != old_abs:
            return path
    except ValueError:
        return path
    return os.path.join(new_root, os.path.relpath(path_abs, old_abs))


def _rebase_target(path: str, old_root: str, new_root: str) -> str:
    """Rebaseia destino interno; um destino externo cai no root efetivo por basename."""
    rebased = _rebase_if_under_root(path, old_root, new_root)
    if rebased != path:
        return rebased
    try:
        if os.path.commonpath((os.path.abspath(path), os.path.abspath(new_root))) == os.path.abspath(
            new_root
        ):
            return path
    except ValueError:
        pass
    return os.path.join(new_root, os.path.basename(path.rstrip(os.sep)))


# ------------------------------------------------------------------ remoção
def _destino_livre(pasta: str, nome: str, ocupados: Optional[set[str]] = None) -> str:
    """Nome livre em ``pasta``; com ``ocupados`` (chaves de colisão já lá), sem stat por candidato."""
    base, ext = os.path.splitext(nome)
    candidato_nome = nome
    n = 2
    # ``ocupados`` já vem como CHAVES de colisão (caixa/NFC-NFD),
    # construídas uma vez pelo chamador: em volume que ignora caixa,
    # "Demo.flac" arquivado bloqueia "demo.flac" (grafia literal
    # sobrescreveria), sem renormalizar o destino a cada faixa.
    from tidal_dl.compatibilidade.plataforma import chave_colisao

    while (
        chave_colisao(candidato_nome) in ocupados
        if ocupados is not None
        else os.path.exists(os.path.join(pasta, candidato_nome))
    ):
        candidato_nome = f"{base} ({n}){ext}"
        n += 1
    if ocupados is not None:
        ocupados.add(chave_colisao(candidato_nome))
    return os.path.join(pasta, candidato_nome)


def _mover_para_removidas(folder: str, path: str, ocupados: Optional[set[str]] = None) -> bool:
    """Move o órfão (e .lrc/.ttml ao lado) para ``_removidas/``; nada é apagado."""
    destino_dir = os.path.join(folder, PASTA_REMOVIDAS)
    ok = True
    # Um nome-base livre p/ o conjunto áudio+.lrc/.ttml: escolher separado
    # arquivava "demo (2).flac" com "demo.lrc" e a letra se perdia
    # do áudio (a leitura procura pelo nome-base do áudio).
    origens = [
        o
        for o in (path, os.path.splitext(path)[0] + ".lrc", os.path.splitext(path)[0] + ".ttml")
        if os.path.isfile(o)
    ]
    if not origens:
        return ok
    try:
        os.makedirs(destino_dir, exist_ok=True)
    except OSError as exc:
        ui.error(f"Falha ao mover {path}: {exc}")
        return False
    from tidal_dl.compatibilidade.plataforma import chave_colisao

    base_audio = os.path.splitext(os.path.basename(path))[0]
    # Cada origem guarda a própria extensão: se o áudio já saiu
    # (ex.: symlink quebrado após arquivar o alvo) e só resta o
    # sidecar, a letra arquiva como sidecar, nunca com extensão de áudio.
    extensoes = [os.path.splitext(origem)[1] for origem in origens]
    candidato_base = base_audio
    n = 2
    while True:
        nomes = [candidato_base + ext for ext in extensoes]
        if ocupados is not None:
            livre = all(chave_colisao(nome) not in ocupados for nome in nomes)
        else:
            livre = all(not os.path.exists(os.path.join(destino_dir, nome)) for nome in nomes)
        if livre:
            break
        candidato_base = f"{base_audio} ({n})"
        n += 1
    if ocupados is not None:
        for nome in nomes:
            ocupados.add(chave_colisao(nome))
    for origem, nome in zip(origens, nomes, strict=True):
        try:
            shutil.move(origem, os.path.join(destino_dir, nome))
            ui.detail(f"[-] Movido para {PASTA_REMOVIDAS}/: {os.path.basename(origem)}")
        except OSError as exc:
            ui.error(f"Falha ao mover {origem}: {exc}")
            ok = False
    return ok


def _clean_empty_dirs(base: str) -> None:
    """Remove subpastas vazias deixadas pela sincronização.

    A foto do walk já diz quem tem arquivo/subpasta: sem ``listdir``
    por pasta. De baixo para cima, pasta cuja subpasta acabou de sair
    também sai se não tiver arquivo.
    """
    entradas = list(os.walk(base, topdown=False))
    por_pasta = {root: (dirs, files) for root, dirs, files in entradas}
    removidas: set[str] = set()
    for root, dirs, _files in entradas:
        for d in dirs:
            if d in _PASTAS_IGNORADAS:
                continue
            dir_path = os.path.join(root, d)
            # Vazia = sem arquivos e toda subpasta dela já removida.
            sub = por_pasta.get(dir_path)
            if sub is not None and (
                sub[1] or any(os.path.join(dir_path, s) not in removidas for s in sub[0])
            ):
                continue
            try:
                os.rmdir(dir_path)
            except OSError:
                logger.debug("Não limpou o diretório %s", dir_path, exc_info=True)
                continue
            removidas.add(dir_path)
            ui.detail(f"[-] Diretório vazio removido: {os.path.relpath(dir_path, base)}")


# --------------------------------------------------------------------- fluxo
async def sync_playlist(
    tidal: Any,
    url: str,
    pasta_destino: Optional[str] = None,
    *,
    auto_confirm: bool = False,
    perguntar: Callable[[str], str] = input,
) -> bool:
    """Espelha a playlist do Tidal na pasta local. True se sincronizou.

    ``tidal`` é o ``TidalDL`` inicializado (``api``/``downloader``/
    ``settings``). Sem ``pasta_destino``, a pasta é a do ``dl`` de
    playlist (``directory`` + ``playlist_folder``).
    """
    parsed = parse_url(url)
    if not parsed or parsed[0] != "playlist":
        ui.error(f"URL não é playlist do Tidal: {url} (tidal.com/browse/playlist/<uuid>)")
        return False
    uuid = parsed[1]

    ap = ui.apresentacao()
    ap.emitir(ap.painel("SINCRONIZAÇÃO DE PLAYLIST", pares=[("URL", url)]))
    ui.step("[1/4] Buscando playlist no Tidal...")
    try:
        playlist = await tidal.api.get_playlist(uuid)
        remote_items = await tidal.api.get_playlist_tracks(uuid)
    except TidalDLException as exc:
        ui.error(f"Não deu para ler a playlist: {exc}")
        return False

    # ID repetido na playlist conta uma vez (igual ao dict do qobuz).
    remote: dict[str, Track] = {}
    for item in remote_items:
        remote.setdefault(str(item.id), item)
    ui.detail(f"Encontradas {len(remote)} faixas na playlist do Tidal.")
    if not remote:
        ui.warn("Playlist vazia: nada p/ sincronizar nem remover.")
        return False

    old_root = tidal.settings.directory
    if pasta_destino:
        target = pasta_destino
    else:
        rel = caminho_playlist(
            playlist.title,
            tidal.settings.playlist_folder,
            playlist_id=uuid,
            creator=playlist.creator,
        )
        # Mesma resolução de colisão/orçamento do download: sem ela o
        # sync abriria a pasta da outra playlist que só difere por
        # caixa/acento e moveria faixas alheias (devin-ai #117).
        from tidal_dl.compatibilidade.plataforma import caminho_final

        target = caminho_final(old_root, rel, reutilizar_sufixo=True)
    try:
        # Sem escrita no destino não se pode inferir que arquivos locais
        # devam ser removidos; o preflight vem antes do scan e do resumo.
        effective_root = tidal.downloader._effective_download_root(old_root, "áudio", write_path=target)
    except DownloadError as exc:
        ui.error(str(exc))
        return False
    if effective_root != old_root:
        target = _rebase_target(target, old_root, effective_root)
        try:
            # O fallback-root foi testado pelo resolver; valide também a
            # subpasta final antes de escanear ou tomar decisões destrutivas.
            tidal.downloader._preflight_download_root(target)
        except OSError as exc:
            ui.error(f"Destino do sync-playlist não gravável ({target}): {exc}. Nada foi removido.")
            return False
    ap.emitir(ap.pares([("Pasta", target)]))
    try:
        await executores.rodar_concluindo("escrita", os.makedirs, target, exist_ok=True)
    except OSError as exc:
        ui.error(f"Não criei a pasta da playlist em {target}: {exc}. Nada foi removido.")
        return False

    ui.step("[2/4] Escaneando pasta local...")
    _scan = await executores.rodar("scan", _scan_local_tracks, target)
    local_tracks, sem_tag = _scan[0], _scan[1]
    infos_sem_tag = _scan[2] if len(_scan) > 2 else None
    ui.detail(
        f"Encontradas {sum(len(v) for v in local_tracks.values())} faixas com tag TIDALTRACKID localmente."
    )
    if sem_tag:
        ui.warn(
            f"{len(sem_tag)} arquivo(s) sem tag TIDALTRACKID: serão "
            "reconhecidos por ISRC ou título+artista e nunca removidos."
        )

    linked = {tid: path for tid, path in _valid_links(target).items() if tid not in local_tracks}
    remote_ids = set(remote)
    local_ids = set(local_tracks) | set(linked)
    orphan_links = set(linked) - remote_ids

    to_download_ids = remote_ids - local_ids
    reconhecidos: dict[str, str] = {}
    if sem_tag and to_download_ids:
        pendentes = {tid: remote[tid] for tid in sorted(to_download_ids)}
        reconhecidos = await asyncio.to_thread(_casar_sem_tag, sem_tag, pendentes, infos_sem_tag)
        if reconhecidos:
            ui.detail(
                f"{len(reconhecidos)} arquivo(s) sem tag reconhecido(s) por "
                "ISRC ou título+artista: não serão baixados de novo."
            )
        to_download_ids -= set(reconhecidos)
    orphan_ids = set(local_tracks) - remote_ids
    orphan_files = [p for tid in sorted(orphan_ids) for p in local_tracks[tid]]
    already = (local_ids & remote_ids) | set(reconhecidos)

    ui.step("[3/4] Resumo da sincronização:")
    ap.emitir(
        ap.pares(
            [
                ("↓ A baixar", f"{len(to_download_ids)} faixas"),
                ("✕ A excluir", f"{len(orphan_files)} arquivos (vão para {PASTA_REMOVIDAS}/)"),
                ("Já sincronizadas", f"{len(already)} faixas"),
            ]
        )
    )

    # Caminhos já presentes, para o .m3u8 sair completo na ordem remota.
    existentes: dict[int, str] = {}
    for tid in already:
        if tid in local_tracks:
            existentes[int(tid)] = local_tracks[tid][0]
        elif tid in linked:
            existentes[int(tid)] = linked[tid]
        elif tid in reconhecidos:
            existentes[int(tid)] = reconhecidos[tid]
    if effective_root != old_root:
        existentes = {
            tid: _rebase_if_under_root(path, old_root, effective_root) for tid, path in existentes.items()
        }
    ordem = list(remote.values())

    if not to_download_ids and not orphan_files:
        await executores.rodar_concluindo("escrita", _remove_links, target, orphan_links)
        if not tidal.settings.no_m3u:
            await executores.rodar_concluindo(
                "escrita",
                tidal.downloader.escrever_m3u8,
                target,
                playlist.title,
                [(item, existentes[item.id]) for item in ordem if item.id in existentes],
            )
        ui.ok("A pasta já está sincronizada com a playlist!")
        return True

    blocos_listas: list = []
    if orphan_files:
        blocos_listas.append(ap.titulo_secao("Arquivos a REMOVER da pasta (movidos, não apagados)"))
        blocos_listas.append(
            ap.lista(
                (os.path.basename(path) for path in orphan_files),
                marcador="✕",
                tom="amarelo",
            )
        )
    if to_download_ids:
        blocos_listas.append(ap.titulo_secao("Faixas a BAIXAR"))
        blocos_listas.append(
            ap.lista(
                (
                    f"{item.artist_names} - {titulo_exibicao_de(item)}"
                    for item in ordem
                    if str(item.id) in to_download_ids
                ),
                marcador="↓",
            )
        )
    if blocos_listas:
        ap.emitir(*blocos_listas)

    if not auto_confirm:
        try:
            answer = perguntar("\nProsseguir com a sincronização? [s/N]: ")
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer.strip().lower() not in ("s", "sim", "y", "yes"):
            ui.warn("Sincronização cancelada pelo usuário.")
            return False

    ui.step("[4/4] Executando sincronização...")
    posicao = {tid: i for i, tid in enumerate(remote, start=1)}
    baixar = [item for item in ordem if str(item.id) in to_download_ids]
    downloads_ok = True
    downloaded = 0
    if baixar:
        result = await tidal.downloader.download_playlist_tracks(
            playlist.title,
            baixar,
            target,
            creator=playlist.creator,
            header_rows=[
                ("Criador", playlist.creator or "?"),
                ("A baixar", f"{len(baixar)} de {len(ordem)} faixas"),
                ("Destino", target),
            ],
            indices=[posicao[str(item.id)] for item in baixar],
            total_indice=len(ordem),
            ordem_m3u=ordem,
            caminhos_existentes=existentes,
            effective_root=effective_root,
            playlist_id=uuid,
            # Sync quer a playlist na pasta dela: --playlist-as-albums
            # e os filtros de seleção são do dl, não da sincronização.
            como_albuns=False,
        )
        downloaded = result.successful - sum(1 for t in result.tracks if t.skipped)
        downloads_ok = result.failed == 0
    else:
        if not tidal.settings.no_m3u:
            await executores.rodar_concluindo(
                "escrita",
                tidal.downloader.escrever_m3u8,
                target,
                playlist.title,
                [(item, existentes[item.id]) for item in ordem if item.id in existentes],
            )

    removed = 0
    removals_ok = True
    if not downloads_ok:
        ui.warn("Remoções canceladas: nem toda faixa nova baixou.")
    else:
        destino_dir = os.path.join(target, PASTA_REMOVIDAS)
        from tidal_dl.compatibilidade.plataforma import chave_colisao

        def _ler_destino() -> set[str]:
            try:
                return {chave_colisao(nome) for nome in os.listdir(destino_dir)}
            except OSError:
                return set()

        ocupados = await executores.rodar("scan", _ler_destino)
        for path in orphan_files:
            if await executores.rodar_concluindo("escrita", _mover_para_removidas, target, path, ocupados):
                removed += 1
            else:
                removals_ok = False
        await executores.rodar_concluindo("escrita", _remove_links, target, orphan_links)
        await executores.rodar_concluindo("escrita", _clean_empty_dirs, target)

    ap.emitir(
        ap.painel(
            "SINCRONIZAÇÃO CONCLUÍDA",
            pares=[
                ("Baixadas", f"{downloaded} faixas"),
                ("Removidas", f"{removed} arquivo(s) para {PASTA_REMOVIDAS}/"),
                ("Total agora", f"{len(remote)} faixas"),
            ],
        )
    )
    return downloads_ok and removals_ok
