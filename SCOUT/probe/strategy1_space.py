"""Strategy 1: Semantic Space Exploration.

Systematically explores the type space and structural operations
across all target catalogs to find where behavior diverges.
"""
import logging
from typing import List

from sonar.model.operations import OpClass, Operation
from sonar.model.trace import Probe
from sonar.model.types import CORE_TYPE_PAIRS, get_type_pairs

logger = logging.getLogger(__name__)

# Base table columns used for operation probes
BASE_COLUMNS = [
    {"name": "id", "type": "integer", "nullable": True},
    {"name": "name", "type": "string", "nullable": True},
    {"name": "val", "type": "double", "nullable": True},
    {"name": "score", "type": "float", "nullable": True},
]


def _safe_type_name(t: str) -> str:
    """Make a type name safe for use in identifiers."""
    return t.replace("(", "_").replace(")", "").replace(",", "_")


def generate_type_widening_probes(catalogs: List[str], type_set: str = "core") -> List[Probe]:
    """Generate probes for all type-widening/narrowing pairs across catalogs."""
    probes = []
    type_pairs = get_type_pairs(type_set)
    for from_t, to_t in type_pairs:
        from_safe = _safe_type_name(from_t)
        to_safe = _safe_type_name(to_t)
        table_name = f"sonar_s1_{from_safe}_to_{to_safe}"

        for catalog in catalogs:
            probe = Probe(
                id=f"s1_type_{from_safe}_{to_safe}_{catalog}",
                strategy="semantic_space",
                operation=Operation(
                    name="updateColumnType",
                    op_class=OpClass.ALTER,
                    params={
                        "table": table_name,
                        "column": "test_col",
                        "from_type": from_t,
                        "to_type": to_t,
                    },
                ),
                target_catalog=catalog,
                setup=[
                    Operation(
                        name="createTable",
                        op_class=OpClass.LIFECYCLE,
                        params={
                            "table": table_name,
                            "columns": [
                                {"name": "test_col", "type": from_t, "nullable": True},
                            ],
                        },
                    ),
                ],
                teardown=[
                    Operation(
                        name="dropTable",
                        op_class=OpClass.LIFECYCLE,
                        params={"table": table_name},
                    ),
                ],
            )
            probes.append(probe)
    return probes


def generate_operation_probes(catalogs: List[str]) -> List[Probe]:
    """Generate probes for structural alter operations across catalogs."""
    probes = []

    # addColumn probe
    for catalog in catalogs:
        probes.append(Probe(
            id=f"s1_op_addColumn_{catalog}",
            strategy="semantic_space",
            operation=Operation("addColumn", OpClass.ALTER, {
                "table": "sonar_s1_ops",
                "column": "new_col",
                "type": "string",
                "nullable": True,
            }),
            target_catalog=catalog,
            setup=[Operation("createTable", OpClass.LIFECYCLE, {
                "table": "sonar_s1_ops",
                "columns": list(BASE_COLUMNS),
            })],
            teardown=[Operation("dropTable", OpClass.LIFECYCLE, {
                "table": "sonar_s1_ops",
            })],
        ))

    # dropColumn probe
    for catalog in catalogs:
        probes.append(Probe(
            id=f"s1_op_dropColumn_{catalog}",
            strategy="semantic_space",
            operation=Operation("dropColumn", OpClass.ALTER, {
                "table": "sonar_s1_ops_drop",
                "column": "score",
            }),
            target_catalog=catalog,
            setup=[Operation("createTable", OpClass.LIFECYCLE, {
                "table": "sonar_s1_ops_drop",
                "columns": list(BASE_COLUMNS),
            })],
            teardown=[Operation("dropTable", OpClass.LIFECYCLE, {
                "table": "sonar_s1_ops_drop",
            })],
        ))

    # renameColumn probe
    for catalog in catalogs:
        probes.append(Probe(
            id=f"s1_op_renameColumn_{catalog}",
            strategy="semantic_space",
            operation=Operation("renameColumn", OpClass.ALTER, {
                "table": "sonar_s1_ops_rename",
                "old_name": "val",
                "new_name": "value",
            }),
            target_catalog=catalog,
            setup=[Operation("createTable", OpClass.LIFECYCLE, {
                "table": "sonar_s1_ops_rename",
                "columns": list(BASE_COLUMNS),
            })],
            teardown=[Operation("dropTable", OpClass.LIFECYCLE, {
                "table": "sonar_s1_ops_rename",
            })],
        ))

    # updateColumnComment probe
    for catalog in catalogs:
        probes.append(Probe(
            id=f"s1_op_updateColumnComment_{catalog}",
            strategy="semantic_space",
            operation=Operation("updateColumnComment", OpClass.ALTER, {
                "table": "sonar_s1_ops_comment",
                "column": "name",
                "comment": "SONAR test comment",
            }),
            target_catalog=catalog,
            setup=[Operation("createTable", OpClass.LIFECYCLE, {
                "table": "sonar_s1_ops_comment",
                "columns": list(BASE_COLUMNS),
            })],
            teardown=[Operation("dropTable", OpClass.LIFECYCLE, {
                "table": "sonar_s1_ops_comment",
            })],
        ))

    # updateColumnNullability probe
    for catalog in catalogs:
        probes.append(Probe(
            id=f"s1_op_updateColumnNullability_{catalog}",
            strategy="semantic_space",
            operation=Operation("updateColumnNullability", OpClass.ALTER, {
                "table": "sonar_s1_ops_nullable",
                "column": "name",
                "nullable": False,
            }),
            target_catalog=catalog,
            setup=[Operation("createTable", OpClass.LIFECYCLE, {
                "table": "sonar_s1_ops_nullable",
                "columns": list(BASE_COLUMNS),
            })],
            teardown=[Operation("dropTable", OpClass.LIFECYCLE, {
                "table": "sonar_s1_ops_nullable",
            })],
        ))

    # updateColumnPosition probe
    for catalog in catalogs:
        probes.append(Probe(
            id=f"s1_op_updateColumnPosition_{catalog}",
            strategy="semantic_space",
            operation=Operation("updateColumnPosition", OpClass.ALTER, {
                "table": "sonar_s1_ops_position",
                "column": "score",
                "position": "first",
            }),
            target_catalog=catalog,
            setup=[Operation("createTable", OpClass.LIFECYCLE, {
                "table": "sonar_s1_ops_position",
                "columns": list(BASE_COLUMNS),
            })],
            teardown=[Operation("dropTable", OpClass.LIFECYCLE, {
                "table": "sonar_s1_ops_position",
            })],
        ))

    # timestampPrecision probe — create table with timestamp column,
    # loadTable to check what precision the backend actually stores.
    for catalog in catalogs:
        probes.append(Probe(
            id=f"s1_op_timestampPrecision_{catalog}",
            strategy="semantic_space",
            operation=Operation("loadTable", OpClass.READ, {
                "table": "sonar_s1_ts_precision",
                "pfs_check": True,
                "pfs_column": "ts_col",
                "pfs_input_type": "timestamp",
            }),
            target_catalog=catalog,
            setup=[Operation("createTable", OpClass.LIFECYCLE, {
                "table": "sonar_s1_ts_precision",
                "columns": [
                    {"name": "ts_col", "type": "timestamp", "nullable": True},
                    {"name": "id", "type": "integer", "nullable": True},
                ],
            })],
            teardown=[Operation("dropTable", OpClass.LIFECYCLE, {
                "table": "sonar_s1_ts_precision",
            })],
        ))

    return probes
