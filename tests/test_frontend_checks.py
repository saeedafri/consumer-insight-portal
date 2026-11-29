"""The frontend's own checks (frontend/src/*.check.ts: the significance maths in stats.ts, the left menu's New badges in
news.ts, Compare waves' rewording test in question.ts), run with Node so a broken rule fails the test suite instead of
waiting for someone to run them by hand. Skipped where Node or the frontend's packages are missing (the CI image is
python:3.13-slim; the STG copy has no node_modules, and news.ts imports React); Node 23.6+ runs the .ts files as they are."""
import shutil
import subprocess
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "frontend/src"


@pytest.mark.skipif(not shutil.which("node") or not (SRC.parent / "node_modules/react").is_dir(),
                    reason="Node or the frontend's packages (frontend/node_modules) missing")
@pytest.mark.parametrize("check", sorted(path.name for path in SRC.glob("*.check.ts")))
def test_frontend_check_passes(check):
    run = subprocess.run(["node", check], cwd=SRC, capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr or run.stdout
