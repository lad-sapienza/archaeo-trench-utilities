#!/usr/bin/env python3
"""Headless test: site, context-numbering pattern and soft lock.

    QT_QPA_PLATFORM=offscreen <qgis-python> tests/test_central_lock.py path/to/vectors.gpkg /tmp/atu-lock

Throw-away PostGIS in Docker (localhost:55433) with two roles, alice and bob,
each with its own saved QGIS connection. HOME is redirected into the work dir.
"""
import json, os, shutil, sqlite3, subprocess, sys, time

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

IMAGE, NAME, PORT = "postgis/postgis:16-3.4-alpine", "atu-lock-%d" % os.getpid(), 55433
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


def err_of(fn, *a, **k):
    try:
        return fn(*a, **k), None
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
        rc, _, e = psql("CREATE EXTENSION IF NOT EXISTS postgis; CREATE SCHEMA IF NOT EXISTS gis;\n" + open(os.path.join(HERE, "..", "archaeotrench_utilities", "sql", "gis_schema.sql")).read())
        check("central schema installed", rc == 0, e)
        rc, _, e = psql(
            "INSERT INTO gis.meta VALUES ('schema_version','%s'),('template_commit','abc1234');"
            "INSERT INTO gis.trenches(trench, site) VALUES ('T1','caj');"
            "INSERT INTO gis.trenches(trench, site, ctx_pattern) VALUES ('T3','basilica','BAS-[0-9]+');"
            "CREATE ROLE alice LOGIN PASSWORD 'x'; CREATE ROLE bob LOGIN PASSWORD 'x';"
            "GRANT USAGE ON SCHEMA gis TO alice, bob;"
            "GRANT ALL ON ALL TABLES IN SCHEMA gis TO alice, bob;"
            "GRANT ALL ON ALL SEQUENCES IN SCHEMA gis TO alice, bob;" % VERSION)
        check("fixtures: site, pattern, two roles", rc == 0, e)
        st = QgsSettings()
        for name, user in (("atu_alice", "alice"), ("atu_bob", "bob")):
            for k, v in (("host", "127.0.0.1"), ("port", str(PORT)), ("database", "postgres"), ("username", user),
                         ("password", "x"), ("saveUsername", "true"), ("savePassword", "true"), ("sslmode", "SslDisable")):
                st.setValue("PostgreSQL/connections/%s/%s" % (name, k), v)

        # --- status ---------------------------------------------------------
        s, e = err_of(central.trench_status, "T1", "atu_alice")
        check("status: site, no lock, nothing published",
              s and s["site"] == "caj" and s["lock"] is None and s["revision"] == 0 and s["current_user"] == "alice", e)
        s, e = err_of(central.trench_status, "T3", "atu_alice")
        check("status: numbering pattern of the trench", s and s["ctx_pattern"] == "BAS-[0-9]+", e)
        s, e = err_of(central.trench_status, "T9", "atu_alice")
        check("status of an unknown trench → ATU_UNKNOWN_TRENCH", e and e.code == "ATU_UNKNOWN_TRENCH", e)
        check("central_meta carries the template commit", central.central_meta("atu_alice").get("template_commit") == "abc1234")

        # --- soft lock --------------------------------------------------------
        res, e = err_of(central.take_trench, "T1", "atu_alice", note="surveying")
        check("alice takes T1", res and res["taken"] and res["previous_holder"] is None, e)
        s, _ = err_of(central.trench_status, "T1", "atu_bob")
        check("bob sees alice's lock, not his own",
              s["lock"]["held_by"] == "alice" and s["lock"]["mine"] is False and s["lock"]["note"] == "surveying", s)
        check("lock text names holder and note", "alice" in central.lock_text(s["lock"]) and "surveying" in central.lock_text(s["lock"]))
        res, e = err_of(central.take_trench, "T1", "atu_bob")
        check("bob taking it → ATU_LOCKED naming alice", e and e.code == "ATU_LOCKED" and "alice" in str(e), e)
        res, e = err_of(central.release_trench, "T1", "atu_bob")
        check("bob releasing alice's lock → ATU_LOCKED", e and e.code == "ATU_LOCKED", e)
        res, e = err_of(central.take_trench, "T1", "atu_alice", note="still here")
        check("alice taking again just refreshes the note",
              res and res["taken"] and central.trench_status("T1", "atu_alice")["lock"]["note"] == "still here", e)
        res, e = err_of(central.take_trench, "T1", "atu_bob", force=True)
        check("bob takes over with force, told who held it", res and res["previous_holder"] == "alice", e)
        res, e = err_of(central.release_trench, "T1", "atu_alice", force=True)
        check("alice releases bob's lock with force", res and res["released"], e)
        res, e = err_of(central.release_trench, "T1", "atu_alice")
        check("releasing a free trench is harmless", res and res["released"] is False, e)

        # --- the lock never blocks ---------------------------------------------
        A = os.path.join(WORK, "A.gpkg")
        shutil.copy(SRC, A)
        central_migrate.prepare(A, "T1")
        deploy.write_project_settings(A, "plan", "T1", "test")
        deploy.write_setting(A, "template_version", VERSION)
        con = sqlite3.connect(A)
        for t, cols in cp.TABLES.items():
            have = {r[1] for r in con.execute('PRAGMA table_info("%s")' % t)}
            for c in cols:
                if c not in have:
                    con.execute('ALTER TABLE "%s" ADD COLUMN "%s" TEXT' % (t, c))
        con.commit(); con.close()
        _, e = err_of(central.publish_trench, A, "T1", "atu_bob")
        for p in e.detail["problems"]:
            if p["code"] == "invalid_geometry":
                sql(A, 'DELETE FROM "%s" WHERE fid=?' % p["table"], (p["fid"],))
        central.take_trench("T1", "atu_alice", note="field work")
        res, e = err_of(central.publish_trench, A, "T1", "atu_bob")
        check("bob publishes although alice holds the lock", res and res["revision"] == 1, e)
        check("…and the answer carries alice's lock", res and res["lock"] and res["lock"]["held_by"] == "alice", res)
        check("…shown in the summary", res and "held by alice" in central.summarize_counts(res), res and central.summarize_counts(res))
        res, e = err_of(central.download_trench, A, "T1", "atu_bob")
        check("bob downloads although alice holds the lock", res is not None, e)
        res, e = err_of(central.publish_trench, A, "T1", "atu_alice")
        check("the lock holder's own publish carries no warning", res and not res["lock"], res)

        # --- context numbering pattern -------------------------------------------
        D = os.path.join(WORK, "D.gpkg")
        shutil.copy(A, D)
        import uuid as _u
        con = central_apply.connect(D)
        con.create_function("newuuid", 0, lambda: str(_u.uuid4()))
        con.execute("BEGIN")
        for t in cp.TABLE_ORDER:                    # a different trench: its own features
            con.execute('UPDATE "%s" SET trench=?, uuid=newuuid()' % t, ("T3",))
        con.execute("COMMIT"); con.close()
        deploy.write_setting(D, central.S_TRENCH, "T3")
        for k in (central.S_BASE_REV, central.S_BASE_FP):
            sql(D, "DELETE FROM aTrench_settings WHERE key=?", (k,))
        res, e = err_of(central.publish_trench, D, "T3", "atu_alice")
        codes = {p["code"] for p in e.detail["problems"]} if e else set()
        check("local pre-check flags contexts that do not follow BAS-…",
              e and e.code == "ATU_PRECHECK" and "context_pattern" in codes, codes)
        check("…nothing reached the server", psql("select count(*) from gis.detail where trench='T3'")[1] == "0")

        tables, _ = cp.read_trench(D, "T3")
        res, e = err_of(lambda: json.loads(central.execute_sql("atu_alice", central.build_call(
            "T3", 0, "x", VERSION, cp.build_payload(tables)))[0][0]))
        check("server refuses the same payload: ATU_CONTEXT_PATTERN with a readable message",
              e and e.code == "ATU_CONTEXT_PATTERN" and "BAS-[0-9]+" in str(e), e)
        check("…and wrote nothing", psql("select count(*) from gis.detail where trench='T3'")[1] == "0")

        for t in ("contexts", "detail", "elev_change", "elevations"):
            sql(D, 'UPDATE "%s" SET context = \'BAS-\' || context' % t)
        res, e = err_of(central.publish_trench, D, "T3", "atu_alice")
        check("with BAS- numbers the trench publishes", res and res["revision"] == 1, e)
        rc, out, _ = psql("select count(*) from gis.contexts where trench='T3' and context !~ '^BAS-[0-9]+$'")
        check("central contexts all follow the pattern", out == "0", out)

        # --- dialog smoke test -----------------------------------------------------
        QgsProject.instance().addMapLayer(QgsVectorLayer("%s|layername=detail" % A, "detail", "ogr"))
        from archaeotrench_utilities.dialog_central_status import CentralStatusDialog
        dlg = CentralStatusDialog(None)
        dlg._trench.setText("T1"); central.set_connection_name("atu_bob"); dlg._bar.refresh(); dlg._refresh()
        text = dlg._text.toPlainText()
        check("status dialog shows site, revision and lock",
              "site caj" in text and "Central revision 1" in text and "alice" in text and "Lock:" in text, text)
        QgsProject.instance().removeAllMapLayers()
    finally:
        sh(["docker", "stop", NAME])
        QgsSettings().remove("PostgreSQL/connections")
    print("\n" + ("ALL OK" if not fails else "%d FAILED" % fails))
    app.exitQgis()
    sys.exit(1 if fails else 0)


main()
