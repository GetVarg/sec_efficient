"""Avaliação dos rollouts: retorno relativo ao A0, ρ (contenção), varredura de λ_op.

Para cada cenário com um A0 (`*-A0-nothing-r0`), pareia cada run de política do
mesmo cenário (`*-AD-<nome>-r*`: dt, bc, mixture/rules/random...) e reporta, por
política:
  - retorno relativo ao A0 = soma de relative_rewards(política, A0) (seção 5.4),
    varrendo λ_op (o custo operacional) para separar custo de contenção;
  - ρ = containment(política, A0) (contenção do dano de SLA, H3) — independe de λ_op;
  - a distribuição dos retornos (percentis) e a fração de runs que supera o A0.
Conta TODAS as reps (uma por run), então `n` é o nº de runs, não de cenários. O
bootstrap (IC 95%) reamostra por run; com várias reps do mesmo cenário elas são
correlacionadas, então o IC fica um pouco otimista — use-o como referência, não como
teste rigoroso.

Uso:
    PYTHONPATH="$PWD" python eval_rollout.py runs_dt
    PYTHONPATH="$PWD" python eval_rollout.py runs_dt --lam-op 0.15 0.10 0.05 0.0
"""
import argparse
import collections
import random
import statistics
from pathlib import Path

from coord_seg_sla.learning.reward import (RewardConfig, containment, episode_rewards,
                                           load_run, relative_rewards)


def _config(lam_op):
    # o bônus de rollback é limitado a lam_op*w_act; reduz junto para manter válido
    return RewardConfig(lam_op=lam_op, rollback_bonus=min(0.05, lam_op * 0.5))


def _terms(folder, config):
    meta, rows = load_run(folder)
    return episode_rewards(meta["scenario"], rows, config)


def _parse(folder):
    parts = folder.name.split("-")
    return tuple(parts) if len(parts) == 4 else None


def bootstrap_ci(values, reps=10000, seed=0):
    if not values:
        return (None, None)
    rng = random.Random(seed)
    n = len(values)
    means = sorted(sum(values[rng.randrange(n)] for _ in range(n)) / n for _ in range(reps))
    return (means[int(0.025 * reps)], means[int(0.975 * reps)])


def pct(values, p):
    if not values:
        return float("nan")
    s = sorted(values)
    k = max(0, min(len(s) - 1, int(round(p / 100 * (len(s) - 1)))))
    return s[k]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("roots", nargs="+")
    ap.add_argument("--lam-op", nargs="+", type=float, default=[0.15, 0.10, 0.05, 0.0],
                    help="valores de λ_op a varrer (recalcula o retorno dos mesmos runs)")
    ap.add_argument("--reps", type=int, default=10000)
    ap.add_argument("--top-k", type=int, default=None,
                    help="por cenário, usa só as K reps de maior retorno (ranqueadas no λ_op mais baixo)")
    args = ap.parse_args()

    a0, policies = {}, collections.defaultdict(list)
    for root in map(Path, args.roots):
        for folder in sorted(root.glob("**/pronto")):
            info = _parse(folder.parent)
            if not info:
                continue
            sid, variant, name, _ = info
            if variant == "A0" and name == "nothing":
                a0[sid] = folder
            elif variant == "AD":
                policies[name].append((sid, folder))  # TODAS as reps (uma por run)

    print(f"cenários com A0: {len(a0)}")
    print(f"runs por política: {dict((k, len(v)) for k, v in policies.items())}\n")

    base = _config(args.lam_op[0])
    for name in sorted(policies):
        pares = [(sid, f) for sid, f in policies[name] if sid in a0]
        if not pares:
            continue
        if args.top_k:  # por cenário, fica só com as K reps de maior retorno (λ_op mais baixo)
            cfg_rank = _config(min(args.lam_op))
            por_cenario = collections.defaultdict(list)
            for sid, f in pares:
                ret = sum(relative_rewards(_terms(f, cfg_rank), _terms(a0[sid], cfg_rank)))
                por_cenario[sid].append((ret, f))
            pares = []
            for sid, lst in por_cenario.items():
                lst.sort(key=lambda par: par[0], reverse=True)
                pares += [(sid, f) for _, f in lst[:args.top_k]]
        # termos por cenário para cada λ_op (recalcula a recompensa dos mesmos runs)
        rhos = []
        por_lam = {lam: [] for lam in args.lam_op}
        dist = []  # retornos no λ_op base, para a distribuição
        for sid, folder in pares:
            for lam in args.lam_op:
                cfg = _config(lam)
                ret = sum(relative_rewards(_terms(folder, cfg), _terms(a0[sid], cfg)))
                por_lam[lam].append(ret)
            rho = containment(_terms(folder, base), _terms(a0[sid], base))
            if rho is not None:
                rhos.append(rho)
            dist.append(por_lam[args.lam_op[0]][-1])

        print(f"=== [{name}]  n={len(pares)} ===")
        print("  varredura de λ_op (retorno relativo ao A0):")
        for lam in args.lam_op:
            vals = por_lam[lam]
            lo, hi = bootstrap_ci(vals, args.reps)
            vence = sum(v > 0 for v in vals)
            print(f"    λ_op={lam:<4}  média={statistics.mean(vals):+.4f}  "
                  f"IC95%=[{lo:+.4f}, {hi:+.4f}]  vence A0={vence}/{len(vals)} ({vence/len(vals):.0%})")
        if rhos:
            print(f"  ρ (contenção, independe de λ_op): média={statistics.mean(rhos):+.4f}  n={len(rhos)}")
        print(f"  distribuição do retorno (λ_op={args.lam_op[0]}): "
              f"min={min(dist):+.3f}  p25={pct(dist,25):+.3f}  mediana={pct(dist,50):+.3f}  "
              f"p75={pct(dist,75):+.3f}  max={max(dist):+.3f}")
        print()


if __name__ == "__main__":
    main()
