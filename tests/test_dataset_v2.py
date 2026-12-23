"""Dataset v2: gerador de redes, quotas, roteamento (simulado), ataques e observação. Sem Mininet."""

from collections import Counter
from pathlib import Path
from random import Random

import pytest

from coord_seg_sla import ROOT
from coord_seg_sla.experiments.scenarios import bank
from coord_seg_sla.experiments.topologies_v2 import (
    FAMILIES, K_PATHS, LEGIT_SIZE, WIRE_OVERHEAD, link_name, path_links, shortest_tree,
    adjacency,
)
from coord_seg_sla.net import attack_cmds
from coord_seg_sla.net.routing_v2 import Flow, route_flows, forward_flows, reverse_flows, simulate

CONFIG = ROOT / "configs/scenarios_v2.yaml"


@pytest.fixture(scope="module")
def scenarios():
    return list(bank(CONFIG))


def test_bank_v2_deterministico_e_ids_unicos(scenarios):
    assert scenarios == list(bank(CONFIG))
    assert len({s["id"] for s in scenarios}) == len(scenarios) == 1008
    assert all(s["schema"] == 2 for s in scenarios)


def test_v1_continua_sem_schema():
    assert all("schema" not in s and "network" not in s for s in list(bank())[:5])


def test_piloto_cobre_os_estratos_igualmente(scenarios):
    pilot = scenarios[:120]
    cells = Counter((s["strata"]["family"], s["strata"]["band"]) for s in pilot)
    assert len(cells) == 12 and set(cells.values()) == {10}
    for key in ("iota", "entry_kind", "attack_type"):
        counts = Counter(s["strata"][key] for s in pilot).values()
        assert max(counts) - min(counts) <= 2
    assert {s["strata"]["family"] for s in pilot} == set(FAMILIES)


def test_limites_de_tamanho_e_ram(scenarios):
    assert max(s["strata"]["n_hosts"] for s in scenarios) <= 75
    assert all(s["ram_hosts"] >= len(s["topology"]) for s in scenarios)
    assert {s["strata"]["size"] for s in scenarios} == {"small", "large"}


def test_redes_bem_formadas(scenarios):
    for s in scenarios:
        net = s["network"]
        roles, bw = net["switches"], {l["name"]: l["bw"] for l in net["links"]}
        assert set(bw.values()) <= {5.0, 10.0, 20.0}
        assert {l["delay_ms"] for l in net["links"]} <= {1, 5, 10}
        assert set(net["groups"]) == set(s["class_names"])
        for g, info in net["groups"].items():
            paths = info["paths"]
            assert 2 <= len(paths) <= K_PATHS and len({tuple(p) for p in paths}) == len(paths)
            assert roles[info["access"]] == "access" and roles[info["edge"]] == "edge"
            for p in paths:
                assert p[0] == info["access"] and p[-1] == info["edge"]
                assert len(set(p)) == len(p)
                assert all(roles[n] == "core" for n in p[1:-1])
                assert all(name in bw for name in path_links(p))


def test_carga_prevista_bate_com_rho(scenarios):
    for s in scenarios:
        net = s["network"]
        peak = max(net["load"]["predicted_util"].values())
        assert peak == pytest.approx(net["load"]["rho_target"], rel=0.08, abs=0.01), s["id"]
        assert 0.1 <= net["load"]["rho_target"] <= 0.95
        pps = [g["load_pps"] for g in net["groups"].values()]
        assert min(pps) >= 1 and LEGIT_SIZE + WIRE_OVERHEAD > 0


def test_arvore_do_atacante_e_consistente(scenarios):
    for s in scenarios[:80]:
        net = s["network"]
        paths = net["attacker"]["paths"]
        assert all(p[0] == net["attacker"]["entry"] for p in paths.values())
        seen = {}
        for p in paths.values():          # o pai de cada nó é o mesmo em todas as rotas
            for a, b in zip(p, p[1:]):
                assert seen.setdefault(b, a) == a
        edges = {n: r for n, r in net["switches"].items()}
        adj = adjacency([(l["a"], l["b"]) for l in net["links"]])
        delay = {l["name"]: l["delay_ms"] for l in net["links"]}
        tree = shortest_tree(adj, delay, edges, net["attacker"]["entry"])
        assert all(tree[e] == p for e, p in ((net["groups"][g]["edge"], p) for g, p in paths.items()))
        assert set(net["attacker"]["capacity_mbps"]) == set(paths)


def _flows(s, indices, atk_ip="10.253.0.1"):
    net, flows, vips = s["network"], [], {}
    groups = sorted(net["groups"])
    for i, g in enumerate(groups):
        vips[g] = f"10.254.0.{i + 1}"
    return net, groups, vips


def test_roteamento_ida_e_volta_em_todos_os_caminhos(scenarios):
    """Cada caminho candidato de cada grupo, e o atacante, entregam ida e volta sem laços."""
    for s in scenarios[:120]:
        net, groups, vips = _flows(s, None)
        services = {}
        for g in groups:
            services.setdefault(net["groups"][g]["edge"], set()).add(vips[g])
        hosts = Counter(h["default_path_switch"] for h in s["topology"].values())
        by_group = {g: [n for n, h in s["topology"].items() if h["default_path_switch"] == g]
                    for g in groups}
        assert {g: len(v) for g, v in by_group.items()} == dict(hosts)
        for g in groups:
            for path in net["groups"][g]["paths"]:
                flows = []
                for name in by_group[g]:
                    flows += route_flows(path, s["topology"][name]["ip"], name, vips[g])
                for name in by_group[g]:
                    ip = s["topology"][name]["ip"]
                    where = simulate(flows, path[0], dict(src=ip, dst=vips[g], sport=40000), services)
                    assert where == ("service", path[-1])
                    for sport in (80, 8080, 8081):
                        back = simulate(flows, path[-1], dict(src=vips[g], dst=ip, sport=sport), {})
                        assert back == ("host", name)
        attacker = net["attacker"]
        flows = []
        for g, path in attacker["paths"].items():
            flows += forward_flows(path, "10.253.0.1", vips[g]) + reverse_flows(path, "10.253.0.1", "k0")
        for g, path in attacker["paths"].items():
            assert simulate(flows, attacker["entry"], dict(src="10.253.0.1", dst=vips[g]), services)[0] == "service"
            assert simulate(flows, path[-1], dict(src=vips[g], dst="10.253.0.1", sport=8080), {}) == ("host", "k0")


def test_troca_de_caminho_sobrescreve_sem_laco(scenarios):
    """Depois de redirecionar A→B→A as rotas continuam entregando (fluxos antigos não interferem)."""
    s = next(x for x in scenarios if x["strata"]["family"] == "ring")
    net, groups, vips = _flows(s, None)
    g = groups[0]
    name = next(n for n, h in s["topology"].items() if h["default_path_switch"] == g)
    ip = s["topology"][name]["ip"]
    services = {net["groups"][g]["edge"]: {vips[g]}}
    installed = []                                     # tabela acumulada, como no OVS
    key = lambda f: (f.switch, f.src, f.dst, f.sport, f.prio)
    for index in (0, 1, 0, 1):
        path = net["groups"][g]["paths"][index]
        table = {key(f): f for f in installed}
        table.update({key(f): f for f in route_flows(path, ip, name, vips[g])})
        installed = list(table.values())
        assert simulate(installed, path[0], dict(src=ip, dst=vips[g]), services)[0] == "service"
        assert simulate(installed, path[-1], dict(src=vips[g], dst=ip, sport=80), {}) == ("host", name)


def test_flow_ovs_formato():
    f = Flow("c0", "x", src="10.0.1.1", dst="10.254.0.1", prio=100)
    assert f.ovs(3) == "priority=100,ip,nw_src=10.0.1.1,nw_dst=10.254.0.1,actions=output:3"
    r = Flow("e0", "x", dst="10.0.1.1", sport=8080, rewrite=True, prio=120)
    assert r.ovs(2) == "priority=120,tcp,nw_dst=10.0.1.1,tp_src=8080,actions=mod_tp_src:80,output:2"


def test_intensidade_escala_e_respeita_tetos():
    VB = attack_cmds.VOLUMETRIC_BYTES
    frac = attack_cmds.VOLUMETRIC_MAX_FRACTION
    low = attack_cmds.requested("UDP", 0.5, 10)["pps"]
    high = attack_cmds.requested("UDP", 4.0, 10)["pps"]
    assert high == pytest.approx(8 * low)                           # iota escala linear (0.5 -> 4.0 = 8x)
    assert high == pytest.approx(frac * 10 * 1e6 / (8 * VB))        # iota maximo = VOLUMETRIC_MAX_FRACTION da capacidade
    assert high < 10 * 1e6 / (8 * VB)                               # nunca satura 100%
    assert attack_cmds.requested("UDP", 4.0, 20)["pps"] <= attack_cmds.MAX_PPS
    assert attack_cmds.requested("UDP", 2.0, 10, victims=4)["pps"] == pytest.approx(
        attack_cmds.requested("UDP", 2.0, 10)["pps"] / 4)
    assert attack_cmds.requested("STRESS", 4.0, 5)["connections"] == 800
    assert attack_cmds.requested("HTTP", 1.0, 5)["connections"] == 100
    for kind in attack_cmds.ATTACK_TYPES:
        argv = attack_cmds.command(kind, "10.254.0.1", 2.0, 10.0, 2, "/x/conn_flood.py", Path("/tmp/b"))
        assert "10.254.0.1" in " ".join(argv) or "http://10.254.0.1/" in argv
    with pytest.raises(ValueError):
        attack_cmds.requested("XYZ", 1, 10)


def test_observacao_v2_forma_e_alertas():
    from coord_seg_sla.core.observation_graph import observe_v2
    groups = {"s101": ["h1", "h2"], "s102": ["h3"]}
    samples = {h: dict(latency_s=0.01, jitter_s=0.001, throughput_bps=1e5, loss=0.0,
                       probe=dict(latency_s=0.01, jitter_s=0.001, loss=0.0,
                                  transactions=[(0, 0.01), (1, 0.011)]))
               for h in ("h1", "h2", "h3")}
    flags = {"h1": 1, "h2": 0, "h3": 0}
    limits = {g: dict(sla_class="padrao", tolerable_latency_s=0.05, tolerable_jitter_s=0.01,
                      tolerable_loss=0.02) for g in groups}
    obs = observe_v2(groups, samples, flags, limits, {"s101": 5.0, "s102": 10.0},
                     {"s101": ["a-b", "b-c"], "s102": ["a-d"]}, ["a-b", "a-d", "b-c"],
                     {"a-b": 5.0, "a-d": 10.0, "b-c": 20.0}, {"a-b": 0.4}, None)
    assert len(obs.kpi) == len(obs.sla) == len(obs.attack_detected) == 5
    assert [e.value for e in obs.entity_type] == ["HOST_GROUP"] * 2 + ["LINK"] * 3
    assert obs.attack_detected == [1, 0, 1, 0, 1]
    assert obs.kpi[2][:2] == [0.25, 0.4] and obs.kpi[4][0] == 1.0
    assert all(len(row) == len(obs.kpi[0]) for row in obs.kpi)


def _fake_run(root, scenario, variant, windows, violate_during):
    """Escreve um run sintético no formato do coletor (sem Mininet) para o relatório do piloto."""
    import csv
    import json
    groups = sorted(scenario["classes"])
    links = scenario["network"]["links"]
    folder = root / f"w0/{scenario['id']}-{variant}-x-r0/pronto"
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps(dict(variant=variant, scenario=scenario)))
    phases = ["antes"] * 1 + ["durante"] * (windows - 2) + ["depois"]
    with (folder / "steps.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=[
            "step", "observation", "action", "resources", "ground_truth", "duration_s"])
        writer.writeheader()
        for i, phase in enumerate(phases):
            bad = violate_during and phase == "durante"
            obs = dict(
                entity_type=["HOST_GROUP"] * len(groups) + ["LINK"] * len(links),
                mask=[True] * (len(groups) + len(links)),
                kpi=[[0.1] * 29 for _ in groups] + [[0.5, scenario["network"]["load"]["rho_target"]]
                                                    + [0.0] * 27 for _ in links],
                attack_detected=[0] * (len(groups) + len(links)),
                sla=[[0, -0.1 if bad else 0.1, 0.1, 0.1] for _ in groups] + [[0, 0, 0, 0]] * len(links))
            res = dict(phase=phase, replicas={g: 1 for g in groups}, paths={g: 0 for g in groups})
            writer.writerow(dict(step=i, observation=json.dumps(obs),
                                 action=json.dumps(dict(action_type="NOTHING", entity_index=None)),
                                 resources=json.dumps(res),
                                 ground_truth=json.dumps(dict(delivered_packets={"k0": 100}, victim=[])),
                                 duration_s=2.5))


def test_relatorio_do_piloto_em_dados_sinteticos(tmp_path, scenarios, monkeypatch, capsys):
    pytest.importorskip("torch")
    import sys
    from coord_seg_sla.experiments.collector import _assignments
    from scripts import pilot_v2_report
    for s in scenarios[:3]:
        zeros = {g: dict(latency_s=0.01, jitter_s=0.001, loss=0.0) for g in s["class_names"]}
        calibrated = dict(s, classes=_assignments(s, zeros))
        _fake_run(tmp_path, calibrated, "00", 6, False)
        _fake_run(tmp_path, calibrated, "A0", 6, True)
        _fake_run(tmp_path, calibrated, "AD", 6, False)
    monkeypatch.setattr(sys, "argv", ["x", str(tmp_path), "--first", "4"])
    pilot_v2_report.main()
    out = capsys.readouterr().out
    assert "completos: 3/4" in out and "all" in out
    row = next(line for line in out.splitlines() if line.startswith("all"))
    assert float(row.split()[4]) > 0.5          # Δ durante−antes grande no A0 sintético
    assert float(row.split()[7]) < 0.05         # carga prevista = medida
    assert float(row.split()[8]) == 1.0         # AD melhor que o A0 em todos


def test_divisao_dos_pendentes(tmp_path, scenarios):
    pytest.importorskip("torch")
    from coord_seg_sla.experiments.collector import _assignments
    from scripts import pending_v2
    done = scenarios[0]
    zeros = {g: dict(latency_s=0.01, jitter_s=0.001, loss=0.0) for g in done["class_names"]}
    calibrated = dict(done, classes=_assignments(done, zeros))
    for variant in ("00", "A0", "AD"):
        _fake_run(tmp_path, calibrated, variant, 6, False)
    from coord_seg_sla.learning.dataset import discover
    jobs = pending_v2.pending(scenarios[:40], discover([tmp_path]))
    assert 0 not in {i for i, _ in jobs} and len(jobs) == 39
    parts, loads = pending_v2.split(jobs, 4)
    assert sorted(i for p in parts for i in p) == sorted(i for i, _ in jobs)
    assert max(loads) - min(loads) <= max(c for _, c in jobs)
