# STEP di test

| File | Origine |
|---|---|
| `bottle_opener.step`, `flange.step`, `mounting_spider.step`, `planar_surf.stp` | pezzi reali del corpus AntCAM (ex `antcam_rc2/tests/data`) |
| `synthetic/*.step` | pezzi sintetici generati da `tools/make_step_corpus.py` (descrizioni in `synthetic/manifest.json`) |

Altri corpus usati dai test del kernel Rust: `kernel/tests/step-conformance/` (CC0) e
`kernel/tests/step-regressions/`.

I test non generano geometria a runtime: per aggiungere un pezzo sintetico estendi `PARTS` in
`tools/make_step_corpus.py` e rigenera con `uv run --with cadquery-ocp python tools/make_step_corpus.py`.
