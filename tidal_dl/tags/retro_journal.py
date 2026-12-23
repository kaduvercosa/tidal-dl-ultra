"""Progresso e registro de undo dos comandos retroativos (``tags``/``lyrics``).

Mesmo desenho do qobuz-dl-ultra (``tags_progress``/``lyrics_progress`` +
``tags_journal``/``lyrics_journal``), num módulo só porque os dois comandos
do tidal compartilham a mecânica:

* **Progresso** (``<config>/<comando>_progress.json``): assinatura
  (mtime+tamanho) e resultado de cada arquivo já processado, por pasta.
  ``--resume`` continua uma execução interrompida pulando o que terminou e
  refazendo o que falhou; ``--incremental`` só pega arquivo novo ou
  alterado desde a última execução. Estado corrompido/ausente não quebra
  nada: tudo é processado de novo.
* **Diário de undo** (``<config>/<comando>_undo/<AAAAMMDD_HHMMSS>/``):
  antes de gravar, guarda as tags lidas pelo núcleo, a capa embutida e
  (no ``lyrics``) o ``.lrc`` irmão; ``--undo`` restaura esse estado,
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

    def __init__(self, base_dir: str, comando: str, root: str):
        self.state_path = os.path.join(base_dir, f"{comando}_progress.json")
        self.comando = comando
        self.root = os.path.abspath(root)
        self.files: dict[str, dict[str, Any]] = {}
        self.complete = True
        self.known = False
        self._skip = False
        self._lock = threading.Lock()
        # Gravar o JSON inteiro a cada arquivo é O(N²) num lote grande
        # (relê + reescreve tudo): record só persiste a cada 25 arquivos
        # ou 1 s; start/finish sempre. Interrupção perde no máximo os
        # últimos <25 registros, que o --resume simplesmente refaz.
        self._desde_save = 0
        self._ultimo_save = 0.0

    @classmethod
    def open(cls, base_dir: str, comando: str, root: str) -> "ProgressoRetro":
        progresso = cls(base_dir, comando, root)
        entry = progresso._load().get("roots", {}).get(progresso.root, {})
        if isinstance(entry, dict) and isinstance(entry.get("files"), dict):
            progresso.files = {k: v for k, v in entry["files"].items() if isinstance(v, dict)}
            progresso.complete = bool(entry.get("complete", False))
            progresso.known = True
        return progresso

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
        """Anota o resultado (chame DEPOIS de gravar o arquivo)."""
        assinatura = _assinatura(path)
        if assinatura is None:
            return
        with self._lock:
            self.files[self._key(path)] = {"sig": assinatura, "status": status}
            self._desde_save += 1
            deve_salvar = self._desde_save >= 25 or (time.monotonic() - self._ultimo_save) >= 1.0
        if deve_salvar:
            self.save()

    def finish(self) -> None:
        with self._lock:
            self.complete = True
        self.save()

    def save(self) -> None:
        with self._lock:
            self._desde_save = 0
            self._ultimo_save = time.monotonic()
        data = self._load() or {"version": 1, "roots": {}}
        with self._lock:
            data.setdefault("roots", {})[self.root] = {
                "complete": self.complete,
                "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                "files": dict(self.files),
            }
        try:
            _atomic_write(self.state_path, json.dumps(data, ensure_ascii=False))
        except OSError as exc:
            logger.warning("Não foi possível salvar o progresso: %s", exc)


def abrir_progresso(
    base_dir: Optional[str],
    comando: str,
    root: str,
    *,
    resume: bool,
    incremental: bool,
    dry_run: bool,
    ui: Any,
) -> Optional[ProgressoRetro]:
    """Abre o progresso e aplica a semântica --resume/--incremental do qobuz.

    Sem ``base_dir`` (chamada direta em teste) ou em ``--dry-run`` não há
    progresso gravado: devolve None e tudo é processado.
    """
    if not base_dir or dry_run:
        return None
    progresso = ProgressoRetro.open(base_dir, comando, root)
    if incremental:
        progresso.enable_skip()
        progresso.start(keep_done=True)
    elif resume:
        if progresso.interrupted or progresso.pending_count():
            progresso.enable_skip()
            ui.step("Retomando: pulando o que já foi feito e refazendo o pendente...")
            progresso.start(keep_done=True)
        else:
            ui.warn("Não há execução interrompida nem arquivo pendente nesta pasta: processando tudo.")
            progresso.start(keep_done=False)
    else:
        if progresso.interrupted:
            ui.warn(
                f"A última execução do {comando} nesta pasta foi interrompida. "
                "Para continuar de onde parou, rode de novo com --resume."
            )
        progresso.start(keep_done=False)
    return progresso


# ---------------------------------------------------------------------------
# Diário de undo
# ---------------------------------------------------------------------------


def _pack(data: Optional[bytes]) -> Optional[str]:
    if data is None:
        return None
    return base64.b64encode(zlib.compress(data)).decode("ascii")


def _unpack(text: Optional[str]) -> Optional[bytes]:
    if text is None:
        return None
    return zlib.decompress(base64.b64decode(text))


def _estado(path: str, incluir_lrc: bool) -> dict[str, Any]:
    """Tags + capa (+ .lrc) atuais de um arquivo, prontos p/ JSON."""
    from ultra_core.tags import ler_capa, ler_tags  # noqa: PLC0415

    from tidal_dl.tags.metadata import vocabulario_tidal  # noqa: PLC0415

    estado: dict[str, Any] = {
        "path": os.path.abspath(path),
        "tags": ler_tags(path, vocabulario_tidal()),
        "capa": _pack(ler_capa(path)),
        "lrc": None,
    }
    if incluir_lrc:
        lrc_path = os.path.splitext(path)[0] + ".lrc"
        try:
            with open(lrc_path, "rb") as handle:
                estado["lrc"] = {"existe": True, "conteudo": _pack(handle.read())}
        except FileNotFoundError:
            estado["lrc"] = {"existe": False, "conteudo": None}
    return estado


def _hash_estado(estado: dict[str, Any]) -> str:
    bruto = json.dumps(
        {k: estado.get(k) for k in ("tags", "capa", "lrc")},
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
        if self.recorded == 0:
            shutil.rmtree(self.run_dir, ignore_errors=True)

    def snapshot(self, path: str) -> Optional[dict[str, Any]]:
        """Estado ANTES de gravar; None se não deu para ler (não registrar)."""
        try:
            return _estado(path, self.incluir_lrc)
        except Exception as exc:  # diário não pode derrubar o comando
            logger.debug("Sem snapshot de %s: %s", path, exc)
            return None

    def record(self, snap: Optional[dict[str, Any]]) -> bool:
        """Depois de gravar: registra se algo mudou. True se registrou."""
        if snap is None:
            return False
        try:
            depois = _estado(snap["path"], self.incluir_lrc)
        except Exception as exc:
            logger.debug("Sem estado pós-gravação de %s: %s", snap["path"], exc)
            return False
        if _hash_estado(depois) == _hash_estado(snap):
            return False
        entrada = dict(snap, depois_hash=_hash_estado(depois))
        with self._lock:
            with open(os.path.join(self.run_dir, "journal.jsonl"), "a", encoding="utf-8") as handle:
                handle.write(json.dumps(entrada, ensure_ascii=False) + "\n")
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


def _restaurar(entrada: dict[str, Any]) -> None:
    from ultra_core.tags import OpcoesTags, gravar_tags  # noqa: PLC0415

    from tidal_dl.tags.metadata import vocabulario_tidal  # noqa: PLC0415

    path = entrada["path"]
    gravar_tags(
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

    restaurar_excedentes(
        path, (entrada.get("tags") or {}).get("COMMENT"), aplicar_link_tags=False
    )
    lrc = entrada.get("lrc")
    if lrc is not None:
        lrc_path = os.path.splitext(path)[0] + ".lrc"
        if lrc.get("existe"):
            conteudo = _unpack(lrc.get("conteudo")) or b""
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(lrc_path) or ".", prefix=".~undo_")
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(conteudo)
                os.replace(tmp, lrc_path)
            except BaseException:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise
        elif os.path.exists(lrc_path):
            os.remove(lrc_path)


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
    incluir_lrc = comando == "lyrics"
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
            if _hash_estado(atual) != entrada.get("depois_hash") and not force:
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
