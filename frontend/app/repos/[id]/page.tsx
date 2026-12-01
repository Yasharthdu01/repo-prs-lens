"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { IndexProgress } from "@/components/IndexProgress";
import { Button, ButtonLink, Card, Chip, ErrorBox, Mono, Spinner, Stat } from "@/components/ui";
import { api, graphHref, type RepoDetail } from "@/lib/api";
import { usePolling } from "@/lib/hooks";

export default function OverviewPage() {
  const { id } = useParams<{ id: string }>();
  const { data: repo, error, restart } = usePolling<RepoDetail>(
    `/api/repos/${id}`,
    1500,
    (r) => r.status === "queued" || r.status === "indexing",
  );
  const [busy, setBusy] = useState(false);

  async function reindex() {
    setBusy(true);
    try {
      await api<RepoDetail>(`/api/repos/${id}/reindex`, { method: "POST" });
      restart();
    } finally {
      setBusy(false);
    }
  }

  if (error && !repo) return <ErrorBox message={error} />;
  if (!repo) return <Spinner label="Loading" />;

  const hasIndex = Boolean(repo.last_indexed_sha) && repo.status !== "indexing" && repo.status !== "queued";
  if (!hasIndex && repo.status !== "failed") return <IndexProgress repo={repo} />;
  if (!hasIndex && repo.status === "failed") {
    return (
      <div className="mx-auto flex max-w-2xl flex-col gap-4">
        <h1 className="text-2xl font-semibold">Indexing failed</h1>
        <ErrorBox message={repo.error ?? "Unknown error"} />
        <div>
          <Button onClick={reindex} disabled={busy}>
            Try again
          </Button>
        </div>
      </div>
    );
  }

  const o = repo.overview;
  const stats = repo.stats;
  return (
    <div className="flex flex-col gap-6">
      {repo.error && <ErrorBox message={`Last re-index failed, showing the previous index: ${repo.error}`} />}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex max-w-3xl flex-col gap-1.5">
          <span className="text-[13px] font-medium text-zinc-600">Repo overview</span>
          <h1 className="text-3xl font-semibold leading-tight tracking-tight">{o?.purpose ?? "Overview not available"}</h1>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="secondary" onClick={reindex} disabled={busy}>
            Re-index
          </Button>
          <ButtonLink href={graphHref(id, {})}>Open dependency graph</ButtonLink>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Files parsed" value={stats.files ?? 0} />
        <Stat label="Import edges" value={stats.edges ?? 0} />
        <Stat label="Unresolved imports" value={stats.unresolved ?? 0} />
        <Stat label="Lines of code" value={(stats.loc ?? 0).toLocaleString()} />
      </div>

      <div className="flex flex-wrap items-start gap-5">
        <Card className="flex min-w-0 flex-[999_1_560px] flex-col gap-6 p-6">
          {o?.architecture && (
            <section className="flex flex-col gap-2">
              <h2 className="text-[17px] font-semibold">Architecture</h2>
              <p className="text-zinc-700">{o.architecture}</p>
            </section>
          )}
          {o && o.stack.length > 0 && (
            <section className="flex flex-col gap-2">
              <h2 className="text-[17px] font-semibold">Tech stack</h2>
              <div className="flex flex-wrap gap-2">
                {o.stack.map((s) => (
                  <Chip key={s}>{s}</Chip>
                ))}
              </div>
            </section>
          )}
          {o && o.entry_points.length > 0 && (
            <section className="flex flex-col gap-2">
              <h2 className="text-[17px] font-semibold">Entry points</h2>
              <ul className="flex flex-col gap-1.5">
                {o.entry_points.map((e) => (
                  <li key={e.path} className="text-sm">
                    <Link className="font-mono text-[13px] font-semibold text-accent hover:underline" href={graphHref(id, { select: e.path })}>
                      {e.path}
                    </Link>{" "}
                    <span className="text-zinc-600">{e.why}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {repo.folders && repo.folders.length > 0 && (
            <section className="flex flex-col gap-2">
              <h2 className="text-[17px] font-semibold">Modules</h2>
              <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
                {repo.folders.slice(0, 12).map((f) => (
                  <Link
                    key={f.path}
                    href={graphHref(id, { focus: f.path || "." })}
                    className="rounded-xl border border-zinc-200 p-3 hover:border-zinc-300"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <Mono className="font-semibold">{f.path || "(root)"}</Mono>
                      <span className="text-xs text-zinc-500">{f.files} files</span>
                    </div>
                    <p className="mt-1 text-sm text-zinc-600">{f.summary}</p>
                  </Link>
                ))}
              </div>
            </section>
          )}
          {o && o.how_to_run.length > 0 && (
            <section className="flex flex-col gap-2">
              <h2 className="text-[17px] font-semibold">How to run</h2>
              <pre className="overflow-x-auto rounded-xl bg-zinc-900 px-4 py-3.5 font-mono text-[13px] text-zinc-100">
                {o.how_to_run.join("\n")}
              </pre>
            </section>
          )}
          {stats.externals && Object.keys(stats.externals).length > 0 && (
            <section className="flex flex-col gap-2">
              <h2 className="text-[17px] font-semibold">Most used packages</h2>
              <div className="flex flex-wrap gap-2">
                {Object.entries(stats.externals)
                  .slice(0, 15)
                  .map(([name, count]) => (
                    <Chip key={name}>
                      {name} · {count}
                    </Chip>
                  ))}
              </div>
            </section>
          )}
        </Card>

        <Card className="flex min-w-0 flex-[1_1_300px] flex-col gap-3.5 p-6">
          <div>
            <h2 className="text-[17px] font-semibold">Onboarding guide</h2>
            <p className="text-sm text-zinc-600">Read these first. Ranked by how many files import them.</p>
          </div>
          {repo.onboarding?.map((f, i) => (
            <Link
              key={f.path}
              href={graphHref(id, { select: f.path })}
              className="flex items-start gap-3 rounded-xl border border-zinc-200 p-3 hover:border-zinc-300"
            >
              <span className="flex h-6 w-6 flex-none items-center justify-center rounded-full bg-zinc-100 text-[13px] font-semibold">
                {i + 1}
              </span>
              <span className="flex min-w-0 flex-col gap-0.5">
                <Mono className="font-semibold">{f.path.split("/").pop()}</Mono>
                <span className="break-all font-mono text-[12px] text-zinc-500">{f.path.split("/").slice(0, -1).join("/") || "(root)"}</span>
                <span className="text-[13px] text-zinc-600">Imported by {f.importers} files</span>
                {f.summary && <span className="line-clamp-2 text-[13px] text-zinc-700">{f.summary}</span>}
              </span>
            </Link>
          ))}
          {stats.unresolved ? (
            <details className="text-[13px] text-zinc-600">
              <summary className="cursor-pointer">{stats.unresolved} imports could not be resolved</summary>
              <ul className="mt-2 flex flex-col gap-1 font-mono">
                {stats.unresolved_examples?.map((u) => (
                  <li key={u}>{u}</li>
                ))}
              </ul>
            </details>
          ) : null}
        </Card>
      </div>
    </div>
  );
}
