# Tags retroativas — agrupado por álbum + gênero

`tidal-dl tags [DIR]` corrige as tags de FLAC/MP3/M4A já baixados a
partir dos IDs gravados (`TIDALTRACKID`/`TIDALALBUMID`, link tags ou
COMMENT), sem baixar o áudio de novo.

## Agrupamento por álbum

A exibição é agrupada por álbum, uma vez só, sem intercalar: uma
pré-varredura lê os IDs gravados, o pool paralelo processa e os blocos
são bufferizados até fechar cada álbum. Cada álbum abre com o painel
**ÁLBUM** (Título, Artista, Tipo, Faixas encontradas N de M, Gênero com
a fonte e Capa reaproveitada com aviso único) e as faixas saem em ordem
de disco/faixa, com posição `[01/12]` ou `[CD1 01/10]` no multi-CD.
Álbum parcial mostra "3 de 12 encontradas"; compilação mostra o artista
do álbum (Various Artists) e cada faixa mantém o seu. Quem não tem ID
do Tidal vai ao grupo final **SEM ID DO TIDAL**, só com normalização
local. Erro numa faixa é um bloco vermelho dentro do álbum e o resto
continua. Na tela estreita (iPhone/a-Shell) o painel é curto: título,
artista · N de M faixas, gênero e capa. O resumo final traz Álbuns e
"Gênero posto em N faixas (X Tidal, Y Apple)".

## Gênero posto de verdade

Nos modos padrão e `--tags-only`, o gênero vem da cadeia **faixa Tidal
→ álbum Tidal → Apple Music** (correspondência validada), vários
gêneros sem repetir, e **substitui** o gênero já gravado, respeitando o
`multi_tags`:

- **ligado** (`--multi-tags`): valores separados — FLAC repete a chave
  `GENRE`, MP3 grava `TCON` multivalorado (ID3 v2.4) e M4A grava `©gen`
  multivalorado;
- **desligado** (padrão): texto único, ex.: `GENRE="Rock, Alternative"`;
- gênero único é igual nos dois modos.

Se nenhuma fonte traz gênero, o válido já gravado **fica** (vazio nunca
apaga); sentinelas como `None`/`Unknown` são removidas e
`no_genre_tag = true` remove o gênero. `--covers-only` não toca no
gênero (o painel aparece mesmo assim, mostrando o gênero do arquivo).
Com `--offline`, sem login ou sem ID, nenhum gênero é inventado: o já
gravado só é convertido conforme o `multi_tags` (quebra `"Rock, Pop"`
em valores com a opção ligada, junta os valores com ela desligada) e
não há painel nem busca.

## Modos e salvaguardas

- Padrão (`--both`): tags + capa Apple validada de resolução maior
  (busca única por álbum, reaproveitada nas faixas).
- `--tags-only`: só tags, capa intacta (a Apple pode ser consultada
  apenas para o gênero).
- `--covers-only`: só a capa; nenhuma tag de metadado é regravada.
- `--dry-run` mostra o mesmo desenho com "regravaria", sem gravar;
  `--limit N` corta os arquivos antes de agrupar; `--max-workers`
  (máximo efetivo 3), `--resume`/`--incremental` e
  `--undo`/`--undo-list` continuam valendo. Arquivo já correto não é
  regravado ("já normalizado").

> Estado: agrupamento por álbum e gênero posto entraram depois da
> **0.5.11** (desenho aprovado em 2026-12-23), sem lançamento nesta
> fatia; validação em conta real e no iPhone/a-Shell pendente. Esta
> página é a fonte em `docs/wiki/`; a publicação na wiki segue o fluxo
> próprio (branch de staging + workflow), não automática.
