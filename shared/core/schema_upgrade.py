"""Bring a CSI database to schema v2, in place, safely re-runnable.

`sql/001_schema.sql` describes v2 for a fresh install. A database created
under v1 already has its tables, so CREATE TABLE IF NOT EXISTS skips them and
their new columns never arrive. This module adds exactly what is missing,
after checking the live catalogue, and nothing else: no v1 object is dropped
or renamed. The design notes (§5) are in the development repo, docs/design/.
"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from shared.core import sqlite_compat
from shared.core.database import apply_sql

SQL_DIR = Path(__file__).resolve().parents[2] / "sql"
SQL_FILES = [SQL_DIR / "001_schema.sql", SQL_DIR / "002_views.sql",
             SQL_DIR / "003_seed_topics.sql", SQL_DIR / "005_serving.sql",
             SQL_DIR / "006_dashboards.sql", SQL_DIR / "007_team.sql", SQL_DIR / "008_access.sql",
             SQL_DIR / "009_forsta_record.sql", SQL_DIR / "010_role_access.sql", SQL_DIR / "011_dataset_history.sql",
             SQL_DIR / "012_survey_subscriber.sql"]

# NOT NULL: MySQL lets repeated NULLs through a unique key, and source_ref is
# part of the wave identity (uq_survey_source).
SOURCE_REF = "VARCHAR(255) NOT NULL DEFAULT ''"

# (table, column, MySQL definition) — the v2 columns on v1 tables
COLUMNS: list[tuple[str, str, str]] = [
    ("cip_survey", "platform",
     "ENUM('forsta','qualtrics','surveymonkey','baidu') NOT NULL DEFAULT 'forsta'"),
    ("cip_survey", "source_ref", SOURCE_REF),
    ("cip_survey", "study_type", "ENUM('tracker','annual','adhoc') NOT NULL DEFAULT 'tracker'"),
    ("cip_survey", "load_status",
     "ENUM('loading','verified','failed','superseded') NOT NULL DEFAULT 'verified'"),
    ("cip_survey", "language", "VARCHAR(10) NOT NULL DEFAULT 'en'"),
    ("cip_respondent", "respondent_key", "CHAR(64) NULL"),
    ("cip_respondent", "quality_flag", "VARCHAR(40) NULL"),
    ("cip_profile", "age_mid", "DECIMAL(6,2) NULL"),
    ("cip_profile", "income_mid_k", "DECIMAL(10,4) NULL"),
    ("cip_load_log", "archive_uri", "VARCHAR(1000) NULL"),
    ("cip_load_log", "archive_sha256", "CHAR(64) NULL"),
    ("cip_concept", "match_text", "VARCHAR(2000) NULL"),
    ("cip_metric_alert", "notify_email", "VARCHAR(255) NULL"),
    ("cip_metric_alert", "owner_email", "VARCHAR(255) NULL"),
    ("cip_team_view", "owner_email", "VARCHAR(255) NULL"),
    ("cip_audience", "owner_email", "VARCHAR(255) NULL"),
    ("cip_agg_cell", "map_key", "VARCHAR(40) NULL"),
    ("cip_agg_cell", "n_age_mid", "INT NULL"),
    ("cip_agg_cell", "n_income_mid", "INT NULL"),
    ("cip_survey", "sample_source", "VARCHAR(50) NULL"),
    ("cip_survey", "total_n", "INT NULL"),
    ("cip_survey", "tags", "VARCHAR(500) NULL"),
    ("cip_question", "is_virtual", "TINYINT(1) NOT NULL DEFAULT 0"),
    ("cip_item", "left_label", "VARCHAR(500) NULL"),
    ("cip_item", "right_label", "VARCHAR(500) NULL"),
    ("cip_forsta_survey", "quota_json", "TEXT NULL"),
    ("cip_forsta_survey", "attempts", "SMALLINT NOT NULL DEFAULT 0"),
    ("cip_forsta_survey", "quota_at", "DATETIME NULL"),
    ("srv_wave", "in_field", "TINYINT(1) NOT NULL DEFAULT 0"),   # still collecting answers (etl/serving.py)
]

# v1 waves all came from Forsta: their path is their source reference.
# Runs before the unique key below, so no row enters it with a NULL.
BACKFILL = ["UPDATE cip_survey SET source_ref = forsta_path WHERE source_ref IS NULL OR source_ref = ''"]

# Columns that must be NOT NULL but may exist NULL-able from an earlier run.
NOT_NULL: list[tuple[str, str, str]] = [("cip_survey", "source_ref", SOURCE_REF)]

# A SET that gained members: (table, column, MySQL definition, the newest member). Adding members at the end is
# a metadata-only change in MySQL 8; SQLite stores the set as text and needs nothing.
WIDEN: list[tuple[str, str, str, str]] = [
    ("cip_survey", "platform", "ENUM('forsta','qualtrics','surveymonkey','baidu') NOT NULL DEFAULT 'forsta'", "baidu"),
    ("srv_result", "flags", "SET('small_base','base_changed_prior','base_changed_ly','wording_changed_prior',"
     "'wording_changed_ly','sig_prior','sig_ly') NOT NULL DEFAULT ''", "sig_ly"),   # sig_*: BH-FDR 5 % (etl/serving.py)
    ("cip_dash_metric", "flags", "SET('small_base','base_changed_prior','base_changed_ly','prior_missing','ly_missing',"
     "'suppressed') NOT NULL DEFAULT ''", "suppressed"),
]

# (table, index, kind, columns)
INDEXES: list[tuple[str, str, str, str]] = [
    ("cip_survey", "uq_survey_source", "UNIQUE", "platform, source_ref, wave_label"),
    ("cip_respondent", "ix_respondent_key", "INDEX", "survey_id, respondent_key"),
    ("cip_answer", "ix_answer_cover", "INDEX", "survey_id, field_id, value_code, respondent_id"),
    ("cip_agg_cell", "ix_agg_map", "INDEX", "survey_id, map_key, cohort_id, dim"),
    ("cip_survey", "ix_survey_pick", "INDEX", "load_status, study_type, wave_date"),
    # a reload's DELETE ... WHERE survey_id scanned all 233 MB of lines without it: 13 s, 115 s under load
    ("cip_tracker_line", "ix_line_survey", "INDEX", "survey_id"),
    # a retired cohort's DELETE ... WHERE cohort_id (etl/cohorts.py) and refresh_cohorts' cell check (etl/cube.py)
    ("cip_agg_cell", "ix_agg_cohort", "INDEX", "cohort_id, survey_id"),
    # etl/fieldwork.py finds records by kind alone (saved_%:%, crosstab_check); the primary key leads with forsta_path
    ("cip_forsta_record", "ix_record_kind", "INDEX", "kind"),
]

# Indexes another one covers: each costs a write per answer row and serves nothing.
DROP_INDEXES: list[tuple[str, str]] = [
    ("cip_answer", "ix_answer_field"),          # ix_answer_cover leads the same way
    ("cip_answer", "ix_answer_respondent"),     # uq_answer leads with respondent_id (and serves its foreign key)
    ("cip_answer", "ft_answer_text"),           # never queried: search reads cip_search; rebuilt on every reload
    ("cip_agg_cell", "ix_agg_concept"),         # concept_option_id is never written or filtered on cells (Dec 2026)
    ("srv_result", "ix_srv_concept"),           # no query filters srv_result by concept_option_id (Dec 2026)
]


# (table, column, definition, length): text columns that grew; plan() lengthens an older database's
LENGTHEN: list[tuple[str, str, str, int]] = [
    ("cip_role_access", "role", "VARCHAR(255) NOT NULL", 255),   # 40 held "person:" and 33 characters of email (7 Nov 2026)
]


def plan(engine: Engine) -> list[str]:
    """Statements that bring this database to v2. Tables that do not exist
    yet are skipped — the schema files create them already at v2."""
    insp = inspect(engine)
    is_sqlite = engine.dialect.name == "sqlite"
    tables = set(insp.get_table_names())
    statements: list[str] = []

    for table, column, definition in COLUMNS:
        if table not in tables:
            continue
        if column not in {c["name"] for c in insp.get_columns(table)}:
            defn = sqlite_compat.convert_column_def(definition) if is_sqlite else definition
            statements.append(f"ALTER TABLE {table} ADD COLUMN {column} {defn}")

    if "cip_survey" in tables:
        statements += BACKFILL

    nullable = {t: {c["name"]: c["nullable"] for c in insp.get_columns(t)}
                for t in {t for t, _, _ in NOT_NULL} & tables}
    statements += tighten_statements(nullable, is_sqlite)

    for table, column, definition, newest in WIDEN:
        kind = next((c["type"] for c in insp.get_columns(table) if c["name"] == column), None) if table in tables else None
        if not is_sqlite and kind is not None and newest not in str(getattr(kind, "values", None) or kind.enums):   # SET / ENUM
            statements.append(f"ALTER TABLE {table} MODIFY COLUMN {column} {definition}")

    for table, column, definition, length in LENGTHEN:   # a text column made longer (MySQL only: SQLite has no lengths)
        kind = next((c["type"] for c in insp.get_columns(table) if c["name"] == column), None) if table in tables else None
        if not is_sqlite and kind is not None and (getattr(kind, "length", None) or length) < length:
            statements.append(f"ALTER TABLE {table} MODIFY COLUMN {column} {definition}")

    for table, name, kind, cols in INDEXES:
        if table not in tables or name in {i["name"] for i in insp.get_indexes(table)}:
            continue
        if is_sqlite:
            if kind == "FULLTEXT":
                continue                      # no SQLite equivalent; search is MySQL-only
            unique = "UNIQUE " if kind == "UNIQUE" else ""
            statements.append(f"CREATE {unique}INDEX {name} ON {table} ({cols})")
        else:
            key = {"UNIQUE": "UNIQUE KEY", "FULLTEXT": "FULLTEXT KEY"}.get(kind, "KEY")
            statements.append(f"ALTER TABLE {table} ADD {key} {name} ({cols})")
    for table, name in DROP_INDEXES:
        if table in tables and name in {i["name"] for i in insp.get_indexes(table)}:
            statements.append(f"DROP INDEX {name}" if is_sqlite else f"ALTER TABLE {table} DROP INDEX {name}")
    return statements


def tighten_statements(nullable: dict[str, dict[str, bool]], is_sqlite: bool) -> list[str]:
    """MODIFY a NULL-able column to its NOT NULL definition, after the backfill.
    SQLite cannot change nullability in place; its copies take the rule from
    001 when rebuilt."""
    if is_sqlite:
        return []
    return [f"ALTER TABLE {table} MODIFY COLUMN {column} {definition}"
            for table, column, definition in NOT_NULL
            if nullable.get(table, {}).get(column)]


def rename_statements(engine: Engine) -> list[str]:
    """The tables were csi_ (Consumer Survey Index) until Oct 2026; they are
    the Consumer Intelligence Platform's, cip_. Old views go first (they name the old
    tables and are recreated from 002_views.sql); MySQL renames every table in
    one atomic, metadata-only statement — no data is copied."""
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    old = sorted(t for t in tables if t.startswith("csi_") and "cip_" + t[4:] not in tables)
    if not old:
        return []
    drops = [f"DROP VIEW IF EXISTS {v}" for v in insp.get_view_names() if v.startswith("v_csi_")]
    if engine.dialect.name == "sqlite":
        return drops + [f"ALTER TABLE {t} RENAME TO cip_{t[4:]}" for t in old]
    return drops + ["RENAME TABLE " + ", ".join(f"{t} TO cip_{t[4:]}" for t in old)]


def install(engine: Engine, dry_run: bool = False, force: bool = False) -> list[str]:
    """Rename csi_ → cip_ if needed, upgrade in place, then apply the schema
    files. Refuses while a load is writing: DDL on cip_answer and a running
    load would block each other."""
    tables = inspect(engine).get_table_names()
    log = next((t for t in ("cip_load_log", "csi_load_log") if t in tables), None)
    if log and not force:
        with engine.connect() as conn:
            running = conn.execute(text(f"SELECT COUNT(*) FROM {log} WHERE status = 'running'")).scalar()
            # a run killed outright (SIGKILL, a stopped container) leaves its row 'running' for good: every upgrade
            # refused until --force (15 Nov 2026). Every load writes under the ETL lock, which its connection took with
            # it, so on MySQL a free lock means no load is writing. SQLite (tests, local) has no lock: the rows decide.
            if running and engine.dialect.name == "mysql":
                from etl.loaders import LOCK
                if conn.execute(text("SELECT IS_FREE_LOCK(:n)"), {"n": LOCK}).scalar():
                    running = 0
        if running:
            raise RuntimeError(
                f"{running} load is running ({log}.status = 'running'). "
                "Wait for it, or mark a stale run failed, or pass --force.")

    renames = rename_statements(engine)
    if dry_run:
        return renames + plan(engine) + [f"-- apply {p.name}" for p in SQL_FILES]
    with engine.begin() as conn:
        for statement in renames:
            conn.execute(text(statement))
    statements = renames + plan(engine)
    with engine.begin() as conn:
        for statement in statements[len(renames):]:
            conn.execute(text(statement))
    for path in SQL_FILES:
        apply_sql(path, engine)
    late = [s for s in plan(engine) if s not in BACKFILL]   # a table the files just created gets the columns above too
    with engine.begin() as conn:
        for statement in late:
            conn.execute(text(statement))
    return statements + late
