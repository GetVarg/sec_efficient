"""Inspeciona um run: imprime a linha do tempo legível de um episódio.

Transforma o steps.csv (JSON denso) numa narrativa passo a passo: fase, ataque
ativo, ação tomada, grupos detectados pelo Snort, violações de SLA e recompensa.

Uso:
  python -m scripts.inspect_run runs/w0/<run>      (aceita a pasta ou o pronto/)
"""

import argparse
import csv
import json
from pathlib import Path


def find_pronto(path):
    path = Path(path)
    if (path / "steps.csv").exists():
        return path
    if (path / "pronto" / "steps.csv").exists():
        return path / "pronto"
    hits = list(path.glob("**/steps.csv"))
    if hits:
        return hits[0].parent
    raise SystemExit(f"steps.csv não encontrado em {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    pronto = find_pronto(args.run)

    meta = {}
    if (pronto / "manifest.json").exists():
        meta = json.loads((pronto / "manifest.json").read_text())
    scenario = meta.get("scenario", {})
    classes = scenario.get("classes", {})
    groups = sorted(classes)
    attack = scenario.get("attack", {})

    print(f"run: {meta.get('run', '?')}  |  política: {meta.get('policy', '?')}")
    print(f"topologia: {scenario.get('topology', '?')}  |  ataque: {attack.get('type', '?')}/{attack.get('profile', '?')}")
    print("grupos: " + ", ".join(f"{g}({classes[g][:4]})" for g in groups))
    print("-" * 72)

    with (pronto / "steps.csv").open(encoding="utf8") as stream:
        for row in csv.DictReader(stream):
            obs = json.loads(row["observation"])
            action = json.loads(row["action"])
            truth = json.loads(row["ground_truth"])
            resources = json.loads(row["resources"])

            flags = obs["attack_detected"]
            sla = obs["sla"]
            detected = [groups[i] for i in range(len(groups)) if i < len(flags) and flags[i]]
            violated = []
            for i in range(len(groups)):
                if i < len(sla):
                    worst = min(sla[i][1:])
                    if worst < 0:
                        violated.append(f"{groups[i]} exc={-worst:.3f}")

            index = action.get("entity_index")
            target = groups[index] if (isinstance(index, int) and index < len(groups)) else ("—" if index is None else f"#{index}")

            score = f" | reward={float(row['reward']):+.3f}" if row.get("reward") else ""
            print(
                f"passo {row['step']} | fase={resources.get('phase', '?'):7} | "
                f"ataque={truth.get('attack_type') or '—':6} | "
                f"ação={action.get('action_type')}@{target} ({row['action_class']}) | "
                f"detec={','.join(detected) or '—'}{score}"
            )
            if violated:
                print("        violou: " + "   ".join(violated))


if __name__ == "__main__":
    main()
