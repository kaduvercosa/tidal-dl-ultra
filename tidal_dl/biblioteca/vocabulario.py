"""Vocabulário do Tidal dentro da biblioteca compartilhada (ultra-core).

Fase 3 do núcleo compartilhado: catálogo (``library.db``), banco de dedup,
sentinela, nomes e scan vivem em ``ultra_core.biblioteca`` e são os mesmos
do qobuz-dl-ultra; o que é só do Tidal entra como ``VocabularioBiblioteca``
(``source``, chave de ID de tag e nome do arquivo de dedup). Os módulos
históricos (``library_db``, ``db``, ``sentinel``, ``library_scan``) viraram
shims que reexportam o núcleo já parametrizado com este vocabulário, para
as chamadas existentes continuarem iguais.
"""

from __future__ import annotations

from ultra_core.biblioteca import VocabularioBiblioteca

VOCABULARIO_BIBLIOTECA = VocabularioBiblioteca(
    source="tidal",
    chaves_id_album=("TIDALALBUMID",),
    nome_arquivo_dedup="tidal_dl.db",
)

__all__ = ["VOCABULARIO_BIBLIOTECA"]
