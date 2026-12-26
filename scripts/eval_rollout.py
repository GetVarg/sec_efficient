"""Avaliação dos rollouts: retorno relativo ao A0 e ρ (contenção), por política.

Para cada cenário com um A0 (`*-A0-nothing-r0`), pareia cada run de política do
mesmo cenário (`*-AD-<nome>-r*`: dt, bc, mixture/rules/random...) e calcula:
  - retorno relativo ao A0 = soma de relative_rewards(política, A0) (seção 5.4);
  - ρ = containment(política, A0) (contenção do dano de SLA, H3).
Agrega por política (média + IC 95% por bootstrap pareado por cenário) e a fração
de cenários em que a política supera o A0 (retorno > 0).

Uso:
    PYTHONPATH="$PWD" python eval_rollout.py runs_dt
"""
import argparse
import collections
import random
import statistics
from pathlib import Path

from coord_seg_sla.learning.reward import (RewardConfig, containment, episode_rewards,
                                           load_run, relative_rewards)


def _terms(folder, config):
    meta, rows = load_run(folder)
    return episode_rewards(meta["scenario"], rows, config)


def _parse(folder):
    """{id}-{variant}-{nome}-r{rep} -> (id, variant, nome)."""
    parts = folder.name.split("-")
    if len(parts) != 4:
        return None
    return parts[0], parts[1], parts[2]


def bootstrap_ci(values, reps=10000, seed=0):
    """IC 95% da média por bootstrap (pareado: reamostra os cenários)."""
    if not values:
        return (None, None)
    rng = random.Random(seed)
    n = len(values)
    means = []
    for _ in range(reps):
        sample = [values[rng.randrange(n)] for _ in range(n)]
        means.append(sum(sample) / n)
    means.sort()
    return (means[int(0.025 * reps)], means[int(0.975 * reps)])


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("roots", nargs="+", help="pastas de runs (ex.: runs_dt)")
    ap.add_argument("--reps", type=int, default=10000)
    args = ap.parse_args()
    config = RewardConfig()

    # indexa: id -> {variant/nome -> pasta}
    a0 = {}
    policies = collections.defaultdict(dict)  # nome -> {id -> pasta}
    for root in map(Path, args.roots):
        for folder in sorted(root.glob("**/pronto")):
            info = _parse(folder.parent)
            if info is None:
                continue
            sid, variant, name = info
            if variant == "A0" and name == "nothing":
                a0[sid] = folder
            elif variant == "AD":
                policies[name][sid] = folder

    print(f"cenários com A0: {len(a0)}")
    print(f"políticas encontradas: {dict((k, len(v)) for k, v in policies.items())}\n")

    for name in sorted(policies):
        retornos, rhos, vence = [], [], 0
        for sid, folder in policies[name].items():
            if sid not in a0:
                continue
            a0_terms = _terms(a0[sid], config)
            pol_terms = _terms(folder, config)
            ret = sum(relative_rewards(pol_terms, a0_terms))
            rho = containment(pol_terms, a0_terms)
            retornos.append(ret)
            if rho is not None:
                rhos.append(rho)
            vence += ret > 0
        if not retornos:
            continue
        lo, hi = bootstrap_ci(retornos, args.reps)
        media = statistics.mean(retornos)
        print(f"[{name}]  n={len(retornos)}")
        print(f"  retorno relativo ao A0: média={media:+.4f}  IC95%=[{lo:+.4f}, {hi:+.4f}]")
        print(f"  vence o A0 (retorno>0): {vence}/{len(retornos)} = {vence/len(retornos):.1%}")
        if rhos:
            print(f"  ρ (contenção) médio: {statistics.mean(rhos):+.4f}  (n={len(rhos)})")
        print()


if __name__ == "__main__":
    main()
