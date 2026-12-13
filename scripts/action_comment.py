"""Post or update one PlumbCode results comment on the current pull request.

Used by action.yml (a port of PlumbCheck's scripts/action-comment.mjs, standard library only).
Needs `pull-requests: write`; on fork pull requests the token is read-only, so it warns and
exits 0 instead of failing the job.

Usage: python action_comment.py REPORT_MD [KEY]
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request

API = "https://api.github.com"


def marker(key: str) -> str:
    safe = re.sub(r"[^\w.-]", "_", str(key))
    return f"<!-- plumbcode-report:{safe} -->"


def _request(method: str, url: str, token: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "plumbcode-action",
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, None


def upsert_comment(token: str, repo: str, number: int, body: str, key: str = "default", request=_request) -> dict:
    tag = marker(key)
    text = f"{tag}\n{body}"[:65000]
    existing = None
    for page in range(1, 11):
        status, comments = request("GET", f"{API}/repos/{repo}/issues/{number}/comments?per_page=100&page={page}", token)
        if status != 200:
            return {"ok": False, "status": status}
        existing = next((c for c in comments if (c.get("body") or "").startswith(tag)), None)
        if existing or len(comments) < 100:
            break
    if existing:
        status, _ = request("PATCH", f"{API}/repos/{repo}/issues/comments/{existing['id']}", token, {"body": text})
    else:
        status, _ = request("POST", f"{API}/repos/{repo}/issues/{number}/comments", token, {"body": text})
    return {"ok": 200 <= status < 300, "status": status, "updated": existing is not None}


def main(argv: list[str]) -> int:
    report, key = argv[0], (argv[1] if len(argv) > 1 else "default")
    try:
        with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as fh:
            number = (json.load(fh).get("pull_request") or {}).get("number")
        if not number:
            print("PlumbCode: not a pull request event; skipping the comment.")
            return 0
        with open(report, encoding="utf-8") as fh:
            body = fh.read()
        result = upsert_comment(os.environ["GITHUB_TOKEN"], os.environ["GITHUB_REPOSITORY"], number, body, key)
        if result["ok"]:
            print(f"PlumbCode: {'updated' if result['updated'] else 'posted'} the results comment on #{number}.")
        else:
            print(f"::warning title=PlumbCode::Could not comment on the pull request (HTTP {result['status']}). "
                  'Grant "pull-requests: write", or ignore this on pull requests from forks.')
    except Exception as exc:  # a comment must never fail the check itself
        print(f"::warning title=PlumbCode::Could not comment on the pull request: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
