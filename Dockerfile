FROM python:3.12-slim

# ffmpeg: remux/verificação/inspect. libchromaprint-tools: fornece o `fpcalc`
# usado pelo extra `duplicates` (pyacoustid) no --find-duplicates.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libchromaprint-tools \
    && rm -rf /var/lib/apt/lists/*

# Instala a partir de uma pasta temporária e apaga o código-fonte depois: o
# pacote fica no site-packages e a imagem não carrega .git, testes nem caches
# (ver .dockerignore).
WORKDIR /src
COPY . /src
RUN pip install --no-cache-dir ".[all]" \
    && rm -rf /src

# Config e credenciais ficam em /config/tidal-dl (volume).
ENV CONFIG_DIR=/config

# A pasta de downloads padrão é relativa ("TidalDownloads"), então o diretório
# de trabalho precisa ser o volume /downloads; do contrário os arquivos iam
# parar dentro do contêiner e se perdiam. No host: ./downloads/TidalDownloads.
WORKDIR /downloads
VOLUME ["/config", "/downloads"]

ENTRYPOINT ["tidal-dl"]
