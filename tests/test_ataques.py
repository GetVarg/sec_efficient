"""Teste de VM: roda os 7 tipos de ataque e tabela (degrada / detecta).

Para cada tipo, roda um episodio A0 (ataque sem defesa, perfil SV = um alvo) e
mede, no grupo-vitima, se o SLA degrada (excesso > 0 nos passos de ataque) e se o
Snort detecta (tp, isto e, attack_detected == 1 nos passos de ataque).

IMPORTANTE: este teste MEDE e TABELA; ele NAO pressupoe um resultado por tipo.
Se ICMP/SYN degradam ou nao no ambiente atual e justamente o que queremos
descobrir, nao afirmar. O unico assert e que cada episodio roda ate o fim.

Rede Mininet isolada. Lento: exige root, Mininet, Snort e as ferramentas de
ataque (ping, hping3, ab). Rode com -s para ver a tabela:
    sudo .venv/bin/python -m pytest tests/test_ataques.py -s
"""
import json
import os
import shutil
import sys

import pytest

from coord_seg_sla import ROOT
from coord_seg_sla.core.sla import excess, load_classes
from coord_seg_sla.experiments.policies import IDLE
from coord_seg_sla.net.instance import Instance

pytestmark = pytest.mark.vm

TIPOS = ["ICMP", "SYN", "TCP", "UDP", "HTTP", "POST", "STRESS"]


def _excesso_maximo(obs, classes_por_grupo, grupos_ordenados, classes):
    """Maior excesso de SLA entre os grupos (latencia, jitter ou perda)."""
    maior = 0.0
    for i, grupo in enumerate(grupos_ordenados):
        limites = classes[classes_por_grupo[grupo]]
        e = max(
            excess(obs.kpi[i][2], limites["tolerable_latency_s"]),
            excess(obs.kpi[i][6], limites["tolerable_jitter_s"]),
            excess(obs.kpi[i][27], limites["tolerable_loss"]),
        )
        maior = max(maior, e)
    return maior


def _rodar(tipo, cfg, pasta):
    from coord_seg_sla.net.smart_env_base import SmartEnv

    topo = "hosts-toplogy-6hosts.json"
    spec = json.loads((ROOT / "configs/smart_topologies" / topo).read_text())
    grupos = sorted({h["default_path_switch"] for h in spec.values()})
    cenario = dict(
        seed=200000,
        id=f"atq-{tipo}",
        topology=topo,
        phases=[5, 10, 5],
        reserve=2,
        attack={"profile": "SV", "type": tipo},
        classes={g: "padrao" for g in grupos},
    )
    timing = dict(capture_window_s=5, processing_budget_s=5, save_step_pcap=False)
    classes = load_classes()
    env = SmartEnv(Instance(0), cenario, timing, cfg, pasta, "A0")
    degrada = detecta = False
    try:
        env.reset(cenario["seed"])
        done = False
        while not done:
            obs, _, done, rec = env.step(IDLE)
            if rec.resources["phase"] == "durante":
                if _excesso_maximo(obs, cenario["classes"], grupos, classes) > 0:
                    degrada = True
                if any(obs.attack_detected):
                    detecta = True
    finally:
        env.close()
    return degrada, detecta


def test_todos_os_ataques(tmp_path):
    if sys.platform != "linux" or os.geteuid():
        pytest.skip("Requer Linux e root")
    cfg = os.environ.get("SNORT_CONFIG", "/usr/local/etc/snort/snort.lua")
    if not os.path.isfile(cfg) or not shutil.which("snort") or not shutil.which("dumpcap"):
        pytest.skip("Requer Snort 3, dumpcap e Mininet")
    for tool in ("ping", "hping3", "ab"):
        if not shutil.which(tool):
            pytest.skip(f"Ferramenta de ataque ausente: {tool}")
    pytest.importorskip("mininet")

    resultados = {}
    for tipo in TIPOS:
        resultados[tipo] = _rodar(tipo, cfg, tmp_path / tipo)

    print("\n\ntipo    degrada  detecta")
    for tipo in TIPOS:
        degrada, detecta = resultados[tipo]
        print(f"{tipo:<7} {'sim' if degrada else 'nao':<8} {'sim' if detecta else 'nao'}")

    # unico assert: todos os 7 rodaram ate o fim (resultado booleano para cada)
    assert set(resultados) == set(TIPOS)
    assert all(isinstance(d, bool) and isinstance(t, bool) for d, t in resultados.values())
