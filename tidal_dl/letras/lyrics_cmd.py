"""Comando de letras retroativas para uma biblioteca já baixada.

Equivalente ao ``lyrics`` do qobuz-dl-ultra, com o vocabulário do Tidal:
varre FLAC/M4A/MP3, lê artista/álbum/faixa/ISRC e o ``TIDALTRACKID`` dos
metadados locais e busca a letra na mesma cascata do download -- a letra
do próprio Tidal primeiro (quando há ID gravado e login), depois a
cascata do ultra-core respeitando ``lyrics_providers``/tradução do
config.ini (ou ``--provedor``) e o ``--proxy``. As demais chaves de
letra do config valem como no download: ``lyrics_fallback = false``
limita a busca à letra do próprio Tidal, ``only_synced_lyrics``
descarta a letra plana e ``embed_lyrics = false`` grava só o ``.lrc``
(quando há sincronizada e ``save_lrc``). Arquivos que já possuem
letra são preservados por padrão; ``--force`` é a única opção que os
substitui. Salvaguardas iguais às do qobuz: ``--dry-run``,
``--max-workers`` (máximo efetivo 3), ``--resume``/``--incremental`` e
undo (``--undo``/``--undo-list``/``--no-undo``/``--undo-force``, cobrindo
letra embutida e ``.lrc``; ver ``retro_journal``). Sem login, a cascata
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
from tidal_dl.letras import lyrics

AUDIO_EXTENSIONS = {".flac", ".m4a", ".mp3", ".mp4"}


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
    track_id, _album_id = extrair_ids(tags)
    return AudioInfo(
        path,
        _value(tags, "ARTIST"),
        _value(tags, "TITLE"),
        _value(tags, "ALBUM"),
        bool(existing),
        track_id,
        _value(tags, "ISRC"),
        lyrics_text=str(existing or ""),
        lyrics_source=_value(tags, "LYRICS_SOURCE") or aberto.letra_fonte_uslt,
        lyrics_lang=_value(tags, "LYRICS_LANG"),
        lyrics_bilingual=_value(tags, "LYRICS_BILINGUAL") in ("1", "true", "True"),
        comment=_value(tags, "COMMENT"),
        aberto=aberto,
    )


def write_lyrics(
    path: str,
    plain: str,
    synced: str,
    source: str = "",
    language: str = "unknown",
    bilingual: bool = False,
    traducao_automatica: bool = False,
    audio: Any = None,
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
    frame USLT e o idioma dele é o ISO 639-2 do núcleo (``uslt_lang``);
    a plana vai também no ``TXXX:UNSYNCEDLYRICS`` (como FLAC/M4A guardam
    ``UNSYNCEDLYRICS`` à parte) e, sem plana nova, o frame existente é
    preservado -- gravar a sincronizada não apaga a plana guardada.
    """
    from tidal_dl.tags.comentario import atualizar_comentario  # noqa: PLC0415

    idioma = str(language or "").strip()
    idioma_conhecido = idioma if idioma.lower() != "unknown" else ""
    lang_tag = (idioma or "unknown") if synced and source else idioma_conhecido
    linha = (
        lyrics.linha_comentario_letra(
            source,
            synced=bool(synced),
            language=language,
            bilingual=bilingual,
            traducao_automatica=traducao_automatica,
        )
        if source and (synced or plain)
        else ""
    )
    suffix = os.path.splitext(path)[1].lower()
    if suffix == ".flac":
        from mutagen.flac import FLAC  # noqa: PLC0415

        audio = audio if audio is not None else FLAC(path)
        if synced:
            audio["LYRICS"] = [synced]
        if plain:
            audio["UNSYNCEDLYRICS"] = [plain]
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
        audio["\xa9lyr"] = [synced or plain]
        if plain:
            audio["----:com.apple.iTunes:UNSYNCEDLYRICS"] = [MP4FreeForm(plain.encode("utf-8"))]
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
        tags.delall("USLT")
        tags.add(
            USLT(
                encoding=3,
                lang=uslt_lang(language, bilingual),
                desc=source or "",
                text=synced or plain,
            )
        )
        if plain:
            # Plana à parte, como no FLAC/M4A; sem plana nova o
            # TXXX:UNSYNCEDLYRICS existente fica (preservado acima, pois
            # só os USLT foram apagados).
            tags.delall("TXXX:UNSYNCEDLYRICS")
            tags.add(
                TXXX(
                    encoding=3,
                    desc="UNSYNCEDLYRICS",
                    text=plain,
                )
            )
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
                        if not str(f.desc or "").strip()
                        and any(str(t).strip() for t in (f.text or []))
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


_LRC_LINHA = re.compile(r"^\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]\s*(.*)$")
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
    linhas = []
    for linha in str(synced or "").splitlines():
        achado = _LRC_LINHA.match(linha.strip())
        if not achado:
            if linha.strip():
                linhas.append((None, linha))
            continue
        tempo = _tempo_ms(achado.group(1), achado.group(2), achado.group(3))
        texto = achado.group(4).strip()
        linhas.append((tempo, texto, linha.strip()))
    saida = []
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
    """Settings do comando: config + flags (``--provedor`` e tradução
    automática opt-in vencem o config.ini, sem tocar o original)."""
    provedores = getattr(args, "lyrics_providers", None)
    automatica = bool(getattr(args, "lyrics_auto_translation", False))
    if not provedores and not automatica:
        return settings
    import copy  # noqa: PLC0415

    efetivo = copy.copy(settings) if settings is not None else None
    if efetivo is None:
        from tidal_dl.configuracao.settings import TidalDLSettings  # noqa: PLC0415

        efetivo = TidalDLSettings()
    if provedores:
        from tidal_dl.letras.lyrics import normalizar_provedores_tidal  # noqa: PLC0415

        efetivo.lyrics_providers = ",".join(normalizar_provedores_tidal(provedores))
    if automatica:
        efetivo.lyrics_auto_translation = True
    return efetivo


def _estado_lrc(path: str) -> tuple[bool, bool, bool]:
    """``(existe, marca_automatica, bilingue)`` do ``.lrc`` ao lado do áudio.

    Bilíngue pelo cabeçalho ``[la:en+pt]`` ou pela marca de tradução
    automática no ``[by:]`` -- é o que protege o sidecar de rebaixamento
    sem confundir o destino dele com o da letra embutida.
    """
    try:
        with open(os.path.splitext(path)[0] + ".lrc", encoding="utf-8", errors="replace") as handle:
            cabecalho = handle.read(4096)
    except OSError:
        return False, False, False
    marca = lyrics.tem_marca_traducao_automatica(cabecalho)
    bilingue = marca or bool(re.search(r"^\[la:[^\]]*\+[^\]]*\]", cabecalho, re.MULTILINE))
    return True, marca, bilingue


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
    settings = _settings_efetivo(args, settings)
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
    save_lrc = bool(getattr(settings, "save_lrc", True))
    # Mesmas chaves do download: sem fallback a cascata não roda,
    # only_synced descarta a plana e embed_lyrics=false só grava .lrc.
    fallback = bool(getattr(settings, "lyrics_fallback", True))
    only_synced = bool(getattr(settings, "only_synced_lyrics", False))
    embed = bool(getattr(settings, "embed_lyrics", True))
    stats = {
        "found": 0,
        "updated": 0,
        "skipped": 0,
        "missing": 0,
        "failed": 0,
        "updated_pausas": 0,
        "unchanged_pausas": 0,
    }
    if refazer:
        # --refazer-pausas nunca usa o progresso do lyrics normal: ele só
        # confere pausas e não pode marcar como "feito" arquivos que o
        # lyrics normal ainda precisa analisar (mesmo aviso do qobuz).
        if getattr(args, "incremental", False) or getattr(args, "resume", False):
            ui.warn(
                "--resume e --incremental não valem com --refazer-pausas "
                "(este modo não grava progresso); a pasta toda é conferida."
            )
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
            buscador.fechar()
            if own_http and http is not None:
                await http.aclose()
            ui.error(
                f"Não foi possível criar o registro para desfazer ({exc}). "
                "Nada foi alterado. Use --no-undo para rodar sem backup."
            )
            return 1
    try:
        # arquivos_alvo (watch incremental): só os novos/alterados,
        # sem varrer a biblioteca inteira; raiz/progresso são os mesmos.
        files = list(arquivos_alvo) if arquivos_alvo is not None else list(iter_audio_files(root))
        pulados = 0
        if progresso is not None:
            files, pulados = progresso.filter_pending(files)
        if limit > 0:
            files = files[:limit]
        ap = ui.apresentacao()
        pares_cabecalho: list = [
            ("Pasta raiz", root),
            ("Arquivos", f"{len(files)}" + (f" (+{pulados} pulados)" if pulados else "")),
        ]
        if dry:
            pares_cabecalho.append(
                ui.Par(
                    "SIMULAÇÃO",
                    "nenhum arquivo será alterado (--dry-run)",
                    tom_rotulo="amarelo",
                )
            )
        if refazer:
            pares_cabecalho.append(
                (
                    "Modo",
                    "refazer pausas ♪ ♪ ♪ (só letras do Tidal que já "
                    "têm o símbolo; nada mais é inserido nem trocado)",
                )
            )
        else:
            pares_cabecalho.append(
                (
                    "Modo",
                    "substituir existentes" if force else "preencher ausentes",
                )
            )
            pares_cabecalho.append(
                (
                    "Tradução automática",
                    "ligada (Google Tradutor web não oficial; linhas da letra "
                    "enviadas ao Google, só sem tradução humana)"
                    if bool(getattr(settings, "lyrics_auto_translation", False))
                    else "desligada",
                )
            )
            pares_cabecalho.append(
                (
                    "Gravação",
                    "letra embutida" + (" + .lrc" if save_lrc else "") if embed else "só o .lrc",
                )
            )
        pares_cabecalho.append(("Paralelismo", f"{workers} arquivo(s) por vez"))
        ap.emitir(
            ap.painel("LETRAS RETROATIVAS", pares=pares_cabecalho),
            ap.legenda_cores(
                [
                    ("verde", "letra seria inserida ou alterada" if dry else "letra inserida ou alterada"),
                    ("amarelo", "atenção: algo ficou pendente"),
                    ("cinza", "nada a alterar"),
                    ("vermelho", "erro ao ler ou gravar"),
                ]
            ),
        )
        if not files:
            ap.emitir(
                ap.conclusao(
                    "Nenhum arquivo de áudio encontrado nesta pasta.",
                    status="atencao",
                )
            )
            if diario is not None:
                diario.fechar()
            if progresso is not None:
                progresso.finish()
            return 0

        def bloco(titulo: str, indice: int, status: str, resultado: str, extras: list | None = None) -> None:
            detalhes = [("Resultado", resultado)] + list(extras or [])
            ui.blank()
            ap.emitir(
                ap.bloco_item(
                    ui.BlocoItem(
                        titulo,
                        status=status,
                        indice=(indice, len(files)),
                        detalhes=detalhes,
                    )
                )
            )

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
            chave = (
                info.track_id,
                info.artist.casefold(),
                info.title.casefold(),
                info.album.casefold(),
                info.isrc.casefold(),
                fallback,
            )
            tarefa = _cache_busca.get(chave)
            if tarefa is None:
                tarefa = asyncio.ensure_future(
                    buscador.buscar(
                        resposta_tidal=resposta,
                        artist=info.artist,
                        title=info.title,
                        album=info.album,
                        isrc=info.isrc,
                        fallback=fallback,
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

        def _gravar_sessao(info: Any, path: str, *args: Any) -> None:
            write_lyrics(path, *args, audio=info.aberto.audio if info.aberto else None)

        def _estado_depois(info: Any) -> Any:
            """Estado depois (tags da sessão + .lrc já gravado), sem reler o áudio."""
            if diario is not None and info.aberto is not None:
                from tidal_dl.tags.sessao import atualizar_tags  # noqa: PLC0415

                return diario.estado_de_aberto(atualizar_tags(info.aberto))
            return None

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
            if embed:
                await asyncio.to_thread(
                    _gravar_sessao, info, path, plain, refeita, "Tidal", idioma, False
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
            if diario is not None:
                depois = await asyncio.to_thread(_estado_depois, info)
                await asyncio.to_thread(diario.record, snap, depois)
            bloco(titulo, indice, "alterado", f"Pausas ♪ ♪ ♪ refeitas: {len(pausas_atuais)} → {len(novas)}")
            return "pausas_refeitas"

        async def processar(index: int, path: str) -> None:
            status = "ok"
            try:
                info = await asyncio.to_thread(read_audio_info, path)
                titulo = f"{info.artist} - {info.title}".strip(" -") or os.path.basename(path)
                if refazer:
                    status = await processar_refazer(titulo, index, path, info)
                elif not info.artist or not info.title:
                    stats["missing"] += 1
                    status = "sem_tags"
                    bloco(titulo, index, "atencao", "tags ARTIST/TITLE ausentes")
                elif (
                    info.has_lyrics
                    and not force
                    and embed
                    and not lyrics.tem_marca_traducao_automatica(info.comment)
                    and not (save_lrc and _estado_lrc(path)[1])
                ):
                    # Com embed_lyrics=false o alvo é o .lrc: letra
                    # embutida existente não pula a geração dele. Bilíngue
                    # com "tradução automática" no COMMENT não pula: ela
                    # não é tradução humana e pode ser trocada por uma.
                    stats["skipped"] += 1
                    status = "ja_tinha"
                    bloco(titulo, index, "inalterado", "já tem letra embutida (use --force para substituir)")
                else:
                    resposta = None
                    if api is not None and info.track_id:
                        resposta = await _resposta_tidal(info.track_id)
                    resultado = await buscador.buscar(
                        resposta_tidal=resposta,
                        artist=info.artist,
                        title=info.title,
                        album=info.album,
                        isrc=info.isrc,
                        fallback=fallback,
                    )
                    plain, synced = resultado.plain, resultado.lrc or ""
                    if only_synced and not synced:
                        plain = ""  # só sincronizada, como no download
                    # Proteção por destino, nunca rebaixar: embutida
                    # humana não é trocada sem --force (mesmo com .lrc
                    # automático ao lado), automática só sai por humana,
                    # .lrc bilíngue idem -- e destino ausente (embutida
                    # ou .lrc) pode ser preenchido sem bloquear o outro.
                    marca_audio = lyrics.tem_marca_traducao_automatica(info.comment)
                    _lrc_existe, marca_lrc, lrc_bilingue = (
                        _estado_lrc(path) if save_lrc else (False, False, False)
                    )
                    humana = bool(
                        resultado.bilingual
                        and not getattr(resultado, "traducao_automatica", False)
                        and (plain or synced)
                    )
                    escreve_embed = bool(
                        embed
                        and (plain or synced)
                        and (force or not info.has_lyrics or (marca_audio and humana))
                    )
                    escreve_lrc = bool(
                        save_lrc
                        and synced
                        and (force or not lrc_bilingue or humana)
                        # Revisita de áudio automático não sobrescreve
                        # .lrc existente sem marca (ajuste manual) sem
                        # --force: só preenche ausente ou troca o
                        # automático por humana.
                        and not (marca_audio and not force and _lrc_existe and not marca_lrc)
                    )
                    upgrade_automatica = bool(
                        humana and ((marca_audio and escreve_embed) or (marca_lrc and escreve_lrc))
                    )
                    if (marca_audio or marca_lrc) and not escreve_embed and not escreve_lrc:
                        stats["skipped"] += 1
                        status = "traducao_automatica_mantida"
                        bloco(
                            titulo,
                            index,
                            "inalterado",
                            "tradução automática mantida: nenhuma tradução "
                            "humana encontrada (nada rebaixado)",
                        )
                    elif not plain and not synced:
                        stats["missing"] += 1
                        status = "sem_letra"
                        if only_synced and resultado.plain:
                            bloco(
                                titulo,
                                index,
                                "atencao",
                                "só letra plana encontrada e "
                                "only_synced_lyrics (só sincronizada) "
                                "está ligado; nada gravado",
                            )
                        else:
                            bloco(titulo, index, "atencao", "nenhum provedor encontrou letra")
                    elif not escreve_embed and not escreve_lrc:
                        # embed_lyrics=false e sem .lrc para gravar:
                        # achou, mas o config manda não gravar nada.
                        stats["found"] += 1
                        stats["skipped"] += 1
                        status = "sem_gravar"
                        bloco(
                            titulo,
                            index,
                            "atencao",
                            "letra encontrada, mas embed_lyrics está "
                            "desligado e não há .lrc para gravar; "
                            "nada gravado",
                            [("Fonte", resultado.source)],
                        )
                    else:
                        stats["found"] += 1
                        if dry:
                            destino = (
                                "letra embutida + .lrc"
                                if escreve_embed and escreve_lrc
                                else "letra embutida"
                                if escreve_embed
                                else "só o .lrc"
                            )
                            bloco(
                                titulo,
                                index,
                                "alterado",
                                (
                                    "encontraria tradução humana p/ trocar a automática"
                                    if upgrade_automatica
                                    else f"encontraria letra (gravaria {destino})"
                                ),
                                [("Fonte", resultado.source)],
                            )
                        else:
                            snap = await asyncio.to_thread(_snapshot, info, path)
                            if escreve_embed:
                                await asyncio.to_thread(
                                    _gravar_sessao,
                                    info,
                                    path,
                                    plain,
                                    synced,
                                    resultado.source,
                                    resultado.language,
                                    resultado.bilingual,
                                    bool(getattr(resultado, "traducao_automatica", False)),
                                )
                            if escreve_lrc:
                                lrc_path = os.path.splitext(path)[0] + ".lrc"
                                await asyncio.to_thread(
                                    _gravar_lrc,
                                    lrc_path,
                                    synced,
                                    resultado.source,
                                    resultado.language,
                                    bool(getattr(resultado, "traducao_automatica", False)),
                                )
                            if diario is not None:
                                depois = await asyncio.to_thread(_estado_depois, info)
                                await asyncio.to_thread(diario.record, snap, depois)
                            stats["updated"] += 1
                            bloco(
                                titulo,
                                index,
                                "alterado",
                                (
                                    "tradução automática trocada por humana"
                                    if upgrade_automatica
                                    else "letra atualizada"
                                ),
                                [("Fonte", resultado.source)],
                            )
            except Exception as exc:
                stats["failed"] += 1
                status = "falha"
                bloco(os.path.basename(path), index, "erro", str(exc), [("Arquivo", path)])
            if progresso is not None:
                progresso.record(path, status)

        async def executar(indice: int, path: str) -> None:
            await processar(indice + 1, path)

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
        if refazer:
            linhas_resumo = [
                ui.LinhaResumo("Arquivos analisados", len(files), "faixas encontradas na pasta"),
                ui.LinhaResumo(
                    "Pausas que seriam refeitas" if dry else "Pausas refeitas",
                    stats["updated_pausas"],
                    "símbolos ♪ ♪ ♪ recalculados",
                    tom="verde" if stats["updated_pausas"] else "cinza",
                ),
                ui.LinhaResumo("Sem alteração", stats["unchanged_pausas"], "nada a refazer", tom="cinza"),
                ui.LinhaResumo(
                    "Erros",
                    stats["failed"],
                    "falhas ao ler ou gravar",
                    tom="vermelho" if stats["failed"] else "cinza",
                ),
            ]
        else:
            linhas_resumo = [
                ui.LinhaResumo("Arquivos analisados", len(files), "faixas encontradas na pasta"),
                ui.LinhaResumo("Com letra encontrada", stats["found"], "algum provedor devolveu letra"),
                ui.LinhaResumo(
                    "Seriam atualizados" if dry else "Atualizados",
                    stats["updated"] if not dry else stats["found"],
                    "letra embutida e/ou .lrc",
                    tom="verde" if (stats["updated"] or dry and stats["found"]) else "cinza",
                ),
                ui.LinhaResumo("Já tinham letra", stats["skipped"], "preservadas sem --force", tom="cinza"),
                ui.LinhaResumo(
                    "Sem letra",
                    stats["missing"],
                    "nenhum provedor encontrou",
                    tom="amarelo" if stats["missing"] else "cinza",
                ),
                ui.LinhaResumo(
                    "Erros",
                    stats["failed"],
                    "falhas ao ler ou gravar",
                    tom="vermelho" if stats["failed"] else "cinza",
                ),
            ]
        blocos_resumo: list = [
            ap.resumo(
                "Resumo da simulação" if dry else "Resumo",
                linhas_resumo,
                conclusao=(
                    "Simulação concluída -- nenhum arquivo foi alterado."
                    if dry
                    else "Letras retroativas concluídas."
                ),
                status_conclusao="erro" if stats["failed"] else "alterado",
                comando=(
                    "tidal-dl lyrics"
                    + (" --refazer-pausas" if refazer else "")
                    + (
                        " --lyrics-auto-translation"
                        if bool(getattr(args, "lyrics_auto_translation", False))
                        else ""
                    )
                    + f" {root}"
                )
                if dry
                else "",
                rotulo_comando="Para aplicar de verdade",
            )
        ]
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


def _gravar_lrc(
    path: str, synced: str, source: str = "", language: str = "", traducao_automatica: bool = False
) -> None:
    """``.lrc`` com cabeçalho [by:]/[la:] e marcas normalizadas (núcleo)."""
    conteudo = lyrics.conteudo_arquivo_lrc(synced, source, language, traducao_automatica)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(conteudo if conteudo.endswith("\n") else conteudo + "\n")
