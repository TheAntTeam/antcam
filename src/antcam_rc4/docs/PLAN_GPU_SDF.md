# Piano — accelerare la vista SDF e portare il carico sulla GPU

> Data: 2026-12-05. Contesto: `antcam-sdf-view` renderizza l'SDF 3D estraendo una mesh (marching
> cubes) e disegnandola. La resa è buona e le curve sono migliorate alzando la risoluzione, ma la
> riproduzione è lenta e **la GPU è quasi inattiva**: il collo di bottiglia è sulla CPU.

## 1. Numeri misurati (pocket, per frame)

| Fase | 0,20 mm | 0,15 mm | Dove |
|---|---:|---:|---|
| marching cubes (skimage) | 83 ms | 142 ms | CPU (C, single-thread) |
| espansione vertici (numpy) | 62 ms | 100 ms | CPU |
| upload VBO (glBufferData) | 39 MB | 70 MB | CPU→GPU |
| **totale per frame** | **~200 ms** | **~350 ms** | **→ 3–5 fps** |
| draw (glDrawArrays, 360–646k tri) | <1 ms | <1 ms | GPU (trascurabile) |

Carving all'istante 0: 0,6 s (0,20 mm) / 1,5 s (0,15 mm) — già ottimizzato (stamping locale).

**Diagnosi**: la GPU fa solo il raster di una mesh leggera; la CPU fa estrazione, espansione e
upload **ogni frame**. Inoltre `glDrawElements` è rotto in PySide6 (vedi `PYSIDE6_GL_FINDINGS.md`),
quindi disegniamo mesh non-indicizzate (3 vertici per triangolo → upload 3× più grande).

## 2. Cause radice

1. **Estrazione mesh sulla CPU** per ogni frame di playback.
2. **Espansione non-indicizzata** sulla CPU (glDrawElements indisponibile).
3. **Upload VBO** di decine di MB per frame.
4. Tutto ciò scala con la **risoluzione²**: curve più lisce ⇒ mesh enormi ⇒ ancora più CPU.

## 3. Opzioni di sistemazione

### A — Rapide (mantengono l'architettura attuale)

- **A1. Meshatura adattiva / decimazione**: le superfici piatte (top stock, pavimento tasca, pareti)
  non hanno bisogno della griglia fine; solo le curve sì. Un octree/decimazione taglia i triangoli
  ~10× → 0,15 mm di resa con ~60k triangoli. Effetto: upload ed espansione ~10× più veloci.
- **A2. Precomputo delle mesh**: estrarre le mesh di tutti gli snapshot all'avvio (con progress bar)
  ed evitare l'estrazione per frame. Vincolo memoria: 60 snapshot × 70 MB = 4 GB → serve A1.
- **A3. Render indicizzato**: aggirare `glDrawElements` (buffer di indici manuale via ctypes, o
  `QOpenGLBuffer.IndexBuffer` + `glDrawElements` con `bytes`): upload 3× più piccolo.

*Effetto combinato A1+A2+A3*: playback ~60 fps mantenendo l'attuale pipeline, GPU ancora poco
carica ma accettabile.

### B — Il vero fix: pipeline GPU-residente (compute)

- **B1. SDF sulla GPU**: griglia in **texture 3D**; l'asportazione (sottrazione del cilindro utensile)
  avviene con un **compute shader** (`imageLoad`/`imageStore`, GL 4.3+) o render-to-3D-texture con
  `min`-blend. Nessun ritorno alla CPU.
- **B2. Marching cubes / dual contouring sulla GPU**: compute shader con la tabella dei 256 casi
  (o dual contouring per spigoli vivi), scrittura in un **indirect draw buffer**. La mesh non passa
  mai dalla CPU.
- **B3. Rendering indiretto**: `glDrawArraysIndirect` sul buffer prodotto dal compute.

*Effetto*: carving + estrazione + draw **tutto sulla GPU**; la CPU guida solo la UI. È la soluzione
che mette davvero sotto carico la GPU ed è la strada dei verificatori commerciali (dexel/SDF su GPU).

### C — Alternativa: GPU ray marching (senza mesh)

- Riprendere lo sphere tracing ma con un **SDF vero** (non il `max(box, -tool)` che non è Lipschitz-1
  e causava gli artefatti), oppure con "enhanced sphere tracing". Rendering per-pixel, GPU-bound,
  zero mesh/upload. Più semplice di B ma sensibile alla qualità dell'SDF.

## 3b. Applicato: pipeline GPU-residente (`antcam-sdf-gpu`)

Implementato `ui/sdf_gpu_viewer.py`:

- SDF in **texture 3D `r32f`** (image unit 0);
- **init e carving in compute shader** (`imageLoad`/`imageStore`, dispatch sulla sola bbox dei
  timbri): nessuna griglia Python, nessun passaggio di dati sul bus;
- rendering **per-pixel** con sphere tracing e **interpolazione trilineare manuale** del campo
  (8 `texelFetch`), quindi indipendente dal filtro float dell'hardware;
- normali dal gradiente analitico del campo trilineare (h = 1 voxel) → nessun rumore per-pixel;
- playback: ogni tick fa dispatch dei timbri successivi → la lavorazione è continua e GPU-bound.

Misure (pocket demo, 1180×760, AMD Radeon 760M / Mesa):

| Risoluzione | Voxel | Carving (una volta) | Frame |
|---|---:|---:|---:|
| 0.20 mm | 3.3 M | 8 ms | 1.1 ms |
| 0.15 mm | 7.8 M | 11 ms | 1.1 ms |
| 0.10 mm | 25.4 M | 27 ms | 1.3 ms |

Confronto con la pipeline CPU precedente (marching cubes + espansione + upload): ~200–350 ms/frame
→ **~1.1 ms/frame** (≈200×), e il carving non è più ricostruito per frame.

Bug risolti durante il port:
1. il cilindro utensile era limitato alla quota del top stock → lasciava un "coperchio" di livello
   zero sopra la tasca (la superficie non veniva rimossa); ora taglia verso l'alto senza limite;
2. `sample_sdf` discontinuo al bordo della griglia → normali NaN/rumorose; ora
   `max(trilineare, distanza dalla griglia)`;
3. `QOpenGLWidget + QOpenGLExtraFunctions` va in segfault: le funzioni GL 4.3 si ottengono con
   `QOpenGLVersionFunctionsFactory.get(profile, context)`;
4. `makeCurrent()/doneCurrent()` dentro `paintGL` causavano crash: il carving gira nel paint, dove
   il contesto è già corrente;
5. `setUniformValue` non ha overload per ivec3 → uniform `vec3` e conversione in shader.

## 4. Piano consigliato

1. **A1 + A3** (1–2 giorni): decimazione adattiva + render indicizzato → risoluzione 0,15 mm
   visivamente liscia ma con ~60k triangoli e upload ~7 MB. Playback fluido già ora.
2. **B1** (1–2 giorni): SDF in texture 3D + asportazione con compute shader → il carving diventa
   GPU nativo e continuo (via il precompute CPU).
3. **B2+B3** (2–4 giorni): marching cubes/dual contouring su GPU + indirect draw → pipeline
   completamente GPU-residente, CPU a riposo.
4. (Facoltativo) **Vulkan**: non necessario per il 2.5D; utile solo se si vuole controllo totale su
   compute/indirect draw e per il futuro 4° asse/3D SDF sparsa.

## 5. Vincoli noti

- PySide6: `glDrawElements` e le texture raw sono rotte (vedi `PYSIDE6_GL_FINDINGS.md`); per B1/B2
  serve **GL 4.3+ (compute shader)** — verificare `GL_VERSION >= 4.3` all'avvio. Il compute shader
  non passa dalle funzioni raw rotte (usa `glDispatchCompute`), quindi è compatibile.
- Il vincolo vettorizzato/GPU resta: nessun oggetto Python per-cella; solo numpy/scipy + GPU.
