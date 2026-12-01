# Piano Fase 3 — Tool-aware roughing, rest machining e finishing

> Stato di partenza: Fase 1 (ToolAsset + entry/exit) e Fase 2 (offset clearing)
> implementate e testate.
>
> Obiettivo Fase 3: passare da “offset clearing corretto” a un insieme di
> primitive di lavorazione **tool-aware**, **chip-aware** e **finish-aware**,
> con ordering a costo e una prima stima di engagement.

---

## 1. Obiettivo

La Fase 3 deve rispondere a queste domande, per ogni feature:

1. Il path di sgrossatura è adatto all’utensile scelto?
2. L’ingresso è sicuro e compatibile con center-cutting/ramp/helix?
3. Il truciolo si evacua o il path crea zone di ricircolo?
4. Dopo la sgrossatura, cosa resta da lavorare?
5. La finitura è separata e controllata?
6. L’ordine dei loop minimizza travel/retract senza violare la sicurezza?
7. L’engagement è stimato e reso visibile?

Non è ancora:

- generazione Z/G-code;
- 3D surface;
- 4° asse;
- collisioni complete;
- adaptive solver definitivo.

---

## 2. Sotto-fasi

### 3.1 Ordering & link cost model

**Problema**

Nearest-neighbor è deterministico ma non ottimizza retract, link e costo.

**Implementazione**

- modulo `toolpath/ordering.py`;
- `LoopLike` protocol (`start`, `end`);
- nearest-neighbor come inizializzazione;
- 2-opt con funzione di costo:
  - distanza di link;
  - penalità di retract se il link supera una soglia;
  - penalità di cambio direzione (opzionale).
- `order_loops(loops, start_point, retract_cost_mm, max_passes)`.

**Test**

- determinismo;
- 2-opt non peggiora il costo;
- caso noto in cui 2-opt migliora;
- list vuota/1 loop.

**Uscita**

`area_clearing` usa `order_loops` invece del nearest-neighbor locale.

---

### 3.2 Trochoidal slot primitive

**Problema**

Slot stretti con utensile non center-cutting non possono essere lavorati con
plunge/offset classici. Serve un path trocoidale con engagement controllato.

**Implementazione**

- modulo `toolpath/trochoidal.py`;
- `TrochoidalSettings`;
- `TrochoidalResult`;
- `trochoidal_slot(tool, material, start, end, settings)`;
- calcolo:
  - larghezza slot;
  - raggio del loop `(slot_width - tool.diameter)/2`;
  - pitch di avanzamento;
  - loop circolari;
  - entry decision.
- Hard gate:
  - slot width < tool diameter → rifiuto;
  - utensile non center-cutting + no ramp/helix → entry bloccato;
  - depth > flute length/stickout → bloccato.

**Test**

- slot largo abbastanza → loop generati;
- slot troppo stretto → rifiuto;
- utensile non center-cutting → ramp;
- entry bloccato senza spazio;
- determinismo.

**Uscita**

Primitiva trochoidale utilizzabile dal planner per slot/gole.

---

### 3.3 Rest machining

**Problema**

Dopo una sgrossatura con utensile grande restano angoli e regioni non raggiunte.

**Implementazione**

- modulo `toolpath/rest.py`;
- `rest_region(outer, holes, previous_loops, previous_tool, margin)`;
- copertura = unione dei buffer dei loop precedenti;
- rest = regione originale − copertura;
- rimozione di aree sotto soglia;
- `rest_machining(...)` che applica `clear_area` con utensile più piccolo;
- conversione Polygon → outer/holes per `clear_area`.

**Test**

- rest area > 0 dopo utensile grande;
- rest area ≈ 0 se il tool piccolo ha coperto tutto;
- rest con isole;
- determinismo.

**Uscita**

Pipeline roughing → rest → finishing.

---

### 3.4 Finishing tool-aware

**Problema**

La finitura non è “un altro pocketing”. Serve un passaggio separato, con
allowance, scallop e lead-out.

**Implementazione**

- modulo `toolpath/finishing.py`;
- `FinishingSettings`;
- `FinishingResult`;
- `finish_contour(tool, material, outer, holes, settings)`;
- offset = tool radius + stock allowance;
- loop esterno + isole;
- scallop per ball/bull;
- entry + exit;
- warning se il tool non entra o non può fare lead-out.

**Test**

- contorno rettangolare;
- isola;
- scallop ball nose;
- utensile troppo grande;
- entry/exit.

**Uscita**

Finitura contour separata dal roughing.

---

### 3.5 Engagement estimator

**Problema**

L’engagement non è visibile. Serve una prima metrica per confrontare path.

**Implementazione**

- modulo `toolpath/engagement.py`;
- `EngagementReport`;
- campionamento del path;
- per ogni punto: disco utensile ∩ regione / area disco;
- output:
  - frazione media;
  - frazione massima;
  - campioni;
  - warning se sopra soglia.
- Nota: è una **frazione areale di materiale**, non l’angolo di engagement
  radiale esatto. Serve come metrica di screening.

**Test**

- contour offset → frazione ≈ 0.5;
- slot pieno → frazione alta;
- regione vuota → 0;
- determinismo.

**Uscita**

Metrica di engagement disponibile per candidate evaluation.

---

### 3.6 Adaptive / constant engagement (prototipo)

**Problema**

Offset a stepover costante non controlla l’engagement in regioni strette.

**Piano**

- introdurre `strategy="adaptive"` dietro flag;
- usare una griglia di materiale o una distanza locale al bordo;
- modulare stepover/pitch in base alla larghezza locale;
- confrontare con offset su job di test;
- se il prototipo non è stabile, resta dietro flag e si continua con offset.

**Non è obiettivo della prima slice**

Il solver adaptive definitivo richiede una fase di ricerca dedicata. La Fase 3
consegna le primitive e la metrica; il solver adaptive è il passo successivo.

---

## 3. Contratti

### Ordering

```python
class LoopLike(Protocol):
    @property
    def start(self) -> tuple[float, float]: ...
    @property
    def end(self) -> tuple[float, float]: ...

order_loops(loops, *, start_point=(0, 0), retract_cost_mm=5.0, max_passes=20)
```

### Trochoidal

```python
TrochoidalSettings(
    slot_width_mm,
    depth_mm,
    stepdown_mm,
    pitch_mm=None,
    loop_radius_mm=None,
    available_ramp_length_mm=None,
)

TrochoidalResult(
    points,
    entry,
    loop_count,
    pitch_mm,
    loop_radius_mm,
    length_mm,
    depth_passes,
    warnings,
    assumptions,
)
```

### Rest

```python
rest_region(outer, holes, previous_loops, previous_tool, margin_mm=0.0)
rest_machining(outer, holes, previous_loops, previous_tool, new_tool, material, settings)
```

### Finishing

```python
FinishingSettings(depth_mm, stepdown_mm, stock_allowance_mm=0, stepover_mm=None, scallop_mm=None)
FinishingResult(loops, entry, exit_decision, scallop_mm, total_length_mm, warnings, assumptions)
```

### Engagement

```python
estimate_engagement(region, points, tool, samples_per_segment=8)
EngagementReport(avg_fraction, max_fraction, sample_count, warnings)
```

---

## 4. Test plan

| Area | Test |
|---|---|
| Ordering | determinismo, 2-opt non peggiora, caso migliorativo |
| Trochoidal | slot largo, slot stretto, entry, determinismo |
| Rest | area residua, copertura completa, isole |
| Finishing | contour, isola, scallop, tool too big |
| Engagement | contour ≈ 0.5, slot alto, vuoto |
| Integrazione | roughing → rest → finishing senza eccezioni |
| Regressione | tutti i test RC4 |

---

## 5. Rischi

| Rischio | Mitigazione |
|---|---|
| Trochoidal troppo semplificato | dichiarare che è una primitiva, non un solver |
| Rest basato su buffer approssimato | usare margine e soglia minima; testare |
| Finishing contour non copre 3D | limitare a 2.5D; 3D in fase successiva |
| Engagement areale non è angolo radiale | etichettare chiaramente; non usarlo per decisioni hard |
| Adaptive non pronto | resta dietro flag; offset è il fallback |
| Performance con molti loop | campionamento e soglie; cache in seguito |

---

## 6. Criteri di uscita

- [x] `area_clearing` usa ordering 2-opt.
- [x] `trochoidal_slot` genera path e rispetta entry capability.
- [x] `rest_region` e `rest_machining` funzionano su un caso con isola.
- [x] `finish_contour` genera loop e scallop.
- [x] `estimate_engagement` produce report.
- [x] test nuovi verdi.
- [x] tutti i test RC4 verdi.
- [x] documentazione aggiornata.
- [ ] adaptive/constant engagement: prototipo rinviato alla fase successiva.

---

## 7. Ordine di implementazione

1. `ordering.py` + test.
2. `trochoidal.py` + test.
3. `clear_polygon` / refactor minimo `area_clearing`.
4. `rest.py` + test.
5. `finishing.py` + test.
6. `engagement.py` + test.
7. export in `toolpath/__init__.py`.
8. documentazione e test finali.

---

## 8. Non obiettivi

- Z motion / G-code.
- 3D surface / rest 3D.
- 4° asse.
- Collision detection completa.
- Adaptive solver definitivo.
- UI.

La Fase 3 produce **primitive e metriche**, non il piano macchina completo.


---

## 9. Stato implementazione (Fase 3)

Implementato:

```text
src/antcam_rc4/src/antcam_rc4/toolpath/
├── ordering.py      # nearest-neighbor + 2-opt, retract-aware
├── trochoidal.py    # trochoidal slot primitive
├── rest.py          # rest region + rest machining
├── finishing.py     # contour finishing + scallop
└── engagement.py    # areal engagement estimator
```

### Ordering

- nearest-neighbor deterministico;
- 2-opt con costo travel + retract penalty;
- usato da area clearing e finishing.

### Trochoidal slot

- loop radius `(slot_width - tool.diameter) / 2`;
- pitch di avanzamento;
- entry decision;
- slot troppo stretto → bloccato;
- slot = diametro → passata lineare.

### Rest machining

- copertura = buffer dei loop precedenti;
- rest = regione originale − copertura;
- `rest_machining` applica `clear_area` con utensile più piccolo;
- gestione isole.

### Finishing

- offset = tool radius + stock allowance;
- loop contorno + isole;
- scallop per ball/bull;
- entry/exit separati;
- tool che non entra → nessun loop + warning.

### Engagement

- frazione areale disco utensile ∩ regione;
- media, massima, warning;
- non è angolo di engagement radiale, è una metrica di screening.

### Test

```text
10 passed  Phase 3
57 passed  tutti i test RC4
ruff: All checks passed
```

### Limiti dichiarati

- adaptive/constant engagement vero non ancora implementato;
- rest è geometrico 2.5D, non stock-aware;
- finishing è un singolo contour pass, non 3D parallel/scallop;
- engagement è areale, non radiale;
- niente Z motion/G-code;
- link moves e collisioni non ancora nel planner.

Prossimo passo: **adaptive/constant engagement** e integrazione con il simulatore
heightfield per una candidate evaluation reale.
