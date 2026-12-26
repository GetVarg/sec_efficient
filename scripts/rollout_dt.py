"""Rollout: roda o DT (ou BC) como decision engine nos cenários reservados de teste.

Para cada cenário de teste (não coletado), publica:
  - 00  (controle limpo, calibra o SLA),
  - A0  (ataque sem defesa, o contrafactual para o retorno relativo),
  - DT  (ataque + decisão do modelo), `--repetitions` vezes (com `--epsilon` para ε-greedy).

Paralelize entre máquinas como no run_simulation: cada worker pega uma fatia
(`--worker-global-id` / `--num-workers-global`). Precisa de Mininet/OVS (roda na
BOOK/mint35, não no galactus). O model.pt treinado é copiado para a máquina.

Uso (um worker):
    PYTHONPATH="$PWD" python scripts/rollout_dt.py --cfg /usr/local/etc/snort/snort.lua \
        --scenarios configs/scenarios_v2.yaml --model dt_iter1/model.pt \
        --test-ids test_ids.json --rtg 0.42 --output runs_dt --limit 1
"""
import argparse
import json
from pathlib import Path

import yaml

from coord_seg_sla import ROOT
from coord_seg_sla.experiments.collector import clean_reference, collect
from coord_seg_sla.experiments.scenarios import bank
from coord_seg_sla.net.instance import Instance
from coord_seg_sla.learning.decision_engine import load_model, DTPolicy


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--worker-global-id", type=int, default=0)
    p.add_argument("--num-workers-global", type=int, default=1)
    p.add_argument("--instance", type=int, default=0)
    p.add_argument("--scenarios", type=Path, default=ROOT / "configs/scenarios_v2.yaml")
    p.add_argument("--timing", type=Path, default=ROOT / "configs/step_timing.yaml")
    p.add_argument("--cfg", required=True, help="caminho do snort.lua")
    p.add_argument("--output", type=Path, default=ROOT / "runs_dt")
    p.add_argument("--model", required=True, help="model.pt treinado (dt_iter1/model.pt)")
    p.add_argument("--test-ids", type=Path, required=True, help="test_ids.json do reservar_teste")
    p.add_argument("--rtg", type=float, required=True, help="retorno-alvo (um percentil dos retornos de treino)")
    p.add_argument("--mode", choices=["dt", "bc"], default="dt", help="dt condiciona no RTG; bc não")
    p.add_argument("--repetitions", type=int, default=1)
    p.add_argument("--epsilon", type=float, default=0.0,
                   help="prob. de ação aleatória na geração (ε-greedy; 0 = só DT)")
    p.add_argument("--limit", type=int, help="processa só os N primeiros (para debugar poucos casos)")
    args = p.parse_args()
    if (not 0 <= args.worker_global_id < args.num_workers_global
            or args.repetitions < 1 or not 0.0 <= args.epsilon <= 1.0):
        p.error("Partição, repetições ou epsilon inválidos")

    timing = yaml.safe_load(args.timing.read_text())
    instance = Instance(args.instance)
    model = load_model(args.model, device="cpu")
    test_ids = set(json.loads(args.test_ids.read_text())["test_ids"])
    conditioned = args.mode == "dt"

    processed = 0
    for index, scenario in enumerate(bank(args.scenarios)):
        if scenario["id"] not in test_ids:
            continue
        if index % args.num_workers_global != args.worker_global_id:
            continue
        if args.limit is not None and processed >= args.limit:
            break
        processed += 1
        # 00 (calibra o SLA) e A0 (contrafactual):
        clean, calibrated = clean_reference(args.output, instance, scenario, timing, args.cfg, 0)
        print(clean)
        a0 = collect(args.output, instance, calibrated, timing, args.cfg, "nothing", 0, attack=True)
        print(a0)
        # DT/BC como decision engine:
        for repetition in range(args.repetitions):
            agent = DTPolicy(model, calibrated, target_return=args.rtg, conditioned=conditioned,
                             epsilon=args.epsilon, seed=index * 1000 + repetition)
            folder = collect(args.output, instance, calibrated, timing, args.cfg,
                             args.mode, repetition, attack=True, agent=agent)
            print(folder)


if __name__ == "__main__":
    main()
