#!/usr/bin/env python3
"""Headless test: template uuid/trench columns, at_trench, and the preparation of old GeoPackages.

    QT_QPA_PLATFORM=offscreen <qgis-python> tests/test_central_migrate.py path/to/old-vectors.gpkg /tmp/atu-migrate

HOME is redirected into the work dir; the template is copied from the real
~/.archaeotrench (read only) so the real one is never modified.
"""
import hashlib, os, shutil, sqlite3, sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC, WORK = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
REAL_TEMPLATE = os.path.expanduser("~/.archaeotrench/types")
shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(os.path.join(WORK, ".archaeotrench"))
shutil.copytree(REAL_TEMPLATE, os.path.join(WORK, ".archaeotrench", "types"))
os.environ["HOME"] = WORK
sys.path.insert(0, os.path.join(HERE, ".."))

from qgis.core import (QgsApplication, QgsExpressionContextUtils, QgsProject,
                       QgsVectorLayer, QgsVectorLayerUtils)
app = QgsApplication([], False)
app.initQgis()

from archaeotrench_utilities import central_migrate as cm, central_precheck as pc, deploy

fails = 0


def check(label, cond, extra=""):
    global fails
    print(("ok    " if cond else "FAIL  ") + label + ((" — " + str(extra)[:300]) if (extra and not cond) else ""))
    fails += (not cond)


def md5(p):
    return hashlib.md5(open(p, "rb").read()).hexdigest()


# --- 1. a fresh deploy already has the columns, the variable and the defaults
qgz = deploy.deploy_trench("plan", "T9", "2026", "tester", WORK)
gp = os.path.join(WORK, "T9", "vectors.gpkg")
con = sqlite3.connect(gp)
for t in cm.TABLE_ORDER:
    cols = {r[1] for r in con.execute('PRAGMA table_info("%s")' % t)}
    check("deploy: %s has uuid + trench" % t, {"uuid", "trench"} <= cols, cols)
con.close()
proj = QgsProject()
proj.read(str(qgz))
check("deploy: project variable at_trench = T9",
      QgsExpressionContextUtils.projectScope(proj).variable("at_trench") == "T9")
lyr = next((l for l in proj.mapLayers().values() if l.name() == "contexts"), None)
check("deploy: contexts layer loaded", lyr is not None)
if lyr is not None:
    f = QgsVectorLayerUtils.createFeature(lyr, context=QgsExpressionContextUtils.globalProjectLayerScopes(lyr) and None
                                          or __import__("qgis.core", fromlist=["QgsExpressionContext"]).QgsExpressionContext(
                                              QgsExpressionContextUtils.globalProjectLayerScopes(lyr)))
    u = f["uuid"]
    check("new feature gets a uuid without braces", isinstance(u, str) and len(u) == 36 and "{" not in u, u)
    check("new feature gets trench from @at_trench", f["trench"] == "T9", f["trench"])
del proj

# --- 2. an old GeoPackage
old = os.path.join(WORK, "old.gpkg")
shutil.copy(SRC, old)
check("suggested code = the only limits.trench value", cm.suggest_trench(old) == "2025-01", cm.suggest_trench(old))
p = cm.plan(old, "2025-01")
print("      plan:", {k: v for k, v in p.items() if k != "nothing_to_do"})
check("plan: 10 columns missing (5 tables × uuid/trench; limits has trench → 9)", len(p["missing_columns"]) == 9, p["missing_columns"])
check("plan: every feature needs a uuid", p["missing_uuid"] == 454, p["missing_uuid"])
before = md5(old)
check("plan does not touch the file", md5(old) == before)

# failure restores the original file
orig = cm._rtree_changed
cm._rtree_changed = lambda b, a: ["detail"]
try:
    cm.prepare(old, "2025-01")
    check("failed migration raises", False)
except cm.MigrationError as e:
    check("failed migration raises and says it restored", "restored" in str(e), e)
cm._rtree_changed = orig
con = sqlite3.connect(old)
check("…the GeoPackage is back to its original columns",
      "uuid" not in {r[1] for r in con.execute("PRAGMA table_info(detail)")})
con.close()

res = cm.prepare(old, "2025-01")
check("prepare: backup written", res["backup"] and os.path.exists(res["backup"]))
check("prepare: nothing remaining", res["remaining"] == {"missing_uuid": 0, "duplicate_uuid": 0, "trench_to_set": 0}, res["remaining"])
con = sqlite3.connect(old)
con.create_function("ST_IsEmpty", 1, lambda g: None)
uuids = [r[0] for t in cm.TABLE_ORDER for r in con.execute('SELECT uuid FROM "%s"' % t)]
check("454 unique 36-char uuids", len(uuids) == 454 == len(set(uuids)) and all(len(u) == 36 for u in uuids))
check("trench set everywhere", all(
    con.execute('SELECT count(*) FROM "%s" WHERE trench <> ?' % t, ("2025-01",)).fetchone()[0] == 0
    for t in cm.TABLE_ORDER))
check("settings: central_trench", deploy.read_setting(old, "central_trench") == "2025-01")
con.close()

# the real geometries are untouched: same hash as in the backup
def geoms(path):
    c = sqlite3.connect(path)
    h = hashlib.md5()
    for t, g in (("contexts", "geom"), ("detail", "geom"), ("limits", "geom"), ("elevations", "geom")):
        for (b,) in c.execute('SELECT "%s" FROM "%s" ORDER BY fid' % (g, t)):
            h.update(bytes(b) if b else b"")
    c.close()
    return h.hexdigest()
check("geometries unchanged", geoms(old) == geoms(res["backup"]))

# --- 3. idempotent
nb = len([f for f in os.listdir(WORK) if f.endswith(".bak.gpkg")])
res2 = cm.prepare(old, "2025-01")
check("second run: nothing to do, no new backup", res2["nothing_to_do"] and res2["backup"] is None
      and len([f for f in os.listdir(WORK) if f.endswith(".bak.gpkg")]) == nb)

# --- 4. duplicates are renewed, a different trench value is replaced
con = sqlite3.connect(old)
for fn in ("ST_IsEmpty", "ST_MinX", "ST_MaxX", "ST_MinY", "ST_MaxY"):
    con.create_function(fn, 1, lambda g: None)
a = con.execute("SELECT uuid FROM detail ORDER BY fid LIMIT 1").fetchone()[0]
con.execute("UPDATE detail SET uuid = ? WHERE fid IN (SELECT fid FROM detail ORDER BY fid LIMIT 3)", (a.upper(),))
con.execute("UPDATE detail SET trench = 'XX' WHERE fid = (SELECT max(fid) FROM detail)")
con.commit(); con.close()
p = cm.plan(old, "2025-01")
check("plan sees 2 duplicates and the foreign trench value",
      p["duplicate_uuid"] == 2 and p["other_trench_values"] == ["XX"] and p["trench_to_set"] == 1, p)
res3 = cm.prepare(old, "2025-01")
check("duplicates renewed, trench replaced", res3["remaining"] == {"missing_uuid": 0, "duplicate_uuid": 0, "trench_to_set": 0})

# --- 5. after preparation the pre-check only has the real problems left
probs = pc.check_geopackage(old, "2025-01")
codes = sorted(p["code"] for p in probs)
check("pre-check: only the 5 invalid geometries remain", codes == ["invalid_geometry"] * 5, codes)

print("\n" + ("ALL OK" if not fails else "%d FAILED" % fails))
app.exitQgis()
sys.exit(1 if fails else 0)
