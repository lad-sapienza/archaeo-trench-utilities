"""Context browser logic for ArchaeoTrench Utilities.

Instead of adding one layer group per context (*Add context…*), the browser
keeps ONE layer per table in a "Context browser" group and rewrites the
provider filter (setSubsetString) of all of them with the selected contexts:

    "context" IN ('101', '102', …)

Because the filter is applied by the data provider, the layers really contain
only the selected contexts: attribute table, identify, selection,
zoom-to-layer and exports all honour it (unlike the renderer-based
@layer_name filter of the `filer-by-context-name` style set, where every
layer still reads the whole table and only the drawing is filtered).

Saved selections ("sets", e.g. the contexts of a phase) are stored in the
GeoPackage table aTrench_context_sets, so they travel with the data. Like
aTrench_settings, the table is not registered in gpkg_contents, so it is
ignored by *Save schema to template*.

The current selection is persisted in the project variable at_cb_contexts,
and the browser layers are tracked by id in at_cb_layers (a custom layer
property is kept too, but loading a QML style wipes custom properties, so it
is only a fallback).

As elsewhere in the plugin, layer references are never kept across Qt event
boundaries: layers are found on demand through a custom property.

The pure helpers at the top of the module (natural_key, build_filter and the
sqlite functions) do not import QGIS and can be tested without it.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field

# Tables managed by the browser, top-to-bottom in the layer tree.
# (table name, label shown in the dock)
BROWSER_TABLES = [
    ("elevations", "Elevations"),
    ("detail", "Detail"),
    ("contexts", "Contexts"),
    ("elev_change", "Elevation changes"),
]

CONTEXT_FIELD = "context"
BROWSER_GROUP = "Context browser"
LAYER_PROPERTY = "archaeotrench/context_browser_table"
PROJECT_VAR_SELECTION = "at_cb_contexts"
PROJECT_VAR_LAYERS = "at_cb_layers"      # {table: layer id}
SETS_TABLE = "aTrench_context_sets"

# Provider filter used when nothing is selected: valid SQLite, matches nothing.
EMPTY_FILTER = "0 = 1"

# Ids of the browser layers created in this QGIS session (see _recreate_layer).
_SESSION_LAYER_IDS: set = set()


# ---------------------------------------------------------------------------
# Pure helpers (no QGIS)
# ---------------------------------------------------------------------------

@dataclass
class ContextInfo:
    """One context as found in the GeoPackage."""
    context: str                                   # raw value, used in the filter
    context_type: str = ""                         # from the contexts table
    counts: dict = field(default_factory=dict)     # {table: feature count}

    @property
    def label(self) -> str:
        return f"{self.context}  ·  {self.context_type}" if self.context_type else self.context

    @property
    def tooltip(self) -> str:
        parts = [f"{t}: {n}" for t, n in self.counts.items()]
        return ", ".join(parts) if parts else "no features"


def natural_key(value: str):
    """Sort key that orders 'B2' before 'B10' and '9' before '100'."""
    return [
        (0, int(tok), "") if tok.isdigit() else (1, 0, tok.lower())
        for tok in re.split(r"(\d+)", str(value))
        if tok != ""
    ]


def quote_literal(value: str) -> str:
    """SQL string literal with single quotes doubled."""
    return "'" + str(value).replace("'", "''") + "'"


def build_filter(contexts, field_name: str = CONTEXT_FIELD) -> str:
    """Provider filter for a list of contexts (an empty list matches nothing)."""
    values = sorted({str(c) for c in contexts if c is not None}, key=natural_key)
    if not values:
        return EMPTY_FILTER
    quoted_field = '"' + field_name.replace('"', '""') + '"'
    return f"{quoted_field} IN ({', '.join(quote_literal(v) for v in values)})"


def _gpkg_feature_tables(con) -> set:
    rows = con.execute(
        "SELECT table_name FROM gpkg_contents WHERE data_type = 'features'"
    ).fetchall()
    return {r[0] for r in rows}


def _has_column(con, table: str, column: str) -> bool:
    cols = con.execute(f'PRAGMA table_info("{table}")').fetchall()
    return any(c[1] == column for c in cols)


def list_contexts(gpkg_path: str) -> list:
    """Return every context found in the browser tables, naturally sorted."""
    infos: dict = {}
    con = sqlite3.connect(gpkg_path)
    try:
        tables = _gpkg_feature_tables(con)
        for table, _label in BROWSER_TABLES:
            if table not in tables or not _has_column(con, table, CONTEXT_FIELD):
                continue
            rows = con.execute(
                f'SELECT "{CONTEXT_FIELD}", COUNT(*) FROM "{table}" '
                f'WHERE "{CONTEXT_FIELD}" IS NOT NULL AND TRIM("{CONTEXT_FIELD}") <> \'\' '
                f'GROUP BY "{CONTEXT_FIELD}"'
            ).fetchall()
            for ctx, count in rows:
                ctx = str(ctx)
                infos.setdefault(ctx, ContextInfo(ctx)).counts[table] = count

        if "contexts" in tables and _has_column(con, "contexts", "context_type"):
            rows = con.execute(
                f'SELECT "{CONTEXT_FIELD}", GROUP_CONCAT(DISTINCT context_type) '
                f'FROM contexts WHERE context_type IS NOT NULL AND context_type <> \'\' '
                f'GROUP BY "{CONTEXT_FIELD}"'
            ).fetchall()
            for ctx, ctype in rows:
                if ctx is not None and str(ctx) in infos:
                    infos[str(ctx)].context_type = ctype or ""
    finally:
        con.close()
    return sorted(infos.values(), key=lambda i: natural_key(i.context))


def present_tables(gpkg_path: str) -> list:
    """Browser tables that exist in the GeoPackage and have a context field."""
    con = sqlite3.connect(gpkg_path)
    try:
        tables = _gpkg_feature_tables(con)
        return [
            t for t, _ in BROWSER_TABLES
            if t in tables and _has_column(con, t, CONTEXT_FIELD)
        ]
    finally:
        con.close()


# ---- saved sets ------------------------------------------------------------

def _ensure_sets_table(con):
    con.execute(
        f"CREATE TABLE IF NOT EXISTS {SETS_TABLE} ("
        "name TEXT NOT NULL, context TEXT NOT NULL, "
        "PRIMARY KEY (name, context))"
    )


def list_sets(gpkg_path: str) -> list:
    con = sqlite3.connect(gpkg_path)
    try:
        exists = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (SETS_TABLE,),
        ).fetchone()
        if not exists:
            return []
        rows = con.execute(f"SELECT DISTINCT name FROM {SETS_TABLE}").fetchall()
        return sorted((r[0] for r in rows), key=natural_key)
    finally:
        con.close()


def read_set(gpkg_path: str, name: str) -> list:
    con = sqlite3.connect(gpkg_path)
    try:
        _ensure_sets_table(con)
        rows = con.execute(
            f"SELECT context FROM {SETS_TABLE} WHERE name = ?", (name,)
        ).fetchall()
        return sorted((r[0] for r in rows), key=natural_key)
    finally:
        con.close()


def save_set(gpkg_path: str, name: str, contexts) -> None:
    """Create or replace the set `name` with `contexts`."""
    con = sqlite3.connect(gpkg_path)
    try:
        _ensure_sets_table(con)
        with con:
            con.execute(f"DELETE FROM {SETS_TABLE} WHERE name = ?", (name,))
            con.executemany(
                f"INSERT INTO {SETS_TABLE} (name, context) VALUES (?, ?)",
                [(name, str(c)) for c in sorted(set(contexts), key=natural_key)],
            )
    finally:
        con.close()


def delete_set(gpkg_path: str, name: str) -> None:
    con = sqlite3.connect(gpkg_path)
    try:
        _ensure_sets_table(con)
        with con:
            con.execute(f"DELETE FROM {SETS_TABLE} WHERE name = ?", (name,))
    finally:
        con.close()


# ---------------------------------------------------------------------------
# QGIS-side functions
# ---------------------------------------------------------------------------

def find_gpkg_path(project) -> str | None:
    from .context import _find_gpkg_path
    return _find_gpkg_path(project)


def browser_layers(project) -> dict:
    """{table: layer} for the layers managed by the browser."""
    from qgis.core import QgsExpressionContextUtils

    found = {}
    raw = QgsExpressionContextUtils.projectScope(project).variable(PROJECT_VAR_LAYERS)
    try:
        ids = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        ids = {}
    for table, layer_id in (ids.items() if isinstance(ids, dict) else []):
        layer = project.mapLayer(str(layer_id))
        if layer is not None:
            found[str(table)] = layer
    for layer in project.mapLayers().values():
        table = layer.customProperty(LAYER_PROPERTY)
        if table and str(table) not in found:
            found[str(table)] = layer
    return found


def _store_browser_layers(project, layers: dict) -> None:
    from qgis.core import QgsExpressionContextUtils
    QgsExpressionContextUtils.setProjectVariable(
        project, PROJECT_VAR_LAYERS,
        json.dumps({table: layer.id() for table, layer in layers.items()}),
    )


def ensure_browser_layers(project, gpkg_path: str) -> dict:
    """Create the browser group and any missing browser layer.

    New layers start with the empty filter and get the template style of the
    active style set (falling back to `default` when that set filters on
    @layer_name, which would hide everything in the browser layers).
    """
    from qgis.core import QgsVectorLayer
    from qgis.PyQt.QtCore import QTimer

    existing = browser_layers(project)
    root = project.layerTreeRoot()
    group = root.findGroup(BROWSER_GROUP) or root.insertGroup(0, BROWSER_GROUP)

    tables = present_tables(gpkg_path)
    new_ids = []
    for table in tables:
        if table in existing:
            continue
        layer = QgsVectorLayer(
            f"{gpkg_path}|layername={table}", f"{table} (browser)", "ogr"
        )
        if not layer.isValid():
            continue
        layer.setCustomProperty(LAYER_PROPERTY, table)
        layer.setSubsetString(EMPTY_FILTER)
        project.addMapLayer(layer, addToLegend=False)
        new_ids.append(layer.id())
        _SESSION_LAYER_IDS.add(layer.id())
        existing[table] = layer
    _store_browser_layers(project, existing)

    # Re-insert layers in the BROWSER_TABLES order (top-to-bottom).
    layers = browser_layers(project)
    position = 0
    for table in tables:
        layer = layers.get(table)
        if layer is None:
            continue
        node = root.findLayer(layer.id())
        if node is not None and node.parent() is group and group.children().index(node) == position:
            position += 1
            continue
        if node is not None:
            node.parent().removeChildNode(node)
        group.insertLayer(position, layer)
        position += 1

    if new_ids:
        # Deferred so QGIS's own post-add style initialisation does not
        # overwrite ours (same approach as context.add_context).
        def _apply():
            _apply_browser_styles(project, new_ids)
        QTimer.singleShot(0, _apply)

    return browser_layers(project)


def _apply_browser_styles(project, layer_ids):
    from qgis.core import QgsExpressionContextUtils
    from .styles import (
        DEFAULT_STYLE_SET, PROJECT_VAR_STYLE, _build_qml_index, _match_qml,
        _resolve_styles_dir,
    )

    active = (
        QgsExpressionContextUtils.projectScope(project).variable(PROJECT_VAR_STYLE)
        or DEFAULT_STYLE_SET
    )
    candidates = [active] if active == DEFAULT_STYLE_SET else [active, DEFAULT_STYLE_SET]

    indexes = []
    for style_set in candidates:
        styles_dir = _resolve_styles_dir(project, style_set)
        if styles_dir is not None:
            indexes.append(_build_qml_index(styles_dir))

    for layer_id in layer_ids:
        layer = project.mapLayer(layer_id)
        if layer is None:
            continue
        for index in indexes:
            qml = _match_qml(layer.name(), index)
            if qml and "@layer_name" not in qml.read_text(encoding="utf-8", errors="ignore"):
                table = layer.customProperty(LAYER_PROPERTY)
                layer.loadNamedStyle(str(qml))
                layer.setCustomProperty(LAYER_PROPERTY, table)   # wiped by the QML
                layer.triggerRepaint()
                break


def apply_selection(project, contexts) -> list:
    """Filter every browser layer on `contexts` and persist the selection.

    Returns the names of the layers that could not be filtered (a layer in
    editing mode refuses setSubsetString). Layers loaded from the saved
    project, and any layer that accepts the filter but then stops answering,
    are rebuilt (see _recreate_layer).
    """
    from qgis.core import QgsExpressionContextUtils

    expr = build_filter(contexts)
    skipped = []
    layers = browser_layers(project)
    for table, layer in list(layers.items()):
        if layer.subsetString() == expr:
            continue
        if layer.isEditable():
            skipped.append(layer.name())
            continue
        if layer.id() in _SESSION_LAYER_IDS:
            if layer.setSubsetString(expr) and layer.featureCount() >= 0:
                layer.triggerRepaint()
                continue
        new = _recreate_layer(project, table, layer, expr)
        if new is None:
            skipped.append(layer.name())
        else:
            layers[table] = new
    _store_browser_layers(project, layers)

    QgsExpressionContextUtils.setProjectVariable(
        project, PROJECT_VAR_SELECTION,
        json.dumps(sorted({str(c) for c in contexts}, key=natural_key)),
    )
    return skipped


def forget_session_layers() -> None:
    """Call when the project is cleared or read: ids survive save/reopen."""
    _SESSION_LAYER_IDS.clear()


def _recreate_layer(project, table: str, old, expr: str):
    """Replace `old` with a fresh layer on the same table, filtered on `expr`.

    Seen with QGIS 3.34 / GDAL 3.8: GeoPackage layers that come back from a
    saved project (when the project has more than one layer of the same
    file) display fine, but after setSubsetString() every query fails with
    "unable to open database file" (featureCount() == -1); setDataSource()
    does not help, and neither does rebuilding them as soon as the project
    is read. A layer created in the session once the project is open is not
    affected, so on the first filter change of the session each browser
    layer is rebuilt: same name, style, position and visibility in the tree.
    """
    from qgis.core import QgsMapLayerStyle, QgsProviderRegistry, QgsVectorLayer

    registry = QgsProviderRegistry.instance()
    parts = registry.decodeUri(old.providerType(), old.source())
    parts.pop("subset", None)
    new = QgsVectorLayer(registry.encodeUri(old.providerType(), parts),
                         old.name(), old.providerType())
    if not new.isValid():
        return None
    style = QgsMapLayerStyle()
    style.readFromLayer(old)
    style.writeToLayer(new)
    new.setCustomProperty(LAYER_PROPERTY, table)
    if not new.setSubsetString(expr):
        return None

    root = project.layerTreeRoot()
    node = root.findLayer(old.id())
    project.addMapLayer(new, addToLegend=False)
    if node is not None and node.parent() is not None:
        parent = node.parent()
        new_node = parent.insertLayer(parent.children().index(node), new)
        new_node.setItemVisibilityChecked(node.itemVisibilityChecked())
        new_node.setExpanded(node.isExpanded())
    else:
        group = root.findGroup(BROWSER_GROUP) or root.insertGroup(0, BROWSER_GROUP)
        group.addLayer(new)
    project.removeMapLayer(old.id())
    _SESSION_LAYER_IDS.add(new.id())
    return new


def stored_selection(project) -> list:
    from qgis.core import QgsExpressionContextUtils
    raw = QgsExpressionContextUtils.projectScope(project).variable(PROJECT_VAR_SELECTION)
    if not raw:
        return []
    try:
        return [str(c) for c in json.loads(raw)]
    except (TypeError, ValueError):
        return []


def table_visible(project, table: str) -> bool | None:
    layer = browser_layers(project).get(table)
    if layer is None:
        return None
    node = project.layerTreeRoot().findLayer(layer.id())
    return node.isVisible() if node is not None else None


def set_table_visible(project, table: str, visible: bool) -> None:
    layer = browser_layers(project).get(table)
    if layer is None:
        return
    node = project.layerTreeRoot().findLayer(layer.id())
    if node is not None:
        node.setItemVisibilityChecked(visible)
        if visible and node.parent() is not None:
            node.parent().setItemVisibilityChecked(True)


def contexts_from_map_selection(project) -> set:
    """Context values of the features currently selected in any layer."""
    from qgis.core import QgsVectorLayer
    found = set()
    for layer in project.mapLayers().values():
        if not isinstance(layer, QgsVectorLayer) or not layer.selectedFeatureCount():
            continue
        idx = layer.fields().indexOf(CONTEXT_FIELD)
        if idx < 0:
            continue
        for feat in layer.selectedFeatures():
            value = feat.attribute(idx)
            if value is not None and str(value).strip():
                found.add(str(value))
    return found


def zoom_to_selection(iface, project) -> bool:
    """Zoom the map canvas to the features shown by the browser layers."""
    from qgis.core import QgsCoordinateTransform, QgsRectangle

    canvas = iface.mapCanvas()
    target_crs = canvas.mapSettings().destinationCrs()
    extent = QgsRectangle()
    extent.setMinimal()
    for layer in browser_layers(project).values():
        if layer.subsetString() == EMPTY_FILTER:
            continue
        layer.updateExtents()
        if layer.featureCount() == 0:
            continue
        rect = layer.extent()
        if layer.crs() != target_crs:
            rect = QgsCoordinateTransform(layer.crs(), target_crs, project).transformBoundingBox(rect)
        extent.combineExtentWith(rect)

    if extent.isNull() or extent.width() < 0:
        return False
    if extent.width() == 0 and extent.height() == 0:
        extent.grow(1.0)              # a single point: show 2 m around it
    else:
        extent.scale(1.1)
    canvas.setExtent(extent)
    canvas.refresh()
    return True
