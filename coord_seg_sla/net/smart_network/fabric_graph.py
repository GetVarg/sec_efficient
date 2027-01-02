"""Fabric do dataset v2: rede como grafo de switches, vários edges e caminhos candidatos.

ATENÇÃO: este módulo depende de Mininet/OVS e NÃO foi executado no ambiente de
desenvolvimento (que não tem Mininet). A lógica de roteamento está em
`net/routing_v2.py` (testada em Python puro); o resto é tradução para o OVS.
Valide numa máquina de coleta com `scripts/smoke_v2.py` antes do piloto.
"""

import re
import subprocess
from pathlib import Path
from collections import defaultdict
from coord_seg_sla.net.attack_cmds import command as attack_command
from coord_seg_sla.net.routing_v2 import forward_flows, reverse_flows, route_flows
from ..defenses_remtd import Service, of
from .fabric_base import Fabric

ATTACKER_NAME, ATTACKER_IP = "k0", "10.253.0.1"
ATTACKER_MAC = "02:ac:00:00:00:01"


class FabricV2(Fabric):
    """Mesma interface do `Fabric` (groups, services, paths, bandwidth, attack, sample...).

    Diferenças: `paths[g]` é o ÍNDICE do caminho candidato em uso; `bandwidth` é
    indexado pelo NOME do enlace (``a-b``); há um único atacante, ligado ao
    ponto de entrada sorteado (`attackers`/`attacker_ips` repetem-no por grupo
    para manter a interface do v1).
    """

    def __init__(self, instance, scenario):
        super().__init__(instance, scenario["topology"], scenario["reserve"])
        spec = self.spec = scenario["network"]
        self.sw = {}
        self.pair = {}
        self.delay = {link["name"]: link["delay_ms"] for link in spec["links"]}
        self.base_bandwidth = {link["name"]: link["bw"] for link in spec["links"]}
        self.link_names = sorted(self.base_bandwidth)
        self.bandwidth = dict(self.base_bandwidth)
        self.candidates = {g: spec["groups"][g]["paths"] for g in self.groups}
        self.paths = {g: 0 for g in self.groups}
        self.link_util = {name: 0.0 for name in self.link_names}
        self.transit = {}
        self.atk_hosts = []

    # -- construção ---------------------------------------------------------
    def build(self):
        spec = self.spec
        for name in sorted(spec["switches"]):
            self.sw[name] = self.switch(name)
        for link in spec["links"]:
            a, b = self.sw[link["a"]], self.sw[link["b"]]
            self.join(a, b, **self._tc(link["name"], link["bw"]))
            self.pair[link["name"]] = (a, b)
        for i, (group, hosts) in enumerate(self.groups.items()):
            info = spec["groups"][group]
            access, edge = self.sw[info["access"]], self.sw[info["edge"]]
            self.access[group] = access
            pool = []
            for j in range(1 + self.reserve):
                host = self.net.addHost(
                    self.instance.name(f"r{i}x{j}"),
                    ip=f"10.254.0.{i + 1}/8",
                    mac=f"02:ab:00:00:00:{i + 1:02x}",
                )
                self.join(host, edge)
                pool.append(host)
            self.services[group] = Service(i, edge, pool, [self.port(edge, h) for h in pool])
            for name in hosts:
                host_spec = self.topology[name]
                host = self.net.addHost(
                    self.instance.name(name), ip=host_spec["ip"] + "/8", mac=host_spec["mac"]
                )
                self.join(host, access)
                self.clients[name] = host
        self.atk_hosts = []
        for a, node in enumerate(spec["attacker"]["nodes"]):
            host = self.net.addHost(
                self.instance.name(f"k{a}"), ip=node["ip"] + "/8", mac=node["mac"]
            )
            self.join(host, self.sw[node["entry"]])
            self.atk_hosts.append(host)
        self.atk_by_name = {f"k{a}": h for a, h in enumerate(self.atk_hosts)}
        self.marca("montagem_nos_enlaces")
        self.net.build()
        self.marca("montagem_net_build")
        self.net.start()
        self.marca("montagem_net_start")
        for name in self.link_names:
            self.shape(name, self.bandwidth[name], verify_first=True)
        self.marca("montagem_banda_tc")
        self.attackers = {g: self.atk_hosts[0] for g in self.groups}       # representante p/ o step()
        self.attacker_ips = {g: self.atk_hosts[0].IP() for g in self.groups}
        self.all_attacker_ips = [h.IP() for h in self.atk_hosts]           # todos, p/ a contagem de pacotes
        for group, hosts in self.groups.items():
            svc, edge = self.services[group], self.services[group].edge
            for name in hosts:
                client = self.clients[name]
                client.setARP(svc.vip, svc.mac)
                for backend in svc.pool:
                    backend.setARP(client.IP(), client.MAC())
            for backend in svc.pool:
                backend.cmd("sysctl -w net.ipv4.tcp_syncookies=0")
                backend.cmd("sysctl -w net.ipv4.tcp_max_syn_backlog=64")
                backend.cmd("sysctl -w net.ipv4.tcp_synack_retries=10")
            svc.start()
            self.receivers.append(svc.pool[0].popen(["ITGRecv"], stdout=subprocess.DEVNULL))
            # padrão: o que não é TCP/80 (UDP, ICMP) vai só para a 1ª réplica; com defesas.replicas_todo_ip,
            # passa pelo mesmo balanceamento das réplicas (o grupo select do serviço)
            destino = (f"group:{svc.id}" if (getattr(self, "defesas", None) or {}).get("replicas_todo_ip")
                       else f"output:{svc.ports[0]}")
            of(edge, "add-flow", f"priority=90,ip,nw_dst={svc.vip},actions={destino}")
            self.route(group, 0)
        self.marca("montagem_servicos_arp_rotas")
        # atacante: rota fixa (árvore de caminhos mínimos a partir da entrada), fora da observação
        flows = []
        for a, node in enumerate(spec["attacker"]["nodes"]):
            host = self.atk_hosts[a]
            for group, path in node["paths"].items():
                svc = self.services[group]
                host.setARP(svc.vip, svc.mac)
                for backend in svc.pool:
                    backend.setARP(node["ip"], node["mac"])
                flows += forward_flows(path, node["ip"], svc.vip)
                flows += reverse_flows(path, node["ip"], f"k{a}")
        self.install(flows)
        self.marca("montagem_atacante")

    def _tc(self, name, mbps):
        return dict(bw=mbps, delay=f"{self.delay[name]}ms", max_queue_size=100)

    # -- fluxos -------------------------------------------------------------
    def _port(self, switch, out):
        node = self.sw[switch]
        if out.startswith("host:"):
            host = out[5:]
            target = self.atk_by_name[host] if host in self.atk_by_name else self.clients[host]
        else:
            target = self.sw[out]
        return self.port(node, target)

    def install(self, flows):
        """Instala os `Flow` em lote: um `ovs-ofctl add-flows` por switch."""
        by_switch = defaultdict(list)
        for flow in flows:
            by_switch[flow.switch].append(flow.ovs(self._port(flow.switch, flow.out)))
        for name, lines in by_switch.items():
            subprocess.run(
                ["ovs-ofctl", "-O", "OpenFlow13", "add-flows", self.sw[name].name, "-"],
                input="\n".join(lines) + "\n", text=True, check=True,
            )

    def route(self, group, index):
        """Põe o grupo no caminho candidato `index` (ida e volta, todos os clientes)."""
        path = self.candidates[group][index]
        vip = self.services[group].vip
        flows = []
        for name in self.groups[group]:
            flows += route_flows(path, self.clients[name].IP(), name, vip)
        self.install(flows)
        self.paths[group] = index

    # -- defesa por origem na entrada (v4; defesas.filtro_origem) -------------------------
    def entrada(self, ip):
        """(host, switch de entrada) de um IP de cliente ou de atacante; None se desconhecido."""
        for name, host in self.clients.items():
            if host.IP() == ip:
                grupo = next(g for g, hs in self.groups.items() if name in hs)
                return host, self.access[grupo]
        for a, node in enumerate(self.spec["attacker"]["nodes"]):
            if self.atk_hosts[a].IP() == ip:
                return self.atk_hosts[a], self.sw[node["entry"]]
        return None

    def filtrar_origem(self, group, ips):
        """Descarta, no switch de entrada de cada origem, o tráfego dela para o VIP do grupo (A)."""
        svc = self.services[group]
        cookie = f"0x{0xf0000 + svc.id:x}"
        for ip in ips:
            par = self.entrada(ip)
            if par:
                of(par[1], "add-flow", f"cookie={cookie},priority=200,ip,nw_src={ip},nw_dst={svc.vip},actions=drop")
        return cookie

    def desfiltrar(self, group, ips, cookie):
        for ip in ips:
            par = self.entrada(ip)
            if par:
                of(par[1], "del-flows", f"cookie={cookie}/-1")

    def limitar_origem(self, ips, mbps):
        """Limita a taxa de saída de cada origem na sua porta de acesso (B); devolve as interfaces."""
        feitas = []
        for ip in ips:
            par = self.entrada(ip)
            if par:
                intf = self.links[par[0], par[1]]
                par[0].cmd(f"tc qdisc replace dev {intf.name} root tbf rate {mbps}mbit burst 32kbit latency 50ms")
                feitas.append((par[0], intf.name))
        return feitas

    def deslimitar(self, feitas):
        for host, intf in feitas:
            host.cmd(f"tc qdisc del dev {intf} root")

    def path_links(self, group):
        from coord_seg_sla.experiments.topologies_v2 import path_links

        return path_links(self.candidates[group][self.paths[group]])

    # -- enlaces ------------------------------------------------------------
    def shape(self, name, mbps, verify_first=False):
        a, b = self.pair[name]
        for ends in [(a, b), (b, a)]:
            interface = self.links[ends]
            for attempt in range(3):
                if attempt or not verify_first:
                    interface.config(**self._tc(name, mbps))
                table = subprocess.run(
                    ["tc", "class", "show", "dev", interface.name],
                    capture_output=True, text=True, check=True,
                )
                match = re.search(
                    r"\bclass htb 5:1\b[^\n]*?\brate ([\d.]+)([KMG]?)bit\b", table.stdout
                )
                if match:
                    factor = {"": 1.0, "K": 1e3, "M": 1e6, "G": 1e9}[match[2]]
                    if abs(float(match[1]) * factor - mbps * 1e6) < 1000:
                        break
            else:
                raise RuntimeError(f"Banda de {mbps} Mbit/s não confirmada em {interface.name}")
        self.bandwidth[name] = mbps

    def _counters(self):
        out = {}
        for name, (a, b) in self.pair.items():
            interface = self.links[a, b].name
            base = Path("/sys/class/net") / interface / "statistics"
            out[name] = tuple(int((base / key).read_text()) for key in ("tx_bytes", "rx_bytes"))
        return out

    # -- medição e carga ----------------------------------------------------
    def flow_args(self, group):
        info = self.spec["groups"][group]
        return ["-C", str(info["load_pps"]), "-c", str(info["load_size"])]

    def sample(self, seconds):
        before = self._counters()
        samples = super().sample(seconds)
        after = self._counters()
        self.link_util = {
            name: max(after[name][k] - before[name][k] for k in (0, 1)) * 8
            / (seconds * self.bandwidth[name] * 1e6)
            for name in self.link_names
        }
        return samples

    def capture_ports(self):
        """(portas dos edges, portas dos clientes) para o dumpcap."""
        spec = self.spec
        edges = sorted({info["edge"] for info in spec["groups"].values()})
        edge_ports = []
        for edge in edges:
            for link in spec["links"]:
                if edge in (link["a"], link["b"]):
                    other = link["b"] if link["a"] == edge else link["a"]
                    edge_ports.append(self.links[self.sw[edge], self.sw[other]].name)
            for a, node in enumerate(spec["attacker"]["nodes"]):
                if node["entry"] == edge:
                    edge_ports.append(self.links[self.sw[edge], self.atk_hosts[a]].name)
        client_ports = [
            self.links[self.access[g], self.clients[h]].name
            for g, hosts in self.groups.items()
            for h in hosts
        ]
        return edge_ports, client_ports

    # -- ataque -------------------------------------------------------------
    def attack(self, victims, attack_type):
        """Inicia o ataque (um processo por alvo, todos a partir do atacante único)."""
        from coord_seg_sla import ROOT

        tools = str(ROOT / "coord_seg_sla/net/conn_flood.py")
        kind = attack_type.upper()
        body = self.instance.tmp / "post_body.dat"
        if kind == "POST":
            body.parent.mkdir(parents=True, exist_ok=True)
            body.write_text("x=" + "A" * 512)
        attacker = self.spec["attacker"]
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
                proc.wait()
