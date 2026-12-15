"""Mede a taxa real de um ataque num pcap, pra calibrar o limiar de detecção.

Diagnóstico de por que os floods L7 (HTTP/POST/STRESS) subdetectam: a regra do
Snort exige 30 GET/s (ou 50 SYN/s) de uma origem numa janela de 1s. Este script
conta, por segundo, quantos SYN e quantos GET de fato chegam ao servidor — e
compara com o limiar. Se o pico fica abaixo do limiar, o ataque é fraco demais
para os enlaces de 10 Mbit/s (calibração), não é falha da regra.

Uso:  python -m scripts.count_attack_rate <pcap> [--port 80] [--window 1.0]
"""

import argparse
import statistics
from collections import defaultdict
from pathlib import Path

from scapy.all import rdpcap, TCP, IP, Raw

LIMIAR_GET = 30   # detection_filter da regra 1000004 (GET), por origem, em 1s
LIMIAR_SYN = 50   # detection_filter da regra 1000003 (SYN), por origem, em 1s


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pcap", type=Path)
    ap.add_argument("--port", type=int, default=80, help="porta do servidor (padrão 80)")
    ap.add_argument("--window", type=float, default=1.0,
                    help="tamanho do bin em s (padrão 1.0 = granularidade do detection_filter)")
    args = ap.parse_args()

    pkts = rdpcap(str(args.pcap))
    if not pkts:
        print("pcap vazio")
        return
    t0 = float(pkts[0].time)

    # bins por janela; conta por ORIGEM (o detection_filter é track by_src)
    bins = defaultdict(lambda: defaultdict(lambda: {"syn": 0, "get": 0, "pkts": 0}))
    for p in pkts:
        if TCP not in p or IP not in p:
            continue
        tcp = p[TCP]
        if int(tcp.dport) != args.port:   # só o tráfego indo PARA o servidor
            continue
        w = int((float(p.time) - t0) // args.window)
        src = p[IP].src
        b = bins[w][src]
        b["pkts"] += 1
        syn = bool(int(tcp.flags) & 0x02) and not bool(int(tcp.flags) & 0x10)
        if syn:
            b["syn"] += 1
        if Raw in p and bytes(p[Raw].load)[:4] == b"GET ":   # GET no início do segmento (o que a regra depth 4 vê)
            b["get"] += 1

    # agrega por janela, pegando a origem mais intensa de cada (o atacante)
    print(f"janela={args.window}s | porta={args.port} | pico por origem em cada bin:\n")
    print(f"{'t(s)':>6} {'origem':>15} {'SYN/s':>7} {'GET/s':>7} {'pkts':>7}")
    syns, gets = [], []
    for w in sorted(bins):
        src = max(bins[w], key=lambda s: bins[w][s]["pkts"])
        b = bins[w][src]
        taxa_syn = b["syn"] / args.window
        taxa_get = b["get"] / args.window
        syns.append(taxa_syn)
        gets.append(taxa_get)
        print(f"{w*args.window:6.1f} {src:>15} {taxa_syn:7.0f} {taxa_get:7.0f} {b['pkts']:7d}")

    print()
    if syns:
        print(f"SYN/s  -> pico {max(syns):.0f} | mediana {statistics.median(syns):.0f} "
              f"| limiar {LIMIAR_SYN}  -> {'DISPARA' if max(syns) >= LIMIAR_SYN else 'abaixo'}")
    if gets:
        print(f"GET/s  -> pico {max(gets):.0f} | mediana {statistics.median(gets):.0f} "
              f"| limiar {LIMIAR_GET}  -> {'DISPARA' if max(gets) >= LIMIAR_GET else 'abaixo'}")
    print("\nLeitura: se o pico de GET/s fica ABAIXO de 30, o ataque L7 não gera taxa "
          "suficiente pros enlaces de 10 Mbit/s -> baixar o limiar (vigiando o FP). "
          "Se o GET/s é alto mas não detecta, o problema é a regra, não a taxa.")


if __name__ == "__main__":
    main()
