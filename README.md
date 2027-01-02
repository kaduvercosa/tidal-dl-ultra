# 𝗧𝗜𝗗𝗔𝗟-𝗗𝗟 𝗨𝗟𝗧𝗥𝗔

[![Versão PyPI](https://img.shields.io/pypi/v/tidal-dl-ultra.svg)](https://pypi.org/project/tidal-dl-ultra/) [![Tests](https://github.com/kaduvercosa/tidal-dl-ultra/actions/workflows/tests.yml/badge.svg)](https://github.com/kaduvercosa/tidal-dl-ultra/actions/workflows/tests.yml) [![Downloads PyPI](https://static.pepy.tech/personalized-badge/tidal-dl-ultra?period=total&units=INTERNATIONAL_SYSTEM&left_color=BLACK&right_color=GREEN&left_text=downloads)](https://pepy.tech/projects/tidal-dl-ultra) ![Docker Image CI](https://github.com/kaduvercosa/tidal-dl-ultra/actions/workflows/docker.yml/badge.svg) [![codecov](https://codecov.io/gh/kaduvercosa/tidal-dl-ultra/branch/master/graph/badge.svg)](https://codecov.io/gh/kaduvercosa/tidal-dl-ultra)

__Baixe músicas Lossless e Hi-Res do [Tidal](https://tidal.com/) direto do terminal — inclusive no iPhone/iPad com o [a-Shell](https://holzschu.github.io/a-Shell_iOS/).__

> **Versões:** **0.7.0 preparada na master em 2026-12-30, não lançada** (sem tag/release/PyPI/wiki publicada); quem instala do PyPI recebe **0.6.1** (2026-12-25). Pin `ultra-core>=0.10.6,<0.11` mantido (publicado: 0.10.8). Ver [CHANGELOG](CHANGELOG.md).

Irmão do **qobuz-dl-ultra**: mesma organização de código, mesma pasta/nome de arquivo, mesmos marcadores `[IN PROGRESS]`/`[INCOMPLETE]`, mesmo catálogo local (`library.db`), scan, sync de favoritos e `doctor`. Uma biblioteca que mistura os dois serviços funciona com os dois programas.

## 📑 Índice

* [✨ Funcionalidades](#-funcionalidades)
* [📥 Instalação](#-instalação)
  * [📱 iPhone/iPad (a-Shell)](#-iphoneipad-a-shell)
  * [💻 Desktop / servidor](#-desktop--servidor)
* [↺ Resetar e limpar](#-resetar-e-limpar)
* [🔑 Login](#-login)
* [💻 Uso](#-uso)
* [🗂️ Catálogo local, scan e sync](#️-catálogo-local-scan-e-sync)
* [🔔 Hooks pós-download (webhook, ntfy, Plex/Jellyfin)](#-hooks-pós-download-webhook-ntfy-plexjellyfin)
* [⚙️ Configuração](#️-configuração)
* [Atalho do iOS, fila e perfis](#atalho-do-ios-fila-e-perfis)
* [🔧 Solução de problemas](#-solução-de-problemas)
* [🌍 Windows, macOS, Linux, iOS e Termux](#-windows-macos-linux-ios-e-termux)
* [🧪 Desenvolvimento](#-desenvolvimento)
* [⚠️ Aviso legal](#️-aviso-legal)

## ✨ Funcionalidades

* **Lossless e Hi-Res** (FLAC 16-bit/44,1 kHz ou 24-bit com a taxa de cada faixa, conforme o plano) e AAC. O programa pede exatamente a qualidade configurada (`-q/--quality`, `quality` do config.ini, assistente ou pergunta da busca; com 4, sonda o tier máximo mesmo se o catálogo anunciar menos) e mostra a qualidade **real entregue** de cada faixa (por exemplo, `FLAC 24bit/48kHz`, `AAC 320 kbps`) — no cabeçalho (`Qualidade pedida: Hi-Res Lossless (FLAC 24-bit, taxa por faixa)`; sem rótulo de teto do catálogo, só a real entregue depois da setinha quando diverge), na árvore, no resumo agrupado com codec e nas tags. Nada de taxa prometida: sem fonte confiável, a qualidade sai como desconhecida, nunca inventada. Só desce um degrau quando a API confirma que o tier está indisponível (`--no-fallback` desliga); falha de rede, autenticação, rate limit ou manifesto inválido não vira fallback silencioso.
* **Terminal e pasta pelo renderer do ultra-core (master não lançada)**: 1 branco entre o `Concluído` do Booklet e o primeiro `Baixando`, nenhum branco entre blocos de faixa, painel com 1 branco antes/depois, download paralelo sem ordenação de exibição (`Baixando`/`Concluído` à medida que acontecem, com flush; faixa travada não segura as outras), linha viva única após 5 s nomeando a espera e `tags` ordenado por álbum. A pasta padrão traz formato + qualidade real sondada (ex.: `[FLAC 24/48]`); álbum misto fica numa pasta só — preservando álbum, ordem das faixas, capa e booklet juntos, porque dividir por qualidade quebraria o álbum em pastas parciais — com a etiqueta listando as qualidades reais distintas sondadas, sem prometer teto, e o `organize` sonda os arquivos do disco. `[ATMOS]` só quando as músicas são realmente Atmos sondadas nos arquivos/entrega — catálogo Atmos sem entrega Atmos sai com a etiqueta real (ex.: `[FLAC 24/48]`), e álbum misto Atmos+FLAC lista ambos reais (`[FLAC 24/48 · ATMOS]`), sem prometer Atmos para tudo.
* **Python puro, sem ffmpeg obrigatório.** O Tidal entrega Hi-Res como DASH (FLAC dentro de MP4 fragmentado); o remux para FLAC nativo é feito em Python (`fmp4.py`), sem re-encode, com SEEKTABLE gerada dos quadros logo após o STREAMINFO (primeiro bloco, obrigatório; navegação fina no player) e sync de cada quadro validado. `dfLa` fora dessa ordem é layout rejeitado com erro nomeado e cai p/ o ffmpeg (`-c:a copy`) no modo `auto` -- nunca FLAC inválido em silêncio; ffmpeg é só plano B.
* **Funciona no a-Shell**: dependências obrigatórias sem extensão nativa (`ultra-core`, `httpx[http2,socks]`, `mutagen`, `colorama`, `prompt_toolkit`, `tqdm`, `segno` e `packaging`), sem keyring por padrão (token em arquivo `0600`), sem `aiosqlite`/`tenacity`; saída adaptada a tela estreita. `rapidfuzz`, `brotli` e `cryptography` ficam opcionais porque podem exigir wheels específicos no iOS.
* **Tags completas**: título/artista/álbum, faixa/disco, data, ISRC, `BARCODE` (UPC), copyright, BPM, **ReplayGain de faixa e álbum**, capa, letra e IDs do Tidal (`TIDALTRACKID`, `TIDALALBUMID`) — os IDs permitem ao `scan` reconhecer seus álbuns com certeza. FLAC e M4A.
* **Nomes de arquivo por artista principal**: placeholders `{artist}` e `{track_artist}` priorizam artistas com crédito principal (`MAIN`); quando a API não classifica os créditos, usam o campo singular `artist`. Tags e créditos mantêm a lista completa.
* **Capa Apple HQ + links Apple Music** (igual ao qobuz-dl-ultra): a capa é buscada primeiro na Apple, na maior resolução que couber, com prova de identidade por UPC/ISRC (duração, posição, nº de faixas, lista de faixas e imagem quando há Pillow); sem correspondência confiável, vale a capa do Tidal. Em títulos Tidal com o sufixo `(Video Album)`, a busca remove o sufixo e compara apenas as faixas de áudio, nunca os clipes. Origem na tag `COVER_SOURCE` e no COMMENT, links em `APPLE_MUSIC_TRACK_URL`/`APPLE_MUSIC_ALBUM_URL`. Desligue com `og_cover = false` no `config.ini`.
* **Capa animada opt-in (canvas)**: desligada por padrão (`animated_cover = true`, `--animated-cover` ou no assistente, com padrão Não); ligada, quando o álbum traz `videoCover` no Tidal, baixa o vídeo curto em loop como `canvas.mp4` ao lado das músicas, uma vez por álbum (playlist como álbuns agrupa por álbum; faixa avulsa grava na pasta dela), com aviso único `CAPA ANIMADA: canvas.mp4 (uma vez no álbum)`. `cover.jpg` e a capa embutida continuam intactas, arquivo existente nunca é sobrescrito, sem canvas nada extra acontece e falha vira aviso sem derrubar as músicas; player sem suporte ignora o arquivo. Playlist comum (pasta única) não grava, para o `canvas.mp4` de álbuns diferentes não colidir no mesmo nome.
* **Arquivos auxiliares** (iguais aos do qobuz-dl-ultra): `<Álbum> - Tracklist.txt` com créditos e letras anexadas (`--no-credits` desliga), `.report.json` + `report.html` na pasta do álbum/faixa/playlist e `collection_index.jsonl` ao lado do banco. Com `--musicbrainz` (opt-in), grava também os IDs do MusicBrainz quando título, versão, álbum e artista conferem.
* **Vídeos identificados**: MP4 recebe título, artista, álbum, data, capa e `TIDALVIDEOID`; o TS do HLS sempre é convertido para MP4 (remux em Python puro, sem ffmpeg).
* **Letras**: embutidas nas tags com `LYRICS_SOURCE`/`LYRICS_LANG`/`LYRICS_BILINGUAL` e, quando sincronizadas, também em `.lrc` com cabeçalho `[by:]`/`[la:]` e marcas normalizadas, igual ao qobuz-dl-ultra. O COMMENT registra fonte, sincronia, idioma e bilinguismo — o idioma é o da letra entregue (letra em português rotulada EN pelo provedor sai PT; sem evidência, `unknown`, nunca EN chutado).
* **Retomada inteligente**: pasta `[IN PROGRESS]` durante o download; se algo falha vira `[INCOMPLETE]` e a próxima execução só baixa o que faltou. Cada faixa que não baixou deixa um marcador `<nº>. <título> [INDISPONÍVEL] 🅴.missing.txt` (🅴 só se explícita, sempre último token) na pasta (some quando ela baixa no retry), igual ao qobuz-dl-ultra. Arquivos temporários usam `~tmp_` (sem ponto, para o app Arquivos do iOS).
* **Álbuns, faixas, playlists e mixes (com `.m3u8`), artistas e vídeos musicais**. Mix (`https://tidal.com/mix/<id>` ou `https://tidal.com/browse/mix/<id>`) é coleção equivalente à playlist: faixas e vídeos na ordem da página (`pages/mix`), pasta de áudio pela regra `playlist_folder` com raiz própria `Mix/<título>` (mix homônimo de playlist não mistura nem sobrescreve o `.m3u8` dela), vídeos em `TIDAL Vídeos/Mixes/<título>`, cabeçalho/resumo `MIX`, `--so-videos`/`--sem-videos`/`--dry-run`/`--tag-only` como na playlist, e nome/fila/`retry`/Atalho pelo link (`[ TIDAL · MIX ] <título>`). `sync-playlist`/`import-playlist`/`export-playlist` não aceitam mix, multi-disco em `CD 01`, `CD 02`. Quando o álbum traz vídeos, o cabeçalho mostra a divisão por CD e a numeração dos clipes quando a API fornece essa posição; eles ficam em `TIDAL Vídeos/Albums/...`, fora da árvore de músicas; vídeo direto (link de vídeo, fila, retry ou delegado) vai p/ a mesma pasta do álbum quando o álbum é conhecido, senão p/ `TIDAL Vídeos/Artists/<artista principal>/` — nunca solto na raiz de vídeos, e aparecem com `[VIDEO]` na árvore do terminal. O ID do Tidal é acrescentado ao nome do arquivo de vídeo para evitar colisões entre clipes. Por padrão, `TIDAL Vídeos` fica ao lado de `TidalDownloads`.
* **Vídeo (HLS)**: `video_quality` (padrão `high`, `--video-quality low/medium/high`) é o teto pedido à API e à variante — `high` escolhe a melhor variante do master (resolução, banda, fps; muxada vence áudio em rendition separada equivalente), nunca acima do configurado; se o teto não está disponível p/ a conta/vídeo e `allow_quality_fallback` está ligado (padrão), desce `medium`→`low` com aviso, e a qualidade exibida é a real da variante baixada (resolução/banda), não o teto. Escolhe a variante pela qualidade, decripta segmentos AES-128 quando o CDN usa (mecanismo padrão do próprio HLS, não é DRM), remux para `.mp4` sempre: em Python puro (H.264 + AAC, sem re-encode, funciona no a-Shell), com ffmpeg só como plano B; sem conversão possível, o item falha em vez de entregar `.ts`. Com `--so-videos`, álbum/playlist/artista baixa só os vídeos e ignora as músicas, sem tocar a pasta/sentinela de áudio (álbum parcial continua com as pendências p/ o `retry`); a flag não existe no `sync-favorites`, que sempre baixa o álbum de áudio completo. O `cover.jpg` solto na pasta de vídeos (com `save_cover_file`) só é gravado se ainda não existir — capa personalizada sua (inclusive `Cover.JPG`) nunca é sobrescrita — e falha ao gravar a capa vira aviso, sem derrubar os vídeos. Áudio de vídeo fora de AAC-ADTS (ex.: AAC-LATM) não vira MP4 mudo: o remux Python falha p/ o ffmpeg e, sem ele, o item falha.
* **Letras com reforço**: a letra do Tidal é o primeiro provedor da cascata do [ultra-core](https://pypi.org/project/ultra-core/) (a mesma do qobuz-dl-ultra: LrcRed, BetterLyrics, BiniLyrics, Musixmatch, Unison, LyricsPlus, SimpMusic, [LRCLIB](https://lrclib.net), KuGou e Megalobiz, com tradução bilíngue opcional). Tradução automática é opt-in desligado por padrão (`lyrics_auto_translation = true`, `--lyrics-auto-translation` ou no assistente, com padrão Não): usa o Google Tradutor web não oficial, as linhas da letra são enviadas ao Google e ela só entra quando nenhuma fonte traz tradução humana; o COMMENT marca `tradução automática`; com o pin `ultra-core>=0.10.6,<0.11` o recurso tem efeito (o núcleo 0.10 lê `lyrics_auto_translation`). Na `master` não lançada (o PyPI 0.6.1 ainda gravava a plana), o padrão é `only_synced_lyrics = true`: sem letra sincronizada em nenhuma fonte, a letra plana (do Tidal ou da cascata) e o TTML sem tempos são descartados e o resumo/Atalho dizem `Sem letra`, sem provedor falso; a plana nunca entra, em nenhuma hipótese: `only_synced_lyrics = false` antigo é normalizado p/ `true` (leitura, `config set` e `config completar` corrigem) e `--no-only-synced-lyrics` é aceita sem efeito. Matching LrcRed com identidade forte (ISRC exato ou título+artista+álbum) vence duração divergente (PRISCILLA — HIGH 2:12 × 2:28); sem ela, a tolerância recusa homônimo; na `master` não lançada a cascata roda com orçamento de 15 s por fonte e a árvore mostra o ramo `Qualidade` real, sem ramo `Capa` igual ao qobuz (capa reutilizada avisada uma vez fora da árvore). Desative o reforço com `--no-lyrics-fallback`. **Formato × local independentes** (`lyrics_format = lrc|ttml|ambos`, `lyrics_location = embutida|arquivo|ambos`; flags `--lyrics-format`/`--lyrics-location`): o padrão é `lrc + embutida` (principal intercalada original/tradução no mesmo timestamp, como o Neutron mostra; sem campo `LYRICS-<LANG>` duplicado no padrão `lyrics_translation_layout = juntas` (principal bilíngue no mesmo timestamp, padrão de fato dos players); `separadas` é opt-in (principal só original + `LYRICS-<LANG>` só tradução, mas nenhum player comum lê o campo e a tradução fica invisível na maioria)), TTML é opcional (`LYRICS_TTML` embutido e/ou sidecar `.ttml`, sem deslocar a principal), arquivo é sidecar `.lrc`/`.ttml` ao lado, e `lyrics_word_sync` é independente (padrão `false`: LRC linha por linha p/ o Neutron, marcas por palavra/letra removidas da candidata/existente; só fica com `true` explícito). Na master não lançada, existente monolíngue sobe p/ bilíngue, bilíngue fora do alvo (es+en com alvo pt-BR) faz upgrade p/ o alvo (humana, ou automática com opt-in) sem `--force` rebaixar de nível, e tradução só em campo/TTML/sidecar converte p/ a principal intercalada, com `--force` pareando timestamps diferentes por ordem quando inequívoco. O legado `lyrics_ttml = true`/`--lyrics-ttml` migra para `ambos/ambos`; valor inválido é erro claro. Vale no download direto/fila/retry/delegado, nos retroativos `lyrics`/`tags`, no `organize` (leva `.lrc`/`.ttml`), assistente, preferências, `inspect` e `doctor`.
* **Letras retroativas**: `tidal-dl lyrics [DIR]` preenche letras em FLAC/M4A/MP3 que já estão na biblioteca, sem baixar o áudio novamente: a letra do próprio Tidal primeiro (pelo `TIDALTRACKID` gravado, com login), depois a cascata do ultra-core respeitando `lyrics_providers`/tradução do config.ini (ou `--provedor NOME`) e o `--proxy`. As chaves de letra do config valem como no download: `lyrics_fallback = false` limita ao Tidal, `only_synced_lyrics` (sempre `true` na master não lançada; `false` antigo normalizado) descarta a letra plana/TTML sem tempos e `lyrics_format`/`lyrics_location` mandam nos quatro destinos (LRC/TTML × embutida/arquivo). Mesmas salvaguardas do qobuz-dl-ultra: `--dry-run`, `--max-workers N` (máximo efetivo 3), `--resume`/`--incremental` e `--undo`/`--undo-list` (letra embutida e `.lrc`/`.ttml`). Letra bilíngue com `tradução automática` no COMMENT não conta como humana: sem `--force`, o retroativo só a troca por tradução humana e nunca a rebaixa. `--force` substitui letras existentes só por sincronizada; sem sincronizada, a existente fica e o resultado diz que foi mantida; sem login, roda a cascata sem o Tidal. `--refazer-pausas` refaz só as pausas ♪ ♪ ♪ das letras do Tidal já gravadas que têm o símbolo (marcador explícito com pausa de 3 s ou mais), regravando só as que mudam, sem inserir nem trocar nenhuma outra letra e sem usar o progresso do `lyrics` normal, igual ao qobuz-dl-ultra.
* **Tags do download iguais às do qobuz-dl-ultra**: COMMENT técnico (`Fonte: Tidal`, qualidade, duração, tipo, lançamento, ID e URLs da faixa/álbum/artista, capa e letra) com link tags `TIDAL_TRACK_URL`/`TIDAL_ALBUM_URL`/`TIDAL_ARTIST_URL` derivadas, `LABEL`, só `DATE` (sem `YEAR` duplicado), ReplayGain no formato cru e preservação das tags já existentes de outro vocabulário (ex.: `QOBUZTRACKID` ao retaguear) em vez de limpeza total. O COMMENT tem endereço fixo por categoria (01 ORIGEM, 02 QUALIDADE, 03 FAIXA, 04 LINKS DO SERVIÇO, 05 LINKS EXTERNOS, 06 CAPA, 07 LETRA, 08 NOTAS; cabeçalho só no painel, slot vazio colapsa, notas suas sempre no fim): valor novo troca só o slot dele e, num re-download sem capa/letra/links Apple novos, os slots antigos ficam em vez de sumirem. Álbum multi-disco: subpasta `CD 01` + nome normal da faixa, sem duplicar o disco no nome. Na `master` não lançada (PyPI 0.6.1 ainda não), `TITLESORT`/`ALBUMSORT` são cópia exata do `TITLE`/`ALBUM` gravados, sem código de ordenação: player que trata palavra inicial como artigo (ex.: "Die") ordena pela letra real; vale também no vídeo MP4 (`sonm`/`soal`), no existente completado e no `--tag-only`, e `no_track_title_tag`/`no_album_title_tag` removem o sort junto.
* **Tags retroativas**: `tidal-dl tags [DIR]` corrige as tags de FLAC/MP3/M4A a partir dos metadados atuais do Tidal, com a exibição em streaming (cabeçalho com respiro, bloco de cada arquivo com flush assim que ele conclui -- também com API, sem esperar o álbum fechar -- com flush na ordem certa por álbum/faixa (paralelo bufferiza concluídos posteriores), índice `[03/16]` sem posição no título, painel `ÁLBUM` uma vez junto do primeiro item do grupo com Título/Artista/Tipo/Faixas N de M/Gênero com a fonte/Capa reaproveitada, painel `SEM ID DO TIDAL`, atenção amarela sem ID/capa não achada, linha viva só após 5 s sem bloco com etapa/provedor/tempo/teto e resumo enxuto sem Álbuns/API/Gênero/Campos/Capas). O gênero é posto de verdade pela cadeia faixa Tidal → álbum Tidal → Apple Music validada, substituindo o existente conforme o `--multi-tags` (valores separados ou texto único); sem gênero em nenhuma fonte o existente fica, e `--offline`/sem ID só converte o já gravado. `--tags-only` mantém a imagem intocada, mas pode consultar só os metadados Apple para gênero; valores `None`/`null`/`Unknown` deixam de ser gravados. Zeros de ReplayGain da API não sobrescrevem valores válidos existentes. `--calcular-replaygain` analisa localmente o áudio com FFmpeg/EBU R128 (-18 LUFS) e preenche somente `REPLAYGAIN_TRACK_GAIN`/`PEAK` ausentes ou zerados; valores válidos são preservados e FFmpeg é opcional. Sem flag de modo, em terminal interativo e com capa pesquisável (login/API), ele pergunta "O que atualizar?" (tags e capas/só tags/só capas; Enter = padrão; Ctrl+C/EOF cancelam sem gravar; `--quiet`/`--dry-run`/`--offline`/`--report`/JSON/Atalho não perguntam e offline/sem login não oferece só-capas sem API). `--covers-only` só troca a capa (tags intactas, salvo o COMMENT da capa), `--both` é o padrão, e `--force-covers` força a troca quando houver capa validada. `--multi-tags`/`--no-multi-tags` controlam os campos multivalorados no download e no retag; quando ligado, `ARTIST`, `ALBUMARTIST`, os `*SORT` e os gêneros ficam em valores separados. Preserva letras, COMMENT técnico e tags de outro serviço; `--dry-run`, `--resume`, `--incremental`, `--undo` e `--undo-list` continuam disponíveis. Na `master` não lançada, o `tags` (API e local/offline) também corrige `TITLESORT`/`ALBUMSORT` p/ a cópia exata do `TITLE`/`ALBUM` final em FLAC/MP3 (`TSOT`/`TSOA`)/M4A (`sonm`/`soal`), migrando representação legada (`TXXX:<campo>`/freeform) e mostrando a migração no `--dry-run`; checkpoint `--incremental` anterior a isso não pula arquivo já processado. O `tags` também força a ordem canônica do COMMENT (endereços fixos por categoria) mesmo quando só reordena: fora de ordem sem valor novo regrava canônico e a segunda execução não muda nada; `--covers-only` só troca capa/links Apple nos slots deles, sem regravar só para reordenar.
* **Diagnóstico por item**: o resumo mostra índice de faixa/vídeo, qualidade alvo, qualidade entregue e o motivo de qualquer limitação ou fallback. Um índice só em toda exibição (árvore, barra paralela e resumo), igual ao qobuz-dl-ultra: álbum de 1 disco `[01/03]` (faixa/total), multi-disco `[01.01]` (disco.faixa), faixa avulsa `[03/12]` com o total conhecido (`[03]` sem ele, sem inventar) e playlist `[01/20]` (posição/total). O `TRACKTOTAL` gravado é por disco em todos os caminhos (álbum, faixa avulsa, playlist, `--playlist-as-albums`, `--tag-only` e `tags` retroativo; com `--continuous-track-numbers`, número 1..N e total do álbum) e o disco vai registrado no `.report.json` (`numero` `01.01` no multi) e na sentinela (`disc`/`disc_total`).
* **Dedup** por banco (`tidal_dl.db`) + **sentinela** `.streamrip.json` em cada álbum (com `quality.sampling_rate` em kHz; vídeos usam só o banco). Com `save_cover_file`, o `cover.jpg` solto sai também no download de faixa avulsa, na pasta do álbum dela — em todos os fluxos (álbum, `--so-videos`, faixa avulsa, playlist como álbuns) ele só é gravado se ainda não existir, e erro de escrita na capa (ex.: `Operation not permitted` no a-Shell) vira aviso sem derrubar o download. Na `master` não lançada, o desfecho sai uma vez por álbum antes do áudio e acima do booklet, igual ao qobuz (`[+] Capa salva   cover.jpg · Apple (HQ)`/`· Tidal`, `Pulando cover art: cover.jpg (Já baixado)` no existente sem origem inventada, `Capa embutida · <origem>` só embutindo, nome/reuso na playlist comum e `Pulando capa: nenhuma fonte disponível` sem capa), em álbum/faixa/vídeo/playlist, sequencial/paralelo, fila/`retry`/delegado e existente pulado pelo banco (que completa o `cover.jpg` faltante); a linha não vaza para o resumo do Atalho.
* **Biblioteca compartilhada com o qobuz-dl-ultra** (ultra-core): mesmo catálogo `library.db` (schema único), mesmo banco de dedup, mesma sentinela, mesmos nomes de pasta/faixa (templates, sanitização fullwidth, marcador `🅴`, título sem versão, pasta `Playlist/` singular sem índice, release type pela mesma heurística) e mesmo scan — uma biblioteca mista funciona nos dois programas.
* **Organização da biblioteca**: `tidal-dl duplicates` (faixas repetidas, `--mover`/`--desfazer`/`--por-isrc`/`--versoes`/`--historico`), `tidal-dl cleanup` (temporários abandonados e pastas vazias, simula por padrão; reporta a lixeira do iOS e `--apagar` força a limpeza dela), `tidal-dl organize` (reaplica os formatos locais com prévia `--dry-run` e `--undo`) e `tidal-dl inspect` (inspetor completo, igual ao qobuz-dl-ultra: arquivo em painéis com tags por assunto, capa, letra, sentinela, diagnóstico e autenticidade espectral com gráfico HTML; pasta abre navegador de arquivos, `--resumo` resume, `--auditar` confere pasta/sentinela/COMMENT contra o áudio, `--completo` decodifica e mede volume com ffmpeg, `--comparar` confere contra o Tidal e simula o `tags`, `--abrir` abre o link gravado; o COMMENT sai destrinchado em painel próprio (cada parte na sua linha, rótulo em `accent_color`, links em linhas próprias; COMMENT legado de MP3 com as partes juntadas por ` | `, inclusive a linha da letra depois dos links, também é separado e o link continua clicável) e os links do relatório saem no painel `LINKS`, na mesma largura dos painéis vizinhos, com cada URL quebrando visualmente dentro do retângulo (bordas intactas, nada vaza) e um link só — clicar qualquer pedaço abre o endereço completo; sem cor/TTY ou no modo Atalho, cada URL do `LINKS` sai inteira numa linha só, fora do painel, pronta para copiar).
* **Lixeira do a-Shell/iOS automática** (master não lançada; o PyPI 0.6.1 ainda não tem): no iPhone/iPad, apagar no a-Shell/Arquivos manda o conteúdo para `~/Documents/.Trash` e nada esvazia essa pasta — ela já chegou a 13 GB. No início do download (direto, fila, `retry` e delegado) e no `doctor`, o programa varre a lixeira no máximo 1x/24h (marcador compartilhado `~/Documents/.ultra-dl/.trash-auto-clean`; espaço livre abaixo de 2 GiB, `doctor --fix` e `cleanup --apagar` destravam): sai o que está há mais de `trash_retention_days` dias (padrão 7) e, se o restante passar de `trash_max_size_mb` MB (padrão 1024; `0` = sem teto), as entradas mais antigas até caber — nunca item com menos de 1 hora. Só no iOS/a-Shell (fora é no-op), só conteúdos de primeiro nível de `~/Documents/.Trash`/`~/.Trash` validados (a pasta `.Trash` nunca é apagada, symlink interno apaga só o link e nunca é seguido), erro por item não derruba o comando e `--dry-run` nunca apaga. Desliga com `trash_auto_clean = false` ou `ULTRA_TRASH_AUTO_CLEAN=0` (o `config completar` só acrescenta as chaves faltantes, nunca sobrescreve). Quando libera algo, uma linha concisa diz quanto (`Lixeira: liberou 13 GiB (…)`); `--quiet`/`--json`/`--atalho`/`progress_json` limpam sem linha solta. O `doctor` mostra o item `Lixeira` (tamanho/itens/automática/retenção/teto/liberou; `--json` traz o objeto `trash`) e o `cleanup` reporta a lixeira no painel (simulação diz o que liberaria; `--force` sozinho nunca apaga). O motor é o `ultra_core.lixeira` quando o núcleo instalado o traz; com o pin publicado `ultra-core>=0.10.6,<0.11` vale a cópia local idêntica (`tidal_dl/auxiliares/lixeira.py`).
* **Playlists de outras plataformas e sync**: `import-playlist` lê TXT, CSV e JSON exportados (incluindo manifestos `ultra-playlist` do qobuz-dl-ultra) ou links públicos do ListenBrainz, Deezer e do próprio TIDAL. O manifesto preserva o ISRC; quando existe, o matching exige ISRC exato antes de tentar título/artista. O programa baixa para a pasta da playlist com `.m3u8`. `sync-playlist` mantém uma playlist do TIDAL e a pasta local em sincronia (baixa o que falta, move o que saiu para `_removidas/`). Criar a playlist na conta TIDAL não está disponível: o cliente da API só lê playlists/favoritos.
* **Hooks pós-download** (iguais aos do qobuz-dl-ultra, desligados por padrão): `--webhook URL` (POST em JSON por lançamento e no fim da sessão, com assinatura HMAC opcional), `--ntfy TOPICO` (notificação no celular ao fim) e `--rescan plex,jellyfin` (pede ao servidor de música que reescaneie, uma vez no fim e só se baixou faixa nova). Falha de hook vira aviso e nunca derruba o download; tokens ficam ocultos no `config show`/`get`. Detalhes em [`docs/EVENTOS_E_HOOKS.md`](docs/EVENTOS_E_HOOKS.md).
* **Modo Atalho do iOS completo** (`dl --atalho`), igual ao qobuz-dl-ultra: o download roda no "Execute Long Command" do a-Shell avisando cada etapa no banner do iOS (barra de progresso e Dynamic Island, anel que anda dentro da faixa), com resultado devolvido sendo só o resumo total da fila em texto puro (sem barra tqdm/progresso, log, caixa, ANSI ou aviso intermediário — aviso relevante é dobrado no resumo; durante a execução só o banner do Long Command avisa), banner em 32 caracteres com progresso escalonado: cada etapa real vira uma tela `[01/10] Nome da música - Etapa` (Download, Capa, Letra, provedor real + sincronia numa tela só — `LrcRed - sincronizada`, `Sem letra` sem provedor inventado (plana nunca entra na master não lançada), tradução sem apagar provedor/sincronia —, Tags, Pronta ✓; nome cortando no meio com … p/ a etapa caber inteira em 32 (etapa longa sacrifica nome/cabeça/prefixo, nunca a etapa), sequencial com % no Download e paralelo com buffer ordenado por item (etapas completas de uma faixa/vídeo antes das do próximo, na ordem total do álbum/fila, 1 s por tela, sem intercalar e sem travar o download; anel/heartbeat pelo progresso real), álbum misto com numeração geral no banner (`[26/27] Timeless - Vídeo Pronto`, mesmo denominador do anel) e nenhuma etapa descartada/coalescida — Pronta/Falha na ordem do item), resumo em texto puro para a notificação com parcial X/Y, nome sempre `Artista — Título` (faixa/álbum/playlist/vídeo, sucesso, parcial, falha e já existia; nome longo divide o orçamento entre artista e título com corte no meio das duas partes, nunca só o artista; vídeo direto aparece uma vez só, contando `1 vídeo · 1 novo` em `[ VÍDEO ]` (identidade tipo+ID nos eventos, sem duplicar por pasta renomeada/arquivo `.mp4`)), faixa que faltou e motivo curto (nunca só ID nem `saiu com código 1`; `--atalho-json` é o canal interno entre programas), vigia contra travamento e banner desde o primeiro segundo. **Perfis de conta e fila única compartilhada** também iguais: `--perfil NOME` separa `config.ini`, token e bancos por conta (a fila é uma só para `udl`, Qobuz e Tidal, com o perfil gravado no item); `tidal-dl adicionar LINK...` (atalho de `fila adicionar`, confirma com o nome em texto puro, sem login; flags de download depois do link ficam guardadas no item e `--simular` não grava) e `tidal-dl fila adicionar|listar|nome|repetir|retry|limpar|remover|baixar` aceitam link dos dois serviços e `dl --atalho @fila` esvazia a fila inteira na ordem de chegada, baixando os do Tidal e delegando os do Qobuz ao `qobuz-dl`, que um Atalho rápido alimenta enquanto um download roda.
* **Aviso de demora**: nenhuma espera possível fica muda — 0–4 s nada, linha viva curta aos 5 s sem repetir etapa/provedor/título da largada (`[*] 2 esperas: MusicBrainz · 17s`, `Capa: Apple · 5s`), espera conhecida de 4 s ou mais (Retry-After/429, cooldown, pausa configurada) avisa de imediato com contagem regressiva curta (`tenta em 20s`), linha permanente `[!]` no mesmo formato aos 30 s e depois no máximo uma por minuto, fechamento/resumo curtos no fim, aviso agregado no paralelo e `sem dados · Xs` na barra sem bytes (bytes fluindo não avisa; stall real avisa e some ao retomar). Qualquer largura, inclusive iPhone menor: uma linha física só, nunca a última coluna, segmentos inteiros caindo antes de etapa/provedor/tempo; flush imediato, a viva sem branco próprio dentro do bloco e a permanente seguinte ocupando o lugar dela, sem salto (respiro só entre blocos/painel; largura do terminal consultada a cada redesenho, girar/dividir a janela no a-Shell/iPad não quebra nem duplica, e a barra sequencial nunca ocupa a última coluna nem alterna com a viva), viva limpa antes de linha permanente e some ao terminar, rótulo antes de `:` em `accent_color` e resto na cor padrão. Vale em download, fila, retry, tags/lyrics retroativos, organize, inspect, duplicates, cleanup, doctor, sync, watch, hooks e login (espera do usuário no QR/servidor mostra a validade, sem virar demora incomum). Tela estreita do iPhone em uma linha; pipe/log só permanentes sem ANSI; `--json`/`--progress-json` só evento estruturado em stderr; `--quiet` cala até 60 s; `NO_COLOR`/`--no-color` sem cor; Atalho em texto puro de até 32 caracteres; heartbeat do modo (`processando a fila`) é só do Atalho (banner/`progress`) e não imprime no terminal intercalado na árvore paralela — no terminal só demora real avisa; nunca token nem URL com query na linha. Desliga/ajusta com `TIDAL_DL_DEMORA=off|quiet|json` (o `off` cala também o banner do Atalho; pausa `--delay` anuncia `Pausa · volta em 20 s` nele). Conciso em tudo: descrições de flag/comando da home e da ajuda curtas (≤72/≤100 caracteres) e avisos de todos os modos sem linha grande, cabendo no terminal menor do iPhone.
* **Somente streams de áudio sem criptografia.** Se o Tidal devolver um stream de áudio protegido, o programa tenta a qualidade abaixo; não há descriptografia de áudio no projeto. (Vídeo é diferente: a criptografia AES-128 do HLS é padrão do formato, resolvida com a própria chave que o manifesto entrega — não é DRM.)

## 📥 Instalação

### 📱 iPhone/iPad (a-Shell)

1. Instale o **a-Shell** na App Store.
2. Instale as dependências (todas Python puro):
   ```sh
   pip install "ultra-core>=0.10.6,<0.11" "httpx[http2,socks]" mutagen colorama prompt_toolkit tqdm segno packaging
   ```
3. Instale o programa (PyPI, versão atual 0.6.1) **ou** copie a pasta do projeto para dentro do a-Shell:
   ```sh
   pip install tidal-dl-ultra
   # ou, a partir da pasta do projeto:
   pip install .
   ```
4. Diga onde ficam config e downloads (a pasta `~/Documents` é visível no app Arquivos):
   ```sh
   export TIDAL_DL_IOS_HOME="$HOME/Documents"
   ```
   Se não definir, o a-Shell é detectado sozinho e `~/Documents` é usado.
5. Use `python3 -m tidal_dl ...` (se o comando `tidal-dl` não existir no PATH do a-Shell — se aparecer `login: command not found`, é isso):
   ```sh
   python3 -m tidal_dl            # tela inicial: sessão, comandos e primeiros passos
   python3 -m tidal_dl interactive # abre o modo interativo (aliases: i, fun)
   python3 -m tidal_dl login
   python3 -m tidal_dl dl https://tidal.com/browse/album/123456
   ```
   Para digitar só `tidal-dl`, crie um atalho (e coloque a mesma linha no arquivo de inicialização do a-Shell para valer sempre):
   ```sh
   alias tidal-dl='python3 -m tidal_dl'
   ```

Dicas para o a-Shell:
* `directory`/`video_directory` com `~/...` (ex.: `~/TidalDownloads`) são entendidos como dentro de `~/Documents` — o `~` do shell —, não na raiz do container do app (o `$HOME` do Python, onde gravar dá `[Errno 1] Operation not permitted`). Caminho absoluto de container antigo, sem `/Documents`, também é remapeado para `~/Documents`; se o a-Shell for reinstalado e o container trocar de UUID, pasta gravada do container antigo com sufixo `Documents/...` é autocorrigida na leitura: regravada uma vez como `~/Documents/...` no `config.ini` e o aviso de destino indisponível some. Pasta externa (iCloud/Arquivos) fica onde está, mesmo indisponível — sem regravar por cima da sua escolha. Configs que ainda apontem para o padrão legado `TidalVideos` migram para `TIDAL Vídeos` ao lado de `directory`; pastas personalizadas continuam intactas.
* O destino configurado/fornecido é tentado primeiro: pastas ausentes criáveis são criadas e usadas. Antes de baixar, o programa testa a escrita; se o destino estiver indisponível (por exemplo, iCloud Drive não montado/autorizado), usa nesta operação o default do projeto (áudio em `$TIDAL_DL_IOS_HOME/TidalDownloads` ou `~/Documents/TidalDownloads`; vídeo em `$TIDAL_DL_IOS_HOME/TIDAL Vídeos` ou `~/Documents/TIDAL Vídeos` no a-Shell; nos demais SOs, `TidalDownloads` e `TIDAL Vídeos` relativos ao diretório de trabalho/runtime), com aviso do motivo e caminho efetivo. A mídia e os artefatos do download acompanham esse destino; `config.ini` não é alterado. Se também não for possível gravar no default, o download informa erro explícito.
* Sandbox do a-Shell (documentação oficial em [holzschu/a-shell](https://github.com/holzschu/a-shell)): só dá para gravar em `~/Documents/`, `~/Library/` e `~/tmp/`, as variáveis de ambiente apontam para `~/Documents/` e o `pip` só instala pacotes Python puro — por isso o núcleo do programa não tem dependência compilada e nada aqui grava fora das pastas configuradas. Um `cover.jpg` personalizado que você colocou na pasta do álbum/vídeos pelo app Arquivos é preservado (não é sobrescrito no download), e se a gravação da capa solta falhar com `Operation not permitted`, o download segue com aviso.
* Deixe a tela ligada durante downloads longos (o iOS suspende apps em segundo plano).
* Em rede móvel ruim use `--concurrency 1`.
* `python3 -m tidal_dl doctor` mostra o que falta, sem mexer em nada.
* Sem ffmpeg tudo funciona: o remux FLAC é interno (o `inspect --completo`/espectral só degrada com aviso). Quando o ffmpeg é usado (plano B do remux, `--verify-download`, `inspect --completo`/espectral, ReplayGain do `tags`), a descoberta é segura e explicada (correção na `master`, ainda não lançada no PyPI 0.5.11): `--ffmpeg-location PASTA_OU_ARQUIVO` (ou `ffmpeg_location` no `config.ini`, ou `TIDAL_DL_FFMPEG_LOCATION`) aponta a pasta do binário ou o arquivo dele, com expansão de `~`/`%VAR%`/`$VAR` e o `ffprobe` procurado ao lado; explícito inválido é indisponível com o motivo, sem cair em silêncio para outro ffmpeg. Sem explícito, vale o `PATH` (entrada vazia/relativa ignorada: binário plantado na pasta atual nunca roda) e depois `$APPDIR/bin` no a-Shell; no Windows valem as extensões seguras do PATHEXT (`.exe` preferido, `.bat`/`.cmd` via `cmd.exe`, `.ps1` nunca). A build é sondada uma vez (versão + muxers/demuxers/filtros/decoders/encoders, com cache): feature ausente vira "indisponível" com o motivo, nunca "áudio corrompido"; a verificação usa `-xerror`, todo ffmpeg roda com `-nostdin`, stderr capturado com teto e cancelamento/timeout mata o processo filho. No a-Shell, `~/Documents/bin/ffmpeg.wasm` tem prioridade no terminal, mas o Python não executa `.wasm`: com o ffmpeg nativo do app presente ele é o usado (com aviso da divergência); só com o wasm, o recurso degrada com esse motivo — remova o `.wasm` para alinhar. O `doctor` mostra caminho, origem, versão, features que faltam, `ffprobe` e o aviso do wasm. A análise espectral do `inspect` usa o extra opcional `analyze` (numpy, compilado): `pip install "tidal-dl-ultra[analyze]"`; sem ele — ou se ele falhar no cálculo, como no a-Shell —, o relatório sai sem o veredito de autenticidade, com o motivo. O fingerprint de áudio do `--find-duplicates` usa o extra opcional `duplicates` (pyacoustid) e o programa `fpcalc`; sem eles, a flag degrada para MD5/ID/metadados com aviso.

### 💻 Desktop / servidor

```sh
pip install tidal-dl-ultra          # ou: pip install ".[all]" na pasta do projeto
tidal-dl login
```

Docker (NAS): `docker build -t tidal-dl-ultra . && docker run -it -v ./config:/config -v ./downloads:/downloads tidal-dl-ultra login`. A config fica em `./config/tidal-dl` e os downloads em `./downloads/TidalDownloads` (o diretório de trabalho da imagem é `/downloads`; para outra pasta, use `directory` no `config.ini` ou `-d`). A imagem inclui `ffmpeg` e o `fpcalc` do Chromaprint (`--find-duplicates` por fingerprint).

## ↺ Resetar e limpar

```sh
tidal-dl -r            # roda o assistente de configuração (cria ou substitui o config.ini)
tidal-dl -p            # apaga o banco de downloads-já-feitos (tidal_dl.db) -- não mexe nos arquivos
tidal-dl -sc           # mostra a configuração atual (atalho global de config show; --show-config)
```

Na primeira vez que você rodar um comando de download sem ter um `config.ini`, o assistente roda sozinho, em 6 etapas numeradas: cor de destaque (já valendo nas telas seguintes), login embutido (navegador, dispositivo ou pular), pasta de downloads, qualidade, nomes das pastas/faixas e preferências, com resumo para confirmar no fim. Interromper no meio não perde a cor nem o login já feitos: rodar de novo retoma de onde parou. `config`/`cfg`, `doctor`, `completion`, `update`/`upgrade` e `-sc` funcionam antes, sem assistente.

## 🔑 Login

```sh
tidal-dl login            # deslogado: menu servidor no navegador ou QR (qualquer perfil)
tidal-dl login --navegador # servidor local: Lossless / Hi-Res (recomendado)
tidal-dl login --qr       # QR/código de dispositivo: só AAC 320 kbps (--device idem)
tidal-dl user             # conta, país, plano e qualidade máxima (auth/me idem; --json p/ scripts, sem credencial)
tidal-dl logout           # apaga o token salvo neste aparelho
```

Deslogado, `tidal-dl login` mostra o mesmo menu no perfil padrão e em qualquer `--perfil`: **1) navegador com servidor local** ou **2) QR code/código de dispositivo** (no assistente há também pular). Já logado, pergunta manter/trocar; flag explícita avisa que substitui a sessão daquele perfil. Falha ou Ctrl+C num método volta ao menu. Perfil novo que só fez login retoma a configuração da etapa 3 no próximo comando, sem repetir o login.

No login por QR/dispositivo (`--qr`/`--device`), tela larga mostra o **QR code** (via `segno`, Python puro) com o endereço e o código em texto logo abaixo, para apontar a câmera do celular; no iPhone/tela estreita (a-Shell) não há QR — só o endereço clicável e o código, que é o desenho aprovado. Sem o `segno` instalado, o login continua só com endereço e código, sem erro.

No login pelo navegador, o programa sobe um servidor local em `http://localhost:11112/` (só neste aparelho, ao lado da porta 11111 do qobuz-dl-ultra) e abre a página dele: autorize no Tidal pelo botão e cole a URL final de retorno na própria página, na mesma sessão, sem recomeçar. Ele **não** promete retorno automático no cliente embutido, porque o redirect dele é o do Android, não um `localhost` registrado; porta ocupada, navegador que não abre ou timeout de 5 minutos caem para colar a URL no terminal. Enter abre o servidor, `u` só mostra o link e `v` volta ao menu; sem terminal interativo, mostra o link e pede a URL, sem abrir nada sozinho. Para usar um app registrado no painel de desenvolvedor TIDAL, configure `TIDAL_DL_CLIENT_ID_PKCE`, `TIDAL_DL_PKCE_REDIRECT_URI` e, se o app exigir, `TIDAL_DL_CLIENT_SECRET_PKCE` no ambiente local. Registre no painel exatamente a mesma URI de retorno — por exemplo, `http://localhost:11112/callback` — e, se necessário, configure `TIDAL_DL_PKCE_SCOPE` com os escopos habilitados para esse app. Com uma URI loopback registrada, o servidor local captura o retorno sozinho e valida o estado OAuth sem pedir para colar a URL. O secret fica somente no ambiente local; não o coloque no repositório nem o compartilhe. Se o callback local não funcionar no a-Shell, o fluxo ainda oferece a colagem manual.

Erros comuns: colar de volta a URL de login que o programa mostrou (o programa avisa e pergunta de novo, até 3 vezes, sem precisar recomeçar); ou, se o app do Tidal estiver instalado, ele abrir sozinho no fim do login e "engolir" o redirecionamento — nesse caso abra o link de novo em outro navegador ou em aba anônima.

O token fica em `credentials.json` (permissão 0600) ao lado do `config.ini`, ou no keyring do sistema quando existe — o mesmo modelo do qobuz-dl-ultra. `disable_keyring = true` força o arquivo (é o padrão no a-Shell, onde não há keyring) e `TIDAL_DL_DISABLE_KEYRING` vence o `config.ini`. O `logout` apaga o token de todos os lugares e, se não conseguir apagar do keyring, avisa que o login pode continuar ativo (código de saída 1) em vez de dizer que apagou. O `doctor` também enxerga o login guardado só no keyring. **Nunca compartilhe esse arquivo.**

## 💻 Uso

```sh
tidal-dl dl https://tidal.com/browse/album/123456          # álbum
tidal-dl dl https://tidal.com/browse/track/123456 -q 2     # faixa em FLAC 16-bit
tidal-dl dl https://tidal.com/browse/playlist/UUID         # playlist (+ .m3u8)
tidal-dl dl https://tidal.com/browse/mix/ID                # mix, como playlist (faixas + vídeos)
tidal-dl lyrics ~/Music                                      # completa letras locais
tidal-dl tags ~/Music --dry-run                              # simula o retag pela API (diff por campo)
tidal-dl tags --offline --tags-only --calcular-replaygain ~/Music --dry-run  # simula ReplayGain local
tidal-dl inspect ~/Music --json                              # confere qualidade e tags
tidal-dl inspect ~/Music                                     # navegador de arquivos
tidal-dl inspect ~/Music/Album/Artista\ -\ Álbum/01.\ Faixa.flac --completo  # detalhe + integridade/volume
tidal-dl inspect ~/Music/Album/Artista\ -\ Álbum/01.\ Faixa.flac --comparar  # x Tidal + simulação do tags
tidal-dl duplicates ~/Music                                  # faixas repetidas (só lista)
tidal-dl duplicates ~/Music --mover                          # sobras vão p/ _duplicatas (sem apagar)
tidal-dl --find-duplicates ~/Music                           # idem por fingerprint de áudio (Chromaprint)
tidal-dl cleanup ~/Music                                     # temporários/pastas vazias (simula)
tidal-dl organize ~/Music --dry-run                          # prévia da reorganização local
tidal-dl dl https://tidal.com/browse/artist/123 --eps      # discografia (+ EPs/singles)
tidal-dl dl https://tidal.com/browse/video/123456 --video-quality high
tidal-dl dl lista.txt                                      # várias URLs, uma por linha
tidal-dl retry                                             # repete faixas puladas/que falharam
tidal-dl retry ~/Music                                     # idem, procurando em ~/Music
tidal-dl sync-playlist https://tidal.com/browse/playlist/UUID   # pasta ⇄ playlist (alias: sp; -y não pergunta)
tidal-dl import-playlist playlist.csv                      # arquivo exportado (alias: ip; -n NOME, --auto, --dry-run)
tidal-dl import-playlist https://listenbrainz.org/playlist/UUID  # ou link público do Deezer/Tidal
tidal-dl export-playlist https://tidal.com/browse/playlist/UUID --output mix.ultra.json

tidal-dl search daft punk                # busca de álbuns; seleção na TUI (tabela/cartões, espaço marca)
tidal-dl interactive                     # abre o fluxo completo (aliases: i, fun; ou `tidal-dl search` sem termo)
tidal-dl i                                # atalho para o modo interativo
tidal-dl search -t track get lucky       # tipos: album | track | artist | playlist
tidal-dl lucky -t album -n 3 pink floyd  # baixa direto os 3 primeiros (-n: mínimo 1, teto de 100)

tidal-dl artists                         # revisa artistas seguidos (alfabética; --modo sorteio)
tidal-dl sync-db ~/Music                 # restaura no banco os IDs das faixas da pasta
tidal-dl watch ~/Music                   # observa a pasta e injeta letras em arquivos novos
tidal-dl adicionar "LINK"                # coloca na fila única e confirma com o nome (= fila adicionar)
tidal-dl fila baixar                     # esvazia a fila única (Tidal+Qobuz; o mesmo que dl @fila)
tidal-dl --perfil casa dl URL            # outra conta (config/token/bancos próprios)
tidal-dl stats                           # estatísticas do que você baixou (--artistas lista todos; --json p/ scripts)
tidal-dl completion zsh                  # script de autocompletar (bash|zsh|fish|powershell)
tidal-dl hooks exemplos                  # exemplos de hooks (PowerShell, CMD, bash/zsh, Termux)
tidal-dl update                          # confere o PyPI e atualiza (--check só confere; -y sem perguntar)
```

Qualidades (`-q`): `0` AAC 96 · `1` AAC 320 · `2` FLAC 16-bit/44,1 kHz · `3` Hi-Res legado (taxa por faixa) · `4` Hi-Res Lossless (FLAC 24-bit, taxa por faixa).

Códigos de saída (para scripts): `0` = deu certo; `1` = algo falhou (inclusive `user` sem ler o plano, `scan` com pasta que falhou, `artists` com discografia/confirmação que falhou, playlist vazia no `dl`/`sync-playlist`/`import-playlist` e cancelamento na confirmação/seleção); `2` = uso/config inválidos (ex.: `sync-favorites --limit 0`, `scan --max-depth -1`); `130` = Ctrl+C; `143` = SIGTERM (encerramento limpo, rode de novo para retomar). Um item que quebra no meio de um lote (`dl` com várias URLs, `lucky`, discografia, seleção da busca) conta como falha dele e os próximos continuam.

As flags globais `--quiet` (mostra só avisos e erros), `-v`/`--verbose`, `--no-color`, `--ui auto|compact|comfortable` (densidade; `--layout auto|cartao|compacto|tabela` é o layout do seletor, e os valores antigos de `--ui` mapeiam para ele), `--log-level` e `--proxy URL` valem antes **e depois** do subcomando (ex.: `tidal-dl dl URL --quiet`), igual ao qobuz-dl-ultra. A tela inicial, a ajuda (`--help`) e o `doctor` saem nos mesmos painéis do qobuz, na sua **cor de destaque** (`accent_color`: presets ou RGB personalizado no assistente de configuração, com preview; no `config.ini` também vale nome de cor básico em inglês ou português — ex.: `accent_color = red` ou `vermelho` — e valor inválido cai na cor padrão com aviso, sem bloquear comando nenhum). O seletor interativo tem layout compacto (tecla `c`), ordenação (tecla `o`: relevância/data/título/artista/qualidade; `a`/`y`/`Y` diretas), `n` nova pesquisa, `m` menu e `b` artista e busca em caixa com histórico (↑/↓).

Opções úteis: `-d PASTA`, `-ff` / `-tf` (formatos), `--max-workers N` (1 = sequencial com barra; >1 = paralelo), `--delay SEG` (força sequencial), `--no-progress`, `--no-db`, `--no-lyrics`, `--no-lyrics-fallback`, `--no-cover`, `--og-cover`/`--no-og-cover`, `--no-embed-art`, `--no-only-synced-lyrics`, `--no-lyrics-auto-translation`, `--no-credits`/`--with-credits`, `--musicbrainz`, `--no-sentinel`, `--remux auto|python|ffmpeg|none`, `--ffmpeg-location PASTA_OU_ARQUIVO`, `--video-directory PASTA`, `--video-quality low|medium|high`, `--so-videos` (só os vídeos, ignora as músicas), `--sem-videos` (só as músicas, ignora os vídeos), `--abrir-pasta` (abre o destino efetivo ao terminar: vídeo direto abre a pasta organizada dele (`Albums/...` ou `Artists/...`) mesmo sem `--so-videos`; álbum misto abre músicas e vídeos; `--playlist-as-albums` abre a playlist e as pastas dos álbuns; na fila/retry, flag da rodada abre todos os itens e flag guardada num item abre só as pastas dele, nativo ou delegado; retry sem falhos/fila vazia não abre raiz nenhuma; `--tag-only` na fila abre a raiz de áudio do perfil ativo junto com a pasta do delegado de outro perfil, mesmo com `--so-videos` guardada no item (tag-only só reaplica tags em música)), `--notificar` (notificação do sistema ao fim, opt-in; ou `notificar = true` no config).

Hooks e engine (mesmas flags do qobuz-dl-ultra): `--events ARQUIVO|-` (NDJSON), `--on-complete`/`--on-error`/`--on-finish COMANDO` (dados em `TIDAL_DL_*`, JSON no stdin; no iOS/a-Shell avisa e sugere webhook/ntfy), `--rescan navidrome,plex,jellyfin`, `--verify-download`, `--check-storage`/`--no-check-storage`, `--limit-rate 2M`, `--segment-workers N` (segmentos DASH e HLS de vídeo em paralelo, escrita em ordem), `--download-parts N` (BTS em partes), `--no-pipeline`, `--adaptive-workers`. Hooks disparam em dl/search/lucky/sync-playlist/import-playlist/retry/fila/sync-favorites.

Bloco comum de download (mesmas flags do qobuz-dl-ultra): letras `--no-lrc-files`, `--no-embed-lyrics`, `--only-synced-lyrics`/`--no-only-synced-lyrics`, `--provedor tidal,lrclib` (pode repetir; `qobuz` é apelido de `tidal`), `--lyrics-word-sync`, `--lyrics-auto-translation`/`--no-lyrics-auto-translation` (opt-in: Google Tradutor web não oficial, linhas da letra enviadas ao Google, só sem tradução humana; a negativa desliga na sessão mesmo com `true` no config.ini); capa `-e`/`--embed-art`/`--no-embed-art`, `--og-cover`/`--no-og-cover`, `--embedded-art-size N|org`, `--saved-art-size N|org` (`--no-cover` desliga só o `cover.jpg`); multi-disco `--multiple-disc-prefix CD`, `--multiple-disc-one-dir`, `--continuous-track-numbers`, `--multiple-disc-track-format`; seleção `--albums-only`, `--no-m3u`, `--fallback-folder-format`, `--smart-discography`, `--playlist-as-albums`; tags `--no-*-tag` (24 toggles + `--no-link-tags`), `--multi-tags`, `--musicbrainz` (opt-in, correspondência estrita); busca `-l N` (pagina de 100 em 100 até o limite, teto de 500; `default_limit` padrão 500), `-sd`, `-sq` (sem `-sq`, a busca pergunta a qualidade após a seleção), `--filter-label NOME`; `dl` `-b blacklist.txt`, `--dry-run` (lista sem gravar nada, nem hooks/webhook/ntfy; vídeo também é resolvido e ID inválido falha; com `--tag-only`, o `--dry-run` vence e nem as tags são gravadas), `--since 2020` / `--before 2021-06-30` (inclusivos), `--tag-only` (só reaplica tags no que já está no disco). Falha ao gravar tags/`.lrc` conta como falha da faixa (áudio guardado como `.incompleto` p/ retomar), nunca como download completo.

**Faixas que ficaram para trás:** quando um álbum baixa parcial (faixa indisponível na sua região/conta ou falha de rede), a pasta fica `[INCOMPLETE]` e a sentinela `.streamrip.json` dela registra o que faltou e por quê. `tidal-dl retry [PASTA]` (igual ao qobuz-dl-ultra, sem flags de download: qualidade e opções vêm do `config.ini`) procura essas pendências na pasta de downloads (ou na PASTA dada, em todas as subpastas) e repete só as faixas pendentes, na mesma pasta, sem tocar no que já baixou. Faixa que segue indisponível não conta como falha; o código de saída é `1` só se alguma faixa falhar de novo e `2` se a pasta não existir. Álbum baixado com `--no-sentinel` (ou por versão antiga) não tem pendência registrada e fica de fora.

### Modo sequencial x paralelo

* **Sequencial** (`--max-workers 1`): uma faixa por vez, com barra de progresso e os ramos da árvore ao vivo (`[01/15] Baixando: …`, `├─ Áudio transferido`, `├─ Letras: …`, `└─ Concluído: …`), igual ao qobuz-dl-ultra. Melhor para acompanhar o que está acontecendo e para conexões instáveis (cada faixa retoma de onde parou se cair).
* **Paralelo** (`--max-workers N`, N > 1; **o padrão agora é 3**, igual ao qobuz — quem tem `max_workers` no `config.ini` mantém o seu): várias faixas ao mesmo tempo, sem barras; cada faixa fecha num bloco único com `Arquivo`/`Origem`/`Letras`. Nos dois modos o índice é o mesmo da árvore e do resumo: `[01/03]` álbum de 1 disco, `[01.01]` multi-disco, `[03/12]` faixa avulsa, `[01/20]` playlist. Por baixo, um pool de workers fixos com fila limitada (backpressure, do ultra-core) alimenta os downloads e os retroativos `tags`/`lyrics`: lote grande não cria uma tarefa por faixa de uma vez.
* `--delay` sempre força o modo sequencial ("Safety Delay"), mesmo com `--max-workers` alto.
* **Desempenho do paralelo:** letra e gênero são buscados junto com o download (prefetch, consumidos no pós-processamento), capa resolve antes da largada do áudio (Apple com prazo de 30 s p/ busca + transferência, igual nos três programas, depois capa do Tidal avisada pela origem; informação primeiro; gênero/numeração em paralelo), os caches de álbum/capa/faixas têm lock por chave (playlist com faixas do mesmo álbum busca uma vez só), a escrita acumula 1 MiB e grava fora do event loop, os segmentos DASH/HLS baixam em janela paralela com escritora separada, escrita em ordem e orçamento de bytes, o gate `--adaptive-workers` com pipeline começa proporcional ao teto e as conexões do httpx escalam com `max_workers` (até 32/16). Executores dedicados separam escrita, pós-processamento e scan; a capa é buscada por tipo (álbum 1x para todas as faixas, playlist agrupada por álbum, faixa avulsa só a dela) com HEADs em paralelo e streaming com teto de 16 MiB, e álbum/faixa/playlist já no disco não buscam capa nem gênero. Vídeo e buscas auxiliares (letra/gênero/MusicBrainz) contam no mesmo orçamento, o próximo álbum do lote tem os metadados pré-buscados durante o atual e histórico/progresso/report gravam em lote. Nos outros modos, a leitura é em sessão única (um parse por arquivo em tags/lyrics/inspect/duplicates/relatório/sync-db), o progresso retroativo é append-only com resume após crash, fila/links/SQLite gravam em lote, a biblioteca é inventariada num walk só (review/cleanup/doctor) e o watch é incremental, processando só os arquivos alterados. Medição offline reproduzível em `tools/benchmark_desempenho.py` (latência simulada: HLS 60 segmentos × 50 ms, série 3,05 s → janela 6 em 0,51 s; capa Apple 39,0 MiB → 2,0 MiB transferidos; histórico de 200 faixas 0,071 s → 0,002 s — teto do desenho, em rede real mandam banda/CDN e o aparelho).
* `--progress-json` emite o progresso em JSON (uma linha por evento), para scripts.

Cabeçalho (`ÁLBUM`/`FAIXA`/`PLAYLIST`/`MIX`/`LOTE`) e resumo (`RESUMO DO ÁLBUM` etc.) saem em caixa na cor de destaque (até 72 colunas, `terminal - 1` no estreito), mostrando baixadas, já existentes, falhas, itens resumidos (primeiros 5 + "… e mais N"; falhas e puladas sempre todas) e qualidade/diagnóstico em seções próprias, com rótulos na cor de destaque e decimais com vírgula. O cabeçalho é o completo do qobuz-dl-ultra: álbum com Tipo/Gravadora/Duração/Destino/discos, faixa com posição/Duração/Gravadora/ISRC/Destino, playlist com Duração/Destino e lote com Modo/Destino (linha sem dado da API some da caixa; gênero não entra porque o modelo não o captura).

### Variáveis de formatação

Na **pasta**, `{album_artist}` e `{artist}` mostram só o **1º artista principal** (ex.: `Album/Artista A - Disco (2026) [FLAC 24／96]/`, mesmo num disco de Artista A com Artista B); compilação continua `Various Artists` e nome com vírgula (Tyler, The Creator) fica intacto. Tags, créditos, relatório e nome do arquivo continuam com todos os artistas. Pasta que já existe não renomeia sozinha: `tidal-dl organize --dry-run` mostra antes o que mudaria.

Pasta (`folder_format`): `{release_type}` `{album_artist}` `{album_title}` `{album_title_base}` `{year}` `{quality_tag}` `{format}` `{bit_depth}` `{sampling_rate}` `{album_id}` `{album_url}` `{quality}` `{label}` `{upc}` `{track_count}` …
Faixa (`track_format`): `{track_number}` `{disc_number}` `{track_title}` `{track_title_base}` `{track_artist}` `{album_artist}` `{album_title}` `{explicit}` `{track_id}` `{isrc}` `{year}` `{bit_depth}` `{sampling_rate}` … (na faixa, `{format}`/`{quality_tag}`/`{quality}`/`{bit_depth}`/`{sampling_rate}` são a qualidade real entregue daquela faixa: o arquivo é renomeado após o download quando o template usa algum deles; AAC não ganha bits/taxa e desconhecida sai vazia, sem órfão)
Playlist (`playlist_folder`): `{playlist_title}` `{playlist_id}` `{creator}`

Padrões (os mesmos do qobuz-dl-ultra): pasta `{release_type}/{album_artist} - {album_title} ({year}) [{quality_tag}]` (ex.: `[FLAC 24／96]`, `[FLAC 16／44.1]`, `[AAC 320]`, `[ATMOS]`; álbum misto sai explícito, ex.: `[FLAC 24／96 · 16／44.1]`), faixa `{track_number}. {track_title_base} ({version}) {explicit}` (a versão entra logo após o título em todo filename diferenciando -- `Song (Live)` x `Song (Remix)` -- mesmo com template customizado sem `{version}`, sem duplicar quando ele já a traz; explícito como `🅴` final) e playlist `Playlist/{playlist_title}` com faixas `artista - título` (explícita com exatamente um `🅴` como último token, limpa sem marcador — vale também p/ álbum/faixa/multi-disco/vídeo, template salvo sem `{explicit}` e template customizado com sufixo depois de `{explicit}`; título da API já com `🅴`/`[E]` não duplica e `[E]` nunca sai (só legado de entrada: vira `🅴` no fim ou sai se limpa), inclusive na busca, no booklet/tracklist, no terminal e no Atalho), sem índice. Multi-disco numa pasta só (`multiple_disc_one_dir`) usa `{disc_number}.{track_number} - {track_title_base} ({version}) {explicit}`; sem ele, subpasta `CD 01` + nome normal. Quem já tem `folder_format`/`track_format`/`playlist_folder` no `config.ini` continua com o formato dele — só o padrão de quem não configurou mudou. Caracteres ilegais no Windows viram fullwidth (`AC／DC`), nomes reservados (`CON`…) ganham `_` e nomes longos são truncados no meio, igual ao qobuz. A pasta nasce provisória só com o formato (`[FLAC]`) e é **corrigida no fim do download** pela qualidade real entregue (completo, parcial, faixa avulsa, `retry` e `--playlist-as-albums`; playlist normal continua sem qualidade na pasta): `{quality_tag}` é o agregado real, `{bit_depth}`/`{sampling_rate}` da pasta só valem quando o álbum é uniforme (misto sai vazio, sem espaço órfão) e `{quality}` é o tier real entregue (`MIXED` quando misto), nunca o configurado. Renomear nunca sobrescreve uma pasta de destino existente — nesse caso a pasta atual é mantida e um aviso é mostrado. A barra de `[FLAC 24/96]` vira fullwidth (`／`) no disco para não criar subpasta, igual a `AC／DC`. O `{release_type}` segue a mesma heurística nos dois programas (palavras-chave e contagem de faixas valem mais que o tipo da API: ≤3 Single, 4–7 EP, >7 Album).

Flags menos óbvias que também valem: `--version` (versão e sai), `--yes`/`-y` (confirma sem perguntar onde o comando pede confirmação), `--directory PASTA`, `--folder-format`/`--track-format` (formatos de pasta/faixa desta execução), `--profile NOME` (apelido de `--perfil`), `--api-v2-download` (download experimental pela API v2, ver [`docs/TIDAL_API_V2.md`](docs/TIDAL_API_V2.md)), `--only-synced-lyrics`/`--no-only-synced-lyrics`, `--lyrics-provider NOME`, `--skip-quality`, `--blacklist`, `--fuzzy-threshold`, `--interactive-layout`, `--suggest-names`, `--sort-date`, `--replaygain-tolerante` e a família `--no-*-tag` (ex.: `--no-genre-tag`, `--no-isrc-tag`, `--no-replaygain-tag`) para não gravar tags específicas. A lista completa e atual é sempre `tidal-dl <comando> --help`.

## 🗂️ Catálogo local, scan e sync

O `library.db` (ao lado do `config.ini`) responde: *"o que eu tenho na conta vs. o que eu tenho no disco?"*.

```sh
tidal-dl sync-favorites                    # diff (novos/removidos) e atualiza o catálogo
tidal-dl sync-favorites --download-new     # baixa o que foi favoritado desde a última vez
tidal-dl sync-favorites --download-missing --limit 20 -y
tidal-dl sync-favorites --download-new --every 60    # modo contínuo (NAS)

tidal-dl scan "/musica"                    # casa pastas do disco com o catálogo (offline)
tidal-dl scan --dry-run --json rel.json

tidal-dl library                           # status (--json em status/missing/list/history/reconcile/review)
tidal-dl library missing                   # favoritos ainda não baixados
tidal-dl library history                   # últimas sincronizações
tidal-dl library review [DIR]              # revisão local de tags, capas, letras e limpeza
tidal-dl library review [DIR] --json       # relatório completo em JSON
tidal-dl library review [DIR] --report     # HTML/CSV; não sobrescreve arquivo existente
tidal-dl library review [DIR] --duplicates --catalog # análises opcionais, sem API nem alterações
tidal-dl library reconcile [DIR] [--fix]   # sentinelas do disco ⇄ catálogo
tidal-dl library reset-stuck               # destrava álbuns presos após CTRL+C
tidal-dl library unmark <ID>

tidal-dl doctor [--fix] [--json] [--completo]  # diagnóstico (sem segredos; item Lixeira do iOS)
```

**Biblioteca grande:** rode `sync-favorites` (sem download), depois `scan`, e só então `--download-missing`.

O `scan` decide por: tag `TIDALALBUMID` → UPC → nome exato → fuzzy. Só marca sozinho quando o match é único e a contagem de faixas bate; dúvida vai para revisão manual. Pastas `[INCOMPLETE]` nunca viram "completas". Multi-disco conta como um álbum. Sentinelas do qobuz numa biblioteca mista entram no mesmo catálogo pelo `library reconcile`.

```sh
tidal-dl duplicates [PASTA] [--por-isrc] [--mover|--desfazer|--historico|--versoes] [--json]
tidal-dl cleanup [PASTA] [--apagar] [--force] [--idade HORAS]  # simula por padrão
tidal-dl organize [PASTA] [--dry-run] [--show-files] [--include-playlists] [--undo|--undo-list]
tidal-dl inspect [ARQUIVO_OU_PASTA] [--resumo] [--auditar] [--json] [--completo] [--sem-espectro] [--comparar] [--abrir DESTINO] [--limit N]
```

**Importar playlist por link: `import-playlist`.** Além de arquivos (TXT, CSV, JSON), aceita o link de uma playlist **pública** do ListenBrainz (`listenbrainz.org/playlist/...`) ou do Deezer, e link de playlist do próprio Tidal (lido pela API, sem matching). Arquivos JSON do ListenBrainz (playlist JSPF ou histórico de escutas) também funcionam. Spotify, Apple Music, YouTube e Qobuz não abrem por link sem login: exporte para CSV/JSON (Exportify, Soundiiz, TuneMyMusic) e importe o arquivo. O matching aceita sozinho a partir de 75% de similaridade e pergunta nas duvidosas (60–75%); `--auto` aceita as duvidosas sem perguntar. Use `--dry-run` para ver quantas faixas encontraram correspondência antes de gravar arquivos; a prévia não baixa áudio nem cria `.m3u8`. Diferente do qobuz-dl-ultra, não há opção de criar a playlist na conta: o cliente da API do Tidal usado pelo programa só lê playlists e favoritos, sem endpoint verificado de escrita — o destino é a pasta local `Playlist/<nome>` com `.m3u8`.

**Exportar playlist TIDAL: `export-playlist`.** Salva título, artista, álbum e ISRC em um manifesto JSON `ultra-playlist` (sem áudio ou credenciais), preservando a ordem das faixas. O mesmo arquivo pode ser importado pelo qobuz-dl-ultra ou pelo tidal-dl-ultra. O comando não substitui arquivos existentes, a menos que você passe `--force`.

**Sincronizar playlist: `sync-playlist URL`.** Compara a playlist do Tidal com a pasta local (a mesma do `dl` de playlist): valida o destino efetivo antes de escanear, baixa o que falta, move o que saiu para `_removidas/` dentro da pasta (nada é apagado; `-y` pula a confirmação) e reescreve o `.m3u8` na ordem da playlist. Se o destino configurado estiver indisponível, o scan e as ações usam o fallback local anunciado; se nem ele for gravável, a sincronização termina sem escanear nem remover arquivos. Arquivo sem tag `TIDALTRACKID` é reconhecido por ISRC ou título+artista e nunca é removido; remoção só acontece depois que todos os downloads novos dão certo.

`duplicates` nunca apaga: `--mover` leva as sobras para `PASTA/_duplicatas` (com diário para `--desfazer`). `organize` reaplica os formatos às tags locais sem rede, sem sobrescrever destinos e com journal de undo ao lado do `config.ini` (sem pasta explícita, também arruma a raiz de vídeos do config: vídeo Tidal conhecido solto vai p/ `Albums/` com álbum na tag ou `Artists/` sem, com sidecar junto, `--dry-run`/undo próprios; desconhecido, `canvas.mp4`, MP4 de áudio indexado, vídeo já em `Albums/`/`Artists/` e vídeo de playlist ficam; o registro no banco acompanha o arquivo movido e o undo restaura os dois): relacionados da faixa (mesmo nome — `.lrc`, `.txt`, `.missing.txt`, `.cue`, `.log`, `.nfo` e capa da faixa, sem importar a caixa) acompanham renomeados junto; relacionados conhecidos do álbum (capa, `canvas.mp4`, sentinela, report, booklet, tracklist, playlist) só acompanham quando a pasta inteira do álbum muda, preservando subpastas; desconhecido e lixo de sistema (`.DS_Store`, `Thumbs.db`, `.part`) ficam no lugar, com aviso, mantendo a pasta. Faixa que é link simbólico nunca é movida (fica, com aviso, e a capa do álbum fica com ela) e link apontando para faixa que seria movida bloqueia o álbum para não quebrar o link (confirmado pela mesma entrada: entradas hardlink distintas que só diferem na caixa em volume sensível não bloqueiam, pois o atalho aponta para a entrada que fica; destino ocupado por entrada distinta de caixa diferente (duas letras) bloqueia só o álbum, sem abortar os outros); `Scans`/`Artwork` com faixas próprias é outro álbum e a capa dele não acompanha o externo; ativo na subpasta do disco segue as faixas para a pasta de disco canônica; entre volumes a cópia só publica o nome final integral, sem deixar arquivo truncado. Pasta esvaziada pela execução (e pais vazios até, sem incluir, a raiz) é removida; `--dry-run` lista as que sumiriam e as mantidas com o motivo, o resumo separa acompanhantes da faixa e do álbum, e o `--undo` recria as pastas de origem e limpa as de destino que ficaram vazias.

A flag legada da raiz `--find-duplicates [PASTA]` (igual à do qobuz-dl-ultra; sem pasta, usa a do `config.ini`) só lista os grupos de faixas repetidas, agrupando pelo fingerprint de áudio Chromaprint/AcoustID — a mesma gravação mesmo com tags ou formato diferentes. Precisa do extra opcional `duplicates` (`pip install "tidal-dl-ultra[duplicates]"`, pyacoustid) **e** do programa `fpcalc` do Chromaprint, que o pip não instala (`apt install libchromaprint-tools` ou `brew install chromaprint`). Sem um dos dois — no a-Shell é o normal, nada compilado é obrigatório — a flag avisa o que falta e degrada para o híbrido do `duplicates` (MD5 do áudio FLAC, ID/ISRC, metadados), sem abortar. Sai 0 em qualquer resultado da varredura, como no qobuz.

```sh
tidal-dl artists [--modo alfabetica|sorteio] [--sem-sincronizar] [--json]
tidal-dl artists --sincronizar-checklist [ARQUIVO] [--espelhar] [--atualizar-seguidos]
tidal-dl sync-db [PASTA]     # = --sync-db [PASTA]
tidal-dl watch [PASTA]       # = --watch [PASTA] e lyrics --watch
```

`artists` (alias `artist-review`) sincroniza os artistas favoritados e as discografias (álbuns + EPs/singles) no `library.db` e mostra quem tem lançamento novo pendente: `m 1,3` marca como conferido, `o N` abre o perfil, `q` sai; `--modo sorteio` sorteia um (pendentes primeiro). `--json` emite `id`/`nome`/`URL` sem interface. A checklist do Apple Notas (`- [x] Nome - [TIDAL_ID:123] - URL`, padrão `tracklist-artists.txt` ao lado do `config.ini`) espelha os estados no banco e devolve em JSON as linhas dos seguidos que faltam na Nota; `--espelhar` faz a Nota mandar (reabre desmarcados) e `--atualizar-seguidos` atualiza a lista pela API antes. Sem login: `--sem-sincronizar` e a checklist sem `--atualizar-seguidos`. Diferente do qobuz-dl-ultra, confirmar **não cria playlist de controle** na conta (o cliente do Tidal não tem endpoint de criar playlist) e a lista é o prompt de texto, sem a tela com checkbox.

`sync-db` varre FLAC/MP3/M4A, lê `TIDALTRACKID`/`TIDALALBUMID` das tags e restaura os registros no banco de downloads (qualidade inferida do arquivo: um FLAC 16-bit restaurado não bloqueia o upgrade para 24-bit). Sem tag de ID, busca por ISRC na API conferindo o ISRC do resultado; sem login, restaura só pelas tags.

`watch` fica observando a pasta (polling com a biblioteca padrão, nenhuma dependência nova — funciona no a-Shell) e, após 15 s sem arquivo novo, injeta letras nas subpastas onde apareceu áudio novo, igual ao `lyrics`. Ctrl+C para.
## 🔔 Hooks pós-download (webhook, ntfy, Plex/Jellyfin)

Opcionais e desligados por padrão, nos comandos que baixam (`dl`, `lucky`, `search`/`interactive`, `sync-favorites`) — mesmas chaves, eventos e payloads do qobuz-dl-ultra:

```sh
# Notificação no celular ao fim (ntfy.sh ou o seu servidor)
tidal-dl dl URL --ntfy meu-topico-dificil-de-adivinhar

# Pedir ao Plex/Jellyfin que reescaneie (só se baixou faixa nova)
tidal-dl dl URL --rescan plex,jellyfin

# Webhook: POST em JSON por lançamento concluído e no fim da sessão
tidal-dl dl URL --webhook https://meu.servidor/hook
```

As mesmas opções existem no `config.ini` (`webhook_url`, `webhook_secret`, `webhook_events`, `ntfy`, `ntfy_token`, `ntfy_events`, `rescan`, `plex_url`, `plex_token`, `plex_section`, `jellyfin_url`, `jellyfin_api_key`, `hook_http_timeout`) e como variáveis `TIDAL_DL_<CHAVE>`; precedência: flag > ambiente > `config.ini`. Os segredos (`webhook_url`, `webhook_secret`, `ntfy`, `ntfy_token`, `plex_token`, `jellyfin_api_key`) ficam fora da tabela de padrões: não aparecem no `config show` e o `config get` os devolve como `<redacted>`. Hook que falha vira aviso e nunca derruba nem trava o download; com Ctrl+C não há rede. No a-Shell funciona (só HTTP, sem processo novo).

Formato dos eventos, assinatura do webhook, segurança e limites: [`docs/EVENTOS_E_HOOKS.md`](docs/EVENTOS_E_HOOKS.md).

## ⚙️ Configuração

`tidal-dl config` sem ação mostra a configuração (igual ao qobuz; alias `cfg`; `-sc`/`--show-config` é o atalho global do `config show`); o assistente é `config reset` (ou `-r`). `config preferencias` abre um menu guiado para as opções mais comuns; reúne as alterações e só grava depois de confirmação. Opções avançadas e formatos personalizados continuam disponíveis em `config set`. Comandos de configuração:

```sh
tidal-dl config                   # mostra tudo, em painel (= config show; alias: cfg)
tidal-dl config path              # caminho do config.ini
tidal-dl config get quality       # lê uma chave (só o valor)
tidal-dl config set quality 2     # grava validando e mostra o painel OPÇÃO ALTERADA (cria o arquivo se preciso)
tidal-dl config completar         # acrescenta as chaves que faltam com o padrão
tidal-dl config preferencias      # edita escolhas comuns em um menu guiado
tidal-dl config reset             # assistente de novo (atalho global: -r)
tidal-dl config perfis            # perfis de conta e o que está em uso (--json)
tidal-dl config backup            # config.ini.backup.ini sem segredos (nunca sobrescreve)
tidal-dl config exportar          # imprime o config sem segredos, p/ compartilhar
```

O arquivo é o `config.ini` (seção `[tidal]`), em:

| Ambiente | Pasta |
|---|---|
| a-Shell | `$TIDAL_DL_IOS_HOME/tidal-dl/` (ou `~/Documents/tidal-dl/`) |
| macOS | `~/Library/Application Support/tidal-dl/` |
| Linux | `$XDG_CONFIG_HOME/tidal-dl/` ou `~/.config/tidal-dl/` |
| Termux | `~/.config/tidal-dl/` (downloads padrão em `~/storage/shared/Download/TidalDownloads` com `termux-setup-storage`) |
| Windows | `%APPDATA%\tidal-dl\` |
| Qualquer | `$CONFIG_DIR/tidal-dl/` (tem prioridade) |

Chaves principais (mesmos nomes/polaridades/padrões do qobuz-dl-ultra): `directory`, `video_directory`, `quality`, `video_quality`, `allow_quality_fallback`, `folder_format`, `track_format`, `embed_art`, `save_cover_file`, `embedded_art_size`/`saved_art_size` (`org` = maior capa), `lyrics`, `lyrics_fallback`, `lyrics_providers`, `lyrics_word_sync`, `lyrics_translation_lang` (padrão `pt-BR` quando ausente na master não lançada; explícita preservada, vazio = sem tradução; hierarquia alvo humana > alvo automática opt-in > EN humana > monolíngue, com cascata reserva EN fora do alvo), `lyrics_auto_translation` (padrão `false`; opt-in do Google Tradutor web não oficial, linhas enviadas ao Google, só sem tradução humana), `lyrics_format` (`lrc` padrão), `lyrics_location` (`embutida` padrão), `lyrics_translation_layout` (`juntas` padrão; `separadas` opt-in, player comum não lê `LYRICS-<LANG>`), `lyrics_separate_translation` (compat: true = separadas; layout vence), `lyrics_ttml` (legado, migra p/ ambos/ambos), `save_lrc`/`embed_lyrics` (legados derivados), `max_workers` (padrão 3), `progress_bar`, `progress_json`, `interactive_layout`, `interactive_sort_date`, `default_limit`, `multiple_disc_prefix`, `multiple_disc_one_dir`, `multiple_disc_track_format`, `continuous_track_numbers`, `only_synced_lyrics` (sempre `true`; `false` antigo normalizado p/ `true`), `animated_cover` (padrão `false`; capa animada `canvas.mp4` uma vez por álbum), `og_cover` (padrão ligado: capa Apple HQ; sem correspondência na Apple, a capa do Tidal respeita `embedded_art_size`/`saved_art_size`), `no_credits`, `musicbrainz`, `no_m3u`, `albums_only`, `smart_discography`, `playlist_as_albums`, `fallback_folder_format`, `embed_lyrics`, `multi_value_tags`, `artists_with_comma` (nomes com vírgula separados por `;`), `interactive_skip_quality`, `filter_label`, `blacklist`, `since_date`, `before_date`, toggles `no_*_tag`/`no_link_tags`, `verify_after_download`, `check_storage`, `limit_rate`, `segment_workers`, `download_parts`, `adaptive_workers`, `events_file`, `on_complete`, `on_error`, `on_finish`, `hook_timeout`, `subsonic_url`, `subsonic_user`, `accent_color` (`R;G;B` ou nome de cor básico EN/pt-BR, ex.: `red`/`vermelho`; inválido usa a cor padrão com aviso), `proxy` (precedência: `--proxy` > `TIDAL_DL_PROXY` > `config.ini` > `HTTPS_PROXY` > `ALL_PROXY`; vale p/ download, letras, hooks, fila e `update`), `retries`, `remux`, `ffmpeg_location` (pasta/arquivo do ffmpeg; vazio = `PATH`/`$APPDIR/bin`), `no_database`, `write_sentinel`, `disable_keyring`, `notificar` (notificação opt-in ao fim do download), `trash_auto_clean` (padrão `true` na master não lançada; limpeza automática da lixeira do a-Shell/iOS, só no iOS), `trash_retention_days` (padrão `7`, 0–365), `trash_max_size_mb` (padrão `1024`; `0` = sem teto). Chaves antigas (`default_quality`, `no_fallback`, `fetch_lyrics`, `no_lrc_files`, `cover_size`, `default_folder`…) continuam lidas e migram para os nomes novos; a chave nova manda quando as duas existem. Argumento na linha de comando > `config.ini` > padrão.


**Variáveis de ambiente.** Os dois programas ultra leem os mesmos sufixos, trocando só o prefixo (`TIDAL_DL_*` aqui, `QOBUZ_DL_*` no qobuz-dl-ultra):

| Sufixo | Para quê |
|---|---|
| `_PROFILE` | perfil de conta (o mesmo que `--perfil NOME`) |
| `_IOS_HOME` | pasta base no a-Shell/iOS |
| `_PROXY` | proxy (a flag `--proxy` vence; a variável vence o `config.ini`) |
| `_DISABLE_KEYRING` | `1` = token em `credentials.json` 0600; `0` = keyring (vence o `config.ini`) |
| `_BOX` / `_BOX_WIDTH` | desenho/largura das caixas do terminal |
| `_FILA_DIR` / `_FILA_REDE` | pasta da fila única compartilhada (ou `ULTRA_DL_FILA_DIR`, para os três) / `0` desliga a consulta do nome do link |
| `_STARTUP_TIMING` | `1` registra tempos de inicialização no log |
| `_MXM_TRADUCAO` / `_MXM_ISRC` | `off` desliga tradução/ISRC do Musixmatch nas letras |
| `_DIARIO_ERROS` | diário de erros que aprende (`diario_erros.json` na pasta de config, capa/letras/downloads; master não lançada): `off` desliga, `/caminho.json` troca o local; `ULTRA_DIARIO_ERROS` vale p/ todos |
| `_<CHAVE>` de hooks | ex.: `TIDAL_DL_WEBHOOK_URL`, `TIDAL_DL_NTFY_TOKEN` (flag > ambiente > `config.ini`) |

Sem prefixo, valem nos dois: `CONFIG_DIR` (pasta de configuração) e `HTTPS_PROXY`/`ALL_PROXY`. Só daqui (a plataforma impõe): `TIDAL_DL_CLIENT_ID`/`TIDAL_DL_CLIENT_SECRET` e os `_PKCE` (credenciais de cliente OAuth). Só do qobuz, sem equivalente aqui: app_id/bundle do Web Player, atalho `icloud:`, cache de metadados e checagem de update em segundo plano (aqui o `update` é manual). Modo `--atalho`, capa Apple, limite de banda (`--limit-rate`) e hooks `--on-*`/`--events` existem nos dois. O núcleo compartilhado também lê `QOBUZ_DL_SQLITE_WAL` e `ULTRA_CORE_MXM_*` nos dois programas.

## Atalho do iOS, fila e perfis

### 📲 Baixar por um Atalho do iOS (a-Shell "Execute Long Command")

Com `--atalho`, o download roda no **Execute Long Command** do a-Shell e avisa cada etapa no banner do iOS (barra de progresso e Dynamic Island), com resumo em texto puro no fim para a notificação — só ele volta como resultado (sem barra, log, caixa, ANSI ou JSON), sempre com `Artista — Título` de cada item (inclusive faixa avulsa direta e já existia; nome longo não perde o título atrás do artista). O iOS só roda um Long Command por vez, mas um Atalho rápido (**Execute Command**) pode gravar links na **fila única compartilhada** (`udl`, Qobuz e Tidal enxergam os mesmos itens; qualquer porta aceita link dos dois serviços) que o download em andamento lê sozinho, delegando os do outro programa ao dono. Passo a passo, fila única e solução de problemas: [`docs/IOS_ATALHO.md`](docs/IOS_ATALHO.md).

```sh
# No Atalho, em "Execute Long Command" (todos os links num comando só):
tidal-dl dl --atalho "LINK1" "LINK2" "LINK3"

# Atalho rápido "Adicionar à fila" (Execute Command): o link vem do Compartilhar
python3 -m tidal_dl.fila adicionar "LINK"

# Execute Long Command: baixa os links dados e depois esvazia a fila, um por vez
tidal-dl dl --atalho @fila          # ou: dl --atalho LINK1 @fila

# Teste sem baixar nada (álbum, playlist e 2 faixas, com 1 falha):
python3 -m tidal_dl.atalho
```

**Baixar a fila direto no a-Shell (sem o Long Command):** o Atalho só adiciona e você baixa quando quiser, com `tidal-dl fila baixar` (o mesmo que `tidal-dl dl @fila`, com a saída normal do terminal). No terminal, `tidal-dl adicionar "LINK"` (ou `python3 -m tidal_dl adicionar "LINK"`, apelido `add`) faz exatamente o mesmo que `tidal-dl fila adicionar "LINK"`: mesma fila única, confirmação em texto puro com o nome, `--perfil NOME` gravado no item, flags de download depois do link guardadas p/ o dono baixar com elas e `--simular` mostrando o que entraria sem gravar nem consultar o nome. `tidal-dl fila` lista o que espera, baixa e falhou; `fila nome LINK` mostra `[ TIDAL · ÁLBUM ] Artista — Título` (texto puro, prazo curto e nome gravado no `nomes.json` compartilhado; sem login/rede, tipo+id e `Sem o nome: <motivo curto>`); `fila repetir` devolve os que falharam e `fila limpar [tudo|pendentes|falhos]` apaga links. Se algum link não baixar (ou baixar parcial, ex.: 12/13 faixas), ele fica guardado como falho e **`tidal-dl retry`** (ou `tidal-dl fila retry`, `python3 -m tidal_dl.fila retry`; no Atalho, `tidal-dl retry --atalho`) baixa de novo só o que faltou — as prontas são puladas, pendentes não são tocados, `retry N` tenta só o N-ésimo falho e `retry --simular` só lista; sem falha, responde `Nenhuma falha para repetir.`. `retry PASTA` continua repetindo as pendências dos álbuns já baixados (sentinela), como antes.


### 🌐 Várias contas: `--perfil NOME`

Cada perfil tem `config.ini`, token (`credentials.json` 0600, ou um item separado do chaveiro: `tidal-dl-ultra:NOME`) e bancos (`tidal_dl.db`, `library.db`) próprios; a fila é única e compartilhada, com o perfil gravado no item. Sem a opção, tudo continua onde sempre esteve (perfil padrão). Na primeira vez que um perfil novo é usado num comando que baixa, o assistente de configuração roda só para ele; depois é só `tidal-dl --perfil NOME login`.

```sh
tidal-dl --perfil trabalho dl "<URL_DO_TIDAL>"   # usa (ou cria) o perfil "trabalho"
tidal-dl config perfis                           # lista os perfis e mostra o que está em uso
export TIDAL_DL_PROFILE=trabalho                 # vale para toda a sessão do terminal
```

Os perfis ficam em `perfis/NOME/`, dentro da pasta de configuração. O nome aceita letras, números, `.`, `_` e `-` (até 32); `padrao`/`default` significam o perfil padrão, e nome inválido encerra com mensagem (nunca cai no padrão em silêncio). A pasta de músicas (`directory`) é escolhida no `config.ini` de cada perfil — perfis podem apontar para a mesma biblioteca ou para pastas diferentes. A fila é única p/ todos os perfis: com `--perfil NOME` ao adicionar, o perfil fica gravado no item e a delegação usa esse perfil no programa dono (`tidal-dl --perfil casa adicionar "LINK"`; no módulo leve, `python3 -m tidal_dl.fila --perfil casa adicionar "LINK"`).

## 🌍 Windows, macOS, Linux, iOS e Termux

Pastas nativas por sistema, terminal UTF-8/VT no Windows, completion
PowerShell, orçamento de caminho (componente 255 bytes, total 260 no
Windows) e colisão caixa/NFC-NFD com sufixo, destino Termux no
Download compartilhado e `doctor --completo`: ver
[`docs/CROSS-PLATFORM.md`](docs/CROSS-PLATFORM.md). O CI
Windows/macOS (`windows-latest` + `macos-latest`, Python 3.10/3.13)
está ativo em `.github/workflows/tests-crossplatform.yml` desde
2026-12-21; o modelo para futuras atualizações mora em
[`docs/ci-colavel/`](docs/ci-colavel/README.md), idêntico byte a byte
ao ativo (cabeçalho incluído; teste de sincronia reprova divergência).
O artefato JUnit do cross-platform sobe só na falha, com retenção de
7 dias.

## 🔧 Solução de problemas

* **"Você não está logado"** → `tidal-dl login`.
* **Só baixa AAC** → você entrou com `--qr`/`--device`; refaça com `tidal-dl login --navegador`. Confira também `tidal-dl user` (plano e qualidade máxima).
* **"Apenas prévia (PREVIEW)"** → assinatura inativa ou sem direito ao conteúdo.
* **Álbum ficou `[INCOMPLETE]`** → rode o mesmo comando de novo; só o que falhou é baixado.
* **Erro de remux** → o erro traz o motivo do remux Python e do ffmpeg (ausente, feature que falta na build, stderr resumido); confira com `tidal-dl doctor` e aponte `--ffmpeg-location`/`ffmpeg_location` se o binário estiver fora do `PATH`. `--remux none` guarda o `.mp4` bruto.
* **Faixas sem tags** → falta `mutagen` (`pip install mutagen`).
* **Qualquer dúvida de ambiente** → `tidal-dl doctor`.

## 🧪 Desenvolvimento

```sh
pip install -e ".[dev,video,keyring]" mypy types-colorama types-tqdm "vulture>=2.11,<3" "ruff>=0.17.8"
pytest -q -p no:randomly
pytest --cov=tidal_dl  # piso de cobertura do pyproject.toml: fail_under 80
ruff check .
ruff format --check .  # portão do CI (ruff.yml único; corrigir manual valida e confere o SHA novo)
mypy tidal_dl
vulture
```

Para acelerar atualizações, as skills do projeto ficam em [`skills/`](skills/README.md): o específico deste programa aqui e as regras compartilhadas dos programas ultra no ultra-core.

Hooks locais opcionais em `.pre-commit-config.yaml` (paridade com o
qobuz-dl-ultra): `ruff-check --fix` + `ruff-format`, na rev `v0.17.8`
do `ruff-pre-commit` — mesma versão do piso `ruff>=0.17.8` acima e do
extra `dev-full` do `pyproject.toml`; ao subir a rev, suba o piso
junto. O CI (`ruff.yml`) instala o Ruff mais recente, sem pin.

Python suportado: 3.10–3.15 (CI Linux 3.10–3.15; Windows 3.10/3.13 em PR/push; macOS 3.10/3.13 só semanal/manual; canários semanais/manuais 3.15t/3.16-dev). Os 12 workflows ativos moram em `.github/workflows/` e os modelos idênticos byte a byte em [`docs/ci-colavel/`](docs/ci-colavel/README.md) (teste de sincronia reprova divergência). Cobertura: upload só na perna Linux + Python 3.12 do `tests.yml`, com `fail_ci_if_error: false` no Codecov; o piso que reprova é o `fail_under = 80` do `pyproject.toml` quando a suíte roda com `--cov`. A fonte das páginas da wiki que vivem neste repositório fica em `docs/wiki/`; a publicação segue o workflow `publicar-wiki.yml`.

Os testes usam um Tidal falso (`tests/unit/fakes.py`, `scenario.py`): nunca tocam a rede. A camada HTTP (`tidal_dl/rede/net.py`) é injetável, por isso a lógica é testável sem `httpx`.

A camada experimental e somente de leitura da API v2, seus testes e o smoke test com uma conta estão descritos em [`docs/TIDAL_API_V2.md`](docs/TIDAL_API_V2.md).

**Canário da API** (igual ao do qobuz-dl-ultra): `tools/canary_check.py` confere o contrato de autenticação (`device_authorization` + URL PKCE) sem conta, e `tools/canary_check_busca.py` confere sessão + busca + metadata + playback com uma sessão real via variáveis de ambiente (`TIDAL_ACCESS_TOKEN`/`TIDAL_REFRESH_TOKEN` + `TIDAL_USER_ID`), sem baixar nada e sem imprimir token. O workflow agendado `.github/workflows/canary.yaml` roda todo dia só a camada sem conta e avisa por e-mail se algo mudar na API, sem pedir `user_id`, token nem secret de sessão; a camada com sessão é opcional, fora do caminho padrão, e pula sem falhar quando não há sessão definida.

## ⚠️ Aviso legal

Este projeto é independente e **não é afiliado ao Tidal**. Use apenas com a sua própria assinatura, para uso pessoal, e respeite os Termos de Serviço e as leis de direitos autorais do seu país. Você é responsável pelo uso que fizer. As credenciais de cliente OAuth embutidas são as usadas pela comunidade de ferramentas Tidal e podem ser substituídas por variáveis de ambiente (`TIDAL_DL_CLIENT_ID`, `TIDAL_DL_CLIENT_SECRET`, `TIDAL_DL_CLIENT_ID_PKCE`, `TIDAL_DL_CLIENT_SECRET_PKCE`, `TIDAL_DL_PKCE_REDIRECT_URI`, `TIDAL_DL_PKCE_SCOPE`).

O download de vídeo foi implementado e testado com manifestos HLS sintéticos (inclusive com segmentos criptografados), mas nunca contra o CDN real do Tidal -- avise se algo não bater. A criptografia AES-128 que ele eventualmente decripta é o mecanismo padrão do próprio formato HLS (a chave vem no manifesto entregue pela sua sessão autenticada), não um DRM como Widevine/FairPlay. O reforço de letras usa a cascata do ultra-core (núcleo compartilhado com o qobuz-dl-ultra); desative com `--no-lyrics-fallback` se preferir usar só as letras do próprio Tidal.

Licença: GPL-3.0-or-later (ver `LICENSE`).

- `--force` em todos os modos: sobrescreve pela config atual só com substituto válido; destrutivos exigem flag própria. Matriz completa em `docs/FORCE.md` (master não lançada; PyPI segue 0.6.1).

- Todas as chaves do `config.ini` explicadas em `docs/CONFIGURACAO.md` (inventário testado); no programa: `config show/get/set/completar/preferencias`.

- Versão 0.7.0 preparada na master em 2026-12-30, **não lançada** (sem tag/release/PyPI/wiki); PyPI segue 0.6.1.
