# `--force` em todos os modos

Critério: `--force` sobrescreve/completa pela configuração atual somente
com substituto válido. Nunca apaga valor existente com vazio, nunca
rebaixa sem substituto válido e nunca substitui flag destrutiva própria
(`--apagar`, `--mover`, `--yes`, `--undo-force`). `--dry-run`/`--simular`
não gravam; `--json`/`--quiet`/Atalho mantêm o contrato de saída.
Repetir é idempotente no resultado.

| Comando/modo | Antes | Condizia? | Correção |
|---|---|---|---|
| `dl`/`search`/`interactive`/`lucky` | sem `--force`; existente pulado | Não | `--force` ignora banco/existente, baixa p/ staging e só publica substituindo após sucesso; capa/canvas/booklet reaplicados com substituto válido |
| fila (`@fila`, `fila baixar`, item guardado, delegado) | sem `--force` | Não | flag da rodada e do item propagam ao delegado; Atalho só resumo |
| `retry` (fila e sentinela) | sem `--force` | Não | `--force` nos falhos, mesmo critério |
| `sync-playlist`/`sync-favorites`/`import-playlist` | sem `--force` no download | Não | `--force` no download interno; remoção segue exigindo `--yes` |
| `tags` | só `--force-covers` | Parcial | `--force` reaplica tags/capa/letra pela config atual e inclui `--force-covers`; vazio/manual não apaga |
| `lyrics` | `--force` substituía | Sim | mantido; converte TTML/campo/word-sync p/ LRC linha por linha no padrão e migra o layout da tradução (juntas remove só duplicata exata do campo; separadas tira a tradução da principal), preservando alternativa/outro idioma/multivalor |
| `organize` | reaplicava sem flag | Parcial | `--force` explícito; destino ocupado nunca sobrescreve |
| `duplicates` | sem `--force` | Parcial | `--force` reexamina; mover continua exigindo `--mover` |
| `cleanup` | `--force` só throttle | Sim | mantido; apagar continua exigindo `--apagar` |
| `scan`/`library-scan` | `--rescan` | Parcial | `--force` = `--rescan` |
| `library` | `--fix` | Parcial | `--force` = `--fix`; não apaga catálogo |
| `config` | reset com confirmação/`--yes` | Parcial | `config reset --force` sem confirmação; demais ações inalteradas |
| `login` | flag de método substituía; sem flag perguntava manter | Parcial | `--force` ignora sessão salva e força login novo |
| `inspect`/`stats`/`user` | leitura | Sim | sem sobrescrita; nenhum `--force` inventado |
| `doctor` | `--fix` | Parcial | `--force` = `--fix` (só correções seguras) |
| `watch`/`lyrics --watch` | letras sempre `force=False` | Não | `--force` substitui letras dos arquivos observados |
| `update` | em dia = nada | Parcial | `--force` reinstala a atual, ainda com confirmação ou `-y` |
| `export-playlist` | `--force` substituía saída | Sim | mantido |
| `completion`/`hooks`/`help`/`sync-db`/`artists` | leitura/geração | Sim | sem destino sobrescrevível; nenhum `--force` inventado |

Evidência: `tests/unit/test_force_todos_modos.py` (parser de todos os
comandos aplicáveis, sessão fora do config.ini, publicação só com
substituto válido, capa atômica, destrutivos atrás da flag própria),
mais as suítes de letras/tags/existente para conversão e preservação.
