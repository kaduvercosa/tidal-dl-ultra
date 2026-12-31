# Workflows coláveis

Os 13 workflows de `.github/workflows/` estão **ativos** (inclui o
chamador `auditoria-semanal.yml` da auditoria compartilhada do
ultra-core, foco em assincronicidade + novidades deduplicadas em issue única, reutilizável fixado por SHA,
segunda 09:00 America/Recife + manual); esta pasta
guarda o modelo de cada um, idêntico byte a byte ao ativo (o modelo,
sozinho, não roda — quem roda é a cópia em `.github/workflows/`).
Divergência entre modelo e ativo é defeito de documentação, e o
teste de sincronia (`tests/unit/test_ci_colavel.py`) reprova. Como o
app do GitHub usado pela Muse não grava em `.github/workflows/`,
mudança de workflow entra colando o modelo atualizado por cima do
ativo (ou pelo token de workflows do Eduardo).

## `tests-crossplatform.yml`

Roda a suíte no Windows (`windows-latest`, Python 3.10 e 3.13 — os
extremos que importam: piso suportado e o Python do a-Shell) em
push e pull request. O macOS (`macos-15` com Python 3.10 e
`macos-latest` com Python 3.13) roda **só** no schedule semanal
(segunda, 06:00 UTC) e no `workflow_dispatch` manual — decisão de
Eduardo em 2026-12-22, porque a fila do macOS arm64 cancelava job
sem runner; em PR e push os dois jobs macOS são pulados
(`skipped`), sem consumir runner. O `tests.yml` continua cobrindo
3.10–3.15 no Linux, com cobertura.

A instalação é `.[video]` + `pytest>=9,<10` + `pytest-randomly>=3.15`
(pisos espelhando o extra `dev` do `pyproject.toml`, sem
`pytest-cov`/`coverage`: aqui não há `--cov`, cobertura é gate do
`tests.yml`), sem atualizar o pip. Se o extra `dev` mudar no
`pyproject.toml`, sincronizar essa linha nos três jobs. O passo de
testes usa `-ra --tb=short` (nome e erro de cada falha no log) e o
artefato JUnit sobe **só na falha**, com retenção de 7 dias.

**Estado:** ativo desde 2026-12-21; em 2026-12-22 Eduardo colou a
versão mínima dos workflows (commits `4becdbb`..`b356d85` na
`master`, 10 arquivos) e este modelo foi ressincronizado byte a
byte com o ativo colado.

Para atualizar no futuro, Eduardo:

1. Prepare o arquivo novo fora do repositório (não commite o
   modelo antes de colar o ativo: o teste de sincronia reprova
   enquanto os dois divergem).
2. No GitHub, abra `.github/workflows/tests-crossplatform.yml` →
   **Edit**.
3. Cole o conteúdo inteiro do modelo novo.
4. **Commit changes** direto na `master` (ou numa branch + PR).
5. Logo em seguida, sincronize o modelo desta pasta byte a byte
   com o ativo num PR de docs — entre a colagem e a sincronização
   o teste de sincronia reprova, então não atualize a branch de
   nenhum PR aberto nesse intervalo.
6. Aba **Actions** → **Tests cross-platform**: em PR/push rodam os
   2 jobs Windows e os 2 macOS aparecem como pulados; no manual ou
   no semanal rodam os 4. Verde só vale depois disso.

Se um job falhar, o relatório JUnit dele fica como artefato da
execução (`junit-<os>-py<versão>`), por 7 dias.

## `tests-python-novo.yml` (ativo)

Semanal/manual leve p/ Python que ainda não é gate de PR: 3.15t
(free-threaded) como job normal e 3.16-dev experimental
(`continue-on-error`, falha dele não reprova o run), só em
`schedule` (segunda 07:00 UTC) e `workflow_dispatch` — nenhum
minuto de PR/push. Instalação mínima sem o extra `[all]`; no
3.15t, `--only-binary=:all:` prova wheel das dependências sem
compilar do fonte. `DeprecationWarning` do pacote (`tidal_dl`)
vira erro; sem `PYTHONUTF8` forçado (máscara esconderia defeito
cp1252 do Windows).

**Estado:** ativo em `.github/workflows/tests-python-novo.yml`;
este modelo é idêntico byte a byte ao ativo.

## `ruff.yml` (único, sem `ruff-autofix.yml`)

Um só arquivo para conferir e corrigir (2026-12-24, na 0.6.0). Em push/PR para `main`/`master` e no disparo
manual sem corrigir, o job `conferir` (check **Static checks**,
`contents: read`) roda `compileall`, `ruff check .` e
`ruff format --check .` — formatação é portão, não só lint. No
disparo manual com `corrigir=true`, o job `corrigir`
(`contents: write`, concurrency `ruff-corrigir` sem cancelar) roda
`ruff check --select I --fix`, `ruff check . --fix` e
`ruff format .`, valida a árvore corrigida (`compileall`,
`ruff check .`, `ruff format --check .`) e commita com
`git-auto-commit-action@v7` ("style: correções automáticas do
Ruff"); havendo commit, dispara este mesmo workflow sem corrigir
na branch, porque push com `GITHUB_TOKEN` não dispara push/PR e
`workflow_dispatch` dispara — o SHA corrigido não fica sem
checagem. Substitui o antigo
`ruff-autofix.yml`, que foi removido (ativo e modelo). O workflow
instala o Ruff mais recente, sem pin; o desenvolvimento local usa
`.pre-commit-config.yaml` (`ruff-check --fix` + `ruff-format`, rev
`v0.17.8`) e o piso `ruff>=0.17.8` do extra `dev-full`/README,
alinhados à versão provada — ao subir a rev, subir o piso junto
(teste de contrato em `tests/unit/test_ci_colavel.py`).

## Inventário (12 workflows ativos)

Todos os workflows ativos têm modelo nesta pasta, idêntico byte a
byte (o teste de sincronia confere os 12): `build.yml`,
`canary.yaml`, `changelog.yml`, `dependabot-auto-merge.yml`,
`docker.yml`, `publicar-wiki.yml`, `pypi.yml`, `qualidade.yml`,
`ruff.yml`, `tests-crossplatform.yml`,
`tests-python-novo.yml` e `tests.yml`. Atualizar um workflow é
atualizar ativo e modelo juntos, no mesmo PR/commit.
