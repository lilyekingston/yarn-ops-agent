"""Tests for yarn validation rules.

Each test starts from a known-good record, breaks one thing,
and checks that it gets quarantined with the right reason.
"""

import copy

import pytest

from src.pipeline.models import validate_yarns

GOOD_RECORD = {
    "id": 59,
    "name": "Kidsilk Haze",
    "permalink": "rowan-kidsilk-haze",
    "yarn_company": {"name": "Rowan"},
    "yarn_weight": {"name": "Lace"},
    "yarn_fibers": [
        {"percentage": 70, "fiber_type": {"name": "Mohair"}},
        {"percentage": 30, "fiber_type": {"name": "Silk"}},
    ],
    "discontinued": False,
    "grams": 25,
    "yardage": 229,
    "rating_average": 4.55,
    "rating_count": 9890,
}


def broken(**changes):
    """Copy the good record and apply changes. Use None to delete a field."""
    record = copy.deepcopy(GOOD_RECORD)
    for key, value in changes.items():
        if value is None:
            record.pop(key, None)
        else:
            record[key] = value
    return record


def test_good_record_is_valid():
    valid, quarantined = validate_yarns([GOOD_RECORD])
    assert len(valid) == 1
    assert quarantined == []
    assert valid[0].company == "Rowan"
    assert valid[0].fibers[0].fiber == "Mohair"


@pytest.mark.parametrize(
    "record, expected_in_reason",
    [
        (broken(yarn_fibers=None), "fibers"),                       # fiber field missing
        (broken(yarn_fibers=[]), "fibers"),                         # fiber list empty
        (broken(yarn_weight=None), "weight"),                       # weight missing
        (broken(yarn_fibers=[{"percentage": 50, "fiber_type": {"name": "Wool"}}]),
         "sum to 50"),                                              # percentages don't add up
        (broken(rating_average=7.2), "rating_average"),             # rating out of range
        (broken(grams=-10), "grams"),                               # negative weight
        (broken(name=""), "name"),                                  # blank name
    ],
)
def test_bad_records_are_quarantined(record, expected_in_reason):
    valid, quarantined = validate_yarns([record])
    assert valid == []
    assert len(quarantined) == 1
    assert expected_in_reason in quarantined[0]["reason"]


def test_one_bad_record_does_not_stop_the_batch():
    valid, quarantined = validate_yarns([GOOD_RECORD, broken(yarn_weight=None), GOOD_RECORD])
    assert len(valid) == 2
    assert len(quarantined) == 1