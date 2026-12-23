// The pass-rate table of a batch folder: `npx tsx table.ts <out>` prints it and writes <out>/table.md.
//
// A run counts when the verifier graded it and <out>/notes.json does not mark it as caused by the environment
// ({"<model>-<effort>/<task>/<NN>": {"env": "why"}}). It passes when the verifier passed it and no turn was finished
// by a fallback model. A failed run gets one line: the note's "why" when there is one, else the verifier's reason.
import { readFileSync, writeFileSync } from "node:fs";
import { basename, dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { ledger, type RunEntry } from "./run.js";

const HERE = dirname(fileURLToPath(import.meta.url));

export function passed(r: RunEntry): boolean {
  return r.counted && !!r.record.result?.passed && !r.record.fallbackTurns;
}

function why(r: RunEntry): string {
  if (r.why) return r.why;
  const rec = r.record;
  const parts: string[] = [];
  if (rec.fallbackTurns) parts.push(`${rec.fallbackTurns} turn(s) finished by ${(rec.servedBy ?? []).join(", ")}`);
  if (rec.stopped && rec.stopped !== "claude finished") parts.push(`stopped: ${rec.stopped}`);
  parts.push(rec.result?.passed ? "the verifier passed the saved files" : String(rec.result?.reason ?? "no verifier answer"));
  return parts.join("; ");
}

const usd = (x: number) => x.toFixed(2);
const minutes = (r: RunEntry) => Number(r.record.agentMs ?? 0) / 60000;
const mean = (xs: number[]) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : 0);

/** The part of these runs' cost that went to reading the cached conversation back, as a percentage. */
function share(rs: RunEntry[]): string {
  let reads = 0;
  let all = 0;
  for (const r of rs) {
    const parts = (r.record.costParts ?? {}) as Record<string, number>;
    reads += parts.cacheRead ?? 0;
    all += Object.values(parts).reduce((a, b) => a + b, 0);
  }
  return all ? `${Math.round((100 * reads) / all)}%` : "";
}

export function table(out: string): string {
  const { runs, spent } = ledger(out);
  const titles: Record<string, string> = Object.fromEntries(
    (JSON.parse(readFileSync(join(HERE, "tasks.json"), "utf8")) as { id: string; title: string }[]).map((t) => [t.id, t.title]),
  );
  const arms = [...new Set(runs.map((r) => r.arm))].sort();
  const tasks = [...new Set(runs.map((r) => r.task))].sort();
  const label = (arm: string) => arm.replace(/-(low|medium|high|xhigh|max)$/, " $1");
  const counted = runs.filter((r) => r.counted);
  const of = (rs: RunEntry[]) => (rs.length ? `${rs.filter(passed).length} of ${rs.length}` : "none");

  const lines: string[] = [];
  lines.push(`# Pass rates: ${basename(out)}`, "");
  lines.push(`${counted.length} counted runs on ${tasks.length} tasks and ${arms.length} models; ${usd(spent)} USD in model ` +
    `tokens for every run in the folder, the ones not counted included.`, "");
  lines.push(`| Task | ${arms.map(label).join(" | ")} |`, `|---|${arms.map(() => "---|").join("")}`);
  for (const t of tasks) {
    lines.push(`| ${titles[t] ?? t} | ${arms.map((a) => of(counted.filter((r) => r.arm === a && r.task === t))).join(" | ")} |`);
  }
  lines.push(`| **All** | ${arms.map((a) => `**${of(counted.filter((r) => r.arm === a))}**`).join(" | ")} |`, "");

  lines.push("| Model | Counted runs | Passed | Mean cost (USD) | Mean minutes | Mean turns | Cache reads, share of cost | " +
    "Cost of its runs (USD) |", "|---|---|---|---|---|---|---|---|");
  for (const a of arms) {
    const rs = counted.filter((r) => r.arm === a);
    const all = runs.filter((r) => r.arm === a);
    lines.push(`| ${label(a)} | ${rs.length} | ${rs.filter(passed).length} | ` +
      `${usd(mean(rs.map((r) => Number(r.record.costUsd ?? 0))))} | ${mean(rs.map(minutes)).toFixed(1)} | ` +
      `${mean(rs.map((r) => Number(r.record.iterations ?? 0))).toFixed(0)} | ${share(rs)} | ` +
      `${usd(all.reduce((s, r) => s + Number(r.record.costUsd ?? 0), 0))} |`);
  }

  const failed = counted.filter((r) => !passed(r));
  lines.push("", `## Failed runs (${failed.length})`, "");
  for (const r of failed) {
    lines.push(`- ${label(r.arm)}, ${r.task} #${r.n}: ${why(r)} (${usd(Number(r.record.costUsd ?? 0))} USD, ` +
      `${minutes(r).toFixed(0)} min, ${r.record.iterations ?? 0} turns; \`${r.key}/recording.mp4\`)`);
  }
  if (!failed.length) lines.push("None.");

  const left = runs.filter((r) => !r.counted);
  if (left.length) {
    lines.push("", `## Not counted (${left.length}): the environment failed, and the run was done again`, "");
    for (const r of left) {
      lines.push(`- ${label(r.arm)}, ${r.task} #${r.n}: ${r.env ?? r.record.error ?? r.record.result?.reason ?? "no verifier answer"} ` +
        `(${usd(Number(r.record.costUsd ?? 0))} USD)`);
    }
  }

  lines.push("", "## Every run", "", "| Run | Result | Cost (USD) | Minutes | Turns | Largest context (tokens) | Ended |",
    "|---|---|---|---|---|---|---|");
  for (const r of runs) {
    const result = !r.counted ? "not counted" : passed(r) ? "passed" : "failed";
    lines.push(`| ${r.key} | ${result} | ${usd(Number(r.record.costUsd ?? 0))} | ${minutes(r).toFixed(1)} | ` +
      `${r.record.iterations ?? 0} | ${r.record.maxContext ?? ""} | ${r.record.stopped ?? ""} |`);
  }
  return lines.join("\n") + "\n";
}

if (basename(process.argv[1] ?? "") === "table.ts") {
  const dir = process.argv[2];
  if (!dir) {
    console.error("usage: npx tsx table.ts <batch folder>");
    process.exit(2);
  }
  const out = resolve(dir);
  const text = table(out);
  writeFileSync(join(out, "table.md"), text);
  process.stdout.write(text);
}
