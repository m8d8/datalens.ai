"""
Core analysis engine — the library-first entry point.

analyze(source_spec, config) -> AnalysisResult

This module is CLI-agnostic: no print(), no sys.exit(), no implicit filesystem assumptions.
The CLI and future web service are thin callers of this engine.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from datalens.ai.service import run_ai_insights
from datalens.config import Config
from datalens.connectors.registry import get_connector
from datalens.contract import load_expected_schemas, validate_contract
from datalens.drift import DriftRules, build_drift_report, extract_metrics
from datalens.drift.data_diff import build_data_drift, data_diff_settings, snapshot_object
from datalens.drift.metrics import extract_categories
from datalens.history.diff import detect_drift
from datalens.profiling.decision import (
    build_decision_layer,
    refresh_drift_driver,
    refresh_next_steps,
)
from datalens.profiling.insights import build_insights
from datalens.profiling.joins import analyze_joins
from datalens.profiling.masking import (
    mask_schema,
    raw_values_for_masked_fields,
    scrub,
)
from datalens.profiling.patterns import analyze_patterns
from datalens.profiling.pii import detect_pii_in_schema, get_pii_summary
from datalens.profiling.quality import compute_schema_quality
from datalens.profiling.relationships import analyze_relationships
from datalens.profiling.sampler import ProfileScratch, profile_source
from datalens.profiling.statistics import compute_statistics_summary
from datalens.report.html_report import generate_html_report
from datalens.report.summary import generate_summary


@dataclass
class AnalysisResult:
    """Result of a schema analysis run."""

    # Core artifacts
    schema_json: dict[str, Any]
    """Per-object field statistics in the §3 JSON contract."""

    summary_md: str
    """Markdown schema summary."""

    html_report: str
    """Self-contained interactive HTML report."""

    # Metadata
    version_tag: str
    """Run version/tag (timestamp or user-provided)."""

    objects_analyzed: list[str]
    """Names of objects (collections/tables/files) analyzed."""

    total_fields: int
    """Total fields discovered across all objects."""

    total_sampled: int
    """Total records sampled across all objects."""

    # Phase 3: Advanced analytics
    quality: dict[str, Any] | None = None
    """Data Quality Index (DQI) per object and overall."""

    pii_summary: dict[str, Any] | None = None
    """PII detection summary with high-risk fields."""

    statistics: dict[str, Any] | None = None
    """Numeric and temporal field statistics."""

    relationships: dict[str, Any] | None = None
    """Detected field relationships and potential foreign keys."""

    patterns: dict[str, Any] | None = None
    """Per-field value-shape / identifier pattern detections."""

    joins: dict[str, Any] | None = None
    """Primary keys, cross-object FK candidates, value-overlap joins, nested relationships."""

    insights: dict[str, Any] | None = None
    """Deterministic data story, SWOT, content universe, recommendations, AI readiness."""

    decision: dict[str, Any] | None = None
    """v2 decision layer: health verdict, compliance scorecard, fitness, action plan."""

    diff: dict[str, Any] | None = None
    """Schema drift vs. a previous run (summary form), if a previous run was supplied."""

    schema_drift_json: dict[str, Any] | None = None
    """Machine-readable schema-drift artifact (objects/fields/types) for CI/CD, if drift was computed."""

    coverage_drift_json: dict[str, Any] | None = None
    """Machine-readable coverage-drift artifact (per-field %-change + threshold breaches), if drift was computed."""

    drift_report: dict[str, Any] | None = None
    """Drift vs the reference (previous run, baseline or rolling band): every finding with its rule."""

    metrics: dict[str, float] | None = None
    """Flat run metrics (row counts, coverage, scores…) saved to history for rolling baselines."""

    row_snapshot: dict[str, Any] | None = None
    """Row-level snapshot (masked, flattened) saved to history so a later run can diff values against this one."""

    data_drift: dict[str, Any] | None = None
    """Row-aligned value changes vs the reference run (added/removed rows, changed cells), if it had stored rows."""

    contract: dict[str, Any] | None = None
    """BYOS: conformance of this run to the expected schema(s), with every check."""

    categories: dict[str, list[str]] | None = None
    """Values of category-like fields, saved to history so rolling mode knows which values are normal."""

    # Optional
    ai_insights: dict[str, Any] | None = None
    """AI-generated insights (only if AI provider configured)."""

    ai_insights_md: str | None = None
    """AI insights as markdown (companion to ai_insights)."""

    warnings: list[str] = field(default_factory=list)
    """Any warnings encountered during analysis."""


def _with_contract_rules(
    drift_cfg: dict[str, Any], expected: list[Any], schema_json: dict[str, Any]
) -> dict[str, Any]:
    """Merge x-datalens thresholds from expected schemas into the drift rules (config wins)."""
    if not expected:
        return drift_cfg
    from datalens.drift.rules import _merge

    names = [o["object"] for o in schema_json.get("objects", [])]
    contract_objects: dict[str, Any] = {}
    for exp in expected:
        entry = exp.drift_rules()
        if not entry:
            continue
        targets = [exp.object] if exp.object else names
        for name in targets:
            contract_objects[name] = _merge(contract_objects.get(name, {}), entry)
    merged = dict(drift_cfg or {})
    merged["objects"] = _merge(contract_objects, merged.get("objects") or {})
    return merged


def analyze(
    source_spec: dict[str, Any],
    config: Config | None = None,
    *,
    previous_schema: dict[str, Any] | None = None,
    history_runs: list[dict[str, Any]] | None = None,
    drift_mode: str | None = None,
    reference_tag: str | None = None,
    reference_rows: dict[str, Any] | None = None,
) -> AnalysisResult:
    """
    Run schema analysis on a data source.

    Args:
        source_spec: Source specification dict with keys:
            - source: "file" | "mongodb" | "s3" | "http" | ...
            - For file: path, root (optional), sheets (optional)
            - For mongodb: db, collections or objects (list of "coll|query -> tag")
            - ... (see CLI grammar for full spec)
        config: Optional Config object. If None, uses defaults.
        previous_schema: Optional schema JSON from a prior run (the reference:
            previous run or fixed baseline). When provided, drift is computed
            and the decision layer is derived from it.
        history_runs: Optional earlier runs, newest first, as returned by
            ``HistoryStore.load_runs()`` — needed for ``rolling`` mode.
        drift_mode: "previous" | "baseline:<tag>" | "rolling". Defaults to
            ``config.drift["compare_to"]`` (or "previous").
        reference_tag: Version tag of ``previous_schema``, shown in the report.
        reference_rows: Row snapshot of the reference run (``HistoryStore.load_rows()``); when
            given, values of the same rows are diffed (see ``datalens.drift.data_diff``).

    Returns:
        AnalysisResult with schema JSON, summary, HTML report, and metadata.

    Raises:
        ValueError: If source_spec is invalid or missing required fields.
        ConnectionError: If unable to connect to the data source.
    """
    config = config or Config()

    # Get the appropriate connector
    connector = get_connector(source_spec, config)

    try:
        connector.connect()

        # Profile the source. The scratch keeps exact value hashes and a row
        # sample in memory only (never written to disk or the report).
        scratch = ProfileScratch()
        schema_json = profile_source(connector, config, scratch=scratch)

        # Phase 3+: Advanced analytics
        patterns_data = analyze_patterns(schema_json)
        quality_data = compute_schema_quality(schema_json, patterns_data=patterns_data)
        pii_data = (
            detect_pii_in_schema(schema_json, ignore=config.pii_ignore, force=config.pii_force)
            if config.pii_detection else {}
        )
        pii_summary = get_pii_summary(pii_data) if pii_data else None
        statistics_data = compute_statistics_summary(schema_json)
        relationships_data = analyze_relationships(schema_json)
        joins_data = analyze_joins(schema_json, scratch=scratch)
        insights_data = build_insights(
            schema_json, quality_data, joins_data, patterns_data, pii_summary,
        )

        # Everything that leaves the process (HTML, schema JSON, history, AI) is
        # built from a masked copy: analytics above needed the raw values.
        if config.mask_pii:
            raw_pii = raw_values_for_masked_fields(schema_json, pii_data)
            schema_json, masked_fields = mask_schema(schema_json, pii_data)
            patterns_data = scrub(patterns_data, raw_pii)
            statistics_data = scrub(statistics_data, raw_pii)
            relationships_data = scrub(relationships_data, raw_pii)
            joins_data = scrub(joins_data, raw_pii)
            insights_data = scrub(insights_data, raw_pii)
        else:
            masked_fields = []
        if pii_summary is not None:
            pii_summary["masking_enabled"] = bool(config.mask_pii)
            pii_summary["masked_fields"] = masked_fields

        # Row snapshot for the data diff: masked here, while the PII detections are at hand.
        diff_settings = data_diff_settings(config.drift)
        row_snapshot = None
        # Rows are stored in history, so they are only kept when PII masking is active (detection on AND
        # masking on), unless the user opts in with drift.data_diff.store_unmasked_rows. Every detection is
        # masked here, not only the high-confidence ones that schema examples use.
        masking_active = bool(config.pii_detection and config.mask_pii)
        if scratch.diff_rows and (masking_active or diff_settings.get("store_unmasked_rows")):
            targets = ({obj: {d.field_path for d in dets} for obj, dets in (pii_data or {}).items()}
                       if masking_active else {})
            salt = str(diff_settings.get("_digest_salt") or "")
            row_snapshot = {
                name: snapshot_object(d["rows"], targets.get(name, ()), complete=d["complete"],
                                      total=d["total"], salt=salt)
                for name, d in scratch.diff_rows.items()
            }
        elif scratch.diff_rows:
            import logging

            logging.getLogger(__name__).warning(
                "Data Changes skipped: PII detection or masking is off, so stored rows would hold raw values. "
                "Set drift.data_diff.store_unmasked_rows: true to keep them anyway.")

        # Generate summary
        summary_md = generate_summary(schema_json, config)

        # Compute metadata
        objects_analyzed = [obj["object"] for obj in schema_json.get("objects", [])]
        total_fields = sum(len(obj.get("fields", [])) for obj in schema_json.get("objects", []))
        total_sampled = sum(obj.get("sampled", 0) for obj in schema_json.get("objects", []))

        # Schema drift vs. a previous run (if supplied)
        schema_diff = detect_drift(
            schema_json,
            previous_schema,
            coverage_thresholds=config.coverage_thresholds,
            report_reduction_exceeds=config.report_coverage_reduction_exceeds,
            report_increase_exceeds=config.report_coverage_increase_exceeds,
        )
        diff_summary = (
            {"summary": schema_diff.summary(), "has_drift": schema_diff.has_drift}
            if schema_diff is not None else None
        )

        # Build the result first (analytics computed exactly once above), then
        # derive the v2 decision layer from it.
        result = AnalysisResult(
            schema_json=schema_json,
            summary_md=summary_md,
            html_report="",  # filled in below
            version_tag=config.version_tag,
            objects_analyzed=objects_analyzed,
            total_fields=total_fields,
            total_sampled=total_sampled,
            quality=quality_data.to_dict() if quality_data else None,
            pii_summary=pii_summary,
            statistics=statistics_data,
            relationships=relationships_data,
            patterns=patterns_data,
            joins=joins_data,
            insights=insights_data,
            diff=diff_summary,
            schema_drift_json=schema_diff.to_schema_drift_json() if schema_diff is not None else None,
            coverage_drift_json=schema_diff.to_coverage_drift_json() if schema_diff is not None else None,
            warnings=[],
        )
        # Drift report (rules + optional learned baseline), computed on the
        # masked schema so it matches what history stores.
        # BYOS: expected schemas are validated, and their x-datalens thresholds
        # become drift rules for the objects they describe.
        expected = load_expected_schemas(config.expected_schemas) if config.expected_schemas else []
        result.contract = validate_contract(schema_json, expected)
        rules = DriftRules(_with_contract_rules(config.drift, expected, schema_json))
        mode = drift_mode or rules.compare_to
        runs = history_runs or []
        reference_metrics = next((r["metrics"] for r in runs if r.get("tag") == reference_tag), None)
        if reference_metrics is None and previous_schema is not None:
            reference_metrics = extract_metrics(previous_schema)

        fk_fields = {
            tuple(link["child"].split(".", 1)) for link in (joins_data or {}).get("referential_integrity", [])
        }

        def _drift(metrics: dict[str, float]) -> dict[str, Any] | None:
            return build_drift_report(
                schema_json, metrics, rules=rules, mode=mode, reference_tag=reference_tag,
                reference_schema=previous_schema, reference_metrics=reference_metrics,
                history=runs, reference_fields=fk_fields,
                data_drift=result.data_drift, data_settings=diff_settings,
            )

        result.row_snapshot = row_snapshot
        if previous_schema is not None and row_snapshot is not None:
            result.data_drift = build_data_drift(row_snapshot, reference_rows, diff_settings,
                                                 reference_tag=reference_tag)

        result.metrics = extract_metrics(schema_json, joins=joins_data, quality=result.quality)
        result.categories = extract_categories(schema_json, joins=joins_data)
        result.drift_report = _drift(result.metrics)
        result.decision = build_decision_layer(result, schema_diff)
        # Health depends on drift, so its own drift is evaluated afterwards.
        result.metrics["health||"] = result.decision["health_verdict"]["score"]
        if result.drift_report is not None:
            result.drift_report = _drift(result.metrics)
            refresh_drift_driver(result.decision, result.drift_report)

        # Optional AI insights (network / CLI — only when configured).
        ai_insights, ai_insights_md = run_ai_insights(result, config)
        if ai_insights is not None:
            result.ai_insights = ai_insights
            result.ai_insights_md = ai_insights_md
            refresh_next_steps(result, result.decision)  # merge AI suggestions into the plan
            if ai_insights.get("model_note"):
                result.warnings.append(ai_insights["model_note"])
            if not ai_insights.get("enabled"):
                result.warnings.append(
                    f"AI provider did not produce insights: {ai_insights.get('error', 'unknown')}"
                )

        # Generate HTML report from the ALREADY-computed analytics (no recompute).
        result.html_report = generate_html_report(
            schema_json,
            config,
            patterns_data=patterns_data,
            quality_data=quality_data,
            pii_data=pii_data,
            pii_summary=pii_summary,
            relationships_data=relationships_data,
            statistics_data=statistics_data,
            joins_data=joins_data,
            insights_data=insights_data,
            diff=schema_diff,
            previous_schema=previous_schema,
            decision=result.decision,
            drift_report=result.drift_report,
            data_drift=result.data_drift,
            contract=result.contract,
            history=history_runs,
            current_metrics=result.metrics,
            current_run_date=config.run_date,
            ai_insights=result.ai_insights,
            include_pii=config.pii_detection,
            include_quality=True,
            include_relationships=True,
            include_statistics=True,
        )

        return result

    finally:
        connector.close()
