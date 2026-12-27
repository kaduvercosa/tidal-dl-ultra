"""Visual aprovado em vídeo: linha viva desde o início da etapa.

Sequencial: barra tqdm em linha própria e a viva da etapa logo
abaixo (``[|] Letra: Musixmatch · 6s de 15s``), sem postfix
cortado. Paralelo: viva agregada única no fim (etapa mais
antiga/travada, pronta acima e viva embaixo), spinner ASCII,
``sem resposta`` aos ~18 s, timeout ``trocando de provedor``,
quebra pela guia vertical sem cortar em 79/60/48/40/37 e
árvore final idêntica ao qobuz (Qualidade, sem ramo Capa).
Nunca o silêncio do ``[01/14] Baixando: Profondo`` travado sem
etapa/motivo, nunca o spam permanente da foto de 2026-12-27.
"""

from __future__ import annotations

from tidal_dl.auxiliares.demora import ConfigDemora, VigiaDemora, _largura_celulas, _quebrar_viva


class Relogio:
    def __init__(self) -> None:
        self.agora = 1000.0

    def __call__(self) -> float:
        return self.agora

    def avancar(self, segundos: float) -> None:
        self.agora += segundos


def _vigia(relogio: Relogio, saida: list[str], **kwargs) -> VigiaDemora:
    config = ConfigDemora(
        largura=kwargs.pop("largura", 79),
        tty=kwargs.pop("tty", True),
        cor=kwargs.pop("cor", False),
        unicode=kwargs.pop("unicode", True),
        escrever=saida.append,
        relogio=relogio,
        **kwargs,
    )
    return VigiaDemora(config)


def test_etapa_imediata_desde_zero_com_spinner_provedor_tempo():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    espera = vigia.iniciar("buscando letra", servico="Musixmatch", item="slide", imediata=True, teto=15)
    # Nasce com a etapa, sem índice/título duplicados.
    assert saida[-1] == "\r\033[K[|] Letra: Musixmatch · 0s de 15s"
    relogio.avancar(6)
    vigia.tick()
    assert saida[-1] == "\r\033[K[|] Letra: Musixmatch · 6s de 15s"
    relogio.avancar(0.5)
    vigia.tick()
    assert "[/] Letra:" in saida[-1]  # spinner ASCII gira 2x/s
    espera.concluir()
    assert saida[-1] == "\r\033[K"  # some ao terminar, sem permanente
    assert not any("[!]" in linha for linha in saida)


def test_capa_e_audio_imediatos_nomeados():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    capa = vigia.iniciar("buscando capa", servico="Apple", imediata=True)
    assert "[|] Capa: Apple · 0s" in saida[-1]
    capa.concluir()
    audio = vigia.iniciar("baixando áudio", servico="Tidal", imediata=True)
    assert "[|] Áudio: Tidal · 0s" in saida[-1]
    audio.concluir()


def test_sem_resposta_aos_18s_e_timeout_trocando_de_provedor():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    espera = vigia.iniciar("buscando capa", servico="Apple", imediata=True)
    relogio.avancar(17)
    vigia.tick()
    assert "sem resposta" not in saida[-1]
    relogio.avancar(1)
    vigia.tick()
    assert saida[-1].endswith("· sem resposta")
    espera.concluir()

    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    espera = vigia.iniciar("buscando letra", servico="Musixmatch", imediata=True, teto=15)
    relogio.avancar(15)
    espera.atualizar(servico="LRCLIB", teto=15)
    # Timeout nomeado fica visível mesmo com a próxima fonte andando.
    assert "Musixmatch · 15s de 15s · trocando de provedor" in saida[-1]
    relogio.avancar(4)
    vigia.tick()
    assert "Letra: LRCLIB · 4s de 15s" in saida[-1]
    espera.concluir()


def test_paralelo_uma_so_agregada_sem_mais_antiga():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    esperas = [
        vigia.iniciar("buscando letra", servico="Musixmatch", item=f"Faixa {i}", imediata=True, teto=15)
        for i in range(13)
    ]
    relogio.avancar(10)
    vigia.tick()
    assert saida[-1] == "\r\033[K[|] Letra: Musixmatch · 10s de 15s · 13 esperas"
    assert "mais antiga" not in "".join(saida) and "Faixa" not in saida[-1]
    for espera in esperas:
        espera.concluir()
    assert saida[-1] == "\r\033[K"
    assert not any("[!]" in linha or "Encerrada" in linha for linha in saida)


def test_fundo_e_vaga_nao_inflam_esperas_nem_roubam_tela():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    modo = vigia.iniciar("baixando", servico="Tidal", motivo="processando", fundo=True)
    vaga = vigia.iniciar("aguardando vaga", motivo="aguardando_vaga", fundo=True)
    letra = vigia.iniciar("buscando letra", servico="LRCLIB", imediata=True, teto=15)
    relogio.avancar(30)
    vigia.tick()
    assert "Letra: LRCLIB" in saida[-1] and "esperas" not in saida[-1]
    letra.concluir()
    modo.concluir()
    vaga.concluir()


def test_audio_fluindo_nao_esconde_letra_e_stall_nomeia():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    audio = vigia.iniciar("baixando áudio", servico="Tidal", imediata=True)
    audio.registrar_bytes()
    letra = vigia.iniciar("buscando letra", servico="Musixmatch", imediata=True, teto=15)
    relogio.avancar(3)
    audio.registrar_bytes()
    vigia.tick()
    assert "Letra: Musixmatch" in saida[-1]  # provedor da letra aparece
    letra.concluir()
    relogio.avancar(6)
    vigia.tick()
    assert "Áudio: Tidal" in saida[-1] and "sem dados há" in saida[-1]
    relogio.avancar(13)
    vigia.tick()
    assert saida[-1].endswith("· sem resposta")
    audio.concluir()


def test_quebra_pela_guia_larguras_sem_cortar():
    texto = "[|] Letra: Musixmatch · 6s de 15s · sem resposta · 13 esperas"
    for largura in (79, 60, 48, 40, 37):
        linhas = _quebrar_viva(texto, largura)
        assert all(_largura_celulas(linha) <= largura - 1 for linha in linhas), (largura, linhas)
        junto = " ".join(linha.replace("  │ ", "") for linha in linhas)
        for trecho in ("Letra:", "Musixmatch", "6s de 15s", "sem resposta", "13 esperas"):
            assert trecho in junto, (largura, linhas)
        if largura <= 48:
            assert len(linhas) > 1 and linhas[1].startswith("  │ ")


def test_quebra_cjk_combinante_emoji_sem_fantasma():
    # CJK 2 células, combinante/ZWJ 0, emoji VS16 conta 2.
    texto = "[|] Letra: 音楽音楽音楽 · cafe\u0301 · ⬇️ · 6s de 15s"
    linhas = _quebrar_viva(texto, 40)
    assert all(_largura_celulas(linha) <= 39 for linha in linhas), linhas
    junto = "".join(linhas).replace("  │ ", " ")
    assert "音楽音楽音楽" in junto and "6s de 15s" in junto
    # Substituição apaga todas as linhas físicas, sem resíduo.
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida, largura=40)
    espera = vigia.iniciar("buscando letra", servico="Musixmatch", imediata=True, teto=15)
    relogio.avancar(19)
    vigia.tick()
    assert "\r\n  │ " in saida[-1]  # desceu pela guia
    espera.concluir()
    assert saida[-1] == "\r\033[K\033[A\r\033[K"  # apaga as duas linhas


def test_repor_abaixo_da_permanente():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    espera = vigia.iniciar("buscando capa", servico="Apple", imediata=True)
    vigia.limpar_linha_viva()  # permanente da árvore entra aqui
    assert saida[-1] == "\r\033[K"
    vigia.repor_linha_viva()  # etapa continua: volta embaixo
    assert "[|] Capa: Apple" in saida[-1]
    espera.concluir()


def test_quiet_json_atalho_imediata_sem_texto():
    for kwargs in ({"quiet": True}, {"atalho": True}):
        relogio, saida = Relogio(), []
        vigia = _vigia(relogio, saida, **kwargs)
        espera = vigia.iniciar("buscando letra", servico="Musixmatch", imediata=True, teto=15)
        relogio.avancar(30)
        vigia.tick()
        espera.concluir()
        assert saida == [], kwargs
    relogio, saida, eventos = Relogio(), [], []
    vigia = _vigia(relogio, saida, json_modo=True, eventos=eventos.append)
    espera = vigia.iniciar("buscando letra", servico="Musixmatch", imediata=True, teto=15)
    relogio.avancar(10)
    vigia.tick()
    espera.concluir()
    assert saida == [] and eventos and eventos[0]["servico"] == "Musixmatch"


class _BarraFalsa:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.total = kwargs.get("total", 0)
        self.n = kwargs.get("initial", 0)
        self.postfix = None
        self.fechada = False
        self.refreshes = 0
        self.limpezas = 0

    def update(self, delta):
        self.n += delta

    def set_postfix_str(self, texto, refresh=True):
        self.postfix = texto

    def refresh(self):
        self.refreshes += 1

    def clear(self):
        self.limpezas += 1

    def close(self):
        self.fechada = True


def test_barra_sequencial_viva_abaixo_sem_postfix(capsys):
    from tidal_dl import progress

    criadas = []
    with progress.track_bar(
        100, " ⬇️", tqdm_cls=lambda **kw: criadas.append(_BarraFalsa(**kw)) or criadas[-1]
    ) as barra:
        assert criadas and criadas[0].refreshes >= 1  # nasce antes do byte
        barra.definir_etapa("[|] Letra: Musixmatch · 6s de 15s")
        barra.update(50)
        err = capsys.readouterr().err
        assert "\n[|] Letra: Musixmatch · 6s de 15s\033[1A" in err
        assert criadas[0].postfix is None  # nada no postfix cortável
        # Permanente suspende viva+barra e retoma embaixo.
        barra.suspender()
        barra.retomar()
        err = capsys.readouterr().err
        assert criadas[0].limpezas >= 1 and "Letra: Musixmatch" in err
    assert criadas[0].fechada


def test_arvore_40_qualidade_sem_ramo_capa(capsys):
    from tidal_dl import ui

    ui.configure(largura=40, color=False, quiet=False)
    try:
        token = ui.begin_track_view(parallel=True)
        ui.set_track_index("[01/14]")
        ui.progress("Baixando: Profondo Rosso — Um Título Bem Longo Demais")
        ui.anotar_ramo("Qualidade", "FLAC 24-bit/192 kHz")
        ui.finish_track_view("Profondo Rosso — Um Título Bem Longo", success=True)
        ui.end_track_view(token)
    finally:
        ui.configure(largura=80)
    saida = capsys.readouterr().out
    assert "192 kHz" in saida  # qualidade real não corta em 40 colunas
    assert "─ Capa" not in saida and "Capa" not in saida
    for linha in saida.splitlines():
        assert _largura_celulas(linha) <= 40, linha


def test_vigia_com_barra_desenha_abaixo_e_volta_ao_fechar():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida)
    etapas = []

    class Barra:
        def definir_etapa(self, texto):
            etapas.append(texto)

    espera = vigia.iniciar("buscando letra", servico="Musixmatch", imediata=True, teto=15)
    vigia.definir_barra(Barra())
    relogio.avancar(6)
    vigia.tick(forcar=True)
    assert etapas and "Letra: Musixmatch · 6s de 15s" in etapas[-1]
    vigia.definir_barra(None)  # fecha: bloco solto redesenha já
    assert "Letra: Musixmatch" in saida[-1]
    espera.concluir()


def test_timeout_direto_ascii_e_palavra_longa():
    relogio, saida = Relogio(), []
    vigia = _vigia(relogio, saida, unicode=False, largura=40)
    espera = vigia.iniciar("buscando letra", servico="Musixmatch", imediata=True, teto=15)
    espera.atualizar(timeout_provedor="Musixmatch")
    assert "trocando de provedor" in saida[-1]
    assert saida[-1].isascii()
    espera.concluir()
    linhas = _quebrar_viva("[|] Letra: ProvedorComNomeMuitoLongoSemEspaco · 6s", 37)
    assert all(_largura_celulas(linha) <= 36 for linha in linhas)
    assert "6s" in " ".join(linhas)
