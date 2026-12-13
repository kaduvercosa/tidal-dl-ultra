# todo.md — tidal-dl-ultra

## Prioridades

- [ ] **Criar `.github/workflows/qualidade.yml`** (mypy + Vulture, sem
  bloquear): conteúdo pronto no corpo do PR da Fase 0; o app do GitHub usado
  para abrir PRs não tem permissão de Workflows, então a adição é manual.
- [ ] **Validar contra a conta real**: o projeto ficou parado desde
  2026-09-24; conferir login PKCE, Hi-Res, Dolby Atmos e vídeo contra o CDN
  real (o changelog admite trechos nunca testados fora de manifestos
  sintéticos).
- [ ] **Fase 1 do núcleo compartilhado — letras**: desacoplar a engine de
  letras no qobuz-dl-ultra, criar o pacote `ultra-core` e trocar o
  `tidal_dl/lyrics.py` pela cascata completa (11 provedores + tradução),
  mantendo a letra do Tidal como primeiro provedor.

## Qualidade

- [ ] Tirar módulos da baseline do mypy um a um (`cli`, `color`, `core`,
  `downloader`, `favorites_sync`, `fuzzy`, `library_db`, `lyrics_cmd`,
  `manifest`, `models`, `progress`, `ui`): corrigir os erros e remover da
  lista em `[[tool.mypy.overrides]]`.
- [ ] Ampliar a política do Ruff além de `E9,F` (hoje: ~278 apontamentos
  com as regras padrão, a maioria modernização `UP045`/`UP035`).
- [ ] Cobertura de testes no CI com piso, como no qobuz-dl-ultra.

## Concluído recentemente

- [x] 2026-12-13: PR #3 do Dependabot mergeado (actions/checkout v7,
  actions/setup-python v7).
- [x] 2026-12-13: Fase 0 — release 0.2.2 preparada (versão, changelog,
  limpeza, `SKILL.md`/`todo.md`, mypy/Vulture configurados, `NameError`
  dos comandos `lyrics`/`inspect` corrigido).
