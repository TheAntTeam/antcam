# archive — codice e documenti legacy

Questa cartella conserva le versioni precedenti di AntCAM. **Non è mantenuta, non è testata e non è
riferimento** per lo sviluppo: il prodotto attivo è `src/antcam_rc4/`.

| Percorso | Contenuto |
|---|---|
| `antcam/` | package `antcam` originale (ex `src/antcam/`) |
| `antcam_rc1/` | release candidate 1 (ex `src/antcam_rc1/`) |
| `antcam_rc2/` | release candidate 2 (ex `src/antcam_rc2/`): CAM 2.5D con UI PySide6, OCP, simulatore voxel |
| `antcam_rc3/` | solo `PLAN.md`: analisi critica di RC2 e proposta AI-centric che ha portato a RC4 |
| `root/` | file di root del package legacy: `pyproject.toml`, `uv.lock`, `tests/`, `docs/` (mkdocs), `CHANGELOG/`, `README.md`, script sparsi |
| `opencode-plans/` | piani dell'agente opencode riferiti a RC2 |

Spostati qui con `git mv` (la storia dei file resta consultabile con `git log --follow`).
Il codice archiviato è escluso da lint, type check, test e CI.
