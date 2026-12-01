# Local smooth-top V-bit / ball test

![V-bit smooth top](LOCAL_SMOOTH_VBIT_TEST.png)

![Ball smooth top](LOCAL_SMOOTH_BALL_TEST.png)

## Modello

Non ci sono più layer Z intermedi.

Per ogni cella XY:

- il footprint XY non viene tagliato dal raggio del tool;
- la quota superiore viene valutata **vertice per vertice** dal profilo;
- la faccia superiore è una superficie continua a triangoli;
- l'unico taglio XY è l'iso-contorno reale `z = stock_top`, cioè il bordo del materiale;
- non ci sono piani Z intermedi né scalini di layer.

Le immagini di check usano celle fini da **0.15 mm** e risoluzione **2200×1500**
(MSAA 8×). La risoluzione XY è un parametro di discretizzazione, non un clip
del footprint.

## V-bit

```text
cells:            122203
cut columns:      35840
stock columns:    86363
removed volume: 414.91 mm³
remaining:     8796.12 mm³
```

## Ball

```text
cells:            147748
cut columns:      86040
stock columns:    61708
removed volume: 546.74 mm³
remaining:    11143.78 mm³
```

## Check

```text
PASS  volume_conserved
PASS  continuous_top
PASS  top_within_stock
PASS  no_removed_volume_below_path
```

Il V-bit mostra una V continua; la ball mostra una superficie sferica continua.
Le facce sono triangolate, ma non sono più gradini Z. Il bordo del taglio è
l'iso-contorno della superficie Z, non un bordo di cella: per questo non ci
sono più dentellature XY visibili.
