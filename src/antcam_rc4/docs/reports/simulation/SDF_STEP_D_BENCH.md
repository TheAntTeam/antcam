# Motore SDF — misure per lo Step D

> Generato da `tools/sdf_step_d_bench.py`. Il piano (`docs/PLAN_SDF_NEXT.md` §4) rende lo Step D
> condizionato a una necessità misurata: queste sono le misure.

## 1. Memoria del campo denso

Voxel per pezzo del corpus alla risoluzione data (`ceil((size + 2·res)/res)` per asse) e memoria
del solo campo di lavorazione (r32f), senza la copia CPU.

| Pezzo | Dimensione (mm) | Triangoli | Risoluzione | Voxel | Campo r32f |
|---|---|---:|---:|---:|---:|
| flange | 132×64×18 | 9250 | 0.25 mm | 10.2 M | 41 MB |
| flange | 132×64×18 | 9250 | 0.1 mm | 154.8 M | 619 MB |
| flange | 132×64×18 | 9250 | 0.05 mm | 1227.5 M | 4910 MB |
| bottle_opener | 101×18×11 | 10648 | 0.25 mm | 1.4 M | 6 MB |
| bottle_opener | 101×18×11 | 10648 | 0.1 mm | 20.6 M | 83 MB |
| bottle_opener | 101×18×11 | 10648 | 0.05 mm | 162.5 M | 650 MB |
| mounting_spider | 51×57×16 | 150020 | 0.25 mm | 3.1 M | 13 MB |
| mounting_spider | 51×57×16 | 150020 | 0.1 mm | 47.4 M | 190 MB |
| mounting_spider | 51×57×16 | 150020 | 0.05 mm | 375.8 M | 1503 MB |

Il campo entra in una scheda video con ~1024 MB solo a 0,25 mm per il flange
e il mounting_spider; a 0,1 mm il flange è già 619 MB di campo (più la copia CPU) e a 0,05 mm
servono 1,5–4,9 GB: **è qui che il denso finisce**.

## 2. Costo a 0,25 mm (misurato)

| Pezzo | Voxel | Campo pezzo | Marching cubes | Facce | Picco RSS |
|---|---:|---:|---:|---:|---:|
| flange | 10.2 M | 3827 ms | 407 ms | 2198 k | 0.8 GB |
| bottle_opener | 1.4 M | 888 ms | 106 ms | 614 k | 0.8 GB |
| mounting_spider | 3.1 M | 2435 ms | 146 ms | 811 k | 0.8 GB |

## 3. Cosa dicono queste misure

- **Vista e frame**: 0,5 ms/frame a 60 M voxel (`SDF_ENGINE_BENCH.md`). Le voci D3 (metà
  risoluzione + upscale) e D4 (AA) non hanno una necessità misurata: non si fanno.
- **Export mesh** (marching cubes): 0,4 s a 0,25 mm sul flange. La voce D1 (marching cubes su GPU)
  non serve alla vista né all'export corrente; da rivedere solo se l'export entra in un flusso
  interattivo.
- **Memoria** (D2, narrow band): è la necessità vera, ma a 0,25 mm il denso basta per tutto il
  corpus. Diventa obbligatoria a 0,05 mm sui pezzi grandi, o a 0,1 mm col campo CPU.
- **Campo del pezzo** (C2): era il collo di bottiglia (9,6 s sul flange) perché la rasterizzazione
  esaustiva dei box costa 32,9 M coppie (triangolo, cella) per 0,6 M celle di shell — 2 % di
  hit, i box delle facce vicine si sovrappongono. Corretto: rasterizzazione a ottree (livello 4
  con margine di circumraggio, poi dimezzamenti fino alla singola cella) scelta per triangolo,
  shell verificata identica alla esaustiva (`test_rasterized_shell_matches_brute_force`).
  Misurato dopo: **flange 3,8 s** (era 9,6 s), bottle_opener 0,9 s (era 1,5 s),
  mounting_spider 2,5 s (era 3,7 s), picco RSS 0,8 GB per tutti e tre.

## 4. Nota di memoria

La rasterizzazione costruisce una coppia (triangolo, cella) per ogni cella del bounding box di
ogni triangolo: su un pezzo a piastra sono decine di milioni di coppie prima che l'ottree le
pota. `_rasterize_shell` le genera e le prova a blocchi (`chunk_pairs`, 100 k) e il picco RSS
resta sotto 1 GB; senza blocchi la stessa chiamata ha esaurito la memoria della macchina, ed è
per questo che lo script va lanciato in uno scope con `MemoryMax`.


## 5. Narrow band (D2): campo a mattoni

`simulation/banded.py` tiene il campo in mattoni di 8³ celle: *solido* (stock intatto, distanza
analitica, niente allocato), *banda* (allocato, distanza vera per cella) e *aria* (materiale
rimosso e oltre la banda, valore saturato). Qui la memoria che serve davvero per lavorare il
pezzo, contro quella del campo denso alla stessa risoluzione:

| Pezzo | Risoluzione | Campo denso | Allocato (banda) | Mattoni banda / aria | Carving |
|---|---:|---:|---:|---:|---:|
| flange | 0.05 mm | 4949 MB | 216 MB | 94510 / 87302 | 36 s |
| bottle_opener | 0.05 mm | 660 MB | 46 MB | 21124 / 5768 | 6 s |

La parità col motore denso non è un'opinione: `tests/test_banded.py` confronta segno, valori
dentro la banda (differenza 0), materiale residuo e campionamento trilineare sugli stessi job,
sia col volume spazzato sia con gli stamp. L'allocazione segue la **superficie** lavorata e non il
volume spazzato: i mattoni svuotati tornano *aria*
(`test_allocation_follows_the_surface_not_the_removed_volume`).

Limite dichiarato: dentro i mattoni d'aria la distanza satura a `band_mm` (due celle). Basta per
la verifica (gouge, leftover, engagement), non per numeri che pilotano decisioni: quelli restano
al backend denso (ADR-002). Restano densi anche la vista, il marching cubes e il buffer GPU.


## 6. Piramide (M1): costo e errore dichiarato

Livelli sul flange (0,05) con la stessa spianatura Ø10: ogni livello è lo stesso motore a
mattoni a `2^ℓ · 0,05 mm`, e il top è denso con distance transform esatta.

| Livello | Risoluzione | Banda | Allocato | Carve |
|---|---:|---:|---:|---:|
| 0 | 0.05 mm | 0.1 mm | 216 MB | 36.5 s |
| 1 | 0.1 mm | 0.2 mm | 50 MB | 6.0 s |
| 2 | 0.2 mm | 0.4 mm | 13 MB | 1.7 s |
| 3 | 0.4 mm | 0.8 mm | 2 MB | 0.4 s |

Errore **misurato** contro la distance transform densa a 0,05 mm (blocco 16×12×8 con una tasca
Ø8; punti casuali, solo spazio libero — dentro il materiale la magnitudine di un campo CSG non è
una distanza):

| Livelli | Errore dichiarato | Max \|errore\| in aria | Livelli ammessi per 0,5 mm |
|---:|---:|---:|---:|
| 1 | 0.100 mm | 0.063 mm | 1 |
| 2 | 0.200 mm | 0.125 mm | 2 |
| 3 | 0.400 mm | 0.275 mm | 2 |

L'errore di un livello è **relativo**: un livello risponde a distanze fino a circa una sua cella e
sbaglia al più di mezza cella (di una cella intera per il top, che è una distance transform di una
maschera grossolana), quindi cresce con la distanza che copre. Misurato: 0,063 / 0,125 / 0,275 mm
contro 0,1 / 0,2 / 0,4 dichiarati. È intrinseco a una gerarchia geometrica e ha due conseguenze,
entrambe in `backends/sdf.py`:

1. i livelli sono **limitati dalla clearance** (`_band_levels_for`): il top resta a
   `resolution·2^levels ≤ clearance/2`, altrimenti la piramide sarebbe più grossa della decisione
   che deve prendere;
2. `check_assembly` segnala solo violazioni **certe** (`distance + error < clearance - margin`),
   quindi la piramide non inventa interferenze; il prezzo è che la fascia di incertezza intorno
   alla soglia non viene decisa — per quello serve l'EDT esatta (densa o locale, M4 del piano).
