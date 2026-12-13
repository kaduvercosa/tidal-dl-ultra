[← Voltar ao README](../README.md)

# 📲 Baixar por um Atalho do iOS (a-Shell "Execute Long Command")

A fila de links é a mesma do qobuz-dl-ultra: um Atalho rápido adiciona links enquanto um download roda, e o comando em andamento os encontra sozinho.

```bash
# Atalho rápido "Adicionar à fila" (Execute Command): o link vem do Compartilhar
python3 -m tidal_dl.fila adicionar "LINK"

# Execute Long Command: baixa os links dados e depois esvazia a fila, um por vez
tidal-dl dl @fila          # ou: dl LINK1 @fila

python3 -m tidal_dl.fila listar     # o que está esperando, baixando e falhou
python3 -m tidal_dl.fila repetir    # devolve à fila os links que falharam
python3 -m tidal_dl.fila limpar     # esvazia (aceita: tudo | pendentes | falhos)
```

> **Limite atual:** o modo `--atalho` do qobuz-dl-ultra — banner de progresso do iOS (barra e Dynamic Island), resumo em texto puro para a notificação, `--atalho-json` e o vigia contra travamento — ainda **não** existe no tidal-dl-ultra. A fila funciona igual, mas o download sai com a saída normal do terminal (cores e barras), e o Execute Long Command devolve essa saída inteira no fim. É a próxima fatia natural depois desta.

- **Fila de links (acrescentar com um download rodando):** o iOS só roda um Long Command por vez, mas um Atalho rápido (**Execute Command**) pode gravar links numa fila que o comando em andamento lê sozinho. O comando termina quando a fila esvazia: esperar parado faria o iOS cancelar por falta de progresso. Cada link baixa sozinho, um por vez. Um link adicionado depois do fim fica pendente até o próximo comando.

  **Baixar a fila direto no a-Shell (sem o Long Command do Atalho).** O Atalho só precisa adicionar; quando quiser baixar, abra o a-Shell e rode:

  ```bash
  tidal-dl fila baixar                # baixa a fila, um link por vez (saída normal do terminal)
  tidal-dl fila baixar "LINK"         # baixa este link primeiro e depois a fila
  tidal-dl dl -q 2 @fila              # o mesmo, mas com opções de download (qualidade, pasta...)
  ```

  É a mesma fila do Atalho (pasta `fila/`, ao lado do `config.ini`): o que o Atalho adicionou aparece aqui. Se algum link não baixar, ele fica em `.falhou`, o código de saída é 1 e `tidal-dl fila repetir` o devolve à fila (o código 1 também vale quando a fila está ocupada por outro download). Se Ctrl+C interromper um link, ele volta à fila e nada se perde. Só um consumidor roda por vez: com um Long Command em andamento, o `fila baixar` avisa `Outro download da fila já está rodando` e não baixa nada (se o outro foi encerrado à força, espere cerca de 30 s).

  O `fila baixar` usa as opções do `config.ini` (qualidade, pasta, letras...) e aceita `--max-workers`; opções só de linha de comando entram por `dl [opções] @fila`. Ele usa o mesmo banco de dedup do `dl`: faixa que já está no disco não baixa de novo.

  **Gerenciar a fila pelo a-Shell** (mesmas ações do `python3 -m tidal_dl.fila`, sem login e sem o `python3 -m`):

  ```bash
  tidal-dl fila                       # = listar: o que espera, baixa e falhou
  tidal-dl fila adicionar "LINK"      # coloca na fila (aceita vários links)
  tidal-dl fila nome "LINK"           # mostra [ ÁLBUM ] Artista — Título
  tidal-dl fila repetir               # devolve à fila os que falharam
  tidal-dl fila limpar falhos         # apaga: tudo (padrão) | pendentes | falhos
  ```

  Os Atalhos continuam usando `python3 -m tidal_dl.fila ...`, que é mais rápido por não carregar o programa inteiro. Com `--perfil NOME` (ou `TIDAL_DL_PROFILE=NOME`) a fila é a do perfil: `tidal-dl --perfil casa fila listar`. No `python3 -m tidal_dl.fila` o perfil só vale pela variável: `TIDAL_DL_PROFILE=casa python3 -m tidal_dl.fila listar`.

  O alerta do "adicionar" diz se há download rodando (`Há um download em andamento: este link entra sozinho.`) ou não (`Nenhum download rodando: inicie o Long Command.`): use o texto num **If** do Atalho para iniciar o Long Command só quando for preciso. Link repetido ou que não é do Tidal é recusado (álbum, faixa, playlist, artista e vídeo são aceitos). A fila fica em `fila/`, ao lado do `config.ini`, um arquivo por link (por isso dois Atalhos nunca se atrapalham).

  **Nome e artista:** o `adicionar` (confirmação) e o `listar` mostram `[ ÁLBUM ] Artista — Título`, não o id. O nome vem da API do Tidal com o token do `credentials.json` do perfil em uso (até 4 s por link, 8 s no total do `listar`) e fica em `nomes.json`, na pasta da fila, então cada link é consultado uma vez. Diferente do Qobuz, o Tidal não tem consulta pública: sem login neste perfil — ou com o token só no chaveiro do sistema, que o comando rápido não lê — aparece `[ ÁLBUM ] <id>` e a última linha diz o motivo (`Sem o nome: sem login neste perfil (rode: tidal-dl login)`, `Sem o nome: HTTP 401: ...`). Token vencido também aparece assim; o próximo `tidal-dl dl` renova sozinho. `TIDAL_DL_FILA_REDE=0` desliga a consulta.

  **Andamento ao vivo:** quem baixa a fila grava o link atual (`Fila: link 2/5 · 3 esperando`); `python3 -m tidal_dl.fila listar`, como **Execute Command** (roda ao lado do Long Command), mostra `Download em andamento.` e `Agora: ...` na hora. Deixe a opção LISTAR FILA do menu para isso.

  **Confirmação do Atalho:** depois do `Se`/`Caso contrário` (link recebido ou colado), mostre o **Resultado do Se** com **Mostrar**, não o `output` de um dos dois Execute: o `output` de um ramo que não rodou vem vazio e nada aparece.

- **Se der erro no Atalho:** `timeout` (erro desconhecido) costuma ser o iOS desistindo do comando; o programa pode continuar rodando em segundo plano e, nesse caso, a tentativa seguinte mostra `Another long command is already running`. Feche o a-Shell no seletor de apps, espere um minuto e rode de novo.
