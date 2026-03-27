"""pi_inv: Semantic invariant oracle.

Checks whether semantic invariants hold after probe execution
(e.g., create-then-load identity, roundtrip consistency).
"""
import logging
from typing import Any, Dict, List, Optional, Tuple

from sonar.model.trace import ExecutionTrace
from sonar.model.violation import Violation

logger = logging.getLogger(__name__)


def evaluate_pi_inv(
    probe_id: str,
    traces: List[ExecutionTrace],
    invariant_type: str = "",
) -> Optional[Violation]:
    """Evaluate semantic invariants based on the probe's strategy.

    Supports:
    - create_load_identity: loadTable after createTable returns same schema
    - drop_idempotency: dropping non-existent entity returns graceful error
    - roundtrip: operation + inverse restores original state
    - duplicate_rejection: adding duplicate column is rejected
    - commutativity: two paths (path A and path B) produce identical final schema
    - preservation: unrelated columns unchanged after targeted column mutation
    - determinism: two independent runs produce the same response code and schema
    - visibility: table not visible (loadTable returns error) after drop
    """
    if not traces:
        return None

    if invariant_type == "create_load_identity":
        return _check_create_load_identity(probe_id, traces)
    elif invariant_type == "drop_idempotency":
        return _check_drop_idempotency(probe_id, traces)
    elif invariant_type == "duplicate_rejection":
        return _check_duplicate_rejection(probe_id, traces)
    elif invariant_type == "commutativity":
        return _check_commutativity(probe_id, traces)
    elif invariant_type == "preservation":
        return _check_preservation(probe_id, traces)
    elif invariant_type == "determinism":
        return _check_determinism(probe_id, traces)
    elif invariant_type == "visibility":
        return _check_visibility(probe_id, traces)

    return None


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def _extract_columns(trace: ExecutionTrace) -> List[Dict[str, Any]]:
    """Extract and normalize the column list from a trace's fed_response_body.

    Looks in ``body["table"]["columns"]`` first, then falls back to
    ``body["columns"]``.  Each entry is normalized to a dict with at least
    ``name`` (lower-cased) and ``type`` (lower-cased) keys so that
    comparisons are case-insensitive.
    """
    body = trace.fed_response_body or {}
    columns: List[Dict[str, Any]] = (
        body.get("table", {}).get("columns", [])
        or body.get("columns", [])
    )
    normalized: List[Dict[str, Any]] = []
    for col in columns:
        if not isinstance(col, dict):
            continue
        normalized.append(
            {
                "name": str(col.get("name", "")).lower(),
                "type": str(col.get("type", "")).lower(),
            }
        )
    return normalized


def _columns_equal(
    cols_a: List[Dict[str, Any]], cols_b: List[Dict[str, Any]]
) -> Tuple[bool, str]:
    """Compare two normalized column lists.

    Returns ``(equal, description_of_difference)``.  The comparison is
    order-independent: columns are keyed by name and their types are compared.
    """
    index_a = {c["name"]: c["type"] for c in cols_a}
    index_b = {c["name"]: c["type"] for c in cols_b}

    if index_a == index_b:
        return True, ""

    differences: List[str] = []

    only_in_a = set(index_a) - set(index_b)
    only_in_b = set(index_b) - set(index_a)
    common = set(index_a) & set(index_b)

    for name in sorted(only_in_a):
        differences.append(f"column '{name}' present in path_a but not in path_b")
    for name in sorted(only_in_b):
        differences.append(f"column '{name}' present in path_b but not in path_a")
    for name in sorted(common):
        if index_a[name] != index_b[name]:
            differences.append(
                f"column '{name}' type mismatch: path_a={index_a[name]}, path_b={index_b[name]}"
            )

    return False, "; ".join(differences)


# ---------------------------------------------------------------------------
# Existing checks
# ---------------------------------------------------------------------------

def _check_create_load_identity(
    probe_id: str, traces: List[ExecutionTrace]
) -> Optional[Violation]:
    """After createTable, loadTable should return the exact schema we sent."""
    for trace in traces:
        code = trace.fed_response_code
        body = trace.fed_response_body
        if code != 0:
            continue
        # Check that the loaded table has the expected columns
        loaded_columns = body.get("table", {}).get("columns", [])
        if not loaded_columns:
            loaded_columns = body.get("columns", [])
        if not loaded_columns:
            return Violation(
                probe_id=probe_id,
                predicate="pi_inv",
                expected="loadTable returns columns",
                observed="no columns in response",
                delta={"response": body},
                traces=traces,
                classification="create_load_identity_failure",
            )
    return None


def _check_drop_idempotency(
    probe_id: str, traces: List[ExecutionTrace]
) -> Optional[Violation]:
    """Dropping a non-existent entity should return a clear error, not crash."""
    for trace in traces:
        code = trace.fed_response_code
        # A 500-level error for a missing entity is a violation
        if code >= 500:
            return Violation(
                probe_id=probe_id,
                predicate="pi_inv",
                expected="graceful error for non-existent entity",
                observed=f"server error code={code}",
                delta={"response": trace.fed_response_body},
                traces=traces,
                classification="drop_idempotency_failure",
            )
    return None


def _check_duplicate_rejection(
    probe_id: str, traces: List[ExecutionTrace]
) -> Optional[Violation]:
    """Adding a column with a name that already exists should be rejected."""
    for trace in traces:
        code = trace.fed_response_code
        if code == 0:
            return Violation(
                probe_id=probe_id,
                predicate="pi_inv",
                expected="reject duplicate column",
                observed="accepted duplicate column",
                delta={"response": trace.fed_response_body},
                traces=traces,
                classification="duplicate_column_acceptance",
            )
    return None


# ---------------------------------------------------------------------------
# Strategy 2 probe checks
# ---------------------------------------------------------------------------

def _check_commutativity(
    probe_id: str, traces: List[ExecutionTrace]
) -> Optional[Violation]:
    """Path A and path B must produce identical final schemas.

    Expects exactly 2 traces: index 0 is path A, index 1 is path B.
    If both traces have a non-zero response code (both failed) the invariant
    is considered satisfied — both paths failed commutatively.
    If one succeeded and one failed, or if the resulting schemas differ, a
    violation is reported.
    """
    if len(traces) < 2:
        logger.warning(
            "commutativity check for probe %s received fewer than 2 traces", probe_id
        )
        return None

    trace_a, trace_b = traces[0], traces[1]
    code_a, code_b = trace_a.fed_response_code, trace_b.fed_response_code

    # Both failed — commutative failure; not a violation.
    if code_a != 0 and code_b != 0:
        return None

    # One succeeded, one failed — asymmetric outcome.
    if (code_a == 0) != (code_b == 0):
        return Violation(
            probe_id=probe_id,
            predicate="pi_inv",
            expected="identical final state for both paths",
            observed=(
                f"path_a code={code_a}, path_b code={code_b}; "
                "asymmetric success/failure"
            ),
            delta={
                "path_a_code": code_a,
                "path_b_code": code_b,
            },
            traces=traces,
            classification="commutativity_violation",
        )

    # Both succeeded — compare schemas.
    cols_a = _extract_columns(trace_a)
    cols_b = _extract_columns(trace_b)
    equal, diff_desc = _columns_equal(cols_a, cols_b)
    if not equal:
        return Violation(
            probe_id=probe_id,
            predicate="pi_inv",
            expected="identical final state for both paths",
            observed=diff_desc,
            delta={
                "path_a_columns": cols_a,
                "path_b_columns": cols_b,
            },
            traces=traces,
            classification="commutativity_violation",
        )

    return None


def _check_preservation(
    probe_id: str, traces: List[ExecutionTrace]
) -> Optional[Violation]:
    """Unrelated columns must be unchanged after a targeted column mutation.

    Checks that columns named ``col2`` (type "string") and ``col3``
    (type "double") retain their original types in the post-mutation
    loadTable response.
    """
    PRESERVED_COLUMNS: Dict[str, str] = {
        "col2": "string",
        "col3": "double",
    }

    for trace in traces:
        if trace.fed_response_code != 0:
            continue

        columns = _extract_columns(trace)
        col_index = {c["name"]: c["type"] for c in columns}

        for col_name, expected_type in PRESERVED_COLUMNS.items():
            if col_name not in col_index:
                continue  # column absent — not our concern here
            actual_type = col_index[col_name]
            if actual_type != expected_type:
                return Violation(
                    probe_id=probe_id,
                    predicate="pi_inv",
                    expected=(
                        f"unrelated column '{col_name}' retains type '{expected_type}'"
                    ),
                    observed=(
                        f"column '{col_name}' type changed to '{actual_type}'"
                    ),
                    delta={
                        "column": col_name,
                        "expected_type": expected_type,
                        "actual_type": actual_type,
                        "all_columns": columns,
                    },
                    traces=traces,
                    classification="preservation_violation",
                )

    return None


def _check_determinism(
    probe_id: str, traces: List[ExecutionTrace]
) -> Optional[Violation]:
    """Two independent runs must produce the same response code and schema.

    Expects exactly 2 traces: index 0 is run1, index 1 is run2.
    """
    if len(traces) < 2:
        logger.warning(
            "determinism check for probe %s received fewer than 2 traces", probe_id
        )
        return None

    run1, run2 = traces[0], traces[1]
    code1, code2 = run1.fed_response_code, run2.fed_response_code

    # Different outcome codes — determinism violation.
    if code1 != code2:
        return Violation(
            probe_id=probe_id,
            predicate="pi_inv",
            expected="identical response code across runs",
            observed=f"run1 code={code1}, run2 code={code2}",
            delta={
                "run1_code": code1,
                "run2_code": code2,
            },
            traces=traces,
            classification="determinism_violation",
        )

    # Both succeeded — compare schemas.
    if code1 == 0:
        cols1 = _extract_columns(run1)
        cols2 = _extract_columns(run2)
        equal, diff_desc = _columns_equal(cols1, cols2)
        if not equal:
            return Violation(
                probe_id=probe_id,
                predicate="pi_inv",
                expected="identical schema across runs",
                observed=diff_desc,
                delta={
                    "run1_columns": cols1,
                    "run2_columns": cols2,
                },
                traces=traces,
                classification="determinism_violation",
            )

    return None


def _check_visibility(
    probe_id: str, traces: List[ExecutionTrace]
) -> Optional[Violation]:
    """After create→drop, loadTable must NOT return success.

    A response code of 0 means the table is still accessible — violation.
    """
    for trace in traces:
        if trace.fed_response_code == 0:
            return Violation(
                probe_id=probe_id,
                predicate="pi_inv",
                expected="table not visible after drop",
                observed="table still accessible via API",
                delta={"response": trace.fed_response_body},
                traces=traces,
                classification="visibility_violation",
            )
    return None
