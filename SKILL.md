# SKILL.md — memória do projeto tidal-dl-ultra

> Este arquivo é a memória oficial do projeto (mesma convenção do
> qobuz-dl-ultra): ao alterar o projeto, atualize as seções afetadas e
> acrescente uma linha ao registro de alterações no fim. Não invente fatos;
> corrija informações desatualizadas quando encontrá-las.

## 1. O que é

Downloader de terminal para o Tidal (Lossless/Hi-Res, FLAC 16-bit/44,1 kHz
ou 24-bit com taxa por faixa), irmão do qobuz-dl-ultra: mesma organização de pastas/nomes, mesmo
catálogo local (`library.db`), mesma sentinela `.streamrip.json`. Uma
biblioteca que mistura os dois serviços funciona com os dois programas.
Versão do pacote: `0.5.11` (declarada no código e publicada no PyPI; a `master` tem fatias não lançadas — ver abaixo) (`tidal_dl/__init__.py`). Fatias posteriores na `master` estão no Unreleased do `CHANGELOG.md`, sem tag/release/PyPI até o Eduardo liberar.

## 2. Regras que não se quebram

- **Núcleo 100% Python puro**: instala no a-Shell (iOS/iPadOS) sem compilar
  nada. Dependências obrigatórias: `ultra-core>=0.9.1,<0.10` (núcleo
  compartilhado de letras, tags, biblioteca, UI e config, Python puro), `httpx[http2,socks]`, `mutagen`, `colorama`,
  `prompt_toolkit`, `tqdm`, `segno`, `packaging`. Recursos compilados (`rapidfuzz`, `brotli`,
  `cryptography`, `keyring`) são extras opcionais com degradação elegante.
- **Somente streams sem criptografia de áudio.** Vídeo HLS com AES-128 é o
  mecanismo padrão do formato (a chave vem no manifesto da sessão
  autenticada), não DRM.
- **Honestidade de qualidade**: qualidade real em tudo (fatia
  2026-12-15, `tidal_dl/tags/qualidade.py` sobre `ultra_core.qualidade`):
  por faixa, probe do arquivo > STREAMINFO do remux > campos reais do
  playback, sem default inventado (desconhecida sai desconhecida; AAC
  por bitrate do tier quando o probe não sabe, nunca bits/taxa PCM;
  Atmos só com sinal real, `ec-3` é EAC3). Cabeçalho mostra a pedida
  ("taxa por faixa", sem 192) e o máx. do catálogo; faixa única sonda
  o playback 1x e reaproveita. Pasta corrigida no fim sempre com ≥1
  conhecida (completo/parcial/avulsa/retry/`--playlist-as-albums`),
  `[FLAC 24／96]` (barra fullwidth no disco), misto explícito,
  destino existente nunca sobrescrito; playlist normal sem qualidade
  na pasta. `{quality_tag}`/`{quality}`/`{bit_depth}`/
  `{sampling_rate}` reais (misto: `MIXED`/vazios sem órfão), nome da
  faixa renomeado após probe. Sentinela/banco/índice/hooks/report/
  tracklist com qualidade por faixa + agregado (dedup do álbum
  mantém o menor tier só como semântica interna anti-bloqueio de
  upgrade). Fallback de tier só quando a API confirma
  indisponibilidade, nunca por falha de rede/auth. O pedido ao playback
  é exatamente a qualidade configurada (`-q`/`quality`/assistente/
  pergunta da busca, via `downloader.effective_quality`); só pedir 4
  sonda o tier máximo acima do que o catálogo anuncia. O dedup consulta
  o banco na qualidade pedida.
- **COMMENT com categorias e endereço fixo** (desenho aprovado
  2026-12-23, `tidal_dl/tags/comentario.py`): slots 01 ORIGEM `fonte`;
  02 QUALIDADE `qualidade`/`maximo_servico`/`hi_res`; 03 FAIXA
  `duracao`/`tipo`/`lancamento`/`trk_id`; 04 LINKS DO SERVIÇO
  `faixa_servico`/`album_servico`/`artista_servico`; 05 LINKS EXTERNOS
  `faixa_apple`/`album_apple`; 06 CAPA `capa_embutida`/`capa`; 07 LETRA
  `letra`; 08 NOTAS (usuário/desconhecidas, ordem relativa, sempre no
  fim). Cabeçalho de categoria **só no painel** (tag sem `01 ORIGEM`),
  slot vazio colapsa sem placeholder, valor novo troca só o slot dele
  e sem valor novo o antigo fica (vazio nunca apaga) em TODOS os
  caminhos: download/re-download (`metadata.tag_flac/tag_m4a` mesclam
  o COMMENT novo sobre o do arquivo — antes o re-download substituía
  inteiro e capa/letra/Apple sumiam, paridade qobuz), `tags` API e
  offline (links que faltam em 04/05, fragmento preenche a espinha
  factual que faltar sem realegar qualidade/máx./hi-res do montado
  sintético), `--covers-only` (troca 05/06 no lugar, sem regravar só
  p/ reordenar nem metadado), `lyrics` (troca 07 FLAC/M4A `©cmt`/MP3
  COMM, nota em 08; fragmento só-letra depois preenche), inspect/diff
  agrupados com coluna fixa de 17 (`largura_rotulo_comentario`, link
  um só no retângulo; diff do COMMENT vai cru, não resumo truncado).
  **Decisão nova do Eduardo:** o `tags` retroativo FORÇA a ordem
  canônica mesmo só reordenando (fora de ordem sem valor novo regrava;
  2ª execução sem mudança — teste exato em
  `test_comment_categorias.py`); nos outros caminhos só reordenar não
  é diff. Legado pelo slot (`Cover:`→06.1, `Álbum na Apple
  Music:`→05.2, EN, MP3 ` | `, serviço solto→01), texto preservado até
  reescrever, duplicata fica a primeira, álbum Apple novo sem faixa
  nova descarta a faixa antiga. O registro único é
  `ultra_core.comentario` (ultra-core PR #45, não publicado; PyPI
  0.9.4 sem a API): a ponte consome a API quando presente
  (`USANDO_NUCLEO`) e cai p/ reserva local mínima testada sem ela —
  pin `ultra-core>=0.9.1,<0.10` não sobe nesta fatia; quando o núcleo
  novo publicar/instalar, a reserva sai sem mudar chamador.
- **Numeração de disco/faixa igual ao qobuz** (fatia 2026-12-15): um
  índice só em toda exibição (árvore, barra paralela e resumo, pelo
  `format_index` do ultra-core, zero à esquerda) — álbum 1 disco
  `[01/03]` (faixa/total do álbum), multi-disco `[01.01]`
  (disco.faixa), faixa avulsa `[03/12]` com total conhecido e `[03]`
  sem ele (não inventar), playlist `[01/20]` (posição/total). O
  resumo carrega o índice pronto por item (`TrackResult.indice`),
  nunca recalcula posição/total (era o `[01/06]` do multi no resumo).
  `TRACKTOTAL` é por disco em todos os caminhos (álbum, avulsa,
  playlist, `--playlist-as-albums`, `--tag-only`, retroativo;
  contínua 1..N = total do álbum), sem lista completa omite/preserva.
  Disco registrado no `.report.json` (`numero` `01.01` no multi, sem
  intercalar) e na sentinela (`disc`/`disc_total` por faixa). Nome de
  arquivo, pastas `CD 01`, one-dir e tracklist não mudam.
- Código, comentários, mensagens, testes e commits em **português
  brasileiro**.
- Testes nunca tocam a rede real: Tidal falso em `tests/unit/fakes.py` e
  `scenario.py`; a camada HTTP (`rede/net.py`) é injetável.

## 3. Arquitetura (resumo)

- Os adaptadores Apple/iTunes ficam agrupados em `tidal_dl/apple/`; os caminhos antigos (`tidal_dl/apple_cover.py`, `apple_links.py`, `apple_certeza.py`, `apple_memoria.py` e `apple_vocabulario.py`) permanecem como aliases compatíveis.
- A biblioteca local fica agrupada em `tidal_dl/biblioteca/`; os módulos planos antigos permanecem como aliases compatíveis, e `tidal_dl.biblioteca` expõe o vocabulário da biblioteca.
- Letras ficam agrupadas em `tidal_dl/letras/`; `tidal_dl.lyrics` e `tidal_dl.lyrics_cmd` continuam como caminhos de compatibilidade.
- Metadados e operações retroativas de tags ficam em `tidal_dl/tags/`; os caminhos planos antigos continuam como aliases.
- A UI fica em `tidal_dl/ui/`; `tidal_dl.ui` continua sendo o mesmo ponto de entrada e `tidal_dl.progress` mantém a API de progresso sem sobrescrever `ui.progress`.
- API e autenticação ficam em `tidal_dl/api/`; `tidal_dl.api` continua sendo o pacote-fachada.
- Downloads e segmentos ficam em `tidal_dl/downloads/`; playlists em `tidal_dl/playlists/`; transporte HTTP em `tidal_dl/rede/`.
- Concorrência de lote é o pool do núcleo (`ultra_core.pool.run_pool`, ultra-core 0.9.1): workers fixos + `asyncio.Queue` limitada com backpressure, itens + `worker(indice, item)`, sem tarefa/coroutine por item e sem duplicar lógica de pool aqui. `run_limited(items, worker, limit, adaptive=...)` (downloads de álbum/playlist via `_rodar_jobs`, jobs do álbum como `partial`) mantém a semântica de sempre sobre o pool: ordem preservada, falha de faixa como `TrackResult` de erro, exceção que escapa do worker é fatal via `is_fatal=_excecao_do_worker_eh_fatal` (sempre verdadeiro: falha comum já virou `TrackResult`/stats dentro do job; o que escapa — `AuthenticationError`, `BrokenPipeError` da saída, disco cheio — cancela o resto pelo contrato do núcleo, item novo da fila nem começa, e sobe a original), `KeyboardInterrupt`/`SystemExit`/`CancelledError` espontâneo do worker e erro do iterável são fatais do núcleo e chegam ao chamador como eles mesmos nos caminhos TaskGroup (3.11+) e manual (3.10) — saída 130 no Ctrl+C, sem supervisor/barreira/tradução locais (removidos na fatia 0.9.1; não capturar o `CancelledError` do pool como falha comum, cancelamento externo propaga após a limpeza p/ o `asyncio.run` traduzir o Ctrl+C), pipeline com semáforos de rede/pós da rodada (`workers*2` consumidores) e gate do `--adaptive-workers` dentro do worker (quem espera vaga é cancelado pelo pool no fatal). Retroativos `tags`/`lyrics` consomem o mesmo `run_limited` (máximo efetivo 3, import tardio do downloader; exceção que escapa do `processar`, ex. `BrokenPipeError` da saída, é fatal e para a fila em vez de continuar gravando). Fora do pool, de propósito: partes BTS (≤4, polling da barra), janela DASH de segmentos (escrita em ordem/retomada contígua), `gather` fixo álbum+itens da API, hooks (fluxo de eventos serial), heartbeat/vigia/atalho (tarefa única) e lotes sequenciais (sync/fila/busca/manutenção chamam álbum/playlist, que já usam o pool por faixa). Não há semáforo global entre lotes.
- Configuração/perfis ficam em `tidal_dl/configuracao/`; comandos auxiliares/utilitários ficam em `tidal_dl/auxiliares/`.
- Pendências de manutenção ficam em `docs/maintenance/todo.md`; `SKILL.md` permanece na raiz como memória do projeto.
- `tidal_dl/api/__init__.py` + `api/auth.py`: cliente da API e login
  (navegador/PKCE para Lossless/Hi-Res com servidor local em
  `127.0.0.1:11112` — automático só com redirect loopback registrado; no
  cliente embutido a página local recebe a URL final colada na mesma
  sessão, sem prometer automático — e QR/device-code só AAC 320).
  Token em `credentials.json`
  (0600) ou keyring quando existe (backend fail/null = ausente).
  `CredentialStore.delete_detalhado` devolve as falhas ao apagar;
  `logout` reporta e sai 1 se o token pode ter ficado no keyring (nunca
  diz "Token apagado" com token vivo). `doctor` consulta o keyring
  (serviço do perfil) quando o config não desliga o keyring.
- `tidal_dl/downloads/downloader.py` + `manifest.py` + `fmp4.py` + `hls.py`:
  download DASH (FLAC em MP4 fragmentado, remux em Python puro), HLS de
  vídeo (`ts_mp4.py`: TS sempre vira MP4 em Python puro H.264+AAC,
  ffmpeg plano B, sem entregar `.ts` nem MP4 mudo de áudio não-AAC-ADTS;
  `--so-videos` ignora as músicas em álbum/playlist/artista com fluxo
  próprio só na raiz de vídeo, sem tocar pasta/sentinela de áudio, e
  não existe no `sync-favorites`), retomada por Range/segmento, pastas `[IN PROGRESS]`/`[INCOMPLETE]`.
  Vídeos avulsos usam `video_directory`; por padrão, `TIDAL Vídeos` é
  irmã de `directory` (música), e vídeos de álbuns ficam em
  `TIDAL Vídeos/Albums/<álbum>`. No cabeçalho de álbum multi-disco,
  `Conteúdo por CD` mostra faixas e posições de vídeos somente quando a API
  as fornece; vídeos continuam fora da numeração musical. O ID do Tidal
  entra no nome do arquivo de vídeo para evitar colisões de títulos, e
  `[VIDEO]` identifica o clipe nas linhas da árvore do terminal. Configs com o
  antigo valor padrão `TidalVideos` migram, sem substituir destinos
  personalizados.
  Falha ao gravar tags/`.lrc` (ou tags/sidecar de vídeo) é falha da
  faixa/vídeo, nunca sucesso: fora do banco de completos/sentinela como
  completo, áudio/vídeo guardado como `<arquivo>.incompleto` p/ a
  retomada baixar de novo (não pula pelo "já existe"). `--dry-run`
  resolve também vídeo (ID inválido falha), não dispara hooks de sessão
  e vence o `--tag-only` com aviso (nada gravado, nem tags). Índice de
  exibição único (`indice_da_faixa`/`numero_do_report` sobre o
  `format_index` do núcleo; `TrackResult.indice` pronto p/ o resumo,
  `disc` p/ a sentinela) e numeração das tags coerente
  (`_numeracao_tag`: contínua 1..N + total do álbum, senão
  `TRACKTOTAL` por disco buscando a lista do álbum com cache no
  multi — avulsa/playlist/`--playlist-as-albums`/`--tag-only`
  incluídos; índice/total calculados na lista completa do álbum,
  antes da blacklist, p/ faixa filtrada não renumerar nem encolher
  total). `.report.json` com `numero` `01.01` no multi (o report do
  núcleo não tem campo de disco) e sentinela com `disc`/`disc_total`.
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
  `DATE`) e sem quebra multivalorada; disco M4A ausente não é inventado (sem átomo de disco).
  O mapa de toggles mora aqui (`CAMPOS_POR_TOGGLE`/`campos_desligados`/
  `CAMPOS_BOOLEANOS`): toggle `no_*_tag`/`no_link_tags` ligado vira
  `remover_chaves` e tira o campo de arquivo existente no download e no
  retroativo (antes o download só omitia); campo factual ausente/vazio
  preserva o existente, remoção automática só nos booleanos
  explícito/coletânea e no `YEAR` com `DATE`. `total_do_disco` é a
  regra única do `TRACKTOTAL` (disco único = total do álbum;
  multi-disco só com a lista completa, contando o disco; sem ela
  `None`) e o `build_tags` sem total explícito omite o `TRACKTOTAL`
  no multi em vez de gravar o total do álbum como se fosse do disco.
  `tag_video_file` fica local (contêiner de vídeo, `TIDALVIDEOID`).
- Capa Apple + auxiliares + MusicBrainz (lotes 4/5 da paridade, geração
  no ultra-core 0.5.0): implementações em `apple/cover.py`, `apple/links.py`,
  `apple/certeza.py`, `apple/memoria.py` e `apple/vocabulario.py`; aliases
  mantêm os imports antigos. Também há shims `postprocess.py`/
  `report_viewer.py`/`musicbrainz.py`
  (`VOCABULARIO_TIDAL`: envs `TIDAL_DL_APPLE_COVER_*`, pasta de config do
  diário). A busca Apple roda pelo cliente HTTP do programa
  (`ClienteHttpTidal` adapta `net.HttpClient` p/ get/head estilo httpx:
  proxy/rate-limit/retry valem p/ Apple e MusicBrainz), uma vez por álbum
  (cache+lock), com prova UPC/ISRC/duração/posição/contagem/lista/imagem;
  `preparar_album_apple` remove `(Video Album)` somente do termo de busca,
  filtra a comparação para objetos `Track` e usa a quantidade de faixas de
  áudio quando a lista está disponível (não inclui vídeos);
  `og_cover` (padrão true) desliga a busca — no qobuz a chave existe mas
  não desliga (divergência anotada). Álbum gera Tracklist.txt (sem
  gênero/compositor/descrição: API não expõe; textos de ausência do
  qobuz), `.report.json`+`report.html` (álbum/faixa/playlist) e
  `collection_index.jsonl` ao lado do banco; eventos continuam saindo do
  downloader (postprocess não emite, p/ não duplicar). `no_credits`/
  `musicbrainz` são as chaves/flags do qobuz; MB é opt-in estrito em
  paralelo com o download.
- `tidal_dl/tags/tags_cmd.py` + `retro_journal.py`: comando retroativo
  completo `tags`, equivalente ao qobuz: identifica FLAC/MP3/M4A pelo
  `TIDALTRACKID`/link tag/COMMENT (só `TIDALALBUMID`: casa número/disco
  ou título no álbum), consulta `TidalAPI.get_track`/`get_album` (cache
  de álbum entre workers) e remonta o dicionário com `build_tags`.
  Sem diferenças efetivas, não chama `gravar_tags`; a segunda execução
  de `tags --tags-only` mantém o arquivo intacto. (`CAMPOS_DA_API`
  ausente/vazio na API preserva o valor existente,
  só valor novo substitui; `TRACKTOTAL` por disco também sem a
  contínua — multi-disco busca a lista completa do álbum, lista
  parcial preserva o total gravado); capa, letras, ReplayGain de
  álbum, COMMENT existente por slot (qualidade entregue; ganha links
  que faltam em 04/05 e força a ordem canônica mesmo só reordenando)
  e vocabulário alheio são preservados. Exibição agrupada por
  álbum (desenho aprovado 2026-12-23, painel ÁLBUM do qobuz sem
  intercalar): `_pre_varredura` lê os IDs gravados e resolve a faixa
  pela API (cache `_CacheAlbuns` com trava por chave, faixa
  reaproveitada no processamento), grupos na ordem de primeira
  aparição e disco/faixa dentro, pool paralelo bufferizando até
  fechar cada álbum (`emitir_grupos_prontos`), painel uma vez
  (Título/Artista/Tipo/Faixas N de M/Gênero+fonte/Capa reaproveitada
  com aviso único; estreito <60 painel curto), posição
  `[01/12]`/`[CD1 01/10]`, grupo final `SEM ID DO TIDAL`, erro vira
  bloco vermelho dentro do álbum, `--limit` corta antes de agrupar e
  o resumo ganha Álbuns + gênero posto por fonte. Sem API
  (`--offline`/sem login) não há painel nem busca, só a ordem
  agrupada. Gênero posto de verdade (padrão e `--tags-only`):
  `GenreLookup.resolver` na cadeia faixa Tidal -> álbum Tidal ->
  Apple devolve `(gêneros, fonte)`, vários sem repetir
  (`generos_validos` quebra `"Rock, Pop"` e tira sentinela incl.
  `Unknown`), substituindo o existente na forma do `multi_tags`
  (`_genero_para_gravar`: ligado lista FLAC/`TCON` v2.4/`©gen`,
  desligado texto único); sem fonte o existente válido fica
  convertido (vazio nunca apaga), `no_genre_tag` remove,
  `--covers-only` não consulta nem toca, offline/sem ID converte o
  existente nos dois sentidos (bug `GENRE=["Rock, Pop"]` corrigido
  também no `build_tags`).
  `--calcular-replaygain` (opt-in) usa `ultra_core.replaygain` para
  preencher GAIN/PEAK de faixa ausentes ou zerados por análise local
  FFmpeg/EBU R128 a -18 LUFS; valores válidos são preservados, o modo
  respeita dry-run/undo e falha de análise não grava números.
  Toggles `no_*_tag`/`no_link_tags`/`no_album_url_tag` do config valem
  como no download (`metadata.campos_desligados`, alias
  `_campos_desligados`: campo desligado não regrava e o valor velho
  sai, inclusive `GENRE`/créditos que a API não traz); vale também na
  normalização local. O diff (`_esperado`) parte do arquivo atual e
  modela a preservação do núcleo: campo preservado (`COVER_SOURCE` com
  a capa mantida) não vira diff fantasma e, sem mudança real de valor
  nem troca de capa, nada é regravado (API, local e covers-only sem
  troca; `gravado=False`, sem "regravado" no relatório). `multi_value_tags` idem, com
  `--multi-tags`/`--no-multi-tags` por execução (CLI > config, igual ao
  qobuz) e modo no cabeçalho: `_opcoes` passa `multi_value_fields`
  vazio com a opção desligada (antes a normalização local e a
  remontagem pela API dividiam `"A, B"` sempre); ligado, `ARTIST`/
  `ALBUMARTIST` e os `*SORT` viram lista no `build_tags`.
  `--dry-run` (diff por campo), `--max-workers` (teto 3), `--resume`/
  `--incremental` (progresso `<config>/tags_progress.json`) e
  `--undo`/`--undo-list`/`--no-undo`/`--undo-force` (diário
  `<config>/tags_undo/`, tags+capa, 5 execuções; link tag alheia em MP3
  volta como TXXX). Sem login/`--offline`/sem ID: normalização local da
  fatia mínima (só `CAMPOS_NORMALIZADOS`), sem rede. `--limit N` fica
  (extra do tidal). Modos do qobuz 2.7.1: `--tags-only`/`--covers-only`/
  `--both` (mutuamente exclusivos; sem flag em TTY pergunta, como lá) +
  `--force-covers` (avisa sem efeito com `--tags-only`); o padrão troca
  a capa pela Apple validada de resolução maior (mesma busca/prova do
  download via `_buscar_capa_apple`, cache por álbum com reserva por
  faixa, comparação conservadora `_decidir_capa` espelhando
  `should_replace_embedded_cover`: área maior que todas, não-quadrada
  não troca quadrada, ilegível preserva; `COVER_SOURCE` + linhas de
  capa/links Apple no COMMENT; covers-only não regrava metadado).
  Sem login/`--offline`/sem ID a capa não é pesquisada (sem prova de
  identidade; o qobuz exige login no `tags` inteiro). Progresso por
  modo (`tags_progress.json` no padrão, `tags_tags_`/`tags_covers_` nos
  outros). `--continuous-track-numbers` no retroativo (flag ou config;
  só multi-disco com lista completa da API, `_numeracao_continua`);
  sem a contínua, `TRACKTOTAL` por disco no multi (busca a lista
  completa mesmo no `--tags-only`; parcial preserva o gravado).
  Só leitura sem login: `--suggest-names` (`name_suggest.py`, espelho
  do qobuz p/ FLAC/MP3/M4A via núcleo; nova chave `artists_with_comma`
  separada por `;` em `CHAVES_EXTRAS`, unida à lista embutida do núcleo
  em `_opcoes`/`_opcoes_download`) e `--report [ARQUIVO]`
  (`library_report.py`, HTML/CSV, IDs do Tidal numéricos, mesmas
  regras do `inspect`). Flags de execução aplicadas em
  `_settings_efetivo` (o caminho offline da CLI não chama `apply_args`;
  isso também faz `--multi-tags` valer de verdade no CLI).
- `tidal_dl/letras/lyrics.py` + `lyrics_cmd.py`: composição Tidal + cascata do
  ultra-core (`BuscadorLetras`; Tidal é o primeiro provedor via subclasse
  da engine, candidata capturada sem gravar — quem grava é o fluxo do
  tidal, incluindo letra plana de reserva Musixmatch → LRCLIB). O proxy
  efetivo (flag/config/ambiente) entra na cascata via sessão
  `httpx.Client(proxy=...)` injetada na engine (`session=` do núcleo;
  sem proxy, sessão padrão dele). Comando retroativo `lyrics` completo:
  Tidal primeiro pelo `TIDALTRACKID` gravado (com login; sem login,
  cascata sem o Tidal), `lyrics_providers`/tradução do config (ou
  `--provedor`), `lyrics_fallback=false` (só Tidal, sem cascata),
  `only_synced_lyrics` (descarta a plana) e `embed_lyrics=false` (só
  `.lrc`) como no download, `.lrc` com `save_lrc`, e as mesmas salvaguardas do
  `tags` (workers teto 3, resume/incremental, undo cobrindo letra
  embutida e `.lrc`); `--force`/`--limit` ficam (extras do tidal).
  Tradução automática opt-in (desenho aprovado, sem lançamento):
  `lyrics_auto_translation=false` por padrão (chave local em
  `CHAVES_EXTRAS` p/ valer com a tabela antiga do núcleo; get/set/
  completar/preferências), assistente `Tradução automática: [ Não ] Sim`
  com aviso do Google Tradutor web não oficial/linhas enviadas ao
  Google/só sem tradução humana (reconfiguração preserva; letras
  desligadas desliga), flag `--lyrics-auto-translation` liga-só nos
  downloads e no retroativo (padrão do `--lyrics-word-sync`). O motor é
  do ultra-core novo: `opcoes_de_settings` constrói o `OpcoesLetra` como
  sempre e põe o atributo com `object.__setattr__` (o publicado 0.9.2 é
  frozen sem o campo; kwarg seria TypeError) -- núcleo antigo tolerado
  sem erro e sem envio. Candidata automática marca `tradução automática`
  no COMMENT (download e retroativo); no retroativo, bilíngue com a
  marca não conta como humana e só é trocada por bilíngue humana, nunca
  rebaixada nem apagada por vazio.
  `--refazer-pausas` igual ao qobuz, adaptado ao dado: só letras de
  fonte Tidal (ou sem fonte) que já têm ♪ ♪ ♪, pelo `TIDALTRACKID`
  gravado, só regrava quando os tempos das pausas mudam
  (`pause_marks` do núcleo), sem progresso (`--resume`/`--incremental`
  ignorados com aviso) e sem tocar letra bilíngue. O LRC do Tidal não
  traz fim de verso como a API do Qobuz: o marcador explícito é a linha
  vazia/♪ e a pausa (≥3 s) é medida dele até o próximo verso
  (`refazer_pausas_lrc`).
- Biblioteca (Fase 3): `tidal_dl/biblioteca/vocabulario.py` fixa o
  `VocabularioBiblioteca` do Tidal (`source="tidal"`, tag `TIDALALBUMID`,
  dedup `tidal_dl.db`) e `biblioteca/library_db.py`/`db.py`/`sentinel.py`/
  `library_scan.py` são shims sobre `ultra_core.biblioteca` (catálogo
  schema v6 com migração v1 sem perda, dedup único com migração + `.bak`,
  sentinela de payload único lendo os antigos dos dois, scan único que só
  lê `TIDALALBUMID`; `library reconcile` importa sentinelas das duas
  fontes p/ o mesmo catálogo). Nomes únicos do núcleo: templates padrão
  `{quality_tag}`/`{track_title_base}` + `🅴`, `Playlist/` singular sem
  índice (só `.m3u8` com `#EXTINF`), fullwidth + reservados, truncamento
  no meio, release type heurístico em `models.Album.release_type`
  (contagem > tipo da API); templates do config.ini continuam valendo.
  `favorites_sync.py`: sync de favoritos sobre o catálogo.
- Comandos de biblioteca (mesmas flags do qobuz): `duplicates_cmd.py`
  (+ `identidade.py` ISRC/versões e `historico.py` `track_history` no
  `tidal_dl.db`, gravado a cada download real; nunca apaga, sobras vão
  p/ `_duplicatas` com diário; a flag legada da raiz
  `--find-duplicates [PASTA]` lista os grupos por fingerprint
  Chromaprint/AcoustID com o extra opcional `duplicates` (pyacoustid) +
  programa `fpcalc`, degradando com aviso para o híbrido
  MD5/ID/metadados sem um dos dois — a-Shell — e sai 0 em qualquer
  resultado, como no qobuz; `doctor` conhece `acoustid`/`fpcalc`),
  `library_cleanup.py` (simula por padrão),
  `library_organizer.py` (reaplica templates das tags locais via núcleo,
  conflito bloqueia o álbum, journal `organize_undo/` ao lado do config,
  `--undo`), `inspect_cmd.py` expandido (arquivo/pasta, `--resumo`/
  `--auditar`/`--json`/`--limit`, tags/capa/sentinela do núcleo;
  inspetor completo igual ao qobuz — navegador, espectro, `--comparar`).
  Análise opcional nunca derruba o inspect: numpy/ffmpeg ausente OU
  falhando no cálculo (TypeError do dispatcher no a-Shell) degrada
  espectral/`--completo` com motivo pt-BR (`disponivel=False`/`ok=None`)
  em arquivo/pasta/resumo/JSON, sem marcar corrompido.
- `retry` (fatia pós-0.3.1, igual ao qobuz): `tidal_dl/retry_missing.py`
  espelha o homônimo do irmão (mesmos nomes/mensagens/códigos 0/1/2, saída
  `REPETIR PULADAS`/`RESUMO DAS PENDENTES` conferida por snapshot); muda a
  fonte das pendências — sentinela `.streamrip.json` aqui, `.report.json`
  lá. Para isso o `downloader.download_album` grava a sentinela também em
  álbum parcial (antes de baixar, tudo pendente; no fim, `success` real +
  `kind`/`number`/`disc`/`disc_total`/`error` por faixa — chaves extras
  que o payload único do núcleo preserva; o rótulo do retry mostra
  `01.01. Título` no multi, sentinela antiga sem disco lê igual) e só
  marca o banco de dedup quando completa; parcial
  continua `[INCOMPLETE]`, `validate_folder` o detecta e o reconcile não o
  marca completo. `download_album(only_track_ids, force_album_dir,
  suppress_header, suppress_summary)` espelha os atributos do downloader
  do qobuz; `core.TidalDL.retry_album` idem. Sem flags de download (só
  `PASTA` opcional), como lá. Só faixas: vídeo fora da sentinela (mora em
  `Videos/`, quebraria o `validate_folder`) e do retry; faixa avulsa e
  playlist não registram pendência (igual ao qobuz). Sentinela de outro
  serviço é ignorada (biblioteca mista). A `fila` do qobuz (links do
  Atalho do iOS, `dl @fila`) entrou depois, com perfis e o modo
  `--atalho` (ver abaixo).
- Playlists (fatia sync/import, equivalente ao qobuz): `playlist_import.py`
  (parser TXT/CSV/JSON: Exportify/Soundiiz/TuneMyMusic/Last.fm/ListenBrainz
  JSPF+listens) e `platform_fetcher.py` (link público ListenBrainz/Deezer,
  só API pública; Spotify/Apple/YouTube/Qobuz/SoundCloud pedem exportar o
  arquivo) espelham os módulos homônimos do qobuz; matching fuzzy no
  cliente (`api.get_track_ids_from_list`, limiares do qobuz: >=75% aceita,
  60-75% pergunta ou `--auto` aceita -- no qobuz a flag não chegava ao
  matching); fluxo/menu em `core.import_playlist_from_url_or_file` +
  `download_from_playlist_file` e download comum em
  `downloader.download_playlist_tracks`/`escrever_m3u8` (usado também pelo
  `dl` de playlist). `sync_playlist.py`: espelha playlist ⇄ pasta do `dl`
  (`playlist_folder`), scan por `TIDALTRACKID` (FLAC/MP3/M4A via
  `ultra_core.tags.ler_tags`), sem-tag reconhecido por ISRC ou
  título+artista e nunca removido, links `.playlist_links.json`
  respeitados (só o link some), órfã só sai depois de download novo ok.
  **Limite de API (evidência no cliente):** `api.py` só faz GET em
  playlists/favoritos (`playlists/{uuid}`, `.../items`,
  `users/{id}/favorites/*`); não há endpoint de criar/editar playlist
  nem de favoritar conhecido/verificado neste cliente, então
  `import-playlist` NÃO copia para a conta (opções 2/3 do qobuz) nem
  inventa escrita: menu avisa e o destino é a pasta local com `.m3u8`.
  Link de playlist do próprio Tidal entra no import lido pela API, sem
  matching. Órfã do sync vai para `_removidas/` (sem `send2trash`: o
  a-Shell não tem lixeira; nada é apagado, como `_duplicatas`). A
  absorção álbum→playlist que CRIA links no qobuz continua não existindo
  no tidal (o sync só respeita links presentes). Flags iguais às do
  qobuz: `sync-playlist/sp URL [-y]` + comuns de download;
  `import-playlist/ip FONTE [-n NOME] [--auto]` sem as comuns.
- UI/config (Fase 4): `tidal_dl/ui/__init__.py`/`ui/color.py`/
  `ui/interactive_ui.py` são
  fachadas sobre `ultra_core.ui` (terminal/caixas `accent_color`, resumo
  final de download estruturado do ultra-core 0.7 -- `summary_downloads`
  com `itens`/`qualidade`/`diagnostico`, painel de até 72, itens
  resumidos 5 + "… e mais N" com falhas/puladas todas, decimais com
  vírgula, nada cinza; lote e `retry` idem via `summary_downloads`/
  `summary` --, árvore
  `[01/15]` com ramos ao vivo no sequencial e bloco atômico
  Arquivo/Origem/Letras no paralelo, home/help/doctor em painéis, seletor
  tabela/cartão/compacto com ordenar e tons do accent, busca em caixa com
  histórico); a tela prompt_toolkit continua local em `core.py`
  (`_tui_select`). `settings.py` lê a tabela unificada do núcleo
  (`ultra_core.configuracao`, seção `[tidal]`, extras de vídeo/proxy;
  chaves antigas migram, nova manda; `max_workers` padrão 3,
  `embedded/saved_art_size` padrão `org`). `accent_color` é a exceção
  cosmética: a tabela do ultra-core 0.9.1 só aceita `R;G;B` e nome
  escrito à mão (`red`) bloqueava login/config (código 2) — a resolução
  local `configuracao/accent.py` aceita nome básico EN/pt-BR e aplica o
  RGB da cor (boot em `ui/color.py`, leitura em `settings.from_config`
  antes da tabela, `validate`, `ui.configure`, home/`-sc`/`--help`),
  inválido cai na cor padrão com aviso uma vez no stderr + `WARN` no
  doctor, sem bloquear nada e sem reescrever o arquivo do usuário;
  `config set` com nome grava o `R;G;B` canônico e inválido explícito é
  erro 2 sem gravar. Quando o núcleo aprender nomes, a tabela local sai.
  Pasta gravada de container iOS antigo (`directory`/`video_directory`
  com UUID trocado na reinstalação do a-Shell e sufixo `Documents/...`)
  é autocorrigida na leitura (`utils.caminho_portatil_container_antigo`
  + `settings._autocorrigir_container_antigo`): regravada uma vez como
  `~/Documents/...` preservando comentários/ordem (inclusive `[DEFAULT]`
  herdado, sem cópia local), e o aviso de destino indisponível some;
  destino externo (iCloud/Arquivos) realmente indisponível é preservado
  sem regravar, com fallback só na operação; `--dry-run` não grava
  (`persistir=False`) e falha ao gravar nunca bloqueia comando. `config
  show|path|get|set|completar|reset` (show em painel e `--json` redige
  a credencial do proxy pela mesma fonte, `cli._opcoes_visiveis`),
  assistente em 6 etapas
  (`assistente.py`: cor primeiro, login embutido, pasta/qualidade/
  nomes/preferências, resumo; retomada via `assistente_incompleto`;
  `login` explícito não o dispara — deslogado sem flag mostra o menu
  servidor no navegador × QR (mesmo da etapa 2 + pular) em qualquer
  perfil, `--navegador`/`--qr`/`--device` vão direto inclusive em perfil
  novo, falha/Ctrl+C volta ao menu e perfil novo que só logou retoma da
  etapa 3); bônus `completion` (parser real), `update` (confere e instala: --check/-y/--json, igual ao qobuz),
  `proxy`/`--proxy`, `--progress-json`, `--ui`, `--log-level`, `-v`.
  Bônus `artists`/`sync-db`/`watch`
  (`artist_review.py`/`sync_db.py`/`watcher.py`, fatia seguinte): mesmos
  comandos/flags/saída do qobuz sobre favoritos+discografias existentes
  (álbuns + filtro `EPSANDSINGLES`, 2 consultas/artista) e o schema v6
  (`followed_artists`/`artist_releases`); checklist do Notas com
  `[TIDAL_ID:...]`; `sync-db` lê FLAC/MP3/M4A pelo núcleo, fallback ISRC
  conferido, qualidade inferida do arquivo; `watch` por polling stdlib
  (sem `watchdog`/dependência nova, debounce 15 s, letras via
  `cmd_lyrics`); os três sem login quando a API não é precisa (API sob
  demanda na CLI). Fora, registrado: playlist de controle e
  `--criar-playlist-vazia` do qobuz (cliente Tidal sem endpoint de criar
  playlist; não inventar) e a tela com checkbox (`artist_checklist.py`
  do qobuz, sem equivalente no ultra-core; vale o prompt de texto).
  Busca/favoritos do menu paginam com `offset` de 100 em 100 até o
  limite (`-l`/`default_limit`, teto 500 com aviso; `core.PAGINA_BUSCA`/
  `TETO_BUSCA`), respeitando `page.has_more`; `lucky -n` validado
  (mínimo 1 no parser e no core, teto 100 com aviso).
  Multi-disco: subpasta `CD 01` + nome normal (`track_format`);
  `multiple_disc_track_format` é só compatibilidade de config.ini.
  Pasta Atmos: `[ATMOS]`, sem espaço.

- Hooks pós-download (`events.py` + `hooks.py`, equivalentes ao
  qobuz-dl-ultra): eventos de sessão/lançamento/faixa no mesmo formato
  (`v`/`ts`/`evento`, payloads iguais) emitidos pelo `downloader.py`
  (álbum/faixa/playlist/vídeo; já-existente é `concluido` com
  `nova: false` e álbum pulado pelo banco conclui completo com
  `faixas_novas: 0`); `--webhook` (POST JSON, HMAC opcional em
  `X-Tidal-DL-Signature`, eventos padrão lançamento+sessão), `--ntfy`
  (padrão só sessão; título `Tidal-DL:`) e `--rescan plex,jellyfin`
  (uma vez no fim, só com arquivo novo; Plex por seção, Jellyfin
  `/Library/Refresh`). Flags no fim de `commands.add_common_arg` (grupo
  "eventos e hooks" na ajuda, só flags em accent); `preparar`/`encerrar`
  em volta do `run_online` no `cli.async_main` (só comandos que baixam;
  Ctrl+C sem rede; falha de hook vira aviso, nunca derruba o download;
  em `--dry-run` `preparar` devolve None: sem eventos/webhook/ntfy).
  Config: mesmas chaves do qobuz, precedência flag > `TIDAL_DL_<CHAVE>`
  > config.ini (leitura em `hooks.carregar`, NÃO em `settings.py`);
  não-secretas (`hook_http_timeout`, `webhook_events`, `ntfy_events`,
  `rescan`, `plex_url`, `plex_section`, `jellyfin_url`) na tabela
  (`settings.CHAVES_EXTRAS`, completar/get/set/show) e segredos
  (`webhook_url`, `webhook_secret`, `ntfy`, `ntfy_token`, `plex_token`,
  `jellyfin_api_key`) fora dela (get = `<redacted>`, set recusado pelo
  núcleo, fora do show). Docs: `docs/EVENTOS_E_HOOKS.md`. Os comandos
  `--on-complete/--on-error/--on-finish`, o `--events` em arquivo e o
  rescan Navidrome/Subsonic entraram depois (lote 3 da paridade, PR B).

- Perfis + fila única compartilhada do Atalho (equivalentes ao qobuz): `perfil.py` (só stdlib,
  lido na importação em `tidal_dl/__init__.py` via `preparar_ou_sair`, porque
  `color`/`cli` calculam caminhos ao importar; `--perfil`/`--profile` ou
  `TIDAL_DL_PROFILE`, nome `^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$` sem
  `con/prn/aux/nul`, `padrao`/`default` = sem perfil, inválido encerra) faz
  `utils.get_config_paths` e `color._find_config_file` usarem
  `tidal-dl/perfis/<nome>/` (config.ini, credentials.json 0600, bancos;
  a fila NÃO é do perfil) e `auth.CredentialStore` usar o serviço de keyring
  `tidal-dl-ultra:<nome>`; `config perfis [--json]` lista (antes de ler o
  config, como a fila offline) e o `config show` mostra o perfil.
  `async_main` repete o `preparar(argv)` (uso como biblioteca/testes) e
  restaura `TIDAL_DL_PROFILE` ao sair. `fila.py` (só stdlib, rápido p/ o
  Atalho) é a fila ÚNICA compartilhada (udl/Qobuz/Tidal) em
  `<config ultra-dl>/fila` (`ULTRA_DL_FILA_DIR` > variáveis antigas >
  `ultra_core.fila.diretorio_padrao()` quando o núcleo trouxer a fila >
  reserva local idêntica, pois o 0.9.4 publicado não a traz; pin intacto):
  um arquivo por item (`.link`/`.andamento`/`.falhou`, nome
  `<instante>-<uuid>` estritamente crescente — ordem global entre os dois
  serviços —, marca `ativo` compartilhada de 30 s, `andamento.json` ao
  vivo, `nomes.json` com chave `programa:tipo:id`); conteúdo = link +
  `campo: valor` (programa/perfil/tentativas/flags JSON/motivo). Ações
  `adicionar|listar|nome|repetir|retry --simular|limpar|remover` sem login via
  `fila.executar` (antes do assistente/config), aceitando link dos dois
  serviços; `tidal-dl adicionar`/`python3 -m tidal_dl adicionar` (apelido
  `add`, paridade ultra-core PR #56/qobuz PR #107) é exatamente o
  `fila adicionar` — mesma fila, confirmação texto puro com nome,
  `--perfil` gravado no item (identidade do pedido = link+perfil),
  flags de download depois do link guardadas no item
  (`fila.separar_adicionar`; `--help` antes do link ajuda, depois é
  flag guardada), `--simular` sem gravar/migrar/consultar nome e
  `listar` indicando `(flags guardadas)` sem valores; `baixar` =
  `dl [LINK...] @fila` via `cli._baixar_fontes`
  (nativo Tidal no perfil ativo sem flags além da seleção; com flags
  guardadas delega ao dono mesmo no mesmo perfil p/ aplicar o pedido,
  herdando o destino da sessão se o item não pediu pasta, e flag que
  não baixa (`--help`/`--dry-run`/`--tag-only`/`--version`) falha o
  item com instrução; Qobuz e Tidal de outro perfil delegados
  via `fila.delegar` em thread, sessão externa
  `ULTRA_DL_FILA_SESSAO/POSICAO`, perfil gravado no item; ausente →
  `.falhou` com instrução e segue; devolve `fila.Resultado` com `itens`;
  sai 1 se algum falhou ou ocupada); o mesmo pelo
  `python3 -m tidal_dl.fila` (argparse próprio, `--dir`, `--perfil`).
  Retry (aprovado 2026-12-23, empilhado no Atalho-32): `tidal-dl retry`
  / `fila retry` / `python3 -m tidal_dl.fila retry` baixam só os
  `.falhou` (ordem original, um por vez, dono/perfil/flags do item,
  pendentes intocados, prontas puladas; `retry N`, `--simular` só
  leitura, `--atalho` texto puro, sem falha `Nenhuma falha para
  repetir.` código 0; login/dono ausente fica falho com instrução e
  segue, ocupada avisa sem mexer, Ctrl+C devolve a falho sem tentativa,
  órfão de retry volta a falho via `origem_andamento`); consumidor
  `fila.consumir_falhos` + `cli._retry_fila`/`_contexto_fila`
  compartilhado com o baixar, delegação capturando JSON parcial mesmo
  com código 1 e completo 13/13 vencendo código/contador, parcial
  gravado no item (`parcial:`/JSON do núcleo preservado), banner
  `Retry i/N · nome`/`Retry · falta N` ≤32 (sessão externa
  `ULTRA_DL_FILA_MODO=retry`), resumo `✓ Retry · 13/13 faixas`
  nome/novas/já estavam; baixar indica `tidal-dl retry`, `repetir`
  continua sem baixar, `retry PASTA`/sem falho mantém a sentinela.
  Migração das filas antigas do Tidal (padrão+perfis) na leitura, sem
  consumidor ativo: idempotente, backup com
  `migrada-para-fila-unica.json`, importação posterior, andamento órfão
  volta a pendente, nomes prefixados `tidal:`. Nome do link: Tidal pela
  API v1 com token do perfil (401 renova uma vez; sem login →
  `[ TIDAL · ÁLBUM ] <id>` + motivo); Qobuz por cache/slug/API pública
  sem token alheio; `TIDAL_DL_FILA_REDE=0` desliga.
- Modo `--atalho` completo (equivalente ao qobuz): `atalho.py` (banner
  iOS/Dynamic Island via `progress` do a-Shell, só pela thread do laço,
  máx. 2×/s; desenho 32 caracteres aprovado 2026-12-23: toda tela
  ≤32, rotação 2,5 s progresso (casa)/nome (corte no meio)/detalhe,
  sem `Fila 1/1`/`Álbum 1/1`, etapa de mapa curto, sequencial com
  faixa atual + % e paralelo com agregado/em voo por fase (evento
  interno `faixa_fase`)/última pronta/falhas, espera e travamento
  preemptando; anel por link; resumo final único em texto puro p/
  notificação com programa por bloco na fila, parcial X/Y com nome/
  faixa/motivo curto (nunca só ID nem `saiu com código 1`), delegados
  agregados do JSON do dono mesmo com código 1, nome aprendido no
  item/cache; `--atalho-json` interno com `programa`+`itens`
  (prontas/total/faltaram/parcial/motivo); sessão externa
  (`ULTRA_DL_FILA_SESSAO=1`) suprime o resumo do link, só JSON, sem
  `progress --done`; `python3 -m tidal_dl.atalho` simula),
  `_partida.py` (banner desde a importação com `--atalho` e do início do
  `async_main` com `TIDAL_DL_ATALHO=1`: carregando → lendo a configuração
  → preparando → entrando na conta → lendo o link, anel por etapa),
  `progresso_bytes.py` (anel fino: 1000 unidades/faixa, bytes 0–85 %,
  reserva + batida de 8 s que sempre anda; ligado no BTS/DASH do
  `downloader.py` e no HLS de vídeo via `hls.download_hls(on_progress=)`)
  e `vigia.py` (pulso de `events.emitir`/bytes/espelho; 420 s sem sinal
  cancela a tarefa + `progress.abort_event`, +20 s `os._exit` soltando a
  fila, saída forçada 15 s após o fim via `cli.main`). Flags no
  `add_common_arg` (dl/search/lucky/sync-playlist/sync-favorites);
  `atalho.COMANDOS_DE_DOWNLOAD` inclui também retry/import-playlist
  (ambiente liga) e **não** `fila` (como no qobuz: o banner antecipado
  ligaria nas ações locais; Long Command = `dl --atalho @fila`, cola em
  `cli._baixar_fontes` com `definir_link`/`problemas`/
  `registrar_link_falho`). Terminal mudo/sem cor no modo; espelho em
  `ui.padrao.espelho` (a fachada `ui.estado_temporario` trata `espelho`
  porque o do ultra-core ainda não conhece — fatia futura no núcleo).
  Códigos de saída do modo = qobuz (terminou = 0 mesmo com falhas, via
  `Atalho.processou()` no cli; interrompido/travado = 1; sem `--atalho`
  o `dl` segue saindo 1 com falha). Variáveis `TIDAL_DL_ATALHO[_ESCALA|
  _BATIDA_S|_LIMITE_S]`; `conftest` põe limite 0/escala 1/batida 0.
  Divergências de plataforma: tipos album/track/playlist/video, bloco
  `[ VÍDEO ]`, `search` no lugar de comando vazio. Fatia futura no
  ultra-core: `atalho/_partida/vigia/progresso_bytes` são neutros e
  idênticos nos dois programas — candidatos a migrar p/ o núcleo numa
  rodada própria (não mexer no núcleo junto).

## 4. Qualidade

- `pytest`: 1961 testes (2026-12-24, sobre o ultra-core 0.9.4 do PyPI; local 1961 passed, cobertura 84,77%, piso 80%).
  Cobertura com piso de 80% no `pyproject.toml` (`[tool.coverage]`),
  medido 84,77% em 2026-12-24 (baseline local da fatia do aviso de demora: 1885 passed, 79,15% reportado — abaixo do piso já antes da fatia; depois, acima); o `tests.yml` já roda com
  `--cov=tidal_dl` e JUnit XML, então o piso bloqueia no CI nos 6
  Pythons (3.10–3.15, matriz colada pelo dono em 2026-12-21;
  classifiers 3.14/3.15 no `pyproject.toml`).
- Ruff com política declarada no `pyproject.toml` (`E,W,F,B,I,PLW1514`
  com `preview = true` só p/ a PLW1514 valer — open em texto sem
  encoding, baseline zero em 2026-12-24 — no
  repositório inteiro desde 2026-12-20, ignorando só `E501` — linhas
  longas de textos de interface; degrau a partir de `E9,F` na direção
  do qobuz `E,W,F,B,C,T`): `ruff check .` limpo. O CI
  (`.github/workflows/ruff.yml`) varre o repositório inteiro e lê a
  política do `pyproject.toml`. Sem `ruff format --check` por enquanto
  (churn grande, decisão futura); a formatação continua no workflow
  manual `ruff-autofix.yml`.
- mypy com baseline de módulos pré-existentes em `[[tool.mypy.overrides]]`
  (`ignore_errors` em `cli`, `color`, `core`, `downloader`,
  `favorites_sync`, `fuzzy`, `lyrics_cmd`, `manifest`, `models`,
  `progress_tracker` e `ui`; corrigir um a um e tirar da lista, ver
  `docs/maintenance/todo.md`). Fora da baseline, `mypy tidal_dl` está
  limpo com e sem os extras opcionais. Vulture `--min-confidence 80`
  limpo. O `qualidade.yml` colado pelo dono em 2026-12-20 (o app do
  GitHub usado nos PRs não tem permissão de Workflows) torna os dois
  **bloqueantes** no CI (sem `continue-on-error`): erro novo ou fora
  da baseline reprova o job. Na mesma colagem entraram os demais
  workflows da fatia: Dependabot minor/patch só após todos os checks
  verdes, PyPI reprovando release com tag divergente do
  `__version__` e changelog reutilizável do qobuz fixado por SHA.
  Em 2026-12-22 o dono colou os workflows mínimos (10 arquivos:
  concurrency por PR, timeouts, cache pip onde faltava, sem
  `pip install --upgrade pip`, JUnit só na falha por 7 dias e
  artefato `dist/` só em tag/manual), sem mudar nome de check,
  trigger, matriz, `runs-on` ou gate; macOS continua só
  semanal/manual e o modelo `docs/ci-colavel/` foi ressincronizado
  byte a byte com o ativo.
- Versão sincronizada por teste (`tests/unit/test_versao_sincronia.py`):
  `__version__` = linha "Versão do pacote" deste arquivo = seção
  lançada mais recente do `CHANGELOG.md`; README sem versão fixa
  divergente (badge dinâmico do PyPI). Ao subir a versão, mover o
  `[Unreleased]` para a seção datada e atualizar este arquivo no
  mesmo PR.

## 5. Rumo: núcleo compartilhado com o qobuz-dl-ultra

Plano desenhado em 2026-12-13: extrair um pacote `ultra-core` (repositório
separado, PyPI) com letras, tags genéricas, biblioteca, UI e configuração,
mantendo os dois programas e suas CLIs. Fases: 0) release de retomada
(concluída, 0.2.2); 1) letras (concluída em 2026-12-13: ultra-core 0.1.1 no
PyPI, qobuz e tidal dependendo dele); 2) tags (concluída em 2026-12-13: ultra-core 0.2.0 no PyPI, gravação
delegada ao núcleo e comando `tags` mínimo); 3) biblioteca (concluída em
2026-12-13: ultra-core 0.3.0 no PyPI, catálogo/dedup/sentinela/nomes/scan
pelo núcleo e comandos duplicates/cleanup/organize/inspect);
4) UI/config (concluída em 2026-12-13: ultra-core 0.4.0 no PyPI, árvore/
caixas accent/home/help/doctor/TUI e config unificada com migração);
5) reavaliar um terceiro serviço como adaptador. Auth, API, manifesto e
orquestração (`cli`/`core`/`downloader`) ficam em cada programa.
Estado em 2026-12-15: paridade sobre o ultra-core 0.8.0 (publicado no
PyPI antes dos programas, na ordem combinada); a 0.5.5 reúne a fatia
tags/resumo (ultra-core 0.7, PR #53) e a qualidade real (ultra-core
0.8, PR #54), dependência `ultra-core>=0.8.0,<0.9`; a 0.5.6 (PR #55)
iguala a numeração de disco/faixa à do qobuz e a 0.5.7 (PR #56)
corrige o EPERM do a-Shell com `directory ~/...`. Resta a fase 5
(reavaliar um terceiro serviço como adaptador), sem prazo. O
`ultra-core` 0.8.2 foi publicado no PyPI antes da integração do
ReplayGain local no consumidor TIDAL desta fatia.

## 6. Registro de alterações

| Data | Alteração | Arquivos principais |
| :--- |:--- |:--- |
| 2026-12-24 | **Aviso de demora em todos os modos (sem lançamento):** ponte/reserva `auxiliares/demora.py` compatível com o ultra-core publicado 0.9.4 (pin inalterado; delega a `ultra_core.demora` quando o núcleo tiver), paridade com o qobuz divergindo só o que a plataforma impõe — 0–4s nada, linha viva aos 5s, espera conhecida ≥4s imediata, permanente `[!]` aos 30s e depois no máximo 1/min, resumo de esperas ≥30s, paralelo agregado, `sem dados há Xs` nas barras (BTS/DASH/HLS), iPhone estreito, não-TTY/JSON/quiet/NO_COLOR e Atalho texto puro ≤32, sem token/URL com query, accent só no rótulo. Instrumentado: retry/429/cooldown e limite de banda, Apple/gênero/capa, letras, MusicBrainz, locks/SQLite/fila, login/QR/servidor como espera do usuário (não demora), downloads sem bytes, retroativos e demais modos via vigia do modo + executor; evento interno `espera_demora`. Docs da auditoria incorporados (CHANGELOG retry só no Unreleased, README PyPI 0.5.11 × master, ci-colavel dos 13 workflows byte a byte com teste de sincronia, wiki-fonte local sincronizada — as 25 páginas publicadas não têm fonte no repo, não inventadas). 1937 passed, cobertura 84,75% (piso 80), Ruff/mypy/Vulture limpos; sem PR/tag/release/PyPI, conta real/iPhone/a-Shell pendentes | `tidal_dl/auxiliares/demora.py`, `tidal_dl/rede/net.py`, `tidal_dl/cli/__init__.py`, `tidal_dl/downloads/downloader.py`, `tidal_dl/downloads/hls.py`, `tidal_dl/api/auth.py`, `tidal_dl/auxiliares/atalho.py`, `tidal_dl/auxiliares/events.py`, `tests/unit/test_demora.py`, `tests/unit/test_cobertura_reservas.py`, `tests/unit/test_ci_colavel.py`, `README.md`, `CHANGELOG.md`, `SKILL.md`, `docs/ci-colavel/`, `docs/wiki/` |
| 2026-12-24 | **Artifact do changelog automático (sem lançamento):** pin do reutilizável do qobuz em `12f0d995`; artifact `changelog-<tag>` só com `changelog.md` integral aparece na execução daqui. Sem tag/release/PyPI; prova real na próxima tag | `.github/workflows/changelog.yml`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-24 | **`adicionar` top-level (paridade ultra-core PR #56/qobuz PR #107, sem lançamento):** `tidal-dl adicionar`/`python3 -m tidal_dl adicionar` (apelido `add`, também `fila add` e porta leve `add`) equivalentes a `fila adicionar` — mesma fila única, confirmação texto puro com nome, sem login/assistente/config, perfil gravado no item (identidade link+perfil), flags de download depois do link guardadas no item via `separar_adicionar` (rede depois do link guardada, `--perfil`/`--simular` valem depois de flag guardada, `--help` antes ajuda/depois guardada, link inválido código 2 sem query/token), `--simular` sem gravar/migrar/consultar nome, proxy explícito só p/ consulta do nome (inválido código 2 sem adicionar), `listar` com `(flags guardadas)` sem valores; consumidor delega item próprio com flags ao dono (opções explícitas da rodada como base via `_opcoes_rodada`, destino da sessão herdado se item sem pasta própria, `ULTRA_DL_FILA_DELEGADO=1` sem assistente, limitador de banda restaurado na delegação no processo, arquivo do item 0600) e flag que não baixa (inclusive abreviada/cluster) falha com instrução, nunca sucesso sem baixar; home/ajuda/completion/README/IOS_ATALHO/wiki atualizados; testes novos `test_adicionar_top_level.py`; sem tag/release/PyPI, validação no aparelho pendente | `tidal_dl/auxiliares/fila.py`, `tidal_dl/cli/__init__.py`, `tidal_dl/cli/commands.py`, `tidal_dl/ui/welcome.py`, `tests/unit/test_adicionar_top_level.py`, `README.md`, `docs/IOS_ATALHO.md`, `docs/wiki/Fila-única.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-24 | **Thread de fundo sem herdar contexto (canário 3.15t, sem lançamento):** mesma classe do canário do qobuz — sem `commonprefix`/`get_event_loop_policy` em produção (guarda ampliada), `DeprecationWarning` do pacote já erro no colável; thread nova herda `contextvars` só no free-threaded, então login local/prazo da fila/vigia/sonda de update/pools avulsos rodam com contexto vazio explícito (`isolada`/`thread_isolada`/`iniciar_isolada` em executores, 3.10+), `rodar`/`to_thread` propagam de propósito; sem tag/release/PyPI | `tidal_dl/auxiliares/executores.py`, `tidal_dl/api/auth.py`, `tidal_dl/auxiliares/fila.py`, `tidal_dl/auxiliares/vigia.py`, `tidal_dl/ui/welcome.py`, `tidal_dl/auxiliares/inspect_cmd.py`, `tidal_dl/biblioteca/library_report.py`, `tests/unit/test_thread_contexto.py`, `tests/unit/test_urlsplit_316.py`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-24 | **Nome na fila por qualquer porta (sem lançamento):** conclusão da correção do nome ao adicionar, espelhando ultra-core PR #54 e qobuz PR #105 — porta leve `python3 -m tidal_dl.fila nome LINK`/`tidal-dl fila nome LINK` texto puro uma linha código 0 degradando tipo+id+`Sem o nome: motivo`, `buscar_nome`/`ultimo_erro` p/ delegação do núcleo, prazo total 4 s/consulta (credencial+401+renovação+retry no mesmo deadline, thread daemon, tardio descartado) e orçamento 8 s/comando com dedup, paridade adicionar/listar/nome/remover/retry --simular/banner/resumo, `nomes_dos_links`/`nome_do_item(rede=)`, slug só exibição, aprendido alimenta cache, legado sem programa só Qobuz, numérico vale exceto id, playlist com `creator.name`, sanitização ANSI/controle/query/token/JSON, proxy só opener local + `rede.net.proxy_aplicado()`/`proxy_explicito()` (sem reconfigurar --proxy/--limit-rate, `proxy=off` ausência; proxy do perfil do item vence rede do ativo sem override, inclusive na renovação), Ctrl+C no banner devolve item, consulta com `persistir=False` nunca regrava config de outro perfil, `ULTRA_DL_FILA_REDE=0`; ponte ultra-core 0.9.4 pin inalterado; sem tag/release/PyPI | `tidal_dl/auxiliares/fila.py`, `tidal_dl/cli/__init__.py`, `tidal_dl/auxiliares/atalho.py`, `tidal_dl/rede/net.py`, `tests/unit/test_nome_fila.py`, `README.md`, `docs/IOS_ATALHO.md`, `docs/wiki/Fila-única.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-24 | **Encoding de subprocesso UTF-8 (sem lançamento):** filho com saída em texto (delegação da fila, notificação, ffmpeg do inspect) lê `encoding="utf-8", errors="replace"`; ambiente delegado/hook/update com `PYTHONIOENCODING=utf-8`; Windows cp1252 sem mojibake em acento/emoji; Ruff PLW1514 preview baseline zero (open sem encoding) | `tidal_dl/auxiliares/fila.py`, `tidal_dl/compatibilidade/plataforma.py`, `tidal_dl/auxiliares/inspect_data.py`, `tidal_dl/auxiliares/hooks.py`, `tidal_dl/auxiliares/atualizacao.py`, `pyproject.toml`, `tests/unit/test_encoding_subprocesso.py`, `CHANGELOG.md`, `docs/CROSS-PLATFORM.md`, `docs/wiki/Cross-platform.md` |
| 2026-12-24 | **CI Python novo ativo:** `.github/workflows/tests-python-novo.yml` ativo e modelo `docs/ci-colavel/tests-python-novo.yml` idêntico byte a byte; só semanal/manual, 3.15t normal + 3.16-dev continue-on-error, instalação mínima sem [all], --only-binary=:all: no 3.15t, DeprecationWarning tidal_dl erro, sem PYTHONUTF8 | `docs/ci-colavel/tests-python-novo.yml`, `docs/ci-colavel/README.md`, `tests/unit/test_ci_colavel.py`, `CHANGELOG.md` |
| 2026-12-24 | **urlsplit 3.16 (sem lançamento):** ValueError de porta inválida tratado em parse_url/identificar/hooks/ntfy/login/callback/handler, mesmo erro de antes; grep APIs removidas zero em produção | `tidal_dl/auxiliares/utils.py`, `tidal_dl/playlists/platform_fetcher.py`, `tidal_dl/auxiliares/hooks.py`, `tidal_dl/api/auth.py`, `tests/unit/test_urlsplit_316.py`, `CHANGELOG.md` |
| 2026-12-24 | **Atalho: só o resumo total da fila no resultado (sem lançamento):** determinação do Eduardo após faixa avulsa do Qobuz devolver linhas tqdm `0%...100%` antes do resumo — no tidal, coleta de avisos desde a partida + guarda central na fachada `ui` (warn/error/emit_always/JSON/caixa/resumo de terminal calam e espelham p/ o banner), barra sempre calada no Atalho mesmo com `quiet` desligado, logging silenciado inclusive nível explícito, `--progress-json`/`--events -`/`-v` sem vazar, accent inválido e erro de argparse em texto puro, assistente não abre no `dl --atalho` direto, nada depois do resumo (abrir pasta/interrompido/erro), `retry` sem falha/ocupada com texto final único, delegado capturado (subprocesso e no processo, stdout+stderr) com motivo real preservado sem JSON e saída do consumidor (UI/logging/demora/coleta) restaurada; aviso relevante limpo (ANSI/query/token/barra/JSON fora, transitório de tentativa fora) dobrado no `[ AVISOS ]` do resumo, nome de cada faixa avulsa sob o agregado, parcial/falha com motivo real e instrução de retry preservados; banner `progress` continua durante a execução. 24 testes novos de regressão (`test_atalho_resumo_unico.py`: faixa/álbum/playlist/vídeo, sequencial/paralelo, sucesso/parcial/falha/retry, portas dl/@fila/fila baixar/retry/adicionar/delegado); suíte 1961 passed, cobertura 84,77% (piso 80, acima dos 84,75% da fatia anterior), Ruff/mypy/Vulture limpos; PyPI segue 0.5.11, sem PR/tag/release/PyPI, iPhone/a-Shell e conta real pendentes de validação do Eduardo; correção equivalente no qobuz é fatia própria (não editado aqui) | `tidal_dl/auxiliares/atalho.py`, `tidal_dl/ui/__init__.py`, `tidal_dl/ui/progress_tracker.py`, `tidal_dl/auxiliares/fila.py`, `tidal_dl/cli/__init__.py`, `tidal_dl/cli/commands.py`, `tidal_dl/configuracao/accent.py`, `tests/unit/test_atalho_resumo_unico.py`, `tests/unit/test_atalho.py`, `README.md`, `docs/IOS_ATALHO.md`, `docs/wiki/Fila-única.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-23 | **Modo retry da fila (desenho aprovado pelo Eduardo, sem lançamento, empilhado no Atalho-32):** `tidal-dl retry`/`fila retry`/`python3 -m tidal_dl.fila retry` baixam só os `.falhou` da fila única (ordem original, um por vez, nativo/delegado dono+perfil+flags, pendentes intocados, prontas puladas, completou sai, faltou continua falho com falta/motivo real e tentativas+1, uma passada); `retry N`, `--simular` só leitura, `--atalho` texto puro, sem falha `Nenhuma falha para repetir.` código 0, login/dono ausente com instrução e segue, ocupada sem mexer, Ctrl+C devolve a falho sem tentativa e órfão de retry volta a falho; banner `Retry i/N · nome`/`Retry · falta 1 faixa` ≤32 sem `Retry 1/1` (delegado com `ULTRA_DL_FILA_MODO=retry`), resumo `✓ Retry · 13/13 faixas` nome/novas/já estavam, JSON parcial mesmo com código 1 e 13/13 completo nunca vira falha; baixar indica `tidal-dl retry`, `repetir` continua sem baixar, `retry PASTA`/sem falho mantém sentinela; ponte/reserva com ultra-core 0.9.4 publicado (pin intacto), item JSON do núcleo preservado; testes novos `test_retry.py`; sem tag/release/PyPI, validação no aparelho pendente | `tidal_dl/auxiliares/fila.py`, `tidal_dl/auxiliares/atalho.py`, `tidal_dl/cli/__init__.py`, `tidal_dl/cli/commands.py`, `tidal_dl/ui/welcome.py`, `tests/unit/test_retry.py`, `docs/IOS_ATALHO.md`, `docs/wiki/Fila-única.md`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-23 | **Atalho em 32 caracteres (desenho aprovado pelo Eduardo, sem lançamento):** banner ≤32 Unicode, rotação 2,5 s com progresso como tela-casa, sem `Fila 1/1`/`Álbum 1/1`, nome com corte no meio, etapa de mapa curto (nunca linha crua), sequencial faixa atual + % e paralelo agregado/em voo por fase/última pronta/falhas via evento interno `faixa_fase` (só assinantes, sem NDJSON/hooks), espera/retry e travamento preemptando; parcial X/Y com nome/faixa/motivo curto no resumo e no JSON interno (`prontas`/`total`/`faltaram`/`parcial`), delegado agregado mesmo com código 1, nome aprendido gravado no item (campo `nome`, depois do motivo p/ leitor antigo) e no cache, `.falhou` + `repetir` só o que faltou; resultado só texto puro fechando os 10 vazamentos da suíte anterior (query no `link_curto`, `FORCE_COLOR` sem TTY, stderr do delegado no processo, `--progress-json`/`--events -` desligados no modo Atalho); ponte/reserva local compatível com ultra-core 0.9.4 publicado (pin intacto), paridade com o qobuz na mesma fatia; testes novos `test_atalho_32.py`; sem tag/release/PyPI, validação no iPhone/a-Shell real pendente | `tidal_dl/auxiliares/atalho.py`, `tidal_dl/auxiliares/fila.py`, `tidal_dl/auxiliares/events.py`, `tidal_dl/cli/__init__.py`, `tidal_dl/downloads/downloader.py`, `tidal_dl/ui/progresso_bytes.py`, `tests/unit/test_atalho_32.py`, `docs/IOS_ATALHO.md`, `docs/EVENTOS_E_HOOKS.md`, `docs/wiki/Fila-única.md`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-23 | **Testes do Atalho em texto puro (sem mudar produção, sem bump, sem publicar):** pedido do Eduardo (tudo que volta como resultado pro Atalho tem que vir em texto; testar antes de mudar), mesma fatia do ultra-core PR #51 vista do tidal -- novo `tests/unit/test_atalho_texto.py` com 47 testes (37 passando + 10 xfail strict de vazamento conhecido) caracterizando porta leve `python3 -m tidal_dl.fila adicionar|listar|nome|repetir|limpar|remover`, `tidal-dl fila ...` (incl. `baixar` vazia/ocupada), `dl --atalho @fila`, `dl LINK @fila`, `dl --atalho LINK`, delegação Qobuz capturada sem ecoar JSON do filho, sessão externa `ULTRA_DL_FILA_SESSAO`/`POSICAO`, `--atalho-json` interno só p/ o pai capturar (`--atalho` sozinho nem pede JSON ao dono; resumo final em texto), banner/andamento, home/`--version`/erros e códigos -- sem JSON cru, ANSI, caixa, traceback ou token/query no resultado; os 10 xfail nomeiam query via `link_curto` (adicionar/nome inválido, links que falharam, delegado sem nome), `FORCE_COLOR` colorindo a porta leve, stderr do dono na delegação no processo (rota a-Shell), `--progress-json`/`progress_json` do config e `--events -`/`events_file=-` do config imprimindo JSON/NDJSON junto do `--atalho`, evidência p/ a correção que o Eduardo decidir; produção intacta; sem tag/release/PyPI | `tests/unit/test_atalho_texto.py`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-23 | **Inspect: numpy presente mas falhando não derruba mais (bug a-Shell, sem lançamento):** reproduzido com numpy falso levantando o `TypeError` exato do dispatcher — escapava de `_checar_genuinidade` (só ausência degradava) e o comando saía "Não foi possível ler esse arquivo". Wrapper degrada qualquer exceção do cálculo p/ `disponivel=False` + motivo pt-BR; auditoria da mesma classe guardou também `--completo` do arquivo (`completar`) e da pasta (`verificar_integridade` por faixa): falha inesperada vira `ok=None` sem marcar corrompido, relatório/resumo/JSON saem. 2 testes novos (espectral quebrado painel+JSON; completo quebrado arquivo+pasta+JSON); sem config/dependência nova, sem tag/release/PyPI, validação no iPhone/a-Shell real pendente | `tidal_dl/auxiliares/inspect_cmd.py`, `tests/unit/test_inspect_completo.py`, `README.md`, `CHANGELOG.md`, `SKILL.md`, `docs/wiki/Inspect.md` |
| 2026-12-23 | **COMMENT com categorias/endereço fixo (desenho aprovado, sem lançamento):** ponte `tidal_dl/tags/comentario.py` consumindo `ultra_core.comentario` do ultra-core PR #45 quando presente e reserva local mínima testada com o 0.9.4 do PyPI (pin não sobe, mergeável sem publicar o núcleo); slots 01–08, cabeçalho só no painel, slot vazio colapsa, notas em 08, legado pelo slot com texto preservado, duplicata primeira, álbum Apple novo sem faixa descarta a antiga. Todos os caminhos por slot: download monta (`comentario_tecnico`) e re-download mescla sobre o arquivo preservando capa/letra/Apple/nota sem valor novo (paridade qobuz, antes sumiam), `tags` API preenche links/factual que faltam sem realegar qualidade sintética e offline idem, `--covers-only` troca 05/06 no lugar sem regravar só p/ reordenar, `lyrics` troca 07 FLAC/M4A/MP3 com nota em 08 e fragmento só-letra, inspect agrupado coluna fixa 17 e diff COMMENT cru agrupável. Decisão nova: `tags` retroativo força ordem canônica mesmo só reordenando, com teste exato (fora de ordem sem valor novo regrava canônico, 2ª execução sem mudança) em API e offline. 24 testes novos (incl. devin PR #141 rodadas 1-2: biblioteca mista Qobuz+Tidal preserva os dois links/link tag offline e na API, legado compacto `Letra:LRCLIB` e misto quebra+pipe não deixam fonte antiga), suíte local 1592 passed/3 skipped (core 0.9.4) e fatia verde também com o core novo via PYTHONPATH, Ruff/mypy (101 arquivos)/Vulture limpos; sem config/dependência nova (a-Shell intacto), sem tag/release/PyPI, conta real/iPhone/a-Shell pendentes | `tidal_dl/tags/comentario.py`, `tidal_dl/tags/metadata.py`, `tidal_dl/tags/tags_cmd.py`, `tidal_dl/tags/retro_journal.py`, `tidal_dl/letras/lyrics_cmd.py`, `tidal_dl/auxiliares/inspect_cmd.py`, `tidal_dl/auxiliares/inspect_data.py`, `tests/unit/test_comment_categorias.py`, `tests/unit/test_paridade_visual_links.py`, `tests/unit/test_retro_tags_album_genero.py`, `README.md`, `CHANGELOG.md`, `SKILL.md`, `docs/wiki/Tags-retroativas.md`, `docs/wiki/Inspect.md` |
| 2026-12-23 | **Organize: paridade reversa com os reforços devin do qobuz PR #95 (sem lançamento):** auditoria do tidal (PR #137) contra o qobuz PR #95 reproduziu 6 gaps reais — faixa symlink movida como faixa comum (entre volumes viraria cópia e o undo devolveria arquivo comum), atalho p/ faixa que moveria bloqueando só por conflito de destino duplicado (sem a regra de não quebrar o link; biblioteca por symlink idem), renomeação só de caixa bloqueada pelo atalho, `Scans`/`Artwork` com álbum próprio (inclusive só link) tendo a capa levada pelo álbum externo, ativo em `Disc 1/` recriando a pasta velha ao lado do `CD 01` canônico e cópia entre volumes direto no nome final via `shutil.move` (truncado em falha, sobrescrevendo em corrida, qualquer `OSError` caindo p/ cópia). Correções espelhando o qobuz: faixa link fica com aviso `sem_erro` (álbum parcial, capa fica, comando sai 0), link p/ faixa planejada bloqueia o álbum via `realpath` dos dois lados salvo `_so_muda_caixa` (volume que ignora caixa), fronteira de álbum aninhado vencendo o nome da subpasta de arte (MP4 indexado do tidal mantido), `destino_por_disco` p/ o ativo seguir as faixas, `_move_no_replace` só com fallback `EXDEV` copiando p/ temporário no destino e publicando integral sem sobrescrever (link+unlink, rename reconferindo onde link não existe) e origens indexadas por álbum; devin do PR achou mais 3 da mesma classe, corrigidos com teste: undo de diário legado entre volumes recriando o link (válido/quebrado) em vez de cópia do alvo, alvo com grafia diferente no APFS bloqueando por `samefile` e ativo de subpasta com vários discos ficando com aviso em vez de ir p/ o CD da última faixa; rodada 2 do devin: busca por grafia indexada (sem varrer faixas por atalho) e só a mesma entrada bloqueia (hardlink em outra pasta/nome não), com asserção de readlink tolerando prefixo estendido do Windows; rodada 3: índice/comparações em NFC (acento composto × decomposto no APFS); último caso de paridade, achado devin do qobuz PR #96 e reproduzido aqui: em volume sensível à caixa, entradas hardlink distintas que só diferem na caixa bloqueavam o álbum sem necessidade (`samefile` compara o arquivo, não a entrada) — a confirmação agora exige a mesma entrada (pai idêntico e nome do alvo ausente como entrada distinta na listagem), igual ao qobuz, com teste espelhado que pula em volume que ignora caixa; devin do PR de integração #142 achou a mesma confusão no destino ocupado (duas letras de caixa distinta abortavam e revertiam todos os álbuns) — destino só é livre se a entrada exata sai no plano de álbum não bloqueado (cascata incluída), com teste das duas letras + outro álbum seguindo; rodada 2: capa com a pasta só mudando de caixa no APFS (`alb`/`Alb`, mesmo nome) é a mesma entrada e não bloqueia, e as origens são indexadas uma vez (sem reconstruir por destino ocupado); rodada 3: undo de troca com a pasta só de caixa reconhece quem ocupa a origem pela mesma entrada e restaura as duas; rodada 4: idem para o nome da faixa em outra caixa no NTFS, sem aceitar hardlink distinto. Provados não aplicáveis/já corretos, com teste de paridade: destinos diferentes na mesma pasta e conflito só de caixa já bloqueavam sem mover capa, agregado multi-disco já gerava uma pasta só com qualidade mista real, e multi-disco achatado/prefixo configurável não existem no tidal (pasta de disco é a canônica do núcleo). 23 testes novos, suíte local 1603 passed, Ruff/mypy/Vulture limpos; sem config/dependência nova (a-Shell intacto), sem tag/release/PyPI/wiki publicar | `tidal_dl/biblioteca/library_organizer.py`, `tests/unit/test_organize_relacionados.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-23 | **Organize: relacionados faixa/álbum + pasta vazia (desenho aprovado, sem lançamento):** classificação dos movimentos (`tipo` faixa/relacionado_faixa/relacionado_album no plano/journal); da faixa pelo mesmo stem caixa-insensível (`.lrc`/`.txt`/`.missing.txt`/`.cue`/`.log`/`.nfo`/capa da faixa, sufixo original preservado — cue/log/nfo/capa não ficam mais órfãos nem com stem velho); do álbum só conhecidos (capa/canvas/sentinela/`.tidal-faixas.json`/report/booklet/tracklist/`*.missing.txt` indisponível/playlist/arte em Scans-Artwork) e só se a pasta inteira muda p/ destino único, preservando subpastas e ativos do pai no multi-disco; desconhecido/lixo de SO (`.DS_Store`/`Thumbs.db`/`.part`/`.tmp`), symlink, álbum aninhado e raiz da biblioteca ficam com aviso mantendo a pasta (decisão do Eduardo; antes a varredura movia tudo); pasta esvaziada pela execução + pais vazios até sem incluir a raiz removidos com `os.rmdir` revalidado (raiz/symlink/vazia pré-existente alheia nunca), dry-run lista que sumiriam/mantidas/avisos, resumo separa faixa × álbum e removidas/mantidas, journal registra `pastas_removidas`/`pastas_criadas` e undo recria origem + limpa destino vazio (journal antigo sem campos não apaga pasta); conflito de destino caixa-insensível e origem duplicada bloqueiam o álbum; 14 testes novos (5 do devin PR #137, incl. rodada 2: letra do MP4 indexado e álbum aninhado só-MP4; symlink quebrado no destino via lexists, capa reservada x Cover.flac, sidecar Unicode casefold, MP4 bruto do índice; previsão de pastas indexada, 300 álbuns×10 em 0,107s), suíte local 1526 passed, Ruff/mypy/Vulture limpos, prévia conferida em 40 colunas; sem config/dependência nova (a-Shell intacto), sem tag/release/PyPI, paridade do qobuz em fatia própria | `tidal_dl/biblioteca/library_organizer.py`, `tidal_dl/cli/commands.py`, `tests/unit/test_organize_relacionados.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-23 | **Login servidor no navegador ou QR em qualquer perfil (desenho aprovado pelo Eduardo, sem lançamento):** foto dele mostrou perfil novo + `login --device` caindo no assistente (etapa 2 Enter = PKCE, `--device` ignorado, login duplicado ao fim); reproduzido e corrigido isentando `login` do assistente de primeira vez. Ele pediu então, deslogado em qualquer perfil (padrão ou nomeado), escolher servidor no navegador igual ao qobuz ou QR: menu único `Perfil:`/`Conta:` no comando e na etapa 2 (+ pular), flags diretas `--navegador`/`--qr` (alias `--device`, exclusivas), já logado manter/trocar e flag avisando substituição, falha/Ctrl+C voltando ao menu, perfil novo que só logou retomando da etapa 3 sem repetir login. Servidor só `127.0.0.1:11112`: redirect loopback registrado captura sozinho; cliente embutido (redirect Android, sem registro loopback provado) abre página local com botão de autorizar + campo para colar a URL final na mesma sessão PKCE, token anti-injeção, sem logar código e sem prometer automático; porta ocupada/navegador que não abre/timeout 5 min caem para colagem no terminal sem recomeçar, Enter abre/`u` link/`v` menu, headless não abre nada. QR largo ≥64 com endereço+código e estreito só link+código mantidos. Devin do PR apontou e foi corrigido: sem INI respeitar `TIDAL_DL_DISABLE_KEYRING=1` e token só no cofre registrar a pasta do perfil. 1509 testes locais (3 skipped), Ruff/mypy/Vulture limpos, captura 40/80 colunas conferida; sem tag/release/PyPI, conta real/iPhone/a-Shell pendentes | `tidal_dl/api/auth.py`, `tidal_dl/auxiliares/assistente.py`, `tidal_dl/cli/__init__.py`, `tidal_dl/cli/commands.py`, `tidal_dl/ui/welcome.py`, `tests/unit/test_auth.py`, `tests/unit/test_cli.py`, `tests/unit/test_assistente.py`, `tests/unit/test_paridade_visual_links.py`, `tests/unit/test_perfil.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-23 | **Retroativo de tags agrupado por álbum + gênero posto (desenho aprovado, sem lançamento):** pré-varredura de IDs (faixa resolvida com cache por chave reaproveitado), exibição por álbum uma vez só com pool paralelo bufferizado, painel `ÁLBUM` Título/Artista/Tipo/Faixas N de M/Gênero+fonte/Capa reaproveitada com aviso único (estreito <60 painel curto, conferido em 40 colunas), posição `[01/12]`/`[CD1 01/10]`, grupo `SEM ID DO TIDAL`, erro dentro do álbum, `--limit` antes de agrupar, resumo com Álbuns e gênero posto (X Tidal, Y Apple); gênero da cadeia faixa Tidal -> álbum Tidal -> Apple substitui o existente conforme o `multi_tags` (FLAC/MP3 `TCON` v2.4/M4A `©gen` separados × texto único), vazio nunca apaga, sentinela incl. `Unknown` sai, `no_genre_tag` remove, `--covers-only` intocado com painel, offline/sem ID converte o existente sem painel/busca e o bug `GENRE=["Rock, Pop"]` multi foi corrigido nos dois sentidos; doc do a-Shell (holzschu/a-shell) conferida, sem dependência nova; 27 testes novos, suíte local 1553 passed, Ruff/mypy/Vulture limpos; sem tag/release/PyPI, conta real/iPhone/a-Shell pendentes | `tidal_dl/tags/tags_cmd.py`, `tidal_dl/api/genre_lookup.py`, `tidal_dl/tags/metadata.py`, `tidal_dl/ui/welcome.py`, `tidal_dl/cli/commands.py`, `tests/unit/test_retro_tags_album_genero.py`, `tests/unit/test_paridade_retro_qobuz271.py`, `README.md`, `CHANGELOG.md`, `SKILL.md`, `docs/wiki/Tags-retroativas.md` |
| 2026-12-23 | **Desempenho nos outros modos (sem lançamento):** sessão de leitura local (`tags/sessao.py`, ponte compatível com o ultra-core 0.9.4 publicado: um parse entrega tags/capas/duração/MD5/qualidade real, equivalência testada com o núcleo em FLAC/MP3/M4A) aplicada a tags retroativo (pré-varredura reaproveitada com assinatura, dimensões de capa sem reter bytes, índice de faixas do álbum), lyrics (snapshot/gravação/estado depois na mesma sessão, dedup de rede da mesma faixa incluindo negativo), inspect (um parse, pasta paralela limitada, `--completo` decodifica uma vez só integridade+volume), relatório/duplicates/sync-db (um parse; `--por-isrc` um walk/parse; sync-db cache de ISRC sem sleep repetido), staging do download (qualidade+COMMENT numa abertura, sem probe final redundante) e `--tag-only` sem O(N²) (índice por álbum + dedup em lote). Sync-playlist remove órfãos de links em lote e casa sem tag por índice ISRC/(título,artista); índice `.tidal-faixas.json` em memória com flush em lote/fim; progresso retroativo append-only com compactação (crash/linha rasgada preserva resume); fila adiciona/reivindica/nomeia em lote sem reler por item; cache de pasta do álbum por `album_id`, listdir/sentinela/identidade por assinatura e relatório de download com coalescência real concorrente; inventário único da biblioteca para library review/cleanup (fora do event loop)/doctor (catálogo e sentinelas do núcleo mantêm o walk deles, sem API de injeção no 0.9.4); watch incremental (mtime de pastas + arquivos quentes + fatia rotativa, lyrics só nos alterados); duplicates com destino indexado e diário append-only antes de mover (undo após crash); SQLite em lote no dedup (ponte local com feature detection) e favoritos com `upsert_albums` em blocos. Sem mudança visual/de fluxo, sem config/dependência nova (a-Shell conferido: só biblioteca padrão, escrita nas pastas configuradas); sem tag/release/PyPI. | `tidal_dl/tags/sessao.py`, `tidal_dl/biblioteca/inventario.py`, `tidal_dl/downloads/downloader.py`, `tidal_dl/tags/tags_cmd.py`, `tidal_dl/letras/lyrics_cmd.py`, `tidal_dl/auxiliares/inspect_cmd.py`, `tidal_dl/auxiliares/inspect_data.py`, `tidal_dl/auxiliares/fila.py`, `tidal_dl/auxiliares/watcher.py`, `tidal_dl/auxiliares/doctor.py`, `tidal_dl/playlists/sync_playlist.py`, `tidal_dl/biblioteca/db.py`, `tidal_dl/biblioteca/duplicates_cmd.py`, `tidal_dl/biblioteca/identidade.py`, `tidal_dl/biblioteca/library_cmd.py`, `tidal_dl/biblioteca/library_cleanup.py`, `tidal_dl/biblioteca/library_report.py`, `tidal_dl/biblioteca/sync_db.py`, `tidal_dl/biblioteca/favorites_sync.py`, `tidal_dl/nucleo/core.py`, `tidal_dl/tags/retro_journal.py`, `tidal_dl/tags/metadata.py`, `tidal_dl/compatibilidade/plataforma.py`, `tests/unit/test_desempenho_outros_modos.py`, `README.md`, `CHANGELOG.md`, `SKILL.md`, `docs/wiki/Tags-retroativas.md`, `docs/wiki/Inspect.md` |
| 2026-12-22 | **Release 0.5.11 preparada:** bump 0.5.10 → 0.5.11 reunindo só o que entrou depois da tag v0.5.10 publicada (PR #134: backup no contrato do qobuz `config.ini.backup.ini` com sufixo sem sobrescrever, redação de proxy/webhook/ntfy/continuação recuada/separador `:`, corte multibyte curto sem `ValueError` descendo a 4 caracteres, extensão de mídia preservada no limite, corte distinguindo pasta de arquivo e pasta abreviada sem consumir o orçamento da faixa); `[Unreleased]` movido para a seção datada 0.5.11 do CHANGELOG; pin `ultra-core>=0.9.1,<0.10` mantido sem subir o piso para o núcleo seguinte (ainda fora do PyPI nesta fatia) e degradação documentada; README sem versão fixa (badge dinâmico do PyPI), `requirements.txt` sem versão do pacote; edição via conector GitHub (clone bloqueado pela verificação de segurança), validação pela CI do PR; sem tag/release/PyPI nesta fatia — lançamento posterior, núcleo primeiro | `tidal_dl/__init__.py`, `CHANGELOG.md`, `SKILL.md`, `wiki-temp/Home.md` (branch `wiki-publicacao-temp`, sem publicar) |
| 2026-12-22 | **Paridade cross-platform com o núcleo 0.9.3 (espelho do qobuz PR #93, sem lançamento):** auditoria achou 0 PRs/issues abertos e CI do head da master verde (PR #133, 12 success + 3 skipped macOS/dependabot); a ponte já era local em `ajustar_caminho_total`/`backup_sem_segredos` (sem o travamento multibyte do qobuz), mas o backup usava nome do núcleo (`config-backup-<carimbo>.ini`) e não redigia `proxy` -- agora contrato do qobuz (`config.ini.backup.ini`, sufixo ` (2)` sem sobrescrever, destino explícito ocupado segue `FileExistsError`, redação proxy/webhook/ntfy/continuação com recuo maior/separador `:`), testes espelhados (multibyte não trava, nome/sufixo, proxy, continuação recuada legível, dois-pontos) e cabeçalho da ponte atualizado do 0.9.2 vencido p/ o 0.9.3; MusicBrainz (sem teste de throttle próprio; shim reexporta o limitador do núcleo) e LRC bilíngue (sem equivalente ao teste do qobuz) conferidos sem quebra; versão 0.5.10 e pin intactos, sem tag/release/PyPI, wiki-temp atualizada sem publicar | `tidal_dl/compatibilidade/plataforma.py`, `tests/unit/test_cross_platform_tidal.py`, `CHANGELOG.md`, `SKILL.md`, `README.md`, `docs/CROSS-PLATFORM.md`, `docs/wiki/Cross-platform.md`, `wiki-temp/` (branch `wiki-publicacao-temp`) |
| 2026-12-22 | **Pendências da auditoria final fechadas na 0.5.10 (sem lançamento):** tradução automática, canvas, pasta só com o artista principal e QR de login saíram do `[Unreleased]` (onde entraram depois do bump) para a seção 0.5.10 do CHANGELOG (subseções Adicionado/Alterado/Corrigido fundidas, sem duplicar `### Adicionado`); `requirements.txt` sincronizado com o `pyproject.toml` (faltavam `httpx[http2,socks]`, `segno` e `packaging`) com teste de sincronia novo em `test_versao_sincronia.py`; pin `ultra-core>=0.9.1,<0.10` mantido sem subir o piso e degradação documentada no README (tradução automática só tem efeito com o ultra-core novo; com o 0.9.2 do PyPI é tolerada sem erro e nada vai ao Google); README ganha o QR do login por dispositivo (tela larga QR+endereço+código, iPhone/estreita só endereço clicável+código); rótulo DESTINO sem pasta base registrado como pendência visual no `docs/maintenance/todo.md`, sem implementar (aguarda mockup aprovado); doc do a-Shell (holzschu/a-shell) conferida (segno/packaging Python puro via pip, sem impacto); 1480 testes locais, Ruff/mypy/Vulture limpos; sem tag/release/PyPI — 0.5.10 segue preparada, só lança quando o Eduardo disser | `CHANGELOG.md`, `requirements.txt`, `README.md`, `SKILL.md`, `docs/maintenance/todo.md`, `tests/unit/test_versao_sincronia.py` |
| 2026-12-22 | **Pasta só com o artista principal (sem lançamento):** desenho aprovado por Eduardo; `{album_artist}`/`{artist}` do `folder_format` = só o 1º `MAIN` da lista estruturada (`Album.artista_principal_pasta`), valendo p/ álbum, faixa avulsa, playlist como álbuns e pasta de vídeo do álbum; `organize` idem da tag (multivalorada = 1º valor, unida via `dividir_multi` do núcleo + `artists_with_comma` do config passado pelo CLI), arquivo/tags/créditos/relatório com todos, Tyler, The Creator intacto, compilação `Various Artists`, pasta existente não renomeia sozinha; 12 testes novos; sem tag/release/PyPI, versão 0.5.10 e pin intactos | `tidal_dl/api/models.py`, `tidal_dl/downloads/downloader.py`, `tidal_dl/biblioteca/library_organizer.py`, `tidal_dl/cli/__init__.py`, `tests/unit/test_artista_principal_pasta.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-22 | **Capa animada opt-in (canvas, sem lançamento):** desenho aprovado por Eduardo; `animated_cover=false` padrão (extras locais, get/set/completar/preferências), assistente `Capa animada: [ Não ] Sim` (preserva na reconfiguração, resumo mostra), flag `--animated-cover` liga-só; modelo lê `videoCover` do álbum (só string; formato inesperado ignorado) e a URL é a da CDN de vídeos do Tidal (`resources.tidal.com/videos/<uuid>/1280x1280.mp4`, mesmo desenho da capa); `_salvar_canvas` grava `canvas.mp4` uma vez por álbum (bytes em cache + trava por destino; álbum, faixa avulsa e playlist como álbuns agrupando por álbum; playlist comum não grava p/ não colidir nome), aviso único `CAPA ANIMADA: canvas.mp4 (uma vez no álbum)`, existente/variante de caixa nunca sobrescrito nem baixado, sem `videoCover` nada extra/sem erro, só MP4 com caixa `ftyp`, teto de 16 MiB do `_fetch_bytes`, falha rede/escrita vira aviso 1x por destino sem derrubar músicas, `cover.jpg`/embutida intactas; campo confirmado em biblioteca TIDAL mantida (tidalapi: `Album.video_cover`/`video()`), validação com conta real/iPhone pendente; 212 testes novos, suíte local 1466 passed + 1 falha pré-existente do venv (doctor sem brotli, igual na master limpa), Ruff/Vulture limpos, mypy só o `h2` ausente do venv; sem tag/release/PyPI, versão 0.5.10 e pin intactos | `tidal_dl/api/models.py`, `tidal_dl/auxiliares/utils.py`, `tidal_dl/configuracao/`, `tidal_dl/auxiliares/assistente.py`, `tidal_dl/cli/`, `tidal_dl/downloads/downloader.py`, `tests/unit/test_canvas.py`, `tests/unit/scenario.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-22 | **Workflows mínimos colados + modelo ci-colavel ressincronizado (sem lançamento):** Eduardo colou os 10 workflows mínimos entregues (`tests.yml`, `tests-crossplatform.yml`, `qualidade.yml`, `docker.yml`, `build.yml`, `ruff.yml`, `canary.yaml`, `pypi.yml`, `ruff-autofix.yml`, `publicar-wiki.yml`; commits `4becdbb`..`b356d85` na `master`), conferidos byte a byte contra os arquivos entregues (blob SHA idêntico nos 10); só concurrency/timeout/cache/instalação/artefatos mudaram, sem mudar check, trigger, matriz, `runs-on` nem gate, macOS só semanal/manual. O modelo `docs/ci-colavel/tests-crossplatform.yml` foi ressincronizado byte a byte com o ativo (era 6451 bytes, ativo 6971: sem pytest-cov/coverage, pisos `pytest>=8`/`pytest-randomly>=3.15` espelhando o extra `dev`, sem atualizar o pip, JUnit só na falha por 7 dias) e o README do `ci-colavel` foi corrigido (macOS semanal/manual, JUnit só na falha, jobs esperados em PR/push x manual/semanal); `.github/workflows/` não foi tocado por este PR | `docs/ci-colavel/tests-crossplatform.yml`, `docs/ci-colavel/README.md`, `SKILL.md` |
| 2026-12-22 | **Tradução automática opt-in (parte do programa, sem lançamento):** `lyrics_auto_translation=false` padrão (extras locais, get/set/completar/preferências com aviso), assistente `[ Não ] Sim` com aviso Google Tradutor web não oficial/linhas ao Google/só sem humana (preserva na reconfiguração, letras desligadas desliga), flag `--lyrics-auto-translation` nos downloads e no retroativo; `OpcoesLetra` construído como sempre + `object.__setattr__` (núcleo publicado 0.9.2 frozen sem o campo tolerado, efeito depende do ultra-core novo); COMMENT marca `tradução automática`; retroativo só troca automática por bilíngue humana, nunca rebaixa/apaga com vazio; 1435 testes locais, Ruff/mypy/Vulture limpos; sem tag/release/PyPI, versão 0.5.10 e pin intactos | `tidal_dl/configuracao/settings.py`, `tidal_dl/auxiliares/assistente.py`, `tidal_dl/cli/`, `tidal_dl/letras/`, `tidal_dl/tags/metadata.py`, `tidal_dl/downloads/downloader.py`, `tests/unit/test_traducao_automatica.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-22 | **Release 0.5.10 preparada:** bump 0.5.9 → 0.5.10 reunindo o acumulado desde a 0.5.9 (cross-platform Windows/macOS/Termux, `--so-videos` com remux TS→MP4 em Python puro, correções Windows, docs vencidos, pacotes PyPI prioridade 1+2, QR segno no login e macOS só semanal/manual); CHANGELOG fechado em 2026-12-22; pin `ultra-core>=0.9.1,<0.10` aceita o ultra-core 0.9.3; sem tag/release nesta fatia | `tidal_dl/__init__.py`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-22 | **Pacotes PyPI prioridade 1+2 + QR segno + macOS semanal:** `httpx[http2,socks]`, `segno` (QR login dispositivo só tela larga, desenho aprovado; estreita só endereço/código), `packaging` no update, extra `enhanced` aiolimiter e ponte `auxiliares/utilidades.py` (núcleo>pacote>reserva) p/ limitador API, trava nomes fila e largura; modelo ci-colavel sincronizado com ativo colado (macOS só semanal/manual); 1411 testes locais, Ruff/mypy/Vulture limpos; sem publicação | `pyproject.toml`, `tidal_dl/auxiliares/utilidades.py`, `tidal_dl/auxiliares/assistente.py`, `tidal_dl/rede/net.py`, `docs/ci-colavel/`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-22 | **Fila no Windows + cabeçalho cross-platform + docs vencidos (PRs #121/#122):** PR #121 corrigiu a ordem da fila no Windows (`time.time_ns()` com resolução de ~15 ms empatava links adicionados em seguida e o UUID desempatava ao acaso; o nome novo fica estritamente um passo acima do maior instante já na pasta, em `adicionar` e no falho registrado, arquivo alheio não derruba a adição; mesma correção do qobuz, só biblioteca padrão, a-Shell intacto; suíte em 1407 testes sobre o ultra-core 0.9.2 do PyPI, cobertura 82,45%); PR #122 corrigiu o cabeçalho vencido do modelo `docs/ci-colavel/tests-crossplatform.yml` (dizia "enquanto não colar, ele NÃO roda", mas o workflow está ativo desde 2026-12-21) — modelo e ativo idênticos no conteúdo que roda, falta o Eduardo colar só o cabeçalho de comentário no workflow ativo para voltar a ficar byte a byte (o app não grava em `.github/workflows/`; nenhum job muda); esta fatia corrige os docs que ficaram vencidos depois do #122 (`docs/CROSS-PLATFORM.md` e README com a ressalva modelo × ativo, §4/registro deste SKILL, `docs/wiki/Inspect.md` sincronizado com a wiki-temp sem perder o detalhe do COMMENT legado MP3, fonte `docs/wiki/Cross-platform.md` atualizada) e a branch `wiki-publicacao-temp` ganha a página `Cross-platform.md` (23 arquivos em `wiki-temp/`, link no `_Sidebar` e na Home, base `master` `d216765`/PR #122) **sem rodar o workflow de publicação**; sem publicação | `SKILL.md`, `docs/CROSS-PLATFORM.md`, `README.md`, `CHANGELOG.md`, `docs/wiki/Inspect.md`, `docs/wiki/Cross-platform.md`, `wiki-temp/` (branch `wiki-publicacao-temp`) |
| 2026-12-21 | **CI Windows/macOS ativo + correções dos runners:** workflow `tests-crossplatform.yml` colado/ativado (`windows-latest`+`macos-latest`, 3.10/3.13) e modelo `docs/ci-colavel/` sincronizado byte a byte (`macos-latest`, `-ra --tb=short`, `always()`); conftest guarda o input real por plataforma (`Win32Input` no Windows — vt100 tem `assert sys.platform != "win32"` e derrubava a coleta; `Vt100Input` nos POSIX/iOS, a-Shell intacto c/ doc holzschu conferida); `resolver_executavel` local espelha o núcleo (`.exe` minúsculo antes de `.EXE`, `PATHEXT` filtrado pela lista segura — APFS/NTFS devolvia caixa errada); teste `Cover.JPG` confere listagem exata em vez de `exists(cover.jpg)`; rodada 2 dos runners: duplicates com tmp longo do macOS, chmod 600 só POSIX nos testes, `.m3u8` sempre com `/`, lista de URLs ANSI/BOM sem `UnicodeDecodeError`, config iOS sem duplicar `Documents`, testes de separador/shell por sistema; sem publicação | `tests/conftest.py`, `tidal_dl/compatibilidade/plataforma.py`, `tests/unit/test_cross_platform_tidal.py`, `tests/unit/test_cover_sol.py`, `docs/ci-colavel/`, `docs/CROSS-PLATFORM.md`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-21 | **Bugs restantes capa/COMMENT (com conferência da doc do a-Shell):** reproduzidos `--so-videos` sobrescrevendo `cover.jpg` personalizado, `OSError` da capa solta derrubando álbum vídeos/normal (e cada faixa na playlist como álbuns) e COMMENT legado MP3 ` \| ` + linha da letra impedindo separar o link clicável (valor saía `https://... \|`); regra única `Downloader._salvar_cover_sol` nos 4 fluxos (existente nunca sobrescrito, incl. variante de caixa `Cover.JPG` do filesystem iOS/Windows e symlink; `OSError` vira aviso 1x por destino com trava por destino), `destrinchar_comentario` separa ` \| ` antes de rótulo conhecido em qualquer linha (o ` \| Solicitada: org` interno fica) e `link_do_arquivo` usa o mesmo destrinchamento; documentação oficial do a-Shell conferida no GitHub (holzschu/a-shell, README: só grava em `~/Documents/`, `~/Library/`, `~/tmp/`, env aponta p/ `~/Documents/`, `pip` só Python puro, Python 3.13) — sem dependência nova, só stdlib, nada fora das pastas configuradas; docs/wiki atualizadas, confirmação no aparelho real pendente; sem publicação | `tidal_dl/downloads/downloader.py`, `tidal_dl/auxiliares/inspect_data.py`, `tests/unit/test_cover_sol.py`, `tests/unit/test_paridade_visual_links.py`, `README.md`, `CHANGELOG.md`, `SKILL.md`, `docs/wiki/Inspect.md` |
| 2026-12-21 | **Correções devin-ai PR #116:** `--so-videos` de álbum com fluxo próprio só na raiz de vídeo (pasta/sentinela de áudio intactas, pendências do `retry` preservadas, raiz de áudio nem criada); `sync-favorites` sem `--so-videos` no parser + guarda na chamada direta (não marca completo só com clipes); remux TS falha p/ ffmpeg com áudio não-AAC-ADTS (LATM/AC-3/DTS/MP2/MP3/privado) ou trilhas repetidas, sem MP4 mudo; clipe repetido em playlist/álbum só-vídeos = um job por ID reaproveitado + trava por vídeo nos demais fluxos; rodada devin-ai do PR: nem calcula a pasta de áudio e `cover.jpg` solto vai p/ a pasta de vídeos; sem publicação | `tidal_dl/downloads/downloader.py`, `tidal_dl/downloads/ts_mp4.py`, `tidal_dl/cli/commands.py`, `tidal_dl/biblioteca/library_cmd.py`, `tests/unit/test_so_videos_ts_mp4.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-21 | **Cross-platform (adoção do ultra-core PR #34 sem publicar o núcleo):** ponte `compatibilidade/plataforma.py` delega à API nova do núcleo quando presente e aplica a mesma regra local enquanto o PyPI só tem 0.9.2 sem `ultra_core.plataforma` (pin intacto); pastas nativas sem platformdirs (iOS mantém `~/Documents/tidal-dl`), destino Termux no Download compartilhado, expansão `%VAR%`/`$VAR`, parse Windows/PATHEXT, UTF-8/VT na partida, orçamento 255 bytes/260 total + colisão caixa/NFC-NFD ` (2)` em pasta/arquivo final, OSC 8 delegando ao `hiperlink` do núcleo quando presente, `completion powershell`, `hooks exemplos`, `doctor --completo`, `config backup`/`exportar` sem segredos, notificação opt-in, SIGTERM 143, `--sem-videos`/`--abrir-pasta`, workflow colável Windows/macOS em `docs/ci-colavel/` (não roda até colar); simulação em teste no Linux, aparelho real pendente; sem publicação | `tidal_dl/compatibilidade/plataforma.py`, `tidal_dl/auxiliares/utils.py`, `tidal_dl/downloads/downloader.py`, `tidal_dl/cli/__init__.py`, `tidal_dl/cli/commands.py`, `tidal_dl/auxiliares/completion.py`, `tidal_dl/auxiliares/doctor.py`, `tidal_dl/ui/links.py`, `tests/unit/test_cross_platform_tidal.py`, `docs/CROSS-PLATFORM.md`, `docs/ci-colavel/`, `docs/wiki/Cross-platform.md`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-21 | **`--so-videos` + vídeo TS sempre MP4:** flag de seleção (álbum/playlist/artista só vídeos, músicas ignoradas, álbum não entra no banco de completos, cabeçalho avisa); remux TS->MP4 em Python puro (`downloads/ts_mp4.py`, demux TS/PES, H.264 Annex B->avcC, AAC ADTS->esds, sem re-encode) independente de ffmpeg/`--remux`, ffmpeg plano B, falha honesta sem `.ts` final nem sidecar; validado com TS real gerado localmente (ffprobe/decode) e testes sintéticos; sem publicação, conta real/iPhone pendentes | `tidal_dl/downloads/ts_mp4.py`, `tidal_dl/downloads/downloader.py`, `tidal_dl/cli/commands.py`, `tidal_dl/configuracao/settings.py`, `tidal_dl/api/__init__.py`, `tests/unit/test_so_videos_ts_mp4.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-21 | **Release 0.5.9 preparada:** bump 0.5.8.5 → 0.5.9 reunindo o acumulado desde a 0.5.8.5 (pool/backpressure, paridade visual, COMMENT/links, desempenho em duas fatias, capa reutilizada com aviso único, canário sem conta, autocorreção de container iOS, `accent_color` nomeado); CHANGELOG fechado em 2026-12-21; pin `ultra-core>=0.9.1,<0.10` já aceita o ultra-core 0.9.2 publicado; sem tag/release nesta fatia | `tidal_dl/__init__.py`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-21 | **Rótulo da capa reutilizada:** álbum/playlist agrupada avisam uma vez que a capa do álbum é reutilizada em todas as faixas, sem repetir capa Apple/Tidal por faixa; avulsa mantém rótulo; reuso real já era 1 busca/download por álbum; 3 testes | `tidal_dl/downloads/downloader.py`, `tests/unit/test_capa_rotulo.py`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-21 | **COMMENT destrinchado + LINKS um link só no retângulo:** inspect tira o COMMENT de OUTRAS TAGS e mostra painel `COMMENT` próprio (mesma largura dos vizinhos; cada parte na sua linha, rótulo em accent, valor padrão, link com rótulo na linha anterior e URL recuada quebrando visualmente dentro da caixa; `inspect_data.destrinchar_comentario` separa também COMMENT colapsado numa linha pelos rótulos conhecidos); `ui/links.py` monta o retângulo sem vazar nem crescer — URL partida em segmentos visuais dentro da caixa, bordas intactas, cada segmento OSC 8 para a URI inteira com o mesmo `id` (correção da foto do qobuz PR #76: nada de URL fora do retângulo), largura do Painel (72; 48 no login); sem cor/espelho o fallback copiável segue igual; matriz 40/72/80 com/sem cor; confirmação do toque em cada segmento no iPhone/a-Shell pendente; sem publicação | `tidal_dl/ui/links.py`, `tidal_dl/ui/__init__.py`, `tidal_dl/auxiliares/inspect_cmd.py`, `tidal_dl/auxiliares/inspect_data.py`, `tidal_dl/auxiliares/assistente.py`, `tests/unit/test_paridade_visual_links.py`, `README.md`, `CHANGELOG.md`, `SKILL.md`, `docs/wiki/Inspect.md` |
| 2026-12-21 | **Desempenho dos downloads paralelos (auditoria 2026-12-20, itens 1–10):** HLS de vídeo em janela paralela ordenada (`segment_workers`, mesmo orçamento do DASH; AES/escrita em `to_thread`, lock por chave AES, aborto cancela em voo); prefetch de letra/gênero junto ao download consumido no pós (árvore na mesma ordem, cancelado em falha, candidata da engine de letras thread-local); gênero/capa/numeração da largada em `gather` (álbum/avulsa/playlist); locks por chave nos caches álbum/capa/faixas; escrita BTS/DASH buffer 1 MiB em thread (retomada só do gravado, prefixo gravado na queda), partes BTS sem polling, segmento sem cópia; gate adaptativo com pipeline começa em `workers`; httpx `limites_conexoes(max_workers)` até 32/16; capa Tidal streaming com teto 16 MiB; classifiers 3.14/3.15; benchmark offline `tools/benchmark_desempenho.py` (antes HLS série 3,017 s → depois janela 6 0,515 s, 5,9×; modelo letra 2,004→1,204 s, 1,7× — latência simulada, não promessa); 12 testes novos (desempenho + regressão argparse 3.14/3.15: `%` literal no help do `--auto` derrubava o parser no argparse novo, escape `%%` + expansão nos painéis próprios; devin-ai #109: falha parcial de escrita trunca ao confirmado e vigia pulsa por chunk HLS), 1306 no total, cobertura 82,20%, matriz local 3.12/3.14/3.15 verde; sem publicação, validação iPhone/conta real pendente | `tidal_dl/downloads/hls.py`, `tidal_dl/downloads/downloader.py`, `tidal_dl/letras/lyrics.py`, `tidal_dl/rede/net.py`, `tidal_dl/nucleo/core.py`, `tidal_dl/cli/__init__.py`, `tools/benchmark_desempenho.py`, `tests/unit/test_desempenho_paralelo.py`, `pyproject.toml`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-21 | **Desempenho, segunda fatia:** executores dedicados escrita/pós/scan (8/8/4, `auxiliares/executores.py`, contexto preservado, `mapear_scan` em janela); janela DASH/HLS com escritora separada e orçamento de bytes prontos (~32 MiB total, mín. 8 MiB/faixa, estimativa dos em voo pela média; prefixo gravado antes do erro, retomada igual); capa por tipo (álbum 1x, playlist agrupa por álbum com tarefa compartilhada, avulsa só a dela), HEADs em paralelo + streaming do maior que couber em 16 MiB com aborto no teto (sem descartar corpos em série; fallback GET sem stream); pré-checagem já-existe antes de capa/gênero (cover.jpg faltando e --verify-download buscam); semáforo auxiliar (letra/gênero/MB/capa playlist) e vídeo nos semáforos rede/pós; prefetch do próximo álbum (lote/discografia, erro na vez dele); pós num job só (probe→tags/capa 1 gravação→.lrc→probe final, qualidade real intacta); histórico SQLite em lote, sync-db janela+lote, favoritos 1 thread, scan/duplicatas/identidade em janela, progresso retroativo e report coalescidos; barreira da largada mantida (remover mudaria o rótulo de capa na linha Baixando — aguardando aprovação visual); benchmark antes/depois: capa Apple 0,175 s/39,0 MiB→0,102 s/2,0 MiB, histórico 200 0,071→0,002 s, progresso retro 300 0,109→0,010 s, scan 80×5 ms 0,408→0,111 s, próximo álbum modelo 1,805→1,304 s; 1334 testes, cobertura 82,33%; sem publicação | `tidal_dl/auxiliares/executores.py`, `tidal_dl/downloads/janela.py`, `tidal_dl/downloads/downloader.py`, `tidal_dl/downloads/hls.py`, `tidal_dl/apple/cover.py`, `tidal_dl/api/genre_lookup.py`, `tidal_dl/nucleo/core.py`, `tidal_dl/biblioteca/historico.py`, `tidal_dl/biblioteca/sync_db.py`, `tidal_dl/biblioteca/favorites_sync.py`, `tidal_dl/biblioteca/duplicates_cmd.py`, `tidal_dl/biblioteca/identidade.py`, `tidal_dl/tags/retro_journal.py`, `tidal_dl/tags/tags_cmd.py`, `tools/benchmark_desempenho.py`, `tests/unit/test_desempenho2.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-20 | **Canário da API (paridade com o qobuz):** `tools/canary_check.py` sem conta confere `device_authorization` (campos que `login_device` lê) + URL PKCE; `tools/canary_check_busca.py` com sessão via ambiente (`TIDAL_ACCESS_TOKEN`/`TIDAL_REFRESH_TOKEN`+`TIDAL_USER_ID`, token nunca impresso) confere `sessions`, `search/albums`, `albums/{id}`, `albums/{id}/items` e presença de `manifest`/`audioQuality` no playback, sem baixar; token expirado distinguido de mudança de formato, rotação de refresh avisada sem valor; workflow diário `canary.yaml` com e-mail na falha pronto p/ o dono colar (app sem permissão de Workflows), secrets `TIDAL_*`/`EMAIL_*` dele; testes offline em `test_canary.py`; sem publicação | `tools/canary_check.py`, `tools/canary_check_busca.py`, `tests/unit/test_canary.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-20 | **Canário sem conta no padrão:** workflow agendado só `canary_check.py`, sem `user_id`/token/secrets de sessão; camada com sessão opcional fora do padrão, pula código 0 sem sessão; workflow atualizado pronto p/ colar | `tools/canary_check_busca.py`, `tests/unit/test_canary.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-20 | **Links sem cor copiáveis (paridade pós-merge com o qobuz PR #74):** sem cor/TTY (`--no-color`/`NO_COLOR`/pipe) ou com o espelho do Atalho ligado, `linhas_painel_links` devolve rótulo + URL inteira numa linha só, fora do retângulo (antes: URL segmentada dentro da caixa no inspect/`--abrir` sucesso, não-copiável, e caixa+integral duplicada no login/erro do `--abrir` via `copiavel=True`, parâmetro removido); com OSC 8 o painel segmentado clicável segue igual; espelho também bloqueia o OSC 8; testes 40/80 (sem cor, espelho, inspect, login, `--abrir`); sem publicação | `tidal_dl/ui/links.py`, `tidal_dl/auxiliares/inspect_cmd.py`, `tidal_dl/auxiliares/assistente.py`, `tests/unit/test_paridade_visual_links.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-20 | **Paridade visual aprovada (config/inspect/auth):** `config set` igual ao qobuz (painel `OPÇÃO ALTERADA` Opção/Antes/Agora em accent, sem linha verde solta; trocar `accent_color` já mostra o painel na cor nova), `preferencias` no painel `PREFERÊNCIAS SALVAS`, `completar`/`perfis` no Painel com divisórias do qobuz; inspect com painel `LINKS` dentro do retângulo, rótulos legíveis (Faixa/Álbum/Artista no Tidal, Faixa na Apple Music) e link como linha lógica única clicável via OSC 8 mesmo quebrando visualmente, sem quebra/espaço na URL (trechos concatenam na URL exata, alvo OSC 8 íntegro, controle/espaço sanitizados, sem cor = sem OSC 8); URL do login PKCE/dispositivo e `inspect --abrir` sucesso/erro no mesmo painel, sem URL solta; doctor com respiro final do qobuz; fila segue texto puro do Atalho (igual ao qobuz, auditado e mantido) e `config show` segue nos dois painéis testados (banco/catálogo); ponte local documentada `tidal_dl/ui/links.py` até o ultra-core publicar a primitiva de painel de links (remover e trocar a origem, desenho igual); testes em 40/80 colunas capturando a saída; sem publicação | `tidal_dl/ui/links.py`, `tidal_dl/ui/__init__.py`, `tidal_dl/cli/__init__.py`, `tidal_dl/auxiliares/inspect_cmd.py`, `tidal_dl/auxiliares/assistente.py`, `tidal_dl/auxiliares/doctor.py`, `tests/unit/test_paridade_visual_links.py`, `tests/unit/test_config_preferencias.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-20 | **`accent_color` nomeado não bloqueia:** reproduzido `accent_color = red` (e inválido) derrubando login/`config show`/`config set` com código 2 (`ErroConfig` da tabela do ultra-core 0.9.1, que só aceita `R;G;B`, via `settings.from_config`) e a home degradando em silêncio p/ o azul-aço; correção local `configuracao/accent.py` (ponte até o núcleo aprender nomes): nome básico EN/pt-BR sem acento/caixa vira o RGB da cor e é aplicado (boot `ui/color.py`, `from_config` antes da tabela sem reescrever o arquivo, `validate`, `ui.configure`, home/`-sc`/`--help`), inválido vira cor padrão com aviso uma vez no stderr (JSON limpo) + `WARN` no doctor, `config set` com nome grava `R;G;B` canônico e inválido explícito é erro 2 sem gravar; 36 testes novos em `test_accent_color.py`; sem publicação | `tidal_dl/configuracao/accent.py`, `tidal_dl/configuracao/settings.py`, `tidal_dl/ui/color.py`, `tidal_dl/ui/__init__.py`, `tidal_dl/cli/__init__.py`, `tidal_dl/cli/commands.py`, `tidal_dl/auxiliares/doctor.py`, `tests/unit/test_accent_color.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-20 | **Autocorreção de container iOS antigo (igual amazon PR #9/deezer PR #2):** reproduzido o caso real — `directory`/`video_directory` gravados com UUID de container antigo e sufixo `Documents/...` ficavam como estavam em memória e no `config.ini`, o download caía no fallback e o aviso de destino indisponível voltava toda execução; agora a leitura regrava uma vez como `~/Documents/...` preservando comentários/ordem (inclusive `[DEFAULT]` herdado sem cópia local, opções irmãs recuadas e continuações), segunda leitura não regrava, normalização remapeia o sufixo em memória (dry-run/config somente-leitura), destino externo (iCloud/Arquivos) realmente indisponível é preservado byte a byte com fallback só na operação, `--dry-run` não grava nada (`persistir=False` no download e no ramo offline) e falha ao gravar nunca bloqueia comando; 212 testes novos em `test_container_ios_antigo.py` (incl. 3 do review devin-ai do PR #103: valor multilinha regravado com continuação recuada, `doctor.resolve_directory` normalizado p/ o dry-run offline `TIDAL_DL_IOS_HOME` em subpasta sem confundir o container atual e base relativa sem duplicar no `doctor --fix`, container de outro app existente preservado e doctor/cleanup sem gravar não regravando o config); confirmação no iPhone/a-Shell real continua pendente; sem publicação | `tidal_dl/auxiliares/utils.py`, `tidal_dl/configuracao/settings.py`, `tidal_dl/cli/__init__.py`, `tests/unit/test_container_ios_antigo.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-20 | **mypy sem extras, furos restantes:** auditoria import a import dos opcionais (numpy/acoustid/keyring/platformdirs já com override; brotli não é importado pelo código) reproduziu 2 erros `import-not-found` de `cryptography` (`downloads/hls.py`) em venv só com núcleo+dev-full — o CI de qualidade instala o extra `video` e não via; overrides `ignore_missing_imports` p/ `cryptography.*` e `rapidfuzz.*` (este mascarado pela baseline `ignore_errors` de `fuzzy`, mantido limpo ao sair dela); PR #99 já mergeado com CI completo verde no head final (`8d34084`) e Devin limpo, correção em PR próprio, sem publicação | `pyproject.toml`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-20 | **Portões e qualidade:** Ruff de `E9,F` para `E,W,F,B,I` (só `E501` ignorado) com baseline corrigida sem mudar comportamento (imports ordenados, `zip(strict=False)` explícito, `l`/`lambda` atribuída, lambda do HLS via `partial` prendendo o segmento, E402 resolvido movendo imports); teste de sincronia de versão (`__version__` x SKILL.md x CHANGELOG x README); CHANGELOG reorganizado por evidência das tags (seções 0.5.8.4/0.5.8.5 datadas criadas, `[Unreleased]` só com o pós-0.5.8.5, incluindo namespaces da API v2); seção 4 e todo.md atualizados (1191 testes, cobertura 81,84%); workflows colados pelo dono na master em 2026-12-20 (app sem permissão de Workflows; conferidos byte a byte contra os preparados): qualidade com mypy/Vulture bloqueantes e comentário obsoleto corrigido, Dependabot minor/patch só após todos os checks verdes, PyPI reprovando release com tag divergente do `__version__`, changelog reutilizável do qobuz fixado por SHA (inherit mantido até o qobuz declarar `workflow_call.secrets`); merge autorizado pelo dono após a colagem, sem publicação | `pyproject.toml`, `tests/unit/test_versao_sincronia.py`, `CHANGELOG.md`, `SKILL.md`, `docs/maintenance/todo.md`, `tidal_dl/__init__.py`, `tidal_dl/configuracao/constants.py`, `tidal_dl/downloads/hls.py`, `tidal_dl/downloads/downloader.py`, `tidal_dl/nucleo/core.py`, `tidal_dl/letras/lyrics.py` |
| 2026-12-20 | **Auditoria pós-pool (testes/mypy/docs):** cenário falso da suíte desliga `check_storage` (estimativa >200 MiB derrubava `test_cabecalho_do_album_completo` em tmpfs pequeno; teste da checagem liga explicitamente) fixa `video_directory` no tmp e assistente com cwd temporário (testes gravavam `TIDAL Vídeos/`/`TidalDownloads/` na raiz do repo); overrides do mypy p/ extras opcionais com guarda (`keyring`/`platformdirs`) — mypy limpo sem extras e sem o erro permanente no CI de qualidade; versão do SKILL.md p/ 0.5.8.5 e todo.md sem itens já cumpridos; sem merge/publicação nesta fatia | `tests/unit/scenario.py`, `tests/unit/test_hooks_engine_lote3.py`, `tests/unit/test_ashell_eperm.py`, `tests/unit/test_cli.py`, `pyproject.toml`, `SKILL.md`, `CHANGELOG.md`, `docs/maintenance/todo.md` |
| 2026-12-20 | **Pool 0.9.1 sem proteções locais:** removidos o supervisor local do `run_limited` (`_FatalDoPool`, barreira de item novo, cancelamento da tarefa do pool e tradução de Ctrl+C/CancelledError que contornavam o pool 0.9.0); `run_limited` passa `is_fatal=_excecao_do_worker_eh_fatal` (sempre verdadeiro — falha comum já vira `TrackResult`/stats dentro do job; o que escapa, ex. `AuthenticationError`/`BrokenPipeError`/disco cheio, é fatal) ao `run_pool` do ultra-core 0.9.1, que executa o fail-fast nos caminhos TaskGroup (3.11+) e manual (3.10); ordem, árvore, limites/pipeline/adaptive, Ctrl+C (130) e exceções comuns por item intactos; dependência `ultra-core>=0.9.1,<0.10` (CI vermelho só na instalação até o núcleo 0.9.1 publicar no PyPI, ordem núcleo primeiro); casos fatais/cancelamento parametrizados nos dois caminhos + genérica com fila cheia, `SystemExit`, erro do iterável, fatal no gate adaptativo e predicado em `test_pool_backpressure.py`, 1186 no total, Ruff/mypy/Vulture limpos (validação local com o ultra-core corrigido instalado do clone); sem merge/publicação nesta fatia | `tidal_dl/downloads/downloader.py`, `tidal_dl/tags/tags_cmd.py`, `tidal_dl/letras/lyrics_cmd.py`, `tests/unit/test_pool_backpressure.py`, `tests/unit/test_visual_unificado.py`, `pyproject.toml`, `requirements.txt`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-20 | **Pool com backpressure (ultra-core 0.9.0):** downloads de álbum/playlist (`run_limited(items, worker, ...)` sobre `ultra_core.pool.run_pool`, jobs do álbum como `partial`, pipeline/adaptive preservados) e retroativos `tags`/`lyrics` migram de tarefa/coroutine por item + semáforo/gather p/ workers fixos + fila limitada; ordem, falha por faixa como resultado, exceção fatal cancelando o resto, Ctrl+C (130), limites e árvore intactos; dependência `ultra-core>=0.9.0,<0.10` (núcleo 0.9.0 publicado no PyPI antes, ordem núcleo primeiro; faixa estreita 0.x como sempre); review do PR #96 corrigido (Ctrl+C do worker relançado como `KeyboardInterrupt` no chamador nos caminhos TaskGroup e manual 3.10, erro de saída fatal parando a fila dos retroativos via `run_limited`); 12 testes novos em `test_pool_backpressure.py`, 1172 no total, Ruff/mypy/Vulture limpos; sem merge/publicação nesta fatia | `tidal_dl/downloads/downloader.py`, `tidal_dl/tags/tags_cmd.py`, `tidal_dl/letras/lyrics_cmd.py`, `tests/unit/test_pool_backpressure.py`, `tests/unit/test_downloader.py`, `tests/unit/test_hooks_engine_lote3.py`, `tests/unit/test_visual_unificado.py`, `pyproject.toml`, `requirements.txt`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-19 | **Organização por domínio e raiz:** API, Apple, auxiliares, biblioteca, configuração, downloads, letras, playlists, rede, tags e UI agrupados; imports planos preservados e pendências movidas para `docs/maintenance/todo.md` | subpacotes de domínio, aliases em `tidal_dl/`, `docs/maintenance/todo.md`, `tests/unit/test_package_layout.py`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-17 | **ReplayGain usa o resolvedor do doctor:** passa ao `ultra-core` o caminho que `encontrar_binario` procura no `PATH` e em `$APPDIR/bin`; distingue FFmpeg ausente de falha de medição e preserva tags; teste de regressão com caminho a-Shell | `tidal_dl/tags_cmd.py`, `tests/unit/test_replaygain_retroativo.py`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-17 | **ReplayGain local opcional:** `tags --calcular-replaygain` usa o analisador FFmpeg/EBU R128 do ultra-core para preencher GAIN/PEAK ausentes/zerados; valores válidos, dry-run e undo são preservados; dependência mínima `ultra-core>=0.8.2,<0.9`, publicada no PyPI antes desta integração | `tidal_dl/tags_cmd.py`, `tidal_dl/commands.py`, `tests/unit/test_replaygain_retroativo.py`, `README.md`, `CHANGELOG.md`, `pyproject.toml`, `requirements.txt`, `SKILL.md` |
| 2026-12-16 | **Apple reconhece álbuns do Tidal com vídeos:** retira `(Video Album)` apenas do título de busca e prova lista/contagem com faixas de áudio, não vídeos; cobre download, `tags` e gênero Apple com teste offline | `tidal_dl/apple_cover.py`, `tidal_dl/downloader.py`, `tidal_dl/tags_cmd.py`, `tests/unit/test_lotes4_5_auxiliares_apple.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-16 | **Vídeos por álbum, pasta e home:** resumo `Conteúdo por CD` separa faixas de clipes (usa volume/número quando a API envia), destino padrão `TIDAL Vídeos` ao lado de `directory` com migração do valor legado, versão `v0.5.8.1` centralizada em cinza sob a logo; regressão prova que `tags --tags-only` não grava de novo arquivo já atualizado | `tidal_dl/models.py`, `tidal_dl/utils.py`, `tidal_dl/settings.py`, `tidal_dl/downloader.py`, `tidal_dl/welcome.py`, `tests/unit/test_models_metadata.py`, `tests/unit/test_downloader.py`, `tests/unit/test_ashell_eperm.py`, `tests/unit/test_visual_unificado.py`, `tests/unit/test_tags_resumo.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-15 | **Release 0.5.7:** EPERM do a-Shell com `directory ~/...` (PR #56); versão 0.5.6 → 0.5.7, seção *Não lançado* do `CHANGELOG.md` virou a seção 0.5.7 datada; 1019 testes | `tidal_dl/__init__.py`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-15 | **EPERM do a-Shell (`directory ~/...`):** foto do iPhone (álbum 22 faixas + 5 vídeos, `--multi-tags`) morria após o cabeçalho com `[Errno 1]` na raiz do container — `~/...` expandia pelo `$HOME` do Python, um nível acima do `Documents` (`~` do shell), e a correção iOS só tratava caminho relativo. `directory`/`video_directory` normalizadas/validadas na partida (`utils.normalizar_pasta_download`, via `settings._normalizar_pastas`: estrito no `validate`, best-effort na leitura p/ doctor/offline; assistente e doctor na mesma regra): iOS `~/...`/relativo/absoluto de container sem `/Documents` (inclusive UUID antigo) → dentro de `~/Documents` preservando o resto, externo (iCloud) intacto, vazio/raiz recusado nomeando chave+caminho; pasta de trabalho de álbum/playlist/vídeo criada antes do cabeçalho com erro nomeando o caminho; `disk_usage` best-effort (`StorageCheck.erro`, aviso e segue); isolamento por item igual ao qobuz (makedirs/dedup de faixa/vídeo e preparação da playlist dentro do try; `PreviewOnly` de vídeo = falha do item com aviso + `[INCOMPLETE]`, não FATAL); três furos: tag `[FLAC]` provisória sai na qualidade desconhecida/vazia (álbum, parcial por exceção, avulsa, playlist-as-albums, álbum só de vídeos), rótulo longo do cabeçalho empilha inteiro em 40 colunas (`QUALIDADE DO PLAYBACK`, wrapper em `ui.header` só quando o núcleo truncaria) e diagnóstico `44,1 kHz` com vírgula (pasta/tags mantêm ponto); 212 testes novos em `test_ashell_eperm.py` (caso da foto em iOS simulado: álbum+vídeos, nada na raiz do container), 1019 no total, Ruff/Vulture limpos, mypy só os 3 pré-existentes de `lyrics.py`; sem merge/publicação nesta fatia | `tidal_dl/utils.py`, `tidal_dl/settings.py`, `tidal_dl/downloader.py`, `tidal_dl/armazenamento.py`, `tidal_dl/ui.py`, `tidal_dl/assistente.py`, `tidal_dl/doctor.py`, `tests/unit/test_ashell_eperm.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-15 | **Release 0.5.6:** numeração de disco/faixa igual ao qobuz (PR #55); versão 0.5.5 → 0.5.6, seção *Não lançado* do `CHANGELOG.md` virou a seção 0.5.6 datada; 1004 testes | `tidal_dl/__init__.py`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-15 | **Numeração de disco/faixa igual ao qobuz:** um índice só em árvore/barra paralela/resumo pelo `format_index` do ultra-core (`[01/03]` 1 disco — antes a árvore passava `total=None` com comentário desatualizado e mostrava `[01]`; `[01.01]` multi — antes o resumo recalculava posição/total `[01/06]`; `[03/12]`/`[03]` avulsa com/sem total — resumo era `[01/01]`; `[01/20]` playlist — árvore era `[01]`), resumo com índice pronto por item (`TrackResult.indice`/`disc`); `TRACKTOTAL` por disco consistente em álbum (já era, agora contado na lista completa pré-blacklist, contínua pela posição original), avulsa, playlist, `--playlist-as-albums`, `--tag-only` e retroativo (buscam a lista completa do álbum no multi com cache; sem ela omite/preserva, nunca o total do álbum disfarçado; `metadata.total_do_disco` é a regra única e o `build_tags` omite no multi sem total explícito; `inspect --comparar` idem); disco no `.report.json` (`numero` `01.01` no multi, fim do intercalado 01,01,02,02 — o report do núcleo não tem campo de disco) e na sentinela (`disc`/`disc_total`, retry mostra `01.01. Título`, leitura antiga mantida); nome/pastas `CD 01`/one-dir/tracklist intactos; cenário falso com número por disco realista (antes toda faixa multi era nº 1); 212 testes novos em `test_numeracao_disco_faixa.py` + snapshots `[01]`→`[01/02]` atualizados, 1004 no total | `tidal_dl/downloader.py`, `tidal_dl/metadata.py`, `tidal_dl/core.py`, `tidal_dl/tags_cmd.py`, `tidal_dl/inspect_cmd.py`, `tidal_dl/retry_missing.py`, `tests/unit/test_numeracao_disco_faixa.py`, `tests/unit/scenario.py`, `tests/unit/test_downloader.py`, `tests/unit/test_ui_config_ultra_core.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-15 | **Release 0.5.5:** qualidade real em tudo (ultra-core 0.8.0, já no PyPI) + fatia tags/resumo (ultra-core 0.7, PR #53, mergeada sem publicar) reunidas; versão 0.5.4 → 0.5.5, seção *Não lançado* do `CHANGELOG.md` virou a seção 0.5.5 datada cobrindo as duas fatias; 989 testes | `tidal_dl/__init__.py`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-15 | **Qualidade real em tudo (ultra-core 0.8):** fim do "192 kHz" fixo do tier 4 e dos defaults inventados do manifesto; qualidade por faixa = probe > STREAMINFO > playback real (desconhecida sem número; AAC por bitrate, Atmos só com sinal real); cabeçalho pedida/máx. do catálogo (faixa única sonda playback 1x e reaproveita), árvore e resumo agrupado com codec, diagnóstico só com divergência real e motivo certo; pasta corrigida no fim sempre com ≥1 conhecida (completo/parcial/avulsa/retry/`--playlist-as-albums`) com bits+taxa `[FLAC 24／96]`, misto explícito, destino nunca sobrescrito, playlist normal sem qualidade; templates reais (`{quality_tag}` agregado, `{quality}` tier real/`MIXED`, bits/taxa só uniforme, faixa renomeada após probe); COMMENT real + `Máx. no Tidal:` só nome do tier; sentinela/banco/índice/hooks/report/tracklist com qualidade por faixa + agregado (leitura antiga mantida); organize/sync-db pelo probe; dependência `ultra-core>=0.8.0,<0.9` (núcleo 0.8.0 publicado no PyPI antes, na ordem combinada); 13 testes novos em `test_qualidade_real.py` | `tidal_dl/qualidade.py`, `tidal_dl/downloader.py`, `tidal_dl/manifest.py`, `tidal_dl/metadata.py`, `tidal_dl/constants.py`, `tidal_dl/postprocess.py`, `tidal_dl/events.py`, `tidal_dl/hooks.py`, `tidal_dl/library_organizer.py`, `tidal_dl/sync_db.py`, `tests/unit/test_qualidade_real.py`, `pyproject.toml`, `requirements.txt`, `README.md`, `CHANGELOG.md`, `docs/EVENTOS_E_HOOKS.md`, `SKILL.md` |
| 2026-12-15 | **Tags sem apagar à toa + resumo estruturado (ultra-core 0.7):** diff do retroativo parte do arquivo e modela a preservação do núcleo (fim do diff fantasma `COVER_SOURCE: 'Apple/iTunes' -> (vazio)` e da regravação que nunca convergia; sem mudança real nada regrava -- API, local e covers-only sem troca, que não diz mais "regravado"); campo factual vazio na API preserva o existente (BPM/ReplayGain/ISRC/BARCODE/COPYRIGHT/LABEL/DATE/totais/RELEASETYPE/MEDIATYPE/sorts/IDs), remoção automática só booleanos explícito/coletânea + `YEAR` com `DATE`; mapa de toggles sobe p/ `metadata.campos_desligados` e toggle ligado remove de arquivo existente também no download; letra MP3 guarda/preserva `TXXX:UNSYNCEDLYRICS`. Resumo final consome o `summary_downloads` estruturado do ultra-core 0.7 (PR kaduvercosa/ultra-core#9: `itens`/`qualidade`/`diagnostico`, painel 72, itens 5 + "… e mais N" com falhas/puladas todas, `[01/15]`, decimais com vírgula, nada cinza) em álbum/faixa/playlist/vídeo/lote/retry; dependência `ultra-core>=0.7.0,<0.8` no `pyproject.toml` e no `requirements.txt` (defasado) -- CI vermelho até o núcleo 0.7.0 publicar, ordem núcleo primeiro. 212 testes novos em `test_tags_resumo.py` (snapshots 40/80 do resumo, convergência sem fantasma, factuais/booleanos/toggles, letra MP3), 976 no total (973 passam, 3 pulam sem `cryptography`), Ruff/Vulture limpos, mypy só os 3 pré-existentes de `lyrics.py` | `tidal_dl/tags_cmd.py`, `tidal_dl/metadata.py`, `tidal_dl/lyrics_cmd.py`, `tidal_dl/downloader.py`, `tidal_dl/ui.py`, `tests/unit/test_tags_resumo.py`, `pyproject.toml`, `requirements.txt`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-14 | **Release 0.5.4:** visual unificado de todos os modos sobre o ultra-core 0.6.0 (publicado no PyPI); versão 0.5.3 → 0.5.4, seção *Não lançado* do `CHANGELOG.md` virou a seção 0.5.4 datada; 961 testes | `tidal_dl/__init__.py`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-14 | **Visual unificado (ultra-core 0.6):** todos os modos migram p/ as primitivas `ultra_core.ui.apresentacao` (painel 72 com conteúdo, legenda, bloco `[+]`/`[-]` com diff, resumo explicado, comando em accent; só rótulo/comando coloridos) — retroativos tags/lyrics, manutenção, stats igual ao qobuz, TUI/artists, home/config/doctor, argparse/`-h` em pt-BR, dry-run/fila com accent; JSON do `config show` na estrutura do qobuz; dependência `ultra-core>=0.6.0,<0.7` (CI verde só após publicar o núcleo); 961 testes | `tidal_dl/`, `tests/unit/test_visual_unificado.py`, `CHANGELOG.md`, `README.md`, `pyproject.toml` |
| 2026-12-14 | **Release 0.5.3:** fecha os furos de paridade com o qobuz-dl-ultra 2.7.1 — retroativos (`tags --tags-only`/`--covers-only`/`--both` + `--force-covers`, `--suggest-names` + `artists_with_comma`, `--report`, `--continuous-track-numbers`; `lyrics --refazer-pausas`) e `--find-duplicates` na raiz por fingerprint Chromaprint/AcoustID com degradação p/ o híbrido sem o extra `duplicates`/`fpcalc` — mais o `--multi-tags` do retroativo já mergeado; versão 0.5.2 → 0.5.3, seção *Não lançado* do `CHANGELOG.md` virou a seção 0.5.3 datada; integração dos PRs #49 (mergeado) e #50 (dirty sobre o master novo, integrado localmente via PR substituto, conflito só no `CHANGELOG.md`); 949 testes | `tidal_dl/__init__.py`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-14 | **Paridade retroativa com o qobuz 2.7.1:** `tags` ganha `--tags-only`/`--covers-only`/`--both` + `--force-covers` (pergunta em TTY sem flag, como lá; padrão passa a trocar a capa pela Apple validada maior — mudança de comportamento no CHANGELOG), `--suggest-names` + chave `artists_with_comma`, `--report` HTML/CSV só leitura e `--continuous-track-numbers` no retroativo; `lyrics` ganha `--refazer-pausas` adaptado ao LRC do Tidal (marcador explícito, pausa ≥3 s até o próximo verso; só fonte Tidal, sem progresso, bilíngue intocada). Desvios registrados nos docstrings: sem login/`--offline`/sem ID a capa não é pesquisada (degradação local do tidal mantida; qobuz exige login), suggest/report cobrem M4A e IDs numéricos, progresso por modo com arquivo histórico no padrão, flags de execução via `_settings_efetivo` (CLI offline não chamava `apply_args`, `--multi-tags` incluso). 212 testes novos em `test_paridade_retro_qobuz271.py` (20 falhavam antes), 927 no total, Ruff/Vulture limpos, mypy só os 3 erros pré-existentes de `lyrics.py` | `tidal_dl/commands.py`, `tidal_dl/tags_cmd.py`, `tidal_dl/name_suggest.py`, `tidal_dl/library_report.py`, `tidal_dl/lyrics_cmd.py`, `tidal_dl/metadata.py`, `tidal_dl/settings.py`, `tidal_dl/cli.py`, `tidal_dl/welcome.py`, `tidal_dl/inspect_data.py`, `tests/unit/test_paridade_retro_qobuz271.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-14 | **Multi-tags do retroativo igual ao qobuz:** `tags` ganha `--multi-tags`/`--no-multi-tags` (mutuamente exclusivos, CLI > `multi_value_tags` do config via `apply_args` já existente) com modo no cabeçalho; `_opcoes` do `tags_cmd` passa `multi_value_fields=frozenset()` com a opção desligada, como o download — antes a normalização offline (e a remontagem pela API) dividia `"A, B"` sempre, mesmo desligado (mudança de comportamento destacada no CHANGELOG: quem esperava a divisão no `--offline` precisa da flag ou da chave); `build_tags` grava `ARTISTSORT`/`ALBUMARTISTSORT` em lista com a opção ligada (antes texto com vírgula), reusando `_nomes_faixa`/`_nomes_album`. Testes antigos que assumiam a divisão sempre passam a ligar a opção (`test_tags_ultra_core`, `test_retro_completo`, simulação do `inspect`); 7 testes novos em `test_multi_tags_retroativo.py` | `tidal_dl/commands.py`, `tidal_dl/tags_cmd.py`, `tidal_dl/metadata.py`, `tests/unit/test_multi_tags_retroativo.py`, `tests/unit/test_tags_ultra_core.py`, `tests/unit/test_retro_completo.py`, `tests/unit/test_bloco_download_lote3.py`, `tests/unit/test_inspect_completo.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-14 | **Release 0.5.2:** correções da auditoria do tidal em três fatias (qualidade pedida respeitada, proxy redigido no JSON, busca paginada, retroativos/keyring/tags/dry-run, exit codes/limites/main/capa/docs/código morto, piso de cobertura 80%); versão 0.5.1 → 0.5.2, seção *Não lançado* do `CHANGELOG.md` virou a seção 0.5.2 datada; 898 testes | `tidal_dl/__init__.py`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-14 | **Restantes, fatia 3 (sobre as fatias 1+2) — códigos de saída, limites, lote, capa e docs:** `user` (texto e `--json`), `scan` com `failed` e `artists` com discografia/confirmação que falhou saem 1 (antes 0); cancelar o `sync-favorites` na confirmação sai 1 (`run_sync` devolve `cancelled`), coerente com sync/import/busca e com playlist vazia (1 nos três comandos, nada local removido). Limites validados no parser (código 2) e na chamada direta: `sync-favorites --limit/--every` >= 1 (0 virava sem limite, negativo fatiava quase tudo em `pick_download_targets`, que agora levanta `ValueError`), `scan --max-depth` >= 0 com 0 valendo (o `or 4` ignorava) e `--fuzzy-threshold` em 0–1 (0 idem). `cli.main` captura exceção inesperada: mensagem limpa + código 1, detalhe só no log debug (sem traceback cru); lote não aborta por um item (`download_urls`, `lucky`, discografia e seleção via `_baixar_sem_abortar`; auth continua subindo). Capa: `_cover` não força mais `org` com `og_cover` — Apple HQ segue maior que couber e o fallback Tidal respeita `embedded/saved_art_size` (inclusive o `cover_size` do COMMENT; cenário falso serve os tamanhos da CDN). `ALL_PROXY`/`all_proxy` lidos em `proxy_efetivo` depois do `HTTPS_PROXY` (README prometia; teste do retro limpa a variável). README corrigido: só `.m3u8`, seleção é TUI, lista só-do-qobuz sem modo atalho/capa Apple/limit-rate/hooks, deps a-Shell completas (ultra-core/prompt_toolkit/tqdm), códigos de saída documentados, bullet duplicado removido. Código morto removido (confirmado sem uso): `undo_artists`, `accent_preview` (+ imports órfãos), `nome_do_motor`/`melhor_match`, `formatar_taxa`, `_probe_playback_quality`, `parse_selection` (+ teste dele). Piso de cobertura 80% no `pyproject.toml` (medido 81,76%; CI exige quando o dono acrescentar `--cov=tidal_dl` ao `tests.yml`); `qualidade. yml` com espaço segue aguardando renomeação manual. 212 testes novos em `test_restantes_fatia3.py` (20 falhavam antes; 2 travam o já coerente), 898 no total | `tidal_dl/cli.py`, `tidal_dl/library_cmd.py`, `tidal_dl/favorites_sync.py`, `tidal_dl/artist_review.py`, `tidal_dl/commands.py`, `tidal_dl/core.py`, `tidal_dl/downloader.py`, `tidal_dl/net.py`, `tidal_dl/color.py`, `tidal_dl/fuzzy.py`, `tidal_dl/rede.py`, `tidal_dl/settings.py`, `pyproject.toml`, `tests/unit/test_restantes_fatia3.py`, `tests/unit/test_core.py`, `tests/unit/test_bloco_download_lote3.py`, `tests/unit/test_retro_completo.py`, `tests/unit/scenario.py`, `README.md`, `CHANGELOG.md`, `SKILL.md`, `todo.md` |
| 2026-12-14 | **Graves, fatia 1 — qualidade ignorada, proxy no JSON e busca sem paginação:** `effective_quality` retornava sempre 4 (álbum/faixa/playlist sondavam o tier máximo e o dedup consultava o banco em 4); agora devolve a qualidade configurada (`-q`/`quality`/assistente/pergunta da busca), com `--no-fallback -q 2` funcionando em álbum só-LOSSLESS, fallback descendo a partir do pedido e dedup na qualidade pedida (pedir 4 segue sondando o máximo); `quality_request_reason` não chama mais de limite do catálogo o que é escolha de quem pediu. `config show --json` despejava `vars(st)` cru e vazava a senha do proxy: painel e JSON passam pela mesma `_opcoes_visiveis` (redige `proxy` e `proxy_cli`). Busca parava em 100 (uma página) mesmo com `default_limit=500`: `core.search` e os favoritos do menu paginam com `offset` de 100 em 100 até o limite (teto 500 com aviso, `page.has_more` respeitado, duplicados entre páginas descartados); `lucky -n` validado (0/negativo é erro no parser e no core, acima de 100 limita com aviso). Registrado que `.github/workflows/qualidade. yml` (com espaço, `c9bd7a8`) precisa de renomeação manual para `qualidade.yml` (fora do PR, app sem permissão de Workflows) e que o `ruff.yml` já varre o repositório inteiro. 212 testes novos em `test_graves_fatia1.py` (14 falhavam antes; só configured=4 passava), teto atualizado em `test_bloco_download_lote3.py`; 868 testes, Ruff/Vulture limpos, mypy só os 3 erros pré-existentes de `lyrics.py` | `tidal_dl/downloader.py`, `tidal_dl/cli.py`, `tidal_dl/core.py`, `tidal_dl/commands.py`, `tests/unit/test_graves_fatia1.py`, `tests/unit/test_bloco_download_lote3.py`, `README.md`, `CHANGELOG.md`, `SKILL.md`, `todo.md` |
| 2026-12-14 | **Médios, fatia 2 (sobre a fatia 1) — retroativos x config, keyring, tags/.lrc e dry-run:** `tags` passa `settings` ao `build_tags` e remove os campos dos toggles `no_*_tag`/`no_link_tags`/`no_album_url_tag` (`_campos_desligados`, incl. `GENRE`/créditos sem dado na API), pela API e na normalização local, com diff fiel; `lyrics` passa `fallback=` (`lyrics_fallback=false` = só Tidal), descarta a plana com `only_synced_lyrics` e grava só `.lrc` com `embed_lyrics=false`. `doctor` consulta o keyring (serviço do perfil) quando o config não o desliga — login só no cofre não vira "não logado"; `logout` usa `delete_detalhado` e reporta falha ao apagar do keyring (sai 1, sem dizer "Token apagado" com token vivo); backend fail/null vale como ausente. Falha ao gravar tags/`.lrc` (e tags/sidecar de vídeo) é falha da faixa/vídeo: fora do banco/sentinela como completo, áudio em `.incompleto` p/ a retomada baixar de novo. `--dry-run` de vídeo resolve o ID (inválido falha), hooks de sessão não disparam em dry-run (`hooks.preparar` devolve None) e `--dry-run --tag-only` avisa que o dry-run vence. Fake BTS do cenário vira FLAC/M4A mínimo válido (`fakes.make_flac`/`make_m4a`): antes a falha de tags era engolida e os testes passavam sem tags. 212 testes novos em `test_medios_fatia2.py` (14 falhavam antes), 883 no total | `tidal_dl/tags_cmd.py`, `tidal_dl/lyrics_cmd.py`, `tidal_dl/doctor.py`, `tidal_dl/auth.py`, `tidal_dl/cli.py`, `tidal_dl/downloader.py`, `tidal_dl/core.py`, `tidal_dl/hooks.py`, `tidal_dl/commands.py`, `tests/unit/test_medios_fatia2.py`, `tests/unit/fakes.py`, `tests/unit/scenario.py`, `tests/unit/test_downloader.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-14 | **Lote barato — qualidade e faxina documental:** `ruff check .` (E9,F, repositório inteiro) conferido limpo localmente, sem mudança de código; `ruff format --check` fora por enquanto (107 arquivos reformatariam — churn grande, decisão futura, justificativa na §4); workflows `ruff.yml` (varredura inteira) e `qualidade.yml` (mypy + Vulture sem bloquear) prontos para o dono colar, pois o app não tem permissão de Workflows; faxina deste arquivo (seção 4 duplicada por merge, contagem 645 → 853 testes, trechos repetidos e itens já entregues) e do `todo.md` (baseline do mypy sem `library_db`, contagens do Ruff conferidas, concluídos 0.5.0/0.5.1) | `SKILL.md`, `todo.md`, `CHANGELOG.md`, `pyproject.toml` |
| 2026-12-14 | **Assistente em 6 etapas (desenho aprovado pelo dono):** `assistente.py` novo — boas-vindas em caixa (perfil novo nomeado), cor de destaque primeiro aplicada/gravada, login embutido (PKCE em caixa/dispositivo/pular, existente manter/trocar, keyring × credentials.json como no qobuz, nota a-Shell), pasta validada/criada, qualidade com aviso AAC no device, nomes com Atual+Exemplo e validação por etapa, preferências, resumo+confirmação e próximos passos curtos (sem despejar a home); uma pergunta por bloco, prompt `- `, título/comandos/rótulos antes de `:` em accent e explicações na cor padrão; Ctrl+C/EOF limpos (130, sem traceback) com retomada pela chave `assistente_incompleto` sem repetir cor/login; primeira execução com download já loga; `cmd_login` usa o mesmo miolo; ultra-core intocado; testes em `test_assistente.py` | `tidal_dl/assistente.py`, `tidal_dl/cli.py`, `tests/unit/test_assistente.py`, `tests/unit/test_cli.py`, `tests/unit/test_unificacao_lote1.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-14 | **Release 0.5.1:** versão 0.5.0 → 0.5.1 com o assistente de primeira configuração em 6 etapas (cor primeiro, login embutido, resumo com confirmação, retomada sem repetir cor/login); seção *Não lançado* do `CHANGELOG.md` virou a seção 0.5.1 datada; 853 testes | `tidal_dl/__init__.py`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-13 | **Release 0.5.0:** versão 0.4.0 → 0.5.0 reunindo a paridade completa com o qobuz-dl-ultra sobre o ultra-core 0.5.0 (`ultra-core>=0.5.0,<0.6`): lotes 1, 2, 3A/3B, 4/5, 6 (atalho) e 7 (auth/envs), integrados um a um sobre o master (PRs originais #27–#33 via substitutos #34–#39, conflitos resolvidos preservando todas as funcionalidades; `og_cover` ligado = Apple HQ + `org` no Tidal, MusicBrainz no shim do núcleo, multi-disco com subpasta nomeia pelo `track_format`); seção *Não lançado* do `CHANGELOG.md` virou a seção 0.5.0 datada com resumo dos lotes; 843 testes. Tag/release/PyPI continuam sendo decisão do dono | `tidal_dl/__init__.py`, `CHANGELOG.md`, `SKILL.md`, `pyproject.toml` |
| 2026-12-13 | **Lote 7 da paridade — auth/envs no mesmo modelo do qobuz:** `logout` apaga também o item do keyring com `disable_keyring=true` (`CredentialStore.delete` força o keyring); `TIDAL_DL_DISABLE_KEYRING` vence o INI (settings, mesmo sem config.ini); `user` ganha apelidos `auth`/`account`/`profile`/`info`; proxy: precedência flag > `TIDAL_DL_PROXY` > INI > `HTTPS_PROXY` (era config > env), validação igual à do qobuz (`net.validar_proxy`, senha oculta), `settings.proxy_cli` separa flag de INI (não grava no save/show), `net.aplicar_proxy_ambiente` faz valer p/ hooks/update e a fila lê `proxy` do INI p/ o nome do link; envs novas `TIDAL_DL_MXM_TRADUCAO`/`ISRC` (traduzidas p/ `ULTRA_CORE_MXM_*` na engine) e `TIDAL_DL_STARTUP_TIMING`; tabela de envs compartilhadas × de plataforma no README | `tidal_dl/auth.py`, `settings.py`, `net.py`, `commands.py`, `cli.py`, `fila.py`, `lyrics.py`, `tests/unit/test_auth_env_lote7.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-13 | **Modo `--atalho` completo (Lote 6, equivalente ao qobuz-dl-ultra 2.6.9.9):** `atalho.py`/`_partida.py`/`vigia.py`/`progresso_bytes.py` novos (só stdlib, espelhando os homônimos: banner iOS/Dynamic Island, anel fino com batida, resumo p/ notificação + `--atalho-json` mesmo formato, partida antecipada, vigia anti-travamento com saída forçada); cola em `cli.py` (quiet/sem cor, fases da partida, preparar/encerrar junto aos hooks, `dl --atalho @fila` com tela da fila e links falhos no resumo, código de saída 0 ao terminar mesmo com falhas como no irmão — sem `--atalho` o `dl` segue 1), flags no `add_common_arg`, pulso/bytes no `events.py`/`downloader.py` (BTS/DASH) e `hls.py` (vídeo), espelho via `ui.padrao.espelho` + `ui.estado_temporario(espelho=)` na fachada; docs `docs/IOS_ATALHO.md` espelhando o do qobuz + README/CHANGELOG *Não lançado*; snapshot do resumo idêntico ao do qobuz (simulação nos dois); testes novos offline em `test_atalho.py`/`test_atalho_anel.py`/`test_partida.py`/`test_vigia.py`/`test_progresso_bytes.py` | `tidal_dl/atalho.py`, `tidal_dl/_partida.py`, `tidal_dl/vigia.py`, `tidal_dl/progresso_bytes.py`, `tidal_dl/cli.py`, `tidal_dl/commands.py`, `tidal_dl/__init__.py`, `tidal_dl/events.py`, `tidal_dl/downloader.py`, `tidal_dl/hls.py`, `tidal_dl/ui.py`, `tidal_dl/fila.py`, `tests/unit/test_atalho*.py`, `tests/unit/test_partida.py`, `tests/unit/test_vigia.py`, `tests/unit/test_progresso_bytes.py`, `docs/IOS_ATALHO.md`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-13 | **Paridade qobuz × tidal, lote 1:** prompt de busca corrigido (`render_caixa_busca(pergunta=...)`, retorno em texto; antes `placeholder=` levantava `TypeError` em runtime, reproduzido); tags deriváveis do qobuz (`ARTISTSORT`/`ALBUMARTISTSORT` por nome estruturado, `RELEASETYPE` minúsculo via `classificar_release_type`, `COMPILATION` por classificação/aliases Various padrão em `constants.DEFAULT_VARIOUS_ARTISTS_ALIASES` — sem chave de config nova, a tabela comum não tem uma —, `EXPLICIT`/`RATING`, `MEDIATYPE`=type da API, `COVER_SOURCE=Tidal` só com capa embutida nesta gravação; ausência remove `EXPLICIT`/`RATING`/`COMPILATION`/`ITUNESADVISORY` velhos); letra completa (`ResultadoLetra.language/bilingual` da candidata do núcleo, `LYRICS_SOURCE/LANG/BILINGUAL`, COMMENT com idioma via `linha_comentario_letra`, `.lrc` `[by:]`/`[la:]` + normalização em download e retroativo FLAC/M4A/MP3; idioma da letra do Tidal é `unknown`, a API não informa); cabeçalhos completos (`cabecalho_download` filtra linha vazia; álbum Tipo/Gravadora/Duração/Destino/discos, faixa posição/Duração/Gravadora/ISRC/Destino, playlist Duração/Destino sem duplicar sync/import, lote Modo/Destino — duração do lote não existe antes de resolver as URLs e gênero não entra, modelo não captura); miudezas (`stats --artistas/--json`, `library/user --json` sem credencial, aliases `cfg`/`upgrade`, `-sc/--show-config` sem assistente, `{album_url}` na pasta e `{bit_depth}`/`{sampling_rate}` na faixa pela qualidade anunciada, `quality.sampling_rate` kHz na sentinela, `cover.jpg` em faixa avulsa, `.missing.txt` criado na falha e removido no retry); 212 testes novos em `test_paridade_lote1.py` + contrato de tags atualizado | `tidal_dl/core.py`, `tidal_dl/metadata.py`, `tidal_dl/constants.py`, `tidal_dl/lyrics.py`, `tidal_dl/lyrics_cmd.py`, `tidal_dl/downloader.py`, `tidal_dl/cli.py`, `tidal_dl/commands.py`, `tidal_dl/library_cmd.py`, `tidal_dl/tags_cmd.py`, `tidal_dl/welcome.py`, `tests/unit/test_paridade_lote1.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-13 | **Bloco comum de download (lote 3 da paridade, PR A):** flags/config do qobuz funcionando no tidal — letras (`--no-lrc-files`/`--no-embed-lyrics`/`--provedor tidal`/`--lyrics-word-sync`), capa (`-e`/`--og-cover` (padrão ligado: Apple HQ + org no Tidal)/`--embedded-art-size`/`--saved-art-size`; `--no-cover` só desliga o cover.jpg), multi-disco (prefixo/one-dir/contínuo/formato com padrão do qobuz), seleção (`--albums-only`/`--no-m3u`/`--fallback-folder-format`/`--smart-discography`/`--playlist-as-albums`), tags (24 toggles + link, `--multi-tags`, `--musicbrainz` estrito em `musicbrainz.py`, `RELEASETYPE`/`MEDIATYPE`), busca (`-l` teto 100/`-sd`/`-sq` com pergunta de qualidade/`--filter-label`) e dl (`-b`/`--dry-run`/`--since`/`--before`/`--tag-only`); filtros em `selecao.py`. Hooks de comando + engine/rede são o PR B empilhado. Toggles sem dado (GENRE/COMPOSER/…) aceitos sem efeito até o dado existir | `tidal_dl/selecao.py`, `tidal_dl/musicbrainz.py`, `tidal_dl/commands.py`, `tidal_dl/settings.py`, `tidal_dl/downloader.py`, `tidal_dl/core.py`, `tidal_dl/metadata.py`, `tidal_dl/lyrics.py`, `CHANGELOG.md`, `README.md` |
| 2026-12-13 | **Hooks de comando + engine/rede (lote 3, PR B empilhado sobre o A):** `--events` NDJSON arquivo/stderr (`events.configurar/fechar`), `--on-complete/--on-error/--on-finish` com `TIDAL_DL_*` + JSON no stdin (sem subprocesso no iOS, aviso 1×), rescan Subsonic/Navidrome/Gonic (MD5), hooks em sync-playlist/import-playlist/retry/fila; engine: `--verify-download` (ffmpeg, `.corrupt`), `--check-storage` padrão ligado (`armazenamento.py`), `--limit-rate` balde global (`rede.py`, flag > env > config), `--segment-workers` DASH paralelo em ordem/resume contíguo, `--download-parts` BTS Range 1–4 com fallback, pipeline padrão com workers>1 (`--no-pipeline`), `--adaptive-workers`; `fila baixar` aceita rede | `tidal_dl/hooks.py`, `tidal_dl/events.py`, `tidal_dl/rede.py`, `tidal_dl/armazenamento.py`, `tidal_dl/downloader.py`, `tidal_dl/commands.py`, `tidal_dl/settings.py`, `CHANGELOG.md`, `README.md` |
| 2026-12-13 | **Release 0.4.0:** versão 0.3.1 → 0.4.0 reunindo as fatias do tidal (inspect completo, retry, tags/lyrics retroativos + proxy nas letras, artists/sync-db/watch, sync/import-playlist, hooks, perfis + fila; PRs #13–#19 integrados sequencialmente via #20–#25); seção *Não lançado* do `CHANGELOG.md` virou a seção 0.4.0 datada; 620 testes | `tidal_dl/__init__.py`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-13 | **Inspetor completo (inspect equivalente ao qobuz):** novo `inspect_data.py` (técnico/campos/grupos/capas com dimensões sem Pillow/letras/diagnóstico ISSUES, `--completo` integridade+volume ffmpeg) e `inspect_cmd.py` reescrito (painéis accent, navegador prompt_toolkit mesmas teclas do seletor com degradação p/ resumo sem TTY, heurística espectral + gráfico HTML `-spec.html` com extra `analyze`=numpy e degradação sem extra/ffmpeg, `--sem-espectro`, `--comparar` API com login + simulação do `tags` offline numa cópia — sem login só simulação, `--abrir tidal/album/artista/qobuz/apple/apple-album`, JSON de pasta vira objeto como no qobuz mantendo chaves antigas no arquivo); `doctor` lista numpy opcional; 212 testes novos offline (completo, espectral com/sem extra via numpy falso, comparar iguais/diferentes, navegação sem TTY) | `tidal_dl/inspect_data.py`, `tidal_dl/inspect_cmd.py`, `tidal_dl/commands.py`, `tidal_dl/cli.py`, `tidal_dl/doctor.py`, `tidal_dl/welcome.py`, `pyproject.toml`, `tests/unit/test_inspect_completo.py`, `README.md`, `CHANGELOG.md` |
| 2026-12-13 | **Fatia `retry` (equivalente ao qobuz):** comando `tidal-dl retry [PASTA]` sem flags de download, mesma saída/códigos do irmão (snapshot conferido); pendências descobertas pela sentinela `.streamrip.json` (lá é o `.report.json`), que o downloader passa a gravar também em álbum parcial (pré-download e no fim, `success` real + `kind`/`number`/`error` por faixa; banco de dedup só quando completa); `download_album(only_track_ids/force_album_dir/suppress_*)` + `core.retry_album` espelham o qobuz; só faixas (vídeo/avulsa/playlist fora, como lá); sentinela de outro serviço ignorada; `fila` fora de propósito (depende de atalho/perfis, fatia própria); 14 testes novos (413 no total), Ruff/Vulture limpos, mypy só com os 3 erros pré-existentes de `lyrics.py` | `tidal_dl/retry_missing.py`, `tidal_dl/downloader.py`, `tidal_dl/core.py`, `tidal_dl/cli.py`, `tidal_dl/commands.py`, `tidal_dl/welcome.py`, `tests/unit/test_retry_missing.py`, `tests/unit/test_downloader.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-13 | **Fatia retroativos completos — `tags`/`lyrics` pela API + proxy nas letras:** `tags` retagueia pela API do Tidal (ID/link tag/COMMENT; só álbum casa número/título), remontando o dicionário e preservando capa/letra/COMMENT/vocabulário alheio, com `--max-workers` (teto 3)/`--resume`/`--incremental`/`--undo` equivalentes ao qobuz (`retro_journal.py`: progresso + diário tags/capa/.lrc ao lado do config, 5 execuções); sem login/`--offline`/sem ID, normalização local anterior. `lyrics` completo: Tidal primeiro pelo ID gravado, `lyrics_providers`/tradução do config ou `--provedor`, `.lrc` (`save_lrc`), mesmas salvaguardas. Correção: `--proxy` vale na cascata de letras (sessão `httpx.Client(proxy=...)` injetada na engine do núcleo, download e comando) e o comando `lyrics` respeita providers/tradução do config. Fora (divergência de plataforma/escopo): capas Apple/`--covers-only`/`--suggest-names`/`--report`/`--watch`/`--refazer-pausas` do qobuz não têm equivalente; `GENRE`/ReplayGain de álbum não vêm da API v1 e são preservados. 12 testes novos offline (API falsa) | `tidal_dl/tags_cmd.py`, `tidal_dl/lyrics_cmd.py`, `tidal_dl/retro_journal.py`, `tidal_dl/lyrics.py`, `tidal_dl/commands.py`, `tidal_dl/cli.py`, `tidal_dl/welcome.py`, `tests/unit/test_retro_completo.py`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-13 | **Bônus `artists`/`sync-db`/`watch`:** equivalentes ao qobuz (flags/saída) sobre a API/cliente existentes e o schema v6; `artists` sincroniza favoritos+discografias (álbuns+EPs/singles), revisa alfabética/sorteio, `--json` e checklist do Notas `[TIDAL_ID:...]`; `sync-db` restaura IDs das tags FLAC/MP3/M4A com fallback ISRC conferido e qualidade inferida; `watch` por polling stdlib (sem dependência nova) com debounce 15 s injetando letras; os três sem login quando a API não é precisa. Fora, registrado: playlist de controle/`--criar-playlist-vazia` (sem endpoint de criar playlist no cliente) e tela com checkbox do qobuz (prompt de texto); 33 testes novos offline com API falsa, suíte 432 verde | `tidal_dl/artist_review.py`, `tidal_dl/sync_db.py`, `tidal_dl/watcher.py`, `tidal_dl/commands.py`, `tidal_dl/cli.py`, `tidal_dl/welcome.py`, `tests/unit/test_artist_review.py`, `tests/unit/test_sync_database.py`, `tests/unit/test_watcher.py`, `README.md`, `CHANGELOG.md` |
| 2026-12-13 | **Fatia sync/import-playlist (equivalente ao qobuz):** comandos `sync-playlist`/`sp` (URL + `-y` + flags comuns) e `import-playlist`/`ip` (fonte + `-n/--name` + `--auto`, sem as comuns) com as mesmas fontes do qobuz (TXT/CSV/JSON Exportify/Soundiiz/TuneMyMusic/Last.fm/ListenBrainz JSPF+listens; link público ListenBrainz/Deezer) + link do próprio Tidal lido pela API; módulos `playlist_import.py`/`platform_fetcher.py`/`sync_playlist.py` espelhando os homônimos, matching fuzzy no cliente (75%/60%, `--auto` funcionando), download comum `download_playlist_tracks`/`escrever_m3u8`; sync com sem-tag por ISRC/título+artista (nunca removido), links respeitados e órfã para `_removidas/` só após download ok; **sem cópia para a conta**: o cliente da API só lê playlists/favoritos (GET), sem endpoint de escrita verificado -- nada inventado, menu avisa; sem dependência nova (a-Shell); 212 testes novos offline com API fake | `tidal_dl/playlist_import.py`, `tidal_dl/platform_fetcher.py`, `tidal_dl/sync_playlist.py`, `tidal_dl/api.py`, `tidal_dl/core.py`, `tidal_dl/downloader.py`, `tidal_dl/commands.py`, `tidal_dl/cli.py`, `tidal_dl/welcome.py`, `tests/unit/test_sync_import_playlist.py`, `README.md`, `CHANGELOG.md` |
| 2026-12-13 | **Hooks pós-download (webhook, ntfy, Plex/Jellyfin):** `events.py` novo (eventos sessão/lançamento/faixa no formato do qobuz) emitido pelo `downloader.py` e `hooks.py` novo (`--webhook` com HMAC opcional, `--ntfy`, `--rescan plex,jellyfin` só com arquivo novo; flag > `TIDAL_DL_<CHAVE>` > config.ini; falha vira aviso, Ctrl+C sem rede); flags no `add_common_arg`, sessão em volta do `run_online` no `cli.py`; chaves não-secretas na tabela de padrões e segredos fora dela (get `<redacted>`, fora do show); 31 testes novos offline (HTTP falso); docs `docs/EVENTOS_E_HOOKS.md`; fora do escopo: `--on-*`, `--events`, Navidrome/Subsonic | `tidal_dl/events.py`, `tidal_dl/hooks.py`, `tidal_dl/downloader.py`, `tidal_dl/cli.py`, `tidal_dl/commands.py`, `tidal_dl/settings.py`, `tests/unit/test_hooks.py`, `docs/EVENTOS_E_HOOKS.md`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-13 | **Perfis + fila do Atalho (equivalentes ao qobuz-dl-ultra 2.6.9.9):** `perfil.py` novo (`--perfil`/`--profile`/`TIDAL_DL_PROFILE`, pasta `perfis/<nome>/` com config/credenciais 0600/bancos/fila isolados, keyring `tidal-dl-ultra:<nome>`, `config perfis [--json]`, perfil no `config show`, nome inválido encerra) e `fila.py` novo (fila de links do Atalho: `python3 -m tidal_dl.fila adicionar`, subcomando `fila adicionar|listar|nome|repetir|limpar|baixar`, `dl @fila`, nome via API com token do perfil + cache `nomes.json`, andamento ao vivo no `listar`); limites registrados: sem modo `--atalho` (banner/resumo/vigia) e nome do link exige login no perfil (sem consulta pública no Tidal); docs `docs/IOS_ATALHO.md` novo + README/CHANGELOG; 84 testes novos em `test_perfil.py` (46) e `test_fila.py` (38); suíte 483 | `tidal_dl/perfil.py`, `tidal_dl/fila.py`, `tidal_dl/__init__.py`, `tidal_dl/utils.py`, `tidal_dl/color.py`, `tidal_dl/auth.py`, `tidal_dl/commands.py`, `tidal_dl/cli.py`, `tidal_dl/welcome.py`, `tests/unit/test_perfil.py`, `tests/unit/test_fila.py`, `docs/IOS_ATALHO.md`, `README.md`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-13 | **Release 0.3.1 preparada:** versão 0.3.0 → 0.3.1 com a cor da home/ajuda (só comandos e rótulos antes de `:` em `accent_color`, resto na cor padrão do terminal, via `ultra-core` 0.4.1, PR #12); seção *Não lançado* do `CHANGELOG.md` virou a seção 0.3.1 datada. Publicar (tag/release/PyPI) continua sendo decisão do dono | `tidal_dl/__init__.py`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-13 | **Release 0.3.0 preparada:** versão 0.2.3 → 0.3.0 reunindo os Lotes 1 a 3 da unificação com o qobuz-dl-ultra (COMMENT/link tags, biblioteca e UI/config pelo `ultra-core` 0.4.0, PRs #8, #9 e #10) — mesma organização e complexidade do irmão; seção *Não lançado* do `CHANGELOG.md` virou a seção 0.3.0 datada, resumida de forma legível; §5 atualizado (Fases 3 e 4 concluídas, ultra-core 0.3.0/0.4.0 no PyPI). Publicar (tag/release/PyPI) continua sendo decisão do dono | `tidal_dl/__init__.py`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-13 | **Cor da home/ajuda (ultra-core 0.4.1):** só comandos, logo e rótulos curtos antes de `:` em accent (`Login:`/`Qualidade:`/`Pasta:`/`Baixados:` do painel Sessão inclusos); bordas/títulos e texto depois do `:` na cor padrão do terminal (`caixa(neutro=True)`); dependência `ultra-core>=0.4.1,<0.5` (CI falha na instalação até publicar a 0.4.1); doctor idem nos rótulos com `:`; download intacto | `tidal_dl/welcome.py`, `pyproject.toml`, `requirements.txt`, `CHANGELOG.md`, `SKILL.md` |
| 2026-12-13 | **Fase 4 — UI/config pelo ultra-core + completion/update:** dependência `ultra-core>=0.4.0,<0.5`; fachadas `ui`/`color`/`interactive_ui` sobre `ultra_core.ui` (árvore paralela atômica e sequencial ao vivo, caixas accent, home/help/doctor em painéis, seletor compacto/ordenar/tons do accent, busca em caixa com histórico); `settings` na tabela unificada com migração das chaves antigas (`max_workers` padrão 3, capas `org`); `config show/path/get/set/completar/reset` + wizard com `escolher_accent`; bônus `completion`, `update` (só confere), `proxy`, `--progress-json`; fora de propósito: retry, sync/import-playlist, hooks, perfis, inspetor completo; 10 testes novos de contrato snapshot/config | `tidal_dl/ui.py`, `tidal_dl/color.py`, `tidal_dl/interactive_ui.py`, `tidal_dl/settings.py`, `tidal_dl/downloader.py`, `tidal_dl/core.py`, `tidal_dl/cli.py`, `tidal_dl/commands.py`, `tidal_dl/welcome.py`, `tidal_dl/doctor.py`, `tidal_dl/completion.py`, `tidal_dl/atualizacao.py`, `tidal_dl/net.py`, `tests/unit/test_ui_config_ultra_core.py`, `README.md`, `CHANGELOG.md` |
| 2026-12-13 | **Fase 3 — biblioteca pelo ultra-core + duplicates/cleanup/organize/inspect:** dependência `ultra-core>=0.3.0,<0.4`; `vocabulario.py` + shims `library_db`/`db`/`sentinel`/`library_scan` sobre `ultra_core.biblioteca` (catálogo v6 migração v1 sem perda, dedup único, sentinela payload único lendo qobuz antigo, scan misto no mesmo catálogo); nomes únicos (templates `{quality_tag}`/título base/`🅴`, `Playlist/` singular sem índice, `.m3u8` EXTINF, fullwidth+reservados, truncamento no meio, release-type heurístico; config antigo mantido); comandos `duplicates` (`--mover/--desfazer/--por-isrc/--versoes/--historico/--json` + `identidade.py`/`historico.py`), `cleanup`, `organize` (journal/undo) e `inspect` expandido (`--resumo/--auditar`); 212 testes novos | `tidal_dl/vocabulario.py`, `tidal_dl/library_db.py`, `tidal_dl/db.py`, `tidal_dl/sentinel.py`, `tidal_dl/library_scan.py`, `tidal_dl/constants.py`, `tidal_dl/settings.py`, `tidal_dl/utils.py`, `tidal_dl/models.py`, `tidal_dl/downloader.py`, `tidal_dl/duplicates_cmd.py`, `tidal_dl/identidade.py`, `tidal_dl/historico.py`, `tidal_dl/library_cleanup.py`, `tidal_dl/library_organizer.py`, `tidal_dl/inspect_cmd.py`, `tidal_dl/commands.py`, `tidal_dl/cli.py`, `tests/unit/test_biblioteca_ultra_core.py`, `README.md`, `CHANGELOG.md` |
| 2026-12-13 | **Unificação lote 1 (parte Tidal):** COMMENT técnico no formato do qobuz com vocabulário Tidal + link tags no download; `LABEL`; `GENRE` morto removido (modelo sem gênero, nada inventado); só `DATE` sem `YEAR`; `COPYRIGHT` sem `n/a`; ReplayGain cru; preservação de tags desconhecidas igual ao qobuz (fim da limpeza total); multi-disco sem duplicar (`CD 01` + nome normal); seletor de `accent_color` no wizard; aliases `interactive`/`search`; `--delay` float confirmado; flags globais após o subcomando; `[ATMOS]` sem espaço; texto do `--quiet`; teste de contrato com álbum fictício + preservação de `QOBUZTRACKID` | `tidal_dl/metadata.py`, `tidal_dl/downloader.py`, `tidal_dl/constants.py`, `tidal_dl/commands.py`, `tidal_dl/cli.py`, `tidal_dl/welcome.py`, `tests/unit/test_unificacao_lote1.py`, `README.md`, `CHANGELOG.md` |
| 2026-12-13 | **Fase 0 — release 0.2.2 de retomada:** versão 0.1.1 → 0.2.2 juntando as seções não lançadas 0.2.1/0.2.2 do changelog; corrigido `NameError` nos comandos `lyrics`/`inspect` (`directory` usado antes da definição); removidos `downloader.py.bak`, `validar_testes.py` e `setup.py`; criados este `SKILL.md` e o `todo.md`; Ruff `E9,F` declarado, mypy com baseline e Vulture configurados no `pyproject.toml` (workflow de CI aguarda adição manual); `CustomHelpFormatter` respeita `max_help_position`; handler de SIGINT com parâmetros `_` | `tidal_dl/__init__.py`, `tidal_dl/cli.py`, `tidal_dl/commands.py`, `tidal_dl/core.py`, `tidal_dl/progress.py`, `CHANGELOG.md`, `pyproject.toml`, `SKILL.md`, `todo.md` |
| 2026-12-13 | **Fase 2c — tags pelo ultra-core + comando `tags`:** dependência `ultra-core>=0.2.0,<0.3`; gravação do download delegada ao núcleo com vocabulário Tidal sem mudar comportamento (limpeza total, texto único, capa FLAC preservada, disco M4A `(1, 1)`); `tag_video_file` local documentado; comando retroativo mínimo `tags` (offline, `--dry-run`/`--limit`, preservação de capa e vocabulário Qobuz testada nos 3 formatos); 212 testes novos | `tidal_dl/metadata.py`, `tidal_dl/tags_cmd.py`, `tidal_dl/commands.py`, `tidal_dl/cli.py`, `pyproject.toml`, `requirements.txt`, `tests/unit/test_tags_ultra_core.py`, `README.md`, `CHANGELOG.md` |
| 2026-12-13 | **Fase 1 — letras pelo ultra-core:** dependência `ultra-core>=0.1.1,<0.2`; `BuscadorLetras` compõe Tidal (primeiro provedor, subclasse da engine com tradução bilíngue) + cascata do núcleo + reserva plana Musixmatch/LRCLIB; novas chaves `lyrics_providers`/`lyrics_word_sync`/`lyrics_translation_lang`; comando `lyrics` na mesma cascata; 10 testes novos | `tidal_dl/lyrics.py`, `tidal_dl/downloader.py`, `tidal_dl/lyrics_cmd.py`, `tidal_dl/settings.py`, `pyproject.toml`, `requirements.txt`, `tests/unit/test_lyrics_ultra_core.py`, `README.md`, `CHANGELOG.md` |
| 2026-12-13 | **Release 0.2.3 preparada:** versão 0.2.2 → 0.2.3 reunindo as Fases 1 e 2 do núcleo compartilhado (cascata de letras e tags pelo `ultra-core`, comando `tags` novo); seção do `CHANGELOG.md` datada | `tidal_dl/__init__.py`, `CHANGELOG.md`, `SKILL.md` |
