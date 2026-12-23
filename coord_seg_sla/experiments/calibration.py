"""Mede repetibilidade, processamento e acomodação na mesma rede de coleta."""

import json
import tempfile
import subprocess
import sys
from time import monotonic
from pathlib import Path
from coord_seg_sla.core.sla import load_classes
from coord_seg_sla.core.types import Action
from coord_seg_sla.experiments.policies import IDLE
from coord_seg_sla.experiments.scenarios import bank
from coord_seg_sla.experiments.collector import clean_reference
from coord_seg_sla.net.instance import Instance
from coord_seg_sla.detection.snort import run_snort_on_pcap


def measure(cfg, examples, worker, count=3):
    from coord_seg_sla.net.smart_env_base import SmartEnv

    classes = load_classes()
    scenario = next(iter(bank())).copy()
    for seconds in (5, 10, 15, 20):
        scenario["phases"] = [seconds * count, 0, 0]
        timing = dict(
            capture_window_s=seconds, processing_budget_s=seconds, save_step_pcap=False
        )
        result = dict(
            window_s=seconds,
            baseline_delta_over_slack=[],
            first_window_alerts=[],
            settling=[],
            processing_s=[],
        )
        with tempfile.TemporaryDirectory() as tmp:
            _, calibrated = clean_reference(Path(tmp), Instance(worker), scenario, timing, cfg, 0)
            env = SmartEnv(Instance(worker), calibrated, timing, cfg, Path(tmp), "00")
            try:
                previous = env.reset(scenario["seed"])
                for _ in range(count):
                    obs, _, _, record = env.step(IDLE)
                    for i, group in enumerate(sorted(calibrated["classes"])):
                        slack = previous.sla[i][1]
                        delta = abs(obs.kpi[i][2] - previous.kpi[i][2])
                        result["baseline_delta_over_slack"].append(
                            delta / slack if slack > 0 else 1.0
                        )
                    result["processing_s"].append(record.processing_s)
                    previous = obs
                names = list(env.fabric.groups)
                actions = [
                    Action(0, "replica_increase"),
                    Action(0, "replica_decrease"),
                    Action(0, "replica_expand"),
                    Action(0, "replica_shrink"),
                    Action(0, "port_hopping"),
                    Action(len(names), "bw_decrease"),
                    Action(len(names), "bw_increase"),
                    Action(0, "redirect:" + names[1]),
                ]
                for action in actions:
                    from coord_seg_sla.net.defenses_remtd import PROBE

                    group = names[0]
                    net = env.fabric
                    client = net.clients[net.groups[group][0]]
                    start = monotonic()
                    env.apply(action)
                    proc = client.popen(
                        [
                            sys.executable,
                            PROBE,
                            "client",
                            net.services[group].vip,
                            str(seconds),
                        ],
                        stdout=subprocess.PIPE,
                    )
                    try:
                        output, _ = proc.communicate(timeout=seconds + 5)
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait()
                    if proc.returncode:
                        raise RuntimeError("Falha na sonda de acomodação")
                    series = json.loads(output)["transactions"]
                    limit = (
                        calibrated["classes"][group]["tolerable_latency_s"] * 0.25
                    )
                    settled = seconds
                    # O primeiro instante do sufixo estável precisa de duas diferenças confirmadas.
                    last_change = 0
                    for i in range(1, len(series)):
                        if abs(series[i][1] - series[i - 1][1]) >= limit:
                            last_change = i
                    if len(series) - last_change >= 3:
                        settled = series[last_change + 2][0] - start
                    result["settling"].append(
                        dict(action=action.action_type.split(":")[0], seconds=settled)
                    )
            finally:
                env.close()
        for example in examples:
            if example["window_s"] == seconds:
                alerts = run_snort_on_pcap(example["pcap"], cfg)
                result["first_window_alerts"].append(
                    dict(
                        type=example["type"],
                        alert=any(a.src_addr == example["source_ip"] for a in alerts),
                    )
                )
        yield result
