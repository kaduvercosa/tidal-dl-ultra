"""Letras: Tidal primeiro, cascata do ultra-core depois.

Desde a Fase 1 do núcleo compartilhado, a busca de letra sincronizada é a
mesma do qobuz-dl-ultra (``ultra_core.letras.LyricsEngine``: 11 provedores,
tradução bilíngue, HTTP resiliente), com a letra do próprio Tidal injetada
como primeiro provedor da cascata (``_EngineTidal``). A engine do núcleo só
entrega letra sincronizada e grava direto no arquivo; aqui ela é usada só
para BUSCAR (a candidata é capturada em ``_deliver``), porque quem grava é
o fluxo do tidal (tags FLAC/M4A + ``.lrc`` opcional, incluindo letra plana).

Se a cascata não achar sincronizada, vale a reserva plana antiga
(Musixmatch -> LRCLIB, clientes assíncronos abaixo): é a única duplicação
restante e some quando o núcleo souber entregar letra plana. Desde
2026-12-26 o padrão é ``only_synced_lyrics = true``: a plana (do Tidal
ou da cascata) só é gravada com ``false`` explícito no config.ini.

O Musixmatch não exige uma chave fornecida pelo usuário, mas entrega um token
de sessão temporário pelo endpoint mobile. Ele fica somente em memória. A API
também mudou o formato da resposta algumas vezes; por isso o parser aceita
LRC pronto e JSON de linhas sincronizadas.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import types
from dataclasses import dataclass
from typing import Any, Optional

from tidal_dl import __version__, ui

logger = logging.getLogger(__name__)

LRCLIB_URL = "https://lrclib.net/api/get"

# Orçamento de rede por fonte da cascata (segundos), igual ao qobuz:
# fonte em cooldown/retry não segura a entrega da faixa além disto.
# Sem teto total: a cascata inteira pode somar mais que uma fonte.
LYRICS_NETWORK_BUDGET = 15.0


def _kwargs_aceitos(funcao: Any, kwargs: dict[str, Any]) -> dict[str, Any]:
    """Filtra kwargs pela assinatura instalada (clones desencontrados).

    Núcleo novo chama/pede nomes que o antigo não declara e vice-versa
    (``lyrics_separate_translation``, ``lyrics_translation_layout``,
    ``forcar``...): só entra o que a assinatura aceita, igual ao
    qobuz. ``**kwargs`` genérico não prova que o nome é conhecido
    (pode repassar p/ dentro e quebrar lá): só nome declarado
    entra; assinatura ilegível não inventa compatibilidade.
    """
    import inspect

    try:
        parametros = inspect.signature(funcao).parameters
    except (TypeError, ValueError):
        return {}
    return {nome: valor for nome, valor in kwargs.items() if nome in parametros}


MXM_TOKEN_URL = "https://apic-appmobile.musixmatch.com/ws/1.1/token.get"
MXM_SUBTITLES_URL = "https://apic-appmobile.musixmatch.com/ws/1.1/macro.subtitles.get"
MXM_HEADERS = {
    "x-mxm-app-version": "10.1.1",
    "User-Agent": "Musixmatch/2025120901 CFNetwork/1404.0.5 Darwin/22.3.0",
}

_LRC_LINE = re.compile(r"^\[\d{1,3}:\d{2}(?:[.:]\d+)?\]")  # precisão livre, como o núcleo


# Fontes aceitas no --provedor/lyrics_providers deste programa: as do
# núcleo, com "tidal" no lugar de "qobuz" (a fonte da casa é o Tidal;
# o ultra-core 0.4.1 ainda não conhece o nome "tidal", por isso a
# normalização é local -- ver opcoes_de_settings).
PROVEDORES_TIDAL: tuple[str, ...] = (
    "tidal",
    "lrcred",
    "betterlyrics",
    "binilyrics",
    "musixmatch",
    "unison",
    "lyricsplus",
    "simpmusic",
    "lrclib",
    "kugou",
    "megalobiz",
)


def normalizar_provedores_tidal(valor: Any) -> tuple[str, ...]:
    """Texto/lista de provedores -> tupla canônica (vazio = todas).

    ``qobuz`` é aceito como apelido de ``tidal`` (config.ini copiado
    do programa irmão continua valendo, com o mesmo significado: a
    fonte da casa). Nome desconhecido levanta ``ValueError`` listando
    os válidos.
    """
    if valor is None:
        return ()
    if isinstance(valor, str):
        itens = re.split(r"[,;\s]+", valor)
    else:
        itens = []
        for item in valor:
            itens.extend(re.split(r"[,;\s]+", str(item)))
    escolhidos: list[str] = []
    for item in itens:
        nome = item.strip().lower()
        if not nome:
            continue
        if nome == "qobuz":
            nome = "tidal"
        if nome not in PROVEDORES_TIDAL:
            raise ValueError(
                f"provedor de letra desconhecido: {nome!r} (valores: {', '.join(PROVEDORES_TIDAL)})"
            )
        if nome not in escolhidos:
            escolhidos.append(nome)
    return tuple(n for n in PROVEDORES_TIDAL if n in escolhidos)


def plain_lyrics(resp: dict) -> str:
    """Texto sem tempos. Se só há LRC, remove as marcas de tempo."""
    text = str((resp or {}).get("lyrics") or "").strip()
    if text:
        return text
    lrc = synced_lyrics(resp)
    if not lrc:
        return ""
    lines = [remover_sincronia_palavra(re.sub(r"^\[[^\]]*\]\s*", "", ln)) for ln in lrc.splitlines()]
    return "\n".join(ln for ln in lines if not ln.startswith("[") or ln.strip())


def synced_lyrics(resp: dict) -> Optional[str]:
    """LRC (``[mm:ss.xx] letra``) ou None se não houver algo que pareça LRC."""
    sub = str((resp or {}).get("subtitles") or "").strip()
    if sub and any(_LRC_LINE.match(ln.strip()) for ln in sub.splitlines()):
        return sub
    return None


def _timestamp(seconds: Any) -> str:
    """Converte segundos/milisegundos do richsync em uma marca LRC."""
    try:
        value = float(seconds)
    except (TypeError, ValueError):
        return ""
    # Algumas versões retornam segundos; outras, milissegundos.
    if value > 10000:
        value /= 1000
    minutes, remainder = divmod(max(0.0, value), 60)
    return f"[{int(minutes):02d}:{remainder:06.3f}]"


def _musixmatch_body_to_text(body: Any) -> tuple[str, str]:
    """Normaliza ``subtitle_body`` para ``(texto, lrc)``.

    O endpoint mobile já retornou tanto uma string LRC quanto uma string JSON
    com objetos ``text``/``time``. Não aceitar uma resposta desconhecida como
    letra evita embutir JSON bruto no arquivo de áudio.
    """
    if not isinstance(body, str):
        return "", ""
    raw = body.strip()
    if not raw:
        return "", ""

    if any(_LRC_LINE.match(line.strip()) for line in raw.splitlines()):
        lrc = raw
        plain = "\n".join(
            re.sub(r"^\[[^\]]*\]\s*", "", line).strip()
            for line in lrc.splitlines()
            if re.sub(r"^\[[^\]]*\]\s*", "", line).strip()
        )
        return plain, lrc

    try:
        rows = json.loads(raw)
    except (TypeError, ValueError):
        # Pode ser uma letra simples não sincronizada. Só aceitamos texto
        # humano, não uma resposta de erro/objeto serializado.
        if raw.startswith(("{", "[", "<")):
            return "", ""
        return raw, ""

    if not isinstance(rows, list):
        return "", ""
    plain_rows: list[str] = []
    lrc_rows: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        text = str(row.get("text") or row.get("line") or "").strip()
        if not text:
            continue
        plain_rows.append(text)
        time = row.get("time")
        if isinstance(time, dict):
            time = time.get("total") or time.get("seconds") or time.get("start")
        stamp = _timestamp(time)
        lrc_rows.append(f"{stamp} {text}" if stamp else text)
    if not plain_rows:
        return "", ""
    lrc = "\n".join(lrc_rows) if all(row.startswith("[") for row in lrc_rows) else ""
    return "\n".join(plain_rows), lrc


class MusixmatchClient:
    """Cliente assíncrono do endpoint mobile público do Musixmatch.

    O token é apenas um token de sessão temporário. Nunca é salvo em disco,
    nunca é exibido e é protegido por um lock para downloads paralelos não
    dispararem uma requisição de token por faixa.
    """

    def __init__(self, http: Any):
        self.http = http
        self._token: Optional[str] = None
        self._token_lock = asyncio.Lock()
        self._disabled = False

    async def _get_token(self) -> Optional[str]:
        if self._token or self._disabled:
            return self._token
        async with self._token_lock:
            if self._token or self._disabled:
                return self._token
            try:
                response = await self.http.request(
                    "GET",
                    MXM_TOKEN_URL,
                    params={"app_id": "mac-ios-v2.0"},
                    headers=MXM_HEADERS,
                    timeout=8,
                    retry=False,
                )
                data = response.json()
                header = (data.get("message") or {}).get("header") or {}
                token = ((data.get("message") or {}).get("body") or {}).get("user_token")
                if response.status == 200 and header.get("status_code") == 200 and token:
                    self._token = str(token)
                elif response.status in (401, 403) or header.get("status_code") in (401, 403):
                    self._disabled = True
            except Exception as exc:  # letras não podem derrubar o download
                logger.debug("Musixmatch token indisponível: %s", exc)
            return self._token

    async def fetch(self, artist: str, title: str) -> dict:
        token = await self._get_token()
        if not token:
            return {}
        params = {
            "q_artist": artist,
            "q_track": title,
            "format": "json",
            "namespace": "lyrics_richsynched",
            "usertoken": token,
            "app_id": "mac-ios-v2.0",
        }
        try:
            response = await self.http.request(
                "GET",
                MXM_SUBTITLES_URL,
                params=params,
                headers=MXM_HEADERS,
                timeout=8,
                retry=False,
            )
            data = response.json()
            message = data.get("message") or {}
            header = message.get("header") or {}
            if response.status != 200 or header.get("status_code") != 200:
                # 401/captcha e respostas semelhantes não devem ser tentadas
                # para cada faixa da mesma execução.
                if response.status in (401, 403) or header.get("status_code") in (401, 403):
                    self._token = None
                    self._disabled = True
                return {}
            body = message.get("body") or {}
            macro = body.get("macro_calls") or {}
            subtitle_call = macro.get("track.subtitles.get") or {}
            subtitle_message = subtitle_call.get("message") or {}
            subtitles = (subtitle_message.get("body") or {}).get("subtitle_list") or []
            if not subtitles:
                return {}
            subtitle = (subtitles[0] or {}).get("subtitle") or {}
            plain, lrc = _musixmatch_body_to_text(subtitle.get("subtitle_body"))
            if not plain and not lrc:
                return {}
            return {"lyrics": plain, "subtitles": lrc, "_source": "Musixmatch"}
        except Exception as exc:  # provider opcional
            logger.debug("Musixmatch indisponível para %s - %s: %s", title, exc)
            return {}


async def fetch_musixmatch_lyrics(http: Any, artist: str, title: str, client: Any = None) -> dict:
    """Função conveniente/testável para buscar uma letra no Musixmatch."""
    return await (client or MusixmatchClient(http)).fetch(artist, title)


async def fetch_lrclib_lyrics(http: Any, artist: str, title: str, album: str = "", duration: Any = 0) -> dict:
    """Busca letra no LRCLIB (banco aberto e gratuito de letras, sem chave de API).

    Usado como reforço quando o Tidal não tem letra para a faixa -- LRCLIB é
    mantido justamente para esse tipo de consulta por outros programas.
    Assíncrono (reaproveita o ``HttpClient`` do Tidal, com seu rate-limit e
    retry) e NUNCA levanta: qualquer falha vira ``{}``, como ``api.get_lyrics``.
    Devolve no mesmo formato de ``api.get_lyrics`` (``lyrics``/``subtitles``),
    para servir direto a ``plain_lyrics``/``synced_lyrics``.
    """
    params: dict[str, Any] = {"artist_name": artist, "track_name": title}
    if album:
        params["album_name"] = album
    try:
        duracao = float(duration or 0)
    except (TypeError, ValueError):
        duracao = 0.0
    if duracao > 0:
        params["duration"] = round(duracao)
    try:
        resp = await http.request("GET", LRCLIB_URL, params=params)
        if resp.status != 200 and album:
            resp = await http.request("GET", LRCLIB_URL, params={"artist_name": artist, "track_name": title})
        if resp.status != 200:
            return {}
        data = resp.json()
    except Exception as exc:  # letra nunca pode derrubar o download
        logger.debug("LRCLIB indisponível para %s - %s: %s", artist, title, exc)
        return {}
    if not isinstance(data, dict):
        return {}
    plain = data.get("plainLyrics") or ""
    synced = data.get("syncedLyrics") or ""
    if not plain and not synced:
        return {}
    # Duração divergente = outra versão: não vence como certa.
    if not duracao_cabe(synced or plain, duracao, data.get("duration")):
        logger.debug("LRCLIB rejeitado por duração divergente: %s - %s", artist, title)
        return {}
    return {"lyrics": plain, "subtitles": synced}


# ---------------------------------------------------------------------------
# Cascata do ultra-core com o Tidal como primeiro provedor
# ---------------------------------------------------------------------------


@dataclass
class ResultadoLetra:
    """Letra encontrada: texto plano, LRC (ou None), fonte, idioma e
    bilinguismo (os mesmos campos da candidata do núcleo: ``language``
    livre, ex. "en", "en+pt", "unknown" quando a fonte não diz)."""

    plain: str = ""
    lrc: Optional[str] = None
    source: str = ""
    language: str = "unknown"
    bilingual: bool = False
    # Tradução veio do Google Tradutor web não oficial (opt-in), não de
    # fonte humana: o COMMENT marca e o retroativo pode trocar por humana.
    traducao_automatica: bool = False
    # Destinos formato x local: TTML renderizado da estruturada da
    # candidata (palavras preservadas mesmo com word_sync desligado) e
    # campo só da tradução (LYRICS-<LANG>) com o texto dele. Interno o
    # resultado é juntas (principal intercalada + campo conhecido); a
    # fronteira de gravação aplica o layout: juntas grava só a
    # principal, separadas grava original + campo, nunca duplicado.
    ttml: str = ""
    campo_traducao: str = ""
    texto_traducao: str = ""
    # Letra que já morava no arquivo (retroativo): não é fonte nova,
    # não vence humana nem dispara upgrade sozinha.
    local_existente: bool = False


MARCA_TRADUCAO_AUTOMATICA = "tradução automática"


def so_sincronizada(settings: Any = None) -> bool:
    """Só letra sincronizada, em qualquer hipótese (2027-01-01).

    Regra absoluta do Eduardo: letra plana nunca entra -- nem com
    ``only_synced_lyrics = false`` antigo no config.ini, nem com
    ``--no-only-synced-lyrics``. A chave/flag seguem aceitas por
    compatibilidade, sem efeito.
    """
    return True


def _norm_identidade(valor: Any) -> str:
    import unicodedata  # noqa: PLC0415

    texto = unicodedata.normalize("NFKD", str(valor or ""))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join("".join(c if c.isalnum() else " " for c in texto.casefold()).split())


def identidade_forte_candidata(candidata: Any, *, artist: str, title: str, album: str, isrc: str) -> bool:
    """ISRC exato ou título+artista+álbum conferindo (caso HIGH).

    Identidade forte vence duração divergente: PRISCILLA -- HIGH tem
    2:12 no arquivo e 2:28 no LrcRed, mas é a mesma gravação. Sem
    ela, a tolerância de duração continua recusando homônimo.
    ISRC válido dos dois lados manda sozinho: divergente é outra
    gravação (explícita x limpa têm título/artista/álbum iguais e
    ISRCs diferentes) e o nome não reabilita; nome só decide quando
    falta ISRC válido de um dos lados.
    """
    isrc_c = "".join(c for c in str(getattr(candidata, "isrc", "") or "").upper() if c.isalnum())
    isrc_q = "".join(c for c in str(isrc or "").upper() if c.isalnum())
    if re.fullmatch(r"[A-Z]{2}[A-Z0-9]{3}\d{7}", isrc_c) and re.fullmatch(
        r"[A-Z]{2}[A-Z0-9]{3}\d{7}", isrc_q
    ):
        return isrc_c == isrc_q
    titulo_c = _norm_identidade(getattr(candidata, "track", ""))
    artista_c = _norm_identidade(getattr(candidata, "artist", ""))
    album_c = _norm_identidade(getattr(candidata, "album", ""))
    if not (titulo_c and artista_c and album_c):
        return False
    if titulo_c != _norm_identidade(title) or artista_c != _norm_identidade(artist):
        return False
    album_q = _norm_identidade(album)
    if not album_q:
        return False
    if album_c == album_q:
        return True
    # Prefixo só vale p/ sufixo de edição (deluxe/remaster/...):
    # "Álbum (Ao Vivo)" é outra gravação, não identidade forte.
    edicao = {
        "deluxe",
        "remaster",
        "remastered",
        "expanded",
        "anniversary",
        "edition",
        "explicit",
        "clean",
        "version",
        "bonus",
    }
    for maior, menor in ((album_c, album_q), (album_q, album_c)):
        if maior.startswith(menor + " "):
            resto = set(maior[len(menor) + 1 :].split())
            return bool(resto) and all(
                tok in edicao or tok.isdigit() or tok[:-2].isdigit() and tok[-2:] in {"st", "nd", "rd", "th"}
                for tok in resto
            )
    return False


def _base_idioma(valor: Any) -> str:
    texto = str(valor or "").strip().lower().replace("_", "-")
    if texto in ("", "unknown", "und"):
        return ""
    return texto.split("-")[0]


def idiomas_original_traducao(valor: Any) -> tuple[str, str]:
    """``(original, tradução)`` em bases (``es+en`` -> ``("es", "en")``).

    Sem ``+`` não há tradução declarada; ``unknown`` vira vazio (não
    prova idioma nenhum, nunca vira EN chutado).
    """
    partes = str(valor or "").strip().lower().split("+")
    original = _base_idioma(partes[0]) if partes else ""
    traducao = _base_idioma(partes[1]) if len(partes) > 1 else ""
    return original, traducao


def alvo_traducao(settings: Any) -> str:
    """Base do idioma alvo (padrão ausente = pt-BR; explícito fica)."""
    return _base_idioma(getattr(settings, "lyrics_translation_lang", "pt-BR"))


def nivel_traducao(
    idioma: Any,
    *,
    bilingue: bool,
    automatica: bool,
    alvo: str,
    automatica_opt_in: bool = False,
) -> int:
    """Nível na hierarquia de tradução (maior = melhor).

    Alvo humana (5) > alvo automática com opt-in (4) > EN humana (3)
    > outra tradução humana (2) > automática sem opt-in/fora do alvo
    (1) > monolíngue (0). Original já no alvo é completo (5): não
    precisa de tradução. Com o padrão pt-BR lê-se: PT humana > PT
    automática opt-in > EN humana > monolíngue.
    """
    original, traducao = idiomas_original_traducao(idioma)
    if alvo and original == alvo and not bilingue:
        return 5
    if not bilingue:
        return 0
    if alvo and traducao == alvo:
        if not automatica:
            return 5
        return 4 if automatica_opt_in else 1
    if traducao == "en" and not automatica:
        return 3
    if not automatica:
        return 2
    return 1


def nivel_resultado(resultado: Any, settings: Any) -> int:
    """Nível de uma candidata/existente na hierarquia do alvo atual."""
    return nivel_traducao(
        getattr(resultado, "language", ""),
        bilingue=bool(getattr(resultado, "bilingual", False)),
        automatica=bool(getattr(resultado, "traducao_automatica", False)),
        alvo=alvo_traducao(settings),
        automatica_opt_in=bool(getattr(settings, "lyrics_auto_translation", False)),
    )


def traducao_fora_do_alvo(idioma: Any, *, bilingue: bool, alvo: str) -> bool:
    """Bilíngue cuja tradução não é o alvo (ex.: es+en com alvo pt)."""
    original, traducao = idiomas_original_traducao(idioma)
    return bool(bilingue and alvo and traducao and traducao != alvo and original != alvo)


def precisa_upgrade_idioma(
    idioma: Any,
    *,
    bilingue: bool,
    automatica: bool,
    settings: Any,
) -> bool:
    """Existente abaixo do topo da hierarquia: vale buscar upgrade.

    Monolíngue fora do alvo, bilíngue fora do alvo (es+en) e alvo
    automática (pode virar humana) precisam; alvo humana e original
    já no alvo estão completos. Sem alvo explícito (vazio), nada.
    """
    alvo = alvo_traducao(settings)
    if not alvo:
        return False
    original, traducao = idiomas_original_traducao(idioma)
    if original == alvo:
        return False
    if bilingue and not traducao and not automatica:
        # Bilíngue humana sem idioma declarado: não dá p/ provar que
        # está fora do alvo; não busca nem rebaixa no escuro.
        return False
    return (
        nivel_traducao(
            idioma,
            bilingue=bilingue,
            automatica=automatica,
            alvo=alvo,
            automatica_opt_in=bool(getattr(settings, "lyrics_auto_translation", False)),
        )
        < 5
    )


def tem_sincronia(texto: Any) -> bool:
    """Texto LRC traz marca de tempo (``[mm:ss.xx]``) em alguma linha?"""
    return any(_LRC_LINE.match(linha.strip()) for linha in str(texto or "").splitlines())


def ttml_tem_tempos(ttml: Any) -> bool:
    """TTML traz tempos (``begin=``) ou é só texto sem sincronia?"""
    return bool(re.search(r"\bbegin\s*=", str(ttml or "")))


def _linhas_sem_marcas(texto: Any) -> list[str]:
    linhas = []
    for linha in str(texto or "").splitlines():
        limpa = re.sub(r"\[[^\]]*\]|<[^>]*>", " ", linha).strip()
        if limpa and limpa.strip("♪ "):
            linhas.append(limpa)
    return linhas


def _detectar_forte(linhas: list[str]) -> str:
    """Idioma detectado pelo núcleo com evidência forte, ou ``""``.

    Reusa ``detect_language`` do ultra-core (pt/en/es/fr/de/it por
    palavras comuns, com margem) em vez de duplicar a lógica; só
    vale com a evidência mínima que o próprio núcleo exige.
    """
    if not linhas:
        return ""
    try:
        from ultra_core.letras.mxm_traducao import MIN_EVIDENCIA_IDIOMA, detect_language
    except Exception:  # núcleo antigo sem detecção: sem chute novo
        return ""
    idioma, evidencia = detect_language(linhas)
    return idioma if idioma and evidencia >= MIN_EVIDENCIA_IDIOMA else ""


def idioma_real(texto: Any, declarado: Any = "", *, bilingue: bool = False) -> str:
    """Idioma da letra entregue, corrigindo metadado errado do provedor.

    Letra em português rotulada EN (metadado do provedor/Tidal) sai
    PT: detecção forte do texto vence o declarado. Sem evidência
    forte, vale o declarado conhecido; ``unknown`` continua
    ``unknown``, nunca vira EN chutado. Bilíngue (``en+pt`` ou
    principal intercalada original/tradução) confere cada metade
    (linhas pares/ímpares) e só troca a parte com evidência forte;
    se as duas metades forem o mesmo idioma, sai um só.
    """
    bruto = str(declarado or "").strip().lower().replace("_", "-")
    partes = [parte.strip() for parte in bruto.split("+") if parte.strip()]
    linhas = _linhas_sem_marcas(texto)
    if bilingue or len(partes) > 1:
        # Original/tradução dividem o mesmo timestamp; verso sem
        # tradução ocupa uma linha só e inverteria a paridade das
        # seguintes. Agrupa por marca: 1ª linha do grupo é o
        # original, a 2ª é a tradução. Sem marcas, paridade.
        grupos: dict[str, list[str]] = {}
        ordem: list[str] = []
        for linha in str(texto or "").splitlines():
            marca = re.match(r"^\s*(\[\d{1,3}:\d{2}(?:[.:]\d+)?\])\s*(.*)$", linha)
            if not marca or not marca.group(2).strip():
                continue
            if marca.group(1) not in grupos:
                grupos[marca.group(1)] = []
                ordem.append(marca.group(1))
            grupos[marca.group(1)].append(marca.group(2).strip())
        if grupos:
            originais = [grupos[marca][0] for marca in ordem]
            traducoes = [grupos[marca][1] for marca in ordem if len(grupos[marca]) > 1]
        else:
            originais, traducoes = linhas[0::2], linhas[1::2]

        def _com_regiao(detectado: str, declarado_parte: str) -> str:
            # Detecção confirma só o idioma base: variante regional
            # declarada (pt-PT) não é contradita nem apagada.
            if detectado and declarado_parte.split("-")[0] == detectado:
                return declarado_parte
            return detectado or declarado_parte

        original = _detectar_forte(originais)
        if not traducoes and len(partes) > 1:
            # Tradução em campo separado: principal é só o original;
            # detecta ele e preserva a parte declarada da tradução.
            primeira = _com_regiao(original, partes[0])
            if primeira and primeira != partes[1]:
                return f"{primeira}+{partes[1]}"
            return "+".join(partes[:2])
        traducao = _detectar_forte(traducoes)
        primeira = _com_regiao(original, partes[0] if partes else "")
        segunda = _com_regiao(traducao, partes[1] if len(partes) > 1 else "")
        if primeira and segunda and primeira != segunda:
            return f"{primeira}+{segunda}"
        return primeira or segunda or "unknown"
    detectado = _detectar_forte(linhas)
    if detectado:
        if partes and partes[0].split("-")[0] == detectado:
            return partes[0]
        return detectado
    if partes and partes[0] != "unknown":
        return partes[0]
    return "unknown"


def idioma_para_ttml(codigo: Any) -> str:
    """Código p/ ``xml:lang`` do TTML: PT sai ``pt-BR`` (nunca ``en``).

    Português sem região detectado/declarado é o brasileiro do
    Eduardo (``pt-BR``); região/script já declarados ficam; outros
    idiomas ficam como estão (``en`` continua ``en``) e desconhecido
    continua vazio, sem chute.
    """
    texto = str(codigo or "").strip().lower().replace("_", "-")
    if not texto or texto == "unknown":
        return ""
    if texto == "pt":
        return "pt-br"
    return texto


def duracao_cabe(texto: Any, duration: Any, duracao_candidata: Any = None) -> bool:
    """Candidata cabe na duração da faixa (não é outra versão)?

    Reusa ``lrc_fits_duration`` do núcleo (último verso até o fim da
    faixa + folga de 5 s) e, quando a candidata traz duração própria
    nos metadados, exige a mesma tolerância do núcleo p/ duração de
    candidata (4 s, ``DURATION_TOLERANCE_S``). Sem duração conhecida
    dos dois lados, não há o que reprovar.
    """
    try:
        faixa = float(duration or 0)
    except (TypeError, ValueError):
        faixa = 0.0
    if faixa <= 0:
        return True
    try:
        candidata = float(duracao_candidata or 0)
    except (TypeError, ValueError):
        candidata = 0.0
    if candidata > 0 and abs(candidata - faixa) > 4:
        return False
    try:
        from ultra_core.letras.engine import lrc_fits_duration
    except Exception:  # núcleo antigo: sem validação nova, sem erro
        return True
    return bool(lrc_fits_duration(texto or "", faixa))


def tem_marca_traducao_automatica(texto: Any) -> bool:
    """O texto (COMMENT/fonte) marca tradução automática?"""
    return MARCA_TRADUCAO_AUTOMATICA in str(texto or "").casefold()


def candidata_traducao_automatica(candidata: Any) -> bool:
    """Candidata do núcleo é tradução automática (atributo ou fonte)?

    O ultra-core novo pode sinalizar por atributo ou já trazer a marca
    na fonte; os dois jeitos valem, e o núcleo antigo (sem o recurso)
    simplesmente nunca marca.
    """
    for nome in (
        "traducao_automatica",
        "auto_translation",
        "automatic_translation",
        "lyrics_auto_translation",
    ):
        if bool(getattr(candidata, nome, False)):
            return True
    if str(getattr(candidata, "translation_kind", "") or "").strip().lower() in (
        "automatica",
        "automática",
        "automatic",
    ):
        return True
    return tem_marca_traducao_automatica(getattr(candidata, "source", ""))


_LRC_TIMESTAMP = re.compile(r"\[(\d{2,}):(\d{2})\.(\d+)\]")


def normalizar_lrc(lrc_text: str) -> str:
    """LRC no formato canônico do núcleo (``_normalize_lrc`` da engine).

    Toda marca vira ``[mm:ss.mmm]`` (marcas múltiplas na linha ficam);
    linha sem marca sai como veio (sem espaço no fim). É o formato do
    arquivo ``.lrc`` do qobuz -- a tag LYRICS guarda o texto da fonte.
    """
    if not lrc_text:
        return lrc_text
    normalizadas = []
    for raw_line in lrc_text.splitlines():
        line = raw_line.rstrip()
        matches = list(_LRC_TIMESTAMP.finditer(line))
        if not matches:
            normalizadas.append(line)
            continue
        timestamps = []
        for match in matches:
            ms = (
                int(match.group(1)) * 60000
                + int(match.group(2)) * 1000
                + int(match.group(3).ljust(3, "0")[:3])
            )
            timestamps.append(f"[{ms // 60000:02d}:{(ms % 60000) / 1000:06.3f}]")
        text = _LRC_TIMESTAMP.sub("", line).lstrip()
        normalizadas.append("".join(timestamps) + text)
    return "\n".join(normalizadas)


def destinos_de_settings(settings: Any):
    """Destinos formato x local do settings (None = nenhum destino).

    Settings completo expõe ``destinos_letra()``; objeto duck-typed
    (testes) cai na matriz do núcleo a partir dos atributos, com o
    legado ``lyrics_ttml`` migrando p/ ambos/ambos e os booleanos
    legados ``embed_lyrics``/``save_lrc`` valendo quando formato/local
    estão no padrão. Valor inválido levanta ``ValueError`` claro.
    """
    metodo = getattr(settings, "destinos_letra", None)
    if callable(metodo):
        return metodo()
    from ultra_core.letras.provedores import destinos_letra

    formato = getattr(settings, "lyrics_format", None)
    local = getattr(settings, "lyrics_location", None)
    if formato is None and local is None:
        embed = getattr(settings, "embed_lyrics", None)
        save = getattr(settings, "save_lrc", None)
        if embed is not None or save is not None:
            if embed is False and save is False:
                return None
            local = "ambos" if (embed is not False and save) else "arquivo" if embed is False else "embutida"
    return destinos_letra(
        formato,
        local,
        lyrics_ttml_legado=bool(getattr(settings, "lyrics_ttml", False))
        and formato is None
        and local is None,
    )


def _estruturada_de_texto(texto: str, language: str = "", traducao_automatica: bool = False):
    """Estruturada inequívoca do LRC (ou None), como o núcleo deriva."""
    if not texto:
        return None
    try:
        from ultra_core.letras.ttml import derivar_de_principal, letra_de_lrcs
    except Exception:  # núcleo antigo sem TTML: sem destino TTML
        return None
    tipo = "automatica" if traducao_automatica else ""
    derivada = derivar_de_principal(texto, idioma=language or "", tipo_traducao=tipo)
    if derivada is not None:
        return derivada
    idioma = str(language or "").split("+")[0]
    return letra_de_lrcs(texto, idioma_original=idioma)


def _ttml_raiz_idioma(ttml: str, codigo_xml: str) -> str:
    """``xml:lang`` do elemento raiz ``<tt>`` (insere se ausente).

    Só a raiz: o ``xml:lang`` da tradução fica intacto, mesmo quando
    é o primeiro atributo do documento.
    """
    abertura = re.search(r"<tt\b[^>]*>", ttml or "")
    if not abertura:
        return ttml
    trecho = abertura.group(0)
    if 'xml:lang="' in trecho:
        novo = re.sub(r'xml:lang="[^"]*"', f'xml:lang="{codigo_xml}"', trecho, count=1)
    else:
        novo = trecho[:-1] + f' xml:lang="{codigo_xml}">'
    return ttml[: abertura.start()] + novo + ttml[abertura.end() :]


_SINCRONIA_PALAVRA = re.compile(r"<\d{1,3}:\d{2}(?:[.:]\d+)?>")


def remover_sincronia_palavra(texto: Any) -> str:
    """LRC linha por linha: tira ``<mm:ss.xx>`` de palavra/letra.

    O Neutron só reconhece LRC por linha; sincronização por palavra
    (ou por letra) só fica com ``lyrics_word_sync=true`` explícito.
    Os timestamps de linha ``[mm:ss.xx]`` ficam intactos.
    """
    return _SINCRONIA_PALAVRA.sub("", str(texto or ""))


def tem_sincronia_palavra(texto: Any) -> bool:
    """Texto traz marcas ``<mm:ss.xx>`` de sincronização por palavra?"""
    return bool(_SINCRONIA_PALAVRA.search(str(texto or "")))


def _linhas_lrc(texto: Any, *, aplicar_deslocamento: bool = True) -> list[tuple[int, str]]:
    """``[(ms, texto)]`` das linhas sincronizadas úteis do LRC."""
    linhas: list[tuple[int, str]] = []
    deslocamento = 0
    m_offset = re.search(r"^\[offset:\s*([+-]?\d+)\]", str(texto or ""), re.M)
    if m_offset:
        deslocamento = int(m_offset.group(1))
    for bruta in str(texto or "").splitlines():
        linha = remover_sincronia_palavra(bruta).strip()
        marca = re.match(r"^\[(\d{1,3}):(\d{2})(?:[.:](\d+))?\]\s*(.*)$", linha)
        if not marca or not marca.group(4).strip():
            continue
        fracao = (marca.group(3) or "0").ljust(3, "0")[:3]
        ms = int(marca.group(1)) * 60000 + int(marca.group(2)) * 1000 + int(fracao)
        if aplicar_deslocamento:
            ms = max(0, ms + deslocamento)
        linhas.append((ms, marca.group(4).strip()))
    return linhas


def principal_bilingue_intercalada(texto: Any) -> bool:
    """Principal já é LRC intercalada (original+tradução, mesmo tempo)?

    É o formato que o Neutron lê. Principal só original com a
    tradução em campo separado/TTML/sidecar devolve ``False``: ela
    ainda precisa ser convertida, mesmo declarada bilíngue.
    """
    grupos: dict[int, int] = {}
    # A detecção de tradução deve comparar tempos escritos no LRC.
    # O offset é uma correção global, e o clamp em zero não pode fazer
    # duas linhas monolíngues de instantes distintos parecerem pareadas.
    for ms, _texto in _linhas_lrc(texto, aplicar_deslocamento=False):
        grupos[ms] = grupos.get(ms, 0) + 1
    return bool(grupos) and any(n == 2 for n in grupos.values()) and all(n <= 2 for n in grupos.values())


def _estruturada_forcada_campo(principal: str, campo: str, idioma: str, idioma_traducao: str, tipo: str):
    """``--force``: campo com timestamps diferentes pareia por ordem.

    Só quando o número de linhas úteis é o mesmo dos dois lados --
    pareamento inequívoco, tradução recebe o timestamp do original
    correspondente. Contagem divergente não troca versos: ``None``.
    """
    originais = _linhas_lrc(principal)
    traducoes = _linhas_lrc(campo)
    if not originais or len(originais) != len(traducoes):
        return None
    try:
        from ultra_core.letras.ttml import LetraEstruturada, LinhaLetra
    except Exception:
        return None
    return LetraEstruturada(
        linhas=tuple(
            LinhaLetra(texto=texto, inicio_ms=ms, traducao=traducao)
            for (ms, texto), (_ms_traducao, traducao) in zip(originais, traducoes, strict=True)
        ),
        idioma_original=str(idioma or "").split("+")[0],
        idioma_traducao=idioma_traducao,
        tipo_traducao=tipo,
        traducao_completa=True,
    )


def estruturada_de_existentes(
    principal: str = "",
    *,
    campo: str = "",
    campo_nome: str = "",
    ttml: str = "",
    sidecar_lrc: str = "",
    idioma: str = "",
    tipo_traducao: str = "",
    forcar: bool = False,
):
    """Estruturada do que já está gravado, sem rede e sem rebaixar.

    Ordem: principal+campo (timestamp exato; com ``forcar``, também
    timestamps diferentes pareados por ordem), TTML bilíngue,
    sidecar ``.lrc`` bilíngue intercalado e, por fim, a principal
    como está. É o que converte a principal monolíngue com tradução
    só em campo/TTML/sidecar para a intercalada do Neutron.
    """
    try:
        from ultra_core.letras.ttml import derivar_de_principal, idioma_do_campo, letra_de_ttml
    except Exception:
        return None
    idioma_traducao = idioma_do_campo(campo_nome) if campo_nome else ""
    if "+" in str(idioma or "") and not idioma_traducao:
        idioma_traducao = str(idioma).split("+")[-1]
    if principal and principal_bilingue_intercalada(principal):
        derivada = derivar_de_principal(
            principal, idioma=idioma, tipo_traducao=tipo_traducao, idioma_traducao=idioma_traducao
        )
        if derivada is not None and derivada.bilingue:
            return derivada
    if principal and campo:
        derivada = derivar_de_principal(
            principal,
            idioma=idioma,
            tipo_traducao=tipo_traducao,
            traducao=campo,
            idioma_traducao=idioma_traducao,
        )
        if derivada is not None and derivada.bilingue:
            return derivada
        if forcar:
            forcada = _estruturada_forcada_campo(
                principal, campo, idioma, idioma_traducao or "pt", tipo_traducao
            )
            if forcada is not None:
                return forcada
    if ttml:
        try:
            derivada = letra_de_ttml(ttml, idioma_traducao=idioma_traducao, tipo_traducao=tipo_traducao)
        except Exception:
            derivada = None
        if derivada is not None and derivada.bilingue and derivada.sincronizada:
            return derivada
    if sidecar_lrc and principal_bilingue_intercalada(sidecar_lrc):
        cabecalho = re.search(r"^\[la:([^\]]+)\]", sidecar_lrc, flags=re.MULTILINE)
        idioma_sidecar = cabecalho.group(1).strip() if cabecalho else idioma
        derivada = derivar_de_principal(sidecar_lrc, idioma=idioma_sidecar, tipo_traducao=tipo_traducao)
        if derivada is not None and derivada.bilingue:
            return derivada
    if principal:
        return derivar_de_principal(
            principal,
            idioma=idioma,
            tipo_traducao=tipo_traducao,
            traducao=campo or None,
            idioma_traducao=idioma_traducao,
        )
    if ttml:
        try:
            return letra_de_ttml(ttml, idioma_traducao=idioma_traducao, tipo_traducao=tipo_traducao)
        except Exception:
            return None
    return None


def _principal_com_palavras(estruturada: Any) -> str:
    """Principal intercalada preservando word-sync explícito."""
    linhas: list[str] = []
    for linha in getattr(estruturada, "linhas", ()) or ():
        if not linha.texto or linha.inicio_ms is None:
            continue
        marca = f"[{linha.inicio_ms // 60000:02d}:{(linha.inicio_ms % 60000) / 1000:06.3f}]"
        palavras = getattr(linha, "palavras", ()) or ()
        if palavras:
            partes = []
            for palavra in palavras:
                if palavra.inicio_ms is not None:
                    partes.append(
                        f"<{palavra.inicio_ms // 60000:02d}:{(palavra.inicio_ms % 60000) / 1000:06.3f}>"
                    )
                partes.append(palavra.texto)
                if palavra.espaco_apos:
                    partes.append(" ")
            texto = "".join(partes).strip() or linha.texto
        else:
            texto = linha.texto
        linhas.append(f"{marca}{texto}")
        if linha.traducao and estruturada.bilingue:
            linhas.append(f"{marca}{linha.traducao}")
    return "\n".join(linhas)


def _completar_resultado(
    resultado: "ResultadoLetra", estruturada: Any = None, *, word_sync: bool = False
) -> "ResultadoLetra":
    """Preenche ttml/campo_traducao da estruturada (sem inventar).

    O idioma gravado (COMMENT, ``LYRICS_LANG``, ``[la:]``, campo
    ``LYRICS-<LANG>`` e ``xml:lang`` do TTML) é o da letra entregue:
    metadado do provedor que contradiz detecção forte do texto é
    corrigido aqui, no ponto central de download e retroativo.
    """
    if resultado.lrc and not word_sync:
        # Padrão linha por linha (Neutron): candidata/existente com
        # sincronização por palavra/letra perde as marcas <...>.
        resultado.lrc = remover_sincronia_palavra(resultado.lrc)
    if resultado.plain:
        resultado.plain = remover_sincronia_palavra(resultado.plain)
    texto_entregue = resultado.lrc or resultado.plain
    if texto_entregue:
        resultado.language = idioma_real(texto_entregue, resultado.language, bilingue=resultado.bilingual)
    if estruturada is not None:
        linhas = list(getattr(estruturada, "linhas", ()) or ())
        originais = [str(getattr(linha, "texto", "") or "") for linha in linhas]
        traducoes = [str(getattr(linha, "traducao", "") or "") for linha in linhas]
        detectado_original = _detectar_forte([linha for linha in originais if linha.strip()])
        detectado_traducao = _detectar_forte([linha for linha in traducoes if linha.strip()])
        try:
            original = idioma_para_ttml(detectado_original or getattr(estruturada, "idioma_original", ""))
            traducao = idioma_para_ttml(detectado_traducao or getattr(estruturada, "idioma_traducao", ""))
            if original:
                object.__setattr__(estruturada, "idioma_original", original)
            if traducao:
                object.__setattr__(estruturada, "idioma_traducao", traducao)
        except (AttributeError, TypeError):
            pass
    if estruturada is None and resultado.lrc:
        estruturada = _estruturada_de_texto(resultado.lrc, resultado.language, resultado.traducao_automatica)
        if estruturada is not None:
            try:
                original = idioma_para_ttml(getattr(estruturada, "idioma_original", ""))
                traducao = idioma_para_ttml(getattr(estruturada, "idioma_traducao", ""))
                if original:
                    object.__setattr__(estruturada, "idioma_original", original)
                if traducao:
                    object.__setattr__(estruturada, "idioma_traducao", traducao)
            except (AttributeError, TypeError):
                pass
    if estruturada is not None and getattr(estruturada, "sincronizada", False):
        try:
            from ultra_core.letras.ttml import renderizar_ttml, texto_principal_lrc

            resultado.ttml = renderizar_ttml(estruturada)
            if getattr(estruturada, "bilingue", False):
                # Principal é a intercalada (mesmo timestamp original/
                # tradução), nunca só o original com a tradução apenas
                # no campo separado -- o Neutron ignora o campo.
                resultado.bilingual = True
                resultado.lrc = (
                    _principal_com_palavras(estruturada) if word_sync else texto_principal_lrc(estruturada)
                )
                resultado.plain = "\n".join(
                    parte
                    for linha in estruturada.linhas
                    for parte in (linha.texto, linha.traducao if estruturada.bilingue else None)
                    if parte
                )
                if "+" not in str(resultado.language or ""):
                    original = str(getattr(estruturada, "idioma_original", "") or "").split("-")[0]
                    traducao = str(getattr(estruturada, "idioma_traducao", "") or "").split("-")[0]
                    if original and traducao and original != traducao:
                        resultado.language = f"{original}+{traducao}"
                resultado.language = idioma_real(resultado.lrc, resultado.language, bilingue=True)
            elif not resultado.lrc:
                resultado.lrc = (
                    _principal_com_palavras(estruturada) if word_sync else texto_principal_lrc(estruturada)
                )
        except Exception:
            resultado.ttml = resultado.ttml or ""
        campo = getattr(estruturada, "campo_traducao", None)
        texto = estruturada.texto_traducao() if hasattr(estruturada, "texto_traducao") else None
        if campo and texto:
            resultado.campo_traducao = str(campo)
            resultado.texto_traducao = remover_sincronia_palavra(str(texto))
    elif resultado.ttml and texto_entregue:
        # TTML já renderizado pelo provedor com xml:lang errado
        # (PT como "en"): a raiz passa a dizer o idioma entregue.
        raiz = idioma_para_ttml(str(resultado.language or "").split("+")[0])
        if raiz:
            from ultra_core.letras.ttml import idioma_para_xml

            resultado.ttml = _ttml_raiz_idioma(resultado.ttml, idioma_para_xml(raiz))
    return resultado


def linha_comentario_letra(
    source: str,
    *,
    synced: bool,
    language: str = "",
    bilingual: bool = False,
    traducao_automatica: bool = False,
    campo_traducao: str = "",
    ttml_embutido: bool = False,
    ttml_arquivo: bool = False,
) -> str:
    """Linha "Letra: ..." do COMMENT, com idioma quando conhecido.

    Sincronizada usa a linha do núcleo (``build_line``, a do qobuz:
    "Letra: X (sincronizada, bilíngue EN+PT)"); plana mantém o recado
    "sem sincronia" do tidal, com o idioma ao lado quando há. Tradução
    automática (Google Tradutor web não oficial, opt-in) é marcada com
    ``tradução automática`` na própria linha, uma vez só, p/ o
    retroativo saber que ela não conta como tradução humana.
    """
    idioma = str(language or "").strip()
    if idioma.lower() == "unknown":
        idioma = ""
    if synced:
        from ultra_core.letras.comentario import build_line  # noqa: PLC0415

        try:
            linha = build_line(
                source,
                bilingual=bilingual,
                language=idioma or None,
                campo_traducao=campo_traducao or None,
                ttml_embutido=ttml_embutido,
                ttml_arquivo=ttml_arquivo,
            )
        except TypeError:  # núcleo antigo sem os destinos no COMMENT
            linha = build_line(source, bilingual=bilingual, language=idioma or None)
    else:
        detalhe = "sem sincronia" + (f", {idioma.upper()}" if idioma else "")
        linha = f"Letra: {source} ({detalhe})"
    if (traducao_automatica or tem_marca_traducao_automatica(source)) and not tem_marca_traducao_automatica(
        linha
    ):
        if linha.endswith(")"):
            linha = f"{linha[:-1]}, {MARCA_TRADUCAO_AUTOMATICA})"
        else:
            linha = f"{linha} ({MARCA_TRADUCAO_AUTOMATICA})"
    return linha


def conteudo_arquivo_lrc(
    synced: str, source: str = "", language: str = "", traducao_automatica: bool = False
) -> str:
    """Conteúdo do ``.lrc``: cabeçalho ``[by:]``/``[la:]`` + LRC normalizado.

    Mesmo desenho do ``_save_lrc_file`` do núcleo (o arquivo do qobuz):
    fonte e idioma no cabeçalho -- idioma desconhecido sai "unknown",
    como nas candidatas Musixmatch/LRCLIB de lá -- e marcas canônicas.
    Tradução automática marca a fonte no ``[by:]`` p/ o retroativo
    reconhecer o ``.lrc`` mesmo sem letra embutida e nunca rebaixá-lo.
    """
    cabecalho = []
    if source:
        fonte = source
        if traducao_automatica and not tem_marca_traducao_automatica(fonte):
            fonte = f"{fonte} ({MARCA_TRADUCAO_AUTOMATICA})"
        cabecalho.append(f"[by:{fonte}]")
    cabecalho.append(f"[la:{language or 'unknown'}]")
    return "\n".join(cabecalho) + "\n" + normalizar_lrc(synced)


class _TerminalTidal:
    """Adapta o ``ui`` do tidal ao contrato de terminal da engine.

    É o terminal do ultra-core (mesmo desenho do qobuz): ``tagged_lines``
    anota o resultado da letra no bloco atômico do paralelo e vira ramo
    ``├─`` no sequencial, com o índice da faixa. A busca roda com
    ``quiet=True`` (quem imprime o resultado é o downloader), então isto
    aparece nas linhas de erro da engine e na anotação da vista.
    """

    print_lock = ui.print_lock
    tree_last = staticmethod(ui.tree_last)
    tree_mid = staticmethod(ui.tree_mid)
    join_meta = staticmethod(ui.join_meta)
    tail = staticmethod(ui.tail)
    tagged_lines = staticmethod(ui.tagged_lines)


def opcoes_de_settings(settings: Any) -> Any:
    """Mapeia a configuração do tidal para o ``OpcoesLetra`` do núcleo.

    Padrões: todos os provedores, sem sync por palavra e tradução para
    português (mesmos padrões do qobuz-dl-ultra). Nome de provedor inválido
    no config.ini não derruba o download: volta para "todos" com aviso.

    ``lyrics_auto_translation`` (opt-in) NÃO entra como kwarg: núcleo
    anterior ao 0.10 não conhece o campo e o ``OpcoesLetra`` dele é
    frozen sem esse atributo -- kwarg novo seria ``TypeError`` e
    ``setattr`` comum, ``FrozenInstanceError``. O objeto é construído
    como sempre e o atributo é posto com ``object.__setattr__`` (vale
    p/ frozen com ou sem o campo); se nem assim couber (slots sem o
    campo), o recurso só fica indisponível naquele núcleo, sem
    derrubar nada. O ultra-core >=0.10 lê o atributo.
    """
    from ultra_core.letras.provedores import OpcoesLetra

    try:
        provedores = normalizar_provedores_tidal(getattr(settings, "lyrics_providers", "") or "")
    except ValueError as exc:
        logger.warning("lyrics_providers inválido (%s); usando todos", exc)
        provedores = ()
    destinos = destinos_de_settings(settings)
    from tidal_dl.letras.layout import resolver_layout

    try:
        layout = resolver_layout(settings)
    except ValueError:
        layout = "juntas"
    desejados: dict[str, Any] = {
        "lyrics_providers": provedores,
        "lyrics_word_sync": bool(getattr(settings, "lyrics_word_sync", False)),
        "lyrics_translation_lang": str(getattr(settings, "lyrics_translation_lang", "pt-BR") or ""),
        "lyrics_auto_translation": bool(getattr(settings, "lyrics_auto_translation", False)),
        "only_synced_lyrics": so_sincronizada(settings),
        # Layout nos dois nomes: núcleo novo pode ler a chave, o
        # anterior a compat booleana; só entra o que ele declara.
        "lyrics_translation_layout": layout,
        "lyrics_separate_translation": layout == "separadas",
    }
    if destinos is not None:
        desejados["lyrics_format"] = destinos.formato
        desejados["lyrics_location"] = destinos.local
    try:
        from tidal_dl.nucleo.diario import ENV_DIARIO, diario_tidal, pasta_config_tidal

        desejados["diario_erros"] = diario_tidal()
        desejados["diario_erros_pasta_config"] = pasta_config_tidal
        desejados["diario_erros_env"] = ENV_DIARIO
    except Exception:
        pass
    # Clones desencontrados: kwarg que o OpcoesLetra instalado não
    # declara nunca é passado (TypeError); vira atributo à parte,
    # lido por quem conhece e ignorado por quem não conhece.
    aceitos = _kwargs_aceitos(OpcoesLetra, desejados)
    opcoes = OpcoesLetra(**aceitos)
    for nome, valor in desejados.items():
        if nome not in aceitos:
            try:
                object.__setattr__(opcoes, nome, valor)
            except (AttributeError, TypeError):
                pass
    return opcoes


def _traduzir_env_mxm() -> None:
    """TIDAL_DL_MXM_TRADUCAO/ISRC valem como ULTRA_CORE_MXM_* na engine.

    A engine do núcleo lê ULTRA_CORE_MXM_* (e o nome antigo do qobuz);
    sem isto, o prefixo deste programa não teria efeito. O nome do núcleo,
    se já estiver no ambiente, manda.
    """
    import os

    for sufixo in ("MXM_TRADUCAO", "MXM_ISRC"):
        valor = os.environ.get(f"TIDAL_DL_{sufixo}")
        if valor is not None:
            os.environ.setdefault(f"ULTRA_CORE_{sufixo}", valor)


def _criar_engine(settings: Any = None, session: Any = None) -> Any:
    """Engine do núcleo com o Tidal como primeiro provedor da cascata.

    Limitação do ultra-core 0.1: não há ponto de extensão público para
    provedor externo nem modo "só buscar, sem gravar". A composição usa
    subclasse (``_provider_tidal`` + tabelas da cascata) e captura a
    candidata em ``_deliver``; sugestão para o ultra-core 0.2 é uma API
    pública de provedor inicial e de busca sem gravação.
    """
    _traduzir_env_mxm()
    from ultra_core.letras.engine import LyricsCandidate, LyricsEngine

    class _EngineTidal(LyricsEngine):
        # As tabelas são montadas em tempo de execução a partir das do núcleo.
        # Tidal primeiro; o provedor "qobuz" do núcleo sai (sem resposta do
        # Qobuz ele nunca entrega nada neste programa).
        PROVIDERS: tuple[str, ...] = ("_provider_tidal",) + tuple(
            nome for nome in LyricsEngine.PROVIDERS if nome != "_provider_qobuz"
        )
        PROVIDER_RANKS = {
            **LyricsEngine.PROVIDER_RANKS,
            "_provider_tidal": LyricsEngine.PROVIDER_RANKS["_provider_qobuz"],
        }
        PROVIDER_LABELS = {**LyricsEngine.PROVIDER_LABELS, "_provider_tidal": "Tidal"}
        # Com tradução pedida, a letra sincronizada do Tidal fica de reserva
        # enquanto as fontes que traduzem tentam a versão bilíngue (mesmo
        # papel do provedor Qobuz no qobuz-dl-ultra).
        TRANSLATION_SEEKERS: tuple[str, ...] = ("_provider_tidal",) + tuple(
            nome for nome in LyricsEngine.TRANSLATION_SEEKERS if nome != "_provider_qobuz"
        )
        TRANSLATING_PROVIDERS: tuple[str, ...] = tuple(
            nome for nome in LyricsEngine.TRANSLATING_PROVIDERS if nome != "_provider_qobuz"
        )

        def _inject_metadata(self, *args: Any, **kwargs: Any) -> Any:
            # Compat. núcleo publicado (<=0.10.8) sem guarda em
            # `self.settings.lyrics_word_sync` (igual qobuz/deezer):
            # sem instância completa, padrão linha por linha.
            if getattr(self, "settings", None) is None:
                shim = object.__new__(_EngineTidal)
                shim.settings = types.SimpleNamespace(lyrics_word_sync=False)
                shim.terminal = _TerminalTidal
                return LyricsEngine._inject_metadata(shim, *args, **kwargs)
            return super()._inject_metadata(*args, **kwargs)

        def __init__(self, opcoes: Any) -> None:
            # Layout sincronizado nos dois nomes (chave nova e compat
            # booleana), layout explícito vencendo; só-sincronizada
            # nunca reabre plana por settings antiga.
            try:
                from tidal_dl.letras.layout import resolver_layout

                layout = resolver_layout(opcoes)
                object.__setattr__(opcoes, "lyrics_translation_layout", layout)
                object.__setattr__(opcoes, "lyrics_separate_translation", layout == "separadas")
                object.__setattr__(opcoes, "only_synced_lyrics", True)
            except Exception:
                pass
            # Só kwargs que o núcleo instalado declara: clone novo x
            # velho não quebra na construção.
            kwargs_engine = _kwargs_aceitos(
                LyricsEngine.__init__,
                {
                    "session": session,
                    "settings": opcoes,
                    "user_agent": (
                        f"tidal-dl-ultra/{__version__} (https://github.com/kaduvercosa/tidal-dl-ultra)"
                    ),
                    "terminal": _TerminalTidal,
                    "diario_erros": getattr(opcoes, "diario_erros", None),
                },
            )
            super().__init__(**kwargs_engine)
            # Resposta do Tidal e candidata da busca corrente, por
            # thread: downloads paralelos (inclusive o prefetch de
            # letra junto ao download) compartilham a engine sem
            # misturar resposta nem candidata entre faixas.
            self._local = threading.local()

        @property
        def candidata(self) -> Any:
            return getattr(self._local, "candidata", None)

        @candidata.setter
        def candidata(self, valor: Any) -> None:
            self._local.candidata = valor

        def _provider_tidal(self, query: Any) -> Any:
            lrc = synced_lyrics(getattr(self._local, "resposta", None) or {})
            if not lrc:
                return None
            if not duracao_cabe(lrc, getattr(self._local, "duration", 0)):
                # Fora da duração = outra versão: ausência desta
                # fonte, p/ a cascata seguir às próximas (LrcRed...).
                return None
            # A API do Tidal não informa o idioma: detecta do texto
            # (PT sai PT, não unknown nem EN chutado) p/ a cascata
            # não traduzir PT->PT nem rotular errado.
            return LyricsCandidate(lrc, "Tidal", True, language=idioma_real(lrc))

        def _deliver(  # noqa: ANN001, ANN202
            self,
            file_path,
            candidate,
            result,
            embed_lyrics=True,
            save_lrc=False,
            dry_run=False,
            save_ttml=False,
            destinos=None,
            lyrics_separate_translation=None,
            lyrics_translation_layout=None,
            forcar=False,
            **kwargs: Any,
        ):
            # Só captura: quem grava (tags/sidecars) é o fluxo do tidal.
            # Contrato de clones desencontrados: núcleo novo passa
            # lyrics_separate_translation/forcar (e amanhã outro nome)
            # por nome; núcleo velho passa só o básico. **kwargs
            # absorve o futuro sem TypeError -- era o erro da foto
            # (unexpected keyword) com a candidata sumindo e a linha
            # saindo como concluída. Layout: chave explícita vence a
            # compat booleana, que vence destinos/settings.
            _ = (file_path, dry_run, forcar, kwargs)
            layout = str(lyrics_translation_layout or "").strip().lower()
            if layout not in ("juntas", "separadas"):
                layout = (
                    "separadas"
                    if (
                        lyrics_separate_translation
                        if lyrics_separate_translation is not None
                        else getattr(destinos, "traducao_separada", False)
                    )
                    else "juntas"
                )
            result["lyrics_translation_layout"] = layout
            result["lyrics_separate_translation"] = layout == "separadas"
            self.candidata = candidate
            result["synchronized"] = candidate.synchronized
            result["bilingual"] = candidate.bilingual
            result["traducao_automatica"] = candidata_traducao_automatica(candidate)
            result["language"] = candidate.language
            if destinos is not None:
                result["embedded_lrc"] = bool(destinos.lrc_embutida)
                result["embedded_ttml"] = bool(destinos.ttml_embutida)
                result["embedded"] = bool(destinos.lrc_embutida or destinos.ttml_embutida)
                result["saved_external"] = bool(destinos.lrc_arquivo)
                result["saved_ttml"] = bool(destinos.ttml_arquivo)
                result["lyrics_format"] = destinos.formato
                result["lyrics_location"] = destinos.local
            else:
                result["embedded"] = bool(embed_lyrics)
                result["saved_external"] = bool(save_lrc)
                result["saved_ttml"] = bool(save_ttml)
            result["success"] = True
            result["source"] = candidate.source
            return True

        def buscar(
            self,
            resposta_tidal: Any,
            artist: str,
            title: str,
            album: str,
            isrc: str = "",
            duration: int = 0,
            on_provider: Any = None,
            upc: str = "",
            forcar: bool = False,
        ) -> Any:
            """Roda a cascata e devolve a candidata (ou None), sem gravar.

            ``network_budget`` de 15 s por fonte (igual ao qobuz, sem
            teto total) e ``on_provider`` (rótulo da fonte corrente,
            p/ a linha viva mostrar onde a busca está) só entram se a
            assinatura do núcleo instalado aceita: com núcleo antigo
            os argumentos novos são descartados, sem erro.
            """
            self._local.resposta = resposta_tidal or {}
            self._local.duration = duration
            self.candidata = None
            try:
                destinos = destinos_de_settings(self.settings)
                from tidal_dl.letras.layout import resolver_layout

                try:
                    layout = resolver_layout(self.settings)
                except Exception:
                    layout = "juntas"
                desejados: dict[str, Any] = {
                    "isrc": isrc or None,
                    "duration": duration or None,
                    "quiet": True,
                    "network_budget": LYRICS_NETWORK_BUDGET,
                    # Layout nos dois nomes; só entra o que o núcleo
                    # instalado declara (clone novo x velho).
                    "lyrics_translation_layout": layout,
                    "lyrics_separate_translation": layout == "separadas",
                }
                if destinos is not None:
                    desejados["lyrics_format"] = destinos.formato
                    desejados["lyrics_location"] = destinos.local
                if upc:
                    desejados["upc"] = upc
                if on_provider is not None:
                    desejados["on_provider"] = on_provider
                if forcar:
                    desejados["forcar"] = True
                # Sem fallback por TypeError: ele mascarava erro de
                # contrato dentro da cascata e repetia a busca. O
                # filtro por assinatura é o contrato, igual ao qobuz.
                extras = _kwargs_aceitos(self.fetch_and_inject, desejados)
                self.fetch_and_inject("", artist, title, album, **extras)
            finally:
                self._local.resposta = {}
            return self.candidata

    return _EngineTidal(opcoes_de_settings(settings))


def sessao_com_proxy(proxy: str) -> Any:
    """Cliente HTTP síncrono com proxy, p/ injetar na engine do núcleo.

    A engine aceita ``session=`` injetável (``httpx.Client``); sem injeção
    ela cria a própria sessão e o ``--proxy``/config do tidal não valia na
    cascata de letras -- era o bug. httpx >= 0.26 usa ``proxy=``; versões
    antigas, ``proxies=`` (mesmo cuidado de ``net.HttpxBackend``).
    """
    import httpx  # noqa: PLC0415 - import tardio de propósito

    try:
        return httpx.Client(proxy=proxy, follow_redirects=True, timeout=30.0)
    except TypeError:
        kwargs: dict[str, Any] = {"proxies": proxy}
        return httpx.Client(follow_redirects=True, timeout=30.0, **kwargs)


class BuscadorLetras:
    """Composição Tidal + cascata do núcleo (+ reserva plana antiga).

    Uma instância por downloader/comando: a engine (sessão HTTP síncrona do
    núcleo) é criada na primeira busca com fallback e reutilizada; a busca
    roda em thread separada para não travar o loop assíncrono.

    ``proxy`` explícito vence; sem ele vale o proxy efetivo do config
    (``settings.proxy``/ambiente, via ``net.proxy_efetivo``). Com proxy, a
    engine recebe uma sessão ``httpx.Client`` já configurada; sem proxy,
    a sessão padrão do núcleo (que respeita o ambiente por conta própria).
    """

    def __init__(
        self,
        settings: Any = None,
        http: Any = None,
        engine: Any = None,
        proxy: str = "",
    ):
        self.settings = settings
        self.http = http
        self._engine = engine
        self._engine_injetada = engine is not None
        self._engine_en: Any = None
        self._sessao: Any = None
        if proxy:
            self.proxy = proxy
        elif settings is not None:
            from tidal_dl.rede.net import proxy_efetivo  # noqa: PLC0415

            self.proxy = proxy_efetivo(settings)
        else:
            self.proxy = ""
        self._musixmatch = MusixmatchClient(http) if http is not None else None

    def _engine_ou_cria(self) -> Any:
        if self._engine is None:
            if self.proxy:
                self._sessao = sessao_com_proxy(self.proxy)
            self._engine = _criar_engine(self.settings, session=self._sessao)
        return self._engine

    def _engine_reserva_en(self) -> Any:
        """Engine da cascata reserva fora do alvo (tradução EN humana).

        Mesma configuração, só o alvo vira ``en`` e a automática
        desliga (reserva é humana, nunca Google). Engine injetada
        (teste/substituta) é reutilizada como está.
        """
        if self._engine_injetada:
            return self._engine_ou_cria()
        if self._engine_en is None:
            import copy as _copy  # noqa: PLC0415

            if self.settings is None:
                settings_en: Any = types.SimpleNamespace(
                    lyrics_translation_lang="en", lyrics_auto_translation=False
                )
            else:
                settings_en = _copy.copy(self.settings)
                settings_en.lyrics_translation_lang = "en"
                settings_en.lyrics_auto_translation = False
            if self.proxy and self._sessao is None:
                self._sessao = sessao_com_proxy(self.proxy)
            self._engine_en = _criar_engine(settings_en, session=self._sessao)
        return self._engine_en

    async def _entrega_com_traducao_automatica(
        self,
        resultado: ResultadoLetra,
        estruturada: Any = None,
        *,
        on_provider: Any = None,
    ) -> ResultadoLetra:
        """Entrega compartilhada do núcleo p/ letra recuperada fora da cascata.

        A reserva local (LrcRed forte e os retornos diretos depois da
        cascata) devolvia a monolíngue direto, ignorando a tradução
        automática opt-in (devin #207): quem traduz é a entrega da
        engine do ultra-core (``_com_traducao_automatica``: mesma
        sessão, mesmo orçamento de 15 s, bilíngue intercalada e
        estruturada p/ campo/TTML), aqui só se monta a candidata e se
        converte a entregue de volta -- nada do núcleo é duplicado.
        Desligado, sem alvo, já bilíngue (humana vence), já no alvo ou
        sem sincronia: devolve como veio, sem criar engine nem tocar
        no Google. Falha da entrega mantém a original.
        """
        if (
            resultado.bilingual
            or not resultado.lrc
            or not tem_sincronia(resultado.lrc)
            or not getattr(self.settings, "lyrics_auto_translation", False)
        ):
            return resultado
        alvo = alvo_traducao(self.settings)
        if not alvo:
            return resultado
        # Idioma real do texto manda: PT rotulada EN não vira PT->PT
        # nem no núcleo publicado, que ainda não reconcilia aqui.
        idioma = idioma_real(resultado.lrc, resultado.language)
        if _base_idioma(idioma) == alvo:
            return resultado
        try:
            engine = self._engine_ou_cria()
            entregar = getattr(engine, "_com_traducao_automatica", None)
            if not callable(entregar):
                return resultado
            from ultra_core.letras.engine import LyricsCandidate  # noqa: PLC0415

            kwargs_candidata = _kwargs_aceitos(
                LyricsCandidate,
                {"language": idioma, "bilingual": False, "estruturada": estruturada},
            )
            candidata = LyricsCandidate(
                resultado.lrc,
                resultado.source,
                True,
                **kwargs_candidata,
            )
            if estruturada is not None and "estruturada" not in kwargs_candidata:
                try:
                    object.__setattr__(candidata, "estruturada", estruturada)
                except (AttributeError, TypeError):
                    pass

            def _rodar() -> Any:
                # Núcleo novo avisa a linha viva ("Google Tradutor");
                # o publicado não aceita o parâmetro e busca como antes.
                extras = _kwargs_aceitos(
                    entregar,
                    {"on_provider": on_provider} if on_provider is not None else {},
                )
                return entregar(candidata, LYRICS_NETWORK_BUDGET, **extras)

            entregue = await asyncio.to_thread(_rodar)
        except Exception as exc:  # entrega opcional: original segue
            logger.debug("tradução automática da reserva indisponível: %s", exc)
            return resultado
        if (
            entregue is None
            or not getattr(entregue, "bilingual", False)
            or not getattr(entregue, "text", "")
            or not tem_sincronia(entregue.text)
        ):
            return resultado
        return _completar_resultado(
            ResultadoLetra(
                plain_lyrics({"subtitles": entregue.text}),
                entregue.text,
                entregue.source,
                language=str(getattr(entregue, "language", "") or "unknown"),
                bilingual=True,
                traducao_automatica=candidata_traducao_automatica(entregue),
            ),
            getattr(entregue, "estruturada", None),
            word_sync=bool(getattr(self.settings, "lyrics_word_sync", False)),
        )

    async def _buscar_lrcred_forte(
        self, *, artist: str, title: str, album: str, isrc: str, on_provider: Any = None
    ) -> Optional[ResultadoLetra]:
        """Reserva LrcRed com identidade forte (caso HIGH 2:12 x 2:28).

        O ultra-core publicado filtra a busca do LrcRed por duração
        antes de criar a candidata, então a exceção por identidade
        nunca vê a faixa. Esta reserva local repete a busca sem
        pré-filtro de duração e só aceita ISRC exato ou
        título+artista+álbum conferindo; homônimo continua recusado.
        A recuperada passa pela mesma entrega da cascata (hierarquia:
        alvo humana > alvo automática opt-in > EN humana >
        monolíngue), sem duplicar o núcleo. Nunca levanta.
        """
        import re as _re  # noqa: PLC0415

        def _url(codigo: str) -> str:
            limpo = _re.sub(r"[\s-]", "", str(codigo or "")).upper()
            return (
                f"https://lrc.red/s/{limpo}.ttml" if _re.fullmatch(r"[A-Z]{2}[A-Z0-9]{3}\d{7}", limpo) else ""
            )

        async def _get(url: str, params: Any = None) -> Any:
            if self.http is not None:
                return await self.http.request("GET", url, params=params)
            import httpx  # noqa: PLC0415

            kwargs: dict[str, Any] = {"follow_redirects": True, "timeout": 10.0}
            if self.proxy:
                kwargs["proxy"] = self.proxy
            async with httpx.AsyncClient(**kwargs) as cliente:
                resp = await cliente.get(url, params=params)
            return types.SimpleNamespace(status=resp.status_code, text=resp.text, json=lambda: resp.json())

        try:
            # Direto por ISRC primeiro; sem TTML sincronizado lá, a
            # busca por título/artista/álbum ainda pode achar a mesma
            # gravação quando falta ISRC válido de um dos lados
            # (identidade forte decide; ISRC válido divergente recusa).
            urls: list[str] = []
            direta = _url(isrc)
            if direta:
                urls.append(direta)
            resp_busca = await _get("https://lrc.red/search.json", params={"q": f"{title} {artist}".strip()})
            if getattr(resp_busca, "status", 0) == 200:
                dados = resp_busca.json()
                hits = dados.get("hits", []) if isinstance(dados, dict) else []
                for hit in hits if isinstance(hits, list) else []:
                    if not isinstance(hit, dict):
                        continue
                    candidata = types.SimpleNamespace(
                        track=hit.get("title") or hit.get("track_name") or "",
                        artist=hit.get("artist") or hit.get("artist_name") or "",
                        album=hit.get("album") or hit.get("album_name") or "",
                        isrc=hit.get("isrc") or "",
                    )
                    if identidade_forte_candidata(
                        candidata, artist=artist, title=title, album=album, isrc=isrc
                    ):
                        url_hit = _url(str(candidata.isrc))
                        if url_hit and url_hit not in urls:
                            urls.append(url_hit)
            from ultra_core.letras.ttml import letra_de_ttml, texto_principal_lrc  # noqa: PLC0415

            alvo_bruto = str(getattr(self.settings, "lyrics_translation_lang", "pt-BR") or "").strip()
            alvo = _base_idioma(alvo_bruto)
            word_sync = bool(getattr(self.settings, "lyrics_word_sync", False))

            def _resultado(estruturada: Any) -> Optional[ResultadoLetra]:
                lrc = _principal_com_palavras(estruturada) if word_sync else texto_principal_lrc(estruturada)
                if not tem_sincronia(lrc):
                    return None
                original = str(getattr(estruturada, "idioma_original", "") or "")
                traducao = str(getattr(estruturada, "idioma_traducao", "") or "")
                bilingue = bool(getattr(estruturada, "bilingue", False))
                idioma = f"{original}+{traducao}" if bilingue and original and traducao else original
                return _completar_resultado(
                    ResultadoLetra(
                        plain_lyrics({"subtitles": lrc}),
                        lrc,
                        "LrcRed",
                        language=idioma or "unknown",
                        bilingual=bilingue,
                        traducao_automatica=(
                            bilingue and str(getattr(estruturada, "tipo_traducao", "") or "") == "automatica"
                        ),
                    ),
                    estruturada,
                    word_sync=word_sync,
                )

            for url in urls:
                resp = await _get(url)
                if getattr(resp, "status", 0) != 200 or not ttml_tem_tempos(resp.text):
                    continue
                # Só a tradução do alvo entra; alvo vazio = só original
                # ("und" impede a única tradução do TTML de entrar só).
                estruturada = letra_de_ttml(resp.text, idioma_traducao=alvo_bruto or "und")
                if estruturada is None or not getattr(estruturada, "sincronizada", False):
                    continue
                resultado = _resultado(estruturada)
                if resultado is None:
                    continue
                if resultado.bilingual:
                    return resultado  # alvo humana (ou já automática): sem Google
                # EN humana do mesmo TTML é a reserva abaixo da alvo
                # automática opt-in; automática do TTML não conta.
                reserva_en = None
                original = _base_idioma(getattr(estruturada, "idioma_original", ""))
                if alvo not in ("", "en") and original not in ("en", alvo):
                    estruturada_en = letra_de_ttml(resp.text, idioma_traducao="en")
                    if (
                        estruturada_en is not None
                        and getattr(estruturada_en, "sincronizada", False)
                        and getattr(estruturada_en, "bilingue", False)
                        and str(getattr(estruturada_en, "tipo_traducao", "") or "") != "automatica"
                    ):
                        reserva_en = _resultado(estruturada_en)
                traduzido = await self._entrega_com_traducao_automatica(
                    resultado, estruturada, on_provider=on_provider
                )
                if traduzido.bilingual:
                    return traduzido
                return reserva_en or resultado
            return None
        except Exception as exc:  # reserva opcional: sem letra, sem derrubar
            logger.debug("reserva LrcRed indisponível para %s - %s: %s", artist, title, exc)
            return None

    def fechar(self) -> None:
        if self._engine_en is not None and self._engine_en is not self._engine:
            self._engine_en.close()
        self._engine_en = None
        if self._engine is not None:
            self._engine.close()
            self._engine = None
        if self._sessao is not None:
            # Sessão injetada não é fechada pela engine (_owns_session=False).
            self._sessao.close()
            self._sessao = None

    async def buscar(
        self,
        *,
        resposta_tidal: Optional[dict] = None,
        artist: str,
        title: str,
        album: str = "",
        isrc: str = "",
        duration: int = 0,
        fallback: bool = True,
        on_provider: Any = None,
        upc: str = "",
        forcar: bool = False,
    ) -> ResultadoLetra:
        """Letra da faixa: Tidal primeiro, cascata depois, plana de reserva.

        Sem ``fallback``, só a letra do próprio Tidal (plana ou LRC). Com
        fallback, a cascata do núcleo decide a sincronizada (Tidal é o
        primeiro provedor dela); se nada sincronizado aparecer, a letra
        plana do Tidal — ou, sem ela, Musixmatch/LRCLIB — é a reserva.
        Nunca levanta: letra não pode derrubar o download.
        """
        data = resposta_tidal or {}
        # --provedor restringe TODAS as fontes, inclusive a reserva
        # plana: quem pediu só "lrclib" não recebe letra do Tidal.
        try:
            restricao = normalizar_provedores_tidal(getattr(self.settings, "lyrics_providers", "") or "")
        except ValueError:
            restricao = ()

        def permite(nome):
            return not restricao or nome in restricao

        plain_tidal = plain_lyrics(data) if permite("tidal") else ""
        if not fallback:
            lrc = synced_lyrics(data) if permite("tidal") else None
            if lrc and not duracao_cabe(lrc, duration):
                lrc = None
            return _completar_resultado(
                ResultadoLetra(plain_tidal if lrc else "", lrc, "Tidal" if lrc else ""),
                word_sync=bool(getattr(self.settings, "lyrics_word_sync", False)),
            )  # idioma: a API do Tidal não o informa (unknown)

        async def _rodar_cascata(criar_engine: Any, *, notificar: bool = True) -> Optional[ResultadoLetra]:
            candidata = None
            try:
                engine = criar_engine()
                # Engine substituta/antiga sem on_provider: mesma busca,
                # sem repetir a cascata por TypeError interno dela.
                import inspect as _inspect  # noqa: PLC0415

                try:
                    parametros = _inspect.signature(engine.buscar).parameters
                    aceita_provedor = "on_provider" in parametros or any(
                        parametro.kind is _inspect.Parameter.VAR_POSITIONAL
                        for parametro in parametros.values()
                    )
                except (TypeError, ValueError):  # pragma: no cover
                    aceita_provedor = False
                # UPC só p/ engine que aceita (a nossa e substitutas novas);
                # engine antiga/substituta sem o parâmetro busca como antes.
                aceita_upc = "upc" in parametros or any(
                    parametro.kind is _inspect.Parameter.VAR_KEYWORD for parametro in parametros.values()
                )
                extras_busca: dict[str, Any] = {"upc": upc} if aceita_upc and upc else {}
                if forcar and "forcar" in parametros:
                    extras_busca["forcar"] = True
                if aceita_provedor:
                    candidata = await asyncio.to_thread(
                        engine.buscar,
                        data,
                        artist,
                        title,
                        album,
                        isrc,
                        duration,
                        on_provider if notificar else None,
                        **extras_busca,
                    )
                else:
                    candidata = await asyncio.to_thread(
                        engine.buscar, data, artist, title, album, isrc, duration, **extras_busca
                    )
            except Exception as exc:  # cascata opcional: cai para a reserva
                logger.debug("cascata de letras indisponível para %s - %s: %s", artist, title, exc)
            if (
                candidata is not None
                and candidata.text
                and not identidade_forte_candidata(
                    candidata, artist=artist, title=title, album=album, isrc=isrc
                )
                and not duracao_cabe(
                    candidata.text,
                    duration,
                    next(
                        (
                            getattr(candidata, nome, None)
                            for nome in ("duration", "duracao", "track_duration", "length")
                            if getattr(candidata, nome, None)
                        ),
                        None,
                    ),
                )
            ):
                # Duração divergente da faixa (outra versão): a candidata
                # não vence como certa; segue p/ Tidal/reserva validados.
                logger.debug(
                    "candidata %s rejeitada por duração divergente: %s - %s",
                    getattr(candidata, "source", ""),
                    artist,
                    title,
                )
                candidata = None
            if candidata is not None and candidata.text:
                # Candidata sem sincronia da cascata é letra plana, não
                # LRC: sem isto o texto plano entrava como "sincronizado"
                # e escapava do only_synced_lyrics (padrão ligado).
                sincronizada = bool(getattr(candidata, "synchronized", True)) and bool(
                    synced_lyrics({"subtitles": candidata.text})
                )
                # Bilíngue: a plana deriva da candidata (com a tradução), não
                # do texto plano original do Tidal -- UNSYNCEDLYRICS também
                # tem que mostrar a tradução que o COMMENT anuncia.
                plain = (
                    str(candidata.text).strip()
                    if not sincronizada
                    else plain_lyrics({"subtitles": candidata.text})
                    if getattr(candidata, "bilingual", False)
                    else plain_tidal or plain_lyrics({"subtitles": candidata.text})
                )
                if not sincronizada:
                    return None
                return _completar_resultado(
                    ResultadoLetra(
                        plain,
                        candidata.text,
                        candidata.source,
                        language=str(getattr(candidata, "language", "") or "unknown"),
                        bilingual=bool(getattr(candidata, "bilingual", False)),
                        traducao_automatica=candidata_traducao_automatica(candidata),
                    ),
                    getattr(candidata, "estruturada", None) if sincronizada else None,
                    word_sync=bool(getattr(self.settings, "lyrics_word_sync", False)),
                )
            return None

        resultado = await _rodar_cascata(self._engine_ou_cria)
        # Hierarquia de tradução: alvo humana > alvo automática
        # opt-in > EN humana > monolíngue. A cascata do alvo não
        # entrega EN humana; sem alvo humano/automática opt-in, a
        # cascata reserva fora do alvo (alvo=en, automática desligada)
        # procura a EN humana e só ela substitui o resultado do alvo.
        alvo = alvo_traducao(self.settings)
        nivel_atual = nivel_resultado(resultado, self.settings) if resultado is not None else -1
        original_atual, _trad_atual = idiomas_original_traducao(
            getattr(resultado, "language", "") if resultado is not None else ""
        )
        reserva_en = None
        if alvo not in ("", "en") and nivel_atual < 3 and original_atual not in ("en", alvo):
            try:
                # Reserva silenciosa: provedor repetido não vira etapa nova.
                candidata_en = await _rodar_cascata(self._engine_reserva_en, notificar=False)
            except Exception as exc:  # reserva opcional: fica o do alvo
                logger.debug("cascata reserva EN indisponível para %s - %s: %s", artist, title, exc)
                candidata_en = None
            if candidata_en is not None:
                original_en, traducao_en = idiomas_original_traducao(candidata_en.language)
                if (
                    candidata_en.bilingual
                    and not candidata_en.traducao_automatica
                    and traducao_en == "en"
                    and original_en not in ("", "en")
                    and nivel_resultado(candidata_en, self.settings) > nivel_atual
                    and (not so_sincronizada(self.settings) or tem_sincronia(candidata_en.lrc or ""))
                ):
                    reserva_en = candidata_en
        # A EN humana não retorna antes da reserva LrcRed forte quando
        # ela ainda pode trazer alvo humana/automática opt-in (nível
        # maior): a forte só é buscada sem resultado da cascata ou
        # com EN humana prestes a vencer, sem busca extra no caminho
        # comum. Empate EN x EN fica com a forte (identidade exata).
        if permite("lrcred") and (resultado is None or reserva_en is not None):
            forte = await self._buscar_lrcred_forte(
                artist=artist, title=title, album=album, isrc=isrc, on_provider=on_provider
            )
            if forte is not None:
                melhor = reserva_en or resultado
                if (
                    melhor is None
                    or nivel_resultado(forte, self.settings) > nivel_resultado(melhor, self.settings)
                    or (
                        reserva_en is not None
                        and nivel_resultado(forte, self.settings)
                        == nivel_resultado(reserva_en, self.settings)
                    )
                ):
                    return forte
        if reserva_en is not None:
            # PT automática opt-in (nível 4) vence EN humana (3): a
            # entrega automática da monolíngue do alvo roda ANTES de
            # a EN fechar a busca -- erro de contrato na cascata não
            # pode mascarar a PT e cair direto no EN.
            if resultado is not None and not resultado.bilingual:
                traduzido = await self._entrega_com_traducao_automatica(resultado, on_provider=on_provider)
                if nivel_resultado(traduzido, self.settings) > nivel_resultado(reserva_en, self.settings):
                    return traduzido
            return reserva_en
        if resultado is not None:
            return resultado
        lrc_tidal = synced_lyrics(data) if permite("tidal") else None
        if lrc_tidal and not duracao_cabe(lrc_tidal, duration):
            lrc_tidal = None
        if lrc_tidal:
            # A cascata entrega a reserva do Tidal quando roda; chegar aqui
            # com LRC do Tidal significa que ela nem rodou (falha ao criar a
            # engine/sessão) — a letra sincronizada não pode se perder.
            return await self._entrega_com_traducao_automatica(
                _completar_resultado(
                    ResultadoLetra(plain_tidal, lrc_tidal, "Tidal"),
                    word_sync=bool(getattr(self.settings, "lyrics_word_sync", False)),
                ),
                on_provider=on_provider,
            )
        # Plana do Tidal nunca é reserva: só sincronizada entra.
        if self.http is not None and self._musixmatch is not None:
            if permite("musixmatch"):
                reserva = await self._musixmatch.fetch(artist, title)
                plain, lrc = plain_lyrics(reserva), synced_lyrics(reserva)
                if (plain or lrc) and not duracao_cabe(lrc or plain, duration, reserva.get("duration")):
                    plain, lrc = "", None
                if lrc:
                    return await self._entrega_com_traducao_automatica(
                        _completar_resultado(
                            ResultadoLetra(plain, lrc, str(reserva.get("_source") or "Musixmatch")),
                            word_sync=bool(getattr(self.settings, "lyrics_word_sync", False)),
                        ),
                        on_provider=on_provider,
                    )
            if permite("lrclib"):
                reserva = await fetch_lrclib_lyrics(self.http, artist, title, album, duration)
                plain, lrc = plain_lyrics(reserva), synced_lyrics(reserva)
                if lrc:
                    return await self._entrega_com_traducao_automatica(
                        _completar_resultado(
                            ResultadoLetra(plain, lrc, "LRCLIB"),
                            word_sync=bool(getattr(self.settings, "lyrics_word_sync", False)),
                        ),
                        on_provider=on_provider,
                    )
        return ResultadoLetra()
