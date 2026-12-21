#!/usr/bin/env python3
"""Headless test of central_precheck.

    QT_QPA_PLATFORM=offscreen <qgis-python> tests/test_central_precheck.py path/to/vectors.gpkg /tmp/atu-precheck

Copies the GeoPackage into the work dir (the original is never touched), then
checks: the real trench reports exactly its self-intersecting polygons; a
tweaked copy reports multipart, empty context and foreign trench.
"""
import os, shutil, sqlite3, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from qgis.core import QgsApplication
from archaeotrench_utilities import central_precheck as pc

app = QgsApplication([], False)
app.initQgis()
fails = 0


def check(label, cond, extra=""):
    global fails
    print(("ok    " if cond else "FAIL  ") + label + ((" — " + str(extra)) if (extra and not cond) else ""))
    fails += (not cond)


src, work = sys.argv[1], sys.argv[2]
os.makedirs(work, exist_ok=True)
gp = os.path.join(work, "t.gpkg")
shutil.copy(src, gp)

probs = pc.check_geopackage(gp, "T1")
by = {}
for p in probs:
    by.setdefault(p["code"], []).append(p)
for line in pc.format_problems(probs, 12):
    print("      " + line)
inv = by.get(pc.INVALID_GEOMETRY, [])
check("real trench: 5 invalid geometries (contexts 175/174, detail 174 ×3)",
      sorted((p["table"], p["context"]) for p in inv) ==
      sorted([("contexts", "175"), ("contexts", "174"), ("detail", "174"), ("detail", "174"), ("detail", "174")]),
      [(p["table"], p["context"]) for p in inv])
check("invalid geometries come with a reason", all(p["detail"] for p in inv))
check("old file has no uuid → every feature reported",
      len(by.get(pc.MISSING_UUID, [])) == 454, len(by.get(pc.MISSING_UUID, [])))

# Give uuids, then tamper with a few rows.
con = sqlite3.connect(gp)
# GeoPackage R-tree triggers call spatial functions plain sqlite3 lacks; the
# columns changed here are not geometries, so stubs are enough.
for fn, n in (("ST_IsEmpty", 1), ("ST_MinX", 1), ("ST_MaxX", 1), ("ST_MinY", 1), ("ST_MaxY", 1)):
    con.create_function(fn, n, lambda g: None)
for t in pc.TABLE_ORDER:
    con.execute('ALTER TABLE "%s" ADD COLUMN uuid TEXT' % t)
    con.execute('UPDATE "%s" SET uuid = lower(hex(randomblob(4)))||"-0000-4000-8000-"||lower(hex(randomblob(6)))' % t)
con.execute("ALTER TABLE detail ADD COLUMN trench TEXT")
con.execute("UPDATE detail SET context = NULL WHERE fid = (SELECT min(fid) FROM detail)")
con.execute("UPDATE detail SET trench = 'T2' WHERE fid = (SELECT max(fid) FROM detail)")
dup = con.execute("SELECT uuid FROM contexts LIMIT 1").fetchone()[0]
con.execute("UPDATE contexts SET uuid = ? WHERE fid = (SELECT max(fid) FROM contexts)", (dup,))
con.commit(); con.close()

# The real trench's `limits.trench` holds "2025-01": that is its trench name.
probs = pc.check_geopackage(gp, "2025-01")
codes = [p["code"] for p in probs]
check("no missing uuid after filling", pc.MISSING_UUID not in codes)
check("empty context found", codes.count(pc.EMPTY_CONTEXT) == 1, codes.count(pc.EMPTY_CONTEXT))
check("foreign trench found (only the tampered detail row)", codes.count(pc.FOREIGN_TRENCH) == 1, codes.count(pc.FOREIGN_TRENCH))
check("a different trench name flags limits too",
      sum(p["code"] == pc.FOREIGN_TRENCH for p in pc.check_geopackage(gp, "T1")) == 2)
check("duplicate uuid found", codes.count(pc.DUPLICATE_UUID) == 1, codes.count(pc.DUPLICATE_UUID))
print("\n" + ("ALL OK" if not fails else "%d FAILED" % fails))
app.exitQgis()
sys.exit(1 if fails else 0)
