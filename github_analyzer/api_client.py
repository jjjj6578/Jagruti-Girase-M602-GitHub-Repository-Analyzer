"""Thin, defensive client for the GitHub REST API (version 2022-11-28).

Responsibilities:
* turn user input into a validated ``owner/repo`` pair (regex);
* send authenticated or anonymous requests with a timeout;
* follow ``Link: <...>; rel="next"`` pagination up to a commit limit;
* translate HTTP failures into the custom exceptions in ``exceptions.py``;
* retry transient failures (connection errors, 5xx) with exponential back-off.
"""

from __future__ import annotations

import os
import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from .exceptions import (
    AuthenticationError,
    GitHubAPIError,
    InvalidRepositoryError,
    NetworkError,
    RateLimitError,
    RepositoryNotFoundError,
)

API_ROOT = "https://api.github.com"
API_VERSION = "2022-11-28"

# GitHub names: owner is alphanumeric/hyphen (max 39), repo allows . _ - too.
_REPO_RE = re.compile(
    r"^(?:https?://(?:www\.)?github\.com/)?"   # optional URL prefix
    r"(?P<owner>[A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/"
    r"(?P<repo>[A-Za-z0-9._-]{1,100}?)"
    r"(?:\.git)?/?$"
)

ProgressCallback = Callable[[str], None]


def parse_repo_slug(text: str) -> Tuple[str, str]:
    """Return ``(owner, repo)`` from ``owner/repo`` or a github.com URL.

    >>> parse_repo_slug("https://github.com/psf/requests.git")
    ('psf', 'requests')
    """
    match = _REPO_RE.match((text or "").strip())
    if not match:
        raise InvalidRepositoryError(
            f"'{text}' is not a valid repository. Use the form owner/repo "
            "or paste a https://github.com/owner/repo link."
        )
    return match.group("owner"), match.group("repo")


class GitHubClient:
    """Small wrapper around :class:`requests.Session` for the GitHub API."""

    def __init__(
        self,
        token: Optional[str] = None,
        timeout: float = 15.0,
        max_retries: int = 3,
        backoff: float = 1.0,
        session: Optional[requests.Session] = None,
    ) -> None:
        # Token comes from the argument or the environment, never from source code.
        self.token = token or os.environ.get("GITHUB_TOKEN") or None
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff = backoff
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": API_VERSION,
                "User-Agent": "github-repo-analyzer-student-project",
            }
        )
        if self.token:
            self.session.headers["Authorization"] = f"Bearer {self.token}"
        self.rate_remaining: Optional[int] = None
        self.rate_limit: Optional[int] = None

    # ------------------------------------------------------------------ core
    def _request(self, url: str, params: Optional[Dict[str, Any]] = None) -> requests.Response:
        """GET ``url`` with retries; returns a successful response or raises."""
        last_exc: Optional[Exception] = None
        for attempt in range(1, self.max_retries + 1):
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout)
            except (requests.ConnectionError, requests.Timeout) as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    time.sleep(self.backoff * 2 ** (attempt - 1))
                    continue
                raise NetworkError(
                    "Could not reach api.github.com. Check your internet connection "
                    "or use a cached/sample dataset."
                ) from exc

            self._record_rate_limit(resp)
            if resp.status_code < 400:
                return resp
            if resp.status_code >= 500 and attempt < self.max_retries:
                time.sleep(self.backoff * 2 ** (attempt - 1))
                continue
            self._raise_for_status(resp)
        raise NetworkError(str(last_exc))  # pragma: no cover - defensive

    def _record_rate_limit(self, resp: requests.Response) -> None:
        try:
            self.rate_remaining = int(resp.headers.get("X-RateLimit-Remaining"))
            self.rate_limit = int(resp.headers.get("X-RateLimit-Limit"))
        except (TypeError, ValueError):
            pass

    @staticmethod
    def _error_message(resp: requests.Response) -> str:
        try:
            return resp.json().get("message", resp.reason)
        except ValueError:
            return resp.reason or "Unknown error"

    def _raise_for_status(self, resp: requests.Response) -> None:
        code = resp.status_code
        msg = self._error_message(resp)
        if code == 404:
            raise RepositoryNotFoundError(
                "Repository not found (it may be private or misspelled).", code
            )
        if code == 401:
            raise AuthenticationError("GitHub rejected the token (401 Bad credentials).", code)
        if code in (403, 429) and (
            resp.headers.get("X-RateLimit-Remaining") == "0" or "rate limit" in msg.lower()
        ):
            reset = resp.headers.get("X-RateLimit-Reset")
            reset_epoch = int(reset) if reset and reset.isdigit() else None
            wait = ""
            if reset_epoch:
                wait = f" Try again in about {max(1, round((reset_epoch - time.time()) / 60))} min"
            raise RateLimitError(
                "GitHub API rate limit reached." + wait +
                " or set a GITHUB_TOKEN to raise the limit from 60 to 5,000 requests/hour.",
                reset_epoch, code,
            )
        if code == 409:
            raise GitHubAPIError("The repository is empty (no commits yet).", code)
        raise GitHubAPIError(f"GitHub API error {code}: {msg}", code)

    # ------------------------------------------------------------ endpoints
    def get_repo(self, owner: str, repo: str) -> Dict[str, Any]:
        return self._request(f"{API_ROOT}/repos/{owner}/{repo}").json()

    def get_languages(self, owner: str, repo: str) -> Dict[str, int]:
        return self._request(f"{API_ROOT}/repos/{owner}/{repo}/languages").json()

    def get_commits(
        self,
        owner: str,
        repo: str,
        max_commits: int = 500,
        since: Optional[str] = None,
        progress: Optional[ProgressCallback] = None,
    ) -> List[Dict[str, Any]]:
        """Fetch up to ``max_commits`` commits, newest first, following pagination."""
        params: Optional[Dict[str, Any]] = {"per_page": 100}
        if since:
            params["since"] = since
        url: Optional[str] = f"{API_ROOT}/repos/{owner}/{repo}/commits"
        commits: List[Dict[str, Any]] = []
        page = 0
        while url and len(commits) < max_commits:
            page += 1
            resp = self._request(url, params=params)
            batch = resp.json()
            if not isinstance(batch, list):
                raise GitHubAPIError("Unexpected response format for commits.")
            commits.extend(batch)
            if progress:
                progress(f"Downloaded page {page} ({len(commits)} commits)")
            url = resp.links.get("next", {}).get("url")
            params = None  # the 'next' URL already contains the query string
        return commits[:max_commits]
