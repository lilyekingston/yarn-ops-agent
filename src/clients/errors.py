"""Error types shared by all API clients, so the pipeline and agent
see the same categories no matter which source failed."""


class ApiError(Exception):
    """Base class for all API client errors."""


class AuthError(ApiError):
    """Credentials missing, wrong, or not authorized."""


class RateLimitError(ApiError):
    """Still rate-limited after all retries."""


class ServerError(ApiError):
    """Server error or unreachable after all retries."""


class SchemaError(ApiError):
    """The response didn't have the structure we expected."""