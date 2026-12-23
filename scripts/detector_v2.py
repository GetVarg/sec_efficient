"""Mede o detector por par (grupo, janela), usando registros ou alertas históricos."""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path

import numpy as np

from coord_seg_sla.detection.snort import Alert, GRAPH_DETECTOR, alerts_to_host_flags


def historical_groups(path, topology, groups):
    # Service(i) usa este VIP; Fabric enumera os grupos em ordem alfabética.
    ip_to_host = {host["ip"]: name for name, host in topology.items()}
    host_group = {name: host["default_path_switch"] for name, host in topology.items()}
    representative = {group: name for name, group in host_group.items()}
    vips = {f"10.254.0.{i}": representative[g] for i, g in enumerate(groups, 1)}
    with path.open() as stream:
        alerts = (Alert(**json.loads(line)) for line in stream if line.strip())
        flags = alerts_to_host_flags(alerts, ip_to_host, vips)
    return {host_group[name] for name, flag in flags.items() if flag}


def characterize(root):
    csv.field_size_limit(10**9)
    counts = Counter()
    scenarios = set()
    for manifest in sorted(Path(root).glob("**/pronto/manifest.json")):
        meta = json.loads(manifest.read_text())
        scenario = meta["scenario"]
        if scenario.get("schema") != 2:
            continue
        groups = sorted(scenario["classes"])
        used = False
        with (manifest.parent / "steps.csv").open(newline="") as stream:
            for row in csv.DictReader(stream):
                truth = set(json.loads(row["ground_truth"])["victim"])
                if not truth.issubset(groups):
                    raise ValueError(f"Grupo rotulado desconhecido em {manifest}")
                if meta.get("detector") == GRAPH_DETECTOR:
                    obs = json.loads(row["observation"])
                    flags = [f for f, t in zip(obs["attack_detected"], obs["entity_type"])
                             if t == "HOST_GROUP"]
                    if len(flags) != len(groups):
                        raise ValueError(f"Observação incompatível em {manifest}")
                    detected = {g for g, f in zip(groups, flags) if f}
                    counts["gravadas"] += 1
                else:
                    raw = manifest.parent / (row["step"] + ".alerts.jsonl")
                    if not raw.is_file():
                        counts["sem_alertas_brutos_disponiveis"] += 1
                        continue
                    detected = historical_groups(raw, scenario["topology"], groups)
                    counts["reconstruidas"] += 1
                used = True
                counts["TP"] += len(detected & truth)
                counts["FP"] += len(detected - truth)
                counts["FN"] += len(truth - detected)
                counts["TN"] += len(set(groups) - (truth | detected))
                if truth and json.loads(row["resources"])["phase"] == "durante":
                    counts["janelas_durante_com_vitimas"] += 1
                    counts["todas_vitimas_detectadas"] += int(truth <= detected)
        if used:
            counts["runs"] += 1
            scenarios.add(scenario["id"])
    counts["cenarios"] = len(scenarios)
    return counts


def rate(n, d):
    return float(np.divide(n, d)) if d else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    counts = characterize(parser.parse_args().root)
    print(json.dumps({**dict(counts), "FPR": rate(counts["FP"], counts["FP"] + counts["TN"]),
                      "FNR": rate(counts["FN"], counts["FN"] + counts["TP"]),
                      "cobertura_integral_durante": rate(counts["todas_vitimas_detectadas"],
                                                         counts["janelas_durante_com_vitimas"])},
                     indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
