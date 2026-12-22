# Workflows coláveis

O app do GitHub usado pela Muse **não grava** em `.github/workflows/`.
Arquivo nesta pasta é o modelo pronto para colar: ele, sozinho, não
roda nem aparece na aba Actions — quem roda é a cópia colada em
`.github/workflows/`. Modelo e workflow ativo precisam ficar
idênticos byte a byte; divergência entre os dois é defeito de
documentação (e o teste de sincronia reprova).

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

A instalação é `.[video]` + `pytest>=8` + `pytest-randomly>=3.15`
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
