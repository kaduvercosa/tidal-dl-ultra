# Inspect

> Página preparada para a wiki do GitHub (publicação manual: o app não
> grava na wiki). Conteúdo espelha o README/CHANGELOG do repositório.

`tidal-dl inspect [ARQUIVO_OU_PASTA]` inspeciona um arquivo de áudio
local ou navega por uma pasta de downloads.

## Arquivo

O relatório sai em painéis, todos na mesma largura:

- **INSPETOR DE ÁUDIO** — codec, qualidade real, bitrate, encoder, MD5.
- **IDENTIFICAÇÃO / FAIXA E DISCO / CÓDIGOS E SELOS / IDS DO TIDAL** —
  as tags que o programa entende, por assunto.
- **LINKS** — faixa/álbum/artista no Tidal, Qobuz e Apple Music, com
  rótulo legível (`Faixa no Tidal:`, `Faixa na Apple Music:`...) e cada
  URL em linha lógica única dentro do retângulo: clicável inteira mesmo
  quebrando visualmente na tela estreita — via OSC 8 nos terminais que
  suportam e pelo detector de URL do a-Shell no iPhone/iPad (o a-Shell
  não tem OSC 8; ele detecta a URL no texto e abre com um toque).
- **OUTRAS TAGS** — tudo o que não entrou nos grupos acima.
- **COMMENT** — o comentário técnico destrinchado: cada parte
  (`Fonte:`, `Qualidade:`, `Hi-res:`, `Duração:`, `Tipo:`,
  `Lançamento:`, `Trk ID:`, capa, letra) na sua linha, com o rótulo na
  cor de destaque (`accent_color`), e os links (`Faixa Tidal:`,
  `Faixa Apple Music:`...) em linhas próprias, clicáveis como no
  painel LINKS.
- **CAPAS EMBUTIDAS**, **LETRAS**, **DIAGNÓSTICO** e **SENTINELA DA
  PASTA**.

Sem cor (`--no-color`/`NO_COLOR`), sem terminal interativo ou no modo
Atalho, cada URL do painel LINKS sai inteira numa linha só, fora do
retângulo, pronta para copiar; no painel COMMENT a URL continua inteira
na linha dela.

## Opções

- `inspect PASTA` — navegador de arquivos em tela cheia.
- `inspect PASTA --resumo` — resumo das faixas da pasta, sem navegador.
- `inspect PASTA --auditar` — confere pasta, sentinela e COMMENT contra
  o áudio real.
- `inspect ... --json` — relatório em JSON, para scripts.
- `inspect ... --completo` — também decodifica o áudio inteiro
  (integridade) e mede volume/pico com o ffmpeg, quando disponível.
- `inspect ARQUIVO --sem-espectro` — pula a análise espectral.
- `inspect ARQUIVO --comparar` — compara com o Tidal (com login) e
  simula o comando `tags` numa cópia; nada é gravado.
- `inspect ARQUIVO --abrir DESTINO` — abre o link gravado no arquivo
  (`tidal`, `album`, `artista`, `qobuz`, `apple`, `apple-album`); se não
  conseguir abrir, mostra o link no painel LINKS para tocar/copiar.
