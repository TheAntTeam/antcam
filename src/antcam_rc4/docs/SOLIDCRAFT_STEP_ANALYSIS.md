# SolidCraft — analisi dell'import STEP

> Repository: https://github.com/tangency-labs/solidcraft
> Licenza: Apache-2.0
> Stack: Rust, truck (kernel B-rep), egui, WASM
> Commit analizzato: `3be4727ca692b75657f3ed814d16fdd14592c619` (2026-10-25)
> Scopo: capire come SolidCraft importa un STEP e cosa vale la pena adottare in AntCAM RC4.

---

## 1. Sintesi

SolidCraft **non usa OpenCascade**. Ha un reader STEP proprio (`crates/kernel/src/step_in`) scritto
sulle specifiche ISO 10303-21 / 10303-42, e un kernel B-rep proprio basato su `truck`. L'import non
produce subito una mesh: produce un **B-rep** con topologia (shell, facce, loop, edge, vertici),
geometria esatta (piani, cilindri, coni, sfere, tori, B-spline/NURBS, rivoluzioni, estrusioni),
unità convertite in mm e un **albero di prodotto/assembly**. La mesh è solo la rappresentazione
di display, calcolata dopo e condivisa tra istanze ripetute.

Il punto centrale non è “tesselare un STEP”, ma **ricostruire un documento CAD importato**:

```text
file.step
  -> parser Part 21
  -> Exchange (entità)
  -> indici: units, representations, product definitions, assembly occurrences
  -> walk del product tree
  -> piano dei solidi + deduplica delle parti ripetute
  -> conversione B-rep (per solidi, in batch, anche in parallelo)
  -> Body + display mesh + provenienza facce
  -> Import feature + componenti/occorrenze nel documento
```

---

## 2. File chiave

| Area | File |
|---|---|
| Documentazione import STEP | `docs/step-import.md` |
| Comandi open/insert/drop | `crates/engine/src/cmd/file.rs` |
| Import come componente/assembly | `crates/engine/src/cmd/file_import.rs` |
| Parser ISO 10303-21 | `crates/kernel/src/step_in/p21.rs` |
| Orchestrazione, unità, product tree, batching | `crates/kernel/src/step_in/mod.rs` |
| Geometria STEP -> curve/superfici | `crates/kernel/src/step_in/geom.rs` |
| Topologia -> solidi B-rep | `crates/kernel/src/step_in/brep.rs` |
| Split di facce su superfici periodiche | `crates/kernel/src/step_in/split.rs` |
| Conversione parallela | `crates/kernel/src/step_in/parallel.rs` |
| Test import/assembly/opzioni | `crates/engine/src/tests/step_import_options.rs` |
| Test file grandi/cancel | `crates/engine/src/tests/large_step_import.rs` |
| Corpus conformance | `tests/step-conformance/` (CC0) |

Nota importante: nel repo è presente anche `vendor/truck-stepio`, ma il percorso di **import** non
lo usa. `truck-stepio` compare nell'export (`crates/kernel/src/step.rs`). L'import è codice proprio.

---

## 3. Pipeline dettagliata

### 3.1 Ingresso: open, insert, drag & drop

In `crates/engine/src/cmd/file.rs`:

- `doc.open` apre un STEP come nuovo design.
- `file.insert_step` inserisce il file nel design corrente.
- Il drag & drop inserisce se il design ha già feature, altrimenti apre.
- Prima della lettura c'è un limite di byte: `solidcraft_io::MAX_STEP_BYTES`.
- Le opzioni sono `up` (`z`/`y`) e `names` (`auto`/`solid`/`product`/`instance`).
- Il file viene letto come bytes; il testo STEP viene conservato nel design.

In `crates/engine/src/cmd/file_import.rs`:

- ogni import diventa un **componente** col nome del file (`bracket.step` -> `bracket`);
- l'Import feature appartiene a quel componente;
- un assembly STEP conserva la struttura: prodotti -> sottocomponenti, con occorrenze;
- una parte piazzata più volte diventa **un componente con più occorrenze**: il corpo viene
  costruito una volta, le copie sono solo placement (`skip`);
- i contenuti importati sono tenuti insieme da **rigid joints**, così l'import si muove come un
  blocco; `component.unlock` li libera;
- il tutto è un singolo passo di undo.

### 3.2 Parsing Part 21

`crates/kernel/src/step_in/p21.rs`：

- Lexer/parser scritto a mano per `ISO-10303-21`.
- Supporta entità semplici e complesse: `#1=NAME(...)`, `#2=(A(...) B(...))`.
- Tipi di parametro: int, real, string, enum, ref, list, typed, binary, null, derived.
- Legge header (`FILE_SCHEMA`, `FILE_NAME`, `FILE_DESCRIPTION`) e sezioni `DATA`.
- Salta `ANCHOR`/`REFERENCE`/`SIGNATURE`.
- Gestisce ID duplicati: tiene la prima definizione e li riporta come warning.
- **Input ostile**: limiti espliciti
  - `MAX_BYTES = 512 MiB`
  - `MAX_ENTITIES = 20_000_000`
  - `MAX_DEPTH = 64`
  - massimo 64 record in un'entità complessa.
- Progress/cancel: ogni 4096 entità controlla il watch e può interrompere.
- Ogni errore è un messaggio, non un panic.

### 3.3 Indice del file

`Reader::index()` in `step_in/mod.rs` costruisce:

- `units`: rappresentazione -> unità (mm, rad);
- `reps`: representation -> item + context;
- `rep_links`: relazioni tra rappresentazioni;
- `pd_reps`: product definition -> shape representations;
- `children`: product definition -> NAUO (next assembly usage occurrence);
- `placements`: NAUO -> relationship di placement;
- `colors` / `opacity`: stili e trasparenze;
- `once`: item che devono essere convertiti una sola volta;
- `uses`: quante volte un item è piazzato;
- `unreadable`: item non leggibili, con motivo;
- `oriented`: parti già lette/orientate, riusate dalle istanze successive.

### 3.4 Unità e tolleranze

Sempre in `step_in/mod.rs`:

- `unit_factor()` gestisce `SI_UNIT` con prefissi (exa…atto) e `CONVERSION_BASED_UNIT` (es. inch);
- lunghezze -> millimetri, angoli -> radianti;
- `DEFAULT_UNITS = { len: 1.0, ang: 1.0, tol: 0.01, snap: 0.01 }`;
- `MAX_TOL = 1.0 mm`: una tolleranza dichiarata dal file non può diventare arbitrariamente grande;
- `snap_limit(tol, extent) = max(tol, min(extent * 1e-3, 1.0))`:
  - alcuni exporter scrivono vertici leggermente fuori dalla curva;
  - il vertice viene spostato sull'estremo della curva se è entro questo limite;
  - oltre, la faccia viene lasciata fuori con warning.
- La tolleranza del file viene propagata al `Body` (`boundary_tol`), così il mesher di display
  giudica i bordi con l'incertezza dichiarata dal file, non con una frazione arbitraria del pezzo.

### 3.5 Product tree e assembly

`StepReading::with_workers()`:

- trova i `PRODUCT_DEFINITION` che non sono figli di nessuno -> root products;
- `Reader::node()` costruisce `StepNode { name, transform, bodies, children }`;
- `StepNode.transform` è una matrice 4×4 column-major in mm;
- limiti: `MAX_ASSEMBLY_DEPTH = 32`, `MAX_COMPONENTS = 5_000`, `MAX_VISITS = 100_000`;
- i solidi fuori da una struttura di prodotto vengono raccolti in un nodo sintetico `Import`.

`file_import.rs` trasforma poi l'albero in componenti/occorrenze:

- una parte ripetuta viene riconosciuta con `node_key()` (nome, source item dei corpi, figli e
  placement arrotondati);
- la prima occorrenza costruisce la parte; le successive non ricostruiscono i corpi;
- placement non rigidi (scala, mirror) restano “in place” invece di diventare occorrenze;
- il limite evita alberi esplosivi.

### 3.6 Piano e conversione in batch

`Reader` non converte tutto subito:

- durante il walk raccoglie `Planned { item, units, batch }`;
- `convert_next()` converte un **window** di solidi per volta (`MAX_WINDOW = 64`);
- i solidi nuovi vengono distribuiti ai worker (`available_parallelism().min(8)`);
- un item piazzato più volte viene letto/orientato una volta e riusato;
- `StepReading::step()` permette a un chiamante single-thread (web) di convertire un solido per
  volta e continuare a disegnare;
- `progress()` espone `(converted, total)` e `watch` permette cancel.

### 3.7 B-rep: da STEP a solido

`crates/kernel/src/step_in/brep.rs`:

- supporta `MANIFOLD_SOLID_BREP`, `FACED_BREP`, `BREP_WITH_VOIDS`,
  `SHELL_BASED_SURFACE_MODEL`;
- shell: `CLOSED_SHELL`, `OPEN_SHELL`, `ORIENTED_CLOSED_SHELL`, `ORIENTED_OPEN_SHELL`;
- facce: `ADVANCED_FACE`, `FACE_SURFACE`, `FACE`, `ORIENTED_FACE`;
- loop: `EDGE_LOOP`, `POLY_LOOP`, `VERTEX_LOOP`;
- edge: `EDGE_CURVE`, `ORIENTED_EDGE`;
- vertex: `VERTEX_POINT`.

Filosofia **partial success**:

- una faccia che non si riesce a costruire viene **lasciata fuori** e riportata;
- il resto del corpo viene importato;
- se manca una faccia il corpo diventa **open body**, non un errore totale;
- se una shell non è chiusa/connected/manifold, `closed = false`;
- i void di `BREP_WITH_VOIDS` vengono orientati in base al volume, non solo al flag
  `ORIENTED_CLOSED_SHELL`;
- una sfera scritta come una sola faccia con seam da polo a polo viene ricostruita come 6 patch
  (`whole_sphere`);
- le facce su superfici periodiche che il mesher non saprebbe gestire vengono divise
  (`split_bands` in `split.rs`);
- ogni faccia kernel mantiene `face_origin` -> entità STEP originale: provenienza per selezione,
  colori e feature successive.

Limiti:

- `MAX_FACES = 500_000` per body;
- `MAX_LOOP = 100_000` edge per loop;
- `MAX_BOUNDS = 10_000` loop per faccia;
- ogni chiamata al kernel passa da `guard()`: un panic non abbatte l'applicazione.

### 3.8 Geometria: curve e superfici

`crates/kernel/src/step_in/geom.rs`:

**Curve**

- `LINE`
- `CIRCLE`
- `ELLIPSE`
- `HYPERBOLA`
- `PARABOLA`
- `B_SPLINE_CURVE_WITH_KNOTS`
- `BEZIER_CURVE`
- `UNIFORM_CURVE`
- `QUASI_UNIFORM_CURVE`
- `RATIONAL_B_SPLINE_CURVE`
- `POLYLINE`
- `TRIMMED_CURVE`
- `SURFACE_CURVE`, `SEAM_CURVE`, `INTERSECTION_CURVE`, `BOUNDED_SURFACE_CURVE`

**Superfici**

- `PLANE`
- `CYLINDRICAL_SURFACE`
- `CONICAL_SURFACE`
- `SPHERICAL_SURFACE`
- `TOROIDAL_SURFACE`
- `B_SPLINE_SURFACE_WITH_KNOTS`
- `BEZIER_SURFACE`
- `UNIFORM_SURFACE`
- `QUASI_UNIFORM_SURFACE`
- `RATIONAL_B_SPLINE_SURFACE`
- `SURFACE_OF_REVOLUTION`
- `SURFACE_OF_LINEAR_EXTRUSION`
- offset analitici di piano/cilindro/cono/sfera/toro regolare.

Dettagli importanti:

- le lunghezze vengono scalate in mm durante la lettura (`length()`);
- i gradi e i nodi B-spline vengono normalizzati/clampati;
- le curve vengono tagliate ai vertici (`edge_pieces`), così ogni edge kernel va esattamente dal
  vertice iniziale a quello finale;
- per superfici periodiche il seam viene scelto in base alle facce e agli edge di seam;
- offset free-form e pcurve-only non sono ancora letti: diventano warning.

### 3.9 Meshing e display

L'import produce B-rep, non una mesh definitiva. Il display mesh viene costruito dopo:

- `Body::display_mesh(tol)` / `reference_display_mesh_angular(...)`;
- `unmeshed_faces()` conta le facce che il mesher non è riuscito a generare;
- eventuali facce mancanti diventano warning: il corpo può restare visibile ma con buchi;
- una parte piazzata più volte condivide la **stessa display mesh**: la seconda istanza è solo
  una trasformazione, non un secondo mesh;
- la mesh è approssimata e read-only; il B-rep resta la verità per modeling/export.

### 3.10 Persistenza, cache e provenienza

- Il testo STEP viene conservato nel design (come `Arc<str>`), così il progetto riapre senza il file
  originale; le modifiche successive costruiscono sul B-rep importato.
- Gli undo state condividono lo stesso `Arc`, non copie del testo (test `large_step_import.rs`).
- Cache di import recenti keyed by hash+len del testo (`step_import_shared`, `RECENT`), con
  weak reference e limite di 4 elementi.
- L'import conserva:
  - nomi dei solidi/prodotti/occorrenze;
  - colori di corpo e faccia, opacità;
  - `face_origin` (entità STEP originale per ogni faccia kernel);
  - `source_item` del corpo;
  - schema, sistema di origine, preprocessor, descrizione.
- Le facce rimosse non mantengono un colore “orfano”.

### 3.11 UI/UX

- Apertura da menu, CLI, MCP, drag & drop.
- Dopo l'apertura, se il file sembra Y-up, viene offerto “Stand it up” (mai automatico).
- Nomi: auto / solid / product / instance.
- L'albero del browser mostra componenti/assembly, non solo una lista di mesh.
- Il file importato è una feature nella timeline, non una nuvola di triangoli scollegata.
- Progress e cancel per file grandi.

### 3.12 Test e robustezza

- `tests/step-conformance/`: parti con forma esatta (cylinder, cone, torus, dome, plate_100_holes,
  tiny_pin, far_cylinder, NURBS, unità inch, ecc.), corpus CC0 generato da formule.
- `tests/step-regressions/`: casi di regressione reali.
- Test su:
  - assembly, occorrenze ripetute, nomi, colori;
  - `up`/`names`, unità, Y-up;
  - file grandi, condivisione del testo, cancel;
  - facce mancanti, shell aperte, void;
  - determinismo delle mesh condivise.
- Guard su ogni chiamata kernel, limiti su dimensioni/conteggi/profondità.
- Fuzz/hostile input sul parser (`p21` test “hostile text is an error”).

---

## 4. Perché è fatto così

### 4.1 B-rep-first, non mesh-first

Un CAM non lavora su triangoli: lavora su facce, spigoli, fori, piani, cilindri, tolleranze. Se
importi solo mesh:

- perdi la distinzione tra faccia piana e curva;
- non puoi selezionare un foro come feature;
- non puoi rigenerare il modello o applicare feature successive;
- non hai provenienza per colori/quote;
- la mesh dipende dalla tolleranza scelta e non è la verità geometrica.

SolidCraft importa il B-rep e genera la mesh solo per il display. Questo è il punto più importante
da copiare concettualmente, anche se con OCP invece di truck.

### 4.2 Import = documento, non “carica triangoli”

Un STEP può contenere:

- più prodotti;
- assembly annidati;
- la stessa parte piazzata N volte;
- nomi, colori, unità, sistemi di origine;
- solidi, shell aperte, superfici.

Se l'import restituisce solo una lista di mesh, l'informazione è già persa. SolidCraft modella
tutto questo e lo conserva nel documento.

### 4.3 Partial success e warning

Un file reale spesso ha una faccia problematica, una shell aperta, un'entità non supportata.
L'approccio “tutto o niente” è inutilizzabile. SolidCraft:

- importa ciò che può;
- lascia fuori ciò che non può;
- riporta warning leggibili;
- distingue closed body da open body;
- non nasconde il problema.

Per un CAM hobbista questo è ancora più importante: meglio un pezzo importato al 95% con un warning
chiaro che un errore che blocca tutto.

### 4.4 Deduplica e condivisione

Un assembly con 500 viti identiche non deve costruire 500 B-rep e 500 mesh. SolidCraft:

- riconosce la stessa parte;
- costruisce una volta;
- crea N occorrenze con transform;
- condivide la display mesh.

Questo è un requisito di performance e di memoria, non un'ottimizzazione opzionale.

### 4.5 Input non fidato

Un STEP può essere enorme, malformato o malevolo. SolidCraft mette limiti ovunque:

- byte, entità, profondità;
- facce, loop, bound, componenti, visit;
- controllo di finitezza e range coordinate;
- guard sulle chiamate kernel;
- cancel e progress.

Questo è il modello da seguire anche in Python/OCP, anche se OCP è più robusto del parser custom.

---

## 5. Costi e limiti di SolidCraft

Non è tutto gratis:

- **Complessità enorme**: parser Part 21, geometria, topologia, split, mesher, kernel B-rep.
- **Manutenzione del kernel**: truck è potente ma il comportamento su casi limite richiede molto
  lavoro (seam, sfere, coni, offset, pcurve).
- **Non è OCCT**: non copre tutto STEP; offset free-form e pcurve-only mancano; alcuni file
  richiedono warning o open body.
- **Limiti alti ma non infiniti**: 512 MB, 20M entità, 500k facce/body, 10k body, 5k componenti.
- **Il testo STEP resta nel design**: ottimo per riproducibilità, ma richiede gestione memoria
  attenta (Arc condiviso, cache weak).
- **La mesh è approssimata**: non è la verità; per CAM serve il B-rep o una mesh con tolleranza
  controllata e face mapping.
- **Richiede un kernel B-rep**: non è un percorso “leggero”.

Per AntCAM RC4 non serve replicare il kernel. Serve replicare **l'architettura dell'informazione**
e usare OCP per il B-rep.

---

## 6. Stato attuale di AntCAM RC4

Oggi `src/antcam_rc4/src/antcam_rc4/step_import.py`:

- usa `STEPControl_Reader`;
- tesseva ogni solido e restituisce `StepModel` con `MeshBody` (vertici, triangoli, face_count);
- calcola bbox, normali flat, statistiche;
- non conserva:
  - product tree / assembly;
  - nomi prodotto/occorrenza;
  - colori;
  - unità dichiarate;
  - B-rep / facce;
  - provenienza faccia -> entità STEP;
  - testo STEP o hash per riaprire;
- non ha:
  - progress/cancel;
  - cache;
  - limiti espliciti su byte/body/triangoli;
  - warning strutturati;
  - face picking.

La GUI RC4 mostra corpi e statistiche, ma non l'assembly tree, i colori o la selezione faccia.

---

## 7. Cosa adottare in RC4 (senza riscrivere il parser)

### 7.1 Decisione: OCP + XDE, non parser proprio

Non ha senso riscrivere `p21.rs`/`geom.rs`/`brep.rs` in Python. OCP fornisce già:

- `STEPCAFControl_Reader` per XDE (documento, prodotti, assembly, nomi, colori, layer);
- `STEPControl_Reader` per il caso semplice;
- `BRepMesh_IncrementalMesh` per la tessellazione;
- `TopExp_Explorer`, `BRep_Tool`, `TopoDS` per topologia e facce.

Il valore da copiare è il **modello di import**, non il parser.

### 7.2 Contratti proposti

```python
class ImportOptions(BaseModel):
    up: Literal["z", "y"] = "z"
    names: Literal["auto", "solid", "product", "instance"] = "auto"
    tolerance_mm: float = 0.05
    angular_deflection_deg: float = 0.5
    max_bytes: int = 256 * 1024 * 1024
    max_bodies: int = 10_000
    max_triangles: int = 10_000_000
    max_depth: int = 32

class StepFace(BaseModel):
    index: int
    source_id: str | None          # entità STEP / nome XDE
    surface_kind: str | None       # plane, cylinder, ...
    color: tuple[float, float, float] | None
    triangle_start: int
    triangle_count: int

class StepBody(BaseModel):
    id: str
    name: str
    product_path: tuple[str, ...]
    occurrence: str | None
    transform: tuple[float, ...]   # 4x4 column-major
    mesh: StepMesh
    faces: tuple[StepFace, ...]
    closed: bool
    color: tuple[float, float, float] | None
    warnings: tuple[str, ...]

class StepOccurrence(BaseModel):
    id: str
    product_id: str
    parent_id: str | None
    name: str
    transform: tuple[float, ...]

class StepProduct(BaseModel):
    id: str
    name: str
    children: tuple[str, ...]
    occurrences: tuple[str, ...]

class StepDocument(BaseModel):
    path: str
    source_sha256: str
    schema: str
    originating_system: str
    units: str
    products: tuple[StepProduct, ...]
    occurrences: tuple[StepOccurrence, ...]
    bodies: tuple[StepBody, ...]
    warnings: tuple[str, ...]
    import_seconds: float
```

Il `StepDocument` è serializzabile; può essere cachato e mostrato nell'albero. Il testo STEP può
essere conservato a parte (path + hash + testo opzionale) per riaprire il progetto senza il file.

### 7.3 Pipeline proposta

```text
1. validate path/size
2. read bytes; sha256
3. STEPCAFControl_Reader (XDE)
   - TransferRoots
   - GetShape / GetDocument
4. units: mm (XDE o header), fallback mm + warning
5. walk XDE product tree:
   - product -> occurrence -> shape
   - name resolution (auto/solid/product/instance)
   - transform 4x4
6. for each unique body:
   - BRepMesh_IncrementalMesh(tol, angle)
   - tessellate faces -> indexed triangles + face ranges
   - flat normals for display
   - face colors / body colors
   - closed/open detection
   - warnings per face/body
7. compute bbox; cap triangles/bodies
8. build StepDocument; cache by sha256
9. UI: tree products/occurrences/bodies; colors; face ranges; pick -> face
```

### 7.4 Robustezza da copiare

- `max_bytes` prima della lettura.
- `max_bodies`, `max_triangles`, `max_depth` durante il walk.
- `max_faces`/`max_loop` se si converte topologia.
- Warning strutturati con `code` e `message`.
- `closed`/`open` body.
- Progress e cancel tra un body e l'altro (OCP non è cancellabile a metà chiamata).
- Cache per hash del file.
- Snapshot immutabile del risultato.
- Errori di OCP catturati e tradotti in `StepImportError` con contesto.

### 7.5 Performance da copiare

- Tessellare una volta per body unico.
- Condividere la mesh tra occorrenze ripetute: la GPU disegna la stessa mesh con N transform
  (instancing) invece di N copie.
- Non tesselare due volte lo stesso `TopoDS_Shape`.
- Convertire/importare in worker thread.
- Non bloccare la UI durante `TransferRoots`/`BRepMesh`.
- Per assembly grandi: import progressivo, con i primi body visibili mentre gli altri arrivano.

### 7.6 Cosa non copiare

- Non scrivere un parser Part 21 in Python.
- Non scrivere un kernel B-rep in Python.
- Non importare “solo mesh” se poi serve selezione faccia/feature.
- Non usare il testo STEP come unica persistenza senza hash/versione.
- Non auto-ruotare Y-up: chiedere, come fa SolidCraft.
- Non nascondere le facce mancanti: warning espliciti.

---

## 8. Piano di implementazione RC4

### Fase A — Modello e XDE (1-2 giorni)

- `StepDocument`, `StepProduct`, `StepOccurrence`, `StepBody`, `StepFace`, `StepMesh`,
  `ImportOptions`, `ImportReport`.
- Passare da `STEPControl_Reader` a `STEPCAFControl_Reader`.
- Estrarre product tree, nomi, colori, transform, unità.
- Test: box, assembly con due istanze, colori, nomi, unità inch.

### Fase B — Tessellazione con face mapping (1-2 giorni)

- Tessellare per body unico, non per occorrenza.
- Per ogni faccia: `triangle_start`, `triangle_count`, `source_id`, `surface_kind`, colore.
- Normali flat; bbox per body.
- `closed`/`open` detection.
- Test: box (6 facce), cilindro, sfera, foro, tasca.

### Fase C — Robustezza e performance (2-3 giorni)

- Limiti `max_bytes`/`max_bodies`/`max_triangles`/`max_depth`.
- Warning strutturati.
- Progress/cancel tra body.
- Cache per `sha256`.
- Worker thread e UI progress.
- Test: file grande, file corrotto, body senza triangoli, cancel.

### Fase D — UI (2-3 giorni)

- Albero prodotti/occorrenze/body con colori.
- Selezione body -> highlight.
- Hover/click faccia -> `StepFace` (base per feature selection).
- Toggle “Stand it up” se `up=y`.
- Info panel per body/faccia.

### Fase E — Persistenza (1-2 giorni)

- Salvare nel progetto: path, hash, opzioni, product tree, body metadata.
- Opzionale: conservare il testo STEP (o un blob compresso) per riaprire senza file.
- Test: salva/riapri, hash invariato, mesh ricostruita.

---

## 9. Decisioni aperte

1. **Conservare il testo STEP nel progetto?**
   SolidCraft sì. Per RC4 è più semplice conservare path + hash + mesh; ma se il file cambia o
   sparisce, il progetto non è più riproducibile. Consiglio: conservare hash + path, e in futuro
   il testo compresso.
2. **B-rep in memoria o solo mesh?**
   Per il CAM serve il B-rep per feature selection e rigenerazione. OCP `TopoDS_Shape` non è
   serializzabile direttamente: va ricostruito dal testo STEP o cachato in un formato nostro.
   Consiglio: tenere il testo STEP come sorgente, B-rep in memoria durante la sessione.
3. **Assembly: componenti o flat?**
   Per un CAM hobbista, l'albero prodotti è utile ma può essere semplificato. Consiglio: importare
   il tree e mostrarlo, ma permettere “flatten” per il CAM 2.5D.
4. **Y-up**:
   Consiglio: default `z`, offerta esplicita “Stand it up” come SolidCraft, mai automatico.
5. **Limiti**:
   Consiglio iniziale: 256 MB, 10k body, 10M triangoli, depth 32; misurare e tarare.

---

## 10. Conclusione

SolidCraft importa STEP nel modo “giusto” per un CAD/CAM moderno:

- B-rep, non solo mesh;
- product tree e assembly;
- unità, tolleranze, nomi, colori, provenienza;
- partial success con warning;
- deduplica delle parti e mesh condivise;
- input non fidato con limiti e cancel;
- testo STEP conservato per riaprire il progetto.

AntCAM RC4 non deve copiare il parser Rust né il kernel truck. Deve copiare **il contratto di
import** e usare OCP XDE per ottenere le stesse informazioni. Il passo successivo concreto è
sostituire l'attuale `StepModel` mesh-only con un `StepDocument` che conservi product tree, body,
facce e provenienza, e poi costruire la UI su quel modello.
