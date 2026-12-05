# PySide6 6.12 — problemi del binding OpenGL e workaround

> Data: 2026-12-05. Contesto: portare la simulazione/visualizzazione heightfield sulla GPU è bloccato
> da bug del binding QtOpenGL di **PySide6 6.12.0** (Qt 6.12.0, venv `src/antcam_rc4/.venv`).
> Questo documento registra l'analisi e le soluzioni trovate (fonti: ispezione dei `.pyi` installati,
> probe dirette, GitHub).

## Bug riscontrati

| # | Bug | Sintomo | Workaround |
|---|---|---|---|
| 1 | `QOpenGLTexture`, `QOpenGLFramebufferObject` non sono in `PySide6.QtGui` | `ImportError` | importare da `PySide6.QtOpenGL` |
| 2 | `glGenTextures(n, textures)` non scrive gli ID nella sequenza | `texture_id` resta 0 | non usare il binding raw: usare `QOpenGLTexture` |
| 3 | `glTexImage2D`/`glTexSubImage2D`/`glDrawElements`/`QOpenGLTexture.setData` rifiutano `None` e `0` (vogliono un offset `int` ma lo rifiutano) | `ValueError: wrong argument values` | `setData(..., bytes)` accetta i dati client-side; per i vertici usare `glDrawArrays` (mesh espansa) |
| 4 | R32F non filtrabile (manca `ARB_texture_float_linear` su AMD radeonsi/Mesa) | texture incompleta, `GL_INVALID_OPERATION` | usare **R16F** (half-float, filtrabile) |
| 5 | `QMatrix4x4 * QVector4D` (operatore) rotto | `SyntaxError` nell'operator | usare numpy per i test clip, `setUniformValue(loc, QMatrix4x4)` per il render |
| 6 | `setUniformValue` con nome-stringa non matcha; con `location:int` sì | ty error | usare sempre `uniformLocation(name.encode())` + `setUniformValue(location, ...)` |

## Soluzioni confermate

- `QOpenGLTexture` (in `PySide6.QtOpenGL`) gestisce generazione, formato, storage e upload:
  - `setFormat(TextureFormat.R16F)`, `setSize(w, h)`, `setMinificationFilter/MagnificationFilter(Linear)`,
    `setWrapMode(ClampToEdge)`, `allocateStorage()`;
  - `setData(PixelFormat.Red, PixelType.Float16, z.tobytes())` → upload client-side (accetta `bytes`,
    anche se lo stub dice `int`); usare `# type: ignore[invalid-argument-type]` non funziona con `ty`
    → override in `pyproject.toml`.
- Vertex/fragment shader GLSL 330 core con `layout(location=0) in vec2 a_ij` + `bindAttributeLocation`
  funzionano (verificato con un triangolo minimo).

## Stato del viewer GPU (`ui/gpu_heightfield_viewer.py`, entry `antcam-gpu-view`)

**FUNZIONANTE** (dopo il pin a PySide6 6.8.3). Bug residui risolti:
- `setUniformValue(location, float)` per gli uniform scalari genera `GL_INVALID_OPERATION` → usare
  `setUniformValue1f(location, value)` (PySide6, entrambe le versioni).
- la mesh statica andava costruita con `np.stack` (vertci per cella interleaved) e non
  `np.concatenate` (che raggruppava i vertici collineari → triangoli degeneri → superficie quasi vuota).

Nota: `glGenTextures`/`glDrawElements` restano rotti anche in 6.8.3 (stessi binding PySide6): si usano
`QOpenGLTexture` (che genera la texture internamente) e `glDrawArrays` su mesh espanse.

## Stato precedente (risolto)
Implementato: mesh statica (indici di cella espansi), texture R16F, displacement z nel vertex shader,

Implementato: mesh statica (indici di cella espansi), texture R16F, displacement z nel vertex shader,
normale dal gradiente nel fragment shader. **Non renderizza ancora**: `vao.bind()`/`glDrawArrays` in
`paintGL` produce `GL_INVALID_OPERATION` solo quando si impostano gli uniform della mia scena (il
triangolo minimo con la stessa VAO/VBO/attributo/MVP **funziona**). Da localizzare con `glGetError`
dopo ogni uniform (prossimo passo).

## Ricerca esterna

GitHub/issue tracker: **nessun problema specifico su PySide6 6.12** (release troppo recente). Trovati solo
segnali di riorganizzazione dei moduli QtOpenGL (spyder-ide/qtpy PR #307/#387) e progetti che pinnano
PySide6 a versioni precedenti (es. 6.9.3). Nessuna soluzione pronta per i bug #2–#4.

## Raccomandazione

1. **Pinna PySide6 a una versione stabile** (6.8.x o 6.9.x) dove i binding GL sono noti funzionanti, oppure
   segnala i bug a bugreports.qt.io. Questo sblocca `QOpenGLTexture`/`glDrawElements`/texture in modo pulito.
2. In alternativa, termina il debug del viewer GPU localizzando l'esatto uniform che genera `0x502`
   (con l'utente che può vedere la finestra).
3. Per il rendering indicizzato (upload minore), `glDrawElements` è rotto: usare mesh espanse finché non
   si aggiorna PySide6.

## Texture 3D e sampler (narrow band GPU, M2)

Misurato il 2026-12-05 mentre si portava l'atlas dei mattoni in GPU (`PLAN_SDF_GPU_NARROW_BAND.md`):

| # | comportamento | conseguenza |
|---|---|---|
| 4 | `QOpenGLTexture.setData(...)` su `Target3D` **non carica nulla** (nessun errore, la texture resta a zeri) | caricare i dati come immagine **2D RGBA32F** (quattro valori per texel) e calcolare l'indice nello shader |
| 5 | texture intere (`R32I`, `R8U`) + `isampler3D`/`usampler3D` non arrivano | impacchettare stato e indice in un `float32` (`(slot + 1) * 4 + state`) e decodificare con aritmetica intera |
| 6 | un `uniform sampler2D` **non inizializzato** punta all'unità 0: se lì c'è una texture **3D**, il draw diventa indefinito e il frame esce vuoto, senza errori GL | assegnare sempre un'unità esplicita a ogni sampler (`u_atlas = 3`, `u_table = 4`) |
| 7 | `QOpenGLFunctions_4_3_Core` non espone `glGenTextures`/`glTexImage3D` utilizzabili; `setUniformValue` non ha la forma con il nome né quella `(int, int, int)` | usare `QOpenGLTexture` e le `uniformLocation` esplicite; per un `ivec3` passare un `vec3` di float e convertirlo nel GLSL |
## Compute, image unit e uniform (narrow band GPU, M3)

Misurato il 2026-12-05 portando il carving dei mattoni in compute shader (`PLAN_SDF_GPU_NARROW_BAND.md`
§5.2). Nessuno di questi produce un'eccezione Python: si vedono solo con `glGetError`.

| # | comportamento | conseguenza |
|---|---|---|
| 8 | `QOpenGLTexture.bind(unit)` interpreta l'argomento come **indice** dell'unità; passare `GL_TEXTURE0 + n` dà `GL_INVALID_ENUM` (1280) | usare `bind(n)`; il bind funziona comunque perché il `glActiveTexture` precedente ha già selezionato l'unità — bug silenzioso |
| 9 | `setUniformValue(loc, float)` sceglie l'overload `int` su un uniform `float` → `GL_INVALID_OPERATION` (1282) | `setUniformValue1f` per gli scalari |
| 10 | `setUniformValue2f/3f/4f` non sono esposti | usare la forma generica con 2–4 float |
| 11 | gli uniform `ivec3` non hanno alcun setter utile (né `(int,int,int)` né `(float,float,float)`) | dichiararli `vec3` nel GLSL e convertire con `ivec3(...)` |
| 12 | una texture legata come immagine `WRITE_ONLY` non va campionata mentre è ancora legata | `glBindImageTexture(unit, 0, …)` a fine pass, dopo `glMemoryBarrier` |
| 13 | `imageAtomicAdd` vuole `uimage3D` con formato `r32ui` (non `iimage3D`/`r32i`) | contatore come immagine unsigned |
| 14 | una texture `r32ui` va campionata con `usampler3D`, non con `sampler3D` | leggendo i contatori con un sampler float si ottiene sempre 0 (nessun errore) | dichiarare il sampler unsigned |
