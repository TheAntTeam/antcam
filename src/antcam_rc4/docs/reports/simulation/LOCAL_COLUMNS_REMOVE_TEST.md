# Direct column removal + XY clipping of touched columns

![OpenGL column removal](LOCAL_COLUMNS_GL_TEST.png)

## Regola

- colonna completamente dentro il tool → rimossa;
- colonna solo lambita → footprint XY tagliato sul bordo del tool, top/bottom/pareti mantenuti;
- colonna non toccata → invariata;
- niente shell.

## Setup

- local corridor 2.5D;
- flat tool R3;
- materiale locale da Z=6 a Z=10;
- toolpath Z=6;
- rendering OpenGL, non Matplotlib 3D.

## Risultato

```text
all columns:        672
removed columns:    316
touched columns:    160
clipped pieces:     160
untouched columns:  196

removed volume:   2368.92 mm³
remaining volume: 2307.29 mm³
```

## Check

```text
PASS  removed_fully_inside
PASS  clipped_outside_tool
PASS  touched_kept
PASS  volume_conserved
```

Il nero al centro è l’area fuori dal corridoio locale, non una superficie
mancante. Il floor cap delle colonne rimosse è grigio.

## Rigenerazione

```bash
cd src/antcam_rc4
QT_QPA_PLATFORM=xcb .venv/bin/python tools/prototypes/columns_gl_check.py
```
