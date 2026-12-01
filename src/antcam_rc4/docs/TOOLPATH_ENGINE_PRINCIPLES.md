# Toolpath engine — principi, clean-room e algoritmo

> Documento di intenti e architettura.
> Non è una guida a copiare codice open source.
> È la base per scrivere un motore toolpath proprio, tool-aware e verificabile.

---

## 1. Intento

AntCAM non deve nascere come “porting” di un CAM esistente.

Non vogliamo:

- copiare codice GPL/AGPL/LGPL;
- tradurre implementazioni esistenti;
- ereditare strategie di pocketing/profiling pensate per altri vincoli;
- dipendere da licenze o attribuzioni per il core;
- adottare algoritmi “scatola nera” solo perché sono disponibili.

Vogliamo:

- un motore **clean-room**;
- basato su meccanica del taglio, geometria computazionale e ottimizzazione;
- **tool-aware**: la strategia dipende dall’utensile reale, non solo dal tipo;
- **chip-aware**: tiene conto di truciolo, evacuazione, calore, rubbing;
- **finish-aware**: separa roughing e finitura, controlla scallop e qualità;
- **optimization-aware**: ordina path e operazioni con una funzione di costo;
- **verification-aware**: simula e valida prima di esportare.

La regola:

> **Nessun path viene generato “per simmetria” o “per offset” senza dimostrare che
> l’utensile scelto può eseguirlo, che il truciolo si evacua, che la potenza basta,
> che la finitura è raggiunta e che il percorso è migliore di un’alternativa.**

---

## 2. Cosa rifiutiamo dei CAM “classici”

### 2.1 Pocketing = offset concentrici

L’approccio classico:

```text
contorno → offset verso l'interno → loop concentrici → plunge verticale
```

È semplice, ma ignora:

- diametro e geometria reale dell’utensile;
- capacità di taglio al centro;
- angolo di rampa/elica;
- engagement radiale/assiale;
- truciolo e evacuazione;
- isole, gole, pareti sottili;
- finitura e stock allowance;
- potenza e deflessione;
- ordine e link moves.

### 2.2 Plunge verticale di default

Un utensile **non center-cutting** non può entrare verticalmente.

Un utensile a 1 tagliente per plastica può:

- bruciare;
- impastare il truciolo;
- rompersi;
- lasciare un segno d’ingresso.

L’ingresso deve essere una **decisione**, non un default:

- plunge verticale;
- rampa lineare;
- rampa a zig-zag;
- elica;
- pre-foro;
- trocoidale;
- ingresso laterale.

### 2.3 “Un’operazione per feature”

La maggior parte dei CAM espone:

- Pocket;
- Profile;
- Slot;
- Adaptive;
- Surface;
- ...

e l’utente sceglie l’operazione. Noi vogliamo separare:

```text
Feature + Tool + Material + Machine + Intent
        ↓
Capability & constraint solver
        ↓
Motion primitive composition
        ↓
Toolpath
```

L’operazione è un **output**, non un input obbligatorio.

### 2.4 Feed/speed statici

Un feed costante su tutto il path ignora:

- engagement variabile in curva;
- accelerazioni;
- angoli;
- finitura;
- truciolo;
- potenza;
- usura.

Il feed deve essere modulato, con limiti macchina.

### 2.5 Ordine greedy

Nearest-neighbor è un fallback, non una strategia.

L’ordine deve considerare:

- distanza;
- retract;
- stay-down;
- cambi utensile;
- precedenze;
- collisioni;
- usura;
- tempo;
- finitura.

---

## 3. Dal “tipo di operazione” al “tool capability”

### 3.1 Modello utensile unificato

Oggi abbiamo:

- `ToolSpec` nel calcolatore;
- `ToolModel` + `Tool` nel registro utensili.

Per il CAM devono essere **la stessa entità** o viste dello stesso asset.

Proposta:

```text
ToolAsset
├── catalog: ToolModel
├── physical: Tool (ID, regrind, stato)
├── geometry: diametro, flutes, corner radius, ball, V, tip, flute length
├── capability: center_cutting, plunge, ramp, helix, max ramp angle
├── dynamics: stickout, L/D, deflection, chatter risk
├── wear: wear_score, remaining_life
└── cost: purchase cost, regrind cost
```

Il toolpath engine consuma `ToolAsset`, non un preset separato.

### 3.2 Campi di capability

| Campo | Perché serve |
|---|---|
| `center_cutting` | decide se può plunge verticale |
| `plunge_capable` | abilita/disabilita entry verticale |
| `ramp_capable` | abilita rampa |
| `helix_capable` | abilita elica |
| `max_ramp_angle_deg` | evita rampe troppo ripide |
| `flute_length_mm` | limita ap |
| `stickout_mm` | deflessione/collisione |
| `max_axial_engagement_mm` | evita taglio oltre i taglienti |
| `max_radial_engagement_mm` | evita full slot non voluto |
| `chip_evacuation` | O-flute/upcut/downcut/compression |
| `coating` | usura, temperatura, materiale |
| `wear_score` | scelta utensile e feed |
| `remaining_life` | pianificazione sostituzione |

### 3.3 Material capability

Per ogni materiale:

- famiglia (legno, plastica, alluminio);
- `kc`, `mc`, `Vc`, `fz`;
- tendenza a melting/built-up edge/tear-out;
- abrasività;
- sensibilità al calore;
- cooling consigliato;
- chip evacuation critica;
- direzione fibra per legno.

La strategia non è “pocketing”: è **pocketing di quel materiale con quell’utensile**.

---

## 4. Entry / exit: matrice di decisione

### 4.1 Entry

| Condizione | Entry consentito |
|---|---|
| utensile center-cutting + materiale ok | plunge verticale |
| utensile non center-cutting | ramp / helix / pre-drill / lateral |
| utensile con helix capability | elica |
| spazio limitato | rampa corta o pre-foro |
| plastica termica | evitare dwell, preferire rampa/elica con air blast |
| alluminio | rampa/elica, evacuazione chips |
| legno | rampa/elica, evitare bruciature |
| V-bit | non plunge profondo; ingresso controllato |
| drill | solo assiale |

### 4.2 Exit

- lead-out tangente;
- retract a clearance;
- evitare segni sul pezzo;
- evitare di trascinare truciolo;
- se possibile stay-down verso il prossimo loop.

### 4.3 Regole hard

- utensile non center-cutting → **mai** plunge verticale;
- utensile non helix-capable → **mai** elica;
- ap > flute length → rifiuto;
- stickout/L/D fuori limite → warning/blocco;
- potenza > disponibile → rifiuto o de-rating;
- collisione → rifiuto.

---

## 5. Area clearing (pocketing) da primi principi

### 5.1 Geometria

Input:

- contorno esterno;
- isole;
- pareti;
- profondità;
- stock;
- tolleranza;
- utensile;
- materiale.

Passi:

1. **Offset tool-aware**: raggio utensile + stock allowance + finish allowance.
2. **Corner fit check**: l’utensile entra nei corner? Se no, rest machining o tool più piccolo.
3. **Medial axis / straight skeleton / Voronoi** per capire le zone centrali e le distanze minime.
4. **Decomposizione** in regioni semplici (isole, gole, tasche aperte/chiuse).
5. **Selezione strategia**:
   - offset concentrico per tasche semplici e superficiali;
   - adaptive/constant engagement per roughing profondo;
   - trocoidale per slot e gole;
   - rest machining per angoli non raggiunti;
   - finishing separato.
6. **Generazione motion primitives**:
   - entry;
   - clearing;
   - link;
   - exit.
7. **Verifica**:
   - gouge;
   - collisione;
   - engagement;
   - potenza;
   - truciolo;
   - finitura.

### 5.2 Non “offset e basta”

L’offset puro produce:

- engagement variabile;
- full-width cut in alcuni tratti;
- angoli non raggiunti;
- passate inutili;
- link lunghi;
- rischio utensile.

Noi vogliamo:

- engagement controllato;
- costo per passata;
- scelta della strategia in base a geometria/utensile/materiale;
- rest machining;
- finishing separato.

### 5.3 Adaptive / constant engagement

Non è “un’operazione”. È un **solver**:

- stima l’engagement lungo il path;
- modifica il path o il feed per mantenerlo in un range;
- evita full slot;
- distribuisce calore e usura;
- usa entry appropriate.

Implementazione possibile:

- offset multipli + grafo di passate;
- griglia di stock + search;
- medial axis + passate;
- trochoidal per regioni strette.

### 5.4 Rest machining

Dopo il roughing:

- calcola stock residuo (heightfield/SDF);
- trova regioni non raggiunte;
- genera passate con utensile più piccolo;
- evita di rifare tutto.

### 5.5 Finishing

- stock allowance;
- passata di finitura con engagement controllato;
- scallop per ball/bull;
- direzione di taglio;
- lead-in/out;
- corner blending;
- spring pass se necessario;
- verifica rugosità.

---

## 6. Path optimization

### 6.1 Costo

```text
J = w_t · tempo
  + w_w · usura
  + w_c · costo utensile
  + w_ch · cambi utensile
  + w_r · rischio
  + w_q · penalità qualità
```

### 6.2 Livelli

1. **Micro**: ordine dei loop/passate dentro un’operazione.
2. **Meso**: ordine delle operazioni/feature.
3. **Macro**: setup, orientamenti, utensili.

### 6.3 Tecniche

- nearest-neighbor come fallback;
- 2-opt / Or-opt;
- TSP/VRP con OR-Tools;
- CP-SAT per assegnazione utensili e sequenza;
- beam search per alternative;
- collision-aware link graph.

### 6.4 Link moves

- stay-down se sicuro;
- clearance altrimenti;
- evitare retract inutili;
- evitare di passare sopra fixture;
- considerare accelerazioni.

---

## 7. Verifica e simulazione

### 7.1 Stock model

- heightfield per 2.5D;
- sparse voxel/SDF per 3D;
- swept volume utensile;
- engagement calcolato dallo stock residuo, non solo dalla geometria.

### 7.2 Hard gates

- gouge;
- collisione;
- stock detached;
- stale evidence;
- reach/inviluppo;
- potenza;
- post-conditions.

### 7.3 Loop

```text
candidate → toolpath → simulate → metrics → accept/reject → next candidate
```

La simulazione non è solo un report finale: è parte del processo di scelta.

---

## 8. Clean-room: come lavorare senza contaminazione

### 8.1 Regole

1. Non leggere il codice GPL/AGPL/LGPL per implementare.
2. Studiare paper, standard, manuali, documentazione pubblica, comportamento
   osservabile.
3. Scrivere una **specifica** con equazioni, assunzioni, invarianti, test vectors.
4. Implementare dalla specifica, non dal codice.
5. Tenere un `PROVENANCE.md` per ogni algoritmo.
6. Un revisore verifica che non ci sia codice derivato.
7. Se serve studiare un comportamento, farlo black-box e documentarlo.
8. Nessun copy-paste, nessuna traduzione riga-per-riga, nessun rename.

### 8.2 Fonti lecite

- libri e paper (Shaw, Boothroyd, Altintas, Budak, Trent, Csanády, ecc.);
- standard ISO;
- manuali manufacturer;
- documentazione pubblica;
- test e misure proprie;
- open data / open access.

### 8.3 Patent landscape

Attenzione:

- un’idea pubblica non è automaticamente libera da brevetti;
- alcune strategie adaptive/trochoidal/constant engagement possono avere brevetti;
- prima di productizzare, fare una **freedom-to-operate** review;
- documentare la scelta e l’eventuale design-around.

Non è consulenza legale: è un rischio da mettere nel piano.

---

## 9. Piano di ricerca e implementazione

### Fase 1 — Tool capability model

- unificare `ToolSpec` e `ToolModel`/`Tool`;
- definire `ToolAsset` e `ToolCapability`;
- test: center-cutting, ramp, helix, flute length, stickout.

### Fase 2 — Entry/exit decision engine

- matrice entry;
- test: utensile non center-cutting non può plunge;
- test: V-bit non plunge profondo;
- test: drill solo assiale;
- test: collisione/clearance.

### Fase 3 — Area clearing

- offset tool-aware;
- corner fit;
- medial axis/decomposizione;
- strategie offset/adaptive/trochoidal;
- rest machining;
- test geometrici e di engagement.

### Fase 4 — Finishing

- stock allowance;
- scallop;
- lead-in/out;
- direzione;
- test di rugosità/scallop.

### Fase 5 — Path optimization

- cost model;
- 2-opt/TSP/CP-SAT;
- link moves;
- test tempo/retract/tool change.

### Fase 6 — Simulation-in-the-loop

- heightfield/SDF;
- engagement;
- collisioni;
- candidate evaluation.

### Fase 7 — AI decision layer

- candidate generation;
- evidence;
- explainability;
- wear-aware tool selection;
- fallback.

---

## 10. Metriche

- tempo ciclo;
- numero retract;
- numero cambi utensile;
- engagement medio/massimo;
- potenza massima;
- deflessione;
- scallop;
- usura stimata;
- rischio collisione;
- acceptance rate;
- override rate;
- tempo al primo toolpath.

---

## 11. Cosa non fare

- Non usare “pocketing = offset” come unica strategia.
- Non usare plunge verticale come default.
- Non ignorare il tool profile.
- Non ignorare il materiale.
- Non ignorare il truciolo.
- Non ignorare la finitura.
- Non ordinare i path con nearest-neighbor e chiamarlo “ottimizzato”.
- Non copiare codice copyleft.
- Non implementare da codice GPL “cambiando i nomi”.
- Non assumere che un’idea pubblica sia libera da brevetti.

---

## 12. Conclusione

Il nostro motore toolpath non deve essere un catalogo di operazioni copiate.
Deve essere un **sistema di composizione di motion primitives** guidato da:

```text
ToolAsset + Material + Feature + Machine + Intent
        ↓
capability & constraints
        ↓
strategy selection
        ↓
motion primitives
        ↓
verification
        ↓
optimized toolpath
```

La differenza non è “abbiamo il pocketing”.
La differenza è:

> **sappiamo perché quel pocketing è sicuro, efficiente, evacuabile,
> finibile e migliore di un’alternativa — con quell’utensile, quel materiale,
> quella macchina e quello stato di usura.**

Questa è la base per un CAM che non dipende da licenze copyleft e non eredita
strategie banali.


---

## 13. Stato implementazione — Fase 1

Implementato in:

```text
src/antcam_rc4/src/antcam_rc4/toolpath/
├── __init__.py
└── capabilities.py
```

Contenuto:

- `ToolAsset`: vista canonica geometria + capability + usura + stato;
- `ToolAsset.from_tool_spec(...)`;
- `ToolAsset.from_tool_model(...)`;
- `ToolAsset.from_registry(...)` con wear_score dal registro utensili;
- `MaterialContext`;
- `FeatureAccess`;
- `EntryMethod` (plunge, ramp, helix, predrill, lateral);
- `EntryDecision` con candidate, blocked reasons, warnings, parametri;
- `ExitDecision` con retract/lead-out/stay-down;
- `decide_entry(...)`;
- `decide_exit(...)`;
- default capability conservativi per tipo di utensile.

Hard gates già attivi:

- utensile retired/broken → entry bloccato;
- wear_score ≥ 1.0 → entry bloccato;
- depth > flute_length → bloccato;
- depth > max_axial_engagement → bloccato;
- depth > stickout → bloccato;
- utensile non center-cutting → plunge mai selezionato;
- V-bit → solo rampa;
- drill → plunge;
- helix richiede raggio tasca sufficiente;
- rampa richiede spazio sufficiente;
- L/D > 6 → warning.

Test:

```text
12 passed  tool capabilities
35 passed  tutti i test RC4
```

Prossimo passo della Fase 2: usare `ToolAsset` nel calcolatore e nel
toolpath engine, poi costruire il primo `area clearing` tool-aware.


---

## 14. Stato implementazione — Fase 2

Implementato in:

```text
src/antcam_rc4/src/antcam_rc4/toolpath/
├── capabilities.py   # Fase 1
└── area_clearing.py  # Fase 2
```

### Cosa fa

- Offset tool-aware: `raggio utensile + stock allowance + finish allowance`.
- Isole: i fori vengono espansi dello stesso offset.
- Loop concentrici a stepover controllato.
- Ordinamento deterministico nearest-neighbor.
- Entry decision via `decide_entry` (ramp/helix/plunge/predrill/lateral).
- `depth_passes = ceil(depth / stepdown)`.
- Metriche: loop count, lunghezza totale, area cleared, offset, stepover.
- Warning per:
  - tool che non entra;
  - stepover clampato;
  - stepover > 75% del diametro;
  - finish allowance lasciata;
  - entry bloccato;
  - loop troppo piccoli;
  - regione invalida riparata.

### Cosa non fa ancora

- adaptive/constant engagement vero;
- rest machining;
- trochoidal;
- finishing;
- link moves 3D;
- Z motion;
- G-code.

Queste sono le fasi successive.

### Integrazione calcolatore

`calculate(...)` accetta ora `ToolSpec | ToolAsset`:

```python
asset = ToolAsset.from_tool_spec(TOOLS["flat_3_175_2f"])
result = calculate(asset, material, machine, operation, ...)
```

Se l’asset ha `wear_score ≥ 0.85`, il calcolatore aggiunge un warning.
Se è `retired`/`broken`, rifiuta il calcolo.

### Test

```text
9 passed   area clearing
10 passed  calculator (incl. ToolAsset)
47 passed  tutti i test RC4
```

Prossimo passo Fase 3: adaptive/constant engagement, rest machining e
finishing tool-aware.


---

## 15. Stato implementazione — Fase 3

Vedi il piano dedicato: [PLAN_FASE_3_TOOLPATH.md](PLAN_FASE_3_TOOLPATH.md).

Implementato:

- `ordering.py`: nearest-neighbor + 2-opt con costo retract-aware;
- `trochoidal.py`: primitiva trochoidale per slot;
- `rest.py`: rest region e rest machining;
- `finishing.py`: contour finishing con scallop;
- `engagement.py`: stima areale di engagement.

Test: 57 passed totali, ruff pulito.

Non ancora implementato:

- adaptive/constant engagement vero;
- rest stock-aware (heightfield/SDF);
- finishing 3D;
- Z motion/G-code;
- collisioni e link moves nel planner.

Prossimo passo: adaptive/constant engagement e simulazione heightfield
nel loop di candidate evaluation.
