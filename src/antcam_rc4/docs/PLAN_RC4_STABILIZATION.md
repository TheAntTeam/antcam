# Piano RC4 — Stabilizzazione e consolidamento

> Stato: **approvato**; fasi 1–4 completate il 2026-12-01 (vedi §5 *Avanzamento*).
> Scopo: chiudere i problemi strutturali di RC4 prima di proseguire la roadmap
> (Fase B — 2.5D CAM di `CAM_VISION_REPORT.md`).
> Decisione di contesto: **RC4 è l'unico prodotto**; RC1/RC2/RC3 e il package `antcam` legacy
> non sono più riferimento.

---

## 0. Sintesi

| # | Problema | Gravità | Fase |
|---|---|---|---|
| P1 | RC4 non è versionata e non è riproducibile da un checkout pulito | **bloccante** | 1 |
| P2 | Configurazione agente/CI/root ancora orientata alle RC precedenti | alta | 2 |
| P3 | Doppio kernel: UI su OCP, feature su SolidCraft | **alta** (viola ADR-001) | 3 |
| P4 | Documentazione di stato non allineata al codice | media | 2 |
| P5 | `simulation/` frammentata in prototipi e backend concorrenti | media | 4 |
| P6 | Nessuna catena end-to-end STEP → feature → toolpath → sim → G-code | **alta** (valore prodotto) | 5 |

Ordine: **1 → 2 → (3 ∥ 4) → 5**. La fase 1 è prerequisito di tutto: senza storia git e build
riproducibile ogni altra modifica è a rischio.

---

## 1. Analisi dettagliata

### P1 — Versionamento e riproducibilità

Evidenze raccolte:

- `git status`: `src/antcam_rc4/` e `src/antcam_rc3/` sono **untracked**. `git add -n` su RC4 elenca
  200 file (~5,3 MB, quasi tutti PNG in `docs/`). Tutto il lavoro RC4 non ha storia né backup.
- `third_party/solidcraft/` **non è presente** sul disco: il binding non è ricompilabile.
  L'unico artefatto è la wheel in `bindings/solidcraft-py/dist/` (ignorata da git) e la copia
  installata *editable* nel venv.
- `antcam_solidcraft` **non è dichiarato** in `pyproject.toml` né in `uv.lock`:
  un `uv sync` lo rimuove dal venv. I test feature usano `pytest.importorskip("antcam_solidcraft")`,
  quindi in quel caso vengono **saltati in silenzio** invece di fallire.
- Il venv RC4 **non contiene pytest, ruff, ty** (i `.pyc` di pytest 9.2 in `tests/__pycache__`
  indicano che c'erano: probabilmente rimossi da un `uv sync`). Non esiste un dependency-group `dev`.
- `pyproject.toml` di RC4 non ha `[tool.pytest.ini_options]`: pytest risale alla root e usa la
  config legacy (`addopts = ["--ignore=src/antcam_rc2"]`, rootdir = repo).
- CI (`.github/workflows/ci.yml`) testa il package legacy `antcam` su Python 3.12–3.14;
  RC4 richiede ≥3.13 e non è mai eseguita in CI.
- QA attuale (misurato): `ruff check` **pulito**; `ruff format --check` → **49 file da riformattare**;
  `ty check src` → **28 diagnostiche** (13 dovute agli stub OCP, ~15 reali: protocollo
  `ToolProfile` vs `RevolvedToolProfile` in `simulation/demo.py` e `ui/simulation_viewer.py`,
  `Optional` non gestiti, tuple `int`/`float` in `features/classify.py`, `features/holes.py`,
  `simulation/local_shell.py`, `simulation/local_smooth.py`, `tooling/store.py`).
- 126 test raccolti; la suite non è stata eseguita in questa analisi (policy: solo su richiesta).

Rischio: perdita di lavoro, impossibilità di ricostruire il binding, regressioni invisibili.

### P2 — Configurazione orientata alle RC precedenti

- `AGENTS.md` puntava a RC2 e a Windows/cmd (**già aggiornato** per RC4).
- `opencode.json` carica ancora come istruzioni `src/antcam_rc2/PLAN*.md`, `README.md`, ecc. e
  imposta `"shell": "cmd.exe"`: l'agente opencode riceve contesto RC2 in contraddizione con AGENTS.md.
- `.opencode/plans/fix_scene_origin.md` riguarda RC2.
- Root: `pyproject.toml`/`uv.lock` del package legacy `antcam`, `tests/` legacy, `docs/` legacy (mkdocs),
  file sparsi `test_section_debug2.py`, `simulation_demo.json` (output di `antcam-sim`).

### P3 — Doppio kernel geometrico

- `step_import.py` (315 righe) usa OCP (`STEPControl_Reader`, `BRepMesh_IncrementalMesh`) e produce
  `StepModel`/`MeshBody` **senza** `tri_face` né riferimento al B-rep.
- `ui/main_window.py` e `ui/viewer.py` usano solo `step_import` → **ciò che l'utente vede è OCP**.
- `features/` lavora sul `Body` SolidCraft (tipizzato `Any`), ma **la UI non esegue mai la feature
  recognition**: le feature esistono solo nei test.
- I test `test_step_import.py` e `test_features.py` (8 casi) **generano gli STEP a runtime con OCP**
  (`BRepPrimAPI_MakeBox`, `BRepAlgoAPI_Cut`, cono, toro…). Rimuovere OCP richiede prima un
  corpus di STEP versionato.
- Il binding espone già tutto il necessario alla migrazione: `MeshPy.positions/normals/triangles/tri_face`,
  `edges`, `edge_faces`, `face_edges`, `TopologyPy.faces/edges`, `StepDocumentReader` incrementale.
- Costo attuale: OCP + VTK + matplotlib ≈ 1,1 GB nel venv (ADR-001); 13 diagnostiche `ty` da stub OCP.

### P4 — Documentazione di stato disallineata

- `CAM_VISION_REPORT.md` §11 indica *da costruire* feature recognition, heightfield, simulazione
  integrata: esistono già (almeno come prototipo).
- `README.md` → sezione *Struttura* non elenca `toolpath/`.
- `PLAN_WEEK_3_HEIGHTFIELD.md` propone un layout (`models.py`, `heightfield.py`, `removal.py`…)
  diverso da quello reale (`contracts.py`, `backends/`, `registry.py`).
- Tre documenti indicano tre backend "scelti" diversi (vedi P5).
- Non esiste un indice dei documenti né un'indicazione di quali piani sono chiusi/superati.
- Report e immagini di prototipo (≈60 file) sono mescolati con ADR e piani in `docs/`.

### P5 — `simulation/` frammentata

Misure: `simulation/` = **5.985 righe** in 23 file; `tools/` = 2.848 righe di script prototipo.

Percorso realmente usato dal prodotto:

```text
ui/simulation_viewer → simulation.demo → backends.smooth_columns → local_corridor, local_smooth
                     → simulation.render (→ local_smooth, mesh) → simulation.timeline
```

- **Tre backend registrati** (`heightfield`, `prism_mesh`, `smooth_columns`) e **tre documenti con tre
  scelte diverse**: `PLAN_WEEK_3` → heightfield; `PRISM_MESH_PARETO` → quadtree + prismi;
  `SIMULATION_SMOOTH_DEMO` → smooth_columns "attivo". Nessun ADR.
- **Sei moduli prototipo** fuori dal percorso prodotto ma esportati da `simulation/__init__.py`
  come API pubblica: `local_columns`, `local_columns_z`, `local_shell`, `layered`, `planar`,
  `swept_tube` (~1.500 righe).
- Violazione dei confini: `simulation/cli.py` importa `antcam_rc4.ui.simulation_viewer` (import lazy).
- Contratti divergenti: `demo.py` passa `RevolvedToolProfile` dove il backend si aspetta `ToolProfile`.
- `demo.py` (core) dipende da `calculators.presets` e `features.models` ed è la sorgente dati della UI.

### P6 — Nessuna catena end-to-end

I moduli sono isole:

```text
STEP ──(OCP)──> viewer                      (UI)
STEP ──(SolidCraft)──> features ──> ∅        (solo test)
         ∅ ──> toolpath (loop 2D, senza Z) ──> ∅
demo (move scritte a mano) ──> simulation ──> UI tab Simulation
```

Mancano:

- modello di dominio **Job/Stock/WCS/Machine/Operation** (in RC4 non esiste);
- **planner** FeatureGraph → operazioni/utensili/parametri;
- **adattatore 2D → 3D**: `ClearingLoop` (punti 2D) → step-down, ingressi, link, retract → `Move`;
- **validazione** (gate duri) basata sulla simulazione;
- **post-processor** e G-code;
- integrazione UI (feature visibili, piano, simulazione del pezzo reale, export).

---

## 2. Piano

Le stime sono indicative (giorni/persona di sviluppo assistito).

### Fase 1 — Messa in sicurezza e riproducibilità (1–2 g)

1.1 **Snapshot git** (richiede autorizzazione esplicita dell'utente)
- Commit di `src/antcam_rc4/` così com'è, su branch dedicato, prima di qualunque refactor.
- Tag sullo stato legacy (es. `legacy-final`) per poter eliminare RC1–RC3 senza perderle (vedi Fase 2).

1.2 **Kernel geometrico in-tree (decisione D3: distacco da SolidCraft)**

Il kernel diventa codice AntCAM, versionato nel repo; SolidCraft resta solo come provenienza.
Verificato in prova (`/tmp`): il sottoinsieme sotto compila e il binding compila contro di esso
**senza modifiche al codice** (`cargo check` OK, patch `edge_circles` applicata pulita su `72ad638`).

Contenuto importato da SolidCraft `v0.22.1` (`72ad6383ef7f7b6dae73cf8c81324ca60f81f9a2`), ~7 MB, ~139k righe Rust:

```text
src/antcam_rc4/kernel/                 # workspace Cargo unico
├── Cargo.toml / Cargo.lock
├── LICENSE-MIT, LICENSE-APACHE, NOTICE  # originali + sezione AntCAM
├── PROVENANCE.md                      # base upstream, commit, file modificati, data
├── crates/kernel/                     # ex solidcraft-kernel (~94k righe)
├── crates/geom/                       # ex solidcraft-geom
├── crates/py/                         # ex bindings/solidcraft-py (PyO3)
└── vendor/truck-{geometry,shapeops,stepio,meshalgo}, matext4cgmath  # Apache-2.0, RICOS
```

Sequenza di commit (per audit della provenienza):
1. import **pristine** del sottoinsieme upstream, byte-identico;
2. applicazione della patch `edge_circles` (diventa storia git, non più file `.patch`);
3. ristrutturazione: workspace unico con il binding, rimozione di `third_party/`,
   `tools/apply_solidcraft_patches.py`, voci `.gitignore` e istruzioni di bootstrap;
4. (separato, opzionale) rinomina crate `antcam-kernel`/`antcam-geom` e modulo Python
   `antcam_solidcraft` → `antcam_kernel`.

Obblighi di licenza (MIT OR Apache-2.0; truck Apache-2.0): conservare testi di licenza, `NOTICE`
e copyright; marcare i file modificati (convenzione `AntCAM:` nei commenti, come `SolidCraft:` upstream);
elencare le modifiche in `PROVENANCE.md`; licenze delle dipendenze crates.io (truck-modeling,
truck-topology, …) in `THIRD-PARTY-LICENSES` generato con `cargo about`/`cargo deny`.

Politica dopo il distacco: nessun sync automatico; eventuali fix upstream si portano a mano come
cherry-pick documentati in `PROVENANCE.md`. Nessuna potatura del kernel all'import: si pota solo
dopo aver misurato cosa usa AntCAM, con i test del kernel come rete di sicurezza.

1.3 **Dipendenze dichiarate**
- `antcam-solidcraft` come dipendenza di `antcam-rc4` con
  `[tool.uv.sources] antcam-solidcraft = { path = "kernel/crates/py", editable = true }`
  (build via maturin, richiede toolchain Rust ≥1.95).
- `[dependency-groups] dev = ["pytest", "pytest-qt"(opz.), "ruff", "ty", "maturin"]`.
- `[tool.pytest.ini_options]` in RC4: `testpaths = ["tests"]`, marker `gui`, `kernel`, `slow`, `experimental`.
- Sostituire `importorskip("antcam_solidcraft")` con import diretto: il kernel è obbligatorio.

1.4 **QA baseline**
- Un commit dedicato solo a `ruff format` (49 file) per tenere puliti i diff successivi.
- Correggere le ~15 diagnostiche `ty` reali; quelle OCP spariscono con la Fase 3.
- `ty.toml` in RC4.

1.5 **CI per RC4**
- Nuovo workflow: lint (ruff check + format), type (ty), test (Python 3.13, Rust toolchain + cache
  cargo, build binding, `QT_QPA_PLATFORM=offscreen`).
- Disattivare i job legacy.

**Uscita**: da un clone pulito `bootstrap` + `uv sync` + `pytest` passano in locale e in CI, senza skip
dovuti a dipendenze mancanti.

### Fase 2 — Igiene di repository e documentazione (0,5–1 g, parallelizzabile)

2.1 **Legacy → `archive/`** (decisione D2): con `git mv` spostare in `archive/` `src/antcam`,
`src/antcam_rc1..3`, `tests/` root, `docs/` root, file sparsi e il `pyproject.toml`/`uv.lock` legacy
(la root non è più un package Python). `archive/README.md` spiega cosa contiene; `archive/` escluso
da ruff, ty, pytest e CI.

2.2 **Layout** (decisione D1): RC4 **resta in `src/antcam_rc4/`**. La root contiene solo file di
repository (README, licenze, CI, AGENTS.md); i tool vanno lanciati da `src/antcam_rc4/`.

2.3 **Config agente**: aggiornare `opencode.json` (instructions → `AGENTS.md`,
`src/antcam_rc4/docs/CAM_VISION_REPORT.md`, `ADR-*.md`, questo piano; rimuovere `"shell": "cmd.exe"`
se lo sviluppo resta su Linux — decisione D7); archiviare `.opencode/plans/fix_scene_origin.md`.

2.4 **Documentazione**
- `docs/README.md`: indice con stato di ogni documento (attivo / completato / superato).
- `docs/STATUS.md`: unica matrice di stato *modulo → maturità (prototipo/integrato/prodotto) → test →
  doc*. `CAM_VISION_REPORT.md` §11 diventa un link a STATUS (la visione non deve tracciare lo stato).
- Header "Superato da …" su `PLAN_WEEK_3_HEIGHTFIELD.md` e `reports/simulation/PRISM_MESH_PARETO.md` dopo l'ADR-002.
- Report e immagini di prototipo in `docs/reports/<area>/`; policy sui PNG (decisione D6).
- README: aggiungere `toolpath/`, comandi bash + cmd allineati.

**Uscita**: nessun documento attivo contraddice il codice; un nuovo contributor trova lo stato in un solo file.

### Fase 3 — Kernel unico SolidCraft, rimozione OCP (3–5 g)

3.1 **Corpus STEP versionato** — `tests/data/step/` con i pezzi oggi generati a runtime (box, foro
passante/cieco, tasca, slot, svasatura conica, toro, boss, `plate_100_holes`) + `manifest.json`
con valori attesi (facce, edge, volume, bbox, feature). Script di rigenerazione
`tools/make_step_corpus.py` che può usare OCP **solo come dipendenza dev opzionale**.
Aggiungere 3–5 STEP "reali" (assiemi, AP242, unità in pollici) per misurare la robustezza di truck.

3.2 **Modulo `geometry/`** (adapter unico sul binding): `load_step(path, quality) -> PartModel` con
body (handle B-rep), mesh di display (`positions`, `normals`, `triangles`, `tri_face`), edge,
bbox, warning, tempi. È l'unico punto che importa `antcam_solidcraft`; `features/` riceve tipi
`Protocol` invece di `Any`.

3.3 **Viewer** su `PartModel`: flat shading invariato, edge B-rep come linee, buffer `tri_face`
pronto per il picking (la selezione vera è Fase B). Import in thread con `StepDocumentReader`
e progress.

3.4 **Feature nella UI**: dopo l'import si esegue `recognize_features` in worker; pannello lista
feature (tipo, dimensioni, confidenza, warning) con evidenziazione delle facce via `tri_face`.

3.5 **Rimozione OCP**: cancellare il codice OCP di `step_import.py`, togliere `cadquery-ocp` da
dipendenze e lock, test guardia `"OCP" not in sys.modules` dopo import completo + check in CI.

**Uscita**: venv senza `cadquery-ocp`/`vtk`/`matplotlib` (≈ -1 GB); stessi file aperti in UI;
feature visibili in UI; benchmark import/mesh sul corpus registrato in `docs/reports/kernel/`.

### Fase 4 — Consolidamento simulazione (2–4 g, parallelizzabile con la 3)

4.1 **Benchmark comparativo** dei 3 backend sugli stessi job (pocket, vbit, ball + un job sul corpus):
errore di volume rispetto al valore analitico, tempo per move, memoria, qualità visiva, supporto a
rest/engagement/collisioni.

4.2 **ADR-002 — Simulation backend**. Proposta da validare con il benchmark:
- `heightfield` = **backend di verifica** (metriche, rest map, engagement, gate di validazione):
  semplice, deterministico, verificabile;
- `smooth_columns` = **backend di visualizzazione** (qualità del playback);
- `prism_mesh` archiviato salvo che vinca il benchmark.
In alternativa, un backend unico se il benchmark mostra che uno solo copre entrambi i ruoli.

4.3 **Pulizia**: spostare `local_columns`, `local_columns_z`, `local_shell`, `layered`, `planar`,
`swept_tube` (e il backend scartato) in `simulation/experimental/` (non esportato) o in `tools/prototypes/`;
`simulation/__init__.py` esporta solo il contratto e i backend supportati.

4.4 **Contract test parametrico** su tutti i backend registrati: stesse move → volume rimosso entro
tolleranza, fingerprint deterministico, `rest_state`, collisioni base.

4.5 **Confini**: togliere l'import UI da `simulation/cli.py` (il viewer lo apre un entry point in `ui/`);
riallineare `ToolProfile`/`RevolvedToolProfile` (un solo protocollo).

**Uscita**: un ADR, codice di prodotto in `simulation/` ≈ 3–3,5k righe, nessun import UI nel core,
`ty` pulito sul package.

### Fase 5 — Walking skeleton end-to-end (1–2 settimane)

Obiettivo: **un pezzo reale del corpus** (piastra con tasca + fori passanti + contorno) va da STEP a
G-code validato, in modo deterministico, da CLI e da UI. Niente AI: planner deterministico.

5.1 **Dominio `job/`** (dataclass frozen, JSON, fingerprint): `Part`, `Stock` (box da bbox + sovrametalli),
`WCS` (origine esplicita: top/bottom, angolo/centro — un'unica fonte di verità, lezione RC2), `Machine`
(inviluppo, rpm/feed max, potenza), `Operation` (tipo, feature id, tool id, parametri **con fonte**), `Job`.

5.2 **Planner v0**: `HOLE` → foratura (o elica se Ø > utensile), `POCKET` → `clear_area` + `finish_contour`,
`CONTOUR` → profilatura con tab opzionali; scelta utensile via `toolpath.capabilities` + `tooling`
(usura), feed/speed via `calculators` con citazione. Output = `Job` + decision log.
**Fatto (2026-12-05)**, `planner/plan.py`: `HOLE` → elica (`clear_area` sul cerchio del foro; la punta
solo se il catalogo ne ha una della misura), `POCKET` → `clear_area`, `CONTOUR` → profilatura passante con
l'utensile scelto per **sporgenza** (una fresa Ø3,175 non arriva a 18 mm). Feed/rpm da `calculators`,
decisioni per ogni scelta *e* per ogni rinuncia (foro più profondo dello stickout, contorni interni,
feature senza strategia, duplicati del riconoscitore). Differenze dal piano, dichiarate: il dominio
`job/` non è un package separato (Job/Operation vivono nel planner) e **WCS, macchina e sovrammetti non
ci sono ancora**; `tooling` (usura) non è consultato: la scelta utensile usa solo catalogo + sporgenza.

5.3 **Motion layer** `toolpath/motion.py` — il tassello mancante: step-down, ingressi (plunge/rampa/elica
secondo capability), link e retract ordinati → sequenza `Move` del contratto di simulazione.
**Fatto (2026-12-05)**: `clearing_moves` / `finishing_moves` / `level_depths_mm`; ramp *lungo il
contorno* (una rampa in linea retta usciva dal pezzo: servono `drop/tan(angolo)` mm), politica dei
rapidi (su, attraverso al piano di sicurezza, giù verticale — una diagonale scende sotto il piano), feed
obbligatori dal calculator, errore esplicito quando la rampa non entra nel loop. Test
`tests/test_motion.py` (7), incluso il giro completo clearing → `Move` → `simulate()` → volume rimosso
atteso e nessuna collisione.

5.4 **Validazione**: simulazione con il backend di verifica → volume rimosso vs target feature,
rest residuo, collisioni, uscita da stock/inviluppo → `ValidationReport` con gate duri.

5.5 **Post v0** (decisione D5, proposto GRBL): `Move` → G-code; post-condition testate (nessun G1 sotto
il fondo stock, feed ≤ max macchina, sequenza M3/M5 corretta); file golden.

5.6 **Interfacce**: CLI `antcam-rc4 plan part.step --out job.json --gcode part.nc`; UI con pulsante
*Pianifica*, overlay toolpath sul pezzo, tab Simulation sul job reale (non più `demo`),
export G-code disabilitato se la validazione fallisce.
**Parzialmente fatto (2026-12-06)**: il tab **CAM** segue la disposizione del tab STEP (pezzo a sinistra,
descrizione a destra), pianifica **automaticamente all'import** con interruttore esplicito («Automatico
all'import», persistito in `preferences`) e «Rigenera» a mano, raggruppa le operazioni per **tipo di
lavoro** o **utensile**, e la selezione costa solo un ridisegno di linee: il job entra in simulazione
quando il tab Simulation viene mostrato (caricamento pigro). Già prima: c'era un tab **CAM** separato (`ui/toolpath_viewer.py`) con *Pianifica*,
la tabella delle operazioni, il log delle decisioni e il **path disegnato attorno al pezzo** (colore per
operazione, selezionata in evidenza, rapidi solo per l'operazione in scena); la selezione passa il job al
tab **Simulation**, che lo gioca operazione per operazione col suo utensile. Manca: voce `antcam-rc4 plan`
sulla CLI (c'è `tools/plan_part.py`), overlay del path nel tab STEP, export G-code e il gate di validazione
(5.4).

**Uscita**: test E2E sul corpus STEP → G-code golden, fingerprint stabile, validazione verde, smoke UI.
Da qui riprende la roadmap: Fase B (selezione facce, stock setup UI, altre strategie), poi C/D (knowledge + AI).

---

## 3. Decisioni richieste all'utente

| ID | Domanda | Proposta |
|---|---|---|
| D1 | RC4 resta in `src/antcam_rc4/` o diventa la root del repo? | **Deciso: resta in `src/antcam_rc4/`** |
| D2 | Legacy: eliminare da `main` dopo tag o tenere in `archive/`? | **Deciso: `archive/`** |
| D3 | SolidCraft: submodule, fork esterno o kernel in-tree? | **Proposto: kernel in-tree, distacco (vedi 1.2)** |
| D4 | Simulazione: backend verifica + display, o backend unico? | Decidere col benchmark 4.1 |
| D5 | Post di default: GRBL o LinuxCNC? | GRBL (target hobbista) |
| D6 | PNG di report in git (~5 MB e in crescita) o rigenerati/ignorati? | Solo immagini citate nei doc; il resto rigenerabile |
| D7 | Windows resta piattaforma supportata (CI, doc `bat`)? | Sì in CI matrix, sviluppo su Linux |

## 4. Rischi

| Rischio | Mitigazione |
|---|---|
| Import STEP di truck meno robusto di OCP su file reali | Corpus reale in 3.1, report di fallimenti, fix/patch nel fork SolidCraft |
| Build Rust in CI lenta/fragile | Cache cargo, wheel prebuild come artefatto, pin toolchain |
| Refactor e formattazione mescolati nei diff | Commit separati: snapshot → format → refactor |
| Scope creep nella Fase 5 | Un solo pezzo, un solo post, nessuna AI: criteri di uscita fissi |

## 5. Avanzamento

### Fase 1 — completata (2026-12-01)

| Passo | Commit | Note |
|---|---|---|
| 1.1 snapshot RC4 | `20042c8` | nessun tag legacy: il legacy è conservato in `archive/` (D2) |
| 1.2 kernel in-tree | `3551959` (import pristine), `447a24c` (`edge_circles`), `17ecdfe` (workspace unico) | binding compila senza modifiche; ~1.060 `cargo test` verdi; inclusi corpus `step-conformance` (CC0) e `step-regressions` |
| 1.3 dipendenze | `17ecdfe` | `antcam-solidcraft` path source; gruppo `dev`; config pytest/ty; STEP di test in `tests/data/step/` |
| 1.4 QA baseline | `b30358b` (format), `21028c3` (ty) | ty verde su src/tests/tools; causa principale: protocollo `ToolProfile` con attributi scrivibili; stub `antcam_solidcraft.pyi` |
| 1.5 CI | `1eca687` | `ci.yml` (ruff, ty, pytest) e `kernel.yml` (cargo test solo su modifiche al kernel); coverage rimossa per ora |

Test Python: 126 passati prima e dopo (124 + 2 del binding, prima raccolti da `bindings/`).

### Fase 2 — completata (2026-12-01)

- Legacy in `archive/` con `git mv` (package `antcam`, RC1–RC3, `tests/`, `docs/`, `pyproject.toml`,
  `uv.lock`, `CHANGELOG/` della root); `archive/README.md`.
- Root: nuovo `README.md`, `CONTRIBUTING.md` per RC4, `opencode.json` con istruzioni RC4 e senza
  `shell: cmd.exe`, `AGENTS.md` aggiornato.
- Documentazione: `docs/README.md` (indice), `docs/STATUS.md` (unica fonte di stato), §11 della visione
  rimanda a STATUS, note di stato su `PLAN_WEEK_3_HEIGHTFIELD.md` e `reports/simulation/PRISM_MESH_PARETO.md`.
- **Rimandato alla fase 4**: spostamento dei report di prototipo in `docs/reports/` (insieme ai moduli
  prototipo di `simulation/`, per non rompere due volte link e percorsi di output degli script).

### Fase 3 — completata (2026-12-01)

- 3.1 corpus: 8 pezzi sintetici in `tests/data/step/synthetic/` generati una volta da
  `tools/make_step_corpus.py` (OCP solo come tool dev opzionale) + 4 pezzi reali; i test non generano
  più STEP a runtime.
- 3.2 `geometry/`: `load_step` → `PartModel`/`PartBody` (handle B-rep, mesh, `tri_face`, spigoli,
  progresso via `StepDocumentReader`); `part.py` con `analyze_part` (import + feature per body).
- 3.3 viewer sul kernel: spigoli B-rep, polygon offset, evidenziazione per face id; worker con progresso.
- 3.4 pannello Features: gruppi per tipo, descrizione (`features/describe.py`), confidenza, evidenze nel
  tooltip; selezione → facce evidenziate sul pezzo. Picking dal viewport rimandato alla roadmap B.
- 3.5 OCP rimosso da codice, dipendenze e lock; `tests/test_no_opencascade.py` come guardia;
  `matplotlib` reso esplicito (extra `plots`, gruppo dev) perché prima arrivava solo via OCP.
- Benchmark (`reports/kernel/STEP_IMPORT_BENCH.md`): 0 errori su 30 file, kernel 6,3 s contro 86,3 s di OCP;
  follow-up sulla densità della mesh del kernel su cilindri e piani.
- Uscita: 136 test, ruff/ty verdi, venv da ~2,0 a ~0,9 GB.

### Fase 4 — completata (2026-12-01)

- 4.1 benchmark `tools/simulation_backend_bench.py` → `reports/simulation/BACKEND_BENCH.md`
  (5 job, riferimento indipendente): heightfield accurato (≤1% a 0,10 mm) e 10–100× più veloce;
  smooth_columns sbaglia le mosse 3D (rampa +55%); prism_mesh errato (−50%) e lentissimo.
- 4.2 **ADR-002** (D4 decisa): heightfield = verifica e fonte di verità; smooth_columns = solo vista;
  vista realistica e leggera derivata dalla verifica come obiettivo (ricerca).
- 4.3 prototipi e `prism_mesh` in `simulation/experimental/` (registrazione solo su import); test in
  `tests/experimental/` (marker); script in `tools/prototypes/`; report in `docs/reports/simulation/`.
  API pubblica di `simulation` da ~75 a ~40 nomi.
- 4.4 `tests/test_backend_contract.py` parametrico sui backend di produzione (+ xfail strict sul limite
  noto di smooth_columns); `heightfield_to_mesh` (superficie chiusa, vettorizzata) e protocollo
  `SelfRendering` per i snapshot sperimentali.
- 4.5 `simulation/cli.py` senza Qt; viewer come entry point UI `antcam-sim-view`; guardie in
  `tests/test_architecture.py` (core senza Qt, prodotto senza `experimental`).

### Decisioni ancora aperte

D5 (post di default), D6 (PNG in git),
D7 (Windows in CI).
