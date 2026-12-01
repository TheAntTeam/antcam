# AntCAM RC4 — STEP-first foundation

RC4 riparte da zero dal caso d'uso più importante: **aprire un file STEP e vederlo**.
Niente progetto, niente operazioni, niente toolpath: prima una base pulita e verificabile
su cui costruire il CAM.

## Cosa fa oggi

- Apre file `.step` / `.stp` da file dialog, drag & drop o argomento CLI.
- Import STEP e visualizzazione in viewport OpenGL 3.3.
- **Binding PyO3 del kernel SolidCraft** (`antcam_solidcraft`) con B-rep, mesh,
  `tri_face`, `faces()`, `edges()`, reader incrementale.
- **Feature recognition deterministica** (`features/`): facce planari, contorni,
  fori, tasche e slot con confidenza, evidenze e warning.
- **Knowledge base** locale con fonti, carte e ricerca FTS5 (`antcam-kb`).
- **Calcolatore parametrico** per tutti i tipi di bit, con export CSV (`antcam-calc`).
- **Registro utensili** con ID fisico, storico ore/lavoro, usura e raccomandazione
  di sostituzione (`antcam-tool`).
- **Simulazione materiale modulare** (`simulation/`): backend heightfield con
  profili flat/ball/bull/vbit/drill, rest map, engagement e collisioni base;
  il runner è indipendente dal backend.
- **Playback 3D nella UI principale**: tab `Simulation`, utensili demo, slider
  temporale e viewer OpenGL.

Il viewer RC4 usa ancora OCP per l'import: la migrazione a SolidCraft come kernel
unico è decisa (ADR-001) ed è in corso.

Il kernel geometrico è **codice AntCAM in-tree** (`kernel/`, derivato da SolidCraft v0.22.1,
vedi `kernel/PROVENANCE.md`): `uv sync` compila il binding `antcam_solidcraft` con maturin.
Serve una toolchain Rust ≥ 1.95.

## Avvio

```bash
cd src/antcam_rc4
uv sync            # crea il venv e compila il kernel (prima volta: qualche minuto)
uv run antcam-rc4
```

Oppure passando direttamente un file:

```bash
uv run antcam-rc4 path/to/part.step
```

## Controlli

| Azione | Comando |
|---|---|
| Apri STEP | `Ctrl+O` |
| Fit view | `F` |
| Orbita | drag sinistro |
| Pan | drag centrale o destro |
| Zoom | rotella |
| Reset vista | `R` |

## Struttura

```text
src/antcam_rc4/
├── src/antcam_rc4/
│   ├── step_import.py       # import STEP attuale (OCP)
│   ├── knowledge/           # fonti, carte, SQLite FTS5, CLI antcam-kb
│   ├── calculators/         # formule parametriche, preset, CSV, CLI antcam-calc
│   ├── features/            # feature recognition deterministica da topologia B-rep
│   ├── toolpath/            # capability, clearing, ordering, trocoidale, rest, finishing
│   ├── simulation/          # backend modulari: heightfield, futuri mesh/prismi
│   ├── tooling/             # registro utensili, usura, sostituzione, CLI antcam-tool
│   ├── ui/                  # camera, main window, viewer
│   └── __main__.py
├── kernel/                  # kernel geometrico Rust (workspace Cargo, ex SolidCraft)
│   ├── crates/kernel, geom  # B-rep, STEP, tessellazione, misure
│   ├── crates/py            # binding PyO3 `antcam_solidcraft`
│   ├── vendor/              # crate truck con fix locali
│   └── PROVENANCE.md        # origine, licenze, modifiche AntCAM
├── tools/                   # prototipi, preview, utility
├── docs/                    # analisi SolidCraft, ADR, benchmark, piani fase, preview
└── tests/
```

## Scelte tecniche

- **OCP 7/8 compatibile**: usa `TopoDS.Face_s` se presente, altrimenti `TopoDS.Face`.
- **Nessuna dipendenza dalla RC2/RC3**: import STEP e viewer sono autonomi.
- **Flat shading**: adatto a un CAD, evita normals smooth che arrotondano gli spigoli.
- **Thread di import**: un file STEP grande non blocca il loop Qt.

## Tool aggiuntivi

```bat
uv run --project src\antcam_rc4 antcam-kb import-seed
uv run --project src\antcam_rc4 antcam-kb search "Kienzle power" --access free

uv run --project src\antcam_rc4 antcam-calc list tools
uv run --project src\antcam_rc4 antcam-calc calc --tool o_flute_2mm --material acrylic --operation slot --vc 250 --fz 0.02
uv run --project src\antcam_rc4 antcam-calc sheet --out machining_worksheet.csv

uv run --project src\antcam_rc4 antcam-tool init
uv run --project src\antcam_rc4 antcam-tool recommend --all

uv run --project src\antcam_rc4 antcam-sim demo --out simulation_demo.json --png simulation_demo.png
```

## Prossimi passi

Vedi `docs/PLAN_RC4_STABILIZATION.md` (piano corrente) e `docs/STATUS.md` (stato dei moduli):

1. Kernel unico: viewer sul kernel in-tree, feature in UI, rimozione OCP.
2. Consolidamento della simulazione (ADR-002).
3. Walking skeleton: STEP → feature → toolpath → simulazione → G-code validato.
4. Collegare knowledge base e calcolatore al decision layer AI.
