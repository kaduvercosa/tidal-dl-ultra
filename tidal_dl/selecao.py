"""Filtros de seleção do bloco de download (paridade com o qobuz-dl-ultra).

Funções puras, sem rede: intervalo de datas de lançamento
(``--since``/``--before``), filtro de gravadora (``--filter-label``),
blacklist de palavras (``-b/--blacklist``), ``--albums-only`` e
``--smart-discography``. Quem chama é o ``core.py``/``downloader.py``;
aqui só mora a decisão, testável sem API.

Semântica das datas (a mesma nos dois programas): ``--since`` é
inclusivo (lançamentos a partir da data) e ``--before`` também
(lançamentos até a data, inclusive). Ano isolado expande para o ano
inteiro: ``--since 2020`` = 2020-01-01 e ``--before 2020`` =
2020-12-31 -- é a expansão que o ``settings.py`` do qobuz já fazia.
Lançamento sem data conhecida NÃO é descartado pelo filtro (como o
``--filter-label`` de lá mantém item sem gravadora na listagem): sem
dado não se inventa exclusão.
"""

from __future__ import annotations

import os
import re
from datetime import date
from typing import Any, Iterable, Optional

from tidal_dl.models import Album

# ----------------------------------------------------------------------------
# Datas de lançamento (--since/--before)
# ----------------------------------------------------------------------------

_DATA_RE = re.compile(r"^\d{4}(-\d{2}-\d{2})?$")


def normalizar_data(texto: Any, *, fim: bool = False) -> Optional[str]:
    """``"2020"`` -> ``"2020-01-01"`` (ou ``"2020-12-31"`` com ``fim``).

    Data completa passa como está; vazio/None vira None. Formato
    inválido levanta ``ValueError`` com a mensagem para a pessoa --
    nunca é ignorado em silêncio (era o bug: a flag era parseada e
    não fazia nada).
    """
    bruto = str(texto or "").strip()
    if not bruto:
        return None
    if not _DATA_RE.match(bruto):
        raise ValueError(
            f"data inválida: {bruto!r} (use YYYY ou YYYY-MM-DD)"
        )
    if len(bruto) == 4:
        bruto = f"{bruto}-12-31" if fim else f"{bruto}-01-01"
    try:
        date.fromisoformat(bruto)
    except ValueError:
        raise ValueError(f"data inválida: {bruto!r} (dia/mês inexistente)") from None
    return bruto


def data_no_intervalo(
    release_date: Any, since: Optional[str], before: Optional[str]
) -> bool:
    """True se o lançamento entra no intervalo (sem data = entra)."""
    texto = str(release_date or "").strip()[:10]
    if not texto:
        return True
    if since and texto < since:
        return False
    if before and texto > before:
        return False
    return True


def album_no_intervalo(album: Album, settings: Any) -> bool:
    """Aplica ``since_date``/``before_date`` das settings a um álbum."""
    return data_no_intervalo(
        album.release_date,
        getattr(settings, "since_date", None),
        getattr(settings, "before_date", None),
    )


# ----------------------------------------------------------------------------
# Gravadora (--filter-label)
# ----------------------------------------------------------------------------


def normalizar_filtro_gravadora(valor: Any) -> Optional[str]:
    """Nome ou URL de gravadora -> texto do filtro (vazio vira None).

    O Tidal não tem página/ID de gravadora no cliente da API usado
    aqui (o modelo só captura o nome, ``Album.label``); por isso o
    filtro é por nome (contido, sem diferenciar maiúsculas), como o
    ``label_matches`` do qobuz faz com o nome. URL colada de outro
    serviço é reduzida ao último trecho do caminho, igual ao
    ``normalize_label_filter`` de lá.
    """
    texto = str(valor or "").strip()
    if not texto:
        return None
    if "label/" in texto:
        texto = texto.split("?", 1)[0].rstrip("/").split("/")[-1]
    return texto or None


def gravadora_casa(label: Any, filtro: Any) -> bool:
    """True se a gravadora casa com o filtro (sem filtro = tudo casa).

    Gravadora ausente NÃO casa quando há filtro: na conferência final
    (download do álbum) não dá para afirmar que é a gravadora pedida.
    Na listagem do artista quem chama mantém o item sem gravadora e
    confere de novo no download, como no qobuz.
    """
    filtro = normalizar_filtro_gravadora(filtro)
    if not filtro:
        return True
    nome = str(label or "").strip()
    return bool(nome) and filtro.lower() in nome.lower()


# ----------------------------------------------------------------------------
# Blacklist (-b/--blacklist)
# ----------------------------------------------------------------------------


def carregar_blacklist(caminho: Any) -> list[str]:
    """Padrões do arquivo (um por linha, ``#`` comenta), minúsculos.

    Arquivo ausente devolve lista vazia sem erro: o padrão do
    config.ini é ``blacklist.txt`` (igual ao qobuz) e ele só vale se
    existir no diretório atual. Quem passa ``-b ARQUIVO`` explicitamente
    e erra o caminho é avisado por quem chama (``core.py``), que sabe
    se o caminho veio da flag.
    """
    if not caminho or not os.path.isfile(os.path.expanduser(str(caminho))):
        return []
    with open(os.path.expanduser(str(caminho)), encoding="utf-8") as fh:
        return [
            linha.strip().lower()
            for linha in fh
            if linha.strip() and not linha.lstrip().startswith("#")
        ]


def na_blacklist(titulo: Any, versao: Any, padroes: Iterable[str]) -> bool:
    """True se algum padrão aparece como palavra inteira no título.

    Mesma regra do qobuz: ``(?<!\\w)padrão(?!\\w)`` sobre
    ``"título (versão)"`` em minúsculas -- "live" barra "(Live)" mas
    não "Alive".
    """
    base = str(titulo or "")
    versao = str(versao or "")
    nome = f"{base} ({versao})" if versao else base
    nome = nome.lower()
    return any(
        re.search(rf"(?<!\w){re.escape(padrao)}(?!\w)", nome)
        for padrao in padroes
        if padrao
    )


# ----------------------------------------------------------------------------
# --albums-only e --smart-discography
# ----------------------------------------------------------------------------

_VA = {"various artists", "va", "vários artistas", "varios artistas"}


def albums_only_descarta(album: Album) -> bool:
    """True se o ``--albums-only`` pula este lançamento.

    Igual ao qobuz: só álbum "de verdade" entra -- single, EP e
    coletânea de vários artistas (VA) ficam fora. O tipo é o
    ``release_type`` unificado do núcleo (contagem/título), o mesmo
    que nomeia a pasta, não o ``type`` cru da API.
    """
    if album.release_type != "Album":
        return True
    return album.album_artist.strip().lower() in _VA


def _essencia(titulo: str) -> str:
    """Título sem parênteses/colchetes finais, minúsculo (agrupa edições)."""
    achou = re.match(r"([^\(\[]+)(?:\s*[\(\[][^\)\]]*[\)\]])*\s*$", titulo or "")
    return (achou.group(1) if achou else str(titulo or "")).strip().lower()


_REMASTER = re.compile(r"(?i)(re)?master(ed)?")
_EXTRA = re.compile(r"(?i)(anniversary|deluxe|live|collector|demo|expanded)")


def _qualidade_rank(album: Album) -> int:
    return album.max_quality_rank if album.max_quality_rank is not None else -1


def smart_discography(
    albums: list[Album], artista_pedido: str = ""
) -> list[Album]:
    """Filtra spam/tributos da discografia de um artista.

    Adaptação do ``smart_discography_filter`` do qobuz ao modelo do
    Tidal (sem ``maximum_bit_depth``/``maximum_sampling_rate`` por
    álbum na listagem: o degrau comparável é o tier de qualidade
    ``audioQuality``). Por grupo de título essencial mantém uma só
    versão: a do artista pedido, na maior qualidade; se há remaster
    no grupo, as versões sem remaster saem; edições extra
    (deluxe/live/anniversary...) só ficam se forem a única opção do
    grupo (o qobuz chama com ``skip_extras=True``). A ordem original
    da lista é preservada entre os mantidos.
    """
    grupos: dict[str, list[Album]] = {}
    for album in albums:
        grupos.setdefault(_essencia(album.title), []).append(album)

    manter: set[int] = set()
    pedido = (artista_pedido or "").strip().lower()
    for grupo in grupos.values():
        candidatos = grupo
        if pedido:
            do_artista = [
                a for a in candidatos if a.album_artist.strip().lower() == pedido
            ]
            if do_artista:
                candidatos = do_artista
        if any(_REMASTER.search(f"{a.title} {a.version}") for a in candidatos):
            remasters = [
                a for a in candidatos if _REMASTER.search(f"{a.title} {a.version}")
            ]
            if remasters:
                candidatos = remasters
        sem_extra = [
            a for a in candidatos if not _EXTRA.search(f"{a.title} {a.version}")
        ]
        if sem_extra:
            candidatos = sem_extra
        melhor = max(candidatos, key=_qualidade_rank)
        manter.add(id(melhor))
    return [a for a in albums if id(a) in manter]
