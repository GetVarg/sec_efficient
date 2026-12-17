import pytest
from coord_seg_sla.core.percentiles import summarize, group_percentiles, sla_value


def test_nearest_rank():
    result = summarize([0.001] * 99 + [1.0])
    assert result["p50"] == result["p95"] == result["p99"] == 0.001
    assert result["n"] == 100
    assert summarize([0.001] * 98 + [1.0] * 2)["p99"] == 1.0


def test_jitter_within_host_only():
    samples = {"a": {"probe": {"transactions": [[0, 0.001], [1, 0.002]]}},
               "b": {"probe": {"transactions": [[0, 0.1], [1, 0.1]]}}}
    result = group_percentiles(["a", "b"], samples)
    assert result["latency_s"]["n"] == 4
    assert result["jitter_s"]["n"] == 2
    assert result["jitter_s"]["p99"] == pytest.approx(0.001)


def test_empty():
    result = group_percentiles(["a"], {"a": {"probe": {"transactions": []}}})
    assert result["latency_s"]["p95"] is None
    assert result["jitter_s"]["p99"] is None
    assert sla_value(result, "latency_s") == 2.0
    assert sla_value(result, "jitter_s") == 0.0
