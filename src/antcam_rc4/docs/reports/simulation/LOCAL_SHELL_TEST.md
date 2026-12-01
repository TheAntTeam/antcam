# Local shell closure — 2.5D columns

![Local shell](LOCAL_SHELL_TEST.png)

## Esecuzione

```bash
cd src/antcam_rc4
.venv/bin/python tools/prototypes/local_shell_test.py
```

## Modello

Shell chiusa attorno alle colonne locali:

- top face per colonna;
- bottom face per colonna;
- pareti laterali per ogni colonna;
- niente edge liberi;
- volume coerente con le colonne.

## Risultato

```text
faces:        2792
top faces:     832
bottom faces:  832
side faces:   1128
top area:    1169.05 mm²
side area:  13522.14 mm²
volume:     11127.66 mm³
closed:      True
manifold:    False
```

`manifold=False` perché alcune facce interne parziali/T-junction sono ancora
presenti. Non ci sono edge liberi; la rimozione fine delle facce interne è il
passo successivo.

## Check

```text
PASS  top_area_matches_mesh
PASS  bottom_area_matches_mesh
PASS  no_free_edges
PASS  volume_matches_columns
PASS  has_side_walls
```
