# -*- coding: utf-8 -*-
"""
Central repository — local pre-checks before publishing (PROTOTYPE).

Fail fast, without network: every problem the central database would refuse
(invalid or multipart geometry, missing/duplicate uuid, empty context,
foreign trench) is found here and listed per feature, so it can be fixed in
the field. The database stays the authority; this is the same rule set run
locally. QGIS is imported lazily (QGIS 3.16 → 4.x, no Qt enums used).
"""

from .central_payload import SECTION_SPEC, TABLE_ORDER

# Tables whose `context` must not be empty.
CONTEXT_REQUIRED = ("contexts", "detail", "elev_change", "elevations")

# Problem codes (stable; the UI maps them to messages).
INVALID_GEOMETRY = "invalid_geometry"
MULTIPART = "multipart"
EMPTY_GEOMETRY = "empty_geometry"
MISSING_UUID = "missing_uuid"
DUPLICATE_UUID = "duplicate_uuid"
EMPTY_CONTEXT = "empty_context"
FOREIGN_TRENCH = "foreign_trench"
MISSING_TABLE = "missing_table"
CONTEXT_PATTERN = "context_pattern"
CONTEXT_OTHER_TRENCH = "context_other_trench"
FOREIGN_SECTION = "foreign_section"


def _validity_reason(geom):
    """Human-readable reason for an invalid geometry ('' if unavailable)."""
    try:
        errs = geom.validateGeometry()
        if errs:
            e = errs[0]
            where = e.where()
            return "%s at %.2f, %.2f" % (e.what(), where.x(), where.y())
    except Exception:
        pass
    return ""


def local_contexts(gpkg_path):
    """Distinct non-empty context numbers of the GeoPackage (contexts, detail, elev_change, elevations)."""
    from qgis.core import QgsVectorLayer, NULL
    out = set()
    for table in CONTEXT_REQUIRED:
        layer = QgsVectorLayer("%s|layername=%s" % (gpkg_path, table), table, "ogr")
        if not layer.isValid() or layer.fields().indexOf("context") < 0:
            continue
        for feat in layer.getFeatures():
            v = feat["context"]
            if v not in (None, NULL) and str(v).strip():
                out.add(str(v).strip())
    return out


def check_geopackage(gpkg_path, trench, ctx_pattern=None, foreign_contexts=None):
    """Return a list of problems: dicts {table, fid, context, code, detail}.

    `ctx_pattern` (the trench's central regex, matched in full) adds a
    CONTEXT_PATTERN problem for every context that does not follow it.

    `foreign_contexts` ({context: other trench}, from the server) adds a
    CONTEXT_OTHER_TRENCH problem for every row whose number belongs to another trench.

    An empty list means the GeoPackage can be sent. Reads the file through the
    QGIS OGR provider and never keeps layer references.
    """
    import re
    from qgis.core import QgsVectorLayer, NULL

    problems = []
    pattern = None
    if ctx_pattern:
        try:
            pattern = re.compile(ctx_pattern)
        except re.error:
            pattern = None          # PostgreSQL syntax Python does not read: the server decides

    def add(table, fid, context, code, detail=""):
        problems.append({"table": table, "fid": fid, "context": context,
                         "code": code, "detail": detail})

    for table in TABLE_ORDER:
        layer = QgsVectorLayer("%s|layername=%s" % (gpkg_path, table), table, "ogr")
        if not layer.isValid():
            add(table, None, None, MISSING_TABLE)
            continue
        names = {f.name() for f in layer.fields()}
        seen = {}
        for feat in layer.getFeatures():
            ctx = feat["context"] if "context" in names else None
            ctx = None if ctx in (None, NULL) else str(ctx).strip()
            fid = feat.id()

            uid = feat["uuid"] if "uuid" in names else None
            if uid in (None, NULL) or not str(uid).strip():
                add(table, fid, ctx, MISSING_UUID)
            else:
                uid = str(uid).strip().lower()
                if uid in seen:
                    add(table, fid, ctx, DUPLICATE_UUID,
                        "same uuid as feature %s" % seen[uid])
                seen.setdefault(uid, fid)

            if table in CONTEXT_REQUIRED and not ctx:
                add(table, fid, ctx, EMPTY_CONTEXT)
            elif pattern and table in CONTEXT_REQUIRED and not pattern.fullmatch(ctx):
                add(table, fid, ctx, CONTEXT_PATTERN, "expected %s" % ctx_pattern)
            elif foreign_contexts and table in CONTEXT_REQUIRED and ctx in foreign_contexts:
                add(table, fid, ctx, CONTEXT_OTHER_TRENCH, "belongs to trench %s" % foreign_contexts[ctx])

            if "trench" in names:
                tr = feat["trench"]
                if tr not in (None, NULL) and str(tr).strip() and str(tr).strip() != trench:
                    add(table, fid, ctx, FOREIGN_TRENCH, str(tr).strip())

            bad = geometry_problem(feat.geometry())
            if bad:
                add(table, fid, ctx, *bad)
    return problems


def geometry_problem(geom):
    """(code, detail) when a geometry cannot be published, else None."""
    if geom is None or geom.isNull() or geom.isEmpty():
        return (EMPTY_GEOMETRY, "")
    if geom.isMultipart():
        return (MULTIPART, "%d parts" % len(geom.asGeometryCollection()))
    if not geom.isGeosValid():
        return (INVALID_GEOMETRY, _validity_reason(geom))
    return None


def check_section(gpkg_path, trench, section):
    """Problems that would stop a section from being published: dicts
    {table, fid, context, code, detail}, like check_geopackage.

    A section has no numbering rules: `context` is only a label. The checks are
    the geometry ones, missing/duplicate uuid, and rows of another trench/section.
    """
    from qgis.core import QgsVectorLayer, NULL

    problems = []

    def add(table, fid, context, code, detail=""):
        problems.append({"table": table, "fid": fid, "context": context,
                         "code": code, "detail": detail})

    for _, table, _attrs in SECTION_SPEC:
        layer = QgsVectorLayer("%s|layername=%s" % (gpkg_path, table), table, "ogr")
        if not layer.isValid():
            add(table, None, None, MISSING_TABLE)
            continue
        names = {f.name() for f in layer.fields()}
        seen = {}
        for feat in layer.getFeatures():
            fid = feat.id()
            ctx = feat["context"] if "context" in names else None
            ctx = None if ctx in (None, NULL) else str(ctx).strip()

            uid = feat["uuid"] if "uuid" in names else None
            if uid in (None, NULL) or not str(uid).strip():
                add(table, fid, ctx, MISSING_UUID)
            else:
                uid = str(uid).strip().lower()
                if uid in seen:
                    add(table, fid, ctx, DUPLICATE_UUID, "same uuid as feature %s" % seen[uid])
                seen.setdefault(uid, fid)

            for column, code, expected in (("trench", FOREIGN_TRENCH, trench),
                                           ("section", FOREIGN_SECTION, section)):
                if column in names:
                    v = feat[column]
                    if v not in (None, NULL) and str(v).strip() and str(v).strip() != expected:
                        add(table, fid, ctx, code, str(v).strip())

            bad = geometry_problem(feat.geometry())
            if bad:
                add(table, fid, ctx, *bad)
    return problems


def format_problems(problems, limit=50):
    """One line per problem, for a message box or a log."""
    labels = {
        INVALID_GEOMETRY: "invalid geometry", MULTIPART: "multipart geometry",
        EMPTY_GEOMETRY: "empty geometry", MISSING_UUID: "missing uuid",
        DUPLICATE_UUID: "duplicate uuid", EMPTY_CONTEXT: "empty context",
        FOREIGN_TRENCH: "belongs to another trench", MISSING_TABLE: "layer missing",
        CONTEXT_PATTERN: "context number does not follow the trench numbering",
        CONTEXT_OTHER_TRENCH: "context number already used in another trench",
        FOREIGN_SECTION: "belongs to another section",
    }
    lines = []
    for p in problems[:limit]:
        who = "%s, context %s" % (p["table"], p["context"] or "—")
        if p["fid"] is not None:
            who += ", fid %s" % p["fid"]
        lines.append("%s: %s%s" % (who, labels.get(p["code"], p["code"]),
                                   (" (%s)" % p["detail"]) if p["detail"] else ""))
    if len(problems) > limit:
        lines.append("… and %d more" % (len(problems) - limit))
    return lines
