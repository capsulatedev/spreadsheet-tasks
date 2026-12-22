// Record Claude solving the spreadsheet tasks on Capsulate desktop capsules, and grade each run with its verifier.
//
//   npm install
//   export CAPSULATE_API_KEY="cap_live_..."   # dashboard: Settings, API and Keys
//   ant auth login                            # or set ANTHROPIC_API_KEY
//   npm start -- demo-margin-percent          # one task
//   npm start -- --all                        # every task in tasks.json
//   npm start -- --all --dry-run              # what would run, and the caps; no capsule, no model call
//   npm start -- demo-margin-percent --by-hand  # you do the task in the browser, the verifier grades it; no model
//
// Each run: launch a fresh desktop capsule (the reset), put the untouched start files in ~/Documents, open the workbook
// in LibreOffice Calc, start the screen recording, and let Claude work with screenshots, mouse and keyboard only. When
// Claude stops, the recording stops, the verifier is copied into the capsule (only now, so the agent never had it) and
// grades the saved file there. The capsule is destroyed. Everything lands in runs/<stamp>/<task>/.
//
// Money: every model call is priced from its usage as it arrives. A run stops at MAX_RUN_USD (default 3), and --all
// starts no run that could take the total past MAX_TOTAL_USD (default 25).

import Anthropic from "@anthropic-ai/sdk";
import { Capsulate, type Capsule } from "@capsulate/sdk";
import { CapsulateComputerToolset } from "@capsulate/ai-tools/claude";
import { mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { basename, dirname, join, relative } from "node:path";
import { createInterface } from "node:readline/promises";
import { fileURLToPath } from "node:url";

interface Task {
  id: string;
  title: string;
  difficulty: string;
  public: boolean;
  output: string;
  startFiles: string[];
  instruction: string;
  prompt: string;
}

interface VerifierResult {
  task: string;
  passed: boolean;
  reason: string;
  error: boolean;
  score: number;
  seconds: number;
  checks: { name: string; passed: boolean; detail: string }[];
}

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, "..");
const TASKS: Task[] = JSON.parse(readFileSync(join(HERE, "tasks.json"), "utf8"));

const MODEL = process.env.MODEL ?? "claude-opus-5-6";
const EFFORT = (process.env.EFFORT ?? "medium") as "low" | "medium" | "high" | "xhigh" | "max";
const MAX_ITERATIONS = Number(process.env.MAX_ITERATIONS ?? 60);
const MAX_RUN_USD = Number(process.env.MAX_RUN_USD ?? 3);
const MAX_TOTAL_USD = Number(process.env.MAX_TOTAL_USD ?? 25);
const TEMPLATE = process.env.TEMPLATE ?? "ubuntu-22.04-desktop";
const SIZE = process.env.SIZE ?? "2c4g";
const HOME = "/home/capsulate";
const DOCS = `${HOME}/Documents`;
// The macro watch (docker/macro-watch): a run during which a macro window was open does not count.
const WATCH = "/tmp/.calc-macro-watch";
const AUDIT = "/tmp/.calc-macro-audit";
// Anchored on the watch's own command line, so pkill never matches the shell that runs it.
const STOP_WATCH = `pkill -f '^/bin/sh ${WATCH} ' >/dev/null 2>&1`;

// USD per million tokens: input, output, cache read, cache write (5 minutes). Claude API list prices, 2026-12.
const RATES: Record<string, [number, number, number, number]> = {
  "claude-opus-5-6": [4, 20, 0.2, 5],
  "claude-opus-5-5": [4, 20, 0.2, 5],
  "claude-sonnet-5-6": [2, 10, 0.1, 2.5],
};

const SYSTEM =
  "You operate an Ubuntu 22.04 desktop in an isolated cloud VM, through screenshots, the mouse and the keyboard. " +
  "Take a screenshot before you act and after anything that changes the screen. Work in the application that is " +
  "open; do not open a terminal. Save your work the way the task says. When the task is done, say in one or two " +
  "sentences what you did.";

function usage(): never {
  console.error("usage: npm start -- <task-id>... | --all [--public-only] [--dry-run] [--measure-rollback]");
  console.error("       npm start -- <task-id> --by-hand");
  console.error(`tasks: ${TASKS.map((t) => t.id).join(", ")}`);
  process.exit(2);
}

function priced(u: Anthropic.Beta.BetaUsage): number {
  const [inp, out, read, write] = RATES[MODEL] ?? RATES["claude-opus-5-6"];
  const m = 1_000_000;
  return (
    (u.input_tokens * inp) / m +
    (u.output_tokens * out) / m +
    ((u.cache_read_input_tokens ?? 0) * read) / m +
    ((u.cache_creation_input_tokens ?? 0) * write) / m
  );
}

function files(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    if (name === "__pycache__" || name.endsWith(".pyc")) continue;
    const p = join(dir, name);
    if (statSync(p).isDirectory()) out.push(...files(p));
    else out.push(p);
  }
  return out;
}

async function sh(capsule: Capsule, code: string, timeoutSec = 60): Promise<string> {
  const r = await capsule.run(code, { lang: "bash", timeoutSec });
  if (r.exitCode !== 0) throw new Error(`capsule command failed (${r.exitCode}): ${code}\n${r.stderr || r.stdout}`);
  return r.stdout;
}

/** The task's start state: only the untouched start files in ~/Documents, the workbook open in Calc, maximized. */
export async function setUp(capsule: Capsule, task: Task): Promise<void> {
  await sh(capsule, `rm -rf ${DOCS} && install -d -o capsulate -g capsulate ${DOCS}`);
  for (const f of task.startFiles) {
    await capsule.writeFile(`${DOCS}/${f}`, readFileSync(join(ROOT, "calcverify", "start", f)));
  }
  await sh(capsule, `chown capsulate:capsulate ${DOCS}/* && chmod 0644 ${DOCS}/*`);
  const opened = await capsule.open(`${DOCS}/larkspur-q4.ods`, { kind: "file", waitMs: 30000 });
  if (!opened.ok) throw new Error(`Calc did not open the workbook: ${JSON.stringify(opened)}`);
  await capsule.windowAction("maximize", { title: "larkspur-q4" }).catch(() => undefined);
  await capsule.writeFile(WATCH, readFileSync(join(ROOT, "docker", "macro-watch")));
  await sh(capsule, `${STOP_WATCH}; rm -f ${AUDIT}; chmod 0755 ${WATCH} && ` +
    `DISPLAY=:1 setsid -f ${WATCH} ${AUDIT} </dev/null >/dev/null 2>&1`);
}

/** The macro windows the watch saw during the run (one line each, "<epoch> <window title>"); stops the watch. */
export async function macroWindows(capsule: Capsule): Promise<string[]> {
  const r = await capsule.run(`cat ${AUDIT} 2>/dev/null; ${STOP_WATCH}; true`, { lang: "bash", timeoutSec: 30 });
  return r.stdout.split("\n").map((l) => l.trim()).filter(Boolean);
}

/** A run that opened a macro window fails, whatever the saved file shows: the tasks are done through Calc itself. */
export function withMacroRule(result: VerifierResult, seen: string[]): VerifierResult {
  if (seen.length === 0) return result;
  const title = seen[0].split(" ").slice(1).join(" ");
  return {
    ...result, passed: false, score: 0,
    reason: `a macro window was open during the run (${title}); the tasks are done through Calc itself`,
    checks: [...result.checks, { name: "no macros", passed: false, detail: title }],
  };
}

/**
 * Copy the verifier in (after the run) and grade the saved file inside the capsule. On the desktop template
 * commands and file writes run as the desktop user, which cannot write under /root, so the verifier goes to /tmp.
 * The agent has stopped by then, so it never sees the verifier.
 */
export async function grade(capsule: Capsule, task: Task): Promise<VerifierResult> {
  const dest = `/tmp/verifier-${Date.now()}`;
  const paths = files(join(ROOT, "calcverify")).map((p) => [p, relative(ROOT, p).split("\\").join("/")]);
  const dirs = [...new Set(paths.map(([, rel]) => `${dest}/${rel.split("/").slice(0, -1).join("/")}`))];
  await sh(capsule, `install -d -m 0700 ${dirs.join(" ")}`);
  for (const [p, rel] of paths) await capsule.writeFile(`${dest}/${rel}`, readFileSync(p));
  const r = await capsule.run(`cd ${dest} && python3 -m calcverify ${task.id} --documents ${DOCS}`, {
    lang: "bash",
    timeoutSec: 300,
  });
  try {
    return JSON.parse(r.stdout) as VerifierResult;
  } catch {
    return {
      task: task.id, passed: false, error: true, score: 0, seconds: 0, checks: [],
      reason: `the verifier did not answer (exit ${r.exitCode}): ${(r.stderr || r.stdout).slice(-400)}`,
    };
  }
}

async function runTask(cap: Capsulate, client: Anthropic, task: Task, outDir: string, measureRollback: boolean) {
  mkdirSync(outDir, { recursive: true });
  const record: Record<string, unknown> = { task: task.id, model: MODEL, effort: EFFORT, template: TEMPLATE, size: SIZE };
  const transcript: unknown[] = [];
  let cost = 0;
  let iterations = 0;
  let stopped = "";

  const t0 = Date.now();
  const capsule = await cap.capsules.launch({ template: TEMPLATE, size: SIZE, record: false });
  record.capsule = capsule.id;
  record.launchMs = Date.now() - t0;
  console.log(`[${task.id}] launched ${capsule.id} in ${record.launchMs} ms`);
  let live: Capsule = capsule;
  const computer = new CapsulateComputerToolset(capsule, { confirm: () => true });
  try {
    const t1 = Date.now();
    await setUp(capsule, task);
    record.setUpMs = Date.now() - t1;
    record.resetMs = Date.now() - t0;
    let checkpointId: string | undefined;
    if (measureRollback) {
      const t = Date.now();
      checkpointId = (await capsule.checkpoint(`${task.id}-start`)).id;
      record.checkpointMs = Date.now() - t;
    }
    const watch = await capsule.consoleLink({ mode: "view", ttlSec: 3600 });
    console.log(`[${task.id}] ready in ${record.resetMs} ms; watch: ${watch.url}`);

    await capsule.recordings.start(capsule.id, { fps: 8 });
    const t2 = Date.now();
    const runner = client.beta.messages.toolRunner({
      model: MODEL,
      max_tokens: 16000,
      thinking: { type: "adaptive", display: "updates" },
      output_config: { effort: EFFORT },
      betas: ["thinking-display-updates-2026-08-18", "server-side-fallback-2026-07-01"],
      fallbacks: "default",
      cache_control: { type: "ephemeral" },
      max_iterations: MAX_ITERATIONS,
      system: SYSTEM,
      tools: [computer],
      messages: [{ role: "user", content: task.prompt }],
    });
    for await (const message of runner) {
      iterations += 1;
      cost += priced(message.usage);
      const entry = {
        at: Date.now() - t2,
        stop: message.stop_reason,
        usage: message.usage,
        blocks: message.content.map((b) =>
          b.type === "text" ? { text: b.text }
          : b.type === "thinking" ? { note: b.thinking }
          : b.type === "tool_use" ? { action: b.name, input: b.input }
          : { type: b.type },
        ),
      };
      transcript.push(entry);
      for (const b of entry.blocks) {
        if ("text" in b && b.text?.trim()) console.log(`[${task.id}] claude: ${b.text.trim()}`);
        if ("note" in b && b.note?.trim()) console.log(`[${task.id}] note: ${b.note.trim()}`);
        if ("action" in b) console.log(`[${task.id}]   ${b.action} ${JSON.stringify(b.input)}`);
      }
      if (message.stop_reason === "refusal") stopped = "refusal";
      if (cost > MAX_RUN_USD) {
        stopped = `cost cap: ${cost.toFixed(2)} USD is over MAX_RUN_USD ${MAX_RUN_USD}`;
        break;
      }
    }
    if (!stopped && iterations >= MAX_ITERATIONS) stopped = `iteration cap ${MAX_ITERATIONS}`;
    record.agentMs = Date.now() - t2;

    const rec = await capsule.recordings.stop(capsule.id);
    if ("id" in rec && rec.id) {
      const bytes = await capsule.recordings.downloadBytes(capsule.id, rec.id).catch(() => undefined);
      if (bytes) writeFileSync(join(outDir, "recording.mp4"), Buffer.from(bytes));
      record.recording = { id: rec.id, bytes: bytes?.byteLength, durationMs: rec.durationMs };
    }

    // Keep the saved file first: if grading in the capsule fails, `python3 -m calcverify <task> --file <it>` grades it.
    const saved = await capsule.readFile(`${DOCS}/${task.output}`).catch(() => undefined);
    if (saved?.contentB64) writeFileSync(join(outDir, task.output), Buffer.from(saved.contentB64, "base64"));
    const seen = await macroWindows(capsule).catch(() => [] as string[]);
    record.macroWindows = seen;
    const graded = await grade(capsule, task).catch((e: Error): VerifierResult => ({
      task: task.id, passed: false, error: true, score: 0, seconds: 0, checks: [],
      reason: `grading in the capsule failed: ${e.message}`,
    }));
    const result = withMacroRule(graded, seen);
    record.result = result;

    if (checkpointId) {
      const t = Date.now();
      live = await capsule.rollback(checkpointId);
      record.rollbackMs = Date.now() - t;
    }
    console.log(`[${task.id}] ${result.passed ? "PASSED" : "FAILED"}: ${result.reason} (${cost.toFixed(2)} USD)`);
  } finally {
    record.iterations = iterations;
    record.costUsd = Number(cost.toFixed(4));
    record.stopped = stopped || "claude finished";
    writeFileSync(join(outDir, "transcript.json"), JSON.stringify(transcript, null, 2));
    writeFileSync(join(outDir, "run.json"), JSON.stringify(record, null, 2));
    await computer.close();
    await live.destroy().catch(() => undefined);
    if (live !== capsule) await capsule.destroy().catch(() => undefined);
  }
  return { cost, passed: (record.result as VerifierResult | undefined)?.passed ?? false };
}

/** No model: a person does the task through a control link, presses Enter, and the verifier grades the saved file. */
async function byHand(cap: Capsulate, task: Task) {
  const t0 = Date.now();
  const capsule = await cap.capsules.launch({ template: TEMPLATE, size: SIZE, record: false });
  try {
    await setUp(capsule, task);
    console.log(`ready in ${Date.now() - t0} ms\n\n${task.instruction}\n`);
    const link = await capsule.consoleLink({ mode: "control", ttlSec: 3600 });
    console.log(`do it here: ${link.url}`);
    const rl = createInterface({ input: process.stdin, output: process.stdout });
    await rl.question("press Enter when the file is saved ");
    rl.close();
    const result = await grade(capsule, task);
    console.log(`${result.passed ? "PASSED" : "FAILED"}: ${result.reason}`);
    for (const c of result.checks) console.log(`  ${c.passed ? "ok  " : "FAIL"} ${c.name}${c.detail ? `: ${c.detail}` : ""}`);
  } finally {
    await capsule.destroy().catch(() => undefined);
  }
}

async function main() {
  const args = process.argv.slice(2);
  const flags = new Set(args.filter((a) => a.startsWith("--")));
  const ids = args.filter((a) => !a.startsWith("--"));
  let tasks = flags.has("--all") ? TASKS : TASKS.filter((t) => ids.includes(t.id));
  if (flags.has("--public-only")) tasks = tasks.filter((t) => t.public);
  const unknown = ids.filter((id) => !TASKS.some((t) => t.id === id));
  if (unknown.length || tasks.length === 0) usage();

  const apiKey = process.env.CAPSULATE_API_KEY;
  if (!apiKey && !flags.has("--dry-run")) {
    console.error("Set CAPSULATE_API_KEY first (dashboard: Settings, API and Keys).");
    process.exit(1);
  }
  if (flags.has("--by-hand")) {
    if (tasks.length !== 1) usage();
    return byHand(new Capsulate({ apiKey }), tasks[0]);
  }

  console.log(`${tasks.length} run(s) on ${MODEL} (effort ${EFFORT}), ${TEMPLATE} ${SIZE}`);
  console.log(`caps: ${MAX_RUN_USD} USD a run, ${MAX_TOTAL_USD} USD in all, ${MAX_ITERATIONS} model turns a run`);
  if (!RATES[MODEL]) console.log(`no price list for ${MODEL}: costed at Opus rates`);
  if (flags.has("--dry-run")) {
    for (const t of tasks) console.log(`  ${t.id} (${t.difficulty})`);
    return;
  }

  const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
  const cap = new Capsulate({ apiKey });
  const client = new Anthropic();
  const summary: unknown[] = [];
  let spent = 0;
  for (const task of tasks) {
    if (spent + MAX_RUN_USD > MAX_TOTAL_USD) {
      console.log(`stopping before ${task.id}: ${spent.toFixed(2)} USD spent, another run could pass ${MAX_TOTAL_USD} USD`);
      break;
    }
    try {
      const r = await runTask(cap, client, task, join(HERE, "runs", stamp, task.id), flags.has("--measure-rollback"));
      spent += r.cost;
      summary.push({ task: task.id, passed: r.passed, costUsd: Number(r.cost.toFixed(4)) });
    } catch (e) {
      console.error(`[${task.id}] run failed: ${(e as Error).message}`);
      summary.push({ task: task.id, passed: false, error: (e as Error).message });
    }
  }
  const out = join(HERE, "runs", stamp, "summary.json");
  mkdirSync(dirname(out), { recursive: true });
  writeFileSync(out, JSON.stringify({ model: MODEL, effort: EFFORT, spentUsd: Number(spent.toFixed(4)), runs: summary }, null, 2));
  console.log(`\n${spent.toFixed(2)} USD in all; summary: ${relative(process.cwd(), out)}`);
}

// Runs when started as a program (`tsx run.ts`); importing it for setUp and grade runs nothing.
if (basename(process.argv[1] ?? "") === "run.ts") await main();
