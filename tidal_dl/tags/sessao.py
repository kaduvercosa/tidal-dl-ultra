"""Sessão de leitura de um arquivo de áudio: um parse só por arquivo.

Ponte local compatível com o ultra-core 0.9.4 publicado, que ainda não
expõe sessão (``ler_tags``/``ler_capa``/``sondar_qualidade`` abrem o
arquivo cada um): aqui o mutagen abre o arquivo UMA vez e daí saem
tags (mesmo dicionário estilo Vorbis do ``ler_tags`` do núcleo, com o
vocabulário do Tidal para os links WXXX), capas embutidas, duração,
MD5 do FLAC e a qualidade real do probe. O objeto mutagen fica
retido em ``ArquivoAudio.audio`` p/ quem grava na mesma sessão
(lyrics) não reabrir o arquivo; quem só lê pode ignorá-lo.

O espelho de leitura (FLAC/ID3/M4A) segue o ``ultra_core.tags`` 0.9.4
campo a campo; os testes de equivalência comparam o dicionário daqui
com o do núcleo nos três formatos, para a ponte não divergir em
silêncio. Nada aqui grava: escrita continua pelo núcleo
(``gravar_tags``), que preserva desconhecidas e deriva link tags.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Optional

# Frame ID3 -> chave Vorbis (inverso do mapa de escrita do núcleo).
_ID3_INVERSO = {
    "TIT2": "TITLE",
    "TPE1": "ARTIST",
    "TPE2": "ALBUMARTIST",
    "TALB": "ALBUM",
    "TCON": "GENRE",
    "TDRC": "DATE",
    "TCOP": "COPYRIGHT",
    "TBPM": "BPM",
    "TSRC": "ISRC",
    "TCOM": "COMPOSER",
    "TPUB": "LABEL",
    "TPE3": "CONDUCTOR",
    "TEXT": "LYRICIST",
    "TOPE": "PERFORMER",
    "TIT1": "WORK",
    "TMED": "MEDIATYPE",
    "TENC": "ENCODER",
    "TLAN": "LANGUAGE",
    "TSOP": "ARTISTSORT",
    "TSO2": "ALBUMARTISTSORT",
    "TSOA": "ALBUMSORT",
    "TSOT": "TITLESORT",
    "TCMP": "COMPILATION",
}
_MB_TXXX_INVERSO = {
    "MusicBrainz Album Id": "MUSICBRAINZ_ALBUMID",
    "MusicBrainz Artist Id": "MUSICBRAINZ_ARTISTID",
}
_MB_UFID_OWNER = "http://musicbrainz.org"

_M4A_INVERSO = {
    "\xa9nam": "TITLE",
    "\xa9ART": "ARTIST",
    "aART": "ALBUMARTIST",
    "\xa9alb": "ALBUM",
    "\xa9gen": "GENRE",
    "\xa9day": "DATE",
    "cprt": "COPYRIGHT",
    "\xa9lyr": "LYRICS",
    "\xa9wrt": "COMPOSER",
    "\xa9cmt": "COMMENT",
    "\xa9too": "ENCODER",
    "\xa9wrk": "WORK",
    "soar": "ARTISTSORT",
    "soaa": "ALBUMARTISTSORT",
    "soal": "ALBUMSORT",
    "sonm": "TITLESORT",
}


@dataclass
class ArquivoAudio:
    """Tudo que um parse entrega; ``tags`` é o dicionário do núcleo."""

    caminho: str
    tags: dict[str, list[str]] = field(default_factory=dict)
    capas: list[bytes] = field(default_factory=list)
    duracao_s: float = 0.0
    md5_flac: int = 0
    qualidade: Any = None  # QualidadeReal do probe, ou None
    # Fonte da letra no MP3 (descrição do USLT), p/ o lyrics não reler.
    letra_fonte_uslt: str = ""
    # Objeto mutagen do parse (sessão de escrita do lyrics); não é
    # parte do dicionário de tags nem deve ser retido além do worker.
    audio: Any = field(default=None, repr=False, compare=False)

    @property
    def capa(self) -> Optional[bytes]:
        return self.capas[0] if self.capas else None

    def primeiro(self, *chaves: str) -> str:
        for chave in chaves:
            valores = self.tags.get(chave) or []
            if valores and str(valores[0]).strip():
                return str(valores[0]).strip()
        return ""


def _kbps(bitrate: Any) -> Optional[int]:
    try:
        valor = int(bitrate)
    except (TypeError, ValueError):
        return None
    return round(valor / 1000) if valor > 0 else None


def _qualidade_de(ext: str, info: Any) -> Any:
    """Mesma regra do ``sondar_qualidade`` do núcleo, do ``info`` aberto."""
    if info is None:
        return None
    from ultra_core.qualidade import QualidadeReal  # noqa: PLC0415

    if ext == ".flac":
        return QualidadeReal(
            formato="FLAC",
            bits=getattr(info, "bits_per_sample", None),
            taxa_hz=getattr(info, "sample_rate", None),
        )
    if ext == ".mp3":
        return QualidadeReal(formato="MP3", bitrate_kbps=_kbps(getattr(info, "bitrate", None)))
    codec = str(getattr(info, "codec", "") or "").strip().lower()
    if not codec:
        return None
    bitrate = _kbps(getattr(info, "bitrate", None))
    if codec.startswith("mp4a"):
        formato = "MP3" if codec in ("mp4a.6b", "mp4a.69") else "AAC"
        return QualidadeReal(formato=formato, bitrate_kbps=bitrate)
    if codec == "alac":
        return QualidadeReal(
            formato="ALAC",
            bits=getattr(info, "bits_per_sample", None),
            taxa_hz=getattr(info, "sample_rate", None),
        )
    if codec in ("ec-3", "ac-3", "ac-4"):
        return QualidadeReal(
            formato={"ec-3": "EAC3", "ac-3": "AC3", "ac-4": "AC4"}[codec], bitrate_kbps=bitrate
        )
    formato = codec.split(".")[0].upper()
    if bitrate is not None:
        return QualidadeReal(formato=formato, bitrate_kbps=bitrate)
    return QualidadeReal(
        formato=formato,
        bits=getattr(info, "bits_per_sample", None),
        taxa_hz=getattr(info, "sample_rate", None),
    )


def _separar_numero_total(texto: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    if not texto:
        return None, None
    numero, _, total = str(texto).partition("/")
    return (numero.strip() or None), (total.strip() or None)


def _tags_id3(audio: Any, vocabulario: Any) -> tuple[dict[str, list[str]], list[bytes], str]:
    import mutagen.id3 as id3  # noqa: PLC0415

    resultado: dict[str, list[str]] = {}
    capas: list[bytes] = []
    fonte_uslt = ""
    descricoes_link = {descricao: campo for _, campo, descricao in vocabulario.links} if vocabulario else {}
    for frame in audio.values():
        fid = frame.FrameID
        if fid == "APIC":
            if getattr(frame, "data", None):
                capas.append(bytes(frame.data))
        elif fid == "TXXX":
            chave = _MB_TXXX_INVERSO.get(frame.desc, frame.desc.upper())
            resultado[chave] = [str(v) for v in frame.text]
        elif fid == "WXXX":
            chave = descricoes_link.get(frame.desc, frame.desc.upper())
            resultado[chave] = [str(frame.url)]
        elif fid == "USLT":
            if frame.desc == "UNSYNCEDLYRICS":
                resultado["UNSYNCEDLYRICS"] = [str(frame.text)]
            else:
                resultado["LYRICS"] = [str(frame.text)]
                fonte_uslt = str(frame.desc or "")
        elif fid == "COMM":
            if not frame.desc:
                resultado["COMMENT"] = [str(v) for v in frame.text]
        elif fid == "UFID":
            if frame.owner == _MB_UFID_OWNER:
                resultado["MUSICBRAINZ_TRACKID"] = [frame.data.decode("ascii", "replace")]
        elif fid in ("TRCK", "TPOS"):
            valores = [str(v) for v in frame.text]
            numero, total = _separar_numero_total(valores[0] if valores else None)
            nomes = ("TRACKNUMBER", "TRACKTOTAL") if fid == "TRCK" else ("DISCNUMBER", "DISCTOTAL")
            if numero:
                resultado[nomes[0]] = [numero]
            if total:
                resultado[nomes[1]] = [total]
        elif isinstance(frame, id3.TextFrame):
            resultado[_ID3_INVERSO.get(fid, fid)] = [str(v) for v in getattr(frame, "text", [])]
    return resultado, capas, fonte_uslt


def _tags_m4a(audio: Any) -> tuple[dict[str, list[str]], list[bytes]]:
    resultado: dict[str, list[str]] = {}
    capas: list[bytes] = []
    for atomo, bruto in (audio.tags or {}).items():
        if atomo == "covr":
            capas = [bytes(capa) for capa in (bruto or []) if capa]
            continue
        valores = bruto if isinstance(bruto, list) else [bruto]
        if atomo in ("trkn", "disk"):
            numero, total = ([*list(valores[0]), 0, 0])[:2] if valores else (0, 0)
            nomes = ("TRACKNUMBER", "TRACKTOTAL") if atomo == "trkn" else ("DISCNUMBER", "DISCTOTAL")
            if numero:
                resultado[nomes[0]] = [str(numero)]
            if total:
                resultado[nomes[1]] = [str(total)]
        elif atomo == "tmpo":
            resultado["BPM"] = [str(v) for v in valores]
        elif atomo == "rtng":
            resultado["ITUNESADVISORY"] = [str(v) for v in valores]
        elif atomo == "cpil":
            resultado["COMPILATION"] = ["1" if v else "0" for v in valores]
        elif atomo.startswith("----:"):
            chave = atomo.rsplit(":", 1)[-1].upper()
            resultado[chave] = [bytes(v).decode("utf-8", "replace") for v in valores]
        elif atomo in _M4A_INVERSO:
            resultado[_M4A_INVERSO[atomo]] = [str(v) for v in valores]
        else:
            resultado[atomo] = [str(v) for v in valores]
    return resultado, capas


def abrir_audio(caminho: str, *, vocabulario: Any = None) -> ArquivoAudio:
    """Um parse: tags + capas + duração + MD5 + qualidade real.

    Levanta o mesmo que o ``ler_tags`` do núcleo levantaria (extensão
    sem suporte, arquivo ilegível); MP3 sem header ID3 devolve tags
    vazias com a duração do MP3, como o núcleo devolve ``{}``.
    """
    destino = str(caminho)
    ext = os.path.splitext(destino)[1].lower()
    if vocabulario is None:
        from tidal_dl.tags.metadata import vocabulario_tidal  # noqa: PLC0415

        vocabulario = vocabulario_tidal()
    if ext == ".flac":
        from mutagen.flac import FLAC  # noqa: PLC0415

        audio: Any = FLAC(destino)
        tags = {chave.upper(): [str(v) for v in valores] for chave, valores in (audio.tags or {}).items()}
        capas = [bytes(pic.data) for pic in audio.pictures if pic.data]
        info = audio.info
        return ArquivoAudio(
            caminho=destino,
            tags=tags,
            capas=capas,
            duracao_s=float(getattr(info, "length", 0) or 0),
            md5_flac=int(getattr(info, "md5_signature", 0) or 0),
            qualidade=_qualidade_de(ext, info),
            audio=audio,
        )
    if ext == ".mp3":
        import mutagen.id3 as id3  # noqa: PLC0415
        from mutagen.mp3 import MP3  # noqa: PLC0415

        try:
            audio = MP3(destino)  # parse único: info + tags ID3 juntos
        except Exception:
            # MP3 sem frame MPEG (só ID3): o ler_tags do núcleo devolve
            # as tags mesmo assim; espelhar em vez de levantar.
            try:
                cabecalho = id3.ID3(destino)
            except Exception:
                cabecalho = id3.ID3()
            tags, capas, fonte = _tags_id3(cabecalho, vocabulario)
            return ArquivoAudio(
                caminho=destino, tags=tags, capas=capas, letra_fonte_uslt=fonte
            )
        tags, capas, fonte = _tags_id3(audio.tags or id3.ID3(), vocabulario)
        return ArquivoAudio(
            caminho=destino,
            tags=tags,
            capas=capas,
            duracao_s=float(getattr(audio.info, "length", 0) or 0),
            qualidade=_qualidade_de(ext, audio.info),
            letra_fonte_uslt=fonte,
            audio=audio,
        )
    if ext in (".m4a", ".mp4"):
        from mutagen.mp4 import MP4  # noqa: PLC0415

        audio = MP4(destino)
        tags, capas = _tags_m4a(audio)
        return ArquivoAudio(
            caminho=destino,
            tags=tags,
            capas=capas,
            duracao_s=float(getattr(audio.info, "length", 0) or 0),
            qualidade=_qualidade_de(ext, audio.info),
            audio=audio,
        )
    raise ValueError(f"extensão sem suporte a tags: {ext or '(sem extensão)'}")


def atualizar_tags(aberto: ArquivoAudio, *, vocabulario: Any = None) -> ArquivoAudio:
    """Rederiva tags/capas do objeto mutagen já aberto (sem reler o arquivo).

    Depois de gravar na mesma sessão (lyrics), o estado "depois" do
    diário de undo sai daqui em vez de um novo parse.
    """
    if aberto.audio is None:
        return aberto
    if vocabulario is None:
        from tidal_dl.tags.metadata import vocabulario_tidal  # noqa: PLC0415

        vocabulario = vocabulario_tidal()
    ext = os.path.splitext(aberto.caminho)[1].lower()
    audio = aberto.audio
    if ext == ".flac":
        aberto.tags = {
            chave.upper(): [str(v) for v in valores]
            for chave, valores in (audio.tags or {}).items()
        }
        aberto.capas = [bytes(pic.data) for pic in audio.pictures if pic.data]
    elif ext == ".mp3":
        import mutagen.id3 as id3  # noqa: PLC0415

        aberto.tags, aberto.capas, aberto.letra_fonte_uslt = _tags_id3(
            audio.tags or id3.ID3(), vocabulario
        )
    elif ext in (".m4a", ".mp4"):
        aberto.tags, aberto.capas = _tags_m4a(audio)
    return aberto
