"""The synthetic-data generator's labels must cover every field and use Indian grouping."""

import importlib.util
import json
import sys

import pytest

from radar.config import PROJECT_ROOT
from radar.eval.labels import LabelFile
from radar.extract.fields import FIELDS_BY_NAME

spec = importlib.util.spec_from_file_location(
    "make_mock_data", PROJECT_ROOT / "scripts" / "make_mock_data.py"
)
assert spec and spec.loader
mock = importlib.util.module_from_spec(spec)
sys.modules["make_mock_data"] = mock  # dataclasses resolve their module by name
spec.loader.exec_module(mock)


@pytest.mark.parametrize(
    ("n", "s"),
    [(0, "0"), (999, "999"), (1000, "1,000"), (205200, "2,05,200"), (48230000, "4,82,30,000")],
)
def test_inr(n: int, s: str) -> None:
    assert mock.inr(n) == s


def test_companies_are_marked_synthetic_and_unique() -> None:
    ids = [c.id for c in mock.COMPANIES]
    assert len(ids) == len(set(ids)) == 10 and all(i.startswith("SYN") for i in ids)
    assert sum(c.scanned for c in mock.COMPANIES) >= 1
    assert sum(c.split_energy_table for c in mock.COMPANIES) >= 1


def test_labels_cover_every_field_and_validate() -> None:
    for c in mock.COMPANIES:
        c.pages = {"section_a": 2, "energy_ren": 4, "energy_total": 4, "env": 5, "certs": 6}
        data = mock.labels_for(c, "0" * 64)
        assert set(data["fields"]) == set(FIELDS_BY_NAME), c.id
        LabelFile.model_validate(json.loads(json.dumps(data)))
