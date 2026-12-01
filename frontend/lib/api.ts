export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/$/, "");

export type Progress = { stage?: string; done?: number; total?: number; message?: string };

export type Repo = {
  id: number;
  owner: string;
  name: string;
  full_name: string;
  branch: string | null;
  status: "queued" | "indexing" | "ready" | "failed";
  progress: Progress;
  stats: {
    files?: number;
    edges?: number;
    folders?: number;
    loc?: number;
    unresolved?: number;
    unresolved_examples?: string[];
    languages?: Record<string, number>;
    externals?: Record<string, number>;
  };
  error: string | null;
  last_indexed_sha: string | null;
  updated_at: string | null;
};

export type Overview = {
  purpose: string;
  stack: string[];
  architecture: string;
  entry_points: { path: string; why: string }[];
  how_to_run: string[];
};

export type RepoDetail = Repo & {
  overview?: Overview | null;
  onboarding?: { path: string; importers: number; summary: string }[];
  folders?: { path: string; files: number; summary?: string; responsibilities?: string[] }[];
};

export type GraphNode = {
  id: string;
  label: string;
  kind: "file" | "folder";
  dir?: string;
  language?: string;
  loc?: number;
  files?: number;
  in_degree: number;
  out_degree?: number;
  neighbor?: boolean;
  summary?: string;
};
export type GraphData = {
  level: "file" | "folder";
  nodes: GraphNode[];
  edges: { source: string; target: string; weight?: number }[];
  total_files: number;
};

export type FileDetail = {
  path: string;
  language: string;
  loc: number;
  symbols: string[];
  summary: { summary?: string; key_symbols?: { name: string; what: string }[]; side_effects?: string[] };
  imports: string[];
  imported_by: string[];
  excerpt: string;
};

export type Finding = {
  path: string;
  line: number | null;
  severity: "high" | "medium" | "low";
  category: string;
  message: string;
  confidence: number;
  inline: boolean;
};

export type ReviewSummary = {
  id: number;
  head_sha: string;
  counts: { high: number; medium: number; low: number };
  findings_total: number;
  impacted_total: number;
  posted: boolean;
  cost_usd: number;
  latency_ms: number;
  tool_calls: number;
  created_at: string;
};

export type Pull = {
  number: number;
  title: string;
  author: string;
  status: "queued" | "reviewing" | "reviewed" | "failed";
  error: string | null;
  head_sha: string | null;
  base_ref: string | null;
  updated_at: string | null;
  review: ReviewSummary | null;
};

export type PullDetail = Pull & {
  review:
    | (ReviewSummary & {
        findings: Finding[];
        impacted: { path: string; via: string; hops: number }[];
        changed_files: {
          path: string;
          status: string;
          additions: number;
          deletions: number;
          reviewed: boolean;
          patch: string;
        }[];
        summary: string;
        dropped_findings: number;
        trace: Record<string, unknown>[];
      })
    | null;
};

export type QaItem = {
  id: number;
  question: string;
  answer: string;
  cited: string[];
  cost_usd: number;
  latency_ms: number;
  created_at: string;
};

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    cache: "no-store",
  });
  if (!res.ok) {
    let message = res.statusText;
    try {
      const body = await res.json();
      message = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
    } catch {
      /* keep statusText */
    }
    throw new ApiError(res.status, message);
  }
  return res.json() as Promise<T>;
}

/** POST a JSON body and read a text/event-stream response, calling onEvent for each event. */
export async function streamSSE(
  path: string,
  body: unknown,
  onEvent: (event: string, data: any) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(`${API_URL}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify(body),
    signal,
  });
  if (!res.ok || !res.body) {
    let message = res.statusText;
    try {
      message = (await res.json()).detail ?? message;
    } catch {
      /* ignore */
    }
    throw new ApiError(res.status, message);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let split: number;
    while ((split = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, split);
      buffer = buffer.slice(split + 2);
      let event = "message";
      let data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data += line.slice(5).trim();
      }
      if (data) onEvent(event, JSON.parse(data));
    }
  }
}

export function graphHref(repoId: number | string, params: Record<string, string | number | undefined>) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "") q.set(k, String(v));
  const s = q.toString();
  return `/repos/${repoId}/graph${s ? `?${s}` : ""}`;
}
