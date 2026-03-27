"""SONAR CLI entry point."""
import logging
import sys
import time

import click

from sonar.config import (
    GravitinoConfig,
    MySQLConfig,
    PolarisConfig,
    PostgreSQLConfig,
    SonarConfig,
    UnityCatalogConfig,
)
from sonar.engine.runner import SonarRunner
from sonar.federation.base import FederationAdapter
from sonar.federation.gravitino import GravitinoAdapter
from sonar.federation.polaris import PolarisAdapter
from sonar.federation.unity_catalog import UnityCatalogAdapter
from sonar.output.reporter import write_results

logger = logging.getLogger("sonar")


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _create_adapter(platform: str, config: SonarConfig) -> FederationAdapter:
    if platform == "gravitino":
        return GravitinoAdapter(config.gravitino)
    elif platform == "unity_catalog":
        return UnityCatalogAdapter(config.unity_catalog)
    elif platform == "polaris":
        return PolarisAdapter(config.polaris)
    else:
        raise click.BadParameter(f"Unknown platform: {platform}")


def _create_backend_inspectors(platform: str, catalogs: list, config: SonarConfig) -> dict:
    """Create backend inspectors for cross-layer checking (pi_layer)."""
    inspectors = {}
    if platform != "gravitino":
        return inspectors

    for catalog in catalogs:
        try:
            if "hive" in catalog:
                from sonar.backend.hive import HiveInspector
                inspectors[catalog] = HiveInspector(config.mysql)
            elif "iceberg" in catalog:
                from sonar.backend.iceberg import IcebergInspector
                inspectors[catalog] = IcebergInspector(config.mysql)
            elif "mysql" in catalog:
                from sonar.backend.mysql import MySQLInspector
                inspectors[catalog] = MySQLInspector(config.mysql)
            elif "postgres" in catalog:
                from sonar.backend.postgres import PostgresInspector
                inspectors[catalog] = PostgresInspector(config.postgresql)
        except Exception as e:
            logger.warning("Could not create backend inspector for %s: %s",
                           catalog, e)

    return inspectors


@click.command()
@click.option("--platform", "-p", type=click.Choice(["gravitino", "unity_catalog", "polaris"]),
              default="gravitino", help="Federation platform to test")
@click.option("--strategy", "-s",
              type=click.Choice(["semantic_space", "invariant", "path_diff", "random", "all"]),
              default="semantic_space", help="Probe strategy")
@click.option("--catalogs", "-c", default="catalog_hive,catalog_iceberg,catalog_mysql",
              help="Comma-separated catalog names")
@click.option("--output-dir", "-o", default="results/", help="Output directory")
@click.option("--verbose", "-v", is_flag=True, help="Enable debug logging")
@click.option("--skip-backend", is_flag=True, help="Skip backend inspection (pi_layer)")
@click.option("--type-set", "-t", default="core",
              help="Type set: core, extended, core_3, core_6, ext_8, ext_11")
@click.option("--n-probes", "-n", default=0, type=int,
              help="Number of probes for random strategy (total including catalog replication)")
@click.option("--seed", default=42, type=int, help="Random seed for random strategy")
@click.option("--timing", is_flag=True, help="Report wall-clock execution time")
def main(platform: str, strategy: str, catalogs: str, output_dir: str,
         verbose: bool, skip_backend: bool, type_set: str,
         n_probes: int, seed: int, timing: bool) -> None:
    """SONAR: Semantic Inconsistency Detector for Catalog Federation."""
    _setup_logging(verbose)

    catalog_list = [c.strip() for c in catalogs.split(",") if c.strip()]

    config = SonarConfig()
    config.platform_name = platform
    config.strategy = strategy
    config.catalogs = catalog_list
    config.output_dir = output_dir

    logger.info("SONAR starting: platform=%s strategy=%s catalogs=%s type_set=%s",
                platform, strategy, catalog_list, type_set)

    adapter = _create_adapter(platform, config)

    inspectors = {}
    if not skip_backend:
        inspectors = _create_backend_inspectors(platform, catalog_list, config)

    runner = SonarRunner(config, adapter, inspectors,
                         type_set=type_set, n_probes=n_probes, seed=seed)

    start_time = time.time()
    violations = runner.run()
    elapsed = time.time() - start_time

    all_traces = getattr(runner, "all_traces", None)
    all_probes = getattr(runner, "all_probes", None)
    write_results(violations, output_dir, all_traces=all_traces, all_probes=all_probes)

    if timing:
        logger.info("Wall-clock time: %.2f seconds", elapsed)
        # Write timing data
        import json, os
        timing_path = os.path.join(output_dir, "timing.json")
        timing_data = {
            "strategy": strategy,
            "type_set": type_set,
            "catalogs": catalog_list,
            "n_catalogs": len(catalog_list),
            "total_probes": len(all_probes) if all_probes else 0,
            "violations": len(violations),
            "elapsed_sec": round(elapsed, 2),
        }
        with open(timing_path, "w") as f:
            json.dump(timing_data, f, indent=2)

    logger.info("Done. %d violations found. Results in %s (%.1fs)",
                len(violations), output_dir, elapsed)
    if violations:
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
