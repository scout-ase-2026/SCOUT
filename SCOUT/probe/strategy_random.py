"""Random baseline probe generator for comparison with systematic SONAR strategies."""
import logging
import random
from typing import List

from sonar.model.operations import OpClass, Operation
from sonar.model.trace import Probe
from sonar.model.types import get_type_pairs, TYPE_SETS
from sonar.probe.strategy1_space import BASE_COLUMNS, _safe_type_name

logger = logging.getLogger(__name__)

# Structural operations pool (same as S1)
STRUCTURAL_OPS = [
    ("addColumn", {"column": "new_col", "type": "string", "nullable": True}),
    ("dropColumn", {"column": "score"}),
    ("renameColumn", {"old_name": "val", "new_name": "value"}),
    ("updateColumnComment", {"column": "name", "comment": "random test comment"}),
    ("updateColumnNullability", {"column": "name", "nullable": False}),
    ("updateColumnPosition", {"column": "score", "position": "first"}),
]


def generate_random_probes(
    catalogs: List[str],
    n_probes: int,
    seed: int = 42,
    type_set: str = "extended",
) -> List[Probe]:
    """Generate n_probes total random probes (including catalog replication).

    n_probes is the total desired probe count. Since each base selection is
    replicated across all catalogs, the number of base selections generated is
    n_probes // len(catalogs). Any remainder is silently dropped.

    ~83% type conversion probes, ~17% structural probes (matching S1 ratio).
    """
    if not catalogs:
        logger.warning("No catalogs provided; returning empty probe list")
        return []

    rng = random.Random(seed)
    types = TYPE_SETS.get(type_set, TYPE_SETS["core"])
    probes: List[Probe] = []

    base_count = n_probes // len(catalogs)
    logger.info(
        "Generating %d base probes × %d catalogs = %d total probes (seed=%d, type_set=%s)",
        base_count,
        len(catalogs),
        base_count * len(catalogs),
        seed,
        type_set,
    )

    for i in range(base_count):
        if rng.random() < 0.83:
            # Type conversion probe
            from_t = rng.choice(types)
            to_t = rng.choice([t for t in types if t != from_t])
            from_safe = _safe_type_name(from_t)
            to_safe = _safe_type_name(to_t)
            table_name = f"sonar_rnd_{from_safe}_to_{to_safe}_{i}"

            for catalog in catalogs:
                probes.append(Probe(
                    id=f"rnd_type_{from_safe}_{to_safe}_{i}_{catalog}",
                    strategy="random",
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
                    setup=[Operation("createTable", OpClass.LIFECYCLE, {
                        "table": table_name,
                        "columns": [{"name": "test_col", "type": from_t, "nullable": True}],
                    })],
                    teardown=[Operation("dropTable", OpClass.LIFECYCLE, {
                        "table": table_name,
                    })],
                ))
        else:
            # Structural operation probe
            op_name, op_params = rng.choice(STRUCTURAL_OPS)

            if op_name == "dropColumn":
                table_suffix = f"_drop_{i}"
            elif op_name == "renameColumn":
                table_suffix = f"_rename_{i}"
            elif op_name == "updateColumnComment":
                table_suffix = f"_comment_{i}"
            elif op_name == "updateColumnNullability":
                table_suffix = f"_nullable_{i}"
            elif op_name == "updateColumnPosition":
                table_suffix = f"_position_{i}"
            else:
                table_suffix = f"_{i}"

            table_name = f"sonar_rnd_ops{table_suffix}"
            params = dict(op_params)
            params["table"] = table_name

            for catalog in catalogs:
                probes.append(Probe(
                    id=f"rnd_op_{op_name}_{i}_{catalog}",
                    strategy="random",
                    operation=Operation(op_name, OpClass.ALTER, params),
                    target_catalog=catalog,
                    setup=[Operation("createTable", OpClass.LIFECYCLE, {
                        "table": table_name,
                        "columns": list(BASE_COLUMNS),
                    })],
                    teardown=[Operation("dropTable", OpClass.LIFECYCLE, {
                        "table": table_name,
                    })],
                ))

    logger.info("Random strategy generated %d probes", len(probes))
    return probes
