# Workflows coláveis

O app do GitHub usado pela Muse **não grava** em `.github/workflows/`.
Arquivo nesta pasta é só o modelo pronto: ele não roda, não aparece na
aba Actions e nenhum CI deve ser dado como verde por causa dele.

## `tests-crossplatform.yml`

Roda a suíte em Windows e macOS arm64 (`macos-14`), Python 3.10 e
3.13 — os extremos que importam (piso suportado e o Python do
a-Shell). O `tests.yml` atual continua cobrindo 3.10–3.15 no Linux.

Para ativar, Eduardo:

1. No GitHub, abra o repositório `tidal-dl-ultra` → **Add file** →
   **Create new file**.
2. Nome exato: `.github/workflows/tests-crossplatform.yml`
3. Cole o conteúdo inteiro de `tests-crossplatform.yml` desta pasta.
4. **Commit changes** direto na `master` (ou numa branch + PR).
5. Aba **Actions** → **Tests cross-platform** deve rodar com 4 jobs
   (windows/macos × 3.10/3.13). Verde só vale depois disso.

Se um job falhar, o relatório JUnit de cada job fica como artefato da
execução (`junit-<os>-py<versão>`).
