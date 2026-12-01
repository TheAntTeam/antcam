# 2D reference test — non-conforming mesh + circular tool

![Planar tool test](PLANAR_TOOL_TEST.png)

Versione 2D pulita:

![Planar tool test 2D](PLANAR_TOOL_TEST_2D.png)

## Esecuzione

```bash
cd src/antcam_rc4
.venv/bin/python tools/prototypes/planar_tool_test.py
```

Output:

- `docs/reports/simulation/PLANAR_TOOL_TEST.png`
- `docs/reports/simulation/PLANAR_TOOL_TEST.json`

## Setup

- stock 80 × 60 mm;
- path pocket rettangolare `25,20 → 55,20 → 55,40 → 25,40`;
- tool circolare raggio 3 mm;
- mesh 2D quadtree non conforme;
- cella base 10 mm;
- cella minima 1.25 mm;
- banda di refine `tool_radius + 1 mm`.

## Risultato

```text
celle mesh:          696
celle fini 1.25 mm:  640
celle 5 mm:           19
celle 10 mm:          37
celle toccate:       476
area toccata:        743.75 mm²
area spazzata:       592.26 mm²
```

Le celle toccate hanno indici espliciti in `PLANAR_TOOL_TEST.json`.

## Check visivo della rimozione

![Planar removal check](PLANAR_TOOL_CHECK.png)

Controlli automatici visualizzati nel pannello di destra:

- conservazione dell’area;
- celle rimosse completamente coperte dal tool;
- celle parziali non completamente coperte;
- triangoli residui fuori dall’area spazzata;
- celle intatte disgiunte dal tool;
- tutte le celle classificate.

Script:

```bash
.venv/bin/python tools/prototypes/planar_removal_check.py
```

## Rimozione celle

![Planar tool removal](PLANAR_TOOL_REMOVAL.png)

Risultato:

```text
celle interamente rimosse:   316
celle parziali:              160
triangoli rimanenti:         448
area rimossa:                592.26 mm²
area rimanente:             4207.74 mm²
```

Le celle completamente coperte dal disco spazzato vengono eliminate. Le celle
parziali vengono tagliate con `cell.difference(swept)` e i poligoni residui
vengono triangolati.

## Cosa dimostra

- la mesh è non conforme: coesistono celle da 10, 5 e 1.25 mm;
- il refine massimo è solo nella banda attorno al path;
- il tool circolare viene spazzato lungo il path;
- vengono elencate esattamente le celle che intersecano il disco spazzato;
- le celle lontane restano grandi.

Questo è il test di riferimento per il comportamento atteso del backend prism:
prima la selezione geometrica degli elementi, poi la loro modifica/rimozione.
