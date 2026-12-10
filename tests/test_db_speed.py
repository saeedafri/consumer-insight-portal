"""Database speed fixes of 11 Dec 2026: a wave load reads its answers fewer times, the load-time answer queries
use the covering index, and the schema files and shared/core/schema_upgrade.py agree on which indexes exist.
Run by pytest with the rest of tests/; the answers come from the fake Forsta wave in tests/test_forsta_etl.py."""
from __future__ import annotations

from collections import Counter
from types import SimpleNamespace

import sqlalchemy as sa

from etl import cube, forsta_etl, loaders, serving, wave_loader
from shared.core import schema_upgrade
from tests.conftest import recorded_statements


def load_wave() -> int:
    """The fake Forsta wave loaded into the test database; its survey id."""
    from tests.test_forsta_etl import FakeForsta
    return forsta_etl.load_survey(FakeForsta(), "selfserve/58f/260907")


def answer_reads(engine, run) -> list[tuple[str, object]]:
    """The statements (and their parameters) that run() sends which read cip_answer; empty CREATE ... AND 1 = 0 left out."""
    return [(sql, params) for sql, params in recorded_statements(engine, run) if "cip_answer a" in sql and "1 = 0" not in sql]


def test_the_cube_reads_the_answers_once_and_copies_them(csi_db):
    sid = load_wave()
    with csi_db.begin() as conn:
        assert len(answer_reads(csi_db, lambda: cube._fill_rows(conn, sid))) == 1
        first = Counter(conn.execute(sa.text("SELECT * FROM cip_tmp_cube")).all())
        assert first and first == Counter(conn.execute(sa.text("SELECT * FROM cip_tmp_cube2")).all())


def test_served_answers_are_one_read_and_the_same_rows_as_two(csi_db):
    sid = load_wave()
    answers, cuts = cube.ANSWER_ROWS.format(cuts=cube.ANSWER_CUTS), ", ".join(serving.CUTS)
    picked = ", ".join(f"x.{d}" for d in serving.CUTS)
    source = f"FROM ({answers}) x JOIN cip_question q ON q.question_id = x.qid"
    with csi_db.begin() as conn:   # the two statements store_answers ran before
        chosen = conn.execute(sa.text(f"SELECT :sid, q.qcode, COALESCE(x.iid, 0), COALESCE(x.oid, 0), x.rid, {picked}"
                                      f" {source} WHERE x.multi = 0 OR x.code = 1"), {"sid": sid}).all()
        bases = conn.execute(sa.text(f"SELECT DISTINCT :sid, q.qcode, 0, 0, x.rid, {picked} {source} WHERE x.multi = 1"),
                             {"sid": sid}).all()
        assert len(answer_reads(csi_db, lambda: serving.store_answers(conn, sid))) == 1
        stored = conn.execute(sa.text(f"SELECT survey_id, qcode, item_id, option_id, respondent_id, {cuts}"
                                      " FROM srv_answer WHERE survey_id = :sid"), {"sid": sid}).all()
    assert chosen and bases and Counter(map(tuple, stored)) == Counter(map(tuple, chosen + bases))


def test_load_time_answer_queries_use_the_covering_index(csi_db):
    sid = load_wave()
    with csi_db.connect() as conn:
        qcode = conn.execute(sa.text("SELECT qcode FROM cip_question WHERE survey_id = :s AND is_multi = 1"
                                     " AND is_virtual = 0 LIMIT 1"), {"s": sid}).scalar()
    reads = answer_reads(csi_db, lambda: wave_loader.rebuild_question_bases(sid, drop_labels=False))
    reads += answer_reads(csi_db, lambda: loaders.drop_unlisted_items(sid, [SimpleNamespace(qcode=qcode, rows=[("zz", "")])]))
    assert len(reads) == 2
    with csi_db.connect() as conn:
        for sql, params in reads:
            plan = " ".join(str(r[-1]) for r in conn.exec_driver_sql("EXPLAIN QUERY PLAN " + sql, params))
            assert "ix_answer_cover" in plan, plan


def indexes(engine, table):
    """The names of the indexes the database has on table."""
    return {i["name"] for i in sa.inspect(engine).get_indexes(table)}


def test_the_schema_files_and_the_upgrade_agree_on_indexes():
    files = " ".join(path.read_text() for path in schema_upgrade.SQL_FILES)
    assert all(f" {name} (" in files for _, name, _, _ in schema_upgrade.INDEXES)
    assert not [name for _, name in schema_upgrade.DROP_INDEXES if f" {name} (" in files]


def test_an_older_database_gets_the_cohort_and_kind_indexes_and_loses_the_concept_ones(tmp_path):
    old = sa.create_engine(f"sqlite:///{tmp_path / 'old.db'}", future=True)
    schema_upgrade.install(old)
    with old.begin() as conn:   # as staging was before this change
        conn.execute(sa.text("DROP INDEX ix_agg_cohort"))
        conn.execute(sa.text("DROP INDEX ix_record_kind"))
        conn.execute(sa.text("CREATE INDEX ix_agg_concept ON cip_agg_cell (concept_option_id, cohort_id, dim, survey_id)"))
        conn.execute(sa.text("CREATE INDEX ix_srv_concept ON srv_result (concept_option_id, dim, dim_value, survey_id)"))
    schema_upgrade.install(old)
    assert {"ix_agg_cohort"} <= indexes(old, "cip_agg_cell") and "ix_agg_concept" not in indexes(old, "cip_agg_cell")
    assert "ix_srv_concept" not in indexes(old, "srv_result")
    assert "ix_record_kind" in indexes(old, "cip_forsta_record")
    assert not [s for s in schema_upgrade.plan(old) if s.split()[0].upper() in ("ALTER", "CREATE", "DROP")]
