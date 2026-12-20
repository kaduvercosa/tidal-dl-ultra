# Cliente experimental da API TIDAL v2

O cliente `tidal_dl.api_v2.TidalAPIV2` compartilha a sessão autenticada e o
refresh de token do cliente v1, usa a base `https://openapi.tidal.com/v2` e
preserva documentos `application/vnd.api+json` sem convertê-los ainda para os
modelos v1 `Album` e `Track`. O fluxo normal continua usando v1 para catálogo
e playback; quando falta gênero, leituras GET v2 completam essa metadata.
Somente `dl --api-v2-download` testa o manifesto v2 de uma faixa.

## Endpoints desta etapa

- `GET /searchResults` com `filter[query]` e `includeLinkage=albums,tracks`;
- `GET /albums/{id}` e `GET /tracks/{id}`;
- `GET /albums/{id}/relationships/genres` e
  `GET /tracks/{id}/relationships/genres`, incluindo `?include=genres`;
- `GET /genres?filter[id]=...` quando o relacionamento não inclui os recursos;
- `GET /userCollections/{user_id}/relationships/{albums|tracks|artists}` para ler favoritos;
- `GET /playlists` e `GET /playlists/{id}/relationships/items` para playlists e itens;
- `GET /trackManifests/{id}` com `usage=DOWNLOAD`, apenas no opt-in de faixa única.

As leituras de metadados também estão organizadas em namespaces compatíveis com
o padrão do SDK `qobuz_tidal_api_client`: `api.catalog` concentra busca, álbum,
faixa e gêneros; `api.favorites` lê álbuns, faixas e artistas favoritos; e
`api.playlists` lista playlists, consulta uma playlist e lê seus itens. Os
métodos anteriores de catálogo no objeto `TidalAPIV2` continuam disponíveis
como aliases para compatibilidade. As operações de coleções usam somente GET;
para percorrer páginas, passe o `cursor` recebido em `api.favorites.next_cursor`
ou `api.playlists.next_cursor` à próxima chamada. Não há nesta etapa métodos
para adicionar/remover favoritos ou editar playlists.

O OpenAPI atual limita a busca a 1–256 caracteres. Para a busca com OAuth PKCE,
a especificação lista os escopos `r_usr` e `search.read`; o acesso efetivo
também depende do app e do nível concedido pela TIDAL. Os endpoints de álbum e
faixa retornam recursos JSON:API com `id`, `type`, `attributes`,
`relationships`, `links` e, quando presente, `included`.
Para gênero, o cliente lê `relationships.genres` e os recursos `genres` em
`included`, usando `attributes.genreName`; se os recursos não vierem incluídos,
consulta `/genres` pelos IDs relacionados. O gênero já informado pela v1 ou
um valor válido no arquivo tem prioridade. Apple Music é fallback apenas quando
v1/v2 não fornecem gênero. Essa consulta de catálogo é independente do manifesto
de áudio e continua funcionando quando a faixa não pode ser baixada por DRM.
O manifesto v2 exige o nível de acesso `THIRD_PARTY`; para OAuth PKCE, a
especificação lista os escopos `playback` e `r_usr`. Se o serviço responder
403, o app precisa receber esse acesso; marcar `playback` no painel não garante,
por si só, o tier. A permissão efetiva só é confirmada ao chamar o endpoint.

## Testes locais sem conta ou rede

Os testes usam o backend HTTP falso do projeto:

```sh
pytest -q tests/unit/test_api_v2.py
```

Eles verificam endpoint, método GET, país, bearer token, tipo de conteúdo,
normalização JSON:API, relação e cache de gêneros, validação de query/ID,
refresh após 401, adaptação do manifesto DASH ao pipeline atual, bloqueio de
DRM e erro de acesso insuficiente.
Nenhum teste unitário acessa a TIDAL nem baixa mídia.

## Smoke test com uma conta real

Depois de configurar e registrar o app de desenvolvedor, salvar um login local
emitido por esse app e habilitar os escopos exigidos pela TIDAL, rode:

```sh
python -m tidal_dl.api.api_v2_smoke --query "nome de um artista"
```

O comando faz uma busca e, se receber IDs, lê o primeiro álbum e a primeira
faixa encontrados; as chamadas de catálogo são somente GET. Se o token expirar,
o cliente pode fazer o POST normal de renovação OAuth, sem alterar dados da
conta. O smoke test não baixa mídia, não altera favoritos ou playlists e não
imprime tokens. O login com app próprio usa as variáveis documentadas na seção
de login do README; nunca coloque o client secret no repositório nem compartilhe
o valor no chat. Se o checkout ainda não tem suporte ao redirect OAuth
personalizado do app, o login salvo precisa ter os escopos v2 necessários antes
de executar o smoke test.

Se a TIDAL responder 401/403, confirme o app, o nível de acesso e os escopos no
painel; não trate isso como falha de parsing. Se a busca retornar sem IDs,
escolha outro termo. O smoke test confirma o contrato de leitura para a conta
usada, não a migração de playback.

## Testar um download v2 de uma faixa

Após registrar o callback, configurar o app próprio e autenticar novamente,
use uma URL de faixa que sua conta possa reproduzir:

```sh
python3 -m tidal_dl dl --api-v2-download "https://tidal.com/browse/track/ID"
```

O opt-in aceita uma única URL de faixa; rejeita álbuns, playlists e filas. Ele
pede um manifesto DASH com `usage=DOWNLOAD` e reaproveita o parser/remuxer
existente. O fluxo normal continua em v1. Manifestos com DRM não são baixados;
se a TIDAL responder 403, confirme o tier `THIRD_PARTY` do app. A execução real
depende da conta e não foi testada nos testes unitários.

## Ainda fora do escopo

Vídeos, playback de catálogo e downloads sem o opt-in continuam em v1.
`/videoManifests/{id}` não está integrado; o flag v2 não muda o fluxo normal
do programa. Favoritos e playlists têm agora operações de leitura na v2, mas
nenhuma escrita/sincronização foi adicionada.

Especificação: [TIDAL API OpenAPI](https://tidal-music.github.io/tidal-api-reference/tidal-api-oas.json).
