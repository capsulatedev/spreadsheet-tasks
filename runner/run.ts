// Record Claude solving the spreadsheet tasks on Capsulate desktop capsules, and grade each run with its verifier.
//
//   npm install
//   export CAPSULATE_API_KEY="cap_live_..."   # dashboard: Settings, API and Keys
//   ant auth login                            # or set ANTHROPIC_API_KEY
//   npm start -- demo-margin-percent          # one task
//   npm start -- --all                        # every sample task in tasks.json (--set hard|frontier|deep: the long sets)
//   npm start -- --all --dry-run              # what would run, and the caps; no capsule, no model call
//   npm start -- demo-margin-percent --by-hand  # you do the task in the browser, the verifier grades it; no model
//
// Each run: launch a fresh desktop capsule (the reset), put the untouched start files in ~/Documents, open the workbook
// in LibreOffice Calc, start the screen recording, and let Claude work with screenshots, mouse and keyboard only. When
// Claude stops, the recording stops, every file in ~/Documents is kept, the verifier is copied into the capsule (only
// now, so the agent never had it) and grades the saved files there. The capsule is destroyed. Everything lands in
// <out>/<model>-<effort>/<task>/<NN>/, where <out> is --out or runs/<time>.
//
// Pass rates: MODELS="claude-fable-5-2:high,claude-opus-5-6:medium" and --repeat N run N rounds; a round is one run of
// every task on every model. --parallel K runs K at once. Run the same command again to resume: a run that ended with
// a verifier answer counts, one that did not (the capsule or the API failed) is run again, and a run you mark in
// <out>/notes.json as {"<model>-<effort>/<task>/<NN>": {"env": "why"}} does not count and is run again.
// `npx tsx table.ts <out>` writes the pass-rate table.
//
// Money: every model call is priced from its usage as it arrives. A run stops at MAX_RUN_USD, and no run starts that
// could take the spend of every run under <out> past MAX_TOTAL_USD; from round 2 on, a round starts only when its
// cost, guessed from the rounds before, fits. Sample tasks: 3 and 25 USD by default. The long tasks: 20 USD a run,
// and MAX_TOTAL_USD must be set.

import Anthropic from "@anthropic-ai/sdk";
import { Capsulate, type Capsule } from "@capsulate/sdk";
import { CapsulateComputerToolset } from "@capsulate/ai-tools/claude";
import { existsSync, mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { basename, dirname, join, relative, resolve } from "node:path";
import { createInterface } from "node:readline/promises";
import { fileURLToPath } from "node:url";

export interface Task {
  id: string;
  title: string;
  difficulty: string;
  public: boolean;
  /** "sample": the ten tasks and two demos; "hard", "frontier" and "deep": the long tasks of the pass-rate tables. */
  group: string;
  output: string;
  /** Other files the task saves in ~/Documents, graded with the output. */
  keep: string[];
  startFiles: string[];
  /** The workbook open in Calc at the start (larkspur-q4.ods unless the task says otherwise). */
  workbook?: string;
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

type Effort = "low" | "medium" | "high" | "xhigh" | "max";

/** One model at one effort; its runs go to <out>/<key>/. */
export interface Arm {
  model: string;
  effort: Effort;
  key: string;
}

/** What every run of a batch shares. */
export interface Settings {
  iterations: number;
  runUsd: number;
  totalUsd: number;
  fallbacks: boolean;
  /** Server-side clearing of old screenshots: keep the last `keep` tool results once the input passes `at` tokens. */
  clear?: { keep: number; at: number };
  measureRollback: boolean;
}

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, "..");
const TASKS: Task[] = JSON.parse(readFileSync(join(HERE, "tasks.json"), "utf8"));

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
  "claude-fable-5-2": [8, 40, 0.2, 10],
  "claude-opus-5-6": [4, 20, 0.2, 5],
  "claude-opus-5-5": [4, 20, 0.2, 5],
  "claude-sonnet-5-6": [2, 10, 0.1, 2.5],
};
// A model missing from RATES (a fallback, say) is costed at the dearest row, so the caps err on the safe side.
const DEAREST = RATES["claude-fable-5-2"];

const SYSTEM =
  "You operate an Ubuntu 22.04 desktop in an isolated cloud VM, through screenshots, the mouse and the keyboard. " +
  "Take a screenshot before you act and after anything that changes the screen. Work in the applications the task " +
  "names; do not open a terminal. Save your work the way the task says. When the task is done, say in one or two " +
  "sentences what you did.";

function usage(): never {
  console.error("usage: npm start -- <task-id>... | --all [--set sample|hard|frontier|deep] [--public-only]");
  console.error("         [--repeat N] [--parallel K] [--out DIR] [--dry-run] [--measure-rollback]");
  console.error("       npm start -- <task-id> --by-hand");
  console.error(`tasks: ${TASKS.map((t) => t.id).join(", ")}`);
  process.exit(2);
}

/** MODELS="model[:effort],..." or MODEL and EFFORT. Effort defaults to high on Fable models and medium elsewhere. */
export function arms(env: NodeJS.ProcessEnv): Arm[] {
  const list = env.MODELS ? env.MODELS.split(",").map((s) => s.trim()).filter(Boolean)
    : [`${env.MODEL ?? "claude-opus-5-6"}${env.EFFORT ? `:${env.EFFORT}` : ""}`];
  return list.map((item) => {
    const [model, given] = item.split(":");
    const effort = (given ?? (model.startsWith("claude-fable") ? "high" : "medium")) as Effort;
    if (!["low", "medium", "high", "xhigh", "max"].includes(effort)) throw new Error(`unknown effort in ${item}`);
    return { model, effort, key: `${model}-${effort}` };
  });
}

function rate(model: string | null | undefined, fallback: string) {
  return RATES[model ?? fallback] ?? RATES[fallback] ?? DEAREST;
}

/**
 * USD for one response. A turn that a fallback model finished lists each attempt in `usage.iterations`, each priced
 * at its own model's rates; any other turn is priced from the top-level counts at the requested model's rates.
 */
export function priced(u: Anthropic.Beta.BetaUsage, model: string): number {
  const m = 1_000_000;
  const cost = (n: { input_tokens: number; output_tokens: number; cache_read_input_tokens?: number | null;
    cache_creation_input_tokens?: number | null }, r: [number, number, number, number]) =>
    (n.input_tokens * r[0] + n.output_tokens * r[1] + (n.cache_read_input_tokens ?? 0) * r[2] +
      (n.cache_creation_input_tokens ?? 0) * r[3]) / m;
  const steps = (u.iterations ?? []).filter((i) => i.type === "message" || i.type === "fallback_message");
  if (steps.some((i) => i.type === "fallback_message")) {
    return steps.reduce((sum, i) => sum + cost(i, rate("model" in i ? i.model : null, model)), 0);
  }
  return cost(u, rate(model, model));
}

/** The model that finished this turn when it was not the requested one (a server-side fallback), else undefined. */
export function fallbackModel(u: Anthropic.Beta.BetaUsage): string | undefined {
  const hop = (u.iterations ?? []).find((i) => i.type === "fallback_message");
  return hop && "model" in hop ? String(hop.model) : undefined;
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
  const workbook = task.workbook ?? "larkspur-q4.ods";
  const opened = await capsule.open(`${DOCS}/${workbook}`, { kind: "file", waitMs: 30000 });
  if (!opened.ok) throw new Error(`Calc did not open the workbook: ${JSON.stringify(opened)}`);
  await capsule.windowAction("maximize", { title: workbook.replace(/\.ods$/, "") }).catch(() => undefined);
  await capsule.writeFile(WATCH, readFileSync(join(ROOT, "docker", "macro-watch")));
  // A file written outside the home folder is not the desktop user's, so it cannot chmod the watch ("Operation not
  // permitted"): run it through /bin/sh, which gives the same command line STOP_WATCH anchors on.
  await sh(capsule, `${STOP_WATCH}; rm -f ${AUDIT}; ` +
    `DISPLAY=:1 setsid -f /bin/sh ${WATCH} ${AUDIT} </dev/null >/dev/null 2>&1`);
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

/** Keeps every file the run left in ~/Documents (not LibreOffice's lock files) under <dir>/documents/. */
async function keepDocuments(capsule: Capsule, dir: string): Promise<string[]> {
  const listing = await sh(capsule, `cd ${DOCS} && find . -maxdepth 2 -type f ! -name '.~lock*' -size -50M -printf '%P\\n'`);
  const names = listing.split("\n").map((l) => l.trim()).filter(Boolean);
  for (const name of names) {
    const file = await capsule.readFile(`${DOCS}/${name}`).catch(() => undefined);
    if (!file?.contentB64) continue;
    const dest = join(dir, "documents", name);
    mkdirSync(dirname(dest), { recursive: true });
    writeFileSync(dest, Buffer.from(file.contentB64, "base64"));
  }
  return names;
}

export interface Outcome {
  cost: number;
  /** The verifier answered, so the run counts (unless marked in notes.json later). */
  counted: boolean;
  passed: boolean;
}

/** One run of one task on one model, written to outDir. Never throws: a failure is written into run.json. */
async function runTask(cap: Capsulate, client: Anthropic, task: Task, arm: Arm, set: Settings, outDir: string,
  tag: string): Promise<Outcome> {
  mkdirSync(outDir, { recursive: true });
  const record: Record<string, unknown> = {
    task: task.id, model: arm.model, effort: arm.effort, template: TEMPLATE, size: SIZE,
    caps: { iterations: set.iterations, runUsd: set.runUsd }, fallbacks: set.fallbacks, clear: set.clear ?? null,
    startedAt: new Date().toISOString(),
  };
  const transcript: unknown[] = [];
  const tokens = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 };
  const servedBy = new Set<string>();
  let cost = 0;
  let iterations = 0;
  let fallbackTurns = 0;
  let maxContext = 0;
  let stopped = "";
  let result: VerifierResult | undefined;
  let capsule: Capsule | undefined;
  let live: Capsule | undefined;
  let computer: CapsulateComputerToolset | undefined;
  const t0 = Date.now();
  try {
    capsule = await cap.capsules.launch({ template: TEMPLATE, size: SIZE, record: false });
    live = capsule;
    record.capsule = capsule.id;
    const ends = capsule.data.expiresAt;
    record.expiresAt = ends;
    record.launchMs = Date.now() - t0;
    console.log(`[${tag}] launched ${capsule.id} in ${record.launchMs} ms`);
    if (ends && Date.parse(ends) - Date.now() < 3 * 3600_000) {
      console.log(`[${tag}] warning: the capsule ends at ${ends}, which may cut a long run short`);
    }
    computer = new CapsulateComputerToolset(capsule, { confirm: () => true });
    const t1 = Date.now();
    await setUp(capsule, task);
    record.setUpMs = Date.now() - t1;
    record.resetMs = Date.now() - t0;
    let checkpointId: string | undefined;
    if (set.measureRollback) {
      const t = Date.now();
      checkpointId = (await capsule.checkpoint(`${task.id}-start`)).id;
      record.checkpointMs = Date.now() - t;
    }
    const watch = await capsule.consoleLink({ mode: "view", ttlSec: 3600 });
    console.log(`[${tag}] ready in ${record.resetMs} ms; watch: ${watch.url}`);

    await capsule.recordings.start(capsule.id, { fps: 8 });
    const t2 = Date.now();
    const betas = ["thinking-display-updates-2026-08-18"];
    if (set.fallbacks) betas.push("server-side-fallback-2026-07-01");
    if (set.clear) betas.push("context-management-2025-06-27");
    const runner = client.beta.messages.toolRunner({
      model: arm.model,
      max_tokens: 16000,
      thinking: { type: "adaptive", display: "updates" },
      output_config: { effort: arm.effort },
      betas,
      ...(set.fallbacks ? { fallbacks: "default" as const } : {}),
      // Context editing needs the whole conversation on every request, so the clearing run sends it without a thread.
      ...(set.clear ? {
        thread: false as const,
        context_management: {
          edits: [{
            type: "clear_tool_uses_20250919" as const,
            trigger: { type: "input_tokens" as const, value: set.clear.at },
            keep: { type: "tool_uses" as const, value: set.clear.keep },
            clear_at_least: { type: "input_tokens" as const, value: Math.floor(set.clear.at / 2) },
          }],
        },
      } : {}),
      cache_control: { type: "ephemeral" },
      max_iterations: set.iterations,
      system: SYSTEM,
      tools: [computer],
      messages: [{ role: "user", content: task.prompt }],
    });
    for await (const message of runner) {
      iterations += 1;
      const u = message.usage;
      cost += priced(u, arm.model);
      tokens.input += u.input_tokens;
      tokens.output += u.output_tokens;
      tokens.cacheRead += u.cache_read_input_tokens ?? 0;
      tokens.cacheWrite += u.cache_creation_input_tokens ?? 0;
      const context = u.input_tokens + (u.cache_read_input_tokens ?? 0) + (u.cache_creation_input_tokens ?? 0);
      maxContext = Math.max(maxContext, context);
      const fallback = fallbackModel(u);
      if (fallback) {
        fallbackTurns += 1;
        servedBy.add(fallback);
      }
      const entry = {
        at: Date.now() - t2,
        model: message.model,
        fallback,
        stop: message.stop_reason,
        context,
        cost: Number(cost.toFixed(4)),
        usage: u,
        cleared: message.context_management?.applied_edits,
        blocks: message.content.map((b) =>
          b.type === "text" ? { text: b.text }
          : b.type === "thinking" ? { note: b.thinking }
          : b.type === "tool_use" ? { action: b.name, input: b.input }
          : { type: b.type },
        ),
      };
      transcript.push(entry);
      for (const b of entry.blocks) {
        if ("text" in b && b.text?.trim()) console.log(`[${tag}] claude: ${b.text.trim()}`);
        if ("note" in b && b.note?.trim()) console.log(`[${tag}] note: ${b.note.trim()}`);
        if ("action" in b) console.log(`[${tag}]   ${b.action} ${JSON.stringify(b.input)}`);
      }
      if (fallback) console.log(`[${tag}] this turn was finished by ${fallback}, not ${arm.model}`);
      if (message.stop_reason === "refusal") stopped = "refusal";
      if (cost > set.runUsd) {
        stopped = `cost cap: ${cost.toFixed(2)} USD is over MAX_RUN_USD ${set.runUsd}`;
        break;
      }
    }
    if (!stopped && iterations >= set.iterations) stopped = `iteration cap ${set.iterations}`;
    record.agentMs = Date.now() - t2;

    const rec = await capsule.recordings.stop(capsule.id);
    if ("id" in rec && rec.id) {
      const bytes = await capsule.recordings.downloadBytes(capsule.id, rec.id).catch(() => undefined);
      if (bytes) writeFileSync(join(outDir, "recording.mp4"), Buffer.from(bytes));
      record.recording = { id: rec.id, bytes: bytes?.byteLength, durationMs: rec.durationMs };
    }

    // Keep the saved files first: if grading in the capsule fails, `python3 -m calcverify <task> --documents <them>`
    // grades them.
    record.documents = await keepDocuments(capsule, outDir).catch((e: Error) => `not kept: ${e.message}`);
    const seen = await macroWindows(capsule).catch(() => [] as string[]);
    record.macroWindows = seen;
    const graded = await grade(capsule, task).catch((e: Error): VerifierResult => ({
      task: task.id, passed: false, error: true, score: 0, seconds: 0, checks: [],
      reason: `grading in the capsule failed: ${e.message}`,
    }));
    result = withMacroRule(graded, seen);
    record.result = result;

    if (checkpointId) {
      const t = Date.now();
      live = await capsule.rollback(checkpointId);
      record.rollbackMs = Date.now() - t;
    }
    console.log(`[${tag}] ${result.passed ? "PASSED" : "FAILED"}: ${result.reason} (${cost.toFixed(2)} USD, ` +
      `${iterations} turns)`);
  } catch (e) {
    record.error = (e as Error).message;
    console.error(`[${tag}] run failed: ${(e as Error).message}`);
  } finally {
    record.endedAt = new Date().toISOString();
    record.iterations = iterations;
    record.costUsd = Number(cost.toFixed(4));
    record.tokens = tokens;
    // Where the money went, at the requested model's rates: when cache reads dominate, the context is the cost, and
    // clearing old screenshots (KEEP_TOOL_RESULTS) is the lever to measure.
    const r = rate(arm.model, arm.model);
    record.costParts = Object.fromEntries(([["input", tokens.input * r[0]], ["output", tokens.output * r[1]],
      ["cacheRead", tokens.cacheRead * r[2]], ["cacheWrite", tokens.cacheWrite * r[3]]] as [string, number][])
      .map(([k, v]) => [k, Number((v / 1_000_000).toFixed(4))]));
    record.maxContext = maxContext;
    record.fallbackTurns = fallbackTurns;
    record.servedBy = [...servedBy];
    record.stopped = stopped || (record.error ? "error" : "claude finished");
    writeFileSync(join(outDir, "transcript.json"), JSON.stringify(transcript, null, 2));
    writeFileSync(join(outDir, "run.json"), JSON.stringify(record, null, 2));
    await computer?.close();
    await live?.destroy().catch(() => undefined);
    if (capsule && live !== capsule) await capsule.destroy().catch(() => undefined);
  }
  const counted = !!result && !result.error;
  return { cost, counted, passed: counted && !!result?.passed && fallbackTurns === 0 };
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

/** A run on disk: <out>/<arm>/<task>/<NN>/run.json. */
export interface RunEntry {
  arm: string;
  task: string;
  n: number;
  key: string;
  record: Record<string, any>;
  /** The verifier answered and notes.json does not mark the run as caused by the environment. */
  counted: boolean;
  /** notes.json: why the environment, not the model, failed this run (the run is done again). */
  env?: string;
  /** notes.json: one line on why the model failed, for the table. */
  why?: string;
}

export function runKey(arm: string, task: string, n: number) {
  return `${arm}/${task}/${String(n).padStart(2, "0")}`;
}

function dirs(p: string): string[] {
  return existsSync(p) ? readdirSync(p).filter((n) => statSync(join(p, n)).isDirectory()) : [];
}

/** Every run under out, and the spend of every run.json anywhere under it (runs moved aside still cost money). */
export function ledger(out: string): { runs: RunEntry[]; spent: number; last: Map<string, number> } {
  const notesPath = join(out, "notes.json");
  const notes: Record<string, { env?: string; why?: string }> =
    existsSync(notesPath) ? JSON.parse(readFileSync(notesPath, "utf8")) : {};
  let spent = 0;
  const walk = (p: string) => {
    for (const name of existsSync(p) ? readdirSync(p) : []) {
      const q = join(p, name);
      if (name === "run.json") spent += Number(JSON.parse(readFileSync(q, "utf8")).costUsd ?? 0);
      else if (name !== "documents" && statSync(q).isDirectory()) walk(q);
    }
  };
  walk(out);
  const runs: RunEntry[] = [];
  const last = new Map<string, number>();
  for (const arm of dirs(out)) {
    for (const task of dirs(join(out, arm))) {
      for (const nn of dirs(join(out, arm, task)).filter((d) => /^\d+$/.test(d))) {
        const n = Number(nn);
        last.set(`${arm}/${task}`, Math.max(last.get(`${arm}/${task}`) ?? 0, n));
        const file = join(out, arm, task, nn, "run.json");
        if (!existsSync(file)) continue;
        const record = JSON.parse(readFileSync(file, "utf8"));
        const key = runKey(arm, task, n);
        const note = notes[key] ?? {};
        const answered = !!record.result && !record.result.error;
        runs.push({ arm, task, n, key, record, counted: answered && !note.env, env: note.env, why: note.why });
      }
    }
  }
  return { runs, spent, last };
}

/** The cost one more run of this task on this arm is likely to have, from the runs so far. */
function expected(runs: RunEntry[], arm: string, task: string, fallback: number): number {
  const mean = (xs: number[]) => xs.reduce((a, b) => a + b, 0) / xs.length;
  const same = runs.filter((r) => r.arm === arm && r.task === task).map((r) => Number(r.record.costUsd ?? 0));
  if (same.length) return mean(same);
  const armRuns = runs.filter((r) => r.arm === arm).map((r) => Number(r.record.costUsd ?? 0));
  return armRuns.length ? mean(armRuns) : fallback;
}

/**
 * Runs `rounds` rounds of every task on every arm into out, K at a time, resuming from what is there. A pair that
 * ended without a verifier answer is tried again, twice at most. A run starts only while the spend under out plus
 * MAX_RUN_USD for each run under way, this one included, stays within MAX_TOTAL_USD; from the second round on, a
 * round starts only when its guessed cost (the mean of the runs so far, plus 15 percent) fits what is left.
 */
export type RunOne = (task: Task, arm: Arm, dir: string, tag: string) => Promise<Outcome>;

export async function batch(runOne: RunOne, tasks: Task[], armList: Arm[], set: Settings, out: string, rounds: number,
  parallel: number) {
  const mine: unknown[] = [];
  const start = ledger(out);
  let spent = start.spent;
  const next = new Map(start.last);
  for (let round = 1; round <= rounds; round++) {
    const book = ledger(out);
    spent = book.spent;
    const count = (arm: string, task: string) => book.runs.filter((r) => r.arm === arm && r.task === task && r.counted).length;
    const need = tasks.flatMap((task) => armList.filter((arm) => count(arm.key, task.id) < round).map((arm) => ({ task, arm })));
    if (need.length === 0) continue;
    const guess = 1.15 * need.reduce((sum, j) => sum + expected(book.runs, j.arm.key, j.task.id, set.runUsd), 0);
    console.log(`round ${round}: ${need.length} run(s), about ${guess.toFixed(2)} USD; ${spent.toFixed(2)} of ` +
      `${set.totalUsd} USD spent so far`);
    if (book.runs.length > 0 && spent + guess > set.totalUsd) {
      console.log(`stopping before round ${round}: it would cost about ${guess.toFixed(2)} USD and ` +
        `${(set.totalUsd - spent).toFixed(2)} USD is left`);
      break;
    }
    const queue = need.map((j) => ({ ...j, tries: 0 }));
    const running = new Set<Promise<void>>();
    let reserved = 0;
    let out_of_money = false;
    while (queue.length) {
      if (running.size >= parallel) {
        await Promise.race(running);
        continue;
      }
      if (spent + reserved + set.runUsd > set.totalUsd) {
        if (running.size) {
          await Promise.race(running);
          continue;
        }
        console.log(`stopping: ${spent.toFixed(2)} USD spent, another run could pass ${set.totalUsd} USD`);
        out_of_money = true;
        break;
      }
      const job = queue.shift()!;
      const pair = `${job.arm.key}/${job.task.id}`;
      const n = (next.get(pair) ?? 0) + 1;
      next.set(pair, n);
      reserved += set.runUsd;
      const tag = `${job.arm.model} ${job.task.id} #${n}`;
      const p: Promise<void> = (async () => {
        const r = await runOne(job.task, job.arm, join(out, runKey(job.arm.key, job.task.id, n)), tag);
        spent += r.cost;
        mine.push({ run: runKey(job.arm.key, job.task.id, n), passed: r.passed, counted: r.counted, costUsd: Number(r.cost.toFixed(4)) });
        if (!r.counted && job.tries < 2) queue.push({ ...job, tries: job.tries + 1 });
      })().finally(() => {
        reserved -= set.runUsd;
        running.delete(p);
      });
      running.add(p);
    }
    await Promise.all(running);
    if (out_of_money) break;
  }
  const book = ledger(out);
  for (const arm of armList) {
    const counted = book.runs.filter((r) => r.arm === arm.key && r.counted);
    const passed = counted.filter((r) => r.record.result?.passed && !r.record.fallbackTurns).length;
    console.log(`${arm.key}: ${passed} of ${counted.length} counted runs passed`);
  }
  const file = join(out, `summary-${new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19)}.json`);
  writeFileSync(file, JSON.stringify({ arms: armList, spentUsd: Number(book.spent.toFixed(4)), runs: mine }, null, 2));
  console.log(`\n${book.spent.toFixed(2)} USD spent by every run under ${relative(process.cwd(), out) || "."}; ` +
    `this batch: ${relative(process.cwd(), file)}; table: npx tsx table.ts ${relative(process.cwd(), out) || "."}`);
}

async function main() {
  const args = process.argv.slice(2);
  const valued = new Set(["--set", "--repeat", "--parallel", "--out"]);
  const opts: Record<string, string> = {};
  const flags = new Set<string>();
  const ids: string[] = [];
  for (let i = 0; i < args.length; i++) {
    const a = args[i];
    if (valued.has(a)) {
      if (args[i + 1] === undefined) usage();
      opts[a] = args[++i];
    } else if (a.startsWith("--")) flags.add(a);
    else ids.push(a);
  }
  const group = opts["--set"] ?? "sample";
  if (!["sample", "hard", "frontier", "deep"].includes(group)) usage();
  let tasks = flags.has("--all") ? TASKS.filter((t) => t.group === group) : TASKS.filter((t) => ids.includes(t.id));
  if (flags.has("--public-only")) tasks = tasks.filter((t) => t.public);
  const unknown = ids.filter((id) => !TASKS.some((t) => t.id === id));
  const rounds = Number(opts["--repeat"] ?? 1);
  const parallel = Number(opts["--parallel"] ?? 1);
  if (unknown.length || tasks.length === 0 || !(rounds >= 1) || !(parallel >= 1)) usage();
  const dry = flags.has("--dry-run");

  const apiKey = process.env.CAPSULATE_API_KEY;
  if (!apiKey && !dry) {
    console.error("Set CAPSULATE_API_KEY first (dashboard: Settings, API and Keys).");
    process.exit(1);
  }
  if (flags.has("--by-hand")) {
    if (tasks.length !== 1) usage();
    return byHand(new Capsulate({ apiKey }), tasks[0]);
  }

  // The long tasks get room to work, no default budget, and no fallback model: a turn another model finished would
  // not be the measured model's work.
  const long = tasks.some((t) => t.group !== "sample");
  const env = process.env;
  const set: Settings = {
    iterations: Number(env.MAX_ITERATIONS ?? (long ? 200 : 60)),
    runUsd: Number(env.MAX_RUN_USD ?? (long ? 20 : 3)),
    totalUsd: env.MAX_TOTAL_USD !== undefined ? Number(env.MAX_TOTAL_USD) : long ? NaN : 25,
    fallbacks: env.FALLBACKS ? env.FALLBACKS !== "off" : !long,
    clear: env.KEEP_TOOL_RESULTS
      ? { keep: Number(env.KEEP_TOOL_RESULTS), at: Number(env.CLEAR_AT_TOKENS ?? 100000) }
      : undefined,
    measureRollback: flags.has("--measure-rollback"),
  };
  const armList = arms(env);
  const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
  const out = opts["--out"] ? resolve(opts["--out"]) : join(HERE, "runs", stamp);

  console.log(`${tasks.length} task(s) x ${armList.length} model(s) x ${rounds} round(s), ${parallel} at a time; ` +
    `${TEMPLATE} ${SIZE}; out ${relative(process.cwd(), out) || "."}`);
  for (const arm of armList) {
    console.log(`  ${arm.model}, effort ${arm.effort}${RATES[arm.model] ? "" : " (no price row: costed at the dearest rates)"}`);
  }
  console.log(`caps: ${set.runUsd} USD a run, ${Number.isNaN(set.totalUsd) ? "MAX_TOTAL_USD not set" : `${set.totalUsd} USD`} ` +
    `for every run under out, ${set.iterations} model turns a run; fallback models ${set.fallbacks ? "on" : "off"}` +
    (set.clear ? `; old screenshots cleared above ${set.clear.at} input tokens, last ${set.clear.keep} kept` : ""));
  if (existsSync(out)) {
    const book = ledger(out);
    console.log(`already under out: ${book.runs.filter((r) => r.counted).length} counted run(s) of ` +
      `${book.runs.length}, ${book.spent.toFixed(2)} USD`);
  }
  if (dry) {
    for (const t of tasks) console.log(`  ${t.id} (${t.group}, ${t.difficulty})`);
    return;
  }
  if (!(set.totalUsd > 0)) {
    console.error("Set MAX_TOTAL_USD: the long tasks have no default budget.");
    process.exit(1);
  }
  mkdirSync(out, { recursive: true });
  const cap = new Capsulate({ apiKey });
  const client = new Anthropic({ maxRetries: 8 });
  await batch((task, arm, dir, tag) => runTask(cap, client, task, arm, set, dir, tag), tasks, armList, set, out, rounds,
    parallel);
}

// Runs when started as a program (`tsx run.ts`); importing it (table.ts, or for setUp and grade) runs nothing.
if (basename(process.argv[1] ?? "") === "run.ts") await main();
