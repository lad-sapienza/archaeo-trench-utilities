"""Context browser logic for ArchaeoTrench Utilities.

Every *context set* shown on the map (e.g. the contexts of a phase) is a
layer-tree group named after the set. The group holds one layer per table
(elevations, detail, contexts, elev_change) whose provider filter is

    "context" IN ('101', '102', …)

Because the filter is applied by the data provider, the layers really
contain only those contexts: attribute table, identify, selection,
zoom-to-layer and exports all honour it (unlike the renderer-based
@layer_name filter of the `filer-by-context-name` style set). Context names
are matched exactly.

Sets are stored in the GeoPackage table aTrench_context_sets (name, context),
so they travel with the data. Like aTrench_settings, the table is not
registered in gpkg_contents, so *Save schema to template* ignores it.

What the map shows is kept in custom properties of the group, which are saved
in the project and, unlike layer custom properties, are not wiped by QML
styles:

    archaeotrench/cb_set       set name (its key in aTrench_context_sets)
    archaeotrench/cb_contexts  JSON list of the contexts shown
    archaeotrench/cb_dirty     "1" when they differ from the saved set

A dirty group is displayed as "<name> *" until the set is saved.

The pure helpers at the top of the module (natural_key, build_filter and the
sqlite functions) do not import QGIS and can be tested without it.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field

# Tables of a set group, top-to-bottom in the layer tree.
# (table name, label shown in the dock)
BROWSER_TABLES = [
    ("elevations", "Elevations"),
    ("detail", "Detail"),
    ("contexts", "Contexts"),
    ("elev_change", "Elevation changes"),
]

CONTEXT_FIELD = "context"
SETS_TABLE = "aTrench_context_sets"

GROUP_PROP_SET = "archaeotrench/cb_set"
GROUP_PROP_CONTEXTS = "archaeotrench/cb_contexts"
GROUP_PROP_DIRTY = "archaeotrench/cb_dirty"
PROJECT_VAR_ACTIVE = "at_cb_active"
DIRTY_SUFFIX = " *"

# First version of the browser (one fixed group): migrated on load.
LEGACY_VAR_LAYERS = "at_cb_layers"
LEGACY_VAR_SELECTION = "at_cb_contexts"
LEGACY_LAYER_PROPERTY = "archaeotrench/context_browser_table"
LEGACY_SET_NAME = "Context browser"

# Provider filter used when nothing is selected: valid SQLite, matches nothing.
EMPTY_FILTER = "0 = 1"

# Ids of the set layers created in this QGIS session (see _rebuild_layers).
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


def display_name(name: str, dirty: bool) -> str:
    return f"{name}{DIRTY_SUFFIX}" if dirty else name


def parse_display_name(text: str) -> str:
    """Set name from a group name, without the trailing ' *'."""
    text = (text or "").strip()
    while text.endswith("*"):
        text = text[:-1].rstrip()
    return text


def _gpkg_feature_tables(con) -> set:
    rows = con.execute(
        "SELECT table_name FROM gpkg_contents WHERE data_type = 'features'"
    ).fetchall()
    return {r[0] for r in rows}


def _has_column(con, table: str, column: str) -> bool:
    cols = con.execute(f'PRAGMA table_info("{table}")').fetchall()
    return any(c[1] == column for c in cols)


def list_contexts(gpkg_path: str) -> list:
    """Return every context found in the set tables, naturally sorted."""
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
    """Set tables that exist in the GeoPackage and have a context field."""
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


def read_all_sets(gpkg_path: str) -> dict:
    """{name: [contexts]} for every saved set."""
    con = sqlite3.connect(gpkg_path)
    try:
        exists = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (SETS_TABLE,),
        ).fetchone()
        if not exists:
            return {}
        sets: dict = {}
        for name, ctx in con.execute(f"SELECT name, context FROM {SETS_TABLE}"):
            sets.setdefault(name, []).append(ctx)
        return {
            name: sorted(ctxs, key=natural_key)
            for name, ctxs in sorted(sets.items(), key=lambda kv: natural_key(kv[0]))
        }
    finally:
        con.close()


def list_sets(gpkg_path: str) -> list:
    return list(read_all_sets(gpkg_path))


def read_set(gpkg_path: str, name: str) -> list:
    return read_all_sets(gpkg_path).get(name, [])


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


def rename_set(gpkg_path: str, old: str, new: str) -> None:
    """Rename a saved set. Raises ValueError if `new` is already taken."""
    con = sqlite3.connect(gpkg_path)
    try:
        _ensure_sets_table(con)
        taken = con.execute(
            f"SELECT 1 FROM {SETS_TABLE} WHERE name = ? LIMIT 1", (new,)
        ).fetchone()
        if taken and new != old:
            raise ValueError(f"a set named “{new}” already exists")
        with con:
            con.execute(f"UPDATE {SETS_TABLE} SET name = ? WHERE name = ?", (new, old))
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
# QGIS-side: set groups
# ---------------------------------------------------------------------------

def find_gpkg_path(project) -> str | None:
    from .context import _find_gpkg_path
    return _find_gpkg_path(project)


def forget_session_layers() -> None:
    """Call when the project is cleared or read: layer ids survive save/reopen."""
    _SESSION_LAYER_IDS.clear()


def _walk_groups(group):
    from qgis.core import QgsLayerTree
    for child in group.children():
        if QgsLayerTree.isGroup(child):
            yield child
            yield from _walk_groups(child)


def is_set_group(node) -> bool:
    from qgis.core import QgsLayerTree
    return node is not None and QgsLayerTree.isGroup(node) and bool(node.customProperty(GROUP_PROP_SET))


def set_groups(project) -> list:
    """Set groups in layer-tree order."""
    return [g for g in _walk_groups(project.layerTreeRoot()) if is_set_group(g)]


def set_group_of(node):
    """The set group containing `node` (or `node` itself), if any."""
    while node is not None:
        if is_set_group(node):
            return node
        node = node.parent()
    return None


def group_set_name(group) -> str:
    return str(group.customProperty(GROUP_PROP_SET) or "")


def find_group(project, name: str):
    for group in set_groups(project):
        if group_set_name(group) == name:
            return group
    return None


def group_contexts(group) -> list:
    raw = group.customProperty(GROUP_PROP_CONTEXTS)
    try:
        return [str(c) for c in json.loads(raw)] if raw else []
    except (TypeError, ValueError):
        return []


def group_dirty(group) -> bool:
    return str(group.customProperty(GROUP_PROP_DIRTY) or "") == "1"


def layer_table(layer) -> str | None:
    """GeoPackage table a layer reads from (None for non-OGR layers)."""
    from qgis.core import QgsProviderRegistry
    if layer is None or layer.providerType() != "ogr":
        return None
    parts = QgsProviderRegistry.instance().decodeUri("ogr", layer.source())
    return parts.get("layerName") or None


def group_layers(group) -> dict:
    """{table: layer} for the set layers directly inside `group`."""
    tables = {t for t, _ in BROWSER_TABLES}
    found = {}
    for node in group.findLayers():
        layer = node.layer()
        if node.parent() is not group or layer is None:
            continue
        table = layer_table(layer)
        if table in tables and table not in found:
            found[table] = layer
    return found


def _layer_name(table: str, set_name: str) -> str:
    # Table name first, so *Sync from template* finds the matching QML.
    return f"{table} · {set_name}"


def add_set_group(project, gpkg_path: str, name: str, contexts, dirty: bool = False):
    """Add a group for the set `name` at the top of the layer tree."""
    from qgis.core import QgsVectorLayer
    from qgis.PyQt.QtCore import QTimer

    root = project.layerTreeRoot()
    group = root.insertGroup(0, display_name(name, dirty))
    group.setCustomProperty(GROUP_PROP_SET, name)
    _store_group_state(group, contexts, dirty)

    expr = build_filter(contexts)
    new_ids = []
    for table in present_tables(gpkg_path):
        layer = QgsVectorLayer(
            f"{gpkg_path}|layername={table}", _layer_name(table, name), "ogr"
        )
        if not layer.isValid():
            continue
        layer.setSubsetString(expr)
        project.addMapLayer(layer, addToLegend=False)
        group.addLayer(layer)
        _SESSION_LAYER_IDS.add(layer.id())
        new_ids.append(layer.id())

    if new_ids:
        # Deferred so QGIS's own post-add style initialisation does not
        # overwrite ours (QGIS applies a default style after addMapLayer).
        QTimer.singleShot(0, lambda: _apply_set_styles(project, new_ids))
    return group


def _store_group_state(group, contexts, dirty: bool):
    group.setCustomProperty(
        GROUP_PROP_CONTEXTS,
        json.dumps(sorted({str(c) for c in contexts}, key=natural_key)),
    )
    group.setCustomProperty(GROUP_PROP_DIRTY, "1" if dirty else "0")
    wanted = display_name(group_set_name(group), dirty)
    if group.name() != wanted:
        group.setName(wanted)


def _apply_set_styles(project, layer_ids):
    """Template style of the active style set, matched on the table name.

    A style set that filters on @layer_name (filer-by-context-name) would hide
    everything here, so `default` is used instead for those QMLs.
    """
    from qgis.core import QgsExpressionContextUtils
    from .styles import (
        DEFAULT_STYLE_SET, PROJECT_VAR_STYLE, _build_qml_index, _resolve_styles_dir,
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
        table = layer_table(layer)
        if table is None:
            continue
        for index in indexes:
            qml = index.get(table.lower())
            if qml and "@layer_name" not in qml.read_text(encoding="utf-8", errors="ignore"):
                layer.loadNamedStyle(str(qml))
                layer.triggerRepaint()
                break


def set_group_contexts(project, group, contexts, dirty: bool) -> list:
    """Show `contexts` in `group`. Returns names of layers left unfiltered.

    A layer in editing mode refuses a new filter and is reported. Layers
    loaded from the saved project, and any layer that accepts the filter but
    then stops answering, are rebuilt (see _rebuild_layers).
    """
    _store_group_state(group, contexts, dirty)
    expr = build_filter(contexts)
    skipped = []

    def pending():
        """Layers of the group that still do not show `expr` correctly."""
        todo = []
        for layer in group_layers(group).values():
            if layer.isEditable():
                if layer.subsetString() != expr and layer.name() not in skipped:
                    skipped.append(layer.name())
                continue
            if layer.subsetString() == expr and layer.featureCount() >= 0:
                continue
            todo.append(layer)
        return todo

    todo = []
    for layer in pending():
        if layer.id() in _SESSION_LAYER_IDS and layer.setSubsetString(expr) \
                and layer.featureCount() >= 0:
            layer.triggerRepaint()
        else:
            todo.append(layer)

    for _attempt in range(3):
        if not todo:
            break
        _rebuild_layers(project, todo, expr)
        # Removing old layers can close a connection that a new layer was
        # sharing, so the whole group is checked again after each pass.
        todo = pending()

    skipped.extend(layer.name() for layer in todo)
    return skipped


def _rebuild_layers(project, old_layers, expr: str) -> None:
    """Replace layers with fresh ones on the same tables, filtered on `expr`.

    Seen with QGIS 3.34 / GDAL 3.8: GeoPackage layers that come back from a
    saved project (when the project has more than one layer of the same
    file) display fine, but after setSubsetString() every query fails with
    "unable to open database file" (featureCount() == -1); setDataSource()
    does not help, and neither does rebuilding them as soon as the project
    is read. Layers created in the session once the project is open are not
    affected, so on the first filter change of the session the set layers
    are rebuilt: same name, style, position and visibility in the tree.

    All new layers are created first and the old ones removed together
    afterwards, because removing a layer may break a connection shared with
    a layer created just before; the caller checks the result.
    """
    from qgis.core import QgsMapLayerStyle, QgsProviderRegistry, QgsVectorLayer

    registry = QgsProviderRegistry.instance()
    root = project.layerTreeRoot()
    replaced = []
    for old in old_layers:
        parts = registry.decodeUri(old.providerType(), old.source())
        parts.pop("subset", None)
        new = QgsVectorLayer(registry.encodeUri(old.providerType(), parts),
                             old.name(), old.providerType())
        if not new.isValid():
            continue
        style = QgsMapLayerStyle()
        style.readFromLayer(old)
        style.writeToLayer(new)
        if not new.setSubsetString(expr):
            continue
        node = root.findLayer(old.id())
        project.addMapLayer(new, addToLegend=False)
        if node is not None and node.parent() is not None:
            parent = node.parent()
            new_node = parent.insertLayer(parent.children().index(node), new)
            new_node.setItemVisibilityChecked(node.itemVisibilityChecked())
            new_node.setExpanded(node.isExpanded())
        else:
            root.addLayer(new)
        _SESSION_LAYER_IDS.add(new.id())
        replaced.append(old.id())
    if replaced:
        project.removeMapLayers(replaced)


def rename_group(group, new_name: str) -> None:
    """Rename a set group and its layers (the saved set is not touched)."""
    group.setCustomProperty(GROUP_PROP_SET, new_name)
    wanted = display_name(new_name, group_dirty(group))
    if group.name() != wanted:
        group.setName(wanted)
    for table, layer in group_layers(group).items():
        layer.setName(_layer_name(table, new_name))


def remove_group(project, group) -> None:
    """Remove a set group and its layers from the project (not the saved set)."""
    ids = [layer.id() for layer in group_layers(group).values()]
    parent = group.parent()
    if parent is not None:
        parent.removeChildNode(group)
    if ids:
        project.removeMapLayers(ids)


def table_visible(group, table: str) -> bool | None:
    from qgis.core import QgsProject
    layer = group_layers(group).get(table)
    if layer is None:
        return None
    node = QgsProject.instance().layerTreeRoot().findLayer(layer.id())
    return node.itemVisibilityChecked() if node is not None else None


def set_table_visible(group, table: str, visible: bool) -> None:
    from qgis.core import QgsProject
    layer = group_layers(group).get(table)
    if layer is None:
        return
    node = QgsProject.instance().layerTreeRoot().findLayer(layer.id())
    if node is not None:
        node.setItemVisibilityChecked(visible)
        if visible:
            group.setItemVisibilityChecked(True)


def active_set_name(project) -> str:
    from qgis.core import QgsExpressionContextUtils
    return QgsExpressionContextUtils.projectScope(project).variable(PROJECT_VAR_ACTIVE) or ""


def set_active_set_name(project, name: str) -> None:
    from qgis.core import QgsExpressionContextUtils
    if active_set_name(project) != name:
        QgsExpressionContextUtils.setProjectVariable(project, PROJECT_VAR_ACTIVE, name)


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


def zoom_to_group(iface, project, group) -> bool:
    """Zoom the map canvas to the features shown by a set group."""
    from qgis.core import QgsCoordinateTransform, QgsRectangle

    canvas = iface.mapCanvas()
    target_crs = canvas.mapSettings().destinationCrs()
    extent = QgsRectangle()
    extent.setMinimal()
    for layer in group_layers(group).values():
        if layer.subsetString() == EMPTY_FILTER:
            continue
        layer.updateExtents()
        if layer.featureCount() <= 0:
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


def migrate_legacy(project) -> bool:
    """Turn the single 'Context browser' group of the first version into a set.

    The group becomes the unsaved set "Context browser" with the contexts it
    was showing. Returns True if something was migrated.
    """
    from qgis.core import QgsExpressionContextUtils

    scope = QgsExpressionContextUtils.projectScope(project)
    raw_ids = scope.variable(LEGACY_VAR_LAYERS)
    if not raw_ids:
        return False
    try:
        ids = json.loads(raw_ids) or {}
        selection = json.loads(scope.variable(LEGACY_VAR_SELECTION) or "[]")
    except (TypeError, ValueError):
        ids, selection = {}, []

    root = project.layerTreeRoot()
    group = None
    for layer_id in (ids.values() if isinstance(ids, dict) else []):
        node = root.findLayer(str(layer_id))
        if node is not None and node.parent() is not None and node.parent() is not root:
            group = node.parent()
            break

    if group is not None and not is_set_group(group):
        name = LEGACY_SET_NAME
        n = 2
        while find_group(project, name) is not None:
            name = f"{LEGACY_SET_NAME} {n}"
            n += 1
        group.setCustomProperty(GROUP_PROP_SET, name)
        _store_group_state(group, [str(c) for c in selection], True)
        rename_group(group, name)
        for node in group.findLayers():
            if node.layer() is not None:
                node.layer().removeCustomProperty(LEGACY_LAYER_PROPERTY)

    for var in (LEGACY_VAR_LAYERS, LEGACY_VAR_SELECTION):
        if hasattr(QgsExpressionContextUtils, "removeProjectVariable"):
            QgsExpressionContextUtils.removeProjectVariable(project, var)
        else:
            QgsExpressionContextUtils.setProjectVariable(project, var, "")
    return group is not None
