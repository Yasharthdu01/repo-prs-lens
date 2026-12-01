from pathlib import Path

from app.agent.diff import parse_diff
from app.agent.review_graph import ReviewRun
from app.github import verify_signature
from app.repo_context import RepoIndex, impact_of

DIFF = """diff --git a/svc/pay.py b/svc/pay.py
index 1111111..2222222 100644
--- a/svc/pay.py
+++ b/svc/pay.py
@@ -1,3 +1,5 @@
 import x
+import y
 def a():
-    return 1
+    return 2
+    # todo
\\ No newline at end of file
diff --git a/package-lock.json b/package-lock.json
new file mode 100644
--- /dev/null
+++ b/package-lock.json
@@ -0,0 +1 @@
+{}
"""


def test_parse_diff_line_numbers():
    files = parse_diff(DIFF)
    pay, lock = files
    assert pay.path == "svc/pay.py" and pay.status == "modified"
    assert pay.added_lines == {2, 4, 5}
    assert (pay.additions, pay.deletions) == (3, 1)
    assert "+    4 |     return 2" in pay.annotated
    assert lock.status == "added" and not lock.is_reviewable()


def _run(findings_cap: int = 10) -> ReviewRun:
    run = ReviewRun(
        repo_id=1, owner="o", name="n", number=1, pr_id=1, title="t", head_sha="abc",
        checkout=Path("."), diffs=parse_diff(DIFF), index=RepoIndex(repo_id=1, files={}), token=None,
    )
    run.s = run.s.model_copy(update={"review_max_comments": findings_cap})
    return run


def test_filter_threshold_snap_dedupe_cap():
    run = _run(findings_cap=1)
    base = {"path": "svc/pay.py", "severity": "high", "category": "bug", "message": "wrong value"}
    state = {
        "trace": [],
        "findings": [
            {**base, "line": 4, "confidence": 0.9},
            {**base, "line": 4, "confidence": 0.8},  # duplicate
            {**base, "line": 3, "confidence": 0.9, "message": "near an added line"},  # snaps to 2 or 4, over cap
            {**base, "line": 4, "confidence": 0.2, "message": "low confidence"},
            {**base, "path": "other.py", "line": 1, "confidence": 0.9},  # not in the diff
            {**base, "line": 99, "confidence": 0.9, "message": "far from any change"},  # becomes general
        ],
    }
    out = run.filter(state)
    assert [f["message"] for f in out["kept"]] == ["wrong value"]
    assert [f["message"] for f in out["general"]] == ["far from any change"]
    assert out["dropped"] == 4


def test_impact_two_hops():
    idx = RepoIndex(repo_id=1, files={"a": None, "b": None, "c": None, "d": None})
    idx.importers = {"a": ["b"], "b": ["c"], "c": [], "d": []}
    assert impact_of(idx, ["a"]) == [
        {"path": "b", "via": "a", "hops": 1},
        {"path": "c", "via": "b", "hops": 2},
    ]


def test_signature_verification():
    body = b'{"x":1}'
    import hashlib
    import hmac

    good = "sha256=" + hmac.new(b"s3", body, hashlib.sha256).hexdigest()
    assert verify_signature("s3", body, good)
    assert not verify_signature("s3", body + b" ", good)
    assert not verify_signature("", body, good)
