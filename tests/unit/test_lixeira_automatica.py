"""Limpeza automática da lixeira do a-Shell/iOS (``.Trash``).

Matriz: no-op fora do iOS, candidatos/symlinks, retenção, teto com
graça de 1 hora, dry-run, throttle e bypass (espaço livre baixo e
força), erro por entrada, config (padrões/completar sem sobrescrever/
env), doctor humano e JSON, cleanup reportando/forçando sem mudar a
semântica, gatilho sem poluir quiet/json/atalho/progress_json e
fallback com o ultra-core publicado (0.10.6, sem ``ultra_core.lixeira``).
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from types import SimpleNamespace

import pytest

from tidal_dl.auxiliares import lixeira

AGORA = 1_800_000_000.0
DIA = 86400.0


def _casa(tmp_path):
    casa = tmp_path / "casa"
    (casa / "Documents" / ".Trash").mkdir(parents=True)
    return casa


def _entrada(casa, nome, *, idade_dias=10, tamanho=100, pasta=False):
    caminho = casa / "Documents" / ".Trash" / nome
    if pasta:
        caminho.mkdir()
        (caminho / "dentro.bin").write_bytes(b"x" * tamanho)
    else:
        caminho.write_bytes(b"x" * tamanho)
    quando = AGORA - idade_dias * DIA
    os.utime(caminho, (quando, quando))
    return caminho


def _limpar(casa, **kw):
    kw.setdefault("casa", str(casa))
    kw.setdefault("sistema", "ios")
    kw.setdefault("agora", AGORA)
    kw.setdefault("env", {})
    kw.setdefault("espaco_livre", 100 * 1024**3)
    return lixeira.limpar_lixeira_automatica(**kw)


# -- no-op fora do iOS -------------------------------------------------------


def test_fora_do_ios_e_noop(tmp_path):
    casa = _casa(tmp_path)
    velho = _entrada(casa, "velho.bin", idade_dias=90)
    resultado = _limpar(casa, sistema="linux")
    assert not resultado.executou
    assert resultado.motivo == "fora do iOS/a-Shell"
    assert velho.exists()


def test_inspecionar_nunca_apaga_nem_marca(tmp_path):
    casa = _casa(tmp_path)
    _entrada(casa, "velho.bin", idade_dias=90, tamanho=50)
    resultado = lixeira.inspecionar_lixeira(casa=str(casa), sistema="ios", env={})
    assert resultado.itens_restantes == 1
    assert resultado.bytes_restantes == 50
    assert not (casa / "Documents" / ".ultra-dl" / ".trash-auto-clean").exists()


# -- candidatos e symlinks ----------------------------------------------------


def test_lixeira_symlink_e_recusada(tmp_path):
    casa = tmp_path / "casa"
    (casa / "Documents").mkdir(parents=True)
    alvo = tmp_path / "alvo"
    alvo.mkdir()
    (alvo / "intocado.bin").write_bytes(b"x" * 10)
    os.utime(alvo / "intocado.bin", (AGORA - 90 * DIA,) * 2)
    (casa / "Documents" / ".Trash").symlink_to(alvo, target_is_directory=True)
    resultado = _limpar(casa)
    assert resultado.pastas == []
    assert (alvo / "intocado.bin").exists()


def test_symlink_interno_apaga_so_o_link(tmp_path):
    casa = _casa(tmp_path)
    alvo = tmp_path / "fora.bin"
    alvo.write_bytes(b"y" * 5000)
    link = casa / "Documents" / ".Trash" / "link.bin"
    link.symlink_to(alvo)
    try:
        os.utime(link, (AGORA - 90 * DIA,) * 2, follow_symlinks=False)
    except (NotImplementedError, OSError):
        pass  # Windows não ajusta mtime de symlink; o relógio avança
    info = link.lstat()
    resultado = _limpar(casa, agora=max(AGORA, info.st_mtime + 90 * DIA, info.st_ctime + 90 * DIA))
    assert resultado.itens_removidos == 1
    assert not link.exists() and not link.is_symlink()
    assert alvo.exists() and alvo.stat().st_size == 5000
    # Tamanho do link, nunca o do alvo.
    assert resultado.bytes_liberados < 5000


def test_pasta_interna_e_unidade_e_trash_fica(tmp_path):
    casa = _casa(tmp_path)
    pasta = _entrada(casa, "album", idade_dias=90, tamanho=300, pasta=True)
    resultado = _limpar(casa)
    assert resultado.itens_removidos == 1
    assert resultado.bytes_liberados == 300
    assert not pasta.exists()
    assert (casa / "Documents" / ".Trash").is_dir()


def test_dois_candidatos_deduplicados(tmp_path):
    casa = _casa(tmp_path)
    (casa / ".Trash").mkdir()
    _entrada(casa, "a.bin", idade_dias=90)
    outro = casa / ".Trash" / "b.bin"
    outro.write_bytes(b"x" * 10)
    os.utime(outro, (AGORA - 90 * DIA,) * 2)
    resultado = _limpar(casa)
    assert len(resultado.pastas) == 2
    assert resultado.itens_removidos == 2


# -- retenção e teto ----------------------------------------------------------


def test_retencao_apaga_so_o_mais_velho(tmp_path):
    casa = _casa(tmp_path)
    velho = _entrada(casa, "velho.bin", idade_dias=8)
    novo = _entrada(casa, "novo.bin", idade_dias=6)
    resultado = _limpar(casa, retention_days=7)
    assert resultado.itens_removidos == 1
    assert not velho.exists() and novo.exists()


def test_teto_apaga_mais_antigas_ate_caber(tmp_path):
    casa = _casa(tmp_path)
    mb = 1024**2
    antiga = _entrada(casa, "antiga.bin", idade_dias=3, tamanho=mb)
    media = _entrada(casa, "media.bin", idade_dias=2, tamanho=mb)
    recente = _entrada(casa, "recente.bin", idade_dias=1, tamanho=mb)
    resultado = _limpar(casa, retention_days=365, max_size_mb=1)
    assert not antiga.exists() and not media.exists() and recente.exists()
    assert resultado.bytes_restantes <= mb


def test_teto_respeita_graca_de_uma_hora(tmp_path):
    casa = _casa(tmp_path)
    mb = 1024**2
    _entrada(casa, "velha.bin", idade_dias=3, tamanho=mb)
    recem = casa / "Documents" / ".Trash" / "recem.bin"
    recem.write_bytes(b"x" * mb)
    os.utime(recem, (AGORA - 1800,) * 2)  # 30 min: graça protege
    resultado = _limpar(casa, retention_days=365, max_size_mb=1)
    assert recem.exists()
    assert resultado.itens_removidos == 1


def test_teto_zero_sem_teto(tmp_path):
    casa = _casa(tmp_path)
    _entrada(casa, "grande.bin", idade_dias=3, tamanho=2 * 1024**2)
    resultado = _limpar(casa, retention_days=365, max_size_mb=0)
    assert resultado.itens_removidos == 0


# -- dry-run, desligada, env --------------------------------------------------


def test_dry_run_nao_apaga_nem_marca(tmp_path):
    casa = _casa(tmp_path)
    velho = _entrada(casa, "velho.bin", idade_dias=90, tamanho=42)
    resultado = _limpar(casa, dry_run=True)
    assert resultado.simulado and resultado.itens_removidos == 1
    assert resultado.bytes_liberados == 42
    assert velho.exists()
    assert not (casa / "Documents" / ".ultra-dl" / ".trash-auto-clean").exists()
    assert lixeira.linha_liberou(resultado) == ""


def test_desligada_nao_apaga_mas_reporta(tmp_path):
    casa = _casa(tmp_path)
    velho = _entrada(casa, "velho.bin", idade_dias=90, tamanho=42)
    resultado = _limpar(casa, habilitado=False, forcar=True)
    assert not resultado.executou
    assert velho.exists()
    assert resultado.bytes_restantes == 42


def test_env_sobrescreve_config(tmp_path):
    casa = _casa(tmp_path)
    velho = _entrada(casa, "velho.bin", idade_dias=90)
    resultado = _limpar(casa, habilitado=True, env={"ULTRA_TRASH_AUTO_CLEAN": "0"})
    assert not resultado.executou and velho.exists()
    resultado = _limpar(casa, habilitado=False, env={"ULTRA_TRASH_AUTO_CLEAN": "1"})
    assert resultado.executou and not velho.exists()


# -- throttle e bypass --------------------------------------------------------


def _marcar(casa, quando):
    marcador = casa / "Documents" / ".ultra-dl" / ".trash-auto-clean"
    marcador.parent.mkdir(parents=True, exist_ok=True)
    marcador.write_text("", encoding="utf-8")
    os.utime(marcador, (quando, quando))
    return marcador


def test_throttle_24h_e_forca(tmp_path):
    casa = _casa(tmp_path)
    velho = _entrada(casa, "velho.bin", idade_dias=90)
    _marcar(casa, AGORA - 3600)
    resultado = _limpar(casa)
    assert not resultado.executou and velho.exists()
    assert resultado.motivo == "já varrida nas últimas 24h"
    resultado = _limpar(casa, forcar=True)
    assert resultado.executou and not velho.exists()


def test_throttle_bypass_espaco_livre_baixo(tmp_path):
    casa = _casa(tmp_path)
    velho = _entrada(casa, "velho.bin", idade_dias=90)
    _marcar(casa, AGORA - 3600)
    resultado = _limpar(casa, espaco_livre=1024**3)  # < 2 GiB
    assert resultado.executou and not velho.exists()


def test_marcador_gravado_apos_varredura(tmp_path):
    casa = _casa(tmp_path)
    _entrada(casa, "velho.bin", idade_dias=90)
    _limpar(casa)
    marcador = casa / "Documents" / ".ultra-dl" / ".trash-auto-clean"
    assert marcador.is_file()
    assert abs(marcador.stat().st_mtime - AGORA) < 2


# -- erro por entrada ---------------------------------------------------------


def test_erro_por_entrada_nao_derruba(tmp_path, monkeypatch):
    casa = _casa(tmp_path)
    ruim = _entrada(casa, "ruim.bin", idade_dias=90)
    bom = _entrada(casa, "bom.bin", idade_dias=90)
    original = lixeira._apagar

    def falhar(entrada):
        if entrada.caminho.endswith("ruim.bin"):
            raise OSError("sem permissão")
        return original(entrada)

    monkeypatch.setattr(lixeira, "_apagar", falhar)
    resultado = _limpar(casa)
    assert resultado.itens_removidos == 1
    assert len(resultado.erros) == 1
    assert ruim.exists() and not bom.exists()


# -- config -------------------------------------------------------------------


def test_config_padroes_e_leitura(tmp_path):
    from tidal_dl.configuracao.settings import TidalDLSettings

    padrao = TidalDLSettings()
    assert (padrao.trash_auto_clean, padrao.trash_retention_days, padrao.trash_max_size_mb) == (
        True,
        7,
        1024,
    )
    cfg = tmp_path / "config.ini"
    cfg.write_text(
        "[tidal]\ntrash_auto_clean = false\ntrash_retention_days = 30\ntrash_max_size_mb = 0\n",
        encoding="utf-8",
    )
    lido = TidalDLSettings.from_config(str(cfg))
    assert (lido.trash_auto_clean, lido.trash_retention_days, lido.trash_max_size_mb) == (False, 30, 0)


def test_config_completar_so_acrescenta_faltante(tmp_path):
    from ultra_core.configuracao import completar

    from tidal_dl.configuracao.settings import CHAVES_EXTRAS, SECTION

    cfg = tmp_path / "config.ini"
    cfg.write_text("[tidal]\ntrash_auto_clean = false\n", encoding="utf-8")
    completar(str(cfg), SECTION, extras=CHAVES_EXTRAS)
    texto = cfg.read_text(encoding="utf-8")
    assert "trash_auto_clean = false" in texto  # nunca sobrescreve
    assert "trash_retention_days = 7" in texto
    assert "trash_max_size_mb = 1024" in texto


def test_config_valor_invalido_e_erro_claro(tmp_path):
    from tidal_dl.configuracao.settings import TidalDLSettings
    from tidal_dl.nucleo.exceptions import ConfigError

    cfg = tmp_path / "config.ini"
    cfg.write_text("[tidal]\ntrash_retention_days = 999\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        TidalDLSettings.from_config(str(cfg))


# -- fallback do núcleo publicado ---------------------------------------------


def test_fallback_nucleo_publicado_sem_lixeira():
    # Pin >=0.10.6,<0.11: o publicado ainda não traz ultra_core.lixeira;
    # quando trouxer, o motor dele é aceito com o contrato completo.
    motor = lixeira.motor_do_nucleo()
    if motor is None:
        assert callable(lixeira.limpar_lixeira_automatica)
    else:
        assert callable(motor.limpar_lixeira_automatica)


# -- linha humana -------------------------------------------------------------


def test_linha_liberou_so_com_bytes():
    vazio = lixeira.ResultadoLimpezaLixeira(executou=True)
    assert lixeira.linha_liberou(vazio) == ""
    cheio = lixeira.ResultadoLimpezaLixeira(executou=True, itens_removidos=3, bytes_liberados=13 * 1024**3)
    assert lixeira.linha_liberou(cheio) == "Lixeira: liberou 13 GiB (3 item(ns) da lixeira do iOS)"


# -- doctor humano/json -------------------------------------------------------


def _settings(**kw):
    base = {"trash_auto_clean": True, "trash_retention_days": 7, "trash_max_size_mb": 1024}
    base.update(kw)
    return SimpleNamespace(**base)


def test_doctor_item_lixeira_e_json(tmp_path):
    from tidal_dl.auxiliares import doctor

    casa = _casa(tmp_path)
    _entrada(casa, "velho.bin", idade_dias=90, tamanho=2048)
    resultado = _limpar(casa)
    checks = doctor.check_lixeira(resultado, _settings())
    assert checks[0].name == "Lixeira"
    assert "automática ligada" in checks[0].detail
    assert "retenção 7 dia(s)" in checks[0].detail
    assert "liberou 2 KiB" in checks[0].detail
    dados = doctor.trash_json(resultado, _settings())
    assert dados["bytes_liberados"] == 2048
    assert dados["trash_auto_clean"] is True
    assert dados["trash_retention_days"] == 7
    json.dumps(dados)  # serializável


def test_doctor_fora_do_ios_pass_informativo():
    from tidal_dl.auxiliares import doctor

    checks = doctor.check_lixeira(lixeira.ResultadoLimpezaLixeira(motivo="fora do iOS/a-Shell"))
    assert checks[0].level == doctor.PASS
    assert "só no iOS" in checks[0].detail


# -- cleanup reporta/força sem mudar semântica --------------------------------


def _cleanup(tmp_path, casa, monkeypatch, **flags):
    from tidal_dl.biblioteca.library_cleanup import cmd_cleanup

    monkeypatch.setattr(
        lixeira,
        "executar_async",
        lambda settings, **kw: _executar_fake(casa, settings, kw),
    )
    args = SimpleNamespace(apagar=False, idade=None, force=False)
    for nome, valor in flags.items():
        setattr(args, nome, valor)
    biblioteca = tmp_path / "biblioteca"
    biblioteca.mkdir(exist_ok=True)
    return asyncio.run(cmd_cleanup(args, directory=str(biblioteca), settings=_settings()))


async def _executar_fake(casa, settings, kw):
    return lixeira.executar(
        settings,
        casa=str(casa),
        sistema="ios",
        agora=AGORA,
        env={},
        espaco_livre=100 * 1024**3,
        **kw,
    )


def test_cleanup_simulacao_reporta_sem_apagar(tmp_path, monkeypatch, capsys):
    casa = _casa(tmp_path)
    velho = _entrada(casa, "velho.bin", idade_dias=90, tamanho=2048)
    assert _cleanup(tmp_path, casa, monkeypatch) == 0
    saida = capsys.readouterr().out
    assert "Lixeira" in saida and "liberaria 2 KiB" in saida
    assert velho.exists()


def test_cleanup_force_sozinho_nunca_apaga(tmp_path, monkeypatch, capsys):
    casa = _casa(tmp_path)
    velho = _entrada(casa, "velho.bin", idade_dias=90, tamanho=2048)
    _marcar(casa, AGORA - 3600)  # throttle ativo: --force só destrava a simulação
    assert _cleanup(tmp_path, casa, monkeypatch, force=True) == 0
    assert velho.exists()
    assert "liberaria" in capsys.readouterr().out


def test_cleanup_apagar_forca_lixeira(tmp_path, monkeypatch, capsys):
    casa = _casa(tmp_path)
    velho = _entrada(casa, "velho.bin", idade_dias=90, tamanho=2048)
    _marcar(casa, AGORA - 3600)
    assert _cleanup(tmp_path, casa, monkeypatch, apagar=True) == 0
    assert not velho.exists()
    assert "liberou 2 KiB" in capsys.readouterr().out


# -- gatilho sem poluir superfícies silenciosas -------------------------------


def test_gatilho_silencioso_nao_emite_linha(tmp_path, monkeypatch, capsys):
    from tidal_dl import cli

    casa = _casa(tmp_path)
    _entrada(casa, "velho.bin", idade_dias=90, tamanho=2048)
    chamadas = []

    async def fake(settings, **kw):
        chamadas.append(kw)
        return lixeira.ResultadoLimpezaLixeira(executou=True, itens_removidos=1, bytes_liberados=2048)

    monkeypatch.setattr(lixeira, "executar_async", fake)
    for flags in (
        {"quiet": True},
        {"json": True},
        {"atalho": True},
        {"atalho_json": True},
        {"progress_json": True},
    ):
        args = SimpleNamespace(dry_run=False, **flags)
        asyncio.run(cli._gatilho_lixeira(args, _settings()))
        assert chamadas[-1]["mostrar_linha"] is False
    # progress_json vindo do config também cala.
    args = SimpleNamespace(dry_run=False)
    asyncio.run(cli._gatilho_lixeira(args, _settings(progress_json=True)))
    assert chamadas[-1]["mostrar_linha"] is False
    # dry-run do gatilho nunca apaga.
    args = SimpleNamespace(dry_run=True)
    asyncio.run(cli._gatilho_lixeira(args, _settings()))
    assert chamadas[-1]["dry_run"] is True
    assert capsys.readouterr().out == ""


def test_executar_mostra_linha_com_respiro(tmp_path, capsys):
    casa = _casa(tmp_path)
    _entrada(casa, "velho.bin", idade_dias=90, tamanho=2048)
    resultado = lixeira.executar(
        _settings(),
        casa=str(casa),
        sistema="ios",
        agora=AGORA,
        env={},
        espaco_livre=100 * 1024**3,
    )
    assert resultado.bytes_liberados == 2048
    saida = capsys.readouterr().out
    assert "Lixeira: liberou 2 KiB" in saida


def test_executar_silencioso_limpa_sem_linha(tmp_path, capsys):
    casa = _casa(tmp_path)
    velho = _entrada(casa, "velho.bin", idade_dias=90, tamanho=2048)
    lixeira.executar(
        _settings(),
        mostrar_linha=False,
        casa=str(casa),
        sistema="ios",
        agora=AGORA,
        env={},
        espaco_livre=100 * 1024**3,
    )
    assert not velho.exists()
    assert "Lixeira" not in capsys.readouterr().out


def test_mtime_real_recente_fica(tmp_path):
    casa = _casa(tmp_path)
    recente = casa / "Documents" / ".Trash" / "recente.bin"
    recente.write_bytes(b"x" * 10)
    resultado = lixeira.limpar_lixeira_automatica(
        casa=str(casa), sistema="ios", env={}, agora=time.time(), espaco_livre=100 * 1024**3
    )
    assert resultado.itens_removidos == 0 and recente.exists()


def test_assistente_pergunta_lixeira_padrao_sim(monkeypatch, capsys):
    import builtins

    from tidal_dl.auxiliares import assistente
    from tidal_dl.configuracao.settings import TidalDLSettings

    st = TidalDLSettings()
    fila = iter(["", "", "", "", "", "", "", "", ""])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(fila))
    assistente._etapa_preferencias(st)
    assert "Limpar a lixeira do iOS automaticamente" in capsys.readouterr().out
    assert st.trash_auto_clean is True
    fila = iter(["", "", "", "", "", "", "n", "", ""])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(fila))
    assistente._etapa_preferencias(st)
    assert st.trash_auto_clean is False


def test_arquivo_antigo_recem_jogado_na_lixeira_tem_graca(tmp_path):
    # Mover p/ a lixeira preserva o mtime antigo e atualiza o ctime:
    # retenção vencida pelo mtime não apaga na primeira hora (devin).
    casa = _casa(tmp_path)
    caminho = casa / "Documents" / ".Trash" / "antigo.bin"
    caminho.write_bytes(b"x" * 10)
    velho = time.time() - 90 * DIA
    os.utime(caminho, (velho, velho))  # mtime velho, ctime = agora
    resultado = lixeira.limpar_lixeira_automatica(
        casa=str(casa),
        sistema="ios",
        env={},
        agora=time.time(),
        espaco_livre=100 * 1024**3,
        retention_days=7,
        max_size_mb=0,
    )
    assert resultado.itens_removidos == 0 and caminho.exists()


def test_documents_symlink_recusa_lixeira_do_destino(tmp_path):
    casa = tmp_path / "casa"
    casa.mkdir()
    destino = tmp_path / "compartilhada"
    (destino / ".Trash").mkdir(parents=True)
    intocado = destino / ".Trash" / "intocado.bin"
    intocado.write_bytes(b"x" * 10)
    os.utime(intocado, (AGORA - 90 * DIA,) * 2)
    (casa / "Documents").symlink_to(destino, target_is_directory=True)
    resultado = _limpar(casa)
    assert resultado.pastas == []
    assert intocado.exists()


def test_cleanup_sem_pasta_ainda_forca_lixeira(tmp_path, monkeypatch, capsys):
    from tidal_dl.biblioteca.library_cleanup import cmd_cleanup

    casa = _casa(tmp_path)
    velho = _entrada(casa, "velho.bin", idade_dias=90, tamanho=2048)
    monkeypatch.setattr(
        lixeira,
        "executar_async",
        lambda settings, **kw: _executar_fake(casa, settings, kw),
    )
    args = SimpleNamespace(apagar=True, idade=None, force=False)
    rc = asyncio.run(cmd_cleanup(args, directory=str(tmp_path / "sumiu"), settings=_settings()))
    assert rc == 1  # pasta inexistente continua erro
    assert not velho.exists()  # mas a lixeira foi forçada
    assert "Lixeira:" in capsys.readouterr().out
