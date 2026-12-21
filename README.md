![archaeoTrench Utilities by LAD](assets/at-banner-750×250.png)

# archaeoTrench Utilities

A QGIS plugin for managing archaeological excavation projects. It automates the full lifecycle of a trench project: creating a standardised GeoPackage and QGIS project from a shared text-based template, keeping projects in sync as the template evolves, adding new excavation-context layer groups, and publishing template changes back to a shared GitHub repository.

It also includes **Section Builder**, an independent tool that automates the production of unfolded archaeological sections from DEM-sampled elevation profiles — including multi-stratum sections sampled from multiple DEMs.

Developed at [LAD — Laboratorio di Archeologia Digitale](https://lad.saras.uniroma1.it), Sapienza University of Rome.

---

## How it works

The plugin separates **template** from **project**:

- The **template** (stored in `~/.archaeotrench/`) defines the layer schema (`schema.sql`) and visual styles (QML files). It is text-based, fully diff-able, and can be shared via a git repository.
- A **trench project** is a self-contained folder with a GeoPackage (`vectors.gpkg`) and a QGIS project file (`.qgz`), generated from the template at deploy time.

The two can diverge as fieldwork progresses and the schema evolves. The plugin provides tools to reconcile them in both directions.

---

## Features

All actions are available both from **Plugins → ArchaeoTrench Utilities** and from a dedicated **toolbar**, so frequent operations are one click away. Icons are from [Tabler Icons](https://tabler.io/icons) (MIT) and are recoloured at load time to match the active QGIS palette — they follow light and dark themes automatically.

| Menu item | What it does |
|---|---|
| **Deploy new trench…** | Create a GeoPackage + QGIS project from the template |
| **Context browser** | Side panel: context sets (e.g. phases) as layer groups; tick contexts, save, rename, switch elevations/detail on and off per set |
| **Settings…** | View/edit per-project settings and template repository URLs |
| **Auto-elevation…** | Auto-populate an elevation field by sampling a DEM raster |
| **Sync from template…** | Add missing fields and refresh styles from the template |
| **Save schema to template…** | Export the current schema and styles back to the template |
| **Template repository…** | Download, update, or publish the shared template via git / ZIP |
| **Central repository → Prepare trench…** | *Prototype.* Add and fill `uuid`/`trench` in an existing trench GeoPackage (backup first, safe to repeat) |
| **Central repository → Status and lock…** | *Prototype.* Central revision, site, who holds the trench, local changes; take or release the soft lock |
| **Central repository → Download trench…** | *Prototype.* Replace the local features with the central copy (refuses if there are unpublished local changes; backup first) |
| **Central repository → Publish trench…** | *Prototype.* Send the trench GeoPackage to the central PostGIS (see [Central repository](#central-repository-prototype)) |
| **Section Builder →** | Submenu: New section, Manage DEMs, Generate section, Populate elevation labels (see [Section Builder](#section-builder)) |

---

### Deploy new trench

Creates a new trench project from scratch:

1. Parses `schema.sql` from the template to get layer definitions (geometry type, CRS, fields).
2. Builds a fresh GeoPackage using QGIS's `QgsVectorFileWriter` — one layer per table.
3. Writes a `aTrench_settings` table inside the GeoPackage recording the trench name, project type, and template version.
4. Generates a `.qgz` QGIS project programmatically: adds all layers in a **Gen** group, applies styles from the template, and saves.

The output is a self-contained project folder (GeoPackage + `.qgz`) ready to be opened in QGIS. Styles are **not** copied into the trench folder: they always load from the template directory, which is the single source of truth — so a style update in the template reaches every trench via *Sync from template* without leaving stale local copies behind.

### Settings

A central panel with two sections:

**Project settings** — stored in the `aTrench_settings` table inside the GeoPackage:

| Field | Notes |
|---|---|
| `project_type` | `plan` or `section` — drives template selection everywhere |
| `trench_name` | Human-readable project identifier |
| `operator` | Person responsible for the project |
| `deploy_date` | Date the project was first created or adopted |
| `plugin_version` | Plugin version that last wrote the settings |
| `template_version` | Template version at last deploy or sync |
| `last_sync_date` | Date of the most recent Sync from template |

Opening Settings on a project that has no `aTrench_settings` table (e.g. an externally created GeoPackage) writes the table from scratch, effectively **adopting** that project into the plugin ecosystem. Saving can optionally trigger Sync from template immediately after.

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

## Central repository (prototype)

The plugin always edits the local GeoPackage; a central PostGIS (schema `gis`, [`sql/gis_schema.sql`](sql/gis_schema.sql)) is only the synchronisation point. **Publish trench…** replaces the trench's slice centrally in one transaction.

1. In QGIS save a PostgreSQL connection (Data Source Manager → PostgreSQL); credentials stay in QGIS. Pick it in the dialog (**Test** compares the central schema version with the GeoPackage's `template_version`).
2. **Check** runs the local pre-checks and lists, per feature, what the database would refuse: invalid or multipart geometry, missing/duplicate `uuid`, empty context, `trench` different from the one being published. **Publish** is blocked until the list is empty.
3. The GeoPackage needs `uuid` (all five layers) and `trench` (all but `limits`, which already had it) — new trenches get them from the template (version 2026-12-20: the form defaults are `uuid()` and `@at_trench`, the latter a project variable set at deploy). Older GeoPackages: run **Prepare trench…** (it makes a `*.bak.gpkg`, adds the columns, gives every feature a unique uuid, sets the trench code everywhere, and leaves geometries and the spatial index untouched), then save the project and run **Sync from template**. The trench must exist in `gis.trenches`, and `gis.meta.schema_version` must equal the template version. Publishing writes `central_trench`, `base_revision`, `base_fingerprint` and `last_publish_at` to `aTrench_settings`.
4. A copy based on an older central revision is refused (`Publish anyway` overwrites, after confirmation); a publication with no changes creates no new revision.

5. **Download trench…** is the mirror image: it reads the trench with `gis.download_trench` (read only) and applies it as a diff by `uuid` in one SQLite transaction — unchanged features are not touched (fids stay), changed ones updated, new ones inserted, features no longer central deleted; the spatial indexes are kept consistent. It refuses when the GeoPackage has unpublished local changes (its fingerprint differs from `base_fingerprint`; a freshly deployed empty GeoPackage counts as clean) unless you confirm *Download anyway*; a `*.bak.gpkg` backup (SQLite backup API, safe with WAL) is made before writing, and nothing is written when the revision is already the one you have. Layers must not be in edit mode. A GeoPackage still missing `uuid`/`trench` asks for **Prepare trench…**; missing attribute columns ask for **Sync from template**. Afterwards `base_revision`, `base_fingerprint` and `last_download_at` are updated.

6. **Site and context numbering.** `gis.trenches` has an informational `site` column and a `ctx_pattern` regex (POSIX, matched in full, e.g. `BAS-[0-9]+`; empty = no check). The context numbers of a trench must match it: the pre-check lists the offenders locally (`context number does not follow the trench numbering`) and the server refuses the publication (`ATU_CONTEXT_PATTERN`). Numbers are unique across the whole database, sites separated by prefix.
7. **Status and lock…** shows the central revision, who published it, the local base revision and whether a newer revision exists, and the lock. The lock is a **soft lock**: informative only, it never blocks publishing or downloading (the revision check protects the data). *Take trench* tells colleagues you are working on it (optional note); taking one held by someone else asks first and tells them; the publish result and the Check button mention a lock held by another person. The database role is the identity (`current_user`).

Not done yet: row-level security, history, BraDypUS views.

---

## Section Builder

Automates the mechanical steps of producing an **unfolded archaeological section** from DEM-sampled elevation profiles, leaving only interpretive decisions to the user. It is fully independent of the template system: it works on any QGIS project, whether deployed by the plugin or not.

### Concept

A section is built from a **profile polyline** (`sb_section_line`) drawn in plan view. The polyline may zig-zag to follow structures that do not align on a single axis. The plugin samples **all registered DEMs** at every point along the section line and produces one profile linestring per DEM per interpretive stretch. The user draws **annotation linestrings** (`sb_annotations`) to label stretches (`part`) and to mark jog segments (`exclude = 1`); annotations do not control which DEM is sampled. The section is **unfolded** onto a single vertical plane: the X axis (`lin_x`) is the cumulative distance along the section line excluding jog segments, the Y axis (`elev`) is the elevation.

Section-space coordinates are **local 2D**, not georeferenced. The layers carry a nominal **projected CRS** (chosen at init time, defaulting to the project CRS) so that the section view and measure tools work in metres — a geographic CRS is rejected.

**Multi-stratum sections**: register all relevant DEMs (e.g. current ground surface, excavated layer) with **Manage DEMs…** and regenerate — the plugin samples all of them along the entire line, writing one linestring per DEM per stretch. The `dem_source` field on `sb_section_ln` records which DEM produced each linestring. To obtain a different subset, update the registered list and regenerate.

### Tables

Tables are created in the project's `vectors.gpkg` if one is loaded, otherwise in a new `{section_name}.gpkg` next to the project file. Re-initialising a section drops and recreates its tables (after confirmation).

| Table | Geometry | Space | Description |
|---|---|---|---|
| `sb_section_line` | LineString | plan (project CRS) | Reference profile polyline, one feature per segment |
| `sb_annotations` | LineString | plan (project CRS) | Interpretive annotations snapped to the section line; label stretches (`part`) and mark jogs (`exclude = 1`) |
| `sb_section_ln` | LineString | section | Generated section linestrings, one per DEM per labeled stretch |
| `sb_section_elevations` | Point | section | Manual elevation label points |
| `sb_section_plg` | Polygon | section | Optional interpreted fills/areas |

### Workflow

1. **New section…** — creates the `sb_*` tables and adds the layers to the current project in a `Section — {name}` group, with Plan and Section subgroups.
2. **Draw the profile polyline** (user) — one feature per segment in `sb_section_line`. Segment order follows drawing order; the optional `id` field overrides it when needed — fill on every segment or on none.
3. **Manage DEMs…** — select which raster layers to sample. All registered DEMs are sampled along the entire section line on every Generate run. The list is saved as project variable `sb_registered_dems`.
4. **Draw annotations** (user) — draw linestrings in `sb_annotations` snapped to `sb_section_line`. Set `part` (interpretive label) for stretches you want to name. Mark jog segments (connections between unrelated stretches) with `exclude = 1` — these are skipped entirely and do not advance the section X axis.
5. **Generate section…** — samples all registered DEMs at a configurable interval along the entire section line (skipping jog segments) and writes linestrings to `sb_section_ln`. `lin_x` is cumulative distance along the non-jog portion of the line. Named stretches carry their `part` label; unlabeled terrain produces segments with `part = NULL`. Nodata positions produce gaps.
6. **Populate elevation labels…** — the user places points in `sb_section_elevations` near the profiles; the plugin fills their `elev` from the nearest point on `sb_section_ln` (closest-segment search in 2D section space). Existing values are manual overrides; writes are undoable in editing mode.

Project variables (`sb_section_name`, `sb_registered_dems`, `sb_sample_interval`) persist the dialog choices per project.

---

## Installation

1. Clone or download this repository.
2. Copy (or symlink) the `archaeotrench_utilities/` folder into your QGIS plugins directory:
   - **macOS / Linux**: `~/.local/share/QGIS/QGIS3/profiles/default/python/plugins/`
   - **Windows**: `%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\`
3. Enable the plugin in QGIS → *Plugins → Manage and Install Plugins*.
4. Open **Plugins → ArchaeoTrench Utilities → Template repository…** to download or clone the template.

Requires QGIS **3.16** or above (including QGIS 4.x). No additional Python dependencies — stdlib and the QGIS API only.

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
-- template_version: 2026-05-03

-- layer: elevations
-- geometry: Point
-- crs: EPSG:6870
-- geometry_column: geom
CREATE TABLE elevations (
    elevation REAL,
    context TEXT(20)
);

-- layer: contexts
-- geometry: Polygon
-- crs: EPSG:6870
-- geometry_column: geom
CREATE TABLE contexts (
    context TEXT(30),
    context_type TEXT(100)
);
```

Field types map to QGIS/OGR types: `TEXT(n)` → string, `REAL` → double, `INTEGER` → int. The geometry column is handled by OGR; the SQL comment tells the plugin which column name to use.

---

## GeoPackage schema (plan type)

CRS: **EPSG:6870** (ETRS89 / Albania TM 2010)

| Layer | Geometry | Fields |
|---|---|---|
| `contexts` | Polygon | `context TEXT(30)`, `context_type TEXT(100)` |
| `detail` | Polygon | `context TEXT(30)`, `material TEXT(255)` |
| `elev_change` | LineString | `context TEXT(30)` |
| `elevations` | Point | `elevation REAL`, `context TEXT(20)` |
| `limits` | Polygon | `trench TEXT(30)` |
| `_meta` | — | key/value store (see Settings) |

---

## Project types

| Type | Description |
|---|---|
| `plan` | Top-down plan view |
| `section` | Stratigraphic section / elevation view |

The type is written to `aTrench_settings` → `project_type` inside the GeoPackage at deploy time and drives all subsequent sync and export operations.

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
| `sb_project.py` | Section Builder: section init, `sb_*` table creation, DEM widget configuration |
| `sb_generate.py` | Section Builder: DEM sampling along annotations, lin_x calculation, `sb_section_ln` output |
| `sb_elevations.py` | Section Builder: elevation label population by closest-segment search on `sb_section_ln` |
| `central.py` | Central repository: saved-connection setting, one-call publish through `executeSql`, error mapping |
| `central_payload.py` | Central repository: GeoPackage → canonical payload and fingerprint (stdlib only) |
| `central_precheck.py` | Central repository: local pre-checks before publishing |
| `central_apply.py` | Central repository: diff-by-uuid write of a downloaded trench into the GeoPackage (one transaction, working R-tree functions) |
| `central_migrate.py` | Central repository: prepare an existing GeoPackage (uuid/trench columns, backup, restore on failure) |
| `dialog_central_prepare.py` / `dialog_central_publish.py` / `dialog_central_download.py` / `dialog_central_status.py` | Prepare, Publish, Download and Status-and-lock dialogs |
| `icons.py` | Theme-aware Tabler icon loading (palette-based SVG recolouring) |
| `compat.py` | Qt5 / Qt6 / QGIS 3 / QGIS 4 compatibility shims |

Each `sb_*`/feature module has a matching `dialog_*.py` with its UI.

`tests/test_central_precheck.py`, `tests/test_central_migrate.py`, `tests/test_central_publish.py`, `tests/test_central_download.py` and `tests/test_central_lock.py` (the last three need Docker; they use a private QGIS settings name so test connections never reach your profile) cover the central repository; `tests/proto_central.py` is the QGIS-free server-side check with timings.

`tests/test_context_browser.py` drives the context browser in a headless QGIS (see its docstring for how to run it).

---

## Notes

- All template files are plain text — `schema.sql` and QML files can be reviewed and merged in any git client.
- Layer symbology is embedded in the `.qgz` like in any QGIS project: opening a project never alters saved styles. Template QMLs are applied only by explicit plugin actions (deploy, Sync from template, Context browser, switch style set), so per-trench style customisations survive until you deliberately sync.
- The plugin never stores direct layer references across Qt event boundaries; it uses layer IDs and looks layers up from `QgsProject` on demand, avoiding crashes during QGIS shutdown.
- Icons are [Tabler Icons](https://tabler.io/icons) (MIT license, see `archaeotrench_utilities/icons/LICENSE`), recoloured at runtime to follow the active QGIS theme.
- Developed at [LAD-Sapienza](https://lad.saras.uniroma1.it) for the Çuka e Ajtoit excavation project. Not intended for the QGIS Plugin Repository — distributed directly to the team.
