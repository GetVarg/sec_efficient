import argparse
import json
from pathlib import Path
from coord_seg_sla.metrics.report import records
from coord_seg_sla.experiments.variants import compare


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    args = p.parse_args()
    runs = [
        (json.loads(f.read_text()), records(f.with_name("steps.csv")))
        for f in args.root.glob("**/pronto/manifest.json")
    ]
    print(json.dumps(compare(runs), indent=2))
