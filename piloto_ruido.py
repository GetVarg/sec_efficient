"""Piloto: GO/NO-GO do pipeline antes da coleta cheia (1008 cenários).

Roda sobre uma coleta-piloto (poucos cenários, varias repetições) e responde, com
o módulo de recompensa do repo (learning/reward.py), as perguntas que decidem se
vale disparar a coleta cheia. Só numpy.

  [A] Cobertura    — o ATAQUE causa dano? (fração de pares AD/A0 com ρ definido)
  [B] Ruído        — as REPETIÇÕES diferem? quanto o ρ varia dentro do cenário?
  [C] Diversidade  — a MISTURA dá variedade de ação? (fração por tipo de ação no AD)
  [D] Dano/ação    — as ações de CAPACIDADE baixam o dano? (C_trend médio por ação)

Uso:  python piloto_ruido.py runs_piloto
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

from coord_seg_sla.learning.reward import (RewardConfig, containment,
                                           episode_rewards, load_run)

CFG = RewardConfig()
REROTA = {"port_hopping", "redirect"}
CAPACIDADE = {"replica_increase", "replica_expand", "bw_increase"}


def indexar(root):
    idx = defaultdict(lambda: defaultdict(dict))
    for manifest in Path(root).glob("**/pronto/manifest.json"):
        try:
            meta = json.loads(manifest.read_text(encoding="utf8"))
        except Exception:
            continue
        idx[meta["scenario"]["id"]][meta.get("repetition", 0)][meta.get("variant")] = manifest.parent
    return idx


def main():
    args = sys.argv[1:]
    if not args:
        print("uso: python piloto_ruido.py <root>   (ex.: runs_piloto)")
        return 1
    idx = indexar(args[0])

    rho_por_cenario = defaultdict(list)     # id -> [ρ por repetição]
    pares = rho_def = 0
    trend_por_acao = defaultdict(list)      # kind -> [C_trend]
    conta_acao = defaultdict(int)
    for sid, reps in idx.items():
        for rep, slot in sorted(reps.items()):
            if "AD" not in slot or "A0" not in slot:
                continue
            try:
                meta_ad, rows_ad = load_run(slot["AD"])
                meta_a0, rows_a0 = load_run(slot["A0"])
                if len(rows_ad) < 2 or len(rows_ad) != len(rows_a0):
                    continue
                t_ad = episode_rewards(meta_ad["scenario"], rows_ad, CFG)
                t_a0 = episode_rewards(meta_a0["scenario"], rows_a0, CFG)
            except Exception:
                continue
            pares += 1
            rho = containment(t_ad, t_a0)
            if rho is not None:
                rho_def += 1
                rho_por_cenario[sid].append(rho)
            for i in range(1, len(rows_ad)):
                kind = rows_ad[i]["action"]["action_type"].partition(":")[0]
                conta_acao[kind] += 1
                trend_por_acao[kind].append(t_ad["trend"][i - 1])

    print(f"\n{'=' * 68}\nPILOTO — GO/NO-GO: {args[0]}")
    cenarios = len(idx)
    print(f"cenários={cenarios}  pares AD/A0={pares}  decisões={sum(conta_acao.values())}")
    if not pares:
        print("NO-GO: nenhum par AD/A0 — a coleta não gerou as variantes. Confira a run.")
        return 0

    print("\n[A] Cobertura — o ATAQUE causa dano?")
    frac = rho_def / pares if pares else 0.0
    print(f"  pares com ρ definido (A0 sofreu dano): {rho_def}/{pares} = {frac:.2f}")
    print("  LEITURA: baixo (ex.: <0.5) = o ataque quase não degrada o SLA -> NO-GO "
          "(revisar ataque/calibração ANTES dos 1008).")

    print("\n[B] Ruído — as REPETIÇÕES diferem? quanto o ρ varia dentro do cenário?")
    desvios = [np.std(v) for v in rho_por_cenario.values() if len(v) >= 2]
    if desvios:
        d = np.array(desvios)
        print(f"  cenários com >=2 reps: {len(d)}  desvio_do_ρ: mediana={np.median(d):.3f} "
              f"p90={np.percentile(d, 90):.3f} máx={d.max():.3f}")
        print(f"  fração de cenários cujas reps DIFEREM (desvio>0): {np.mean(d > 1e-6):.2f}")
        print("  LEITURA: fração≈1 confirma a seed de realização; mediana baixa (<0.05) => 2 reps "
              "bastam; alta (>0.10) => manter 3+.")
    else:
        print("  (poucas repetições pareáveis para medir ruído)")

    print("\n[C] Diversidade — a MISTURA dá variedade de ação no AD?")
    total = sum(conta_acao.values()) or 1
    for kind, n in sorted(conta_acao.items(), key=lambda kv: -kv[1]):
        print(f"  {kind:17} {n:6d}  ({n / total:.2f})")
    frac_porta = sum(conta_acao[k] for k in REROTA) / total
    print(f"  LEITURA: se ~tudo for port_hopping (fração re-rota={frac_porta:.2f}≈1), a mistura não "
          "está diversificando -> NO-GO. Quer ver capacidade/rollback aparecendo.")

    print("\n[D] Dano por ação — as ações de CAPACIDADE baixam o dano? (C_trend; + = baixou)")
    for kind, vals in sorted(trend_por_acao.items(), key=lambda kv: -np.mean(kv[1])):
        marca = "capacidade" if kind in CAPACIDADE else ("re-rota" if kind in REROTA else "")
        print(f"  {kind:17} n={len(vals):5d}  C_trend={np.mean(vals):+.4f}  {marca}")
    print("  LEITURA: ação de capacidade com C_trend>0 e acima do port_hopping = há sinal útil "
          "para o modelo aprender -> GO.")

    print("\nRESUMO GO/NO-GO:")
    print("  GO se: [A] ρ definido alto, [B] reps diferem (seed ok), [C] mistura diversa, "
          "[D] capacidade reduz dano. Se algum falhar, ajuste ANTES dos 1008.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
