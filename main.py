"""Entry point.

    python main.py                         # open the GUI
    python main.py psf/requests --cli      # headless analysis printed to the terminal
    python main.py psf/requests --cli --filter "\\bfix" --export reports
    python main.py --sample --cli          # offline demo data, no network needed
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from github_analyzer.analyzer import CommitFilter
from github_analyzer.api_client import GitHubClient
from github_analyzer.exceptions import AnalyzerError
from github_analyzer.reports import ReportExporter
from github_analyzer.service import RepositoryService
from github_analyzer.storage import CacheManager, SettingsManager

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"


def build_service(settings: SettingsManager) -> RepositoryService:
    ttl = int(settings.get("cache_ttl_minutes")) * 60
    return RepositoryService(GitHubClient(), CacheManager(DATA_DIR / "cache", ttl_seconds=ttl))


def run_cli(args: argparse.Namespace, service: RepositoryService) -> int:
    try:
        if args.sample:
            result = service.load_sample()
        else:
            result = service.analyse(args.repo, args.max, use_cache=not args.no_cache,
                                     progress=lambda m: print("  ..", m))
        if service.last_warning:
            print("WARNING:", service.last_warning)
        flt = CommitFilter(args.filter or "", exclude_merges=args.no_merges)
        filtered = flt.apply(result.commits)
    except AnalyzerError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    r = result
    popularity = "stars/forks n/a offline" if r.source == "sample" else f"★{r.repo.stars:,}  forks {r.repo.forks:,}"
    print(f"\n{r.repo.full_name}  ({r.source})  {popularity}")
    print(f"Commits analysed: {len(r.commits)} | contributors: {len(r.contributors)} | bus factor: {r.bus_factor}")
    print(f"Merge commits: {r.merge_ratio:.1%} | commits citing an issue/PR: {r.issue_reference_ratio:.1%}")
    print("Categories:", ", ".join(f"{k}={v}" for k, v in r.categories.items()))
    print("Top contributors:")
    for s in r.contributors[:5]:
        print(f"   {s.identity:<24} {s.commits:>5}  {s.share:6.1%}")
    if args.filter:
        print(f"\nRegex /{args.filter}/ matched {len(filtered)} commits; first 10:")
        for c in filtered[:10]:
            print(f"   {c.date:%Y-%m-%d} {c.short_sha} {c.title[:80]}")
    if args.export:
        try:
            out = ReportExporter(r, Path(args.export)).export_all(filtered)
            print(f"\nReport written to {out}")
        except AnalyzerError as exc:
            print(f"Export failed: {exc}", file=sys.stderr)
            return 1
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Analyse a GitHub repository's commit history.")
    p.add_argument("repo", nargs="?", help="owner/repo or https://github.com/owner/repo")
    p.add_argument("--cli", action="store_true", help="run in the terminal instead of the GUI")
    p.add_argument("--max", type=int, default=500, help="maximum commits to fetch (default 500)")
    p.add_argument("--filter", help="regular expression applied to commit messages")
    p.add_argument("--no-merges", action="store_true", help="exclude merge commits from the filter")
    p.add_argument("--export", metavar="DIR", help="write CSV/JSON/PNG/Markdown report to DIR")
    p.add_argument("--no-cache", action="store_true", help="always call the API")
    p.add_argument("--sample", action="store_true", help="use the bundled offline sample")
    args = p.parse_args(argv)

    settings = SettingsManager(DATA_DIR / "settings.json")
    service = build_service(settings)

    if args.cli:
        if not args.repo and not args.sample:
            p.error("give a repository (owner/repo) or --sample")
        if not 1 <= args.max <= 5000:
            p.error("--max must be between 1 and 5000")
        return run_cli(args, service)

    try:
        from github_analyzer.gui import run_gui
    except ImportError as exc:  # e.g. Tkinter not installed on some Linux distros
        print(f"GUI unavailable ({exc}). Install Tkinter (e.g. sudo apt install python3-tk) "
              "or use --cli.", file=sys.stderr)
        return 1
    if args.repo:
        settings.data["last_repo"] = args.repo
    run_gui(service, settings, ROOT / "reports")
    return 0


if __name__ == "__main__":
    sys.exit(main())
