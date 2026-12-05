# ADR-002 — Backend di simulazione: heightfield per la verifica, smooth_columns solo per la vista

- Stato: **accettato e aggiornato** (2026-12-01; il 2026-12-05 `smooth_columns` è passato in
  `experimental/`: viola la regola vettorizzato/GPU di `AGENTS.md` — oggetti Python per-colonna)
- Dati: [`reports/simulation/BACKEND_BENCH.md`](reports/simulation/BACKEND_BENCH.md)
- Supera le scelte di backend in `PLAN_WEEK_3_HEIGHTFIELD.md` e
  [`reports/simulation/PRISM_MESH_PARETO.md`](reports/simulation/PRISM_MESH_PARETO.md)

---

## 1. Contesto

`simulation/` conteneva tre backend registrati (`heightfield`, `prism_mesh`, `smooth_columns`), sei
moduli prototipo esportati come API pubblica e tre documenti con tre scelte diverse. Il planner e la
validazione (fase 5) hanno bisogno di **un** backend di riferimento le cui metriche (volume rimosso,
materiale residuo, engagement, collisioni) siano affidabili su qualsiasi sequenza di mosse.

Benchmark su cinque job (tasca raster, incisione V-bit, passate ball, rampa 3D, forature) rispetto
a un riferimento indipendente:

| Backend | Errore volume (5 job) | Tempo per job | Mosse 3D | Setup |
|---|---|---|---|---|
| heightfield 0,25 mm | −5,0% … +0,0% (rampa −5%) | ~0,05 s | sì | immediato, streaming |
| heightfield 0,10 mm | −0,0% … +1,1% | ~0,3 s | sì | immediato, streaming |
| smooth_columns | −2,7% … **+55,5%** | 0,2–3 s | **no** (una Z per mossa) | richiede tutte le mosse |
| prism_mesh | **−50%** … +55,5% | 3–95 s | no | richiede FeatureGraph |

## 2. Decisione

1. **`heightfield` è il backend di verifica e l'unica fonte di verità** per metriche e decisioni:
   volume rimosso, rest map, engagement, collisioni. Planner, validazione e gate di esportazione
   (fase 5) usano solo questo backend.
   - Risoluzione di default 0,25 mm per l'interattività; 0,10 mm (o più fine) per la validazione
     prima dell'export.
2. **`smooth_columns` è un backend di sola visualizzazione** per il playback in UI, finché non esiste
   una vista derivata dallo stato di verifica. Limiti noti e documentati:
   - una quota per mossa: rampe ed elica sono sbagliate (test `xfail` strict in
     `tests/test_backend_contract.py`);
   - richiede tutte le mosse alla costruzione (non è incrementale/streaming).
   Nessuna metrica di `smooth_columns` può alimentare decisioni, warning di sicurezza o report.
3. **`prism_mesh` e i prototipi** (`local_columns*`, `local_shell`, `layered`, `planar`, `swept_tube`,
   `feature_mesh`, `mesh`) passano in `simulation/experimental/`: fuori dall'API pubblica, non
   importabili dal codice di prodotto (guardia `tests/test_architecture.py`), test con marker
   `experimental`, report in `reports/simulation/`.
4. **Confini**: il core di simulazione non importa Qt. Il viewer di playback è un entry point UI
   (`antcam-sim-view`); `antcam-sim` produce solo report JSON/PNG.
5. **Contratto comune**: ogni backend di produzione deve passare `tests/test_backend_contract.py`
   (volume esatto su passata a Z costante, determinismo, rest state, collisioni, rendering).

## 3. Direzione

L'obiettivo di prodotto è una simulazione **aderente alla realtà nell'aspetto e computazionalmente
leggera**, in cui ciò che si vede è ciò che è stato verificato. Due rappresentazioni divergenti
(una per i numeri, una per gli occhi) sono una soluzione transitoria.

Prossimo passo: ricerca su rappresentazioni del materiale e tecniche di rendering che uniscano
accuratezza e leggerezza (heightfield multi-risoluzione/quadtree, dexel/tri-dexel, indici spaziali,
estrazione di superfici e normali, GPU), con l'obiettivo di sostituire `smooth_columns` con una vista
derivata dallo stato di verifica. Esiti: [RESEARCH_SIMULATION.md](RESEARCH_SIMULATION.md);
gli esiti andranno in un ADR successivo.

## 4. Conseguenze

- Positive: una sola fonte di verità per le metriche; API pubblica ridotta (le esportazioni di
  `simulation/__init__.py` passano da ~75 a ~40 nomi); codice di prodotto ~3,5k righe invece di ~6k (~2,6k in `experimental/`);
  il core è testabile senza display.
- Negative: in UI la vista (`smooth_columns`) e la verifica (`heightfield`) possono divergere sulle
  mosse 3D fino alla sostituzione della vista; la UI oggi mostra solo job demo a Z costante.
- Il rendering dell'heightfield (`render.heightfield_to_mesh`) esiste già ma mostra le pareti
  verticali come rampe larghe una cella: è il limite visivo da risolvere con la ricerca.

## Decisione utente (2026-12-05): il playback di prodotto è il motore GPU

Il tab Simulazione di `antcam-rc4` è **`ui/sdf_gpu_viewer.py`** (`SdfGpuPanel`), cioè lo *stesso* codice,
gli stessi default e la stessa resa di `antcam-sdf-gpu`: carving in compute shader sul volume spazzato,
sphere tracing per pixel, utensile traslucido, traccia rossa delle collisioni d'assieme. Non esiste un
secondo motore di playback nel prodotto: il pannello a timeline con marching cubes
(`simulation_viewer.SimulationPanel`) è stato **rimosso** perché mostrava la stessa scena con un motore
diverso (mesh opache, opzione wireframe, utensile pieno).

`antcam-sim-view` resta come **confronto 2.5D** (`--backend heightfield|smooth_columns|sdf`, timeline di
snapshot): serve a paragonare le rappresentazioni, non è il percorso di prodotto.

Conseguenze, dichiarate qui perché cambiano la lettera del §1:

- `smooth_columns` (vista) e `heightfield` (verifica 2.5D) restano **implementati e testati**, e
  raggiungibili da CLI (`antcam-sim-view --backend smooth_columns|heightfield`) e dall'API: non sono più
  il percorso del prodotto ma il termine di confronto (il contratto comune li copre ancora tutti).
- il playback SDF tiene una **snapshot densa per frame**, quindi la risoluzione è fissata a 0,5 mm
  (`ui/simulation_viewer.py:SDF_PLAYBACK_MM`): 0,8 MB per frame sul job demo, ~10 ms di mesher per
  frame. A 0,25 mm sarebbero ~6 MB per frame e a 0,15 mm non entrerebbe in memoria.
- l'obiettivo del §3 (una sola rappresentazione per numeri e occhi) si avvicina: la vista ora è quella
  che verifica, con il prezzo della densità. Il narrow band (`simulation/banded.py`, `brick_atlas.py`)
  è la strada per toglierlo quando servirà risoluzione fine in playback.

Provato da `antcam-sim-view` (offscreen) e dai test `tests/test_simulation_panel_backend.py`.
