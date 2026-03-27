"""SONAR execution engine — Algorithm 1 implementation."""
import logging
import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Dict, List, Optional

import pymysql

from sonar.backend.base import BackendInspector
from sonar.config import SonarConfig
from sonar.federation.base import FederationAdapter
from sonar.model.trace import ExecutionTrace, Probe
from sonar.model.violation import Violation
from sonar.oracle.pi_cross import evaluate_pi_cross
from sonar.oracle.pi_inv import evaluate_pi_inv
from sonar.oracle.pi_layer import evaluate_pi_layer
from sonar.probe.generator import ProbeGenerator

logger = logging.getLogger(__name__)


class SonarRunner:
    """Execute probes, collect traces, evaluate oracles."""

    def __init__(
        self,
        config: SonarConfig,
        adapter: FederationAdapter,
        backend_inspectors: Optional[Dict[str, BackendInspector]] = None,
        type_set: str = "core",
        n_probes: int = 0,
        seed: int = 42,
    ) -> None:
        self.config = config
        self.adapter = adapter
        self.inspectors = backend_inspectors or {}
        self._type_set = type_set
        self._n_probes = n_probes
        self._seed = seed
        # Store MySQL config for bypass connections
        self._mysql_cfg = config.mysql

    def run(self) -> List[Violation]:
        """Run full SONAR pipeline: generate probes, execute, evaluate."""
        generator = ProbeGenerator(
            self.config.strategy, self.config.catalogs,
            type_set=self._type_set, n_probes=self._n_probes, seed=self._seed,
        )
        probes = generator.generate_all()
        logger.info("Generated %d probes for strategy=%s catalogs=%s",
                     len(probes), self.config.strategy, self.config.catalogs)

        all_traces: List[ExecutionTrace] = []
        self.all_probes: List[Probe] = []
        violations: List[Violation] = []

        for i, probe in enumerate(probes):
            logger.info("[%d/%d] Running probe %s on %s",
                        i + 1, len(probes), probe.id, probe.target_catalog)
            # Brief pause to allow JDBC connection pool recovery (prevents
            # pool exhaustion in backends like catalog_mysql / catalog_doris).
            # Gravitino JDBC catalogs leak ~1 DBCP2 connection per probe;
            # MySQL wait_timeout=10s + testOnBorrow enables self-healing.
            if i > 0:
                time.sleep(1.0)
            trace = self._execute_probe(probe)
            all_traces.append(trace)
            self.all_probes.append(probe)

            # Evaluate pi_layer if backend inspector is available
            catalog = probe.target_catalog
            if catalog in self.inspectors and trace.fed_response_code == 0:
                v = self._evaluate_layer(probe, trace)
                if v:
                    violations.append(v)
                    # The operation was accepted by the federation API but
                    # pi_layer detected a semantic deviation (e.g., silent
                    # type precision loss).  Reclassify the outcome to
                    # "partial" so pi_cross uses the correct trichotomy class.
                    trace.semantic_outcome = "partial"

            # Evaluate pi_inv for invariant probes (single-trace checks only)
            if probe.strategy == "invariant":
                v = self._evaluate_invariant(probe, trace)
                if v:
                    violations.append(v)

        # Evaluate pi_cross: group traces by base operation
        cross_violations = self._evaluate_cross(probes, all_traces)
        violations.extend(cross_violations)

        # Evaluate paired-probe invariants (commutativity, determinism)
        if self.config.strategy in ("invariant", "all"):
            pair_violations = self._evaluate_paired_invariants(probes, all_traces)
            violations.extend(pair_violations)

        # Evaluate entity store for visibility probes
        if self.config.strategy in ("invariant", "all"):
            es_violations = self._evaluate_entity_store_visibility(probes, all_traces)
            violations.extend(es_violations)

        # Evaluate bypass comparison for path_diff probes
        if self.config.strategy in ("path_diff", "all"):
            bypass_violations = self._evaluate_bypass_comparison(probes, all_traces)
            violations.extend(bypass_violations)

        # Store all traces for reporting
        self.all_traces = all_traces

        logger.info("Run complete: %d probes, %d violations",
                     len(probes), len(violations))
        return violations

    def _execute_probe(self, probe: Probe) -> ExecutionTrace:
        """Execute a single probe: setup -> [bypass] -> operation -> teardown."""
        catalog = probe.target_catalog
        schema = probe.schema_name

        # Ensure schema exists
        self._ensure_schema(catalog, schema)

        # Setup
        for op in probe.setup:
            try:
                self.adapter.execute_operation(op, catalog, schema)
            except Exception as e:
                logger.warning("Setup failed for probe %s: %s", probe.id, e)

        # Execute bypass operations if specified (Strategy 3)
        bypass_ops = probe.operation.params.get("bypass_before", [])
        if bypass_ops and catalog in self.inspectors:
            table_name = probe.operation.params.get("table", "")
            self._execute_bypass_ops(catalog, schema, table_name, bypass_ops)

        # Execute main operation
        try:
            result = self.adapter.execute_operation(
                probe.operation, catalog, schema,
            )
        except Exception as e:
            logger.error("Probe %s failed: %s", probe.id, e)
            result = {"code": -1, "message": str(e)}

        response_code = result.get("code", -1)
        # Handle HTTP error codes from non-Gravitino platforms
        if isinstance(response_code, int) and response_code >= 400:
            pass  # keep the error code as-is
        elif response_code is None:
            response_code = -1

        # Collect backend state if inspector available
        backend_state = None
        if probe.target_catalog in self.inspectors and response_code == 0:
            table_name = probe.operation.params.get("table", "")
            if table_name:
                try:
                    backend_state = self.inspectors[catalog].get_table_state(
                        schema, table_name,
                    )
                except Exception as e:
                    logger.warning("Backend inspection failed: %s", e)

        # Collect entity store state for visibility probes
        entity_store_state = None
        if "visibility" in probe.id or "lifecycle" in probe.id:
            table_name = probe.operation.params.get("table", "")
            if table_name:
                entity_store_state = self._get_entity_store_state(
                    catalog, schema, table_name
                )

        trace = ExecutionTrace(
            probe_id=probe.id,
            timestamp=datetime.now(timezone.utc).isoformat(),
            federation_platform=self.config.platform_name,
            catalog_backend=catalog,
            fed_response_code=response_code,
            fed_response_body=result,
            backend_state=backend_state,
            entity_store_state=entity_store_state,
        )

        # Teardown
        for op in probe.teardown:
            try:
                self.adapter.execute_operation(op, catalog, schema)
            except Exception as e:
                logger.warning("Teardown failed for probe %s: %s", probe.id, e)

        return trace

    def _ensure_schema(self, catalog: str, schema: str) -> None:
        """Create the test schema if it doesn't exist (ignore errors)."""
        try:
            self.adapter.create_schema(catalog, schema)
        except Exception:
            pass

    def _execute_bypass_ops(
        self, catalog: str, schema: str, table: str,
        bypass_ops: List[Dict],
    ) -> None:
        """Execute bypass operations directly on the backend."""
        inspector = self.inspectors.get(catalog)
        if not inspector:
            logger.warning("No backend inspector for catalog %s, skipping bypass", catalog)
            return

        for bp in bypass_ops:
            action = bp.get("action", "")
            try:
                if action == "add_column":
                    col_name = bp.get("column", "bypass_col")
                    col_type = bp.get("type", "varchar(255)")
                    self._bypass_add_column(catalog, schema, table, col_name, col_type)
                elif action == "drop_table":
                    self._bypass_drop_table(catalog, schema, table)
                elif action == "update_comment":
                    col_name = bp.get("column", "")
                    comment = bp.get("comment", "")
                    self._bypass_update_comment(catalog, schema, table, col_name, comment)
                elif action == "rename_column":
                    old_name = bp.get("old_name", "")
                    new_name = bp.get("new_name", "")
                    self._bypass_rename_column(catalog, schema, table, old_name, new_name)
                else:
                    logger.warning("Unknown bypass action: %s", action)
            except Exception as e:
                logger.error("Bypass operation %s failed on %s/%s/%s: %s",
                             action, catalog, schema, table, e)

    def _bypass_add_column(
        self, catalog: str, schema: str, table: str,
        col_name: str, col_type: str,
    ) -> None:
        """Add a column directly on the backend, bypassing federation."""
        inspector = self.inspectors[catalog]
        conn = inspector.conn

        if "hive" in catalog:
            # Hive metastore_db: find SD_ID → CD_ID, then insert into COLUMNS_V2
            with conn.cursor() as cur:
                # Get the max column index
                cur.execute(
                    "SELECT c.CD_ID, MAX(c.INTEGER_IDX) as max_idx "
                    "FROM COLUMNS_V2 c "
                    "JOIN SDS s ON c.CD_ID = s.CD_ID "
                    "JOIN TBLS t ON s.SD_ID = t.SD_ID "
                    "JOIN DBS d ON t.DB_ID = d.DB_ID "
                    "WHERE d.NAME = %s AND t.TBL_NAME = %s "
                    "GROUP BY c.CD_ID",
                    (schema, table),
                )
                row = cur.fetchone()
                if not row:
                    logger.warning("Bypass add_column: table %s.%s not found in metastore_db", schema, table)
                    return
                cd_id = row["CD_ID"]
                next_idx = row["max_idx"] + 1

                # Map Gravitino types to Hive types
                hive_type_map = {
                    "integer": "int", "long": "bigint", "float": "float",
                    "double": "double", "string": "string",
                    "decimal(10,2)": "decimal(10,2)",
                }
                hive_type = hive_type_map.get(col_type, col_type)

                cur.execute(
                    "INSERT INTO COLUMNS_V2 (CD_ID, COLUMN_NAME, TYPE_NAME, INTEGER_IDX, COMMENT) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (cd_id, col_name, hive_type, next_idx, "bypass_added"),
                )
                conn.commit()
                logger.info("Bypass: added column %s (%s) to %s.%s in metastore_db",
                            col_name, hive_type, schema, table)

        elif "mysql" in catalog:
            # Direct ALTER TABLE on the MySQL database
            mysql_type_map = {
                "integer": "INT", "long": "BIGINT", "float": "FLOAT",
                "double": "DOUBLE", "string": "VARCHAR(255)",
                "decimal(10,2)": "DECIMAL(10,2)",
            }
            sql_type = mysql_type_map.get(col_type, col_type.upper())
            with pymysql.connect(
                host=self._mysql_cfg.host,
                port=self._mysql_cfg.port,
                user=self._mysql_cfg.user,
                password=self._mysql_cfg.password,
                database=schema,
                autocommit=True,
            ) as alt_conn:
                with alt_conn.cursor() as cur:
                    cur.execute(
                        f"ALTER TABLE `{table}` ADD COLUMN `{col_name}` {sql_type} NULL"
                    )
            logger.info("Bypass: added column %s (%s) to %s.%s via direct MySQL",
                        col_name, sql_type, schema, table)

    def _bypass_drop_table(self, catalog: str, schema: str, table: str) -> None:
        """Drop a table directly on the backend, bypassing federation."""
        inspector = self.inspectors[catalog]

        if "hive" in catalog:
            conn = inspector.conn
            with conn.cursor() as cur:
                # Find TBL_ID and SD_ID
                cur.execute(
                    "SELECT t.TBL_ID, t.SD_ID FROM TBLS t "
                    "JOIN DBS d ON t.DB_ID = d.DB_ID "
                    "WHERE d.NAME = %s AND t.TBL_NAME = %s",
                    (schema, table),
                )
                row = cur.fetchone()
                if not row:
                    logger.warning("Bypass drop_table: %s.%s not found in metastore_db", schema, table)
                    return
                tbl_id = row["TBL_ID"]
                sd_id = row["SD_ID"]

                # Get CD_ID from SDS
                cur.execute("SELECT CD_ID FROM SDS WHERE SD_ID = %s", (sd_id,))
                cd_row = cur.fetchone()
                cd_id = cd_row["CD_ID"] if cd_row else None

                # Delete in order: TABLE_PARAMS, COLUMNS_V2, SDS, TBLS
                cur.execute("DELETE FROM TABLE_PARAMS WHERE TBL_ID = %s", (tbl_id,))
                if cd_id:
                    cur.execute("DELETE FROM COLUMNS_V2 WHERE CD_ID = %s", (cd_id,))
                cur.execute("DELETE FROM SDS WHERE SD_ID = %s", (sd_id,))
                cur.execute("DELETE FROM TBLS WHERE TBL_ID = %s", (tbl_id,))
                conn.commit()
            logger.info("Bypass: dropped table %s.%s from metastore_db", schema, table)

        elif "mysql" in catalog:
            with pymysql.connect(
                host=self._mysql_cfg.host,
                port=self._mysql_cfg.port,
                user=self._mysql_cfg.user,
                password=self._mysql_cfg.password,
                database=schema,
                autocommit=True,
            ) as alt_conn:
                with alt_conn.cursor() as cur:
                    cur.execute(f"DROP TABLE IF EXISTS `{table}`")
            logger.info("Bypass: dropped table %s.%s via direct MySQL", schema, table)

    def _bypass_update_comment(
        self, catalog: str, schema: str, table: str,
        col_name: str, comment: str,
    ) -> None:
        """Update a column comment directly on the backend."""
        inspector = self.inspectors[catalog]

        if "hive" in catalog:
            conn = inspector.conn
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE COLUMNS_V2 c "
                    "JOIN SDS s ON c.CD_ID = s.CD_ID "
                    "JOIN TBLS t ON s.SD_ID = t.SD_ID "
                    "JOIN DBS d ON t.DB_ID = d.DB_ID "
                    "SET c.COMMENT = %s "
                    "WHERE d.NAME = %s AND t.TBL_NAME = %s AND c.COLUMN_NAME = %s",
                    (comment, schema, table, col_name),
                )
                conn.commit()
            logger.info("Bypass: updated comment on %s.%s.%s in metastore_db",
                        schema, table, col_name)

        elif "mysql" in catalog:
            # MySQL: need to get current column type to preserve it
            with pymysql.connect(
                host=self._mysql_cfg.host,
                port=self._mysql_cfg.port,
                user=self._mysql_cfg.user,
                password=self._mysql_cfg.password,
                database="information_schema",
                autocommit=True,
                cursorclass=pymysql.cursors.DictCursor,
            ) as info_conn:
                with info_conn.cursor() as cur:
                    cur.execute(
                        "SELECT COLUMN_TYPE, IS_NULLABLE FROM COLUMNS "
                        "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND COLUMN_NAME = %s",
                        (schema, table, col_name),
                    )
                    col_info = cur.fetchone()

            if col_info:
                col_type = col_info["COLUMN_TYPE"]
                nullable = "NULL" if col_info["IS_NULLABLE"] == "YES" else "NOT NULL"
                with pymysql.connect(
                    host=inspector.conn.host,
                    port=inspector.conn.port,
                    user=inspector.conn.user,
                    password=inspector.conn._password if hasattr(inspector.conn, '_password') else 'mysql',
                    database=schema,
                    autocommit=True,
                ) as alt_conn:
                    with alt_conn.cursor() as cur:
                        cur.execute(
                            f"ALTER TABLE `{table}` MODIFY COLUMN `{col_name}` "
                            f"{col_type} {nullable} COMMENT %s",
                            (comment,),
                        )
                logger.info("Bypass: updated comment on %s.%s.%s via direct MySQL",
                            schema, table, col_name)

    def _bypass_rename_column(
        self, catalog: str, schema: str, table: str,
        old_name: str, new_name: str,
    ) -> None:
        """Rename a column directly on the backend."""
        inspector = self.inspectors[catalog]

        if "hive" in catalog:
            conn = inspector.conn
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE COLUMNS_V2 c "
                    "JOIN SDS s ON c.CD_ID = s.CD_ID "
                    "JOIN TBLS t ON s.SD_ID = t.SD_ID "
                    "JOIN DBS d ON t.DB_ID = d.DB_ID "
                    "SET c.COLUMN_NAME = %s "
                    "WHERE d.NAME = %s AND t.TBL_NAME = %s AND c.COLUMN_NAME = %s",
                    (new_name, schema, table, old_name),
                )
                conn.commit()
            logger.info("Bypass: renamed column %s→%s in %s.%s in metastore_db",
                        old_name, new_name, schema, table)

        elif "mysql" in catalog:
            # Need column type info first
            with pymysql.connect(
                host=self._mysql_cfg.host,
                port=self._mysql_cfg.port,
                user=self._mysql_cfg.user,
                password=self._mysql_cfg.password,
                database="information_schema",
                autocommit=True,
                cursorclass=pymysql.cursors.DictCursor,
            ) as info_conn:
                with info_conn.cursor() as cur:
                    cur.execute(
                        "SELECT COLUMN_TYPE FROM COLUMNS "
                        "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND COLUMN_NAME = %s",
                        (schema, table, old_name),
                    )
                    col_info = cur.fetchone()

            if col_info:
                col_type = col_info["COLUMN_TYPE"]
                with pymysql.connect(
                    host=inspector.conn.host,
                    port=inspector.conn.port,
                    user=inspector.conn.user,
                    password=inspector.conn._password if hasattr(inspector.conn, '_password') else 'mysql',
                    database=schema,
                    autocommit=True,
                ) as alt_conn:
                    with alt_conn.cursor() as cur:
                        cur.execute(
                            f"ALTER TABLE `{table}` CHANGE COLUMN `{old_name}` "
                            f"`{new_name}` {col_type}"
                        )
                logger.info("Bypass: renamed column %s→%s in %s.%s via direct MySQL",
                            old_name, new_name, schema, table)

    def _get_entity_store_state(
        self, catalog: str, schema: str, table: str,
    ) -> Optional[Dict]:
        """Query the Gravitino entity store (gravitino_meta) for a table record."""
        try:
            from sonar.config import MySQLConfig
            mysql_cfg = MySQLConfig()
            conn = pymysql.connect(
                host=mysql_cfg.host,
                port=mysql_cfg.port,
                user=mysql_cfg.user,
                password=mysql_cfg.password,
                database="gravitino_meta",
                cursorclass=pymysql.cursors.DictCursor,
                autocommit=True,
            )
            with conn.cursor() as cur:
                # Find the table record — join through catalog and schema
                cur.execute(
                    "SELECT tm.table_id, tm.table_name, tm.deleted_at, "
                    "tm.current_version, tm.last_version, tm.audit_info "
                    "FROM table_meta tm "
                    "JOIN schema_meta sm ON tm.schema_id = sm.schema_id "
                    "JOIN catalog_meta cm ON tm.catalog_id = cm.catalog_id "
                    "WHERE cm.catalog_name = %s AND sm.schema_name = %s "
                    "AND tm.table_name = %s "
                    "ORDER BY tm.deleted_at ASC",
                    (catalog, schema, table),
                )
                rows = cur.fetchall()
                conn.close()

                if not rows:
                    return {"found": False, "records": []}

                records = []
                for row in rows:
                    records.append({
                        "table_id": row["table_id"],
                        "table_name": row["table_name"],
                        "deleted_at": row["deleted_at"],
                        "is_active": row["deleted_at"] == 0,
                        "current_version": row["current_version"],
                        "last_version": row["last_version"],
                    })

                return {
                    "found": True,
                    "records": records,
                    "active_count": sum(1 for r in records if r["is_active"]),
                    "deleted_count": sum(1 for r in records if not r["is_active"]),
                }
        except Exception as e:
            logger.warning("Entity store query failed: %s", e)
            return None

    def _evaluate_layer(self, probe: Probe, trace: ExecutionTrace) -> Optional[Violation]:
        """Evaluate pi_layer for a probe with backend state."""
        return evaluate_pi_layer(probe.id, trace)

    def _evaluate_invariant(self, probe: Probe, trace: ExecutionTrace) -> Optional[Violation]:
        """Evaluate pi_inv for single-trace invariant strategy probes."""
        # Determine invariant type from probe ID
        inv_type = ""
        if "create_load_identity" in probe.id:
            inv_type = "create_load_identity"
        elif "drop_idempotency" in probe.id:
            inv_type = "drop_idempotency"
        elif "duplicate_col_reject" in probe.id:
            inv_type = "duplicate_rejection"
        elif "preservation" in probe.id:
            inv_type = "preservation"
        elif "visibility" in probe.id:
            inv_type = "visibility"

        if inv_type:
            return evaluate_pi_inv(probe.id, [trace], inv_type)
        return None

    def _evaluate_paired_invariants(
        self,
        probes: List[Probe],
        traces: List[ExecutionTrace],
    ) -> List[Violation]:
        """Evaluate paired-probe invariants: commutativity and determinism."""
        violations = []

        # Build index: probe_id -> (probe, trace)
        probe_map = {p.id: (p, t) for p, t in zip(probes, traces)}

        # Commutativity: type conversion paths
        for catalog in self.config.catalogs:
            chain_id = f"s2_comm_type_chain_{catalog}"
            direct_id = f"s2_comm_type_direct_{catalog}"
            if chain_id in probe_map and direct_id in probe_map:
                _, trace_a = probe_map[chain_id]
                _, trace_b = probe_map[direct_id]
                v = evaluate_pi_inv(
                    f"s2_comm_type_{catalog}",
                    [trace_a, trace_b],
                    "commutativity",
                )
                if v:
                    violations.append(v)

        # Commutativity: structural operations
        for catalog in self.config.catalogs:
            cr_id = f"s2_comm_struct_cr_{catalog}"
            rc_id = f"s2_comm_struct_rc_{catalog}"
            if cr_id in probe_map and rc_id in probe_map:
                _, trace_c = probe_map[cr_id]
                _, trace_d = probe_map[rc_id]
                v = evaluate_pi_inv(
                    f"s2_comm_struct_{catalog}",
                    [trace_c, trace_d],
                    "commutativity",
                )
                if v:
                    violations.append(v)

        # Determinism
        for catalog in self.config.catalogs:
            r1_id = f"s2_determinism_run1_{catalog}"
            r2_id = f"s2_determinism_run2_{catalog}"
            if r1_id in probe_map and r2_id in probe_map:
                _, trace_r1 = probe_map[r1_id]
                _, trace_r2 = probe_map[r2_id]
                v = evaluate_pi_inv(
                    f"s2_determinism_{catalog}",
                    [trace_r1, trace_r2],
                    "determinism",
                )
                if v:
                    violations.append(v)

        return violations

    def _evaluate_entity_store_visibility(
        self,
        probes: List[Probe],
        traces: List[ExecutionTrace],
    ) -> List[Violation]:
        """Check entity store for orphan records after visibility probes."""
        violations = []

        for probe, trace in zip(probes, traces):
            if "visibility" not in probe.id:
                continue
            es_state = trace.entity_store_state
            if not es_state or not es_state.get("found"):
                continue

            # Check if there are still-active records (deleted_at == 0)
            # after the table was dropped
            active_count = es_state.get("active_count", 0)
            if active_count > 0:
                violations.append(Violation(
                    probe_id=probe.id + "_entity_store",
                    predicate="pi_inv",
                    expected="no active entity store records after drop",
                    observed=f"{active_count} active record(s) in entity store",
                    delta=es_state,
                    traces=[trace],
                    classification="entity_store_orphan",
                ))

        return violations

    def _evaluate_bypass_comparison(
        self,
        probes: List[Probe],
        traces: List[ExecutionTrace],
    ) -> List[Violation]:
        """Compare API-path vs bypass-path probes for Strategy 3."""
        violations = []
        probe_map = {p.id: (p, t) for p, t in zip(probes, traces)}

        for catalog in self.config.catalogs:
            api_id = f"s3_api_addcol_{catalog}"
            bypass_id = f"s3_bypass_addcol_{catalog}"

            if api_id not in probe_map or bypass_id not in probe_map:
                continue

            _, api_trace = probe_map[api_id]
            _, bypass_trace = probe_map[bypass_id]

            # Compare: does the bypass path produce the same schema as the API path?
            api_body = api_trace.fed_response_body or {}
            bypass_body = bypass_trace.fed_response_body or {}

            api_cols = api_body.get("table", {}).get("columns", [])
            if not api_cols:
                api_cols = api_body.get("columns", [])
            bypass_cols = bypass_body.get("table", {}).get("columns", [])
            if not bypass_cols:
                bypass_cols = bypass_body.get("columns", [])

            # Normalize column names/types for comparison
            api_set = {(c.get("name", "").lower(), c.get("type", "").lower())
                       for c in api_cols if isinstance(c, dict)}
            bypass_set = {(c.get("name", "").lower(), c.get("type", "").lower())
                          for c in bypass_cols if isinstance(c, dict)}

            if api_set != bypass_set:
                only_api = api_set - bypass_set
                only_bypass = bypass_set - api_set
                violations.append(Violation(
                    probe_id=f"s3_api_vs_bypass_{catalog}",
                    predicate="pi_layer",
                    expected="API path and bypass path produce identical schema",
                    observed=f"schemas differ: only_in_api={only_api}, only_in_bypass={only_bypass}",
                    delta={
                        "api_columns": sorted([list(c) for c in api_set]),
                        "bypass_columns": sorted([list(c) for c in bypass_set]),
                        "only_in_api": sorted([list(c) for c in only_api]),
                        "only_in_bypass": sorted([list(c) for c in only_bypass]),
                    },
                    traces=[api_trace, bypass_trace],
                    classification="api_bypass_divergence",
                ))

            # Check drift probes
            drift_id = f"s3_drift_{catalog}"
            if drift_id in probe_map:
                _, drift_trace = probe_map[drift_id]
                drift_body = drift_trace.fed_response_body or {}
                drift_cols = drift_body.get("table", {}).get("columns", [])
                if not drift_cols:
                    drift_cols = drift_body.get("columns", [])

                col_names = [c.get("name", "").lower() for c in drift_cols if isinstance(c, dict)]

                # Check structural drift detection (col3 added via bypass)
                structural_detected = "col3" in col_names

                # Check comment drift detection
                comment_detected = False
                for c in drift_cols:
                    if isinstance(c, dict) and c.get("name", "").lower() == "col1":
                        comment = c.get("comment", "")
                        if comment and "bypass" in str(comment).lower():
                            comment_detected = True

                drift_detail = {
                    "structural_drift_detected": structural_detected,
                    "comment_drift_detected": comment_detected,
                    "columns_returned": col_names,
                }

                if not structural_detected or not comment_detected:
                    violations.append(Violation(
                        probe_id=f"s3_drift_reconciliation_{catalog}",
                        predicate="pi_layer",
                        expected="all bypass mutations reconciled on loadTable",
                        observed=f"structural={structural_detected}, comment={comment_detected}",
                        delta=drift_detail,
                        traces=[drift_trace],
                        classification="selective_reconciliation",
                    ))

            # Check lifecycle reverse-delete probe
            rev_del_id = f"s3_lifecycle_rev_delete_{catalog}"
            if rev_del_id in probe_map:
                _, rev_trace = probe_map[rev_del_id]
                es_state = rev_trace.entity_store_state

                if rev_trace.fed_response_code == 0:
                    # Table still visible via API after backend deletion
                    violations.append(Violation(
                        probe_id=f"s3_stale_federation_{catalog}",
                        predicate="pi_layer",
                        expected="loadTable fails after backend deletion",
                        observed=f"loadTable succeeded (code={rev_trace.fed_response_code})",
                        delta={
                            "entity_store_state": es_state,
                            "fed_response": rev_trace.fed_response_body,
                        },
                        traces=[rev_trace],
                        classification="stale_federation_view",
                    ))

                if es_state and es_state.get("found"):
                    active = es_state.get("active_count", 0)
                    if active > 0:
                        violations.append(Violation(
                            probe_id=f"s3_entity_store_stale_{catalog}",
                            predicate="pi_layer",
                            expected="entity store reflects backend deletion",
                            observed=f"{active} active record(s) remain in entity store",
                            delta=es_state,
                            traces=[rev_trace],
                            classification="entity_store_stale_after_bypass_delete",
                        ))

        return violations

    def _evaluate_cross(
        self,
        probes: List[Probe],
        traces: List[ExecutionTrace],
    ) -> List[Violation]:
        """Evaluate pi_cross by grouping traces from the same operation across catalogs."""
        violations = []

        # Build a map: base_probe_key -> {catalog: trace}
        # Strip catalog suffix to group same operations
        groups: Dict[str, Dict[str, ExecutionTrace]] = defaultdict(dict)
        for probe, trace in zip(probes, traces):
            # Remove trailing _<catalog> to get the base operation key
            catalog = probe.target_catalog
            base_key = probe.id
            if base_key.endswith(f"_{catalog}"):
                base_key = base_key[: -len(f"_{catalog}")]
            groups[base_key][catalog] = trace

        for base_key, traces_by_catalog in groups.items():
            v = evaluate_pi_cross(base_key, traces_by_catalog)
            if v:
                violations.append(v)

        return violations
