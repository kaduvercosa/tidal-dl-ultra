[← Voltar ao README](../README.md)

# 📲 Baixar por um Atalho do iOS (a-Shell "Execute Long Command")

Com `--atalho`, o download roda dentro da ação **Execute Long Command** do a-Shell e avisa cada etapa no banner do iOS (barra de progresso e Dynamic Island).

O caminho de download escolhido é tentado normalmente, inclusive se for uma pasta externa/iCloud. Pastas que ainda não existem são criadas se possível. Se iCloud ou outro destino não puder ser acessado ou escrito, a mídia segue para o default local (`$TIDAL_DL_IOS_HOME/TidalDownloads` e `$TIDAL_DL_IOS_HOME/TIDAL Vídeos`, ou `~/Documents/TidalDownloads` e `~/Documents/TIDAL Vídeos` quando o a-Shell é detectado sem essa variável), com o aviso do motivo e do caminho usado dobrado no resumo final (nunca linha intermediária antes dele). Essa escolha é temporária para a operação e não altera o `config.ini`; se nem o default puder ser escrito, o download informa erro.

```bash
# No Atalho, em "Execute Long Command" (todos os links num comando só):
tidal-dl dl --atalho "LINK1" "LINK2" "LINK3"

# Teste sem baixar nada (álbum, playlist e 2 faixas, com 1 falha):
python3 -m tidal_dl.atalho
```

- **Banner (32 caracteres):** o iOS mostra só uma linha de título e, embaixo, o anel. Toda tela cabe em **32 caracteres** e o título gira a cada **2,5 s**: progresso (tela-casa, metade do tempo), nome e detalhe. Prefixo que não informa sai (`Fila 1/1`, `Álbum 1/1` não aparecem; `Fila 2/5 ·` só com mais de um link). O nome corta **no meio** das duas partes (`Tyler, The C… — Chromakopia`), nunca só no fim. A etapa vem de mapa curto conhecido (`Buscando letra · faixa 07`, `Consultando Apple · capa`, `Gravando tags`), nunca da linha crua do terminal. No **sequencial** existe a faixa atual: `Álbum 6/13 · KATSEYE` → `KATSEYE — WILD` → `07/13 · Hootie Frutti · 62%` (o `%` é só da faixa atual). No **paralelo** não há "a atual": agregado (`12/13 prontas · ⚠ 1 falha`), em voo por fase (`4 baixando · 1 na letra`), última pronta rotulada (`✓ 07 Hootie Frutti · falta 1`) e vários álbuns somados (`2 álbuns · 31/48 faixas`); com 1 faixa em voo vale o desenho sequencial. Falha (`⚠ 07 falhou · segue p/ 08`, parada ~8 s), espera/retry (`⚠ Tidal lento · tenta 2/5`, `Nova tentativa em 18 s`, pausa `--delay` como `Pausa · volta em 20 s`) e travamento preemptam a rotação na hora.
- **Álbum, playlist, faixa e lote de faixas:** o total do álbum e o da playlist são conhecidos antes de baixar (a playlist é anunciada antes da 1ª faixa). Se todos os links forem de faixa, o total é o número de links.
- **Texto no fim:** o Execute Long Command só devolve a saída quando termina. No modo atalho o resultado devolvido é **só o resumo total da fila**, independente do tipo de conteúdo (faixa, álbum, playlist, vídeo, sequencial ou paralelo, sucesso, parcial, falha ou retry, por qualquer porta — `dl` direto, `@fila`, `fila baixar`, `retry`, `adicionar` ou delegado `udl`/fila única): barra tqdm/progresso, log, caixa, ANSI, JSON e aviso/erro intermediário nunca atravessam para o resultado — durante a execução quem avisa é só o banner do Long Command (comando `progress`, não o stdout), e aviso/erro relevante (login, fila ocupada, destino fallback, letra/capa) é recolhido, limpo e dobrado no bloco `[ AVISOS ]` do próprio resumo; aviso passageiro de tentativa não entra. O resumo começa pelo status e pelos totais (é o que a notificação mostra) e segue com um bloco por tipo, com o tipo entre colchetes (`[ ÁLBUM ]`, `[ PLAYLIST ]`, `[ FAIXA ]` ou `[ FAIXAS AVULSAS ]`, `[ VÍDEO ]` ou `[ VÍDEOS ]`; no plural quando há mais de um). Cada item leva `✓` (tudo certo) ou `⚠` (falha ou pendência), o nome sempre como `Artista — Título` (faixa, álbum, playlist e vídeo; sucesso, parcial, falha e já existia — inclusive a faixa avulsa direta, que nunca termina só com `[ FAIXA ] ✓ 1 faixa`), os detalhes alinhados logo abaixo e as faixas que falharam. Nome longo divide o orçamento do resumo entre artista e título com corte no meio das duas partes (`Artista C…Verdade — Título Ta…Aparecer`), nunca só o artista; playlist sem criador na API mostra só o título, sem inventar artista. A pasta renomeada pela qualidade real (`[FLAC]` → `[FLAC 24／96]`) continua sendo o mesmo item: um bloco só, contagem uma vez. Parcial é estado próprio: a primeira linha diz `⚠ Parcial · 12/13 faixas`, o bloco traz nome, X/Y, a faixa que faltou e o motivo curto (`motivo: tempo esgotado (rede)`), nunca só o ID nem `saiu com código 1`; o item vai para `.falhou` e `tidal-dl retry` baixa só o que faltou (as prontas são puladas). Link inteiro falho sem lançamento aparece em `[ LINKS QUE FALHARAM ]`, com nome conhecido e motivo; o ID só aparece sem nome nenhum. O resultado devolvido ao Atalho é **só texto puro** (sem JSON, ANSI, caixa, traceback ou query de URL): `--progress-json` e `--events -` ficam desligados no modo Atalho, e o JSON interno do delegado é capturado pelo programa pai. Mostre com **Show Notification** ou **Show Result**.

  Exemplo do resumo final:

  ```text
  ⚠ Parcial · 12/13 faixas
  12 novas · 1 falha · 4 min 12 s

  [ ÁLBUM ]
  ✓ Artista A — Primeiro álbum
    5 faixas · 1 min 40 s

  [ PLAYLIST ]
  ⚠ Minha playlist
    5 novas · 1 falha · 2 min 05 s
      falhou: 04 Nome da faixa
      motivo: tempo esgotado (rede)

  [ FAIXAS AVULSAS ]
  ✓ 2 faixas
    Artista C — Faixa solta 1
    Artista D — Faixa solta 2
  ```
- **`--atalho-json`:** acrescenta no fim uma linha JSON (canal interno entre programas; no Atalho fica desligado) com `ok`, `programa`, `albuns`, `novas`, `puladas`, `prontas`, `total`, `falhas`, `parcial`, `motivo`, `pastas` (destinos efetivos), `abrir_pasta` (pedido efetivo da rodada/perfil do dono) e `itens` (cada item com nome, X/Y, `faltaram` com número/título/motivo curto, `parcial`, `pastas` e `abrir_pasta`). Quem consome a fila lê e agrega esse JSON **mesmo com código de saída 1**: código 1 com itens e X/Y prontas é parcial, não descarte.
- **Código de saída:** igual ao qobuz-dl-ultra — download que rodou e terminou sai **0** mesmo com faixas/links que falharam (o resumo e o JSON dizem o que falhou; um código diferente de 0 faria o iOS mostrar erro em vez do resumo). Interrompido/travado sai **1**; erro antes de baixar (login, configuração) mantém o código do programa. Sem `--atalho`, o `dl` continua saindo **1** quando algo falha.
- **`--abrir-pasta`:** abre o destino efetivo de cada lançamento antes do resumo (vídeo direto abre a pasta de vídeos mesmo sem `--so-videos`; álbum misto abre músicas e vídeos; `--playlist-as-albums` abre playlist e álbuns; fila/retry idem, nativo ou delegado). Escopo por item: flag da rodada abre todos; flag guardada num item (ou config do dono) abre só as pastas dele. Retry sem falhos/fila vazia não abre raiz nenhuma; `--tag-only` na fila abre a raiz de áudio do perfil ativo junto com a pasta do delegado de outro perfil, mesmo com `--so-videos` guardada no item (tag-only só reaplica tags em música). Discografia com álbum que falhou antes de anunciar (metadados indisponíveis, `total=0` explícito) fecha parcial com nome+motivo no resumo/JSON sem somar a falha como faixa (4/4 prontas, nunca 4/5) e fica guardada p/ o `retry`, mesmo com o código de saída 0 do Atalho. No iOS não há rota: a falha (e delegado sem destino informado) dobra em aviso no fim do resumo, sem nada depois dele.
- **Parar:** o iOS roda um comando longo por vez e o botão de parar só atua entre comandos. Com todos os links num comando, ele não interrompe no meio; para poder parar entre álbuns, use um Execute Long Command por link (o banner recomeça a cada link).
- **Fila única compartilhada (acrescentar com um download rodando):** o iOS só roda um Long Command por vez, mas um Atalho rápido (**Execute Command**) pode gravar links numa fila que o comando em andamento lê sozinho. É **uma fila só** para `udl`, Qobuz e Tidal: qualquer porta (`tidal-dl adicionar`, `python3 -m tidal_dl adicionar`, `python3 -m tidal_dl.fila`, `python3 -m qobuz_dl.fila`, `python3 -m ultra_core.fila`, `tidal-dl fila`, `qobuz-dl fila`, `udl fila`) aceita link dos dois serviços e enxerga os mesmos itens. Quem consome (`dl --atalho @fila` em qualquer programa, ou `fila baixar`) esvazia a fila inteira na ordem de chegada, baixando os próprios e **delegando** os do outro ao programa dono. Um Atalho único serve aos dois serviços.

  ```bash
  # Atalho rápido "Adicionar à fila" (Execute Command): o link vem do Compartilhar
  python3 -m tidal_dl.fila adicionar "LINK"

  # Execute Long Command: baixa os links dados e depois esvazia a fila, um por vez
  tidal-dl dl --atalho @fila          # ou: dl --atalho LINK1 @fila

  python3 -m tidal_dl.fila listar     # o que está esperando, baixando e falhou
  python3 -m tidal_dl.fila repetir    # devolve à fila os links que falharam
  tidal-dl retry --atalho             # Long Command: baixa só o que faltou/falhou
  python3 -m tidal_dl.fila retry --simular  # lista os falhos, sem baixar
  python3 -m tidal_dl.fila limpar     # esvazia (aceita: tudo | pendentes | falhos)
  python3 -m tidal_dl.fila remover 2  # remove o item 2 do listar (ou o link)
  ```

  **Baixar a fila direto no a-Shell (sem o Long Command do Atalho).** O Atalho só precisa adicionar; quando quiser baixar, abra o a-Shell e rode:

  ```bash
  tidal-dl fila baixar                # baixa a fila, um link por vez (saída normal do terminal)
  tidal-dl fila baixar "LINK"         # baixa este link primeiro e depois a fila
  tidal-dl dl -q 2 @fila             # o mesmo, mas com opções de download (qualidade, pasta...)
  ```

  É a mesma fila única do Atalho (pasta compartilhada `Documents/.ultra-dl/fila` no a-Shell; `ULTRA_DL_FILA_DIR` muda o lugar para os três): o que o Atalho adicionou aparece aqui, venha do Tidal ou do Qobuz. Link do Qobuz é delegado ao `qobuz-dl` em sessão externa (banner com prefixo `Fila i/N`, resumo do link suprimido, JSON agregado; no a-Shell, onde não se abre subprocesso, o dono roda no mesmo processo); `--dry-run`/`--tag-only` da rodada valem também para os delegados e a simulação não confirma nem remove item; fila só do outro programa (ou de outro perfil) baixa sem login neste perfil; se o programa dono não estiver instalado, o item vai para falhos com a instrução de instalação e os demais seguem (`tidal-dl retry` depois de instalar resolve). Sem `--atalho`, a saída é a de sempre (barras de progresso e cores), e não o resumo em texto para a notificação. O comando termina quando a fila esvazia; se algum link não baixar, ele fica em `.falhou`, o código de saída é 1 e `tidal-dl retry` baixa o que faltou (ou `fila repetir` só devolve à fila) (o código 1 também vale quando a fila está ocupada por outro download). Se Ctrl+C interromper um link, ele volta à fila e nada se perde. Só um consumidor roda por vez: com um Long Command do Atalho em andamento, o `fila baixar` avisa `Outro download da fila já está rodando` e não baixa nada (se o outro foi encerrado à força, espere cerca de 30 s).

  O `fila baixar` usa as opções do `config.ini` (qualidade, pasta, letras...); opções só de linha de comando entram por `dl [opções] @fila`. Ele usa o mesmo banco de dedup do `dl`: faixa que já está no disco não baixa de novo. Os hooks do `config.ini` (webhook, ntfy, `--rescan`) também valem.

  **Gerenciar a fila pelo a-Shell** (mesmas ações do `python3 -m tidal_dl.fila`, sem login e sem o `python3 -m`):

  ```bash
  tidal-dl fila                       # = listar: o que espera, baixa e falhou
  tidal-dl adicionar "LINK"           # atalho de fila adicionar: confirma com o nome, sem login
  tidal-dl fila adicionar "LINK"      # coloca na fila (Tidal ou Qobuz; vários links)
  tidal-dl fila nome "LINK"           # mostra [ TIDAL · ÁLBUM ] Artista — Título
  tidal-dl fila repetir               # devolve à fila os que falharam
  tidal-dl fila retry                 # baixa de novo só o que faltou/falhou
  tidal-dl fila limpar falhos         # apaga: tudo (padrão) | pendentes | falhos
  tidal-dl fila remover 2             # remove o item 2 do listar (ou o link; com download rodando, só pelo link)
  ```

  **Retry (baixar o que faltou):** `tidal-dl retry --atalho` é o Long Command que pega só os falhos da fila (parcial e falha total, ordem original, um por vez, delegando ao dono/perfil do item; pendentes intocados, prontas puladas). Banner `Retry 1/3 · Artista — Título` e `Retry · falta 1 faixa` (≤ 32, sem `Retry 1/1`); resumo texto puro `✓ Retry · 13/13 faixas` com nome e `1 nova · 12 já estavam`, ou o parcial com faixa/motivo e a indicação de rodar `tidal-dl retry` de novo depois. `retry N` tenta só o N-ésimo falho, `--simular` lista sem baixar, sem falha responde `Nenhuma falha para repetir.`. As mesmas portas: `tidal-dl fila retry` e `python3 -m tidal_dl.fila retry`. O `repetir` continua existindo, só devolvendo para pendente sem baixar.

  Os Atalhos continuam usando `python3 -m tidal_dl.fila ...`, que é mais rápido por não carregar o programa inteiro. No terminal/a-Shell, `tidal-dl adicionar "LINK"` e `python3 -m tidal_dl adicionar "LINK"` (apelido `add`) são exatamente o `fila adicionar`: mesma fila única, confirmação em texto puro com o nome, flags de download depois do link guardadas no item p/ o dono baixar com elas, `--perfil NOME` gravado no item e `--simular` mostrando o que entraria sem gravar nem consultar o nome; `--help` antes do link mostra a ajuda, depois do link é flag guardada. A fila é uma só para todos os perfis: com `--perfil NOME` ao adicionar, o perfil fica **gravado no item** e a delegação usa esse perfil no programa dono (`tidal-dl --perfil casa fila adicionar "LINK"`; no módulo leve, `python3 -m tidal_dl.fila --perfil casa adicionar "LINK"`). Sem perfil gravado, vale o padrão de cada programa. Na primeira execução da versão nova, as filas antigas do Tidal (padrão e perfis) são fundidas na única sem perda, na ordem original, e as pastas antigas ficam como backup marcadas como migradas; item gravado depois por versão antiga é importado na próxima leitura.

  O alerta do "adicionar" diz se há download rodando (`Há um download em andamento: este link entra sozinho.`) ou não (`Nenhum download rodando: inicie o Long Command.`): use o texto num **If** do Atalho para iniciar o Long Command só quando for preciso. Link repetido ou que não é do Tidal nem do Qobuz é recusado (álbum, faixa, playlist, artista, vídeo e gravadora são aceitos). O banner leva o prefixo `Fila 3/5 ·` só com mais de um link na rodada e o anel é por link; o resumo final é um só, com o programa em cada bloco (`[ TIDAL · ÁLBUM ]`, `[ QOBUZ · PLAYLIST ]`), traz `Fila: 5 links · 1 parcial` e nome/motivo de cada falha (o nome aprendido durante o download fica gravado no item e no cache `nomes.json`). A fila fica na pasta compartilhada do ultra-core, um arquivo por item (`.link`/`.andamento`/`.falhou`, marca `ativo`, cache `nomes.json` compartilhado), por isso dois Atalhos nunca se atrapalham e só um consumidor roda por vez entre os três programas. O comando termina quando a fila esvazia: esperar parado faria o iOS cancelar por falta de progresso. Cada link baixa sozinho, sem o paralelismo do lote de faixas. Um link adicionado depois do fim fica pendente até o próximo Long Command.

  **Nome e artista:** o `adicionar` (confirmação), o `listar`, o `nome`, o `remover`, o `retry --simular` e o banner/resumo do retry mostram `[ TIDAL · ÁLBUM ] Artista — Título` (ou `[ QOBUZ · ÁLBUM ] ...`), não o id — inclusive item que entrou por outra porta (`udl`/Qobuz) com o cache vazio: o ultra-core pergunta o nome ao programa dono. O nome do Tidal vem da API pelo mesmo CredentialStore do programa (prazo total de até 4 s por consulta, incluindo renovar o token em HTTP 401 e repetir uma vez; orçamento de 8 s de rede por comando, link repetido consulta uma vez só); o do Qobuz, da API pública dele (sem login e sem ler credencial do outro programa) ou do trecho legível do próprio link (slug é só exibição, nunca gravado como nome confirmado). Playlist usa o criador quando a API traz (sem criador, só o título); nome numérico vale (playlist `2026`). Nome muito longo não perde o título atrás do artista em nenhuma superfície (adicionar, listar, cache `nomes.json`, item, banner e resumo do retry): onde há teto, o orçamento é dividido entre as duas partes com corte no meio. Tudo fica no `nomes.json` compartilhado, com o programa na chave, então cada link é consultado uma vez, e o nome aprendido no item alimenta o cache. Sem login/rede aparece `[ TIDAL · ÁLBUM ] <id>` e a última linha diz o motivo curto (`Sem o nome: token expirado; rode tidal-dl login`), em texto puro sem query/token/JSON/ANSI. `ULTRA_DL_FILA_REDE=0` (ou `TIDAL_DL_FILA_REDE=0`) desliga a consulta. Item gravado com outro perfil resolve o nome com o login daquele perfil (mesmo você vendo/removendo pelo padrão), e o `retry --simular` nunca renova nem grava credencial: em token vencido ele só mostra o motivo de sessão.

  **Andamento ao vivo:** quem baixa a fila grava o link atual (`Fila: link 2/5 · 3 esperando`); `python3 -m tidal_dl.fila listar`, como **Execute Command** (roda ao lado do Long Command), mostra `Download em andamento.` e `Agora: ...` na hora. Deixe a opção LISTAR FILA do menu para isso.

  **Confirmação do Atalho:** depois do `Se`/`Caso contrário` (link recebido ou colado), mostre o **Resultado do Se** com **Mostrar**, não o `output` de um dos dois Execute: o `output` de um ramo que não rodou vem vazio e nada aparece.

  **Vigia contra travamento:** se nada andar por 7 min (nenhum byte baixado, evento ou linha de progresso), o programa cancela o download travado, devolve o link à fila e mostra `⚠ Travou: sem sinal de vida há 7 min 05 s; cancelado` no resumo. Se o processo nem assim responder em 20 s (laço bloqueado, thread presa), ele **se encerra à força** e solta a marca “download em andamento”, para o Atalho seguinte não ficar recusando (`Outro download da fila já está rodando`). Ao fim da sessão, se o Python não sair sozinho em 15 s, também sai à força, em vez de ficar rodando em segundo plano no a-Shell. `TIDAL_DL_ATALHO_LIMITE_S=600` muda o tempo; `0` desliga o vigia.

  **No iPad o banner só mostra o anel.** O iOS desenha apenas o botão de parar e o anel de progresso (o título do `progress` só aparece onde há Dynamic Island); o programa não consegue mudar isso. Para ver as informações mesmo assim:

  - **Andamento ao vivo:** quem baixa grava o que o banner diria (etapa da partida, `Álbum 4/12 · Artista` e o nome do álbum). `python3 -m tidal_dl.fila listar`, como **Execute Command** (roda ao lado do Long Command), mostra na hora `Download em andamento.` e `Agora: Artista — Álbum`, também em `dl LINK` sem fila. Deixe a opção LISTAR FILA do menu para isso.
  - **Aviso antes de baixar:** em BAIXAR DIRETAMENTE, antes do Long Command, ponha um **Execute Command** com `python3 -m tidal_dl.fila nome "Entrada do Atalho"` (devolve `[ ÁLBUM ] Artista — Título`) e um **Mostrar Notificação** com esse resultado.

- **Partida:** o iOS cancela o Long Command que fica muito tempo sem informar progresso, e o programa leva um tempo para carregar, entrar na conta e ler o link. Por isso o banner começa no primeiro segundo (`Tidal · carregando · 2 s`, `Tidal · entrando na conta · 9 s`, `Tidal · lendo o link · 13 s`), com os segundos subindo de 2 em 2, até o banner normal assumir. Só com `--atalho` na linha de comando o aviso sai já na importação do programa. O título anda desde o início do programa (`Tidal · lendo a configuração · 4 s` → `preparando` → `entrando na conta` → `lendo o link`), também com `TIDAL_DL_ATALHO=1` sem a flag. No iPad o banner mostra só o botão de parar e o **anel** (o título não aparece), então cada etapa da partida também avança o anel (`1/6` → `5/6`, sem fechar); ao começar o download o anel passa a contar as faixas. Se um `progress` falhar de passagem, o banner tenta de novo no tique seguinte em vez de ficar parado (só desiste se o `progress` nunca funcionou). Na fila única com mais de um link, antes de o álbum aparecer, o título alterna entre `Fila 2/5 · 3 esperando` e `Fila 2/5 · lendo o link · N s` (com um link só, sem prefixo).
- **Anel de progresso (downloads grandes):** o iOS pode cancelar o Long Command que fica muito tempo sem informar progresso (no Atalho aparece como erro ou `timeout`, e o download segue vivo em segundo plano). Cada faixa vale 1000 unidades do anel: os bytes baixados ocupam de 0 a 85 % dela e os 15 % finais são reserva para o pós-processamento (conversão, tags, capa, letras), por isso o iOS pode mostrar `3400 of 12000` em vez de `3 of 12` (o título continua com `Álbum 4/12`). Se por 8 s nada mexer (pós-processamento, rede parada, leitura de uma playlist enorme), o anel avança 1 unidade, **sempre**: mesmo com o progresso real parado ou atrás do anel; se a reserva acabar, o total cresce para o anel nunca parar. O anel nunca volta atrás e só fecha com todas as faixas prontas. `TIDAL_DL_ATALHO_ESCALA=1` volta a contar só faixas prontas; `TIDAL_DL_ATALHO_BATIDA_S=15` muda o tempo e `0` desliga o avanço. `python3 -m tidal_dl.atalho` mostra o anel andando dentro de cada faixa simulada.
- **Se der erro no Atalho:** `timeout` (erro desconhecido) costuma ser o iOS desistindo do comando; o programa pode continuar rodando em segundo plano e, nesse caso, a tentativa seguinte mostra `Another long command is already running`. Feche o a-Shell no seletor de apps, espere um minuto e rode de novo. Se o banner da partida parar num passo (por exemplo `entrando na conta`), é ali que o comando trava.
- **Ligar sem flag:** `TIDAL_DL_ATALHO=1` vale só para comandos que baixam.
- **Precisa do comando `progress`** do a-Shell com suporte a Long Command; sem ele, o banner some sozinho e o download segue. Fora do iOS só o texto final muda.
