import select
import subprocess
import sys
import threading
from pathlib import Path

PROBE = str(Path(__file__).with_name("probe.py"))


def of(switch, command, argument):
    subprocess.run(
        ["ovs-ofctl", "-O", "OpenFlow13", command, switch.name, argument], check=True
    )


class Service:
    """Servidores em namespaces distintos atendem ao mesmo endereço virtual."""

    def __init__(self, index, edge, pool, ports):
        self.id = index + 1
        self.vip = f"10.254.0.{self.id}"
        self.mac = f"02:ab:00:00:00:{self.id:02x}"
        self.edge, self.pool, self.ports = edge, pool, ports
        self.active, self.port = 1, 8080
        self.restrito = False
        self.processes = []
        self.reinicio_s = 0.0        # v4 (PLANO §16): tempo fora do ar ao reiniciar (port_hopping); 0 = instantâneo
        self._subida = None          # subida pendente dos servidores novos (threading.Timer)

    def listen(self, port):
        started = []
        try:
            for host in self.pool:
                proc = host.popen(
                    [sys.executable, PROBE, "server", self.vip, str(port), host.name],
                    stdout=subprocess.PIPE,
                )
                started.append(proc)
                if (
                    not select.select([proc.stdout], [], [], 30)[0]
                    or proc.stdout.readline().strip() != b"pronto"
                ):
                    raise RuntimeError("Servidor indisponível")
        except BaseException:
            self.stop(started)
            raise
        return started

    @staticmethod
    def stop(processes):
        for proc in processes:
            proc.terminate()
            proc.wait(timeout=5)

    def configure(self, initial=False):
        buckets = ",".join(f"bucket=output:{p}" for p in self.ports[: self.active])
        of(
            self.edge,
            "add-group" if initial else "mod-group",
            f"group_id={self.id},type=select,{buckets}",
        )
        of(
            self.edge,
            "add-flow",
            f"priority=150,tcp,nw_dst={self.vip},tp_dst=80,"
            f"actions=mod_tp_dst:{self.port},group:{self.id}",
        )

    def start(self):
        self.processes = self.listen(self.port)
        self.configure(initial=True)

    def set_port(self, port):
        if self.reinicio_s > 0:
            return self._reiniciar_com_pausa(port)
        new = self.listen(port)
        old_port = self.port
        try:
            self.port = port
            self.configure()
        except BaseException:
            self.port = old_port
            self.stop(new)
            raise
        old, self.processes = self.processes, new
        self.stop(old)

    def _reiniciar_com_pausa(self, port):
        """Reinício realista: derruba os servidores, aponta a borda para a porta nova e só sobe os servidores
        novos `reinicio_s` segundos depois, sem travar o passo (o serviço fica fora do ar nesse intervalo e o
        dano aparece no SLA medido). Um reinício pendente é concluído antes de começar outro."""
        self.concluir_subida()
        old_port, old = self.port, self.processes
        self.processes = []
        self.stop(old)
        try:
            self.port = port
            self.configure()
        except BaseException:
            self.port = old_port
            raise

        def subir():
            for tentativa in (1, 2):
                try:
                    self.processes = self.listen(port)
                    return
                except Exception as erro:       # fica no log do run: o serviço continuaria fora do ar
                    print(f"AVISO reinício do serviço {self.vip}: subida falhou (tentativa {tentativa}/2): {erro}",
                          file=sys.stderr, flush=True)
        self._subida = threading.Timer(self.reinicio_s, subir)
        self._subida.daemon = True
        self._subida.start()

    def concluir_subida(self, cancelar=False):
        """Espera a subida pendente terminar (antes de outro reinício). Com cancelar=True (desmontagem), se
        ela ainda não começou, não sobe mais nada."""
        if self._subida is not None:
            if cancelar:
                self._subida.cancel()
            self._subida.join(timeout=self.reinicio_s + 35)
            self._subida = None

    def set_replicas(self, count):
        old = self.active
        self.active = min(len(self.pool), max(1, count))
        try:
            self.configure()
        except BaseException:
            self.active = old
            raise

    # -- port_remap: port hopping "de verdade" (ação própria; defesas.port_remap) --------------------
    # A porta pública muda e só os clientes legítimos do grupo (conhecidos da operadora) são levados a
    # ela; o que continua chegando na porta antiga (o atacante, que não sabe a nova) é descartado.
    # Emulação: na borda, os clientes do grupo passam (prioridade 160) e o resto do TCP para o VIP na
    # porta 80 cai (155). UDP/ICMP não são afetados (não dependem de porta de serviço TCP).
    @property
    def cookie(self):
        return f"0x{0xd0000 + self.id:x}"

    def restringir(self, client_ips):
        flows = [f"cookie={self.cookie},priority=160,tcp,nw_src={ip},nw_dst={self.vip},tp_dst=80,"
                 f"actions=mod_tp_dst:{self.port},group:{self.id}" for ip in client_ips]
        flows.append(f"cookie={self.cookie},priority=155,tcp,nw_dst={self.vip},tp_dst=80,actions=drop")
        for flow in flows:
            of(self.edge, "add-flow", flow)
        self.restrito = True

    def liberar(self):
        of(self.edge, "del-flows", f"cookie={self.cookie}/-1")
        self.restrito = False

    def apply(self, name):
        if name == "port_hopping":
            self.set_port(8081 if self.port == 8080 else 8080)
        else:
            change = {
                "replica_increase": 1,
                "replica_expand": 2,
                "replica_decrease": -1,
                "replica_shrink": -2,
            }[name]
            self.set_replicas(self.active + change)
