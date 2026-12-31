"""Fila única compartilhada (udl, Qobuz e Tidal) vista do tidal-dl-ultra.

Uma fila só em `<config ultra-dl>/fila`: qualquer porta aceita link dos
dois serviços, quem consome baixa os próprios e delega os do outro na
ordem global, perfil vai gravado no item, migração da fila antiga sem
perda/idempotente/com backup, sessão externa do delegado e resumo final
único com o programa por item. Sem rede real e sem programa irmão real:
a delegação usa executável falso / `executar` injetado.
"""

import asyncio
import io
import json
import os
from pathlib import Path

import pytest

from tidal_dl import cli, fila
from tidal_dl.auxiliares import atalho as atalho_mod

pytestmark = pytest.mark.unit

TIDAL_ALBUM = "https://tidal.com/browse/album/123"
TIDAL_FAIXA = "https://tidal.com/browse/track/456"
QOBUZ_ALBUM = "https://open.qobuz.com/album/artista-disco/0886446218915"
QOBUZ_PLAYLIST = "https://play.qobuz.com/playlist/777"


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch, tmp_path):
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.delenv("TIDAL_DL_IOS_HOME", raising=False)
    monkeypatch.delenv("TIDAL_DL_PROFILE", raising=False)
    monkeypatch.delenv("ULTRA_DL_FILA_DIR", raising=False)
    monkeypatch.delenv("TIDAL_DL_FILA_DIR", raising=False)
    monkeypatch.delenv("QOBUZ_DL_FILA_DIR", raising=False)
    monkeypatch.delenv("ULTRA_DL_FILA_SESSAO", raising=False)
    monkeypatch.delenv("ULTRA_DL_FILA_POSICAO", raising=False)
    monkeypatch.setenv("TIDAL_DL_FILA_REDE", "0")
    fila._ultimo_erro.clear()


@pytest.fixture
def f(tmp_path):
    return fila.Fila(str(tmp_path / "unica"))


# -- adicionar/listar/remover dos dois serviços -------------------------------


def test_adicionar_aceita_qobuz_igual_e_grava_programa_e_perfil(f):
    assert f.adicionar(QOBUZ_ALBUM, perfil="casa").resultado == "novo"
    assert f.adicionar(TIDAL_ALBUM).resultado == "novo"
    itens = f.pendentes()
    assert [(i.dono, i.perfil) for i in itens] == [("qobuz", "casa"), ("tidal", "")]
    # Repetido é por programa+tipo+id+perfil: mesmo id em outro serviço
    # não colide, e o mesmo link p/ outro perfil é outro pedido.
    assert f.adicionar("https://open.qobuz.com/album/123").resultado == "novo"
    assert f.adicionar(QOBUZ_ALBUM, perfil="casa").resultado == "repetido"
    assert f.adicionar(QOBUZ_ALBUM).resultado == "novo"


def test_item_gravado_em_json_e_lido_pelo_nucleo_com_perfil_e_flags(f):
    """Devin PR #165: item em linhas perdia perfil/flags no udl.

    O leitor do ultra-core 0.10 só entende JSON (e o legado
    link+motivo); gravar em ``campo: valor`` fazia o ``udl fila
    baixar`` delegar sem ``--perfil``/``-d`` salvos.
    """
    from ultra_core.fila import Fila as FilaNucleo

    f.adicionar(TIDAL_ALBUM, perfil="casa", flags=["-d", "/musica"])
    itens = FilaNucleo(f.dir).pendentes()
    assert [(i.link, i.programa, i.perfil, i.flags, i.erro) for i in itens] == [
        (TIDAL_ALBUM, "tidal", "casa", ["-d", "/musica"], "")
    ]
    # Item antigo em linhas continua legível aqui e vira JSON ao regravar.
    antigo = f.dir + "/00000000000000000001-legado.link"
    with open(antigo, "w", encoding="utf-8") as arquivo:
        arquivo.write(TIDAL_FAIXA + '\nprograma: tidal\nperfil: casa\nflags: ["-d", "/m"]\n')
    lidos = {i.link: i for i in f.pendentes()}
    assert lidos[TIDAL_FAIXA].perfil == "casa"
    assert lidos[TIDAL_FAIXA].flags == ["-d", "/m"]


def test_diretorio_padrao_respeita_ios_home_em_subpasta(monkeypatch, tmp_path):
    """Devin PR #165: IOS_HOME em subpasta de Documents não some.

    Com o núcleo 0.10, o resolvedor compartilhado usava o Documents
    padrão e os pendentes da subpasta sumiam da fila ao atualizar.
    """
    from tidal_dl.auxiliares import fila as fila_mod

    base = tmp_path / "Documents" / "Biblioteca"
    monkeypatch.setenv("TIDAL_DL_IOS_HOME", str(base))
    assert fila_mod.diretorio_padrao() == str(base / ".ultra-dl" / "fila")


def test_listar_mostra_programa_perfil_e_numeracao_global(f, capsys):
    f.adicionar(QOBUZ_ALBUM, perfil="casa")
    f.adicionar(TIDAL_FAIXA)
    f.registrar_falho(QOBUZ_PLAYLIST, "rede caiu")
    assert fila.executar("listar", [], f) == 0
    saida = capsys.readouterr().out
    assert "[ QOBUZ · ÁLBUM ]" in saida and "(perfil casa)" in saida
    assert "[ TIDAL · FAIXA ] 456" in saida
    assert "3. [ QOBUZ · PLAYLIST ] 777 (rede caiu)" in saida


def test_remover_por_posicao_e_por_link(f, capsys):
    f.adicionar(TIDAL_ALBUM)
    f.adicionar(QOBUZ_ALBUM)
    f.adicionar(TIDAL_FAIXA)
    assert fila.executar("remover", ["2"], f) == 0
    assert "Removido da fila" in capsys.readouterr().out
    assert [i.link for i in f.pendentes()] == [TIDAL_ALBUM, TIDAL_FAIXA]
    assert fila.executar("remover", [TIDAL_ALBUM], f) == 0
    assert [i.link for i in f.pendentes()] == [TIDAL_FAIXA]
    assert fila.executar("remover", ["9"], f) == 1
    assert fila.executar("remover", [], f) == 2
    assert fila.executar("remover", ["texto"], f) == 2


def test_nome_qobuz_slug_sem_inventar_e_cache_compartilhado(f):
    # Sem rede: o slug do próprio link; sem slug, o id (nunca inventa).
    assert f.nome_do_link(QOBUZ_ALBUM, rede=False) == "Artista Disco"
    assert f.nome_do_link("https://open.qobuz.com/album/999", rede=False) == ""
    f.guardar_nome("qobuz:album:999", "Artista — Disco")
    assert f.nome_do_link("https://open.qobuz.com/album/999", rede=False) == "Artista — Disco"
    # Mesmo id no Tidal não herda o nome do Qobuz (chave com programa).
    assert f.nome_do_link("https://tidal.com/browse/album/999", rede=False) == ""


def test_buscar_nome_qobuz_api_publica_sem_token():
    pedidos = []

    class Resposta(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def abrir(pedido, timeout=None):
        pedidos.append(pedido)
        dados = {"title": "Disco", "artist": {"name": "Artista"}}
        return Resposta(json.dumps(dados).encode())

    import os as _os

    _os.environ["TIDAL_DL_FILA_REDE"] = "1"
    try:
        nome = fila.buscar_nome_qobuz(QOBUZ_ALBUM, abrir=abrir)
    finally:
        _os.environ["TIDAL_DL_FILA_REDE"] = "0"
    assert nome == "Artista — Disco"
    assert "album_id=0886446218915" in pedidos[0].full_url
    assert "Authorization" not in pedidos[0].headers
    assert "X-User-Auth-Token" not in pedidos[0].headers


# -- migração da fila antiga ----------------------------------------------------


def _item_antigo(pasta, base, sufixo, link, motivo=""):
    os.makedirs(pasta, exist_ok=True)
    caminho = os.path.join(pasta, base + sufixo)
    with open(caminho, "w", encoding="utf-8") as arquivo:
        arquivo.write(link + "\n" + (motivo + "\n" if motivo else ""))
    return caminho


def test_migracao_sem_perda_idempotente_com_backup(tmp_path):
    antiga = str(tmp_path / "tidal-dl" / "fila")
    antiga_casa = str(tmp_path / "tidal-dl" / "perfis" / "casa" / "fila")
    _item_antigo(antiga, "00000000000000000001-aaaaaa", ".link", TIDAL_ALBUM)
    _item_antigo(antiga, "00000000000000000003-cccccc", ".falhou", TIDAL_FAIXA, "HTTP 500")
    _item_antigo(antiga_casa, "00000000000000000002-bbbbbb", ".andamento", QOBUZ_ALBUM)
    with open(os.path.join(antiga, "nomes.json"), "w", encoding="utf-8") as arquivo:
        json.dump({"album:123": "Artista — Disco"}, arquivo)

    f = fila.Fila(str(tmp_path / "unica"), antigas=[(antiga, ""), (antiga_casa, "casa")])
    pendentes, andamento, falhos = f.listar_tudo()
    # Ordem original de chegada entre as pastas; andamento órfão volta.
    assert [i.link for i in pendentes] == [TIDAL_ALBUM, QOBUZ_ALBUM]
    assert andamento == []
    assert [(i.link, i.motivo) for i in falhos] == [(TIDAL_FAIXA, "HTTP 500")]
    assert pendentes[1].perfil == "casa"  # perfil da pasta vira perfil do item
    assert f.nome_do_link(TIDAL_ALBUM, rede=False) == "Artista — Disco"
    # Backup intacto + marca de migrada.
    assert os.path.isfile(os.path.join(antiga, "00000000000000000001-aaaaaa.link"))
    marca = json.loads(Path(os.path.join(antiga, fila.ARQUIVO_MIGRADA)).read_text(encoding="utf-8"))
    assert len(marca["arquivos"]) == 2

    # Idempotente: ler de novo não duplica; baixar/limpar não ressuscita.
    assert f.migrar_antigas() == 0
    assert len(f.pendentes()) == 2
    f.limpar()
    assert f.listar_tudo() == ([], [], [])

    # Versão antiga grava item novo na fila velha: próxima leitura importa.
    _item_antigo(antiga, "00000000000000000009-zzzzzz", ".link", TIDAL_FAIXA)
    assert [i.link for i in f.pendentes()] == [TIDAL_FAIXA]


def test_migracao_nao_roda_com_consumidor_ativo(tmp_path):
    antiga = str(tmp_path / "antiga")
    _item_antigo(antiga, "00000000000000000001-aaaaaa", ".link", TIDAL_ALBUM)
    f = fila.Fila(str(tmp_path / "unica"), antigas=[(antiga, "")])
    f.marcar_ativo()
    assert f.migrar_antigas() == 0
    assert f._listar_tudo_sem_migrar()[0] == []
    f.limpar_ativo()
    assert f.migrar_antigas() == 1


# -- consumidor: ordem global, delegação, ausente, Ctrl+C -----------------------


def test_consumir_ordem_global_intercalada_e_link_durante_a_rodada(f):
    f.adicionar(TIDAL_ALBUM)
    f.adicionar(QOBUZ_ALBUM)
    f.adicionar(TIDAL_FAIXA)
    ordem = []

    async def baixar_item(link, item, indice, total):
        ordem.append((indice, total, item.dono, link))
        if indice == 1:
            f.adicionar(QOBUZ_PLAYLIST)  # entra na mesma rodada

    resultado = asyncio.run(fila.consumir(lambda links: None, fila=f, baixar_item=baixar_item, batimento=60))
    assert [o[3] for o in ordem] == [TIDAL_ALBUM, QOBUZ_ALBUM, TIDAL_FAIXA, QOBUZ_PLAYLIST]
    assert [o[0] for o in ordem] == [1, 2, 3, 4]
    assert resultado.itens[1]["programa"] == "qobuz"
    assert f.pendentes() == [] and not f.esta_ativo()


def test_consumir_programa_ausente_falha_com_instrucao_e_segue(f, monkeypatch):
    monkeypatch.setattr(fila, "comando_do_programa", lambda programa: None)
    f.adicionar(QOBUZ_ALBUM)
    f.adicionar(TIDAL_ALBUM)
    baixados = []

    async def baixar_item(link, item, indice, total):
        if item.dono == "qobuz":
            await asyncio.to_thread(fila.delegar, link, "qobuz")
        baixados.append(link)

    resultado = asyncio.run(fila.consumir(lambda links: None, fila=f, baixar_item=baixar_item, batimento=60))
    assert baixados == [TIDAL_ALBUM]  # seguiu para o próximo
    assert resultado.falharam == [QOBUZ_ALBUM]
    falho = f.falhos()[0]
    assert "pip install qobuz-dl-ultra" in falho.motivo
    assert falho.tentativas == 1
    assert f.repetir() == 1  # repetir devolve depois de instalar


def test_consumir_ctrl_c_devolve_o_item(f):
    f.adicionar(QOBUZ_ALBUM)

    async def baixar_item(link, item, indice, total):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        asyncio.run(fila.consumir(lambda links: None, fila=f, baixar_item=baixar_item, batimento=60))
    assert [i.link for i in f.pendentes()] == [QOBUZ_ALBUM]
    assert not f.esta_ativo()


def test_delegar_monta_comando_sessao_e_perfil(monkeypatch):
    monkeypatch.setattr(fila, "comando_do_programa", lambda p: ["qobuz-dl"])
    chamadas = []

    class Resultado:
        returncode = 0
        stdout = 'resumo suprimido\n{"ok":true,"novas":3,"falhas":0,"itens":[]}\n'

    def executar(argv, **kwargs):
        chamadas.append((argv, kwargs))
        return Resultado()

    saida = fila.delegar(
        QOBUZ_ALBUM,
        "qobuz",
        perfil="casa",
        posicao="2/5",
        atalho=True,
        diretorio="/tmp/unica",
        executar=executar,
    )
    argv, kwargs = chamadas[0]
    assert argv == [
        "qobuz-dl",
        "dl",
        "--atalho",
        "--atalho-json",
        "--perfil",
        "casa",
        QOBUZ_ALBUM,
    ]
    assert kwargs["env"]["ULTRA_DL_FILA_SESSAO"] == "1"
    assert kwargs["env"]["ULTRA_DL_FILA_POSICAO"] == "2/5"
    assert kwargs["env"]["ULTRA_DL_FILA_DIR"] == "/tmp/unica"
    assert saida["ok"] is True and saida["dados"]["novas"] == 3


# -- sessão externa e resumo único ----------------------------------------------


def test_sessao_externa_prefixo_resumo_suprimido_so_json(capsys):
    a = atalho_mod.Atalho(
        executar=lambda c: 0,
        com_json=True,
        sessao_externa_fila=True,
        posicao_fila="2/5",
    )
    assert a.titulo().startswith("Fila 2/5 · ")
    a.finalizar(ok=True)
    saida = capsys.readouterr().out.strip()
    dados = json.loads(saida)  # só o JSON, sem resumo do link
    assert dados["programa"] == "tidal" and "itens" in dados


def test_resumo_unico_com_programa_por_item():
    a = atalho_mod.Atalho(executar=lambda c: 0)
    a.definir_link(1, 2, 1)
    a.registrar_delegado(
        "qobuz",
        QOBUZ_PLAYLIST,
        {
            "ok": True,
            "novas": 7,
            "falhas": 0,
            "itens": [
                {
                    "programa": "qobuz",
                    "tipo": "Playlist",
                    "nome": "Minha playlist",
                    "novas": 7,
                    "falhas": 0,
                    "ok": True,
                }
            ],
        },
        True,
    )
    a.registrar_link_falho(TIDAL_ALBUM, "tidal")
    texto, dados = a.resumo(ok=False)
    assert "[ QOBUZ · PLAYLIST ]" in texto
    assert "✓ Minha playlist" in texto
    assert "[ LINKS QUE FALHARAM ]" in texto and "[TIDAL]" in texto
    assert dados["novas"] == 7 and dados["itens"][0]["programa"] == "qobuz"


def test_anel_cumulativo_nao_zera_ao_trocar_de_link():
    from tidal_dl.auxiliares import events

    a = atalho_mod.Atalho(executar=lambda c: 0, escala=1, batida=0)
    events.assinar(a.ao_evento)
    try:
        a.definir_link(1, 2, 1)
        events.lancamento_iniciado("/m/A", "album", "Disco", "Art", "1", 2)
        events.faixa("/m/A", 1, "a1", "Um", "Art", "concluido")
        events.faixa("/m/A", 2, "a2", "Dois", "Art", "concluido")
        assert a._totais() == (2, 2)
        a.definir_link(2, 2, 0)
        assert a._totais() == (2, 2)  # anel cumulativo: próximo link continua acima
        # Resultado pendente do link 1 aparece antes (devin #171),
        # com o contexto dele; depois o título é do link 2.
        assert a.titulo() == "Fila 1/2 · [01/02] Pronta ✓"
        a._tela_desde -= atalho_mod.TELA_ETAPA_S + 1
        assert a.titulo() == "Fila 1/2 · [02/02] Pronta ✓"
        a._tela_desde -= atalho_mod.TELA_ETAPA_S + 1
        assert a.titulo().startswith("Fila 2/2 · ")
    finally:
        events.desassinar(a.ao_evento)


# -- CLI: dl @fila delegando -----------------------------------------------------


class _TidalFalso:
    baixados: list = []

    def __init__(self, settings, paths=None):
        pass

    async def initialize(self):
        return self

    async def download_urls(self, urls, include_eps=False):
        _TidalFalso.baixados.extend(urls)
        return {"ok": len(urls), "failed": 0}

    async def aclose(self):
        pass


def test_cli_dl_arroba_fila_delega_qobuz_na_ordem(monkeypatch, tmp_path, capsys):
    from tidal_dl.settings import TidalDLSettings
    from tidal_dl.utils import get_config_paths

    _TidalFalso.baixados = []
    monkeypatch.setattr(cli, "TidalDL", _TidalFalso)
    TidalDLSettings().save(get_config_paths()["config_file"])
    delegados = []

    def delegar_falso(link, programa, **kwargs):
        delegados.append((link, programa, kwargs.get("perfil"), kwargs.get("posicao")))
        return {"ok": True, "codigo": 0, "dados": None, "motivo": ""}

    monkeypatch.setattr(fila, "delegar", delegar_falso)
    f = fila.Fila()
    f.adicionar(QOBUZ_ALBUM, perfil="casa")
    f.adicionar(TIDAL_ALBUM)
    assert asyncio.run(cli.async_main(["dl", "@fila"])) == 0
    assert delegados == [(QOBUZ_ALBUM, "qobuz", "casa", "1/2")]
    assert _TidalFalso.baixados == [TIDAL_ALBUM]
    saida = capsys.readouterr().out
    assert "[QOBUZ]" in saida and "[TIDAL]" in saida  # resumo final único
    assert f.pendentes() == []


def test_cli_fila_adicionar_qobuz_e_remover(capsys):
    assert asyncio.run(cli.async_main(["fila", "adicionar", QOBUZ_ALBUM])) == 0
    assert "[ QOBUZ · ÁLBUM ]" in capsys.readouterr().out
    assert asyncio.run(cli.async_main(["fila", "remover", "1"])) == 0
    assert "Removido da fila" in capsys.readouterr().out
    assert fila.Fila().pendentes() == []


# -- apontamentos do review (devin PR #146) --------------------------------------


def test_delegar_terminal_sem_sessao_externa_e_sem_perfil_herdado(monkeypatch):
    # No terminal a sessão externa ligaria o modo Atalho no filho e o
    # código de saída deixaria de dizer a falha; item sem perfil é o
    # padrão do dono, nunca a conta de quem consome.
    monkeypatch.setattr(fila, "comando_do_programa", lambda p: ["tidal-dl"])
    monkeypatch.setenv("TIDAL_DL_PROFILE", "casa")
    chamadas = []

    class Resultado:
        returncode = 1
        stdout = ""

    def executar(argv, **kwargs):
        chamadas.append((argv, kwargs))
        return Resultado()

    saida = fila.delegar(TIDAL_ALBUM, "tidal", atalho=False, executar=executar)
    argv, kwargs = chamadas[0]
    assert "--perfil" not in argv
    assert "ULTRA_DL_FILA_SESSAO" not in kwargs["env"]
    assert "TIDAL_DL_PROFILE" not in kwargs["env"]
    assert saida["ok"] is False  # falha do filho não é sucesso


def test_delegar_propaga_dry_run_e_tag_only(monkeypatch):
    monkeypatch.setattr(fila, "comando_do_programa", lambda p: ["qobuz-dl"])
    chamadas = []

    class Resultado:
        returncode = 0
        stdout = ""

    fila.delegar(
        QOBUZ_ALBUM,
        "qobuz",
        extra=["--dry-run", "--tag-only"],
        executar=lambda argv, **kw: chamadas.append(argv) or Resultado(),
    )
    assert chamadas[0][-3:] == ["--dry-run", "--tag-only", QOBUZ_ALBUM]


def test_consumir_simular_nao_confirma_nem_remove(f):
    f.adicionar(TIDAL_ALBUM)
    f.adicionar(QOBUZ_ALBUM)

    async def baixar_item(link, item, indice, total):
        if item.dono == "qobuz":
            raise RuntimeError("simulação falhou")

    resultado = asyncio.run(
        fila.consumir(
            lambda links: None,
            fila=f,
            baixar_item=baixar_item,
            batimento=60,
            simular=True,
        )
    )
    assert resultado.falharam == [QOBUZ_ALBUM]
    assert [i.link for i in f.pendentes()] == [TIDAL_ALBUM, QOBUZ_ALBUM]
    assert f.falhos() == []


def test_remover_por_posicao_com_consumidor_ativo_recusa(f, capsys):
    f.adicionar(TIDAL_ALBUM)
    f.adicionar(TIDAL_FAIXA)
    f.marcar_ativo()
    assert fila.executar("remover", ["1"], f) == 1
    assert "remova pelo link" in capsys.readouterr().out
    assert len(f.pendentes()) == 2
    assert fila.executar("remover", [TIDAL_ALBUM], f) == 0  # link é estável
    f.limpar_ativo()


def test_delegar_no_processo_sem_subprocesso(monkeypatch):
    # Rota do iOS/a-Shell: dono roda neste processo, sessão externa e
    # JSON capturado, ambiente restaurado no fim.
    import sys
    import types

    chamadas = []
    modulo = types.ModuleType("qobuz_dl")
    cli_modulo = types.ModuleType("qobuz_dl.cli")

    async def async_main(argv):
        chamadas.append((list(argv), os.environ.get("ULTRA_DL_FILA_SESSAO")))
        print('{"ok":true,"programa":"qobuz","novas":2,"falhas":0,"itens":[]}')
        return 0

    cli_modulo.async_main = async_main
    modulo.cli = cli_modulo
    monkeypatch.setitem(sys.modules, "qobuz_dl", modulo)
    monkeypatch.setitem(sys.modules, "qobuz_dl.cli", cli_modulo)
    monkeypatch.setattr(fila.importlib.util, "find_spec", lambda nome: object())
    saida = asyncio.run(
        fila.delegar_no_processo(QOBUZ_ALBUM, "qobuz", perfil="casa", posicao="1/2", atalho=True)
    )
    assert saida["ok"] is True and saida["dados"]["novas"] == 2
    assert chamadas[0][0][:4] == ["dl", "--atalho", "--atalho-json", "--perfil"]
    assert chamadas[0][1] == "1"
    assert "ULTRA_DL_FILA_SESSAO" not in os.environ


def test_cli_fila_so_qobuz_sem_login_tidal(monkeypatch, tmp_path, capsys):
    from tidal_dl.settings import TidalDLSettings
    from tidal_dl.utils import get_config_paths

    class TidalDeslogado:
        def __init__(self, settings, paths=None):
            self.settings = settings
            self.api = None

        async def initialize(self):
            from tidal_dl.nucleo.exceptions import AuthenticationError

            raise AuthenticationError("Você não está logado")

        async def download_urls(self, urls, include_eps=False):  # pragma: no cover
            raise AssertionError("não pode baixar nativo")

        async def aclose(self):
            pass

    monkeypatch.setattr(cli, "TidalDL", TidalDeslogado)
    TidalDLSettings().save(get_config_paths()["config_file"])
    monkeypatch.setattr(
        fila,
        "delegar",
        lambda link, programa, **kw: {
            "ok": True,
            "codigo": 0,
            "dados": None,
            "motivo": "",
        },
    )
    f = fila.Fila()
    f.adicionar(QOBUZ_ALBUM)
    assert asyncio.run(cli.async_main(["fila", "baixar"])) == 0
    assert f.pendentes() == []


def test_cli_fila_so_qobuz_sem_config_ini_nem_assistente(monkeypatch, capsys):
    # Perfil novo sem config.ini: fila só do Qobuz não para no assistente
    # do Tidal nem exige login (Atalho sem entrada interativa).
    class TidalDeslogado:
        def __init__(self, settings, paths=None):
            self.settings = settings
            self.api = None

        async def initialize(self):  # pragma: no cover - não pode chamar
            raise AssertionError("login não pode ser exigido")

        async def aclose(self):
            pass

    monkeypatch.setattr(cli, "TidalDL", TidalDeslogado)
    monkeypatch.setattr(
        fila,
        "delegar",
        lambda link, programa, **kw: {
            "ok": True,
            "codigo": 0,
            "dados": None,
            "motivo": "",
        },
    )
    f = fila.Fila()
    f.adicionar(QOBUZ_ALBUM)
    assert asyncio.run(cli.async_main(["dl", "--atalho", "@fila"])) == 0
    assert f.pendentes() == []


@pytest.mark.parametrize(
    ("argv", "ambiente", "abre_assistente"),
    [
        (["fila", "baixar"], {}, True),
        (["dl", "@fila"], {"TIDAL_DL_ATALHO": "1"}, False),
        (["dl", "--dry-run", "@fila"], {}, False),
    ],
)
def test_primeira_fila_nativa_assistente_so_interativo_sem_atalho_nem_simulacao(
    monkeypatch, argv, ambiente, abre_assistente
):
    # Perfil novo com item Tidal do próprio perfil: terminal interativo
    # oferece o assistente (login) antes de o item virar falho; modo
    # Atalho por ambiente e simulação nunca param no assistente (a
    # simulação também não pode gravar config.ini por ele).
    import sys

    from tidal_dl.utils import get_config_paths

    class TTYInput(io.StringIO):
        def isatty(self):
            return True

    for nome, valor in ambiente.items():
        monkeypatch.setenv(nome, valor)
    monkeypatch.setattr(sys, "stdin", TTYInput())
    chamadas = []

    async def cmd_config_falso(ns, paths):
        chamadas.append(ns.acao)
        return 130

    async def run_online_falso(command, args, settings, paths):
        return 0

    monkeypatch.setattr(cli, "cmd_config", cmd_config_falso)
    monkeypatch.setattr(cli, "run_online", run_online_falso)
    f = fila.Fila()
    f.adicionar(TIDAL_ALBUM)
    assert not os.path.exists(get_config_paths()["config_file"])
    esperado = 130 if abre_assistente else 0
    assert asyncio.run(cli.async_main(argv)) == esperado
    assert chamadas == (["reset"] if abre_assistente else [])
    assert len(f.pendentes()) == 1
    if "--dry-run" in argv:
        assert not os.path.exists(get_config_paths()["config_file"])


def test_resumo_sem_download_dry_run_tag_only_nao_e_falha():
    a = atalho_mod.Atalho(executar=lambda c: 0, sem_download=True)
    _texto, dados = a.resumo(ok=True)
    assert dados["ok"] is True and dados["albuns"] == 0


def test_done_vinculado_ao_canal_nao_so_a_sessao(monkeypatch, capsys):
    # Protocolo do arquivo é do ultra-core novo ainda não publicado
    # (PR coordenado): sessão externa SEM canal = consumidor antigo,
    # que não fecha o banner -- o dono manda o `--done` como antes.
    # Com canal, quem fecha é o pai no fim da rodada.
    monkeypatch.delenv("ULTRA_DL_FILA_PROGRESSO", raising=False)
    comandos: list[str] = []
    a = atalho_mod.Atalho(
        executar=lambda c: comandos.append(c) or 0,
        com_json=True,
        sessao_externa_fila=True,
        posicao_fila="1/2",
    )
    a.finalizar(ok=True)
    capsys.readouterr()
    assert comandos[-1] == "progress --done"

    # Consumidor real (ultra-core com o protocolo): o ambiente vem
    # dele, sem injetar a variável na mão. Núcleo publicado antigo
    # não tem a ponta consumidora -- pula até publicar/coordenar.
    programas = pytest.importorskip("ultra_core.orquestrador.programas")
    arquivo_progresso = getattr(programas, "arquivo_progresso", None)
    if arquivo_progresso is None:
        pytest.skip("ultra-core publicado sem o canal de progresso (PR coordenado)")
    with arquivo_progresso("tidal") as ambiente:
        for chave, valor in ambiente.items():
            monkeypatch.setenv(chave, valor)
        comandos.clear()
        a = atalho_mod.Atalho(
            executar=lambda c: comandos.append(c) or 0,
            com_json=True,
            sessao_externa_fila=True,
            posicao_fila="1/2",
        )
        a.finalizar(ok=True)
        capsys.readouterr()
        assert "progress --done" not in comandos
