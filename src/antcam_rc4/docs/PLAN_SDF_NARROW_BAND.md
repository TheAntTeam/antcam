# SDF narrow band — limiti aperti e piano per le distanze lontane dal materiale

> Stato: **piano chiuso** — M0–M4 fatti (§3), punti 2–3 del registro chiusi (§4), test di §5 tutti
> presenti e verdi. Resta fuori scope solo la narrow band lato GPU (§7). Nasce dalle misure dello Step D (`PLAN_SDF_NEXT.md`
> §4.1–4.2, `reports/simulation/SDF_STEP_D_BENCH.md`) e dal difetto riprodotto il 2026-12-05 (§2.1).
> L'esito ha corretto una premessa del piano: l'errore di una piramide è **relativo**, non assoluto
> (§2.7), quindi la piramide è uno *screen certificato* e non un decisore esatto.

## 0. Cosa esiste oggi

`simulation/banded.py` (`BandedGrid`) tiene il campo in mattoni 8³ con tre stati per mattone:

| stato | contenuto | valore usato | memoria |
|---|---|---|---|
| `SOLID` | stock intatto, mai toccato da un box di carving | distanza analitica dal box dello stock | 0 |
| `BAND` | celle entro due celle da una superficie lavorata | valore per cella (CSG esatta) | 4 B/cella |
| `AIR` | rimosso e oltre la banda | **saturazione** a `+band_mm` | 0 |

È cablato nel backend `sdf` (`SdfSettings.narrow_band`, soglia `narrow_band_min_cells` = 32 M celle) e
sul flange a 0,05 mm costa 206 MB dove il campo denso vorrebbe 4,9 GB.

## 1. Registro dei limiti aperti

| # | Limite | Perché esiste | Natura | Costo per toglierlo | Cosa si guadagna |
|---|---|---|---|---|---|
| 1 | nei mattoni `AIR` la distanza satura a `band_mm` | lì non memorizzo niente: so solo "oltre la banda" | conseguenza della rappresentazione + **parametro** | +36 % memoria, +25 % tempo (piramide, §2) | distanze vere lontano dal materiale → **clearance in mm corrette** |
| 2 ✅ | rest map e snapshot richiedevano una copia densa | connected components e marching cubes sono operazioni griglia-intere | chiuso: `rest_state_bricked` etichetta sul **reticolo dei mattoni** | fatto (§4.1) | rest region a 0,05 mm senza copia densa |
| 3 ✅ | vista / marching cubes restavano densi | `skimage.measure.marching_cubes` vuole un array pieno | chiuso: mesher a **cluster di mattoni** con alone di 1 cella | fatto (§4.2) | *vedere* un pezzo a 0,05 mm |
| 4 | budget denso 512 MB (`dense_budget_mb`) | `simulate()` chiede rest map e snapshot a fine job: senza soglia allocherebbe 4,9 GB di nascosto | **politica** | una riga di config | rest map/snapshot a 0,05 mm, se hai la RAM |

Questo documento pianifica il **punto 1**. I punti 2–4 restano registrati qui e rinviati.

## 2. Punto 1 — distanze vere lontano dal materiale

### 2.1 Il guasto, riprodotto (non ipotizzato)

Geometria del test (tutti i numeri misurati il 2026-12-05, risoluzione 0,1 mm):

1. tasca larga: fresa Ø20 con eliche lunghe, passata a `z = 1` → cilindro Ø20 completamente svuotato;
2. utensile corto Ø6, eliche 2 mm, sporgenza 4 mm (quindi **portautensile Ø14 che entra nella tasca**),
   passata a `z = 2`: il fondo del portautensile è a `z = 6`, le pareti a 10 mm dall'asse, il materiale
   più vicino è a **3 mm**.

Spazio libero reale: 3 mm contro una `holder_clearance_mm` di 0,5 mm → **nessuna interferenza**.

| configurazione | campo usato per la clearance | issue riportate |
|---|---|---|
| denso, `precise_distance=True` | distance transform densa | 0 ✅ |
| denso, `precise_distance=False` | campo carve denso (valori ~3 mm reali) | 0 ✅ |
| mattoni, `precise_distance=True` (EDT dentro budget) | distance transform densa | 0 ✅ |
| mattoni, `precise_distance=False` | campo carve **a mattoni** | **1 falso positivo** `holder_through_material@z=6.00` ❌ |

Meccanismo: `holder.check_assembly` decide con `hit = distances < clearance - margin`. In un mattone
`AIR` la `sample` restituisce `+band_mm` (0,1–0,2 mm) qualunque sia la distanza vera:

| punto | denso | mattoni | errore |
|---|---:|---:|---:|
| 1,5 mm sopra il fondo | 0,50 | 0,20 | 0,30 |
| 3 mm sopra il fondo | 3,00 | 0,20 | 2,80 |
| 5 mm sopra il fondo | 5,00 | 0,20 | 4,80 |

Quindi oggi `narrow_band=True` con un `holder` è corretto **solo** se la EDT densa è disponibile (cioè
solo se il campo entra comunque nel budget): appena la risoluzione sale, il controllo assieme diventa
inutilizzabile — e lo è in modo *silenzioso*, che è la parte peggiore.

Nota: il gambo (`shank_clearance_mm = 0`) non è affetto, perché la sua condizione richiede un valore
**negativo**. Il difetto colpisce solo clearance positive, cioè il portautensile.

**Secondo difetto trovato durante la diagnosi, già corretto** ✅: `SdfBackend._dense_cache` non veniva
invalidato da `apply_move`, quindi snapshot/rest map/EDT in modalità a mattoni rispondevano con il
materiale della *mossa precedente*. Ora viene azzerato insieme a `_distance_sample`.

### 2.2 Requisiti

- **R1** invarianza della banda: dentro `band_mm` i valori restano quelli di oggi (esatti). Nessuna
  regressione su gouge/leftover (`test_part_sdf`, `test_banded`).
- **R2** errore **limitato e dichiarato** fuori dalla banda, al contrario di oggi dove è illimitato.
- **R3** conservatività: il valore riportato non deve mai *sovrastimare* lo spazio libero (chi decide
  deve poter sottrarre l'errore e restare sicuro).
- **R4** continuità: il blending trilineare non deve mai attraversare un salto di ampiezza arbitraria.
  È la lezione dello Step 3.5 (`PLAN_SDF_NEXT.md` §3.5): un salto nel campo ha prodotto pareti lette a
  −14,75 mm su un gambo tangente. Un piano che introduce valori "più veri" ma discontinui **peggiora**
  le cose.
- **R5** tutto vettorizzato, deterministico, senza contenitori Python che crescono con la griglia.
- **R6** memoria ≤ 1,5× e tempo ≤ 1,5× del livello 0.
- **R7** API stabile: `sample` resta `(N,3) → (N,)`; l'errore è un'informazione **in più**.

### 2.3 Stato dell'arte e cosa prendiamo

| riferimento | idea | cosa adottiamo |
|---|---|---|
| Frisken et al. 2000, *Adaptively Sampled Distance Fields* (SIGGRAPH) | campo campionato solo dove serve, risoluzione adattiva attorno alla superficie | narrow band + raffinamento guidato dalla query |
| Museth 2013, *VDB: High-Resolution Sparse Volumes* (TOG 32:3) | albero sparso; voxel attivi in banda 1–3, **tile inattivi con valore costante** (background), multirisoluzione documentata | banda di 2 celle, tile `AIR` con valore costante (già così); **piramide di livelli** per il campo lontano |
| Galin et al. 2020, *A Survey of SDF-based Representations* (CGF) | trattazione sistematica di banda, background costante e **errori dell'interpolazione al bordo della banda** | dichiarare l'errore per livello e non interpolare mai attraverso un salto (R4) |
| Crassin et al. 2011, *Voxel Cone Tracing* (N³-tree) | metadati per mattone (min/max distanza) per **saltare** in sicurezza | il valore per mattone è legittimo *come bound*, non come valore interpolabile |
| Koschier et al. 2016, *hp-adaptive SDFs for collision detection* | gerarchia di SDF con raffinamento dove la query lo richiede | **regola di selezione del livello** per punto (§2.4) |
| Hart 1996 / Keinert et al. 2014 | sphere tracing con bound conservativi | il bound per mattoncino resta disponibile per chi fa stepping |

Conclusione: la saturazione con valore costante è lo stato dell'arte *per il rendering*, ma **non** per
una query di clearance in millimetri. La risposta standard per la parte lontana è una **gerarchia di
livelli**; la risposta standard per l'incertezza residua è **raffinare dove la query lo chiede**.

### 2.4 Opzioni valutate

| opz. | idea | errore | memoria | continuità | giudizio |
|---|---|---|---|---|---|
| O1 | un float per mattone (bound dal centro) | `0.5·lato` | +10 MB | **no** (gradino al bordo) | solo come API `bound()`, non per `sample` |
| O2 | un livello coarse a ½ risoluzione | ≤ 0,5·h | +25 % | sì | insufficiente da solo |
| **O3** | **piramide di livelli 0..L** (2 celle per livello) + livello più grosso **denso con EDT esatta** | ≤ 0,5·h_ℓ, senza saturazione oltre il top | **+36 %** | sì, con regola §2.5 | **scelta** |
| O4 | banda singola più larga (es. 0,5 mm a 0,05 mm) | 0 | ×10 | sì | non sostenibile |
| O5 | patch densa locale per query (EDT nel box della mossa) | 0 (esatta) | per-mossa | sì | fallback opzionale per i soli campioni incerti |
| O6 | salto di livello con blend lineare | — | — | apparente | scartata: viola R4 |

O3 costa poco perché **è lo stesso motore**: un livello ℓ è un `BandedGrid` a risoluzione `2^ℓ · resolution_mm`
con lo **stesso** carving (stessi `carve_cell_box`, stessa CSG). Nessun algoritmo nuovo, nessuna divergenza.

### 2.5 Progetto (O3)

**Struttura**: `PyramidGrid` con `levels: tuple[BandedGrid, ...]`, `levels[0]` alla risoluzione richiesta e
`levels[ℓ]` a `2^ℓ` volte più grossa, più un livello terminale **denso** con EDT esatta (è minuscolo:
sul flange a 1,6 mm sono 41 k celle). Ogni livello ha banda `2·h_ℓ`, quindi copre fino a `2·2^ℓ` celle del
livello 0: 0,1 / 0,2 / 0,4 / 0,8 mm di banda fisica sul flange a 0,05 mm.

**Costruzione**: `carve_segments(moves, tool)` → delega al livello 0 e poi ai livelli superiori (o, più
semplice, `PyramidGrid` espone gli stessi metodi e chi chiama non cambia). Costo: `Σ 4^-ℓ ≈ 1,33×`.

**Query** (vettorizzata, coarsest → finest):

```python
value = top.distance_transform(points)          # sempre definito: il top è denso e EDT-esatto
error = np.full(n, cell_error(top))             # una cella del top (maschera grossolana)
for l in range(len(levels) - 2, -1, -1):        # dal secondo livello più grosso giù fino a 0
    near = (np.abs(value) - error) <= 0.5 * levels[l].band_mm   # «eager»: estremo inferiore nella banda
    if not near.any():
        break
    index = np.flatnonzero(near)               # maschera, mai un loop per punto
    value[index] = levels[l].sample(points[index])
    error[index] = cell_error(levels[l])       # mezza cella per i livelli a banda
```

- la regola `|v| ≤ band/2` garantisce che il passaggio di livello avvenga **dove il valore è già della
  scala giusta**, così il salto è dell'ordine dell'errore del livello grosso (≤ 0,5·h_ℓ), non di
  millimetri: R4 rispettato;
- ogni livello costa 8 gather per punto; i punti lontani si fermano in alto → costo medio ≈ 2–3 livelli;
- si scende **solo** sul sottoinsieme incerto (maschera booleana), quindi il lavoro extra è proporzionale
  a chi è vicino alla superficie, non a tutti i campioni.

**Errore propagato**: l'API è

```python
grid.sample(points) -> values                      # come oggi (R7)
grid.sample_with_error(points) -> (values, error)  # errore del livello che ha risposto
grid.error_at(clearance_mm) -> float               # errore dove si decide quella clearance
```

e `holder.check_assembly` riceve `field_error_mm` (default 0,0 = comportamento attuale) e decide con

```python
hit = (sample_z <= top_z) & (distances - error < clearance - margin)
```

che è conservativo: segnala solo quando *anche* la lettura più favorevole viola la clearance. Con la
piramide sul caso §2.1: 3,00 − 0,20 = 2,80 > 0,45 → **nessun falso positivo**, senza EDT densa.

**Bound per mattoncino** (O1) è implementato come primitiva separata — `grid.bound(points) -> values`,
con `min(values)` del mattone salvato al rilascio in `air_bound` (un float per mattone, ~10 MB a
0,05 mm), costo **zero** perché quei valori esistono già — e serve a chi fa stepping (sphere tracing,
culling). Non entra in `sample` perché è a gradini (R4). Test:
`test_air_bricks_keep_a_lower_bound`.

### 2.6 Misure già fatte (flange 132×64×18, spianatura Ø10, livello 0 a 0,05 mm)

| livello | risoluzione | banda | allocato | denso equivalente | carve |
|---|---:|---:|---:|---:|---:|
| 0 | 0,05 mm | 0,10 mm | 116 MB | 4 957 MB | 25,8 s |
| 1 | 0,1 mm | 0,20 mm | 27 MB | 628 MB | 4,1 s |
| 2 | 0,2 mm | 0,40 mm | 12 MB | 82 MB | 1,7 s |
| 3 | 0,4 mm | 0,80 mm | 2,5 MB | 11 MB | 0,6 s |
| **totale** | | | **158 MB (+36 %)** | | **32 s (+25 %)** |

Con una piramide a 4 livelli + top denso: errore ≤ 0,05 mm fino a 0,2 mm, ≤ 0,1 mm fino a 0,4 mm,
≤ 0,2 mm fino a 0,8 mm, poi ≤ 0,4 mm (top a 0,8 mm di cella). Per clearance di 0,5 mm è sufficiente:
l'incertezza è `2·error = 0,4 mm` e la decisione resta conservativa.

### 2.7 Esito (2026-12-05): cos'è cambiato rispetto al progetto

Costruita e misurata, la piramide si comporta come previsto **sul costo** e rivela un vincolo che il
progetto dava per acquisito: l'errore non è ``0,5·h_ℓ`` in assoluto, è **relativo alla distanza** che il
livello copre (un livello risponde a distanze fino a ~una sua cella). Misure (blocco 16×12×8, tasca Ø8,
0,05 mm, riferimento = distance transform densa):

| Livelli | Errore dichiarato | Max errore misurato in aria |
|---:|---:|---:|
| 1 (top 0,1 mm) | 0,100 mm | 0,063 mm |
| 2 (top 0,2 mm) | 0,200 mm | 0,125 mm |
| 3 (top 0,4 mm) | 0,400 mm | 0,275 mm |

Conseguenze, tutte implementate:

1. **Regola di discesa «eager»**: si scende al livello più fine appena l'estremo inferiore
   dell'intervallo (`|v| − errore`) può stare nella banda del livello fine. La regola ingenua
   (`|v| ≤ banda/2`) lasciava i punti a 0,05 mm dal materiale sul livello grosso, che rispondeva con
   l'errore del livello grosso — misurato: 1,5 mm di errore dove il campo doveva dire 0,05.
2. **Livelli limitati dalla clearance** (`backends/sdf.py:_band_levels_for`): il top resta a
   `resolution·2^levels ≤ clearance/2`. Con un portautensile a 0,5 mm e 0,05 mm di risoluzione sono 2
   livelli (top 0,2 mm, errore 0,2 mm = 40 % della clearance), non i 3 di default.
3. **Nessun falso positivo, per costruzione**: `check_assembly` segnala solo violazioni **certe**
   (`distanza + errore < clearance − margine`). Il caso §2.1 dà 0 issue senza distance transform densa.
4. **Guardrail a metà clearance** (`_refuse_unbounded_clearance`): se l'errore supera `clearance/2` il
   backend rifiuta la configurazione invece di accettare una frazione di quello che gli è stato chiesto.

Con M4 (sotto) anche questo limite è chiuso: la fascia di incertezza viene **decisa localmente**.

### 2.8 M4 — la fascia di incertezza, decisa (`local_refine`)

Tre sorgenti di distanza, in ordine di preferenza (`backends/sdf.py:_material_distance`):

1. **EDT dell'intero campo** (`precise_distance` + campo che entra nel budget): esatta, ma due
   trasformate per mossa e una copia densa del campo;
2. **EDT locale** (`local_refine`, default): la piramide fa da *screening* (`valore ± errore`), e solo i
   campioni la cui clearance è in gioco — estremo inferiore sotto la soglia e non certamente dentro il
   materiale — vengono riaperti con una **distance transform densa del segno esatto in un box** di
   raggio `clearance + 3 celle`;
3. **campo nudo**: segno esatto, magnitudine un lower bound (conservativo: può solo segnalare in più).

Dettagli che contano:

- il box è **espanso di `radius`** attorno ai punti, così nessun materiale più vicino può restarne fuori,
  ed è **paddato con aria** dove esce dalla griglia (il bordo della griglia è margine d'aria, quindi il
  padding è la verità e non un trucco);
- i punti sono **raggruppati lungo l'asse più largo** (`group_size = max(4·radius, 8·celle)`), così una
  passata lunga si raffina in tanti box piccoli invece di uno grande quanto il percorso; il tetto per
  box viene dal budget denso (`_refine_box_cells`), e un gruppo che lo sfora **resta sul lower bound**
  (può essere segnalato in più, mai in meno);
- nessun loop per punto: maschere, `np.searchsorted` sui gruppi, gather vettoriali;
- `field_error_mm` diventa **0** perché dove si decide la clearance il numero è esatto.

Misure (blocco 30×20×10, tasca Ø16, 0,1 mm): il sampler raffinato coincide con la EDT densa
dell'intero campo a **0,0000 mm** (max su 3 080 punti entro 1,5 mm) e non sovrastima mai lo spazio
libero; sullo stesso scenario una clearance di 1,3 mm su 1,0 mm di spazio reale viene segnalata, una di
0,9 mm no, **con `band_levels = 0`** (banda singola, cioè il caso che il guardrail rifiutava).

Con questo il criterio di uscita del piano è raggiunto: **0 falsi positivi** e **0 collisioni perse**,
verificati sui due lati della soglia (`test_local_refine_decides_the_clearance_band`).*

## 3. Milestone

| # | attività | file | uscita |
|---|---|---|---|
| **M0** ✅ | guardrail del difetto §2.1 | `backends/sdf.py` | `_refuse_unbounded_clearance`: rifiuta banda singola + portautensile, denso senza EDT, ed errore > `clearance/2`. Messaggi che nominano le manopole. Test: `test_guardrail_refuses_a_field_that_cannot_decide_the_clearance` |
| **M1** ✅ | `PyramidGrid` (O3) | `simulation/pyramid.py` | livelli = stesso `BandedGrid` a `2^ℓ·res`, top denso con EDT, `sample_with_error`, `level_of`, `bound` (per mattone, da `air_bound`), `error_at`, fingerprint. Test: `tests/test_banded.py` (10) + `test_pyramid_*` |
| **M2** ✅ | errore nel controllo assieme | `holder.py`, `backends/sdf.py` | `check_assembly(field_error_mm=…)` con la direzione «certezza»; il backend passa `grid.error_at(clearance)`; il caso §2.1 dà 0 issue senza EDT (`test_pyramid_clears_the_holder_false_positive`) e una violazione reale resta rilevata (`test_pyramid_detects_a_certain_violation`) |
| **M3** ✅ | misure e doc | `tools/sdf_step_d_bench.py` §6, `ADR-003`, `STATUS.md` | tabella errore misurato vs dichiarato, costo per livello, regola del cap |
| **M4** ✅ | EDT densa locale (O5) | `backends/sdf.py` | `local_refine` (default): screening con la piramide, poi **distance transform densa del segno esatto in un box** attorno ai soli campioni in gioco (raggio = clearance + 3 celle), raggruppati lungo l'asse più largo. Precisione misurata contro la EDT densa dell'intero campo: **0,0000 mm** su 3 080 punti entro 1,5 mm; `field_error_mm` diventa 0 e la fascia di incertezza viene decisa. Costo: box di ~200 k celle per gruppo, tetto dal `dense_budget_mb` (`_refine_box_cells`) |

Criterio di uscita: **0 falsi positivi** ✅ (per costruzione); **collisioni perse** solo oltre l'errore
dichiarato ✅ con il guardrail che impedisce a quell'errore di superare `clearance/2`; memoria e tempo
misurati (§2.6, `SDF_STEP_D_BENCH.md` §6: +36 %/+25 % con 4 livelli). Resta M4 per la fascia di
incertezza.

## 4. Regole di codice ottimizzato (obbligatorie per M1–M4)

1. **Nessun loop Python** su mattoni, punti o livelli interni: si opera su array piatti con indici
   calcolati (`np.repeat` + cumsum, come in `part_sdf._pairs_in_boxes` e `banded._select`).
2. **Tipi**: `int32` per indici di cella/mattone (sempre < 2³¹), `int64` solo per i prodotti; `float32`
   per i valori, `float64` solo nella matematica del profilo utensile.
3. **Scatter senza `at`**: mai `np.maximum.at` / `np.add.at` (lenti); slot unici e
   `values[slots] = np.maximum(values[slots], new)`.
4. **Temporanei limitati**: ogni percorso di gather/scatter ha un budget di elementi (`chunk_pairs`,
   100 k) e un numero **fisso** di temporanei per chunk; niente allocazioni proporzionali al problema.
5. **Riduzioni vettoriali**: `axis=`, `np.bincount`, `np.flatnonzero`; mai `min()`/`sum()` Python su
   array, mai `Counter`, mai dict/set nelle uscite (determinismo).
6. **Allocazione riusata**: capacità ×2, free-list come buffer numpy (`banded._free`), `out=` nei punti
   caldi, buffer condivisi fra i livelli quando la forma coincide.
7. **Una sola fonte per la geometria**: `sdf3d.grid_mapping` e `sdf3d.carve_cell_box`; nessuna copia
   della formula del box o del mapping.
8. **Costo per elemento misurato**: i kernel caldi stanno sotto ~0,25 µs/elemento (misurato oggi sul
   punto-triangolo di `part_sdf`); un livello che sfonda il budget si ottimizza o si toglie.
9. **Query a livelli**: valutazione coarsest→finest con maschere, mai loop per punto; la maschera
   incerta è un array booleano, non una lista di indici.
10. **Profilo prima di decidere**: `tools/sdf_step_d_bench.py` per i numeri, `pytest --durations=10`
    per i test lenti; si ottimizza solo ciò che la misura indica.

## 4. Punti 2–3 del registro: esito

### 4.1 Rest map sui mattoni (`sdf_metrics.rest_state_bricked`) ✅

Il rest map non ha bisogno del campo: ha bisogno della **maschera del materiale sopra il piano**.
Quella vive sul reticolo dei mattoni (8³ celle per voce, 512× più economico) e i numeri per regione —
volume, bbox, eccesso massimo — si sommano da **celle esatte**: tutte le celle di un mattone solido
dentro lo stock sono materiale, e solo i mattoni di banda vanno letti (`BandedGrid.brick_values`).

Misurato, contro il motore denso sugli stessi job (trincea chiusa, due regioni, target 3 e 6 mm):

| | denso | mattoni |
|---|---|---|
| volume | 3 986 mm³ | **3 986 mm³** |
| regioni | 2 | **2** |
| bbox | identiche | **identiche** |
| eccesso massimo | 4,88 mm | **4,88 mm** |

Semantica: le regioni sono connesse *attraverso un mattone*, quindi due pezzi di materiale più vicini di
un mattone (0,4 mm a 0,05 mm) sono riportati come uno solo; i volumi sono esatti. Con questo il backend
dichiara `supports_rest_map = True` anche sul campo a mattoni e `simulate()` torna a produrre il rest map
a risoluzione fine senza copia densa.

### 4.2 Marching cubes a cluster di mattoni (`render.sdf_bricks_to_mesh`) ✅

Un triangolo lo produce solo una cella le cui otto corna cambiano segno: quelle celle stanno nei mattoni
di banda o nei mattoni solidi che il muro dello stock attraversa. Il mesher li estrae in **cluster di
mattoni** (4³ mattoni, con un alone di 1 cella perché il cluster veda i vicini — esattamente come la
chiamata densa), tiene solo i triangoli generati dalle celle *proprie* del cluster (`marching_cubes`
lavora in unità di cella, quindi il filtro per baricentro è esatto) e li trasla in coordinate mondo.

Misurato contro `sdf_values_to_mesh` sullo stesso job:

| risoluzione | facce dense | facce mattoni | area densa | area mattoni | memoria mattoni / densa |
|---:|---:|---:|---:|---:|---:|
| 0,25 mm | 82 684 | **82 684** | 2 516,35 | **2 516,35** | 0,7 / 1,8 MB |
| 0,1 mm | 516 796 | **516 796** | 2 532,21 | **2 532,21** | 4,5 / 25,8 MB |
| 0,05 mm | 2 067 196 | **2 067 196** | 2 537,50 | **2 537,50** | 18,4 / 199,1 MB |

Stessa superficie, stesso numero di facce, 1/11 della memoria a 0,05 mm. `SdfSnapshot` ora porta la
griglia a mattoni quando non c'è la copia densa (`values=None`), e `render_meshes()` usa il mesher a
cluster: `simulate()` produce uno snapshot anche sul campo a mattoni (`supports_snapshot = True`).

Due difetti trovati e corretti durante l'implementazione, entrambi silenziosi: gli slice del blocco
erano calcolati come `low − high` invece di `low − cell_low` (assegnazione a un array vuoto, nessun
errore) e `marching_cubes(spacing=res)` restituisce vertici **in millimetri**, che non si possono
confrontare con indici di cella per filtrare i triangoli.

## 5. Test

| test | asserzione |
|---|---|
| `test_pyramid_error_is_declared_and_holds` ✅ | su un job reale, contro `sdf3d.material_distance_sampler`: in spazio libero `\|pyramid − edt\| ≤ errore dichiarato + una cella` |
| `test_pyramid_clears_the_holder_false_positive` ✅ | il caso §2.1: 0 issue con la piramide; lo stesso job su `BandedGrid` legge `+band` a 3 mm (documenta il difetto e la sua cura) |
| `test_pyramid_is_conservative` ✅ | in spazio libero la verità sta nell'intervallo `[value − error, value + error]` (R3) |
| `test_pyramid_level_switch_is_smooth` ✅ | lungo un raggio che attraversa i livelli: `\|Δvalue\| ≤ arco + errori dei due punti`, sia in media sia **a ogni singolo cambio di livello** (R4 — è la guardia contro la classe di bug dello Step 3.5) |
| `test_local_refine_matches_the_dense_distance_transform` | il sampler raffinato dà gli stessi numeri della EDT densa (≤ mezza cella) entro 1,5 mm e non sovrastima lo spazio libero altrove |
| `test_local_refine_decides_the_clearance_band` | stessa geometria, due clearance: 1,3 mm segnala, 0,9 mm no, con `field_error_mm = 0` |
| `test_local_refine_uses_a_single_band_too` | con la rifinitura anche una banda sola decide (il guardrail non serve) |
| `test_local_refine_is_deterministic` | stesso campione dopo due job identici |
| `test_rest_state_bricked_matches_the_dense_engine` | stessi volumi, regioni, bbox ed eccessi del motore denso su due target |
| `test_rest_map_and_snapshot_work_without_a_dense_copy` | con `dense_budget_mb` sotto la copia: rest map uguale al denso, snapshot dai mattoni con la stessa superficie |
| `test_dense_copy_is_refused_when_it_is_asked_for_explicitly` | il budget continua a proteggere i percorsi che vogliono davvero l'array |
| `test_pyramid_memory_and_time_budget` ✅ | `allocated_bytes ≤ 1,5×` e carve `≤ 2,5×` del livello 0 (misurato: 1,3× e 1,2×) |
| `test_narrow_band_is_deterministic` ✅ | fingerprint uguale su due job identici (copre anche la piramide) |
| `test_banded_*` (esistenti) | invariati: la banda non cambia |
| `test_backend_contract` (`sdf_narrow_band`) | invariato |

## 6. Rischi

| rischio | mitigazione |
|---|---|
| salto al cambio di livello → falsi contatti (lezione §3.5) | regola `|v| ≤ band/2` (il cambio avviene dove la scala è già quella giusta) + `test_pyramid_level_switch_is_smooth` |
| ripple dell'interpolazione al bordo banda | errore per livello include il ripple, misurato contro la EDT |
| costo di query ×livelli sulle 1 M sample del controllo assieme | si scende solo sulle maschere incerte; misurato in M3, e se serve si applica O5 |
| memoria/tempo che sfuggono | budget in M3 e test dedicato; `band_levels` configurabile |
| regressione sulla banda (gouge/leftover) | R1 + test esistenti restano invariati |
| `check_assembly` cambia segno di alcune decisioni | `field_error_mm=0,0` di default = comportamento attuale, quindi il cambiamento è opt-in per backend |

## 7. Fuori scope

- **Narrow band sul motore GPU** (texture 3D densa nel viewer): piano separato
  `PLAN_SDF_GPU_NARROW_BAND.md` (M1 fatto: `simulation/brick_atlas.py`)
  — oggi `render.sdf_bricks_to_mesh` produce la mesh a 0,05 mm ma la *vista* GPU carica ancora un volume
  denso, quindi il viewer non regge quella risoluzione.
- Cambiare la larghezza della banda del livello 0 (`BAND_CELLS`): è legata al margine del box di carving
  e cambiarla richiede di rivedere quell'invariante.
- Rest map e marching cubes **non** sono più fuori scope: chiusi in §4 (punti 2 e 3 del registro).
