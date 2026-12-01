"use client";

import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import { Button, ButtonLink, Card, ErrorBox, Spinner, money, seconds } from "@/components/ui";
import { api, graphHref, streamSSE, type Pull, type QaItem } from "@/lib/api";

const REPO_SUGGESTIONS = ["Where does the app start?", "How is authentication handled?", "Where is data saved to the database?"];
const PR_SUGGESTIONS = ["What does this PR change?", "Could this PR break anything?", "Is this safe to merge?"];

type Answer = { question: string; text: string; cited: string[]; selected: string[]; cost?: number; latency?: number; done: boolean };

function AskInner() {
  const { id } = useParams<{ id: string }>();
  const params = useSearchParams();
  const [pulls, setPulls] = useState<Pull[]>([]);
  const [pr, setPr] = useState<string>(params.get("pr") ?? "");
  const [question, setQuestion] = useState(params.get("q") ?? "");
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [history, setHistory] = useState<QaItem[]>([]);
  const abort = useRef<AbortController | null>(null);

  useEffect(() => {
    api<Pull[]>(`/api/repos/${id}/pulls`).then((list) => setPulls(list.filter((p) => p.review))).catch(() => {});
  }, [id]);

  useEffect(() => {
    api<QaItem[]>(`/api/repos/${id}/qa${pr ? `?pr=${pr}` : ""}`).then(setHistory).catch(() => {});
  }, [id, pr, answer?.done]);

  async function ask(q: string) {
    const text = q.trim();
    if (text.length < 3) return;
    abort.current?.abort();
    abort.current = new AbortController();
    setQuestion(text);
    setError(null);
    setStatus("Picking relevant files");
    setAnswer({ question: text, text: "", cited: [], selected: [], done: false });
    const path = pr ? `/api/repos/${id}/pulls/${pr}/qa` : `/api/repos/${id}/qa`;
    try {
      await streamSSE(
        path,
        { question: text },
        (event, data) => {
          if (event === "status") setStatus(data.message);
          else if (event === "selected") {
            setStatus(`Reading ${data.paths.length} files`);
            setAnswer((a) => a && { ...a, selected: data.paths });
          } else if (event === "token") {
            setStatus(null);
            setAnswer((a) => a && { ...a, text: a.text + data.t });
          } else if (event === "done") {
            setAnswer((a) => a && { ...a, cited: data.cited, cost: data.cost_usd, latency: data.latency_ms, done: true });
          } else if (event === "error") {
            setError(data.message);
          }
        },
        abort.current.signal,
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") setError(err instanceof Error ? err.message : String(err));
    } finally {
      setStatus(null);
    }
  }

  const suggestions = pr ? PR_SUGGESTIONS : REPO_SUGGESTIONS;
  return (
    <div className="flex max-w-3xl flex-col gap-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <h1 className="text-3xl font-semibold tracking-tight">Ask</h1>
        <div className="flex flex-col gap-1">
          <label htmlFor="ask-about" className="text-[13px] font-medium">
            Ask about
          </label>
          <select
            id="ask-about"
            value={pr}
            onChange={(e) => {
              setPr(e.target.value);
              setAnswer(null);
            }}
            className="min-h-11 rounded-xl border border-zinc-300 bg-white px-3 text-sm"
          >
            <option value="">This repo</option>
            {pulls.map((p) => (
              <option key={p.number} value={p.number}>
                PR #{p.number}: {p.title.slice(0, 50)}
              </option>
            ))}
          </select>
        </div>
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          ask(question);
        }}
        className="flex flex-col gap-2"
      >
        <label htmlFor="question" className="text-sm font-medium">
          {pr ? `Ask about PR #${pr}` : "Ask anything about this repo"}
        </label>
        <div className="flex flex-wrap gap-2">
          <input
            id="question"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder={pr ? "e.g. Is this safe to merge?" : "e.g. Where are orders saved?"}
            className="min-h-11 min-w-0 flex-[1_1_280px] rounded-xl border border-zinc-300 bg-white px-3.5 text-sm"
          />
          <Button type="submit" disabled={question.trim().length < 3 || (answer !== null && !answer.done && !error)}>
            Ask
          </Button>
        </div>
        <div className="flex flex-wrap gap-2">
          {suggestions.map((s) => (
            <button
              key={s}
              type="button"
              onClick={() => ask(s)}
              className="min-h-9 rounded-full border border-zinc-300 bg-white px-3 text-[13px] hover:bg-zinc-50"
            >
              {s}
            </button>
          ))}
        </div>
      </form>

      {error && <ErrorBox message={error} />}

      {answer && (
        <Card className="flex flex-col gap-3.5 p-6">
          <div className="font-semibold">{answer.question}</div>
          {status && <Spinner label={status} />}
          <div className="prose-answer text-[15px] leading-relaxed text-zinc-800">
            <ReactMarkdown>{answer.text}</ReactMarkdown>
          </div>
          {answer.done && (
            <>
              <div className="flex flex-col gap-2">
                <span className="text-[13px] font-semibold text-zinc-600">Cited files</span>
                <div className="flex flex-wrap gap-2">
                  {answer.cited.map((p) => (
                    <a
                      key={p}
                      href={graphHref(id, { select: p })}
                      className="rounded-lg border border-indigo-200 bg-indigo-50 px-2.5 py-1.5 font-mono text-[12.5px] text-indigo-900 hover:bg-indigo-100"
                    >
                      {p}
                    </a>
                  ))}
                </div>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-zinc-100 pt-3.5">
                <span className="text-[13px] text-zinc-600">
                  {pr ? "From the diff, review findings and impact list" : "From file and folder summaries"} ·{" "}
                  {money(answer.cost)} · {seconds(answer.latency)}
                </span>
                <ButtonLink href={graphHref(id, { highlight: answer.cited.join(","), q: answer.question })}>Show on graph</ButtonLink>
              </div>
            </>
          )}
        </Card>
      )}

      {history.some((h) => h.question !== answer?.question) && (
        <section className="flex flex-col gap-2">
          <h2 className="text-[15px] font-semibold">Earlier questions</h2>
          {history
            .filter((h) => h.question !== answer?.question)
            .slice(0, 8)
            .map((h) => (
              <details key={h.id} className="rounded-xl border border-zinc-200 bg-white px-4 py-3">
                <summary className="cursor-pointer text-sm font-medium">{h.question}</summary>
                <div className="prose-answer mt-2 text-sm text-zinc-700">
                  <ReactMarkdown>{h.answer}</ReactMarkdown>
                </div>
              </details>
            ))}
        </section>
      )}
    </div>
  );
}

export default function AskPage() {
  return (
    <Suspense fallback={<Spinner label="Loading" />}>
      <AskInner />
    </Suspense>
  );
}
