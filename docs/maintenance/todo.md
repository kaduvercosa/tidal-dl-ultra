# todo.md — tidal-dl-ultra

## Prioridades

- [ ] **Rótulo DESTINO sem a pasta base (pendência visual, aguardando
  mockup aprovado)**: no cabeçalho/resumo o destino mostrado omite a pasta
  base configurada, o que já fez parecer que o download caiu na pasta
  errada. Correção é mudança visual: só implementar depois de mostrar o
  desenho atual × proposto ao Eduardo e ele aprovar (registrado na
  auditoria final de 2026-12-22; não implementar sem aprovação).

- [ ] **Retry de álbum: vídeo não selecionado conta como falha no
  agregado (achado em 2026-12-25, aguardando decisão do Eduardo)**:
  semântica atual registrada sem alteração na preparação da 0.6.1;
  só mudar depois de ele decidir se vídeo fora da seleção deve
  contar como falha, ser ignorado ou sair como ignorado no resumo.

- [ ] **Validar contra a conta real**: conferir login PKCE, Hi-Res, Dolby
  Atmos e vídeo contra o CDN real, e o assistente de primeira
  configuração da 0.5.1 (nunca testado contra conta real nem no
  iPhone/a-Shell).

## Qualidade

- [x] Mypy completo (2027-01-01, sem publicar): os 11 módulos da antiga
  baseline (`cli`, `color`, `core`, `downloader`, `favorites_sync`,
  `fuzzy`, `lyrics_cmd`, `manifest`, `models`, `progress_tracker`, `ui`)
  corrigidos na causa, `ignore_errors` removido, zero `type: ignore` no
  pacote e `check_untyped_defs` ligado (stubs `types-colorama`/
  `types-tqdm` no `dev-full` e no CI de qualidade).
- [ ] Ampliar a política do Ruff além de `E,W,F,B,I,PLW1514` (degrau de
  2026-12-20 a partir de `E9,F`, ignorando só `E501`; próximos
  candidatos medidos então: `C4`/`PIE`/`RET`/`FURB` pequenos, `UP`/`SIM`
  médios). `ruff format --check .` virou portão em 2026-12-24
  (ruff.yml único, 24 arquivos formatados na fatia). Em 2026-12-24
  entrou o `.pre-commit-config.yaml` (`ruff-check --fix` +
  `ruff-format`, rev `v0.17.8`) e o piso subiu p/ `ruff>=0.17.8`
  (`dev-full`/README); ampliar a política segue aberto.

## Concluído recentemente

- [x] 2026-12-24: aviso de demora em todos os modos relevantes
  (ponte/reserva `auxiliares/demora.py`; na 0.6.0, sobre o
  ultra-core 0.10.0, o vigia local segue como superfície e o do
  núcleo fica silenciado até incorporar as correções locais);
  validação em iPhone/a-Shell e conta real continua pendente.

- [x] 2026-12-20: workflows da fatia dos portões colados pelo dono na master em
  2026-12-20 (qualidade bloqueante, Dependabot só após checks
  verdes, PyPI reprovando tag divergente do `__version__`, changelog
  do qobuz fixado por SHA, comentário do Ruff), conferidos byte a
  byte contra os preparados; o app dos PRs não grava
  `.github/workflows/`.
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
