from statistics import mean, pstdev
from functools import lru_cache
import yaml
from coord_seg_sla import ROOT
from .types import EntityType, Observation


@lru_cache()
def default_ranges():
    return yaml.safe_load((ROOT / "configs/kpi_ranges.yaml").read_text())


def normalize(value, bounds):
    low, high = bounds
    if high <= low:
        raise ValueError("Faixa de normalização inválida")
    return max(0.0, min(1.0, (value - low) / (high - low)))


def observe(groups, samples, flags, classes, assignments, bandwidth, paths):
    """Grupos e enlaces seguem a ordem das chaves ordenadas dos switches."""
    rows, limits, alerts = [], [], []
    names = sorted(groups)
    for name in names:
        hosts = groups[name]
        cls = assignments[name]
        threshold = classes[cls]
        row = []
        scaled = []
        for metric in ("latency_s", "jitter_s", "throughput_bps"):
            values = [samples[h][metric] for h in hosts]
            row.extend((min(values), max(values), mean(values), pstdev(values)))
            normalized = [normalize(v, default_ranges()[metric]) for v in values]
            scaled.extend(
                (min(normalized), max(normalized), mean(normalized), pstdev(normalized))
            )
        utilization = sum(samples[h]["throughput_bps"] for h in hosts) / (
            bandwidth[paths[name]] * 1e6
        )
        fraction = mean(flags[h] for h in hosts)
        loss = mean(samples[h].get("loss", 0.0) for h in hosts)
        rows.append(row + [utilization, float(fraction > 0), fraction] + scaled + [loss])
        limits.append(
            [
                sorted(classes).index(cls),
                threshold["tolerable_latency_s"] - row[2],
                threshold["tolerable_jitter_s"] - row[6],
                threshold["tolerable_loss"] - loss,
            ]
        )
        alerts.append(int(fraction > 0))
    for link in names:
        rows.append([bandwidth[link] / 10] + [0.0] * 27)
        limits.append([0, 0, 0, 0])
        alerts.append(
            int(any(alerts[i] for i, name in enumerate(names) if paths[name] == link))
        )
    count = len(names)
    return Observation(
        rows,
        limits,
        alerts,
        [EntityType.HOST_GROUP] * count + [EntityType.LINK] * count,
        [1] * (2 * count),
        [],
    )
