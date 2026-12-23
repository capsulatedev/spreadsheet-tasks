// The batch scheduler, the pricing and the pass-rate table, without capsules or model calls: `npm test`.
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { arms, batch, ledger, priced, type Arm, type Outcome, type Settings, type Task } from "./run.js";
import { table } from "./table.js";

const task = (id: string): Task => ({
  id, title: id, difficulty: "hard", public: false, group: "hard", output: "w.ods", keep: [], startFiles: [],
  instruction: "", prompt: "",
});
const TASKS = [task("a"), task("b")];
const ARMS: Arm[] = arms({ MODELS: "m-one:high,m-two:medium" });
const settings = (runUsd: number, totalUsd: number): Settings =>
  ({ iterations: 10, runUsd, totalUsd, fallbacks: false, measureRollback: false });

/** A run that costs `cost` and passes; `answer: false` is a run the verifier never graded (an environment failure). */
function fake(cost: (task: string, arm: string) => number, answer = (_t: string, _a: string, _d: string) => true) {
  const started: string[] = [];
  let live = 0;
  let most = 0;
  const run = async (t: Task, arm: Arm, dir: string): Promise<Outcome> => {
    started.push(dir);
    live += 1;
    most = Math.max(most, live);
    await new Promise((r) => setTimeout(r, 5));
    const c = cost(t.id, arm.key);
    const graded = answer(t.id, arm.key, dir);
    mkdirSync(dir, { recursive: true });
    const result = graded ? { passed: true, error: false, reason: "ok" } : undefined;
    writeFileSync(join(dir, "run.json"), JSON.stringify({ costUsd: c, result }));
    live -= 1;
    return { cost: c, counted: graded, passed: graded };
  };
  return { run, started, most: () => most };
}

const quiet = <T>(fn: () => Promise<T>) => {
  const log = console.log;
  console.log = () => undefined;
  return fn().finally(() => {
    console.log = log;
  });
};

test("every task runs on every model once a round, in rounds", async () => {
  const out = mkdtempSync(join(tmpdir(), "batch-"));
  const f = fake(() => 1);
  await quiet(() => batch(f.run, TASKS, ARMS, settings(5, 100), out, 3, 2));
  const book = ledger(out);
  assert.equal(book.runs.length, 12);
  assert.equal(book.spent, 12);
  for (const arm of ARMS) for (const t of TASKS) {
    assert.deepEqual(book.runs.filter((r) => r.arm === arm.key && r.task === t.id).map((r) => r.n).sort(), [1, 2, 3]);
  }
  assert.ok(f.most() <= 2);
});

test("a round that would not fit what is left does not start", async () => {
  const out = mkdtempSync(join(tmpdir(), "batch-"));
  const f = fake(() => 1.5);
  // Round 1: 4 runs, 6 USD. Round 2 is guessed at 1.15 x 6 = 6.9 USD, more than the 4 left.
  await quiet(() => batch(f.run, TASKS, ARMS, settings(2, 10), out, 3, 1));
  assert.equal(f.started.length, 4);
  assert.equal(ledger(out).spent, 6);
});

test("the spend never passes the budget, however the runs overlap", async () => {
  const out = mkdtempSync(join(tmpdir(), "batch-"));
  let i = 0;
  const f = fake(() => [0.5, 3, 1.2, 2.9, 0.1][i++ % 5]);
  await quiet(() => batch(f.run, TASKS, ARMS, settings(3, 11), out, 10, 3));
  assert.ok(ledger(out).spent <= 11, `spent ${ledger(out).spent}`);
});

test("a run the verifier never graded is run again and does not count", async () => {
  const out = mkdtempSync(join(tmpdir(), "batch-"));
  let failed = 0;
  const f = fake(() => 1, (t, a) => !(t === "a" && a === "m-one-high" && failed++ < 1));
  await quiet(() => batch(f.run, TASKS, ARMS, settings(5, 100), out, 2, 1));
  const book = ledger(out);
  const pair = book.runs.filter((r) => r.arm === "m-one-high" && r.task === "a");
  assert.deepEqual(pair.map((r) => [r.n, r.counted]), [[1, false], [2, true], [3, true]]);
  assert.equal(book.spent, 9);
});

test("the same command again resumes, and notes.json can take a run out", async () => {
  const out = mkdtempSync(join(tmpdir(), "batch-"));
  await quiet(() => batch(fake(() => 1).run, TASKS, ARMS, settings(5, 100), out, 2, 2));
  writeFileSync(join(out, "notes.json"), JSON.stringify({ "m-two-medium/b/02": { env: "the capsule lost its screen" } }));
  const again = fake(() => 1);
  await quiet(() => batch(again.run, TASKS, ARMS, settings(5, 100), out, 2, 2));
  assert.deepEqual(again.started.map((d) => d.slice(out.length + 1).split("\\").join("/")), ["m-two-medium/b/03"]);
  const book = ledger(out);
  assert.equal(book.runs.find((r) => r.key === "m-two-medium/b/02")?.env, "the capsule lost its screen");
  assert.equal(book.runs.filter((r) => r.counted).length, 8);
});

test("money spent by runs moved aside still counts", async () => {
  const out = mkdtempSync(join(tmpdir(), "batch-"));
  mkdirSync(join(out, "superseded", "m-one-high", "a", "01"), { recursive: true });
  writeFileSync(join(out, "superseded", "m-one-high", "a", "01", "run.json"), JSON.stringify({ costUsd: 4 }));
  const f = fake(() => 1);
  await quiet(() => batch(f.run, TASKS, ARMS, settings(2, 6.5), out, 1, 1));
  // 4 already spent: a run starts only while 4 + this batch's spend + 2 <= 6.5, so one run.
  assert.equal(f.started.length, 1);
  assert.equal(JSON.parse(readFileSync(join(f.started[0], "run.json"), "utf8")).costUsd, 1);
});

test("effort defaults: high on Fable models, medium elsewhere", () => {
  assert.deepEqual(arms({ MODELS: "claude-fable-5-2,claude-opus-5-6,claude-sonnet-5-6:low" }).map((a) => a.key),
    ["claude-fable-5-2-high", "claude-opus-5-6-medium", "claude-sonnet-5-6-low"]);
  assert.deepEqual(arms({ MODEL: "claude-opus-5-6", EFFORT: "xhigh" }).map((a) => a.key), ["claude-opus-5-6-xhigh"]);
  assert.throws(() => arms({ MODELS: "claude-opus-5-6:fast" }));
});

test("prices: list rates, fallback turns at the fallback model's rates, unknown models at the dearest", () => {
  const usage = (o: Record<string, unknown>) => ({
    input_tokens: 1_000_000, output_tokens: 1_000_000, cache_read_input_tokens: 1_000_000,
    cache_creation_input_tokens: 1_000_000, iterations: null, ...o,
  }) as never;
  assert.equal(priced(usage({}), "claude-fable-5-2"), 8 + 40 + 0.2 + 10);
  assert.equal(priced(usage({}), "claude-sonnet-5-6"), 2 + 10 + 0.1 + 2.5);
  assert.equal(priced(usage({}), "some-new-model"), 8 + 40 + 0.2 + 10);
  const hop = { input_tokens: 1_000_000, output_tokens: 0, cache_read_input_tokens: 0, cache_creation_input_tokens: 0 };
  const fellBack = usage({
    iterations: [
      { type: "message", model: "claude-opus-5-6", ...hop },
      { type: "fallback_message", model: "claude-sonnet-5-6", ...hop },
    ],
  });
  assert.equal(priced(fellBack, "claude-opus-5-6"), 4 + 2);
});

test("the table counts passes per task and model and gives each failed run one line", async () => {
  const out = mkdtempSync(join(tmpdir(), "batch-"));
  const f = fake(() => 1, () => true);
  await quiet(() => batch(f.run, TASKS, ARMS, settings(5, 100), out, 2, 1));
  // Make one run fail with a reason, and mark another as the environment's fault.
  const failedRun = join(out, "m-two-medium", "a", "01", "run.json");
  writeFileSync(failedRun, JSON.stringify({ costUsd: 1, iterations: 40, agentMs: 600000, stopped: "claude finished",
    result: { passed: false, error: false, reason: "F2 is 90.99, expected 96.99" } }));
  writeFileSync(join(out, "notes.json"), JSON.stringify({ "m-one-high/b/02": { env: "drag did not reach the dialog" } }));
  const text = table(out);
  assert.match(text, /\| a \| 2 of 2 \| 1 of 2 \|/);
  assert.match(text, /\| b \| 1 of 1 \| 2 of 2 \|/);
  assert.match(text, /\*\*3 of 3\*\* \| \*\*3 of 4\*\*/);
  assert.match(text, /- m-two medium, a #1: F2 is 90\.99, expected 96\.99 \(1\.00 USD, 10 min, 40 turns/);
  assert.match(text, /- m-one high, b #2: drag did not reach the dialog/);
});
