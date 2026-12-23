# How these tasks are built, and what they do not cover

This note is for whoever has to trust a score from these tasks. It says how a task is reset, what the verifier
reads, which shortcuts we tried against every verifier, and where the tasks stop. Numbers we measured say where and
how; anything we have not measured yet says so.

## The reset

A task starts from the same state every time: the Documents folder holds only the task's untouched start files
(the workbook `larkspur-q4.ods`, and for some tasks a file to bring in), and the workbook is open in LibreOffice Calc,
maximized.

- **Docker image** (`start-task <task-id>`): closes Calc, deletes and recreates `~/Documents` from the read-only
  copies in `/opt/tasks`, removes Calc's backup folder, opens the workbook and waits for its window. About 4 to 7
  seconds on a 4-core cloud machine (measured 2026-12-22; most of it is Calc starting). The desktop itself, and
  LibreOffice's user profile (recent files, last dialog settings), carry over from one task to the next in the same
  container. When that matters, start a new container for each task.
- **Capsulate** (`runner/`): every run launches a fresh desktop capsule from the warm pool, so nothing carries over,
  then uploads the start files and opens the workbook. The runner writes the launch time and the set-up time of every
  run into its `run.json`. With `--measure-rollback` it also takes a checkpoint after the set-up and times a rollback
  to it, the other way to reset a capsule. In the twelve recorded runs (2026-12-22, a 2-core 4 GB desktop) the
  launch took 0.98 to 1.84 s (median 1.12 s) and the set-up 1.22 to 1.52 s (median 1.29 s), so a fresh start
  state was ready about 2.5 s after the request. The rollback was not measured in those runs.

## What a verifier reads

Only the saved file, and the untouched start file to compare with. Never the screen, the application's state, the
window title or the agent's messages. Each verifier is plain Python (3.9 or later, standard library only) plus
LibreOffice, deterministic, and needs no model. It answers `passed` or `failed` with one reason and the list of
checks behind it.

1. The file the task names exists in the Documents folder, is not empty and is not byte for byte the start file.
2. It opens as a spreadsheet (an `.xlsx` is first converted to ODS by LibreOffice, then checked the same way).
3. Every cached formula result is stripped and the whole workbook is recalculated by headless LibreOffice in a
   private profile, so a result written into the file by hand (or by a script) next to a wrong formula counts for
   nothing.
4. The values are compared with answers the verifier computes itself from the start data, in Python, with a
   tolerance of half a cent.
5. Where the task says "use formulas", the verifier changes inputs (a unit count, a cost, a status, a return line),
   recalculates again, and checks that the results follow. Typed numbers fail here.
6. Everything the task did not ask to change is compared with the start file, cell by cell, on every sheet. A stray
   edit fails with the cell and what changed.
7. Structure is read from the ODF XML itself: the frozen pane from `settings.xml`, AutoFilter ranges, conditional
   formats and their styles, validation lists and their error alerts, the pivot table's source and fields, the chart's
   type, ranges, title and legend.

Where the instruction names something (a header, a sheet, a chart title), the verifier wants that name; headers are
compared without case and surrounding spaces. Where the instruction leaves a choice (which formula, which colour of
red, where the pivot table's cells land on its sheet), any reasonable choice passes.

A verifier run takes about 0.5 to 1.5 seconds on a 4-core machine, most of it LibreOffice recalculating twice.

## Shortcuts we tried

Each task has a reference solution made through LibreOffice's own API, and a set of wrong or lazy solutions made the
same way. The tests (`tests/`) check that the reference passes and that every wrong one fails for the
right reason, on LibreOffice 7.3 (the version in Ubuntu 22.04, the image and the capsule) and 24.2.

Against every task (the last two where the task asks for formulas):

- no file, an empty file, a file that is not a spreadsheet, the start file untouched, the start file saved again
  without changes, a different workbook
- the right solution plus one stray edit elsewhere
- the right numbers typed in instead of formulas
- a wrong formula with the right result forged into its cached value

Per task:

| Task | Shortcuts that fail |
|---|---|
| demo-dollar-format-xlsx | euro format; no decimals; Amount formatted but not Unit Price |
| demo-margin-percent | no decimal place; margin over cost instead of over price |


## The recorded runs (2026-12-22, one rerun 2026-12-23)

One run per task: Claude (`claude-opus-5-6`, medium effort) on a fresh `ubuntu-22.04-desktop` capsule, 2 cores and
4 GB, with only screenshot, mouse and keyboard tools, runner from commit `3231e9a`. Recordings, transcripts, run
records and the saved workbooks are kept with the release of the runs. The prompt then did not yet say to leave
macros and scripts alone (that sentence came after these runs); neither demo run used one.

| Task | Verifier then | Model turns | Agent time | Cost (USD) |
|---|---|---|---|---|
| demo-margin-percent | passed | 5 | 23 s | 0.06 |
| demo-dollar-format-xlsx | passed | 8 | 38 s | 0.16 |

- **Headroom.** Across all twelve tasks, the ten for sale included, the strongest model solved every one through the
  screen, most in under a minute, at medium effort (one of them on a rerun, after a drag bug of ours was fixed). The
  set shows the environment, the resets and the verifiers; it is not hard enough to measure frontier models.

## What the tasks do not cover

- **End state only.** A verifier sees the saved file, not how it was made. It cannot prove that an agent used the
  graphical interface. In the Capsulate runs the agent has only screenshot, mouse and keyboard tools, and the
  verifier is copied into the capsule only after the agent has stopped; in the Docker image and the HUD environment
  the harness decides what the agent can reach (the verifiers in the image are readable by root only, not by the
  desktop user). LibreOffice has no setting that stops the user's own macros (`DisableMacrosExecution` stops only
  document macros; checked on 7.3), so a watch fails any run during which a macro window was open
  (`docker/macro-watch`). It sees LibreOffice's macro windows only, once a second.
- **LibreOffice decides the numbers.** Results are LibreOffice's recalculation. A formula that Excel would compute
  differently is graded by LibreOffice's answer. The `.xlsx` task checks the file LibreOffice writes, not how Excel
  opens it.
- **One application, one workbook.** No multi-application workflows, no web, no email, no Windows or Excel desktop,
  no files from a real business. The data is fictional and generated from a fixed seed (`workbook/`).
- **A sample, not a benchmark.** Ten tasks and two demos. The recorded runs are one run per task with one model at
  one effort level: they show what a run looks like and that the grading holds, not a success rate.
- **Desktop look.** The Docker image runs a plain Openbox desktop at 1280x800; the capsule runs the Capsulate Ubuntu
  desktop. LibreOffice and its settings are the same; window decorations and the panel are not.
- **HUD.** The HUD environment was tested end to end with HUD's own client (`hud` 0.6.27) against the image on our
  machine: start, screenshot through the `screen` channel, grade 0.0 untouched and 1.0 after a scripted solve. It
  has not been run on HUD's platform.
