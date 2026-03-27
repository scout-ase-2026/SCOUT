"""PFS: Precision Fidelity Score computation.

PFS = d_preserved / d_input

where d is the number of significant fractional-second digits.
PFS = 1.0 means full precision preserved; PFS = 0.0 means complete truncation.

Gravitino's federation type system uses "timestamp" (no qualifier) to mean
maximum precision.  Backends report precision via parameterized types like
"timestamp(6)" (microseconds) or "timestamp(0)" (seconds only).
"""
import logging
import re
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

# Gravitino's implicit precision for unparameterized timestamp types.
# The federation API exposes "timestamp" without a precision qualifier;
# Hive stores nanoseconds (9 digits), Iceberg stores microseconds (6),
# so we use 9 as the maximum input precision.
_DEFAULT_INPUT_PRECISION = 9

# Pattern to extract precision from parameterized timestamp types,
# e.g. "timestamp(6)", "timestamp_tz(3)".
_TIMESTAMP_PRECISION_RE = re.compile(
    r"timestamp(?:_tz)?\s*\(\s*(\d+)\s*\)", re.IGNORECASE
)

# Types considered temporal for PFS evaluation.
_TIMESTAMP_TYPES = {"timestamp", "timestamp_tz"}


def is_timestamp_probe(from_type: str, to_type: str) -> bool:
    """Return True if this type pair involves a timestamp target."""
    return _base_type(to_type) in _TIMESTAMP_TYPES


def _base_type(t: str) -> str:
    """Strip precision qualifier: 'timestamp(6)' -> 'timestamp'."""
    t = t.strip().lower()
    m = re.match(r"(timestamp(?:_tz)?)", t)
    return m.group(1) if m else t


def extract_precision(type_str: str) -> int:
    """Extract fractional-second digit count from a type string.

    Returns:
        Number of fractional-second digits, e.g.:
        - "timestamp(0)" -> 0
        - "timestamp(6)" -> 6
        - "timestamp"    -> _DEFAULT_INPUT_PRECISION (unparameterized = max)
    """
    type_str = type_str.strip().lower()
    m = _TIMESTAMP_PRECISION_RE.search(type_str)
    if m:
        return int(m.group(1))
    # Unparameterized "timestamp" or "timestamp_tz" -> default max
    if _base_type(type_str) in _TIMESTAMP_TYPES:
        return _DEFAULT_INPUT_PRECISION
    return 0


def compute_pfs(
    input_type: str,
    stored_type: str,
) -> Optional[float]:
    """Compute PFS for a timestamp probe.

    Args:
        input_type: The type requested through the federation API
                    (e.g. "timestamp", "timestamp(9)").
        stored_type: The type actually stored, as reported by the
                     federation API or backend inspection
                     (e.g. "timestamp(0)", "timestamp(6)").

    Returns:
        PFS value in [0.0, 1.0], or None if the probe does not
        involve a timestamp target.
    """
    if _base_type(stored_type) not in _TIMESTAMP_TYPES:
        return None

    d_input = extract_precision(input_type)
    if d_input == 0:
        # Input has no fractional seconds; nothing to lose.
        return 1.0

    d_preserved = extract_precision(stored_type)
    return round(min(d_preserved / d_input, 1.0), 4)


def compute_pfs_from_columns(
    from_type: str,
    to_type: str,
    result_type: str,
) -> Optional[Tuple[float, dict]]:
    """Compute PFS for a type-conversion probe and return metadata.

    This is the main entry point used by the oracle/reporter layers.

    Args:
        from_type:   Source type in the conversion (e.g. "integer").
        to_type:     Target type requested (e.g. "timestamp").
        result_type: Type actually stored after the operation
                     (e.g. "timestamp(0)").

    Returns:
        (pfs_value, detail_dict) or None if not a timestamp probe.
    """
    if not is_timestamp_probe(from_type, to_type):
        return None

    pfs = compute_pfs(to_type, result_type)
    if pfs is None:
        return None

    detail = {
        "input_type": to_type,
        "stored_type": result_type,
        "d_input": extract_precision(to_type),
        "d_preserved": extract_precision(result_type),
        "pfs": pfs,
    }
    return pfs, detail
