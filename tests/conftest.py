"""Builds the reference solutions and shortcut files once per session, through LibreOffice's API.

CALC_CASES=/path reuses a folder built earlier by oracle/build.py. ORACLE_PYTHON is a Python with the uno module
(default /usr/bin/python3, as Ubuntu's python3-uno installs it).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_CASES: Path


def pytest_configure(config):
    global _CASES
    given = os.environ.get("CALC_CASES")
    if given and (Path(given) / "cases.json").is_file():
        _CASES = Path(given)
        return
    _CASES = Path(given) if given else Path(tempfile.mkdtemp(prefix="calc-cases-"))
    py = os.environ.get("ORACLE_PYTHON", "/usr/bin/python3")
    subprocess.run([py, str(ROOT / "oracle" / "build.py"), str(_CASES)], check=True, timeout=900)


def cases_dir() -> Path:
    return _CASES


def pytest_generate_tests(metafunc):
    if "case" in metafunc.fixturenames:
        cases = json.loads((_CASES / "cases.json").read_text())
        params = [(tid, name, passes) for tid, want in cases.items() for name, passes in want.items()]
        metafunc.parametrize("case", params, ids=[f"{t}/{n}" for t, n, _ in params])
