"""Comando `tidal-dl duplicates [PASTA]`: faixas repetidas, sem apagar nada.

Mesmas flags e comportamento do `duplicates` do qobuz-dl-ultra:

  duplicates [PASTA]             só lista os grupos e qual cópia ficaria
  duplicates [PASTA] --mover     move as sobras para PASTA/_duplicatas/
  duplicates [PASTA] --desfazer  devolve ao lugar o que o último --mover tirou
  duplicates [PASTA] --por-isrc  também junta o que tem o MESMO ISRC (a mesma
                                 gravação em lançamentos diferentes)
  duplicates [PASTA] --versoes   só INFORMA a mesma música em versões
                                 diferentes (remaster, ao vivo, deluxe...);
                                 nunca move
  duplicates --historico         faixas baixadas mais de uma vez (do
                                 histórico de downloads em tidal_dl.db)
  duplicates [PASTA] --json      saída em JSON

Detecção (a mesma ideia do qobuz, adaptada aos formatos do tidal):
MD5 do áudio FLAC, ID do Tidal/ISRC nas tags ou metadados
(artista+álbum+título+duração). `--por-isrc` e `--versoes` vêm de
`identidade.py` (níveis de certeza). Nada é apagado: o diário
`_duplicatas/.movidos.json` registra origem e destino de cada arquivo, e
`--desfazer` usa esse diário.

Qual cópia fica (nesta ordem): FLAC antes de outros formatos; maior
arquivo; caminho mais curto; ordem alfabética (resultado determinístico).

A flag legada da raiz, ``--find-duplicates [PASTA]`` (``cmd_find_duplicates``),
espelha a do qobuz-dl-ultra: só lista os grupos, sem painel nem mover
nada, e sai 0 em qualquer resultado da varredura. A assinatura é o
fingerprint acústico Chromaprint/AcoustID quando o extra opcional
``duplicates`` (pyacoustid) e o programa ``fpcalc`` existem; sem um dos
dois (a-Shell: nada compilado é obrigatório), avisa com a instrução de
instalação e degrada para o híbrido acima, arquivo a arquivo.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import unicodedata
from typing import Any, Awaitable, Callable, Optional

from tidal_dl import ui
from tidal_dl.auxiliares import executores
from tidal_dl.auxiliares.utils import encontrar_binario
from tidal_dl.biblioteca import historico, identidade

logger = logging.getLogger(__name__)

PASTA_SOBRAS = "_duplicatas"
DIARIO = ".movidos.json"
DIARIO_APPEND = ".movidos.jsonl"
_LISTA_MAX = 10


# ---------------------------------------------------------------- detecção
def _fingerprint_de(leitura: Any) -> Optional[str]:
    """Assinatura a partir da leitura já feita (sem reler o arquivo)."""
    if leitura.md5_flac:
        return f"flac_audio_md5:{leitura.md5_flac}"
    if leitura.track_id:
        return f"tidal_id:{leitura.track_id}"
    isrc = identidade.normalizar_isrc(leitura.isrc)
    if isrc:
        return f"isrc:{isrc}"
    if not (leitura.titulo and leitura.artista):
        return None

    def norm(texto: str) -> str:
        return (
            unicodedata.normalize("NFKD", texto)
            .encode("ASCII", "ignore")
            .decode("utf-8")
            .lower()
            .strip()
        )

    duracao = int(leitura.duracao_s or 0)
    return f"meta_hash:{norm(leitura.artista)}|{norm(leitura.album)}|{norm(leitura.titulo)}|{duracao}"


def _fingerprint(caminho: str) -> Optional[str]:
    """Assinatura da faixa: MD5 do áudio FLAC, ID/ISRC ou metadados (um parse)."""
    try:
        return _fingerprint_de(identidade.ler_faixa(caminho))
    except Exception as exc:
        logger.debug("Falha ao ler %s para duplicatas: %s", caminho, exc)
        return None


async def find_duplicate_tracks(
    directory: str, arquivos: list[str] | None = None
) -> dict[str, list[str]]:
    """Grupos de arquivos com a mesma assinatura (só os com 2+ arquivos)."""
    if arquivos is None:
        arquivos = await executores.rodar("scan", identidade.listar_audio, directory)
    assinaturas: dict[str, list[str]] = {}
    # Fingerprint em janela paralela no executor de scan (ordem igual).
    for caminho, fp in zip(arquivos, await executores.mapear_scan(_fingerprint, arquivos), strict=False):
        if fp:
            assinaturas.setdefault(fp, []).append(caminho)
    return {fp: paths for fp, paths in assinaturas.items() if len(paths) > 1}


# ------------------------------------------------- flag legada --find-duplicates
def _acustico_disponivel() -> tuple[bool, str]:
    """``(disponível, o que falta)`` do fingerprint Chromaprint/AcoustID.

    Precisa das duas peças: o pacote ``pyacoustid`` (extra opcional
    ``duplicates``) e o programa ``fpcalc`` do Chromaprint, que o pip não
    instala. O motivo (``"extra"``, ``"fpcalc"`` ou ``"ambos"``) decide a
    instrução do aviso; sem as peças a varredura degrada, não aborta.
    """
    try:
        import acoustid  # noqa: F401  (extra opcional; só a presença importa)
    except ImportError:
        tem_extra = False
    else:
        tem_extra = True
    tem_fpcalc = encontrar_binario("fpcalc") is not None
    if tem_extra and tem_fpcalc:
        return True, ""
    if not tem_extra and not tem_fpcalc:
        return False, "ambos"
    return False, "extra" if not tem_extra else "fpcalc"


def _fingerprint_acustico(caminho: str) -> Optional[str]:
    """Assinatura Chromaprint do áudio em si (ignora tags e formato)."""
    try:
        import acoustid

        _duracao, fp = acoustid.fingerprint_file(caminho)
    except Exception as exc:  # fpcalc falhou/arquivo ilegível: degrada
        logger.debug("Fingerprint acústico falhou em %s: %s", caminho, exc)
        return None
    if isinstance(fp, bytes):
        fp = fp.decode("ascii", "ignore")
    return f"chromaprint:{fp}" if fp else None


def _assinatura(caminho: str, acustico: bool) -> Optional[str]:
    """Assinatura da flag legada: acústica se der, senão o híbrido local."""
    if acustico:
        fp = _fingerprint_acustico(caminho)
        if fp:
            return fp
    return _fingerprint(caminho)


def _avisar_degradacao(motivo: str) -> None:
    """Aviso único, com a instrução exata do que falta (como o qobuz)."""
    if motivo in ("extra", "ambos"):
        ui.warn(
            "--find-duplicates sem o fingerprint de áudio: falta o pacote "
            "extra 'duplicates'. Instale com: "
            "pip install 'tidal-dl-ultra[duplicates]'"
        )
    if motivo in ("fpcalc", "ambos"):
        ui.warn(
            "fpcalc não encontrado: o fingerprint de áudio depende deste "
            "executável do Chromaprint, que NÃO vem via pip. Instale com "
            "`apt install libchromaprint-tools` ou `brew install chromaprint`."
        )
    ui.info(
        "Seguindo pelo híbrido (MD5 do áudio FLAC, ID/ISRC e metadados), "
        "como o comando duplicates -- no a-Shell é o caminho normal."
    )


async def cmd_find_duplicates(directory: str) -> int:
    """``--find-duplicates [PASTA]`` da raiz, espelho do qobuz-dl-ultra.

    Mesma saída (textos) e mesmo código de saída do qobuz: 0 em qualquer
    resultado da varredura -- inclusive pasta vazia/inexistente e com
    duplicatas encontradas (é um relatório, não um erro; quem quer código
    1 para pasta errada usa o subcomando ``duplicates``). Divergências de
    plataforma: varre também M4A (AAC do Tidal) e pula ``_duplicatas``,
    como o resto da biblioteca do tidal.
    """
    acustico, motivo = _acustico_disponivel()
    if not acustico:
        _avisar_degradacao(motivo)
    ap = ui.apresentacao()
    ap.emitir(
        ap.painel(
            "FAIXAS DUPLICADAS",
            pares=[
                ("Pasta", directory),
                (
                    "Método",
                    "fingerprint de áudio (Chromaprint)" if acustico else "híbrido: AcoustID / metadados",
                ),
            ],
        )
    )
    arquivos = await executores.rodar("scan", identidade.listar_audio, directory)
    if not arquivos:
        ap.emitir(
            ap.conclusao(
                f"Nenhum arquivo de áudio encontrado em {directory}.",
                status="atencao",
            )
        )
        return 0
    ui.info(f"Processando as assinaturas de {len(arquivos)} arquivo(s)...")

    assinaturas: dict[str, list[str]] = {}
    ignorados = 0
    # Janela paralela em blocos de 25: mesmas linhas de progresso, sem
    # pagar a latência de cada arquivo em série.
    from functools import partial

    for inicio in range(0, len(arquivos), 25):
        bloco = arquivos[inicio : inicio + 25]
        fps = await executores.mapear_scan(partial(_assinatura, acustico=acustico), bloco)
        for caminho, fp in zip(bloco, fps, strict=False):
            if fp is None:
                ignorados += 1
            else:
                assinaturas.setdefault(fp, []).append(caminho)
        ui.emit_always(f"    [{inicio + len(bloco)}/{len(arquivos)}] processados...")

    grupos = {fp: paths for fp, paths in assinaturas.items() if len(paths) > 1}
    if not grupos:
        ap.emitir(
            ap.resumo(
                "Resumo",
                [
                    ui.LinhaResumo("Arquivos analisados", len(arquivos)),
                    ui.LinhaResumo(
                        "Ignorados",
                        ignorados,
                        "falha total de leitura",
                        tom="amarelo" if ignorados else "cinza",
                    ),
                    ui.LinhaResumo("Grupos de duplicatas", 0, tom="cinza"),
                ],
                conclusao="Nenhuma faixa duplicada encontrada.",
            )
        )
        return 0
    redundantes = sum(len(paths) - 1 for paths in grupos.values())
    blocos = [
        ap.bloco_item(
            ui.BlocoItem(
                "Grupo idêntico detectado (mesma assinatura de áudio/metadado)",
                status="atencao",
                indice=(i, len(grupos)),
                detalhes=[("Arquivo", caminho) for caminho in paths],
            )
        )
        for i, paths in enumerate(grupos.values(), start=1)
    ]
    blocos.append(
        ap.resumo(
            "Resumo",
            [
                ui.LinhaResumo("Arquivos analisados", len(arquivos)),
                ui.LinhaResumo(
                    "Ignorados", ignorados, "falha total de leitura", tom="amarelo" if ignorados else "cinza"
                ),
                ui.LinhaResumo("Grupos de duplicatas", len(grupos), tom="amarelo"),
                ui.LinhaResumo("Arquivos redundantes", redundantes, tom="amarelo"),
            ],
            conclusao=(
                f"{len(grupos)} grupo(s) de duplicatas encontrados ({redundantes} arquivo(s) redundante(s))."
            ),
            status_conclusao="atencao",
            comando="tidal-dl duplicates --mover",
            rotulo_comando="Para tirar as sobras do caminho",
        )
    )
    ap.emitir(*blocos)
    return 0


# ---------------------------------------------------------------- escolha
def _chave_de_escolha(caminho: str) -> tuple[int, int, int, str]:
    ext = os.path.splitext(caminho)[1].lower()
    try:
        tamanho = os.path.getsize(caminho)
    except OSError:
        tamanho = 0
    return (0 if ext == ".flac" else 1, -tamanho, len(caminho), caminho)


def escolher_copia(caminhos: list[str]) -> tuple[str, list[str]]:
    """Devolve ``(copia_que_fica, sobras)`` de um grupo de repetidos."""
    ordenados = sorted(caminhos, key=_chave_de_escolha)
    return ordenados[0], ordenados[1:]


def planejar(grupos: dict[str, list[str]]) -> list[tuple[str, list[str]]]:
    """Uma entrada ``(fica, sobras)`` por grupo, em ordem estável."""
    plano = [escolher_copia(caminhos) for caminhos in grupos.values()]
    return sorted(plano, key=lambda item: item[0])


# ---------------------------------------------------------------- movimentação
def _destino_livre(pasta: str, nome: str, ocupados: set[str] | None = None) -> str:
    """Destino livre; com ``ocupados`` (chaves de colisão já na pasta) sem stat por candidato."""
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


def _caminho_diario(diretorio: str) -> str:
    return os.path.join(diretorio, PASTA_SOBRAS, DIARIO)


def _ler_diario(diretorio: str) -> list[dict[str, str]]:
    """Diário compactado (.movidos.json) + intenções append-only (.jsonl).

    A intenção é gravada ANTES de mover (flush por linha): crash no
    meio dos movimentos não perde o registro de undo. Linha rasgada
    do crash é ignorada; duplicata (compactado + append) entra uma vez.
    """
    itens: list[dict[str, str]] = []
    vistos: set[tuple[str, str]] = set()
    try:
        with open(_caminho_diario(diretorio), encoding="utf-8") as arquivo:
            dados = json.load(arquivo)
        if isinstance(dados, list):
            for item in dados:
                if isinstance(item, dict):
                    chave = (str(item.get("origem", "")), str(item.get("destino", "")))
                    if chave not in vistos:
                        vistos.add(chave)
                        itens.append(item)
    except (OSError, ValueError):
        pass
    try:
        with open(os.path.join(diretorio, PASTA_SOBRAS, DIARIO_APPEND), "rb") as arquivo:
            # Binário pelo mesmo motivo do progresso: UTF-8 rasgado
            # no crash não pode derrubar a leitura do diário.
            for linha in arquivo.read().decode("utf-8", "replace").split("\n"):  # splitlines cortaria U+2028/U+2029 do caminho
                try:
                    item = json.loads(linha)
                except ValueError:
                    continue  # linha rasgada do crash
                if isinstance(item, dict):
                    chave = (str(item.get("origem", "")), str(item.get("destino", "")))
                    if chave not in vistos:
                        vistos.add(chave)
                        itens.append(item)
    except OSError:
        pass
    return itens


def _gravar_diario(diretorio: str, itens: list[dict[str, str]]) -> None:
    """Compacta: grava o .movidos.json e apaga o append-only."""
    caminho = _caminho_diario(diretorio)
    append = os.path.join(diretorio, PASTA_SOBRAS, DIARIO_APPEND)
    if not itens:
        for alvo in (caminho, append):
            try:
                os.unlink(alvo)
            except FileNotFoundError:
                pass  # já não existe: é o estado que queríamos
        return
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    temporario = caminho + ".tmp"
    with open(temporario, "w", encoding="utf-8") as arquivo:
        json.dump(itens, arquivo, ensure_ascii=False, indent=2)
    os.replace(temporario, caminho)
    try:
        os.unlink(append)
    except OSError:
        pass


def mover_sobras(diretorio: str, plano: list[tuple[str, list[str]]]) -> tuple[int, list[str]]:
    """Move as sobras para ``diretorio/_duplicatas``; devolve ``(movidos, erros)``."""
    pasta = os.path.join(diretorio, PASTA_SOBRAS)
    os.makedirs(pasta, exist_ok=True)
    diario = _ler_diario(diretorio)
    from tidal_dl.compatibilidade.plataforma import chave_colisao

    ocupados = {chave_colisao(nome) for nome in os.listdir(pasta)}
    movidos = 0
    erros: list[str] = []
    append = open(os.path.join(pasta, DIARIO_APPEND), "a", encoding="utf-8")
    try:
        for fica, sobras in plano:
            for origem in sobras:
                destino = _destino_livre(pasta, os.path.basename(origem), ocupados)
                item = {"origem": origem, "destino": destino, "fica": fica}
                # Intenção ANTES de mover, com flush: crash durante os
                # movimentos mantém o undo possível (antes o diário só
                # era gravado no finally -- crash do processo perdia).
                append.write(json.dumps(item, ensure_ascii=False) + "\n")
                append.flush()
                try:
                    shutil.move(origem, destino)
                except OSError as erro:
                    erros.append(f"{origem}: {erro}")
                    continue
                diario.append(item)
                movidos += 1
    finally:
        append.close()
        # Compacta mesmo se algo estourar no meio: o que já saiu
        # precisa ser desfazível. Intenção de movimento que falhou
        # fica fora do compactado (origem continua no lugar).
        _gravar_diario(diretorio, diario)
    return movidos, erros


def desfazer_movimentos(diretorio: str) -> tuple[int, list[str]]:
    """Devolve ao lugar original o que ``mover_sobras`` tirou; ``(devolvidos, avisos)``."""
    diario = _ler_diario(diretorio)
    devolvidos = 0
    avisos: list[str] = []
    restantes: list[dict[str, str]] = []
    for item in diario:
        origem, destino = item.get("origem", ""), item.get("destino", "")
        if not os.path.exists(destino):
            if os.path.exists(origem):
                continue  # intenção sem movimento (crash antes/falha): nada a desfazer
            avisos.append(f"já não está em _duplicatas: {os.path.basename(destino)}")
            continue
        if os.path.exists(origem):
            avisos.append(f"o lugar original está ocupado: {origem}")
            restantes.append(item)
            continue
        try:
            os.makedirs(os.path.dirname(origem), exist_ok=True)
            shutil.move(destino, origem)
        except OSError as erro:
            avisos.append(f"{origem}: {erro}")
            restantes.append(item)
            continue
        devolvidos += 1
    _gravar_diario(diretorio, restantes)
    if not restantes:
        try:
            os.rmdir(os.path.join(diretorio, PASTA_SOBRAS))
        except OSError:
            pass  # pasta não vazia (sobrou algo do usuário): deixa como está
    return devolvidos, avisos


# ---------------------------------------------------------------- telas
def _emitir_json(dados: Any) -> None:
    print(json.dumps(dados, ensure_ascii=False, indent=2, default=str))


def _painel_plano(plano: list[tuple[str, list[str]]], diretorio: str) -> None:
    sobras = sum(len(s) for _f, s in plano)
    ap = ui.apresentacao()
    blocos: list = [
        ap.painel(
            "FAIXAS DUPLICADAS",
            pares=[
                ("Pasta", diretorio),
                ("Grupos", len(plano)),
                ("Cópias a mais", sobras),
            ],
        ),
        ap.legenda_cores(
            [
                ("verde", "cópia que fica"),
                ("amarelo", "sobra (vai para _duplicatas com --mover)"),
                ("cinza", "nada a alterar"),
                ("vermelho", "erro"),
            ]
        ),
    ]
    for i, (fica, outras) in enumerate(plano[:_LISTA_MAX], start=1):
        blocos.append(
            ap.bloco_item(
                ui.BlocoItem(
                    os.path.basename(fica),
                    status="atencao",
                    indice=(i, len(plano)),
                    detalhes=[
                        ("Fica", os.path.relpath(fica, diretorio)),
                        *(("Sobra", os.path.relpath(c, diretorio)) for c in outras),
                    ],
                )
            )
        )
    if len(plano) > _LISTA_MAX:
        blocos.append(ap.texto(f"… e mais {len(plano) - _LISTA_MAX} grupo(s).", recuo=3))
    ap.emitir(*blocos)


def _duracao(segundos: float) -> str:
    total = int(round(segundos or 0))
    return f"{total // 60}:{total % 60:02d}" if total else "--:--"


async def _buscar_grupos(
    args: Any,
    diretorio: str,
    buscar: Callable[[str], Awaitable[dict[str, list[str]]]],
    leitor: Optional[Callable[[str], Any]],
) -> dict[str, list[str]]:
    """Grupos de duplicatas; com --por-isrc junta também os de mesmo ISRC.

    Caminho padrão: um walk e um parse por arquivo servem aos dois
    agrupamentos (antes find_duplicate_tracks + ler_pasta eram dois
    walks e até ~5 parses por arquivo). Busca/leitor injetados
    (testes) seguem o caminho antigo.
    """
    if not getattr(args, "por_isrc", False):
        return await buscar(diretorio)
    if leitor is None and buscar is find_duplicate_tracks:
        arquivos = await executores.rodar("scan", identidade.listar_audio, diretorio)
        leituras = await executores.mapear_scan(identidade.ler_faixa, arquivos)
        assinaturas: dict[str, list[str]] = {}
        for leitura in leituras:
            fp = _fingerprint_de(leitura)
            if fp:
                assinaturas.setdefault(fp, []).append(leitura.caminho)
        grupos = {fp: paths for fp, paths in assinaturas.items() if len(paths) > 1}
        return identidade.unir_grupos(grupos, identidade.agrupar_por_isrc(leituras))
    grupos = await buscar(diretorio)
    leituras = await identidade.ler_pasta(diretorio, leitor or identidade.ler_faixa)
    return identidade.unir_grupos(grupos, identidade.agrupar_por_isrc(leituras))


def _cortar(texto: str, largura: int) -> str:
    """Corta com reticências para caber em `largura` colunas."""
    texto = " ".join(str(texto).split())
    return texto if len(texto) <= largura else texto[: largura - 1].rstrip() + "…"


def _linha_versao(v: dict[str, Any]) -> str:
    marcas = ", ".join(v["qualificadores"]) or "original/sem marca"
    return (
        f"{_cortar(v['titulo'], 40)} [{marcas}] · {v['isrc'] or 'sem ISRC'} · "
        f"{_duracao(v['duracao_s'])} · {len(v['arquivos'])} arquivo(s)"
    )


def _painel_versoes(diretorio: str, grupos: list[dict[str, Any]]) -> None:
    ap = ui.apresentacao()
    blocos: list = [
        ap.painel(
            "MESMA MÚSICA, VERSÕES DIFERENTES",
            pares=[
                ("Pasta", diretorio),
                ("Músicas com mais de uma versão", len(grupos)),
            ],
        )
    ]
    if not grupos:
        blocos.append(ap.conclusao("Nenhuma música aparece em versões diferentes."))
    for i, grupo in enumerate(grupos[:_LISTA_MAX], start=1):
        blocos.append(
            ap.bloco_item(
                ui.BlocoItem(
                    _cortar(grupo["obra"], 60),
                    status="info",
                    indice=(i, len(grupos)),
                    detalhes=[("Versão", _linha_versao(v)) for v in grupo["versoes"]],
                )
            )
        )
    if len(grupos) > _LISTA_MAX:
        blocos.append(ap.texto(f"… e mais {len(grupos) - _LISTA_MAX} música(s).", recuo=3))
    if grupos:
        blocos.append(ap.texto("Só informativo: versões diferentes nunca são movidas.", recuo=1))
    ap.emitir(*blocos)


async def _mostrar_versoes(diretorio: str, como_json: bool, leitor: Optional[Callable[[str], Any]]) -> int:
    """`--versoes`: a mesma música em gravações diferentes. Só informa."""
    if not os.path.isdir(diretorio):
        ui.error(f"Pasta não encontrada: {diretorio}")
        return 1
    leituras = await identidade.ler_pasta(diretorio, leitor or identidade.ler_faixa)
    grupos = identidade.agrupar_versoes(leituras)
    if como_json:
        _emitir_json(grupos)
        return 0
    _painel_versoes(diretorio, grupos)
    return 0


def _mostrar_historico(db_path: Optional[str], como_json: bool) -> int:
    """`duplicates --historico`: faixas baixadas mais de uma vez e ISRC repetido."""
    if not db_path:
        ui.error("Banco de downloads não encontrado.")
        return 1
    itens = historico.repetidas(db_path, _LISTA_MAX)
    total = historico.total_de_repetidas(db_path)
    mesmo_isrc = historico.isrc_com_ids_diferentes(db_path)

    if como_json:
        _emitir_json(
            {
                "repetidas": [
                    {
                        "id": i.track_id,
                        "titulo": i.titulo,
                        "artista": i.artista,
                        "vezes": i.vezes,
                        "ultima": i.ultima,
                    }
                    for i in itens
                ],
                "total_repetidas": total,
                "isrc_com_ids_diferentes": mesmo_isrc,
            }
        )
        return 0

    ap = ui.apresentacao()
    linhas: list = []
    if itens:
        linhas.append(f"{'FAIXA':<24} {'VEZES':>5}  ÚLTIMA")
        for i in itens:
            linhas.append(
                f"{_cortar(i.titulo or i.track_id, 24):<24} {i.vezes:>4}x  {historico.dia_e_mes(i.ultima)}"
            )
        if total > len(itens):
            linhas.append(f"… e mais {total - len(itens)} faixa(s).")
    blocos: list = [
        ap.painel(
            "HISTÓRICO DE FAIXAS",
            pares=[
                ("Baixadas mais de uma vez", total),
                ("ISRC igual, ID diferente", mesmo_isrc),
            ],
            linhas=linhas,
        )
    ]
    if not historico.tem_historico(db_path):
        blocos.append(
            ap.conclusao(
                "Ainda não há histórico: ele é gravado a cada download.",
                status="info",
            )
        )
    elif not total:
        blocos.append(ap.conclusao("Nenhuma faixa foi baixada mais de uma vez."))
    ap.emitir(*blocos)
    return 0


async def _modo_informativo(
    args: Any,
    directory: str,
    db_path: Optional[str],
    leitor: Optional[Callable[[str], Any]],
) -> Optional[int]:
    """Os modos que só mostram informação (--historico, --versoes), ou None."""
    como_json = bool(getattr(args, "json", False))
    if getattr(args, "historico", False):
        return _mostrar_historico(db_path, como_json)
    if getattr(args, "versoes", False):
        pasta = os.path.abspath(os.path.expanduser(directory))
        return await _mostrar_versoes(pasta, como_json, leitor)
    return None


async def cmd_duplicates(
    args: Any,
    *,
    directory: str,
    buscar: Optional[Callable[[str], Awaitable[dict[str, list[str]]]]] = None,
    db_path: Optional[str] = None,
    leitor: Optional[Callable[[str], Any]] = None,
) -> int:
    """Executa ``duplicates``; devolve o código de saída (0 ok, 1 erro parcial)."""
    informativo = await _modo_informativo(args, directory, db_path, leitor)
    if informativo is not None:
        return informativo

    diretorio = os.path.abspath(os.path.expanduser(directory))
    if not os.path.isdir(diretorio):
        ui.error(f"Pasta não encontrada: {diretorio}")
        return 1

    if getattr(args, "desfazer", False):
        devolvidos, avisos = desfazer_movimentos(diretorio)
        ap = ui.apresentacao()
        ap.emitir(
            ap.painel(
                "DUPLICATAS DEVOLVIDAS",
                pares=[
                    ("Pasta", diretorio),
                    ("Arquivos devolvidos", devolvidos),
                ],
            ),
            *(ap.conclusao(aviso, status="atencao") for aviso in avisos),
        )
        return 1 if avisos else 0

    grupos = await _buscar_grupos(args, diretorio, buscar or find_duplicate_tracks, leitor)
    if not grupos:
        ap = ui.apresentacao()
        ap.emitir(
            ap.painel("FAIXAS DUPLICADAS", pares=[("Pasta", diretorio)]),
            ap.conclusao("Nenhuma duplicata encontrada."),
        )
        return 0

    plano = planejar(grupos)
    como_json = bool(getattr(args, "json", False))
    if como_json:
        _emitir_json([{"fica": fica, "sobras": sobras} for fica, sobras in plano])
    else:
        _painel_plano(plano, diretorio)

    ap = ui.apresentacao()
    if not getattr(args, "mover", False):
        if not como_json:
            ap.emitir(
                ap.comando_sugerido(
                    "tidal-dl duplicates --mover",
                    rotulo="Para tirar as sobras do caminho",
                    sufixo="(nada foi alterado)",
                )
            )
        return 0

    movidos, erros = mover_sobras(diretorio, plano)
    ap.emitir(
        ap.painel(
            "SOBRAS MOVIDAS",
            pares=[
                ("Movidas", movidos),
                ("Para", os.path.join(diretorio, PASTA_SOBRAS)),
            ],
        ),
        *(ap.conclusao(erro, status="erro") for erro in erros[:_LISTA_MAX]),
        ap.comando_sugerido("tidal-dl duplicates --desfazer", rotulo="Para devolver tudo"),
    )
    return 1 if erros else 0
