"""Commit-history analysis and regex filtering.

Kept free of any network or GUI code so that every function can be unit
tested with plain lists of :class:`Commit` objects.
"""

from __future__ import annotations

import re
from collections import Counter, OrderedDict
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional

from .exceptions import InvalidPatternError
from .models import AnalysisResult, Commit, ContributorStats, RepoInfo

# --- Commit categorisation ---------------------------------------------------
# 1) Conventional Commits prefix, e.g. "fix(auth)!: handle expired token".
CONVENTIONAL_RE = re.compile(
    r"^(?P<type>feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)"
    r"(?:\([\w\-./ ]+\))?!?:\s",
    re.IGNORECASE,
)
# 2) Keyword fall-back for projects that do not follow the convention.
#    Order matters: the first matching rule wins.
KEYWORD_RULES = OrderedDict(
    [
        ("merge", re.compile(r"^merge\b", re.IGNORECASE)),
        ("revert", re.compile(r"^revert\b", re.IGNORECASE)),
        ("fix", re.compile(r"\b(fix(e[sd])?|bug|patch|resolve[sd]?|error|crash|issue)\b", re.IGNORECASE)),
        ("test", re.compile(r"\b(tests?|pytest|coverage|unittest)\b", re.IGNORECASE)),
        ("docs", re.compile(r"\b(docs?|documentation|readme|typo|changelog|docstring)\b", re.IGNORECASE)),
        ("feat", re.compile(r"\b(add(s|ed)?|implement(s|ed)?|introduce[sd]?|support|new|feature)\b", re.IGNORECASE)),
        ("refactor", re.compile(r"\b(refactor\w*|clean\s?up|simplif\w+|rename[sd]?|move[sd]?|remove[sd]?|drop(s|ped)?)\b", re.IGNORECASE)),
        ("build", re.compile(r"\b(bump|deps?|dependenc\w+|requirements|release|version|ci|workflow|actions?)\b", re.IGNORECASE)),
        ("chore", re.compile(r"\b(update[sd]?|improve[sd]?|tweak\w*|format\w*|lint\w*|style|typing|types?)\b", re.IGNORECASE)),
    ]
)
ISSUE_REF_RE = re.compile(r"(?:(?<![\w/])#|\bGH-)(\d+)\b")

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def identity_key(name: str) -> str:
    """Normalise an author identity so trivial variants are merged
    (e.g. 'Kenneth Reitz' and '☿ Kenneth Reitz', or different letter case)."""
    cleaned = re.sub(r"[^\w\s\[\]-]", "", name or "", flags=re.UNICODE)
    return re.sub(r"\s+", " ", cleaned).strip().casefold() or (name or "unknown")


def categorise(message: str) -> str:
    """Return a category label for a commit message's subject line."""
    title = (message or "").splitlines()[0] if message else ""
    m = CONVENTIONAL_RE.match(title)
    if m:
        return m.group("type").lower()
    for label, pattern in KEYWORD_RULES.items():
        if pattern.search(title):
            return label
    return "other"


def issue_references(message: str) -> List[int]:
    """All issue/PR numbers referenced as ``#123`` or ``GH-123``."""
    return [int(n) for n in ISSUE_REF_RE.findall(message or "")]


class CommitFilter:
    """Filters commits by a user-supplied regex plus optional author/date limits."""

    FIELDS = ("message", "author", "sha")

    def __init__(
        self,
        pattern: str = "",
        field: str = "message",
        ignore_case: bool = True,
        author: str = "",
        start: Optional[datetime] = None,
        end: Optional[datetime] = None,
        exclude_merges: bool = False,
    ) -> None:
        if field not in self.FIELDS:
            raise ValueError(f"field must be one of {self.FIELDS}")
        self.field = field
        self.author = author.strip().lower()
        self.start, self.end = start, end
        self.exclude_merges = exclude_merges
        flags = re.IGNORECASE if ignore_case else 0
        try:
            self.regex = re.compile(pattern, flags) if pattern else None
        except re.error as exc:
            # Turn the low-level error into a friendly message with the position.
            pos = f" at position {exc.pos}" if exc.pos is not None else ""
            raise InvalidPatternError(f"Invalid regular expression{pos}: {exc.msg}") from exc

    def _text(self, c: Commit) -> str:
        if self.field == "author":
            return f"{c.author_login} {c.author_name} {c.author_email}"
        if self.field == "sha":
            return c.sha
        return c.message

    def matches(self, c: Commit) -> bool:
        if self.exclude_merges and c.is_merge:
            return False
        if self.author and self.author not in c.identity.lower() and self.author not in c.author_name.lower():
            return False
        if self.start and c.date < self.start:
            return False
        if self.end and c.date > self.end:
            return False
        return bool(self.regex.search(self._text(c))) if self.regex else True

    def apply(self, commits: Iterable[Commit]) -> List[Commit]:
        return [c for c in commits if self.matches(c)]


class CommitAnalyzer:
    """Computes statistics for a list of commits."""

    def __init__(self, commits: List[Commit]) -> None:
        # Newest first, matching the order GitHub returns.
        self.commits = sorted(commits, key=lambda c: c.date, reverse=True)

    def contributors(self) -> List[ContributorStats]:
        stats: Dict[str, ContributorStats] = {}
        # Iterate oldest-first so the display name is the earliest spelling seen.
        for c in reversed(self.commits):
            stats.setdefault(identity_key(c.identity), ContributorStats(c.identity)).register(c)
        total = len(self.commits) or 1
        for s in stats.values():
            s.share = s.commits / total
        return sorted(stats.values(), key=lambda s: s.commits, reverse=True)

    def weekly_activity(self) -> Dict[str, int]:
        """Commits per ISO week (Monday start), including empty weeks."""
        if not self.commits:
            return {}
        counts = Counter((c.date - timedelta(days=c.date.weekday())).date() for c in self.commits)
        first, last = min(counts), max(counts)
        result: Dict[str, int] = {}
        week = first
        while week <= last:
            result[week.isoformat()] = counts.get(week, 0)
            week += timedelta(days=7)
        return result

    def weekday_hour_matrix(self) -> List[List[int]]:
        """7x24 matrix of commit counts (UTC) for the punch-card heatmap."""
        grid = [[0] * 24 for _ in range(7)]
        for c in self.commits:
            grid[c.date.weekday()][c.date.hour] += 1
        return grid

    def categories(self) -> Dict[str, int]:
        return dict(Counter(categorise(c.message) for c in self.commits).most_common())

    def bus_factor(self, threshold: float = 0.5) -> int:
        """Smallest number of contributors who together authored > ``threshold``
        of the commits. A simple commit-count heuristic: low values flag
        knowledge concentrated in few people."""
        running, n = 0.0, 0
        for s in self.contributors():
            running += s.share
            n += 1
            if running > threshold:
                return n
        return n

    def merge_ratio(self) -> float:
        return sum(c.is_merge for c in self.commits) / len(self.commits) if self.commits else 0.0

    def issue_reference_ratio(self) -> float:
        if not self.commits:
            return 0.0
        return sum(bool(issue_references(c.message)) for c in self.commits) / len(self.commits)

    def build_result(self, repo: RepoInfo, languages: Dict[str, int], source: str) -> AnalysisResult:
        return AnalysisResult(
            repo=repo,
            commits=self.commits,
            contributors=self.contributors(),
            weekly_activity=self.weekly_activity(),
            weekday_hour=self.weekday_hour_matrix(),
            categories=self.categories(),
            bus_factor=self.bus_factor(),
            merge_ratio=self.merge_ratio(),
            issue_reference_ratio=self.issue_reference_ratio(),
            languages=languages or {},
            source=source,
        )

