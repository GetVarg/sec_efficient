import fcntl
import json
import os
import re
import subprocess
import sys
from tempfile import TemporaryFile
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from mininet.net import Mininet
from mininet.node import OVSSwitch
from mininet.link import TCLink
from ..defenses_remtd import Service, PROBE, of


@contextmanager
def _build_lock():
    """Lock global: só uma instância sobe/derruba a rede por vez.

    O subir/derruba do Mininet mexe pesado no OVS compartilhado; dois builds
    simultâneos disputam o ``ovs-vswitchd`` e um dump de flows volta
    inconsistente ("Dump was interrupted"). Este flock bloqueante serializa
    apenas essas seções curtas — as fases longas de medição seguem em paralelo.
    """
    from coord_seg_sla import ROOT

    path = ROOT / "tmp" / "ovs-build.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()


class Fabric:
    """Topologia derivada do switch padrão de cada cliente nos arquivos do SMART."""

    def __init__(self, instance, topology, reserve):
        self.instance = instance
        self.topology = topology if isinstance(topology, dict) else json.loads(Path(topology).read_text())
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
        self.attackers = {}        # grupo -> host atacante
        self.attacker_ips = {}     # grupo -> IP do atacante
        self._floods = {}          # grupo -> processo de inundação em curso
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
            with _build_lock():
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
            self.join(path, self.edge, bw=10, max_queue_size=100)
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
            atk = self.net.addHost(
                self.instance.name(f"k{i}"),
                ip=f"10.253.0.{i + 1}/8",
                mac=f"02:ac:00:00:00:{i + 1:02x}",
            )
            self.join(atk, access)
            self.attackers[group] = atk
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

        # Atacantes: mesmas rotas de um cliente, mas fora de self.groups,
        # logo não entram na observação nem na medição. Ambiente isolado.
        for group in self.groups:
            atk = self.attackers[group]
            self.attacker_ips[group] = atk.IP()
            access, path = self.access[group], self.transit[group]
            for svc in self.services.values():
                atk.setARP(svc.vip, svc.mac)
                for backend in svc.pool:
                    backend.setARP(atk.IP(), atk.MAC())
            of(access, "add-flow",
               f"in_port={self.port(access, atk)},actions=output:{self.port(access, path)}")
            of(self.edge, "add-flow",
               f"priority=90,ip,nw_dst={atk.IP()},actions=output:{self.port(self.edge, path)}")
            edge_out = f"output:{self.port(self.edge, path)}"
            for sp in (8080, 8081):
                of(self.edge, "add-flow",
                   f"priority=120,tcp,tp_src={sp},nw_dst={atk.IP()},"
                   f"actions=mod_tp_src:80,{edge_out}")
            of(path, "add-flow",
               f"priority=120,in_port={self.port(path, self.edge)},ip,nw_dst={atk.IP()},"
               f"actions=output:{self.port(path, access)}")
            of(access, "add-flow",
               f"priority=120,ip,nw_dst={atk.IP()},actions=output:{self.port(access, atk)}")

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

    def flow_args(self, group):
        """Argumentos do D-ITG do fluxo legítimo do grupo (v1: 2 pacotes/s de 128 B)."""
        return ["-C", "2", "-c", "128"]

    def sample(self, seconds):
        procs = {}
        senders = []
        diagnostics = []
        try:
            for group, names in self.groups.items():
                sender = self.clients[names[0]]
                log = TemporaryFile()
                diagnostics.append(log)
                senders.append(
                    sender.popen(
                        [
                            "ITGSend",
                            "-a",
                            self.services[group].vip,
                            "-T",
                            "UDP",
                            *self.flow_args(group),
                            "-t",
                            str(max(1, int(1000 * seconds))),
                        ],
                        stdout=log, stderr=subprocess.STDOUT,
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
                output, _ = proc.communicate(timeout=seconds + 30)
                if proc.returncode:
                    raise RuntimeError(f"Sonda falhou para {name}")
                samples[name] = json.loads(output)
            for index, (group, sender, log) in enumerate(zip(self.groups, senders, diagnostics)):
                try:
                    code = sender.wait(timeout=30)
                except subprocess.TimeoutExpired as exc:
                    code, cause = None, exc
                else:
                    cause = None
                if code == 0:
                    continue
                # Os receptores são iniciados na mesma ordem dos grupos.
                receiver = self.receivers[index]
                receiver_code = receiver.poll()
                offset = max(0, os.fstat(log.fileno()).st_size - 4096)
                output = os.pread(log.fileno(), 4096, offset).decode(errors="replace").strip()
                status = "timeout de 30 s" if code is None else f"saída {code}"
                raise RuntimeError(
                    f"ITGSend: {status}; grupo={group}, VIP={self.services[group].vip}, "
                    f"pid={sender.pid}; ITGRecv pid={receiver.pid}, "
                    f"estado={'vivo' if receiver_code is None else receiver_code}; "
                    f"saída do emissor: {output or '(vazia)'}"
                ) from cause
            return samples
        finally:
            for proc in list(procs.values()) + senders:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
            for log in diagnostics:
                log.close()

    # os 7 tipos do SMART, realizados com ferramentas nativas (nao MHDDoS).
    # Parametros de intensidade sao provisorios; ver docs/ATAQUES.md.
    ATTACK_TYPES = ("ICMP", "SYN", "TCP", "UDP", "HTTP", "POST", "STRESS")

    def attack(self, victims, attack_type):
        """Inicia o ataque aos servicos em `victims` com ferramentas nativas.

        Suporta os 7 tipos do SMART (ICMP, SYN, TCP, UDP, HTTP, POST, STRESS).
        ICMP/SYN/UDP sao volumetricos (L3/L4); TCP e exaustao de conexao (modelo
        do RE-MTD); HTTP/POST/STRESS sao floods de aplicacao (L7). Rede isolada.
        """
        from coord_seg_sla import ROOT

        conn_tool = str(ROOT / "coord_seg_sla/net/conn_flood.py")
        kind = attack_type.upper()
        if kind not in self.ATTACK_TYPES:
            raise ValueError(f"Tipos suportados: {', '.join(self.ATTACK_TYPES)}")
        for group in victims:
            proc = self._floods.get(group)
            if proc is not None and proc.poll() is None:
                continue
            self._floods.pop(group, None)
            atk, vip = self.attackers[group], self.services[group].vip
            if kind == "ICMP":
                cmd = ["ping", "-s", "1400", "-i", "0.001", "-q", vip]
            elif kind == "SYN":
                cmd = ["hping3", "-S", "-p", "80", "-i", "u2000", "-q", vip]
            elif kind == "UDP":
                cmd = ["hping3", "--udp", "-p", "80", "-d", "1400", "-i", "u1000", vip]
            elif kind == "TCP":
                cmd = [sys.executable, conn_tool, vip, "80", "200"]
            elif kind == "POST":
                body = self.instance.tmp / "post_body.dat"
                body.parent.mkdir(parents=True, exist_ok=True)
                body.write_text("x=" + "A" * 512)
                # -n alto: sem ele o ab para em 50000 requisições e o ataque morre
                # no meio da fase (ver docs/ATAQUES.md). Com -n grande, manda -t 300.
                cmd = ["ab", "-q", "-n", "1000000", "-c", "100", "-p", str(body),
                       "-T", "application/x-www-form-urlencoded", f"http://{vip}/"]
            elif kind == "STRESS":
                cmd = ["ab", "-q", "-n", "1000000", "-c", "200", f"http://{vip}/"]
            else:  # HTTP
                cmd = ["ab", "-q", "-n", "1000000", "-c", "100", f"http://{vip}/"]
            self._floods[group] = atk.popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )

    def stop_attack(self, victims=None):
        """Para a inundação dos grupos indicados (ou de todos)."""
        alvos = list(self._floods) if victims is None else list(victims)
        for group in alvos:
            proc = self._floods.pop(group, None)
            if proc and proc.poll() is None:
                proc.kill()
                proc.wait()

    def __exit__(self, *args):
        try:
            self.stop_attack()
            for proc in self.receivers:
                proc.kill()
                proc.wait()
            for svc in self.services.values():
                svc.stop(svc.processes)
        finally:
            try:
                with _build_lock():
                    self.net.stop()
            finally:
                self.lock.close()
