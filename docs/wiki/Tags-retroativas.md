# Tags retroativas — agrupado por álbum + gênero

`tidal-dl tags [DIR]` corrige as tags de FLAC/MP3/M4A já baixados a
partir dos IDs gravados (`TIDALTRACKID`/`TIDALALBUMID`, link tags ou
COMMENT), sem baixar o áudio de novo.

## Agrupamento por álbum

A exibição é em streaming (master não lançada; PyPI segue 0.6.1): uma
pré-varredura lê os IDs gravados só para o índice e o grupo de cada
arquivo, o pool paralelo (`--max-workers`) processa e o bloco de cada
arquivo sai com flush na ordem certa por álbum/faixa -- também com
API, sem esperar o álbum fechar; quem conclui fora de ordem no
paralelo bufferiza até os predecessores saírem (a ordenação é só do
`tags`; o download paralelo mostra à medida que acontece) -- com
índice `[03/16]`
da posição no lote e sem posição no título. O painel **ÁLBUM** (Título,
Artista, Tipo, Faixas encontradas N de M, Gênero com a fonte e Capa
reaproveitada com aviso único) sai uma vez, junto do primeiro item
concluído do grupo. Álbum parcial mostra "3 de 12 encontradas";
compilação mostra o artista do álbum (Various Artists) e cada faixa
mantém o seu. Quem não tem ID do Tidal ganha o painel **SEM ID DO
TIDAL** no primeiro item dele, só com normalização local e atenção
amarela (capa não achada também). Erro numa faixa é um bloco vermelho
sem caminho e o resto continua. Sem bloco há 5 s, uma linha viva
transitória mostra etapa/provedor/tempo (e o teto, quando há) e some
no bloco seguinte, sem linha permanente; `--quiet`, Atalho e JSON não
recebem a apresentação nem a viva. Na tela estreita (iPhone/a-Shell) o
painel é curto: título, artista · N de M faixas, gênero e capa. O
resumo final é enxuto: arquivos, regravados, atualizados, já corretos,
pulados, sem ID e erros.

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

## Ordenação exata (TITLESORT/ALBUMSORT)

Na master não lançada (PyPI segue 0.6.1; esta página só publica após
o lançamento), `TITLESORT`/`ALBUMSORT` são cópia exata do
`TITLE`/`ALBUM` que fica no arquivo, sem código de ordenação próprio:
player que trata palavra inicial como artigo (ex.: "Die On This
Hill" na letra O) ordena pela letra real. Vale no `tags` pela API e
na normalização local/offline/sem ID, em FLAC, MP3 (`TSOT`/`TSOA`) e
M4A (`sonm`/`soal`); código antigo errado/duplicado ou só em
representação legada (`TXXX:<campo>`/freeform) é corrigido/migrado,
o legado sai e a segunda execução não muda nada. API sem
título/álbum não apaga o local: o sort copia o título/álbum do
arquivo, e vazio nunca apaga o sort existente. Toggle
`no_track_title_tag`/`no_album_title_tag` remove título/álbum e o
sort junto; `ARTISTSORT`/`ALBUMARTISTSORT` seguem como sempre (só a
representação legada deles migra/sai). `--dry-run` mostra a correção
e a migração de legado sem gravar, `--undo` restaura o valor de
antes e checkpoint `--incremental`/`--resume` anterior a esta
correção não pula arquivo já processado. `--covers-only` não toca
em metadado, sort inclusive. O download (inclusive existente
completado e `--tag-only`) e o vídeo MP4 gravam o mesmo sort exato.

## COMMENT com endereço fixo

Cada parte do COMMENT mora num slot que nunca muda (01 ORIGEM,
02 QUALIDADE, 03 FAIXA, 04 LINKS DO SERVIÇO, 05 LINKS EXTERNOS,
06 CAPA, 07 LETRA, 08 NOTAS): cabeçalho de categoria só aparece no
painel, slot vazio colapsa sem placeholder e nota sua fica sempre na
categoria 08, no fim. No `tags`, o COMMENT existente é preservado por
slot (a qualidade entregue no download não é realegada), links que
faltam entram em 04/05 no lugar certo e fragmento parcial antigo
(só capa/letra) ganha a espinha que faltar. O modo retroativo **força
a ordem canônica mesmo quando a única mudança é reordenar**: COMMENT
fora de ordem, sem nenhum valor novo, regrava canônico (duplicata de
slot fica a primeira, texto legado preservado) e a segunda execução,
já canônica, não muda nada — vale também offline/sem ID.
`--covers-only` não regrava metadado nem só para reordenar: só troca
capa/links Apple nos slots 05/06 quando há valor novo. No diff, só os
slots do COMMENT que alteraram aparecem, agrupados por categoria;
reordenação pura mostra uma linha explicativa e link vai inteiro,
clicável como um só, em terminal estreito ou largo.

## Modos e salvaguardas

- Padrão (`--both`): tags + capa Apple validada de resolução maior
  (busca única por álbum, reaproveitada nas faixas).
- `--tags-only`: só tags, capa intacta (a Apple pode ser consultada
  apenas para o gênero).
- Sem flag de modo, em terminal interativo e com capa pesquisável
  (login/API), o `tags` pergunta "O que atualizar?" (1 tags e capas,
  2 só tags, 3 só capas; Enter = 1). `--quiet`, `--dry-run`,
  `--offline`, `--report`, JSON e Atalho não perguntam; offline/sem
  login não oferece "só capas" porque a capa não é pesquisada sem
  API. Opção inválida pergunta de novo e Ctrl+C/EOF cancelam sem
  gravar nada.
- `--covers-only`: só a capa; nenhuma tag de metadado é regravada
  (salvo o COMMENT da capa).
  A busca/transferência da capa Apple tem o mesmo teto de 30 s do
  download; vencido ou sem candidata, a capa atual fica preservada.
  Falha temporária repetida entra no diário de erros que aprende
  (`diario_erros.json` na pasta de config; `TIDAL_DL_DIARIO_ERROS=off`
  desliga) e `--force-covers` nunca é pulado por ele.
- `--dry-run` mostra o mesmo desenho com "regravaria", sem gravar;
  `--limit N` corta os arquivos antes de agrupar; `--max-workers`
  (máximo efetivo 3), `--resume`/`--incremental` e
  `--undo`/`--undo-list` continuam valendo. Arquivo já correto não é
  regravado ("já normalizado").

> Estado: agrupamento por álbum, gênero posto e COMMENT com endereço
> fixo entraram na **0.6.0** (desenhos aprovados em 2026-12-23); o
> diff do COMMENT só com slots alterados entra na **0.6.1** publicada no PyPI;
> validação em conta real e no iPhone/a-Shell pendente. Esta
> página é a fonte em `docs/wiki/`; a publicação na wiki segue o fluxo
> próprio (branch de staging + workflow), não automática.

> Desempenho (2026-12-23, na 0.6.0): leitura em sessão única (um parse por arquivo), progresso append-only com resume após crash e varreduras em lote/inventário único — mesmo comportamento e mesma saída, menos releituras em bibliotecas grandes.

> Na master não lançada, o `tags` sinaliza no bloco tradução bilíngue
> fora do idioma alvo (ex.: es+en com alvo pt-BR, padrão quando
> `lyrics_translation_lang` está ausente) e orienta rodar
> `tidal-dl lyrics`, sem alterar a letra; quem faz o upgrade é o
> `lyrics` (hierarquia PT humana > PT automática opt-in > EN humana).

> Letras na 0.6.1 publicada no PyPI: `lyrics_format` (`lrc|ttml|ambos`) × `lyrics_location` (`embutida|arquivo|ambos`), padrão `lrc + embutida`; o `tags` acrescenta só os derivados que faltam (campo `LYRICS-<LANG>`, `LYRICS_TTML`, `.lrc`/`.ttml`) sem apagar valor existente, com dry-run e undo cobrindo sidecars. TTML é opcional e não desloca a principal LRC intercalada.
