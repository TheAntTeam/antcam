# AntCAM — check rispetto allo stato dell’arte

> Data: 2026-11-02.
> Domanda: quello che abbiamo costruito è in linea con lo stato dell’arte?
> Risposta breve: **l’architettura sì, l’implementazione è ancora un prototipo
> avanzato, non stato dell’arte.**

---

## 1. Verdetto

AntCAM è **avanti rispetto al CAM open source hobbista** su alcune scelte
architetturali:

- B-rep unico con kernel moderno (SolidCraft/truck);
- mesh con face ID;
- tool capability-aware entry/exit;
- tool lifecycle con ID fisico, usura e sostituzione;
- knowledge base citabile;
- calcolatore deterministico;
- clean-room e licenza permissiva.

Ma **non è ancora allo stato dell’arte** su:

- adaptive/constant engagement reale;
- rest machining stock-aware;
- dinamica (chatter, deflessione, stabilità);
- feature recognition;
- AI decision layer implementato;
- simulazione stock nel loop;
- post/G-code;
- 4° asse;
- UI/UX.

La frase corretta è:

> **Architettura state-of-the-art-oriented, implementazione state-of-practice
> iniziale.**

---

## 2. Cosa significa “stato dell’arte”

Tre livelli:

| Livello | Esempio |
|---|---|
| **Hobby open source** | FreeCAD CAM, Fabex, Kiri:Moto, OpenCAMStudio |
| **State of practice** | CAM commerciali 3-assi: adaptive, rest, tool library, simulation, post |
| **State of the art** | CAM industriali/ricerca: 5-assi, dinamica, sensor wear, digital twin, AI process planning |

AntCAM oggi è un ibrido:

- alcune scelte sono **oltre** l’hobby open source;
- alcune feature sono **state of practice**;
- quasi nessuna è **state of the art**.

---

## 3. Scorecard qualitativa

| Area | Stato AntCAM | Riferimento | Gap |
|---|---|---|---|
| Import STEP / B-rep | buono | SolidCraft/FreeCAD | maturità kernel |
| Mesh / face ID | buono | standard CAM | — |
| Feature recognition | assente | FreeCAD parziale, ricerca ML | alto |
| Tool capability / entry | **avanzato per hobby** | pochi CAM lo fanno bene | — |
| Area clearing | base offset | FreeCAD adaptive | alto |
| Trochoidal | primitiva | CAM commerciali | medio |
| Rest machining | geometrico 2.5D | CAM commerciali stock-aware | alto |
| Finishing | contour base | CAM commerciali 3D | alto |
| Ordering | 2-opt | TSP/CP-SAT commerciali | medio |
| Engagement | metrica areale | simulazione stock/forze | alto |
| Feed/speed | formule classiche | calculator commerciali | medio |
| Wear / tool lifecycle | **buono per hobby** | tool management industriale | medio |
| Knowledge / RAG | MVP FTS5 | hybrid RAG + graph | alto |
| AI decision layer | progettato, non implementato | Shaft-Planner/research | alto |
| Simulation | non integrata nel loop | CAMotics/commerciali | alto |
| Post / G-code | non ancora | FreeCAD/commerciali | alto |
| 4° asse | non ancora | FreeCAD/RotaryCAM | alto |
| UI/UX | non ancora | Kiri/OpenCAMStudio | alto |
| Clean-room / licenze | **buono** | best practice | — |
| Testing | 57 test, no golden CAM | corpus/golden job | medio |

---

## 4. Cosa è davvero avanti

### 4.1 Tool capability-aware entry/exit

Molti CAM hobbisti trattano il pocketing come offset + plunge.
Noi abbiamo:

- center-cutting;
- plunge/ramp/helix/predrill/lateral;
- flute length, stickout, wear;
- V-bit solo rampa;
- drill solo plunge;
- helix solo con spazio;
- hard gate su usura e profondità.

Questo è **oltre** la maggior parte dei CAM open source hobbisti.

### 4.2 Tool lifecycle con ID fisico

Il registro:

- modello vs esemplare fisico;
- ID/QR;
- ore, lunghezza, volume, materiale, operazione;
- usura, VB, regrind, sostituzione;
- wear-aware tool selection.

È un approccio da **tool management industriale semplificato**, raro nei CAM
hobbisti.

### 4.3 Knowledge base + calcolatore

- fonti citabili;
- access filter free/open;
- carte di conoscenza;
- calcolatore deterministico con warning;
- formula Kienzle/Taylor/scallop/potenza.

L’architettura è corretta: l’AI non deve inventare numeri.

### 4.4 Clean-room e licenza

- niente codice GPL/AGPL nel core;
- solo librerie permissive;
- documentazione della provenienza;
- niente dipendenza da Makera.

È una base legale solida, spesso ignorata nei progetti hobbisti.

---

## 5. Cosa è state-of-practice, non state-of-the-art

### 5.1 Area clearing

Abbiamo:

- offset tool-aware;
- isole;
- stepover;
- 2-opt ordering;
- entry decision.

Manca:

- adaptive/constant engagement vero;
- engagement calcolato dallo stock residuo;
- rest machining stock-aware;
- trochoidal per tasche, non solo slot;
- feed modulation;
- collision-aware links.

FreeCAD CAM ha già adaptive e 3D surface. Noi siamo sotto.

### 5.2 Rest machining

Il nostro rest è geometrico 2.5D:

```text
regione − buffer(loop precedenti)
```

È utile, ma non è stock-aware. Un CAM state-of-the-art usa:

- heightfield/voxel;
- engagement reale;
- rest in 3D;
- collisioni.

### 5.3 Finishing

Abbiamo un contour finishing 2.5D con scallop metadata.
Mancano:

- parallel finishing;
- waterline;
- pencil;
- 3D scallop;
- spring pass;
- surface quality model.

### 5.4 Ordering

2-opt è un buon fallback, non l’ottimo.
State-of-the-art:

- TSP/VRP;
- CP-SAT;
- link graph collision-aware;
- cost model con accelerazioni, cambi utensile, usura.

### 5.5 Engagement

La nostra metrica è **areale**, non radiale:

```text
area(disco utensile ∩ regione) / area(disco)
```

È utile per screening, ma non è:

- angolo di engagement;
- spessore truciolo;
- forza;
- stabilità;
- stock removal reale.

---

## 6. Cosa è ancora assente

### 6.1 Feature recognition

Non c’è ancora:

- fori/tasche/slot/isole riconosciuti automaticamente;
- confidenza;
- provenienza;
- accessibilità;
- feature graph.

Senza questo, l’AI non ha un linguaggio per decidere.

### 6.2 AI decision layer

È progettato, non implementato.
Mancano:

- intent parser;
- candidate generation;
- optimizer;
- explainability;
- decision log;
- guardrail;
- learning loop.

Il pattern è corretto (Shaft-Planner), ma il codice non c’è.

### 6.3 Simulazione stock

Non c’è ancora:

- heightfield 2.5D;
- SDF/voxel 3D;
- swept volume;
- collisioni;
- candidate evaluation.

Senza simulazione, l’engagement è una stima geometrica.

### 6.4 Post / G-code / 4° asse / UI

Non ancora.

---

## 7. Confronto con i riferimenti

### FreeCAD CAM

- **Geometria/B-rep**: FreeCAD è più maturo.
- **Operazioni**: FreeCAD ha adaptive, 3D surface, waterline, rotary.
- **Tool library**: FreeCAD ha una libreria completa.
- **Simulazione/post**: FreeCAD ha più copertura.
- **Tool-aware entry**: noi siamo più espliciti.
- **Wear/lifecycle**: noi siamo più avanti.
- **Knowledge/AI**: noi abbiamo l’architettura, FreeCAD no.

### Fabex/Kiri/OpenCAMStudio

- **UX/workspace**: loro sono più avanti.
- **4-assi/indexing**: Kiri/Fabex più avanti.
- **B-rep/face ID**: noi siamo più avanti.
- **Tool-aware entry**: noi siamo più avanti.
- **AI/knowledge/wear**: noi siamo più avanti come concept.

### CAM commerciali

- adaptive, rest, collisioni, 5-assi, post, tool management: siamo indietro.
- AI/knowledge/wear integrato: anche i commerciali sono agli inizi; qui possiamo
  differenziarci.

---

## 8. Cosa serve per essere state-of-the-art

### 8.1 Toolpath

- adaptive/constant engagement con stock;
- trochoidal per tasche;
- rest stock-aware;
- finishing 3D;
- feed modulation;
- collision-aware link graph;
- TSP/CP-SAT.

### 8.2 Dinamica

- forze di taglio;
- deflessione;
- stabilità/chatter;
- limiti di accelerazione;
- runout.

### 8.3 Verifica

- heightfield 2.5D;
- SDF/voxel 3D;
- collisioni complete;
- post validation;
- golden job.

### 8.4 AI

- feature recognition;
- intent;
- candidate generation;
- optimization;
- explainability;
- decision log;
- learning.

### 8.5 Prodotto

- UI workspace;
- 4° asse indexed;
- packaging;
- onboarding;
- benchmark.

---

## 9. Priorità corrette

1. **Feature recognition + feature graph** — senza, l’AI non decide.
2. **Simulazione heightfield** — senza, l’engagement resta una stima.
3. **Adaptive/constant engagement** — il salto di qualità sul roughing.
4. **Rest stock-aware + finishing** — completano il 2.5D.
5. **AI decision layer** — sopra feature + simulazione + calcolatore.
6. **Post/G-code + collisioni** — per chiudere il ciclo.
7. **4° asse + UI** — dopo la stabilità 3-assi.

---

## 10. Conclusione

Quello che abbiamo fatto è **in linea con la direzione** dello stato dell’arte:

- B-rep unico;
- tool-aware;
- wear-aware;
- knowledge + calculator;
- clean-room;
- architettura per AI e verifica.

Ma non è ancora **allo stato dell’arte**:

- manca adaptive vero;
- manca stock simulation;
- manca feature recognition;
- manca AI implementata;
- mancano post, 4° asse, UI;
- l’engagement è ancora una metrica geometrica.

La posizione corretta è:

> **Siamo un prototipo avanzato con un’architettura giusta.**
> La differenza rispetto ai CAM esistenti non è ancora “più feature”.
> È “decisioni tool-aware e verificabili”.
> Per diventare state-of-the-art dobbiamo chiudere feature recognition,
> simulazione stock e adaptive/constant engagement.

Il prossimo passo più utile non è aggiungere AI:
è **feature recognition + heightfield simulation + adaptive clearing**.
Solo dopo l’AI ha qualcosa di solido su cui decidere.
