import csv
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from github_analyzer.exceptions import NetworkError, RepositoryNotFoundError, StorageError
from github_analyzer.models import Commit, RepoInfo
from github_analyzer.reports import ReportExporter
from github_analyzer.service import RepositoryService
from github_analyzer.storage import CacheManager, SettingsManager, read_json

REPO = {"full_name": "o/r", "stargazers_count": 5, "forks_count": 1, "language": "Python"}
COMMITS = [
    {"sha": "a" * 40, "parents": [{}], "author": {"login": "alice"},
     "commit": {"author": {"name": "Alice", "date": "2025-01-06T10:00:00Z"}, "message": "fix: x (#1)"}},
    {"sha": "b" * 40, "parents": [{}, {}], "author": None,
     "commit": {"author": {"name": "Bob", "date": "2025-01-07T11:00:00Z"}, "message": "Merge branch"}},
    {"sha": "c" * 40, "commit": {"author": {"name": "Broken", "date": "not-a-date"}, "message": "bad"}},
]


class ModelTests(unittest.TestCase):
    def test_from_api_skips_malformed(self):
        parsed = [Commit.from_api(d) for d in COMMITS]
        self.assertIsNone(parsed[2])
        self.assertEqual(parsed[0].identity, "alice")
        self.assertEqual(parsed[1].identity, "Bob")  # falls back to git name when no account
        self.assertTrue(parsed[1].is_merge)

    def test_repo_info_defaults(self):
        info = RepoInfo.from_api({"full_name": "o/r", "license": None, "description": None})
        self.assertEqual((info.stars, info.description, info.license_name), (0, "", ""))


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_cache_round_trip_and_ttl(self):
        cache = CacheManager(self.tmp, ttl_seconds=60)
        cache.save("O", "R", REPO, COMMITS, {"Python": 10})
        self.assertEqual(cache.load("o", "r")["repo"]["full_name"], "o/r")
        with mock.patch("github_analyzer.storage.time.time", return_value=time.time() + 120):
            self.assertIsNone(cache.load("o", "r"))
            self.assertIsNotNone(cache.load("o", "r", allow_stale=True))

    def test_corrupt_cache_is_a_miss(self):
        (self.tmp / "o__r.json").write_text("{not json", encoding="utf-8")
        self.assertIsNone(CacheManager(self.tmp).load("o", "r"))

    def test_read_json_corrupt_raises(self):
        p = self.tmp / "x.json"
        p.write_text("[1, 2", encoding="utf-8")
        with self.assertRaises(StorageError):
            read_json(p)

    def test_settings_favourites_persist(self):
        path = self.tmp / "settings.json"
        s = SettingsManager(path)
        s.add_favourite("a/b")
        s.add_favourite("a/b")
        self.assertEqual(SettingsManager(path).get("favourites").count("a/b"), 1)
        s.remove_favourite("a/b")
        self.assertNotIn("a/b", SettingsManager(path).get("favourites"))

    def test_settings_survive_corrupt_file(self):
        path = self.tmp / "settings.json"
        path.write_text("garbage", encoding="utf-8")
        self.assertEqual(SettingsManager(path).get("max_commits"), 500)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.client = mock.Mock()
        self.client.get_repo.return_value = REPO
        self.client.get_commits.return_value = COMMITS
        self.client.get_languages.return_value = {"Python": 100}
        self.service = RepositoryService(self.client, CacheManager(self.tmp))

    def test_live_then_cached(self):
        r1 = self.service.analyse("https://github.com/o/r")
        self.assertEqual((r1.source, len(r1.commits)), ("api", 2))
        r2 = self.service.analyse("o/r")
        self.assertEqual(r2.source, "cache")
        self.assertEqual(self.client.get_repo.call_count, 1)
        self.service.analyse("o/r", max_commits=1000)  # bigger limit than cached: refetch
        self.assertEqual(self.client.get_repo.call_count, 2)

    def test_stale_cache_fallback_on_network_error(self):
        self.service.analyse("o/r")
        self.client.get_repo.side_effect = NetworkError("offline")
        r = self.service.analyse("o/r", use_cache=False)
        self.assertEqual(r.source, "cache")
        self.assertIn("older cached data", self.service.last_warning)

    def test_not_found_propagates(self):
        self.client.get_repo.side_effect = RepositoryNotFoundError("nope", 404)
        with self.assertRaises(RepositoryNotFoundError):
            self.service.analyse("o/missing")

    def test_sample_dataset_loads(self):
        r = self.service.load_sample()
        self.assertEqual(r.source, "sample")
        self.assertGreater(len(r.commits), 100)


class ExportTests(unittest.TestCase):
    def test_export_all_writes_every_file(self):
        tmp = Path(tempfile.mkdtemp())
        client = mock.Mock(get_repo=mock.Mock(return_value=REPO), get_commits=mock.Mock(return_value=COMMITS),
                           get_languages=mock.Mock(return_value={}))
        result = RepositoryService(client, CacheManager(tmp / "c")).analyse("o/r")
        out = ReportExporter(result, tmp / "out").export_all(result.commits[:1])
        names = {p.name for p in out.iterdir()}
        self.assertTrue({"commits.csv", "commits_filtered.csv", "contributors.csv", "summary.json",
                         "report.md", "weekly_activity.png", "punch_card.png"} <= names)
        with (out / "commits.csv").open(encoding="utf-8") as fh:
            self.assertEqual(len(list(csv.DictReader(fh))), 2)
        self.assertEqual(json.loads((out / "summary.json").read_text())["commits_analysed"], 2)


if __name__ == "__main__":
    unittest.main()
