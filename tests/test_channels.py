"""In store vs online (frontend/src/screens/Channels.tsx) from the ETL's files (etl/weekly_topics.py, config/weekly_topics.yml
topics channels and channels_cn): the figures are the question files' own, 1 Jul 2024 (only in q2's joined part) is
there, China's file holds only China's weeks, and it opens with the US file's menu (api/main.py weekly_topic)."""
import gzip
import json
import re

from etl import weekly_topics
from shared.core import access
from tests.test_access import RULES, call, portal, put, signed  # noqa: F401 — portal is a fixture
from tests.test_weekly_topics import MALE, TOTAL, figure, question

STORE = "Which, if any, of these categories have you bought in a store in the past two weeks?"
GROCERIES, BOOKS = ["Groceries", None, "Groceries"], ["Books, movies, music or video games", None, "Books, movies, music or video games"]


def test_in_store_vs_online_matches_the_question_files_and_keeps_1_july_2024(tmp_path):
    """q2 asked places people avoid in 2023 (Q4 asked in-store then) and in-store from 2024; 1 Jul 2024 asked it under
    another code, so it is only in q2's joined part (missing from the screen until 10 Dec 2026). Q4 asked food retailers
    from 2024: that week stays out. Every in-store cell of the files is the topic's figure, to the decimal."""
    q2 = question(["Which, if any, of these places are you avoiding?", STORE], [[600, "2023-06-05", 1], [725, "2026-11-23", 2]],
                  [GROCERIES, BOOKS, ["Malls", None, "Malls"], ["None of these", None, "None of these"]], [TOTAL, MALE],
                  [(0, 0, 2, 100, 400), (1, 0, 0, 300, 404), (1, 0, 1, 40, 404), (1, 0, 3, 10, 404), (1, 1, 0, 150, 200)])
    q2["joined"] = {"waves": [[741, "2024-07-01", 2]], "w": [0, 0], "c": [0, 1], "a": [0, 0], "n": [280, 140], "b": [400, 198]}
    q4 = question([STORE, "Which, if any, of these retailers have you bought any FOOD products from in the past two weeks?"],
                  [[600, "2023-06-05", 1], [725, "2026-11-23", 2]], [GROCERIES, ["Walmart", None, "Walmart"]], [TOTAL],
                  [(0, 0, 0, 290, 400), (1, 0, 1, 250, 404)])
    online = ["Groceries", None, "Groceries"], [f"{BOOKS[0]} (incl. digital purchases)", None, f"{BOOKS[0]} (incl. digital purchases)"]
    q3 = question(["Which, if any, of these categories have you bought online in the past two weeks?"], [[725, "2026-11-23", 1]],
                  list(online), [TOTAL], [(0, 0, 0, 120, 404), (0, 0, 1, 60, 404)])
    china = question(["Which of these have you purchased in physical stores in the past two weeks?"], [[900, "2026-11-20", 1]], [GROCERIES], [TOTAL], [(0, 0, 0, 330, 550)])
    for family, code, file in (("CSI-US", "q2", q2), ("CSI-US", "Q4", q4), ("CSI-US", "q3", q3), ("CSI-CN", "Q5", china)):
        folder = tmp_path / "api/v1/questions" / family / "tracker"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{code}.json.gz").write_bytes(gzip.compress(json.dumps(file).encode()))
    written = {}
    weekly_topics.publish(tmp_path, lambda path, data: written.setdefault(path.name, data) and 1)
    store, net = written["channels"]["tabs"]
    assert [w[0] for w in store["weeks"]] == [725, 741, 600] and store["answers"] == [GROCERIES[0], BOOKS[0]]   # no Malls, Walmart or None
    for file in (q2, q4):
        for part in filter(None, (file, file.get("joined"))):
            for w, c, a, n, b in zip(*(part[k] for k in ("w", "c", "a", "n", "b"))):
                if re.search("in a store", file["versions"][part["waves"][w][2] - 1]) and file["answers"][a][2] in store["answers"]:
                    assert figure(store, part["waves"][w][0], file["cuts"][c], file["answers"][a][2]) == round(100 * n / b, 1)
    assert figure(store, 741, MALE, "Groceries") == 70.7 and figure(net, 725, TOTAL, online[1][2]) == 14.9
    # the screen pairs an online answer with its in-store one when it is that answer plus " (…)"
    assert all(a in store["answers"] or a.split(" (")[0] in store["answers"] for a in net["answers"])
    china_store = written["channels_cn"]["tabs"][0]
    assert china_store["weeks"] == [[900, "2026-11-20"]] and figure(china_store, 900, TOTAL, "Groceries") == 60.0


def test_china_in_store_vs_online_opens_with_the_us_files_menu(portal, monkeypatch):
    """channels_cn is no menu of its own: whoever has In store vs online (channels) reads it, nobody else."""
    monkeypatch.setattr(access, "MANAGED", {"at": -1e9, "roles": {}})
    monkeypatch.setitem(RULES, "features", [*RULES["features"], "channels"])
    put(portal, "weekly/channels_cn", {"title": "In store vs online", "lede": "", "tabs": []})
    boss, ana = signed("boss@coresight.com"), signed("ana@coresight.com")
    assert call("/api/v1/weekly/channels_cn", ana)[0] == 200
    keep = [f for f in access.profile("ana@coresight.com")["features"] if f != "channels"]
    assert call("/api/v1/admin/roles/person:ana@coresight.com", boss, "PUT", json.dumps({"features": keep}).encode())[0] == 200
    assert call("/api/v1/weekly/channels_cn", ana)[0] == 403
