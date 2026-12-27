"""Ponte/reserva do aviso de demora: nenhuma espera possível fica muda.

Desenho aprovado em vídeo (2026-12-27, referência deezer PR #46,
idêntico ao qobuz): a linha viva nasce com a etapa do download
(capa/letra/áudio nomeados, provedor e tempo, spinner ASCII,
flush) e fica atualizando -- nunca o silêncio do ``[01/14]
Baixando: Título`` travado sem etapa/motivo, e nunca o spam
permanente ``Aguardando: 13 esperas``/``Demora encerrada``/
``Espera longa`` da foto. Ela só sai substituída pela próxima
linha permanente (árvore/resumo) e volta embaixo dela se a etapa
continua. Sem índice/título duplicados: a largada/bloco já
identificaram a faixa; a viva é só etapa/provedor/tempo/sem
resposta e, no paralelo, uma só agregada (a mais antiga/travada
+ ``N esperas``). No sequencial a mesma viva vai abaixo da barra
tqdm própria (``tidal_dl.ui.progress_tracker``), sem postfix
cortável. Sem resposta há ~18 s ganha ``· sem resposta``; timeout
de fonte de letra (15 s/fonte) mostra ``· trocando de provedor``
por 3 s. Em tela estreita (40 colunas do iPhone) a viva desce em
várias linhas físicas alinhadas pela guia vertical, sem cortar
etapa/provedor/tempo; a substituição apaga todas, sem fantasma.

O vigia mora aqui (cópia local) porque o ultra-core publicado
(pin ``ultra-core>=0.10.6,<0.11``) ainda não traz este desenho;
o vigia do núcleo fica silenciado (``ativo=False``) p/ a
instrumentação interna dele não duplicar nem regredir o aviso.
Quando o núcleo publicar o formato novo, a delegação volta sem
mudar chamador nenhum. Sem thread nova (a-Shell): no caminho
assíncrono uma única tarefa do laço principal acorda 2x/s e
redesenha; no síncrono quem espera de propósito
(cooldown/retry/pausa) dorme em fatias e chama
:meth:`VigiaDemora.tick` entre elas, e uma operação síncrona
bloqueante rodando no executor existente é vigiada pela tarefa
do laço principal (o registro é seguro entre threads).

Regras de exibição:

- Etapa imediata (``imediata=True``: capa/letra/áudio do
  download): viva desde 0 s, ``[|] Letra: Musixmatch · 6s de
  15s``, spinner ASCII 2 quadros/s, atualizada no tick.
- Espera genérica (MusicBrainz, rede, trava...): 0--4 s nada;
  aos 5 s a mesma viva curta (``[*] Aguardando: MusicBrainz ·
  17s``), sem repetir título/item da largada. Espera conhecida
  >= 4 s (Retry-After/cooldown/pausa) avisa de imediato com
  contagem regressiva curta (``tenta em 20s``).
- No terminal (TTY ou a-Shell/iOS, onde stderr não é TTY mas
  também não é arquivo) NÃO há linha permanente de demora: nem
  aos 30 s, nem fechamento, nem resumo ``Espera longa`` -- a
  viva atualizando é o aviso, e a próxima permanente da árvore
  a substitui (repondo embaixo se a etapa continua). Pipe/log
  (stderr arquivo/fifo fora do iOS): sem transitória nem ANSI,
  uma única permanente curta aos 30 s por grupo, sem repetição
  nem fechamento. ``quiet``: nenhuma viva; só a permanente
  única de pipe/log aos 60 s. JSON: stdout intocado, só evento
  estruturado (item/motivo completos) no canal de eventos.
  Atalho: nenhuma linha aqui (banner/resumo são a tela dele).
- Paralelo: uma viva agregada só. Prioridade: timeout trocando
  de provedor, etapa sem resposta, letra/capa mais antiga,
  espera genérica, áudio travado; áudio fluindo só aparece se
  nada espera. Registro de fundo (modo do comando, vaga de
  semáforo) não infla a contagem nem rouba a tela de uma etapa.
- Qualquer largura (79/60/48/40/37): a viva quebra pela guia
  (``  │ ``) sem cortar nada e sem ocupar a última coluna
  (a-Shell quebra sozinha nela e cada redesenho viraria linha
  permanente repetida). CJK conta 2 células, combinante/ZWJ 0,
  emoji com VS16 conta 2. ``NO_COLOR``/sem Unicode: ASCII.
- Login/QR/servidor (``aguardando_usuario=True``): espera do
  usuário não é demora incomum; a viva mostra a contagem de
  validade quando quem chama informa ``validade``. Heartbeat
  do modo (processando a fila/baixando) sem validade é só do
  Atalho: no terminal não imprime, p/ não intercalar com a
  árvore; espera real de trabalho continua no terminal.
- Motivo é vocabulário fechado pt-BR (:data:`MOTIVOS`);
  operação, serviço e item são limpos de URL/query/token/ANSI
  antes de exibir. Nunca token, URL com código/query ou
  segredo na linha. Rótulo em ``accent_color`` só até ``:``,
  resto na cor padrão do terminal.

Uso pelos programas (adaptador fino)::

    from tidal_dl.auxiliares.demora import configurar_demora, vigiar, vigiar_async

    configurar_demora(accent=settings.accent_color, quiet=quiet,
                      json_modo=json_modo, eventos=emitir_evento)
    async with vigiar_async("buscando capa", servico="Apple", imediata=True):
        ...
    with vigiar("organizando", item=pasta) as espera:
        espera.atualizar(motivo="processando", tentativa=2, total_tentativas=5)
        ...

O vigia padrão já nasce ativo escrevendo em stderr (stdout/JSON
intocados), respeitando ``NO_COLOR`` e
``TIDAL_DL_DEMORA=off|quiet|json`` (ou ``ULTRA_CORE_DEMORA``);
quem tem superfície própria (Atalho, quiet, JSON, barra do
tqdm) configura uma vez no boot. Compatível com Python
3.10--3.15 e a-Shell: só stdlib, nenhuma thread nova.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import shutil
import sys
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from types import TracebackType
from typing import Any

# Sem importar ultra_core.ui aqui: a UI importa utilidades, que importa
# este módulo (trava/limitador vigiados) -- importar a UI fecharia um
# ciclo. Accent entra como objeto com ``escape`` (o Accent da UI), texto
# "R;G;B" ou tupla RGB; detecção de cor/Unicode é a regra curta abaixo.
_RESET = "\033[0m"
_ACCENT_PADRAO_RGB = (95, 168, 211)


def _escape_accent(accent: Any) -> str:
    escape = getattr(accent, "escape", None)
    if isinstance(escape, str):
        return escape
    rgb: tuple[int, int, int] | None = None
    if isinstance(accent, (tuple, list)) and len(accent) == 3:
        try:
            rgb = (int(accent[0]), int(accent[1]), int(accent[2]))
        except (TypeError, ValueError):
            rgb = None
    elif isinstance(accent, str) and accent.strip():
        partes = accent.replace(",", ";").replace(" ", ";").split(";")
        try:
            valores = [int(parte) for parte in partes if parte]
        except ValueError:
            valores = []
        if len(valores) == 3 and all(0 <= v <= 255 for v in valores):
            rgb = (valores[0], valores[1], valores[2])
    if rgb is None:
        rgb = _ACCENT_PADRAO_RGB
    return f"\033[38;2;{rgb[0]};{rgb[1]};{rgb[2]}m"


def _detectar_cor(tty: bool) -> bool:
    if "NO_COLOR" in os.environ or "--no-color" in sys.argv:
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    if os.environ.get("TERM", "").lower() in ("dumb", "") and os.name != "nt":
        return False
    return tty


def _detectar_unicode() -> bool:
    return "utf" in (getattr(sys.stderr, "encoding", None) or "").lower()


__all__ = [
    "LIMIAR_ESPERA_CONHECIDA_S",
    "LIMIAR_LINHA_VIVA_S",
    "LIMIAR_PERMANENTE_S",
    "LIMIAR_QUIET_S",
    "LIMIAR_SEM_RESPOSTA_S",
    "MOTIVOS",
    "ConfigDemora",
    "EsperaDemora",
    "EventoDemora",
    "VigiaDemora",
    "configurar_demora",
    "dormir_async",
    "dormir_sync",
    "formatar_espera",
    "definir_barra_sequencial",
    "limpar_linha_viva",
    "registrar_bytes_etapa",
    "repor_linha_viva",
    "motivo_de_status",
    "postfix_sem_dados",
    "reiniciar_demora_para_testes",
    "resumo_esperas",
    "tela_espera_atalho",
    "vigia_padrao",
    "vigiar",
    "vigiar_async",
]

LIMIAR_LINHA_VIVA_S = 5.0
LIMIAR_ESPERA_CONHECIDA_S = 4.0
LIMIAR_PERMANENTE_S = 30.0
LIMIAR_QUIET_S = 60.0
# Etapa imediata sem progresso há ~18 s: ``· sem resposta`` na viva
# (desenho aprovado; a fonte de letra tem teto de 15 s, então o
# timeout nomeado costuma chegar antes).
LIMIAR_SEM_RESPOSTA_S = 18.0
# Timeout de fonte nomeado fica visível 3 s (``trocando de provedor``).
TIMEOUT_VISIVEL_S = 3.0
_QUADROS_SPINNER = "|/-\\"

# Vocabulário fechado de motivos (código -> texto pt-BR exibido).
MOTIVOS: dict[str, str] = {
    "aguardando": "aguardando",
    "limite": "limite de requisições (429)",
    "servidor_instavel": "servidor instável (503)",
    "servidor_erro": "erro do servidor",
    "sem_resposta": "sem resposta",
    "reconectando": "reconectando",
    "aguardando_vaga": "aguardando vaga",
    "processando": "processando no aparelho",
    "pausa": "pausa configurada",
    "cooldown": "pausa pedida pelo serviço",
    "trava": "aguardando trava de arquivo",
    "banco": "aguardando banco de dados",
    "fila": "aguardando na fila",
    "usuario": "aguardando você",
    "sonda": "verificando o programa",
    "atualizacao": "verificando atualização",
    "hook": "executando comando configurado",
    "rede": "aguardando a rede",
}
_MOTIVOS_POR_TEXTO = {texto: codigo for codigo, texto in MOTIVOS.items()}

# Motivo curto da linha (o texto completo de MOTIVOS fica no evento
# estruturado). ``None`` = motivo redundante com o rótulo/detalhe
# ("aguardando vaga" depois de "Aguardando: MusicBrainz" só repete),
# então some da linha; os demais só entram quando informam algo novo.
_MOTIVOS_CURTOS: dict[str, str | None] = {
    "aguardando": None,
    "limite": "limite (429)",
    "servidor_instavel": "instável (503)",
    "servidor_erro": "erro do servidor",
    "sem_resposta": "sem resposta",
    "reconectando": "reconectando",
    "aguardando_vaga": None,
    "processando": "processando",
    "pausa": None,
    "cooldown": "pausa do serviço",
    "trava": "trava de arquivo",
    "banco": "banco de dados",
    "fila": None,
    "usuario": None,
    "sonda": None,
    "atualizacao": None,
    "hook": "comando configurado",
    "rede": None,
}

_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://\S+", re.IGNORECASE)
_SEGREDO = re.compile(
    r"\b(token|access_token|refresh_token|code|codigo|senha|password|secret|"
    r"authorization|cookie|session|api[_-]?key)\s*[:=]\s*\S+",
    re.IGNORECASE,
)
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))")
_CONTROLE = re.compile(r"[\x00-\x1f\x7f]+")


def _limpo(texto: object, limite: int = 60) -> str:
    """Texto exibível: sem URL/query/token/ANSI/controle, uma linha só."""
    bruto = _ANSI.sub("", str(texto or ""))
    bruto = _URL.sub("", bruto)
    bruto = _SEGREDO.sub("", bruto)
    bruto = _CONTROLE.sub(" ", bruto)
    bruto = " ".join(bruto.split()).strip(" ·|-,;:")
    if len(bruto) > limite:
        bruto = bruto[: max(1, limite - 1)].rstrip() + "…"
    return bruto


def _sem_acento(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c)).replace(
        "…", "..."
    )


def _motivo_codigo(motivo: object) -> str:
    bruto = str(motivo or "").strip().lower()
    if bruto in MOTIVOS:
        return bruto
    if bruto in _MOTIVOS_POR_TEXTO:
        return _MOTIVOS_POR_TEXTO[bruto]
    return "aguardando"


def motivo_de_status(status: int) -> str:
    """Código de motivo fechado para um status HTTP de retry."""
    if status == 429:
        return "limite"
    if status == 503:
        return "servidor_instavel"
    if status in (408, 425):
        return "sem_resposta"
    return "servidor_erro"


def _celulas(caractere: str) -> int:
    if unicodedata.combining(caractere) or unicodedata.category(caractere) in {"Mn", "Me", "Cf"}:
        return 0  # combinante, variation selector, ZWJ: sem célula própria
    return 2 if unicodedata.east_asian_width(caractere) in {"W", "F"} else 1


def _largura_celulas(texto: str) -> int:
    """Células do texto sem ANSI, com apresentação emoji (VS16) em 2.

    ``❤️``/``⬇️`` são base de 1 célula + U+FE0F, mas o terminal
    exibe 2: contar 1 fazia a linha quebrar sozinha e a limpeza
    do bloco deixar resíduo (devin deezer PR #46). CJK 2,
    combinante/ZWJ 0.
    """
    limpo = _ANSI.sub("", texto)
    total = 0
    for indice, caractere in enumerate(limpo):
        if caractere == "\ufe0f":
            if indice and _celulas(limpo[indice - 1]) == 1:
                total += 1  # apresentação emoji: base 1 -> 2 células
            continue
        total += _celulas(caractere)
    return total


def _spinner(agora: float) -> str:
    """Quadro do spinner ASCII (2 quadros/s, no ritmo do tick)."""
    return _QUADROS_SPINNER[int(max(0.0, agora) * 2) % len(_QUADROS_SPINNER)]


def _quebrar_viva(texto: str, largura: int, *, unicode: bool = True) -> list[str]:
    """Quebra a viva em linhas físicas sem cortar nada.

    Largura útil é ``largura - 1`` (nunca a última coluna: no
    a-Shell ela quebra sozinha e o redesenho vira permanente
    repetido). A continuação desce alinhada pela guia vertical
    (``  │ ``), igual à árvore final. CJK conta 2 células,
    combinante/ZWJ 0 e nunca abre linha; palavra maior que a
    tela parte entre linhas sem perder caractere. ANSI do
    rótulo (accent só no ``Rótulo:``) fica intacto na 1ª linha.
    """
    limite = max(8, int(largura) - 1)
    bruto = str(texto or "")
    if not bruto:
        return []
    guia = "  │ " if unicode else "  | "
    linhas: list[str] = []
    atual = ""
    largura_atual = 0

    def _fechar() -> None:
        nonlocal atual, largura_atual
        linhas.append(atual.rstrip())
        atual = guia
        largura_atual = _largura_celulas(guia)

    for palavra in bruto.split(" "):
        if not palavra:
            continue
        celulas = _largura_celulas(palavra)
        separador = 1 if atual.strip(" │|") else 0
        if largura_atual + separador + celulas <= limite:
            atual += (" " if separador else "") + palavra
            largura_atual += separador + celulas
            continue
        if separador:
            _fechar()
        # Palavra que sozinha não cabe: parte por células, sem
        # começar linha com combinante nem estourar com CJK.
        resto = palavra
        while resto:
            disponivel = limite - largura_atual
            corte = 0
            usadas = 0
            for unidade in re.finditer(r"\x1b\[[0-9;]*m|.", resto, re.DOTALL):
                trecho = unidade.group(0)
                if trecho.startswith("\x1b["):
                    corte = unidade.end()
                    continue
                largura_c = _celulas(trecho)
                if largura_c == 1 and resto[unidade.end() : unidade.end() + 1] == "\ufe0f":
                    largura_c = 2  # apresentação emoji
                if usadas + largura_c > disponivel and usadas:
                    break
                if not usadas and largura_c == 0 and linhas:
                    # Combinante/ZWJ cola no fim da linha anterior.
                    linhas[-1] += trecho
                    corte = unidade.end()
                    continue
                usadas += largura_c
                corte = unidade.end()
                if usadas >= disponivel:
                    # Combinantes seguintes ainda colam nesta linha.
                    for seguinte in re.finditer(r"\x1b\[[0-9;]*m|.", resto[corte:], re.DOTALL):
                        if seguinte.group(0).startswith("\x1b[") or _celulas(seguinte.group(0)) == 0:
                            corte += len(seguinte.group(0))
                        else:
                            break
                    break
            atual += resto[:corte]
            largura_atual += usadas
            resto = resto[corte:]
            if resto:
                _fechar()
    if atual.strip(" │|"):
        linhas.append(atual.rstrip())
    return linhas or [bruto]


def _truncar_celulas(texto: str, limite: int, *, unicode: bool = True) -> str:
    """Trunca p/ caber em ``limite`` células, sem fatiar número.

    Derruba segmentos inteiros do meio (``·``); o fim carrega
    tempo no fim ("tenta em 30s") e fica
    intacto -- corte pelo meio transformava 646 em …6.
    """
    if limite <= 0:
        return ""
    if _largura_celulas(texto) <= limite:
        return texto
    reticencias = "…" if unicode else "."
    sep = " · " if unicode else " | "
    segmentos = texto.split(sep)
    # Segmentos do meio cedem primeiro; o tempo do fim fica.
    cortou = False
    while len(segmentos) > 3 and _largura_celulas(sep.join(segmentos)) > limite:
        segmentos.pop(0)
        cortou = True
    if cortou:
        segmentos.insert(0, reticencias)
    texto = sep.join(segmentos)
    if _largura_celulas(texto) > limite:
        # Último recurso: cauda (contagem/motivo) intacta, cabeça corta.
        cauda = segmentos[-1] if segmentos else texto
        if _largura_celulas(cauda) > limite - 2:
            corte = []
            largura = 0
            for caractere in cauda:
                celulas = (
                    0
                    if unicodedata.combining(caractere)
                    else (2 if unicodedata.east_asian_width(caractere) in {"W", "F"} else 1)
                )
                if largura + celulas > limite - 1:
                    break
                corte.append(caractere)
                largura += celulas
            return "".join(corte).rstrip() + reticencias
        cabeca = sep.join(segmentos[:-1])
        if _largura_celulas(cauda) + 4 > limite:
            return reticencias + cauda
        cabe = limite - _largura_celulas(cauda) - 4
        corte = []
        largura = 0
        for caractere in cabeca:
            celulas = (
                0
                if unicodedata.combining(caractere)
                else (2 if unicodedata.east_asian_width(caractere) in {"W", "F"} else 1)
            )
            if largura + celulas > cabe:
                break
            corte.append(caractere)
            largura += celulas
        texto = "".join(corte).rstrip() + reticencias + sep + cauda
    return texto


def _duracao(segundos: float) -> str:
    total = max(0, round(segundos))
    if total < 60:
        return f"{total}s"
    minutos, resto = divmod(total, 60)
    return f"{minutos}min{resto:02d}s" if resto else f"{minutos}min"


def _etapa_curta(operacao: str, servico: str, motivo: str) -> tuple[str, str]:
    """(rótulo, detalhe) curtos, sem repetir etapa/provedor/título.

    A operação livre dos programas ("buscando capa", "consultando
    MusicBrainz") vira etapa de uma palavra + provedor uma vez só;
    sem provedor, o detalhe é o motivo curto ou a própria operação
    (que aí é a única informação). O item/título nunca entra: já
    está na largada da faixa (``[02/12] Baixando: ...``).
    """
    op = _sem_acento(operacao).lower()
    if "capa" in op:
        return "Capa", servico or "aguardando"
    if "letra" in op:
        return "Letra", servico or "aguardando"
    if "genero" in op:
        return "Gênero", servico or "aguardando"
    if "convertendo" in op:
        return "Conversão", "vídeo" if "video" in op else "áudio" if "audio" in op else "aguardando"
    if "verificando audio" in op or "verificando integridade" in op:
        return "Verificação", "áudio"
    if "lixeira" in op:
        return "Lixeira", "limpando"
    if "limite de banda" in op:
        return "Aguardando", "limite de banda"
    if "pausa entre faixas" in op or "proxima sincronizacao" in op:
        return "Aguardando", "pausa"
    if "monitorando" in op:
        return "Monitorando", servico or "pasta"
    if "login" in op or motivo == "usuario":
        return "Login", servico or "aguardando você"
    if "baixando" in op or "download" in op:
        # Etapa do download nomeada como no desenho aprovado
        # (``[|] Áudio: Tidal · 12s``); genérico fica Download.
        if "video" in op:
            return "Vídeo", servico or "aguardando"
        if "audio" in op or "faixa" in op:
            return "Áudio", servico or "aguardando"
        return "Download", servico or "aguardando"
    if "atualiza" in op:
        return "Atualização", servico or "aguardando"
    if "biblioteca" in op:
        return "Biblioteca", servico or "aguardando"
    if "relatorio" in op:
        return "Relatório", servico or "aguardando"
    if "trava" in op:
        return "Trava", servico or "aguardando"
    if "hook" in op or motivo == "hook":
        return "Hook", servico or "executando"
    if "verificando programa" in op or motivo == "sonda":
        return "Programa", servico or "verificando"
    if "organizando" in op or "organizar" in op:
        return "Organizando", servico or "aguardando"
    if servico:
        # "consultando MusicBrainz" + servico MusicBrainz: o provedor
        # já diz tudo; repetir a operação era a linha longa da foto.
        return "Aguardando", servico
    if "nova tentativa" in op:
        return "Aguardando", "nova tentativa"
    if "vaga" in op:
        return "Aguardando", "vaga"
    curto = _MOTIVOS_CURTOS.get(motivo)
    if curto:
        return "Aguardando", curto
    return "Aguardando", operacao


def _cortar_celulas(texto: str, limite: int, *, unicode: bool = True) -> str:
    """Corta ``texto`` p/ ``limite`` células com reticências no fim."""
    if _largura_celulas(texto) <= limite:
        return texto
    reticencias = "…" if unicode else "..."
    if limite <= len(reticencias):
        return reticencias[: max(0, limite)]
    corte: list[str] = []
    largura = 0
    for caractere in texto:
        celulas = (
            0
            if unicodedata.combining(caractere)
            else (2 if unicodedata.east_asian_width(caractere) in {"W", "F"} else 1)
        )
        if largura + celulas > limite - len(reticencias):
            break
        corte.append(caractere)
        largura += celulas
    return "".join(corte).rstrip() + reticencias


def _montar_curta(
    rotulo: str,
    detalhe: str,
    extras: list[str],
    tempo: str,
    limite: int,
    *,
    unicode: bool = True,
    rotulo_curto: str = "",
    tempo_curto: str = "",
) -> str:
    """``Rótulo: detalhe · extra · tempo`` cabendo em ``limite`` células.

    Extras (motivo/tentativa) caem primeiro, na ordem dada; depois o
    detalhe encurta com reticências (ou some, se não sobra espaço
    legível) e só então o rótulo. Etapa/provedor/tempo sobrevivem
    sempre que fisicamente cabem -- nunca fatiar o número do tempo.
    """
    sep = " · " if unicode else " | "

    def montar(rot: str, det: str, ext: list[str]) -> str:
        partes = [det, *ext, tempo] if det else [*ext, tempo]
        return f"{rot}: {sep.join(partes)}"

    extras = list(extras)
    texto = montar(rotulo, detalhe, extras)
    while extras and _largura_celulas(texto) > limite:
        extras.pop(0)
        texto = montar(rotulo, detalhe, extras)
    if _largura_celulas(texto) <= limite:
        return texto
    # Rótulo/tempo abreviam antes de o provedor (detalhe) cortar.
    if rotulo_curto and rotulo_curto != rotulo:
        rotulo = rotulo_curto
        texto = montar(rotulo, detalhe, extras)
        if _largura_celulas(texto) <= limite:
            return texto
    if tempo_curto and tempo_curto != tempo:
        tempo = tempo_curto
        texto = montar(rotulo, detalhe, extras)
        if _largura_celulas(texto) <= limite:
            return texto
    # Sobra p/ o detalhe: limite - "Rótulo: " - sep - tempo.
    sobra = limite - _largura_celulas(rotulo) - 2 - _largura_celulas(sep) - _largura_celulas(tempo)
    if sobra >= 4:
        return montar(rotulo, _cortar_celulas(detalhe, sobra, unicode=unicode), extras)
    texto = montar(rotulo, "", extras)
    if _largura_celulas(texto) <= limite:
        return texto
    sobra_rotulo = limite - 2 - _largura_celulas(tempo)
    if sobra_rotulo >= 1:
        return montar(_cortar_celulas(rotulo, sobra_rotulo, unicode=unicode), "", [])
    return _cortar_celulas(tempo, limite, unicode=unicode)


@dataclass
class ConfigDemora:
    """Superfície do vigia; quem chama traduz a própria CLI para isto."""

    accent: Any = None  # Accent da UI, "R;G;B" ou tupla RGB
    largura: int | None = None  # None = terminal (COLUMNS/shutil)
    tty: bool | None = None  # None = stderr.isatty()
    cor: bool | None = None  # None = detectar_cor() (NO_COLOR etc.)
    unicode: bool | None = None  # None = detectar_unicode()
    quiet: bool = False
    json_modo: bool = False
    atalho: bool = False  # texto puro do Atalho: nada de linha aqui
    ativo: bool = True
    escrever: Callable[[str], None] | None = None  # None = stderr
    eventos: Callable[[dict[str, Any]], None] | None = None
    relogio: Callable[[], float] = time.monotonic
    limiar_viva: float = LIMIAR_LINHA_VIVA_S
    limiar_permanente: float = LIMIAR_PERMANENTE_S
    limiar_quiet: float = LIMIAR_QUIET_S
    limiar_conhecida: float = LIMIAR_ESPERA_CONHECIDA_S


@dataclass(frozen=True)
class EventoDemora:
    """Evento estruturado (canal JSON/eventos; nunca vai ao stdout)."""

    tipo: str  # "aviso" | "permanente" | "fechamento" | "resumo"
    operacao: str
    servico: str
    item: str
    motivo: str
    decorrido_s: float
    tentativa: int | None = None
    total_tentativas: int | None = None
    proxima_em_s: float | None = None
    esperas: int = 1

    def como_dict(self) -> dict[str, Any]:
        return {
            "evento": "demora",
            "tipo": self.tipo,
            "operacao": self.operacao,
            "servico": self.servico,
            "item": self.item,
            "motivo": MOTIVOS.get(self.motivo, self.motivo),
            "decorrido_s": round(self.decorrido_s, 1),
            "tentativa": self.tentativa,
            "total_tentativas": self.total_tentativas,
            "proxima_em_s": (round(self.proxima_em_s, 1) if self.proxima_em_s is not None else None),
            "esperas": self.esperas,
        }


@dataclass
class _Registro:
    operacao: str
    servico: str
    item: str
    motivo: str
    inicio: float
    tentativa: int | None = None
    total_tentativas: int | None = None
    espera_ate: float | None = None  # relógio em que a próxima tentativa sai
    espera_total: float = 0.0
    aguardando_usuario: bool = False
    validade_ate: float | None = None
    ultimo_byte: float | None = None
    permanente_em: float | None = None  # permanente única de pipe/log já saiu
    avisou: bool = False
    teve_stall: bool = False  # demora real observada (sem bytes)
    # Etapa do download (capa/letra/áudio): viva desde 0 s.
    imediata: bool = False
    # Registro de fundo (modo do comando/vaga): não rouba a tela
    # de uma etapa nem infla a contagem de esperas do agregado.
    fundo: bool = False
    inicio_fonte: float = 0.0  # quando o provedor corrente começou
    teto_fonte: float = 0.0  # teto da fonte (letra: 15 s) p/ ``6s de 15s``
    timeout_provedor: str = ""
    timeout_teto: float = 0.0
    timeout_ate: float = 0.0


class EsperaDemora:
    """Handle de uma operação vigiada; atualizar/concluir são baratos."""

    def __init__(self, vigia: VigiaDemora, registro: _Registro) -> None:
        self._vigia = vigia
        self._registro = registro
        self._fechada = False

    @property
    def decorrido(self) -> float:
        return max(0.0, self._vigia._agora() - self._registro.inicio)

    def atualizar(
        self,
        *,
        operacao: str | None = None,
        servico: str | None = None,
        item: str | None = None,
        motivo: str | None = None,
        tentativa: int | None = None,
        total_tentativas: int | None = None,
        proxima_em: float | None = None,
        validade: float | None = None,
        teto: float | None = None,
        timeout_provedor: str | None = None,
    ) -> None:
        """Atualiza o que a linha mostra (motivo é código fechado).

        Troca de provedor reinicia o relógio da fonte; se a fonte
        anterior estourou o teto (letra: 15 s), o timeout fica
        nomeado na viva por 3 s (``trocando de provedor``), sem
        linha permanente. ``timeout_provedor`` nomeia direto.
        """
        agora = self._vigia._agora()
        with self._vigia._trava:
            reg = self._registro
            if operacao is not None:
                reg.operacao = _limpo(operacao) or reg.operacao
            if teto is not None:
                reg.teto_fonte = max(0.0, float(teto))
            if timeout_provedor:
                reg.timeout_provedor = _limpo(timeout_provedor, 40)
                reg.timeout_teto = reg.teto_fonte
                reg.timeout_ate = agora + TIMEOUT_VISIVEL_S
                if reg.servico == reg.timeout_provedor:
                    reg.servico = ""
            if servico is not None:
                novo = _limpo(servico, 40)
                if novo and reg.servico and novo != reg.servico:
                    # Fonte anterior estourou o teto: timeout nomeado.
                    if reg.teto_fonte and agora - (reg.inicio_fonte or reg.inicio) >= reg.teto_fonte:
                        reg.timeout_provedor = reg.servico
                        reg.timeout_teto = reg.teto_fonte
                        reg.timeout_ate = agora + TIMEOUT_VISIVEL_S
                    reg.inicio_fonte = agora
                elif novo and not reg.servico:
                    reg.inicio_fonte = agora
                reg.servico = novo
            if item is not None:
                reg.item = _limpo(item)
            if motivo is not None:
                reg.motivo = _motivo_codigo(motivo)
            if tentativa is not None:
                reg.tentativa = max(1, int(tentativa))
            if total_tentativas is not None:
                reg.total_tentativas = max(1, int(total_tentativas))
            if proxima_em is not None:
                reg.espera_total = max(0.0, float(proxima_em))
                reg.espera_ate = self._vigia._agora() + reg.espera_total
            if validade is not None:
                reg.validade_ate = self._vigia._agora() + max(0.0, float(validade))
        self._vigia.tick(forcar=True)

    def registrar_bytes(self) -> None:
        """Bytes fluindo: a barra anda e o postfix some."""
        with self._vigia._trava:
            self._registro.ultimo_byte = self._vigia._agora()

    def postfix(self) -> str:
        return self._vigia._postfix(self._registro)

    def concluir(self, *, falhou: bool = False) -> float:
        """Fecha a espera; devolve o decorrido. Idempotente."""
        if self._fechada:
            return self.decorrido
        self._fechada = True
        return self._vigia._fechar(self._registro, falhou=falhou)

    def __enter__(self) -> EsperaDemora:
        return self

    def __exit__(
        self,
        tipo: type[BaseException] | None,
        valor: BaseException | None,
        _rastro: TracebackType | None,
    ) -> None:
        self.concluir(falhou=tipo is not None)

    async def __aenter__(self) -> EsperaDemora:
        self._vigia._garantir_tarefa()
        return self

    async def __aexit__(
        self,
        tipo: type[BaseException] | None,
        valor: BaseException | None,
        _rastro: TracebackType | None,
    ) -> None:
        self.concluir(falhou=tipo is not None)


class VigiaDemora:
    """Registro de esperas + desenho das linhas (ver docstring do módulo)."""

    def __init__(self, config: ConfigDemora | None = None) -> None:
        self.config = config or ConfigDemora()
        self._trava = threading.Lock()
        self._ativos: dict[int, _Registro] = {}
        self._proximo_id = 0
        # Linhas físicas do bloco transitório: a substituição sobe
        # e apaga cada uma, nunca deixa fantasma em tela estreita.
        self._viva_linhas = 0
        self._ultimo_texto_viva = ""
        self._ultima_viva_em = 0.0
        self._ultimo_permanente_em: float | None = None
        # Barra sequencial dona do stderr (progress_tracker): com
        # ela ativa a viva vai abaixo da barra, não no bloco solto.
        self._barra: Any = None
        self._tarefa: asyncio.Task[None] | None = None
        self._tarefa_loop: asyncio.AbstractEventLoop | None = None
        self._armado_ate = 0.0

    # -- superfície resolvida -------------------------------------------
    def _agora(self) -> float:
        return float(self.config.relogio())

    def _largura(self) -> int:
        if self.config.largura:
            return max(20, int(self.config.largura))
        try:
            return max(20, shutil.get_terminal_size().columns)
        except Exception:
            return 80

    def _tty(self) -> bool:
        """Terminal de verdade p/ linha transitória.

        stderr redirecionado p/ arquivo/pipe desliga a transitória
        (o log acumularia todos os redesenhos). No a-Shell stderr
        não é TTY, mas também não é arquivo regular -- a exceção
        iOS fica, sem o log: era por faltar ela que no iPhone só
        saíam as permanentes repetidas da foto de 2026-12-27.
        """
        if self.config.tty is not None:
            return bool(self.config.tty)
        ios = False
        try:
            from tidal_dl.compatibilidade.plataforma import detectar_dispositivo

            ios = detectar_dispositivo() == "ios"
        except Exception:
            ios = sys.platform == "ios" or bool(os.environ.get("TIDAL_DL_IOS_HOME"))
        try:
            import stat as _stat

            modo = os.fstat(sys.stderr.fileno()).st_mode
            if _stat.S_ISREG(modo):
                return False
            if _stat.S_ISFIFO(modo) and not ios:
                return False
        except Exception:
            pass
        try:
            return bool(sys.stderr.isatty() or sys.stdout.isatty()) or ios
        except Exception:
            return ios

    def _cor(self) -> bool:
        if self.config.cor is not None:
            return bool(self.config.cor)
        return _detectar_cor(self._tty())

    def _unicode(self) -> bool:
        if self.config.unicode is not None:
            return bool(self.config.unicode)
        return _detectar_unicode()

    def _escrever(self, texto: str) -> None:
        if self.config.escrever is not None:
            self.config.escrever(texto)
            return
        with contextlib.suppress(Exception):
            sys.stderr.write(texto)
            sys.stderr.flush()

    def _emitir_evento(self, evento: EventoDemora) -> None:
        # Desligado (TIDAL_DL_DEMORA=off) não emite nem evento: o canal
        # estruturado é a mesma superfície do texto, só muda o formato.
        if self.config.ativo and self.config.eventos is not None:
            with contextlib.suppress(Exception):
                self.config.eventos(evento.como_dict())

    # -- registro ---------------------------------------------------------
    def iniciar(
        self,
        operacao: str,
        *,
        servico: str = "",
        item: str = "",
        motivo: str = "aguardando",
        tentativa: int | None = None,
        total_tentativas: int | None = None,
        espera_conhecida: float | None = None,
        aguardando_usuario: bool = False,
        validade: float | None = None,
        imediata: bool = False,
        fundo: bool = False,
        teto: float = 0.0,
    ) -> EsperaDemora:
        agora = self._agora()
        registro = _Registro(
            operacao=_limpo(operacao) or "aguardando",
            servico=_limpo(servico, 40),
            item=_limpo(item),
            motivo=_motivo_codigo(motivo),
            inicio=agora,
            tentativa=tentativa,
            total_tentativas=total_tentativas,
            aguardando_usuario=bool(aguardando_usuario),
            imediata=bool(imediata),
            fundo=bool(fundo),
            inicio_fonte=agora,
            teto_fonte=max(0.0, float(teto or 0.0)),
        )
        if imediata and _etapa_curta(registro.operacao, registro.servico, registro.motivo)[0] in {
            "Áudio",
            "Vídeo",
        }:
            registro.ultimo_byte = agora  # fluindo até prova de stall
        if espera_conhecida is not None:
            registro.espera_total = max(0.0, float(espera_conhecida))
            registro.espera_ate = agora + registro.espera_total
        if validade is not None:
            registro.validade_ate = agora + max(0.0, float(validade))
        with self._trava:
            self._proximo_id += 1
            self._ativos[self._proximo_id] = registro
        self.tick()
        return EsperaDemora(self, registro)

    def _fechar(self, registro: _Registro, *, falhou: bool) -> float:
        agora = self._agora()
        decorrido = max(0.0, agora - registro.inicio)
        with self._trava:
            for chave, valor in list(self._ativos.items()):
                if valor is registro:
                    del self._ativos[chave]
            restantes = bool(self._ativos)
            if not restantes:
                # Permanente única de pipe/log é do grupo em
                # andamento: grupo novo avisa de novo.
                self._ultimo_permanente_em = None
        # Sem fechamento permanente (``Demora encerrada`` era spam
        # da foto): a viva some ou a próxima etapa já entra nela.
        # Evento estruturado de fechamento só p/ espera longa.
        limiar = self.config.limiar_quiet if self.config.quiet else self.config.limiar_permanente
        fluxo_sem_stall = registro.ultimo_byte is not None and not registro.teve_stall
        if decorrido >= limiar and not registro.aguardando_usuario and not fluxo_sem_stall:
            self._emitir_evento(
                EventoDemora(
                    tipo="fechamento",
                    operacao=registro.operacao,
                    servico=registro.servico,
                    item=registro.item,
                    motivo=registro.motivo,
                    decorrido_s=decorrido,
                    tentativa=registro.tentativa,
                    total_tentativas=registro.total_tentativas,
                )
            )
        if restantes:
            self.tick(agora, forcar=True)
        else:
            self._limpar_viva()
        return decorrido

    # -- desenho ----------------------------------------------------------
    def _sem_resposta(self, registro: _Registro, agora: float) -> bool:
        """Etapa imediata muda há ~18 s (áudio conta do último byte)."""
        if not registro.imediata or registro.motivo not in {"aguardando", "sem_resposta", "rede"}:
            return False
        etapa, _detalhe = _etapa_curta(registro.operacao, registro.servico, registro.motivo)
        if etapa in {"Áudio", "Vídeo"} and registro.ultimo_byte is not None:
            referencia = registro.ultimo_byte
        else:
            referencia = registro.inicio_fonte or registro.inicio
        return agora - referencia >= LIMIAR_SEM_RESPOSTA_S

    def _texto(
        self,
        registro: _Registro,
        agora: float,
        *,
        esperas: int = 1,
        permanente: bool = False,
        limite: int | None = None,
    ) -> str:
        """``Rótulo: provedor · tempo`` sem título/item/índice.

        Etapa imediata leva spinner ASCII (``[|] Letra: ...``);
        espera genérica mantém ``[*]``; permanente de pipe/log
        leva ``[!]``. Paralelo agrega só ``· N esperas`` no fim
        (nunca ``N esperas: ... mais antiga``). A viva não trunca:
        quem quebra pela guia é :func:`_quebrar_viva`; a
        permanente trunca p/ uma linha física em ``_decorar``.
        """
        decorrido = max(0.0, agora - registro.inicio)
        etapa, detalhe = _etapa_curta(registro.operacao, registro.servico, registro.motivo)
        sep = " · " if self._unicode() else " | "
        if agora < registro.timeout_ate and registro.timeout_provedor:
            tempo_timeout = (
                f"{registro.timeout_teto:g}s de {registro.timeout_teto:g}s{sep}"
                if registro.timeout_teto
                else ""
            )
            corpo = f"{registro.timeout_provedor}{sep}{tempo_timeout}trocando de provedor"
            partes = [corpo]
        else:
            extras: list[str] = []
            curto = _MOTIVOS_CURTOS.get(registro.motivo)
            if registro.motivo in {"banco", "trava"} and etapa in {"Biblioteca", "Trava", "Relatório"}:
                curto = None  # a etapa já diz onde travou
            if registro.motivo == "hook" and etapa == "Hook":
                curto = None
            if registro.motivo == "processando" and etapa != "Aguardando":
                curto = None  # Conversão/Lixeira/Verificação já dizem
            if registro.imediata and curto == "sem resposta":
                curto = None  # o ``sem resposta`` de 18 s abaixo nomeia
            if curto and curto != detalhe and curto not in detalhe:
                extras.append(curto)
            if registro.tentativa:
                if registro.total_tentativas:
                    extras.append(f"{registro.tentativa}/{registro.total_tentativas}")
                else:
                    extras.append(f"tentativa {registro.tentativa}")
            if registro.validade_ate is not None:
                tempo = f"válido {_duracao(max(0.0, registro.validade_ate - agora))}"
            elif registro.espera_ate is not None and registro.espera_ate > agora:
                tempo = f"tenta em {_duracao(registro.espera_ate - agora)}"
            elif registro.teto_fonte and registro.imediata:
                da_fonte = int(max(0.0, agora - (registro.inicio_fonte or registro.inicio)))
                tempo = f"{da_fonte}s de {registro.teto_fonte:g}s"
            else:
                tempo = _duracao(decorrido)
            partes = [detalhe, *extras, tempo] if detalhe else [*extras, tempo]
            # Áudio travado entre 5 s e o sem-resposta: nomeia já.
            if (
                etapa in {"Áudio", "Vídeo"}
                and registro.ultimo_byte is not None
                and not extras
                and 5 <= agora - registro.ultimo_byte < LIMIAR_SEM_RESPOSTA_S
            ):
                partes.append(f"sem dados há {int(agora - registro.ultimo_byte)}s")
            if self._sem_resposta(registro, agora):
                partes.append("sem resposta")
        if esperas > 1:
            partes.append(f"{esperas} esperas")
        if permanente:
            marcador = "[!]"
        elif registro.imediata:
            marcador = f"[{_spinner(agora)}]"
        else:
            marcador = "[*]"
        if limite is not None:
            # Linha única curta (formatar_espera): extras caem
            # inteiros, etapa/provedor/tempo sobrevivem.
            detalhe_curto = partes[0] if partes else ""
            resto = partes[1:]
            tempo_curto = resto[-1] if resto else ""
            extras_curtos = resto[:-1] if resto else []
            curta = _montar_curta(
                f"{marcador} {etapa}",
                detalhe_curto,
                extras_curtos,
                tempo_curto,
                limite,
                unicode=self._unicode(),
            )
            return curta
        return f"{marcador} {etapa}: {sep.join(partes)}"

    def _decorar(self, texto: str, *, permanente: bool) -> str:
        if not self._unicode():
            texto = _sem_acento(texto)
        # Rótulo antes de ':' em accent, resto na cor padrão (regra
        # das telas), na viva e na permanente igual.
        if ": " in texto:
            cabeca, resto = texto.split(": ", 1)
            rotulo = f"{cabeca}: "
        else:
            rotulo, resto = texto, ""
        if permanente:
            # Pipe/log: uma linha física, sem última coluna,
            # truncando segmentos inteiros e preservando o tempo.
            limite = max(1, self._largura() - 1)
            if _largura_celulas(rotulo) > limite - 8:
                rotulo = _cortar_celulas(rotulo, max(4, limite - 8), unicode=self._unicode())
            resto = _truncar_celulas(
                resto, max(1, limite - _largura_celulas(rotulo)), unicode=self._unicode()
            )
        if self._cor() and self._tty():
            escape = _escape_accent(self.config.accent)
            if escape:
                return f"{escape}{rotulo}{_RESET}{resto}"
        return f"{rotulo}{resto}"

    def _apagar_bloco(self) -> bool:
        """Apaga TODAS as linhas físicas da viva; cursor na 1ª."""
        quantidade, self._viva_linhas = self._viva_linhas, 0
        self._ultimo_texto_viva = ""
        if quantidade <= 0:
            return False
        partes = ["\r\033[K"]
        for _ in range(quantidade - 1):
            partes.append("\033[A\r\033[K")
        self._escrever("".join(partes))
        return True

    def _limpar_viva(self) -> None:
        if self.config.json_modo:
            self._viva_linhas = 0
            return
        if self._barra is not None:
            # Viva mora abaixo da barra: quem apaga é a barra.
            with contextlib.suppress(Exception):
                self._barra.definir_etapa("")
            self._ultimo_texto_viva = ""
            return
        if self._tty():
            self._apagar_bloco()
        else:
            self._viva_linhas = 0
            self._ultimo_texto_viva = ""
        # Redesenho imediato no próximo tick/repor: quem limpa p/
        # imprimir permanente não deixa a espera muda.
        self._ultima_viva_em = 0.0

    def limpar_linha_viva(self) -> None:
        """Limpa a viva antes de uma linha permanente.

        Sem isto, o print permanente (stdout) cola no fim da viva
        (stderr, sem ``\n``) e confirma as duas na mesma linha
        física. A espera continua registrada e volta embaixo da
        permanente (:meth:`repor_linha_viva`).
        """
        self._limpar_viva()

    def repor_linha_viva(self) -> None:
        """Permanente saiu: a viva da etapa em curso volta embaixo."""
        self.tick(forcar=True)

    def definir_barra(self, barra: Any) -> None:
        """Barra sequencial dona do stderr (ou None ao fechar).

        Com barra ativa a viva desenha abaixo dela; ao fechar, o
        bloco solto volta e a etapa ainda ativa redesenha já.
        """
        anterior = self._barra
        self._barra = barra
        if barra is not None and self._viva_linhas:
            self._apagar_bloco()
        if anterior is not None and barra is None:
            self._ultimo_texto_viva = ""
            self.tick(forcar=True)

    def registrar_bytes_etapa(self) -> None:
        """Bytes do áudio fluindo (barra/progresso): sem stall falso."""
        agora = self._agora()
        with self._trava:
            for registro in self._ativos.values():
                if registro.imediata and registro.ultimo_byte is not None:
                    registro.ultimo_byte = agora

    def _linha_permanente(
        self,
        registro: _Registro,
        agora: float,
        *,
        esperas: int = 1,
    ) -> None:
        """Permanente única de pipe/log (terminal nunca recebe)."""
        registro.avisou = True
        self._emitir_evento(
            EventoDemora(
                tipo="permanente",
                operacao=registro.operacao,
                servico=registro.servico,
                item=registro.item,
                motivo=registro.motivo,
                decorrido_s=max(0.0, agora - registro.inicio),
                tentativa=registro.tentativa,
                total_tentativas=registro.total_tentativas,
                proxima_em_s=(max(0.0, registro.espera_ate - agora) if registro.espera_ate else None),
                esperas=esperas,
            )
        )
        if self.config.json_modo or self.config.atalho or not self.config.ativo:
            return
        texto = self._texto(registro, agora, esperas=esperas, permanente=True)
        self._escrever(self._decorar(texto, permanente=True) + "\n")

    def _postfix(self, registro: _Registro) -> str:
        if registro.ultimo_byte is None:
            return ""
        sem = self._agora() - registro.ultimo_byte
        if sem < self.config.limiar_viva:
            return ""
        sep = " · " if self._unicode() else " | "
        texto = f"sem dados{sep}{_duracao(sem)}"
        return texto if self._unicode() else _sem_acento(texto)

    # -- vigia ------------------------------------------------------------
    def _devidos(self, ativos: list[_Registro], instante: float) -> list[_Registro]:
        """Esperas que mandam na viva, já em ordem de prioridade.

        Timeout trocando de provedor, depois etapa sem resposta,
        depois letra/capa mais antiga, espera genérica, áudio
        travado; áudio fluindo só se nada espera. Fundo (modo do
        comando/vaga) e heartbeat sem validade nunca disputam.
        """
        devidos: list[_Registro] = []
        for registro in ativos:
            if registro.fundo:
                continue
            if registro.aguardando_usuario and registro.validade_ate is None:
                continue  # heartbeat é só do Atalho
            decorrido = instante - registro.inicio
            conhecida = (
                registro.espera_total >= self.config.limiar_conhecida
                and registro.espera_ate is not None
                and instante < registro.espera_ate
            )
            if registro.imediata or conhecida or decorrido >= self.config.limiar_viva:
                devidos.append(registro)
        # Bytes fluindo fora da etapa imediata não é demora: a
        # árvore/barra já é o progresso. Só stall ganha viva.
        devidos = [
            r
            for r in devidos
            if r.imediata or r.ultimo_byte is None or instante - r.ultimo_byte >= self.config.limiar_viva
        ]
        for registro in devidos:
            if (
                registro.ultimo_byte is not None
                and instante - registro.ultimo_byte >= self.config.limiar_viva
            ):
                registro.teve_stall = True
        # ``processando`` genérico (executor/modo) só fala se nada
        # nomeado espera: com etapa/biblioteca em curso ele é
        # fundo e não infla a contagem de esperas.
        nomeados = [
            r
            for r in devidos
            if not (
                r.motivo == "processando" and _etapa_curta(r.operacao, r.servico, r.motivo)[0] == "Aguardando"
            )
        ]
        if nomeados:
            devidos = nomeados

        def prioridade(registro: _Registro) -> tuple:
            etapa, _d = _etapa_curta(registro.operacao, registro.servico, registro.motivo)
            fluindo = (
                etapa in {"Áudio", "Vídeo"}
                and registro.ultimo_byte is not None
                and instante - registro.ultimo_byte < self.config.limiar_viva
            )
            ordem_etapa = {"Letra": 0, "Capa": 0, "Gênero": 1, "Áudio": 3, "Vídeo": 3}.get(etapa, 2)
            return (
                instante >= registro.timeout_ate or not registro.timeout_provedor,
                not self._sem_resposta(registro, instante),
                fluindo,
                ordem_etapa,
                registro.inicio,
            )

        devidos.sort(key=prioridade)
        return devidos

    def tick(self, agora: float | None = None, *, forcar: bool = False) -> None:
        """Redesenha o que venceu; barato e seguro de chamar sempre."""
        if not self.config.ativo or self.config.atalho:
            return
        instante = self._agora() if agora is None else float(agora)
        with self._trava:
            ativos = list(self._ativos.values())
        if not ativos:
            self._limpar_viva()
            return
        devidos = self._devidos(ativos, instante)
        # Pipe/log (sem terminal): uma permanente curta única aos
        # 30 s (60 no quiet) por grupo, sem repetição/fechamento.
        # No terminal a viva é o aviso -- permanente nunca.
        if not self._tty() and not self.config.json_modo:
            limiar = self.config.limiar_quiet if self.config.quiet else self.config.limiar_permanente
            atrasados = [
                r
                for r in devidos
                if not r.aguardando_usuario
                and instante - r.inicio >= limiar
                and not (r.ultimo_byte is not None and instante - r.ultimo_byte < self.config.limiar_viva)
            ]
            if atrasados and self._ultimo_permanente_em is None:
                self._ultimo_permanente_em = instante
                for registro in atrasados:
                    registro.permanente_em = instante
                self._linha_permanente(atrasados[0], instante, esperas=len(atrasados))
            return
        if self.config.quiet:
            return  # quiet: nenhuma viva (só a permanente de pipe/log)
        if not devidos:
            self._limpar_viva()
            return
        principal = devidos[0]
        # Contagem: esperas reais disputando (áudio fluindo da
        # mesma faixa não infla; fundo já ficou fora).
        contaveis = [
            r
            for r in devidos
            if not (
                _etapa_curta(r.operacao, r.servico, r.motivo)[0] in {"Áudio", "Vídeo"}
                and r.ultimo_byte is not None
                and instante - r.ultimo_byte < self.config.limiar_viva
                and r is not principal
            )
        ]
        esperas = max(1, len(contaveis))
        if self.config.json_modo:
            # Evento só no canal de eventos, no máximo 1x/s, e só
            # em demora real (>= limiar genérico ou timeout).
            if instante - self._ultima_viva_em >= 1.0 and (
                instante - principal.inicio >= self.config.limiar_viva or instante < principal.timeout_ate
            ):
                self._ultima_viva_em = instante
                self._emitir_evento(
                    EventoDemora(
                        tipo="aviso",
                        operacao=principal.operacao,
                        servico=principal.servico,
                        item=principal.item,
                        motivo=principal.motivo,
                        decorrido_s=max(0.0, instante - principal.inicio),
                        tentativa=principal.tentativa,
                        total_tentativas=principal.total_tentativas,
                        proxima_em_s=(
                            max(0.0, principal.espera_ate - instante)
                            if principal.espera_ate is not None
                            else None
                        ),
                        esperas=esperas,
                    )
                )
            return
        if not forcar and instante - self._ultima_viva_em < 0.45 and self._ultimo_texto_viva:
            return  # spinner/tempo redesenham 2x/s, sem flicker
        texto = self._decorar(self._texto(principal, instante, esperas=esperas), permanente=False)
        for registro in devidos:
            registro.avisou = True
        if texto == self._ultimo_texto_viva and not forcar:
            return
        self._ultima_viva_em = instante
        self._ultimo_texto_viva = texto
        if self._barra is not None:
            # Sequencial: viva abaixo da barra própria, sem postfix.
            with contextlib.suppress(Exception):
                self._barra.definir_etapa(texto)
            return
        linhas = _quebrar_viva(texto, self._largura(), unicode=self._unicode())
        # Apagar+escrever numa escrita só (flush único): o cursor
        # termina na 1ª linha limpa e o bloco novo entra nela.
        quantidade = self._viva_linhas
        apagar = "\r\033[K" + "\033[A\r\033[K" * max(0, quantidade - 1)
        self._escrever(apagar + "\r\n".join(linhas))
        self._viva_linhas = len(linhas)
        self._ultimo_texto_viva = texto

    def _garantir_tarefa(self) -> None:
        """Uma tarefa do laço principal (sem thread nova) enquanto há espera."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        # Carência: quem arma (executor) registra a espera no worker
        # um instante depois; sem ela a tarefa via zero ativos e morria.
        self._armado_ate = time.monotonic() + 5.0
        if self._tarefa is not None and not self._tarefa.done() and self._tarefa_loop is loop:
            return
        self._tarefa_loop = loop
        self._tarefa = loop.create_task(self._vigiar_loop())

    async def _vigiar_loop(self) -> None:
        try:
            while True:
                with self._trava:
                    tem = bool(self._ativos)
                if not tem and time.monotonic() >= self._armado_ate:
                    return
                self.tick()
                await asyncio.sleep(0.5)  # spinner/tempo da viva: 2 quadros/s
        except asyncio.CancelledError:
            return
        finally:
            if self._tarefa is asyncio.current_task():
                self._tarefa = None

    # -- esperas conhecidas -------------------------------------------------
    def dormir_sync(self, segundos: float, espera: EsperaDemora | None = None) -> None:
        """Dorme em fatias <= 0,5 s tickando (cooldown/retry/pausa síncronos)."""
        restante = max(0.0, float(segundos))
        if espera is not None:
            espera.atualizar(proxima_em=restante)
        while restante > 0:
            fatia = min(0.5, restante)
            time.sleep(fatia)
            restante -= fatia
            self.tick()

    async def dormir_async(self, segundos: float, espera: EsperaDemora | None = None) -> None:
        restante = max(0.0, float(segundos))
        if espera is not None:
            espera.atualizar(proxima_em=restante)
        self._garantir_tarefa()
        while restante > 0:
            fatia = min(0.5, restante)
            await asyncio.sleep(fatia)
            restante -= fatia
            self.tick()

    # -- resumo -------------------------------------------------------------
    def resumo(self) -> list[str]:
        """Sem resumo de esperas: ``Espera longa`` era spam permanente.

        A viva atualizando já nomeou etapa/provedor/tempo durante
        a espera; o resumo do programa é o da árvore. Mantido
        vazio p/ chamadores antigos não quebrarem.
        """
        return []

    def emitir_resumo(self) -> list[str]:
        self._limpar_viva()
        return []

    @contextlib.contextmanager
    def vigiar(self, operacao: str, **kwargs: Any) -> Iterator[EsperaDemora]:
        espera = self.iniciar(operacao, **kwargs)
        try:
            yield espera
        except BaseException:
            espera.concluir(falhou=True)
            raise
        else:
            espera.concluir()

    @contextlib.asynccontextmanager
    async def vigiar_async(self, operacao: str, **kwargs: Any):
        espera = self.iniciar(operacao, **kwargs)
        self._garantir_tarefa()
        try:
            yield espera
        except BaseException:
            espera.concluir(falhou=True)
            raise
        else:
            espera.concluir()


# ---------------------------------------------------------------------------
# Vigia padrão do processo (o que o núcleo instrumenta por dentro)
# ---------------------------------------------------------------------------

_PADRAO: VigiaDemora | None = None
_TRAVA_PADRAO = threading.Lock()


def _config_do_ambiente() -> ConfigDemora:
    modo = (os.environ.get("TIDAL_DL_DEMORA") or os.environ.get("ULTRA_CORE_DEMORA", "")).strip().lower()
    return ConfigDemora(
        ativo=modo not in {"off", "0", "nao", "não", "false"},
        quiet=modo == "quiet",
        json_modo=modo == "json",
    )


def vigia_padrao() -> VigiaDemora:
    global _PADRAO
    with _TRAVA_PADRAO:
        if _PADRAO is None:
            _PADRAO = VigiaDemora(_config_do_ambiente())
        return _PADRAO


def _configurar_local(**kwargs: Any) -> VigiaDemora:
    """Configura a superfície do vigia padrão (uma vez, no boot).

    Aceita os campos de :class:`ConfigDemora`: ``accent``, ``largura``,
    ``tty``, ``cor``, ``unicode``, ``quiet``, ``json_modo``, ``atalho``,
    ``ativo``, ``escrever``, ``eventos``. Devolve o vigia.
    """
    vigia = vigia_padrao()
    for chave, valor in kwargs.items():
        if not hasattr(vigia.config, chave):
            raise TypeError(f"configuração de demora desconhecida: {chave}")
        setattr(vigia.config, chave, valor)
    return vigia


def _reiniciar_local() -> None:
    global _PADRAO
    with _TRAVA_PADRAO:
        _PADRAO = None


def vigiar(operacao: str, **kwargs: Any):
    """Contexto síncrono no vigia padrão: ``with vigiar(...) as espera:``."""
    return vigia_padrao().vigiar(operacao, **kwargs)


def vigiar_async(operacao: str, **kwargs: Any):
    """Contexto assíncrono no vigia padrão (tarefa no laço principal)."""
    return vigia_padrao().vigiar_async(operacao, **kwargs)


def dormir_sync(segundos: float, espera: EsperaDemora | None = None) -> None:
    vigia_padrao().dormir_sync(segundos, espera)


async def dormir_async(segundos: float, espera: EsperaDemora | None = None) -> None:
    await vigia_padrao().dormir_async(segundos, espera)


def postfix_sem_dados(ultimo_byte_em: float | None, *, agora: float | None = None) -> str:
    """Postfix da barra sem bytes há >= 5 s (``sem dados · Xs``) ou ``""``."""
    if ultimo_byte_em is None:
        return ""
    config = vigia_padrao().config
    if not config.ativo or config.atalho or config.json_modo:
        return ""  # desligado/Atalho/JSON: barra sem aviso de demora
    instante = time.monotonic() if agora is None else float(agora)
    sem = instante - float(ultimo_byte_em)
    limiar = config.limiar_quiet if config.quiet else LIMIAR_LINHA_VIVA_S
    if sem < limiar:
        return ""
    return f"sem dados · {_duracao(sem)}"


def formatar_espera(
    operacao: str,
    *,
    servico: str = "",
    item: str = "",
    motivo: str = "aguardando",
    decorrido: float = 0.0,
    tentativa: int | None = None,
    total_tentativas: int | None = None,
    proxima_em: float | None = None,
    largura: int = 80,
    unicode: bool = True,
) -> str:
    """Linha de espera curta e pura (sem ANSI), p/ adaptadores/testes.

    Mesmo formato da linha viva (``[*] Capa: Apple · 5s``), sem o
    ``item`` (título já visível na largada) e sem ocupar a última
    coluna: truncamento por células contando o prefixo.
    """
    vigia = VigiaDemora(ConfigDemora(largura=largura, tty=False, cor=False, unicode=unicode))
    registro = _Registro(
        operacao=_limpo(operacao) or "aguardando",
        servico=_limpo(servico, 40),
        item=_limpo(item),
        motivo=_motivo_codigo(motivo),
        inicio=0.0,
        tentativa=tentativa,
        total_tentativas=total_tentativas,
    )
    if proxima_em is not None:
        registro.espera_ate = float(decorrido) + float(proxima_em)
    texto = vigia._texto(registro, float(decorrido), limite=max(1, largura - 1))
    if not unicode:
        texto = _sem_acento(texto)
    return texto


def tela_espera_atalho(
    servico: str = "",
    *,
    decorrido: float = 0.0,
    proxima_em: float | None = None,
    tentativa: int = 0,
    total_tentativas: int = 0,
) -> str:
    """Heartbeat do Atalho: texto puro, <= 32 caracteres, sem ANSI/JSON."""
    # Texto puro de no máximo 32 caracteres, como as telas do Atalho
    # (o ultra_core.atalho publicado não mostra ``tenta N/M``).
    if proxima_em is not None and proxima_em > 0:
        if tentativa:
            total = f"/{total_tentativas}" if total_tentativas else ""
            nome = _limpo(servico, 12) or "Tidal"
            texto = f"{nome} lento · tenta {tentativa}{total} · {_duracao(proxima_em)}"
        else:
            texto = f"Aguardando {_duracao(proxima_em)}"
    elif tentativa:
        total = f"/{total_tentativas}" if total_tentativas else ""
        nome = _limpo(servico, 18) or "Tidal"
        texto = f"{nome}: tentativa {tentativa}{total}"
    else:
        nome = _limpo(servico, 24) or "Tidal"
        texto = f"{nome}: aguardando"
        if decorrido >= LIMIAR_LINHA_VIVA_S:
            texto = f"{nome}: há {_duracao(decorrido)}"
    return texto[:32]


def limpar_linha_viva() -> None:
    """Limpa a linha viva do vigia padrão (antes de linha permanente)."""
    vigia_padrao().limpar_linha_viva()


def repor_linha_viva() -> None:
    """Repõe a viva embaixo da permanente se a etapa continua."""
    vigia_padrao().repor_linha_viva()


def definir_barra_sequencial(barra: Any) -> None:
    """Barra sequencial dona do stderr; viva vai abaixo dela."""
    vigia_padrao().definir_barra(barra)


def registrar_bytes_etapa() -> None:
    """Bytes do áudio fluindo: a viva não inventa stall."""
    vigia_padrao().registrar_bytes_etapa()


def resumo_esperas() -> list[str]:
    """Sem resumo de esperas (spam permanente eliminado); sempre []."""
    return vigia_padrao().resumo()


# ---------------------------------------------------------------------------
# Ponte: vigia local é a superfície; o do núcleo fica silenciado
# ---------------------------------------------------------------------------
# Ver o docstring do módulo: o ultra_core.demora publicado ainda não
# tem as linhas concisas nem as correções da cópia local.
# ``USANDO_NUCLEO`` continua dizendo se a API delegada está em uso
# (hoje não); o núcleo presente é só silenciado, p/ a instrumentação
# interna dele não emitir em paralelo.

try:
    import importlib as _importlib

    _nucleo_demora: Any = _importlib.import_module("ultra_core.demora")
    if not hasattr(_nucleo_demora, "configurar_demora"):
        _nucleo_demora = None
except ImportError:  # núcleo anterior ao 0.10, sem demora
    _nucleo_demora = None

USANDO_NUCLEO = False


def _silenciar_nucleo() -> None:
    if _nucleo_demora is not None:
        with contextlib.suppress(Exception):
            _nucleo_demora.configurar_demora(ativo=False)


def configurar_demora(**kwargs: Any) -> VigiaDemora:
    """Configura o vigia local e silencia o do núcleo (ver acima)."""
    vigia = _configurar_local(**kwargs)
    _silenciar_nucleo()
    return vigia


def reiniciar_demora_para_testes() -> None:
    """Zera o vigia local e o do núcleo (isolamento entre testes)."""
    _reiniciar_local()
    if _nucleo_demora is not None:
        with contextlib.suppress(Exception):
            _nucleo_demora.reiniciar_demora_para_testes()
    _silenciar_nucleo()


_silenciar_nucleo()
