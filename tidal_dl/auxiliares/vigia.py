# ==============================================================================
# MÓDULO: vigia.py (TIDAL-DL-ULTRA)
# DESCRIÇÃO: Impede que um download TRAVADO segure o Long Command do Atalho.
#
# No a-Shell, quando o Atalho dá erro ou o iOS desiste do comando, o processo
# Python pode continuar vivo em segundo plano (esperando uma rede que não
# responde, uma thread presa...), renovando a marca "download em andamento" da
# fila. O Atalho seguinte então recusa começar. Este módulo evita isso:
#
#   * `pulso()` é chamado sempre que algo anda (bytes baixados, evento, linha de
#     progresso). Custa uma atribuição.
#   * `Vigia` roda numa thread à parte (funciona mesmo com o laço asyncio
#     bloqueado). Sem pulso por `limite` segundos, pede o cancelamento do
#     download (`ao_travar`); se o processo ainda estiver vivo `graca` segundos
#     depois, encerra à força (`ao_forcar`).
#   * `armar_saida()` é a rede de segurança do FIM: terminada a sessão, se o
#     Python não sair em `graca` segundos (thread presa no desligamento), sai à
#     força.
#   * O fechamento forçado fecha o banner NA THREAD PRINCIPAL: o vigia roda
#     em thread de fundo e o ios_system do a-Shell só registra a primeira
#     thread do processo -- `progress --done` daqui se perdia e o banner
#     ficava pendurado (devin). O pedido vai por sinal (handler instalado
#     na principal por `instalar_fechamento_principal`) e pelo laço do
#     emissor, que consulta `saida_forcada_pendente()` a cada tique; só se
#     a principal não responder na graça é que o vigia sai com `os._exit`
#     direto (último recurso, igual antes). Delegado/canal/SEM_DONE quem
#     fecha é o pai, no fim da rodada -- aqui não se manda `--done`.
#   * Sem corrida no fechamento: reivindicar o pedido NÃO o retira --
#     ele fica pendente enquanto o `progress --done` roda e o evento de
#     conclusão só é sinalizado depois que ele termina; o vigia espera
#     esse evento (nunca mata no meio do `--done`) ou o timeout da graça
#     limitada, p/ principal travada antes/durante não prender infinito.
#
# Só usa a biblioteca padrão. O modo Atalho é quem liga tudo isto.
# ==============================================================================

from __future__ import annotations

import contextlib
import logging
import os
import signal
import sys
import threading
import time
from collections.abc import Callable, Mapping

logger = logging.getLogger(__name__)

ENV_LIMITE = "TIDAL_DL_ATALHO_LIMITE_S"
LIMITE_PADRAO_S = 420.0  # sem nenhum sinal de vida por tanto tempo = travado
GRACA_CANCELAMENTO_S = 20.0  # tempo para o cancelamento limpo antes de matar
GRACA_SAIDA_S = 15.0  # tempo para o Python sair sozinho depois do fim
INTERVALO_S = 5.0  # de quanto em quanto tempo o vigia olha
GRACA_FECHAR_BANNER_S = 5.0  # principal fechar o banner antes do _exit direto

_pulso: list[float] = [time.monotonic()]


def pulso() -> None:
    """Avisa que o programa está andando (barato, de qualquer thread)."""
    _pulso[0] = time.monotonic()


def segundos_parado(agora: float | None = None) -> float:
    return (time.monotonic() if agora is None else agora) - _pulso[0]


def limite_do_ambiente(ambiente: Mapping[str, str] | None = None) -> float:
    """`TIDAL_DL_ATALHO_LIMITE_S` em segundos; 0 desliga o vigia."""
    env = os.environ if ambiente is None else ambiente
    bruto = str(env.get(ENV_LIMITE, "")).strip()
    if not bruto:
        return LIMITE_PADRAO_S
    try:
        valor = float(bruto.replace(",", "."))
    except ValueError:
        return LIMITE_PADRAO_S
    return max(valor, 0.0)


def _liberar_fila() -> None:
    """Solta a marca "download em andamento" para o próximo Atalho não esperar."""
    try:
        from tidal_dl.auxiliares import fila

        leitor = fila.Fila()
        # Só a marca do consumidor DESTE processo (token dono): sair
        # à força não libera a fila de outro consumidor já rodando.
        token = fila.token_consumidor_processo()
        if token:
            leitor.limpar_ativo(token=token)
        leitor.limpar_andamento()
    except Exception as exc:  # a fila é só cortesia: sair vem antes
        logger.debug("vigia: não consegui soltar a fila: %s", exc)


# Pedido de saída forçada p/ a thread principal fechar o banner:
# (codigo,) enquanto pendente OU fechando -- reivindicar não retira
# o pedido, senão o vigia via a lista vazia e matava o processo no
# meio do `progress --done`, com o banner aberto (corrida devin).
# Só `_concluir_fechamento`, depois do `--done` terminar, limpa o
# pedido e sinaliza o evento que o vigia espera (com timeout da
# graça). O handler de sinal e o tique do emissor reivindicam; o
# vigia só sai direto se a conclusão não chegar na graça.
_pedido_forcar: list[int] = []
_fechamento_reivindicado: list[bool] = [False]
_fechamento_concluido = threading.Event()
_handler_instalado = False


def _concluir_fechamento() -> None:
    """Fecha o estado DEPOIS do `--done` terminar e acorda o vigia."""
    _pedido_forcar.clear()
    _fechamento_reivindicado[0] = False
    _fechamento_concluido.set()


def _reivindicar_fechamento() -> int | None:
    """Principal assume o pedido sem retirá-lo (uma vez só).

    Handler de sinal e tique do emissor rodam na mesma thread
    (principal/laço); a marca impede o sinal aninhado de fechar de
    novo no meio do fechamento do tique, e o pedido continua
    pendente até `_concluir_fechamento` -- é o que tira a corrida
    com o vigia, que espera o evento de conclusão, não lista vazia.
    """
    if not _pedido_forcar or _fechamento_reivindicado[0]:
        return None
    _fechamento_reivindicado[0] = True
    return _pedido_forcar[0]


def _sinal_fechamento() -> int | None:
    """Sinal dedicado ao fechamento forçado (sem SIGUSR1 no Windows)."""
    numero = getattr(signal, "SIGUSR1", None)
    return int(numero) if numero is not None else None


def _fechar_banner_e_sair(codigo: int) -> None:
    """Na thread principal: ``progress --done`` (se dono) e sai.

    É o único caminho em que o `--done` chega ao banner no a-Shell:
    o ios_system só registra a primeira thread do processo.
    """
    with contextlib.suppress(Exception):
        from tidal_dl.auxiliares import _partida

        _partida.fechar()
    with contextlib.suppress(Exception):
        sys.stdout.flush()
        sys.stderr.flush()
    # Conclusão só agora, com o `--done` já terminado: é este evento
    # que libera o vigia p/ encerrar sem cortar o fechamento.
    _concluir_fechamento()
    os._exit(codigo)


def _ao_sinal_fechamento(_numero: int, _quadro: object) -> None:
    # Roda na thread principal, interrompendo o que ela fazia
    # (inclusive espera bloqueante): fecha o banner e sai já --
    # o cancelamento limpo já teve a graça dele e não destravou.
    codigo = _reivindicar_fechamento()
    if codigo is None:
        return  # sinal sem pedido (ou já fechando): não é p/ fechar
    try:
        _fechar_banner_e_sair(codigo)
    finally:
        _concluir_fechamento()


def instalar_fechamento_principal() -> bool:
    """Instala o handler do fechamento forçado (só thread principal).

    Chamado ao ligar o vigia e ao armar a saída do fim, sempre da
    principal/laço. Sem sinal no sistema (Windows) ou fora da
    principal, devolve False e o fechamento cai no caminho direto
    (fora do iOS o `progress` nem existe). Idempotente; o handler
    fica pelo resto do processo (a saída armada do fim também pode
    precisar dele) e só age com pedido pendente do vigia.
    """
    global _handler_instalado
    numero = _sinal_fechamento()
    if numero is None or threading.current_thread() is not threading.main_thread():
        return False
    if _handler_instalado:
        return True
    try:
        signal.signal(numero, _ao_sinal_fechamento)
    except (OSError, ValueError, AttributeError):
        return False
    _handler_instalado = True
    return True


def saida_forcada_pendente() -> int | None:
    """Código da saída forçada pedida pelo vigia, se houver.

    Continua pendente enquanto a principal fecha o banner: só sai
    daqui quando o `--done` termina (`_concluir_fechamento`).
    """
    return _pedido_forcar[0] if _pedido_forcar else None


def executar_saida_forcada_na_principal() -> bool:
    """Consome o pedido no tique do emissor (thread do laço).

    Cobre o laço vivo com a tarefa de download travada (o sinal é
    p/ o laço bloqueado); devolve False sem pedido pendente.
    """
    codigo = _reivindicar_fechamento()
    if codigo is None:
        return False
    try:
        _fechar_banner_e_sair(codigo)
    finally:
        _concluir_fechamento()
    return True  # pragma: no cover - _fechar_banner_e_sair não volta


def _banner_e_deste_processo() -> bool:
    try:
        from tidal_dl.auxiliares import _partida

        return _partida.dono_banner()
    except Exception:
        return False


def forcar_saida(codigo: int, mensagem: str = "") -> None:
    """Escreve o motivo, solta a fila e encerra o processo SEM esperar ninguém.

    Com banner aberto deste processo e chamada fora da thread
    principal (vigia/timer), o `--done` precisa sair da principal
    p/ chegar ao banner no a-Shell: registra o pedido, sinaliza a
    principal (handler) e espera o evento de conclusão -- que só
    vem depois do `progress --done` terminar, então encerrar daqui
    nunca corta o fechamento no meio (o tique do emissor também
    reivindica o pedido se o laço estiver vivo). Só se a principal
    travar antes/durante o fechamento e a graça curta esgotar é
    que sai direto daqui (banner pode ficar, mas o processo não
    segura o Long Command nem prende infinito). Banner do pai
    (delegado/canal/SEM_DONE) não recebe `--done` daqui.
    """
    try:
        if mensagem:
            print(mensagem, flush=True)
        _liberar_fila()
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception as exc:  # o que importa é sair
        logger.debug("vigia: falha ao descarregar a saída: %s", exc)
    na_principal = threading.current_thread() is threading.main_thread()
    numero = _sinal_fechamento()
    if not na_principal and _banner_e_deste_processo():
        if not _pedido_forcar:
            # Primeiro pedido manda; um segundo vigia/timer espera o
            # mesmo fechamento, sem zerar o evento nem trocar o código
            # no meio do `--done` da principal.
            _fechamento_concluido.clear()
            _fechamento_reivindicado[0] = False
            _pedido_forcar[:] = [codigo]
        if numero is not None and _handler_instalado:
            # pthread_kill na principal: raise_signal daqui mandaria
            # o sinal p/ esta thread de fundo e o handler (que só
            # roda na principal) nunca acordaria o laço bloqueado.
            principal = threading.main_thread().ident
            with contextlib.suppress(OSError, ValueError, AttributeError):
                if principal is not None and hasattr(signal, "pthread_kill"):
                    signal.pthread_kill(principal, numero)
                else:
                    os.kill(os.getpid(), numero)
        # Espera a CONCLUSÃO do fechamento (evento sinalizado só
        # depois do `--done` terminar), nunca lista vazia: lista
        # vazia era a corrida -- a principal retirava o pedido ao
        # começar e o vigia matava no meio do `--done`. Timeout da
        # graça = principal travada antes/durante o fechamento:
        # revoga o pedido (p/ não começar tarde, disputando com o
        # _exit) e sai direto, sem prender infinito.
        if not _fechamento_concluido.wait(GRACA_FECHAR_BANNER_S):
            _pedido_forcar.clear()
            _fechamento_reivindicado[0] = False
    elif na_principal:
        _fechar_banner_e_sair(codigo)
    else:
        # Sem banner deste processo (já fechado ou do pai): o
        # fechar() aqui é no-op p/ o --done e só limpa o estado.
        with contextlib.suppress(Exception):
            from tidal_dl.auxiliares import _partida

            _partida.fechar()
    os._exit(codigo)


def duracao_texto(segundos: float) -> str:
    total = max(int(segundos), 0)
    minutos, resto = divmod(total, 60)
    return f"{minutos} min {resto:02d} s" if minutos else f"{resto} s"


class Vigia:
    """Observa `pulso()`; cancela o que travou e, se preciso, mata o processo."""

    def __init__(
        self,
        ao_travar: Callable[[float], None],
        ao_forcar: Callable[[float], None],
        limite: float = LIMITE_PADRAO_S,
        graca: float = GRACA_CANCELAMENTO_S,
        intervalo: float = INTERVALO_S,
        relogio: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ao_travar = ao_travar
        self.ao_forcar = ao_forcar
        self.limite = limite
        self.graca = graca
        self.intervalo = intervalo
        self._relogio = relogio
        self._parar = threading.Event()
        self._thread: threading.Thread | None = None
        self._cancelou_em: float | None = None

    @property
    def ativo(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def iniciar(self) -> None:
        if self.limite <= 0 or self._thread is not None:
            return
        from tidal_dl.auxiliares.executores import iniciar_isolada

        self._thread = iniciar_isolada(self._rodar, nome="tidal-vigia")

    def parar(self) -> None:
        self._parar.set()

    def _rodar(self) -> None:
        while not self._parar.wait(self.intervalo):
            if self.tique():
                return

    def tique(self) -> bool:
        """Uma olhada. True quando o vigia já fez tudo o que podia (acabou)."""
        agora = self._relogio()
        parado = segundos_parado(agora)
        if self._cancelou_em is None:
            if parado >= self.limite:
                self._cancelou_em = agora
                self._chamar(self.ao_travar, parado)
            return False
        if agora - self._cancelou_em >= self.graca:
            self._chamar(self.ao_forcar, parado)
            return True
        return False

    @staticmethod
    def _chamar(funcao: Callable[[float], None], parado: float) -> None:
        try:
            funcao(parado)
        except Exception as exc:  # o vigia nunca pode cair antes de agir
            logger.debug("vigia: %s falhou: %s", getattr(funcao, "__name__", "?"), exc)


def armar_saida(
    codigo: int = 0,
    graca: float = GRACA_SAIDA_S,
    forcar: Callable[[int], None] = forcar_saida,
) -> threading.Timer:
    """Rede de segurança do fim: se o Python não sair em `graca` s, sai à força.

    O timer é daemon: se o Python sair sozinho, ele some junto, sem custo.
    """
    instalar_fechamento_principal()
    from tidal_dl.auxiliares.executores import isolada

    temporizador = threading.Timer(graca, isolada(forcar), args=(codigo,))
    temporizador.daemon = True
    temporizador.start()
    return temporizador
