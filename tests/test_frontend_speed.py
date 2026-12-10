"""The portal's speed fixes of 11 Dec 2026 (the performance audit), checked in the frontend's source: each test fails if
the change it guards is undone. Read as text, like tests/test_access.py reads the left menu: the screens are React code
with no browser in the test suite, so the check is that the code still asks early, reuses what it has and redraws less.
Who runs it: pytest, with the rest of tests/."""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"


def read(path: str) -> str:
    """A frontend file's source text, by its path under frontend/."""
    return (FRONTEND / path).read_text()


def test_home_asks_for_its_glance_and_book_with_the_html():
    """Home (/app/) draws "This week at a glance" and the newest US weekly wave's book: both are asked by the page's
    first script (app/app/layout.tsx), picked by the same rule Home uses, and taken up by src/api.ts get()."""
    layout = read("app/app/layout.tsx")
    assert '"/app": ["/api/v1/glance"]' in layout
    home_book = re.search(r'w\.survey_family === "CSI-US" && w\.study_type === "tracker" && w\.rows_built !== 0', layout)
    assert home_book, "the newest CSI-US tracker book is not asked early on Home"
    assert re.search(r'ask\("/api/v1/waves/" \+ \w+\.survey_id \+ "/book"\)', layout)
    assert "takeEarly(url)" in read("src/api.ts")


def test_a_weekly_topic_screen_downloads_only_the_tab_it_shows():
    """Activities & retailers downloaded its three tabs (307 KB gzipped) to show one (Activities, 112 KB): the screen asks
    for the tab in the address, else `first` (etl/weekly_topics.py tab_keys), and the page's first script asks the same
    address with the HTML (11 Dec 2026)."""
    weekly, api, layout = read("src/screens/Weekly.tsx"), read("src/api.ts"), read("app/app/layout.tsx")
    assert 'useWeeklyTab(useLocation().pathname.split("/")[1], params.get("t"))' in weekly and "useWeeklyTopic" not in weekly
    tab_hook = api[api.index("export const useWeeklyTab"):]
    assert "/api/v1/weekly/${encodeURIComponent(topic)}/${key}" in tab_hook
    assert 'name.toLowerCase().replace(/\\W+/g, "_") : "first"' in tab_hook
    assert '"/app/activities": ["/api/v1/weekly/activities"]' not in layout
    assert 'ask("/api/v1/weekly/" + topic[1] + "/" + (tab ? tab.toLowerCase().replace(/\\\\W+/g, "_") : "first"))' in layout


def test_home_screen_code_starts_downloading_first():
    """/app/ is Home (the Survey Library moved to /app/library): its code is the one fetched before the router runs."""
    main = read("src/main.tsx")
    assert re.search(r'location\.pathname\)\) void import\("\./screens/Home"\)', main)
    assert 'void import("./screens/Library")' not in main


def test_weighting_toggle_reuses_the_unweighted_book():
    """Weighted figures are made from the cached unweighted book (no second download, no loading state)."""
    api = read("src/api.ts")
    use_book = api[api.index("const bookQuery"):api.index("/** One \"at a glance\" block")]
    assert 'ensureQueryData' in use_book and 'structuredClone' in use_book
    assert 'initialData' in use_book and 'getQueryData<Book>(["book", id, false])' in use_book
    assert "bookOf(id, weighted)" not in api


def test_forbidden_and_missing_are_not_retried():
    api = read("src/api.ts")
    retry = re.search(r"retry: \(count, error\) => (.+)", api).group(1)
    assert "Busy" in retry and "403" in retry and "404" in retry


def test_question_file_is_asked_without_waiting_for_the_book():
    """Trends, Compare and Audiences ask for the question file with the wave from the list of waves and the code in the
    address, so it downloads beside the book, not after it."""
    for screen in ("Trends", "Compare", "Audience"):
        code = read(f"src/screens/{screen}.tsx")
        assert "useQuestion(book?.wave" not in code and "useQuestion(familySize > 1 ? book?.wave" not in code, screen
        assert "question?.id ?? code" in code, screen
        assert "waves?.find(w => w.survey_id === id)" in code or "waves.find(w => w.survey_id === id)" in code, screen


def test_typing_in_ask_does_not_redraw_earlier_charts():
    ask = read("src/screens/Ask.tsx")
    assert re.search(r"useMemo\(\(\) => layout \? layoutOption\(layout\.chart\)", ask)
    assert "option={layoutOption(" not in ask and "option={option(" not in ask


def test_crosstab_hover_redraws_only_the_card():
    """The hover card keeps its own state (HoverCard): a mouse move redraws the card, not every table; a cell's card
    body is built only when it is hovered."""
    crosstab = read("src/screens/Crosstab.tsx")
    assert "function HoverCard" in crosstab
    hook = crosstab[crosstab.index("function useHover"):crosstab.index("function HoverCard")]
    assert "useState" not in hook
    assert "{...hover(() =>" in crosstab and "{...on(() =>" in crosstab


def test_library_filter_defers_the_list():
    library = read("src/screens/Library.tsx")
    assert "useDeferredValue(text)" in library
    assert re.search(r"const rows = useMemo\(", library)


def test_trackers_week_comes_from_the_history_it_already_has():
    """A week's dashboard is taken from the tracker's history file when it is loaded (Trackers): no second request."""
    api = read("src/api.ts")
    query = api[api.index("export const dashboardQuery"):api.index("export const useDashboard ")]
    assert 'getQueryData<Record<number, Dashboard>>(["dashboard-history", code])' in query


def test_logs_search_asks_once_after_typing():
    logs = read("src/screens/Logs.tsx")
    raw = logs[logs.index("function RawLogs"):]
    assert "useEffect(() => { setPage(1); }, [source, q]);" not in raw
    assert re.search(r"setTimeout\(\(\) => \{ setQ\(typed\); setPage\(1\); \}, 250\)", raw)


def test_public_header_fits_1024_pixels():
    """At 1024 px the public header's links, Sign in and Request access fit (they ran 5 px past the edge, 11 Dec 2026):
    its parts closer below 1100 px, the name beside the logo hidden below 1020 px, the links below 900 px."""
    css = read("app/(site)/site.css")
    assert "@media (max-width: 1100px) { .site-head { gap: 12px; } .site-links a { padding: 8px 6px; } }" in css
    assert "@media (max-width: 1020px) { .site-brand span { display: none; } }" in css
