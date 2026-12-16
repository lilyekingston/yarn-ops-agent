"""Validation models for Ravelry yarn records.

Raw API records are flattened and checked here. Valid records become
Yarn objects; invalid ones are quarantined with a readable reason.
"""

from pydantic import BaseModel, Field, ValidationError, model_validator


class FiberComponent(BaseModel):
    fiber: str = Field(min_length=1)
    percentage: float | None = Field(default=None, ge=0, le=100)


class Yarn(BaseModel):
    id: int
    name: str = Field(min_length=1)
    permalink: str | None = None
    company: str | None = None
    weight: str                                   # required: needed for analysis
    fibers: list[FiberComponent] = Field(min_length=1)  # required: at least one fiber
    discontinued: bool | None = None
    machine_washable: bool | None = None
    grams: float | None = Field(default=None, ge=0)
    yardage: float | None = Field(default=None, ge=0)
    min_gauge: float | None = None
    max_gauge: float | None = None
    rating_average: float | None = Field(default=None, ge=0, le=5)
    rating_count: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def check_fiber_total(self):
        """Fiber percentages should add up to roughly 100."""
        pcts = [f.percentage for f in self.fibers if f.percentage is not None]
        if pcts and not 95 <= sum(pcts) <= 105:
            raise ValueError(f"fiber percentages sum to {sum(pcts)}, expected ~100")
        return self

    @classmethod
    def from_api(cls, raw: dict) -> "Yarn":
        """Flatten Ravelry's nested JSON into our model, then validate."""
        return cls(
            id=raw.get("id"),
            name=raw.get("name"),
            permalink=raw.get("permalink"),
            company=(raw.get("yarn_company") or {}).get("name"),
            weight=(raw.get("yarn_weight") or {}).get("name"),
            fibers=[
                {
                    "fiber": (f.get("fiber_type") or {}).get("name"),
                    "percentage": f.get("percentage"),
                }
                for f in raw.get("yarn_fibers") or []
            ],
            discontinued=raw.get("discontinued"),
            machine_washable=raw.get("machine_washable"),
            grams=raw.get("grams"),
            yardage=raw.get("yardage"),
            min_gauge=raw.get("min_gauge"),
            max_gauge=raw.get("max_gauge"),
            rating_average=raw.get("rating_average"),
            rating_count=raw.get("rating_count"),
        )


def _readable(exc: ValidationError) -> str:
    """Turn Pydantic's error list into one short line, e.g. 'weight: Input should be a valid string'."""
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc']) or 'record'}: {e['msg']}" for e in exc.errors()
    )


def validate_yarns(raw_records: list[dict]) -> tuple[list[Yarn], list[dict]]:
    """Split raw records into valid Yarn objects and quarantined records with reasons."""
    valid: list[Yarn] = []
    quarantined: list[dict] = []

    for raw in raw_records:
        try:
            valid.append(Yarn.from_api(raw))
        except ValidationError as exc:
            quarantined.append({"id": raw.get("id"), "name": raw.get("name"),
                                "reason": _readable(exc), "raw": raw})

    return valid, quarantined

from datetime import date

from pydantic import field_validator


class FredObservation(BaseModel):
    series_id: str = Field(min_length=1)
    obs_date: date
    value: float | None
    realtime_start: date

    @field_validator("value", mode="before")
    @classmethod
    def missing_marker(cls, v):
        """FRED uses '.' for 'no value for this month'."""
        return None if v in (".", "", None) else v


def validate_fred(raw_rows: list[dict]) -> tuple[list[FredObservation], list[dict]]:
    valid, quarantined = [], []
    for raw in raw_rows:
        try:
            valid.append(FredObservation(
                series_id=raw.get("series_id"),
                obs_date=raw.get("date"),
                value=raw.get("value"),
                realtime_start=raw.get("realtime_start"),
            ))
        except ValidationError as exc:
            quarantined.append({"id": f"{raw.get('series_id')}:{raw.get('date')}",
                                "reason": _readable(exc), "raw": raw})
    return valid, quarantined
# ---------- Quick manual check ----------

if __name__ == "__main__":
    from src.clients.ravelry import RavelryClient

    client = RavelryClient()
    summaries = client.search_yarns(page_size=50, max_pages=2)   # no query = broad sample
    details = client.get_yarns([y["id"] for y in summaries])

    valid, quarantined = validate_yarns(details)
    print(f"\nChecked {len(details)} yarns: {len(valid)} valid, {len(quarantined)} quarantined")

    for q in quarantined[:10]:
        print(f"- QUARANTINED {q['id']} {q['name']!r}: {q['reason']}")

    if valid:
        print("\nExample valid record:")
        print(valid[0].model_dump())