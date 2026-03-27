from typing import List, Tuple

FEDERATION_TYPES: List[str] = [
    "integer", "long", "float", "double", "string",
    "boolean", "byte", "short", "binary",
    "date", "time", "timestamp", "timestamp_tz",
    "decimal(10,2)", "varchar(100)", "char(50)",
]

# The 6 core types used in the type-widening matrix (Experiment 1)
CORE_TYPES: List[str] = [
    "integer", "long", "float", "double", "string", "decimal(10,2)",
]

# All 30 directional pairs from the 6 core types
CORE_TYPE_PAIRS: List[Tuple[str, str]] = [
    (a, b) for a in CORE_TYPES for b in CORE_TYPES if a != b
]

EXTENDED_TYPES: List[str] = [
    "integer", "long", "float", "double", "string", "decimal(10,2)",
    "timestamp", "date", "binary", "boolean", "byte",
]

EXTENDED_TYPE_PAIRS: List[Tuple[str, str]] = [
    (a, b) for a in EXTENDED_TYPES for b in EXTENDED_TYPES if a != b
]

# Predefined type subsets for scalability experiments
TYPE_SETS = {
    "core": CORE_TYPES,
    "extended": EXTENDED_TYPES,
    "core_3": ["integer", "long", "float"],
    "core_6": CORE_TYPES,
    "ext_8": ["integer", "long", "float", "double", "string", "decimal(10,2)", "timestamp", "date"],
    "ext_11": EXTENDED_TYPES,
}


def get_type_pairs(type_set_name: str = "core") -> list:
    """Get type pairs for a named type set."""
    types = TYPE_SETS.get(type_set_name, CORE_TYPES)
    return [(a, b) for a in types for b in types if a != b]
