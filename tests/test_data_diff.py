"""Row-level data diff: rows matched on an identifier, never on line number."""

from __future__ import annotations

from datalens.drift.data_diff import (
    build_data_drift,
    changes_csv_rows,
    data_diff_settings,
    detect_key,
    finding_for,
    flatten_row,
    snapshot_object,
)
from datalens.history.store import HistoryStore


def _snap(rows, complete=True):
    return snapshot_object(rows, [], complete=complete, total=len(rows))


def _orders(n=50):
    return [{"Order ID": 1000 + i, "Product": f"Item {i}", "Category": "Stationery",
             "Notes": "https://example.com/" + "x" * 90 + str(i)} for i in range(n)]


def test_changed_cells_found_when_rows_shift():
    ref = _orders()
    cur = [dict(r) for r in ref]
    cur[8]["Product"] = "Item 8+"
    cur[11]["Category"] = ""
    cur.insert(0, {"Order ID": 999, "Product": "New", "Category": "Stationery", "Notes": "u"})  # shifts lines
    cur.reverse()  # and re-order
    out = build_data_drift({"s": _snap(cur)}, {"s": _snap(ref)}, data_diff_settings({}))
    obj = out["objects"][0]
    assert obj["key"] == ["Order ID"]
    assert obj["added"] == 1 and obj["removed"] == 0
    assert obj["changed_rows"] == 2 and obj["changed_cells"] == 2
    kinds = {(c["key"], c["field"]): c for c in obj["changes"]}
    assert kinds[("1008", "Product")]["old"] == "Item 8"
    assert kinds[("1008", "Product")]["new"] == "Item 8+"
    assert kinds[("1011", "Category")]["kind"] == "cleared"


def test_number_and_text_forms_are_equal_and_whitespace_is_tagged():
    ref = [{"id": i, "v": "a ", "n": 1} for i in range(30)]
    cur = [{"id": str(i), "v": "a", "n": 1.0} for i in range(30)]
    obj = build_data_drift({"s": _snap(cur)}, {"s": _snap(ref)}, data_diff_settings({}))["objects"][0]
    assert obj["changed_cells"] == 30
    assert {c["kind"] for c in obj["changes"]} == {"whitespace"}


def test_key_prefers_stable_identifier_over_unique_but_changing_field():
    ref = [{"serial": f"s{i}", "code": i} for i in range(40)]
    cur = [{"serial": f"t{i}", "code": i} for i in range(40)]  # unique but no value shared across runs
    assert detect_key(cur, ref, ["code", "serial"]) == ("code",)


def test_no_key_is_reported_not_guessed():
    ref = [{"a": "x", "b": "y"} for _ in range(30)]
    out = build_data_drift({"s": _snap(ref)}, {"s": _snap(ref)}, data_diff_settings({}))
    assert out["objects"][0]["status"] == "no_key"
    assert out["notes"] and not out["summary"]["has_changes"]


def test_sampled_objects_are_not_diffed():
    rows = _orders()
    out = build_data_drift({"s": _snap(rows, complete=False)}, {"s": _snap(rows)}, data_diff_settings({}))
    assert out["objects"][0]["status"] == "partial"


def test_configured_key_and_ignore_fields():
    ref = [{"a": i, "b": i, "stamp": "t1"} for i in range(30)]
    cur = [{"a": i, "b": i, "stamp": "t2"} for i in range(30)]
    settings = data_diff_settings({"data_diff": {"keys": {"s": "b"}, "ignore_fields": ["stamp"]}})
    obj = build_data_drift({"s": _snap(cur)}, {"s": _snap(ref)}, settings)["objects"][0]
    assert obj["key"] == ["b"] and obj["key_source"] == "configured" and obj["changed_cells"] == 0


def test_disabled_and_missing_reference():
    rows = _snap(_orders())
    assert build_data_drift({"s": rows}, {"s": rows}, data_diff_settings({"data_diff": {"enabled": False}})) is None
    missing = build_data_drift({"s": rows}, None, data_diff_settings({}))
    assert missing["notes"] and not missing["summary"]["has_changes"]


def test_finding_severity_follows_thresholds():
    ref = _orders()
    cur = [dict(r, Category="Other") for r in ref]
    s = data_diff_settings({})
    obj = build_data_drift({"s": _snap(cur)}, {"s": _snap(ref)}, s)["objects"][0]
    assert finding_for(obj, s)["severity"] == "info"
    strict = data_diff_settings({"data_diff": {"warn_changed_pct": 10, "fail_changed_pct": 90}})
    assert finding_for(obj, strict)["severity"] == "fail"


def test_pii_values_never_stored():
    row = flatten_row({"email": "a@b.com", "n": 1}, masked=["email"])
    assert row["email"].startswith("pii:") and "a@b.com" not in row["email"] and row["n"] == 1


def test_csv_rows_include_adds_and_removes():
    ref = _orders(30)
    cur = ref[1:] + [{"Order ID": 9999, "Product": "N", "Category": "Stationery", "Notes": "u"}]
    out = build_data_drift({"s": _snap(cur)}, {"s": _snap(ref)}, data_diff_settings({}))
    kinds = {r[3] for r in changes_csv_rows(out)[1:]}
    assert kinds == {"row_added", "row_removed"}


def test_history_round_trips_rows_and_drops_stale(tmp_path):
    store = HistoryStore(tmp_path)
    snap = {"s": _snap(_orders(5))}
    store.save("v1", {"objects": []}, rows=snap)
    assert store.load_rows("v1")["s"]["rows"][0]["Order ID"] == 1000
    store.save("v1", {"objects": []})
    assert store.load_rows("v1") is None
    assert store.load_rows("nope") is None
