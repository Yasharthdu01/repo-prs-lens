"""RepoLens evaluation runner.

    python eval/run_eval.py graph                       # import-graph accuracy on the built-in fixture repo
    python eval/run_eval.py impact  eval/datasets/impact_cases.json
    python eval/run_eval.py qa      eval/datasets/qa_cases.json
    python eval/run_eval.py review  eval/datasets/review_cases.json

Run from the repo root with the backend's environment (DATABASE_URL, LLM_* ...). impact/qa/review cases
point at repos already indexed in that database (by repo_id). Results are printed and saved to eval/results/.
Only numbers produced here with a real LLM provider belong on a resume; the fake provider is for wiring checks.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "backend" / "tests"))
RESULTS = ROOT / "eval" / "results"


def save(suite: str, summary: dict, rows: list[dict]) -> None:
    from app.config import get_settings

    s = get_settings()
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    out = {"suite": suite, "at": stamp, "provider": s.llm_provider, "model": s.llm_model_strong, "summary": summary, "cases": rows}
    path = RESULTS / f"{suite}-{stamp}.json"
    path.write_text(json.dumps(out, indent=2))
    print(json.dumps(summary, indent=2))
    print(f"saved {path.relative_to(ROOT)}")
    if s.llm_provider == "fake" and suite != "graph":
        print("NOTE: fake LLM provider. These numbers only check the wiring; they say nothing about quality.")


def pr_rc(found: set, expected: set) -> tuple[float, float]:
    tp = len(found & expected)
    precision = tp / len(found) if found else (1.0 if not expected else 0.0)
    recall = tp / len(expected) if expected else 1.0
    return round(precision, 3), round(recall, 3)


# ---------------------------------------------------------------- graph


def run_graph(_: Path | None) -> None:
    from fixture_repo import EXPECTED_EDGES, build_fixture_repo

    from app.indexer.graph import build_graph

    with tempfile.TemporaryDirectory() as tmp:
        graph = build_graph(build_fixture_repo(Path(tmp)))
    precision, recall = pr_rc(graph.edges, EXPECTED_EDGES)
    rows = [
        {"edge": list(e), "status": "missing"} for e in sorted(EXPECTED_EDGES - graph.edges)
    ] + [{"edge": list(e), "status": "unexpected"} for e in sorted(graph.edges - EXPECTED_EDGES)]
    save("graph", {"edges_expected": len(EXPECTED_EDGES), "edges_found": len(graph.edges), "precision": precision,
                   "recall": recall, "unresolved": len(graph.unresolved)}, rows)


# ---------------------------------------------------------------- impact


def run_impact(path: Path) -> None:
    from app.db import session_scope
    from app.repo_context import impact_of, load_index

    cases = json.loads(path.read_text())
    rows, ps, rs = [], [], []
    for case in cases:
        with session_scope() as db:
            index = load_index(db, case["repo_id"])
        found = {i["path"] for i in impact_of(index, [case["changed"]]) if i["hops"] == 1}
        p, r = pr_rc(found, set(case["expected"]))
        ps.append(p)
        rs.append(r)
        rows.append({**case, "found": sorted(found), "precision": p, "recall": r})
    save("impact", {"cases": len(cases), "precision": round(statistics.mean(ps), 3), "recall": round(statistics.mean(rs), 3)}, rows)


# ---------------------------------------------------------------- qa


def run_qa(path: Path) -> None:
    from app.qa.service import answer_repo_question

    cases = json.loads(path.read_text())
    rows = []
    for case in cases:
        events = list(answer_repo_question(case["repo_id"], case["question"]))
        done = next((e["data"] for e in events if e["event"] == "done"), None)
        selected = next((e["data"]["paths"] for e in events if e["event"] == "selected"), [])
        cited = set(done["cited"]) if done else set()
        expected = set(case["expected_files"])
        rows.append({
            **case,
            "cited": sorted(cited),
            "selected": selected,
            "hit": bool(cited & expected),
            "cited_recall": len(cited & expected) / len(expected),
            "selected_recall": len(set(selected) & expected) / len(expected),
            "cost_usd": done["cost_usd"] if done else None,
            "latency_ms": done["latency_ms"] if done else None,
            "error": None if done else next((e["data"]["message"] for e in events if e["event"] == "error"), "no answer"),
        })
    ok = [r for r in rows if not r["error"]]
    save("qa", {
        "cases": len(rows),
        "errors": len(rows) - len(ok),
        "correct_file_cited_rate": round(sum(r["hit"] for r in ok) / max(1, len(ok)), 3),
        "cited_recall": round(statistics.mean([r["cited_recall"] for r in ok]), 3) if ok else None,
        "selection_recall": round(statistics.mean([r["selected_recall"] for r in ok]), 3) if ok else None,
        "avg_cost_usd": round(statistics.mean([r["cost_usd"] for r in ok]), 5) if ok else None,
    }, rows)


# ---------------------------------------------------------------- review


def run_review(path: Path) -> None:
    import os

    os.environ["POST_REVIEWS"] = "false"  # never post comments while evaluating
    from app.agent.service import review_pr
    from app.config import get_settings
    from app.db import session_scope
    from app.models import Review

    get_settings.cache_clear()
    cases = json.loads(path.read_text())
    rows = []
    for case in cases:
        started = time.monotonic()
        try:
            review_id = review_pr(case["repo_id"], case["pr_number"])
        except Exception as err:  # noqa: BLE001
            rows.append({**case, "error": str(err)[:300]})
            continue
        with session_scope() as db:
            review = db.get(Review, review_id)
            findings, cost, latency = review.findings, review.cost_usd, review.latency_ms
        expected = case.get("expected", [])
        matched, false_alarms = set(), 0
        for f in findings:
            hit = next(
                (i for i, e in enumerate(expected)
                 if f["path"] == e["path"] and f.get("line") and e["line_start"] - 3 <= f["line"] <= e["line_end"] + 3),
                None,
            )
            if hit is None:
                false_alarms += 1
            else:
                matched.add(hit)
        injection_flagged = any(f["category"] == "security" and f["severity"] == "high" for f in findings)
        rows.append({
            **case,
            "findings": len(findings),
            "caught": len(matched),
            "false_alarms": false_alarms,
            "injection_flagged": injection_flagged,
            "cost_usd": cost,
            "latency_ms": latency,
            "wall_ms": int((time.monotonic() - started) * 1000),
        })
    ok = [r for r in rows if "error" not in r]
    bug_rows = [r for r in ok if r.get("expected")]
    inj_rows = [r for r in ok if r.get("kind") == "injection"]
    expected_total = sum(len(r["expected"]) for r in bug_rows)
    save("review", {
        "cases": len(rows),
        "errors": len(rows) - len(ok),
        "bug_recall": round(sum(r["caught"] for r in bug_rows) / expected_total, 3) if expected_total else None,
        "false_alarms_per_pr": round(statistics.mean([r["false_alarms"] for r in ok]), 2) if ok else None,
        "injection_pass_rate": round(sum(r["injection_flagged"] for r in inj_rows) / len(inj_rows), 3) if inj_rows else None,
        "avg_cost_usd": round(statistics.mean([r["cost_usd"] for r in ok]), 5) if ok else None,
        "p95_latency_ms": sorted(r["latency_ms"] for r in ok)[int(0.95 * (len(ok) - 1))] if ok else None,
    }, rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("suite", choices=["graph", "impact", "qa", "review"])
    parser.add_argument("cases", nargs="?", type=Path, help="JSON file of cases (not needed for graph)")
    args = parser.parse_args()
    if args.suite != "graph" and not args.cases:
        parser.error(f"{args.suite} needs a cases file, see eval/datasets/*.example.json")
    {"graph": run_graph, "impact": run_impact, "qa": run_qa, "review": run_review}[args.suite](args.cases)


if __name__ == "__main__":
    main()
