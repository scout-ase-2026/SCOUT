"""pi_layer: Cross-layer consistency oracle.

Checks whether the federation API's view of a table matches
the backend store's direct view.
"""
import logging
from typing import Any, Dict, Optional

from sonar.model.trace import ExecutionTrace
from sonar.model.violation import Violation

logger = logging.getLogger(__name__)


def _normalize_type(t: str) -> str:
    """Normalize type names for comparison across layers."""
    t = t.lower().strip()
    mapping = {
        "int": "integer",
        "bigint": "long",
        "tinyint": "byte",
        "smallint": "short",
        "varchar": "string",
        "text": "string",
        "real": "float",
        "double precision": "double",
    }
    return mapping.get(t, t)


def _compare_columns(
    fed_columns: list, backend_columns: list
) -> Dict[str, Any]:
    """Compare column lists between federation and backend views."""
    diffs: Dict[str, Any] = {"missing_in_backend": [], "missing_in_federation": [],
                              "type_mismatches": []}

    fed_by_name = {c.get("name", ""): c for c in fed_columns}
    back_by_name = {c.get("name", ""): c for c in backend_columns}

    for name, fc in fed_by_name.items():
        if name not in back_by_name:
            diffs["missing_in_backend"].append(name)
        else:
            bc = back_by_name[name]
            fed_type = _normalize_type(str(fc.get("type", "")))
            back_type = _normalize_type(str(bc.get("type", bc.get("data_type", ""))))
            if fed_type != back_type:
                diffs["type_mismatches"].append({
                    "column": name,
                    "federation_type": fed_type,
                    "backend_type": back_type,
                })

    for name in back_by_name:
        if name not in fed_by_name:
            diffs["missing_in_federation"].append(name)

    return diffs


def evaluate_pi_layer(
    probe_id: str,
    trace: ExecutionTrace,
) -> Optional[Violation]:
    """Evaluate cross-layer consistency between federation and backend.

    Requires trace.backend_state to be populated.
    """
    if trace.backend_state is None:
        return None

    fed_body = trace.fed_response_body
    backend = trace.backend_state

    # Extract columns from federation response
    fed_columns = fed_body.get("table", {}).get("columns", [])
    if not fed_columns:
        fed_columns = fed_body.get("columns", [])

    backend_columns = backend.get("columns", [])

    if not fed_columns or not backend_columns:
        return None

    diffs = _compare_columns(fed_columns, backend_columns)

    has_diff = (
        diffs["missing_in_backend"]
        or diffs["missing_in_federation"]
        or diffs["type_mismatches"]
    )

    if not has_diff:
        return None

    logger.info(
        "pi_layer VIOLATION probe=%s diffs=%s", probe_id, diffs,
    )

    return Violation(
        probe_id=probe_id,
        predicate="pi_layer",
        expected="federation and backend views match",
        observed=diffs,
        delta=diffs,
        traces=[trace],
        classification="cross_layer_inconsistency",
    )
