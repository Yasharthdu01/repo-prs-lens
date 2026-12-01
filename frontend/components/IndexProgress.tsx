import type { Repo } from "@/lib/api";
import { Card } from "./ui";

const STEPS = [
  { key: "download", label: "Download repo", tag: "git", ai: false },
  { key: "parse", label: "Parse imports", tag: "Tree-sitter, no AI", ai: false },
  { key: "graph", label: "Build dependency graph", tag: "No AI", ai: false },
  { key: "summarize_files", label: "Summarise files", tag: "LLM", ai: true },
  { key: "summarize_folders", label: "Summarise folders", tag: "LLM", ai: true },
  { key: "summarize_repo", label: "Write repo overview", tag: "LLM", ai: true },
  { key: "save", label: "Save to database", tag: "PostgreSQL", ai: false },
];

export function IndexProgress({ repo }: { repo: Repo }) {
  const stage = repo.progress?.stage ?? "queued";
  const current = stage === "done" ? STEPS.length : Math.max(0, STEPS.findIndex((s) => s.key === stage));
  const within = repo.progress?.total ? (repo.progress.done ?? 0) / repo.progress.total : 0;
  const pct = stage === "queued" ? 0 : Math.min(100, Math.round(((current + within) / STEPS.length) * 100));

  return (
    <div className="mx-auto flex max-w-3xl flex-col gap-5">
      <div className="flex flex-col gap-1.5">
        <h1 className="text-3xl font-semibold tracking-tight">
          {stage === "queued" ? "Waiting for a worker" : "Indexing your repo"}
        </h1>
        <p className="text-zinc-600">
          This runs once per commit. The graph and summaries are saved, so the overview, graph and answers load instantly
          afterwards.
        </p>
      </div>
      <div className="flex flex-col gap-1.5">
        <div className="flex justify-between text-sm text-zinc-700">
          <span>{repo.progress?.message || "Starting"}</span>
          <span>{pct}%</span>
        </div>
        <div
          role="progressbar"
          aria-label="Indexing progress"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={pct}
          className="h-2.5 overflow-hidden rounded-full bg-zinc-200"
        >
          <div className="h-full rounded-full bg-accent transition-[width] duration-500" style={{ width: `${pct}%` }} />
        </div>
      </div>
      <Card>
        <ol>
          {STEPS.map((step, i) => {
            const state = i < current ? "done" : i === current && stage !== "queued" ? "running" : "waiting";
            return (
              <li key={step.key} className="flex items-center gap-3.5 border-b border-zinc-100 px-5 py-3.5 last:border-0">
                {state === "done" ? (
                  <span className="flex h-6 w-6 flex-none items-center justify-center rounded-full bg-green-800" aria-hidden="true">
                    <svg width="14" height="14" viewBox="0 0 14 14">
                      <path d="M3 7.5L6 10.5L11 4" fill="none" stroke="#fff" strokeWidth="2" />
                    </svg>
                  </span>
                ) : state === "running" ? (
                  <span className="h-6 w-6 flex-none animate-pulse rounded-full border-[3px] border-accent bg-indigo-50" aria-hidden="true" />
                ) : (
                  <span className="h-6 w-6 flex-none rounded-full border-2 border-zinc-300" aria-hidden="true" />
                )}
                <span className="flex flex-1 flex-wrap items-center gap-2">
                  <span className={state === "waiting" ? "text-zinc-500" : state === "running" ? "font-semibold" : ""}>
                    {step.label}
                  </span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[11.5px] font-semibold ${
                      step.ai ? "bg-indigo-50 text-indigo-800" : "bg-zinc-100 text-zinc-700"
                    }`}
                  >
                    {step.tag}
                  </span>
                </span>
                <span className="text-[13px] text-zinc-600">
                  {state === "running" && repo.progress?.total
                    ? `${repo.progress.done} / ${repo.progress.total}`
                    : state === "done"
                      ? "Done"
                      : state === "running"
                        ? "Running"
                        : "Waiting"}
                </span>
              </li>
            );
          })}
        </ol>
      </Card>
    </div>
  );
}
