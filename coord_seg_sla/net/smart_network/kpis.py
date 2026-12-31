import importlib.util
import time
from functools import lru_cache
from scapy.all import rdpcap, IP
from coord_seg_sla import ROOT


TEMPOS = {}   # segundos da última chamada de read_kpis, por parte (só registro)


@lru_cache()
def calculator():
    path = ROOT / "external/SMART/reinforcement/NetMetricsCalculator.py"
    spec = importlib.util.spec_from_file_location("smart_metrics", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_kpis(edge_capture, client_capture, endpoints, duration):
    """Alimenta o calculador original com carimbos em ms dos dois pontos de captura."""
    t0 = time.monotonic()
    packets = sorted(
        list(rdpcap(str(edge_capture))) + list(rdpcap(str(client_capture))),
        key=lambda p: p.time,
    )
    TEMPOS.clear()
    TEMPOS["leitura_pcap"] = round(time.monotonic() - t0, 3)
    TEMPOS["pacotes"] = len(packets)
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
    TEMPOS["separar_por_ip"] = round(time.monotonic() - t0 - TEMPOS["leitura_pcap"], 3)
    return calcular(endpoints, by_ip, duration)


def calcular(endpoints, by_ip, duration):
    """Latência, jitter e vazão de cada cliente pela calculadora original do SMART (registra o tempo)."""
    result = {}
    calc = calculator()
    t_lat = t_jit = t_vaz = 0.0
    for name, (ip, vip) in endpoints.items():
        batch = by_ip[ip]
        a = time.monotonic()
        lat = calc.calculate_latency(batch, ip, vip, 80)
        b = time.monotonic()
        jit = calc.calculate_jitter(batch, ip, vip, 80)
        c = time.monotonic()
        vaz = calc.calculate_throughput(batch, ip, vip, 80, duration)
        d = time.monotonic()
        t_lat, t_jit, t_vaz = t_lat + b - a, t_jit + c - b, t_vaz + d - c
        result[name] = dict(latency_s=lat, jitter_s=jit, throughput_bps=vaz)
    TEMPOS.update(latencia_pcap=round(t_lat, 3), jitter_pcap=round(t_jit, 3), vazao_pcap=round(t_vaz, 3))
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