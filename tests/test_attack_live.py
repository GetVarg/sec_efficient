"""Teste de VM: um episódio de ataque ao vivo.

Confirma que, durante a fase de ataque, (a) o Snort marca o grupo atacado
(exige o mapa IP-do-atacante -> grupo no measure()) e (b) pacotes de ataque
são contabilizados. Rede Mininet isolada.
"""

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from coord_seg_sla import ROOT
from coord_seg_sla.net.instance import Instance
from coord_seg_sla.experiments.policies import IDLE

pytestmark = pytest.mark.vm


def test_ataque_ao_vivo(tmp_path):
    if sys.platform != "linux":
        pytest.skip("Linux necessário")
    if os.geteuid():
        pytest.skip("Mininet requer root")
    cfg = Path(os.environ.get("SNORT_CONFIG", "/usr/local/etc/snort/snort.lua"))
    if not cfg.is_file() or not shutil.which("snort") or not shutil.which("dumpcap"):
        pytest.skip("Requer Snort 3, dumpcap e Mininet")
    pytest.importorskip("mininet")
    from coord_seg_sla.net.smart_env_base import SmartEnv

    topology = "hosts-toplogy-6hosts.json"
    spec = json.loads((ROOT / "configs/smart_topologies" / topology).read_text())
    groups = sorted({h["default_path_switch"] for h in spec.values()})
    scenario = dict(
        seed=200000,
        id="ataque-teste",
        topology=topology,
        phases=[5, 10, 5],
        reserve=2,
        attack={"profile": "MC", "type": "ICMP"},
        classes={g: "padrao" for g in groups},
    )
    timing = dict(capture_window_s=5, processing_budget_s=5, save_step_pcap=False)

    env = SmartEnv(Instance(0), scenario, timing, cfg, tmp_path, "A0")
    detectou = entregou = False
    try:
        env.reset(scenario["seed"])
        done = False
        while not done:
            obs, _, done, rec = env.step(IDLE)
            if rec.resources["phase"] == "durante":
                if any(obs.attack_detected):
                    detectou = True
                entregue = sum(
                    m["delivered_packets"]
                    for m in rec.ground_truth["attacker_metrics"].values()
                )
                if entregue > 0:
                    entregou = True
    finally:
        env.close()

    assert detectou, (
        "Snort nao marcou nenhum grupo durante o ataque — falta o mapa "
        "IP-do-atacante -> grupo no measure() (Correcao 1)."
    )
    assert entregou, "Nenhum pacote de ataque contabilizado (verifique count_from / a inundacao)."
