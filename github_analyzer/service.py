"""Application service: glues the API client, cache and analyzer together.

The GUI and the CLI both talk only to :class:`RepositoryService`, so the
fetch-or-cache logic lives in exactly one place.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from .analyzer import CommitAnalyzer
from .api_client import GitHubClient, parse_repo_slug
from .exceptions import AnalyzerError, NetworkError, RateLimitError, StorageError
from .models import AnalysisResult, Commit, RepoInfo
from .storage import CacheManager, read_json

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_FILE = PROJECT_ROOT / "data" / "sample" / "psf__requests_sample.json"


class RepositoryService:
    def __init__(self, client: GitHubClient, cache: CacheManager) -> None:
        self.client = client
        self.cache = cache
        self.last_warning: str = ""

    @staticmethod
    def _to_result(repo_json: dict, commits_json: list, languages: dict, source: str) -> AnalysisResult:
        commits = [c for c in (Commit.from_api(d) for d in commits_json) if c is not None]
        if not commits:
            raise AnalyzerError("No usable commits were found for this repository.")
        return CommitAnalyzer(commits).build_result(RepoInfo.from_api(repo_json), languages, source)

    def analyse(
        self,
        repo_text: str,
        max_commits: int = 500,
        use_cache: bool = True,
        progress: Optional[Callable[[str], None]] = None,
    ) -> AnalysisResult:
        """Analyse a repository, preferring a fresh cache entry over the network.

        If the network or rate limit fails, a *stale* cache entry is used as a
        fall-back and ``last_warning`` explains why.
        """
        self.last_warning = ""
        owner, repo = parse_repo_slug(repo_text)
        say = progress or (lambda _msg: None)

        if use_cache:
            cached = self.cache.load(owner, repo)
            # Reuse the cache only if it was fetched with at least this commit limit
            # (or already holds that many commits).
            if cached and max(cached.get("requested", 0), len(cached.get("commits", []))) >= max_commits:
                say("Loaded from local cache")
                return self._to_result(cached["repo"], cached["commits"][:max_commits],
                                       cached.get("languages", {}), "cache")
        try:
            say(f"Fetching {owner}/{repo} metadata...")
            repo_json = self.client.get_repo(owner, repo)
            commits_json = self.client.get_commits(owner, repo, max_commits=max_commits, progress=say)
            try:
                languages = self.client.get_languages(owner, repo)
            except AnalyzerError:
                languages = {}  # optional data: never fail the whole analysis for it
        except (NetworkError, RateLimitError) as exc:
            stale = self.cache.load(owner, repo, allow_stale=True)
            if stale:
                self.last_warning = f"{exc} Showing older cached data instead."
                return self._to_result(stale["repo"], stale["commits"][:max_commits],
                                       stale.get("languages", {}), "cache")
            raise
        try:
            self.cache.save(owner, repo, repo_json, commits_json, languages, requested=max_commits)
        except StorageError as exc:
            self.last_warning = f"Analysis worked but the cache could not be saved: {exc}"
        return self._to_result(repo_json, commits_json, languages, "api")

    def load_sample(self) -> AnalysisResult:
        """Offline demo dataset bundled with the project."""
        data = read_json(SAMPLE_FILE)
        if not data:
            raise StorageError("Sample dataset is missing from data/sample/.")
        return self._to_result(data["repo"], data["commits"], data.get("languages", {}), "sample")
