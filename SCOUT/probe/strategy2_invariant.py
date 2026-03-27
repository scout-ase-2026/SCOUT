"""Strategy 2: Invariant-Driven Stressing.

Generates probes that stress semantic invariants across catalog backends:
  - Commutativity (type conversion chains vs. direct conversions)
  - Commutativity (structural operation ordering)
  - Preservation (unrelated columns unchanged after alter)
  - Determinism (repeated identical setups produce identical schemas)
  - Visibility (dropped table should not be loadable)

Total: (2+2+1+2+1) x len(catalogs) = 8 x len(catalogs) probes.
"""
import logging
from typing import List

from sonar.model.operations import OpClass, Operation
from sonar.model.trace import Probe
from sonar.probe.strategy1_space import BASE_COLUMNS

logger = logging.getLogger(__name__)


def generate_invariant_probes(catalogs: List[str]) -> List[Probe]:
    """Generate all Strategy-2 invariant probes for the given catalogs."""
    probes: List[Probe] = []
    for catalog in catalogs:
        probes.extend(_commutativity_type_probes(catalog))
        probes.extend(_commutativity_struct_probes(catalog))
        probes.extend(_preservation_probes(catalog))
        probes.extend(_determinism_probes(catalog))
        probes.extend(_visibility_probes(catalog))
    return probes


# ---------------------------------------------------------------------------
# 1. Commutativity — type conversion path
# ---------------------------------------------------------------------------

def _commutativity_type_probes(catalog: str) -> List[Probe]:
    """Two paired probes: chained int->long->float vs. direct int->float."""

    # Path A: integer -> long -> float (chain)
    table_chain = "sonar_s2_comm_chain"
    path_a = Probe(
        id=f"s2_comm_type_chain_{catalog}",
        strategy="invariant",
        operation=Operation("loadTable", OpClass.READ, {
            "table": table_chain,
        }),
        target_catalog=catalog,
        setup=[
            Operation("createTable", OpClass.LIFECYCLE, {
                "table": table_chain,
                "columns": [
                    {"name": "test_col", "type": "integer", "nullable": True},
                ],
            }),
            Operation("updateColumnType", OpClass.ALTER, {
                "table": table_chain,
                "column": "test_col",
                "from_type": "integer",
                "to_type": "long",
            }),
            Operation("updateColumnType", OpClass.ALTER, {
                "table": table_chain,
                "column": "test_col",
                "from_type": "long",
                "to_type": "float",
            }),
        ],
        teardown=[
            Operation("dropTable", OpClass.LIFECYCLE, {
                "table": table_chain,
            }),
        ],
    )

    # Path B: integer -> float (direct)
    table_direct = "sonar_s2_comm_direct"
    path_b = Probe(
        id=f"s2_comm_type_direct_{catalog}",
        strategy="invariant",
        operation=Operation("loadTable", OpClass.READ, {
            "table": table_direct,
        }),
        target_catalog=catalog,
        setup=[
            Operation("createTable", OpClass.LIFECYCLE, {
                "table": table_direct,
                "columns": [
                    {"name": "test_col", "type": "integer", "nullable": True},
                ],
            }),
            Operation("updateColumnType", OpClass.ALTER, {
                "table": table_direct,
                "column": "test_col",
                "from_type": "integer",
                "to_type": "float",
            }),
        ],
        teardown=[
            Operation("dropTable", OpClass.LIFECYCLE, {
                "table": table_direct,
            }),
        ],
    )

    return [path_a, path_b]


# ---------------------------------------------------------------------------
# 2. Commutativity — structural operations
# ---------------------------------------------------------------------------

def _commutativity_struct_probes(catalog: str) -> List[Probe]:
    """Two paired probes: addColumn-then-rename vs. rename-then-addColumn."""

    # Path C: create -> addColumn -> renameColumn -> loadTable
    table_cr = "sonar_s2_comm_cr"
    path_c = Probe(
        id=f"s2_comm_struct_cr_{catalog}",
        strategy="invariant",
        operation=Operation("loadTable", OpClass.READ, {
            "table": table_cr,
        }),
        target_catalog=catalog,
        setup=[
            Operation("createTable", OpClass.LIFECYCLE, {
                "table": table_cr,
                "columns": list(BASE_COLUMNS),
            }),
            Operation("addColumn", OpClass.ALTER, {
                "table": table_cr,
                "column": "col_extra",
                "type": "string",
                "nullable": True,
            }),
            Operation("renameColumn", OpClass.ALTER, {
                "table": table_cr,
                "old_name": "id",
                "new_name": "id_renamed",
            }),
        ],
        teardown=[
            Operation("dropTable", OpClass.LIFECYCLE, {
                "table": table_cr,
            }),
        ],
    )

    # Path D: create -> renameColumn -> addColumn -> loadTable
    table_rc = "sonar_s2_comm_rc"
    path_d = Probe(
        id=f"s2_comm_struct_rc_{catalog}",
        strategy="invariant",
        operation=Operation("loadTable", OpClass.READ, {
            "table": table_rc,
        }),
        target_catalog=catalog,
        setup=[
            Operation("createTable", OpClass.LIFECYCLE, {
                "table": table_rc,
                "columns": list(BASE_COLUMNS),
            }),
            Operation("renameColumn", OpClass.ALTER, {
                "table": table_rc,
                "old_name": "id",
                "new_name": "id_renamed",
            }),
            Operation("addColumn", OpClass.ALTER, {
                "table": table_rc,
                "column": "col_extra",
                "type": "string",
                "nullable": True,
            }),
        ],
        teardown=[
            Operation("dropTable", OpClass.LIFECYCLE, {
                "table": table_rc,
            }),
        ],
    )

    return [path_c, path_d]


# ---------------------------------------------------------------------------
# 3. Preservation Probes
# ---------------------------------------------------------------------------

def _preservation_probes(catalog: str) -> List[Probe]:
    """Verify that altering col1 leaves col2 and col3 unchanged."""
    table = "sonar_s2_preservation"
    return [Probe(
        id=f"s2_preservation_{catalog}",
        strategy="invariant",
        operation=Operation("loadTable", OpClass.READ, {
            "table": table,
        }),
        target_catalog=catalog,
        setup=[
            Operation("createTable", OpClass.LIFECYCLE, {
                "table": table,
                "columns": [
                    {"name": "col1", "type": "integer", "nullable": True},
                    {"name": "col2", "type": "string",  "nullable": True},
                    {"name": "col3", "type": "double",  "nullable": True},
                ],
            }),
            Operation("updateColumnType", OpClass.ALTER, {
                "table": table,
                "column": "col1",
                "from_type": "integer",
                "to_type": "long",
            }),
        ],
        teardown=[
            Operation("dropTable", OpClass.LIFECYCLE, {
                "table": table,
            }),
        ],
    )]


# ---------------------------------------------------------------------------
# 4. Determinism Probes
# ---------------------------------------------------------------------------

def _determinism_probes(catalog: str) -> List[Probe]:
    """Two independent runs of the same setup — results must be identical."""

    def _det_probe(run_id: str, table_name: str) -> Probe:
        return Probe(
            id=f"s2_determinism_{run_id}_{catalog}",
            strategy="invariant",
            operation=Operation("loadTable", OpClass.READ, {
                "table": table_name,
            }),
            target_catalog=catalog,
            setup=[
                Operation("createTable", OpClass.LIFECYCLE, {
                    "table": table_name,
                    "columns": list(BASE_COLUMNS),
                }),
                Operation("addColumn", OpClass.ALTER, {
                    "table": table_name,
                    "column": "extra",
                    "type": "string",
                    "nullable": True,
                }),
            ],
            teardown=[
                Operation("dropTable", OpClass.LIFECYCLE, {
                    "table": table_name,
                }),
            ],
        )

    return [
        _det_probe("run1", "sonar_s2_det_r1"),
        _det_probe("run2", "sonar_s2_det_r2"),
    ]


# ---------------------------------------------------------------------------
# 5. Visibility Probes
# ---------------------------------------------------------------------------

def _visibility_probes(catalog: str) -> List[Probe]:
    """loadTable after dropTable should return an error (table not visible)."""
    table = "sonar_s2_visibility"
    return [Probe(
        id=f"s2_visibility_{catalog}",
        strategy="invariant",
        operation=Operation("loadTable", OpClass.READ, {
            "table": table,
        }),
        target_catalog=catalog,
        setup=[
            Operation("createTable", OpClass.LIFECYCLE, {
                "table": table,
                "columns": list(BASE_COLUMNS),
            }),
            Operation("dropTable", OpClass.LIFECYCLE, {
                "table": table,
            }),
        ],
        teardown=[],
    )]
