"""A headless LibreOffice driven through UNO, for the reference solutions and the shortcut files.

The reference solutions are made by LibreOffice itself (its API and its dispatcher, the commands its menus send), so
they are files Calc writes, as an agent's file is. Needs Python with the `uno` module (Ubuntu: python3-uno, used with
/usr/bin/python3) and soffice.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import uno  # type: ignore[import-not-found]
from com.sun.star.beans import PropertyValue  # type: ignore[import-not-found]


def pv(name, value):
    p = PropertyValue()
    p.Name = name
    p.Value = value
    return p


def soffice() -> str:
    exe = os.environ.get("SOFFICE") or shutil.which("soffice") or "/usr/bin/soffice"
    return exe


class Office:
    def __init__(self) -> None:
        self.profile = Path(tempfile.mkdtemp(prefix="calc-oracle-"))
        self.pipe = f"calcoracle{os.getpid()}"
        env = dict(os.environ)
        env.pop("DISPLAY", None)
        env["SAL_USE_VCLPLUGIN"] = "svp"
        self.proc = subprocess.Popen(
            [
                soffice(),
                f"-env:UserInstallation={self.profile.as_uri()}",
                "--headless",
                "--invisible",
                "--norestore",
                "--nologo",
                "--nodefault",
                "--nolockcheck",
                f"--accept=pipe,name={self.pipe};urp;",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        local = uno.getComponentContext()
        resolver = local.ServiceManager.createInstanceWithContext("com.sun.star.bridge.UnoUrlResolver", local)
        last = None
        for _ in range(120):
            try:
                self.ctx = resolver.resolve(f"uno:pipe,name={self.pipe};urp;StarOffice.ComponentContext")
                break
            except Exception as e:  # noqa: BLE001 - NoConnectException until soffice listens
                last = e
                time.sleep(0.5)
        else:
            self.proc.kill()
            raise RuntimeError(f"soffice did not start: {last}")
        self.smgr = self.ctx.ServiceManager
        self.desktop = self.smgr.createInstanceWithContext("com.sun.star.frame.Desktop", self.ctx)
        self.dispatcher = self.smgr.createInstanceWithContext("com.sun.star.frame.DispatchHelper", self.ctx)

    def open(self, path: Path):
        # Not hidden: a hidden document saves no view settings, and frozen rows are view settings. The office is
        # headless all the same, so nothing is drawn.
        return self.desktop.loadComponentFromURL(uno.systemPathToFileUrl(str(path)), "_blank", 0, ())

    def new(self):
        return self.desktop.loadComponentFromURL("private:factory/scalc", "_blank", 0, (pv("Hidden", True),))

    def save(self, doc, path: Path, filter_name: str = "calc8") -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        doc.storeToURL(uno.systemPathToFileUrl(str(path)), (pv("FilterName", filter_name),))

    def dispatch(self, doc, command: str, *args) -> None:
        frame = doc.getCurrentController().getFrame()
        self.dispatcher.executeDispatch(frame, command, "", 0, tuple(pv(k, v) for k, v in args))

    def select(self, doc, sheet: str, ref: str) -> None:
        ctl = doc.getCurrentController()
        sh = doc.Sheets.getByName(sheet)
        ctl.setActiveSheet(sh)
        ctl.select(sh.getCellRangeByName(ref))

    def close(self) -> None:
        try:
            self.desktop.terminate()
        except Exception:  # noqa: BLE001 - the bridge drops as soffice exits
            pass
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        shutil.rmtree(self.profile, ignore_errors=True)

    def __enter__(self) -> "Office":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
