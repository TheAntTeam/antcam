# Panorama open source CAM — cosa esiste davvero

> Data della ricognizione: 2026-11-02.
> Obiettivo: capire se esiste un progetto open source avanzato quanto la direzione AntCAM
> (B-rep + AI decision layer + conoscenza + usura + 2.5D/4° asse + UX hobbista).

---

## 1. Verdetto

**No, non esiste un singolo progetto open source con la stessa combinazione.**

Esistono progetti molto forti su singoli assi:

- **FreeCAD CAM** è il più completo su B-rep, 3-assi, 4-assi, adaptive, tool library,
  simulazione e post.
- **Fabex/BlenderCAM** è ampio sulle strategie 2D/3D e sull’indexing 4-assi, ma è mesh-based.
- **Kiri:Moto** è un CAM browser completo, con indexing 4-assi e lathe, MIT.
- **OpenCAMLib** è la libreria di algoritmi 3D (drop-cutter/waterline) più nota.
- **CAMotics** è un simulatore 3-assi, non un CAM.
- **OpenCAMStudio / ivacam / PureCutCNC / EasyCAM5000** sono CAM hobby moderni,
  con tool library, simulazione e post; non hanno AI né B-rep come verità.
- **Shaft-Machining-Planner** è il progetto più vicino al nostro *decision layer*
  (LangGraph + RAG + evidence + fallback deterministico), ma pianifica processi per alberi,
  non toolpath 3-assi.
- I progetti di **tool wear prediction** sono esperimenti ML separati, non CAM integrati.

La nicchia che stiamo occupando — **B-rep truth + AI che propone/spiega + knowledge base
citabile + usura utensile + tool lifecycle + 2.5D/4° asse + UX hobbista** — è di fatto
**non presidiata** da un progetto open source maturo.

---

## 2. Tabella comparativa

Legenda: ✅ sì, ◐ parziale/limitato, — no.

| Progetto | Tipo | B-rep | 3-assi | 4-assi | Adaptive | Tool library | Simulazione | Wear/AI | Licenza | ⭐ |
|---|---|---:|---:|---:|---:|---:|---:|---|---:|---:|
| **FreeCAD CAM** | CAD+CAM desktop | ✅ OCCT | ✅ | ✅ rotary | ✅ | ✅ | ✅ | — | LGPL-2.1 | 35k |
| **Fabex / BlenderCAM** | CAM in Blender | — mesh | ✅ | ◐ manual indexing | ✅ | ✅ preset | ✅ mesh | — | GPL-3.0 | 588 |
| **Kiri:Moto** | CAM browser | — mesh | ✅ | ◐ indexed + lathe | ◐ | ✅ | ✅ animate | — | MIT | 929 |
| **OpenCAMLib** | libreria algoritmi | — | ✅ 3D | — | — | — | — | — | LGPL-2.1 | 551 |
| **CAMotics** | simulatore G-code | — | ✅ | — | — | — | ✅ | — | GPL-2+ | 766 |
| **OpenCAMStudio** | CAM Rust 2.5D | — | ✅ 2.5D | — | ◐ engagement-capped | ✅ | ✅ heightfield | — | GPL-3.0 | 11 |
| **ivacam** | CAM hobby Rust | — | ✅ 2.5D/3D | — | ◐ | ✅ | ✅ | — | GPL-3.0 | 9 |
| **PureCutCNC** | CAD/CAM browser | — STEP tessellato | ✅ 2.5D/3D | — | ◐ | ✅ | ✅ | — | Apache-2.0 | 109 |
| **EasyCAM5000** | CAM browser | — | ✅ 2.5D/3D | ✅ rotary | ◐ | ✅ | ◐ | — | AGPL-3.0 | 96 |
| **RotaryCAM / 3dCamSlicer** | CAM 4-assi | — mesh | ✅ | ✅ XYZ+A | — | ✅ | ✅ voxel | — | BSD-3 | 2 |
| **Shaft-Machining-Planner** | process planning | — | — | — | — | ✅ capability | — | ◐ RAG/LLM | MIT | 38 |
| **better-tool-library** | tool library FreeCAD | — | — | — | — | ✅ | — | — | MIT | 44 |
| **Tool-wear ML repos** | ricerca ML | — | — | — | — | — | — | ◐ | vari | 1–12 |

---

## 3. I progetti che contano davvero

### 3.1 FreeCAD CAM — il riferimento B-rep

Repo: https://github.com/FreeCAD/FreeCAD  
Licenza: LGPL-2.1-or-later.

Cosa ha:

- B-rep OpenCascade, quindi facce/spigoli esatti;
- 2.5D: profile, pocket, face, drilling, engraving;
- adaptive clearing;
- 3D surface: drop-cutter, waterline, z-level, pattern, mesh;
- rotary: surface, parallel, wrap, rings;
- tool library e tool controllers;
- simulazione;
- molti post-processor (GRBL, LinuxCNC, Fanuc, Heidenhain, Mach3/4, ecc.);
- API Python e scripting.

Cosa non ha:

- AI decision layer;
- RAG/knowledge base;
- wear tracking o tool lifecycle;
- UX hobbista semplice (il roadmap stesso cita “Lack of F&F calculation”,
  “tool selection cumbersome”, terminologia climb/conventional confusa).

È il **benchmark di feature parity** per il nostro 3-assi. Non è il modello di UX
o di AI. Licenza LGPL: si può studiare e integrare con attenzione, ma non copiare
codice nel nostro progetto MIT senza rispettare la licenza.

### 3.2 Fabex / BlenderCAM — strategie e 4-assi indexing

Repo: https://github.com/vilemduha/blendercam  
Licenza: GPL-3.0.

Cosa ha:

- profile, pocket, drill, parallel, cross, block, spiral, medial axis;
- ballnose, bullnose, flat, V-carve, tapered;
- roughing con skin, protect vertical surfaces, stay-low, arc retract;
- adaptive feed relativo al chipload;
- simulazione mesh;
- 4-assi e 5-assi solo **manual indexing**;
- molti post.

Cosa non ha: B-rep, AI, wear. È mesh-based e GPL: ottimo da studiare, non da
incorporare in un prodotto permissivo.

### 3.3 Kiri:Moto — CAM browser, MIT

Repo: https://github.com/GridSpace/grid-apps  
Licenza: MIT.

Cosa ha:

- browser/desktop/Electron;
- 3-assi: rough, pocket, contour, drill, trace, surface, helical;
- indexing 4-assi (`OpIndex`) e lathe;
- tool library, machine profiles, preview, animate, export;
- worker threads per non bloccare la UI.

Cosa non ha: B-rep, adaptive constant-engagement avanzato, AI, wear.
La licenza MIT la rende la più interessante da studiare per UI/architettura browser.

### 3.4 OpenCAMLib — algoritmi 3D

Repo: https://github.com/aewallin/opencamlib  
Licenza: LGPL-2.1.

- drop-cutter, push-cutter/waterline;
- CylCutter, BallCutter, BullCutter, ConeCutter, CompositeCutter;
- binding Python, Node, browser.

Non è un CAM completo: è la libreria di algoritmi. FreeCAD e altri la usano/la
hanno usata per 3D. LGPL: integrazione dinamica possibile, ma va gestita.

### 3.5 CAMotics — simulazione

Repo: https://github.com/CauldronDevelopmentLLC/CAMotics  
Licenza: GPL-2+.

- simulatore 3-assi di G-code;
- preview material removal;
- non genera toolpath.

Utile come riferimento per la timeline e la simulazione, non come CAM.

### 3.6 OpenCAMStudio — CAM Rust 2.5D moderno

Repo: https://github.com/pr0m1th3as/OpenCAMStudio  
Licenza: GPL-3.0.

- DXF/DWG input;
- profile, pocket, drill, face, chamfer, thread milling, V-carve;
- engagement-capped area clearing;
- tool suitability guards (cutting surface vs shank);
- tool library con profili reali;
- heightfield simulation con gouge/rapid-through-stock;
- sei post (GRBL/FluidNC/grblHAL, LinuxCNC, Fanuc/Haas);
- UI Rust `iced` + `wgpu`.

È il progetto concettualmente più vicino al nostro **2.5D hobbista**, ma senza
B-rep, AI, wear, knowledge. GPL.

### 3.7 ivacam — CAM hobby Rust/Tauri

Repo: https://github.com/aalarchiv/ivacam  
Licenza: GPL-3.0.

- DXF/SVG;
- profile, pocket, drill, V-carve, engrave, chamfer, thread, dovetail, T-slot;
- tool library, machine profiles, project save;
- 2D/3D preview e simulazione;
- GRBL/LinuxCNC/HPGL e runtime `.cps` compatibile;
- desktop, Android, WASM.

Buon riferimento per packaging e UX multi-piattaforma. GPL.

### 3.8 PureCutCNC — CAD/CAM browser Apache-2.0

Repo: https://github.com/PureCutCNC/purecutcnc  
Licenza: Apache-2.0.

- sketch + import SVG/DXF/STL/OBJ/STEP;
- STEP tessellato (non B-rep truth);
- 2.5D e 3D surface rough/finish;
- preview e simulazione;
- Apache-2.0, quindi interessante per riuso selettivo.

### 3.9 EasyCAM5000 — browser, 4-assi

Repo: https://github.com/RicardoJCMarques/EasyCAM5000  
Licenza: AGPL-3.0.

- EasyShape5000: SVG/STL, profile/pocket/drill/engrave/V-carve/3D relief;
- rotary continuous radial e indexed 3+1;
- 3D preview;
- toolpath con G2/G3, stay-down, nearest-neighbor, tabs, helical entry;
- AGPL: forte copyleft, attenzione.

### 3.10 RotaryCAM / 3dCamSlicer — 4-assi safety-first

Repo: https://github.com/kaa-serpent/3dCamSlicer  
Licenza: BSD-3.

- STL/OBJ;
- sparse voxel stock/target;
- pose accessibili XYZ+A;
- collisioni swept tool/machine;
- simulazione swept volume;
- G93 solo con profilo certificato;
- profilo Z1 dichiarato incompleto/non verificato.

È un riferimento molto interessante per **sicurezza 4-assi** e per la哲学的
“non esportare se il profilo non è certificato”. Piccolo progetto, ma allineato
al nostro rigore.

### 3.11 Shaft-Machining-Planner — il più vicino all’AI decision layer

Repo: https://github.com/Taxueovo/Shaft-Machining-Planner  
Licenza: MIT.

- input geometrico strutturato per alberi;
- regole + LangGraph;
- RAG su handbook + case base;
- capability libraries per macchine/utensili;
- planner-worker con DAG, ruoli, review;
- evidence ID e citazioni;
- fallback deterministico;
- human-in-the-loop;
- SQLite per stato job;
- export process card Excel.

Non è un CAM di fresatura: è **process planning** per alberi. Ma è il progetto
open source che più assomiglia al nostro modello:

```text
AI propone → regole/verifiche → evidenze → review umana → output
```

MIT, quindi il pattern architetturale è studiabile e riusabile.

### 3.12 Miglioramenti tool library

`knipknap/better-tool-library` (MIT): addon FreeCAD + CLI per gestire librerie
utensili. Utile per il modello dati e l’import/export.

### 3.13 Tool wear ML

Molti repo (1–12 stelle) su dataset NASA/Michigan, LSTM/CNN, classificazione VB.
Sono esperimenti su dataset o sensori, non CAM integrati. La Z1 non ha forza/
vibrazione/corrente mandrino, quindi non sono direttamente utilizzabili.
Il nostro approccio — usage log + modello euristico calibrabile + VB manuale —
è più adatto all’hobbista.

---

## 4. Cosa nessuno ha

Nessun progetto open source maturo combina:

1. B-rep truth (truck/SolidCraft) + mesh con face ID;
2. feature recognition semantica con confidenza;
3. AI decision graph con candidate e explainability;
4. knowledge base citabile con fonti libere;
5. calcolatore deterministico + simulazione nel loop;
6. tool lifecycle con ID fisico, ore, usura, regrind;
7. tool selection wear-aware;
8. 2.5D + 4° asse indexed;
9. UX hobbista veloce e spiegabile.

FreeCAD ha 1, 2 parziale, 8; manca 3–7, 9.
Fabex/Kiri hanno 8 parziale e strategie; mancano 1, 3–7.
Shaft-Planner ha 3, 4, 6 parziale; manca 1, 5, 8.
OpenCAMStudio/ivacam/PureCut hanno 5, 8 parziale; mancano 1, 3, 4, 6–7.

Questa è la nostra nicchia.

---

## 5. Cosa vale la pena studiare o riusare

### Studiare (senza copiare codice copyleft)

- **FreeCAD CAM**: modello Job/Setup/Operation/ToolController, adaptive, rotary,
  post architecture, simulation. LGPL.
- **Fabex**: nomi e comportamento delle strategie, stay-low, arc retract,
  protect vertical surfaces, indexing. GPL.
- **Kiri:Moto**: UI browser, worker slicing, preview/animate, indexing 4-assi. MIT.
- **OpenCAMStudio**: tool suitability guards, heightfield simulation,
  engagement-capped clearing, Rust/Tauri architecture. GPL.
- **RotaryCAM**: safety-first 4-assi, profilo macchina certificato, collisioni
  swept volume. BSD-3.
- **Shaft-Machining-Planner**: planner-worker, LangGraph, RAG con evidence ID,
  fallback deterministico, human-in-the-loop. MIT.
- **better-tool-library**: modello dati tool library. MIT.

### Riusare con attenzione

- **Kiri:Moto (MIT)**: idee/pattern UI e indexing; il codice può essere riusato
  con attribuzione.
- **Shaft-Machining-Planner (MIT)**: pattern di orchestrazione e RAG.
- **PureCutCNC (Apache-2.0)**: possibili componenti browser.
- **OpenCAMLib (LGPL)**: linking dinamico, con obblighi LGPL.
- **FreeCAD (LGPL)**: integrazione come libreria separata, non copia nel core MIT.

### Non copiare

- codice GPL/AGPL in un prodotto MIT/Apache senza cambiare licenza o isolarlo
  in un processo separato con obblighi di distribuzione.
- implementazioni di adaptive/3D senza verificarne la correttezza geometrica.

---

## 6. Implicazioni strategiche

1. **FreeCAD è il benchmark di feature parity**, non il modello di UX/AI.
2. **OpenCAMStudio/ivacam/PureCutCNC** sono benchmark di packaging e UX moderna.
3. **Shaft-Machining-Planner** è il benchmark del decision layer AI/RAG.
4. **RotaryCAM** è il benchmark di sicurezza 4-assi.
5. **Kiri:Moto** è il benchmark di CAM browser/indexing.
6. La nostra differenziazione non è “fare un altro FreeCAD”: è
   **AI + conoscenza + usura + UX hobbista + B-rep truth**.
7. La licenza del nostro stack (MIT/Apache) è un vantaggio: dobbiamo evitare
   contaminazioni GPL/AGPL nel core.

---

## 7. Conclusione

La risposta è:

> **Di CAM open source avanzati ce ne sono. Di CAM open source AI-centric come
> quello che stiamo progettando, no.**

Il progetto più avanzato in assoluto è **FreeCAD CAM** per geometria e operazioni.
Il più vicino al nostro strato AI è **Shaft-Machining-Planner**.
Il più vicino al nostro 2.5D moderno è **OpenCAMStudio**.
Il più vicino al 4-assi safety-first è **RotaryCAM**.
Nessuno li combina.

La strada giusta è:

- studiare FreeCAD per la feature parity B-rep/3-assi/4-assi;
- studiare Shaft-Planner per planner/RAG/evidence/fallback;
- studiare OpenCAMStudio e Kiri per UX/architettura;
- mantenere il nostro kernel SolidCraft/truck e la nostra licenza permissiva;
- non copiare codice copyleft nel core;
- competere sulla **decision intelligence**, non sull’ennesima implementazione
  di pocketing.


---

## 8. Analisi approfondita

Le lezioni dei sette punti operativi sono in:

- [OPEN_SOURCE_CAM_LESSONS.md](OPEN_SOURCE_CAM_LESSONS.md)

Copre in dettaglio:

1. FreeCAD CAM come feature parity B-rep/3-assi/4-assi.
2. Shaft-Machining-Planner come planner/RAG/evidence/fallback.
3. OpenCAMStudio e Kiri:Moto per UX, tool library e architettura.
4. RotaryCAM per la sicurezza 4-assi.
5. Cosa riusare da Kiri/Shaft/PureCut.
6. Perché non copiare GPL/AGPL nel core MIT/Apache.
7. Perché competere sulla decision intelligence e non sull’ennesimo pocketing.
