import fcntl
import json
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from mininet.net import Mininet
from mininet.node import OVSSwitch
from mininet.link import TCLink
from ..defenses_remtd import Service, PROBE, of


class Fabric:
    """Topologia derivada do switch padrão de cada cliente nos arquivos do SMART."""

    def __init__(self, instance, topology, reserve):
        self.instance = instance
        self.topology = json.loads(Path(topology).read_text())
        groups = defaultdict(list)
        for host, spec in self.topology.items():
            groups[spec["default_path_switch"]].append(host)
        self.groups = dict(sorted(groups.items()))
        if not self.groups or type(reserve) is not int or reserve < 0:
            raise ValueError("Topologia vazia ou número de reservas inválido")
        self.reserve = reserve
        self.paths = {g: g for g in self.groups}
        self.bandwidth = {g: 10.0 for g in self.groups}
        self.services, self.clients, self.access, self.transit = {}, {}, {}, {}
        self.links = {}
        self.receivers = []
        self.net = Mininet(
            controller=None,
            switch=OVSSwitch,
            link=TCLink,
            build=False,
            autoSetMacs=False,
            autoStaticArp=False,
        )

    def switch(self, name):
        return self.net.addSwitch(
            self.instance.name(name),
            dpid=f"{len(self.net.switches) + 1:016x}",
            protocols="OpenFlow13",
            failMode="secure",
        )

    def join(self, a, b, **kwargs):
        prefix = f"w{self.instance.worker_id}_l{len(self.links) // 2}"
        link = self.net.addLink(
            a, b, intfName1=prefix + "a", intfName2=prefix + "b", **kwargs
        )
        self.links[a, b] = link.intf1
        self.links[b, a] = link.intf2

    def port(self, a, b):
        return a.ports[self.links[a, b]]

    def __enter__(self):
        self.instance.tmp.mkdir(parents=True, exist_ok=True)
        self.lock = (self.instance.tmp / "worker.lock").open("a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            self.lock.close()
            raise
        try:
            self.build()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def build(self):
        self.edge = self.switch("edge")
        for i, (group, hosts) in enumerate(self.groups.items()):
            access, path = self.switch(f"a{i}"), self.switch(f"p{i}")
            self.access[group], self.transit[group] = access, path
            self.join(path, self.edge, bw=10)
            pool = []
            for j in range(1 + self.reserve):
                host = self.net.addHost(
                    self.instance.name(f"r{i}x{j}"),
                    ip=f"10.254.0.{i + 1}/8",
                    mac=f"02:ab:00:00:00:{i + 1:02x}",
                )
                self.join(host, self.edge)
                pool.append(host)
            svc = Service(i, self.edge, pool, [self.port(self.edge, h) for h in pool])
            self.services[group] = svc
            for name in hosts:
                spec = self.topology[name]
                host = self.net.addHost(
                    self.instance.name(name), ip=spec["ip"] + "/8", mac=spec["mac"]
                )
                self.join(host, access)
                self.clients[name] = host
        for access in self.access.values():
            for path in self.transit.values():
                self.join(access, path)
        self.net.build()
        self.net.start()
        for group in self.groups:
            self.shape(group, self.bandwidth[group], verify_first=True)
        for group, hosts in self.groups.items():
            svc = self.services[group]
            access = self.access[group]
            for name in hosts:
                client = self.clients[name]
                client.setARP(svc.vip, svc.mac)
                for backend in svc.pool:
                    backend.setARP(client.IP(), client.MAC())
                of(
                    access,
                    "add-flow",
                    f"priority=120,ip,nw_dst={client.IP()},actions=output:{self.port(access, client)}",
                )
            svc.start()
            self.receivers.append(
                svc.pool[0].popen(["ITGRecv"], stdout=subprocess.DEVNULL)
            )
            of(
                self.edge,
                "add-flow",
                f"priority=90,ip,nw_dst={svc.vip},actions=output:{svc.ports[0]}",
            )
            self.route(group, group)
        for path in self.transit.values():
            for group, access in self.access.items():
                of(
                    path,
                    "add-flow",
                    f"in_port={self.port(path, access)},actions=output:{self.port(path, self.edge)}",
                )
                for name in self.groups[group]:
                    ip = self.clients[name].IP()
                    of(
                        path,
                        "add-flow",
                        f"priority=120,in_port={self.port(path, self.edge)},ip,nw_dst={ip},"
                        f"actions=output:{self.port(path, access)}",
                    )

    def route(self, group, target):
        access, path = self.access[group], self.transit[target]
        for name in self.groups[group]:
            client = self.clients[name]
            of(
                access,
                "add-flow",
                f"in_port={self.port(access, client)},actions=output:{self.port(access, path)}",
            )
            output = f"output:{self.port(self.edge, path)}"
            of(
                self.edge,
                "add-flow",
                f"priority=90,ip,nw_dst={client.IP()},actions={output}",
            )
            for port in (8080, 8081):
                of(
                    self.edge,
                    "add-flow",
                    f"priority=120,tcp,tp_src={port},nw_dst={client.IP()},"
                    f"actions=mod_tp_src:80,{output}",
                )
        self.paths[group] = target

    def shape(self, group, mbps, verify_first=False):
        path = self.transit[group]
        for ends in [(path, self.edge), (self.edge, path)]:
            interface = self.links[ends]
            for attempt in range(3):
                if attempt or not verify_first:
                    interface.config(bw=mbps)
                table = subprocess.run(
                    ["tc", "class", "show", "dev", interface.name],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                match = re.search(
                    r"\bclass htb 5:1\b[^\n]*?\brate ([\d.]+)([KMG]?)bit\b",
                    table.stdout,
                )
                if match:
                    factor = {"": 1.0, "K": 1e3, "M": 1e6, "G": 1e9}[match[2]]
                    if abs(float(match[1]) * factor - mbps * 1e6) < 1000:
                        break
            else:
                raise RuntimeError(
                    f"Banda de {mbps} Mbit/s não confirmada em {interface.name}"
                )
        self.bandwidth[group] = mbps

    def endpoints(self):
        return {
            h: (self.clients[h].IP(), self.services[g].vip)
            for g, hosts in self.groups.items()
            for h in hosts
        }

    def sample(self, seconds):
        procs = {}
        senders = []
        try:
            for group, names in self.groups.items():
                sender = self.clients[names[0]]
                senders.append(
                    sender.popen(
                        [
                            "ITGSend",
                            "-a",
                            self.services[group].vip,
                            "-T",
                            "UDP",
                            "-C",
                            "2",
                            "-c",
                            "128",
                            "-t",
                            str(max(1, int(1000 * seconds))),
                        ],
                        stdout=subprocess.DEVNULL,
                    )
                )
                for name in names:
                    procs[name] = self.clients[name].popen(
                        [
                            sys.executable,
                            PROBE,
                            "client",
                            self.services[group].vip,
                            str(seconds),
                        ],
                        stdout=subprocess.PIPE,
                    )
            samples = {}
            for name, proc in procs.items():
                output, _ = proc.communicate(timeout=seconds + 10)
                if proc.returncode:
                    raise RuntimeError(f"Sonda falhou para {name}")
                samples[name] = json.loads(output)
            for sender in senders:
                if sender.wait(timeout=10):
                    raise RuntimeError("Fluxo legítimo D-ITG interrompido")
            return samples
        finally:
            for proc in list(procs.values()) + senders:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

    def __exit__(self, *args):
        try:
            for proc in self.receivers:
                proc.kill()
                proc.wait()
            for svc in self.services.values():
                svc.stop(svc.processes)
        finally:
            try:
                self.net.stop()
            finally:
                self.lock.close()
