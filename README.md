# GitHub Repository Analyzer

A Python 3 desktop application that connects to the **GitHub REST API**, analyses a repository's
commit history, contributors and activity, filters commits with **regular expressions**, and exports
reports (CSV, JSON, Markdown, PNG charts). It has a **Tkinter GUI** and a command-line mode.

![Overview tab](docs/screenshots/01_overview.png)

## Features

| Area | What it does |
|---|---|
| API integration | `GET /repos/{owner}/{repo}`, `/commits` (paginated via the `Link` header), `/languages`; API version header `2022-11-28`; optional `GITHUB_TOKEN` |
| Analysis | commits per week (+4-week average), weekday × hour heatmap, top contributors with share, bus factor, merge ratio, % of commits referencing issues/PRs, commit-type classification |
| Regex | validated repository input, regex commit filter (message / author / SHA, case toggle, hide merges, presets), regex commit classifier, issue-reference extraction |
| GUI | five tabs (Overview, Commits & regex filter, Contributors, Charts, Export), background thread so the window never freezes, favourites drop-down |
| Files | JSON cache with time-to-live, `settings.json` (favourites, last repo), atomic writes; CSV/JSON/Markdown/PNG export |
| Errors | custom exception hierarchy; friendly messages for invalid input, invalid regex, 401/404/409, rate limit (with reset time), network failure (retries + stale-cache fallback), corrupt files |
| Offline | bundled sample (600 real commits of `psf/requests`, built from its public git history) |

## Install and run

```bash
git clone https://github.com/<your-username>/github-repo-analyzer.git
cd github-repo-analyzer
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python main.py                              # GUI
python main.py psf/requests --cli           # terminal summary
python main.py psf/requests --cli --filter "\bfix" --no-merges --export reports
python main.py --sample --cli               # offline demo, no network needed
python -m unittest discover -s tests -v     # 40 unit tests
```

Tkinter ships with the python.org installers for Windows and macOS. On Debian/Ubuntu: `sudo apt install python3-tk`.

### Optional: GitHub token (recommended)

Anonymous requests are limited to 60 per hour; an authenticated token raises this to 5,000.
Create a fine-grained token with **public repository read-only** access, then:

```bash
export GITHUB_TOKEN=github_pat_xxx        # Windows PowerShell: $env:GITHUB_TOKEN="github_pat_xxx"
```

The token is read from the environment only. It is never written to disk or committed.

## Project structure

```
github_analyzer/
  models.py       dataclasses: RepoInfo, Commit, ContributorStats, AnalysisResult
  exceptions.py   AnalyzerError hierarchy
  api_client.py   GitHubClient (pagination, retries, rate limits) + repo-slug regex
  storage.py      atomic JSON I/O, CacheManager, SettingsManager
  analyzer.py     CommitAnalyzer (statistics), CommitFilter (regex), categorise()
  service.py      RepositoryService: cache-first orchestration, offline sample
  charts.py       ChartBuilder (matplotlib Figure API)
  reports.py      ReportExporter (CSV / JSON / Markdown / PNG)
  gui.py          AnalyzerApp (Tkinter + threading + queue)
main.py           entry point (GUI or --cli)
tests/            unittest suite with mocked HTTP
tools/            script that rebuilt the offline sample from git history
data/sample/      offline dataset
docs/screenshots/ GUI screenshots
```

## Example regex filters

| Goal | Pattern |
|---|---|
| Bug-fix commits | `\b(fix|bug|patch)\w*` |
| Commits that reference an issue | `(?<![\w/])#\d+` |
| Conventional Commits | `^(feat|fix|docs|refactor|test|chore)(\(.+\))?!?:` |
| Security-related | `\b(security|cve-\d{4}-\d+|vulnerab\w*)\b` |

## Data source

Live data: GitHub REST API, https://docs.github.com/en/rest (endpoints listed above).
Offline sample: public git history of https://github.com/psf/requests (Apache-2.0). Author e-mail addresses were removed.
