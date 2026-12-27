# Cross-platform

> Fonte da página [[Cross-platform]] da wiki do GitHub: a versão
> adaptada mora em `wiki-temp/Cross-platform.md` na branch
> `wiki-publicacao-temp` (publicação pelo workflow, quando o dono
> rodar). Conteúdo espelha `docs/CROSS-PLATFORM.md` do repositório;
> ao mudar um, atualize o outro.

O tidal-dl-ultra roda em Windows, macOS, Linux, iOS/a-Shell e
Android/Termux, com o mesmo desenho e a mesma organização de pastas.
A regra cross-platform mora no ultra-core (`ultra_core.plataforma`,
publicado desde a 0.9.3; pin atual `ultra-core>=0.10.6,<0.11`). A
ponte `tidal_dl/compatibilidade/plataforma.py` delega ao núcleo e só
mantém reserva local p/ núcleo anterior e exceções deliberadas.

> Estado: versão atual **0.6.1** (2026-12-25, publicada no PyPI sobre `ultra-core>=0.10.6,<0.11`), incl. o aviso de
> demora. Ver o estado master × PyPI na [[Home]].

## Pastas nativas

| Sistema | Config (`config.ini`, token, bancos) | Downloads padrão |
|---|---|---|
| Windows | `%APPDATA%\tidal-dl\` | `TidalDownloads` (relativo) ou `directory` |
| macOS | `~/Library/Application Support/tidal-dl/` | idem |
| Linux | `$XDG_CONFIG_HOME/tidal-dl/` ou `~/.config/tidal-dl/` | idem |
| Termux | `~/.config/tidal-dl/` | `~/storage/shared/Download/TidalDownloads` com `termux-setup-storage`; sem ele, `~/Downloads/TidalDownloads` |
| iOS/a-Shell | `~/Documents/tidal-dl/` | `~/Documents/TidalDownloads` |

`CONFIG_DIR` e `TIDAL_DL_IOS_HOME` continuam tendo prioridade. A fila é única e compartilhada (udl/Qobuz/Tidal) em `<config ultra-dl>/fila` (`Documents/.ultra-dl/fila` no a-Shell, `~/.config/ultra-dl/fila` fora; `ULTRA_DL_FILA_DIR` muda para os três). Nas
pastas configuradas, `%USERPROFILE%`, `$HOME` e `${HOME}` expandem;
variável desconhecida fica como veio, nunca vira vazio apagando meio
caminho. Instalação por dispositivo: [[Instalação]].

## Termux (Android)

```sh
pkg install python
termux-setup-storage   # libera ~/storage/shared (Download visível nos apps)
pip install tidal-dl-ultra
tidal-dl doctor --completo
tidal-dl login
```

Sem `termux-setup-storage`, o destino padrão fica dentro da casa do
app (`~/Downloads/TidalDownloads`) e some se o app for desinstalado.
Notificação ao fim: instale o Termux:API e ligue o opt-in
(`notificar = true` no config ou `--notificar`).

## Windows e PowerShell

- Terminal UTF-8 + VT (cores/OSC 8) ligados na partida; o CMD em
  cp1252 não derruba o comando no primeiro acento. Subprocesso com
  saída em texto lê UTF-8 (`errors="replace"`) e o filho Python
  recebe `PYTHONIOENCODING=utf-8`, sem mojibake em nome com
  acento/emoji.
- Comando em texto (hooks, exemplos) segue a regra do
  `CommandLineToArgvW`; executável `.exe`/`.bat`/`.cmd` encontrado
  no PATH (PATHEXT seguro).
- ffmpeg (opcional; remux Python puro é o caminho principal): `--ffmpeg-location PASTA_OU_ARQUIVO`/`ffmpeg_location` no config/`TIDAL_DL_FFMPEG_LOCATION` apontam a pasta ou o arquivo do binário (expansão de `~`/`%VAR%`/`$VAR`, `ffprobe` ao lado/PATH/`$APPDIR/bin`; explícito inválido é indisponível com motivo, sem cair p/ outro). Sem explícito: PATH sem entrada vazia/relativa (binário plantado na pasta atual nunca roda) e depois `$APPDIR/bin`; PATHEXT seguro no Windows (`.exe` preferido, `.bat`/`.cmd` via `cmd.exe`, `.ps1` nunca). Sonda de versão/features com cache: feature ausente na build é "indisponível" com motivo, nunca "áudio corrompido"; `-nostdin`, stderr com teto, verify com `-xerror` e cancelamento/timeout matando o filho. No a-Shell, `~/Documents/bin/ffmpeg.wasm` tem prioridade no terminal, mas o Python não executa `.wasm`: com o nativo do app ele é o usado (com aviso); só com o wasm o recurso degrada com esse motivo. `doctor` mostra caminho/origem/versão/features/ffprobe/wasm. (master, ainda não lançado no PyPI 0.5.11)
- Autocompletar: `tidal-dl completion powershell >> $PROFILE` e
  reabra o terminal.
- Hooks: `tidal-dl hooks exemplos` traz PowerShell, CMD, bash/zsh e
  Termux, com os dados em variáveis `TIDAL_DL_*`. Ver
  [[Hooks-e-eventos]].

## Caminhos longos e colisão

- Componente até 255 **bytes** (truncamento no meio, extensão e fim
  do nome preservados).
- No Windows o caminho **total** cabe em 260 caracteres; pasta base
  longa demais é erro claro nomeando a base, nunca download para
  outra pasta em silêncio.
- Nome que só difere por caixa/acento do existente ganha ` (2)`,
  ` (3)`... em vez de misturar álbuns/faixas no mesmo arquivo
  (Windows/APFS enxergam como um só). O próprio caminho já existente
  é a retomada e volta como veio. Ver
  [[Armazenamento-e-falhas-de-escrita]].

## Comandos e flags da fatia

- `--sem-videos`: só as músicas, ignora os vídeos (espelho do
  `--so-videos`; os dois juntos é erro claro).
- `--abrir-pasta`: abre o destino efetivo ao terminar (vídeo direto
  abre a pasta organizada dele — `Albums/...` com álbum conhecido,
  senão `Artists/<artista principal>/` — mesmo sem `--so-videos`; álbum misto abre
  músicas e vídeos; `--playlist-as-albums` abre playlist e álbuns;
  fila/retry idem, nativo ou delegado, com escopo por item: rodada
  abre todos, flag guardada abre só o item; retry sem falhos/fila
  vazia não abre raiz; `--tag-only` na fila abre a raiz de áudio
  local junto com a do delegado, mesmo com `--so-videos` guardada
  no item (tag-only só reaplica tags em música); no iOS avisa que não há rota e mostra o
  caminho).
- `--notificar` / `notificar = true`: notificação opt-in ao fim.
- `config backup` / `config exportar`: config sem segredos (incl. proxy/webhook/ntfy); backup sem destino grava `config.ini.backup.ini` ao lado, com sufixo sem sobrescrever.
- `doctor --completo [--json]`: dispositivo, pastas nativas,
  terminal, fila e se a regra cross-platform já vem do núcleo ou da
  ponte local.
- Lixeira do a-Shell/iOS (master não lançada; PyPI 0.6.1 ainda não
  tem): só no iOS, `~/Documents/.Trash` é varrida automaticamente
  1x/24h no início do download (direto/fila/retry/delegado) e no
  `doctor` (`--fix` e `cleanup --apagar` forçam; espaço livre < 2 GiB
  também). Retenção `trash_retention_days = 7`, teto
  `trash_max_size_mb = 1024` (0 = sem teto, graça de 1 hora),
  `trash_auto_clean = true` desliga em `false` ou com
  `ULTRA_TRASH_AUTO_CLEAN=0`. Fora do iOS é no-op; o `doctor` mostra
  o item `Lixeira` e o `--json` traz o objeto `trash`.
- SIGTERM encerra limpo com código 143; Ctrl+C continua 130.

## CI Windows/macOS

O workflow `tests-crossplatform.yml` (Windows + macOS arm64
`macos-latest`, Python 3.10/3.13) está ativo em
`.github/workflows/` desde 2026-12-21; o Linux cobre 3.10–3.15 no
`tests.yml` (ver [[Python]]). Os 12 workflows ativos têm modelo
idêntico byte a byte em `docs/ci-colavel/`, conferido por teste. O
Ruff mora num só `ruff.yml`: em push/PR o job `conferir` (Static
checks) roda `ruff check .` e `ruff format --check .`; no disparo
manual com `corrigir=true`, o job `corrigir` roda
`ruff check --select I --fix`, `ruff check . --fix` e
`ruff format .`, valida a árvore corrigida antes de commitar e
dispara a conferência do SHA novo, sem workflow de autofix
separado. Localmente, `.pre-commit-config.yaml` traz os hooks
`ruff-check --fix` + `ruff-format` na rev `v0.17.8`, alinhada ao
piso `ruff>=0.17.8` do extra `dev-full`/README (o CI instala o
Ruff mais recente, sem pin). Aparelho
Windows/macOS/Termux real continua pendente de confirmação: o CI é
runner, não aparelho.

Fonte completa no repositório:
[docs/CROSS-PLATFORM.md](https://github.com/kaduvercosa/tidal-dl-ultra/blob/master/docs/CROSS-PLATFORM.md).
