"""Qualidade real do conteúdo no vocabulário do Tidal.

Regra aprovada pelo Eduardo (fatia "qualidade real em tudo",
2026-12-15): bits/taxa/bitrate só aparecem quando são reais e
conhecidos da faixa -- nunca o teto do nível configurado (o antigo
"192 kHz" fixo do tier 4) como se fosse do conteúdo. A base de
rótulos/agregação/probe é o ``ultra_core.qualidade`` (0.8); aqui fica
só o que é do Tidal: nomes dos tiers, o codec do manifesto e a
combinação das fontes de uma faixa, nesta ordem de confiança:

1. probe do arquivo real (``sondar_qualidade``, mutagen);
2. STREAMINFO do remux fMP4->FLAC;
3. campos reais do playback (``bitDepth``/``sampleRate`` quando a
   resposta os traz -- presença/unidade NÃO verificadas contra conta
   real; campo ausente degrada para qualidade parcial/desconhecida,
   nunca para um default inventado).

Atmos só com sinal real de Atmos: ``audioMode=DOLBY_ATMOS`` no
playback ou o tier Atmos pedido ao catálogo e confirmado pelo stream
Dolby devolvido. Codec ``ec-3`` sozinho é EAC3, nunca Atmos deduzido
(mesma limitação documentada no probe do núcleo).

Exceção documentada, por definição do tier entregue: AAC do tier
``HIGH`` é "AAC 320 kbps" e do ``LOW`` é "AAC 96 kbps" quando o probe
do arquivo não informa o bitrate -- é o nome do tier que o playback
confirmou, não um default de bits/taxa PCM (AAC nunca ganha
``16bit/44,1kHz``). Com probe, o bitrate do arquivo vence.
"""

from __future__ import annotations

from typing import Any, Optional

from ultra_core.qualidade import (
    AgregadoQualidade,
    QualidadeReal,
    agregar_qualidades,
    sondar_qualidade,
)

from tidal_dl.constants import (
    DOLBY_ATMOS_TIER,
    DOLBY_CODECS,
    QUALITY_BY_NAME,
    QUALITY_LABELS,
    QUALITY_NAMES,
)

__all__ = [
    "AgregadoQualidade",
    "QualidadeReal",
    "agregar_qualidades",
    "combinar_qualidades",
    "dict_agregado",
    "dict_qualidade",
    "formato_do_codec",
    "qualidade_de_dict",
    "qualidade_do_playback",
    "rotulo_catalogo",
    "rotulo_pedido",
    "sondar_qualidade",
    "template_sem_vazios",
    "tier_da_qualidade",
]

# Bitrate nominal que DEFINE os tiers AAC (ver docstring do módulo).
_BITRATE_AAC_TIER = {"LOW": 96, "HIGH": 320}


def rotulo_pedido(rank: Any) -> str:
    """Qualidade pedida no cabeçalho: ``Hi-Res Lossless (FLAC 24-bit, taxa por faixa)``.

    É o tier configurado/pedido, nomeado como pedido -- sem prometer
    taxa nenhuma do conteúdo (a taxa é por faixa e só o playback/
    arquivo diz).
    """
    try:
        rank = int(rank)
    except (TypeError, ValueError):
        return "?"
    nome = QUALITY_NAMES.get(rank)
    descricao = QUALITY_LABELS.get(rank)
    if not nome:
        return "?"
    return f"{nome} ({descricao})" if descricao else nome


def rotulo_catalogo(rank: Any) -> str:
    """Máximo que o catálogo anuncia: ``Lossless (FLAC 16-bit/44,1 kHz)``."""
    return rotulo_pedido(rank)


def formato_do_codec(codec: Any) -> Optional[str]:
    """Codec do manifesto/arquivo -> formato (``flac``/``mp4a.40.2``/``ec-3``)."""
    texto = str(codec or "").strip().lower()
    if not texto:
        return None
    if "flac" in texto:
        return "FLAC"
    if texto.startswith("mp4a") or "aac" in texto:
        return "AAC"
    if "mp3" in texto or texto in ("mp4a.6b", "mp4a.69"):
        return "MP3"
    if texto in ("ec-3", "eac3", "ec+3", "e-ac-3"):
        return "EAC3"
    if texto in ("ac-4", "ac4"):
        return "AC4"
    if texto in ("ac-3", "ac3"):
        return "AC3"
    if "alac" in texto:
        return "ALAC"
    if "opus" in texto:
        return "OPUS"
    return texto.split(".")[0].upper()


def _inteiro_positivo(valor: Any) -> Optional[int]:
    if isinstance(valor, bool):
        return None
    if isinstance(valor, int):
        return valor if valor > 0 else None
    if isinstance(valor, float) and valor > 0 and valor.is_integer():
        return int(valor)
    if isinstance(valor, str) and valor.strip().isdigit():
        return int(valor.strip()) or None
    return None


def sinal_atmos_stream(stream: Any) -> bool:
    """Sinal real de Atmos do playback (nunca deduzido só do codec)."""
    if getattr(stream, "atmos", False):
        return True
    if str(getattr(stream, "audio_mode", "") or "").upper() == DOLBY_ATMOS_TIER:
        return True
    return str(getattr(stream, "quality", "") or "").upper() == DOLBY_ATMOS_TIER


def qualidade_do_playback(
    stream: Any,
    *,
    bit_depth: Any = None,
    sample_rate: Any = None,
    sinal_atmos: bool = False,
) -> QualidadeReal:
    """Qualidade que o playback de fato informou (sem default inventado).

    ``bit_depth``/``sample_rate`` são os valores já refinados pelo
    remux (STREAMINFO) quando quem chama os tem; senão valem os campos
    do manifesto, que podem vir ``None`` -- aí a qualidade fica parcial
    (só o formato) ou desconhecida, em vez de 24/96 ou 16/44,1
    assumidos.
    """
    if sinal_atmos or sinal_atmos_stream(stream):
        return QualidadeReal(atmos=True)
    tier = str(getattr(stream, "quality", "") or "").upper()
    formato = formato_do_codec(getattr(stream, "codec", ""))
    if formato is None:
        # Sem codec no manifesto, o tier entregue ainda diz a família:
        # LOW/HIGH são AAC, os demais são FLAC. Bits/taxa, não.
        if tier in _BITRATE_AAC_TIER:
            formato = "AAC"
        elif tier in QUALITY_BY_NAME:
            formato = "FLAC"
    bits = _inteiro_positivo(
        bit_depth if bit_depth is not None else getattr(stream, "bit_depth", None)
    )
    taxa = _inteiro_positivo(
        sample_rate if sample_rate is not None else getattr(stream, "sample_rate", None)
    )
    bitrate = _inteiro_positivo(getattr(stream, "bitrate_kbps", None))
    if formato == "AAC" and bitrate is None:
        bitrate = _BITRATE_AAC_TIER.get(tier)
    return QualidadeReal(
        formato=formato, bits=bits, taxa_hz=taxa, bitrate_kbps=bitrate
    )


def combinar_qualidades(
    probe: Optional[QualidadeReal],
    playback: Optional[QualidadeReal],
) -> QualidadeReal:
    """Probe do arquivo vence; playback só preenche o que o probe não sabe.

    Atmos confirmado pelo playback vence o probe (o mutagen não sabe
    afirmar Atmos e devolveria EAC3). AAC: bitrate do arquivo vence o
    nominal do tier; sem bitrate no arquivo, entra o nominal.
    """
    if playback is not None and playback.atmos:
        return playback
    if probe is None or not probe.conhecida:
        return playback or QualidadeReal()
    if playback is None or not playback.conhecida:
        return probe
    return QualidadeReal(
        formato=probe.formato or playback.formato,
        bits=probe.bits if probe.bits is not None else playback.bits,
        taxa_hz=probe.taxa_hz if probe.taxa_hz is not None else playback.taxa_hz,
        bitrate_kbps=(
            probe.bitrate_kbps
            if probe.bitrate_kbps is not None
            else playback.bitrate_kbps
        ),
    )


def tier_da_qualidade(qualidade: Optional[QualidadeReal]) -> str:
    """Tier (``HI_RES_LOSSLESS``/``LOSSLESS``/``HIGH``...) da qualidade real.

    Para o placeholder ``{quality}`` e registros: é o tier que a
    qualidade entregue representa, não o configurado. Sem dado
    suficiente, ``""`` (não inventa).
    """
    if qualidade is None or not qualidade.conhecida:
        return ""
    if qualidade.atmos:
        return DOLBY_ATMOS_TIER
    if qualidade.formato == "AAC":
        if qualidade.bitrate_kbps is not None and qualidade.bitrate_kbps <= 96:
            return "LOW"
        return "HIGH"
    if qualidade.bits is not None:
        return "HI_RES_LOSSLESS" if qualidade.bits > 16 else "LOSSLESS"
    return ""


def dict_qualidade(
    qualidade: Optional[QualidadeReal], *, tier: str = ""
) -> dict[str, Any]:
    """Qualidade real de uma faixa p/ sentinela/report/índice/hooks.

    Campos ausentes somem (nada de ``None`` disfarçado de dado);
    desconhecida sai explícita pelo ``rotulo``.
    """
    q = qualidade or QualidadeReal()
    dados: dict[str, Any] = {"rotulo": q.rotulo_curto}
    if q.atmos:
        dados["atmos"] = True
    if q.formato:
        dados["formato"] = q.formato
    if q.bits is not None:
        dados["bit_depth"] = q.bits
    if q.taxa_hz is not None:
        taxa_khz = q.taxa_hz / 1000
        dados["sampling_rate"] = (
            int(taxa_khz) if float(taxa_khz).is_integer() else taxa_khz
        )
    if q.bitrate_kbps is not None:
        dados["bitrate_kbps"] = q.bitrate_kbps
    if tier:
        dados["tier"] = tier
    return dados


def dict_agregado(agregado: AgregadoQualidade) -> dict[str, Any]:
    """Agregado explícito p/ sentinela/report/índice/hooks.

    ``formato``/``bit_depth``/``sampling_rate``/``tier`` só quando
    uniforme (compatibilidade de leitura); misto sai em ``grupos``
    com contagem, nunca como a 1ª faixa nem o mínimo disfarçado.
    """
    dados: dict[str, Any] = {
        "quality_tag": agregado.quality_tag,
        "misto": agregado.misto,
        "grupos": [
            {**dict_qualidade(q), "faixas": contagem}
            for q, contagem in agregado.grupos
        ],
        "desconhecidas": agregado.desconhecidas,
        "texto": agregado.texto_resumo(),
    }
    if agregado.uniforme:
        unica = agregado.distintas[0]
        dados["formato"] = "ATMOS" if unica.atmos else (unica.formato or "")
        if agregado.bit_depth is not None:
            dados["bit_depth"] = agregado.bit_depth
        if agregado.sampling_rate_khz is not None:
            taxa = agregado.sampling_rate_khz
            dados["sampling_rate"] = int(taxa) if float(taxa).is_integer() else taxa
        tier = tier_da_qualidade(unica)
        if tier:
            dados["tier"] = tier
    elif agregado.misto:
        dados["tier"] = "MIXED"
    return dados


def qualidade_de_dict(dados: Any) -> Optional[QualidadeReal]:
    """Reconstrói a qualidade gravada (sentinela nova); antigo/lixo -> None.

    Aceita as chaves novas (``formato``/``bit_depth``/``sampling_rate``
    em kHz/``bitrate_kbps``/``atmos``) e as do payload antigo da
    sentinela (``format``). Registro antigo sem qualidade por faixa
    devolve ``None``: quem chama sonda o arquivo em vez de herdar a
    qualidade da 1ª faixa do álbum.
    """
    if not isinstance(dados, dict) or not dados:
        return None
    if dados.get("atmos"):
        return QualidadeReal(atmos=True)
    formato = dados.get("formato") or dados.get("format")
    taxa = dados.get("sampling_rate")
    taxa_hz: Optional[int] = None
    if isinstance(taxa, (int, float)) and not isinstance(taxa, bool) and taxa > 0:
        # Gravado em kHz (96, 44.1); valor já em Hz continua Hz.
        taxa_hz = int(round(taxa * 1000)) if taxa < 1000 else int(taxa)
    qualidade = QualidadeReal(
        formato=str(formato) if formato else None,
        bits=_inteiro_positivo(dados.get("bit_depth")),
        taxa_hz=taxa_hz,
        bitrate_kbps=_inteiro_positivo(dados.get("bitrate_kbps")),
    )
    return qualidade if qualidade.conhecida else None



def codec_dolby(codec: Any) -> bool:
    texto = str(codec or "").lower()
    return any(token in texto for token in DOLBY_CODECS)


def template_sem_vazios(template: str, values: dict) -> str:
    """Placeholder de qualidade vazio sai com o entorno dele.

    Misto/desconhecida: ``{bit_depth}``/``{sampling_rate}``/
    ``{format}``/``{quality_tag}``/``{quality}`` vazios não deixam
    espaço duplo nem órfão (``[FLAC ]``, ``bit kHz Song``, ``[]``).
    """
    for chave in ("bit_depth", "sampling_rate", "format", "quality_tag", "quality"):
        if values.get(chave) not in ("", None):
            continue
        marcador = "{" + chave + "}"
        for padrao in (
            f" [{marcador}]", f"[{marcador}]",
            f"{marcador}bit", f"{marcador} kHz", f"{marcador}kHz",
            f"/{marcador}", f"{marcador}/",
            f" {marcador}", f"{marcador} ",
        ):
            template = template.replace(padrao, "")
    return template
