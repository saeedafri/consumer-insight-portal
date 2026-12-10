"""The publish step's memory and database work (etl/publish.py, shared/data/payloads.py), from the Dec 2026 audit: a
question file holds each row once, a family's waves are read once per publish, a wave's Census weights are worked out
once per publish run, and the Consumer Health workbook is rebuilt only when a US weekly week changed. Each test fails
if its saving is undone; the files' bytes are checked against what the code wrote before the change."""
import time
from datetime import date

import sqlalchemy as sa

from etl import publish, serving, weighting
from shared.data import payloads
from tests.test_serving import add_question, seed
from tests.conftest import recorded_statements

IN_STORE = "Which, if any, of these categories have you purchased IN A STORE in the past two weeks?"
# payloads.question("CSI-US", "tracker", "q2") on the fixture below, as written before the change (11 Dec 2026)
Q2 = ('{"qcode":"q2","waves":[[317,"2020-12-28",1],[318,"2021-01-04",1]],"versions":["Which, if any, of these categories have'
      ' you purchased IN A STORE in the past two weeks?"],"answers":[["",1,"Food or beverages (i.e., groceries)"],["",2,"None of'
      ' these"]],"cuts":[["total","Total"],["generation","GenZ"]],"w":[0,0,0,0,1,1,1,1],"c":[0,0,1,1,0,0,1,1],"a":[0,1,0,1,0,1,0,1],'
      '"n":[300,100,30,10,300,100,30,10],"b":[400,400,40,40,400,400,40,40]}')


def test_a_question_file_renames_its_answers_in_place_with_the_same_bytes(csi_db, monkeypatch):
    """worded() makes each row a dict; the renamed-answers pass copied every row again (config/weekly_topics.yml)."""
    with csi_db.begin() as conn:
        for sid, day, label in ((317, date(2020, 12, 28), "Food or beverages"), (318, date(2021, 1, 4), "Food or beverages (i.e., groceries)")):
            seed(conn, sid, day, qualified=400, xm1_yes=1, xm1_base=400, qtext="Unrelated XM1")
            add_question(conn, sid, "q2", IN_STORE, 300, 400, (label, "None of these"))
    serving.build_wave(317), serving.build_wave(318)
    made, used = [], []
    worded, question_from = payloads.worded, payloads.question_from
    monkeypatch.setattr(payloads, "worded", lambda *a: (made.extend(rows := worded(*a)), rows)[1])
    monkeypatch.setattr(payloads, "question_from", lambda qcode, waves, rows, order: (used.extend(rows), question_from(qcode, waves, rows, order))[1])
    assert payloads.encode(payloads.question("CSI-US", "tracker", "q2")).decode() == Q2
    assert used and {id(r) for r in used} <= {id(r) for r in made}   # the rows worded() made, not copies


def test_a_familys_waves_are_read_once_per_publish_not_once_per_question_file(csi_db, tmp_path):
    with csi_db.begin() as conn:
        for sid, day in ((266, date(2026, 10, 5)), (412, date(2026, 10, 12))):
            seed(conn, sid, day, qualified=400, xm1_yes=100, xm1_base=400)
            add_question(conn, sid, "XM2", "Did you shop online this week?", 200, 400)
            add_question(conn, sid, "XM3", "Did you shop in store this week?", 150, 400)
    serving.build_wave(266), serving.build_wave(412)
    found = {}
    sent = recorded_statements(csi_db, lambda: found.update(built=publish.build(tmp_path, jobs=1)))
    statements, built = [" ".join(sql.lower().split()) for sql, _ in sent], found["built"]
    files = list((built / "api/v1/questions/CSI-US/tracker").glob("*.json.gz"))
    assert len(files) == 3
    family_reads = [s for s in statements if "where w.survey_family =" in s and "w.wave_date, w.survey_id" in s]
    assert len(family_reads) == 2   # family_wordings' and the publish's own, whatever the number of files


def weighted_waves(csi_db) -> tuple[int, int]:
    """Two loaded US weekly waves whose respondents' profiles need Census weights, the second comparing with the first."""
    from etl import forsta_etl
    from tests.test_forsta_etl import FakeForsta, record
    fake = FakeForsta({"selfserve/58f/260602": [record(n, date="09/14/2026 10:00", D5=str(n % 2 + 1)) for n in range(1, 9)],
                       "selfserve/58f/260907": [record(n) for n in range(1, 9)]})
    first, second = forsta_etl.load_survey(fake, "selfserve/58f/260602"), forsta_etl.load_survey(fake, "selfserve/58f/260907")
    with csi_db.begin() as conn:   # two in three women: the weights move every figure
        conn.execute(sa.text("UPDATE cip_profile SET gender = CASE WHEN respondent_id % 3 = 0 THEN 'Male' ELSE 'Female' END"))
    serving.build_wave(first), serving.build_wave(second)
    return first, second


def test_a_waves_census_weights_are_worked_out_once_per_publish_run(csi_db, monkeypatch):
    """A wave's weights were raked by its people file, its book and each book comparing with it (4 times a wave)."""
    first, second = weighted_waves(csi_db)
    unremembered = payloads.book(second)
    assert unremembered["wave"]["weighting_available"] and unremembered["wave"]["prior_survey_id"] == first
    raked, rake = [], weighting.wave_weights
    monkeypatch.setattr(weighting, "wave_weights", lambda conn, sid: raked.append(sid) or rake(conn, sid))
    memo: dict = {}
    with csi_db.connect() as conn:
        payloads.people(conn, second, memo)
    assert payloads.book(second, memo) == unremembered    # the same figures
    assert sorted(raked) == [first, second]                # each wave's once: its own, and the week compared with
    payloads.book(second, memo)
    assert len(raked) == 2                                 # asked again: no database work for the weights


def test_the_memo_keeps_only_the_newest_entries(monkeypatch):
    monkeypatch.setattr(payloads, "MEMO_SIZE", 2)
    memo: dict = {}
    for key in range(4):
        payloads.remembered(memo, key, lambda: key * 10)
    assert memo == {2: 20, 3: 30}
    assert payloads.remembered(memo, 3, lambda: 1 / 0) == 30 and payloads.remembered(None, 9, lambda: 7) == 7


def test_the_consumer_health_workbook_is_rebuilt_only_when_a_us_weekly_week_changed(csi_db, tmp_path, monkeypatch):
    """Rebuilt from the database by every publish (~450 MB at its peak): a publish with no new US weekly week (a China
    week, nothing new) links the live file instead, as it links an unchanged wave; a reloaded history or a changed
    rules file (publish.dataset_inputs) still rebuilds it (review of 11 Dec 2026)."""
    from etl import consumer_health
    built = []

    def workbook(out):
        built.append(out.name)
        (out / "api/v1/datasets").mkdir(parents=True, exist_ok=True)
        return (out / "api/v1/datasets/Consumer_Health_2026_2026.xlsx").write_bytes(out.name.encode())
    monkeypatch.setattr(consumer_health, "publish", workbook)
    with csi_db.begin() as conn:
        seed(conn, 266, date(2026, 10, 5), qualified=400, xm1_yes=100, xm1_base=400)
    serving.build_wave(266)
    first = publish.publish(tmp_path, jobs=1)
    live = first / "api/v1/datasets/Consumer_Health_2026_2026.xlsx"
    assert built == [first.name]
    with csi_db.begin() as conn:   # a China weekly week
        seed(conn, 500, date(2026, 10, 12), qualified=400, xm1_yes=100, xm1_base=400)
        conn.execute(sa.text("UPDATE cip_survey SET survey_family = 'CSI-CN' WHERE survey_id = 500"))
    serving.build_wave(500)
    second = publish.publish(tmp_path, jobs=1)
    assert built == [first.name]                                                          # not rebuilt
    assert (second / "api/v1/datasets/Consumer_Health_2026_2026.xlsx").stat().st_ino == live.stat().st_ino   # linked
    time.sleep(1.1)                                                                       # built_at has one-second resolution
    serving.build_wave(266)                                                               # the US week reloaded
    third = publish.publish(tmp_path, jobs=1)
    assert built == [first.name, third.name]
    time.sleep(1.1)
    monkeypatch.setattr(publish, "dataset_inputs", lambda: "history reloaded|rules")   # no new week, new inputs
    fourth = publish.publish(tmp_path, jobs=1)
    assert built == [first.name, third.name, fourth.name]
