# -*- coding: utf-8 -*-
"""
Central repository — sections (PROTOTYPE).

A section is a synchronisation unit of its own, keyed by ``(trench, section)``: it has its
own GeoPackage (see sections.py), revision, fingerprint and soft lock, and is published and
downloaded independently of the trench plan. The server side is ``gis.publish_section``,
``gis.download_section``, ``gis.section_status``, ``gis.take_section`` and
``gis.release_section`` (sql/gis_schema.sql, script revision 5); this module is the client,
mirroring central.py and reusing its transport, error mapping and bookkeeping keys.

The section name is a strong identifier and is checked on both sides. A section that was
never published is registered by its first publish or lock; its trench must exist centrally.

Logic only: QGIS is imported lazily.
"""

from __future__ import annotations

import json
import re
import secrets
from datetime import datetime, timezone

from . import central, central_payload as cp
from .central import CentralError, _call, _q, execute_sql
from .central_payload import SECTION_SPEC

ID_COLUMNS = ("trench", "section")
# Local tables whose blank identity fields prepare_section() fills.
_SECTION_TABLES = [local for _, local, _ in SECTION_SPEC]


def identity(gpkg_path: str) -> tuple[str, str]:
    """(trench, section) of a section GeoPackage; CentralError if it is not one."""
    from . import sections
    info = sections.section_info(gpkg_path)
    if info is None:
        raise CentralError("This GeoPackage is not a section of a trench (no trench/section "
                           "in its settings).", "ATU_NOT_A_SECTION")
    return info


# ---------------------------------------------------------------------------
# Status and soft lock
# ---------------------------------------------------------------------------

def section_status(trench: str, section: str, connection_name: str) -> dict:
    """Central state of a section: registered?, revision, lock, versions, name pattern."""
    return _call(connection_name, "gis.section_status(%s, %s)" % (_q(trench), _q(section)))


def take_section(trench: str, section: str, connection_name: str,
                 force: bool = False, note: str | None = None) -> dict:
    """Take the soft lock (registers a new section). Held by someone else → ATU_SECTION_LOCKED."""
    return _call(connection_name, "gis.take_section(%s, %s, %s, %s)" % (
        _q(trench), _q(section), "true" if force else "false", _q(note) if note else "NULL"))


def release_section(trench: str, section: str, connection_name: str, force: bool = False) -> dict:
    return _call(connection_name, "gis.release_section(%s, %s, %s)" % (
        _q(trench), _q(section), "true" if force else "false"))


# ---------------------------------------------------------------------------
# Local preparation and state
# ---------------------------------------------------------------------------

def prepare_section(gpkg_path: str) -> dict:
    """Fill the blank uuid / trench / section of a section GeoPackage → {table: n filled}.

    Features drawn by hand before the layer defaults existed (or imported) have none.
    Only blank fields are written, so it is safe to repeat; it never changes a value.
    """
    from . import central_apply
    trench, section = identity(gpkg_path)
    filled = {}
    con = central_apply.connect(gpkg_path)
    try:
        con.execute("BEGIN IMMEDIATE")
        for table in _SECTION_TABLES:
            cols = {r[1] for r in con.execute('PRAGMA table_info("%s")' % table)}
            n = 0
            if "uuid" in cols:
                from . import sections
                for (fid,) in con.execute(
                        'SELECT fid FROM "%s" WHERE uuid IS NULL OR trim(uuid) = \'\'' % table).fetchall():
                    con.execute('UPDATE "%s" SET uuid = ? WHERE fid = ?' % table,
                                (sections.new_uuid(), fid))
                    n += 1
            for col, value in (("trench", trench), ("section", section)):
                if col in cols:
                    n += con.execute(
                        'UPDATE "%s" SET "%s" = ? WHERE "%s" IS NULL OR trim("%s") = \'\'' % (
                            table, col, col, col), (value,)).rowcount
            if n:
                filled[table] = n
        con.execute("COMMIT")
    except Exception:
        try:
            con.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        con.close()
    return filled


def local_state(gpkg_path: str) -> dict:
    """base revision / fingerprint / last publish of a section GeoPackage, and the dirty flag."""
    from .deploy import read_all_settings
    trench, section = identity(gpkg_path)
    s = read_all_settings(gpkg_path)
    tables, _ = cp.read_features(gpkg_path, SECTION_SPEC, "%s/%s" % (trench, section))
    fp = cp.fingerprint(tables, SECTION_SPEC)
    return {
        "trench": trench, "section": section,
        "base_revision": int(s.get(central.S_BASE_REV) or 0),
        "base_fingerprint": s.get(central.S_BASE_FP),
        "last_publish_at": s.get(central.S_LAST_PUBLISH),
        "dirty": fp != s.get(central.S_BASE_FP),
        "fingerprint": fp,
        "n_features": sum(len(v) for v in tables.values()),
    }


# ---------------------------------------------------------------------------
# Publish
# ---------------------------------------------------------------------------

def build_call(trench, section, base_revision, fingerprint, schema_version, payload,
               force=False, client=None) -> str:
    """The single SQL statement. The JSON goes in a random dollar-quote."""
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    while True:
        tag = "atu_" + secrets.token_hex(6)
        if tag not in body:
            break
    cl = json.dumps(client or {}, separators=(",", ":"))
    return ("SELECT gis.publish_section(%s, %s, %d, %s, %s, $%s$%s$%s$::jsonb, %s, %s::jsonb)::text;"
            % (_q(trench), _q(section), int(base_revision), _q(fingerprint), _q(schema_version),
               tag, body, tag, "true" if force else "false", _q(cl)))


def publish_section(gpkg_path: str, connection_name: str, force: bool = False,
                    accept_new_server: bool = False) -> dict:
    """Prepare → pre-checks → payload → one server call → local bookkeeping.

    Raises CentralError (message ready for the user); nothing is recorded in the
    GeoPackage unless the server confirmed the publication. Pre-check problems are
    raised as ATU_PRECHECK with the list in `detail["problems"]`.
    """
    from . import central_precheck
    from .deploy import read_setting, write_setting, _plugin_version

    trench, section = identity(gpkg_path)
    server = central.check_server(gpkg_path, connection_name, accept_new_server)
    status = section_status(trench, section, connection_name)   # unknown trench → clear error
    pattern = status.get("sec_pattern")
    if pattern and not status.get("registered") and not _fullmatch(pattern, section):
        raise CentralError(central.MESSAGES["ATU_SECTION_PATTERN"].format(
            section=section, trench=trench, pattern=pattern), "ATU_SECTION_PATTERN")

    prepare_section(gpkg_path)
    problems = central_precheck.check_section(gpkg_path, trench, section)
    if problems:
        raise CentralError("%d problem(s) must be fixed before publishing:\n%s" % (
            len(problems), "\n".join(central_precheck.format_problems(problems, 15))),
            "ATU_PRECHECK", {"problems": problems})

    tables, read_problems = cp.read_features(gpkg_path, SECTION_SPEC, "%s/%s" % (trench, section))
    if read_problems:
        raise CentralError("Cannot read the GeoPackage: %s" % (read_problems[0],))
    fp = cp.fingerprint(tables, SECTION_SPEC)
    base = int(read_setting(gpkg_path, central.S_BASE_REV) or 0)
    schema_version = read_setting(gpkg_path, "template_version") or "unknown"

    try:
        from qgis.core import Qgis
        qgis_version = Qgis.version()
    except Exception:
        qgis_version = None
    client = {"plugin": _plugin_version(), "qgis": qgis_version}

    sql = build_call(trench, section, base, fp, schema_version,
                     cp.build_payload(tables, SECTION_SPEC), force=force, client=client)
    rows = execute_sql(connection_name, sql)
    try:
        result = json.loads(rows[0][0])
    except Exception:
        raise CentralError("Unexpected answer from the server: %r" % (rows,))

    write_setting(gpkg_path, central.S_SERVER, server)
    write_setting(gpkg_path, central.S_BASE_REV, str(result["revision"]))
    write_setting(gpkg_path, central.S_BASE_FP, fp)
    write_setting(gpkg_path, central.S_LAST_PUBLISH,
                  datetime.now(timezone.utc).isoformat(timespec="seconds"))
    result["fingerprint"] = fp
    result["n_features"] = sum(len(v) for v in tables.values())
    return result


def _fullmatch(pattern: str, text: str) -> bool:
    try:
        return re.fullmatch(pattern, text) is not None
    except re.error:
        return True            # PostgreSQL syntax Python does not read: the server decides


def summarize_counts(result: dict) -> str:
    return central.summarize_counts(result).replace("the trench is", "the section is")


# ---------------------------------------------------------------------------
# Download
# ---------------------------------------------------------------------------

def download_section(gpkg_path: str, connection_name: str, force: bool = False,
                     accept_new_server: bool = False) -> dict:
    """Bring the central copy of the section into its GeoPackage.

    Refuses (ATU_LOCAL_DIRTY) when the GeoPackage has unpublished changes, unless `force`.
    A backup is made before anything is written; the write is one transaction.
    Same result shape as central.download_trench.
    """
    from . import central_apply
    from .deploy import read_setting, write_setting

    trench, section = identity(gpkg_path)
    server = central.check_server(gpkg_path, connection_name, accept_new_server)
    missing = central_apply.missing_columns(gpkg_path, SECTION_SPEC, ID_COLUMNS)
    if missing:
        raise CentralError("This GeoPackage lacks %s: run Sync from template (or recreate the "
                           "section from the current template)." % ", ".join(missing[:6]),
                           "ATU_NOT_PREPARED")

    state = local_state(gpkg_path)
    if state["base_fingerprint"] is None and state["n_features"] == 0:
        state["dirty"] = False          # a freshly created, still empty section
    if state["dirty"] and not force:
        raise CentralError(central.MESSAGES["ATU_LOCAL_DIRTY"], "ATU_LOCAL_DIRTY", state)

    schema_version = read_setting(gpkg_path, "template_version") or "unknown"
    rows = execute_sql(connection_name, "SELECT gis.download_section(%s, %s, %s)::text;" %
                       (_q(trench), _q(section), _q(schema_version)))
    try:
        remote = json.loads(rows[0][0])
        tables = remote["tables"]
        for central_name, _, _ in SECTION_SPEC:
            if not isinstance(tables.get(central_name), list):
                raise ValueError(central_name)
    except Exception:
        raise CentralError("Unexpected answer from the server.")

    revision = int(remote["revision"])
    base = int(read_setting(gpkg_path, central.S_BASE_REV) or 0)
    if not state["dirty"] and revision == base:
        write_setting(gpkg_path, central.S_SERVER, server)
        return {"changed": False, "revision": revision, "backup": None,
                "counts": {}, "published_by": remote.get("published_by"),
                "published_at": remote.get("published_at"), "fingerprint": state["fingerprint"],
                "fingerprint_matches": True}

    local_tables, _ = cp.read_features(gpkg_path, SECTION_SPEC, "%s/%s" % (trench, section))
    backup = central.backup_geopackage(gpkg_path)
    try:
        counts = central_apply.apply_download(
            gpkg_path, trench, tables, local_tables, SECTION_SPEC,
            {"trench": trench, "section": section})
    except Exception as e:
        raise CentralError("Download failed, the GeoPackage was not changed (%s). Backup: %s" % (e, backup))

    new_tables, problems = cp.read_features(gpkg_path, SECTION_SPEC, "%s/%s" % (trench, section))
    fp = cp.fingerprint(new_tables, SECTION_SPEC)
    write_setting(gpkg_path, central.S_SERVER, server)
    write_setting(gpkg_path, central.S_BASE_REV, str(revision))
    write_setting(gpkg_path, central.S_BASE_FP, fp)
    write_setting(gpkg_path, central.S_LAST_DOWNLOAD,
                  datetime.now(timezone.utc).isoformat(timespec="seconds"))
    return {"changed": True, "revision": revision, "counts": counts, "backup": backup,
            "fingerprint": fp, "fingerprint_matches": fp == remote.get("fingerprint"),
            "published_by": remote.get("published_by"), "published_at": remote.get("published_at"),
            "problems": problems}


summarize_download = central.summarize_download
