"""Anota uma janela de captura existente para avaliação fora da política."""

import argparse
import json
from pathlib import Path
from coord_seg_sla.detection.snort import run_snort_on_pcap, alerts_to_host_flags


def annotate(pcap, cfg, metadata, output):
    from coord_seg_sla.core.logging import atomic_folder

    with atomic_folder(output) as stage:
        alerts = run_snort_on_pcap(pcap, cfg, stage / "alerts.jsonl")
        flags = alerts_to_host_flags(alerts, metadata["ip_to_host"])
        (stage / "host_flags.json").write_text(json.dumps(flags, indent=2))
        (stage / "ground_truth.json").write_text(
            json.dumps(metadata["ground_truth"], indent=2)
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("pcap", type=Path)
    p.add_argument("--cfg", required=True)
    p.add_argument("--metadata", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    annotate(args.pcap, args.cfg, json.loads(args.metadata.read_text()), args.output)
