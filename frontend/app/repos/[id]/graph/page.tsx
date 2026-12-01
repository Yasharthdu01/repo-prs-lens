"use client";

import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";
import { FilePanel } from "@/components/FilePanel";
import { GraphView, type Mark } from "@/components/GraphView";
import { Card, ErrorBox, Mono, Spinner } from "@/components/ui";
import { api, graphHref, type GraphData, type GraphNode, type PullDetail } from "@/lib/api";

function GraphPageInner() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const params = useSearchParams();
  const level = params.get("level") ?? "auto";
  const focusRaw = params.get("focus");
  const focus = focusRaw === "." ? "" : focusRaw;
  const pr = params.get("pr");
  const highlight = params.get("highlight");
  const question = params.get("q");
  const select = params.get("select");

  const [graph, setGraph] = useState<GraphData | null>(null);
  const [marks, setMarks] = useState<Record<string, Mark>>({});
  const [selected, setSelected] = useState<GraphNode | { id: string; kind: "file" } | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    setGraph(null);
    setError(null);
    (async () => {
      const newMarks: Record<string, Mark> = {};
      let query = `level=${level}`;
      if (pr) {
        const detail = await api<PullDetail>(`/api/repos/${id}/pulls/${pr}`);
        const changed = detail.review?.changed_files.map((c) => c.path) ?? [];
        const impacted = detail.review?.impacted.map((i) => i.path) ?? [];
        changed.forEach((p) => (newMarks[p] = "changed"));
        impacted.forEach((p) => (newMarks[p] = "impacted"));
        query = `paths=${encodeURIComponent([...changed, ...impacted].join(","))}`;
      } else if (highlight) {
        highlight.split(",").forEach((p) => (newMarks[p] = "cited"));
        query = `paths=${encodeURIComponent(highlight)}`;
      } else if (focus !== null) {
        query = `focus=${encodeURIComponent(focus)}`;
      }
      let data = await api<GraphData>(`/api/repos/${id}/graph?${query}`);
      if (select && !data.nodes.some((n) => n.id === select)) {
        data = await api<GraphData>(`/api/repos/${id}/graph?paths=${encodeURIComponent(select)}`);
      }
      if (!live) return;
      setGraph(data);
      setMarks(newMarks);
      if (select) setSelected({ id: select, kind: "file" });
    })().catch((e) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [id, level, focus, pr, highlight, select]);

  const mode = pr ? "pr" : highlight ? "qa" : focus !== null ? "focus" : "all";
  const fileCount = useMemo(() => graph?.nodes.filter((n) => n.kind === "file").length ?? 0, [graph]);

  function onSelect(node: GraphNode) {
    if (node.kind === "folder") router.push(graphHref(id, { focus: node.id || "." }));
    else setSelected(node);
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-col gap-1">
          <h1 className="text-3xl font-semibold tracking-tight">Dependency graph</h1>
          <p className="text-sm text-zinc-600">
            Built by parsing imports, not by AI. Arrows point from a file to the files it imports. Click a file for its
            summary{graph?.level === "folder" ? ", or a folder to open it" : ""}.
          </p>
        </div>
        <div role="group" aria-label="Graph view" className="flex flex-wrap gap-1 rounded-xl bg-zinc-100 p-1">
          {[
            { label: "Folders", href: graphHref(id, { level: "folder" }), on: mode === "all" && graph?.level === "folder" },
            { label: "All files", href: graphHref(id, { level: "file" }), on: mode === "all" && graph?.level === "file" },
          ].map((t) => (
            <Link
              key={t.label}
              href={t.href}
              className={`flex min-h-9 items-center rounded-lg px-3 text-[13px] ${t.on ? "bg-white font-semibold shadow-sm" : "font-medium"}`}
            >
              {t.label}
            </Link>
          ))}
        </div>
      </div>

      {mode !== "all" && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-zinc-200 bg-white px-4 py-2.5 text-[13px] text-zinc-700">
          {mode === "pr" && (
            <>
              <span className="font-semibold">PR #{pr} impact</span>
              <Legend color="#FEE2E2" border="2px solid #B91C1C" label="Changed in this PR" />
              <Legend color="#FFEDD5" border="2px dashed #C2410C" label="Depends on changed code" />
            </>
          )}
          {mode === "qa" && (
            <>
              <Legend color="#E0E7FF" border="2px solid #4338CA" label={question ? `Cited in the answer to: ${question}` : "Cited in the answer"} />
            </>
          )}
          {mode === "focus" && (
            <span>
              Folder <Mono className="font-semibold">{focus || "(root)"}</Mono> and its direct neighbours (dashed)
            </span>
          )}
          <Link href={graphHref(id, {})} className="ml-auto font-medium text-accent hover:underline">
            Clear
          </Link>
        </div>
      )}

      {error && <ErrorBox message={error} />}
      <div className="flex flex-wrap items-start gap-5">
        <Card className="min-w-0 flex-[999_1_640px] overflow-hidden">
          {graph ? (
            graph.nodes.length ? (
              <GraphView data={graph} marks={marks} selected={selected?.id ?? null} onSelect={onSelect} />
            ) : (
              <p className="p-6 text-sm text-zinc-600">Nothing to show for this view.</p>
            )
          ) : (
            <div className="p-6">{!error && <Spinner label="Laying out the graph" />}</div>
          )}
          {graph && (
            <div className="border-t border-zinc-100 px-4 py-2 text-xs text-zinc-500">
              {graph.level === "folder"
                ? `${graph.nodes.length} folders · ${graph.total_files} files`
                : `${fileCount} of ${graph.total_files} files · ${graph.edges.length} imports`}
            </div>
          )}
        </Card>
        <div className="min-w-0 flex-[1_1_300px]">
          {selected && selected.kind === "file" ? (
            <FilePanel repoId={id} path={selected.id} onSelect={(p) => setSelected({ id: p, kind: "file" })} />
          ) : (
            <Card className="p-5 text-sm text-zinc-600">Select a file to see its summary, imports and importers.</Card>
          )}
        </div>
      </div>
    </div>
  );
}

function Legend({ color, border, label }: { color: string; border: string; label: string }) {
  return (
    <span className="flex items-center gap-1.5">
      <span className="h-3.5 w-3.5 rounded" style={{ background: color, border }} aria-hidden="true" />
      {label}
    </span>
  );
}

export default function GraphPage() {
  return (
    <Suspense fallback={<Spinner label="Loading" />}>
      <GraphPageInner />
    </Suspense>
  );
}
