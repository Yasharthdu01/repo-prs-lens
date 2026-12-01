"""End to end through the HTTP API: connect -> index -> overview/graph -> Q&A -> PR review -> PR Q&A."""

import hashlib
import hmac
import json
import time


def _wait(client, url, done, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client.get(url).json()
        if done(data):
            return data
        time.sleep(0.2)
    raise AssertionError(f"timed out waiting on {url}: {data}")


def _sse_events(response):
    events = []
    for block in response.text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        events.append((lines["event"], json.loads(lines["data"])))
    return events


def test_full_flow(client, fixture_repo):
    resp = client.post("/api/repos", json={"url": f"file://{fixture_repo}"})
    assert resp.status_code == 202, resp.text
    repo_id = resp.json()["id"]

    repo = _wait(client, f"/api/repos/{repo_id}", lambda d: d["status"] in ("ready", "failed"))
    assert repo["status"] == "ready", repo["error"]
    assert repo["stats"]["files"] == 17 and repo["stats"]["edges"] == 13
    assert repo["overview"]["purpose"]
    assert repo["onboarding"][0]["path"] == "backend/app/core/config.py"  # most imported file

    graph = client.get(f"/api/repos/{repo_id}/graph", params={"level": "file"}).json()
    assert len(graph["nodes"]) == 17 and len(graph["edges"]) == 13
    folders = client.get(f"/api/repos/{repo_id}/graph", params={"level": "folder"}).json()
    assert any(e["source"] == "backend/app/services" and e["target"] == "backend/app/core" for e in folders["edges"])
    focused = client.get(f"/api/repos/{repo_id}/graph", params={"paths": "backend/app/services/payments.py"}).json()
    assert {n["id"] for n in focused["nodes"]} == {
        "backend/app/services/payments.py", "backend/app/core/db.py",
        "backend/app/api/routes.py", "backend/app/services/orders.py",
    }

    detail = client.get(f"/api/repos/{repo_id}/file", params={"path": "backend/app/core/db.py"}).json()
    assert detail["imports"] == ["backend/app/core/config.py"]
    assert detail["imported_by"] == ["backend/app/services/payments.py"]

    qa = client.post(f"/api/repos/{repo_id}/qa", json={"question": "How does payment charge work?"})
    events = _sse_events(qa)
    kinds = [e for e, _ in events]
    assert kinds[0] == "status" and "token" in kinds and kinds[-1] == "done"
    done = events[-1][1]
    assert "backend/app/services/payments.py" in done["cited"]

    # PR review: idempotent per head commit
    resp = client.post(f"/api/repos/{repo_id}/pulls", json={"number": 1})
    assert resp.status_code == 202
    pr = _wait(client, f"/api/repos/{repo_id}/pulls/1", lambda d: d["status"] in ("reviewed", "failed"))
    assert pr["status"] == "reviewed", pr["error"]
    review = pr["review"]
    categories = {(f["category"], f["severity"]) for f in review["findings"]}
    assert ("security", "high") in categories  # eval() and the prompt-injection comment
    assert any(f["category"] == "reliability" for f in review["findings"])  # bare except
    assert all(f["inline"] for f in review["findings"])
    impacted = {i["path"] for i in review["impacted"]}
    assert {"backend/app/api/routes.py", "backend/app/services/orders.py", "backend/app/main.py"} <= impacted
    assert review["tool_calls"] == 1 and any(t["node"] == "tools" for t in review["trace"])
    assert review["posted"] is False  # local repo: nothing is posted

    first_id = review["id"]
    client.post(f"/api/repos/{repo_id}/pulls", json={"number": 1})
    pr = _wait(client, f"/api/repos/{repo_id}/pulls/1", lambda d: d["status"] in ("reviewed", "failed"))
    assert pr["review"]["id"] == first_id
    assert len(client.get(f"/api/repos/{repo_id}/pulls").json()) == 1

    pr_qa = _sse_events(client.post(f"/api/repos/{repo_id}/pulls/1/qa", json={"question": "What does this PR change?"}))
    assert pr_qa[-1][0] == "done"
    assert "backend/app/services/payments.py" in pr_qa[-1][1]["cited"]

    metrics = client.get("/api/metrics").json()
    assert metrics["reviews"]["count"] == 1 and metrics["qa"]["count"] == 2
    assert metrics["llm"]["by_purpose"]["file_summary"]["calls"] == 17


def test_reindex_reuses_cached_summaries(client, fixture_repo):
    repo_id = client.post("/api/repos", json={"url": f"file://{fixture_repo}"}).json()["id"]
    _wait(client, f"/api/repos/{repo_id}", lambda d: d["status"] == "ready")
    before = client.get("/api/metrics").json()["llm"]["by_purpose"]["file_summary"]["calls"]
    client.post(f"/api/repos/{repo_id}/reindex")
    time.sleep(0.3)
    _wait(client, f"/api/repos/{repo_id}", lambda d: d["status"] == "ready")
    after = client.get("/api/metrics").json()["llm"]["by_purpose"]["file_summary"]["calls"]
    assert after == before  # unchanged files are not re-summarised


def _signed(body: dict):
    raw = json.dumps(body).encode()
    sig = "sha256=" + hmac.new(b"test-secret", raw, hashlib.sha256).hexdigest()
    return raw, sig


def test_webhooks(client, monkeypatch):
    calls = []
    monkeypatch.setattr("app.api.routes_webhooks.enqueue", lambda kind, *a, job_id: calls.append((kind, a, job_id)))

    raw, sig = _signed({"zen": "hi"})
    assert client.post("/api/webhooks/github", content=raw,
                       headers={"X-GitHub-Event": "ping", "X-Hub-Signature-256": "sha256=bad"}).status_code == 401
    assert client.post("/api/webhooks/github", content=raw,
                       headers={"X-GitHub-Event": "ping", "X-Hub-Signature-256": sig}).json()["pong"]

    event = {
        "action": "opened",
        "installation": {"id": 42},
        "repository": {"full_name": "acme/shop", "default_branch": "main"},
        "pull_request": {"number": 7, "title": "Add refunds", "draft": False, "user": {"login": "dev"},
                         "base": {"ref": "main"}, "head": {"sha": "abcdef1234567890"}},
    }
    raw, sig = _signed(event)
    out = client.post("/api/webhooks/github", content=raw,
                      headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": sig}).json()
    assert out["queued"] == "review"
    assert [c[0] for c in calls] == ["index", "review"]
    assert calls[1][2] == f"review-{out['repo_id']}-7-abcdef123456"

    draft = {**event, "pull_request": {**event["pull_request"], "draft": True}}
    raw, sig = _signed(draft)
    client.post("/api/webhooks/github", content=raw, headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": sig})
    assert len(calls) == 2  # drafts are ignored
