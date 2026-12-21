# -*- coding: utf-8 -*-
"""
Central repository — writing a downloaded trench into the GeoPackage (PROTOTYPE).

Pure Python (stdlib only, no QGIS). The server data is applied as a *diff by
uuid* inside ONE sqlite transaction: unchanged features are not touched (their
fids stay), changed ones are updated, new ones inserted, features that are no
longer central are deleted. Any error rolls everything back.

The GeoPackage R-tree triggers call spatial SQL functions that plain sqlite3
lacks; here they are registered as *real* implementations (bbox read from the
blob), so the spatial indexes stay correct for inserts, updates and deletes.
"""

from __future__ import annotations

import sqlite3

from . import central_payload as cp
from .central_payload import PLAN_SPEC


class ApplyError(Exception):
    pass


def connect(path):
    """sqlite3 connection with working ST_* functions for the R-tree triggers."""
    con = sqlite3.connect(str(path), isolation_level=None)

    def bbox(i):
        def f(blob):
            b = cp.blob_bbox(blob)
            return None if b is None else b[i]
        return f

    con.create_function("ST_IsEmpty", 1,
                        lambda g: None if g is None else int(cp.blob_bbox(g) is None))
    for name, i in (("ST_MinX", 0), ("ST_MaxX", 1), ("ST_MinY", 2), ("ST_MaxY", 3)):
        con.create_function(name, 1, bbox(i))
    return con


def missing_columns(gpkg_path, spec=PLAN_SPEC, id_columns=("trench",)) -> list[str]:
    """'table.column' entries that must exist locally (uuid, identity, attributes) but do not."""
    con = sqlite3.connect("file:%s?mode=ro" % gpkg_path, uri=True)
    try:
        out = []
        for _, t, attrs in spec:
            cols = {r[1] for r in con.execute('PRAGMA table_info("%s")' % t)}
            if not cols:
                out.append("%s (table)" % t)
                continue
            for c in ("uuid",) + tuple(id_columns) + tuple(attrs):
                if c not in cols:
                    out.append("%s.%s" % (t, c))
        return out
    finally:
        con.close()


def apply_download(gpkg_path, trench, remote: dict, local_tables: dict,
                   spec=PLAN_SPEC, identity: dict | None = None) -> dict:
    """Make the tables of `spec` equal to `remote` ({central table: [row, …]} with hex WKB).

    `local_tables` is cp.read_features() output (used to skip unchanged rows).
    `identity` is written in every row besides the attributes: {"trench": …} for a
    trench (the default), {"trench": …, "section": …} for a section.
    Returns {central table: {"inserted", "updated", "deleted"}}.
    """
    identity = identity or {"trench": trench}
    id_cols = list(identity)
    id_vals = [identity[c] for c in id_cols]
    counts = {}
    con = connect(gpkg_path)
    try:
        con.execute("BEGIN IMMEDIATE")
        for central, t, attrs in spec:
            gcol, srs = con.execute(
                "SELECT column_name, srs_id FROM gpkg_geometry_columns WHERE table_name = ?",
                (t,)).fetchone()
            local_fid = {}
            for fid, uid in con.execute('SELECT fid, uuid FROM "%s"' % t):
                if not uid:
                    raise ApplyError("%s has features without uuid: run Prepare trench first" % t)
                local_fid[str(uid).lower()] = fid
            local_rows = {r["uuid"]: r for r in local_tables.get(central, [])}

            ins = upd = 0
            seen = set()
            for row in remote[central]:
                uid = str(row["uuid"]).lower()
                if uid in seen:
                    raise ApplyError("duplicate uuid %s in %s from the server" % (uid, t))
                seen.add(uid)
                same = False
                old = local_rows.get(uid)
                if old is not None:
                    same = (old["_hash_geom"] == cp.canonical_from_wkb_hex(row["geom"], cp.COORD_DECIMALS)
                            and all(old[a] == row.get(a) for a in attrs))
                if same:
                    continue
                blob = cp.wkb_to_gpkg_blob(bytes.fromhex(row["geom"]), srs)
                vals = [row.get(a) for a in attrs]
                if uid in local_fid:
                    sets = ", ".join(['"%s" = ?' % c for c in [gcol] + id_cols + list(attrs)])
                    con.execute('UPDATE "%s" SET %s WHERE fid = ?' % (t, sets),
                                [blob] + id_vals + vals + [local_fid[uid]])
                    upd += 1
                else:
                    cols = ["uuid", gcol] + id_cols + list(attrs)
                    con.execute('INSERT INTO "%s" (%s) VALUES (%s)' % (
                        t, ", ".join('"%s"' % c for c in cols), ", ".join("?" * len(cols))),
                        [uid, blob] + id_vals + vals)
                    ins += 1

            dele = 0
            for uid, fid in local_fid.items():
                if uid not in seen:
                    con.execute('DELETE FROM "%s" WHERE fid = ?' % t, (fid,))
                    dele += 1
            counts[central] = {"inserted": ins, "updated": upd, "deleted": dele}
        con.execute("COMMIT")
    except Exception:
        try:
            con.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        con.close()
    return counts
