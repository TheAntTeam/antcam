# Lezioni dai CAM open source — analisi approfondita dei 7 punti

> Documento di studio, non di integrazione codice.
> Obiettivo: capire cosa imparare dai progetti open source, cosa adottare come
> architettura/UX/processo, cosa evitare, e come proteggere la licenza e la
> differenziazione di AntCAM.
>
> Riferimento comparativo: `OPEN_SOURCE_CAM_LANDSCAPE.md`.
> Data: 2026-11-02.

---

## 0. Come leggere questo documento

I sette punti non sono “prendiamo il codice e portiamolo”. Sono livelli diversi:

| Livello | Cosa significa | Rischio |
|---|---|---|
| **Idea / architettura** | studiare un pattern e reimplementarlo | basso, se non si copia codice |
| **Specifica / comportamento** | osservare UI, output, test, documentazione | basso |
| **Codice permissivo** | riusare codice MIT/Apache con attribuzione | medio, richiede review |
| **Codice copyleft** | GPL/AGPL/LGPL | alto, obblighi di distribuzione |
| **Servizio esterno** | usare un programma separato via CLI/processo | medio, dipende dal caso |

La regola di AntCAM:

> **Studiare tanto, copiare poco, reimplementare in modo pulito, tenere il core
> permissivo.**

---

## 1. FreeCAD CAM — feature parity B-rep / 3-assi / 4-assi

### 1.1 Cosa è

FreeCAD CAM è il workbench CAM di FreeCAD:

- B-rep OpenCascade;
- Job → Setup → Operation;
- ToolController e tool library;
- generator di toolpath;
- dressup (lead-in/out, ramp, tabs, path optimization);
- simulazione;
- post-processor;
- operazioni 2.5D, 3D e rotary.

È il **benchmark di feature parity** per il nostro 3-assi, non un modello di UX
o di AI.

### 1.2 Cosa studiare

**Modello concettuale**

```text
Job
├── Setup (orientamento, stock, WCS)
├── ToolController (utensile + feeds/speeds)
├── Operations
│   ├── 2.5D: Profile, Pocket, Face, Drilling, Engraving
│   ├── 3D: Surface, Waterline, ZLevel, DropCutter
│   └── Rotary: RotarySurface, RotaryParallel, RotaryWrap, RotaryRings
├── Dressups
│   ├── LeadIn/LeadOut
│   ├── RampEntry
│   ├── Tabs
│   ├── PathOptimization
│   └── ...
├── Simulation
└── PostProcessor
```

**Separazione delle responsabilità**

- `Path/Op`: l’operazione dichiara cosa vuole fare.
- `Path/Base/Generator`: genera i path (adaptive, surface, waterline, rotary).
- `Path/Post`: traduce il path astratto in G-code.
- `Path/Tool`: tool library, tool controller, feeds/speeds.
- `PathSimulator`: simula il risultato.

Questa separazione è la stessa che stiamo perseguendo:

```text
Operation intent → Generator → Toolpath → Post
```

**Feature parity checklist**

Da usare come checklist, non come codice:

- [ ] profile;
- [ ] pocket;
- [ ] facing/face;
- [ ] drilling/tapping/boring;
- [ ] adaptive;
- [ ] engraving;
- [ ] V-carve;
- [ ] 3D surface;
- [ ] waterline;
- [ ] z-level;
- [ ] rest machining;
- [ ] rotary indexed;
- [ ] rotary wrap;
- [ ] lead-in/out;
- [ ] ramp/helix;
- [ ] tabs;
- [ ] path optimization;
- [ ] tool library;
- [ ] tool controller;
- [ ] simulation;
- [ ] post-processor;
- [ ] job/setup model.

**4-assi**

FreeCAD ha operazioni rotary reali:

- rotary surface;
- rotary parallel;
- rotary wrap;
- rotary rings;
- rotary drop-cutter.

Questo ci dice che il 4-assi **indexed/wrap** è realistico anche in un CAM
open source, ma richiede un modello macchina e un post dedicato.

### 1.3 Cosa non copiare

- Il modello object-oriented di FreeCAD è legato al suo documento e alla sua UI.
- Il roadmap stesso ammette problemi di UX:
  - mancanza di calcolo feed/speed integrato;
  - tool selection macchinosa;
  - terminologia climb/conventional confusa;
  - safe height/clearance poco chiari.
- Non copiare il codice LGPL nel core MIT/Apache.
- Non replicare la complessità della UI: il nostro vantaggio deve essere la
  semplicità.

### 1.4 Cosa adottare in AntCAM

- **Job/Setup/Operation/ToolController** come concetti, non come classi copiate.
- **Generator separati** dalle operazioni e dal post.
- **Feature parity checklist** come test di maturità.
- **Rotary operations** come riferimento per il 4° asse indexed.
- **Post architecture** con IR neutro e post-conditions.
- **Test di regressione** su operazioni e post.

### 1.5 Impatto

FreeCAD ci dice “cosa deve esserci”. Non ci dice “come deve essere l’esperienza”.
La nostra sfida non è raggiungere FreeCAD sul pocketing: è rendere il processo
comprensibile e assistito.

---

## 2. Shaft-Machining-Planner — planner, RAG, evidence, fallback

### 2.1 Cosa è

Un process planner per alberi motore:

- input geometrico strutturato;
- regole di processo;
- LangGraph;
- RAG su handbook + case base;
- capability libraries per macchine e utensili;
- planner-worker con DAG;
- review roles;
- human-in-the-loop;
- fallback deterministico;
- export process card Excel.

Non è un CAM di fresatura. È il progetto open source più vicino al nostro
**decision layer**.

### 2.2 Cosa studiare

**Workflow**

```text
Input validato
→ Planner propone un DAG di task
→ Scheduler valida dipendenze, permessi, budget
→ Worker eseguono in parallelo
→ Ledger dei risultati
→ Review / repair
→ Draft per review umana
→ Export
```

**Ruoli**

- route proposal;
- resource matching;
- machining review;
- quality review;
- heat review;
- workholding analysis;
- alternative-resource analysis.

**Contratti**

- ogni worker ha un contratto di output strutturato;
- evidenze con ID;
- tool log;
- missing information;
- stato degradato esplicito;
- il Planner non può riscrivere contratti completati.

**Fallback**

- se il piano del modello è invalido, si usa un piano deterministico;
- la modalità degradata è visibile in UI;
- i risultati stale vengono invalidati.

**Human-in-the-loop**

- il sistema può fermarsi e chiedere un dato mancante;
- la risposta non “certifica” automaticamente la produzione;
- le modifiche manuali vengono ri-verificate.

**Sicurezza e privacy**

- tool read-only o proposte locali;
- niente tool irreversibili senza idempotenza;
- endpoint locali/loopback;
- dati privati fuori dal repo;
- nessuna esposizione pubblica.

### 2.3 Cosa non copiare

- La geometria specifica degli alberi.
- I ruoli e il numero di worker così come sono: sono tarati su quel dominio.
- L’idea che l’LLM produca valori ingegneristici senza validatore.
- L’uso di un LLM per tutto: le regole deterministiche devono restare.
- L’integrazione con provider remoti senza una policy di data classification.

### 2.4 Cosa adottare in AntCAM

- **Planner-executor a stati**, non agente libero.
- **Decision DAG** con dipendenze e budget.
- **Evidence IDs** e citazioni.
- **Fallback deterministico** sempre disponibile.
- **Review gates** prima di applicare un piano.
- **Pending questions** quando manca un dato critico.
- **Invalidazione** di risultati stale quando cambia progetto, stock, utensile,
  macchina o knowledge.
- **SQLite** per stato job e decision log.
- **Tool read-only** per la fase di proposta.
- **Modalità degradata** visibile.

### 2.5 Impatto

Questo progetto valida la nostra architettura AI:

> AI che propone, regole che verificano, evidenze che spiegano, umano che approva.

È il pattern da replicare, non il codice.

---

## 3. OpenCAMStudio e Kiri:Moto — UX, tool library, architettura

### 3.1 OpenCAMStudio

**Cosa studiare**

- flusso: import → setup → operazioni → preview → simulation → export;
- tool library con profili reali (square, ball, bull, drill, V-bit, chamfer,
  face mill, thread mill);
- **tool suitability guards**: una superficie che non taglia viene rifiutata;
- **engagement-capped area clearing**: adaptive dove certificato, concentrico
  altrimenti;
- heightfield simulation con gouge e rapid-through-stock;
- post IR neutro con sei post;
- UI Rust `iced` + `wgpu`.

**Lezione**

- La sicurezza dell’utensile non è un dettaglio: il tool profile deve essere
  modellato, non solo il tipo.
- La simulazione deve essere profile-aware.
- La UX deve mostrare il perché di un rifiuto.

### 3.2 Kiri:Moto

**Cosa studiare**

- pipeline: arrange → slice → preview → animate → export;
- worker threads per non bloccare la UI;
- machine profiles e tool library in JSON;
- operation model con rough, pocket, contour, drill, trace, surface, helical;
- **OpIndex** per 4-assi indexed;
- lathe;
- preview/animate con toolpath e stock;
- licenza MIT.

**Lezione**

- La UI deve essere un workspace, non una collezione di dialoghi.
- Il progresso e la cancellazione sono parte del prodotto.
- Il 4-assi indexed è un buon primo passo, non il 4-assi continuo.
- La licenza MIT permette di studiare e, con review, riusare pattern.

### 3.3 Cosa non copiare

- Il mesh-only di Kiri/Fabex: noi abbiamo B-rep.
- La UI browser/Electron se vogliamo desktop nativo.
- L’assenza di B-rep/face ID.
- L’assenza di AI/knowledge/wear.

### 3.4 Cosa adottare in AntCAM

- **Workspace unico** con pannelli contestuali.
- **Pipeline visibile**: import → setup → feature → operazioni → preview →
  simulazione → export.
- **Operation model** con parametri espliciti e preview.
- **Machine profile** e tool library strutturati.
- **Worker + progress + cancel**.
- **Preview/animate** del toolpath.
- **Tool profile** non solo tool type.
- **Tool suitability guards**.
- **Test di usabilità** su task reali.

### 3.5 Impatto

FreeCAD ci dà la feature list; OpenCAMStudio/Kiri ci danno la **forma
dell’esperienza**. La nostra UI deve essere più vicina a un workspace moderno
che a un workbench accademico.

---

## 4. RotaryCAM — 4-assi safety-first

### 4.1 Cosa è

Un CAM 4-assi coordinato XYZ+A, piccolo ma molto rigoroso:

- STL/OBJ;
- sparse voxel stock/target;
- pose accessibili;
- collisioni swept tool/machine;
- simulazione swept volume;
- G93 solo con profilo certificato;
- blocchi espliciti.

### 4.2 Cosa studiare

**Hard gates**

- gouge → bloccante;
- collisione → bloccante;
- stock detached → bloccante;
- stale evidence → bloccante;
- retention connectivity sconosciuta → bloccante;
- profilo macchina incompleto → export disabilitato.

**Certificazione profilo**

- editing del profilo → `profile_verified = false`;
- nessun controllo UI può “certificare”;
- G93 solo se il profilo dichiara supporto XYZA e inverse-time;
- G94 ripristinato a fine programma.

**Profilo Z1**

- il profilo community è dichiarato incompleto/non verificato;
- supporta preview e data entry, non export;
- le misure mancanti sono elencate esplicitamente;
- nessuna assunzione su pivot, G54, A, G93, accelerazioni, fixture.

### 4.3 Cosa non copiare

- Il 4-assi coordinato come primo passo: noi partiamo da indexed.
- La complessità G93/inverse-time prima di avere un profilo macchina certificato.
- L’idea che un profilo “community” sia sufficiente per esportare.

### 4.4 Cosa adottare in AntCAM

- **Profilo macchina certificato** prima dell’export.
- **Stato di verifica** esplicito e non bypassabile.
- **Hard gates** su collisioni, gouge, stock detached, stale evidence.
- **Invalidazione** quando cambia una misura.
- **4-assi indexed first**, con rotazioni indicate.
- **Continuous 4-axis** solo dopo misure e certificazione.
- **Dry-run** e simulazione indipendente raccomandati.

### 4.5 Impatto

RotaryCAM è la prova che il rigore 4-assi è possibile anche in un progetto
piccolo. Il nostro 4° asse deve ereditare questa cultura: meglio non esportare
che esportare un profilo non verificato.

---

## 5. Riusare Kiri / Shaft / PureCut dove la licenza lo consente

### 5.1 Cosa significa “riusare”

Tre livelli:

1. **Idea/pattern** → reimplementazione indipendente. Sempre possibile.
2. **Codice permissivo** → MIT/Apache/BSD, con attribuzione e NOTICE.
3. **Codice copyleft** → GPL/AGPL/LGPL, con obblighi di distribuzione.

### 5.2 Candidati

| Progetto | Licenza | Cosa si può valutare | Obblighi |
|---|---|---|---|
| Kiri:Moto | MIT | pattern UI, machine profile, operation model, indexing | attribuzione |
| Shaft-Machining-Planner | MIT | pattern planner/RAG/evidence/fallback | attribuzione |
| PureCutCNC | Apache-2.0 | componenti browser, pattern CAD/CAM | NOTICE, patent grant |
| RotaryCAM | BSD-3 | pattern safety 4-assi | attribuzione |
| OpenCAMLib | LGPL-2.1 | linking dinamico per algoritmi 3D | obblighi LGPL |
| FreeCAD | LGPL-2.1 | integrazione come libreria/processo separato | obblighi LGPL |
| Fabex/OpenCAMStudio/ivacam | GPL-3.0 | solo studio/idea | copyleft |
| CAMotics | GPL-2+ | solo studio/idea | copyleft |
| EasyCAM5000 | AGPL-3.0 | solo studio/idea | copyleft forte, network |

### 5.3 Regole pratiche

- **MIT/Apache/BSD**: si può riusare codice, con attribuzione e review.
- **LGPL**: linking dinamico possibile, modifiche alla libreria condivise;
  evitare copia statica nel core.
- **GPL/AGPL**: non copiare nel core MIT/Apache. Se serve, isolare in processo
  separato e valutare con legale; AGPL ha implicazioni anche per uso in rete.
- **Idee e algoritmi**: le idee non sono protette dal copyright, ma
  l’espressione sì. Riscrivere da specifica/paper, non tradurre codice.
- **Test e comportamento**: si può studiare il comportamento e scrivere test
  propri; non copiare test copyleft.
- **Attribuzione**: mantenere NOTICE, autori, licenze, modifiche.

### 5.4 Cosa adottare in AntCAM

- Un **reuse register** con:
  - progetto;
  - licenza;
  - componente;
  - modalità (idea/codice/servizio);
  - obblighi;
  - decisione.
- Un **clean-room process** per le idee GPL:
  - una persona studia il comportamento;
  - un’altra implementa da specifica;
  - nessun codice copiato.
- **SBOM** e license scan in CI.
- **Nessun codice GPL/AGPL** nel core permissivo.

### 5.5 Impatto

Il riuso intelligente accelera, ma un errore di licenza può obbligarci a
ripubblicare tutto o a riscrivere. La licenza permissiva è un asset: va protetta.

---

## 6. Non copiare GPL/AGPL nel core MIT/Apache

### 6.1 Perché è pericoloso

- GPL/AGPL sono **copyleft**: un’opera derivata deve essere distribuita con la
  stessa licenza.
- AGPL estende gli obblighi all’uso in rete.
- LGPL permette linking con codice non-LGPL, ma con condizioni.
- Copiare codice, tradurlo, adattarlo o incollarlo in un file MIT è una
  violazione, anche se “cambiamo i nomi”.

### 6.2 Cosa non è copiare

- Studiare un comportamento e riscriverlo da zero da specifica.
- Usare un’idea algoritmica pubblica.
- Usare un formato/interfaccia pubblica.
- Chiamare un programma separato via CLI (con cautela legale).

### 6.3 Policy AntCAM

1. Core = MIT/Apache.
2. Nessun file GPL/AGPL nel core.
3. Ogni dipendenza scansionata e approvata.
4. Ogni contributo esterno ha DCO/CLA e license header.
5. Clean-room per idee GPL.
6. Componenti copyleft solo in processo/servizio separato, con review legale.
7. SBOM e NOTICE aggiornati.
8. Nessuna copia di test/codice da FreeCAD/Fabex/OpenCAMStudio/ivacam/EasyCAM.
9. Documentare la provenienza di ogni algoritmo “ispirato”.
10. Se un algoritmo è brevettato, verificare prima.

### 6.4 Impatto

La licenza non è burocrazia: è ciò che permette ad AntCAM di essere adottato,
incorporato e distribuito senza contaminazioni.

---

## 7. Competere sulla decision intelligence, non sull’ennesimo pocketing

### 7.1 Il problema

FreeCAD ha già:

- pocketing;
- adaptive;
- 3D surface;
- waterline;
- rotary;
- tool library;
- simulazione;
- post.

Rifare quelle feature non è differenziazione. È **table stakes**.

### 7.2 La differenziazione

AntCAM deve competere su:

1. **Intent-first**: l’utente dice l’obiettivo, non compila 40 parametri.
2. **Feature graph semantico** con confidenza e provenienza.
3. **Candidate generation** con alternative spiegate.
4. **Knowledge base citabile** e fonti libere.
5. **Calcolatore deterministico** come tool dell’AI.
6. **Wear-aware tool selection** e tool lifecycle.
7. **Simulation-in-the-loop**.
8. **Explainability**: “perché questo utensile?”, “perché questo ordine?”.
9. **UX hobbista**: tempo-to-first-toolpath, meno click, errori comprensibili.
10. **Decision log riproducibile**.
11. **Apprendimento dagli outcome** (tempo, usura, finitura, failure).

### 7.3 Cosa non fare

- Non aggiungere un chatbot che genera G-code.
- Non inseguire ogni strategia di FreeCAD prima di avere il 2.5D solido.
- Non ottimizzare solo il tempo ciclo: usura e costo utensile contano.
- Non nascondere i trade-off.
- Non usare l’AI per decisioni non verificabili.

### 7.4 Metriche di vittoria

- tempo al primo toolpath valido;
- numero di click;
- AI acceptance rate;
- override rate con motivo;
- tempo ciclo vs baseline;
- cambi utensile;
- usura per job;
- zero piani non sicuri;
- latenza UI;
- qualità delle citazioni.

### 7.5 Roadmap conseguente

1. Migrazione SolidCraft e rimozione OCP.
2. 2.5D feature → toolpath → simulazione → post.
3. Knowledge/calculator/tooling integrati.
4. AI decision layer con evidence e fallback.
5. 4° asse indexed.
6. Apprendimento dagli outcome.

### 7.6 Impatto

La feature parity è necessaria per essere credibili.
La decision intelligence è ciò che ci rende interessanti.

---

## 8. Sintesi: cosa entra in AntCAM

| Punto | Cosa entra | Cosa non entra |
|---|---|---|
| FreeCAD | feature checklist, Job/Setup/Operation, generator/post separation, rotary reference | codice LGPL, UI complessa |
| Shaft-Planner | planner-worker, evidence, fallback, human-in-the-loop, stale invalidation | dominio alberi, LLM senza validatore |
| OpenCAMStudio | tool profile, suitability guards, heightfield sim, UX flow | mesh-only, GPL code |
| Kiri:Moto | workspace flow, worker slicing, machine/tool JSON, indexing | mesh-only, browser-only |
| RotaryCAM | hard gates, profile certification, 4-assi safety | continuous 4-axis prematuro |
| Riuso | MIT/Apache/BSD con attribuzione | GPL/AGPL nel core |
| Decision intelligence | intent, candidate, explainability, wear, knowledge | “ennesimo pocketing” |

---

## 9. Decisioni operative

1. **Feature parity** con FreeCAD è un requisito, non un differenziatore.
2. **AI/RAG/evidence** è il differenziatore.
3. **Tool lifecycle + wear** è un vantaggio unico.
4. **B-rep truth** è la base tecnica.
5. **UX hobbista** è il moltiplicatore.
6. **Licenza permissiva** è un asset da difendere.
7. **4° asse indexed** è il passo giusto, non il continuous.
8. **Nessun codice copyleft nel core.**

---

## 10. Conclusione

I sette punti convergono in una sola tesi:

> AntCAM non deve vincere perché ha più operazioni di FreeCAD.
> Deve vincere perché **decide meglio, spiega meglio e traccia meglio** ciò che
> fa, sopra una base geometrica e licenza sane.

FreeCAD ci mostra la strada della geometria.
Shaft-Planner ci mostra la strada della decisione assistita.
OpenCAMStudio e Kiri ci mostrano la strada dell’esperienza.
RotaryCAM ci mostra la strada della sicurezza 4-assi.
La licenza ci dice cosa possiamo permetterci di copiare: quasi nulla di GPL.

La nostra identità:

```text
B-rep truth
+ knowledge citabile
+ calcolatore deterministico
+ tool lifecycle e usura
+ AI che propone e spiega
+ simulazione che verifica
+ UX hobbista
+ licenza permissiva
```

Questa è la nicchia. È reale, è difendibile, e nessuno la occupa oggi.


---

## 11. Principi del nostro toolpath engine

Per la parte algoritmica, la specifica di intenti è in:

- [TOOLPATH_ENGINE_PRINCIPLES.md](TOOLPATH_ENGINE_PRINCIPLES.md)

Copre:

- perché rifiutiamo il pocketing “offset e basta”;
- tool capability model;
- entry/exit decision matrix;
- area clearing da primi principi;
- finishing;
- path optimization;
- simulation-in-the-loop;
- clean-room;
- patent risk;
- piano di ricerca.
