"""Avalia evidências de ensaios reais agrupadas pela janela de captura."""

import argparse
import csv
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path

TYPES = {"ICMP", "TCP", "UDP", "SYN", "HTTP", "POST", "STRESS"}
ACTIONS = {
    "bw_increase",
    "bw_decrease",
    "redirect",
    "port_hopping",
    "replica_expand",
    "replica_shrink",
    "replica_increase",
    "replica_decrease",
}


def evaluate(rows):
    for window in (5, 10, 15, 20):
        samples = [r for r in rows if r["window_s"] == window]

        def values(key):
            return [x for r in samples for x in r.get(key, [])]

        ratios = values("baseline_delta_over_slack")
        alerts = values("first_window_alerts")
        settling = values("settling")
        processing = values("processing_s")
        stable = max(ratios) < 0.25 if ratios else None
        detected = (
            all(a["alert"] for a in alerts)
            if TYPES <= {a["type"] for a in alerts}
            else None
        )
        settled = (
            max(a["seconds"] for a in settling) < window
            if ACTIONS <= {a["action"] for a in settling}
            else None
        )
        within = max(processing) < window if processing else None
        yield (window, stable, detected, settled, within)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("evidence", type=Path, nargs="?")
    p.add_argument("--cfg")
    p.add_argument("--examples", type=Path)
    p.add_argument("--worker", type=int, default=0)
    p.add_argument("--save", type=Path)
    args = p.parse_args()
    if args.evidence:
        evidence = json.loads(args.evidence.read_text())
    else:
        from coord_seg_sla.experiments.calibration import measure

        if not args.cfg:
            p.error("Informe evidências existentes ou --cfg para medir na rede")
        examples = json.loads(args.examples.read_text()) if args.examples else []
        with redirect_stdout(sys.stderr):
            evidence = list(measure(args.cfg, examples, args.worker))
        if args.save:
            args.save.write_text(json.dumps(evidence, indent=2))
    rows = list(evaluate(evidence))
    writer = csv.writer(sys.stdout)
    writer.writerow(["janela_s", "estabilidade", "deteccao", "efeito", "processamento"])
    writer.writerows(rows)
    print(
        "Janela escolhida (s)",
        next((r[0] for r in rows if all(r[1:])), "inconclusiva"),
        file=sys.stderr,
    )
