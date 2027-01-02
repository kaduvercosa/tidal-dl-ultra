"""Observa uma pasta e injeta letras em arquivos novos (``watch``).

Espelha o ``watcher.py`` do qobuz-dl-ultra no comportamento: fica rodando
(Ctrl+C para sair), agrupa a chegada de um álbum inteiro numa única
passada (debounce de 15 s sem evento novo) e roda o retro-tagging de
letras só nas subpastas onde apareceu arquivo novo.

A diferença é o mecanismo, que a plataforma impõe: o qobuz usa o extra
``watchdog`` (observer nativo do SO, com polling de reserva no iOS).
Aqui é **polling com a biblioteca padrão** -- nenhuma dependência nova,
compilada ou não, para o a-Shell. Incremental: a foto inicial é completa,
depois cada poll só lista os NOMES das pastas conhecidas (sem stat
dos arquivos: o mtime da pasta no Windows pode não mudar no mesmo
tick da criação da subpasta), faz ``stat`` dos arquivos "quentes"
(novos/alterados, até
estabilizar -- cópia em andamento segura o debounce) e de uma fatia
rotativa dos frios (alteração no local é detectada em prazo limitado
sem stat da biblioteca inteira a cada 2 s). O retro-tagging roda só nos
arquivos novos/alterados, não na pasta inteira. Arquivos que já estavam
na pasta ao ligar não são processados.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
import time
from typing import Any, Callable, Optional

from tidal_dl import ui

logger = logging.getLogger(__name__)

AUDIO_EXTENSIONS = (".flac", ".mp3", ".m4a")
DEBOUNCE_PADRAO = 15
POLL_PADRAO = 2.0


def _snapshot(directory: str) -> dict[str, tuple[int, int]]:
    """Foto ``{caminho: (mtime_ns, tamanho)}`` dos áudios sob a pasta."""
    foto: dict[str, tuple[int, int]] = {}
    for root, _dirs, files in os.walk(directory):
        for name in files:
            if not name.lower().endswith(AUDIO_EXTENSIONS):
                continue
            path = os.path.join(root, name)
            try:
                stat = os.stat(path)
            except OSError:
                continue  # sumiu no meio da varredura; a próxima foto decide
            foto[path] = (stat.st_mtime_ns, stat.st_size)
    return foto


def _pastas_alteradas(antes: dict[str, tuple[int, int]], depois: dict[str, tuple[int, int]]) -> set[str]:
    """Pastas com arquivo novo ou alterado entre duas fotos."""
    return {os.path.dirname(path) for path, assinatura in depois.items() if antes.get(path) != assinatura}


class _Vigia:
    """Estado incremental do watch (ver docstring do módulo)."""

    def __init__(self, directory: str):
        self.raiz = directory
        self.pastas: dict[str, int] = {}
        self._nomes_pastas: dict[str, frozenset] = {}
        self.arquivos: dict[str, tuple[int, int]] = {}
        self.quentes: set[str] = set()
        self._cursor = 0
        for root, dirs, files in os.walk(directory):
            self._registrar_pasta(root, [*dirs, *files])
            for name in files:
                if name.lower().endswith(AUDIO_EXTENSIONS):
                    self._registrar_arquivo(os.path.join(root, name))

    def _registrar_pasta(self, pasta: str, nomes: Any = None) -> None:
        # ``nomes`` reaproveita a listagem já feita: listar de novo
        # guardava no cache uma faixa que chegou entre as duas
        # listagens sem registrá-la p/ processamento.
        try:
            self.pastas[pasta] = os.stat(pasta).st_mtime_ns
            self._nomes_pastas[pasta] = (
                frozenset(nomes) if nomes is not None else frozenset(os.listdir(pasta))
            )
        except OSError:
            self.pastas.pop(pasta, None)
            self._nomes_pastas.pop(pasta, None)

    def _registrar_arquivo(self, caminho: str) -> tuple[int, int] | None:
        try:
            stat = os.stat(caminho)
        except OSError:
            return None
        assinatura = (stat.st_mtime_ns, stat.st_size)
        self.arquivos[caminho] = assinatura
        return assinatura

    def _listar_pasta(self, pasta: str, alterados: set[str]) -> None:
        """Relista uma pasta cujo mtime mudou: novos somem/entram aqui."""
        try:
            nomes = os.listdir(pasta)
        except OSError:
            return
        self._registrar_pasta(pasta, nomes)
        vistos: set[str] = set()
        for nome in nomes:
            caminho = os.path.join(pasta, nome)
            if os.path.isdir(caminho) and not os.path.islink(caminho):
                if caminho not in self.pastas:
                    # Pasta nova: registra a subárvore inteira.
                    for root, dirs, files in os.walk(caminho):
                        self._registrar_pasta(root, [*dirs, *files])
                        for arquivo in files:
                            if arquivo.lower().endswith(AUDIO_EXTENSIONS):
                                alvo = os.path.join(root, arquivo)
                                if self._registrar_arquivo(alvo) is not None:
                                    alterados.add(alvo)
                                    self.quentes.add(alvo)
                continue
            if not nome.lower().endswith(AUDIO_EXTENSIONS):
                continue
            vistos.add(caminho)
            if caminho not in self.arquivos:
                if self._registrar_arquivo(caminho) is not None:
                    alterados.add(caminho)
                    self.quentes.add(caminho)
        for caminho in [c for c in self.arquivos if os.path.dirname(c) == pasta]:
            if caminho not in vistos and not os.path.exists(caminho):
                del self.arquivos[caminho]
                self.quentes.discard(caminho)

    def _redescobrir_raiz(self, alterados: set[str]) -> None:
        """Raiz reapareceu (volume reconectado): redescobre a subárvore.

        Compara com a última foto: conhecido e igual não é chegada;
        novo ou alterado entra como alterado/quente.
        """
        for root, dirs, files in os.walk(self.raiz):
            self._registrar_pasta(root, [*dirs, *files])
            for name in files:
                if not name.lower().endswith(AUDIO_EXTENSIONS):
                    continue
                caminho = os.path.join(root, name)
                anterior = self.arquivos.get(caminho)
                atual = self._registrar_arquivo(caminho)
                if atual is not None and atual != anterior:
                    alterados.add(caminho)
                    self.quentes.add(caminho)

    def poll(self) -> set[str]:
        """Caminhos novos/alterados desde o poll anterior."""
        alterados: set[str] = set()
        # Quentes de ANTES deste poll: quem é descoberto agora só é
        # comparado no próximo (senão nasce "estável" no mesmo ciclo
        # e o debounce pode expirar no meio da cópia).
        quentes_antes = set(self.quentes)
        if self.raiz not in self.pastas:
            if os.path.isdir(self.raiz):
                self._redescobrir_raiz(alterados)
            return alterados
        # Pastas: só os nomes de cada conhecida (listdir sem stat de
        # arquivo); relista a que ganhou/perdeu entrada. Mtime sozinho
        # não basta: no Windows ele pode ficar no mesmo tick.
        for pasta in list(self.pastas):
            try:
                nomes = frozenset(os.listdir(pasta))
            except OSError:
                del self.pastas[pasta]
                self._nomes_pastas.pop(pasta, None)
                continue
            if nomes != self._nomes_pastas.get(pasta):
                self._listar_pasta(pasta, alterados)
        # Quentes: stat todo poll até estabilizar (cópia em andamento).
        for caminho in quentes_antes:
            anterior = self.arquivos.get(caminho)
            atual = self._registrar_arquivo(caminho)
            if atual is None:
                self.quentes.discard(caminho)
                self.arquivos.pop(caminho, None)
            elif atual != anterior:
                alterados.add(caminho)
            else:
                self.quentes.discard(caminho)
        # Frios: fatia rotativa p/ alteração no local sem stat em tudo.
        frios = [c for c in self.arquivos if c not in self.quentes]
        if frios:
            fatia = max(50, len(frios) // 30)
            for indice in range(fatia):
                caminho = frios[(self._cursor + indice) % len(frios)]
                anterior = self.arquivos.get(caminho)
                atual = self._registrar_arquivo(caminho)
                if atual is not None and anterior is not None and atual != anterior:
                    alterados.add(caminho)
                    self.quentes.add(caminho)
            self._cursor = (self._cursor + fatia) % len(frios)
        return alterados

    def absorver(self, caminhos: list[str]) -> None:
        """Atualiza as assinaturas após processar (letra gravada não é novidade)."""
        for caminho in caminhos:
            self._registrar_arquivo(caminho)
            self.quentes.discard(caminho)
        # mtime da pasta NÃO é absorvido: arquivo que chegou durante o
        # processamento mudou a pasta e o próximo poll precisa relistar
        # p/ descobri-lo (o .lrc novo também muda, mas não é áudio).


async def _processar_letras(
    target_dir: str,
    arquivos: list[str] | None = None,
    settings: Any = None,
    lyrics_auto_translation: bool = False,
    args_letra: Any = None,
    api: Any = None,
    http: Any = None,
) -> None:
    """Retro-tagging de letras da pasta (o comando ``lyrics``, sem login).

    As settings do config e o opt-in da flag valem também no
    monitoramento: sem passá-los, ``lyrics --watch
    --lyrics-auto-translation`` aceitava a flag e buscava desligado.
    """
    import argparse

    from tidal_dl.letras.lyrics_cmd import cmd_lyrics

    await cmd_lyrics(
        argparse.Namespace(
            DIR=None,
            force=bool(getattr(args_letra, "force", False)),
            dry_run=bool(getattr(args_letra, "dry_run", False)),
            limit=None,
            lyrics_providers=getattr(args_letra, "lyrics_providers", None),
            lyrics_auto_translation=bool(lyrics_auto_translation),
            no_lyrics_auto_translation=bool(getattr(args_letra, "no_lyrics_auto_translation", False)),
            only_synced_lyrics=bool(getattr(args_letra, "only_synced_lyrics", False)),
            no_only_synced_lyrics=bool(getattr(args_letra, "no_only_synced_lyrics", False)),
            lyrics_format=getattr(args_letra, "lyrics_format", None),
            lyrics_location=getattr(args_letra, "lyrics_location", None),
            lyrics_ttml=bool(getattr(args_letra, "lyrics_ttml", False)),
            lyrics_word_sync=bool(getattr(args_letra, "lyrics_word_sync", False)),
            lyrics_translation_layout=getattr(args_letra, "lyrics_translation_layout", None),
            lyrics_separate_translation=bool(getattr(args_letra, "lyrics_separate_translation", False)),
            no_lyrics_separate_translation=bool(getattr(args_letra, "no_lyrics_separate_translation", False)),
        ),
        directory=target_dir,
        settings=settings,
        api=api,
        http=http,
        arquivos_alvo=arquivos,
    )


def _aceita_arquivos(processar: Callable[..., Any]) -> bool:
    """O processador recebe também a lista de arquivos da rodada?

    Pela assinatura (2º parâmetro posicional ou ``*args``), sem
    atributo dinâmico pendurado na função: o padrão
    (``_processar_letras``) aceita; processador simples de um
    argumento (testes/uso externo) segue recebendo só a pasta.
    """
    try:
        parametros = inspect.signature(processar).parameters.values()
    except (TypeError, ValueError):
        return False
    posicionais = [
        p
        for p in parametros
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    return len(posicionais) >= 2 or any(p.kind is inspect.Parameter.VAR_POSITIONAL for p in parametros)


async def watch_directory(
    directory: str,
    *,
    processar: Optional[Callable[..., Any]] = None,
    debounce_seconds: float = DEBOUNCE_PADRAO,
    poll_seconds: float = POLL_PADRAO,
    sleep: Callable[..., Any] = asyncio.sleep,
    relogio: Callable[[], float] = time.monotonic,
    max_ciclos: Optional[int] = None,
) -> None:
    """Observa ``directory`` recursivamente até Ctrl+C (ou ``max_ciclos``).

    ``processar(pasta)`` é o retro-tagging de cada pasta afetada (padrão:
    letras via ``cmd_lyrics``); falha numa pasta não impede as outras.
    """
    if not os.path.isdir(directory):
        raise NotADirectoryError(f"Pasta não encontrada: {directory}")
    processar = processar or _processar_letras

    vigia = await asyncio.to_thread(_Vigia, directory)
    ui.ok(f"Observando '{directory}' -- retro-tagging automático ativado. Ctrl+C para parar.")
    pendentes: dict[str, set[str]] = {}
    ultima_mudanca = relogio()
    ciclos = 0
    while max_ciclos is None or ciclos < max_ciclos:
        ciclos += 1
        # Watch esperando mudança é o desenho do modo: linha viva sem
        # permanente (aguardando_usuario), nunca demora incomum.
        from tidal_dl.auxiliares.demora import vigia_padrao, vigiar_async

        async with vigiar_async(
            "monitorando a pasta",
            motivo="usuario",
            aguardando_usuario=True,
        ) as espera_demora:
            if sleep is asyncio.sleep:
                await vigia_padrao().dormir_async(float(poll_seconds), espera_demora)
            else:
                await sleep(poll_seconds)
        alterados = await asyncio.to_thread(vigia.poll)
        if alterados:
            for caminho in alterados:
                pendentes.setdefault(os.path.dirname(caminho), set()).add(caminho)
            ultima_mudanca = relogio()
            continue
        if pendentes and relogio() - ultima_mudanca >= debounce_seconds:
            ui.info(f"Atividade detectada em {len(pendentes)} pasta(s) -- rodando retro-tagging...")
            rodada = {pasta: sorted(arquivos) for pasta, arquivos in pendentes.items()}
            pendentes = {}
            for target_dir in sorted(rodada):
                try:
                    if _aceita_arquivos(processar):
                        await processar(target_dir, rodada[target_dir])
                    else:
                        await processar(target_dir)
                except Exception as exc:
                    ui.warn(f"Falha no retro-tagging automático de '{target_dir}': {exc}")
            # A escrita das letras muda o mtime dos processados: absorve
            # as assinaturas novas. Arquivo que CHEGOU durante o
            # processamento entra na próxima rodada.
            processados = [caminho for arquivos in rodada.values() for caminho in arquivos]
            await asyncio.to_thread(vigia.absorver, processados)
            chegados = await asyncio.to_thread(vigia.poll)
            for caminho in chegados:
                pendentes.setdefault(os.path.dirname(caminho), set()).add(caminho)
            if pendentes:
                ultima_mudanca = relogio()


async def cmd_watch(
    args: Any,
    *,
    directory: str,
    processar: Optional[Callable[..., Any]] = None,
    settings: Any = None,
    api: Any = None,
    http: Any = None,
) -> int:
    """``watch [PASTA]`` (e as flags legadas ``--watch``/``lyrics --watch``)."""
    root = os.path.expanduser(getattr(args, "DIR", None) or directory)
    if not os.path.isdir(root):
        ui.error(f"Pasta não encontrada: {root}")
        return 1
    if processar is None:
        automatica = bool(getattr(args, "lyrics_auto_translation", False)) and not bool(
            getattr(args, "no_lyrics_auto_translation", False)
        )

        if api is None and settings is not None and not getattr(settings, "lyrics_fallback", True):
            ui.warn("Sem login e lyrics_fallback=false: sem letra. Rode `tidal-dl login`.")

        async def processar(pasta: str, arquivos: list[str] | None = None) -> None:
            await _processar_letras(
                pasta,
                arquivos,
                settings=settings,
                lyrics_auto_translation=automatica,
                args_letra=args,
                api=api,
                http=http,
            )

    try:
        await watch_directory(root, processar=processar)
    except KeyboardInterrupt:
        ui.error("Monitoramento interrompido pelo usuário (CTRL+C).")
        return 130  # Ctrl+C = 130 nos dois programas
    return 0
