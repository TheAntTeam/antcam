# Narrow band lato GPU — piano

> Stato: **piano chiuso** — M1–M6 fatti. Il percorso a mattoni è esposto dal prodotto
> (`--bricks`), con la risoluzione scelta dal budget. (`simulation/brick_atlas.py`, ramo `u_brick` dello shader, atlas in GPU,
> parità CPU↔GPU a 0,0003 mm su 40 sonde), M3–M5 da fare. Nasce da
> `PLAN_SDF_NARROW_BAND.md` §7 (fuori scope: «la vista GPU carica ancora un volume denso») e dalle
> misure del §6 di `reports/simulation/SDF_STEP_D_BENCH.md`.
> Punto di partenza: `ui/sdf_gpu_viewer.py` (1256 righe, il motore GPU attuale).

## 1. Com'è oggi, e perché non regge 0,05 mm

Il viewer GPU (`antcam-sdf-gpu`) tiene **tutto** in una texture 3D densa `r32f`:

| pezzo | shader | cosa fa |
|---|---|---|
| carving | compute (`_COMPUTE`) | `imageLoad`/`imageStore` su `image3D u_sdf`: inizializza il box e sottrae il volume spazzato (`max(value, -swept_sdf)`) |
| rendering | fragment (`_FRAGMENT`) | sphere tracing per pixel con `trilinear_sdf` (tap manuale su 8 texel) e `sample_sdf` che estende il campo fuori dalla griglia |

Conseguenza: la memoria cresce con O(n³). Il flange 132×64×18 a 0,05 mm sono 1,2 G celle = **4,9 GB** di
texture, che nessuna GPU di questa macchina regge; la CPU già oggi lavora in 169 MB (§4.2 di
`PLAN_SDF_NARROW_BAND.md`). Il viewer quindi si ferma prima, e la mesh a 0,05 mm che il CPU sa produrre
(`render.sdf_bricks_to_mesh`) non ha una vista GPU corrispondente.

## 2. Cosa deve diventare

Tre oggetti GPU al posto di uno, esattamente i tre che `simulation/brick_atlas.py` già impacchetta e sa
campionare in CPU:

| oggetto | formato | dimensione | contenuto |
|---|---|---|---|
| `u_atlas` | `image3D r32f` (+ `sampler3D`) | `(righe·lato, colonne·lato, block+2)` | i mattoni di banda, ognuno con il padding `mode="edge"` di 1 cella |
| `u_slot` | `image3D r32i` | `(nbx, nby, nbz)` | slot dell'attico, `-1` = nessun texel |
| `u_state` | `image3D r8ui` | `(nbx, nby, nbz)` | `SOLID` / `BAND` / `AIR` |

`nbx·nby·nbz` a 0,05 mm sul flange = 2,45 M voci → slot 9,8 MB + state 2,5 MB, cioè **12 MB di tabelle +
380 MB di atlas** contro 4,9 GB: il fattore 13× che serve.

Lo shader di rendering sostituisce `trilinear_sdf` con una **lettura a mattoni**:

```glsl
float cell_sdf(ivec3 c) {                     // spec: brick_atlas.BrickAtlas.cell_value
    ivec3 b = c / u_block; ivec3 l = c % u_block;
    uint st = imageLoad(u_state, b).r;
    if (st == SOLID) return box_sdf(cell_world(c));      // stock intatto: nulla in memoria
    if (st == AIR)   return u_band_mm;                   // rimosso e oltre la banda
    ivec3 s = ivec3(imageLoad(u_slot, b).r % u_cols, imageLoad(u_slot, b).r / u_cols, 0);
    return texelFetch(u_atlas, ivec3(s.xy * u_square + l.xy + u_pad, l.z + u_pad), 0).r;
}
```

Il resto (`sample_sdf`, gradiente, sphere tracing, overlay utensile/assieme, modalità debug) non cambia:
la specifica del campionamento è **già scritta e testata in CPU** (`BrickAtlas.sample`, confronto
esatto con `BandedGrid.sample`: 0,00e+00 di differenza su 5000 punti a 0,25 e 0,1 mm), quindi la parte
GPU è la traduzione di una funzione con un riferimento eseguibile.

## 3. Carving: allocatore di mattoni sul compute shader

Oggi il compute scrive celle. Deve scrivere **mattoni** e allocarli la prima volta che li tocca:

1. `u_mode = 1` (carve): per ogni gruppo di lavoro (un mattone) si calcola se il box dell'utensile lo
   interseca (stesso `carve_cell_box` della CPU, già condiviso da denso e bande);
2. se lo interseca e lo stato è `SOLID`: `imageAtomicAdd(u_counter, 1)` sul free-list, `imageStore` del
   nuovo slot e dello stato `BAND`, poi riempimento del mattone con `box_sdf` (come oggi per il box) e
   `max(value, -swept_sdf)` cella per cella;
3. se è già `BAND`: si aggiorna solo (`max`), senza allocare;
4. se è `AIR`: si salta — il carving può solo togliere materiale (invariante già usata in CPU);
5. **rilascio**: un secondo dispatch per mattone calcola il minimo delle 512 celle; se `min > band` lo
   stato diventa `AIR`, lo slot torna libero (`imageAtomicAdd` sul contatore del free-list) e il
   minimo si salva in un `image3D r32f` `u_air_bound` (il `bound()` della CPU, punto O1 del piano CPU).

GL 4.3 ha `imageAtomicAdd` su `r32ui`: nessuna estensione, nessun compute shader indiretto necessario.

## 4. Numeri di budget

| risoluzione (flange) | mattoni di banda | atlas | tabelle | totale GPU | denso oggi |
|---|---:|---:|---:|---:|---:|
| 0,25 mm | ~2,5 k | 10 MB | 0,2 MB | **10 MB** | 43 MB |
| 0,1 mm | ~25 k | 100 MB | 3 MB | **103 MB** | 628 MB |
| 0,05 mm | ~95 k | 380 MB | 12 MB | **392 MB** | 4 957 MB |

Misurato sul blocco di test 30×20×10 (mattoni residenti / atlas): 0,25 → 314 / 1,3 MB, 0,1 → 2 160 /
8,7 MB, 0,05 → 8 552 / 34,7 MB, contro 2 / 26 / 199 MB densi.

Costo per tap in più rispetto a oggi: due `imageLoad` (slot e state) + una `texelFetch`, contro 8
`texelFetch`. Su una superficie curva il tap semplice è *più economico* del trilineare denso: il
budget di 0,5 ms/frame (`SDF_ENGINE_BENCH.md`) ha margine.

## 5. Milestone

| # | attività | uscita |
|---|---|---|
| **M1** ✅ | `simulation/brick_atlas.py`: packing + sampler di riferimento | 5 test: campionamento esatto vs `BandedGrid`, layout round-trip, memoria < 25 % del denso, griglia intatta senza texel |
| **M2** ✅ | vista GPU **statica**: la CPU carica il campo (già a mattoni) e il fragment shader legge atlas+tabella. Nessun carving GPU | `tools/sdf_brick_parity.py`: **0,0003 mm** di scarto massimo su 40 sonde in banda contro `BrickAtlas.sample`; il path denso (`tools/sdf_parity.py`) resta identico al bit (0,01732 / 0,04110 / 0,00430 / 0,00429 / 0,04447) |
| **M3** ✅ | carving GPU nell'atlas: allocatore (atomici), riempimento, aggiornamento | `tools/sdf_brick_gpu.py`: **0,0376 mm** di scarto massimo su 40 sonde in banda contro `BandedGrid` (tolleranza mezza cella = 0,1 mm), con allocatore `imageAtomicAdd`, padding mirrorato e nessun upload dal client |
| **M4** ✅ | rilascio dei mattoni svuotati + `u_air_bound` + riuso degli slot | `_RELEASE_BRICK` (secondo pass sulla stessa gamma di mattoni, `atomicMin` sui bit dei float): un mattone svuotato diventa `AIR` (codice 2), il suo minimo va in `u_air_bound` e lo slot torna sulla **free list**, che l'allocatore consuma prima di crescere. Misure: 170 sonde su un job di tre passate → **493 slot mai usati, 177 liberi, 316 vivi** contro 367/128 del CPU; **130 sonde rispondono +band e 0 sono troppo vicine** al materiale (invariante di saturazione); parità in banda **0,0003 mm** |
| **M5** ✅ | LOD per **selezione della risoluzione**: `brick_atlas.choose_brick_resolution` prende il livello più fine (multiplo di 2) i cui mattoni stanno nel budget; il viewer rifiuta con il numero giusto se nemmeno quello basta | misurato: richiesta 0,05 mm con budget 8 MB → **0,4 mm, 1040 mattoni, 4 MB** invece di 396 526 mattoni; richiesta 0,1 mm con 384 MB → tiene 0,1 mm (50 388 mattoni, 202 MB) |
| **M6** ✅ | misure, CLI e doc | `--bricks` / `--brick-budget-mb` nel prodotto, che stampa la scelta (`bricks: 0,1 mm, up to 50388 bricks (202 MB)…`); `tools/sdf_brick_gpu.py` misura **0,2 ms/frame** a 0,2 mm su 1180×760 (solo tracing, campo statico) contro 5,6 ms del denso alla stessa risoluzione; parità e saturazione in `STATUS.md` |

M2 è il taglio che rende la cosa verificabile subito: il viewer mostra il campo che la CPU ha già
validato, senza toccare il compute. M3 estende la GPU dove serve l'interattività (carving durante il
playback).

### 5.1 Esito di M2 (2026-12-05) e cosa ha insegnato sul binding

Il ramo `u_brick` dello shader legge l'atlas **in CPU e in GPU con la stessa funzione**: la spec è
`BrickAtlas.cell_value`, la traduzione è `cell_sdf` nel GLSL, e `tools/sdf_brick_parity.py` confronta le
due (segnale nel pixel via `u_debug == 5`, come per il motore denso). Misura: **0,0003 mm** di scarto
massimo su 40 sonde dentro la banda, con atlas da 1,47 MB contro 2 MB densi sul blocco di test.

Tre cose che il binding PySide6 ha imposto (tutte in `PYSIDE6_GL_FINDINGS.md`):

1. **`QOpenGLTexture.setData` su un target 3D consegna zeri**, senza errore: l'atlas e la tabella
   viaggiano quindi come due immagini **2D RGBA32F** (quattro valori per texel) e l'indice lo calcola lo
   shader (`flat_texel`). È lo stesso percorso della texture degli stamp, l'unico provato su questa
   piattaforma.
2. **Le texture intere (`R32I`/`R8U` + `isampler3D`) non arrivano**: state e slot stanno in un unico
   `float32` per mattone, `(slot + 1) * 4 + state`, esatto nel mantello a 24 bit e decodificato con
   aritmetica intera.
3. **I sampler nuovi devono avere un'unità esplicita**: lasciati a 0, in modalità densa puntavano a una
   texture **3D** e il draw diventava indefinito — frame vuoto, nessun errore. Da qui
   `u_atlas = 3`, `u_table = 4` impostati sempre.

Il layout dell'atlas è per **blocco contiguo per mattone** (`slot * volume`), non a tiling: un
`floor`/`mod` in meno nel GLSL e un off-by-one in meno da cercare (due li avevo già presi nel packing).

### 5.3 Esito di M4 (2026-12-05)

Il rilascio replica quello della CPU (`BandedGrid._release`) con due accorgimenti GL:

- `atomicMin` non esiste per i float: il minimo del mattone si prende sui **bit** (`floatBitsToInt`), che
  per i float non negativi hanno lo stesso ordinamento degli originali (un valore negativo non satura
  mai un mattone, quindi la restrizione non cambia la semantica);
- il secondo pass gira sulla **stessa gamma di mattoni** del carve (nessun giro sull'intero reticolo),
  e la free list è uno stack in un'immagine `r32ui` con un contatore 1×1: l'allocatore consuma prima
  quello, poi il contatore delle slot mai usate.

Verifica funzionale (`tools/sdf_brick_gpu.py`): delle sonde che rispondono `+band`, **nessuna** è a meno
di `0,9·band` dal materiale secondo il campo denso — cioè la saturazione compare solo dove non porta
informazione, come nel test CPU `test_no_cell_within_the_band_is_saturated`.

Nota: CPU e GPU non rilasciano *esattamente* gli stessi mattoni (il criterio CPU include le celle fuori
griglia), quindi la tabella dei due campi non è identica mattone per mattone; l'invariante che conta — la
saturazione solo oltre la banda — è verificata su entrambe.

### 5.2 Esito di M3 (2026-12-05): sei trappole del binding, tutte documentate

Il carving GPU funziona: `_CARVE_BRICK` (un workgroup `8×8×8` per mattone) alloca con `imageAtomicAdd`
su un `uimage3D` 1×1×1, riempie il mattone dalla distanza analitica dello stock, sottrae il volume
spazzato con lo stesso profilo del motore denso e scrive anche il padding mirrorato. Verifica:
`tools/sdf_brick_gpu.py` → **0,0376 mm** su 40 sonde in banda contro `BandedGrid` (la differenza è
l'interpolazione trilineare della GPU contro il valore di cella del CPU, più il passo dell'encode).

Il percorso è stato lungo perché **sei** comportamenti del binding/GL erano silenziosi o fuorvianti:

| # | trappola | sintomo | correzione |
|---|---|---|---|
| 1 | `QOpenGLTexture.bind(unit)` vuole l'**indice** dell'unità, non `GL_TEXTURE0+n` | GL error 1280 a ogni bind (funzionava per caso grazie al `glActiveTexture` precedente) | `bind(3 + index)` |
| 2 | `setUniformValue(loc, float)` risolve sull'overload **int** | GL error 1282 sui uniform `float` | `setUniformValue1f` per gli scalari, la forma generica solo per i vettori |
| 3 | `setUniformValue3f`/`2f`/`4f` non esistono nel binding | `AttributeError` | forme tipizzate solo per `1f` |
| 4 | gli `ivec3` non hanno setter (né int-vec né float-vec) | uniform a zero, indici sbagliati | dichiararli `vec3` e convertire nel GLSL |
| 5 | una texture resta legata come **image** `WRITE_ONLY` mentre il frammento la campiona | GL error 1282 sul draw | `glBindImageTexture(unit, 0, …)` a fine pass |
| 6 | il fallback del ramo denso rimetteva `u_brick = 0` | il frammento leggeva la texture densa inesistente → campo 0 | il fallback vale solo se non ci sono né atlas né tabelle possedute |

La diagnosi è stata possibile perché ogni ramo ha una **sonda** dedicata nel viewer (`u_debug` 9 =
tabella mattoni, 10 = cella grezza, 11 = atlas grezzo, 12 = uniformi di layout, 13 = indice/slot
calcolati), più `_check_gl` che registra il primo errore GL con l'etichetta del punto. Senza le sonde
questi sei problemi sarebbero sembrati un unico "il campo esce sbagliato".

### 5.4 Esito di M5–M6 (2026-12-05)

**M5** ha preso la strada della *selezione* invece del misto di livelli: `choose_brick_resolution`
sceglie il livello più fine che entra nel budget, e il viewer rifiuta con un messaggio che nomina la
capacità se nemmeno il più grosso basta. Il misto (un atlas per livello, trace che scende di livello
come `PyramidGrid.sample_with_error`) resta possibile — la struttura CPU esiste già — ma non è
necessario per vedere un pezzo: si perde dettaglio uniformemente invece di perderlo a chiazze.

Misurato con `--demo pocket`:

| richiesta | budget | scelta | mattoni | atlas |
|---|---:|---|---:|---:|
| 0,05 mm | 8 MB | **0,4 mm** | 1 040 | 4 MB |
| 0,1 mm | 384 MB | 0,1 mm (invariata) | 50 388 | 202 MB |

**M6**: il percorso a mattoni è ora prodotto vero — `--bricks` e `--brick-budget-mb` sulla CLI di
`antcam-sdf-gpu`, con la riga di log che dice cosa ha scelto e perché. Costo del tracing col campo a
mattoni: **0,2 ms/frame** a 0,2 mm su 1180×760 con la camera del tool (campo statico, quindi solo
shading), contro **5,6 ms** del denso alla stessa risoluzione e viewport (`SDF_ENGINE_BENCH.md`): il tap
a mattoni costa due `imageLoad`/`textureFetch` in meno del trilineare denso e non attraversa i texel
vuoti.

## 6. Rischi

| rischio | mitigazione |
|---|---|
| divergenza CPU↔GPU sul campionamento (la lezione dello Step A4.1 e del §3.5) | la specifica è `BrickAtlas.sample`, testata esatta; la parità GPU è un test, non un'occhiata |
| bordi dei mattoni (seam) | padding `mode="edge"` di 1 cella, già nel packing; il test di layout verifica i texel, non solo il campione |
| texel non scritti (NaN → artefatti) | atlas inizializzato a 0 e letto **solo** tramite slot ≥ 0 |
| atomici senza spazio (atlas pieno) | `M5`: LOD, non rifiuto; nel frattempo contatore e stato di "pieno" espliciti, e la CPU sa già impacchettare |
| PySide6: niente `glGetTexImage`, niente `glDrawElements` | readback via render-to-texture + `glReadPixels` (già in uso), mesh espanse con `glDrawArrays` |
| il path denso resta il default dei job piccoli | `narrow_band` decide come in CPU (`narrow_band_min_cells`): niente regressioni sui casi di oggi |

## 7. Fuori scope

- Compressione dell'atlas (r16f, BC) e texture sparse hardware (`NV_texture_sparse`/`ARB_sparse_texture`):
  il padding a 10³ texel è il compromesso scelto; si rivede solo se la memoria GPU diventa il vincolo.
- Carving GPU dei livelli grossi della piramide (M5 carica i livelli, il carving resta al livello 0).
- Attrezzaggio nella simulazione (fuori da questo piano).
