-- ArchaeoTrench Utilities — central repository, in the schema `gis`.
-- PROTOTYPE: publish / download / soft lock only (no RLS, history, BraDypUS views yet).
-- Two kinds of unit: the trench (plan) and its sections, keyed by (trench, section).
--
-- Installed by the plugin (Central repository → Set up repository…), which first checks the
-- preconditions below, or with:  psql -d <database> -f gis_schema.sql
--
-- PRECONDITIONS (provided by the server set-up, e.g. bdus-ops `bdus app gis <instance> <app> --write`;
-- this script does NOT create them):
--   * the PostGIS extension is installed in the database;
--   * the schema `gis` exists and the installing role has USAGE and CREATE on it
--     (it then owns what it creates here).
--
-- Safe to run again: everything is "create if missing" / "create or replace"; it never drops
-- anything and never touches other schemas (e.g. the BraDypUS tables). Objects already created
-- by another role can only be changed by that role (or a superuser).
-- gis.meta.schema_version must equal the plan template's template_version, and
-- gis.meta.section_schema_version the section template's, or publishing is refused: the plugin
-- writes them at install time. 'template_commit' is optional.
--
-- script_revision: 5

CREATE TABLE IF NOT EXISTS gis.meta (key text PRIMARY KEY, value text NOT NULL);

CREATE TABLE IF NOT EXISTS gis.trenches (
    trench      text PRIMARY KEY,
    label       text,
    ctx_pattern text
);

-- `site` is informational (permissions, views, reports); `ctx_pattern` is a POSIX regex
-- every context of the trench must match in full (e.g. '[0-9]+' or 'BAS-[0-9]+'); NULL = no check.
ALTER TABLE gis.trenches ADD COLUMN IF NOT EXISTS site text;

CREATE TABLE IF NOT EXISTS gis.trench_revisions (
    trench         text PRIMARY KEY REFERENCES gis.trenches ON UPDATE CASCADE,
    revision       integer NOT NULL DEFAULT 0,
    fingerprint    text,
    schema_version text,
    published_at   timestamptz,
    published_by   text
);

-- Soft lock: tells people who is working on a trench. It never blocks publish or
-- download (the revision guard protects the data); taking a trench held by someone
-- else needs p_force, and the client asks for confirmation.
CREATE TABLE IF NOT EXISTS gis.trench_locks (
    trench  text PRIMARY KEY REFERENCES gis.trenches ON UPDATE CASCADE ON DELETE CASCADE,
    held_by text NOT NULL DEFAULT current_user,
    held_at timestamptz NOT NULL DEFAULT now(),
    note    text
);

CREATE TABLE IF NOT EXISTS gis.publications (
    id           bigserial PRIMARY KEY,
    trench       text NOT NULL,
    revision     integer NOT NULL,
    fingerprint  text,
    published_at timestamptz NOT NULL DEFAULT now(),
    published_by text NOT NULL DEFAULT current_user,
    counts       jsonb,
    client       jsonb
);

-- Feature tables. Common columns: uuid, trench, created_*, updated_*.
CREATE TABLE IF NOT EXISTS gis.contexts (
    uuid uuid PRIMARY KEY,
    trench text NOT NULL REFERENCES gis.trenches ON UPDATE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    created_by text NOT NULL DEFAULT current_user,
    updated_at timestamptz, updated_by text,
    context text NOT NULL, context_type text,
    geom geometry(Polygon, 6870) NOT NULL
);
CREATE TABLE IF NOT EXISTS gis.detail (
    uuid uuid PRIMARY KEY,
    trench text NOT NULL REFERENCES gis.trenches ON UPDATE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    created_by text NOT NULL DEFAULT current_user,
    updated_at timestamptz, updated_by text,
    context text NOT NULL, material text, measures_cm text,
    geom geometry(Polygon, 6870) NOT NULL
);
CREATE TABLE IF NOT EXISTS gis.elev_change (
    uuid uuid PRIMARY KEY,
    trench text NOT NULL REFERENCES gis.trenches ON UPDATE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    created_by text NOT NULL DEFAULT current_user,
    updated_at timestamptz, updated_by text,
    context text NOT NULL,
    geom geometry(LineString, 6870) NOT NULL
);
CREATE TABLE IF NOT EXISTS gis.elevations (
    uuid uuid PRIMARY KEY,
    trench text NOT NULL REFERENCES gis.trenches ON UPDATE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    created_by text NOT NULL DEFAULT current_user,
    updated_at timestamptz, updated_by text,
    context text NOT NULL, elevation double precision,
    geom geometry(Point, 6870) NOT NULL
);
CREATE TABLE IF NOT EXISTS gis.limits (
    uuid uuid PRIMARY KEY,
    trench text NOT NULL REFERENCES gis.trenches ON UPDATE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    created_by text NOT NULL DEFAULT current_user,
    updated_at timestamptz, updated_by text,
    geom geometry(Polygon, 6870) NOT NULL
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['contexts','detail','elev_change','elevations','limits'] LOOP
        EXECUTE format('CREATE INDEX IF NOT EXISTS %I ON gis.%I USING gist (geom)', t || '_geom_idx', t);
        EXECUTE format('CREATE INDEX IF NOT EXISTS %I ON gis.%I (trench)', t || '_trench_idx', t);
    END LOOP;
END $$;

-- Audit + blocking validity check.
CREATE OR REPLACE FUNCTION gis.tg_checks() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        NEW.updated_at := now();
        NEW.updated_by := current_user;
    END IF;
    IF NOT ST_IsValid(NEW.geom) THEN
        RAISE EXCEPTION 'ATU_INVALID_GEOMETRY' USING DETAIL = jsonb_build_object(
            'table', TG_TABLE_NAME, 'uuid', NEW.uuid,
            'context', to_jsonb(NEW)->>'context',
            'reason', ST_IsValidReason(NEW.geom))::text;
    END IF;
    RETURN NEW;
END $$;

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['contexts','detail','elev_change','elevations','limits'] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS atu_checks ON gis.%I', t);
        EXECUTE format('CREATE TRIGGER atu_checks BEFORE INSERT OR UPDATE ON gis.%I
                        FOR EACH ROW EXECUTE FUNCTION gis.tg_checks()', t);
    END LOOP;
END $$;

-- A context number belongs to ONE trench, across all sites (it may repeat inside its trench: detail,
-- elevations… have many rows per context). gis.context_owner is the register: the primary key makes the
-- rule hold under concurrency (a second transaction claiming the same number waits for the first and
-- then fails). Rows are claimed by the trigger below and released by publish_trench when the last row
-- of a context disappears from its trench.
CREATE TABLE IF NOT EXISTS gis.context_owner (
    context text PRIMARY KEY,
    trench text NOT NULL REFERENCES gis.trenches ON UPDATE CASCADE
);
CREATE INDEX IF NOT EXISTS context_owner_trench_idx ON gis.context_owner (trench);

CREATE OR REPLACE FUNCTION gis.tg_context_owner() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_owner text;
BEGIN
    INSERT INTO gis.context_owner (context, trench) VALUES (NEW.context, NEW.trench)
    ON CONFLICT (context) DO NOTHING;
    SELECT trench INTO v_owner FROM gis.context_owner WHERE context = NEW.context;
    IF v_owner IS DISTINCT FROM NEW.trench THEN
        RAISE EXCEPTION 'ATU_CONTEXT_OTHER_TRENCH' USING DETAIL = jsonb_build_object(
            'table', TG_TABLE_NAME, 'uuid', NEW.uuid, 'context', NEW.context,
            'trench', NEW.trench, 'other', v_owner)::text;
    END IF;
    RETURN NEW;
END $$;

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['contexts','detail','elev_change','elevations'] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS atu_context_owner ON gis.%I', t);
        EXECUTE format('CREATE TRIGGER atu_context_owner BEFORE INSERT OR UPDATE OF context, trench ON gis.%I
                        FOR EACH ROW EXECUTE FUNCTION gis.tg_context_owner()', t);
    END LOOP;
END $$;

-- Existing data (installed before this rule): register what is there. If a number is already used in two
-- trenches the alphabetically first one gets it; the other trench is refused at its next change.
INSERT INTO gis.context_owner (context, trench)
SELECT DISTINCT ON (context) context, trench FROM (
    SELECT context, trench FROM gis.contexts UNION ALL SELECT context, trench FROM gis.detail
    UNION ALL SELECT context, trench FROM gis.elev_change UNION ALL SELECT context, trench FROM gis.elevations
) u ORDER BY context, trench
ON CONFLICT (context) DO NOTHING;

-- Read only: which of these context numbers (a JSON array) already belong to ANOTHER trench?
CREATE OR REPLACE FUNCTION gis.context_conflicts(p_trench text, p_contexts jsonb)
RETURNS jsonb LANGUAGE sql STABLE AS $$
    SELECT coalesce(jsonb_agg(jsonb_build_object('context', context, 'trench', trench) ORDER BY context),
                    '[]'::jsonb)
      FROM gis.context_owner
     WHERE trench <> p_trench
       AND context IN (SELECT jsonb_array_elements_text(p_contexts))
$$;

-- One round-trip, one transaction: either everything is written or nothing.
-- p_payload: {"<table>": [{"uuid": "...", <attributes>, "geom": "<hex WKB>"}, ...], ...}
CREATE OR REPLACE FUNCTION gis.publish_trench(
    p_trench         text,
    p_base_revision  integer,
    p_fingerprint    text,
    p_schema_version text,
    p_payload        jsonb,
    p_force          boolean DEFAULT false,
    p_client         jsonb   DEFAULT NULL
) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
    v_tables  text[] := ARRAY['contexts','detail','elev_change','elevations','limits'];
    v_t       text;
    v_cols    text;       -- attribute columns (incl. geom)
    v_set     text;
    v_rev     gis.trench_revisions%ROWTYPE;
    v_central text;
    v_n_ins   int; v_n_upd int; v_n_del int;
    v_counts  jsonb := '{}'::jsonb;
    v_total   int := 0;
    v_bad     record;
    v_pattern text;
    v_lock    jsonb;
BEGIN
    SELECT value INTO v_central FROM gis.meta WHERE key = 'schema_version';
    IF v_central IS DISTINCT FROM p_schema_version THEN
        RAISE EXCEPTION 'ATU_SCHEMA_MISMATCH' USING DETAIL =
            jsonb_build_object('local', p_schema_version, 'central', v_central)::text;
    END IF;

    SELECT ctx_pattern INTO v_pattern FROM gis.trenches WHERE trench = p_trench;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'ATU_UNKNOWN_TRENCH' USING DETAIL =
            jsonb_build_object('trench', p_trench)::text;
    END IF;

    FOREACH v_t IN ARRAY v_tables LOOP
        IF jsonb_typeof(p_payload -> v_t) IS DISTINCT FROM 'array' THEN
            RAISE EXCEPTION 'ATU_PAYLOAD_INCOMPLETE' USING DETAIL =
                jsonb_build_object('table', v_t)::text;
        END IF;
    END LOOP;

    INSERT INTO gis.trench_revisions (trench) VALUES (p_trench) ON CONFLICT DO NOTHING;
    SELECT * INTO v_rev FROM gis.trench_revisions WHERE trench = p_trench FOR UPDATE;
    IF v_rev.revision <> p_base_revision AND NOT p_force THEN
        RAISE EXCEPTION 'ATU_REVISION_CONFLICT' USING DETAIL = jsonb_build_object(
            'revision', v_rev.revision, 'published_at', v_rev.published_at,
            'published_by', v_rev.published_by)::text;
    END IF;

    FOREACH v_t IN ARRAY v_tables LOOP
        -- attribute columns = everything but the common ones
        SELECT string_agg(quote_ident(column_name), ', ' ORDER BY ordinal_position)
          INTO v_cols
          FROM information_schema.columns
         WHERE table_schema = 'gis' AND table_name = v_t
           AND column_name NOT IN ('uuid','trench','created_at','created_by','updated_at','updated_by');
        SELECT string_agg(format('%1$I = EXCLUDED.%1$I', column_name), ', ' ORDER BY ordinal_position)
          INTO v_set
          FROM information_schema.columns
         WHERE table_schema = 'gis' AND table_name = v_t
           AND column_name NOT IN ('uuid','trench','created_at','created_by','updated_at','updated_by');

        -- staging: geometries arrive as hex WKB (SRID taken from the column type)
        EXECUTE format('CREATE TEMP TABLE _atu_stg ON COMMIT DROP AS
                        SELECT * FROM jsonb_populate_recordset(NULL::gis.%I, $1)', v_t)
          USING p_payload -> v_t;

        IF EXISTS (SELECT 1 FROM _atu_stg WHERE uuid IS NULL) THEN
            RAISE EXCEPTION 'ATU_MISSING_UUID' USING DETAIL = jsonb_build_object('table', v_t)::text;
        END IF;
        SELECT uuid INTO v_bad FROM _atu_stg GROUP BY uuid HAVING count(*) > 1 LIMIT 1;
        IF FOUND THEN
            RAISE EXCEPTION 'ATU_DUPLICATE_UUID' USING DETAIL =
                jsonb_build_object('table', v_t, 'uuid', v_bad.uuid)::text;
        END IF;

        EXECUTE format('SELECT s.uuid, t.trench AS other FROM _atu_stg s
                        JOIN gis.%I t USING (uuid) WHERE t.trench <> $1 LIMIT 1', v_t)
          INTO v_bad USING p_trench;
        IF v_bad.uuid IS NOT NULL THEN
            RAISE EXCEPTION 'ATU_UUID_OTHER_TRENCH' USING DETAIL = jsonb_build_object(
                'table', v_t, 'uuid', v_bad.uuid, 'other', v_bad.other)::text;
        END IF;

        IF v_pattern IS NOT NULL AND v_t <> 'limits' THEN
            SELECT uuid, context INTO v_bad FROM _atu_stg
             WHERE context !~ ('^(' || v_pattern || ')$') LIMIT 1;
            IF FOUND THEN
                RAISE EXCEPTION 'ATU_CONTEXT_PATTERN' USING DETAIL = jsonb_build_object(
                    'table', v_t, 'uuid', v_bad.uuid, 'context', v_bad.context,
                    'trench', p_trench, 'pattern', v_pattern)::text;
            END IF;
        END IF;

        -- upsert only rows that really changed
        EXECUTE format(
          'WITH u AS (
             INSERT INTO gis.%1$I AS t (uuid, trench, %2$s)
             SELECT uuid, $1, %2$s FROM _atu_stg
             ON CONFLICT (uuid) DO UPDATE SET %3$s
             WHERE (%4$s) IS DISTINCT FROM (%5$s)
             RETURNING (xmax = 0) AS ins)
           SELECT count(*) FILTER (WHERE ins), count(*) FILTER (WHERE NOT ins) FROM u',
          v_t, v_cols, v_set,
          (SELECT string_agg('t.' || quote_ident(column_name), ', ') FROM information_schema.columns
            WHERE table_schema='gis' AND table_name=v_t
              AND column_name NOT IN ('uuid','trench','created_at','created_by','updated_at','updated_by')),
          (SELECT string_agg('EXCLUDED.' || quote_ident(column_name), ', ') FROM information_schema.columns
            WHERE table_schema='gis' AND table_name=v_t
              AND column_name NOT IN ('uuid','trench','created_at','created_by','updated_at','updated_by')))
          INTO v_n_ins, v_n_upd USING p_trench;

        EXECUTE format('WITH d AS (DELETE FROM gis.%I t WHERE t.trench = $1
                          AND NOT EXISTS (SELECT 1 FROM _atu_stg s WHERE s.uuid = t.uuid)
                          RETURNING 1) SELECT count(*) FROM d', v_t)
          INTO v_n_del USING p_trench;

        v_counts := v_counts || jsonb_build_object(v_t, jsonb_build_object(
            'inserted', v_n_ins, 'updated', v_n_upd, 'deleted', v_n_del));
        v_total := v_total + v_n_ins + v_n_upd + v_n_del;
        DROP TABLE _atu_stg;
    END LOOP;

    -- release the numbers this trench no longer uses, so that another trench may take them
    DELETE FROM gis.context_owner o
     WHERE o.trench = p_trench
       AND NOT EXISTS (SELECT 1 FROM gis.contexts    x WHERE x.trench = p_trench AND x.context = o.context)
       AND NOT EXISTS (SELECT 1 FROM gis.detail      x WHERE x.trench = p_trench AND x.context = o.context)
       AND NOT EXISTS (SELECT 1 FROM gis.elev_change x WHERE x.trench = p_trench AND x.context = o.context)
       AND NOT EXISTS (SELECT 1 FROM gis.elevations  x WHERE x.trench = p_trench AND x.context = o.context);

    -- informative: somebody else holds the soft lock
    SELECT jsonb_build_object('held_by', held_by, 'held_at', held_at, 'note', note) INTO v_lock
      FROM gis.trench_locks WHERE trench = p_trench AND held_by <> current_user;

    -- nothing changed: no new revision
    IF v_total = 0 THEN
        RETURN jsonb_build_object('revision', v_rev.revision, 'changed', false,
                                  'counts', v_counts, 'lock', v_lock);
    END IF;

    UPDATE gis.trench_revisions
       SET revision = v_rev.revision + 1, fingerprint = p_fingerprint,
           schema_version = p_schema_version, published_at = now(), published_by = current_user
     WHERE trench = p_trench;
    INSERT INTO gis.publications (trench, revision, fingerprint, counts, client)
    VALUES (p_trench, v_rev.revision + 1, p_fingerprint, v_counts, p_client);

    RETURN jsonb_build_object('revision', v_rev.revision + 1, 'changed', true,
                              'counts', v_counts, 'lock', v_lock);
END $$;

-- Read side of the round trip: the whole trench as JSON, same shape as the
-- publish payload ({"<table>": [{"uuid", <attributes>, "geom": hex WKB}, ...]}),
-- plus the revision and the fingerprint recorded when it was published.
-- Read only: it takes no lock and changes nothing.
CREATE OR REPLACE FUNCTION gis.download_trench(
    p_trench         text,
    p_schema_version text
) RETURNS jsonb LANGUAGE plpgsql STABLE AS $$
DECLARE
    v_tables  text[] := ARRAY['contexts','detail','elev_change','elevations','limits'];
    v_t       text;
    v_cols    text;
    v_central text;
    v_rev     gis.trench_revisions%ROWTYPE;
    v_rows    jsonb;
    v_out     jsonb := '{}'::jsonb;
BEGIN
    SELECT value INTO v_central FROM gis.meta WHERE key = 'schema_version';
    IF v_central IS DISTINCT FROM p_schema_version THEN
        RAISE EXCEPTION 'ATU_SCHEMA_MISMATCH' USING DETAIL =
            jsonb_build_object('local', p_schema_version, 'central', v_central)::text;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM gis.trenches WHERE trench = p_trench) THEN
        RAISE EXCEPTION 'ATU_UNKNOWN_TRENCH' USING DETAIL =
            jsonb_build_object('trench', p_trench)::text;
    END IF;
    SELECT * INTO v_rev FROM gis.trench_revisions WHERE trench = p_trench;
    IF NOT FOUND OR v_rev.revision = 0 THEN
        RAISE EXCEPTION 'ATU_NOT_PUBLISHED' USING DETAIL =
            jsonb_build_object('trench', p_trench)::text;
    END IF;

    FOREACH v_t IN ARRAY v_tables LOOP
        SELECT string_agg(quote_ident(column_name), ', ' ORDER BY ordinal_position)
          INTO v_cols
          FROM information_schema.columns
         WHERE table_schema = 'gis' AND table_name = v_t
           AND column_name NOT IN ('trench','geom','created_at','created_by','updated_at','updated_by');
        EXECUTE format(
          'SELECT coalesce(jsonb_agg(to_jsonb(s) ORDER BY s.uuid), ''[]''::jsonb)
             FROM (SELECT %s, upper(encode(ST_AsBinary(geom, ''NDR''), ''hex'')) AS geom
                     FROM gis.%I WHERE trench = $1) s', v_cols, v_t)
          INTO v_rows USING p_trench;
        v_out := v_out || jsonb_build_object(v_t, v_rows);
    END LOOP;

    RETURN jsonb_build_object(
        'trench', p_trench, 'revision', v_rev.revision, 'fingerprint', v_rev.fingerprint,
        'published_at', v_rev.published_at, 'published_by', v_rev.published_by,
        'tables', v_out);
END $$;


-- ---------------------------------------------------------------------------
-- Soft lock and status
-- ---------------------------------------------------------------------------

-- Take (or refresh) the lock. Held by somebody else → ATU_LOCKED unless p_force.
CREATE OR REPLACE FUNCTION gis.take_trench(
    p_trench text, p_force boolean DEFAULT false, p_note text DEFAULT NULL
) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE v gis.trench_locks%ROWTYPE; v_prev text;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM gis.trenches WHERE trench = p_trench) THEN
        RAISE EXCEPTION 'ATU_UNKNOWN_TRENCH' USING DETAIL =
            jsonb_build_object('trench', p_trench)::text;
    END IF;
    INSERT INTO gis.trench_locks (trench) VALUES (p_trench) ON CONFLICT DO NOTHING;
    SELECT * INTO v FROM gis.trench_locks WHERE trench = p_trench FOR UPDATE;
    IF v.held_by <> current_user THEN
        IF NOT p_force THEN
            RAISE EXCEPTION 'ATU_LOCKED' USING DETAIL = jsonb_build_object(
                'trench', p_trench, 'held_by', v.held_by, 'held_at', v.held_at, 'note', v.note)::text;
        END IF;
        v_prev := v.held_by;
        UPDATE gis.trench_locks SET held_by = current_user, held_at = now(), note = p_note
         WHERE trench = p_trench;
    ELSE
        UPDATE gis.trench_locks SET note = coalesce(p_note, note) WHERE trench = p_trench;
    END IF;
    RETURN jsonb_build_object('taken', true, 'previous_holder', v_prev);
END $$;

-- Release. Somebody else's lock → ATU_LOCKED unless p_force.
CREATE OR REPLACE FUNCTION gis.release_trench(p_trench text, p_force boolean DEFAULT false)
RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE v gis.trench_locks%ROWTYPE;
BEGIN
    SELECT * INTO v FROM gis.trench_locks WHERE trench = p_trench FOR UPDATE;
    IF NOT FOUND THEN
        RETURN jsonb_build_object('released', false);
    END IF;
    IF v.held_by <> current_user AND NOT p_force THEN
        RAISE EXCEPTION 'ATU_LOCKED' USING DETAIL = jsonb_build_object(
            'trench', p_trench, 'held_by', v.held_by, 'held_at', v.held_at, 'note', v.note)::text;
    END IF;
    DELETE FROM gis.trench_locks WHERE trench = p_trench;
    RETURN jsonb_build_object('released', true, 'was_held_by', v.held_by);
END $$;

-- One read-only call for the status dialog and for the context-pattern pre-check.
CREATE OR REPLACE FUNCTION gis.trench_status(p_trench text)
RETURNS jsonb LANGUAGE plpgsql STABLE AS $$
DECLARE t gis.trenches%ROWTYPE; r gis.trench_revisions%ROWTYPE; l gis.trench_locks%ROWTYPE;
BEGIN
    SELECT * INTO t FROM gis.trenches WHERE trench = p_trench;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'ATU_UNKNOWN_TRENCH' USING DETAIL =
            jsonb_build_object('trench', p_trench)::text;
    END IF;
    SELECT * INTO r FROM gis.trench_revisions WHERE trench = p_trench;
    SELECT * INTO l FROM gis.trench_locks WHERE trench = p_trench;
    RETURN jsonb_build_object(
        'trench', p_trench, 'site', t.site, 'ctx_pattern', t.ctx_pattern,
        'revision', coalesce(r.revision, 0), 'published_at', r.published_at,
        'published_by', r.published_by,
        'lock', CASE WHEN l.trench IS NULL THEN NULL ELSE jsonb_build_object(
            'held_by', l.held_by, 'held_at', l.held_at, 'note', l.note,
            'mine', l.held_by = current_user) END,
        'current_user', current_user,
        'schema_version', (SELECT value FROM gis.meta WHERE key = 'schema_version'),
        'template_commit', (SELECT value FROM gis.meta WHERE key = 'template_commit'));
END $$;

-- ---------------------------------------------------------------------------
-- Sections
-- ---------------------------------------------------------------------------
-- A trench (which can also be a tomb or a site) has any number of sections. A section is a unit of
-- its own: key (trench, section), its own revision, fingerprint and soft lock, published and
-- downloaded independently of the trench plan. The section name is free text but a strong
-- identifier: unique within its trench ignoring case, and checked here as the plugin checks it.
--
-- Section-space tables (sec_contexts, sec_detail, sec_limits, sb_section_ln, sb_section_elevations,
-- sb_section_plg) hold LOCAL 2D coordinates (x = distance along the section, y = elevation): they
-- are not georeferenced, so their geometry has SRID 0 and must never be mixed with the plan tables
-- in spatial queries. sb_section_line and sb_annotations are plan coordinates (6870).
-- Section features take no part in gis.context_owner: a section `context` is only a label.

ALTER TABLE gis.trenches ADD COLUMN IF NOT EXISTS sec_pattern text;   -- POSIX regex for section names; NULL = free

CREATE TABLE IF NOT EXISTS gis.sections (
    trench      text NOT NULL REFERENCES gis.trenches ON UPDATE CASCADE,
    section     text NOT NULL,
    label       text,
    orientation text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    created_by  text NOT NULL DEFAULT current_user,
    PRIMARY KEY (trench, section)
);
CREATE UNIQUE INDEX IF NOT EXISTS sections_name_ci_idx ON gis.sections (trench, lower(section));

CREATE TABLE IF NOT EXISTS gis.section_revisions (
    trench         text NOT NULL,
    section        text NOT NULL,
    revision       integer NOT NULL DEFAULT 0,
    fingerprint    text,
    schema_version text,
    published_at   timestamptz,
    published_by   text,
    PRIMARY KEY (trench, section),
    FOREIGN KEY (trench, section) REFERENCES gis.sections ON UPDATE CASCADE
);

-- Soft lock, same meaning as gis.trench_locks: informative, never blocks publish or download.
CREATE TABLE IF NOT EXISTS gis.section_locks (
    trench  text NOT NULL,
    section text NOT NULL,
    held_by text NOT NULL DEFAULT current_user,
    held_at timestamptz NOT NULL DEFAULT now(),
    note    text,
    PRIMARY KEY (trench, section),
    FOREIGN KEY (trench, section) REFERENCES gis.sections ON UPDATE CASCADE ON DELETE CASCADE
);

-- Publications of a section share the log of the trenches (column `section` NULL = a trench).
ALTER TABLE gis.publications ADD COLUMN IF NOT EXISTS section text;

-- Central table names, in payload order (the plugin maps them to the GeoPackage tables).
CREATE OR REPLACE FUNCTION gis.section_tables() RETURNS text[] LANGUAGE sql IMMUTABLE AS $$
    SELECT ARRAY['sec_contexts','sec_detail','sec_limits','sb_section_line','sb_annotations',
                 'sb_section_ln','sb_section_elevations','sb_section_plg']
$$;

DO $$
DECLARE r record;
BEGIN
    FOR r IN SELECT * FROM (VALUES
        ('sec_contexts',          'context text, context_type text',                         'Polygon',    0),
        ('sec_detail',            'material text',                                           'Polygon',    0),
        ('sec_limits',            '',                                                        'LineString', 0),
        ('sb_section_line',       'id integer',                                              'LineString', 6870),
        ('sb_annotations',        'part text, dem_layer text, exclude integer, label text',  'LineString', 6870),
        ('sb_section_ln',         'part text, dem_source text, label text',                  'LineString', 0),
        ('sb_section_elevations', 'elev double precision, label text',                       'Point',      0),
        ('sb_section_plg',        'part text, label text',                                   'Polygon',    0)
    ) AS v(name, attrs, gtype, srid) LOOP
        EXECUTE format(
            'CREATE TABLE IF NOT EXISTS gis.%I (
                uuid uuid PRIMARY KEY,
                trench text NOT NULL,
                section text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                created_by text NOT NULL DEFAULT current_user,
                updated_at timestamptz, updated_by text,
                %s
                geom geometry(%s, %s) NOT NULL,
                FOREIGN KEY (trench, section) REFERENCES gis.sections ON UPDATE CASCADE)',
            r.name, coalesce(nullif(r.attrs, '') || ', ', ''), r.gtype, r.srid);
        EXECUTE format('CREATE INDEX IF NOT EXISTS %I ON gis.%I USING gist (geom)', r.name || '_geom_idx', r.name);
        EXECUTE format('CREATE INDEX IF NOT EXISTS %I ON gis.%I (trench, section)', r.name || '_sec_idx', r.name);
        EXECUTE format('DROP TRIGGER IF EXISTS atu_checks ON gis.%I', r.name);
        EXECUTE format('CREATE TRIGGER atu_checks BEFORE INSERT OR UPDATE ON gis.%I
                        FOR EACH ROW EXECUTE FUNCTION gis.tg_checks()', r.name);
    END LOOP;
END $$;

-- Register a section (idempotent) after checking the name. The trench must be registered.
CREATE OR REPLACE FUNCTION gis.ensure_section(p_trench text, p_section text) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE v_pattern text; v_other text;
BEGIN
    SELECT sec_pattern INTO v_pattern FROM gis.trenches WHERE trench = p_trench;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'ATU_UNKNOWN_TRENCH' USING DETAIL =
            jsonb_build_object('trench', p_trench)::text;
    END IF;
    IF EXISTS (SELECT 1 FROM gis.sections WHERE trench = p_trench AND section = p_section) THEN
        RETURN;
    END IF;
    IF p_section IS NULL OR p_section = '' OR p_section <> btrim(p_section) OR length(p_section) > 30
       OR translate(p_section, E'\\/:*?"<>|', '') <> p_section
       OR p_section ~ '[[:cntrl:]]' OR right(p_section, 1) = '.' THEN
        RAISE EXCEPTION 'ATU_SECTION_NAME' USING DETAIL =
            jsonb_build_object('trench', p_trench, 'section', p_section)::text;
    END IF;
    SELECT section INTO v_other FROM gis.sections
     WHERE trench = p_trench AND lower(section) = lower(p_section);
    IF FOUND THEN
        RAISE EXCEPTION 'ATU_SECTION_NAME_CLASH' USING DETAIL = jsonb_build_object(
            'trench', p_trench, 'section', p_section, 'other', v_other)::text;
    END IF;
    IF v_pattern IS NOT NULL AND p_section !~ ('^(' || v_pattern || ')$') THEN
        RAISE EXCEPTION 'ATU_SECTION_PATTERN' USING DETAIL = jsonb_build_object(
            'trench', p_trench, 'section', p_section, 'pattern', v_pattern)::text;
    END IF;
    INSERT INTO gis.sections (trench, section) VALUES (p_trench, p_section) ON CONFLICT DO NOTHING;
END $$;

-- One round-trip, one transaction, like publish_trench, for the section (p_trench, p_section).
-- p_payload: {"<central table>": [{"uuid": "...", <attributes>, "geom": "<hex WKB>"}, ...], ...}
CREATE OR REPLACE FUNCTION gis.publish_section(
    p_trench         text,
    p_section        text,
    p_base_revision  integer,
    p_fingerprint    text,
    p_schema_version text,
    p_payload        jsonb,
    p_force          boolean DEFAULT false,
    p_client         jsonb   DEFAULT NULL
) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
    v_tables  text[] := gis.section_tables();
    v_t       text;
    v_cols    text;
    v_set     text;
    v_old     text;
    v_new     text;
    v_rev     gis.section_revisions%ROWTYPE;
    v_central text;
    v_n_ins   int; v_n_upd int; v_n_del int;
    v_counts  jsonb := '{}'::jsonb;
    v_total   int := 0;
    v_bad     record;
    v_lock    jsonb;
BEGIN
    SELECT value INTO v_central FROM gis.meta WHERE key = 'section_schema_version';
    IF v_central IS DISTINCT FROM p_schema_version THEN
        RAISE EXCEPTION 'ATU_SCHEMA_MISMATCH' USING DETAIL =
            jsonb_build_object('local', p_schema_version, 'central', v_central)::text;
    END IF;

    FOREACH v_t IN ARRAY v_tables LOOP
        IF jsonb_typeof(p_payload -> v_t) IS DISTINCT FROM 'array' THEN
            RAISE EXCEPTION 'ATU_PAYLOAD_INCOMPLETE' USING DETAIL =
                jsonb_build_object('table', v_t)::text;
        END IF;
    END LOOP;

    PERFORM gis.ensure_section(p_trench, p_section);

    INSERT INTO gis.section_revisions (trench, section) VALUES (p_trench, p_section) ON CONFLICT DO NOTHING;
    SELECT * INTO v_rev FROM gis.section_revisions WHERE trench = p_trench AND section = p_section FOR UPDATE;
    IF v_rev.revision <> p_base_revision AND NOT p_force THEN
        RAISE EXCEPTION 'ATU_SECTION_REVISION_CONFLICT' USING DETAIL = jsonb_build_object(
            'trench', p_trench, 'section', p_section, 'revision', v_rev.revision,
            'published_at', v_rev.published_at, 'published_by', v_rev.published_by)::text;
    END IF;

    FOREACH v_t IN ARRAY v_tables LOOP
        SELECT string_agg(quote_ident(column_name), ', ' ORDER BY ordinal_position),
               string_agg(format('%1$I = EXCLUDED.%1$I', column_name), ', ' ORDER BY ordinal_position),
               string_agg('t.' || quote_ident(column_name), ', ' ORDER BY ordinal_position),
               string_agg('EXCLUDED.' || quote_ident(column_name), ', ' ORDER BY ordinal_position)
          INTO v_cols, v_set, v_old, v_new
          FROM information_schema.columns
         WHERE table_schema = 'gis' AND table_name = v_t
           AND column_name NOT IN ('uuid','trench','section','created_at','created_by','updated_at','updated_by');

        EXECUTE format('CREATE TEMP TABLE _atu_stg ON COMMIT DROP AS
                        SELECT * FROM jsonb_populate_recordset(NULL::gis.%I, $1)', v_t)
          USING p_payload -> v_t;

        IF EXISTS (SELECT 1 FROM _atu_stg WHERE uuid IS NULL) THEN
            RAISE EXCEPTION 'ATU_MISSING_UUID' USING DETAIL = jsonb_build_object('table', v_t)::text;
        END IF;
        SELECT uuid INTO v_bad FROM _atu_stg GROUP BY uuid HAVING count(*) > 1 LIMIT 1;
        IF FOUND THEN
            RAISE EXCEPTION 'ATU_DUPLICATE_UUID' USING DETAIL =
                jsonb_build_object('table', v_t, 'uuid', v_bad.uuid)::text;
        END IF;

        EXECUTE format('SELECT s.uuid, t.trench AS other, t.section AS other_section FROM _atu_stg s
                        JOIN gis.%I t USING (uuid) WHERE (t.trench, t.section) <> ($1, $2) LIMIT 1', v_t)
          INTO v_bad USING p_trench, p_section;
        IF v_bad.uuid IS NOT NULL THEN
            RAISE EXCEPTION 'ATU_UUID_OTHER_SECTION' USING DETAIL = jsonb_build_object(
                'table', v_t, 'uuid', v_bad.uuid, 'other', v_bad.other,
                'other_section', v_bad.other_section)::text;
        END IF;

        EXECUTE format(
          'WITH u AS (
             INSERT INTO gis.%1$I AS t (uuid, trench, section, %2$s)
             SELECT uuid, $1, $2, %2$s FROM _atu_stg
             ON CONFLICT (uuid) DO UPDATE SET %3$s
             WHERE (%4$s) IS DISTINCT FROM (%5$s)
             RETURNING (xmax = 0) AS ins)
           SELECT count(*) FILTER (WHERE ins), count(*) FILTER (WHERE NOT ins) FROM u',
          v_t, v_cols, v_set, v_old, v_new)
          INTO v_n_ins, v_n_upd USING p_trench, p_section;

        EXECUTE format('WITH d AS (DELETE FROM gis.%I t WHERE t.trench = $1 AND t.section = $2
                          AND NOT EXISTS (SELECT 1 FROM _atu_stg s WHERE s.uuid = t.uuid)
                          RETURNING 1) SELECT count(*) FROM d', v_t)
          INTO v_n_del USING p_trench, p_section;

        v_counts := v_counts || jsonb_build_object(v_t, jsonb_build_object(
            'inserted', v_n_ins, 'updated', v_n_upd, 'deleted', v_n_del));
        v_total := v_total + v_n_ins + v_n_upd + v_n_del;
        DROP TABLE _atu_stg;
    END LOOP;

    SELECT jsonb_build_object('held_by', held_by, 'held_at', held_at, 'note', note) INTO v_lock
      FROM gis.section_locks WHERE trench = p_trench AND section = p_section AND held_by <> current_user;

    IF v_total = 0 THEN
        RETURN jsonb_build_object('revision', v_rev.revision, 'changed', false,
                                  'counts', v_counts, 'lock', v_lock);
    END IF;

    UPDATE gis.section_revisions
       SET revision = v_rev.revision + 1, fingerprint = p_fingerprint,
           schema_version = p_schema_version, published_at = now(), published_by = current_user
     WHERE trench = p_trench AND section = p_section;
    INSERT INTO gis.publications (trench, section, revision, fingerprint, counts, client)
    VALUES (p_trench, p_section, v_rev.revision + 1, p_fingerprint, v_counts, p_client);

    RETURN jsonb_build_object('revision', v_rev.revision + 1, 'changed', true,
                              'counts', v_counts, 'lock', v_lock);
END $$;

-- Read side: the whole section as JSON, same shape as the publish payload, plus revision and
-- fingerprint. Read only: it takes no lock and changes nothing.
CREATE OR REPLACE FUNCTION gis.download_section(
    p_trench         text,
    p_section        text,
    p_schema_version text
) RETURNS jsonb LANGUAGE plpgsql STABLE AS $$
DECLARE
    v_tables  text[] := gis.section_tables();
    v_t       text;
    v_cols    text;
    v_central text;
    v_rev     gis.section_revisions%ROWTYPE;
    v_rows    jsonb;
    v_out     jsonb := '{}'::jsonb;
BEGIN
    SELECT value INTO v_central FROM gis.meta WHERE key = 'section_schema_version';
    IF v_central IS DISTINCT FROM p_schema_version THEN
        RAISE EXCEPTION 'ATU_SCHEMA_MISMATCH' USING DETAIL =
            jsonb_build_object('local', p_schema_version, 'central', v_central)::text;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM gis.trenches WHERE trench = p_trench) THEN
        RAISE EXCEPTION 'ATU_UNKNOWN_TRENCH' USING DETAIL =
            jsonb_build_object('trench', p_trench)::text;
    END IF;
    SELECT * INTO v_rev FROM gis.section_revisions WHERE trench = p_trench AND section = p_section;
    IF NOT FOUND OR v_rev.revision = 0 THEN
        RAISE EXCEPTION 'ATU_SECTION_NOT_PUBLISHED' USING DETAIL =
            jsonb_build_object('trench', p_trench, 'section', p_section)::text;
    END IF;

    FOREACH v_t IN ARRAY v_tables LOOP
        SELECT string_agg(quote_ident(column_name), ', ' ORDER BY ordinal_position)
          INTO v_cols
          FROM information_schema.columns
         WHERE table_schema = 'gis' AND table_name = v_t
           AND column_name NOT IN ('trench','section','geom','created_at','created_by','updated_at','updated_by');
        EXECUTE format(
          'SELECT coalesce(jsonb_agg(to_jsonb(s) ORDER BY s.uuid), ''[]''::jsonb)
             FROM (SELECT %s, upper(encode(ST_AsBinary(geom, ''NDR''), ''hex'')) AS geom
                     FROM gis.%I WHERE trench = $1 AND section = $2) s', v_cols, v_t)
          INTO v_rows USING p_trench, p_section;
        v_out := v_out || jsonb_build_object(v_t, v_rows);
    END LOOP;

    RETURN jsonb_build_object(
        'trench', p_trench, 'section', p_section, 'revision', v_rev.revision,
        'fingerprint', v_rev.fingerprint, 'published_at', v_rev.published_at,
        'published_by', v_rev.published_by, 'tables', v_out);
END $$;

-- Soft lock of a section. Taking registers the section when it is new (name checks apply).
CREATE OR REPLACE FUNCTION gis.take_section(
    p_trench text, p_section text, p_force boolean DEFAULT false, p_note text DEFAULT NULL
) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE v gis.section_locks%ROWTYPE; v_prev text;
BEGIN
    PERFORM gis.ensure_section(p_trench, p_section);
    INSERT INTO gis.section_locks (trench, section) VALUES (p_trench, p_section) ON CONFLICT DO NOTHING;
    SELECT * INTO v FROM gis.section_locks WHERE trench = p_trench AND section = p_section FOR UPDATE;
    IF v.held_by <> current_user THEN
        IF NOT p_force THEN
            RAISE EXCEPTION 'ATU_SECTION_LOCKED' USING DETAIL = jsonb_build_object(
                'trench', p_trench, 'section', p_section, 'held_by', v.held_by,
                'held_at', v.held_at, 'note', v.note)::text;
        END IF;
        v_prev := v.held_by;
        UPDATE gis.section_locks SET held_by = current_user, held_at = now(), note = p_note
         WHERE trench = p_trench AND section = p_section;
    ELSE
        UPDATE gis.section_locks SET note = coalesce(p_note, note)
         WHERE trench = p_trench AND section = p_section;
    END IF;
    RETURN jsonb_build_object('taken', true, 'previous_holder', v_prev);
END $$;

CREATE OR REPLACE FUNCTION gis.release_section(p_trench text, p_section text, p_force boolean DEFAULT false)
RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE v gis.section_locks%ROWTYPE;
BEGIN
    SELECT * INTO v FROM gis.section_locks WHERE trench = p_trench AND section = p_section FOR UPDATE;
    IF NOT FOUND THEN
        RETURN jsonb_build_object('released', false);
    END IF;
    IF v.held_by <> current_user AND NOT p_force THEN
        RAISE EXCEPTION 'ATU_SECTION_LOCKED' USING DETAIL = jsonb_build_object(
            'trench', p_trench, 'section', p_section, 'held_by', v.held_by,
            'held_at', v.held_at, 'note', v.note)::text;
    END IF;
    DELETE FROM gis.section_locks WHERE trench = p_trench AND section = p_section;
    RETURN jsonb_build_object('released', true, 'was_held_by', v.held_by);
END $$;

-- Read only, one call for the status dialog: a section that was never published has revision 0
-- and registered = false (it is registered by its first publish or lock).
CREATE OR REPLACE FUNCTION gis.section_status(p_trench text, p_section text)
RETURNS jsonb LANGUAGE plpgsql STABLE AS $$
DECLARE t gis.trenches%ROWTYPE; r gis.section_revisions%ROWTYPE; l gis.section_locks%ROWTYPE;
BEGIN
    SELECT * INTO t FROM gis.trenches WHERE trench = p_trench;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'ATU_UNKNOWN_TRENCH' USING DETAIL =
            jsonb_build_object('trench', p_trench)::text;
    END IF;
    SELECT * INTO r FROM gis.section_revisions WHERE trench = p_trench AND section = p_section;
    SELECT * INTO l FROM gis.section_locks WHERE trench = p_trench AND section = p_section;
    RETURN jsonb_build_object(
        'trench', p_trench, 'section', p_section, 'site', t.site, 'sec_pattern', t.sec_pattern,
        'registered', EXISTS (SELECT 1 FROM gis.sections WHERE trench = p_trench AND section = p_section),
        'revision', coalesce(r.revision, 0), 'published_at', r.published_at,
        'published_by', r.published_by,
        'lock', CASE WHEN l.trench IS NULL THEN NULL ELSE jsonb_build_object(
            'held_by', l.held_by, 'held_at', l.held_at, 'note', l.note,
            'mine', l.held_by = current_user) END,
        'current_user', current_user,
        'schema_version', (SELECT value FROM gis.meta WHERE key = 'section_schema_version'),
        'template_commit', (SELECT value FROM gis.meta WHERE key = 'template_commit'));
END $$;

-- Which revision of this script is installed (the plugin compares it with its own copy).
INSERT INTO gis.meta (key, value) VALUES ('script_revision', '5')
ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value;
