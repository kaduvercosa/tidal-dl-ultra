# Configuração (`config.ini`) — todas as chaves

Onde ver/editar: `tidal-dl config show`, `config get CHAVE`, `config set CHAVE VALOR`, `config completar` (preenche faltantes com comentários), `config preferencias` e o assistente `config reset`. Esta página é o inventário completo; teste de inventário garante que nenhuma chave fica sem explicação.

| Chave | Padrão | Explicação | Origem |
|---|---|---|---|
| `accent_color` | `95;168;211` | cor de destaque R;G;B ou nome (ex.: red, vermelho) | comuns (ultra-core) |
| `adaptive_workers` | `false` | ajustar downloads simultâneos conforme falhas de rede | extras do tidal |
| `albums_only` | `false` | não baixar singles, EPs nem coletâneas VA | extras do tidal |
| `allow_quality_fallback` | `true` | aceitar qualidade menor quando a pedida não existe | comuns (ultra-core) |
| `animated_cover` | `false` | capa animada opt-in: baixa o canvas.mp4 do álbum (videoCover do Tidal), uma vez por álbum, ao lado das músicas; player sem suporte ignora o arquivo | extras do tidal |
| `artists_with_comma` | `` | artistas com vírgula no nome, separados por ; (ex.: Tyler, The Creator; Earth, Wind & Fire) | extras do tidal |
| `before_date` | `` | baixar só lançamentos até esta data (YYYY ou YYYY-MM-DD) | extras do tidal |
| `blacklist` | `blacklist.txt` | arquivo com palavras-chave para ignorar | extras do tidal |
| `check_storage` | `true` | verificar espaço livre antes de cada álbum | extras do tidal |
| `continuous_track_numbers` | `false` | TRACKNUMBER seguido 1..N em multi-disco | extras do tidal |
| `default_limit` | `500` | limite padrão de resultados/itens por operação | comuns (ultra-core) |
| `delay` | `0` | pausa (s) entre faixas | comuns (ultra-core) |
| `directory` | `—` | pasta de downloads | comuns (ultra-core) |
| `disable_keyring` | `false` | não usar o cofre de senhas do sistema (sessão em arquivo protegido) | comuns (ultra-core) |
| `download_parts` | `1` | conexões por arquivo BTS inteiro (1 a 4) | extras do tidal |
| `embed_art` | `true` | embutir a capa no arquivo | comuns (ultra-core) |
| `embed_lyrics` | `true` | embutir a letra nas tags (false = só .lrc) | extras do tidal |
| `embedded_art_size` | `org` | tamanho da capa embutida (org = original; respeitado quando og_cover não entrega maior) | comuns (ultra-core) |
| `events_file` | `` | arquivo NDJSON de eventos (--events; - = stderr) | extras do tidal |
| `fallback_folder_format` | `{release_type}/{album_artist} - {album_title} ({year}) [{quality_tag}]` | formato de pasta alternativo quando o principal falha | extras do tidal |
| `ffmpeg_location` | `` | pasta ou arquivo do FFmpeg (vazio = ambiente/$APPDIR/bin/PATH) | comuns (ultra-core) |
| `filter_label` | `` | baixar só lançamentos desta gravadora (nome) | extras do tidal |
| `folder_format` | `{release_type}/{album_artist} - {album_title} ({year}) [{quality_tag}]` | formato da pasta do álbum (placeholders entre chaves) | comuns (ultra-core) |
| `hook_http_timeout` | `10` | prazo (s) das requisições dos hooks | extras do tidal |
| `hook_timeout` | `60` | prazo (s) dos comandos de hook | extras do tidal |
| `interactive_layout` | `auto` | layout da lista interativa | comuns (ultra-core) |
| `interactive_skip_quality` | `false` | busca interativa não pergunta a qualidade | extras do tidal |
| `interactive_sort_date` | `false` | ordenar a busca interativa por data de lançamento | comuns (ultra-core) |
| `jellyfin_url` | `` | URL do servidor Jellyfin | extras do tidal |
| `limit_rate` | `` | limite total de banda (ex.: 500k, 2M; 0 desliga) | extras do tidal |
| `lyrics` | `true` | buscar e embutir letra sincronizada | comuns (ultra-core) |
| `lyrics_auto_translation` | `false` | tradução automática opt-in pelo Google Tradutor web não oficial (linhas da letra enviadas ao Google) sem tradução humana | comuns (ultra-core) |
| `lyrics_fallback` | `true` | cascata do ultra-core quando o Tidal não tem letra sincronizada | extras do tidal |
| `lyrics_format` | `lrc` | formato da letra: lrc, ttml ou ambos | comuns (ultra-core) |
| `lyrics_location` | `embutida` | local da letra: embutida, arquivo ou ambos | comuns (ultra-core) |
| `lyrics_providers` | `` | ordem/filtro dos provedores de letra da cascata (vazio = padrão) | comuns (ultra-core) |
| `lyrics_separate_translation` | `false` | compatibilidade: true = lyrics_translation_layout separadas, false = juntas; com as duas chaves, o layout vence | extras do tidal |
| `lyrics_translation_layout` | `juntas` | tradução juntas na principal (padrão de fato dos players, mesmo timestamp, sem campo duplicado) ou separadas em LYRICS-<LANG> (opt-in: nenhum player comum lê o campo, tradução invisível na maioria) | extras do tidal |
| `lyrics_translation_lang` | `pt-BR` | idioma-alvo da tradução da letra (padrão pt-BR quando ausente; explícita preservada, vazio = sem tradução) | extras do tidal |
| `lyrics_ttml` | `false` | legada: migra para lyrics_format/lyrics_location=ambos | comuns (ultra-core) |
| `lyrics_word_sync` | `false` | sincronização por palavra/letra; false = LRC linha por linha (Neutron) | comuns (ultra-core) |
| `max_workers` | `3` | downloads/arquivos em paralelo | comuns (ultra-core) |
| `multi_value_tags` | `false` | artistas como tags multivaloradas de verdade | extras do tidal |
| `multiple_disc_one_dir` | `false` | multi-disco numa pasta só (nome pelo multiple_disc_track_format) | extras do tidal |
| `multiple_disc_prefix` | `CD` | prefixo da subpasta de disco (CD 01, CD 02...) | extras do tidal |
| `multiple_disc_track_format` | `{disc_number}.{track_number} - {track_title_base} ({version}) {explicit}` | formato do nome da faixa em multi-disco numa pasta só (multiple_disc_one_dir); sem ele, subpasta CD + track_format | comuns (ultra-core) |
| `musicbrainz` | `false` | gravar IDs do MusicBrainz quando título/versão/álbum/artista conferem | comuns (ultra-core) |
| `no_album_artist_tag` | `false` | não gravar a tag (album artist) | extras do tidal |
| `no_album_title_tag` | `false` | não gravar a tag (album title) | extras do tidal |
| `no_album_url_tag` | `false` | não gravar a tag (album url) | extras do tidal |
| `no_composer_tag` | `false` | não gravar a tag (composer) | extras do tidal |
| `no_conductor_tag` | `false` | não gravar a tag (conductor) | extras do tidal |
| `no_copyright_tag` | `false` | não gravar a tag (copyright) | extras do tidal |
| `no_credits` | `false` | não gerar o arquivo Tracklist.txt (créditos e notas do álbum) | comuns (ultra-core) |
| `no_credits_tag` | `false` | não gravar a tag (credits) | extras do tidal |
| `no_database` | `false` | não usar o banco de dedup de downloads | comuns (ultra-core) |
| `no_disc_number_tag` | `false` | não gravar a tag (disc number) | extras do tidal |
| `no_disc_total_tag` | `false` | não gravar a tag (disc total) | extras do tidal |
| `no_ensemble_tag` | `false` | não gravar a tag (ensemble) | extras do tidal |
| `no_explicit_tag` | `false` | não gravar a tag (explicit) | extras do tidal |
| `no_genre_tag` | `false` | não gravar a tag (genre) | extras do tidal |
| `no_isrc_tag` | `false` | não gravar a tag (isrc) | extras do tidal |
| `no_label_tag` | `false` | não gravar a tag (label) | extras do tidal |
| `no_link_tags` | `false` | não gravar tags de link TIDAL_*_URL | extras do tidal |
| `no_m3u` | `false` | não criar .m3u8 ao baixar playlists | extras do tidal |
| `no_media_type_tag` | `false` | não gravar a tag (media type) | extras do tidal |
| `no_release_date_tag` | `false` | não gravar a tag (release date) | extras do tidal |
| `no_release_type_tag` | `false` | não gravar a tag (release type) | extras do tidal |
| `no_replaygain_tag` | `false` | não gravar a tag (replaygain) | extras do tidal |
| `no_track_artist_tag` | `false` | não gravar a tag (track artist) | extras do tidal |
| `no_track_number_tag` | `false` | não gravar a tag (track number) | extras do tidal |
| `no_track_title_tag` | `false` | não gravar a tag (track title) | extras do tidal |
| `no_track_total_tag` | `false` | não gravar a tag (track total) | extras do tidal |
| `no_upc_tag` | `false` | não gravar a tag (upc) | extras do tidal |
| `no_work_tag` | `false` | não gravar a tag (work) | extras do tidal |
| `notificar` | `false` | notificação do sistema ao fim do download (opt-in; --notificar liga na sessão) | extras do tidal |
| `ntfy_events` | `` | eventos do ntfy (vazio = só sessão concluída) | extras do tidal |
| `og_cover` | `true` | buscar a capa em alta resolução na Apple (com prova de identidade) | comuns (ultra-core) |
| `on_complete` | `` | comando ao concluir cada lançamento (TIDAL_DL_*) | extras do tidal |
| `on_error` | `` | comando quando um lançamento termina incompleto | extras do tidal |
| `on_finish` | `` | comando uma vez, no fim da sessão de download | extras do tidal |
| `only_synced_lyrics` | `true` | só letra sincronizada, sempre (false antigo normalizado p/ true) | comuns (ultra-core) |
| `playlist_as_albums` | `false` | baixar itens de playlist na pasta do álbum de origem | extras do tidal |
| `playlist_folder` | `Playlist/{playlist_title}` | formato da pasta de playlist | comuns (ultra-core) |
| `plex_section` | `` | id(s) da biblioteca de música no Plex (vírgula p/ vários) | extras do tidal |
| `plex_url` | `` | URL do servidor Plex | extras do tidal |
| `progress_bar` | `true` | barra de progresso sequencial | comuns (ultra-core) |
| `progress_json` | `false` | progresso em JSON | comuns (ultra-core) |
| `proxy` | `` | proxy HTTP(S) (ex.: http://host:porta); vazio = direto/env | extras do tidal |
| `quality` | `—` | qualidade padrão (escala do serviço) | comuns (ultra-core) |
| `remux` | `auto` | como converter o DASH em FLAC | extras do tidal |
| `requests_per_minute` | `240` | teto de requisições por minuto à API | comuns (ultra-core) |
| `rescan` | `` | servidores p/ reescanear no fim: navidrome, subsonic, plex, jellyfin | extras do tidal |
| `retries` | `5` | tentativas por download antes de falhar | comuns (ultra-core) |
| `save_cover_file` | `true` | gravar cover.jpg solto | comuns (ultra-core) |
| `save_lrc` | `true` | gravar arquivo .lrc | comuns (ultra-core) |
| `saved_art_size` | `org` | tamanho do cover.jpg solto (org = original) | comuns (ultra-core) |
| `segment_workers` | `0` | segmentos DASH em paralelo por faixa (0 = automático) | extras do tidal |
| `since_date` | `` | baixar só lançamentos a partir desta data (YYYY ou YYYY-MM-DD) | extras do tidal |
| `smart_discography` | `false` | filtrar spam/tributos na discografia do artista | extras do tidal |
| `subsonic_url` | `` | URL do servidor Navidrome/Subsonic | extras do tidal |
| `subsonic_user` | `` | usuário do Navidrome/Subsonic | extras do tidal |
| `track_format` | `{track_number}. {track_title_base} ({version}) {explicit}` | formato do nome do arquivo da faixa | comuns (ultra-core) |
| `trash_auto_clean` | `true` | limpar a lixeira do a-Shell/iOS automaticamente (só no iOS) | comuns (ultra-core) |
| `trash_max_size_mb` | `1024` | teto da lixeira do iOS em MB (0 = sem teto; graça de 1 hora) | comuns (ultra-core) |
| `trash_retention_days` | `7` | dias na lixeira do iOS antes de apagar (0 = sem espera) | comuns (ultra-core) |
| `verify_after_download` | `false` | decodificar cada faixa com ffmpeg após baixar | extras do tidal |
| `video_directory` | `—` | pasta de downloads de vídeo | extras do tidal |
| `video_quality` | `high` | qualidade de vídeo | extras do tidal |
| `webhook_events` | `` | eventos do webhook (vazio = lançamento e sessão concluídos) | extras do tidal |
| `write_sentinel` | `true` | gravar a sentinela .streamrip.json do álbum (retomada/retry) | comuns (ultra-core) |

Chaves legadas (`lyrics_ttml`, nomes antigos em `antigas`) migram automaticamente e não devem ser usadas em config novo. Flags de sessão (`--force`, `--dry-run`, `--tag-only`) nunca são gravadas no `config.ini`.
