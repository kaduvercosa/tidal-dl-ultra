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
  URL quebrando visualmente dentro do retângulo, sem vazar das bordas:
  continua um link só, e tocar/clicar qualquer pedaço abre o endereço
  completo (cada segmento aponta para a URL inteira).
- **OUTRAS TAGS** — tudo o que não entrou nos grupos acima.
- **COMMENT** — o comentário técnico destrinchado: cada parte
  (`Fonte:`, `Qualidade:`, `Hi-res:`, `Duração:`, `Tipo:`,
  `Lançamento:`, `Trk ID:`, capa, letra) na sua linha, com o rótulo na
  cor de destaque (`accent_color`), e os links (`Faixa Tidal:`,
  `Faixa Apple Music:`...) em linhas próprias, clicáveis como no
  painel LINKS. COMMENT legado de MP3, com as partes juntadas por
  ` | ` em vez de quebra de linha (inclusive a linha da letra depois
  dos links), também é separado parte a parte e o link continua um
  só, clicável — inclusive na tela estreita do a-Shell no
  iPhone/iPad, onde tocar qualquer segmento da URL abre o endereço
  completo.
- **CAPAS EMBUTIDAS**, **LETRAS**, **DIAGNÓSTICO** e **SENTINELA DA
  PASTA**.

Sem cor (`--no-color`/`NO_COLOR`), sem terminal interativo ou no modo
Atalho, cada URL do painel LINKS sai inteira numa linha só, fora do
retângulo, pronta para copiar.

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
