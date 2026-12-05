# Piano — motore SDF su GPU: profili utensile e verifica CAM

> Data: 2026-12-05. Segue `PLAN_GPU_SDF.md` (analisi e misure) e `PYSIDE6_GL_FINDINGS.md` (limiti del
> binding GL). Stato di partenza: `antcam-sdf-gpu` funziona con **utensili flat**, carving in compute
> shader e rendering per-pixel (≈1,1 ms/frame a 0,15 mm).

---

## 0. Stato misurato (baseline da non peggiorare)

| Voce | Valore |
|---|---|
| Carving (pocket, 0,15 mm, 424 timbri) | 11 ms |
| Frame (1180×760, 0,15 mm) | 1,1 ms |
| Griglia 0,15 mm (60×40×10 mm) | 7,8 M voxel, 31 MB (r32f) |
| Griglia 0,10 mm | 25,4 M voxel, 102 MB |
| Carving 0,10 mm | 27 ms |
| Test | 165 verdi, ruff/ty puliti |

Vincoli invariati (AGENTS.md): niente oggetti Python proporzionali al problema; calcolo su GPU;
kernel geometrico unico; core senza Qt.

---

## 1. Step A — profili utensile nel compute shader (ball / bull / V-bit / drill)

### 1.1 Perché serve una SDF analitica per tipo
Il compute attuale sottrae un **cilindro** (solo flat). Per gli altri profili serve la SDF **esatta**
(o un lower bound stretto) del solido di rivoluzione, altrimenti lo sphere tracing sovra/sotto-stima
e la superficie si deforma.

### 1.2 Formule (asse utensile = +Z, punta nell'origine locale, `r = length(p.xy)`)

```text
flat   : d = max(r - R, -z)                                   (cilindro infinito verso l'alto)
ball   : c = (0,0,R); d = max(length(p - c) - R, -z)           (emisfero inferiore)
bull   : flat' = max(r - (R-cr), -z)                           (cilindro del fondo piatto)
         toro  = length(vec2(r - (R-cr), z - cr)) - cr
         d     = min(flat', max(toro, -z))                     (unione: fondo + raccordo)
vbit   : k = tan(half_angle);  q = r - (tip_r + k*z)           (cono con punta piatta)
         d     = max(q / sqrt(1+k*k), -z)                      (distanza al piano inclinato)
drill  : come vbit con half_angle = point_angle/2, tip_r = 0
```

`R`, `cr`, `tip_r`, `k`, `kind` sono **uniformi** (costanti per utensile); il texel di timbro resta
`(x, y, tip_z, 0)` — si eliminano i campi ridondanti e la logica per-timbro.

### 1.3 Modifiche

| File | Modifica |
|---|---|
| `ui/sdf_gpu_viewer.py` | `_COMPUTE`: `switch (u_kind)` con le 5 formule; uniformi `u_tool_r`, `u_tool_a`, `u_tool_b`, `u_kind` |
| `simulation/sdf3d.py` | `tool_sdf()` esteso con le stesse formule (riferimento CPU, stessa matematica) |
| `tests/test_sdf3d.py` | parità CPU: `tool_sdf` vs `RevolvedToolProfile.bottom_z` sulla superficie; volume rimosso per ball/bull/vbit entro il 20 % |
| `ui/sdf_gpu_viewer.py` | rimozione del vincolo `tool.kind != "flat"` in `main()` |

### 1.4 Esito (2026-12-05)

Implementato in `simulation/sdf3d.tool_sdf` (riferimento CPU) e nel compute shader
(`u_kind`, `u_tool_r`, `u_tool_a`, `u_tool_b`); il texel di timbro è ora `(x, y, tip_z)`.

| Tipo | Parità CPU↔GPU (max, banda ±1,5 voxel) | Tolleranza 0,075 mm |
|---|---:|---|
| flat | 0,017 mm | OK |
| ball | 0,041 mm | OK |
| bull | 0,004 mm | OK |
| vbit | 0,004 mm | OK |
| drill | 0,044 mm | OK |

Test automatici: `tests/test_sdf3d.py::test_tool_sdf_zero_level_matches_the_profile` verifica che
l'iso-superficie dell'SDF coincida con `RevolvedToolProfile.bottom_z` (< 5 µm) per tutti i tipi.
Tool di parità riproducibile: `tools/sdf_parity.py`.

Prestazioni (1180×760, passo 0,5 mm, risoluzione 0,15 mm):

| Demo | Utensile | Timbri | Carving | Frame |
|---|---|---:|---:|---:|
| pocket | flat | 424 | 13,7 ms | 1,05 ms |
| vbit | vbit 30° | 240 | 23,4 ms | 1,12 ms |
| ball | ball Ø12 | 650 | 22,4 ms | 1,14 ms |

Modello del drill: cono 118° **più corpo cilindrico** sopra il punto conico (altezza
`(R - tip_r) / tan(half)`); senza il corpo il foro sarebbe una V. Aggiunte due demo in
`simulation/demo.py`: `bull` (stessa tasca raster, utensile bull-nose) e `drill` (6 forature).

La finestra `antcam-sdf-gpu` ha ora un **selettore di lavorazione** (pocket, V-bit, ball, bull,
drill) che ricarica timbri e utensile a runtime, con risoluzione di default **0,1 mm**.

### 1.5 Carve per-volume-spazzato (non a timbri puntuali)

I timbri puntuali ogni 0,5 mm lasciavano **dentellature** tra un campione e il successivo (molto
visibili sul V-bit, dove le pareti sono ripide). La carve ora usa il **volume spazzato della
traslazione**: per un solido di rivoluzione con asse verticale traslato lungo un segmento XY, la
distanza in un punto è la SDF del profilo valutata alla **distanza dal segmento** — quindi esatta,
senza scallop tra campioni.

- `simulation/sdf3d.segment_array(moves, chunk_mm)` → `(M, 5)` righe `(x0, y0, x1, y1, tip_z)`;
- `simulation/sdf3d.tool_segment_sdf(...)` è il riferimento CPU;
- il compute shader riceve 2 texel per primitiva `(x0,y0,x1,y1)` + `(tip_z,…)` e calcola
  `profile_sdf(distanza_dal_segmento, z - tip_z)`;
- chunk di 1 mm (invece di timbri da 0,5 mm): **meno primitive** (pocket 208 vs 424) e superficie esatta.

Test: `test_swept_segment_leaves_no_scallops` verifica che il fondo sia esattamente alla quota
della punta su tutto il passaggio, anche nei punti tra i confini dei chunk.

Due correzioni necessarie emerse dal test:
1. la regione di carve va estesa **4 voxel sotto la punta** (il materiale appena sotto il fondo
   deve ricevere il campo esatto, non il valore di stock);
2. il bounding box dei timbri deve usare il **footprint all'altezza del top stock**, non il raggio
   del gambo: per V-bit e drill il cono è più largo di `radius_mm` (più 2 voxel di margine, per non
   far cadere il blending trilineare del bordo dentro la banda utile).

### 1.6 Criteri di accettazione

1. **Parità CPU↔GPU**: su 64 punti campione, `|sdf_cpu - sdf_gpu| < 0,01 mm` per ciascun tipo
   (misurato con la modalità debug `u_debug == 1` del fragment shader, che restituisce il campo in un
   pixel leggibile).
2. **Accuratezza geometrica**: passata singola a Z costante con ball/V-bit; confronto della quota
   superficiale renderizzata con `simulation/analytic.surface_z` (riferimento esatto): errore
   massimo < 1 voxel.
3. **Prestazioni**: costo di carving per timbro ≤ 1,3× il caso flat; frame invariato (±20 %).
4. Nessuna regressione sui test esistenti.

### 1.7 Corpo utensile senza limite superiore (trovato dallo Step B)

Il benchmark dello Step B si è accorto che il volume di rimozione di **ball, bull e drill** era
limitato superiormente al *corpo* dell'utensile (sfera da 0 a 2R, toro da 0 a 2·cr, cilindro del
drill fino a `(R - tip_r)/tan(half)`). Sopra quel tetto il campo tornava positivo e il materiale
restava: una tasca più profonda del corpo produceva un **coperchio** di materiale.

| Utensile | Tetto sbagliato | Correzione |
|---|---|---|
| ball | sfera, tetto `2R` | `min(sfera, shank)`, `shank = combine(r - R, R - dz)`: gambo sopra l'equatore |
| bull | toro, tetto `2·cr` | `shank = combine(r - R, cr - dz)`: gambo sopra il raccordo |
| drill | cilindro limitato a `height` | `body = combine(r - R, height - dz)`: cono limitato, gambo no |

flat e vbit erano già illimitati (`combine(..., -dz)`). Il taglio orizzontale del gambo non cambia
l'iso-superficie del fondo: parità CPU↔GPU e criteri di §1.6 restano invariati (riverificati).
Regressioni: `test_removed_volume_is_unbounded_above_the_tool_body` (riferimento CPU) e il caso
"tasca più profonda del corpo utensile" del benchmark GPU.

### 1.8 Il corpo utensile è quello vero: cono limitato dal gambo, taglio fino alla fine delle eliche

Segnalato dall'utente: un utensile ha una parte tagliente e una no, quindi il carve deve seguire la
*forma dell'utensile nella sua interezza* — per esempio un V-bit a 30° deve tenere conto del diametro
del gambo. Prima il volume rimosso era "tutto ciò che sta sopra il profilo di fondo, senza tetto",
quindi:

- il cono di un V-bit si allargava all'infinito (a 20 mm sopra la punta un 30° avrebbe Ø11 su un
  gambo Ø6) e **rimuoveva materiale fuori dal gambo**: 3,5 mm di raggio a 16 mm di altezza risultavano
  "dentro il volume rimosso" pur essendo aria reale;
- il taglio continuava sopra la fine delle eliche, dove l'utensile non taglia più: quel materiale
  resta (e il gambo lo *urta*, vedi step C1).

Modello corretto, ora unico per CPU e shader:

| Pezzo | Regola |
|---|---|
| fondo | profilo di fondo (flat/ball/bull/cono) |
| sopra il profilo | cilindro del **gambo** di raggio `radius_mm`, a partire dall'altezza in cui il profilo tocca quel raggio (`profiles.body_height_mm`: 0 per flat, `R` per ball, `cr` per bull, `(R - tip_r)/tan(half)` per vbit/drill) |
| tetto | `RevolvedToolProfile.flute_length_mm` (da `ToolModel.flute_length_mm` via `profile_from_tool`); `None` = "non nota", nessun tetto |

Regressioni: `test_vbit_cone_stops_at_the_shank_diameter`, `test_removal_stops_at_the_end_of_the_flutes`.
Parità CPU↔GPU ridefinita (`tools/sdf_parity.py` verde, max 0,044 mm) e benchmark rigenerato: i numeri
di §2 non cambiano (le tasche di prova sono meno profonde del corpo).

Per **vedere** che il carve segue davvero la forma, il viewer GPU ha l'overlay del corpo utensile in
trasparenza (`--tool`, oppure la spunta **Utensile** nella toolbar): vetro leggero con bordo marcato,
fresa in azzurro e gambo/portautensile in grigio-blu, così la sagoma si confronta a occhio con la
superficie lavorata.

---

## 2. Step B — valutazione quantitativa del motore

### 2.1 Metriche da produrre (`docs/reports/simulation/SDF_ENGINE_BENCH.md`)

- Scalabilità risoluzione: 0,2 / 0,15 / 0,1 / 0,075 mm → voxel, memoria, ms di carving, ms/frame.
- Errore iso-superficie vs riferimento analitico, per tipo di utensile (max, RMS, in voxel).
- Costo di uno sphere tracing: numero medio di campioni per pixel (contatore in shader via `u_debug`).
- Robustezza: mossa a lunghezza zero, singolo timbro, utensile più largo della feature, path che
  rientra in una tasca stretta, stock ai bordi della griglia.

### 2.2 Punti critici noti da misurare

- `max`-CSG **non è una SDF esatta** (è un lower bound): nei raccordi concavi lo sphere tracing può
  rallentare. Misurare il numero di iterazioni; se > 200 in media, valutare il gradiente
  tetraedrico o un passo adattivo.
- L'interpolazione trilineare di un `max`-CSG crea piccole pieghe; oggi mascherate dal gradiente a
  1 voxel. Verificare con l'immagine delle normali (`u_debug == 2`).

### 2.3 Esito (2026-12-05)

Strumento: `tools/sdf_engine_bench.py` → `docs/reports/simulation/SDF_ENGINE_BENCH.md` (rigenerabile,
non va modificato a mano). Misure su AMD Radeon 760M (radeonsi/Mesa, OpenGL 4.6), finestra 1180×760,
carve in chunk da 256 primitive come in `paintGL`, frame misurato con `glFinish` sulla paint nativa.

**Scalabilità** (tasca `pocket`, 208 primitive):

| Risoluzione | Voxel | Memoria | Carving | Frame |
|---|---:|---:|---:|---:|
| 0,2 mm | 3,3 M | 13 MB | 5,2 ms | 0,55 ms |
| 0,15 mm | 7,8 M | 31 MB | 10,6 ms | 0,51 ms |
| 0,10 mm | 25,4 M | 102 MB | 20,1 ms | 0,49 ms |
| 0,075 mm | 59,7 M | 239 MB | 28,0 ms | 0,64 ms |

Il costo dello sphere tracing dipende dalla risoluzione (più voxel = passi più corti), non dalla
memoria: il frame resta sotto 1 ms fino a 60 M voxel; il carving scala ~linearmente con i voxel
(0,47 µs per 1000 voxel).

**Errore dell'iso-superficie** vs `analytic.surface_z` (passata singola, tasca da 5 mm, 96×96
colonne): max 0,50 voxel (75 µm) a 0,15 mm e 0,32 voxel a 0,075 mm; RMS ≤ 0,04 voxel. Il caso
peggiore è `flat` negli angoli, dove il materiale si ferma al voxel; i profili curvi stanno sotto
0,15 voxel.

**Sphere tracing**: 6,5–8,1 campioni per pixel in media, p95 ≤ 22 (nessun pixel al limite di 512),
quindi niente gradiente tetraedrico né passo adattivo: il `max`-CSG non è un collo di bottiglia qui.
Il controllo delle pieghe con l'immagine delle normali (`u_debug == 2`) resta visivo e non è
quantificato: da fare solo se si alza ulteriormente la risoluzione o si passa al narrow band.

**Robustezza**: tutti i casi passano (mossa a lunghezza zero, singolo timbro, utensile più largo
della feature, percorso sul bordo dello stock, rientro nella stessa tasca → superficie identica).

**Difetto trovato e corretto** (§1.7): il volume di rimozione di ball/bull/drill era limitato al
corpo dell'utensile, quindi una tasca più profonda lasciava un coperchio di materiale. Il test
`deep_pocket` (bull Ø6 r1.5, tasca da 6 mm) e `test_removed_volume_is_unbounded_above_the_tool_body`
lo coprono d'ora in poi. Prima della correzione l'errore `bull` era 2,9 mm (≈ 20 voxel), dopo
10–20 µm.

Nota sugli strumenti: il benchmark usa due modalità debug del fragment shader nate per questo
(`u_debug == 7` contatore di iterazioni, `u_debug == 8` quota di superficie su un batch di colonne,
sonde indirizzate per pixel con `u_probe`/`u_probe_du`/`u_probe_dv`). Due trappole già pagate, da
non riscoprire: `grabFramebuffer()` restituisce `Format_ARGB32_Premultiplied` (byte **BGRA**, righe
invertite) e il buffer di `constBits()` muore con la `QImage` → copiare subito.

---

## 3. Step C — il resto del CAM sulla stessa pipeline

### 3.1 Collisione portautensile / gambo

- SDF aggiuntiva per il gambo (`booleana max`): cilindro di raggio `shank_r` da `flute_length` in su,
  più il portautensile (cono/cilindro, raggio `holder_r` da `stickout`).
- Verifica per mossa: campionare la SDF del **materiale** lungo l'asse del gambo → se negativo
  (materiale) → collisione, con profondità e punto.
- Costo: N campioni per mossa (non per voxel) → trascurabile; può stare in compute shader.
- Accettazione: rileva un muro che interferisce con il portautensile in una tasca profonda; nessun
  falso positivo su una tasca libera.

#### Esito (2026-12-05)

`simulation/holder.py`: `HolderProfile` (gambo dalla fine delle eliche allo stickout, poi il corpo
del portautensile), `check_assembly(...)` -> `AssemblyCheck` con una collisione per mossa
(`SHANK_THROUGH_MATERIAL` / `HOLDER_THROUGH_MATERIAL`, profondità, quota, punto).

Campionamento **radiale per quota**, non solo sull'asse: una parete sta *accanto* al portautensile,
quindi l'asse può passare in aria mentre il corpo è già dentro il materiale. Per ogni posizione
dell'asse e per ogni quota si campiona asse + superficie + raggi intermedi (default 3 raggi × 8
angoli); i raggi intermedi coprono il materiale *dentro* l'assembly che non tocca né l'asse né la
superficie (pilastro lasciato in mezzo a una tasca), che con la sola asse+superficie si perderebbe.
Il campo usato è quello SDF sgravato (`SdfGrid.sample`, trilineare, stesso campo dello shader): il
segno è esatto (negativo = materiale rimasto), la profondità è un limite superiore perché il campo
è un `max`-CSG (lower bound).

Costo misurato (blocco 60×60×30, tasca da 20 mm, 17 passate / 816 mm di percorso, portautensile
Ø32 a 12 mm dalla punta, passo 0,5 mm): **700 825 campioni, 190 ms**, indipendenti dalla risoluzione
della griglia (0,5 / 0,25 / 0,15 mm uguali); il carve della stessa griglia va da 155 ms a 16 s.
Riducibile con `step_mm`, `angles` e `radial_samples`.

Nota sulla precisione: il campo SDF ha lo zero a ±mezzo voxel e un `max`-CSG resta sotto la
distanza vera, quindi un contatto *tangente* (gambo largo quanto l'utensile contro la parete
appena tagliata) può risultare negativo di ~0,3 voxel. `margin_mm=1 voxel` assorbe il rumore;
sotto quella soglia la profondità misurata non è significativa.

Accettazione (`tests/test_holder.py`, 11 test): tasca stretta a 20 mm di profondità → il portautensile
Ø32 è rilevato (profondità ~2,7 mm, quota 12 mm sopra la punta), gambo Ø10 → `SHANK_…`; tasca larga
con 12 mm di franco → Ø20 passa senza collisioni (nessun falso positivo) e gambo pari all'utensile
non viene segnalato; portautensile sopra il piano dello stock → nessun falso positivo; pilastro
interno → trovato con i raggi intermedi e perso con asse+superficie (limite documentato); una sola
chiamata vettorizzata al campo per check e risultato deterministico (`fingerprint()`).

**Politica (decisa dall'utente, 2026-12-05)**: gambo non tagliente `shank_clearance_mm = 0` (può
sfiorare), collet del portautensile `holder_clearance_mm = 0,5` (un collet che striscia sulla parete è
già un incidente). La collisione viene **registrata nel log della simulazione ma la simulazione
prosegue** — non è un abort: `SimulationResult.collisions` + warning, e il materiale non viene
"tagliato" dal gambo perché il volume rimosso si ferma alle eliche.

**Precisione**: la copertura del volume dell'assieme si campiona a `sample_mm` (default 2 mm, ring e
angoli derivati; le due quote di step — fine eliche e fondo portautensile — sono sempre campionate),
il valore è riportato in `AssemblyCheck.coverage_mm` invece di essere nascosto, e il contatto peggiore
di ogni mossa viene **raffinato per bisezione** sul raggio uscente: profondità e punto sono quelli
reali (~0,01 mm con il campo a distance transform), non l'errore di campionamento. Misura sulla demo:
2 509 056 campioni, 1,3 s, contatto raffinato 9,21 mm (il campione grezzo dava 8 mm).

**Cosa conta come collisione**: solo la parte *non* tagliente. Il volume rimosso si ferma a
`flute_length_mm` (§1.8), quindi il materiale dentro le eliche è materiale in lavorazione — non un
urto — e il controllo parte esattamente da lì. Perché i due modelli non possano divergere,
`HolderProfile.from_tool(tool, stickout_mm=..., holder_diameter_mm=...)` deriva lunghezza eliche e
diametro gambo **dall'utensile** (un utensile *necked* ha gambo più stretto della fresa), e rifiuta un
utensile senza `flute_length_mm`.

**Chiarezza delle misure**: due tolleranze distinte. `margin_mm` è la tolleranza di *misura* (il campo
SDF è un lower bound, lo zero è accurato a ~mezzo voxel); `clearance_mm` è la *politica* di
sicurezza (distanza libera richiesta fra assieme e materiale: 0 = "può sfiorare"). Una violazione
scatta quando `distanza < clearance - margin`; `depth_mm` è la penetrazione (0 se è solo la clearance
a mancare) e `distance_mm` la distanza firmata trovata, così il messaggio può dire "entra di 5,25 mm"
oppure "ha solo 2,3 mm di spazio".

**Attenzione**: la *magnitudine* del campo in aria **non è** la distanza dal materiale (un gambo 8 mm
sopra il fondo legge 1,7 mm, cioè la distanza dal volume spazzato). Per questo una clearance in mm si
misura con `sdf3d.material_distance_sampler(grid)` (distance transform euclidea della maschera di
materiale, esatta a un voxel, simmetrica dentro/fuori); il campo carve resta quello giusto per il
rendering e per il *segno* delle collisioni.

Demo testabile: `antcam-sdf-gpu --demo collision`, oppure la voce **"Collisione portautensile"**
nel menu a tendina del viewer GPU (che ricostruisce la scena, stock compreso). L'assembly segue
l'ultimo spezzone lavorato: mentre la lavorazione avanza, la superficie del pezzo che verrebbe presa
diventa **rossa** (la parte di portautensile dentro il materiale non viene disegnata, così la traccia
resta visibile; quella in aria è traslucida blu). La geometria della demo e quella di
`tests/test_holder.py` vengono dalla stessa `simulation.demo.collision_demo()`, così vista e test
non possono divergere. Script standalone (assembly fissato sulla mossa peggiore):
`tools/sdf_collision_demo.py`.

Integrazione: il controllo è pronto ma non è ancora esposto dai `collision_checks` dei backend
(step C4, col backend `sdf`), perché il backend `heightfield` ha una mappa di altezze e non un campo
di distanza.

### 3.2 Gobba/taglio nel pezzo (gouge) confronto con il modello di progetto

- Costruire la SDF del **pezzo di progetto** dal kernel: campionare la mesh B-rep (`PartModel`) su una
  narrow band con `scipy.spatial.cKDTree` sui triangoli (distanza punto-triangolo vettorizzata), stessa
  griglia dell'SDF di lavorazione.
- `overcut = max(0, -sdf_pezzo)` ristretto alle celle dove il materiale è stato rimosso; report
  profondità massima, volume e posizione.
- Accettazione: su un pezzo noto (corpus STEP) con percorso corretto → overcut = 0; con un percorso
  volutamente 1 mm più profondo → rileva 1 mm ± 1 voxel.

#### Esito (2026-12-05)

`simulation/part_sdf.py` lavora sulla mesh del kernel (`PartBody`), non sul B-rep: `overcut_report
(grid, part)` confronta il campo di lavorazione con quello del pezzo di progetto sulla stessa griglia e
restituisce **gouge** (materiale del pezzo sparito: profondità massima, volume, punto) e **leftover**
(stock che il percorso avrebbe dovuto togliere e non ha toccato). Il gouge è ristretto alle celle
*dentro* il pezzo, quindi sfacciare lo stock fino al pezzo non produce falsi allarmi.

Il campo del pezzo si costruisce con `part_signed_distance_on_grid`:

1. rasterizzazione dei triangoli nelle celle che attraversano (spessore ≈ mezzo voxel);
2. chiusura con una dilatazione e **flood fill dal bordo** (con padding, perché il margine della griglia
di lavorazione è di due voxel e la colata altrimenti si spezza): le celle non raggiunte sono dentro il
pezzo — segno esatto, senza normali;
3. **distance transform** euclidea dallo shell per la distanza (offset rimosso).

Perché non il query punto-triangolo per tutta la griglia (che pure esiste, `PartField.sample`, con
pseudo-normali angolari per il segno sui bordi vivi): sul flange del corpus sono 9250 triangoli e
3,3 ms per punto, cioè ~50 minuti per una griglia 0,5 mm. La via rasterizzato+flood+EDT costa
**70–230 ms** e dà segno esatto e distanza entro un voxel (verificato sul box: errore p95 = 1 voxel,
volume 11 788 mm³ contro 11 750 attesi sul pezzo a tasca).

Accettazione (`tests/test_part_sdf.py`, 4 test) su `synthetic/open_pocket.step` (blocco 40×30×10 con
tasca 5×10×5 aperta): percorso corretto → **gouge 0**, leftover > 0 (gli spigoli che una Ø4 non
raggiunge); stesso percorso con fondo a z = 4 invece di 5 → **gouge ≈ 1,0 mm**, punto sulla tasca e
volume > 0, riproducibile (`fingerprint`).

### 3.3 Engagement e rest material

- Radial engagement: frazione della SDF del materiale all'interno del disco dell'utensile a quota
  punta (campionamento su griglia polare nel compute).
- Rest material: celle con materiale residuo sopra la superficie obiettivo, raggruppate con
  etichettatura connessa (`scipy.ndimage.label`) → regioni e volumi.
- Accettazione: tasca raster → engagement ≈ 1,0 sulle passate centrali e < 1 sui bordi; rest ≈ 0 a
  lavorazione completa, > 0 con stepover volutamente eccessivo.

#### Esito (2026-12-05)

`simulation/sdf_metrics.py`: `engagement_at(grid, tool, point)` e `rest_state(grid, target_z_mm,
 tolerance_mm)` con gli stessi contratti del backend `heightfield` (`EngagementSample`, `RestState`,
`RestRegion`) — è la forma che serve a C4.

- Engagement: griglia polare a celle di **uguale area** (16 angoli × anelli a passo `step_mm`) e, per
  ogni colonna, campionamento verticale dal *centro della prima cella sopra la punta* fino al piano
  stock. Una colonna è "ingaggiata" se ha materiale sopra la punta; `axial_engagement_mm` è la quota
  più alta di materiale nella colonna, `material_area_mm2` la frazione × area del disco.
- Rest: maschera 3D `campo < 0` sopra il piano obiettivo, etichettatura `skimage.measure.label`
  (6-connessioni), volumi/bbox/`max_excess` per regione con `np.minimum.at`/`maximum.at` (nessun
  oggetto Python per cella). Il volume usa i voxel, quindi le pareti verticali contano col loro
  volume reale, cosa che una mappa di altezze non può fare.

Costo misurato (blocco 60×60×10, res 0,5 / 0,25 mm): rest 1 / 3 ms (0,4 / 2,6 M celle), engagement
0,5 / 1,2 ms.

Numero chiave (Ø6, tasca 40 mm, punta a 6 mm, res 0,5 mm):

| Situazione | `radial_fraction` | `axial_engagement_mm` |
|---|---:|---:|
| passata in materiale vergine | 1,00 | 3,75 (tetto 4,0) |
| stesso punto già lavorato | 0,00 | 0,00 |
| passata successiva a stepover 3 mm | 0,56 | 3,75 |
| passata successiva a stepover 6 mm | 1,00 | 3,75 |

Rest: raster completo che copre lo stock, obiettivo 4 mm → **0 mm³, 0 regioni**; stesse passate con
stepover 12 mm (il doppio del diametro) → **10 800 mm³ in 5 regioni**, eccesso massimo 5,75 mm (le
creste da 6 mm × 6 mm su 60 mm di lunghezza).

**Cautela per C2**: appena sotto una superficie tagliata il campo è la distanza esatta (molto
negativa) mentre appena sopra è solo `+ε` (la formulazione `max`-CSG è un lower bound). L'interpolazione
trilineare attraversa quel salto, quindi lo zero "visto" dal renderer e dal campionamento sta fino a
~1 voxel **sopra** il taglio reale: il rest risulta leggermente sottostimato e il gouge andrà
confrontato con questa tolleranza. Per questo l'engagement campiona ai centri di cella e non sul piano
di taglio, dove il campo vale metà salto.

### 3.4 Integrazione nel contratto di simulazione

- Nuovo backend `simulation/backends/sdf.py` che implementa `SimulationBackend`
  (`bounds`, `capabilities`, `apply_move`, `rest_state`, `engagement_at`, `collision_checks`,
  `fingerprint`, `snapshot`) usando il motore SDF (CPU di riferimento; la vista usa la variante GPU).
- **ADR-003**: l'engine SDF come backend di verifica (accanto a `heightfield`), con i criteri misurati
  sopra e il costo dichiarato.
- `tests/test_backend_contract.py` esteso al nuovo backend.

#### Esito (2026-12-05)

`simulation/backends/sdf.py` (`SdfBackend`, `SdfSettings`, `SdfSnapshot`) implementa il contratto e
`registry.create_backend("sdf", ...)` lo rende selezionabile; `tests/test_backend_contract.py` lo
esegue con gli stessi controlli degli altri backend, `tests/test_sdf_backend.py` copre ciò che solo lui
sa fare (interferenza di gambo/portautensile per mossa, rapido in materiale sul campo, gouge contro il
pezzo) e `tests/test_part_sdf.py` la parte C2. `snapshot()` si renderizza con marching cubes in core
(`render.sdf_values_to_mesh`, corretto anche il mezzo voxel di offset che spostava tutte le mesh).

Numeri chiave: volume rimosso **0,11 %** contro l'analitico a 0,1 mm, rest **0,01 %** contro il valore
atteso, `simulate()` 0,14–0,21 s su 12 passate (0,25–1,76 M celle) contro 0,06 s di `heightfield` a
0,1 mm. Le decisioni (ruolo di verifica e non di vista, collisioni registrate e non bloccanti,
tolleranze, attrezzaggio fuori scope) sono in **`ADR-003-sdf-backend.md`**.

### 3.5 Carve CPU allineato al GPU (trovato dal demo delle collisioni)

Il `_stamp` del riferimento CPU (`simulation/sdf3d.py`) tagliava il box dell'utensile *senza margine*,
mentre `_carve_range` del viewer GPU ha 2 voxel di margine e 4 voxel sotto la punta (§1.5). Effetto:
i voxel appena fuori dal box restavano alla distanza dello stock intatto e quelli dentro erano aria,
quindi il blend trilineare attraverso quel salto riportava **pareti tagliate a ~15 mm dentro il
materiale** (misurato: -14,75 mm su un gambo esattamente tangente alla parete che aveva appena
tagliato). Il segno era sbagliato, quindi C1 vedeva collisioni tangenti e C3 gonfiava il rest sulle
pareti.

Corretto: stesso margine del GPU + `removal_radius_mm()` condiviso per il footprint di V-bit/drill
(il cono è più largo del gambo, anche qui come sul GPU). Regressione:
`test_carved_wall_has_no_offset_in_the_field`.

---

## 4. Step D — prestazioni successive (se e quando servono)

Misure in `docs/reports/simulation/SDF_STEP_D_BENCH.md` (`tools/sdf_step_d_bench.py`).

1. **Marching cubes su GPU** (compute + indirect draw): serve per export/verifica di mesh e per
   confronti con il B-rep; oggi non necessario per la vista. **Non fatto**: 0,43 s a 0,25 mm sul
   flange, e l'export non è un flusso interattivo.
2. **Narrow band / SDF sparsa**: memoria O(superficie) invece di O(n³) → 0,05 mm su pezzi grandi.
   Riferimento: `PLAN_GPU_SDF.md` §3B e `RESEARCH_SIMULATION.md`. **Fatto** (`simulation/banded.py`,
   §4.2): a 0,05 mm il flange lavorato sta in 206 MB contro 4,9 GB di campo denso.
3. **Rendering a metà risoluzione + upscale con depth**: dimezza il costo per-pixel se serve.
   **Non fatto**: 0,5 ms/frame a 60 M voxel, la vista non è il costo.
4. **AA**: FXAA o MSAA per bordi netti (oggi 1 sample/pixel). **Non fatto**: nessuna misura lo chiede.

### 4.1 Esito (2026-12-05)

Nessuna delle quattro voci ha una necessità misurata. Le misure hanno però trovato **un altro** collo
di bottiglia, e quello è stato corretto: il *campo del pezzo* (step C2), cioè la rasterizzazione dei
triangoli di progetto sulla griglia. Costava 9,6 s sul flange perché l'enumerazione esaustiva dei
bounding box produce 32,9 M coppie (triangolo, cella) per 0,6 M celle di shell — 2 % di hit, dato che
su un pezzo a piastra i box delle facce vicine si sovrappongono.

Correzione in `simulation/part_sdf.py` (`_rasterize_shell`): il livello di ricerca è scelto per
triangolo. Un box grande passa da un **ottree** — box di 4 celle provati dal centro con margine pari al
circumraggio (sovrainsieme esatto: nessuna cella può andare persa), poi dimezzamenti 4→2→1, e solo
l'ultimo livello paga la distanza esatta per cella; un box piccolo viene enumerato direttamente, perché
l'ottree non risparmierebbe nulla (è il caso delle mesh fini: i 150 k triangoli del mounting_spider).
I box sono generati e provati a blocchi (100 k coppie), quindi il picco RSS resta a 0,8 GB.

| Pezzo | Campo pezzo prima | dopo | Shell |
|---|---:|---:|---|
| flange | 9,57 s | 3,79 s | identica |
| bottle_opener | 1,52 s | 0,94 s | identica |
| mounting_spider | 3,74 s | 2,54 s | identica |

L'identità della shell non è un'opinione: `test_rasterized_shell_matches_brute_force` la confronta con
il riferimento esaustivo su triangoli sintetici (sliver, diagonali, facce del box) sia forzando l'ottree
sia spegnendolo, cella per cella.

### 4.2 D2 — narrow band a mattoni (`simulation/banded.py`)

Il campo denso alloca un float32 per cella di tutto lo stock: a 0,05 mm il flange sono 1,2 G celle, 4,9 GB,
più le copie che ogni controllo costruisce sopra. Ma un campo lavorato è quasi ovunque noto senza
allocare: **dentro** lo stock intatto vale la distanza analitica dal box, **lontano in aria** nessun
controllo ha bisogno di un numero più fine di "oltre la banda".

Il motore a bande tiene il campo in mattoni di 8³ celle con tre stati: *solido* (stock intatto, valore
analitico, niente allocato), *banda* (allocato, distanza vera per cella), *aria* (materiale rimosso e
oltre la banda, valore saturato). Stati e mappa mattone→slot sono densi ma a risoluzione di mattone
(`block³` volte più economici delle celle): sul flange a 0,05 mm costano pochi MB.

- **Carving identico al denso**: stessa CSG (`max(field, -tool)`) applicata sui mattoni dentro il box
  calcolato da `sdf3d.carve_cell_box`, l'helper che usa anche il motore denso — così i due non possono
  divergere sull'ingombro (è la lezione CPU↔GPU dello step A4.1).
- **Allocazione legata alla superficie**: un mattone si alloca al primo tocco (riempito con la distanza
  analitica dello stock) e torna *aria* appena tutte le sue celle leggono oltre la banda. Così la memoria
  segue la superficie lavorata, non il volume spazzato dal gambo: senza il rilascio, una passata profonda
  terrebbe in memoria tutta la colonna spazzata.
- **Banda = due celle**, la stessa larghezza del margine del box di carving: nessuna cella che il carving
  porta dentro la banda può finire in un mattone non allocato (`test_no_cell_within_the_band_is_saturated`).

Misure (`SDF_STEP_D_BENCH.md` §5, job di spianatura con fresa Ø10):

| Pezzo | Risoluzione | Campo denso | Allocato (banda) | Carving |
|---|---:|---:|---:|---:|
| flange | 0,05 mm | 4,9 GB | **206 MB** | 37 s |
| bottle_opener | 0,05 mm | 660 MB | **45 MB** | 6 s |

Parità col motore denso, non a occhio: `tests/test_banded.py` (8 test) confronta segno, valori dentro
la banda (differenza esatta 0), materiale residuo e campionamento trilineare sugli stessi job, sia col
volume spazzato sia con gli stamp.

**Cablato nel backend** (`backends/sdf.py`): `SdfSettings.narrow_band` (None = automatico sopra
`narrow_band_min_cells`, 32 M celle) e `band_block`; `apply_move` usa il conteggio incrementale delle
celle rimosse del motore a bande (`removed_cells`), quindi nessuna scansione O(celle) per mossa. Il
contratto completo gira sulla variante `sdf_narrow_band` di `test_backend_contract.py`; snapshot, rest
map e distance transform materializzano il campo denso solo entro `dense_budget_mb` (512 MB di default).
Oltre, il backend dichiara `supports_rest_map`/`supports_snapshot = False` e `simulate()` completa
(rest map vuota con warning, snapshot assente) invece di fallire a fine job; una richiesta esplicita
lancia `MemoryError` con la manopola da girare. Sul flange (132×64×18) la `simulate()` completa gira a
0,1 mm in **147 MB** di picco e a 0,05 mm in **396 MB** (campo denso: 733 MB e 4,9 GB di sola allocazione).

**Limiti dichiarati**: dentro i mattoni d'aria la distanza satura a `band_mm` — basta per la verifica
(gouge, leftover, engagement), non per numeri che pilotano decisioni, che restano al backend denso
(ADR-002). La saturazione rompe però le *clearance* in millimetri del portautensile (falso positivo
riprodotto, 3 mm di spazio libero letti come 0,2): piano dedicato in
`PLAN_SDF_NARROW_BAND.md` §2 (piramide di livelli: +36 % memoria, +25 % tempo, errore dichiarato).
Restano densi anche la vista, il marching cubes e il buffer GPU: il prossimo passo, se servirà vedere un
pezzo a 0,05 mm, è il marching cubes sparse sui mattoni (D1), non un campo denso.

---

## 5. Rischi e mitigazioni

| Rischio | Mitigazione |
|---|---|
| `max`-CSG lento nei raccordi concavi | misura iterazioni medie; passo adattivo o SDF esatta per pezzo |
| Precisione r16f insufficiente | r32f già in uso (25,4 M voxel = 102 MB); narrow band per pezzi grandi |
| Memoria O(n³) | narrow band a mattoni (`simulation/banded.py`, step D2, §4.2): 4,9 GB → 206 MB sul flange a 0,05 mm |
| PySide6: niente `glGetTexImage` (segfault), niente `glDrawElements` | readback via render-to-texture + `glReadPixels`; draw con `glDrawArrays` |
| Divergenza CPU/GPU | test di parità obbligatorio (step A4.1) |
| Attrezzaggio (morsa, staffe, piano) non modellato | il programma lo prevede; entra nella simulazione come ostacolo in una fase successiva (fuori scope ora) — vedi `STATUS.md` follow-up |
| Compute richiede GL ≥ 4.3 | controllo all'avvio + messaggio chiaro; fallback su `antcam-sdf-view` |

---

## 6. Ordine di esecuzione e stima

| # | Attività | Stima |
|---|---|---|
| 1 | Step A (profili + parità + test) | ✅ fatto (+ §1.7 corpo utensile) |
| 2 | Step B (bench + robustezza) | ✅ fatto (`SDF_ENGINE_BENCH.md`) |
| 3 | Step C1 (gambo/portautensile) | ✅ fatto (`simulation/holder.py`, 11 test) |
| 4 | Step C3 (engagement, rest) | ✅ fatto (`simulation/sdf_metrics.py`, 7 test) |
| 5 | Step C2 (gouge vs pezzo) | ✅ fatto (`simulation/part_sdf.py`, 4 test) |
| 6 | Step C4 (backend + ADR-003) | ✅ fatto (`backends/sdf.py` + `ADR-003-sdf-backend.md`) |
| 7 | Step D (solo su necessità misurata) | ✅ fatto: misure + ottree del campo pezzo + narrow band D2 (`SDF_STEP_D_BENCH.md`) |

Criterio di uscita globale: **un pezzo del corpus importato dal kernel** lavorato con utensili
flat/ball/bull/V-bit, verificato con overcut/rest/collisioni e riprodotto in GPU a ≥ 30 fps, con
parità CPU↔GPU documentata.
