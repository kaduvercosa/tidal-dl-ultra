"""Limpeza automática segura da lixeira do a-Shell/iOS (``.Trash``).

No iPad/iPhone, apagar arquivo no a-Shell ou no app Arquivos manda o
conteúdo para ``~/Documents/.Trash`` e nada esvazia essa pasta sozinho:
ela já chegou a 13 GB ocupando o aparelho. Este módulo é o contrato
único dos programas ultra para varrer essa lixeira sem risco:

- **Só no iOS/a-Shell** (``detectar_dispositivo(...) == "ios"``);
  fora disso é no-op com motivo, nunca toca em lixeira de outro
  sistema.
- **Candidatos fechados**: ``~/Documents/.Trash`` e ``~/.Trash``,
  deduplicados. Cada um só vale se existir, for diretório, **não**
  for symlink, tiver nome exatamente ``.Trash`` e o pai resolvido
  conferir com o esperado. A pasta ``.Trash`` em si nunca é apagada;
  só conteúdos de primeiro nível, como unidade.
- **Symlink nunca é seguido**: symlink dentro da lixeira apaga só o
  link, e o tamanho recursivo não atravessa symlink nenhum.
- **Regra**: apaga entradas de primeiro nível com ``mtime`` mais
  velho que a retenção (padrão 7 dias); se o total restante passar
  do teto (padrão 1024 MB, ``0`` = sem teto), apaga as mais antigas
  até caber -- mas nunca entrada com menos de 1 hora (graça para
  recuperação e para operação do Arquivos em curso). A graça vale
  também para a retenção via ``ctime``: mover para a lixeira
  preserva o ``mtime`` antigo, mas renomear atualiza o ``ctime``,
  então arquivo antigo recém-jogado na lixeira não some na hora.
- **Throttle**: marcador compartilhado
  ``~/Documents/.ultra-dl/.trash-auto-clean`` (o ``mtime`` dele);
  varredura automática no máximo 1x/24h, exceto espaço livre baixo
  (< 2 GiB) ou força explícita (``doctor --fix``/``cleanup``).
  Marcador que não dá para gravar nunca quebra a limpeza.
- **Erro por entrada não derruba**: coleta em ``erros`` e segue.
- ``ULTRA_TRASH_AUTO_CLEAN=0/1`` sobrescreve o ``habilitado`` da
  configuração. ``dry_run`` só simula: não apaga nem grava marcador.

Neste programa o módulo é a cópia local idêntica do contrato do
núcleo enquanto o ultra-core publicado (pin ``>=0.10.6,<0.11``)
ainda não traz ``ultra_core.lixeira``: quem chama tenta importar do
núcleo primeiro (``_motor``) e só cai aqui sem ele -- feature
detection, sem quebrar a instalação atual. Só biblioteca padrão
(a-Shell sem compilar nada) e parâmetros
injetáveis (``casa``/``env``/``sistema``/``agora``/``espaco_livre``)
para o teste provar tudo no Linux sem tocar em lixeira real.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

from tidal_dl.compatibilidade.plataforma import detectar_dispositivo

__all__ = [
    "ENV_LIXEIRA",
    "GRACA_SEGUNDOS",
    "INTERVALO_SEGUNDOS",
    "LIMITE_ESPACO_LIVRE",
    "ResultadoLimpezaLixeira",
    "detalhe_curto",
    "detalhe_doctor",
    "executar",
    "executar_async",
    "formatar_bytes",
    "inspecionar_lixeira",
    "limpar_lixeira_automatica",
    "linha_liberou",
    "motor_do_nucleo",
]

ENV_LIXEIRA = "ULTRA_TRASH_AUTO_CLEAN"
# Graça mínima: entrada com menos de 1 hora nunca sai pelo teto.
GRACA_SEGUNDOS = 3600.0
# Varredura automática no máximo 1x por dia (marcador compartilhado).
INTERVALO_SEGUNDOS = 24 * 3600.0
# Abaixo disto o throttle não segura: o aparelho está sem espaço.
LIMITE_ESPACO_LIVRE = 2 * 1024**3
# Aviso antes de apagar só quando há volume de verdade (demora
# provável); limpeza pequena é instantânea e não merece linha.
_LIMIAR_AVISO_BYTES = 64 * 1024**2


@dataclass
class ResultadoLimpezaLixeira:
    """Desfecho de uma inspeção/varredura da lixeira.

    ``executou`` diz se a varredura rodou (``False`` em no-op:
    fora do iOS, desligada ou segurada pelo throttle); ``motivo``
    explica o no-op ou o que destravou a varredura. Em ``dry_run``,
    ``itens_removidos``/``bytes_liberados`` são o que **sairia**.
    ``pastas`` são as ``.Trash`` válidas encontradas.
    """

    executou: bool = False
    motivo: str = ""
    itens_removidos: int = 0
    bytes_liberados: int = 0
    bytes_restantes: int = 0
    itens_restantes: int = 0
    erros: list[str] = field(default_factory=list)
    simulado: bool = False
    pastas: list[str] = field(default_factory=list)

    @property
    def dry_run(self) -> bool:
        """Apelido de ``simulado`` no nome da flag."""
        return self.simulado

    def como_dict(self) -> dict[str, object]:
        """Forma serializável (``doctor --json``, objeto ``trash``)."""
        return {
            "executou": self.executou,
            "motivo": self.motivo,
            "itens_removidos": self.itens_removidos,
            "bytes_liberados": self.bytes_liberados,
            "bytes_restantes": self.bytes_restantes,
            "itens_restantes": self.itens_restantes,
            "erros": list(self.erros),
            "simulado": self.simulado,
            "dry_run": self.simulado,
            "pastas": list(self.pastas),
        }


@dataclass
class _Entrada:
    caminho: str
    mtime: float
    tamanho: int
    ctime: float = 0.0


def _eh_ios(env: Mapping[str, str], sistema: str | None, casa: str) -> bool:
    if sistema == "ios":
        return True
    return detectar_dispositivo(env, sistema, casa) == "ios"


def _habilitado_env(env: Mapping[str, str], habilitado: bool) -> bool:
    bruto = env.get(ENV_LIXEIRA, "").strip().lower()
    if bruto in ("0", "false", "nao", "não", "off"):
        return False
    if bruto in ("1", "true", "sim", "on"):
        return True
    return habilitado


def _candidatos(casa: str) -> list[str]:
    """``~/Documents/.Trash`` e ``~/.Trash``, deduplicados."""
    vistos: set[str] = set()
    saida: list[str] = []
    for candidato in (
        os.path.join(casa, "Documents", ".Trash"),
        os.path.join(casa, ".Trash"),
    ):
        chave = os.path.normcase(os.path.abspath(candidato))
        if chave not in vistos:
            vistos.add(chave)
            saida.append(candidato)
    return saida


def _pasta_valida(candidato: str, casa: str) -> bool:
    """A ``.Trash`` candidata é mesmo a lixeira esperada?

    Existe, é diretório, não é symlink, nome exatamente ``.Trash`` e
    o pai resolvido confere com o pai esperado resolvido (um pai
    trocado por symlink para outro lugar recusa a pasta inteira).
    """
    if os.path.basename(candidato) != ".Trash":
        return False
    if os.path.islink(candidato) or not os.path.isdir(candidato):
        return False
    pai = os.path.dirname(os.path.abspath(candidato))
    casa_real = os.path.realpath(casa)
    if os.path.abspath(candidato) == os.path.join(os.path.abspath(casa), "Documents", ".Trash"):
        documentos = os.path.join(casa, "Documents")
        # Documents redirecionado por symlink é outra pasta (ex.:
        # compartilhada com .Trash própria): não é a lixeira do
        # a-Shell, mesmo resolvendo igual dos dois lados.
        if os.path.islink(documentos):
            return False
        esperado = os.path.join(casa_real, "Documents")
    else:
        esperado = casa_real
    return os.path.realpath(pai) == esperado


def _tamanho(caminho: str) -> int:
    """Tamanho recursivo sem seguir symlink (link conta o próprio)."""
    try:
        info = os.lstat(caminho)
    except OSError:
        return 0
    if os.path.islink(caminho) or not os.path.isdir(caminho):
        return info.st_size
    total = 0
    pilha = [caminho]
    while pilha:
        atual = pilha.pop()
        try:
            with os.scandir(atual) as varredura:
                filhos = list(varredura)
        except OSError:
            continue
        for filho in filhos:
            try:
                if filho.is_symlink():
                    total += filho.stat(follow_symlinks=False).st_size
                elif filho.is_dir(follow_symlinks=False):
                    pilha.append(filho.path)
                else:
                    total += filho.stat(follow_symlinks=False).st_size
            except OSError:
                continue
    return total


def _entradas(pastas: list[str], erros: list[str]) -> list[_Entrada]:
    """Conteúdos de primeiro nível das lixeiras válidas, mais velhos 1º."""
    entradas: list[_Entrada] = []
    for pasta in pastas:
        try:
            with os.scandir(pasta) as varredura:
                filhos = list(varredura)
        except OSError as erro:
            erros.append(f"{pasta}: {erro}")
            continue
        for filho in filhos:
            try:
                info = filho.stat(follow_symlinks=False)
            except OSError as erro:
                erros.append(f"{filho.path}: {erro}")
                continue
            entradas.append(_Entrada(filho.path, info.st_mtime, _tamanho(filho.path), info.st_ctime))
    entradas.sort(key=lambda entrada: entrada.mtime)
    return entradas


def _apagar(entrada: _Entrada) -> None:
    """Apaga uma entrada de primeiro nível sem seguir symlink."""
    if os.path.islink(entrada.caminho) or not os.path.isdir(entrada.caminho):
        os.unlink(entrada.caminho)
    else:
        shutil.rmtree(entrada.caminho)


def _marcador(casa: str) -> str:
    return os.path.join(casa, "Documents", ".ultra-dl", ".trash-auto-clean")


def _ultima_varredura(casa: str) -> float | None:
    try:
        return os.path.getmtime(_marcador(casa))
    except OSError:
        return None


def _gravar_marcador(casa: str, agora: float) -> None:
    """Atualiza o marcador; falha aqui nunca quebra a limpeza."""
    caminho = _marcador(casa)
    try:
        os.makedirs(os.path.dirname(caminho), exist_ok=True)
        with open(caminho, "a", encoding="utf-8"):
            pass
        os.utime(caminho, (agora, agora))
    except OSError:
        pass


def _espaco_livre(casa: str, injetado: int | None) -> int | None:
    if injetado is not None:
        return injetado
    try:
        return shutil.disk_usage(casa).free
    except OSError:
        return None


def _preparar(
    *,
    casa: str | None,
    env: Mapping[str, str] | None,
    sistema: str | None,
    habilitado: bool,
) -> tuple[str, Mapping[str, str], bool, list[str]]:
    lar = os.path.expanduser("~") if casa is None else casa
    ambiente: Mapping[str, str] = os.environ if env is None else env
    ligado = _habilitado_env(ambiente, habilitado)
    pastas: list[str] = []
    if _eh_ios(ambiente, sistema, lar):
        pastas = [c for c in _candidatos(lar) if _pasta_valida(c, lar)]
    return lar, ambiente, ligado, pastas


def inspecionar_lixeira(
    *,
    casa: str | None = None,
    env: Mapping[str, str] | None = None,
    sistema: str | None = None,
    habilitado: bool = True,
    retention_days: int = 7,
    max_size_mb: int = 1024,
) -> ResultadoLimpezaLixeira:
    """Só mede a lixeira (nunca apaga, nunca grava marcador)."""
    lar, ambiente, ligado, pastas = _preparar(casa=casa, env=env, sistema=sistema, habilitado=habilitado)
    resultado = ResultadoLimpezaLixeira(pastas=pastas, simulado=True)
    if not _eh_ios(ambiente, sistema, lar):
        resultado.motivo = "fora do iOS/a-Shell"
        return resultado
    if not ligado:
        resultado.motivo = "limpeza automática desligada"
    entradas = _entradas(pastas, resultado.erros)
    resultado.itens_restantes = len(entradas)
    resultado.bytes_restantes = sum(entrada.tamanho for entrada in entradas)
    if not resultado.motivo:
        resultado.motivo = "inspeção (nada apagado)"
    return resultado


def limpar_lixeira_automatica(
    *,
    casa: str | None = None,
    env: Mapping[str, str] | None = None,
    sistema: str | None = None,
    agora: float | None = None,
    forcar: bool = False,
    dry_run: bool = False,
    habilitado: bool = True,
    retention_days: int = 7,
    max_size_mb: int = 1024,
    espaco_livre: int | None = None,
    aviso: Callable[[int, int], None] | None = None,
) -> ResultadoLimpezaLixeira:
    """Varre a lixeira do a-Shell/iOS conforme retenção e teto.

    ``forcar`` ignora o throttle de 24h (``doctor --fix``/``cleanup``)
    mas não ignora ``habilitado``/env nem a graça de 1 hora do teto.
    ``dry_run`` calcula o que sairia sem apagar nem gravar marcador.
    ``aviso(itens, bytes)`` é chamado antes de apagar quando o volume
    é grande (demora provável), para a superfície humana não atrasar
    em silêncio. Nunca levanta por erro de entrada/marcador.
    """
    instante = time.time() if agora is None else agora
    lar, ambiente, ligado, pastas = _preparar(casa=casa, env=env, sistema=sistema, habilitado=habilitado)
    resultado = ResultadoLimpezaLixeira(pastas=pastas, simulado=dry_run)
    if not _eh_ios(ambiente, sistema, lar):
        resultado.motivo = "fora do iOS/a-Shell"
        return resultado
    if not ligado and not dry_run:
        # Desligada: nem varre nem apaga (força explícita também não
        # atropela a escolha; quem quer limpar liga de novo).
        resultado.motivo = "limpeza automática desligada"
        entradas = _entradas(pastas, resultado.erros)
        resultado.itens_restantes = len(entradas)
        resultado.bytes_restantes = sum(entrada.tamanho for entrada in entradas)
        return resultado
    if not dry_run and not forcar:
        ultima = _ultima_varredura(lar)
        if ultima is not None and instante - ultima < INTERVALO_SEGUNDOS:
            livre = _espaco_livre(lar, espaco_livre)
            if livre is None or livre >= LIMITE_ESPACO_LIVRE:
                resultado.motivo = "já varrida nas últimas 24h"
                entradas = _entradas(pastas, resultado.erros)
                resultado.itens_restantes = len(entradas)
                resultado.bytes_restantes = sum(entrada.tamanho for entrada in entradas)
                return resultado
            resultado.motivo = "espaço livre baixo"
    if forcar:
        resultado.motivo = "forçada"
    elif not resultado.motivo:
        resultado.motivo = "automática"

    entradas = _entradas(pastas, resultado.erros)
    limite_idade = instante - max(0, retention_days) * 86400.0
    teto = max(0, max_size_mb) * 1024**2
    total = sum(entrada.tamanho for entrada in entradas)

    # 1) Retenção: mais velho que o prazo sai -- mas nunca na
    # primeira hora após chegar à lixeira: mover preserva o mtime
    # antigo e atualiza o ctime, então ctime fresco é entrada
    # recém-movida (graça de recuperação, devin PR #179).
    sair: list[_Entrada] = []
    restantes: list[_Entrada] = []
    for entrada in entradas:
        if entrada.mtime < limite_idade and instante - entrada.ctime >= GRACA_SEGUNDOS:
            sair.append(entrada)
        else:
            restantes.append(entrada)
    # 2) Teto: mais antigas primeiro até caber, respeitando a graça.
    if teto:
        sobrando = total - sum(entrada.tamanho for entrada in sair)
        ainda: list[_Entrada] = []
        for entrada in restantes:  # já ordenadas da mais velha p/ nova
            if (
                sobrando > teto
                and instante - entrada.mtime >= GRACA_SEGUNDOS
                and instante - entrada.ctime >= GRACA_SEGUNDOS
            ):
                sair.append(entrada)
                sobrando -= entrada.tamanho
            else:
                ainda.append(entrada)
        restantes = ainda

    bytes_sair = sum(entrada.tamanho for entrada in sair)
    resultado.executou = True
    if dry_run:
        resultado.itens_removidos = len(sair)
        resultado.bytes_liberados = bytes_sair
        resultado.itens_restantes = len(restantes)
        resultado.bytes_restantes = total - bytes_sair
        if not ligado:
            resultado.motivo = "limpeza automática desligada (simulação)"
        return resultado

    if aviso is not None and sair and bytes_sair >= _LIMIAR_AVISO_BYTES:
        with contextlib.suppress(Exception):
            aviso(len(sair), bytes_sair)
    removidos = 0
    liberados = 0
    for entrada in sair:
        try:
            _apagar(entrada)
        except OSError as erro:
            resultado.erros.append(f"{entrada.caminho}: {erro}")
            restantes.append(entrada)
        else:
            removidos += 1
            liberados += entrada.tamanho
    resultado.itens_removidos = removidos
    resultado.bytes_liberados = liberados
    resultado.itens_restantes = len(restantes)
    resultado.bytes_restantes = total - liberados
    _gravar_marcador(lar, instante)
    return resultado


# ---------------------------------------------------------------------------
# Integração do programa (config, linha humana, demora, núcleo novo)
# ---------------------------------------------------------------------------


def formatar_bytes(n: int) -> str:
    """Bytes legíveis (``13.0 GiB``), mesmo desenho do armazenamento."""
    valor = float(max(0, n))
    for unidade in ("B", "KiB", "MiB", "GiB", "TiB"):
        if valor < 1024 or unidade == "TiB":
            texto = f"{valor:.1f}".rstrip("0").rstrip(".")
            return f"{texto} {unidade}"
        valor /= 1024
    return f"{n} B"  # pragma: no cover


class _MotorLixeira(Protocol):
    """Contrato do ``ultra_core.lixeira`` (mesmo da cópia local)."""

    def limpar_lixeira_automatica(
        self,
        *,
        casa: str | None = None,
        env: Mapping[str, str] | None = None,
        sistema: str | None = None,
        agora: float | None = None,
        forcar: bool = False,
        dry_run: bool = False,
        habilitado: bool = True,
        retention_days: int = 7,
        max_size_mb: int = 1024,
        espaco_livre: int | None = None,
        aviso: Callable[[int, int], None] | None = None,
    ) -> Any: ...

    def inspecionar_lixeira(self, *args: Any, **kwargs: Any) -> Any: ...


def motor_do_nucleo() -> _MotorLixeira | None:
    """``ultra_core.lixeira`` quando o núcleo instalado já o traz.

    O pin publicado (0.10.6) ainda não tem o módulo: devolve ``None``
    e vale a cópia local idêntica acima. Só aceita o motor do núcleo
    com o contrato completo (as duas funções), nunca metade dele.
    """
    try:
        import importlib

        motor = importlib.import_module("ultra_core.lixeira")
    except Exception:
        return None
    if callable(getattr(motor, "limpar_lixeira_automatica", None)) and callable(
        getattr(motor, "inspecionar_lixeira", None)
    ):
        return cast(_MotorLixeira, motor)
    return None


def _config(settings: object | None) -> tuple[bool, int, int]:
    habilitado = bool(getattr(settings, "trash_auto_clean", True))
    try:
        retencao = int(getattr(settings, "trash_retention_days", 7))
    except (TypeError, ValueError):
        retencao = 7
    try:
        teto = int(getattr(settings, "trash_max_size_mb", 1024))
    except (TypeError, ValueError):
        teto = 1024
    return habilitado, max(0, min(retencao, 365)), max(0, teto)


def _limpar(
    settings: object | None,
    *,
    forcar: bool,
    dry_run: bool,
    aviso: Callable[[int, int], None] | None,
    casa: str | None = None,
    env: Mapping[str, str] | None = None,
    sistema: str | None = None,
    agora: float | None = None,
    espaco_livre: int | None = None,
) -> ResultadoLimpezaLixeira:
    habilitado, retencao, teto = _config(settings)
    motor = motor_do_nucleo()
    funcao = motor.limpar_lixeira_automatica if motor is not None else limpar_lixeira_automatica
    resultado = funcao(
        casa=casa,
        env=env,
        sistema=sistema,
        agora=agora,
        forcar=forcar,
        dry_run=dry_run,
        habilitado=habilitado,
        retention_days=retencao,
        max_size_mb=teto,
        espaco_livre=espaco_livre,
        aviso=aviso,
    )
    if isinstance(resultado, ResultadoLimpezaLixeira):
        return resultado
    # Motor do núcleo: mesmo contrato, outra classe -- normaliza p/ a
    # local para o resto do programa enxergar um tipo só.
    return ResultadoLimpezaLixeira(
        executou=bool(getattr(resultado, "executou", False)),
        motivo=str(getattr(resultado, "motivo", "")),
        itens_removidos=int(getattr(resultado, "itens_removidos", 0)),
        bytes_liberados=int(getattr(resultado, "bytes_liberados", 0)),
        bytes_restantes=int(getattr(resultado, "bytes_restantes", 0)),
        itens_restantes=int(getattr(resultado, "itens_restantes", 0)),
        erros=[str(e) for e in getattr(resultado, "erros", [])],
        simulado=bool(getattr(resultado, "simulado", dry_run)),
        pastas=[str(p) for p in getattr(resultado, "pastas", [])],
    )


def linha_liberou(resultado: ResultadoLimpezaLixeira) -> str:
    """Linha humana concisa; ``""`` quando nada foi liberado."""
    if resultado.simulado or resultado.bytes_liberados <= 0:
        return ""
    return (
        f"Lixeira: liberou {formatar_bytes(resultado.bytes_liberados)} "
        f"({resultado.itens_removidos} item(ns) da lixeira do iOS)"
    )


def detalhe_doctor(
    resultado: ResultadoLimpezaLixeira,
    settings: object | None = None,
) -> str:
    """Detalhe do item ``Lixeira`` do doctor (mesmo desenho dos irmãos)."""
    habilitado, retencao, teto = _config(settings)
    # Env vence o config também no rótulo (o motor já aplicou a regra).
    habilitado = _habilitado_env(os.environ, habilitado)
    total_bytes = resultado.bytes_restantes + resultado.bytes_liberados
    total_itens = resultado.itens_restantes + resultado.itens_removidos
    if resultado.motivo == "fora do iOS/a-Shell":
        return "só no iOS/a-Shell; aqui nada é varrido"
    partes = [
        f"{formatar_bytes(total_bytes)} em {total_itens} item(ns)",
        f"automática {'ligada' if habilitado else 'desligada'}",
        f"retenção {retencao} dia(s)",
        f"teto {formatar_bytes(teto * 1024**2) if teto else 'sem teto'}",
    ]
    if resultado.bytes_liberados > 0:
        verbo = "liberaria" if resultado.simulado else "liberou"
        partes.append(
            f"{verbo} {formatar_bytes(resultado.bytes_liberados)} ({resultado.itens_removidos} item(ns))"
        )
    elif resultado.motivo:
        partes.append(resultado.motivo)
    if resultado.erros:
        partes.append(f"{len(resultado.erros)} erro(s) por item")
    return " · ".join(partes)


def detalhe_curto(resultado: ResultadoLimpezaLixeira) -> str:
    """Detalhe p/ painel de pares (cleanup): curto, sem truncar."""
    if resultado.motivo == "fora do iOS/a-Shell":
        return "só no iOS/a-Shell"
    total_bytes = resultado.bytes_restantes + resultado.bytes_liberados
    total_itens = resultado.itens_restantes + resultado.itens_removidos
    partes = [f"{formatar_bytes(total_bytes)} em {total_itens} item(ns)"]
    if resultado.bytes_liberados > 0:
        verbo = "liberaria" if resultado.simulado else "liberou"
        partes.append(f"{verbo} {formatar_bytes(resultado.bytes_liberados)}")
    elif resultado.motivo:
        partes.append(resultado.motivo)
    if resultado.erros:
        partes.append(f"{len(resultado.erros)} erro(s)")
    return " · ".join(partes)


def _aviso_humano(mostrar: bool) -> Callable[[int, int], None] | None:
    if not mostrar:
        return None

    def _avisar(itens: int, bytes_sair: int) -> None:
        from tidal_dl import ui

        ui.emit(
            ui.colorir_rotulo(
                f"Lixeira: limpando {itens} item(ns) ({formatar_bytes(bytes_sair)})…", ui.padrao
            )
        )

    return _avisar


def executar(
    settings: object | None = None,
    *,
    forcar: bool = False,
    dry_run: bool = False,
    mostrar_linha: bool = True,
    casa: str | None = None,
    env: Mapping[str, str] | None = None,
    sistema: str | None = None,
    agora: float | None = None,
    espaco_livre: int | None = None,
) -> ResultadoLimpezaLixeira:
    """Gatilho síncrono: varre (com demora avisada) e mostra a linha.

    ``mostrar_linha=False`` é a superfície silenciosa (--quiet/--json/
    --atalho/progress_json): limpa igual, sem linha solta. Nunca
    levanta: falha inesperada vira resultado com erro, o comando
    principal segue.
    """
    from tidal_dl.auxiliares.demora import vigiar

    try:
        with vigiar("limpando a lixeira", motivo="processando"):
            resultado = _limpar(
                settings,
                forcar=forcar,
                dry_run=dry_run,
                aviso=_aviso_humano(mostrar_linha),
                casa=casa,
                env=env,
                sistema=sistema,
                agora=agora,
                espaco_livre=espaco_livre,
            )
    except Exception as exc:  # gatilho nunca derruba o comando
        return ResultadoLimpezaLixeira(
            motivo="erro na limpeza automática", erros=[str(exc)], simulado=dry_run
        )
    linha = linha_liberou(resultado) if mostrar_linha else ""
    if linha:
        from tidal_dl import ui

        ui.blank()
        ui.emit(ui.colorir_rotulo(linha, ui.padrao))
        ui.blank()
    return resultado


async def executar_async(
    settings: object | None = None,
    *,
    forcar: bool = False,
    dry_run: bool = False,
    mostrar_linha: bool = True,
    casa: str | None = None,
    env: Mapping[str, str] | None = None,
    sistema: str | None = None,
    agora: float | None = None,
    espaco_livre: int | None = None,
) -> ResultadoLimpezaLixeira:
    """Gatilho assíncrono: varredura fora do laço, demora pela linha viva."""
    import asyncio

    from tidal_dl.auxiliares.demora import vigiar_async

    try:
        async with vigiar_async("limpando a lixeira", motivo="processando"):
            resultado = await asyncio.to_thread(
                _limpar,
                settings,
                forcar=forcar,
                dry_run=dry_run,
                aviso=_aviso_humano(mostrar_linha),
                casa=casa,
                env=env,
                sistema=sistema,
                agora=agora,
                espaco_livre=espaco_livre,
            )
    except Exception as exc:  # gatilho nunca derruba o comando
        return ResultadoLimpezaLixeira(
            motivo="erro na limpeza automática", erros=[str(exc)], simulado=dry_run
        )
    linha = linha_liberou(resultado) if mostrar_linha else ""
    if linha:
        from tidal_dl import ui

        ui.blank()
        ui.emit(ui.colorir_rotulo(linha, ui.padrao))
        ui.blank()
    return resultado
