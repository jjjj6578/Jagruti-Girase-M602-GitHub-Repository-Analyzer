import unittest
from unittest import mock

import requests

from github_analyzer.api_client import GitHubClient, parse_repo_slug
from github_analyzer.exceptions import (
    AuthenticationError, GitHubAPIError, InvalidRepositoryError, NetworkError,
    RateLimitError, RepositoryNotFoundError,
)


def fake_response(status=200, json_data=None, headers=None, next_url=None):
    resp = mock.Mock(spec=requests.Response)
    resp.status_code = status
    resp.reason = "reason"
    resp.headers = headers or {}
    resp.json.return_value = json_data if json_data is not None else {}
    resp.links = {"next": {"url": next_url}} if next_url else {}
    return resp


class ParseSlugTests(unittest.TestCase):
    def test_valid_forms(self):
        for text in ["psf/requests", " psf/requests ", "https://github.com/psf/requests",
                     "https://github.com/psf/requests.git", "http://www.github.com/psf/requests/"]:
            self.assertEqual(parse_repo_slug(text), ("psf", "requests"), text)
        self.assertEqual(parse_repo_slug("my-org/my.repo_v2"), ("my-org", "my.repo_v2"))

    def test_invalid_forms(self):
        for text in ["", "requests", "psf/", "/requests", "psf/req uests", "https://gitlab.com/a/b", "-bad/x"]:
            with self.assertRaises(InvalidRepositoryError, msg=text):
                parse_repo_slug(text)


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.session = mock.Mock(spec=requests.Session)
        self.session.headers = {}
        self.client = GitHubClient(token="t0k", session=self.session, backoff=0)

    def test_auth_and_version_headers(self):
        self.assertEqual(self.session.headers["Authorization"], "Bearer t0k")
        self.assertEqual(self.session.headers["X-GitHub-Api-Version"], "2022-11-28")

    def test_pagination_and_limit(self):
        page1 = fake_response(json_data=[{"sha": str(i)} for i in range(100)], next_url="https://next")
        page2 = fake_response(json_data=[{"sha": str(i)} for i in range(100, 200)], next_url="https://next2")
        self.session.get.side_effect = [page1, page2]
        commits = self.client.get_commits("o", "r", max_commits=150)
        self.assertEqual(len(commits), 150)
        self.assertEqual(self.session.get.call_count, 2)  # stopped once the limit was reached
        self.assertIsNone(self.session.get.call_args_list[1].kwargs["params"])

    def test_404(self):
        self.session.get.return_value = fake_response(404, {"message": "Not Found"})
        with self.assertRaises(RepositoryNotFoundError):
            self.client.get_repo("o", "missing")

    def test_401(self):
        self.session.get.return_value = fake_response(401, {"message": "Bad credentials"})
        with self.assertRaises(AuthenticationError):
            self.client.get_repo("o", "r")

    def test_rate_limit(self):
        self.session.get.return_value = fake_response(
            403, {"message": "API rate limit exceeded"},
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "9999999999"})
        with self.assertRaises(RateLimitError) as ctx:
            self.client.get_repo("o", "r")
        self.assertEqual(ctx.exception.reset_epoch, 9999999999)

    def test_forbidden_without_rate_limit_is_generic(self):
        self.session.get.return_value = fake_response(403, {"message": "Resource not accessible"},
                                                      headers={"X-RateLimit-Remaining": "40"})
        with self.assertRaises(GitHubAPIError) as ctx:
            self.client.get_repo("o", "r")
        self.assertNotIsInstance(ctx.exception, RateLimitError)

    def test_retries_server_errors_then_succeeds(self):
        self.session.get.side_effect = [fake_response(502), fake_response(200, {"full_name": "o/r"})]
        self.assertEqual(self.client.get_repo("o", "r")["full_name"], "o/r")

    def test_network_failure_after_retries(self):
        self.session.get.side_effect = requests.ConnectionError("dns")
        with self.assertRaises(NetworkError):
            self.client.get_repo("o", "r")
        self.assertEqual(self.session.get.call_count, 3)

    def test_tracks_rate_limit_headers(self):
        self.session.get.return_value = fake_response(200, {}, {"X-RateLimit-Remaining": "4999",
                                                                 "X-RateLimit-Limit": "5000"})
        self.client.get_repo("o", "r")
        self.assertEqual((self.client.rate_remaining, self.client.rate_limit), (4999, 5000))


if __name__ == "__main__":
    unittest.main()
