# SONAR: Semantic Inconsistency Detector for Catalog Federation

## What You're Building

SONAR is a **Python-based external testing framework** that detects semantic divergence in metadata federation systems. It sends identical metadata operations to multiple federation platforms and catalog backends, then compares the results to find where the unified API abstraction breaks.

SONAR is NOT a plugin or internal component of any platform. It is a **cross-system orchestrator** that interacts with all platforms via REST APIs and direct DB connections.

## Architecture Overview

```
sonar/
├── __init__.py
├── main.py                    # CLI entry point
├── config.py                  # Environment configuration (endpoints, credentials)
│
├── model/
│   ├── __init__.py
│   ├── types.py               # Type space T (all federation-level types)
│   ├── operations.py          # Operation set O (lifecycle, alter, read)
│   ├── state.py               # State model S (schema, table, column representations)
│   ├── trace.py               # Execution trace dataclass
│   └── violation.py           # Violation record (probe, predicate, Δ, trace, classification)
│
├── federation/                # Federation platform adapters (REST only)
│   ├── __init__.py
│   ├── base.py                # Abstract FederationAdapter interface
│   ├── gravitino.py           # Gravitino REST API adapter
│   ├── unity_catalog.py       # Unity Catalog OSS REST API adapter
│   └── polaris.py             # Apache Polaris Iceberg REST adapter
│
├── backend/                   # Direct backend inspection (DB connections)
│   ├── __init__.py
│   ├── base.py                # Abstract BackendInspector interface
│   ├── hive.py                # HMS metastore_db via pymysql
│   ├── iceberg.py             # Iceberg JDBC catalog tables via SQL
│   ├── mysql.py               # MySQL information_schema via pymysql
│   ├── postgres.py            # PostgreSQL pg_catalog via psycopg2
│   └── hadoop.py              # Hadoop catalog (HDFS metadata inspection)
│
├── probe/                     # Probe generation (3 strategies)
│   ├── __init__.py
│   ├── generator.py           # Main probe generator (dispatches to strategies)
│   ├── strategy1_space.py     # Semantic Space Exploration
│   ├── strategy2_invariant.py # Invariant-Driven Stressing
│   └── strategy3_path.py      # Path Differential Probing
│
├── oracle/                    # Expectation predicates (Π)
│   ├── __init__.py
│   ├── pi_cross.py            # π_cross: cross-catalog consistency
│   ├── pi_layer.py            # π_layer: cross-layer consistency (federation vs backend)
│   └── pi_inv.py              # π_inv: semantic invariants
│
├── engine/                    # Probe execution engine
│   ├── __init__.py
│   └── runner.py              # Execute probes, collect traces, evaluate oracles
│
└── output/
    ├── __init__.py
    └── reporter.py            # Structured JSON/CSV output + summary report
```

## Environment

- **Kubernetes namespace**: `metalake`
- **All services accessible from within the cluster** (SONAR runs as a Pod or via `kubectl exec`)
- **Cluster DNS format**: `<service>.metalake.svc.cluster.local` (short name `<service>` also works within the namespace)

### Federation Platforms (REST APIs)

| Platform | Base URL | Notes |
|----------|----------|-------|
| Gravitino | `http://gravitino:8090/api/metalakes/metalake_demo` | Metalake name is `metalake_demo`. Response format: `{"code": 0, ...}` for success |
| Unity Catalog | `http://unitycatalog:8080/api/2.1/unity-catalog` | No auth required. Single built-in catalog named `unity` |
| Polaris | `http://polaris:8181/api` | **Requires OAuth token** (see below). Iceberg REST catalog protocol |

#### Polaris Authentication

Polaris uses internal OAuth with client_credentials flow. Root credentials are auto-generated on startup (in-memory persistence — credentials reset on pod restart).

```python
# 1. Get root credentials from pod logs (or from env var if injected)
#    Format: "<client_id>:<client_secret>"
#    Example: "3f283be9baac47be:b5d2b54901f79b3411a8581904ce023c"

# 2. Exchange for access token
POST http://polaris:8181/api/catalog/v1/oauth/tokens
Content-Type: application/x-www-form-urlencoded
Body: grant_type=client_credentials&client_id=<id>&client_secret=<secret>&scope=PRINCIPAL_ROLE:ALL

# 3. Use token in subsequent requests
Authorization: Bearer <access_token>
```

Management API (create/list catalogs): `http://polaris:8181/api/management/v1/catalogs`
Iceberg REST API (namespaces/tables): `http://polaris:8181/api/catalog/v1/{catalog}/namespaces`

### Backend Catalog Stores (Direct DB Access)

| Backend | Host | Port | Database | Notes |
|---------|------|------|----------|-------|
| HMS metastore | `mysql` | 3306 | `metastore_db` | Hive table/schema metadata |
| Iceberg JDBC | `mysql` | 3306 | `db` | Tables: `iceberg_tables`, `iceberg_namespace_properties` |
| MySQL catalog | `mysql` | 3306 | target schemas | Direct MySQL schemas managed by Gravitino `catalog_mysql` |
| PostgreSQL catalog | `postgresql` | 5432 | target databases | **Service name is `postgresql`**, not `postgres` |
| Gravitino entity store | `mysql` | 3306 | `gravitino_meta` | Gravitino's own metadata (catalog/schema/table entity records) |
| Hadoop/HDFS | `hdfs` | 9000 | N/A | HDFS NameNode RPC |

### Credentials

| Service | User | Password |
|---------|------|----------|
| MySQL | `mysql` | `mysql` |
| PostgreSQL | `postgres` | `postgres` |

### Available Gravitino Catalogs

| Catalog Name | Provider | Backend | Operational Status |
|-------------|----------|---------|-------------------|
| `catalog_hive` | `hive` | HMS (Thrift → MySQL `metastore_db`) | Working |
| `catalog_iceberg` | `lakehouse-iceberg` | JDBC (MySQL `db`) | Working (may need JDBC reconnect after idle) |
| `catalog_mysql` | `jdbc-mysql` | MySQL direct | Working |
| `catalog_postgres` | `jdbc-postgresql` | PostgreSQL | Partially broken (`db` database may not exist) |

### Known Operational Quirks

These affect probe design and must be handled in the adapters:

1. **Hive columns must be nullable**: Gravitino Hive catalog rejects `"nullable": false` — it claims Hive 2.x compatibility. Always use `"nullable": true`.
2. **Iceberg JDBC connection staleness**: After ~8h idle, the Iceberg catalog's MySQL JDBC connection times out (`wait_timeout`). The catalog needs to be dropped and recreated, or the Gravitino pod restarted. Use `autoReconnect=true` in JDBC URL if recreating.
3. **Unity Catalog MANAGED tables disabled**: UC returns error for `table_type: "MANAGED"`. Use `"EXTERNAL"` with a `storage_location`.
4. **Polaris catalogs need S3/GCS/AZURE storage type**: `FILE` storage type is rejected by the 1.3.0-incubating image despite being listed in config. Use `S3` with a placeholder location for metadata-only testing.
5. **Polaris credentials are ephemeral**: In-memory persistence means credentials reset on every pod restart. SONAR must fetch fresh credentials before each run.
6. **Gravitino catalog_postgres broken**: The PostgreSQL catalog expects a database named `db` which doesn't exist. Probes targeting this catalog will fail at connection time.

**IMPORTANT**: Use `config.py` with environment variables so all endpoints and credentials can be overridden at runtime without code changes.

## Implementation Priority (Must-Have First)

### Phase 1: Core Model + Gravitino Adapter + Strategy 1 (START HERE)

This is the minimum viable SONAR that can reproduce our existing experiments.

#### 1A. model/ — Data classes

```python
# model/types.py
# The type space T exposed by federation APIs
FEDERATION_TYPES = [
    "integer", "long", "float", "double", "string",
    "boolean", "byte", "short", "binary",
    "date", "time", "timestamp", "timestamp_tz",
    "decimal(10,2)", "varchar(100)", "char(50)"
]

# Type pairs for widening/narrowing exploration
CORE_TYPE_PAIRS = [
    # The 6x6 matrix from Experiment 1
    ("integer", "long"), ("integer", "float"), ("integer", "double"),
    ("integer", "string"), ("integer", "decimal(10,2)"),
    ("long", "integer"), ("long", "float"), ("long", "double"),
    ("long", "string"), ("long", "decimal(10,2)"),
    # ... all 30 directional pairs from 6 types
]
```

```python
# model/operations.py
from enum import Enum
from dataclasses import dataclass
from typing import Optional, Dict, Any

class OpClass(Enum):
    LIFECYCLE = "lifecycle"
    ALTER = "alter"
    READ = "read"

@dataclass
class Operation:
    name: str
    op_class: OpClass
    params: Dict[str, Any]

# Standard operation templates
LIFECYCLE_OPS = ["createSchema", "dropSchema", "createTable", "dropTable"]
ALTER_OPS = ["addColumn", "dropColumn", "renameColumn", "updateColumnType",
             "updateColumnComment", "updateColumnNullability", "updateColumnPosition"]
READ_OPS = ["listTables", "loadTable", "getSchema"]
```

```python
# model/trace.py
@dataclass
class ExecutionTrace:
    """Trace = (R_fed, {R_ci}, S_E, {S_ci}) as per Definition 8"""
    probe_id: str
    timestamp: str
    federation_platform: str
    catalog_backend: str
    # Federation API response
    fed_response_code: int
    fed_response_body: dict
    # Backend direct observation
    backend_state: Optional[dict]  # None if not inspected
    # Entity store state (if applicable)
    entity_store_state: Optional[dict]

@dataclass
class Violation:
    """V = (p, π, Δ, trace, cls) as per Algorithm 1"""
    probe_id: str
    predicate: str           # "pi_cross" | "pi_layer" | "pi_inv"
    expected: Any
    observed: Any
    delta: dict              # structured deviation
    traces: list             # list of ExecutionTrace
    classification: str      # divergence axis
```

#### 1B. federation/base.py — Abstract interface

```python
from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional

class FederationAdapter(ABC):
    """Interface for interacting with a catalog federation platform via REST."""

    @abstractmethod
    def create_schema(self, catalog: str, schema: str, properties: Dict = None) -> dict:
        pass

    @abstractmethod
    def drop_schema(self, catalog: str, schema: str, cascade: bool = False) -> dict:
        pass

    @abstractmethod
    def create_table(self, catalog: str, schema: str, table: str,
                     columns: List[Dict], properties: Dict = None) -> dict:
        pass

    @abstractmethod
    def drop_table(self, catalog: str, schema: str, table: str, purge: bool = False) -> dict:
        pass

    @abstractmethod
    def load_table(self, catalog: str, schema: str, table: str) -> dict:
        pass

    @abstractmethod
    def list_tables(self, catalog: str, schema: str) -> list:
        pass

    @abstractmethod
    def alter_table(self, catalog: str, schema: str, table: str,
                    updates: List[Dict]) -> dict:
        """Apply schema changes (addColumn, updateType, etc.)"""
        pass

    @abstractmethod
    def get_catalogs(self) -> list:
        """List available catalog backends."""
        pass

    @abstractmethod
    def get_supported_types(self) -> list:
        """Return the type space this platform exposes."""
        pass
```

#### 1C. federation/gravitino.py — First adapter

Implement the Gravitino REST API adapter. Reference the API patterns from our experiments:

```
Base URL: http://gravitino:8090/api/metalakes/metalake_demo

Endpoints:
  GET    /catalogs                                            → listCatalogs
  POST   /catalogs/{catalog}/schemas                          → createSchema
  DELETE /catalogs/{catalog}/schemas/{schema}?cascade=true     → dropSchema
  POST   /catalogs/{catalog}/schemas/{schema}/tables           → createTable
  DELETE /catalogs/{catalog}/schemas/{schema}/tables/{table}    → dropTable
  GET    /catalogs/{catalog}/schemas/{schema}/tables/{table}    → loadTable
  GET    /catalogs/{catalog}/schemas/{schema}/tables            → listTables
  PUT    /catalogs/{catalog}/schemas/{schema}/tables/{table}    → alterTable

Response format: {"code": 0, ...} for success, {"code": 1001, "message": ...} for error
Error codes: 1001=IllegalArgument, 1003=NoSuchEntity, 1004=AlreadyExists, 1006=NotSupported
```

**Hive-specific**: All columns must use `"nullable": true`. Create table requires `"input-format"` and `"output-format"` properties for ORC/Parquet.

**Iceberg-specific**: Tables created via Gravitino's lakehouse-iceberg provider. Column types may differ from Hive (e.g., Iceberg supports `timestamp_tz`, Hive does not).

#### 1D. probe/strategy1_space.py — Semantic Space Exploration

```python
def generate_type_widening_probes(type_pairs, catalogs):
    """
    For each (from_type, to_type) pair, generate a probe that:
    1. Creates a fresh table with a column of from_type
    2. Attempts updateColumnType to to_type
    3. Records accept/reject/partial outcome
    
    Each probe is executed on every catalog independently (fresh table each time).
    """
    probes = []
    for from_t, to_t in type_pairs:
        for catalog in catalogs:
            probes.append(Probe(
                id=f"s1_type_{from_t}_{to_t}_{catalog}",
                strategy="semantic_space",
                operation=Operation("updateColumnType", OpClass.ALTER,
                    {"column": "test_col", "from_type": from_t, "to_type": to_t}),
                target_catalog=catalog,
                setup=[
                    Operation("createTable", OpClass.LIFECYCLE,
                        {"table": f"sonar_s1_{from_t}_{to_t}",
                         "columns": [{"name": "test_col", "type": from_t, "nullable": True}]})
                ],
                teardown=[
                    Operation("dropTable", OpClass.LIFECYCLE,
                        {"table": f"sonar_s1_{from_t}_{to_t}"})
                ]
            ))
    return probes

def generate_operation_probes(operations, catalogs):
    """
    For each structural operation, generate a probe that:
    1. Creates a standard base table
    2. Applies the operation
    3. Records outcome
    """
    # Base table schema for all operation probes
    BASE_COLUMNS = [
        {"name": "id", "type": "integer", "nullable": True},
        {"name": "name", "type": "string", "nullable": True},
        {"name": "val", "type": "double", "nullable": True},
        {"name": "score", "type": "float", "nullable": True},
    ]
    # ... generate probes for each operation × catalog
```

#### 1E. oracle/pi_cross.py — Cross-catalog consistency check

```python
def evaluate_pi_cross(traces_by_catalog: Dict[str, ExecutionTrace]) -> Optional[Violation]:
    """
    π_cross: For the same operation, do all catalogs produce equivalent outcomes?
    
    Equivalence is checked at semantic class level:
    - accept vs reject vs partial (not raw response body)
    - For accept: structural comparison of resulting schema
    """
    outcomes = {}
    for catalog, trace in traces_by_catalog.items():
        if trace.fed_response_code == 0:
            outcomes[catalog] = "accept"
        elif trace.fed_response_code in (1001, 1006):
            outcomes[catalog] = "reject"
        else:
            outcomes[catalog] = "partial"
    
    # Check if all outcomes are the same
    unique_outcomes = set(outcomes.values())
    if len(unique_outcomes) > 1:
        return Violation(
            predicate="pi_cross",
            expected="unanimous outcome",
            observed=outcomes,
            delta={"divergent_pairs": _compute_divergent_pairs(outcomes)},
            classification=_classify_divergence(outcomes)
        )
    return None  # no violation
```

#### 1F. engine/runner.py — Execution engine

```python
def run_sonar(config, federation_adapter, backend_inspectors, probe_generator):
    """
    Algorithm 1 implementation.
    
    Input: F, Σ, I
    Output: V (violation set)
    """
    # Step 1: Generate probes
    probes = probe_generator.generate_all()
    
    violations = []
    
    for probe in probes:
        # Step 2: Setup (create fresh table)
        for setup_op in probe.setup:
            federation_adapter.execute(setup_op, probe.target_catalog)
        
        # Step 3: Execute probe operation via federation API
        fed_result = federation_adapter.execute(probe.operation, probe.target_catalog)
        
        # Step 4: Collect trace
        trace = ExecutionTrace(
            probe_id=probe.id,
            federation_platform=config.platform_name,
            catalog_backend=probe.target_catalog,
            fed_response_code=fed_result.get("code", -1),
            fed_response_body=fed_result,
            backend_state=None,  # populated by backend inspector if π_layer
            entity_store_state=None,
        )
        
        # Step 5: Teardown
        for teardown_op in probe.teardown:
            federation_adapter.execute(teardown_op, probe.target_catalog)
        
        # Collect traces per probe_id for cross-catalog comparison
        # (traces are grouped after all catalogs are probed)
    
    # Step 6: Evaluate oracles
    for probe_group in group_by_operation(all_traces):
        violation = evaluate_pi_cross(probe_group)
        if violation:
            violations.append(violation)
    
    return violations
```

#### 1G. output/reporter.py — Structured output

```python
def write_results(violations, output_dir):
    """
    Write structured violation report.
    
    Output files:
    - violations.json: Full violation records
    - summary.csv: One row per probe with outcome columns
    - divergence_matrix.csv: Catalog × operation acceptance matrix
    - report.md: Human-readable summary
    """
```

### Phase 2: Add Unity Catalog + Polaris Adapters

Once Gravitino adapter works end-to-end, add:
- `federation/unity_catalog.py` — UC REST API
- `federation/polaris.py` — Iceberg REST protocol

Each adapter implements the same `FederationAdapter` interface. The probes and oracle are **completely unchanged** — only the federation adapter is swapped. This is the "pluggable" design.

#### Unity Catalog API Reference

```
Base URL: http://unitycatalog:8080/api/2.1/unity-catalog

Endpoints:
  GET    /catalogs                                    → listCatalogs
  GET    /schemas?catalog_name={catalog}              → listSchemas
  POST   /schemas                                     → createSchema (body: {name, catalog_name, comment})
  DELETE /schemas/{full_name}                          → dropSchema (full_name = "catalog.schema")
  POST   /tables                                      → createTable (body: {name, catalog_name, schema_name, table_type, data_source_format, columns, storage_location})
  GET    /tables?catalog_name={c}&schema_name={s}     → listTables
  GET    /tables/{full_name}                           → loadTable (full_name = "catalog.schema.table")
  DELETE /tables/{full_name}                           → dropTable

Notes:
- No authentication required
- table_type must be "EXTERNAL" (MANAGED is disabled)
- data_source_format: "DELTA", "PARQUET", "CSV", etc.
- storage_location is required for EXTERNAL tables (use "/tmp/sonar/<table>" for testing)
- Column schema: {"name": "col", "type_name": "INT", "type_text": "int", "type_json": "{...}", "position": 0}
- UC type names differ from Gravitino: INT vs integer, STRING vs string, DOUBLE vs double
- ALTER TABLE (schema evolution) is via PATCH /tables/{full_name} with column change list
```

#### Polaris API Reference (Iceberg REST Protocol)

```
Management API: http://polaris:8181/api/management/v1
Catalog API:    http://polaris:8181/api/catalog/v1/{catalog}

Management endpoints (catalog lifecycle):
  POST   /catalogs                                    → createCatalog
  GET    /catalogs                                    → listCatalogs
  DELETE /catalogs/{catalog}                           → dropCatalog

Catalog endpoints (Iceberg REST spec):
  POST   /{catalog}/namespaces                        → createNamespace
  GET    /{catalog}/namespaces                         → listNamespaces
  DELETE /{catalog}/namespaces/{ns}                    → dropNamespace
  POST   /{catalog}/namespaces/{ns}/tables             → createTable (Iceberg format)
  GET    /{catalog}/namespaces/{ns}/tables             → listTables
  GET    /{catalog}/namespaces/{ns}/tables/{table}     → loadTable
  DELETE /{catalog}/namespaces/{ns}/tables/{table}     → dropTable

Notes:
- ALL requests require Bearer token (see Polaris Authentication section above)
- Catalog creation requires storageConfigInfo with storageType "S3", "GCS", or "AZURE"
- Polaris uses Iceberg table schema format (struct fields with field IDs), not Gravitino format
- Namespace = schema equivalent
- In-memory persistence: all state is lost on pod restart
```

### Phase 3: Add Backend Inspectors (π_layer)

For cross-layer consistency checking:
- `backend/hive.py` — Query `mysql:3306/metastore_db` directly (tables: `TBLS`, `COLUMNS_V2`, `SDS`, `DBS`)
- `backend/iceberg.py` — Query `mysql:3306/db` directly (tables: `iceberg_tables`, `iceberg_namespace_properties`)
- `backend/mysql.py` — Query `mysql:3306/information_schema` directly for Gravitino `catalog_mysql` targets
- `backend/postgres.py` — Query `postgresql:5432/pg_catalog` directly for Gravitino `catalog_postgres` targets
- `backend/gravitino_store.py` — Query `mysql:3306/gravitino_meta` for entity store state (tables: `catalog_meta`, `schema_meta`, `table_meta`, `column_meta`)

### Phase 4: Add Strategy 2 + Strategy 3

- `probe/strategy2_invariant.py` — Template-based sequence generation
- `probe/strategy3_path.py` — API vs bypass vs multi-step path probing

## Coding Conventions

- **All code comments in English**
- **Python 3.10+**, type hints everywhere
- **No hardcoded endpoints** — everything in `config.py` via env vars
- **dataclasses** for all model objects (not dicts)
- **logging** via Python `logging` module, not print()
- **Each probe is independent** — fresh table created and destroyed per probe
- **Naming**: `snake_case` for files/variables, `PascalCase` for classes

## Dependencies

```
requests          # REST API calls
pymysql           # MySQL/HMS access
psycopg2-binary   # PostgreSQL access
click             # CLI
```

No heavy frameworks. Keep it lean.

## Running

```bash
# Run Strategy 1 against Gravitino with all working catalogs
python -m sonar.main \
  --platform gravitino \
  --strategy semantic_space \
  --catalogs catalog_hive,catalog_iceberg,catalog_mysql \
  --output-dir results/gravitino_s1/

# Run against Unity Catalog (single catalog "unity", schemas are the units)
python -m sonar.main \
  --platform unity_catalog \
  --strategy semantic_space \
  --catalogs unity \
  --output-dir results/uc_s1/

# Run against Polaris (must create a catalog first via management API)
# Polaris catalogs are created at runtime, not pre-existing.
# SONAR should create a test catalog as part of setup if it doesn't exist.
python -m sonar.main \
  --platform polaris \
  --strategy semantic_space \
  --catalogs polaris_test \
  --output-dir results/polaris_s1/
```

**Note on cross-platform comparison**: Gravitino is a **federation layer** with multiple catalog backends (Hive, Iceberg, MySQL). Unity Catalog and Polaris are each a **single catalog** — the divergence analysis for UC/Polaris focuses on comparing their behavior against Gravitino's catalog backends for the same operations, not on internal multi-backend divergence.

## Success Criteria

1. **Gravitino Strategy 1 reproduces Experiment 1 results**: 93.3% divergence rate for type widening across Hive/Iceberg/MySQL
2. **Same probes on UC and Polaris**: produces comparable (not necessarily identical) divergence data
3. **Structured output**: violations.json that maps directly to §5 Evaluation tables
4. **Clean separation**: swapping federation adapter does NOT change any probe or oracle code

## Critical Reminders

1. **SONAR is a semantic inconsistency detector, NOT a platform-specific tool.** The core engine must be platform-agnostic.
2. **Federation adapters only do REST calls.** No JVM, no SDK, no internal integration.
3. **Every probe creates a fresh table and cleans up after.** No state leaks between probes.
4. **Outcome normalization for π_cross**: compare at semantic class level (accept/reject/partial), not raw HTTP response.
5. **All results must be reproducible**: same config → same probes → same output structure.
6. 