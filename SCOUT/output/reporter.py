"""Structured output reporter for SONAR results."""
import csv
import json
import logging
import os
from collections import defaultdict
from typing import Dict, List, Optional

from sonar.model.trace import ExecutionTrace, Probe
from sonar.model.violation import Violation
from sonar.oracle.pfs import compute_pfs_from_columns

logger = logging.getLogger(__name__)

# Gravitino application-level error codes (not HTTP status codes).
# These appear in the JSON response body {"code": <N>, ...} and must be checked
# before HTTP range comparisons to avoid misclassifying them as 5xx server errors.
_GRAVITINO_REJECT_CODES = {
    1001,  # ILLEGAL_ARGUMENTS_CODE
    1002,  # INTERNAL_ERROR_CODE (backend rejected op, wrapped as internal)
    1003,  # NOT_FOUND_CODE
    1004,  # ALREADY_EXISTS_CODE
    1005,  # NON_EMPTY_CODE
    1006,  # UNSUPPORTED_OPERATION_CODE
    1007,  # CONNECTION_FAILED_CODE
    1008,  # FORBIDDEN_CODE
    1009,  # NOT_IN_USE_CODE
    1010,  # IN_USE_CODE
    1100,  # UNKNOWN_ERROR_CODE
}


def _classify_outcome(code: int) -> str:
    """Classify a response code as accept/reject/partial.

    Gravitino returns application-level codes (1000-1100) in the response body,
    not HTTP status codes. These must be checked before HTTP range comparisons
    to avoid misclassifying them as 5xx server errors.
    """
    if code == 0:
        return "accept"
    # Gravitino application-level codes: all are semantic rejections
    if code in _GRAVITINO_REJECT_CODES:
        return "reject"
    # HTTP status codes for non-Gravitino platforms (UC OSS, Polaris)
    if 200 <= code < 300:
        return "accept"
    if 400 <= code < 500:
        return "reject"
    if code >= 500:
        return "partial"
    return "reject"


def write_results(violations: List[Violation], output_dir: str,
                  all_traces: Optional[List[ExecutionTrace]] = None,
                  all_probes: Optional[List[Probe]] = None) -> None:
    """Write structured violation report.

    Output files:
    - violations.json: Full violation records
    - summary.csv: One row per probe with outcome columns
    - divergence_matrix.csv: Catalog x operation acceptance matrix
    - report.md: Human-readable summary
    - probe_outcomes.csv: All probe results (accept/reject) — written when traces provided
    - all_traces.json: Raw trace data for all probes
    """
    os.makedirs(output_dir, exist_ok=True)

    _write_violations_json(violations, output_dir)
    _write_summary_csv(violations, output_dir)
    _write_divergence_matrix(violations, output_dir, all_probes, all_traces)
    _write_report(violations, output_dir, all_traces, all_probes)

    if all_traces is not None:
        _write_all_traces_json(all_traces, output_dir)
    if all_traces is not None and all_probes is not None:
        _write_probe_outcomes_csv(all_probes, all_traces, output_dir)
        _write_pfs_summary(all_probes, all_traces, output_dir)

    logger.info("Results written to %s", output_dir)


def _write_violations_json(violations: List[Violation], output_dir: str) -> None:
    path = os.path.join(output_dir, "violations.json")
    data = [v.to_dict() for v in violations]
    with open(path, "w") as f:
        json.dump(data, f, indent=2, default=str)
    logger.info("Wrote %d violations to %s", len(data), path)


def _write_summary_csv(violations: List[Violation], output_dir: str) -> None:
    path = os.path.join(output_dir, "summary.csv")
    with open(path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([
            "probe_id", "predicate", "classification",
            "expected", "observed",
        ])
        for v in violations:
            writer.writerow([
                v.probe_id,
                v.predicate,
                v.classification,
                str(v.expected),
                str(v.observed),
            ])
    logger.info("Wrote summary to %s", path)


def _write_divergence_matrix(violations: List[Violation], output_dir: str,
                              all_probes: Optional[List[Probe]] = None,
                              all_traces: Optional[List[ExecutionTrace]] = None) -> None:
    """Build a matrix of operation x catalog with accept/reject/partial outcomes."""
    path = os.path.join(output_dir, "divergence_matrix.csv")

    # Collect all pi_cross violations
    cross_violations = [v for v in violations if v.predicate == "pi_cross"]

    if cross_violations:
        # Gather all catalogs and operations from violations
        all_catalogs: set = set()
        matrix: Dict[str, Dict[str, str]] = {}
        for v in cross_violations:
            observed = v.observed
            if isinstance(observed, dict):
                for catalog, outcome in observed.items():
                    all_catalogs.add(catalog)
                matrix[v.probe_id] = observed

        catalogs_sorted = sorted(all_catalogs)

        with open(path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["operation"] + catalogs_sorted)
            for op, outcomes in sorted(matrix.items()):
                row = [op] + [outcomes.get(c, "N/A") for c in catalogs_sorted]
                writer.writerow(row)

        logger.info("Wrote divergence matrix to %s", path)
        return

    # No pi_cross violations — build matrix from all_probes/all_traces if provided
    if all_probes and all_traces:
        # Collect all catalogs
        all_catalogs_set: set = set()
        # Map: base_op_key -> {catalog -> outcome}
        matrix_from_traces: Dict[str, Dict[str, str]] = {}
        for probe, trace in zip(all_probes, all_traces):
            catalog = probe.target_catalog
            all_catalogs_set.add(catalog)
            base_key = probe.id
            if base_key.endswith(f"_{catalog}"):
                base_key = base_key[: -len(f"_{catalog}")]
            outcome = _classify_outcome(trace.fed_response_code)
            if base_key not in matrix_from_traces:
                matrix_from_traces[base_key] = {}
            matrix_from_traces[base_key][catalog] = outcome

        catalogs_sorted = sorted(all_catalogs_set)

        with open(path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["operation"] + catalogs_sorted)
            for op, outcomes in sorted(matrix_from_traces.items()):
                row = [op] + [outcomes.get(c, "N/A") for c in catalogs_sorted]
                writer.writerow(row)

        logger.info("Wrote divergence matrix (from traces) to %s", path)
        return

    # Fallback: empty matrix
    with open(path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["operation"])
    logger.info("Wrote empty divergence matrix to %s", path)


def _write_all_traces_json(traces: List[ExecutionTrace], output_dir: str) -> None:
    path = os.path.join(output_dir, "all_traces.json")
    data = [t.to_dict() for t in traces]
    with open(path, "w") as f:
        json.dump(data, f, indent=2, default=str)
    logger.info("Wrote %d traces to %s", len(data), path)


def _compute_probe_pfs(probe: Probe, trace: ExecutionTrace):
    """Compute PFS for a probe if it involves a timestamp target type.

    Handles two probe shapes:
    1. Type-conversion probes (from_type/to_type params) — S1 type widening
    2. Timestamp precision probes (pfs_check param) — dedicated PFS probe

    Returns (pfs_value, pfs_detail) or (None, None).
    """
    if trace.fed_response_code != 0:
        return None, None

    params = probe.operation.params
    body = trace.fed_response_body or {}
    columns = body.get("table", {}).get("columns", []) or body.get("columns", [])

    # Shape 2: dedicated timestamp precision probe (pfs_check=True)
    if params.get("pfs_check"):
        col_name = params.get("pfs_column", "ts_col")
        input_type = params.get("pfs_input_type", "timestamp")
        result_type = ""
        for col in columns:
            if isinstance(col, dict) and col.get("name", "").lower() == col_name.lower():
                result_type = col.get("type", "")
                break
        if not result_type:
            return None, None
        result = compute_pfs_from_columns(input_type, input_type, result_type)
        if result is None:
            return None, None
        return result

    # Shape 1: type-conversion probe (from_type → to_type)
    from_type = params.get("from_type", "")
    to_type = params.get("to_type", "")
    if not from_type or not to_type:
        return None, None

    col_name = params.get("column", "test_col")
    result_type = ""
    for col in columns:
        if isinstance(col, dict) and col.get("name", "").lower() == col_name.lower():
            result_type = col.get("type", "")
            break
    if not result_type:
        return None, None

    result = compute_pfs_from_columns(from_type, to_type, result_type)
    if result is None:
        return None, None
    return result


def _write_probe_outcomes_csv(probes: List[Probe], traces: List[ExecutionTrace],
                               output_dir: str) -> None:
    """Write per-probe accept/reject classification with optional PFS."""
    path = os.path.join(output_dir, "probe_outcomes.csv")
    with open(path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([
            "probe_id", "strategy", "operation", "catalog",
            "response_code", "outcome", "pfs", "error_message",
        ])
        for probe, trace in zip(probes, traces):
            code = trace.fed_response_code
            outcome = _classify_outcome(code)
            error_msg = ""
            if outcome != "accept":
                body = trace.fed_response_body
                if isinstance(body, dict):
                    error_msg = body.get("message", body.get("error", str(body)))
                else:
                    error_msg = str(body)

            pfs_val, _ = _compute_probe_pfs(probe, trace)

            writer.writerow([
                probe.id,
                probe.strategy,
                probe.operation.name,
                probe.target_catalog,
                code,
                outcome,
                pfs_val if pfs_val is not None else "",
                error_msg[:200] if error_msg else "",
            ])
    logger.info("Wrote probe outcomes to %s", path)


def _write_report(violations: List[Violation], output_dir: str,
                  all_traces: Optional[List[ExecutionTrace]] = None,
                  all_probes: Optional[List[Probe]] = None) -> None:
    path = os.path.join(output_dir, "report.md")

    by_predicate: Dict[str, List[Violation]] = defaultdict(list)
    for v in violations:
        by_predicate[v.predicate].append(v)

    by_classification: Dict[str, int] = defaultdict(int)
    for v in violations:
        by_classification[v.classification] += 1

    # Compute per-probe outcomes from traces
    probe_outcomes: Dict[str, str] = {}
    if all_probes and all_traces:
        for probe, trace in zip(all_probes, all_traces):
            probe_outcomes[probe.id] = _classify_outcome(trace.fed_response_code)

    accept_count = sum(1 for o in probe_outcomes.values() if o == "accept")
    reject_count = sum(1 for o in probe_outcomes.values() if o == "reject")
    partial_count = sum(1 for o in probe_outcomes.values() if o == "partial")

    with open(path, "w") as f:
        f.write("# SONAR Run Report\n\n")
        f.write(f"**Total violations**: {len(violations)}\n\n")

        if probe_outcomes:
            f.write("## Probe Outcomes Summary\n\n")
            f.write(f"- **Total probes run**: {len(probe_outcomes)}\n")
            f.write(f"- **Accepted**: {accept_count}\n")
            f.write(f"- **Rejected**: {reject_count}\n")
            f.write(f"- **Partial (5xx)**: {partial_count}\n\n")

        f.write("## Violations by Predicate\n\n")
        for pred, vlist in sorted(by_predicate.items()):
            f.write(f"- **{pred}**: {len(vlist)}\n")
        if not by_predicate:
            f.write("- None\n")
        f.write("\n")

        f.write("## Violations by Classification\n\n")
        for cls, count in sorted(by_classification.items()):
            f.write(f"- **{cls}**: {count}\n")
        if not by_classification:
            f.write("- None\n")
        f.write("\n")

        if by_predicate.get("pi_cross"):
            f.write("## Cross-Catalog Divergence Details\n\n")
            for v in by_predicate["pi_cross"]:
                f.write(f"### {v.probe_id}\n")
                f.write(f"- Classification: {v.classification}\n")
                if isinstance(v.observed, dict):
                    for catalog, outcome in v.observed.items():
                        f.write(f"  - {catalog}: {outcome}\n")
                f.write("\n")

        # Per-probe details section
        if all_probes and all_traces:
            f.write("## Per-Probe Outcomes\n\n")
            f.write("| probe_id | operation | catalog | outcome | code |\n")
            f.write("|----------|-----------|---------|---------|------|\n")
            for probe, trace in zip(all_probes, all_traces):
                outcome = _classify_outcome(trace.fed_response_code)
                f.write(f"| {probe.id} | {probe.operation.name} | "
                        f"{probe.target_catalog} | {outcome} | "
                        f"{trace.fed_response_code} |\n")
            f.write("\n")

    logger.info("Wrote report to %s", path)


def _write_pfs_summary(probes: List[Probe], traces: List[ExecutionTrace],
                        output_dir: str) -> None:
    """Write a CSV summarizing PFS for all timestamp-related probes."""
    path = os.path.join(output_dir, "pfs_summary.csv")
    rows = []
    for probe, trace in zip(probes, traces):
        pfs_val, pfs_detail = _compute_probe_pfs(probe, trace)
        if pfs_val is not None:
            rows.append({
                "probe_id": probe.id,
                "catalog": probe.target_catalog,
                "input_type": pfs_detail["input_type"],
                "stored_type": pfs_detail["stored_type"],
                "d_input": pfs_detail["d_input"],
                "d_preserved": pfs_detail["d_preserved"],
                "pfs": pfs_val,
            })

    if not rows:
        return

    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "probe_id", "catalog", "input_type", "stored_type",
            "d_input", "d_preserved", "pfs",
        ])
        writer.writeheader()
        writer.writerows(rows)
    logger.info("Wrote PFS summary (%d entries) to %s", len(rows), path)
