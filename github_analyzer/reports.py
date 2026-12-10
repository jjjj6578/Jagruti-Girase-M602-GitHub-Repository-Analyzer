"""Export analysis results to CSV, JSON, Markdown and PNG files."""

from __future__ import annotations

import csv
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from .charts import ChartBuilder
from .exceptions import StorageError
from .models import AnalysisResult, Commit
from .storage import atomic_write_json


def _safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text)


class ReportExporter:
    def __init__(self, result: AnalysisResult, out_dir: Path) -> None:
        self.r = result
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.out_dir = Path(out_dir) / f"{_safe_name(result.repo.full_name)}_{stamp}"

    def _ensure_dir(self) -> None:
        try:
            self.out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageError(f"Cannot create export folder {self.out_dir}: {exc.strerror}") from exc

    def summary(self) -> Dict:
        r = self.r
        dates = [c.date for c in r.commits]
        return {
            "repository": r.repo.full_name,
            "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "data_source": r.source,
            "stars": r.repo.stars,
            "forks": r.repo.forks,
            "open_issues": r.repo.open_issues,
            "primary_language": r.repo.language,
            "commits_analysed": len(r.commits),
            "period_start": min(dates).isoformat() if dates else None,
            "period_end": max(dates).isoformat() if dates else None,
            "unique_contributors": len(r.contributors),
            "bus_factor": r.bus_factor,
            "merge_commit_ratio": round(r.merge_ratio, 3),
            "issue_reference_ratio": round(r.issue_reference_ratio, 3),
            "commit_categories": r.categories,
            "top_contributors": [s.to_dict() for s in r.contributors[:10]],
            "languages_bytes": r.languages,
        }

    def export_commits_csv(self, commits: Optional[List[Commit]] = None, name: str = "commits.csv") -> Path:
        self._ensure_dir()
        path = self.out_dir / name
        rows = [c.to_row() for c in (commits if commits is not None else self.r.commits)]
        try:
            with path.open("w", newline="", encoding="utf-8") as fh:
                fieldnames = list(rows[0].keys()) if rows else ["sha", "date_utc", "author", "author_name",
                                                                "is_merge", "title", "url"]
                writer = csv.DictWriter(fh, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)
        except OSError as exc:
            raise StorageError(f"Could not write {name}: {exc.strerror}") from exc
        return path

    def export_contributors_csv(self) -> Path:
        self._ensure_dir()
        path = self.out_dir / "contributors.csv"
        try:
            with path.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=["identity", "commits", "share", "first_commit", "last_commit"])
                writer.writeheader()
                for s in self.r.contributors:
                    writer.writerow(s.to_dict())
        except OSError as exc:
            raise StorageError(f"Could not write contributors.csv: {exc.strerror}") from exc
        return path

    def export_summary_json(self) -> Path:
        self._ensure_dir()
        path = self.out_dir / "summary.json"
        atomic_write_json(path, self.summary())
        return path

    def export_markdown(self) -> Path:
        self._ensure_dir()
        s = self.summary()
        lines = [
            f"# Repository report: {s['repository']}",
            "",
            f"Generated {s['generated_utc']} (data source: {s['data_source']})",
            "",
            "| Metric | Value |", "|---|---|",
            f"| Stars / forks / open issues | {s['stars']} / {s['forks']} / {s['open_issues']} |",
            f"| Commits analysed | {s['commits_analysed']} |",
            f"| Period | {(s['period_start'] or '')[:10]} to {(s['period_end'] or '')[:10]} |",
            f"| Unique contributors | {s['unique_contributors']} |",
            f"| Bus factor (>50% of commits) | {s['bus_factor']} |",
            f"| Merge commits | {s['merge_commit_ratio']:.1%} |",
            f"| Commits referencing an issue/PR | {s['issue_reference_ratio']:.1%} |",
            "", "## Commit categories", "",
        ]
        lines += [f"- {k}: {v}" for k, v in s["commit_categories"].items()]
        lines += ["", "## Top contributors", "", "| Contributor | Commits | Share |", "|---|---|---|"]
        lines += [f"| {c['identity']} | {c['commits']} | {c['share']:.1%} |" for c in s["top_contributors"]]
        lines += ["", "## Charts", ""]
        lines += [f"![{n}]({n}.png)" for n in ("weekly_activity", "top_contributors", "commit_categories", "punch_card")]
        path = self.out_dir / "report.md"
        try:
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError as exc:
            raise StorageError(f"Could not write report.md: {exc.strerror}") from exc
        return path

    def export_charts(self) -> List[Path]:
        self._ensure_dir()
        paths = []
        for name, fig in ChartBuilder(self.r).all_charts().items():
            p = self.out_dir / f"{name}.png"
            try:
                fig.savefig(p, dpi=130)
            except OSError as exc:
                raise StorageError(f"Could not save chart {p.name}: {exc.strerror}") from exc
            paths.append(p)
        return paths

    def export_all(self, filtered: Optional[List[Commit]] = None) -> Path:
        self.export_commits_csv()
        if filtered is not None and len(filtered) != len(self.r.commits):
            self.export_commits_csv(filtered, "commits_filtered.csv")
        self.export_contributors_csv()
        self.export_summary_json()
        self.export_charts()
        self.export_markdown()
        return self.out_dir
