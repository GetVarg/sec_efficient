import importlib.util
from functools import lru_cache
from scapy.all import rdpcap, IP
from coord_seg_sla import ROOT


@lru_cache()
def calculator():
    path = ROOT / "external/SMART/reinforcement/NetMetricsCalculator.py"
    spec = importlib.util.spec_from_file_location("smart_metrics", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_kpis(edge_capture, client_capture, endpoints, duration):
    """Alimenta o calculador original com carimbos em ms dos dois pontos de captura."""
    packets = sorted(
        list(rdpcap(str(edge_capture))) + list(rdpcap(str(client_capture))),
        key=lambda p: p.time,
    )
    if not packets:
        raise ValueError("Captura sem pacotes para medir")
    origin = packets[0].time
    by_ip = {ip: [] for ip, _ in endpoints.values()}
    for packet in packets:
        packet.time = float((packet.time - origin) * 1000)
        if IP in packet:
            for ip in (packet[IP].src, packet[IP].dst):
                if ip in by_ip:
                    by_ip[ip].append(packet)
    result = {}
    calc = calculator()
    for name, (ip, vip) in endpoints.items():
        batch = by_ip[ip]
        result[name] = dict(
            latency_s=calc.calculate_latency(batch, ip, vip, 80),
            jitter_s=calc.calculate_jitter(batch, ip, vip, 80),
            throughput_bps=calc.calculate_throughput(batch, ip, vip, 80, duration),
        )
    return result

def count_from(pcap_path, ips):
    """Conta pacotes IP de origem em `ips` numa captura (para contenção)."""
    counts = {ip: 0 for ip in ips}
    if not counts:
        return counts
    for packet in rdpcap(str(pcap_path)):
        if IP in packet and packet[IP].src in counts:
            counts[packet[IP].src] += 1
    return counts