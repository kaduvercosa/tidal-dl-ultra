# Cliente experimental da API TIDAL v2

O cliente `tidal_dl.api_v2.TidalAPIV2` é somente de leitura e não é usado pelo
downloader. Ele compartilha a sessão autenticada e o refresh de token do cliente
v1, mas envia as requisições à base `https://openapi.tidal.com/v2` e preserva
os documentos `application/vnd.api+json` sem convertê-los ainda para os modelos
v1 `Album` e `Track`.

## Endpoints desta etapa

- `GET /searchResults` com `filter[query]` e `includeLinkage=albums,tracks`;
- `GET /albums/{id}`;
- `GET /tracks/{id}`.

O OpenAPI atual limita a busca a 1–256 caracteres. Para a busca com OAuth PKCE,
a especificação lista os escopos `r_usr` e `search.read`; o acesso efetivo
também depende do app e do nível concedido pela TIDAL. Os endpoints de álbum e
faixa retornam recursos JSON:API com `id`, `type`, `attributes`,
`relationships`, `links` e, quando presente, `included`.

## Testes locais sem conta ou rede

Os testes usam o backend HTTP falso do projeto:

```sh
pytest -q tests/unit/test_api_v2.py
```

Eles verificam endpoint, método GET, país, bearer token, tipo de conteúdo,
normalização do envelope JSON:API, validação de query/ID e repetição após 401
com refresh. Nenhum teste unitário acessa a TIDAL.

## Smoke test com uma conta real

Depois de configurar e registrar o app de desenvolvedor, salvar um login local
emitido por esse app e habilitar os escopos exigidos pela TIDAL, rode:

```sh
python -m tidal_dl.api_v2_smoke --query "nome de um artista"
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

## Fora do escopo

Downloads e chamadas `playbackinfopostpaywall` continuam em v1. Esta etapa não
usa `/trackManifests/{id}` ou `/videoManifests/{id}`, não migra escrita de
playlists/favoritos e não altera o fluxo normal do programa. Esses caminhos
precisam de testes próprios antes de qualquer troca.

Especificação: [TIDAL API OpenAPI](https://tidal-music.github.io/tidal-api-reference/tidal-api-oas.json).
