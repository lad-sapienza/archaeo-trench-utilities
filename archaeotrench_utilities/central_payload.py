# -*- coding: utf-8 -*-
"""
Central repository — payload and fingerprint (PROTOTYPE).

Pure Python (stdlib only, no QGIS): reads the five trench tables from a
GeoPackage with ``sqlite3``, turns the geometries into canonical 2D
little-endian hex WKB, builds the JSON payload for ``gis.publish_trench``
and computes the fingerprint used for the dirty check.

Fingerprint stability: coordinates are rounded to COORD_DECIMALS (1 mm for a
metric CRS) *only for the hash*; the payload keeps the original coordinates.
That way differences in WKB encoding or in float noise between GDAL versions
never mark a trench as modified.
"""

import hashlib
import json
import math
import sqlite3
import struct
import uuid as _uuid

COORD_DECIMALS = 3

# Template plan-type layers: attribute columns in the template order.
TABLES = {
    "contexts":    ["context", "context_type"],
    "detail":      ["context", "material", "measures_cm"],
    "elev_change": ["context"],
    "elevations":  ["context", "elevation"],
    "limits":      [],
}
TABLE_ORDER = ["contexts", "detail", "elev_change", "elevations", "limits"]

# A unit of synchronisation is described by a *spec*: (central table, GeoPackage table,
# attribute columns), in payload order. Payload and tables dicts are keyed by the
# central table name. The plan of a trench and a section have one spec each.
PLAN_SPEC = [(t, t, TABLES[t]) for t in TABLE_ORDER]

# Section template tables → central tables (the three that would clash with the plan's get a
# `sec_` prefix; sb_* keep their names). See gis_schema.sql.
SECTION_SPEC = [
    ("sec_contexts",          "contexts",              ["context", "context_type"]),
    ("sec_detail",            "detail",                ["material"]),
    ("sec_limits",            "limits",                []),
    ("sb_section_line",       "sb_section_line",       ["id"]),
    ("sb_annotations",        "sb_annotations",        ["part", "dem_layer", "exclude", "label"]),
    ("sb_section_ln",         "sb_section_ln",         ["part", "dem_source", "label"]),
    ("sb_section_elevations", "sb_section_elevations", ["elev", "label"]),
    ("sb_section_plg",        "sb_section_plg",        ["part", "label"]),
]

_GEOM_CODES = {1: "Point", 2: "LineString", 3: "Polygon"}


class GeometryProblem(ValueError):
    """A geometry that cannot be published (multipart, empty, unsupported)."""


# ---------------------------------------------------------------------------
# WKB
# ---------------------------------------------------------------------------

def gpkg_blob_to_wkb(blob):
    """Strip the GeoPackage binary header and return the bare WKB bytes."""
    if blob is None or len(blob) < 8 or blob[:2] != b"GP":
        raise GeometryProblem("not a GeoPackage geometry blob")
    flags = blob[3]
    if flags & 0b00010000:
        raise GeometryProblem("empty geometry")
    env = (flags >> 1) & 0b111
    env_len = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}.get(env)
    if env_len is None:
        raise GeometryProblem("invalid envelope indicator")
    return bytes(blob[8 + env_len:])


def _read_wkb(wkb):
    """Parse one single-part 2D/Z/M WKB geometry → (kind, rings) with XY only.

    Point → [[(x, y)]]; LineString → [[(x, y), …]]; Polygon → [ring, …].
    """
    if len(wkb) < 5:
        raise GeometryProblem("truncated WKB")
    end = "<" if wkb[0] == 1 else ">"
    code = struct.unpack_from(end + "I", wkb, 1)[0]
    pos = 5
    has_z = bool(code & 0x80000000)
    has_m = bool(code & 0x40000000)
    if code & 0x20000000:           # EWKB SRID
        pos += 4
    code &= 0x0FFFFFFF
    if code >= 1000:                # ISO dimension codes
        dim = code // 1000
        has_z = has_z or dim in (1, 3)
        has_m = has_m or dim in (2, 3)
        code %= 1000
    kind = _GEOM_CODES.get(code)
    if kind is None:
        raise GeometryProblem("not a single-part Point/LineString/Polygon (type %d)" % code)
    ndim = 2 + int(has_z) + int(has_m)

    def read_points(n):
        nonlocal pos
        pts = []
        for _ in range(n):
            vals = struct.unpack_from(end + "%dd" % ndim, wkb, pos)
            pos += 8 * ndim
            pts.append((vals[0], vals[1]))
        return pts

    if kind == "Point":
        return kind, [read_points(1)]
    if kind == "LineString":
        n = struct.unpack_from(end + "I", wkb, pos)[0]
        pos += 4
        return kind, [read_points(n)]
    nrings = struct.unpack_from(end + "I", wkb, pos)[0]
    pos += 4
    rings = []
    for _ in range(nrings):
        n = struct.unpack_from(end + "I", wkb, pos)[0]
        pos += 4
        rings.append(read_points(n))
    return kind, rings


def _write_wkb(kind, rings, decimals=None):
    """Canonical encoding: 2D, little endian, optionally rounded."""
    def fix(v):
        if decimals is None:
            return v
        v = round(v, decimals)
        return 0.0 if v == 0 else v          # no "-0.0"

    code = {"Point": 1, "LineString": 2, "Polygon": 3}[kind]
    out = [struct.pack("<BI", 1, code)]
    if kind == "Point":
        x, y = rings[0][0]
        out.append(struct.pack("<2d", fix(x), fix(y)))
    elif kind == "LineString":
        out.append(struct.pack("<I", len(rings[0])))
        for x, y in rings[0]:
            out.append(struct.pack("<2d", fix(x), fix(y)))
    else:
        out.append(struct.pack("<I", len(rings)))
        for ring in rings:
            out.append(struct.pack("<I", len(ring)))
            for x, y in ring:
                out.append(struct.pack("<2d", fix(x), fix(y)))
    return b"".join(out)


def canonical_from_wkb_hex(hexstr, decimals=None):
    """Hex WKB (as sent by the server) → canonical upper-case hex WKB."""
    kind, rings = _read_wkb(bytes.fromhex(hexstr))
    return _write_wkb(kind, rings, decimals).hex().upper()


def wkb_to_gpkg_blob(wkb, srs_id):
    """Bare WKB → GeoPackage geometry blob with an XY envelope in the header."""
    kind, rings = _read_wkb(wkb)
    xs = [x for ring in rings for x, _ in ring]
    ys = [y for ring in rings for _, y in ring]
    header = b"GP" + bytes([0, 0b00000011]) + struct.pack("<i", srs_id)
    return header + struct.pack("<4d", min(xs), max(xs), min(ys), max(ys)) + wkb


def blob_bbox(blob):
    """(minx, maxx, miny, maxy) of a GeoPackage blob, or None if empty."""
    if blob is None or len(blob) < 8 or blob[:2] != b"GP" or blob[3] & 0b00010000:
        return None
    env = (blob[3] >> 1) & 0b111
    if env in (1, 2, 3, 4):
        return struct.unpack_from("<4d" if blob[3] & 1 else ">4d", blob, 8)
    _, rings = _read_wkb(gpkg_blob_to_wkb(blob))
    xs = [x for ring in rings for x, _ in ring]
    ys = [y for ring in rings for _, y in ring]
    return (min(xs), max(xs), min(ys), max(ys)) if xs else None


def canonical_wkb_hex(blob, decimals=None):
    """GeoPackage geometry blob → canonical upper-case hex WKB."""
    kind, rings = _read_wkb(gpkg_blob_to_wkb(blob))
    for ring in rings:
        for x, y in ring:
            if not (math.isfinite(x) and math.isfinite(y)):
                raise GeometryProblem("non-finite coordinate")
    return _write_wkb(kind, rings, decimals).hex().upper()


# ---------------------------------------------------------------------------
# Reading a trench GeoPackage
# ---------------------------------------------------------------------------

def _geom_column(con, table):
    row = con.execute(
        "SELECT column_name FROM gpkg_geometry_columns WHERE table_name = ?",
        (table,)).fetchone()
    return row[0] if row else None


def read_trench(gpkg_path, trench, assign_missing_uuid=False):
    """Read the five plan tables → ({table: [row dict, …]}, [problems]).

    Row: {"uuid", <attributes>, "geom": hex WKB, "_hash_geom": rounded hex}.
    Missing attribute columns (older GeoPackages) are read as None.
    ``assign_missing_uuid`` builds a *deterministic* uuid5 from
    trench/table/fid — only for tests on GeoPackages that predate the
    ``uuid`` column; real migration must write the uuids into the file.
    """
    return read_features(gpkg_path, PLAN_SPEC, trench, assign_missing_uuid)


def read_features(gpkg_path, spec, scope, assign_missing_uuid=False):
    """Read the tables of a spec → ({central table: [row dict, …]}, [problems]).

    `scope` only seeds the deterministic test uuids (the trench, or trench/section).
    Problems name the GeoPackage table.
    """
    tables, problems = {}, []
    con = sqlite3.connect("file:%s?mode=ro" % gpkg_path, uri=True)
    try:
        for central, t, attrs in spec:
            cols = {r[1] for r in con.execute('PRAGMA table_info("%s")' % t)}
            if not cols:
                tables[central] = []
                problems.append((t, None, "table missing"))
                continue
            gcol = _geom_column(con, t)
            sel = ['"fid"', '"%s"' % gcol]
            sel.append('"uuid"' if "uuid" in cols else "NULL")
            sel += ['"%s"' % a if a in cols else "NULL" for a in attrs]
            rows = []
            for rec in con.execute("SELECT %s FROM \"%s\"" % (", ".join(sel), t)):
                fid, blob, uid = rec[0], rec[1], rec[2]
                if not uid:
                    if assign_missing_uuid:
                        uid = str(_uuid.uuid5(_uuid.NAMESPACE_URL,
                                              "atu/%s/%s/%s" % (scope, t, fid)))
                    else:
                        problems.append((t, fid, "missing uuid"))
                        continue
                try:
                    geom = canonical_wkb_hex(blob)
                    ghash = canonical_wkb_hex(blob, COORD_DECIMALS)
                except GeometryProblem as e:
                    problems.append((t, fid, str(e)))
                    continue
                row = {"uuid": str(uid).lower(), "geom": geom, "_hash_geom": ghash}
                for a, v in zip(attrs, rec[3:]):
                    row[a] = v
                rows.append(row)
            tables[central] = rows
    finally:
        con.close()
    return tables, problems


# ---------------------------------------------------------------------------
# Payload and fingerprint
# ---------------------------------------------------------------------------

def build_payload(tables, spec=PLAN_SPEC):
    """The JSON-able payload for gis.publish_trench / publish_section (no private keys)."""
    return {c: [{k: v for k, v in r.items() if not k.startswith("_")}
                for r in tables[c]] for c, _, _ in spec}


def _norm(v):
    if isinstance(v, float):
        return repr(v)
    return v


def fingerprint(tables, spec=PLAN_SPEC):
    """sha256 of a canonical JSON: fixed table order, rows by uuid, sorted keys,
    geometries rounded to COORD_DECIMALS."""
    h = hashlib.sha256()
    for t in [c for c, _, _ in spec]:
        rows = []
        for r in sorted(tables[t], key=lambda r: r["uuid"]):
            d = {k: _norm(v) for k, v in r.items() if k not in ("geom", "_hash_geom")}
            d["geom"] = r.get("_hash_geom") or r["geom"]
            rows.append(d)
        h.update(json.dumps([t, rows], sort_keys=True, ensure_ascii=False,
                            separators=(",", ":")).encode("utf-8"))
    return "sha256:" + h.hexdigest()
