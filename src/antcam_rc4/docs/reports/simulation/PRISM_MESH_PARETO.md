# Hybrid mesh — prototipo XY e Pareto

> **Stato:** superato da [ADR-002](../../ADR-002-simulation-backends.md). `prism_mesh` è in
> `simulation/experimental/`: nel benchmark ([BACKEND_BENCH](BACKEND_BENCH.md)) risulta errato
> (tasca −50%) e 100–1.000× più lento dell'heightfield.

![Prism mesh preview](PRISM_MESH_PREVIEW.png)

Generato da:

```bash
cd src/antcam_rc4
.venv/bin/python tools/prototypes/prism_mesh_preview.py
```

## Cosa mostra il prototipo

Stock 100×70 mm, feature 2.5D:

- tasca rettangolare;
- slot;
- isola circolare.

La mesh parte da celle quadrate da 10 mm e raffina localmente fino a 2.5 mm
vicino ai bordi delle feature.

Risultato del prototipo:

```text
celle piene (quad):             332
celle di bordo:                  28
prismi triangolari di bordo:     248
celle eliminate:                169
griglia uniforme 2.5 mm:       1.120 celle
elementi materiale adattivi:      580
```

La riduzione rispetto alla griglia uniforme è circa il 48%, con bordi curvi
rappresentati da triangoli invece che da gradoni.

## Semantica delle celle

Una cella della mesh non conforme può trovarsi in quattro stati:

```text
KEEP       → interamente materiale, resta un cubo/parallelepipedo
DELETE     → interamente rimosso, viene eliminata
REFINE     → troppo grande vicino a una feature, viene divisa
REPLACE    → parzialmente tagliata, sostituita da prismi triangolari
```

La sostituzione `REPLACE` è il punto centrale:

```text
cella cubica
  → clipping con il bordo feature
  → una o più facce poligonali
  → triangolazione
  → prismi a base triangolare
```

Nel prototipo, la cella vicino al cerchio viene sostituita da 4 prismi.

## Perché non basta la mesh non conforme “a cubi”

Una mesh non conforme a cubi:

- è semplice;
- ha hanging nodes gestibili;
- è veloce da raffinare;
- ma rappresenta curve e raccordi con gradoni;
- richiede refine globale vicino alle superfici curve.

I prismi triangolari permettono:

- bordo curvo approssimato con triangoli;
- meno elementi;
- pareti inclinate;
- transizione tra celle grandi e piccole;
- base orientabile XY, YZ, XZ.

## Pareto delle alternative

Criteri:

- accuratezza del bordo;
- numero di elementi;
- costo di update/taglio;
- complessità implementativa;
- supporto futuro 4° asse / feature laterali.

| Approccio | Bordo | Elementi | Update | Complessità | 4° asse | Giudizio |
|---|---|---|---|---|---|---|
| A. Griglia uniforme cubica | bassa | altissimo | basso | bassa | no | semplice ma inefficiente |
| B. Quadtree non conforme, solo delete | media/bassa | medio | basso | media | no | fallback veloce |
| C. Quadtree + prismi triangolari al bordo | alta | basso/medio | medio | media | parziale | **scelta 2.5D XY** |
| D. Mesh triangolare conforme globale | alta | basso | alto | alta | parziale | precisa ma rimessa/refine costosi |
| E. Ibrida: quadtree + prismi + tets/hex di transizione | alta | basso | alto | alta | sì | **target per 4° asse** |
| F. Prismi curvi/high-order | altissima | molto basso | molto alto | molto alta | sì | fase successiva |

### Fronte di Pareto utile

Con i criteri **accuratezza / elementi / costo di update**:

- A e B sono economici ma dominati sull’accuratezza;
- C è il miglior compromesso per il 2.5D XY;
- D è più preciso ma il remeshing/boolean continuo è costoso;
- E è il target per feature laterali e 4° asse;
- F è futuro, non prima settimana 4/5.

Raccomandazione:

```text
Ora: C — quadtree XY + prismi triangolari al bordo
Poi: E — aggiungere YZ/XZ e transizioni tet/hex
Heightfield: fallback e preview veloce
```

## Operazioni necessarie nel backend

Per ogni cella:

1. classificare `KEEP / DELETE / REFINE / REPLACE`;
2. se `REPLACE`:
   - intersecare la base XY con la regione rimossa;
   - triangolare il materiale residuo;
   - estrudere ogni triangolo lungo Z;
   - conservare volume e tag feature;
3. se il taglio è a profondità variabile:
   - dividere il prisma in layer Z;
   - oppure mantenere una quota top per prisma;
4. aggiornare i vicini non conformi;
5. ricalcolare:
   - volume;
   - rest map;
   - engagement;
   - fingerprint.

## Punto aperto importante

Nel prototipo la cella di bordo viene sostituita da prismi triangolari **a tutta
altezza**. In produzione bisogna decidere se:

- mantenere un solo intervallo Z per prisma;
- dividere in layer Z;
- usare una quota top per prisma;
- memorizzare più intervalli per la stessa base XY.

Per il 2.5D XY la soluzione più semplice è:

```text
base triangolare XY
  + intervallo [z_bottom, z_top]
  + eventualmente più layer Z
```

Questo è anche il ponte naturale verso YZ/XZ: cambia solo la base e l’asse di
estrusione.

## Cosa manca prima di implementarlo come backend

- struttura dati con hanging nodes;
- regole di refine/coarsen;
- clipping 2D robusto;
- triangolazione con qualità minima;
- gestione layer Z;
- volume conservativo;
- rendering mesh;
- test di confronto con heightfield.

Il prototipo dimostra solo la rappresentazione e il conteggio degli elementi.

## Stato implementazione

Implementato il percorso C per la simulazione:

```text
FeatureGraph
  → layer Z
  → quadtree XY non conforme
  → celle piene / eliminate / prismi triangolari
  → PrismMeshBackend
```

File:

- `simulation/feature_mesh.py`
- `simulation/mesh.py`
- `simulation/backends/prism_mesh.py`

Il backend è registrato come `prism_mesh` e implementa il contratto
`SimulationBackend`. La heightfield resta il fallback veloce.

Prima iterazione limitata a:

- 3-assi / 2.5D;
- layer Z;
- basi XY;
- elementi lineari.

YZ/XZ e 4° asse restano il passo successivo.
