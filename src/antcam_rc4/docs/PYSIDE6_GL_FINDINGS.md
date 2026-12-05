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
