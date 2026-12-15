"""Mede a linha de base (latência/jitter/perda limpa) de cada topologia.

Roda cada topologia SEM ataque e SEM ação por algumas janelas e grava a mediana
por topologia em configs/topology_baselines.json. O limiar de SLA de cada serviço
passa a ser relativo a essa base (ver scenarios.thresholds_for), então a SLA escala
com o tamanho da rede. Rode uma vez — e de novo se mudar o banco de topologias —
ANTES de gerar cenários.

Uso:
  sudo .venv/bin/python -m scripts.calibrate_sla --cfg /usr/local/etc/snort/snort.lua
"""

import argparse
import json
import re
import statistics
import subprocess
import tempfile
from pathlib import Path


def _cleanup_mininet():
    """Remove bridges OVS e as veths 'w<n>_' de gerações anteriores.

    O 'mn -c' sozinho não apaga essas interfaces de nome custom, então
    enumeramos e removemos à mão. Roda só com a geração PARADA, então é seguro.
    """
    subprocess.run(["mn", "-c"], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    out = subprocess.run(["ip", "-o", "link", "show"],
                         capture_output=True, text=True).stdout
    for line in out.splitlines():
        parts = line.split(": ")
        if len(parts) < 2:
            continue
        name = parts[1].split("@")[0].strip()
        if re.match(r"^w\d+_", name):
            subprocess.run(["ip", "link", "del", name], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

import yaml

from coord_seg_sla import ROOT
from coord_seg_sla.experiments.policies import IDLE
from coord_seg_sla.net.instance import Instance

# limiar fictício só para a observação não acusar violação durante a medição;
# aqui só interessa a métrica medida (kpi), não a margem de SLA.
PLACEHOLDER = {"sla_class": "padrao", "tolerable_latency_s": 1.0,
               "tolerable_jitter_s": 1.0, "tolerable_loss": 1.0}


def baseline_for(topology, cfg, windows, window_s, worker=0):
    from coord_seg_sla.net.smart_env import SmartEnv

    spec = json.loads((ROOT / "configs/smart_topologies" / topology).read_text())
    groups = sorted({h["default_path_switch"] for h in spec.values()})
    scenario = dict(
        seed=0, topology=topology, phases=[window_s * windows, 0, 0], reserve=2,
        attack=None, classes={g: dict(PLACEHOLDER) for g in groups}, id="calib",
    )
    timing = dict(capture_window_s=window_s, processing_budget_s=window_s,
                  save_step_pcap=False)
    lat, jit, loss = [], [], []
    with tempfile.TemporaryDirectory() as tmp:
        env = SmartEnv(Instance(worker), scenario, timing, cfg, Path(tmp), "00")
        try:
            env.reset(scenario["seed"])
            for _ in range(windows):
                obs, _, _, _ = env.step(IDLE)
                for i in range(len(groups)):
                    lat.append(obs.kpi[i][2])    # latência média do grupo
                    jit.append(obs.kpi[i][6])    # jitter médio
                    loss.append(obs.kpi[i][27])  # perda
        finally:
            env.close()
    return {"latency_s": statistics.median(lat),
            "jitter_s": statistics.median(jit),
            "loss": statistics.median(loss)}


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cfg", required=True, help="caminho do snort.lua")
    ap.add_argument("--scenarios", type=Path, default=ROOT / "configs/scenarios.yaml")
    ap.add_argument("--windows", type=int, default=5, help="janelas limpas por topologia")
    ap.add_argument("--window-s", type=float, default=2.5)
    ap.add_argument("--output", type=Path,
                    default=ROOT / "configs/topology_baselines.json")
    args = ap.parse_args()

    _cleanup_mininet()   # interfaces w*_ de geração anterior; geração tem que estar parada

    config = yaml.safe_load(args.scenarios.read_text())
    out = json.loads(args.output.read_text()) if args.output.exists() else {}
    for topo in config["topologies"]:
        print(f"medindo {topo} ...", flush=True)
        out[topo] = baseline_for(topo, args.cfg, args.windows, args.window_s)
        print(f"  {out[topo]}")
        args.output.write_text(json.dumps(out, indent=2))  # salva a cada topologia
    print(f"\nlinha de base de {len(out)} topologias em {args.output}")


if __name__ == "__main__":
    main()
