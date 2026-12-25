# Hooks pós-download (webhook, ntfy e rescan)

Tudo aqui é **opcional e desligado por padrão**. Serve para ligar o programa a um
painel, a um Atalho do iOS, ao seu servidor de música ou ao celular
(notificação), sem interface web. Mesmas chaves, eventos, payloads e saída do
qobuz-dl-ultra, adaptando o nome do serviço.

Vale para os comandos que baixam: `dl`, `lucky`, `search`/`interactive` e
`sync-favorites`. Os outros (`config`, `stats`, `tags`...) nunca disparam hooks.

| Flag | Quando dispara |
| :--- | :--- |
| `--webhook URL` | POST em JSON: por padrão `lancamento_concluido` e `sessao_concluida` |
| `--ntfy TOPICO_OU_URL` | notificação: por padrão só `sessao_concluida` |
| `--rescan SERVIDORES` | uma vez, no fim, e só se baixou arquivo novo: `plex`, `jellyfin` |

```
# Notificação no celular ao fim (ntfy.sh ou o seu servidor)
tidal-dl dl URL --ntfy meu-topico-dificil-de-adivinhar

# Pedir ao Plex/Jellyfin que reescaneie (só se baixou faixa nova)
tidal-dl dl URL --rescan plex,jellyfin

# Webhook com os eventos concluídos
tidal-dl dl URL --webhook https://meu.servidor/hook
```

## Eventos

Cada evento é um objeto com `v` (versão do formato, hoje `1`), `ts` (ISO 8601 em
UTC) e `evento`. Campos novos podem aparecer; um campo existente só muda de
significado com um `v` novo. É esse objeto que o webhook recebe no corpo.

| `evento` | Quando | Campos |
| :--- | :--- | :--- |
| `sessao_iniciada` | começo | `comando`, `versao` |
| `lancamento_iniciado` | primeira vez que um lançamento entra (uma por pasta e por execução) | `pasta`, `tipo`, `titulo`, `artista`, `id`, `faixas` |
| `faixa` | cada faixa/vídeo termina | `pasta`, `numero`, `id`, `titulo`, `artista`, `situacao`, `motivo`, `nova` |
| `lancamento_concluido` | fim de um álbum, faixa avulsa, playlist, mix ou vídeo | `pasta`, `pastas` (destinos efetivos: principal e, fora dela, a dos vídeos do álbum misto e as pastas finais dos álbuns no `--playlist-as-albums`), `tipo`, `tipo_lancamento`, `titulo`, `artista`, `id`, `url`, `completo`, `resumo`, `faixas_novas`, `qualidade` |
| `sessao_concluida` | fim | `ok`, `interrompida`, `duracao_s`, `lancamentos`, `lancamentos_incompletos`, `faixas_novas`, `faixas_falhas`, `faixas_puladas` |

- `tipo`: `album`, `track`, `playlist`, `mix` ou `video`; `tipo_lancamento`:
  `Album`, `EP`, `Single`, `Playlist`, `Mix` ou `Video`.
- `situacao` da faixa: `concluido`, `pulada`, `falha`.
- Eventos internos `faixa_fase`, `registrar_itens` (ordem dos selecionados antes do pool, p/ o buffer ordenado do banner não mostrar item posterior antes do anterior ainda preparando) e `espera_demora` (do banner do
  Atalho; não vão ao NDJSON nem aos hooks): `faixa_fase` leva `pasta`,
  `numero`, `id`, `titulo`, `fase`, `detalhe` (fases `baixando`,
  `letra`, `tags`, `esperando`...), mais `posicao_geral`/`tipo_item`
  opcionais (posição entre todos os itens da rodada — álbum misto e
  retry — e `faixa`/`video`; o evento terminal `faixa` leva os mesmos
  campos, e `numero` continua sendo o índice do terminal/resumo); `espera_demora` avisa espera longa
  (motivo/serviço/tentativa/prazo, sem token nem URL com query) p/ a
  tela de espera de até 32 caracteres; `TIDAL_DL_DEMORA=off` não emite
  nem este evento interno. Só os assinantes internos
  recebem (alimenta o banner de 32 caracteres do
  Atalho com a faixa em voo e a fase dela); não vai ao NDJSON de
  `--events` nem aos hooks. O JSON interno do Atalho
  (`--atalho-json`, canal entre programas) traz por item nome, X/Y
  (`prontas`/`total`), `faltaram` (número, título, motivo curto em
  pt-BR) e `parcial`.
- `nova` é `true` só para faixa baixada **agora**. Faixa que já estava no disco
  (`motivo` "Arquivo já existente") é `concluido` com `nova: false`.
- `resumo`: `total`, `concluidas`, `puladas`, `falhas`, `pendentes`.
- `qualidade`: agregado real entregue. `formato`, `bit_depth` e
  `sampling_rate` (em kHz) só valem quando o lançamento é uniforme;
  sempre vêm também `quality_tag` (ex.: `FLAC 24/96`,
  `FLAC 24/96 · 16/44.1`, `AAC 320`), `misto`, `grupos` (um item por
  qualidade distinta, com `rotulo`/`formato`/`bit_depth`/
  `sampling_rate`/`bitrate_kbps`/`faixas`), `texto` (resumo com
  codec), `desconhecidas` e `tier` (tier real entregue, `MIXED` no
  misto). Nos hooks, `TIDAL_DL_QUALIDADE` traz o `quality_tag` do
  agregado.
- Durante o download a pasta do álbum tem o prefixo `[IN PROGRESS]`. Os eventos
  `lancamento_iniciado` e `faixa` podem trazer esse caminho;
  `lancamento_concluido` traz o caminho final (ou `[INCOMPLETE] ...` se faltou
  faixa). Para juntar tudo de um álbum, ignore esses prefixos.

Exemplo (linhas encurtadas):

```json
{"v":1,"ts":"2026-12-13T22:00:03.410+00:00","evento":"faixa","pasta":"/m/[IN PROGRESS] Album","numero":"01/10","id":123,"titulo":"Faixa","situacao":"concluido","motivo":"","nova":true}
{"v":1,"ts":"2026-12-13T22:04:10.002+00:00","evento":"lancamento_concluido","titulo":"Album","completo":true,"resumo":{"total":10,"concluidas":10,"puladas":0,"falhas":0,"pendentes":0},"faixas_novas":10}
{"v":1,"ts":"2026-12-13T22:04:10.050+00:00","evento":"sessao_concluida","ok":true,"duracao_s":250.1,"lancamentos":1,"faixas_novas":10,"faixas_falhas":0}
```

## Webhook

POST com `Content-Type: application/json`, o evento no corpo e o cabeçalho
`X-Tidal-DL-Event` com o nome do evento. Com `webhook_secret`, o corpo é
assinado (HMAC-SHA256) no cabeçalho `X-Tidal-DL-Signature: sha256=<hex>`. Para
conferir no receptor:

```python
import hashlib, hmac

esperado = "sha256=" + hmac.new(segredo.encode(), corpo_bruto, hashlib.sha256).hexdigest()
ok = hmac.compare_digest(esperado, cabecalho_recebido)
```

Para mandar mais eventos (`faixa` gera um POST por faixa, cuidado):
`webhook_events = lancamento_concluido,sessao_concluida,faixa`.

## ntfy

`--ntfy meu-topico` publica em `ntfy.sh`; `--ntfy https://ntfy.meuservidor/meu-topico`
usa o seu servidor. Token (se o tópico exigir login) em `ntfy_token` ou
`TIDAL_DL_NTFY_TOKEN`. Sessão com falha sai com prioridade maior e a tag
`warning`. Por álbum: `ntfy_events = lancamento_concluido,sessao_concluida`.

## Reescanear o servidor de música (`--rescan`)

Roda **uma vez no fim** e **só se alguma faixa nova foi baixada** (sessão em que
tudo já existia não pede varredura). Cada servidor falha sozinho, sem afetar os
outros.

| Servidor | Chamada | Chaves |
| :--- | :--- | :--- |
| `plex` | `GET /library/sections/<id>/refresh` com `X-Plex-Token` | `plex_url`, `plex_token`, `plex_section` (um ou vários ids, com vírgula) |
| `jellyfin` | `POST /Library/Refresh` | `jellyfin_url`, `jellyfin_api_key` |

- Plex: para achar o número da biblioteca, abra `/library/sections` no seu
  servidor (com o token).
- Estas chamadas seguem a documentação de cada servidor, mas **ainda não foram
  testadas contra servidores de verdade**. Se um falhar, o aviso mostra o código
  HTTP (a URL com token nunca é impressa); conte o que apareceu.

## Configuração

Precedência: **flag > variável de ambiente > `config.ini`**. Variável de
ambiente é `TIDAL_DL_` + o nome da chave em maiúsculas (`TIDAL_DL_PLEX_TOKEN`).
Prefira ela (ou o arquivo `config.ini`, que fica com permissão 600) para tokens
e senhas, e não a linha de comando, que aparece na lista de processos.

| Chave no `config.ini` | Flag | Padrão |
| :--- | :--- | :--- |
| `hook_http_timeout` | | `10` (segundos, 1 a 600) |
| `webhook_url`, `webhook_secret`, `webhook_events` | `--webhook` | vazio |
| `ntfy`, `ntfy_token`, `ntfy_events` | `--ntfy` | vazio |
| `rescan` | `--rescan` | vazio |
| `plex_url`, `plex_token`, `plex_section` | | vazio |
| `jellyfin_url`, `jellyfin_api_key` | | vazio |

As chaves `ntfy`, `ntfy_token`, `webhook_url`, `webhook_secret`, `plex_token` e
`jellyfin_api_key` são tratadas como credenciais (o tópico do ntfy e a URL do
webhook funcionam como senha): ficam fora da tabela de padrões, `config set`
não as altera, `config get` as devolve como `<redacted>` e elas não aparecem no
`config show`. Escreva-as no `config.ini` (seção `[tidal]`) ou use variáveis de
ambiente. As demais chaves de hook entram no `config completar`/`get`/`set` e
aparecem no `config show`.

No a-Shell (iOS) os hooks funcionam: são só requisições HTTP, sem processo
novo nem dependência compilada.

## Limites e comportamento

- Hook nenhum pode quebrar ou travar um download: toda falha vira aviso, e toda
  requisição tem prazo (`hook_http_timeout`).
- Com **Ctrl+C**, só o evento `sessao_concluida` (com `interrompida: true`) é
  registrado; não há rede, para o programa sair na hora.
- Sessão sem lançamento nenhum processado não dispara rescan, webhook nem ntfy
  de fim de sessão.
- O webhook de `lancamento_concluido` também dispara quando o álbum já estava
  todo no disco; use `faixas_novas` para ignorar esse caso.
