from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.llm import spend_today
from app.models import LlmCall, QaMessage, Repo, Review

router = APIRouter(prefix="/api", tags=["system"])


def _percentile(values: list[int], pct: float) -> int | None:
    if not values:
        return None
    values = sorted(values)
    k = max(0, min(len(values) - 1, round(pct / 100 * (len(values) - 1))))
    return values[k]


@router.get("/health")
def health() -> dict:
    s = get_settings()
    return {"ok": True, "llm_provider": s.llm_provider, "queue_mode": s.queue_mode}


@router.get("/metrics")
def metrics(db: Session = Depends(get_db)) -> dict:
    s = get_settings()
    reviews = list(db.execute(select(Review.cost_usd, Review.latency_ms, Review.tool_calls, Review.findings)))
    qa = list(db.execute(select(QaMessage.cost_usd, QaMessage.latency_ms)))
    by_purpose = {
        purpose: {"calls": calls, "cost_usd": round(cost or 0, 4), "avg_latency_ms": int(lat or 0)}
        for purpose, calls, cost, lat in db.execute(
            select(LlmCall.purpose, func.count(), func.sum(LlmCall.cost_usd), func.avg(LlmCall.latency_ms)).group_by(
                LlmCall.purpose
            )
        )
    }
    review_latency = [r.latency_ms for r in reviews]
    qa_latency = [q.latency_ms for q in qa]
    return {
        "repos": {
            "total": db.scalar(select(func.count()).select_from(Repo)),
            "ready": db.scalar(select(func.count()).select_from(Repo).where(Repo.status == "ready")),
        },
        "reviews": {
            "count": len(reviews),
            "avg_cost_usd": round(sum(r.cost_usd for r in reviews) / len(reviews), 5) if reviews else None,
            "p50_latency_ms": _percentile(review_latency, 50),
            "p95_latency_ms": _percentile(review_latency, 95),
            "avg_tool_calls": round(sum(r.tool_calls for r in reviews) / len(reviews), 2) if reviews else None,
            "avg_findings": round(sum(len(r.findings) for r in reviews) / len(reviews), 2) if reviews else None,
        },
        "qa": {
            "count": len(qa),
            "avg_cost_usd": round(sum(q.cost_usd for q in qa) / len(qa), 5) if qa else None,
            "p95_latency_ms": _percentile(qa_latency, 95),
        },
        "llm": {
            "provider": s.llm_provider,
            "spend_today_usd": round(spend_today(), 4),
            "daily_cap_usd": s.daily_spend_cap_usd,
            "by_purpose": by_purpose,
        },
    }
