"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { Button, Card, Chip, ErrorBox, Spinner } from "@/components/ui";
import { api, type Pull } from "@/lib/api";
import { usePolling } from "@/lib/hooks";

function prStatus(pr: Pull) {
  if (pr.status === "reviewed" && pr.review) {
    const c = pr.review.counts;
    return { tone: "green" as const, text: `Reviewed · ${pr.review.findings_total} findings (${c.high} high) · ${pr.review.impacted_total} impacted files` };
  }
  if (pr.status === "failed") return { tone: "red" as const, text: "Review failed" };
  return { tone: "amber" as const, text: pr.status === "reviewing" ? "Reviewing…" : "In queue" };
}

export default function PullsPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const pulls = usePolling<Pull[]>(`/api/repos/${id}/pulls`, 2000, (list) => list.some((p) => p.status === "queued" || p.status === "reviewing"));
  const [number, setNumber] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function request(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api(`/api/repos/${id}/pulls`, { method: "POST", body: JSON.stringify({ number: Number(number) }) });
      router.push(`/repos/${id}/pulls/${number}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex flex-col gap-1">
          <h1 className="text-3xl font-semibold tracking-tight">Pull requests</h1>
          <p className="text-sm text-zinc-600">
            With the GitHub App installed, every opened or updated PR is reviewed automatically. You can also review any
            PR by number.
          </p>
        </div>
        <form onSubmit={request} className="flex flex-wrap items-end gap-2">
          <div className="flex flex-col gap-1">
            <label htmlFor="pr-number" className="text-[13px] font-medium">
              PR number
            </label>
            <input
              id="pr-number"
              inputMode="numeric"
              pattern="[0-9]+"
              required
              value={number}
              onChange={(e) => setNumber(e.target.value)}
              placeholder="42"
              className="min-h-11 w-28 rounded-xl border border-zinc-300 bg-white px-3 text-sm"
            />
          </div>
          <Button type="submit" disabled={busy || !number}>
            Review PR
          </Button>
        </form>
      </div>
      {error && <ErrorBox message={error} />}
      {!pulls.data && <Spinner label="Loading" />}
      {pulls.data && pulls.data.length === 0 && (
        <Card className="p-6 text-sm text-zinc-600">No pull requests reviewed yet.</Card>
      )}
      <ul className="flex flex-col gap-2.5">
        {pulls.data?.map((pr) => {
          const s = prStatus(pr);
          return (
            <li key={pr.number}>
              <Link
                href={`/repos/${id}/pulls/${pr.number}`}
                className="flex flex-col gap-1 rounded-xl border border-zinc-200 bg-white px-4 py-3.5 hover:border-zinc-300"
              >
                <span className="text-[13px] text-zinc-600">
                  #{pr.number}
                  {pr.author ? ` · opened by ${pr.author}` : ""}
                  {pr.head_sha ? ` · ${pr.head_sha.slice(0, 7)}` : ""}
                </span>
                <span className="font-semibold">{pr.title || `PR #${pr.number}`}</span>
                <span>
                  <Chip tone={s.tone}>{s.text}</Chip>
                </span>
              </Link>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
