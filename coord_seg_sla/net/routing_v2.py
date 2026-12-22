"""Plano de roteamento do v2 em Python puro: fluxos OpenFlow por salto + simulador.

O `FabricV2` só traduz estes `Flow` em `ovs-ofctl add-flows`. Separar o plano
permite testar sem Mininet que cada caminho candidato (e o atacante) entrega
os pacotes ida e volta, sem laços. Isso valida a LÓGICA de roteamento; o
comportamento do OVS em si só se confirma na máquina de coleta (smoke_v2).
"""

from dataclasses import dataclass

FORWARD_PRIORITY = 100
REPLY_PRIORITY = 90
HOP_PORTS = (8080, 8081)       # portas de port hopping reescritas para 80 na volta


@dataclass(frozen=True)
class Flow:
    switch: str
    out: str                    # nome do próximo switch ou "host:<nome>"
    src: str = None
    dst: str = None
    sport: int = None           # tcp tp_src (resposta do serviço em porta saltada)
    rewrite: bool = False       # mod_tp_src:80 antes de sair
    prio: int = FORWARD_PRIORITY

    def ovs(self, port):
        parts = [f"priority={self.prio}", "tcp" if self.sport else "ip"]
        if self.src:
            parts.append(f"nw_src={self.src}")
        if self.dst:
            parts.append(f"nw_dst={self.dst}")
        if self.sport:
            parts.append(f"tp_src={self.sport}")
        action = f"output:{port}"
        if self.rewrite:
            action = "mod_tp_src:80," + action
        return ",".join(parts) + f",actions={action}"


def forward_flows(path, src_ip, vip):
    """Ida: do switch de entrada até o edge (o último salto é do Service)."""
    return [Flow(path[i], path[i + 1], src=src_ip, dst=vip) for i in range(len(path) - 1)]


def reverse_flows(path, dst_ip, dst_host):
    """Volta: do edge até o switch onde `dst_host` está ligado (com reescrita de porta no edge)."""
    flows = []
    for i in range(len(path) - 1, -1, -1):
        out = f"host:{dst_host}" if i == 0 else path[i - 1]
        if i == len(path) - 1:
            flows.append(Flow(path[i], out, dst=dst_ip, prio=REPLY_PRIORITY))
            flows += [Flow(path[i], out, dst=dst_ip, sport=p, rewrite=True, prio=120)
                      for p in HOP_PORTS]
        else:
            flows.append(Flow(path[i], out, dst=dst_ip))
    return flows


def route_flows(path, src_ip, host, vip):
    return forward_flows(path, src_ip, vip) + reverse_flows(path, src_ip, host)


def simulate(flows, start, packet, services, limit=32):
    """Segue um pacote pelos fluxos. `packet`: dict(src, dst, sport).

    `services`: {switch: {vip, ...}} — pacote para um VIP chegando ao switch que
    o hospeda é entregue ao serviço. Devolve ("service", switch) ou ("host", nome);
    levanta se não casar nenhum fluxo ou se entrar em laço.
    """
    node, seen = start, set()
    packet = dict(packet)
    for _ in range(limit):
        if packet["dst"] in services.get(node, ()):
            return "service", node
        if (node, packet["src"], packet["dst"], packet.get("sport")) in seen:
            raise RuntimeError(f"Laço de roteamento em {node}")
        seen.add((node, packet["src"], packet["dst"], packet.get("sport")))
        matching = [
            f for f in flows
            if f.switch == node
            and (f.src is None or f.src == packet["src"])
            and (f.dst is None or f.dst == packet["dst"])
            and (f.sport is None or f.sport == packet.get("sport"))
        ]
        if not matching:
            raise RuntimeError(f"Sem fluxo em {node} para {packet}")
        best = max(matching, key=lambda f: f.prio)
        if best.rewrite:
            packet["sport"] = 80
        if best.out.startswith("host:"):
            return "host", best.out[5:]
        node = best.out
    raise RuntimeError("Limite de saltos excedido")
