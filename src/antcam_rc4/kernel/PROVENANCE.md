# Provenienza del kernel geometrico

Il kernel geometrico di AntCAM (`src/antcam_rc4/kernel/`) **nasce da SolidCraft** ed è da questo
punto in poi **codice AntCAM**, mantenuto in questo repository. Non esiste sincronizzazione
automatica con il progetto d'origine (decisione D3, `docs/PLAN_RC4_STABILIZATION.md`).

## Origine

| Voce | Valore |
|---|---|
| Progetto | SolidCraft — <https://github.com/tangency-labs/solidcraft> (manifest: `bherbruck/solidcraft`) |
| Versione | `v0.22.1` |
| Commit | `72ad6383ef7f7b6dae73cf8c81324ca60f81f9a2` |
| Licenza | MIT OR Apache-2.0 (`LICENSE-MIT`, `LICENSE-APACHE`, `NOTICE`) |
| Copyright | © 2026 SolidCraft contributors |

## Contenuto importato (byte-identico all'origine nel commit di import)

| Percorso | Origine | Licenza |
|---|---|---|
| `crates/kernel/` | `solidcraft-kernel` | MIT OR Apache-2.0 |
| `crates/geom/` | `solidcraft-geom` | MIT OR Apache-2.0 |
| `vendor/truck-geometry/`, `vendor/truck-shapeops/`, `vendor/truck-stepio/`, `vendor/truck-meshalgo/` | crate [truck](https://github.com/ricosjp/truck) con modifiche SolidCraft (`vendor/README.md`) | Apache-2.0, © RICOS Co. Ltd. |
| `vendor/matext4cgmath/` | crate `matext4cgmath` (truck) con modifiche SolidCraft | Apache-2.0, © RICOS Co. Ltd. |
| `tests/step-conformance/` | corpus [step-conformance](https://github.com/dan335/step-conformance) (`96f30bb`) | CC0-1.0 |
| `tests/step-regressions/` | file STEP di regressione SolidCraft | MIT OR Apache-2.0 |
| `LICENSE-MIT`, `LICENSE-APACHE`, `NOTICE`, `Cargo.toml`, `Cargo.lock` | root del workspace SolidCraft | MIT OR Apache-2.0 |

Codice originale AntCAM (non derivato): `crates/py/` (binding PyO3), `PROVENANCE.md`,
`THIRD-PARTY.md`.

Non importati: applicazioni, UI, rendering, GPU, documento, MCP, asset e tutti gli altri crate
SolidCraft; il vendor `egui-wgpu`. Le dipendenze da crates.io (es. `truck-modeling`,
`truck-topology`, `truck-polymesh`, `spade`, `rayon`) restano dipendenze esterne con versione
bloccata in `Cargo.lock`.

## Modifiche AntCAM

Le modifiche ai file d'origine sono marcate nel sorgente con commenti `AntCAM:` (stessa convenzione
`SolidCraft:` usata upstream per il vendor truck) ed elencate qui.

| Data | File | Modifica |
|---|---|---|
| 2026-12-01 | `Cargo.toml`, `Cargo.lock` | workspace ridotto a `kernel`, `geom`, `py`; dipendenze e profili limitati a questi crate |
| 2026-12-01 | `crates/kernel/src/surface_kind.rs`, `crates/kernel/src/lib.rs` | `edge_circles()` batch esportata (riconoscimento cerchi O(E) invece di O(E²)); ex patch `solidcraft-edge-circles.patch` |

## Obblighi di licenza

- Conservare `LICENSE-MIT`, `LICENSE-APACHE`, `NOTICE` e le licenze dei crate in `vendor/`.
- Conservare le note di copyright nei sorgenti.
- Marcare i file modificati e registrarli nella tabella sopra (Apache-2.0 §4b).
- Le distribuzioni binarie (wheel) devono includere le licenze delle dipendenze Rust
  (elenco generato in `THIRD-PARTY.md`).

## Porting di fix dall'origine

Eventuali correzioni pubblicate da SolidCraft o truck dopo `v0.22.1` si portano a mano, una per
commit, annotando qui commit d'origine e motivazione.
