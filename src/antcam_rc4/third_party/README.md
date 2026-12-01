# third_party

## `solidcraft/`

Checkout di SolidCraft v0.22.1 usato dal binding PyO3. È ignorato da git:

```bat
git clone --depth 1 --branch v0.22.1 https://github.com/tangency-labs/solidcraft.git third_party\solidcraft
```

## `patches/`

Patch locali applicate al checkout. Sono versionate:

- `solidcraft-edge-circles.patch`: aggiunge `edge_circles()` batch al kernel
  (`surface_kind.rs`) e lo esporta da `lib.rs`. Trasforma il riconoscimento di
  tutti i cerchi da O(E²) a O(E).

Applicazione idempotente, da `src/antcam_rc4`:

```bat
python tools\apply_solidcraft_patches.py
```

Linux/macOS:

```bash
python3 tools/apply_solidcraft_patches.py
```
