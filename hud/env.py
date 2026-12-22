"""The spreadsheet taskset as a HUD environment (hud 0.6.27, protocol v6).

One template per task. The environment serves the desktop of the plain image as an `rfb` capability (VNC on display
:1), so any HUD computer-use harness drives LibreOffice Calc through screenshots, mouse and keyboard. A task's start
resets the Documents folder and opens the workbook; its grade runs the task's verifier and returns 1.0 or 0.0, with
the verifier's reason as the content and every check in `info`.

Inside the image (see ../Dockerfile, stage `hud`) this file sits in /opt/hud and the verifiers in /opt/tasks. On a
developer machine (`hud sync tasks`, `hud deploy`) it reads the task list from ../calcverify.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from hud import Environment
from hud.capabilities import Capability

for _candidate in (Path("/opt/tasks"), Path(__file__).resolve().parent.parent):
    if (_candidate / "calcverify").is_dir():
        sys.path.insert(0, str(_candidate))
        break

from calcverify.tasks import TASKS  # noqa: E402

env = Environment(name="spreadsheet-tasks", version="0.1.0")

VNC = ("127.0.0.1", 5900)


def _vnc_up() -> bool:
    try:
        with socket.create_connection(VNC, timeout=0.5) as s:
            return s.recv(12).startswith(b"RFB ")
    except OSError:
        return False


def _start_desktop() -> None:
    if not _vnc_up():
        subprocess.Popen(["start-desktop"], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 60
    while not _vnc_up():
        if time.monotonic() > deadline:
            raise RuntimeError("the desktop's VNC server did not come up within 60 s")
        time.sleep(0.2)


@env.initialize
async def desktop() -> None:
    if shutil.which("start-desktop") is None:
        raise RuntimeError("start-desktop is missing: serve this environment from the image built by ../Dockerfile")
    await asyncio.to_thread(_start_desktop)
    env.add_capability(Capability.rfb(name="screen", url=f"rfb://{VNC[0]}:{VNC[1]}", display=1))


def _start(task_id: str) -> None:
    out = subprocess.run(["start-task", task_id], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    if out.returncode != 0:
        raise RuntimeError(f"start-task {task_id} failed: {out.stderr.strip() or out.stdout.strip()}")


def _verify(task_id: str) -> dict[str, Any]:
    out = subprocess.run(["verify", task_id], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600)
    try:
        result: dict[str, Any] = json.loads(out.stdout)
    except json.JSONDecodeError:
        return {"score": 0.0, "is_error": True, "content": f"the verifier did not answer: {out.stderr.strip()[-300:]}"}
    if out.returncode == 2 or result.get("error"):
        return {"score": 0.0, "is_error": True, "content": result.get("reason", "the verifier could not run"), "info": result}
    return {"score": float(result["score"]), "content": result["reason"], "info": result}


def _register(task_id: str) -> None:
    task = TASKS[task_id]

    async def run():  # type: ignore[no-untyped-def]
        await asyncio.to_thread(_start, task_id)
        yield task.prompt
        yield await asyncio.to_thread(_verify, task_id)

    run.__name__ = task_id.replace("-", "_")
    env.template(id=task_id, description=f"{task.title} ({task.difficulty})")(run)


for _tid in TASKS:
    _register(_tid)
