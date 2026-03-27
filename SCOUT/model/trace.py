from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from sonar.model.operations import Operation


@dataclass
class ExecutionTrace:
    """Trace = (R_fed, {R_ci}, S_E, {S_ci}) as per Definition 8."""
    probe_id: str
    timestamp: str
    federation_platform: str
    catalog_backend: str
    fed_response_code: int
    fed_response_body: Dict[str, Any]
    backend_state: Optional[Dict[str, Any]] = None
    entity_store_state: Optional[Dict[str, Any]] = None
    # Overrides the outcome derived from fed_response_code when pi_layer detects
    # a semantic deviation on an otherwise-accepted operation (e.g., silent
    # precision loss).  Set to "partial" by the runner after pi_layer evaluation.
    semantic_outcome: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "probe_id": self.probe_id,
            "timestamp": self.timestamp,
            "federation_platform": self.federation_platform,
            "catalog_backend": self.catalog_backend,
            "fed_response_code": self.fed_response_code,
            "fed_response_body": self.fed_response_body,
            "backend_state": self.backend_state,
            "entity_store_state": self.entity_store_state,
            "semantic_outcome": self.semantic_outcome,
        }


@dataclass
class Probe:
    """A single test probe to be executed."""
    id: str
    strategy: str
    operation: Operation
    target_catalog: str
    schema_name: str = "sonar_test"
    setup: List[Operation] = field(default_factory=list)
    teardown: List[Operation] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "strategy": self.strategy,
            "operation": {
                "name": self.operation.name,
                "op_class": self.operation.op_class.value,
                "params": self.operation.params,
            },
            "target_catalog": self.target_catalog,
            "schema_name": self.schema_name,
        }
