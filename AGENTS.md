# AntCAM — Istruzioni per l'agente

Questo file è caricato automaticamente dall'agente (opencode / pi).

## 1. Scope del progetto

- Esiste **un solo prodotto attivo: `src/antcam_rc4/`**. Ogni riferimento a "AntCAM", "il progetto",
  "la RC" senza altra specifica indica RC4.
- Tutto il codice legacy (package `antcam`, RC1, RC2, RC3, vecchi `tests/`, `docs/`, `pyproject.toml`
  della root) è in **`archive/`** e **non fa riferimento**. Non leggerlo, non modificarlo, non usarlo come
  modello per codice, test o decisioni, a meno che l'utente non lo chieda esplicitamente.
- La root del repository non è un package Python: contiene solo README, licenze, CI e config dell'agente.
- Mappa di RC4:
  - codice: `src/antcam_rc4/src/antcam_rc4/`
    - `geometry/` — unico accesso al kernel per l'import: `load_step` → `PartModel`/`PartBody` (B-rep + mesh + `tri_face`)
    - `part.py` — servizio `analyze_part`: import + feature recognition per body
    - `features/` — feature recognition deterministica da topologia B-rep
    - `toolpath/` — capability utensile, clearing, ordering, trocoidale, rest, finishing, engagement
    - `simulation/` — simulazione materiale (ADR-002): `heightfield` = verifica, `smooth_columns` = solo vista;
      `simulation/experimental/` = prototipi, vietato importarli dal codice di prodotto
    - `calculators/`, `tooling/`, `knowledge/` — feed/speed, registro utensili/usura, knowledge base
    - `ui/` — PySide6 + OpenGL (unico package autorizzato a importare Qt)
  - kernel geometrico Rust (workspace Cargo, codice AntCAM derivato da SolidCraft): `src/antcam_rc4/kernel/`
    - `crates/kernel`, `crates/geom` — B-rep, STEP, tessellazione, misure
    - `crates/py` — binding PyO3, modulo Python `antcam_solidcraft` (stub di tipi `antcam_solidcraft.pyi`)
    - `vendor/` — crate truck con fix locali
    - `PROVENANCE.md` — origine, licenze, registro delle modifiche AntCAM
  - test: `src/antcam_rc4/tests/` (file STEP di test in `tests/data/step/`)
  - script: `src/antcam_rc4/tools/` (prototipi di simulazione in `tools/prototypes/`)
  - documentazione: `src/antcam_rc4/docs/`, `src/antcam_rc4/README.md`, README dei singoli package
  - config: `src/antcam_rc4/pyproject.toml`, `src/antcam_rc4/kernel/Cargo.toml`

## 2. Documentazione di riferimento

Consulta questi file prima di pianificare o implementare. Sono la fonte di verità per visione,
direttive, contratti e criteri di uscita:

- `src/antcam_rc4/docs/CAM_VISION_REPORT.md` — visione, direttive D1–D10, architettura target, roadmap A–G
- `src/antcam_rc4/docs/ADR-001-solidcraft-kernel.md` — kernel geometrico unico, OCP rimosso
- `src/antcam_rc4/docs/ADR-002-simulation-backends.md` — backend di simulazione (verifica vs vista)
- `src/antcam_rc4/docs/STATUS.md` — stato dei moduli (aggiornalo quando cambi lo stato di un modulo)
- `src/antcam_rc4/docs/TOOLPATH_ENGINE_PRINCIPLES.md` — motore toolpath clean-room
- `src/antcam_rc4/docs/PLAN_RC4_STABILIZATION.md` — piano di consolidamento corrente (priorità attuale)
- `src/antcam_rc4/docs/PLAN_FASE_3_TOOLPATH.md`, `PLAN_FASE_4_FEATURE_SIM_ADAPTIVE.md`,
  `PLAN_WEEK_2_FEATURE_RECOGNITION.md`, `PLAN_WEEK_3_HEIGHTFIELD.md` — piani di fase
- `src/antcam_rc4/src/antcam_rc4/*/README.md` — contratti dei singoli package
- `src/antcam_rc4/kernel/PROVENANCE.md` — regole per modificare il kernel

Se un documento è in contraddizione con il codice, segnalalo all'utente invece di scegliere da solo.

## 3. Direttive architetturali (non negoziabili)

- **Kernel unico**: il B-rep del kernel in-tree (`antcam_solidcraft`) è la verità geometrica. **OpenCascade
  (OCP/cadquery) è vietato** nel codice e nelle dipendenze (guardia: `tests/test_no_opencascade.py`); unica
  eccezione gli script dev opzionali `tools/make_step_corpus.py` e `tools/step_import_bench.py --ocp`.
- I test leggono STEP versionati in `tests/data/step/`: non generare geometria a runtime.
- **Core ↔ UI separati**: nessun modulo fuori da `ui/` importa `PySide6` (nemmeno con import lazy).
  Le CLI del core non aprono finestre: l'eventuale viewer va lanciato da un entry point UI.
- **Determinismo**: stessi input → stesso output; i risultati espongono `fingerprint()` dove previsto.
- **AI propositiva**: l'AI non genera mai G-code e non modifica direttamente il progetto;
  produce decisioni strutturate validate da kernel/simulazione.
- **Clean-room**: non copiare né tradurre codice CAM GPL/AGPL/LGPL. Librerie permissive (numpy, shapely) ok.
- **Vettorizzato + GPU (vincolo forte, decisione utente)**: nel percorso caldo di simulazione/precompute **sono
  vietati** liste, tuple, dizionari, insiemi o altri oggetti Python la cui lunghezza cresce con la complessità
  del problema (numero di celle, colonne, facce, frame). Tutto deve essere vettorizzato con `numpy` (o `scipy`
  se necessario) e il calcolo deve usare la **GPU**. I container Python sono ammessi solo a dimensione costante
  (es. un piccolo elenco di mesh per frame).
- **Modelli dati**: `@dataclass(frozen=True, slots=True)` come nel codice esistente (niente Pydantic in RC4).
- **Ogni numero ha una fonte**: parametri di taglio da calculator/knowledge, non costanti magiche.
- Mantieni lo stile esistente; non riformattare file non toccati dalla task corrente.

## 4. Ambiente

- Ambiente di sviluppo corrente: **Linux, shell bash**. Il codice deve restare cross-platform
  (usa `pathlib`, niente path hard-coded, niente dipendenze da shell specifiche).
- Lavora da `src/antcam_rc4/`. Virtualenv: `src/antcam_rc4/.venv/` (Python 3.13). Non esiste un venv nella root.
- Package manager: `uv`. `uv sync` installa dipendenze e tool di sviluppo (gruppo `dev`: pytest, ruff, ty,
  pypdf) e **compila il binding del kernel** con maturin (serve Rust ≥ 1.95).
  Non creare altri venv e non installare pacchetti globalmente senza richiesta.
- Comandi QA (da `src/antcam_rc4/`): `uv run ruff check <file>`, `uv run ruff format <file>`,
  `uv run ty check <file>`, `QT_QPA_PLATFORM=offscreen uv run pytest tests/test_x.py -k ...`.
- Kernel Rust:
  - dopo modifiche a `kernel/` ricompila il binding: `uv sync --reinstall-package antcam-solidcraft`;
  - test Rust da `kernel/`: `cargo test --profile ci -p solidcraft-kernel -p solidcraft-geom`
    (~10 min: lanciali solo se hai toccato il kernel);
  - ogni modifica a file d'origine SolidCraft/truck va marcata `AntCAM:` e registrata in `kernel/PROVENANCE.md`;
  - se cambi l'API Python del binding aggiorna `kernel/crates/py/antcam_solidcraft.pyi`;
  - dopo modifiche a `kernel/Cargo.lock` rigenera `kernel/THIRD-PARTY.md` con `python tools/kernel_third_party.py`.
- Test UI headless: `QT_QPA_PLATFORM=offscreen`.

## 5. Test e QA — quando lanciarli

- **NON lanciare l'intera suite dopo ogni modifica.** Lancia solo i test rilevanti
  (es. `uv run pytest tests/test_features.py -k hole`).
- Suite completa, coverage, benchmark solo su richiesta esplicita dell'utente.
- Stesso principio per `ruff check`, `ruff format`, `ty check`: mirati ai file toccati.
- La CI (`.github/workflows/ci.yml`) esegue ruff, ty e pytest su tutto RC4; `kernel.yml` i test Rust
  quando cambia `kernel/`. Il codice deve restare verde su entrambe.
- I prototipi in `tools/prototypes/` producono PNG/JSON in `docs/reports/simulation/`: non rigenerarli se non richiesto.
- Le metriche di simulazione usate per decisioni o warning devono venire dal backend `heightfield` (ADR-002).
- Nuovi backend di produzione devono passare `tests/test_backend_contract.py`; le guardie architetturali
  sono in `tests/test_architecture.py` e `tests/test_no_opencascade.py`.

## 6. Git — divieto di commit/push/branch automatici

- **NON fare `git commit`, `git push`, `git branch`, `git checkout -b`, `git switch -c`, `git tag`,
  `git rm`, `git clean`, `git reset --hard` se non su esplicita richiesta dell'utente.**
- Puoi usare liberamente `git status`, `git diff`, `git log`, `git show` in sola lettura.
- Non aggiungere a git artefatti di build (`kernel/target/`, `dist/`, `*.so`, `.venv/`).

## 7. Altre note

- Dopo aver modificato `opencode.json` o file sotto `.opencode/`, ricorda all'utente di riavviare opencode.
- Risposte e documentazione in italiano, codice e identificatori in inglese, coerentemente con l'esistente.
