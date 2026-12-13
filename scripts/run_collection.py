import argparse
from pathlib import Path
import yaml
from coord_seg_sla import ROOT
from coord_seg_sla.experiments.collector import collect
from coord_seg_sla.experiments.scenarios import bank
from coord_seg_sla.net.instance import Instance


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--worker-global-id", type=int, default=0)
    p.add_argument("--num-workers-global", type=int, default=1)
    p.add_argument("--instance", type=int, default=0)
    p.add_argument(
        "--policy",
        choices=["nothing", "random", "rules_a", "rules_b", "dqn_loaded"],
        default="rules_a",
    )
    p.add_argument("--model", type=Path)
    p.add_argument("--scenarios", type=Path, default=ROOT / "configs/scenarios.yaml")
    p.add_argument("--timing", type=Path, default=ROOT / "configs/step_timing.yaml")
    p.add_argument("--cfg", required=True)
    p.add_argument("--output", type=Path, default=ROOT / "runs")
    p.add_argument("--repetitions", type=int, default=1)
    p.add_argument("--attack", action="store_true", help="gera variantes com ataque (AD/A0)")
    args = p.parse_args()
    if not 0 <= args.worker_global_id < args.num_workers_global or args.repetitions < 1:
        p.error("Partição ou repetições inválidas")
    model = None
    if args.policy == "dqn_loaded":
        from coord_seg_sla.baselines.q_model import SavedPolicy

        if not args.model:
            p.error("--model obrigatório")
        model = SavedPolicy(args.model)
    timing = yaml.safe_load(args.timing.read_text())
    for i, scenario in enumerate(bank(args.scenarios)):
        if i % args.num_workers_global == args.worker_global_id:
            for rep in range(args.repetitions):
                print(
                    collect(
                        args.output,
                        Instance(args.instance),
                        scenario,
                        timing,
                        args.cfg,
                        args.policy,
                        rep,
                        model,
			attack=args.attack,
                    )
                )


if __name__ == "__main__":
    main()
