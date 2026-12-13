# SKILL.md — memória do projeto tidal-dl-ultra

> Este arquivo é a memória oficial do projeto (mesma convenção do
> qobuz-dl-ultra): ao alterar o projeto, atualize as seções afetadas e
> acrescente uma linha ao registro de alterações no fim. Não invente fatos;
> corrija informações desatualizadas quando encontrá-las.

## 1. O que é

Downloader de terminal para o Tidal (Lossless/Hi-Res, FLAC até 24-bit/192
kHz), irmão do qobuz-dl-ultra: mesma organização de pastas/nomes, mesmo
catálogo local (`library.db`), mesma sentinela `.streamrip.json`. Uma
biblioteca que mistura os dois serviços funciona com os dois programas.
Versão do pacote: `0.2.3` (`tidal_dl/__init__.py`).

## 2. Regras que não se quebram

- **Núcleo 100% Python puro**: instala no a-Shell (iOS/iPadOS) sem compilar
  nada. Dependências obrigatórias: `ultra-core>=0.2.0,<0.3` (núcleo
  compartilhado de letras e tags, Python puro), `httpx`, `mutagen`, `colorama`,
  `prompt_toolkit`, `tqdm`. Recursos compilados (`rapidfuzz`, `brotli`,
  `cryptography`, `keyring`) são extras opcionais com degradação elegante.
- **Somente streams sem criptografia de áudio.** Vídeo HLS com AES-128 é o
  mecanismo padrão do formato (a chave vem no manifesto da sessão
  autenticada), não DRM.
- **Honestidade de qualidade**: o terminal mostra a qualidade alvo e a
  real entregue por faixa; fallback de tier só quando a API confirma
  indisponibilidade, nunca por falha de rede/auth.
- Código, comentários, mensagens, testes e commits em **português
  brasileiro**.
- Testes nunca tocam a rede real: Tidal falso em `tests/unit/fakes.py` e
  `scenario.py`; a camada HTTP (`net.py`) é injetável.

## 3. Arquitetura (resumo)

- `tidal_dl/api.py` + `auth.py`: cliente da API e login (PKCE para
  Lossless/Hi-Res; device-code só AAC 320). Token em `credentials.json`
  (0600) ou keyring quando existe.
- `tidal_dl/downloader.py` + `manifest.py` + `fmp4.py` + `hls.py`:
  download DASH (FLAC em MP4 fragmentado, remux em Python puro), HLS de
  vídeo, retomada por Range/segmento, pastas `[IN PROGRESS]`/`[INCOMPLETE]`.
- `tidal_dl/metadata.py`: `build_tags` (vocabulário do Tidal: ReplayGain
  cru, IDs `TIDALTRACKID`/`TIDALALBUMID`, UPC, `LABEL`, só `DATE` sem
  `YEAR`, sem `GENRE` — o modelo/API v1 não captura gênero e campo não
  verificado não se inventa) continua local e puro e monta o COMMENT
  técnico no mesmo formato do qobuz (`comentario_tecnico`: fonte,
  qualidade, máximo no Tidal, hi-res, duração, tipo, lançamento, Trk ID,
  URLs faixa/álbum/artista, capa, letra); a gravação
  (`tag_flac`/`tag_m4a`/`tag_file`) delega ao `ultra_core.tags.gravar_tags`
  com `vocabulario_tidal()` (IDs + link tags `TIDAL_*_URL` derivadas do
  COMMENT), `preservar_desconhecidas=True` igual ao qobuz (retaguear não
  apaga vocabulário alheio nem capa existente; `YEAR` antigo sai quando há
  `DATE`) e sem quebra multivalorada; disco M4A ausente vira `(1, 1)`.
  `tag_video_file` fica local (contêiner de vídeo, `TIDALVIDEOID`).
- `tidal_dl/tags_cmd.py`: comando retroativo mínimo `tags` (offline, sem
  rede/API): lê FLAC/MP3/M4A pelo núcleo e regrava normalizando só os
  campos conhecidos (`CAMPOS_NORMALIZADOS`); capa e vocabulário alheio
  (Qobuz/Apple/desconhecidas) não são mencionados e o núcleo preserva
  intactos. `--dry-run` mostra a mudança por campo; `--limit N`.
- `tidal_dl/lyrics.py` + `lyrics_cmd.py`: composição Tidal + cascata do
  ultra-core (`BuscadorLetras`; Tidal é o primeiro provedor via subclasse
  da engine, candidata capturada sem gravar — quem grava é o fluxo do
  tidal, incluindo letra plana de reserva Musixmatch → LRCLIB); comando
  retroativo `lyrics` usa a mesma cascata sem o provedor Tidal.
- `tidal_dl/library_scan.py` + `library_db.py` + `sentinel.py` +
  `favorites_sync.py`: catálogo local, scan offline, sync de favoritos.
- `tidal_dl/cli.py` + `commands.py` + `core.py` + `ui.py` +
  `interactive_ui.py`: CLI, modo interativo (prompt_toolkit; comandos
  `search`/`interactive`/`fun`/`i`), progresso sequencial/paralelo.
  Flags globais `--quiet`/`--verbose`/`--no-color` valem antes e depois do
  subcomando (default SUPPRESS nos subparsers); o assistente de
  configuração pergunta a `accent_color` (`_pick_accent_color`, presets de
  `color.ACCENT_PRESETS`, mesmos do qobuz). Multi-disco: subpasta `CD 01`
  + nome normal (`track_format`); `multiple_disc_track_format` é só
  compatibilidade de config.ini. Pasta Atmos: `[ATMOS]`, sem espaço.

## 4. Qualidade

- `pytest` (367 testes em 2026-12-13), Ruff com política declarada no
  `pyproject.toml` (`E9,F` no repositório inteiro; ampliar aos poucos),
  mypy com baseline de módulos pré-existentes em `[[tool.mypy.overrides]]`
  (corrigir um a um e tirar da lista), Vulture `--min-confidence 80`.
- O workflow de CI com mypy/Vulture ainda **não** existe: o app do GitHub
  usado para abrir PRs não tem permissão de Workflows. O conteúdo pronto
  fica no corpo do PR da Fase 0 para adição manual em
  `.github/workflows/qualidade.yml`.

## 5. Rumo: núcleo compartilhado com o qobuz-dl-ultra

Plano desenhado em 2026-12-13: extrair um pacote `ultra-core` (repositório
separado, PyPI) com letras, tags genéricas, biblioteca, UI e configuração,
mantendo os dois programas e suas CLIs. Fases: 0) release de retomada
(concluída, 0.2.2); 1) letras (concluída em 2026-12-13: ultra-core 0.1.1 no
PyPI, qobuz e tidal dependendo dele); 2) tags (concluída em 2026-12-13: ultra-core 0.2.0 no PyPI, gravação
delegada ao núcleo e comando `tags` mínimo); 3) biblioteca; 4) UI/config;
5) reavaliar um terceiro serviço como adaptador. Auth, API, manifesto e
orquestração (`cli`/`core`/`downloader`) ficam em cada programa.
Limitação conhecida do ultra-core 0.1: sem ponto de extensão público para
provedor externo nem busca sem gravação (a composição usa subclasse +
captura em `_deliver`) e sem letra plana (reserva antiga mantida no tidal);
sugestões para o ultra-core 0.2.

## 6. Registro de alterações

| Data | Alteração | Arquivos principais |
| :--- |:--- |:--- |
| 2026-12-13 | **Unificação lote 1 (parte Tidal):** COMMENT técnico no formato do qobuz com vocabulário Tidal + link tags no download; `LABEL`; `GENRE` morto removido (modelo sem gênero, nada inventado); só `DATE` sem `YEAR`; `COPYRIGHT` sem `n/a`; ReplayGain cru; preservação de tags desconhecidas igual ao qobuz (fim da limpeza total); multi-disco sem duplicar (`CD 01` + nome normal); seletor de `accent_color` no wizard; aliases `interactive`/`search`; `--delay` float confirmado; flags globais após o subcomando; `[ATMOS]` sem espaço; texto do `--quiet`; teste de contrato com álbum fictício + preservação de `QOBUZTRACKID` | `tidal_dl/metadata.py`, `tidal_dl/downloader.py`, `tidal_dl/constants.py`, `tidal_dl/commands.py`, `tidal_dl/cli.py`, `tidal_dl/welcome.py`, `tests/unit/test_unificacao_lote1.py`, `README.md`, `CHANGELOG.md` |
| 2026-12-13 | **Fase 0 — release 0.2.2 de retomada:** versão 0.1.1 → 0.2.2 juntando as seções não lançadas 0.2.1/0.2.2 do changelog; corrigido `NameError` nos comandos `lyrics`/`inspect` (`directory` usado antes da definição); removidos `downloader.py.bak`, `validar_testes.py` e `setup.py`; criados este `SKILL.md` e o `todo.md`; Ruff `E9,F` declarado, mypy com baseline e Vulture configurados no `pyproject.toml` (workflow de CI aguarda adição manual); `CustomHelpFormatter` respeita `max_help_position`; handler de SIGINT com parâmetros `_` | `tidal_dl/__init__.py`, `tidal_dl/cli.py`, `tidal_dl/commands.py`, `tidal_dl/core.py`, `tidal_dl/progress.py`, `CHANGELOG.md`, `pyproject.toml`, `SKILL.md`, `todo.md` |
| 2026-12-13 | **Fase 2c — tags pelo ultra-core + comando `tags`:** dependência `ultra-core>=0.2.0,<0.3`; gravação do download delegada ao núcleo com vocabulário Tidal sem mudar comportamento (limpeza total, texto único, capa FLAC preservada, disco M4A `(1, 1)`); `tag_video_file` local documentado; comando retroativo mínimo `tags` (offline, `--dry-run`/`--limit`, preservação de capa e vocabulário Qobuz testada nos 3 formatos); 23 testes novos | `tidal_dl/metadata.py`, `tidal_dl/tags_cmd.py`, `tidal_dl/commands.py`, `tidal_dl/cli.py`, `pyproject.toml`, `requirements.txt`, `tests/unit/test_tags_ultra_core.py`, `README.md`, `CHANGELOG.md` |
| 2026-12-13 | **Fase 1 — letras pelo ultra-core:** dependência `ultra-core>=0.1.1,<0.2`; `BuscadorLetras` compõe Tidal (primeiro provedor, subclasse da engine com tradução bilíngue) + cascata do núcleo + reserva plana Musixmatch/LRCLIB; novas chaves `lyrics_providers`/`lyrics_word_sync`/`lyrics_translation_lang`; comando `lyrics` na mesma cascata; 10 testes novos | `tidal_dl/lyrics.py`, `tidal_dl/downloader.py`, `tidal_dl/lyrics_cmd.py`, `tidal_dl/settings.py`, `pyproject.toml`, `requirements.txt`, `tests/unit/test_lyrics_ultra_core.py`, `README.md`, `CHANGELOG.md` |
| 2026-12-13 | **Release 0.2.3 preparada:** versão 0.2.2 → 0.2.3 reunindo as Fases 1 e 2 do núcleo compartilhado (cascata de letras e tags pelo `ultra-core`, comando `tags` novo); seção do `CHANGELOG.md` datada | `tidal_dl/__init__.py`, `CHANGELOG.md`, `SKILL.md` |
