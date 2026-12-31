"""Leitura rápida das capturas da janela, com resultado IDÊNTICO ao caminho do scapy.

O gargalo do processamento entre janelas é o scapy dissecar TODOS os pacotes das capturas — inclusive
centenas de milhares de pacotes do flood e o tráfego UDP legítimo, que não entram em nenhuma conta das
métricas (a calculadora do SMART só usa TCP). Aqui o pcapng é percorrido em Python puro (struct), lendo
só o cabeçalho de cada pacote; o scapy só disseca os pacotes que interessam (TCP/ICMP com origem ou
destino num cliente medido). Os pacotes dissecados recebem o mesmo
`time` que o scapy daria (EDecimal(ts)/tsresol) e passam pelo MESMO código de `read_kpis` e pela mesma
calculadora do SMART. A contagem de pacotes do atacante (`count_from`) sai na mesma passada.

Garantia de igualdade: a origem do tempo é o menor carimbo entre TODOS os pacotes (como no original), a
ordem relativa dos pacotes é a mesma (ordenação estável) e qualquer coisa fora do caso simples (pcap
clássico, blocos SPB/OPB, quadros que não são Ethernet, VLAN) cai no caminho antigo do scapy para o
arquivo inteiro. `scripts/validar_processamento.py` compara os dois caminhos em capturas reais.
"""
import socket
import struct

try:
    from scapy.utils import EDecimal          # o tipo que o scapy usa no carimbo do pcapng
except ImportError:                            # scapy antigo
    from decimal import Decimal as EDecimal

SHB, IDB, SPB, NRB, ISB, EPB, OPB = 0x0A0D0D0A, 1, 3, 4, 5, 6, 2
ETH_IPV4 = b"\x08\x00"
VLANS = (b"\x81\x00", b"\x88\xa8", b"\x91\x00")


class NaoSuportado(Exception):
    """Formato fora do caso simples: usar o caminho do scapy."""


def _opcoes_tsresol(corpo, endian):
    """tsresol da IDB (opção 9); padrão 10^6, como no scapy."""
    tsresol, i = 10 ** 6, 0
    while i + 4 <= len(corpo):
        codigo, tam = struct.unpack_from(endian + "HH", corpo, i)
        i += 4
        if codigo == 0:
            break
        valor = corpo[i:i + tam]
        if codigo == 9 and tam == 1:
            v = valor[0]
            tsresol = (2 if v & 128 else 10) ** (v & 127)
        i += tam + (-tam) % 4
    return tsresol


PROTOS_USADOS = (1, 6)   # TCP (as três métricas do SMART só olham TCP) e ICMP (por garantia; são poucos)


def varrer(caminho, ips_relevantes, ips_contar=(), protos=None):
    """Percorre o pcapng. Devolve (total, menor_tempo, relevantes, contagem):

    total: nº de pacotes; menor_tempo: menor carimbo (EDecimal) ou None; relevantes: [(tempo, bytes)] dos
    quadros IPv4 com origem ou destino em `ips_relevantes` (str) — e, se `protos`, só desses protocolos IP —,
    na ordem do arquivo; contagem: {ip: nº de pacotes IPv4 com essa ORIGEM} para `ips_contar`."""
    rel = {socket.inet_aton(ip) for ip in ips_relevantes}
    cont = {socket.inet_aton(ip): 0 for ip in ips_contar}
    with open(caminho, "rb") as f:
        dados = f.read()
    if len(dados) < 12 or struct.unpack_from("<I", dados, 0)[0] != SHB:
        raise NaoSuportado("não é pcapng")
    endian, interfaces = "<", []
    total, menor, relevantes = 0, None, []
    i, n = 0, len(dados)
    while i + 12 <= n:
        tipo = struct.unpack_from(endian + "I", dados, i)[0]
        if tipo == SHB or struct.unpack_from("<I", dados, i)[0] == SHB:
            magic = dados[i + 8:i + 12]
            endian = "<" if magic == b"\x4d\x3c\x2b\x1a" else ">" if magic == b"\x1a\x2b\x3c\x4d" else None
            if endian is None:
                raise NaoSuportado("SHB com ordem de bytes inválida")
            interfaces = []
            tipo = SHB
        tam = struct.unpack_from(endian + "I", dados, i + 4)[0]
        if tam < 12 or i + tam > n:
            break                                   # bloco truncado no fim (captura interrompida)
        corpo = memoryview(dados)[i + 8:i + tam - 4]
        if tipo == IDB:
            linktype = struct.unpack_from(endian + "H", corpo, 0)[0]
            interfaces.append((linktype, _opcoes_tsresol(bytes(corpo[8:]), endian)))
        elif tipo == EPB:
            intid, alto, baixo, caplen, _ = struct.unpack_from(endian + "5I", corpo, 0)
            if intid >= len(interfaces):
                raise NaoSuportado("EPB de interface desconhecida")
            linktype, tsresol = interfaces[intid]
            if linktype != 1:
                raise NaoSuportado("quadro que não é Ethernet")
            quadro = bytes(corpo[20:20 + caplen])
            tempo = EDecimal((alto << 32) + baixo) / tsresol
            total += 1
            if menor is None or tempo < menor:
                menor = tempo
            etype = quadro[12:14]
            if etype in VLANS:
                raise NaoSuportado("VLAN")
            if etype == ETH_IPV4 and len(quadro) >= 34:
                src, dst = quadro[26:30], quadro[30:34]
                if src in cont:
                    cont[src] += 1
                if (src in rel or dst in rel) and (protos is None or quadro[23] in protos):
                    relevantes.append((tempo, quadro))
        elif tipo in (SPB, OPB):
            raise NaoSuportado("bloco de pacote sem carimbo completo")
        i += tam
    return total, menor, relevantes, {socket.inet_ntoa(k): v for k, v in cont.items()}


def read_kpis_rapido(edge_capture, client_capture, endpoints, duration, atacantes=()):
    """Mesmo resultado de `kpis.read_kpis(...)` + `kpis.count_from(edge, atacantes)`, muito mais rápido.

    Levanta NaoSuportado se alguma captura sair do caso simples (aí use o caminho antigo)."""
    import time as _t
    from scapy.layers.l2 import Ether
    from scapy.layers.inet import IP
    from . import kpis
    t0 = _t.monotonic()
    ips = {ip for ip, _ in endpoints.values()}
    # só TCP/ICMP dos clientes são dissecados: latência, jitter e vazão do SMART filtram `TCP in packet`,
    # então o tráfego UDP (D-ITG) e o flood não mudam nenhum número — só custavam tempo
    tot_e, menor_e, rel_e, contagem = varrer(edge_capture, ips, atacantes, PROTOS_USADOS)
    tot_c, menor_c, rel_c, _ = varrer(client_capture, ips, (), PROTOS_USADOS)
    if tot_e + tot_c == 0:
        raise ValueError("Captura sem pacotes para medir")
    origem = min(t for t in (menor_e, menor_c) if t is not None)
    pacotes = []
    for tempo, quadro in rel_e + rel_c:            # mesma ordem do original: borda, depois clientes
        p = Ether(quadro)
        p.time = tempo
        pacotes.append(p)
    pacotes.sort(key=lambda p: p.time)              # estável, como o sorted() do original
    kpis.TEMPOS.clear()
    kpis.TEMPOS.update(leitura_pcap=round(_t.monotonic() - t0, 3), pacotes=tot_e + tot_c,
                       pacotes_dissecados=len(pacotes))
    by_ip = {ip: [] for ip, _ in endpoints.values()}
    for packet in pacotes:
        packet.time = float((packet.time - origem) * 1000)
        if IP in packet:
            for ip in (packet[IP].src, packet[IP].dst):
                if ip in by_ip:
                    by_ip[ip].append(packet)
    return kpis.calcular(endpoints, by_ip, duration), contagem
