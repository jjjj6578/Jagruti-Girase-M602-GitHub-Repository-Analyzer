import unittest
from datetime import datetime, timezone

from github_analyzer.analyzer import CommitAnalyzer, CommitFilter, categorise, identity_key, issue_references
from github_analyzer.exceptions import InvalidPatternError
from github_analyzer.models import Commit


def make(sha, who, day, msg, hour=12, merge=False):
    return Commit(sha=sha * 8, author_name=who, author_login=who.lower(), author_email="",
                  date=datetime(2025, 3, day, hour, tzinfo=timezone.utc), message=msg, is_merge=merge)


COMMITS = [
    make("a", "Alice", 3, "fix(auth): handle expired token (#12)"),
    make("b", "Alice", 4, "feat: add CSV export"),
    make("c", "Bob", 5, "Update README typo"),
    make("d", "Alice", 12, "Merge pull request #15 from bob/docs", merge=True),
    make("e", "Carol", 20, "Refactor client retries", hour=23),
]


class CategoriseTests(unittest.TestCase):
    def test_conventional_prefix_wins(self):
        self.assertEqual(categorise("fix(auth): handle expired token"), "fix")
        self.assertEqual(categorise("feat!: drop Python 3.8"), "feat")

    def test_keyword_fallback(self):
        self.assertEqual(categorise("Merge pull request #1"), "merge")
        self.assertEqual(categorise("Fixed crash on empty input"), "fix")
        self.assertEqual(categorise("Update README typo"), "docs")
        self.assertEqual(categorise("Bump urllib3 from 2.0 to 2.1"), "build")

    def test_unknown_is_other(self):
        self.assertEqual(categorise("wip"), "other")
        self.assertEqual(categorise(""), "other")

    def test_issue_references(self):
        self.assertEqual(issue_references("Closes #12 and GH-40"), [12, 40])
        self.assertEqual(issue_references("see https://x.org/a#3"), [])  # URL fragment is not an issue


class FilterTests(unittest.TestCase):
    def test_regex_on_message(self):
        self.assertEqual(len(CommitFilter(r"\bfix").apply(COMMITS)), 1)

    def test_case_sensitivity(self):
        self.assertEqual(len(CommitFilter("readme", ignore_case=False).apply(COMMITS)), 0)
        self.assertEqual(len(CommitFilter("readme").apply(COMMITS)), 1)

    def test_author_and_merge_filters(self):
        self.assertEqual(len(CommitFilter(author="alice").apply(COMMITS)), 3)
        self.assertEqual(len(CommitFilter(author="alice", exclude_merges=True).apply(COMMITS)), 2)

    def test_date_range(self):
        start = datetime(2025, 3, 10, tzinfo=timezone.utc)
        self.assertEqual(len(CommitFilter(start=start).apply(COMMITS)), 2)

    def test_invalid_regex_raises_friendly_error(self):
        with self.assertRaises(InvalidPatternError) as ctx:
            CommitFilter("fix(")
        self.assertIn("position", str(ctx.exception))

    def test_bad_field(self):
        with self.assertRaises(ValueError):
            CommitFilter("x", field="title")


class AnalyzerTests(unittest.TestCase):
    def setUp(self):
        self.a = CommitAnalyzer(COMMITS)

    def test_contributors_sorted_with_shares(self):
        top = self.a.contributors()[0]
        self.assertEqual((top.identity, top.commits), ("alice", 3))
        self.assertAlmostEqual(top.share, 0.6)

    def test_identity_aliases_are_merged(self):
        self.assertEqual(identity_key("☿ Kenneth  Reitz"), identity_key("kenneth reitz"))
        self.assertEqual(identity_key("dependabot[bot]"), "dependabot[bot]")
        aliased = COMMITS + [make("f", "ALICE", 21, "docs: tweak")]
        self.assertEqual(CommitAnalyzer(aliased).contributors()[0].commits, 4)

    def test_bus_factor(self):
        self.assertEqual(self.a.bus_factor(), 1)  # Alice alone has 60% (> 50%)

    def test_weekly_activity_fills_gaps(self):
        weeks = self.a.weekly_activity()
        self.assertEqual(list(weeks.values()), [3, 1, 1])  # weeks of 3, 10 and 17 March
        self.assertEqual(sum(weeks.values()), 5)

    def test_weekday_hour_matrix(self):
        grid = self.a.weekday_hour_matrix()
        self.assertEqual(sum(map(sum, grid)), 5)
        self.assertEqual(grid[3][23], 1)  # Thursday 20 March, 23:00

    def test_ratios(self):
        self.assertAlmostEqual(self.a.merge_ratio(), 0.2)
        self.assertAlmostEqual(self.a.issue_reference_ratio(), 0.4)

    def test_empty_input(self):
        empty = CommitAnalyzer([])
        self.assertEqual(empty.weekly_activity(), {})
        self.assertEqual(empty.bus_factor(), 0)
        self.assertEqual(empty.merge_ratio(), 0.0)


if __name__ == "__main__":
    unittest.main()
