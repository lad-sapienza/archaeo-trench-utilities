"""Layer-level sync of the active QGIS project from the plugin template.

Workflow:
  1. inspect_project()  — diff each loaded layer against schema.sql and
                          the template QML files; return a list of LayerStatus
  2. sync_layers()      — apply selected changes (ALTER TABLE + style reload)
                          directly on QgsProject.instance()
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import schema as schema_mod
from . import git_manager
from .styles import _build_qml_index, _match_qml, DEFAULT_STYLE_SET

STATUS_OK       = "ok"
STATUS_SCHEMA   = "schema"   # missing columns
STATUS_STYLE    = "style"    # style differs / not yet applied from template
STATUS_BOTH     = "both"
STATUS_UNKNOWN  = "unknown"  # layer table not in schema.sql (e.g. aTrench_settings)


@dataclass
class LayerStatus:
    layer_id:        str
    layer_name:      str
    table_name:      str
    missing_columns: list = field(default_factory=list)   # [(name, sql_type)]
    style_qml:       Optional[Path] = None                # template QML path
    style_differs:   bool = False
    gpkg:            str = ""                             # GeoPackage of the layer
    project_type:    str = "plan"                         # plan | section (picks schema + styles)


def available_style_sets(project_type) -> list[str]:
    """Sorted style set names in the template; project_type may be one type or a list of them."""
    types = [project_type] if isinstance(project_type, str) else list(project_type)
    found: set = set()
    for t in types:
        styles_root = git_manager.get_template_dir(t) / "styles"
        if styles_root.is_dir():
            found.update(d.name for d in styles_root.iterdir() if d.is_dir())
    return sorted(found) or [DEFAULT_STYLE_SET]


def qml_index_for(project_type: str, style_set: str) -> dict:
    """stem → QML path of a style set of one template type (empty if it has none)."""
    styles_dir = git_manager.get_template_dir(project_type) / "styles" / style_set
    return _build_qml_index(styles_dir) if styles_dir.is_dir() else {}


def project_types(project=None) -> list[str]:
    """Types (plan / section) of the plugin GeoPackages loaded in the project."""
    from qgis.core import QgsProject
    project = project or QgsProject.instance()
    found = []
    for gpkg in _project_gpkgs(project):
        t = _read_meta(gpkg, "project_type") or "plan"
        if t not in found:
            found.append(t)
    return found or ["plan"]


def inspect_project(style_set: str = DEFAULT_STYLE_SET) -> tuple[list, str | None]:
    """Inspect the active QGIS project and return per-layer sync status.

    Returns (statuses, error_message).
    error_message is None on success, or a string describing why inspection failed.
    """
    from qgis.core import QgsProject, QgsVectorLayer

    project = QgsProject.instance()

    # A project can hold the trench plan and several sections: every layer is checked
    # against the template of ITS GeoPackage (plan or section).
    if not _project_gpkgs(project):
        return [], "No GeoPackage (vectors.gpkg) found in the current project."

    templates: dict = {}      # project_type → (schema_layers, qml_index) | error string
    statuses = []
    error = None

    for layer in project.mapLayers().values():
        if not isinstance(layer, QgsVectorLayer):
            continue
        gpkg_path = layer.source().split("|")[0]
        if not gpkg_path.lower().endswith(".gpkg"):
            continue
        table_name = _layer_table_name(layer)
        if not table_name:
            continue
        project_type = _read_meta(gpkg_path, "project_type") or "plan"
        if project_type not in templates:
            schema_path = git_manager.get_template_dir(project_type) / "schema.sql"
            if schema_path.exists():
                templates[project_type] = (
                    {ld['name'].lower(): ld for ld in schema_mod.parse_schema(str(schema_path))},
                    qml_index_for(project_type, style_set))
            else:
                templates[project_type] = None
                error = f"Template schema not found: {schema_path}"
        if templates[project_type] is None:
            continue
        schema_layers, qml_index = templates[project_type]
        if table_name.lower() not in schema_layers:
            continue
        layer_def = schema_layers[table_name.lower()]

        # Schema diff: find columns present in schema.sql but not in the GPKG
        geom_col = layer_def.get('geometry_column', 'geom')
        existing_cols = _gpkg_columns(gpkg_path, table_name, exclude={geom_col, 'fid'})
        missing = [
            (f['name'], f['sql_type'])
            for f in layer_def.get('fields', [])
            if f['name'].lower() not in existing_cols
        ]

        # Style diff: match a template QML to this layer
        qml = _match_qml(layer.name(), qml_index)

        statuses.append(LayerStatus(
            layer_id=layer.id(),
            layer_name=layer.name(),
            table_name=table_name,
            missing_columns=missing,
            style_qml=qml,
            style_differs=qml is not None,  # always offer template style as an option
            gpkg=gpkg_path,
            project_type=project_type,
        ))

    if not statuses and error:
        return [], error

    return statuses, None


def sync_layers(
    layer_ids: list[str],
    style_set: str = DEFAULT_STYLE_SET,
    qml_overrides: dict | None = None,
) -> tuple[bool, str]:
    """Apply schema and style sync for the given layer IDs.

    Operates on QgsProject.instance(). Applies ALTER TABLE for missing columns
    and reloads the template QML style for each selected layer.

    qml_overrides maps layer_id → Path | None. When provided for a layer it
    takes precedence over auto-matching; None means skip style for that layer.

    Returns (success, summary_message).
    """
    from qgis.core import QgsProject, QgsVectorLayer
    from .deploy import write_setting
    from datetime import date as _date

    project = QgsProject.instance()
    if not _project_gpkgs(project):
        return False, "No GeoPackage found in the current project."

    templates: dict = {}      # project_type → (schema_layers, qml_index, schema_path)
    id_set = set(layer_ids)
    schema_changes = []
    style_changes  = []
    errors         = []
    synced_tables: set = set()
    touched: dict = {}        # gpkg → project_type

    for layer in project.mapLayers().values():
        if layer.id() not in id_set:
            continue
        if not isinstance(layer, QgsVectorLayer):
            continue
        gpkg_path = layer.source().split("|")[0]
        table_name = _layer_table_name(layer)
        if not table_name or not gpkg_path.lower().endswith(".gpkg"):
            continue
        project_type = _read_meta(gpkg_path, "project_type") or "plan"
        if project_type not in templates:
            schema_path = git_manager.get_template_dir(project_type) / "schema.sql"
            if not schema_path.exists():
                errors.append(f"template schema not found: {schema_path}")
                templates[project_type] = None
            else:
                templates[project_type] = (
                    {ld['name'].lower(): ld for ld in schema_mod.parse_schema(str(schema_path))},
                    qml_index_for(project_type, style_set), schema_path)
        if templates[project_type] is None:
            continue
        schema_layers, qml_index, schema_path = templates[project_type]
        if table_name.lower() not in schema_layers:
            continue
        touched[gpkg_path] = (project_type, schema_path)

        layer_def = schema_layers[table_name.lower()]
        geom_col  = layer_def.get('geometry_column', 'geom')

        # --- Schema: ALTER TABLE for each missing column (once per table and GeoPackage) ---
        key = (gpkg_path, table_name.lower())
        if key not in synced_tables:
            synced_tables.add(key)
            existing_cols = _gpkg_columns(gpkg_path, table_name, exclude={geom_col, 'fid'})
            added_cols = []
            con = sqlite3.connect(gpkg_path)
            try:
                for f in layer_def.get('fields', []):
                    if f['name'].lower() not in existing_cols:
                        con.execute(
                            f"ALTER TABLE {table_name} "
                            f"ADD COLUMN {f['name']} {f['sql_type']}"
                        )
                        added_cols.append(f"{f['name']} {f['sql_type']}")
                        where = (f"{Path(gpkg_path).name} / {table_name}"
                                 if project_type == "section" else table_name)
                        schema_changes.append(f"{where}: + {f['name']} {f['sql_type']}")
                con.commit()
            except Exception as exc:
                errors.append(f"{table_name} schema: {exc}")
            finally:
                con.close()

            # Refresh QGIS field cache for every layer referencing this table
            # so new columns appear immediately without a project reload.
            if added_cols:
                for lyr in project.mapLayers().values():
                    if isinstance(lyr, QgsVectorLayer):
                        if ((_layer_table_name(lyr) or "").lower() == table_name.lower()
                                and lyr.source().split("|")[0] == gpkg_path):
                            lyr.updateFields()

        # --- Style: load template QML (override takes precedence over auto-match) ---
        if qml_overrides is not None:
            qml = qml_overrides.get(layer.id())  # None means skip style
        else:
            qml = _match_qml(layer.name(), qml_index)
        if qml:
            try:
                layer.loadNamedStyle(str(qml))
                if project_type == "section":
                    # loading a QML wipes the identity defaults of section layers
                    from . import sections
                    sections.apply_identity_defaults(layer)
                layer.triggerRepaint()
                style_changes.append(layer.name())
            except Exception as exc:
                errors.append(f"{layer.name()} style: {exc}")

    for gpkg_path, (project_type, schema_path) in touched.items():
        version = schema_mod.get_template_version(str(schema_path))
        if version:
            write_setting(gpkg_path, "template_version", version)
        write_setting(gpkg_path, "last_sync_date", _date.today().isoformat())

    # A trench-local styles/ copy (made by older deploys) takes priority over
    # the template whenever the plugin applies styles (switch style set, add
    # context), shadowing template updates. Move it out of the way as a backup.
    style_note = None
    plan_gpkgs = [g for g, (t, _p) in touched.items() if t == "plan"]
    local_styles = Path(plan_gpkgs[0]).parent / "styles" if plan_gpkgs else None
    if local_styles is not None and local_styles.is_dir():
        backup = local_styles.with_name(
            f"styles_backup_{_date.today().isoformat()}")
        n = 1
        while backup.exists():
            backup = local_styles.with_name(
                f"styles_backup_{_date.today().isoformat()}_{n}")
            n += 1
        try:
            local_styles.rename(backup)
            style_note = (
                f"Local styles folder renamed to '{backup.name}' — it would "
                "shadow the template when applying styles. Delete the backup "
                "once everything looks right."
            )
        except OSError as exc:
            errors.append(f"local styles folder: {exc}")

    # Persist active style set so it is re-applied on every project load
    if style_changes:
        from qgis.core import QgsProject, QgsExpressionContextUtils
        from .styles import PROJECT_VAR_STYLE
        QgsExpressionContextUtils.setProjectVariable(
            QgsProject.instance(), PROJECT_VAR_STYLE, style_set
        )

    lines = []
    if schema_changes:
        lines.append("Schema changes applied:")
        lines.extend(f"  • {c}" for c in schema_changes)
    else:
        lines.append("Schema: already up to date.")
    if style_changes:
        lines.append(f"Styles updated: {', '.join(style_changes)}")
    if style_note:
        lines.append(style_note)
    if errors:
        lines.append("Errors:")
        lines.extend(f"  ✗ {e}" for e in errors)

    return not errors, "\n".join(lines)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _find_gpkg(project) -> str | None:
    from qgis.core import QgsVectorLayer
    for layer in project.mapLayers().values():
        if not isinstance(layer, QgsVectorLayer):
            continue
        source = layer.source().split("|")[0]
        if source.endswith(".gpkg") and Path(source).name == "vectors.gpkg":
            return source
    for layer in project.mapLayers().values():
        if not isinstance(layer, QgsVectorLayer):
            continue
        source = layer.source().split("|")[0]
        if source.endswith(".gpkg"):
            return source
    return None


def _project_gpkgs(project) -> list[str]:
    """GeoPackages of the project that carry plugin settings (trench plan and sections)."""
    from qgis.core import QgsVectorLayer
    out: list[str] = []
    for layer in project.mapLayers().values():
        if not isinstance(layer, QgsVectorLayer):
            continue
        source = layer.source().split("|")[0]
        if source.lower().endswith(".gpkg") and source not in out and Path(source).exists():
            if _read_meta(source, "project_type") or Path(source).name == "vectors.gpkg":
                out.append(source)
    return out


def _layer_table_name(layer) -> str | None:
    """Extract the GeoPackage table name from a layer's datasource string."""
    source = layer.source()
    if "|layername=" in source:
        return source.split("|layername=")[1].split("|")[0]
    return None


def _read_meta(gpkg_path: str, key: str) -> str | None:
    from .deploy import read_setting
    return read_setting(gpkg_path, key)


def _gpkg_columns(gpkg_path: str, table_name: str, exclude: set) -> set:
    """Return lowercase column names for a GeoPackage table, minus excluded names."""
    try:
        con = sqlite3.connect(gpkg_path)
        cols = {
            r[1].lower()
            for r in con.execute(f"PRAGMA table_info({table_name})").fetchall()
            if r[1].lower() not in {e.lower() for e in exclude}
        }
        con.close()
        return cols
    except Exception:
        return set()
