"""Domain models used across the application.

The GitHub REST API returns large, deeply nested JSON documents. Converting
them once into small immutable dataclasses keeps the rest of the code
independent of the API's exact shape and makes the analysis easy to test.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any, Dict, Optional


def parse_github_datetime(value: Optional[str]) -> Optional[datetime]:
    """Parse an ISO-8601 timestamp such as ``2024-05-01T12:30:00Z``.

    Returns ``None`` for missing or malformed values instead of raising, so a
    single bad record never aborts a whole analysis.
    """
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class RepoInfo:
    """Repository-level metadata from ``GET /repos/{owner}/{repo}``."""

    full_name: str
    description: str = ""
    stars: int = 0
    forks: int = 0
    open_issues: int = 0
    watchers: int = 0
    default_branch: str = "main"
    language: str = ""
    created_at: Optional[datetime] = None
    pushed_at: Optional[datetime] = None
    html_url: str = ""
    license_name: str = ""

    @classmethod
    def from_api(cls, data: Dict[str, Any]) -> "RepoInfo":
        licence = data.get("license") or {}
        return cls(
            full_name=data.get("full_name", "unknown/unknown"),
            description=data.get("description") or "",
            stars=int(data.get("stargazers_count") or 0),
            forks=int(data.get("forks_count") or 0),
            open_issues=int(data.get("open_issues_count") or 0),
            watchers=int(data.get("subscribers_count") or data.get("watchers_count") or 0),
            default_branch=data.get("default_branch") or "main",
            language=data.get("language") or "",
            created_at=parse_github_datetime(data.get("created_at")),
            pushed_at=parse_github_datetime(data.get("pushed_at")),
            html_url=data.get("html_url") or "",
            license_name=licence.get("spdx_id") or licence.get("name") or "",
        )


@dataclass(frozen=True)
class Commit:
    """A single commit from ``GET /repos/{owner}/{repo}/commits``."""

    sha: str
    author_name: str
    author_login: str
    author_email: str
    date: datetime
    message: str
    html_url: str = ""
    is_merge: bool = False

    @property
    def short_sha(self) -> str:
        return self.sha[:7]

    @property
    def title(self) -> str:
        """First line of the commit message (the 'subject line')."""
        return self.message.splitlines()[0] if self.message else ""

    @property
    def identity(self) -> str:
        """Best available identity: GitHub login, else the git author name."""
        return self.author_login or self.author_name or "unknown"

    @classmethod
    def from_api(cls, data: Dict[str, Any]) -> Optional["Commit"]:
        """Build a Commit from API JSON; returns ``None`` if essential data is missing."""
        inner = data.get("commit") or {}
        git_author = inner.get("author") or {}
        date = parse_github_datetime(git_author.get("date"))
        sha = data.get("sha")
        if not sha or date is None:
            return None
        gh_author = data.get("author") or {}  # null when email is not linked to an account
        return cls(
            sha=sha,
            author_name=git_author.get("name") or "",
            author_login=gh_author.get("login") or "",
            author_email=git_author.get("email") or "",
            date=date,
            message=inner.get("message") or "",
            html_url=data.get("html_url") or "",
            is_merge=len(data.get("parents") or []) > 1,
        )

    def to_row(self) -> Dict[str, Any]:
        """Flat representation used for CSV export."""
        return {
            "sha": self.sha,
            "date_utc": self.date.isoformat(),
            "author": self.identity,
            "author_name": self.author_name,
            "is_merge": self.is_merge,
            "title": self.title,
            "url": self.html_url,
        }


@dataclass
class ContributorStats:
    """Aggregated activity for one contributor (computed locally)."""

    identity: str
    commits: int = 0
    first_commit: Optional[datetime] = None
    last_commit: Optional[datetime] = None
    share: float = 0.0  # fraction of all commits in the analysed window

    def register(self, commit: Commit) -> None:
        self.commits += 1
        if self.first_commit is None or commit.date < self.first_commit:
            self.first_commit = commit.date
        if self.last_commit is None or commit.date > self.last_commit:
            self.last_commit = commit.date

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["first_commit"] = self.first_commit.isoformat() if self.first_commit else None
        d["last_commit"] = self.last_commit.isoformat() if self.last_commit else None
        d["share"] = round(self.share, 4)
        return d


@dataclass
class AnalysisResult:
    """Everything the GUI, CLI and exporters need, in one object."""

    repo: RepoInfo
    commits: list = field(default_factory=list)
    contributors: list = field(default_factory=list)
    weekly_activity: Dict[str, int] = field(default_factory=dict)
    weekday_hour: list = field(default_factory=list)  # 7 x 24 matrix
    categories: Dict[str, int] = field(default_factory=dict)
    bus_factor: int = 0
    merge_ratio: float = 0.0
    issue_reference_ratio: float = 0.0
    languages: Dict[str, int] = field(default_factory=dict)
    source: str = "api"  # "api", "cache" or "sample"
