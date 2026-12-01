# Vista dell'heightfield — Fase A (primo passo)

> Contestualizza `docs/RESEARCH_SIMULATION.md` (Fase A): rendere l'heightfield visivamente "solido"
> senza cambiare rappresentazione, con le metriche che restano nel backend di verifica (ADR-002).

## Cosa è stato fatto

- `render.heightfield_to_mesh` ora produce una mesh **chiusa** con:
  - **normali lisce** sulla superficie superiore, calcolate dal gradiente di `z` (i tagli curvi di
    ball/V-bit sfumano invece di mostrare faccette);
  - **pareti piatte** sui fianchi dello stock: i vertici dell'anello esterno sono duplicati alla
    piega con normali orizzontali verso l'esterno, così lo spigolo resta netto;
  - **fondo piatto** con normale `-Z` (anello separato).
- `RenderMesh.normals` (opzionale): quando presenti, il viewer usa le normali per-vertice invece
  delle normali piatte per faccia (`simulation_viewer._mesh_vertices`).
- **Backend selezionabile** per il confronto:
  - `antcam-sim-view --backend heightfield --demo pocket` (CLI);
  - combo "Backend" nel pannello Simulation della UI principale;
  - `build_demo_timeline(backend_name=...)`.

## Verifiche

- `tests/test_simulation_timeline.py`: mesh chiusa per posizione (ogni spigolo ha il suo gemello),
  normali unitarie, normali `+Z` sul piano, orizzontali sulle pareti, `-Z` sul fondo.
- `test_demo_timeline_with_heightfield_backend`: timeline con `HeightfieldSnapshot`, volume che
  cala, `make_scene` con normali.
- Render offscreen/display senza errori GL (schermate: `SIM_COMPARE_POCKET_smooth_columns.png` e
  `SIM_COMPARE_POCKET_heightfield.png`, metà lavorazione).

## Limiti noti (prossimi passi della Fase A)

- Le pareti interne di una tasca restano la rampa di una cella della Z-map: la superficie è liscia
  ma il muro è inclinato di una cella. Il prossimo passo è renderizzarlo "a parete" (parallax/steep
  mapping nel fragment shader) o raffinare la mesh ai bordi netti.
- Colore uniforme: la vista `smooth_columns` distingue stock (blu) e superficie tagliata (arancio);
  per l'heightfield va aggiunta la stessa distinzione (colore per vertice o seconda mesh).
- SSAO/HBAO e normal map a schermo non ancora implementati: sono il secondo passo della Fase A.
