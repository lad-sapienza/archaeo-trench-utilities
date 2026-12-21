#!/usr/bin/env python3
"""Prototype check of gis.publish_trench against a throw-away PostGIS (Docker).

    python3 tests/proto_central.py path/to/vectors.gpkg [scale ...]

Needs Docker and the image postgis/postgis:16-3.4-alpine. No QGIS, no psycopg2:
SQL goes through `docker exec psql`. Starts and stops its own container.
Prints one ok/FAIL line per check, then timings for growing payloads.
"""
import copy, json, os, random, struct, subprocess, sys, time, uuid
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "archaeotrench_utilities"))
import central_payload as cp

IMAGE = "postgis/postgis:16-3.4-alpine"
NAME = "atu-proto-%d" % os.getpid()
SCHEMA_VERSION = "2026-10-10"
fails = 0


def sh(args, stdin=None):
    return subprocess.run(args, input=stdin, capture_output=True, text=True)


def psql(sql, db="postgres"):
    r = sh(["docker", "exec", "-i", NAME, "psql", "-U", "postgres", "-d", db,
            "-v", "ON_ERROR_STOP=1", "-At", "-q"], stdin=sql)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def check(label, cond, extra=""):
    global fails
    print(("ok    " if cond else "FAIL  ") + label + ((" — " + extra) if (extra and not cond) else ""))
    if not cond:
        fails += 1


def publish(trench, base, tables, force=False, schema=SCHEMA_VERSION):
    tag = "atu_%s" % uuid.uuid4().hex[:8]
    payload = json.dumps(cp.build_payload(tables), separators=(",", ":"))
    sql = "SELECT gis.publish_trench('%s', %d, '%s', '%s', $%s$%s$%s$::jsonb, %s);" % (
        trench, base, cp.fingerprint(tables), schema, tag, payload, tag,
        "true" if force else "false")
    t0 = time.time()
    rc, out, err = psql(sql)
    dt = time.time() - t0
    if rc == 0:
        return json.loads(out), None, dt, len(payload)
    code = next((w for w in err.replace("\n", " ").split() if w.startswith("ATU_")), err[:200])
    publish.last_error = err
    return None, code, dt, len(payload)


def counts(res):
    c = res["counts"]
    return tuple(sum(c[t][k] for t in c) for k in ("inserted", "updated", "deleted"))


def main():
    gpkg = sys.argv[1]
    scales = [int(s) for s in sys.argv[2:]] or [1000, 10000, 50000]
    print("starting", IMAGE)
    r = sh(["docker", "run", "--rm", "-d", "--name", NAME, "-e", "POSTGRES_PASSWORD=x", IMAGE])
    if r.returncode:
        sys.exit(r.stderr)
    try:
        for _ in range(60):
            if psql("select 1")[0] == 0:
                break
            time.sleep(1)
        time.sleep(2)
        rc, _, err = psql("CREATE EXTENSION IF NOT EXISTS postgis; CREATE SCHEMA IF NOT EXISTS gis;\n" + open(os.path.join(HERE, "..", "archaeotrench_utilities", "sql", "gis_schema.sql")).read())
        check("schema installs", rc == 0, err)
        psql("INSERT INTO gis.meta VALUES ('schema_version','%s');"
             "INSERT INTO gis.trenches(trench) VALUES ('T1'),('T2');" % SCHEMA_VERSION)

        t0 = time.time()
        tables, problems = cp.read_trench(gpkg, "T1", assign_missing_uuid=True)
        n = sum(len(v) for v in tables.values())
        print("read %d features from %s in %.2fs, problems: %s" % (n, os.path.basename(gpkg), time.time() - t0, problems))
        check("gpkg read without problems", not problems)
        fp = cp.fingerprint(tables)
        check("fingerprint stable", fp == cp.fingerprint(copy.deepcopy(tables)))

        # The real trench may hold geometries the database refuses (that is
        # the point of check 8): collect them, drop them, go on.
        refused = []
        while True:
            res, err, dt, size = publish("T1", 0, tables)
            if err != "ATU_INVALID_GEOMETRY":
                break
            d = json.loads(publish.last_error.split("DETAIL:")[1].split("\n")[0])
            refused.append((d["table"], d["context"], d["reason"]))
            tables[d["table"]] = [r for r in tables[d["table"]] if r["uuid"] != d["uuid"]]
        n = sum(len(v) for v in tables.values())
        print("      refused as invalid (removed for the rest of the run):", refused)
        if err:
            print("      first publish error:", publish.last_error[:600])
        check("first publish → revision 1", res and res["revision"] == 1 and res["changed"], err)
        check("first publish counts = all inserted", res and counts(res) == (n, 0, 0), str(res and counts(res)))
        print("      payload %.1f KB, %.2fs" % (size / 1024, dt))

        res, err, dt, _ = publish("T1", 1, tables)
        check("no changes → no new revision", res and res["revision"] == 1 and not res["changed"] and counts(res) == (0, 0, 0), err)

        t2 = copy.deepcopy(tables)
        t2["detail"][0]["material"] = "CHANGED"
        gone = t2["detail"].pop(1)
        new = copy.deepcopy(t2["detail"][2]); new["uuid"] = str(uuid.uuid4())
        t2["detail"].append(new)
        res, err, dt, _ = publish("T1", 1, t2)
        check("edit+add+delete → 1/1/1, revision 2", res and counts(res) == (1, 1, 1) and res["revision"] == 2, err or str(res))

        res, err, _, _ = publish("T1", 1, t2)
        check("stale base revision → ATU_REVISION_CONFLICT", err == "ATU_REVISION_CONFLICT", str(err))
        res, err, _, _ = publish("T1", 1, tables, force=True)
        check("forced publish works → revision 3", res and res["revision"] == 3, err)

        res, err, _, _ = publish("T1", 3, tables, schema="1999-01-01")
        check("schema mismatch", err == "ATU_SCHEMA_MISMATCH", str(err))
        res, err, _, _ = publish("T9", 0, tables)
        check("unknown trench", err == "ATU_UNKNOWN_TRENCH", str(err))
        res, err, _, _ = publish("T2", 0, tables)
        check("same uuids under another trench → ATU_UUID_OTHER_TRENCH", err == "ATU_UUID_OTHER_TRENCH", str(err))

        bad = copy.deepcopy(tables)
        # bow-tie polygon (self-intersecting), built explicitly
        pts = [(0, 0), (10, 10), (10, 0), (0, 10), (0, 0)]
        bt = struct.pack("<BIII", 1, 3, 1, 5) + b"".join(struct.pack("<2d", *p) for p in pts)
        bad["detail"][0]["geom"] = bt.hex().upper()
        res, err, _, _ = publish("T1", 3, bad)
        check("invalid geometry refused", err == "ATU_INVALID_GEOMETRY", str(err))
        res, err, _, _ = publish("T1", 3, tables)
        check("…and central data unchanged (publish of good data = no change)", res and not res["changed"], err)

        inc = cp.build_payload(tables); del inc["limits"]
        tag = "atu_x"
        rc, out, e = psql("SELECT gis.publish_trench('T1',3,'x','%s',$%s$%s$%s$::jsonb);" % (
            SCHEMA_VERSION, tag, json.dumps(inc), tag))
        check("incomplete payload refused", "ATU_PAYLOAD_INCOMPLETE" in e, e[:100])

        dup = copy.deepcopy(tables); dup["detail"].append(copy.deepcopy(dup["detail"][0]))
        res, err, _, _ = publish("T1", 3, dup)
        check("duplicate uuid in payload refused", err == "ATU_DUPLICATE_UUID", str(err))

        rc, out, e = psql("SELECT count(*) FROM gis.detail WHERE trench='T1'; "
                          "SELECT count(*) FROM gis.publications; "
                          "SELECT srid FROM geometry_columns g JOIN (SELECT 1) x ON true WHERE f_table_name='detail';")
        print("      central: detail rows / publications / srid ->", out.replace("\n", " / "))

        # Round trip: geometry in PostGIS equals the one sent
        rc, out, e = psql("SELECT ST_AsHEXEWKB(geom) FROM gis.limits LIMIT 1")
        print("      limits geom as stored:", out[:40], "...")

        # ---- scaling -----------------------------------------------------
        print("\nscaling (detail polygons replicated, new uuids):")
        print("%8s %10s %10s %10s %10s" % ("features", "payload MB", "fingerprint", "publish 1st", "publish 2nd(no change)"))
        base_detail = tables["detail"]
        rev = 3
        for N in scales:
            big = copy.deepcopy(tables)
            big["detail"] = []
            rnd = random.Random(1)
            for i in range(N):
                r = dict(base_detail[i % len(base_detail)])
                r["uuid"] = str(uuid.UUID(int=rnd.getrandbits(128), version=4))
                big["detail"].append(r)
            t0 = time.time(); cp.fingerprint(big); tfp = time.time() - t0
            res, err, dt1, size = publish("T1", rev, big)
            if err:
                print("%8d  ERROR %s" % (N, err)); break
            rev = res["revision"]
            res2, err2, dt2, _ = publish("T1", rev, big)
            print("%8d %10.2f %10.2f %10.2f %10.2f" % (N, size / 1048576, tfp, dt1, dt2))
    finally:
        sh(["docker", "stop", NAME])
    print("\n" + ("ALL OK" if not fails else "%d FAILED" % fails))
    sys.exit(1 if fails else 0)


main()
