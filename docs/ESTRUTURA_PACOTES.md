# Estrutura dos pacotes

O código-fonte fica agrupado por domínio dentro de `tidal_dl/`:

- `api/`: clientes v1/v2, autenticação, modelos e testes manuais da API.
- `apple/`: importação e resolução de dados da Apple Music.
- `auxiliares/`: diagnóstico, atualização, fila, eventos, aviso de demora (`demora.py`, ponte/reserva do ultra-core) e utilitários.
- `biblioteca/`: banco local, organização, histórico e revisão da biblioteca.
- `cli/`: comandos, argumentos e inicialização do terminal.
- `compatibilidade/`: resolução central dos imports legados.
- `configuracao/`: caminhos, perfis, padrões e configurações.
- `downloads/`: HLS, fMP4, armazenamento e downloader.
- `letras/`: busca, tradução e gravação de letras.
- `nucleo/`: orquestração principal e exceções do programa.
- `playlists/`: importação, sincronização e leitura de playlists.
- `rede/`: HTTP (`net.py`: cliente, retry/429, proxy) e limite de banda (`__init__.py`).
- `tags/`: metadados, qualidade e tags retroativas.
- `ui/`: interface de terminal, busca e componentes visuais.

Na raiz de `tidal_dl/` ficam apenas `__init__.py` e `__main__.py`. Novos
imports internos devem usar os caminhos por domínio. Imports antigos continuam
resolvidos pelo mecanismo único em `compatibilidade/imports_legados.py`, sem
arquivos-fachada espalhados pela raiz.

Os metadados de empacotamento e os arquivos que ferramentas esperam na raiz do
repositório — como `pyproject.toml`, `README.md`, `LICENSE` e `.github/` —
permanecem nos locais convencionais.
