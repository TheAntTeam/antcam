# AntCAM RC3 — Analisi e architettura AI-centric

> Documento di lavoro per la nuova release candidate.
> Fonte di verità per visione, confini, contratti e roadmap.
> Data: analisi aggiornata al checkout `src/antcam_rc2/` (HEAD `f9f276b`, ".gitignore fix").
> Cronologia analisi: `37e9279` -> `b64ee8f` -> `f9f276b`.

---

## 1. Executive summary

AntCAM RC2 è un motore CAM 2.5D/3-assi **ben strutturato ma non pronto** per essere la base di un prodotto
AI-centric. Ha ottime fondamenta ingegneristiche (contratti immutabili, determinismo, registry di operazioni,
simulatore voxel, post-processor, test corpus), ma:

1. ~~**Il repository public non è importabile da un checkout pulito.**~~ **Risolto in `f9f276b`**: `.gitignore`
   usa `/project/` e i tre moduli di `core/project/` sono tracciati. Il checkout ora importa.
2. **La CI non testa RC2**: `pyproject.toml` della root contiene `addopts = ["--ignore=src/antcam_rc2"]` e la
   workflow non ha job dedicati. Il difetto di repository hygiene è passato inosservato proprio per questo.
3. **Non esiste alcun livello AI.** La selezione utensile è manuale e filtrata solo per tipo; feed/speed sono
   formule deterministiche; l'ordinamento dei path è un nearest-neighbour greedy; non c'è tracciamento usura,
   né apprendimento dagli esiti.
4. **Il motore toolpath è 2.5D “a offset”**: pocket/contour/raster. Mancano adaptive clearing, rest machining,
   trochoidal, modulazione feed, engagement costante, finishing 3D reale. Il 3D importato viene “appiattito”
   in feature 2D.
5. **La UI è un prototipo funzionale, non un prodotto**: il nuovo feature tree migliora la navigazione, ma
   restano dialoghi, form generico di parametri, bottone “Apply”, nessun tool library manager, nessuna
   explainability, nessuna command palette.
6. **La performance percepita è penalizzata da scelte puntuali**: ad ogni modifica viene ricomposta l'intera
   `RenderScene` e vengono ri-uploadati tutti i VBO; i modelli Pydantic sono usati anche nei loop caldi.

La proposta RC3 è **“AI-assisted, deterministic-verified CAM”**: l'AI propone, il kernel deterministico
verifica, l'utente approva. L'AI non genera mai G-code: prende decisioni di processo strutturate, spiegabili
e riproducibili, che il motore geometrico e il simulatore validano.

La nuova RC non deve essere “RC2 + un chatbot”. Deve essere un **decision system** costruito attorno a un
grafo di decisioni di lavorazione (Manufacturing Decision Graph), con un kernel puro e un layer AI separato.

---

## 1b. Aggiornamento post-commit `b64ee8f`

Il commit `b64ee8f` ("Path creation analysis", +3161/−200 righe, 33 file) aggiunge valore reale ma **non
risolve i problemi bloccanti** dell'analisi precedente.

### Cosa è migliorato

- **Feature tree panel** (`frontends/pyside/panels/feature_tree_panel.py`, 527 righe): albero unico
  Stock → Feature → Operation, con inspector dei parametri affiancato. Sostituisce le tab Operations +
  Parameters e rende molto più chiaro il legame feature/operazione.
- **Feature tree model** (`widgets/feature_tree_model.py`, 365 righe): modello Qt con cache dei nodi
  operazione (fix di un crash per pointer dangling) e ripristino della selezione dopo il rebuild.
- **Suggerimento operazioni per feature**: `FEATURE_TO_OPERATIONS` mappa Hole/Face/Perimeter sulle
  operazioni compatibili; il dialog pre-filtra i tipi e mostra una ★ sugli utensili “raccomandati”.
- **Simulazione più leggibile**: superficie voxel smooth (surface nets) in `core/simulation/surface.py`,
  pipeline `voxel` separata dal mesh del pezzo, toolpath “ghost” non depth-tested, marker a forma di
  utensile, stock nascosto durante la simulazione.
- **Placement-aware planning**: il `ToolpathService` risolve i riferimenti sulla scena non posizionata e
  applica poi il placement, così i riferimenti sopravvivono al riposizionamento.
- **Meno reset camera**: il refit avviene solo quando l'extent della scena cambia davvero (tolleranza 1%).
- **Test aggiunti**: feature tree model/panel, surface mesh, simulation view, placement planning.

### Cosa non è cambiato (e resta bloccante)

- **I tre moduli mancanti non sono stati recuperati**: `stock_geometry.py`, `geometry_placement.py`,
  `solid_placement.py` sono ancora assenti e ignorati da `.gitignore` (`project/`).
- **Il checkout pulito continua a non importare**: il test suite si ferma ancora su
  `ModuleNotFoundError: antcam_rc2.core.project.stock_geometry`.
- **La CI continua a ignorare RC2**: `pyproject.toml` root ha `addopts = ["--ignore=src/antcam_rc2"]`.
- **Il commit ha aggiunto nuovi import dei moduli mancanti** (`toolpath/service.py` usa
  `geometry_placement` e `solid_placement`), quindi il problema è peggiorato, non migliorato.
- **Lint**: 76 errori (da 83), 5 file non formattati (da 9); restano 6 `F821`.

### Lettura architetturale

Il feature tree è un **primo passo nella direzione giusta**: sposta la UI da “lista di operazioni” a
“feature → operazioni”, che è la base del decision graph proposto in questo documento. Tuttavia:

- le feature 2D sono ancora le entità grezze del disegno, non feature semantiche con confidenza;
- le feature 3D mostrate sono solo quelle `facing` (mancano tasche, slot, pareti, sottosquadri);
- il mapping feature → operazioni è una tabella hard-coded, non una proposta motivata;
- la “raccomandazione” utensile è una euristica locale (★), non un punteggio con vincoli e usura;
- il pannello accede a `controller._solid_scene` (attributo privato), segno che manca un view-model
  pubblico tra controller e UI;
- `FeatureTreeModel.setData` per il checkbox è un no-op: la UI mostra la spunta ma non cambia lo stato.

In sintesi: `b64ee8f` è un buon miglioramento UX/visualizzazione, ma non cambia il giudizio sulla
necessità di una nuova RC con kernel ripulito e decision layer esplicito.

---

## 1c. Aggiornamento post-commit `f9f276b`

Il commit `f9f276b` (".gitignore fix", +544/−1 righe) risolve il problema di repository hygiene:

- `.gitignore` ora usa `/project/` (ancorato alla root);
- sono tracciati `stock_geometry.py`, `geometry_placement.py`, `solid_placement.py`;
- il checkout pulito **importa** e la suite parte.

Questa è la correzione più importante dell'intera sequenza: senza di essa ogni altra analisi era
condotta su un repository non riproducibile.

### Cosa funziona ora

- Import di `Application` e del kernel: **OK**.
- `git check-ignore` sui tre moduli: nessun match.
- Test discovery: **104 file**, **662 test function**.
- Sottoinsieme non-GUI con extra `gui` + `3d`: **690 passed**, 2 skipped, 18 failed, 9 errors.
- I test core (geometria, toolpath, simulazione, post, cataloghi) sono in gran parte verdi.

### Cosa non funziona ancora

1. **La suite completa non è headless-safe.** Con `QT_QPA_PLATFORM=offscreen` il processo va in
   **segfault** in `renderer._upload` durante `test_gui_demo_preloads_sample`: il `QOpenGLWidget`
   tenta un upload GL senza contesto valido. La CI Linux senza display rischia lo stesso crash.
2. **La CI continua a ignorare RC2.** `pyproject.toml` root ha ancora
   `addopts = ["--ignore=src/antcam_rc2"]`; non esiste un job dedicato. Quindi 18 failure e 9 error
   non bloccano nulla.
3. **Regressione semantica stock/WCS non risolta.** Il commit sugli origin ha cambiato il significato
   di `Stock.position_z`: con `StockOrigin.*_TOP_Z` la posizione è il top, quindi lo stock di default
   (position 0) sta **sotto** Z=0. Il toolpath taglia a Z negativa e il simulatore emette
   `outside_work_area`. Il test `test_service_uses_wcs_offsets_for_absolute_z` si aspetta ancora la
   vecchia semantica (top 15) e fallisce (top reale 10, taglio a 8).
4. **Golden e demo non aggiornati.** I fingerprint e i volumi rimossi dei corpus golden sono cambiati
   (es. `mech_plate`: 376 vs 616 voxel); i test golden/simulate falliscono. Le demo falliscono perché
   assumono “warning-free” ma ora producono warning `outside_work_area`.
5. **OCP 8 rompe l'import STEP.** Con `cadquery-ocp` 8.0.1.1 l'API `TopoDS.Face_s` non esiste più:
   gli import STEP falliscono con `module 'OCP.OCP.TopoDS.TopoDS' has no attribute 'Face_s'`. I 9
   error di `test_3d_corpus.py` derivano da questo. La dipendenza non è pinnata.
6. **Benchmark non robusto alle dipendenze opzionali.** `test_ci_benchmark` esegue scenari STEP anche
   senza extra `3d` e fallisce invece di saltare.
7. **Lint/typecheck ancora rossi**: 76 errori ruff, 6 file non formattati, 31 diagnostiche `ty`
   (14 `invalid-argument-type`, 7 `invalid-method-override`, 6 `unresolved-reference`,
   4 `unresolved-attribute`).

### Lettura architetturale

La base è ora **riproducibile**, ma il comportamento è ancora fragile proprio dove l'AI dovrà
appoggiarsi: il frame stock/WCS non è una singola fonte di verità. Esistono tre implementazioni
parallele di `stock_top_z` / `stock_bottom_z` / `stock_center`:

- `core/project/stock_geometry.py`
- `core/project/geometry_placement.py`
- `core/project/solid_placement.py`

Questo è il tipo di duplicazione che rende impossibile garantire che planner, simulatore, renderer e
UI vedano lo stesso pezzo. Per RC3 il primo contratto da creare è un **`StockFrame` unico** (origine,
WCS, top/bottom/center, conversione locale<->assoluta) usato da tutti i layer.

In sintesi: `f9f276b` chiude il debito di repository hygiene; adesso il debito è **semantico e di
verifica** (stock frame, golden, CI, headless, dipendenze 3D).

---

## 2. Metodo e evidenze raccolte

Ispezione statica di:

- `src/antcam_rc2/src/antcam_rc2/` (144 file Python, ~23k LOC)
- `src/antcam_rc2/tests/` (unit, integration, corpus, performance)
- `src/antcam_rc2/tools/` (benchmark, fuzz)
- `PLAN.md`, `PLAN_FASE_0..10.md`, revisioni e fix
- configurazione CI, `pyproject.toml`, `.gitignore`, cataloghi dati

Comandi eseguiti (dopo `f9f276b`):

```bash
# Sottoinsieme non-GUI, con PySide6 e OCP installati
cd src/antcam_rc2
uv run --extra gui --extra 3d python -m pytest tests -q \
  --ignore=tests/ad_hoc \
  --ignore=tests/integration/test_event_bridge.py \
  --ignore=tests/integration/test_gl_smoke.py \
  --ignore=tests/integration/test_gl_uniforms.py \
  --ignore=tests/integration/test_gui_demo.py \
  --ignore=tests/integration/test_no_legacy_imports.py \
  --ignore=tests/integration/test_placement_planning.py \
  --ignore=tests/integration/test_post_ui.py \
  --ignore=tests/integration/test_pyside_frontend.py \
  --ignore=tests/integration/test_simulation_ui.py \
  --ignore=tests/integration/test_ui_extra.py \
  --ignore=tests/integration/test_ui_project_workflow.py \
  --ignore=tests/unit/test_buffers_and_shaders.py \
  --ignore=tests/unit/test_clipboard_favorites.py \
  --ignore=tests/unit/test_feature_tree_model.py \
  --ignore=tests/unit/test_feature_tree_panel.py \
  --ignore=tests/unit/test_operation_list_model.py \
  --ignore=tests/unit/test_parameters_binder.py \
  --ignore=tests/unit/test_simulation_view.py
# 690 passed, 2 skipped, 18 failed, 9 errors

# Suite completa: segfault headless nel test GUI/GL
# Fatal Python error: Segmentation fault
# File renderer.py, line 429, in _upload

# Lint: 76 errori
uv run --project src/antcam_rc2 ruff check src/antcam_rc2/src src/antcam_rc2/tests

# Format: 6 file non formattati
uv run --project src/antcam_rc2 ruff format --check src/antcam_rc2/src src/antcam_rc2/tests

# Typecheck: 31 diagnostiche
uv run --project src/antcam_rc2 --extra gui --extra 3d ty check src/antcam_rc2
```

Test discovery: 104 file, 662 funzioni test.

Evidenza dei moduli mancanti:

```text
antcam_rc2.core.project.geometry_placement   -> usato da builder, dialoghi, controller
antcam_rc2.core.project.solid_placement      -> usato da controller e dialoghi 3D
antcam_rc2.core.project.stock_geometry       -> usato da persistence, simulation, rendering, toolpath
```

Causa: `.gitignore` riga 76 contiene `project/`, che ignora **qualsiasi** directory chiamata `project`,
inclusa `src/antcam_rc2/src/antcam_rc2/core/project/`. I file creati dopo quella regola non sono mai stati
committati. `git ls-files` conferma che solo 7 file su 10 di `core/project/` sono tracciati.

---

## 3. Stato attuale: inventario feature

### 3.1 Cosa c'è e funziona (o è progettato per funzionare)

| Area | Stato | Note |
|---|---|---|
| Import 2D DXF/SVG | Implementato | `ezdxf`, `svgpathtools`, diagnosi import, unità, fingerprint scena |
| Import 3D STEP/STL | Implementato | OCP solo in ingresso, scena mesh neutra, feature detection |
| Geometria 2D | Implementato | primitive, curve, contorni, offset/boolean con shapely+pyclipper |
| Cataloghi | Implementato | macchine, utensili, materiali, cooling; JSON versionati e validati |
| Feed/speed | Implementato | formula Vc/fz, fattori materiale/cooling/famiglia, clamp macchina |
| Progetto e persistenza | Implementato | Pydantic immutabile, JSON atomico, undo/redo, event bus |
| Operazioni | 18 registrate | drilling, milling 2.5D, carving; parametri strategy strict |
| Toolpath | Implementato | motion neutri, passi profondità, entry/exit, compensazione, ordering |
| Simulazione | Implementato | voxel grid, swept volume, collisioni, timeline, report JSON |
| Post-processor | 3 | GRBL, LinuxCNC, Makera; validatore post-condizioni |
| UI desktop | Prototipo avanzato | viewport OpenGL custom, feature tree Stock→Feature→Operation, inspector parametri, simulazione con superficie smooth |
| QA | Corpus + benchmark | 104 file di test, 662 test function, corpus data-driven, fuzz, benchmark harness, budget |
| Separazione core/UI | Rispettata | il core non importa PySide6 |

### 3.2 Cosa manca per un CAM “moderno”

- Adaptive clearing / constant engagement / trochoidal milling.
- Rest machining (roughing del materiale residuo).
- Finitura 3D vera (waterline, pencil, parallel su mesh) e non solo “feature 2D estrusa”.
- Modulazione feed in curva, look-ahead, limiti di accelerazione.
- Ottimizzazione globale di sequenza operazioni, cambi utensile e setup.
- Tool library gestita dall'utente (import, duplicati, costi, vita residua, foto, codici).
- Tracciamento usura e manutenzione.
- Feature recognition con confidenza e provenienza.
- Spiegabilità delle scelte, confronto alternative, decision log.
- Apprendimento dagli esiti reali (tempo ciclo, rotture, finitura).
- 4° asse: né cinematica né modello dati né operazioni.
- UI/UX da prodotto: workspace, inspector contestuale, command palette, onboarding.
- Performance architecture: rendering incrementale, toolpath compilato, cache.

---

## 4. Qualità RC2: punti di forza e problemi

### 4.1 Punti di forza da preservare

1. **Contratti immutabili e strict** (`extra="forbid"`, `frozen=True`) e fingerprint canonici.
2. **Determinismo**: stesse scelte → stesso piano, stesso report, stesso fingerprint.
3. **Separazione core/UI** e registry plugin per le operazioni.
4. **Event bus + command stack**: base corretta per una UI reattiva e undo/redo.
5. **Simulatore e post-validator**: la cultura della verifica è già presente.
6. **Corpus di regressione e benchmark**: raro in un progetto hobbyist, va mantenuto.
7. **Filosofia “fail-closed”**: errori di pianificazione diventano diagnostica strutturata, non crash.

### 4.2 Problemi bloccanti

| # | Problema | Impatto |
|---|---|---|
| B1 | ~~Tre moduli core mancanti e ignorati da git~~ | **Risolto in `f9f276b`** |
| B2 | CI non esegue RC2 | Regressioni strutturali non rilevate |
| B3 | Nessun import smoke test | Un `ModuleNotFoundError` arriva fino all'utente |
| B4 | Nessuna verifica di allineamento tra `PLAN` dichiarato e codice reale | La documentazione promette più di quanto il repo consegni |
| B5 | ~~Import dei moduli mancanti in `toolpath/service.py`~~ | **Risolto in `f9f276b`** |
| B6 | Suite completa non headless-safe (segfault GL) | La CI Linux non può eseguire i test GUI |
| B7 | Semantica stock/WCS duplicata e incoerente | Tagli a Z negativa, warning `outside_work_area`, golden rotti |
| B8 | OCP 8 non compatibile (`TopoDS.Face_s`) | Import STEP rotto con l'ultima versione della dipendenza |
| B9 | Golden e aspettative demo non aggiornati | Test falliscono anche quando il comportamento è intenzionale |

### 4.3 Debito tecnico rilevante

- **Toolpath nel loop caldo con Pydantic**: `MotionCommand` per ogni punto è comodo ma pesante per piani
  grandi; serve una rappresentazione compilata (array/struct) e conversione ai contratti solo ai bordi.
- **Rendering full-rebuild**: `set_scene()` ricalcola e ri-carica linee, solidi, picking, mesh, griglia, assi
  e ground ad ogni cambiamento. Non c'è dirty-tracking per layer/nodo.
- **Composizione scena full-refresh**: `render_scene()` ricompone sempre setup + geometria + solidi + toolpath.
- **Liste Qt con `beginResetModel`**: ogni refresh azzera la selezione e il modello, causando flicker e
  perdita di stato.
- **Parametri generici**: il form schema-driven è elegante, ma mostra all'utente parametri interni senza
  gerarchia, unità, suggerimenti o validazione live.
- **Nessuna gestione centralizzata del catalogo utensili**: non c'è UI per creare/modificare un utensile.
- **Errori di lint**: 76 errori, inclusi 6 `F821` (nomi non definiti in annotazioni), 27 `W293`, 20 `E501`.
- **Feature tree ancora “grezzo”**: le feature 2D sono entità del disegno, non feature semantiche; il
  modello accede a `controller._solid_scene`; il checkbox delle operazioni non è cablato (`setData` no-op).
- **Raccomandazione utensile euristica**: la ★ nel dialog feature è una regola locale, non un punteggio
  con vincoli, usura e alternative spiegabili.
- **`except Exception` diffuso** (50 occorrenze): alcuni sono giustificati (UI/GL), altri nascondono errori.
- **Cataloghi seed minimi**: 10 utensili, 5 materiali, 1 macchina; insufficienti per un'esperienza AI
  credibile. L'AI ha bisogno di dati, ma può partire da regole + simulazione + feedback.

### 4.4 Perché RC2 non può diventare AI-centric per incrementalismo

Il modello dati attuale descrive **operazioni già decise**:

```text
Project -> tuple[Operation] -> ToolpathPlan
```

Non descrive:

- l'intento dell'utente;
- le feature con confidenza e provenienza;
- le alternative considerate;
- il motivo di una scelta;
- l'usura e lo storico;
- i vincoli di setup e accessibilità;
- l'incertezza.

Aggiungere un LLM sopra questo modello produrrebbe solo un “generatore di operazioni” difficile da verificare
e da spiegare. Serve un modello che rappresenti **le decisioni**, non solo il risultato.

---

## 5. Visione RC3

### 5.1 Posizionamento

> **AntCAM RC3 — il CAM per hobbisti che decide con te, non al posto tuo.**
>
> Descrivi il pezzo e le tue priorità. AntCAM propone un setup completo, spiega perché, simula, e ti lascia
> approvare o correggere. Ogni scelta è verificata dal motore geometrico. Ogni lavoro è riproducibile.

### 5.2 Principi guida

1. **AI propositiva, kernel autoritativo.**
   L'AI non emette G-code e non modifica lo stato direttamente. Emette decisioni strutturate validate da
   schema; il kernel deterministico le trasforma in toolpath e il simulatore le verifica.

2. **Intent-first, non operation-first.**
   L'utente esprime obiettivi e vincoli (“finire in 2 ore”, “usare solo utensili da 3.175 mm”, “superficie
   migliore”, “non toccare la morsa”). Il sistema deriva le operazioni.

3. **Spiegabilità obbligatoria.**
   Ogni scelta ha: evidenza, alternative, confidenza, fonte (catalogo/regola/simulazione/storico). Nessun
   “black box”.

4. **Determinismo e riproducibilità.**
   Stesso progetto + stessa versione di conoscenza + stesso modello → stessa decisione, o almeno stesso
   decision log con seed/versione. I piani sono artefatti versionati.

5. **Sicurezza fail-closed.**
   Vincoli duri (collisione, inviluppo macchina, reach, potenza, fixture) vivono nel kernel. Se l'AI viola un
   vincolo, la proposta viene scartata, non “aggiustata” silenziosamente.

6. **Local-first e privacy.**
   Funziona offline con modelli locali e regole. Il cloud è opzionale per compiti pesanti o knowledge
   condivisa, con consenso esplicito.

7. **Progressive disclosure.**
   Modalità Semplice per l'hobbista: “Genera setup”. Modalità Esperto per chi vuole parametri, strategie e
   override. La stessa pipeline, due livelli di controllo.

8. **Meno click, più contesto.**
   Ogni informazione appare dove serve: feature nel viewport, parametri nell'inspector, impatto nel tempo.

---

## 6. Architettura target

### 6.1 Livelli

```text
┌─────────────────────────────────────────────────────────────────────┐
│ UI / Experience                                                      │
│  Workspace · Viewport incrementale · Inspector · Copilot · Timeline  │
├─────────────────────────────────────────────────────────────────────┤
│ Application Services                                                 │
│  JobService · PlanningService · SimulationService · ExportService    │
│  CommandStack · EventBus · JobQueue (cancel/progress)                │
├─────────────────────────────────────────────────────────────────────┤
│ AI Decision Layer                                                    │
│  IntentParser · FeatureReasoner · CandidateGenerator                 │
│  Optimizer (sequencing/tool/params) · Explainer · Guardrails         │
│  DecisionLog · LearningLoop                                          │
├─────────────────────────────────────────────────────────────────────┤
│ Knowledge Layer                                                      │
│  Catalogs · Tool library · Wear history · Rules · RAG index          │
│  Machine kinematics · Material data · Community recipes              │
├─────────────────────────────────────────────────────────────────────┤
│ Deterministic Kernel                                                 │
│  Geometry · Features · Toolpath · Simulation · Post · Validation     │
└─────────────────────────────────────────────────────────────────────┘
```

Regola di dipendenza:

```text
UI -> Application -> AI -> Knowledge -> Kernel
```

Il kernel **non** importa AI, conoscenza o UI. Il layer AI **non** importa Qt. La UI **non** contiene logica
di processo.

### 6.2 Struttura pacchetto proposta

```text
src/antcam_rc3/
├── PLAN.md
├── pyproject.toml
├── src/antcam_rc3/
│   ├── kernel/                     # puro, deterministico, testabile headless
│   │   ├── geometry2d/
│   │   ├── geometry3d/
│   │   ├── features/               # recognition deterministica + confidence
│   │   ├── stock/                  # heightfield + voxel + stock model
│   │   ├── toolpath/
│   │   │   ├── contracts/          # motion compilato + adapter Pydantic
│   │   │   ├── strategies/         # contour, pocket, adaptive, rest, finish
│   │   │   ├── engagement/         # radial/axial engagement, feed modulation
│   │   │   └── verify/             # gouge, collision, reach, post-conditions
│   │   ├── simulation/
│   │   ├── post/
│   │   └── units/
│   ├── knowledge/
│   │   ├── catalogs/               # machine/tool/material/cooling
│   │   ├── tool_library/           # CRUD, import, wear, cost, photos
│   │   ├── rules/                  # regole di processo versionate
│   │   ├── wear/                   # modello usura + calibrazione
│   │   └── retrieval/              # indice RAG locale
│   ├── ai/
│   │   ├── contracts/              # Intent, Candidate, DecisionRecord, ...
│   │   ├── providers/              # LLM/embedding provider-agnostic
│   │   ├── agents/                 # planner-executor FSM
│   │   ├── tools/                  # tool callable tipizzati
│   │   ├── optimizers/             # sequencing, tool assignment, params
│   │   ├── explain/                # rationale + alternative + citations
│   │   ├── guardrails/             # schema, budget, safety, fallback
│   │   └── evals/                  # harness valutazione decisioni
│   ├── application/
│   │   ├── jobs/                   # job lifecycle, queue, cancellation
│   │   ├── services/
│   │   └── events/
│   ├── ui/
│   │   ├── qt/                     # shell, viewport, inspector, copilot
│   │   └── contracts/              # view-model puri, testabili
│   └── data/
├── tests/
│   ├── unit/
│   ├── contract/
│   ├── golden_jobs/
│   ├── ai_evals/
│   └── performance/
└── tools/
```

### 6.3 Perché un nuovo package e non un fork incrementale

RC2 ha un'architettura “project → operations → plan” che non può ospitare il decision graph senza
stravolgimenti. Un nuovo package permette di:

- definire contratti puliti senza compatibilità retroattiva;
- mantenere RC2 come riferimento e come fonte di moduli da portare;
- testare il kernel in isolamento;
- introdurre il layer AI senza dipendenze circolari.

La migrazione è **selettiva**: si copiano/riscrivono i moduli del kernel con test di equivalenza, non si
riscrive la geometria da zero.

---

## 7. Modello dati: Manufacturing Decision Graph

### 7.1 Concetto

Il progetto non è una lista di operazioni. È un grafo di decisioni:

```text
JobSpec
  └─ Intent (priorità, tolleranze, vincoli, autonomia)
  └─ Setup[] (orientamento, stock, fixture, WCS)
       └─ Feature[] (semantica, confidenza, provenienza)
            └─ OperationCandidate[] (strategia, utensile, parametri, metriche attese)
                 └─ SelectedOperation[] (scelta + motivazione + alternative)
                      └─ ToolpathArtifact (motion, simulazione, post)
```

Il grafo è serializzabile, versionato e ispezionabile. La UI mostra il grafo come albero di feature e
timeline di operazioni; l'AI lo attraversa; il kernel lo esegue.

### 7.2 Contratti principali

```python
class MachiningIntent(BaseModel):
    goal: Literal["rough", "finish", "prototype", "production"]
    priorities: dict[str, float]      # time, cost, finish, tool_wear, safety
    tolerances_mm: dict[str, float]
    surface_finish_ra: float | None
    allowed_tool_ids: tuple[str, ...] | None
    forbidden_zones: tuple[str, ...]
    autonomy: Literal["suggest", "apply_with_preview", "autonomous"]
    notes: str | None

class MachiningFeature(BaseModel):
    id: str
    kind: FeatureKind                # hole, pocket, slot, island, contour, face, ...
    geometry_ref: GeometryRef
    depth_mm: float | None
    tolerance_mm: float | None
    accessibility: Accessibility     # open, semi_open, closed, undercut
    confidence: float
    provenance: Literal["deterministic", "ml", "user", "imported"]
    evidence: tuple[str, ...]

class OperationCandidate(BaseModel):
    id: str
    feature_ids: tuple[str, ...]
    strategy: OperationType
    tool_id: str
    parameters: OperationParameters
    predicted_time_s: float
    predicted_wear: float
    predicted_risk: float
    predicted_quality: float
    constraints_ok: bool
    diagnostics: tuple[Diagnostic, ...]

class DecisionRecord(BaseModel):
    id: str
    question: str                    # "Which tool for this pocket?"
    chosen: str
    alternatives: tuple[Alternative, ...]
    rationale: str
    evidence: tuple[Evidence, ...]   # catalog refs, simulation metrics, rules
    confidence: float
    model_id: str | None
    knowledge_version: str
    user_override: bool
    created_at: datetime
```

### 7.3 Decision Log

Ogni progetto salva un `decisions.jsonl` (append-only) con:

- input hash;
- versione knowledge/model;
- alternative considerate;
- metrica usata per scegliere;
- override utente e motivo;
- esito reale (quando disponibile).

Questo abilita:

- riproducibilità;
- audit;
- apprendimento;
- spiegazione in UI;
- dataset per valutazioni future.

---

## 8. Pipeline AI

### 8.1 Workflow a stati (planner-executor, non agente libero)

```text
Intake
  -> Analyze
  -> Recognize features
  -> Generate candidates
  -> Optimize (tool assignment + sequence + params)
  -> Verify (simulation + constraints)
  -> Explain
  -> Await approval / auto-apply
  -> Learn from outcome
```

Ogni stato:

- ha un contratto di input/output;
- ha un budget massimo (tempo, token, iterazioni);
- può fallire in modo strutturato;
- può essere rieseguito con feedback del validatore.

L'agente non è un loop libero che “prova cose”. È una **macchina a stati con tool tipizzati**.

### 8.2 Ruolo dell'LLM

L'LLM serve per:

- interpretare intento e preferenze in linguaggio naturale;
- fare domande di chiarimento quando mancano dati critici;
- proporre candidate e spiegare trade-off;
- recuperare conoscenza da manuali/ricette;
- riparare una proposta quando il validatore la rifiuta (con feedback strutturato);
- spiegare all'utente “perché questo utensile”;
- generare un piano di lavoro leggibile.

L'LLM **non** serve per:

- calcolare geometrie o offset;
- generare G-code;
- decidere da solo parametri di sicurezza;
- modificare direttamente il progetto;
- sostituire l'ottimizzatore numerico.

### 8.3 Tool callable tipizzati

```text
analyze_stock(project_id) -> StockAnalysis
recognize_features(project_id) -> tuple[MachiningFeature, ...]
list_tools(constraints) -> tuple[ToolView, ...]
propose_candidates(feature_ids, intent) -> tuple[OperationCandidate, ...]
estimate_metrics(candidate) -> CandidateMetrics
optimize_sequence(candidate_ids, intent) -> SequenceProposal
generate_toolpath(candidate_ids) -> ToolpathArtifact
simulate(artifact, settings) -> SimulationReport
explain(decision_id) -> Explanation
apply_plan(plan_id, approval_token) -> JobPlan
```

Ogni tool:

- ha schema JSON di input/output;
- è deterministico o esplicitamente marcato come “AI”;
- non ha effetti collaterali nascosti;
- restituisce evidenze e diagnostica.

### 8.4 Guardrail

- Validazione schema strict su ogni output AI.
- Vincoli duri applicati dal kernel, non dal prompt.
- Limite di iterazioni e di costo per job.
- Fallback deterministico se l'AI non è disponibile o fallisce.
- Nessuna esecuzione automatica senza simulazione valida.
- “Autonomia” configurabile: suggest → apply_with_preview → autonomous entro limiti.
- Log di ogni chiamata AI (provider, modello, token, latenza, esito) locale.

---

## 9. Ottimizzazione: path, sequenza, utensili, usura

### 9.1 Generazione dei path

Baseline deterministica:

- contour/pocket/raster esistenti, ma con **engagement model**;
- adaptive clearing per roughing: offset concentrici con controllo dell'engagement radiale e feed modulation;
- trochoidal per slot e tasche strette;
- rest machining: stock residuo calcolato dal simulatore o per differenza di offset;
- finishing 2.5D e 3D: waterline, parallel, pencil, scallop;
- entry/exit: ramp, helix, lead-in/out, plunge solo se necessario;
- link moves: evita retract completi quando sicuro.

### 9.2 Ottimizzazione della sequenza

Problema: trovare l'ordine di feature/operazioni che minimizza una funzione di costo, rispettando precedenze
(roughing prima di finishing, fori prima delle pareti sottili, ecc.).

Approccio:

1. **CP-SAT / MILP** (OR-Tools) per assegnazione utensile e sequenza a livello di feature/operazione.
2. **TSP/VRP** per l'ordine dei path all'interno di una operazione, con matrice distanze e collision check.
3. **2-opt / local search** per migliorare la soluzione e gestire cambi utensile.
4. **Beam search** per alternative esplorative quando le feature sono molte.

L'ordinamento nearest-neighbour attuale resta come fallback veloce e deterministico.

### 9.3 Selezione utensile

Pipeline:

1. **Filtro hard**: tipo compatibile, collet, diametro, reach, lunghezza tagliente, materiale, macchina.
2. **Filtro geometrico**: raggio minimo, accessibilità, profondità, spessore pareti.
3. **Filtro qualità**: tolleranza e finitura richieste.
4. **Scoring**: tempo, costo, usura, rischio di deflessione/chatter, numero di cambi.
5. **Ottimizzazione congiunta**: scegliere il set di utensili che minimizza il costo totale del job, non il
   singolo utensile.

Regole pratiche:

- roughing: utensile più grande sicuro, adaptive, non l'utensile di finitura;
- finishing: utensile più piccolo che rispetta tolleranza/finitura, con L/D controllato;
- fori: drill della misura, evitare interpolazione se non necessario;
- tasche strette: più piccolo con trochoidal, non “forzare” un utensile grande;
- usura: distribuire il carico tra utensili equivalenti, preservare l'utensile buono per la finitura.

### 9.4 Feed/speed e engagement

Evoluzione del calcolatore attuale:

- chip thinning per engagement radiale ridotto;
- limiti di accelerazione e jerk della macchina;
- deflessione utensile (beam model semplificato);
- stabilità (lobes semplificati o regole conservative);
- modulazione feed in curva e in base all'engagement;
- coppia/potenza mandrino;
- temperatura e cooling;
- adattamento per materiali “difficili” e utensili piccoli.

L'AI può proporre i pesi e i trade-off; il calcolatore deterministico applica le formule e i clamp.

### 9.5 Modello usura

Modello iniziale semplice e calibratile:

```text
wear_increment = k_material * removed_volume_mm3
               * engagement_factor
               * hardness_factor
               / coating_factor
               / cooling_factor

remaining_life = max(0, baseline_life - accumulated_wear)
```

Dati tracciati per utensile:

- volume rimosso, lunghezza tagliata, tempo in taglio;
- materiali lavorati, engagement medio, cooling;
- numero di ingressi, forature, slot;
- esiti: finitura OK/KO, rottura, sostituzione;
- costo utensile e costo cambio.

Output:

- stima vita residua con intervallo di confidenza;
- avviso “utensile al 80%”;
- piano di sostituzione;
- scelta del utensile che bilancia usura e tempo;
- spiegazione: “uso il 6 mm perché il 3.175 mm è al 78% e questa tasca è profonda 12 mm”.

### 9.6 Apprendimento

Fase 1 (senza ML pesante):

- regole + simulazione + feedback utente;
- calibrazione bayesiana dei coefficienti per macchina/materiale/utensile;
- bandit per scegliere tra strategie candidate in base agli esiti.

Fase 2 (opzionale):

- modello di predizione tempo/usura/rischio allenato sui decision log;
- classifier per feature ambigue;
- export dataset locale/community opt-in.

Non serve un dataset enorme per partire: la simulazione genera molti esempi e l'utente corregge.

---

## 10. UI/UX: da prototipo a workspace

### 10.1 Problemi attuali

- Navigazione a tab: l'utente perde contesto tra Project/Geometries/Operations/Parameters/Toolpath/Simulation.
- Dialoghi modali per import e placement: interrompono il flusso.
- Form parametri generico: mostra tutto, non guida, non spiega, non valida live.
- “Apply” manuale: feedback non immediato.
- Nessun tool library manager.
- Nessuna vista “perché” / alternative.
- Liste che si resettano e perdono selezione.
- Viewport che ri-carica tutto ad ogni modifica.

### 10.2 Workspace proposto

```text
┌─────────────────────────────────────────────────────────────────────┐
│ Top bar: Job · Setup · Machine · Undo/Redo · Command palette · Run  │
├──────────────┬──────────────────────────────────┬───────────────────┤
│ Left         │ Center                           │ Right             │
│ Feature tree │ Viewport 3D                      │ Inspector         │
│ Operations   │ - stock, fixtures, toolpath      │ - context         │
│ Timeline     │ - heatmap engagement/usura       │ - parametri       │
│              │ - preview live                   │ - AI rationale    │
├──────────────┴──────────────────────────────────┴───────────────────┤
│ Bottom: Simulation timeline · metrics · diagnostics · AI chat        │
└─────────────────────────────────────────────────────────────────────┘
```

### 10.3 Interazioni chiave

- **“Genera setup”**: un click, l'AI propone feature, operazioni, utensili, sequenza; l'utente vede il piano
  e le spiegazioni.
- **Click su feature nel viewport** → inspector con operazioni suggerite e alternative.
- **Drag stock/fixture** → aggiornamento live, ricalcolo in background, warning di collisione.
- **Command palette** (`Ctrl+K`): “adaptive clearing”, “cambia utensile”, “spiega questa scelta”.
- **What-if**: confronta 2-3 piani con metriche (tempo, usura, rischio, costo).
- **Trust slider**: Suggest / Preview / Auto entro limiti.
- **AI chat contestuale**: opzionale, con citazioni e bottoni “applica”.
- **Undo/redo visibile** con nomi delle azioni e history panel.
- **Autosave** e recovery.
- **Onboarding**: 3 job guidati (bracket 2.5D, V-carve, relief 3D).

### 10.4 Principi di design

- L'AI non occupa la scena: suggerisce, non blocca.
- Ogni numero ha unità, range, default e “perché”.
- Ogni warning è cliccabile e porta al punto nel viewport.
- Ogni scelta è reversibile.
- La modalità Esperto non è un altro prodotto: è lo stesso inspector con più dettagli.

---

## 11. Performance architecture

### 11.1 Rendering incrementale

- `RenderScene` immutabile ma con **dirty flags per nodo/layer**.
- Un VBO per layer/operazione, non un unico buffer ricaricato.
- `set_scene_delta(added, removed, updated)` invece di `set_scene(full)`.
- Cache dei vertici per fingerprint di nodo.
- Instancing per feature ripetute (fori, isole) e per segmenti di toolpath.
- Culling frustum + BVH; LOD per mesh 3D.
- Upload asincrono / batching su frame.

### 11.2 Toolpath compilato

- Contratti Pydantic ai bordi (JSON, UI, persistenza).
- Nel kernel: array NumPy o `struct` compatti:
  - `kind: uint8`, `x,y,z: float32/float64`, `feed: float32`, `op_index: uint16`.
- Le strategie scrivono su un `ToolpathBuffer`; la conversione a `MotionCommand` avviene solo per export/UI.
- Vantaggi: meno allocazioni, meno validazione per punto, simulazione e post più veloci.

### 11.3 Stock model ibrido

- **Heightfield** per 2.5D: una griglia 2D di quote, aggiornamento O(area), perfetta per pocket/facing.
- **Voxel sparse** per 3D/undercut.
- **Mesh** per il rendering.
- La simulazione sceglie il modello in base al tipo di operazione; il report resta lo stesso.

### 11.4 UI reattiva

- View-model puri e testabili; la UI osserva proprietà, non rifà tutto.
- Modelli Qt incrementali (`dataChanged`, `rowsInserted`) invece di `beginResetModel`.
- Debounce delle modifiche ai parametri; ricalcolo in background con cancellazione.
- Prefetch dei toolpath delle operazioni visibili.

### 11.5 Budget di performance

| Scenario | Target |
|---|---|
| Avvio UI | < 1.5 s |
| Feedback modifica parametro | < 100 ms (percepito) |
| Ricalcolo toolpath operazione semplice | < 200 ms |
| Viewport 100k entità | 60 fps |
| Simulazione 2.5D 1 mm | < 300 ms per job medio |
| Generazione setup AI (con LLM locale) | < 15 s, progress visibile |
| Export G-code 50k motion | < 300 ms |

---

## 12. 4° asse: progettarlo ora, implementarlo dopo

Il 4° asse non è “una feature in fondo”. Deve esistere nel modello dati e nella cinematica fin dall'inizio,
altrimenti le operazioni 3-assi diventano un vicolo cieco.

### 12.1 Modello

```python
class MachineKinematics(BaseModel):
    axes: tuple[Axis, ...]            # X, Y, Z, A
    rotary: RotaryAxis | None
    work_envelope: Box
    max_feed: dict[str, float]
    max_accel: dict[str, float]

class RotaryAxis(BaseModel):
    name: Literal["A", "B", "C"]
    mode: Literal["indexed", "continuous"]
    center_mm: tuple[float, float, float]
    min_deg: float
    max_deg: float
    max_speed_deg_min: float
```

### 12.2 Fasi

1. **Indexed 4th axis**: l'AI sceglie gli orientamenti (es. 0°, 90°, 180°, 270°) per minimizzare setup e
   collisioni; ogni orientamento è un setup 2.5D.
2. **Wrap features**: fori/pocket su superficie cilindrica, mappatura su piano sviluppato.
3. **Continuous 4th axis**: path con A interpolato, collisioni dinamiche, post dedicato.

### 12.3 Impatto sull'AI

- La scelta degli orientamenti è un problema di ottimizzazione (set cover / sequencing).
- La feature recognition deve capire l'accessibilità in funzione dell'orientamento.
- Il simulatore deve supportare trasformazioni rotary.
- Il modello usura deve includere il tempo di indexing (minore, ma reale).

---

## 13. Testing, QA e AI evaluation

### 13.1 CI obbligatoria per la nuova RC

- Import smoke test su checkout pulito.
- `ruff check` + `ruff format --check`.
- `ty check`.
- Unit + integration + corpus.
- Golden jobs end-to-end: import → plan → simulate → post.
- Performance budget.
- AI evals offline (nessuna rete in CI).

### 13.2 Test specifici AI

- **Contract tests**: ogni output AI valida contro schema; ogni tool ha test di input invalido.
- **Decision snapshots**: per job di riferimento, salva il decision log atteso (o range di metriche).
- **Guardrail tests**: prompt injection, output malformato, modello che propone utensile incompatibile,
  proposta che viola collisione → deve essere rifiutata.
- **Fallback test**: provider AI assente → piano deterministico valido.
- **Evaluation metrics**: acceptance rate, override rate, tempo ciclo stimato vs baseline, sicurezza.

### 13.3 Test del kernel

- Property-based (Hypothesis) su geometria, offset, passi profondità.
- Test di equivalenza RC2 → RC3 per i moduli portati.
- Fuzz su import DXF/SVG/STEP/STL.
- Test di determinismo: stesso input → stesso fingerprint.

---

## 14. Roadmap

### Fase 0 — Rescue & baseline (1 settimana)

Obiettivi:

- correggere `.gitignore` (`project/` → pattern specifico o negazioni);
- recuperare/committare `stock_geometry.py`, `geometry_placement.py`, `solid_placement.py`;
- aggiungere import smoke test;
- aggiungere job CI RC2/RC3;
- congelare RC2 come reference (`tag rc2-baseline`);
- misurare baseline reali (benchmark, test, lint).

Uscita: checkout pulito importabile, CI verde, baseline documentata.

### Fase 1 — Kernel v2 e contratti (3 settimane)

- nuovo package `antcam_rc3/kernel`;
- contratti decision graph e toolpath compilato;
- port di geometria, import, cataloghi, feed/speed, post con test di equivalenza;
- stock model ibrido;
- benchmark kernel.

Uscita: kernel headless che pianifica e simula i job di riferimento con performance ≥ RC2.

### Fase 2 — Toolpath avanzato (4 settimane)

- adaptive clearing;
- rest machining;
- trochoidal;
- feed modulation e engagement;
- finishing 2.5D/3D base;
- verifica gouge/collisione integrata nella pianificazione;
- golden jobs.

Uscita: riduzione misurabile del tempo ciclo e dei cambi utensile sui job benchmark.

### Fase 3 — UI workspace (4 settimane)

- shell a dock/workspace;
- viewport incrementale;
- feature tree + inspector contestuale;
- timeline simulazione;
- command palette, undo/redo UI, autosave;
- modalità Semplice/Esperto;
- performance budget.

Uscita: job completo eseguibile in UI con latenza percepita < 100 ms e viewport fluido.

### Fase 4 — Knowledge & AI v1 (5 settimane)

- tool library manager e wear tracking;
- feature recognition con confidenza;
- candidate generator;
- optimizer CP-SAT per utensili/sequenza;
- LLM provider + tool calling + RAG locale;
- explainability e decision log;
- guardrail e fallback.

Uscita: “Genera setup” produce un piano spiegato, verificato e modificabile; acceptance rate misurato.

### Fase 5 — Wear-aware & learning (4 settimane)

- modello usura calibrato;
- pianificazione che bilancia usura e tempo;
- feedback loop e bandit;
- dashboard usura e manutenzione;
- dataset export.

Uscita: riduzione usura/costi a parità di qualità sui job di test.

### Fase 6 — 4° asse (4-6 settimane)

- cinematica rotary;
- indexed setups + AI orientation planning;
- wrap features;
- simulatore e post;
- job dimostrativi.

Uscita: job 4-assi indicizzato completo, con collisioni verificate.

### Fase 7 — Beta & hardening (3 settimane)

- onboarding, template, documentazione;
- migrazione progetti RC2;
- telemetria locale opt-in;
- packaging e installer;
- bug bash e release candidate.

---

## 15. KPI

### Prodotto

- Time-to-first-toolpath su bracket semplice: **< 2 minuti** (da import a G-code verificato).
- Click per creare un job completo: **< 10** in modalità Semplice.
- AI acceptance rate sui job benchmark: **> 70%** senza override.
- Override rate con motivo compilato: **> 80%** (segno che l'utente capisce e corregge).
- Piani non sicuri: **0** su eval set.

### Processo

- Tempo ciclo medio vs RC2: **-20% / -40%** su job 2.5D.
- Numero cambi utensile: **-30%**.
- Usura per job: **-20%** a parità di qualità.
- Latenza UI: **< 100 ms** percepiti.
- Viewport: **60 fps** con 100k entità.
- Checkout pulito: test verdi in **< 5 min**.

### Qualità

- Coverage kernel: **≥ 80%**.
- Coverage AI/guardrail: **≥ 70%**.
- Zero `F821`/import error in CI.
- Determinismo: **100%** sui golden jobs.

---

## 16. Rischi e mitigazioni

| Rischio | Mitigazione |
|---|---|
| L'AI propone piani pericolosi | Vincoli duri nel kernel, simulazione obbligatoria, approvazione utente |
| Allucinazioni / output malformato | Schema strict, retry con feedback, fallback deterministico |
| Costi/latenza LLM | Local-first, cache, async, provider-agnostic, budget per job |
| Dati insufficienti per imparare | Regole + simulazione + feedback; niente ML pesante all'inizio |
| Scope troppo ampio | Fasi con uscite misurabili; 4° asse dopo 3-assi stabile |
| Performance regression | Benchmark e budget in CI; toolpath compilato; rendering incrementale |
| Tool library povera | Import CSV/JSON, wizard, catalogo community, validazione |
| Complessità UI | Progressive disclosure, modalità Semplice, onboarding |
| Manutenibilità | Kernel puro, contratti chiari, test di equivalenza, ADR |
| Privacy | Locale di default, cloud opt-in, log locali |

---

## 17. Cosa riusare da RC2

### Da portare quasi direttamente

- `core/geometry/*` (primitives, curves, paths, ops, sampling, transform).
- `core/io/*` (DXF/SVG, scene, diagnostics).
- `core/io3d/*` (STEP/STL).
- `core/databases/*` (modelli e repository cataloghi).
- `core/feeds_speeds/*` (base deterministica).
- `core/post/*` (GRBL/LinuxCNC/Makera + validator).
- `core/simulation/*` (voxel, sweep, collision) con refactor stock model.
- `core/services/*` (command stack, event bus) come ispirazione.
- Test corpus, fuzz, benchmark.

### Da riscrivere

- Modello progetto → decision graph.
- Toolpath service e strategie → pipeline candidate/optimizer/verify.
- Renderer → incrementale.
- UI → workspace.
- Parametri → inspector contestuale con explainability.
- Tool library → gestione completa e wear.
- Feed/speed → engagement e dynamics.

### Da non fare

- Generare G-code con l'LLM.
- Auto-applicare piani senza simulazione.
- Cloud-only.
- 5 assi / feature industriali prima della stabilità 3-assi + 4° indicizzato.
- Riscrivere geometria e post da zero senza motivo.

---

## 18. Prime azioni concrete (10 giorni)

1. **Chiudere la verifica (parzialmente fatto in `f9f276b`)**
   - `.gitignore` e moduli: **fatto**;
   - aggiungere `tests/integration/test_import_smoke.py` che importa l'app, il kernel e i percorsi lazy
     (`toolpath.service`, `rendering.builder`, dialoghi di placement);
   - aggiungere job CI per RC2/RC3 ed eliminare `--ignore=src/antcam_rc2` dalla root;
   - rendere i test GUI headless-safe (skip se non c'è contesto GL, oppure xvfb + Mesa in CI);
   - pinnare `cadquery-ocp` o supportare l'API OCP 8 (`TopoDS.Face` al posto di `TopoDS.Face_s`).

2. **Unificare il frame stock/WCS**
   - creare un unico `StockFrame` (origine, WCS, top/bottom/center, conversioni) e farvi dipendere
     planner, simulatore, renderer, UI;
   - decidere la semantica di default: stock appoggiato sul piano (top = height) oppure top = 0 con
     inviluppo macchina che ammette Z negativa;
   - aggiornare test WCS, golden e demo di conseguenza.

3. **Tag e baseline**
   - `git tag rc2-baseline` (solo dopo CI verde);
   - eseguire benchmark e salvare i risultati;
   - congelare RC2 come reference.

4. **Scaffold RC3**
   - creare `src/antcam_rc3/` con `pyproject.toml`, `README.md`, struttura cartelle;
   - definire i contratti del decision graph;
   - portare il kernel minimo (import 2D, cataloghi, feed/speed) con test.

5. **Proof of concept AI**
   - dataset di 5 job (bracket, pocket, fori, V-carve, relief);
   - feature recognition deterministica;
   - candidate generator + cost model;
   - explainability con decision log;
   - nessun LLM nel loop critico: prima la parte simbolica.

6. **UX spike**
   - prototipo workspace con viewport incrementale e inspector;
   - misurare latenza e fps;
   - validare con 3-5 utenti hobbisti.

---

## 19. Decisioni aperte

Da discutere prima di implementare:

1. **Framework UI**: PySide6 widgets evoluti vs Qt Quick/QML vs web/three.js.
   Raccomandazione: PySide6 + viewport incrementale per la RC3, web in seguito se serve condivisione.
2. **Modello LLM di default**: locale (Ollama/llama.cpp) vs provider cloud.
   Raccomandazione: provider-agnostic, locale di default, cloud opt-in.
3. **Solver**: OR-Tools CP-SAT vs euristiche custom.
   Raccomandazione: OR-Tools per sequencing/tool assignment; euristiche per path locali.
4. **Formato tool library**: JSON interno vs SQLite.
   Raccomandazione: SQLite per storico/usura, export/import JSON per portabilità.
5. **Stock model**: heightfield-first vs voxel-first.
   Raccomandazione: heightfield per 2.5D, voxel per 3D/undercut.
6. **4° asse**: indexed-first vs continuous-first.
   Raccomandazione: indexed-first, continuous dopo la stabilità 3-assi.
7. **Licenza/community**: la tool library community è un differenziatore; decidere governance e privacy.

---

## 20. Conclusione

RC2 ha costruito il **motore** giusto per un CAM deterministico, ma non ha costruito il **sistema di
decisione** che rende un CAM AI-centric utile e sicuro. Il commit `b64ee8f` conferma la direzione
feature-centric con il nuovo feature tree; `f9f276b` rende finalmente il repository riproducibile. Restano
però un frame stock/WCS duplicato, test golden non allineati, test GUI non headless-safe e un'API OCP 8
incompatibile: la base è recuperabile, ma non ancora stabile. Senza un modello semantico delle feature e
senza un decision layer, RC2 resta un buon prototipo UI, non un CAM AI-centric. La nuova RC deve:

- partire da un kernel pulito e verificabile;
- rappresentare le decisioni, non solo le operazioni;
- usare l'AI per proporre e spiegare, non per eseguire alla cieca;
- mettere la simulazione e i vincoli duri al centro;
- offrire una UI veloce, contestuale e progressiva;
- imparare dall'usura e dagli esiti reali.

Il risultato atteso non è “un CAM con un chatbot”, ma **un assistente di fabbricazione** che un hobbista può
capire, controllare e di cui può fidarsi.
