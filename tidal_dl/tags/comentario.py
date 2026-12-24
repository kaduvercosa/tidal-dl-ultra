"""Ponte do COMMENT com categorias e endereço fixo (desenho aprovado).

Cada parte técnica do COMMENT tem endereço que nunca muda (categoria
``01``--``08`` + slot): 01 ORIGEM ``fonte``; 02 QUALIDADE
``qualidade``/``maximo_servico``/``hi_res``; 03 FAIXA
``duracao``/``tipo``/``lancamento``/``trk_id``; 04 LINKS DO SERVIÇO
``faixa_servico``/``album_servico``/``artista_servico``; 05 LINKS
EXTERNOS ``faixa_apple``/``album_apple``; 06 CAPA
``capa_embutida``/``capa``; 07 LETRA ``letra``; 08 NOTAS (linhas do
usuário/desconhecidas, ordem relativa dele, sempre no fim).

Decisões de Eduardo (2026-12-23): cabeçalho de categoria **só no
painel** (na tag vão as linhas de sempre, na ordem canônica, sem
``01 ORIGEM``); slot vazio **colapsa** (sem placeholder); notas na
categoria 08; e o modo retroativo ``tags`` **força** a ordem canônica
mesmo quando só reordena (nos outros caminhos, só reordenar não é
diff). Valor novo explícito troca o slot no lugar; sem valor novo, o
antigo fica (vazio nunca apaga) -- inclusive capa/letra/links Apple
num re-download sem eles. Fragmento parcial (só capa/letra) é lido por
slot e o próximo caminho completo preenche o que falta no lugar certo.

O registro único mora no ultra-core (``ultra_core.comentario``, PR #45,
publicado no ultra-core 0.10.0, pin ``ultra-core>=0.10.0,<0.11``): a API
do núcleo é consumida direto. A reserva local mínima deste módulo
(mesmas regras/slots, testada) só vale com núcleo anterior sem a API.
Divergência conhecida do 0.10.0: o ``ordenar_comentario`` do núcleo
preserva duplicata de slot como nota; aqui duplicata fica a primeira
(desenho aprovado), então a ponte deduplica antes de delegar.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "USANDO_NUCLEO",
    "agrupar_comentario",
    "analisar_comentario",
    "atualizar_comentario",
    "comentarios_equivalentes",
    "comparar_comentarios",
    "forcar_ordem_canonica_comentario",
    "largura_rotulo_comentario",
    "mesclar_comentario",
    "montar_comentario",
    "ordenar_comentario",
    "precisa_canonicalizar_comentario",
    "valor_do_slot_comentario",
]

# (chave, categoria, endereço, rótulo canônico com {servico} onde entra)
_SLOTS = (
    ("fonte", "origem", "01.1", "Fonte"),
    ("qualidade", "qualidade", "02.1", "Qualidade"),
    ("maximo_servico", "qualidade", "02.2", "Máx. no {servico}"),
    ("hi_res", "qualidade", "02.3", "Hi-res"),
    ("duracao", "faixa", "03.1", "Duração"),
    ("tipo", "faixa", "03.2", "Tipo"),
    ("lancamento", "faixa", "03.3", "Lançamento"),
    ("trk_id", "faixa", "03.4", "Trk ID"),
    ("faixa_servico", "links_servico", "04.1", "Faixa {servico}"),
    ("album_servico", "links_servico", "04.2", "Álbum {servico}"),
    ("artista_servico", "links_servico", "04.3", "Artista {servico}"),
    ("faixa_apple", "links_externos", "05.1", "Faixa Apple Music"),
    ("album_apple", "links_externos", "05.2", "Álbum Apple Music"),
    ("capa_embutida", "capa", "06.1", "Capa embutida"),
    ("capa", "capa", "06.2", "Capa"),
    ("letra", "letra", "07.1", "Letra"),
    ("notas", "notas", "08", ""),
)
_CHAVES = tuple(slot[0] for slot in _SLOTS)
_ORDEM = {chave: indice for indice, chave in enumerate(_CHAVES)}
_CATEGORIA = {slot[0]: slot[1] for slot in _SLOTS}
_ENDERECO = {slot[0]: slot[2] for slot in _SLOTS}
_CABECALHOS = (
    ("origem", "01 ORIGEM"),
    ("qualidade", "02 QUALIDADE"),
    ("faixa", "03 FAIXA"),
    ("links_servico", "04 LINKS DO SERVIÇO"),
    ("links_externos", "05 LINKS EXTERNOS"),
    ("capa", "06 CAPA"),
    ("letra", "07 LETRA"),
    ("notas", "08 NOTAS"),
)
_SERVICOS = {
    "qobuz": "Qobuz",
    "tidal": "Tidal",
    "amazon music": "Amazon Music",
    "amazon": "Amazon Music",
    "deezer": "Deezer",
}
_ROTULOS_EXATOS = {
    "fonte": "fonte",
    "source": "fonte",
    "qualidade": "qualidade",
    "quality": "qualidade",
    "max": "maximo_servico",
    "max.": "maximo_servico",
    "maximo": "maximo_servico",
    "hi-res": "hi_res",
    "hi res": "hi_res",
    "hires": "hi_res",
    "hi-resolution": "hi_res",
    "duracao": "duracao",
    "duration": "duracao",
    "tipo": "tipo",
    "type": "tipo",
    "lancamento": "lancamento",
    "data de lancamento": "lancamento",
    "release": "lancamento",
    "release date": "lancamento",
    "trk id": "trk_id",
    "track id": "trk_id",
    "faixa apple music": "faixa_apple",
    "faixa na apple music": "faixa_apple",
    "track apple music": "faixa_apple",
    "track on apple music": "faixa_apple",
    "apple music track": "faixa_apple",
    "album apple music": "album_apple",
    "album na apple music": "album_apple",
    "album on apple music": "album_apple",
    "apple music album": "album_apple",
    "capa embutida": "capa_embutida",
    "capa incorporada": "capa_embutida",
    "embedded cover": "capa_embutida",
    "cover": "capa_embutida",  # legado do --covers-only (06.1)
    "capa": "capa",
    "fonte da capa": "capa",
    "cover source": "capa",
    "letra": "letra",
    "lyrics": "letra",
    "lyric": "letra",
}
_PREFIXOS_SERVICO = (
    ("max. no ", "maximo_servico", 2),
    ("max no ", "maximo_servico", 2),
    ("maximo no ", "maximo_servico", 2),
    ("maximum on ", "maximo_servico", 2),
    ("maximum in ", "maximo_servico", 2),
    ("faixa ", "faixa_servico", 1),
    ("album ", "album_servico", 1),
    ("artista ", "artista_servico", 1),
    ("track ", "faixa_servico", 1),
    ("artist ", "artista_servico", 1),
)
_ROTULOS_LINK_PELADOS = {
    "faixa": "faixa_servico",
    "track": "faixa_servico",
    "album": "album_servico",
    "artista": "artista_servico",
    "artist": "artista_servico",
}
_ROTULOS_LEGADO = (
    r"(?:Fonte|Source|Qualidade|Quality|M[áa]x\.?\s+no\s+[^:|/]{1,24}?|"
    r"Hi-?res|Dura[çc][ãa]o|Duration|Tipo|Type|Lan[çc]amento|Release|"
    r"Trk ID|Track ID|Faixa\s+[^:|/]{1,30}?|[ÁA]lbum\s+[^:|/]{1,30}?|"
    r"Artista\s+[^:|/]{1,30}?|Track\s+[^:|/]{1,30}?|Album\s+[^:|/]{1,30}?|"
    r"Artist\s+[^:|/]{1,30}?|Capa(?:\s+embutida)?|Cover(?:\s+source)?|"
    r"Letra|Lyrics)"
)
_RE_CORTE_LEGADO = re.compile(rf"\s+\|\s+(?={_ROTULOS_LEGADO}:)", re.IGNORECASE)
_RE_LINHA_ROTULADA = re.compile(r"^([^:/|]{1,48}?):(?:\s*(.*))?$", re.DOTALL)
_RE_NOTA_APOS_LINK = re.compile(r"^([^:/|]{1,48}?):\s+(https?://\S+)\s+\|\s+(.+)$", re.DOTALL)
_RE_NOTA_APOS_CAMPO = re.compile(r"^([^:/|]{1,48}?):\s+([^|]+?)\s+\|\s+(.+)$", re.DOTALL)


@dataclass(frozen=True)
class _Linha:
    slot: str
    categoria: str
    endereco: str
    rotulo: str
    valor: str
    texto: str
    indice: int = 0
    servico_detectado: str = ""

    @property
    def tecnica(self) -> bool:
        return self.slot != "notas"


@dataclass(frozen=True)
class _Grupo:
    cabecalho: str
    linhas: tuple


@dataclass(frozen=True)
class _Diferenca:
    slot: str
    endereco: str
    antigo: Any
    novo: Any


def _normalizar(rotulo: str) -> str:
    texto = unicodedata.normalize("NFKD", str(rotulo or ""))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join(texto.casefold().split()).strip(" :")


def _classificar(rotulo: str, valor: str = "") -> tuple[str, str]:
    """(slot, serviço detectado); nota parecida não vira slot técnico."""
    normalizado = _normalizar(rotulo)
    if not normalizado or normalizado in ("http", "https"):
        return "notas", ""
    exato = _ROTULOS_EXATOS.get(normalizado)
    if exato:
        return exato, ""
    for prefixo, slot, palavras in _PREFIXOS_SERVICO:
        if normalizado.startswith(prefixo) and len(normalizado) > len(prefixo):
            sufixo = " ".join(str(rotulo).split()[palavras:]).strip()
            partes = _normalizar(sufixo).split(" ")
            if partes[0] in ("na", "no", "on", "in"):
                # Legado com preposição ("Faixa no Tidal: <url>"): só
                # vira slot com serviço conhecido E valor URL -- nota
                # "Faixa no carro: ..." continua nota (devin rodada 4).
                resto = " ".join(sufixo.split()[1:]).strip()
                if (
                    slot != "maximo_servico"
                    and _normalizar(resto) in _SERVICOS
                    and re.fullmatch(r"https?://\S+", str(valor).strip())
                ):
                    return slot, resto
                return "notas", ""
            conhecido = _normalizar(sufixo) in _SERVICOS
            if slot == "maximo_servico":
                qualidade = any(
                    marca in _normalizar(valor)
                    for marca in ("flac", "mp3", "aac", "khz", "kbps", "-bit", "bit /")
                )
                if not (conhecido or qualidade):
                    return "notas", ""
            elif not (conhecido or str(valor).strip().startswith(("http://", "https://"))):
                return "notas", ""
            return slot, sufixo
    pelado = _ROTULOS_LINK_PELADOS.get(normalizado)
    if pelado and re.fullmatch(r"https?://\S+", str(valor).strip()):
        # Rótulo genérico ("Faixa:"): o serviço vem da URL, senão a
        # mescla trata o slot como preenchido por serviço desconhecido
        # e apaga o link do outro serviço (devin PR #141 rodada 3).
        return pelado, servico_da_url(valor)
    return "notas", ""


def servico_da_url(valor: Any) -> str:
    """Serviço dono de uma URL de link ("" se não reconhecido)."""
    texto = str(valor or "").strip().casefold()
    for marca, nome in (
        ("tidal.com", "Tidal"),
        ("qobuz.com", "Qobuz"),
        ("deezer.com", "Deezer"),
        ("music.amazon.", "Amazon Music"),
        ("amazon.", "Amazon Music"),
    ):
        if marca in texto:
            return nome
    return ""


def servico_da_linha(linha: Any) -> str:
    """Serviço da linha: rótulo, ou URL quando o rótulo é genérico."""
    detectado = str(getattr(linha, "servico_detectado", "") or "").strip()
    return detectado or servico_da_url(getattr(linha, "valor", ""))


def _valores(comentario: Any) -> list[str]:
    if comentario is None:
        return []
    if isinstance(comentario, bytes):
        return [comentario.decode("utf-8", "replace")]
    if isinstance(comentario, str):
        return [comentario]
    if isinstance(comentario, Iterable):
        return [str(v) for v in comentario if v is not None]
    return [str(comentario)]


def _dividir_pipe(linha: str) -> list[str]:
    """Pipe legado só separa linha que já começa técnica (devin PR #141).

    Nota livre com ``" | Letra: ..."`` no meio é nota inteira, nunca
    campo técnico disfarçado; linha técnica mista (quebras + pipe) e o
    legado de linha única começando por rótulo/serviço solto separam
    diante de rótulo técnico, sem partir o ``| Solicitada:`` da capa.
    """
    texto = linha.strip()
    primeiro = texto.split(" | ", 1)[0].strip()
    # O primeiro trecho é classificado pelo mesmo reconhecedor dos
    # campos (Maximum on Tidal:/Hi-resolution: inclusive), não por uma
    # lista paralela que fica para trás (devin PR #141 rodada 3).
    casamento = _RE_LINHA_ROTULADA.match(primeiro)
    tecnico = bool(
        casamento
        and _classificar(casamento.group(1).strip(), (casamento.group(2) or "").strip())[0] != "notas"
    )
    if tecnico or _normalizar(primeiro) in _SERVICOS:
        return _RE_CORTE_LEGADO.split(texto)
    return [texto] if texto else []


def _segmentos(texto: str) -> list[str]:
    linhas = [linha.strip() for linha in texto.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    linhas = [linha for linha in linhas if linha]
    trechos = [trecho for linha in linhas for trecho in _dividir_pipe(linha)]
    segmentos: list[str] = []
    for trecho in trechos:
        segmentos.extend(_partir_nota(trecho.strip()))
    return [segmento for segmento in segmentos if segmento]


def _partir_nota(trecho: str) -> list[str]:
    """``Faixa Tidal: https://... | nota`` -> link + nota (nunca engolida)."""
    casamento = _RE_NOTA_APOS_LINK.match(trecho)
    if casamento:
        rotulo, url, resto = casamento.group(1).strip(), casamento.group(2), casamento.group(3).strip()
        chave, _servico = _classificar(rotulo, url)
        if chave in ("faixa_servico", "album_servico", "artista_servico", "faixa_apple", "album_apple"):
            return [f"{rotulo}: {url}", *_segmentos(resto)]
        return [trecho]
    casamento = _RE_NOTA_APOS_CAMPO.match(trecho)
    if not casamento:
        return [trecho]
    rotulo, valor, resto = (casamento.group(i).strip() for i in (1, 2, 3))
    chave, _servico = _classificar(rotulo, valor)
    if chave == "letra" or (chave == "fonte" and _normalizar(valor) in _SERVICOS):
        return [f"{rotulo}: {valor}", *_segmentos(resto)]
    return [trecho]


def _linha(segmento: str, indice: int, *, primeiro: bool = False) -> _Linha:
    solto = _SERVICOS.get(_normalizar(segmento))
    if primeiro and solto and ":" not in segmento:
        return _Linha("fonte", "origem", "01.1", "", segmento, segmento, indice, solto)
    casamento = _RE_LINHA_ROTULADA.match(segmento)
    rotulo = casamento.group(1).strip() if casamento else ""
    if casamento and len(rotulo.split()) <= 6:
        valor = (casamento.group(2) or "").strip()
        chave, servico = _classificar(rotulo, valor)
        return _Linha(
            chave,
            _CATEGORIA[chave],
            _ENDERECO[chave],
            rotulo,
            valor,
            segmento,
            indice,
            servico,
        )
    return _Linha("notas", "notas", "08", "", segmento, segmento, indice)


def _reserva_analisar(comentario: Any) -> list:
    linhas: list = []
    for valor in _valores(comentario):
        segmentos = _segmentos(valor)
        for indice_segmento, segmento in enumerate(segmentos):
            legado_pipe = "\n" not in valor.strip() and " | " in valor
            primeiro = not linhas or (indice_segmento == 0 and len(segmentos) > 1 and legado_pipe)
            linhas.append(_linha(segmento, len(linhas), primeiro=primeiro))
    return linhas


def _primeiras(linhas: Iterable) -> dict:
    primeiras: dict = {}
    for linha in linhas:
        if linha.tecnica and linha.valor and linha.slot not in primeiras:
            primeiras[linha.slot] = linha
    return primeiras


def _notas(linhas: Iterable) -> list[str]:
    return [linha.texto for linha in linhas if not linha.tecnica]


def _rotulo_canonico(chave: str, servico: str | None) -> str:
    modelo = next(slot[3] for slot in _SLOTS if slot[0] == chave)
    if "{servico}" not in modelo:
        return modelo
    nome = str(servico or "").strip()
    if nome:
        return modelo.replace("{servico}", nome)
    return re.sub(r"\s+(?:no\s+)?\{servico\}", "", modelo).strip()


def _servico_detectado(servico: Any, *conjuntos: Iterable, valores: Any = None) -> str | None:
    if servico and str(servico).strip():
        return str(servico).strip()
    if valores:
        fonte = _SERVICOS.get(_normalizar(valores.get("fonte", "")))
        if fonte:
            return fonte
    for linhas in conjuntos:
        for linha in linhas:
            if linha.servico_detectado:
                return linha.servico_detectado
            if linha.slot == "fonte":
                conhecido = _SERVICOS.get(_normalizar(linha.valor))
                if conhecido:
                    return conhecido
    return None


def _limpar_valor(slot: str, valor: Any) -> str:
    if valor is None:
        return ""
    texto = " ".join(str(valor).splitlines()).strip()
    if not texto:
        return ""
    linha = _linha(texto, 0)
    return linha.valor if linha.slot == slot and linha.rotulo else texto


def _explicitos(novo: Any) -> tuple[dict, list, list]:
    if novo is None:
        return {}, [], []
    if isinstance(novo, Mapping):
        desconhecidas = [str(chave) for chave in novo if str(chave) not in _ORDEM]
        if desconhecidas:
            raise ValueError(
                f"slot(s) de COMMENT desconhecido(s): {', '.join(desconhecidas)} "
                f"(válidos: {', '.join(_CHAVES)})"
            )
        valores = {}
        for chave, bruto in novo.items():
            if str(chave) == "notas":
                continue
            valor = _limpar_valor(str(chave), bruto)
            if valor:
                valores[str(chave)] = valor
        bruto_notas = novo.get("notas")
        if bruto_notas is None:
            notas: list[str] = []
        elif isinstance(bruto_notas, str):
            notas = [linha.strip() for linha in bruto_notas.splitlines() if linha.strip()]
        else:
            notas = [str(nota).strip() for nota in bruto_notas if str(nota).strip()]
        return valores, notas, []
    linhas = _reserva_analisar(novo)
    return (
        {chave: linha.valor for chave, linha in _primeiras(linhas).items()},
        _notas(linhas),
        linhas,
    )


def _reserva_montar(valores: Any = None, *, servico: str | None = None, notas: Any = ()) -> str:
    explicitos, notas_novas, linhas = _explicitos(valores)
    nome = _servico_detectado(servico, linhas, valores=explicitos)
    saida = [
        f"{_rotulo_canonico(chave, nome)}: {explicitos[chave]}" for chave in _CHAVES if chave in explicitos
    ]
    extras = (
        [linha.strip() for linha in str(notas).splitlines() if linha.strip()]
        if isinstance(notas, str)
        else [str(nota).strip() for nota in notas if str(nota).strip()]
    )
    return "\n".join([*saida, *notas_novas, *extras])


def _reserva_mesclar(antigo: Any, novo: Any = None, *, servico: str | None = None) -> str:
    linhas_antigas = _reserva_analisar(antigo)
    antigas = _primeiras(linhas_antigas)
    explicitos, notas_novas, linhas_novas = _explicitos(novo)
    nome = _servico_detectado(servico, linhas_novas, linhas_antigas, valores=explicitos)
    # Álbum Apple trocou sem faixa Apple nova: a faixa antiga apontaria
    # para o álbum errado e sai junto (regra do apple.links).
    album_novo = explicitos.get("album_apple")
    if (
        album_novo
        and "faixa_apple" not in explicitos
        and "album_apple" in antigas
        and antigas["album_apple"].valor != album_novo
    ):
        antigas.pop("faixa_apple", None)
    saida = []
    for chave in _CHAVES:
        if chave in explicitos:
            saida.append(f"{_rotulo_canonico(chave, nome)}: {explicitos[chave]}")
        elif chave in antigas:
            saida.append(antigas[chave].texto)
    notas = _notas(linhas_antigas)
    for nota in notas_novas:
        if nota not in notas:
            notas.append(nota)
    return "\n".join([*saida, *notas])


def _reserva_atualizar(antigo: Any, *, servico: str | None = None, **valores: Any) -> str:
    return _reserva_mesclar(antigo, valores, servico=servico)


def _reserva_ordenar(comentario: Any) -> str:
    linhas = _reserva_analisar(comentario)
    primeiras = _primeiras(linhas)
    ordenadas = [primeiras[chave].texto for chave in _CHAVES if chave in primeiras]
    ordenadas.extend(_notas(linhas))
    valores = _valores(comentario)
    tem_nota = any(not linha.tecnica for linha in linhas)
    if not tem_nota and len(valores) == 1 and "\n" not in valores[0] and " | " in valores[0]:
        return " | ".join(ordenadas)
    return "\n".join(ordenadas)


def _reserva_agrupar(comentario: Any) -> list:
    linhas = [linha for linha in _reserva_analisar(comentario) if not linha.tecnica or linha.valor]
    linhas.sort(key=lambda linha: (_ORDEM[linha.slot], linha.indice))
    grupos = []
    for categoria, cabecalho in _CABECALHOS:
        do_grupo = tuple(linha for linha in linhas if linha.categoria == categoria)
        if do_grupo:
            grupos.append(_Grupo(cabecalho=cabecalho, linhas=do_grupo))
    return grupos


def _mapa(comentario: Any) -> tuple[dict, tuple]:
    linhas = _reserva_analisar(comentario)
    return (
        {chave: linha.valor for chave, linha in _primeiras(linhas).items()},
        tuple(_notas(linhas)),
    )


def _reserva_comparar(antigo: Any, novo: Any) -> tuple:
    valores_antigos, notas_antigas = _mapa(antigo)
    valores_novos, notas_novas = _mapa(novo)
    diferencas = [
        _Diferenca(chave, _ENDERECO[chave], valores_antigos.get(chave), valores_novos.get(chave))
        for chave in _CHAVES
        if chave != "notas" and valores_antigos.get(chave) != valores_novos.get(chave)
    ]
    if notas_antigas != notas_novas:
        diferencas.append(
            _Diferenca(
                "notas",
                "08",
                "\n".join(notas_antigas) if notas_antigas else None,
                "\n".join(notas_novas) if notas_novas else None,
            )
        )
    return tuple(diferencas)


def _reserva_equivalentes(antigo: Any, novo: Any) -> bool:
    return not _reserva_comparar(antigo, novo)


def _texto_atual(comentario: Any) -> str:
    linhas = _reserva_analisar(comentario)
    valores = _valores(comentario)
    tem_nota = any(not linha.tecnica for linha in linhas)
    if not tem_nota and len(valores) == 1 and "\n" not in valores[0] and " | " in valores[0]:
        return " | ".join(linha.texto for linha in linhas)
    fisicas: list[str] = []
    for valor in valores:
        fisicas.extend(
            linha.strip()
            for linha in valor.replace("\r\n", "\n").replace("\r", "\n").split("\n")
            if linha.strip()
        )
    return "\n".join(fisicas)


def _reserva_forcar(comentario: Any) -> str:
    return _reserva_ordenar(comentario)


def _reserva_precisa_canonicalizar(comentario: Any) -> bool:
    return _reserva_forcar(comentario) != _texto_atual(comentario)


def _reserva_valor_do_slot(comentario: Any, slot: str) -> str | None:
    chave = str(slot).strip()
    if chave not in _ORDEM:
        raise ValueError(f"slot de COMMENT desconhecido: {slot!r} (válidos: {', '.join(_CHAVES)})")
    if chave == "notas":
        notas = _notas(_reserva_analisar(comentario))
        return "\n".join(notas) if notas else None
    linha = _primeiras(_reserva_analisar(comentario)).get(chave)
    return linha.valor if linha else None


def _reserva_largura_rotulo(servico: str | None = None) -> int:
    candidatos = [servico] if servico else ["Qobuz", "Tidal"]
    return max(
        len(_rotulo_canonico(chave, nome)) for nome in candidatos for chave in _CHAVES if chave != "notas"
    )


# Núcleo (PR #45, ultra-core >=0.10) quando presente; senão, a reserva.
try:
    from ultra_core.comentario import (  # noqa: PLC0415
        agrupar_comentario as _nucleo_agrupar,
    )
    from ultra_core.comentario import (
        analisar_comentario as _nucleo_analisar,
    )
    from ultra_core.comentario import (
        atualizar_comentario as _nucleo_atualizar,
    )
    from ultra_core.comentario import (
        comentarios_equivalentes as _nucleo_equivalentes,
    )
    from ultra_core.comentario import (
        comparar_comentarios as _nucleo_comparar,
    )
    from ultra_core.comentario import (
        forcar_ordem_canonica_comentario as _nucleo_forcar,
    )
    from ultra_core.comentario import (
        largura_rotulo_comentario as _nucleo_largura,
    )
    from ultra_core.comentario import (
        mesclar_comentario as _nucleo_mesclar,
    )
    from ultra_core.comentario import (
        montar_comentario as _nucleo_montar,
    )
    from ultra_core.comentario import (
        ordenar_comentario as _nucleo_ordenar,
    )
    from ultra_core.comentario import (
        precisa_canonicalizar_comentario as _nucleo_precisa,
    )
    from ultra_core.comentario import (
        valor_do_slot_comentario as _nucleo_valor,
    )

    USANDO_NUCLEO = True
except ImportError:  # núcleo anterior ao 0.10, ainda sem o registro
    USANDO_NUCLEO = False

if USANDO_NUCLEO:
    _analisar = _nucleo_analisar
    _agrupar = _nucleo_agrupar
    _atualizar = _nucleo_atualizar
    _equivalentes = _nucleo_equivalentes
    _comparar = _nucleo_comparar
    _forcar = _nucleo_forcar
    _largura = _nucleo_largura
    _mesclar = _nucleo_mesclar
    _montar = _nucleo_montar
    _ordenar = _nucleo_ordenar
    _precisa = _nucleo_precisa
    _valor = _nucleo_valor
else:
    _analisar = _reserva_analisar
    _agrupar = _reserva_agrupar
    _atualizar = _reserva_atualizar
    _equivalentes = _reserva_equivalentes
    _comparar = _reserva_comparar
    _forcar = _reserva_forcar
    _largura = _reserva_largura_rotulo
    _mesclar = _reserva_mesclar
    _montar = _reserva_montar
    _ordenar = _reserva_ordenar
    _precisa = _reserva_precisa_canonicalizar
    _valor = _reserva_valor_do_slot

analisar_comentario = _analisar
agrupar_comentario = _agrupar
comentarios_equivalentes = _equivalentes
comparar_comentarios = _comparar
largura_rotulo_comentario = _largura
montar_comentario = _montar
precisa_canonicalizar_comentario = _precisa
valor_do_slot_comentario = _valor

# Rótulo técnico compacto ("Letra:LRCLIB", legado MP3 que o inspect já
# aceitava): sem o espaço, o parser tratava a fonte antiga como nota e
# a troca de letra deixava duas indicações (devin-ai PR #141). A ponte
# normaliza o legado antes de mesclar/forçar -- vale p/ o núcleo novo
# e p/ a reserva --, inclusive o misto de quebras com " | " numa linha.
_RE_ROTULO_COMPACTO = re.compile(rf"^({_ROTULOS_LEGADO}):(?=[^\s/])", re.IGNORECASE)


def _normalizar_legado(comentario: Any) -> Any:
    """COMMENT com legado compacto/misto na forma que o parser lê."""
    if comentario is None or isinstance(comentario, Mapping):
        return comentario
    segmentos: list[str] = []
    for valor in _valores(comentario):
        for linha in valor.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            for trecho in _dividir_pipe(linha):
                trecho = trecho.strip()
                if trecho:
                    segmentos.append(_RE_ROTULO_COMPACTO.sub(r"\1: ", trecho))
    return "\n".join(segmentos)


def ordenar_comentario(comentario: Any) -> str:
    """Ordem canônica com duplicata de slot valendo a primeira.

    O ``ordenar_comentario`` do ultra-core 0.10.0 preserva a duplicata
    como nota no fim; o desenho aprovado aqui é duplicata fica a
    primeira (a reserva local já fazia isso). A ponte tira as
    duplicatas de slot antes de delegar a ordenação ao núcleo.
    Excedente de outro serviço continua preservado em
    :func:`mesclar_comentario`/:func:`forcar_ordem_canonica_comentario`.
    """
    normalizado = _normalizar_legado(comentario)
    if not isinstance(normalizado, str):
        return _ordenar(normalizado)
    vistos: set[str] = set()
    mantidas: list[str] = []
    for linha in _reserva_analisar(normalizado):
        if linha.tecnica and linha.valor:
            if linha.slot in vistos:
                continue
            vistos.add(linha.slot)
        mantidas.append(linha.texto)
    valores = _valores(comentario)
    if len(valores) == 1 and "\n" not in valores[0] and " | " in valores[0]:
        # Legado MP3 de linha única com pipe continua em pipe.
        return _ordenar(" | ".join(mantidas))
    return _ordenar("\n".join(mantidas))


def _preservar_excedentes(antigo: Any, resultado: str) -> str:
    """Link/máx. de OUTRO serviço no mesmo slot não some na mescla.

    Biblioteca mista: ``Faixa Qobuz:`` e ``Faixa Tidal:`` ocupam o mesmo
    slot 04.1 e a regra da duplicata (primeira ocorrência) apagava o
    segundo serviço -- e a link tag dele junto (devin-ai PR #141). O
    excedente de outro serviço é preservado no fim (categoria 08, na
    ordem relativa), onde a derivação de link tags continua achando-o
    pelo rótulo; duplicata do mesmo serviço continua valendo a
    primeira. Idempotente: rodar de novo devolve o mesmo texto.
    """
    linhas_resultado = _analisar(resultado)
    primeiras = _primeiras(linhas_resultado)
    textos = {linha.texto for linha in linhas_resultado}
    excedentes: list[str] = []
    for linha in _analisar(_normalizar_legado(antigo)):
        if not linha.tecnica or not linha.valor or linha.texto in textos:
            continue
        ocupante = primeiras.get(linha.slot)
        if ocupante is None:
            continue
        servico = servico_da_linha(linha).casefold()
        servico_ocupante = servico_da_linha(ocupante).casefold()
        if servico and servico_ocupante and servico != servico_ocupante:
            excedentes.append(linha.texto)
            textos.add(linha.texto)
    if not excedentes:
        return resultado
    return "\n".join([resultado, *excedentes]) if resultado else "\n".join(excedentes)


def mesclar_comentario(antigo: Any, novo: Any = None, *, servico: str | None = None) -> str:
    """Mescla por slot preservando excedente de outro serviço (ver acima)."""
    resultado = _mesclar(_normalizar_legado(antigo), _normalizar_legado(novo), servico=servico)
    return _preservar_excedentes(antigo, resultado)


def atualizar_comentario(antigo: Any, *, servico: str | None = None, **valores: Any) -> str:
    """``mesclar_comentario`` com os slots como palavras-chave."""
    return mesclar_comentario(antigo, valores, servico=servico)


def forcar_ordem_canonica_comentario(comentario: Any) -> str:
    """Ordem canônica forçada (``tags``), sem perder outro serviço."""
    resultado = _forcar(_normalizar_legado(comentario))
    return _preservar_excedentes(comentario, resultado)


def restaurar_excedentes(
    path: str,
    comentario: Any,
    *,
    aplicar_link_tags: bool = True,
    remover_link_tags: Any = frozenset(),
) -> bool:
    """Regrava o COMMENT final se a gravação do núcleo derrubou excedente.

    O ``gravar_tags`` do ultra-core novo ordena o COMMENT na escrita e
    a deduplicação por slot derruba o link de outro serviço que a
    ponte preservou no fim (biblioteca mista). Sem excedente, não toca
    no arquivo; com excedente, o COMMENT final volta verbatim via
    mutagen (FLAC ``COMMENT``, MP3 ``COMM``, M4A ``©cmt``), depois da
    gravação normal -- link tags já derivadas do COMMENT final.
    """
    valores = [valor for valor in _valores(comentario) if valor.strip()]
    texto = "\n".join(valores).strip()
    if not texto:
        return False
    linhas = _analisar(texto)
    primeiras = _primeiras(linhas)
    tem_excedente = any(
        linha.tecnica
        and linha.valor
        and primeiras.get(linha.slot) is not linha
        and servico_da_linha(linha)
        and servico_da_linha(primeiras[linha.slot])
        and servico_da_linha(linha).casefold() != servico_da_linha(primeiras[linha.slot]).casefold()
        for linha in linhas
        if linha.slot in primeiras
    )
    if not tem_excedente:
        return False
    import os

    # Link tags derivadas do COMMENT final (com o excedente): a
    # gravação do núcleo derivou do COMMENT já deduplicado por slot e
    # a tag do outro serviço sumiria junto.
    urls: dict[str, str] = {}
    descricoes: dict[str, str] = {}
    try:
        from ultra_core.tags import urls_do_comentario

        from tidal_dl.tags.metadata import vocabulario_tidal

        vocabulario = vocabulario_tidal()
        urls = urls_do_comentario(texto, vocabulario) if aplicar_link_tags else {}
        urls = {campo: url for campo, url in urls.items() if campo not in remover_link_tags}
        descricoes = {campo: descricao for _prefixo, campo, descricao in vocabulario.links}
    except Exception:
        urls = {}
    ext = os.path.splitext(str(path))[1].lower()
    if ext == ".flac":
        from mutagen.flac import FLAC

        audio_flac = FLAC(path)
        audio_flac["COMMENT"] = valores
        for campo, url in urls.items():
            audio_flac[campo] = [url]
        audio_flac.save()
    elif ext in (".m4a", ".mp4"):
        from mutagen.mp4 import MP4, MP4FreeForm

        audio_mp4 = MP4(path)
        audio_mp4["\xa9cmt"] = valores
        for campo, url in urls.items():
            audio_mp4[f"----:com.apple.iTunes:{campo}"] = [MP4FreeForm(url.encode("utf-8"))]
        audio_mp4.save()
    elif ext == ".mp3":
        from mutagen.id3 import COMM, ID3, WXXX, ID3NoHeaderError

        try:
            tags = ID3(path)
        except ID3NoHeaderError:
            tags = ID3()
        # Só o COMM sem descrição é o COMMENT; frame auxiliar com
        # descrição (iTunNORM etc.) é de outro programa e fica intacto.
        principal = next(
            (frame for frame in tags.getall("COMM") if not str(frame.desc or "").strip()),
            None,
        )
        if principal is not None:
            principal.text = valores
        else:
            tags.add(COMM(encoding=3, lang="eng", desc="", text=valores))
        for campo, url in urls.items():
            descricao = descricoes.get(campo, campo)
            tags.delall(f"WXXX:{descricao}")
            tags.add(WXXX(encoding=3, desc=descricao, url=url))
        tags.save(path)
    else:
        return False
    return True
