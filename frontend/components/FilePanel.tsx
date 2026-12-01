"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type FileDetail } from "@/lib/api";
import { Card, Chip, ErrorBox, Mono, Spinner } from "./ui";

export function FilePanel({ repoId, path, onSelect }: { repoId: string; path: string; onSelect: (path: string) => void }) {
  const [file, setFile] = useState<FileDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    setFile(null);
    setError(null);
    api<FileDetail>(`/api/repos/${repoId}/file?path=${encodeURIComponent(path)}`)
      .then((f) => live && setFile(f))
      .catch((e) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [repoId, path]);

  const list = (paths: string[]) =>
    paths.length ? (
      <ul className="flex flex-col gap-1">
        {paths.map((p) => (
          <li key={p}>
            <button type="button" onClick={() => onSelect(p)} className="break-all text-left font-mono text-[12.5px] text-accent hover:underline">
              {p}
            </button>
          </li>
        ))}
      </ul>
    ) : (
      <span className="text-[13px] text-zinc-500">None</span>
    );

  return (
    <Card className="flex flex-col gap-4 p-5">
      <div className="flex flex-col gap-1">
        <span className="text-xs font-semibold uppercase tracking-wider text-zinc-500">Selected file</span>
        <Mono className="break-all text-[14px] font-semibold">{path}</Mono>
      </div>
      {error && <ErrorBox message={error} />}
      {!file && !error && <Spinner label="Loading file" />}
      {file && (
        <>
          <div className="flex flex-wrap gap-2">
            <Chip>{file.language}</Chip>
            <Chip>{file.loc} lines</Chip>
            {file.summary.side_effects?.map((s) => (
              <Chip key={s} tone="amber">
                {s}
              </Chip>
            ))}
          </div>
          <section className="flex flex-col gap-1">
            <h3 className="text-[13px] font-semibold">AI summary</h3>
            <p className="text-sm text-zinc-700">{file.summary.summary || "No summary yet."}</p>
          </section>
          {file.summary.key_symbols && file.summary.key_symbols.length > 0 && (
            <section className="flex flex-col gap-1">
              <h3 className="text-[13px] font-semibold">Key symbols</h3>
              <ul className="flex flex-col gap-1 text-[13px]">
                {file.summary.key_symbols.map((s) => (
                  <li key={s.name}>
                    <Mono className="font-semibold">{s.name}</Mono> <span className="text-zinc-600">{s.what}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
          <section className="flex flex-col gap-1.5">
            <h3 className="text-[13px] font-semibold">Imports ({file.imports.length})</h3>
            {list(file.imports)}
          </section>
          <section className="flex flex-col gap-1.5">
            <h3 className="text-[13px] font-semibold">Imported by ({file.imported_by.length})</h3>
            {list(file.imported_by)}
          </section>
          <details>
            <summary className="cursor-pointer text-[13px] font-semibold">Code preview</summary>
            <pre className="mt-2 max-h-72 overflow-auto rounded-lg bg-zinc-900 p-3 font-mono text-[12px] text-zinc-100">{file.excerpt}</pre>
          </details>
          <Link
            href={`/repos/${repoId}/ask?q=${encodeURIComponent(`What does ${path} do and who uses it?`)}`}
            className="flex min-h-11 items-center justify-center rounded-xl border border-zinc-300 text-sm font-medium hover:bg-zinc-50"
          >
            Ask about this file
          </Link>
        </>
      )}
    </Card>
  );
}
