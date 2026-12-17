"""Chaos scenarios: realistic failures injected on purpose.

Each scenario wraps a REAL client and changes one behavior, so the
pipeline code runs exactly as it would in production. The expected_check
field records which alarm should fire - Phase 7's eval suite uses it.
"""

from dataclasses import dataclass
from datetime import date
from typing import Callable

import requests

from src.clients.fred import FredClient
from src.clients.ravelry import RavelryClient


# ---------- Ravelry failures ----------

def bad_credentials_ravelry() -> RavelryClient:
    """Real request to Ravelry with invalid credentials -> genuine 403."""
    return RavelryClient(username="read-invalid-chaos", password="invalid")


class RateLimitedRavelry(RavelryClient):
    """Every request returns 429, exercising the client's real retry logic."""

    def __init__(self):
        super().__init__(backoff_seconds=0.5)

        def always_429(*args, **kwargs):
            resp = requests.Response()
            resp.status_code = 429
            resp._content = b"Too Many Requests"
            resp.headers["Retry-After"] = "1"
            return resp

        self.session.get = always_429  # no request ever reaches Ravelry


class MissingFibersRavelry(RavelryClient):
    """Real data, but every third yarn arrives with no fiber field."""

    def get_yarns(self, ids, batch_size=50):
        yarns = super().get_yarns(ids, batch_size)
        for i, yarn in enumerate(yarns):
            if i % 3 == 0:
                yarn.pop("yarn_fibers", None)
        return yarns


class RenamedFieldRavelry(RavelryClient):
    """Real data, but Ravelry 'renamed' yarn_weight to weight_category."""

    def get_yarns(self, ids, batch_size=50):
        yarns = super().get_yarns(ids, batch_size)
        for yarn in yarns:
            if "yarn_weight" in yarn:
                yarn["weight_category"] = yarn.pop("yarn_weight")
        return yarns


class ShrunkResultsRavelry(RavelryClient):
    """Search silently returns only a fifth of the usual results."""

    def search_yarns(self, *args, **kwargs):
        results = super().search_yarns(*args, **kwargs)
        return results[: max(1, len(results) // 5)]


# ---------- FRED failures ----------

class RevisedFred(FredClient):
    """Adds a fake new version of the latest month, 2.5 points higher."""

    def get_observations(self, series_id, observation_start=None):
        rows = super().get_observations(series_id, observation_start)
        real = [r for r in rows if r["value"] not in (".", None)]
        if not real:
            return rows

        latest_month = max(r["date"] for r in real)
        current = max((r for r in real if r["date"] == latest_month),
                      key=lambda r: r["realtime_start"])

        fake = dict(current)
        fake["value"] = str(round(float(current["value"]) + 2.5, 3))
        fake["realtime_start"] = date.today().isoformat()
        return rows + [fake]


# ---------- Registry ----------

@dataclass
class Scenario:
    name: str
    source: str
    description: str
    expected_check: str
    make_client: Callable
    today_shift_days: int = 0  # pretend "today" is later, for freshness tests


SCENARIOS = {s.name: s for s in [
    Scenario("ravelry_auth_failure", "ravelry_yarns",
             "Ravelry rejects the API credentials", "run_failed", bad_credentials_ravelry),
    Scenario("ravelry_rate_limit", "ravelry_yarns",
             "Ravelry returns 429 on every request", "run_failed", RateLimitedRavelry),
    Scenario("ravelry_missing_fibers", "ravelry_yarns",
             "A third of yarn records arrive without fiber content", "null_rate", MissingFibersRavelry),
    Scenario("ravelry_renamed_field", "ravelry_yarns",
             "Ravelry renames yarn_weight to weight_category", "schema_drift", RenamedFieldRavelry),
    Scenario("ravelry_row_drop", "ravelry_yarns",
             "Search returns only a fifth of the usual yarns", "row_count", ShrunkResultsRavelry),
    Scenario("fred_stale", "fred",
             "No new FRED releases for 5 months (clock moved forward)", "freshness",
             FredClient, today_shift_days=150),
    Scenario("fred_revision", "fred",
             "FRED publishes a revised value for the latest month", "revision", RevisedFred),
]}