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

**Stato: in corso (misurato, ancora spento)** — `_plan_roughing` è cablata in `plan_part` dietro
`roughing=False`. Sul flange produce **1 operazione** (z = 5, 13 mm, Ø6, 3 284 mosse) e, applicata in
sequenza sullo stato:

| operazione | rimosso | `h(0,0)` | `h(60,26)` | collisioni |
|---|---|---|---|---|
| roughing | **115 700 mm³** (atteso ~117 000) | 18,0 (boss intatto) | **5,0** | 26 |
| foro Ø24 | **8 064 mm³** (atteso 8 143) | 0,0 | 5,0 | 0 |
| foro Ø6 (×4) | **160 mm³** ciascuno (atteso 141 a 0,25 mm; 160 è l'effetto del 1 mm) | 0,0 | 0,0 | 0 |
| profilo | 12 000 mm³ (il sovrametallo) | 0,0 | 0,0 | 0 |

Le isole sono rispettate: la path della sgrossatura ha raggio minimo **19,50 mm** dal centro del boss
(16 + 3 di fresa + 0,5 di sovrametallo). **Il problema dei fori è quindi risolto quando la sgrossatura è
attiva**: i quattro fori della piastra passano da **0 a 160 mm³** perché lo stato dice che l'ingresso è a
5,0 e non a 18,0.

**Cosa manca per accenderla**: 5 `rapid_through_material` residue, tutte ai *bordi*:

- 1 sulla sgrossatura (move 737, ritiro da z = 12,8 a 20 a (34,8 · 32,1)): il livello inferiore copre una
  regione più larga di quello superiore, quindi sopra il punto di ritiro il materiale c'è ancora. Rimedio:
  ritirare dove la colonna è già stata tagliata (o allargare la regione del livello superiore);
- 4 sui fori (ritiro da z = 0), artefatto del Z-map a 1 mm: la punta a cono del drill non pulisce l'intera
  cella, che resta 0,5 mm più alta.

Con il collegamento in taglio dei loop sullo stesso livello i rapidi nel materiale sono scesi **da 26 a 1**.
Il criterio dei fori va inoltre espresso alla risoluzione di misura (1 mm) o misurato a 0,5 mm.

**Catalogo utensili** (limite: solo Ø3.175 e Ø6, tipo libero): aggiunti `drill_3_175`, `drill_6mm`,
`o_flute_6mm`, `compression_6mm`. Effetto: i quattro fori Ø6 della piastra sono ora **forati in un tuffo**
(`drill_6mm`, 3 mosse) invece di essere bucati a elica (663 mosse), e il drill dichiara
`center_cutting/plunge_capable` nel profilo di simulazione, altrimenti il verificatore lo rifiuta.

Emerso e sistemato in questa fase: una rampa che non sta in un loop corto ora ripiega su un'elica invece di
sollevare un'eccezione (senza, ogni regione di sgrossatura era impianificabile).

**Test**: `tests/test_planner_roughing.py` (4, da scrivere alla chiusura del difetto). **Rischio**: regioni con isole (boss, bracci) → isole
passate a `clear_area` come `holes`; se `clear_area` non le supporta, si estende il contratto con test
dedicato invece di aggirarlo.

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
