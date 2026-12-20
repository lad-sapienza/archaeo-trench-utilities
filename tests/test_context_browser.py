"""Headless test of the context browser (QGIS offscreen).

Builds a throw-away trench GeoPackage and a fake template, loads the plugin
with a minimal iface, drives the dock and checks filters, sets, switches,
zoom, save/reopen cycles and unload.

Run with the Python that ships with QGIS:

    QT_QPA_PLATFORM=offscreen python3 tests/test_context_browser.py . /tmp/atu-test

HOME is redirected into the work directory before anything is imported, so
the real ~/.archaeotrench template is never touched.
"""
import os
import sys
from pathlib import Path

REPO, WORK = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
WORK.mkdir(parents=True, exist_ok=True)
os.environ["HOME"] = str(WORK / "home")
(WORK / "home").mkdir(exist_ok=True)
sys.path.insert(0, str(REPO))

from qgis.core import (  # noqa: E402
    QgsApplication, QgsCoordinateReferenceSystem, QgsExpressionContextUtils,
    QgsFeature, QgsField, QgsFields, QgsGeometry, QgsPointXY, QgsProject,
    QgsVectorFileWriter, QgsVectorLayer, QgsWkbTypes,
)
from qgis.gui import QgsMapCanvas, QgsMessageBar  # noqa: E402
from qgis.PyQt.QtCore import QVariant  # noqa: E402
from qgis.PyQt.QtWidgets import QMainWindow, QMenu  # noqa: E402
from qgis.PyQt.QtTest import QTest  # noqa: E402

app = QgsApplication([], True)
app.initQgis()

FAILS = []


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


# ---------------------------------------------------------------- test data
CRS = QgsCoordinateReferenceSystem("EPSG:6870")
GPKG = WORK / "vectors.gpkg"
if GPKG.exists():
    GPKG.unlink()

# context -> (x, y, type)
CONTEXTS = {
    "1": (0, 0, "deposit"), "2": (10, 0, "cut"), "10": (20, 0, "deposit"),
    "100": (30, 0, "structure"), "1001": (40, 0, "deposit"),
    "B3": (50, 0, "deposit"), "BA-12": (60, 0, "bedrock"), "O'Neil": (70, 0, "deposit"),
}


def write_layer(name, geom_type, fields, rows, first):
    qf = QgsFields()
    for fname, ftype in fields:
        qf.append(QgsField(fname, ftype))
    opts = QgsVectorFileWriter.SaveVectorOptions()
    opts.driverName = "GPKG"
    opts.layerName = name
    opts.actionOnExistingFile = (QgsVectorFileWriter.CreateOrOverwriteFile if first
                                 else QgsVectorFileWriter.CreateOrOverwriteLayer)
    writer = QgsVectorFileWriter.create(str(GPKG), qf, geom_type, CRS,
                                        QgsProject.instance().transformContext(), opts)
    for geom, attrs in rows:
        f = QgsFeature(qf)
        f.setGeometry(geom)
        f.setAttributes(attrs)
        writer.addFeature(f)
    del writer


def square(x, y, s=4):
    return QgsGeometry.fromRect(__import__("qgis.core", fromlist=["QgsRectangle"]).QgsRectangle(x, y, x + s, y + s))


S, D = QVariant.String, QVariant.Double
write_layer("contexts", QgsWkbTypes.Polygon, [("context", S), ("context_type", S)],
            [(square(x, y), [c, t]) for c, (x, y, t) in CONTEXTS.items()], True)
write_layer("detail", QgsWkbTypes.Polygon, [("context", S), ("material", S)],
            [(square(x + 1, y + 1, 1), [c, m]) for c, (x, y, _) in CONTEXTS.items()
             for m in ("stone", "pottery")], False)
write_layer("elevations", QgsWkbTypes.Point, [("elevation", D), ("context", S)],
            [(QgsGeometry.fromPointXY(QgsPointXY(x + dx, y + 2)), [100.0 + dx, c])
             for c, (x, y, _) in CONTEXTS.items() for dx in (0.5, 1.5, 2.5)]
            + [(QgsGeometry.fromPointXY(QgsPointXY(0, 0)), [99.0, None])], False)
write_layer("elev_change", QgsWkbTypes.LineString, [("context", S)],
            [(QgsGeometry.fromPolylineXY([QgsPointXY(x, y), QgsPointXY(x + 4, y + 4)]), [c])
             for c, (x, y, _) in CONTEXTS.items() if c != "B3"], False)
write_layer("limits", QgsWkbTypes.Polygon, [("trench", S)], [(square(-5, -5, 90), ["T1"])], False)

# ---------------------------------------------------------- fake template
tpl = Path.home() / ".archaeotrench" / "types" / "plan" / "styles"
for set_name in ("default", "filer-by-context-name"):
    (tpl / set_name).mkdir(parents=True, exist_ok=True)
for table in ("contexts", "detail", "elevations", "elev_change"):
    lyr = QgsVectorLayer(f"{GPKG}|layername={table}", table, "ogr")
    lyr.setOpacity(0.42)                       # marker of the "default" set
    lyr.saveNamedStyle(str(tpl / "default" / f"{table}.qml"))
    lyr.setOpacity(0.13)                       # marker of the @layer_name set
    lyr.saveNamedStyle(str(tpl / "filer-by-context-name" / f"{table}.qml"))
    q = tpl / "filer-by-context-name" / f"{table}.qml"
    q.write_text(q.read_text().replace("<qgis ", "<qgis filtertag=\"@layer_name\" ", 1))

# ------------------------------------------------------------ pure helpers
from archaeotrench_utilities import context_browser as cb  # noqa: E402

check([c for c in sorted(["10", "B3", "2", "1001", "1", "BA-12", "B10"], key=cb.natural_key)]
      == ["1", "2", "10", "1001", "B3", "B10", "BA-12"], "natural sort")
check(cb.build_filter([]) == "0 = 1", "empty filter matches nothing")
check(cb.build_filter(["10", "2", "O'Neil", "2"]) == "\"context\" IN ('2', '10', 'O''Neil')",
      "filter: dedup, natural order, quote escaping")

infos = cb.list_contexts(str(GPKG))
check([i.context for i in infos] == ["1", "2", "10", "100", "1001", "B3", "BA-12", "O'Neil"],
      "list_contexts finds every context (NULL skipped)")
by = {i.context: i for i in infos}
check(by["B3"].counts == {"elevations": 3, "detail": 2, "contexts": 1}, "per-table counts")
check(by["2"].context_type == "cut", "context_type read")
check(cb.present_tables(str(GPKG)) == ["elevations", "detail", "contexts", "elev_change"],
      "present_tables (limits excluded)")
check(cb.list_sets(str(GPKG)) == [], "no sets table yet → []")

# ------------------------------------------------------------ project
project = QgsProject.instance()
project.setCrs(CRS)
root = project.layerTreeRoot()
gen = root.addGroup("Gen")
for t in ("elevations", "detail", "contexts", "elev_change", "limits"):
    lyr = QgsVectorLayer(f"{GPKG}|layername={t}", t, "ogr")
    project.addMapLayer(lyr, False)
    gen.addLayer(lyr)
QgsExpressionContextUtils.setProjectVariable(project, "at_active_style", "filer-by-context-name")


class FakeIface:
    def __init__(self):
        self.win = QMainWindow()
        self.canvas = QgsMapCanvas(self.win)
        self.canvas.setDestinationCrs(CRS)
        self.canvas.resize(800, 600)
        self.bar = QgsMessageBar()
        self.plugin_menu = QMenu()
        self.docks = []

    def mainWindow(self): return self.win
    def mapCanvas(self): return self.canvas
    def messageBar(self): return self.bar
    def pluginMenu(self): return self.plugin_menu
    def addToolBar(self, name): return self.win.addToolBar(name)
    def addDockWidget(self, area, dock): self.docks.append(dock); self.win.addDockWidget(area, dock)
    def removeDockWidget(self, dock): self.docks.remove(dock); self.win.removeDockWidget(dock)


iface = FakeIface()
from archaeotrench_utilities.plugin import ArchaeoTrenchPlugin  # noqa: E402

plugin = ArchaeoTrenchPlugin(iface)
plugin.initGui()
check(plugin._cb_action is not None and plugin._cb_action.isCheckable(), "action added")

plugin.toggle_context_browser(True)
dock = plugin._cb_dock
iface.win.show()
QTest.qWait(50)
check(dock is not None and dock.isUserVisible(), "dock shown")
check(plugin._cb_action.isChecked(), "action checked state follows dock")
check(dock._list.count() == 8, "dock lists 8 contexts")
check(not cb.browser_layers(project), "opening the dock does not touch the project")


def tick(*contexts):
    for i in range(dock._list.count()):
        it = dock._list.item(i)
        if it.data(cb_USER_ROLE) in contexts:
            it.setCheckState(CHECKED)


from archaeotrench_utilities.compat import CHECKED, USER_ROLE as cb_USER_ROLE  # noqa: E402

tick("1", "1001", "O'Neil")
QTest.qWait(400)
layers = cb.browser_layers(project)
check(set(layers) == {"elevations", "detail", "contexts", "elev_change"}, "browser layers created")
check(root.findGroup("Context browser") is not None and root.children()[0].name() == "Context browser",
      "browser group at top")
grp = root.findGroup("Context browser")
check([n.layer().customProperty(cb.LAYER_PROPERTY) for n in grp.findLayers()]
      == ["elevations", "detail", "contexts", "elev_change"], "browser layer order")
counts = {t: l.featureCount() for t, l in layers.items()}
check(counts == {"elevations": 9, "detail": 6, "contexts": 3, "elev_change": 3}, f"feature counts {counts}")
check("1001" in layers["contexts"].subsetString() and "'100'" not in layers["contexts"].subsetString(),
      "1001 ≠ 100 (the regex bug is gone)")
check(abs(layers["contexts"].opacity() - 0.42) < 1e-6,
      "style: @layer_name set skipped, fallback to default")
check(cb.stored_selection(project) == ["1", "1001", "O'Neil"], "selection stored in project variable")
check(dock._status.text().startswith("3 of 8"), f"status: {dock._status.text()}")

# "Sync from template" reapplies QML to every layer: browser must survive it
from archaeotrench_utilities import styles  # noqa: E402
styles.apply_style_set("default")
tick("2")
QTest.qWait(400)
check(len(cb.browser_layers(project)) == 4 and len(project.mapLayers()) == 9,
      "no duplicate layers after a style reload (Sync from template)")
check(layers["contexts"].featureCount() == 4, "still filtering after a style reload")
for i in range(dock._list.count()):
    if dock._list.item(i).data(cb_USER_ROLE) == "2":
        dock._list.item(i).setCheckState(__import__("archaeotrench_utilities.compat", fromlist=["x"]).UNCHECKED)
QTest.qWait(400)

# Search + All (only visible)
dock._search.setText("B")
dock._bulk("all")
QTest.qWait(400)
check(set(cb.stored_selection(project)) == {"1", "1001", "O'Neil", "B3", "BA-12"}, "All honours search")
dock._search.setText("")

# Save set, clear, reload set
from unittest import mock  # noqa: E402
with mock.patch("archaeotrench_utilities.dock_context_browser.QInputDialog.getText",
                return_value=("Fase III", True)):
    dock._save_set()
check(cb.read_set(str(GPKG), "Fase III") == ["1", "1001", "B3", "BA-12", "O'Neil"], "set saved in GPKG")
check(dock._set_combo.currentData() == "Fase III", "combo shows saved set")
dock._bulk("none")
QTest.qWait(400)
check(cb.stored_selection(project) == [] and layers["contexts"].featureCount() == 0, "None → empty")
check(dock._set_combo.currentData() is None, "manual change detaches the set")
cb.save_set(str(GPKG), "Ghost", ["2", "999"])
dock._reload_sets()
dock._set_combo.setCurrentIndex(dock._set_combo.findData("Fase III"))
dock._on_set_activated(0)
QTest.qWait(400)
check(layers["contexts"].featureCount() == 5, "loading a set filters the layers")
dock._set_combo.setCurrentIndex(dock._set_combo.findData("Ghost"))
dock._on_set_activated(0)
QTest.qWait(400)
check(cb.stored_selection(project) == ["2"] and dock._set_combo.currentData() == "Ghost",
      "set with unknown context: known ones ticked, set stays selected")

# Layer switches
dock._layer_boxes["elevations"].setChecked(False)
check(cb.table_visible(project, "elevations") is False, "switch hides elevations")
dock._layer_boxes["elevations"].setChecked(True)
check(cb.table_visible(project, "elevations") is True, "switch shows elevations")

# From map
gen_ctx = project.mapLayersByName("contexts")[0]
gen_ctx.selectByExpression("\"context\" IN ('10', '100')")
dock._from_map()
QTest.qWait(400)
check(cb.stored_selection(project) == ["2", "10", "100"], "From map adds selected contexts")
gen_ctx.removeSelection()

# Zoom
iface.canvas.setExtent(__import__("qgis.core", fromlist=["QgsRectangle"]).QgsRectangle(-1000, -1000, 1000, 1000))
dock._zoom()
ext = iface.canvas.extent()
check(ext.xMinimum() > 5 and ext.xMaximum() < 40 and ext.width() < 100, f"zoom to shown contexts {ext.toString(1)}")

# Editing mode is reported, not crashed
layers["detail"].startEditing()
skipped = cb.apply_selection(project, ["1"])
check(skipped == ["detail (browser)"], "layer in editing mode skipped")
layers["detail"].rollBack()
cb.apply_selection(project, ["2", "10", "100"])

# Save, close, reopen
qgz = WORK / "trench.qgz"
project.write(str(qgz))
import zipfile  # noqa: E402
qgs = zipfile.ZipFile(qgz).read([n for n in zipfile.ZipFile(qgz).namelist() if n.endswith(".qgs")][0]).decode()
check("subset=" in qgs, "filter saved in the .qgz (readable without the plugin)")
project.clear()
QTest.qWait(100)
check(dock._list.count() == 0, "cleared project → empty list")
project.read(str(qgz))
QTest.qWait(200)
layers = cb.browser_layers(project)
check(layers["contexts"].featureCount() == 3, "filter restored from the .qgz")
checked = [dock._list.item(i).data(cb_USER_ROLE) for i in range(dock._list.count())
           if dock._list.item(i).checkState() == CHECKED]
check(checked == ["2", "10", "100"], "ticks restored after reopening")
tick("B3")
QTest.qWait(400)
layers = cb.browser_layers(project)
check(len(layers) == 4 and len(project.mapLayers()) == 9, "no duplicate layers after reopening")
check(layers["contexts"].featureCount() == 4, "reopened project keeps working")
check(abs(layers["contexts"].opacity() - 0.42) < 1e-6, "style kept when layers are rebuilt")
grp = root.findGroup("Context browser")
order = [n.layer().customProperty(cb.LAYER_PROPERTY) for n in grp.findLayers()]
check(order == ["elevations", "detail", "contexts", "elev_change"], f"order kept when layers are rebuilt {order}")
dock._layer_boxes["detail"].setChecked(False)
check(cb.table_visible(project, "detail") is False, "switches act on rebuilt layers")
# a second save/reopen cycle
project.write(str(qgz)); project.clear(); QTest.qWait(50); project.read(str(qgz)); QTest.qWait(200)
layers = cb.browser_layers(project)
check(layers["contexts"].featureCount() == 4 and cb.table_visible(project, "detail") is False,
      "second reopen: filter and hidden layer kept")
tick("BA-12"); QTest.qWait(400)
check(cb.browser_layers(project)["contexts"].featureCount() == 5, "second reopen keeps working")

# Gen layers untouched
check(all(project.mapLayersByName(t)[0].subsetString() == "" for t in ("contexts", "detail", "elevations")),
      "Gen layers are not filtered")

# Toggle off / unload
plugin.toggle_context_browser(False)
check(not dock.isUserVisible() and not plugin._cb_action.isChecked(), "dock hidden")
plugin.unload()
check(plugin._cb_dock is None and not iface.docks, "unload removes the dock")

print()
print("FAILED:" if FAILS else "ALL OK", *FAILS, sep="\n  ")
app.exitQgis()
sys.exit(1 if FAILS else 0)
