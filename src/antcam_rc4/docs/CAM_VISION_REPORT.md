# AntCAM — Report di visione, direttive e funzionalità del CAM

> Stato: RC4, base STEP-first + kernel SolidCraft + knowledge system + calcolatore + registro utensili.
> Scopo: fissare come deve lavorare il CAM prima di implementare feature, AI e 4° asse.

---

## 1. Sintesi esecutiva

AntCAM non deve essere “un elenco di operazioni con un chatbot sopra”. Deve essere un
**sistema di decisione di lavorazione**:

```text
intento + pezzo + macchina + stock + utensili + vincoli
        ↓
feature semantiche
        ↓
candidate di operazioni e utensili
        ↓
ottimizzazione (tempo, usura, costo, qualità, sicurezza)
        ↓
toolpath deterministico
        ↓
simulazione e verifica
        ↓
spiegazione + approvazione
        ↓
G-code validato + decision log + apprendimento
```

La regola architetturale è:

> **L’AI propone, il kernel geometrico calcola, il validatore decide, l’utente approva.**

Il CAM è per hobbisti, ma non per questo può essere approssimativo: deve essere
comprensibile, spiegabile e sicuro.

---

## 2. Direttive non negoziabili

### D1 — Il B-rep è la verità

- Il modello importato è un B-rep `SolidCraft/truck`.
- La mesh è una rappresentazione derivata per display e picking.
- Ogni mesh ha `tri_face` e ogni edge ha un ID B-rep.
- Il toolpath nasce dal B-rep o da una sua derivata esatta, non dalla mesh di display.
- La mesh fine non è la verità di lavorazione.

### D2 — Una sola verità geometrica

- OCP non è il kernel CAM.
- Non esistono due B-rep dello stesso STEP.
- Import, feature, toolpath, simulazione e post usano lo stesso kernel.
- La migrazione a SolidCraft è una decisione architetturale, non un dettaglio.

### D3 — Determinismo e riproducibilità

- Stessi input, stessa versione di kernel/conoscenza/modello → stesso piano.
- Ogni piano ha fingerprint, versione knowledge, versione modello e decision log.
- Le scelte AI sono registrate con alternative, evidenze e confidenza.
- Gli override utente sono parte del record.

### D4 — AI propositiva, mai autoritaria

- L’AI non genera G-code.
- L’AI non modifica direttamente il progetto.
- L’AI produce decisioni strutturate validate da schema.
- I vincoli duri vivono nel kernel, non nel prompt.
- Nessuna esportazione senza simulazione e validazione post.

### D5 — Sicurezza prima dell’ottimizzazione

Vincoli duri, sempre:

- inviluppo macchina;
- potenza mandrino;
- rpm/feed massimi;
- reach e sporgenza utensile;
- collisione utensile/portautensile/mandrino con stock, fixture e pezzo;
- fixture rigidity e accessibilità;
- stock bottom;
- post-conditions del G-code.

Un piano più veloce ma non sicuro viene scartato.

### D6 — L’usura è un obiettivo di prima classe

- Non si ottimizza solo il tempo ciclo.
- Costo utensile, cambi utensile e vita residua entrano nella funzione obiettivo.
- Ogni utensile fisico ha un ID e uno storico.
- L’AI può preferire un utensile al 20% di usura invece di uno all’85%.
- La sostituzione è raccomandata, non imposta.

### D7 — Ogni numero ha una fonte

- Feed/speed: calcolatore deterministico + fonte.
- Parametri: carta di conoscenza o dato strutturato con citazione.
- Usura: modello + misura VB / outcome.
- Se manca la fonte, il sistema lo dice e usa un default conservativo.

### D8 — Fonti libere di default

- La knowledge base usa `--access free` per la ricerca operativa.
- I libri/paper paywalled restano metadati e non vengono copiati.
- Nessuna dipendenza da Makera Wiki.
- Ogni fonte ha licenza, accesso e reliability.

### D9 — 2.5D prima, 4° asse dopo

- Fase 1: 3 assi, 2.5D, materiali legno/plastica/alluminio.
- Fase 2: 3D finishing e rest machining.
- Fase 3: 4° asse **indexed** (rotazioni indicizzate), poi continuo.
- Non si costruisce il 4° asse prima della stabilità 3-assi.

### D10 — Local-first, hobbista-friendly

- Funziona offline.
- DB locale, conoscenza locale, calcolatore locale.
- L’AI remota è opzionale.
- Nessun dato di lavoro inviato senza consenso.
- UI veloce, undo/redo, autosave, spiegazioni.

---

## 3. Architettura target

```text
┌──────────────────────────────────────────────────────────────┐
│ UI / Workspace                                               │
│ feature tree · viewport · inspector · copilot · timeline     │
├──────────────────────────────────────────────────────────────┤
│ Application services                                         │
│ job · planning · simulation · post · undo · event bus        │
├──────────────────────────────────────────────────────────────┤
│ CAM decision layer (Python)                                  │
│ intent · feature reasoning · candidate generation            │
│ optimizer · explainer · decision log · guardrails            │
├──────────────────────────────────────────────────────────────┤
│ Knowledge + tooling                                          │
│ fonti · carte · parameter sets · materiali · utensili         │
│ wear history · outcome · calcolatore deterministico           │
├──────────────────────────────────────────────────────────────┤
│ Geometric kernel                                             │
│ SolidCraft/truck: B-rep · topologia · mesh · query · ops     │
└──────────────────────────────────────────────────────────────┘
```

### Confini

- **Kernel**: geometria, topologia, mesh, face/edge ID, operazioni B-rep.
- **CAM Python**: strategie, offset 2D, passate, ordering, simulazione, post.
- **Knowledge**: fonti, carte, parametri, regole, evidenze.
- **Tooling**: ID fisici, usage, usura, sostituzione.
- **AI**: intento, candidate, spiegazione, apprendimento.
- **UI**: presentazione e interazione; nessuna logica di processo.

---

## 4. Flusso utente ideale

```text
1. Import STEP
2. Scegli macchina / stock / fixture / WCS
3. Descrivi l'intento:
   "prototipo, finitura buona, legno, usa solo utensili da 3.175"
4. Il CAM riconosce le feature
5. L'AI propone un piano:
   feature → operazioni → utensili → parametri → sequenza
6. L'utente vede:
   tempo, costo, usura, rischi, alternative, fonti
7. Simulazione e collision check
8. Approvazione / modifica
9. Export G-code validato
10. Log dell'esito e apprendimento
```

### Modalità

- **Semplice**: “Genera setup”, l’AI propone, l’utente approva.
- **Esperto**: parametri, strategie, override, confronto piani.
- **Autonomia**: suggest → preview → auto entro limiti espliciti.

---

## 5. Funzionalità del CAM

### 5.1 Import e geometria

- STEP via SolidCraft/truck.
- B-rep, assembly, nomi, colori, unità.
- Mesh display `normal/fine/ultra`.
- `tri_face` per picking.
- `faces()` / `edges()` per selezione.
- Face/edge ID persistenti.
- Cache e import incrementale.
- Migrazione: rimozione OCP.

### 5.2 Feature recognition

Feature semantiche con confidenza:

- fori;
- tasche;
- slot;
- isole;
- contorni;
- facce piane;
- facce curve;
- raccordi;
- smussi;
- pareti sottili;
- superfici 3D;
- feature di tornitura/rotary (fase 4° asse).

Ogni feature ha:

- geometria di riferimento B-rep;
- tipo;
- profondità;
- accessibilità;
- tolleranza;
- confidenza;
- provenienza (`deterministic`, `ml`, `user`);
- evidenze.

### 5.3 Setup

- Stock box e heightfield.
- WCS G54…G59.
- Fixture e collisioni.
- Origine pezzo, stock, WCS.
- Accessibilità utensile.
- Setup multipli (fase 4° asse).

### 5.4 Catalogo operazioni

**2.5D milling**

- facing;
- face top;
- profiling;
- pocketing;
- adaptive clearing;
- slotting;
- t-slotting;
- chamfering.

**Drilling**

- drill;
- boring;
- tapping;
- thread milling;
- hole pocketing.

**Carving**

- V-carve roughing;
- V-carving;
- engraving;
- filleting.

**3D / avanzate**

- rest machining;
- waterline / parallel / pencil finishing;
- 3D roughing;
- indexed 4th axis;
- continuous 4th axis (dopo).

### 5.5 Toolpath engine

- Offset esatti sul B-rep / contorni 2D.
- Compensazione raggio utensile.
- Entry: plunge, ramp, helix.
- Exit: lead-out.
- Link moves: stay-down, clearance, retract.
- Ordering: nearest-neighbor, 2-opt, TSP.
- Constant engagement / adaptive.
- Feed modulation.
- Avoid full retracts quando sicuro.
- Face/edge provenance nel toolpath.
- Toolpath compilato per performance.

### 5.6 Selezione utensile

Filtri:

- tipo compatibile;
- geometria;
- collet;
- reach;
- materiale;
- tolleranza;
- finitura;
- macchina.

Scoring:

- tempo;
- costo;
- usura;
- rischio deflessione/chatter;
- numero cambi;
- disponibilità.

Ottimizzazione:

- set di utensili per il job, non solo il singolo utensile;
- raggruppamento per tool;
- riduzione cambi;
- usura distribuita;
- preservare l’utensile buono per la finitura.

### 5.7 Feed/speed e potenza

- Calcolatore deterministico.
- `Vc`, `fz`, `hm`, Kienzle, potenza, MRR, scallop, Taylor.
- Clamp macchina.
- Warning potenza/deflessione/L/D/rubbing.
- Materiali: legno, plastica, alluminio.
- Calibrazione con dati reali.
- L’AI spiega, il calcolatore calcola.

### 5.8 Sequenza e ottimizzazione

Obiettivi:

- tempo ciclo;
- usura utensile;
- costo utensile;
- qualità;
- sicurezza;
- cambi utensile;
- setup.

Vincoli:

- precedenze roughing → finishing;
- fori prima delle pareti sottili;
- accessibilità;
- collisioni;
- fixture.

Tecniche:

- CP-SAT/OR-Tools per assegnazione e sequenza;
- TSP/2-opt per path;
- beam search per alternative;
- fallback nearest-neighbor.

### 5.9 Simulazione e verifica

- Stock heightfield per 2.5D.
- Sparse SDF/voxel per 3D e 4° asse.
- Swept volume utensile.
- Collisioni con stock, fixture, holder, spindle.
- Reach e inviluppo.
- Timeline e metriche.
- Volume rimosso, tempo stimato, usura stimata.
- Report esportabile.

### 5.10 Post-processor

- GRBL / LinuxCNC / post configurabili.
- Validazione post-condizioni.
- Tool change, spindle, coolant.
- Archi I/J/R.
- Unità e WCS.
- Nessun G-code non validato.

### 5.11 Knowledge system

- Fonti con licenza/accesso/reliability.
- Carte di conoscenza.
- Ricerca BM25 + futura dense + reranker.
- `--access free` di default.
- Citazioni.
- Parameter sets strutturati.
- Knowledge graph.
- Outcome e calibrazione.

### 5.12 Tool lifecycle

- ID fisico e QR.
- Modello vs esemplare.
- Ore di taglio, lunghezza, volume, materiale, operazione.
- Usura cumulata.
- Misura VB.
- Regrind epoch.
- Sostituzione/rottura.
- Raccomandazione.
- Costo e vita residua.

### 5.13 AI decision layer

Workflow:

```text
Intake
→ Analyze
→ Recognize
→ Propose
→ Optimize
→ Verify
→ Explain
→ Approve
→ Learn
```

Contratti:

- `MachiningIntent`;
- `MachiningFeature`;
- `OperationCandidate`;
- `DecisionRecord`;
- `PlanAlternative`;
- `ToolSelection`;
- `WearEstimate`.

Guardrail:

- schema strict;
- budget iterazioni/token;
- fallback deterministico;
- nessuna modifica diretta;
- nessun G-code;
- simulazione obbligatoria;
- log locale.

### 5.14 UI/UX

- Workspace unico, non tab separate.
- Feature tree.
- Viewport incrementale.
- Inspector contestuale.
- Copilot con citazioni.
- Timeline simulazione.
- Command palette.
- Confronto piani.
- Spiegazioni “perché”.
- Undo/redo visibile.
- Autosave.
- Modalità Semplice/Esperto.

### 5.15 4° asse

- Modello cinematico dal giorno 1.
- Indexed first.
- Setup orientation.
- AI sceglie gli orientamenti.
- Wrap features.
- Simulazione rotary.
- Post dedicato.
- Continuous later.

---

## 6. Modello dati CAM

```text
Job
├── Intent
├── Machine
├── Stock
├── Fixtures
├── WCS
├── FeatureGraph
│   └── MachiningFeature[]
├── CandidateGraph
│   └── OperationCandidate[]
├── SelectedPlan
│   ├── Operation[]
│   ├── ToolAssignment
│   ├── Sequence
│   └── DecisionRecord[]
├── ToolpathArtifact
├── SimulationReport
├── PostArtifact
└── Outcome
```

Ogni decisione ha:

- domanda;
- scelta;
- alternative;
- evidenze;
- confidenza;
- modello/versione;
- override utente;
- esito.

---

## 7. Funzione obiettivo

```text
J = w_t · tempo
  + w_c · costo_utensile
  + w_w · usura
  + w_q · penalità_qualità
  + w_r · rischio
  + w_ch · cambi_utensile
```

Con vincoli duri:

```text
collisioni = 0
inviluppo = rispettato
potenza ≤ disponibile
reach = rispettato
post = valido
```

I pesi sono configurabili dall’utente e spiegati.

---

## 8. Knowledge + AI: come si parlano

```text
Utente: "Finisci questa tasca in alluminio 6061, buona finitura,
         usa solo utensili da 3.175 mm"

1. Intent parser → MachiningIntent
2. Feature retrieval → pocket feature
3. Tool library → utensili compatibili
4. Knowledge retrieval → carte/parametri con citazioni
5. Calculator → rpm/feed/potenza/hm
6. Candidate generator → 3-5 alternative
7. Optimizer → sequenza e utensile
8. Simulator → collisioni/tempo/usura
9. Explainer → perché, rischi, alternative
10. User → approva/modifica
```

L’LLM non decide i numeri: li chiede al calcolatore.
L’LLM non decide la sicurezza: la chiede al validatore.
L’LLM spiega e media l’intento.

---

## 9. Performance e UX

Budget target:

| Azione | Target |
|---|---|
| Feedback modifica parametro | < 100 ms percepiti |
| Ricalcolo operazione semplice | < 200 ms |
| Viewport 100k entità | 60 fps |
| Import STEP medio | < 1 s |
| Mesh fine on-demand | progress + cache |
| Simulazione 2.5D | < 300 ms job medio |
| Export G-code 50k motion | < 300 ms |

Regole:

- rendering incrementale, non full rebuild;
- mesh cache per livello;
- toolpath compilato;
- background worker;
- cancellazione;
- niente Pydantic nei loop caldi;
- UI reattiva e undo/redo.

---

## 10. Qualità e valutazione

### Test kernel

- import STEP;
- face/edge ID;
- mesh fine;
- determinismo;
- transform/placement.

### Test CAM

- golden jobs;
- toolpath invariants;
- collisioni;
- potenza;
- post-conditions;
- regressione su materiali.

### Test AI

- contract test degli output;
- retrieval recall@k;
- citation precision;
- groundedness;
- decision snapshot;
- guardrail e fallback;
- acceptance/override rate.

### Test knowledge

- ingest/dedup;
- FTS;
- access filter;
- citations;
- source reliability.

### Test tooling

- wear accumulation;
- thresholds;
- regrind epoch;
- measurement override;
- retired tool block.

---

## 11. Stato attuale vs target

### Già costruito

- [x] Analisi SolidCraft e decisione kernel unico.
- [x] Binding PyO3 `antcam_solidcraft` con B-rep, mesh, `tri_face`, faces/edges, reader.
- [x] Knowledge base SQLite FTS5 con fonti, carte, access filter.
- [x] Catalogo fonti libere/open, niente Makera.
- [x] Calcolatore parametrico per tutti i tipi di bit.
- [x] Export CSV parametrico.
- [x] Registro utensili con ID fisico, usage, usura, sostituzione.
- [x] ADR-001 SolidCraft kernel.

### In corso

- [ ] Migrazione viewer/import a SolidCraft.
- [ ] Rimozione OCP.
- [ ] Feature selection B-rep.
- [ ] Parameter sets strutturati.

### Da costruire

- [ ] Feature recognition.
- [ ] Toolpath engine su B-rep/truck.
- [ ] Stock heightfield/SDF.
- [ ] Simulazione integrata.
- [ ] Post integrato.
- [ ] AI decision layer.
- [ ] UI workspace completa.
- [ ] 4° asse indexed.
- [ ] Apprendimento da outcome.

---

## 12. Roadmap

### Fase A — Fondamenta (in corso)

- binding stabile;
- rimozione OCP;
- viewer con `tri_face`;
- selezione faccia;
- test corpus.

### Fase B — 2.5D CAM

- feature selection;
- stock setup;
- profiling/pocketing/drilling;
- offset 2D;
- toolpath + simulazione heightfield;
- post GRBL/LinuxCNC.

### Fase C — Knowledge + tooling integration

- parameter sets;
- citation-aware retrieval;
- calculator as tool;
- usage logging automatico;
- wear-aware tool selection.

### Fase D — AI decision layer

- intent;
- candidate generation;
- optimizer;
- explainability;
- decision log;
- guardrail.

### Fase E — 3D / rest / finishing

- waterline/parallel/pencil;
- rest machining;
- SDF/voxel;
- collisioni avanzate.

### Fase F — 4° asse

- cinematica;
- indexed setups;
- AI orientation planning;
- wrap features;
- continuous.

### Fase G — Beta

- onboarding;
- template;
- packaging;
- migrazione progetti;
- telemetria locale opt-in.

---

## 13. KPI

### Prodotto

- time-to-first-toolpath < 2 min;
- < 10 click per job semplice;
- AI acceptance > 70%;
- override con motivo > 80%;
- zero piani non sicuri.

### Processo

- tempo ciclo −20/40% vs baseline;
- cambi utensile −30%;
- usura −20%;
- viewport 60 fps;
- latenza UI < 100 ms.

### Qualità

- coverage kernel ≥ 80%;
- guardrail AI ≥ 70%;
- zero import error in CI;
- determinismo 100% sui golden job.

---

## 14. Rischi

| Rischio | Mitigazione |
|---|---|
| SolidCraft 0.x instabile | pin, adapter, contract test |
| CAM su truck meno maturo di OCP | corpus, fork, patch, validazione |
| Feature recognition fragile | confidenza, revisione utente, fallback |
| AI allucina | fonti, calcolatore, simulazione, guardrail |
| Usura euristica | calibrazione VB, outcome |
| UI lenta | rendering incrementale, cache, worker |
| Scope enorme | fasi con criteri di uscita |
| Copyright fonti | `access`, licenze, no redistribuzione |
| Doppio kernel | OCP fuori, test CI `no OCP` |
| 4° asse prematuro | indexed dopo 3-assi stabile |

---

## 15. Decisioni aperte

1. Offset 2D: pyclipper/shapely vs implementazione nel kernel.
2. 3D finishing: B-rep vs mesh/SDF.
3. Strategia AI: locale vs cloud.
4. Modello LLM di default.
5. Formato parameter sets: SQLite vs JSON/YAML.
6. Knowledge graph: necessario subito o dopo il 2.5D?
7. 4° asse: indexed-only o continuous?
8. Post default: GRBL vs LinuxCNC.
9. Calibrazione usura: quante misure VB servono per “high confidence”?
10. UI: PySide6 widgets vs Qt Quick/QML.

---

## 16. Conclusione

Il CAM che stiamo costruendo è:

> un CAM hobbista, 3-assi/2.5D, con verità B-rep, mesh con face ID,
> conoscenza citabile, calcolatore deterministico, registro usura,
> e un’AI che propone e spiega senza mai decidere al posto del validatore.

Le fondamenta sono coerenti:

- **SolidCraft/truck** = geometria;
- **mesh + face ID** = display/picking;
- **knowledge base** = evidenze;
- **calcolatore** = numeri;
- **tooling** = usura e sostituzione;
- **simulazione** = verifica;
- **AI** = intento, alternative, spiegazione;
- **utente** = approvazione.

La prossima priorità non è aggiungere AI: è chiudere la migrazione a SolidCraft,
portare il viewer a `tri_face`, e costruire il primo ciclo 2.5D completo
(import → feature → operazione → toolpath → simulazione → post).


---

## 17. Documenti correlati

- [TOOLPATH_ENGINE_PRINCIPLES.md](TOOLPATH_ENGINE_PRINCIPLES.md) — clean-room,
  tool-aware, chip-aware, finish-aware, optimization-aware.
- [OPEN_SOURCE_CAM_LANDSCAPE.md](OPEN_SOURCE_CAM_LANDSCAPE.md) — cosa esiste
  nell’open source e cosa manca.
- [OPEN_SOURCE_CAM_LESSONS.md](OPEN_SOURCE_CAM_LESSONS.md) — lezioni sui sette
  punti: feature parity, planner/RAG, UX, 4-assi, licenze, decision intelligence.
- [ADR-001-solidcraft-kernel.md](ADR-001-solidcraft-kernel.md) — decisione kernel.
- [SOLIDCRAFT_STEP_ANALYSIS.md](SOLIDCRAFT_STEP_ANALYSIS.md) — import STEP.
- [SOLIDCRAFT_PYTHON_BINDING.md](SOLIDCRAFT_PYTHON_BINDING.md) — binding PyO3.
- [SOLIDCRAFT_FINE_MESH_BENCH.md](SOLIDCRAFT_FINE_MESH_BENCH.md) — mesh fine.
