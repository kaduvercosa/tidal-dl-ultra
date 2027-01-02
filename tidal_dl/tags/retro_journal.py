"""Progresso e registro de undo dos comandos retroativos (``tags``/``lyrics``).

Mesmo desenho do qobuz-dl-ultra (``tags_progress``/``lyrics_progress`` +
``tags_journal``/``lyrics_journal``), num módulo só porque os dois comandos
do tidal compartilham a mecânica:

* **Progresso** (``<config>/<comando>_progress.json`` + diário
  append-only ``<comando>_progress_<hash>.jsonl`` por pasta):
  assinatura (mtime+tamanho) e resultado de cada arquivo já
  processado. Cada resultado é UMA linha anexada (flush, sem fsync:
  crash do processo não perde; queda de energia pode perder as
  últimas, que o ``--resume`` refaz) em vez de reler/reescrever o
  JSON inteiro a cada lote -- era O(N²). ``start``/``finish``
  compactam: gravam o snapshot JSON (formato de sempre, versão
  antiga lê e só refaz o que estava no diário) e esvaziam o diário
  daquela pasta. Linha rasgada no fim do diário (crash no meio da
  escrita) é ignorada na leitura. ``--resume`` continua uma execução
  interrompida pulando o que terminou e refazendo o que falhou;
  ``--incremental`` só pega arquivo novo ou alterado desde a última
  execução. Estado corrompido/ausente não quebra nada: tudo é
  processado de novo.
* **Diário de undo** (``<config>/<comando>_undo/<AAAAMMDD_HHMMSS>/``):
  antes de gravar, guarda as tags lidas pelo núcleo, a capa embutida e
  (no ``lyrics``/``tags``) os sidecars ``.lrc``/``.ttml`` irmãos; ``--undo`` restaura esse estado,
  recusando arquivo alterado depois da execução (``--undo-force``
  sobrescreve). São mantidas as 5 execuções mais recentes.

Diferença para o qobuz, imposta pelo formato: o diário de lá guarda o
bloco de metadados cru de FLAC/MP3; aqui o estado é o dicionário de tags
+ capa (cobre também M4A). A restauração regrava esse dicionário com
limpeza total pelo núcleo; uma link tag de outro serviço (ex.:
``QOBUZ_APP_TRACK_URL`` num MP3) volta como TXXX em vez do frame WXXX
original -- o valor é o mesmo, o frame pode mudar.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import shutil
import tempfile
import threading
import time
import zlib
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

KEEP_RUNS = 5
# Resultados transitórios: o arquivo é refeito no --resume/--incremental.
STATUS_RETRY = frozenset({"falha", "erro"})


def _assinatura(path: str) -> Optional[list]:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return [info.st_mtime_ns, info.st_size]


def _atomic_write(path: str, text: str) -> None:
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".~tmp_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# Progresso (--resume / --incremental)
# ---------------------------------------------------------------------------


class ProgressoRetro:
    """Estado de uma pasta para um comando retroativo. Use :meth:`open`."""

    def __init__(self, base_dir: str, comando: str, root: str, geracao: Optional[str] = None):
        self.state_path = os.path.join(base_dir, f"{comando}_progress.json")
        self.comando = comando
        self.root = os.path.abspath(root)
        # Geração do comportamento: checkpoint de geração anterior
        # (ou sem geração) não prova arquivo feito nesta -- os feitos
        # são refeitos uma vez (ex.: TITLESORT/ALBUMSORT exato).
        self.geracao = geracao
        self.files: dict[str, dict[str, Any]] = {}
        self.complete = True
        self.known = False
        self._skip = False
        self._lock = threading.Lock()
        self._base_dir = base_dir
        self._diario_handle: Any = None

    @classmethod
    def open(cls, base_dir: str, comando: str, root: str, geracao: Optional[str] = None) -> "ProgressoRetro":
        progresso = cls(base_dir, comando, root, geracao)
        entry = progresso._load().get("roots", {}).get(progresso.root, {})
        if isinstance(entry, dict) and isinstance(entry.get("files"), dict):
            progresso.complete = bool(entry.get("complete", False))
            progresso.known = True
            if geracao is None or entry.get("geracao") == geracao:
                progresso.files = {k: v for k, v in entry["files"].items() if isinstance(v, dict)}
        progresso._replay_diario()
        return progresso

    @property
    def _diario_path(self) -> str:
        marca = hashlib.sha256(self.root.encode("utf-8")).hexdigest()[:16]
        return os.path.join(self._base_dir, f"{self.comando}_progress_{marca}.jsonl")

    def _replay_diario(self) -> None:
        """Aplica as linhas anexadas depois do último snapshot."""
        try:
            # Binário: crash pode rasgar um caractere UTF-8 no meio e
            # o modo texto levantaria UnicodeDecodeError antes do
            # tratamento de linha inválida.
            with open(self._diario_path, "rb") as handle:
                linhas = (
                    handle.read().decode("utf-8", "replace").split("\n")
                )  # splitlines cortaria U+2028/U+2029 do caminho
        except OSError:
            return
        for linha in linhas:
            try:
                item = json.loads(linha)
            except ValueError:
                continue  # linha rasgada de um crash: o arquivo é refeito
            if not isinstance(item, dict) or item.get("root") != self.root:
                continue
            if self.geracao is not None and item.get("geracao") != self.geracao:
                continue
            if item.get("complete") is not None:
                self.complete = bool(item["complete"])
                self.known = True
            chave = item.get("key")
            if isinstance(chave, str) and isinstance(item.get("sig"), list):
                self.files[chave] = {"sig": item["sig"], "status": item.get("status", "ok")}
                self.known = True

    def _anexar(self, item: dict[str, Any]) -> None:
        """Uma linha no diário, com flush (sem fsync: ver topo)."""
        try:
            if self._diario_handle is None:
                os.makedirs(self._base_dir, exist_ok=True)
                self._diario_handle = open(self._diario_path, "a", encoding="utf-8")
            self._diario_handle.write(json.dumps(item, ensure_ascii=False) + "\n")
            self._diario_handle.flush()
        except OSError as exc:
            logger.warning("Não foi possível anexar ao progresso: %s", exc)

    def _fechar_diario(self) -> None:
        if self._diario_handle is not None:
            try:
                self._diario_handle.close()
            except OSError:
                pass
            self._diario_handle = None

    def _load(self) -> dict:
        try:
            with open(self.state_path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) and data.get("version") == 1 else {}

    def _key(self, path: str) -> str:
        try:
            return os.path.relpath(os.path.abspath(path), self.root)
        except ValueError:  # outro drive no Windows
            return os.path.abspath(path)

    @property
    def interrupted(self) -> bool:
        """True se a última execução desta pasta não chegou ao fim."""
        return self.known and not self.complete

    def pending_count(self) -> int:
        """Arquivos com falha na execução anterior (serão refeitos)."""
        return sum(1 for v in self.files.values() if v.get("status") in STATUS_RETRY)

    def enable_skip(self) -> None:
        self._skip = True

    def should_skip(self, path: str) -> bool:
        if not self._skip:
            return False
        item = self.files.get(self._key(path))
        if not item or item.get("status") in STATUS_RETRY:
            return False
        assinatura = _assinatura(path)
        return assinatura is not None and assinatura == item.get("sig")

    def filter_pending(self, files: list[str]) -> tuple[list[str], int]:
        pending = [p for p in files if not self.should_skip(p)]
        return pending, len(files) - len(pending)

    def start(self, keep_done: bool) -> None:
        """Começa uma execução (marca não concluída).

        ``keep_done=False`` (execução completa) zera a lista, para um
        ``--resume`` depois só considerar o que ESTA execução terminou.
        """
        with self._lock:
            if not keep_done:
                self.files = {}
            self.complete = False
            self.known = True
        self.save()

    def record(self, path: str, status: str) -> None:
        """Anota o resultado (chame DEPOIS de gravar o arquivo).

        Append-only: uma linha no diário, sem reler/reescrever o
        estado inteiro. A compactação (snapshot + diário vazio) é do
        ``start``/``finish``.
        """
        assinatura = _assinatura(path)
        if assinatura is None:
            return
        chave = self._key(path)
        with self._lock:
            self.files[chave] = {"sig": assinatura, "status": status}
            linha: dict[str, Any] = {
                "root": self.root,
                "key": chave,
                "sig": assinatura,
                "status": status,
            }
            if self.geracao is not None:
                linha["geracao"] = self.geracao
            self._anexar(linha)

    def finish(self) -> None:
        with self._lock:
            self.complete = True
        self.save()

    def save(self) -> None:
        """Compacta: snapshot JSON de sempre e diário desta pasta vazio."""
        data = self._load() or {"version": 1, "roots": {}}
        with self._lock:
            entrada: dict[str, Any] = {
                "complete": self.complete,
                "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                "files": dict(self.files),
            }
            if self.geracao is not None:
                entrada["geracao"] = self.geracao
            data.setdefault("roots", {})[self.root] = entrada
            try:
                _atomic_write(self.state_path, json.dumps(data, ensure_ascii=False))
            except OSError as exc:
                logger.warning("Não foi possível salvar o progresso: %s", exc)
                return
            # Snapshot gravado: o diário já está dentro dele. Só o
            # desta pasta sai; o de outra raiz (outro processo) fica.
            self._fechar_diario()
            try:
                os.remove(self._diario_path)
            except OSError:
                pass


def abrir_progresso(
    base_dir: Optional[str],
    comando: str,
    root: str,
    *,
    resume: bool,
    incremental: bool,
    dry_run: bool,
    ui: Any,
    geracao: Optional[str] = None,
) -> Optional[ProgressoRetro]:
    """Abre o progresso e aplica a semântica --resume/--incremental do qobuz.

    Sem ``base_dir`` (chamada direta em teste) ou em ``--dry-run`` não há
    progresso gravado: devolve None e tudo é processado.
    """
    if not base_dir or dry_run:
        return None
    progresso = ProgressoRetro.open(base_dir, comando, root, geracao)
    if incremental:
        progresso.enable_skip()
        progresso.start(keep_done=True)
    elif resume:
        if progresso.interrupted or progresso.pending_count():
            progresso.enable_skip()
            ui.step("Retomando: pulando o que já foi feito e refazendo o pendente...")
            progresso.start(keep_done=True)
        else:
            ui.warn("Sem execução interrompida nesta pasta: processando tudo.")
            progresso.start(keep_done=False)
    else:
        if progresso.interrupted:
            ui.warn(f"Última execução do {comando} interrompida: rode com --resume.")
        progresso.start(keep_done=False)
    return progresso


# ---------------------------------------------------------------------------
# Diário de undo
# ---------------------------------------------------------------------------


def _pack(data: Optional[bytes]) -> Optional[str]:
    if data is None:
        return None
    return base64.b64encode(zlib.compress(data)).decode("ascii")


def empacotar_playlists(playlists: list) -> list[dict[str, Any]]:
    """``[(caminho, antes[, depois])]`` -> forma gravável no diário.

    ``depois`` é o conteúdo logo após reapontar: o undo só restaura
    ``antes`` inteiro se a playlist ainda estiver assim; edição
    posterior do usuário é preservada (só a referência volta).
    """
    empacotadas = []
    for item in playlists:
        caminho, conteudo = item[0], item[1]
        depois = item[2] if len(item) > 2 else None
        empacotadas.append(
            {
                "path": os.path.abspath(caminho),
                "conteudo": _pack(conteudo),
                "depois": _pack(depois),
            }
        )
    return empacotadas


def _unpack(text: Optional[str]) -> Optional[bytes]:
    if text is None:
        return None
    return zlib.decompress(base64.b64decode(text))


def _estado_sidecar(caminho: str, extensao: str) -> dict[str, Any]:
    try:
        with open(os.path.splitext(caminho)[0] + extensao, "rb") as handle:
            return {"existe": True, "conteudo": _pack(handle.read())}
    except FileNotFoundError:
        return {"existe": False, "conteudo": None}


def _estado_de_aberto(aberto: Any, incluir_lrc: bool) -> dict[str, Any]:
    """Estado de undo a partir de um parse já feito (sessão)."""
    estado: dict[str, Any] = {
        "path": os.path.abspath(aberto.caminho),
        "tags": {k: list(v) for k, v in aberto.tags.items()},
        "capa": _pack(aberto.capa),
        "lrc": None,
        "ttml": None,
    }
    if incluir_lrc:
        estado["lrc"] = _estado_sidecar(aberto.caminho, ".lrc")
        estado["ttml"] = _estado_sidecar(aberto.caminho, ".ttml")
    return estado


def _estado(path: str, incluir_lrc: bool, tags_conhecidas: Optional[dict] = None) -> dict[str, Any]:
    """Tags + capa (+ sidecars .lrc/.ttml) atuais, num parse só (sessão).

    ``tags_conhecidas`` (pré-varredura) evita confiar num segundo
    dicionário: as tags vêm dela e o parse só busca a capa -- mas
    continua sendo um parse, então o ganho é não abrir duas vezes
    (antes ``ler_tags`` + ``ler_capa``).
    """
    from tidal_dl.tags.sessao import abrir_audio  # noqa: PLC0415

    aberto = abrir_audio(path)
    estado = _estado_de_aberto(aberto, incluir_lrc)
    if tags_conhecidas is not None:
        estado["tags"] = {k: list(v) for k, v in tags_conhecidas.items()}
    return estado


def _hash_estado(estado: dict[str, Any], *, incluir_ttml: bool = True) -> str:
    chaves = ("tags", "capa", "lrc", "ttml") if incluir_ttml else ("tags", "capa", "lrc")
    bruto = json.dumps(
        {k: estado.get(k) for k in chaves},
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(bruto.encode("utf-8")).hexdigest()


class DiarioRetro:
    """Registro de uma execução retroativa (use :meth:`create`)."""

    def __init__(self, run_dir: str, comando: str, incluir_lrc: bool):
        self.run_dir = run_dir
        self.comando = comando
        self.incluir_lrc = incluir_lrc
        self.recorded = 0
        self._lock = threading.Lock()
        self._journal_handle: Any = None

    @property
    def run_id(self) -> str:
        return os.path.basename(self.run_dir)

    @classmethod
    def create(
        cls,
        base_dir: str,
        comando: str,
        root: str,
        *,
        incluir_lrc: bool = False,
        keep: int = KEEP_RUNS,
    ) -> "DiarioRetro":
        base = os.path.join(base_dir, f"{comando}_undo")
        os.makedirs(base, exist_ok=True)
        nome = time.strftime("%Y%m%d_%H%M%S")
        run_dir = os.path.join(base, nome)
        sufixo = 1
        while os.path.exists(run_dir):  # duas execuções no mesmo segundo
            sufixo += 1
            run_dir = os.path.join(base, f"{nome}_{sufixo}")
        os.makedirs(run_dir)
        _atomic_write(
            os.path.join(run_dir, "meta.json"),
            json.dumps(
                {
                    "comando": comando,
                    "root": os.path.abspath(root),
                    "started": time.time(),
                    "incluir_lrc": incluir_lrc,
                },
                ensure_ascii=False,
            ),
        )
        _prune(base, keep=keep)
        return cls(run_dir, comando, incluir_lrc)

    def fechar(self) -> None:
        """Execução sem nenhum arquivo alterado não vira alvo de --undo."""
        if self._journal_handle is not None:
            try:
                self._journal_handle.close()
            except OSError:
                pass
            self._journal_handle = None
        if self.recorded == 0:
            shutil.rmtree(self.run_dir, ignore_errors=True)

    def snapshot(self, path: str, tags_conhecidas: Optional[dict] = None) -> Optional[dict[str, Any]]:
        """Estado ANTES de gravar; None se não deu para ler (não registrar)."""
        try:
            return _estado(path, self.incluir_lrc, tags_conhecidas)
        except Exception as exc:  # diário não pode derrubar o comando
            logger.debug("Sem snapshot de %s: %s", path, exc)
            return None

    def estado_de_aberto(self, aberto: Any) -> Optional[dict[str, Any]]:
        """Estado atual de um parse/sessão já feito (p/ o ``depois``)."""
        return self.snapshot_de_aberto(aberto)

    def snapshot_de_aberto(self, aberto: Any) -> Optional[dict[str, Any]]:
        """Snapshot de um parse que o chamador já fez (sem reler)."""
        try:
            return _estado_de_aberto(aberto, self.incluir_lrc)
        except Exception as exc:
            logger.debug("Sem snapshot de %s: %s", aberto.caminho, exc)
            return None

    def record(
        self,
        snap: Optional[dict[str, Any]],
        depois: Optional[dict[str, Any]] = None,
        *,
        renomeado_para: Optional[str] = None,
        relacionados: Optional[list] = None,
        playlists: Optional[list] = None,
    ) -> bool:
        """Depois de gravar: registra se algo mudou. True se registrou.

        ``depois`` é o estado pós-gravação já conhecido do chamador
        (mesma sessão que gravou); sem ele, relê num parse só.
        Renomeação só de marcador (``renomeado_para`` = caminho novo,
        ``snap`` tirado no antigo) registra mesmo sem mudança de tag: a
        entrada aponta p/ o caminho novo e o undo devolve nome,
        relacionados e playlists reapontadas (``playlists`` =
        ``[{path, conteudo}]`` de antes, conteúdo empacotado).
        """
        if snap is None:
            return False
        caminho_depois = os.path.abspath(renomeado_para) if renomeado_para else snap["path"]
        try:
            if depois is None:
                depois = _estado(caminho_depois, self.incluir_lrc)
        except Exception as exc:
            logger.debug("Sem estado pós-gravação de %s: %s", caminho_depois, exc)
            return False
        if _hash_estado(depois) == _hash_estado(snap) and not renomeado_para:
            return False
        entrada = dict(snap, depois_hash=_hash_estado(depois))
        if renomeado_para:
            entrada["path"] = caminho_depois
            entrada["renomeado_de"] = os.path.abspath(snap["path"])
            entrada["relacionados"] = [
                [os.path.abspath(origem), os.path.abspath(destino)]
                for origem, destino in (relacionados or [])
            ]
            if playlists:
                entrada["playlists"] = playlists
        with self._lock:
            # Append-only com handle mantido + flush por entrada: crash
            # perde no máximo a linha em escrita, nunca as anteriores.
            if self._journal_handle is None:
                self._journal_handle = open(
                    os.path.join(self.run_dir, "journal.jsonl"), "a", encoding="utf-8"
                )
            self._journal_handle.write(json.dumps(entrada, ensure_ascii=False) + "\n")
            self._journal_handle.flush()
            self.recorded += 1
        return True


def _prune(base: str, keep: int = KEEP_RUNS) -> None:
    try:
        runs = sorted(d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d)))
    except OSError:
        return
    for antiga in runs[:-keep] if keep > 0 else runs:
        shutil.rmtree(os.path.join(base, antiga), ignore_errors=True)


def _ler_entradas(run_dir: str) -> list[dict[str, Any]]:
    entradas: list[dict[str, Any]] = []
    try:
        with open(os.path.join(run_dir, "journal.jsonl"), encoding="utf-8") as handle:
            for linha in handle:
                if linha.strip():
                    entradas.append(json.loads(linha))
    except (OSError, ValueError):
        pass
    return entradas


def list_runs(base_dir: str, comando: str) -> list[dict[str, Any]]:
    """Execuções guardadas, da mais recente à mais antiga."""
    base = os.path.join(base_dir, f"{comando}_undo")
    runs: list[dict[str, Any]] = []
    try:
        nomes = sorted(os.listdir(base), reverse=True)
    except OSError:
        return runs
    for nome in nomes:
        run_dir = os.path.join(base, nome)
        if not os.path.isdir(run_dir):
            continue
        meta: dict[str, Any] = {}
        try:
            with open(os.path.join(run_dir, "meta.json"), encoding="utf-8") as handle:
                meta = json.load(handle)
        except (OSError, ValueError):
            pass
        runs.append(
            {
                "id": nome,
                "root": meta.get("root", ""),
                "started": meta.get("started"),
                "arquivos": len(_ler_entradas(run_dir)),
            }
        )
    return runs


def _devolver_referencia_playlist(
    conteudo: bytes, caminho_playlist: str, path: str, renomeado_de: Any
) -> Optional[bytes]:
    """Troca a referência ao nome renomeado de volta ao original.

    Só linhas que resolvem p/ ``path`` (nome atual); o resto da
    playlist — inclusive edições posteriores — fica intacto. None
    se nenhuma linha aponta p/ ele.
    """
    if not renomeado_de:
        return None
    nome_original = os.path.basename(str(renomeado_de))
    alvo = os.path.abspath(path)
    pasta_playlist = os.path.dirname(os.path.abspath(caminho_playlist))
    texto = conteudo.decode("utf-8", "surrogateescape")
    linhas: list[str] = []
    trocou = False
    for linha in texto.splitlines(keepends=True):
        corpo = linha.rstrip("\r\n")
        fim = linha[len(corpo) :]
        referencia = corpo.strip().replace("\\", "/")
        if referencia and not referencia.startswith("#"):
            resolvido = (
                os.path.abspath(referencia)
                if os.path.isabs(referencia)
                else os.path.abspath(os.path.join(pasta_playlist, referencia))
            )
            if resolvido == alvo:
                pai = os.path.dirname(referencia)
                prefixo = corpo[: len(corpo) - len(corpo.lstrip())]
                novo_ref = f"{pai}/{nome_original}" if pai else nome_original
                linha = f"{prefixo}{novo_ref}{fim}"
                trocou = True
        linhas.append(linha)
    if not trocou:
        return None
    return "".join(linhas).encode("utf-8", "surrogateescape")


_CAMPOS_VERBATIM_UNDO = frozenset(
    {"TITLE", "TITLESORT", "ALBUM", "ALBUMSORT", "UNSYNCEDLYRICS", "LYRICS", "LYRICS_TTML"}
)


def _restaurar_verbatim(path: str, tags: dict[str, Any]) -> None:
    """Devolve verbatim os campos que a escrita do núcleo canonicaliza.

    Undo restaura, não corrige: TITLE ``Song`` com RATING=Explicit
    voltava ``Song 🅴`` porque o ``gravar_tags`` do núcleo novo
    canonicaliza o marcador a partir da evidência, e plano/TTML/
    word-sync existentes eram filtrados na escrita. Depois da
    restauração normal, estes campos voltam crus (mutagen), com o
    valor de antes -- ou saem, se não existiam antes.
    """
    campos = {
        str(chave).upper(): [str(v) for v in (valor if isinstance(valor, (list, tuple)) else [valor])]
        for chave, valor in (tags or {}).items()
        if str(chave).upper() in _CAMPOS_VERBATIM_UNDO or str(chave).upper().startswith("LYRICS-")
    }
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".flac":
            from mutagen.flac import FLAC

            audio: Any = FLAC(path)
            if audio.tags is None:
                audio.add_tags()
            for chave in list(audio.tags.keys()):
                if chave.upper() in _CAMPOS_VERBATIM_UNDO or chave.upper().startswith("LYRICS-"):
                    del audio.tags[chave]
            for chave, valores in campos.items():
                audio[chave.upper()] = valores
            audio.save()
        elif ext == ".mp3":
            import mutagen.id3 as id3

            try:
                quadros = id3.ID3(path)
            except id3.ID3NoHeaderError:
                quadros = id3.ID3()
            mapa = {"TITLE": "TIT2", "TITLESORT": "TSOT", "ALBUM": "TALB", "ALBUMSORT": "TSOA"}
            for chave, fid in mapa.items():
                quadros.delall(fid)
                if chave in campos:
                    quadros.add(getattr(id3, fid)(encoding=3, text=campos[chave]))
            for quadro in list(quadros.getall("USLT")):
                quadros.delall(quadro.HashKey)
            for quadro in list(quadros.getall("TXXX")):
                if str(getattr(quadro, "desc", "")).upper() in _CAMPOS_VERBATIM_UNDO or str(
                    getattr(quadro, "desc", "")
                ).upper().startswith("LYRICS-"):
                    quadros.delall(quadro.HashKey)
            # Um valor: USLT (onde o leitor/player procura; plano em
            # TXXX ficava invisível após o undo). Multivalor: TXXX com
            # a lista original -- juntar num USLT só mesclava versões
            # e a separação não era recuperável (Devin #215).
            for chave, descricao in (("LYRICS", ""), ("UNSYNCEDLYRICS", "UNSYNCEDLYRICS")):
                if chave not in campos:
                    continue
                if len(campos[chave]) == 1:
                    quadros.add(id3.USLT(encoding=3, lang="eng", desc=descricao, text=campos[chave][0]))
                else:
                    quadros.add(id3.TXXX(encoding=3, desc=chave, text=campos[chave]))
            for chave, valores in campos.items():
                if chave not in mapa and chave not in ("LYRICS", "UNSYNCEDLYRICS"):
                    quadros.add(id3.TXXX(encoding=3, desc=chave.upper(), text=valores))
            quadros.save(path)
        elif ext in (".m4a", ".mp4"):
            from mutagen.mp4 import MP4, MP4FreeForm

            audio_mp4: Any = MP4(path)
            if audio_mp4.tags is None:
                audio_mp4.add_tags()
            mapa = {
                "TITLE": "©nam",
                "TITLESORT": "sonm",
                "ALBUM": "©alb",
                "ALBUMSORT": "soal",
                "LYRICS": "©lyr",
            }
            for chave, atomo in mapa.items():
                audio_mp4.tags.pop(atomo, None)
                if chave in campos:
                    audio_mp4[atomo] = campos[chave]
            for chave in list(audio_mp4.tags.keys()):
                if str(chave).startswith("----:"):
                    nome = str(chave).rsplit(":", 1)[-1].upper()
                    if nome in _CAMPOS_VERBATIM_UNDO or nome.startswith("LYRICS-"):
                        del audio_mp4.tags[chave]
            for chave, valores in campos.items():
                if chave not in mapa:
                    audio_mp4[f"----:com.apple.iTunes:{chave.upper()}"] = [
                        MP4FreeForm(v.encode("utf-8")) for v in valores
                    ]
            audio_mp4.save()
    except Exception:
        logger.debug("Sem restauração verbatim em %s", path, exc_info=True)


def _restaurar(entrada: dict[str, Any]) -> None:
    from ultra_core.tags import OpcoesTags  # noqa: PLC0415

    from tidal_dl.auxiliares.marcador_explicito import gravar_atomico, preparar_temporario  # noqa: PLC0415
    from tidal_dl.tags.metadata import gravar_tags_com_ordenacao, vocabulario_tidal  # noqa: PLC0415

    path = entrada["path"]
    # Preflight da renomeação/playlists ANTES de tocar nas tags:
    # recusar depois deixaria o arquivo meio restaurado e o próximo
    # --undo o trataria como alterado.
    renomeado_de_pre = entrada.get("renomeado_de")
    if renomeado_de_pre and os.path.abspath(renomeado_de_pre) != os.path.abspath(path):
        pares_pre = [(origem, destino) for origem, destino in entrada.get("relacionados") or []]
        for origem, destino in [*pares_pre, (renomeado_de_pre, path)]:
            if os.path.islink(destino):
                raise OSError(f"não desfaço renomeação de link simbólico: {destino}")
            if os.path.lexists(origem):
                raise OSError(f"origem da renomeação ocupada: {origem}")
    for playlist_pre in entrada.get("playlists") or []:
        if os.path.islink(playlist_pre.get("path", "")):
            raise OSError(f"não desfaço playlist que virou link simbólico: {playlist_pre.get('path')}")
    # Temporários das playlists ANTES de tags/nome: pasta sem escrita
    # recusa aqui, com tudo intacto p/ tentar de novo (Devin). Modo
    # da playlist preservado no temporário.
    playlists_preparadas: list[tuple[str, str, bytes]] = []
    try:
        for playlist in entrada.get("playlists") or []:
            caminho_playlist = playlist.get("path", "")
            conteudo_playlist = _unpack(playlist.get("conteudo"))
            if conteudo_playlist is None or os.path.islink(caminho_playlist):
                continue
            if not os.path.isfile(caminho_playlist):
                continue
            try:
                with open(caminho_playlist, "rb") as handle:
                    atual_playlist = handle.read()
            except OSError:
                continue
            depois_playlist = _unpack(playlist.get("depois"))
            if depois_playlist is not None and atual_playlist == depois_playlist:
                restaurado: Optional[bytes] = conteudo_playlist
            else:
                restaurado = _devolver_referencia_playlist(
                    atual_playlist, caminho_playlist, path, entrada.get("renomeado_de")
                )
                if restaurado is None:
                    continue
            assert restaurado is not None
            playlists_preparadas.append(
                (caminho_playlist, preparar_temporario(caminho_playlist, restaurado), atual_playlist)
            )
    except BaseException:
        for _caminho, tmp_pre, _lido in playlists_preparadas:
            try:
                os.remove(tmp_pre)
            except OSError:
                pass
        raise
    # Valor de antes volta como estava (sort errado inclusive: undo
    # restaura, não corrige); a representação sai canônica e o legado
    # de ordenação não ressuscita ao lado dela.
    gravar_tags_com_ordenacao(
        path,
        {k: list(v) for k, v in (entrada.get("tags") or {}).items()},
        capa=_unpack(entrada.get("capa")),
        opcoes=OpcoesTags(
            multi_value_fields=frozenset(),
            preservar_desconhecidas=False,
            aplicar_link_tags=False,
        ),
        vocabulario=vocabulario_tidal(),
    )
    from tidal_dl.tags.comentario import restaurar_excedentes

    restaurar_excedentes(path, (entrada.get("tags") or {}).get("COMMENT"), aplicar_link_tags=False)
    _restaurar_verbatim(path, entrada.get("tags") or {})
    for chave, extensao in (("lrc", ".lrc"), ("ttml", ".ttml")):
        sidecar = entrada.get(chave)
        if sidecar is None:
            continue  # diário antigo sem a chave: não toca no arquivo
        sidecar_path = os.path.splitext(path)[0] + extensao
        if sidecar.get("existe"):
            conteudo = _unpack(sidecar.get("conteudo")) or b""
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(sidecar_path) or ".", prefix=".~undo_")
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(conteudo)
                os.replace(tmp, sidecar_path)
            except BaseException:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise
        elif os.path.exists(sidecar_path):
            os.remove(sidecar_path)
    # Renomeação só de marcador: devolve nome e relacionados, e as
    # playlists reapontadas voltam ao conteúdo de antes. Destino
    # ocupado/link recusa (erro do arquivo, resto do undo segue).
    renomeado_de = entrada.get("renomeado_de")
    if renomeado_de and os.path.abspath(renomeado_de) != os.path.abspath(path):
        pares = [(origem, destino) for origem, destino in entrada.get("relacionados") or []]
        for origem, destino in [*pares, (renomeado_de, path)]:
            if os.path.islink(destino):
                raise OSError(f"não desfaço renomeação de link simbólico: {destino}")
            if os.path.lexists(origem):
                raise OSError(f"origem da renomeação ocupada: {origem}")
        movidos: list[tuple[str, str]] = []
        try:
            for origem, destino in [*pares, (renomeado_de, path)]:
                if os.path.lexists(destino):
                    os.rename(destino, origem)
                    movidos.append((origem, destino))
        except OSError:
            for origem, destino in reversed(movidos):
                try:
                    os.rename(origem, destino)
                except OSError:
                    pass
            raise
    # Publica as playlists preparadas; se falhar, devolve o nome com
    # marcador p/ o diário continuar válido numa nova tentativa.
    try:
        for caminho_playlist, tmp_pre, lido_antes in playlists_preparadas:
            # Editada durante o undo: não apaga a edição -- recalcula
            # só a troca de referência a partir da versão atual.
            try:
                with open(caminho_playlist, "rb") as handle:
                    atual_agora = handle.read()
            except OSError:
                atual_agora = lido_antes
            if atual_agora == lido_antes:
                os.replace(tmp_pre, caminho_playlist)
            else:
                try:
                    os.remove(tmp_pre)
                except OSError:
                    pass
                recalculado = _devolver_referencia_playlist(
                    atual_agora, caminho_playlist, path, entrada.get("renomeado_de")
                )
                if recalculado is not None:
                    gravar_atomico(caminho_playlist, recalculado)
    except OSError:
        for _caminho, tmp_pre, _lido in playlists_preparadas:
            try:
                os.remove(tmp_pre)
            except OSError:
                pass
        renomeado_de = entrada.get("renomeado_de")
        if renomeado_de and os.path.abspath(renomeado_de) != os.path.abspath(path):
            pares = [(origem, destino) for origem, destino in entrada.get("relacionados") or []]
            for origem, destino in [*pares, (renomeado_de, path)]:
                try:
                    if os.path.lexists(origem) and not os.path.lexists(destino):
                        os.rename(origem, destino)
                except OSError:
                    pass
        raise


def undo(
    base_dir: str,
    comando: str,
    run_id: Optional[str] = None,
    *,
    force: bool = False,
    dry_run: bool = False,
    on_file: Optional[Callable[[str, str], None]] = None,
) -> Optional[dict[str, Any]]:
    """Restaura uma execução (a mais recente, ou a do ID). None se não existe.

    Arquivo alterado depois da execução só é restaurado com ``force``;
    ``on_file(status, caminho)`` recebe restored/would_restore/
    changed_since/missing/error por arquivo.
    """
    runs = list_runs(base_dir, comando)
    if not runs:
        return None
    alvo: dict[str, Any] | None = runs[0] if run_id in (None, "last") else None
    if alvo is None:
        for execucao in runs:
            if execucao["id"] == run_id:
                alvo = execucao
                break
    if alvo is None:
        return None
    run_dir = os.path.join(base_dir, f"{comando}_undo", alvo["id"])
    incluir_lrc = comando in ("lyrics", "tags")
    counts = {
        "run": alvo["id"],
        "restored": 0,
        "would_restore": 0,
        "changed_since": 0,
        "missing": 0,
        "errors": 0,
    }

    def report(status: str, path: str) -> None:
        if on_file:
            on_file(status, path)

    for entrada in reversed(_ler_entradas(run_dir)):
        path = entrada["path"]
        try:
            if not os.path.exists(path):
                counts["missing"] += 1
                report("missing", path)
                continue
            atual = _estado(path, incluir_lrc)
            # Diário antigo sem a chave ttml: hash era só
            # tags/capa/lrc (chave omitida != null); idem lrc=None
            # gravado sem sidecars.
            if entrada.get("lrc") is None:
                atual["lrc"] = None
            if entrada.get("ttml") is None:
                atual["ttml"] = None
            hash_atual = _hash_estado(atual, incluir_ttml="ttml" in entrada)
            if hash_atual != entrada.get("depois_hash") and not force:
                counts["changed_since"] += 1
                report("changed_since", path)
                continue
            if dry_run:
                counts["would_restore"] += 1
                report("would_restore", path)
                continue
            _restaurar(entrada)
            counts["restored"] += 1
            report("restored", path)
        except Exception as exc:  # um arquivo ruim não para os outros
            logger.debug("Falha ao restaurar %s: %s", path, exc, exc_info=True)
            counts["errors"] += 1
            report("error", path)
    return counts


def cmd_undo(base_dir: Optional[str], comando: str, args: Any, ui: Any) -> Optional[int]:
    """Trata --undo/--undo-list; None se nenhum dos dois foi pedido."""
    if not getattr(args, "undo", None) and not getattr(args, "undo_list", False):
        return None
    if not base_dir:
        ui.error("Registro de undo indisponível (sem pasta de configuração).")
        return 1
    ap = ui.apresentacao()
    if getattr(args, "undo_list", False):
        runs = list_runs(base_dir, comando)
        if not runs:
            ap.emitir(
                ap.conclusao(
                    f"Nenhuma execução do {comando} guardada para desfazer.",
                    status="atencao",
                )
            )
            return 0
        linhas = []
        for run in runs:
            quando = (
                time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(run["started"]))
                if run.get("started")
                else "?"
            )
            linhas.append(f"{run['id']}  {quando}  {run['arquivos']} arquivo(s)  {run['root']}")
        ap.emitir(
            ap.painel(
                f"{comando.upper()} --UNDO-LIST",
                pares=[("Execuções guardadas", len(runs))],
                linhas=linhas,
            ),
            ap.comando_sugerido(
                f"tidal-dl {comando} --undo <id>",
                rotulo="Para desfazer uma",
            ),
        )
        return 0
    dry = bool(getattr(args, "dry_run", False))

    def on_file(status: str, path: str) -> None:
        rotulos = {
            "restored": ("alterado", "restaurado"),
            "would_restore": ("alterado", "restauraria"),
            "changed_since": ("atencao", "alterado depois da execução (use --undo-force)"),
            "missing": ("atencao", "não existe mais"),
            "error": ("erro", "falha ao restaurar"),
        }
        estado, texto = rotulos.get(status, ("atencao", status))
        ui.blank()
        ap.emitir(
            ap.bloco_item(
                ui.BlocoItem(
                    path.rsplit("/", 1)[-1],
                    status=estado,
                    detalhes=[("Resultado", texto), ("Arquivo", path)],
                )
            )
        )

    resultado = undo(
        base_dir,
        comando,
        getattr(args, "undo", None),
        force=bool(getattr(args, "undo_force", False)),
        dry_run=dry,
        on_file=on_file,
    )
    if resultado is None:
        ui.error(f"Nenhuma execução do {comando} para desfazer.")
        return 1
    ap.emitir(
        ap.resumo(
            "Resumo",
            [
                ui.LinhaResumo("Execução", resultado["run"]),
                ui.LinhaResumo(
                    "Restauraria" if dry else "Restaurados",
                    resultado["would_restore"] if dry else resultado["restored"],
                    tom="verde",
                ),
                ui.LinhaResumo(
                    "Alterados depois",
                    resultado["changed_since"],
                    "não restaurados sem --undo-force",
                    tom="amarelo" if resultado["changed_since"] else "cinza",
                ),
                ui.LinhaResumo(
                    "Ausentes", resultado["missing"], tom="amarelo" if resultado["missing"] else "cinza"
                ),
                ui.LinhaResumo(
                    "Erros", resultado["errors"], tom="vermelho" if resultado["errors"] else "cinza"
                ),
            ],
            conclusao=(
                "Simulação concluída -- nenhum arquivo foi alterado." if dry else "Desfazer concluído."
            ),
            status_conclusao="erro" if resultado["errors"] else "alterado",
        )
    )
    return 1 if resultado["errors"] else 0
