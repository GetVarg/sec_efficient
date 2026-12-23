"""Leitura do registro em CSV e cálculo de indicadores por grupo."""

import csv
import json
from collections import defaultdict
from coord_seg_sla.core.types import Action, Observation, StepRecord
from coord_seg_sla.core.sla import load_classes, excess
from coord_seg_sla.core.percentiles import sla_value
from .metrics import cost, containment, detection, violations


def records(path):
    with path.open(encoding="utf8", newline="") as stream:
        for row in csv.DictReader(stream):
            for key in ("action", "observation", "ground_truth", "resources"):
                row[key] = json.loads(row[key])
            row["action"] = Action(**row["action"])
            row["observation"] = Observation(**row["observation"])
            for key in ("seed", "step", "instance"):
                row[key] = int(row[key])
            row["reward"] = float(row["reward"]) if row.get("reward") else None
            if row.get("valid_actions"):
                row["valid_actions"] = [tuple(entry) for entry in json.loads(row["valid_actions"])]
            for key in ("duration_s", "processing_s"):
                row[key] = float(row[key])
            yield StepRecord(**row)


def report(folder, recovery_s, percentile=None):
    meta = json.loads((folder / "manifest.json").read_text())
    rows = list(records(folder / "steps.csv"))
    groups = {}
    operational = meta["scenario"].get("sla_percentile")
    if percentile is None:
        percentile = operational
    if percentile is not None and operational != 95:
        raise ValueError("Relatório por percentis exige limiares calibrados no P95")

    def value(r, i, group, metric, column):
        if percentile is None:
            return r.observation.kpi[i][column]
        return sla_value(r.observation.sla_percentiles[group], metric, percentile)
    durations = [r.duration_s for r in rows]
    by_class = defaultdict(list)
    for i, (group, thr) in enumerate(sorted(meta["scenario"]["classes"].items())):
        cls = thr["sla_class"]   # thr é o limiar calibrado do serviço (dict)
        values = [
            max(
                excess(value(r, i, group, "latency_s", 2), thr["tolerable_latency_s"]),
                excess(value(r, i, group, "jitter_s", 6), thr["tolerable_jitter_s"]),
                excess(r.observation.kpi[i][27], thr["tolerable_loss"]),
            )
            for r in rows
        ]
        # A regra do Snort atribui alertas à origem. A vítima pode estar em outro grupo.
        labels = [int(group in r.ground_truth.get("source_groups", [])) for r in rows]
        flags = [r.observation.attack_detected[i] for r in rows]
        by_class[cls].append(values)
        groups[group] = dict(
            sla_class=cls,
            excess=values,
            violation=violations(values, durations, recovery_s),
            detection=detection(flags, labels, durations),
        )
    return dict(
        groups=groups,
        classes={
            cls: violations([max(v) for v in zip(*series)], durations, recovery_s)
            for cls, series in by_class.items()
        },
        cost=cost(rows),
        delivered_attacker_packets=containment(rows),
    )


if __name__ == "__main__":
    import argparse
    from pathlib import Path

    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    p.add_argument("--recovery-s", type=float, required=True)
    p.add_argument("--percentile", type=int, choices=(95, 99))
    args = p.parse_args()
    print(json.dumps(report(args.folder, args.recovery_s, args.percentile), indent=2))
