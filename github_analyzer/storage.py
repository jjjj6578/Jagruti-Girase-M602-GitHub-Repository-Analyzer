"""File handling: JSON cache, user settings and favourite repositories.

All writes are *atomic*: data is written to a temporary file in the same
folder and then moved over the target with :func:`os.replace`. A crash or a
full disk therefore never leaves a half-written, corrupt JSON file behind.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .exceptions import StorageError


def atomic_write_json(path: Path, data: Any) -> None:
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp_", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False, default=str)
        os.replace(tmp, path)
    except OSError as exc:
        raise StorageError(f"Could not write {path.name}: {exc.strerror or exc}") from exc


def read_json(path: Path, default: Any = None) -> Any:
    """Read JSON; return ``default`` if the file is missing, raise if corrupt."""
    path = Path(path)
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except json.JSONDecodeError as exc:
        raise StorageError(f"{path.name} is corrupt (line {exc.lineno}). Delete it to reset.") from exc
    except OSError as exc:
        raise StorageError(f"Could not read {path.name}: {exc.strerror or exc}") from exc


class CacheManager:
    """Stores raw API responses per repository with a time-to-live.

    Caching cuts API calls (important with the 60 requests/hour anonymous
    limit) and lets the app work offline on previously analysed repositories.
    """

    def __init__(self, cache_dir: Path, ttl_seconds: int = 3600) -> None:
        self.cache_dir = Path(cache_dir)
        self.ttl = ttl_seconds

    def _path(self, owner: str, repo: str) -> Path:
        return self.cache_dir / f"{owner}__{repo}.json".lower()

    def load(self, owner: str, repo: str, allow_stale: bool = False) -> Optional[Dict[str, Any]]:
        try:
            payload = read_json(self._path(owner, repo))
        except StorageError:
            return None  # a corrupt cache entry is treated as a cache miss
        if not isinstance(payload, dict) or "saved_at" not in payload:
            return None
        if not allow_stale and time.time() - payload["saved_at"] > self.ttl:
            return None
        return payload

    def save(self, owner: str, repo: str, repo_json: Dict, commits_json: List, languages: Dict,
             requested: int = 0) -> None:
        atomic_write_json(
            self._path(owner, repo),
            {"saved_at": time.time(), "requested": requested, "repo": repo_json,
             "commits": commits_json, "languages": languages},
        )

    def clear(self) -> int:
        removed = 0
        if self.cache_dir.exists():
            for f in self.cache_dir.glob("*.json"):
                try:
                    f.unlink()
                    removed += 1
                except OSError:
                    pass
        return removed


class SettingsManager:
    """Persists user preferences and favourite repositories in ``settings.json``."""

    DEFAULTS: Dict[str, Any] = {
        "max_commits": 500,
        "cache_ttl_minutes": 60,
        "favourites": ["psf/requests", "pallets/flask"],
        "last_repo": "psf/requests",
    }

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.data: Dict[str, Any] = dict(self.DEFAULTS)
        try:
            stored = read_json(self.path, default={})
            if isinstance(stored, dict):
                self.data.update(stored)
        except StorageError:
            pass  # fall back to defaults; the file is rewritten on next save

    def get(self, key: str) -> Any:
        return self.data.get(key, self.DEFAULTS.get(key))

    def set(self, key: str, value: Any) -> None:
        self.data[key] = value
        self.save()

    def add_favourite(self, slug: str) -> None:
        favs: List[str] = list(self.get("favourites") or [])
        if slug not in favs:
            favs.append(slug)
            self.set("favourites", favs)

    def remove_favourite(self, slug: str) -> None:
        favs = [f for f in (self.get("favourites") or []) if f != slug]
        self.set("favourites", favs)

    def save(self) -> None:
        atomic_write_json(self.path, self.data)
