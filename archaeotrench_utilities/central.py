# -*- coding: utf-8 -*-
"""
Central repository — publishing a trench to the PostGIS `gis` schema (PROTOTYPE).

The plugin edits only local GeoPackages; PostGIS is the synchronisation point.
`publish_trench()` reads the GeoPackage, runs the local pre-checks, builds the
payload and calls the server function ``gis.publish_trench`` in ONE statement,
so it either completes or changes nothing. The connection is a QGIS saved
PostgreSQL connection (credentials stay in QGIS' auth manager, never here);
no psycopg2 is needed.

Logic only: QGIS is imported lazily inside functions.
"""

from __future__ import annotations

import json
import re
import secrets
from datetime import datetime, timezone

from . import central_payload as cp

CONFIG_KEY = "central_connection"     # name of the saved QGIS connection

# Settings written into aTrench_settings of the trench GeoPackage.
S_TRENCH = "central_trench"
S_BASE_REV = "base_revision"
S_BASE_FP = "base_fingerprint"
S_LAST_PUBLISH = "last_publish_at"
S_LAST_DOWNLOAD = "last_download_at"
S_SERVER = "central_server"           # non-secret identity of the server last used: host:port/dbname

# Server error codes → message templates ({key} filled from the DETAIL json).
MESSAGES = {
    "ATU_REVISION_CONFLICT":
        "{trench} was published by {published_by} on {published_at}, after your "
        "copy (central revision {revision}). Download it before publishing, or "
        "publish anyway (this overwrites their work).",
    "ATU_SCHEMA_MISMATCH":
        "This GeoPackage uses template {local}, the central repository {central}. "
        "Run Sync from template first.",
    "ATU_UNKNOWN_TRENCH":
        "Trench {trench} is not registered in the central repository.",
    "ATU_UUID_OTHER_TRENCH":
        "Feature {uuid} ({table}) already belongs to trench {other}.",
    "ATU_INVALID_GEOMETRY":
        "Invalid geometry: {table}, context {context} ({reason}).",
    "ATU_PAYLOAD_INCOMPLETE":
        "Internal error: table {table} is missing from the payload.",
    "ATU_NOT_PUBLISHED":
        "Nothing has been published for trench {trench} yet: there is nothing to download.",
    "ATU_LOCAL_DIRTY":
        "This GeoPackage has changes that were never published; downloading would "
        "overwrite them. Publish first, or download anyway (a backup is made).",
    "ATU_NO_SCHEMA":
        "The central repository is not installed on this server (or is out of date): "
        "the schema 'gis' or one of its functions is missing. Ask the server administrator "
        "to run Central repository → Set up repository….",
    "ATU_NO_CONNECTION":
        "No PostgreSQL connection is chosen for the central repository. "
        "Choose it in Settings → Central repository.",
    "ATU_OTHER_SERVER":
        "This trench was last synchronised with {saved}, but the chosen connection "
        "points to {current}. Check the connection in Settings → Central repository, "
        "or continue to use the new server.",
    "ATU_LOCKED":
        "Trench {trench} is held by {held_by} since {held_at}.",
    "ATU_CONTEXT_PATTERN":
        "Context {context} ({table}) does not follow the numbering of trench {trench} "
        "(expected: {pattern}).",
    "ATU_CONTEXT_OTHER_TRENCH":
        "Context {context} ({table}) already belongs to trench {other}: a context number is "
        "unique across all trenches and sites. Renumber it here, or free it first in trench {other}.",
    "ATU_SECTION_REVISION_CONFLICT":
        "Section {section} of {trench} was published by {published_by} on {published_at}, after "
        "your copy (central revision {revision}). Download it before publishing, or publish "
        "anyway (this overwrites their work).",
    "ATU_SECTION_LOCKED":
        "Section {section} of {trench} is held by {held_by} since {held_at}.",
    "ATU_SECTION_NOT_PUBLISHED":
        "Nothing has been published for section {section} of {trench} yet: there is nothing to download.",
    "ATU_UUID_OTHER_SECTION":
        "Feature {uuid} ({table}) already belongs to section {other_section} of {other}.",
    "ATU_SECTION_NAME":
        "“{section}” is not a valid section name (1–30 characters, none of \\ / : * ? \" < > |, "
        "no spaces at the ends, no trailing dot).",
    "ATU_SECTION_NAME_CLASH":
        "Trench {trench} already has a section named “{other}”: section names are unique "
        "ignoring case, so “{section}” is refused.",
    "ATU_SECTION_PATTERN":
        "Section name “{section}” does not follow the naming of trench {trench} (expected: {pattern}).",
    "ATU_MISSING_UUID": "Features without uuid in {table}.",
    "ATU_DUPLICATE_UUID": "Duplicate uuid {uuid} in {table}.",
}


class CentralError(Exception):
    """A failure with a user-readable message; `code` is the ATU_ code if any."""

    def __init__(self, message, code=None, detail=None):
        super().__init__(message)
        self.code = code
        self.detail = detail or {}


# ---------------------------------------------------------------------------
# Plugin-wide setting: which saved connection to use
# ---------------------------------------------------------------------------

def get_connection_name() -> str | None:
    from . import git_manager
    return git_manager.load_config().get(CONFIG_KEY) or None


def set_connection_name(name: str):
    from . import git_manager
    cfg = git_manager.load_config()
    cfg[CONFIG_KEY] = name
    git_manager.save_config(cfg)


def require_connection() -> str:
    """The connection chosen in Settings; CentralError ATU_NO_CONNECTION if none/unknown."""
    name = get_connection_name()
    if not name or name not in list_connections():
        raise CentralError(MESSAGES["ATU_NO_CONNECTION"], "ATU_NO_CONNECTION")
    return name


def connection_identity(connection_name: str) -> str:
    """Non-secret identity of a saved connection: host:port/dbname (or service)."""
    from qgis.core import QgsDataSourceUri
    md = _pg_metadata()
    try:
        uri = QgsDataSourceUri(md.createConnection(connection_name).uri())
    except Exception as e:
        raise CentralError("Cannot open connection '%s': %s" % (connection_name, _scrub(str(e))))
    if uri.host():
        return "%s:%s/%s" % (uri.host(), uri.port() or "5432", uri.database())
    return "service %s/%s" % (uri.service(), uri.database())


def check_server(gpkg_path: str, connection_name: str, accept_new: bool = False) -> str:
    """Refuse (ATU_OTHER_SERVER) when the GeoPackage was last synchronised with another
    server and the user has not accepted the change. Returns the current identity."""
    from .deploy import read_setting
    current = connection_identity(connection_name)
    saved = read_setting(gpkg_path, S_SERVER)
    if saved and saved != current and not accept_new:
        raise CentralError(MESSAGES["ATU_OTHER_SERVER"].format(saved=saved, current=current),
                           "ATU_OTHER_SERVER", {"saved": saved, "current": current})
    return current


def test_connection(connection_name: str, gpkg_path: str | None = None) -> dict:
    """Connect and report: identity, role, central schema/template versions and, for
    the project's trench, whether it is registered. Raises CentralError on failure."""
    from .deploy import read_setting
    who = execute_sql(connection_name, "SELECT current_user")[0][0]     # the connection itself
    info = {"identity": connection_identity(connection_name), "user": who,
            "schema_installed": True, "schema_version": None, "template_commit": None,
            "local_version": None, "trench": None, "trench_registered": None}
    try:
        meta = central_meta(connection_name)
    except CentralError as e:
        if e.code != "ATU_NO_SCHEMA":
            raise
        info["schema_installed"] = False
        return info
    info["schema_version"] = meta.get("schema_version")
    info["template_commit"] = meta.get("template_commit")
    if gpkg_path:
        info["local_version"] = read_setting(gpkg_path, "template_version")
        info["trench"] = project_trench(gpkg_path) or None
        if info["trench"]:
            rows = execute_sql(connection_name, "SELECT 1 FROM gis.trenches WHERE trench = %s" % _q(info["trench"]))
            info["trench_registered"] = bool(rows)
    return info


def list_connections() -> list[str]:
    """Names of the PostgreSQL connections saved in QGIS."""
    md = _pg_metadata()
    return sorted(md.connections().keys()) if md else []


def _pg_metadata():
    from qgis.core import QgsProviderRegistry
    return QgsProviderRegistry.instance().providerMetadata("postgres")


# ---------------------------------------------------------------------------
# SQL transport
# ---------------------------------------------------------------------------

def execute_sql(connection_name: str, sql: str):
    """Run one statement through the QGIS provider connection → list of rows."""
    md = _pg_metadata()
    if md is None:
        raise CentralError("The QGIS PostgreSQL provider is not available.")
    try:
        conn = md.createConnection(connection_name)
    except Exception as e:
        raise CentralError("Cannot open connection '%s': %s" % (connection_name, _scrub(str(e))))
    try:
        return conn.executeSql(sql)
    except Exception as e:
        raise _map_error(str(e))


def _scrub(text: str) -> str:
    """QGIS puts the connection string in some errors: never show the password."""
    return re.sub(r"(password\s*=\s*)('[^']*'|\S+)", r"\1'***'", text, flags=re.I)


def _map_error(text: str) -> CentralError:
    text = _scrub(text)
    # QGIS echoes the failing SQL (a whole payload or script) before the server's message:
    # read only what follows the LAST "ERROR:" (the echo may contain the word), or ATU_ words inside the echoed SQL would be mistaken
    # for the error code.
    i = text.rfind("ERROR:")
    core = text[i:] if i >= 0 else text
    if re.search(r'(relation "gis\.|function gis\.|schema "gis")', core) and "does not exist" in core:
        return CentralError(MESSAGES["ATU_NO_SCHEMA"], "ATU_NO_SCHEMA")
    m = re.search(r"\b(ATU_[A-Z_]+)\b", core)
    if not m:
        if "permission denied" in core or "row-level security" in core or "must be owner" in core \
                or "must be superuser" in core:
            return CentralError("The server refused the operation: your PostgreSQL role is not "
                                "allowed to do this.", "ATU_PERMISSION")
        brief = core.strip()
        if len(brief) > 400:
            brief = brief[:400].rstrip() + " …"
        return CentralError(brief or "Unknown database error")
    code = m.group(1)
    detail = {}
    d = re.search(r"DETAIL:\s*(\{.*\})", core, re.S)
    if d:
        try:
            detail = json.loads(d.group(1))
        except ValueError:
            # QGIS may flatten the message; take the outermost {...}
            try:
                detail = json.loads(core[core.index("{"): core.rindex("}") + 1])
            except ValueError:
                detail = {}
    tpl = MESSAGES.get(code, code)
    try:
        msg = tpl.format_map(_Safe(detail))
    except Exception:
        msg = tpl
    return CentralError(msg, code, detail)


class _Safe(dict):
    def __missing__(self, key):
        return "?"


def central_schema_version(connection_name: str) -> str | None:
    rows = execute_sql(connection_name,
                       "SELECT value FROM gis.meta WHERE key = 'schema_version'")
    return rows[0][0] if rows else None


# ---------------------------------------------------------------------------
# Status and soft lock
# ---------------------------------------------------------------------------

def _q(s) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def _call(connection_name, statement):
    rows = execute_sql(connection_name, "SELECT %s::text;" % statement)
    try:
        return json.loads(rows[0][0])
    except Exception:
        raise CentralError("Unexpected answer from the server: %r" % (rows,))


def trench_status(trench: str, connection_name: str) -> dict:
    """Central state of a trench: site, ctx_pattern, revision, lock, versions."""
    return _call(connection_name, "gis.trench_status(%s)" % _q(trench))


def context_conflicts(trench: str, contexts, connection_name: str) -> dict:
    """{context: other_trench} for the given context numbers that already belong to another
    trench on the server (read only). Servers installed before script revision 4 → {}."""
    contexts = sorted({str(c) for c in contexts if c})
    if not contexts:
        return {}
    try:
        rows = _call(connection_name, "gis.context_conflicts(%s, %s::jsonb)" % (
            _q(trench), _q(json.dumps(contexts))))
    except CentralError as e:
        if e.code == "ATU_NO_SCHEMA":
            return {}
        raise
    return {r["context"]: r["trench"] for r in rows}


def take_trench(trench: str, connection_name: str, force: bool = False, note: str | None = None) -> dict:
    """Take the soft lock. Held by somebody else → CentralError ATU_LOCKED unless force."""
    return _call(connection_name, "gis.take_trench(%s, %s, %s)" % (
        _q(trench), "true" if force else "false", _q(note) if note else "NULL"))


def release_trench(trench: str, connection_name: str, force: bool = False) -> dict:
    return _call(connection_name, "gis.release_trench(%s, %s)" % (
        _q(trench), "true" if force else "false"))


def lock_text(lock: dict | None) -> str:
    """One line about somebody else's lock ('' if none)."""
    if not lock:
        return ""
    when = str(lock.get("held_at") or "")[:16].replace("T", " ")
    note = (" — %s" % lock["note"]) if lock.get("note") else ""
    return "held by %s since %s%s" % (lock.get("held_by"), when, note)


def central_meta(connection_name: str) -> dict:
    """All gis.meta key/values (schema_version, template_commit, …)."""
    return {k: v for k, v in execute_sql(connection_name, "SELECT key, value FROM gis.meta")}


# ---------------------------------------------------------------------------
# Publish
# ---------------------------------------------------------------------------

def build_call(trench, base_revision, fingerprint, schema_version, payload,
               force=False, client=None) -> str:
    """The single SQL statement. The JSON goes in a random dollar-quote."""
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    while True:
        tag = "atu_" + secrets.token_hex(6)
        if tag not in body:
            break

    def q(s):
        return "'" + str(s).replace("'", "''") + "'"

    cl = json.dumps(client or {}, separators=(",", ":"))
    return ("SELECT gis.publish_trench(%s, %d, %s, %s, $%s$%s$%s$::jsonb, %s, %s::jsonb)::text;"
            % (q(trench), int(base_revision), q(fingerprint), q(schema_version),
               tag, body, tag, "true" if force else "false", q(cl)))


def project_trench(gpkg_path: str) -> str:
    """Trench code for this GeoPackage: the saved central one, else its name."""
    from .deploy import read_setting
    return (read_setting(gpkg_path, S_TRENCH) or read_setting(gpkg_path, "trench_name") or "")


def local_state(gpkg_path: str) -> dict:
    """base revision / fingerprint / last publish, and the dirty flag."""
    from .deploy import read_all_settings
    s = read_all_settings(gpkg_path)
    tables, _ = cp.read_trench(gpkg_path, s.get(S_TRENCH, ""))
    fp = cp.fingerprint(tables)
    return {
        "base_revision": int(s.get(S_BASE_REV) or 0),
        "base_fingerprint": s.get(S_BASE_FP),
        "last_publish_at": s.get(S_LAST_PUBLISH),
        "dirty": fp != s.get(S_BASE_FP),
        "fingerprint": fp,
        "n_features": sum(len(v) for v in tables.values()),
    }


def publish_trench(gpkg_path: str, trench: str, connection_name: str,
                   force: bool = False, accept_new_server: bool = False) -> dict:
    """Pre-checks → payload → one server call → local bookkeeping.

    Raises CentralError (message ready for the user) on any failure; nothing is
    written to the GeoPackage unless the server confirmed the publication.
    Pre-check problems are NOT raised here: call central_precheck first.
    """
    from . import central_precheck
    from .deploy import read_setting, write_setting, _plugin_version

    identity = check_server(gpkg_path, connection_name, accept_new_server)
    status = trench_status(trench, connection_name)      # also: unknown trench → clear error
    problems = central_precheck.check_geopackage(
        gpkg_path, trench, status.get("ctx_pattern"),
        context_conflicts(trench, central_precheck.local_contexts(gpkg_path), connection_name))
    if problems:
        raise CentralError("%d problem(s) must be fixed before publishing:\n%s" % (
            len(problems), "\n".join(central_precheck.format_problems(problems, 15))),
            "ATU_PRECHECK", {"problems": problems})

    tables, read_problems = cp.read_trench(gpkg_path, trench)
    if read_problems:
        raise CentralError("Cannot read the GeoPackage: %s" % (read_problems[0],))
    fp = cp.fingerprint(tables)
    base = int(read_setting(gpkg_path, S_BASE_REV) or 0)
    schema_version = read_setting(gpkg_path, "template_version") or "unknown"

    try:
        from qgis.core import Qgis
        qgis_version = Qgis.version()
    except Exception:
        qgis_version = None
    client = {"plugin": _plugin_version(), "qgis": qgis_version}

    sql = build_call(trench, base, fp, schema_version, cp.build_payload(tables),
                     force=force, client=client)
    rows = execute_sql(connection_name, sql)
    try:
        result = json.loads(rows[0][0])
    except Exception:
        raise CentralError("Unexpected answer from the server: %r" % (rows,))

    write_setting(gpkg_path, S_SERVER, identity)
    write_setting(gpkg_path, S_TRENCH, trench)
    write_setting(gpkg_path, S_BASE_REV, str(result["revision"]))
    write_setting(gpkg_path, S_BASE_FP, fp)
    write_setting(gpkg_path, S_LAST_PUBLISH,
                  datetime.now(timezone.utc).isoformat(timespec="seconds"))
    result["fingerprint"] = fp
    result["n_features"] = sum(len(v) for v in tables.values())
    return result


def summarize_counts(result: dict) -> str:
    c = result.get("counts", {})
    tot = [sum(c[t][k] for t in c) for k in ("inserted", "updated", "deleted")]
    if not result.get("changed", True):
        text = "Nothing to publish: the central copy already matches (revision %s)." % result["revision"]
    else:
        text = "Published as revision %s: %d added, %d changed, %d deleted." % (
            result["revision"], tot[0], tot[1], tot[2])
    if result.get("lock"):
        text += "\nNote: the trench is %s." % lock_text(result["lock"])
    return text


# ---------------------------------------------------------------------------
# Download
# ---------------------------------------------------------------------------

def backup_geopackage(gpkg_path: str) -> str:
    """Consistent timestamped copy next to the file (sqlite backup API: safe with WAL)."""
    import sqlite3
    from pathlib import Path
    p = Path(gpkg_path)
    dest = p.with_name("%s_%s.bak.gpkg" % (p.stem, datetime.now().strftime("%Y%m%d-%H%M%S")))
    src = sqlite3.connect(str(p))
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return str(dest)


def download_trench(gpkg_path: str, trench: str, connection_name: str,
                    force: bool = False, accept_new_server: bool = False) -> dict:
    """Bring the central copy of `trench` into the GeoPackage.

    Refuses (ATU_LOCAL_DIRTY) when the GeoPackage has unpublished changes,
    unless `force`. A backup is made before anything is written; the whole
    write is one transaction. Returns {"changed", "revision", "counts",
    "backup", "fingerprint", "fingerprint_matches", "published_by", …}.
    """
    from . import central_apply
    from .deploy import read_setting, write_setting

    trench = (trench or "").strip()
    if not trench:
        raise CentralError("Trench code is empty.")
    identity = check_server(gpkg_path, connection_name, accept_new_server)
    missing = central_apply.missing_columns(gpkg_path)
    if missing:
        need_prepare = any(m.endswith((".uuid", ".trench")) or m.endswith("(table)") for m in missing)
        raise CentralError("This GeoPackage lacks %s: run %s first." % (
            ", ".join(missing[:6]), "Prepare trench" if need_prepare else "Sync from template"),
            "ATU_NOT_PREPARED")

    state = local_state(gpkg_path)
    if state["base_fingerprint"] is None and state["n_features"] == 0:
        state["dirty"] = False          # a freshly deployed, still empty GeoPackage
    if state["dirty"] and not force:
        raise CentralError(MESSAGES["ATU_LOCAL_DIRTY"], "ATU_LOCAL_DIRTY", state)

    schema_version = read_setting(gpkg_path, "template_version") or "unknown"
    rows = execute_sql(connection_name, "SELECT gis.download_trench(%s, %s)::text;" %
                       (_q(trench), _q(schema_version)))
    try:
        remote = json.loads(rows[0][0])
        tables = remote["tables"]
        for t in cp.TABLE_ORDER:
            if not isinstance(tables.get(t), list):
                raise ValueError(t)
    except Exception:
        raise CentralError("Unexpected answer from the server.")

    revision = int(remote["revision"])
    base = int(read_setting(gpkg_path, S_BASE_REV) or 0)
    if not state["dirty"] and revision == base and read_setting(gpkg_path, S_TRENCH) == trench:
        write_setting(gpkg_path, S_SERVER, identity)
        return {"changed": False, "revision": revision, "backup": None,
                "counts": {}, "published_by": remote.get("published_by"),
                "published_at": remote.get("published_at"), "fingerprint": state["fingerprint"],
                "fingerprint_matches": True}

    local_tables, _ = cp.read_trench(gpkg_path, trench)
    backup = backup_geopackage(gpkg_path)
    try:
        counts = central_apply.apply_download(gpkg_path, trench, tables, local_tables)
    except Exception as e:
        raise CentralError("Download failed, the GeoPackage was not changed (%s). Backup: %s" % (e, backup))

    new_tables, problems = cp.read_trench(gpkg_path, trench)
    fp = cp.fingerprint(new_tables)
    write_setting(gpkg_path, S_SERVER, identity)
    write_setting(gpkg_path, S_TRENCH, trench)
    write_setting(gpkg_path, S_BASE_REV, str(revision))
    write_setting(gpkg_path, S_BASE_FP, fp)
    write_setting(gpkg_path, S_LAST_DOWNLOAD, datetime.now(timezone.utc).isoformat(timespec="seconds"))
    return {"changed": True, "revision": revision, "counts": counts, "backup": backup,
            "fingerprint": fp, "fingerprint_matches": fp == remote.get("fingerprint"),
            "published_by": remote.get("published_by"), "published_at": remote.get("published_at"),
            "problems": problems}


def summarize_download(res: dict) -> str:
    if not res.get("changed"):
        return "Already up to date (central revision %s)." % res["revision"]
    c = res["counts"]
    tot = [sum(c[t][k] for t in c) for k in ("inserted", "updated", "deleted")]
    return "Downloaded central revision %s: %d added, %d changed, %d removed. Backup: %s" % (
        res["revision"], tot[0], tot[1], tot[2], res["backup"])
