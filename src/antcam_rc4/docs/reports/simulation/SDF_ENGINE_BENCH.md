# Motore SDF su GPU — valutazione quantitativa

> Generato da `tools/sdf_engine_bench.py` (piano: `docs/PLAN_SDF_NEXT.md` §2). Non modificare a mano: rilancia lo strumento.

## 0. Ambiente

| Voce | Valore |
|---|---|
| Data | 2026-12-05 |
| GPU | AMD Radeon 760M Graphics (radeonsi, phoenix, ACO, DRM 3.64, 7.0.0-44-generic) (AMD) |
| OpenGL | 4.6 (Compatibility Profile) Mesa 26.0.8-1ubuntu0.3 |
| Driver / OS | Linux-7.0.0-44-generic-x86_64-with-glibc2.43 |
| Finestra | 1180×760 px |
| Readback delle sonde | righe dall'alto: flip applicato in lettura |

## 1. Scalabilità

Tasca `pocket` (utensile flat Ø3.175 mm, 208 primitive), finestra 1180×760, stessa inquadratura per tutte le risoluzioni.

| Risoluzione | Voxel | Memoria GPU | Carving | Frame | Frame (Mpixel/s) |
|---|---:|---:|---:|---:|---:|
| 0.200 mm | 3.3 M | 13 MB | 5.6 ms | 0.04 ms | 22566 |
| 0.150 mm | 7.8 M | 31 MB | 11.4 ms | 0.03 ms | 26250 |
| 0.100 mm | 25.4 M | 102 MB | 20.7 ms | 0.04 ms | 25150 |
| 0.075 mm | 59.7 M | 239 MB | 34.2 ms | 0.04 ms | 24655 |

## 2. Errore dell'iso-superficie vs riferimento analitico

Passata singola a Z costante (`y = 20`, `x` 8 → 32 mm, punta a 5 mm) su stock 40×40×10 mm: tasca da 5 mm, più profonda del corpo di ball/bull/drill, così una superficie che 'chiude' la tasca viene misurata come errore. Riferimento esatto `simulation/analytic.surface_z`, 96×96 colonne (passo 0,42 mm) sulla superficie lavorata.

| Tipo | Risoluzione | Colonne | max | RMS | max (voxel) | RMS (voxel) |
|---|---:|---:|---:|---:|---:|---:|
| flat | 0.150 mm | 506 | 75.4 µm | 3.6 µm | 0.50 | 0.02 |
| ball | 0.150 mm | 968 | 12.0 µm | 2.2 µm | 0.08 | 0.01 |
| bull | 0.150 mm | 968 | 20.2 µm | 1.9 µm | 0.13 | 0.01 |
| vbit | 0.150 mm | 959 | 12.6 µm | 1.2 µm | 0.08 | 0.01 |
| drill | 0.150 mm | 968 | 51.4 µm | 5.9 µm | 0.34 | 0.04 |
| flat | 0.075 mm | 506 | 18.2 µm | 1.0 µm | 0.24 | 0.01 |
| ball | 0.075 mm | 968 | 4.5 µm | 1.0 µm | 0.06 | 0.01 |
| bull | 0.075 mm | 968 | 4.8 µm | 0.7 µm | 0.06 | 0.01 |
| vbit | 0.075 mm | 959 | 14.2 µm | 0.5 µm | 0.19 | 0.01 |
| drill | 0.075 mm | 968 | 23.8 µm | 1.5 µm | 0.32 | 0.02 |

## 3. Costo dello sphere tracing

Modalità debug 7: campioni per pixel (media e p95 sui soli pixel che colpiscono la superficie) e percentuale di pixel con hit, alla risoluzione indicata.

| Demo | Risoluzione | Primitive | Hit | Campioni medi | p95 |
|---|---:|---:|---:|---:|---:|
| pocket | 0.150 mm | 208 | 14.6 % | 7.8 | 20.1 |
| vbit | 0.150 mm | 120 | 14.6 % | 6.7 | 8.0 |
| ball | 0.150 mm | 320 | 14.6 % | 7.3 | 12.0 |
| bull | 0.150 mm | 208 | 14.6 % | 7.7 | 16.1 |
| drill | 0.150 mm | 6 | 14.6 % | 6.5 | 8.0 |
| pocket | 0.075 mm | 208 | 14.6 % | 8.1 | 22.1 |
| vbit | 0.075 mm | 120 | 14.6 % | 6.9 | 8.0 |
| ball | 0.075 mm | 320 | 14.6 % | 7.7 | 12.0 |
| bull | 0.075 mm | 208 | 14.6 % | 8.0 | 18.1 |
| drill | 0.075 mm | 6 | 14.6 % | 6.7 | 8.0 |

## 4. Robustezza

Per ogni caso: carve completa a 0,15 mm, poi 64×64 colonne di superficie (passo 0,25 mm) per contare i buchi del campo, e una sonda per ogni quota attesa. Le quote attese sono calcolate a mano dal profilo dell'utensile: `analytic.surface_z` non vale qui, modella solo passate a Z costante (una foratura ha la punta alla fine della mossa, non all'inizio).

| Caso | Colonne | NaN | (punto) atteso | GPU | esito |
|---|---:|---:|---|---:|---|
| mossa a lunghezza zero (scartata) + foratura + passata | 4096 | 0 | (5, 5) 4.00 → 4.000; (4, 12) 7.00 → 7.000; (10, 10) 10.00 → 10.000 | 0.000 mm (tol 0.15) | OK |
| un solo timbro (foratura con ball Ø6) | 4096 | 0 | (10, 10) 6.00 → 6.014; (10, 16) 10.00 → 10.000 | 0.014 mm (tol 0.30) | OK |
| utensile più largo della feature (ball Ø12 su tacca 4 mm) | 4096 | 0 | (10, 10) 8.00 → 8.007; (10, 12) 8.34 → 8.344; (10, 17) 10.00 → 10.000 | 0.007 mm (tol 0.30) | OK |
| tasca più profonda del corpo utensile (bull Ø6 r1.5, 6 mm) | 4096 | 0 | (10, 6) 4.00 → 4.000; (10, 10) 4.00 → 4.000; (10, 16) 4.09 → 4.088; (2, 2) 10.00 → 10.000 | 0.002 mm (tol 0.30) | OK |
| percorso sul bordo della griglia | 4096 | 0 | (10, 0.4) 6.00 → 6.000; (0.4, 10) 6.00 → 6.000; (19.6, 19.6) 10.00 → 10.000 | 0.000 mm (tol 0.15) | OK |
| rientro nella stessa tasca (2 passate vs 1) | 4096 | 0 | 0.0000 mm | OK |
