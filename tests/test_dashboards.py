"""The sample dashboard's backend builder (api/dashboards.py): its comparison rules: which wave is "prior week" and "last year", and the flags
that stop a reader comparing unlike bases (the 2026 Holiday XM1 routing change, wave 2 → 3)."""
from datetime import date

from api import dashboards

CFG = {"small_base": 50}
WAVES = [
    {"survey_id": None, "season": 2025, "series_wave_no": 1, "launched_on": date(2025, 10, 13), "qualified": None},
    {"survey_id": 240, "season": 2025, "series_wave_no": 3, "launched_on": date(2025, 10, 27), "qualified": 402},
    {"survey_id": 266, "season": 2026, "series_wave_no": 2, "launched_on": date(2026, 10, 5), "qualified": 401},
    {"survey_id": 412, "season": 2026, "series_wave_no": 3, "launched_on": date(2026, 10, 12), "qualified": 404},
]


def test_prior_is_previous_wave_and_last_year_is_same_calendar_week():
    prior, ly = dashboards.comparisons(WAVES, WAVES[3])
    assert prior["survey_id"] == 266
    assert ly["launched_on"] == date(2025, 10, 13) and ly["survey_id"] is None   # hibernated: reported, not skipped


def test_last_year_by_the_databank_rule_is_the_same_wave_number_of_last_season():
    prior, ly = dashboards.comparisons(WAVES, WAVES[3], "same_wave_number")
    assert prior["survey_id"] == 266 and ly["survey_id"] == 240                # wave 3 2025 (27 Oct), loaded


def test_routing_change_is_flagged_and_small_bases_are_marked():
    wave, prior = WAVES[3], WAVES[2]
    row = dashboards.metric("bought_7d", "BOUGHT", (125, 404), (92, 149), None, (wave, prior, None), CFG)
    assert round(row["pct"], 1) == 30.9 and round(row["prior_pct"], 1) == 61.7
    assert row["flags"] == "base_changed_prior,ly_missing"    # 149/401 asked last week vs 404/404 now
    small = dashboards.metric("started_by_generation", "GenZ", (20, 42), (19, 40), None, (wave, prior, None), CFG, "GenZ")
    assert small["flags"].startswith("small_base") and "base_changed_prior" not in small["flags"]


def test_share_sums_answer_codes_over_the_question_base():
    cube = {(412, "XM3", "total", "Total"): {"base": 404, "built_at": None, "answers": {"1": 222, "2": 117, "3": 32, "4": 33}}}
    assert dashboards.share(cube, WAVES[3], "XM3", [2, 3]) == (149, 404)        # started = still shopping + finished
    assert dashboards.share(cube, WAVES[0], "XM3", [1]) is None                 # wave not loaded


def test_monthly_topic_last_year_is_the_nearest_wave_about_a_year_earlier():
    topic = [{"survey_id": s, "season": None, "series_wave_no": n, "launched_on": d, "qualified": 400}
             for s, n, d in [(433, 4, date(2025, 9, 29)), (440, 5, date(2025, 10, 27)), (258, 16, date(2026, 8, 31)), (235, 17, date(2026, 9, 28))]]
    prior, ly = dashboards.comparisons(topic, topic[3], "nearest_year_ago")
    assert prior["survey_id"] == 258 and ly["survey_id"] == 433
    assert dashboards.comparisons(topic, topic[1], "nearest_year_ago")[1] is None   # nothing within a month of a year ago


def test_significance_matches_the_two_proportion_z_test():
    assert dashboards.significant(55.0, 400, 45.0, 400)          # 10 pts on 400 each: p ≈ 0.005
    assert not dashboards.significant(52.0, 400, 50.0, 400)      # 2 pts: noise
    assert not dashboards.significant(50.0, 0, 40.0, 400)


def test_takeaways_mention_only_significant_comparable_changes():
    cfg = {"tiles": [{"code": "hurts", "label": "Tariffs hurt me", "head": "Tariffs", "say": "say tariffs hurt them"}],
           "lists": [], "segments": []}
    row = {"metric_code": "hurts", "segment": "Total", "rank_no": 0, "label": "x", "pct": 44.0, "base_n": 400,
           "prior_pct": 60.0, "prior_base_n": 400, "ly_pct": 43.0, "ly_base_n": 400, "flags": "", "sig": {"prior"}}
    assert dashboards.takeaways([row], cfg) == ["Tariffs: 44% say tariffs hurt them (down 16.0 pts vs the previous wave; 43% a year ago)."]
    assert dashboards.takeaways([{**row, "sig": set()}], cfg) == ["Tariffs: 44% say tariffs hurt them (43% a year ago)."]   # not significant
    tf1 = {**row, "prior_week": "2026-09-28"}   # 26 Oct 2026 asked no TF1: it compares with 28 Sep, and says so
    assert dashboards.takeaways([tf1], cfg, "2026-10-26") == [
        "Tariffs: 44% say tariffs hurt them (down 16.0 pts vs 28 Sep 2026; 43% a year ago)."]
    row["flags"] = "base_changed_prior"
    assert dashboards.takeaways([row], cfg) == ["Tariffs: 44% say tariffs hurt them (43% a year ago)."]


def test_each_list_carries_its_heading_for_the_trackers_excel_tabs():
    """The tracker's Excel names a list's tab by its heading (Top platforms), not its code (top): 27 Nov 2026."""
    board = dashboards.payload({"dashboard_code": "social_commerce", "wave": None, "prior": None, "ly": None, "waves": [],
                                "cube_built_at": None}, [])
    assert board["list_heads"]["top"] == "Top platforms" and set(board["list_heads"]) == set(board["lists"])


def test_a_published_dashboard_file_gains_its_list_headings_at_the_next_publish(tmp_path):
    """A stored build has no headings until its tracker's next week is built; write_views gives them at the next
    publish or deploy (27 Nov 2026), and leaves a file that already has them alone."""
    import gzip
    import json
    from etl.publish import write
    path = tmp_path / "api/v1/dashboards/social_commerce/1.json.gz"
    path.parent.mkdir(parents=True)
    path.write_bytes(gzip.compress(json.dumps({"title": "Social Commerce", "lists": {"top": []}}).encode()))
    assert dashboards.name_lists(tmp_path, write) > 0
    doc = json.loads(gzip.decompress(path.read_bytes()))
    assert doc["list_heads"]["top"] == "Top platforms" and doc["title"] == "Social Commerce"
    assert dashboards.name_lists(tmp_path, write) == 0


def test_each_figure_is_rounded_once_from_its_counts():
    """28 Nov 2026 check: 46 of 342 (13.4503%) showed 13.4 after rounding to 3 decimals and then 1; a change of 50/404
    against 118/401 showed -17.0 (the 3-decimal values' difference), exact -17.05."""
    wave, prior = WAVES[3], WAVES[2]
    row = dashboards.metric("shop_used", "Have shopped with GenAI", (46, 342), (118, 401), None, (wave, prior, None), CFG)
    board = dashboards.payload({"dashboard_code": "genai", "wave": wave, "prior": prior, "ly": None, "waves": [], "cube_built_at": None}, [row])
    assert board["tiles"]["shop_used"]["pct"] == 13.5
    row = dashboards.metric("shop_used", "Have shopped with GenAI", (50, 404), (118, 401), None, (wave, prior, None), CFG)
    board = dashboards.payload({"dashboard_code": "genai", "wave": wave, "prior": prior, "ly": None, "waves": [], "cube_built_at": None}, [row])
    assert board["tiles"]["shop_used"]["vs_prior"] == -17.1


def test_a_change_is_significant_by_the_pair_it_compares():
    """The takeaways' "significant" tests the two weeks a figure compares (z-test, Benjamini-Hochberg over the
    dashboard's changes), not the ETL's previous weekly survey: 28 Nov 2026 check."""
    def row(pct, base, prior_pct, prior_base, flags=""):
        return {"segment": "Total", "n": pct / 100 * base, "base_n": base, "pct": pct, "prior_pct": prior_pct,
                "prior_base_n": prior_base, "ly_pct": None, "ly_base_n": None, "flags": flags}
    rows = [row(55.0, 400, 45.0, 400), row(52.0, 400, 50.0, 400), row(55.0, 400, 45.0, 400, "base_changed_prior"),
            row(60.0, 25, 20.0, 400), {**row(55.0, 400, 45.0, 400), "segment": "GenZ"}]
    dashboards.mark_significant(rows)
    assert [r["sig"] for r in rows] == [{"prior"}, set(), set(), set(), set()]   # 10 pts on 400: p ≈ 0.005; 2 pts: noise;
    # a changed base, under TEST_BASE people, and a group split are never tested


class Questions:
    """A database connection that answers question_codes()' query: (survey_id, qcode, qtype, wording, value code,
    label) rows, only those of the weeks and codes asked for."""
    def __init__(self, rows):
        self.rows = rows

    def execute(self, _, params):
        return [r for r in self.rows if r[0] in params["s"] and r[1] in params["q"]]


def test_glp1_reads_each_question_from_the_weeks_that_asked_it(monkeypatch):
    """28 Nov 2026 check. GLP-1's 10 Nov 2025 (446) reused GP2-GP5 for other questions (GP4, GP5 single-choice) and asked
    "Are you currently using a GLP-1 drug" as D12: its lists showed option codes ("2: 48.4%"), and 16 Nov 2026 (688)
    took it as last year for every question, so every list row read "last year 0.0%" (+45.3 pts). Now 446's using
    figure is read from D12, its GP codes are not read, each question compares with the weeks that asked it (lists: last
    year 20 Oct 2025, previous wave 21 Sep 2026, named), and an answer last year did not offer has no comparison."""
    from etl.harmonise import normalise_text
    def wave(sid, day):
        return {"survey_id": sid, "season": None, "series_wave_no": 0, "launched_on": date.fromisoformat(day),
                "wave_date": date.fromisoformat(day), "qualified": 400, "survey_family": "CSI-US", "study_type": "tracker"}
    monkeypatch.setattr(dashboards, "series", lambda conn, module: [
        wave(441, "2025-10-20"), wave(446, "2025-11-10"), wave(265, "2026-09-21"), wave(415, "2026-10-19"), wave(688, "2026-11-16")])
    using = "Are you currently using a GLP-1 drug like Ozempic?"
    usual = [("GP1", "single", using, 1, "Yes"), ("GP2", "single", "Why are you currently taking a GLP-1 drug?", 1, "Weight loss"),
             ("GP3", "single", "Are you eating more or less compared to before taking GLP-1 medication?", 4, "Less"),
             ("GP4", "multi", "In which, if any, of the following ways do you eat less due to weight loss medication?", None, None),
             ("GP5", "multi", "Which of the following statements apply to you since taking GLP-1 medication?", None, None)]
    questions = [(sid, *q) for sid in (441, 265, 688) for q in usual] + [(415, *usual[0])] + [
        (446, "D12", "single", using, 1, "Yes"),
        (446, "GP2", "single", "Since starting a GLP-1 medication, how has the number of items in your grocery basket changed?", 1, "Fewer items"),
        (446, "GP4", "single", "In an average month, how much do you spend on your GLP-1 medication?", 1, "Less than $100"),
        (446, "GP5", "single", "Would you consider purchasing private-label products formulated for GLP-1 users?", 1, "Yes, definitely")]
    index: dict = {}
    for sid, code, _, wording, *_ in questions:
        if (sid, code, wording) not in index.setdefault(normalise_text(wording), []):
            index[normalise_text(wording)].append((sid, code, wording))
    monkeypatch.setattr(dashboards, "wordings", lambda family, study_type: index)
    nutrition, vitamins = "I am paying more attention to the nutritional content", "I have started taking more vitamins and supplements"
    def cell(base, **answers):
        return {"base": base, "built_at": "2026-11-26 17:23:00", "flags": {}, "answers": answers}
    served = {(441, "GP5"): cell(75, **{nutrition: 27}), (265, "GP5"): cell(70, **{nutrition: 28}),
              (688, "GP5"): cell(64, **{nutrition: 29, vitamins: 20}), (446, "GP5"): cell(62, **{"1": 18, "2": 30, "3": 14}),
              (446, "D12"): cell(402, **{"1": 70}), (415, "GP1"): cell(401, **{"1": 60}), (688, "GP1"): cell(404, **{"1": 64})}
    monkeypatch.setattr(dashboards, "cells", lambda conn, codes, dims: {
        (sid, filed, "total", "Total"): served[(sid, code)] for (sid, code), filed in codes.items() if (sid, code) in served})
    conn = Questions(questions)

    header, rows = dashboards.compute(conn, "glp1", 688)
    assert (header["prior"]["survey_id"], header["ly"]["survey_id"]) == (415, 446)
    board = dashboards.payload(header, rows)
    assert (board["tiles"]["using"]["ly_pct"], board["tiles"]["using"]["ly_week"]) == (17.4, None)   # 70 of 402, from D12
    top, second = board["lists"]["changes"]
    assert (top["label"], top["pct"], top["ly_pct"], top["vs_ly"], top["ly_week"]) == (nutrition, 45.3, 36.0, 9.3, "2025-10-20")
    assert top["prior_week"] == "2026-09-21" and top["vs_prior"] == 5.3   # 415 asked GP1 only: GP5 compares with 265
    assert (second["label"], second["ly_pct"], second["vs_ly"]) == (vitamins, None, None)   # not offered in 441: not 0 %
    assert board["wave"]["wave_no"] == 5
    assert board["takeaways"][1] == (f"Since starting: {nutrition} (45%), {vitamins} (31%) are the top changes among users (n=64).")
    # (before: "Biggest significant move vs last year: ... vitamins ... (+31.2 pts" against a 0 % it never had)
    own = dashboards.payload(*dashboards.compute(conn, "glp1", 446))
    assert own["tiles"]["using"]["pct"] == 17.4 and own["lists"]["changes"] == []   # GP5 there asked something else


def test_a_week_no_longer_on_a_tracker_is_unpublished(csi_db, monkeypatch):
    """28 Nov 2026 check: GLP-1's 10 Nov 2025 stayed published after a rebuild found nothing to show, so the next publish
    would have sent its old lists again. A week built empty, or no longer in the module, loses its published pointer;
    another dashboard's are left alone."""
    with csi_db.begin() as conn:
        for sid in (446, 999):
            conn.exec_driver_sql(f"INSERT INTO cip_survey (survey_id, forsta_host, forsta_path, title, wave_label)"
                                 f" VALUES ({sid}, 'h', 'p{sid}', 't', 'w{sid}')")
        for build_id, code, sid in [(1, "glp1", 446), (2, "glp1", 999), (3, "genai", 999)]:
            conn.exec_driver_sql(f"INSERT INTO cip_dash_build (build_id, dashboard_code, survey_id) VALUES ({build_id}, '{code}', {sid})")
            conn.exec_driver_sql(f"INSERT INTO cip_dash_published (dashboard_code, survey_id, build_id) VALUES ('{code}', {sid}, {build_id})")
    monkeypatch.setattr(dashboards, "series", lambda conn, module: [{"survey_id": 446}])
    monkeypatch.setattr(dashboards, "compute", lambda conn, code, survey_id: ({}, []))   # 446 has nothing to show
    assert dashboards.build_all("glp1") == []
    with csi_db.connect() as conn:
        assert conn.exec_driver_sql("SELECT dashboard_code, survey_id FROM cip_dash_published").all() == [("genai", 999)]


def test_a_week_that_routed_nobody_to_a_question_is_not_its_comparison(monkeypatch):
    """The E2E check of 28 Nov 2026: footwear's 1 Jun 2026 listed FW2 (retailers) but routed nobody to it, and 8 Jun's
    retailer list showed no change instead of one against 9 Mar, the last week that asked it of anyone."""
    def wave(sid, day):
        return {"survey_id": sid, "season": None, "series_wave_no": 0, "launched_on": date.fromisoformat(day),
                "wave_date": date.fromisoformat(day), "qualified": 400, "survey_family": "CSI-US", "study_type": "tracker"}
    monkeypatch.setattr(dashboards, "series", lambda conn, module: [wave(479, "2026-03-09"), wave(504, "2026-06-01"), wave(513, "2026-06-08")])
    monkeypatch.setattr(dashboards, "wordings", lambda family, study_type: {})
    bought, retailers = "Have you purchased any footwear in the past three months?", "Which retailers have you purchased footwear from?"
    conn = Questions([(sid, code, kind, wording, value, label) for sid in (479, 504, 513) for code, kind, wording, value, label in
                      (("FW1", "single", bought, 1, "Yes"), ("FW2", "multi", retailers, None, None))])
    served = {(479, "FW1"): (400, {"1": 200}), (504, "FW1"): (402, {"1": 210}), (513, "FW1"): (404, {"1": 211}),
              (479, "FW2"): (200, {"Walmart": 40}), (513, "FW2"): (211, {"Walmart": 65})}   # 504: FW2 listed, nobody asked
    monkeypatch.setattr(dashboards, "cells", lambda conn, codes, dims: {
        (sid, filed, "total", "Total"): {"base": base, "built_at": "2026-11-26 17:23:00", "flags": {}, "answers": answers}
        for (sid, code), filed in codes.items() if (sid, code) in served for base, answers in [served[(sid, code)]]})
    board = dashboards.payload(*dashboards.compute(conn, "footwear", 513))
    walmart = board["lists"]["top"][0]
    assert (walmart["label"], walmart["prior_week"], walmart["vs_prior"]) == ("Walmart", "2026-03-09", 10.8)   # 30.8% vs 20.0%
    assert board["tiles"]["bought"]["vs_prior"] == 0.0   # the tile compares with 1 Jun, which asked FW1


def test_a_trackers_every_week_is_published_in_one_file(tmp_path):
    """The Trackers page reads every week from history.json.gz in one request, not one per week (42 for GenAI on staging,
    10 Dec 2026); the next publish's history and list headings never read that file as a week."""
    import gzip
    import json
    from etl.publish import write
    folder = tmp_path / "api/v1/dashboards/social_commerce"
    folder.mkdir(parents=True)
    for sid in (410, 415):
        (folder / f"{sid}.json.gz").write_bytes(gzip.compress(json.dumps({"title": "Social Commerce", "wave": {"survey_id": sid}}).encode()))
    dashboards.name_lists(tmp_path, write)
    assert dashboards.write_histories(tmp_path, write) > 0
    dashboards.name_lists(tmp_path, write)
    dashboards.write_histories(tmp_path, write)
    history = json.loads(gzip.decompress((folder / "history.json.gz").read_bytes()))
    assert {k: d["wave"]["survey_id"] for k, d in history.items()} == {"410": 410, "415": 415}
    assert history["415"]["list_heads"]["top"] == "Top platforms"   # the weeks as served, with their headings


def test_each_trackers_history_is_written_before_the_next_trackers_weeks_are_read(tmp_path, monkeypatch):
    """Every tracker's weeks were held at once until the last history was written (Dec 2026 audit): one at a time now."""
    import gzip
    import json
    from pathlib import Path
    for code in ("genai", "social_commerce"):
        (tmp_path / f"api/v1/dashboards/{code}").mkdir(parents=True)
        for sid in (410, 415):
            (tmp_path / f"api/v1/dashboards/{code}/{sid}.json.gz").write_bytes(gzip.compress(json.dumps({"wave": sid}).encode()))
    events, real = [], Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: events.append(f"read {self.parent.name}") or real(self))
    dashboards.write_histories(tmp_path, lambda path, data: events.append(f"write {path.parent.name}") or 1)
    codes = [e.split()[1] for e in events if e.startswith("write")]
    assert sorted(codes) == ["genai", "social_commerce"]
    assert events == [e for code in codes for e in (f"read {code}", f"read {code}", f"write {code}")]   # its weeks, its history
