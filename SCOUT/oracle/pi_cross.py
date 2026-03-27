"""pi_cross: Cross-catalog consistency oracle.

For the same operation, do all catalogs produce semantically equivalent outcomes?
"""
import logging
import re
from itertools import combinations
from typing import Dict, List, Optional

from sonar.model.trace import ExecutionTrace
from sonar.model.violation import Violation
from sonar.oracle.pfs import compute_pfs, extract_precision, is_timestamp_probe

logger = logging.getLogger(__name__)

# Gravitino error codes
_REJECT_CODES = {1001, 1003, 1006}  # IllegalArgument, NoSuchEntity, NotSupported


def _classify_outcome(trace: ExecutionTrace) -> str:
    """Classify a trace outcome as accept/reject/partial.

    If the runner detected a semantic deviation via pi_layer (e.g., silent
    type precision loss) on an otherwise-accepted operation, semantic_outcome
    is set to "partial" and takes priority over the raw response code.
    """
    if trace.semantic_outcome is not None:
        return trace.semantic_outcome
    code = trace.fed_response_code
    if code == 0:
        return "accept"
    if code in _REJECT_CODES:
        return "reject"
    # Gravitino application-level error codes are 4-digit (1000+).
    # Any unknown Gravitino code is a rejection, not a partial.
    if code >= 1000:
        return "reject"
    # HTTP error codes from non-Gravitino platforms (UC, Polaris)
    if 400 <= code < 500:
        return "reject"
    if code >= 500:
        return "partial"
    return "reject"


def _compute_divergent_pairs(
    outcomes: Dict[str, str],
) -> List[Dict[str, str]]:
    pairs = []
    catalogs = list(outcomes.keys())
    for a, b in combinations(catalogs, 2):
        if outcomes[a] != outcomes[b]:
            pairs.append({
                "catalog_a": a,
                "outcome_a": outcomes[a],
                "catalog_b": b,
                "outcome_b": outcomes[b],
            })
    return pairs


def _classify_divergence(outcomes: Dict[str, str]) -> str:
    values = set(outcomes.values())
    if values == {"accept", "reject"}:
        return "accept_reject_split"
    if "partial" in values:
        return "partial_divergence"
    return "behavioral_divergence"


def _extract_timestamp_pfs(
    probe_id: str,
    traces_by_catalog: Dict[str, ExecutionTrace],
) -> Optional[Dict[str, any]]:
    """Compute per-catalog PFS for timestamp probes.

    Handles two probe shapes:
    1. Type-conversion probes: s1_type_<from>_timestamp[_tz]
    2. Timestamp precision probes: s1_op_timestampPrecision

    Returns a dict with per-catalog PFS values and detail, or None
    if the probe does not target a timestamp type.
    """
    # Determine input type and column name based on probe shape
    is_precision_probe = "timestampPrecision" in probe_id
    if is_precision_probe:
        input_type = "timestamp"
        col_name = "ts_col"
    else:
        m = re.match(r"s1_type_(.+?)_(?:timestamp(?:_tz)?)", probe_id)
        if not m:
            return None
        input_type = "timestamp_tz" if "timestamp_tz" in probe_id else "timestamp"
        col_name = "test_col"

    pfs_data: Dict[str, any] = {}
    for catalog, trace in traces_by_catalog.items():
        if trace.fed_response_code != 0:
            pfs_data[catalog] = {"outcome": "reject", "pfs": None}
            continue

        body = trace.fed_response_body or {}
        columns = (
            body.get("table", {}).get("columns", [])
            or body.get("columns", [])
        )
        result_type = ""
        for col in columns:
            if isinstance(col, dict) and col.get("name", "").lower() == col_name:
                result_type = col.get("type", "")
                break

        if not result_type:
            pfs_data[catalog] = {"outcome": "accept", "pfs": None}
            continue

        pfs_val = compute_pfs(input_type, result_type)
        pfs_data[catalog] = {
            "outcome": "accept",
            "pfs": pfs_val,
            "stored_type": result_type,
            "d_input": extract_precision(input_type),
            "d_preserved": extract_precision(result_type),
        }

    if any(v.get("pfs") is not None for v in pfs_data.values()):
        return pfs_data
    return None


def evaluate_pi_cross(
    probe_id: str,
    traces_by_catalog: Dict[str, ExecutionTrace],
) -> Optional[Violation]:
    """Evaluate cross-catalog consistency for a single probe operation.

    Returns a Violation if catalogs disagree on accept/reject/partial,
    or None if all outcomes are unanimous.
    """
    if len(traces_by_catalog) < 2:
        return None

    outcomes = {
        catalog: _classify_outcome(trace)
        for catalog, trace in traces_by_catalog.items()
    }

    unique_outcomes = set(outcomes.values())
    if len(unique_outcomes) <= 1:
        return None

    divergent_pairs = _compute_divergent_pairs(outcomes)
    classification = _classify_divergence(outcomes)

    delta: Dict[str, any] = {"divergent_pairs": divergent_pairs}

    # Annotate with PFS for timestamp probes
    pfs_data = _extract_timestamp_pfs(probe_id, traces_by_catalog)
    if pfs_data is not None:
        delta["pfs"] = pfs_data

    logger.info(
        "pi_cross VIOLATION probe=%s outcomes=%s class=%s",
        probe_id, outcomes, classification,
    )

    return Violation(
        probe_id=probe_id,
        predicate="pi_cross",
        expected="unanimous outcome across catalogs",
        observed=outcomes,
        delta=delta,
        traces=list(traces_by_catalog.values()),
        classification=classification,
    )
