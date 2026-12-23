"""Itens 10/11: N atacantes (1-5), IPs distintos, intensidade inalterada (multi-ingresso).

Base-independente: substituição exata; se um trecho não casar, PARA sem corromper.
Campos antigos do `attacker` viram o atacante 0 (representante) p/ não quebrar consumidores;
`count`/`nodes` trazem os N atacantes. Raiz do repo:
    python aplicar_multiatacante.py
Depois:
    PYTHONPATH=. python -m pytest -m "not vm" -q
    # OBRIGATÓRIO antes de coletar: scripts/smoke_v2.py numa VM
    git add -A && git commit -m "ataque: N atacantes (1-5) multi-ingresso, IPs distintos, intensidade inalterada"
"""
from pathlib import Path

EDITS = [
 # ---- topologies_v2: gerar N atacantes ----
 ("coord_seg_sla/experiments/topologies_v2.py",
  '''        entry, actual = sample_entry(entry_kind, access, core, edges, adj, rng)
        tree = shortest_tree(adj, latency, roles, entry)
        attacker_paths = {g: tree[service_edge[g]] for g in group_names if service_edge[g] in tree}
        if len(attacker_paths) != count:
            continue''',
  '''        n_attackers = rng.randint(1, 5)
        nodes = []
        for a in range(n_attackers):
            a_entry, a_kind = sample_entry(entry_kind, access, core, edges, adj, rng)
            a_tree = shortest_tree(adj, latency, roles, a_entry)
            a_paths = {g: a_tree[service_edge[g]] for g in group_names if service_edge[g] in a_tree}
            if len(a_paths) != count:
                break
            nodes.append(dict(
                entry=a_entry, entry_kind=a_kind,
                ip=f"10.253.0.{a + 1}", mac=f"02:ac:00:00:00:{a + 1:02x}",
                paths=a_paths,
                capacity_mbps={g: bottleneck(p, bandwidth) for g, p in a_paths.items()},
            ))
        if len(nodes) != n_attackers:
            continue'''),

 ("coord_seg_sla/experiments/topologies_v2.py",
  '''            attacker=dict(
                entry=entry, entry_kind=actual, requested_kind=entry_kind,
                paths=attacker_paths,
                capacity_mbps={g: bottleneck(p, bandwidth) for g, p in attacker_paths.items()},
            ),''',
  '''            attacker=dict(
                # campos no topo = atacante 0 (representante), para os consumidores antigos;
                # `count`/`nodes` trazem os N atacantes (1..5) do modelo de ameaça multi-ingresso.
                entry=nodes[0]["entry"], entry_kind=nodes[0]["entry_kind"],
                requested_kind=entry_kind, paths=nodes[0]["paths"],
                capacity_mbps=nodes[0]["capacity_mbps"],
                count=n_attackers, nodes=nodes,
            ),'''),

 # ---- fabric_graph: init ----
 ("coord_seg_sla/net/smart_network/fabric_graph.py",
  '''        self.transit = {}
        self.atk = None''',
  '''        self.transit = {}
        self.atk_hosts = []'''),

 # ---- fabric_graph: build - criação dos atacantes ----
 ("coord_seg_sla/net/smart_network/fabric_graph.py",
  '''        entry = self.sw[spec["attacker"]["entry"]]
        self.atk = self.net.addHost(
            self.instance.name(ATTACKER_NAME), ip=ATTACKER_IP + "/8", mac=ATTACKER_MAC
        )
        self.join(self.atk, entry)''',
  '''        self.atk_hosts = []
        for a, node in enumerate(spec["attacker"]["nodes"]):
            host = self.net.addHost(
                self.instance.name(f"k{a}"), ip=node["ip"] + "/8", mac=node["mac"]
            )
            self.join(host, self.sw[node["entry"]])
            self.atk_hosts.append(host)
        self.atk_by_name = {f"k{a}": h for a, h in enumerate(self.atk_hosts)}'''),

 ("coord_seg_sla/net/smart_network/fabric_graph.py",
  '''        self.attackers = {g: self.atk for g in self.groups}
        self.attacker_ips = {g: ATTACKER_IP for g in self.groups}''',
  '''        self.attackers = {g: self.atk_hosts[0] for g in self.groups}       # representante p/ o step()
        self.attacker_ips = {g: self.atk_hosts[0].IP() for g in self.groups}
        self.all_attacker_ips = [h.IP() for h in self.atk_hosts]           # todos, p/ a contagem de pacotes'''),

 ("coord_seg_sla/net/smart_network/fabric_graph.py",
  '''        flows = []
        for group, path in spec["attacker"]["paths"].items():
            svc = self.services[group]
            self.atk.setARP(svc.vip, svc.mac)
            for backend in svc.pool:
                backend.setARP(ATTACKER_IP, ATTACKER_MAC)
            flows += forward_flows(path, ATTACKER_IP, svc.vip)
            flows += reverse_flows(path, ATTACKER_IP, ATTACKER_NAME)
        self.install(flows)''',
  '''        flows = []
        for a, node in enumerate(spec["attacker"]["nodes"]):
            host = self.atk_hosts[a]
            for group, path in node["paths"].items():
                svc = self.services[group]
                host.setARP(svc.vip, svc.mac)
                for backend in svc.pool:
                    backend.setARP(node["ip"], node["mac"])
                flows += forward_flows(path, node["ip"], svc.vip)
                flows += reverse_flows(path, node["ip"], f"k{a}")
        self.install(flows)'''),

 # ---- fabric_graph: _port ----
 ("coord_seg_sla/net/smart_network/fabric_graph.py",
  '''            target = self.atk if host == ATTACKER_NAME else self.clients[host]''',
  '''            target = self.atk_by_name[host] if host in self.atk_by_name else self.clients[host]'''),

 # ---- fabric_graph: capture_ports ----
 ("coord_seg_sla/net/smart_network/fabric_graph.py",
  '''            if spec["attacker"]["entry"] == edge:
                edge_ports.append(self.links[self.sw[edge], self.atk].name)''',
  '''            for a, node in enumerate(spec["attacker"]["nodes"]):
                if node["entry"] == edge:
                    edge_ports.append(self.links[self.sw[edge], self.atk_hosts[a]].name)'''),

 # ---- fabric_graph: attack (+ stop_attack sobrescrito) ----
 ("coord_seg_sla/net/smart_network/fabric_graph.py",
  '''        attacker = self.spec["attacker"]
        for group in sorted(victims):
            proc = self._floods.get(group)
            if proc is not None and proc.poll() is None:
                continue
            self._floods.pop(group, None)
            cmd = attack_command(
                kind, self.services[group].vip, attacker["intensity"],
                attacker["capacity_mbps"][group], len(victims), tools, body,
            )
            self._floods[group] = self.atk.popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )''',
  '''        attacker = self.spec["attacker"]
        for group in sorted(victims):
            vip = self.services[group].vip
            for a, node in enumerate(attacker["nodes"]):   # cada atacante floda cada vítima
                key = (group, a)
                proc = self._floods.get(key)
                if proc is not None and proc.poll() is None:
                    continue
                self._floods.pop(key, None)
                cmd = attack_command(
                    kind, vip, attacker["intensity"],
                    node["capacity_mbps"][group], len(victims), tools, body,
                )
                self._floods[key] = self.atk_hosts[a].popen(
                    cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                )

    def stop_attack(self, victims=None):
        """Para a inundação; `_floods` é chaveado por (grupo, atacante)."""
        if victims is None:
            keys = list(self._floods)
        else:
            alvos = set(victims)
            keys = [k for k in list(self._floods) if k[0] in alvos]
        for key in keys:
            proc = self._floods.pop(key, None)
            if proc and proc.poll() is None:
                proc.kill()
                proc.wait()'''),

 # ---- smart_env_base: contagem de pacotes de TODOS os atacantes ----
 ("coord_seg_sla/net/smart_env_base.py",
  '''        self.delivered = count_from(cap, list(net.attacker_ips.values()))''',
  '''        self.delivered = count_from(cap, getattr(net, "all_attacker_ips", list(net.attacker_ips.values())))'''),

 # ---- teste mock: floods chaveados por (grupo, atacante) ----
 ("tests/test_fabric_v2_mock.py",
  '''    victims = set(list(fabric.groups)[:2])
    for kind in ("ICMP", "SYN", "TCP", "UDP", "HTTP", "POST", "STRESS"):
        fabric.stop_attack()
        fabric.attack(victims, kind)
        assert set(fabric._floods) == victims''',
  '''    victims = set(list(fabric.groups)[:2])
    n_atk = len(net["attacker"]["nodes"])          # 1..5 atacantes
    for kind in ("ICMP", "SYN", "TCP", "UDP", "HTTP", "POST", "STRESS"):
        fabric.stop_attack()
        fabric.attack(victims, kind)
        assert set(fabric._floods) == {(g, a) for g in victims for a in range(n_atk)}'''),
]


def main():
    for path, old, new in EDITS:
        p = Path(path)
        text = p.read_text(encoding="utf8")
        n = text.count(old)
        if n != 1:
            raise SystemExit(f"ABORTADO: trecho {'não encontrado' if n == 0 else f'ambíguo ({n}x)'} em {path}\n"
                             f"(repo divergente — me avise que eu mando o trecho desse arquivo à mão)")
        p.write_text(text.replace(old, new), encoding="utf8")
        print("  editado", path)
    print("OK — rode os testes, faça o smoke de VM e comite.")


if __name__ == "__main__":
    main()
