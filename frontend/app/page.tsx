"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button, Card, Chip, ErrorBox } from "@/components/ui";
import { api, type Repo } from "@/lib/api";
import { usePolling } from "@/lib/hooks";

const STATUS_TONE = { ready: "green", indexing: "indigo", queued: "amber", failed: "red" } as const;

export default function ConnectPage() {
  const router = useRouter();
  const [url, setUrl] = useState("");
  const [branch, setBranch] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const repos = usePolling<Repo[]>("/api/repos", 3000, (list) => list.some((r) => r.status === "indexing" || r.status === "queued"));

  async function connect(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const repo = await api<Repo>("/api/repos", {
        method: "POST",
        body: JSON.stringify({ url, branch: branch.trim() || null }),
      });
      router.push(`/repos/${repo.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto flex max-w-2xl flex-col gap-8 pt-6">
      <div className="flex flex-col gap-2">
        <h1 className="text-4xl font-semibold leading-tight tracking-tight">Understand any GitHub repo in minutes</h1>
        <p className="text-zinc-600">
          Paste a repo link. RepoLens maps how its files connect, explains every part, answers your questions with file
          citations, and reviews pull requests with impact analysis.
        </p>
      </div>

      <Card className="p-6">
        <form onSubmit={connect} className="flex flex-col gap-3">
          <label htmlFor="repo-url" className="text-sm font-semibold">
            GitHub repository URL
          </label>
          <input
            id="repo-url"
            required
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://github.com/owner/name"
            className="min-h-12 rounded-xl border border-zinc-300 bg-white px-3.5 font-mono text-sm"
          />
          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor="branch" className="text-sm text-zinc-600">
              Branch (optional)
            </label>
            <input
              id="branch"
              value={branch}
              onChange={(e) => setBranch(e.target.value)}
              placeholder="default branch"
              className="min-h-11 w-48 rounded-xl border border-zinc-300 bg-white px-3 text-sm"
            />
          </div>
          {error && <ErrorBox message={error} />}
          <Button type="submit" disabled={busy || !url.trim()} className="min-h-12">
            {busy ? "Connecting…" : "Connect and index"}
          </Button>
          <p className="text-[13px] text-zinc-600">
            Public repos work right away. For private repos and automatic PR reviews, install the RepoLens GitHub App on
            the repository.
          </p>
        </form>
      </Card>

      {repos.data && repos.data.length > 0 && (
        <section className="flex flex-col gap-3">
          <h2 className="text-lg font-semibold">Your repos</h2>
          <ul className="flex flex-col gap-2">
            {repos.data.map((repo) => (
              <li key={repo.id}>
                <Link
                  href={`/repos/${repo.id}`}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-zinc-200 bg-white px-4 py-3 hover:border-zinc-300"
                >
                  <span className="font-mono text-sm font-semibold">{repo.full_name}</span>
                  <span className="flex items-center gap-3 text-sm text-zinc-600">
                    {repo.stats?.files ? `${repo.stats.files} files` : ""}
                    <Chip tone={STATUS_TONE[repo.status]}>{repo.status}</Chip>
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
