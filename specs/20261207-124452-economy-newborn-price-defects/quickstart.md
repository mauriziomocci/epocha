# Quickstart: verifying the economy defects fix

This page says how to prove the feature works: which tests, which measurements, and the Docker commands that run them on this branch's code. Every PostgreSQL test runs in Docker, compose project `epocha-gate`; never the `epocha` project, never an LLM-backed simulation.

## 1. Run the tests on the worktree's code, not the main checkout's

`$SCRATCH` is a private scratch directory outside the repository (never committed) that holds the two compose override files below.

The base compose file mounts `.:/app` (`docker-compose.local.yml:8`), and compose resolves `.` against the directory of the first `-f` file. The pattern below is run from the main checkout `/Users/mauriziomocci/Documents/workspace/Opensource/epocha`, so without a further override it mounts the MAIN checkout at `/app` and tests whatever branch is checked out there. The scratch override `$SCRATCH/gate-override.yml` only pins the images (`epocha-web:latest`, `epocha-db:latest`, `pull_policy: never`) and resets the ports; it mounts nothing. The worktree cannot be the project directory either, because `.envs/.local/` is git-ignored and exists only in the main checkout.

So a second scratch override, written by the session that runs the tests (not a project file), replaces the web volume with the worktree. `!override` needs Compose 2.24.4 or later; the machine has v5.5.1.

```yaml
# $SCRATCH/worktree-mount.yml
services:
  web:
    volumes: !override
      - /Users/mauriziomocci/Documents/workspace/Opensource/epocha/.claude/worktrees/economy-defects:/app
```

The command pattern, from `/Users/mauriziomocci/Documents/workspace/Opensource/epocha`:

```bash
GATE="docker compose -p epocha-gate -f docker-compose.local.yml \
  -f $SCRATCH/gate-override.yml \
  -f $SCRATCH/worktree-mount.yml"

$GATE up -d db redis          # only if not already up; `run --no-deps` does not start them
$GATE run --rm --no-deps web <cmd>
$GATE stop db redis           # at the end, only what this session started, by name
```

Check once that the mount is the worktree before trusting any result. Git does not work inside the container on a worktree mount (the worktree's `.git` is a file pointing into the main repository's `.git/worktrees/`, which is not mounted), so check a file only this worktree has: `$GATE run --rm --no-deps web ls /app/specs/20261207-124452-economy-newborn-price-defects/plan.md` must list the file (it exists in no other checkout until this branch is committed and merged).

## 2. Tests by requirement

| What | Command (`<cmd>` above) | Expected |
|---|---|---|
| Age predicate, edges, NULL `birth_tick`, no demography (SC-007, FR-001, FR-002) | `pytest epocha/apps/demography/tests/test_child_agent_ids.py -v` | green; once during phase 5, the mutation `birth_tick__lte` -> `birth_tick__lt` in `at_least_adolescent_filter` makes the monthly part red, then is reverted |
| `years_per_tick` unchanged after the extraction | `pytest epocha/apps/demography -k "years_per_tick or tick" -v` | green, same messages and types |
| Production skip, fallback (FR-003, FR-005, US1, US2, SC-006-R) | `pytest epocha/apps/economy/tests/test_engine.py epocha/apps/economy/tests/test_production.py -v` | green |
| Clearing branches and closed forms (SC-002, SC-003, SC-004, SC-015) | `pytest epocha/apps/economy/tests/test_market.py -v` | green; `test_market.py:206` and `:265` unchanged |
| Settlement bound and MKT-7 guard (SC-005, US3-4) | `pytest epocha/apps/economy/tests/test_engine.py -k "Settlement or essential" -v` | green; the rewritten MKT-7 test was seen red once with the guard removed |
| Diagnosis scenario via `run_economy`, warning gone, determinism (SC-001, SC-008, SC-010) | `pytest epocha/apps/economy/tests/test_newborn_price_scenarios.py -k "diagnosis or determinism" -v` | green; red on the merged, unmodified tree in task P1 (recorded) |
| Sequential path and no-demography path (SC-001b, US1-3, FR-004) | `pytest epocha/apps/simulation/tests/test_engine_demography_wiring.py -v` | green |
| Unmapped-roles world, scarcity world (SC-013, SC-014) | `pytest epocha/apps/economy/tests/test_newborn_price_scenarios.py -k "unmapped or scarcity" -v -s` | green; these are acceptance measurements: a breach stops the gate and the series goes to the Trinity, the threshold never moves |
| Query cost and D(p) evaluations (SC-009) | `pytest epocha/apps/economy/tests/test_economy_query_cost.py -v` | (i) query count of `process_economy_tick_new` <= baseline; (ii) `run_economy` excess <= 2 and equal at 50 and 200 agents; <= 100 evaluations of D per good and zone |
| Import direction (SC-011) | `pytest epocha/apps/economy/tests/test_import_direction.py -v` | green; seen red once with a fake `from epocha.apps.demography import ...` injected into a non-test economy module, then reverted |
| Build map bilingual guard | `pytest epocha/apps/dashboard/tests/test_build_map_bilingual.py -v` | green after every map edit, with `python scripts/build_map_i18n.py fingerprint` run first (the script needs `bs4`, absent from the host's system Python: run it in the container, where `bs4`, `scipy==1.14.1` and `ruff 0.15.11` are installed, verified in `epocha-web:latest`; the main checkout's `.venv` has ruff 0.15.8, not the pinned version, so ruff runs in the container too) |

## 3. Measurements written into `plan.md`

- **Baselines (task P1, merged but unmodified tree)**: with `django.test.utils.CaptureQueriesContext`, the query count of one `process_economy_tick_new` call on the SC-001 fixture (204 agents with `AgentInventory`, `EPOCHA_BULK_UPDATE_BATCH_SIZE` = 200, `config/settings/base.py:250`), and of one `run_economy` call on two adult-only fixtures of 50 and 200 agents that produce only the essential good. The numbers go into "Baseline measurements" of `plan.md` and as constants in `test_economy_query_cost.py`.
- **Wall time at 2,000 agents** of the economy step, before (P1) and after (phase 6), with `time.perf_counter` around one `process_economy_tick_new` call in a throwaway measurement inside the container; reported in `plan.md`, never asserted in a test (spec SC-009).

## 4. Phase-6 checks

```bash
$GATE run --rm --no-deps web pytest --cov=epocha -v
$GATE run --rm --no-deps web ruff check .
$GATE run --rm --no-deps web ruff format --check .
$GATE run --rm --no-deps web python manage.py makemigrations --check --dry-run
# taste gate, changed files only, against develop (git runs on the host, ruff in the container):
CHANGED=$(git -C /Users/mauriziomocci/Documents/workspace/Opensource/epocha/.claude/worktrees/economy-defects \
  diff --name-only --diff-filter=AM develop... -- '*.py')
$GATE run --rm --no-deps web ruff check --select C901,PLR0912,PLR0915,PLR1702 $CHANGED
```

Expected: zero failures and zero xfail; ruff clean with the pinned 0.15.11 (`requirements/local.txt:11`); "No changes detected"; every complexity hit fixed or justified with `file:line` (two pre-existing hits are listed in `plan.md`, Complexity Tracking). Then the adversarial code audit (`critical-analyzer`) until CONVERGED, the Matteo-mode review of the whole branch diff and the 8/10 quality gate.

## 5. What is NOT verified here

The real-run evidence is SC-012: after the merge, re-measuring configuration B of SC-006 on the marital-fertility branch realigned to `develop`. Until that run exists the confidence level of this work item is "Unit tests only", and the report says so.
