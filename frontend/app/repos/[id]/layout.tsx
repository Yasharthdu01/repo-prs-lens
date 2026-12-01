"use client";

import Link from "next/link";
import { useParams, usePathname } from "next/navigation";
import { Chip } from "@/components/ui";
import type { Repo } from "@/lib/api";
import { usePolling } from "@/lib/hooks";

export default function RepoLayout({ children }: { children: React.ReactNode }) {
  const { id } = useParams<{ id: string }>();
  const pathname = usePathname();
  const repo = usePolling<Repo>(`/api/repos/${id}`, 4000, (r) => r.status === "queued" || r.status === "indexing");
  const base = `/repos/${id}`;
  const tabs = [
    { href: base, label: "Overview" },
    { href: `${base}/graph`, label: "Graph" },
    { href: `${base}/pulls`, label: "Pull requests" },
    { href: `${base}/ask`, label: "Ask" },
  ];
  const active = (href: string) => (href === base ? pathname === base : pathname.startsWith(href));

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center gap-3">
        <span className="flex items-center gap-2 rounded-lg border border-zinc-200 bg-white px-3 py-1.5 font-mono text-[13px] text-zinc-700">
          {repo.data?.full_name ?? "…"}
          {repo.data?.branch && (
            <>
              <span className="text-zinc-400">·</span>
              {repo.data.branch}
            </>
          )}
          {repo.data?.last_indexed_sha && (
            <>
              <span className="text-zinc-400">·</span>
              {repo.data.last_indexed_sha.slice(0, 7)}
            </>
          )}
        </span>
        {repo.data && repo.data.status !== "ready" && <Chip tone={repo.data.status === "failed" ? "red" : "indigo"}>{repo.data.status}</Chip>}
        <nav aria-label="Repo sections" className="ml-auto flex flex-wrap gap-1">
          {tabs.map((tab) => (
            <Link
              key={tab.href}
              href={tab.href}
              aria-current={active(tab.href) ? "page" : undefined}
              className={`flex min-h-10 items-center rounded-lg px-3.5 text-sm transition-colors ${
                active(tab.href) ? "bg-zinc-900 font-semibold text-white" : "font-medium text-zinc-700 hover:bg-zinc-100"
              }`}
            >
              {tab.label}
            </Link>
          ))}
        </nav>
      </div>
      {children}
    </div>
  );
}
