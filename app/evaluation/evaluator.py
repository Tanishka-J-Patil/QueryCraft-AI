"""
app/evaluation/evaluator.py

Evaluates generated SQL results against gold SQL results.
Implements the rules defined in docs/EQUIVALENCE.md:
- Ordered comparison if gold query contains ORDER BY
- Unordered multiset comparison otherwise (duplicates matter)
- Numeric tolerance (rel_tol=1e-5)
- Consistent NULL handling
"""
from __future__ import annotations

import collections
import math
import re
from typing import Any


def _has_order_by(sql: str) -> bool:
    """Check if SQL contains an ORDER BY clause outside comments and string literals.

    The detection ignores ORDER BY inside single‑line comments (``-- ...``), block comments (``/* ... */``),
    and within quoted string literals.
    """
    # Remove single‑line comments
    cleaned = re.sub(r"--[^\n]*", "", sql)
    # Remove block comments
    cleaned = re.sub(r"/\*.*?\*/", "", cleaned, flags=re.DOTALL)
    # Remove single‑quoted literals (handling escaped quotes)
    cleaned = re.sub(r"'(?:[^'\\]|\\.)*'", "", cleaned)
    # Remove double‑quoted literals
    cleaned = re.sub(r'"(?:[^"\\]|\\.)*"', "", cleaned)
    return bool(re.search(r"\bORDER\s+BY\b", cleaned, re.IGNORECASE))


def _values_equal(val1: Any, val2: Any, rel_tol: float = 1e-5) -> bool:
    """Compare two scalar SQLite values with numeric tolerance."""
    if val1 is None and val2 is None:
        return True
    if val1 is None or val2 is None:
        return False

    # Numeric comparison
    if isinstance(val1, (int, float)) and isinstance(val2, (int, float)):
        return math.isclose(float(val1), float(val2), rel_tol=rel_tol, abs_tol=1e-6)

    # String comparison (trimmed, case-insensitive)
    if isinstance(val1, str) and isinstance(val2, str):
        return val1.strip().lower() == val2.strip().lower()

    return str(val1).strip().lower() == str(val2).strip().lower()


def _rows_equal(row1: list[Any], row2: list[Any]) -> bool:
    """Compare two rows item-by-item."""
    if len(row1) != len(row2):
        return False
    return all(_values_equal(v1, v2) for v1, v2 in zip(row1, row2))


def _row_to_hashable(row: list[Any]) -> tuple:
    """Convert row to a hashable tuple for multiset counting."""
    parts = []
    for v in row:
        if v is None:
            parts.append(("null", None))
        elif isinstance(v, (int, float)):
            # Round for bucket hashing
            parts.append(("num", round(float(v), 5)))
        else:
            parts.append(("str", str(v).strip().lower()))
    return tuple(parts)


def compare_results(
    gen_rows: list[list[Any]],
    gold_rows: list[list[Any]],
    *,
    gold_sql: str,
) -> bool:
    """
    Compare generated rows against gold rows using the rules from docs/EQUIVALENCE.md.
    """
    if len(gen_rows) != len(gold_rows):
        return False

    # Both empty -> match
    if not gen_rows and not gold_rows:
        return True

    # Order-sensitive comparison
    if _has_order_by(gold_sql):
        for r_gen, r_gold in zip(gen_rows, gold_rows):
            if not _rows_equal(r_gen, r_gold):
                return False
        return True

    # Multiset (unordered bag) comparison
    gen_counter = collections.Counter(_row_to_hashable(r) for r in gen_rows)
    gold_counter = collections.Counter(_row_to_hashable(r) for r in gold_rows)

    return gen_counter == gold_counter
