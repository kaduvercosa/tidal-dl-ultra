# ==============================================================================
# MÓDULO: _partida.py (TIDAL-DL-ULTRA)
# DESCRIÇÃO: Primeiros avisos do modo Atalho do iOS, ANTES de o programa terminar
#            de carregar, entrar na conta e ler o link.
#
# Por quê
#   O iOS cancela o "Execute Long Command" que fica tempo demais sem informar
#   progresso. O modo completo (`atalho.py`) só nasce depois do login; a partida
#   (importar o programa, ler o config, entrar na conta) pode demorar dezenas de
#   segundos no iPhone, sem nenhum `progress`. Este módulo cobre esse buraco.
#
# Como
#   * `ligar()` manda o primeiro `progress` assim que o pacote é importado
#     (`tidal_dl/__init__.py`, só com `--atalho` na linha de comando).
#   * `fase("entrando na conta")` troca o título nos pontos em que o programa
#     passa de uma etapa para outra.
#   * `iniciar_batimento()` renova o título a cada 2 s com os segundos corridos
#     ("Tidal · entrando na conta · 9 s"), enquanto o login espera a rede.
#   * Ao nascer o modo completo, `parar()` entrega a barra para ele.
#
# Nada de threads: o ios_system só registra a primeira thread do processo; os
# avisos saem da thread principal (importação, laço assíncrono).
# Sem dependências: este módulo é importado antes de qualquer outro.
# ==============================================================================

from __future__ import annotations

import asyncio
import atexit
import os
import re
import shlex
import sys
import time
from typing import Any, Callable

_relogio: Callable[[], float] = time.monotonic  # trocável nos testes
T0 = _relogio()  # início do processo, para contar os segundos da partida
INTERVALO_S = 2.0  # de quanto em quanto tempo o título é renovado
FASE_INICIAL = "carregando"
# Etapas da partida, na ordem. No iPad o banner do Atalho só mostra o botão de
# parar e o ANEL de progresso (o título não aparece); por isso cada etapa também
# avança o anel (1/6, 2/6...), que nunca fecha: o download assume depois.
ETAPAS = (
    FASE_INICIAL,
    "lendo a configuração",
    "preparando",
    "entrando na conta",
    "lendo o link",
)

_estado: dict[str, Any] = {
    "executar": None,
    "ligado": False,
    "aberto": False,  # banner aberto e ainda sem --done
    "fase": FASE_INICIAL,
    "ultimo": None,
    "tarefa": None,
    "funcionou": False,  # algum `progress` já deu certo (então uma falha é passageira)
    "ultima_fracao": None,
}


ENV_PROGRESSO = "ULTRA_DL_FILA_PROGRESSO"


def arquivo_progresso() -> str:
    """Arquivo do consumidor p/ onde as telas vão quando delegado."""
    return os.environ.get(ENV_PROGRESSO, "").strip()


def eh_ios(plataforma: str | None = None, casa: str | None = None) -> bool:
    """iOS/a-Shell pelo critério leve (igual ultra-core `_partida`).

    ``sys.platform`` é ``ios`` nos builds novos, mas no a-Shell também
    aparece ``darwin`` com o ``HOME`` dentro do container do app
    (``/var/mobile/Containers/Data/Application/<uuid>``). macOS comum
    (``darwin`` com casa fora do container) não é iOS.
    """
    sistema = sys.platform if plataforma is None else plataforma
    if sistema == "ios":
        return True
    if sistema != "darwin":
        return False
    lar = (os.path.expanduser("~") if casa is None else casa).replace("\\", "/")
    return "/Containers/Data/Application/" in lar


# Comandos que baixam (mesma lista de `atalho.COMANDOS_DE_DOWNLOAD`,
# sem importar o módulo pesado na partida). A importação do pacote só
# liga a partida neles: com `TIDAL_DL_ATALHO=1` herdado, uma consulta
# (`fila listar`, `stats`) ligava a partida e gravava andamento falso
# na fila antes de a CLI filtrar (devin).
COMANDOS_BAIXA = frozenset(
    {
        "dl",
        "lucky",
        "search",
        "interactive",
        "i",
        "fun",
        "sync-playlist",
        "sp",
        "import-playlist",
        "ip",
        "sync-favorites",
        "sf",
        "retry",
    }
)
# Opções globais (parser principal) p/ o filtro leve não ler o valor
# como subcomando: `--ui compact dl LINK --atalho` suprimia a partida
# porque `compact` virava o "comando" (devin). Com valor pula o valor
# (inclusive `--opt=valor`); sem valor pula só o token; ação global
# terminal (reset/purge/show-config/sync-db/...) nunca baixa; opção
# desconhecida antes do comando é erro de uso e não abre banner.
_FLAGS_COM_VALOR = frozenset(
    {
        "--perfil",
        "--profile",
        "--proxy",
        "--ui",
        "--layout",
        "--interactive-layout",
        "--log-level",
    }
)
_FLAGS_SEM_VALOR = frozenset({"-v", "--verbose", "--quiet", "--no-color"})
_FLAGS_ACAO_GLOBAL = frozenset(
    {
        "-r",
        "--reset",
        "-p",
        "--purge",
        "-sc",
        "--show-config",
        "--sync-db",
        "--find-duplicates",
        "--watch",
    }
)

# Opções próprias da `fila` (parser dela) p/ aceitar opção válida
# antes da ação (`fila --force baixar --atalho` no tidal): com valor
# pula o valor, sem valor pula o token. O que o parser da fila não
# aceita antes da ação continua erro de uso, sem banner.
_FILA_COM_VALOR = frozenset(
    {"--max-workers", "--concurrency", "--segment-workers", "--download-parts", "--limit-rate"}
)
_FILA_SEM_VALOR = frozenset({"--force", "--abrir-pasta", "--atalho", "--atalho-json"})


def _resolver_longa(nome: str, opcoes: frozenset[str]) -> str:
    """Nome canônico; abreviação longa única do argparse vale.

    O parser usa `allow_abbrev` (padrão): `--per casa dl`,
    `fila --max 2 baixar`, `dl --dry LINK` são formas válidas
    que o filtro exato lia como erro/simulação não detectada.
    Prefixo ambíguo/desconhecido é erro de uso: devolve "".
    """
    if nome in opcoes:
        return nome
    if not nome.startswith("--"):
        return ""
    candidatas = [opcao for opcao in opcoes if opcao.startswith(nome)]
    return candidatas[0] if len(candidatas) == 1 else ""


def _eh_veto(token: str, alvos: tuple[str, ...]) -> bool:
    nome = token.split("=", 1)[0]
    if nome in alvos or nome in ("-h",):
        return True
    # Só prefixo inequívoco: --dr/--sim/--he/--vers em diante.
    return any(
        alvo.startswith(nome) and nome.startswith(alvo[:5] if alvo != "--help" else "--he")
        for alvo in alvos
        if alvo.startswith("--")
    )


def _vetado(argv: list[str]) -> bool:
    """Ajuda/versão/simulação é flag (não dado) neste argv?

    Só antes do `--`: depois dele `--help`/`--dry-run` é
    termo/posicional (`search --atalho -- --dry-run termo`
    baixa; `dl LINK -- --dry-run` é referência inválida e o
    banner fecha no erro inicial).
    """
    antes = argv[: argv.index("--")] if "--" in argv else argv
    return any(_eh_veto(a, ("--help", "--version", "--simular", "--dry-run")) for a in antes)


def _primeiro_posicional(
    argv: list[str],
    com_valor_extra: frozenset[str] = frozenset(),
    sem_valor_extra: frozenset[str] = frozenset(),
    proibidas: frozenset[str] = frozenset(),
    separador_ok: bool = False,
) -> tuple[str, int] | None:
    """Primeiro posicional pulando opções válidas; None = não baixa.

    Devolve também o índice (a ação da `fila` vem depois dele).
    `-v`/`-vv`/`-vvv` são o verbose repetido do argparse (e combina
    com `--verbose`/`--quiet`); combinado com ação global (`-vr`
    reset, `-vp` purge, `-sc` show-config) nunca baixa.
    """
    pula = False
    for indice, token in enumerate(argv):
        if pula:
            pula = False
            continue
        if token == "--":
            # `--` antes do subcomando é erro de uso do parser
            # (`-- dl LINK`); antes da ação da `fila` plana
            # (qobuz/tidal) a ação continua sendo o posicional.
            if separador_ok:
                continue
            return None
        if token.startswith("-") and token != "-":
            nome = (
                _resolver_longa(
                    token.split("=", 1)[0],
                    _FLAGS_COM_VALOR
                    | _FLAGS_SEM_VALOR
                    | _FLAGS_ACAO_GLOBAL
                    | com_valor_extra
                    | sem_valor_extra
                    | proibidas,
                )
                or token.split("=", 1)[0]
            )
            if nome in _FLAGS_ACAO_GLOBAL or nome in proibidas or re.fullmatch(r"-v*[rp]", nome):
                return None
            if nome in _FLAGS_COM_VALOR or nome in com_valor_extra:
                pula = "=" not in token
                continue
            if nome in _FLAGS_SEM_VALOR or nome in sem_valor_extra or re.fullmatch(r"-v+", nome):
                continue
            return None  # opção desconhecida: erro de uso, sem banner
        return token, indice
    return None


def _opcoes_da_fila_validas(tokens: list[str], acao: str) -> bool:
    """Depois da ação da `fila`, o parser plano aceita e baixa?

    Opção válida vale antes da ação (`fila --atalho baixar`) e
    depois dela sem item atrás (`fila baixar --atalho`); opção
    depois da ação com item atrás (`fila baixar --atalho LINK`,
    `fila baixar --atalho -- LINK`) é erro de uso do argparse
    (items `nargs="*"`), sem banner. `--` sem opção antes dele
    separa os itens (`fila baixar -- LINK`, `fila retry -- 1`);
    item flag-like depois do `--` (`-- --atalho`) e retry com
    item não numérico/duplicado não baixam.
    """
    items: list[str] = []
    opcao_vista = False
    depois_separador = False
    pula = False
    for token in tokens:
        if pula:
            pula = False
            continue
        if token == "--" and not depois_separador:
            if opcao_vista:
                return False
            depois_separador = True
            continue
        if not depois_separador and token.startswith("-") and token != "-":
            nome = (
                _resolver_longa(
                    token.split("=", 1)[0],
                    _FLAGS_COM_VALOR
                    | _FLAGS_SEM_VALOR
                    | _FLAGS_ACAO_GLOBAL
                    | _FILA_COM_VALOR
                    | _FILA_SEM_VALOR,
                )
                or token.split("=", 1)[0]
            )
            if nome in _FLAGS_ACAO_GLOBAL or re.fullmatch(r"-v*[rp]", nome):
                return False
            if nome in _FLAGS_COM_VALOR or nome in _FILA_COM_VALOR:
                opcao_vista = True
                pula = "=" not in token
                continue
            if nome in _FLAGS_SEM_VALOR or nome in _FILA_SEM_VALOR or re.fullmatch(r"-v+", nome):
                opcao_vista = True
                continue
            return False
        if opcao_vista and not depois_separador:
            return False
        items.append(token)
    if pula:
        return False
    if acao == "retry":
        return len(items) <= 1 and all(item.isdigit() for item in items)
    return all(not item.startswith("-") for item in items)


def comando_baixa(argv: list[str]) -> bool:
    """O argv é de um comando que baixa? (filtro leve, pré-argparse).

    O primeiro posicional decide, pulando opções globais com/sem
    valor (`--ui compact dl`, `--ui=compact dl`, `--perfil casa
    dl`, `-vv dl`): comando de download baixa; `fila` só com
    ação `baixar`/`retry` e opções/itens que o parser dela
    aceita; consulta/ajuda/versão/ação global nunca. Referência
    pelada sem subcomando (URL com/sem esquema, host
    www/open/play, app link, prefixo `programa:<id>`, ID,
    `@fila`) é erro de uso do parser -- quem aceita forma sem
    `dl` é o udl -- e não abre banner. `--atalho` antes do
    subcomando e `--` antes dele também são erro de uso.
    Simulação (`--simular`/`--dry-run`) é só leitura: não liga
    partida, banner nem grava andamento falso na fila, mesmo
    com o ambiente do Atalho herdado.
    """
    if _vetado(argv):
        return False
    achado = _primeiro_posicional(argv)
    if achado is None:
        return False  # sem comando é a home, não baixa
    token, indice = achado
    if token in COMANDOS_BAIXA:
        return True
    if token == "fila":
        acao = _primeiro_posicional(argv[indice + 1 :], _FILA_COM_VALOR, _FILA_SEM_VALOR, separador_ok=True)
        if acao is None or acao[0] not in ("baixar", "retry"):
            return False
        return _opcoes_da_fila_validas(argv[indice + 1 + acao[1] + 1 :], acao[0])
    return False


def _executar_padrao(comando: str) -> int:
    # Delegado pelo udl/irmão: o banner é do pai (primeira thread do
    # processo no a-Shell; a deste filho não é registrada pelo
    # ios_system e o `progress` nativo se perderia). Anexa o comando
    # no arquivo do consumidor, que reemite na thread principal.
    caminho = arquivo_progresso()
    if caminho:
        try:
            with open(caminho, "a", encoding="utf-8") as arquivo:
                arquivo.write(comando + "\n")
                arquivo.flush()
        except OSError:
            return 1
        return 0
    return int(os.system(f"{comando} >/dev/null 2>&1") or 0)


def segundos(agora: float | None = None) -> int:
    """Segundos desde o início do processo, de 2 em 2 (o título muda a cada 2 s)."""
    total = int((_relogio() if agora is None else agora) - T0)
    return total - total % 2


def titulo(agora: float | None = None) -> str:
    return f"Tidal · {_estado['fase']} · {segundos(agora)} s"


def fracao() -> tuple[int, int]:
    """(etapa atual, total) do anel; fase desconhecida fica na etapa 1.

    Delegado da fila (`ULTRA_DL_FILA_ANEL=feito/total` no ambiente):
    a partida continua da base cumulativa da rodada — mandar `1/6`
    depois de um álbum de 20000/20000 seria rejeitado pelo a-Shell
    (ele guarda o maior `done`) e o anel travaria no link delegado.
    """
    fase_atual = str(_estado["fase"])
    passo = ETAPAS.index(fase_atual) + 1 if fase_atual in ETAPAS else 1
    bruto = os.environ.get("ULTRA_DL_FILA_ANEL", "").strip()
    feito, _, total = bruto.partition("/")
    if feito.isdigit() and total.isdigit() and int(total) > 0:
        base_n, base_m = int(feito), int(total)
        return min(base_n + passo, max(base_m - 1, base_n)), base_m
    return passo, len(ETAPAS) + 1


def ultimo_anel() -> tuple[int, int]:
    """Último `(feito, total)` que a partida já mandou ao `progress`.

    O modo completo nasce com esse numerador como piso: com vários
    links a reserva já dá denominador positivo antes do 1º álbum, e
    recomeçar em zero fazia o a-Shell rejeitar as primeiras batidas
    (devin PR #168). Sem partida, `(0, 0)`."""
    fracao_enviada = _estado.get("ultima_fracao")
    if isinstance(fracao_enviada, tuple) and len(fracao_enviada) == 2:
        return int(fracao_enviada[0]), int(fracao_enviada[1])
    return 0, 0


def ligado() -> bool:
    return bool(_estado["ligado"])


def aberto() -> bool:
    """Banner aberto e ainda sem ``--done`` (quem fecha pode ser o pai)."""
    return bool(_estado.get("aberto"))


def ligar(
    executar: Callable[[str], int] | None = None,
    plataforma: str | None = None,
    casa: str | None = None,
) -> bool:
    """Começa a avisar o iOS. Só age no iOS (ou com `executar` injetado)."""
    if _estado["ligado"]:
        return True
    if executar is None:
        if not arquivo_progresso() and not eh_ios(plataforma, casa):
            return False
        executar = _executar_padrao
    _estado["executar"] = executar
    _estado["ligado"] = True
    _estado["aberto"] = True
    # Rede sistêmica: qualquer saída (erro de sintaxe/validação,
    # dry-run tardio, exceção, ajuda tardia, SystemExit) fecha o
    # banner exatamente uma vez; delegado/SEM_DONE fecha o pai.
    atexit.register(fechar)
    _estado["ultimo"] = None
    _estado["ultima_fracao"] = None
    _enviar()
    return True


def _enviar() -> None:
    executar = _estado["executar"]
    if not _estado["ligado"] or executar is None:
        return
    texto = titulo()
    anel = fracao()
    try:  # o `listar` do Atalho mostra o que o banner diria (o iPad só mostra o anel)
        from tidal_dl.auxiliares.fila import publicar_andamento

        publicar_andamento(texto)
    except Exception:  # informação de cortesia: o banner segue sem ela
        pass
    comandos = []
    if texto != _estado["ultimo"]:
        comandos.append(f"progress --title {shlex.quote(texto)}")
    if anel != _estado["ultima_fracao"]:
        comandos.append(f"progress {anel[0]}/{anel[1]}")
    if not comandos:
        return
    try:
        for comando in comandos:
            if executar(comando) != 0:
                # Sem `progress` nenhum (nunca funcionou): desiste, sem barulho.
                # Se já funcionou, a falha é passageira: tenta de novo no próximo
                # aviso em vez de deixar o banner parado em "carregando".
                if not _estado["funcionou"]:
                    _estado["ligado"] = False
                    _estado["aberto"] = False
                return
            _estado["funcionou"] = True
    except Exception:
        if not _estado["funcionou"]:
            _estado["ligado"] = False
            _estado["aberto"] = False
        return
    _estado["ultimo"] = texto
    _estado["ultima_fracao"] = anel


def fase(nome: str) -> None:
    """Troca a etapa mostrada no título (ex.: `entrando na conta`)."""
    _estado["fase"] = nome
    _enviar()


def iniciar_batimento() -> None:
    """Renova o título a cada `INTERVALO_S` até `parar()`. Precisa de laço ativo."""
    if not _estado["ligado"] or _estado["tarefa"] is not None:
        return

    async def _laco() -> None:
        while True:
            await asyncio.sleep(INTERVALO_S)
            _enviar()

    try:
        _estado["tarefa"] = asyncio.get_running_loop().create_task(_laco())
    except RuntimeError:
        _estado["tarefa"] = None


def parar() -> None:
    """Encerra os avisos da partida (o modo completo assume a barra).

    Não apaga o banner aberto: se o modo completo não mandar o
    --done (dry-run sem banner, erro, exceção), `fechar()` no fim
    do `main`/`atexit` ainda fecha exatamente uma vez.
    """
    tarefa = _estado["tarefa"]
    if tarefa is not None:
        tarefa.cancel()
    _estado["tarefa"] = None
    _estado["ligado"] = False


def _consumidor_fecha_banner() -> bool:
    """O consumidor fecha o banner só no fim da rodada?

    Mesmo contrato do emissor completo: canal de progresso ou
    `ULTRA_DL_FILA_SEM_DONE=1` (pai dono do banner) e sessão com
    `ULTRA_DL_FILA_EXECUTADOS=i/N`, `i < N` (ainda tem item).
    Sem sinal é direto/consumidor antigo: quem fecha é aqui.
    """
    if arquivo_progresso():
        return True
    if os.environ.get("ULTRA_DL_FILA_SEM_DONE", "").strip().lower() in {
        "1",
        "true",
        "sim",
    }:
        return True
    if os.environ.get("ULTRA_DL_FILA_SESSAO", "").strip().lower() in {
        "1",
        "true",
        "sim",
    }:
        indice, _, total = os.environ.get("ULTRA_DL_FILA_EXECUTADOS", "").strip().partition("/")
        return indice.isdigit() and total.isdigit() and int(indice) < int(total)
    return False


def dono_banner() -> bool:
    """Banner aberto e o ``--done`` é deste processo (não do pai)."""
    return aberto() and not _consumidor_fecha_banner()


def fechar() -> None:
    """Fecha o banner aberto, exatamente uma vez (só o dono manda --done).

    Qualquer saída depois da partida -- erro de sintaxe/validação,
    dry-run/simulação, exceção, ajuda tardia -- fecha aqui: o
    `main` chama no `finally` e o `atexit` de `ligar()` cobre a
    saída sem `finally`. Delegado com canal/SEM_DONE não fecha no
    meio da rodada (o consumidor/pai fecha no fim).
    """
    executar = _estado["executar"]
    if aberto() and executar is not None and not _consumidor_fecha_banner():
        try:
            executar("progress --done")
        except Exception:
            pass
    _estado["aberto"] = False
    parar()


def confirmar_fechado() -> None:
    """O emissor completo já mandou o --done (ou o pai vai mandar)."""
    _estado["aberto"] = False
    parar()


def reiniciar() -> None:
    """Volta ao estado inicial (testes)."""
    parar()
    _estado.update(
        executar=None,
        aberto=False,
        fase=FASE_INICIAL,
        ultimo=None,
        funcionou=False,
        ultima_fracao=None,
    )
