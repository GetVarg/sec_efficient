"""Divide os cenários AINDA NÃO concluídos entre N máquinas (para rebalancear ou adicionar um PC).

Um cenário está concluído quando 00, A0 e AD existem em algum `pronto/` sob as raízes dadas
(use a pasta agregada, com as subpastas por máquina). Os pendentes são distribuídos de forma
gulosa pelo custo estimado (`ram_hosts`, maiores primeiro), de modo que cada máquina receba
trabalho parecido. Escreve `<prefixo>0.txt` ... `<prefixo>N-1.txt` com um índice global por
linha, no formato de `scripts.schedule --scenario-list`.

Uso:  .venv/bin/python -m scripts.pending_v2 runs_v2 --parts 4 --first 120 --prefix pend_
"""

import argparse
from pathlib import Path

from coord_seg_sla import ROOT
from coord_seg_sla.experiments.scenarios import bank
from coord_seg_sla.learning.dataset import discover

VARIANTS = ("00", "A0", "AD")


def pending(bank_scenarios, found):
    """Índices (globais) dos cenários sem os três variantes concluídos, com seu custo."""
    return [(i, s["ram_hosts"]) for i, s in enumerate(bank_scenarios)
            if not all(found.get(s["id"], {}).get(v) for v in VARIANTS)]


def split(jobs, parts):
    """Partição gulosa (LPT): cada trabalho vai para a parte menos carregada."""
    loads, out = [0] * parts, [[] for _ in range(parts)]
    for index, cost in sorted(jobs, key=lambda j: (-j[1], j[0])):
        k = loads.index(min(loads))
        out[k].append(index)
        loads[k] += cost
    return [sorted(p) for p in out], loads


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", type=Path, nargs="+")
    parser.add_argument("--scenarios", type=Path, default=ROOT / "configs/scenarios_v2.yaml")
    parser.add_argument("--first", type=int, default=None, help="considera só os N primeiros cenários")
    parser.add_argument("--parts", type=int, required=True)
    parser.add_argument("--prefix", default="pend_")
    args = parser.parse_args()
    scenarios = list(bank(args.scenarios))[: args.first]
    jobs = pending(scenarios, discover(args.roots))
    parts, loads = split(jobs, args.parts)
    for k, indices in enumerate(parts):
        Path(f"{args.prefix}{k}.txt").write_text("".join(f"{i}\n" for i in indices))
        print(f"{args.prefix}{k}.txt: {len(indices)} cenários (custo {loads[k]})")
    print(f"pendentes: {len(jobs)}/{len(scenarios)}")


if __name__ == "__main__":
    main()
