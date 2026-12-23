"""Paridade visual aprovada: OPÇÃO ALTERADA, LINKS e COMMENT destrinchado.

Captura a saída de verdade em 40, 72 e 80 colunas (iPhone/a-Shell, teto
do painel e tela larga): ``config set`` igual ao qobuz (sem linha verde
solta), inspect com LINKS dentro do retângulo, na mesma largura dos
painéis vizinhos e com rótulos legíveis. A URL nunca vaza do retângulo
nem aumenta o painel (correção da foto do qobuz PR #76): quebra
visualmente dentro da caixa, bordas intactas, e continua um link só --
cada segmento visual com OSC 8 para a URI inteira, todos com o mesmo
``id``, clicar qualquer pedaço abre o endereço completo. O COMMENT sai
de OUTRAS TAGS destrinchado em painel próprio, agrupado por categoria
(``01 ORIGEM`` ... ``08 NOTAS``, cabeçalho só no painel) com coluna de
valores fixa: cada parte na sua linha, rótulo em accent, links em
linhas próprias com a mesma quebra. Login e
erro do ``--abrir`` sem URL solta; painéis de config/doctor alinhados ao
qobuz. Sem cor/TTY (``NO_COLOR``) ou no espelho do Atalho, cada URL do
LINKS sai inteira numa linha só, fora do retângulo, pronta para copiar
-- mesmo fallback do qobuz (PR #74), em todos os chamadores. A fila
continua texto puro do Atalho, como no qobuz.
"""

from __future__ import annotations

import argparse
import asyncio
import re

import pytest

from tidal_dl import cli, ui
from tidal_dl.auxiliares import assistente, doctor, inspect_cmd, inspect_data
from tidal_dl.ui.links import linhas_painel_links, link_clicavel

pytestmark = pytest.mark.unit

_ANSI = re.compile(r"\x1b(?:\[[0-9;]*m|\]8;[^;\x07]*;[^\x07]*\x07)")
_OSC8 = re.compile(r"\x1b\]8;([^;\x07]*);([^\x07]*)\x07([^\x1b]*)\x1b\]8;;\x07")

URL_TIDAL = "https://tidal.com/track/123456789"
URL_ALBUM = "https://tidal.com/album/987654321"
URL_ARTISTA = "https://tidal.com/artist/555444333"
URL_APPLE = "https://music.apple.com/br/album/exemplo/123456789?i=987654321&l=pt-BR"


def _sem_ansi(texto: str) -> str:
    return _ANSI.sub("", texto)


def _terminal(largura: int, *, cor: bool = True) -> None:
    ui.configure(quiet=False, verbose=False, color=cor, largura=largura, accent="255;0;0")


def _args_config(**kwargs):
    base = {
        "acao": "set",
        "chave": "quality",
        "valor": "3",
        "show": False,
        "reset": False,
        "nova": False,
        "json": False,
    }
    base.update(kwargs)
    return argparse.Namespace(**base)


def _trechos_clicaveis(bruto: str, url: str) -> str:
    """Concatena os segmentos visíveis cujo OSC 8 aponta para ``url``."""
    return "".join(texto for _params, alvo, texto in _OSC8.findall(bruto) if alvo == url)


def _ids_do_link(bruto: str, url: str) -> set:
    """Os ``id=`` dos segmentos OSC 8 que apontam para ``url``."""
    return {
        params.removeprefix("id=")
        for params, alvo, _texto in _OSC8.findall(bruto)
        if alvo == url and params.startswith("id=")
    }


# --------------------------------------------------------------------------
# Ponte local de links
# --------------------------------------------------------------------------
@pytest.mark.parametrize("largura", [40, 72, 80])
def test_painel_links_retangulo_rotulos_e_osc8(largura):
    _terminal(largura)
    linhas = linhas_painel_links(
        [
            ("Faixa no Tidal", URL_TIDAL),
            ("Álbum no Tidal", URL_ALBUM),
            ("Artista no Tidal", URL_ARTISTA),
            ("Faixa na Apple Music", URL_APPLE),
        ]
    )
    bruto = "\n".join(linhas)
    out = _sem_ansi(bruto)
    assert "╭─ LINKS " in out
    for rotulo in ("Faixa no Tidal:", "Álbum no Tidal:", "Artista no Tidal:", "Faixa na Apple Music:"):
        assert f"│ {rotulo}" in out
    # Retângulo fechado e intacto, na mesma largura dos painéis
    # vizinhos (Painel do núcleo): TODA linha tem a largura da caixa e
    # borda dos dois lados -- a URL quebra dentro, nunca vaza nem
    # aumenta o painel.
    assert out.splitlines()[-1].startswith("╰")
    largura_caixa = len(_sem_ansi(ui.painel("LINKS").render()[0]))
    for linha in out.splitlines():
        assert len(linha) == largura_caixa, linha
        assert linha[0] in "╭│╰" and linha[-1] in "╮│╯", linha
    # Um link só por URL: os segmentos visuais concatenam na URL exata,
    # cada um com OSC 8 para a URI inteira e todos com o mesmo id.
    for url in (URL_TIDAL, URL_ALBUM, URL_ARTISTA, URL_APPLE):
        assert _trechos_clicaveis(bruto, url) == url
        assert len(_ids_do_link(bruto, url)) == 1
    # Rótulo em accent_color.
    assert ui.padrao.accent.escape in bruto


@pytest.mark.parametrize("largura", [40, 72, 80])
def test_painel_links_sem_cor_url_inteira_fora_do_retangulo(largura):
    # Sem clique para compensar a quebra, segmentar dentro da caixa
    # deixaria a URL longa não-copiável (só um pedaço, com bordas):
    # cada URL sai inteira numa linha só, fora do retângulo, igual
    # ao qobuz -- mesmo a que caberia na caixa em 80 colunas.
    _terminal(largura, cor=False)
    linhas = linhas_painel_links([("Faixa no Tidal", URL_TIDAL), ("Faixa na Apple Music", URL_APPLE)])
    assert linhas == [
        "Faixa no Tidal:",
        URL_TIDAL,
        "",
        "Faixa na Apple Music:",
        URL_APPLE,
    ]
    bruto = "\n".join(linhas)
    assert "\x1b]8" not in bruto and "\x1b[" not in bruto
    assert "╭" not in bruto and "│" not in bruto and "╰" not in bruto
    assert linhas_painel_links([]) == []
    assert linhas_painel_links([("Faixa no Tidal", "   ")]) == []


@pytest.mark.parametrize("largura", [40, 72, 80])
def test_painel_links_espelho_do_atalho_url_inteira_sem_osc8(monkeypatch, largura):
    # Espelho do Atalho é texto puro mesmo com cor ligada: sem OSC 8
    # e com a URL inteira copiável, como no qobuz.
    _terminal(largura)
    monkeypatch.setattr(ui.padrao, "espelho", lambda texto: None)
    linhas = linhas_painel_links([("Faixa na Apple Music", URL_APPLE)])
    assert linhas == ["Faixa na Apple Music:", URL_APPLE]
    assert "\x1b]8" not in "\n".join(linhas)


def test_link_clicavel_sanitiza_controle_e_espaco():
    bruto = link_clicavel("abrir", "https://exemplo.com/a b\x1b]8;;malicioso\x07")
    assert bruto.count("\x1b]8;;") == 2  # só o par legítimo
    assert "https://exemplo.com/a%20b]8;;malicioso" in bruto
    assert link_clicavel("abrir", URL_TIDAL, ativo=False) == "abrir"


# --------------------------------------------------------------------------
# config set / completar / perfis / preferencias
# --------------------------------------------------------------------------
@pytest.mark.parametrize("largura", [40, 80])
def test_config_set_painel_opcao_alterada(tmp_path, capsys, largura):
    _terminal(largura)
    cfg = tmp_path / "config.ini"
    cfg.write_text("[tidal]\nquality = 2\n", encoding="utf-8")
    assert cli._cmd_config_acao(_args_config(), {"config_file": str(cfg)}) == 0
    bruto = capsys.readouterr().out
    out = _sem_ansi(bruto)
    assert "╭─ OPÇÃO ALTERADA " in out
    assert "OPÇÃO" in out and "[tidal] quality" in out
    assert "ANTES" in out and "2" in out
    assert "AGORA" in out and "3" in out
    # Sem a linha verde solta de antes ([+] quality = 3 (antes: 2)).
    assert "[+]" not in out and "quality = 3" not in out
    assert ui.padrao.accent.escape in bruto
    assert max(len(linha) for linha in out.splitlines()) <= largura
    assert "quality = 3" in cfg.read_text(encoding="utf-8")


def test_config_set_nova_e_accent_aplicado_no_painel(tmp_path, capsys):
    _terminal(80)
    cfg = tmp_path / "config.ini"
    cfg.write_text("[tidal]\n", encoding="utf-8")
    args = _args_config(chave="accent_color", valor="red")
    assert cli._cmd_config_acao(args, {"config_file": str(cfg)}) == 0
    bruto = capsys.readouterr().out
    out = _sem_ansi(bruto)
    assert "OPÇÃO ALTERADA" in out and "(nova)" in out
    assert "255;0;0" in out  # R;G;B canônico do nome de cor
    # Painel já na cor nova (vermelho), não na anterior.
    assert "255;0;0" in bruto or "38;2;255;0;0" in bruto


@pytest.mark.parametrize("largura", [40, 80])
def test_config_completar_painel_do_qobuz(tmp_path, capsys, largura):
    _terminal(largura)
    cfg = tmp_path / "config.ini"
    cfg.write_text("[tidal]\nquality = 2\n", encoding="utf-8")
    args = _args_config(acao="completar", chave=None, valor=None)
    assert cli._cmd_config_acao(args, {"config_file": str(cfg)}) == 0
    out = _sem_ansi(capsys.readouterr().out)
    assert "╭─ CONFIG COMPLETADO " in out, out
    assert "ARQUIVO" in out and "ACRESCENTADAS" in out, out
    assert "├" in out, out  # divisória entre cabeçalho, chaves e aviso
    # Em 40 colunas o aviso quebra entre "foi" e "alterada.":
    assert "Nenhuma opção" in out and "alterada." in out, out
    assert max(len(linha) for linha in out.splitlines()) <= largura, out


@pytest.mark.parametrize("largura", [40, 80])
def test_config_perfis_painel_do_qobuz(tmp_path, capsys, largura):
    _terminal(largura)
    cfg = tmp_path / "config.ini"
    cfg.write_text("[tidal]\nquality = 2\n", encoding="utf-8")
    args = _args_config(acao="perfis", chave=None, valor=None)
    assert cli._cmd_config_acao(args, {"config_file": str(cfg)}) == 0
    out = _sem_ansi(capsys.readouterr().out)
    assert "╭─ PERFIS " in out and "EM USO" in out, out
    assert "Use outro perfil com:" in out, out
    assert "tidal-dl" in out and "--perfil" in out, out
    assert max(len(linha) for linha in out.splitlines()) <= largura, out


# --------------------------------------------------------------------------
# inspect: LINKS no relatório e no --abrir (sucesso e erro)
# --------------------------------------------------------------------------
@pytest.mark.parametrize("largura", [40, 72, 80])
def test_inspect_mostrar_links_dentro_do_retangulo(capsys, largura):
    _terminal(largura)
    inspect_cmd._mostrar_links([("Faixa no Tidal", URL_TIDAL), ("Faixa na Apple Music", URL_APPLE)])
    bruto = capsys.readouterr().out
    out = _sem_ansi(bruto)
    assert "╭─ LINKS " in out
    assert "Faixa no Tidal:" in out and "Faixa na Apple Music:" in out
    assert _trechos_clicaveis(bruto, URL_APPLE) == URL_APPLE
    assert len(_ids_do_link(bruto, URL_APPLE)) == 1
    # Nada vaza do retângulo, nem em 40 colunas.
    assert max(len(linha) for linha in out.splitlines()) <= largura


@pytest.mark.parametrize("largura", [40, 72, 80])
def test_inspect_mostrar_links_sem_cor_url_inteira_copiavel(capsys, largura):
    _terminal(largura, cor=False)
    inspect_cmd._mostrar_links([("Faixa no Tidal", URL_TIDAL), ("Faixa na Apple Music", URL_APPLE)])
    out = capsys.readouterr().out
    assert "\x1b]8" not in out and "╭─ LINKS" not in out
    assert URL_TIDAL in out.splitlines()
    assert URL_APPLE in out.splitlines()


@pytest.mark.parametrize("largura", [40, 80])
def test_inspect_abrir_erro_e_sucesso_sem_url_solta(tmp_path, monkeypatch, capsys, largura):
    _terminal(largura)
    arquivo = tmp_path / "01.flac"
    arquivo.write_bytes(b"fLaC")
    monkeypatch.setattr(
        inspect_cmd.inspect_data,
        "ler_arquivo",
        lambda caminho: {"campos": {"link_apple_faixa": URL_APPLE}},
    )
    assert inspect_cmd.abrir_link_do_arquivo(str(arquivo), "apple", abridor=lambda url: False) == 1
    bruto = capsys.readouterr().out
    out = _sem_ansi(bruto)
    assert "Não consegui abrir o link" in out
    assert "╭─ LINKS " in out and "Faixa na Apple Music:" in out
    assert _trechos_clicaveis(bruto, URL_APPLE) == URL_APPLE

    # Erro com --quiet e sem cor: sem retângulo segmentado, a URL
    # integral sai numa linha só, copiável (fallback do qobuz).
    ui.configure(quiet=True, color=False, largura=largura)
    assert inspect_cmd.abrir_link_do_arquivo(str(arquivo), "apple", abridor=lambda url: False) == 1
    out = _sem_ansi(capsys.readouterr().out)
    assert "╭─ LINKS" not in out and URL_APPLE in out.splitlines()
    ui.configure(quiet=False, color=True, largura=largura)

    assert inspect_cmd.abrir_link_do_arquivo(str(arquivo), "apple", abridor=lambda url: True) == 0
    bruto = capsys.readouterr().out
    out = _sem_ansi(bruto)
    assert "Link aberto." in out and "╭─ LINKS " in out
    assert _trechos_clicaveis(bruto, URL_APPLE) == URL_APPLE


# --------------------------------------------------------------------------
# auth: URL do login dentro do painel LINKS
# --------------------------------------------------------------------------
@pytest.mark.parametrize("largura", [40, 80])
def test_login_pkce_url_no_painel_links(tmp_path, monkeypatch, capsys, largura):
    _terminal(largura)
    from tidal_dl.api.auth import Credentials
    from tidal_dl.configuracao.settings import TidalDLSettings

    url_login = "https://login.tidal.com/authorize?response_type=code&client_id=exemplo&code_challenge=abc123"

    async def login_falso(
        http,
        *,
        show_url,
        ask_redirect,
        on_error,
        on_servidor=None,
        servidor_local=False,
        abrir_navegador=True,
    ):
        assert (
            servidor_local is False and abrir_navegador is False
        )  # sem TTY: não abre servidor/navegador sozinho
        if on_servidor:
            on_servidor(None, False)
        show_url(url_login)
        return Credentials(access_token="A", refresh_token="R", user_id="1", country_code="BR")

    class HttpFalso:
        async def aclose(self):
            return None

    monkeypatch.setattr(assistente, "login_pkce", login_falso)
    monkeypatch.setattr(assistente, "uses_local_pkce_callback", lambda: False)
    paths = {
        "config_file": str(tmp_path / "config.ini"),
        "credentials_file": str(tmp_path / "credentials.json"),
    }
    creds, _onde = asyncio.run(
        assistente.fazer_login(TidalDLSettings(disable_keyring=True), paths, "pkce", http=HttpFalso())
    )
    assert creds.user_id == "1"
    bruto = capsys.readouterr().out
    out = _sem_ansi(bruto)
    assert "LOGIN PELO NAVEGADOR" in out
    assert "╭─ LINKS " in out and "Entrar no Tidal pelo navegador:" in out
    assert _trechos_clicaveis(bruto, url_login) == url_login
    assert len(_ids_do_link(bruto, url_login)) == 1
    # Também no login (48, largura das caixas do assistente) nada vaza.
    assert max(len(linha) for linha in out.splitlines()) <= largura


# --------------------------------------------------------------------------
# doctor / fila: respiro do qobuz; fila continua texto puro do Atalho
# --------------------------------------------------------------------------
@pytest.mark.parametrize("largura", [40, 80])
def test_doctor_respiro_antes_e_depois(capsys, largura):
    _terminal(largura)
    resultados = [doctor.Check(doctor.PASS, "Python", "3.12")]
    assert doctor.render(resultados) == 0
    out = _sem_ansi(capsys.readouterr().out)
    assert out.startswith("\n")
    assert out.endswith("\n\n")
    assert "Doctor" in out


def test_fila_continua_texto_puro_do_atalho():
    # A saída da fila é consumida pelo Atalho do iOS (texto puro), igual
    # ao qobuz: nada de painel/OSC 8 aqui, mesmo com cor ligada.
    from tidal_dl.auxiliares.fila import Adicao, _texto_adicao

    _terminal(40)
    texto = _texto_adicao(Adicao(link="https://exemplo.com/x", resultado="invalido"))
    assert "Link não reconhecido" in texto
    assert "\x1b]8" not in texto and "╭" not in texto


@pytest.mark.parametrize("largura", [40, 80])
def test_login_sem_cor_url_integral_copiavel(tmp_path, monkeypatch, capsys, largura):
    # Sem OSC 8 (--no-color), nada de retângulo com a URL segmentada:
    # ela sai inteira numa linha só, pronta para colar no navegador,
    # igual ao qobuz (antes saía a caixa E a integral duplicada).
    _terminal(largura, cor=False)
    from tidal_dl.api.auth import Credentials
    from tidal_dl.configuracao.settings import TidalDLSettings

    url_login = "https://login.tidal.com/authorize?response_type=code&client_id=exemplo"

    async def login_falso(
        http,
        *,
        show_url,
        ask_redirect,
        on_error,
        on_servidor=None,
        servidor_local=False,
        abrir_navegador=True,
    ):
        assert (
            servidor_local is False and abrir_navegador is False
        )  # sem TTY: não abre servidor/navegador sozinho
        if on_servidor:
            on_servidor(None, False)
        show_url(url_login)
        return Credentials(access_token="A", refresh_token="R", user_id="1", country_code="BR")

    class HttpFalso:
        async def aclose(self):
            return None

    monkeypatch.setattr(assistente, "login_pkce", login_falso)
    monkeypatch.setattr(assistente, "uses_local_pkce_callback", lambda: False)
    paths = {
        "config_file": str(tmp_path / "config.ini"),
        "credentials_file": str(tmp_path / "credentials.json"),
    }
    asyncio.run(
        assistente.fazer_login(TidalDLSettings(disable_keyring=True), paths, "pkce", http=HttpFalso())
    )
    out = _sem_ansi(capsys.readouterr().out)
    assert "╭─ LINKS" not in out
    assert out.splitlines().count(url_login) == 1


def test_inspect_links_multivalor_e_esquema_nao_web(capsys):
    _terminal(80)
    inspect_cmd._mostrar_links(
        [
            ("Faixa no Tidal", f"{URL_TIDAL} / {URL_ALBUM}"),
            ("Faixa no Tidal", "file:///etc/passwd"),
        ]
    )
    bruto = capsys.readouterr().out
    assert _trechos_clicaveis(bruto, URL_TIDAL) == URL_TIDAL
    assert _trechos_clicaveis(bruto, URL_ALBUM) == URL_ALBUM
    assert "file:///etc/passwd" in _sem_ansi(bruto)
    assert "\x1b]8;;file:" not in bruto  # esquema não-web não vira clique


# --------------------------------------------------------------------------
# inspect: COMMENT destrinchado em painel próprio
# --------------------------------------------------------------------------
COMMENT_FOTO = "\n".join(
    [
        "Fonte: Tidal",
        "Qualidade: FLAC 24-bit / 44,1 kHz / Estéreo",
        "Hi-res: Sim",
        "Duração: 3:45",
        "Tipo: Album",
        "Lançamento: 01/01/2024",
        "Trk ID: 123456789",
        f"Faixa Tidal: {URL_TIDAL}",
        f"Álbum Tidal: {URL_ALBUM}",
        f"Faixa Apple Music: {URL_APPLE}",
        "Capa embutida: 1.2 MiB | Solicitada: org",
        "Capa: Apple/iTunes",
        "Letra: LRCLIB (sincronizada)",
    ]
)


def _detalhes_com_comment(comment=COMMENT_FOTO, outras=None):
    itens = outras if outras is not None else [("COVER_SOURCE", "Apple/iTunes"), ("COMMENT", comment)]
    return {
        "tecnico": {"Arquivo": "01 - Exemplo.flac"},
        "tags": dict(itens),
        "grupos": [
            ("🔗 LINKS", [("Faixa no Tidal", URL_TIDAL), ("Faixa na Apple Music", URL_APPLE)]),
            (f"📝 OUTRAS TAGS ({len(itens)})", itens),
        ],
        "capas": [],
        "letras": {"embutida": False, "sincronizada": False, "linhas": 0, "previa": "", "lrc": None},
        "problemas": [],
        "caminho": "/tmp/exemplo/01 - Exemplo.flac",
    }


def test_destrinchar_comentario_partes_e_agarrado():
    partes = inspect_data.destrinchar_comentario(COMMENT_FOTO)
    assert partes[0] == ("Fonte", "Tidal")
    assert ("Qualidade", "FLAC 24-bit / 44,1 kHz / Estéreo") in partes
    assert ("Faixa Apple Music", URL_APPLE) in partes
    assert ("Capa embutida", "1.2 MiB | Solicitada: org") in partes
    # COMMENT colapsado numa linha só (quebras viraram espaço): as
    # partes se separam pelos rótulos conhecidos, sem inventar nada.
    agarrado = COMMENT_FOTO.replace("\n", " ")
    assert inspect_data.destrinchar_comentario(agarrado) == partes
    # Texto livre sem rótulo e linha em branco sobrevivem como estão.
    assert inspect_data.destrinchar_comentario("só um recado\n\nFonte: Tidal") == [
        ("", "só um recado"),
        ("", ""),
        ("Fonte", "Tidal"),
    ]
    assert inspect_data.eh_comentario("COMMENT")
    assert inspect_data.eh_comentario("©cmt")
    assert not inspect_data.eh_comentario("COVER_SOURCE")


# COMMENT legado MP3: partes juntadas com " | " (a Letra no fim, depois
# dos links). Antes o valor do link saía "https://... |" e não era
# reconhecido como URL: nada clicável no painel.
COMMENT_LEGADO_MP3 = COMMENT_FOTO.replace("\n", " | ")


def test_destrinchar_comentario_legado_mp3_pipe():
    partes = inspect_data.destrinchar_comentario(COMMENT_LEGADO_MP3)
    # Igual ao COMMENT com quebras, inclusive o " | Solicitada: org"
    # interno da linha da capa, que não é separador de parte.
    assert partes == inspect_data.destrinchar_comentario(COMMENT_FOTO)
    assert ("Faixa Tidal", URL_TIDAL) in partes
    assert ("Letra", "LRCLIB (sincronizada)") in partes
    # Misto: pipe numa linha e quebra de verdade na seguinte também separa.
    misto = f"Fonte: Tidal | Faixa Tidal: {URL_TIDAL} | Letra: LRCLIB (sincronizada)\nTipo: Album"
    assert inspect_data.destrinchar_comentario(misto) == [
        ("Fonte", "Tidal"),
        ("Faixa Tidal", URL_TIDAL),
        ("Letra", "LRCLIB (sincronizada)"),
        ("Tipo", "Album"),
    ]
    # O --abrir acha o link no COMMENT legado, sem tag própria.
    campos = {"comentario": COMMENT_LEGADO_MP3}
    assert inspect_data.link_do_arquivo(campos, "tidal") == URL_TIDAL
    assert inspect_data.link_do_arquivo(campos, "album") == URL_ALBUM
    # Compacto, sem espaço após os dois-pontos (devin-ai PR #119): o
    # --abrir aceitava antes do destrinchamento e continua aceitando.
    compacto = f"Fonte:Tidal | Faixa Tidal:{URL_TIDAL} | Letra:LRCLIB (sincronizada)"
    assert inspect_data.destrinchar_comentario(compacto) == [
        ("Fonte", "Tidal"),
        ("Faixa Tidal", URL_TIDAL),
        ("Letra", "LRCLIB (sincronizada)"),
    ]
    assert inspect_data.link_do_arquivo({"comentario": compacto}, "tidal") == URL_TIDAL
    assert inspect_data.link_do_arquivo({"comentario": f"Faixa Tidal:{URL_TIDAL}"}, "tidal") == URL_TIDAL


@pytest.mark.parametrize("largura", [40, 80])
def test_inspect_comment_legado_mp3_link_clicavel(capsys, largura):
    _terminal(largura)
    inspect_cmd._mostrar_detalhes(_detalhes_com_comment(comment=COMMENT_LEGADO_MP3))
    bruto = capsys.readouterr().out
    out = _sem_ansi(bruto)
    assert "╭─ COMMENT " in out
    assert "│ 01 ORIGEM" in out and "│ 07 LETRA" in out
    assert "│ Fonte            : Tidal" in out  # coluna fixa (17)
    assert any(linha.startswith("│ Letra            :") for linha in out.splitlines())
    # Link do COMMENT legado clicável como um só, sem o " |" grudado:
    # segmentos concatenam na URL exata (painel LINKS + painel COMMENT).
    assert _trechos_clicaveis(bruto, URL_TIDAL) == URL_TIDAL + URL_TIDAL
    assert _trechos_clicaveis(bruto, URL_APPLE) == URL_APPLE + URL_APPLE
    for linha in out.splitlines():
        assert len(linha) <= largura, linha


@pytest.mark.parametrize("largura", [40, 72, 80])
def test_inspect_comment_destrinchado_painel_proprio(capsys, largura):
    _terminal(largura)
    inspect_cmd._mostrar_detalhes(_detalhes_com_comment())
    bruto = capsys.readouterr().out
    out = _sem_ansi(bruto)
    # Sai de OUTRAS TAGS (contagem sem ele) e ganha o painel COMMENT,
    # na mesma largura dos painéis vizinhos.
    assert "OUTRAS TAGS (1)" in out
    assert "╭─ COMMENT " in out
    linhas = out.splitlines()
    topo_comment = next(linha for linha in linhas if "─ COMMENT " in linha)
    topo_links = next(linha for linha in linhas if "─ LINKS " in linha)
    assert len(topo_comment) == len(topo_links)
    # Agrupado por categoria (cabeçalho só no painel), cada parte na
    # própria linha com o valor na coluna fixa do maior rótulo canônico
    # (17: sem "Máx. no Tidal", a coluna não anda), rótulo em accent.
    for cabecalho in (
        "01 ORIGEM",
        "02 QUALIDADE",
        "03 FAIXA",
        "04 LINKS DO SERVIÇO",
        "05 LINKS EXTERNOS",
        "06 CAPA",
        "07 LETRA",
    ):
        assert any(linha.startswith(f"│ {cabecalho}") for linha in linhas), cabecalho
        assert f"{ui.padrao.accent.escape}{cabecalho}" in bruto
    for rotulo in ("Fonte", "Qualidade", "Hi-res", "Duração", "Tipo", "Capa", "Letra"):
        preenchido = rotulo + " " * (17 - len(rotulo)) + ":"
        assert any(linha.startswith(f"│ {preenchido}") for linha in linhas), rotulo
        assert f"{ui.padrao.accent.escape}{preenchido}" in bruto
    assert "│ Fonte            : Tidal" in out
    # Links em linhas próprias: rótulo na anterior, URL recuada
    # quebrando visualmente dentro do retângulo, bordas intactas.
    assert any(linha.startswith("│ Faixa Apple Music:") for linha in linhas)
    # A URL sai nos dois painéis (LINKS e COMMENT); em cada um, os
    # segmentos concatenam na URL exata com um único id por painel.
    assert _trechos_clicaveis(bruto, URL_APPLE) == URL_APPLE + URL_APPLE
    assert len(_ids_do_link(bruto, URL_APPLE)) == 2
    # Nenhuma linha passa da largura da caixa: nada vaza do retângulo.
    for linha in linhas:
        assert len(linha) <= largura, linha


@pytest.mark.parametrize("largura", [40, 72, 80])
def test_inspect_comment_sem_cor_url_inteira(capsys, largura):
    # NO_COLOR/sem TTY: sem OSC 8 nem accent, mas o COMMENT continua
    # destrinchado, sem vazar do retângulo; a URL que cabe sai inteira
    # na linha dela e a longa quebra dentro da caixa (o LINKS, fora do
    # painel, mantém a URL inteira copiável).
    _terminal(largura, cor=False)
    inspect_cmd._mostrar_detalhes(_detalhes_com_comment())
    bruto = capsys.readouterr().out
    assert "\x1b]8" not in bruto and "\x1b[" not in bruto
    assert "─ COMMENT " in bruto
    assert any(URL_APPLE in linha for linha in bruto.splitlines())  # LINKS, copiável
    assert any(URL_TIDAL in linha for linha in bruto.splitlines())
    assert "01 ORIGEM" in bruto and "Fonte            : Tidal" in bruto
    for linha in bruto.splitlines():
        if linha[:1] in "╭│╰+-|":
            assert len(linha) <= largura, linha


def test_inspect_comment_sozinho_sem_outras_tags(capsys):
    # Só o COMMENT em OUTRAS TAGS: o grupo some e fica só o painel dele.
    _terminal(40)
    inspect_cmd._mostrar_detalhes(_detalhes_com_comment(outras=[("COMMENT", COMMENT_FOTO)]))
    out = _sem_ansi(capsys.readouterr().out)
    assert "OUTRAS TAGS" not in out
    assert "╭─ COMMENT " in out


@pytest.mark.parametrize("largura", [40, 72, 80])
def test_inspect_comment_so_url_continua_no_painel_links(capsys, largura):
    # Regressão apontada pelo devin-ai: COMMENT que é só uma URL não
    # pode virar texto comum partido no painel COMMENT -- continua no
    # LINKS, clicável com cor e inteira copiável sem cor.
    detalhes = _detalhes_com_comment(outras=[("COMMENT", URL_APPLE)])
    detalhes["grupos"] = [detalhes["grupos"][1]]  # sem o grupo LINKS das tags
    _terminal(largura)
    inspect_cmd._mostrar_detalhes(detalhes)
    bruto = capsys.readouterr().out
    out = _sem_ansi(bruto)
    assert "╭─ LINKS " in out and "COMMENT:" in out
    assert "─ COMMENT " not in out
    assert _trechos_clicaveis(bruto, URL_APPLE) == URL_APPLE
    assert len(_ids_do_link(bruto, URL_APPLE)) == 1
    assert max(len(linha) for linha in out.splitlines()) <= largura

    _terminal(largura, cor=False)
    inspect_cmd._mostrar_detalhes(detalhes)
    out = capsys.readouterr().out
    assert "\x1b]8" not in out
    assert URL_APPLE in out.splitlines()  # inteira, copiável


def test_inspect_comment_url_solta_entre_partes_e_clicavel(capsys):
    # URL sem rótulo numa linha do COMMENT também é um link só dentro
    # do retângulo, não texto comum partido sem clique.
    _terminal(40)
    inspect_cmd._mostrar_comment(f"Fonte: Tidal\n{URL_APPLE}")
    bruto = capsys.readouterr().out
    assert _trechos_clicaveis(bruto, URL_APPLE) == URL_APPLE
    assert len(_ids_do_link(bruto, URL_APPLE)) == 1
    assert max(len(linha) for linha in _sem_ansi(bruto).splitlines()) <= 40
