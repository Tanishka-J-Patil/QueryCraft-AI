# SQL Execution Result Equivalence Rules

> Status: Finalized — 2026-11-18

This document defines the exact rules used by QueryCraft AI to determine whether a generated SQL query's execution result matches the benchmark gold query's execution result.

---

## 1. General Principles

1. **Execution-based evaluation**: Correctness is judged by comparing the output rows and columns produced by executing the generated SQL against the real SQLite database with those produced by executing the gold SQL.
2. **Gold query isolation**: Gold SQL queries are executed **strictly inside the offline evaluation runner** and are never exposed to any model, prompt, or runtime API route.
3. **Execution Success vs Execution Accuracy**:
   - **Execution Success Rate**: The percentage of queries that execute without runtime syntax or schema errors.
   - **Execution Accuracy**: The percentage of queries whose execution results are functionally and semantically equivalent to the gold result.

---

## 2. Equivalence Criteria

### 2.1 Order Sensitivity
- If the **gold query explicitly contains an `ORDER BY` clause** (case-insensitive outside string literals), the generated result must match the exact row ordering of the gold result.
- If the gold query does **NOT** contain an `ORDER BY` clause, row ordering is considered arbitrary. Results are compared as **multisets** (bags): duplicates matter, but row permutation is ignored.

### 2.2 Duplicity (Multisets)
- Duplicate rows **always matter**. A query returning `[A, A, B]` is **not** equivalent to a query returning `[A, B]`.

### 2.3 Column Alignments and Values
- Columns are compared positionally or via best-fit alignment when projection order is symmetric.
- Values are normalized for comparison:
  - Strings: trimmed of surrounding whitespace.
  - Case: case-insensitive for text representations where database collations differ.
  - Numbers: floating-point values are compared with a relative tolerance of `1e-5` (`math.isclose(a, b, rel_tol=1e-5)`).
  - Integers and Floats: integer values formatted as float (e.g. `1` vs `1.0`) are treated as equal.

### 2.4 NULL Representation
- SQLite `NULL` values are compared strictly: `NULL` matches only `NULL` (or Python `None`).

### 2.5 Empty Result Sets
- If both the gold query and the generated query return zero rows (empty result set), they are considered equivalent if and only if both executed successfully without error.

---

## 3. Gold-vs-Gold Baseline

Prior to evaluating any model predictions, the evaluator executes the gold queries against themselves. The **Gold-vs-Gold verification score must be exactly 100%** on the benchmark manifest.
