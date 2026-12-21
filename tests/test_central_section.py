#!/usr/bin/env python3
"""Headless test: sections in the central repository (publish / download / lock / status).

    QT_QPA_PLATFORM=offscreen <qgis-python> tests/test_central_section.py . /tmp/atu-central-section

Throw-away PostGIS in Docker (postgis/postgis:16-3.4-alpine on localhost:55442) with two
roles, alice and bob, each with its own saved QGIS connection. HOME is redirected into the
work directory, QGIS settings use a private organisation name, and a fake template (plan +
section) is built there: the real ~/.archaeotrench is never touched.
"""
import json, os, shutil, subprocess, sys, time
from pathlib import Path

REPO, WORK = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
shutil.rmtree(WORK, ignore_errors=True)
WORK.mkdir(parents=True)
os.environ["HOME"] = str(WORK / "home")
(WORK / "home").mkdir()
sys.path.insert(0, str(REPO))

from qgis.core import QgsApplication, QgsGeometry, QgsSettings
app = QgsApplication([], True)
# QGIS settings do not follow HOME on macOS: private organisation/application name so the test
# connections never reach the user's real QGIS profile.
QgsApplication.setOrganizationName("ATU-TEST")
QgsApplication.setApplicationName("ATU-TEST-%d" % os.getpid())
app.initQgis()

IMAGE, NAME, PORT = "postgis/postgis:16-3.4-alpine", "atu-sec-%d" % os.getpid(), 55442
PLAN_V, SEC_V = "2026-12-20", "2026-12-21"
fails = 0


def check(label, cond, extra=""):
    global fails
    print(("ok    " if cond else "FAIL  ") + label + ((" — " + str(extra)[:300]) if (extra and not cond) else ""), flush=True)
    fails += (not cond)


def sh(a, stdin=None):
    return subprocess.run(a, input=stdin, capture_output=True, text=True)


def psql(sql):
    r = sh(["docker", "exec", "-i", NAME, "psql", "-U", "postgres", "-v", "ON_ERROR_STOP=1", "-At", "-q"], sql)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def q1(sql):
    return psql(sql)[1]


def err_of(fn, *a, **kw):
    try:
        return fn(*a, **kw), None
    except Exception as e:  # noqa: BLE001
        return None, e


# ---------------------------------------------------------------- fake template
def table(name, geom, fields):
    body = ",\n".join("    " + f for f in fields)
    return ("-- layer: %s\n-- geometry: %s\n-- crs: EPSG:6870\n-- geometry_column: geom\n"
            "CREATE TABLE %s (\n%s\n);\n\n" % (name, geom, name, body))


IDENT = ["uuid TEXT(36)", "trench TEXT(30)"]
SEC = IDENT + ["section TEXT(30)"]
types = Path.home() / ".archaeotrench" / "types"
for t in ("plan", "section"):
    (types / t / "styles" / "default").mkdir(parents=True)
(types / "plan" / "schema.sql").write_text(
    "-- template_version: %s\n\n" % PLAN_V
    + table("elevations", "POINT", ["elevation REAL", "context TEXT(20)"] + IDENT)
    + table("detail", "POLYGON", ["context TEXT(30)"] + IDENT)
    + table("contexts", "POLYGON", ["context TEXT(30)", "context_type TEXT(100)"] + IDENT)
    + table("elev_change", "LINESTRING", ["context TEXT(30)"] + IDENT)
    + table("limits", "POLYGON", IDENT))
(types / "section" / "schema.sql").write_text(
    "-- template_version: %s\n\n" % SEC_V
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
    central, central_admin, central_apply, central_payload as cp, central_section as cs,
    deploy, sections,
)

SQUARE = "POLYGON((0 0,4 0,4 2,0 2,0 0))"
BOWTIE = "POLYGON((0 0,2 2,2 0,0 2,0 0))"


def draw(gpkg, local_table, wkt, **attrs):
    """Insert a feature with plain sqlite (real R-tree functions); uuid/trench/section stay blank."""
    con = central_apply.connect(gpkg)
    try:
        gcol, srs = con.execute("SELECT column_name, srs_id FROM gpkg_geometry_columns WHERE table_name=?",
                                (local_table,)).fetchone()
        blob = cp.wkb_to_gpkg_blob(bytes(QgsGeometry.fromWkt(wkt).asWkb()), srs)
        cols = [gcol] + list(attrs)
        con.execute('INSERT INTO "%s" (%s) VALUES (%s)' % (
            local_table, ", ".join('"%s"' % c for c in cols), ", ".join("?" * len(cols))),
            [blob] + list(attrs.values()))
    finally:
        con.close()


def sql_local(gpkg, sql, args=()):
    con = central_apply.connect(gpkg)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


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
        script = (REPO / "archaeotrench_utilities" / "sql" / "gis_schema.sql").read_text()
        rc, _, e = psql("CREATE EXTENSION IF NOT EXISTS postgis; CREATE SCHEMA IF NOT EXISTS gis;\n" + script)
        check("central schema (revision 5) installed", rc == 0, e)
        rc, _, e = psql("\n".join(["SELECT 1;"]) + script)
        check("…and installing it again is harmless", rc == 0, e)
        rc, _, e = psql(
            "INSERT INTO gis.meta VALUES ('schema_version','%s'),('section_schema_version','%s');"
            "INSERT INTO gis.trenches(trench, site) VALUES ('T1','caj');"
            "CREATE ROLE alice LOGIN PASSWORD 'x'; CREATE ROLE bob LOGIN PASSWORD 'x';"
            "GRANT USAGE ON SCHEMA gis TO alice, bob;"
            "GRANT ALL ON ALL TABLES IN SCHEMA gis TO alice, bob;"
            "GRANT ALL ON ALL SEQUENCES IN SCHEMA gis TO alice, bob;" % (PLAN_V, SEC_V))
        check("fixtures: trench T1, two roles", rc == 0, e)
        st = QgsSettings()
        for name, user in (("atu_alice", "alice"), ("atu_bob", "bob")):
            for k, v in (("host", "127.0.0.1"), ("port", str(PORT)), ("database", "postgres"), ("username", user),
                         ("password", "x"), ("saveUsername", "true"), ("savePassword", "true"), ("sslmode", "SslDisable")):
                st.setValue("PostgreSQL/connections/%s/%s" % (name, k), v)
        A, B = "atu_alice", "atu_bob"

        # ---- local fixtures: a trench and two sections --------------------
        qgz = deploy.deploy_trench("plan", "T1", "2026", "tester", WORK / "out")
        tdir = Path(qgz).parent
        E = str(sections.section_gpkg_path(tdir, "T1", "E"))
        N = str(sections.section_gpkg_path(tdir, "T1", "N"))
        sections.create_section(tdir, "T1", "E", "tester")
        sections.create_section(tdir, "T1", "N", "tester")
        draw(E, "contexts", SQUARE, context="1", context_type="earth")
        draw(E, "contexts", "POLYGON((10 0,14 0,14 2,10 2,10 0))", context="1", context_type="bedrock")
        draw(E, "limits", "LINESTRING(0 0,5 0)")
        draw(E, "sb_section_line", "LINESTRING(100 100,110 100)", id=1)
        draw(E, "sb_section_ln", "LINESTRING(0 10,1 10.5,2 10.2)", part="a", dem_source="dem1")
        draw(E, "sb_section_elevations", "POINT(1 10.4)", elev=10.4, label="x")
        draw(N, "sb_section_plg", SQUARE, part="n")

        # ---- status, registration --------------------------------------
        s, e = err_of(cs.section_status, "T1", "E", A)
        check("status of a section never seen: revision 0, not registered",
              s and s["revision"] == 0 and s["registered"] is False and s["schema_version"] == SEC_V, e or s)
        s, e = err_of(cs.section_status, "T9", "E", A)
        check("status under an unknown trench → ATU_UNKNOWN_TRENCH", e and e.code == "ATU_UNKNOWN_TRENCH", e)

        # ---- publish ------------------------------------------------------
        st0 = cs.local_state(E)
        check("local state: never published, dirty (features without uuid are not counted yet)",
              st0["base_revision"] == 0 and st0["dirty"], st0)
        res, e = err_of(cs.publish_section, E, A)
        check("E publishes → revision 1", res and res["revision"] == 1 and res["changed"], e)
        check("summary text", res and "6 added" in cs.summarize_counts(res), res and cs.summarize_counts(res))
        check("blank uuid / trench / section were filled locally",
              sql_local(E, "SELECT count(*) FROM contexts WHERE uuid IS NULL OR trench IS NULL OR section IS NULL")[0][0] == 0
              and sql_local(E, "SELECT DISTINCT section FROM contexts")[0][0] == "E")
        check("settings written back",
              deploy.read_setting(E, central.S_BASE_REV) == "1"
              and deploy.read_setting(E, central.S_BASE_FP) == res["fingerprint"]
              and deploy.read_setting(E, central.S_LAST_PUBLISH))
        check("section registered, section revision 1", q1(
            "SELECT s.section||'/'||r.revision FROM gis.sections s JOIN gis.section_revisions r "
            "USING (trench, section) WHERE trench='T1'") == "E/1")
        check("features stored with trench and section",
              q1("SELECT count(*) FROM gis.sec_contexts WHERE trench='T1' AND section='E'") == "2"
              and q1("SELECT count(*) FROM gis.sb_section_ln WHERE section='E'") == "1")
        check("section-space geometry has SRID 0, plan-space 6870",
              q1("SELECT ST_SRID(geom) FROM gis.sec_contexts LIMIT 1") == "0"
              and q1("SELECT ST_SRID(geom) FROM gis.sb_section_line LIMIT 1") == "6870")
        check("attributes arrived", q1("SELECT context_type FROM gis.sec_contexts ORDER BY context_type LIMIT 1") == "bedrock"
              and q1("SELECT elev FROM gis.sb_section_elevations") == "10.4")
        check("the plan of the trench is untouched, no context claimed",
              q1("SELECT count(*) FROM gis.contexts") == "0" and q1("SELECT count(*) FROM gis.context_owner") == "0"
              and q1("SELECT count(*) FROM gis.trench_revisions") == "0")
        check("log entry carries the section",
              q1("SELECT section||'/'||revision FROM gis.publications") == "E/1")

        res, e = err_of(cs.publish_section, E, A)
        check("publishing again changes nothing", res and not res["changed"] and res["revision"] == 1, e)
        check("not dirty right after publishing", not cs.local_state(E)["dirty"])

        # ---- sections are independent ------------------------------------
        res, e = err_of(cs.publish_section, N, A)
        check("N publishes → its own revision 1", res and res["revision"] == 1, e)
        check("E is still at revision 1 (independent revisions)",
              q1("SELECT revision FROM gis.section_revisions WHERE section='E'") == "1")

        # ---- change, dirty, publish again ----------------------------------
        sql_local(E, "UPDATE contexts SET context_type='cut' WHERE context_type='earth'")
        draw(E, "limits", "LINESTRING(0 5,5 5)")
        sql_local(E, "DELETE FROM sb_section_elevations")
        check("edits make it dirty", cs.local_state(E)["dirty"])
        res, e = err_of(cs.publish_section, E, A)
        check("revision 2: 1 added, 1 changed, 1 deleted",
              res and res["revision"] == 2 and sum(c["inserted"] for c in res["counts"].values()) == 1
              and sum(c["updated"] for c in res["counts"].values()) == 1
              and sum(c["deleted"] for c in res["counts"].values()) == 1, e or res)

        # ---- pre-checks ---------------------------------------------------
        draw(E, "contexts", BOWTIE, context="9")
        res, e = err_of(cs.publish_section, E, A)
        check("invalid geometry blocks the publish",
              e and e.code == "ATU_PRECHECK" and [p["code"] for p in e.detail["problems"]] == ["invalid_geometry"], e)
        check("…nothing reached the server", q1("SELECT revision FROM gis.section_revisions WHERE section='E'") == "2")
        sql_local(E, "DELETE FROM contexts WHERE context='9'")
        sql_local(E, "UPDATE limits SET section='N' WHERE rowid = (SELECT max(rowid) FROM limits)")
        res, e = err_of(cs.publish_section, E, A)
        check("a row labelled with another section blocks the publish",
              e and e.code == "ATU_PRECHECK" and e.detail["problems"][0]["code"] == "foreign_section", e)
        sql_local(E, "UPDATE limits SET section='E'")

        # ---- revision guard ---------------------------------------------
        psql("UPDATE gis.section_revisions SET revision = 5, published_by='bob' WHERE section='E'")
        draw(E, "limits", "LINESTRING(0 7,5 7)")
        res, e = err_of(cs.publish_section, E, A)
        check("stale base revision → ATU_SECTION_REVISION_CONFLICT with who and when",
              e and e.code == "ATU_SECTION_REVISION_CONFLICT" and "bob" in str(e) and "Section E" in str(e), e)
        res, e = err_of(cs.publish_section, E, A, force=True)
        check("force overrides it → revision 6", res and res["revision"] == 6, e)

        # ---- download -----------------------------------------------------
        sections.create_section(WORK / "colleague", "T1", "E", "bob")
        E2 = str(sections.section_gpkg_path(WORK / "colleague", "T1", "E"))
        res, e = err_of(cs.download_section, E2, B)
        check("a colleague downloads E: all the features, revision 6",
              res and res["changed"] and res["revision"] == 6 and res["fingerprint_matches"], e or res)
        check("…identical fingerprint to the published one",
              cs.local_state(E2)["fingerprint"] == cs.local_state(E)["fingerprint"])
        check("…with trench and section filled", sql_local(E2, "SELECT DISTINCT trench||'/'||section FROM limits")[0][0] == "T1/E")
        res, e = err_of(cs.download_section, E2, B)
        check("downloading again: already up to date", res and not res["changed"], e)
        sql_local(E2, "DELETE FROM limits")
        res, e = err_of(cs.download_section, E2, B)
        check("local changes block a download (ATU_LOCAL_DIRTY)", e and e.code == "ATU_LOCAL_DIRTY", e)
        res, e = err_of(cs.download_section, E2, B, force=True)
        check("force downloads anyway, with a backup", res and res["changed"] and res["backup"] and os.path.exists(res["backup"]), e)
        res, e = err_of(cs.download_section, str(sections.section_gpkg_path(tdir, "T1", "N")), B)
        check("N downloads its own features only",
              res and sql_local(N, "SELECT count(*) FROM sb_section_plg")[0][0] == 1
              and sql_local(N, "SELECT count(*) FROM limits")[0][0] == 0, e)
        sections.create_section(WORK / "colleague", "T1", "Z", "bob")
        res, e = err_of(cs.download_section, str(sections.section_gpkg_path(WORK / "colleague", "T1", "Z")), B)
        check("downloading a section never published → ATU_SECTION_NOT_PUBLISHED",
              e and e.code == "ATU_SECTION_NOT_PUBLISHED", e)

        # ---- soft lock ---------------------------------------------------
        res, e = err_of(cs.take_section, "T1", "E", A, note="drawing")
        check("alice takes the lock on E", res and res["taken"], e)
        s, _ = err_of(cs.section_status, "T1", "E", B)
        check("bob sees alice's lock", s and s["lock"] and s["lock"]["held_by"] == "alice" and not s["lock"]["mine"], s)
        res, e = err_of(cs.take_section, "T1", "E", B)
        check("bob cannot take it → ATU_SECTION_LOCKED", e and e.code == "ATU_SECTION_LOCKED" and "alice" in str(e), e)
        sql_local(E2, "UPDATE limits SET section='E'")
        draw(E2, "limits", "LINESTRING(0 9,5 9)")
        res, e = err_of(cs.publish_section, E2, B, force=True)
        check("the lock never blocks a publish, it is only reported",
              res and res["lock"] and res["lock"]["held_by"] == "alice" and "held by alice" in cs.summarize_counts(res), e or res)
        res, e = err_of(cs.take_section, "T1", "E", B, force=True)
        check("force takes it over", res and res["previous_holder"] == "alice", e)
        res, e = err_of(cs.release_section, "T1", "E", A)
        check("alice can no longer release it", e and e.code == "ATU_SECTION_LOCKED", e)
        res, e = err_of(cs.release_section, "T1", "E", B)
        check("bob releases it", res and res["released"], e)
        check("the trench lock table is separate", q1("SELECT count(*) FROM gis.trench_locks") == "0")

        # ---- names -------------------------------------------------------
        other = WORK / "other"
        lower = str(sections.create_section(other, "T1", "e", "x"))
        res, e = err_of(cs.publish_section, lower, A)
        check("'e' next to 'E' is refused (ATU_SECTION_NAME_CLASH)", e and e.code == "ATU_SECTION_NAME_CLASH" and "“E”" in str(e), e)
        check("…and nothing was registered", q1("SELECT count(*) FROM gis.sections WHERE trench='T1'") == "2")
        rc, _, _ = psql("SELECT gis.take_section('T1', 'a/b')")
        check("an invalid name is refused by the server too", rc != 0)
        r_, e = err_of(central_admin.register_trench, A, "T1", "caj", "", "", "[NESW]")
        check("a trench can define a pattern for section names", e is None and q1("SELECT sec_pattern FROM gis.trenches WHERE trench='T1'") == "[NESW]", e)
        draw(str(sections.create_section(other, "T1", "Q1", "x")), "limits", "LINESTRING(0 0,1 1)")
        res, e = err_of(cs.publish_section, str(sections.section_gpkg_path(other, "T1", "Q1")), A)
        check("a new section off the pattern is refused before sending (ATU_SECTION_PATTERN)",
              e and e.code == "ATU_SECTION_PATTERN", e)
        res, e = err_of(cs.publish_section, str(sections.create_section(other, "T1", "S", "x")), A)
        check("a new section that follows it is accepted", res and res["revision"] == 0 or res and res["changed"] is False, e or res)
        check("a section registered before the pattern keeps publishing", cs.publish_section(E, A, force=True)["revision"] >= 6)
        r_, e = err_of(central_admin.register_trench, A, "T1", "caj", "", "", "[")
        check("an invalid pattern is refused", e is not None, e)
        r_, e = err_of(central_admin.register_trench, A, "T1", "caj", "", "", "")
        check("an empty pattern clears it", e is None and q1("SELECT coalesce(sec_pattern,'-') FROM gis.trenches WHERE trench='T1'") == "-", e)

        central_admin.register_trench(A, "T1", "caj", "", "", "[NESW]")
        st_ = central_admin.repository_state(A)
        t_ = [t for t in st_["trenches"] if t["trench"] == "T1"][0]
        check("the administrator's table shows section count and pattern",
              t_["sections"] == 3 and t_["sec_pattern"] == "[NESW]", t_)
        central_admin.register_trench(A, "T1", "caj", "", "", "")

        # ---- versions and trenches -----------------------------------------
        sql_local(E, "UPDATE aTrench_settings SET value='2000-01-01' WHERE key='template_version'")
        res, e = err_of(cs.publish_section, E, A)
        check("another template version → ATU_SCHEMA_MISMATCH", e and e.code == "ATU_SCHEMA_MISMATCH", e)
        sql_local(E, "UPDATE aTrench_settings SET value=? WHERE key='template_version'", (SEC_V,))
        sql_local(E, "UPDATE aTrench_settings SET value='T9' WHERE key='trench_name'")
        res, e = err_of(cs.publish_section, E, A)
        check("a section of an unregistered trench → ATU_UNKNOWN_TRENCH", e and e.code == "ATU_UNKNOWN_TRENCH", e)
        sql_local(E, "UPDATE aTrench_settings SET value='T1' WHERE key='trench_name'")
        res, e = err_of(cs.publish_section, str(sections.section_gpkg_path(tdir, "T1", "E")).replace("T1-E", "T1-E"), A)
        check("back to normal: publishes", e is None, e)
        plan = str(tdir / "vectors.gpkg")
        res, e = err_of(cs.publish_section, plan, A)
        check("a plan GeoPackage is not a section (ATU_NOT_A_SECTION)", e and e.code == "ATU_NOT_A_SECTION", e)

        # ---- server rename keeps everything together ----------------------
        psql("UPDATE gis.trenches SET trench='T1x' WHERE trench='T1'")
        check("renaming the trench on the server cascades to sections and features",
              q1("SELECT count(*) FROM gis.sec_contexts WHERE trench='T1x'") == "2"
              and q1("SELECT count(*) FROM gis.section_revisions WHERE trench='T1x'") == "3"
              and q1("SELECT count(*) FROM gis.sections WHERE trench='T1x'") == "3")
        psql("UPDATE gis.sections SET section='E1' WHERE trench='T1x' AND section='E'")
        check("renaming a section on the server cascades too",
              q1("SELECT count(*) FROM gis.sec_contexts WHERE section='E1'") == "2"
              and q1("SELECT count(*) FROM gis.section_revisions WHERE section='E1'") == "1")
    finally:
        sh(["docker", "rm", "-f", NAME])
    print()
    print("ALL OK" if not fails else "%d FAILED" % fails)
    sys.exit(1 if fails else 0)


main()
