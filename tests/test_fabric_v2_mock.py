"""FabricV2/SmartEnvV2 contra um Mininet FALSO: pega erros de fiação em Python sem rede real.

Não valida o comportamento do OVS/tc/Mininet de verdade (isso é o `scripts/smoke_v2.py`);
valida que a construção, o roteamento, o shape, a captura, o ataque e as ações usam
os atributos certos e instalam fluxos para todo caminho e entrada.
"""

import io
import os
import subprocess
import sys
import types
from collections import defaultdict
from pathlib import Path

import pytest

from coord_seg_sla import ROOT
from coord_seg_sla.core.types import Action
from coord_seg_sla.experiments.collector import _assignments
from coord_seg_sla.experiments.scenarios import bank
from coord_seg_sla.net.instance import Instance

RATES = {}          # nome da interface -> Mbit/s configurados
CALLS = []          # (comando, entrada)


class Intf:
    def __init__(self, name, node, **kw):
        self.name, self.node = name, node
        RATES[name] = kw.get("bw")

    def config(self, **kw):
        RATES[self.name] = kw.get("bw", RATES.get(self.name))


class Proc:
    def __init__(self, cmd):
        self.cmd, self.returncode = cmd, None
        r, w = os.pipe()
        os.write(w, b"pronto\n")
        self.stdout = os.fdopen(r, "rb")
        os.close(w)

    def poll(self):
        return self.returncode

    def kill(self):
        self.returncode = -9

    terminate = kill

    def wait(self, timeout=None):
        return self.returncode

    def communicate(self, timeout=None):
        return b"{}", None


class Node:
    def __init__(self, name, ip=None, mac=None, **kw):
        self.name, self._ip, self._mac, self.ports = name, (ip or "").split("/")[0], mac, {}

    def IP(self):
        return self._ip

    def MAC(self):
        return self._mac

    def setARP(self, ip, mac):
        pass

    def popen(self, cmd, **kw):
        CALLS.append(("popen", self.name, list(cmd)))
        return Proc(cmd)

    def cmd(self, *args, **kw):
        CALLS.append(("cmd", self.name, args))
        return ""


class Link:
    def __init__(self, a, b, n1, n2, kw):
        self.intf1, self.intf2 = Intf(n1, a, **kw), Intf(n2, b, **kw)
        a.ports[self.intf1] = len(a.ports) + 1
        b.ports[self.intf2] = len(b.ports) + 1


class FakeNet:
    def __init__(self, **kw):
        self.switches, self.hosts = [], []

    def addSwitch(self, name, **kw):
        node = Node(name)
        self.switches.append(node)
        return node

    def addHost(self, name, **kw):
        node = Node(name, **kw)
        self.hosts.append(node)
        return node

    def addLink(self, a, b, intfName1=None, intfName2=None, **kw):
        return Link(a, b, intfName1, intfName2, kw)

    def build(self):
        pass

    start = stop = build


@pytest.fixture
def fabric_module(monkeypatch, tmp_path):
    for name, attrs in {
        "mininet": {}, "mininet.net": {"Mininet": FakeNet},
        "mininet.node": {"OVSSwitch": object}, "mininet.link": {"TCLink": object},
    }.items():
        monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(**attrs))
    for mod in ("coord_seg_sla.net.smart_network.fabric_base", "coord_seg_sla.net.smart_network.fabric_graph"):
        sys.modules.pop(mod, None)
    real = subprocess.run

    def fake_run(cmd, *args, **kw):
        if cmd[0] == "tc":
            rate = RATES[cmd[-1]]
            return subprocess.CompletedProcess(cmd, 0, f"class htb 5:1 root rate {rate}Mbit ceil {rate}Mbit\n", "")
        if cmd[0] == "ovs-ofctl":
            CALLS.append(("ovs", cmd[3:], kw.get("input")))
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real(cmd, *args, **kw)

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr("select.select", lambda r, w, x, t: (r, [], []))
    monkeypatch.setattr("coord_seg_sla.net.instance.ROOT", tmp_path)   # tmp/ do repo pode ser do root
    CALLS.clear()
    RATES.clear()
    from coord_seg_sla.net.smart_network import fabric_graph
    return fabric_graph


def calibrated(index):
    s = list(bank(ROOT / "configs/scenarios_v2.yaml"))[index]
    zeros = {g: dict(latency_s=0.01, jitter_s=0.001, loss=0.0) for g in s["class_names"]}
    return dict(s, classes=_assignments(s, zeros))


@pytest.mark.parametrize("index", [0, 1, 2, 3, 7, 12])
def test_constroi_roteia_e_ataca(fabric_module, index):
    scenario = calibrated(index)
    fabric = fabric_module.FabricV2(Instance(50), scenario)
    fabric.build()
    net = scenario["network"]
    assert len(fabric.sw) == len(net["switches"]) and len(fabric.pair) == len(net["links"])
    assert fabric.link_names == sorted(l["name"] for l in net["links"])
    for link in net["links"]:      # banda configurada nas duas pontas
        a, b = fabric.pair[link["name"]]
        assert RATES[fabric.links[a, b].name] == RATES[fabric.links[b, a].name] == link["bw"]
    flows = [c for c in CALLS if c[0] == "ovs" and c[1][0] == "add-flows"]
    assert flows and all(c[2].strip() for c in flows)
    # cada grupo tem fluxo de ida no switch de acesso para todos os seus clientes
    for group, hosts in fabric.groups.items():
        access = net["groups"][group]["access"]
        text = "\n".join(c[2] for c in flows if c[1][1] == fabric.sw[access].name)
        for host in hosts:
            assert f"nw_src={fabric.clients[host].IP()}" in text
    # redirect para cada caminho candidato e volta
    for group in fabric.groups:
        for j in range(len(fabric.candidates[group])):
            fabric.route(group, j)
            assert fabric.paths[group] == j
            assert set(fabric.path_links(group)) <= set(fabric.link_names)
    # ataque e captura
    victims = set(list(fabric.groups)[:2])
    n_atk = len(net["attacker"]["nodes"])          # 1..5 atacantes
    for kind in ("ICMP", "SYN", "TCP", "UDP", "HTTP", "POST", "STRESS"):
        fabric.stop_attack()
        fabric.attack(victims, kind)
        assert set(fabric._floods) == {(g, a) for g in victims for a in range(n_atk)}
    fabric.stop_attack()
    edge_ports, client_ports = fabric.capture_ports()
    assert edge_ports and len(client_ports) == len(scenario["topology"])
    assert fabric.flow_args(next(iter(fabric.groups)))[0] == "-C"


def test_acoes_do_ambiente_v2(fabric_module, monkeypatch):
    from coord_seg_sla.net.smart_env_graph import SmartEnvV2
    scenario = calibrated(1)
    fabric = fabric_module.FabricV2(Instance(51), scenario)
    fabric.build()
    env = SmartEnvV2(Instance(51), scenario, {}, None, Path("/tmp"), "AD")
    env.fabric = fabric
    G = len(fabric.groups)
    actions = env.valid_actions()
    kinds = {a.action_type.partition(":")[0] for a in actions}
    assert {"NOTHING", "port_hopping", "replica_increase", "redirect", "bw_decrease"} <= kinds
    assert all(a.entity_index < G + len(fabric.link_names) for a in actions if a.entity_index is not None)
    assert not any(a.action_type == "bw_increase" for a in actions)       # já está na capacidade base
    redirect = next(a for a in actions if a.action_type.startswith("redirect:"))
    old_path = fabric.paths[list(fabric.groups)[redirect.entity_index]]
    env.apply(redirect)
    assert fabric.paths[list(fabric.groups)[redirect.entity_index]] != old_path
    link = Action(G, "bw_decrease")
    base = fabric.bandwidth[fabric.link_names[0]]
    assert env.apply(link) == 0.0 and fabric.bandwidth[fabric.link_names[0]] < base
    assert any(a == Action(G, "bw_increase") for a in env.valid_actions())
    env.apply(Action(None, "rollback"))                                     # desfaz a banda
    assert fabric.bandwidth[fabric.link_names[0]] == base
    env.apply(Action(None, "rollback"))                                     # desfaz o redirect
    assert fabric.paths[list(fabric.groups)[redirect.entity_index]] == old_path
    with pytest.raises(ValueError):
        env.apply(Action(0, "redirect:99"))


@pytest.mark.parametrize("todo_ip", [False, True])
def test_replicas_todo_ip_muda_so_o_fluxo_nao_tcp(fabric_module, todo_ip):
    scenario = calibrated(0)
    fabric = fabric_module.FabricV2(Instance(51), scenario)
    if todo_ip:
        fabric.defesas = {"replicas_todo_ip": True}
    fabric.build()
    p90 = [c[1][-1] for c in CALLS if c[0] == "ovs" and c[1][0] == "add-flow" and "priority=90," in c[1][-1]]
    assert p90 and all(("actions=group:" in f) == todo_ip for f in p90)
