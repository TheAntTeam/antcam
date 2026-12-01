# AntCAM — Istruzioni per l'agente

Questo file è caricato automaticamente dall'agente (opencode / pi).

## 1. Scope del progetto

- Esiste **un solo prodotto attivo: `src/antcam_rc4/`**. Ogni riferimento a "AntCAM", "il progetto",
  "la RC" senza altra specifica indica RC4.
- Tutto il resto del repository è **legacy e non fa riferimento**: `src/antcam/`, `src/antcam_rc1/`,
  `src/antcam_rc2/`, `src/antcam_rc3/`, la cartella `tests/` della root, `docs/` della root,
  `pyproject.toml`/`uv.lock` della root, `test_section_debug2.py`, `simulation_demo.json`
  (destinazione: cartella `archive/`, vedi `PLAN_RC4_STABILIZATION.md` fase 2). Non leggerli, non modificarli, non usarli come modello per codice, test o decisioni,
  a meno che l'utente non lo chieda esplicitamente.
- Mappa di RC4:
  - codice: `src/antcam_rc4/src/antcam_rc4/`
    - `step_import.py` — import STEP attuale (OCP, **in dismissione**, vedi ADR-001)
    - `features/` — feature recognition deterministica da topologia B-rep
    - `toolpath/` — capability utensile, clearing, ordering, trocoidale, rest, finishing, engagement
    - `simulation/` — simulazione materiale con backend pluggable (`contracts.py`, `registry.py`)
    - `calculators/`, `tooling/`, `knowledge/` — feed/speed, registro utensili/usura, knowledge base
    - `ui/` — PySide6 + OpenGL (unico package autorizzato a importare Qt)
  - binding Rust/PyO3 del kernel: `src/antcam_rc4/bindings/solidcraft-py/` (modulo `antcam_solidcraft`)
  - kernel vendor: `src/antcam_rc4/third_party/` (checkout `solidcraft/` ignorato da git + `patches/` versionate)
  - test: `src/antcam_rc4/tests/`
  - script/prototipi: `src/antcam_rc4/tools/`
  - documentazione: `src/antcam_rc4/docs/`, `src/antcam_rc4/README.md`, README dei singoli package
  - config: `src/antcam_rc4/pyproject.toml`

## 2. Documentazione di riferimento

Consulta questi file prima di pianificare o implementare. Sono la fonte di verità per visione,
direttive, contratti e criteri di uscita:

- `src/antcam_rc4/docs/CAM_VISION_REPORT.md` — visione, direttive D1–D10, architettura target, roadmap A–G
- `src/antcam_rc4/docs/ADR-001-solidcraft-kernel.md` — kernel geometrico unico (SolidCraft), OCP rimosso
- `src/antcam_rc4/docs/TOOLPATH_ENGINE_PRINCIPLES.md` — motore toolpath clean-room
- `src/antcam_rc4/docs/PLAN_RC4_STABILIZATION.md` — piano di consolidamento corrente (priorità attuale)
- `src/antcam_rc4/docs/PLAN_FASE_3_TOOLPATH.md`, `PLAN_FASE_4_FEATURE_SIM_ADAPTIVE.md`,
  `PLAN_WEEK_2_FEATURE_RECOGNITION.md`, `PLAN_WEEK_3_HEIGHTFIELD.md` — piani di fase
- `src/antcam_rc4/src/antcam_rc4/*/README.md` — contratti dei singoli package

Se un documento è in contraddizione con il codice, segnalalo all'utente invece di scegliere da solo.

## 3. Direttive architetturali (non negoziabili)

- **Kernel unico**: il B-rep SolidCraft (`antcam_solidcraft`) è la verità geometrica. **Non aggiungere
  nuovo codice che dipende da OCP/cadquery**; l'uso esistente in `step_import.py` e nei test va solo migrato.
- **Core ↔ UI separati**: nessun modulo fuori da `ui/` importa `PySide6` (nemmeno con import lazy).
  Le CLI del core non aprono finestre: l'eventuale viewer va lanciato da un entry point UI.
- **Determinismo**: stessi input → stesso output; i risultati espongono `fingerprint()` dove previsto.
- **AI propositiva**: l'AI non genera mai G-code e non modifica direttamente il progetto;
  produce decisioni strutturate validate da kernel/simulazione.
- **Clean-room**: non copiare né tradurre codice CAM GPL/AGPL/LGPL. Librerie permissive (numpy, shapely) ok.
- **Modelli dati**: `@dataclass(frozen=True, slots=True)` come nel codice esistente (niente Pydantic in RC4).
- **Ogni numero ha una fonte**: parametri di taglio da calculator/knowledge, non costanti magiche.
- Mantieni lo stile esistente; non riformattare file non toccati dalla task corrente.

## 4. Ambiente

- Ambiente di sviluppo corrente: **Linux, shell bash**. Il codice deve restare cross-platform
  (usa `pathlib`, niente path hard-coded, niente dipendenze da shell specifiche).
- Lavora da `src/antcam_rc4/`. Virtualenv: `src/antcam_rc4/.venv/` (Python 3.13). Non esiste un venv nella root.
- Package manager: `uv`. Non creare altri venv e non installare pacchetti globalmente senza richiesta.
- **Attenzione (finché `PLAN_RC4_STABILIZATION.md` fase 1 non è chiusa)**:
  - `antcam_solidcraft` è installato *editable* nel venv ma **non è dichiarato** in `pyproject.toml`:
    `uv sync` lo rimuove. Non lanciare `uv sync` senza conferma dell'utente.
  - pytest/ruff/ty non sono nel venv: usa `uvx ruff ...`, `uvx ty check --python .venv ...` e per pytest
    un'installazione temporanea (`uv pip install --target /tmp/antcam_pt pytest` +
    `PYTHONPATH=/tmp/antcam_pt .venv/bin/python -m pytest ...`).
- Binding nativo: richiede `third_party/solidcraft` (SolidCraft v0.22.1) + `python tools/apply_solidcraft_patches.py`,
  poi build con maturin (vedi `bindings/solidcraft-py/README.md`). Non ricompilare senza richiesta.
- Test UI headless: `QT_QPA_PLATFORM=offscreen`.

## 5. Test e QA — quando lanciarli

- **NON lanciare l'intera suite dopo ogni modifica.** Lancia solo i test rilevanti
  (es. `pytest tests/test_features.py -k hole`).
- Suite completa, coverage, benchmark solo su richiesta esplicita dell'utente.
- Stesso principio per `ruff check`, `ruff format`, `ty check`: mirati ai file toccati.
- I prototipi in `tools/` producono PNG/JSON in `docs/`: non rigenerarli se non richiesto.

## 6. Git — divieto di commit/push/branch automatici

- **NON fare `git commit`, `git push`, `git branch`, `git checkout -b`, `git switch -c`, `git tag`,
  `git rm`, `git clean`, `git reset --hard` se non su esplicita richiesta dell'utente.**
- Puoi usare liberamente `git status`, `git diff`, `git log`, `git show` in sola lettura.
- Non aggiungere a git artefatti di build (`bindings/solidcraft-py/target/`, `dist/`, `*.so`, `.venv/`)
  né il checkout `third_party/solidcraft/`.

## 7. Altre note

- Dopo aver modificato `opencode.json` o file sotto `.opencode/`, ricorda all'utente di riavviare opencode.
- Risposte e documentazione in italiano, codice e identificatori in inglese, coerentemente con l'esistente.
