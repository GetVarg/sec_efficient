import argparse
import csv
import json
from pathlib import Path
from coord_seg_sla import ROOT
from coord_seg_sla.core.logging import atomic_folder, digest
from coord_seg_sla.experiments.scenarios import bank


def merge(roots, output, expected):
    manifest, seen, scenarios = [], set(), set()
    with atomic_folder(output) as stage:
        with (stage / "dataset.csv").open("x", newline="", encoding="utf8") as out:
            writer = None
            for root in roots:
                for file in sorted(root.glob("**/pronto/manifest.json")):
                    meta = json.loads(file.read_text(encoding="utf8"))
                    data = file.with_name("steps.csv")
                    if meta["run"] in seen or meta["sha256"] != digest(data):
                        raise ValueError(
                            f"Execução duplicada ou hash inválido em {file}"
                        )
                    with data.open(newline="", encoding="utf8") as stream:
                        rows = csv.DictReader(stream)
                        if writer is None:
                            writer = csv.DictWriter(
                                out, fieldnames=["run"] + rows.fieldnames
                            )
                            writer.writeheader()
                        for row in rows:
                            writer.writerow(dict(row, run=meta["run"]))
                    manifest.append(meta)
                    seen.add(meta["run"])
                    scenarios.add(meta["scenario"]["id"])
        if not manifest:
            raise ValueError("Nenhuma execução pronta")
        missing = sorted(set(expected) - scenarios)
        (stage / "manifest.json").write_text(
            json.dumps(dict(runs=manifest, missing=missing), indent=2), encoding="utf8"
        )
    return missing


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("roots", nargs="+", type=Path)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--scenarios", type=Path, default=ROOT / "configs/scenarios.yaml")
    args = p.parse_args()
    print(
        "Cenários ausentes",
        merge(args.roots, args.output, [s["id"] for s in bank(args.scenarios)]),
    )
