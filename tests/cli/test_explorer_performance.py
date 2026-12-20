"""Automated export performance & bounding tests for TRACE Memory Explorer (Phase 8)."""

from __future__ import annotations

from scripts.benchmark_explorer import run_case


def test_export_performance_100_and_1000_nodes():
    small = run_case(100)
    assert small["actualNodes"] >= 50
    assert small["exportMs"] < 15_000
    assert small["maxFileKB"] < 8 * 1024

    medium = run_case(1000)
    assert medium["actualNodes"] >= 500
    assert medium["exportMs"] < 30_000
    assert medium["maxFileKB"] < 8 * 1024
