"""GitHub REST client (read + the two policy-gated writes).

Rate limits are surfaced as RateLimited so the run loop can stop cleanly
and trace why, instead of retrying blindly.
"""

from __future__ import annotations

import os

import httpx

API = "https://api.github.com"


class RateLimited(Exception):
    pass


class GitHubError(Exception):
    pass


class GitHubClient:
    def __init__(self, token: str, client: httpx.Client | None = None):
        if not token:
            raise ValueError("GITHUB_TOKEN is required")
        self._client = client or httpx.Client(
            base_url=API,
            headers={"Authorization": f"Bearer {token}",
                     "Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28"},
            timeout=30.0,
            # See review.py: explicit proxy, httpx cannot parse this VM's
            # NO_PROXY list from the environment.
            proxy=os.environ.get("HTTPS_PROXY") or None,
            trust_env=False,
            verify=os.environ.get("SSL_CERT_FILE") or True)

    def _check(self, resp: httpx.Response) -> httpx.Response:
        if resp.status_code == 403 and \
                "rate limit" in resp.text.lower():
            raise RateLimited(
                f"GitHub rate limit hit (remaining: "
                f"{resp.headers.get('x-ratelimit-remaining')})")
        if resp.status_code >= 400:
            raise GitHubError(f"GitHub {resp.status_code}: {resp.text[:500]}")
        return resp

    def get_pr(self, repo: str, number: int) -> dict:
        return self._check(
            self._client.get(f"/repos/{repo}/pulls/{number}")).json()

    def list_files(self, repo: str, number: int) -> list[dict]:
        return self._check(
            self._client.get(f"/repos/{repo}/pulls/{number}/files",
                             params={"per_page": 100})).json()

    def get_diff(self, repo: str, number: int) -> str:
        resp = self._check(self._client.get(
            f"/repos/{repo}/pulls/{number}",
            headers={"Accept": "application/vnd.github.diff"}))
        return resp.text

    def post_comment(self, repo: str, number: int, body: str) -> dict:
        return self._check(self._client.post(
            f"/repos/{repo}/issues/{number}/comments",
            json={"body": body})).json()

    def post_inline_comment(self, repo: str, number: int, commit_id: str,
                            path: str, line: int, body: str) -> dict:
        return self._check(self._client.post(
            f"/repos/{repo}/pulls/{number}/comments",
            json={"body": body, "commit_id": commit_id, "path": path,
                  "line": line, "side": "RIGHT"})).json()

    def close(self) -> None:
        self._client.close()
