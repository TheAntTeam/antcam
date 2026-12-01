# Heightfield preview — effetto grafico della Z-map 2.5D

![Heightfield preview](HEIGHTFIELD_PREVIEW.png)

Generato da:

```bash
cd src/antcam_rc4
.venv/bin/python tools/heightfield_preview.py
```

## Cosa mostra

Stesso stock 100×70×14 mm, risoluzione 0.4 mm:

- tasca rettangolare con flat 6 mm, profondità 6 mm;
- slot aperto con flat 6 mm, profondità 3 mm;
- gola con ball-nose 8 mm;
- incisione con V-bit 60°.

In alto:

- Z-map ad alta risoluzione;
- stessa simulazione a 1.2 mm per mostrare l’effetto “a gradoni”.

In basso:

- vista dall’alto con quota residua, curve di livello e tracce utensile;
- sezione longitudinale della tasca/slot;
- sezione perpendicolare di ball e V-bit.

Le linee bianche nella vista dall’alto sono i percorsi utensile, non gradini di
quota. Il preview non disegna pareti opache dello stock: mostra solo l’outline del
blocco per non nascondere le feature.

## Come si legge

La Z-map non è un voxel 3D. È una sola quota per cella XY:

```text
Z(x, y) = materiale residuo
```

Conseguenze grafiche:

- i fondi piatti restano piatti;
- le pareti verticali diventano salti di quota;
- a bassa risoluzione i salti sono gradoni;
- ad alta risoluzione i gradoni diventano piccoli ma non spariscono;
- non esistono sottosquadri o pareti multiple nella stessa XY.

## Resa finale prevista

Nel viewer OpenGL non useremo direttamente `plot_surface`. La stessa Z-map verrà convertita in:

- triangoli per la superficie superiore;
- pareti verticali di chiusura sul bordo stock e attorno alle feature;
- mesh di fondo;
- shading flat per la superficie tagliata;
- eventuale Z-exaggeration per la vista 3D.

Viste utili:

- 3D shaded con altezza reale;
- top view con heightmap colorata;
- sezione trasversale;
- overlay toolpath;
- overlay rest map.

La Z-map è quindi il dato di simulazione; la resa “a blocco solido” è un layer di
rendering costruito sopra.

## Limiti del preview

- è un prototipo Matplotlib, non il renderer del viewer;
- non mostra holder/spindle;
- non mostra collisioni;
- non è ancora il simulatore ottimizzato numpy della settimana 3;
- la bassa risoluzione è volutamente esagerata per rendere visibile il gradone.
