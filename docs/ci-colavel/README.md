# Workflows coláveis

O app do GitHub usado pela Muse **não grava** em `.github/workflows/`.
Arquivo nesta pasta é o modelo pronto para colar: ele, sozinho, não
roda nem aparece na aba Actions — quem roda é a cópia colada em
`.github/workflows/`. Modelo e workflow ativo precisam ficar
idênticos; divergência entre os dois é defeito de documentação.

## `tests-crossplatform.yml`

Roda a suíte em Windows (`windows-latest`) e macOS arm64
(`macos-latest` — o `macos-14` não rodou no ultra-core em
2026-12-21), Python 3.10 e 3.13 — os extremos que importam (piso
suportado e o Python do a-Shell). O `tests.yml` continua cobrindo
3.10–3.15 no Linux. O passo de testes usa `-ra --tb=short` (nome e
erro de cada falha no log) e o artefato JUnit sobe com `always()`.

**Estado:** colado e ativo desde 2026-12-21
(`.github/workflows/tests-crossplatform.yml`, commit `33ec126`). O
modelo desta pasta é idêntico ao ativo no conteúdo que roda
(`macos-latest`, `-ra --tb=short`, `always()`); só o cabeçalho de
comentário do modelo foi corrigido (o antigo dizia "enquanto não
colar, ele NÃO roda") e falta colar esse cabeçalho no workflow ativo
para voltar a ficar byte a byte — passo abaixo, só comentário, sem
mudar nenhum job.

Para atualizar no futuro, Eduardo:

1. No GitHub, abra `.github/workflows/tests-crossplatform.yml` →
   **Edit** (ou **Add file** → **Create new file** com esse nome
   exato, se um dia ele deixar de existir).
2. Cole o conteúdo inteiro de `tests-crossplatform.yml` desta pasta.
3. **Commit changes** direto na `master` (ou numa branch + PR).
4. Aba **Actions** → **Tests cross-platform** deve rodar com 4 jobs
   (windows/macos × 3.10/3.13). Verde só vale depois disso.

Se um job falhar, o relatório JUnit de cada job fica como artefato da
execução (`junit-<os>-py<versão>`).
