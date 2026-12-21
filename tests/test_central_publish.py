#!/usr/bin/env python3
"""Headless test: Publish trench through QGIS' PostgreSQL connection.

    QT_QPA_PLATFORM=offscreen <qgis-python> tests/test_central_publish.py path/to/vectors.gpkg /tmp/atu-central [size ...]

Starts a throw-away PostGIS in Docker (postgis/postgis:16-3.4-alpine on
localhost:55433), redirects HOME into the work dir (the real ~/.archaeotrench
and QGIS settings are never touched), copies the GeoPackage, and drives
central.publish_trench() plus the dialog through the real QGIS provider.
Extra args = payload sizes (features) for the executeSql transport timing.
"""
import copy, json, os, shutil, sqlite3, subprocess, sys, time, uuid

HERE = os.path.dirname(os.path.abspath(__file__))
SRC, WORK = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
SIZES = [int(a) for a in sys.argv[3:]] or [1000, 10000]
os.makedirs(WORK, exist_ok=True)
os.environ["HOME"] = WORK                       # before any qgis / plugin import
sys.path.insert(0, os.path.join(HERE, ".."))

from qgis.core import QgsApplication, QgsProject, QgsProviderRegistry, QgsVectorLayer
app = QgsApplication([], True)
# QGIS settings do not follow HOME on macOS: use a private organisation/application name so
# the test connections never reach the user's real QGIS profile.
QgsApplication.setOrganizationName("ATU-TEST")
QgsApplication.setApplicationName("ATU-TEST-%d" % os.getpid())
app.initQgis()

from archaeotrench_utilities import central, central_payload as cp, deploy

IMAGE, NAME, PORT = "postgis/postgis:16-3.4-alpine", "atu-qgis-%d" % os.getpid(), 55433
fails = 0


def check(label, cond, extra=""):
    global fails
    print(("ok    " if cond else "FAIL  ") + label + ((" — " + str(extra)[:300]) if (extra and not cond) else ""))
    fails += (not cond)


def sh(a, stdin=None):
    return subprocess.run(a, input=stdin, capture_output=True, text=True)


def psql(sql):
    r = sh(["docker", "exec", "-i", NAME, "psql", "-U", "postgres", "-v", "ON_ERROR_STOP=1", "-At", "-q"], sql)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def db(gp):
    """sqlite3 connection with stubs for the R-tree trigger functions."""
    con = sqlite3.connect(gp)
    for fn in ("ST_IsEmpty", "ST_MinX", "ST_MaxX", "ST_MinY", "ST_MaxY"):
        con.create_function(fn, 1, lambda g: None)
    return con


def set_trench(gp, code):
    con = db(gp)
    for t in cp.TABLE_ORDER:
        con.execute('UPDATE "%s" SET trench = ?' % t, (code,))
    con.commit(); con.close()


def publish(gp, trench="T1", force=False):
    try:
        return central.publish_trench(gp, trench, "atu_test", force=force), None
    except central.CentralError as e:
        return None, e


def main():
    r = sh(["docker", "run", "--rm", "-d", "--name", NAME, "-p", "%d:5432" % PORT,
            "-e", "POSTGRES_PASSWORD=x", IMAGE])
    if r.returncode:
        sys.exit(r.stderr)
    try:
        for _ in range(60):
            if psql("select 1")[0] == 0:
                break
            time.sleep(1)
        time.sleep(2)
        rc, _, err = psql("CREATE EXTENSION IF NOT EXISTS postgis; CREATE SCHEMA IF NOT EXISTS gis;\n" + open(os.path.join(HERE, "..", "archaeotrench_utilities", "sql", "gis_schema.sql")).read())
        check("central schema installed", rc == 0, err)
        psql("INSERT INTO gis.meta VALUES ('schema_version','2026-10-10');"
             "INSERT INTO gis.trenches(trench) VALUES ('T1');")

        md = QgsProviderRegistry.instance().providerMetadata("postgres")
        # A saved connection exactly as the Data Source Manager stores it.
        from qgis.core import QgsSettings
        def save_conn(name, port, host="127.0.0.1"):
            st = QgsSettings()
            base = "PostgreSQL/connections/%s/" % name
            for k, v in (("host", host), ("port", str(port)), ("database", "postgres"),
                         ("username", "postgres"), ("password", "x"), ("saveUsername", "true"),
                         ("savePassword", "true"), ("sslmode", "SslDisable")):
                st.setValue(base + k, v)
        save_conn("atu_test", PORT)
        psql("CREATE DATABASE empty_db")
        st = QgsSettings()   # saved up front: QGIS lists connections once it has read them
        for k, v in (("host", "127.0.0.1"), ("port", str(PORT)), ("database", "empty_db"), ("username", "postgres"),
                     ("password", "x"), ("saveUsername", "true"), ("savePassword", "true"), ("sslmode", "SslDisable")):
            st.setValue("PostgreSQL/connections/atu_empty/" + k, v)
        check("saved QGIS connection listed", "atu_test" in central.list_connections())
        check("central schema version read through the provider",
              central.central_schema_version("atu_test") == "2026-10-10")

        # --- GeoPackage copy with uuids and settings ----------------------
        gp = os.path.join(WORK, "vectors.gpkg")
        shutil.copy(SRC, gp)
        from archaeotrench_utilities import central_migrate
        central_migrate.prepare(gp, "T1")
        deploy.write_project_settings(gp, "plan", "T1", "test")
        deploy.write_setting(gp, "template_version", "2026-10-10")

        # 1. invalid geometries block, nothing sent
        res, err = publish(gp)
        codes = sorted(p["code"] for p in err.detail["problems"]) if err else []
        check("pre-check blocks the 5 invalid geometries",
              err and err.code == "ATU_PRECHECK" and codes == ["invalid_geometry"] * 5, codes)
        check("…nothing reached the server", psql("select count(*) from gis.detail")[1] == "0")
        check("…and the GeoPackage was not marked as published",
              deploy.read_setting(gp, central.S_BASE_REV) is None)

        # 2. fix (delete the 5 bad features) and publish
        bad = {(p["table"], p["fid"]) for p in err.detail["problems"] if p["code"] == "invalid_geometry"}
        con = db(gp)
        for t, fid in bad:
            con.execute('DELETE FROM "%s" WHERE fid=?' % t, (fid,))
        con.commit(); con.close()
        res, err = publish(gp)
        check("clean trench publishes → revision 1", res and res["revision"] == 1, err)
        check("summary text", res and "449 added" in central.summarize_counts(res), res and central.summarize_counts(res))
        check("settings written back",
              deploy.read_setting(gp, central.S_BASE_REV) == "1"
              and deploy.read_setting(gp, central.S_BASE_FP) == res["fingerprint"]
              and deploy.read_setting(gp, central.S_TRENCH) == "T1"
              and deploy.read_setting(gp, central.S_LAST_PUBLISH))
        st = central.local_state(gp)
        check("not dirty right after publishing", not st["dirty"], st)

        res, err = publish(gp)
        check("publishing again → nothing to publish, still revision 1",
              res and not res["changed"] and res["revision"] == 1, err)

        # 3. local edit → dirty → publish
        con = db(gp)
        con.execute("UPDATE detail SET material='edited' WHERE fid=(SELECT min(fid) FROM detail)")
        con.commit(); con.close()
        check("local edit makes it dirty", central.local_state(gp)["dirty"])
        res, err = publish(gp)
        check("edit published → revision 2, 1 changed", res and res["revision"] == 2
              and "1 changed" in central.summarize_counts(res), err)

        # 4. conflict, with a readable message
        deploy.write_setting(gp, central.S_BASE_REV, "1")
        res, err = publish(gp)
        check("stale base → conflict", err and err.code == "ATU_REVISION_CONFLICT", err)
        check("conflict message names who and when", err and "postgres" in str(err) and "revision 2" in str(err), err)
        deploy.write_setting(gp, central.S_BASE_REV, "2")
        con = db(gp)
        con.execute("UPDATE detail SET material='again' WHERE fid=(SELECT min(fid) FROM detail)")
        con.commit(); con.close()
        deploy.write_setting(gp, central.S_BASE_REV, "1")
        res, err = publish(gp, force=True)
        check("forced publish goes through → revision 3", res and res["revision"] == 3, err)

        # 5. schema mismatch / unknown trench
        deploy.write_setting(gp, "template_version", "1999-01-01")
        res, err = publish(gp)
        check("schema mismatch message", err and err.code == "ATU_SCHEMA_MISMATCH" and "1999-01-01" in str(err), err)
        deploy.write_setting(gp, "template_version", "2026-10-10")
        set_trench(gp, "T9")
        res, err = publish(gp, trench="T9")
        check("unknown trench message", err and err.code == "ATU_UNKNOWN_TRENCH", err)

        # 6. connection that cannot be opened → readable error, no crash
        try:
            central.execute_sql("no_such_connection", "select 1")
            check("missing connection raises CentralError", False)
        except central.CentralError as e:
            check("missing connection raises CentralError", True)
        save_conn("atu_dead", 1)
        try:
            central.execute_sql("atu_dead", "select 1")
            check("dead server raises CentralError", False)
        except central.CentralError as e:
            check("dead server raises CentralError", True)
            check("…and its message does not contain the password", "password='x'" not in str(e) and "***" in str(e), str(e))

        # 7. dialog smoke test
        central.set_connection_name("atu_test")
        set_trench(gp, "T1")
        layer = QgsVectorLayer("%s|layername=detail" % gp, "detail", "ogr")
        QgsProject.instance().addMapLayer(layer)
        from archaeotrench_utilities.dialog_central_publish import CentralPublishDialog
        dlg = CentralPublishDialog(None)
        check("dialog finds the GeoPackage and the connection",
              dlg._gpkg == gp and dlg._bar.connection() == "atu_test", (dlg._gpkg, gp, dlg._bar.connection()))
        check("dialog shows state", "central revision 3" in dlg._state.text(), dlg._state.text())
        dlg._trench.setText("T1"); dlg._on_check()
        check("dialog check reports ready", "ready to publish" in dlg._log.toPlainText(), dlg._log.toPlainText())
        QgsProject.instance().removeAllMapLayers()

        # 7b. the connection is chosen once, in Settings
        central.set_connection_name("")
        try:
            central.require_connection()
            check("no connection chosen → ATU_NO_CONNECTION", False)
        except central.CentralError as e:
            check("no connection chosen → ATU_NO_CONNECTION", e.code == "ATU_NO_CONNECTION" and "Settings" in str(e), e)
        dlg = CentralPublishDialog(None)
        check("…the dialogs are disabled and say so",
              not dlg._btn_publish.isEnabled() and "Settings" in dlg._bar._label.text(), dlg._bar._label.text())
        from archaeotrench_utilities.dialog_settings import SettingsDialog
        QgsProject.instance().addMapLayer(QgsVectorLayer("%s|layername=detail" % gp, "detail", "ogr"))
        sd = SettingsDialog(None)
        items = [sd._conn_combo.itemText(i) for i in range(sd._conn_combo.count())]
        check("Settings lists the saved connections", "atu_test" in items and "(none)" in items, items)
        sd._conn_combo.setCurrentText("atu_test"); sd._on_connection_chosen()
        check("choosing one saves it", central.get_connection_name() == "atu_test")
        sd._on_test_connection()
        info = sd._conn_info.text()
        check("Test reports server, role, versions and the trench",
              "Connected" in info and "127.0.0.1:%d/postgres" % PORT in info and "postgres" in info
              and "2026-10-10" in info and "registered" in info, info)
        check("…and no password appears", "password" not in info.lower() and ">x<" not in info)
        dlg = CentralPublishDialog(None)
        check("dialogs now show the chosen server read only",
              dlg._btn_publish.isEnabled() and "atu_test" in dlg._bar._label.text(), dlg._bar._label.text())
        QgsProject.instance().removeAllMapLayers()

        # 7b2. a server without the central schema: a clear message, the connection itself is fine
        info = central.test_connection("atu_empty")
        check("test on a server without the schema: connected, schema not installed",
              info["user"] == "postgres" and info["schema_installed"] is False, info)
        try:
            central.trench_status("T1", "atu_empty")
            check("publish/status on it → ATU_NO_SCHEMA", False)
        except central.CentralError as e:
            check("publish/status on it → ATU_NO_SCHEMA with install hint",
                  e.code == "ATU_NO_SCHEMA" and "Set up repository" in str(e) and "relation" not in str(e), e)
        sd = SettingsDialog(None)
        sd._fill_connections(); sd._conn_combo.setCurrentText("atu_empty")
        sd._on_test_connection()
        check("Settings explains it instead of 'Not connected'",
              "not installed" in sd._conn_info.text() and "Not connected" not in sd._conn_info.text(), sd._conn_info.text())
        central.set_connection_name("atu_test")

        # 7c. a different server than the one used before is not accepted silently
        check("server identity stored after publishing",
              deploy.read_setting(gp, central.S_SERVER) == "127.0.0.1:%d/postgres" % PORT,
              deploy.read_setting(gp, central.S_SERVER))
        save_conn("atu_alias", PORT, host="localhost")
        try:
            central.publish_trench(gp, "T1", "atu_alias")
            check("other server → ATU_OTHER_SERVER", False)
        except central.CentralError as e:
            check("other server → ATU_OTHER_SERVER naming both", e.code == "ATU_OTHER_SERVER"
                  and "127.0.0.1" in str(e) and "localhost" in str(e), e)
        check("…and the stored identity is unchanged",
              deploy.read_setting(gp, central.S_SERVER) == "127.0.0.1:%d/postgres" % PORT)
        try:
            central.download_trench(gp, "T1", "atu_alias")
            check("download from another server → ATU_OTHER_SERVER", False)
        except central.CentralError as e:
            check("download from another server → ATU_OTHER_SERVER", e.code == "ATU_OTHER_SERVER", e)
        res = central.publish_trench(gp, "T1", "atu_alias", accept_new_server=True)
        check("accepted → goes through and the identity follows",
              res["revision"] >= 3 and deploy.read_setting(gp, central.S_SERVER) == "localhost:%d/postgres" % PORT)
        central.publish_trench(gp, "T1", "atu_test", accept_new_server=True)

        # 8. transport: does executeSql carry big payloads?
        print("\nexecuteSql transport (detail polygons replicated, trench T1):")
        print("%8s %10s %10s" % ("features", "payload MB", "seconds"))
        tables, _ = cp.read_trench(gp, "T1")
        rev = int(deploy.read_setting(gp, central.S_BASE_REV) or 0)
        res = json.loads(central.execute_sql("atu_test", "select (gis.publish_trench('T1',0,'x','2026-10-10',"
              "'{\"contexts\":[],\"detail\":[],\"elev_change\":[],\"elevations\":[],\"limits\":[]}'::jsonb,true))::text")[0][0])
        rev = res["revision"]                      # empties T1, gives the current revision
        for N in SIZES:
            big = copy.deepcopy(tables)
            big["detail"] = []
            for i in range(N):
                r = dict(tables["detail"][i % len(tables["detail"])])
                r["uuid"] = str(uuid.uuid4())
                big["detail"].append(r)
            sql = central.build_call("T1", rev, "x", "2026-10-10", cp.build_payload(big), True)
            t0 = time.time()
            try:
                out = json.loads(central.execute_sql("atu_test", sql)[0][0])
                rev = out["revision"]
                print("%8d %10.2f %10.2f" % (N, len(sql) / 1048576, time.time() - t0))
            except central.CentralError as e:
                print("%8d %10.2f   ERROR %s" % (N, len(sql) / 1048576, str(e)[:200]))
                break
    finally:
        sh(["docker", "stop", NAME])
        QgsSettings().remove("PostgreSQL/connections")
    print("\n" + ("ALL OK" if not fails else "%d FAILED" % fails))
    app.exitQgis()
    sys.exit(1 if fails else 0)


main()
