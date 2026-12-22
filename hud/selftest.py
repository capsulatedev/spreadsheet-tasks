"""Check a served HUD environment end to end without a HUD account.

    docker run -d --name spreadsheet-hud -p 8765:8765 spreadsheet-tasks:hud
    python selftest.py --url tcp://127.0.0.1:8765 --task demo-margin-percent \\
        --solve "docker exec -u capsulate spreadsheet-hud sh /tmp/solve.sh"   # your own scripted solve, optional

It lists the tasks, then runs the task twice: once graded untouched (must score 0.0), once after the --solve
command (must score 1.0). It saves a screenshot taken through the environment's `screen` capability, the same
VNC channel an agent sees. Needs Python 3.11 or 3.12 and `pip install hud==0.6.27`.
"""

from __future__ import annotations

import argparse
import asyncio
import subprocess
import sys
import warnings
from pathlib import Path

from hud.clients.client import connect
from hud.runtime import Runtime

warnings.filterwarnings("ignore")  # the low-level client calls used here warn outside HUD's own runner


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="tcp://127.0.0.1:8765")
    ap.add_argument("--task", default="demo-margin-percent")
    ap.add_argument("--solve", help="shell command that solves the task in the running desktop")
    ap.add_argument("--screenshot", default="hud-screen.png")
    a = ap.parse_args()

    ok = True
    async with connect(Runtime(url=a.url)) as client:
        manifest = await client.hello()
        print("capabilities:", ", ".join(f"{c.name} ({c.protocol})" for c in manifest.bindings))
        tasks = [t["id"] for t in await client.list_tasks()]
        print(f"{len(tasks)} tasks:", ", ".join(tasks))

        first = await client.start_task(a.task)
        print("prompt:", str(first.get("prompt"))[:160], "...")
        untouched = await client.grade({"answer": "done"})
        print("untouched:", untouched.get("score"), "|", untouched.get("content"))
        ok &= untouched.get("score") == 0.0

    if a.solve:
        async with connect(Runtime(url=a.url)) as client:
            await client.hello()
            await client.start_task(a.task)
            screen = await client.open("screen")
            image, mime = await screen.screenshot()
            Path(a.screenshot).write_bytes(image)
            print(f"screenshot: {a.screenshot} ({mime}, {len(image)} bytes)")
            subprocess.run(a.solve, shell=True, check=True)
            solved = await client.grade({"answer": "done"})
            print("solved:", solved.get("score"), "|", solved.get("content"))
            ok &= solved.get("score") == 1.0

    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
