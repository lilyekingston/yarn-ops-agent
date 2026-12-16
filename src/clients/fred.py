"""Client for the FRED API.

FRED sends the API key in the URL, so this client is careful never to
put URLs or raw exception text into error messages or logs.
"""

import logging
import os
import time

import requests
from dotenv import load_dotenv

from src.clients.errors import ApiError, AuthError, RateLimitError, ServerError, SchemaError

logger = logging.getLogger(__name__)

BASE_URL = "https://api.stlouisfed.org/fred"

# Ask for every version of each value, not just today's, so revisions are visible.
ALL_VINTAGES = {"realtime_start": "1776-07-04", "realtime_end": "9999-12-31"}


class FredClient:
    def __init__(self, api_key: str | None = None, max_retries: int = 3,
                 backoff_seconds: float = 2.0, request_delay: float = 0.5, timeout: float = 15.0):
        load_dotenv()
        self.api_key = api_key or os.environ.get("FRED_API_KEY")
        if not self.api_key:
            raise AuthError("FRED_API_KEY not set in environment")

        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "yarn-ops-agent/0.1"})
        self.max_retries = max_retries
        self.backoff_seconds = backoff_seconds
        self.request_delay = request_delay
        self.timeout = timeout

    def _safe_message(self, resp) -> str:
        """FRED's error text, with the API key scrubbed out just in case."""
        try:
            msg = resp.json().get("error_message", "")
        except ValueError:
            msg = resp.text
        return msg[:200].replace(self.api_key, "***")

    def _get(self, path: str, params: dict) -> dict:
        full_params = {**params, "api_key": self.api_key, "file_type": "json"}

        for attempt in range(1, self.max_retries + 1):
            try:
                resp = self.session.get(f"{BASE_URL}{path}", params=full_params, timeout=self.timeout)
            except (requests.ConnectionError, requests.Timeout) as exc:
                if attempt == self.max_retries:
                    # 'from None' on purpose: the original exception text contains the URL (and key).
                    raise ServerError(f"Network error calling {path}: {type(exc).__name__}") from None
                self._sleep(attempt, type(exc).__name__)
                continue

            if resp.status_code == 200:
                time.sleep(self.request_delay)
                try:
                    return resp.json()
                except ValueError:
                    raise SchemaError(f"{path} returned non-JSON response") from None

            message = self._safe_message(resp)

            if resp.status_code in (401, 403) or (resp.status_code == 400 and "api_key" in message.lower()):
                raise AuthError(f"{resp.status_code} from {path}: {message}")

            if resp.status_code == 429:
                if attempt == self.max_retries:
                    raise RateLimitError(f"Rate limited on {path} after {attempt} attempts")
                self._sleep(attempt, "429 rate limit")
                continue

            if resp.status_code >= 500:
                if attempt == self.max_retries:
                    raise ServerError(f"{resp.status_code} from {path} after {attempt} attempts")
                self._sleep(attempt, f"{resp.status_code} server error")
                continue

            raise ApiError(f"Unexpected {resp.status_code} from {path}: {message}")

        raise ApiError("Retry loop exited unexpectedly")

    def _sleep(self, attempt: int, reason: str) -> None:
        wait = self.backoff_seconds * (2 ** (attempt - 1))
        logger.warning("Retrying after %s (attempt %d), waiting %.1fs", reason, attempt, wait)
        time.sleep(wait)

    def get_observations(self, series_id: str, observation_start: str | None = None) -> list[dict]:
        """All versions of each monthly value for a series."""
        params = {"series_id": series_id, **ALL_VINTAGES}
        if observation_start:
            params["observation_start"] = observation_start

        data = self._get("/series/observations", params)
        if "observations" not in data:
            raise SchemaError(f"/series/observations missing 'observations'; got keys {list(data)}")

        return [
            {
                "series_id": series_id,
                "date": o.get("date"),
                "value": o.get("value"),
                "realtime_start": o.get("realtime_start"),
            }
            for o in data["observations"]
        ]