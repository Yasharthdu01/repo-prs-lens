"use client";

import { useParams } from "next/navigation";
import ReactMarkdown from "react-markdown";
import { ButtonLink, Card, Chip, ErrorBox, Mono, Severity, Spinner, money, seconds } from "@/components/ui";
import { graphHref, type PullDetail } from "@/lib/api";
import { usePolling } from "@/lib/hooks";

export default function PullDetailPage() {
  const { id, number } = useParams<{ id: string; number: string }>();
  const { data: pr, error } = usePolling<PullDetail>(
    `/api/repos/${id}/pulls/${number}`,
    1500,
    (p) => p.status === "queued" || p.status === "reviewing",
  );

  if (error && !pr) return <ErrorBox message={error} />;
  if (!pr) return <Spinner label="Loading" />;
  const review = pr.review;
  const pending = pr.status === "queued" || pr.status === "reviewing";

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex flex-col gap-1">
          <span className="text-[13px] text-zinc-600">
            PR #{pr.number}
            {pr.base_ref ? ` → ${pr.base_ref}` : ""}
            {pr.head_sha ? ` · ${pr.head_sha.slice(0, 7)}` : ""}
            {pr.author ? ` · ${pr.author}` : ""}
          </span>
          <h1 className="text-2xl font-semibold tracking-tight">{pr.title || `PR #${pr.number}`}</h1>
        </div>
        {review && (
          <div className="flex flex-wrap gap-2">
            <ButtonLink href={graphHref(id, { pr: pr.number })}>View impact on graph</ButtonLink>
            <ButtonLink variant="secondary" href={`/repos/${id}/ask?pr=${pr.number}`}>
              Ask about this PR
            </ButtonLink>
          </div>
        )}
      </div>

      {pending && <Spinner label={pr.status === "queued" ? "Waiting for a worker" : "The agent is reviewing this PR"} />}
      {pr.status === "failed" && <ErrorBox message={pr.error ?? "The review failed."} />}

      {review && (
        <div className="flex flex-wrap items-start gap-5">
          <div className="flex min-w-0 flex-[999_1_560px] flex-col gap-5">
            <Card className="flex flex-col gap-3 p-5">
              <h2 className="text-[15px] font-semibold">Review comments ({review.findings.length})</h2>
              {review.findings.length === 0 && <p className="text-sm text-zinc-600">No problems found in the reviewed changes.</p>}
              {review.findings.map((f, i) => (
                <div key={i} className="flex flex-col gap-1.5 rounded-xl border border-zinc-200 px-4 py-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <Severity level={f.severity} />
                    <Chip>{f.category}</Chip>
                    <Mono className="text-zinc-600">
                      {f.path}
                      {f.line ? `:${f.line}` : ""}
                    </Mono>
                    <span className="ml-auto text-xs text-zinc-500">confidence {f.confidence.toFixed(2)}</span>
                  </div>
                  <p className="text-sm">{f.message}</p>
                </div>
              ))}
              {review.dropped_findings > 0 && (
                <p className="text-xs text-zinc-500">
                  {review.dropped_findings} lower-confidence, duplicate or off-diff findings were filtered out.
                </p>
              )}
            </Card>

            <Card className="flex flex-col gap-2 p-5">
              <h2 className="text-[15px] font-semibold">Files changed</h2>
              <div className="flex flex-col rounded-xl border border-zinc-200">
                {review.changed_files.map((c) => (
                  <details key={c.path} className="border-b border-zinc-100 last:border-0">
                    <summary className="flex cursor-pointer flex-wrap justify-between gap-3 px-3.5 py-2.5 font-mono text-[13px]">
                      <span>
                        {c.path}
                        {!c.reviewed && <span className="ml-2 font-sans text-xs text-zinc-500">(not reviewed)</span>}
                      </span>
                      <span>
                        <span className="text-green-800">+{c.additions}</span> <span className="text-red-700">−{c.deletions}</span>
                      </span>
                    </summary>
                    <pre className="max-h-80 overflow-auto bg-zinc-900 p-3 font-mono text-[12px] text-zinc-100">{c.patch}</pre>
                  </details>
                ))}
              </div>
            </Card>

            <Card className="p-5">
              <h2 className="mb-2 text-[15px] font-semibold">Summary posted on GitHub</h2>
              <div className="prose-answer text-sm text-zinc-800">
                <ReactMarkdown>{review.summary}</ReactMarkdown>
              </div>
            </Card>
          </div>

          <div className="flex min-w-0 flex-[1_1_300px] flex-col gap-5">
            <div className="flex flex-col gap-2 rounded-2xl border border-orange-200 bg-orange-50 p-5">
              <h2 className="text-[15px] font-semibold text-orange-950">Impact analysis</h2>
              {review.impacted.length === 0 ? (
                <p className="text-sm text-orange-950">No other indexed files import the changed files.</p>
              ) : (
                <ul className="flex flex-col gap-1.5 text-sm text-orange-950">
                  {review.impacted.map((i) => (
                    <li key={i.path}>
                      <Mono className="break-all">{i.path}</Mono>
                      <span className="text-[12px]">
                        {" "}
                        imports <Mono>{i.via.split("/").pop()}</Mono>
                        {i.hops > 1 ? " (indirect)" : ""}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
            <Card className="grid grid-cols-2 gap-3 p-5 text-sm">
              <div>
                <div className="text-zinc-600">Cost</div>
                <div className="font-semibold">{money(review.cost_usd)}</div>
              </div>
              <div>
                <div className="text-zinc-600">Review time</div>
                <div className="font-semibold">{seconds(review.latency_ms)}</div>
              </div>
              <div>
                <div className="text-zinc-600">Agent tool calls</div>
                <div className="font-semibold">{review.tool_calls}</div>
              </div>
              <div>
                <div className="text-zinc-600">Posted to GitHub</div>
                <div className="font-semibold">{review.posted ? "Yes" : "No"}</div>
              </div>
            </Card>
            <Card className="p-5">
              <details>
                <summary className="cursor-pointer text-[15px] font-semibold">Agent trace</summary>
                <ol className="mt-3 flex flex-col gap-2">
                  {review.trace.map((t, i) => (
                    <li key={i} className="rounded-lg bg-zinc-50 px-3 py-2 font-mono text-[12px]">
                      <span className="font-semibold">{String(t.node)}</span>{" "}
                      {JSON.stringify(Object.fromEntries(Object.entries(t).filter(([k]) => k !== "node")))}
                    </li>
                  ))}
                </ol>
              </details>
            </Card>
          </div>
        </div>
      )}
    </div>
  );
}
