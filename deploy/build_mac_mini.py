"""Writes weekly_forsta.py for the pipeline Mac mini: ONE Python file that carries every CIP file the weekly Forsta loader
needs, as plain readable text, and runs the server's schedule. The manager gets only that file. This builder stays here: when the CIP code
changes, run it again so the Mac mini's file carries the new code (nothing in the repo moves).

    python deploy/build_mac_mini.py --source ../cip-stg --out ~/Downloads/cip-mac-mini

Packed (what scripts/weekly_forsta.py reaches, traced 14 Dec 2026): etl/, shared/, api/ (topic dashboards, the team's
alerts), config/ (the rules), sql/ (tables made on first use), the database's SSL certificate, scripts/init_db.py,
deploy/archive-log.py (logs past 20 MB) and requirements.txt (installed on first start).
"""
from __future__ import annotations

import argparse
import subprocess
from datetime import date
from pathlib import Path

PACKED = ["etl", "shared", "api", "config", "sql", "scripts/weekly_forsta.py", "scripts/init_db.py",
          "deploy/archive-log.py", "DigiCertGlobalRootG2.crt.pem", "requirements.txt"]

# The Mac mini's file: everything below is written out as is, with BUILD and the files filled in. Standard library only, so
# it runs on a bare python3 and installs the rest itself.
SINGLE_FILE = r'''#!/usr/bin/env python3
"""CIP weekly Forsta loader for the pipeline Mac mini. One file: fill in the settings below, then run it and leave it running.

    python3 weekly_forsta.py

On start it checks the settings, writes the CIP files it carries (the end of this file) into ~/cip-etl (the stg-deploy code byte for byte, so
every step and speed-up of a load is the server's), installs the Python packages it needs into ~/cip-etl/.venv (first
start and each new version of this file, about a minute), checks that the database and Forsta answer, then runs the
staging server's schedule (deploy/etl-loop.sh) in UTC until stopped:
  the load run at each CIP_ETL_RUNS slot (Mon 12:00 = 17:30 IST: on a launch Monday it watches the new wave every 30
  minutes for up to 54 h; Tue-Sun 03:30 = 09:00 IST), a check every 30 minutes (a closed survey loads within 30
  minutes), the watchdog hourly at :05 (emails if a run is stuck or missing), Forsta's fieldwork records daily at 02:40,
  the China survey from SharePoint every 10 minutes once its settings are filled, logs past 20 MB zipped for good.
Logs: ~/cip-etl/logs/ (etl-loop.log is the loader's). Stop with Ctrl-C; a load already started finishes on its own.
Starting it twice is safe: the second copy sees the first and stops.
Keep the Mac awake and this user logged in (System Settings: automatic login; `sudo pmset -a sleep 0`).
The portal's own files are built on the web server: it shows a load made here once the server's check republishes.
"""
# ============================== Settings: fill these in ==============================
# Each may instead be set as an environment variable of the same name, which wins.

# Required
FORSTA_API_KEY = ""                     # Forsta (Decipher) API key; one of the Mac mini's own is fine
STG_DB_HOST = ""                        # the staging database (Azure MySQL, private address: needs a route from here)
STG_DB_NAME = ""
STG_DB_USER = ""                        # the account that writes (cip_etl)
STG_DB_PASSWORD = ""
TEAMS_WEBHOOK_URL = ""                  # failures and launch-day messages; with the email, the only way a failure is heard
EMAIL_PASSWORD = ""                     # the dataautomation@coresight.com mailbox

# Must equal the staging server's value (empty only if the server has none): panel ids are stored as keyed hashes with
# it, so a different value would store the same people under new keys
CIP_RESPONDENT_SALT = ""

# Optional: these are the server's defaults
APP_DB_USER = ""                        # read-only account (cip_app); empty: the writing account reads too
APP_DB_PASSWORD = ""
FORSTA_HOST = "se1.decipherinc.com"
FORSTA_TIMEOUT_SECONDS = "120"
FORSTA_MAX_RETRIES = "4"
STG_DB_PORT = "3306"
STG_DB_SSL_CA = "DigiCertGlobalRootG2.crt.pem"
DB_POOL_SIZE = "10"
DB_MAX_OVERFLOW = "20"
DB_POOL_TIMEOUT = "10"
INGEST_BATCH_SIZE = "2000"
EMAIL_FROM = "dataautomation@coresight.com"
EMAIL_SMTP = "smtp.office365.com"
EMAIL_PORT = "587"
NOTIFY_ON_EMPTY = ""                    # "1": also email after a run that found nothing new
ANTHROPIC_API_KEY = ""                  # open-ended answers coded by Claude; empty: a word-frequency coder runs
CIP_CODING_MODEL = "claude-haiku-5-5"
OPENAPI_KEY = ""                        # Ask CIP's check of each new survey after publishing; empty: skipped
CIP_PUBLISH_JOBS = "4"                  # parallel database reads while publishing (1-4: the database is shared)
CIP_PUBLISH_BACKUP_URL = ""             # Azure Blob container URL with a SAS token: each publish uploaded there
CIP_ETL_RUNS = "Mon@12:00 Tue@03:30 Wed@03:30 Thu@03:30 Fri@03:30 Sat@03:30 Sun@03:30"   # load runs, UTC
CIP_SP_TENANT_ID = ""                   # the China survey from SharePoint: all five, once IT grants access
CIP_SP_CLIENT_ID = ""
CIP_SP_CLIENT_SECRET = ""
CIP_CHINA_SITE = ""
CIP_CHINA_FOLDER = ""
CIP_ETL_HOME = ""                       # where the code, packages and logs go; empty: ~/cip-etl
# =====================================================================================

SETTINGS = {name: value for name, value in dict(globals()).items() if name.isupper()}

import fcntl  # noqa: E402  (after the settings, so they are the first thing anyone opening this file sees)
import hashlib  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from pathlib import Path  # noqa: E402

REQUIRED = ["FORSTA_API_KEY", "STG_DB_HOST", "STG_DB_NAME", "STG_DB_USER", "STG_DB_PASSWORD",
            "TEAMS_WEBHOOK_URL", "EMAIL_PASSWORD"]
CATCH_UP_MINUTES = 10           # minutes passed while the Mac was busy or asleep still get their jobs, this far back
LOG_LIMIT = 20 * 1024 * 1024    # deploy/etl-loop.sh: past 20 MB a log is zipped for good and emptied


def settings() -> dict[str, str]:
    """The settings above, under the environment's (python-dotenv in the code never overrides a set variable either)."""
    return {**{name: str(value) for name, value in SETTINGS.items() if str(value)}, **os.environ}


def home(found: dict[str, str]) -> Path:
    return Path(found.get("CIP_ETL_HOME") or Path.home() / "cip-etl")


def unpack(root: Path) -> None:
    """Writes every CIP file carried at the end of this file under root."""
    for name, content in FILES.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(content)


def package_python() -> str:
    """The Python the packages are installed for: the server's 3.13, or 3.12. Newer ones have no wheels yet for some
    pinned packages (onnxruntime 1.31.1 has none for 3.15, 14 Dec 2026), so this file may itself run on any 3.12+."""
    if sys.version_info[:2] in ((3, 13), (3, 12)):
        return sys.executable
    found = shutil.which("python3.13") or shutil.which("python3.12")
    if not found:
        sys.exit(f"Python 3.13 is needed for the packages (this is {sys.version.split()[0]}): "
                 "install it (brew install python@3.13 or python.org), then start again.")
    return found


def install(root: Path) -> Path:
    """The carried files written and their packages installed, the first time and whenever this file is a new version."""
    python = root / ".venv/bin/python"
    stamp = root / ".build"
    version = hashlib.sha256(repr(FILES).encode()).hexdigest()
    if python.exists() and stamp.exists() and stamp.read_text() == version:
        return python
    print(f"Installing {BUILD} into {root} (first start or new version: about a minute)", flush=True)
    unpack(root)
    if not python.exists():
        subprocess.run([package_python(), "-m", "venv", str(root / ".venv")], check=True)
    try:
        subprocess.run([str(python), "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "-r",
                        str(root / "requirements.txt")], check=True)
    except subprocess.CalledProcessError:
        shutil.rmtree(root / ".venv")   # the next start builds it again, with a Python that may have been installed since
        raise
    stamp.write_text(version)
    return python


def check(python: Path, root: Path, env: dict[str, str]) -> bool:
    """One database query and one Forsta call, with the code the runs use."""
    probe = ("from shared.core.config import config; from shared.core.database import healthcheck; "
             "from etl.forsta_client import ForstaClient; "
             "ok, status = healthcheck('etl'); print('Database:', 'OK' if ok else status, flush=True); "
             "f = config.forsta; ForstaClient(f.host, f.api_key, f.timeout, 1).whoami(); print('Forsta: OK'); "
             "raise SystemExit(0 if ok else 1)")
    return subprocess.run([str(python), "-c", probe], cwd=root, env=env).returncode == 0


def start(python: Path, root: Path, env: dict[str, str], log_name: str, *args: str, nice: int = 10) -> None:
    """One job in its own session, so it outlives this process (the Monday watch lasts 54 h); nice as on the server."""
    with open(root / "logs" / log_name, "a") as log:
        subprocess.Popen(["nice", "-n", str(nice), str(python), *args], cwd=root, env=env, stdout=log,
                         stderr=subprocess.STDOUT, start_new_session=True)


def due(minute: datetime, found: dict[str, str]) -> list[tuple]:
    """What deploy/etl-loop.sh starts in this UTC minute, as (log, arguments..., nice)."""
    jobs: list[tuple] = []
    if minute.strftime("%a@%H:%M") in found.get("CIP_ETL_RUNS", "").split():
        jobs.append(("etl-loop.log", "scripts/weekly_forsta.py", 10))
    elif minute.minute in (0, 30):   # never in a slot's minute: it would take the lock from Monday's watch
        jobs.append(("etl-loop.log", "scripts/weekly_forsta.py", "--once", 10))
    if minute.minute == 5:
        jobs.append(("etl-loop.log", "scripts/weekly_forsta.py", "--watchdog", 10))
    if minute.strftime("%H:%M") == "02:40":
        jobs.append(("fieldwork.log", "-m", "etl.fieldwork", 15))
    if found.get("CIP_SP_CLIENT_ID") and minute.minute % 10 == 2:
        jobs.append(("sharepoint.log", "-m", "etl.sharepoint_china", 15))
    return jobs


def minutes_due(last: datetime, now: datetime) -> list[datetime]:
    """Each minute after last up to now, at most CATCH_UP_MINUTES of them: none is run twice, none skipped by a slow wake."""
    first = max(last + timedelta(minutes=1), now - timedelta(minutes=CATCH_UP_MINUTES - 1))
    return [first + timedelta(minutes=i) for i in range(int((now - first).total_seconds() // 60) + 1)] if first <= now else []


def main() -> int:
    if sys.version_info < (3, 12):
        print(f"Python 3.12 or newer is needed (the server runs 3.13); this is {sys.version.split()[0]}")
        return 1
    found = settings()
    missing = [name for name in REQUIRED if not found.get(name)]
    if missing:
        print(f"Fill these in at the top of {Path(__file__).name}: {', '.join(missing)}")
        return 1
    root = home(found)
    (root / "logs").mkdir(parents=True, exist_ok=True)
    lock = open(root / "logs/weekly_forsta.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)   # held until this process ends, however it ends
    except BlockingIOError:
        print(f"Already running (lock {root / 'logs/weekly_forsta.lock'}); this copy stops.")
        return 0
    python = install(root)
    env = {**found, "CIP_ETL_HOME": str(root)}
    if not check(python, root, env):
        print("Fix the settings above and start again.")
        return 1
    start(python, root, env, "fieldwork.log", "-m", "etl.fieldwork", nice=15)   # deploy/etl-loop.sh: once per start
    print(f"Running the schedule (UTC). Logs: {root / 'logs'}. Stop with Ctrl-C.", flush=True)
    last = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=1)
    while True:
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        for minute in minutes_due(last, now):
            for log_name, *args, nice in due(minute, found):
                start(python, root, env, log_name, *args, nice=nice)
        last = now
        for log in [*(root / "logs").glob("*.log"), *(root / "logs").glob("*.jsonl")]:
            if log.stat().st_size > LOG_LIMIT:
                subprocess.run([str(python), "deploy/archive-log.py", str(log)], cwd=root)
        time.sleep(60 - datetime.now().second + 0.5)


BUILD = "not built"

# ============================== The CIP files this loader runs ==============================
# Each is the repo file's exact text, written to ~/cip-etl/<path> on start. Change the code in the repo, not here.
FILES: dict[str, str] = {}
# FILES

if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("Stopped. A load already started finishes on its own.")
'''


def as_literal(content: str) -> str:
    """A file's text as a Python string a person can read: raw triple quotes when they fit, an escaped string when not
    (a file holding both kinds of triple quote, ending in a quote or backslash, or with control characters)."""
    plain = not any(ord(char) < 32 and char not in "\n\t" for char in content)
    for quote in ("'''", '"""'):
        if plain and quote not in content and not content.endswith((quote[0], "\\")):
            return f"r{quote}{content}{quote}"
    return repr(content)


def packed_files(source: Path) -> list[Path]:
    """Every file under PACKED, without caches or hidden files (.DS_Store)."""
    found = [path for name in PACKED for path in ([source / name] if (source / name).is_file() else sorted((source / name).rglob("*")))]
    return [path for path in found if path.is_file() and "__pycache__" not in path.parts and not path.name.startswith(".")]


def build(source: Path, out: Path) -> Path:
    blocks = [f"\n# ---------- {path.relative_to(source)} ----------\nFILES[{str(path.relative_to(source))!r}] = {as_literal(path.read_bytes().decode())}\n"
              for path in packed_files(source)]
    git = ["git", "-C", str(source)]
    commit = subprocess.run([*git, "rev-parse", "--short=8", "HEAD"], capture_output=True, text=True).stdout.strip()
    branch = subprocess.run([*git, "branch", "--show-current"], capture_output=True, text=True).stdout.strip()
    changed = subprocess.run([*git, "status", "--porcelain", "--", *PACKED], capture_output=True, text=True).stdout.strip()
    stamp = f"{branch or 'unknown branch'} {commit or 'no commit'}{' + uncommitted changes' if changed else ''}, built {date.today():%d %b %Y}"
    text = SINGLE_FILE.replace('BUILD = "not built"', f"BUILD = {stamp!r}", 1).replace("# FILES\n", "".join(blocks), 1)
    out.mkdir(parents=True, exist_ok=True)
    (out / "weekly_forsta.py").write_text(text)
    return out / "weekly_forsta.py"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1], help="the repo to pack (stg-deploy)")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    built = build(args.source.resolve(), args.out.expanduser())
    print(f"Built {built} ({built.stat().st_size / 1e6:.1f} MB)")
