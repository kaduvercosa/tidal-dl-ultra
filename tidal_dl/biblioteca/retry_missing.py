# ==============================================================================
# retry_missing.py
# ------------------------------------------------------------------------------
# Comando `tidal-dl retry [PASTA]`: repete as faixas que ficaram pendentes em
# álbuns já baixados (indisponíveis na região/conta, ou que falharam).
#
# Mesmo desenho do retry_missing.py do qobuz-dl-ultra; muda só a fonte da
# lista, que é o que a plataforma impõe: lá é o `.report.json` de cada álbum,
# aqui é a sentinela `.streamrip.json` (o tidal não tem report -- a sentinela
# já guarda o `success` real e o `error` de cada faixa, inclusive de álbum
# parcial; ver downloader.py). Pastas sem sentinela (baixadas com
# --no-sentinel ou por versões antigas) e sentinelas de outro serviço
# (biblioteca mista com o qobuz) ficam de fora.
#
# O download em si é o de álbum de sempre (TidalDL.retry_album): ele grava na
# mesma pasta, mexe só nas faixas pendentes e não imprime o resumo do álbum.
# Aqui ficam só a descoberta das pendências e o relatório do que mudou.
# ==============================================================================

from __future__ import annotations

import asyncio
import os
import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from tidal_dl import ui
from tidal_dl.auxiliares import executores
from tidal_dl.biblioteca import sentinel

if TYPE_CHECKING:
    from tidal_dl.nucleo.core import TidalDL

# Pastas que estão sendo baixadas agora: não mexer. Marcador em
# qualquer caixa/espaçamento é a mesma pasta (retomada do qobuz).
_MARCADOR_RE = re.compile(r"^\[\s*(IN\s+PROGRESS|INCOMPLETE)\s*\]\s*", re.IGNORECASE)


@dataclass
class PendingTrack:
    id: str
    numero: str
    titulo: str
    situacao: str  # "pulada" | "falha" | "pendente"
    motivo: str = ""
    disco: int = 0  # disco da faixa (sentinela nova; antiga não traz)
    disco_total: int = 0

    @property
    def rotulo_numero(self) -> str:
        """``01.01`` multi-disco, ``03`` disco único/sem disco conhecido."""
        if self.disco and self.disco_total > 1 and self.numero:
            return f"{self.disco:02d}.{self.numero.zfill(2)}"
        return self.numero


@dataclass
class PendingAlbum:
    folder: str
    album_id: str
    title: str
    tracks: list[PendingTrack] = field(default_factory=list)
    # Booklet/cover.jpg pendentes (sentinela nova): álbum entra no
    # retry mesmo com todas as faixas success.
    incompletudes: list[str] = field(default_factory=list)


def _situacao(faixa: dict) -> str:
    """Situação da faixa pendente a partir do erro gravado na sentinela.

    O qobuz grava a situação pronta no report; aqui ela sai do `error`:
    indisponibilidade (região/conta, o `NonStreamable` do downloader) é
    "pulada" -- repetir pode resolver um dia, mas não é falha desta
    execução. Sem erro gravado (sentinela pré-download de um processo que
    morreu no meio), é "pendente".
    """
    motivo = str(faixa.get("error") or "")
    if not motivo:
        return "pendente"
    if "indisponível" in motivo.lower():
        return "pulada"
    return "falha"


def _pastas_vizinhas_e_filhas(pai: str) -> list[str]:
    """Lista no máximo dois níveis de pastas para recuperar a sentinela."""
    candidatas: list[str] = []
    try:
        for nome in sorted(os.listdir(pai)):
            candidata = os.path.join(pai, nome)
            if not os.path.isdir(candidata):
                continue
            candidatas.append(candidata)
            try:
                candidatas.extend(
                    os.path.join(candidata, sub)
                    for sub in sorted(os.listdir(candidata))
                    if os.path.isdir(os.path.join(candidata, sub))
                )
            except OSError:
                pass
    except OSError:
        return []
    return candidatas


def read_pending(folder: str) -> PendingAlbum | None:
    """Pendências do álbum cuja pasta é `folder`; None se não houver nenhuma.

    Lê a sentinela da pasta. Ignora sentinelas de outro serviço (a
    biblioteca pode ser mista com o qobuz) e faixas já concluídas.
    """
    payload = sentinel.read_sentinel(folder)
    if not payload or payload.get("source") != "tidal":
        return None
    album_id = str(payload.get("album_id") or "").strip()
    faixas = payload.get("tracks")
    if not album_id or not isinstance(faixas, list):
        return None

    pendentes: list[PendingTrack] = []
    for faixa in faixas:
        if not isinstance(faixa, dict):
            continue
        track_id = str(faixa.get("id") or "").strip()
        if faixa.get("success") is True or not track_id:
            continue
        pendentes.append(
            PendingTrack(
                id=track_id,
                numero=str(faixa.get("number") or ""),
                titulo=str(faixa.get("title") or "Faixa"),
                situacao=_situacao(faixa),
                motivo=str(faixa.get("error") or ""),
                disco=int(faixa.get("disc") or 0) if str(faixa.get("disc") or "").isdigit() else 0,
                disco_total=int(faixa.get("disc_total") or 0)
                if str(faixa.get("disc_total") or "").isdigit()
                else 0,
            )
        )
    incompletudes = [str(item) for item in (payload.get("incompletudes") or []) if str(item).strip()]
    if not pendentes and not incompletudes:
        return None
    return PendingAlbum(
        folder=folder,
        album_id=album_id,
        title=str(payload.get("title") or os.path.basename(folder)),
        tracks=pendentes,
        incompletudes=incompletudes,
    )


def find_pending(root: str) -> list[PendingAlbum]:
    """Todos os álbuns com faixas pendentes dentro de `root` (recursivo)."""
    found: list[PendingAlbum] = []
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(
            d
            for d in dirs
            if not ((marcador := _MARCADOR_RE.match(d)) and "PROGRESS" in marcador.group(1).upper())
        )
        if sentinel.SENTINEL_FILENAME not in files:
            continue
        pending = read_pending(current)
        if pending is not None:
            found.append(pending)
    return found


def album_folder_for_retry(folder: str) -> str:
    """Nome de pasta "limpo" do álbum (sem o prefixo [INCOMPLETE]).

    O downloader renomeia a pasta para [IN PROGRESS] durante o trabalho e a
    devolve ao nome normal no fim; ele parte do nome sem prefixo.
    """
    base_path, name = os.path.split(folder.rstrip("/\\"))
    name = _MARCADOR_RE.sub("", name, count=1)
    return os.path.join(base_path, name)


_STATUS_LABEL = {
    "pulada": "indisponível",
    "falha": "falhou",
    "pendente": "pendente",
}


async def retry_album_folder(app: TidalDL, pending: PendingAlbum) -> dict[str, int]:
    """Repete as faixas pendentes de UM álbum e mostra o resultado.

    Devolve contagens: baixadas, indisponiveis (seguem puladas), falhas.
    """
    started = time.monotonic()
    ui.header(
        "REPETIR PULADAS",
        [
            ("Pasta", os.path.basename(pending.folder.rstrip("/\\"))),
            ("Pendentes", str(len(pending.tracks) + len(pending.incompletudes))),
        ],
    )
    ids = [t.id for t in pending.tracks]
    await app.retry_album(pending.album_id, album_folder_for_retry(pending.folder), ids)

    # A pasta pode ter mudado de nome ([INCOMPLETE] -> nome final, e a
    # qualidade da pasta é corrigida p/ a real no fim do retry): relê
    # pelo caminho limpo, pelo original e, se nenhum existir, procura
    # a irmã cuja sentinela é deste álbum.
    clean = album_folder_for_retry(pending.folder)
    folder_now = clean if await executores.rodar("scan", os.path.isdir, clean) else pending.folder
    if not await executores.rodar("scan", os.path.isdir, folder_now):
        # Irmãs e sobrinhas (formato Artista/álbum: a pasta pode ter
        # mudado de diretório de artista): a sentinela é a identidade.
        pai = os.path.dirname(os.path.abspath(pending.folder))
        candidatas = await executores.rodar("scan", _pastas_vizinhas_e_filhas, pai)
        for candidata in candidatas:
            payload = await executores.rodar("scan", sentinel.read_sentinel, candidata)
            if (
                payload
                and payload.get("source") == "tidal"
                and str(payload.get("album_id") or "") == pending.album_id
            ):
                folder_now = candidata
                break
    # Sentinela ilegível/ausente na pasta final não é sucesso: sem
    # prova, a faixa continua pendente (nunca "baixada" por sumiço).
    payload_final = sentinel.read_sentinel(folder_now) if os.path.isdir(folder_now) else None
    sentinela_ok = bool(
        payload_final
        and payload_final.get("source") == "tidal"
        and str(payload_final.get("album_id") or "") == pending.album_id
    )
    after = await asyncio.to_thread(read_pending, folder_now) if sentinela_ok else None
    still = {t.id: t for t in (after.tracks if after else [])}

    counts = {"baixadas": 0, "indisponiveis": 0, "falhas": 0}
    if pending.incompletudes:
        restantes_album = list(after.incompletudes) if after else []
        if not sentinela_ok or restantes_album:
            counts["falhas"] += len(restantes_album or pending.incompletudes)
            ui.error(f"Álbum incompleto: {', '.join(restantes_album or pending.incompletudes)}")
        else:
            counts["baixadas"] += len(pending.incompletudes)
            ui.ok(f"Álbum completado: {', '.join(pending.incompletudes)}")
    for track in pending.tracks:
        label = f"{track.rotulo_numero}. {track.titulo}".strip(". ")
        remaining = still.get(track.id)
        if remaining is None and not sentinela_ok:
            counts["falhas"] += 1
            ui.error(f"{label} (sentinela não encontrada; não confirmado)")
        elif remaining is None:
            counts["baixadas"] += 1
            ui.ok(f"{label} (baixada)")
        elif remaining.situacao == "falha":
            counts["falhas"] += 1
            ui.error(f"{label} ({_STATUS_LABEL['falha']})")
        else:
            counts["indisponiveis"] += 1
            ui.skip(f"{label} ({_STATUS_LABEL.get(remaining.situacao, 'pendente')})")

    # Pendência nova descoberta na auditoria (faixa pronta que sumiu,
    # booklet/cover que faltou): conta como falha, nunca sucesso só
    # porque a pendência original resolveu.
    ids_originais = {track.id for track in pending.tracks}
    for track in after.tracks if after else []:
        if track.id not in ids_originais:
            counts["falhas"] += 1
            label = f"{track.rotulo_numero}. {track.titulo}".strip(". ")
            ui.error(
                f"{label} (nova pendência: {track.motivo or _STATUS_LABEL.get(track.situacao, 'pendente')})"
            )
    if after and not pending.incompletudes and after.incompletudes:
        counts["falhas"] += len(after.incompletudes)
        ui.error(f"Álbum incompleto: {', '.join(after.incompletudes)}")

    rows = [
        (
            "Baixadas",
            f"{counts['baixadas']}/{len(pending.tracks) + len(pending.incompletudes)}",
            "ok" if counts["baixadas"] else ("err" if counts["falhas"] else "info"),
        )
    ]
    if counts["indisponiveis"]:
        rows.append(("Seguem indisponíveis", str(counts["indisponiveis"]), "warn"))
    if counts["falhas"]:
        rows.append(("Falhas", str(counts["falhas"]), "err"))
    ui.summary(
        "RESUMO DAS PENDENTES",
        rows,
        subtitle=pending.title,
        elapsed=time.monotonic() - started,
    )
    return counts


async def run_retry(app: TidalDL, root: str) -> int:
    """Executa o `retry` em `root`. Código de saída: 0 sem falhas, 1 com falhas."""
    root = os.path.expanduser(root)
    if not os.path.isdir(root):
        ui.error(f"Pasta não encontrada: {root}")
        return 2
    albums = await asyncio.to_thread(find_pending, root)
    if not albums:
        ui.ok("Nenhuma faixa pendente encontrada nesta pasta.")
        return 0
    total_falhas = 0
    for pending in albums:
        counts = await retry_album_folder(app, pending)
        total_falhas += counts["falhas"]
    return 1 if total_falhas else 0
