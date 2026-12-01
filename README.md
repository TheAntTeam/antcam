# AntCAM

CAM per fresatura CNC pensato per hobbisti, con un livello decisionale AI esplicito:
**l'AI propone, il kernel geometrico calcola, il validatore decide, l'utente approva.**

* Created by **[The Ant Team](https://github.com/TheAntTeam)**
* Free software: MIT License (il kernel geometrico in `src/antcam_rc4/kernel/` è MIT OR Apache-2.0,
  vedi `kernel/PROVENANCE.md`)

## Stato

Il prodotto attivo è **AntCAM RC4** in [`src/antcam_rc4/`](src/antcam_rc4/README.md):

- import STEP e viewer OpenGL;
- kernel geometrico B-rep in Rust (in-tree, binding PyO3);
- feature recognition deterministica (fori, tasche, slot, contorni, boss, smussi);
- primitive toolpath tool-aware, simulazione materiale modulare;
- knowledge base, calcolatore feed/speed, registro utensili con usura.

Visione e direttive: [`CAM_VISION_REPORT.md`](src/antcam_rc4/docs/CAM_VISION_REPORT.md).
Piano corrente: [`PLAN_RC4_STABILIZATION.md`](src/antcam_rc4/docs/PLAN_RC4_STABILIZATION.md).

Le versioni precedenti (package `antcam`, RC1–RC3) sono in [`archive/`](archive/README.md) e non sono più mantenute.

## Avvio rapido

Requisiti: [uv](https://docs.astral.sh/uv/), Python 3.13, toolchain Rust ≥ 1.95.

```bash
cd src/antcam_rc4
uv sync                 # crea il venv e compila il kernel (prima volta: qualche minuto)
uv run antcam-rc4       # UI
uv run pytest           # test
```

## Struttura del repository

```text
src/antcam_rc4/   prodotto attivo (codice, kernel, test, documentazione)
archive/          versioni legacy, solo consultazione
.github/          CI (RC4)
AGENTS.md         istruzioni per gli agenti di sviluppo
```
