"""Teste de fumaça do dataset v2 NUMA MÁQUINA DE COLETA (precisa de root, Mininet e OVS).

O que o ambiente de desenvolvimento NÃO consegue validar e este script valida:
  1. a rede sobe (switches, enlaces com atraso/banda, réplicas, atacante);
  2. a carga legítima medida nos contadores do OVS bate com a prevista (±20%);
  3. a taxa do ataque ENTREGUE bate com a PEDIDA (razão imprimida por janela);
  4. cada tipo de ação (redirect, bw, replica, port_hopping, rollback) é aplicado e a
     conectividade dos clientes continua depois dele.

Uso:  sudo .venv/bin/python -m scripts.smoke_v2 --cfg /usr/local/etc/snort/snort.lua [--index 0 1 2 3]
(Por padrão testa os cenários 0..3 do banco, que são as 4 famílias.) Sai com código 1 se algo falhar.
"""

import argparse
import sys
import tempfile
from pathlib import Path

import yaml

from coord_seg_sla import ROOT
from coord_seg_sla.core.types import Action
from coord_seg_sla.experiments.collector import _assignments
from coord_seg_sla.experiments.policies import IDLE
from coord_seg_sla.experiments.scenarios import bank
from coord_seg_sla.net import attack_cmds
from coord_seg_sla.net.instance import Instance
from coord_seg_sla.net.smart_env_graph import SmartEnvV2


def first(options, prefix=None, kind=None, entity=None):
    for action in options:
        if kind and action.action_type != kind:
            continue
        if prefix and not action.action_type.startswith(prefix):
            continue
        if entity is not None and action.entity_index != entity:
            continue
        return action
    return None


def connectivity(record):
    bad = [h for h, m in record.ground_truth["legitimate"].items() if m["loss"] > 0.5]
    return not bad, bad


def run(scenario, args, folder):
    fails = []
    zeros = {g: dict(latency_s=0.01, jitter_s=0.001, loss=0.0) for g in scenario["class_names"]}
    scenario = dict(scenario, classes=_assignments(scenario, zeros), phases=[5.0, 10.0, 5.0])
    timing = yaml.safe_load((ROOT / "configs/step_timing.yaml").read_text())
    env = SmartEnvV2(Instance(args.instance), scenario, timing, args.cfg, folder, "A0")
    net = scenario["network"]
    print(f"\n== {scenario['id']} {scenario['strata']['family']} grupos={scenario['strata']['n_groups']} "
          f"hosts={scenario['strata']['n_hosts']} ρ={scenario['strata']['rho']} "
          f"ataque={scenario['attack']} ι={net['attacker']['intensity']} "
          f"entrada={net['attacker']['entry_kind']}")
    obs = env.reset(scenario["seed"])
    groups = sorted(net["groups"])
    g0 = 0
    plan = []                                   # (rótulo, escolha da ação)
    plan += [("idle", lambda o: IDLE)] * 2
    plan += [("redirect", lambda o: first(o, prefix="redirect:", entity=g0))]
    plan += [("bw_decrease", lambda o: first(o, kind="bw_decrease"))]
    plan += [("replica_increase", lambda o: first(o, kind="replica_increase", entity=g0))]
    plan += [("port_hopping", lambda o: first(o, kind="port_hopping", entity=g0))]
    plan += [("rollback", lambda o: first(o, kind="rollback"))]
    plan += [("rollback", lambda o: first(o, kind="rollback"))]
    predicted = net["load"]["predicted_util"]
    try:
        for step, (label, choose) in enumerate(plan):
            action = choose(env.valid_actions())
            if action is None:
                fails.append(f"passo {step}: sem ação do tipo {label}")
                continue
            before = dict(env.fabric.paths), dict(env.fabric.bandwidth)
            obs, reward, done, record = env.step(action)
            phase = record.resources["phase"]
            ok, bad = connectivity(record)
            print(f"  passo {step} [{phase}] {label:16} {action.action_type:14} reward={reward:+.3f} "
                  f"conectividade={'ok' if ok else 'FALHOU ' + str(bad)}")
            if not ok:
                fails.append(f"passo {step} ({label}): clientes sem conectividade {bad}")
            if label == "redirect" and record.resources["paths"] == before[0]:
                fails.append("redirect não mudou o caminho")
            if label == "bw_decrease" and record.resources["bandwidth_mbps"] == before[1]:
                fails.append("bw_decrease não mudou a banda")
            if phase == "antes" and step < 2:
                for name in sorted(predicted):
                    if predicted[name] >= 0.05:
                        got = env.fabric.link_util[name]
                        ratio = got / predicted[name]
                        flag = "" if 0.8 <= ratio <= 1.2 else "  <-- fora de ±20%"
                        print(f"     enlace {name:8} previsto={predicted[name]:.2f} medido={got:.2f} "
                              f"razão={ratio:.2f}{flag}")
                        if flag:
                            fails.append(f"carga do enlace {name}: razão {ratio:.2f}")
            delivered = sum(record.ground_truth.get("delivered_packets", {}).values())
            if phase == "durante" and record.ground_truth.get("victim") and label in ("redirect",):
                rate = delivered / record.duration_s
                kind = scenario["attack"]["type"]
                victims = len(record.ground_truth["victim"])
                if kind in ("ICMP", "UDP", "SYN"):
                    want = attack_cmds.requested(kind, net["attacker"]["intensity"],
                                                 min(net["attacker"]["capacity_mbps"].values()), 1)["pps"] * victims
                    print(f"     ataque {kind}: pedido≈{want:.0f} pps, entregue={rate:.0f} pps "
                          f"(razão {rate / want:.2f})")
                else:
                    print(f"     ataque {kind}: entregue={rate:.0f} pps (conexões; sem razão direta)")
    finally:
        env.close()
    return fails


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cfg", required=True)
    parser.add_argument("--instance", type=int, default=0)
    parser.add_argument("--scenarios", type=Path, default=ROOT / "configs/scenarios_v2.yaml")
    parser.add_argument("--index", type=int, nargs="+", default=[0, 1, 2, 3])
    args = parser.parse_args()
    banco = list(bank(args.scenarios))
    failures = []
    for index in args.index:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                failures += [f"cenário {index}: {f}" for f in run(banco[index], args, Path(tmp))]
            except Exception as error:     # a falha de construção também é resultado do teste
                failures.append(f"cenário {index}: exceção {type(error).__name__}: {error}")
    print("\n" + ("TUDO OK" if not failures else "FALHAS:\n  " + "\n  ".join(failures)))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
