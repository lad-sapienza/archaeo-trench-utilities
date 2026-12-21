#!/usr/bin/env python3
"""Headless test: a context number belongs to one trench (database-side register).

    QT_QPA_PLATFORM=offscreen <qgis-python> tests/test_central_context_unique.py path/to/vectors.gpkg /tmp/atu-unique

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

from archaeotrench_utilities import central, central_apply, central_migrate, central_payload as cp, central_precheck, deploy

IMAGE, NAME, PORT = "postgis/postgis:16-3.4-alpine", "atu-uniq-%d" % os.getpid(), 55433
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
        script = open(os.path.join(HERE, "..", "archaeotrench_utilities", "sql", "gis_schema.sql")).read()
        rc, _, e = psql("CREATE EXTENSION IF NOT EXISTS postgis; CREATE SCHEMA IF NOT EXISTS gis;\n" + script)
        check("central schema installed", rc == 0, e)
        rc, _, e = psql(
            "INSERT INTO gis.meta VALUES ('schema_version','%s') ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value;"
            "INSERT INTO gis.trenches(trench, site) VALUES ('T1','caj'),('T2','caj'),('T3','basilica');"
            "CREATE ROLE alice LOGIN PASSWORD 'x'; CREATE ROLE bob LOGIN PASSWORD 'x';"
            "GRANT USAGE ON SCHEMA gis TO alice, bob;"
            "GRANT ALL ON ALL TABLES IN SCHEMA gis TO alice, bob;"
            "GRANT ALL ON ALL SEQUENCES IN SCHEMA gis TO alice, bob;" % VERSION)
        check("fixtures: three trenches, two roles", rc == 0, e)
        st = QgsSettings()
        for name, user in (("atu_alice", "alice"), ("atu_bob", "bob")):
            for k, v in (("host", "127.0.0.1"), ("port", str(PORT)), ("database", "postgres"), ("username", user),
                         ("password", "x"), ("saveUsername", "true"), ("savePassword", "true"), ("sslmode", "SslDisable")):
                st.setValue("PostgreSQL/connections/%s/%s" % (name, k), v)
        central.list_connections()

        ins = lambda tr, ctx, u: ("INSERT INTO gis.detail (uuid, trench, context, geom) VALUES ('%s','%s','%s',"
                                  "ST_GeomFromText('POLYGON((0 0,1 0,1 1,0 0))',6870))" % (u, tr, ctx))
        U = lambda n: "00000000-0000-0000-0000-%012d" % n

        # --- the rule lives in the database ------------------------------------------------
        rc, _, e = psql(ins("T1", "100", U(1)) + ";" + ins("T1", "100", U(2)))
        check("the same number twice inside ONE trench is fine", rc == 0, e)
        check("…and is registered once for its trench",
              psql("select trench from gis.context_owner where context='100'")[1] == "T1")
        rc, _, e = psql(ins("T2", "100", U(3)))
        check("plain SQL: the same number in another trench is refused by the database",
              rc != 0 and "ATU_CONTEXT_OTHER_TRENCH" in e, e)
        check("…nothing was written", psql("select count(*) from gis.detail where trench='T2'")[1] == "0")
        rc, _, e = psql(ins("T2", "101", U(4)) + "; UPDATE gis.detail SET context='100' WHERE uuid='%s'" % U(4))
        check("changing a context to one owned by another trench is refused too",
              rc != 0 and "ATU_CONTEXT_OTHER_TRENCH" in e, e)
        rc, _, e = psql("INSERT INTO gis.contexts (uuid, trench, context, geom) VALUES ('%s','T2','100',"
                        "ST_GeomFromText('POLYGON((0 0,1 0,1 1,0 0))',6870))" % U(5))
        check("…also through the other tables", rc != 0 and "ATU_CONTEXT_OTHER_TRENCH" in e, e)

        # --- concurrency: the primary key serialises two transactions claiming the same number ------------
        import threading
        out = {}

        def tx(label, trench, uid, delay):
            r = sh(["docker", "exec", "-i", NAME, "psql", "-U", "postgres", "-v", "ON_ERROR_STOP=1", "-At", "-q"],
                   "BEGIN;" + ins(trench, "777", uid) + ";SELECT pg_sleep(%s);COMMIT;" % delay)
            out[label] = r
        t1 = threading.Thread(target=tx, args=("a", "T1", U(10), 2))
        t2 = threading.Thread(target=tx, args=("b", "T2", U(11), 0))
        t1.start(); time.sleep(0.7); t2.start(); t1.join(); t2.join()
        check("two simultaneous claims: exactly one wins",
              (out["a"].returncode == 0) != (out["b"].returncode == 0), (out["a"].stderr, out["b"].stderr))
        check("…the loser got ATU_CONTEXT_OTHER_TRENCH",
              "ATU_CONTEXT_OTHER_TRENCH" in (out["a"].stderr + out["b"].stderr))
        check("…and the number has a single owner",
              psql("select count(distinct trench) from gis.detail where context='777'")[1] == "1")
        psql("DELETE FROM gis.detail WHERE context='777'; DELETE FROM gis.context_owner WHERE context='777'")

        # --- backfill on an old installation ---------------------------------------------------------
        psql("DROP TRIGGER atu_context_owner ON gis.detail;" + ins("T3", "200", U(20)) + ";" + ins("T3", "200", U(21)))
        psql("DELETE FROM gis.context_owner WHERE context='200'")
        rc, _, e = psql(script)
        check("re-running the script registers numbers already present (and recreates the trigger)",
              rc == 0 and psql("select trench from gis.context_owner where context='200'")[1] == "T3"
              and psql("select count(*) from pg_trigger where tgname='atu_context_owner'")[1] == "4", e)
        psql("DELETE FROM gis.detail WHERE context='200'; DELETE FROM gis.context_owner WHERE context='200'")

        # --- through the plugin ----------------------------------------------------------------------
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
        _, e = err_of(central.publish_trench, A, "T1", "atu_alice")
        for p in e.detail["problems"]:
            if p["code"] in ("invalid_geometry", "empty_geometry", "empty_context"):
                sql(A, 'DELETE FROM "%s" WHERE fid=?' % p["table"], (p["fid"],))
        psql("DELETE FROM gis.detail; DELETE FROM gis.context_owner")
        res, e = err_of(central.publish_trench, A, "T1", "atu_alice")
        check("T1 publishes", res and res["revision"] == 1, e)
        mine = central.execute_sql("atu_alice", "SELECT count(*) FROM gis.context_owner WHERE trench='T1'")
        check("…and registers its context numbers", int(mine[0][0]) > 0, mine)

        B = os.path.join(WORK, "B.gpkg")
        shutil.copy(A, B)                                   # same numbers, claimed by trench T2
        import uuid as _u
        con = central_apply.connect(B)
        con.create_function("newuuid", 0, lambda: str(_u.uuid4()))
        con.execute("BEGIN")
        for t in cp.TABLE_ORDER:
            con.execute('UPDATE "%s" SET trench=?, uuid=newuuid()' % t, ("T2",))
        con.execute("COMMIT"); con.close()
        deploy.write_setting(B, central.S_TRENCH, "T2")
        for k in (central.S_BASE_REV, central.S_BASE_FP):
            sql(B, "DELETE FROM aTrench_settings WHERE key=?", (k,))
        ctxs = central_precheck.local_contexts(B)
        conf = central.context_conflicts("T2", ctxs, "atu_bob")
        check("context_conflicts names the other trench", conf and set(conf.values()) == {"T1"}, conf)
        check("…none for the owner itself", central.context_conflicts("T1", ctxs, "atu_bob") == {})
        res, e = err_of(central.publish_trench, B, "T2", "atu_bob")
        codes = {p["code"] for p in e.detail["problems"]} if e else set()
        check("pre-check refuses T2 before sending: numbers already used by T1",
              e and e.code == "ATU_PRECHECK" and "context_other_trench" in codes, (e, codes))
        check("…the message says which trench",
              "belongs to trench T1" in "\n".join(central_precheck.format_problems(e.detail["problems"], 3)))
        # bypass the pre-check: the database still refuses
        tables, _ = cp.read_trench(B, "T2")
        res, e = err_of(lambda: central.execute_sql("atu_bob", central.build_call(
            "T2", 0, "x", VERSION, cp.build_payload(tables))))
        check("sending the payload anyway: the server refuses with a readable message",
              e and e.code == "ATU_CONTEXT_OTHER_TRENCH" and "T1" in str(e), e)
        check("…and wrote nothing", psql("select count(*) from gis.detail where trench='T2'")[1] == "0")

        # --- freeing a number: T1 drops its contexts, then T2 can take them ---------------------------------
        for t in cp.TABLE_ORDER:
            sql(A, 'DELETE FROM "%s"' % t)
        res, e = err_of(central.publish_trench, A, "T1", "atu_alice")
        check("T1 publishes an empty trench", res and res["changed"], e)
        check("…its numbers are released", psql("select count(*) from gis.context_owner where trench='T1'")[1] == "0")
        res, e = err_of(central.publish_trench, B, "T2", "atu_bob")
        check("now T2 can use the numbers", res and res["revision"] == 1, e)
        check("…they belong to T2", psql("select count(distinct trench) from gis.context_owner")[1] == "1"
              and psql("select trench from gis.context_owner limit 1")[1] == "T2")

        # --- a server installed before this rule: the check is skipped, nothing breaks -------------------------
        psql("DROP FUNCTION gis.context_conflicts(text, jsonb)")
        check("old server without context_conflicts: no conflicts reported",
              central.context_conflicts("T1", {"1"}, "atu_alice") == {})
    finally:
        sh(["docker", "stop", NAME])
        QgsSettings().remove("PostgreSQL/connections")
    print("\n" + ("ALL OK" if not fails else "%d FAILED" % fails))
    app.exitQgis()
    sys.exit(1 if fails else 0)


main()
