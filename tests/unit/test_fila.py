"""`fila.py` + `tidal-dl fila`: fila de links do Atalho do iOS.

Mesmas ações e textos do qobuz-dl-ultra (adicionar/listar/nome/repetir/
limpar/baixar, `@fila` no `dl`), com links e API do Tidal. Sem rede real:
a consulta de nome usa `abrir` falso e o download usa um `TidalDL` falso.
"""

import asyncio
import io
import json
import os
import urllib.error

import pytest
from tidal_dl.settings import TidalDLSettings
from tidal_dl.utils import get_config_paths

from tidal_dl import cli, fila, perfil

pytestmark = pytest.mark.unit

ALBUM = "https://tidal.com/browse/album/123"
FAIXA = "https://tidal.com/browse/track/456"
PLAYLIST = "https://listen.tidal.com/playlist/12345678-1234-1234-1234-123456789abc"


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch, tmp_path):
    monkeypatch.setenv(perfil.ENV, "x")
    monkeypatch.delenv(perfil.ENV)
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "0")  # nome só quando o teste pede
    fila._ultimo_erro.clear()


@pytest.fixture
def f(tmp_path):
    return fila.Fila(str(tmp_path / "fila"))


# -- links -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("link", "esperado"),
    [
        (ALBUM, ("album", "123")),
        ("https://www.tidal.com/album/123", ("album", "123")),
        (FAIXA, ("track", "456")),
        ("https://tidal.com/browse/album/123/track/456", ("track", "456")),
        (PLAYLIST, ("playlist", "12345678-1234-1234-1234-123456789abc")),
        ("https://tidal.com/browse/artist/789", ("artist", "789")),
        ("https://tidal.com/browse/video/321", ("video", "321")),
        ("tidal://album/123", ("album", "123")),
    ],
)
def test_chave_do_link(link, esperado):
    assert fila.chave_do_link(link) == esperado


@pytest.mark.parametrize(
    "link",
    [
        "https://open.qobuz.com/mix/123",
        "https://tidal.com/browse/album/abc",
        "https://tidal.com/browse/genero/123",
        "album/123",
        "texto solto",
        "",
    ],
)
def test_link_invalido(link):
    assert fila.chave_do_link(link) is None
    assert fila.Fila("/tmp/nao-cria").adicionar(link).resultado == "invalido"


def test_rotulos():
    assert fila.rotulo_do_link(ALBUM) == "Álbum 123"
    assert fila.rotulo_com_nome(ALBUM) == "[ TIDAL · ÁLBUM ] 123"
    assert fila.rotulo_com_nome(ALBUM, "Artista — Título") == "[ TIDAL · ÁLBUM ] Artista — Título"
    assert fila.rotulo_com_nome(PLAYLIST) == "[ TIDAL · PLAYLIST ] 12345678-1234-1234-1234-123456789abc"
    # Link do outro serviço entra igual, com o programa no rótulo.
    qobuz = "https://open.qobuz.com/album/0886446218915"
    assert fila.chave_geral(qobuz) == ("qobuz", "album", "0886446218915")
    assert fila.rotulo_com_nome(qobuz) == "[ QOBUZ · ÁLBUM ] 0886446218915"


# -- pasta da fila -------------------------------------------------------------


def test_adicionar_repetido_e_posicao(f):
    assert f.adicionar(ALBUM).resultado == "novo"
    segunda = f.adicionar(FAIXA)
    assert (segunda.resultado, segunda.posicao) == ("novo", 2)
    repetida = f.adicionar("https://www.tidal.com/album/123")  # mesmo álbum
    assert (repetida.resultado, repetida.posicao) == ("repetido", 1)
    assert [i.link for i in f.pendentes()] == [ALBUM, FAIXA]


def test_ordem_com_relogio_grosso_do_windows(f, monkeypatch):
    # No Windows, time.time_ns() tem resolução de ~15 ms: links adicionados
    # em seguida empatam no instante e a ordem não pode depender do UUID.
    monkeypatch.setattr(fila.time, "time_ns", lambda: 1_700_000_000_000_000_000)
    f._garantir()
    # Arquivo alheio na pasta não derruba a adição nem entra na conta.
    with open(os.path.join(f.dir, "2²-notas.txt"), "w", encoding="utf-8") as arquivo:
        arquivo.write("notas")
    links = [f"https://tidal.com/browse/album/{100 + n}" for n in range(10)]
    for link in links:
        assert f.adicionar(link).resultado == "novo"
    assert [i.link for i in f.pendentes()] == links
    # Falho registrado pelo consumidor também entra depois dos existentes.
    f.registrar_falho(FAIXA, "rede caiu")
    assert [i.link for i in f.falhos()] == [FAIXA]
    assert f.repetir() == 1
    assert [i.link for i in f.pendentes()] == [*links, FAIXA]


def test_reivindicar_concluir_falhar_repetir_limpar(f):
    f.adicionar(ALBUM)
    f.adicionar(FAIXA)
    item = f.reivindicar()
    assert item.link == ALBUM and f.em_andamento()[0].link == ALBUM
    # Já sendo baixado: adicionar de novo avisa, não duplica.
    assert f.adicionar(ALBUM).resultado == "andamento"
    f.falhar(item, "HTTP 500")
    falho = f.falhos()[0]
    assert falho.motivo == "HTTP 500"
    assert f.repetir() == 1
    assert [i.link for i in f.pendentes()] == [ALBUM, FAIXA]  # posição original
    assert f.limpar(pendentes=True, falhos=False) == 2
    assert f.pendentes() == []


def test_recuperar_andamento_e_marca_ativo(f):
    f.adicionar(ALBUM)
    f.reivindicar()
    assert f.recuperar_andamento() == 1
    assert len(f.pendentes()) == 1
    assert not f.esta_ativo()
    f.marcar_ativo()
    assert f.esta_ativo()
    f.limpar_ativo()
    assert not f.esta_ativo()


def test_andamento_ao_vivo(f):
    assert f.ler_andamento() is None
    f.gravar_andamento("Fila: link 1/2", "Artista — Título")
    andamento = f.ler_andamento()
    assert andamento["titulo"] == "Fila: link 1/2"
    assert andamento["nome"] == "Artista — Título"
    f.limpar_andamento()
    assert f.ler_andamento() is None


def _fila_esperada(tmp_path):
    """`<config ultra-dl>/fila` nativo da plataforma (APPDATA/XDG/...)."""
    import sys

    if sys.platform.startswith("win"):
        return str(tmp_path / "AppData" / "Roaming" / "ultra-dl" / "fila")
    if sys.platform == "darwin":
        return str(tmp_path / "Library" / "Application Support" / "ultra-dl" / "fila")
    return str(tmp_path / ".config" / "ultra-dl" / "fila")


def test_diretorio_padrao_e_a_fila_unica_compartilhada(monkeypatch, tmp_path):
    # <config ultra-dl>/fila, igual nos três; perfil NÃO muda a pasta.
    assert fila.diretorio_padrao() == _fila_esperada(tmp_path)
    monkeypatch.setenv(perfil.ENV, "casa")
    assert fila.diretorio_padrao() == _fila_esperada(tmp_path)
    # Variáveis antigas apontam para o mesmo lugar; a nova manda nos três.
    monkeypatch.setenv("TIDAL_DL_FILA_DIR", str(tmp_path / "outra"))
    assert fila.diretorio_padrao() == str(tmp_path / "outra")
    monkeypatch.setenv("ULTRA_DL_FILA_DIR", str(tmp_path / "unica"))
    assert fila.diretorio_padrao() == str(tmp_path / "unica")


# -- nome legível --------------------------------------------------------------


class _Resposta(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _abrir_com(dados, pedidos):
    def abrir(pedido, timeout=None):
        pedidos.append(pedido)
        return _Resposta(json.dumps(dados).encode("utf-8"))

    return abrir


def test_buscar_nome_com_token_do_perfil(monkeypatch, tmp_path):
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "1")
    monkeypatch.setenv("TIDAL_DL_DISABLE_KEYRING", "1")
    caminhos = get_config_paths()
    os.makedirs(caminhos["config_path"], exist_ok=True)
    with open(caminhos["credentials_file"], "w", encoding="utf-8") as arquivo:
        json.dump({"access_token": "tok", "country_code": "BR"}, arquivo)
    pedidos = []
    nome = fila.buscar_nome(
        ALBUM,
        abrir=_abrir_com(
            {"title": "Disco", "version": "Deluxe", "artist": {"name": "Artista"}},
            pedidos,
        ),
    )
    assert nome == "Artista — Disco (Deluxe)"
    assert pedidos[0].full_url == ("https://api.tidalhifi.com/v1/albums/123?countryCode=BR")
    assert pedidos[0].headers["Authorization"] == "Bearer tok"


def test_buscar_nome_sem_login_nao_consulta(monkeypatch):
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "1")
    assert fila.buscar_nome(ALBUM) is None
    assert "sem login neste perfil" in fila.ultimo_erro()


def test_buscar_nome_http_erro_registra_motivo(monkeypatch):
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "1")

    def abrir(pedido, timeout=None):
        raise urllib.error.HTTPError(
            pedido.full_url,
            401,
            "Unauthorized",
            {},
            io.BytesIO(json.dumps({"userMessage": "token vencido"}).encode()),
        )

    assert fila.buscar_nome(ALBUM, abrir=abrir) is None
    assert fila.ultimo_erro() == "token expirado; rode tidal-dl login"


def test_buscar_nome_renova_token_e_repete(monkeypatch, tmp_path):
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "1")
    monkeypatch.setenv("TIDAL_DL_DISABLE_KEYRING", "1")
    caminhos = get_config_paths()
    os.makedirs(caminhos["config_path"], exist_ok=True)
    with open(caminhos["credentials_file"], "w", encoding="utf-8") as arquivo:
        json.dump({"access_token": "old", "country_code": "BR"}, arquivo)
    pedidos = []

    def abrir(pedido, timeout=None):
        pedidos.append(pedido)
        if len(pedidos) == 1:
            raise urllib.error.HTTPError(
                pedido.full_url,
                401,
                "Unauthorized",
                {},
                io.BytesIO(b'{"userMessage":"token expirado"}'),
            )
        return _Resposta(json.dumps({"title": "Disco", "artist": {"name": "Artista"}}).encode())

    nome = fila.buscar_nome(
        ALBUM,
        abrir=abrir,
        renovar=lambda: ("fresh-token", "BR"),
    )
    assert nome == "Artista — Disco"
    assert pedidos[0].headers["Authorization"] == "Bearer old"
    assert pedidos[1].headers["Authorization"] == "Bearer fresh-token"
    assert len(pedidos) == 2


def test_nome_do_link_usa_cache(f):
    f.guardar_nome("tidal:album:123", "Artista — Disco")
    assert f.nome_do_link(ALBUM, rede=False) == "Artista — Disco"
    assert f.nome_do_link(FAIXA, rede=False) == ""  # sem slug no link do Tidal


# -- consumidor ----------------------------------------------------------------


def test_consumir_baixa_um_por_vez_e_marca_falha(f):
    f.adicionar(ALBUM)
    f.adicionar(FAIXA)
    baixados = []

    async def baixar(links):
        baixados.append(links[0])
        if links[0] == FAIXA:
            raise RuntimeError("rede caiu")

    resultado = asyncio.run(fila.consumir(baixar, fila=f, batimento=60))
    assert baixados == [ALBUM, FAIXA]
    assert resultado.links == 2 and resultado.falharam == [FAIXA]
    assert f.pendentes() == [] and [i.link for i in f.falhos()] == [FAIXA]
    assert "rede caiu" in f.falhos()[0].motivo
    assert not f.esta_ativo()


def test_consumir_link_inicial_que_falha_vai_para_falhos(f):
    async def baixar(links):
        raise RuntimeError("não deu")

    resultado = asyncio.run(fila.consumir(baixar, [ALBUM], fila=f, batimento=60))
    assert resultado.falharam == [ALBUM]
    assert [i.link for i in f.falhos()] == [ALBUM]


def test_consumir_ocupada_e_interrompido_devolve(f):
    f.adicionar(ALBUM)
    f.marcar_ativo()

    async def baixar(links):  # pragma: no cover - não pode rodar
        raise AssertionError

    with pytest.raises(fila.FilaOcupada):
        asyncio.run(fila.consumir(baixar, fila=f, batimento=60))
    f.limpar_ativo()

    async def interrompe(links):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        asyncio.run(fila.consumir(interrompe, fila=f, batimento=60))
    assert [i.link for i in f.pendentes()] == [ALBUM]  # voltou à fila
    assert not f.esta_ativo()


def test_consumir_problemas_conta_como_falha(f):
    f.adicionar(ALBUM)
    contador = [0]

    async def baixar(links):
        contador[0] += 1  # faixa falhou dentro do download

    resultado = asyncio.run(fila.consumir(baixar, fila=f, problemas=lambda: contador[0], batimento=60))
    assert resultado.falharam == [ALBUM]
    assert f.falhos()[0].motivo == "faixas com falha ou álbum incompleto"


# -- executar / python -m -------------------------------------------------------


def test_executar_adicionar_listar_repetir_limpar(f, capsys):
    assert fila.executar("adicionar", [ALBUM, FAIXA], f) == 0
    saida = capsys.readouterr().out
    assert "Na fila: posição 1" in saida and "[ TIDAL · ÁLBUM ] 123" in saida
    assert "Nenhum download rodando: inicie o Long Command." in saida
    assert fila.executar("listar", [], f) == 0
    saida = capsys.readouterr().out
    assert "Fila: 2 esperando" in saida and "Esperando" in saida
    assert fila.executar("nome", [ALBUM], f) == 0
    assert "[ TIDAL · ÁLBUM ] 123" in capsys.readouterr().out
    assert fila.executar("limpar", ["pendentes"], f) == 0
    assert "2 link(s) apagados" in capsys.readouterr().out
    assert fila.executar("repetir", [], f) == 0
    assert "0 link(s) voltaram" in capsys.readouterr().out


def test_executar_uso_errado_e_link_invalido(f, capsys):
    assert fila.executar("adicionar", ["https://exemplo.com/album/1"], f) == 2
    assert "Link não reconhecido" in capsys.readouterr().out
    assert fila.executar("adicionar", [], f) == 2
    assert fila.executar("listar", [ALBUM], f) == 2
    assert fila.executar("limpar", ["tudo", "extra"], f) == 2
    assert fila.executar("explodir", [], f) == 2
    assert "Ação desconhecida" in capsys.readouterr().err


def test_main_do_modulo(monkeypatch, tmp_path, capsys):
    destino = str(tmp_path / "fila-modulo")
    assert fila.main(["--dir", destino, "adicionar", ALBUM]) == 0
    assert fila.main(["--dir", destino, "listar"]) == 0
    assert "1 esperando" in capsys.readouterr().out


# -- subcomando na CLI ------------------------------------------------------------


def _config_existente():
    TidalDLSettings().save(get_config_paths()["config_file"])


def test_cli_fila_sem_login_e_sem_assistente(capsys, tmp_path):
    # Sem config.ini: adicionar/listar não disparam o assistente nem login.
    assert asyncio.run(cli.async_main(["fila", "adicionar", ALBUM])) == 0
    assert "Na fila: posição 1" in capsys.readouterr().out
    assert asyncio.run(cli.async_main(["fila"])) == 0
    assert "1 esperando" in capsys.readouterr().out
    assert not os.path.exists(get_config_paths()["config_file"])


def test_cli_fila_unica_todos_os_perfis(capsys):
    # Fila única: adicionado com --perfil aparece em qualquer perfil, com o
    # perfil gravado no item (a delegação usa esse perfil no dono).
    assert asyncio.run(cli.async_main(["--perfil", "casa", "fila", "adicionar", ALBUM])) == 0
    capsys.readouterr()
    assert asyncio.run(cli.async_main(["fila", "listar"])) == 0
    saida = capsys.readouterr().out
    assert "1 esperando" in saida and "(perfil casa)" in saida
    assert fila.Fila().pendentes()[0].perfil == "casa"


class _TidalFalso:
    """Substitui o TidalDL no cli: registra downloads, falha no que mandar."""

    baixados: list = []
    falhar: set = set()

    def __init__(self, settings, paths=None):
        self.settings = settings
        self.paths = paths

    async def initialize(self):
        return self

    async def download_urls(self, urls, include_eps=False):
        _TidalFalso.baixados.extend(urls)
        falhas = sum(1 for u in urls if u in _TidalFalso.falhar)
        return {"ok": len(urls) - falhas, "failed": falhas}

    async def aclose(self):
        pass


@pytest.fixture
def tidal_falso(monkeypatch):
    _TidalFalso.baixados = []
    _TidalFalso.falhar = set()
    monkeypatch.setattr(cli, "TidalDL", _TidalFalso)
    _config_existente()
    return _TidalFalso


def test_cli_fila_baixar_esvazia_a_fila(tidal_falso, capsys):
    f = fila.Fila(get_config_paths()["fila_dir"])
    f.adicionar(ALBUM)
    f.adicionar(FAIXA)
    assert asyncio.run(cli.async_main(["fila", "baixar"])) == 0
    assert tidal_falso.baixados == [ALBUM, FAIXA]
    assert f.pendentes() == [] and f.falhos() == []


def test_cli_fila_baixar_link_dado_vai_primeiro_e_falha_sai_1(tidal_falso, capsys):
    f = fila.Fila(get_config_paths()["fila_dir"])
    f.adicionar(FAIXA)
    tidal_falso.falhar = {ALBUM}
    assert asyncio.run(cli.async_main(["fila", "baixar", ALBUM])) == 1
    assert tidal_falso.baixados == [ALBUM, FAIXA]
    assert [i.link for i in f.falhos()] == [ALBUM]
    assert "não baixaram" in capsys.readouterr().out + capsys.readouterr().err
    # repetir devolve à fila pelo subcomando.
    assert asyncio.run(cli.async_main(["fila", "repetir"])) == 0
    assert [i.link for i in f.pendentes()] == [ALBUM]


def test_cli_fila_baixar_ocupada_sai_1_sem_baixar(tidal_falso, capsys):
    f = fila.Fila(get_config_paths()["fila_dir"])
    f.adicionar(ALBUM)
    f.marcar_ativo()
    assert asyncio.run(cli.async_main(["fila", "baixar"])) == 1
    assert tidal_falso.baixados == []
    assert "Outro download da fila já está rodando" in capsys.readouterr().out


def test_cli_dl_arroba_fila(tidal_falso):
    f = fila.Fila(get_config_paths()["fila_dir"])
    f.adicionar(FAIXA)
    assert asyncio.run(cli.async_main(["dl", ALBUM, "@fila"])) == 0
    assert tidal_falso.baixados == [ALBUM, FAIXA]
    assert f.pendentes() == []


def test_parser_fila_e_perfil():
    from tidal_dl.commands import build_parser

    ns = build_parser().parse_args(["--perfil", "casa", "fila", "baixar", ALBUM])
    assert (ns.perfil, ns.command, ns.action, ns.items) == (
        "casa",
        "fila",
        "baixar",
        [ALBUM],
    )
    ns = build_parser().parse_args(["fila"])
    assert ns.action == "listar" and ns.items == []
    ns = build_parser().parse_args(["config", "perfis", "--json"])
    assert ns.acao == "perfis" and ns.json is True


def test_marca_ativo_token_dono_reserva_e_limpeza(f, tmp_path):
    outra = fila.Fila(str(tmp_path / "fila"))
    assert f.reservar_ativo()
    assert f.esta_ativo()
    # Outro consumidor não reserva, não renova e não limpa a marca alheia.
    assert not outra.reservar_ativo()
    outra.marcar_ativo()
    assert f._ativo_e_meu()
    outra.limpar_ativo()
    assert f.esta_ativo() and f._ativo_e_meu()
    f.limpar_ativo()
    assert not f.esta_ativo()
    assert outra.reservar_ativo()
    outra.limpar_ativo()


def test_registrar_falho_dedup_por_identidade_e_perfil(f):
    f.registrar_falho(ALBUM, "rede caiu")
    f.registrar_falho(ALBUM, "rede caiu de novo")
    falhos = f.falhos()
    assert len(falhos) == 1
    assert falhos[0].tentativas == 2
    assert falhos[0].motivo == "rede caiu de novo"
    # Outro perfil é outro pedido; pendente existente não ganha gêmeo.
    f.registrar_falho(ALBUM, "outro perfil", perfil="casa")
    assert len(f.falhos()) == 2
    f.adicionar(FAIXA)
    f.registrar_falho(FAIXA, "falhou direto")
    assert [i.link for i in f.pendentes()] == [FAIXA]
    assert len(f.falhos()) == 2


def test_registrar_falho_filtro_de_data_e_outro_pedido(f):
    # Devin PR #171: artista pendente com `--since=2024` não engole a
    # falha da discografia completa (álbum de 2020 fora do retry), e
    # `--eps`/`--since 2025` também são seleções distintas.
    artista = "https://tidal.com/browse/artist/123"
    f.adicionar(artista, flags=["--since=2024"])
    f.registrar_falho(artista, "álbum de 2020 caiu")
    falhos = f.falhos()
    assert len(falhos) == 1
    assert falhos[0].flags == []
    # Mesma seleção (forma com espaço normaliza igual): sem gêmeo.
    f.registrar_falho(artista, "filtrado caiu", flags=["--since", "2024"])
    assert len(f.falhos()) == 1
    # Outro valor de filtro e `--eps` nascem separados.
    f.registrar_falho(artista, "2025 caiu", flags=["--since=2025"])
    f.registrar_falho(artista, "eps caíram", flags=["--eps"])
    assert len(f.falhos()) == 3
    assert fila.selecao_das_flags(["--since", "2024", "--eps"]) == frozenset({"--since=2024", "--eps"})
    # Apelidos são o mesmo pedido (devin PR #171): `-s` não duplica
    # `--smart-discography`, `-b arq` não duplica `--blacklist=arq`.
    assert fila.selecao_das_flags(["-s"]) == fila.selecao_das_flags(["--smart-discography"])
    assert fila.selecao_das_flags(["-b", "lista.txt"]) == fila.selecao_das_flags(["--blacklist=lista.txt"])
    assert f.adicionar(artista, flags=["-s"]).resultado == "novo"
    assert f.adicionar(artista, flags=["--smart-discography"]).resultado == "repetido"
    # Escalar repetida: último valor vence (devin PR #171) — ordem
    # invertida com valores diferentes é outro pedido.
    assert fila.selecao_das_flags(["-b", "a.txt", "--blacklist=b.txt"]) == frozenset({"--blacklist=b.txt"})
    assert fila.selecao_das_flags(["-b", "b.txt", "--blacklist=a.txt"]) == frozenset({"--blacklist=a.txt"})
    assert f.adicionar(ALBUM, flags=["-b", "a.txt", "--blacklist=b.txt"]).resultado == "novo"
    assert f.adicionar(ALBUM, flags=["-b", "b.txt", "--blacklist=a.txt"]).resultado == "novo"
    assert f.adicionar(ALBUM, flags=["--blacklist=b.txt"]).resultado == "repetido"


def test_registrar_falho_selecao_distinta_e_outro_pedido(f):
    # Devin PR #168: álbum pendente sem-vídeos não pode engolir a
    # falha do mesmo álbum só-vídeos (clipes fora do retry), e falho
    # existente não mistura seleções incompatíveis nas flags.
    f.adicionar(ALBUM, flags=["--sem-videos"])
    f.registrar_falho(ALBUM, "clipes caíram", flags=["--so-videos"])
    falhos = f.falhos()
    assert len(falhos) == 1
    assert falhos[0].flags == ["--so-videos"]
    # Mesma seleção do pendente: continua sem gêmeo.
    f.registrar_falho(ALBUM, "áudio caiu", flags=["--sem-videos"])
    assert len(f.falhos()) == 1
    # Falho com seleção diferente nasce separado, sem concatenar.
    f.registrar_falho(ALBUM, "sem seleção caiu")
    falhos = f.falhos()
    assert len(falhos) == 2
    assert sorted(tuple(i.flags) for i in falhos) == [(), ("--so-videos",)]
    # Repetir a mesma seleção atualiza o mesmo falho.
    f.registrar_falho(ALBUM, "clipes caíram de novo", flags=["--so-videos"])
    falhos = f.falhos()
    assert len(falhos) == 2
    so_videos = next(i for i in falhos if i.flags == ["--so-videos"])
    assert so_videos.tentativas == 2


def test_adicionar_selecao_distinta_e_outro_pedido(f):
    # Mesma classe no adicionar: só-vídeos atrás de sem-vídeos
    # pendente não é repetido.
    assert f.adicionar(ALBUM, flags=["--sem-videos"]).resultado == "novo"
    assert f.adicionar(ALBUM, flags=["--sem-videos"]).resultado == "repetido"
    assert f.adicionar(ALBUM, flags=["--so-videos"]).resultado == "novo"
    assert len(f.pendentes()) == 2


def test_consumir_reserva_antes_de_recuperar_orfao(f, monkeypatch):
    f.adicionar(ALBUM)
    f.reivindicar()  # órfão em andamento
    marcas = []
    recuperar_original = f.recuperar_andamento

    def recuperar():
        marcas.append(f.esta_ativo() and f._ativo_e_meu())
        return recuperar_original()

    monkeypatch.setattr(f, "recuperar_andamento", recuperar)

    async def baixar(links):
        return None

    resultado = asyncio.run(fila.consumir(baixar, fila=f))
    assert marcas == [True]  # reserva já valia ao recuperar o órfão
    assert resultado.links == 1
    assert not f.esta_ativo()
