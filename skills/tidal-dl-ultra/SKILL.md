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
- **Vídeo e mix**: `--so-videos`/`--sem-videos`, vídeo TS vira MP4 com
  remux em Python puro sem ffmpeg, URL de mix (`tidal.com/mix/<id>` e
  `browse/mix`) baixa como coleção com faixas e vídeos na ordem, numeração
  geral no Atalho e organização própria sem misturar com playlist
  homônima. Somente streams sem criptografia de áudio; HLS de vídeo com
  AES-128 é o mecanismo padrão do formato com chave do manifesto da sessão
  autenticada, não DRM a contornar.
- **Canvas/capa animada** é opt-in (`animated_cover=false` por padrão,
  `canvas.mp4` uma vez por álbum, nunca sobrescreve); capa estática segue
  a cadeia comum com reaproveitamento por álbum/playlist/faixa.
- **API v2 experimental** é somente leitura e separada
  ([docs/TIDAL_API_V2.md](../../docs/TIDAL_API_V2.md)): não promover a
  caminho principal sem prova com conta real.
- **Linha viva da etapa**: desenho aprovado em vídeo (referência
  deezer PR #46, idêntico ao qobuz): viva desde o início da etapa
  (capa/letra/áudio/vídeo, provedor/tempo, spinner ASCII, flush),
  só sai substituída pela próxima permanente e repõe embaixo se a
  etapa continua; sem índice/título duplicados, paralelo agregada
  única mais antiga/travada + só `N esperas` (modo/vaga são fundo),
  sequencial barra tqdm própria + viva abaixo sem postfix;
  `· sem resposta` ~18 s, timeout de fonte `· trocando de
  provedor` 3 s; quebra pela guia em 79/60/48/40/37 sem cortar
  etapa/provedor/tempo/qualidade (CJK/combinantes/emoji, várias
  linhas físicas apagadas sem fantasma); Qualidade nos dois modos,
  sem ramo Capa; capa primeiro/acima do booklet preservados;
  rótulo accent só até `:`; Atalho/JSON/quiet limpos, pipe/log uma
  permanente curta única aos 30 s (60 quiet), sem
  fechamento/resumo `Espera longa`. Vigia é cópia local
  (`auxiliares/demora.py`) sobre ultra-core publicado 0.10.6, sem
  depender de API nova do núcleo; a-Shell é terminal vivo mesmo
  sem stderr TTY (exceção iOS, sem arquivo regular).
- **Canário** igual ao do qobuz, sem pedir `user_id`/`access_token`:
  caminho padrão sem conta nem secrets de sessão, camada com sessão
  opcional que pula sem sessão; nunca imprimir token.

## Validar

```sh
pip install -e ".[dev,video,keyring]" mypy "vulture>=2.11" "ruff>=0.17.8"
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
