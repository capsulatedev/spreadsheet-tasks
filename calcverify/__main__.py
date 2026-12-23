"""Run one task's verifier.

    python3 -m calcverify <task-id>                    # reads ~/Documents/<the task's file>
    python3 -m calcverify <task-id> --file PATH        # another file
    python3 -m calcverify --list                       # the tasks

Prints the result as JSON. Exit status: 0 passed, 1 failed, 2 the verifier could not run (LibreOffice missing, a bug).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .core import run
from .tasks import TASKS, get


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="calcverify", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("task", nargs="?", help="task id")
    ap.add_argument("--file", type=Path, help="the saved file to check (default: ~/Documents/<the task's output>)")
    ap.add_argument("--documents", type=Path, default=Path.home() / "Documents", help="the Documents folder (default ~/Documents)")
    ap.add_argument("--list", action="store_true", help="list the tasks as JSON and exit")
    ap.add_argument("--keep", action="store_true", help="keep the scratch folder with the recalculated copies")
    args = ap.parse_args(argv)
    if args.list:
        print(
            json.dumps(
                [
                    {"id": t.id, "title": t.title, "difficulty": t.difficulty, "group": t.group, "public": t.public, "output": t.output, "keep": list(t.keep), "startFiles": list(t.start_files), "workbook": t.start, "instruction": t.instruction, "prompt": t.prompt}
                    for t in TASKS.values()
                ],
                indent=2,
            )
        )
        return 0
    if not args.task:
        ap.error("give a task id, or --list")
    try:
        task = get(args.task)
    except KeyError as e:
        print(str(e), file=sys.stderr)
        return 2
    path = args.file or (args.documents / task.output)
    result = run(task, path.expanduser(), keep=args.keep)
    print(result.to_json())
    if result.error:
        return 2
    return 0 if result.passed else 1


if __name__ == "__main__":
    sys.exit(main())
