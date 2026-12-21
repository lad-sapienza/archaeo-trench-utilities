#!/usr/bin/env python3
"""Headless test: install / update the central schema and register trenches from the plugin.

    QT_QPA_PLATFORM=offscreen <qgis-python> tests/test_central_install.py /tmp/atu-install

Throw-away PostGIS in Docker (localhost:55433), set up like bdus-ops does: PostGIS in the
database, a pre-existing "BraDypUS-like" table that must stay untouched, the schema `gis` provided
by the administrator. The plugin must NOT create schemas or extensions: it refuses when PostGIS or
the schema is missing or the role cannot create objects there. Needs no GeoPackage.
"""
import os, shutil, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.abspath(sys.argv[1])
shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(WORK, exist_ok=True)
os.environ["HOME"] = WORK
sys.path.insert(0, os.path.join(HERE, ".."))

from qgis.core import QgsApplication, QgsSettings
app = QgsApplication([], True)
QgsApplication.setOrganizationName("ATU-TEST")
QgsApplication.setApplicationName("ATU-TEST-%d" % os.getpid())
app.initQgis()

from archaeotrench_utilities import central, central_admin

IMAGE, NAME, PORT = "postgis/postgis:16-3.4-alpine", "atu-inst-%d" % os.getpid(), 55433
fails = 0


def check(label, cond, extra=""):
    global fails
    print(("ok    " if cond else "FAIL  ") + label + ((" — " + str(extra)[:400]) if (extra and not cond) else ""))
    fails += (not cond)


def sh(a, stdin=None):
    return subprocess.run(a, input=stdin, capture_output=True, text=True)


def psql(sql, db="postgres"):
    r = sh(["docker", "exec", "-i", NAME, "psql", "-U", "postgres", "-d", db, "-v", "ON_ERROR_STOP=1", "-At", "-q"], sql)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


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
        # a database like the BraDypUS one: PostGIS already installed, own tables, a limited role
        rc, _, e = psql("CREATE DATABASE site_db; CREATE ROLE limited LOGIN PASSWORD 'x';")
        check("fixtures: database and roles", rc == 0, e)
        rc, _, e = psql("CREATE EXTENSION postgis; CREATE TABLE public.bradypus_us (id serial primary key, nome text);"
                        "INSERT INTO public.bradypus_us(nome) VALUES ('US 1'), ('US 2');"
                        "GRANT CONNECT ON DATABASE site_db TO limited;", db="site_db")
        check("fixtures: PostGIS and a BraDypUS-like table", rc == 0, e)
        # db2: like a bdus-ops app database: PostGIS + schema gis, role with USAGE, CREATE on it only
        rc, _, e = psql("CREATE DATABASE site_db2;")
        rc, _, e = psql("CREATE EXTENSION postgis; CREATE SCHEMA gis; GRANT USAGE, CREATE ON SCHEMA gis TO limited;"
                        "REVOKE CONNECT ON DATABASE site_db2 FROM PUBLIC; GRANT CONNECT ON DATABASE site_db2 TO limited;",
                        db="site_db2")
        check("fixtures: db2 provisioned like bdus-ops (schema gis, role with USAGE+CREATE)", rc == 0, e)
        # db3: schema gis but no PostGIS
        rc, _, e = psql("CREATE DATABASE site_db3;")
        rc, _, e = psql("CREATE SCHEMA gis; GRANT CONNECT ON DATABASE site_db3 TO limited;", db="site_db3")
        check("fixtures: db3 with schema gis but without PostGIS", rc == 0, e)
        st = QgsSettings()
        for name, user, db in (("atu_admin", "postgres", "site_db"), ("atu_limited", "limited", "site_db"),
                               ("atu_owner", "limited", "site_db2"), ("atu_nopostgis", "postgres", "site_db3")):
            for k, v in (("host", "127.0.0.1"), ("port", str(PORT)), ("database", db), ("username", user),
                         ("password", "x"), ("saveUsername", "true"), ("savePassword", "true"), ("sslmode", "SslDisable")):
                st.setValue("PostgreSQL/connections/%s/%s" % (name, k), v)
        central.list_connections()

        # --- the scope of action is fixed in advance ---------------------------------------------
        check("the bundled script stays inside schema gis", central_admin.scope_violations(central_admin.bundled_script()) == [],
              central_admin.scope_violations(central_admin.bundled_script()))
        script = central_admin.bundled_script()
        check("the shipped script creates no schema, extension or role and grants nothing",
              not any(w in script.upper() for w in ("CREATE SCHEMA", "CREATE EXTENSION", "CREATE ROLE", "GRANT ", "REVOKE ")))
        for bad in ("CREATE SCHEMA x;", "CREATE EXTENSION postgis;", "CREATE ROLE r;", "GRANT ALL ON gis.t TO x;",
                    "DROP SCHEMA gis CASCADE;", "INSERT INTO public.t VALUES (1);", "UPDATE bradypus_us SET a=1;",
                    "CREATE TABLE foo (a int);", "ALTER TABLE public.x ADD COLUMN a int;", "DELETE FROM public.x;",
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA gis GRANT SELECT ON TABLES TO x;", "SET search_path = public;"):
            check("scope check rejects: " + bad, central_admin.scope_violations(bad) != [])
        check("scope check accepts statements inside gis",
              central_admin.scope_violations("CREATE TABLE gis.t (a int); DROP TRIGGER IF EXISTS x ON gis.t;") == [])
        orig = central_admin.bundled_script
        central_admin.bundled_script = lambda: "CREATE SCHEMA evil; " + orig()
        res, e = err_of(central_admin.install, "atu_owner", "2026-12-20")
        central_admin.bundled_script = orig
        check("install refuses to send an out-of-scope script", e and e.code == "ATU_OUT_OF_SCOPE", e)
        check("…and nothing was touched", psql("select count(*) from pg_namespace where nspname='evil'", "site_db2")[1] == "0")

        # --- preconditions: PostGIS, schema gis, right to create (the plugin creates none of them) -------
        s = central_admin.repository_state("atu_admin")
        check("no schema gis: not installed, problem reported",
              s["installed"] is False and s["problem"] and s["problem"][0] == "ATU_NO_GIS_SCHEMA", s.get("problem"))
        check("bundled script has a revision", central_admin.bundled_revision() == "4", central_admin.bundled_revision())
        central.set_connection_name("atu_admin")
        from archaeotrench_utilities.dialog_central_admin import CentralAdminDialog
        dlg = CentralAdminDialog(None)
        check("dialog without schema gis: explains it, install and register disabled",
              "does not exist" in dlg._text.text() and not dlg._btn_install.isEnabled()
              and not dlg._btn_register.isEnabled(), dlg._text.text())
        res, e = err_of(central_admin.install, "atu_admin", "2026-12-20")
        check("even a superuser: no schema gis → ATU_NO_GIS_SCHEMA, the plugin does not create it",
              e and e.code == "ATU_NO_GIS_SCHEMA", e)
        check("…nothing created", psql("select count(*) from pg_namespace where nspname='gis'", "site_db")[1] == "0")
        res, e = err_of(central_admin.install, "atu_nopostgis", "2026-12-20")
        check("PostGIS missing → ATU_NO_POSTGIS (extension not created)",
              e and e.code == "ATU_NO_POSTGIS" and "PostGIS" in str(e), e)
        check("…no extension created", psql("select count(*) from pg_extension where extname='postgis'", "site_db3")[1] == "0")

        # the administrator provides the schema, the limited role may only look into it
        psql("CREATE SCHEMA gis; GRANT USAGE ON SCHEMA gis TO limited;", "site_db")
        res, e = err_of(central_admin.install, "atu_limited", "2026-12-20")
        check("role without CREATE on gis → ATU_NO_CREATE with the exact GRANT",
              e and e.code == "ATU_NO_CREATE" and "GRANT USAGE, CREATE ON SCHEMA gis TO limited;" in str(e), e)
        check("…nothing created in gis", psql("select count(*) from pg_class c join pg_namespace n on n.oid=c.relnamespace "
                                                "where nspname='gis'", "site_db")[1] == "0")

        # --- a role provisioned like bdus-ops (USAGE+CREATE on gis, nothing else) installs -----------------
        res, e = err_of(central_admin.install, "atu_owner", "2026-12-20")
        check("role with USAGE+CREATE on gis installs", res and res["state"]["installed"]
              and res["state"]["script_revision"] == "4", e)
        res, e = err_of(central_admin.register_trench, "atu_owner", "T1", "caj")
        check("…and registers trenches", res is not None, e)
        check("…it still cannot create schemas",
              psql("select has_database_privilege('limited','site_db2','CREATE')", "site_db2")[1] == "f")
        check("…and the probe left nothing behind",
              psql("select count(*) from pg_class c join pg_namespace n on n.oid=c.relnamespace where nspname='gis' "
                   "and relname='_atu_probe'", "site_db2")[1] == "0")
        check("…objects exist only in gis (no new schemas)",
              psql("select string_agg(nspname, ',' order by nspname) from pg_namespace where nspname not like 'pg_%' "
                   "and nspname <> 'information_schema'", "site_db2")[1] == "gis,public", 
              psql("select string_agg(nspname, ',' order by nspname) from pg_namespace", "site_db2")[1])

        # --- the administrator installs ----------------------------------------------------
        res, e = err_of(central_admin.install, "atu_admin", "2026-12-20", "abc1234")
        check("administrator installs the schema", res and res["first_install"], e)
        st_ = res["state"] if res else {}
        check("meta: schema_version, template_commit and script_revision written",
              st_.get("schema_version") == "2026-12-20" and st_.get("template_commit") == "abc1234"
              and st_.get("script_revision") == "4" and not central_admin.needs_update(st_), st_)
        rc, out, _ = psql("select string_agg(proname, ',' order by proname) from pg_proc p join pg_namespace n "
                          "on n.oid=p.pronamespace where nspname='gis' and proname in "
                          "('publish_trench','download_trench','take_trench','release_trench','trench_status')", "site_db")
        check("the five functions exist", out.count(",") == 4, out)
        check("the BraDypUS-like table is untouched",
              psql("select count(*) from public.bradypus_us", "site_db")[1] == "2")

        dlg._refresh()
        check("dialog after installing: up to date, register enabled",
              "up to date" in dlg._text.text() and dlg._btn_register.isEnabled(), dlg._text.text())

        # --- idempotent, and the update path -------------------------------------------------
        res, e = err_of(central_admin.install, "atu_admin", "2026-12-20")
        check("running it again is harmless", res and not res["first_install"], e)
        check("…and keeps the template commit when none is given",
              res and res["state"]["template_commit"] == "abc1234")
        psql("UPDATE gis.meta SET value='0' WHERE key='script_revision'", "site_db")
        check("an older script revision is detected as needing an update",
              central_admin.needs_update(central_admin.repository_state("atu_admin")))
        res, e = err_of(central_admin.install, "atu_admin", "2027-01-01")
        check("update records the new template version and the script revision",
              res and res["old_schema_version"] == "2026-12-20" and res["state"]["schema_version"] == "2027-01-01"
              and not central_admin.needs_update(res["state"]), (e, res))
        res, e = err_of(central_admin.install, "atu_admin", "")
        check("no template version → clear error", e and "template version" in str(e), e)
        central_admin.install("atu_admin", "2026-12-20")

        # --- trenches -----------------------------------------------------------------------------
        res, e = err_of(central_admin.register_trench, "atu_admin", "2025-01", "caj")
        check("register a trench", res and res["updated"] is False, e)
        res, e = err_of(central_admin.register_trench, "atu_admin", "T3", "basilica", "BAS-[0-9]+", "Basilica T3")
        check("register one with a numbering pattern", res and not res["updated"], e)
        res, e = err_of(central_admin.register_trench, "atu_admin", "T3", "basilica", "BAS-[0-9]{1,4}")
        check("registering again updates it", res and res["updated"], e)
        s = central.trench_status("T3", "atu_admin")
        check("status shows site and pattern", s["site"] == "basilica" and s["ctx_pattern"] == "BAS-[0-9]{1,4}", s)
        res, e = err_of(central_admin.register_trench, "atu_admin", "T4", "caj", "([0-9]+")
        check("an invalid pattern is refused before saving",
              e and "regular expression" in str(e) and not central.execute_sql(
                  "atu_admin", "SELECT 1 FROM gis.trenches WHERE trench='T4'"), e)
        res, e = err_of(central_admin.register_trench, "atu_admin", "  ", "caj")
        check("empty trench code refused", e is not None)
        res, e = err_of(central_admin.register_trench, "atu_admin", "T5's", "caj")
        check("quotes in a trench code are handled", res is not None, e)
        s = central_admin.repository_state("atu_admin")
        codes = {t["trench"]: t for t in s["trenches"]}
        check("repository_state lists the trenches",
              set(codes) >= {"2025-01", "T3", "T5's"} and codes["T3"]["site"] == "basilica", list(codes))

        dlg._refresh()
        check("dialog lists the registered trenches", dlg._table.rowCount() == len(s["trenches"])
              and dlg._table.item(0, 0) is not None, dlg._table.rowCount())
        from archaeotrench_utilities.dialog_settings import SettingsDialog
        sd = SettingsDialog(None)
        check("Settings has the 'Set up repository…' entry point", hasattr(sd, "_on_setup"))

        # --- the status call and the Settings test now work on this server ----------------------------
        info = central.test_connection("atu_admin")
        check("Settings test sees the installed schema", info["schema_installed"] and info["schema_version"] == "2026-12-20", info)
    finally:
        sh(["docker", "stop", NAME])
        QgsSettings().remove("PostgreSQL/connections")
    print("\n" + ("ALL OK" if not fails else "%d FAILED" % fails))
    app.exitQgis()
    sys.exit(1 if fails else 0)


main()
