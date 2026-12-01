# Layer-Z reference — ball nose

![Layered Z test](PLANAR_ZLAYERS_TEST.png)

## Esecuzione

```bash
cd src/antcam_rc4
.venv/bin/python tools/prototypes/layered_z_test.py
```

## Setup

- stock 80 × 60 × 10 mm;
- path pocket rettangolare;
- ball Ø6 mm;
- tip Z = 8.5 mm;
- layer Z da 0.5 mm;
- stessa mesh XY non conforme per tutti i layer;
- refine 1.25 mm vicino al path.

## Logica

Per ogni layer:

```text
se layer_top <= tip_z:
    nessun taglio
altrimenti:
    R_eff = raggio dove tool.bottom_z(tip_z, r) <= layer_top
    swept = path.buffer(R_eff)
    celle completamente coperte → rimosse
    celle parziali → difference(swept) + triangolazione
```

## Risultato

```text
layer 8.50–9.00:  R_eff=1.66  removed=156  partial=160
layer 9.00–9.50:  R_eff=2.24  removed=160  partial=160
layer 9.50–10.00: R_eff=2.60  removed=308  partial=160
```

Check:

```text
PASS no_remaining_inside_swept
PASS below_tip_untouched
PASS area_conserved
```

Il JSON completo è in `PLANAR_ZLAYERS_TEST.json`.
