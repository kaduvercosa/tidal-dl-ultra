"""Nome ``Artista — Título`` ao adicionar na fila, por qualquer porta.

Contrato já mergeado no ultra-core (PR #54) e no qobuz-dl-ultra
(PR #105), visto do tidal: a porta leve ``python3 -m tidal_dl.fila
nome LINK`` (e ``tidal-dl fila nome LINK``, a reserva que o ultra-core
captura) devolve texto puro pt-BR de uma linha, ``buscar_nome``/
``ultimo_erro`` respondem à delegação do núcleo, prazo curto de ponta
a ponta (4 s por consulta, 8 s por comando), nome real gravado no
``nomes.json`` compartilhado, slug só exibição e degradação sem
travar, sem inventar nome e sem JSON/ANSI/query/token no resultado
do Atalho. Sem rede real: ``abrir``/dono falsos.
"""

from __future__ import annotations

import io
import json
import os
import time
import urllib.error

import pytest

from tidal_dl import fila

pytestmark = pytest.mark.unit

ALBUM = "https://tidal.com/browse/album/123"
FAIXA = "https://tidal.com/browse/track/456"
PLAYLIST = "https://listen.tidal.com/playlist/12345678-1234-1234-1234-123456789abc"
VIDEO = "https://tidal.com/browse/video/321"
QOBUZ = "https://play.qobuz.com/album/0886446218915"
QOBUZ_SLUG = "https://www.qobuz.com/br-pt/album/artista-disco/0886446218915"


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch, tmp_path):
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "0")  # nome só quando o teste pede
    for variavel in (
        "ULTRA_DL_FILA_REDE",
        "QOBUZ_DL_FILA_REDE",
        "TIDAL_DL_PROXY",
        "TIDAL_DL_PROFILE",
        "TIDAL_DL_IOS_HOME",
    ):
        monkeypatch.delenv(variavel, raising=False)
    fila._ultimo_erro.clear()


@pytest.fixture
def f(tmp_path):
    return fila.Fila(str(tmp_path / "fila"))


class _Resposta(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _abrir_com(dados, pedidos=None):
    def abrir(pedido, timeout=None):
        if pedidos is not None:
            pedidos.append((pedido, timeout))
        return _Resposta(json.dumps(dados).encode("utf-8"))

    return abrir


def _com_login(monkeypatch):
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "1")
    monkeypatch.setattr(fila, "_ler_credenciais", lambda perfil=None: ("tok", "BR"))


# -- buscar_nome: prazo total, sanitização, tipos ----------------------------


def test_buscar_nome_prazo_total_inclui_renovacao_e_segunda_tentativa(monkeypatch):
    # Antes: 401 (0,2 s) + renovar (0,2 s) + repetir (0,2 s) somavam
    # três prazos; o deadline de quem chama é um só.
    _com_login(monkeypatch)
    chamadas = []

    def abrir(pedido, timeout=None):
        chamadas.append(timeout)
        time.sleep(0.2)
        if len(chamadas) == 1:
            raise urllib.error.HTTPError(
                pedido.full_url, 401, "x", {}, io.BytesIO(b"{}")
            )
        return _Resposta(
            json.dumps({"title": "Disco", "artist": {"name": "Artista"}}).encode()
        )

    def renovar():
        time.sleep(0.2)
        return ("tok2", "BR")

    comeco = time.monotonic()
    nome = fila.buscar_nome(ALBUM, timeout=0.3, abrir=abrir, renovar=renovar)
    assert time.monotonic() - comeco < 0.55
    assert nome is None  # resultado tardio é descartado
    assert "tempo esgotado" in fila.ultimo_erro()
    assert all(t is not None and t <= 0.3 for t in chamadas)


def test_buscar_nome_teto_de_quatro_segundos_e_timeout_zero(monkeypatch):
    _com_login(monkeypatch)
    pedidos = []
    nome = fila.buscar_nome(
        ALBUM,
        timeout=99,
        abrir=_abrir_com({"title": "Disco", "artist": {"name": "Artista"}}, pedidos),
    )
    assert nome == "Artista — Disco"
    assert pedidos[0][1] <= fila.BUSCA_TIMEOUT_S
    assert fila.buscar_nome(ALBUM, timeout=0, abrir=_abrir_com({})) is None
    assert "tempo esgotado" in fila.ultimo_erro()


def test_buscar_nome_sanitiza_nome_e_motivo(monkeypatch):
    _com_login(monkeypatch)
    nome = fila.buscar_nome(
        ALBUM,
        abrir=_abrir_com(
            {"title": "Disco\n\x1b[31mX\x1b[0m", "artist": {"name": "Artista"}}
        ),
    )
    assert nome == "Artista — Disco X"

    def abrir(pedido, timeout=None):
        raise RuntimeError(
            "falha \x1b[31mvermelha\x1b[0m em "
            "https://api.tidalhifi.com/v1/albums/123?token=segredo "
            '{"access_token": "abc123"}'
        )

    assert fila.buscar_nome(ALBUM, abrir=abrir) is None
    motivo = fila.ultimo_erro()
    assert "\x1b" not in motivo and "segredo" not in motivo
    assert "abc123" not in motivo and "{" not in motivo and "?" not in motivo


def test_buscar_nome_http_mensagem_sanitizada(monkeypatch):
    _com_login(monkeypatch)

    def abrir(pedido, timeout=None):
        corpo = json.dumps(
            {"userMessage": "recusado token=segredo https://x.test/a?b=1"}
        ).encode()
        raise urllib.error.HTTPError(pedido.full_url, 403, "x", {}, io.BytesIO(corpo))

    assert fila.buscar_nome(ALBUM, abrir=abrir) is None
    assert fila.ultimo_erro().startswith("HTTP 403")
    assert "segredo" not in fila.ultimo_erro() and "?" not in fila.ultimo_erro()


@pytest.mark.parametrize(
    ("link", "dados", "esperado"),
    [
        (ALBUM, {"title": "Disco", "artist": {"name": "Artista"}}, "Artista — Disco"),
        (
            FAIXA,
            {"title": "Faixa", "version": "Ao vivo", "artists": [{"name": "Artista"}]},
            "Artista — Faixa (Ao vivo)",
        ),
        (VIDEO, {"title": "Clipe", "artist": {"name": "Artista"}}, "Artista — Clipe"),
        (
            PLAYLIST,
            {"title": "Favoritas", "creator": {"name": "Eduardo"}},
            "Eduardo — Favoritas",
        ),
        (PLAYLIST, {"title": "2026"}, "2026"),  # nome numérico vale
        ("https://tidal.com/browse/artist/789", {"name": "Artista"}, "Artista"),
    ],
)
def test_buscar_nome_por_tipo(monkeypatch, link, dados, esperado):
    _com_login(monkeypatch)
    assert fila.buscar_nome(link, abrir=_abrir_com(dados)) == esperado


def test_buscar_nome_igual_ao_id_nao_vale(monkeypatch):
    _com_login(monkeypatch)
    assert fila.buscar_nome(ALBUM, abrir=_abrir_com({"title": "123"})) is None
    assert fila.ultimo_erro() == "resposta sem nome"


def test_buscar_nome_qobuz_prazo_e_sanitizacao(monkeypatch):
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "1")
    pedidos = []
    nome = fila.buscar_nome_qobuz(
        QOBUZ,
        timeout=99,
        abrir=_abrir_com(
            {"title": "Disco\nX", "artist": {"name": "Artista"}}, pedidos
        ),
    )
    assert nome == "Artista — Disco X"
    assert pedidos[0][1] <= fila.BUSCA_TIMEOUT_S
    assert "Authorization" not in pedidos[0][0].headers

    def lento(pedido, timeout=None):
        time.sleep(0.4)
        return _Resposta(b"{}")

    comeco = time.monotonic()
    assert fila.buscar_nome_qobuz(QOBUZ, timeout=0.15, abrir=lento) is None
    assert time.monotonic() - comeco < 0.35
    assert "tempo esgotado" in fila.ultimo_erro()


def test_rede_desligada_por_qualquer_variavel(monkeypatch):
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "1")
    assert fila._rede_ligada()
    monkeypatch.setenv("ULTRA_DL_FILA_REDE", "0")
    assert not fila._rede_ligada()
    monkeypatch.delenv("ULTRA_DL_FILA_REDE")
    monkeypatch.setenv("QOBUZ_DL_FILA_REDE", "não")
    assert not fila._rede_ligada()


def test_proxy_da_consulta_nao_reconfigura_ambiente(monkeypatch):
    # Porta leve: proxy do config/env só num opener local; o ambiente
    # (e o --proxy já aplicado pelo CLI) nunca é sobrescrito.
    from tidal_dl.rede import net as rede_net

    monkeypatch.setattr(rede_net, "_proxy_aplicado", False)
    for variavel in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(variavel, raising=False)
    monkeypatch.setenv("TIDAL_DL_PROXY", "127.0.0.1:8080")
    abrir = fila._opener_local("")
    assert "HTTPS_PROXY" not in os.environ
    manipuladores = getattr(abrir.__self__, "handlers", []) if hasattr(abrir, "__self__") else []
    assert any(type(h).__name__ == "ProxyHandler" for h in manipuladores)
    # `proxy = off` é ausência de proxy, não um host chamado "off".
    monkeypatch.delenv("TIDAL_DL_PROXY")
    abrir_off = fila._opener_local("off")
    manipuladores = (
        getattr(abrir_off.__self__, "handlers", [])
        if hasattr(abrir_off, "__self__")
        else []
    )
    assert not any(type(h).__name__ == "ProxyHandler" for h in manipuladores)
    # Com o proxy já aplicado pelo CLI (--proxy), urlopen comum: a
    # consulta nunca reconfigura a rede do download em andamento.
    monkeypatch.setattr(rede_net, "_proxy_aplicado", True)
    monkeypatch.setenv("TIDAL_DL_PROXY", "127.0.0.1:9999")
    abrir_aplicado = fila._opener_local("127.0.0.1:8080")
    assert not hasattr(abrir_aplicado, "__self__")


# -- cache compartilhado, slug, orçamento ------------------------------------


def test_nomes_dos_links_dedup_orcamento_e_cache(f, monkeypatch):
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "1")
    consultas = []

    def buscar(link, timeout):
        consultas.append(link)
        time.sleep(0.15)
        return "Artista — Disco"

    links = [ALBUM, ALBUM, FAIXA, VIDEO, PLAYLIST]
    comeco = time.monotonic()
    nomes = f.nomes_dos_links(links, orcamento_s=0.35, buscar=buscar)
    assert time.monotonic() - comeco < 0.7
    assert nomes[0] == nomes[1] == "Artista — Disco"
    assert consultas.count(ALBUM) == 1  # link repetido consulta uma vez
    assert "tempo esgotado" in fila.ultimo_erro()
    # Nome real gravado uma vez no cache compartilhado.
    assert f.nome_no_cache(ALBUM) == "Artista — Disco"
    gravado = json.load(open(os.path.join(f.dir, "nomes.json"), encoding="utf-8"))
    assert gravado["tidal:album:123"] == "Artista — Disco"


def test_slug_e_so_exibicao_e_legado_so_qobuz(f):
    assert f.nome_do_link(QOBUZ_SLUG, rede=False) == "Artista Disco"
    assert not os.path.exists(os.path.join(f.dir, "nomes.json"))
    # Cache legado sem programa é do Qobuz (ultra-core/qobuz): link do
    # Tidal com o mesmo id nunca herda esse nome.
    f.guardar_nome("album:123", "Nome do Qobuz")
    assert f.nome_do_link("https://play.qobuz.com/album/123", rede=False) == (
        "Nome do Qobuz"
    )
    assert f.nome_do_link(ALBUM, rede=False) == ""


def test_nome_do_item_aprendido_numerico_e_slug_nao_bloqueia(f, monkeypatch):
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "1")
    item = fila.Item(
        "x.link", os.path.join(f.dir, "x.link"), PLAYLIST, "falhou",
        nome_aprendido="2026",
    )
    assert f.nome_do_item(item) == "2026"
    # Slug gravado por versão antiga não bloqueia o nome real nem vai
    # para o cache como nome confirmado.
    item_q = fila.Item(
        "y.link", os.path.join(f.dir, "y.link"), QOBUZ_SLUG, "falhou",
        nome_aprendido="Artista Disco",
    )
    assert f.nome_do_item(item_q) == "Artista Disco"
    nome = f.nome_do_item(
        item_q, rede=True, buscar=lambda link, timeout: "Artista — Disco Real"
    )
    assert nome == "Artista — Disco Real"
    assert f.nome_no_cache(QOBUZ_SLUG) == "Artista — Disco Real"


def test_guardar_nomes_sanitiza_e_trava_quebrada_nao_perde(f, monkeypatch):
    f.guardar_nome("tidal:album:123", "Artista\n\x1b[31m— Disco\x1b[0m")
    assert f.nome_no_cache(ALBUM) == "Artista — Disco"
    f.guardar_nome("tidal:album:456", "456")  # o próprio id não é nome
    assert f.nome_no_cache(FAIXA) == ""

    from tidal_dl.auxiliares import utilidades

    def trava_quebrada(*args, **kwargs):
        raise TimeoutError("trava ocupada")

    monkeypatch.setattr(utilidades, "trava_de_arquivo", trava_quebrada)
    f.guardar_nome("tidal:track:456", "Artista — Faixa")
    assert f.nome_no_cache(FAIXA) == "Artista — Faixa"


# -- comandos: adicionar/listar/nome/remover/retry ---------------------------


def _dono_falso(monkeypatch, nome="Artista — Disco"):
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "1")
    consultas = []

    def buscar(link, timeout, **kwargs):
        consultas.append(link)
        return nome

    monkeypatch.setattr(fila, "buscar_nome", buscar)
    monkeypatch.setattr(fila, "buscar_nome_qobuz", buscar)
    return consultas


def test_comando_nome_contrato_porta_leve(f, monkeypatch, capsys):
    _dono_falso(monkeypatch)
    assert fila.executar("nome", [ALBUM], f) == 0
    saida = capsys.readouterr().out
    assert saida == "[ TIDAL · ÁLBUM ] Artista — Disco\n"
    assert f.nome_no_cache(ALBUM) == "Artista — Disco"
    # Segunda vez vem do cache, sem consultar de novo.
    consultas = _dono_falso(monkeypatch, nome="Outro — Nome")
    assert fila.executar("nome", [ALBUM], f) == 0
    assert capsys.readouterr().out == "[ TIDAL · ÁLBUM ] Artista — Disco\n"
    assert consultas == []


def test_comando_nome_sem_login_degrada_texto_puro(f, capsys):
    # Sem login neste perfil: tipo+id + motivo curto, código 0.
    os.environ["TIDAL_DL_FILA_REDE"] = "1"
    try:
        assert fila.main(["--dir", f.dir, "nome", ALBUM]) == 0
    finally:
        os.environ["TIDAL_DL_FILA_REDE"] = "0"
    saida = capsys.readouterr().out
    assert saida.startswith("[ TIDAL · ÁLBUM ] 123\n")
    assert "Sem o nome: sem login neste perfil" in saida
    assert "\x1b" not in saida and "{" not in saida


def test_adicionar_e_listar_nomeiam_e_aprendido_alimenta_cache(
    f, monkeypatch, capsys
):
    _dono_falso(monkeypatch)
    assert fila.executar("adicionar", [ALBUM], f) == 0
    assert "[ TIDAL · ÁLBUM ] Artista — Disco" in capsys.readouterr().out
    # Item que entrou por outra porta, cache vazio, nome aprendido no
    # item: listar mostra o nome e alimenta o cache compartilhado.
    outra = fila.Fila(f.dir)
    item = outra.pendentes()[0]
    item.nome_aprendido = "Aprendido — No Item"
    outra._gravar(item.caminho, item)
    os.remove(os.path.join(f.dir, "nomes.json"))
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "0")
    assert fila.executar("listar", (), outra) == 0
    assert "Aprendido — No Item" in capsys.readouterr().out
    assert outra.nome_no_cache(ALBUM) == "Aprendido — No Item"


def test_retry_simular_consulta_e_grava_nome(f, monkeypatch, capsys):
    f.registrar_falho(ALBUM, "rede caiu")
    _dono_falso(monkeypatch)
    assert fila.executar("retry", ["--simular"], f) == 0
    saida = capsys.readouterr().out
    assert "Artista — Disco" in saida
    assert f.nome_no_cache(ALBUM) == "Artista — Disco"
    # Sem nome do dono: motivo curto na tela, sem travar.
    outra = fila.Fila(str(f.dir) + "-2")
    outra.registrar_falho(ALBUM, "rede caiu")

    def sem_login(link, timeout, **kwargs):
        fila._registrar_erro("sem login neste perfil (rode: tidal-dl login)")
        return None

    monkeypatch.setattr(fila, "buscar_nome", sem_login)
    assert fila.executar("retry", ["--simular"], outra) == 0
    assert "Sem o nome: sem login" in capsys.readouterr().out


def test_remover_mostra_nome_e_motivo(f, monkeypatch, capsys):
    f.adicionar(ALBUM)
    _dono_falso(monkeypatch)
    assert fila.executar("remover", [ALBUM], f) == 0
    assert "[ TIDAL · ÁLBUM ] Artista — Disco" in capsys.readouterr().out


def test_orcamento_do_comando_nome(f, monkeypatch, capsys):
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "1")
    monkeypatch.setattr(fila, "LISTAR_ORCAMENTO_S", 0.3)

    def lento(link, timeout, **kwargs):
        time.sleep(min(timeout, 0.2))
        return "Artista — Disco"

    monkeypatch.setattr(fila, "buscar_nome", lento)
    links = [f"https://tidal.com/browse/album/{n}" for n in range(200, 206)]
    comeco = time.monotonic()
    assert fila.executar("nome", links, f) == 0
    assert time.monotonic() - comeco < 0.8
    assert "Sem o nome:" in capsys.readouterr().out


# -- resumo/detalhe ----------------------------------------------------------


def test_detalhe_e_resumo_sanitizam_e_numerico_vale(f):
    detalhe = fila.detalhe_do_json(
        {
            "nome": "2026\n\x1b[31m",
            "motivo": "falha https://x.test/a?token=segredo",
            "faltaram": [
                {"numero": "3", "titulo": "Faixa\nX", "motivo": "rede {\"a\":1}"}
            ],
            "prontas": 12,
            "total": 13,
        }
    )
    assert detalhe["nome"] == "2026"
    assert "segredo" not in detalhe["motivo"] and "?" not in detalhe["motivo"]
    assert detalhe["faltaram"][0]["titulo"] == "Faixa X"
    assert "{" not in detalhe["faltaram"][0]["motivo"]

    item = fila.Item("x.falhou", os.path.join(f.dir, "x.falhou"), PLAYLIST, "falhou")
    resultado = fila.Resultado(links=1, falhos=[item], codigo=1)
    texto = fila.resumo_retry_texto(resultado, f, {id(item): detalhe})
    assert "[ TIDAL · PLAYLIST ] ⚠ 2026" in texto
    assert "\x1b" not in texto and "segredo" not in texto


# -- revisão devin PR #150: slug por variante, simulação, perfil, marca ------


def test_slug_de_cada_variante_do_mesmo_album_qobuz(f):
    # Link curto primeiro não pode esconder o trecho legível da
    # variante com slug (e vice-versa): slug é por posição.
    nomes = f.nomes_dos_links([QOBUZ, QOBUZ_SLUG], rede=False)
    assert nomes == ["", "Artista Disco"]
    nomes = f.nomes_dos_links([QOBUZ_SLUG, QOBUZ], rede=False)
    assert nomes == ["Artista Disco", ""]


def test_buscar_nome_sem_permitir_renovar_nao_renova_em_401(monkeypatch):
    # `retry --simular` só pode atualizar o cache de nomes: 401 não
    # renova nem grava credencial, degrada com o motivo de sessão.
    _com_login(monkeypatch)
    renovacoes = []

    def abrir(pedido, timeout=None):
        raise urllib.error.HTTPError(pedido.full_url, 401, "x", {}, io.BytesIO(b"{}"))

    nome = fila.buscar_nome(
        ALBUM,
        abrir=abrir,
        renovar=lambda: renovacoes.append(1) or ("tok2", "BR"),
        permitir_renovar=False,
    )
    assert nome is None
    assert renovacoes == []
    assert fila.ultimo_erro() == "token expirado; rode tidal-dl login"


def test_retry_simular_nao_renova_e_usa_perfil_do_item(f, monkeypatch, capsys):
    f.registrar_falho(ALBUM, "rede caiu", perfil="casa")
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "1")
    consultas = []

    def buscar(link, timeout, **kwargs):
        consultas.append(kwargs)
        return "Artista — Disco"

    monkeypatch.setattr(fila, "buscar_nome", buscar)
    assert fila.executar("retry", ["--simular"], f) == 0
    assert "Artista — Disco" in capsys.readouterr().out
    assert consultas == [{"perfil": "casa", "permitir_renovar": False}]


def test_listar_e_remover_usam_perfil_gravado_no_item(f, monkeypatch, capsys):
    # Item do perfil `casa` (único com login) visto/removido pelo
    # perfil padrão: a consulta usa o perfil do item, sem trocar o
    # ambiente global.
    f.adicionar(ALBUM, perfil="casa")
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "1")
    consultas = []

    def buscar(link, timeout, **kwargs):
        consultas.append(kwargs.get("perfil"))
        return "Artista — Disco"

    monkeypatch.setattr(fila, "buscar_nome", buscar)
    assert fila.executar("listar", (), f) == 0
    assert "Artista — Disco" in capsys.readouterr().out
    os.remove(os.path.join(f.dir, "nomes.json"))
    assert fila.executar("remover", [ALBUM], f) == 0
    assert "Artista — Disco" in capsys.readouterr().out
    assert consultas == ["casa", "casa"]
    assert "TIDAL_DL_PROFILE" not in os.environ


def test_buscar_nome_perfil_explicito_le_credencial_dele(monkeypatch, tmp_path):
    # Só o perfil `casa` tem login; o ativo é o padrão. A consulta
    # com perfil explícito lê a credencial dele (arquivo, sem keyring)
    # e não muda o perfil ativo do processo.
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "1")
    monkeypatch.setenv("TIDAL_DL_DISABLE_KEYRING", "1")
    pasta_casa = tmp_path / "tidal-dl" / "perfis" / "casa"
    pasta_casa.mkdir(parents=True)
    (pasta_casa / "credentials.json").write_text(
        json.dumps({"access_token": "tok-casa", "country_code": "BR"}),
        encoding="utf-8",
    )
    pedidos = []
    nome = fila.buscar_nome(
        ALBUM,
        abrir=_abrir_com({"title": "Disco", "artist": {"name": "Artista"}}, pedidos),
        perfil="casa",
    )
    assert nome == "Artista — Disco"
    assert pedidos[0][0].headers["Authorization"] == "Bearer tok-casa"
    assert "TIDAL_DL_PROFILE" not in os.environ
    # Sem o perfil explícito, o padrão continua sem login.
    assert fila.buscar_nome(ALBUM) is None
    assert "sem login" in fila.ultimo_erro()


def test_nomes_dos_links_mesmo_link_perfis_diferentes(f, monkeypatch):
    # Mesmo álbum em dois perfis: sem login no padrão, com login no
    # `casa` -- a dedup não pode reaproveitar a falha de um no outro.
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "1")

    def buscar(link, timeout, **kwargs):
        if kwargs.get("perfil") == "casa":
            return "Artista — Disco"
        fila._registrar_erro("sem login neste perfil (rode: tidal-dl login)")
        return None

    monkeypatch.setattr(fila, "buscar_nome", buscar)
    nomes = f.nomes_dos_links([ALBUM, ALBUM], perfis=["", "casa"])
    assert nomes == ["", "Artista — Disco"]


def test_consumir_falhos_ao_link_assincrono_renova_marca(f, monkeypatch):
    # Consultas lentas de nome em sequência + delegação que falha sem
    # suspender (dono ausente no a-Shell) não podem expirar a marca
    # `ativo`: o callback assíncrono aguarda fora do laço e o
    # batimento continua renovando.
    import asyncio

    for n in range(200, 206):
        f.registrar_falho(f"https://play.qobuz.com/album/{n}", "dono ausente")
    marcas = []
    marcar_original = f.marcar_ativo

    def marcar():
        marcas.append(time.monotonic())
        marcar_original()

    monkeypatch.setattr(f, "marcar_ativo", marcar)

    async def ao_link(item, posicao, total):
        # Como o CLI: busca síncrona lenta fora do laço.
        await asyncio.to_thread(time.sleep, 0.05)

    async def baixar(item, posicao, total):
        raise RuntimeError("Qobuz não instalado")

    resultado = asyncio.run(
        fila.consumir_falhos(baixar, f, ao_link=ao_link, batimento=0.01)
    )
    assert resultado.links == 6
    assert len(resultado.falharam) == 6
    # Marca inicial + renovações durante as consultas lentas.
    assert len(marcas) >= 5


def test_cancelar_na_consulta_do_banner_devolve_item_a_falho(f):
    # Ctrl+C enquanto o banner do retry consulta o nome: item volta
    # a `.falhou` (tentativas intactas), não fica em `.andamento`
    # recusando `remover` depois que o comando saiu.
    import asyncio

    f.registrar_falho(ALBUM, "rede caiu")

    async def ao_link(item, posicao, total):
        raise asyncio.CancelledError

    async def baixar(item, posicao, total):  # não chega aqui
        raise AssertionError("download não deveria começar")

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(fila.consumir_falhos(baixar, f, ao_link=ao_link))
    falhos = f.falhos()
    assert len(falhos) == 1
    assert falhos[0].tentativas == 1
    assert not [n for n in os.listdir(f.dir) if n.endswith(".andamento")]


def test_cancelar_no_banner_do_consumidor_devolve_item(f):
    import asyncio

    f.adicionar(ALBUM)

    async def ao_link(indice, total, esperando):
        raise asyncio.CancelledError

    async def baixar(links):
        raise AssertionError("download não deveria começar")

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(fila.consumir(baixar, fila=f, ao_link=ao_link))
    assert len(f.pendentes()) == 1


def test_consulta_de_nome_nao_regrava_config_do_perfil(monkeypatch, tmp_path):
    # Simulação (e qualquer consulta de nome) lê o config do perfil
    # do item sem persistir: com directory de container antigo do
    # a-Shell, o config.ini de outro perfil fica idêntico (a
    # autocorreção vale só em memória).
    from tidal_dl.auxiliares import utils

    casa = tmp_path / "Containers" / "Data" / "Application" / "UUID-NOVO"
    (casa / "Documents" / "TidalDownloads").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(casa))
    monkeypatch.delenv("CONFIG_DIR", raising=False)
    monkeypatch.delenv("TIDAL_DL_NO_IOS_AUTODETECT", raising=False)
    assert utils.is_ios()
    caminhos = utils.get_config_paths(perfil="casa")
    os.makedirs(os.path.dirname(caminhos["config_file"]), exist_ok=True)
    texto = (
        "[tidal]\n"
        "directory = /private/var/mobile/Containers/Data/Application/"
        "UUID-ANTIGO/Documents/TidalDownloads\n"
    )
    with open(caminhos["config_file"], "w", encoding="utf-8") as arquivo:
        arquivo.write(texto)
    fila._ler_credenciais("casa")
    with open(caminhos["config_file"], encoding="utf-8") as arquivo:
        assert arquivo.read() == texto


def test_renovacao_usa_proxy_do_perfil_do_item_sem_override(monkeypatch):
    # Renovação em HTTP 401 segue a precedência da consulta: sem
    # override explícito, o proxy é o do perfil do item, não o que
    # o perfil ativo pôs no ambiente.
    from tidal_dl import api as api_mod
    from tidal_dl.api import auth as auth_mod
    from tidal_dl.auxiliares import utils
    from tidal_dl.rede import net as rede_net

    caminhos = utils.get_config_paths(perfil="casa")
    os.makedirs(os.path.dirname(caminhos["config_file"]), exist_ok=True)
    with open(caminhos["config_file"], "w", encoding="utf-8") as arquivo:
        arquivo.write("[tidal]\nproxy = casa:8080\n")

    class Creds:
        access_token = "tok"
        refresh_token = "refresh"
        country_code = "BR"

    class Store:
        def __init__(self, *args, **kwargs):
            pass

        def load(self):
            return Creds()

        def save(self, creds):
            pass

    capturado = {}

    class Cliente:
        async def aclose(self):
            pass

    def create_client(**kwargs):
        capturado.update(kwargs)
        return Cliente()

    class API:
        def __init__(self, http, creds, on_refresh=None):
            self.creds = creds

        async def refresh(self):
            self.creds.access_token = "tok2"

    monkeypatch.setattr(auth_mod, "CredentialStore", Store)
    monkeypatch.setattr(api_mod, "TidalAPI", API)
    monkeypatch.setattr(rede_net, "create_client", create_client)
    monkeypatch.setenv("HTTPS_PROXY", "http://ativo:3128")
    monkeypatch.setattr(rede_net, "_proxy_aplicado", True)
    monkeypatch.setattr(rede_net, "_proxy_explicito", False)
    monkeypatch.setattr(rede_net, "_proxy_aplicado_valor", "http://ativo:3128")
    assert fila._renovar_token("casa") == ("tok2", "BR")
    assert capturado["proxy"] == "http://casa:8080"
    # Override explícito aplicado vence o perfil do item.
    monkeypatch.setattr(rede_net, "_proxy_explicito", True)
    assert fila._renovar_token("casa") == ("tok2", "BR")
    assert capturado["proxy"] == "http://ativo:3128"
    # Porta leve sem CLI aplicar: TIDAL_DL_PROXY vence o INI do
    # perfil também na renovação; off é direto.
    monkeypatch.setattr(rede_net, "_proxy_explicito", False)
    monkeypatch.setattr(rede_net, "_proxy_aplicado", False)
    monkeypatch.setenv("TIDAL_DL_PROXY", "env:9999")
    assert fila._renovar_token("casa") == ("tok2", "BR")
    assert capturado["proxy"] == "http://env:9999"
    monkeypatch.setenv("TIDAL_DL_PROXY", "off")
    assert fila._renovar_token("casa") == ("tok2", "BR")
    assert capturado["proxy"] == ""


def test_proxy_do_perfil_do_item_vence_aplicado_sem_override(monkeypatch):
    # CLI já aplicou a rede do perfil ativo (sem proxy), mas o item é
    # do perfil `casa`, que tem o proxy obrigatório p/ a API: a
    # consulta usa o proxy do item num opener local, sem tocar no
    # ambiente. Override explícito (--proxy/TIDAL_DL_PROXY) continua
    # vencendo, via urlopen comum.
    from tidal_dl.rede import net as rede_net

    for variavel in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "TIDAL_DL_PROXY"):
        monkeypatch.delenv(variavel, raising=False)
    monkeypatch.setattr(rede_net, "_proxy_aplicado", True)
    monkeypatch.setattr(rede_net, "_proxy_explicito", False, raising=False)
    monkeypatch.setattr(rede_net, "_proxy_aplicado_valor", "", raising=False)
    abrir = fila._opener_local("127.0.0.1:8080", perfil_explicito=True)
    manipuladores = getattr(abrir.__self__, "handlers", [])
    proxies = [
        h.proxies for h in manipuladores if type(h).__name__ == "ProxyHandler"
    ]
    assert proxies and "127.0.0.1:8080" in str(proxies)
    assert "HTTPS_PROXY" not in os.environ
    # Override explícito aplicado: urlopen comum, sem opener local.
    monkeypatch.setattr(rede_net, "_proxy_explicito", True)
    abrir_override = fila._opener_local("127.0.0.1:8080", perfil_explicito=True)
    assert not hasattr(abrir_override, "__self__")
    # Item sem proxy com proxy do perfil ativo aplicado no ambiente:
    # consulta direta, não pelo proxy do outro perfil.
    monkeypatch.setattr(rede_net, "_proxy_explicito", False)
    monkeypatch.setattr(
        rede_net, "_proxy_aplicado_valor", "http://ativo:3128"
    )
    monkeypatch.setattr(rede_net, "_proxy_origem", "perfil", raising=False)
    monkeypatch.setattr(rede_net, "_proxy_herdado", "", raising=False)
    abrir_direto = fila._opener_local("", perfil_explicito=True)
    manipuladores = getattr(abrir_direto.__self__, "handlers", [])
    proxies = [
        h.proxies for h in manipuladores if type(h).__name__ == "ProxyHandler"
    ]
    assert proxies == []  # sem ProxyHandler: direto, sem o proxy do ambiente


def test_proxy_herdado_do_sistema_vale_para_item_sem_proxy(monkeypatch):
    # HTTPS_PROXY como único proxy: aplicar_proxy_ambiente registra
    # origem sistema e a consulta do item sem proxy usa o comum
    # (ambiente), não conexão direta. Com proxy do perfil ativo
    # sobrescrevendo, o herdado guardado volta num opener local.
    from types import SimpleNamespace

    from tidal_dl.rede import net as rede_net

    for variavel in ("HTTP_PROXY", "ALL_PROXY", "TIDAL_DL_PROXY"):
        monkeypatch.delenv(variavel, raising=False)
        monkeypatch.delenv(variavel.lower(), raising=False)
    # Sem delenv da forma minúscula depois: no Windows o ambiente
    # ignora caixa e apagaria o HTTPS_PROXY recém-posto.
    monkeypatch.setenv("HTTPS_PROXY", "http://sistema:3128")
    for nome in (
        "_proxy_aplicado", "_proxy_explicito", "_proxy_aplicado_valor",
        "_proxy_origem", "_proxy_herdado",
    ):
        monkeypatch.setattr(rede_net, nome, getattr(rede_net, nome))
    assert rede_net.aplicar_proxy_ambiente(
        SimpleNamespace(proxy="", proxy_cli="")
    ) == "http://sistema:3128"
    assert rede_net.proxy_origem() == "sistema"
    abrir = fila._opener_local("", perfil_explicito=True)
    assert not hasattr(abrir, "__self__")  # urlopen comum, com o herdado
    # Perfil ativo com proxy próprio sobrescreve o ambiente, mas o
    # herdado fica guardado p/ item sem proxy de outro perfil.
    monkeypatch.setenv("HTTPS_PROXY", "http://sistema:3128")
    assert rede_net.aplicar_proxy_ambiente(
        SimpleNamespace(proxy="ativo:8080", proxy_cli="")
    ) == "http://ativo:8080"
    assert rede_net.proxy_origem() == "perfil"
    assert rede_net.proxy_herdado() == "http://sistema:3128"
    abrir_herdado = fila._opener_local("", perfil_explicito=True)
    manipuladores = getattr(abrir_herdado.__self__, "handlers", [])
    proxies = [
        h.proxies for h in manipuladores if type(h).__name__ == "ProxyHandler"
    ]
    assert proxies and "sistema:3128" in str(proxies)


def test_tidal_dl_proxy_off_e_direto_na_porta_leve(monkeypatch):
    # TIDAL_DL_PROXY=off: ausência de proxy (direto), nunca host
    # "off", e vence até o proxy do config.ini do perfil.
    from tidal_dl.rede import net as rede_net

    monkeypatch.setattr(rede_net, "_proxy_aplicado", False)
    monkeypatch.setattr(rede_net, "_proxy_explicito", False)
    monkeypatch.setenv("TIDAL_DL_PROXY", "off")
    monkeypatch.setenv("HTTPS_PROXY", "http://sistema:3128")
    abrir = fila._opener_local("casa:8080", perfil_explicito=True)
    manipuladores = getattr(abrir.__self__, "handlers", [])
    proxies = [
        h.proxies for h in manipuladores if type(h).__name__ == "ProxyHandler"
    ]
    assert proxies == []  # direto: sem ProxyHandler do ambiente/config


def test_proxy_off_do_item_e_direto_mesmo_com_herdado(monkeypatch):
    # proxy = off no perfil do item é direto explícito: com CLI
    # aplicado e HTTPS_PROXY no sistema, a consulta não sai pelo
    # herdado (só INI vazio procura herdado).
    from tidal_dl.rede import net as rede_net

    monkeypatch.delenv("TIDAL_DL_PROXY", raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "http://sistema:3128")
    monkeypatch.setattr(rede_net, "_proxy_aplicado", True)
    monkeypatch.setattr(rede_net, "_proxy_explicito", False)
    monkeypatch.setattr(rede_net, "_proxy_aplicado_valor", "http://sistema:3128")
    monkeypatch.setattr(rede_net, "_proxy_origem", "sistema", raising=False)
    monkeypatch.setattr(rede_net, "_proxy_herdado", "http://sistema:3128", raising=False)
    abrir = fila._opener_local("off", perfil_explicito=True)
    manipuladores = getattr(abrir.__self__, "handlers", [])
    proxies = [
        h.proxies for h in manipuladores if type(h).__name__ == "ProxyHandler"
    ]
    assert proxies == []
