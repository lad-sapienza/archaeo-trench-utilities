"""Headless test of the context browser (QGIS offscreen).

Builds a throw-away trench GeoPackage and a fake template, loads the plugin
with a minimal iface, drives the dock and the Layers panel, and checks set
groups, saving, renaming (both ways), indicators, per-set switches, zoom,
save/reopen cycles, migration from the first version and unload.

Run with the Python that ships with QGIS:

    QT_QPA_PLATFORM=offscreen python3 tests/test_context_browser.py . /tmp/atu-test

HOME is redirected into the work directory before anything is imported, so
the real ~/.archaeotrench template is never touched.
"""
import json
import os
import sys
import zipfile
from pathlib import Path
from unittest import mock

REPO, WORK = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
WORK.mkdir(parents=True, exist_ok=True)
os.environ["HOME"] = str(WORK / "home")
(WORK / "home").mkdir(exist_ok=True)
sys.path.insert(0, str(REPO))

from qgis.core import (  # noqa: E402
    QgsApplication, QgsCoordinateReferenceSystem, QgsExpressionContextUtils,
    QgsFeature, QgsField, QgsFields, QgsGeometry, QgsLayerTreeModel, QgsPointXY,
    QgsProject, QgsRectangle, QgsVectorFileWriter, QgsVectorLayer, QgsWkbTypes,
)
from qgis.gui import QgsLayerTreeView, QgsMapCanvas, QgsMessageBar  # noqa: E402
from qgis.PyQt.QtCore import QVariant  # noqa: E402
from qgis.PyQt.QtTest import QTest  # noqa: E402
from qgis.PyQt.QtWidgets import QMainWindow, QMenu  # noqa: E402

app = QgsApplication([], True)
app.initQgis()

FAILS = []


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        FAILS.append(msg)


def wait(ms=400):
    QTest.qWait(ms)


# ---------------------------------------------------------------- test data
CRS = QgsCoordinateReferenceSystem("EPSG:6870")
GPKG = WORK / "vectors.gpkg"
for suffix in ("", "-wal", "-shm"):
    p = Path(str(GPKG) + suffix)
    if p.exists():
        p.unlink()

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
    return QgsGeometry.fromRect(QgsRectangle(x, y, x + s, y + s))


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
    q = tpl / "filer-by-context-name" / f"{table}.qml"
    lyr.saveNamedStyle(str(q))
    q.write_text(q.read_text().replace("<qgis ", "<qgis filtertag=\"@layer_name\" ", 1))
    del lyr

# ------------------------------------------------------------ pure helpers
from archaeotrench_utilities import context_browser as cb  # noqa: E402
from archaeotrench_utilities.compat import CHECKED, USER_ROLE  # noqa: E402

check(sorted(["10", "B3", "2", "1001", "1", "BA-12", "B10"], key=cb.natural_key)
      == ["1", "2", "10", "1001", "B3", "B10", "BA-12"], "natural sort")
check(cb.build_filter([]) == "0 = 1", "empty filter matches nothing")
check(cb.build_filter(["10", "2", "O'Neil", "2"]) == "\"context\" IN ('2', '10', 'O''Neil')",
      "filter: dedup, natural order, quote escaping")
check(cb.parse_display_name("Fase III *") == "Fase III" and cb.parse_display_name("Fase III*") == "Fase III"
      and cb.display_name("X", True) == "X *", "display name with/without the dirty marker")

infos = cb.list_contexts(str(GPKG))
check([i.context for i in infos] == ["1", "2", "10", "100", "1001", "B3", "BA-12", "O'Neil"],
      "list_contexts finds every context (NULL skipped)")
by = {i.context: i for i in infos}
check(by["B3"].counts == {"elevations": 3, "detail": 2, "contexts": 1}, "per-table counts")
check(by["2"].context_type == "cut", "context_type read")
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
        self.view = QgsLayerTreeView(self.win)
        self.model = QgsLayerTreeModel(QgsProject.instance().layerTreeRoot())   # keep a reference
        self.view.setModel(self.model)

    def mainWindow(self): return self.win
    def mapCanvas(self): return self.canvas
    def messageBar(self): return self.bar
    def pluginMenu(self): return self.plugin_menu
    def layerTreeView(self): return self.view
    def addToolBar(self, name): return self.win.addToolBar(name)
    def addDockWidget(self, area, dock): self.docks.append(dock); self.win.addDockWidget(area, dock)
    def removeDockWidget(self, dock): self.docks.remove(dock); self.win.removeDockWidget(dock)


iface = FakeIface()
warnings = []
iface.bar.pushWarning = lambda title, msg: warnings.append(msg)

from archaeotrench_utilities.plugin import ArchaeoTrenchPlugin  # noqa: E402

plugin = ArchaeoTrenchPlugin(iface)
plugin.initGui()
check(plugin._cb_action is not None and plugin._cb_action.isCheckable(), "action added")
check(plugin._cb_watcher is not None, "watcher created with the plugin")

plugin.toggle_context_browser(True)
dock = plugin._cb_dock
iface.win.show()
wait(50)
check(dock.isUserVisible() and plugin._cb_action.isChecked(), "dock shown, action checked")
check(dock._list.count() == 8, "dock lists 8 contexts")
check(not dock._ctx_box.isEnabled() and "Add a saved set" in dock._status.text(),
      "no set yet: contexts disabled, hint shown")
check(cb.set_groups(project) == [], "opening the dock does not touch the project")


def ask(name):
    return mock.patch("archaeotrench_utilities.dock_context_browser.QInputDialog.getText",
                      return_value=(name, True))


YES = mock.patch("archaeotrench_utilities.dock_context_browser.QMessageBox.question",
                 return_value=__import__("archaeotrench_utilities.compat", fromlist=["x"]).MSGBOX_YES)


def tick(*contexts, on=True):
    for i in range(dock._list.count()):
        it = dock._list.item(i)
        if it.data(USER_ROLE) in contexts:
            it.setCheckState(CHECKED if on else 0)
    wait()


def ticked():
    return [dock._list.item(i).data(USER_ROLE) for i in range(dock._list.count())
            if dock._list.item(i).checkState() == CHECKED]


def counts(name):
    g = cb.find_group(project, name)
    return {t: lyr.featureCount() for t, lyr in cb.group_layers(g).items()}


def vidx(node):
    """Index of a node in the view (through the view's proxy model when there is one)."""
    if hasattr(iface.view, "node2index"):
        return iface.view.node2index(node)
    return iface.view.layerTreeModel().node2index(node)


def indicator_count(group):
    return sum(1 for ind in iface.view.indicators(group) if ind.property("archaeotrench_cb_indicator"))


# ---- new set, ticks, save
with ask("Fase III"):
    dock._new_set()
wait(100)
g3 = cb.find_group(project, "Fase III")
check(g3 is not None and g3.name() == "Fase III *" and root.children()[0] is g3,
      "New… creates the group at the top, marked unsaved")
check(sorted(cb.group_layers(g3)) == ["contexts", "detail", "elev_change", "elevations"]
      and [n.layer().name() for n in g3.findLayers()]
      == ["elevations · Fase III", "detail · Fase III", "contexts · Fase III", "elev_change · Fase III"],
      "four layers named after the set, in order")
check(counts("Fase III")["contexts"] == 0, "new set shows nothing")
check(dock._active == "Fase III" and dock._ctx_box.isEnabled(), "new set is active")
check(indicator_count(g3) == 1, "indicator next to the group")

tick("1", "1001", "O'Neil")
check(counts("Fase III") == {"elevations": 9, "detail": 6, "contexts": 3, "elev_change": 3},
      f"ticks filter the set {counts('Fase III')}")
check("'100'" not in cb.group_layers(g3)["contexts"].subsetString(), "1001 ≠ 100")
check(abs(cb.group_layers(g3)["contexts"].opacity() - 0.42) < 1e-6,
      "style: @layer_name set skipped, default used")
check(dock._btn_save.isEnabled() and not dock._btn_revert.isEnabled(), "never saved: Save on, Revert off")

dock._save_set()
check(cb.read_set(str(GPKG), "Fase III") == ["1", "1001", "O'Neil"], "set saved in the GeoPackage")
check(g3.name() == "Fase III" and not cb.group_dirty(g3), "saved: marker gone")
check(dock._sets_list.item(0).text() == "Fase III", "sets list shows the saved name")

# ---- dirty + revert
tick("B3")
check(g3.name() == "Fase III *" and counts("Fase III")["contexts"] == 4, "a change marks the set unsaved")
check(dock._btn_revert.isEnabled(), "Revert enabled")
dock._revert_set()
check(g3.name() == "Fase III" and counts("Fase III")["contexts"] == 3
      and ticked() == ["1", "1001", "O'Neil"], "Revert restores the saved set")

# ---- second set
with ask("Fase IV"):
    dock._new_set()
wait(100)
tick("2", "10")
dock._save_set()
g4 = cb.find_group(project, "Fase IV")
check([cb.group_set_name(g) for g in cb.set_groups(project)] == ["Fase IV", "Fase III"],
      "two set groups on the map")
check(counts("Fase IV")["contexts"] == 2 and counts("Fase III")["contexts"] == 3, "each group has its own filter")
check(indicator_count(g4) == 1 and indicator_count(g3) == 1, "one indicator per group")

# ---- per-set switches
dock._layer_boxes["elevations"].setChecked(False)
check(cb.table_visible(g4, "elevations") is False and cb.table_visible(g3, "elevations") is True,
      "switches act on the active set only")

# ---- activation from the sets list and from the Layers panel
dock._sets_list.setCurrentRow(1)
wait(50)
check(dock._active == "Fase III" and ticked() == ["1", "1001", "O'Neil"], "list selection activates a set")
check(dock._layer_boxes["elevations"].isChecked(), "switches follow the active set")
iface.view.setCurrentIndex(vidx(gen))
iface.view.setCurrentIndex(vidx(g4))
wait(50)
check(dock._active == "Fase IV" and ticked() == ["2", "10"], "selecting the group in the Layers panel activates it")
layer_node = g3.findLayers()[0]
iface.view.setCurrentIndex(vidx(layer_node))
wait(50)
check(dock._active == "Fase III", "selecting a layer of a set activates its set")
iface.view.clicked.emit(vidx(g4))
wait(50)
check(dock._active == "Fase IV", "clicking the group activates it")
dock.activate("Fase III")

# ---- rename from the dock
dock.activate("Fase IV")
with ask("Fase IV bis"):
    dock._rename_set()
wait(50)
check(cb.list_sets(str(GPKG)) == ["Fase III", "Fase IV bis"], "Rename… renames the saved set")
check(g4.name() == "Fase IV bis" and cb.group_layers(g4)["contexts"].name() == "contexts · Fase IV bis",
      "Rename… renames group and layers")
check(dock._active == "Fase IV bis" and dock._sets_list.currentItem().text() == "Fase IV bis",
      "dock follows the rename")

# ---- rename from the Layers panel
g4.setName("Fase 4")
wait(50)
check(cb.list_sets(str(GPKG)) == ["Fase 4", "Fase III"], "renaming the group renames the saved set")
check(cb.group_set_name(g4) == "Fase 4" and cb.group_layers(g4)["elevations"].name() == "elevations · Fase 4",
      "…and its layers")
check(dock._active == "Fase 4", "…and the dock keeps it active")

warnings.clear()
g4.setName("Fase III")
wait(50)
check(g4.name() == "Fase 4" and cb.list_sets(str(GPKG)) == ["Fase 4", "Fase III"] and warnings,
      "renaming onto an existing set is refused and reverted")

tick("100")
check(g4.name() == "Fase 4 *", "dirty again")
g4.setName("Fase 4")              # user deletes the " *" by hand
wait(50)
check(g4.name() == "Fase 4 *", "the unsaved marker comes back if edited away")
dock._revert_set()

# ---- remove + add back
dock.activate("Fase 4")
dock._remove_set()
wait(50)
check(cb.find_group(project, "Fase 4") is None and len(project.mapLayers()) == 9,
      "Remove takes group and layers off the map")
check("Fase 4" in cb.list_sets(str(GPKG)) and dock._active == "Fase III", "saved set kept; another set active")
dock._fill_add_menu()
labels = {a.text(): a.isEnabled() for a in dock._add_menu.actions()}
check(labels == {"Fase III  (3)": False, "Fase 4  (2)": True}, f"Add menu {labels}")
dock._add_saved("Fase 4")
wait(100)
g4 = cb.find_group(project, "Fase 4")
check(g4 is not None and not cb.group_dirty(g4) and counts("Fase 4")["contexts"] == 2
      and dock._active == "Fase 4", "Add puts the saved set back on the map")

# ---- delete saved set → stays on map as unsaved
with YES:
    dock._delete_saved("Fase 4")
wait(50)
check("Fase 4" not in cb.list_sets(str(GPKG)) and g4.name() == "Fase 4 *",
      "deleting the saved set leaves it on the map, unsaved")
dock._save_set()
check(cb.read_set(str(GPKG), "Fase 4") == ["2", "10"], "…and it can be saved again")

# ---- From map, zoom
gen_ctx = project.mapLayersByName("contexts")[0]
gen_ctx.selectByExpression("\"context\" = '100'")
dock._from_map()
wait()
check(ticked() == ["2", "10", "100"] and counts("Fase 4")["contexts"] == 3, "From map adds to the active set")
gen_ctx.removeSelection()
iface.canvas.setExtent(QgsRectangle(-1000, -1000, 1000, 1000))
dock._zoom()
ext = iface.canvas.extent()
check(ext.xMinimum() > 5 and ext.xMaximum() < 40, f"Zoom to the active set {ext.toString(1)}")
dock._revert_set()

# ---- "Sync from template" reloads QML on every layer
from archaeotrench_utilities import styles  # noqa: E402
styles.apply_style_set("default")
tick("BA-12")
check(len(cb.set_groups(project)) == 2 and len(project.mapLayers()) == 13
      and counts("Fase 4")["contexts"] == 3, "sets survive a style reload (Sync from template)")
dock._revert_set()

# ---- editing mode
lyr = cb.group_layers(g4)["detail"]
lyr.startEditing()
warnings.clear()
tick("1")
check(any("detail · Fase 4" in w for w in warnings), "layer in editing mode reported")
lyr.rollBack()
dock._revert_set()

# ---- Gen untouched
check(all(project.mapLayersByName(t)[0].subsetString() == "" for t in ("contexts", "detail", "elevations")),
      "Gen layers are not filtered")

# ---- save / reopen (twice)
dock.activate("Fase 4")
dock._layer_boxes["elevations"].setChecked(False)     # Add rebuilt the group: hide again
qgz = WORK / "trench.qgz"
for cycle in (1, 2):
    dock.activate("Fase III")
    tick("B3")                          # leave Fase III unsaved on purpose
    project.write(str(qgz))
    if cycle == 1:
        qgs = zipfile.ZipFile(qgz)
        text = qgs.read([n for n in qgs.namelist() if n.endswith(".qgs")][0]).decode()
        check("subset=" in text and "archaeotrench/cb_set" in text,
              "filter and set properties saved in the .qgz")
    project.clear()
    wait(100)
    check(dock._list.count() == 0 and dock._sets_list.count() == 0, f"[{cycle}] cleared project → empty dock")
    project.read(str(qgz))
    wait(300)
    names = [g.name() for g in cb.set_groups(project)]
    check(names == ["Fase 4", "Fase III *"], f"[{cycle}] groups back, unsaved marker kept {names}")
    g3, g4 = cb.find_group(project, "Fase III"), cb.find_group(project, "Fase 4")
    check(indicator_count(g3) == 1 and indicator_count(g4) == 1, f"[{cycle}] indicators re-added")
    check(dock._active == "Fase III" and ticked() == ["1", "1001", "B3", "O'Neil"],
          f"[{cycle}] active set and ticks restored")
    check(counts("Fase III")["contexts"] == 4 and cb.table_visible(g4, "elevations") is False,
          f"[{cycle}] filters and hidden layers restored")
    tick("BA-12")
    check(counts("Fase III")["contexts"] == 5 and len(project.mapLayers()) == 13,
          f"[{cycle}] reopened project keeps working, no duplicates")
    tick("BA-12", "B3", on=False)
    check(not cb.group_dirty(g3), f"[{cycle}] back to the saved set → not dirty")

# ---- indicator click opens the dock on the set
plugin.toggle_context_browser(False)
dock.activate("Fase 4")
ind = [i for i in iface.view.indicators(g3) if i.property("archaeotrench_cb_indicator")][0]
ind.clicked.emit(vidx(g3))
wait(50)
check(dock.isUserVisible() and dock._active == "Fase III", "indicator click opens the dock on that set")

# ---- migration from the first version (one fixed group)
project.clear()
wait(50)
legacy = root.addGroup("Context browser")
ids = {}
for t in ("elevations", "contexts"):
    lyr = QgsVectorLayer(f"{GPKG}|layername={t}|subset=\"context\" IN ('2')", f"{t} (browser)", "ogr")
    lyr.setCustomProperty(cb.LEGACY_LAYER_PROPERTY, t)
    project.addMapLayer(lyr, False)
    legacy.addLayer(lyr)
    ids[t] = lyr.id()
gen = root.addGroup("Gen")
lyr = QgsVectorLayer(f"{GPKG}|layername=contexts", "contexts", "ogr")
project.addMapLayer(lyr, False)
gen.addLayer(lyr)
QgsExpressionContextUtils.setProjectVariable(project, cb.LEGACY_VAR_LAYERS, json.dumps(ids))
QgsExpressionContextUtils.setProjectVariable(project, cb.LEGACY_VAR_SELECTION, json.dumps(["2"]))
legacy_qgz = WORK / "legacy.qgz"
project.write(str(legacy_qgz))
project.clear()
wait(50)
project.read(str(legacy_qgz))
wait(300)
g = cb.find_group(project, "Context browser")
check(g is not None and g.name() == "Context browser *" and cb.group_contexts(g) == ["2"],
      "first-version group becomes the unsaved set “Context browser”")
check(not QgsExpressionContextUtils.projectScope(project).variable(cb.LEGACY_VAR_LAYERS),
      "legacy variables removed")
check(dock._active == "Context browser" and ticked() == ["2"], "…and the dock picks it up")
tick("10")
check(counts("Context browser") == {"elevations": 6, "contexts": 2},
      f"migrated set keeps working {counts('Context browser')}")

# ---- unload
plugin.toggle_context_browser(False)
check(not dock.isUserVisible() and not plugin._cb_action.isChecked(), "dock hidden")
g = cb.find_group(project, "Context browser")
plugin.unload()
check(plugin._cb_dock is None and not iface.docks, "unload removes the dock")
check(indicator_count(g) == 0, "unload removes the indicators")

print()
print("FAILED:" if FAILS else "ALL OK", *FAILS, sep="\n  ")
app.exitQgis()
sys.exit(1 if FAILS else 0)
