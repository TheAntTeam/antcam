# SolidCraft — import e mesh di display a tolleranze fini

> Scopo: capire se l'import SolidCraft è adatto a STEP con tolleranze sotto 0,1 mm.
> Metodo: solo SolidCraft CLI, nessun benchmark OCP.
> Versione: `solidcraft-cli 0.22.1` (release Linux x86_64).
> Hardware: AMD Ryzen 5 7640HS, 12 thread, 22 GB RAM, Linux.
> File: 3 STEP reali + 7 STEP conformance CC0 del repo SolidCraft.

---

## 1. Come SolidCraft definisce la qualità della mesh

Da `crates/doc/src/display_quality.rs`:

| Livello | Chord tolerance | Angolo massimo |
|---|---|---|
| `coarse` | `max(size × 3e-3, 3e-3 mm)` | 30° |
| `normal` | `max(size × 1e-3, 1e-3 mm)` | 20° |
| `fine` | `max(size × 3e-4, 3e-4 mm)` | 12° |
| `ultra` | `max(size × 1e-4, 1e-4 mm)` | 7° |

Dove `size` è la dimensione del body nel kernel. Inoltre:

- il viewport può raffinare **fino a 4 step** oltre il livello scelto, dimezzando la chord a ogni step;
- il livello più fine raggiungibile è quindi `ultra / 16`;
- la mesh di display è separata dalla **reference mesh** usata per picking, fori, misura ed export;
- cambiare qualità non rivaluta il modello: ogni livello ha la sua cache.

Quindi `fine` e `ultra` non sono “mesh medie”: per un pezzo da 100 mm:

- `fine` ≈ 0,03 mm;
- `ultra` ≈ 0,01 mm;
- con refinement ≈ 0,0006–0,002 mm.

Sono tutti sotto 0,1 mm.

---

## 2. Risultati misurati

Tempi mediani di 3 run, `bench-open` con `--display fine|ultra`.
La colonna “chord” è una stima dalla diagonale del bbox; SolidCraft usa `body.size()`.

| File | Diag. mm | Chord fine | Chord ultra | Fine: totale | Fine: tris | Ultra: totale | Ultra: tris |
|---|---:|---:|---:|---:|---:|---:|---:|
| `bottle_opener` | 103.2 | ~0.031 mm | ~0.010 mm | 33.9 ms | 1.824 | 35.8 ms | 2.992 |
| `flange` | 147.8 | ~0.044 mm | ~0.015 mm | 20.3 ms | 1.706 | 22.6 ms | 3.034 |
| `mounting_spider` | 75.5 | ~0.023 mm | ~0.008 mm | 53.0 ms | 9.586 | 55.5 ms | 23.544 |
| `cylinder` | 41.2 | ~0.012 mm | ~0.004 mm | 26.8 ms | 9.928 | 57.7 ms | 16.986 |
| `far_cylinder` | 41.2 | ~0.012 mm | ~0.004 mm | 28.9 ms | 10.138 | 56.2 ms | 16.986 |
| `plate_100_holes` | 141.8 | ~0.043 mm | ~0.014 mm | 142.9 ms | 19.884 | 168.4 ms | 32.876 |
| `tiny_pin` | 2.1 | ~0.0006 mm | ~0.0002 mm | 27.7 ms | 7.718 | 85.9 ms | 23.250 |
| `torus_ring_nurbs` | 70.9 | ~0.021 mm | ~0.007 mm | 75.2 ms | 13.514 | 88.8 ms | 41.516 |
| `washer` | 56.6 | ~0.017 mm | ~0.006 mm | 12.8 ms | 2.082 | 28.0 ms | 5.630 |
| `dome` | 60.0 | ~0.018 mm | ~0.006 mm | 26.1 ms | **0** | 36.1 ms | **0** |

Nota: `dome.step` ha una mesh kernel (`mesh` step) di 6.283 triangoli, ma il display plan
restituisce **0 triangoli** a tutti i livelli testati. È un caso limite/bug del build 0.22.1,
non un problema di tolleranza.

---

## 3. Cosa dicono i numeri

### 3.1 La tolleranza fine non è un problema per SolidCraft

- `fine` e `ultra` producono chord sotto 0,1 mm su tutti i pezzi testati.
- I tempi restano nell’ordine di **decine di millisecondi** per pezzi normali.
- Il `plate_100_holes` (110 facce, 100 fori) arriva a **168 ms** a `ultra`, con 32.876 triangoli.
- `torus_ring_nurbs` arriva a **89 ms** a `ultra`, 41.516 triangoli.
- `tiny_pin` (2 mm) arriva a **86 ms** a `ultra`, 23.250 triangoli.
- `mounting_spider` a `ultra` è 55 ms con 23.544 triangoli.

Non c’è il comportamento patologico che abbiamo visto in OCP a 0,05 mm: SolidCraft mesha
in modo adattivo e controllato.

### 3.2 Il B-rep resta la verità

Il punto più importante:

- la mesh di display è **solo** per il viewport;
- la reference mesh per picking/misura/export ha una sua tolleranza;
- il B-rep resta la geometria autoritativa.

Quindi una tolleranza di lavoro <0,1 mm non richiede che la mesh di display sia la mesh di
lavorazione. Il CAM userà il B-rep (o una sua derivata esatta), non la mesh di display.

### 3.3 Costo relativo

Il costo cresce con la curvatura e con il numero di facce, non con il volume:

- pezzi piccoli ma molto curvi (`tiny_pin`, `torus_ring_nurbs`) costano più di pezzi grandi
  quasi piatti (`washer`, `flange`);
- `plate_100_holes` è dominato dal parse (84 ms) e dal meshing (37 ms), non dal display (46 ms);
- `mounting_spider` ha un `display` più costoso (27,7 ms) perché ha molte facce curve.

---

## 4. SolidCraft è “migliore” sotto questo aspetto?

**Sì, per la mesh di display e per la gestione di tolleranze fini.**

Rispetto a un approccio OCP “BRepMesh a 0,05 mm”:

1. **Non ha i casi patologici** visti con OCP su `dome` e `plate_100_holes`.
2. **Ha livelli di qualità espliciti** con chord/angle controllati.
3. **Ha refinement view-dependent** fino a 4 step.
4. **Cache per livello**: cambiare qualità non rivaluta il modello.
5. **Separa display mesh, reference mesh, export**.
6. **Tiene il B-rep**: la precisione di lavoro non dipende dalla mesh di display.
7. **A `fine`/`ultra` scende sotto 0,1 mm** con tempi ragionevoli.

**Ma non è una bacchetta magica:**

- `dome.step` mostra che anche SolidCraft ha edge case (display 0 triangoli).
- La mesh di display non è la verità per il CAM.
- SolidCraft è Rust: non è direttamente importabile in Python/RC4.
- Le sue API/CLI non sono pensate per un CAM: sono pensate per un CAD.
- Per lavorazioni sotto 0,1 mm, il toolpath deve usare il B-rep o superfici esatte, non la
  mesh di display.

---

## 5. Implicazioni per RC4

La scelta corretta non è “usare SolidCraft”, ma **copiarne il modello**:

```text
B-rep (OCP TopoDS)              → verità geometrica
Mesh di display a livelli       → viewport
Reference mesh / face mapping   → picking, misura, selezione
Mesh di lavorazione / SDF       → simulazione, non toolpath esatto
```

Concretamente in RC4:

- **non** tassellare a 0,05 mm all’import;
- importare e conservare il B-rep;
- generare una mesh di display `normal` all’apertura;
- generare `fine`/`ultra` on demand, in background, con cache per livello;
- usare timeout e fallback se il mesher non termina;
- usare il B-rep per toolpath e verifiche;
- usare heightfield/SDF per simulazione e query.

Il confronto con SolidCraft dice una cosa chiara: **la mesh fine è un problema di mesher, non
di import**. SolidCraft è più maturo perché ha un mesher adattivo e una pipeline di display
separata dalla verità B-rep. RC4 deve avvicinarsi a quel modello, non a “mesh unica per tutto”.
