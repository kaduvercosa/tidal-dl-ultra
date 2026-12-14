# todo.md — tidal-dl-ultra

## Prioridades

- [ ] **Renomear o workflow de qualidade** (manual, fora de PR: o app do
  GitHub usado para abrir PRs não tem permissão de Workflows): o arquivo
  entrou como `.github/workflows/qualidade. yml` (com espaço antes do
  `yml`, commit `c9bd7a8`) e o GitHub não o executa assim; renomear para
  `.github/workflows/qualidade.yml` na interface do GitHub. O
  `ruff.yml` já varre o repositório inteiro (`ruff check .`).
- [ ] **Validar contra a conta real**: conferir login PKCE, Hi-Res, Dolby
  Atmos e vídeo contra o CDN real, e o assistente de primeira
  configuração da 0.5.1 (nunca testado contra conta real nem no
  iPhone/a-Shell).

## Qualidade

- [ ] Tirar módulos da baseline do mypy um a um (`cli`, `color`, `core`,
  `downloader`, `favorites_sync`, `fuzzy`, `lyrics_cmd`, `manifest`,
  `models`, `progress`, `ui`): corrigir os erros e remover da lista em
  `[[tool.mypy.overrides]]`. Fora da baseline restam 3 erros em
  `tidal_dl/lyrics.py`.
- [ ] Ampliar a política do Ruff além de `E9,F` (conferido em 2026-12-14:
  `E,F` completo = 113 apontamentos; `ruff format --check .` reformataria
  107 arquivos — adotar aos poucos, sem churn de uma vez).
- [ ] Cobertura no CI: o piso de 80% já está no `pyproject.toml`
  (`pytest --cov` exige localmente; medido 81,76% em 2026-12-14);
  falta acrescentar `--cov=tidal_dl` ao comando do
  `.github/workflows/tests.yml` (manual, fora de PR, como a
  renomeação do `qualidade. yml` acima) para o CI exigir o piso.

## Concluído recentemente

- [x] 2026-12-14: release 0.5.1 — assistente de primeira configuração em
  6 etapas (853 testes).
- [x] 2026-12-13: release 0.5.0 — paridade completa com o qobuz-dl-ultra
  sobre o ultra-core 0.5.0 (lotes 1, 2, 3A/3B, 4/5, 6 e 7).
- [x] 2026-12-13: fatia `sync-playlist`/`import-playlist` equivalente ao
  qobuz-dl-ultra (fontes/flags/matching/sync local; cópia para a conta
  fora porque o cliente da API só lê playlists/favoritos). As fatias
  seguintes (`retry`, hooks, perfis, inspetor completo) também foram
  entregues e entraram nas releases 0.4.0/0.5.0.
- [x] 2026-12-13: PR #3 do Dependabot mergeado (actions/checkout v7,
  actions/setup-python v7).
- [x] 2026-12-13: Fase 1 — letras pela cascata do ultra-core (Tidal como
  primeiro provedor, reserva plana mantida).
- [x] 2026-12-13: Fase 0 — release 0.2.2 preparada (versão, changelog,
  limpeza, `SKILL.md`/`todo.md`, mypy/Vulture configurados, `NameError`
  dos comandos `lyrics`/`inspect` corrigido).
