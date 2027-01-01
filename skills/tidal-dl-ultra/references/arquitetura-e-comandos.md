# tidal-dl-ultra - arquitetura e comandos

Volte para a [skill do tidal-dl-ultra](../SKILL.md). Confira no código
antes de confiar; a arquitetura detalhada está na seção 3 do
[SKILL.md da raiz](../../../SKILL.md).

## Mapa de módulos (`tidal_dl/`)

| Área | Onde | O que guarda |
| :--- | :--- | :--- |
| Entrada e CLI | `cli/`, `__init__.py`, `__main__.py` | comandos `tidal-dl`/`tdl`, home/help em painéis |
| API e login | `api/` | cliente Tidal, navegador/QR/device PKCE, playback |
| Download | `downloads/`, `rede/` | áudio e vídeo, HLS/remux TS para MP4, pool do núcleo, pipeline |
| Tags e capas | `tags/`, `apple/` | COMMENT 8 categorias, qualidade real, capa Apple e canvas opt-in |
| Letras | `letras/` | ponte para a cascata do núcleo, formato x local, retroativo; `only_synced_lyrics=true` sempre na master não lançada (plana nunca entra; `false` antigo normalizado, flag negativa sem efeito); cascata com 15 s/fonte e pré-busca junto do áudio |
| Biblioteca | `biblioteca/` | catálogo compartilhado com o qobuz, scan, `organize`, retroativos |
| Configuração | `configuracao/` | settings, perfis, caminhos por plataforma (a-Shell incluso) |
| Playlists e mix | `playlists/` | playlist, favoritos, mix como coleção |
| Terminal | `ui/` | painéis, árvore sequencial/paralela com ramo Qualidade real, sem ramo Capa igual ao qobuz, seletor, home com logo e versão em cinza |
| Auxiliares | `auxiliares/`, `nucleo/`, `compatibilidade/` | doctor (item `Lixeira` do iOS), fila, Atalho, eventos/hooks, lixeira automática do a-Shell/iOS (`auxiliares/lixeira.py`, cópia local do contrato `ultra_core.lixeira` enquanto o pin 0.10.6 não o traz), diário de erros que aprende (`nucleo/diario.py`, capa Apple 30 s + letras + downloads, shim p/ núcleo 0.10.6), pontes para o ultra-core com reserva local |

Pontes para o núcleo (COMMENT, demora, sinal etc.) consomem a API do
ultra-core e só caem para reserva local mínima testada com núcleo anterior
sem a API: ao adotar API nova, mantenha ou aposente a reserva de forma
explícita, com teste dos dois caminhos. Handler de sinal é restaurado
como estava, sem atropelar troca feita dentro do bloco.

## Comandos

```text
tdl                    # home (logo, versão, comandos em painéis)
tdl login              # navegador ou QR, em qualquer perfil
tdl search / lucky     # busca interativa e primeiro resultado
tdl dl <url>           # faixa, álbum, playlist, artista, mix ou vídeo
tdl tags [pasta]       # retag agrupado por álbum, diff só de slots
tdl lyrics [pasta]     # letras retroativas (formato x local)
tdl organize / inspect / library / scan / stats / duplicates / cleanup
tdl sync-favorites / sync-playlist / import-playlist / export-playlist
tdl fila / adicionar "LINK" / retry   # fila única entre portas
tdl doctor / config / logout / watch / update / completion / hooks
# lixeira do iOS: automática 1x/24h no dl/fila/retry/delegado/doctor
# (trash_auto_clean/trash_retention_days/trash_max_size_mb; cleanup --apagar força)
```

Toda porta vale igual: `tdl`, `tidal-dl`, `python -m tidal_dl` e o
delegado pelo `udl`, no direto, na fila, no retry e no Atalho, para
faixa, álbum, playlist, mix e vídeo. Flag nova se audita em todos os
modos que ela deveria afetar (inclusive `--so-videos`, retroativos e
offline) e chave de config nova entra no assistente, no `config`, no
doctor e na documentação na mesma fatia. `config show --json` segue a
estrutura aninhada do qobuz e redige segredo de proxy.

## Armadilhas conhecidas

- Biblioteca compartilhada com o qobuz: mudar `library.db`/sentinela de um
  lado só quebra a biblioteca misturada.
- Qualidade pedida e real entregue são valores distintos; sem rótulo de teto do catálogo;
  cabeçalho mostra a pedida sem prometer taxa, pasta e tags mostram a real
  sondada, e dedup consulta na qualidade pedida.
- Vídeo conta na numeração geral do Atalho e na organização; vídeo sem
  destino emite Falha na ordem, nunca some nem duplica.
- Branch padrão do painel do Codecov e secrets do CI são configuração do
  dono: documente a pendência, não tente resolver com credencial no chat.
