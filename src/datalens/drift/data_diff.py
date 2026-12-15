"""
Data diff — what changed in the *values* of the same rows between two runs.

Aggregate drift (coverage, PSI, row counts) cannot see a single cell change such as
``Bloomberg TV`` → ``Bloomberg TV+``. This module aligns rows of the two runs on an
identifier field — never on line number, since lines shift when rows are inserted or
reordered — and reports every added row, removed row and changed cell.

Key selection (per object, automatic, overridable with ``drift.data_diff.keys``):
a field that is filled on (almost) every row, unique across rows, present in both
runs with mostly the same values, and — as a tie-breaker — named like an identifier
(``id``, ``number``, ``code``, ``key``…). If no single field qualifies, a pair of
fields is tried.

Settings (``drift.data_diff`` in the config, all optional)::

    enabled: true            # on by default; --no-data-diff turns it off
    keys: {orders: order_id, order_lines: ["order_id", "line_no"]}
    max_rows: 100000         # rows kept per object; bigger objects are skipped
    max_changes: 50000       # changed cells listed per object (JSON and CSV); counts stay exact
    warn_changed_pct: null   # % of matched rows changed → warn (default: info only)
    fail_changed_pct: null   # % of matched rows changed → fail
    ignore_fields: []        # field names/paths never compared (e.g. a load timestamp)
"""

from __future__ import annotations

import json
import math
from collections import Counter
from collections.abc import Iterable
from typing import Any

from datalens.profiling.naming import leaf_name, name_tokens

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "keys": {},
    "max_rows": 100_000,
    "max_changes": 50_000,
    "warn_changed_pct": None,
    "fail_changed_pct": None,
    "ignore_fields": [],
}

_KEY_SEP = "\x1f"
"""Joins the parts of a composite key; shown as " | " in output."""

KEY_MIN_COVERAGE = 0.98
KEY_MIN_UNIQUENESS = 0.98
KEY_MIN_OVERLAP = 0.30
"""A key must have this share of its values (Jaccard) in both runs, else rows can't be matched."""

_KEY_NAME_TOKENS = frozenset({"id", "uuid", "guid", "key", "code", "pk", "sku", "ref", "slug", "number", "num",
                              "no", "identifier"})


def data_diff_settings(drift_cfg: dict[str, Any] | None) -> dict[str, Any]:
    """Effective ``drift.data_diff`` settings (defaults filled in)."""
    return {**DEFAULTS, **((drift_cfg or {}).get("data_diff") or {})}


# ── row preparation ─────────────────────────────────────────────────────────

def _flatten(value: Any, prefix: str, out: dict[str, Any]) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            _flatten(v, f"{prefix}.{k}" if prefix else str(k), out)
    elif isinstance(value, (list, tuple)):
        out[prefix] = json.dumps(value, default=str, sort_keys=True, ensure_ascii=False) if value else None
    else:
        out[prefix] = value


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return str(value)  # dates, decimals, bytes…


def flatten_row(record: dict[str, Any], masked: Iterable[str] = (), salt: str = "") -> dict[str, Any]:
    """
    A record as ``{dotted path: scalar}``. Lists become JSON text. Fields in ``masked``
    (PII) are replaced by a short digest: changes stay detectable, values never leave
    the process. Digests are HMAC-SHA256 with a per-history-store secret (``salt``), so they cannot be
    reversed by hashing guesses and do not match digests from another store.
    """
    import hashlib
    import hmac

    flat: dict[str, Any] = {}
    _flatten(record, "", flat)
    masked_paths = list(masked)
    row: dict[str, Any] = {}
    for path, value in flat.items():
        value = _json_safe(value)
        if value is not None and masked_paths and any(
                path == m or m.startswith(path + "[]") for m in masked_paths):
            value = "pii:" + hmac.new(salt.encode("utf-8"), str(value).encode("utf-8"),
                                      hashlib.sha256).hexdigest()[:12]
        row[path] = value
    return row


def snapshot_object(rows: list[dict[str, Any]], masked: Iterable[str], *, complete: bool, total: int,
                    salt: str = "") -> dict[str, Any]:
    """What history stores for one object: flattened (masked) rows plus whether it is every row."""
    return {"complete": bool(complete), "total": total, "rows": [flatten_row(r, masked, salt) for r in rows]}


# ── value comparison ────────────────────────────────────────────────────────

def _is_empty(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def _canon(v: Any) -> str:
    """Comparison form: numbers compare as numbers (10408 == 10408.0 == '10408'), text exactly."""
    if _is_empty(v):
        return ""
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _display(v: Any, limit: int = 200) -> str:
    text = "" if v is None else _canon(v) if not isinstance(v, str) else v
    return text if len(text) <= limit else text[: limit - 1] + "…"


# ── key detection ───────────────────────────────────────────────────────────

def _column_stats(rows: list[dict[str, Any]], col: str) -> tuple[float, float, set[str], float]:
    """(coverage, uniqueness among filled, value set, mean text length)."""
    vals = [_canon(r.get(col)) for r in rows]
    filled = [v for v in vals if v]
    if not rows or not filled:
        return 0.0, 0.0, set(), 0.0
    distinct = set(filled)
    return len(filled) / len(rows), len(distinct) / len(filled), distinct, sum(map(len, filled)) / len(filled)


def _name_bonus(col: str) -> float:
    return 0.05 if name_tokens(leaf_name(col)) & _KEY_NAME_TOKENS else 0.0


def _score_key(cols: tuple[str, ...], cur: list[dict[str, Any]], ref: list[dict[str, Any]]) -> float | None:
    def keys(rows):
        out = []
        for r in rows:
            parts = [_canon(r.get(c)) for c in cols]
            out.append("\x1f".join(parts) if all(parts) else "")
        return out

    stats = []
    for rows in (cur, ref):
        ks = keys(rows)
        filled = [k for k in ks if k]
        if not rows or not filled:
            return None
        stats.append((len(filled) / len(rows), len(set(filled)) / len(filled), set(filled)))
    (c1, u1, s1), (c2, u2, s2) = stats
    if min(c1, c2) < KEY_MIN_COVERAGE or min(u1, u2) < KEY_MIN_UNIQUENESS:
        return None
    overlap = len(s1 & s2) / len(s1 | s2)
    if overlap < KEY_MIN_OVERLAP:
        return None
    return min(c1, c2) * min(u1, u2) * (0.5 + 0.5 * overlap) + sum(_name_bonus(c) for c in cols) / len(cols)


def detect_key(cur: list[dict[str, Any]], ref: list[dict[str, Any]], columns: list[str]) -> tuple[str, ...] | None:
    """Best identifier (one field, else a pair) shared by both runs, or None."""
    singles: list[tuple[float, str]] = []
    wide: list[tuple[float, str]] = []
    for col in columns:
        cov, uniq, _, mean_len = _column_stats(cur, col)
        if cov < KEY_MIN_COVERAGE:
            continue
        if mean_len > 80:  # URLs, descriptions: unique but not identifiers
            continue
        score = _score_key((col,), cur, ref)
        if score is not None:
            singles.append((score, col))
        else:
            wide.append((uniq, col))
    if singles:
        return (max(singles)[1],)
    # No single field is unique: look for a pair of well-filled fields that together are.
    wide.sort(reverse=True)
    best: tuple[float, tuple[str, ...]] | None = None
    top = [c for _, c in wide[:8]]
    for i, a in enumerate(top):
        for b in top[i + 1:]:
            score = _score_key((a, b), cur, ref)
            if score is not None and (best is None or score > best[0]):
                best = (score, (a, b))
    return best[1] if best else None


# ── diff ────────────────────────────────────────────────────────────────────

def _index(rows: list[dict[str, Any]], key: tuple[str, ...]) -> tuple[dict[str, dict[str, Any]], int, set[str]]:
    """key text → row, rows without a full key, and the keys that repeat (dropped from the index)."""
    seen: dict[str, dict[str, Any]] = {}
    dupes: set[str] = set()
    missing = 0
    for r in rows:
        parts = [_canon(r.get(c)) for c in key]
        if not all(parts):
            missing += 1
            continue
        k = _KEY_SEP.join(parts)
        if k in seen:
            dupes.add(k)
        seen[k] = r
    for k in dupes:
        del seen[k]
    return seen, missing, dupes


def diff_object(
    name: str,
    cur_snap: dict[str, Any],
    ref_snap: dict[str, Any],
    settings: dict[str, Any],
) -> dict[str, Any]:
    """Row-aligned diff of one object. ``status`` explains why a diff could not be made."""
    cur, ref = cur_snap.get("rows") or [], ref_snap.get("rows") or []
    base: dict[str, Any] = {"object": name, "rows_ref": len(ref), "rows_cur": len(cur)}
    if not (cur_snap.get("complete") and ref_snap.get("complete")):
        limit = int(settings.get("max_rows") or DEFAULTS["max_rows"])
        return {**base, "status": "partial",
                "note": f"`{name}` was not read in full in this or the reference run (sampled, or more than "
                        f"{limit:,} rows), so rows cannot be matched one-to-one. Use `--sample-size 0`, and raise "
                        f"`drift.data_diff.max_rows` if it has more rows than that and memory allows."}
    if not cur or not ref:
        return {**base, "status": "empty", "note": f"`{name}` has no rows in one of the runs."}

    ignore = {str(i) for i in settings.get("ignore_fields") or []}
    cur_cols = {c for r in cur for c in r}
    ref_cols = {c for r in ref for c in r}
    shared = sorted(c for c in cur_cols & ref_cols if c not in ignore and leaf_name(c) not in ignore)

    configured = (settings.get("keys") or {}).get(name)
    if configured:
        key = tuple([configured] if isinstance(configured, str) else configured)
        if not all(c in cur_cols and c in ref_cols for c in key):
            return {**base, "status": "no_key",
                    "note": f"Configured key {list(key)} for `{name}` is missing from one of the runs."}
        key_source = "configured"
    else:
        key = detect_key(cur, ref, shared)
        key_source = "detected"
    if key is None:
        return {**base, "status": "no_key",
                "note": f"No identifier field found for `{name}` (needs a field that is filled and unique on "
                        f"nearly every row, with the same values in both runs). Set one with "
                        f"`drift.data_diff.keys`."}

    cur_ix, cur_missing, cur_dupes = _index(cur, key)
    ref_ix, ref_missing, ref_dupes = _index(ref, key)
    unreliable = cur_dupes | ref_dupes  # a key repeated in either run cannot be matched one-to-one
    added = sorted(set(cur_ix) - set(ref_ix) - unreliable)
    removed = sorted(set(ref_ix) - set(cur_ix) - unreliable)
    matched = sorted((set(cur_ix) & set(ref_ix)) - unreliable)
    compare_cols = [c for c in shared if c not in key]

    cap = int(settings.get("max_changes") or DEFAULTS["max_changes"])
    changes: list[dict[str, Any]] = []
    changed_cells = 0
    by_field: dict[str, Counter] = {}
    changed_rows = 0
    for k in matched:
        a, b = ref_ix[k], cur_ix[k]
        row_changed = False
        for col in compare_cols:
            old, new = a.get(col), b.get(col)
            co, cn = _canon(old), _canon(new)
            if co == cn:
                continue
            row_changed = True
            if not co:
                kind = "filled"
            elif not cn:
                kind = "cleared"
            elif co.strip() == cn.strip():
                kind = "whitespace"
            else:
                kind = "changed"
            by_field.setdefault(col, Counter())[kind] += 1
            changed_cells += 1
            if len(changes) < cap:  # counts stay exact; the list is capped so memory stays bounded
                changes.append({"key": k.replace(_KEY_SEP, " | "), "field": col, "kind": kind,
                                "old": _display(old), "new": _display(new)})
        changed_rows += row_changed

    fields = sorted(
        ({"field": f, "cells": sum(c.values()), **{k: c.get(k, 0) for k in ("changed", "filled", "cleared",
                                                                            "whitespace")}}
         for f, c in by_field.items()), key=lambda d: (-d["cells"], d["field"]))
    return {
        **base,
        "status": "ok",
        "key": list(key),
        "key_source": key_source,
        "matched": len(matched),
        "added": len(added),
        "removed": len(removed),
        "changed_rows": changed_rows,
        "unchanged_rows": len(matched) - changed_rows,
        "changed_pct": round(changed_rows / len(matched) * 100, 2) if matched else 0.0,
        "changed_cells": changed_cells,
        "changes_truncated": changed_cells > len(changes),
        "by_field": fields,
        "added_keys": [k.replace(_KEY_SEP, " | ") for k in added],
        "removed_keys": [k.replace(_KEY_SEP, " | ") for k in removed],
        "duplicate_keys": len(unreliable),
        "rows_without_key": cur_missing + ref_missing,
        "fields_compared": len(compare_cols),
        "changes": changes,
    }


def build_data_drift(
    current: dict[str, dict[str, Any]],
    reference: dict[str, dict[str, Any]] | None,
    settings: dict[str, Any],
    *,
    reference_tag: str | None = None,
) -> dict[str, Any] | None:
    """
    Data drift between two row snapshots (``{object: snapshot_object(...)}``), or None
    when disabled or there is no reference snapshot.
    """
    if not settings.get("enabled", True):
        return None
    if reference is None:
        return {"reference": reference_tag, "objects": [], "summary": _summary([]),
                "notes": ["The reference run has no stored rows (it was saved before data diff existed, or with "
                          "`--no-data-diff`). Re-run the reference once; later runs can then be compared."]}
    objects, notes = [], []
    for name in current:
        if name not in reference:
            continue  # a new object is schema drift, not data drift
        result = diff_object(name, current[name], reference[name], settings)
        if result["status"] != "ok":
            notes.append(result["note"])
        objects.append(result)
    return {"reference": reference_tag, "settings": {k: settings[k] for k in ("warn_changed_pct", "fail_changed_pct")},
            "objects": objects, "summary": _summary(objects), "notes": notes}


def _summary(objects: list[dict[str, Any]]) -> dict[str, Any]:
    ok = [o for o in objects if o["status"] == "ok"]
    return {
        "objects_compared": len(ok),
        "rows_added": sum(o["added"] for o in ok),
        "rows_removed": sum(o["removed"] for o in ok),
        "rows_changed": sum(o["changed_rows"] for o in ok),
        "cells_changed": sum(o["changed_cells"] for o in ok),
        "has_changes": any(o["added"] or o["removed"] or o["changed_cells"] for o in ok),
    }


def severity_for(obj: dict[str, Any], settings: dict[str, Any]) -> str:
    """info unless the share of changed rows crosses a configured warn/fail threshold."""
    pct = obj.get("changed_pct", 0.0)
    fail, warn = settings.get("fail_changed_pct"), settings.get("warn_changed_pct")
    if fail is not None and pct >= float(fail):
        return "fail"
    if warn is not None and pct >= float(warn):
        return "warn"
    return "info"


def finding_for(obj: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any] | None:
    """The drift-report finding that summarises one object's data changes."""
    if obj.get("status") != "ok" or not (obj["changed_cells"] or obj["added"] or obj["removed"]):
        return None
    top = ", ".join(f"{f['field']} ({f['cells']:,})" for f in obj["by_field"][:3])
    parts = []
    if obj["changed_cells"]:
        parts.append(f"{obj['changed_rows']:,} of {obj['matched']:,} matched rows ({obj['changed_pct']:.1f}%) have "
                     f"changed values — {obj['changed_cells']:,} cell(s) in {len(obj['by_field'])} field(s)"
                     + (f"; most: {top}" if top else ""))
    if obj["added"] or obj["removed"]:
        parts.append(f"{obj['added']:,} row(s) added, {obj['removed']:,} removed (by {', '.join(obj['key'])})")
    warn, fail = settings.get("warn_changed_pct"), settings.get("fail_changed_pct")
    threshold = ("changed rows ≥ " + (f"{fail}% fail" if fail is not None else "") +
                 (" / " if fail is not None and warn is not None else "") +
                 (f"{warn}% warn" if warn is not None else "")) if (warn is not None or fail is not None) \
        else "reported (no threshold set)"
    return {
        "kind": "data_changes", "metric": "data", "object": obj["object"], "field": ", ".join(obj["key"]),
        "severity": severity_for(obj, settings), "delta_pct": obj["changed_pct"],
        "rule": {"scope": "builtin", "threshold": threshold, "source": "rule"},
        "message": f"{obj['object']}: " + "; ".join(parts) + ".",
        "how": "Rows of the two runs are matched on the identifier field (not line number); every cell that "
               "differs between matched rows is listed under Data Changes.",
    }


def _csv_safe(value: Any) -> Any:
    """Stop spreadsheets from running a cell as a formula (=, +, -, @, tab, CR at the start)."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def changes_csv_rows(data_drift: dict[str, Any]) -> list[list[str]]:
    """Flat table of the listed changes (header first) for the CSV artifact. Cells are formula-safe."""
    rows = _changes_csv_raw(data_drift)
    return [rows[0]] + [[_csv_safe(c) for c in r] for r in rows[1:]]


def _changes_csv_raw(data_drift: dict[str, Any]) -> list[list[str]]:
    rows = [["object", "key_field", "key", "change", "field", "before", "after"]]
    for o in data_drift.get("objects", []):
        if o.get("status") != "ok":
            continue
        kf = ", ".join(o["key"])
        rows += [[o["object"], kf, c["key"], c["kind"], c["field"], c["old"], c["new"]] for c in o["changes"]]
        rows += [[o["object"], kf, k, "row_added", "", "", ""] for k in o["added_keys"]]
        rows += [[o["object"], kf, k, "row_removed", "", "", ""] for k in o["removed_keys"]]
    return rows


def trim_for_json(data_drift: dict[str, Any], max_changes: int) -> dict[str, Any]:
    """Copy of the data drift with at most ``max_changes`` changed cells per object (flagged when cut)."""
    out = dict(data_drift)
    objs = []
    for o in data_drift.get("objects", []):
        o = dict(o)
        if len(o.get("changes", [])) > max_changes:
            o["changes"] = o["changes"][:max_changes]
            o["changes_truncated"] = True
        objs.append(o)
    out["objects"] = objs
    return out
