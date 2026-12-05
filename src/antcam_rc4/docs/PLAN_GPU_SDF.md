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
