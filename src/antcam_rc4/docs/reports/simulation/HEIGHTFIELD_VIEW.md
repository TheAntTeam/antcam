# Vista dell'heightfield — Fase A

> Contestualizza `docs/RESEARCH_SIMULATION.md` (Fase A): rendere l'heightfield visivamente "solido"
> senza cambiare rappresentazione, con le metriche che restano nel backend di verifica (ADR-002).

## Cosa è stato fatto

- `render.heightfield_to_mesh` produce una mesh **chiusa** con:
  - **normali lisce** sulla superficie superiore dal gradiente di `z` (i tagli curvi sfumano);
  - **pareti piatte** sui fianchi dello stock (anello esterno duplicato con normali orizzontali);
  - **fondo piatto** con normale `-Z`.
- **Passo 1 — pareti "fittizie"**: dove il gradiente è ripido (drop ≥ 1 mm/mm), la normale viene
  portata **orizzontale** invece che a pendenza dolce: il muro di una cella della tasca si ombreggia
  come una parete verticale. Niente parallax mapping: è una "normal snapping" deterministica e
  testabile.
- **Passo 2 — colore stock/cut**: colori **per vertice** (`RenderMesh.colors`): superficie intatta
  blu, superficie lavorata arancione. Il viewer li usa quando presenti (con fallback al colore
  uniforme), e gli array sono espansi attraverso i triangoli per il draw non indicizzato.
- **Passo 3 — ambient occlusion baked**: le celle che si trovano sotto un vicino più alto (pavimento
  di tasca vicino alle pareti) vengono scurite (`ao = 1 − 0.7·clip(shade/(2·res))`), moltiplicato nel
  colore del vertice.
- **Backend selezionabile** per il confronto: `antcam-sim-view --backend heightfield --demo pocket`,
  combo "Backend" nel pannello Simulation, `build_demo_timeline(backend_name=...)`.

## Verifiche

- `tests/test_simulation_timeline.py`: mesh chiusa per posizione, normali unitarie e orientate
  (`+Z` sul piano, orizzontali su pareti e celle ripide, `-Z` sul fondo), colori stock/cut corretti,
  `_mesh_vertices` espanso `(3·tri, 9)` con i colori attesi.
- `test_demo_timeline_with_heightfield_backend`: timeline con `HeightfieldSnapshot`, volume che cala,
  `make_scene` con normali e colori.
- Render offscreen/display senza errori GL; schermate a metà lavorazione
  `SIM_COMPARE_POCKET_smooth_columns.png` / `SIM_COMPARE_POCKET_heightfield.png` (dopo il passo 2 la
  distribuzione dei colori dei due backend è confrontabile).

## Limiti noti

- Il muro della tasca resta **geometricamente** una rampa di una cella: è solo l'ombreggiatura a
  farlo sembrare verticale. Pareti verticali *vere* richiedono la rappresentazione a colonne/dexel
  (Fase B della ricerca), non serve per il 2.5D.
- **SSAO a schermo vero** (depth + normal pass, fullscreen) non ancora implementato: l'AO attuale è
  "baked" nel colore, quindi non tiene conto del punto di vista. Sufficiente per la vista; da
  valutare se servirà fotorealismo.
- I colori stock/cut e l'AO sono calcolati sulla griglia di verifica: per griglie molto fini la
  vista va derivata da una griglia più rada (decimazione), come previsto dalla ricerca.
