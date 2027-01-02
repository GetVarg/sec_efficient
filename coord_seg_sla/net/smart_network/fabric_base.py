import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
from tempfile import TemporaryFile
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from mininet.net import Mininet
from mininet.node import OVSSwitch
from mininet.link import TCLink
from ..defenses_remtd import Service, PROBE, of
from ..probe import ler_log, pendentes, resumir_janela

PROBE_MODES = ("spawn", "persistent")
TRAFFIC_MODES = ("window", "continuous")
TRAFFIC_MAX_MS = 3_600_000   # tráfego contínuo: 1 h (o episódio é encerrado bem antes)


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
        self.tempos = {}           # segundos gastos em cada etapa de montagem/desmontagem (só registro)
        self._t = None
        self.net = Mininet(
            controller=None,
            switch=OVSSwitch,
            link=TCLink,
            build=False,
            autoSetMacs=False,
            autoStaticArp=False,
        )

    def switch(self, name):
        extra = {"batch": True} if getattr(self, "ovs_batch", False) else {}
        return self.net.addSwitch(
            self.instance.name(name),
            dpid=f"{len(self.net.switches) + 1:016x}",
            protocols="OpenFlow13",
            failMode="secure",
            **extra,   # ovs_batch: o Mininet cria/apaga os switches em comandos ovs-vsctl agrupados (mesma rede)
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

    def marca(self, nome):
        """Registra o tempo desde a marca anterior em `tempos[nome]` (não muda nada na rede)."""
        agora = time.monotonic()
        if self._t is not None:
            self.tempos[nome] = round(self.tempos.get(nome, 0.0) + agora - self._t, 3)
        self._t = agora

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
                self._t = time.monotonic()
                self.build()
                self.marca("montagem_resto")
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

    # "spawn" (padrão, como sempre foi): um processo de sonda por host a CADA janela.
    # "persistent": um processo por host no episódio inteiro, ligado só durante as janelas —
    # mesmo padrão de pedidos, sem abrir dezenas de processos a cada 2,5 s (ver probe.stream).
    probe_mode = "spawn"

    def _ctl(self, name, texto):
        """Escreve o arquivo de controle da sonda de forma atômica (nunca é lido pela metade)."""
        alvo = self._probe_dir / f"{name}.ctl"
        tmp = alvo.with_suffix(".tmp")
        tmp.write_text(texto, encoding="utf8")
        os.replace(tmp, alvo)

    def _start_persistent_probes(self, prazo=30.0):
        if getattr(self, "_probe_procs", None) is not None:
            return
        d = Path(self.instance.tmp) / f"sondas-{os.getpid()}-{id(self)}"
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
        self._probe_dir, self._probe_procs = d, {}
        for names in self.groups.values():
            for name in names:
                self._ctl(name, "")
                (d / f"{name}.log").write_text("", encoding="utf8")
                self._probe_procs[name] = self.clients[name].popen(
                    [sys.executable, PROBE, "stream", str(d / f"{name}.ctl"), str(d / f"{name}.log")],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
        # espera todas subirem ANTES da primeira janela (o custo de abrir fica fora da medição)
        limite = time.monotonic() + prazo
        while True:
            prontas = [n for n in self._probe_procs
                       if '"ready"' in (d / f"{n}.log").read_text(encoding="utf8")]
            if len(prontas) == len(self._probe_procs):
                return
            mortas = [n for n, p in self._probe_procs.items() if p.poll() is not None]
            if mortas or time.monotonic() > limite:
                raise RuntimeError(f"Sondas contínuas não subiram: {mortas or 'timeout'}")
            time.sleep(0.05)

    def _stop_persistent_probes(self):
        procs = getattr(self, "_probe_procs", None)
        if not procs:
            return
        for name in procs:
            (self._probe_dir / f"{name}.ctl").unlink(missing_ok=True)   # a sonda sai sozinha
        for proc in procs.values():
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        shutil.rmtree(self._probe_dir, ignore_errors=True)
        self._probe_procs = None

    def _sample_persistent(self, seconds, folga=3.0):
        self._start_persistent_probes()
        vip = {name: self.services[g].vip for g, names in self.groups.items() for name in names}
        t0 = time.monotonic()
        t0_relogio = time.time()               # o mesmo instante no relógio dos carimbos dos pacotes
        self.janela_relogio = (t0_relogio, t0_relogio + seconds)
        self.janela_mono = t0
        for name, ip in vip.items():
            self._ctl(name, ip)
        time.sleep(max(0.0, t0 + seconds - time.monotonic()))
        t1 = t0 + seconds
        for name in vip:
            self._ctl(name, "")
        # pedidos começados na janela terminam (≤ timeout de 2 s), como na sonda por janela
        limite = time.monotonic() + folga
        while True:
            logs = {n: ler_log((self._probe_dir / f"{n}.log").read_text(encoding="utf8")) for n in vip}
            if all(not pendentes(*logs[n], t0, t1) for n in vip) or time.monotonic() > limite:
                break
            time.sleep(0.05)
        mortas = [n for n, p in self._probe_procs.items() if p.poll() is not None]
        if mortas:
            raise RuntimeError(f"Sonda contínua morreu: {mortas}")
        return {n: resumir_janela(*logs[n], t0, t1, seconds) for n in vip}

    # "window" (padrão, como sempre foi): o ITGSend do tráfego legítimo é aberto e fechado a cada
    # janela — cada janela começa com a rede vazia. "continuous": um ITGSend por grupo no episódio
    # inteiro, aquecido antes da primeira medição (a rua não é esvaziada entre as medições).
    traffic_mode = "window"
    traffic_warmup_s = 2.5

    def _itgsend(self, group, millis, log):
        names = self.groups[group]
        return self.clients[names[0]].popen(
            ["ITGSend", "-a", self.services[group].vip, "-T", "UDP", *self.flow_args(group),
             "-t", str(max(1, int(millis)))],
            stdout=log, stderr=subprocess.STDOUT,
        )

    def _start_continuous_traffic(self):
        if getattr(self, "_traffic", None) is not None:
            return
        self._traffic = {}
        for group in self.groups:
            log = TemporaryFile()
            self._traffic[group] = (self._itgsend(group, TRAFFIC_MAX_MS, log), log)
        time.sleep(self.traffic_warmup_s)   # aquecimento fora da medição

    def _check_continuous_traffic(self):
        for group, (proc, log) in self._traffic.items():
            if proc.poll() is not None:
                offset = max(0, os.fstat(log.fileno()).st_size - 4096)
                saida = os.pread(log.fileno(), 4096, offset).decode(errors="replace").strip()
                raise RuntimeError(f"ITGSend contínuo parou (grupo={group}, saída {proc.returncode}): "
                                   f"{saida or '(vazia)'}")

    def _stop_continuous_traffic(self):
        trafego = getattr(self, "_traffic", None)
        if not trafego:
            return
        for proc, log in trafego.values():
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            log.close()
        self._traffic = None

    def sample(self, seconds):
        if self.probe_mode not in PROBE_MODES:
            raise ValueError(f"probe_mode deve ser um de {PROBE_MODES}")
        if self.traffic_mode not in TRAFFIC_MODES:
            raise ValueError(f"traffic_mode deve ser um de {TRAFFIC_MODES}")
        persistent = self.probe_mode == "persistent"
        continuous = self.traffic_mode == "continuous"
        if continuous:
            self._start_continuous_traffic()
        procs = {}
        senders = []
        diagnostics = []
        try:
            for group, names in self.groups.items():
                if not continuous:
                    log = TemporaryFile()
                    diagnostics.append(log)
                    senders.append(self._itgsend(group, 1000 * seconds, log))
                for name in ([] if persistent else names):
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
            samples = self._sample_persistent(seconds) if persistent else {}
            if continuous:
                self._check_continuous_traffic()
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
        self._t = time.monotonic()
        try:
            self._stop_persistent_probes()
            self._stop_continuous_traffic()
            self.stop_attack()
            for proc in self.receivers:
                proc.kill()
                proc.wait()
            for svc in self.services.values():
                if hasattr(svc, "concluir_subida"):
                    svc.concluir_subida(cancelar=True)   # não deixa servidor subindo depois da desmontagem
                svc.stop(svc.processes)
            self.marca("desmontagem_processos")
        finally:
            try:
                with _build_lock():
                    self.net.stop()
                self.marca("desmontagem_net_stop")
            finally:
                self.lock.close()
