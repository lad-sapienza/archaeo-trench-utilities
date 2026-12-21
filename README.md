![archaeoTrench Utilities by LAD](assets/at-banner-750×250.png)

# archaeoTrench Utilities

A QGIS plugin for managing archaeological excavation projects. It automates the full lifecycle of a trench project: creating a standardised GeoPackage and QGIS project from a shared text-based template, keeping projects in sync as the template evolves, browsing contexts as sets (phases) on the map, publishing template changes back to a shared GitHub repository, and synchronising each trench with a **central PostGIS repository** (publish, download, status and a soft lock).

It also includes **Section Builder**, an independent tool that automates the production of unfolded archaeological sections from DEM-sampled elevation profiles — including multi-stratum sections sampled from multiple DEMs.

Developed at [LAD — Laboratorio di Archeologia Digitale](https://lad.saras.uniroma1.it), Sapienza University of Rome.

**Contents:** [Guida per archeologi](#guida-per-archeologi) (italiano, non tecnica) · [Documentazione tecnica](#documentazione-tecnica) (English).

---

## Guida per archeologi

Questa parte è scritta per chi scava e documenta, non per chi programma. Non serve conoscere QGIS a fondo: servono pochi gesti, sempre gli stessi. La documentazione tecnica completa, per chi mantiene il plugin, **segue più sotto** (vedi [Documentazione tecnica](#documentazione-tecnica)).

I nomi dei comandi sono lasciati in inglese, come li vedi nei menu: li trovi in **Plugins → ArchaeoTrench Utilities** e nella barra degli strumenti del plugin. Nella barra c'è un pulsante per l'archivio centrale (icona del lucchetto): il clic apre **Status and lock…**, la freccina accanto mostra anche Download, Publish e Prepare; lo stesso vale per il pulsante di Section Builder.

### L'idea in poche righe

- **Ogni trincea è un progetto sul tuo computer**: una cartella con un file di dati (`vectors.gpkg`) e un progetto QGIS (`.qgz`). Lavori sempre lì, anche senza internet.
- **L'archivio centrale è la "bacheca comune"**: un database sul server del laboratorio dove si pubblica il lavoro finito per condividerlo con gli altri. Non si disegna sul server: si disegna sul proprio computer, poi si *pubblica* e si *scarica*.
- **Il modello (template)** è la ricetta comune: dice quali livelli esistono (contesti, dettagli, quote…), quali campi hanno e come si vedono. Tutti partono dalla stessa ricetta, così i dati di trincee diverse si possono mettere insieme.
- **Una persona alla volta per trincea.** Il programma non unisce lavori fatti in parallelo sulla stessa trincea: chi pubblica per ultimo vince, quindi ci si coordina (c'è un cartello "sto lavorando io", vedi più avanti).

I cinque livelli di una trincea:

| Livello | Cosa contiene | Si disegna come |
|---|---|---|
| `contexts` | l'area di ogni contesto (US) | poligono |
| `detail` | dettagli dentro un contesto (materiali, misure) | poligono |
| `elevations` | le quote | punto |
| `elev_change` | i cambi di quota (limiti di scarpata, ecc.) | linea |
| `limits` | il limite della trincea | poligono |

Ogni elemento ha due campi che **si compilano da soli** e che **non vanno toccati**: `uuid` (una "targa" unica dell'elemento, serve a riconoscerlo sul server) e `trench` (il codice della trincea). Il campo che compili tu è `context`: il **numero del contesto**.

---

### Prima volta: installare e scaricare il modello

1. Installa il plugin (te lo fornisce il laboratorio) e attivalo in *Plugins → Manage and Install Plugins*.
2. Apri **Template repository…** e premi **Download template**. Il modello viene scaricato nella tua cartella personale (`~/.archaeotrench`). Si fa una volta, poi solo per aggiornarlo.

Se il modello cambia (nuovi campi, nuovi colori), il laboratorio te lo dice: lo aggiorni con **Update template** e poi allinei le tue trincee con **Sync from template** (vedi sotto).

---

### 1. Creare una nuova trincea

1. **Deploy new trench…**
2. Scegli il tipo (`plan` per le piante), dai il nome della trincea, scegli la cartella.
3. Il programma crea la cartella con i dati e il progetto QGIS già pronto, con i cinque livelli nel gruppo **Gen**, già colorati.

Da qui apri sempre il file `.qgz` della cartella.

> Il **codice della trincea** (per esempio `2025-01`) è quello che compare anche sul server. Usa sempre lo stesso, scritto allo stesso modo.

---

### 2. Disegnare

- Accendi la modifica sul livello (la matita), disegna, **compila `context`** (il numero del contesto), salva.
- **Non scrivere in `uuid` e `trench`**: li mette il programma.
- **Regola dei numeri.** I numeri di contesto sono unici in tutto il progetto: una US esiste una volta sola (il server lo garantisce: se un numero è già usato in un'altra trincea, la pubblicazione si ferma e ti dice quale trincea lo possiede). Per i siti diversi da Çuka e Ajtoit si usa un prefisso (per esempio `BAS-100` per la Basilica). Se il server ha una regola per la tua trincea, il programma ti avvisa quando un numero non la rispetta (vedi "Pubblicare").
- **Disegna poligoni validi.** Un poligono che si incrocia da solo (a "farfalla") non può essere pubblicato: il controllo lo trova e ti dice quale contesto è.
- **Una figura = un pezzo solo.** I poligoni "multi-parte" (più pezzi staccati in un solo elemento) vanno divisi in elementi separati.

#### Quote automatiche (Auto-elevation)

Se hai un modello digitale del terreno (DEM), **Auto-elevation…** scrive da solo la quota ogni volta che aggiungi o sposti un punto nel livello `elevations`.

---

### 3. Guardare i contesti per fase (Context browser)

Il pannello **Context browser** serve a vedere sulla mappa solo i contesti che ti interessano, per esempio quelli di una fase.

1. Apri il pannello (icona con tre livelli impilati).
2. **New…** crea un "insieme" (set), per esempio *Fase 1*.
3. Nell'elenco spunta i contesti da mostrare: la mappa si aggiorna subito.
4. **Save** salva l'insieme dentro i dati della trincea, così lo ritrovi sempre. Un asterisco `*` dopo il nome indica modifiche non ancora salvate.
5. Puoi avere più insiemi insieme sulla mappa; l'ordine dei gruppi nel pannello Livelli decide cosa sta sopra.

Il pannello non cancella nulla: nasconde soltanto. I livelli del gruppo **Gen** non sono mai filtrati: è lì che si continua a disegnare.

---

### 4. Tenere aggiornata la trincea col modello

Quando il modello cambia (un campo nuovo, un colore diverso):

1. Aggiorna il modello (**Template repository… → Update template** o **Pull latest**).
2. Apri la trincea e lancia **Sync from template…**.
3. Controlla l'elenco di cosa verrà aggiunto o ricolorato e conferma.

Non si perde nessun dato: i campi nuovi si aggiungono, quelli tuoi restano.

---

### 5. Lavorare con l'archivio centrale

Questa è la parte nuova. Il menu è **Central repository**. Serve una connessione al database del laboratorio, che si crea una volta in QGIS (*Layer → Data Source Manager → PostgreSQL*, oppure dal pulsante **New connection…** dei Settings): te la configura chi gestisce il server. Poi la scegli **una sola volta** in **Settings → Central repository** e premi **Test**: se vedi *Connected* e la trincea risulta *registered*, sei pronto. Tutti i comandi dell'archivio centrale usano quella connessione e non te la richiedono più; se per sbaglio punti a un altro server, il programma ti avvisa prima di inviare o scaricare.

#### Una volta sola, per le trincee vecchie: Prepare trench…

Le trincee create col modello recente sono già pronte. Per una trincea **più vecchia** (senza `uuid` e `trench`):

1. Chiudi le modifiche sui livelli (salva e spegni la matita).
2. **Prepare trench…**, scrivi il codice della trincea, premi **Preview** per vedere cosa verrà fatto, poi **Prepare**.
3. Il programma fa una **copia di sicurezza** (`…bak.gpkg`), aggiunge i campi, dà una "targa" a ogni elemento. Le geometrie non vengono toccate. Si può ripetere senza danni.
4. Salva il progetto e lancia **Sync from template…**.

#### La routine di ogni giornata

1. **Inizio**: **Status and lock…** per vedere se la trincea è libera e se esistono lavori più recenti. Se serve, **Download trench…** e poi **Take trench** ("la sto usando io").
2. **Durante**: lavori come sempre, sul tuo computer.
3. **Fine**: salva tutto, spegni le modifiche, **Publish trench…**, poi **Release trench**.

#### Status and lock… — chi sta lavorando?

La finestra mostra:

- l'ultima versione sul server (la "revisione"), chi l'ha pubblicata e quando;
- su quale revisione si basa la tua copia, e se hai modifiche non pubblicate;
- se un'altra revisione più recente ti aspetta (in tal caso: scaricala prima di pubblicare);
- chi "tiene" la trincea.

**Take trench** mette il cartello "sto lavorando io" (puoi aggiungere una nota, per esempio *rilievo fino a venerdì*). **Release trench** lo toglie. Il cartello è un **avviso, non un blocco**: se qualcun altro tiene la trincea e tu provi a prenderla, il programma ti dice chi è e ti chiede conferma. Nessuno viene bloccato, ma tutti vedono chi sta lavorando.

#### Publish trench… — mandare il lavoro al server

1. Premi **Check**: il programma controlla il file e ti elenca, elemento per elemento, ciò che il server rifiuterebbe:
   - geometria non valida (poligono che si incrocia) o a più parti;
   - elemento senza `uuid`, o `uuid` doppio;
   - contesto vuoto;
   - elemento di un'altra trincea;
   - numero di contesto che non rispetta la regola della trincea (per esempio senza il prefisso `BAS-`).
2. Correggi gli errori e ricontrolla finché l'elenco è vuoto.
3. Premi **Publish**. Va tutto in blocco: o si pubblica tutto, o non cambia niente.

Cosa può rispondere:

| Messaggio | Cosa significa | Cosa fare |
|---|---|---|
| *Published as revision N: X added, Y changed, Z deleted* | Fatto | Niente |
| *Nothing to publish* | Il server ha già lo stesso lavoro | Niente |
| *… was published by … after your copy* | Qualcuno ha pubblicato dopo che hai scaricato | **Download trench…** prima. Solo se sei sicuro, "Publish anyway" sovrascrive il lavoro dell'altro |
| *Run Sync from template first* | Il tuo modello è diverso da quello del server | **Sync from template…** |
| *Trench … is not registered* | Il codice trincea non esiste sul server | Controlla il codice o chiedi di registrarla |
| *Note: the trench is held by …* | Un collega tiene il cartello | Non è un errore: avvisalo |

#### Download trench… — prendere il lavoro dal server

Serve per partire da una versione condivisa o per aggiornarti.

- Se hai **modifiche non pubblicate**, il programma si rifiuta, per non cancellare il tuo lavoro. Pubblica prima, oppure conferma **Download anyway** (le tue modifiche restano comunque nella copia di sicurezza).
- Prima di scrivere fa sempre una **copia di sicurezza** `…bak.gpkg` accanto al file.
- Aggiorna solo ciò che è cambiato; il resto non si tocca.
- I livelli non devono essere in modifica.
- Se sei già aggiornato lo dice e non fa niente.

> **Le copie di sicurezza (`*.bak.gpkg`) si accumulano**: quando sei sicuro che tutto è a posto puoi cancellare le più vecchie.

---

### 6. Sezioni archeologiche (Section Builder)

Per produrre una sezione "spiegata" (srotolata su un piano) a partire dai profili del terreno, in breve:

Una trench (che può essere anche una tomba o un sito) ha una pianta e **tante sezioni quante ne servono**, tutte nello stesso progetto QGIS.

1. **Section Builder → New section…**: dai un nome alla sezione (per esempio `E`, `N`, `A-A'`). Il nome è libero ma identifica la sezione all'interno della trench: due sezioni non possono chiamarsi uguali (maiuscole e minuscole contano come lo stesso nome) e non può contenere `\ / : * ? " < > |`.
2. Disegna la linea di profilo sulla pianta.
3. **Manage DEMs…**: scegli le superfici da campionare (per esempio terreno attuale e fondo di scavo). La scelta vale per la sezione indicata in cima al dialogo.
4. Disegna le annotazioni per dare un nome ai tratti; segna con `exclude = 1` i tratti di raccordo.
5. **Generate section…** costruisce i profili.
6. **Populate elevation labels…** scrive le quote vicino ai profili.

Ogni sezione ha un **GeoPackage tutto suo**, nella cartella `sections/` della trench (`sections/T23-E.gpkg`), e un gruppo `Section — E` nel progetto. Tutti i comandi del Section Builder chiedono su quale sezione lavorare e propongono quella del livello attivo. Per aggiungere una seconda sezione basta ripetere **New section…**.

Fuori da un progetto trench il Section Builder funziona come prima, su qualunque progetto QGIS. I dettagli sono nella parte tecnica.

---

### Problemi frequenti

| Problema | Probabile causa | Soluzione |
|---|---|---|
| Un comando del menu è spento | Non c'è un progetto di trincea aperto | Apri il `.qgz` della trincea |
| "Layers in edit mode" | Un livello è ancora in modifica | Salva e spegni la matita su tutti i livelli |
| Il Check segnala *invalid geometry* | Un poligono si incrocia | Correggi il disegno (strumento *Check validity* o *Fix geometries*) |
| *multipart geometry* | Un elemento ha più pezzi | Dividi con *Multipart to singleparts* |
| *missing uuid* | Trincea vecchia | **Prepare trench…** |
| *The central repository is not installed on this server* | Il server è raggiungibile ma non ha ancora lo schema dell'archivio centrale | Chi amministra il server lo installa da **Settings → Central repository → Set up repository…** (non serve il terminale) |
| *Cannot open connection* / *No connection chosen* | Connessione al server assente o errata | **Settings → Central repository**: scegli la connessione e premi **Test**; controlla rete/VPN |
| *This trench was last synchronised with … (altro server)* | La connessione ora punta a un server diverso da quello usato prima | Se è voluto, conferma; altrimenti correggi la connessione in **Settings** |
| *Run Sync from template first* | Modello locale diverso dal server | Aggiorna il modello e **Sync from template…** |
| Dopo Download i livelli non cambiano | La mappa non è stata ridisegnata | Zoom o *Refresh*; il programma ricarica già i livelli |
| Ho perso del lavoro dopo un download forzato | Hai scelto *Download anyway* | Riprendi dalla copia `*.bak.gpkg` accanto al file |

### Parole usate

- **GeoPackage** (`vectors.gpkg`): il file con tutti i dati della trincea.
- **Contesto / US**: l'unità stratigrafica; il suo numero è nel campo `context`.
- **Template (modello)**: la ricetta comune dei livelli e degli stili.
- **Revisione**: il numero progressivo delle pubblicazioni di una trincea sul server.
- **Pubblicare / scaricare**: mandare il tuo lavoro al server / prendere quello del server.
- **Lock (cartello)**: l'avviso "sto lavorando io", informativo.
- **Copia di sicurezza**: un file `…bak.gpkg` creato prima di operazioni che modificano molti dati.

---

## Documentazione tecnica

Everything below is the technical documentation (English): how the plugin works, the central repository, the data model, and how to test it.

---

## How it works

The plugin separates **template** from **project**:

- The **template** (stored in `~/.archaeotrench/`) defines the layer schema (`schema.sql`) and visual styles (QML files). It is text-based, fully diff-able, and can be shared via a git repository.
- A **trench project** is a self-contained folder with a GeoPackage (`vectors.gpkg`) and a QGIS project file (`.qgz`), generated from the template at deploy time.

The two can diverge as fieldwork progresses and the schema evolves. The plugin provides tools to reconcile them in both directions.

A third piece is optional: a **central PostGIS repository** ([see below](#central-repository)) that trench GeoPackages are published to and downloaded from. The plugin never edits it directly: it always edits the local GeoPackage, and the database is only the synchronisation point.

---

## Features

All actions are available both from **Plugins → ArchaeoTrench Utilities** and from a dedicated **toolbar**, so frequent operations are one click away. The two submenus have a split button each on the toolbar: *Central repository* (click → Status and lock, arrow → Download, Publish, Prepare) and *Section Builder* (click → Generate section, arrow → all its actions). Icons are from [Tabler Icons](https://tabler.io/icons) (MIT) and are recoloured at load time to match the active QGIS palette — they follow light and dark themes automatically.

| Menu item | What it does |
|---|---|
| **Deploy new trench…** | Create a GeoPackage + QGIS project from the template |
| **Context browser** | Side panel: context sets (e.g. phases) as layer groups; tick contexts, save, rename, switch elevations/detail on and off per set |
| **Settings…** | View/edit per-project settings and template repository URLs |
| **Auto-elevation…** | Auto-populate an elevation field by sampling a DEM raster |
| **Sync from template…** | Add missing fields and refresh styles from the template |
| **Save schema to template…** | Export the current schema and styles back to the template |
| **Template repository…** | Download, update, or publish the shared template via git / ZIP |
| **Central repository → Prepare trench…** | Add and fill `uuid`/`trench` in an existing trench GeoPackage (backup first, safe to repeat) |
| **Central repository → Status and lock…** | Central revision, site, who holds the trench, local changes; take or release the soft lock |
| **Central repository → Download trench…** | Replace the local features with the central copy (refuses if there are unpublished local changes; backup first) |
| **Central repository → Set up repository…** | Administrator: install or update the central schema on the server through the chosen connection, register trenches (code, site, numbering) |
| **Central repository → Publish trench…** | Check and send the trench GeoPackage to the central PostGIS (see [Central repository](#central-repository), a prototype) |
| **Section Builder →** | Submenu: New section (adds a section to the trench), Manage DEMs, Generate section, Populate elevation labels, Create offset polygon (see [Section Builder](#section-builder)) |

---

### Deploy new trench

Creates a new trench project from scratch:

1. Parses `schema.sql` from the template to get layer definitions (geometry type, CRS, fields).
2. Builds a fresh GeoPackage using QGIS's `QgsVectorFileWriter` — one layer per table.
3. Writes a `aTrench_settings` table inside the GeoPackage recording the trench name, project type, and template version.
4. Generates a `.qgz` QGIS project programmatically: adds all layers in a **Gen** group, applies styles from the template, sets the project variable `at_trench` (the trench name, used by the form default of the `trench` field) and saves.

The output is a self-contained project folder (GeoPackage + `.qgz`) ready to be opened in QGIS. Styles are **not** copied into the trench folder: they always load from the template directory, which is the single source of truth — so a style update in the template reaches every trench via *Sync from template* without leaving stale local copies behind.

### Settings

A central panel with two sections:

**Project settings** — stored in the `aTrench_settings` table inside the GeoPackage:

| Field | Notes |
|---|---|
| `project_type` | `plan` (the trench) or `section` (one section of a trench) — drives template selection everywhere |
| `section` | Section GeoPackages only: the section name. `trench_name` then holds the parent trench |
| `trench_name` | Human-readable project identifier |
| `operator` | Person responsible for the project |
| `deploy_date` | Date the project was first created or adopted |
| `plugin_version` | Plugin version that last wrote the settings |
| `template_version` | Template version at last deploy or sync |
| `last_sync_date` | Date of the most recent Sync from template |
| `central_trench`, `base_revision`, `base_fingerprint`, `last_publish_at`, `last_download_at` | Central repository bookkeeping (see [Central repository](#central-repository)) |

Opening Settings on a project that has no `aTrench_settings` table (e.g. an externally created GeoPackage) writes the table from scratch, effectively **adopting** that project into the plugin ecosystem. Saving can optionally trigger Sync from template immediately after.

**Central repository settings** — the PostgreSQL connection used by every Central repository action (see [Central repository](#central-repository)), stored in `~/.archaeotrench/config.json`. Auto-saved on selection; credentials stay in QGIS.

**Template repository settings** — stored in `~/.archaeotrench/config.json`:

| Field | Notes |
|---|---|
| Shared repo URL | Upstream template repository (default: LAD upstream) |
| Push / fork URL | Optional fork URL for publishing via pull request |

URL fields auto-save on focus-out. These settings were previously split across the publish dialog.

### Context browser

A dock panel (toolbar icon with three stacked layers, or *Plugins → ArchaeoTrench Utilities → Context browser*) for viewing and plotting contexts. It replaced the old one-group-per-context approach (the *Add context…* action, now removed: 3 layers per context, 60 layers for a 20-context phase plan) with **one group per context set** (e.g. a phase), holding one layer per table (`elevations`, `detail`, `contexts`, `elev_change`) whose provider filter is

```sql
"context" IN ('101', '102', '115')
```

Because the filter is applied by the data provider (not by the renderer, as in the `filer-by-context-name` style set), the layers really contain only those contexts: attribute table, identify, selection, zoom-to-layer and exports all honour it, and context names are matched exactly (no `@layer_name` regex, so `1001` is never read as `100`). The `Gen` layers are never filtered: keep digitising there.

**Sets on map** (top of the panel)

| Control | What it does |
|---|---|
| list | The set groups in the project; selecting one makes it the **active set**. Selecting or clicking the group (or one of its layers) in the Layers panel does the same. |
| **Add** | Puts a saved set on the map as a new group (sets already on the map are greyed out). |
| **New…** | Asks for a name and creates an empty, unsaved set. |
| **Rename…** | Renames the group, its layers and the saved set. Renaming the group in the Layers panel does the same; a name already in use is refused and reverted. |
| **Remove** | Removes the group and its layers from the map; the saved set is kept (asks first if there are unsaved changes). |
| **Save** / **Revert** | Writes the ticked contexts to the saved set / discards unsaved changes. |
| **More → Delete a saved set** | Deletes a set from the GeoPackage; if it is on the map it stays there as unsaved. |

**Contexts** (bottom): every context of the trench with its type; ticking edits the active set and the map follows at once. Unsaved changes are marked with `*` after the group name until *Save*. Search filters the list (*All / None / Invert* act on the listed contexts only), *From map* ticks the contexts of the features selected on the map, *Zoom* zooms to the active set, and *Show in this set* switches elevations, detail, contexts and elevation changes on and off **for the active set only**. The same context can belong to several sets; the order of the groups in the Layers panel decides what is drawn on top.

Each set group carries a clickable indicator in the Layers panel (after its name) that opens the panel on that set.

**Storage.** Saved sets live in the GeoPackage table `aTrench_context_sets (name, context)`, so they travel with the data (and can later be filled from BraDypUS); like `aTrench_settings` it is not registered in `gpkg_contents`. What each group shows is kept in custom properties of the group, saved in the `.qgz`:

| Group property | Content |
|---|---|
| `archaeotrench/cb_set` | set name (key in `aTrench_context_sets`) |
| `archaeotrench/cb_contexts` | JSON list of the contexts shown |
| `archaeotrench/cb_dirty` | `1` when they differ from the saved set |

The active set is stored in the project variable `at_cb_active`. The filter is also saved in each layer's datasource, so the project shows the same contexts when opened without the plugin. Projects made with the first version of the browser (one fixed `Context browser` group, variables `at_cb_layers` / `at_cb_contexts`) are migrated on load to an unsaved set called "Context browser".

New set layers get the template style of the active style set, matched on the table name (falling back to `default` when that set filters on `@layer_name`), and are named `{table} · {set}` so that *Sync from template* still finds their QML.

*QGIS 3.34 / GDAL 3.8 workaround.* GeoPackage layers that come back from a saved project (when it has more than one layer of the same file) display fine, but after a new filter every query fails with `unable to open database file`. On the first filter change after a project is opened, the browser therefore rebuilds the set layers (same name, style, position and visibility), checks them, and rebuilds again (up to three passes) any that does not answer; a few such GDAL errors may appear in the log at that moment. See `_rebuild_layers()` in `context_browser.py`.

### Auto-elevation

When a point is added to or moved within a designated vector layer, the plugin:

1. Reprojects the point geometry to the DEM's CRS if needed.
2. Samples the raster value at that location via `QgsRasterDataProvider.identify()`.
3. Writes the rounded elevation value to a user-selected numeric field.

Settings (DEM layer, elevation layer, field name, decimal precision) are stored as project variables and restored automatically when the project is re-opened.

### Sync from template

Brings an existing trench project up to date with the current template without touching any field data:

- **Schema sync**: compares the template's `schema.sql` against each layer in the open project. Fields present in the template but missing from a layer are added via `QgsVectorLayerUtils`. Fields that exist only in the project are left untouched.
- **Style sync**: for each layer in the project, finds the best-matching QML file in the selected style set and reloads it.
- **Local styles cleanup**: trenches deployed by older plugin versions contain a local `styles/` copy that takes priority over the template whenever the plugin applies styles, shadowing template updates. Sync renames it to `styles_backup_{date}` and reports it; delete the backup once you've confirmed everything looks right.

The dialog lists every layer with its pending field additions and the QML file that will be applied, so the user can review before committing.

**Sections**: the project can hold the trench plan and several section GeoPackages. Each layer is checked against the template of *its own* GeoPackage (`project_type` plan or section), section layers are marked “(section)”, and each one offers the QMLs of the section template. Added columns and the new `template_version` are written into the section's own GeoPackage, and the identity defaults (`uuid`/`trench`/`section`) are set again after the style reload. *Save schema to template* still handles only the trench plan.

### Save schema to template

Exports the current project's schema and styles back to the template:

- Reads `gpkg_contents`, `gpkg_geometry_columns`, and `PRAGMA table_info()` from the project's GeoPackage via `sqlite3`.
- Writes a new `schema.sql` in the canonical comment-annotated format.
- Calls `layer.saveNamedStyle()` for every base layer (non-context-prefixed) to export QML files into the selected style set folder.

New style sets can be created by typing a new name into the editable combo — the folder is created only when the export is actually triggered, not on each keystroke.

### Template repository

Manages the `~/.archaeotrench/` template directory and its connection to a shared GitHub repository:

| Scenario | Available actions |
|---|---|
| No template yet | **Download template** (ZIP, no git required) · **Clone with git** |
| Template present, no git | **Update template** (re-download ZIP) |
| Git repo, no local changes | **Pull latest** |
| Git repo, local changes | **Pull latest** · **Commit & Push** |

**Commit & Push** behaviour:
- If no fork URL is configured (or it matches the shared repo URL), changes are pushed directly to `origin` — useful for team members with write access.
- If a separate fork URL is set, changes are pushed to the fork remote and a browser tab opens the GitHub compare page to start a pull request.

URL fields auto-save on focus-out — no explicit "Save" button needed.

---

## Central repository

> **Status: prototype.** Publish, download, status/lock, numbering check and migration are implemented and tested against a throw-away PostGIS; row-level security, per-trench history, BraDypUS views and a progress indicator/timeout for slow networks are not yet there. The dialogs have been exercised headless (offscreen) only, on QGIS 4.4.

### Model

- The plugin **only edits local GeoPackages**, one per trench. A PostgreSQL/PostGIS database (schema `gis`, [`archaeotrench_utilities/sql/gis_schema.sql`](archaeotrench_utilities/sql/gis_schema.sql)) is only the **synchronisation point**.
- **One person per trench at a time** — there is no merging. Publishing replaces the trench's slice centrally in one transaction; a revision check refuses a copy based on an older revision.
- Unified tables with a `trench` column (`contexts`, `detail`, `elev_change`, `elevations`, `limits`). **A context number belongs to one trench, across all sites** — enforced by the database. It may repeat inside its trench (`detail`, `elevations`… have many rows per context) but never in two trenches. Sites other than Çuka e Ajtoit are told apart by a prefix (e.g. `BAS-100`), whose format can be checked per trench with `ctx_pattern`. The rule is the register `gis.context_owner` (context → trench, primary key), claimed by a trigger on the four context tables: two people publishing the same number at the same moment cannot both succeed, and plain SQL is refused as well. `publish_trench` releases the numbers a trench no longer uses, so a number can move to another trench by freeing it first (publish the trench that gives it up, then the other). The plugin also asks the server before sending (`gis.context_conflicts`) and the pre-check lists the rows concerned. Rows deleted by hand, outside the plugin, leave the number registered until the trench is next published.
- **Primary keys are UUIDs generated on the client** (field `uuid`, filled by a form default), so features keep their identity across publish/download.
- Validation is done by the database (constraints, triggers, the `publish_trench` function) and mirrored by a local **pre-check** that finds the same problems without network.
- Transport: the QGIS PostgreSQL provider (`QgsProviderRegistry…providerMetadata('postgres').createConnection(name).executeSql()`), using a connection saved in QGIS — credentials stay in QGIS' auth manager and are never read by the plugin. No `psycopg2`. The connection is chosen **once, in Settings → Central repository** (name stored per user in `~/.archaeotrench/config.json`, key `central_connection`); Publish, Download and Status only show it and use it. The Settings *Test* reports the server (`host:port/dbname`), the role, the central schema version and template commit versus the local ones, and whether the project's trench is registered; *New connection…* opens QGIS' PostgreSQL connection manager. Error messages are scrubbed of `password=…`.
- **Sections are units of their own**, keyed by `(trench, section)`, with their own revision, fingerprint and soft lock: see [Sections in the central repository](#sections-in-the-central-repository).
- Out of scope: Mergin/QFieldCloud, GeoFace MapLibre styles, orthophotos.

### Server setup

**Scope of action.** The plugin works only inside one fixed schema, **`gis`**, of the database behind the chosen connection. It creates tables and functions there and nothing else: it never creates schemas, extensions or roles, never grants or revokes privileges, never drops anything and never reads or writes other schemas (BraDypUS tables included). This is fixed in the code, not just a convention: before sending the bundled script the plugin checks that it only touches `gis.*` (`central_admin.scope_violations`) and refuses otherwise (`ATU_OUT_OF_SCOPE`); a test runs the same check on the shipped file.

**What the server must provide** (the plugin checks it and stops with a precise message if not):

1. the **PostGIS** extension installed in the database (`ATU_NO_POSTGIS` otherwise);
2. the schema **`gis`** (`ATU_NO_GIS_SCHEMA` otherwise);
3. a role with **`USAGE, CREATE` on `gis`** (`ATU_NO_CREATE` otherwise; the message contains the exact `GRANT`). The check also creates and drops a probe table and function in `gis`.

With bdus-ops this is exactly what `bdus app gis <instance> <app> --write` provisions: PostGIS, schema `gis` and the read-write role `<app>_gis` (the one QGIS uses). No change to bdus-ops is needed. Note that bdus-ops grants its Martin role `SELECT` on `gis` by default, so spatial tables created by the plugin become visible to that app's tile server like any other `gis` table.

**Installing.** *Settings → Central repository → Set up repository…* (or *Central repository → Set up repository…*) shows the state of the server (PostGIS, schema, rights, schema version, script revision, registered trenches) and offers:

- **Install / update schema…** — after a confirmation, runs the bundled script [`archaeotrench_utilities/sql/gis_schema.sql`](archaeotrench_utilities/sql/gis_schema.sql) in a single call (one implicit transaction: it completes or changes nothing), then records in `gis.meta` the template version the schema follows (`schema_version`) and the template commit. The script only *creates what is missing* and *replaces functions*; it can be run again, carries a `script_revision` and the dialog tells when the server has an older one. If objects were created by another role, only that role (or an owner transfer) can update them: the plugin says so (`ATU_PERMISSION`).
- **Register trench…** — code, site, numbering pattern (a POSIX regular expression, tested on the server before saving) and a description; registering an existing code updates it (double-click a row to edit).

Changing the template's schema (new `template_version`) is deliberate: run *Install / update* again so that `schema_version` follows, then bring the trenches up to date with *Sync from template*.

The same can be done by hand (the tests do this), after the server has provided PostGIS and the schema:

```bash
psql -d <database> -f archaeotrench_utilities/sql/gis_schema.sql
```

```sql
INSERT INTO gis.meta VALUES ('schema_version', '2026-12-20');       -- must equal the template's template_version
INSERT INTO gis.meta VALUES ('template_commit', '<short hash>');     -- optional, informational
INSERT INTO gis.trenches (trench, site, ctx_pattern) VALUES ('2025-01', 'caj', NULL);
INSERT INTO gis.trenches (trench, site, ctx_pattern) VALUES ('T3', 'basilica', 'BAS-[0-9]+');
```

Each person uses a PostgreSQL **role** (it is their identity: `current_user` is recorded as `published_by` and as lock holder) with `USAGE` on schema `gis`, DML on its tables and `EXECUTE` on its functions. There is no row-level security yet: any role with those grants can publish any trench.

| Object | Role |
|---|---|
| `gis.meta` | key/value: `schema_version` (required), `template_commit` (optional) |
| `gis.trenches` | `trench` (PK), `label`, `site` (informational), `ctx_pattern` (POSIX regex, matched in full; `NULL` = no check) |
| `gis.trench_revisions` | current `revision`, `fingerprint`, `schema_version`, `published_at/by` per trench |
| `gis.publications` | one row per published revision (counts, client info) |
| `gis.trench_locks` | the soft lock |
| `gis.contexts`, `detail`, `elev_change`, `elevations`, `limits` | feature tables in EPSG:6870: `uuid` PK, `trench`, audit columns, GiST and `trench` indexes |
| trigger `gis.tg_checks()` | audit columns and `ATU_INVALID_GEOMETRY` |
| `gis.publish_trench(trench, base_revision, fingerprint, schema_version, payload, force, client)` | the single write path |
| `gis.download_trench(trench, schema_version)` | read only: the whole trench as JSON + revision + fingerprint |
| `gis.take_trench(trench, force, note)` / `release_trench(trench, force)` | soft lock |
| `gis.trench_status(trench)` | read only: site, pattern, revision, lock, schema/template versions |

### GeoPackage requirements and settings

Each of the five layers needs `uuid TEXT(36)` and `trench TEXT(30)` (`limits` already had `trench`). New trenches get them from the template (**2026-12-20**: QML defaults `uuid` → `regexp_replace(uuid(), '[{}]', '')` and `trench` → `@at_trench`, the project variable `at_trench` set at deploy). Both fields are read-only in the forms. Settings written in `aTrench_settings`:

| Key | Written by | Meaning |
|---|---|---|
| `central_trench` | Prepare, Publish, Download | trench code as registered centrally |
| `base_revision` | Publish, Download | central revision this copy is based on |
| `base_fingerprint` | Publish, Download | fingerprint of the local data at that moment |
| `last_publish_at`, `last_download_at` | Publish, Download | UTC timestamps |
| `central_server` | Publish, Download | non-secret identity of the server last used (`host:port/dbname`); a connection pointing elsewhere raises `ATU_OTHER_SERVER` and asks for confirmation |

**Dirty check.** A GeoPackage is *dirty* when the fingerprint of its current data differs from `base_fingerprint`. The fingerprint is a SHA-256 of a canonical JSON: fixed table order, rows sorted by `uuid`, sorted keys, and geometries re-encoded as 2D little-endian WKB with coordinates **rounded to 3 decimals for the hash only** (so float noise or a different WKB writer never marks a trench as modified). A freshly deployed, still empty GeoPackage counts as clean.

### Prepare trench…

[`central_migrate.py`](archaeotrench_utilities/central_migrate.py) turns an existing GeoPackage into one the central repository can use: adds missing `uuid`/`trench` columns, gives every feature a unique `uuid` (uuid4), renews duplicates (the lowest `fid` keeps its value), normalises them (lower case, no braces), sets the trench code on every row, creates `aTrench_settings` if absent and writes `central_trench`. It makes a timestamped `<name>_YYYYMMDD-HHMMSS.bak.gpkg`, runs in one transaction, checks that the R-tree entry counts did not change (before/after, so a pre-existing stale index is not blamed) and **restores the backup on any failure**. It is idempotent (nothing to do → no new backup). Geometries are never touched. The dialog has a *Preview* (columns to add, features without uuid, duplicates, values of `trench` that will be replaced) and refuses to run while layers of that GeoPackage are in edit mode; afterwards it sets `at_trench`, reloads the layers and reminds you to save and run *Sync from template*. The trench code is suggested from `limits.trench` (when it holds a single value), otherwise from the saved `central_trench` / `trench_name`, otherwise from the folder name.

### Publish trench…

1. **Status call** (`gis.trench_status`): unknown trench → clear error; fetches the trench's `ctx_pattern`.
2. **Local pre-check** ([`central_precheck.py`](archaeotrench_utilities/central_precheck.py)) — one line per feature, nothing is sent while it is not empty:

   | Code | Meaning |
   |---|---|
   | `invalid_geometry` | GEOS-invalid (reason and coordinates shown) |
   | `multipart` / `empty_geometry` | not a single non-empty part |
   | `missing_uuid` / `duplicate_uuid` | identity problems |
   | `empty_context` | `context` blank (all tables but `limits`) |
   | `foreign_trench` | `trench` differs from the one being published |
   | `context_pattern` | context does not match the trench's `ctx_pattern` (Python `re.fullmatch`; if the regex is PostgreSQL-only syntax the server decides) |
   | `missing_table` | layer not found |

3. **Payload** ([`central_payload.py`](archaeotrench_utilities/central_payload.py)): the five tables as JSON, geometry as hex WKB under key `geom`; sent in a single `SELECT gis.publish_trench(…)` with the JSON in a random dollar-quote.
4. **Server** (one transaction): schema version must equal `gis.meta.schema_version` (`ATU_SCHEMA_MISMATCH`); trench must exist; a row lock on `trench_revisions`, then `base_revision` must equal the current one unless `force` (`ATU_REVISION_CONFLICT`, naming who published and when); the payload is staged with `jsonb_populate_recordset` (SRID taken from the column type); checks for missing/duplicate uuid, uuid belonging to another trench, context pattern; **upsert only rows that really changed** (`IS DISTINCT FROM`), delete rows no longer present; no change → **no new revision**; otherwise revision + 1 and a row in `gis.publications`.
5. On success the client writes `central_trench`, `base_revision`, `base_fingerprint`, `last_publish_at`. The answer carries `lock` when somebody else holds the soft lock, and the summary says so.

The dialog blocks publishing while layers have unsaved edits, and on `ATU_REVISION_CONFLICT` asks *Publish anyway* (naming the other person) before overwriting.

### Download trench…

`gis.download_trench` returns the trench in the payload shape, sorted by `uuid`, plus the revision and the fingerprint recorded at publish time. The client ([`central.download_trench`](archaeotrench_utilities/central.py), [`central_apply.py`](archaeotrench_utilities/central_apply.py)):

1. needs `uuid`/`trench` (else *Prepare trench…*) and the template's attribute columns (else *Sync from template*);
2. refuses when the GeoPackage is dirty (`ATU_LOCAL_DIRTY`) unless *Download anyway*;
3. does nothing (and makes no backup) when the revision is the one already held and the copy is clean;
4. makes a `*.bak.gpkg` through the SQLite **backup API** (consistent with WAL);
5. applies the data as a **diff by `uuid`** in one SQLite transaction: unchanged features are skipped (their `fid` stays), changed ones updated, new ones inserted, features no longer central deleted. The R-tree triggers are kept working by registering real `ST_IsEmpty`/`ST_MinX`/`ST_MaxX`/`ST_MinY`/`ST_MaxY` functions on the connection (bbox read from the blob), geometry blobs are written with an XY envelope. Any error rolls back;
6. recomputes the fingerprint and writes `base_revision`, `base_fingerprint`, `last_download_at`; the result tells whether the local fingerprint equals the one recorded by the server (a mismatch is only informative: different rounding or a forced publish).

Layers must not be in edit mode; after the write the dialog reloads them.

### Status and lock…

`gis.trench_status` feeds the dialog: site, numbering pattern, central revision with who/when, the local base revision and whether a newer one exists, the lock, `current_user`, central `schema_version`. The lock is a **soft lock** — informative, it never blocks publish or download (the revision check protects the data). `take_trench` refreshes your own lock (and note); on somebody else's it raises `ATU_LOCKED` (holder, since when, note) unless `force`, which the dialog asks you to confirm; `release_trench` behaves alike. The *Test* button in Settings compares the central `schema_version` (and `template_commit`, if recorded) with the local ones.

### Error codes

| Code | Raised by | Message to the user |
|---|---|---|
| `ATU_SCHEMA_MISMATCH` | publish, download | local vs central template version → *Sync from template* |
| `ATU_UNKNOWN_TRENCH` | all | trench not registered |
| `ATU_NOT_PUBLISHED` | download | nothing published yet |
| `ATU_NO_SCHEMA` | all | the schema `gis` (or one of its functions) is missing or out of date on the server → *Set up repository…* |
| `ATU_PERMISSION` | all | the PostgreSQL role is not allowed to do this (typically changing objects created by another role) |
| `ATU_NO_POSTGIS` / `ATU_NO_GIS_SCHEMA` / `ATU_NO_CREATE` | installer | PostGIS or the schema `gis` is missing, or the role lacks `USAGE, CREATE` on it: the server set-up must provide it (message has the GRANT) |
| `ATU_OUT_OF_SCOPE` | installer | the script to send touches something outside schema `gis`: refused, nothing sent |
| `ATU_REVISION_CONFLICT` | publish | who published, when, which revision |
| `ATU_INVALID_GEOMETRY` | publish (trigger) | table, context, GEOS reason |
| `ATU_CONTEXT_PATTERN` | publish | context, table, expected pattern |
| `ATU_CONTEXT_OTHER_TRENCH` | publish (trigger) | context, table, the trench that owns the number |
| `ATU_MISSING_UUID`, `ATU_DUPLICATE_UUID`, `ATU_UUID_OTHER_TRENCH`, `ATU_PAYLOAD_INCOMPLETE` | publish | integrity problems (normally caught by the pre-check) |
| `ATU_LOCKED` | take/release | holder and since when |
| `ATU_SECTION_REVISION_CONFLICT`, `ATU_SECTION_LOCKED`, `ATU_SECTION_NOT_PUBLISHED`, `ATU_UUID_OTHER_SECTION` | section publish / lock / download | the section counterparts of the codes above |
| `ATU_SECTION_NAME`, `ATU_SECTION_NAME_CLASH`, `ATU_SECTION_PATTERN` | section publish / lock | invalid name, same name ignoring case as an existing section, name outside the trench's `sec_pattern` |
| client-side: `ATU_PRECHECK`, `ATU_LOCAL_DIRTY`, `ATU_NOT_PREPARED` | plugin | problems list / unpublished changes / missing columns |
| client-side: `ATU_NO_CONNECTION`, `ATU_OTHER_SERVER` | plugin | no connection chosen in Settings / the connection points to another server than the one last used by this GeoPackage |

### Sections in the central repository

A section ([Sections of a trench](#sections-of-a-trench)) is published and downloaded **independently of the trench plan**: key `(trench, section)`, own revision, fingerprint and soft lock. Several people can work on different sections of the same trench; only the same section needs the revision guard.

- **Tables**: `gis.sections` (PK `(trench, section)`, FK on `gis.trenches` with `ON UPDATE CASCADE`, unique per trench ignoring case), `gis.section_revisions`, `gis.section_locks`, and one feature table per section layer: `sec_contexts`, `sec_detail`, `sec_limits`, `sb_section_line`, `sb_annotations`, `sb_section_ln`, `sb_section_elevations`, `sb_section_plg`. The three that would clash with the plan tables get a `sec_` prefix. Every row has `uuid`, `trench`, `section`. Publications share `gis.publications` (column `section`; NULL = a trench).
- **Coordinate spaces**: `sb_section_line` and `sb_annotations` are plan coordinates (SRID 6870). The other six hold **local 2D coordinates** (x = distance along the section, y = elevation) and have **SRID 0**: they are not georeferenced and must never be mixed with the plan tables in spatial queries.
- **Functions**: `gis.publish_section`, `gis.download_section`, `gis.section_status`, `gis.take_section`, `gis.release_section` (and the helper `gis.ensure_section`). Same guarantees as the trench ones: one call, one transaction, upsert by uuid, deletion of what is gone, revision guard, `p_force`, the lock never blocks.
- **Registration**: a section is registered by its first publish or lock; its **trench must already be registered** (`ATU_UNKNOWN_TRENCH`). The name is checked on the server as in the plugin (1–30 characters, none of `\ / : * ? " < > |`, no trailing dot, unique per trench ignoring case); a trench may define a POSIX `sec_pattern` for new section names (`central_admin.register_trench(…, sec_pattern=…)`; `None` leaves it unchanged, `""` clears it).
- **Versions**: sections follow the *section* template: `gis.meta.section_schema_version` must equal the section GeoPackage's `template_version` (written by *Set up repository…* from `types/section`). The plan keeps `schema_version`.
- **No context numbers**: section features take no part in `gis.context_owner`; `context` in a section is only a label.
- **Client**: `central_section.py` — `section_status`, `take_section`, `release_section`, `prepare_section` (fills blank `uuid`/`trench`/`section`, safe to repeat; publish does it first), `local_state`, `publish_section`, `download_section`. The local pre-check is `central_precheck.check_section` (missing/duplicate uuid, rows of another trench or section, empty/multipart/invalid geometry). **Dialogs**: *Publish*, *Download* and *Status and lock* start with a **“Publish / Download / Unit” selector** listing the trench plan and every section of the project (the section of the active layer is preselected); choosing a section switches the dialog to the section functions (trench read-only, taken from the section's settings). *Prepare trench* is not needed for sections (publish fills blank identity itself). *Set up repository…* shows, for each trench, how many sections it has and its section-name pattern, and the *Register trench* form has a *Section names* field (needs script revision 5).
- Renaming a section or a trench is a server operation (`UPDATE gis.sections SET section = …` cascades to every table); the client has no command for it.

### Measured size and speed

On a local PostGIS (Docker), through the real QGIS `executeSql` path: 1,000 features ≈ 0.8 MB in 0.08 s; 10,000 ≈ 7.3 MB in 0.5 s; 50,000 ≈ 36 MB in 2.4 s. Slow or unstable networks have **not** been measured, and calls still run on the main thread without progress bar or timeout.

### Not done yet

*Save schema to template* for section GeoPackages, a list of the sections of a trench on the server (only their count is shown), a client command to rename a section, row-level security and per-trench membership, history of revisions, BraDypUS views (and the QA views that depend on them), read-only download of a whole site, progress indicator and timeout, a test in a real (non-offscreen) QGIS window and on QGIS 3.x / Qt5.

---

## Section Builder

Automates the mechanical steps of producing an **unfolded archaeological section** from DEM-sampled elevation profiles, leaving only interpretive decisions to the user. In a trench project every section is a GeoPackage of its own created from the `section` template; outside one it works on any QGIS project, whether deployed by the plugin or not (see [Sections of a trench](#sections-of-a-trench)).

### Concept

A section is built from a **profile polyline** (`sb_section_line`) drawn in plan view. The polyline may zig-zag to follow structures that do not align on a single axis. The plugin samples **all registered DEMs** at every point along the section line and produces one profile linestring per DEM per interpretive stretch. The user draws **annotation linestrings** (`sb_annotations`) to label stretches (`part`) and to mark jog segments (`exclude = 1`); annotations do not control which DEM is sampled. The section is **unfolded** onto a single vertical plane: the X axis (`lin_x`) is the cumulative distance along the section line excluding jog segments, the Y axis (`elev`) is the elevation.

Section-space coordinates are **local 2D**, not georeferenced. The layers carry a nominal **projected CRS** (EPSG:6870 in the template; chosen at init time in a standalone section, defaulting to the project CRS) so that the section view and measure tools work in metres — a geographic CRS is rejected.

**Multi-stratum sections**: register all relevant DEMs (e.g. current ground surface, excavated layer) with **Manage DEMs…** and regenerate — the plugin samples all of them along the entire line, writing one linestring per DEM per stretch. The `dem_source` field on `sb_section_ln` records which DEM produced each linestring. To obtain a different subset, update the registered list and regenerate.

### Tables

In a trench project the tables come from the `section` template and live in the section's own GeoPackage, `sections/{trench}-{section}.gpkg` (empty at creation: nothing is dropped or recreated). In any other project they are created in `vectors.gpkg` if one is loaded, otherwise in a new `{section_name}.gpkg` next to the project file; re-initialising such a *standalone* section drops and recreates its tables (after confirmation).

The section template also holds the drawing layers `contexts`, `detail` and `limits` (section space, styled by `types/section/styles`), shown in the same group.

| Table | Geometry | Space | Description |
|---|---|---|---|
| `sb_section_line` | LineString | plan (project CRS) | Reference profile polyline, one feature per segment |
| `sb_annotations` | LineString | plan (project CRS) | Interpretive annotations snapped to the section line; label stretches (`part`) and mark jogs (`exclude = 1`) |
| `sb_section_ln` | LineString | section | Generated section linestrings, one per DEM per labeled stretch |
| `sb_section_elevations` | Point | section | Manual elevation label points |
| `sb_section_plg` | Polygon | section | Optional interpreted fills/areas |

### Workflow

1. **New section…** — in a trench project: asks only for the section name, creates its GeoPackage and adds the layers to the project in a `Section — {name}` group (Plan and Section subgroups; layers are named `… · {name}`). Elsewhere: creates the `sb_*` tables and asks for the nominal section CRS.
2. **Draw the profile polyline** (user) — one feature per segment in `sb_section_line`. Segment order follows drawing order; the optional `id` field overrides it when needed — fill on every segment or on none.
3. **Manage DEMs…** — select which raster layers to sample. All registered DEMs are sampled along the entire section line on every Generate run. The list belongs to the chosen section (see below).
4. **Draw annotations** (user) — draw linestrings in `sb_annotations` snapped to `sb_section_line`. Set `part` (interpretive label) for stretches you want to name. Mark jog segments (connections between unrelated stretches) with `exclude = 1` — these are skipped entirely and do not advance the section X axis.
5. **Generate section…** — samples all registered DEMs at a configurable interval along the entire section line (skipping jog segments) and writes linestrings to `sb_section_ln`. `lin_x` is cumulative distance along the non-jog portion of the line. Named stretches carry their `part` label; unlabeled terrain produces segments with `part = NULL`. Nodata positions produce gaps.
6. **Populate elevation labels…** — the user places points in `sb_section_elevations` near the profiles; the plugin fills their `elev` from the nearest point on `sb_section_ln` (closest-segment search in 2D section space). Existing values are manual overrides; writes are undoable in editing mode.

**Per-section settings** (`sb_registered_dems`, `sb_sample_interval`, `sb_offset_poly_offset`) are stored in the section's own `aTrench_settings`. The project variable of the same name keeps the last value used anywhere, and a section with no value of its own starts from it. Standalone sections keep these settings in project variables only. Features written by Section Builder (`sb_section_ln`, offset polygons) get `uuid`, `trench` and `section` filled in; the other layers of a section default them to the section's identity.

---

## Installation

1. Clone or download this repository.
2. Copy (or symlink) the `archaeotrench_utilities/` folder into your QGIS plugins directory:
   - **macOS / Linux**: `~/.local/share/QGIS/QGIS3/profiles/default/python/plugins/`
   - **Windows**: `%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\`
3. Enable the plugin in QGIS → *Plugins → Manage and Install Plugins*.
4. Open **Plugins → ArchaeoTrench Utilities → Template repository…** to download or clone the template.

Requires QGIS **3.16** or above (including QGIS 4.x). No additional Python dependencies — stdlib and the QGIS API only.

For the central repository you also need a PostgreSQL connection saved in QGIS (*Data Source Manager → PostgreSQL*) and chosen in **Settings → Central repository**, and the server set up as described in [Central repository](#central-repository).

**Releases.** `./release.sh [major|minor|patch|x.y.z]` bumps `metadata.txt`, commits, tags `vX.Y.Z` and pushes; the GitHub Actions workflow builds the plugin zip, which is distributed directly to the team.

---

## Template directory layout

```
~/.archaeotrench/
└── types/
    ├── plan/
    │   ├── schema.sql          ← layer definitions (text DDL)
    │   └── styles/
    │       ├── default/
    │       │   ├── contexts.qml
    │       │   ├── detail.qml
    │       │   ├── elev_change.qml
    │       │   ├── elevations.qml
    │       │   └── limits.qml
    │       └── <custom-set>/   ← additional style sets
    │           └── ...
    └── section/
        ├── schema.sql
        └── styles/
```

The template is maintained in a separate repository ([lad-sapienza/caj-archeo-trench](https://github.com/lad-sapienza/caj-archeo-trench)) and is downloaded or cloned into `~/.archaeotrench/` on first use.

---

## schema.sql format

Each layer is declared with SQL comments carrying its spatial metadata, followed by a `CREATE TABLE` for the non-geometry fields:

```sql
-- template_version: 2026-12-20

-- layer: elevations
-- geometry: Point
-- crs: EPSG:6870
-- geometry_column: geom
CREATE TABLE elevations (
    elevation REAL,
    context TEXT(20),
    uuid TEXT(36),
    trench TEXT(30)
);

-- layer: contexts
-- geometry: Polygon
-- crs: EPSG:6870
-- geometry_column: geom
CREATE TABLE contexts (
    context TEXT(30),
    context_type TEXT(100),
    uuid TEXT(36),
    trench TEXT(30)
);
```

Field types map to QGIS/OGR types: `TEXT(n)` → string, `REAL` → double, `INTEGER` → int. The geometry column is handled by OGR; the SQL comment tells the plugin which column name to use.

---

## GeoPackage schema (plan type)

CRS: **EPSG:6870** (ETRS89 / Albania TM 2010)

| Layer | Geometry | Fields |
|---|---|---|
| `contexts` | Polygon | `context TEXT(30)`, `context_type TEXT(100)`, `uuid TEXT(36)`, `trench TEXT(30)` |
| `detail` | Polygon | `context TEXT(30)`, `material TEXT(255)`, `measures_cm TEXT`, `uuid`, `trench` |
| `elev_change` | LineString | `context TEXT(30)`, `uuid`, `trench` |
| `elevations` | Point | `elevation REAL`, `context TEXT(20)`, `uuid`, `trench` |
| `limits` | Polygon | `trench TEXT(30)`, `uuid TEXT(36)` |
| `aTrench_settings` | — | key/value store (see Settings; renamed from the legacy `_meta` on first access) |
| `aTrench_context_sets` | — | saved context sets of the Context browser (`name`, `context`) |

`aTrench_settings` and `aTrench_context_sets` are written with `sqlite3` and are **not** registered in `gpkg_contents`, so *Save schema to template* ignores them. `uuid` and `trench` are filled by form defaults (`uuid()` and `@at_trench`) and are read-only in the forms.

---

## Project types

| Type | Description |
|---|---|
| `plan` | Top-down plan view |
| `section` | One section of a trench (its own GeoPackage, in the trench's `sections/` folder) |

The type is written to `aTrench_settings` → `project_type` inside the GeoPackage at deploy time and drives all subsequent sync and export operations.

---

## Sections of a trench

*Trench* is the name of the container unit throughout the plugin, but it may as well be a tomb, a site or any other excavation unit.

A trench has one plan GeoPackage (`vectors.gpkg`, type `plan`) and any number of sections. **A section is its own GeoPackage**, created from the `section` template by *Section Builder → New section…* and stored as `sections/{trench}-{section}.gpkg`. It is linked to the trench through its `aTrench_settings` (`project_type = section`, `trench_name` = parent trench, `section` = name). Every table of a section carries `uuid`, `trench` and `section`.

The section name is free text but it is a strong identifier — together with the trench it will be the key of the section in the central repository. It is therefore validated: 1–30 characters, none of `\ / : * ? " < > |`, no trailing dot, and unique within the trench ignoring case. The file name is derived from it (other characters become `_`).

Layers of section GeoPackages are named `… · {section}` and styled from `types/section/styles`; style-set changes never apply plan styles to them. *Deploy new trench…* now always creates a plan; the *Central repository*, *Sync from template* and *Save schema to template* commands still work on `vectors.gpkg` only and do not touch sections yet.

---

## QGIS project structure

Each deployed project has a single **Gen** group containing all base layers in draw order (limits → elev_change → contexts → detail → elevations). Context sets are added later from the **Context browser**; projects made with the old *Add context…* action keep their per-context groups, which are ordinary layers.

QML matching uses longest-stem substring: `elevations.qml` matches both `Elevations` and `c100 Elevations`.

---

## Module overview

| Module | Role |
|---|---|
| `plugin.py` | QGIS entry point, menu + toolbar construction, action state management |
| `deploy.py` | Orchestrates GeoPackage creation and project generation |
| `schema.py` | Parses `schema.sql`, builds GeoPackage via `QgsVectorFileWriter` |
| `project_builder.py` | Programmatic QGIS project generation (layers, groups, styles, save) |
| `sync.py` | Schema diff + style sync: template → open project |
| `export_schema.py` | Schema + style export: open project → template |
| `context.py` | Shared helpers: trench GeoPackage lookup, project type |
| `context_browser.py` | Context browser logic: set groups, provider filters, saved sets (pure helpers testable without QGIS) |
| `dock_context_browser.py` | Context browser dock panel + `ContextSetWatcher` (Layers-panel indicators, rename sync) |
| `dialog_settings.py` | Settings dialog (project + template config, adopt flow) |
| `styles.py` | QML file resolution and application; style-set enumeration |
| `quota.py` | DEM-based elevation auto-population; safe layer-ID pattern |
| `git_manager.py` | Template directory resolution, ZIP download, git operations |
| `sections.py` | Sections of a trench: naming rules, section GeoPackage creation, discovery in the project, per-section settings, identity defaults |
| `sb_project.py` | Section Builder: adding a section to a trench, standalone init with `sb_*` table creation, DEM widget configuration |
| `dialog_sb_common.py` | Section picker shared by the Section Builder dialogs |
| `sb_generate.py` | Section Builder: DEM sampling along annotations, lin_x calculation, `sb_section_ln` output |
| `sb_elevations.py` | Section Builder: elevation label population by closest-segment search on `sb_section_ln` |
| `central.py` | Central repository: connection setting and server identity, `executeSql` transport, publish / download / status / lock, error mapping and messages |
| `central_payload.py` | Central repository: GeoPackage → canonical payload and fingerprint (stdlib only) |
| `central_precheck.py` | Central repository: local pre-checks before publishing (geometry, uuid, context, trench, numbering pattern) |
| `central_apply.py` | Central repository: diff-by-uuid write of a downloaded trench into the GeoPackage (one transaction, working R-tree functions) |
| `central_section.py` | Central repository: sections — status, soft lock, prepare, publish, download (client of `gis.publish_section` & co) |
| `central_migrate.py` | Central repository: prepare an existing GeoPackage (uuid/trench columns, backup, restore on failure) |
| `dialog_central_prepare.py` / `dialog_central_publish.py` / `dialog_central_download.py` / `dialog_central_status.py` | Prepare, Publish, Download and Status-and-lock dialogs |
| `central_admin.py` / `dialog_central_admin.py` | Central repository: fixed scope (`gis` only, checked before sending), precondition checks, install/update from the bundled script, register trenches |
| `sql/gis_schema.sql` | The central PostGIS schema and functions, bundled in the plugin zip |
| `central_widgets.py` | Read-only "which server" bar shared by the central dialogs (link to Settings) |
| `icons.py` | Theme-aware Tabler icon loading (palette-based SVG recolouring) |
| `compat.py` | Qt5 / Qt6 / QGIS 3 / QGIS 4 compatibility shims |

Each `sb_*`/feature module has a matching `dialog_*.py` with its UI.

### Tests

Run them with the Python that QGIS uses (in the QGIS Python console: `import sys; sys.executable`; on macOS `…/QGIS-final-<x>.app/Contents/MacOS/python`), with `QT_QPA_PLATFORM=offscreen`. Each prints one `ok`/`FAIL` line per check and ends with `ALL OK`.

| Test | Needs | Covers |
|---|---|---|
| `tests/test_central_precheck.py <gpkg> <workdir>` | a real trench GeoPackage | every pre-check code, with reasons |
| `tests/test_central_migrate.py <gpkg> <workdir>` | the template in `~/.archaeotrench` (copied to a redirected `HOME`) | deploy defaults, Prepare: backup, restore on failure, idempotency, geometries unchanged |
| `tests/test_central_publish.py <gpkg> <workdir>` | Docker | publish, conflict, forced publish, schema/trench errors, scrubbed passwords, transport timings |
| `tests/test_central_download.py <gpkg> <workdir>` | Docker | dirty guard, backup, diff write, R-tree consistency, rollback, fingerprints |
| `tests/test_central_context_unique.py <gpkg> <workdir>` | Docker | context numbers unique across trenches: plain SQL refused, two simultaneous claims, back-fill, pre-check, release and move of a number, old server |
| `tests/test_central_lock.py <gpkg> <workdir>` | Docker | site, numbering pattern (local and server), soft lock with two roles |
| `tests/test_central_install.py <workdir>` | Docker | scope check, no PostGIS / no schema / no CREATE refused (nothing created, even for a superuser), bdus-ops-like role installs, BraDypUS-like table untouched, idempotent, update path, trench registration (needs no GeoPackage) |
| `tests/test_central_section.py . <workdir>` | Docker | sections: publish, download, independence of sections, revision guard, locks with two roles, name rules (clash, pattern, invalid), template versions, server-side renames — builds its own fake template, needs no GeoPackage |
| `tests/test_sections.py . <workdir>` | — | local sections: naming, section GeoPackages, groups and layers, per-section settings, Section Builder identity fields, dialogs' section picker, standalone mode |
| `tests/proto_central.py <gpkg>` | Docker (QGIS-free) | server-side checks and scaling timings |
| `tests/test_context_browser.py . <workdir>` | — | the Context browser (**currently stops at a pre-existing Qt6 error** in `setCheckState` with an integer) |

The Docker tests start a throw-away `postgis/postgis:16-3.4-alpine` on `localhost:55433`, redirect `HOME` into the work directory and use a **private QGIS settings name**, so the test connections never reach your real QGIS profile (QGIS settings do not follow `HOME` on macOS). They stop only the container they started.

---

## Notes

- All template files are plain text — `schema.sql` and QML files can be reviewed and merged in any git client.
- Layer symbology is embedded in the `.qgz` like in any QGIS project: opening a project never alters saved styles. Template QMLs are applied only by explicit plugin actions (deploy, Sync from template, Context browser, switch style set), so per-trench style customisations survive until you deliberately sync.
- The plugin never stores direct layer references across Qt event boundaries; it uses layer IDs and looks layers up from `QgsProject` on demand, avoiding crashes during QGIS shutdown.
- Icons are [Tabler Icons](https://tabler.io/icons) (MIT license, see `archaeotrench_utilities/icons/LICENSE`), recoloured at runtime to follow the active QGIS theme.
- Developed at [LAD-Sapienza](https://lad.saras.uniroma1.it) for the Çuka e Ajtoit excavation project. Not intended for the QGIS Plugin Repository — distributed directly to the team.
