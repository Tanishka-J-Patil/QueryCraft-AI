
# QueryCraft AI Pipeline Timing Fix

## Summary

The execution trajectory showed **“not measured”** for some steps that had
actually run. The backend represents a step's duration as `duration_ms`, but
several trajectory entries were populated with `None`. The frontend displayed
that null value literally.

The fix measures elapsed time for the affected work with Python's monotonic
clock, preserves durations already returned by model/execution helpers, and
avoids displaying a timing label when a duration is genuinely unavailable.
Focused regression tests cover the reported pipeline steps.

## Root cause

The trajectory UI formats a numeric `duration_ms` as milliseconds. Before this
change, it instead rendered the text **“not measured”** whenever
`duration_ms` was null. Several backend paths explicitly supplied null for
work that was performed, including schema selection, SQL validation, A2
routing, repair errors, and A2's escalation eligibility check.

As a result, the UI was accurately reflecting the response field, but the
backend was not recording elapsed time for all applicable steps.

## Changes made

### A1 schema-plan pipeline

In [pipeline_a1.py](app/services/pipeline_a1.py):

- Schema selection and join-graph discovery are timed around the selector
  invocation.
- Query planning uses the planner's reported duration when available, and
  otherwise uses elapsed wall-clock time around the planning/replanning work.
- SQL generation and SQL validation now have measured error-path timings too;
  validation's duration includes the question-literal validation performed
  after AST validation.
- SQLite execution failures record elapsed time. Successful execution
  continues to use the executor's measured latency.

### A2 routing and escalation decision

In [pipeline_a2.py](app/services/pipeline_a2.py):

- The complexity-routing decision records its elapsed duration.
- The escalation eligibility check is timed and its duration is attached to
  the escalation trajectory step when escalation occurs.

**Timing scope:** the escalation step currently measures the eligibility
decision, not the complete strong-model retry. The retry's constituent A1
steps have their own timings in the trajectory.

### Direct A0 pipeline

In [sql_generator.py](app/services/sql_generator.py):

- SQL validation and failed SQLite execution now record elapsed durations.
- The schema-answerability check records its elapsed check duration when the
  model marks a request unsupported.

### Repair attempts

In [repair.py](app/services/repair.py):

- Each repair attempt is timed from the start of the attempt through its
  provider call, validation, and—when applicable—read-only execution.
- Both successful and failed repair steps receive the elapsed attempt time.
- Provider-call errors also preserve the time spent before the error.

### Trajectory display

In [Trajectories.tsx](frontend/src/pages/Trajectories.tsx):

- A formatted millisecond value is shown when `duration_ms` is present.
- The “not measured” placeholder is no longer shown for a null duration.
  This avoids presenting a misleading failure label for steps where timing is
  unavailable.

### Regression tests

- [test_a1_pipeline.py](tests/unit/test_a1_pipeline.py) checks that the
  successful A1 schema-selection, planning, generation, validation, and
  execution steps have non-null, non-negative durations.
- [test_planner_regression.py](tests/unit/test_planner_regression.py) checks
  non-null, non-negative timings on A2 routing and escalation steps.

## Timing interpretation

- Durations are in milliseconds.
- Elapsed wall-clock measurements use a monotonic timer, so system clock
  adjustments do not affect them.
- Where an existing helper reports a measured model or execution latency, that
  value is retained for successful steps.
- A null duration is no longer displayed as **“not measured”** in the UI.
- A2's escalation-step duration is specifically the eligibility check's
  duration; it is not a combined duration for the full second pipeline run.

## Verification performed

| Check | Result | Evidence |
|---|---|---|
| Focused A1/A2 pipeline tests | **PASS** | `pytest -q tests/unit/test_a1_pipeline.py tests/unit/test_planner_regression.py` — **27 passed in 2.48s** |
| Frontend production build | **PASS** | `npm --prefix .\frontend run build` — TypeScript and Vite build completed successfully |
| Full backend test suite | **FAIL** | `pytest -q` — **1 failed, 211 passed** |
| Browser rendering check | **NOT VERIFIED** | The frontend build was run, but the changed trajectory UI was not opened and visually checked in a browser |
| Live model calls | **NOT RUN** | No model calls were made for this timing fix |
| Benchmark runs | **NOT RUN** | No benchmark was started |

### Full-suite failure details

The one full-suite failure was
`tests/unit/test_export_results.py::test_export_metrics_keeps_versions_separate_and_exports_failures`.
The test attempts to read `summary.json` from its `results_dir`, but the
exporter reports writing `summary.json` and replay `data.json` to the replay
directory. This failure is outside the timing/UI changes and was not modified
as part of this fix.

The frontend build emitted Vite's existing warning that a minified JavaScript
chunk exceeds 500 kB. The build still completed successfully.

## Files changed for the timing fix

- [app/services/pipeline_a1.py](app/services/pipeline_a1.py)
- [app/services/pipeline_a2.py](app/services/pipeline_a2.py)
- [app/services/sql_generator.py](app/services/sql_generator.py)
- [app/services/repair.py](app/services/repair.py)
- [frontend/src/pages/Trajectories.tsx](frontend/src/pages/Trajectories.tsx)
- [tests/unit/test_a1_pipeline.py](tests/unit/test_a1_pipeline.py)
- [tests/unit/test_planner_regression.py](tests/unit/test_planner_regression.py)

This report documents the timing/UI fix and its verification. It does not claim
that the full test suite is green or that the UI was visually verified in a
browser.
