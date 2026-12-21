# -*- coding: utf-8 -*-
"""
Central repository — preparing an existing trench GeoPackage (PROTOTYPE).

Older GeoPackages have no ``uuid`` column and no ``trench`` on most layers.
`prepare()` adds them (same types as the template), fills missing uuids,
makes duplicated uuids unique, sets ``trench`` on every row, records the
trench code in ``aTrench_settings`` and checks that the spatial index is
unchanged afterwards.
A timestamped backup is made first and restored if anything goes wrong.
Idempotent: a second run changes nothing.

Writes go through ``sqlite3``: only non-geometry columns change, and the
GeoPackage R-tree triggers (which call spatial SQL functions plain sqlite3
lacks) are satisfied by no-op stubs — with them the triggers do nothing,
which is exactly right when geometries are untouched. Stdlib only.
"""

from __future__ import annotations

import shutil
import sqlite3
import uuid as _uuid
from datetime import datetime
from pathlib import Path

from .central_payload import TABLE_ORDER

# (column, SQL type) the central repository needs, per table.
NEEDED = {
    "contexts":    [("uuid", "TEXT(36)"), ("trench", "TEXT(30)")],
    "detail":      [("uuid", "TEXT(36)"), ("trench", "TEXT(30)")],
    "elev_change": [("uuid", "TEXT(36)"), ("trench", "TEXT(30)")],
    "elevations":  [("uuid", "TEXT(36)"), ("trench", "TEXT(30)")],
    "limits":      [("uuid", "TEXT(36)"), ("trench", "TEXT(30)")],
}


class MigrationError(Exception):
    pass


def _connect(path):
    con = sqlite3.connect(str(path))
    for fn in ("ST_IsEmpty", "ST_MinX", "ST_MaxX", "ST_MinY", "ST_MaxY"):
        con.create_function(fn, 1, lambda g: None)
    return con


def _columns(con, table):
    return {r[1].lower() for r in con.execute('PRAGMA table_info("%s")' % table)}


def _ensure_settings_table(gpkg_path):
    """GeoPackages from the very first plugin versions have no aTrench_settings."""
    from .deploy import SETTINGS_TABLE
    con = sqlite3.connect(str(gpkg_path))
    try:
        con.execute("CREATE TABLE IF NOT EXISTS %s (key TEXT PRIMARY KEY, value TEXT)" % SETTINGS_TABLE)
        con.commit()
    finally:
        con.close()


def suggest_trench(gpkg_path) -> str:
    """The trench code to propose: the only distinct limits.trench value, else
    the saved central code / trench name, else the folder name."""
    con = sqlite3.connect("file:%s?mode=ro" % gpkg_path, uri=True)
    try:
        if "trench" in _columns(con, "limits"):
            vals = [r[0] for r in con.execute(
                "SELECT DISTINCT trim(trench) FROM limits WHERE trench IS NOT NULL AND trim(trench) <> ''")]
            if len(vals) == 1:
                return vals[0]
    except sqlite3.Error:
        pass
    finally:
        con.close()
    from .deploy import read_setting
    return (read_setting(gpkg_path, "central_trench") or read_setting(gpkg_path, "trench_name")
            or Path(gpkg_path).resolve().parent.name)


def plan(gpkg_path, trench) -> dict:
    """What prepare() would do, without touching the file."""
    out = {"missing_columns": [], "missing_uuid": 0, "duplicate_uuid": 0,
           "trench_to_set": 0, "other_trench_values": []}
    con = sqlite3.connect("file:%s?mode=ro" % gpkg_path, uri=True)
    try:
        other = set()
        for t in TABLE_ORDER:
            cols = _columns(con, t)
            if not cols:
                raise MigrationError("Table '%s' not found: is this a plan-type trench GeoPackage?" % t)
            n = con.execute('SELECT count(*) FROM "%s"' % t).fetchone()[0]
            for c, _ in NEEDED[t]:
                if c not in cols:
                    out["missing_columns"].append("%s.%s" % (t, c))
            if "uuid" in cols:
                out["missing_uuid"] += con.execute(
                    "SELECT count(*) FROM \"%s\" WHERE uuid IS NULL OR trim(uuid) = ''" % t).fetchone()[0]
                out["duplicate_uuid"] += con.execute(
                    "SELECT coalesce(sum(c - 1), 0) FROM (SELECT count(*) c FROM \"%s\" "
                    "WHERE uuid IS NOT NULL AND trim(uuid) <> '' GROUP BY lower(trim(uuid)) HAVING c > 1)" % t
                ).fetchone()[0]
            else:
                out["missing_uuid"] += n
            if "trench" in cols:
                out["trench_to_set"] += con.execute(
                    "SELECT count(*) FROM \"%s\" WHERE trench IS NULL OR trim(trench) <> ?" % t,
                    (trench,)).fetchone()[0]
                other |= {r[0] for r in con.execute(
                    "SELECT DISTINCT trim(trench) FROM \"%s\" WHERE trench IS NOT NULL "
                    "AND trim(trench) <> '' AND trim(trench) <> ?" % t, (trench,))}
            else:
                out["trench_to_set"] += n
        out["other_trench_values"] = sorted(other)
    finally:
        con.close()
    out["nothing_to_do"] = not (out["missing_columns"] or out["missing_uuid"]
                                or out["duplicate_uuid"] or out["trench_to_set"])
    return out


def _rtree_counts(con) -> dict:
    """Entries in each table's R-tree spatial index."""
    out = {}
    for t, g in con.execute("SELECT table_name, column_name FROM gpkg_geometry_columns").fetchall():
        rt = "rtree_%s_%s" % (t, g)
        if con.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (rt,)).fetchone():
            out[t] = con.execute('SELECT count(*) FROM "%s"' % rt).fetchone()[0]
    return out


def _rtree_changed(before: dict, after: dict) -> list[str]:
    """Tables whose spatial index changed during the migration (it must not:
    only non-geometry columns are written). Stale entries that were already
    there are not our business and are left alone."""
    return sorted(t for t in before if after.get(t) != before[t])


def prepare(gpkg_path, trench) -> dict:
    """Apply the migration. Returns the plan counts plus the backup path.

    Raises MigrationError (file restored from the backup) on any failure.
    """
    from .deploy import write_setting

    trench = (trench or "").strip()
    if not trench:
        raise MigrationError("Trench code is empty.")
    gpkg_path = Path(gpkg_path)
    before = plan(gpkg_path, trench)
    if before["nothing_to_do"]:
        _ensure_settings_table(gpkg_path)
        write_setting(gpkg_path, "central_trench", trench)
        before["backup"] = None
        return before

    backup = gpkg_path.with_name("%s_%s.bak.gpkg" % (
        gpkg_path.stem, datetime.now().strftime("%Y%m%d-%H%M%S")))
    shutil.copy2(gpkg_path, backup)

    con = _connect(gpkg_path)
    try:
        rtree_before = _rtree_counts(con)
        con.execute("BEGIN")
        for t in TABLE_ORDER:
            cols = _columns(con, t)
            for c, typ in NEEDED[t]:
                if c not in cols:
                    con.execute('ALTER TABLE "%s" ADD COLUMN %s %s' % (t, c, typ))
            # missing uuids
            for (fid,) in con.execute(
                    "SELECT fid FROM \"%s\" WHERE uuid IS NULL OR trim(uuid) = ''" % t).fetchall():
                con.execute('UPDATE "%s" SET uuid = ? WHERE fid = ?' % t, (str(_uuid.uuid4()), fid))
            # duplicates: keep the lowest fid, renew the others
            for (u,) in con.execute(
                    "SELECT lower(trim(uuid)) FROM \"%s\" GROUP BY lower(trim(uuid)) HAVING count(*) > 1" % t
                    ).fetchall():
                fids = [r[0] for r in con.execute(
                    'SELECT fid FROM "%s" WHERE lower(trim(uuid)) = ? ORDER BY fid' % t, (u,))]
                for fid in fids[1:]:
                    con.execute('UPDATE "%s" SET uuid = ? WHERE fid = ?' % t, (str(_uuid.uuid4()), fid))
            # normalise (lower case, no braces)
            con.execute("UPDATE \"%s\" SET uuid = lower(replace(replace(trim(uuid), '{', ''), '}', '')) "
                        "WHERE uuid <> lower(replace(replace(trim(uuid), '{', ''), '}', ''))" % t)
            con.execute('UPDATE "%s" SET trench = ? WHERE trench IS NULL OR trim(trench) <> ?' % t,
                        (trench, trench))
        con.execute("COMMIT")
        bad = _rtree_changed(rtree_before, _rtree_counts(con))
        if bad:
            raise MigrationError("Spatial index changed unexpectedly in: %s" % ", ".join(bad))
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except Exception as e:
        try:
            con.close()
        except Exception:
            pass
        shutil.copy2(backup, gpkg_path)
        if isinstance(e, MigrationError):
            raise MigrationError("%s — the GeoPackage was restored from %s" % (e, backup.name))
        raise MigrationError("Migration failed (%s) — the GeoPackage was restored from %s" % (e, backup.name))
    else:
        con.close()

    _ensure_settings_table(gpkg_path)
    write_setting(gpkg_path, "central_trench", trench)
    after = plan(gpkg_path, trench)
    before["backup"] = str(backup)
    before["remaining"] = {k: after[k] for k in ("missing_uuid", "duplicate_uuid", "trench_to_set")}
    return before
