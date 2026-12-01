# Local corridor 2.5D — vertical columns

![Local columns](LOCAL_COLUMNS_3D_TEST.png)

## Esecuzione

```bash
cd src/antcam_rc4
.venv/bin/python tools/prototypes/local_columns_3d_test.py
```

## Modello

- nessun layer Z globale;
- mesh XY solo nel corridoio del path;
- ogni cella è una colonna verticale;
- il tool abbassa la `z_top` locale;
- ball Ø6, tip Z 8.5 mm;
- colonne fuori dal tool restano a `Z=10 mm`.

## Risultato

```text
columns:            832
cut columns:        476
removed columns:      0
initial volume:   11690.52 mm³
remaining volume: 11127.66 mm³
removed volume:     562.86 mm³
```

Check:

```text
PASS area_preserved
PASS volume_conserved
PASS top_within_stock
PASS covered_top_at_or_below_stock
PASS outside_stock_untouched
```

`removed_columns=0` è corretto per questa passata: il tool non attraversa il
fondo dello stock; le colonne vengono tagliate in alto, non eliminate.

## Limiti

- path e tool ancora nel caso locale;
- top surface per colonna valutata al centroide;
- nessuna chiusura verso stock esterno;
- prossimo passo: top surface più fine e shell di bordo.
