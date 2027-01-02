# Changelog

## [Unreleased]

- **Linha viva na mesma linha, resumo com artista e versão no
  filename (sem publicar):** a viva de etapa não desenha sobre a
  barra de progresso (alternavam na mesma linha e a tela pulava;
  quem avisa a pausa é o postfix da barra), sem stdout TTY mas com
  stderr TTY ela atualiza/some na mesma linha do stderr em vez de
  virar linha permanente a cada tick, a `SimpleBar` nunca ocupa a
  última coluna (células, emoji na descrição inclusive) e as vivas
  da demora/`tags` medem a largura pelo fd do stderr sem piso de
  20 -- permanente ocupa o lugar da viva, painel com exatamente 1
  branco antes/depois (renderer do ultra-core). Resumo de
  álbum/faixa/vídeo com o artista principal ao lado do nome
  (`Ana — Alb`) e linha `Destino` final já corrigida pela
  qualidade real sondada (`[FLAC 24/48]`, `[ATMOS]` só com Atmos
  real, misto lista as distintas); o `Destino` do cabeçalho segue
  o provisório. Todo filename (álbum, multi-disco, playlist, vídeo
  e `organize`, template customizado inclusive) leva a versão logo
  após o título diferenciando (`Song (Live)` x `Song (Remix)` não
  colidem), sem duplicar quando o template já a traz, com `🅴`
  sempre como último token. O padrão do `config.ini`/exemplo
  traz a versão explícita (`{track_number}. {track_title_base}
  ({version}) {explicit}`, idem multi-disco); `track_format`
  customizado já existente é preservado sem sobrescrever. Sem
  tag/release/PyPI/wiki; validação
  no aparelho após Pull pendente.

- **Cobertura: instrumento fixo ctrace + piso explícito (sem
  publicar):** `core = "ctrace"` em `[tool.coverage.run]` -- mesmo
  instrumento em toda perna/local que o da perna Linux 3.12 que
  sobe pro Codecov e calibrou o piso; sem isto o Python 3.14+
  media com sysmon (padrão novo), que diverge do ctrace (linha
  após `async for` que levanta conta como executada, coveragepy
  #2303; com branch, parcial falso na saída por raise). Piso de
  versão explícito do coverage no extra `dev`
  (`coverage>=7.18.1` no Python 3.11+; no 3.10
  `coverage>=7.16.2,<7.17`, última linha que ainda o suporta;
  fora do iOS p/ não forçar wheel compilada no a-Shell, onde sem
  extensão C cai p/ pytrace com aviso), p/ um release do coverage
  não mudar o número sem mudança de código. Meta intacta
  (80% project / 60% patch, `fail_under` igual): subir com
  testes reais, nunca baixar p/ fechar check. Contrato em
  `tests/unit/test_cobertura_ctrace.py`. Sem tag/release/PyPI/wiki.
- **Renderer e pasta do ultra-core #137 (sem publicar):** o tidal
  consome o renderer único do núcleo (pin de CI no #137; clone
  desencontrado com núcleo publicado antigo cai na ponte local):
  exatamente 1 branco entre o `Concluído` do Booklet e o primeiro
  `Baixando`, nenhum branco entre blocos de faixa, painel com 1
  branco antes/depois, download paralelo sem ordenação/fila de
  exibição (`Baixando`/`Concluído` à medida que acontecem, flush
  imediato, coerência só da mesma faixa, faixa travada não segura
  as outras), linha viva única após 5 s nomeando a espera (a demora
  local assume o mesmo slot físico do núcleo, sem dois escritores)
  e `tags` continua ordenado por álbum/faixa, agora pelo
  `EmissorOrdenado` do núcleo (painel do grupo uma vez, viva rica
  local preservada). Pasta padrão pelo cálculo central: formato +
  qualidade real sondada (`[FLAC 24/48]`), álbum misto lista as
  qualidades distintas sem prometer teto, sem se dividir: uma
  pasta só preserva álbum, ordem das faixas, capa e booklet juntos,
  e dividir por qualidade quebraria o álbum em pastas parciais.
  O `organize` sonda os arquivos do disco e pasta de álbum nunca leva
  o marcador 🅴 da faixa. `[ATMOS]` só quando as músicas são
  realmente Atmos sondadas nos arquivos/entrega (EAC3 sem evidência
  gravada é `[EAC3 ...]`, catálogo Atmos nasce sem etiqueta e, se a
  entrega for estéreo, a etiqueta é a real, ex.: `[FLAC 24/48]`);
  álbum misto Atmos+FLAC lista ambos reais
  (`[FLAC 24/48 · ATMOS]`), sem prometer Atmos p/ tudo -- download,
  `organize` e retroativo. Contratos que o núcleo novo mudou foram
  adaptados sem enfraquecer: existente de letra semeado cru nos
  testes (plana/TTML/word-sync não nascem mais pela escrita),
  `only_synced_lyrics=false` antigo corrigido p/ `true` no
  completar, marcador removido em qualquer posição e recolocado
  uma vez no fim, undo restaura verbatim o que a escrita
  canonicaliza e o booklet leva 🅴 final no conteúdo quando
  explícito. Sem tag/release/PyPI/wiki; validação no aparelho após
  Pull pendente.
- **Renomeio aninhado/raiz pelo núcleo (sem publicar):** classe do
  qobuz #176 conferida e corrigida -- destino ancestral
  (`{album_title}/{format}` provisório `Disco/FLAC`, misto `Disco`)
  e descendente (`{album_title}/{bit_depth:02}` provisório `Disco`,
  final `Disco/24`) antes sempre recusavam (pasta provisória com
  aviso falso de destino existente) e origem igual à raiz da
  biblioteca renomeava a raiz inteira. Agora `_renomear_pasta`
  consome o `renomear_pasta_seguro` do ultra-core (temporária irmã
  só com a cadeia limpa, conteúdo alheio recusa, raiz nunca
  renomeia; pin de CI sobe p/ o merge do núcleo, núcleo antigo
  mantém o caminho local já com guarda de raiz) e a retomada de
  variante marcada passa pelo mesmo renomeio seguro. Validação no
  aparelho pendente após Pull.
- **Ordem dos blocos FLAC conferida (sem publicar):** no remux
  fMP4→FLAC, STREAMINFO é o primeiro bloco, obrigatório e único
  (34 bytes), e a SEEKTABLE gerada entra logo depois dele.
  `dfLa` fora de ordem (SEEKTABLE antes do STREAMINFO, sem
  STREAMINFO, STREAMINFO repetido, tipo reservado/inválido,
  SEEKTABLE que não é múltiplo de 18 bytes ou sobra após o último
  bloco) é layout rejeitado com erro nomeado: no modo `auto` cai
  p/ o ffmpeg (`-c:a copy`), no modo `python` o erro sobe -- nunca
  FLAC inválido em silêncio. Testes com FLAC real: ordem válida,
  MD5 das amostras decodificadas idêntico e MD5 do STREAMINFO
  preservado.
- **Devin #215 (sem publicar):** gravar principal sincronizada não
  apaga `UNSYNCEDLYRICS` existente não coberto por ela (tradução
  plana única fica; coberto sai); undo de MP3 restaura o plano em
  `USLT:UNSYNCEDLYRICS`, não em `TXXX`; `lyrics_word_sync=true`
  chega ao `OpcoesTags` do download/`tags` (ponte p/ núcleo antigo);
  template `{format}` mantém `ATMOS` no destino final; faixa avulsa
  procura a pasta do álbum também sob os pais das qualidades reais
  (`{quality}`/`{format}`), só busca com identidade provada
  (sentinela com ID exato ou `TIDALALBUMID`; homônimo sem prova não
  mistura), nunca criando pasta por sinal de catálogo, e pasta do
  template atual sob outra qualidade recalcula o caminho inteiro
  pelo agregado (misto vai p/ `MIXED/...`, legada preserva o pai);
  undo MP3 multivalor volta como lista em `TXXX`, sem mesclar
  versões; M4A Atmos reutilizado lê a evidência no átomo `©cmt`
  real (não volta EAC3); renomear o pai pela qualidade
  (`LOSSLESS` → `MIXED`) recompõe o caminho inteiro nas playlists
  `.m3u8` salvas; MP4 bruto (`--remux none`) guarda o ID do álbum
  no índice da pasta e prova a pasta na retomada, mas só em pasta
  de álbum (modalidade explícita no índice: playlist comum
  homônima nunca prova álbum); pasta legada com todos os artistas
  é retomada no lugar, sem migração pelo download (migração é do
  `organize`).
- **Existente incompleto honesto (sem publicar):** pelo mesmo
  critério do qobuz (álbum incompleto por erro de letras pulado como
  pronto na retomada), a auditoria do existente agora inclui o
  COMMENT técnico (ausente ou só com a nota do dono completa do
  modelo + qualidade real do probe, nota preservada) junto de
  capa/letra/tags/ordenação, sem rebaixar áudio nem duplicar --
  arquivo com nome mudado é adotado pelo `TIDALTRACKID` gravado e
  pasta `[incomplete]` em qualquer caixa/espaçamento retoma na
  mesma pasta. O marcador só sai após auditoria final completa
  provada (letras/tags/capa/COMMENT por faixa + booklet e
  `cover.jpg` do álbum, conforme a configuração): qualquer item
  incompleto/falha mantém/restaura `[INCOMPLETE]`, o resumo sai
  parcial e existente nunca conta como sucesso completo. Resumo,
  sentinela (com `incompletudes` do álbum p/ o `retry` achar),
  eventos/fila/Atalho e `--progress-json` contam completadas x já
  completas x falhas/pendências, e o `retry` refaz só a
  complementação.
  Linhas de complementação do álbum pelo banco/`retry` saem com
  índice, na ordem do álbum. Capa embutida/`cover.jpg` válidos não
  rebaixam no `--force`/upgrade (só candidata superior troca, mesma
  política do retroativo `tags`). Painel/`Capa salva` conferidos:
  exatamente um branco antes/depois, `Já` com acento, sem rede à
  toa p/ existente completo (capa uma vez por álbum, cacheada).
  Contrato de clones desencontrados de letras igual ao qobuz:
  `_deliver`/`buscar`/`OpcoesLetra` filtram kwargs pela assinatura
  instalada (layout chave `juntas|separadas` e compat booleana
  sincronizados, chave explícita vence), kwarg futuro não quebra e
  erro da cascata publica o áudio sem letra como parcial
  `[INCOMPLETE]`, nunca concluído completo. Hierarquia de tradução
  provada no caso espanhol: PT humana > PT automática opt-in > EN/
  outra humana > monolíngue (alvo padrão `pt-BR`, explícito
  preservado); existente `es+en` faz upgrade p/ PT sem `--force`,
  `--force` nunca rebaixa PT, juntas/separadas e idioma do COMMENT
  acompanham a tradução vencedora. Sem branco interno/entre blocos
  do download (booklet→Baixando→Concluído contínuo, ordem
  streaming); respiro só no painel, um antes/depois, e motivo
  repetido no resumo agrega uma vez no diagnóstico.
- **Mypy completo, sem baseline nem `type: ignore` (sem publicar):**
  os 11 módulos que ficavam fora (`cli`, `color`, `core`,
  `downloader`, `favorites_sync`, `fuzzy`, `lyrics_cmd`, `manifest`,
  `models`, `progress_tracker`, `ui`) foram corrigidos na causa --
  narrowing perdido por `dict.get` repetido, import opcional
  redefinindo nome anotado, barra/fluxo/motor sem contrato, dict do
  `Stream` sem tipo, campo usado sem declarar (`_fila_sem_mexer`,
  `paineis_extras`, `local_existente`), atributo dinâmico em função
  do watcher (agora pela assinatura), layout de tradução por filtro
  de assinatura em vez de `TypeError`, `ctypes.windll` dinâmico e o
  shim do diário redefinindo classe do núcleo. `ignore_errors`
  removido, zero `type: ignore` no pacote, `check_untyped_defs`
  ligado e stubs `types-colorama`/`types-tqdm` no `dev-full` e no CI
  de qualidade. Correções de comportamento que vieram junto: `user`
  deslogado avisa em vez de quebrar, tag FLAC genérica não derruba a
  aplicação de layout de letra e `--force` de letra não duplica o
  argumento `audio`.

- **Remux FLAC com SEEKTABLE e sync validado (sem publicar):** cada
  sample do segmento fMP4 é um quadro FLAC inteiro, então o remux
  Python puro agora valida o sync de cada quadro declarado no
  `trun` (layout inesperado vira erro nomeado e cai p/ o ffmpeg no
  modo `auto`, em vez de FLAC corrompido em silêncio), gera bloco
  SEEKTABLE com pontos a cada ~5 s a partir do nº de amostra/
  blocksize dos cabeçalhos (navegação sem bisseção do player),
  completa o total de amostras do STREAMINFO quando ele vem zerado
  e ignora `moov` repetido no meio do stream (não reescreve o
  cabeçalho no meio do áudio). Sem `trun`, o ponto de seek é só o
  início de cada segmento; inconsistência degrada p/ remux sem
  tabela -- nunca recodifica, quadros copiados verbatim. Teste com
  FLAC real via ffmpeg: MD5 das amostras decodificadas idêntico ao
  original.
- **Assinatura da engine de letras igual à do núcleo (sem publicar):**
  auditoria dos overrides de `LyricsEngine` na subclasse do tidal
  (mesma classe do bug do qobuz): `_provedor_pode_melhorar` é herdado
  (sem override, aceita `provider, teto, tipo, forcar, classe`) e
  `_inject_metadata` já era `*args/**kwargs`, mas o `_deliver` não
  aceitava `lyrics_separate_translation`/`forcar`, que o núcleo novo
  passa por nome na entrega -- `TypeError` capturado pela cascata e a
  candidata sumia (letra perdida com o ultra-core editável). Agora a
  assinatura acompanha a base inteira, com teste que confere todo
  override contra a assinatura instalada. Capa conferida no mesmo
  caminho: exatamente um branco entre o painel e `Capa salva`
  (teste no caminho real da faixa avulsa, além do respiro 1/1 já
  travado), sem mudança de tela.
- **Existente incompleto completa tags e upgrade guardado (sem
  publicar):** tag essencial ausente/vazia (TITLE/ARTIST/ALBUM/
  ALBUMARTIST/TRACKNUMBER/TRACKTOTAL/DISCNUMBER/DATE/ISRC/BARCODE/
  GENRE, respeitando os toggles `--no-*-tag` e só o que a fonte tem)
  vira falta nomeada (`sem tags`) e completa do modelo sem rebaixar
  o áudio, preservando valor presente/personalizado -- junto de
  capa/letra/ordenação, no download, no álbum/faixa pelo banco e no
  `retry` (que agora completa também quem já estava, só a pendente
  baixa). Pasta `[INCOMPLETE]` reconhecida retoma, completa o
  existente, renomeia p/ a final e não duplica (retry/force idem).
  Existente abaixo da qualidade pedida E da anunciada no catálogo
  faz upgrade substituindo no lugar (letra preservada, pasta
  renomeada p/ a qualidade real); catálogo que não passa do
  existente não rebaixa à toa em loop -- `--force` segue a sondagem
  expressa. Upgrade sem melhora confirmada (playback ou sondagem
  do staging igual/pior) mantém o original e completa metadados,
  nunca substitui por pior; tags personalizadas, capa embutida e
  letra bilíngue do original acompanham o substituto (upgrade não
  é `--force`); Ctrl+C completando existente no `retry` restaura
  `[INCOMPLETE]` (devin #211).
- **Layout da tradução juntas/separadas (sem publicar):**
  `lyrics_translation_layout = juntas` é o padrão (padrão de fato dos
  players): principal bilíngue intercalada no mesmo timestamp, sem
  campo `LYRICS-<LANG>` duplicando a tradução. `separadas` é opt-in:
  principal só original + `LYRICS-<LANG>` só tradução -- nenhum
  player comum lê o campo, a tradução fica invisível na maioria.
  Compat `lyrics_separate_translation` (true = separadas, false =
  juntas; layout vence com as duas; `config set/completar` e
  preferências mantêm as duas consistentes) e flags
  `--lyrics-translation-layout`/`--lyrics-separate-translation` em
  download/`lyrics`/`tags`/`watch`. Matriz formato x local sem
  duplicar no mesmo destino: LRC embutida segue o layout, sidecar
  `.lrc` (arquivo único) segue juntas nos dois, TTML segue a
  estrutura própria bilíngue. `--force` migra o existente com prova
  exata (duplicata sai nas juntas; tradução sai da principal nas
  separadas), preservando alternativa, outro idioma, multivalor e
  word-sync só no campo; sem `--force` não reescreve à toa.
  `UNSYNCEDLYRICS` novo não é gravado em nenhum caminho; o plano
  existente só sai com substituta sincronizada segura.
- **Letras somente sincronizadas, sem exceção (sem publicar):**
  letra plana nunca entra (download/fila/retry/delegado, `lyrics`,
  `tags`, `--force`, existente/sidecar): LRCLIB plain, TTML sem
  tempos e plana do Tidal/cascata são descartados e sem sincronizada
  nada novo grava. `only_synced_lyrics = false` antigo é normalizado
  p/ `true` (leitura, `config set`, `config completar`) e
  `--no-only-synced-lyrics` é aceita sem efeito; assistente não
  pergunta mais. Matching LrcRed com identidade forte (ISRC exato ou
  título+artista+álbum) vence duração divergente (PRISCILLA — HIGH
  2:12 × 2:28), sem ela a tolerância recusa homônimo.
  `lyrics_word_sync = false` por padrão: word-by-word vira linha por
  linha p/ o Neutron; `true` explícito preservado.
- **Prioridade PT nas letras (sem publicar):** `lyrics_translation_lang`
  ausente lê e completa `pt-BR` (explícita, inclusive vazia, fica).
  Hierarquia PT humana > PT automática opt-in > EN humana >
  monolíngue: sem tradução no alvo, uma cascata reserva fora do alvo
  (alvo `en`, automática desligada) procura a EN humana. Existente
  bilíngue fora do alvo (es+en) faz upgrade no `lyrics` e no download
  de existente incompleto; `--force` nunca rebaixa de nível (PT
  humana/automática opt-in não sai por EN humana). O `tags` sinaliza
  tradução fora do alvo no bloco, sem mexer na letra.
- **Pergunta de modo do `tags` (sem publicar):** só em terminal
  interativo, sem flag de modo e com capa pesquisável (API/buscador);
  `--quiet`, `--dry-run`, `--offline`, `--report`, JSON e Atalho não
  perguntam, e offline/sem login não oferece "só capas" sem API.
  Enter é a única resposta vazia que vale o padrão, opção inválida
  pergunta de novo e Ctrl+C/EOF cancelam sem gravar nada (antes
  viravam o padrão e gravavam). Durante a pergunta o vigia de demora
  fica desligado e a linha viva limpa; o trabalho (e o vigia) só
  começa depois da resposta. "Só capas" preserva as tags, salvo o
  COMMENT da capa, na ordem por álbum já existente.
- **Capa Apple no `tags`:** resultado sem capa, timeout e exceção são
  cacheados por álbum; após uma tentativa, as faixas mantêm as capas
  atuais sem repetir a busca Apple individualmente.
- **Linha viva de `tags`:** um branco antes, ticks seguintes atualizam
  a mesma linha e o bloco seguinte ocupa o lugar dela -- um branco
  entre blocos, nunca três. A largura é consultada a cada desenho
  (girar/dividir a janela no a-Shell/iPad não quebra nem duplica).
- **Linha viva da demora e barra (sem publicar):** sem branco próprio
  dentro do bloco -- a viva cola depois do `Baixando` e a permanente
  seguinte (`Capa salva`, ramo, `Concluído`) ocupa o lugar dela, sem
  `\n` extra nem salto; respiro só entre blocos/painel. Largura do
  fd do TTY a cada redesenho em vez do
  `COLUMNS` velho do shell, barra sequencial sem ocupar a última
  coluna (`ncols` seguro recalculado ao girar; SimpleBar idem) e viva
  sem desenhar por cima da barra -- durante ela, o postfix
  `sem dados` avisa a pausa.
- **Derivados de letras em `tags`:** leitura e previsão de sidecars LRC
  passam pelo pool limitado de scan, sem bloquear o event loop.
- **`--force` em tags/letras:** tags ignoram checkpoints para reprocessar
  o lote, mas a capa segue a comparação normal; troca sem melhoria exige
  `--force-covers`. Em letras, só candidata válida e de rank igual/melhor
  substitui a atual; origem desconhecida e valor vazio ficam preservados.
- **Sidecars de letra protegidos por destino:** `.lrc`/`.ttml` bilíngue
  manual não é rebaixado por candidata que omite versos (inclusive
  bilíngue sem tempos, que só ganha sincronia conservando todos os
  versos); no `--force`, tradução incompleta do provedor não impede a
  conversão local do `.lrc` de sincronia por palavra para linha por
  linha, sem trocar a candidata dos outros destinos.

- **Dependências seguras da auditoria #117 (sem publicar):** `httpx>=0.29,<1`, `pytest>=9,<10`, `setuptools>=77,<85`, `vulture<3`, tetos sem piso compilado (`cryptography<52`), compilados fora do iOS e action de publicação fixada por SHA; sem afetar o a-Shell.

- **Auditoria semanal: novidades deduplicadas (sem publicar):**
  chamador atualizado p/ o reutilizável do ultra-core com relatório
  de novidades em issue única (PyPI/OSV, Python/EOL, Actions,
  a-Shell; streaming sem fonte oficial automatizável registrado
  como limitação), atualizado só quando o fingerprint muda, sem
  auto-update; manual com `somente-relatorio` é dry-run. Ruff
  seguro/PR `auditoria/semanal` preservados, nunca merge automático.
- **Atalho: vigia fecha o banner pela thread principal (master
  não lançada):** download direto travado, o fechamento forçado
  do vigia (thread de fundo) mandava `progress --done` da thread
  errada -- o ios_system só registra a primeira e o banner ficava
  pendurado, com `os._exit` pulando a limpeza principal. Agora o
  pedido acorda a principal (sinal dirigido a ela; `raise_signal`
  da thread de fundo iria p/ ela mesma) e o tique do emissor
  também consome o pedido com o laço vivo: `--done` sai da
  principal antes de sair, uma vez, respeitando canal/SEM_DONE
  (banner do pai quem fecha é o pai). Só sem resposta da
  principal na graça curta é que sai direto, como antes.
  Corrida do fechamento fechada: reivindicar o pedido não o
  retira mais -- ele fica pendente enquanto o `--done` roda e o
  vigia só encerra depois do evento de conclusão, sinalizado com
  o `--done` já terminado (antes via a lista vazia e matava no
  meio, banner aberto); principal travada antes/durante o
  fechamento cai no timeout da graça limitada e encerra direto,
  sem prender infinito.
  Cancelamento auditado: `finalizar(interrompida=True)` já não
  drenava com espera nem fechava o anel em 100% (regressão nova).

- **Atalho: filtro alinhado ao parser, `fila --force baixar`, `-vv` e `--done` do retry único (master não lançada):** referência pelada sem subcomando (host sem esquema/app/prefixo/`@fila`) é erro de uso do parser e não abre banner (forma sem `dl` é só do udl); `--` antes do subcomando idem, `dl --atalho -- LINK` baixa, termo de `search` depois do `--` é dado e opção da `fila` depois da ação com item atrás é erro do argparse; opção válida da `fila` antes/depois da ação conforme o parser (`fila --force baixar --atalho`, `--limit-rate`, `--abrir-pasta`); `-v`/`-vv`/`-vvv` combinados valem, com ação global (`-vr`) não; `--dry-run` não abre banner. Consumidor passa `ULTRA_DL_FILA_EXECUTADOS=i/N` e dono sem canal/SEM_DONE decide o `--done` por ele -- sem sinal de consumidor antigo (posição ambígua do `retry 1` com 2 falhas) fecha em vez de pendurar; no multi-item antigo fecha entre itens e o próximo reabre (validar no aparelho).

- **Atalho direto/delegado sem banner congelado nem fechamento no meio (master não lançada):** emissor usa o mesmo critério `eh_ios` da partida (a-Shell `darwin` com HOME no container emite; macOS comum não); opção global com valor antes do subcomando (`--ui compact dl`, `--layout x dl`) não suprime a partida; simulação (`retry --simular`) não liga banner nem grava andamento; fila delegando item com opções próprias (mesmo processo ou subprocesso, sem canal de arquivo) passa `ULTRA_DL_FILA_SEM_DONE=1` e o `--done` só sai no fim da rodada (antes do último item, posição `i/N` também suprime; consumidor antigo sem coordenação fecha no dono como antes). Letras: shim compatível com o núcleo publicado (≤0.10.8) p/ `_inject_metadata` sem `settings`.

- **Atalho delegado pelo udl sem timeout em 0% (master não lançada):** delegado, partida e emissor escrevem cada tela `progress ...` no arquivo do consumidor (`ULTRA_DL_FILA_PROGRESSO`), que reemite na thread principal -- da thread do filho o comando nativo não chegava ao banner (ios_system só registra a primeira thread). Partida também liga com `--atalho-json`/`TIDAL_DL_ATALHO=1`, igual deezer, mas só em comando que baixa: consulta (`fila listar`) com o ambiente herdado não liga a partida nem grava andamento falso (devin); partida aceita o a-Shell `darwin` com HOME no container (critério leve igual ultra-core). O `--done` só passa ao consumidor com o canal presente: sessão sem canal (ultra-core publicado antigo, outra ponta no PR coordenado ainda não lançado) fecha aqui como antes. Direto inalterado; sem tag/release/PyPI/wiki.

- **Marcador 🅴 único (sem publicar):** explícita leva exatamente um
  `🅴` final em nome de arquivo/`TITLE`/`TITLESORT` (álbum, faixa,
  playlist, multi-disco e vídeo; template salvo antigo sem
  `{explicit}` incluso) e limpa não mantém `🅴`/`[E]` vindo da API
  (título já com marcador não duplica; `ALBUM`/`ALBUMSORT` sem
  marcador). Padrão multi-disco numa pasta só corrigido p/
  `{disc_number}.{track_number} - {track_title_base} {explicit}`
  (a doc prometia outro formato e o nome perdia o marcador).
  `organize` idempotente sem perder com só `RATING=Explicit` ou só
  🅴 no `TITLE`; `tags` online renomeia só o marcador com proteções
  (destino ocupado/symlink recusa, relacionados e playlists irmãs
  acompanham, dry-run mostra, `--undo` devolve nome/tags/playlist),
  offline reconcilia `TITLE`×advisory do arquivo sem inventar nem
  rebaixar (`--force` idem). Existente sem marcador só é adotado
  com prova forte de ID/ISRC, sem baixar duplicado; dedup/sync
  ignoram o marcador. 🅴 é sempre o último token em toda saída
  (busca, tracklist/booklet, painéis/árvore/resumo do terminal,
  nome do Atalho/fila, inspect, playlists e template customizado
  com sufixo depois de `{explicit}`); nunca `[E]` novo -- `[E]` é
  só legado de entrada, deduplicado/movido p/ 🅴 no fim ou
  removido se limpo. Pasta de álbum e COMMENT sem marcador.
- **Letra de outra versão recusada (sem publicar):** identidade forte
  do LrcRed com ISRC válido dos dois lados exige igualdade --
  divergente (explícita x limpa, mesmo título/artista/álbum) não
  vence duração nem entra pela reserva; nome só decide quando falta
  ISRC válido de um dos lados (devin #207). A letra recuperada pela
  reserva passa pela mesma entrega da engine do ultra-core (sessão,
  orçamento de 15 s, bilíngue/estruturada): hierarquia alvo humana >
  alvo automática opt-in > EN humana > monolíngue, Google desligado
  nunca é chamado e só sincronizada entra -- idem nos retornos
  diretos Tidal/Musixmatch/LRCLIB depois da cascata.

## [0.7.0] - não lançada (preparada em 2026-12-30; PyPI segue 0.6.1)

- Inventário completo do `config.ini` em `docs/CONFIGURACAO.md`, com teste garantindo explicação p/ toda chave (17 sem descrição na tabela comum, incluindo `requests_per_minute` sem explicação em nenhum lugar).

- `--force` em todos os modos (master não lançada; PyPI segue 0.6.1): download/fila/retry/delegado/Atalho/sync/import ganham `--force` com substituto válido; `tags --force`, `scan/library/doctor --force` (= rescan/fix), `organize/duplicates/config/login/watch/update --force`; destrutivos seguem com flag própria. Matriz em `docs/FORCE.md`.

- **Letras LRC linha por linha p/ o Neutron (master não lançada; PyPI segue 0.6.1):** padrão `lyrics_format=lrc`, `lyrics_location=embutida` e `lyrics_word_sync=false`; a principal é sempre a LRC intercalada original/tradução no mesmo timestamp, nunca só o original com a tradução apenas em `LYRICS-<LANG>`, TTML ou sidecar (o Neutron ignora campo separado e sincronização por palavra/letra). Candidata bilíngue de qualquer provedor é reconstruída na principal intercalada (plain também intercalada, campo acompanha); existente monolíngue sincronizada sobe p/ bilíngue sem `--force`, existente com tradução só em campo/TTML/sidecar `.lrc` bilíngue converte localmente sem rede, sidecar monolíngue completa quando o destino pede arquivo e `--force` converte TTML/campo com timestamps diferentes pareando por ordem quando inequívoco. Marcas `<mm:ss.xx>` de palavra/letra saem da candidata/existente/sidecar no padrão e só ficam com `lyrics_word_sync=true` explícito. Escolha explícita `ttml`/`ambos` preservada e destino fora da escolha nunca apagado; tradução automática não substitui humana e monolíngue nova não rebaixa bilíngue. Vale download/existente completado e retroativos `lyrics`/`tags`. Sem tag/release/PyPI/wiki; validação no iPhone/a-Shell e no Neutron pendente.
- **Linha da capa em todo caminho (master não lançada; PyPI segue 0.6.1):** o desfecho da capa sai uma vez por álbum, antes do áudio e acima do Digital Booklet/Tracklist, igual ao qobuz: `[+] Capa salva   cover.jpg · Apple (HQ)`/`· Tidal` quando grava agora (origem/fallback real, sem duplicar na barra), `Pulando cover art: cover.jpg (Já baixado)` quando o solto já existia (sem origem inventada e sem sobrescrever personalizado), `Capa embutida · <origem>` quando só embute, `Capa do álbum <título> · <origem>`/`Capa reutilizada...` na playlist comum e `Pulando capa: nenhuma fonte disponível` sem capa. Vale em álbum, faixa/vídeo avulso, playlist comum/como álbuns, sequencial/paralelo, fila, `retry`, delegado e existente pulado pelo banco (que agora também completa `cover.jpg` faltante sem rebaixar); painel primeiro, espaçamento do qobuz e nenhuma linha vazando para o resumo do Atalho. Sem tag/release/PyPI/wiki; validação no iPhone/a-Shell após Pull pendente.

- **Auditoria semanal compartilhada (master não lançada; PyPI segue 0.6.1):** novo chamador `auditoria-semanal.yml` (segunda 09:00 America/Recife + manual, fora de PR/push) do workflow reutilizável do ultra-core fixado por SHA do merge, com foco principal em assincronicidade (bloqueios no laço, pools/filas sem teto, tasks e `to_thread`/`rodar`), docs x versão, marcadores, workflows e pin; única alteração automática é correção segura do Ruff, havendo diff abre/atualiza um PR `auditoria/semanal` com motivo/melhoria/evidência e validação redisparada, sem diff nenhum PR, nunca merge automático. Modelo colável idêntico (13 workflows). Sem tag/release/PyPI/wiki.

- **TITLESORT/ALBUMSORT exatos (master não lançada; PyPI segue 0.6.1):** `TITLESORT`/`ALBUMSORT` passam a ser cópia exata do `TITLE`/`ALBUM` que fica no arquivo, sem código de ordenação próprio — player que trata palavra inicial como artigo (ex.: "Die On This Hill" ordenando na letra O) passa a ordenar pela letra real. Vale no download (sequencial/paralelo/fila/retry/delegado/Atalho, `--force` e `--tag-only`), no existente completado (ordenação desatualizada vira falta e se corrige sem rebaixar capa/letra), no vídeo MP4 (`sonm`/`soal`) e no `tags` retroativo pela API e local/offline/sem ID (API sem título/álbum: sort copia o local, vazio nunca apaga), em FLAC, MP3 (`TSOT`/`TSOA`) e M4A/MP4 (`sonm`/`soal`); código antigo errado/duplicado ou só em representação legada (`TXXX:<campo>`/freeform) é corrigido/migrado e o legado sai, idempotente, com diff no `--dry-run` (migração de legado aparece) e undo restaurando o valor de antes. Toggle `no_track_title_tag`/`no_album_title_tag` remove título/álbum e o sort junto; `ARTISTSORT`/`ALBUMARTISTSORT` como sempre (só a representação legada deles migra/sai). `--covers-only` não toca em metadado. Checkpoint `--incremental`/`--resume` anterior a esta correção não pula arquivo já processado (geração `sort-exato` no progresso). Sem mudança visual além das linhas de diff/estado já existentes, sem tag/release/PyPI/wiki; validação no aparelho pendente.

- **Sem rótulo de teto do catálogo (master não lançada):** cabeçalhos de álbum/faixa/playlist e COMMENT não mostram mais o teto anunciado pelo catálogo; onde a qualidade diverge, sai só a real entregue depois da setinha (ex.: `FLAC 24b → FLAC 16b`), sem dizer menor/rebaixada.

- **Capa Apple 30 s + diário de erros que aprende + limpezas async (master não lançada; PyPI segue 0.6.1):** o prazo da capa Apple sobe de 15 s para o do núcleo (`PRAZO_BUSCA_CAPA_APPLE_S`, 30 s igual nos três programas), valendo p/ busca + transferência no download, no retroativo `tags --covers-only` e no gênero, com teto mostrado na linha viva, espera antes do áudio com o aviso do qobuz (`Capa: demorou mais de 30s; seguindo sem esperar`), capa tardia nas tags sem rebaixar e fallback Tidal/capa atual nomeado pela origem/COMMENT. Diário de erros que aprende (`diario_erros.json` na pasta de config, ao lado do `apple_cover_erros.json`; `TIDAL_DL_DIARIO_ERROS=off|/caminho.json`, `ULTRA_DIARIO_ERROS` também vale): capa, letras (motor do núcleo) e downloads aprendem falha temporária/motivo sanitizado (sem URL/token)/fallback que funcionou — primeira falha só reduz prazo, pular exige repetida no backoff, sucesso limpa, ausência legítima não penaliza, `--force`/`--force-covers`/provedor explícito nunca são pulados e download nunca pula nem rebaixa qualidade. Com o ultra-core publicado 0.10.6 (sem o módulo), shim local com o mesmo contrato/arquivo mantém tudo funcionando. Limpezas async: `cover.jpg`/`canvas.mp4` gravam no pool de escrita com publicação atômica sem sobrescrever existente (cancelamento não deixa parcial fingindo completo, canvas opt-in uma vez por álbum intacto), varredura de temporários da pasta de vídeos, agregado/sentinela parcial, fechamento do booklet e JSON do `scan`/sidecar de vídeo fora do event loop. Espaçamentos conferidos em download/retroativos/home/ajuda: um espaço antes/depois do painel, sem branco duplo nem linha agarrada. Sem tag/release/PyPI/wiki; iPhone/a-Shell pendente.

- **Capa Apple: vídeos contados à parte (master não lançada; PyPI segue 0.6.1):** álbum com clipes passa ao núcleo o total com vídeos + `album_video_count` separado (download, `tags` e gênero), e o núcleo aceita a Apple contando ou não os vídeos no `trackCount`; título com sufixo de edição canonizado e Deluxe/padrão divergente só como reserva com imagem provada igual moram no ultra-core (master, não lançado). Com núcleo publicado antigo, o shim volta ao total só de áudio. Sem tag/release/PyPI/wiki; iPhone/a-Shell pendente.

- **Modelo ci-colavel ressincronizado com o send-mail v25 (master não lançada; PyPI segue 0.6.1):** o Dependabot (PR #188) subiu `dawidd6/action-send-mail` de v24 para v25 só no workflow ativo `canary.yaml`, e o pós-merge ficou vermelho no teste de sincronia byte a byte; o modelo `docs/ci-colavel/canary.yaml` foi ressincronizado com o ativo (única divergência entre os 12 modelos), sem enfraquecer o teste. Sem tag/release/PyPI/wiki.

- **Capa acima do booklet + rótulo BILINGUAL (master não lançada; PyPI segue 0.6.1):** no álbum, a informação da capa sai primeira, acima do anúncio do booklet e antes dos áudios (`Gerando booklet...` / `└─ Concluído: <Álbum> - Tracklist.txt`, nome real do arquivo no tidal); o booklet continua nascendo cedo na pasta. Letra bilíngue sincronizada leva o mesmo rótulo do qobuz/núcleo em download sequencial/paralelo e no resumo Antes/Agora do retroativo (`BILINGUAL · sincronizadas · via X` × `sincronizadas · via X` monolíngue) e no Atalho (`Musixmatch BILINGUAL sync`, ≤32). Isolamento de testes: bytes em voo (`progresso_bytes`) zerados entre testes — era a causa do `Download 99%` no Tests pós-merge do #184 (Python 3.11, ordem do pytest-randomly), não defeito do #184. Sem tag/release/PyPI/wiki; iPhone/a-Shell pendente.

- **Linhas de demora concisas igual ultra-core/deezer (master não lançada; PyPI segue 0.6.1):** a linha viva/permanente/fechamento/resumo não repete mais etapa, provedor, título da largada nem tempo — `[*] 2 esperas: MusicBrainz · 17s`, `Capa: Apple · 5s`, `Letra: Musixmatch · 6s`, retry `Aguardando: Tidal · limite (429) · 2/4 · tenta em 20s`; em qualquer largura (79/60/48/40/37 células, iPhone menor) uma linha física só, nunca a última coluna, truncamento por células contando o prefixo e derrubando segmentos inteiros (motivo/tentativa primeiro, etapa/provedor/tempo preservados, número nunca fatiado). Bytes fluindo não é espera (sem linha/permanente/resumo fantasma; stall real avisa e some ao retomar, inclusive em pipe/JSON), flush imediato, viva some ao terminar e é limpa antes de qualquer linha permanente da fachada `ui` (redesenha abaixo, sem colar nem repetir), rótulo antes de `:` em `accent_color` e resto na cor padrão, postfix da barra `sem dados · Xs`. Vale em download sequencial/paralelo, fila, retry, delegado, lyrics/tags/inspect e demais esperas; `quiet` cala até 60 s, JSON só evento estruturado (item/motivo completos nele), Atalho sem texto da demora. Ampliação na mesma fatia (2026-12-27, “concisos todos”): ajuda/home sem linha grande — todas as descrições de flag ≤72 caracteres (72 únicas longas encurtadas, padrão/escolha/chave preservados), descrições de comando da home ≤72 e `description` de comando ≤100 (uma linha, igual qobuz; detalhe segue na wiki/README), home/ajuda de dl/lyrics/tags/inspect/fila/doctor sem estourar em 79/60/48/40/37 células; avisos/erros de todos os modos encurtados preservando motivo+ação (templates ≥72 só restam 2 com caminho, texto ao redor conciso), sem repetir caminho/directory quando o rótulo já diz. Teto travado em teste (`test_ajuda_inventario.py`). Sem tag/release/PyPI/wiki; iPhone/a-Shell pendente de validação.

- **Segmento MP4 no CDN igual ao app (master não lançada; PyPI segue 0.6.1):** manifesto DASH lido como o app lê — `BaseURL` resolvida na hierarquia (segmento relativo não vai cru para o CDN), Representation de áudio de maior banda, `codecs`/`audioSamplingRate` e `SegmentTemplate` herdados do AdaptationSet/Period, identificadores `$Number%03d$`/`$Time$`/`$Bandwidth$`/`$RepresentationID$`, timeline com `r=-1`/duração sem timeline, `SegmentList` com `mediaRange` e `SegmentBase` (MP4 único baixado em streaming com Range/retomada, sem o arquivo residente); DRM declarado no MPD (UUID/PSSH) é protegido mesmo sem `encryptionType`, sem descriptografia. Segmentos DASH/HLS e partes BTS com `Accept-Encoding: identity` e sem Authorization para o CDN, Range exigindo 206 exato (CDN que ignora Range nas partes volta para conexão única em vez de corromper; HLS ganha `#EXT-X-BYTERANGE` de segmento e do `EXT-X-MAP`), `Content-Length`/página de erro do CDN não viram segmento. Qualidade real do manifesto: `audioSamplingRate` preenche a taxa, `bandwidth` vira bitrate só em codec com perda, taxa/bits implausíveis não viram rótulo e AAC respondendo como Lossless é nomeado HIGH/LOW. User-Agent com a versão instalada. Sem tag/release/PyPI/wiki; conta real/iPhone/a-Shell pendentes.

- **Organização do terminal igual ao qobuz (master não lançada):** no álbum sai só `Capa salva`, há uma linha em branco antes das faixas e `Baixando:` não mostra mais a contagem de segmentos; esperas só aparecem (linha transitória) a partir de 30 s, sem linha permanente em terminal.
- **Capa primeiro, antes do áudio (master não lançada; PyPI segue 0.6.1):** álbum, faixa avulsa e playlist esperam o finalizador da capa do álbum (uma busca, playlist agrupa por álbum, Apple prioridade, aviso de reuso/`Capa salva` único) antes da largada do áudio, p/ a informação da capa sair primeiro; a capa Apple tem prazo de 15 s -- vencido, entra a capa do Tidal sem aviso na tela, sempre antes do áudio. Letra/gênero continuam em paralelo sem serializar; existente completo não paga a espera; painel/árvore/resumo idênticos ao qobuz, sem ramo Capa. Sem tag/release/PyPI/wiki nesta fatia; conta real/iPhone/a-Shell pendentes.

- **Existente incompleto completado + devin #180 (master não lançada; PyPI segue 0.6.1):** arquivo já existente sem capa embutida e/ou sem letra nos destinos pedidos completa capa (busca única do álbum) e letra (mesma cascata, UPC/ISRC, tradução do provedor primeiro e Google opt-in por último) no próprio download — inclusive nos atalhos do banco de álbum/faixa — sem rebaixar letra boa nem apagar valor, com ramo `Estado completado: capa + letra` conciso; o que não der continua nomeado. No `lyrics`, upgrade plana→sincronizada preserva tradução por destino (bilíngue humana não sai por automática/monolíngue em embutida/.lrc/TTML), MP3 com vários quadros USLT não perde os outros idiomas sem `--force`, o teto de 300 s não cancela gravação+diário já começados (undo registrado), o cache de busca separa edições pelo UPC e `lyrics_providers` inválido não bloqueia `--refazer-pausas` (no modo normal usa todos, com aviso). Avisos/`print` diretos com `flush` (iPhone/a-Shell) e linhas longas encurtadas. Sem tag/release/PyPI/wiki; conta real/iPhone/a-Shell pendentes.

- **Capa sem serializar, ajuda completa e `lyrics` idêntico ao qobuz (master não lançada; PyPI segue 0.6.1):** a capa do álbum continua buscada uma vez e reaproveitada em todas as faixas (playlist agrupa por álbum, avulsa só a dela, fallback Apple→Tidal único, `cover.jpg` personalizado preservado, canvas opt-in uma vez por álbum), mas não segura mais o início dos jobs de álbum/playlist/faixa/vídeo — corre em paralelo com áudio/letra e só é aguardada nas tags, com aviso de reuso único fora da árvore. Novo comando `help` (alias `ajuda`): sem alvo mostra a home, com comando/alias mostra a ajuda dele; toda flag/comando tem descrição concisa (inventário parser×ajuda em teste), home lista todos os comandos/aliases. `lyrics` na ordem/flags do qobuz (extras `--lyrics-ttml`/`--lyrics-word-sync` saem só deste comando; config/download intactos), painel Pasta/Idioma alvo/Gravação/Provedor-Prioridade/Paralelismo, saída em ordem com painel ÁLBUM, índice `[NN/total]`, nome artista - título com 🅴, Antes/Agora/Atual, resumo conciso e detalhe por categoria. Letra existente sem sincronia é substituída pela sincronizada do provedor sem `--force` (com `--force` também), sem apagar se não achar e sem rebaixar sincronizada/bilíngue; COMMENT/fonte coerentes com a nova. Tradução do provedor primeiro e Google opt-in por último (não chamado com tradução humana); UPC do álbum + ISRC da faixa chegam à cascata p/ validar a letra certa. Sem tag/release/PyPI/wiki nesta fatia; conta real/iPhone/a-Shell pendentes.

- **Limpeza automática da lixeira do a-Shell/iOS (master não lançada; PyPI segue 0.6.1):** `~/Documents/.Trash` (e `~/.Trash`, deduplicados e validados: existe, diretório, não-symlink, nome `.Trash`, pai resolvido; a pasta nunca é apagada, symlink interno apaga só o link) é varrida só no iOS/a-Shell — fora é no-op — no início do download direto/fila/`retry`/delegado e no `doctor`, no máximo 1x/24h pelo marcador compartilhado `~/Documents/.ultra-dl/.trash-auto-clean` (espaço livre < 2 GiB, `doctor --fix` e `cleanup --apagar` forçam). Regra: retenção `trash_retention_days` (padrão 7, 0–365) apaga o mais velho; teto `trash_max_size_mb` (padrão 1024 MB, `0` = sem teto) apaga as mais antigas até caber, nunca item com menos de 1 hora; tamanho recursivo sem seguir symlink e erro por entrada não derruba. Chaves novas `trash_auto_clean=true`/`trash_retention_days=7`/`trash_max_size_mb=1024` como extras locais (o ultra-core publicado 0.10.6 ainda não as traz; dedupe quando a tabela comum as trouxer com o mesmo padrão), `config completar` só acrescenta a faltante e `ULTRA_TRASH_AUTO_CLEAN=0/1` sobrescreve. `--dry-run` nunca apaga; linha humana concisa só quando liberou (`Lixeira: liberou …`, rótulo em accent), sem linha solta em `--quiet`/`--json`/`--atalho`/`progress_json`, demora avisada pelo vigia. `doctor` ganha o item `Lixeira` (tamanho/itens/automática/retenção/teto/liberou) e o `--json` passa a objeto com `verificacoes` + `trash` (+ `correcoes` com `--fix`); `cleanup` reporta a lixeira no painel sem mudar a semântica (simulação diz o que liberaria, `--force` sozinho nunca apaga, `--apagar` força). Motor: tenta `ultra_core.lixeira` e cai na cópia local idêntica `tidal_dl/auxiliares/lixeira.py` com o pin atual. Assistente (padrão Sim) e preferências expõem `trash_auto_clean`. Sem tag/release/PyPI/wiki nesta fatia; iPhone/iPad/a-Shell real pendente.
- **Pipeline/árvore/letra unificados com qobuz/deezer (master não lançada; PyPI segue 0.6.1):** a letra já era pré-buscada em paralelo ao áudio e o motor/cache já eram reutilizados; o que faltava entrou nesta fatia. A cascata passa a rodar com orçamento de rede de 15 s por fonte (`network_budget`, igual ao qobuz, sem teto total), com detecção de assinatura p/ núcleo antigo não quebrar, e a linha viva de demora mostra a fonte corrente da cascata (`on_provider` quando o núcleo oferece) sem linha permanente repetida. A árvore ganha o ramo `Qualidade` (real entregue, nunca a pedida) no sequencial e no bloco paralelo, depois de Arquivo/Origem/Letras -- sem ramo `Capa`, igual ao qobuz (fonte da capa no COMMENT, reuso avisado uma vez fora da árvore); existente sai `Pulando: arquivo (Já existe · qualidade)` com ramo `Estado` quando incompleto, álbum com vídeos fecha num resumo só e o dry-run lista `Simulando:` por item. Pares liga/desliga da sessão iguais ao qobuz: `--no-embed-art`, `--no-og-cover`, `--no-only-synced-lyrics` (plana volta a ser aceita na rodada) e `--no-lyrics-auto-translation` (nenhuma linha ao Google mesmo com `true` no config.ini); a negativa vence se as duas vierem juntas, a fila serializa as negativas e o item redefine o par sem herdar o lado contrário da rodada; `lyrics`/`watch` ganham o par only-synced + tradução. Pin `ultra-core>=0.10.6,<0.11` intacto (o `ultra_core.pipeline` da master do núcleo ainda não está no PyPI; importar sem guarda quebraria a instalação). Sem tag/release/PyPI/wiki nesta fatia; conta real/iPhone/a-Shell pendentes.
- **Letras só sincronizadas por padrão (master não lançada; PyPI segue 0.6.1):** `only_synced_lyrics = true` vira o padrão na tabela de config, no `TidalDLSettings()` e no fallback de leitura (autorizado pelo Eduardo em 2026-12-26). Sem letra sincronizada, a plana do Tidal/cascata e o TTML sem tempos são descartados no download direto/fila/retry/delegado e nos retroativos `lyrics`/`tags` (derivados), com resumo/Atalho dizendo `Sem letra` sem provedor falso e letra existente nunca apagada/rebaixada (inclusive `--force` sem sincronizada mantém a existente e diz isso). Plana só com `only_synced_lyrics = false` explícito no config.ini — config existente com `false` continua respeitado e o `config completar` só acrescenta a chave faltante com `true`, nunca sobrescreve. `--only-synced-lyrics` continua ligando na sessão; assistente (padrão Sim), preferências e doctor mostram a chave. Candidata plana da cascata não vira mais LRC. Defaults de tradução automática/formato/local/word-sync intactos. Na mesma fatia, o idioma gravado é o da letra entregue: letra em português rotulada EN pelo provedor/Tidal sai PT (detecção forte do texto do núcleo vence o metadado; `unknown` sem evidência continua `unknown`, nunca EN chutado), valendo em COMMENT, `LYRICS_LANG`, `[la:]`, campo `LYRICS-<LANG>` e `xml:lang` do TTML, com bilíngue EN+PT conferido por metade e o TTML em português saindo `xml:lang="pt-BR"` (embutido e sidecar). Candidata com duração divergente da faixa (último verso depois do fim + folga do núcleo, ou duração própria fora da tolerância de 4 s) é rejeitada e não vence como certa, inclusive no retroativo, que passa a validar pela duração real do arquivo. Sem tag/release/PyPI/wiki nesta fatia; conta real/iPhone/a-Shell pendentes.
- Pasta `skills/` do projeto (sem mudança de comportamento nem de versão): skill curta do tidal-dl-ultra com arquitetura/comandos e ponte para a skill compartilhada dos programas ultra no ultra-core, para acelerar atualizações sem duplicar as regras comuns. README e SKILL apontam para ela; nada lançado nesta fatia.

## [0.6.1] - 2026-12-25

- **Release 0.6.1 publicada (2026-12-25):** tag `v0.6.1` com corpo vazio, Publish no PyPI verde e clean install conferido (`tidal-dl-ultra 0.6.1`, ultra-core 0.10.6); notas da release são o changelog automático integral. Wiki publicada depois do PyPI.
- **Letras: `lyrics_format` × `lyrics_location` (entra na 0.6.1, sobre ultra-core 0.10.6):** formato `lrc|ttml|ambos` e local `embutida|arquivo|ambos` independentes, padrão `lrc + embutida` (principal intercalada original/tradução no mesmo timestamp, Neutron intacto; campo `LYRICS-<LANG>` acompanha a LRC embutida). TTML opcional em `LYRICS_TTML` e/ou sidecar `.ttml`, sem deslocar a principal; sidecar `.lrc` conforme a matriz; COMMENT só nomeia campo/TTML gravados de fato; vazio nunca apaga valor existente. Legado `lyrics_ttml=true`/`--lyrics-ttml` migra p/ `ambos/ambos`, `save_lrc`/`embed_lyrics` derivam do local, `lyrics_word_sync` independente e valor inválido é erro claro em config e flags. Vale em direto/fila/retry/delegado, retroativos `lyrics` (quatro destinos, sem rebaixar humana/manual) e `tags` (derivados do núcleo com dry-run e undo de sidecars), `organize`/sync levando `.lrc`/`.ttml`, relatório/inspect/doctor/assistente/preferências mostrando formato/local. PyPI segue 0.6.0 até a tag; wiki só depois do PyPI 0.6.1.

- **Release 0.6.1 preparada (patch autorizado pelo Eduardo, preparação final em 2026-12-25):** bump 0.6.0 → 0.6.1 reunindo todas as fatias posteriores à 0.6.0 abaixo (mix + sinal, timeout/Atalho com anel cumulativo, progresso escalonado, provedor da letra + sincronia numa tela só, diff do COMMENT, buffer ordenado por item com numeração geral no álbum misto e warnings próprios zerados); pin final `ultra-core>=0.10.0,<0.11` → `ultra-core>=0.10.6,<0.11` (`pyproject.toml`, `requirements.txt`, README, SKILL e docs/wiki sincronizados). Sem tag/release/PyPI/wiki nesta fatia de preparação — lançamento na sequência coordenada ultra-core 0.10.6 (já no PyPI) → qobuz 2.8.3 → tidal 0.6.1, núcleo primeiro, e o ultra-core 0.10.6 já está no PyPI. PyPI segue 0.6.0 até a tag.

- **Warnings próprios zerados no CI (entra na 0.6.1):** prefetch de letra/gênero cancelado antes de rodar não deixa coroutine sem await (`buscar_letra`/`_genero_vigiado` never awaited no erro permanente/falha de escrita — a coroutine só nasce depois da vaga e o cancelamento é aguardado); SQLite fecha de verdade (`closing`, pois `with connect` só faz commit/rollback); pipes do ffmpeg fecham; alias legado `tidal_dl.hooks`/`tidal_dl.auth` sem DeprecationWarning no 3.15 (identidade canônica restaurada); testes sem `open().read()` aberto. `filterwarnings` transforma Resource/Runtime/Deprecation em erro, com exceção só externa provada (httpx/tqdm e journal do ultra-core.pool). Regressão em `test_warnings.py`.

- **Atalho: buffer ordenado por item + numeração geral no álbum misto (entra na 0.6.1, PR #173):** no paralelo o banner não intercala mais eventos de faixas diferentes — as etapas de cada faixa/vídeo ficam em buffer e aparecem em bloco, passo a passo, na ordem total do álbum/fila, 1 s por tela, sem travar o download (anel/heartbeat pelo progresso real, podendo estar à frente do banner). Álbum misto (ex.: 22 faixas + 5 vídeos) usa numeração geral no banner (`[26/27] Timeless - Vídeo Pronto`, mesmo denominador do anel; o índice do terminal/resumo continua separado por tipo), vídeo explícito quando cabe em 32 sem cortar o nome, e retry numera só os selecionados (`1/2`, `2/2`). Nenhuma etapa é coalescida/descartada; Pronta/Falha/Já existia entram na ordem do item (sem aviso de falha fora de ordem); faixa e vídeo de mesmo ID contam os dois no anel; vídeo sem destino emite Falha na ordem. Testes de matriz sequencial/paralelo/fila/retry/misto e de timing (1 s/tela) em `test_atalho_escalonado.py`. iPhone/a-Shell/conta real pendentes de validação.

- **Mix como coleção + restauração de handler de sinal (entra na 0.6.1):** URL `https://tidal.com/mix/<id>` e `https://tidal.com/browse/mix/<id>` (também `tidal://mix/<id>`) baixa como coleção equivalente à playlist pela API `pages/mix?mixId=<id>&deviceType=BROWSER` — faixas e vídeos na ordem da página (módulos `TRACK_LIST`/`VIDEO_LIST`, item embrulhado `{type, item}` respeitado, prateleira de recomendação fora), um índice só, pasta de áudio pela regra `playlist_folder` com raiz própria `Mix/<título>` (homônimo de playlist não mistura nem sobrescreve o `.m3u8` dela), vídeos em `<raiz de vídeo>/Mixes/<título>`, `.m3u8` só com as faixas, cabeçalho/resumo `MIX`/`RESUMO DO MIX`, `--so-videos`, `--sem-videos` (ignorados contados no cabeçalho), `--playlist-as-albums`, `--dry-run` e `--tag-only`; mix só de vídeos vai direto p/ a pasta de vídeos. Nome na fila/Atalho pela mesma página (`[ TIDAL · MIX ] <título>`, subtítulo não vira artista), fila/`retry` pelo link e eventos com `tipo=mix`. `sync-playlist`/`import-playlist`/`export-playlist` não aceitam mix. Sinal: `sigint_guard`, `sinais_encerramento` (reserva local, sem delegar ao núcleo que ainda restaura sem conferir) e o login do assistente restauram o handler anterior como estava — callable, `SIG_DFL` ou `SIG_IGN` — só se o atual ainda for o instalado; troca feita dentro do bloco não é atropelada e anterior fora do Python (`None`) cai p/ `SIG_DFL` sem vazar o handler do programa. 26 testes novos em `test_mix_e_sinal.py`; suíte completa 2172 passed, cobertura 85,27% (piso 80), Ruff check/format, mypy e Vulture limpos. Conta real/iPhone/a-Shell pendentes de validação.

- **Anel do Atalho cumulativo na rodada (entra na 0.6.1):** o anel não zera mais entre links da fila/retry/delegado — o a-Shell guarda o maior `done` e rejeitava o menor do álbum seguinte (20000/20000 e depois 17000 nunca andava, timeout do iOS). Offset cumulativo com reserva de denominador por link não descoberto (denominador estável, fração sem recuar; total além da reserva reescala), base do delegado no ambiente da sessão externa (`ULTRA_DL_FILA_ANEL=feito/total`, partida inclusa) e total final do anel no JSON interno (`anel.feito/total`) p/ o consumidor continuar acima dele; defesa no envio com piso do já enviado e auto-cura de reset esquecido. Fila: marca `ativo` com token dono e reserva atômica antes de recuperar órfão (outro consumidor não reserva/renova/limpa a marca alheia) e `registrar_falho` sem duplicar por identidade programa+tipo+id+perfil+seleção. Terminal sem `--atalho` não imprime heartbeat do modo (`[*] processando a fila: aguardando Ns` intercalado na árvore paralela): heartbeat é só do Atalho (banner/`progress`); aviso de demora real continua no terminal pelo desenho. Testes com guard simulando o a-Shell (20→17, retry múltiplo e delegado com zero rejeições) e de intercalação no terminal. Apontamentos devin do PR #168 corrigidos na retomada: identidade do pedido na fila inclui a seleção (`--so-videos` × `--sem-videos` × `--albums-only` são pedidos distintos em `adicionar`/`registrar_falho`, sem misturar flags incompatíveis) e o numerador já enviado pela partida é piso do modo completo (com reserva de vários links a 1ª batida já supera a partida, sem rejeição).

- **Progresso escalonado do Atalho (entra na 0.6.1, desenho aprovado pelo Eduardo):** o banner deixa a rotação progresso/nome/detalhe e mostra cada transição real de etapa como uma tela `[01/10] Nome da música - Etapa` em ≤32 caracteres — Download (com % no sequencial), Capa, Letra, provedor real da letra + sincronia numa tela só (só quando o resultado chega), Tags, Pronta ✓ (vídeo: Convertendo/Tags/Pronto ✓; já existia: Já existia ✓) — com o nome cortando no meio para a etapa caber inteira. No paralelo os eventos reais intercalam por faixa na ordem em que acontecem, sem agregado `4 baixando · 1 na letra` e sem % de uma faixa só; posição é a da coleção (playlist/misto, mesmo denominador, 100+ incluso). Fila de telas atrasada coalesce intermediárias por faixa mantendo a mais recente, mas Pronta/Falha nunca são descartadas; falha/espera/travamento continuam preemptando. Etapas novas emitidas pelo downloader (capa, resultado da letra com provedor/sincronia, convertendo, verificando, tags de vídeo) pelo evento interno `faixa_fase`, com índice da coleção. Matriz em `test_atalho_escalonado.py` (sequencial/paralelo/faixa/álbum/playlist/vídeo/misto/já existia/letra sincronizada/não sincronizada/sem letra/tradução/falha/espera/fila/retry/delegado/100+/coalescência).

- **Atalho: provedor da letra + sincronizada numa tela só (entra na 0.6.1, correção aprovada pelo Eduardo antes da tag):** a etapa do resultado da letra deixa de ser duas telas separadas (provedor sozinho, depois `Letra sync`) e vira uma só com o provedor real vencedor e a sincronia — `[01/10] LrcRed - sincronizada`, `Musixmatch - não sincronizada` (letra plana gravada), `Sem letra` sem provedor inventado (inclusive plana descartada por `only_synced_lyrics`), sem provedor conhecido só `Sincronizada`/`Não sincronizada`; a tradução automática é a tela seguinte, sem apagar a do provedor/sincronia da fila (a marca colada na fonte não duplica). Nome corta no meio com `…` e a etapa vai inteira em ≤32: etapa longa sacrifica nome, cabeça e prefixo de fila/retry nessa ordem (`Fila 2/5 · LrcRed - sincronizada` exato, `Retry · LrcRed - sincronizada`, `Musixmatch - não sincronizada` sozinha), nunca a etapa. Paralelo segue com eventos reais intercalados, intermediária atrasada coalesce e Pronta/Falha nunca são descartadas; heartbeat segue só no Atalho. Downloader emite um único evento de resultado (`letra_sync`/`letra_sem_sync` com o provedor no detalhe; evento legado `letra_fonte` combina sem tela separada). Pin `ultra-core>=0.10.0,<0.11` inalterado nesta fatia (pin `>=0.10.4` só depois de o núcleo publicar). Sem tag/release nesta fatia; iPhone/a-Shell real pendente.
- **Diff do COMMENT igual ao qobuz (entra na 0.6.1):** o `tags` retroativo mostra só os slots do COMMENT que alteraram, agrupados por categoria com coluna de rótulo fixa (antes ia o COMMENT inteiro dos dois lados); reordenação pura vira uma linha explicativa (`fora da ordem canônica (endereço fixo)` → `ordem canônica aplicada (categorias 01–08)`), sem linhas iguais. Valor vai inteiro, sem corte: link continua clicável como um só (OSC 8 com a URL completa em cada pedaço) e copiável, em terminal estreito (40) ou largo (120) — teste de tela renderizada nas duas larguras.

## [0.6.0] - 2026-12-24

- **Release 0.6.0 preparada (lançamento autorizado pelo Eduardo):** bump 0.5.11 → 0.6.0 reunindo as fatias abaixo, posteriores à 0.5.11, e pin do núcleo `ultra-core>=0.9.1,<0.10` → `ultra-core>=0.10.0,<0.11` (ultra-core 0.10.0 publicado no PyPI antes, núcleo primeiro; `pyproject.toml`, `requirements.txt`, README e SKILL sincronizados). Adaptações ao núcleo 0.10.0 provadas contra o pacote exato: `caminhos_baixados` usa a nova assinatura de `is_downloaded_lote` (pedidos → lista na ordem), `run_scan` com stop já ligado na partida volta `interrupted` (o núcleo devolvia `complete` com `scanned=0`), `ordenar_comentario` deduplica slot antes de delegar (o núcleo preserva duplicata como nota; aqui duplicata fica a primeira) o vigia de demora local segue como superfície do programa com o vigia do núcleo silenciado, porque o `ultra_core.demora` do 0.10.0 ainda não tem as correções locais (desligado sem evento, resumo quiet só ≥60 s, postfix desligado/quiet, tela estreita sem Unicode na largura, espera do usuário fora do agregado, heartbeat do Atalho com `tenta N/M`), item da fila única gravado em JSON (formato do núcleo/udl; em linhas perdia perfil/flags na delegação pelo `udl`, devin PR #165) e `diretorio_padrao` respeitando `TIDAL_DL_IOS_HOME` em subpasta de Documents (o resolvedor do núcleo usava o Documents padrão e os pendentes sumiam). Integração final da release: ffmpeg seguro do PR #166 (mergeado na master) incorporado e pin do changelog reutilizável atualizado p/ `e83b2578` (ativo + modelo `docs/ci-colavel/`). Sem tag/release/PyPI nesta fatia de preparação — lançamento na sequência, após o merge.

- **ffmpeg seguro de ponta a ponta (entra na 0.6.0):** auditoria do uso de ffmpeg corrigida nos três remux/verify e nos opcionais (inspect `--completo`/espectral, ReplayGain do `tags`, `doctor`) com helper local autossuficiente (`auxiliares/ffmpeg.py`; o ultra-core publicado não tem API de ffmpeg e nada depende dela): descoberta explícita estilo yt-dlp (`--ffmpeg-location`/`ffmpeg_location` no config/`TIDAL_DL_FFMPEG_LOCATION`, pasta ou arquivo com expansão de `~`/`%VAR%`/`$VAR`, `ffprobe` ao lado/PATH/`$APPDIR/bin`, explícito inválido indisponível com motivo sem cair p/ outro binário), PATH sem cwd implícito (entrada vazia/relativa ignorada; o fallback `shutil.which` que furava a regra saiu do `encontrar_binario`, da ponte cross-platform e do delegado da fila), PATHEXT seguro no Windows (`.exe` preferido, `.bat`/`.cmd` via `cmd.exe`, `.ps1` nunca), sonda de versão/features com cache por binário (muxers/demuxers/filtros/decoders/encoders), `-nostdin` em todo ffmpeg, stderr capturado com teto e motivo no erro (remux não descarta mais), `--verify-download` com `-xerror`, feature ausente na build = indisponível com motivo (sonda prévia + classificação do stderr), nunca "áudio corrompido", cancelamento/timeout matando o filho (terminate → kill, inclusive batch no Windows) e aviso `ffmpeg.wasm` × nativo no a-Shell (o wasm tem prioridade no terminal, mas o Python não executa `.wasm`: nativo presente é o usado com aviso; só wasm degrada com esse motivo). `doctor` mostra caminho/origem/versão/features faltantes/ffprobe/wasm. Remux Python puro continua o caminho principal e o ffmpeg, plano B. 54 testes de regressão por defeito em `test_ffmpeg_seguro.py`; suíte completa 2139 passed/3 skipped, cobertura 85,39% (piso 80), Ruff check/format, mypy e Vulture limpos. Entra nesta 0.6.0 (PR #166 mergeado na master e integrado à release); PyPI segue 0.5.11 até a tag.
- **Pre-commit do Ruff + piso alinhado (master, sem lançamento):** paridade com o qobuz-dl-ultra — novo `.pre-commit-config.yaml` com `ruff-check --fix` + `ruff-format` na rev `v0.17.8` do `ruff-pre-commit`, e piso `ruff>=0.6` → `ruff>=0.17.8` no extra `dev-full` do `pyproject.toml` e no desenvolvimento do README (versão mais recente provada no CI, que segue instalando o Ruff sem pin no `ruff.yml`); teste de contrato leve guarda rev, hooks e piso juntos. Ampliar a política do Ruff continua aberto no `docs/maintenance/todo.md`. PyPI segue 0.5.11; sem tag/release/PyPI nesta fatia.
- **Destino do vídeo direto + `-d` do Qobuz delegado (master, sem lançamento):** decisão do Eduardo (2026-12-24) — vídeo direto não fica largado na raiz de `TIDAL Vídeos`: com álbum conhecido (aninhado na resposta ou confirmado via `get_album` pelo ID; falha de catálogo/rede degrada com aviso, login expirado/cancelamento sobem) vai p/ a mesma pasta do álbum, `Albums/<1º principal> - <álbum> (<ano>)`, com tags de álbum/capa; sem álbum, `Artists/<1º artista principal>/` (arquivo/tags com todos). Vale direto, fila, retry e delegado (mesmo `download_video`), cabeçalho mostra Álbum/Destino, `--abrir-pasta`/resumo apontam a pasta organizada e já-baixado antigo solto aponta a pasta efetiva do arquivo. `organize` retroativo move vídeos Tidal conhecidos (`TIDALVIDEOID`) soltos p/ `Albums/` (álbum na tag) ou `Artists/`, com sidecar junto, sem sobrescrever destino (conflito bloqueia só o vídeo), dry-run/journal/undo e pasta esvaziada removida; desconhecido, `canvas.mp4`, MP4 de áudio indexado, symlink e vídeo de playlist ficam; sem pasta explícita, o `organize` também arruma a raiz de vídeos do config numa segunda passada com journal próprio. Item Qobuz delegado pela fila preserva o destino explícito da sessão (`-d` da rodada) quando houver e, sem ele, usa a pasta do config do Tidal; destino guardado no item vence os dois. 19 testes novos (`test_video_destino.py` + delegação em `test_adicionar_top_level.py`); suíte completa verde, cobertura acima de 85% (piso 80), Ruff check/format, mypy e Vulture limpos. PyPI segue 0.5.11; sem tag/release/PyPI nesta fatia.
- **Atalho: resumo sempre `Artista — Título` (master, sem lançamento):** auditoria do caso do Eduardo (faixa avulsa direta terminando só com `[ FAIXA ] ✓ 1 faixa`, sem `The Kid LAROI — SLEEP`) reproduziu no Tidal a classe inteira: o resumo cortava o nome só no fim em 40 caracteres, então artista longo apagava o título inteiro em faixa/álbum/playlist/vídeo, sucesso/parcial/falha/já existia, nativo, delegado, falha sem evento e links que falharam; e a pasta renomeada pela qualidade real (`[FLAC]` → `[FLAC 24／96]`) duplicava o lançamento no resumo (nome e contagem duas vezes). Correção: `nome_resumo` divide o orçamento entre artista e título com corte no meio das duas partes (como o banner de 32), faixa que falhou/aviso cortam no meio, a correlação é por identidade (tipo+ID), não pela pasta e o nome da fila (`nome_puro`: adicionar/listar/cache `nomes.json`/item/detalhe/resumo do retry, teto de 200) idem — título nunca some atrás do artista; playlist sem criador na API mostra só o título, sem inventar artista. Só o resumo total em texto puro volta ao Atalho (stdout+stderr sem barra/log/JSON/ANSI), banner durante a execução intacto. 39 testes novos de matriz (`test_atalho_resumo_nome.py`, capturando stdout+stderr); suíte 2066 passed, cobertura 84,97% (piso 80), Ruff check/format, mypy e Vulture limpos. Vídeo direto (foto `Teyana Taylor — Request` repetido, `2 faixas · 2 novas`) corrigido na mesma fatia: correlação por identidade (tipo+ID) nos eventos (pasta renomeada, arquivo com/sem `.mp4`, vídeo de álbum/playlist em outra raiz e faixa×vídeo de mesmo ID sem duplicar/misturar), contagem como vídeo (`1 vídeo · 1 novo/pulado`, `[ VÍDEO ]`) em direto/fila/retry/delegado e apontamentos devin-ai #162 resolvidos (playlists `Favoritas` × `Favoritas [FLAC]` não fundem; slug legado do Qobuz não fixa como nome). Qualidade de vídeo auditada: `video_quality` padrão HIGH é teto da API e da variante (melhor resolução/banda/fps, muxada vence rendition separada equivalente), fallback só p/ baixo com `allow_quality_fallback` e qualidade exibida real da variante; destino do vídeo direto NÃO mudou nesta fatia (desenho aguardando decisão do Eduardo). PyPI segue 0.5.11; sem tag/release/PyPI nesta fatia.
- **Isolamento do vigia de demora nos testes (sem lançamento):** o vigia padrão de `tidal_dl.auxiliares.demora` é estado global do processo e não era reiniciado entre testes; um teste que configurava quiet/Atalho/JSON, desligava o vigia (inclusive via CLI/`TIDAL_DL_DEMORA`/`ULTRA_CORE_DEMORA`) ou vazava limiar/escrita fazia o postfix `sem dados há Xs` sumir no teste seguinte que pressupõe o padrão -- falha intermitente sob `pytest-randomly`, vista no pós-merge do PR #160 (`test_postfix_sem_dados_e_bytes_fluindo` devolvendo `""` em vez de `"sem dados há 12s"`; não era o checkout v7, a CLI reconfigura a cada boot). Nova fixture autouse em `tests/conftest.py` (`demora_isolada()`) reinicia o vigia antes e depois de cada teste, tira `TIDAL_DL_DEMORA`/`ULTRA_CORE_DEMORA` do ambiente durante o teste (restaurando no fim) e zera a mesma classe de globais de superfície (Atalho ativo/coleta/resumo, assinantes/destino de eventos e limite de banda). Teste determinístico novo exercita o isolamento sem depender da ordem. Produção intacta; suíte 2020 passed, cobertura 84,93% (piso 80), Ruff check/format, mypy e Vulture limpos. PyPI segue 0.5.11; sem tag/release/PyPI nesta fatia.
- **Ruff unificado num só workflow (sem lançamento):** `.github/workflows/ruff.yml` é o único arquivo do Ruff — job `conferir` (check **Static checks**, `contents: read`) em push/PR para `main`/`master` e no disparo manual sem corrigir, rodando `compileall`, `ruff check .` e agora também `ruff format --check .` como portão; job `corrigir` (`contents: write`, concurrency `ruff-corrigir` sem cancelar) só no disparo manual com `corrigir=true`, rodando `ruff check --select I --fix`, `ruff check . --fix` e `ruff format .`, validando a árvore corrigida (`compileall` + `ruff check .` + `ruff format --check .`) antes do commit automático e disparando a conferência do SHA novo via `workflow_dispatch` sem corrigir (push com `GITHUB_TOKEN` não dispara push/PR). O antigo `ruff-autofix.yml` foi removido (ativo e modelo em `docs/ci-colavel/`; 12 workflows, modelo do `ruff.yml` idêntico byte a byte). Os 24 arquivos que estavam fora do formato entraram formatados nesta fatia (só formatação, sem mudança de comportamento). PyPI segue 0.5.11; sem tag/release/PyPI nesta fatia.
- **Aviso de demora (desenho aprovado pelo Eduardo, sem lançamento):** nenhuma espera possível fica muda em todos os modos relevantes (download sequencial/paralelo, fila, retry, tags/lyrics retroativos, organize, inspect, duplicates, cleanup, doctor, sync, watch, hooks e login): 0–4 s nada, linha viva aos 5 s com operação/serviço/item/decorrido/tentativa/motivo, espera conhecida >= 4 s (Retry-After/429/cooldown/pausa) avisa de imediato com contagem regressiva, linha permanente `[!]` aos 30 s e depois no máximo 1/min, resumo final das esperas >= 30 s, aviso agregado no paralelo, postfix `sem dados há Xs` na barra sem bytes, tela estreita do iPhone em uma linha, não-TTY/pipe só permanentes sem ANSI, JSON só evento estruturado em stderr, `--quiet` cala até 60 s, `NO_COLOR` sem cor, Atalho em texto puro <= 32 caracteres com tentativa e prazo, login/QR/servidor como espera do usuário (validade, sem permanente) e nunca token/URL com query na linha; rótulo em `accent_color`, resto na cor padrão. `TIDAL_DL_DEMORA=off|quiet|json` desliga/ajusta. Ponte/reserva local compatível com o ultra-core publicado 0.9.4 (pin `ultra-core>=0.9.1,<0.10` inalterado); quando o núcleo publicar `ultra_core.demora`, a ponte delega a API inteira a ele. Sem tag/release/PyPI nesta fatia.
- **Correções devin-ai do PR #158 (sem lançamento):** falha de autenticação/rede/API ao buscar o link no `download_urls` registra o motivo antes de fechar a sessão — resumo do Atalho e JSON do delegado (`ok=false` + motivo real) não ficam mais sem motivo; tarefa do vigia da barra de vídeo HLS (e das barras BTS/DASH) é cancelada e recolhida também em falha de abertura/segmento inicial; `dl --atalho --abrir-pasta` abre o destino **efetivo** de cada lançamento (`AlbumResult.folder` via `pastas` do evento/JSON do delegado: vídeo direto sem `--so-videos` abre a pasta de vídeos, não a de músicas; álbum misto abre as duas; faixa/álbum/playlist/`--so-videos`/fila/retry nativo e delegado idem, delegado em sessão externa não abre — o pai abre uma vez) antes do resumo, com a falha dobrada num aviso só e nada depois dele; `retry --abrir-pasta` e `fila baixar/retry --abrir-pasta` passam a aceitar a flag, e a playlist `--so-videos` passa a emitir iniciado/concluído com o destino; pausa `--delay` anuncia motivo/retorno no banner (`Pausa · volta em 20 s`, ≤32; idem limite de banda, aguardando vaga e retry do download); `TIDAL_DL_DEMORA=off` cala também o evento interno do banner; `inspect --completo` (arquivo e pasta) lê/decodifica no executor de scan, sem travar o vigia de demora. Sem tag/release/PyPI nesta fatia.
- **Correções devin-ai do PR #158, 2ª rodada — escopo do `--abrir-pasta` (sem lançamento):** no terminal, `dl @fila`/`fila baixar --abrir-pasta` captura o JSON interno do delegado (subprocesso, no mesmo processo, outro programa/perfil) e o pai abre os destinos efetivos uma vez, deduplicados e colapsando subpastas — antes o delegado não recebia a opção da rodada nem devolvia caminhos (JSON só no Atalho/retry) e o pai abria a raiz; flag guardada num item (ou `abrir_pasta = true` no config do dono, sinalizado no JSON) abre só as pastas daquele item, sem abrir nativo/outros delegados da mesma fila/retry; `--playlist-as-albums` abre a playlist e as pastas finais dos álbuns de áudio (além de vídeos do álbum misto); `fila retry`/`retry --abrir-pasta` sem falhos (e fila vazia/rodada sem download) não abre a raiz configurada — fallback de raiz só no `--tag-only`, inclusive delegado (raiz do perfil do dono no JSON); delegado que baixou sem informar `pastas` avisa dobrado no resumo do Atalho mesmo abrindo outros destinos, sem nada depois dele. Sem tag/release/PyPI nesta fatia.
- **Correções devin-ai do PR #158, 3ª rodada + CI Windows (sem lançamento):** discografia delegada com `--abrir-pasta` não fecha mais sucesso quando um álbum falha antes de emitir evento (metadados indisponíveis): a falha é registrada com nome+motivo, entra na conta do resumo/JSON como item falho/parcial, o código de saída especial do Atalho (0 p/ o iOS) fica separado do resultado real e a fila guarda o link p/ o `retry` — inclusive defesa no pai p/ JSON multi-item com `ok=false` explícito sem falha contada (um item só 13/13 continua completo); destinos do `--abrir-pasta`/`--playlist-as-albums` deduplicam resolvendo cada pasta distinta uma vez só (antes quadrático: 500 pastas ≈ 9,5 s mesmo sem abrir pasta), com ancestralidade por conjunto; `--tag-only --abrir-pasta` na fila abre a raiz do perfil ativo do item local junto com a pasta do delegado de outro perfil (antes só a do delegado abria), sem abrir a raiz local em fila só de delegados/vazia; comando manual `ULTRA_DL_<PROGRAMA>_CMD` com caminho Windows (`C:\...\tdl-falso.bat`) não perde mais as barras no parse (regra `CommandLineToArgvW` da ponte cross-platform) — era a falha dos jobs Windows 3.10/3.13 do CI, com Linux verde. Sem tag/release/PyPI nesta fatia.
- **Correções devin-ai do PR #158, 4ª rodada (sem lançamento):** `--tag-only --abrir-pasta` de álbum local com `--so-videos` guardada no item abre a raiz de **áudio** do perfil ativo (tag-only só reaplica tags em música já baixada), não a de vídeos — na fila mista, raiz de áudio do item local e pasta do delegado abrem separadas; mesma regra no fallback direto e no JSON do delegado sem lançamento. Álbum delegado que falhou antes dos metadados (`total=0` explícito, 1 falha do álbum) não tem a falha somada como faixa no resumo: 4/4 prontas e parcial, nunca 4/5; inferência de total só p/ campo omitido/``None`` (JSON antigo), também no detalhe da fila. Sem tag/release/PyPI nesta fatia.
### Adicionado
- **Atalho: banner aberto sempre fecha, exatamente uma vez (sem
  publicar):** posse do banner sobrevive à transferência p/ o
  emissor; qualquer saída -- erro de sintaxe/validação, dry-run/
  simulação, exceção, ajuda tardia, `SystemExit`, saída forçada
  do vigia -- fecha com `progress --done` uma vez (`finally` do
  `main` + `atexit`), sem fechar o banner do pai delegado/canal/
  `SEM_DONE`. `dl --atalho --dry-run LINK` não abre banner após o
  config (resumo preservado, sem telas); se já abriu, fecha no
  fim. Abreviação longa única do argparse (`--dry`, `--sim`,
  `--per`, `--max`) reconhecida pelo filtro da partida.
- **Artifact do changelog automático (sem lançamento):** o `changelog.yml` fixou o reutilizável do qobuz-dl-ultra no commit `e83b2578` (pin SHA, nunca `@master`; já com `job.workflow_sha` no checkout do gerador e provedor muse primeiro na cadeia, `MODEL_API_KEY`), que publica o resultado como artifact `changelog-<tag>` com um único arquivo `changelog.md` integral na execução daqui, antes do passo da release; na próxima versão, release com corpo vazio, esperar o workflow terminar e colar o `changelog.md` do artifact inteiro, sem descrição manual. Sem tag/release/PyPI nesta fatia; prova real só na próxima tag.
- **`adicionar` top-level (paridade ultra-core/qobuz, sem lançamento):** `tidal-dl adicionar LINK...` e `python3 -m tidal_dl adicionar LINK...` (apelido `add`; também `fila add` e porta leve `add`) são exatamente o `fila adicionar` — mesma fila única compartilhada, confirmação em texto puro com o nome (`[ TIDAL · ÁLBUM ] Artista — Título`), sem login, assistente nem ler config. Flags de download depois do link (ex.: `-q 4`, `--max-workers 1`) ficam guardadas no item p/ o programa dono baixar com elas (item próprio com flags delega ao dono mesmo no mesmo perfil, herdando o destino da sessão se não pediu pasta própria; opções da rodada (`--eps`, `--limit-rate`...) valem como base e as do item vencem, delegado não abre o assistente com configuração pendente, flag que não baixa (inclusive abreviada, como `--dry-r`) falha o item com instrução em vez de sucesso sem baixar, e o arquivo do item é gravado só do dono (0600) porque flags podem trazer proxy/webhook); `--perfil NOME` fica gravado no item (mesmo link em perfis diferentes são pedidos distintos) e `--simular` mostra o que entraria sem gravar, migrar nem consultar o nome. `--help` antes do link mostra a ajuda; depois do link é flag guardada. Link inválido sai 2 sem devolver query/token, `--proxy` explícito vale só p/ consultar o nome (inválido sai 2 sem adicionar) e o `listar` indica `(flags guardadas)` sem mostrar valores. Home/ajuda/completion/README/docs do Atalho/wiki atualizados; sem tag/release/PyPI nesta fatia.
- **Thread de fundo sem herdar contexto (canário 3.15t, sem lançamento):** auditoria da mesma classe dos achados do canário do qobuz — aqui não havia `os.path.commonprefix` (só `commonpath`, o correto) nem `asyncio.get_event_loop_policy`/`set_event_loop_policy`/`get_event_loop()` em produção (guarda de teste ampliada com `commonprefix` e `get_event_loop_policy`), e `DeprecationWarning` do pacote já é erro no modelo colável de Python novo. O vazamento existia na forma: no build free-threaded (3.15t) thread nova herda cópia do `contextvars` de quem a criou e no build com GIL nasce vazia, então orçamento HTTP/settings da operação vazariam para thread de fundo só num dos builds. Servidor local do login, prazo da consulta de nome da fila, vigia do Atalho (thread e timer), sonda de atualização da home e pools avulsos de `inspect`/relatório agora rodam com contexto vazio explícito (`auxiliares/executores.py`: `isolada`/`thread_isolada`/`iniciar_isolada`, compatível 3.10+); quem precisa do contexto continua propagando de propósito (`rodar`/`asyncio.to_thread`, vista/settings). Sem mudança de uso/config; sem tag/release/PyPI nesta fatia.
- **urlsplit do Python 3.16 (sem lançamento):** porta inválida passa a levantar `ValueError` já no `urlsplit`/`urlparse` (antes só ao ler `.port`); todos os pontos que recebem URL de fora tratam com o mesmo erro/degradação — `parse_url` devolve `None`, playlist importada diz “Link não reconhecido”, hooks/ntfy degradam sem vazar token, URL de retorno do login colada e callback local dão o erro tratado de sempre, handler local responde 404. Grep de APIs removidas (`set_event_loop_policy`, `EventLoopPolicy`, `iscoroutinefunction`, `is_reserved`, `__loader__`, `utcnow`, `get_event_loop()`): nenhuma em produção, guardado por teste.
- **CI semanal/manual de Python novo (ativo, sem lançamento):** workflow `.github/workflows/tests-python-novo.yml` ativo e modelo `docs/ci-colavel/tests-python-novo.yml` sincronizado byte a byte: só `schedule` semanal + `workflow_dispatch`, nenhum minuto de PR; 3.15t free-threaded como job normal, 3.16-dev experimental com `continue-on-error`; instalação mínima sem `[all]`, `--only-binary=:all:` no 3.15t, `DeprecationWarning` do pacote como erro e sem `PYTHONUTF8` forçado. Contrato guardado por `tests/unit/test_ci_colavel.py`.
- **Encoding de subprocesso UTF-8 (sem lançamento):** todo filho com saída em texto (delegação da fila ao programa dono, notificação, ffmpeg do `inspect`) lê com `encoding="utf-8", errors="replace"` e o ambiente delegado/hook/`update` leva `PYTHONIOENCODING=utf-8` — no Windows cp1252, acento/emoji do nome não vira mojibake nem quebra a leitura do JSON do Atalho. Auditoria de `open`/`read_text`/`write_text` em produção e testes: Ruff `PLW1514` (preview ligado só p/ a regra valer) com baseline zero. Sem config nova; sem tag/release/PyPI nesta fatia.
- **Nome na fila por qualquer porta (sem lançamento):** item que entrou na fila única por outra porta (o ultra-core delega a consulta ao dono) com o cache vazio e link sem trecho legível agora é nomeado **Artista — Título** em todas as superfícies do tidal — `adicionar`/`listar`/`nome`/`remover`, `retry --simular`, banner e resumo do retry/consumidor. Porta leve `python3 -m tidal_dl.fila [--dir PASTA] nome LINK` (e `tidal-dl fila nome LINK`, a reserva que o ultra-core captura em instalação separada) devolve texto puro pt-BR de uma linha (`[ TIDAL · ÁLBUM ] Artista — Título`), código 0 degradando p/ tipo+id com `Sem o nome: <motivo curto>`; `buscar_nome`/`ultimo_erro` respondem à delegação do núcleo (ultra-core PR #54, mesmo contrato do qobuz PR #105). Prazo total curto: até 4 s por consulta incluindo credencial, renovação do token em HTTP 401 e a segunda tentativa, orçamento de 8 s de rede por comando, link repetido consulta uma vez só; nome real gravado no `nomes.json` compartilhado, slug do Qobuz só exibição (nunca gravado como nome confirmado nem bloqueando o nome real), nome aprendido no item alimenta o cache, cache legado sem programa só vale p/ Qobuz, nome numérico vale (playlist `2026`, com criador quando a API traz) exceto o próprio id. Nome/motivo da API, do cache e do JSON do dono sanitizados p/ uma linha sem ANSI/controle/query/token/JSON; proxy da consulta só num opener local (nunca reconfigura `--proxy`/`--limit-rate` do download; `proxy = off` é ausência de proxy); `ULTRA_DL_FILA_REDE=0` desliga a consulta. A consulta usa o perfil gravado no item (credencial/proxy/renovação dele, sem trocar o ambiente; mesmo link em perfis diferentes são consultas distintas), o slug do Qobuz é de cada variante do link, `retry --simular` nunca renova/grava credencial em HTTP 401 (só atualiza o cache de nomes e degrada com o motivo de sessão) a busca de nome do banner do retry roda fora do laço, sem expirar a marca `ativo` da fila numa sequência de consultas lentas com delegação falhando (Ctrl+C nessa consulta devolve o item a falho/pendente), a consulta nunca regrava o `config.ini` do perfil (`persistir=False`, nem autocorreção de container antigo) e o proxy do perfil do item vale num opener local mesmo com a rede do perfil ativo já aplicada (override `--proxy`/`TIDAL_DL_PROXY` continua vencendo, `TIDAL_DL_PROXY=off` é direto e o proxy herdado do sistema (`HTTPS_PROXY`) continua valendo p/ item sem proxy próprio). Ponte/reserva compatível com o ultra-core publicado 0.9.4, pin inalterado; sem tag/release/PyPI nesta fatia.
- **Modo retry da fila (desenho aprovado pelo Eduardo, sem lançamento):** `tidal-dl retry`, `tidal-dl fila retry` e `python3 -m tidal_dl.fila retry` baixam de novo só o que faltou/falhou na fila única compartilhada (o mesmo contrato do `udl retry`): só itens `.falhou` na ordem original, um por vez, Tidal nativo e Qobuz delegado ao dono com o perfil/flags do item, pendentes intocados, prontas puladas pelo já-existe, completou sai da fila, faltou continua falho com falta/motivo real em pt-BR e tentativas+1, uma passada por comando. `retry N` tenta só o N-ésimo falho, `--simular` lista sem baixar nem mexer (mesmo com outro consumidor ativo), sem falha devolve `Nenhuma falha para repetir.` com código 0, login/dono ausente fica falho com instrução e os demais seguem, consumidor ativo avisa sem mexer e Ctrl+C devolve o atual a falho sem somar tentativa (órfão de retry morto pelo sistema volta a falho, não a pendente). Banner em telas ≤ 32 (`Retry 1/3 · KATSEYE — WILD`, sem `Retry 1/1`, `Retry · falta 1 faixa`; delegado em sessão externa com `ULTRA_DL_FILA_MODO=retry`) e resumo texto puro `✓ Retry · 13/13 faixas` com nome/novas/já estavam; JSON parcial do dono lido mesmo com código 1 e álbum completo 13/13 nunca vira falha por código/contador (caso real do Atalho). O resumo do baixar passa a indicar `tidal-dl retry` (o `repetir` continua existindo, só devolvendo para pendente); home com a linha `retry` (só o rótulo em accent). `retry PASTA` e `retry` sem falho mantêm a sentinela dos álbuns já baixados. Ponte/reserva local compatível com o ultra-core 0.9.4 publicado (sem retry/Atalho-32), item JSON do núcleo novo lido/preservado, pin inalterado; sem tag/release/PyPI nesta fatia.
- **Atalho em 32 caracteres (desenho aprovado pelo Eduardo, sem lançamento):** o banner do iOS passa a caber sempre em 32 caracteres, com rotação de 2,5 s (progresso como tela-casa, metade do tempo), sem prefixo que não informa (`Fila 1/1` e `Álbum 1/1` saem; `Fila 2/5 ·` só com mais de um link), nome com corte no meio das duas partes (artista longo não come o título), etapa de mapa curto conhecido (nunca a linha crua do terminal truncada) e espera/retry/travamento preemptando a rotação. No sequencial, a faixa atual aparece com o percentual dela (`07/13 · Hootie Frutti · 62%`); no paralelo, agregado, em voo por fase (`4 baixando · 1 na letra`), última pronta rotulada e falhas sem sumir da tela (evento interno `faixa_fase`, só assinantes). Parcial vira estado próprio: `⚠ Parcial · 12/13 faixas` na primeira linha, nome, faixa que faltou e motivo curto em pt-BR no resumo e no JSON interno entre programas (`prontas`/`total`/`faltaram`/`parcial`), delegado agregado mesmo com código de saída 1, nome aprendido gravado no item e no cache (nunca só o ID, nunca `saiu com código 1`), `.falhou` + `repetir` baixando só o que faltou. O resultado do Atalho continua só texto puro, fechando os 10 vazamentos da suíte anterior (query de URL, `FORCE_COLOR` sem TTY, stderr do delegado no processo, `--progress-json` e `--events -` no modo Atalho). Ponte/reserva local compatível com o ultra-core 0.9.4 publicado, sem subir o pin; sem tag/release/PyPI nesta fatia.
- **Testes do Atalho em texto puro (sem mudar produção, sem lançamento):** pedido do Eduardo — tudo que volta como resultado para o Atalho iOS tem que vir em texto, e testar antes de mudar (mesma fatia do ultra-core, vista do tidal). Novo `tests/unit/test_atalho_texto.py` (47 testes, 37 passando + 10 `xfail(strict=True)` de vazamento conhecido) caracterizando o contrato em todas as superfícies: porta leve `python3 -m tidal_dl.fila adicionar|listar|nome|repetir|limpar|remover`, `tidal-dl fila ...`, `dl --atalho @fila`, `dl LINK @fila`, `dl --atalho LINK`, delegação ao Qobuz capturada sem ecoar o JSON do filho, sessão externa e `--atalho-json` interno só para o pai capturar, banner/andamento, home/`--version`/erros e códigos de saída — sem JSON cru, ANSI, caixa de terminal, traceback ou token/query no resultado. Os 10 xfail nomeiam o que ainda vaza (query via `link_curto`, `FORCE_COLOR` na porta leve, stderr do dono na delegação no processo do a-Shell, `--progress-json`/`progress_json` e `--events -`/`events_file=-` junto do `--atalho`), como evidência para a correção que o Eduardo decidir; produção intacta, sem tag/release/PyPI.
- **Fila única compartilhada (udl, Qobuz e Tidal; desenho aprovado, sem lançamento):** `fila` e `@fila` passam à fila única do ultra-core (`<config ultra-dl>/fila`, um arquivo por item `.link`/`.andamento`/`.falhou`, marca `ativo`, `nomes.json` compartilhado com o programa na chave; `ULTRA_DL_FILA_DIR` muda o lugar para os três e as variáveis antigas apontam para o mesmo lugar). Como o ultra-core publicado (0.9.4) ainda não traz a fila compartilhada, o tidal usa ponte/reserva local no mesmo formato e caminho (feature detection), sem subir o pin. `python3 -m tidal_dl.fila` continua leve e aceita link do Qobuz igual; `tidal-dl fila adicionar|listar|nome|repetir|limpar|baixar|remover` enxerga os mesmos itens em qualquer porta, com o programa em cada item. `dl --atalho @fila` (e `fila baixar`) baixa os do Tidal nativamente e delega os do Qobuz ao dono na ordem global intercalada: link adicionado durante a rodada entra, um consumidor ativo compartilhado, falha vai para `.falhou` e volta com `repetir`, Ctrl+C devolve o item, programa dono ausente falha com instrução de instalação e os demais seguem, resumo final único com o programa por item (`[ TIDAL · ÁLBUM ]`, `[ QOBUZ · PLAYLIST ]`, `[ LINKS QUE FALHARAM ]`) e anel por link com prefixo `Fila i/N`. Delegado roda em sessão externa (`ULTRA_DL_FILA_SESSAO=1`, `ULTRA_DL_FILA_POSICAO=i/N`): banner com prefixo, resumo do link suprimido e só o JSON (`--atalho-json`, agora com `programa` e `itens`) para agregar. Perfil não cria fila separada: vai gravado no item e a delegação usa esse perfil no dono. Migração das filas antigas do Tidal (padrão e perfis) sem perda, idempotente, com backup marcado e importação posterior do que versão antiga ainda gravar, só sem consumidor ativo. Nome legível do outro serviço sem inventar (cache compartilhado, slug do link e API pública do Qobuz sem token alheio). Home/ajuda com a mesma linha de fila dos irmãos; sem config/dependência nova (a-Shell, Python puro 3.10–3.15); sem tag/release/PyPI nesta fatia.
- **Desempenho nos outros modos (sem lançamento):** sessão de leitura local (`tags/sessao.py`, ponte compatível com o ultra-core 0.9.4 publicado: um parse entrega tags/capas/duração/MD5/qualidade real, equivalência testada com o núcleo em FLAC/MP3/M4A) aplicada a tags retroativo (pré-varredura reaproveitada com assinatura, dimensões de capa sem reter bytes, índice de faixas do álbum), lyrics (snapshot/gravação/estado depois na mesma sessão, dedup de rede da mesma faixa incluindo negativo), inspect (um parse, pasta paralela limitada, `--completo` decodifica uma vez só integridade+volume), relatório/duplicates/sync-db (um parse; `--por-isrc` um walk/parse; sync-db cache de ISRC sem sleep repetido), staging do download (qualidade+COMMENT numa abertura, sem probe final redundante) e `--tag-only` sem O(N²) (índice por álbum + dedup em lote). Sync-playlist remove órfãos de links em lote e casa sem tag por índice ISRC/(título,artista); índice `.tidal-faixas.json` em memória com flush em lote/fim; progresso retroativo append-only com compactação (crash/linha rasgada preserva resume); fila adiciona/reivindica/nomeia em lote sem reler por item; cache de pasta do álbum por `album_id`, listdir/sentinela/identidade por assinatura e relatório de download com coalescência real concorrente; inventário único da biblioteca para library review/cleanup (fora do event loop)/doctor (catálogo e sentinelas do núcleo mantêm o walk deles, sem API de injeção no 0.9.4); watch incremental (mtime de pastas + arquivos quentes + fatia rotativa, lyrics só nos alterados); duplicates com destino indexado e diário append-only antes de mover (undo após crash); SQLite em lote no dedup (ponte local com feature detection) e favoritos com `upsert_albums` em blocos. Sem mudança visual/de fluxo, sem config/dependência nova (a-Shell conferido: só biblioteca padrão, escrita nas pastas configuradas); sem tag/release/PyPI.
- **COMMENT com categorias e endereço fixo (desenho aprovado, sem lançamento):** cada parte do COMMENT mora num slot que nunca muda — 01 ORIGEM, 02 QUALIDADE, 03 FAIXA, 04 LINKS DO SERVIÇO, 05 LINKS EXTERNOS (Apple), 06 CAPA, 07 LETRA, 08 NOTAS — com cabeçalho de categoria só no painel (na tag vão as linhas de sempre, na ordem canônica), slot vazio colapsando sem placeholder e nota do usuário sempre na categoria 08, no fim. Valor novo troca só o slot dele, em todos os caminhos: download/re-download (sem capa/letra/links Apple novos, os slots antigos ficam — antes o re-download substituía o COMMENT inteiro e as linhas sumiam mesmo com capa/letra no arquivo, paridade com o qobuz), `tags` (links que faltam entram em 04/05, fragmento parcial antigo ganha a espinha que faltar no lugar certo, qualidade entregue preservada), `--covers-only` (troca 05/06 no lugar, sem descer para o fim e sem regravar só para reordenar), `lyrics` (troca 07 no lugar, nota continua em 08) e offline. Decisão do Eduardo: o `tags` retroativo **força** a ordem canônica mesmo quando a única mudança é reordenar — COMMENT fora de ordem, sem nenhum valor novo, regrava canônico (duplicata de slot fica a primeira, slot vazio colapsa, texto legado como `Cover:`/`Álbum na Apple Music:` preservado até a parte ser reescrita) e a segunda execução, já canônica, não muda nada; nos outros caminhos, só reordenar não é diff. Inspect e diff mostram o COMMENT agrupado por categoria com a coluna de valores fixa (sem `Máx. no Tidal:`, a coluna não anda), link segmentado dentro do retângulo como um link só. O registro único é o do ultra-core (`ultra_core.comentario`, ainda não publicado): a ponte `tidal_dl/tags/comentario.py` consome a API quando o núcleo presente a expõe e usa reserva local mínima testada com o ultra-core 0.9.4 do PyPI, sem subir o pin nem depender de publicação. Sem config nova (a-Shell intacto); sem tag/release/PyPI nesta fatia.
- **`organize`: relacionados da faixa/álbum e pasta vazia (desenho aprovado, sem lançamento):** relacionados da faixa pelo mesmo stem (`.lrc`, `.txt`, `.missing.txt`, `.cue`, `.log`, `.nfo` e capa da faixa, caixa-insensível) acompanham e são renomeados junto — antes cue/log/nfo/capa da faixa mudavam com o stem velho ou ficavam órfãos numa renomeação só da faixa; relacionados conhecidos do álbum (capa, `canvas.mp4`, sentinela `.streamrip.json`, `.tidal-faixas.json`, `.report.json`/`report.html`, booklet, `<Álbum> - Tracklist.txt`, `*.missing.txt` de faixa indisponível, playlist `.m3u`/`.m3u8`, arte em subpasta `Scans`/`Artwork`) só acompanham quando a pasta inteira do álbum muda para um destino único, preservando subpastas e ativos da pasta-pai no multi-disco; desconhecido, lixo de SO/temporário (`.DS_Store`, `Thumbs.db`, `desktop.ini`, `.part`, `.tmp`), link simbólico, álbum aninhado e arquivo na raiz da biblioteca ficam no lugar, com aviso, mantendo a pasta (decisão do Eduardo) — antes a varredura movia tudo, inclusive lixo de SO e não-áudio de álbum aninhado. Pasta esvaziada por esta execução (e pais vazios até, sem incluir, a raiz) é removida com `os.rmdir` revalidado na hora; raiz, symlink e pasta vazia pré-existente alheia nunca são apagados, e sobrando algo a pasta fica com o motivo no resumo. `--dry-run` lista pastas que sumiriam/mantidas e avisos; o resumo separa acompanhantes da faixa × do álbum, pastas removidas/seriam removidas e mantidas; o journal registra pastas removidas/criadas e o `--undo` recria a origem e limpa o destino vazio (journal antigo, sem os campos, não apaga pasta nenhuma). Sem config nem dependência nova (a-Shell intacto); sem tag/release/PyPI nesta fatia.
- **Login deslogado com menu servidor no navegador ou QR, em qualquer perfil (desenho aprovado, sem lançamento):** `tidal-dl login` sem sessão mostra o mesmo menu no perfil padrão, nomeado ou novo — 1) navegador com servidor local (Lossless/Hi-Res conforme o plano) ou 2) QR code/código de dispositivo (AAC 320 kbps) — com cabeçalho `Perfil:`/`Conta:`; a etapa 2 do assistente usa o mesmo menu + pular. Flags diretas `--navegador` e `--qr` (alias de `--device`, mutuamente exclusivas) vão ao método sem o assistente interceptar, inclusive em perfil novo; já logado sem flag pergunta manter/trocar e flag explícita avisa que substitui a sessão daquele perfil. O navegador sobe servidor só em `127.0.0.1:11112` (ao lado da 11111 do qobuz): com redirect loopback registrado captura o retorno sozinho; no cliente embutido, sem prometer automático, abre página local com botão de autorizar e campo para colar a URL final na mesma sessão PKCE (token anti-injeção no formulário, sem logar código), e porta ocupada/navegador que não abre/timeout de 5 min caem para a colagem no terminal sem recomeçar. Enter abre, `u` só mostra o link, `v` volta ao menu; headless não abre nada sozinho. Falha/Ctrl+C volta ao menu do mesmo perfil; sucesso mostra conta, método, qualidade real liberada e onde o token foi salvo; perfil novo que só logou fica marcado para retomar o assistente da etapa 3 sem repetir o login. Sem dependência nova; validação em conta real/iPhone/a-Shell pendente.
- **Retroativo de tags agrupado por álbum + gênero posto (desenho aprovado, sem lançamento):** o `tags` agora agrupa a exibição por álbum como o qobuz, sem intercalar -- pré-varredura dos IDs gravados (faixa resolvida pela API com cache reaproveitado), pool paralelo bufferizando os blocos até fechar cada álbum, painel `ÁLBUM` uma vez por álbum (Título/Artista/Tipo/Faixas N de M/Gênero com a fonte/Capa reaproveitada com aviso único; tela estreita do iPhone/a-Shell com painel curto), posição `[01/12]`/`[CD1 01/10]` no bloco e grupo final `SEM ID DO TIDAL`; `--limit` corta antes de agrupar e o resumo ganha Álbuns e "Gênero posto em N faixas (X Tidal, Y Apple)". O gênero é posto de verdade no modo padrão e no `--tags-only` (antes só completava vazio): cadeia faixa Tidal -> álbum Tidal -> Apple, vários sem repetir, substituindo o existente conforme o `multi_tags` (ligado: valores separados em FLAC/MP3 `TCON` ID3 v2.4/M4A `©gen`; desligado: texto único `"Rock, Pop"`); sem gênero em nenhuma fonte o existente válido fica (vazio nunca apaga), sentinela (`None`/`Unknown`) sai, `no_genre_tag` remove, `--covers-only` não toca no gênero (painel aparece mesmo assim) e `--offline`/sem ID só converte o existente conforme o `multi_tags`, sem painel nem busca. Corrigido o bug do `GENRE=["Rock, Pop"]` atravessando o multi como um valor só (e o inverso offline, valores separados que não juntavam com o multi desligado). Sem dependência nova (a-Shell intacto); validação em conta real/iPhone/a-Shell pendente.

### Corrigido
- **Atalho: resultado é só o resumo total da fila (master, sem lançamento):** barra tqdm/progresso (`0%...100%` com tamanhos/tempos), log, caixa, ANSI, JSON e aviso/erro intermediário não atravessam mais para o resultado devolvido ao Atalho, independente do tipo de conteúdo (faixa/álbum/playlist/vídeo), sequencial ou paralelo, sucesso/parcial/falha/retry e da porta (`dl` direto, `@fila`, `fila baixar`, `retry`, `adicionar`, delegado `udl`/fila única por subprocesso ou no mesmo processo, stdout e stderr capturados). Durante a execução só o banner do Long Command avisa (comando `progress`); aviso/erro relevante (login, fila ocupada, destino fallback, letra/capa, blacklist, hook) é recolhido, limpo de ANSI/query/token e dobrado no bloco `[ AVISOS ]` do resumo, preservando nome (inclusive nome de cada faixa avulsa), parcial/falha com motivo real e instrução de retry. `--progress-json`/`--events -`/`-v`/`--log-level` junto do Atalho não vazam JSON/log; `retry` sem falha/ocupada devolve só o texto final; delegado sem JSON preserva o motivo real da saída capturada. PyPI segue 0.5.11; sem tag/release/PyPI nesta fatia.
- **`inspect` não quebra mais com numpy presente mas falhando (a-Shell, sem lançamento):** `python3 -m tidal_dl inspect` saía como "Não foi possível ler esse arquivo: descriptor '__name__' for 'type' objects doesn't apply to a 'numpy._ArrayFunctionDispatcher' object" porque só a ausência do numpy/ffmpeg degradava — exceção do cálculo espectral escapava e derrubava o relatório inteiro. Agora qualquer falha da análise opcional (espectral ou `--completo`, arquivo/pasta/resumo/JSON) degrada com motivo em pt-BR (`disponivel=false`/`ok=null`), sem marcar o áudio como corrompido, e o resto do relatório sai igual.
- **`organize`: paridade reversa com os reforços devin do qobuz PR #95 (sem lançamento):** faixa que é link simbólico nunca é movida nem vira cópia (fica no lugar, com aviso, e os relacionados do álbum ficam com ela — antes o link era movido como faixa comum e entre volumes a cópia seguiria o link, com o undo devolvendo arquivo comum); link apontando para faixa que seria movida bloqueia o álbum para não quebrar o link (relativo, absoluto e biblioteca acessada por link, via `realpath` dos dois lados), salvo renomeação só de caixa em volume que ignora caixa; `Scans`/`Artwork` com faixas próprias (inclusive só link) é álbum aninhado e a capa dele não acompanha o álbum externo; ativo guardado na subpasta do disco (`Disc 1/cover.jpg`) segue as faixas para a pasta de disco canônica (`CD 01`), sem recriar a pasta velha ao lado; entre volumes a cópia vai para temporário exclusivo no destino e só publica o nome final com a cópia integral (falha no meio não deixa faixa truncada bloqueando o destino nem sobrescreve; erro que não é `EXDEV` não cai mais para cópia); origens indexadas por álbum no plano. Rodada devin deste PR também corrigida: desfazer diário legado entre volumes recria o link com o mesmo alvo (válido ou quebrado) em vez de restaurar cópia do alvo, link cujo alvo tem grafia diferente da faixa (APFS que ignora caixa) bloqueia pela identidade da mesma entrada — pai idêntico e nome do alvo ausente como entrada distinta na listagem, sem confundir entradas hardlink distintas que só diferem na caixa/acento em volume sensível, que continuam válidas (paridade com o achado devin do qobuz PR #96); rodada devin do PR de integração: destino ocupado por entrada distinta que só difere na caixa da origem planejada (duas letras `01. um.lrc`/`01. Um.lrc`) bloqueia só o álbum no plano, sem abortar nem reverter os outros na execução, capa com a pasta só mudando de caixa no APFS não bloqueia e a checagem usa índice único de origens e o undo de troca com a pasta só de caixa restaura sem conflito — e ativo em subpasta que reúne faixas de vários discos fica com aviso em vez de ir para o CD da última faixa. Já valiam aqui e ganharam teste de paridade: destinos diferentes na mesma pasta e conflito só de caixa bloqueiam sem mover a capa, e o agregado de qualidade multi-disco já gerava uma pasta só com a qualidade mista real. Sem config nem dependência nova (a-Shell intacto); sem tag/release/PyPI nesta fatia.
- **`login` explícito em perfil novo não abre mais o assistente:** sem `config.ini` (perfil novo ou instalação nova), `tidal-dl --perfil teste-qr login --device` caía no assistente de primeira configuração, cuja etapa 2 tem Enter = navegador/PKCE — o `--device` era ignorado e, ao fim do assistente, o login rodaria de novo por cima. Agora `login` vai direto ao método pedido (ou ao menu servidor × QR, sem flag), como o `logout` já fazia; perfil novo que só logou retoma o assistente da etapa 3 no próximo comando comum, sem repetir o login. De quebra, dois furos apontados pelo devin-ai no PR: sem `config.ini` o login respeita `TIDAL_DL_DISABLE_KEYRING=1` (antes salvava no cofre e o download pós-assistente não achava a sessão) e o login com token só no cofre registra a pasta do perfil novo para ele aparecer em `config perfis`. Sem lançamento nesta fatia.

## [0.5.11] - 2026-12-22

### Corrigido
- **Paridade cross-platform com o ultra-core 0.9.3 (espelho do qobuz PR #93, PR #134):** a ponte já não delegava `ajustar_caminho_total` nem `backup_sem_segredos` ao núcleo (o corte multibyte do núcleo entra em laço infinito e o backup dele muda nome/redação), mas o backup daqui ainda usava o nome do núcleo (`config-backup-<carimbo>.ini`) e não redigia `proxy`. Agora vale o mesmo contrato do qobuz: `config.ini.backup.ini` ao lado do config, colisão com sufixo ` (2)` sem sobrescrever (destino explícito ocupado continua `FileExistsError`), redação de proxy (valor vazio, para o backup restaurado não bloquear downloads com proxy inválido — devin-ai), webhook/ntfy, de continuação multilinha com recuo maior que o da chave e de segredo com separador `:`; o teste espelhado do componente multibyte que travava a suíte do qobuz reproduziu erro aqui também (o piso de 12 caracteres levantava `ValueError` num componente curto que cabia truncado) e o corte agora desce até 4 caracteres sem preservar "extensão" longa demais. Cabeçalho vencido da ponte (dizia que o 0.9.2 publicado não trazia a plataforma) atualizado para o 0.9.3. Apontamentos do devin-ai no PR #134 também corrigidos com teste: a extensão de mídia é preservada no limite do corte, o corte distingue pasta de arquivo (pasta `.mp3` abrevia e títulos que só diferem no sufixo multibyte não colidem) e a pasta abreviada não consome o orçamento da faixa. Pin `ultra-core>=0.9.1,<0.10` mantido sem subir o piso para o núcleo seguinte, com a degradação documentada.

## [0.5.10] - 2026-12-22

### Adicionado
- **Capa animada opt-in (canvas, sem lançamento):** `animated_cover = false` por padrão (config get/set/completar/preferências, assistente perguntando `Capa animada: [ Não ] Sim` e flag `--animated-cover` nos downloads). Ligada, quando o álbum traz `videoCover` no Tidal, baixa o vídeo curto em loop como `canvas.mp4` ao lado das músicas, uma vez por álbum (playlist como álbuns agrupa por álbum; faixa avulsa grava na pasta dela), com aviso único `CAPA ANIMADA: canvas.mp4 (uma vez no álbum)`. `cover.jpg`/capa embutida intactas, existente nunca sobrescrito (inclusive variante de caixa), sem canvas nada extra e sem erro, resposta que não é MP4 não vira arquivo e falha de rede/escrita vira aviso uma vez por destino sem derrubar as músicas; player sem suporte ignora o arquivo. Playlist comum não grava (nome colidiria entre álbuns). Sem dependência nova (a-Shell intacto). Sem tag/release/PyPI nesta fatia.
- **Tradução automática opt-in (sem lançamento):** `lyrics_auto_translation = false` por padrão (config get/set/completar/preferências, assistente perguntando `Tradução automática: [ Não ] Sim` com aviso explícito e flag `--lyrics-auto-translation` nos downloads e no retroativo `lyrics`, no padrão liga-só do `--lyrics-word-sync`). Ligada, usa o Google Tradutor web não oficial: as linhas da letra são enviadas ao Google e ela só entra quando nenhuma fonte traz tradução humana (motor no ultra-core, incl. lrc.red); o COMMENT marca `tradução automática`. O efeito depende do ultra-core novo: com o publicado 0.9.2 (sem o recurso, `OpcoesLetra` frozen sem o campo) o programa tolera o núcleo antigo sem erro e nada é enviado. No retroativo, bilíngue com a marca no COMMENT não conta como humana: só é trocada por tradução humana, nunca rebaixada nem apagada por resultado vazio. Sem tag/release/PyPI nesta fatia.
- **Pacotes PyPI prioridade 1+2 + QR de login (sem publicação):** `httpx[http2,socks]` (HTTP/2 quando `h2` presente e proxy `socks5://` sem instalar nada a mais), `segno` para QR no login por dispositivo em tela larga (endereço e código em texto abaixo; iPhone/tela estreita só endereço clicável e código, desenho aprovado), `packaging` na comparação de versão do `update`, extra `enhanced` com `aiolimiter` e ponte `auxiliares/utilidades.py` (núcleo > pacote avulso > reserva local) para limitador da API, trava do cache de nomes da fila e largura de texto; modelo `docs/ci-colavel/tests-crossplatform.yml` sincronizado com o ativo já colado (macOS só semanal/manual, fora de PR/push).
- **Cross-platform (adoção do ultra-core PR #34, sem publicar o núcleo):** ponte `tidal_dl/compatibilidade/plataforma.py` delega à API nova do núcleo quando ela existir no instalado e, enquanto o PyPI só tem a 0.9.2 sem `ultra_core.plataforma`, aplica a mesma regra localmente (pin `>=0.9.1,<0.10` intacto). Pastas nativas por sistema sem depender de platformdirs (Windows `%APPDATA%`, macOS Application Support, Linux XDG, Termux `~/.config`; iOS mantém `~/Documents/tidal-dl`), destino padrão Termux em `~/storage/shared/Download/TidalDownloads` com `termux-setup-storage`, expansão `%USERPROFILE%`/`$HOME`/`${HOME}` nas pastas, parse de comando na regra do Windows e executável `.exe`/`.bat`/`.cmd` (PATHEXT), terminal UTF-8 + VT na partida, orçamento de caminho (componente 255 bytes, total 260 no Windows, extensão preservada) e colisão caixa/NFC-NFD com sufixo ` (2)` na pasta do álbum/playlist e no arquivo final da faixa/vídeo, OSC 8 delegando ao `hiperlink` completo do núcleo quando presente (painel continua web-only), `completion powershell`, `hooks exemplos` (PowerShell/CMD/bash/Termux), `doctor --completo` (dispositivo, pastas nativas, terminal, fila, origem da regra), `config backup`/`config exportar` sem segredos (nunca sobrescreve), notificação opt-in (`notificar = true` ou `--notificar`), SIGTERM encerrando limpo com código 143 e workflow Windows/macOS nascido colável em `docs/ci-colavel/` e colado/ativado em `.github/workflows/tests-crossplatform.yml` em 2026-12-21 (modelo sincronizado com o ativo). Docs em `docs/CROSS-PLATFORM.md` e página de wiki preparada em `docs/wiki/Cross-platform.md`. Validação por simulação em teste no Linux e nos runners Windows/macOS do CI; aparelho Windows/macOS/Termux real pendente.
- **`--sem-videos`**: ignora os vídeos do álbum/playlist/artista e baixa só as músicas (cabeçalho avisa `Vídeos: N · ignorados (--sem-videos)`; vídeo direto avisa e não baixa; junto com `--so-videos` é erro claro). **`--abrir-pasta`**: abre o destino no gerenciador de arquivos ao terminar (Explorer/`open`/`xdg-open`/`termux-open`; iOS avisa sem rota).
- **`--so-videos`**: em álbum, playlist e artista (discografia), baixa só os vídeos e ignora as músicas; o cabeçalho avisa `Faixas: 0 · ignoradas (--so-videos)`, álbum sem vídeos avisa e não baixa nada, e o álbum não entra no banco de completos (um download normal depois não é pulado).
- **Vídeo TS sempre vira MP4**, independente de ffmpeg e do `--remux` (que é do FLAC): remux em Python puro (`downloads/ts_mp4.py`, H.264 + AAC sem re-encode, funciona no a-Shell), ffmpeg como plano B para codec fora disso; sem conversão possível o item falha em vez de entregar `.ts` como final. MP4 recebe as tags nativas (sem sidecar JSON).

### Alterado
- **Pasta só com o artista principal (sem lançamento):** `{album_artist}` e `{artist}` do `folder_format` mostram só o 1º artista principal (ex.: `Album/Artista A - Disco (2026) [FLAC 24／96]/`), no álbum, na faixa avulsa, na playlist como álbuns, na pasta de vídeo do álbum e no `organize` retroativo — antes o `album_artist` juntava todos os `MAIN` com vírgula e o `organize` relia a tag `ALBUMARTIST` unida recriando a pasta com todos. A escolha é pela lista estruturada da API/tag multivalorada, nunca um corte cego na vírgula: nome com vírgula (Tyler, The Creator; `artists_with_comma` protege o retroativo) fica intacto e compilação continua `Various Artists`. Tags, créditos, relatório e nome do arquivo seguem com todos os artistas; pasta existente não renomeia sozinha (`organize --dry-run` mostra antes). Sem config nova, sem dependência nova, versão 0.5.10 e pin do ultra-core intactos; paridade com o qobuz-dl-ultra.

### Corrigido
- **Docs vencidos corrigidos (sem publicação):** `SKILL.md` ganha o registro de 2026-12-22 (PRs #121/#122) e a §4 passa a 1407 testes sobre o ultra-core 0.9.2 do PyPI (cobertura medida 82,45%, piso 80%); `docs/CROSS-PLATFORM.md` e o README ganham a ressalva modelo × ativo do workflow cross-platform (idênticos no conteúdo que roda; falta colar só o cabeçalho de comentário corrigido no PR #122 no workflow ativo para voltar a ficar byte a byte); `docs/wiki/Inspect.md` sincronizado com a página da wiki-temp (sem perder o detalhe do COMMENT legado MP3) e fonte `docs/wiki/Cross-platform.md` atualizada; a branch `wiki-publicacao-temp` ganha a página `Cross-platform.md` (23 arquivos em `wiki-temp/`, link no `_Sidebar`, base `master` `d216765`/PR #122), sem rodar o workflow de publicação.
- **Cabeçalho vencido do workflow cross-platform:** o modelo em `docs/ci-colavel/tests-crossplatform.yml` e o workflow ativo `.github/workflows/tests-crossplatform.yml` (idênticos byte a byte) ainda diziam "enquanto não colar, ele NÃO roda", embora o workflow esteja colado/ativo desde 2026-12-21 (commit `33ec126`). Cabeçalho corrigido no modelo (`docs/ci-colavel/`); o ativo recebe o mesmo cabeçalho quando o Eduardo colar o modelo por cima (o app não grava em `.github/workflows/`), voltando a ficar byte a byte; nenhuma mudança de comportamento/CI. Sem publicação.
- **Ordem da fila no Windows:** `time.time_ns()` lá tem resolução de ~15 ms, então dois links adicionados em seguida empatavam no instante do nome do arquivo e o UUID desempatava ao acaso, embaralhando a ordem de download (2 falhas no job Windows Python 3.10). Agora o nome novo fica estritamente um passo acima do maior instante já na pasta (mesma correção do qobuz-dl-ultra), valendo para `adicionar` e para o link falho registrado pelo consumidor; arquivo alheio na pasta da fila não derruba a adição. Sem dependência nova, só biblioteca padrão (a-Shell intacto). Sem publicação.
- **CI Windows/macOS ativo e suíte corrigida nos runners:** o workflow `tests-crossplatform.yml` foi colado/ativado em 2026-12-21 (`windows-latest` + `macos-latest`, Python 3.10/3.13) e o modelo em `docs/ci-colavel/` foi sincronizado byte a byte com o ativo (`macos-latest`, `-ra --tb=short`, artefato JUnit com `always()`). A 1ª execução expôs: no Windows, o `tests/conftest.py` importava `prompt_toolkit.input.vt100`, cujo módulo tem `assert sys.platform != "win32"` (`AssertionError`, não `ImportError`) e derrubava a coleta inteira — agora a guarda do terminal real usa `Win32Input` no Windows e mantém `Vt100Input` nos POSIX/iOS (a-Shell intacto, conferido contra a documentação oficial holzschu/a-shell: Python puro via pip, sem dependência nova); no macOS, `resolver_executavel` tentava `.EXE` antes de `.exe` e, em filesystem sem distinção de caixa (APFS/NTFS), devolvia o caminho com a caixa errada — a ponte local agora espelha o núcleo (minúscula primeiro, `PATHEXT` do ambiente filtrado pela lista segura); e o teste da capa variante de caixa provava a preservação com `exists(cover.jpg)`, que no APFS/NTFS enxerga o próprio `Cover.JPG` — agora confere a listagem exata. A mesma execução expôs ainda, no Windows/macOS: caminho longo do tmp do macOS partindo o nome do arquivo no painel do `--find-duplicates` (teste compara sem bordas/quebras); asserts de chmod 600 sem guarda POSIX (no Windows é ACL, o `doctor --fix` já nem tentava); `.m3u8` com separador `\` no Windows (agora sempre `/`, formato portátil); lista de URLs `.txt` salva em ANSI/cp1252 ou com BOM derrubando a leitura com `UnicodeDecodeError` (agora `utf-8-sig` + `errors="replace"`, URLs intactas); `HOME` do a-Shell terminando em `Documents/..` duplicando o `Documents` no caminho de config (normpath); testes com pressuposto POSIX de separador/shell (`/tmp/musica`, hook com `cat`/`printf`) ajustados para o sistema; a detecção de iOS/a-Shell pelo marcador `Containers/Data/Application` no `$HOME` agora normaliza o separador (HOME simulado com `\` no runner Windows não casava e a fixture do container antigo caía inteira); a autocorreção de container antigo e o remapeamento de pasta também comparam com separador normalizado (o caminho POSIX gravado no config não casava com o marcador depois do `normpath` do Windows e nada era regravado), absoluto externo é preservado como veio (sem o `normpath` reescrever caminho do a-Shell com `\`/unidade), o join do resto não mistura separadores e caminho com raiz POSIX (`/private/...`) conta como absoluto mesmo no Windows/Python 3.13 (onde `ntpath.isabs` passou a exigir unidade/UNC e o caminho do a-Shell parecia relativo); e o teste de SIGTERM não mata mais o processo do pytest no Windows (`os.kill(pid, SIGTERM)` lá é `TerminateProcess`: a suíte morria na posição aleatória do teste, sem JUnit nem anotações das falhas seguintes — agora invoca o handler direto). Sem publicação.
- **Capa solta nunca sobrescreve nem derruba o download; COMMENT legado MP3 destrinchado:** `--so-videos` regravava um `cover.jpg` personalizado na pasta de vídeos e `OSError` ao gravar a capa solta (ex.: `Operation not permitted` no a-Shell) derrubava o álbum `--so-videos` e o álbum normal antes de qualquer item, e na playlist como álbuns derrubava cada faixa do álbum. Agora a regra é única em todos os fluxos (álbum, `--so-videos`, faixa avulsa, playlist como álbuns): `cover.jpg` existente nunca é sobrescrito (inclusive variante de caixa `Cover.JPG`, que no filesystem do iOS/Windows é o mesmo arquivo) e falha de escrita vira aviso uma vez por destino, com o download seguindo. No `inspect`, COMMENT legado de MP3 com as partes juntadas por ` | ` (inclusive a linha da letra depois dos links) é separado parte a parte: o link sai sozinho no valor dele e continua clicável como um só no painel `COMMENT`, e o `inspect --abrir` também o encontra. Conferido contra a documentação oficial do a-Shell (holzschu/a-shell: sandbox só gravável em `~/Documents/`, `~/Library/` e `~/tmp/`, `pip` só com pacotes Python puro): nenhuma dependência nova, só biblioteca padrão, nada gravado fora das pastas configuradas; confirmação no iPhone/a-Shell real pendente.
- **Apontamentos do devin-ai no PR #116 (`--so-videos`/MP4):** álbum com `--so-videos` usa fluxo próprio só na raiz de vídeo — não prepara, renomeia nem regrava a pasta/sentinela de áudio, então álbum parcial mantém as pendências p/ o `retry` (e nem a raiz de áudio é criada); `sync-favorites` não expõe mais `--so-videos` (sucesso só com clipes marcava o álbum completo no catálogo sem as músicas; chamada direta com a flag ligada nas settings também baixa o áudio); remux TS com áudio não preservável (AAC-LATM, AC-3/E-AC-3, DTS, MP2/MP3, dados privados) ou trilhas repetidas falha p/ o fallback ffmpeg em vez de publicar MP4 mudo registrado como bom; clipe repetido em playlist/álbum `--so-videos` vira um job só por ID com o resultado reaproveitado nas posições repetidas (e trava por vídeo nos demais fluxos), sem disputar temporários/arquivo final em paralelo. Rodada do devin-ai neste PR: o modo só vídeos nem calcula a pasta de áudio (caminho longo do Windows não bloqueia os clipes) e `save_cover_file` grava o `cover.jpg` na pasta de vídeos.
- **Pendências da auditoria final fechadas na 0.5.10 (sem lançamento):** tradução automática, capa animada (canvas), pasta só com o artista principal e QR de login, que entraram depois do bump e estavam em `[Unreleased]` acima da seção datada, agora fazem parte da seção 0.5.10; `requirements.txt` sincronizado com o `pyproject.toml` (`httpx[http2,socks]`, `segno` e `packaging`, que faltavam) com teste de sincronia para não divergir de novo; pin `ultra-core>=0.9.1,<0.10` mantido sem subir o piso, com a degradação documentada (a tradução automática só tem efeito com o ultra-core novo; com o 0.9.2 do PyPI ela é tolerada sem erro e nada é enviado ao Google); README ganha o QR do login por dispositivo (tela larga mostra QR com endereço e código; iPhone/tela estreita só endereço clicável e código). Sem tag/release/PyPI: a 0.5.10 segue preparada, só lança quando o Eduardo disser.

## [0.5.9] - 2026-12-21

### Adicionado
- Canário do tidal sem conta no caminho padrão, igual ao qobuz: workflow agendado roda só `tools/canary_check.py` (sem `user_id`, token ou secrets de sessão); `tools/canary_check_busca.py` virou opcional e pula com código 0 quando não há sessão definida, sem pedir nada.
- Canário da API igual ao do qobuz-dl-ultra: `tools/canary_check.py` confere sem conta o contrato de autenticação (`device_authorization`: `deviceCode`/`userCode`/`verificationUriComplete`/`interval`/`expiresIn`, e a URL PKCE) e `tools/canary_check_busca.py` confere com sessão real (`TIDAL_ACCESS_TOKEN`/`TIDAL_REFRESH_TOKEN` + `TIDAL_USER_ID` via ambiente, token nunca impresso) `sessions`, busca de álbuns, metadata/itens do álbum e presença de `manifest`/`audioQuality` no playback, sem baixar nada; mudança de formato vira falha nomeada e token expirado é distinguido de mudança de API. Workflow agendado `canary.yaml` (diário, com e-mail de alerta na falha) pronto para colar em `.github/workflows/`, pois o app não tem permissão de Workflows. Testes offline com respostas simuladas em `tests/unit/test_canary.py`.
- Cliente experimental da API v2 organizado em namespaces (`api.catalog`, `api.favorites`, `api.playlists`), com leitura de favoritos e playlists/itens somente via GET e paginação por cursor; métodos antigos de catálogo continuam como aliases e não há escrita em favoritos/playlists.
- Teste de sincronia de versão (`tests/unit/test_versao_sincronia.py`): `__version__`, `SKILL.md`, seção lançada mais recente do `CHANGELOG.md` e README (badge dinâmico, sem versão fixa divergente) precisam concordar.

### Alterado
- **Rótulo da capa:** álbum e playlist agrupada avisam uma vez que a capa do álbum é reutilizada em todas as faixas, sem repetir `capa Apple (HQ)`/`capa Tidal` na linha de cada faixa; faixa avulsa mantém o rótulo. A capa já era buscada/baixada uma vez por álbum.
- **Desempenho, segunda fatia (auditoria 2026-12-21):** executores dedicados (escrita/pós/scan, tetos 8/8/4) no lugar do executor padrão; janela DASH/HLS com escritora separada e orçamento de bytes prontos (~32 MiB no total, mínimo 8 MiB por faixa; retomada e ordem iguais); capa por tipo — álbum busca 1x e reutiliza em todas as faixas, playlist agrupa por álbum (tarefa compartilhada), faixa avulsa só a dela — com HEADs em paralelo e download em streaming do maior tamanho que couber no teto de 16 MiB (aborto no teto, sem baixar corpo inteiro para descartar em série); pré-checagem de já-existe antes de buscar capa/gênero (álbum/faixa/playlist; `cover.jpg` faltando e `--verify-download` continuam buscando); semáforo auxiliar contando letra/gênero/MusicBrainz/capa de playlist e vídeo do álbum dentro do orçamento rede/pós; prefetch dos metadados do próximo álbum em lote e discografia; pós-processamento num job só (probe → tags/capa uma gravação → `.lrc` → probe final, qualidade real intacta); histórico SQLite em lote (uma transação), `sync-db` com leitura em janela e marcas em lote, favoritos numa thread só; scan/duplicatas/identidade em janela de scan; progresso retroativo e report coalescidos (sem regravar JSON/HTML inteiro por arquivo/faixa). Medição offline (`tools/benchmark_desempenho.py`, mediana): capa Apple 0,175 s/39,0 MiB → 0,102 s/2,0 MiB; histórico 200 faixas 0,071 s → 0,002 s; progresso retroativo 300 arquivos 0,109 s → 0,010 s; scan 80×5 ms 0,408 s → 0,111 s; próximo álbum (modelo) 1,805 s → 1,304 s com prefetch. A barreira da largada (capa/gênero antes da linha `Baixando:`) foi mantida: removê-la mudaria o rótulo `capa Apple (HQ)` da largada, o que exige aprovação visual.
- **Desempenho dos downloads paralelos (auditoria 2026-12-20):** vídeo HLS em janela paralela ordenada (mesmo orçamento `--segment-workers` do DASH; AES e escrita fora do event loop, chave buscada uma vez por URI); letra e gênero em prefetch junto com o download (consumidos no pós, linhas da árvore na mesma ordem; candidata da engine de letras por thread, sem misturar faixas); gênero/capa/numeração da largada (álbum, faixa avulsa e playlist) em paralelo; locks por chave nos caches de álbum, capa e faixas do álbum (sem busca duplicada em playlist paralela); escrita BTS/DASH com buffer de 1 MiB fora do loop (retomada por Range/segmento só conta o já gravado; prefixo gravado na queda), partes BTS sem polling de barra (atualização por bytes gravados) e segmento sem cópia extra; gate `--adaptive-workers` com pipeline começando em `workers` (metade do teto `2×workers`, recuo/ramp-up iguais); conexões do httpx dimensionadas por `max_workers` (20/10 até 32/16); capa do Tidal em streaming com teto de 16 MiB (igual à Apple). Sem mudar comportamento, qualidade real, ordem de escrita nem a árvore. Medição offline reproduzível em `tools/benchmark_desempenho.py`: HLS 60 segmentos × 50 ms série 3,02 s → janela 6 em 0,52 s (5,9×, teto com latência simulada) e letra na vaga de pós 2,00 s → prefetch 1,20 s (1,7×, modelo). Classifiers Python 3.14/3.15 no `pyproject.toml`, combinando com a matriz 3.10–3.15 do `tests.yml`.
- **Paridade visual aprovada (config/inspect/auth):** `config set` mostra o painel `OPÇÃO ALTERADA` com Opção/Antes/Agora em `accent_color`, igual ao qobuz, sem a linha verde solta (ao trocar `accent_color`, o painel já sai na cor nova); `config preferencias` fecha no painel `PREFERÊNCIAS SALVAS` e `config completar`/`config perfis` usam o mesmo Painel com divisórias do qobuz. O `inspect` mostra os links dentro do retângulo `LINKS`, com rótulos legíveis (`Faixa no Tidal`, `Álbum no Tidal`, `Artista no Tidal`, `Faixa na Apple Music`...) e cada link como linha lógica única clicável via OSC 8 mesmo quebrando visualmente, sem quebra nem espaço na URL; a URL do login (PKCE/dispositivo) e o link do `inspect --abrir` (sucesso e erro) também saem no painel `LINKS`, sem URL solta fora de caixa. O `doctor` ganha o respiro final igual ao qobuz e a fila continua texto puro do Atalho. Como o ultra-core publicado ainda não tem a primitiva de painel de links, ela é ponte local documentada (`tidal_dl/ui/links.py`), para remoção quando o núcleo publicar. Testes capturando a saída em 40 e 80 colunas em `tests/unit/test_paridade_visual_links.py`.
- Downloads paralelos (álbum/playlist, com pipeline e `--adaptive-workers`) e os retroativos `tags`/`lyrics` rodam num pool de workers fixos com backpressure do ultra-core (`run_pool`, fila limitada): nenhuma tarefa/coroutine por faixa/arquivo é criada antes da vez do item, então lote grande não materializa o lote inteiro em memória. Ordem dos resultados, limites (`--concurrency`/`max_workers`, máximo efetivo 3 nos retroativos), árvore de downloads, falha por faixa como resultado de erro, exceção fatal cancelando o resto (item ainda na fila nem começa, inclusive erro de saída nos retroativos) e Ctrl+C (saída 130) continuam como eram — agora pelo contrato de erro fatal/cancelamento do pool do ultra-core 0.9.1 (`is_fatal`), sem as proteções locais que contornavam o pool 0.9.0 (supervisor, barreira e tradução de Ctrl+C no tidal). Dependência sobe para `ultra-core>=0.9.1,<0.10`.
- Política do Ruff ampliada de `E9,F` para `E,W,F,B,I` (ignorando só `E501`, linhas longas de textos de interface), com a baseline corrigida sem mudar comportamento: imports ordenados, `zip(..., strict=False)` explícito, variáveis ambíguas/`lambda` atribuída renomeadas/convertidas e lambda do HLS prendendo o segmento do laço.

### Corrigido
- Adaptador HTTP da capa Apple aceita a chamada de stream estilo httpx do ultra-core 0.9.2 (`stream("GET", url, params=...)`), sem quebrar o formato interno; sem isso a busca da capa Apple falhava com o núcleo novo e caía na capa do Tidal.
- Shim de capa importava `urllib` de `ultra_core.apple.capa`, removido no ultra-core 0.9.2, quebrando a importação do programa com o núcleo novo; agora importa da biblioteca padrão, compatível com 0.9.1 e 0.9.2.
- **COMMENT destrinchado e link um só dentro do retângulo (inspect):** o COMMENT não sai mais como valor único agarrado em `OUTRAS TAGS` — ganha painel `COMMENT` próprio, na mesma largura dos painéis vizinhos, com cada parte (`Fonte:`, `Qualidade:`, `Hi-res:`, `Duração:`...) na sua linha, rótulo em `accent_color`, valor na cor padrão e links (`Faixa Tidal:`, `Faixa Apple Music:`...) em linhas próprias; COMMENT colapsado numa linha só também é destrinchado pelos rótulos conhecidos. No painel `LINKS` (inspect, login e `inspect --abrir`) e nos links do `COMMENT`, a URL nunca vaza para fora do retângulo nem aumenta o painel: quebra visualmente dentro da caixa, bordas intactas, e continua um link só — cada segmento visual leva OSC 8 para a URI inteira, todos com o mesmo `id`, e clicar qualquer pedaço abre o endereço completo. Sem cor/TTY (`NO_COLOR`) ou no espelho do Atalho, a URL do `LINKS` continua inteira fora do painel, copiável. Testes em 40/72/80 colunas em `tests/unit/test_paridade_visual_links.py`. Confirmação do toque em cada segmento no iPhone/a-Shell real continua pendente.
- **Links sem cor voltam a ser copiáveis (paridade com o qobuz, PR #74):** sem cor/TTY (`--no-color`, `NO_COLOR`, pipe) ou no espelho do modo Atalho, sem clique OSC 8 para compensar a quebra, cada URL do painel `LINKS` agora sai inteira numa linha só, fora do retângulo, pronta para copiar — antes o `inspect` (relatório e `--abrir` com sucesso) mostrava a URL longa segmentada dentro da caixa, e copiar pegava só um pedaço com bordas no meio; login e erro do `--abrir` mostravam a caixa segmentada e ainda duplicavam a URL integral depois. Com cor/TTY e OSC 8, o painel segmentado clicável continua igual. Testes em 40 e 80 colunas em `tests/unit/test_paridade_visual_links.py`.
- Autocorreção de caminho de container iOS antigo, igual aos irmãos: `directory`/`video_directory` gravados com o UUID de um container antigo do a-Shell (reinstalação troca o UUID) e o mesmo sufixo `Documents/...` são regravados uma vez como `~/Documents/...` no `config.ini` (comentários e ordem preservados), e o aviso de destino indisponível some nas próximas execuções. Destino externo (iCloud/Arquivos) realmente indisponível é preservado como está, sem regravar, com fallback só na operação; `--dry-run` não grava nada. Confirmação no iPhone/a-Shell real continua pendente.
- `accent_color` com nome de cor (`red`, `vermelho`, `azul`…) não bloqueia mais o programa: a validação da tabela do ultra-core só aceitava `R;G;B` e um nome escrito à mão no `config.ini` derrubava login, `config show` e qualquer comando que carrega as configurações (código 2), enquanto a home degradava em silêncio para o azul-aço padrão. Agora nome básico válido (inglês/pt-BR, com ou sem acento) é aceito e aplicado de verdade (home, login, painéis), `config set accent_color red` grava o `R;G;B` canônico e valor inválido no arquivo cai na cor padrão com aviso claro no stderr (uma vez por execução, JSON do stdout intacto) e `WARN` no `doctor` — nunca bloqueia comando. A resolução é local (`configuracao/accent.py`) até o ultra-core aprender nomes de cor.
- Suíte de testes não depende mais do disco real: o cenário falso desliga a pré-verificação de espaço (a estimativa do álbum derrubava o teste em máquina/tmpfs com pouco espaço livre; o teste da checagem liga `check_storage` explicitamente) fixa `video_directory` dentro da pasta temporária e roda o assistente de primeira configuração com cwd temporário (testes gravavam `TIDAL Vídeos/` e `TidalDownloads/` na raiz do repositório).
- `mypy tidal_dl` limpo também sem os extras opcionais `keyring`/`platformdirs` instalados (imports com guarda ganharam `ignore_missing_imports`, como `numpy`/`acoustid`); no CI de qualidade isso removia o erro permanente de `platformdirs` ausente.
- `mypy tidal_dl` limpo também sem os extras `video` (`cryptography`, import com guarda em `downloads/hls.py`) e `speed` (`rapidfuzz`, em `auxiliares/fuzzy.py`) instalados: faltavam os `ignore_missing_imports` dos dois — o CI de qualidade instala o extra `video` e não via os 2 erros `import-not-found` de um ambiente só com o núcleo/dev-full (o `rapidfuzz` estava mascarado pela baseline `ignore_errors` do módulo). O `brotli`, também do extra `speed`, não é importado pelo código (só o httpx o usa se presente) e não precisa de override.
- Documentação desatualizada: versão no `SKILL.md` (0.5.8.5) e `docs/maintenance/todo.md` sem os itens já cumpridos (workflows `qualidade.yml`/`pypi.yml` aplicados; baseline do mypy sem os antigos erros de `tidal_dl/lyrics.py`).
- `CHANGELOG.md` reorganizado com evidência das tags: itens já publicados nas 0.5.8.4/0.5.8.5 saíram do `[Unreleased]` para as seções datadas abaixo, que faltavam.

## [0.5.8.5] - 2026-12-19

### Adicionado
- Destinos de áudio e vídeo são testados antes da transferência; indisponibilidade usa o default do dispositivo/runtime nesta operação, com aviso, sem alterar a configuração.
- Áudio, tags e LRC passam por staging; falhas de armazenamento não marcam sucesso nem provocam troca de destino, downgrade de qualidade ou retry de rede, e o arquivo final existente não é sobrescrito.

## [0.5.8.4] - 2026-12-19

### Adicionado
- API, Apple/iTunes, auxiliares, biblioteca, configuração, downloads, letras, playlists, rede, tags e UI foram agrupados em subpacotes; imports antigos continuam funcionando. Pendências internas foram movidas para `docs/maintenance/todo.md`.
- `library review [PASTA]`: auditoria local somente leitura de tags, capas, letras, temporários antigos e pastas vazias. `--duplicates` e `--catalog` são opcionais; JSON inclui todos os achados e HTML os achados locais. O relatório nunca sobrescreve um arquivo existente.
- `tags --report` também identifica faixas sem letra embutida ou arquivo `.lrc`; um `.lrc` existente conta como letra.
- `import-playlist` lê manifestos `ultra-playlist` do qobuz-dl-ultra com matching por ISRC exato quando o manifesto o preserva, e ganhou `--dry-run` para prévia das correspondências sem baixar áudio nem criar `.m3u8`.
- `export-playlist` salva uma playlist TIDAL como manifesto JSON `ultra-playlist` (título, artista, álbum e ISRC, na ordem), importável pelos dois programas ultra, sem substituir arquivo existente sem `--force`.
- Menu guiado de preferências do TIDAL nas configurações.

### Alterado
- Downloads adaptativos (`--adaptive-workers`) começam de forma conservadora.

## [0.5.8.3] - 2026-12-18

- **Download experimental pela API v2:** `dl --api-v2-download` testa o
  manifesto de uma faixa; o padrão continua v1 e manifestos com DRM são
  recusados.
- **Cliente experimental da API v2:** busca, álbum e faixa são consultados em
  paralelo por uma camada somente de leitura; o downloader continua em v1.
- **Nomes de faixas:** placeholders `{artist}` e `{track_artist}` usam
  artistas principais (MAIN); quando a API não classifica os créditos,
  recorrem ao campo singular `artist`. Tags e créditos preservam todos.
- **Vídeos com nomes únicos:** o ID Tidal entra no nome de cada arquivo de
  vídeo, evitando que dois clipes com o mesmo artista/título sobrescrevam
  um ao outro.
- **Árvore de vídeos:** as linhas de progresso e conclusão identificam o
  clipe com `[VIDEO]` ao lado do título.
- **Remux de vídeo:** quando o FFmpeg não puder gerar MP4, ou `remux=none`
  estiver configurado, o terminal avisa que o vídeo ficou em TS.
- **Vídeos em álbuns multi-disco:** a home de download mostra as faixas por
  CD e, quando a API informa a posição, também mostra os vídeos na faixa
  correta; os clipes ficam fora da numeração musical em `TIDAL Vídeos`.
  O destino padrão agora é irmão de `directory`, e configs com o antigo
  padrão `TidalVideos` migram sem alterar pastas personalizadas.
- **Tela inicial:** exibe somente `v{versão}` em cinza, centralizado logo
  abaixo da logo; a versão continua dinâmica a partir do pacote.
- **Modo tags:** arquivo sem diferenças reais continua intacto; um teste
  confirma que a segunda execução nem chama a gravação de tags.
- **Capa Apple em álbuns de vídeo:** remove o sufixo `(Video Album)` somente
  do título usado na busca e compara a lista/contagem apenas com objetos
  `Track`, sem deixar vídeos do álbum invalidarem a edição musical.
- **Gênero e multi-tags:** downloads e retag consultam gêneros da TIDAL v2
  quando v1 não informa o campo, com Apple Music como fallback; gêneros válidos
  já gravados são preservados. O modo só-tags consulta metadados, mas não baixa
  nem altera a capa. Valores `None`/`null` deixam de ser gravados, e
  `--multi-tags` também grava gêneros separados.
- **ReplayGain retroativo:** zeros devolvidos como ausência pela API não
  sobrescrevem valores válidos do arquivo; zeros já gravados por essa resposta
  podem ser removidos.
- **ReplayGain local opcional:** `tags --calcular-replaygain` mede as faixas
  com FFmpeg/EBU R128 (-18 LUFS) e preenche `REPLAYGAIN_TRACK_GAIN`/`PEAK`
  ausentes ou zerados; valores válidos existentes são preservados. A opção
  respeita `--dry-run`/`--undo` e requer o `ultra-core` 0.8.2; sem FFmpeg,
  informa que a medição não pôde ser feita e deixa os campos como estão.
- **FFmpeg no a-Shell:** o cálculo ReplayGain reutiliza o resolvedor de
  binários do `doctor` (`PATH` e `$APPDIR/bin`), evitando declarar o FFmpeg
  ausente quando o `doctor` consegue localizá-lo.
- **Diagnóstico ReplayGain:** quando o FFmpeg não mede uma faixa, o aviso
  informa a causa retornada pelo `ultra-core` (timeout, código de saída ou
  medidas ausentes), em vez de ocultá-la numa mensagem genérica.
- **ReplayGain tolerante opcional:** `tags --calcular-replaygain
  --replaygain-tolerante` faz uma segunda tentativa após erro de decodificação;
  a medição fica identificada como aproximada, e o padrão estrito não muda.
- **Fila do Atalho:** ao receber HTTP 401, renova o token uma vez e repete a
  consulta do nome; se não conseguir, mostra uma orientação curta e mantém o ID.
- **Capas e qualidade:** regressões confirmam o cache de capa por álbum e o
  aviso compacto de downgrade, adequado à tela do a-Shell.

## [0.5.8] - 2026-12-16

- **Docker:** os downloads agora caem no volume `/downloads` (o diretório de
  trabalho da imagem passou a ser `/downloads`; antes iam para
  `/app/TidalDownloads`, dentro do contêiner, e se perdiam ao removê-lo).
  A imagem instala o `fpcalc` (`libchromaprint-tools`) para o
  `--find-duplicates` por fingerprint, instala o pacote a partir de uma
  pasta temporária apagada em seguida e ganhou `.dockerignore` (sem `.git`,
  testes nem caches no contexto de build).
- **Gravação atômica de arquivos (`config.ini`, `credentials.json`):** o
  temporário agora tem nome único (`*.atomic.tmp`, criado com `O_EXCL`), sem
  colisão entre escritores simultâneos e sem reaproveitar um `.tmp` antigo
  com permissões abertas; o `cleanup` já reconhece o sufixo.
- **CI:** `qualidade.yml` instala o projeto (ultra-core na faixa do
  `pyproject.toml`); `pypi.yml` passa a versão manual por `env:` e a valida
  (sem interpolar o input no shell). `.gitignore` ampliado (caches, `build/`,
  `dist/`, `TidalDownloads/`, `TidalVideos/`).

- **Coerência dos modos interativo/busca (alinhado ao qobuz-dl-ultra):**
  - Tela inicial sem argumentos (`tidal-dl`) e `--help` continuam exibindo a
    Home informativa em painéis; na primeira execução em terminal interativo
    sem `config.ini`, o assistente de 6 etapas volta a abrir automaticamente.
  - `tidal-dl search` sem termo volta a abrir o menu interativo completo
    (igual ao `qobuz-dl search`), mantendo `tidal-dl search <termo>` direto
    na tabela de resultados; o alias `fun` voltou junto de `interactive`/`i`
    (incluindo hooks e modo Atalho).
  - Corrigidos os atalhos `n` (nova busca) e `m` (menu inicial) na tabela
    de `tidal-dl search <termo>`: antes o comando encerrava em silêncio ao
    receber a sentinela de navegação; agora encadeia o loop de busca ou o
    menu interativo.
  - `-l`/`--limit` em `search` e `interactive` agora valida inteiro `>= 1`
    já no parser (código 2 para `0` ou negativos).
  - Melhorias da TUI interativa (PRs #59–#62): qualidade real do catálogo
    por item (incluindo tags `HIRES_LOSSLESS`), data de lançamento em faixas,
    aviso de truncamento ao atingir o limite de busca, fechamento da borda
    inferior da tabela e rodapé de atalhos mais claro.
- **Suíte de testes e suporte ao a-Shell (iOS):**
  - Novo `tests/conftest.py` na raiz de `tests/` (espelhando o
    `qobuz-dl-ultra`): isola `CONFIG_DIR`/`HOME` antes do import, desliga
    update-check/keyring/vigia do Atalho, protege `PromptSession`, ajusta
    `RLIMIT_NOFILE`, neutraliza `os.system` (eliminando os erros
    `OSError: [Errno 9] Bad file descriptor` causados pelo comando `progress`
    no a-Shell) e restaura `ui.padrao` e logging entre testes (evitando
    vazamento de estado sob `pytest-randomly`).
  - `_resto_no_container` em `utils.py` e `test_ashell_eperm.py` agora
    funcionam também quando a suíte roda dentro do container real do a-Shell.
  - `pyproject.toml`: `dev` enxuto (`pytest`, `pytest-cov`, `pytest-randomly`)
    e `dev-full` (`ruff`, `mypy`, `vulture`), `--strict-config`, `norecursedirs`,
    `filterwarnings` e `exclude_also` no coverage.

## [0.5.7] - 2026-12-15

- **EPERM do a-Shell com `directory ~/...`:** no iPhone o álbum
  mostrava o cabeçalho e morria com `[Errno 1] Operation not
  permitted` na raiz do container do app, um nível acima do
  `Documents` -- o `~` do shell é `~/Documents`, mas o `$HOME` do
  Python é a raiz do container, e `directory`/`video_directory` com
  `~/...` expandiam para lá. Agora as duas pastas são
  normalizadas/validadas na partida: no iOS, `~/...`, caminho
  relativo e absoluto dentro do container sem `/Documents`
  (inclusive de container antigo, cujo UUID muda a cada
  reinstalação) resolvem para dentro de `~/Documents`, preservando
  o resto do caminho; pasta externa (iCloud/Arquivos) fica onde
  está; vazio ou raiz é recusado com erro claro nomeando a chave e
  o caminho. A pasta de trabalho do álbum/playlist/vídeo é criada
  **antes** do cabeçalho (erro nomeando o caminho, sem caixa órfã),
  a pré-verificação de espaço virou best-effort (`disk_usage` que
  falha vira aviso e o download segue, em vez de derrubar o álbum)
  e cada item ficou isolado igual ao qobuz: `makedirs`/dedup de
  faixa e vídeo dentro do try do item e vídeo só-prévia
  (`PreviewOnly`) vira falha do item com aviso e pasta
  `[INCOMPLETE]`, sem levar as faixas junto. Três furos da mesma
  foto: pasta `[FLAC]` órfã quando a qualidade é desconhecida (a
  tag provisória sai, como no qobuz), rótulo `QUALIDADE DO
  PLAYBACK` truncado em terminal de 40 colunas (rótulo longo
  empilha inteiro, valor recuado) e diagnóstico com `44.1` de
  ponto (agora `44,1 kHz`, como o resto do resumo; pasta/tags
  mantêm o ponto).

## [0.5.6] - 2026-12-15

- **Numeração de disco/faixa igual ao qobuz:** um índice só em toda
  exibição (árvore, barra paralela e resumo, pelo `format_index` do
  ultra-core, com zero à esquerda) -- álbum de 1 disco `[01/03]`
  (faixa/total; antes a árvore mostrava só `[01]`), multi-disco
  `[01.01]` (disco.faixa; antes o resumo recalculava posição/total e
  mostrava `[01/06]`), faixa avulsa `[03/12]` com o total conhecido e
  `[03]` sem ele (sem inventar denominador; o resumo da avulsa era
  `[01/01]`) e playlist `[01/20]` (posição/total; antes `[01]` na
  árvore). O resumo carrega o índice pronto por item, sem recalcular.
  **Mudança de comportamento nas tags:** o `TRACKTOTAL` passa a ser
  por disco em todos os caminhos -- download de álbum (já era), faixa
  avulsa, playlist, `--playlist-as-albums`, `--tag-only` e `tags`
  retroativo gravavam o total do álbum em álbum multi-disco; agora
  buscam a lista completa do álbum e contam as faixas do disco, e sem
  a lista completa o total é omitido/preservado em vez de inventado
  (com `--continuous-track-numbers`, número 1..N e total do álbum,
  como antes). O disco também vai registrado nos arquivos de
  controle: `.report.json` com `numero` `01.01` no multi-disco (antes
  só o número da faixa, report intercalado 01, 01, 02, 02) e
  sentinela `.streamrip.json` com `disc`/`disc_total` por faixa (o
  `retry` mostra `01.01. Título`; sentinela antiga continua lida).
  Nome de arquivo, pastas `CD 01`, template one-dir, tracklist e as
  demais tags não mudam.

## [0.5.5] - 2026-12-15

- **Qualidade real em tudo (ultra-core 0.8):** acabou o "192 kHz"
  fixo do tier 4 aparecendo como se fosse do conteúdo. A qualidade de
  cada faixa é a real entregue (probe do arquivo > STREAMINFO do
  remux > campos reais do playback; sem fonte confiável, qualidade
  desconhecida, nunca default inventado — os defaults do manifesto
  foram removidos). Cabeçalho pré-download mostra
  `Qualidade pedida: Hi-Res Lossless (FLAC 24-bit, taxa por faixa)` e
  `Máx. no catálogo` quando o catálogo anuncia menos; faixa única
  sonda o playback antes (1 chamada reaproveitada) e mostra a real.
  A árvore ganha a qualidade de cada faixa (`Concluído: Song1 FLAC
  24bit/96kHz`, `AAC 320 kbps`, `Dolby Atmos` só com sinal real de
  Atmos — `ec-3` sozinho é EAC3). O resumo agrupa pelo agregado com
  codec, diagnóstico só com divergência real e motivo certo (stream
  protegido/plano não viram "limite do catálogo"), e existentes/
  puladas entram pelo probe do arquivo. **A pasta é corrigida no fim
  sempre que há ≥1 faixa conhecida** (completo, parcial, faixa
  avulsa, `retry`, `--playlist-as-albums`), com bits e taxa:
  `[FLAC 24／96]`, misto explícito `[FLAC 24／96 · 16／44.1]`,
  `[AAC 320]`; playlist normal continua sem qualidade na pasta e
  destino existente nunca é sobrescrito. Templates: `{quality_tag}`
  é o agregado real, `{bit_depth}`/`{sampling_rate}` da pasta só
  quando uniforme, `{quality}` é o tier real entregue (`MIXED` no
  misto) e o nome da faixa com placeholder de qualidade é renomeado
  após o probe. COMMENT `Qualidade:` sai pelo real
  (`FLAC 16-bit / 44,1 kHz`, `AAC 320 kbps`) e `Máx. no Tidal:` só
  com o nome do tier do catálogo, sem taxa prometida. Sentinela,
  banco, índice, hooks/eventos, `.report.json` e Tracklist guardam
  qualidade real por faixa + agregado explícito (sem 1ª faixa nem
  mínimo disfarçado; leitura de registros antigos mantida).
  Dependência sobe para `ultra-core>=0.8.0,<0.9` (núcleo 0.8.0 já
  publicado no PyPI antes deste programa, na ordem combinada).

- **Tags retroativas sem apagar à toa:** o diff do `tidal-dl tags`
  passa a modelar a preservação do núcleo (parte do que já está no
  arquivo), então campo preservado -- ex.: `COVER_SOURCE` com a capa
  mantida -- não vira mais diff fantasma (`'Apple/iTunes' -> (vazio)`)
  nem regravação que nunca converge. Sem mudança real de valor (e sem
  troca de capa) o arquivo não é regravado, no modo pela API, na
  normalização local e no `--covers-only` sem troca (que também não
  diz mais "regravado"). **Mudança de comportamento:** campo factual
  que a API devolve vazio/ausente (BPM, ReplayGain de faixa, ISRC,
  BARCODE, COPYRIGHT, LABEL, DATE, totais de faixa/disco, RELEASETYPE,
  MEDIATYPE, sorts e IDs do Tidal) não apaga mais o valor existente --
  ausência preserva, só valor novo substitui, igual ao qobuz. Remoção
  automática só nos booleanos explícito/coletânea (ausência é o valor)
  e no `YEAR` quando há `DATE`. Toggle `no_*_tag`/`no_link_tags`
  ligado remove o campo de arquivo existente também no download (antes
  só omitia do dicionário novo e o valor velho ficava). Letra MP3: a
  plana vai no `TXXX:UNSYNCEDLYRICS` e o frame existente é preservado
  quando só a sincronizada é nova.
- **Resumo final no desenho único (ultra-core 0.7):** o resumo de
  download sai da caixa antiga de 48 colunas com notas em texto livre
  cinza para o `summary_downloads` estruturado do núcleo sobre
  `Apresentacao`: largura `min(72, terminal-1)`, pares
  `Rótulo: valor` com só o rótulo em `accent_color`, respiro entre
  seções, itens resumidos (primeiros 5 + `… e mais N faixas`; falhas
  e puladas sempre todas, com marcador de atenção/erro), prefixo curto
  `[01/15]` com continuação alinhada, qualidade/diagnóstico em frase
  única (empilhados no estreito, lado a lado no largo) e decimais com
  vírgula. Vale para álbum/faixa/playlist/vídeo, lote e o resumo do
  `retry`. (Entrou sobre o ultra-core 0.7; a dependência final desta
  versão é a 0.8, do item acima.)

## [0.5.4] - 2026-12-14

- **Visual unificado com o qobuz-dl-ultra (ultra-core 0.6):** todos os
  modos passam a usar o desenho único do núcleo
  (`ultra_core.ui.apresentacao`): painel de 72 colunas com o conteúdo
  dentro (acabou a caixa-título vazia com pares soltos), pares
  "Rótulo: valor" com só o rótulo em `accent_color`, legenda de cores,
  bloco por item com respiro e `[+]` verde/`[-]` cinza/`[!]` de atenção,
  diff por campo (`~ CAMPO:` / `- velho` / `+ novo`), resumo explicado
  e comando sugerido em accent. Vale para `tags`/`lyrics` retroativos
  (inclusive `--suggest-names`/`--report` no entorno, `--undo`/
  `--undo-list`), manutenção (`duplicates`, `cleanup`, `scan`,
  `library`, `organize`, `inspect`), `stats` (mesmo conteúdo e mesma
  contagem do qobuz no mesmo banco: painéis BIBLIOTECA, QUALIDADE DE
  ÁUDIO, FORMATOS, PERÍODO e TOP ARTISTAS), TUI de busca (título,
  cartão e rodapé iguais aos do qobuz), `artists` com tabela,
  `sync-playlist`/`sync-favorites`, home (ordem de comandos, início
  rápido e dicas iguais aos do irmão), `config show` (dois painéis,
  `(vazio)`, `true`/`false`), `doctor` e `update` sem emoji no título,
  `--dry-run` e `fila` com rótulo em accent. Erros do argparse e o
  `-h` passam a falar pt-BR, com cor e lista de comandos legível.
  **Mudanças de formato/comportamento:** o JSON do `config show --json`
  ganha a estrutura do qobuz (`perfil`, `arquivo`, `estado`,
  `banco_de_downloads`, `catalogo`, `opcoes: {"tidal": {...}}`); sem
  config e sem comando em terminal, abre o assistente de primeira
  configuração, como o irmão; o índice da árvore de download mostra só
  o número da faixa (`[01]`, como o qobuz) e o booklet conclui com
  `└─ Concluído: Digital Booklet.txt`. Dependência sobe para
  `ultra-core>=0.6.0,<0.7` (ultra-core 0.6.0 publicado no PyPI).

## [0.5.3] - 2026-12-14

- **Retroativos iguais ao qobuz-dl-ultra 2.7.1:** `tidal-dl tags` ganha
  os três modos do irmão -- `--tags-only` (só tags; a Apple não é
  consultada), `--covers-only` (só a capa embutida; nenhuma tag de
  metadado é regravada) e `--both`/padrão (tags e capas; em terminal,
  sem flag ele pergunta o que atualizar) -- mais `--force-covers`
  (troca sempre que a Apple devolver uma capa validada, mesmo se for
  pior; com `--tags-only` avisa que não tem efeito). **Mudança de
  comportamento:** o `tags` padrão agora também procura a capa
  Apple/iTunes validada (mesma busca/prova de identidade do download) e
  troca a embutida quando ela tem resolução maior -- antes a capa era
  sempre preservada; quem não quer isso usa `--tags-only`. Sem login,
  com `--offline` ou sem ID identificável a capa não é pesquisada.
  Entram também `--suggest-names` (só leitura: sugere artistas com
  vírgula no nome para a nova chave `artists_with_comma` do config.ini,
  separada por `;`, que passa a proteger esses nomes na quebra
  multivalorada do download e do retroativo), `--report [ARQUIVO]`
  (só leitura: relatório HTML, ou CSV se o nome terminar em `.csv`, do
  que está faltando na pasta) e `--continuous-track-numbers` no
  retroativo (numeração 1..N em multi-disco com a lista completa vinda
  da API; a chave `continuous_track_numbers = true` também vale).
  `tidal-dl lyrics` ganha `--refazer-pausas`: só olha letras do Tidal
  já gravadas que têm ♪ ♪ ♪ e só regrava as em que as pausas mudam
  pela regra atual (marcador explícito com pausa de 3 s ou mais), sem
  inserir nem trocar nenhuma outra letra e sem usar o progresso do
  `lyrics` normal (`--resume`/`--incremental` são ignorados com aviso).
- **`--find-duplicates` na raiz, igual ao qobuz:** a flag legada
  `--find-duplicates [PASTA]` (sem pasta, a do `config.ini`) lista os
  grupos de faixas repetidas agrupando pelo fingerprint de áudio
  Chromaprint/AcoustID — a mesma gravação mesmo com tags ou formato
  diferentes — com a mesma saída e o mesmo código de saída 0 do
  qobuz-dl-ultra em qualquer resultado da varredura. Precisa do extra
  opcional novo `duplicates` (`pip install "tidal-dl-ultra[duplicates]"`,
  pyacoustid) e do programa `fpcalc` do Chromaprint, que o pip não
  instala; sem um dos dois (no a-Shell é o normal: nada compilado é
  obrigatório) a flag avisa o que falta, com a instrução de instalação,
  e degrada para o híbrido do comando `duplicates` (MD5 do áudio FLAC,
  ID/ISRC, metadados), sem abortar. Varre FLAC/MP3/M4A e pula a pasta
  `_duplicatas`, como o resto da biblioteca. O `doctor` passa a mostrar
  o módulo opcional `acoustid` e o binário `fpcalc` (WARN quando falta).
- **Multi-tags do retroativo igual ao qobuz:** `tidal-dl tags` ganha
  `--multi-tags`/`--no-multi-tags` (grupo mutuamente exclusivo,
  precedência CLI > `multi_value_tags` do config.ini), com o modo no
  cabeçalho (`Multi-tags: ATIVADO/DESATIVADO`). **Mudança de
  comportamento:** a normalização offline (e a remontagem pela API)
  dividia `"A, B"` sempre, mesmo com a opção desligada; agora respeita
  a opção -- desligado (padrão) grava texto único, como no download, e
  quem rodava `tags --offline` esperando a divisão passa a precisar de
  `--multi-tags` ou de `multi_value_tags = true` no config.ini. Com a
  opção ligada, `ARTISTSORT`/`ALBUMARTISTSORT` também viram valores
  múltiplos no próprio campo (antes continuavam texto com vírgula),
  no download e no retroativo.

## [0.5.2] - 2026-12-14

- **Códigos de saída que não mentem:** `user` saía 0 mesmo sem conseguir
  ler conta/assinatura (também no `--json`), `scan` saía 0 com pastas
  que falharam na varredura e `artists` saía 0 com discografia que não
  atualizou ou confirmação que não gravou; agora os três saem 1.
  Cancelar o `sync-favorites` na confirmação também sai 1, como já
  acontecia no `sync-playlist`/`import-playlist`/busca (playlist vazia
  continua saindo 1 nos três comandos de playlist: nada foi baixado
  nem sincronizado, e nada local é removido).
- **Limites validados:** `sync-favorites --limit 0`/negativo (0 virava
  "sem limite" e negativo baixava quase tudo) e `--every 0`/negativo
  são erro de uso (código 2), como o `lucky -n`. `scan --max-depth 0`
  era ignorado e virava 4; agora 0 vale (só a pasta dada) e negativo é
  erro. `--fuzzy-threshold` fora de 0–1 também é erro (0 era ignorado).
- **Erro inesperado sem traceback e lote que não aborta:** exceção não
  prevista vira mensagem limpa ("Erro inesperado: ...") com código 1
  (detalhe no log com `-v`), em vez de traceback cru. E um item que
  quebra de forma inesperada num lote (`dl` com várias URLs, `lucky`,
  discografia de artista, seleção da busca) conta como falha dele: os
  próximos itens continuam baixando.
- **Capa no tamanho configurado com `og_cover`:** ligado, o `og_cover`
  forçava a capa do Tidal sempre no maior tamanho (`org`/1280),
  ignorando `embedded_art_size`/`saved_art_size`. Agora a busca Apple
  HQ continua (maior que couber, com prova de identidade) e, sem
  correspondência na Apple, a capa do Tidal sai no tamanho pedido.
- **`ALL_PROXY` lido de verdade:** o README prometia e o programa só
  lia `HTTPS_PROXY`; agora a precedência é `--proxy` >
  `TIDAL_DL_PROXY` > `config.ini` > `HTTPS_PROXY` > `ALL_PROXY`.
- **Documentação corrigida:** playlist gera só `.m3u8` (não `.m3u`), a
  seleção da busca é a TUI (não "escolha por número"), a lista do que
  é "só do qobuz" não cita mais o que já existe aqui (modo `--atalho`,
  capa Apple, `--limit-rate`, hooks `--on-*`/`--events`) e a instalação
  no a-Shell lista todas as dependências (`ultra-core`,
  `prompt_toolkit` e `tqdm` faltavam).
- **Qualidade (interno):** código morto removido (`undo_artists`,
  `accent_preview`, `nome_do_motor`/`melhor_match`, `formatar_taxa`,
  `_probe_playback_quality`, `parse_selection`) e piso de cobertura de
  80% no `pyproject.toml` (`pytest --cov` exige; medido 81,76%). Para
  o CI exigir o piso, o `tests.yml` precisa ganhar `--cov=tidal_dl`
  manualmente, e o workflow de qualidade segue aguardando a
  renomeação manual de `.github/workflows/qualidade. yml` (com
  espaço) para `qualidade.yml`.

- **Qualidade pedida volta a valer:** `-q/--quality`, `quality` do
  `config.ini`, a etapa do assistente e a pergunta da busca eram
  ignorados e todo download sondava o tier máximo (4). Agora o pedido
  sai exatamente no tier escolhido em álbum, faixa e playlist: com
  `--no-fallback`, `-q 2` num álbum só-LOSSLESS funciona; o fallback
  desce a partir da qualidade pedida; e o banco de dedup é consultado
  nessa qualidade (álbum já baixado em 2 não baixa de novo ao pedir 2).
  Pedir 4 continua sondando o tier máximo mesmo se o catálogo anunciar
  menos.
- **`config show --json` não vaza mais a senha do proxy:** o JSON
  despejava as opções cruas, incluindo `proxy` com credencial do
  `config.ini`; agora redige igual ao painel (e ao qobuz-dl-ultra),
  incluindo o `proxy_cli` do `--proxy`.
- **Busca e favoritos paginam:** a busca parava em 100 resultados (uma
  página da API) mesmo com `default_limit = 500`; agora pagina com
  `offset` de 100 em 100 até o limite pedido (teto de 500, com aviso
  acima disso), e os favoritos do menu interativo fazem o mesmo
  respeitando o fim da lista. `lucky -n` é validado: `-n 0` é erro
  (antes saía 0 sem baixar) e acima de 100 limita com aviso.
- **Retroativos respeitam o config.ini:** o `tags` ignorava os toggles
  `no_*_tag`/`no_link_tags`/`no_album_url_tag` (retagueava tudo, mesmo
  com o campo desligado no config) e o `lyrics` ignorava
  `lyrics_fallback = false` (rodava a cascata mesmo assim),
  `only_synced_lyrics` (gravava letra plana) e `embed_lyrics = false`
  (embutia a letra). Agora valem como no download: campo desligado sai
  do arquivo no `tags` (pela API e na normalização local), e o `lyrics`
  limita a busca ao Tidal sem fallback, descarta a plana com
  `only_synced_lyrics` e grava só o `.lrc` com `embed_lyrics = false`.
- **Keyring sem mentira:** o `doctor` nunca consultava o keyring, então
  login guardado só no cofre aparecia como "não logado"; agora consulta
  o cofre (inclusive o serviço do perfil ativo) quando o config não
  desliga o keyring. E o `logout` engolia falha ao apagar do keyring e
  dizia "Token apagado" com o token vivo no cofre (que o próximo uso
  ressuscitava): agora reporta a falha, avisa que o login pode
  continuar ativo e sai com código 1. Keyring instalado sem backend
  utilizável (fail/null, ex.: Linux headless) vale como ausente.
- **Falha ao gravar tags/.lrc não conta sucesso:** a faixa entrava no
  banco e na sentinela como completa e nunca era retomada. Agora é
  falha da faixa (álbum `[INCOMPLETE]`, fora do banco de completos),
  com o áudio guardado como `<arquivo>.incompleto` para a retomada
  (mesmo comando ou `retry`) baixar de novo em vez de pular pelo
  "já existe". Vale também para tags/sidecar de vídeo.
- **`--dry-run` sem gravar nada de verdade:** vídeo nem resolvia o ID
  (ID inválido saía com sucesso); agora resolve e mostra artista,
  título e pasta, e ID inexistente/indisponível falha. Hooks de sessão
  (eventos, webhook, ntfy, comandos) não disparam mais em dry-run. Com
  `--dry-run --tag-only`, o `--dry-run` vence — nada é gravado, nem as
  tags — com aviso explícito.
- **Qualidade (interno):** Ruff conferido no repositório inteiro
  (`ruff check .`, política `E9,F` declarada no `pyproject.toml`) e
  faxina da documentação interna (`SKILL.md`/`todo.md`). O workflow do
  Ruff já varre o repositório inteiro; o de qualidade (mypy + Vulture
  sem bloquear) entrou com o nome `.github/workflows/qualidade. yml`
  (com espaço) e precisa ser renomeado manualmente para
  `qualidade.yml` para o GitHub executá-lo.

## [0.5.1] - 2026-12-14

- **Assistente de primeira configuração em 6 etapas:** boas-vindas em
  caixa listando as etapas, cor de destaque primeiro (já aplicada e
  gravada, valendo em todas as telas seguintes), login embutido
  (navegador PKCE recomendado, código de dispositivo ou pular; login
  existente reconhecido com manter/trocar; token no cofre de senhas ou
  em `credentials.json`), pasta de downloads/vídeo validada e criada na
  hora, qualidade, nomes com exemplo do resultado, preferências e
  resumo com confirmação antes de salvar, terminando com próximos
  passos curtos em vez de despejar a home inteira. Uma pergunta por
  bloco, prompt `- ` na linha seguinte, título de etapa/comandos/
  rótulos antes de `:` na cor de destaque e explicações na cor padrão.
  Interromper (Ctrl+C/EOF) sai limpo com código 130, sem traceback, e
  retoma sem repetir cor nem login. A primeira execução com comando de
  download já passa pelo login, sem falhar depois por falta dele.

## [0.5.0] - 2026-12-13

Paridade completa com o qobuz-dl-ultra sobre o ultra-core 0.5.0
(dependência `ultra-core>=0.5.0,<0.6`): lotes 1 (prompt de busca, tags
deriváveis, letra completa, cabeçalhos, miudezas), 2 (padrão único de
hábitos: `--ui` densidade, `config`/`update`/`doctor`, busca/TUI,
arquivos e progresso), 3A/3B (bloco comum de download, hooks de
comando e engine/rede adaptada ao DASH/BTS), 4/5 (capa Apple HQ,
arquivos auxiliares e MusicBrainz opt-in), 6 (modo `--atalho` completo
do iOS) e 7 (auth/envs e proxy no mesmo modelo do irmão). Só diverge o
que a plataforma impõe (sem gênero/créditos na API v1, capa `org` =
1280 na CDN, `--provedor tidal` como primeiro provedor de letras).

- **Auth/envs no mesmo modelo do qobuz (lote 7 da paridade):** `logout`
  apaga o token de todos os lugares mesmo com `disable_keyring = true`
  (antes o item do keyring podia ficar); `TIDAL_DL_DISABLE_KEYRING` vence
  o `config.ini` (como o `QOBUZ_DL_DISABLE_KEYRING`); `user` ganha os
  apelidos do qobuz (`auth`, `account`, `profile`, `info`, além de `me`).
- **Proxy com escopo e precedência iguais aos do qobuz:** `--proxy` >
  `TIDAL_DL_PROXY` > `proxy` no `config.ini` > `HTTPS_PROXY` herdado
  (antes o config vencia a variável), com a mesma validação de esquemas
  (http/https/socks5/socks5h, `host:porta` assume http, senha nunca na
  mensagem) e valendo também para hooks, `update` e a consulta do nome
  na fila — não só download/letras.
- **Envs equivalentes às do qobuz:** `TIDAL_DL_MXM_TRADUCAO`/
  `TIDAL_DL_MXM_ISRC` (`off` desliga tradução/ISRC do Musixmatch na
  cascata de letras) e `TIDAL_DL_STARTUP_TIMING=1` (tempos de
  inicialização no log). Tabela completa no README.

- **Capa Apple HQ + links Apple Music (igual ao qobuz-dl-ultra):** a capa
  do álbum/faixa/playlist agora é buscada primeiro na Apple, na maior
  resolução que couber (cascata até 10000×10000, teto de 16 MiB), com a
  mesma prova de identidade do irmão (UPC/ISRC, duração, posição, nº de
  faixas, lista de faixas separando edição padrão de Deluxe e imagem de
  referência quando há Pillow). Sem correspondência confiável, vale a capa
  do Tidal nos tamanhos configurados. A origem vai na tag `COVER_SOURCE`
  (`Apple/iTunes` ou `Tidal`) e na linha `Capa: ...` do COMMENT; os links
  achados viram linhas `Faixa/Álbum Apple Music:` no COMMENT e as tags
  `APPLE_MUSIC_TRACK_URL`/`APPLE_MUSIC_ALBUM_URL`. Chave `og_cover`
  (padrão `true`, mesma do qobuz) liga/desliga a busca; `--og-cover` força.
  Variáveis `TIDAL_DL_APPLE_COVER_MATCH=normal` (volta à conferência só
  por texto) e `TIDAL_DL_APPLE_COVER_ERROS` (diário `apple_cover_erros.json`
  na pasta de config; `off` desliga), no padrão das do qobuz.
- **Arquivos auxiliares iguais aos do qobuz-dl-ultra:** álbum gera
  `<Álbum> - Tracklist.txt` (créditos/notas, com as letras anexadas ao
  fim; `--no-credits`/`no_credits = true` desliga, `--with-credits`
  força), `.report.json` oculto + `report.html` na pasta (álbum, faixa
  avulsa e playlist) e uma linha por álbum no `collection_index.jsonl` ao
  lado do banco. A sentinela `.streamrip.json` e o `retry` continuam como
  estavam. O Tidal não expõe gênero/compositor/descrição, então o
  Tracklist usa os textos de ausência do qobuz (`Unknown Genre` etc.).
- **IDs do MusicBrainz (opt-in, igual ao qobuz):** `--musicbrainz` ou
  `musicbrainz = true` grava `MUSICBRAINZ_TRACKID`/`ALBUMID`/`ARTISTID`
  só quando título, versão, álbum e artista conferem (cerca de 1 s por
  faixa, em paralelo com o download; falha nunca derruba a faixa).
- A geração dos auxiliares, a capa Apple e o MusicBrainz moram no
  ultra-core 0.5.0 (`ultra_core.apple`, `ultra_core.auxiliares`,
  `ultra_core.musicbrainz`), compartilhados com o qobuz-dl-ultra;
  dependência sobe para `ultra-core>=0.5.0,<0.6`.
- **Paridade lote 2 (hábitos iguais aos do qobuz-dl-ultra):** `--ui` vira
  densidade (`auto|compact|comfortable`); o layout do seletor é
  `--layout/--interactive-layout` (valores antigos `--ui cartao|compacto|tabela`
  continuam valendo, mapeando para o layout). `config` sem ação mostra a
  configuração (`show`); o assistente fica em `config reset`/`-r` (com
  confirmação, salvo `-y`), e `config` ganha o alias `cfg`. `update` confere
  e instala de verdade pelo jeito certo (pip/pipx/Docker/a-Shell), com
  `--check` (código 10 se há versão nova), `-y` e `--json`; a home ganha o
  aviso de versão nova (`TIDAL_DL_NO_UPDATE_CHECK=1` desliga) e `--help` da
  raiz é a home completa (Sessão + aviso). `doctor --fix` corrige o seguro
  (chmod 600 no config/token e cria a pasta de downloads). Ajuda agrupada
  por assunto, com painel de chaves de formato; `--max-workers` corrigido
  (padrão real 3); `--log-level` aceita `CRITICAL`.
- **Busca/TUI:** `search -l/--limit` e `-sd/--sort-date`; `default_limit`
  passa a valer de verdade. Seletor com `n` (nova pesquisa), `m` (menu),
  `b` (artista) e ordenação `o`/`a`/`y`/`Y`, iguais ao qobuz.
- **Arquivos:** `TITLE` com `🅴`; `TRACKTOTAL` por disco;
  `multiple_disc_track_format`, `multiple_disc_prefix`,
  `multiple_disc_one_dir`, `continuous_track_numbers` e
  `only_synced_lyrics` ligados (flags e config); M4A não inventa disco;
  `.m3u8` no formato único (`#EXTINF:{dur}, {artista} - {titulo}` com `🅴`
  e newline final); sentinela com caminho relativo à pasta do álbum
  (inclui a subpasta de disco). `--progress-json` no formato único: uma
  linha por evento, com `ts` e eventos
  `faixa_iniciada/faixa_concluida/faixa_falhou/faixa_pulada/resumo`.
  Ctrl+C sai com código 130 também no `watch`.
- **Modo `--atalho` completo (Atalho do iOS), equivalente ao
  qobuz-dl-ultra:** `tidal-dl dl --atalho "LINK..."` roda dentro do
  "Execute Long Command" do a-Shell e avisa cada etapa no banner do iOS
  (barra de progresso e Dynamic Island; título girando entre andamento
  `[ ÁLBUM ] 1/3 · faixa 4/12`, etapa atual e nome, falha parada ~8 s).
  Terminal silencioso e sem cores; no fim, um resumo em texto puro para
  a notificação (status e totais na primeira linha, blocos `[ ÁLBUM ]`,
  `[ PLAYLIST ]`, `[ FAIXAS AVULSAS ]`, `[ VÍDEO ]` e
  `[ LINKS QUE FALHARAM ]`), com `--atalho-json` acrescentando a linha
  JSON (`{"ok":true,"albuns":3,"novas":35,"falhas":0}`, mesmo formato do
  irmão). Anel de progresso fino (1000 unidades por faixa: bytes em
  0–85 %, reserva para o pós-processamento e batida de 8 s que sempre
  anda, para o iOS não cancelar download grande), partida antecipada
  (banner desde o primeiro segundo: `Tidal · carregando → lendo a
  configuração → preparando → entrando na conta → lendo o link`) e vigia
  contra travamento (sem sinal de vida por 7 min cancela; se o processo
  não responder, encerra à força e solta a fila). Integra com a fila e
  os perfis: `dl --atalho @fila` ganha a tela `Fila: N esperando · link
  X/Y` no banner e a lista de links que falharam no resumo, e
  `--perfil NOME` usa a fila/config da conta. Mesmos códigos de saída do
  irmão no modo atalho (terminou = 0 mesmo com falhas, o resumo/JSON diz
  o que falhou; interrompido/travado = 1) e mesmas variáveis
  (`TIDAL_DL_ATALHO=1`, `TIDAL_DL_ATALHO_ESCALA`,
  `TIDAL_DL_ATALHO_BATIDA_S`, `TIDAL_DL_ATALHO_LIMITE_S`). Teste sem
  baixar nada: `python3 -m tidal_dl.atalho`. Passo a passo em
  `docs/IOS_ATALHO.md`. Fora do iOS, só o texto final muda.
- **Paridade qobuz × tidal, lote 1:** corrigido o prompt de busca
  interativa, que chamava `render_caixa_busca(placeholder=...)` — parâmetro
  que o ultra-core não tem — e quebrava com `TypeError` ao abrir a busca;
  agora usa `pergunta=` e trata a caixa como texto, como manda o núcleo.
- **Tags deriváveis iguais às do qobuz-dl-ultra:** `ARTISTSORT`/
  `ALBUMARTISTSORT` (artigo inicial vai para o fim: "The Beatles" →
  "Beatles, The"), `RELEASETYPE` minúsculo pela mesma classificação da
  pasta, `COMPILATION=1` em coletânea/Various Artists, `EXPLICIT=1` +
  `RATING=Explicit` em faixa explícita, `MEDIATYPE` com o tipo da API e
  `COVER_SOURCE=Tidal` quando a capa embutida vem da CDN do Tidal (com a
  linha `Capa: Tidal` no COMMENT). O `tags` retroativo conhece os campos
  novos e preserva origem de capa/letra.
- **Letra completa:** `LYRICS_SOURCE`/`LYRICS_LANG`/`LYRICS_BILINGUAL`
  nas tags, COMMENT com idioma/bilinguismo (`Letra: X (sincronizada,
  bilíngue EN+PT)`) e `.lrc` com cabeçalho `[by:]`/`[la:]` e marcas
  normalizadas, no download e no comando `lyrics` retroativo (FLAC, M4A
  e MP3). A API de letras do Tidal não informa idioma: letra só do Tidal
  grava `LYRICS_LANG=unknown`, como Musixmatch/LRCLIB no qobuz.
- **Cabeçalhos completos:** álbum com Tipo, Gravadora, Duração, Destino e
  discos na linha de faixas; faixa com posição no álbum, Duração,
  Gravadora, ISRC e Destino; playlist com Duração e Destino; lote de URLs
  com Modo e Destino. Linha sem dado do modelo/API some da caixa — gênero
  continua fora, porque o modelo não o captura.
- **Miudezas:** `stats --artistas/--json` (top artistas e lista completa;
  `artist_list` no JSON só com `--artistas`), `library --json`
  (status/missing/list/history/reconcile; erro código 2 em
  reset-stuck/unmark), `user --json` (conta/assinatura sem credencial),
  aliases `cfg` e `upgrade`, flag global `-sc`/`--show-config`,
  placeholders `{album_url}` na pasta e `{bit_depth}`/`{sampling_rate}`
  na faixa, `quality.sampling_rate` (kHz) na sentinela, `cover.jpg`
  também em faixa avulsa (`save_cover_file`) e marcador
  `<nº>. <título> [INDISPONÍVEL].missing.txt` por faixa que não baixou
  (removido quando ela baixa no retry), igual ao qobuz.
- **Bloco comum de download (paridade com o qobuz-dl-ultra, lote 3):**
  as flags/config do irmão passam a existir e funcionar aqui —
  letras (`--no-lrc-files`, `--no-embed-lyrics`, `--provedor`
  com `tidal` como primeiro provedor e `qobuz` como apelido dele,
  `--lyrics-word-sync`), capa (`-e`/`--embed-art`, `--og-cover`,
  `--embedded-art-size`, `--saved-art-size`), multi-disco
  (`--multiple-disc-prefix`, `--multiple-disc-one-dir`,
  `--continuous-track-numbers`, `--multiple-disc-track-format` com o
  padrão histórico do qobuz prefixando o disco), seleção
  (`--albums-only`, `--no-m3u`, `--fallback-folder-format`,
  `--smart-discography`, `--playlist-as-albums`), tags (os 24 toggles
  `--no-*-tag` + `--no-link-tags`, `--multi-tags` com valores
  múltiplos de verdade em `ARTIST`/`ALBUMARTIST`, `--musicbrainz`
  opt-in e estrito — ID só quando título/versão/álbum/artista
  conferem — e as tags deriváveis `RELEASETYPE`/`MEDIATYPE`), busca
  (`-l`/`--limit` com teto de 100 por página da API, `-sd`/`--sort-date`,
  `-sq`/`--skip-quality`; sem `-sq` a busca agora pergunta a qualidade
  após a seleção, como no qobuz, e `--filter-label` também filtra os
  resultados) e `dl` (`-b`/`--blacklist`, `--dry-run` sem gravar nada,
  `--since`/`--before` inclusivos, `--tag-only` reaplicando tags no
  que já está no disco sem baixar áudio/capa/letra). Mudanças de
  hábito documentadas: `--no-cover` agora desliga só o `cover.jpg`
  (embutir é o `-e`/`embed_art`, igual ao qobuz) e `og_cover` nasce
  ligado (capa Apple HQ dos lotes 4/5, mesmo padrão do qobuz; ligado
  também força `org` nos dois tamanhos de capa do Tidal).
  Toggles de tag sem dado na plataforma (`GENRE`, `COMPOSER`,
  `CONDUCTOR`, `ENSEMBLE`, `WORK`, créditos) são aceitos e passam a
  valer se o dado um dia for capturado — o modelo/API v1 não captura
  gênero nem créditos, e campo não verificado não se inventa.
- **Hooks de comando e engine/rede (paridade, lote 3 parte B):**
  `--events ARQUIVO|-` grava NDJSON (um evento JSON por linha);
  `--on-complete`/`--on-error`/`--on-finish` rodam comando do usuário
  com os dados em `TIDAL_DL_*` e o JSON do evento no stdin (no
  iOS/a-Shell, onde processo não abre, avisa uma vez e sugere
  webhook/ntfy); `--rescan` ganha `navidrome`/`subsonic`/`gonic`
  (protocolo Subsonic, token MD5) além de Plex/Jellyfin; hooks agora
  disparam também em `sync-playlist`, `import-playlist`, `retry` e
  `fila baixar` (flags nos comandos de download comuns; nos demais,
  config/env). Engine adaptada ao DASH/BTS: `--verify-download`
  (decodifica com ffmpeg; corrompido vira `.corrupt` e rebaixa, sem
  ffmpeg avisa e mantém), `--check-storage`/`--no-check-storage`
  (estimativa conservadora antes do álbum; ligado por padrão, como no
  qobuz), `--limit-rate` (balde global; flag > `TIDAL_DL_LIMIT_RATE` >
  config, inválido é erro claro), `--segment-workers` (segmentos DASH
  em paralelo com escrita em ordem e retomada contígua; 0 =
  automático pelo orçamento de ~16 conexões), `--download-parts`
  (arquivo BTS em faixas de bytes paralelas 1–4, com volta para uma
  conexão sem Range; no DASH quem manda é o `--segment-workers`),
  pipeline ligado por padrão com `--max-workers > 1` (`--no-pipeline`
  desliga) e `--adaptive-workers` (falha de rede corta pela metade,
  4 bons sobem 1). `fila baixar` aceita as opções de rede. No modo
  `--atalho`, o vigia e o anel de progresso continuam recebendo sinal
  de vida nos caminhos sequencial e paralelo de segmentos e no BTS
  com `--limit-rate`, sem perder o sinal de vida do banner.

## [0.4.0] - 2026-12-13

- **Inspetor completo (`inspect` equivalente ao qobuz-dl-ultra):** relatório
  de arquivo em painéis (técnico, tags por assunto, capas com dimensões,
  letras/.lrc, diagnóstico, sentinela, links fora de caixa) sobre o novo
  `inspect_data.py`; navegador de arquivos em tela cheia ao apontar para uma
  pasta (mesmas teclas do seletor; sem terminal interativo degrada para o
  resumo com aviso, sem travar script/cron); análise espectral de
  autenticidade com gráfico HTML `-spec.html` (extra opcional novo
  `analyze` = numpy, compilado — sem ele ou sem ffmpeg, avisa o motivo e o
  resto do relatório sai igual; `--sem-espectro` pula); `--completo`
  decodifica o áudio inteiro (integridade) e mede volume/pico (LUFS/LRA/
  dBFS) com o ffmpeg; `--comparar` confere as tags contra o Tidal quando há
  login e TIDALTRACKID e simula o `tags` numa cópia (nada é gravado; sem
  login, só a simulação offline); `--abrir tidal|album|artista|qobuz|apple|
  apple-album` abre o link gravado no arquivo. O JSON de pasta vira objeto
  (`pasta`/`totais`/`arquivos`/`auditoria`, como no qobuz; antes era lista
  solta) e o de arquivo ganha `tecnico`/`campos`/`grupos`/`capas`/`letras`/
  `autenticidade` mantendo as chaves antigas. `doctor` passa a listar o
  numpy opcional e o papel do ffmpeg no inspect.
- **Comando `retry` (igual ao qobuz-dl-ultra):** `tidal-dl retry [PASTA]`
  repete as faixas que ficaram pendentes em álbuns já baixados — as
  indisponíveis na região/conta e as que falharam — na mesma pasta, sem
  tocar no que já baixou. Sem flags de download (qualidade e opções vêm do
  `config.ini`); a PASTA é opcional (padrão: pasta de downloads) e a busca
  é recursiva. Mesma saída do irmão (cabeçalho `REPETIR PULADAS`, linha por
  faixa, `RESUMO DAS PENDENTES`) e mesmos códigos de saída: `0` sem falhas
  (seguir indisponível não é falha), `1` com falha repetida, `2` pasta não
  encontrada. A lista de pendências vem da sentinela `.streamrip.json` de
  cada álbum (no qobuz é o `.report.json`): álbum parcial agora grava a
  sentinela com o sucesso real e o erro de cada faixa — inclusive se o
  processo morrer no meio — mas continua fora do banco de dedup até
  completar. Sentinelas do qobuz numa biblioteca mista são ignoradas, e
  álbum baixado com `--no-sentinel` ou por versão antiga fica de fora.
  Vídeo que falhou continua se retomando pelo `dl` (o `retry` é de faixas,
  como no qobuz).
- **`tags` retroativo completo (API do Tidal)**: `tidal-dl tags [DIR]`
  identifica cada FLAC/MP3/M4A pelo `TIDALTRACKID` ou pela link
  tag/COMMENT gravados (só com `TIDALALBUMID`, casa número/disco ou
  título dentro do álbum) e remonta as tags a partir dos metadados
  atuais do Tidal, pelo ultra-core — equivalente ao `tags` do
  qobuz-dl-ultra, com `--dry-run` (diff por campo), `--max-workers`
  (máximo efetivo 3), `--resume`/`--incremental` e
  `--undo`/`--undo-list`/`--no-undo`/`--undo-force` (diário ao lado do
  config, 5 execuções). Capa, letras, COMMENT técnico e vocabulário de
  outro serviço são preservados; sem login, com `--offline` ou sem ID,
  cai na normalização local anterior, sem rede.
- **`lyrics` retroativo completo**: a letra do próprio Tidal entra como
  primeiro provedor também no comando retroativo (pelo `TIDALTRACKID`
  gravado, com login), a cascata respeita `lyrics_providers` e a
  tradução do config.ini (ou `--provedor NOME`), grava `.lrc` quando
  sincronizada (`save_lrc`) e ganha as mesmas salvaguardas do `tags`
  (`--max-workers`/`--resume`/`--incremental`/`--undo`, cobrindo letra
  embutida e `.lrc`). Sem login, continua rodando a cascata sem o Tidal.
- **Correção: `--proxy` na cascata de letras.** O proxy (flag, config ou
  ambiente) agora vale também nas fontes de letra do ultra-core — a
  engine recebe uma sessão HTTP já configurada com o proxy — no download
  e no comando `lyrics`, que também passou a respeitar
  `lyrics_providers`/tradução do config.ini.
- **Bônus `artists`, `sync-db` e `watch`** (equivalentes ao qobuz-dl-ultra):
  `artists`/`artist-review` sincroniza artistas favoritados e discografias
  (álbuns + EPs/singles) no `library.db` compartilhado e revisa em ordem
  alfabética (`m 1,3` confirma, `o N` abre o perfil) ou por sorteio
  (`--modo sorteio`, pendentes primeiro), com `--sem-sincronizar`, `--json`
  e a checklist do Apple Notas (`--sincronizar-checklist [ARQUIVO]`,
  `--espelhar`, `--atualizar-seguidos`; marcador `[TIDAL_ID:...]`). Fora,
  registrado: playlist de controle/`--criar-playlist-vazia` (o cliente do
  Tidal não tem endpoint de criar playlist) e a tela com checkbox do
  qobuz (vale o prompt de texto). `sync-db [PASTA]` (e `--sync-db`)
  restaura no banco de downloads os `TIDALTRACKID`/`TIDALALBUMID` das
  tags de FLAC/MP3/M4A, com fallback de busca por ISRC conferido e
  qualidade inferida do arquivo. `watch [PASTA]` (e `--watch`,
  `lyrics --watch`) observa a pasta por polling da biblioteca padrão
  (nenhuma dependência nova, a-Shell) e injeta letras em arquivos novos
  após 15 s de silêncio, só nas subpastas afetadas. Os três rodam sem
  login quando nada precisa da API.
- **`sync-playlist` (`sp`) e `import-playlist` (`ip`), equivalentes aos do
  qobuz-dl-ultra.** `import-playlist` aceita as mesmas fontes: arquivo
  TXT/CSV/JSON exportado (Exportify, Soundiiz, TuneMyMusic, Last.fm,
  ListenBrainz JSPF/listens) ou link de playlist pública do ListenBrainz
  ou do Deezer — mais link de playlist do próprio Tidal, lido pela API
  sem matching —, com as mesmas flags (`-n/--name`, `--auto` aceitando
  correspondências de 60–75% sem perguntar; acima de 75% aceita sozinho)
  e download para `Playlist/<nome>` com `.m3u8`, na mesma árvore
  sequencial/paralela. `sync-playlist URL` (com `-y/--yes` e as flags
  comuns de download, como no qobuz) espelha a playlist do Tidal na
  pasta local: baixa o que falta, reconhece arquivo sem tag
  `TIDALTRACKID` por ISRC ou título+artista (nunca removido), respeita
  links `.playlist_links.json` e só remove órfãs depois que os downloads
  novos dão certo, reescrevendo o `.m3u8` na ordem remota.
  Divergências impostas pela plataforma: criar a playlist na conta
  (opção 2/3 do menu no qobuz) não existe — o cliente da API v1 só lê
  playlists/favoritos (GET), sem endpoint de escrita verificado, e
  endpoint não se inventa; o menu avisa e o destino é local. Órfã do
  sync vai para `_removidas/` na pasta (recuperável, nada é apagado) em
  vez da lixeira do sistema, porque o tidal não depende de `send2trash`
  e o a-Shell não tem lixeira. Sem dependência nova.
- **Hooks pós-download (webhook, ntfy, Plex/Jellyfin), iguais aos do
  qobuz-dl-ultra:** `--webhook URL` (POST em JSON por lançamento concluído
  e no fim da sessão, assinatura HMAC-SHA256 opcional em
  `X-Tidal-DL-Signature`), `--ntfy TOPICO_OU_URL` (notificação ao fim da
  sessão) e `--rescan plex,jellyfin` (reescaneamento uma vez no fim, só
  se baixou arquivo novo), nos comandos que baixam (`dl`, `lucky`,
  `search`/`interactive`, `sync-favorites`). Mesmas chaves de
  `config.ini` e variáveis `TIDAL_DL_<CHAVE>` (precedência flag >
  ambiente > config), mesmos eventos e payloads
  (`lancamento_concluido`, `sessao_concluida`, `faixa`...), mesma saída
  no terminal; falha de hook vira aviso e nunca derruba o download, e
  Ctrl+C não usa rede. Segredos (`webhook_url`, `webhook_secret`,
  `ntfy`, `ntfy_token`, `plex_token`, `jellyfin_api_key`) fora da tabela
  de padrões: não aparecem no `config show` e o `config get` os devolve
  como `<redacted>`. Documentação em `docs/EVENTOS_E_HOOKS.md`. Sem
  dependência nova (só HTTP via httpx; funciona no a-Shell).
- **Perfis de conta (`--perfil NOME`), iguais aos do qobuz-dl-ultra:**
  `--perfil`/`--profile` (antes ou depois do subcomando) ou
  `TIDAL_DL_PROFILE=NOME` fazem o programa usar outra pasta
  (`tidal-dl/perfis/NOME/`), com `config.ini`, `credentials.json` (0600),
  bancos (`tidal_dl.db`, `library.db`), fila e item de keyring
  (`tidal-dl-ultra:NOME`) próprios — nada vaza entre perfis, e sem a opção
  tudo continua onde sempre esteve (perfil padrão). `tidal-dl config
  perfis` lista os perfis e o que está em uso (`--json` para scripts), o
  `config show` mostra o perfil, e um perfil novo nasce na primeira vez
  que é usado (assistente de configuração só para ele, depois
  `--perfil NOME login` com o PKCE de sempre). Nome: letras, números,
  `.`, `_` e `-` até 32; `padrao`/`default` é o padrão; nome inválido
  encerra com mensagem, nunca cai no padrão em silêncio. A pasta de
  músicas (`directory`) é a do `config.ini` de cada perfil.
- **Fila de links do Atalho do iOS (`fila` + `@fila`), igual à do
  qobuz-dl-ultra:** `python3 -m tidal_dl.fila adicionar "LINK"` (Atalho
  rápido, sem carregar o programa inteiro) grava o link na pasta `fila/`
  ao lado do `config.ini` — um arquivo por link, sem trava nem banco — e
  `tidal-dl dl @fila` (ou `dl LINK1 @fila`) baixa os links dados e depois
  esvazia a fila, um por vez, encontrando sozinho o que for adicionado com
  o download rodando. O mesmo conjunto de ações existe no terminal:
  `tidal-dl fila adicionar|listar|nome|repetir|limpar|baixar` (só o
  `baixar` pede login; é o `dl @fila` com a saída normal, aceita
  `--max-workers` e sai com 1 se algum link falhou ou se a fila estava
  ocupada; link que não baixa fica em `.falhou` e `fila repetir` o
  devolve). Com `--perfil NOME` a fila é a do perfil. O `adicionar`/
  `listar`/`nome` mostram `[ ÁLBUM ] Artista — Título` (nome consultado na
  API do Tidal com o token do perfil e guardado em `nomes.json`;
  `TIDAL_DL_FILA_REDE=0` desliga) e dizem se há download rodando, para o
  **If** do Atalho. Documentação em `docs/IOS_ATALHO.md`. Sem dependência
  nova (só biblioteca padrão; funciona no a-Shell).
  Limites registrados: o modo `--atalho` do qobuz (banner de progresso do
  iOS/Dynamic Island, resumo em texto para a notificação, `--atalho-json`,
  vigia contra travamento) ainda não existe no tidal — a fila baixa com a
  saída normal do terminal; e o nome do link exige login neste perfil
  (o Tidal não tem consulta pública como a do Qobuz, e token só no
  chaveiro não é lido pelo comando rápido) — sem ele, aparece
  `[ ÁLBUM ] <id>` com o motivo na última linha.

## 0.3.1 - 2026-12-13

- **Home e ajuda: só os comandos e os rótulos coloridos.** Bordas,
  títulos e explicações da tela inicial (inclusive o painel Sessão) e da
  ajuda de comando ficam na cor padrão do terminal; o `accent_color`
  fica só nos comandos (nome/aliases, uso/exemplo, flags, início
  rápido, dicas), no logo e em todo rótulo curto antes de `:` (com os
  dois-pontos: `Uso:`, `Login:`, `Qualidade:`...), com o texto depois
  na cor padrão. No `doctor`, os rótulos com `:` também levam accent,
  sem mudar o resto; a UI de download não muda. Requer
  `ultra-core>=0.4.1,<0.5`.

## 0.3.0 - 2026-12-13

> Release da unificação com o qobuz-dl-ultra (Lotes 1 a 3): o tidal-dl-ultra
> passa a ter a mesma organização e complexidade do irmão — o que é gravado
> nos arquivos, a biblioteca em disco, o terminal e a configuração vêm do
> núcleo compartilhado `ultra-core` 0.4.0, e só diverge o que a plataforma
> impõe. As chaves antigas do `config.ini` continuam lidas (migradas); os
> padrões novos abaixo valem só para quem não tem a chave configurada.

- **Terminal igual ao do qobuz:** árvore de downloads (`[01/15] Baixando: …`,
  ramos ao vivo no sequencial, bloco atômico `Arquivo`/`Origem`/`Letras` com
  um único `└─` no paralelo, sem emoji na árvore), cabeçalhos
  `ÁLBUM`/`FAIXA`/`PLAYLIST`/`LOTE` e resumos em caixas coloridas com
  `accent_color`, home/ajuda/`doctor` em painéis, mensagens
  `[+]/[!]/[*]/[-]`, fallback ASCII e quebra por células. Seletor interativo
  equivalente: layout tabela/cartão/compacto (tecla `c`), ordenação (tecla
  `o`), qualidade em tons do accent e busca em caixa com histórico.
- **Configuração unificada:** mesmos nomes, polaridades e padrões do qobuz
  (`max_workers` padrão vira 3 para quem não tem a chave; capas
  `embedded_art_size`/`saved_art_size` padrão `org`), com migração/leitura das
  chaves antigas (`default_quality`, `no_fallback`, `fetch_lyrics`/
  `embed_lyrics`, `no_lrc_files`, `cover_size`, `default_folder`…).
  `config show|path|get|set|completar|reset` e assistente com o seletor de
  `accent_color` (8 presets + RGB personalizado + preview).
- **Comandos novos:** `duplicates`/`dups`, `cleanup`/`clean`,
  `organize`/`rename` e `inspect` expandido, com as mesmas flags do qobuz
  (o inspetor completo, com navegador interativo e análise espectral, fica
  para uma fatia seguinte); mais `completion bash|zsh|fish`, `update` (só
  confere no PyPI, não instala), `--proxy` e `--progress-json`.
- **Biblioteca igual à do qobuz:** catálogo `library.db` no schema único v6
  (um banco antigo migra sem perda), banco de dedup no esquema único (com
  cópia `.bak`), sentinela `.streamrip.json` no payload único (sentinelas
  antigas dos dois programas continuam lidas) e `scan` compartilhado — uma
  biblioteca mista é escaneada pelos dois programas com o mesmo catálogo.
- **Nomes de pasta/faixa iguais aos do qobuz** (padrões novos; templates já
  configurados continuam valendo): pasta com `{quality_tag}`
  (`[FLAC 24]`/`[AAC]`/`[ATMOS]`), faixa com título sem a versão e explícito
  como `🅴` (em vez de `(Explicit)`), playlist em `Playlist/<nome>` sem
  índice e só `.m3u8` com `#EXTINF`, sanitização fullwidth (`AC／DC`) +
  reservados do Windows, truncamento no meio e release type pela contagem de
  faixas. Multi-disco sem duplicar a pasta (`CD 01` + nome normal da faixa).
- **Tags iguais às do qobuz:** o download grava o COMMENT técnico no mesmo
  formato (com vocabulário Tidal), gerando as link tags
  `TIDAL_TRACK_URL`/`TIDAL_ALBUM_URL`/`TIDAL_ARTIST_URL`; grava `LABEL`; só
  `DATE`, sem `YEAR` duplicado; `COPYRIGHT` sem o literal `n/a`; ReplayGain
  no formato cru; e as tags desconhecidas/de outro serviço são preservadas
  ao retaguear (antes havia limpeza total).
- Aliases `interactive`/`search`, `--delay` aceitando frações e flags globais
  (`--quiet`/`--verbose`/`--no-color`) também depois do subcomando.
- Ficam para fatias seguintes, de propósito: `retry`, `sync-playlist`/
  `import-playlist`, hooks, perfis e o inspetor completo.

## 0.2.3 - 2026-12-13
- **Tags pelo ultra-core e comando `tags` retroativo (Fase 2 do núcleo compartilhado):** a
  dependência sobe para `ultra-core>=0.2.0,<0.3` e a gravação de tags do download
  (`tag_flac`/`tag_m4a`/`tag_file`) passa a delegar ao `ultra_core.tags.gravar_tags` com o
  vocabulário do Tidal (`TIDALTRACKID`/`TIDALALBUMID` e link tags `TIDAL_TRACK_URL`/
  `TIDAL_ALBUM_URL`/`TIDAL_ARTIST_URL`), sem mudar o comportamento do download (limpeza total
  do arquivo recém-baixado, `ARTIST` como texto único, capa do FLAC preservada quando não há
  capa nova, disco `(1, 1)` no M4A). Novo comando offline `tidal-dl tags [DIR] [--dry-run]
  [--limit N]`: varre FLAC/MP3/M4A já no disco, lê as tags pelo núcleo e regrava normalizando
  (campos multivalorados, número/total, link tags derivadas do COMMENT), preservando a capa e
  as tags de outro serviço (ex.: `QOBUZ_APP_TRACK_URL`). Sem rede e sem API: não busca
  metadados novos. As tags de vídeo continuam locais (contêiner de vídeo).
- **Letras pela cascata do ultra-core (Fase 1 do núcleo compartilhado):** o tidal passa a
  depender de `ultra-core>=0.1.1,<0.2` e a busca de letra sincronizada vira a mesma do
  qobuz-dl-ultra (11 provedores, tradução bilíngue, HTTP resiliente), com a letra do próprio
  Tidal como primeiro provedor. Novas chaves no config.ini: `lyrics_providers` (fontes da
  cascata; vazio = todas), `lyrics_word_sync` e `lyrics_translation_lang` (padrão `pt`;
  vazio desliga a tradução). Sem letra sincronizada em nenhuma fonte, a letra plana do
  Tidal/Musixmatch/LRCLIB continua sendo gravada como antes. O comando `lyrics` usa a mesma
  cascata (sem o provedor Tidal, que exige a API).

## 0.2.2 - 2026-12-13
- **Release de retomada (Fase 0 do núcleo compartilhado com o qobuz-dl-ultra):** a versão no código
  estava em 0.1.1 com duas versões acumuladas sem lançar; esta release junta tudo. Corrigido um
  `NameError` que quebrava os comandos `lyrics` e `inspect` (variável `directory` usada antes de
  ser definida), removidos resquícios (`tidal_dl/downloader.py.bak`, `validar_testes.py`,
  `setup.py` legado), criados `SKILL.md`/`todo.md` como memória do projeto e configurados
  mypy (com baseline) e Vulture no `pyproject.toml`.
- **Aviso de letras aparecia só no modo sequencial.** Bug de gating: `if not self._parallel` fazia
  a busca de letra rodar 100% muda no modo paralelo (o padrão pra álbuns com >1 item). Agora avisa
  nos dois modos, mostrando a origem (Tidal/LRCLIB), com um `asyncio.Lock` só na IMPRESSÃO das duas
  linhas (busca + resultado) pra não intercalar com a de outra faixa concorrente.
- **Letra sincronizada (LRC) agora vai pra tag `LYRICS`** quando existe, em vez de sempre gravar só a
  versão plana mesmo quando havia sincronia disponível. Nova tag `UNSYNCEDLYRICS` com a versão plana
  à parte. O `.lrc` avulso (`save_lrc`) continua independente disso, como já era.
- **"Em Progresso" não aparecia pra vídeos.** Mesmo bug de gating do item acima, só que no vídeo;
  corrigido seguindo a mesma convenção do áudio (sequencial avisa antes, paralelo avisa com a
  contagem de segmentos).
- **Timeout no ffmpeg** (`_ffmpeg_remux`/`_ffmpeg_remux_generic`, 120s + kill do processo) -- proteção
  contra o subprocess travar pra sempre em ambientes de subprocess mais restritos.
- **Nome da pasta com qualidade errada, de verdade desta vez.** Antes só a linha do terminal usava a
  qualidade real; o NOME DA PASTA ainda vinha só do palpite por tier. Agora, quando o álbum termina
  com sucesso, o nome final é recalculado com o bit_depth/sample_rate REAL da primeira faixa de áudio
  baixada.
- **Dolby Atmos (`eac3`/`ac4`) nunca batia.** O identificador de codec no manifesto normalmente vem
  hifenizado (`ec-3`, `ac-4`), não colado -- `DOLBY_CODECS` nunca dava match e a faixa caía no
  tratamento de áudio comum. Lista de codecs corrigida; e quando a própria faixa já informa
  `DOLBY_ATMOS` como tier, o download agora tenta pedir esse tier explicitamente à API antes da
  escada normal (evita receber um downmix estéreo comum). Essa segunda parte é best-effort -- não
  testada contra a API real.
- **Modo interativo reorganizado igual ao qobuz-dl-ultra**: `search`/`i`/`fun` SEM argumentos agora
  abre um fluxo em telas separadas -- escolhe o TIPO (Álbuns/Faixas/Artistas/Playlists/Favoritos),
  depois o TERMO (prompt_toolkit, com loop pra buscar de novo), só então a tabela de resultados.
  Favoritos tem sub-tela própria e busca a lista direto (sem termo). Chamado COM termo na linha de
  comando continua indo direto pra busca (scripts/uso não-interativo). Novos endpoints de favoritos
  de artista/playlist em `api.py`.
- "Qualidade solicitada" renomeado pra "Qualidade alvo" no cabeçalho do álbum.

- **Terminal não mente mais sobre a qualidade real.** O cabeçalho do álbum mostrava um bit_depth
  *adivinhado* a partir do tier reportado pelo álbum (que pode não bater com o que o Tidal entrega
  de fato por faixa) -- agora mostra a qualidade *solicitada* (honesta), e a linha "Concluído" de
  cada faixa passa a usar `bit_depth`/`sample_rate` REAIS do stream resolvido em vez do nome do tier
  (`format_real_quality`, novo helper em `downloader.py`).
- **Faixas Dolby Atmos (`eac3`/`ac4`) rotuladas como tal** (`DOLBY_CODECS` em `constants.py`) em vez
  de herdar um bit_depth/sample_rate PCM que não faz sentido pra elas.
- **Vídeos embutidos num álbum não são mais descartados.** `api.py` ignorava silenciosamente
  qualquer item do tipo "vídeo" dentro de `albums/{id}/items`; `get_album_items()` agora traz faixas
  e vídeos juntos, contabilizados no cabeçalho, e os vídeos vão pra MESMA pasta do álbum (vídeos
  avulsos continuam indo pra `video_directory`, via `_download_video_one`, núcleo compartilhado).
- **Pasta de vídeos agora respeita a auto-detecção de `~/Documents` no a-Shell**, igual à pasta de
  música principal (`default_video_folder()`, espelhando `default_download_folder()`); antes tinha
  um default relativo fixo que só ganhava o prefixo com a env var `TIDAL_DL_IOS_HOME` setada à mão.
- **Barra de progresso de vídeo mostra tamanho baixado, não mais um contador solto.** A playlist HLS
  é resolvida antes de abrir a barra (total real de segmentos), e o tamanho acumulado em MB aparece
  como postfix -- igual ao download de áudio.
- **Download de letras deixou de ser silencioso**: avisa "Procurando letras para: ..." e o resultado
  (sincronizada / sem sincronia / não encontrada) no terminal, igual ao qobuz-dl-ultra.
- **`--reset` bem-sucedido cai direto na tela inicial** em vez de só voltar pro shell.
- **Tela inicial (comandos/flags) com espaçamento consistente**, igual ao qobuz-dl-ultra.
- **Modo interativo (`search`/`i`/`fun`) reescrito com prompt_toolkit**: tabela em tela cheia (cartões
  em terminais estreitos), seleção múltipla, atalhos de teclado (↑↓/jk, PageUp/PageDown, g/G, 1-9,
  Ctrl+C/Esc), no mesmo estilo do qobuz-dl-ultra (`interactive_ui.py` + `_tui_select` portados).
  **Nova dependência: `prompt_toolkit`.**
- Removida a linha final solta `Concluído: N ok, M com falha.` do comando `dl`.


- **Download de vídeo, refeito.** A versão anterior ignorava criptografia AES-128 dos segmentos HLS
  e mandava um valor de qualidade que a API não reconhece (`1080p` em vez de `LOW/MEDIUM/HIGH`) --
  o resultado era um arquivo corrompido, baixado em silêncio. Agora: leitura correta de master/media
  playlist, decriptação AES-128 quando o CDN usa (novo módulo `hls.py`, testado com round-trip real
  de criptografia), escolha de variante por `--video-quality`, barra de progresso por segmento, remux
  para `.mp4` via ffmpeg quando disponível (fica `.ts` sem ele) e nome de arquivo `Artista - Título (Ano)`.
- **Barras de progresso e organização dos downloads**, no estilo do qobuz-dl-ultra: modo sequencial
  (uma faixa por vez, com barra tqdm/própria) e paralelo (`--max-workers N`, com linhas "Em Progresso"/
  "Concluído" em vez de barras sobrepostas); cabeçalho antes de cada álbum/faixa/playlist/vídeo; resumo
  final (📊) com sucesso/puladas/fallback/falhas; `--delay` força modo sequencial; `--no-progress`
  desliga as barras.
- **Retomada de download por faixa** (HTTP Range/segmento DASH): uma queda de rede no meio de um
  arquivo não obriga a rebaixar tudo. CTRL+C agora sinaliza um cancelamento limpo (sem deixar
  arquivos `~tmp_` para trás) em vez de travar o processo.
- **`-r`/`--reset`** (roda o assistente de configuração) e **`-p`/`--purge`** (apaga o
  `tidal_dl.db`) no nível global, com o assistente rodando sozinho na primeira execução -- igual
  ao qobuz-dl-ultra. O antigo `config --reset` foi removido: ele colidia com essa flag nova e tinha
  um significado diferente (apagava sem perguntar nada), o que causava trava esperando teclado.
- **Fallback de letras via LRCLIB** (assíncrono, nunca bloqueia) quando o Tidal não tem letra para
  a faixa. Desativável com `--no-lyrics-fallback`.
- `doctor`: menciona `cryptography` como dependência opcional (só necessária para vídeos
  criptografados); extra `pip install "tidal-dl-ultra[video]"`.

## 0.1.1
- Login PKCE: a URL de autorização não usa mais `%3A`/`%2F` (o a-Shell/Safari a recodificavam para
  `%253A` e o Tidal recusava o `redirect_uri`, então o login nunca terminava).
- Login PKCE: detecta quando a URL de LOGIN foi colada no lugar da URL de RETORNO e explica; pergunta de
  novo (até 3 vezes) sem gerar outro par PKCE; aceita também o deep link `tidal://...?code=`.
- Tela inicial no estilo do qobuz-dl-ultra: logo em blocos (adapta a tela estreita), SESSÃO
  (login/qualidade/pasta/baixados), PRIMEIROS PASSOS, COMANDOS e FLAGS em português.
- `--help` traduzido e colorido (`ColoredArgumentParser`).

## 0.1.0
- Primeira versão: login PKCE e device-code, download de álbuns/faixas/playlists/artistas,
  fallback de qualidade, remux FLAC-em-MP4 em Python puro, tags completas (ReplayGain, IDs),
  letras, retomada com `[IN PROGRESS]`/`[INCOMPLETE]`, dedup + sentinela `.streamrip.json`,
  catálogo local com `sync-favorites`, `scan`, `library`, `doctor` e `stats`.
- Núcleo Python puro (`httpx`, `mutagen`, `colorama`), compatível com o a-Shell (iOS).
