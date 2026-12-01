# Tool lifecycle registry

Registro locale degli utensili: **ID fisico**, storico utilizzo, usura,
manutenzione e raccomandazione di sostituzione.

## Modello dati

Due livelli distinti:

```text
ToolModel   → catalogo: geometria, coating, vita nominale, costo
Tool        → esemplare fisico: ID/QR, posizione, acquisto, stato
ToolUsage   → intervallo di taglio attribuito a un Tool
ToolEvent   → regrind, replace, retire, breakage
ToolMeasurement → VB / usura misurata
```

Questo evita l’errore comune di confondere “il modello di fresa” con “quella
specifica fresa fisica”. Lo stesso modello può avere più esemplari:

```text
o_flute_2mm   (modello)
├── T-0001    (esemplare 1)
├── T-0002    (esemplare 2)
└── T-0003    (esemplare 3)
```

L’ID fisico può essere stampato come QR/etichetta e incollato sul contenitore
dell’utensile. `label`, `serial` e `location` aiutano a ritrovarlo.

## Capability fields (per il CAM)

Il modello utensile include ora i campi che il toolpath engine deve rispettare:

- `flute_length_mm`, `stickout_mm`;
- `center_cutting`, `plunge_capable`, `ramp_capable`, `helix_capable`;
- `max_ramp_angle_deg`;
- `max_axial_engagement_mm`, `max_radial_engagement_mm`;
- `chip_evacuation`.

Esempio:

```bat
antcam-tool add-model ^
  --id o_flute_2mm --name "O-flute" --kind o_flute ^
  --diameter 2 --flutes 1 ^
  --flute-length 12 --stickout 18 ^
  --ramp-capable --helix-capable --max-ramp-angle 8 ^
  --chip-evacuation excellent ^
  --life-min 120
```

I default sono conservativi: un modello che non dichiara `center-cutting` non
può fare plunge verticale. `ToolAsset.from_registry(store, tool_id)` unisce
automaticamente geometria, capability e usura corrente.

## Cosa viene registrato

Per ogni uso:

- `tool_id`, `job_id`, `operation_id`, `material_id`, `machine_id`;
- tempo di taglio e tempo mandrino;
- lunghezza tagliata, volume rimosso;
- rpm, feed, ae, ap;
- cooling;
- severità calcolata;
- incremento di usura.

Il modello di usura combina:

```text
wear_increment = normalized_usage
               × material_factor
               × operation_factor
               × engagement_factor
               / coating_factor
               / cooling_factor
```

`normalized_usage` è il massimo tra:

```text
cut_time / nominal_life_min
cut_length / nominal_life_mm
removed_volume / nominal_life_mm3
```

Quindi puoi dichiarare la vita in minuti, millimetri o volume. Se dichiari più
basi, il modello usa la più conservativa.

Fattori iniziali:

- materiale: MDF 1.5, plywood 1.3, alluminio 7075 1.15, alluminio 6061 1.0,
  legno 0.7–0.9, plastica 0.8–1.0;
- operazione: slot 1.3, roughing 1.2, adaptive/pocket 1.0, profile 0.9,
  finishing 0.7;
- coating: TiAlN 0.70, ZrN 0.80, DLC 0.75, diamond 0.60, uncoated 1.0;
- cooling: flood 0.90, mist 0.95, air 1.0, none 1.15.

Sono euristiche **calibrabili**, non una legge fisica.

## Soglie

| Wear score | Stato | Azione |
|---|---|---|
| < 0.70 | `active` | ok |
| 0.70–0.85 | `monitor` | controllare, pianificare sostituzione |
| 0.85–1.00 | `replace_soon` | preparare un ricambio |
| ≥ 1.00 | `replace` | sostituire / retirare |
| — | `retired` / `broken` | fuori servizio |

La misura VB può forzare lo stato:

```text
wear_score = max(computed_wear, measured_VB / VB_limit)
```

## CLI

```bat
uv run --project src\antcam_rc4 antcam-tool init

uv run --project src\antcam_rc4 antcam-tool add-model ^
  --id o_flute_2mm --name "2 mm O-flute" --kind o_flute ^
  --diameter 2 --flutes 1 --coating dlc ^
  --life-min 120 --vb-limit 0.3 --regrindable --max-regrinds 2

uv run --project src\antcam_rc4 antcam-tool add-tool ^
  --id T-0001 --model o_flute_2mm --label "O-flute #1"

uv run --project src\antcam_rc4 antcam-tool log-use ^
  --tool T-0001 --job J-2026-001 --operation slot ^
  --material acrylic --machine hobby_150w ^
  --cut-time-min 12 --cut-length-mm 800 ^
  --ae 2 --ap 1 --cooling air

uv run --project src\antcam_rc4 antcam-tool recommend --all
uv run --project src\antcam_rc4 antcam-tool measure --tool T-0001 --vb 0.22
uv run --project src\antcam_rc4 antcam-tool export --out tools.csv
```

Output esempio:

```text
T-0001  monitor  wear=73.3%  remaining=26.7%  cut_h=0.20
        measured VB 0.220 mm / limit 0.300 mm
```

## Integrazione con il calcolatore

`ToolStore.log_cut_result(...)` accetta un `CutResult` del calcolatore e usa
automaticamente rpm/feed/ae/ap:

```python
from antcam_rc4.calculators import calculate
from antcam_rc4.tooling import ToolStore

result = calculate(tool, material, machine, operation, vc_m_min=250, fz_mm_tooth=0.02)
with ToolStore("tools.db") as store:
    store.log_cut_result(
        "T-0001",
        result,
        cut_time_s=720.0,
        cut_length_mm=800.0,
        removed_volume_mm3=500.0,
        job_id="J-2026-001",
        material_id="acrylic",
        machine_id="hobby_150w",
        cooling_id="air",
    )
    print(store.recommendation("T-0001"))
```

Tempo e lunghezza devono venire dal job reale o dal simulatore, non dal
calcolatore: il calcolatore fornisce il punto operativo (rpm/feed/engagement),
non la durata.

## Regrind e sostituzione

Dopo una regrind:

```bat
antcam-tool regrind --tool T-0001 --new-diameter 1.95 --note "resharpened"
```

L’evento crea un nuovo **epoch**: l’usura precedente non conta più, il diametro
viene aggiornato, `regrind_count` incrementa. Se il modello non è regrindable o
ha raggiunto `max_regrinds`, l’operazione viene rifiutata.

Per ritirare o sostituire:

```bat
antcam-tool event --tool T-0001 --kind retire --note "VB limit reached"
antcam-tool event --tool T-0002 --kind breakage --note "snapped in slot"
```

## Limiti e sicurezza

- Il modello è **euristico**: va calibrato con VB misurato e prove reali.
- Non include runout, vibrazioni, temperatura, forza misurata o sensori.
- La vita nominale deve venire dal costruttore o da prove, non da un’ipotesi.
- Un utensile `replace_soon` non è “sicuro”: è solo una pianificazione.
- La sostituzione è una raccomandazione, non un blocco automatico.
- Il DB è locale (`~/.antcam/tools.db`) e non viene inviato da nessuna parte.

## Prossimi passi

1. QR/etichetta con ID fisico.
2. Import automatico dei risultati del calcolatore/simulatore.
3. Calibrazione dei fattori con VB misurato.
4. Dashboard usura e costi.
5. Collegamento al decision layer AI: “usa T-0003, T-0001 è a 87%”.
