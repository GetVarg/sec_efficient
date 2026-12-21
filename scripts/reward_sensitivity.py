"""Sensibilidade da recompensa a λ_op e ao bônus do rollback, nos cenários de TREINO.

Responde: a recompensa favorece ficar parado? Para cada λ_op mostra o retorno
relativo ao A0 dos episódios AD, a fração de episódios com ganho positivo, e a
recompensa média por passo de quem interveio contra quem não fez nada.

Uso (da raiz do repo, com o venv):
  .venv/bin/python -m scripts.reward_sensitivity runs/192.168.0.35 runs/192.168.0.70 [--json saida.json]
"""

import argparse
import json
import statistics

from coord_seg_sla.learning.dataset import discover, paired, split_by_scenario
from coord_seg_sla.learning.reward import RewardConfig, episode_rewards, load_run, relative_rewards

GRID = (0.0, 0.05, 0.10, 0.15, 0.25, 0.40)


def mean(values):
    return statistics.fmean(values) if values else float("nan")


def analyse(runs, config):
    """Retorna as estatísticas de um λ para os pares (AD, A0) fornecidos."""
    totals, idle, active, components = [], [], [], {"c_mag": [], "c_dur": [], "sla": [], "op": []}
    a0_components = {k: [] for k in components}
    for ad_folder, a0_folder in runs:
        meta, rows = load_run(ad_folder)
        a0_meta, a0_rows = load_run(a0_folder)
        ad = episode_rewards(meta["scenario"], rows, config)
        a0 = episode_rewards(a0_meta["scenario"], a0_rows, config)
        if len(ad["reward"]) != len(a0["reward"]):
            continue
        totals.append(sum(relative_rewards(ad, a0)))
        for i, r in enumerate(ad["reward"]):
            kind = rows[i + 1]["action"]["action_type"].partition(":")[0]
            (idle if kind == "NOTHING" else active).append(r - a0["reward"][i])
        for key in components:
            components[key].append(mean(ad[key]))
            a0_components[key].append(mean(a0[key]))
    return {
        "episodes": len(totals),
        "mean_relative_return": mean(totals),
        "fraction_positive": mean([t > 0 for t in totals]),
        "step_gain_idle": mean(idle), "step_gain_active": mean(active),
        "steps_idle": len(idle), "steps_active": len(active),
        "AD": {k: mean(v) for k, v in components.items()},
        "A0": {k: mean(v) for k, v in a0_components.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("roots", nargs="+")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--fractions", type=float, nargs=3, default=(0.70, 0.10, 0.20))
    parser.add_argument("--json")
    args = parser.parse_args()
    pairs = paired(discover(args.roots))
    train_ids = split_by_scenario(list(pairs), args.fractions, args.seed)["train"]
    runs = [(folder, pairs[sid][1]) for sid in train_ids for folder in pairs[sid][0]]
    print(f"cenários de treino: {len(train_ids)}  episódios AD: {len(runs)}")
    result = {}
    print(f"\n{'λ_op':>6} {'retorno_rel':>12} {'frac>0':>7} {'ganho/passo ocioso':>19} {'ganho/passo ativo':>18}")
    for lam in GRID:
        # O teto do bônus acompanha λ·0,5; limitamos para a grade ser sempre válida.
        config = RewardConfig(lam_op=lam, rollback_bonus=min(0.05, lam * 0.5))
        stats = analyse(runs, config)
        result[f"lam_op={lam}"] = stats
        print(f"{lam:>6.2f} {stats['mean_relative_return']:>12.4f} {stats['fraction_positive']:>7.2f} "
              f"{stats['step_gain_idle']:>19.4f} {stats['step_gain_active']:>18.4f}")
    base = analyse(runs, RewardConfig())
    print("\nComponentes por passo com λ_op = 0,15 (média dos episódios):")
    for name in ("AD", "A0"):
        print(f"  {name}: " + "  ".join(f"{k}={v:.4f}" for k, v in base[name].items()))
    print(f"  passos ociosos={base['steps_idle']}  passos com intervenção={base['steps_active']}")
    print("\nSe 'ganho/passo ativo' for menor que o ocioso mesmo com λ_op baixo, a intervenção"
          " não paga o próprio custo e a recompensa favorece ficar parado.")
    if args.json:
        with open(args.json, "w", encoding="utf8") as out:
            json.dump(result, out, indent=1)


if __name__ == "__main__":
    main()
