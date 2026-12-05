# ADR-003 — motore SDF come backend di verifica

> Data: 2026-12-05. Stato: **accettato e implementato** (`simulation/backends/sdf.py`).
> Contesto: ADR-002, `PLAN_SDF_NEXT.md` (Step A–C), `SDF_ENGINE_BENCH.md`.

## Contesto

ADR-002 fissa `heightfield` come unico backend di prodotto per verifica e vista, perché una mappa di
altezze risponde in 2.5D in modo esatto e a basso costo: colonne, rest sopra una quota, engagement
radiale, collisioni base. Non può però rispondere a tre domande che servono alla verifica CAM:

1. **pareti verticali e sottosquadri** con il loro volume reale (una Z-map ha una quota per colonna);
2. **gouge contro il pezzo di progetto** (serve un campo volumetrico da confrontare con il B-rep);
3. **interferenza della parte non tagliente** dell'utensile (gambo e portautensile), che è un problema
   volumetrico sopra il taglio.

Gli Step A–C hanno prodotto il motore che lo sa fare: campo SDF su griglia, carve del volume spazzato
esatto, profili utensile, metriche (engagement/rest) e collisioni dell'assieme, con parità CPU↔GPU
verificata e benchmark misurato (`SDF_ENGINE_BENCH.md`). Questo ADR decide **come entra nel prodotto**.

## Decisione

`simulation/backends/sdf.py` implementa `SimulationBackend` con le stesse firme degli altri backend:

| metodo | implementazione |
|---|---|
| `apply_move` | `sdf3d.carve_segments` (volume spazzato esatto, chunk da 1 mm come il GPU), volume rimosso dal conteggio dei voxel |
| `rest_state` | `sdf_metrics.rest_state` (materiale sopra una quota, regioni connesse, volumi 3-D) |
| `engagement_at` | `sdf_metrics.engagement_at` (disco polare + colonne verticali) |
| `collision_checks` | punta sotto stock / plunge non dichiarato / footprint fuori stock / rapido in materiale sul campo, **più** gambo e portautensile con `holder.check_assembly` |
| `fingerprint` | sha256 del campo + impostazioni |
| `snapshot` | copia congelata del campo, renderizzata con marching cubes (`render.sdf_values_to_mesh`) |

Ruolo: **verifica**, non vista. Il backend non è il default e la vista resta `heightfield`/
`smooth_columns` (ADR-002); l'UI GPU con SDF è una vista di analisi, non il flusso di prodotto.

## Parametri e politica

`SdfSettings`: `resolution_mm` (default 0,5), `chunk_mm`, `holder` (`HolderProfile`, opzionale),
`shank_clearance_mm = 0`, `holder_clearance_mm = 0,5` (decisione utente), `precise_distance = True`,
`bottom_clearance_mm`, `tolerance_mm = 0` per le metriche, `narrow_band` / `band_block` /
`band_levels` / `narrow_band_min_cells` / `dense_budget_mb` / `local_refine` per il motore a mattoni
(sotto).

### Due motori, un campo (step D2)

Il backend sceglie come tenere il campo:

- **denso** (`sdf3d.SdfGrid`): un float32 per cella. Fino a `narrow_band_min_cells` celle (32 M, cioè
  128 MB) è la scelta automatica.
- **narrow band** (`banded.BandedGrid`): mattoni 8³ con stato *solido* (stock intatto, distanza
  analitica, zero allocato), *banda* (allocato, distanza vera per cella) e *aria* (rimosso e oltre la
  banda, valore saturato a due celle). Sopra la soglia è il default; `narrow_band=True/False` lo forza.

I due motori condividono il box di carving (`sdf3d.carve_cell_box`) e la stessa CSG, quindi i numeri
coincidono: volume rimosso identico, valori identici dentro la banda, rest map ed engagement identici
(`tests/test_sdf_backend.py`), e il contratto completo gira su entrambi (`test_backend_contract.py`,
variante `sdf_narrow_band`). Misure: flange 132×64×18 a 0,05 mm, spianatura Ø10 → **206 MB allocati
contro 4,9 GB** del campo denso (`reports/simulation/SDF_STEP_D_BENCH.md` §5).

Sopra la banda il campo a mattoni *satura* (un mattone d'aria vale `+band_mm` qualunque sia la distanza
vera), il che rende inutilizzabile una clearance in millimetri: con 2 mm di spazio libero reale il
controllo assieme leggeva 0,2 mm e segnalava un'interferenza che non esisteva (caso riprodotto in
`PLAN_SDF_NARROW_BAND.md` §2.1). La risposta è una **piramide** (`simulation/pyramid.py`): il livello ℓ
è lo stesso motore a `2^ℓ·resolution` e il top è una distance transform esatta su una griglia grossa
(poche decine di k celle). Con `band_levels = 3` (default) il costo misurato è **+36 % memoria e +25 %
tempo** sul flange a 0,05 mm.

L'errore della piramide è però **relativo** (cresce con la distanza che il livello copre), quindi:

- `band_levels` è **limitato dalla clearance**: `resolution·2^levels ≤ clearance/2`. Con portautensile a
  0,5 mm e 0,05 mm di risoluzione sono 2 livelli, non 3;
- `check_assembly` riceve `field_error_mm` e segnala solo violazioni **certe**
  (`distanza + errore < clearance − margine`): nessun falso positivo per costruzione;
- se l'errore supera `clearance/2` il backend **rifiuta** la configurazione (banda singola, denso senza
  EDT, piramide troppo grossa) invece di accettare silenziosamente una frazione della clearance;
- la fascia di incertezza attorno alla soglia viene **decisa** da `local_refine` (default): una distance
  transform densa del segno esatto in un box attorno ai soli campioni in gioco (raggio = clearance + 3
  celle). Il sampler raffinato coincide con la EDT dell'intero campo a 0,0000 mm sui punti entro 1,5 mm,
  quindi `field_error_mm` è 0; un box che sfonda il budget resta sul lower bound (può segnalare in più,
  mai in meno). Con `local_refine=False` tornano l'errore dichiarato e il guardrail a metà clearance.

Due cose avevano bisogno di un array denso per natura — lo snapshot per il marching cubes e la distance
transform per le clearance in millimetri. La seconda è risolta da `local_refine` (§ sopra), la prima da
un mesher a cluster di mattoni (`render.sdf_bricks_to_mesh`, stessa superficie del mesher denso e 1/11
della memoria a 0,05 mm), quindi lo snapshot non richiede più la copia; il rest map non richiede più
nulla di denso perché lavora sul reticolo dei mattoni (`sdf_metrics.rest_state_bricked`).

Il motore a mattoni materializza comunque il campo su richiesta per la distance transform, ma solo entro
`dense_budget_mb` (512 MB, default di `DENSE_BUDGET_MB_DEFAULT`). Oltre quella soglia:

- `capabilities.supports_rest_map` e `supports_snapshot` diventano **False**, quindi `simulate()`
  completa lo stesso (rest map vuota con warning, `SimulationResult.snapshot = None`) invece di
  fallire alla fine del job;
- una richiesta esplicita di `snapshot()` o `rest_state()` lancia `MemoryError` nominando
  `dense_budget_mb`, invece di allocare gigabyte in silenzio;
- le clearance dell'assieme usano il campo carve (lower bound, quindi conservative) e la nota in
  `capabilities` lo dichiara. Dentro i mattoni d'aria la distanza satura: basta per verifica (gouge, leftover,
engagement), non per numeri che pilotano decisioni — quelli restano al backend denso (ADR-002).

- **Solo la parte non tagliente fa collisione**: il volume rimosso si ferma a `flute_length_mm`, e il
  controllo parte da lì (`HolderProfile.from_tool` deriva lunghezza eliche e diametro gambo
  dall'utensile, così i due modelli non possono divergere).
- **Le collisioni si registrano e la simulazione prosegue** (decisione utente): finiscono in
  `SimulationResult.collisions` e nei warning, non fermano il job, e comunque il gambo non "taglia".
- **Precisione delle misure**: la *profondità* di interferenza e il *punto* di contatto vengono
  raffinati per bisezione (`holder.check_assembly`), e una *clearance in millimetri* va misurata con
  `sdf3d.material_distance_sampler` (distance transform), perché la magnitudine del campo carve in aria
  è solo un lower bound. `precise_distance=True` ricostruisce quel campo dopo ogni mossa di taglio;
  con `False` il controllo usa il campo carve (segno esatto, clearance conservativa) e costa meno.
- **Tolleranza delle metriche a 0**: il segno del campo è esatto; una banda positiva scarterebbe lo
  strato più esterno di materiale (5 % del volume di rest a 0,1 mm, misurato).

## Costi misurati (AMD 760M, CPU, `simulate()` completo)

| Caso | Celle | Tempo | Note |
|---|---:|---:|---|
| tasca 50×35, 12 passate, ris. 0,5 mm | 0,25 M | 0,21 s (18 ms/mossa) | `precise_distance` attivo |
| stessa, ris. 0,25 mm | 1,76 M | 0,14 s (12 ms/mossa) | il carve è locale al box dell'utensile |
| `heightfield` 0,1 mm, stesso percorso | — | 0,06 s | riferimento |
| campo del pezzo (C2) su `flange`, 0,5 mm | 0,9 M | 0,22 s | rasterizzato + flood fill + EDT |
| collisione assieme, 816 mm di percorso, passo 0,5 | — | 1,3 s | 2,5 M campioni + raffinamento |

Volume rimosso contro l'analitico: **0,11 %** a 0,1 mm; rest contro il valore atteso: **0,01 %**.

## Conseguenze

- `tests/test_backend_contract.py` include `sdf` fra i backend: qualunque regressione del contratto si
  vede subito, come per gli altri.
- Il gouge (C2) e l'interferenza dell'assieme (C1) sono disponibili *solo* da questo backend; chi
  decide (planner, gate di validazione) deve dichiarare quale backend usa, perché le risposte non sono
  equivalenti (2.5D vs 3-D).
- Costo e memoria del motore denso crescono con O(n³): 0,5 mm è il default, 0,25 mm per la verifica
  fine. Per i pezzi grandi a 0,05–0,1 mm il backend passa al motore **narrow band** (mattoni, Step D2):
  stessi numeri dentro la banda, memoria O(superficie) — a 0,05 mm il flange passa da 4,9 GB a 206 MB.
  Restano densi la vista, il marching cubes e il buffer GPU, che hanno bisogno del campo intero.
- Attrezzaggio (morsa, staffe, piano) resta fuori scope: oggi l'unico ostacolo è lo stock
  (`STATUS.md`, follow-up).
- Il calcolo dell'engagement/rest **per decisioni** resta ancorato al backend `heightfield`
  (`AGENTS.md`): l'SDF è per la verifica, non per pilotare scelte di taglio.

## Alternative scartate

- **Solo `heightfield`**: non vede sottosquadri, gouge volumetrici, né il gambo/portautensile.
- **SDF come backend di prodotto**: O(n³) di memoria e un campo che è un lower bound; per la vista e
  per i numeri correnti la Z-map è più precisa a parità di costo.
- **Query punto-triangolo per il pezzo**: esatta ma 3,3 ms/punto sul `flange` (≈50 min per una griglia
  0,5 mm); scartata per rasterizzato + flood fill + distance transform (0,22 s, segno esatto).
