"""The command line a buyer runs: python3 -m calcverify."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

from calcverify.core import START_WORKBOOK

ROOT = Path(__file__).resolve().parent.parent


def cli(*args, cwd=ROOT):
    return subprocess.run([sys.executable, "-m", "calcverify", *args], cwd=cwd, capture_output=True, text=True, timeout=300)


def test_list():
    out = cli("--list")
    assert out.returncode == 0
    tasks = json.loads(out.stdout)
    assert [t["id"] for t in tasks if t["public"]] == ["demo-dollar-format-xlsx", "demo-margin-percent"]
    private = [t for t in tasks if not t["public"]]
    if private:  # the full set; the public repository holds only the two demos
        sample = [t for t in private if t["group"] == "sample"]
        assert len(sample) == 10
        assert [t["difficulty"] for t in sample].count("hard") == 3
        assert len([t for t in private if t["group"] == "hard"]) == 5  # the long tasks of the pass-rate table
        assert len([t for t in private if t["group"] == "frontier"]) >= 1  # the hardest long tasks
    assert all(not t["public"] for t in tasks if t["group"] != "sample")
    for t in tasks:
        assert t["instruction"] and "—" not in t["instruction"] and "–" not in t["instruction"]


def test_exit_codes(tmp_path):
    docs = tmp_path / "Documents"
    docs.mkdir()
    out = cli("demo-margin-percent", "--documents", str(docs))
    assert out.returncode == 1
    assert json.loads(out.stdout)["reason"].endswith("was not found in the Documents folder")
    shutil.copyfile(START_WORKBOOK, docs / "larkspur-q4.ods")
    out = cli("demo-margin-percent", "--documents", str(docs))
    assert out.returncode == 1 and "nothing was saved" in json.loads(out.stdout)["reason"]
    assert cli("no-such-task").returncode == 2


def test_runner_task_list_is_current():
    """runner/tasks.json is what the runner sends; it must equal the verifiers' own list."""
    listed = ROOT / "runner" / "tasks.json"
    if not listed.exists():
        return
    assert json.loads(listed.read_text()) == json.loads(cli("--list").stdout), (
        "runner/tasks.json is stale: python3 -m calcverify --list > runner/tasks.json"
    )
