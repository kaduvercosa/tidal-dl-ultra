"""``tidal-dl doctor``: checagem de saúde do ambiente, do config e dos bancos.

ORIGEM DA IDEIA
---------------
Portado dos scripts de diagnóstico do libsync (``env-doctor.sh``,
``check-sentinels.sh``, ``album-status-report.sh``, ``check-dedup.sh``),
unificados num comando só. Regras herdadas:

  * SOMENTE LEITURA, a não ser com ``--fix`` (ver ``apply_fixes``):
    não instala nada, não faz rede.
  * Níveis PASS / WARN / FAIL; só FAIL derruba o código de saída.
  * Nunca imprime segredo (tokens/senhas): só diz se existem.

As checagens recebem caminhos por parâmetro (nada de globais), então rodam
igual em teste e em produção -- e funcionam mesmo com o config.ini quebrado,
que é justamente quando alguém roda o ``doctor``.
"""

from __future__ import annotations

import configparser
import importlib
import os
import sqlite3
import stat
import sys
from dataclasses import asdict, dataclass
from typing import Any, Optional

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"

REQUIRED_MODULES = [
    "ultra_core",
    "httpx",
    "mutagen",
    "colorama",
    "prompt_toolkit",
    "tqdm",
    "segno",
    "packaging",
]
OPTIONAL_MODULES = {
    "keyring": "guardar o token no cofre do sistema (não existe no a-Shell)",
    "platformdirs": "pasta de config padrão do sistema",
    "rapidfuzz": "match fuzzy mais rápido",
    "brotli": "respostas HTTP comprimidas",
    "aiolimiter": "limitador de taxa da API (extra enhanced; sem ele, ponte local)",
    "filelock": "trava entre processos (sem ele, ponte local)",
    "wcwidth": "largura de texto no terminal (sem ele, ponte local)",
    "cryptography": "baixar vídeos com segmentos HLS criptografados (AES-128)",
    "numpy": "análise espectral no inspect (extra analyze)",
    "acoustid": "fingerprint de áudio no --find-duplicates (extra duplicates; "
    "precisa também do programa fpcalc)",
}


@dataclass
class Check:
    level: str
    name: str
    detail: str = ""


@dataclass
class Fix:
    """Resultado de uma correção tentada por ``doctor --fix``."""

    name: str
    ok: bool
    detail: str = ""


def check_python() -> Check:
    v = sys.version_info
    ver = f"{v.major}.{v.minor}.{v.micro}"
    if v < (3, 10):
        return Check(FAIL, "Python", f"{ver}: o projeto exige >= 3.10")
    return Check(PASS, "Python", ver)


def check_modules() -> list[Check]:
    out: list[Check] = []
    missing = []
    for mod in REQUIRED_MODULES:
        try:
            importlib.import_module(mod)
        except Exception:
            missing.append(mod)
    if missing:
        out.append(
            Check(
                FAIL, "Dependências", "faltando: " + ", ".join(missing) + " (pip install -U tidal-dl-ultra)"
            )
        )
    else:
        out.append(Check(PASS, "Dependências", "todas as obrigatórias importam"))
    for mod, why in OPTIONAL_MODULES.items():
        try:
            importlib.import_module(mod)
            out.append(Check(PASS, f"Opcional: {mod}", why))
        except Exception:
            out.append(Check(WARN, f"Opcional: {mod}", f"ausente ({why})"))
    return out


def check_binaries(ffmpeg_location: str = "") -> list[Check]:
    from tidal_dl.auxiliares.ffmpeg import descobrir_ffmpeg, sondar_ffmpeg
    from tidal_dl.auxiliares.utils import encontrar_binario

    checks = []
    info = descobrir_ffmpeg(ffmpeg_location)
    if info.caminho:
        sonda = sondar_ffmpeg(info)
        if sonda.motivo:
            checks.append(Check(WARN, "ffmpeg", f"{info.caminho}: {sonda.motivo}"))
        else:
            faltam = sonda.faltantes(
                muxers=["flac", "mp4", "null", "f32le"],
                demuxers=["mov", "mpegts"],
                filtros=["ebur128"],
                decodificadores=["flac", "aac", "mp3"],
                codificadores=["pcm_f32le"],
            )
            detalhe = (
                f"{info.caminho} (origem: {info.origem or 'PATH'}; "
                f"versão {sonda.versao or 'desconhecida'}; opcional: plano B "
                "do remux, --verify-download e inspect --completo/espectral)"
            )
            if faltam:
                checks.append(
                    Check(
                        WARN,
                        "ffmpeg",
                        detalhe + f"; esta build não tem {', '.join(faltam)} -- "
                        "o recurso afetado degrada como indisponível, sem "
                        "marcar áudio como corrompido",
                    )
                )
            else:
                checks.append(Check(PASS, "ffmpeg", detalhe))
        if info.ffprobe:
            versao_probe = f"versão {sonda.ffprobe_versao}; " if sonda.ffprobe_versao else ""
            checks.append(Check(PASS, "ffprobe", f"{info.ffprobe} ({versao_probe}ao lado do ffmpeg)"))
        else:
            checks.append(
                Check(
                    WARN,
                    "ffprobe",
                    "não encontrado ao lado do ffmpeg, no PATH nem em "
                    "$APPDIR/bin (só diagnóstico; o programa não exige)",
                )
            )
    else:
        # Explícito inválido ou só-wasm é WARN (o usuário apontou algo
        # que não serve); ausência simples continua PASS, é opcional.
        nivel = WARN if (ffmpeg_location or info.wasm) else PASS
        checks.append(
            Check(
                nivel,
                "ffmpeg",
                f"{info.motivo_indisponivel()} (ok: remux FLAC e vídeo "
                "TS->MP4 em Python puro; --verify-download e inspect "
                "--completo/espectral degradam com aviso)",
            )
        )
    if info.aviso_wasm and info.caminho:
        checks.append(Check(WARN, "ffmpeg.wasm", info.aviso_wasm))
    # fpcalc (Chromaprint): só o --find-duplicates usa, e degrada sem ele
    # -- WARN como no doctor do qobuz, nunca FAIL.
    fpcalc = encontrar_binario("fpcalc")
    if fpcalc:
        checks.append(Check(PASS, "fpcalc", fpcalc + " (fingerprint de áudio do --find-duplicates)"))
    else:
        checks.append(
            Check(
                WARN,
                "fpcalc",
                "ausente (instale o Chromaprint só se "
                "for usar --find-duplicates; sem ele a flag degrada "
                "para MD5/ID/metadados)",
            )
        )
    return checks


def check_platform() -> list[Check]:
    from tidal_dl.compatibilidade.plataforma import detectar_dispositivo, rotulo_dispositivo

    aparelho = detectar_dispositivo()
    detalhe = f"{rotulo_dispositivo(aparelho)} ({sys.platform})"
    if aparelho == "ios":
        detalhe += " (sem keyring; token em arquivo 0600)"
    elif aparelho == "termux":
        detalhe += " (destino padrão no Download compartilhado com termux-setup-storage)"
    return [Check(PASS, "Plataforma", detalhe)]


def check_crossplatform(fila_dir: Optional[str] = None) -> list[Check]:
    """``doctor --completo``: dispositivo, pastas nativas, terminal, fila.

    Somente leitura e sem segredo: caminhos e estado, nunca conteúdo
    de config/credencial. A linha do ultra-core diz se a regra
    cross-platform já vem do núcleo publicado ou da ponte local.
    """
    from tidal_dl.compatibilidade import plataforma as ponte

    aparelho = ponte.detectar_dispositivo()
    terminal = ponte.estado_terminal()
    checks = [
        Check(PASS, "Dispositivo", f"{ponte.rotulo_dispositivo(aparelho)} ({aparelho})"),
        Check(PASS, "Pasta de config nativa", ponte.pasta_config_nativa("tidal-dl")),
        Check(PASS, "Pasta de cache nativa", ponte.pasta_cache_nativa("tidal-dl")),
        Check(PASS, "Downloads padrão do sistema", ponte.pasta_downloads_padrao()),
        Check(
            PASS if terminal["utf8"] else WARN,
            "Terminal",
            f"encoding={terminal['encoding'] or '?'} utf8={'sim' if terminal['utf8'] else 'não'} "
            f"tty={'sim' if terminal['tty'] else 'não'} vt={'sim' if terminal['vt'] else 'não'} "
            f"NO_COLOR={'sim' if terminal['no_color'] else 'não'}",
        ),
        Check(
            PASS,
            "ultra-core cross-platform",
            "API do núcleo instalado"
            if ponte.nucleo_tem_plataforma()
            else "ponte local (núcleo publicado ainda sem ultra_core.plataforma)",
        ),
    ]
    rota = ponte.comando_notificacao("tidal-dl", "teste")
    checks.append(
        Check(
            PASS,
            "Notificação opt-in",
            f"rota disponível: {rota[0]} (liga com notificar = true ou --notificar)"
            if rota
            else "sem rota neste dispositivo (iOS usa o Atalho/ntfy)",
        )
    )
    if fila_dir:
        pendentes = 0
        try:
            pendentes = len(os.listdir(fila_dir)) if os.path.isdir(fila_dir) else 0
        except OSError:
            pendentes = 0
        checks.append(Check(PASS, "Fila", f"{fila_dir} ({pendentes} arquivo(s))"))
    return checks


def check_config(config_file: str) -> list[Check]:
    out: list[Check] = []
    if not os.path.isfile(config_file):
        return [
            Check(
                WARN,
                "config.ini",
                f"não encontrado: {config_file} (usará os padrões; `tidal-dl config reset` cria)",
            )
        ]
    out.append(Check(PASS, "config.ini", config_file))
    if os.name == "posix":
        mode = stat.S_IMODE(os.stat(config_file).st_mode)
        out.append(Check(PASS if not mode & 0o077 else WARN, "Permissão do config", oct(mode)))
    try:
        from tidal_dl.configuracao.settings import TidalDLSettings

        # Diagnóstico não grava: autocorreção só em memória aqui.
        _cfg = TidalDLSettings.from_config(config_file, persistir=False)
        _cfg.validate()
        out.append(Check(PASS, "Valores do config", "válidos"))
        out.append(
            Check(
                PASS,
                "Letras (formato/local)",
                f"lyrics_format={_cfg.lyrics_format} · lyrics_location={_cfg.lyrics_location}"
                + f" · only_synced_lyrics={str(bool(getattr(_cfg, 'only_synced_lyrics', True))).lower()}"
                + f" · lyrics_translation_layout={getattr(_cfg, 'lyrics_translation_layout', 'juntas')}"
                + (" · lyrics_ttml legado migrado" if getattr(_cfg, "lyrics_ttml", False) else ""),
            )
        )
    except Exception as exc:
        out.append(Check(FAIL, "Valores do config", str(exc)))
    # accent_color inválido não bloqueia nada (cai na cor padrão com
    # aviso), mas o doctor aponta: é o lugar de descobrir o porquê da
    # cor diferente da escrita no config.ini. Nome válido não é aviso.
    try:
        from tidal_dl.configuracao.accent import normalizar_accent
        from tidal_dl.configuracao.settings import SECTION

        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(config_file, encoding="utf-8")
        secao = SECTION if cfg.has_section(SECTION) else "DEFAULT"
        bruto = cfg.get(secao, "accent_color", fallback="")
        _aplicado, aviso = normalizar_accent(bruto)
        if aviso:
            out.append(Check(WARN, "accent_color", aviso))
    except Exception:
        pass  # config ilegível já virou FAIL acima; doctor não cai por isso
    return out


def check_credentials(credentials_file: str, *, use_keyring: bool = False) -> list[Check]:
    """Confere o login SEM mostrar o token: só existência, permissão e validade.

    Com ``use_keyring`` (config sem ``disable_keyring``), consulta o
    cofre do sistema antes do arquivo -- o mesmo lugar e o mesmo nome
    de serviço por perfil que o ``CredentialStore.load()`` usa; login
    só no keyring não pode virar "não logado" aqui.
    """
    import json
    import time

    creds = None
    where = credentials_file
    avisos: list[Check] = []
    if use_keyring:
        from tidal_dl.api.auth import CredentialStore

        # Mesmo filtro do load(): sem o extra (a-Shell) ou com backend
        # fail/null (sem cofre utilizável), vale só o arquivo.
        store = CredentialStore(credentials_file, use_keyring=True)
        kr = store._keyring()
        blob = None
        if kr is not None:
            try:
                blob = kr.get_password(store.servico_keyring, "credentials")
                if not blob and not os.path.isfile(credentials_file) and store._cofre_e_desta_config():
                    # Migração: chave legada só por perfil, sem arquivo
                    # mais novo vencendo (mesma ordem do load()).
                    blob = kr.get_password(store.servico_keyring_legado, "credentials")
            except Exception as exc:
                avisos.append(Check(WARN, "Login", f"keyring indisponível ({exc}); conferindo só o arquivo"))
        if blob:
            try:
                lidas = json.loads(blob)
            except ValueError as exc:
                return avisos + [
                    Check(FAIL, "Login", f"credenciais no keyring ilegíveis: {exc} (rode `tidal-dl login`)")
                ]
            if isinstance(lidas, dict):
                creds, where = lidas, "keyring"
    if creds is None:
        if not os.path.isfile(credentials_file):
            return avisos + [Check(WARN, "Login", "não logado (rode `tidal-dl login`)")]
        try:
            with open(credentials_file, encoding="utf-8") as fh:
                creds = json.load(fh)
        except (OSError, ValueError) as exc:
            return avisos + [Check(FAIL, "Login", f"credentials.json ilegível: {exc}")]
    if not isinstance(creds, dict):
        return avisos + [Check(FAIL, "Login", "credenciais ilegíveis (rode `tidal-dl login`)")]
    out = list(avisos)
    if where != "keyring" and os.name == "posix":
        mode = stat.S_IMODE(os.stat(credentials_file).st_mode)
        if mode & 0o077:
            out.append(
                Check(WARN, "Permissão do token", f"{oct(mode)}: outros usuários podem ler (chmod 600)")
            )
    if not creds.get("access_token"):
        return out + [Check(FAIL, "Login", "sem access_token (rode `tidal-dl login`)")]
    left = float(creds.get("token_expiry") or 0) - time.time()
    method = creds.get("auth_method", "?")
    note = "" if method == "pkce" else " (device-code: limitado a AAC; use `tidal-dl login` para Lossless)"
    if where == "keyring":
        note += " (token no keyring)"
    if left <= 0 and not creds.get("refresh_token"):
        out.append(Check(FAIL, "Login", "token expirado e sem refresh_token"))
    elif left <= 0:
        out.append(
            Check(
                PASS, "Login", f"token expirado, mas há refresh_token (renova sozinho); método={method}{note}"
            )
        )
    else:
        out.append(Check(PASS, "Login", f"token válido por {int(left // 3600)}h; método={method}{note}"))
    return out


def _pasta_normalizada(directory: str) -> str:
    """Caminho real da pasta (``~/...`` do a-Shell -> ``~/Documents``).

    Best-effort: valor quebrado (vazio/raiz) volta expandido como veio,
    p/ o doctor apontar o problema em vez de cair -- quem recusa é o
    ``validate()`` na partida do download.
    """
    from tidal_dl.auxiliares.utils import normalizar_pasta_download

    try:
        return normalizar_pasta_download(directory)
    except ValueError:
        return os.path.expanduser(directory)


def check_directory(directory: Optional[str], inventario: Any = None) -> list[Check]:
    if not directory:
        return [Check(WARN, "Pasta de downloads", "não definida")]
    directory = _pasta_normalizada(directory)
    if not os.path.isdir(directory):
        return [Check(WARN, "Pasta de downloads", f"ainda não existe: {directory}")]
    out = [Check(PASS, "Pasta de downloads", directory)]
    if not os.access(directory, os.W_OK):
        out.append(Check(FAIL, "Escrita na pasta", "sem permissão de escrita"))
    if inventario is None:
        from tidal_dl.biblioteca.inventario import levantar

        inventario = levantar(directory)
    leftovers, stuck = inventario.contagens_doctor()
    if leftovers:
        out.append(Check(WARN, "Temporários", f"{leftovers} arquivo(s) ~tmp_ de downloads interrompidos"))
    if stuck:
        out.append(
            Check(WARN, "Pastas [IN PROGRESS]", f"{stuck} (execução interrompida; rode o download de novo)")
        )
    return out


def _ro(path: str) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def check_downloads_db(db_path: str) -> list[Check]:
    if not os.path.isfile(db_path):
        return [Check(WARN, "tidal_dl.db", "ainda não existe (criado no primeiro download)")]
    try:
        conn = _ro(db_path)
        try:
            integ = conn.execute("PRAGMA integrity_check").fetchone()[0]
            if integ != "ok":
                return [Check(FAIL, "tidal_dl.db", f"integrity_check: {integ}")]
            n = conn.execute("SELECT COUNT(*) FROM downloads").fetchone()[0]
            paths = conn.execute(
                "SELECT saved_path FROM downloads WHERE media_type='album' AND saved_path != ''"
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return [Check(FAIL, "tidal_dl.db", str(exc))]
    out = [Check(PASS, "tidal_dl.db", f"{n} registro(s), integridade ok")]
    stale = sum(1 for (p,) in paths if not os.path.exists(p))
    if stale:
        out.append(
            Check(
                WARN,
                "Registros obsoletos",
                f"{stale} álbum(ns) apontam para pasta inexistente "
                "(o downloader os descarta sozinho ao tentar baixar)",
            )
        )
    return out


def check_library_db(lib_path: str) -> list[Check]:
    if not os.path.isfile(lib_path):
        return [Check(WARN, "library.db", "ainda não existe (rode `tidal-dl sync-favorites`)")]
    try:
        conn = _ro(lib_path)
        conn.row_factory = sqlite3.Row
        try:
            total = conn.execute("SELECT COUNT(*) FROM albums").fetchone()[0]
            stuck = conn.execute(
                "SELECT COUNT(*) FROM albums WHERE download_status IN ('queued','downloading')"
            ).fetchone()[0]
            nofolder = conn.execute(
                "SELECT COUNT(*) FROM albums WHERE download_status='complete' "
                "AND (local_folder_path IS NULL OR local_folder_path='')"
            ).fetchone()[0]
            gone = [
                r["local_folder_path"]
                for r in conn.execute(
                    "SELECT local_folder_path FROM albums WHERE download_status='complete' "
                    "AND local_folder_path IS NOT NULL AND local_folder_path != ''"
                )
            ]
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return [Check(FAIL, "library.db", str(exc))]
    out = [Check(PASS, "library.db", f"{total} álbum(ns)")]
    if stuck:
        out.append(
            Check(WARN, "Álbuns presos", f"{stuck} em queued/downloading (`tidal-dl library reset-stuck`)")
        )
    if nofolder:
        out.append(
            Check(
                WARN, "Sem pasta registrada", f"{nofolder} 'complete' sem local_folder_path (`tidal-dl scan`)"
            )
        )
    missing = sum(1 for p in gone if not os.path.isdir(p))
    if missing:
        out.append(
            Check(
                WARN,
                "Pasta sumiu",
                f"{missing} álbum(ns) 'complete' sem pasta (`tidal-dl library reconcile --fix`)",
            )
        )
    return out


def check_sentinels(directory: Optional[str]) -> list[Check]:
    if not directory or not os.path.isdir(_pasta_normalizada(directory)):
        return []
    from tidal_dl.biblioteca.sentinel import discover_sentinels, sentinel_identity, validate_folder

    records, failures, _ = discover_sentinels(_pasta_normalizada(directory))
    bad = len(failures)
    for r in records:
        try:
            sentinel_identity(r.payload)
            if validate_folder(r.folder, r.payload):
                bad += 1
        except ValueError:
            bad += 1
    if bad:
        return [
            Check(
                WARN,
                "Sentinelas",
                f"{len(records)} válida(s) lidas, {bad} com problema (`tidal-dl library reconcile`)",
            )
        ]
    return [Check(PASS, "Sentinelas", f"{len(records)} álbum(ns) com sentinela consistente")]


def check_lixeira(resultado: Any = None, settings: Any = None) -> list[Check]:
    """Item ``Lixeira``: tamanho/itens/automática/retenção/teto/liberou.

    ``resultado`` é o da varredura do gatilho do doctor (a CLI já
    limpou, com ``--fix`` forçando o throttle); sem ele, só inspeciona
    (mede, nunca apaga). Fora do iOS/a-Shell é PASS informativo: a
    limpeza automática não toca em lixeira de outro sistema.
    """
    from tidal_dl.auxiliares import lixeira

    if resultado is None:
        habilitado, retencao, teto = lixeira._config(settings)
        resultado = lixeira.inspecionar_lixeira(
            habilitado=habilitado, retention_days=retencao, max_size_mb=teto
        )
    detalhe = lixeira.detalhe_doctor(resultado, settings)
    _habilitado, _retencao, teto = lixeira._config(settings)
    nivel = PASS
    if resultado.erros or (teto and resultado.bytes_restantes > teto * 1024**2):
        nivel = WARN
    return [Check(nivel, "Lixeira", detalhe)]


def trash_json(resultado: Any, settings: Any = None) -> dict:
    """Objeto ``trash`` do ``doctor --json`` (resultado + config)."""
    from tidal_dl.auxiliares import lixeira

    habilitado, retencao, teto = lixeira._config(settings)
    dados = dict(resultado.como_dict())
    dados.update(
        {
            "trash_auto_clean": habilitado,
            "trash_retention_days": retencao,
            "trash_max_size_mb": teto,
        }
    )
    return dados


def apply_fixes(
    *,
    config_file: str,
    directory: Optional[str],
    credentials_file: Optional[str] = None,
    lixeira_resultado: Any = None,
    settings: Any = None,
) -> list[Fix]:
    """Corrige só o que é seguro e não perde nada (``doctor --fix``).

    Mesmo padrão do qobuz-dl-ultra: chmod 600 no config.ini (e no token,
    que aqui é arquivo próprio), criar a pasta de downloads que falta e
    forçar a limpeza da lixeira do iOS (``lixeira_resultado`` é a
    varredura já feita pela CLI, ignorando o throttle de 24h; a
    retenção/teto/graça e o ``trash_auto_clean`` continuam valendo).
    """
    fixes: list[Fix] = []
    for nome, caminho in (("Permissão do config", config_file), ("Permissão do token", credentials_file)):
        if not caminho or not os.path.isfile(caminho) or os.name != "posix":
            continue
        mode = stat.S_IMODE(os.stat(caminho).st_mode)
        if mode & 0o077:
            try:
                os.chmod(caminho, 0o600)
                fixes.append(Fix(nome, True, f"{oct(mode)} -> 0o600"))
            except OSError as exc:
                fixes.append(Fix(nome, False, str(exc)))
    if directory:
        pasta = _pasta_normalizada(directory)
        if not os.path.isdir(pasta):
            try:
                os.makedirs(pasta, exist_ok=True)
                fixes.append(Fix("Pasta de downloads", True, f"criada: {pasta}"))
            except OSError as exc:
                fixes.append(Fix("Pasta de downloads", False, f"{pasta}: {exc}"))
    if lixeira_resultado is not None and lixeira_resultado.motivo != "fora do iOS/a-Shell":
        from tidal_dl.auxiliares import lixeira

        fixes.append(
            Fix(
                "Lixeira",
                not lixeira_resultado.erros,
                lixeira.detalhe_doctor(lixeira_resultado, settings),
            )
        )
    return fixes


def run_checks(
    *,
    config_file: str,
    downloads_db: str,
    library_db: str,
    directory: Optional[str],
    credentials_file: Optional[str] = None,
    use_keyring: bool = False,
    completo: bool = False,
    fila_dir: Optional[str] = None,
    ffmpeg_location: str = "",
    lixeira_resultado: Any = None,
    settings: Any = None,
) -> list[Check]:
    results: list[Check] = [check_python()]
    results += check_platform()
    if completo:
        results += check_crossplatform(fila_dir)
    results += check_modules()
    results += check_binaries(ffmpeg_location)
    results += check_config(config_file)
    if credentials_file:
        results += check_credentials(credentials_file, use_keyring=use_keyring)
    inventario = None
    if directory and os.path.isdir(_pasta_normalizada(directory)):
        from tidal_dl.biblioteca.inventario import levantar

        inventario = levantar(_pasta_normalizada(directory))
    results += check_directory(directory, inventario)
    results += check_downloads_db(downloads_db)
    results += check_library_db(library_db)
    results += check_sentinels(directory)
    results += check_lixeira(lixeira_resultado, settings)
    return results


def resolve_directory(config_file: str) -> Optional[str]:
    """Lê ``directory`` sem exigir config válido, já normalizado.

    A normalização (best-effort, ``_pasta_normalizada``) faz o ramo
    offline enxergar a mesma pasta dos settings: ``~/...`` dentro de
    ``~/Documents`` e container iOS antigo remapeado p/ o atual --
    inclusive no ``--dry-run``, em que o config.ini não é regravado e
    a leitura crua encontraria o UUID antigo.
    """
    cfg = configparser.ConfigParser(interpolation=None)
    try:
        cfg.read(config_file, encoding="utf-8")
    except configparser.Error:
        return None
    bruto = cfg.get("tidal", "directory", fallback=None)
    if bruto is None:
        bruto = cfg.get("DEFAULT", "directory", fallback=None)
    if not bruto:
        return bruto
    return _pasta_normalizada(bruto)


# Próximo passo sugerido por checagem com aviso/falha (painel do doctor).
_ACOES = (
    ("Login", "rode `tidal-dl login` (PKCE, Lossless/Hi-Res)"),
    ("config.ini", "rode `tidal-dl config reset` para criar pelo assistente"),
    ("Valores do config", "corrija a chave nomeada ou rode `tidal-dl config completar`"),
    ("Dependências", "rode `pip install -U tidal-dl-ultra`"),
    ("Pasta de downloads", "confira `directory` com `tidal-dl config get directory`"),
    ("library.db", "rode `tidal-dl sync-favorites` e depois `tidal-dl scan`"),
    ("tidal_dl.db", "é criado no primeiro download; nada a fazer"),
    ("Sentinelas", "rode `tidal-dl library reconcile --fix`"),
    ("Álbuns presos", "rode `tidal-dl library reset-stuck`"),
    ("Lixeira", "rode `tidal-dl doctor --fix` ou `tidal-dl cleanup --apagar`"),
)


def render(results: list[Check]) -> int:
    """Painéis do núcleo (ok/aviso/FALHA + próximos passos); devolve o código."""
    from ultra_core.ui import render_doctor

    from tidal_dl import ui

    fails = sum(1 for r in results if r.level == FAIL)
    warns = sum(1 for r in results if r.level == WARN)
    acoes = []
    for r in results:
        if r.level == PASS:
            continue
        for trecho, fazer in _ACOES:
            if trecho in r.name:
                acoes.append((r.name, fazer))
                break
    resumo = (
        f"{fails} verificação(ões) FALHARAM, {warns} aviso(s)."
        if fails
        else f"Nenhuma falha. {warns} aviso(s) informativo(s)."
    )
    texto = render_doctor(
        "Doctor · saúde do ambiente",
        [(r.level, r.name, r.detail) for r in results],
        acoes=acoes,
        resumo=resumo,
        terminal=ui.padrao,
    )
    ui.emit_always("\n" + texto + "\n")  # respiro antes/depois, como o qobuz
    return 1 if fails else 0


def to_json(results: list[Check]) -> list[dict]:
    return [asdict(r) for r in results]


def render_fixes(fixes: list[Fix]) -> None:
    """Painel com o que o ``--fix`` fez (mesmo desenho do qobuz)."""
    from tidal_dl import ui

    painel = ui.painel("CORREÇÕES")
    if not fixes:
        painel.ok("Nada a corrigir automaticamente.")
    for fix in fixes:
        linha = f"{fix.name}: {fix.detail}" if fix.detail else fix.name
        (painel.ok if fix.ok else painel.error)(linha)
    painel.emit()
