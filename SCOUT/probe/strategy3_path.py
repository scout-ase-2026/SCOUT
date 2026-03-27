"""Strategy 3: Path Differential Probing.

Generates probes that reach the same logical state via different API paths
(federation API vs. direct backend bypass) and checks whether the outcomes
are equivalent. Also covers lifecycle sync probes (forward and reverse) and
drift injection via cumulative bypass mutations.

Probe categories:
    1. API Path Probes       — all mutations via federation API (baseline)
    2. Bypass Path Probes    — create via API, mutate directly on backend
    3. Lifecycle Sync Probes — forward sync (API→backend) and reverse delete
    4. Drift Injection Probes — multiple bypass mutations before loadTable
"""
import logging
from typing import List

from sonar.model.operations import OpClass, Operation
from sonar.model.trace import Probe
from sonar.probe.strategy1_space import BASE_COLUMNS

logger = logging.getLogger(__name__)

# Catalogs that support direct backend bypass (Iceberg is excluded — too complex)
_BYPASS_CATALOGS = {"catalog_hive", "catalog_mysql"}


# ---------------------------------------------------------------------------
# 1. API Path Probes
# ---------------------------------------------------------------------------

def _api_path_probes(catalogs: List[str]) -> List[Probe]:
    """Baseline: create table, add column via federation API, then loadTable.

    The main operation (loadTable) captures the final schema state so that
    the runner can compare it against the bypass-path equivalent probe.
    """
    probes: List[Probe] = []
    for catalog in catalogs:
        probes.append(Probe(
            id=f"s3_api_addcol_{catalog}",
            strategy="path_diff",
            operation=Operation(
                name="loadTable",
                op_class=OpClass.READ,
                params={"table": "sonar_s3_api"},
            ),
            target_catalog=catalog,
            setup=[
                Operation(
                    name="createTable",
                    op_class=OpClass.LIFECYCLE,
                    params={
                        "table": "sonar_s3_api",
                        "columns": [
                            {"name": "col1", "type": "integer", "nullable": True},
                            {"name": "col2", "type": "string", "nullable": True},
                        ],
                    },
                ),
                Operation(
                    name="addColumn",
                    op_class=OpClass.ALTER,
                    params={
                        "table": "sonar_s3_api",
                        "column": "col3",
                        "type": "double",
                        "nullable": True,
                    },
                ),
            ],
            teardown=[
                Operation(
                    name="dropTable",
                    op_class=OpClass.LIFECYCLE,
                    params={"table": "sonar_s3_api"},
                ),
            ],
        ))
    return probes


# ---------------------------------------------------------------------------
# 2. Bypass Path Probes
# ---------------------------------------------------------------------------

def _bypass_path_probes(catalogs: List[str]) -> List[Probe]:
    """Create table via API; runner inserts a direct-backend addColumn before
    the loadTable call (signalled by ``bypass_before`` in the operation params).

    Only generated for catalogs where bypass is feasible (Hive, MySQL).
    The runner checks for ``bypass_before`` in the loadTable params and
    dispatches each action to the appropriate backend inspector before
    executing the federation loadTable.
    """
    probes: List[Probe] = []
    for catalog in catalogs:
        if catalog not in _BYPASS_CATALOGS:
            logger.debug("Skipping bypass probe for %s (not in bypass catalog list)", catalog)
            continue
        probes.append(Probe(
            id=f"s3_bypass_addcol_{catalog}",
            strategy="path_diff",
            operation=Operation(
                name="loadTable",
                op_class=OpClass.READ,
                params={
                    "table": "sonar_s3_bypass",
                    "bypass_before": [
                        {
                            "action": "add_column",
                            "column": "col3",
                            "type": "double",
                        }
                    ],
                },
            ),
            target_catalog=catalog,
            setup=[
                Operation(
                    name="createTable",
                    op_class=OpClass.LIFECYCLE,
                    params={
                        "table": "sonar_s3_bypass",
                        "columns": [
                            {"name": "col1", "type": "integer", "nullable": True},
                            {"name": "col2", "type": "string", "nullable": True},
                        ],
                    },
                ),
            ],
            teardown=[
                Operation(
                    name="dropTable",
                    op_class=OpClass.LIFECYCLE,
                    params={"table": "sonar_s3_bypass"},
                ),
            ],
        ))
    return probes


# ---------------------------------------------------------------------------
# 3. Lifecycle Sync Probes
# ---------------------------------------------------------------------------

def _lifecycle_forward_probes(catalogs: List[str]) -> List[Probe]:
    """Forward sync: create via API, loadTable verifies the table is accessible
    through the federation layer immediately after creation.
    """
    probes: List[Probe] = []
    for catalog in catalogs:
        probes.append(Probe(
            id=f"s3_lifecycle_forward_{catalog}",
            strategy="path_diff",
            operation=Operation(
                name="loadTable",
                op_class=OpClass.READ,
                params={"table": "sonar_s3_fwd"},
            ),
            target_catalog=catalog,
            setup=[
                Operation(
                    name="createTable",
                    op_class=OpClass.LIFECYCLE,
                    params={
                        "table": "sonar_s3_fwd",
                        "columns": list(BASE_COLUMNS),
                    },
                ),
            ],
            teardown=[
                Operation(
                    name="dropTable",
                    op_class=OpClass.LIFECYCLE,
                    params={"table": "sonar_s3_fwd"},
                ),
            ],
        ))
    return probes


def _lifecycle_reverse_delete_probes(catalogs: List[str]) -> List[Probe]:
    """Reverse delete: create via API; runner deletes the table directly on the
    backend (signalled by ``bypass_before`` containing a ``drop_table`` action).
    The subsequent federation loadTable should detect the deletion (error or
    stale data — the runner records whichever outcome occurs).

    Teardown is empty because the table is already gone on the backend.
    """
    probes: List[Probe] = []
    for catalog in catalogs:
        probes.append(Probe(
            id=f"s3_lifecycle_rev_delete_{catalog}",
            strategy="path_diff",
            operation=Operation(
                name="loadTable",
                op_class=OpClass.READ,
                params={
                    "table": "sonar_s3_rev_del",
                    "bypass_before": [
                        {"action": "drop_table"},
                    ],
                },
            ),
            target_catalog=catalog,
            setup=[
                Operation(
                    name="createTable",
                    op_class=OpClass.LIFECYCLE,
                    params={
                        "table": "sonar_s3_rev_del",
                        "columns": list(BASE_COLUMNS),
                    },
                ),
            ],
            teardown=[],
        ))
    return probes


# ---------------------------------------------------------------------------
# 4. Drift Injection Probes
# ---------------------------------------------------------------------------

def _drift_injection_probes(catalogs: List[str]) -> List[Probe]:
    """Accumulate multiple bypass mutations before loadTable to test whether
    the federation layer reflects or obscures a heavily drifted backend state.

    Two bypass actions are applied:
        1. add_column  — structural drift
        2. update_comment — annotation drift

    Only generated for catalogs where bypass is feasible (Hive, MySQL).
    """
    probes: List[Probe] = []
    for catalog in catalogs:
        if catalog not in _BYPASS_CATALOGS:
            logger.debug("Skipping drift probe for %s (not in bypass catalog list)", catalog)
            continue
        probes.append(Probe(
            id=f"s3_drift_{catalog}",
            strategy="path_diff",
            operation=Operation(
                name="loadTable",
                op_class=OpClass.READ,
                params={
                    "table": "sonar_s3_drift",
                    "bypass_before": [
                        {
                            "action": "add_column",
                            "column": "col3",
                            "type": "double",
                        },
                        {
                            "action": "update_comment",
                            "column": "col1",
                            "comment": "bypass_comment",
                        },
                    ],
                },
            ),
            target_catalog=catalog,
            setup=[
                Operation(
                    name="createTable",
                    op_class=OpClass.LIFECYCLE,
                    params={
                        "table": "sonar_s3_drift",
                        "columns": [
                            {"name": "col1", "type": "integer", "nullable": True},
                            {"name": "col2", "type": "string", "nullable": True},
                        ],
                    },
                ),
            ],
            teardown=[
                Operation(
                    name="dropTable",
                    op_class=OpClass.LIFECYCLE,
                    params={"table": "sonar_s3_drift"},
                ),
            ],
        ))
    return probes


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def generate_path_probes(catalogs: List[str]) -> List[Probe]:
    """Generate all Strategy 3 (Path Differential) probes for the given catalogs.

    Expected total for the default 3-catalog setup
    (catalog_hive, catalog_iceberg, catalog_mysql):
        API path probes          : 3  (one per catalog)
        Bypass path probes       : 2  (hive + mysql only)
        Lifecycle forward probes : 3  (one per catalog)
        Lifecycle reverse-delete : 3  (one per catalog)
        Drift injection probes   : 2  (hive + mysql only)
        ─────────────────────────────
        Total                    : 13

    Args:
        catalogs: List of catalog identifiers to generate probes for, e.g.
                  ["catalog_hive", "catalog_iceberg", "catalog_mysql"].

    Returns:
        Flat list of Probe objects ready for execution.
    """
    probes: List[Probe] = []
    probes.extend(_api_path_probes(catalogs))
    probes.extend(_bypass_path_probes(catalogs))
    probes.extend(_lifecycle_forward_probes(catalogs))
    probes.extend(_lifecycle_reverse_delete_probes(catalogs))
    probes.extend(_drift_injection_probes(catalogs))
    logger.info(
        "generate_path_probes: generated %d probes for catalogs %s",
        len(probes),
        catalogs,
    )
    return probes
