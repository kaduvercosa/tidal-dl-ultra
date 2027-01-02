---
name: tidal-dl-ultra
description: Guia de atualização do tidal-dl-ultra (CLI em Python para baixar música e vídeo do Tidal em Lossless/Hi-Res com tags, capas, letras e biblioteca local). Leia antes de alterar tidal_dl/, comandos ou flags, login (navegador, QR, device/PKCE), qualidade, vídeo, mix, canvas, tags, capas, letras, fila, Atalho, testes, CI ou README deste repositório.
---

# tidal-dl-ultra - guia de atualização

Camada curta; a memória longa é o [SKILL.md da raiz](../../SKILL.md)
(regras que não se quebram, arquitetura e registro) e as regras comuns
estão em
[ultra-compartilhado](https://github.com/kaduvercosa/ultra-core/blob/master/skills/ultra-compartilhado/SKILL.md).
Mapa de módulos e comandos em
[arquitetura e comandos](references/arquitetura-e-comandos.md).

## O que é

Pacote `tidal-dl-ultra` (import `tidal_dl`), comandos `tidal-dl` e `tdl`
(também `python -m tidal_dl`). Somente terminal, Python >= 3.10 (CI
3.10-3.15), núcleo 100% Python puro para instalar no a-Shell sem compilar;
recursos compilados são extras opcionais com degradação elegante. Irmão
do qobuz-dl-ultra: mesma organização de pastas/nomes, mesmo catálogo local
(`library.db`) e mesma sentinela, então biblioteca misturada funciona nos
dois. Onde o qobuz já está correto, ele é a referência.

Confira sempre ao vivo: versão do código (`tidal_dl/__init__.py`), versão
no PyPI e o que a `master` tem além da tag (na última sincronização,
0.6.1 publicada em 2026-12-25 sobre `ultra-core>=0.10.6,<0.11`).

## Específico do Tidal (não generalizar para os irmãos)

- **Login**: deslogado em qualquer perfil, escolha entre servidor no
  navegador igual ao qobuz e QR code, independente do perfil; flags
  `login --navegador/--qr/--device` sem sequestro pelo assistente. QR com
  `segno`: tela larga mostra QR com endereço e código abaixo; iPhone/tela
  estreita mostra só endereço clicável e código, sem QR. Segredo nunca no
  chat, nunca ecoado; cliente embutido cola a URL final na página local na
  mesma sessão PKCE, sem prometer captura automática que não existe.
- **Qualidade**: Lossless/Hi-Res com taxa por faixa; o pedido ao playback
  é exatamente a qualidade configurada e fallback de tier só quando a API
  confirma indisponibilidade, nunca por falha de rede/auth. Mostrado é o
  real sondado (probe do arquivo acima de campo de playback), sem default
  inventado; AAC por bitrate do tier quando o probe não sabe, nunca
  bits/taxa PCM; Atmos só com sinal real, `ec-3` é EAC3, não Atmos.
- **Manifesto/segmentos MP4 no CDN**: DASH como o app lê (`BaseURL`
  resolvida, Representation de áudio de maior banda, template herdado
  e identificadores formatados, `SegmentList`/`mediaRange`,
  `SegmentBase` = MP4 único em streaming com Range); segmento/partes
  com `Accept-Encoding: identity`, sem Authorization p/ o CDN e Range
  validado (206 exato; ignorado volta p/ conexão única/fatia local);
  HLS com `#EXT-X-BYTERANGE`. Qualidade do manifesto só real
  (`audioSamplingRate`; `bandwidth` só codec com perda).
- **Existente incompleto honesto**: baixar de novo audita e completa
  capa/letra/tags/ordenação/COMMENT do existente sem rebaixar nem
  duplicar (nome mudado adotado por `TIDALTRACKID`, marcador em
  qualquer caixa retoma); marcador só sai após auditoria completa
  provada (letras/tags/capa/COMMENT + booklet/cover.jpg), qualquer
  item incompleto mantém/restaura `[INCOMPLETE]` com resumo parcial
  em resumo/eventos/JSON (completadas x já completas x falhas);
  capa válida não rebaixa no `--force`.
- **Marcador 🅴 único**: explícita com exatamente um 🅴 final em
  filename/`TITLE`/`TITLESORT` (álbum/faixa/playlist/multi/vídeo,
  template salvo antigo incluso), limpa sem 🅴/`[E]` da API; organize
  idempotente (só RATING/só TITLE não perde), tags online renomeia
  só o marcador com proteções/dry-run/undo, offline reconcilia sem
  inventar/rebaixar, existente variante só com prova ID/ISRC.
  Helper em `tidal_dl/auxiliares/marcador_explicito.py` (fallback até
  o ultra-core publicar a regra). 🅴 último token em toda saída:
  busca, tracklist/booklet (título canônico + bool desligado, o
  núcleo publicado formata `[E]`), terminal/Atalho/fila
  (`titulo_exibicao` nos modelos), inspect e playlists; nunca
  `[E]` novo (`[E]` só legado de entrada dedup/move/remove),
  template customizado com sufixo depois de `{explicit}` idem.
  Pasta de álbum e COMMENT sem marcador.
- **Vídeo e mix**: `--so-videos`/`--sem-videos`, vídeo TS vira MP4 com
  remux em Python puro sem ffmpeg, URL de mix (`tidal.com/mix/<id>` e
  `browse/mix`) baixa como coleção com faixas e vídeos na ordem, numeração
  geral no Atalho e organização própria sem misturar com playlist
  homônima. Somente streams sem criptografia de áudio; HLS de vídeo com
  AES-128 é o mecanismo padrão do formato com chave do manifesto da sessão
  autenticada, não DRM a contornar.
- **Canvas/capa animada** é opt-in (`animated_cover=false` por padrão,
  `canvas.mp4` uma vez por álbum, nunca sobrescreve); capa estática segue
  a cadeia comum com reaproveitamento por álbum/playlist/faixa. Capa
  Apple com teto de 30 s do núcleo (busca + transferência; download,
  `tags --covers-only` e gênero), teto na linha viva e fallback nomeado.
- **Diário de erros que aprende** (`tidal_dl/nucleo/diario.py`):
  `diario_erros.json` na pasta de config (`TIDAL_DL_DIARIO_ERROS=off` ou
  caminho; `ULTRA_DIARIO_ERROS` também vale) p/ capa, letras e downloads,
  sem esconder erro novo, sem rebaixar e sem pular `--force`/provedor
  explícito; shim local com o mesmo contrato p/ o ultra-core 0.10.6.
  Escrita de capa/canvas, walks de temporários e JSON do scan fora do
  event loop, atômicos.
- **Ordenação exata** (master não lançada; PyPI 0.6.1):
  `TITLESORT`/`ALBUMSORT` cópia exata de `TITLE`/`ALBUM`, sem código
  ("Die" não vira artigo), download/existente completado/vídeo MP4/
  `tags` API+local, FLAC/MP3 TSOT/TSOA/M4A sonm/soal, legado
  TXXX/freeform migrado/removido, toggle de título remove sort,
  ARTISTSORT/ALBUMARTISTSORT inalterados, checkpoint incremental
  geração `sort-exato`; detalhe no SKILL.md da raiz.
- **API v2 experimental** é somente leitura e separada
  ([docs/TIDAL_API_V2.md](../../docs/TIDAL_API_V2.md)): não promover a
  caminho principal sem prova com conta real.
- **Demora concisa**: linha viva/permanente/fechamento/resumo no
  formato do ultra-core PR #91 (`[*] 2 esperas: MusicBrainz · 17s`),
  sem repetir etapa/provedor/título, sem última coluna em nenhuma
  largura, segmentos inteiros caindo antes de etapa/provedor/tempo,
  bytes fluindo sem aviso fantasma, flush e limpeza antes de linha
  permanente (fachada `ui`); a cópia local preserva desligado sem
  evento, resumo quiet ≥60 s, postfix por superfície e heartbeat só
  no Atalho até o núcleo publicado incorporar tudo. Conciso em tudo:
  flag ≤72, comando da home ≤72, `description` ≤100, avisos de todos
  os modos curtos (motivo+ação), home/ajuda sem estourar 37 células;
  teto travado em `test_ajuda_inventario.py`, não afrouxar p/ texto novo.
- **Renderer/pasta #137** (master não lançada): fachada `ui` consome
  o renderer único do ultra-core (pin CI #137; núcleo antigo cai na
  ponte): 1 branco Booklet→1º `Baixando`, nenhum entre blocos,
  painel 1/1, paralelo sem ordenar (flush à medida que acontece,
  coerência só da mesma faixa), viva única 5 s (demora local assume
  o slot do núcleo), `tags` ordenado pelo `EmissorOrdenado` do
  núcleo com viva rica local. Pasta pelo cálculo central
  (`valores_template_*`/`agregar_qualidades_de_arquivos` em
  `tags/qualidade.py`): `[FLAC 24/48]` uniforme, misto lista as
  distintas sem prometer a maior, organize sonda o disco, pasta sem
  🅴 da faixa. `[ATMOS]` só com Atmos real sondado no arquivo/entrega
  (`qualidade_de_arquivo`: EAC3+evidência gravada; catálogo nasce sem
  etiqueta, entrega estéreo sai `[FLAC 24/48]`, misto lista ambos).
  Undo verbatim do que a escrita canonicaliza.
- **Linha viva/resumo/versão no filename** (master não lançada):
  viva de etapa não desenha sobre a barra (postfix avisa), sem
  stdout TTY/com stderr TTY atualiza e some na mesma linha do
  stderr (permanente ocupa o lugar), `SimpleBar` nunca na última
  coluna e vivas medem pelo fd do stderr sem piso de 20; painel
  1/1 pelo renderer. Resumo álbum/faixa/vídeo com artista principal
  ao lado do nome e `Destino` final com qualidade real/Atmos
  sondado (cabeçalho segue provisório). Todo filename (álbum,
  multi, playlist, vídeo, organize, template customizado) com a
  versão após o título diferenciando, sem duplicar, `🅴` final
  (`stem_com_versao_e_marcador`).
- **Ordem dos blocos FLAC** (master não lançada): remux fMP4 exige
  STREAMINFO primeiro/único (34 bytes), SEEKTABLE gerada logo depois;
  `dfLa` fora de ordem/sem STREAMINFO/repetido/reservado/SEEKTABLE
  não-múltiplo-de-18/sobra é layout rejeitado nomeado, fallback
  ffmpeg `-c:a copy` no `auto`, erro no `python`, nunca FLAC
  inválido silencioso. MD5 do STREAMINFO preservado.
- **Devin #215**: principal sincronizada não apaga UNSYNCED não
  coberto (central em `gravar_tags_com_ordenacao`); undo MP3 plano
  em USLT próprio; `lyrics_word_sync` no `OpcoesTags` download/tags
  via `kwargs_letra_opcoes`; `{format}=ATMOS` final (sem recálculo
  do agregado); busca de pasta existente sob pais de qualidade real
  só-busca; Atmos M4A lê `©cmt`.
- **`tags` em streaming** (master não lançada; PyPI 0.6.1): bloco com
  flush na ordem certa por álbum/faixa (paralelo bufferiza quem
  conclui fora de ordem; ordenação é só do `tags`, nunca do
  download), também com API, índice
  `[03/16]`, sem posição no título), painel ÁLBUM/`SEM ID DO TIDAL`
  uma vez no primeiro item do grupo, cabeçalho com respiro 1/1, scan
  fora do loop, linha viva só após 5 s sem bloco
  (etapa/provedor/tempo/teto, some no bloco, sem permanente),
  quiet/Atalho/JSON limpos, atenção amarela sem ID/capa não achada e
  resumo sem Álbuns/API/Gênero/Campos/Capas. Pergunta de modo
  (tags e capas/só tags/só capas) só em TTY sem flag e com capa
  pesquisável: quiet/dry-run/offline/report/JSON/Atalho não
  perguntam, offline/sem login não oferece só-capas sem API, Enter é
  o único padrão vazio, inválida repergunta, Ctrl+C/EOF cancelam sem
  gravar, vigia desligado durante a pergunta e só depois dela;
  só-capas preserva tags salvo COMMENT da capa, ordem por álbum.
- **Canário** igual ao do qobuz, sem pedir `user_id`/`access_token`:
  caminho padrão sem conta nem secrets de sessão, camada com sessão
  opcional que pula sem sessão; nunca imprimir token.

- **Letras LRC/Neutron:** principal intercalada mesmo timestamp, linha por
  linha no padrão (`lyrics_word_sync=false` remove `<mm:ss.xx>`); campo/TTML/
  sidecar convertem localmente, monolíngue sobe bilíngue, `--force` pareia
  timestamps diferentes por ordem inequívoca, `ttml`/`ambos` preservados.
- **Layout da tradução:** `lyrics_translation_layout=juntas` padrão (principal
  bilíngue, sem `LYRICS-<LANG>` duplicado; padrão de fato dos players) ou
  `separadas` opt-in (original + campo; nenhum player comum lê o campo,
  tradução invisível na maioria). Compat `lyrics_separate_translation`,
  layout vence. Sidecar `.lrc` juntas nos dois, TTML bilíngue próprio.
  `--force` migra com prova exata preservando alternativa/outro idioma/
  multivalor/word-sync só no campo; sem force não reescreve. Sem
  `UNSYNCEDLYRICS` novo; plano existente só sai com substituta sincronizada.
- **Existente incompleto:** `[INCOMPLETE]` retoma e renomeia sem
  duplicar; capa/letra/tags essenciais/ordenação completam sem
  rebaixar (retry inclusive); upgrade só abaixo do pedido e do
  catálogo, substituindo no lugar.
- **Engine de letras:** override de `LyricsEngine` acompanha a
  assinatura inteira do núcleo (`_deliver` inclusive
  `lyrics_separate_translation`/`forcar`); divergente quebra a
  entrega e a candidata some -- teste confere todo override.
- **Prioridade PT (master não lançada):** `lyrics_translation_lang` ausente
  = `pt-BR` (explícita preservada); hierarquia alvo humana > alvo
  automática opt-in > EN humana > monolíngue, com cascata reserva EN fora
  do alvo; es+en faz upgrade no `lyrics`/download, `--force` não rebaixa
  de nível e o `tags` sinaliza tradução fora do alvo sem mexer na letra.

## Validar

```sh
pip install -e ".[dev,video,keyring]" mypy "vulture>=2.11,<3" "ruff>=0.17.8"
pytest -q -p no:randomly
pytest --cov=tidal_dl
ruff check .
ruff format --check .
mypy tidal_dl
vulture
```

Testes usam Tidal falso (`tests/unit/fakes.py`, `scenario.py`) e nunca
tocam a rede; a camada HTTP é injetável. Cobertura com piso no
`pyproject.toml` (`fail_under = 80` na última sincronização) e meta no
`codecov.yml`: melhorar com teste de verdade, nunca baixar; upload só na
perna Linux + Python 3.12. Modelos em `docs/ci-colavel/` byte a byte com
`.github/workflows/` e sincronia de versão têm teste próprio. Warnings
próprios zerados: `filterwarnings` transforma warning próprio em erro,
não reintroduzir filtro para esconder causa.

## Ao entregar

Atualize esta skill se arquitetura/comando/comportamento mudar, o
[SKILL.md da raiz](../../SKILL.md) (seções afetadas + linha no registro),
[README](../../README.md) quando visível ao usuário, docs e fonte da wiki
em `docs/wiki/` sem publicar wiki antes do lançamento, e o
[CHANGELOG](../../CHANGELOG.md) em `[Unreleased]`. Merge e publicação
seguem os gates da skill compartilhada: merge só com tudo verde e devin
resolvido; tag/release/PyPI/wiki só com decisão do dono, núcleo primeiro,
corpo vazio e changelog automático integral (workflow reutilizável do
qobuz pinado por SHA).

- `--force` em todos os modos: sobrescreve pela config atual só com substituto válido; destrutivos exigem flag própria. Matriz completa em `docs/FORCE.md` (master não lançada; PyPI segue 0.6.1).

- Todas as chaves do `config.ini` explicadas em `docs/CONFIGURACAO.md` (inventário testado); no programa: `config show/get/set/completar/preferencias`.

- Versão 0.7.0 preparada na master em 2026-12-30, **não lançada** (sem tag/release/PyPI/wiki); PyPI segue 0.6.1.
