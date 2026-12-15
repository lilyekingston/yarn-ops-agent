"""Client for the Ravelry API (read-only Basic Auth).

Handles authentication, pagination, retries with backoff, and raises
specific error types so the pipeline (and later the agent) can tell
exactly what went wrong.
"""

import logging
import os
import time

import requests
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

BASE_URL = "https://api.ravelry.com"


# ---------- Error types ----------
# Each failure gets its own class so later code can react differently:
# an auth error needs a human, a rate limit just needs waiting.

class RavelryError(Exception):
    """Base class for all Ravelry client errors."""


class AuthError(RavelryError):
    """Credentials missing, wrong, or not authorized (401/403)."""


class RateLimitError(RavelryError):
    """Still rate-limited (429) after all retries."""


class ServerError(RavelryError):
    """Ravelry returned 5xx or was unreachable after all retries."""


class SchemaError(RavelryError):
    """The response didn't have the structure we expected."""


# ---------- Client ----------

class RavelryClient:
    def __init__(
        self,
        username: str | None = None,
        password: str | None = None,
        max_retries: int = 3,
        backoff_seconds: float = 2.0,
        request_delay: float = 0.5,
        timeout: float = 15.0,
    ):
        load_dotenv()
        username = username or os.environ.get("RAVELRY_USERNAME")
        password = password or os.environ.get("RAVELRY_PASSWORD")
        if not username or not password:
            raise AuthError("RAVELRY_USERNAME / RAVELRY_PASSWORD not set in environment")

        self.session = requests.Session()
        self.session.auth = (username, password)
        self.session.headers.update({"User-Agent": "yarn-ops-agent/0.1"})

        self.max_retries = max_retries
        self.backoff_seconds = backoff_seconds
        self.request_delay = request_delay  # polite pause between calls
        self.timeout = timeout

    # ----- Core request with retries -----

    def _get(self, path: str, params: dict | None = None) -> dict:
        url = f"{BASE_URL}{path}"

        for attempt in range(1, self.max_retries + 1):
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout)
            except (requests.ConnectionError, requests.Timeout) as exc:
                if attempt == self.max_retries:
                    raise ServerError(f"Network error calling {path}: {type(exc).__name__}") from exc
                self._sleep_before_retry(attempt, reason=type(exc).__name__)
                continue

            if resp.status_code == 200:
                time.sleep(self.request_delay)
                try:
                    return resp.json()
                except ValueError as exc:
                    raise SchemaError(f"{path} returned non-JSON response") from exc

            if resp.status_code in (401, 403):
                # Retrying won't fix bad credentials - fail immediately.
                raise AuthError(f"{resp.status_code} from {path}: {resp.text[:200]}")

            if resp.status_code == 429:
                if attempt == self.max_retries:
                    raise RateLimitError(f"Rate limited on {path} after {attempt} attempts")
                retry_after = resp.headers.get("Retry-After")
                wait = float(retry_after) if retry_after and retry_after.isdigit() else None
                self._sleep_before_retry(attempt, reason="429 rate limit", wait=wait)
                continue

            if resp.status_code >= 500:
                if attempt == self.max_retries:
                    raise ServerError(f"{resp.status_code} from {path} after {attempt} attempts")
                self._sleep_before_retry(attempt, reason=f"{resp.status_code} server error")
                continue

            # Any other status (e.g. 404) is unexpected - don't retry.
            raise RavelryError(f"Unexpected {resp.status_code} from {path}: {resp.text[:200]}")

        raise RavelryError("Retry loop exited unexpectedly")  # should never happen

    def _sleep_before_retry(self, attempt: int, reason: str, wait: float | None = None) -> None:
        # Exponential backoff: 2s, 4s, 8s...
        wait = wait if wait is not None else self.backoff_seconds * (2 ** (attempt - 1))
        logger.warning("Retrying after %s (attempt %d), waiting %.1fs", reason, attempt, wait)
        time.sleep(wait)

    # ----- Public methods -----

    def search_yarns(self, query: str | None = None, page_size: int = 50, max_pages: int = 5) -> list[dict]:
        """Search yarns, following pagination. Returns summary records."""
        results: list[dict] = []

        for page in range(1, max_pages + 1):
            params = {"page": page, "page_size": page_size}
            if query:
                params["query"] = query

            data = self._get("/yarns/search.json", params)

            if "yarns" not in data:
                raise SchemaError(f"/yarns/search.json missing 'yarns' key; got keys {list(data)}")

            batch = data["yarns"]
            results.extend(batch)
            logger.info("Fetched page %d: %d yarns", page, len(batch))

            # Stop when we've reached the last page.
            page_count = data.get("paginator", {}).get("page_count")
            if (page_count is not None and page >= page_count) or len(batch) < page_size:
                break

        return results

    def get_yarns(self, ids: list[int], batch_size: int = 50) -> list[dict]:
        """Fetch full details for yarns by id, in batches."""
        details: list[dict] = []

        for start in range(0, len(ids), batch_size):
            batch_ids = ids[start:start + batch_size]
            data = self._get("/yarns.json", {"ids": " ".join(str(i) for i in batch_ids)})

            if "yarns" not in data:
                raise SchemaError(f"/yarns.json missing 'yarns' key; got keys {list(data)}")

            yarns = data["yarns"]
            # Ravelry may return a dict keyed by id or a list - handle both.
            details.extend(yarns.values() if isinstance(yarns, dict) else yarns)

        return details


# ---------- Quick manual check ----------

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    client = RavelryClient()

    summaries = client.search_yarns(query="wool", page_size=20, max_pages=2)
    print(f"\nSearch returned {len(summaries)} yarns")

    ids = [y["id"] for y in summaries[:3]]
    details = client.get_yarns(ids)

    print(f"Fetched details for {len(details)} yarns")
    print("\nFields available on a full yarn record:")
    print(sorted(details[0].keys()))

    for y in details:
        weight = (y.get("yarn_weight") or {}).get("name")
        fibers = [
            f"{f.get('percentage')}% {(f.get('fiber_type') or {}).get('name')}"
            for f in y.get("yarn_fibers") or []
        ]
        print(f"- {y.get('name')} | weight: {weight} | fibers: {fibers}")