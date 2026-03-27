import logging
from typing import List, Optional

from sonar.model.trace import Probe
from sonar.probe.strategy1_space import generate_type_widening_probes, generate_operation_probes
from sonar.probe.strategy2_invariant import generate_invariant_probes
from sonar.probe.strategy3_path import generate_path_probes
from sonar.probe.strategy_random import generate_random_probes

logger = logging.getLogger(__name__)


class ProbeGenerator:
    """Main probe generator — dispatches to strategy implementations."""

    def __init__(
        self,
        strategy: str,
        catalogs: List[str],
        type_set: str = "core",
        n_probes: int = 0,
        seed: int = 42,
    ) -> None:
        self.strategy = strategy
        self.catalogs = catalogs
        self.type_set = type_set
        self.n_probes = n_probes
        self.seed = seed

    def generate_all(self) -> List[Probe]:
        if self.strategy == "semantic_space":
            return self._generate_strategy1()
        elif self.strategy == "invariant":
            return self._generate_strategy2()
        elif self.strategy == "path_diff":
            return self._generate_strategy3()
        elif self.strategy == "random":
            return self._generate_random()
        elif self.strategy == "all":
            return (
                self._generate_strategy1()
                + self._generate_strategy2()
                + self._generate_strategy3()
            )
        else:
            logger.error("Unknown strategy: %s", self.strategy)
            return []

    def _generate_strategy1(self) -> List[Probe]:
        probes = generate_type_widening_probes(self.catalogs, type_set=self.type_set)
        probes.extend(generate_operation_probes(self.catalogs))
        logger.info("Strategy 1 generated %d probes (type_set=%s)", len(probes), self.type_set)
        return probes

    def _generate_strategy2(self) -> List[Probe]:
        probes = generate_invariant_probes(self.catalogs)
        logger.info("Strategy 2 generated %d probes", len(probes))
        return probes

    def _generate_strategy3(self) -> List[Probe]:
        probes = generate_path_probes(self.catalogs)
        logger.info("Strategy 3 generated %d probes", len(probes))
        return probes

    def _generate_random(self) -> List[Probe]:
        probes = generate_random_probes(
            self.catalogs,
            n_probes=self.n_probes,
            seed=self.seed,
            type_set=self.type_set,
        )
        logger.info("Random strategy generated %d probes (seed=%d)", len(probes), self.seed)
        return probes
