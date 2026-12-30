"""Desempenho nos outros modos: equivalência, crash e complexidade.

Cada teste prova o contrato que a otimização não pode quebrar:
sessão de leitura igual ao núcleo, progresso/diário sobrevivendo a
crash (linha rasgada), lote sem reler por item e caches com
invalidação por assinatura.
"""

import asyncio
import json
import os
import struct
import threading
from concurrent.futures import ThreadPoolExecutor

from mutagen import id3


def _flac(caminho):
    info = (
        struct.pack(">HH", 4096, 4096)
        + (0).to_bytes(3, "big")
        + (0).to_bytes(3, "big")
        + ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
        + bytes(16)
    )
    caminho.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info)
    return str(caminho)


def _box(tipo, payload):
    return struct.pack(">I", 8 + len(payload)) + tipo + payload


def _m4a(caminho):
    caminho.write_bytes(_box(b"ftyp", b"M4A \x00\x00\x00\x00M4A mp42") + _box(b"moov", b""))
    return str(caminho)


# --- sessão de leitura = núcleo -------------------------------------------


def test_sessao_equivale_ao_nucleo_nos_tres_formatos(tmp_path):
    from ultra_core.qualidade import sondar_qualidade
    from ultra_core.tags import gravar_tags, ler_capa, ler_tags

    from tidal_dl.tags.metadata import vocabulario_tidal
    from tidal_dl.tags.sessao import abrir_audio

    tags = {
        "TITLE": "Faixa",
        "ARTIST": "Artista",
        "ALBUM": "Álbum",
        "ISRC": "US1234567890",
        "TIDALTRACKID": "42",
        "COMMENT": "nota do usuário",
        "TRACKNUMBER": "3",
        "DISCNUMBER": "1",
    }
    for nome, criador in (
        ("a.flac", _flac),
        ("a.m4a", _m4a),
    ):
        caminho = criador(tmp_path / nome)
        gravar_tags(caminho, dict(tags), vocabulario=vocabulario_tidal())
        aberto = abrir_audio(caminho)
        assert aberto.tags == ler_tags(caminho, vocabulario_tidal())
        assert aberto.capa == ler_capa(caminho)
        assert aberto.qualidade == sondar_qualidade(caminho)

    caminho = str(tmp_path / "a.mp3")
    id3.ID3().save(caminho)
    gravar_tags(caminho, dict(tags), vocabulario=vocabulario_tidal())
    aberto = abrir_audio(caminho)
    assert aberto.tags == ler_tags(caminho, vocabulario_tidal())
    assert aberto.capa == ler_capa(caminho)


# --- progresso append-only: crash e compatibilidade ------------------------


def test_progresso_replay_apos_crash_com_linha_rasgada(tmp_path):
    from tidal_dl.tags.retro_journal import ProgressoRetro

    raiz = tmp_path / "musica"
    raiz.mkdir()
    arquivo = raiz / "a.flac"
    arquivo.write_bytes(b"x")
    progresso = ProgressoRetro.open(str(tmp_path), "tags", str(raiz))
    progresso.start(keep_done=False)
    progresso.record(str(arquivo), "ok")
    # Crash: sem finish(); e a última linha do diário rasga no meio.
    diario = progresso._diario_path
    with open(diario, "a", encoding="utf-8") as fh:
        fh.write('{"path": "rasgado')
    progresso._fechar_diario()

    retomado = ProgressoRetro.open(str(tmp_path), "tags", str(raiz))
    retomado.enable_skip()
    pendentes, pulados = retomado.filter_pending([str(arquivo)])
    assert pendentes == [] and pulados == 1  # resume preservado
    retomado.finish()
    assert not os.path.exists(diario)  # compactou
    # Snapshot antigo (sem diário) continua legível.
    de_novo = ProgressoRetro.open(str(tmp_path), "tags", str(raiz))
    de_novo.enable_skip()
    assert de_novo.filter_pending([str(arquivo)]) == ([], 1)


# --- fila em lote ------------------------------------------------------------


def test_fila_adicionar_varios_uma_varredura(tmp_path, monkeypatch):
    from tidal_dl.auxiliares.fila import Fila

    fila = Fila(str(tmp_path / "fila"))
    links = [f"https://tidal.com/album/{i}" for i in range(30)]
    listdirs = {"n": 0}
    original = os.listdir

    def contando(path="."):
        listdirs["n"] += 1
        return original(path)

    monkeypatch.setattr(os, "listdir", contando)
    adicoes = fila.adicionar_varios(links + [links[0]])
    assert [a.resultado for a in adicoes[:30]] == ["novo"] * 30
    assert adicoes[-1].resultado == "repetido" and adicoes[-1].posicao == 1
    assert listdirs["n"] <= 4  # não é uma varredura por link
    # Reivindicar não lê todos os pendentes: só o candidato da vez.
    item = fila.reivindicar()
    assert item is not None and item.link == links[0]


def test_fila_nomes_em_lote_uma_gravacao(tmp_path, monkeypatch):
    from tidal_dl.auxiliares.fila import Fila

    fila = Fila(str(tmp_path / "fila"))
    # Chave com programa (a migração da fila antiga do Tidal prefixa
    # `tidal:`; chave legada sem programa no cache compartilhado é do
    # Qobuz, como no ultra-core/qobuz-dl).
    fila.guardar_nomes({f"tidal:album:{i}": f"Disco {i}" for i in range(20)})
    assert fila.nome_do_link("https://tidal.com/album/7", rede=False) == "Disco 7"
    # Outra instância enxerga (cache invalidado por assinatura).
    outra = Fila(str(tmp_path / "fila"))
    assert outra.nome_do_link("https://tidal.com/album/7", rede=False) == "Disco 7"


# --- índice MP4 em memória ---------------------------------------------------


def test_indice_mp4_flush_em_lote_e_fim(tmp_path):
    from tidal_dl.configuracao.settings import TidalDLSettings
    from tidal_dl.downloads.downloader import Downloader

    settings = TidalDLSettings()
    settings.directory = str(tmp_path)
    dl = Downloader(api=__import__("types").SimpleNamespace(http=None), settings=settings)
    pasta = tmp_path / "album"
    pasta.mkdir()

    async def cenario():
        for i in range(3):
            await dl._registrar_faixa_pasta(str(pasta), 100 + i, str(pasta / f"{i}.mp4"))
        # Em memória já vale; no disco ainda não (flush em lote/fim).
        assert dl._indice_memoria(str(pasta))["100"] == "0.mp4"
        assert not (pasta / ".tidal-faixas.json").exists()
        await dl._descarregar_indice()
        dados = json.loads((pasta / ".tidal-faixas.json").read_text(encoding="utf-8"))
        assert dados == {"100": "0.mp4", "101": "1.mp4", "102": "2.mp4"}

    asyncio.run(cenario())


def test_leitura_mp4_antiga_nao_apaga_registro_concorrente(tmp_path, monkeypatch):
    from tidal_dl.configuracao.settings import TidalDLSettings
    from tidal_dl.downloads.downloader import Downloader

    settings = TidalDLSettings()
    settings.directory = str(tmp_path)
    dl = Downloader(api=__import__("types").SimpleNamespace(http=None), settings=settings)
    pasta = tmp_path / "album"
    pasta.mkdir()
    (pasta / ".tidal-faixas.json").write_text(json.dumps({"anterior": "antiga.mp4"}), encoding="utf-8")

    carregado = threading.Event()
    liberar = threading.Event()
    chamadas = 0
    chamadas_lock = threading.Lock()
    leitura_real = dl._indice_faixas

    def leitura_lenta(folder):
        nonlocal chamadas
        indice = leitura_real(folder)
        with chamadas_lock:
            chamadas += 1
            primeira = chamadas == 1
        if primeira:
            carregado.set()
            assert liberar.wait(timeout=5)
        return indice

    monkeypatch.setattr(dl, "_indice_faixas", leitura_lenta)
    with ThreadPoolExecutor(max_workers=1) as pool:
        leitura_antiga = pool.submit(dl._indice_memoria, str(pasta))
        assert carregado.wait(timeout=5)

        asyncio.run(dl._registrar_faixa_pasta(str(pasta), "nova", str(pasta / "nova.mp4")))
        liberar.set()

        assert leitura_antiga.result(timeout=5) == {
            "anterior": "antiga.mp4",
            "nova": "nova.mp4",
        }

    assert dl._indice_memoria(str(pasta))["nova"] == "nova.mp4"


# --- relatório: coalescência real -------------------------------------------


def test_report_flush_concorrente_coalesce(tmp_path, monkeypatch):
    from tidal_dl.configuracao.settings import TidalDLSettings
    from tidal_dl.downloads import downloader as dl_mod
    from tidal_dl.downloads.downloader import Downloader

    settings = TidalDLSettings()
    settings.directory = str(tmp_path)
    dl = Downloader(api=__import__("types").SimpleNamespace(http=None), settings=settings)
    em_voo = {"atual": 0, "maximo": 0}

    async def update_fake(pasta, **kwargs):
        em_voo["atual"] += 1
        em_voo["maximo"] = max(em_voo["maximo"], em_voo["atual"])
        await asyncio.sleep(0.01)
        em_voo["atual"] -= 1

    monkeypatch.setattr(dl_mod.postprocess, "update_track_status", update_fake)
    for i in range(5):
        dl._report_pendente.append((str(tmp_path), {"track_id": i}))
    asyncio.run(dl._descarregar_report())
    # Concorrente: o núcleo agrupa a mesma pasta numa gravação só.
    assert em_voo["maximo"] == 5


# --- SQLite em lote ------------------------------------------------------------


def test_db_lote_preserva_semantica(tmp_path):
    from tidal_dl.biblioteca import db

    caminho_db = str(tmp_path / "x.db")
    audio = tmp_path / "a.flac"
    audio.write_bytes(b"x")
    db.mark_downloaded_lote(
        caminho_db,
        [
            {"item_id": 1, "media_type": "track", "quality": 3, "saved_path": str(audio), "title": "A"},
            {"item_id": 2, "media_type": "track", "quality": 0, "saved_path": str(audio)},
        ],
    )
    # None nunca apaga o gravado.
    db.mark_downloaded_lote(
        caminho_db, [{"item_id": 1, "media_type": "track", "quality": 3, "saved_path": None}]
    )
    assert db.get_record(caminho_db, 1, "track")["title"] == "A"
    assert db.caminhos_baixados(caminho_db, [1, 2, 3], "track") == {
        "1": str(audio),
        "2": str(audio),
    }
    # Caminho sumido descarta o registro, como is_downloaded.
    audio.unlink()
    assert db.caminhos_baixados(caminho_db, [1], "track") == {}
    assert db.get_record(caminho_db, 1, "track") is None


# --- duplicatas: diário append-only ------------------------------------------


def test_duplicatas_diario_sobrevive_crash(tmp_path):
    from tidal_dl.biblioteca.duplicates_cmd import _ler_diario, desfazer_movimentos, mover_sobras

    fica = tmp_path / "fica.flac"
    sobra = tmp_path / "sobra.flac"
    fica.write_bytes(b"a")
    sobra.write_bytes(b"a")
    movidos, erros = mover_sobras(str(tmp_path), [(str(fica), [str(sobra)])])
    assert (movidos, erros) == (1, [])
    assert (tmp_path / "_duplicatas" / "sobra.flac").exists()
    # Intenção órfã de um crash antes de mover não quebra o undo.
    with open(tmp_path / "_duplicatas" / ".movidos.jsonl", "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({"origem": str(fica), "destino": str(tmp_path / "_duplicatas" / "nada.flac")}) + "\n"
        )
        fh.write('{"rasgado')
    assert len(_ler_diario(str(tmp_path))) == 2
    devolvidos, avisos = desfazer_movimentos(str(tmp_path))
    assert devolvidos == 1 and avisos == []
    assert sobra.exists()


# --- inventário único ---------------------------------------------------------


def test_inventario_um_walk_deriva_tudo(tmp_path):
    from tidal_dl.biblioteca.inventario import levantar

    (tmp_path / "album").mkdir()
    (tmp_path / "album" / "01.flac").write_bytes(b"x")
    (tmp_path / "_duplicatas").mkdir()
    (tmp_path / "_duplicatas" / "02.flac").write_bytes(b"x")
    (tmp_path / "vazia").mkdir()
    (tmp_path / "~tmp_abandonado").write_bytes(b"x")
    os.utime(tmp_path / "~tmp_abandonado", (0, 0))

    inventario = levantar(str(tmp_path))
    assert len(inventario.audios) == 2
    assert len(inventario.audios_sem()) == 1  # _duplicatas fora
    assert inventario.pastas_vazias() == [str(tmp_path / "vazia")]
    assert inventario.temporarios(("~tmp_*",)) == [str(tmp_path / "~tmp_abandonado")]
    assert inventario.contagens_doctor() == (1, 0)


# --- watch incremental ---------------------------------------------------------


def test_watch_vigia_incremental(tmp_path):
    from tidal_dl.auxiliares.watcher import _Vigia

    (tmp_path / "velha.flac").write_bytes(b"x")
    vigia = _Vigia(str(tmp_path))
    assert vigia.poll() == set()  # nada novo, sem stat em tudo
    nova = tmp_path / "album"
    nova.mkdir()
    (nova / "01.flac").write_bytes(b"a")
    assert vigia.poll() == {str(nova / "01.flac")}
    # Crescendo: quente detecta; estável: sai dos quentes.
    with open(nova / "01.flac", "ab") as fh:
        fh.write(b"b")
    assert vigia.poll() == {str(nova / "01.flac")}
    assert vigia.poll() == set()
    assert not vigia.quentes


def test_destino_livre_respeita_caixa_do_volume(tmp_path):
    """Devin #143: "Demo.flac" arquivado bloqueia "demo.flac"."""
    from tidal_dl.biblioteca.duplicates_cmd import _destino_livre as destino_dup
    from tidal_dl.compatibilidade.plataforma import chave_colisao
    from tidal_dl.playlists.sync_playlist import _destino_livre as destino_sync

    ocupados = {chave_colisao("Demo.flac")}
    assert destino_dup(str(tmp_path), "demo.flac", ocupados).endswith("demo (2).flac")
    ocupados = {chave_colisao("Demo.flac")}
    assert destino_sync(str(tmp_path), "demo.flac", ocupados).endswith("demo (2).flac")


def test_watch_arquivo_novo_nao_nasce_estavel(tmp_path):
    """Devin #143: descoberta e comparação em polls distintos."""
    from tidal_dl.auxiliares.watcher import _Vigia

    vigia = _Vigia(str(tmp_path))
    novo = tmp_path / "copiando.flac"
    novo.write_bytes(b"x" * 10)
    assert vigia.poll() == {str(novo)}
    assert str(novo) in vigia.quentes  # ainda observado após o poll
    with open(novo, "ab") as handle:
        handle.write(b"y" * 10)
    assert vigia.poll() == {str(novo)}  # crescimento detectado
    assert vigia.poll() == set()  # estabilizou
    assert str(novo) not in vigia.quentes


def test_watch_raiz_reconectada(tmp_path):
    """Devin #143: volume desmontado e remontado volta a detectar."""
    import shutil

    from tidal_dl.auxiliares.watcher import _Vigia

    raiz = tmp_path / "musica"
    raiz.mkdir()
    (raiz / "antiga.flac").write_bytes(b"a")
    vigia = _Vigia(str(raiz))
    shutil.rmtree(raiz)
    assert vigia.poll() == set()
    raiz.mkdir()
    (raiz / "antiga.flac").write_bytes(b"a")
    (raiz / "nova.flac").write_bytes(b"b")
    achados = vigia.poll()
    assert str(raiz / "nova.flac") in achados


def test_diarios_tolera_utf8_rasgado(tmp_path):
    """Devin #143: crash no meio de um caractere não derruba a leitura."""
    from tidal_dl.tags.retro_journal import ProgressoRetro

    raiz = tmp_path / "musica"
    raiz.mkdir()
    (raiz / "01.flac").write_bytes(b"x")
    progresso = ProgressoRetro.open(str(tmp_path), "tags", str(raiz))
    progresso.start(keep_done=False)
    progresso.record(str(raiz / "01.flac"), "ok")
    with open(progresso._diario_path, "ab") as handle:
        handle.write('{"raiz": "'.encode() + "ç".encode()[:1])  # UTF-8 rasgado
    reaberto = ProgressoRetro.open(str(tmp_path), "tags", str(raiz))
    reaberto.enable_skip()
    assert reaberto.filter_pending([str(raiz / "01.flac")]) == ([], 1)


def test_lote_sqlite_preserva_ordem_da_mesma_faixa(tmp_path):
    """Devin #143: última cópia da varredura vence no caminho."""
    from tidal_dl.biblioteca import db as dbm

    banco = str(tmp_path / "dedup.sqlite3")
    for nome in ("A.flac", "B.flac", "C.flac"):
        (tmp_path / nome).write_bytes(b"x")
    dbm.mark_downloaded_lote(
        banco,
        [
            {"item_id": "7", "media_type": "track", "quality": 3, "saved_path": str(tmp_path / "A.flac")},
            {
                "item_id": "7",
                "media_type": "track",
                "quality": 3,
                "saved_path": str(tmp_path / "B.flac"),
                "title": "Título",
            },
            {"item_id": "7", "media_type": "track", "quality": 3, "saved_path": str(tmp_path / "C.flac")},
        ],
    )
    achados = dbm.caminhos_baixados(banco, ["7"])
    assert achados["7"].endswith("C.flac")


def test_removidas_audio_e_lrc_mesmo_nome_base(tmp_path):
    """Devin #143: o par arquiva junto, sem separar a letra."""
    from tidal_dl.compatibilidade.plataforma import chave_colisao
    from tidal_dl.playlists.sync_playlist import _mover_para_removidas

    removidas = tmp_path / "_removidas"
    removidas.mkdir()
    (removidas / "Demo.flac").write_bytes(b"arquivada")
    (tmp_path / "demo.flac").write_bytes(b"nova")
    (tmp_path / "demo.lrc").write_text("[00:01.00] letra", encoding="utf-8")
    ocupados = {chave_colisao(nome) for nome in os.listdir(removidas)}
    assert _mover_para_removidas(str(tmp_path), str(tmp_path / "demo.flac"), ocupados)
    assert (removidas / "demo (2).flac").exists()
    assert (removidas / "demo (2).lrc").exists()
    assert (removidas / "Demo.flac").read_bytes() == b"arquivada"


def test_removidas_so_lrc_mantem_extensao(tmp_path):
    """Devin #143: áudio já arquivado (symlink quebrado), só resta a letra."""
    from tidal_dl.compatibilidade.plataforma import chave_colisao
    from tidal_dl.playlists.sync_playlist import _mover_para_removidas

    removidas = tmp_path / "_removidas"
    removidas.mkdir()
    (removidas / "Demo.lrc").write_text("arquivada", encoding="utf-8")
    # Sem demo.flac (alvo já movido): só o .lrc ao lado existe.
    (tmp_path / "demo.lrc").write_text("[00:01.00] letra", encoding="utf-8")
    ocupados = {chave_colisao(nome) for nome in os.listdir(removidas)}
    assert _mover_para_removidas(str(tmp_path), str(tmp_path / "demo.flac"), ocupados)
    assert (removidas / "demo (2).lrc").exists()
    assert not (removidas / "demo.flac").exists()
    assert not (removidas / "demo (2).flac").exists()
    assert (removidas / "Demo.lrc").read_text(encoding="utf-8") == "arquivada"


def test_diario_caminho_com_separador_unicode(tmp_path):
    """Devin #143: U+2028 no caminho não corta o registro do diário."""
    from tidal_dl.biblioteca.duplicates_cmd import _ler_diario, mover_sobras

    nome = "Demo\u2028Live.flac"
    origem = tmp_path / nome
    origem.write_bytes(b"x")
    fica = tmp_path / "fica.flac"
    fica.write_bytes(b"y")
    movidos, erros = mover_sobras(str(tmp_path), [(str(fica), [str(origem)])])
    assert (movidos, erros) == (1, [])
    diario = _ler_diario(str(tmp_path))
    assert diario and diario[0]["origem"] == str(origem)
