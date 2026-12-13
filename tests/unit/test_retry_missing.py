"""Comando `retry`: descobre as faixas pendentes pela sentinela e as repete.

Espelha o test_retry_missing.py do qobuz-dl-ultra (mesmos casos, mesma
saída/códigos); muda a fonte: aqui a sentinela `.streamrip.json`, lá o
`.report.json`. No fim, integração com o Tidal falso (scenario.py):
registrar a falha, retry com sucesso, retry que falha de novo e faixa
indisponível que segue pulada sem virar falha.
"""

import asyncio
import json
import os

import pytest

from scenario import Scenario
from tidal_dl import db, retry_missing, sentinel
from tidal_dl.auth import CredentialStore, Credentials
from tidal_dl.commands import build_parser
from tidal_dl.core import TidalDL

pytestmark = pytest.mark.unit


def run(c):
    return asyncio.run(c)


def _faixa(numero, track_id, titulo, success, error=""):
    faixa = {
        "id": track_id,
        "title": titulo,
        "success": success,
        "kind": "track",
        "number": numero,
    }
    if error:
        faixa["error"] = error
    return faixa


def _escrever_sentinela(pasta, faixas, album_id="10", source="tidal"):
    os.makedirs(pasta, exist_ok=True)
    caminho = os.path.join(pasta, sentinel.SENTINEL_FILENAME)
    with open(caminho, "w", encoding="utf-8") as arquivo:
        json.dump(
            {
                "source": source,
                "album_id": album_id,
                "title": "Random Access Memories",
                "artist": "Daft Punk",
                "tracks_count": len(faixas),
                "tracks_downloaded": sum(1 for f in faixas if f["success"]),
                "tracks": faixas,
            },
            arquivo,
        )
    return caminho


def _sucessos(pasta):
    with open(os.path.join(pasta, sentinel.SENTINEL_FILENAME), encoding="utf-8") as f:
        return {x["id"]: x["success"] for x in json.load(f)["tracks"]}


class TestReadPending:
    def test_lista_so_o_que_nao_foi_concluido(self, tmp_path):
        pasta = str(tmp_path / "Album")
        _escrever_sentinela(
            pasta,
            [
                _faixa("1", "1", "Give Life Back", True),
                _faixa("3", "3", "Giorgio by Moroder", False,
                       "faixa indisponível na sua região/conta"),
                _faixa("7", "7", "Fragments of Time", False, "sem permissão"),
                _faixa("8", "8", "Doin' It Right", False),
            ],
        )
        pendente = retry_missing.read_pending(pasta)
        assert pendente is not None
        assert pendente.album_id == "10"
        assert [t.id for t in pendente.tracks] == ["3", "7", "8"]
        assert [t.situacao for t in pendente.tracks] == ["pulada", "falha", "pendente"]
        assert pendente.tracks[0].motivo == "faixa indisponível na sua região/conta"

    def test_sem_pendencias_ou_sem_sentinela_devolve_none(self, tmp_path):
        assert retry_missing.read_pending(str(tmp_path)) is None
        pasta = str(tmp_path / "Album")
        _escrever_sentinela(pasta, [_faixa("1", "1", "A", True)])
        assert retry_missing.read_pending(pasta) is None

    def test_ignora_sentinela_de_outro_servico(self, tmp_path):
        # Biblioteca mista: a sentinela do qobuz não é pendência do tidal.
        pasta = str(tmp_path / "Album")
        _escrever_sentinela(pasta, [_faixa("1", "1", "A", False, "x")], source="qobuz")
        assert retry_missing.read_pending(pasta) is None

    def test_sentinela_sem_id_de_album_e_ignorada(self, tmp_path):
        pasta = str(tmp_path / "Album")
        _escrever_sentinela(pasta, [_faixa("1", "1", "A", False, "x")], album_id="")
        assert retry_missing.read_pending(pasta) is None


class TestFindPending:
    def test_procura_nas_subpastas_e_pula_in_progress(self, tmp_path):
        _escrever_sentinela(
            str(tmp_path / "Album" / "A [FLAC 24]"),
            [_faixa("1", "1", "A", False, "indisponível")],
            album_id="10",
        )
        _escrever_sentinela(
            str(tmp_path / "Album" / "B [FLAC 16]"),
            [_faixa("1", "9", "B", True)],
            album_id="11",
        )
        _escrever_sentinela(
            str(tmp_path / "[IN PROGRESS] C"),
            [_faixa("1", "5", "C", False, "x")],
            album_id="12",
        )
        achados = retry_missing.find_pending(str(tmp_path))
        assert [a.album_id for a in achados] == ["10"]

    def test_album_folder_for_retry_tira_o_prefixo_incomplete(self):
        assert retry_missing.album_folder_for_retry(
            os.path.join("musica", "[INCOMPLETE] Album X [FLAC 24]")
        ) == os.path.join("musica", "Album X [FLAC 24]")
        assert retry_missing.album_folder_for_retry(
            os.path.join("musica", "Album X")
        ) == os.path.join("musica", "Album X")


class FakeApp:
    """Imita TidalDL.retry_album: marca como concluídas as faixas em `resolver`."""

    def __init__(self, resolver=()):
        self.resolver = set(resolver)
        self.chamadas = []

    async def retry_album(self, album_id, album_dir, track_ids):
        self.chamadas.append((album_id, album_dir, list(track_ids)))
        # O downloader de verdade parte da pasta limpa e acha a [INCOMPLETE];
        # aqui a sentinela continua onde estava.
        base, nome = os.path.split(album_dir)
        pasta = album_dir
        if not os.path.isdir(pasta):
            pasta = os.path.join(base, "[INCOMPLETE] " + nome)
        caminho = os.path.join(pasta, sentinel.SENTINEL_FILENAME)
        with open(caminho, encoding="utf-8") as arquivo:
            dados = json.load(arquivo)
        for faixa in dados["tracks"]:
            if faixa["id"] in self.resolver:
                faixa["success"] = True
                faixa.pop("error", None)
        with open(caminho, "w", encoding="utf-8") as arquivo:
            json.dump(dados, arquivo)
        return True


class TestRunRetry:
    def test_baixa_o_que_deu_e_o_indisponivel_nao_e_falha(self, tmp_path, capsys):
        pasta = str(tmp_path / "[INCOMPLETE] Album")
        _escrever_sentinela(
            pasta,
            [
                _faixa("3", "3", "Giorgio by Moroder", False, "indisponível"),
                _faixa("7", "7", "Fragments of Time", False, "indisponível"),
            ],
        )
        app = FakeApp(resolver={"3"})
        codigo = run(retry_missing.run_retry(app, str(tmp_path)))

        assert codigo == 0  # a que segue indisponível não é falha
        # A pasta passada ao download é a "limpa" (sem [INCOMPLETE]).
        assert app.chamadas == [("10", str(tmp_path / "Album"), ["3", "7"])]
        assert _sucessos(pasta) == {"3": True, "7": False}
        saida = capsys.readouterr().out
        assert "REPETIR PULADAS" in saida
        assert "RESUMO DAS PENDENTES" in saida
        assert "Baixadas" in saida and "1/2" in saida
        assert "Seguem indisponíveis" in saida

    def test_falha_que_persiste_devolve_codigo_1(self, tmp_path):
        pasta = str(tmp_path / "Album")
        _escrever_sentinela(pasta, [_faixa("1", "1", "A", False, "sem permissão")])
        assert run(retry_missing.run_retry(FakeApp(), str(tmp_path))) == 1

    def test_sem_pendencias_nao_chama_o_app(self, tmp_path, capsys):
        app = FakeApp()
        assert run(retry_missing.run_retry(app, str(tmp_path))) == 0
        assert app.chamadas == []
        assert "Nenhuma faixa pendente encontrada nesta pasta." in capsys.readouterr().out

    def test_pasta_inexistente_devolve_2(self, tmp_path):
        codigo = run(retry_missing.run_retry(FakeApp(), str(tmp_path / "nao_existe")))
        assert codigo == 2


class TestParser:
    def test_retry_so_aceita_a_pasta_como_o_qobuz(self):
        # Sem flags de download (-q/-d/...): qualidade e pasta vêm do
        # config.ini, igual ao `qobuz-dl retry [PASTA]`.
        assert build_parser().parse_args(["retry"]).DIR is None
        assert build_parser().parse_args(["retry", "/musica"]).DIR == "/musica"
        with pytest.raises(SystemExit):
            build_parser().parse_args(["retry", "-q", "2"])


def _app(tmp_path, sc):
    base = tmp_path / "cfg"
    paths = {
        "credentials_file": str(base / "credentials.json"),
        "tidal_db": sc.db,
        "config_file": str(base / "config.ini"),
        "library_db": str(base / "library.db"),
    }
    CredentialStore(paths["credentials_file"]).save(
        Credentials("tok", "ref", 9e12, "7", "BR")
    )
    app = TidalDL(sc.settings, paths=paths, http=sc.client)
    run(app.initialize())
    return app


def _album_com_falha(tmp_path, **kw):
    sc = Scenario(tmp_path, retries=1, **kw)
    sc.forbidden = {(2, q) for q in ("HI_RES_LOSSLESS", "HI_RES", "LOSSLESS", "HIGH", "LOW")}
    res = run(sc.downloader().download_album(10))
    assert not res.ok and res.failed == 1
    return sc, res


class TestIntegracao:
    def test_registra_falha_e_retry_com_sucesso(self, tmp_path, capsys):
        sc, res = _album_com_falha(tmp_path)
        pendente = retry_missing.read_pending(res.folder)
        assert pendente is not None
        assert [(t.id, t.situacao) for t in pendente.tracks] == [("2", "falha")]

        sc.forbidden.clear()
        antes = [a for a in sc.asked if a[0] == 1]
        codigo = run(retry_missing.run_retry(_app(tmp_path, sc), sc.dir))

        assert codigo == 0
        # Só a pendente foi pedida de novo; a faixa 1 não foi tocada.
        assert [a for a in sc.asked if a[0] == 1] == antes
        limpa = retry_missing.album_folder_for_retry(res.folder)
        assert os.path.isdir(limpa) and not os.path.exists(res.folder)
        assert os.path.isfile(os.path.join(limpa, "02. Song2 🅴.flac"))
        payload = sentinel.read_sentinel(limpa)
        assert payload["tracks_downloaded"] == 2
        assert sentinel.validate_folder(limpa, payload) == []
        assert db.is_downloaded(sc.db, 10, "album", 4) == limpa
        saida = capsys.readouterr().out
        assert "REPETIR PULADAS" in saida and "RESUMO DAS PENDENTES" in saida
        assert "1/1" in saida

    def test_retry_que_falha_de_novo(self, tmp_path):
        sc, res = _album_com_falha(tmp_path)
        codigo = run(retry_missing.run_retry(_app(tmp_path, sc), sc.dir))

        assert codigo == 1
        assert os.path.isdir(res.folder)  # continua [INCOMPLETE]
        pendente = retry_missing.read_pending(res.folder)
        assert pendente is not None
        assert [(t.id, t.situacao) for t in pendente.tracks] == [("2", "falha")]
        assert db.is_downloaded(sc.db, 10, "album") is None

    def test_faixa_indisponivel_segue_pulada_sem_falhar(self, tmp_path, capsys):
        sc = Scenario(tmp_path, retries=1)
        original = sc.track_json

        def track_json(t, album=None):
            dados = original(t, album)
            if t == 2:
                dados["allowStreaming"] = False
            return dados

        sc.track_json = track_json
        res = run(sc.downloader().download_album(10))
        assert not res.ok
        pendente = retry_missing.read_pending(res.folder)
        assert pendente is not None
        assert [(t.id, t.situacao) for t in pendente.tracks] == [("2", "pulada")]

        codigo = run(retry_missing.run_retry(_app(tmp_path, sc), sc.dir))
        assert codigo == 0  # indisponível não é falha (igual ao qobuz)
        assert "Seguem indisponíveis" in capsys.readouterr().out
        assert os.path.isdir(res.folder)
