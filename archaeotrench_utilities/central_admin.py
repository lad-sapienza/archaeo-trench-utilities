# -*- coding: utf-8 -*-
"""
Central repository — set-up by an administrator (PROTOTYPE).

Installs or updates the `gis` schema on the PostgreSQL/PostGIS server through the
saved QGIS connection, and registers trenches. The bundled script
(sql/gis_schema.sql) only creates what is missing or replaces functions: it never
drops anything and never touches other schemas (e.g. the BraDypUS tables).

Logic only: QGIS is imported lazily (through central.execute_sql).
"""

from __future__ import annotations

import re
from pathlib import Path

from . import central

SCRIPT = Path(__file__).with_name("sql") / "gis_schema.sql"


def bundled_script() -> str:
    return SCRIPT.read_text(encoding="utf-8")


def bundled_revision() -> str:
    """The script_revision written in the header of the bundled script."""
    m = re.search(r"^--\s*script_revision:\s*(\S+)", bundled_script(), re.M)
    return m.group(1) if m else "?"


def template_version(project_type: str = "plan") -> str | None:
    """template_version of the local template (what gis.meta.schema_version must equal)."""
    from . import git_manager, schema
    path = git_manager.get_template_dir(project_type) / "schema.sql"
    return schema.get_template_version(str(path)) if path.exists() else None


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

def repository_state(connection_name: str) -> dict:
    """What is on the server: installed?, schema_version, script_revision, trenches.

    Never raises for a missing schema (installed=False); other failures propagate.
    """
    state = {"installed": False, "schema_version": None, "script_revision": None,
             "template_commit": None, "trenches": [], "user": None,
             "bundled_revision": bundled_revision()}
    state["user"] = central.execute_sql(connection_name, "SELECT current_user")[0][0]
    try:
        meta = central.central_meta(connection_name)
    except central.CentralError as e:
        if e.code == "ATU_NO_SCHEMA":
            return state
        raise
    state.update(installed=True, schema_version=meta.get("schema_version"),
                 script_revision=meta.get("script_revision"),
                 template_commit=meta.get("template_commit"))
    rows = central.execute_sql(connection_name, """
        SELECT t.trench, coalesce(t.site, ''), coalesce(t.ctx_pattern, ''), coalesce(r.revision, 0),
               coalesce(l.held_by, '')
          FROM gis.trenches t
          LEFT JOIN gis.trench_revisions r USING (trench)
          LEFT JOIN gis.trench_locks l USING (trench)
         ORDER BY t.trench""")
    state["trenches"] = [{"trench": r[0], "site": r[1], "ctx_pattern": r[2],
                          "revision": int(r[3]), "lock": r[4]} for r in rows]
    return state


def needs_update(state: dict) -> bool:
    return (not state["installed"] or state["script_revision"] != state["bundled_revision"])


# ---------------------------------------------------------------------------
# Install / update
# ---------------------------------------------------------------------------

def install(connection_name: str, schema_version: str, template_commit: str | None = None) -> dict:
    """Create or update the schema, then record the template version it follows.

    Runs the whole script in one call (the server executes it as one implicit
    transaction: it either completes or changes nothing), then writes
    `schema_version` (and `template_commit` if given) into gis.meta.
    Raises CentralError; a refused permission is reported as such.
    """
    if not schema_version:
        raise central.CentralError("The template version is unknown: set up the template first "
                                   "(Template repository…).")
    before = repository_state(connection_name)
    try:
        central.execute_sql(connection_name, bundled_script())
    except central.CentralError as e:
        if e.code == "ATU_PERMISSION":
            raise central.CentralError(
                "Your PostgreSQL role (%s) is not allowed to install the central repository: it "
                "needs the CREATE privilege on the database (and PostGIS must already be installed "
                "there, or the role must be allowed to create it). Ask the server administrator."
                % before["user"], "ATU_PERMISSION")
        raise
    q = central._q
    stmt = ("INSERT INTO gis.meta (key, value) VALUES ('schema_version', %s) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value" % q(schema_version))
    if template_commit:
        stmt += ("; INSERT INTO gis.meta (key, value) VALUES ('template_commit', %s) "
                 "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value" % q(template_commit))
    central.execute_sql(connection_name, stmt)
    after = repository_state(connection_name)
    return {"first_install": not before["installed"],
            "old_schema_version": before["schema_version"], "state": after}


# ---------------------------------------------------------------------------
# Trenches
# ---------------------------------------------------------------------------

def register_trench(connection_name: str, trench: str, site: str = "", ctx_pattern: str = "",
                    label: str = "") -> dict:
    """Register a trench, or update its site / numbering pattern / label.

    The numbering pattern is a POSIX regular expression matched against the whole
    context number; it is tested on the server before being saved.
    """
    trench = (trench or "").strip()
    if not trench:
        raise central.CentralError("The trench code is empty.")
    site, ctx_pattern, label = (site or "").strip(), (ctx_pattern or "").strip(), (label or "").strip()
    q = central._q
    if ctx_pattern:
        try:
            central.execute_sql(connection_name, "SELECT 'x' ~ %s" % q("^(" + ctx_pattern + ")$"))
        except central.CentralError as e:
            raise central.CentralError("The numbering pattern is not a valid regular expression: %s"
                                       % e)
    nul = lambda v: q(v) if v else "NULL"
    existed = bool(central.execute_sql(
        connection_name, "SELECT 1 FROM gis.trenches WHERE trench = %s" % q(trench)))
    central.execute_sql(connection_name, (
        "INSERT INTO gis.trenches (trench, label, site, ctx_pattern) VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (trench) DO UPDATE SET label = EXCLUDED.label, site = EXCLUDED.site, "
        "ctx_pattern = EXCLUDED.ctx_pattern" % (q(trench), nul(label), nul(site), nul(ctx_pattern))))
    return {"trench": trench, "updated": existed}
