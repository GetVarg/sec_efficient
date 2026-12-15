"""Monta a simulação completa do dataset.

Para cada cenário do banco, sorteia uma política de comportamento do *mix*
(de forma determinística, pela seed do cenário) e roda as quatro variantes
pareadas que o `compare()` exige:

    00  -> sem defesa, sem ataque   (política `nothing`)
    A0  -> sem defesa, com ataque   (política `nothing`)
    0D  -> com defesa, sem ataque   (política do mix)
    AD  -> com defesa, com ataque   (política do mix)

As variantes com defesa (0D e AD) compartilham a MESMA política do cenário,
como o pareamento exige. O mix combina cobertura (`random`) com um teto
competente (`rules_a`/`rules_b`); a política ε-greedy fica para depois.
"""

import argparse
from pathlib import Path
from random import Random

import yaml

from coord_seg_sla import ROOT
from coord_seg_sla.core.seeding import derive_seed
from coord_seg_sla.experiments.collector import clean_reference, collect
from coord_seg_sla.experiments.scenarios import bank
from coord_seg_sla.net.instance import Instance

# Mix de políticas de comportamento para os variantes com defesa.
MIX = {"random": 0.4, "rules_a": 0.3, "rules_b": 0.3}


def pick_policy(seed, mix=MIX):
    """Escolhe uma política do mix de forma determinística pela seed do cenário."""
    names, weights = zip(*sorted(mix.items()))
    return Random(derive_seed("mix", seed)).choices(names, weights=weights)[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker-global-id", type=int, default=0)
    parser.add_argument("--num-workers-global", type=int, default=1)
    parser.add_argument("--instance", type=int, default=0)
    parser.add_argument("--scenarios", type=Path, default=ROOT / "configs/scenarios.yaml")
    parser.add_argument("--timing", type=Path, default=ROOT / "configs/step_timing.yaml")
    parser.add_argument("--cfg", required=True, help="caminho do snort.lua")
    parser.add_argument("--output", type=Path, default=ROOT / "runs")
    parser.add_argument("--repetitions", type=int, default=1)
    parser.add_argument(
        "--limit", type=int, help="processa só os N primeiros cenários (para cronometrar poucos casos)"
    )
    args = parser.parse_args()
    if not 0 <= args.worker_global_id < args.num_workers_global or args.repetitions < 1:
        parser.error("Partição ou repetições inválidas")

    timing = yaml.safe_load(args.timing.read_text())
    instance = Instance(args.instance)
    processed = 0
    for index, scenario in enumerate(bank(args.scenarios)):
        if index % args.num_workers_global != args.worker_global_id:
            continue
        if args.limit is not None and processed >= args.limit:
            break
        processed += 1
        policy = pick_policy(scenario["seed"])
        for repetition in range(args.repetitions):
            clean, calibrated = clean_reference(
                args.output, instance, scenario, timing, args.cfg, repetition
            )
            print(clean)
            for name, attack in (
                (policy, False),
                ("nothing", True),
                (policy, True),
            ):
                print(
                    collect(
                        args.output,
                        instance,
                        calibrated,
                        timing,
                        args.cfg,
                        name,
                        repetition,
                        attack=attack,
                    )
                )


if __name__ == "__main__":
    main()
