"""The deploy files read as text, no Docker and no Bitbucket: bitbucket-pipelines.yml (the copy that builds and deploys
staging and production from cip-stg) and deploy/ask-model-download.py (run by deploy/Dockerfile). Written 15 Nov 2026
after production built one tag and pushed another, so it never deployed, and an image could ship without Ask's model."""
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_each_deploy_pushes_what_it_built_checks_it_first_and_waits_for_it_live():
    branches = yaml.safe_load((ROOT / "bitbucket-pipelines.yml").read_text())["pipelines"]["branches"]
    for branch, place in (("stg-deploy", "stg"), ("pro-deploy", "pro")):
        (group, last) = branches[branch]
        # the tests beside the build, fail-fast, and the deploy only after both (20 Nov 2026: nothing ran the tests)
        tests, image = (s["step"] for s in group["parallel"]["steps"])
        assert group["parallel"]["fail-fast"] and any("pytest" in line for line in tests["script"]), branch
        build, deploy = image["script"], last["step"]["script"]
        assert any(line.startswith("docker pull") and f":{place}-latest" in line for line in build), branch   # the cache to reuse
        built = re.findall(r'-t "([^"]+)"', next(line for line in build if line.startswith("docker build")))
        pushed = [line.split('"')[1] for line in build if line.startswith("docker push")]
        assert sorted(built) == sorted(pushed) and any(tag.endswith(f":{place}-latest") for tag in pushed), branch

        named = [line for line in build if "IMAGE_NAME=" in line]
        assert named == [line for line in deploy if "IMAGE_NAME=" in line], branch   # the deploy sets the image it pushed
        assert f":{place}-" in named[0] and "date" not in named[0], branch   # no clock: one name across 00:00 UTC

        first_push = next(i for i, line in enumerate(build) if line.startswith("docker push"))
        assert any("model_optimized.onnx" in line and "/healthz" in line for line in build[:first_push]), branch
        switch = next(i for i, line in enumerate(deploy) if "webapp config container set" in line)
        waits = [line for line in deploy[switch:] if "$BUILD" in line]   # data files in, not just up: /readyz, never /healthz
        assert waits and all("/readyz" in line and "/healthz" not in line for line in waits), branch


def test_the_image_build_stops_when_the_search_model_does_not_download(tmp_path):
    """Every download refused (a proxy on a port nobody listens on): the script must fail, so docker build stops
    rather than ship an image whose Ask quietly searches by words alone."""
    refused = {**os.environ, "https_proxy": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9", "no_proxy": "", "NO_PROXY": ""}
    done = subprocess.run([sys.executable, str(ROOT / "deploy/ask-model-download.py"), str(tmp_path)],
                          env=refused, capture_output=True, text=True, timeout=60)
    assert done.returncode != 0 and "not downloaded" in done.stderr
    assert not (tmp_path / "model_optimized.onnx").exists()



def built_single_file(tmp_path):
    """deploy/build_mac_mini.py's weekly_forsta.py, built from this repo and imported (its main() is not run)."""
    import importlib.util
    sys.path.insert(0, str(ROOT / "deploy"))
    import build_mac_mini
    path = build_mac_mini.build(ROOT, tmp_path)
    spec = importlib.util.spec_from_file_location("mac_mini_single", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_mac_mini_file_runs_the_servers_schedule_in_utc_and_catches_up(tmp_path):
    """weekly_forsta.py for the Mac mini starts what deploy/etl-loop.sh starts each minute, minutes passed while busy too."""
    from datetime import datetime, timedelta
    single = built_single_file(tmp_path)
    at = lambda day, hm: datetime.fromisoformat(f"2026-12-{day}T{hm}:00+00:00")   # 14 Dec 2026 is a Monday
    runs = {"CIP_ETL_RUNS": single.CIP_ETL_RUNS}
    jobs = lambda day, hm, extra={}: [job[1:-1] for job in single.due(at(day, hm), {**runs, **extra})]
    assert jobs(14, "12:00") == [("scripts/weekly_forsta.py",)]               # the launch watch, no --once in its minute
    assert jobs(14, "12:30") == [("scripts/weekly_forsta.py", "--once")]
    assert jobs(15, "03:30") == [("scripts/weekly_forsta.py",)]               # Tue 09:00 IST
    assert jobs(14, "03:30") == [("scripts/weekly_forsta.py", "--once")]      # no Mon@03:30 (15 Nov 2026)
    assert jobs(14, "07:05") == [("scripts/weekly_forsta.py", "--watchdog")]
    assert jobs(14, "02:40") == [("-m", "etl.fieldwork")]
    assert jobs(14, "07:12") == [] and jobs(14, "07:12", {"CIP_SP_CLIENT_ID": "x"}) == [("-m", "etl.sharepoint_china")]
    assert jobs(14, "07:00", {"CIP_ETL_RUNS": "Mon@07:00"}) == [("scripts/weekly_forsta.py",)]   # the setting moves slots
    assert single.minutes_due(at(14, "11:57"), at(14, "12:02")) == [at(14, "11:58") + timedelta(minutes=i) for i in range(5)]
    assert single.minutes_due(at(14, "12:02"), at(14, "12:02")) == []        # the same minute twice starts nothing
    assert len(single.minutes_due(at(14, "08:00"), at(14, "12:00"))) == single.CATCH_UP_MINUTES   # back from sleep


def test_the_mac_mini_file_carries_everything_the_loader_imports_and_reads_its_settings(tmp_path, monkeypatch):
    """The one file writes a tree that loads with no repo beside it, each file the repo's exact text; its settings sit
    at the top, the environment wins."""
    single = built_single_file(tmp_path)
    home = tmp_path / "home"
    single.unpack(home)
    assert "etl/forsta_etl.py" in single.FILES and not any(".DS_Store" in name for name in single.FILES)
    assert all((home / name).read_bytes() == (ROOT / name).read_bytes() for name in single.FILES)
    env = {**os.environ, "APP_ENV": "LOCAL", "LOCAL_SQLITE_PATH": str(tmp_path / "t.db"), "FORSTA_API_KEY": "", "EMAIL_PASSWORD": "",
           "TEAMS_WEBHOOK_URL": ""}
    run = subprocess.run([sys.executable, "scripts/weekly_forsta.py", "--once"], cwd=home, env=env, capture_output=True, text=True)
    assert run.returncode == 2 and "Forsta is not configured" in run.stderr + run.stdout   # every import resolved
    monkeypatch.delenv("STG_DB_HOST", raising=False)
    monkeypatch.setenv("FORSTA_API_KEY", "")
    monkeypatch.setattr(single, "SETTINGS", {**single.SETTINGS, "STG_DB_HOST": "db.example", "FORSTA_API_KEY": "in-file"})
    found = single.settings()
    assert found["STG_DB_HOST"] == "db.example" and found["FORSTA_API_KEY"] == ""   # set, even empty, wins as in dotenv
    assert "NOTIFY_ON_EMPTY" not in found or os.environ.get("NOTIFY_ON_EMPTY") is not None   # empty settings stay unset
    assert {"FORSTA_API_KEY", "STG_DB_HOST", "CIP_RESPONDENT_SALT", "CIP_ETL_RUNS"} <= set(single.SETTINGS)
