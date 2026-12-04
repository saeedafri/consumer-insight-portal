"""The ETL's serving layer (etl/serving.py): finished rows with comparisons, built at the end of each load.

The 2026 Holiday tracker shapes: XM1 went to 'started shopping' only in wave 2 and to everyone in wave 3,
and last year's same week (13 Oct 2025) is hibernated in Forsta until someone reactivates it."""
import json
from datetime import date

import pytest
import sqlalchemy as sa

from shared.data import payloads
from etl import forsta_etl, serving

served = lambda data: json.loads(payloads.encode(data))   # what the API sends


def seed(conn, survey_id, day, qualified, xm1_yes, xm1_base, path=None,
         qtext="Did you make any holiday purchases in the last seven days?"):
    """A verified CSI-US tracker wave with one cubed question (XM1 yes/no), Total and one generation cut."""
    conn.execute(sa.text("INSERT INTO cip_survey (survey_id, forsta_host, forsta_path, title, wave_label, wave_date,"
                         " survey_family, study_type, load_status) VALUES (:s, 'h', :p, 'Tracker', :d, :d, 'CSI-US',"
                         " 'tracker', 'verified')"), {"s": survey_id, "p": path or f"p{survey_id}", "d": day})
    conn.execute(sa.text("INSERT INTO cip_respondent (survey_id, record_no, is_qualified) VALUES (:s, :r, 1)"),
                 [{"s": survey_id, "r": r} for r in range(qualified)])
    add_question(conn, survey_id, "XM1", qtext, xm1_yes, xm1_base)


def add_question(conn, survey_id, qcode, qtext, yes, base, labels=("Yes", "No")):
    """One single-choice question of a seeded wave: its two answers, Total and one generation cut."""
    qid = conn.execute(sa.text("INSERT INTO cip_question (survey_id, qcode, qtext, qtype) VALUES (:s, :c, :t, 'single')"),
                       {"s": survey_id, "c": qcode, "t": qtext}).lastrowid
    for code, n in ((1, yes), (2, base - yes)):
        oid = conn.execute(sa.text("INSERT INTO cip_option (question_id, value_code, value_label) VALUES (:q, :c, :l)"),
                           {"q": qid, "c": code, "l": labels[code - 1]}).lastrowid
        for dim, value, scale in (("total", "Total", 1), ("generation", "GenZ", 0.1)):
            conn.execute(sa.text("INSERT INTO cip_agg_cell (survey_id, cell_key, question_id, option_id, dim, dim_value,"
                                 " n, base_n) VALUES (:s, :k, :q, :o, :d, :v, :n, :b)"),
                         {"s": survey_id, "k": f"{qid}:{oid}:{dim}", "q": qid, "o": oid, "d": dim, "v": value,
                          "n": round(n * scale), "b": round(base * scale)})


def rows(engine, survey_id, dim="total"):
    with engine.connect() as conn:
        return {r.option_label: r for r in conn.execute(sa.text(
            "SELECT * FROM srv_result WHERE survey_id = :s AND qcode = 'XM1' AND dim = :d"), {"s": survey_id, "d": dim})}


def test_a_wave_gets_finished_rows_with_its_prior_week_and_honest_flags(csi_db):
    with csi_db.begin() as conn:
        conn.execute(sa.text("INSERT INTO cip_forsta_survey (forsta_path, title, state, last_seen, launched_at)"
                             " VALUES ('selfserve/58f/251000', 'Tracker', 'closed', CURRENT_TIMESTAMP, '2025-10-13 12:00')"))
        seed(conn, 266, date(2026, 10, 5), qualified=401, xm1_yes=92, xm1_base=149)    # asked of 'started' only
        seed(conn, 412, date(2026, 10, 12), qualified=404, xm1_yes=125, xm1_base=404)  # asked of everyone
    assert serving.build_wave(266) == 4 and serving.build_wave(412) == 4
    yes = rows(csi_db, 412)["Yes"]
    assert float(yes.pct) == 30.941 and float(yes.prior_pct) == 61.745 and yes.prior_base_n == 149
    assert yes.flags == "base_changed_prior"                     # 149/401 asked last week, 404/404 now
    assert "small_base" in rows(csi_db, 412, "generation")["Yes"].flags        # GenZ base 40
    with csi_db.connect() as conn:
        wave = conn.execute(sa.text("SELECT prior_survey_id, ly_survey_id, ly_status FROM srv_wave WHERE survey_id = 412")).one()
    assert tuple(wave) == (266, None, "not_loaded")              # last year's week is hibernated: reported, not substituted


def test_an_answer_longer_than_the_serving_column_is_cut_not_refused(csi_db):
    long = "Yes, " + "x" * 300   # srv_result keeps 255 characters; MySQL refused the 17 Mar 2025 wave's rows whole
    with csi_db.begin() as conn:
        seed(conn, 266, date(2026, 10, 5), qualified=10, xm1_yes=4, xm1_base=10)
        add_question(conn, 266, "XM2", "Long answers", 4, 10, labels=(long, "No"))
    serving.build_wave(266)
    with csi_db.connect() as conn:
        label = conn.execute(sa.text("SELECT option_label FROM srv_result WHERE survey_id = 266 AND qcode = 'XM2'"
                                     " AND option_label LIKE 'Yes,%' AND dim = 'total'")).scalar()
    assert label == long[:255]


def test_a_reused_code_is_not_compared_with_last_weeks_different_question(csi_db):
    with csi_db.begin() as conn:   # 4 Dec 2023: Q13 was footwear the week before, Cyber Monday this week; both Yes/No
        seed(conn, 134, date(2023, 11, 27), qualified=400, xm1_yes=120, xm1_base=400,
             qtext="Have you purchased any footwear in the past three months?")
        seed(conn, 135, date(2023, 12, 4), qualified=400, xm1_yes=200, xm1_base=400,
             qtext="Did you do any shopping on Cyber Monday this year?")
        seed(conn, 136, date(2023, 12, 11), qualified=400, xm1_yes=190, xm1_base=400,
             qtext="Did you do any shopping on  Cyber Monday this year? (Select one)")   # spacing and instructions only
    for sid in (134, 135, 136):
        serving.build_wave(sid)
    yes = rows(csi_db, 135)["Yes"]
    assert yes.prior_pct is None and yes.flags == "wording_changed_prior"
    assert float(rows(csi_db, 136)["Yes"].prior_pct) == 50.0      # same question, reformatted: still compared
    trend = served(payloads.family_trend("CSI-US", "tracker", "XM1", "generation", "GenZ"))
    assert [w["version"] for w in trend["waves"]] == [1, 2, 2]   # a trend line never joins footwear to Cyber Monday
    assert trend["versions"][0].startswith("Have you purchased any footwear")


def test_loading_last_years_week_fills_this_years_comparison(csi_db):
    with csi_db.begin() as conn:
        seed(conn, 412, date(2026, 10, 12), qualified=404, xm1_yes=125, xm1_base=404)
    serving.build_wave(412)
    with csi_db.begin() as conn:                                  # the 2025 week is recovered and loaded
        seed(conn, 230, date(2025, 10, 13), qualified=400, xm1_yes=100, xm1_base=400)
    serving.build_wave(230)
    assert serving.rebuild_dependants(230) == [412]
    assert float(rows(csi_db, 412)["Yes"].ly_pct) == 25.0


def test_the_etl_builds_serving_rows_inside_the_load_and_refreshes_dependants_after(csi_db, monkeypatch):
    from tests.test_forsta_etl import FakeForsta
    calls = []
    monkeypatch.setattr(serving, "build_wave", lambda sid: calls.append(("build", sid)) or 0)
    monkeypatch.setattr(serving, "rebuild_dependants", lambda sid: calls.append(("dependants", sid)) or [])
    sid = forsta_etl.load_survey(FakeForsta(), "selfserve/58f/260907")
    assert calls == [("build", sid), ("dependants", sid)]


def test_a_real_load_builds_its_serving_rows(csi_db):
    from tests.test_forsta_etl import FakeForsta
    sid = forsta_etl.load_survey(FakeForsta(), "selfserve/58f/260907")
    with csi_db.connect() as conn:
        built = conn.execute(sa.text("SELECT rows_built FROM srv_wave WHERE survey_id = :s"), {"s": sid}).scalar()
        stored = conn.execute(sa.text("SELECT COUNT(*) FROM srv_result WHERE survey_id = :s"), {"s": sid}).scalar()
    assert built == stored > 0


def test_a_real_load_stores_answers_whose_two_cuts_add_up_to_its_serving_rows(csi_db):
    from tests.test_forsta_etl import FakeForsta
    sid = forsta_etl.load_survey(FakeForsta(), "selfserve/58f/260907")
    with csi_db.connect() as conn:
        stored = conn.execute(sa.text("SELECT COUNT(*) FROM srv_answer WHERE survey_id = :s"), {"s": sid}).scalar()
        # summed over every cut, each count (and every multi base) equals srv_result's Total row (this wave asked no
        # generation question: a cut with no value is not a segment, so srv_result has no generation rows)
        mine = {tuple(r[:4]): r[4] for r in conn.execute(sa.text(
            "SELECT qcode, 'Total', item_id, option_id, COUNT(*) FROM srv_answer WHERE survey_id = :s"
            " GROUP BY qcode, item_id, option_id"), {"s": sid})}
        theirs = conn.execute(sa.text(
            "SELECT qcode, dim_value, item_id, option_id, n, base_n, qtype FROM srv_result"
            " WHERE survey_id = :s AND dim = 'total'"), {"s": sid}).all()
        blank = conn.execute(sa.text("SELECT COUNT(*) FROM srv_result WHERE survey_id = :s AND dim_value = ''"), {"s": sid}).scalar()
    assert blank == 0
    assert stored > 0 and theirs
    for qcode, value, item, option, n, base, qtype in theirs:
        assert mine.get((qcode, value, item, option), 0) == n
        if option == 0:
            assert mine[(qcode, value, 0, 0)] == base


def test_crosstab_shows_tiny_cells_flags_small_ones_and_pools_weeks_by_answer(csi_db):
    from api import main
    with csi_db.begin() as conn:
        seed(conn, 266, date(2026, 10, 5), qualified=401, xm1_yes=92, xm1_base=149)
        seed(conn, 412, date(2026, 10, 12), qualified=404, xm1_yes=125, xm1_base=404)
    serving.build_wave(266), serving.build_wave(412)
    rid = iter(range(1, 10_000))
    with csi_db.begin() as conn:
        option = {(s, l): o for s, l, o in conn.execute(sa.text(
            "SELECT survey_id, option_label, option_id FROM srv_result WHERE qcode = 'XM1' AND dim = 'total'"))}
        answers = []
        for sid, generation, gender, yes, no in ((412, "GenZ", "Female", 2, 2), (412, "Boomer", "Male", 20, 20),
                                                 (412, "Boomer", "Female", 15, 45), (412, "", "Female", 1, 0),
                                                 (266, "GenZ", "Female", 10, 10)):
            for label, count in (("Yes", yes), ("No", no)):
                answers += [{"s": sid, "o": option[(sid, label)], "r": next(rid), "g": generation, "x": gender}
                            for _ in range(count)]
        conn.execute(sa.text("INSERT INTO srv_answer (survey_id, qcode, item_id, option_id, respondent_id, generation,"
                             " gender) VALUES (:s, 'XM1', 0, :o, :r, :g, :x)"), answers)
    read = lambda weeks: served(payloads.crosstab(412, "XM1", ("generation", "gender"), weeks))
    one = read(1)
    yes = {(v1, v2): dict(zip(one["columns"], r)) for r in one["rows"] for v1, v2 in [r[:2]] if r[3] == 1}
    tiny = yes[("GenZ", "Female")]
    assert (tiny["n"], tiny["pct"], tiny["base_n"], tiny["flags"]) == (2, 50.0, 4, "small_base")   # 4 people: shown, flagged
    assert (yes[("Boomer", "Male")]["pct"], yes[("Boomer", "Male")]["flags"]) == (50.0, "small_base")
    assert (yes[("Boomer", "Female")]["pct"], yes[("Boomer", "Female")]["flags"]) == (25.0, "")
    assert all(r[0] for r in one["rows"]) and one["weeks"] == 1 and one["warnings"] == []
    two = read(2)
    pooled = next(dict(zip(two["columns"], r)) for r in two["rows"] if r[:2] == ["GenZ", "Female"] and r[3] == 1)
    assert (pooled["n"], pooled["base_n"], pooled["flags"]) == (12, 24, "small_base")   # ids differ, answers pooled; 24 is shown
    with csi_db.connect() as conn:   # the API's published path: cut tables written as JSON, paired in memory
        waves = payloads.pool(conn, 412, 2)
        parts = {sid: served(part) for (sid, _), part in payloads.question_cuts(conn, [266, 412], "XM1").items()}
    assert served(payloads.crosstab_from(412, "XM1", ("generation", "gender"), waves, parts)) == two
    assert [w["survey_id"] for w in two["waves"]] == [412, 266]
    assert two["warnings"] == ["base_changed_within_pool"]       # XM1 asked of 149/401, then 404/404


def test_the_book_gives_any_wave_in_the_dashboards_shape_and_the_picker_lists_it(csi_db):
    from api import main
    with csi_db.begin() as conn:
        seed(conn, 266, date(2026, 10, 5), qualified=401, xm1_yes=92, xm1_base=149)
        seed(conn, 412, date(2026, 10, 12), qualified=404, xm1_yes=125, xm1_base=404)
    serving.build_wave(266), serving.build_wave(412)
    book = served(payloads.book(412))
    assert book["columns"] == ["Total", "Male", "Female", "Gen Z", "Millennial", "Gen X", "Boomer"]
    assert book["n"]["Total"] == 404 and book["wave"]["wave_date"] == "2026-10-12"
    (question,) = book["questions"]                              # XM1, single choice: one group, a row per answer
    assert (question["id"], question["type"], len(question["groups"])) == ("XM1", "single", 1)
    yes = next(r for r in question["groups"][0]["rows"] if r["label"] == "Yes")
    assert (yes["Total"], yes["prior"], yes["Gen Z"], "Male" in yes) == (30.9, 61.7, 30.0, False)
    assert yes["flags"] == "base_changed_prior" and question["groups"][0]["base"] == 404
    picker = served(payloads.waves({}))
    assert [w["survey_id"] for w in picker] == [412, 266] and picker[0]["prior_survey_id"] == 266


def test_the_book_rounds_each_figure_and_change_once_from_the_counts(csi_db, monkeypatch):
    """The E2E check of 28 Nov 2026: srv_result keeps 3-dp percentages and the book rounded them again, so TF4's 81 of 404
    (20.0495 %) read 20.1, and What changed subtracted the two 1-dp figures (CS2 -0.3 where the change is -0.4)."""
    with csi_db.begin() as conn:
        seed(conn, 266, date(2026, 10, 5), qualified=401, xm1_yes=80, xm1_base=401)      # 19.9501 %
        seed(conn, 412, date(2026, 10, 12), qualified=404, xm1_yes=81, xm1_base=404)     # 20.0495 %
    serving.build_wave(266), serving.build_wave(412)
    yes = next(r for r in served(payloads.book(412))["questions"][0]["groups"][0]["rows"] if r["label"] == "Yes")
    assert (yes["Total"], yes["prior"], yes["change"], yes["ly"], yes["change_ly"]) == (20.0, 20.0, 0.1, None, None)
    trend = served(payloads.trend(412, "XM1", "total", "Total"))
    assert next(s for s in trend["series"] if s["label"] == "Yes")["pct"] == [20.0, 20.0]
    # a wave with Census weights takes the same path, its weighted prior and last year beside (a name clash broke it once)
    monkeypatch.setattr(payloads, "weighted", lambda *args, **kwargs: {"weighted": {}})
    yes = next(r for r in served(payloads.book(412))["questions"][0]["groups"][0]["rows"] if r["label"] == "Yes")
    assert (yes["change"], yes["w"]["prior"]) == (0.1, None)


def test_a_parallel_panel_is_no_weeks_prior_or_last_year_and_no_week_of_a_trend(csi_db):
    """Dec 2023's RIWI panel (titles ending "- RIWI", config/sectors.yml leave_out_titles) fielded beside the main survey:
    2 Dec 2024's last year was the RIWI survey of 4 Dec 2023 (Personal finances ▼3.4 where the main panel gives ▲3.9),
    and the question files listed the week twice."""
    with csi_db.begin() as conn:
        seed(conn, 135, date(2023, 12, 4), qualified=400, xm1_yes=64, xm1_base=400)
        conn.execute(sa.text("UPDATE cip_survey SET title = 'Shopping and Spending - inc eCommerce - RIWI', wave_label = 'RIWI'"
                             " WHERE survey_id = 135"))
        seed(conn, 136, date(2023, 12, 4), qualified=400, xm1_yes=35, xm1_base=400)
        seed(conn, 186, date(2024, 12, 2), qualified=400, xm1_yes=50, xm1_base=400)
    for sid in (135, 136, 186):
        serving.build_wave(sid)
    with csi_db.connect() as conn:
        assert conn.execute(sa.text("SELECT ly_survey_id FROM srv_wave WHERE survey_id = 186")).scalar() == 136
    assert [w[0] for w in served(payloads.question("CSI-US", "tracker", "XM1"))["waves"]] == [136, 186]


def test_a_renamed_answer_is_one_answer_in_the_trackers_question_file(csi_db):
    """28 Dec 2020 answered "Food or beverages", later weeks "Food or beverages (i.e., groceries)": config/weekly_topics.yml
    renamed_answers joins them, so the groceries line starts in Dec 2020 (In store vs online, Trends)."""
    asked = "Which, if any, of these categories have you purchased IN A STORE in the past two weeks?"
    with csi_db.begin() as conn:
        for sid, day, label in ((317, date(2020, 12, 28), "Food or beverages"), (318, date(2021, 1, 4), "Food or beverages (i.e., groceries)")):
            seed(conn, sid, day, qualified=400, xm1_yes=1, xm1_base=400, qtext="Unrelated XM1")
            add_question(conn, sid, "q2", asked, 300, 400, (label, "None of these"))
    for sid in (317, 318):
        serving.build_wave(sid)
    data = served(payloads.question("CSI-US", "tracker", "q2"))
    assert [a[2] for a in data["answers"]] == ["Food or beverages (i.e., groceries)", "None of these"]
    assert sorted((w, n) for w, c, a, n in zip(data["w"], data["c"], data["a"], data["n"]) if c == 0 and a == 0) == [(0, 300), (1, 300)]


def test_an_answer_nobody_in_a_group_chose_shows_zero_not_blank(csi_db):
    with csi_db.begin() as conn:   # the cube keeps no cell for an answer nobody gave: Gen Z's "No" here
        seed(conn, 412, date(2026, 10, 12), qualified=404, xm1_yes=125, xm1_base=404)
        conn.execute(sa.text("DELETE FROM cip_agg_cell WHERE survey_id = 412 AND dim = 'generation' AND cell_key LIKE '%:2:%'"))
    serving.build_wave(412)
    (group,) = served(payloads.book(412))["questions"][0]["groups"]
    no = next(r for r in group["rows"] if r["label"] == "No")
    assert (no["Total"], no["Gen Z"], "Male" in no) == (69.1, 0.0, False)   # Gen Z was asked: 0 %; no Male cut at all


def test_trend_follows_a_question_across_its_family_and_search_finds_it(csi_db):
    from api import main
    with csi_db.begin() as conn:
        seed(conn, 266, date(2026, 10, 5), qualified=401, xm1_yes=92, xm1_base=149)
        seed(conn, 412, date(2026, 10, 12), qualified=404, xm1_yes=125, xm1_base=404)
    serving.build_wave(266), serving.build_wave(412)
    trend = served(payloads.trend(412, "XM1", "total", "Total"))
    assert [w["survey_id"] for w in trend["waves"]] == [266, 412]
    yes = next(s for s in trend["series"] if s["label"] == "Yes")
    assert yes["pct"] == [61.7, 30.9] and yes["base"] == [149, 404]
    index = main._load_catalogue()
    (hit,) = index.search("holiday seven")["results"]
    assert (hit["qcode"], hit["waves"], hit["survey_id"], hit["last"]) == ("XM1", 2, 412, "2026-10-12")
    assert index.search("Yes")["results"][0]["qcode"] == "XM1"          # found by an answer label


def test_the_result_cache_stays_under_its_byte_cap(monkeypatch):
    import asyncio
    from api import main
    monkeypatch.setattr(main, "RESULTS", main.OrderedDict())
    monkeypatch.setattr(main, "CACHED_BYTES", 0)
    monkeypatch.setattr(main, "CACHE_BYTES", 3_000)
    for i in range(10):
        asyncio.run(main.cached_payload(("k", i), lambda i: main.to_payload({"pad": "x" * 500, "i": i}), i))
    assert main.CACHED_BYTES <= 3_000 and ("k", 9) in main.RESULTS and ("k", 0) not in main.RESULTS


def test_the_question_file_holds_every_wave_and_cut_with_its_versions(csi_db):
    with csi_db.begin() as conn:
        seed(conn, 134, date(2023, 11, 27), qualified=400, xm1_yes=120, xm1_base=400,
             qtext="Have you purchased any footwear in the past three months?")
        seed(conn, 135, date(2023, 12, 4), qualified=400, xm1_yes=200, xm1_base=400,
             qtext="Did you do any shopping on Cyber Monday this year?")
        seed(conn, 136, date(2023, 12, 11), qualified=400, xm1_yes=190, xm1_base=400,
             qtext="Did you do any shopping on Cyber Monday this year?")
    for sid in (134, 135, 136):
        serving.build_wave(sid)
    data = served(payloads.question("CSI-US", "tracker", "XM1"))
    assert data["waves"] == [[134, "2023-11-27", 1], [135, "2023-12-04", 2], [136, "2023-12-11", 2]]
    assert data["versions"][1] == "Did you do any shopping on Cyber Monday this year?"
    assert data["answers"] == [["", 1, "Yes"], ["", 2, "No"]] and data["cuts"] == [["total", "Total"], ["generation", "GenZ"]]
    cells = list(zip(data["w"], data["c"], data["a"], data["n"], data["b"]))
    assert (2, 0, 0, 190, 400) in cells and (1, 1, 0, 20, 40) in cells and len(cells) == 12


def test_the_question_file_follows_its_wording_across_renumbered_codes(csi_db):
    """15 Nov 2026: the tracker renumbers questions (q1 was Q8_2 in earlier waves), and a question file read only its own
    code, so Compare and Trends lost half the history (16,196 waves of the US tracker). The same wording under another
    code joins; a wave that asked q1 for another question keeps its own; the same wording over another answer list
    (Q5) stays out; a different wording never joins."""
    done = "Which, if any, of these have you done in the past two weeks?"
    with csi_db.begin() as conn:
        seed(conn, 304, date(2023, 12, 25), qualified=400, xm1_yes=100, xm1_base=400, qtext="Are you currently avoiding public areas?")
        add_question(conn, 304, "Q8_2", done, 150, 400)    # asked both: q1 for another question, Q8_2 for this one
        for sid, day, code, wording, labels in ((300, date(2024, 1, 1), "Q8_2", done, ("Yes", "No")),
                                                (301, date(2024, 1, 8), "q1", done, ("Yes", "No")),
                                                (302, date(2024, 1, 15), "q1", done, ("Yes", "No")),
                                                (303, date(2024, 1, 22), "Q5", done, ("Walmart", "Target")),
                                                (305, date(2024, 1, 29), "Q9", "Which, if any, of these have you done in the past month?", ("Yes", "No"))):
            seed(conn, sid, day, qualified=400, xm1_yes=1, xm1_base=400, qtext="Unrelated XM1")
            add_question(conn, sid, code, wording, 200, 400, labels)
        seed(conn, 306, date(2024, 2, 5), qualified=400, xm1_yes=1, xm1_base=400, qtext="Unrelated XM1")
        add_question(conn, 306, "Q7", done, 150, 400, ("No", "Yes"))   # its own numbering: No is 1 (150), Yes is 2 (250)
        conn.execute(sa.text("UPDATE cip_question SET qcode = 'q1' WHERE survey_id = 304 AND qcode = 'XM1'"))
    for sid in (300, 301, 302, 303, 304, 305, 306):
        serving.build_wave(sid)
    data = served(payloads.question("CSI-US", "tracker", "q1"))
    assert data["waves"] == [[304, "2023-12-25", 1], [300, "2024-01-01", 2], [301, "2024-01-08", 2], [302, "2024-01-15", 2],
                             [306, "2024-02-05", 2]]
    assert data["versions"] == ["Are you currently avoiding public areas?", done] and data["codes"] == ["Q7", "Q8_2"]
    assert data["borrowed"] == [300, 306]   # named, for Ask CIP to read only q1's own waves (20 Nov 2026)
    # 304 asked q1 for another question and this one as Q8_2: kept apart, so its own question stays and the trend has no
    # hole (28 Nov 2026: q2 lost 68 in-store weeks to its Covid question); folded in on screen (frontend/src/question.ts)
    joined = data["joined"]
    assert joined["waves"] == [[304, "2023-12-25", 2]] and "Q8_2" in data["codes"]
    assert sorted(zip(joined["w"], joined["c"], joined["n"], joined["b"])) == [(0, 0, 150, 400), (0, 0, 250, 400), (0, 1, 15, 40), (0, 1, 25, 40)]
    # Q7 numbered its answers the other way round: they join q1's Yes and No, not two more rows each half empty
    assert sorted(a[2] for a in data["answers"]) == ["No", "Yes"]
    yes = next(i for i, a in enumerate(data["answers"]) if a[2] == "Yes")
    assert (4, 0, yes, 250, 400) in list(zip(data["w"], data["c"], data["a"], data["n"], data["b"]))   # 306's 250 who said Yes
    assert "codes" not in served(payloads.question("CSI-US", "tracker", "XM1"))   # nothing joined: the file is as before


def test_a_reused_code_keeps_each_questions_own_answer_labels():
    """Q22 was a facial-recognition question one week and a Thanksgiving question another: answer code 1 is "Very likely"
    in one and "Things cost more this year" in the other, and neither may borrow the other's label. A reworded answer
    of the same question ("Walmart" then "Walmart.com") stays one answer with its newest label."""
    asked = {1: "Would you shop at a store using facial recognition?", 2: "Why did you spend more this Thanksgiving?",
             3: "Would you shop at a store using facial recognition?", 4: "Where did you buy groceries?",
             5: "Where did you buy groceries?"}
    labels = {1: "Very likely", 2: "Things cost more this year", 3: "Very likely", 4: "Walmart", 5: "Walmart.com"}
    rows = [{"survey_id": s, "dim": "total", "dim_value": "Total", "item_label": "", "option_code": 1, "option_label": labels[s],
             "sort_order": 1, "n": 10 * s, "base_n": 100, "concept_option_id": None, "qtext": asked[s]} for s in asked]
    waves = [{"survey_id": s, "wave_date": date(2024, 1, s)} for s in asked]
    data = payloads.question_from("Q22", waves, rows, {})
    label_of = {data["waves"][w][0]: data["answers"][a][2] for w, a in zip(data["w"], data["a"])}
    assert label_of == {1: "Very likely", 2: "Things cost more this year", 3: "Very likely", 4: "Walmart.com", 5: "Walmart.com"}
    assert len(data["answers"]) == 3   # Very likely (waves 1 and 3), Things cost more (2), Walmart.com (4 and 5)


def test_a_week_that_numbered_its_answers_its_own_way_keeps_each_count_on_its_answer():
    """The E2E check of 28 Nov 2026: 5 Sep 2022 numbered the age bands from "18 - 29" (1) where later weeks number
    "Under 18" 1, so its 83 people aged 18-29 showed as "Under 18"; 12 May 2025 numbered the tariff scale Very positive
    1 ... Very negative 6. Each count stays on its own label; AT3 gave "This one" two codes in one week: two answers."""
    def rows(sid, labels, item=""):
        return [{"survey_id": sid, "dim": "total", "dim_value": "Total", "item_label": item, "option_code": code,
                 "option_label": label, "sort_order": code, "n": n, "base_n": 400, "concept_option_id": None,
                 "qtext": "What is your age group?"} for code, (label, n) in labels.items()]
    waves = [{"survey_id": s, "wave_date": date(2024, 1, s)} for s in (1, 2)]
    old = rows(1, {1: ("18 - 29", 83), 2: ("30 - 44", 111), 3: ("45 - 60", 107)})
    new = rows(2, {1: ("Under 18", 1), 2: ("18 - 29", 90), 3: ("30 - 44", 100), 4: ("45 - 60", 99)})
    data = payloads.question_from("D2", waves, old + new, {})
    got = {(data["waves"][w][0], data["answers"][a][2]): n for w, a, n in zip(data["w"], data["a"], data["n"])}
    assert got[(1, "18 - 29")] == 83 and (1, "Under 18") not in got and got[(2, "18 - 29")] == 90
    assert [a[2] for a in data["answers"]].count("18 - 29") == 1

    scale = ["Very negative", "Somewhat negative", "No impact", "Somewhat positive", "Very positive"]
    tidy = rows(2, {k + 1: (label, 10 * (k + 1)) for k, label in enumerate(scale)})
    shuffled = rows(1, {1: ("Very positive", 47), 2: ("No impact", 27), 3: ("Somewhat negative", 83),
                        4: ("Somewhat positive", 80), 5: ("Very negative", 115)})
    data = payloads.question_from("T2", waves, shuffled + tidy, {})
    got = {(data["waves"][w][0], data["answers"][a][2]): n for w, a, n in zip(data["w"], data["a"], data["n"])}
    assert got[(1, "Very negative")] == 115 and got[(1, "Very positive")] == 47 and len(data["answers"]) == 5

    pick = [{**r, "item_label": "rapid delivery matters"} for r in rows(2, {1: ("This one", 30), 2: ("This one", 70)})]
    data = payloads.question_from("AT3", waves[1:], pick, {})
    assert sorted(data["n"]) == [30, 70] and len(data["answers"]) == 2


def test_the_week_before_is_paired_by_answer_label_not_its_code():
    """The E2E check of 28 Nov 2026: 15 and 22 Aug 2022 numbered the same answers differently, and 22 Aug's "Public
    transportation" was compared with another answer's 41.7. Pairs go by label; a reworded answer under its code
    ("Walmart", later "Walmart.com") still pairs."""
    def cell(sid, code, label, qcode="Q2"):
        return {"survey_id": sid, "question_id": sid, "item_id": 0, "option_id": code, "qcode": qcode, "item_label": "",
                "option_code": code, "option_label": label, "dim": "total", "dim_value": "Total", "concept_option_id": None,
                "qtext": qcode}
    now = [cell(2, 1, "Public transportation"), cell(2, 2, "Restaurants"), cell(2, 1, "Walmart.com", "Q9")]
    then = [cell(1, 1, "Restaurants"), cell(1, 2, "Public transportation"), cell(1, 1, "Walmart", "Q9")]
    waves = serving._index(now + then)
    assert serving.counterpart(waves, 2, 1, now[0])["option_label"] == "Public transportation"
    assert serving.counterpart(waves, 2, 1, now[1])["option_label"] == "Restaurants"
    assert serving.counterpart(waves, 2, 1, now[2])["option_label"] == "Walmart"


def test_the_week_before_is_its_own_question_before_a_harmonised_twin():
    """The E2E check of 28 Nov 2026: 15 Jun 2026 asked the GenAI shopping question twice (D16 of 348 people, G6A of 369),
    D16 harmonised to 22 Jun's answers and its own G6A not, so 22 Jun's G6A showed D16's 17.2% as last week's."""
    wording = "which of the following statements best represents your use of genai for shopping"
    def cell(sid, qcode, concept, n, base):
        return {"survey_id": sid, "question_id": f"{sid}{qcode}", "item_id": 0, "option_id": f"{sid}{qcode}1", "qcode": qcode,
                "item_label": "", "option_code": 1, "option_label": "Have used GenAI to shop", "dim": "total", "dim_value": "Total",
                "concept_option_id": concept, "qtext": wording, "n": n, "base_n": base}
    now, twin, own = cell(246, "G6A", 308, 68, 402), cell(515, "D16", 308, 60, 348), cell(515, "G6A", 15457, 69, 369)
    waves = serving._index([now, twin, own])
    assert serving.counterpart(waves, 246, 515, now) is own


def test_rebuilding_a_wave_keeps_its_answers_for_two_cut_crosstabs(csi_db):
    from tests.test_forsta_etl import FakeForsta
    sid = forsta_etl.load_survey(FakeForsta(), "selfserve/58f/260907")
    count = lambda: csi_db.connect().execute(sa.text("SELECT COUNT(*) FROM srv_answer WHERE survey_id = :s"), {"s": sid}).scalar()   # noqa: E731
    before = count()
    serving.build_wave(sid)                       # its srv_wave row is replaced, which cascades to srv_answer
    assert before > 0 and count() == before


def test_serving_rebuild_workers_are_bounded():
    assert serving.serving_worker_count(1) == 1
    assert serving.serving_worker_count(4) == 4
    for invalid in (0, 5, "many", ""):
        with pytest.raises(ValueError, match="1 to 4"):
            serving.serving_worker_count(invalid)
