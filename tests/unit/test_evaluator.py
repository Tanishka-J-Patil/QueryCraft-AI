"""
Unit tests for evaluator.py — Phase 9.
Tests:
- Ordered comparison with ORDER BY
- Unordered multiset comparison (permutation allowed, duplicates matter)
- Numeric tolerance (rel_tol=1e-5)
- Consistent NULL handling
- Empty result sets
- Gold vs Gold 100% check on manifest_75.json
"""
from __future__ import annotations

from pathlib import Path
import pytest

from app.evaluation.dataset import load_manifest
from app.evaluation.evaluator import compare_results
from app.evaluation.runner import run_gold_vs_gold_check


def test_ordered_comparison_with_order_by():
    sql = "SELECT name, age FROM users ORDER BY age"
    res1 = [["Alice", 25], ["Bob", 30]]
    res2 = [["Alice", 25], ["Bob", 30]]
    res_permuted = [["Bob", 30], ["Alice", 25]]

    assert compare_results(res1, res2, gold_sql=sql) is True
    # Permutation fails when ORDER BY is present
    assert compare_results(res1, res_permuted, gold_sql=sql) is False


def test_unordered_multiset_allows_permutation_without_order_by():
    sql = "SELECT name, age FROM users"
    res1 = [["Alice", 25], ["Bob", 30]]
    res_permuted = [["Bob", 30], ["Alice", 25]]

    assert compare_results(res1, res_permuted, gold_sql=sql) is True


def test_multiset_duplicates_matter():
    sql = "SELECT age FROM users"
    res_with_dup = [[25], [25], [30]]
    res_single = [[25], [30]]

    assert compare_results(res_with_dup, res_single, gold_sql=sql) is False


def test_numeric_tolerance_and_types():
    sql = "SELECT score FROM metrics"
    # Integer vs float representation
    res1 = [[10], [20.000001]]
    res2 = [[10.0], [20.0]]
    assert compare_results(res1, res2, gold_sql=sql) is True

    # Beyond tolerance fails
    res_diff = [[10.0], [21.0]]
    assert compare_results(res1, res_diff, gold_sql=sql) is False


def test_null_handling():
    sql = "SELECT optional_val FROM data"
    res_null = [[None], ["foo"]]
    res_match = [[None], ["foo"]]
    res_empty_str = [[""], ["foo"]]

    assert compare_results(res_null, res_match, gold_sql=sql) is True
    # NULL is not equal to empty string
    assert compare_results(res_null, res_empty_str, gold_sql=sql) is False


def test_empty_results():
    sql = "SELECT * FROM empty_table"
    assert compare_results([], [], gold_sql=sql) is True
    assert compare_results([["x"]], [], gold_sql=sql) is False


def test_gold_vs_gold_on_manifest_scores_100_percent():
    manifest_path = Path("benchmark/manifest_75.json")
    spider_dir = Path("data/spider")
    assert manifest_path.exists(), "Manifest file missing"

    manifest = load_manifest(manifest_path)
    assert len(manifest.questions) == 75

    result = run_gold_vs_gold_check(manifest, spider_dir)
    assert result["failed"] == 0, f"Failures: {result['failures']}"
    assert result["passed"] == 75
    assert result["accuracy"] == 100.0
