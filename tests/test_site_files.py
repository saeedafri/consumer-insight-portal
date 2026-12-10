"""The site's files as the API serves them (api/main.py SinglePageApp), on servers without nginx in front (this Mac's
live link): a file the build also gzipped goes out gzipped to a browser that accepts it, plain to one that does not,
and a repeat visit with the same ETag gets a 304. Also the build step that announces the portal's code in its page,
nginx's own rule for the published payloads (deploy/nginx.conf $gz), its cache headers, and how deploy/start.sh runs the
API and the start-up restore beside it."""
import gzip
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from starlette.testclient import TestClient

from api.main import SinglePageApp


def test_gzipped_copy_is_sent_when_the_browser_accepts_it(tmp_path):
    script = b"console.log('chart library');" * 200
    (tmp_path / "chart.js").write_bytes(script)
    (tmp_path / "chart.js.gz").write_bytes(gzip.compress(script))
    client = TestClient(SinglePageApp(directory=tmp_path, html=True))

    packed = client.get("/chart.js", headers={"Accept-Encoding": "gzip"})
    assert packed.status_code == 200 and packed.headers["content-encoding"] == "gzip"
    assert packed.content == script and "javascript" in packed.headers["content-type"]   # the client unzips it
    assert int(packed.headers["content-length"]) < len(script) / 10

    plain = client.get("/chart.js", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers and plain.content == script
    assert plain.headers["vary"] == packed.headers["vary"] == "Accept-Encoding"

    again = client.get("/chart.js", headers={"Accept-Encoding": "gzip", "If-None-Match": packed.headers["etag"]})
    assert again.status_code == 304


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed: the image build runs this script itself")
def test_build_announces_the_portal_code_the_first_scripts_load(tmp_path):
    """frontend/scripts/preload-portal.mjs (npm run build): the files named inside the page's first scripts are
    preloaded from the page's <head>; files the HTML already names are not repeated; the page's own async scripts are
    asked at high priority (Chrome held them 0.5-1.1 s behind /me and /waves, 10 Dec 2026)."""
    chunks = tmp_path / "out/_next/static/chunks"
    chunks.mkdir(parents=True)
    (chunks / "runtime.js").write_text('load("static/chunks/portal.js", "static/chunks/portal.css", "static/chunks/runtime.js")')
    (chunks / "portal.js").write_text("")
    (tmp_path / "out/app").mkdir()
    page = tmp_path / "out/app/index.html"
    page.write_text('<!DOCTYPE html><html><head><script src="/_next/static/chunks/runtime.js" async=""></script></head></html>')
    script = Path(__file__).resolve().parents[1] / "frontend/scripts/preload-portal.mjs"
    subprocess.run(["node", str(script)], cwd=tmp_path, check=True, capture_output=True)
    html = page.read_text()
    assert '<head><link rel="preload" as="script" href="/_next/static/chunks/portal.js"/>' in html
    assert '<link rel="preload" as="style" href="/_next/static/chunks/portal.css"/>' in html
    assert html.count("runtime.js") == 1 and 'runtime.js" async="" fetchpriority="high">' in html


def test_a_missing_file_is_a_404_and_is_not_cached_for_a_year(tmp_path, monkeypatch):
    """The Python file server (servers without nginx): only a path with no file ending is the app's page; a missing
    script is a 404; and the immutable one-year cache header (api/main.py every_request) goes only on files that exist."""
    import api.main as main
    monkeypatch.setattr(main, "WEB", tmp_path)   # the folder the app fallback looks in
    (tmp_path / "404.html").write_text("not found")   # the Next.js build has one: StaticFiles answers a miss with it
    (tmp_path / "app").mkdir()
    (tmp_path / "app/index.html").write_text("<html>portal</html>")
    (tmp_path / "_next/static").mkdir(parents=True)
    (tmp_path / "_next/static/real.js").write_text("1")
    web = main.FastAPI()
    web.middleware("http")(main.every_request)
    web.mount("/", SinglePageApp(directory=tmp_path, html=True))
    client = TestClient(web)
    assert client.get("/app/w/530/").text == "<html>portal</html>"
    assert client.get("/app/missing.js").status_code == 404
    hit = client.get("/_next/static/real.js")
    assert hit.status_code == 200 and "immutable" in hit.headers["cache-control"]
    miss = client.get("/_next/static/nope.js")
    assert miss.status_code == 404 and "immutable" not in miss.headers.get("cache-control", "")


def test_a_location_that_picks_a_stored_file_names_its_captures():
    """$gz comes from a regex map, and working it out empties a location's numbered captures ($1): nginx then looked for
    /api/v1/.json.gz and sent every wave book, question file, dashboard and view to the API (22-27 Nov 2026, found by
    running the locations in a test nginx: 7 of 9 files missed, 9 of 9 served once named). Named captures survive it."""
    locations = (Path(__file__).resolve().parents[1] / "deploy" / "cip_locations.conf").read_text()
    picks = [line for line in locations.splitlines() if "try_files" in line and "$gz" in line]
    assert len(picks) == 8 and not [line for line in picks if re.search(r"\$\d", line)]


def test_nginx_sends_a_stored_gzip_payload_only_to_a_client_that_accepts_gzip():
    """A plain client (Python's urllib, some tools) was sent gzip bytes it could not read (21 Nov 2026 API test):
    every pre-gzipped payload is picked by $gz, which names no file unless the request accepts gzip."""
    deploy = Path(__file__).resolve().parents[1] / "deploy"
    assert re.search(r"map \$http_accept_encoding \$gz \{ ~\*gzip \.gz; default \.plain; \}", (deploy / "nginx.conf").read_text())
    locations = (deploy / "cip_locations.conf").read_text()
    # 7: the weekly topic screens' files (api/v1/weekly/<topic>, 27 Nov 2026) joined the six; 8: a tracker's history (10 Dec);
    # a topic's tab (api/v1/weekly/<topic>/<tab>, 11 Dec) shares the topic's location: an optional named capture, checked
    # in a local nginx (whole topic and tab served, an unknown tab and a plain client sent to the API)
    assert ".json.gz @api" not in locations and locations.count(".json$gz @api") == locations.count("add_header Content-Encoding gzip") == 8
    assert "try_files /published/current/api/v1/weekly/$cip_topic$cip_tab.json$gz @api;" in locations


def test_the_api_keeps_idle_connections_longer_than_nginx_reuses_them():
    """gunicorn's 2 s default keep-alive against nginx's 60 s upstream reuse: nginx sent requests down connections the
    API had just closed, and a POST (Ask, an export, a save) failed as 502 "busy" (performance audit, 11 Dec 2026)."""
    deploy = Path(__file__).resolve().parents[1] / "deploy"
    api = int(re.search(r"--keep-alive (\d+)", (deploy / "start.sh").read_text()).group(1))
    upstream = re.search(r"upstream api \{[^}]*\}", (deploy / "nginx.conf").read_text()).group(0)
    reuse = re.search(r"keepalive_timeout (\d+)s", upstream)
    assert api > (int(reuse.group(1)) if reuse else 60)   # nginx's default upstream keepalive_timeout is 60 s


def test_proxied_answers_carry_one_cache_control_and_vary_on_encoding():
    """The API's own "private, max-age=60" went out beside nginx's "private, no-cache" on every proxy-cached answer, and
    gzip without Vary let a shared cache hand gzip to a client that cannot unzip it (performance audit, 11 Dec 2026)."""
    deploy = Path(__file__).resolve().parents[1] / "deploy"
    assert re.search(r"^\s*gzip_vary on;", (deploy / "nginx.conf").read_text(), re.M)
    blocks = re.findall(r"location [^{]*\{.*?\n\}", (deploy / "cip_locations.conf").read_text(), re.S)
    cached = [b for b in blocks if "proxy_cache data;" in b]
    assert len(cached) == 2 and all("proxy_hide_header Cache-Control;" in b for b in cached)


def test_the_start_up_restore_runs_below_the_api():
    """The restore after a new image rebuilds the views for ~3 min of the one core while the new API is cold: it runs at
    nice 10 like the full publish it falls back to (performance audit, 11 Dec 2026)."""
    start = (Path(__file__).resolve().parents[1] / "deploy" / "start.sh").read_text()
    assert "nice -n 10 python -m etl.publish --restore" in start and "|| nice -n 10 python -m etl.publish;" in start

def test_calculations_guide_carries_text_only():
    """frontend/src/guide.json goes into the app's code, a static file nginx sends without sign-in: it may explain
    figures but never carry them. Worked examples are drawn live from the signed-in API (screens/Calculations.tsx)."""
    text = (Path(__file__).resolve().parents[1] / "frontend/src/guide.json").read_text(encoding="utf-8")
    assert not re.search(r'"(example|calc|inputs|source)"\s*:', text)
    assert not re.search(r"[\w.]+@[\w-]+\.\w+|/Volumes/|localhost:\d+|published/current", text)
