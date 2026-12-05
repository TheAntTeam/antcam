# Ricerca — simulazione del materiale realistica e computazionalmente leggera

> Obiettivo (richiesto): una simulazione dell'asportazione di materiale che sia **aderente alla
> realtà nell'aspetto** e, al tempo stesso, **leggera dal punto di vista computazionale**.
> Contesto: ADR-002 ha scelto `heightfield` come fonte di verità delle metriche e `smooth_columns`
> come vista transitoria; questo documento raccoglie la letteratura e il codice open source che
> permettono di sostituire `smooth_columns` con una vista **derivata dallo stato di verifica**.
> Data: 2026-12-01. Fonti: OpenAlex/arXiv/GitHub, full text dei PDF open access dove indicato.

## 1. Sintesi

Due domande separate: **come rappresentare il materiale** (deve essere preciso e veloce da
aggiornare) e **come renderizzarlo** (deve apparire realistico senza costare in CPU/GPU).

1. Il modello più promettente per unire *accuratezza* e *leggerezza* resta la famiglia
   **heightfield multi-risoluzione (quadtree) + dexel/tri-dexel**, con estrazione della superficie
   **feature-sensitive** (marching cubes esteso / dual contouring). È la direzione già percorsa dal
   settore: i verificatori commerciali usano dexel su GPU, la ricerca recente dimostra che i grid
   **gerarchici a tre livelli** battono il tri-dexel in precisione/efficienza.
2. Per non buttare via il lavoro fatto su `heightfield`/`smooth_columns`, la strada a minor rischio
   in due tempi è: (a) renderizzare l'heightfield **per-pixel con geometry clipmap/LOD + normal map +
   ambient occlusion**, ottenendo subito pareti nette e aspetto "solido" a costo minimo; (b) passare
   poi a un volume **tri-dexel** (o grid gerarchico) per sottosquadri/4° asse, se e quando serve.

## 2. Rappresentazioni del materiale (aggiornamento e metriche)

### 2.1 Heightfield / Z-map — ciò che abbiamo
- Vettore `z(x,y)` per cella; aggiornamento `O(celle nell'impronta)`, vectorizzato (già così in
  `backends/heightfield.py`). Ottimo per 3 assi 2.5D: metriche esatte entro la risoluzione, rest map,
  engagement, collisioni. **Limite**: una sola quota per colonna → pareti verticali come rampe larghe
  una cella, niente sottosquadri, sensibilità dipendente dalla direzione.
- **Miglioramenti documentati**: Z-map esteso con più segmenti per colonna (dexel); "enhanced Z-map"
  (Choi et al. 2002); Z-map compositi per 3+2 assi (2021). La variante **adaptive/quadtree** riduce
  memoria e lavoro solo dove serve.

### 2.2 Dexel e tri-dexel
- Un **dexel** è una colonna con una lista di segmenti `[entra, esci, …]` lungo una direzione; il
  **tri-dexel** mantiene tre griglie ortogonali (X/Y/Z) che si coprono a vicenda nei punti ciechi e
  rappresentano sottosquadri. Usato dai verificatori commerciali (ModuleWorks-class) per simulazione
  su GPU. Le tre griglie rendono l'aggiornamento banale e parallelizzabile: "nessun booleano 3D
  completo" (TriDexelMachining).
- **Validazione accademica**: tesi Polymtl 2025 (tri-dexel per digital twin, calcolo forze in tempo
  reale); tri-dexel per CWE (2023, validato contro misure). Costi: `O(E)` per dexel vs `O(E·3)` per
  tri-dexel; ricostruzione della mesh più complessa.
- Licenza/open source: `bernhardmgruber/tridexel` (BSL-1.0, C++, ricostruzione superficie da
  raycasting); `demonsthenis-elmas/TriDexelMachining` (MIT, C#/Unity, compute shader + linked list,
  rendering con un solo `DrawMeshInstancedIndirect`).

### 2.3 Voxel e grid gerarchici (tiled, three-level)
- "A comparison of six voxel-based data structures …" (2025, full text): confronta uniforme, tiled e
  tre griglie a tre livelli (UAA, UOA, …). Conclusione: **il grid uniforme è il più lento**; il tiled
  migliora molto ma degrada con branching factor alto (ottimo 4–8, inaccettabile oltre 32); i grid
  **a tre livelli** (in particolare **UOA**, "sandwich-like", e UAA) danno il miglior compromesso
  accuratezza/efficienza e battono il tri-dexel.
- "Tri-Level Grid and Envelope Theory" (Nie & Zhao 2025, full text): due livelli di raffinamento
  adattivo + intersezione sub-voxel con i bordi dei voxel fini; più efficiente del tri-dexel e più
  applicabile dei due livelli ad alta precisione. Envelope theory per i graze points (engagement).
- Implicazione per AntCAM: se si va verso il volume, **non** partire da un grid uniforme: adottare
  subito un quadtree/octree o un tri-level grid con branching factor 4–8.

### 2.4 Distance fields e surface extraction
- **ADF** (Adaptively Sampled Distance Fields, Frisken et al. 2000; composite ADF per milling, 2012):
  campo di distanza campionato adattivamente; "High accuracy NC milling simulation using composite
  ADF" (65 cit., CAD 2012) usa ADF per l'IPW e ricostruisce superfici accurate.
- **Estrazione superficie** feature-sensitive: Marching Cubes esteso (Kobbelt et al. 2001), Dual
  Contouring (Ju et al. 2002), Enhanced Dual Contouring per CNC (2024, full text). Servono se la
  sorgente è un volume/voxel e vogliamo spigoli vivi invece di "melassa".

### 2.5 Image-space CSG (depth buffer / GPU)
- Si usa il **depth buffer come Z-map hardware**: il pezzo è renderizzato come altezza nel framebuffer
  e la sottrazione del volume spazzato dall'utensile avviene renderizzando l'utensile (Inui et al.
  2013, full text; "low-end graphics hardware", 1998). Estremamente veloce (GPU), ma precisione
  limitata alla profondità e allettato dal framebuffer; adatto a verifica visiva rapida più che a
  metriche esatte.
- CSG image-based moderno: "Rendering techniques for hardware-accelerated image-based CSG" (2004) e
  "CSG trees of DEMs carved with spheres" (2023): terreno (DEM) come base + sottrazione di sfere, con
  tunnel e grotte in tempo reale — rilevante perché il nostro "stock − volume spazzato" è esattamente
  un albero CSG.

## 3. Rendering leggero dell'heightfield (senza cambiare rappresentazione)

Per la vista, non è obbligatorio passare subito a un volume: l'heightfield si può renderizzare in modo
che sembri un solido, con costo dominato dal numero di pixel (non di celle).

- **Geometry clipmap** (Losasso & Hoppe 2004, 279 cit.): anelli di griglie annidate intorno alla
  camera, `O(sqrt(n))` triangoli invece di `O(n)`. Adatto a Z-map grandi.
- **Continuous distance-dependent LOD** (Larsen & Christensen 2003, full text): riduzione continua
  dei triangoli in base all'errore in screen-space, con geomorphing per evitare il "popping"; CPU
  minima, pensato per schede "low-end".
- **Maximum mipmaps** (2008, 79 cit.): mipmap con il massimo (non la media) della quota → ray/cone
  tracing sull'heightfield senza fori; utile per ombre/occlusione coerenti.
- **Relief/parallax mapping** (2000, 2006): un quad + heightmap in fragment shader simula la
  profondità per-pixel; pareti e dettagli "finti" a costo di una texture — ottimo per zoom ravvicinato.
- **Normal map + ambient occlusion**: normali calcolate dalla griglia (filtro di Sobel sul campo z) e
  SSAO/HBAO (horizon-based) danno l'aspetto "lavorato" con due passaggi a schermo, senza geometria.
- In sintesi: **clipmap/LOD per la forma + normal map per la superficie + AO per la profondità** è la
  combinazione standard dei motori terreno ed è direttamente applicabile a `heightfield`.

## 4. Codice open source rilevante (con licenze)

| Progetto | Licenza | Rilevanza |
|---|---|---|
| `stevecad/camlib` | MIT (Rust) | CAM + stock simulation **tri-dexel** (tiene anche i sottosquadri), streaming e checks: riferimento architetturale moderno |
| `bernhardmgruber/tridexel` | BSL-1.0 (C++) | implementazione esemplare tri-dexel → mesh (tesi inclusa) |
| `demonsthenis-elmas/TriDexelMachining` | MIT (C#/Unity) | tri-dexel GPU: node pool, compute shader, rendering instanced |
| `jeyeager65/cnc-gcode-tools` | MIT (JS) | heightmap carving **in browser** + WebGL, risoluzione automatica (1–6 M celle); G0/G2 e probe |
| `CauldronDevelopmentLLC/CAMotics` | GPL (C++) | simulatore 3-assi completo: **solo ispirazione, nessun codice** |
| `aewallin/cutsim` | GPL-3.0 (C++) | volume removal/addizione con octree: ispirazione |
| `aewallin/opencamlib` | LGPL-2.1 (C++) | algoritmo CAM (non simulazione): ispirazione clean-room |

Regola del progetto (D "clean-room"): da progetti **GPL/LGPL** prendiamo solo idee e misure, mai
codice. Da progetti **MIT/BSL** si può riusare codice solo se dichiarato e compatibile con la nostra
politica (valutare `kernel/THIRD-PARTY.md`); il core AntCAM resta clean-room.

## 5. Raccomandazione per AntCAM

Fase A — **Vista derivata dall'heightfield** (basso rischio, riusa `heightfield`):
1. normal map da `z` (Sobel), colore base + ombreggiatura Oren-Nayar/Blinn;
2. SSAO/HBAO leggero (shader a schermo) → effetto profondità e pareti;
3. geometria con LOD: mesh ridotta lontano dal taglio (o clipmap), con **pareti "fittizie"**: dove il
   gradiente di `z` è ripido, il fragment shader mostra una parete verticale (parallax/steep parallax);
4. test visivo contro `smooth_columns` sulle demo (pocket/vbit/ball): deve *apparire* equivalente ma
   con metriche = `heightfield` (stessa fonte di verità).

Fase B — **Volume per sottosquadri/4° asse** (solo quando serve): tri-dexel (o grid gerarchico UOA)
con surface extraction dual contouring feature-sensitive. Lo postponiamo: la roadmap è 2.5D prima,
4° asse dopo (D9).

Criteri di decisione per la Fase B:
- serve solo se compaiono sottosquadri/4° asse continuo o pareti verticali "vere" obbligatorie;
- benchmark comparativo sullo stesso `tools/simulation_backend_bench.py` (tempo, memoria, errore
  volume vs riferimento) prima di adottarlo;
- la vista (render) non deve mai fornire metriche: le metriche restano nel backend di verifica.

## 5b. Fase B — progressi

- **Step 0 (fatto, 2026-12-01)** — rendering indicizzato e mesh a vertici condivisi:
  - le colonne `smooth_columns` ora emettono anelli top/bottom **una volta** e li riferiscono
    (prima ogni triangolo aggiungeva 3 vertici nuovi: ~160k vertici/frame → ~50-100k);
  - il viewer disegna con `glDrawElements` invece di `glDrawArrays`: niente più espansione CPU
    per triangolo e upload VBO ridotto da ~9 MB a ~3-5 MB/frame;
  - le normali per-vertice sono calcolate **una volta** nel precompute e salvate nella mesh.
  - Risultato: CPU per frame ~27 ms → ~1-2 ms; precompute ~8 s → ~5,6 s.
- **Step 0b (fatto, 2026-12-01)** — ottimizzazione del precompute `smooth_columns`:
  - triangolazione a orecchio **inlined** (niente chiusura `sign` né tuple di membership),
    salto del test di convessità per colonne con ≤4 vertici, e **buffer flat** (liste di float/int
    invece di tuple, `asarray(flat).reshape`): precompute 5,6 s → **~2,1 s** (38 ms/frame).

## 5c. Analisi del precompute

`material_meshes` su un frame medio di `smooth_columns` (88 ms/frame profiler, ~38 ms misurati, ~8.900 colonne):

| Costo | ms/frame | Note |
|---|---:|---|
| `_add_smooth_column` (loop per colonna) | 36 | assemblaggio vertici/triangoli in Python |
| `numpy.asarray` (liste → array) | 31 | conversione finale di ~50k tuple |
| `list.extend` + generatori | 31 | i due anelli top/bottom per colonna |
| ear clipping (colonne concave) | 10 | già ottimizzato |

Conclusione: il costo residuo è **Python per-colonna + conversione liste→array**, non Shapely.
Le strade per ridurlo sono: (a) assemblaggio vettorizzato con `shapely.get_coordinates` e array
preallocati; (b) non emettere i lati interni ridondanti delle colonne stock (servono solo al
contorno esterno e al bordo tasca); (c) la **Fase B GPU** (dexel/image-space) che sostituisce
del tutto questa rappresentazione.

- **Prossimo**: simulazione/rappresentazione **su GPU** (tri-dexel in compute shader o depth-buffer
  Z-map) per eliminare anche l'upload per-frame e supportare sottosquadri/4° asse.

## 6. Bibliografia (selezione)

*Full text letti* — tri-level grid + envelope theory: Nie & Zhao, *Machines* 13:69 (2025), DOI
10.3390/machines13010069; six voxel data structures: *Int. J. Adv. Manuf. Technol.* (2025), DOI
10.1007/s00170-025-16321-0; GPU Z-map/depth-buffer: Inui, Umezu, Shinozuka, *Trans. ISCIE* 26(3) 2013;
Enhanced Dual Contouring per CNC: Research Square (2024), DOI 10.21203/rs.3.rs-4120831/v1;
image-based CSG: WSCG 2004 (M11); CDLD per heightmap: Larsen & Christensen, WSCG 2003.

*Abstract/metadati* — ADF: Frisken et al., SIGGRAPH 2000, DOI 10.1145/344779.344779; composite ADF
milling: *Computer-Aided Design* 44(7) 2012, DOI 10.1016/j.cad.2012.02.002; dual contouring: Ju et
al., SIGGRAPH 2002, DOI 10.1145/566570.566586; feature-sensitive surface extraction: Kobbelt et al.,
SIGGRAPH 2001, DOI 10.1145/383259.383265; geometry clipmaps: Losasso & Hoppe, SIGGRAPH 2004, DOI
10.1145/1015706.1015799; maximum mipmaps: Tevs et al., I3D 2008, DOI 10.1145/1342250.1342279; relief
mapping: Oliveira et al., SIGGRAPH 2000, DOI 10.1145/344779.344947; enhanced Z-map: Choi et al.,
JMPT 2002, DOI 10.1016/S0924-0136(02)00761-6; tri-dexel CWE: *Int. J. Adv. Manuf. Technol.* (2023),
DOI 10.1007/s00170-023-10950-z; GPU voxel-based machining: *Int. J. Adv. Manuf. Technol.* (2021), DOI
10.1007/s00170-021-07001-w; virtual workpiece: *Int. J. Adv. Manuf. Technol.* (2011), DOI
10.1007/s00170-011-3431-2.
