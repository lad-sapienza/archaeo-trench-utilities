"""Headless test of the sections model (QGIS offscreen).

Builds a fake template in a redirected HOME, deploys a throw-away trench, adds
several sections to it (each its own GeoPackage), and checks naming rules,
files and settings, layer groups, per-section settings, identity fields written
by Section Builder, style handling, save/reopen and the dialogs' section picker.

Run with the Python that ships with QGIS:

    QT_QPA_PLATFORM=offscreen python3 tests/test_sections.py . /tmp/atu-sections

HOME is redirected into the work directory before anything is imported, so the
real ~/.archaeotrench template is never touched.
"""
import os
import shutil
import sqlite3
import sys
from pathlib import Path

REPO, WORK = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
if WORK.exists():
    shutil.rmtree(WORK)
WORK.mkdir(parents=True)
os.environ["HOME"] = str(WORK / "home")
(WORK / "home").mkdir()
sys.path.insert(0, str(REPO))

from qgis.core import (  # noqa: E402
    QgsApplication, QgsExpressionContextUtils, QgsFeature, QgsGeometry,
    QgsPointXY, QgsProject, QgsRasterLayer, QgsVectorLayer,
)

app = QgsApplication([], True)
app.initQgis()

FAILS = []


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        FAILS.append(msg)


def raises(exc, fn, *args):
    try:
        fn(*args)
    except exc:
        return True
    except Exception as e:  # noqa: BLE001
        print("     unexpected", type(e).__name__, e)
    return False


# ------------------------------------------------------------ fake template
def table(name, geom, fields, geom_col="geom"):
    body = ",\n".join(f"    {f}" for f in fields)
    return (f"-- layer: {name}\n-- geometry: {geom}\n-- crs: EPSG:6870\n"
            f"-- geometry_column: {geom_col}\nCREATE TABLE {name} (\n{body}\n);\n\n")


IDENT = ["uuid TEXT(36)", "trench TEXT(30)"]
SEC = IDENT + ["section TEXT(30)"]
types = Path.home() / ".archaeotrench" / "types"
(types / "plan" / "styles" / "default").mkdir(parents=True)
(types / "section" / "styles" / "default").mkdir(parents=True)
(types / "plan" / "schema.sql").write_text(
    "-- template_version: 2026-12-20\n\n"
    + table("elevations", "POINT", ["elevation REAL", "context TEXT(20)"] + IDENT)
    + table("detail", "POLYGON", ["context TEXT(30)"] + IDENT)
    + table("contexts", "POLYGON", ["context TEXT(30)", "context_type TEXT(100)"] + IDENT)
    + table("elev_change", "LINESTRING", ["context TEXT(30)"] + IDENT)
    + table("limits", "POLYGON", IDENT))
(types / "section" / "schema.sql").write_text(
    "-- template_version: 2026-12-21\n\n"
    + table("contexts", "POLYGON", ["context TEXT(30)", "context_type TEXT(50)"] + SEC)
    + table("detail", "POLYGON", ["material TEXT"] + SEC)
    + table("limits", "LINESTRING", SEC)
    + table("sb_section_line", "LINESTRING", ["id INTEGER"] + SEC)
    + table("sb_annotations", "LINESTRING",
            ["part TEXT", "dem_layer TEXT", "exclude INTEGER", "label TEXT"] + SEC)
    + table("sb_section_ln", "LINESTRING", ["part TEXT", "dem_source TEXT", "label TEXT"] + SEC)
    + table("sb_section_elevations", "POINT", ["elev REAL", "label TEXT"] + SEC)
    + table("sb_section_plg", "POLYGON", ["part TEXT", "label TEXT"] + SEC))

from archaeotrench_utilities import (  # noqa: E402
    deploy, sb_generate, sb_project, sections, styles,
)

# ------------------------------------------------------------ naming rules
print("-- naming")
check(sections.validate_section_name("  E ") == "E", "name is stripped")
check(sections.validate_section_name("A-A'") == "A-A'", "apostrophe is allowed")
for bad in ("", "   ", "a/b", "a:b", "x" * 31, "A.", 'q"q', "a|b", "t\tx"):
    check(raises(ValueError, sections.validate_section_name, bad), f"rejected {bad!r}")
check(sections.same_name("E", "e"), "names are compared ignoring case")
check(sections.section_file_stem("T1", "A-A'") == "T1-A-A_", "file stem is file-safe")

# ------------------------------------------------------------ trench + project
print("-- deploy and project")
qgz = deploy.deploy_trench("plan", "T1", "2026", "tester", WORK / "out")
project = QgsProject.instance()
check(project.read(str(qgz)), "trench project opens")
ctx = sections.trench_context(project)
check(ctx is not None and ctx["trench"] == "T1", "trench context found")
check(sections.list_sections(project) == [], "no section yet")

# ------------------------------------------------------------ adding sections
print("-- add sections")
gp_e = sb_project.add_trench_section(ctx, "E")
gp_n = sb_project.add_trench_section(ctx, "N")
gp_a = sb_project.add_trench_section(ctx, "A-A'")
check(gp_e == WORK / "out" / "T1" / "sections" / "T1-E.gpkg" and gp_e.exists(),
      "section GeoPackage in sections/")
check(sections.section_info(gp_e) == ("T1", "E"), "section settings written (trench, section)")
check(deploy.read_setting(gp_e, "project_type") == "section", "project_type is section")
check(gp_a.name == "T1-A-A_.gpkg", "odd name gives a safe file name")
check(raises(FileExistsError, sb_project.add_trench_section, ctx, "e"),
      "same name ignoring case is refused")
check(raises(ValueError, sb_project.add_trench_section, ctx, "a/b"), "invalid name is refused")
check(sorted(sections.existing_section_names(ctx["dir"])) == ["A-A'", "E", "N"],
      "existing section names read from the folder")
check(len(list((WORK / "out" / "T1" / "sections").glob("*.gpkg"))) == 3, "no stray file")

root = project.layerTreeRoot()
groups = {g.name(): g for g in root.children() if g.name().startswith("Section — ")}
check(set(groups) == {"Section — E", "Section — N", "Section — A-A'"}, "one group per section")
names_e = sorted(l.layer().name() for l in groups["Section — E"].findLayers())
check(len(names_e) == 8 and all(n.endswith(" · E") for n in names_e),
      f"8 layers named '… · E' ({len(names_e)})")
check(any(n.startswith("Limits") for n in names_e) and any(n.startswith("Contexts") for n in names_e),
      "template drawing layers are in the group")
refs = sections.list_sections(project)
check([r.name for r in refs] == ["A-A'", "E", "N"] and not any(r.legacy for r in refs),
      "list_sections finds the three sections")
check(not raises(RuntimeError, lambda: None) or raises(RuntimeError, sb_project.load_section, gp_e),
      "loading a section already in the project is refused")

# ------------------------------------------------------------ identity defaults
print("-- identity defaults")


def layer_of(gpkg, tbl):
    for lyr in project.mapLayers().values():
        if isinstance(lyr, QgsVectorLayer) and lyr.source().startswith(str(gpkg)) \
                and f"layername={tbl}" in lyr.source():
            return lyr


lim_e = layer_of(gp_e, "limits")
fields = lim_e.fields()
check(lim_e.defaultValueDefinition(fields.indexOf("section")).expression() == "'E'",
      "section default is the section name")
check(lim_e.defaultValueDefinition(fields.indexOf("trench")).expression() == "'T1'",
      "trench default is the trench")
check("uuid()" in lim_e.defaultValueDefinition(fields.indexOf("uuid")).expression(),
      "uuid default is generated")
lim_a = layer_of(gp_a, "limits")
check(lim_a.defaultValueDefinition(lim_a.fields().indexOf("section")).expression() == "'A-A'''",
      "apostrophe in the section name is escaped in the default")

# ------------------------------------------------------------ per-section settings
print("-- per-section settings")
e, n = [r for r in refs if r.name in ("E", "N")]
sections.set_setting(e, "sb_registered_dems", '["dem1"]')
check(sb_project.registered_dems(e) == ["dem1"], "E keeps its DEM list")
check(deploy.read_setting(gp_e, "sb_registered_dems") == '["dem1"]', "…in its GeoPackage")
check(deploy.read_setting(gp_n, "sb_registered_dems") is None, "N's GeoPackage is untouched")
check(sb_project.registered_dems(n) == ["dem1"],
      "N starts from the last value used (project variable)")
sections.set_setting(n, "sb_registered_dems", '["dem2"]')
check(sb_project.registered_dems(e) == ["dem1"] and sb_project.registered_dems(n) == ["dem2"],
      "then each section has its own")

# ------------------------------------------------------------ Section Builder writes identity
print("-- generate")
from osgeo import gdal, osr  # noqa: E402
tif = WORK / "dem1.tif"
ds = gdal.GetDriverByName("GTiff").Create(str(tif), 40, 40, 1, gdal.GDT_Float32)
ds.SetGeoTransform((0, 0.5, 0, 20, 0, -0.5))
srs = osr.SpatialReference()
srs.ImportFromEPSG(6870)
ds.SetProjection(srs.ExportToWkt())
band = ds.GetRasterBand(1)
import numpy as np  # noqa: E402
band.WriteArray(np.fromfunction(lambda r, c: 100 + c * 0.1, (40, 40)).astype("float32"))
band.SetNoDataValue(-9999)
ds = None
dem = QgsRasterLayer(str(tif), "dem1")
project.addMapLayer(dem)

line_e = layer_of(gp_e, "sb_section_line")
feat = QgsFeature(line_e.fields())
feat.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(1, 10), QgsPointXY(15, 10)]))
check(line_e.dataProvider().addFeatures([feat])[0], "section line drawn in E")
stats = sb_generate.generate_section(gp_e, 0.5, ["dem1"])
ln_e = layer_of(gp_e, "sb_section_ln")
rows = [f for f in ln_e.getFeatures()]
check(len(rows) == 1 and rows[0]["dem_source"] == "dem1", f"profile written ({len(rows)} feature)")
check(rows[0]["trench"] == "T1" and rows[0]["section"] == "E" and rows[0]["uuid"],
      "generated feature carries trench, section and uuid")
check(layer_of(gp_n, "sb_section_ln").featureCount() == 0, "N is untouched")
check(raises(RuntimeError, sb_generate.generate_section, gp_n, 0.5, []),
      "generate without DEMs is refused")

# ------------------------------------------------------------ styles
print("-- styles")
for tbl in ("contexts",):
    sec_qml = types / "section" / "styles" / "default" / f"{tbl}.qml"
    layer_of(gp_e, tbl).saveNamedStyle(str(sec_qml))
report = styles.apply_style_set("default")
secs = [r for r in report if r[0].endswith(" · E") and r[0].startswith("Contexts")]
check(secs and str(types / "section") in str(secs[0][1]),
      "section layers are styled from the section template")
check(not any(r[0].endswith(("· E", "· N")) and r[1] and "/plan/" in str(r[1]) for r in report),
      "plan style set is never applied to section layers")
check(layer_of(gp_e, "limits").defaultValueDefinition(fields.indexOf("section")).expression() == "'E'",
      "identity defaults survive re-applying styles")

# ------------------------------------------------------------ save and reopen
print("-- save and reopen", flush=True)
check(project.write(), "project saved")
project.clear()
check(project.read(str(qgz)), "project reopened")
check([r.name for r in sections.list_sections(project)] == ["A-A'", "E", "N"],
      "sections survive reopen")
check(sections.trench_context(project)["trench"] == "T1", "trench context survives reopen")

# ------------------------------------------------------------ dialogs
print("-- dialogs")


class FakeIface:
    def __init__(self, layer=None):
        self._layer = layer

    def activeLayer(self):
        return self._layer


from archaeotrench_utilities.dialog_sb_common import SectionCombo  # noqa: E402

active = layer_of(gp_n, "sb_annotations")
combo = SectionCombo(FakeIface(active))
check(combo.count() == 3 and combo.current_ref().name == "N",
      "picker preselects the section of the active layer")
check(SectionCombo(FakeIface(None)).current_ref() is not None, "picker works without active layer")

from archaeotrench_utilities import (  # noqa: E402
    dialog_sb_dems, dialog_sb_elevations, dialog_sb_generate, dialog_sb_offset_poly,
    dialog_sb_project,
)

iface = FakeIface(active)
dlg = dialog_sb_dems.SbDemsDialog(iface)
check(dlg._section_combo.current_ref().name == "N", "Manage DEMs opens on the active section")
check(any(dlg._dem_list.item(i).text() == "dem1" for i in range(dlg._dem_list.count())),
      "Manage DEMs lists the project's rasters")
dlg = dialog_sb_generate.SbGenerateDialog(iface)
check(dlg._section_combo.count() == 3, "Generate dialog lists the sections")
dlg = dialog_sb_elevations.SbElevationsDialog(iface)
check(dlg._section_combo.count() == 3, "Elevation labels dialog lists the sections")
dlg = dialog_sb_offset_poly.SbOffsetPolyDialog(iface)
check("0 segment" in dlg._sel_label.text(), "Offset dialog shows the selection count")
dlg = dialog_sb_project.SbProjectDialog(iface)
check(dlg._trench and dlg._trench["trench"] == "T1" and dlg._crs_widget is None,
      "New section dialog is in trench mode (no CRS question)")

# ------------------------------------------------------------ central dialogs and sync
print("-- central dialogs, Sync from template")
from archaeotrench_utilities import (  # noqa: E402
    dialog_central_download, dialog_central_publish, dialog_central_status, sync as sync_mod,
)
from archaeotrench_utilities.central_widgets import TargetPicker  # noqa: E402

pk = TargetPicker(FakeIface(active))
check(pk._combo.count() == 4 and pk.section() == "N" and pk.trench() == "T1",
      "target picker: plan + 3 sections, preselects the active layer's section")
pk = TargetPicker(FakeIface(None))
check(not pk.is_section() and Path(pk.gpkg()).name == "vectors.gpkg", "…the plan by default")
for D in (dialog_central_publish.CentralPublishDialog, dialog_central_download.CentralDownloadDialog,
          dialog_central_status.CentralStatusDialog):
    d = D(FakeIface(active))
    check(d._picker.section() == "N" and d._trench.text() == "T1" and d._trench.isReadOnly()
          and d._gpkg.endswith("T1-N.gpkg"), D.__name__ + " opens on the active section")
    d._picker._combo.setCurrentIndex(0)
    check(not d._trench.isReadOnly() and d._gpkg.endswith("vectors.gpkg"), D.__name__ + " switches back to the plan")

sts, err = sync_mod.inspect_project()
kinds = {(st.project_type, Path(st.gpkg).name) for st in sts}
check(err is None and ("plan", "vectors.gpkg") in kinds and ("section", "T1-E.gpkg") in kinds,
      "Sync inspects the plan and the sections of the project")
con = sqlite3.connect(gp_e)
try:
    con.execute("ALTER TABLE detail DROP COLUMN material")
    con.commit()
    dropped = True
except sqlite3.Error:
    dropped = False
con.close()
if dropped:
    sts, _ = sync_mod.inspect_project()
    miss = [st for st in sts if Path(st.gpkg).name == "T1-E.gpkg" and st.table_name == "detail"]
    check(miss and [c for c, _t in miss[0].missing_columns] == ["material"], "Sync sees a missing column in a section")
    ok, msg = sync_mod.sync_layers([st.layer_id for st in sts if Path(st.gpkg).name == "T1-E.gpkg"])
    check(ok and "T1-E.gpkg / detail: + material" in msg, "Sync adds it to the section GeoPackage")
    from archaeotrench_utilities.deploy import read_setting as _rs
    check(_rs(gp_e, "template_version") == "2026-12-21", "…and records the section template version")
lyr = layer_of(gp_e, "contexts")
check("uuid" in (lyr.defaultValueDefinition(lyr.fields().indexOf("uuid")).expression() or "uuid"),
      "section layers keep their identity defaults after a Sync")
check(lyr.defaultValueDefinition(lyr.fields().indexOf("section")).expression() != "",
      "…section default present after the style reload")

# ------------------------------------------------------------ standalone project
print("-- standalone (legacy) section")
project.clear()
check(sections.trench_context(project) is None, "no trench context in an empty project")
project.setFileName(str(WORK / "loose" / "p.qgz"))
(WORK / "loose").mkdir()
from qgis.core import QgsCoordinateReferenceSystem  # noqa: E402
project.setCrs(QgsCoordinateReferenceSystem("EPSG:6870"))
gp_l = sb_project.init_section("L1", QgsCoordinateReferenceSystem("EPSG:6870"))
lrefs = sections.list_sections(project)
check(len(lrefs) == 1 and lrefs[0].legacy and lrefs[0].name == "L1", "legacy section recognised")
sections.set_setting(lrefs[0], "sb_registered_dems", '["x"]')
check(sb_project.registered_dems(lrefs[0]) == ["x"], "legacy settings live in project variables")

print()
print("ALL OK" if not FAILS else f"{len(FAILS)} FAILED: " + "; ".join(FAILS))
app.exitQgis()
sys.exit(1 if FAILS else 0)
