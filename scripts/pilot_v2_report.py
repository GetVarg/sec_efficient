"""Relatório do piloto do dataset v2: critérios de go/no-go por família, carga e tamanho.

Uso (da raiz do repo, depois de coletar o piloto em runs_v2/):
    .venv/bin/python -m scripts.pilot_v2_report runs_v2 --first 120

Lê só os `pronto/` concluídos. Critérios (ver docs da especificação v2):
  completude ≥ 90%; taxa de violação do A0 em (0,05; 0,95) por faixa de carga;
  A0 durante − antes ≥ 0,15; piso do 00 < 0,10 (geral) e < 0,20 (crítico);
  erro da carga prevista (enlace mais carregado, 00) ≤ 20%; AD melhora o A0 em ≥ 30% dos cenários
  (aproximação da relevância das ações: só a política do mix, não a sondagem por ação).
"""

import argparse
import csv
import json
import statistics as st
from collections import defaultdict
from pathlib import Path

from coord_seg_sla import ROOT
from coord_seg_sla.experiments.scenarios import bank
from coord_seg_sla.learning.dataset import discover
from coord_seg_sla.learning.reward import episode_rewards, relative_rewards
from coord_seg_sla.net import attack_cmds

csv.field_size_limit(10 ** 9)


def read(folder):
    with (folder / "steps.csv").open(encoding="utf8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    rows.sort(key=lambda r: int(r["step"]))
    return [dict(row, observation=json.loads(row["observation"]),
                 resources=json.loads(row["resources"]), action=json.loads(row["action"]),
                 ground_truth=json.loads(row["ground_truth"])) for row in rows]


def violations(scenario, rows):
    """Para cada janela, lista (grupo, violou) usando as primeiras G linhas (grupos)."""
    names = sorted(scenario["classes"])
    return [[min(r["observation"]["sla"][i][1:]) < 0 for i in range(len(names))] for r in rows]


def rate(flags):
    return sum(flags) / len(flags) if flags else float("nan")


def metrics(scenario, runs):
    """Métricas de um cenário com 00, A0 e AD completos."""
    clean, a0, ad = (read(runs[v][0]) for v in ("00", "A0", "AD"))
    names = sorted(scenario["classes"])
    out = {}
    phases = [r["resources"]["phase"] for r in a0]
    v_a0 = violations(scenario, a0)
    any_a0 = [any(w) for w in v_a0]
    before = [x for x, p in zip(any_a0, phases) if p == "antes"]
    during = [x for x, p in zip(any_a0, phases) if p == "durante"]
    out["a0_rate"] = rate(any_a0)
    out["a0_delta"] = rate(during) - rate(before)
    floor = defaultdict(list)
    for window in violations(scenario, clean):
        for i, name in enumerate(names):
            floor["all"].append(window[i])
            floor[scenario["classes"][name]["sla_class"]].append(window[i])
    out["floor"] = {k: rate(v) for k, v in floor.items()}
    rho = scenario["network"]["load"]["rho_target"]
    G = len(names)
    util = [max(r["observation"]["kpi"][G + j][1] for j in range(len(scenario["network"]["links"])))
            for r in clean]
    out["load_error"] = abs(st.mean(util) - rho) / rho
    gain = sum(relative_rewards(episode_rewards(scenario, ad), episode_rewards(scenario, a0)))
    out["ad_better"] = gain > 0
    attacker = scenario["network"]["attacker"]
    kind = scenario["attack"]["type"]
    delivered = [sum(r["ground_truth"].get("delivered_packets", {}).values()) for r, p in
                 zip(a0, phases) if p == "durante"]
    seconds = [float(r["duration_s"]) for r, p in zip(a0, phases) if p == "durante"]
    out["attack_ratio"] = None
    if kind in ("ICMP", "UDP", "SYN") and delivered:
        victims = len({v for r in a0 for v in r["ground_truth"].get("victim", [])}) or 1
        want = attack_cmds.requested(kind, attacker["intensity"],
                                     min(attacker["capacity_mbps"].values()), 1)["pps"]
        out["attack_ratio"] = (st.mean(d / s for d, s in zip(delivered, seconds)) / (want * victims))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--scenarios", type=Path, default=ROOT / "configs/scenarios_v2.yaml")
    parser.add_argument("--first", type=int, default=120)
    args = parser.parse_args()
    expected = [s for i, s in enumerate(bank(args.scenarios)) if i < args.first]
    found = discover([args.root])
    groups = defaultdict(list)
    complete = 0
    for scenario in expected:
        runs = found.get(scenario["id"], {})
        if not all(runs.get(v) for v in ("00", "A0", "AD")):
            for key in ("all", scenario["strata"]["family"], scenario["strata"]["band"], scenario["strata"]["size"]):
                groups[key].append(None)
            continue
        complete += 1
        calibrated = json.loads((runs["A0"][0] / "manifest.json").read_text())["scenario"]
        m = metrics(calibrated, runs)
        for key in ("all", scenario["strata"]["family"], scenario["strata"]["band"], scenario["strata"]["size"]):
            groups[key].append(m)
    print(f"completos: {complete}/{len(expected)}")
    print(f"{'estrato':12} {'n':>4} {'compl':>6} {'A0':>6} {'Δdur':>6} {'00':>6} {'00crít':>7} {'carga':>6} {'AD>A0':>6} {'atq':>5}")
    for key in sorted(groups, key=lambda k: (k != "all", k)):
        ms = [m for m in groups[key] if m]
        n = len(groups[key])
        if not ms:
            print(f"{key:12} {n:>4} {0:>6.2f}")
            continue
        crit = [m["floor"]["critico"] for m in ms if "critico" in m["floor"]]
        ratios = [m["attack_ratio"] for m in ms if m["attack_ratio"] is not None]
        print(f"{key:12} {n:>4} {len(ms) / n:>6.2f} {st.mean(m['a0_rate'] for m in ms):>6.2f} "
              f"{st.mean(m['a0_delta'] for m in ms):>6.2f} {st.mean(m['floor']['all'] for m in ms):>6.2f} "
              f"{(st.mean(crit) if crit else float('nan')):>7.2f} "
              f"{st.median(m['load_error'] for m in ms):>6.2f} {st.mean(m['ad_better'] for m in ms):>6.2f} "
              f"{(st.median(ratios) if ratios else float('nan')):>5.2f}")
    print("\ncolunas: compl=fração completa; A0=taxa de violação do A0; Δdur=durante−antes; 00=piso geral;"
          "\n00crít=piso crítico; carga=erro mediano da utilização prevista; AD>A0=fração de cenários em que o AD"
          "\nmelhora o A0; atq=razão mediana entregue/pedida (ICMP/UDP/SYN).")
    print("critérios: compl≥0,90 | 0,05<A0<0,95 | Δdur≥0,15 | 00<0,10 (crít<0,20) | carga≤0,20 | AD>A0≥0,30")


if __name__ == "__main__":
    main()
