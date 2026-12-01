# Parametric machining calculator

Calcolatore deterministico per parametri di taglio, forza, potenza, MRR,
scallop e vita utensile. Non è un foglio statico: è un motore parametrico che
genera anche un CSV apribile in Excel.

## Formule

```text
n   = 1000 * Vc / (pi * D)          rpm
fz  = vf / (z * n)                  mm/tooth
hm  ~= fz * sin(engagement_angle)   mm (massimo, geometria semplificata)
Fc  = kc * b * h^(1 - mc)           N (Kienzle semplificato)
P   = Fc * vc / 60000               kW (vc in m/min)
h   ~= ae^2 / (8R)                  mm (scallop sfera/bull)
v * T^n = C                         Taylor (sensibilità, non garanzia)
```

Dove `b` è la profondità assiale `ap` e `h` è `hm`. È un modello ortogonale
semplificato: per forze di fresatura accurate servono modelli tipo Altintas,
dinamica e runout.

## Tipi di bit supportati

| Tipo | Geometria usata |
|---|---|
| `flat` | diametro nominale |
| `o_flute` | diametro nominale, 1 tagliente |
| `compression` | diametro nominale, 2 taglienti |
| `ball` | diametro effettivo a profondità; scallop con R = D/2 |
| `bull` | diametro nominale; scallop con corner radius |
| `vbit` | diametro effettivo = 2·ap·tan(angolo/2) + punta |
| `drill` | feed per giro, forza semplificata |
| `t_slot` | diametro nominale (geometria neck/head da raffinare) |
| `thread_mill` | diametro nominale (passo da raffinare) |

`flat`, `o_flute`, `compression`, `ball`, `bull`, `vbit`, `drill` hanno preset.
Gli altri si usano con `--tool-kind` e `--diameter`.

## Uso

```bat
uv run --project src\antcam_rc4 antcam-calc list tools
uv run --project src\antcam_rc4 antcam-calc list materials

uv run --project src\antcam_rc4 antcam-calc calc ^
  --tool o_flute_2mm --material acrylic --operation slot ^
  --vc 250 --fz 0.02

uv run --project src\antcam_rc4 antcam-calc calc ^
  --tool ball_3_175_2f --material aluminum_6061 --operation finish_ball ^
  --vc 300 --fz 0.015 --scallop 0.01

uv run --project src\antcam_rc4 antcam-calc calc ^
  --tool flat_3_175_2f --material aluminum_6061 --operation adaptive ^
  --vc 300 --target-hm 0.02 --ae 0.5 --ap 2 --json
```

Custom tool:

```bat
antcam-calc calc --tool-kind flat --diameter 4 --flutes 2 ^
  --material wood_hard --operation pocket --vc 250 --fz 0.03
```

## Foglio CSV parametrico

Genera una matrice di combinazioni:

```bat
uv run --project src\antcam_rc4 antcam-calc sheet --out machining_worksheet.csv
```

Default: 6 utensili × 5 materiali × 7 operazioni × 3 Vc × 3 fz = 1890 righe.

Personalizza:

```bat
antcam-calc sheet ^
  --tools o_flute_2mm,o_flute_3_175,flat_3_175_2f,ball_3_175_2f ^
  --materials wood_soft,mdf,acrylic,pom,aluminum_6061 ^
  --operations slot,profile,pocket,adaptive,finish_ball ^
  --vc 150,300,450 --fz 0.01,0.02,0.03 ^
  --out my_worksheet.csv
```

Colonne principali:

```text
tool_id, tool_kind, diameter_mm, flutes,
material_id, material_family, operation_id,
vc_requested_m_min, rpm, feed_mm_min, fz_mm_tooth, hm_max_mm,
ae_mm, ap_mm, effective_diameter_mm,
fc_n, power_w, power_ok, mrr_mm3_min,
scallop_mm, taylor_life_min, deflection_mm, warnings
```

## Preset

`presets.py` contiene:

- `hobby_150w`: 150 W, 13.000 rpm, 1000 mm/min, margine potenza 80%;
- `hobby_500w`: 500 W, 24.000 rpm, 3000 mm/min;
- materiali: wood_soft, wood_hard, mdf, plywood, acrylic, pom, hdpe, petg,
  aluminum_6061, aluminum_7075;
- utensili: O-flute Ø2/Ø3,175, flat Ø2/Ø3,175/Ø6, ball Ø3,175/Ø6,
  bull Ø6 R1, V-bit 30°, drill Ø2, compression Ø3,175;
- operazioni: slot, profile, pocket, adaptive, facing, finish_ball, vcarve, drill.

I valori `kc` e `mc` sono **indicativi**. Quelli di legno e alluminio vengono
dai range della mappa utente; quelli di plastica sono placeholder. Vanno
calibrati con prove reali o fonti specifiche.

## Warning e sicurezza

Il calcolatore produce warning per:

- rpm/feed clampati sui limiti macchina;
- potenza stimata superiore alla potenza utile del mandrino;
- `hm` troppo sottile / rischio rubbing;
- L/D elevato e deflessione statica;
- materiale con `kc/mc` indicativi;
- ae regolato da scallop;
- V-bit/ball con geometria dipendente dalla profondità.

Non sostituisce:

- simulazione del percorso;
- verifica collisioni/inviluppo;
- dinamica/chatter;
- prove di taglio;
- post-processor e limiti reali della macchina.

## Integrazione con il knowledge base

Le formule e le regole sono anche carte in `antcam_rc4.knowledge`:

```bat
uv run --project src\antcam_rc4 antcam-kb search "Kienzle power" --access free
```

Il calcolatore è il “tool deterministico” che l’AI può chiamare: l’AI propone,
il calcolatore calcola, il simulatore verifica.
