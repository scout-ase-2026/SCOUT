from dataclasses import dataclass, field
from typing import Any, Dict, List

from sonar.model.trace import ExecutionTrace


@dataclass
class Violation:
    """V = (p, pi, delta, trace, cls) as per Algorithm 1."""
    probe_id: str
    predicate: str          # "pi_cross" | "pi_layer" | "pi_inv"
    expected: Any
    observed: Any
    delta: Dict[str, Any]
    traces: List[ExecutionTrace] = field(default_factory=list)
    classification: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "probe_id": self.probe_id,
            "predicate": self.predicate,
            "expected": self.expected,
            "observed": self.observed,
            "delta": self.delta,
            "traces": [t.to_dict() for t in self.traces],
            "classification": self.classification,
        }
