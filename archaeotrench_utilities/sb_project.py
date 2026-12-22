"""SectionBuilder — new section initialisation for ArchaeoTrench Utilities.

Creates sb_* tables in a GeoPackage and registers the corresponding layers
in the current QGIS project under a "Section — {name}" group.

Workflow (annotation-based):
  1. New section… — creates tables, adds layers.
  2. User draws sb_section_line in plan view (the reference polyline).
  3. User draws sb_annotations snapped to sb_section_line, tagging each
     stretch with a part label and the DEM to sample.
  4. Generate section… — samples annotated DEMs, writes sb_section_ln.
  5. User places points in sb_section_elevations; Populate elevation labels…
     fills their 'elev' from the nearest point on sb_section_ln.

Section-space layers (sb_section_ln, sb_section_elevations, sb_section_plg)
hold local 2D coordinates: x = lin_x (cumulative distance in metres along the
non-excluded annotation stretches), y = elev (elevation in metres). They are
NOT georeferenced — the CRS assigned is nominal. A projected CRS (defaulting
to the project CRS) is used so that section-view measure tools work in metres;
a geographic CRS is rejected.

Registered DEMs are stored in the project variable sb_registered_dems
(JSON array of raster layer names) and drive the dem_layer ValueMap widget
on sb_annotations.
"""

from __future__ import annotations

import json
from pathlib import Path

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransformContext,
    QgsEditorWidgetSetup,
    QgsExpressionContextUtils,
    QgsField,
    QgsFields,
    QgsProject,
    QgsVectorFileWriter,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QVariant

PROJECT_VAR_REGISTERED_DEMS = "sb_registered_dems"   # JSON array of layer names
PROJECT_VAR_SECTION_NAME    = "sb_section_name"

_STYLES_DIR = Path(__file__).parent / "styles"

SB_TABLES = [
    "sb_section_line",
    "sb_annotations",
    "sb_section_ln",
    "sb_section_elevations",
    "sb_section_plg",
]


# ---------------------------------------------------------------------------
# GPKG path resolution
# ---------------------------------------------------------------------------

def _find_vectors_gpkg() -> Path | None:
    """Return the path to vectors.gpkg if any loaded layer uses it."""
    for layer in QgsProject.instance().mapLayers().values():
        if not hasattr(layer, "dataProvider"):
            continue
        src = layer.dataProvider().dataSourceUri()
        path_part = src.split("|")[0].strip()
        if path_part.lower().endswith("vectors.gpkg"):
            p = Path(path_part)
            if p.exists():
                return p
    return None


def resolve_gpkg_path(section_name: str) -> Path:
    """Determine the target GeoPackage path.

    Prefers an existing vectors.gpkg (ATU project); otherwise creates
    {section_name}.gpkg next to the current project file.

    Raises RuntimeError if the project is unsaved and no vectors.gpkg is found.
    """
    existing = _find_vectors_gpkg()
    if existing:
        return existing

    project_file = QgsProject.instance().fileName()
    if not project_file:
        raise RuntimeError(
            "The project has not been saved yet.\n"
            "Please save the project (Project → Save As…) before initialising a section."
        )
    return Path(project_file).parent / f"{section_name}.gpkg"


# ---------------------------------------------------------------------------
# Existing-table handling
# ---------------------------------------------------------------------------

def existing_sb_tables(gpkg_path: Path) -> list:
    """Return the names of sb_* tables already present in the GeoPackage."""
    if not gpkg_path.exists():
        return []
    import sqlite3
    con = sqlite3.connect(gpkg_path)
    try:
        rows = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    finally:
        con.close()
    names = {r[0] for r in rows}
    return [t for t in SB_TABLES if t in names]


def _remove_section_layers(gpkg_path: Path, project: QgsProject) -> None:
    """Remove loaded layers pointing to sb_* tables of this GPKG, then prune
    any 'Section — …' group left empty."""
    to_remove = []
    for layer_id, layer in project.mapLayers().items():
        src = layer.source() if hasattr(layer, "source") else ""
        if (Path(src.split("|")[0]) == gpkg_path
                and any(f"layername={t}" in src for t in SB_TABLES)):
            to_remove.append(layer_id)
    if to_remove:
        project.removeMapLayers(to_remove)

    root = project.layerTreeRoot()
    for child in list(root.children()):
        if child.name().startswith("Section — ") and not child.findLayers():
            root.removeChildNode(child)


def _drop_sb_tables(gpkg_path: Path) -> None:
    """Drop all sb_* tables from the GeoPackage via OGR."""
    from osgeo import ogr
    ds = ogr.Open(str(gpkg_path), update=1)
    if ds is None:
        raise RuntimeError(
            f"Could not open {gpkg_path} to remove the old section tables.\n"
            "The file may be locked by another application."
        )
    try:
        for i in reversed(range(ds.GetLayerCount())):
            if ds.GetLayer(i).GetName() in SB_TABLES:
                ds.DeleteLayer(i)
    finally:
        ds = None


# ---------------------------------------------------------------------------
# Table creation
# ---------------------------------------------------------------------------

def _fields(*specs: tuple) -> QgsFields:
    """Build QgsFields from (name, QVariant.Type) pairs."""
    qf = QgsFields()
    for name, qtype in specs:
        qf.append(QgsField(name, qtype))
    return qf


def _write_gpkg_layer(
    gpkg_path: Path,
    table_name: str,
    fields: QgsFields,
    wkb_type,
    crs: QgsCoordinateReferenceSystem,
    *,
    overwrite_file: bool,
) -> None:
    """Create or replace a single layer in a GeoPackage."""
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName   = "GPKG"
    options.layerName    = table_name
    options.fileEncoding = "UTF-8"
    options.actionOnExistingFile = (
        QgsVectorFileWriter.CreateOrOverwriteFile
        if overwrite_file
        else QgsVectorFileWriter.CreateOrOverwriteLayer
    )
    writer = QgsVectorFileWriter.create(
        str(gpkg_path), fields, wkb_type, crs,
        QgsCoordinateTransformContext(), options,
    )
    if writer is None:
        raise RuntimeError(f"Failed to create layer '{table_name}' in {gpkg_path}")
    err = writer.hasError()
    del writer
    if err != QgsVectorFileWriter.NoError:
        raise RuntimeError(
            f"Error creating layer '{table_name}' in {gpkg_path}: code {err}"
        )


def create_tables(
    gpkg_path: Path,
    plan_crs: QgsCoordinateReferenceSystem,
    section_crs: QgsCoordinateReferenceSystem,
) -> None:
    """Create all sb_* tables in the GeoPackage.

    plan_crs is used for plan-space layers (sb_section_line, sb_annotations);
    section_crs (projected, metres) for local-space layers.
    """
    D, I, S = QVariant.Double, QVariant.Int, QVariant.String
    new_file = not gpkg_path.exists()

    # (table_name, fields, wkb_type, crs)
    # sb_annotations: user-drawn linestrings snapped to sb_section_line,
    #   carrying part label, dem_layer name, and exclude flag.
    # The 'id' field on sb_section_line is an OPTIONAL ordering override.
    tables = [
        (
            "sb_section_line",
            _fields(("id", I), ("section_name", S)),
            QgsWkbTypes.LineString,
            plan_crs,
        ),
        (
            "sb_annotations",
            _fields(("part", S), ("dem_layer", S), ("exclude", I), ("label", S)),
            QgsWkbTypes.LineString,
            plan_crs,
        ),
        (
            "sb_section_ln",
            _fields(("part", S), ("dem_source", S), ("label", S)),
            QgsWkbTypes.LineString,
            section_crs,
        ),
        (
            "sb_section_elevations",
            _fields(("elev", D), ("label", S)),
            QgsWkbTypes.Point,
            section_crs,
        ),
        (
            "sb_section_plg",
            _fields(("part", S), ("label", S)),
            QgsWkbTypes.Polygon,
            section_crs,
        ),
    ]

    for i, (table_name, fields, wkb_type, crs) in enumerate(tables):
        _write_gpkg_layer(
            gpkg_path, table_name, fields, wkb_type, crs,
            overwrite_file=(i == 0 and new_file),
        )


# ---------------------------------------------------------------------------
# Layer registration
# ---------------------------------------------------------------------------

def _apply_style(layer: QgsVectorLayer, table_name: str) -> None:
    """Load the bundled QML style for table_name, if one exists."""
    qml = _STYLES_DIR / f"{table_name}.qml"
    if qml.exists():
        layer.loadNamedStyle(str(qml))


def _open_layer(gpkg_path: Path, table_name: str, display_name: str) -> QgsVectorLayer:
    uri = f"{gpkg_path}|layername={table_name}"
    layer = QgsVectorLayer(uri, display_name, "ogr")
    if not layer.isValid():
        raise RuntimeError(
            f"Could not open layer '{table_name}' from {gpkg_path}.\n"
            "The GeoPackage may be locked by another process."
        )
    return layer


def registered_dems(ref) -> list:
    """DEM layer names registered for a section (see sections.get_setting)."""
    from . import sections
    raw = sections.get_setting(ref, PROJECT_VAR_REGISTERED_DEMS)
    try:
        names = json.loads(raw) if raw else []
    except (ValueError, TypeError):
        names = []
    return [n for n in names if isinstance(n, str)]


def configure_annotations_widget(gpkg_path: Path, dem_names: list | None = None) -> None:
    """Update the dem_layer ValueMap on the sb_annotations layer of a section.

    Configures the editor widget so that editing dem_layer shows a dropdown of
    the section's registered DEMs. Called after init and after Manage DEMs…
    saves a new list; `dem_names` None reads the section's own setting.
    """
    from . import sections

    project = QgsProject.instance()
    if dem_names is None:
        ref = next((r for r in sections.list_sections(project) if r.gpkg == gpkg_path), None)
        dem_names = registered_dems(ref) if ref else []

    for layer in project.mapLayers().values():
        if not isinstance(layer, QgsVectorLayer):
            continue
        src = layer.source()
        if (Path(src.split("|")[0]) == gpkg_path
                and "layername=sb_annotations" in src):
            idx = layer.fields().indexOf("dem_layer")
            if idx >= 0:
                config = {"map": [{name: name} for name in dem_names]}
                layer.setEditorWidgetSetup(idx, QgsEditorWidgetSetup("ValueMap", config))
            return


def _add_layers_to_project(
    gpkg_path: Path,
    section_name: str,
    project: QgsProject,
) -> None:
    """Insert a layer group and populate it with the section's layers.

    Every layer is named "<base> · <section>" so that several sections in one
    project stay distinguishable (attribute tables, selection dialogs).
    A section created from the template also has its drawing layers
    (limits, contexts, detail), styled by the section template.
    """
    from . import sections

    root = project.layerTreeRoot()
    section_group = root.insertGroup(0, f"Section — {section_name}")
    plan_sub    = section_group.addGroup("Plan")
    section_sub = section_group.addGroup("Section")

    layer_specs = [
        ("sb_section_line",       "Section line",      plan_sub),
        ("sb_annotations",        "Annotations",       plan_sub),
        ("sb_section_ln",         "Section segments",  section_sub),
        ("sb_section_elevations", "Elevation labels",  section_sub),
    ]
    template_specs = []
    if sections.section_info(gpkg_path):
        # Draw order, top to bottom: limits above the profiles, polygons below.
        layer_specs.insert(2, ("limits", "Limits", section_sub))
        layer_specs += [
            ("detail",   "Detail",   section_sub),
            ("contexts", "Contexts", section_sub),
        ]
        template_specs = ["limits", "detail", "contexts"]
    layer_specs.append(("sb_section_plg", "Interpreted areas", section_sub))

    ann_layer = None
    for table_name, display_name, group in layer_specs:
        layer = _open_layer(gpkg_path, table_name, f"{display_name} · {section_name}")
        if table_name in template_specs:
            sections.apply_template_style(layer)
        else:
            _apply_style(layer, table_name)
            sections.apply_identity_defaults(layer)
        project.addMapLayer(layer, False)
        group.addLayer(layer)
        if table_name == "sb_annotations":
            ann_layer = layer

    if ann_layer is not None:
        configure_annotations_widget(gpkg_path)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def init_section(
    section_name: str,
    section_crs: QgsCoordinateReferenceSystem,
) -> Path:
    """Initialise a new section.

    1. Resolves (or creates) the target GeoPackage.
    2. If sb_* tables already exist: removes loaded layers and DROPS the tables.
       The caller must have asked the user for confirmation first.
    3. Creates all sb_* tables fresh.
    4. Adds layers to the project under "Section — {section_name}".
    5. Saves sb_section_name as a project variable.

    section_crs must be a projected CRS (metres). Raises RuntimeError on failure.
    Returns the GeoPackage path used.
    """
    if not section_crs.isValid() or section_crs.isGeographic():
        raise RuntimeError(
            "The section CRS must be a projected CRS (units in metres)."
        )

    project  = QgsProject.instance()
    gpkg_path = resolve_gpkg_path(section_name)

    if existing_sb_tables(gpkg_path):
        _remove_section_layers(gpkg_path, project)
        _drop_sb_tables(gpkg_path)

    create_tables(gpkg_path, project.crs(), section_crs)
    _add_layers_to_project(gpkg_path, section_name, project)

    QgsExpressionContextUtils.setProjectVariable(
        project, PROJECT_VAR_SECTION_NAME, section_name)

    return gpkg_path


def get_section_gpkg(section_name: str | None = None) -> Path | None:
    """Return the GeoPackage that holds sb_* tables, or None if not determinable."""
    existing = _find_vectors_gpkg()
    if existing:
        return existing

    project_file = QgsProject.instance().fileName()
    if not project_file or not section_name:
        return None

    candidate = Path(project_file).parent / f"{section_name}.gpkg"
    return candidate if candidate.exists() else None


def add_trench_section(trench_context: dict, section_name: str) -> Path:
    """Create a new section of the project's trench and add it to the project.

    `trench_context` comes from sections.trench_context(). The section is its own
    GeoPackage created from the section template in `{trench folder}/sections/`;
    its tables already exist (empty), so nothing is dropped or recreated.
    Raises ValueError / FileExistsError / FileNotFoundError with a user-facing message.
    """
    from . import sections

    gpkg_path = sections.create_section(
        trench_context["dir"], trench_context["trench"], section_name,
        trench_context.get("operator", ""),
    )
    return load_section(gpkg_path)


def load_section(gpkg_path: Path) -> Path:
    """Add the layers of an existing section GeoPackage to the project.

    Raises RuntimeError if the file is not a section of this plugin or is
    already loaded.
    """
    from . import sections

    info = sections.section_info(gpkg_path)
    if info is None:
        raise RuntimeError(f"{gpkg_path} is not a section GeoPackage.")
    project = QgsProject.instance()
    if any(r.gpkg == gpkg_path for r in sections.list_sections(project)):
        raise RuntimeError(f"Section “{info[1]}” is already in the project.")
    _add_layers_to_project(gpkg_path, info[1], project)
    QgsExpressionContextUtils.setProjectVariable(
        project, PROJECT_VAR_SECTION_NAME, info[1])
    return gpkg_path
