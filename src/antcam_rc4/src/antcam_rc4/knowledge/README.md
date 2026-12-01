# AntCAM Machining Knowledge Base

Knowledge system per il CAM, specializzato in **plastica, legno e alluminio**.
Non è un “RAG puro”: è uno strato ibrido pensato per dati numerici, vincoli e sicurezza.

## Perché non solo RAG

Un vector store da solo non basta per il CAM:

- i parametri sono numerici e dipendono da materiale, utensile, macchina, operazione;
- le fonti possono essere vecchie, non applicabili o in conflitto;
- un LLM può recuperare un chunk simile ma sbagliato;
- le decisioni devono essere citabili e verificabili.

Quindi il sistema separa:

1. **Fonti e documenti** → ricerca lessicale/vector, citazioni.
2. **Carte di conoscenza** → regole, materiali, operazioni, validazioni.
3. **Dati strutturati** (fase successiva) → materiali, utensili, parametri, usura.
4. **Calcolatori deterministici e simulazione** → decidono i numeri, non l’LLM.
5. **Outcome reali** → calibrano il sistema.

## Cosa c’è nell’MVP

- SQLite locale, nessun server.
- FTS5 per ricerca lessicale BM25.
- `sources`, `documents`, `chunks`, `cards`.
- Ingestione `.md`, `.txt`, `.rst`, `.pdf` (PDF richiede `pypdf`).
- Catalogo fonti seed: libri, standard, manuali, corsi, paper open access e riviste.
- Campo `access` esplicito: `free`, `open`, `paywalled`, `mixed`, `unknown`.
- Carte curate su plastica, legno, alluminio, usura, ordinamento path, validazione,
  formule speed/feed, Kienzle, potenza, Taylor, scallop, DOE e stabilità.
- Policy: la ricerca `--access free` usa solo fonti libere/open; i libri paywalled
  restano metadati e vengono esclusi.
- CLI `antcam-kb`.
- Deduplica documenti per SHA-256.

Non ancora incluso:

- embeddings densi e reranker;
- knowledge graph;
- estrazione automatica di tabelle/equazioni;
- calibrazione da outcome;
- risposte LLM con citazioni.

## Uso

Dalla root del repo:

```bat
uv run --project src\antcam_rc4 antcam-kb init
uv run --project src\antcam_rc4 antcam-kb import-seed
uv run --project src\antcam_rc4 antcam-kb stats
uv run --project src\antcam_rc4 antcam-kb search "aluminium 6061 chip evacuation" --access free
uv run --project src\antcam_rc4 antcam-kb list-sources --access free
```

Ingestione di un documento che possiedi:

```bat
uv run --project src\antcam_rc4 antcam-kb ingest C:\docs\sandvik-handbook.pdf --source-id sandvik_metal_cutting_technology
```

Ingestione di una cartella:

```bat
uv run --project src\antcam_rc4 antcam-kb ingest C:\docs\machining --source-id shaw_metal_cutting_2005
```

## Policy fonti libere

Il catalogo distingue l'accesso:

| `access` | Significato |
|---|---|
| `free` | liberamente accessibile (corsi, manuali, note utente) |
| `open` | open access con licenza esplicita (CC-BY, ecc.) |
| `paywalled` | libro/paper/standard a pagamento: solo metadati |
| `mixed` | rivista o raccolta con licenze variabili |
| `unknown` | da verificare |

`search --access free` include `free` e `open`. Non include Makera Wiki.
Per i libri: nessun testo viene copiato; quando avrai una copia legittima potrai
ingerirla localmente, ma resterà esclusa dalla ricerca free-only finché non ne
cambi l'accesso.

## Fonti e copyright

Il repository contiene **solo metadati** delle fonti e brevi carte originali.
Non committare libri, paper paywalled o PDF di terzi senza diritto.

- paper open access: scarica e ingests localmente, conserva DOI/licenza;
- libri: usa la tua copia, non redistribuirla;
- manuali manufacturer: rispetta i termini;
- standard ISO: spesso paywalled, conserva solo metadati e note.

Il campo `redistributable` e `license` servono a evitare errori.

## Prossimi passi

1. **Embedding + reranker locale**
   - `fastembed` o `sentence-transformers`;
   - vettori in SQLite/BLOB o `sqlite-vec`;
   - fusione BM25 + dense con reciprocal rank fusion;
   - reranker multilingue.

2. **Dati strutturati**
   - `materials`, `tools`, `machines`, `operations`, `parameter_sets`, `rules`;
   - query SQL per “materiale + utensile + operazione”;
   - citazione della fonte e condizioni di applicabilità.

3. **Knowledge graph**
   - Material → Tool → Operation → Parameter → Failure;
   - espansione della query lungo il grafo;
   - conflitti e priorità tra fonti.

4. **Outcome e calibrazione**
   - registrare ciclo, usura, finitura, failure;
   - aggiornare i coefficienti del modello usura;
   - valutare l’accettazione delle raccomandazioni.

5. **Integrazione AI**
   - il retriever fornisce evidenze;
   - il calcolatore deterministico produce i numeri;
   - il simulatore verifica;
   - l’LLM spiega e chiede conferma.

## Valutazione

Prima di collegare un LLM, costruire un gold set di domande:

- “Quali considerazioni per fresare PMMA con D3?”
- “Perché l’alluminio si incolla all’utensile?”
- “Come ordinare 30 fori e 4 tasche per ridurre i cambi utensile?”
- “Quali fonti supportano questa scelta?”

Metriche:

- recall@k delle fonti corrette;
- precisione delle citazioni;
- groundedness delle risposte;
- plausibilità dei parametri;
- nessuna violazione di sicurezza.
