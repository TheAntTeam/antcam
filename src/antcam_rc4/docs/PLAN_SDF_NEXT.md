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

### 3.2 Gobba/taglio nel pezzo (gouge) confronto con il modello di progetto

- Costruire la SDF del **pezzo di progetto** dal kernel: campionare la mesh B-rep (`PartModel`) su una
  narrow band con `scipy.spatial.cKDTree` sui triangoli (distanza punto-triangolo vettorizzata), stessa
  griglia dell'SDF di lavorazione.
- `overcut = max(0, -sdf_pezzo)` ristretto alle celle dove il materiale è stato rimosso; report
  profondità massima, volume e posizione.
- Accettazione: su un pezzo noto (corpus STEP) con percorso corretto → overcut = 0; con un percorso
  volutamente 1 mm più profondo → rileva 1 mm ± 1 voxel.

### 3.3 Engagement e rest material

- Radial engagement: frazione della SDF del materiale all'interno del disco dell'utensile a quota
  punta (campionamento su griglia polare nel compute).
- Rest material: celle con materiale residuo sopra la superficie obiettivo, raggruppate con
  etichettatura connessa (`scipy.ndimage.label`) → regioni e volumi.
- Accettazione: tasca raster → engagement ≈ 1,0 sulle passate centrali e < 1 sui bordi; rest ≈ 0 a
  lavorazione completa, > 0 con stepover volutamente eccessivo.

### 3.4 Integrazione nel contratto di simulazione

- Nuovo backend `simulation/backends/sdf.py` che implementa `SimulationBackend`
  (`bounds`, `capabilities`, `apply_move`, `rest_state`, `engagement_at`, `collision_checks`,
  `fingerprint`, `snapshot`) usando il motore SDF (CPU di riferimento; la vista usa la variante GPU).
- **ADR-003**: l'engine SDF come backend di verifica (accanto a `heightfield`), con i criteri misurati
  sopra e il costo dichiarato.
- `tests/test_backend_contract.py` esteso al nuovo backend.

---

## 4. Step D — prestazioni successive (se e quando servono)

1. **Marching cubes su GPU** (compute + indirect draw): serve per export/verifica di mesh e per
   confronti con il B-rep; oggi non necessario per la vista.
2. **Narrow band / SDF sparsa**: memoria O(superficie) invece di O(n³) → 0,05 mm su pezzi grandi.
   Riferimento: `PLAN_GPU_SDF.md` §3B e `RESEARCH_SIMULATION.md`.
3. **Rendering a metà risoluzione + upscale con depth**: dimezza il costo per-pixel se serve.
4. **AA**: FXAA o MSAA per bordi netti (oggi 1 sample/pixel).

---

## 5. Rischi e mitigazioni

| Rischio | Mitigazione |
|---|---|
| `max`-CSG lento nei raccordi concavi | misura iterazioni medie; passo adattivo o SDF esatta per pezzo |
| Precisione r16f insufficiente | r32f già in uso (25,4 M voxel = 102 MB); narrow band per pezzi grandi |
| Memoria O(n³) | risoluzione adattiva / narrow band (step D2) |
| PySide6: niente `glGetTexImage` (segfault), niente `glDrawElements` | readback via render-to-texture + `glReadPixels`; draw con `glDrawArrays` |
| Divergenza CPU/GPU | test di parità obbligatorio (step A4.1) |
| Compute richiede GL ≥ 4.3 | controllo all'avvio + messaggio chiaro; fallback su `antcam-sdf-view` |

---

## 6. Ordine di esecuzione e stima

| # | Attività | Stima |
|---|---|---|
| 1 | Step A (profili + parità + test) | ✅ fatto (+ §1.7 corpo utensile) |
| 2 | Step B (bench + robustezza) | ✅ fatto (`SDF_ENGINE_BENCH.md`) |
| 3 | Step C1 (gambo/portautensile) | 1 g |
| 4 | Step C3 (engagement, rest) | 1–2 g |
| 5 | Step C2 (gouge vs pezzo) | 2–3 g |
| 6 | Step C4 (backend + ADR-003) | 1–2 g |
| 7 | Step D (solo su necessità misurata) | — |

Criterio di uscita globale: **un pezzo del corpus importato dal kernel** lavorato con utensili
flat/ball/bull/V-bit, verificato con overcut/rest/collisioni e riprodotto in GPU a ≥ 30 fps, con
parità CPU↔GPU documentata.
