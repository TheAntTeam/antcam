# Benchmark dei backend di simulazione

> Registrato il 2026-12-01 per ADR-002 (fase 4 di `PLAN_RC4_STABILIZATION.md`).
> Generato con `tools/simulation_backend_bench.py` (Linux x86_64, Python 3.13, single thread).

## Lettura

- **heightfield**: 10–100× più veloce degli altri; errore ≤ 1,2% a 0,25 mm e ≤ 1,1% a 0,10 mm su
  tutti i job, **incluse rampe e forature** (mosse 3D). Memoria piccola e prevedibile.
- **smooth_columns**: il più accurato sui job a Z costante con utensile piatto e ball (≈0,1%) e il
  migliore visivamente, ma **sbaglia le mosse 3D**: una sola quota per mossa (rampa +55%, foratura
  +14%) e sottostima il V-bit (−2,7%). Setup che richiede tutte le mosse in anticipo; timeline
  10–200× più lenta dell'heightfield.
- **prism_mesh**: errato (tasca −50%, V-bit +14%, ball +7%) e 100–1.000× più lento; con il job
  ball servono ~95 s per una simulazione. Spostato in `experimental`.

## Dati

Stock 60×40×10 mm. Tempi in secondi; errore volume rispetto al riferimento; memoria = picco Python/numpy (tracemalloc); timeline = playback a passo 2 mm.

| Job | Backend | Setup s | Run s | Volume mm³ | Errore | Elementi | Picco MB | Timeline s (frame) | Deterministico |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| **pocket** | riferimento | | | 1,983.1 | | | | | |
| pocket | heightfield 0.25 | 0.001 | 0.046 | 1,959.0 | -1.21% | 38,400 | 1.0 | 0.03 (105) | sì |
| pocket | heightfield 0.10 | 0.004 | 0.279 | 1,985.0 | +0.09% | 240,000 | 6.5 | 0.13 (105) | sì |
| pocket | smooth_columns | 0.576 | 0.676 | 1,982.9 | -0.01% | 8,596 | 13.2 | 2.81 (105) | sì |
| pocket | prism_mesh | 2.540 | 18.099 | 991.4 | -50.01% | 99,812 | n.m. | n.m. (0) | n.m. |
| **vbit** | riferimento | | | 365.7 | | | | | |
| vbit | heightfield 0.25 | 0.000 | 0.045 | 365.6 | -0.02% | 38,400 | 1.0 | 0.01 (61) | sì |
| vbit | heightfield 0.10 | 0.001 | 0.283 | 365.7 | +0.00% | 240,000 | 6.5 | 0.05 (61) | sì |
| vbit | smooth_columns | 0.944 | 0.513 | 355.7 | -2.73% | 5,240 | 8.8 | 1.03 (61) | sì |
| vbit | prism_mesh | 4.320 | 28.254 | 417.2 | +14.09% | 134,794 | n.m. | n.m. (0) | n.m. |
| **ball** | riferimento | | | 803.3 | | | | | |
| ball | heightfield 0.25 | 0.000 | 0.048 | 803.4 | +0.01% | 38,400 | 1.0 | 0.04 (161) | sì |
| ball | heightfield 0.10 | 0.001 | 0.291 | 803.3 | -0.00% | 240,000 | 6.5 | 0.25 (161) | sì |
| ball | smooth_columns | 0.978 | 1.939 | 802.5 | -0.11% | 11,416 | 19.3 | 8.89 (161) | sì |
| ball | prism_mesh | 8.089 | 84.942 | 856.6 | +6.62% | 421,930 | n.m. | n.m. (0) | n.m. |
| **ramp** | riferimento | | | 259.1 | | | | | |
| ramp | heightfield 0.25 | 0.000 | 0.049 | 246.3 | -4.95% | 38,400 | 1.0 | 0.01 (22) | sì |
| ramp | heightfield 0.10 | 0.001 | 0.301 | 261.7 | +1.00% | 240,000 | 6.5 | 0.03 (22) | sì |
| ramp | smooth_columns | 0.176 | 0.170 | 403.1 | +55.54% | 3,191 | 4.6 | 0.37 (22) | sì |
| ramp | prism_mesh | 0.767 | 2.305 | 403.1 | +55.54% | 43,452 | 30.7 | 24.82 (22) | sì |
| **drill** | riferimento | | | 229.2 | | | | | |
| drill | heightfield 0.25 | 0.001 | 0.052 | 226.9 | -1.02% | 38,400 | 1.0 | 0.03 (19) | sì |
| drill | heightfield 0.10 | 0.002 | 0.305 | 231.8 | +1.11% | 240,000 | 6.5 | 0.11 (19) | sì |
| drill | smooth_columns | 0.106 | 0.083 | 261.5 | +14.06% | 1,464 | 2.2 | 0.12 (19) | sì |
| drill | prism_mesh | 0.665 | 6.111 | 239.4 | +4.44% | 41,160 | 28.0 | 21.75 (19) | sì |

n.m. = non misurato: il backend supera 20 s per una singola simulazione; memoria, determinismo e timeline richiedono `--full-slow`.
