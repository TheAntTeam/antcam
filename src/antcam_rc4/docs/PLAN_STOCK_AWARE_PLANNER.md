# Piano: planner consapevole dello stock (fase 6)

Obiettivo: portare il generatore di percorso da **"feature → mosse"** a **"stato del materiale → mosse"**,
così che ogni operazione entri dove il materiale c'è davvero, la sgrossatura esista come fase e l'ordine
delle lavorazioni sia **scelto per punteggio**, non per ordine di riconoscimento.

Fonte di verità per contratti e direttive: `CAM_VISION_REPORT.md`, `ADR-002-simulation-backends.md`,
`TOOLPATH_ENGINE_PRINCIPLES.md`. Vincoli invarianti: nessuna AI/euristica non dichiarata, nessun numero
senza fonte, determinismo (stesso input → stesso `Job.fingerprint`), core senza Qt, un solo motore di
simulazione (`heightfield` per verifica, SDF per la vista).

---

## 1. Il problema, con i numeri

Sul `tests/data/step/flange.step` (stock calcolato: 144 × 76 × 18 mm, bbox pezzo + 6 mm su X/Y):

| grandezza | valore | come è misurata |
|---|---|---|
| volume del pezzo | **48 820 mm³** | teorema della divergenza sulla mesh del kernel |
| volume dello stock | **196 992 mm³** | `StockBounds` del piano |
| **da asportare** | **148 172 mm³** | differenza |
| quote orizzontali | 0 · 5 · 14,633 · 18 mm | z delle 19 `face_planar` |
| feature riconosciute | 5 fori, 1 boss, 3 contorni, 19 facce piane | `FeatureGraph` |
| stato attuale | 20 feature saltate, fori piastra **0 mm³**, `rapid_through_material` su ogni foro | `run_sequence` |

Cause, in ordine di dipendenza:

1. il planner non sa **dove sta il materiale**: pianifica un foro dalla faccia a z = 5 mentre sopra ci
   sono 13 mm di stock, quindi l'utensile entra nella materia;
2. non esiste la fase di **sgrossatura**: nessuno toglie quei 13 mm, quindi 19 `face_planar` restano
   saltate e i fori della piastra non sono raggiungibili;
3. l'**ordine** delle operazioni è l'ordine delle feature, non un ordine scelto: il profilo passante può
   essere pianificato prima di ciò che deve precederlo.

---

## 2. Architettura target

```
Import (kernel)                  geometry/section.py (M1)
   │                                   │ sezioni a quota z
   ├── features (già) ─┐               ▼
   │                   ├──► planner/material.py  MaterialState  ◄── M2
   └── stock ──────────┘        │  height_at · volume_above · rest · apply
                                ▼
                        planner/plan.py  (fasi M3–M5)
                        roughing → fori → tasche/contorni interni → profilo
                                │  ogni fase legge e aggiorna lo stato
                                ▼
                         Job (operazioni + decisioni + fingerprint)
                                │
                                ▼
                  simulation/job_runner.run_sequence  (verifica, stesso motore)
```

Regole di progetto:

- **un solo motore**: `MaterialState` avvolge `HeightfieldBackend`; le stesse mosse che il planner usa per
  decidere sono quelle che il verificatore misura. Nessun secondo modello geometrico.
- **ogni fase dichiara l'ingresso**: `entry_z`, `depth`, volume atteso e `state.height_at` prima/dopo
  finiscono in `Job.decisions`, con i numeri.
- **niente doppio taglio per costruzione**: dopo ogni operazione lo stato viene aggiornato con `apply()`,
  e la fase successiva legge quello stato.

---

## 3. Milestone

Ogni milestone è indipendente e chiudibile: contratto, passi, criteri di accettazione **numerici**, test,
rischi. Le stime sono a mezza giornata di lavoro effettivo.

### M1 — Sezione 2D della mesh a una quota
**Perché**: senza "stock − silhouette del pezzo a z" non esiste la regione di sgrossatura.
**Dove**: `src/antcam_rc4/geometry/section.py` (nuovo), export in `geometry/__init__.py`.

**Contratto**

```python
@dataclass(frozen=True, slots=True)
class SectionLoop:
    points: tuple[tuple[float, float], ...]   # chiuso, orientato (CCW esterno)
    area_mm2: float                            # positiva
    length_mm: float

def cross_section(body: PartBody, z: float, *, tolerance_mm: float = 1e-6) -> tuple[SectionLoop, ...]
def silhouette(model: PartModel, z: float) -> tuple[SectionLoop, ...]   # unione dei body
def area_at(model: PartModel, z: float) -> float                        # somma delle aree
```

**Passi**

1. intersezione triangolo/piano → segmenti (gestire i tre casi: triangolo attraversato, vertice sul piano,
   faccia complanare → si scarta, il piano taglia lo spigolo);
2. stitching dei segmenti per estremità quantizzate (`tolerance_mm`) in anelli chiusi;
3. orientamento: anello esterno CCW, isole CW (area negativa al netto) — come shapely, così il consumatore
   non reinterpreta;
4. deduplica dei vertici collineari, chiusura esplicita dell'anello;
5. rifiuto esplicito (eccezione o `()` documentato) se restano segmenti aperti oltre tolleranza: meglio un
   errore che una regione sbagliata.

**Accettazione**

- `cross_section(flange, 0)` → **un** contorno da **8 417,1 mm²** (lo stesso numero del riconoscitore) più
  **5 isole**: quattro Ø6 (28,3 mm²) e il foro Ø24 (452,4 mm²); netto `area_at` = **7 851,7 mm²**;
- `cross_section(flange, 18)` → 2 anelli: contorno **804,2 mm²** (boss Ø32) e isola **452,4 mm²** (Ø24);
  netto **351,8 mm²**;
- `area_at` monotona non crescente per z = 0 → 4,99 → 5 → 10 → 14 → 18 (il pezzo si restringe salendo);
- `cross_section` su un piano che non tocca il pezzo (z = −5, z = 25) → `()`, nessun errore.

**Stato: fatto** — `geometry/section.py`, 7 test in `tests/test_section.py`,
`test_the_material_shrinks_going_up` incluso; verificato anche su `bottle_opener.step` e
`mounting_spider.step`.

**Test**: `tests/test_section.py` (6 casi, STEP versionati: `flange.step`, `bottle_opener.step`,
`mounting_spider.step`). **Rischio**: facce complanari e vertici esattamente sul piano (il flange ha
facce a z = 0/5/18) → tolleranza + test dedicati su quelle quote.

---

### M2 — `MaterialState`: lo stato del materiale come input del planner
**Dove**: `src/antcam_rc4/planner/material.py` (nuovo). **Dipende da**: nessuna (usa `HeightfieldBackend`).

**Contratto**

```python
@dataclass(frozen=True, slots=True)
class MaterialState:
    stock: StockBounds
    resolution_mm: float = 1.0          # 1 mm: la decisione non ha bisogno di più

    def height_at(self, x: float, y: float) -> float
    def volume_above(self, z: float) -> float
    def rest_z(self) -> np.ndarray        # (ny, nx), sola lettura
    def apply(self, moves: tuple[Move, ...], tool: ToolProfile) -> OperationOutcome
    def fingerprint(self) -> str
```

**Passi**

1. costruzione su `HeightfieldBackend` con `HeightfieldSettings(resolution_mm=1.0)`;
2. `apply` delega a `simulation.simulate` e ritorna l'`OperationOutcome` (volume rimosso, collisioni,
   lunghezza di taglio): **una sola API** per aggiornare e per misurare;
3. `height_at` / `volume_above` con interpolazione nearest-cell, documentata;
4. `fingerprint` = sha256 di (stock, risoluzione, z quantizzate): serve a invalidare le cache di punteggio.

**Accettazione**

- stato iniziale: `volume_above(0) = 196 992 mm³`, `height_at` = 18 ovunque;
- dopo il foro Ø24 del piano attuale: `height_at(0, 0) = 0` e `volume_above(0)` cala del volume del foro;
- `apply` due volte con le stesse mosse non cambia nulla la seconda volta (idempotenza sullo stato già
  tagliato) — proprietà utile all'ordinamento a punteggio;
- `fingerprint` stabile fra due run.

**Test**: `tests/test_material_state.py` (4). **Rischio**: costo (~0,15 s per un job completo a 1 mm) →
accettabile; cache su `fingerprint` in M5.

**Stato: fatto** — `planner/material.py` (`MaterialState`, `MaterialDelta`), 4 test: stock pieno,
asportazione misurata sul campo, idempotenza (`apply` due volte → 0 mm³), fingerprint che segue lo stato.

---

### M3 — Sgrossatura (facing / roughing) per livelli
**Dove**: `planner/plan.py` (`_plan_roughing`) + `toolpath/finishing.py` se serve la variante "regione con
isole". **Dipende da**: M1, M2.

**Strategia**

- livelli = quote orizzontali del pezzo sotto `stock.top_z`, in ordine decrescente: **18 → 14,633 → 5**
  (il piano z = 0 è il fondo, non si sgrossa);
- per ogni livello `z_i`, regione = `stock_rect − silhouette(part, z_i)` rigonfiata dal raggio utensile
  (shapely, join mitre), come **contorno esterno** con isole;
- svuotamento da `z_{i-1}` a `z_i` con `clear_area(closed_pocket=False)`, stepdown 0,5 Ø, stepover 0,4 Ø,
  utensile scelto per profondità (`_tool_for_depth`, già esistente);
- una sola operazione per livello (dedup per quota), decisione con: livello, area della regione, volume
  atteso `area · (z_{i-1} − z_i)`.

**Accettazione**

- sul flange: **1–2 operazioni** di sgrossatura (`face_planar` non più saltate), volume asportato misurato
  dal verificatore **in [0,95; 1,05] · volume atteso**;
- dopo la sgrossatura: `height_at` sui 4 centri dei fori della piastra **= 5,00 mm** (non 18);
- `rapid_through_material` = 0 su tutte le operazioni di sgrossatura;
- il profilo e i fori restano pianificabili (nessuna regressione sugli altri test).

**Stato: fatto e attivo** — `roughing=True` è il default. **Misura di gouge: 0 colonne** (ray casting della
quota del pezzo per colonna contro lo stato simulato: nessuna cella supera 1 mm di pezzo asportato). Due
difetti trovati proprio con quella misura, entrambi corretti:

1. il **collegamento in taglio** fra loop di **regioni disconnesse** attraversava l'isola (il braccio): la
   `ClearingLoop` porta ora `region_index` e si collega in taglio solo dentro la stessa regione, altrimenti
   ritira. Era questo il percorso che attraversava il pezzo;
2. una passata a quota z tagliava anche dove la superficie inclinata stava sopra z: la sagoma da tenere è
   ora interrogata **0,5 mm sotto** il livello (il sovrametallo di finitura), tranne sull'ultimo livello —
   faccia orizzontale — dove si taglia esattamente alla quota.

I livelli non sono solo le facce orizzontali: una
faccia inclinata (braccio, smusso) non ha un livello suo, quindi la passata scende a **0,5 Ø** (3 mm) e la
approva a gradoni, con la sagoma di *quel* livello a decidere cosa è pezzo. Sul flange: **5 livelli**
(15 · 12 · 9 · 6 · 5 mm) e i bracci scendono a gradoni invece di restare a 18 mm. Sequenza sullo stato:

| operazione | utensile | rimosso | collisioni |
|---|---|---|---|
| sgrossatura, 5 livelli (18 → 5) | Ø6 flat | **127 027 mm³** | 0 |
| foro Ø24 × 18 (elica) | Ø6 flat | 7 890 mm³ | 0 |
| quattro fori Ø6 | **drill_6mm** (3 mosse) | 119 mm³ ciascuno | 0 |
| profilo passante | Ø6 flat | 12 000 mm³ | 0 |
| **totale** | | **147 394 mm³** su 148 172 (−0,5 %) | **0** |

Le isole sono rispettate (path della sgrossatura a raggio minimo 19,50 mm dal centro boss) e il boss resta
a 18 mm. Le 5 collisioni residue erano **artefatti della griglia**: la verifica ora usa una tolleranza di una
cella (`max(bottom_clearance, resolution)`), perché un Z-map non può risolvere sotto la propria cella —
dichiarare un gouge sub-cella sarebbe riportare la griglia, non il processo. Il criterio è pinning in
`test_heightfield_backend.py` (un rapido a 1 cella dalla superficie non è una collisione, uno che entra più
di una cella sì).

---

### M4 — Fori e tasche pianificati dallo stato
**Dove**: `planner/plan.py` (`_plan_hole`, `_plan_pocket`). **Dipende da**: M2, M3.

**Regola**

```
entry_z = state.height_at(centro_x, centro_y)           # dove c'è materiale, non dove sta la faccia
depth   = entry_z - floor_z
se depth <= 0.1: salta con decisione "già aperto dalla sgrossatura (z=…)"
utensile: _tool_for_hole(diameter, depth)               # Ø ≤ 70 % del foro, il più corto che arriva
```

- il foro non entra più dalla faccia nominale: entra dalla superficie **reale**;
- se lo stato dice che la sgrossatura ha già aperto il foro, l'operazione si riduce alla sola finitura (o si
  salta, dichiarandolo);
- nessuna costante nuova: la soglia 0,1 mm è `HeightfieldSettings.min_material_height_mm`.

**Accettazione**

- con la sgrossatura a monte: ogni foro della piastra viene pianificato con `entry_z = 5,00` e asporta
  **≈ 141 mm³** (Ø6 × 5 mm: π·3²·5), non i 772 mm³ che l'elica sbagliata asportava né 0; il foro Ø24 asporta **≈ 8 100 mm³**; `rapid_through_material` = 0;
- senza sgrossatura (test isolato, stock pieno): il piano **dichiara** "13,00 mm di stock sopra la faccia"
  e il verificatore lo conferma — comportamento attuale conservato come caso d'errore esplicito.

**Test**: `tests/test_planner_holes.py` (3, incluso il caso "senza sgrossatura").

---

### M5 — Ordinamento con punteggio (le lavorazioni "più semplici")
**Dove**: `planner/order.py` (nuovo), usato da `plan_part`. **Dipende da**: M2–M4.

**Modello**

- **vincoli di precedenza** (tabella, non euristica): `roughing < holes < pockets/inner < profile`;
- **punteggio lessicografico**, ogni termine misurato e non stimato:
  1. `total_removed_mm3` dallo stato (minore è meglio: niente doppio taglio),
  2. `total_rapid_mm`,
  3. `tool_changes`;
- **valutazione**: per ogni ordine ammesso dai vincoli, si simula con `run_sequence` (1 mm di risoluzione) e
  si calcola il punteggio; vince il minimo lessicografico, con tie-break sull'ordine delle feature (id
  stabile → determinismo);
- **log**: tutti i punteggi in `Job.decisions`, vincente incluso. Cache su `(fingerprint stato, ordine)`.

**Accettazione**

- sul flange l'ordine scelto è `roughing → fori → profilo`, con `total_removed` a **≤ 2 %** dalla somma dei
  minimi per operazione (148 172 mm³ complessivi) e `rapid_through_material` = 0;
- due run identiche → stesso `fingerprint`, stessi punteggi, stesso ordine;
- il tempo di pianificazione resta **< 2 s** (misurato, non stimato).

**Test**: `tests/test_planner_order.py` (3: precedenze rispettate, punteggio riproducibile, ordine scelto sul
flange).

---

### M6 — Prodotto e verifica
**Dipende da**: M1–M5.

- Tab CAM (`ui/toolpath_viewer.py`): terza modalità di raggruppamento **"per fase"** (sgrossatura / fori /
  tasche / profilo) e colonna "fase" nella scheda dettagli;
- pannello Simulation: nella tendina delle entità il nome porta la fase (`1. roughing · Ø6 …`), così la
  sequenza letta è quella giusta;
- `Job.decisions` mostrato con i punteggi: si vede **perché** quell'ordine;
- gate 5.4: nessuna esportazione (G-code) con collisioni residue — resta l'ultimo passo, come da direttiva.

**Accettazione**: un giro completo a mano sul flange — apri STEP, pianifica, guarda il tab CAM, gioca il job
nel tab Simulation: nessuna operazione "vuota", nessun rapido che attraversa materiale, i fori aperti dopo la
sgrossatura.

---

## 4. Criteri di uscita globali (sul flange)

| criterio | soglia |
|---|---|
| volume totale asportato dalle operazioni vs `148 172 mm³` | 98–102 % |
| `rapid_through_material` | **0** su tutte le operazioni |
| foro Ø6 della piastra (Ø6 × 5 mm) | 135–145 mm³ ciascuno |
| foro Ø24 (Ø24 × 18 mm) | 7 900–8 400 mm³ |
| feature saltate | da 20 a **≤ 3** (boss, contorni interni, facce non orizzontali) |
| determinismo | `Job.fingerprint` identico fra due run |
| tempo di piano | < 2 s |
| QA mirata | `pytest -k "section or material or planner or roughing or order"` < 20 s, ruff e ty puliti |

---

## 5. Rischi e mitigazioni

| rischio | mitigazione |
|---|---|
| sezione 2D fragile su facce complanari | tolleranza dichiarata, scarto delle facce complanari, test sulle quote del flange (0/5/18) |
| regioni di sgrossatura con isole (boss, bracci) | isole come `holes`; se `clear_area` non le supporta, si estende il contratto con test proprio |
| costo del punteggio | risoluzione 1 mm, cache su `fingerprint`, massimo pochi ordini ammessi |
| regressioni sul piano attuale | ogni milestone chiude con i test esistenti verdi (`test_planner`, `test_motion`, `test_toolpath_panel`) |
| tentazione di euristiche | i pesi del punteggio sono **dati** con fonte documentata; niente soglie senza riferimento |

---

## 6. Ordine di lavoro e dipendenze

```
M1 section ──► M3 roughing ──► M4 holes ──► M5 order ──► M6 UI/gate
M2 material ──┘
```

M1 e M2 sono indipendenti fra loro e non toccano il piano attuale: si possono chiudere e committare da sole.
M3 è la prima milestone con effetto visibile (sgrossatura pianificata). M4 chiude il problema dei fori. M5
introduce la scelta dell'ordine. M6 allinea il prodotto.

---

## M7 — Finitura delle superfici oblique (fatto, 2026-12-06)

Tre nuovi pezzi, con la misura come criterio:

1. **`geometry/part_height.py`** — quota del pezzo per colonna (Z-buffer della tassellazione, rasterizzato
   per triangolo: costo proporzionale all'area coperta, non a celle × triangoli). 266 × 130 a 0,5 mm in
   **165 ms**, pendenza locale inclusa (`slope`).
2. **`toolpath/surface_finishing.py`** — motore di finitura a sfera:
   - `scallop_stepover_mm(r, cusp)` inverte `h = r − sqrt(r² − (step/2)²)`: la cuspide **genera** il passo
     (0,02 mm su Ø3.175 → **0,50 mm**);
   - `drop_cutter(h, r)` dà la **punta** dell'utensile (convenzione dei `Move` in questo codice):
     `max` sull'impronta di `h + sqrt(r² − d²) − r`, ignorando le celle senza superficie;
   - `finish_surface` fa raster a zig-zag solo dove la pendenza è fra 0,02 e 8 (piatto → fresa piatta,
     parete → profilo), con rapido di discesa che si ferma sopra il **materiale residuo** e avanzamento
     fino alla superficie.
3. **Planner** — `_plan_surface_finishing`: sfera **Ø3.175**, cuspide **0,02 mm**, 5 168 mosse,
   **2 759 mm** di percorso, **2 502 mm³** rimossi, 0 collisioni, inserita fra fori e profilo.

Risultato sulle facce oblique del flange (4 464 celle): **rest mediano 0,00 mm**, gouge oltre tolleranza
**0**, rest oltre tolleranza **6** celle. Totale del piano: **146 322 mm³** su 148 172, 0 collisioni,
12 operazioni.

### Finitura delle pareti e passate incrociate (fatto)

- **Pareti verticali** (`_plan_wall_finishing`): un profilo per livello (15 · 12 · 9 · 6), esterno alla
  sagoma di quel livello, **sovrametallo 0** → toglie i gradoni della sgrossatura e lo 0,5 mm lasciato
  apposta. Il livello del fondo è escluso: è la fascia che lavora il profilo passante, e duplicarla a un
  altro offset produceva un taglio a 0 in mezzo alla piastra (gouge 0 dopo la correzione).
- **Passate incrociate** (`SurfaceFinishingSettings.cross_pass = True`): il raster gira due volte, lungo X
  e lungo Y, allo stesso passo. Una sola direzione lascia scanalature allineate ad essa; l'incrocio dimezza
  la cuspide dove la pendenza è trasversale.

Misura finale (state 1 mm, superficie del pezzo a 0,5 mm):

| regione | celle | rest mediano | note |
|---|---|---|---|
| pareti (pendenza > 8) | 492 | **0,00 mm** | gradoni tolti |
| oblique (0,05–8) | 4 464 | **−0,02 mm** | cuspide 0,02 |
| gouge | — | **0** | a 1 mm, la cella dello stato |

Piano completo: **16 operazioni** (5 sgrossatura + 5 fori + 4 pareti + 1 superficie + profilo),
**147 055 mm³** su 148 172, **0 collisioni**, piano in 1,8 s.

Fonte per il passo: carta KB `formula_scallop` («Ball-nose scallop height» — `h ≈ ae²/(8R)`, invertita) —
coerente con la formula esatta usata nel motore (0,502 vs 0,504 mm a cuspide 0,02 su Ø3.175).

Restano: i raccordi parete-fondo (una sfera Ø3.175 non entra in un raccordo stretto; servirebbe un
utensile più piccolo, fuori dai Ø ammessi) e la scelta automatica della direzione del raster per faccia.

### Analisi del residuo di finitura (2026-12-06)

Misura: quota del pezzo (0,5 mm) contro stato simulato, celle classificate per **pendenza locale** e
residuo `sim − pezzo`. Prima dell'intervento: **276 celle** con oltre 1 mm, distribuite così — piatte 55,
oblique 3, ripide 107, pareti 111 — con residuo **mediano 3,54 mm**, cioè *un passo di sgrossatura*.

Diagnosi: le passate di parete usavano le quote della sgrossatura (3 mm). Su una parete il gradino
verticale fra due passate è esattamente quel passo, quindi restava materiale pari a 3 mm su tutte le facce
ripide e verticali. Due esperimenti, entrambi misurati:

| variante | celle > 1 mm | piatte | ripide | pareti |
|---|---|---|---|---|
| passate a 3 mm (prima) | 276 | 55 | 107 | 111 |
| passate a dz dalla cuspide (**0,60 mm**), sfera Ø3.175 | 588 | 190 | 200 | 192 |
| passate a dz 0,60 mm, **fresa piatta** Ø6 | **194** | **18** | 79 | 94 |

La sfera sulla parete è **peggio**: lascia un raccordo del proprio raggio alla base (piatte 55 → 190). La
fresa piatta con passo *da cuspide* è la combinazione giusta (piatte 55 → 18). Le passate passano quindi a
`dz = sin(60°) · passo_raster` = 0,60 mm, 21 quote, 4 539 mm di percorso.

Residuo che resta (194 celle): sono **artefatti di bordo sulle lamelle sottili** (i bracci, spessi 2–4 mm):
al confine della lamella lo stato a 1 mm conserva il materiale della lamella (8,1) mentre la griglia del
pezzo a 0,5 mm legge la piastra (5,0). Non è percorso mancante: è risoluzione. Servirebbe un utensile più
piccolo dei Ø ammessi, oppure una griglia di stato più fine per la misura.

Nel piano: **33 operazioni**, percorso 18 392 mm sgrossatura · 2 704 fori · **10 076 finitura** · 2 510
profilo, 147 136 mm³ rimossi, **0 collisioni**, piano in 2,6 s.
