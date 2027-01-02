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

try:  # ultra-core #137: cálculo central da pasta/template
    from ultra_core.qualidade import (
        agregar_qualidades_de_arquivos as _agregar_arquivos_core,
    )
    from ultra_core.qualidade import (
        qualidade_de_registro as _qualidade_registro_core,
    )
    from ultra_core.qualidade import (
        valores_template_agregado as _valores_agregado_core,
    )
    from ultra_core.qualidade import (
        valores_template_faixa as _valores_faixa_core,
    )
except Exception:  # núcleo publicado anterior: pontes locais abaixo
    _agregar_arquivos_core = None
    _qualidade_registro_core = None
    _valores_agregado_core = None
    _valores_faixa_core = None

from tidal_dl.configuracao.constants import (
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
    "agregar_qualidades_de_arquivos",
    "combinar_qualidades",
    "qualidade_de_arquivo",
    "dict_agregado",
    "dict_qualidade",
    "formato_do_codec",
    "qualidade_de_dict",
    "qualidade_do_playback",
    "rotulo_pedido",
    "sondar_qualidade",
    "template_sem_vazios",
    "tier_da_qualidade",
    "valores_template_agregado",
    "valores_template_faixa",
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
    bits = _inteiro_positivo(bit_depth if bit_depth is not None else getattr(stream, "bit_depth", None))
    taxa = _inteiro_positivo(sample_rate if sample_rate is not None else getattr(stream, "sample_rate", None))
    bitrate = _inteiro_positivo(getattr(stream, "bitrate_kbps", None))
    if formato == "AAC" and bitrate is None:
        bitrate = _BITRATE_AAC_TIER.get(tier)
    return QualidadeReal(formato=formato, bits=bits, taxa_hz=taxa, bitrate_kbps=bitrate)


def qualidade_de_arquivo(caminho: Any, tags: Any = None) -> QualidadeReal:
    """Qualidade sondada do arquivo; ``[ATMOS]`` só com prova no arquivo.

    O probe do núcleo nunca afirma Atmos (``ec-3`` pode ser Dolby
    Digital Plus comum): volta ``EAC3``. Atmos só entra quando o
    arquivo é de fato um contêiner Dolby (probe ``EAC3``/``AC4``) E
    traz a evidência gravada na entrega (linha ``Qualidade: Dolby
    Atmos`` do COMMENT técnico ou tag de qualidade Atmos). Sinal do
    catálogo, pasta antiga ``[ATMOS]`` ou COMMENT num FLAC não provam
    nada: a etiqueta é a qualidade real sondada (``[FLAC 24/48]``,
    ``[EAC3 768]``...). Álbum misto Atmos+FLAC lista ambos reais no
    agregado, sem prometer Atmos p/ tudo.
    """
    sondada = sondar_qualidade(caminho) or QualidadeReal()
    if sondada.atmos or sondada.formato not in ("EAC3", "AC4"):
        return sondada
    valores: list[str] = []
    if isinstance(tags, dict):
        for chave in ("COMMENT", "QUALITY", "AUDIO_QUALITY", "AUDIOQUALITY"):
            bruto = tags.get(chave)
            if isinstance(bruto, (list, tuple)):
                valores.extend(str(v) for v in bruto)
            elif bruto:
                valores.append(str(bruto))
    else:
        try:
            from mutagen import File

            audio = File(str(caminho))
            if audio is not None and audio.tags:
                for chave, bruto in audio.tags.items():
                    nome = str(chave).upper()
                    # M4A: o COMMENT técnico mora no átomo ©cmt (sem
                    # isto, faixa Atmos reutilizada voltava EAC3 --
                    # Devin #215); MP3 COMM:..., FLAC COMMENT.
                    if (
                        nome == "©CMT"
                        or "COMMENT" in nome
                        or nome.startswith("COMM")
                        or nome.endswith(("QUALITY", "AUDIO_QUALITY"))
                    ):
                        if isinstance(bruto, (list, tuple)):
                            valores.extend(str(v) for v in bruto)
                        else:
                            valores.append(str(bruto))
        except Exception:
            pass
    for valor in valores:
        texto = valor.strip().upper()
        if texto in ("ATMOS", "DOLBY_ATMOS", "DOLBY ATMOS"):
            return QualidadeReal(atmos=True)
        for linha in valor.splitlines():
            if linha.strip().casefold() == "qualidade: dolby atmos":
                return QualidadeReal(atmos=True)
    return sondada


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
        bitrate_kbps=(probe.bitrate_kbps if probe.bitrate_kbps is not None else playback.bitrate_kbps),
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


def dict_qualidade(qualidade: Optional[QualidadeReal], *, tier: str = "") -> dict[str, Any]:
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
        dados["sampling_rate"] = int(taxa_khz) if float(taxa_khz).is_integer() else taxa_khz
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
        "grupos": [{**dict_qualidade(q), "faixas": contagem} for q, contagem in agregado.grupos],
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
    if _qualidade_registro_core is not None:
        # Conversão única do núcleo (#137): taxa kHz ou Hz, UNKNOWN
        # sem inventar, EAC3 sem deduzir Atmos.
        qualidade = _qualidade_registro_core(
            dados.get("formato") or dados.get("format"),
            dados.get("bit_depth"),
            dados.get("sampling_rate"),
            dados.get("bitrate_kbps"),
            atmos=bool(dados.get("atmos")),
        )
        return qualidade if qualidade.conhecida else None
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


def _khz_template(taxa_hz: Optional[int]) -> Any:
    if not taxa_hz:
        return ""
    khz = taxa_hz / 1000
    return int(khz) if float(khz).is_integer() else khz


def valores_template_faixa(qualidade: Optional[QualidadeReal]) -> dict[str, Any]:
    """Placeholders de qualidade de UMA faixa, pela real dela (#137).

    Uniforme/faixa: ``quality_tag`` é o sufixo da pasta sem colchetes
    (``FLAC 24/48``, ``AAC 320``); desconhecida sai tudo vazio -- a
    limpeza do template tira o ``[]`` órfão em vez de prometer o
    teto. ``{quality}`` (tier do Tidal) continua local: é vocabulário
    do programa, não do núcleo.
    """
    if _valores_faixa_core is not None:
        valores = dict(_valores_faixa_core(qualidade))
    elif qualidade is None or not qualidade.conhecida:
        valores = {
            "quality_tag": "",
            "format": "",
            "bit_depth": "",
            "sampling_rate": "",
            "bitrate_kbps": "",
        }
    else:
        valores = {
            "quality_tag": qualidade.rotulo_pasta,
            "format": "ATMOS" if qualidade.atmos else (qualidade.formato or ""),
            "bit_depth": qualidade.bits if qualidade.bits is not None else "",
            "sampling_rate": _khz_template(qualidade.taxa_hz),
            "bitrate_kbps": qualidade.bitrate_kbps if qualidade.bitrate_kbps is not None else "",
        }
    # Atmos: o núcleo devolve format vazio (Atmos é a qualidade);
    # template antigo do tidal espera {format}=ATMOS.
    if qualidade is not None and qualidade.atmos and not valores.get("format"):
        valores["format"] = "ATMOS"
    valores["quality"] = tier_da_qualidade(qualidade)
    return valores


def valores_template_agregado(agregado: AgregadoQualidade) -> dict[str, Any]:
    """Placeholders da pasta do álbum/playlist, pelo agregado real.

    Uniforme: ``[FLAC 24/48]``. Misto: a tag lista as distintas
    reais e ``bit_depth``/``sampling_rate``/``bitrate_kbps`` saem
    vazios -- nunca a maior faixa prometida pelas outras; ``format``
    é o formato comum (misto FLAC continua ``FLAC``). ``{quality}``
    é o tier real entregue, ``MIXED`` no misto (vocabulário local).
    """
    if _valores_agregado_core is not None:
        valores = dict(_valores_agregado_core(agregado))
    elif not agregado.distintas:
        valores = {
            "quality_tag": "",
            "format": "",
            "bit_depth": "",
            "sampling_rate": "",
            "bitrate_kbps": "",
        }
    else:
        formato_comum = getattr(agregado, "formato_comum", None)
        if formato_comum is None and agregado.uniforme:
            formato_comum = agregado.formato
        valores = {
            "quality_tag": agregado.quality_tag,
            "format": formato_comum or "",
            "bit_depth": agregado.bit_depth if agregado.bit_depth is not None else "",
            "sampling_rate": _khz_template(agregado.taxa_hz),
            "bitrate_kbps": agregado.bitrate_kbps if agregado.bitrate_kbps is not None else "",
        }
    if agregado.atmos and not valores.get("format"):
        valores["format"] = "ATMOS"
    valores["quality"] = (
        tier_da_qualidade(agregado.distintas[0]) if agregado.uniforme else ("MIXED" if agregado.misto else "")
    )
    # O agregado real vence quality_tag velho/teto no nome_pasta_album
    # do núcleo novo; em núcleo antigo a chave extra é ignorada. No
    # Atmos uniforme ele NÃO vai: o recálculo do núcleo apaga o
    # format=ATMOS da ponte (Atmos é sinal separado do formato lá) e
    # template {format}/... perdia o destino (Devin #215); os valores
    # acima já são os do agregado real, sem tag velha p/ vencer.
    if not agregado.atmos:
        valores["agregado_qualidade"] = agregado
    return valores


def agregar_qualidades_de_arquivos(arquivos: Any, *, sondar: Any = None) -> AgregadoQualidade:
    """Agregado sondando cada arquivo (organize/retroativo, #137).

    Uniforme vira ``[FLAC 24/48]``, misto lista as distintas sem
    prometer a maior nem dividir o álbum, ilegível conta como
    desconhecida. ``sondar`` injetável p/ probe já cacheado.
    """
    if _agregar_arquivos_core is not None:
        return _agregar_arquivos_core(arquivos, sondar=sondar)
    probe = sondar if sondar is not None else qualidade_de_arquivo
    return agregar_qualidades(probe(caminho) for caminho in arquivos)


def codec_dolby(codec: Any) -> bool:
    texto = str(codec or "").lower()
    return any(token in texto for token in DOLBY_CODECS)


def template_sem_vazios(template: str, values: dict) -> str:
    """Placeholder de qualidade vazio sai com o entorno dele.

    Misto/desconhecida: ``{bit_depth}``/``{sampling_rate}``/
    ``{format}``/``{quality_tag}``/``{quality}`` vazios não deixam
    espaço duplo nem órfão (``[FLAC ]``, ``bit kHz Song``, ``[]``).
    """
    for chave in ("bit_depth", "sampling_rate", "format", "quality_tag", "quality", "bitrate_kbps"):
        if values.get(chave) not in ("", None):
            continue
        marcador = "{" + chave + "}"
        for padrao in (
            f" [{marcador}]",
            f"[{marcador}]",
            f"{marcador}bit",
            f"{marcador} kHz",
            f"{marcador}kHz",
            f"/{marcador}",
            f"{marcador}/",
            f" {marcador}",
            f"{marcador} ",
        ):
            template = template.replace(padrao, "")
    return template
