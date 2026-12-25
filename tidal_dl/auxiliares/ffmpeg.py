"""Descoberta, sonda e execução seguras do ffmpeg (helper local).

O pin publicado do ultra-core (``>=0.9.1,<0.10`` neste repositório;
``>=0.10,<0.11`` na linha seguinte) não traz API de ffmpeg, então a
regra mora aqui, autossuficiente e testada, sem depender do núcleo.
Se um ultra-core futuro trouxer ``ultra_core.ffmpeg``, o import é
tentado (``nucleo_tem_ffmpeg``) mas nada é delegado às cegas: a
delegação só entra quando a API existir e estiver provada, como nas
outras pontes do projeto.

Regras de descoberta (estilo yt-dlp, endurecidas):

* ``ffmpeg_location`` explícito (config/flag/``TIDAL_DL_FFMPEG_LOCATION``)
  pode ser a pasta que contém o binário ou o arquivo do binário, com
  expansão de ``~``, ``%VAR%`` e ``$VAR``/``${VAR}``. Explícito que não
  existe (ou pasta sem ffmpeg) é indisponível com motivo -- nunca cai
  em silêncio para outro ffmpeg do PATH.
* Sem explícito: ``PATH`` e depois ``$APPDIR/bin`` (a-Shell). Entrada
  vazia, ``.`` ou relativa do PATH é ignorada: no Windows ela viraria
  a pasta atual implícita (binário plantado no cwd executando sem o
  usuário pedir) e ``shutil.which`` tinha o mesmo furo pelo fallback.
* Windows: extensões seguras do PATHEXT (``.exe``/``.com``/``.bat``/
  ``.cmd``; ``.ps1`` nunca), ``.exe`` preferido ao batch na mesma
  pasta, e ``.bat``/``.cmd`` executado via ``cmd.exe /d /s /c`` (o
  ``CreateProcess`` não roda batch direto). POSIX: só arquivo com
  permissão de execução.
* ``ffprobe`` é procurado ao lado do ffmpeg, na pasta explícita, no
  PATH e em ``$APPDIR/bin``, nessa ordem.
* a-Shell: ``~/Documents/bin/ffmpeg.wasm`` (ou ``~/Library/bin``) tem
  prioridade no terminal, mas o Python não executa ``.wasm`` -- quem
  interpreta é o shell do a-Shell. Com nativo presente, o nativo é o
  usado e o aviso explica a divergência terminal × programa; só com
  o wasm, o ffmpeg é indisponível com esse motivo, nunca "não
  encontrado" genérico nem áudio corrompido.

Execução: argv sempre em lista, ``-nostdin`` inserido no ffmpeg e
stdin em ``DEVNULL``, stderr capturado com teto (início + fim, sem
estourar memória nem travar o pipe), timeout e cancelamento matando
o filho (``terminate`` -> prazo curto -> ``kill``). Feature ausente
na build (muxer/demuxer/filtro/decoder/encoder) é indisponível com
motivo -- pela sonda prévia ou pela classificação do stderr -- e
nunca vira "áudio corrompido".
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Optional

from tidal_dl.auxiliares.executores import rodar, thread_isolada
from tidal_dl.compatibilidade.plataforma import eh_windows, expandir_caminho

try:  # núcleo futuro pode trazer a API; hoje o publicado não traz
    import importlib as _importlib

    _nucleo_ffmpeg: Any = _importlib.import_module("ultra_core.ffmpeg")
except Exception:  # ImportError no publicado; qualquer falha degrada
    _nucleo_ffmpeg = None


def nucleo_tem_ffmpeg() -> bool:
    """O ultra-core instalado já traz ``ultra_core.ffmpeg``?"""
    return _nucleo_ffmpeg is not None


ENV_LOCALIZACAO = "TIDAL_DL_FFMPEG_LOCATION"
LIMITE_STDERR_PADRAO = 64 * 1024
_PRAZO_ENCERRAR_PADRAO = 3.0
_EXTENSOES_SEGURAS = (".exe", ".com", ".bat", ".cmd")
_EXTENSOES_RECUSADAS = (".wasm", ".ps1")


# ---------------------------------------------------------------------------
# Resultado da descoberta
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class InfoFFmpeg:
    """Onde o ffmpeg (e o ffprobe) foi achado -- ou por que não foi."""

    caminho: Optional[str] = None
    ffprobe: Optional[str] = None
    origem: str = ""  # explicito | ambiente | PATH | APPDIR
    motivo: str = ""  # preenchido quando caminho é None
    wasm: Optional[str] = None  # ffmpeg.wasm do a-Shell, se existir
    aviso_wasm: str = ""

    @property
    def disponivel(self) -> bool:
        return self.caminho is not None

    def motivo_indisponivel(self) -> str:
        """Motivo legível da indisponibilidade ('' se disponível)."""
        if self.caminho is not None:
            return ""
        return self.motivo or "ffmpeg não encontrado"


def _casa(env: Mapping[str, str], casa: Optional[str]) -> str:
    if casa is not None:
        return casa
    return env.get("HOME") or env.get("USERPROFILE") or os.path.expanduser("~")


def _absoluto(texto: str) -> bool:
    """Absoluto POSIX ou Windows (unidade/UNC), mesmo em simulação."""
    return (
        texto.startswith(("/", "\\"))
        or re.match(r"^[A-Za-z]:[\\/]", texto) is not None
        or os.path.isabs(texto)
    )


def _extensoes_windows(env: Mapping[str, str]) -> tuple[str, ...]:
    """Extensões seguras, ``.exe`` primeiro; PATHEXT só reordena o resto.

    ``.ps1`` e qualquer extensão fora da lista segura nunca entram,
    mesmo vindas do PATHEXT do ambiente.
    """
    pathext = [parte.strip().lower() for parte in env.get("PATHEXT", "").split(";") if parte.strip()]
    pathext = [ext if ext.startswith(".") else f".{ext}" for ext in pathext]
    seguras = [ext for ext in pathext if ext in _EXTENSOES_SEGURAS]
    # .exe/.com (nativo) antes de batch mesmo se o PATHEXT listar o
    # batch primeiro; entre batchs vale a ordem do PATHEXT, e o que
    # ele não lista continua achável pelo caminho completo, só depois.
    ordenadas = [ext for ext in (".exe", ".com") if ext in seguras or not seguras]
    ordenadas += [ext for ext in seguras if ext not in ordenadas]
    ordenadas += [ext for ext in _EXTENSOES_SEGURAS if ext not in ordenadas]
    return tuple(ordenadas)


def _candidatos_na_pasta(pasta: str, nome: str, *, env: Mapping[str, str], windows: bool) -> list[str]:
    if windows:
        candidatos = []
        for ext in _extensoes_windows(env):
            for base in dict.fromkeys((nome, nome.upper())):
                for variante in dict.fromkeys((ext, ext.upper())):
                    candidatos.append(os.path.join(pasta, base + variante))
        return candidatos
    return [os.path.join(pasta, nome)]


def _executavel(caminho: str, *, windows: bool) -> bool:
    if not os.path.isfile(caminho):
        return False
    if windows:
        return os.path.splitext(caminho)[1].lower() in _EXTENSOES_SEGURAS
    return os.access(caminho, os.X_OK)


def _procurar_na_pasta(pasta: str, nome: str, *, env: Mapping[str, str], windows: bool) -> Optional[str]:
    for candidato in _candidatos_na_pasta(pasta, nome, env=env, windows=windows):
        if _executavel(candidato, windows=windows):
            return candidato
    return None


def _pastas_do_path(env: Mapping[str, str], *, windows: bool, casa: str) -> list[str]:
    """Entradas absolutas do PATH, expandidas e deduplicadas.

    Vazia, ``.`` e relativa saem: são a pasta atual implícita (no
    Windows, o cwd entra na busca do ``CreateProcess``/``which`` e um
    ``ffmpeg.exe`` plantado na pasta de download rodaria sem pedido).
    """
    separador = ";" if windows else os.pathsep
    pastas: list[str] = []
    for entrada in env.get("PATH", "").split(separador):
        bruto = entrada.strip().strip('"')
        if not bruto:
            continue
        expandida = expandir_caminho(bruto, env=env, casa=casa)
        if not _absoluto(expandida):
            continue
        if expandida not in pastas:
            pastas.append(expandida)
    return pastas


def _pasta_appdir(env: Mapping[str, str], *, casa: str) -> Optional[str]:
    appdir = env.get("APPDIR", "").strip()
    if not appdir:
        return None
    pasta = os.path.join(expandir_caminho(appdir, env=env, casa=casa), "bin")
    return pasta if _absoluto(pasta) else None


def descobrir_binario_seguro(
    nome: str,
    *,
    env: Optional[Mapping[str, str]] = None,
    windows: Optional[bool] = None,
    casa: Optional[str] = None,
) -> Optional[str]:
    """Binário no PATH seguro e em ``$APPDIR/bin``, ou ``None``.

    Mesma regra do ffmpeg para os outros opcionais (``fpcalc``): sem
    cwd implícito, sem ``shutil.which``, PATHEXT filtrado no Windows.
    """
    ambiente: Mapping[str, str] = os.environ if env is None else env
    win = eh_windows() if windows is None else windows
    lar = _casa(ambiente, casa)
    for pasta in _pastas_do_path(ambiente, windows=win, casa=lar):
        achado = _procurar_na_pasta(pasta, nome, env=ambiente, windows=win)
        if achado:
            return achado
    appdir = _pasta_appdir(ambiente, casa=lar)
    if appdir:
        return _procurar_na_pasta(appdir, nome, env=ambiente, windows=win)
    return None


def _achar_wasm(env: Mapping[str, str], *, windows: bool, casa: str) -> Optional[str]:
    """``ffmpeg.wasm`` do a-Shell (Documents/bin, Library/bin ou PATH)."""
    candidatos = [
        os.path.join(casa, "Documents", "bin", "ffmpeg.wasm"),
        os.path.join(casa, "Library", "bin", "ffmpeg.wasm"),
    ]
    candidatos += [
        os.path.join(pasta, "ffmpeg.wasm") for pasta in _pastas_do_path(env, windows=windows, casa=casa)
    ]
    for candidato in candidatos:
        if os.path.isfile(candidato):
            return candidato
    return None


def _aviso_wasm(wasm: Optional[str], caminho: Optional[str]) -> str:
    if not wasm:
        return ""
    if caminho:
        return (
            f"ffmpeg.wasm em {wasm} tem prioridade no terminal do a-Shell, "
            f"mas o Python não executa .wasm; usando o ffmpeg nativo "
            f"({caminho}). Remova ou renomeie o .wasm para o terminal e "
            "o programa usarem o mesmo ffmpeg."
        )
    return (
        f"só há o ffmpeg.wasm em {wasm}: ele roda no terminal do "
        "a-Shell, mas o Python não executa .wasm, então o programa não "
        "consegue usá-lo. Remova o .wasm para valer o ffmpeg nativo do "
        "a-Shell ($APPDIR/bin), se a sua versão tiver um, ou aponte "
        "ffmpeg_location para um binário nativo."
    )


_cache_descoberta: dict[tuple, InfoFFmpeg] = {}


def limpar_caches() -> None:
    """Esquece descoberta e sonda cacheadas (testes/troca de binário)."""
    _cache_descoberta.clear()
    _cache_sonda.clear()


def descobrir_ffmpeg(
    localizacao: str = "",
    *,
    env: Optional[Mapping[str, str]] = None,
    windows: Optional[bool] = None,
    casa: Optional[str] = None,
    usar_cache: bool = True,
) -> InfoFFmpeg:
    """Descobre ffmpeg/ffprobe sem executar nada (sonda é separada).

    ``localizacao`` é o ``ffmpeg_location`` (pasta ou arquivo, com
    expansão); vazio cai para ``TIDAL_DL_FFMPEG_LOCATION`` e depois
    PATH seguro + ``$APPDIR/bin``. Nunca levanta: indisponível volta
    com ``motivo`` legível.
    """
    ambiente: Mapping[str, str] = os.environ if env is None else env
    win = eh_windows() if windows is None else windows
    lar = _casa(ambiente, casa)
    explicito = str(localizacao or "").strip()
    origem_explicito = "explicito"
    if not explicito:
        explicito = str(ambiente.get(ENV_LOCALIZACAO, "") or "").strip()
        origem_explicito = "ambiente"
    chave = (
        explicito,
        ambiente.get("PATH", ""),
        ambiente.get("APPDIR", ""),
        ambiente.get("PATHEXT", ""),
        lar,
        win,
    )
    if usar_cache and chave in _cache_descoberta:
        return _cache_descoberta[chave]
    wasm = _achar_wasm(ambiente, windows=win, casa=lar)
    info = _descobrir(
        explicito,
        origem_explicito=origem_explicito,
        env=ambiente,
        windows=win,
        casa=lar,
        wasm=wasm,
    )
    if usar_cache:
        _cache_descoberta[chave] = info
    return info


def _descobrir(
    explicito: str,
    *,
    origem_explicito: str,
    env: Mapping[str, str],
    windows: bool,
    casa: str,
    wasm: Optional[str],
) -> InfoFFmpeg:
    def _com_wasm(info: InfoFFmpeg) -> InfoFFmpeg:
        aviso = _aviso_wasm(wasm, info.caminho)
        motivo = info.motivo
        if info.caminho is None and wasm and aviso not in motivo:
            motivo = f"{motivo} {aviso}".strip()
        return InfoFFmpeg(
            caminho=info.caminho,
            ffprobe=info.ffprobe,
            origem=info.origem,
            motivo=motivo,
            wasm=wasm,
            aviso_wasm=aviso,
        )

    if explicito:
        return _com_wasm(
            _descobrir_explicito(explicito, origem=origem_explicito, env=env, windows=windows, casa=casa)
        )
    for pasta in _pastas_do_path(env, windows=windows, casa=casa):
        achado = _procurar_na_pasta(pasta, "ffmpeg", env=env, windows=windows)
        if achado:
            return _com_wasm(
                InfoFFmpeg(
                    caminho=achado,
                    ffprobe=_achar_ffprobe(achado, env=env, windows=windows, casa=casa),
                    origem="PATH",
                )
            )
    appdir = _pasta_appdir(env, casa=casa)
    if appdir:
        achado = _procurar_na_pasta(appdir, "ffmpeg", env=env, windows=windows)
        if achado:
            return _com_wasm(
                InfoFFmpeg(
                    caminho=achado,
                    ffprobe=_achar_ffprobe(achado, env=env, windows=windows, casa=casa),
                    origem="APPDIR",
                )
            )
    return _com_wasm(
        InfoFFmpeg(
            motivo=(
                "ffmpeg não encontrado no PATH nem em $APPDIR/bin "
                "(instale o ffmpeg ou aponte ffmpeg_location para a "
                "pasta/arquivo do binário)"
            )
        )
    )


def _descobrir_explicito(
    explicito: str,
    *,
    origem: str,
    env: Mapping[str, str],
    windows: bool,
    casa: str,
) -> InfoFFmpeg:
    # Absoluto sempre: nome relativo validado aqui seria procurado
    # no PATH pelo subprocesso, executando outra instalação. Sem
    # normalizar "..": depois de link simbólico quem resolve é o SO.
    bruto = expandir_caminho(explicito.strip().strip('"'), env=env, casa=casa)
    if not _absoluto(bruto):
        bruto = os.path.join(os.getcwd(), bruto)
    if os.path.splitext(bruto)[1].lower() in _EXTENSOES_RECUSADAS:
        return InfoFFmpeg(
            origem=origem,
            motivo=(
                f"ffmpeg_location aponta para {bruto}, que o Python não "
                "executa (.wasm roda só no terminal do a-Shell; .ps1 não "
                "é executável direto); aponte um binário nativo"
            ),
        )
    if os.path.isdir(bruto):
        achado = _procurar_na_pasta(bruto, "ffmpeg", env=env, windows=windows)
        if achado:
            return InfoFFmpeg(
                caminho=achado,
                ffprobe=_achar_ffprobe(achado, pasta_explicita=bruto, env=env, windows=windows, casa=casa),
                origem=origem,
            )
        if os.path.isfile(os.path.join(bruto, "ffmpeg.wasm")):
            return InfoFFmpeg(
                origem=origem,
                motivo=(
                    f"ffmpeg_location ({bruto}) só tem ffmpeg.wasm, que o "
                    "Python não executa; aponte um binário nativo"
                ),
            )
        return InfoFFmpeg(
            origem=origem,
            motivo=(
                f"ffmpeg_location aponta para a pasta {bruto}, mas não há "
                "ffmpeg executável nela; corrija o caminho ou limpe a chave"
            ),
        )
    if os.path.isfile(bruto):
        nome = os.path.basename(bruto).lower()
        if nome.startswith("ffprobe"):
            # Apontaram o ffprobe: o ffmpeg é o irmão na mesma pasta.
            pasta = os.path.dirname(bruto) or "."
            achado = _procurar_na_pasta(pasta, "ffmpeg", env=env, windows=windows)
            if achado:
                return InfoFFmpeg(caminho=achado, ffprobe=bruto, origem=origem)
            return InfoFFmpeg(
                origem=origem,
                motivo=(
                    f"ffmpeg_location aponta para o ffprobe ({bruto}), mas "
                    "não há ffmpeg executável ao lado dele"
                ),
            )
        if not _executavel(bruto, windows=windows):
            if windows:
                detalhe = "extensão fora das executáveis seguras (.exe/.com/.bat/.cmd)"
            else:
                detalhe = "sem permissão de execução (chmod +x)"
            return InfoFFmpeg(
                origem=origem,
                motivo=f"ffmpeg_location aponta para {bruto}, {detalhe}",
            )
        return InfoFFmpeg(
            caminho=bruto,
            ffprobe=_achar_ffprobe(bruto, env=env, windows=windows, casa=casa),
            origem=origem,
        )
    return InfoFFmpeg(
        origem=origem,
        motivo=(
            f"ffmpeg_location aponta para {bruto}, que não existe; "
            "corrija o caminho ou limpe a chave para voltar ao PATH"
        ),
    )


def _achar_ffprobe(
    ffmpeg: str,
    *,
    pasta_explicita: str = "",
    env: Mapping[str, str],
    windows: bool,
    casa: str,
) -> Optional[str]:
    pastas = []
    irma = os.path.dirname(ffmpeg)
    if irma:
        pastas.append(irma)
    if pasta_explicita and pasta_explicita not in pastas:
        pastas.append(pasta_explicita)
    pastas += _pastas_do_path(env, windows=windows, casa=casa)
    appdir = _pasta_appdir(env, casa=casa)
    if appdir:
        pastas.append(appdir)
    for pasta in pastas:
        achado = _procurar_na_pasta(pasta, "ffprobe", env=env, windows=windows)
        if achado:
            return achado
    return None


# ---------------------------------------------------------------------------
# Execução com teto, timeout e cancelamento que mata o filho
# ---------------------------------------------------------------------------


@dataclass
class ResultadoExecucao:
    """Saída de um filho: código, stdout/stderr com teto e o motivo."""

    returncode: Optional[int] = None
    stdout: bytes = b""
    stderr: str = ""
    stdout_truncado: bool = False
    stderr_truncado: bool = False
    timeout: bool = False
    cancelado: bool = False
    erro_spawn: str = ""
    # Primeira linha de erro/feature do stderr, retida mesmo quando
    # o meio do log é descartado pelo teto (inspect --completo).
    primeiro_erro: str = ""

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timeout and not self.erro_spawn

    def motivo_curto(self, limite: int = 180) -> str:
        """Uma linha do stderr (a de feature, se houver; senão a última)."""
        if self.erro_spawn:
            return self.erro_spawn[:limite]
        if self.timeout:
            return "passou do prazo e foi encerrado"
        linhas = [linha.strip() for linha in self.stderr.splitlines() if linha.strip()]
        for linha in linhas:
            if eh_erro_de_feature(linha):
                return linha[:limite]
        if self.primeiro_erro and eh_erro_de_feature(self.primeiro_erro):
            return self.primeiro_erro[:limite]
        return linhas[-1][:limite] if linhas else f"saiu com código {self.returncode}"


_RE_LINHA_ERRO = re.compile(r"\[(error|fatal)\]|error|invalid|corrupt", re.IGNORECASE)


class _BufferLimitado:
    """Guarda início + fim até o teto; o meio é descartado e marcado.

    A primeira linha de erro é retida à parte: erro de decodificação
    no meio de um log maior que o teto não pode sumir e virar
    "íntegro" no inspect (o ffmpeg pode sair com código zero).
    """

    def __init__(self, limite: int) -> None:
        self.limite = max(0, limite)
        self._inicio = bytearray()
        self._fim = bytearray()
        self.truncado = False
        self.primeiro_erro = ""
        self._parcial = b""

    def alimentar(self, dados: bytes) -> None:
        if not dados:
            return
        if not self.primeiro_erro:
            self._procurar_erro(dados)
        teto_inicio = self.limite // 2
        if len(self._inicio) < teto_inicio:
            falta = teto_inicio - len(self._inicio)
            self._inicio += dados[:falta]
            dados = dados[falta:]
            if not dados:
                return
        self._fim += dados
        teto_fim = self.limite - len(self._inicio)
        if len(self._fim) > teto_fim:
            del self._fim[: len(self._fim) - teto_fim]
            self.truncado = True

    def _procurar_erro(self, dados: bytes) -> None:
        bruto = self._parcial + dados
        linhas = bruto.split(b"\n")
        self._parcial = linhas.pop()[-4096:]
        for linha in linhas:
            texto = linha.decode("utf-8", "replace").strip()
            if texto and (_RE_LINHA_ERRO.search(texto) or eh_erro_de_feature(texto)):
                self.primeiro_erro = texto[:500]
                self._parcial = b""
                return

    def bytes(self) -> bytes:
        if not self.truncado:
            return bytes(self._inicio) + bytes(self._fim)
        return bytes(self._inicio) + "\n...[saída truncada]...\n".encode("utf-8") + bytes(self._fim)

    def texto(self) -> str:
        return self.bytes().decode("utf-8", "replace")


class _BufferInicio:
    """Guarda só o início até o teto (stdout binário não pode emendar)."""

    def __init__(self, limite: int) -> None:
        self.limite = max(0, limite)
        self._dados = bytearray()
        self.truncado = False

    def alimentar(self, dados: bytes) -> None:
        if len(self._dados) < self.limite:
            falta = self.limite - len(self._dados)
            self._dados += dados[:falta]
            if len(dados) > falta:
                self.truncado = True
        elif dados:
            self.truncado = True

    def bytes(self) -> bytes:
        return bytes(self._dados)


def comando_executavel(
    argv: Sequence[str],
    *,
    windows: Optional[bool] = None,
    env: Optional[Mapping[str, str]] = None,
    nostdin: Optional[bool] = None,
) -> list[str]:
    """Argv final: ``-nostdin`` no ffmpeg e batch via ``cmd.exe``.

    O ``-nostdin`` só entra no ffmpeg (o ffprobe não tem a opção; o
    stdin em DEVNULL cobre os dois). ``nostdin=None`` decide pelo
    nome do binário; quem sabe que é ffmpeg (inclusive com nome
    customizado via ``ffmpeg_location``) passa ``nostdin=True``.
    No Windows, ``.bat``/``.cmd`` não roda pelo CreateProcess: vai
    por ``cmd.exe /d /s /c`` com cada argumento citado contra
    metacaractere do CMD.
    """
    ambiente: Mapping[str, str] = os.environ if env is None else env
    win = eh_windows() if windows is None else windows
    comando = [str(parte) for parte in argv]
    if not comando:
        return comando
    # basename nos dois separadores: caminho Windows simulado no
    # Linux (e vice-versa) continua reconhecendo ffmpeg.bat.
    nome = re.split(r"[/\\]", comando[0])[-1].lower()
    quer_nostdin = nome.startswith("ffmpeg") if nostdin is None else nostdin
    if quer_nostdin and "-nostdin" not in comando:
        comando.insert(1, "-nostdin")
    if win and nome.endswith((".bat", ".cmd")):
        comspec = ambiente.get("COMSPEC") or "cmd.exe"
        return [comspec, "/d", "/s", "/c", _juntar_cmd(comando)]
    return comando


def _juntar_cmd(partes: Sequence[str]) -> str:
    citadas = []
    for parte in partes:
        if not parte or any(c in ' \t"&|<>^%()' for c in parte):
            citadas.append('"' + parte.replace('"', '\\"') + '"')
        else:
            citadas.append(parte)
    return " ".join(citadas)


def linha_cmd_windows(
    argv: Sequence[str],
    *,
    env: Optional[Mapping[str, str]] = None,
    nostdin: Optional[bool] = None,
) -> str:
    """Linha única ``cmd.exe /d /s /c "..."`` para batch no Windows.

    Passar a lista ao subprocesso faria o ``list2cmdline`` escapar as
    aspas internas com barra invertida, que o CMD não entende --
    caminho com espaço quebraria. A linha vai como string ao
    ``Popen`` (``shell=False``), que a entrega intacta ao CMD.
    """
    ambiente: Mapping[str, str] = os.environ if env is None else env
    comando = comando_executavel(argv, windows=False, env=env, nostdin=nostdin)
    comspec = ambiente.get("COMSPEC") or "cmd.exe"
    return f'{comspec} /d /s /c "{_juntar_cmd(comando)}"'


def _eh_batch(comando: Sequence[str]) -> bool:
    return bool(comando) and re.split(r"[/\\]", comando[0])[-1].lower() in (
        "cmd.exe",
        "cmd",
    )


def _fechar_fluxos(proc: Any) -> None:
    """Fecha stdout/stderr do filho (pipe aberto vazava ResourceWarning)."""
    for fluxo in (getattr(proc, "stdout", None), getattr(proc, "stderr", None)):
        if fluxo is not None:
            with contextlib.suppress(OSError, ValueError):
                fluxo.close()


def executar_sync(
    argv: Sequence[str],
    *,
    timeout: float,
    capturar_stdout: bool = False,
    limite_stdout: int = 1024 * 1024,
    limite_stderr: int = LIMITE_STDERR_PADRAO,
    windows: Optional[bool] = None,
    env: Optional[Mapping[str, str]] = None,
    nostdin: Optional[bool] = None,
    prazo_encerrar: float = _PRAZO_ENCERRAR_PADRAO,
    popen: Optional[Callable[..., Any]] = None,
    cancelar: Optional[threading.Event] = None,
) -> ResultadoExecucao:
    """Roda o filho sem shell, com teto de saída e morte no timeout.

    ``KeyboardInterrupt`` encerra o filho (terminate -> kill) antes
    de subir: Ctrl+C não deixa ffmpeg órfão segurando o arquivo.
    """
    win = eh_windows() if windows is None else windows
    comando = comando_executavel(argv, windows=windows, env=env, nostdin=nostdin)
    # Batch no Windows: linha string ao Popen (a lista escaparia as
    # aspas internas com barra invertida e o CMD não entenderia).
    alvo: Any = linha_cmd_windows(argv, env=env, nostdin=nostdin) if win and _eh_batch(comando) else comando
    fabrica = popen or subprocess.Popen
    try:
        proc = fabrica(
            alvo,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capturar_stdout else subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
    except (OSError, ValueError) as exc:
        return ResultadoExecucao(erro_spawn=f"não foi possível executar {comando[0]}: {exc}")
    buf_saida = _BufferInicio(limite_stdout)
    buf_erro = _BufferLimitado(limite_stderr)
    fios = []
    if capturar_stdout and proc.stdout is not None:
        fios.append(_fio_leitura(proc.stdout, buf_saida.alimentar))
    if proc.stderr is not None:
        fios.append(_fio_leitura(proc.stderr, buf_erro.alimentar))
    estourou = False
    cancelado = False
    try:
        if cancelar is None:
            proc.wait(timeout=timeout)
        else:
            # Espera vigiada: o cancelamento assíncrono (batch) pede
            # a morte pelo evento e esta thread encerra a árvore.
            restante = timeout
            while True:
                try:
                    proc.wait(timeout=min(0.05, max(restante, 0.0)))
                    break
                except subprocess.TimeoutExpired:
                    restante -= 0.05
                    if cancelar.is_set():
                        cancelado = True
                        _encerrar_sync(proc, comando, prazo_encerrar)
                        break
                    if restante <= 0:
                        estourou = True
                        _encerrar_sync(proc, comando, prazo_encerrar)
                        break
    except subprocess.TimeoutExpired:
        estourou = True
        _encerrar_sync(proc, comando, prazo_encerrar)
    except KeyboardInterrupt:
        _encerrar_sync(proc, comando, prazo_encerrar)
        for fio in fios:
            fio.join(timeout=1)
        _fechar_fluxos(proc)
        raise
    for fio in fios:
        fio.join(timeout=5)
    _fechar_fluxos(proc)
    return ResultadoExecucao(
        returncode=proc.returncode,
        stdout=buf_saida.bytes(),
        stderr=buf_erro.texto(),
        stdout_truncado=buf_saida.truncado,
        stderr_truncado=buf_erro.truncado,
        timeout=estourou,
        cancelado=cancelado,
        primeiro_erro=buf_erro.primeiro_erro,
    )


def _fio_leitura(fluxo: Any, alimentar: Callable[[bytes], None]) -> Any:
    def _ler() -> None:
        with contextlib.suppress(OSError, ValueError):
            while True:
                dados = fluxo.read(8192)
                if not dados:
                    break
                alimentar(dados)

    fio = thread_isolada(_ler, nome="ffmpeg-leitura")
    fio.start()
    return fio


def _encerrar_sync(proc: Any, comando: Sequence[str], prazo: float) -> None:
    """terminate -> prazo curto -> kill (batch: árvore via taskkill).

    No batch o ``taskkill /T`` roda com o CMD ainda vivo: encerrar o
    CMD primeiro não mata o ffmpeg que o batch chamou, e depois que
    o pai sai a árvore não é mais achável pelo PID dele.
    """
    if proc.poll() is not None:
        return
    if sys.platform.startswith("win") and _eh_batch(comando):
        with contextlib.suppress(OSError):
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
    with contextlib.suppress(OSError, ProcessLookupError):
        proc.terminate()
    try:
        proc.wait(timeout=prazo)
        return
    except subprocess.TimeoutExpired:
        pass
    with contextlib.suppress(OSError, ProcessLookupError):
        proc.kill()
    with contextlib.suppress(Exception):
        proc.wait(timeout=prazo)


async def executar_async(
    argv: Sequence[str],
    *,
    timeout: float,
    capturar_stdout: bool = False,
    limite_stdout: int = 1024 * 1024,
    limite_stderr: int = LIMITE_STDERR_PADRAO,
    windows: Optional[bool] = None,
    env: Optional[Mapping[str, str]] = None,
    nostdin: Optional[bool] = None,
    prazo_encerrar: float = _PRAZO_ENCERRAR_PADRAO,
    criar_processo: Optional[Callable[..., Any]] = None,
) -> ResultadoExecucao:
    """``executar_sync`` assíncrono; cancelamento mata o filho.

    Cancelar a tarefa (Ctrl+C, parada da fila) não deixa o ffmpeg
    rodando órfão: terminate -> prazo curto -> kill, e o
    ``CancelledError`` sobe depois da morte confirmada.
    """
    win = eh_windows() if windows is None else windows
    comando = comando_executavel(argv, windows=windows, env=env, nostdin=nostdin)
    if win and _eh_batch(comando) and criar_processo is None:
        # create_subprocess_exec só aceita lista (list2cmdline escapa
        # as aspas do batch); o caminho síncrono entrega a linha
        # intacta ao CMD. Cancelar sinaliza o evento e espera a
        # morte da árvore antes de relançar.
        evento = threading.Event()
        tarefa = asyncio.ensure_future(
            rodar(
                "pos",
                executar_sync,
                argv,
                timeout=timeout,
                capturar_stdout=capturar_stdout,
                limite_stdout=limite_stdout,
                limite_stderr=limite_stderr,
                windows=windows,
                env=env,
                nostdin=nostdin,
                prazo_encerrar=prazo_encerrar,
                cancelar=evento,
            )
        )
        try:
            return await asyncio.shield(tarefa)
        except asyncio.CancelledError:
            evento.set()
            with contextlib.suppress(Exception):
                await asyncio.shield(tarefa)
            raise
    fabrica = criar_processo or asyncio.create_subprocess_exec
    try:
        proc = await fabrica(
            *comando,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE if capturar_stdout else asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
    except (OSError, NotImplementedError, ValueError) as exc:
        return ResultadoExecucao(erro_spawn=f"não foi possível executar {comando[0]}: {exc}")
    buf_saida = _BufferInicio(limite_stdout)
    buf_erro = _BufferLimitado(limite_stderr)
    leitores = []
    if capturar_stdout and proc.stdout is not None:
        leitores.append(asyncio.ensure_future(_ler_fluxo(proc.stdout, buf_saida.alimentar)))
    if proc.stderr is not None:
        leitores.append(asyncio.ensure_future(_ler_fluxo(proc.stderr, buf_erro.alimentar)))
    estourou = False
    try:
        await asyncio.wait_for(proc.wait(), timeout=timeout)
    except asyncio.TimeoutError:
        estourou = True
        await _encerrar_async(proc, comando, prazo_encerrar)
    except asyncio.CancelledError:
        await asyncio.shield(_encerrar_async(proc, comando, prazo_encerrar))
        for leitor in leitores:
            leitor.cancel()
        raise
    for leitor in leitores:
        try:
            await asyncio.wait_for(leitor, timeout=5)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            leitor.cancel()
    return ResultadoExecucao(
        returncode=proc.returncode,
        stdout=buf_saida.bytes(),
        stderr=buf_erro.texto(),
        stdout_truncado=buf_saida.truncado,
        stderr_truncado=buf_erro.truncado,
        timeout=estourou,
        primeiro_erro=buf_erro.primeiro_erro,
    )


async def _ler_fluxo(fluxo: Any, alimentar: Callable[[bytes], None]) -> None:
    with contextlib.suppress(OSError, ValueError):
        while True:
            dados = await fluxo.read(8192)
            if not dados:
                break
            alimentar(dados)


async def _encerrar_async(proc: Any, comando: Sequence[str], prazo: float) -> None:
    if proc.returncode is not None:
        return
    if sys.platform.startswith("win") and _eh_batch(comando):
        # Árvore com o CMD ainda vivo (ver _encerrar_sync).
        with contextlib.suppress(OSError, NotImplementedError):
            matador = await asyncio.create_subprocess_exec(
                "taskkill",
                "/PID",
                str(proc.pid),
                "/T",
                "/F",
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(matador.wait(), timeout=10)
    with contextlib.suppress(OSError, ProcessLookupError):
        proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), timeout=prazo)
        return
    except asyncio.TimeoutError:
        pass
    with contextlib.suppress(OSError, ProcessLookupError):
        proc.kill()
    with contextlib.suppress(Exception):
        await asyncio.wait_for(proc.wait(), timeout=prazo)


# ---------------------------------------------------------------------------
# Feature ausente nunca é áudio corrompido
# ---------------------------------------------------------------------------

_PADROES_FEATURE = (
    r"unknown (encoder|decoder|format|filter|muxer|demuxer|input format|output format)",
    r"(encoder|decoder|muxer|demuxer|filter).*not found",
    r"no (decoder|encoder) found for",
    r"no such filter",
    r"filter .* not found",
    r"unrecognized option",
    r"option .* not found",
    r"codec .* not currently supported",
    r"decoder .* not available",
    r"requested output format .* is not a suitable output format",
    r"not compiled with .* support",
    r"missing .* support in ffmpeg",
)
_RE_FEATURE = re.compile("|".join(_PADROES_FEATURE), re.IGNORECASE)


def eh_erro_de_feature(texto: str) -> bool:
    """O stderr diz que a build não tem a feature pedida?"""
    return bool(texto) and _RE_FEATURE.search(texto) is not None


def motivo_feature_ausente(resultado: ResultadoExecucao, contexto: str) -> Optional[str]:
    """Motivo de indisponibilidade se o erro foi feature ausente."""
    if resultado.erro_spawn:
        return f"ffmpeg indisponível para {contexto}: {resultado.erro_spawn}"
    if eh_erro_de_feature(resultado.stderr) or eh_erro_de_feature(resultado.primeiro_erro):
        return (
            f"ffmpeg indisponível para {contexto}: esta build não tem a "
            f"feature necessária ({resultado.motivo_curto()})"
        )
    return None


# ---------------------------------------------------------------------------
# Sonda de versão/features (cacheada por binário)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SondaFFmpeg:
    """Versão e features da build; ``motivo`` = sonda não respondeu."""

    caminho: str = ""
    versao: str = ""
    muxers: frozenset = frozenset()
    demuxers: frozenset = frozenset()
    filtros: frozenset = frozenset()
    decodificadores: frozenset = frozenset()
    codificadores: frozenset = frozenset()
    ffprobe_versao: str = ""
    completa: bool = False
    motivo: str = ""

    def faltantes(
        self,
        *,
        muxers: Sequence[str] = (),
        demuxers: Sequence[str] = (),
        filtros: Sequence[str] = (),
        decodificadores: Sequence[str] = (),
        codificadores: Sequence[str] = (),
    ) -> list[str]:
        """Features pedidas que a build não tem (``muxer:flac``...).

        Sonda incompleta (lista não respondeu) não bloqueia: devolve
        vazio e quem protege é a classificação do stderr na execução.
        """
        if not self.completa:
            return []
        faltam = []
        for rotulo, pedidos, presentes in (
            ("muxer", muxers, self.muxers),
            ("demuxer", demuxers, self.demuxers),
            ("filtro", filtros, self.filtros),
            ("decoder", decodificadores, self.decodificadores),
            ("encoder", codificadores, self.codificadores),
        ):
            faltam += [f"{rotulo} {nome}" for nome in pedidos if nome not in presentes]
        return faltam

    def motivo_faltantes(self, contexto: str, **pedidos: Sequence[str]) -> Optional[str]:
        """Motivo de indisponibilidade por feature ausente, ou None."""
        if self.motivo:
            return f"ffmpeg indisponível para {contexto}: {self.motivo}"
        faltam = self.faltantes(**pedidos)
        if faltam:
            versao = f" {self.versao}" if self.versao else ""
            return f"ffmpeg{versao} indisponível para {contexto}: esta build não tem {', '.join(faltam)}"
        return None


_cache_sonda: dict[tuple, SondaFFmpeg] = {}


def _chave_sonda(caminho: str) -> tuple:
    try:
        info = os.stat(caminho)
        return (os.path.realpath(caminho), info.st_mtime_ns, info.st_size)
    except OSError:
        return (caminho, None, None)


def sondar_ffmpeg(
    info: InfoFFmpeg,
    *,
    timeout: float = 10.0,
    executar: Optional[Callable[..., ResultadoExecucao]] = None,
    usar_cache: bool = True,
) -> SondaFFmpeg:
    """Versão + muxers/demuxers/filtros/decoders/encoders, com cache.

    Cinco chamadas curtas (``-version``, ``-formats``, ``-filters``,
    ``-decoders``, ``-encoders``) uma vez por binário (caminho +
    mtime + tamanho); trocar o binário no disco invalida sozinho.
    """
    if not info.caminho:
        return SondaFFmpeg(motivo=info.motivo_indisponivel())
    chave = (_chave_sonda(info.caminho), info.ffprobe or "")
    if usar_cache and chave in _cache_sonda:
        return _cache_sonda[chave]
    rodar = executar or executar_sync
    sonda = _sondar(info, timeout=timeout, rodar=rodar)
    if usar_cache and not sonda.motivo:
        _cache_sonda[chave] = sonda
    return sonda


def _sondar(info: InfoFFmpeg, *, timeout: float, rodar: Callable[..., ResultadoExecucao]) -> SondaFFmpeg:
    caminho = info.caminho or ""
    versao_res = rodar(
        [caminho, "-hide_banner", "-version"],
        timeout=timeout,
        capturar_stdout=True,
        limite_stdout=64 * 1024,
        nostdin=True,
    )
    if not versao_res.ok:
        detalhe = versao_res.motivo_curto()
        return SondaFFmpeg(
            caminho=caminho,
            motivo=f"{caminho} não respondeu como ffmpeg ({detalhe})",
        )
    texto_versao = versao_res.stdout.decode("utf-8", "replace")
    achou = re.search(r"ffmpeg version\s+(\S+)", texto_versao)
    versao = achou.group(1) if achou else texto_versao.splitlines()[0][:60] if texto_versao else ""

    def _lista(opcao: str) -> Optional[str]:
        res = rodar(
            [caminho, "-hide_banner", opcao],
            timeout=timeout,
            capturar_stdout=True,
            limite_stdout=4 * 1024 * 1024,
            nostdin=True,
        )
        if not res.ok:
            return None
        return res.stdout.decode("utf-8", "replace")

    formatos = _lista("-formats")
    filtros_txt = _lista("-filters")
    decoders_txt = _lista("-decoders")
    encoders_txt = _lista("-encoders")
    completa = None not in (formatos, filtros_txt, decoders_txt, encoders_txt)
    muxers: set[str] = set()
    demuxers: set[str] = set()
    for linha in (formatos or "").splitlines():
        # Colunas " DE "/"  E "/" D  " (espaço, não ponto, no vazio;
        # o cabeçalho " D.. =" não casa porque o nome viria depois).
        casa = re.match(r"\s*([DE ]{2,3})\s+(\S+)\s", linha)
        if not casa:
            continue
        nomes = casa.group(2).split(",")
        if "D" in casa.group(1):
            demuxers.update(nomes)
        if "E" in casa.group(1):
            muxers.update(nomes)

    def _nomes(texto: Optional[str], padrao: str) -> frozenset:
        achados: set[str] = set()
        for linha in (texto or "").splitlines():
            casa = re.match(padrao, linha)
            if casa:
                achados.update(casa.group(1).split(","))
        return frozenset(achados)

    ffprobe_versao = ""
    if info.ffprobe:
        res = rodar(
            [info.ffprobe, "-hide_banner", "-version"],
            timeout=timeout,
            capturar_stdout=True,
            limite_stdout=64 * 1024,
            nostdin=False,
        )
        if res.ok:
            achou_probe = re.search(r"ffprobe version\s+(\S+)", res.stdout.decode("utf-8", "replace"))
            ffprobe_versao = achou_probe.group(1) if achou_probe else ""
    return SondaFFmpeg(
        caminho=caminho,
        versao=versao,
        muxers=frozenset(muxers),
        demuxers=frozenset(demuxers),
        filtros=_nomes(filtros_txt, r"\s*[A-Z.]{2,3}\s+(\S+)\s+[A-Za-z|]+->[A-Za-z|]+"),
        decodificadores=_nomes(decoders_txt, r"\s*[VAS.][A-Z.]{5}\s+(\S+)\s"),
        codificadores=_nomes(encoders_txt, r"\s*[VAS.][A-Z.]{5}\s+(\S+)\s"),
        ffprobe_versao=ffprobe_versao,
        completa=completa,
    )


# Decoder esperado por extensão, p/ a sonda do --verify-download não
# chamar de corrompido o que a build nem sabe decodificar.
# Só extensão inequívoca: .mp4/.m4a/.ogg são contêiner (FLAC em MP4
# com --remux none, Dolby em M4A) e deduzir AAC/vorbis pularia a
# verificação de quem tem o decoder certo. Fora do mapa, quem
# decide é o stderr da execução (feature ausente mantém o arquivo).
DECODER_POR_EXTENSAO = {
    ".flac": "flac",
    ".mp3": "mp3",
    ".aac": "aac",
    ".opus": "opus",
}


__all__ = [
    "DECODER_POR_EXTENSAO",
    "ENV_LOCALIZACAO",
    "InfoFFmpeg",
    "ResultadoExecucao",
    "SondaFFmpeg",
    "comando_executavel",
    "descobrir_binario_seguro",
    "descobrir_ffmpeg",
    "eh_erro_de_feature",
    "executar_async",
    "executar_sync",
    "linha_cmd_windows",
    "limpar_caches",
    "motivo_feature_ausente",
    "nucleo_tem_ffmpeg",
    "sondar_ffmpeg",
]
