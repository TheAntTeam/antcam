# Z-refined local columns — V-bit and ball end

## V-bit

![V-bit Z test](LOCAL_COLUMNS_VBIT_Z_TEST.png)

```text
Z levels:       6, 6.5, 7, 7.5, 8, 8.5, 9, 9.5, 10
kept columns:   5390
removed pieces: 1398
touched sources: 228
removed volume: 480.32 mm³
remaining:     8730.71 mm³
```

## Ball end

![Ball Z test](LOCAL_COLUMNS_BALL_Z_TEST.png)

```text
Z levels:       8.5, 9, 9.5, 10
kept columns:   2064
removed pieces: 1104
touched sources: 468
removed volume: 643.01 mm³
remaining:     11047.51 mm³
```

## Check

```text
PASS  z_plane_at_path
PASS  refined_above
PASS  volume_conserved
PASS  removed_above_path
PASS  clipped_outside_tool
```

Il clip XY dei pezzi lambiti usa il raggio efficace del profilo a quel layer,
non il raggio massimo dell’utensile.

## Rigenerazione

```bash
cd src/antcam_rc4
QT_QPA_PLATFORM=xcb .venv/bin/python tools/prototypes/z_columns_profiles_test.py --profile vbit
QT_QPA_PLATFORM=xcb .venv/bin/python tools/prototypes/z_columns_profiles_test.py --profile ball
```
