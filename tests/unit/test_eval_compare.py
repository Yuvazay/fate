import json
from decimal import Decimal as D
from pathlib import Path

import pytest

from helpers import ev
from radar.eval.compare import CompareContext, Label, aggregate, compare_field
from radar.eval.labels import LabelFile, load_label_files

E = "total_energy_consumption"


def lab(**kw) -> Label:
    base = {"field_name": E, "status": "found", "value": "1,47,600", "unit": "GJ", "page": 3}
    base.update(kw)
    return Label(**base)


def test_correct_numeric_within_tolerance_after_unit_normalization() -> None:
    e = ev(E, value="41,000", numeric="147600.0", unit="GJ", page=3)
    c = compare_field(lab(), e)
    assert c.correct and c.status_match and c.value_match and c.page_match
    near = ev(E, value="x", numeric="148900", unit="GJ", page=3)  # +0.88%
    assert compare_field(lab(), near).value_match
    far = ev(E, value="x", numeric="150000", unit="GJ", page=3)  # +1.6%
    assert not compare_field(lab(), far).value_match


def test_page_spread_accepted() -> None:
    e = ev(E, value="x", numeric=147600, unit="GJ", page=4)
    assert compare_field(lab(pages=(3, 4)), e).correct
    c = compare_field(lab(), e)
    assert not c.correct and c.miss_reason == "split_table"


@pytest.mark.parametrize(
    ("extracted", "label", "ctx", "reason"),
    [
        (None, lab(), CompareContext(pages_sent=[10, 11]), "wrong_page"),
        (ev(E, status="not_found"), lab(), CompareContext(pages_sent=[3], ocr_pages={3}), "ocr"),
        (ev(E, status="not_found"), lab(), CompareContext(pages_sent=[3]), "false_null"),
        (
            ev(E, value="1,20,000", numeric=120000, unit="GJ", page=3),
            lab(prev_year_value="1,20,000"),
            CompareContext(),
            "wrong_year",
        ),
        (ev(E, value="147.6", numeric="147.6", unit="GJ", page=3), lab(), CompareContext(), "unit"),
        (
            ev(E, value="5", numeric=5, unit="GJ", page=3, validated=False).__class__(
                field_name=E,
                status="found",
                value="5",
                value_numeric=D(5),
                unit="GJ",
                page=3,
                quote="q",
                validation_notes="quote not found on page",
            ),
            lab(),
            CompareContext(),
            "hallucination",
        ),
        (ev(E, value="99", numeric=99, unit="GJ", page=3), lab(), CompareContext(), "split_table"),
        (
            ev(E, value="99", numeric=99, unit="GJ", page=3),
            lab(),
            CompareContext(ocr_pages={3}),
            "ocr",
        ),
        (
            ev(E, value="x", numeric=147600, unit="GJ", page=9),
            lab(),
            CompareContext(),
            "wrong_page",
        ),
    ],
)
def test_miss_categories(extracted, label, ctx, reason) -> None:
    c = compare_field(label, extracted, ctx)
    assert not c.correct and c.miss_reason == reason and c.reason_auto


def test_label_not_disclosed() -> None:
    nd = Label(field_name=E, status="not_disclosed")
    assert compare_field(nd, ev(E, status="not_found")).correct
    assert compare_field(nd, None).correct
    invented = compare_field(nd, ev(E, value="5", numeric=5, unit="GJ", validated=False))
    assert invented.miss_reason == "hallucination"
    validated = compare_field(nd, ev(E, value="5", numeric=5, unit="GJ", validated=True))
    assert validated.miss_reason == "label_error"


def test_boolean_and_text_fields() -> None:
    b = Label(field_name="iso_14001", status="found", value="Yes", page=5)
    assert compare_field(b, ev("iso_14001", value="yes", page=5)).correct
    assert not compare_field(b, ev("iso_14001", value="No", page=5)).correct
    t = Label(field_name="sustainability_targets", status="found", value="net zero by 2040", page=5)
    c = compare_field(t, ev("sustainability_targets", value="Net-zero 2040", page=5))
    assert c.value_match is None and c.correct  # free text is not value-scored


def test_override_reason() -> None:
    c = compare_field(lab(reason_override="label_error"), None)
    assert c.miss_reason == "label_error" and not c.reason_auto


def test_aggregate() -> None:
    cs = [
        compare_field(lab(), ev(E, value="x", numeric=147600, unit="GJ", page=3)),
        compare_field(lab(), None),
        compare_field(Label(field_name=E, status="not_disclosed"), None),
    ]
    a = aggregate(cs)[E]
    assert (a.n, a.correct) == (3, 2)
    assert a.accuracy == 66.7 and a.value_accuracy == 50.0 and a.page_accuracy == 50.0
    assert a.status_accuracy == 66.7


def _write(tmp: Path, name: str, data: dict) -> None:
    (tmp / name).write_text(json.dumps(data), encoding="utf-8")


def test_label_file_validation(tmp_path: Path) -> None:
    good = {
        "file_hash": "a" * 64,
        "labelled_by": "AB",
        "fields": {
            E: {"status": "found", "value": "1", "unit": "GJ", "page": 3},
            "iso_50001": {"status": "not_disclosed"},
        },
        "miss_reason_overrides": {E: "label_error"},
    }
    _write(tmp_path, "a.json", good)
    files = load_label_files(tmp_path)
    labels = files[0][1].to_labels()
    assert [x.field_name for x in labels] == ["iso_50001", E]
    assert labels[1].reason_override == "label_error"
    for bad in (
        {**good, "fields": {"nope": {"status": "found", "value": "1", "page": 1}}},
        {**good, "fields": {E: {"status": "found", "value": "1"}}},
        {**good, "miss_reason_overrides": {E: "bad_luck"}},
        {**good, "file_hash": "short"},
    ):
        with pytest.raises(ValueError):
            LabelFile.model_validate(bad)
    _write(tmp_path, "b.json", {"oops": 1})
    with pytest.raises(ValueError, match=r"b\.json"):
        load_label_files(tmp_path)
