#!/usr/bin/env python3
"""Headless test: Download trench from the central PostGIS repository.

    QT_QPA_PLATFORM=offscreen <qgis-python> tests/test_central_download.py path/to/vectors.gpkg /tmp/atu-download

Throw-away PostGIS in Docker (localhost:55433), HOME redirected into the work
dir. Machine A publishes; machine B (a copy that diverged) and C (an empty
GeoPackage) download. Checks the dirty guard, backup, diff-by-uuid writing,
spatial indexes, fingerprints, rollback and the error messages.
"""
import glob, json, os, shutil, sqlite3, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
SRC, WORK = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(WORK, exist_ok=True)
os.environ["HOME"] = WORK
sys.path.insert(0, os.path.join(HERE, ".."))

from qgis.core import QgsApplication, QgsProject, QgsSettings, QgsVectorLayer
app = QgsApplication([], True)
# QGIS settings do not follow HOME on macOS: use a private organisation/application name so
# the test connections never reach the user's real QGIS profile.
QgsApplication.setOrganizationName("ATU-TEST")
QgsApplication.setApplicationName("ATU-TEST-%d" % os.getpid())
app.initQgis()

from archaeotrench_utilities import central, central_apply, central_migrate, central_payload as cp, deploy

IMAGE, NAME, PORT = "postgis/postgis:16-3.4-alpine", "atu-dl-%d" % os.getpid(), 55433
VERSION = "2026-10-10"
fails = 0


def check(label, cond, extra=""):
    global fails
    print(("ok    " if cond else "FAIL  ") + label + ((" — " + str(extra)[:400]) if (extra and not cond) else ""))
    fails += (not cond)


def sh(a, stdin=None):
    return subprocess.run(a, input=stdin, capture_output=True, text=True)


def psql(sql):
    r = sh(["docker", "exec", "-i", NAME, "psql", "-U", "postgres", "-v", "ON_ERROR_STOP=1", "-At", "-q"], sql)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def sql(gp, stmt, args=()):
    con = central_apply.connect(gp)
    con.execute("BEGIN"); con.execute(stmt, args); con.execute("COMMIT"); con.close()


def fp(gp):
    return cp.fingerprint(cp.read_trench(gp, "T1")[0])


def count(gp, t):
    con = sqlite3.connect(gp)
    n = con.execute('SELECT count(*) FROM "%s"' % t).fetchone()[0]
    con.close()
    return n


def fids(gp, t):
    con = sqlite3.connect(gp)
    d = dict(con.execute('SELECT uuid, fid FROM "%s"' % t).fetchall())
    con.close()
    return d


def rtree_ok(gp, t):
    """every feature has an R-tree entry whose bbox equals its geometry's bbox"""
    con = central_apply.connect(gp)
    gcol = con.execute("SELECT column_name FROM gpkg_geometry_columns WHERE table_name=?", (t,)).fetchone()[0]
    n = con.execute('SELECT count(*) FROM "%s" f JOIN "rtree_%s_%s" r ON r.id = f.fid' % (t, t, gcol)).fetchone()[0]
    bad = 0
    for fid, blob, x0, x1, y0, y1 in con.execute(
            'SELECT f.fid, f."%s", r.minx, r.maxx, r.miny, r.maxy FROM "%s" f JOIN "rtree_%s_%s" r ON r.id=f.fid'
            % (gcol, t, t, gcol)):
        b = cp.blob_bbox(blob)
        # the R-tree keeps 32-bit floats rounded outwards: the box must contain the bbox, closely
        if (b is None or x0 > b[0] or x1 < b[1] or y0 > b[2] or y1 < b[3]
                or any(abs(a - c) > 1.0 for a, c in zip(b, (x0, x1, y0, y1)))):
            bad += 1
    total = con.execute('SELECT count(*) FROM "%s"' % t).fetchone()[0]
    con.close()
    return n == total and bad == 0


def download(gp, trench="T1", force=False):
    try:
        return central.download_trench(gp, trench, "atu_test", force=force), None
    except central.CentralError as e:
        return None, e


def publish(gp, trench="T1", force=False):
    try:
        return central.publish_trench(gp, trench, "atu_test", force=force), None
    except central.CentralError as e:
        return None, e


def main():
    r = sh(["docker", "run", "--rm", "-d", "--name", NAME, "-p", "%d:5432" % PORT, "-e", "POSTGRES_PASSWORD=x", IMAGE])
    if r.returncode:
        sys.exit(r.stderr)
    try:
        for _ in range(60):
            if psql("select 1")[0] == 0:
                break
            time.sleep(1)
        time.sleep(2)
        rc, _, err = psql("CREATE EXTENSION IF NOT EXISTS postgis; CREATE SCHEMA IF NOT EXISTS gis;\n" + open(os.path.join(HERE, "..", "archaeotrench_utilities", "sql", "gis_schema.sql")).read())
        check("central schema installed (incl. download_trench)", rc == 0, err)
        psql("INSERT INTO gis.meta VALUES ('schema_version','%s');"
             "INSERT INTO gis.trenches(trench) VALUES ('T1'),('T2');" % VERSION)
        st = QgsSettings()
        for k, v in (("host", "127.0.0.1"), ("port", str(PORT)), ("database", "postgres"), ("username", "postgres"),
                     ("password", "x"), ("saveUsername", "true"), ("savePassword", "true"), ("sslmode", "SslDisable")):
            st.setValue("PostgreSQL/connections/atu_test/" + k, v)

        # --- machine A: prepared, cleaned, published ------------------------
        A = os.path.join(WORK, "A.gpkg")
        shutil.copy(SRC, A)
        central_migrate.prepare(A, "T1")
        # the sample predates the template's attribute columns (Sync from template adds them)
        res, e = download(A)
        check("old GeoPackage without attribute columns → asks for Sync from template",
              e and e.code == "ATU_NOT_PREPARED" and "Sync from template" in str(e), e)
        con = sqlite3.connect(A)
        for t, cols in cp.TABLES.items():
            have = {r[1] for r in con.execute('PRAGMA table_info("%s")' % t)}
            for c in cols:
                if c not in have:
                    con.execute('ALTER TABLE "%s" ADD COLUMN "%s" TEXT' % (t, c))
        con.commit(); con.close()
        deploy.write_project_settings(A, "plan", "T1", "test")
        deploy.write_setting(A, "template_version", VERSION)
        _, e = publish(A)
        bad = {(p["table"], p["fid"]) for p in e.detail["problems"] if p["code"] == "invalid_geometry"}
        for t, fid in bad:
            sql(A, 'DELETE FROM "%s" WHERE fid=?' % t, (fid,))
        res, e = publish(A)
        check("A publishes revision 1", res and res["revision"] == 1, e)
        fpA = fp(A)

        # --- not published trench / errors -----------------------------------
        res, e = download(A, "T2")
        check("trench registered but never published → ATU_NOT_PUBLISHED", e and e.code == "ATU_NOT_PUBLISHED", e)
        res, e = download(A, "T9")
        check("unknown trench → ATU_UNKNOWN_TRENCH", e and e.code == "ATU_UNKNOWN_TRENCH", e)
        raw = os.path.join(WORK, "raw.gpkg")
        shutil.copy(SRC, raw)
        res, e = download(raw)
        check("GeoPackage not prepared → asks for Prepare", e and e.code == "ATU_NOT_PREPARED" and "Prepare" in str(e), e)

        # --- B: a diverged copy, dirty ----------------------------------------
        B = os.path.join(WORK, "B.gpkg")
        shutil.copy(A, B)
        for k in (central.S_BASE_REV, central.S_BASE_FP):
            sql(B, "DELETE FROM aTrench_settings WHERE key=?", (k,))
        sql(B, "UPDATE detail SET material='local edit' WHERE fid IN (SELECT fid FROM detail LIMIT 5)")
        sql(B, "DELETE FROM contexts")
        sql(B, "DELETE FROM limits")
        fpB0 = fp(B)
        n_ctx = count(A, "contexts")
        res, e = download(B)
        check("dirty GeoPackage → ATU_LOCAL_DIRTY, file untouched",
              e and e.code == "ATU_LOCAL_DIRTY" and fp(B) == fpB0 and not glob.glob(os.path.join(WORK, "B_*.bak.gpkg")), e)
        keep = fids(B, "detail")
        res, e = download(B, force=True)
        check("forced download succeeds", res and res["changed"] and res["revision"] == 1, e)
        check("backup of the local state exists",
              res and os.path.exists(res["backup"]) and fp_of(res["backup"]) == fpB0)
        c = res["counts"]
        check("diff counts: 5 detail reverted, contexts and limits re-added, nothing deleted",
              c["detail"]["updated"] == 5 and c["contexts"]["inserted"] == n_ctx
              and c["limits"]["inserted"] == 1 and sum(c[t]["deleted"] for t in c) == 0, c)
        check("B now identical to A (fingerprint)", fp(B) == fpA)
        check("…and the server's recorded fingerprint matches", res["fingerprint_matches"])
        check("untouched rows keep their fid", all(keep[u] == f for u, f in fids(B, "detail").items() if u in keep))
        check("settings written: base revision 1, base fingerprint, trench",
              deploy.read_setting(B, central.S_BASE_REV) == "1"
              and deploy.read_setting(B, central.S_BASE_FP) == fpA
              and deploy.read_setting(B, central.S_TRENCH) == "T1"
              and deploy.read_setting(B, central.S_LAST_DOWNLOAD))
        check("not dirty after download", not central.local_state(B)["dirty"])
        check("spatial indexes consistent after inserts/updates",
              all(rtree_ok(B, t) for t in ("contexts", "detail", "elev_change", "limits")))
        layer = QgsVectorLayer("%s|layername=contexts" % B, "contexts", "ogr")
        check("QGIS opens the result and counts its features",
              layer.isValid() and layer.featureCount() == count(A, "contexts"))
        nb = len(glob.glob(os.path.join(WORK, "B_*.bak.gpkg")))
        res, e = download(B)
        check("downloading again → already up to date, no new backup",
              res and not res["changed"] and len(glob.glob(os.path.join(WORK, "B_*.bak.gpkg"))) == nb, e)

        # --- C: an empty (freshly deployed) GeoPackage ------------------------
        C = os.path.join(WORK, "C.gpkg")
        shutil.copy(A, C)
        for t in cp.TABLE_ORDER:
            sql(C, 'DELETE FROM "%s"' % t)
        for k in (central.S_BASE_REV, central.S_BASE_FP):
            sql(C, "DELETE FROM aTrench_settings WHERE key=?", (k,))
        res, e = download(C)
        check("empty GeoPackage is not 'dirty': downloads everything", res and res["changed"], e)
        check("C identical to A", fp(C) == fpA and fp(C) == res["fingerprint"])
        check("C: all features inserted, spatial indexes complete",
              sum(res["counts"][t]["inserted"] for t in res["counts"]) == sum(count(A, t) for t in cp.TABLE_ORDER)
              and all(rtree_ok(C, t) for t in ("contexts", "detail", "elev_change", "limits", "elevations")))

        # --- B follows A's later changes -------------------------------------
        sql(A, "UPDATE detail SET material='central edit' WHERE fid=(SELECT min(fid) FROM detail)")
        sql(A, "DELETE FROM contexts WHERE fid=(SELECT max(fid) FROM contexts)")
        n_ctx2 = count(A, "contexts")
        res, e = publish(A)
        check("A publishes revision 2", res and res["revision"] == 2, e)
        keep = fids(B, "contexts")
        res, e = download(B)
        check("B (clean) follows: 1 changed, 1 removed", res and res["revision"] == 2
              and res["counts"]["detail"]["updated"] == 1 and res["counts"]["contexts"]["deleted"] == 1, (e, res))
        check("B equals A again", fp(B) == fp(A))
        check("other contexts kept their fid",
              all(keep[u] == f for u, f in fids(B, "contexts").items()))
        check("spatial index after a delete", rtree_ok(B, "contexts") and count(B, "contexts") == n_ctx2)

        # --- schema mismatch --------------------------------------------------
        deploy.write_setting(B, "template_version", "1999-01-01")
        res, e = download(B)
        check("schema mismatch message", e and e.code == "ATU_SCHEMA_MISMATCH" and "1999-01-01" in str(e), e)
        deploy.write_setting(B, "template_version", VERSION)

        # --- rollback: an invalid answer must leave the file as it was ---------
        before = fp(B)
        remote = {t: list(cp.build_payload(cp.read_trench(A, "T1")[0])[t]) for t in cp.TABLE_ORDER}
        remote["contexts"] = remote["contexts"][:3]                 # would delete most features…
        remote["detail"] = remote["detail"] + [dict(remote["detail"][0])]   # …then hit a duplicate uuid
        try:
            central_apply.apply_download(B, "T1", remote, cp.read_trench(B, "T1")[0])
            check("apply with a duplicate uuid raises", False)
        except central_apply.ApplyError:
            check("apply with a duplicate uuid raises", True)
        check("…and the transaction left the GeoPackage unchanged", fp(B) == before)

        # --- dialog smoke test -------------------------------------------------
        QgsProject.instance().addMapLayer(QgsVectorLayer("%s|layername=detail" % B, "detail", "ogr"))
        from archaeotrench_utilities.dialog_central_download import CentralDownloadDialog
        dlg = CentralDownloadDialog(None)
        check("dialog finds the GeoPackage and shows state",
              dlg._gpkg == B and "central revision 2" in dlg._state.text(), dlg._state.text())
        dlg._trench.setText("T1")
        central.set_connection_name("atu_test")
        dlg._bar.refresh()
        dlg._on_download()
        check("dialog download reports up to date", "up to date" in dlg._log.toPlainText(), dlg._log.toPlainText())
        QgsProject.instance().removeAllMapLayers()
    finally:
        sh(["docker", "stop", NAME])
        QgsSettings().remove("PostgreSQL/connections")
    print("\n" + ("ALL OK" if not fails else "%d FAILED" % fails))
    app.exitQgis()
    sys.exit(1 if fails else 0)


def fp_of(path):
    return cp.fingerprint(cp.read_trench(path, "T1")[0])


main()
