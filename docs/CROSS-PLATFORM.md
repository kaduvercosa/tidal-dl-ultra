# Cross-platform: Windows, macOS, Linux, iOS/a-Shell e Termux

O tidal-dl-ultra roda no mesmo desenho em todos os sistemas. A regra
cross-platform mora no ultra-core (`ultra_core.plataforma`, PR #34 do
núcleo, publicado desde a 0.9.3; pin atual
`ultra-core>=0.10.6,<0.11`). A ponte
`tidal_dl/compatibilidade/plataforma.py` delega ao núcleo e só mantém
reserva local p/ núcleo anterior e p/ as exceções deliberadas
(`ajustar_caminho_total`, backup/redação de segredos).

## Pastas nativas

| Sistema | Config (`config.ini`, token, bancos) | Downloads padrão |
|---|---|---|
| Windows | `%APPDATA%\tidal-dl\` | `TidalDownloads` (relativo) ou `directory` |
| macOS | `~/Library/Application Support/tidal-dl/` | idem |
| Linux | `$XDG_CONFIG_HOME/tidal-dl/` ou `~/.config/tidal-dl/` | idem |
| Termux | `~/.config/tidal-dl/` | `~/storage/shared/Download/TidalDownloads` com `termux-setup-storage`; sem ele, `~/Downloads/TidalDownloads` |
| iOS/a-Shell | `~/Documents/tidal-dl/` (histórico, visível no Arquivos) | `~/Documents/TidalDownloads` |

`CONFIG_DIR` e `TIDAL_DL_IOS_HOME` continuam tendo prioridade. A fila é única e compartilhada (udl/Qobuz/Tidal) em `<config ultra-dl>/fila` (`Documents/.ultra-dl/fila` no a-Shell, `~/.config/ultra-dl/fila` fora; `ULTRA_DL_FILA_DIR` muda para os três). Nas
pastas configuradas, `%USERPROFILE%` (Windows) e `$HOME`/`${HOME}`
(POSIX/Termux) expandem; variável desconhecida fica como veio, nunca
vira vazio apagando meio caminho.

## Termux (Android)

```sh
pkg install python
termux-setup-storage   # libera ~/storage/shared (Download visível nos apps)
pip install tidal-dl-ultra
tidal-dl doctor --completo
tidal-dl login
tidal-dl dl "https://tidal.com/browse/album/123456"
```

Sem `termux-setup-storage`, o destino padrão fica dentro da casa do
app (`~/Downloads/TidalDownloads`) e some se o app for desinstalado —
rode o comando acima para o download cair no Download compartilhado.
Notificação ao fim: instale o Termux:API e ligue o opt-in
(`notificar = true` no config ou `--notificar`).

## Windows e PowerShell

- Terminal: UTF-8 nos fluxos e VT (cores/OSC 8) ligados na partida;
  o CMD em cp1252 não derruba mais o comando no primeiro `✔`/acento.
  Subprocesso com saída em texto (delegação da fila, notificação,
  ffmpeg do inspect) lê UTF-8 com `errors="replace"` e o filho
  Python recebe `PYTHONIOENCODING=utf-8`: nome com acento/emoji
  atravessa o Windows cp1252 sem mojibake.
- Comando em texto (hooks, exemplos) segue a regra do
  `CommandLineToArgvW`: `C:\Users\...` sem perder barras, sem aspa
  simples; URL com `&` citada com aspa dupla para o CMD não cortar.
- Executável procurado também como `.exe`/`.bat`/`.cmd` (PATHEXT
  seguro): `ffmpeg.exe` no PATH é encontrado.
- ffmpeg (opcional; remux Python puro é o caminho principal): `--ffmpeg-location PASTA_OU_ARQUIVO`/`ffmpeg_location` no config/`TIDAL_DL_FFMPEG_LOCATION` apontam a pasta ou o arquivo do binário (expansão de `~`/`%VAR%`/`$VAR`, `ffprobe` ao lado/PATH/`$APPDIR/bin`; explícito inválido é indisponível com motivo, sem cair p/ outro). Sem explícito: PATH sem entrada vazia/relativa (binário plantado na pasta atual nunca roda) e depois `$APPDIR/bin`; PATHEXT seguro no Windows (`.exe` preferido, `.bat`/`.cmd` via `cmd.exe`, `.ps1` nunca). Sonda de versão/features com cache: feature ausente na build é "indisponível" com motivo, nunca "áudio corrompido"; `-nostdin`, stderr com teto, verify com `-xerror` e cancelamento/timeout matando o filho. No a-Shell, `~/Documents/bin/ffmpeg.wasm` tem prioridade no terminal, mas o Python não executa `.wasm`: com o nativo do app ele é o usado (com aviso); só com o wasm o recurso degrada com esse motivo. `doctor` mostra caminho/origem/versão/features/ffprobe/wasm. (master, ainda não lançado no PyPI 0.5.11)
- Autocompletar: `tidal-dl completion powershell >> $PROFILE` e
  reabra o terminal.
- Hooks: `tidal-dl hooks exemplos` traz PowerShell, CMD, bash/zsh e
  Termux, com os dados em variáveis `TIDAL_DL_*`.

## Orçamento de caminho e colisão

- Componente cabe em 255 **bytes** (truncamento no meio, extensão e
  fim do nome — `[FLAC 24/96]`, versão — preservados).
- No Windows o caminho **total** cabe em 260 caracteres, cortando os
  componentes relativos mais longos; pasta base longa demais é erro
  claro nomeando a base, nunca download para outra pasta em silêncio.
- Colisão caixa/NFC-NFD: nome que só difere por caixa ou acentuação
  do que já existe ganha ` (2)`, ` (3)`... em vez de misturar dois
  álbuns/faixas no mesmo arquivo (Windows/APFS enxergam como um só).
  O próprio caminho já existente é a retomada e volta como veio.

## Comandos e flags novos

- `tidal-dl dl URL --sem-videos` — ignora os vídeos do
  álbum/playlist/artista e baixa só as músicas (espelho do
  `--so-videos`; os dois juntos é erro claro). Vídeo direto com
  `--sem-videos` avisa e não baixa.
- `tidal-dl dl URL --abrir-pasta` — abre o destino **efetivo** de cada
  lançamento no gerenciador de arquivos ao terminar
  (Explorer/`open`/`xdg-open`/`termux-open`; no iOS avisa que não há
  rota e mostra o caminho): vídeo direto abre a pasta organizada dele (`Albums/...`/`Artists/...`) mesmo
  sem `--so-videos`, álbum misto abre músicas e vídeos,
  `--playlist-as-albums` abre a playlist e as pastas finais dos
  álbuns, e fila/retry (`dl @fila`, `fila baixar --abrir-pasta`,
  `retry --abrir-pasta`) abrem onde cada item caiu, nativo ou
  delegado (subprocesso, no mesmo processo, outro programa/perfil:
  o pai captura o JSON interno do delegado também no terminal e
  abre uma vez, deduplicado e colapsando subpastas). Escopo do
  pedido: flag/config da rodada abre todos os itens; flag guardada
  num item (ou `abrir_pasta = true` no config do dono) abre só as
  pastas daquele item. Retry sem falhos, fila vazia e rodada que
  não baixou nada não abrem a raiz configurada (só o `--tag-only`
  usa a raiz de áudio, por processar sem emitir lançamento e só
  reaplicar tags em música — `--so-videos` guardada no item não
  troca p/ a raiz de vídeos; na fila, o `--tag-only` abre a raiz
  de áudio do perfil ativo junto com a pasta do delegado de
  outro perfil). Comando manual do dono
  (`ULTRA_DL_TIDAL_CMD`/`ULTRA_DL_QOBUZ_CMD`) com caminho Windows
  (`C:\...\tdl.bat`) é lido na regra do Windows, sem perder as barras.
- `tidal-dl dl URL --notificar` ou `notificar = true` no config —
  notificação do sistema ao fim, só com opt-in explícito.
- `tidal-dl config backup [DESTINO]` — cópia do `config.ini` sem
  segredos (`<redacted>`, incl. proxy/webhook/ntfy), atômica, nunca
  sobrescreve; sem destino grava `config.ini.backup.ini` ao lado
  (colisão ganha sufixo ` (2)`), mesmo contrato do qobuz.
- `tidal-dl config exportar` — imprime o config sem segredos, para
  compartilhar/restaurar preferência.
- `tidal-dl doctor --completo [--json]` — dispositivo, pastas
  nativas, terminal (UTF-8/VT), fila e se a regra cross-platform já
  vem do núcleo ou da ponte local.
- Lixeira do a-Shell/iOS (master não lançada; PyPI 0.6.1 ainda não
  tem): só no iOS, `~/Documents/.Trash` é varrida automaticamente
  1x/24h no início do download (direto/fila/retry/delegado) e no
  `doctor` (`--fix` e `cleanup --apagar` forçam; espaço livre < 2 GiB
  também). Retenção `trash_retention_days = 7`, teto
  `trash_max_size_mb = 1024` (0 = sem teto, graça de 1 hora),
  `trash_auto_clean = true` desliga em `false` ou com
  `ULTRA_TRASH_AUTO_CLEAN=0`. Fora do iOS é no-op; o `doctor` mostra
  o item `Lixeira` e o `--json` traz o objeto `trash`.
- `tidal-dl hooks exemplos` — exemplos por shell.
- SIGTERM (kill/systemd/fechar o Termux) encerra limpo com código
  143 e a dica de retomar; Ctrl+C continua 130.

## CI Windows/macOS

O workflow está ativo em `.github/workflows/tests-crossplatform.yml`
desde 2026-12-21 (Windows em PR/push; macOS só semanal/manual,
Python 3.10/3.13, `-ra --tb=short`, artefato JUnit só na falha com
retenção de 7 dias) e o modelo em
[`docs/ci-colavel/tests-crossplatform.yml`](ci-colavel/tests-crossplatform.yml)
é idêntico byte a byte ao ativo, cabeçalho incluído (teste de
sincronia reprova divergência; ver `docs/ci-colavel/README.md`).
O Ruff do CI (`ruff.yml` único: `ruff check .` +
`ruff format --check .` em push/PR; correção só manual) instala a
versão mais recente, sem pin; localmente, `.pre-commit-config.yaml`
traz `ruff-check --fix` + `ruff-format` na rev `v0.17.8`, alinhada
ao piso `ruff>=0.17.8` do extra `dev-full` e do README.
Aparelho Windows/macOS real continua pendente — o CI é runner, não
aparelho.
