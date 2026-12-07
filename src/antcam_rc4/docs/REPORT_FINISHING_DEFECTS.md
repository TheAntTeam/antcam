# Report: difetti della finitura (analisi, cause, soluzioni)

Stato al 2026-12-07. Quanto segue è misurato, non dedotto: la quota del pezzo (griglia 0,5 mm) contro
lo stato simulato (stato a 0,5 mm), cella per cella, escludendo le celle a meno di una cella da uno
spigolo verticale — lì il confronto nearest-cell misura la griglia, non il processo.

| grandezza | prima della finitura | dopo la finitura |
|---|---|---|
| materiale lasciato > 1 mm | **4 305 celle** | **154 celle** |
| materiale asportato oltre 1 mm (gouge) | 438 celle (di cui ~440 ai bordi dei fori: artefatto) | **131 celle**, 1–2 mm, **sui fianchi dei bracci** |

---

## 1. Registro dei difetti

| # | sintomo visto | causa (misurata) | stato |
|---|---|---|---|
| 1 | cordolo "a perline" sul bordo di boss e bracci | l'over-run della sfera usciva dalla regione e il **corpo** della sfera tagliava la parete un raggio sopra il fondo | **corretto** (over-run solo se la superficie continua, tolleranza ½ raggio) |
| 2 | tagli sotto il pezzo (z = 3,93 su pezzo 5,00) | campo di quota che includeva **pareti verticali** (proiezioni degeneri → superfici fantasma) e **faccia di fondo** (quote dentro i fori e fuori dalla piastra) | **corretto** (solo triangoli rivolti verso l'alto; campo 5,00…18,00) |
| 3 | scalino/scaletta dove la parete incontra una faccia inclinata | la passata di **parete verticale** applicata a una faccia **inclinata**: il contorno sfalsato taglia *dentro* il pendio e finisce dove finisce la sezione | **mitigato** (il livello entra solo se la sezione coincide entro il 5 % con quella un passo sotto) |
| 4 | gouge 1–2 mm sui fianchi dei bracci | la sfera **passa accanto** al fianco, non lo segue: il drop-cutter, appoggiato alla quota più bassa nel footprint, con il corpo scava la fascia inclinata; il raster si ferma al bordo della maschera | **aperto** |
| 5 | residuo ai due estremi di ogni linea di raster | la sfera copre un raggio *avanti* e nulla *dietro* | **corretto** (over-run, con la regola del punto 1) |
| 6 | cuspide non uniforme sui pendii | passo **costante** calcolato con la formula valida per faccia piana | **analizzato** (§5), non cambiato: era una domanda, non una richiesta |
| 7 | pareti finite con Ø6 | utensile troppo largo per angoli interni e base | **corretto** (`flat_3_175_2f_long`) |
| 8 | boss e facce piane "saltate" | mancava la strategia | **corretto**: boss = parete (dalle passate di livello) + spianatura della cima se sotto il piano stock; facce piane = riportate come lavorate dai livelli. Salti: 20 → 0 |

---

## 2. Il difetto aperto: i fianchi inclinati

Geometria del caso (braccio del flange): una lamella inclinata che sale da 5 a 14,63 mm, spessa 2–4 mm,
con i lati quasi verticali e la faccia superiore inclinata.

Cosa fa la sfera, oggi:

```
drop-cutter:  z_punta(c) = max su p in footprint [ h(p) + sqrt(R² − |p−c|²) − R ]
```

Il massimo *alza* la sfera quando vicino c'è una superficie **più alta** (è corretto: non deve penetrare),
ma non la *abbassa* mai sotto `h(c)`. Il problema è diverso e sta nel **footprint**: quando la sfera è
posizionata sopra la **piastra** (5 mm) e il fianco inclinato le sta *dentro* il raggio, la sfera è
tangente alla piastra e il suo **corpo** interseca il fianco a quote fra 5 e 5 + R: scava la fascia
inclinata di 1–2 mm. È esattamente il gouge misurato (131 celle, 1–2 mm, sui fianchi).

In altre parole: **una sfera che finisce una faccia bassa accanto a una faccia alta ne taglia il fianco**,
perché il corpo è una sfera, non un cilindro. I CAM lo evitano non passando lì: la sfera segue il fianco.

---

## 3. Perché la passata verticale lascia lo scalino

Su una faccia inclinata la sezione a quota z è una **striscia** che si sposta e si allarga scendendo. La
passata verticale a quota z taglia *fuori* da quella striscia, da z+dz a z: dove la faccia è inclinata,
"fuori dalla sezione" significa **dentro il materiale che sta sotto**, e il materiale che sta *sopra* la
striscia resta: al confine nasce un gradino alto dz (0,60 mm) che la sfera non toglie perché il gradino è
una parete (fuori dalla finestra di pendenza) e perché il corpo della sfera, come sopra, non ci va.

Conclusione: **una faccia inclinata non si finisce a contorni verticali**. Non è un parametro da tarare.

---

## 4. Le superfici oblique e la loro connessione al pezzo (punto 2)

Sì, va tenuto conto, e oggi **non lo facciamo**. Una faccia obliqua ha due tipi di perimetro:

- **perimetro convesso** (la faccia obliqua incontra una faccia più bassa, tipicamente la piastra): qui la
  sfera deve passare **tangente allo spigolo**, con il contatto esattamente sulla curva. Se passa un raggio
  più in là taglia il fianco; se passa un raggio più in qua lascia un cordolo.
- **perimetro concavo** (la faccia obliqua incontra una parete o il boss): qui il raggio d'angolo è
  **R della sfera**: con Ø3.175 resta un raccordo di 1,59 mm. Non è un errore, è il limite dell'utensile
  (servirebbe una sfera più piccola, fuori dai Ø ammessi).

La rifilatura del perimetro va fatta **per ultima**, dopo che entrambe le facce adiacenti sono finite:
altrimenti le passate successive lasciano righe di testimone sul bordo appena rifilato. Tecnica: si
percorre la **curva di spigolo** del B-rep (che il kernel ci dà già, `PartBody.edges`) con il centro
dell'utensile offsettato di R lungo la **normale esterna** allo spigolo, con una piccola penetrazione
negativa (0,02–0,05 mm) così il taglio è reale e non a striscio.

---

## 5. Ball-end: la matematica che serve

### 5.1 Cuspide (scallop) su faccia piana
Con due passate a distanza `ae` (sulla superficie) e sfera di raggio R:

```
h = R − sqrt(R² − (ae/2)²)            esatta
h ≈ ae² / (8R)                        approssimata (ae << R) — carta KB `formula_scallop`
ae = 2·sqrt(2Rh − h²) ≈ sqrt(8Rh)      inversa
```
Con R = 1,5875 (Ø3.175) e h = 0,02 mm: **ae = 0,502 mm** (esatta) / 0,504 (approssimata).

### 5.2 Su pendenza: l'errore che stiamo facendo
Su un piano inclinato di θ, due passate distanti `s` **in orizzontale** hanno i punti di contatto distanti
`s / cosθ` **lungo la superficie**:

```
h ≈ s² / (8 R cos²θ)          → per cuspide costante:   s = cosθ · sqrt(8Rh)
```

| pendenza | passo orizzontale per h = 0,02 | cuspide con passo fisso 0,50 |
|---|---|---|
| 0° | 0,50 mm | 0,020 mm |
| 30° | 0,44 mm | 0,027 mm |
| 45° | 0,36 mm | 0,040 mm |
| 60° | 0,25 mm | 0,080 mm |
| 75° | 0,13 mm | 0,30 mm |

Il raster a passo fisso è accettabile solo sotto i ~30°.

### 5.3 Passate a Z costante (waterline) su pendenza
Passate distanti `dz` in verticale hanno i contatti distanti `dz / sinθ` sulla superficie:

```
h ≈ dz² / (8 R sin²θ)         → per cuspide costante:   dz = sinθ · sqrt(8Rh)
```
θ = 60°, h = 0,02 → **dz = 0,43 mm**; θ = 75° → 0,48 mm. È molto più economico del raster sui ripidi:
il percorso cresce come `perimetro/dz`, non come `area/s²`.

### 5.4 Drop-cutter esatto (non a campioni)
La superficie descritta dal **centro** della sfera (CL surface) è la somma di Minkowski della superficie
con una sfera di raggio R. Per una tassellazione si calcola per caso:

```
facccia:  c* = vertice del triangolo proiettato lungo la normale + R·n
spigolo:  c* = punto dello spigolo + R·(direzione nella bisettrice normale)
vertice:  c* = vertice + R·(direzione nella bisettrice delle normali)
```
`z_punta = z_centro − R`. Il massimo su questi candidati è esatto, e non richiede il campionamento a kernel
che stiamo usando (che è corretto ma introduce lo scarto di un raggio sui bordi). **Questo è il pezzo di
matematica che ci manca**: con il CL esatto il corpo della sfera non finisce mai dove non deve.

### 5.5 Rifilatura (pencil / trim)
Sullo spigolo convesso fra faccia alta e faccia bassa, la sfera passa con il centro a distanza R dallo
spigolo **lungo la bisettrice esterna**; il punto di contatto è sullo spigolo. Per una cuspide trascurabile
sullo spigolo serve una passata sola con penetrazione negativa di 0,02–0,05 mm.

---

## 6. Strategie: cosa fanno i CAM veri, e cosa conviene qui

| strategia | quando | costo su questo pezzo |
|---|---|---|
| **facing** (fresa piatta, superfici piane) | facce orizzontali | già fatta dai livelli di sgrossatura |
| **profile / waterline piatta** | pareti verticali | già fatta, Ø3.175, dz 0,60 |
| **raster (parallelo)** | pendii 0–30° | già fatta, passo da cuspide |
| **steep (waterline con sfera)** | pendii > 30°, **seguendo la superficie** | da fare: è il gouge aperto |
| **pencil / trim** | spigoli fra facce, **ultimo** | da fare: è il punto 2 della richiesta |
| **rest machining** | angoli interni più stretti di 2R | limite fisico con Ø3.175 |

Regola di ordine (per non lasciare righe di testimone): **roughing → fori → facce piane → pareti →
pendii → rifilatura degli spigoli → profilo passante**.

---

## 7. Proposta operativa (5 passi, ognuno misurabile)

1. **CL surface esatta** (`drop-cutter` per triangolo/spigolo/vertice, §5.4) al posto del massimo su kernel.
   Misura: nessun punto di taglio sotto la superficie del pezzo (`z ≥ h` per costruzione), gouge sui fianchi
   → 0 celle oltre una cella. È il passo che chiude il difetto #4.
2. **Steep con la sfera che segue la superficie**: passate a Z costante dove la sfera è *tangente alla
   faccia inclinata* (contatto sulla faccia, non contorno offsettato), dz = sinθ·√(8Rh). Misura: rest
   mediano sui fianchi ≤ 0,05 mm.
3. **Rifilatura perimetrale per ultima**, sulle curve di spigolo del B-rep, offset R lungo la bisettrice
   esterna, penetrazione −0,03 mm. Misura: nessuna cella oltre 0,3 mm sul perimetro delle facce oblique.
4. **Passo del raster da cosθ** (opt-in già presente): attivarlo solo se il confronto a parità di cuspide
   mostra un costo accettabile (numeri in §5.2).
5. **Pareti: escludere i livelli con faccia inclinata** con un criterio geometrico migliore del 5 % sulle
   aree (confronto delle *normali* della sezione, o pendenza locale della superficie nel punto del contorno).

Criterio di uscita globale: gouge 0 celle oltre una cella **e** rest ≤ 0,1 mm su pareti, fianchi e
perimetro, con i controlli eseguiti su stato a 0,5 mm e griglia pezzo a 0,25 mm (metà cella di scarto).

---

## 8. Limiti dichiarati

- raccordo interno minimo = R della sfera (1,59 mm con Ø3.175): con i soli Ø3.175 e Ø6 non si scende sotto;
- la misura è affidabile solo a una cella di distanza dagli spigoli verticali, finché lo stato e la griglia
  del pezzo hanno risoluzioni diverse (0,5 vs 0,5 ma origini sfasate): portare entrambe a 0,25 mm toglie
  l'ambiguità, al costo di 4× memoria nello stato (≈25 MB, accettabile).
