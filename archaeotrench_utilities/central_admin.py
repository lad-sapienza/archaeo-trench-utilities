# -*- coding: utf-8 -*-
"""
Central repository — set-up by an administrator (PROTOTYPE).

Installs or updates the central repository **inside the schema `gis`**, through the saved
QGIS connection, and registers trenches. The schema and PostGIS are provided by the server
set-up (e.g. bdus-ops `bdus app gis <instance> <app> --write`): the plugin never creates a
schema or an extension, it checks they are there and that the role may create objects in the
schema, and refuses with a precise message otherwise. The bundled script (sql/gis_schema.sql)
only creates what is missing or replaces functions: it never drops anything and never touches
other schemas (e.g. the BraDypUS tables).

Logic only: QGIS is imported lazily (through central.execute_sql).
"""

from __future__ import annotations

import re
from pathlib import Path

from . import central

SCRIPT = Path(__file__).with_name("sql") / "gis_schema.sql"
SCHEMA = "gis"                      # fixed: the schema the server set-up provides
HOW_TO_PROVISION = "(with bdus-ops: bdus app gis <instance> <app> --write)"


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
# Scope of action — defined in advance and enforced before anything is sent
# ---------------------------------------------------------------------------
#
# On the server the plugin works ONLY inside the schema `gis`:
#   * it never creates schemas, extensions, roles, databases or tablespaces;
#   * it never grants or revokes privileges and never changes default privileges;
#   * it never reads or writes objects of other schemas (BraDypUS tables, public…);
#   * it creates/replaces/alters only objects named `gis.<name>`, plus a temporary staging
#     table inside a transaction, and recreates its own triggers on `gis` tables.
# `scope_violations()` checks the bundled script against these rules; install() refuses to
# run a script that breaks them, and a test runs the same check on the shipped file.

_FORBIDDEN = re.compile(
    r"\b(?:CREATE|ALTER|DROP)\s+(?:OR\s+REPLACE\s+)?(?:EXTENSION|SCHEMA|ROLE|USER|GROUP|DATABASE|"
    r"TABLESPACE|LANGUAGE|PUBLICATION|SUBSCRIPTION|EVENT\s+TRIGGER|SERVER|FOREIGN|SYSTEM|"
    r"DEFAULT\s+PRIVILEGES|POLICY|OWNED)\b|\b(?:GRANT|REVOKE|TRUNCATE|VACUUM|REINDEX|CLUSTER|"
    r"SECURITY\s+DEFINER)\b|\bSET\s+(?:LOCAL\s+)?(?:SESSION\s+AUTHORIZATION|ROLE|search_path)\b|"
    r"\b(?:COPY|LOAD|LISTEN|NOTIFY)\b\s", re.I)

# write targets that must be gis-qualified (or the temporary staging table)
_TARGET = re.compile(
    r"\b(?<!ON )(?<!DO )(?<!FOR )(?<!OR )(?P<verb>INSERT\s+INTO|UPDATE|DELETE\s+FROM|ALTER\s+TABLE(?:\s+IF\s+EXISTS)?|"
    r"CREATE\s+(?:TEMP\s+|TEMPORARY\s+)?TABLE(?:\s+IF\s+NOT\s+EXISTS)?|"
    r"CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION|CREATE\s+(?:OR\s+REPLACE\s+)?VIEW|"
    r"CREATE\s+(?:UNIQUE\s+)?INDEX(?:\s+IF\s+NOT\s+EXISTS)?\s+\S+\s+ON|"
    r"CREATE\s+TRIGGER\s+\S+\s+(?:BEFORE|AFTER)\s+[\w\s]+?\s+ON|"
    r"DROP\s+TRIGGER(?:\s+IF\s+EXISTS)?\s+\S+\s+ON|DROP\s+TABLE(?:\s+IF\s+EXISTS)?|"
    r"DROP\s+FUNCTION(?:\s+IF\s+EXISTS)?|COMMENT\s+ON\s+\w+)\s+(?:ONLY\s+)?(?P<name>[\w.\"%$]+)", re.I)


def scope_violations(sql: str) -> list[str]:
    """Statements of `sql` that go beyond the declared scope (empty list = in scope)."""
    text = re.sub(r"\s+", " ", re.sub(r"--[^\n]*", "", sql))  # no comments, single spaces
    bad = [m.group(0).strip() for m in _FORBIDDEN.finditer(text)]
    for m in _TARGET.finditer(text):
        name = m.group("name").strip('"')
        low = name.lower()
        if low.startswith("gis."):
            continue
        if low in ("_atu_stg", "pg_temp._atu_stg") and re.search(r"TEMP|TABLE|INSERT|UPDATE|DELETE|DROP", m.group("verb"), re.I):
            continue                                            # the transaction-local staging table
        bad.append("%s %s" % (re.sub(r"\s+", " ", m.group("verb")), name))
    # other schemas must not be referenced by name (information_schema / pg_catalog are read only)
    for m in re.finditer(r"\b(public|bdus\w*|pg_temp)\.", text, re.I):
        if m.group(1).lower() != "pg_temp":
            bad.append("reference to schema %s" % m.group(1))
    return bad


# ---------------------------------------------------------------------------
# Preconditions: PostGIS, the schema `gis`, the right to create objects in it
# ---------------------------------------------------------------------------

def preflight(connection_name: str) -> dict:
    """Facts about the server, read only: role, database, PostGIS version (or None),
    whether schema gis exists and whether the role has USAGE / CREATE on it."""
    row = central.execute_sql(connection_name, """
        SELECT current_user, current_database(),
               (SELECT extversion FROM pg_extension WHERE extname = 'postgis'),
               EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'gis'),
               CASE WHEN EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'gis')
                    THEN has_schema_privilege(current_user, 'gis', 'USAGE') END,
               CASE WHEN EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'gis')
                    THEN has_schema_privilege(current_user, 'gis', 'CREATE') END""")[0]

    def b(v):
        return v is True or str(v).lower() in ("t", "true", "1")
    env = {"user": row[0], "database": row[1],
           "postgis": row[2] if row[2] not in (None, "") and str(row[2]) != "NULL" else None,
           "schema_exists": b(row[3]), "usage": b(row[4]), "create": b(row[5])}
    env["ready"] = bool(env["postgis"] and env["schema_exists"] and env["usage"] and env["create"])
    return env


def problem_message(env: dict) -> tuple[str, str] | None:
    """(code, message) for the first unmet precondition, or None when all are met."""
    db, user = env["database"], env["user"]
    if not env["postgis"]:
        return ("ATU_NO_POSTGIS",
                "PostGIS is not installed in the database '%s'. The central repository needs it, "
                "and the plugin does not install extensions: the server administrator must %s."
                % (db, HOW_TO_PROVISION))
    if not env["schema_exists"]:
        return ("ATU_NO_GIS_SCHEMA",
                "The schema '%s' does not exist in the database '%s'. The central repository works "
                "inside it and the plugin does not create schemas: the server set-up must provide it %s."
                % (SCHEMA, db, HOW_TO_PROVISION))
    if not (env["usage"] and env["create"]):
        return ("ATU_NO_CREATE",
                "Your PostgreSQL role (%s) cannot create tables and functions in the schema '%s' of "
                "'%s'. The server administrator must run:\n\n  GRANT USAGE, CREATE ON SCHEMA %s TO %s;"
                "\n\n%s creates a role with these rights."
                % (user, SCHEMA, db, SCHEMA, user, "bdus-ops (bdus app gis <instance> <app> --write)"))
    return None


def check_ready(connection_name: str, probe: bool = True) -> dict:
    """Raise CentralError (ATU_NO_POSTGIS / ATU_NO_GIS_SCHEMA / ATU_NO_CREATE) unless the
    server can host the repository. With `probe`, really creates and drops a table and a
    function in the schema (nothing is left behind) — privilege flags alone can miss quotas
    or event triggers."""
    env = preflight(connection_name)
    problem = problem_message(env)
    if problem:
        raise central.CentralError(problem[1], problem[0])
    if probe:
        try:
            central.execute_sql(connection_name, (
                "DROP TABLE IF EXISTS gis._atu_probe; "
                "CREATE TABLE gis._atu_probe (id integer); "
                "CREATE FUNCTION gis._atu_probe_f() RETURNS integer LANGUAGE sql AS 'SELECT 1'; "
                "DROP FUNCTION gis._atu_probe_f(); DROP TABLE gis._atu_probe"))
        except central.CentralError as e:
            env["create"] = False
            raise central.CentralError(problem_message(env)[1] if e.code == "ATU_PERMISSION"
                                       else "The probe in schema 'gis' failed: %s" % e,
                                       "ATU_NO_CREATE" if e.code == "ATU_PERMISSION" else e.code)
    return env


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
    state["env"] = preflight(connection_name)
    state["user"] = state["env"]["user"]
    state["problem"] = problem_message(state["env"])
    if not (state["env"]["schema_exists"] and state["env"]["usage"]):
        return state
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
                          "revision": int(r[3]), "lock": r[4], "sec_pattern": "", "sections": 0}
                         for r in rows]
    try:
        rev = int(state["script_revision"] or 0)
    except ValueError:
        rev = 0
    if rev >= 5:                 # servers installed before script revision 5 have no sections
        extra = {r[0]: (r[1], int(r[2])) for r in central.execute_sql(connection_name, """
            SELECT t.trench, coalesce(t.sec_pattern, ''),
                   (SELECT count(*) FROM gis.sections s WHERE s.trench = t.trench)
              FROM gis.trenches t""")}
        for t in state["trenches"]:
            t["sec_pattern"], t["sections"] = extra.get(t["trench"], ("", 0))
    return state


def needs_update(state: dict) -> bool:
    return (not state["installed"] or state["script_revision"] != state["bundled_revision"])


# ---------------------------------------------------------------------------
# Install / update
# ---------------------------------------------------------------------------

def install(connection_name: str, schema_version: str, template_commit: str | None = None,
            section_schema_version: str | None = None) -> dict:
    """Create or update the schema, then record the template version it follows.

    Runs the whole script in one call (the server executes it as one implicit
    transaction: it either completes or changes nothing), then writes
    `schema_version` (and `template_commit`, `section_schema_version` if given) into gis.meta.
    `section_schema_version` is the section template's version: sections are refused
    while it differs from the one a GeoPackage was built with.
    Raises CentralError; a refused permission is reported as such.
    """
    if not schema_version:
        raise central.CentralError("The template version is unknown: set up the template first "
                                   "(Template repository…).")
    script = bundled_script()
    out = scope_violations(script)
    if out:
        raise central.CentralError("The bundled script goes beyond the declared scope (only objects "
                                   "inside schema gis) and was not sent: %s" % "; ".join(out[:3]),
                                   "ATU_OUT_OF_SCOPE")
    check_ready(connection_name)                     # PostGIS, schema gis, right to create objects
    before = repository_state(connection_name)
    try:
        central.execute_sql(connection_name, script)
    except central.CentralError as e:
        if e.code == "ATU_PERMISSION":
            raise central.CentralError(
                "Your PostgreSQL role (%s) is not allowed to change an existing object of the central "
                "repository, most likely because it was installed by another role. Run the update with "
                "the role that installed it, or ask the administrator to transfer the objects to this "
                "role (ALTER ... OWNER TO %s)." % (before["user"], before["user"]), "ATU_PERMISSION")
        raise
    q = central._q
    stmt = ("INSERT INTO gis.meta (key, value) VALUES ('schema_version', %s) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value" % q(schema_version))
    if template_commit:
        stmt += ("; INSERT INTO gis.meta (key, value) VALUES ('template_commit', %s) "
                 "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value" % q(template_commit))
    if section_schema_version:
        stmt += ("; INSERT INTO gis.meta (key, value) VALUES ('section_schema_version', %s) "
                 "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value" % q(section_schema_version))
    central.execute_sql(connection_name, stmt)
    after = repository_state(connection_name)
    return {"first_install": not before["installed"],
            "old_schema_version": before["schema_version"], "state": after}


# ---------------------------------------------------------------------------
# Trenches
# ---------------------------------------------------------------------------

def register_trench(connection_name: str, trench: str, site: str = "", ctx_pattern: str = "",
                    label: str = "", sec_pattern: str | None = None) -> dict:
    """Register a trench, or update its site / numbering pattern / label.

    The numbering pattern is a POSIX regular expression matched against the whole
    context number; it is tested on the server before being saved. `sec_pattern` is the
    same for the names of the trench's sections: None leaves it unchanged, "" clears it
    (it needs script revision 5 on the server).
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
    if sec_pattern:
        try:
            central.execute_sql(connection_name, "SELECT 'x' ~ %s" % q("^(" + sec_pattern + ")$"))
        except central.CentralError as e:
            raise central.CentralError("The section name pattern is not a valid regular expression: %s"
                                       % e)
    nul = lambda v: q(v) if v else "NULL"
    existed = bool(central.execute_sql(
        connection_name, "SELECT 1 FROM gis.trenches WHERE trench = %s" % q(trench)))
    central.execute_sql(connection_name, (
        "INSERT INTO gis.trenches (trench, label, site, ctx_pattern) VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (trench) DO UPDATE SET label = EXCLUDED.label, site = EXCLUDED.site, "
        "ctx_pattern = EXCLUDED.ctx_pattern" % (q(trench), nul(label), nul(site), nul(ctx_pattern))))
    if sec_pattern is not None:
        central.execute_sql(connection_name, "UPDATE gis.trenches SET sec_pattern = %s WHERE trench = %s"
                            % (nul(sec_pattern.strip()), q(trench)))
    return {"trench": trench, "updated": existed}
