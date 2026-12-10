"""Tkinter graphical user interface.

Network calls run on a background thread so the window never freezes; the
worker posts messages to a :class:`queue.Queue` which the Tk main loop polls
with ``after()`` (Tkinter widgets must only be touched from the main thread).
"""

from __future__ import annotations

import queue
import threading
import webbrowser
from pathlib import Path
from tkinter import BooleanVar, IntVar, StringVar, TclError, Tk, filedialog, messagebox, ttk
from typing import List, Optional

import matplotlib

matplotlib.use("TkAgg")
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg  # noqa: E402

from .charts import ChartBuilder  # noqa: E402
from .exceptions import AnalyzerError  # noqa: E402
from .analyzer import CommitFilter, categorise  # noqa: E402
from .models import AnalysisResult, Commit  # noqa: E402
from .reports import ReportExporter  # noqa: E402
from .service import RepositoryService  # noqa: E402
from .storage import SettingsManager  # noqa: E402


class AnalyzerApp:
    CHARTS = {
        "Commits per week": "weekly_activity",
        "Top contributors": "top_contributors",
        "Commit types": "categories",
        "Weekday x hour heatmap": "punch_card",
    }

    def __init__(self, root: Tk, service: RepositoryService, settings: SettingsManager, export_dir: Path):
        self.root = root
        self.service = service
        self.settings = settings
        self.export_dir = export_dir
        self.result: Optional[AnalysisResult] = None
        self.filtered: List[Commit] = []
        self.queue: "queue.Queue[tuple]" = queue.Queue()
        self.busy = False

        root.title("GitHub Repository Analyzer")
        root.geometry("1240x800")
        root.minsize(900, 600)
        style = ttk.Style(root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("Metric.TLabel", font=("Helvetica", 18, "bold"), foreground="#0072B2")
        style.configure("Caption.TLabel", foreground="#555555")
        style.configure("Treeview", rowheight=22)
        style.configure("TButton", padding=(8, 3))

        # The status bar is packed first so the expanding notebook cannot push it off-screen.
        self.status = StringVar(value=self._token_status())
        ttk.Label(root, textvariable=self.status, anchor="w", relief="sunken", padding=(6, 2)).pack(fill="x", side="bottom")
        self._build_toolbar()
        self._build_tabs()
        root.after(100, self._poll_queue)

    # ---------------------------------------------------------------- layout
    def _build_toolbar(self) -> None:
        bar = ttk.Frame(self.root, padding=8)
        bar.pack(fill="x")
        ttk.Label(bar, text="Repository:").pack(side="left")
        self.repo_var = StringVar(value=self.settings.get("last_repo"))
        self.repo_box = ttk.Combobox(bar, textvariable=self.repo_var, width=36, values=self.settings.get("favourites"))
        self.repo_box.pack(side="left", padx=4)
        self.repo_box.bind("<Return>", lambda _e: self.start_analysis())
        ttk.Label(bar, text="Max commits:").pack(side="left", padx=(10, 0))
        self.max_var = IntVar(value=int(self.settings.get("max_commits")))
        ttk.Spinbox(bar, from_=50, to=5000, increment=50, textvariable=self.max_var, width=6).pack(side="left", padx=4)
        self.cache_var = BooleanVar(value=True)
        ttk.Checkbutton(bar, text="Use cache", variable=self.cache_var).pack(side="left", padx=6)
        self.analyse_btn = ttk.Button(bar, text="Analyse", command=self.start_analysis)
        self.analyse_btn.pack(side="left", padx=4)
        ttk.Button(bar, text="★ Favourite", command=self.toggle_favourite).pack(side="left", padx=4)
        ttk.Button(bar, text="Offline sample", command=self.load_sample).pack(side="left", padx=4)
        self.progress = ttk.Progressbar(bar, mode="indeterminate", length=120)
        self.progress.pack(side="right")

    def _build_tabs(self) -> None:
        self.nb = ttk.Notebook(self.root)
        self.nb.pack(fill="both", expand=True, padx=8, pady=(0, 6))
        self.tab_overview = ttk.Frame(self.nb, padding=10)
        self.tab_commits = ttk.Frame(self.nb, padding=6)
        self.tab_contrib = ttk.Frame(self.nb, padding=6)
        self.tab_charts = ttk.Frame(self.nb, padding=6)
        self.tab_export = ttk.Frame(self.nb, padding=10)
        for frame, label in [(self.tab_overview, "Overview"), (self.tab_commits, "Commits & regex filter"),
                             (self.tab_contrib, "Contributors"), (self.tab_charts, "Charts"),
                             (self.tab_export, "Export")]:
            self.nb.add(frame, text=label)
        self._build_overview()
        self._build_commits()
        self._build_contributors()
        self._build_charts()
        self._build_export()

    def _build_overview(self) -> None:
        self.title_var = StringVar(value="No repository analysed yet")
        ttk.Label(self.tab_overview, textvariable=self.title_var, font=("Helvetica", 16, "bold")).pack(anchor="w")
        self.desc_var = StringVar(value="Type owner/repo (e.g. psf/requests) and press Analyse, or load the offline sample.")
        ttk.Label(self.tab_overview, textvariable=self.desc_var, wraplength=1000, style="Caption.TLabel").pack(anchor="w", pady=(2, 10))
        grid = ttk.Frame(self.tab_overview)
        grid.pack(fill="x")
        self.metric_vars = {}
        names = ["Stars", "Forks", "Open issues", "Commits analysed", "Contributors", "Bus factor",
                 "Merge commits", "Commits citing issues"]
        for i, name in enumerate(names):
            card = ttk.LabelFrame(grid, text=name, padding=8)
            card.grid(row=i // 4, column=i % 4, sticky="nsew", padx=5, pady=5)
            var = StringVar(value="–")
            ttk.Label(card, textvariable=var, style="Metric.TLabel").pack(anchor="w")
            self.metric_vars[name] = var
        for col in range(4):
            grid.columnconfigure(col, weight=1)
        self.extra_var = StringVar(value="")
        ttk.Label(self.tab_overview, textvariable=self.extra_var, justify="left").pack(anchor="w", pady=10)
        self.overview_chart = ttk.Frame(self.tab_overview)
        self.overview_chart.pack(fill="both", expand=True)

    def _build_commits(self) -> None:
        f = ttk.Frame(self.tab_commits)
        f.pack(fill="x", pady=(0, 6))
        ttk.Label(f, text="Regex:").grid(row=0, column=0, sticky="w")
        self.pattern_var = StringVar()
        e = ttk.Entry(f, textvariable=self.pattern_var, width=34)
        e.grid(row=0, column=1, padx=4)
        e.bind("<Return>", lambda _e: self.apply_filter())
        ttk.Label(f, text="in").grid(row=0, column=2)
        self.field_var = StringVar(value="message")
        ttk.Combobox(f, textvariable=self.field_var, values=CommitFilter.FIELDS, width=9, state="readonly").grid(row=0, column=3, padx=4)
        ttk.Label(f, text="Author contains:").grid(row=0, column=4, padx=(10, 0))
        self.author_var = StringVar()
        ttk.Entry(f, textvariable=self.author_var, width=16).grid(row=0, column=5, padx=4)
        self.icase_var = BooleanVar(value=True)
        ttk.Checkbutton(f, text="Ignore case", variable=self.icase_var).grid(row=0, column=6, padx=4)
        self.nomerge_var = BooleanVar(value=False)
        ttk.Checkbutton(f, text="Hide merges", variable=self.nomerge_var).grid(row=0, column=7, padx=4)
        presets = ttk.Frame(self.tab_commits)
        presets.pack(fill="x", pady=(0, 6))
        ttk.Button(presets, text="Apply filter", command=self.apply_filter).pack(side="left", padx=(0, 4))
        ttk.Button(presets, text="Clear", command=self.clear_filter).pack(side="left", padx=(0, 14))
        ttk.Label(presets, text="Presets:", style="Caption.TLabel").pack(side="left")
        for label, pat in [("Bug fixes", r"\b(fix|bug|patch)\w*"), ("Issue refs #123", r"(?<![\w/])#\d+"),
                           ("Conventional commits", r"^(feat|fix|docs|refactor|test|chore)(\(.+\))?!?:"),
                           ("Security", r"\b(security|cve-\d{4}-\d+|vulnerab\w*)\b"), ("Docs", r"\b(docs?|readme|typo)\b")]:
            ttk.Button(presets, text=label, command=lambda p=pat: self._preset(p)).pack(side="left", padx=2)
        self.match_var = StringVar(value="")
        ttk.Label(presets, textvariable=self.match_var, style="Caption.TLabel").pack(side="right")

        cols = ("date", "sha", "author", "type", "title")
        self.commit_tree = self._tree(self.tab_commits, cols, (140, 70, 140, 70, 640))
        self.commit_tree.bind("<Double-1>", self._open_commit)

    def _build_contributors(self) -> None:
        pane = ttk.PanedWindow(self.tab_contrib, orient="horizontal")
        pane.pack(fill="both", expand=True)
        left = ttk.Frame(pane)
        self.contrib_tree = self._tree(left, ("identity", "commits", "share", "first", "last"), (150, 70, 60, 95, 95))
        self.contrib_chart = ttk.Frame(pane)
        pane.add(left, weight=1)
        pane.add(self.contrib_chart, weight=2)

    def _build_charts(self) -> None:
        top = ttk.Frame(self.tab_charts)
        top.pack(fill="x")
        ttk.Label(top, text="Chart:").pack(side="left")
        self.chart_var = StringVar(value=list(self.CHARTS)[0])
        cb = ttk.Combobox(top, textvariable=self.chart_var, values=list(self.CHARTS), state="readonly", width=28)
        cb.pack(side="left", padx=4)
        cb.bind("<<ComboboxSelected>>", lambda _e: self.draw_selected_chart())
        self.chart_area = ttk.Frame(self.tab_charts)
        self.chart_area.pack(fill="both", expand=True, pady=6)

    def _build_export(self) -> None:
        ttk.Label(self.tab_export, text="Export the current analysis", font=("Helvetica", 14, "bold")).pack(anchor="w")
        ttk.Label(self.tab_export, style="Caption.TLabel", justify="left", text=(
            "Creates a time-stamped folder containing:\n"
            "  • commits.csv (and commits_filtered.csv if a regex filter is active)\n"
            "  • contributors.csv\n  • summary.json\n  • four PNG charts\n  • report.md (Markdown report linking the charts)"
        )).pack(anchor="w", pady=8)
        row = ttk.Frame(self.tab_export)
        row.pack(anchor="w")
        self.export_var = StringVar(value=str(self.export_dir))
        ttk.Entry(row, textvariable=self.export_var, width=60).pack(side="left")
        ttk.Button(row, text="Browse…", command=self._choose_dir).pack(side="left", padx=4)
        ttk.Button(self.tab_export, text="Export report", command=self.export).pack(anchor="w", pady=10)
        ttk.Button(self.tab_export, text="Clear API cache", command=self.clear_cache).pack(anchor="w")
        self.export_result = StringVar()
        ttk.Label(self.tab_export, textvariable=self.export_result, foreground="#009E73").pack(anchor="w", pady=8)

    @staticmethod
    def _tree(parent, cols, widths) -> ttk.Treeview:
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(frame, columns=cols, show="headings")
        for c, w in zip(cols, widths):
            tree.heading(c, text=c.title())
            tree.column(c, width=w, anchor="w", stretch=(c == cols[-1] or c == "title"))
        sb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        return tree

    # ------------------------------------------------------------ behaviour
    def _token_status(self) -> str:
        if self.service.client.token:
            return "Ready — authenticated with GITHUB_TOKEN (5,000 requests/hour)."
        return "Ready — anonymous mode (60 requests/hour). Set GITHUB_TOKEN for a higher limit."

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.analyse_btn.configure(state="disabled" if busy else "normal")
        if busy:
            self.progress.start(12)
        else:
            self.progress.stop()

    def start_analysis(self) -> None:
        if self.busy:
            return
        repo_text = self.repo_var.get().strip()
        try:
            max_commits = int(self.max_var.get())
            if not 1 <= max_commits <= 5000:
                raise ValueError
        except (ValueError, TclError):
            messagebox.showerror("Invalid input", "Max commits must be a whole number between 1 and 5000.")
            return
        self._set_busy(True)
        self.status.set(f"Analysing {repo_text}…")
        threading.Thread(target=self._worker, args=(repo_text, max_commits, self.cache_var.get()), daemon=True).start()

    def _worker(self, repo_text: str, max_commits: int, use_cache: bool) -> None:
        try:
            result = self.service.analyse(repo_text, max_commits, use_cache,
                                          progress=lambda m: self.queue.put(("progress", m)))
            self.queue.put(("done", result, self.service.last_warning))
        except AnalyzerError as exc:
            self.queue.put(("error", str(exc)))
        except Exception as exc:  # unexpected bug: still report it instead of a silent dead thread
            self.queue.put(("error", f"Unexpected error: {exc!r}"))

    def _poll_queue(self) -> None:
        try:
            while True:
                msg = self.queue.get_nowait()
                if msg[0] == "progress":
                    self.status.set(msg[1])
                elif msg[0] == "done":
                    self._set_busy(False)
                    self.show_result(msg[1])
                    if msg[2]:
                        messagebox.showwarning("Note", msg[2])
                elif msg[0] == "error":
                    self._set_busy(False)
                    self.status.set("Error: " + msg[1])
                    messagebox.showerror("Analysis failed", msg[1])
        except queue.Empty:
            pass
        self.root.after(100, self._poll_queue)

    def load_sample(self) -> None:
        try:
            self.show_result(self.service.load_sample())
        except AnalyzerError as exc:
            messagebox.showerror("Sample unavailable", str(exc))

    def toggle_favourite(self) -> None:
        slug = self.repo_var.get().strip()
        if not slug:
            return
        try:
            favs = self.settings.get("favourites") or []
            if slug in favs:
                self.settings.remove_favourite(slug)
                self.status.set(f"Removed {slug} from favourites")
            else:
                self.settings.add_favourite(slug)
                self.status.set(f"Saved {slug} to favourites")
            self.repo_box.configure(values=self.settings.get("favourites"))
        except AnalyzerError as exc:
            messagebox.showerror("Could not save", str(exc))

    def show_result(self, result: AnalysisResult) -> None:
        self.result = result
        r = result
        src = {"api": "live GitHub API", "cache": "local cache", "sample": "bundled offline sample"}[r.source]
        self.title_var.set(f"{r.repo.full_name}  ·  {r.repo.language or 'n/a'}  ·  {r.repo.license_name or 'no licence'}")
        self.desc_var.set(r.repo.description or "(no description)")
        dates = [c.date for c in r.commits]
        values = {
            "Stars": f"{r.repo.stars:,}", "Forks": f"{r.repo.forks:,}", "Open issues": f"{r.repo.open_issues:,}",
            "Commits analysed": f"{len(r.commits):,}", "Contributors": f"{len(r.contributors):,}",
            "Bus factor": str(r.bus_factor), "Merge commits": f"{r.merge_ratio:.0%}",
            "Commits citing issues": f"{r.issue_reference_ratio:.0%}",
        }
        if r.source == "sample":  # git history has no star/fork/issue counts
            for k in ("Stars", "Forks", "Open issues"):
                values[k] = "n/a"
        for k, v in values.items():
            self.metric_vars[k].set(v)
        langs = sorted(r.languages.items(), key=lambda kv: kv[1], reverse=True)
        total = sum(r.languages.values()) or 1
        lang_txt = ", ".join(f"{k} {v / total:.0%}" for k, v in langs[:5]) or "n/a"
        self.extra_var.set(
            f"Period analysed: {min(dates):%d %b %Y} – {max(dates):%d %b %Y}   |   Languages: {lang_txt}   |   Source: {src}"
        )
        self._embed(self.overview_chart, ChartBuilder(r).weekly_activity())
        self.filtered = list(r.commits)
        self._fill_commits(self.filtered)
        self.contrib_tree.delete(*self.contrib_tree.get_children())
        for s in r.contributors:
            self.contrib_tree.insert("", "end", values=(s.identity, s.commits, f"{s.share:.1%}",
                                                        f"{s.first_commit:%Y-%m-%d}", f"{s.last_commit:%Y-%m-%d}"))
        self._embed(self.contrib_chart, ChartBuilder(r).top_contributors(n=12))
        self.draw_selected_chart()
        self.repo_var.set(r.repo.full_name)
        try:
            self.settings.set("last_repo", r.repo.full_name)
            self.settings.set("max_commits", int(self.max_var.get()))
        except (AnalyzerError, ValueError):
            pass
        self.status.set(f"Loaded {len(r.commits)} commits for {r.repo.full_name} from {src}.")

    def _fill_commits(self, commits: List[Commit]) -> None:
        self.commit_tree.delete(*self.commit_tree.get_children())
        for c in commits:
            self.commit_tree.insert("", "end", iid=c.sha, values=(
                f"{c.date:%Y-%m-%d %H:%M}", c.short_sha, c.identity, categorise(c.message), c.title))
        total = len(self.result.commits) if self.result else 0
        self.match_var.set(f"{len(commits)} of {total} commits shown")

    def _preset(self, pattern: str) -> None:
        self.pattern_var.set(pattern)
        self.field_var.set("message")
        self.apply_filter()

    def apply_filter(self) -> None:
        if not self.result:
            return
        try:
            flt = CommitFilter(self.pattern_var.get(), self.field_var.get(), self.icase_var.get(),
                               self.author_var.get(), exclude_merges=self.nomerge_var.get())
        except AnalyzerError as exc:
            messagebox.showerror("Invalid regular expression", str(exc))
            return
        self.filtered = flt.apply(self.result.commits)
        self._fill_commits(self.filtered)

    def clear_filter(self) -> None:
        self.pattern_var.set("")
        self.author_var.set("")
        self.nomerge_var.set(False)
        if self.result:
            self.filtered = list(self.result.commits)
            self._fill_commits(self.filtered)

    def _open_commit(self, _event) -> None:
        sel = self.commit_tree.selection()
        if sel and self.result:
            commit = next((c for c in self.result.commits if c.sha == sel[0]), None)
            if commit and commit.html_url:
                webbrowser.open(commit.html_url)

    def draw_selected_chart(self) -> None:
        if not self.result:
            return
        method = getattr(ChartBuilder(self.result), self.CHARTS[self.chart_var.get()])
        self._embed(self.chart_area, method())

    @staticmethod
    def _embed(container, fig) -> None:
        for child in container.winfo_children():
            child.destroy()
        canvas = FigureCanvasTkAgg(fig, master=container)
        canvas.draw()
        canvas.get_tk_widget().pack(fill="both", expand=True)

    def _choose_dir(self) -> None:
        d = filedialog.askdirectory(initialdir=self.export_var.get())
        if d:
            self.export_var.set(d)

    def export(self) -> None:
        if not self.result:
            messagebox.showinfo("Nothing to export", "Analyse a repository first.")
            return
        try:
            out = ReportExporter(self.result, Path(self.export_var.get())).export_all(self.filtered)
        except AnalyzerError as exc:
            messagebox.showerror("Export failed", str(exc))
            return
        self.export_result.set(f"Saved to {out}")
        self.status.set(f"Report exported to {out}")

    def clear_cache(self) -> None:
        n = self.service.cache.clear()
        self.status.set(f"Removed {n} cached repositories.")


def run_gui(service: RepositoryService, settings: SettingsManager, export_dir: Path) -> None:
    root = Tk()
    AnalyzerApp(root, service, settings, export_dir)
    root.mainloop()
