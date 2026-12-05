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

### 1.4 Criteri di accettazione

1. **Parità CPU↔GPU**: su 64 punti campione, `|sdf_cpu - sdf_gpu| < 0,01 mm` per ciascun tipo
   (misurato con la modalità debug `u_debug == 1` del fragment shader, che restituisce il campo in un
   pixel leggibile).
2. **Accuratezza geometrica**: passata singola a Z costante con ball/V-bit; confronto della quota
   superficiale renderizzata con `simulation/analytic.surface_z` (riferimento esatto): errore
   massimo < 1 voxel.
3. **Prestazioni**: costo di carving per timbro ≤ 1,3× il caso flat; frame invariato (±20 %).
4. Nessuna regressione sui test esistenti.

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
| 1 | Step A (profili + parità + test) | 1–2 g |
| 2 | Step B (bench + robustezza) | 0,5–1 g |
| 3 | Step C1 (gambo/portautensile) | 1 g |
| 4 | Step C3 (engagement, rest) | 1–2 g |
| 5 | Step C2 (gouge vs pezzo) | 2–3 g |
| 6 | Step C4 (backend + ADR-003) | 1–2 g |
| 7 | Step D (solo su necessità misurata) | — |

Criterio di uscita globale: **un pezzo del corpus importato dal kernel** lavorato con utensili
flat/ball/bull/V-bit, verificato con overcut/rest/collisioni e riprodotto in GPU a ≥ 30 fps, con
parità CPU↔GPU documentata.
