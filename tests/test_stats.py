import pytest

pytest.importorskip("numpy")
from coord_seg_sla.learning.stats import bootstrap_interval, improved, paired_difference


def test_interval_contains_mean_and_is_reproducible():
    values = [0.1, 0.3, -0.2, 0.5, 0.0, 0.2, 0.4, -0.1]
    first = bootstrap_interval(values, seed=1)
    assert first == bootstrap_interval(values, seed=1)
    assert first["low"] <= first["mean"] <= first["high"]
    assert first["mean"] == pytest.approx(sum(values) / len(values))
    assert first["n"] == 8


def test_constant_values_have_degenerate_interval():
    result = bootstrap_interval([0.5] * 10)
    assert result["low"] == result["high"] == result["mean"] == 0.5


def test_paired_difference_detects_effect_and_noise():
    base = [0.0, 1.0, 2.0, -1.0, 0.5, 1.5, -0.5, 2.5, 0.2, 1.1]
    better = [b + 0.3 for b in base]  # ganho constante: o pareamento remove a variação entre cenários
    assert improved(better, base)
    assert not improved(base, better)
    shifted = [b + (0.5 if i % 2 else -0.5) for i, b in enumerate(base)]
    assert not paired_difference(shifted, base)["significant"]


def test_invalid_inputs():
    with pytest.raises(ValueError):
        bootstrap_interval([])
    with pytest.raises(ValueError):
        bootstrap_interval([1.0, float("nan")])
    with pytest.raises(ValueError):
        paired_difference([1.0, 2.0], [1.0])
