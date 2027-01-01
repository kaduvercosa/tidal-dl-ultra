# Fila única compartilhada

> Fonte da página [[Fila-única]] da wiki do GitHub. Conteúdo espelha
> `docs/IOS_ATALHO.md` do repositório; ao mudar um, atualize o outro.
>
> Estado: versão atual **0.6.1** (2026-12-25, publicada no PyPI sobre `ultra-core>=0.10.6,<0.11`), incl. o anel do Atalho cumulativo na rodada (não zera entre links da fila/retry/delegado), o progresso escalonado nome+etapa (`[01/10] Nome - Download/Capa/Letra/<Provedor> - sincronizada|não sincronizada/Sem letra/Tradução/Tags/Pronta`, ≤32, provedor real + sincronia numa tela só e etapa inteira (nome/cabeça/prefixo sacrificados antes da etapa), paralelo com buffer ordenado por item sem intercalar (etapas completas de uma faixa/vídeo antes das do próximo, na ordem total do álbum/fila, 1 s/tela), álbum misto com numeração geral `[26/27]` no mesmo denominador do anel, nenhuma etapa descartada e Pronta/Falha na ordem do item), heartbeat só no Atalho, na master não lançada o padrão `only_synced_lyrics=true` descarta letra plana (tela `Sem letra`, sem provedor falso; plana nunca entra na master não lançada — o PyPI 0.6.1 ainda a gravava) e o resumo do Atalho
> sempre com `Artista — Título`, mesmo com nome longo/já existia, e Vídeo direto aparece uma vez só no resumo, contando como vídeo (`Concluído · 1 vídeo`, `1 novo`, `[ VÍDEO ] Teyana Taylor — Request`), nunca `2 faixas · 2 novas` repetido: a correlação dos eventos é por identidade (tipo+ID), então pasta renomeada pela qualidade real, arquivo de vídeo com/sem `.mp4` e vídeo de álbum/playlist em outra raiz não duplicam nome nem contagem, e faixa e vídeo de mesmo ID não se misturam. Vídeo direto também não fica solto na raiz de vídeos: vai p/ `Albums/...` com álbum conhecido, senão `Artists/<artista principal>/` (direto, fila, retry e delegado), e o `organize` move os antigos conhecidos. Item Qobuz delegado preserva o `-d` explícito da rodada; sem ele, usa a pasta do config do Tidal. 
> o aviso de demora:
> espera longa da fila/retry avisa o motivo, e no Atalho a tela de
> espera segue texto puro de até 32 caracteres).

Uma fila só para `udl`, Qobuz e Tidal. Adicionar, listar, repetir,
retry, limpar, remover e baixar enxergam exatamente os mesmos itens, não
importa se o comando veio do `udl`, do `qobuz-dl` ou do `tidal-dl`.
Não existe fila "do Qobuz" nem "do Tidal": existe a fila, e cada item
sabe qual programa é dono do link.

```bash
# Adicionar (Atalho rápido ou terminal) — qualquer porta aceita os dois links
tidal-dl adicionar "LINK"                   # atalho de fila adicionar: confirma com o nome
python3 -m tidal_dl adicionar "LINK"        # idem (apelido: add)
python3 -m tidal_dl.fila adicionar "LINK"   # porta leve; link do Qobuz entra igual
python3 -m qobuz_dl.fila adicionar "LINK"   # link do Tidal entra igual
udl fila adicionar "LINK"                   # idem qobuz-dl / tidal-dl fila

# Listar / repetir / limpar / remover — mesmo resultado nas três portas
tidal-dl fila listar
tidal-dl fila nome "LINK"       # [ TIDAL · ÁLBUM ] Artista — Título (texto puro)
python3 -m tidal_dl.fila nome "LINK"  # porta leve, mesmo contrato p/ o ultra-core
tidal-dl fila repetir
tidal-dl fila retry              # baixa de novo só o que faltou/falhou
tidal-dl retry --atalho          # idem, Long Command (texto puro)
tidal-dl retry 2                 # só o 2º falho; --simular só lista
tidal-dl fila limpar [tudo|pendentes|falhos]
tidal-dl fila remover 2          # posição do listar (ou o link)

# Baixar (Long Command ou terminal) — qualquer consumidor esvazia tudo
tidal-dl dl --atalho @fila       # baixa os Tidal e delega os Qobuz
qobuz-dl dl --atalho @fila       # baixa os Qobuz e delega os Tidal
udl dl --atalho @fila
tidal-dl fila baixar             # idem qobuz-dl / udl fila baixar
```

## Como o consumidor trata link do outro programa

- A rodada segue a ordem global de chegada, Qobuz e Tidal
  intercalados, um link por vez; link adicionado durante a rodada,
  por qualquer porta, entra na mesma rodada.
- `tidal-dl adicionar LINK...` é exatamente o `fila adicionar` (mesma
  fila, confirmação em texto puro com o nome, sem login): flags de
  download depois do link ficam guardadas no item p/ o dono baixar com
  elas, `--perfil NOME` fica gravado no item e `--simular` mostra o que
  entraria sem gravar nem consultar o nome. `--help` antes do link
  mostra a ajuda; depois do link é flag guardada.
- Link do próprio programa sem flags baixa nativamente; com flags
  guardadas delega ao dono (mesmo perfil) p/ aplicar o pedido, e link
  do outro é delegado ao dono em sessão externa (`ULTRA_DL_FILA_SESSAO=1`,
  `ULTRA_DL_FILA_POSICAO=i/N`): banner com prefixo `Fila i/N` (só com
  mais de um link; telas de até 32 caracteres), resumo do link
  suprimido e JSON interno (`--atalho-json`) devolvido para agregar —
  lido mesmo com código de saída 1: X/Y prontas com falhas é parcial,
  com nome, faixa que faltou e motivo curto, nunca só o ID.
- Um consumidor só por vez, com a marca `ativo` compartilhada: se outro
  programa está esvaziando a fila, o comando avisa
  `Outro download da fila já está rodando` e sai.
- Programa dono não instalado: o item vai para falhos com a instrução
  de instalação, os demais seguem; `tidal-dl retry` depois de instalar resolve.
- Ctrl+C devolve o item à fila; no retry, devolve o atual a falho.
- Resumo final único de quem consumiu — é **só** ele que o Atalho
  recebe de volta (sem barra tqdm/progresso, log, caixa, ANSI, JSON ou
  aviso intermediário; aviso relevante vai dobrado no bloco
  `[ AVISOS ]` do resumo, e durante a execução só o banner do Long
  Command avisa), em texto puro, com o
  programa em cada bloco (`[ TIDAL · ÁLBUM ]`, `[ QOBUZ · PLAYLIST ]`),
  parcial como `⚠ Parcial · 12/13 faixas` indicando `tidal-dl retry`
  para baixar só o que faltou (as prontas são puladas); anel cumulativo na rodada inteira (não zera entre links).
  Cada item mostra `Artista — Título` (faixa/álbum/playlist/mix/vídeo; mix só o título, sem artista inventado,
  sucesso/parcial/falha/já existia, nativo ou delegado); nome longo
  divide o orçamento entre artista e título com corte no meio das
  duas partes, nunca só o artista.
- **Nome por qualquer porta:** adicionar/listar/nome/remover,
  `retry --simular` e banner/resumo mostram `Artista — Título`, não
  só o ID, mesmo com o cache vazio e link sem trecho legível: o
  ultra-core delega a consulta ao dono (`buscar_nome` da porta leve
  `python3 -m tidal_dl.fila nome LINK`, ou `tidal-dl fila nome LINK`
  capturado em instalação separada), prazo total curto (4 s por
  consulta incluindo renovação do token, 8 s por comando, link
  repetido uma vez só) e nome real gravado no `nomes.json`
  compartilhado. Slug é só exibição, nome aprendido no item alimenta
  o cache, nome numérico vale exceto o próprio id; sem
  login/rede/dono, tipo+id com `Sem o nome: <motivo curto>` em texto
  puro, sem travar nem inventar. `ULTRA_DL_FILA_REDE=0` desliga.
  A consulta usa o perfil gravado no item, o slug é de cada variante
  do link e o `retry --simular` nunca renova/grava credencial. Nome
  muito longo não perde o título no cache/item/resumo (orçamento
  dividido entre artista e título).
- **Retry:** só os falhos, ordem original, um por vez, dono/perfil do
  item; pendentes intocados, completou sai, faltou continua falho com
  falta/motivo e tentativas+1, uma passada por comando. Banner
  `Retry 1/3 · nome`/`Retry · falta 1 faixa` (≤ 32, sem `Retry 1/1`),
  resumo `✓ Retry · 13/13 faixas` com nome/novas/já estavam, sem
  falha `Nenhuma falha para repetir.` (código 0). `repetir` continua
  só devolvendo para pendente, sem baixar.

## Armazenamento e perfis

- A fila mora na pasta compartilhada do ultra-core
  (`<config ultra-dl>/fila`; no a-Shell, `Documents/.ultra-dl/fila`),
  um arquivo por item (`.link`/`.andamento`/`.falhou`, com o nome
  aprendido gravado no item), marca `ativo` e cache `nomes.json`
  compartilhado (chave com o programa).
- `ULTRA_DL_FILA_DIR` muda o lugar para os três de uma vez; as
  variáveis antigas por programa apontam para o mesmo lugar.
- Perfil não cria fila separada: quem adiciona com `--perfil NOME`
  grava o perfil no item, e a delegação usa esse perfil no programa
  dono. Sem perfil gravado, vale o padrão de cada programa.

## Migração das filas antigas

Na primeira leitura, as filas antigas são fundidas na única, na ordem
original de chegada, preservando pendentes, falhos, motivo, tentativas
e perfis; link repetido entra uma vez só e item em andamento órfão
volta a pendente. Nada some: as pastas antigas ficam como backup
marcadas como migradas, e item gravado depois por versão antiga é
importado na próxima leitura (idempotente, só sem consumidor ativo).
