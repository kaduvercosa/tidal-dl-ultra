# Cross-platform

> Página preparada para a wiki do GitHub (publicação manual: o app não
> grava na wiki nem toca em `wiki-publicacao-temp`). Conteúdo espelha
> `docs/CROSS-PLATFORM.md` do repositório.

O tidal-dl-ultra roda em Windows, macOS, Linux, iOS/a-Shell e
Android/Termux, com o mesmo desenho e a mesma organização de pastas.

## Pastas

| Sistema | Config | Downloads padrão |
|---|---|---|
| Windows | `%APPDATA%\tidal-dl\` | `directory` do config |
| macOS | `~/Library/Application Support/tidal-dl/` | idem |
| Linux | `~/.config/tidal-dl/` (ou `$XDG_CONFIG_HOME`) | idem |
| Termux | `~/.config/tidal-dl/` | `~/storage/shared/Download/TidalDownloads` com `termux-setup-storage` |
| iOS/a-Shell | `~/Documents/tidal-dl/` | `~/Documents/TidalDownloads` |

`%USERPROFILE%`, `$HOME` e `${HOME}` expandem nas pastas configuradas.

## Termux

```sh
pkg install python
termux-setup-storage
pip install tidal-dl-ultra
tidal-dl doctor --completo
```

## Windows/PowerShell

Terminal UTF-8 + VT na partida, executável `.exe`/`.bat`/`.cmd`
encontrado no PATH, autocompletar com
`tidal-dl completion powershell >> $PROFILE` e exemplos de hooks com
`tidal-dl hooks exemplos`.

## Caminhos longos e colisão

Componente até 255 bytes, total até 260 caracteres no Windows
(extensão preservada) e nome que só difere por caixa/acento do
existente ganha ` (2)` em vez de misturar álbuns.

## Novidades

- `--sem-videos`: só as músicas, ignora os vídeos.
- `--abrir-pasta`: abre o destino ao terminar.
- `--notificar` / `notificar = true`: notificação opt-in ao fim.
- `config backup` / `config exportar`: config sem segredos.
- `doctor --completo`: dispositivo, pastas nativas, terminal e fila.
- SIGTERM encerra limpo com código 143; Ctrl+C continua 130.
