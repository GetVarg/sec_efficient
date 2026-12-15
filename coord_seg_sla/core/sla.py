import math
import yaml
from coord_seg_sla import ROOT


def load_classes():
    with (ROOT / "configs/sla_classes.yaml").open(encoding="utf8") as stream:
        return yaml.safe_load(stream)


def excess(metric_value, threshold):
    """Excesso relativo; para limite zero, usa a resolução dos limiares (10 ns)."""
    if (
        not math.isfinite(threshold)
        or threshold < 0
        or not math.isfinite(metric_value)
    ):
        raise ValueError("Métrica finita e limite não negativo obrigatórios")
    return max(0, (metric_value - threshold) / (threshold or 1e-8))
