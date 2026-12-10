"""Custom exception hierarchy.

Every error the application expects to happen in normal use (bad input, no
network, rate limits, corrupt files) is raised as a subclass of
``AnalyzerError``. The GUI and CLI catch that single base class and show the
message to the user, while genuinely unexpected bugs still surface as normal
Python tracebacks.
"""


class AnalyzerError(Exception):
    """Base class for all expected, user-facing errors."""


class InvalidRepositoryError(AnalyzerError):
    """The user typed something that is not ``owner/repo`` or a GitHub URL."""


class InvalidPatternError(AnalyzerError):
    """A user-supplied regular expression failed to compile."""


class GitHubAPIError(AnalyzerError):
    """Generic non-success response from the GitHub REST API."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class RepositoryNotFoundError(GitHubAPIError):
    """HTTP 404: the repository does not exist or is private."""


class AuthenticationError(GitHubAPIError):
    """HTTP 401: the supplied token is invalid or expired."""


class RateLimitError(GitHubAPIError):
    """HTTP 403/429 caused by the API rate limit."""

    def __init__(self, message: str, reset_epoch: int | None = None, status_code: int | None = 403):
        super().__init__(message, status_code)
        self.reset_epoch = reset_epoch


class NetworkError(AnalyzerError):
    """DNS failure, refused connection or timeout after all retries."""


class StorageError(AnalyzerError):
    """A cache, settings or export file could not be read or written."""
