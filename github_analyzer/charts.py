"""Matplotlib chart builders.

Charts are created with the object-oriented ``matplotlib.figure.Figure`` API
rather than ``pyplot`` so the same figure can be embedded in Tkinter
(``FigureCanvasTkAgg``) or saved to PNG by the exporter without global state.
"""

from __future__ import annotations

from datetime import date
from typing import Optional

from matplotlib.figure import Figure

from .analyzer import WEEKDAYS
from .models import AnalysisResult

# Colour-blind-safe palette (Okabe-Ito).
PALETTE = ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7", "#56B4E9", "#F0E442", "#999999"]
PRIMARY = PALETTE[0]


class ChartBuilder:
    def __init__(self, result: AnalysisResult) -> None:
        self.r = result

    @staticmethod
    def _figure(width: float = 7.5, height: float = 3.6) -> Figure:
        fig = Figure(figsize=(width, height), dpi=100, layout="constrained")
        return fig

    @staticmethod
    def _style(ax) -> None:
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        ax.grid(axis="y", alpha=0.25)
        ax.set_axisbelow(True)

    def weekly_activity(self, fig: Optional[Figure] = None) -> Figure:
        fig = fig or self._figure()
        ax = fig.add_subplot(111)
        weeks = [date.fromisoformat(k) for k in self.r.weekly_activity]
        counts = list(self.r.weekly_activity.values())
        ax.bar(weeks, counts, width=6, color=PRIMARY)
        # 4-week rolling mean to show the trend under weekly noise
        if len(counts) >= 4:
            rolling = [sum(counts[max(0, i - 3): i + 1]) / len(counts[max(0, i - 3): i + 1]) for i in range(len(counts))]
            ax.plot(weeks, rolling, color=PALETTE[3], linewidth=2, label="4-week average")
            ax.legend(frameon=False, loc="upper left")
        ax.set_title("Commits per week")
        ax.set_ylabel("Commits")
        self._style(ax)
        fig.autofmt_xdate()
        return fig

    def top_contributors(self, n: int = 10, fig: Optional[Figure] = None) -> Figure:
        fig = fig or self._figure()
        ax = fig.add_subplot(111)
        top = self.r.contributors[:n][::-1]
        ax.barh([s.identity for s in top], [s.commits for s in top], color=PRIMARY)
        for i, s in enumerate(top):
            ax.text(s.commits, i, f" {s.commits} ({s.share:.0%})", va="center", fontsize=8)
        ax.set_title(f"Top {len(top)} contributors (bus factor = {self.r.bus_factor})")
        ax.set_xlabel("Commits")
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        ax.margins(x=0.18)
        return fig

    def categories(self, fig: Optional[Figure] = None) -> Figure:
        fig = fig or self._figure()
        ax = fig.add_subplot(111)
        labels = list(self.r.categories)
        values = list(self.r.categories.values())
        colours = [PALETTE[i % len(PALETTE)] for i in range(len(labels))]
        ax.bar(labels, values, color=colours)
        ax.set_title("Commit types (regex classification of subject lines)")
        ax.set_ylabel("Commits")
        self._style(ax)
        return fig

    def punch_card(self, fig: Optional[Figure] = None) -> Figure:
        fig = fig or self._figure(height=3.2)
        ax = fig.add_subplot(111)
        im = ax.imshow(self.r.weekday_hour, aspect="auto", cmap="Blues")
        ax.set_yticks(range(7), WEEKDAYS)
        ax.set_xticks(range(0, 24, 2), [f"{h:02d}" for h in range(0, 24, 2)])
        ax.set_xlabel("Hour of day (UTC)")
        ax.set_title("When commits happen (weekday x hour)")
        fig.colorbar(im, ax=ax, label="Commits", shrink=0.9)
        return fig

    def all_charts(self):
        return {
            "weekly_activity": self.weekly_activity(),
            "top_contributors": self.top_contributors(),
            "commit_categories": self.categories(),
            "punch_card": self.punch_card(),
        }
