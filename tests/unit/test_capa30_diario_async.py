"""Capa Apple 30 s, diário de erros que aprende e limpezas async.

Fatia sem publicar: o teto da busca de capa sobe de 15 s para o do
núcleo (30 s, igual nos três programas), capa/letras/downloads aprendem
com falha temporária sem esconder erro novo nem rebaixar, e escrita de
capa/canvas, varredura de vídeos e JSON do scan saem do event loop.
"""

import asyncio
import json
import threading

from scenario import Scenario


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# Capa Apple: teto de 30 s
# ---------------------------------------------------------------------------


def test_prazo_capa_apple_eh_30_do_nucleo():
    from tidal_dl.apple.cover import PRAZO_BUSCA_CAPA_APPLE_S
    from tidal_dl.downloads import downloader as dl_mod

    assert PRAZO_BUSCA_CAPA_APPLE_S == 30.0
    assert dl_mod.PRAZO_CAPA_APPLE_S == 30.0


def test_wrapper_capa_entrega_busca_lenta_e_nomeia_prazo_vencido(monkeypatch):
    """Busca lenta dentro do teto entrega; vencido, motivo nomeia o prazo."""
    import tidal_dl.apple.cover as cover_mod

    vistos = {}

    async def nucleo_lento(*args, prazo_s=None, diario=None, fallback_capa="", **kwargs):
        vistos.update(prazo_s=prazo_s, fallback_capa=fallback_capa, diario=diario)
        await asyncio.sleep(0.2)  # lenta na escala do teste, dentro do teto
        return "https://apple/capa.jpg", "Apple/iTunes", None

    monkeypatch.setattr(cover_mod._nucleo, "get_apple_hq_cover", nucleo_lento)
    url, fonte, motivo = run(cover_mod.get_apple_hq_cover(artist="Art", album="Alb", fallback_capa="tidal"))
    assert url and fonte == "Apple/iTunes" and motivo is None
    assert vistos["prazo_s"] == 30.0 and vistos["fallback_capa"] == "tidal"
    assert vistos["diario"] is not None

    async def nucleo_sem_prazo(*args, **kwargs):
        await asyncio.sleep(5)
        return "https://apple/capa.jpg", "Apple/iTunes", None

    # Núcleo antigo (sem prazo_s na assinatura): o wrapper impõe o teto.
    monkeypatch.setattr(cover_mod._nucleo, "get_apple_hq_cover", nucleo_sem_prazo)
    url, _fonte, motivo = run(
        cover_mod.get_apple_hq_cover(artist="Art", album="Alb", prazo_s=0.05, fallback_capa="tidal")
    )
    assert url is None and "excedeu o prazo de 0.05s" in motivo


def test_capa_apple_lenta_dentro_do_teto_entrega_e_fora_cai(tmp_path, monkeypatch):
    import tidal_dl.downloads.downloader as dl_mod

    sc = Scenario(tmp_path, tracks=1, og_cover=True)
    dl = sc.downloader()
    album = run(sc.api.get_album(10))

    async def busca_lenta(**kwargs):
        assert 0 < kwargs["prazo_s"] <= dl_mod.PRAZO_CAPA_APPLE_S
        assert kwargs["fallback_capa"] == "tidal"
        await asyncio.sleep(0.2)
        return "https://apple/capa.jpg", "Apple/iTunes", None

    async def baixar(url):
        return b"\xff\xd8capa-apple", "", ""

    monkeypatch.setattr(dl_mod, "get_apple_hq_cover", busca_lenta)
    monkeypatch.setattr(dl, "_baixar_capa_apple", baixar)
    monkeypatch.setattr(dl_mod, "PRAZO_CAPA_APPLE_S", 0.5)
    resultado = run(dl._capa_apple(album))
    assert resultado == (b"\xff\xd8capa-apple", dl_mod.COVER_SOURCE_APPLE)

    # Fora do teto (busca + transferência): cai p/ a do Tidal, uma vez só.
    dl2 = sc.downloader()
    monkeypatch.setattr(dl_mod, "PRAZO_CAPA_APPLE_S", 0.05)
    assert run(dl2._capa_apple(album)) is None
    assert dl2._apple_cache[album.id] is None


def test_aguardar_capa_antes_audio_avisa_e_libera_sem_rebaixar(tmp_path, monkeypatch, capsys):
    import tidal_dl.downloads.downloader as dl_mod

    sc = Scenario(tmp_path, tracks=1, og_cover=False)
    dl = sc.downloader()
    monkeypatch.setattr(dl_mod, "PRAZO_CAPA_APPLE_S", 0.05)

    async def cenario():
        async def capa_tardia():
            await asyncio.sleep(0.2)
            return b"capa", "Apple (HQ)"

        tarefa = asyncio.ensure_future(capa_tardia())
        await dl._aguardar_capa_antes_audio(tarefa, None)
        # A tarefa segue: a capa tardia chega p/ as tags, sem rebaixar.
        return await tarefa

    assert run(cenario()) == (b"capa", "Apple (HQ)")
    assert "Capa: demorou mais de 0.05s; seguindo sem esperar" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Diário de erros que aprende
# ---------------------------------------------------------------------------


def test_diario_aprende_pula_repetida_e_sucesso_limpa(tmp_path, monkeypatch):
    from tidal_dl.nucleo.diario import DiarioErros, chave_segura, sanitizar_motivo

    monkeypatch.delenv("TIDAL_DL_DIARIO_ERROS", raising=False)
    monkeypatch.delenv("ULTRA_DIARIO_ERROS", raising=False)
    caminho = str(tmp_path / "diario_erros.json")
    diario = DiarioErros(caminho=caminho, env="TIDAL_DL_DIARIO_ERROS")
    chave = chave_segura("123", "ISRC1", "Art", "Alb")
    assert chave and "ISRC1" not in chave

    # Primeira falha temporária: só reduz prazo, não pula.
    assert diario.registrar_falha(
        "capa_apple",
        "apple",
        chave,
        tipo="prazo",
        motivo="timeout https://assinada.exemplo/x?token=abc123",
        prazo_s=30.0,
        fallback="tidal",
    )
    decisao = diario.decisao("capa_apple", "apple", chave)
    assert decisao.acao == "reduzir_prazo" and decisao.prazo_sugerido_s == 15.0
    assert decisao.fallback_que_funcionou == "tidal"
    with open(caminho, encoding="utf-8") as fh:
        gravado = fh.read()
    assert "assinada" not in gravado and "abc123" not in gravado and "ISRC1" not in gravado

    # Repetida dentro do backoff: pula nomeando o motivo aprendido.
    diario.registrar_falha("capa_apple", "apple", chave, tipo="prazo", motivo="timeout de novo")
    decisao = diario.decisao("capa_apple", "apple", chave)
    assert decisao.pular and decisao.vezes == 2 and "timeout" in decisao.motivo

    # Ausência legítima não é falha; sucesso limpa a penalidade.
    assert not diario.registrar_falha("capa_apple", "apple", chave, tipo="ausencia", motivo="sem capa")
    assert diario.registrar_sucesso("capa_apple", "apple", chave)
    assert diario.decisao("capa_apple", "apple", chave).acao == "tentar"

    # Sanitização: URL/token/JWT nunca vão crus.
    limpo = sanitizar_motivo("erro https://x.y/z?k=1 token=segredo123")
    assert "https://" not in limpo and "segredo123" not in limpo


def test_diario_env_off_e_ordenar_fontes(tmp_path, monkeypatch):
    from tidal_dl.nucleo.diario import DiarioErros, chave_segura

    caminho = str(tmp_path / "diario_erros.json")
    diario = DiarioErros(caminho=caminho, env="TIDAL_DL_DIARIO_ERROS")
    chave = chave_segura("faixa-1")
    monkeypatch.delenv("TIDAL_DL_DIARIO_ERROS", raising=False)
    monkeypatch.delenv("ULTRA_DIARIO_ERROS", raising=False)
    for _ in range(2):
        diario.registrar_falha("letra", "lrclib", chave, tipo="rede", motivo="503")
    # Fonte penalizada vai p/ o fim, sem sumir (sem rebaixar a cascata).
    assert diario.ordenar_fontes("letra", ["lrclib", "musixmatch"], chave) == [
        "musixmatch",
        "lrclib",
    ]
    monkeypatch.setenv("TIDAL_DL_DIARIO_ERROS", "off")
    assert diario.decisao("letra", "lrclib", chave).acao == "tentar"
    assert not diario.registrar_falha("letra", "lrclib", chave, tipo="rede", motivo="503")
    # Pedido expresso: diário descartável é só de memória mesmo com a
    # variável do núcleo apontando p/ um arquivo.
    from tidal_dl.nucleo.diario import diario_sem_pulo

    monkeypatch.setenv("ULTRA_DIARIO_ERROS", caminho)
    assert diario_sem_pulo().caminho() is None


def test_wrapper_capa_forcar_nunca_pula_e_limpa_penalidade(tmp_path, monkeypatch):
    import tidal_dl.apple.cover as cover_mod
    from tidal_dl.nucleo.diario import DiarioErros, chave_segura

    monkeypatch.delenv("TIDAL_DL_DIARIO_ERROS", raising=False)
    monkeypatch.delenv("ULTRA_DIARIO_ERROS", raising=False)
    diario = DiarioErros(caminho=str(tmp_path / "diario_erros.json"), env="TIDAL_DL_DIARIO_ERROS")
    chave = chave_segura(None, None, "Art", "Alb", None)
    for _ in range(2):
        diario.registrar_falha("capa_apple", "apple", chave, tipo="prazo", motivo="timeout")
    assert diario.decisao("capa_apple", "apple", chave).pular

    recebidos = {}

    async def nucleo(*args, prazo_s=None, diario=None, fallback_capa="", **kwargs):
        recebidos["diario"] = diario
        return "https://apple/capa.jpg", "Apple/iTunes", None

    monkeypatch.setattr(cover_mod._nucleo, "get_apple_hq_cover", nucleo)
    url, _fonte, _motivo = run(
        cover_mod.get_apple_hq_cover(
            artist="Art", album="Alb", diario=diario, fallback_capa="capa-atual", forcar=True
        )
    )
    assert url
    # O núcleo recebeu diário descartável (nunca pula) e o sucesso
    # limpou a penalidade do diário de verdade.
    assert recebidos["diario"] is not diario
    assert diario.decisao("capa_apple", "apple", chave).acao == "tentar"


def test_wrapper_capa_nucleo_antigo_pula_repetida_sem_forcar(tmp_path, monkeypatch):
    import tidal_dl.apple.cover as cover_mod
    from tidal_dl.nucleo.diario import DiarioErros, chave_segura

    monkeypatch.delenv("TIDAL_DL_DIARIO_ERROS", raising=False)
    monkeypatch.delenv("ULTRA_DIARIO_ERROS", raising=False)
    diario = DiarioErros(caminho=str(tmp_path / "diario_erros.json"), env="TIDAL_DL_DIARIO_ERROS")
    chave = chave_segura(None, None, "Art", "Alb", None)
    for _ in range(2):
        diario.registrar_falha("capa_apple", "apple", chave, tipo="prazo", motivo="timeout", fallback="tidal")
    chamadas = []

    async def nucleo_antigo(*args, **kwargs):
        chamadas.append(1)
        return "https://apple/capa.jpg", "Apple/iTunes", None

    monkeypatch.setattr(cover_mod._nucleo, "get_apple_hq_cover", nucleo_antigo)
    url, _fonte, motivo = run(
        cover_mod.get_apple_hq_cover(artist="Art", album="Alb", diario=diario, fallback_capa="tidal")
    )
    assert url is None and not chamadas
    assert "pulada pelo diário de erros" in motivo and "fallback: tidal" in motivo
    url, _fonte, _motivo = run(
        cover_mod.get_apple_hq_cover(
            artist="Art", album="Alb", diario=diario, fallback_capa="tidal", forcar=True
        )
    )
    assert url and chamadas == [1]


def test_letras_opcoes_carregam_diario_do_programa():
    from tidal_dl.settings import TidalDLSettings

    from tidal_dl.letras.lyrics import opcoes_de_settings

    opcoes = opcoes_de_settings(TidalDLSettings())
    assert getattr(opcoes, "diario_erros", None) is not None
    assert getattr(opcoes, "diario_erros_env", "") == "TIDAL_DL_DIARIO_ERROS"


def test_download_registra_falha_sucesso_e_fallback_sem_pular(tmp_path, monkeypatch):
    from tidal_dl.downloads.downloader import TrackResult, _tipo_falha_download
    from tidal_dl.nucleo.diario import DiarioErros, chave_segura

    monkeypatch.delenv("TIDAL_DL_DIARIO_ERROS", raising=False)
    monkeypatch.delenv("ULTRA_DIARIO_ERROS", raising=False)
    sc = Scenario(tmp_path, tracks=1, og_cover=False)
    dl = sc.downloader()
    dl._diario = DiarioErros(caminho=str(tmp_path / "diario_erros.json"), env="TIDAL_DL_DIARIO_ERROS")
    chave = chave_segura(1, "I1", 10)

    falha = TrackResult(1, "Song1", error="rede caiu https://cdn.exemplo/x?sig=segredo")
    run(dl._diario_registrar_download(chave, falha))
    run(dl._diario_registrar_download(chave, falha))
    assert dl._diario.decisao("download", "tidal", chave).pular
    # Decisão consultada não pula o download (pedido expresso): só loga.
    run(dl._diario_decisao_download(chave))
    gravado = (tmp_path / "diario_erros.json").read_text(encoding="utf-8")
    assert "segredo" not in gravado and "cdn.exemplo" not in gravado

    # Ausência legítima não aprende; sucesso com fallback limpa e anota
    # o tier que funcionou.
    assert _tipo_falha_download("faixa indisponível na sua região/conta") is None
    sucesso = TrackResult(1, "Song1", success=True)
    sucesso.fallback_steps.append(("HI_RES_LOSSLESS", "LOSSLESS", "tier indisponível"))
    run(dl._diario_registrar_download(chave, sucesso))
    assert dl._diario.decisao("download", "tidal", chave).acao == "tentar"
    entradas = dl._diario.listar()
    assert any(e["fonte"] == "tidal-hi_res_lossless" and e["fallback"] == "lossless" for e in entradas)


# ---------------------------------------------------------------------------
# Limpezas async: escrita/varredura/JSON fora do laço, atômicos
# ---------------------------------------------------------------------------


def test_cover_sol_e_canvas_gravam_no_pool_de_escrita(tmp_path, monkeypatch):
    import tidal_dl.downloads.downloader as dl_mod

    sc = Scenario(tmp_path, tracks=1, og_cover=False, animated_cover=True)
    dl = sc.downloader()
    album = run(sc.api.get_album(10))
    fios = []
    gravar_real = dl_mod._gravar_bytes_atomico

    def gravar_registrando(*args):
        fios.append(threading.current_thread().name)
        return gravar_real(*args)

    monkeypatch.setattr(dl_mod, "_gravar_bytes_atomico", gravar_registrando)
    pasta = str(tmp_path / "album")
    assert run(dl._salvar_cover_sol(pasta, album, b"\xff\xd8capa", "Apple/iTunes"))
    assert run(dl._salvar_canvas(pasta, album))
    assert fios and all(nome.startswith("tidal-escrita") for nome in fios)
    assert (tmp_path / "album" / "cover.jpg").read_bytes() == b"\xff\xd8capa"
    assert (tmp_path / "album" / "canvas.mp4").read_bytes()[4:8] == b"ftyp"
    # Existente nunca é sobrescrito (nem variante de caixa).
    assert not run(dl._salvar_cover_sol(pasta, album, b"outra", "Apple/iTunes"))
    assert (tmp_path / "album" / "cover.jpg").read_bytes() == b"\xff\xd8capa"
    assert not list(tmp_path.rglob("*.tmp-*"))


def test_gravar_atomico_variante_caixa_e_falha_sem_parcial(tmp_path):
    from tidal_dl.downloads.downloader import _gravar_bytes_atomico, _limpar_temporarios

    pasta = tmp_path / "album"
    pasta.mkdir()
    (pasta / "Cover.JPG").write_bytes(b"do-dono")
    assert not _gravar_bytes_atomico(str(pasta), str(pasta / "cover.jpg"), b"nova", "cover.jpg")
    assert (pasta / "Cover.JPG").read_bytes() == b"do-dono"
    assert not (pasta / "cover.jpg").exists() or (pasta / "cover.jpg").read_bytes() == b"do-dono"

    # Limpeza de temporários só apaga o prefixo, recursivo.
    (pasta / "~tmp_1.part").write_bytes(b"x")
    sub = pasta / "CD 01"
    sub.mkdir()
    (sub / "~tmp_2.part").write_bytes(b"x")
    (sub / "musica.flac").write_bytes(b"x")
    _limpar_temporarios([str(pasta)], "~tmp_")
    assert not (pasta / "~tmp_1.part").exists()
    assert not (sub / "~tmp_2.part").exists()
    assert (sub / "musica.flac").exists()


def test_scan_json_fora_do_laco_e_atomico(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from tidal_dl.library_db import LibraryDB

    from tidal_dl import library_cmd as lc

    monkeypatch.setattr("ultra_core.biblioteca.scan._read_tags", lambda p, chaves=(): {})
    lib = LibraryDB(tmp_path / "l.db")
    pasta = tmp_path / "m" / "A - B"
    pasta.mkdir(parents=True)
    (pasta / "0.flac").write_bytes(b"x")
    fios = []
    gravar_real = lc._gravar_relatorio_json

    def gravar_registrando(caminho, report):
        fios.append(threading.current_thread().name)
        return gravar_real(caminho, report)

    monkeypatch.setattr(lc, "_gravar_relatorio_json", gravar_registrando)
    out = tmp_path / "r.json"
    args = SimpleNamespace(
        DIR=str(tmp_path / "m"),
        dry_run=False,
        no_sentinel=False,
        no_adopt=False,
        no_review=True,
        rescan=False,
        max_depth=4,
        fuzzy_threshold=0.85,
        json=str(out),
    )
    rc = run(lc.cmd_scan(args, directory="x", lib=lib))
    assert rc == 0
    assert fios and fios[0].startswith("tidal-scan")
    assert json.loads(out.read_text(encoding="utf-8"))
    assert not list(tmp_path.glob("*.tmp-*"))


# ---------------------------------------------------------------------------
# Espaçamentos: um antes/depois do painel, nada agarrado nem branco duplo
# ---------------------------------------------------------------------------


def test_saida_download_sem_branco_duplo_nem_painel_agarrado(tmp_path, capsys):
    sc = Scenario(tmp_path, tracks=2, og_cover=False)
    res = run(sc.downloader().download_album(10))
    out = capsys.readouterr().out
    assert res.ok
    assert "\n\n\n" not in out
    linhas = out.splitlines()
    for i, linha in enumerate(linhas):
        if linha.startswith("╭"):
            assert i == 0 or not linhas[i - 1].strip(), f"painel agarrado antes: {linha}"
        if linha.startswith("╰") and i + 1 < len(linhas):
            assert not linhas[i + 1].strip(), f"painel agarrado depois: {linha}"


def test_home_e_ajuda_sem_branco_duplo(capsys):
    from tidal_dl.commands import build_parser
    from tidal_dl.settings import TidalDLSettings

    from tidal_dl.ui.welcome import print_welcome

    parser = build_parser()
    from tidal_dl.auxiliares.utils import get_config_paths

    print_welcome(parser, get_config_paths(), TidalDLSettings())
    out = capsys.readouterr().out
    assert "\n\n\n" not in out
    linhas = out.splitlines()
    for i, linha in enumerate(linhas):
        if linha.startswith("╭"):
            assert i == 0 or not linhas[i - 1].strip()
        if linha.startswith("╰") and i + 1 < len(linhas):
            assert not linhas[i + 1].strip()


def test_painel_respiro_matriz_estreito_quiet_sequencia(capsys):
    """Um respiro antes/depois em tela estreita, quiet e painéis em sequência."""
    from tidal_dl import ui

    try:
        # Tela estreita (iPhone/a-Shell): cabeçalho + linha seguinte.
        ui.configure(quiet=False, verbose=False, color=False, largura=40)
        ui.header("ÁLBUM", [("Título", "Alb"), ("Qualidade do playback", "FLAC 24/96")])
        ui.ok("Capa salva   cover.jpg · Tidal")
        out = capsys.readouterr().out
        assert "\n\n\n" not in out
        linhas = out.splitlines()
        fim = next(i for i, linha in enumerate(linhas) if linha.startswith("╰"))
        assert not linhas[fim + 1].strip()
        assert "Capa salva" in linhas[fim + 2]

        # Painéis em sequência (inspect, lead=False): um respiro entre eles.
        ui.painel("UM").detail("a").emit(lead=False)
        ui.painel("DOIS").detail("b").emit(lead=False)
        out = capsys.readouterr().out
        assert "\n\n\n" not in out
        linhas = out.splitlines()
        fim = next(i for i, linha in enumerate(linhas) if linha.startswith("╰"))
        assert not linhas[fim + 1].strip()
        assert linhas[fim + 2].startswith("╭")

        # Quiet: painel comum cala inteiro, sem respiro órfão.
        ui.configure(quiet=True)
        ui.header("ÁLBUM", [("Título", "Alb")])
        ui.ok("Capa salva")
        assert capsys.readouterr().out == ""
    finally:
        ui.configure(quiet=False, verbose=False, color=None, largura=None)


def test_cancelamento_na_escrita_nao_deixa_parcial(tmp_path, monkeypatch):
    """Cancelar quem espera não mata a thread nem finge arquivo completo."""
    import tidal_dl.downloads.downloader as dl_mod

    sc = Scenario(tmp_path, tracks=1, og_cover=False)
    dl = sc.downloader()
    album = run(sc.api.get_album(10))
    comecou = threading.Event()
    liberar = threading.Event()
    gravar_real = dl_mod._gravar_bytes_atomico

    def gravar_lento(*args):
        comecou.set()
        liberar.wait(10)
        return gravar_real(*args)

    monkeypatch.setattr(dl_mod, "_gravar_bytes_atomico", gravar_lento)
    pasta = str(tmp_path / "album")

    async def cenario():
        tarefa = asyncio.create_task(
            dl._salvar_cover_sol(pasta, album, b"\xff\xd8capa-inteira", "Apple/iTunes")
        )
        await asyncio.to_thread(comecou.wait, 10)
        tarefa.cancel()
        try:
            await tarefa
        except asyncio.CancelledError:
            pass
        # No cancelamento, nenhum cover.jpg parcial fingindo completo.
        assert not (tmp_path / "album" / "cover.jpg").exists()
        liberar.set()
        # A thread termina a escrita atômica: arquivo inteiro ou nada.
        for _ in range(100):
            if (tmp_path / "album" / "cover.jpg").exists():
                break
            await asyncio.sleep(0.05)

    run(cenario())
    assert (tmp_path / "album" / "cover.jpg").read_bytes() == b"\xff\xd8capa-inteira"
    assert not list(tmp_path.rglob("*.tmp-*"))


def test_devin191_diario_nao_move_pasta_nem_quebra_symlink(tmp_path, monkeypatch):
    from tidal_dl.nucleo.diario import chave_segura

    monkeypatch.delenv("TIDAL_DL_DIARIO_ERROS", raising=False)
    monkeypatch.delenv("ULTRA_DIARIO_ERROS", raising=False)
    pasta = tmp_path / "Music"
    pasta.mkdir()
    (pasta / "faixa.flac").write_bytes(b"x")
    from tidal_dl.nucleo.diario import diario_tidal

    monkeypatch.setenv("TIDAL_DL_DIARIO_ERROS", str(pasta))
    diario = diario_tidal()
    chave = chave_segura("faixa-1")
    assert diario.decisao("download", "tidal", chave).acao == "tentar"
    diario.registrar_falha("download", "tidal", chave, tipo="rede", motivo="503")
    assert pasta.is_dir() and (pasta / "faixa.flac").exists()
    assert not (tmp_path / "Music.corrompido").exists()

    real = tmp_path / "real.json"
    link = tmp_path / "diario_erros.json"
    link.symlink_to(real)
    monkeypatch.setenv("TIDAL_DL_DIARIO_ERROS", str(link))
    diario = diario_tidal()
    assert diario.registrar_falha("download", "tidal", chave, tipo="rede", motivo="503")
    assert link.is_symlink() and json.loads(real.read_text(encoding="utf-8"))["entradas"]


def test_devin191_sem_hardlink_nao_sobrescreve_existente(tmp_path, monkeypatch):
    import os as _os

    import tidal_dl.downloads.downloader as dl_mod

    pasta = tmp_path / "album"
    pasta.mkdir()
    destino = pasta / "canvas.mp4"

    def link_sem_suporte(origem, alvo):
        # Personalizado aparece na corrida e o volume não tem hardlink.
        destino.write_bytes(b"do-dono")
        raise OSError(95, "Operation not supported")

    monkeypatch.setattr(_os, "link", link_sem_suporte)
    assert not dl_mod._gravar_bytes_atomico(str(pasta), str(destino), b"novo", "canvas.mp4")
    assert destino.read_bytes() == b"do-dono"
    assert not list(tmp_path.rglob("*.tmp-*"))


def test_devin191_segunda_busca_respeita_prazo_reduzido(tmp_path, monkeypatch):
    import tidal_dl.apple.cover as cover_mod
    from tidal_dl.nucleo.diario import DiarioErros, chave_segura

    monkeypatch.delenv("TIDAL_DL_DIARIO_ERROS", raising=False)
    monkeypatch.delenv("ULTRA_DIARIO_ERROS", raising=False)
    diario = DiarioErros(caminho=str(tmp_path / "diario_erros.json"), env="TIDAL_DL_DIARIO_ERROS")
    chave = chave_segura(None, None, "Art", "Alb", None)
    diario.registrar_falha("capa_apple", "apple", chave, tipo="prazo", motivo="timeout", prazo_s=30.0)
    recebidos = {}

    async def nucleo(*args, prazo_s=None, diario=None, fallback_capa="", **kwargs):
        recebidos["prazo_s"] = prazo_s
        return None, None, "sem candidata"

    monkeypatch.setattr(cover_mod._nucleo, "get_apple_hq_cover", nucleo)
    run(cover_mod.get_apple_hq_cover(artist="Art", album="Alb", diario=diario))
    assert recebidos["prazo_s"] == 15.0


def test_devin191_transferencia_capa_vencida_aprende(tmp_path, monkeypatch):
    import tidal_dl.downloads.downloader as dl_mod
    from tidal_dl.nucleo.diario import DiarioErros

    caminho = str(tmp_path / "diario_erros.json")
    monkeypatch.setenv("TIDAL_DL_DIARIO_ERROS", caminho)
    monkeypatch.delenv("ULTRA_DIARIO_ERROS", raising=False)
    monkeypatch.setattr(dl_mod, "PRAZO_CAPA_APPLE_S", 0.05)

    async def busca(**kwargs):
        return "https://apple/capa.jpg", "Apple/iTunes", None

    async def transferencia_lenta(url):
        await asyncio.sleep(30)

    sc = Scenario(tmp_path, tracks=1, og_cover=True)
    dl = sc.downloader()
    album = run(sc.api.get_album(10))
    monkeypatch.setattr(dl_mod, "get_apple_hq_cover", busca)
    monkeypatch.setattr(dl, "_baixar_capa_apple", transferencia_lenta)
    assert run(dl._capa_apple(album)) is None
    diario = DiarioErros(caminho=caminho, env="TIDAL_DL_DIARIO_ERROS")
    entradas = diario.listar()
    assert any(
        e["operacao"] == "capa_apple_transferencia" and e["fallback"] == "tidal" and e["tipo"] == "prazo"
        for e in entradas
    )


def test_devin191_scan_preserva_symlink_do_relatorio(tmp_path):
    from tidal_dl import library_cmd as lc

    real = tmp_path / "real.json"
    real.write_text("{}", encoding="utf-8")
    link = tmp_path / "relatorio.json"
    link.symlink_to(real)
    lc._gravar_relatorio_json(str(link), {"ok": True})
    assert link.is_symlink()
    assert json.loads(real.read_text(encoding="utf-8")) == {"ok": True}


def test_devin191_symlink_diario_instancia_compartilhada(tmp_path, monkeypatch):
    from tidal_dl.nucleo.diario import diario_tidal

    real = tmp_path / "real.json"
    link = tmp_path / "diario_erros.json"
    link.symlink_to(real)
    monkeypatch.setenv("TIDAL_DL_DIARIO_ERROS", str(link))
    monkeypatch.delenv("ULTRA_DIARIO_ERROS", raising=False)
    assert diario_tidal() is diario_tidal()


def test_devin191_cascata_404_nao_penaliza_fonte(tmp_path, monkeypatch):
    import tidal_dl.downloads.downloader as dl_mod
    from tidal_dl.nucleo.diario import DiarioErros

    caminho = str(tmp_path / "diario_erros.json")
    monkeypatch.setenv("TIDAL_DL_DIARIO_ERROS", caminho)
    monkeypatch.delenv("ULTRA_DIARIO_ERROS", raising=False)

    async def busca(**kwargs):
        return "https://apple/capa.jpg", "Apple/iTunes", None

    async def cascata_404(url):
        return None, "", ""

    sc = Scenario(tmp_path, tracks=1, og_cover=True)
    dl = sc.downloader()
    album = run(sc.api.get_album(10))
    monkeypatch.setattr(dl_mod, "get_apple_hq_cover", busca)
    monkeypatch.setattr(dl, "_baixar_capa_apple", cascata_404)
    assert run(dl._capa_apple(album)) is None
    diario = DiarioErros(caminho=caminho, env="TIDAL_DL_DIARIO_ERROS")
    assert diario.listar() == []


def test_devin191_cascata_503_aprende_como_rede(tmp_path, monkeypatch):
    import tidal_dl.downloads.downloader as dl_mod
    from tidal_dl.nucleo.diario import DiarioErros

    caminho = str(tmp_path / "diario_erros.json")
    monkeypatch.setenv("TIDAL_DL_DIARIO_ERROS", caminho)
    monkeypatch.delenv("ULTRA_DIARIO_ERROS", raising=False)

    async def busca(**kwargs):
        return "https://apple/capa.jpg", "Apple/iTunes", None

    async def cascata_503(url):
        return None, "rede", "CDN da Apple respondeu HTTP 503"

    sc = Scenario(tmp_path, tracks=1, og_cover=True)
    dl = sc.downloader()
    album = run(sc.api.get_album(10))
    monkeypatch.setattr(dl_mod, "get_apple_hq_cover", busca)
    monkeypatch.setattr(dl, "_baixar_capa_apple", cascata_503)
    assert run(dl._capa_apple(album)) is None
    diario = DiarioErros(caminho=caminho, env="TIDAL_DL_DIARIO_ERROS")
    assert any(e["operacao"] == "capa_apple_transferencia" and e["tipo"] == "rede" for e in diario.listar())


def test_devin191_head_falha_mas_get_entrega_capa():
    from tidal_dl.apple.cover import baixar_capa_apple_cascata_detalhada

    class Resp:
        status = 200
        status_code = 200
        headers = {"content-length": "4"}
        content = b"\xff\xd8ok"

        async def iter_chunks(self, tamanho):
            yield b"\xff\xd8ok"

    class Ctx:
        async def __aenter__(self):
            return Resp()

        async def __aexit__(self, *exc):
            return False

    class Http:
        async def head(self, url, timeout=30):
            raise ConnectionError("head caiu")

        def stream(self, url, timeout=30):
            return Ctx()

    dados, tipo, _motivo = run(
        baixar_capa_apple_cascata_detalhada(Http(), "https://apple/1000x1000bb.jpg", ["1000x1000bb"], 1024)
    )
    assert dados == b"\xff\xd8ok" and tipo == ""


def test_sondagens_de_capa_apple_respeitam_lote_limitado():
    from tidal_dl.apple.cover import baixar_capa_apple_cascata_detalhada

    class Resp:
        status_code = 404
        headers = {}

    class Http:
        ativos = 0
        max_ativos = 0

        async def head(self, url, timeout=30):
            self.ativos += 1
            self.max_ativos = max(self.max_ativos, self.ativos)
            await asyncio.sleep(0)
            self.ativos -= 1
            return Resp()

    http = Http()
    tamanhos = [f"{lado}x{lado}bb" for lado in range(1, 13)]
    resultado = run(
        baixar_capa_apple_cascata_detalhada(http, "https://apple/1000x1000bb.jpg", tamanhos, 1024)
    )

    assert resultado == (None, "", "")
    assert http.max_ativos <= 4


def test_completar_faixas_existentes_limita_tasks_aos_workers(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from scenario import Scenario

    scenario = Scenario(tmp_path, tracks=12)
    downloader = scenario.downloader()
    downloader._workers = 3
    monkeypatch.setattr(downloader, "track_basename", lambda track, _album, multi_disc: track.full_title)
    monkeypatch.setattr(downloader, "_pasta_faixa", lambda _pasta, _track, _multi: "/music")
    monkeypatch.setattr(
        downloader, "_existing", lambda _pasta, _base, track_id, *_a: f"/music/{track_id}.flac"
    )
    monkeypatch.setattr(downloader, "_faltas_existente", lambda _path, *_a: ["capa"])
    ativos = 0
    max_ativos = 0

    async def completar(_track, _album, _caminho, _faltas):
        nonlocal ativos, max_ativos
        ativos += 1
        max_ativos = max(max_ativos, ativos)
        await asyncio.sleep(0)
        ativos -= 1
        return ["capa"], []

    monkeypatch.setattr(downloader, "_completar_existente", completar)
    album = SimpleNamespace(number_of_volumes=1)
    tracks = [SimpleNamespace(id=n, full_title=f"Faixa {n}") for n in range(12)]

    linhas = run(downloader._completar_existentes_album(album, tracks, "/music"))

    assert len(linhas) == 12
    assert max_ativos == 3


def test_devin191_sucesso_busca_nao_apaga_falha_transferencia(tmp_path, monkeypatch):
    import tidal_dl.apple.cover as cover_mod
    from tidal_dl.nucleo.diario import DiarioErros, chave_segura

    monkeypatch.delenv("TIDAL_DL_DIARIO_ERROS", raising=False)
    monkeypatch.delenv("ULTRA_DIARIO_ERROS", raising=False)
    diario = DiarioErros(caminho=str(tmp_path / "diario_erros.json"), env="TIDAL_DL_DIARIO_ERROS")
    identidade = {"artist": "Art", "album": "Alb", "fallback_capa": "tidal"}
    for _ in range(3):
        run(
            cover_mod.registrar_diario_capa(
                diario, identidade, sucesso=False, motivo="HTTP 503", tipo="rede", transferencia=True
            )
        )
        # URL válida da busca seguinte não reinicia a contagem da CDN.
        run(cover_mod.registrar_diario_capa(diario, identidade, sucesso=True))
    chave = chave_segura(None, None, "Art", "Alb", None)
    decisao = diario.decisao(
        "capa_apple_fonte_transferencia", "apple", chave_segura("apple"), min_vezes_pular=3
    )
    assert decisao.pular and decisao.vezes == 3
    assert diario.decisao("capa_apple", "apple", chave).acao == "tentar"


def test_devin191_transferencia_respeita_prazo_reduzido_e_pulo(tmp_path, monkeypatch):
    from tidal_dl.apple.cover import prazo_transferencia_capa, registrar_diario_capa
    from tidal_dl.nucleo.diario import DiarioErros

    monkeypatch.delenv("TIDAL_DL_DIARIO_ERROS", raising=False)
    monkeypatch.delenv("ULTRA_DIARIO_ERROS", raising=False)
    diario = DiarioErros(caminho=str(tmp_path / "diario_erros.json"), env="TIDAL_DL_DIARIO_ERROS")
    identidade = {"artist": "Art", "album": "Alb", "fallback_capa": "tidal"}
    run(
        registrar_diario_capa(
            diario, identidade, sucesso=False, motivo="timeout", tipo="prazo", transferencia=True
        )
    )
    # Segunda transferência: espera reduzida (30 -> 15), sem pular.
    assert run(prazo_transferencia_capa(diario, identidade, 28.0)) == 15.0
    run(
        registrar_diario_capa(
            diario, identidade, sucesso=False, motivo="timeout", tipo="prazo", transferencia=True
        )
    )
    # Repetida no backoff: transferência pulada, fallback do fluxo entra.
    assert run(prazo_transferencia_capa(diario, identidade, 28.0)) == 0.0


def test_devin191_consulta_diario_consume_do_teto_total(tmp_path, monkeypatch):
    import tidal_dl.auxiliares.executores as executores
    from tidal_dl.apple.cover import prazo_transferencia_capa
    from tidal_dl.nucleo.diario import DiarioErros

    monkeypatch.delenv("TIDAL_DL_DIARIO_ERROS", raising=False)
    monkeypatch.delenv("ULTRA_DIARIO_ERROS", raising=False)
    diario = DiarioErros(caminho=str(tmp_path / "diario_erros.json"), env="TIDAL_DL_DIARIO_ERROS")
    rodar_real = executores.rodar

    async def rodar_lento(pool, funcao, *args):
        await asyncio.sleep(0.2)
        return await rodar_real(pool, funcao, *args)

    monkeypatch.setattr(executores, "rodar", rodar_lento)
    identidade = {"artist": "Art", "album": "Alb", "fallback_capa": "tidal"}
    prazo = run(prazo_transferencia_capa(diario, identidade, 0.25))
    assert 0 < prazo <= 0.06


def test_diario_local_sem_modulo_no_nucleo(tmp_path, monkeypatch):
    """Núcleo antigo (0.10.6, sem ultra_core.diario_erros): o shim local
    responde diario_compartilhado/diario_tidal sem NameError -- o tipo
    do núcleo só existe p/ o mypy, cast precisa ir como string."""
    import importlib
    import sys

    import tidal_dl.nucleo.diario as modulo

    monkeypatch.delenv("TIDAL_DL_DIARIO_ERROS", raising=False)
    monkeypatch.delenv("ULTRA_DIARIO_ERROS", raising=False)
    monkeypatch.setitem(sys.modules, "ultra_core.diario_erros", None)
    try:
        importlib.reload(modulo)
        assert modulo._NUCLEO_TEM_DIARIO is False
        diario = modulo.diario_compartilhado(str(tmp_path), env="TIDAL_DL_DIARIO_ERROS")
        assert diario is modulo.diario_compartilhado(str(tmp_path), env="TIDAL_DL_DIARIO_ERROS")
        assert diario.decisao("capa_apple", "apple", "chave").acao == "tentar"
        assert modulo.diario_sem_pulo().decisao("capa_apple", "apple", "chave").acao == "tentar"
        assert modulo.DecisaoDiario().acao == "tentar"
    finally:
        monkeypatch.delitem(sys.modules, "ultra_core.diario_erros", raising=False)
        importlib.reload(modulo)
