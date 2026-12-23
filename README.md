# Spreadsheet tasks for computer-use agents: the public demos

Two office tasks in LibreOffice Calc on an Ubuntu desktop, each graded by a Python verifier that reads the saved
file. An agent gets a screen, a mouse, a keyboard and one instruction; the verifier answers passed or failed, with
the reason and every check behind it.

They are the public part of a set of twelve. The other ten (3 easy, 4 medium, 3 hard: lookups across sheets,
conditional formatting, validation lists, pivot tables, a CSV import with reconciliation, charts) use the same
workbook and the same verifier framework, and are kept private so their verifiers stay out of training data.

| Task | Level | What the agent is asked |
|---|---|---|
| `demo-dollar-format-xlsx` | easy | Format prices as US dollars with two decimals and save an Excel copy for finance |
| `demo-margin-percent` | medium | A Margin % column on the product list, as formulas, one decimal place |

The exact instructions are in [`runner/tasks.json`](runner/tasks.json) (`prompt` is what the agent receives). The
workbook is the Q4 2026 orders of Larkspur Trail Supply, a fictional outdoor retailer (60 orders, 12 products,
8 sales reps).

## Watch Claude do them

Claude (`claude-opus-5-6`, medium effort) on a Capsulate desktop with only screenshot, mouse and keyboard tools,
recorded in real time. Both runs passed their verifier. They play here in a loop; the same runs as MP4 files are in
[`recordings/`](recordings/).

**demo-margin-percent** (medium task, 5 model turns, 23 seconds)

![Claude adds a Margin % column to the product list in LibreOffice Calc, as formulas with one decimal place](recordings/demo-margin-percent.webp)

**demo-dollar-format-xlsx** (easy task, 8 model turns, 38 seconds)

![Claude formats the prices as US dollars with two decimals in LibreOffice Calc and saves an Excel copy](recordings/demo-dollar-format-xlsx.webp)

## Why trust a score

The verifiers strip every cached formula result and recalculate the file with headless LibreOffice, compare the
values with answers computed from the start data, change inputs to catch typed numbers, and refuse edits outside the
task. Each one is tested against its reference solution, its own shortcuts and nine shared ones (an untouched file,
typed numbers, a forged cached result, a stray edit and more). [NOTE.md](NOTE.md) says how, and what the tasks do
not cover.

## Run a task in Docker

```bash
docker build --target desktop -t spreadsheet-tasks .
docker run -d --name calc -p 5900:5900 spreadsheet-tasks         # VNC on :5900, no password; set VNC_PASSWORD to add one
docker exec calc start-task demo-margin-percent                   # resets ~/Documents, opens Calc, prints the instruction
# ... the agent (or you, with a VNC viewer) does the task and saves ...
docker exec calc verify demo-margin-percent                       # JSON: passed, reason, checks; exit 0 passed, 1 failed
```

The desktop user is `capsulate` on display `:1` (1280x800). The verifiers live in `/opt/tasks`, readable by root
only, so an agent working as the desktop user cannot read them.

## Run a task on Capsulate

[`runner/`](runner/) launches a fresh Capsulate desktop capsule, opens the workbook, records the screen, lets Claude
do the task with screenshots, mouse and keyboard, then grades the saved file inside the capsule.

```bash
cd runner && npm install
export CAPSULATE_API_KEY="cap_live_..."      # capsulate.dev dashboard: Settings, API and Keys
SIZE=1c2g npm start -- demo-margin-percent --by-hand    # no model: you do it in the browser, the verifier grades it
ant auth login                               # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
npm start -- demo-margin-percent             # Claude does it; stops at 3 USD of model tokens (MAX_RUN_USD)
```

`--by-hand` needs no Anthropic key and fits a Free account (`SIZE=1c2g`, one capsule, 60 minutes). A run writes
`runs/<time>/<model>-<effort>/<task>/01/`: `recording.mp4`, `transcript.json` (every action and progress note),
`run.json` (times, cost, tokens, verifier result) and every file the run left in `Documents/`. `MODELS` (a list of
`model:effort`), `--repeat` and `--parallel` run several models several times into one folder (`--out`), and
`npx tsx table.ts <folder>` writes their pass-rate table.

## Run it on HUD

The image's last stage serves a HUD environment (`hud` 0.6.27), one task per template, with the desktop as an `rfb`
capability:

```bash
docker build -t spreadsheet-tasks:hud .                            # the default target is `hud`
docker run -d --name calc-hud -p 8765:8765 spreadsheet-tasks:hud
python hud/selftest.py --task demo-margin-percent                 # Python 3.11 or 3.12 with `pip install hud==0.6.27`
```

From `hud/`, `hud deploy` builds the image on HUD's platform and `hud sync tasks <taskset> tasks.py` uploads the
tasks. A grade is 1.0 or 0.0 with the verifier's reason as its content and every check in its `info`.

## Check a file yourself

```bash
python3 -m calcverify --list
python3 -m calcverify demo-margin-percent --file ~/Documents/larkspur-q4.ods
```

Python 3.9 or later and LibreOffice (`soffice` on the path). The full suite builds the reference solutions and the
shortcuts through LibreOffice's Python API and checks the verifiers against them:

```bash
docker build --target test -t spreadsheet-tasks:test . && docker run --rm spreadsheet-tasks:test
```

## Licence

MIT ([LICENSE](LICENSE)). The workbook's company, people and orders are fictional. The image installs LibreOffice
from Ubuntu unmodified (Mozilla Public License 2.0, with parts under other free licences) and the Liberation and
DejaVu fonts (free font licences); no Microsoft fonts. LibreOffice is a trademark of The Document Foundation, named
here only to say what the tasks run on; this project is not affiliated with it. Capsulate: https://capsulate.dev,
hello@capsulate.dev.
