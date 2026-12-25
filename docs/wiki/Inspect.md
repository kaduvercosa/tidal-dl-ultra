# Inspect — painéis, COMMENT e links segmentados

`tidal-dl inspect [ARQUIVO_OU_PASTA]` inspeciona um arquivo de áudio
local ou navega por uma pasta de downloads.

## Arquivo: os painéis

O relatório sai em painéis, todos na mesma largura:

- **INSPETOR DE ÁUDIO** — codec, qualidade real, bitrate, encoder, MD5.
- **IDENTIFICAÇÃO / FAIXA E DISCO / CÓDIGOS E SELOS / IDS DO TIDAL** — as
  tags que o programa entende, por assunto.
- **LINKS** — faixa/álbum/artista no Tidal, Qobuz e Apple Music, com
  rótulo legível (`Faixa no Tidal:`, `Faixa na Apple Music:`...) e cada
  URL quebrando visualmente **dentro do retângulo, sem vazar das bordas e
  sem aumentar o painel**: continua um link só (cada segmento visual leva
  OSC 8 para a URI inteira, todos com o mesmo `id`), e tocar/clicar
  qualquer pedaço abre o endereço completo. Vale também para a URL de
  login e para o link do `inspect --abrir`.
- **OUTRAS TAGS** — tudo o que não entrou nos grupos acima.
- **COMMENT** — o comentário técnico destrinchado em painel próprio,
  agrupado por categoria do endereço fixo (`01 ORIGEM`, `02 QUALIDADE`,
  `03 FAIXA`, `04 LINKS DO SERVIÇO`, `05 LINKS EXTERNOS`, `06 CAPA`,
  `07 LETRA`, `08 NOTAS`; cabeçalho só no painel, nunca gravado na
  tag), na ordem dos slots mesmo se o arquivo gravou fora de ordem
  (inspect não grava nada): cada parte (`Fonte:`, `Qualidade:`,
  `Hi-res:`, `Duração:`, `Tipo:`, `Lançamento:`, `Trk ID:`, capa,
  letra) na sua linha, rótulo em `accent_color` e valor na cor padrão
  alinhado na coluna fixa do maior rótulo canônico (sem `Máx. no
  Tidal:`, a coluna não anda; slot vazio colapsa); nota sua fecha em
  `08 NOTAS`. Os links (`Faixa Tidal:`, `Faixa Apple Music:`...) em
  linhas próprias, clicáveis como no painel LINKS. COMMENT antigo
  colapsado numa linha só também é destrinchado
  pelos rótulos conhecidos — inclusive o legado de MP3, com as partes
  juntadas por ` | ` em vez de quebra de linha (e a linha da letra
  depois dos links): cada parte sai na sua linha e o link continua um
  só, clicável, mesmo na tela estreita do a-Shell no iPhone/iPad.
- **CAPAS EMBUTIDAS**, **LETRAS**, **DIAGNÓSTICO** e **SENTINELA DA
  PASTA**.

Sem cor (`--no-color`/`NO_COLOR`), sem terminal interativo ou no modo
Atalho, cada URL do painel LINKS sai **inteira numa linha só, fora do
retângulo**, pronta para copiar (sem clique OSC 8 para compensar a
quebra, copiar a versão segmentada pegaria só um pedaço).

> Estado: versão atual **0.6.1** (2026-12-25, preparada na master sobre `ultra-core>=0.10.6,<0.11`; PyPI 0.6.0 até publicar) (COMMENT legado de MP3
> destrinchado, agrupamento por categoria com coluna fixa e o aviso
> de demora — no `inspect`, leitura/decodificação longa avisa o motivo
> em vez de ficar muda). A confirmação do toque em cada segmento no
> iPhone/a-Shell real continua pendente.

## Opções

- `inspect PASTA` — navegador de arquivos em tela cheia.
- `inspect PASTA --resumo` — resumo das faixas da pasta, sem navegador.
- `inspect PASTA --auditar` — confere pasta, sentinela e COMMENT contra o
  áudio real.
- `inspect ... --json` — relatório em JSON, para scripts.
- `inspect ... --completo` — também decodifica o áudio inteiro
  (integridade) e mede volume/pico com o ffmpeg, quando disponível.
- `inspect ... --ffmpeg-location PASTA_OU_ARQUIVO` — onde está o ffmpeg (ou `ffmpeg_location` no config); sem ele vale o PATH/`$APPDIR/bin`. Build sem o filtro `ebur128`/muxer `null` (ou só com `ffmpeg.wasm` no a-Shell, que o Python não executa) degrada como indisponível com o motivo (`ok=null`), nunca como áudio corrompido. (master, ainda não lançado no PyPI 0.5.11)
- `inspect ARQUIVO --sem-espectro` — pula a análise espectral (extra
  `analyze`/numpy; sem ele, o relatório sai sem o veredito de
  autenticidade, com aviso). Se o numpy/ffmpeg estiver presente mas
  falhar no cálculo (ex.: no a-Shell), a análise opcional degrada do
  mesmo jeito — motivo no painel/JSON (`disponivel=false`/`ok=null`),
  sem derrubar o relatório nem marcar o áudio como corrompido.
- `inspect ARQUIVO --comparar` — compara com o Tidal (com login) e simula
  o comando `tags` numa cópia; nada é gravado.
- `inspect ARQUIVO --abrir DESTINO` — abre o link gravado no arquivo
  (`tidal`, `album`, `artista`, `qobuz`, `apple`, `apple-album`); se não
  conseguir abrir, mostra o link no painel LINKS para tocar/copiar.

> Desempenho (2026-12-23, na 0.6.0): leitura em sessão única (um parse por arquivo), progresso append-only com resume após crash e varreduras em lote/inventário único — mesmo comportamento e mesma saída, menos releituras em bibliotecas grandes.
