"""Leitura rápida das capturas: mesmo resultado do caminho do scapy (sem Mininet)."""
import json
import types

import pytest

scapy = pytest.importorskip("scapy.all")
from scapy.all import Ether, IP, TCP, UDP, ICMP, ARP  # noqa: E402
from scapy.utils import PcapNgWriter  # noqa: E402

from coord_seg_sla.net.smart_network import kpis  # noqa: E402
from coord_seg_sla.net.smart_network.pcap_rapido import NaoSuportado, read_kpis_rapido, varrer  # noqa: E402


def _calc_falsa():
    """Calculadora com a mesma 'forma' da do SMART: usa time, IP, TCP (seq/ack/portas) e len()."""
    def fwd(pk, src, dst, port):
        return [(p.time, p[TCP].seq) for p in pk if TCP in p and p[IP].src == src and p[IP].dst == dst
                and p[TCP].dport == port]

    def bwd(pk, src, dst, port):
        return [(p.time, p[TCP].ack) for p in pk if TCP in p and p[IP].src == src and p[IP].dst == dst
                and p[TCP].sport == port]

    def lat(pk, host, server, port):
        f, b = fwd(pk, host, server, port), bwd(pk, server, host, port)
        n = min(len(f), len(b))
        return sum(b[i][0] - f[i][0] for i in range(n)) / n / 1000 if n else 30.0

    def jit(pk, src, dst, port):
        f = fwd(pk, src, dst, port)
        return sum(f[i][0] - f[i - 1][0] for i in range(1, len(f))) / max(1, len(f)) / 1000 if f else 30.0

    def vaz(pk, src, dst, port, period):
        return sum(len(p) for p in pk if TCP in p and p[IP].src == src and p[IP].dst == dst) * 8 / period or 0.01
    return types.SimpleNamespace(calculate_latency=lat, calculate_jitter=jit, calculate_throughput=vaz)


def _gravar(caminho, pacotes):
    w = PcapNgWriter(str(caminho))
    for t, p in pacotes:
        p.time = t
        w.write(p)
    w.close()


def _capturas(tmp_path):
    e = lambda: Ether(src="02:00:00:00:00:01", dst="02:00:00:00:00:02")
    borda, clientes = [], []
    t = 1700000000.0
    for i in range(40):                                   # sonda HTTP: cliente ↔ VIP
        borda.append((t + i * 0.05, e() / IP(src="10.0.0.1", dst="10.254.0.1") / TCP(sport=40000, dport=80, seq=100 + i)))
        clientes.append((t + i * 0.05 + 0.001, e() / IP(src="10.0.0.1", dst="10.254.0.1") / TCP(sport=40000, dport=80, seq=100 + i)))
        borda.append((t + i * 0.05 + 0.02, e() / IP(src="10.254.0.1", dst="10.0.0.1") / TCP(sport=80, dport=40000, ack=101 + i)))
        clientes.append((t + i * 0.05 + 0.019, e() / IP(src="10.0.0.2", dst="10.254.0.2") / UDP(sport=5000, dport=8999)))
    for i in range(500):                                  # flood do atacante (não interessa às métricas)
        borda.append((t - 0.5 + i * 0.001, e() / IP(src="10.253.0.1", dst="10.254.0.1") / TCP(dport=80, flags="S")))
    borda.append((t + 0.3, e() / IP(src="10.253.0.2", dst="10.254.0.2") / ICMP()))
    borda.append((t + 0.31, Ether() / ARP()))
    borda.sort(key=lambda x: x[0])
    _gravar(tmp_path / "e.pcapng", borda)
    _gravar(tmp_path / "c.pcapng", clientes)
    return tmp_path / "e.pcapng", tmp_path / "c.pcapng"


def test_mesmo_resultado_que_o_scapy(tmp_path, monkeypatch):
    monkeypatch.setattr(kpis, "calculator", _calc_falsa)
    edge, cli = _capturas(tmp_path)
    endpoints = {"h1": ("10.0.0.1", "10.254.0.1"), "h2": ("10.0.0.2", "10.254.0.2")}
    atacantes = ["10.253.0.1", "10.253.0.2"]
    antigo = kpis.read_kpis(edge, cli, endpoints, 2.5)
    cont_antigo = kpis.count_from(edge, atacantes)
    novo, cont_novo = read_kpis_rapido(edge, cli, endpoints, 2.5, atacantes)
    assert novo == antigo and cont_novo == cont_antigo == {"10.253.0.1": 500, "10.253.0.2": 1}
    assert kpis.TEMPOS["pacotes_dissecados"] < kpis.TEMPOS["pacotes"] / 4   # nem o flood nem o UDP dissecados


def test_formato_fora_do_caso_simples_cai_no_scapy(tmp_path):
    from scapy.all import wrpcap
    wrpcap(str(tmp_path / "x.pcap"), [Ether() / IP() / TCP()])          # pcap clássico
    with pytest.raises(NaoSuportado):
        varrer(tmp_path / "x.pcap", {"10.0.0.1"})


def test_validador_compara_janela_guardada(tmp_path, monkeypatch, capsys):
    from scripts.validar_processamento import main
    monkeypatch.setattr(kpis, "calculator", _calc_falsa)
    edge, cli = _capturas(tmp_path)
    base = tmp_path / "v" / "s1-AD-3-0"
    base.parent.mkdir()
    edge.rename(f"{base}.edge.pcapng")
    cli.rename(f"{base}.clients.pcapng")
    (tmp_path / "v" / "s1-AD-3-0.json").write_text(json.dumps(dict(
        endpoints={"h1": ["10.0.0.1", "10.254.0.1"]}, atacantes=["10.253.0.1"], duration=2.5)))
    assert main([str(tmp_path / "v")]) == 0
    assert "1/1 janelas iguais" in capsys.readouterr().out


def test_paralelo_igual_ao_sequencial(tmp_path, monkeypatch):
    monkeypatch.setattr(kpis, "calculator", _calc_falsa)
    edge, cli = _capturas(tmp_path)
    endpoints = {"h1": ("10.0.0.1", "10.254.0.1"), "h2": ("10.0.0.2", "10.254.0.2")}
    seq = read_kpis_rapido(edge, cli, endpoints, 2.5, ["10.253.0.1"], paralelo=False)
    par = read_kpis_rapido(edge, cli, endpoints, 2.5, ["10.253.0.1"], paralelo=True)
    assert par == seq == (kpis.read_kpis(edge, cli, endpoints, 2.5), kpis.count_from(edge, ["10.253.0.1"]))


def test_quadro_leve_igual_ao_scapy(tmp_path, monkeypatch):
    monkeypatch.setattr(kpis, "calculator", _calc_falsa)
    edge, cli = _capturas(tmp_path)
    endpoints = {"h1": ("10.0.0.1", "10.254.0.1"), "h2": ("10.0.0.2", "10.254.0.2")}
    leve = read_kpis_rapido(edge, cli, endpoints, 2.5, ["10.253.0.1"], paralelo=False, leve=True)
    scapy_ = read_kpis_rapido(edge, cli, endpoints, 2.5, ["10.253.0.1"], paralelo=False, leve=False)
    assert leve == scapy_


def test_quadro_le_os_campos_como_o_scapy():
    from scapy.all import raw
    from scapy.layers.inet import IP as IPs, TCP as TCPs
    from coord_seg_sla.net.smart_network.pcap_rapido import Quadro
    q = raw(Ether() / IPs(src="10.0.0.1", dst="10.254.0.1") / TCPs(sport=4000, dport=80, seq=7, ack=9) / (b"x" * 3))
    s, l = Ether(q), Quadro.de_bytes(1, q)
    assert (TCPs in l, IPs in l, len(l)) == (TCPs in s, IPs in s, len(s))
    assert (l[IPs].src, l[IPs].dst, l[IPs].payload.sport, l[IPs].payload.dport, l[IPs].payload.seq,
            l[IPs].payload.ack) == (s[IPs].src, s[IPs].dst, s[IPs].payload.sport, s[IPs].payload.dport,
                                    s[IPs].payload.seq, s[IPs].payload.ack)
    icmp = raw(Ether() / IPs(src="10.254.0.1", dst="10.0.0.1") / ICMP(type=3) / IPs(dst="10.254.0.1") / TCPs())
    assert (TCPs in Quadro.de_bytes(1, icmp)) == (TCPs in Ether(icmp)) is False
    frag = raw(Ether() / IPs(src="10.0.0.1", dst="10.254.0.1", frag=5) / (b"y" * 40))
    assert Quadro.de_bytes(1, frag) is None                           # fragmento: fica com o scapy


def test_janela_vazia_na_captura_continua(tmp_path, monkeypatch):
    monkeypatch.setattr(kpis, "calculator", _calc_falsa)
    vazio = tmp_path / "v.pcapng"
    _gravar(vazio, [])
    endpoints = {"h1": ("10.0.0.1", "10.254.0.1")}
    with pytest.raises(ValueError):
        read_kpis_rapido(vazio, vazio, endpoints, 0.001, ["10.253.0.1"], paralelo=False)
    res, cont = read_kpis_rapido(vazio, vazio, endpoints, 0.001, ["10.253.0.1"], paralelo=False, vazio_ok=True)
    assert set(res) == {"h1"} and cont == {"10.253.0.1": 0}
