# Fila única compartilhada

> Fonte da página [[Fila-única]] da wiki do GitHub. Conteúdo espelha
> `docs/IOS_ATALHO.md` do repositório; ao mudar um, atualize o outro.

Uma fila só para `udl`, Qobuz e Tidal. Adicionar, listar, repetir,
limpar, remover e baixar enxergam exatamente os mesmos itens, não
importa se o comando veio do `udl`, do `qobuz-dl` ou do `tidal-dl`.
Não existe fila "do Qobuz" nem "do Tidal": existe a fila, e cada item
sabe qual programa é dono do link.

```bash
# Adicionar (Atalho rápido ou terminal) — qualquer porta aceita os dois links
python3 -m tidal_dl.fila adicionar "LINK"   # link do Qobuz entra igual
python3 -m qobuz_dl.fila adicionar "LINK"   # link do Tidal entra igual
udl fila adicionar "LINK"                   # idem qobuz-dl / tidal-dl fila

# Listar / repetir / limpar / remover — mesmo resultado nas três portas
tidal-dl fila listar
tidal-dl fila repetir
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
- Link do próprio programa baixa nativamente; link do outro é delegado
  ao dono em sessão externa (`ULTRA_DL_FILA_SESSAO=1`,
  `ULTRA_DL_FILA_POSICAO=i/N`): banner com prefixo `Fila i/N` (só com
  mais de um link; telas de até 32 caracteres), resumo do link
  suprimido e JSON interno (`--atalho-json`) devolvido para agregar —
  lido mesmo com código de saída 1: X/Y prontas com falhas é parcial,
  com nome, faixa que faltou e motivo curto, nunca só o ID.
- Um consumidor só por vez, com a marca `ativo` compartilhada: se outro
  programa está esvaziando a fila, o comando avisa
  `Outro download da fila já está rodando` e sai.
- Programa dono não instalado: o item vai para falhos com a instrução
  de instalação, os demais seguem; `repetir` depois de instalar resolve.
- Ctrl+C devolve o item à fila; falha volta com `repetir`.
- Resumo final único de quem consumiu, só em texto puro, com o
  programa em cada bloco (`[ TIDAL · ÁLBUM ]`, `[ QOBUZ · PLAYLIST ]`),
  parcial como `⚠ Parcial · 12/13 faixas` e `repetir` baixando só o
  que faltou (as prontas são puladas); anel por link.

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
