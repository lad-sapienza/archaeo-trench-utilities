# ArchaeoTrench Utilities — notes for Claude Code

QGIS plugin of LAD-Sapienza for excavation projects (developed for Çuka e Ajtoit). User documentation is in `README.md`; `ArchaeoTrenchUtilities_START.md` is the **original brief** (when the plugin was still called CAjDeployer) and is kept for history only: where it disagrees with the code or the README, the code and the README win.

## Layout

```
archaeotrench_utilities/      the plugin package (copied/symlinked into the QGIS plugins dir)
  plugin.py                   entry point: menu, toolbar, action runners, dock + watcher lifetime
  compat.py                   Qt5/Qt6 and QGIS 3/4 shims — every Qt enum comes from here
  deploy.py schema.py project_builder.py   Deploy new trench
  sync.py export_schema.py styles.py git_manager.py   template ⇄ project
  context.py                               shared helpers (trench GeoPackage lookup, project type)
  context_browser.py dock_context_browser.py   Context browser (context sets as groups)
  quota.py dialog_quota.py                 Auto-elevation from a DEM
  central*.py dialog_central_*.py          Central PostGIS repository: prepare / publish / download / status + soft lock
  sections.py                              Sections of a trench: naming, section GeoPackage, discovery, per-section settings
  sb_*.py dialog_sb_*.py                   Section Builder (sections of a trench; standalone mode on any project)
  sql/gis_schema.sql                       central PostGIS schema (bundled; installed by central_admin.py)
  icons/ styles/                           Tabler SVG icons (recoloured at runtime), bundled QMLs
tests/                        headless tests (Context browser; central_* tests, three of them need Docker — see README)
release.sh                    bump version, tag, push → GitHub Actions builds the release zip
```

The template (`schema.sql` + QML style sets) lives outside the repo, in `~/.archaeotrench/` (cloned from `lad-sapienza/caj-archeo-trench`). It is the single source of truth for styles: never copy QMLs into trench folders.

## Conventions

- **Support QGIS 3.16 → 4.x.** No third-party Python packages: stdlib + QGIS API only. Any Qt enum, renamed method or QGIS-4 namespace change goes through `compat.py` (add a constant there rather than writing `Qt.Something` in a module).
- **Lazy QGIS imports** inside functions in logic modules, so their pure parts can be imported and tested without QGIS.
- **Never keep layer references across Qt event boundaries.** Keep layer ids (or a group custom property) and look layers up in `QgsProject` when needed — this avoids crashes on project close / QGIS shutdown.
- **Loading a QML wipes the layer's custom properties.** Don't use layer custom properties to recognise plugin layers; group custom properties and project variables survive.
- **Project variables** use the `at_` prefix (`at_active_style`, `at_dem_layer`, `at_cb_active`, …); Section Builder uses `sb_`.
- GeoPackage metadata/aux tables written with `sqlite3` (`aTrench_settings`, `aTrench_context_sets`) are **not** registered in `gpkg_contents`, so *Save schema to template* ignores them.
- UI is built in code (no `.ui` files), in English. Each feature has a logic module and a `dialog_*.py` / `dock_*.py`.
- Keep `README.md` in step with user-visible changes (menu table, feature section, module overview).

## Sections — how they work

- *Trench* is a generic name: it can also be a tomb or a site. Don't rename it (decided 2026-12-21); say "trench (or tomb, site…)" in new UI text.
- A trench = one plan GeoPackage (`vectors.gpkg`, `project_type = plan`) + N sections. **A section is its own GeoPackage** in `sections/{trench}-{section}.gpkg`, built from `types/section/schema.sql`, with `project_type = section`, `trench_name` = parent trench, `section` = name in `aTrench_settings`. Every table has `uuid`, `trench`, `section`.
- The section name is a strong identifier (central key will be `(trench, section)`): validate it only through `sections.validate_section_name`, compare with `sections.same_name` (case-insensitive; macOS/Windows file systems are).
- Discovery is by tables, not by variables: a GeoPackage with `sb_section_line` loaded in the project is a section (`sections.list_sections`). Without the `section` setting it is *legacy/standalone* (Section Builder used on any project) and its settings stay in project variables.
- Per-section settings (`sb_registered_dems`, `sb_sample_interval`, `sb_offset_poly_offset`) go through `sections.get_setting/set_setting`: own `aTrench_settings` first, project variable of the same name as default (= last value used). Never read them from the project variable directly.
- `uuid`/`trench`/`section` defaults on section layers are set in code (`apply_identity_defaults`, after the QML is loaded and again by `styles.apply_style_set`): one QML serves every section. Features created by code call `sections.apply_identity`.
- Layers are named `… · {section}`; `styles.apply_style_set` routes layers of section GeoPackages to the section template and never applies plan QMLs to them (names contain `contexts`, `limits`).
- Central dialogs (Publish/Download/Status) use `central_widgets.TargetPicker` (plan or one section) and call `central_section.*` for sections; *Sync from template* checks every layer against the template of its own GeoPackage (`sync.inspect_project`). Not done yet: *Save schema to template* for section GeoPackages (only `vectors.gpkg`), a client command to rename a section.

## Context browser — how it works

- A **context set** shown on the map = a layer-tree group named after the set, with one layer per table (`BROWSER_TABLES`: elevations, detail, contexts, elev_change) named `{table} · {set}`.
- Filtering is on the **provider** (`setSubsetString('"context" IN (...)')`), not in the renderer.
- Group custom properties: `archaeotrench/cb_set` (set name), `archaeotrench/cb_contexts` (JSON list shown), `archaeotrench/cb_dirty` (`"1"` = unsaved, group displayed as `name *`). Active set: project variable `at_cb_active`. Saved sets: table `aTrench_context_sets (name, context)` in the trench GeoPackage.
- `ContextSetWatcher` (created in `initGui`, lives with the plugin even when the dock is closed) adds the Layers-panel indicators, syncs renames done in the Layers panel to the saved set (reverting a name already in use), emits `setSelected` when a set group/layer is clicked or becomes current, and `projectChanged` on read/clear. Its `root.nameChanged` handler must stay cheap; **don't connect `root.customPropertyChanged`** — setting a property on a freshly inserted group then crashed QGIS 3.34 with a layer-tree view attached.
- The dock only edits the *active* set; ticks are debounced (150 ms) and applied by `set_group_contexts()`.
- `migrate_legacy()` turns the single `Context browser` group of the first version (vars `at_cb_layers`, `at_cb_contexts`) into an unsaved set.

### GeoPackage quirk (QGIS 3.34 / GDAL 3.8) — read before touching filters

GeoPackage layers that come back from a saved project (when the project has more than one layer of the same file) display fine, but after `setSubsetString()` every query fails with `unable to open database file` and `featureCount()` returns `-1`. `setDataSource()` doesn't help, and neither does rebuilding the layers in the `readProject` handler. Layers created in the session once the project is open work. Hence:

- `_SESSION_LAYER_IDS` records layers created by the plugin in this session (cleared by `forget_session_layers()` on project read/clear, because ids survive save/reopen).
- Any other layer is rebuilt by `_rebuild_layers()` on its first filter change: all new layers first, then all old layers removed together, then the whole group re-checked; up to three passes, because removing an old layer can break a connection a new one was sharing. A few GDAL errors in the log at that moment are expected.
- Replacing layers inside a `readProject` handler corrupted memory (QGIS aborted at the next project save): defer such work with `QTimer.singleShot(0, …)`.

Reproduced headless with plain QGIS calls (no plugin code), so it is not specific to the plugin; check whether newer QGIS releases still need it before removing the workaround.

## Central repository — notes

- The plugin only ever edits local GeoPackages; PostGIS (`gis`) is the sync point. The server function `gis.publish_trench` is the single write path; `download_trench`, `trench_status` are read only. Details, error codes and limits: README → *Central repository*.
- `gis.meta.schema_version` must equal the template's `template_version` (currently 2026-12-20): bump both together whenever the template schema changes.
- **Scope on the server is fixed: only objects inside the schema `gis`.** The plugin never creates schemas, extensions or roles, never grants/revokes, never touches other schemas (BraDypUS). The server set-up (bdus-ops `bdus app gis … --write`) provides PostGIS, the schema and a role with `USAGE, CREATE` on it; `central_admin.check_ready` verifies this and refuses otherwise. `central_admin.scope_violations` checks any script before it is sent — keep `gis_schema.sql` compliant (qualify every object with `gis.`, no `CREATE SCHEMA/EXTENSION`, no `GRANT`).
- The schema script is bundled in the package and installed by the plugin (`central_admin.py`): keep it idempotent (create if missing / create or replace, never drop) and bump its `script_revision` header **and** the final `gis.meta` upsert whenever you change it.
- Parse QGIS' `executeSql` errors only after the last `ERROR:` (QGIS echoes the whole SQL before it).
- A context number belongs to ONE trench across sites: register `gis.context_owner` (PK) claimed by trigger `atu_context_owner` on the four context tables, released by `publish_trench`; `gis.context_conflicts` backs the local pre-check. Keep the trigger and the cleanup in step when adding context tables.
- **Sections in the central repository** (script revision 5): unit `(trench, section)` with own revision/fingerprint/lock (`gis.sections`, `section_revisions`, `section_locks`; functions `publish_section`, `download_section`, `section_status`, `take_section`, `release_section`, helper `ensure_section`); client `central_section.py`. Feature tables are `sec_contexts`, `sec_detail`, `sec_limits` + the `sb_*` ones; mapping in `central_payload.SECTION_SPEC` (a *spec* = `(central table, GeoPackage table, attributes)`; the plan has `PLAN_SPEC` and every payload/apply function takes one). Section-space tables have **SRID 0** (local 2D, not georeferenced); only `sb_section_line`/`sb_annotations` are 6870. Versions: `gis.meta.section_schema_version` ↔ the section template's `template_version` (the plan keeps `schema_version`) — bump the right one when a template changes. Sections are registered by the first publish/lock (trench must exist); names are validated by `ensure_section` exactly as `sections.validate_section_name` does — keep both in step. Section features never claim context numbers. The `sec_`-prefixed names exist only because `contexts`/`detail`/`limits` would clash with the plan tables.
- The lock (`gis.trench_locks`) is **informative only** — never make it block publish/download; the revision check is the protection.
- Geometries travel as hex WKB under key `geom`; the fingerprint rounds coordinates to 3 decimals for the hash only (`central_payload.py`).
- GeoPackage R-tree triggers need real `ST_*` functions when geometries are written with plain `sqlite3` (`central_apply.connect`); non-geometry updates may use no-op stubs.
- Docker tests (`test_central_publish/download/lock/section`) must set a private `QgsApplication` organisation/application name: QGIS settings do **not** follow `HOME` on macOS and test connections would leak into the real profile.

## Tests

```bash
QT_QPA_PLATFORM=offscreen <qgis-python> tests/test_context_browser.py . /tmp/atu-test
QT_QPA_PLATFORM=offscreen <qgis-python> tests/test_sections.py . /tmp/atu-sections
```

`test_sections.py` builds its own fake template (plan + section) in a redirected HOME, deploys a trench, adds sections and drives the Section Builder dialogs; it ends with `ALL OK`. GDAL prints a few `unable to open database file` errors at project save when Section Builder has written through a provider: they happen on the unmodified code too and the data is intact.

`<qgis-python>` is the Python QGIS runs (in the QGIS Python console: `import sys; sys.executable`; on Debian/Ubuntu with the `python3-qgis` package it is the system `python3`). The test builds a throw-away GeoPackage and a fake template, redirects `HOME` into the work directory (the real `~/.archaeotrench` is never touched), drives the plugin through a minimal fake `iface` and prints one `ok`/`FAIL` line per check, ending with `ALL OK`. It is timing-sensitive around the quirk above: run it a few times after changing filter or layer-replacement code, and also without `-X faulthandler` (which hid one failure once).

Fake-iface gotchas: keep a Python reference to the `QgsLayerTreeModel` given to the `QgsLayerTreeView` (otherwise it is garbage-collected and QGIS segfaults), and map nodes to view indexes with `view.node2index()` (the view uses a proxy model).

## Release

`./release.sh [major|minor|patch|x.y.z]` bumps `metadata.txt`, commits, tags `vX.Y.Z` and pushes; `.github/workflows/release.yml` builds the zip. Distributed directly to the team, not on the QGIS plugin repository.

## Open work

- Orthophotos per set (one raster layer per set, e.g. a VRT built from the orthophotos of its contexts) — how orthophotos are organised in the field archive is still to be decided.
- Sets filled from BraDypUS phases (writing `aTrench_context_sets`).
- Context browser not yet tried on macOS or on QGIS 4 / Qt6.
