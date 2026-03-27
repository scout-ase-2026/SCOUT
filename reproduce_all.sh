#!/usr/bin/env bash
# =============================================================================
# reproduce_all.sh — Reproduce all experiments from SONAR-ASE2026 paper
# =============================================================================
# Usage:
#   ./reproduce_all.sh [--scope-a] [--scope-b] [--random] [--scalability] [--all]
#   ./reproduce_all.sh --all          # Run everything
#   ./reproduce_all.sh --scope-a      # Only Scope A (Gravitino S1+S2+S3)
#
# Prerequisites:
#   - Kubernetes cluster with Gravitino, Unity Catalog, Polaris deployed
#   - kubectl port-forward or in-cluster access to all services
#   - Python 3.10+ with sonar dependencies installed
#
# Environment variables (override with env vars or .env file):
#   GRAVITINO_BASE_URL   — Gravitino REST API (default: http://gravitino:8090/api/metalakes/metalake_demo)
#   UC_BASE_URL          — Unity Catalog OSS REST API
#   POLARIS_BASE_URL     — Polaris REST API
#   SONAR_OUTPUT_DIR     — Base output directory (default: results/)
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Output base
OUTPUT_BASE="${SONAR_OUTPUT_DIR:-results}"
TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
RUN_DIR="${OUTPUT_BASE}/run_${TIMESTAMP}"

# Catalog sets matching paper
CATALOGS_5="catalog_hive,catalog_iceberg,catalog_doris,catalog_paimon,catalog_mysql"
CATALOGS_3="catalog_hive,catalog_iceberg,catalog_mysql"

# Parse arguments
RUN_SCOPE_A=false
RUN_SCOPE_B=false
RUN_RANDOM=false
RUN_SCALABILITY=false

if [[ $# -eq 0 ]] || [[ "$1" == "--all" ]]; then
    RUN_SCOPE_A=true
    RUN_SCOPE_B=true
    RUN_RANDOM=true
    RUN_SCALABILITY=true
fi

for arg in "$@"; do
    case "$arg" in
        --scope-a)      RUN_SCOPE_A=true ;;
        --scope-b)      RUN_SCOPE_B=true ;;
        --random)       RUN_RANDOM=true ;;
        --scalability)  RUN_SCALABILITY=true ;;
        --all)          RUN_SCOPE_A=true; RUN_SCOPE_B=true; RUN_RANDOM=true; RUN_SCALABILITY=true ;;
        *)              echo "Unknown argument: $arg"; exit 1 ;;
    esac
done

mkdir -p "$RUN_DIR"
echo "=== SONAR Reproduction Run: $TIMESTAMP ==="
echo "Output directory: $RUN_DIR"
echo ""

# Helper: run sonar with logging
run_sonar() {
    local label="$1"
    shift
    local out_dir="${RUN_DIR}/${label}"
    echo "[$(date +%H:%M:%S)] Running: $label"
    echo "  Command: python -m sonar.main $* --output-dir $out_dir --timing"
    python -m sonar.main "$@" --output-dir "$out_dir" --timing 2>&1 | tee "${out_dir}.log"
    echo "[$(date +%H:%M:%S)] Done: $label"
    echo ""
}

# ═══════════════════════════════════════════════════════════
# Scope A: Gravitino intra-federation (Table 1 in paper)
# ═══════════════════════════════════════════════════════════
if $RUN_SCOPE_A; then
    echo "═══ Scope A: Gravitino intra-federation ═══"

    # S1: Semantic Space Exploration (585 probes, 5 catalogs, 11 types)
    # Paper: 139 violations
    run_sonar "scope_a/s1_ext11" \
        --platform gravitino \
        --strategy semantic_space \
        --catalogs "$CATALOGS_5" \
        --type-set ext_11

    # S2: Invariant Stress (24 probes, 3 catalogs)
    # Paper: 1 violation (Iceberg commutativity)
    run_sonar "scope_a/s2_invariant" \
        --platform gravitino \
        --strategy invariant \
        --catalogs "$CATALOGS_3"

    # S3: Path Differential (13 probes, 3 catalogs)
    # Paper: 4 violations (1 pi_cross + 3 pi_layer)
    run_sonar "scope_a/s3_path_diff" \
        --platform gravitino \
        --strategy path_diff \
        --catalogs "$CATALOGS_3"

    echo "═══ Scope A complete ═══"
    echo ""
fi

# ═══════════════════════════════════════════════════════════
# Scope B: Ecosystem heterogeneity (Section 5.1.3)
# ═══════════════════════════════════════════════════════════
if $RUN_SCOPE_B; then
    echo "═══ Scope B: Ecosystem heterogeneity ═══"

    # Unity Catalog OSS (117 probes per single catalog)
    # Paper: 0% acceptance for schema-altering ops
    run_sonar "scope_b/unity_catalog" \
        --platform unity_catalog \
        --strategy semantic_space \
        --catalogs unity \
        --type-set ext_11 \
        --skip-backend

    # Polaris (117 probes per single catalog)
    # Paper: 97.4% acceptance
    run_sonar "scope_b/polaris" \
        --platform polaris \
        --strategy semantic_space \
        --catalogs polaris_test \
        --type-set ext_11 \
        --skip-backend

    echo "═══ Scope B complete ═══"
    echo ""
fi

# ═══════════════════════════════════════════════════════════
# Random comparison (Table 5 in paper)
# 348 probes × 5 seeds on Gravitino
# ═══════════════════════════════════════════════════════════
if $RUN_RANDOM; then
    echo "═══ Random baseline comparison ═══"

    for seed in 42 123 456 789 1024; do
        run_sonar "random/seed_${seed}" \
            --platform gravitino \
            --strategy random \
            --catalogs "$CATALOGS_5" \
            --type-set ext_11 \
            --n-probes 348 \
            --seed "$seed"
    done

    echo "═══ Random comparison complete ═══"
    echo ""
fi

# ═══════════════════════════════════════════════════════════
# Scalability sweep (Section 5.3.4)
# ═══════════════════════════════════════════════════════════
if $RUN_SCALABILITY; then
    echo "═══ Scalability sweep ═══"

    # Type space sweep: core_3, core_6, ext_8, ext_11
    for ts in core_3 core_6 ext_8 ext_11; do
        run_sonar "scalability/type_${ts}" \
            --platform gravitino \
            --strategy semantic_space \
            --catalogs "$CATALOGS_5" \
            --type-set "$ts" \
            --timing
    done

    # Catalog count sweep: 2, 3, 5 catalogs
    run_sonar "scalability/cat_2_hi" \
        --platform gravitino \
        --strategy semantic_space \
        --catalogs "catalog_hive,catalog_iceberg" \
        --type-set ext_11 \
        --timing

    run_sonar "scalability/cat_3_him" \
        --platform gravitino \
        --strategy semantic_space \
        --catalogs "catalog_hive,catalog_iceberg,catalog_mysql" \
        --type-set ext_11 \
        --timing

    run_sonar "scalability/cat_5_all" \
        --platform gravitino \
        --strategy semantic_space \
        --catalogs "$CATALOGS_5" \
        --type-set ext_11 \
        --timing

    echo "═══ Scalability sweep complete ═══"
    echo ""
fi

# ═══════════════════════════════════════════════════════════
# Summary
# ═══════════════════════════════════════════════════════════
echo "═══════════════════════════════════════════════════"
echo "All requested experiments complete."
echo "Results in: $RUN_DIR"
echo ""
echo "Next: run verification"
echo "  python verify_results.py $RUN_DIR"
echo "═══════════════════════════════════════════════════"
